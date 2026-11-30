"""Learning loop: client feedback, bid outcomes, agency patterns, checklist rules and approved
brief examples feed back into briefs, match scoring and the monthly report.

Privacy rule: feedback, outcomes, brief examples and weights belong to one client and are only
ever read with that client's id. agency_patterns and checklist_rules are public knowledge shared
across clients, so they must not name a client or carry a client's prices.
"""
from __future__ import annotations

import html
import json
import re
import sqlite3
from datetime import date, datetime, timedelta

from . import db, match, settings

DECISIONS = ("bid", "pass", "wrong_fit")
# A dashboard decision also moves the match along.
MATCH_DECISION = {"bid": "go", "pass": "no_go", "wrong_fit": "no_go"}
FEEDBACK_IN_PROMPT = 20
EXAMPLES_IN_PROMPT = 2
EXAMPLE_MAX_CHARS = 6000
REWEIGHT_EVERY_DAYS = 28
MIN_DECISIONS, MIN_EACH_SIDE = 10, 3
MAX_MONTHLY_CHANGE = 0.25  # a weight moves at most 25% per month
MIN_WEIGHT = 5


# --- recording -----------------------------------------------------------------
def record_feedback(conn: sqlite3.Connection, client_id: int, opportunity_id: int, decision: str,
                    reason: str = "") -> None:
    """One decision per client and bid; clicking again replaces it. Stores the match factors as
    they were at decision time so later re-weighting is not thrown off by profile edits."""
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {DECISIONS}")
    client = conn.execute("SELECT * FROM clients WHERE id=?", (client_id,)).fetchone()
    opp = conn.execute("SELECT * FROM opportunities WHERE id=?", (opportunity_id,)).fetchone()
    f, _ = match.factors(match.load_profile(client), opp)
    conn.execute(
        "INSERT INTO feedback(client_id,opportunity_id,decision,reason,factors_json,created_at) VALUES(?,?,?,?,?,?)"
        " ON CONFLICT(client_id,opportunity_id) DO UPDATE SET decision=excluded.decision, reason=excluded.reason,"
        " factors_json=excluded.factors_json, created_at=excluded.created_at",
        (client_id, opportunity_id, decision, reason.strip(), json.dumps(f) if f else None, db.now()))
    conn.execute("UPDATE matches SET decision=?, updated_at=? WHERE client_id=? AND opportunity_id=?",
                 (MATCH_DECISION[decision], db.now(), client_id, opportunity_id))
    conn.commit()


def record_outcome(conn: sqlite3.Connection, client_id: int, opportunity_id: int, *, won: bool,
                   our_bid: float | None = None, winning_bid: float | None = None,
                   rank: int | None = None, notes: str = "") -> None:
    """Logged by the operator after bid opening. These are the client's own numbers: private."""
    conn.execute(
        "INSERT INTO outcomes(client_id,opportunity_id,our_bid,winning_bid,won,rank,notes,created_at)"
        " VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(client_id,opportunity_id) DO UPDATE SET our_bid=excluded.our_bid,"
        " winning_bid=excluded.winning_bid, won=excluded.won, rank=excluded.rank, notes=excluded.notes",
        (client_id, opportunity_id, our_bid, winning_bid, int(won), rank, notes.strip(), db.now()))
    conn.execute("UPDATE matches SET decision='submitted', updated_at=? WHERE client_id=? AND opportunity_id=?",
                 (db.now(), client_id, opportunity_id))
    conn.commit()


def add_checklist_rule(conn: sqlite3.Connection, rule: str, trigger: str = "", source_incident: str = "") -> int:
    """Shared with every client's briefs: describe the lesson, not the client."""
    if not rule.strip():
        raise ValueError("A rule needs text.")
    cur = conn.execute("INSERT INTO checklist_rules(rule,trigger,source_incident,created_at) VALUES(?,?,?,?)",
                       (rule.strip(), trigger.strip(), source_incident.strip(), db.now()))
    conn.commit()
    return cur.lastrowid


def approve_brief_example(conn: sqlite3.Connection, analysis_id: int, edited_text: str) -> int:
    cur = conn.execute(
        "INSERT INTO brief_examples(brief_id,edited_text,approved_by_alan,created_at) VALUES(?,?,1,?)",
        (analysis_id, edited_text.strip(), db.now()))
    conn.commit()
    return cur.lastrowid


# --- agency patterns (public facts taken from briefs) -------------------------
_SECURITY = re.compile(r"bid (bond|security)|certified check|cashier'?s check|bid guarant", re.I)


def patterns_from_brief(conn: sqlite3.Connection, opp, brief: dict) -> int:
    """Record what this owner's bid documents required, so the next brief for the same owner knows
    what to look for. Only facts from the documents (with the brief's page refs), never fit or price."""
    agency = (opp["owner_name"] or brief.get("owner") or "").strip()
    if not agency:
        return 0
    found: list[tuple[str, str, str]] = []
    sub = brief.get("submission") or {}
    if sub.get("method") not in (None, "", "unknown", "other"):
        found.append(("submission_method", sub["method"].replace("_", " "), "notice"))
    for r in brief.get("requirements") or []:
        if _SECURITY.search(r.get("item", "")):
            found.append(("bid_security", r["item"].strip(), r.get("page", "")))
    pq = brief.get("prequalification") or {}
    if pq.get("required") and pq.get("type") not in (None, "none", "unknown"):
        found.append(("prequalification", pq["type"], pq.get("page", "")))
    for key, label in (("resident_preference_applies", "Wyoming resident preference"),
                       ("wyoming_materials_preference_applies", "Wyoming materials preference")):
        if brief.get(key) in ("yes", "no"):
            found.append(("preference", f"{label}: {brief[key]}", ""))
    if (brief.get("key_dates") or {}).get("prebid_mandatory"):
        found.append(("prebid_meeting", "Mandatory pre-bid meeting", ""))
    ld = brief.get("liquidated_damages") or {}
    if ld.get("amount_per_day"):
        found.append(("liquidated_damages", f"${ld['amount_per_day']:,.0f} per day", ld.get("page", "")))
    now = db.now()
    for ptype, detail, page in found:
        conn.execute(
            "INSERT INTO agency_patterns(agency,pattern_type,detail,source_doc,page,seen_count,first_seen,last_seen)"
            " VALUES(?,?,?,?,?,1,?,?) ON CONFLICT(agency,pattern_type,detail) DO UPDATE SET"
            " seen_count=seen_count+1, last_seen=excluded.last_seen, source_doc=excluded.source_doc,"
            " page=excluded.page",
            (agency, ptype, detail[:300], opp["url"] or opp["title"], page, now, now))
    conn.commit()
    return len(found)


# --- prompt context --------------------------------------------------------------
def brief_context(conn: sqlite3.Connection, client_id: int, opp) -> str:
    """Everything learned that goes into one client's Fable brief. Reads private tables ONLY with
    this client's id; the only shared inputs are agency_patterns and checklist_rules."""
    e = html.escape
    parts = []
    pats = conn.execute(
        "SELECT pattern_type, detail, page, seen_count FROM agency_patterns WHERE agency=?"
        " ORDER BY seen_count DESC, last_seen DESC LIMIT 15", (opp["owner_name"] or "",)).fetchall()
    if pats:
        parts.append("<agency_patterns>\nWhat earlier bid documents from this owner required. Check whether "
                     "this package says the same; report only what this package says, with its own page refs.\n"
                     + "\n".join(f"- {p['pattern_type']}: {e(p['detail'])} (seen {p['seen_count']}x)" for p in pats)
                     + "\n</agency_patterns>")
    rules = conn.execute("SELECT rule, trigger FROM checklist_rules ORDER BY id").fetchall()
    if rules:
        parts.append("<checklist_rules>\nLessons from past bids. For each one that applies, check the documents "
                     "and add a requirement or red flag (with page) if it is present or a red flag if it should "
                     "be and cannot be found.\n"
                     + "\n".join(f"- {e(r['rule'])}" + (f" (applies when: {e(r['trigger'])})" if r["trigger"] else "")
                                 for r in rules) + "\n</checklist_rules>")
    fb = conn.execute(
        "SELECT f.decision, f.reason, o.title, o.owner_name FROM feedback f JOIN opportunities o ON o.id=f.opportunity_id"
        " WHERE f.client_id=? AND f.opportunity_id!=? ORDER BY f.created_at DESC, f.id DESC LIMIT ?",
        (client_id, opp["id"], FEEDBACK_IN_PROMPT)).fetchall()
    if fb:
        parts.append("<client_recent_decisions>\nThis client's own recent bid / pass / wrong_fit calls. Use them to "
                     "calibrate fit_for_client; name the pattern in the reasons if it drove the score.\n"
                     + "\n".join(f"- {r['decision']}: {e(r['title'])} ({e(r['owner_name'] or '')})"
                                 + (f" - reason: {e(r['reason'])}" if r["reason"] else "") for r in fb)
                     + "\n</client_recent_decisions>")
    ex = conn.execute(
        "SELECT b.edited_text FROM brief_examples b JOIN analyses a ON a.id=b.brief_id"
        " WHERE a.client_id=? AND b.approved_by_alan=1 AND a.opportunity_id!=? ORDER BY b.id DESC LIMIT ?",
        (client_id, opp["id"], EXAMPLES_IN_PROMPT)).fetchall()
    for i, r in enumerate(ex, 1):
        parts.append(f"<approved_example_brief n=\"{i}\">\nA past brief for this client after the operator's edits. "
                     "Match its level of detail and plain wording. Its facts are about a different bid: do not "
                     f"reuse them.\n{e(r['edited_text'][:EXAMPLE_MAX_CHARS])}\n</approved_example_brief>")
    return "\n\n".join(parts)


def brief_to_text(b: dict) -> str:
    """Plain-text version of a brief for the operator to edit and approve as an example."""
    kd, sub, fit = b["key_dates"], b["submission"], b["fit_for_client"]
    lines = [b["project_name"], f"Owner: {b['owner']} | Location: {b['location']}",
             f"Fit: {fit['score_0_100']}/100 {fit['go_no_go'].upper()}", "", b["scope_summary"], "",
             f"Bids due: {kd['bid_due']} | Pre-bid: {kd['prebid_meeting']} (mandatory: {kd['prebid_mandatory']})",
             f"Submission: {sub['method']} to {sub['deliver_to']}", "", "Requirements:"]
    lines += [f"- {r['item']}: {r['detail']} [{r['page']}]" for r in b["requirements"]]
    lines += ["", "Red flags:"] + [f"- {r['flag']}: {r['why_it_matters']} [{r['page']}]" for r in b["red_flags"]]
    lines += ["", "Why this score:"] + [f"- {r}" for r in fit["reasons"]]
    return "\n".join(lines)


# --- monthly re-weighting -----------------------------------------------------------
def reweight_due(conn: sqlite3.Connection, client_id: int, now: datetime | None = None) -> bool:
    now = now or datetime.now(settings.TZ).replace(tzinfo=None)
    last = conn.execute("SELECT MAX(created_at) t FROM weight_log WHERE client_id=?", (client_id,)).fetchone()["t"]
    return last is None or datetime.fromisoformat(last) <= now - timedelta(days=REWEIGHT_EVERY_DAYS)


def _round_to_100(raw: dict[str, float]) -> dict[str, int]:
    total = sum(raw.values())
    scaled = {k: v * 100 / total for k, v in raw.items()}
    out = {k: int(v) for k, v in scaled.items()}
    for k in sorted(scaled, key=lambda k: scaled[k] - out[k], reverse=True)[: 100 - sum(out.values())]:
        out[k] += 1
    return out


def reweight(conn: sqlite3.Connection, client_id: int) -> dict:
    """Shift a client's factor weights toward what predicts their real decisions.

    A 'bid' is a positive example (counted twice if they then won it); 'pass' is a negative and
    'wrong_fit' a stronger negative. A factor that is higher on bids than on passes gains weight.
    Moves are capped per month and every run is logged with the old and new weights."""
    old = match.client_weights(conn, client_id)
    rows = conn.execute(
        "SELECT f.decision, f.factors_json, COALESCE(o.won,0) won FROM feedback f"
        " LEFT JOIN outcomes o ON o.client_id=f.client_id AND o.opportunity_id=f.opportunity_id"
        " WHERE f.client_id=? AND f.factors_json IS NOT NULL", (client_id,)).fetchall()
    pos = [(json.loads(r["factors_json"]), 2.0 if r["won"] else 1.0) for r in rows if r["decision"] == "bid"]
    neg = [(json.loads(r["factors_json"]), 2.0 if r["decision"] == "wrong_fit" else 1.0)
           for r in rows if r["decision"] != "bid"]
    new, note = dict(old), ""
    if len(rows) < MIN_DECISIONS or len(pos) < MIN_EACH_SIDE or len(neg) < MIN_EACH_SIDE:
        note = (f"kept: needs {MIN_DECISIONS}+ decisions with {MIN_EACH_SIDE}+ bids and {MIN_EACH_SIDE}+ "
                f"passes/wrong fits (has {len(rows)}: {len(pos)} bid, {len(neg)} pass/wrong fit)")
    else:
        mean = lambda xs, k: sum(f[k] * w for f, w in xs) / sum(w for _, w in xs)  # noqa: E731
        lift = {k: mean(pos, k) - mean(neg, k) for k in match.DEFAULT_WEIGHTS}
        raw = {}
        for k, w in old.items():
            target = w * (1 + 0.5 * lift[k])
            raw[k] = max(MIN_WEIGHT, min(w * (1 + MAX_MONTHLY_CHANGE), max(w * (1 - MAX_MONTHLY_CHANGE), target)))
        new = _round_to_100(raw)
        note = "lift (bid minus pass) " + ", ".join(f"{k} {v:+.2f}" for k, v in lift.items())
    conn.execute("INSERT INTO weight_log(client_id,old_json,new_json,n_decisions,note,created_at) VALUES(?,?,?,?,?,?)",
                 (client_id, json.dumps(old), json.dumps(new), len(rows), note, db.now()))
    conn.execute("INSERT INTO client_weights(client_id,weights_json,updated_at) VALUES(?,?,?)"
                 " ON CONFLICT(client_id) DO UPDATE SET weights_json=excluded.weights_json, updated_at=excluded.updated_at",
                 (client_id, json.dumps(new), db.now()))
    conn.commit()
    return new


def reweight_all_due(conn: sqlite3.Connection, log=print) -> int:
    n = 0
    for c in conn.execute("SELECT * FROM clients WHERE active=1").fetchall():
        if reweight_due(conn, c["id"]):
            new = reweight(conn, c["id"])
            note = conn.execute("SELECT note FROM weight_log WHERE client_id=? ORDER BY id DESC LIMIT 1",
                                (c["id"],)).fetchone()["note"]
            log(f"  {c['name']}: weights {new} ({note})")
            n += 1
    return n


# --- monthly "what we learned" ----------------------------------------------------------
def previous_month(today: date) -> tuple[str, str, str]:
    first = today.replace(day=1)
    start = (first - timedelta(days=1)).replace(day=1)
    return start.isoformat(), first.isoformat(), start.strftime("%B %Y")


def learned_section(conn: sqlite3.Connection, client_id: int, start: str, end: str, label: str) -> str:
    """HTML for one client's monthly report. Public: patterns and rules. Private: only this client's
    own decisions and weight changes."""
    e = html.escape
    pats = conn.execute("SELECT agency, detail, seen_count FROM agency_patterns WHERE first_seen>=? AND first_seen<?"
                        " ORDER BY agency, detail LIMIT 25", (start, end)).fetchall()
    rules = conn.execute("SELECT rule FROM checklist_rules WHERE created_at>=? AND created_at<? ORDER BY id",
                         (start, end)).fetchall()
    shown = conn.execute(
        "SELECT COUNT(*) n, SUM(f.decision='bid') bid, SUM(f.decision='pass') pass, SUM(f.decision='wrong_fit') wrong"
        " FROM matches m JOIN opportunities o ON o.id=m.opportunity_id"
        " LEFT JOIN feedback f ON f.client_id=m.client_id AND f.opportunity_id=m.opportunity_id"
        " WHERE m.client_id=? AND m.score>=? AND o.created_at>=? AND o.created_at<?",
        (client_id, match.BRIEF_THRESHOLD, start, end)).fetchone()
    weights = conn.execute("SELECT old_json, new_json, note FROM weight_log WHERE client_id=? AND created_at>=?"
                           " AND created_at<? ORDER BY id", (client_id, start, end)).fetchall()
    out = [f"<h3>What we learned in {e(label)}</h3>"]
    n, bid = shown["n"] or 0, shown["bid"] or 0
    out.append(f"<p><b>Matching accuracy:</b> you chose to bid {bid} of the {n} matches we sent"
               + (f" ({bid / n:.0%})" if n else "") + f". Passed: {shown['pass'] or 0}. "
               f"Marked wrong fit: {shown['wrong'] or 0}. Not answered: {n - bid - (shown['pass'] or 0) - (shown['wrong'] or 0)}.</p>")
    for w in weights:
        if w["old_json"] != w["new_json"]:
            out.append(f"<p><b>Scoring adjusted from your decisions:</b> {e(w['old_json'])} &rarr; {e(w['new_json'])}</p>")
    out.append("<p><b>New owner requirements we now check for:</b></p>")
    out.append("<ul>" + "".join(f"<li>{e(p['agency'])}: {e(p['detail'])}</li>" for p in pats) + "</ul>" if pats else "<p>None new.</p>")
    out.append("<p><b>Checklist rules added:</b></p>")
    out.append("<ul>" + "".join(f"<li>{e(r['rule'])}</li>" for r in rules) + "</ul>" if rules else "<p>None new.</p>")
    return "\n".join(out)
