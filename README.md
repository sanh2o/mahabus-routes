# MahaBus

A polite scraper for **bus routes touching Maharashtra**, covering the two
route families requested:

1. **Government** – MSRTC plus other state/municipal undertakings
   (BEST, PMPML, TMT, NMMT, Kadamba/KTCL, …).
2. **Private** – operators that publish their schedule.

At least one endpoint of every stored route is in Maharashtra. Records carry a
deterministic `uid`, so the same route is never stored twice — not within a run,
not across runs, and not when two sources both find it.

---

## What is in here

```
mahapbus/
  config.py        settings (pacing, budget, TTL, paths)
  identity.py      uid derivation + operator alias registry
  gazetteer.py     Maharashtra places + operator jurisdictions, scope rule
  models.py        RouteRecord / Schedule (the output schema)
  parsing.py       time / duration / fare / distance parsers
  htmlutil.py      small tolerant HTML tree (no third-party deps)
  fetch.py         polite HTTP: robots, pacing, backoff, conditional GET
  store.py         atomic JSON state, URL ledger, de-duplicating route store
  sources/
    base.py        Source framework + generic driver loop
    osm.py         OpenStreetMap bus-route relations  (govt)
    zingbus.py     zingbus route pages with schedules (private)
    msrtc.py       MSRTC official timetables          (govt)
    ktcl.py        Kadamba/Goa official timetables    (govt, other state)
    tables.py      header-driven HTML timetable parser
  cli.py           scrape / sources / stats / verify / export
tests/             21 unit tests, stdlib unittest
data/              routes.jsonl (the dataset), run reports, exports, inputs
state/             url_ledger.json, seen_uids.json, robots cache, lock
cache/             raw response bodies (enables --offline replay)
```

Stdlib only — no `pip install` needed.

---

## Result of the recorded run

| | |
|---|---|
| Records stored | **995** |
| Government routes | **896** |
| Private routes with schedule | **99** |
| Operators | BEST 776, ZINGBUS 99, TMT 75, PMPML 42, MBMT 1, CHALO 1, MSRTC 1 |
| Duplicates suppressed | 19 across runs (4 within source, 15 on re-scrape) |
| Routes outside Maharashtra | **0** |
| `verify` | `ok: true`, no duplicate uids |

Files: `data/routes.jsonl` (canonical), `data/routes.csv`,
`data/routes_export.jsonl`, `data/run_report_*.json`.

Example records:

```json
{"uid": "mhbus:62e1728ec9a8b25ad8e7", "operator": {"code": "PMPML", "type": "govt"},
 "route": {"ref": "256", "from": "Balewadi Depot", "to": "Pune Station"}}
```

```json
{"uid": "mhbus:69cbb0370d207dbe7ad0", "operator": {"code": "ZINGBUS", "type": "private"},
 "route": {"from": "Mumbai", "to": "Goa",
           "via": ["Lonavala","Pune","Satara","Karad","Kolhapur","Vaibhavwadi",
                   "Talere","Kankavli","Kasal","Kudal","Zarap","Sawantwadi",
                   "Banda (Sindhudurg)"]},
 "schedule": {"first_departure": "19:35", "last_departure": "21:45",
              "duration_minutes": 790, "distance_km": 588.0,
              "fare_min": 1210.0, "fare_max": 1747.0, "buses_per_day": 3}}
```

MSRTC appears with one route because that is all OpenStreetMap currently maps
for it; the official corporation site could not be reached from the network this
was built on (see *Source status*).


---

## Unique identity (no duplicates)

Every record's `uid` is derived from semantics, never from the URL:

```
uid = "mhbus:" + sha256("1 | operator | route_ref | from | to")[:20]
```

* `operator` is canonicalised through `identity.OPERATOR_ALIASES`
  (`"The Brihanmumbai Electric Supply & Transport Undertaking"` → `BEST`,
  `"Thane Muncipal Transport"` (typo) → `TMT`, `"ST"` → `MSRTC`).
* `route_ref` is compared whitespace-insensitively (`"A 13"` == `"a13"`) and
  leading zeros are dropped (`"0256"` == `"256"`).
* endpoints drop structural noise only (`"Balewadi Depot"` → `balewadi`) while
  keeping meaningful words (`"Pune Station"` ≠ `"Pune"`).
* direction matters: `Pune→Nashik` and `Nashik→Pune` are two records.

Consequences, verified by tests and by the runs above:

* re-feeding the same 900 OSM relations a second time adds **0** records;
* the 15 zingbus routes fetched again in run 2 were reported as duplicates, not
  re-appended;
* the same route found by two sources collapses into one record whose
  `state/seen_uids.json` entry lists both sources.

`identity.algorithm` is stored inside each record, so the scheme can be migrated
deliberately (`sha256-v1` → `v2`) instead of silently.

If a source has no route number, the ref slot stays empty and identity falls back
to operator + the two endpoints. That is the only ambiguity, and it is visible in
the record rather than hidden.

---

## "Slow and nice": what the scraper refuses to do

Everything goes through `fetch.HttpClient`:

| Rule | Implementation |
|---|---|
| robots.txt | fetched once per host, cached 7 days, **enforced** for every URL. `Disallow` → never requested (`RobotsDisallowed`). `Crawl-delay` honoured when published |
| pacing | one request at a time per host, `--delay` (default 3 s) + random `--jitter` (0–1.5 s); last-hit time persisted so consecutive runs cannot burst |
| backoff | 429/500/502/503/504 → exponential backoff (15 s → 180 s), honouring `Retry-After` |
| request budget | hard cap per run (`--max-requests`, default 120) |
| conditional GET | `If-None-Match` / `If-Modified-Since`; `304` refreshes the ledger without re-parsing |
| no repeated access | `state/url_ledger.json` records every URL with status, validators and timestamp; a URL younger than `--ttl-days` is **not requested again**, it is re-parsed from `cache/` |
| one instance | `state/.scrape.lock` prevents overlapping runs (stale after 6 h) |
| Overpass etiquette | one query per run, 30 s minimum gap, 7-day cache |
| failure is visible | an unreachable or blocking source yields `status=unavailable`/`blocked` **with the reason** in the run report; nothing is invented |

Evidence from the recorded runs: run 2 re-walked the same 24 city pages and spent
**0** of those requests again (`from_cache=36`); the full 995-record rebuild was
done with `--offline` and made **0 HTTP requests** (`bytes=0`).

---

## Source status (measured, not assumed)

This project was built on a cloud/datacenter egress, and that shaped what is
reachable. Every row below was probed directly:

| Source | Family | Status from this network | Result |
|---|---|---|---|
| `osm` (Overpass) | govt | `overpass-api.de` publishes `Disallow: /api/` → skipped by our robots check. `overpass.osm.ch` permits but holds **Swiss data only** (0 MH relations). `kumi.systems`, `private.coffee` time out; `maps.mail.ru` returns 504 | Ingested from an archived export (`--osm-file`): 896 routes |
| `zingbus` | private | **works** (200), robots allows `/bus-tickets/`; a few non-existent city slugs answer HTTP 500 | 99 routes with schedules |
| `msrtc` | govt | DNS resolves to `210.89.42.126`, **TCP/443 times out** | `unavailable`; 0 records, nothing invented |
| `ktcl` (Kadamba, Goa) | govt | reachable but **HTTP 429** on every path | `blocked`; 0 records |
| abhibus / redbus (tried, not shipped) | both | abhibus: homepage 200 but every content page **403 "Oops...too many requests !"** from Cloudflare — confirmed with a real headless Chromium, so it is an IP-level wall, not a JS challenge. redbus: read timeout | not used |
| KSRTC (tried, not shipped) | govt | reachable, but robots.txt **disallows `/search` and `/PopularRoutes/`** — the only schedule paths | excluded by policy, not blocked |
| VRL / Orange / Paulo (tried) | private | reachable, but VRL/Orange are JS-only SPAs; Paulo needs a `__VIEWSTATE` POST round-trip | not used yet |

### To get MSRTC (and abhibus) data

The blocker is the egress, not the code:

1. **Run from a network that can reach MSRTC** — e.g. an Indian residential
   connection. `python3 -m mahapbus scrape --sources msrtc` then works; the
   parser is fixture-tested and the index URLs can be overridden with
   `MAHABUS_MSRTC_URLS`.
2. **Or route requests through a proxy** — add proxy support to
   `fetch.HttpClient` (a ~10-line change: pass `ProxyHandler` to the opener).
3. **Or use a licensed feed** — abhibus/redbus partner APIs, or MSRTC's own
   data-sharing channel. That is a commercial/licensing question, not scraping.

For fresher OSM data, export the query once (Overpass web UI, or a planet-wide
instance you are permitted to use) and feed it in:

```bash
python3 -m mahapbus scrape --sources osm --osm-file data/inputs/overpass_*.json
```

---

## Usage

```bash
# what can be scraped, and each adapter's honest status
python3 -m mahapbus sources

# the recorded run: OSM export + zingbus, paced, capped
python3 -m mahapbus scrape --sources osm zingbus \
    --osm-file data/inputs/overpass_maharashtra_bus_2026-10-20.json \
    --delay 2.0 --jitter 1.0 --max-requests 100

# re-parse everything from cache, zero network
python3 -m mahapbus scrape --sources osm zingbus \
    --osm-file data/inputs/overpass_maharashtra_bus_2026-10-20.json --offline

# inspect / check / export
python3 -m mahapbus stats
python3 -m mahapbus verify            # exit 2 on duplicate uids or out-of-state
python3 -m mahapbus export --format csv  --out data/routes.csv
python3 -m mahapbus export --format csv  --kind govt --operator BEST --limit 20

# tests
python3 -m unittest discover -s tests -v
```

Exit codes: `0` ok, `2` verify failed, `3` no source could deliver data.

### Adding a source

Subclass `sources.base.Source` and implement two methods:

```python
class MySource(Source):
    key, kind, title, license, attribution = "mysite", "private", "...", "...", "..."

    def discover(self, client):          # yield Candidate(url=...)
        ...
    def parse(self, candidate, body, response=None):   # -> list[RouteRecord]
        ...
```

`expand()` is available for two-stage crawling (index page → detail pages), as
zingbus and MSRTC use. Register the class in `sources/__init__.py`; pacing,
robots, dedupe, scope filtering and accounting come for free.

---

## Scope rule

A record is kept when at least one endpoint is in Maharashtra, proven by one of:

| `scope.basis` | Meaning |
|---|---|
| `endpoint_gazetteer` | an endpoint is a known Maharashtra place |
| `operator_jurisdiction:<city>` | the undertaking only operates in one MH city (BEST→Mumbai, PMPML→Pune, TMT→Thane, NMMT→Navi Mumbai, KDMT→Kalyan, MBMT→Mira-Bhayander) |
| `source_area_filter` | discovered on a Maharashtra city page (zingbus) |
| `known_out_of_state` | both endpoints positively outside MH → **rejected** |
| `unknown` | cannot be proven → kept but flagged (`unverified`, 1 record here) |

The basis is stored per record, so the rule is auditable instead of implied.

---

## Data & licensing

* OpenStreetMap records: derived from OSM, **© OpenStreetMap contributors,
  ODbL 1.0** — `source.attribution` is on every OSM record.
* zingbus / MSRTC records: factual schedule data (times, fares, distances) from
  public pages; re-check the publisher's terms before redistributing in bulk.
* `data/inputs/overpass_maharashtra_bus_2026-10-20.json` keeps the exact export
  the dataset was built from, so the result is reproducible offline.

Each record preserves `source.url`, `source.key`, `source.license`,
`source.attribution`, `observed_at` and `payload_sha256` for provenance.

