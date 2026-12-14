"""Kadamba Transport Corporation (Goa) - an *other state* govt undertaking.

KTCL runs government buses that cross into Maharashtra (Mumbai, Pune, Kolhapur,
Sawantwadi), which is exactly the "other state buses" half of the brief.

Status: ``ktclgoa.com`` is reachable but currently answers ``429 Too Many
Requests`` to this egress. The adapter uses the shared client, so a 429 is
retried with exponential backoff and, if it persists, reported as
``status="blocked"`` for the run - nothing is written, and the next run tries
again (the ledger keeps the attempt).

Parsing is the same header-driven table parser used for MSRTC, so it only emits
rows from a timetable table it can actually recognise.
"""

from __future__ import annotations

import logging
import urllib.parse

from ..fetch import HttpClient, Response
from ..htmlutil import links
from ..models import RouteRecord
from .base import Candidate, Source
from .tables import parse_timetable_table

log = logging.getLogger("mahabus.sources.ktcl")

BASE = "https://ktclgoa.com"

INDEX_URLS = (f"{BASE}/",)

_TT_HINTS = ("timetable", "time-table", "time table", "schedule", "route", "bus")


class KtclSource(Source):
    key = "ktcl"
    kind = "govt"
    title = "Kadamba Transport Corporation, Goa (other state govt buses)"
    license = "government publication, factual timetable data"
    attribution = "Kadamba Transport Corporation Ltd (ktclgoa.com)"
    note = ("Other-state govt buses into Maharashtra. Reachable but currently "
            "rate-limited (HTTP 429) from this network; reports 'blocked'.")

    def discover(self, client: HttpClient):
        for url in INDEX_URLS:
            yield Candidate(url=url, ttl_days=7, min_interval=15.0,
                            meta={"stage": "index"})

    def expand(self, candidate: Candidate, body: str,
               response: Response | None = None):
        origin = "/".join(candidate.url.split("/", 3)[:3])
        seen: set[str] = set()
        for href, _text in links(body):
            absolute = urllib.parse.urljoin(origin + "/", href)
            low = absolute.lower()
            if not low.startswith("http") or "ktclgoa.com" not in low:
                continue
            if not any(hint in low for hint in _TT_HINTS):
                continue
            if absolute in seen:
                continue
            seen.add(absolute)
            yield Candidate(url=absolute, ttl_days=7, min_interval=15.0,
                            meta={"stage": "timetable"})

    def parse(self, candidate: Candidate, body: str,
              response: Response | None = None):
        if candidate.meta.get("stage") == "index":
            return []
        return parse_timetable_table(
            body,
            source_key=self.key,
            source_kind=self.kind,
            source_url=candidate.url,
            source_license=self.license,
            source_attribution=self.attribution,
            default_operator="KTCL",
            payload_sha256=(response.sha256 if response else ""),
        )
