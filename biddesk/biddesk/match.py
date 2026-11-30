"""Score open opportunities against client profiles (0-100) with plain rules.

Only matches at or above BRIEF_THRESHOLD get a full Fable brief (cost control), and the
same threshold decides what goes in the weekly report.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import yaml

from . import db, settings

BRIEF_THRESHOLD = 60


def sync_clients(conn: sqlite3.Connection, folder: Path | None = None) -> None:
    for path in sorted((folder or settings.CLIENTS_DIR).glob("*.yaml")):
        p = yaml.safe_load(path.read_text()) or {}
        if not p.get("name"):
            continue
        conn.execute(
            "INSERT INTO clients(name,tier,profile_yaml_path,email,active) VALUES(?,?,?,?,1)"
            " ON CONFLICT(name) DO UPDATE SET tier=excluded.tier, profile_yaml_path=excluded.profile_yaml_path,"
            " email=excluded.email",
            (p["name"], p.get("tier", "finder"), str(path), p.get("contact_email", "")))
    conn.commit()


def load_profile(client_row) -> dict:
    return yaml.safe_load(Path(client_row["profile_yaml_path"]).read_text()) or {}


# Points each factor can earn. A client's own weights (learning.reweight) replace these;
# they always sum to 100.
DEFAULT_WEIGHTS = {"trade": 45, "county": 25, "size": 15, "time": 15}
# A bid outside the client's trades never reaches the report on location alone.
TRADE_MISS_CAP = 45


def factors(profile: dict, opp, now: datetime | None = None) -> tuple[dict[str, float] | None, str]:
    """How well a bid fits, per factor, from 0 to 1. Unknown facts get partial credit and are named.
    Returns (None, reason) when the bid is out entirely (not construction, deadline passed)."""
    now = now or datetime.now(settings.TZ).replace(tzinfo=None)
    reasons: list[str] = []
    if opp["is_construction"] == 0:
        return None, "Triage: not construction work."
    f: dict[str, float] = {}
    tags = set(json.loads(opp["trade_tags"] or "[]"))
    wanted = set(profile.get("trades") or [])
    if opp["is_construction"] is None:
        f["trade"] = 20 / 45
        reasons.append("Not triaged yet (trade unknown).")
    elif tags & wanted:
        f["trade"] = 1.0
        reasons.append("Trade match: " + ", ".join(sorted(tags & wanted)) + ".")
    else:
        f["trade"] = 0.0
        reasons.append("No trade match (" + (", ".join(sorted(tags)) or "no tags") + ").")
    counties = {c.lower() for c in profile.get("counties") or []}
    if opp["county"] and opp["county"].lower() in counties:
        f["county"] = 1.0
        reasons.append(f"In {opp['county']} County.")
    elif opp["county"]:
        f["county"] = 0.0
        reasons.append(f"{opp['county']} County is outside the client's counties.")
    else:
        f["county"] = 10 / 25
        reasons.append("County unknown.")
    lo, hi, val = profile.get("job_size_min"), profile.get("job_size_max"), opp["est_value"]
    if val is None:
        f["size"] = 10 / 15
        reasons.append("Job size unknown.")
    elif (lo is None or val >= lo) and (hi is None or val <= hi):
        f["size"] = 1.0
        reasons.append(f"Size ${val:,.0f} is in range.")
    else:
        f["size"] = 0.0
        reasons.append(f"Size ${val:,.0f} is outside the client's range.")
    f["time"] = 8 / 15
    if opp["due_datetime"]:
        try:
            days = (datetime.fromisoformat(opp["due_datetime"]) - now).total_seconds() / 86400
        except ValueError:
            days = None
        if days is not None and days < 0:
            return None, "Bid deadline has passed."
        if days is not None and days >= 7:
            f["time"] = 1.0
            reasons.append(f"{days:.0f} days until bids are due.")
        elif days is not None and days >= 3:
            reasons.append(f"Only {days:.0f} days until bids are due.")
        elif days is not None:
            f["time"] = 0.0
            reasons.append("Under 3 days until bids are due.")
    else:
        reasons.append("Deadline unknown.")
    return f, " ".join(reasons)


def score(profile: dict, opp, now: datetime | None = None, weights: dict | None = None) -> tuple[int, str]:
    """Return (score 0-100, reason)."""
    f, why = factors(profile, opp, now)
    if f is None:
        return 0, why
    w = weights or DEFAULT_WEIGHTS
    pts = round(sum(w[k] * f[k] for k in DEFAULT_WEIGHTS))
    if f["trade"] == 0.0:
        pts = min(pts, TRADE_MISS_CAP)
    return min(pts, 100), why


def run_matching(conn: sqlite3.Connection) -> int:
    n = 0
    opps = conn.execute("SELECT * FROM opportunities WHERE status='open'").fetchall()
    for c in conn.execute("SELECT * FROM clients WHERE active=1").fetchall():
        profile = load_profile(c)
        weights = client_weights(conn, c["id"])
        for o in opps:
            s, why = score(profile, o, weights=weights)
            conn.execute(
                "INSERT INTO matches(client_id,opportunity_id,score,reason,updated_at) VALUES(?,?,?,?,?)"
                " ON CONFLICT(client_id,opportunity_id) DO UPDATE SET score=excluded.score,"
                " reason=excluded.reason, updated_at=excluded.updated_at",
                (c["id"], o["id"], s, why, db.now()))
            n += 1
    conn.commit()
    return n


def client_weights(conn: sqlite3.Connection, client_id: int) -> dict:
    row = conn.execute("SELECT weights_json FROM client_weights WHERE client_id=?", (client_id,)).fetchone()
    return json.loads(row["weights_json"]) if row else dict(DEFAULT_WEIGHTS)
