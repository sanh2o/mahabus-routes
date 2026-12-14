"""zingbus.com - a private intercity operator that publishes its schedule.

The site exposes one page per route::

    /bus-tickets/<from>-to-<to>-bus-route

and each page contains a "Bus Timings, Fare, Distance & Duration" table
(earliest/last departure, average duration, distance, cheapest fare, daily bus
count, bus type, amenities) plus the stop sequence (``Mumbai -> Lonavala ->
Pune``). Those are exactly the schedule fields this project stores.

Discovery uses the city pages (``/bus-tickets/<city>-bus-booking-online``),
which list the operator's routes to and from that city. ``robots.txt`` permits
``/bus-tickets/`` and disallows ``/search`` and ``/ApiSearchResults/`` - the
scraper only ever touches the permitted static pages.
"""

from __future__ import annotations

import logging
import re

from ..fetch import HttpClient, Response
from ..gazetteer import in_maharashtra
from ..htmlutil import parse
from ..models import RouteRecord, Schedule
from ..parsing import (
    parse_duration_minutes,
    parse_int,
    parse_km,
    parse_money,
    parse_time_24h,
    split_list,
)
from .base import Candidate, Source

log = logging.getLogger("mahabus.sources.zingbus")

BASE = "https://www.zingbus.com"

#: City pages to start from. Every one of these is a Maharashtra bus hub; a 404
#: is recorded in the ledger and simply skipped on later runs.
SEED_CITIES = (
    "mumbai", "pune", "nagpur", "nashik", "kolhapur", "aurangabad",
    "solapur", "satara", "sangli", "amravati", "akola", "jalgaon",
    "ahmednagar", "latur", "nanded", "thane", "navi-mumbai", "lonavala",
    "karad", "kudal", "sawantwadi", "ratnagiri", "shirdi", "chandrapur",
)

ROUTE_LINK_RE = re.compile(r"/bus-tickets/([a-z0-9\-]+)-to-([a-z0-9\-]+)-bus-route$")

#: "Route details" table labels -> Schedule fields.
LABEL_MAP = {
    "cheapest bus ticket": "fare_min",
    "min bus fare": "fare_min",
    "minimum bus ticket price": "fare_min",
    "max bus fare": "fare_max",
    "maximum bus ticket price": "fare_max",
    "earliest bus": "first_departure",
    "first bus": "first_departure",
    "last bus": "last_departure",
    "avg bus duration": "duration_minutes",
    "average bus duration": "duration_minutes",
    "distance": "distance_km",
    "no of daily buses": "buses_per_day",
    "bus type": "bus_type",
    "bus amenities": "amenities",
    "from city": "from_city",
    "to city": "to_city",
}


def _pretty_slug(slug: str) -> str:
    """``navi-mumbai`` -> ``Navi Mumbai``."""
    return " ".join(part.capitalize() for part in slug.split("-") if part)


class ZingbusSource(Source):
    key = "zingbus"
    kind = "private"
    title = "zingbus (private operator, published schedules)"
    license = "public web page, factual schedule data"
    attribution = "zingbus.com"
    note = ("Live. Static route pages only (robots.txt allows /bus-tickets/). "
            "Gives departure window, duration, distance, fare.")

    def __init__(self, cities: tuple[str, ...] = SEED_CITIES):
        self.cities = cities

    # -- discovery -------------------------------------------------------
    def discover(self, client: HttpClient):
        for city in self.cities:
            yield Candidate(
                url=f"{BASE}/bus-tickets/{city}-bus-booking-online",
                ttl_days=7,
                meta={"stage": "city", "city": city},
            )

    def expand(self, candidate: Candidate, body: str,
               response: Response | None = None):
        """Collect route-page links from a city page.

        A city page lists every route the operator runs to/from that city - most
        of them are outside Maharashtra. Since the endpoint cities are visible
        in the URL, routes with a Maharashtra endpoint are queued first and
        routes that are provably out of state are not queued at all. That keeps
        the request budget on the routes we actually need.
        """
        if candidate.meta.get("stage") != "city":
            return
        keep: list[Candidate] = []
        unknown: list[Candidate] = []
        skip = 0
        seen: set[str] = set()
        doc = parse(body)
        for anchor in doc.find_all("a"):
            href = anchor.attrs.get("href", "")
            if not href:
                continue
            match = ROUTE_LINK_RE.search(href)
            if not match:
                continue
            url = href if href.startswith("http") else BASE + href
            if url in seen:
                continue
            seen.add(url)
            from_state = in_maharashtra(_pretty_slug(match.group(1)))
            to_state = in_maharashtra(_pretty_slug(match.group(2)))
            new_candidate = Candidate(
                url=url,
                ttl_days=7,
                meta={"stage": "route",
                      "from_slug": match.group(1), "to_slug": match.group(2),
                      "seed_city": candidate.meta.get("city", ""),
                      # every seed city is a Maharashtra hub, so a route listed
                      # on this page has at least one Maharashtra endpoint
                      "seed_in_mh": True},
            )
            if from_state or to_state:
                keep.append(new_candidate)
            elif from_state is False and to_state is False:
                skip += 1
            else:
                unknown.append(new_candidate)
        if skip:
            log.info("zingbus: %d route links skipped as out-of-state on %s",
                     skip, candidate.url)
        yield from keep
        yield from unknown

    # -- parsing ---------------------------------------------------------
    def parse(self, candidate: Candidate, body: str,
              response: Response | None = None):
        if candidate.meta.get("stage") == "city":
            return []        # city pages only exist to reveal route links
        fields = self._detail_table(body)
        if not fields:
            log.info("zingbus: no route table on %s", candidate.url)
            return []

        from_place = fields.get("from_city") or _pretty_slug(
            candidate.meta.get("from_slug", ""))
        to_place = fields.get("to_city") or _pretty_slug(
            candidate.meta.get("to_slug", ""))
        if not (from_place and to_place):
            return []

        stops = self._stops(body)
        via = stops[1:-1] if len(stops) > 2 else []

        schedule = Schedule(
            first_departure=parse_time_24h(fields.get("first_departure")),
            last_departure=parse_time_24h(fields.get("last_departure")),
            duration_minutes=parse_duration_minutes(fields.get("duration_minutes"))
            or _minutes_from_text(fields.get("duration_minutes")),
            distance_km=parse_km(fields.get("distance_km")),
            fare_min=parse_money(fields.get("fare_min")),
            fare_max=parse_money(fields.get("fare_max")),
            buses_per_day=parse_int(fields.get("buses_per_day")),
            # "A/C Sleeper" must survive intact, so split on commas only.
            bus_types=split_list(fields.get("bus_type"), r","),
            amenities=split_list(fields.get("amenities"), r","),
        )

        return [RouteRecord.build(
            operator_name="zingbus",
            from_place=from_place,
            to_place=to_place,
            source_key=self.key,
            source_kind=self.kind,
            source_url=candidate.url,
            source_license=self.license,
            source_attribution=self.attribution,
            route_name=f"{from_place} to {to_place}",
            via=via,
            schedule=schedule,
            payload_sha256=(response.sha256 if response else ""),
            mh_hint=bool(candidate.meta.get("seed_in_mh")),
            extra={"slug_from": candidate.meta.get("from_slug", ""),
                   "slug_to": candidate.meta.get("to_slug", ""),
                   "discovered_via": candidate.meta.get("seed_city", "")},
        )]

    @staticmethod
    def _detail_table(body: str) -> dict[str, str]:
        """Read the ``label : value`` rows into canonical field names."""
        doc = parse(body)
        out: dict[str, str] = {}
        for row in doc.find_all(class_prefix="programmaticTable_tableRow__"):
            name_el = row.find(class_prefix="programmaticTable_tableRowName__")
            value_el = row.find(class_prefix="programmaticTable_tableRowValue__")
            if not name_el or not value_el:
                continue
            label = name_el.text.strip().rstrip(":").strip().lower()
            label = label.replace(".", " ")          # "Avg. Bus Duration"
            label = " ".join(label.split())
            field = LABEL_MAP.get(label)
            if field and field not in out:
                out[field] = value_el.text.strip()
        return out

    @staticmethod
    def _stops(body: str) -> list[str]:
        """Stop sequence from the 'Route Details' strip (falls back to [])."""
        doc = parse(body)
        names = [el.text.strip() for el in
                 doc.find_all(class_prefix="routeCityDistanceName")]
        out: list[str] = []
        for name in names:
            if name and name not in out:
                out.append(name)
        return out


def _minutes_from_text(value: str | None) -> int | None:
    """Fallback for duration text such as ``"2 hr 50 min"``."""
    if not value:
        return None
    hours = re.search(r"(\d+)\s*(?:h|hr|hrs|hour)", value, re.I)
    minutes = re.search(r"(\d+)\s*(?:m|min|mins|minute)", value, re.I)
    total = 0
    if hours:
        total += int(hours.group(1)) * 60
    if minutes:
        total += int(minutes.group(1))
    return total or None

