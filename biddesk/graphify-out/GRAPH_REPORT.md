# Bid Desk code graph

16 modules, 17 classes, 82 functions. 149 call links, 45 import links.

Built from the Python syntax tree only. Calls made through objects (database rows, the Anthropic client, dynamically imported scrapers) are not resolved, so real coupling is somewhat higher.

## Most depended-on functions (called from the most places)

- `biddesk.db.now` - 18 callers (biddesk/db.py:111)
- `biddesk.settings.env` - 10 callers (biddesk/settings.py:28)
- `biddesk.models.Opportunity` - 7 callers (biddesk/models.py:17)
- `biddesk.models.parse_datetime` - 5 callers (biddesk/models.py:53)
- `biddesk.models.ScrapeResult` - 4 callers (biddesk/models.py:34)
- `biddesk.models.guess_doc_type` - 4 callers (biddesk/models.py:88)
- `biddesk.briefs.latest_brief` - 4 callers (biddesk/briefs.py:36)
- `biddesk.match.client_weights` - 3 callers (biddesk/match.py:134)
- `biddesk.ingest.store_document` - 3 callers (biddesk/ingest.py:165)
- `biddesk.ingest.docs_fingerprint` - 3 callers (biddesk/ingest.py:238)

## Functions that orchestrate the most (call the most others)

- `app` - calls 24 (app.py:1)
- `run_daily.main` - calls 13 (run_daily.py:18)
- `biddesk.briefs.write_brief` - calls 7 (biddesk/briefs.py:42)
- `biddesk.sources.scsd1_facilities.parse` - calls 6 (biddesk/sources/scsd1_facilities.py:23)
- `biddesk.http.Fetcher.get` - calls 5 (biddesk/http.py:79)
- `biddesk.sources.revize.parse` - calls 5 (biddesk/sources/revize.py:20)
- `biddesk.reports.build_weekly` - calls 5 (biddesk/reports.py:28)
- `biddesk.sources.sweetwaternow.scrape` - calls 4 (biddesk/sources/sweetwaternow.py:58)

## Module dependencies

- `app` -> `biddesk.ai`, `biddesk.briefs`, `biddesk.db`, `biddesk.ingest`, `biddesk.learning`, `biddesk.match`, `biddesk.reports`, `biddesk.settings`
- `biddesk.ai` -> `biddesk.db`, `biddesk.settings`
- `biddesk.briefs` -> `biddesk.ai`, `biddesk.db`, `biddesk.ingest`, `biddesk.learning`, `biddesk.match`, `biddesk.settings`
- `biddesk.db` -> `biddesk.settings`
- `biddesk.http` -> `biddesk.db`, `biddesk.settings`
- `biddesk.ingest` -> `biddesk.db`, `biddesk.http`, `biddesk.models`, `biddesk.settings`
- `biddesk.learning` -> `biddesk.db`, `biddesk.match`, `biddesk.settings`
- `biddesk.match` -> `biddesk.db`, `biddesk.settings`
- `biddesk.reports` -> `biddesk.briefs`, `biddesk.db`, `biddesk.learning`, `biddesk.match`, `biddesk.settings`
- `biddesk.sources.civicplus` -> `biddesk.models`
- `biddesk.sources.revize` -> `biddesk.models`
- `biddesk.sources.scsd1_facilities` -> `biddesk.models`
- `biddesk.sources.sweetwaternow` -> `biddesk.models`
- `run_daily` -> `biddesk.ai`, `biddesk.briefs`, `biddesk.db`, `biddesk.http`, `biddesk.ingest`, `biddesk.learning`, `biddesk.match`, `biddesk.reports`

## Functions with no resolved caller

Entry points, scraper `scrape`/`parse` functions loaded by name, methods called on objects, or unused code.

- `biddesk.http.Fetcher.get`
- `biddesk.http.Page.text`
- `biddesk.sources.civicplus.scrape`
- `biddesk.sources.revize.scrape`
- `biddesk.sources.scsd1_facilities.scrape`
- `biddesk.sources.sweetwaternow.scrape`
