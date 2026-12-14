"""MSRTC - Maharashtra State Road Transport Corporation (official).

This is the adapter for the corporation's own public timetable pages: it follows
the depot/timetable index, then parses each timetable table with
:func:`mahapbus.sources.tables.parse_timetable_table`.

Important, and stated plainly: **the MSRTC site is not reachable from this
sandbox.** ``msrtc.maharashtra.gov.in`` resolves to 210.89.42.126 but TCP/443
times out, so no live MSRTC record could be collected here. The adapter's
behaviour in that situation is deliberate and visible: it reports
``status="unavailable"`` with the reason in the run report, writes nothing, and
the rest of the run continues. The parser itself is covered by fixture tests, and
the index URLs can be overridden without code changes:

    export MAHABUS_MSRTC_URLS="https://msrtc.maharashtra.gov.in/...,https://..."

Run it from a network that can reach MSRTC (e.g. an Indian residential
connection) and the same command produces MSRTC records.
"""

from __future__ import annotations

import logging
import os
import urllib.parse

from ..fetch import HttpClient, Response
from ..htmlutil import links
from ..models import RouteRecord
from .base import Candidate, Source
from .tables import parse_timetable_table

log = logging.getLogger("mahabus.sources.msrtc")

BASE = "https://msrtc.maharashtra.gov.in"

#: Public timetable/depot index pages. Overridable with MAHABUS_MSRTC_URLS
#: because MSRTC reshuffles its site paths; the scraper must not hard-code a
#: guess that silently rots.
DEFAULT_INDEX_URLS = (
    f"{BASE}/",
    f"{BASE}/en",
)

#: Links on the index that look like timetables.
_TT_HINTS = ("timetable", "time-table", "time table", "schedule", "busroute",
             "bus-route", "routes", "depot")


def _index_urls() -> tuple[str, ...]:
    override = os.environ.get("MAHABUS_MSRTC_URLS", "").strip()
    if override:
        return tuple(url.strip() for url in override.split(",") if url.strip())
    return DEFAULT_INDEX_URLS


class MsrtcSource(Source):
    key = "msrtc"
    kind = "govt"
    title = "MSRTC - Maharashtra State Road Transport Corporation (official)"
    license = "government publication, factual timetable data"
    attribution = "MSRTC (msrtc.maharashtra.gov.in)"
    note = ("Official corporation timetables. NOT reachable from this sandbox "
            "(TCP timeout) - reports 'unavailable' and emits nothing; rerun "
            "from a network that can reach msrtc.maharashtra.gov.in.")

    def discover(self, client: HttpClient):
        for url in _index_urls():
            yield Candidate(url=url, ttl_days=7, min_interval=5.0,
                            meta={"stage": "index"})

    def expand(self, candidate: Candidate, body: str,
               response: Response | None = None):
        """Follow timetable-looking links found on an index page."""
        base = candidate.url.split("/", 3)
        origin = "/".join(base[:3])
        seen: set[str] = set()
        for href, _text in links(body):
            absolute = urllib.parse.urljoin(origin + "/", href)
            low = absolute.lower()
            if not low.startswith("http"):
                continue
            if not any(hint in low for hint in _TT_HINTS):
                continue
            if absolute in seen:
                continue
            seen.add(absolute)
            yield Candidate(url=absolute, ttl_days=7, min_interval=5.0,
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
            default_operator="MSRTC",
            payload_sha256=(response.sha256 if response else ""),
        )
