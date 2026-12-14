"""OpenStreetMap bus-route relations inside Maharashtra (Overpass API).

Why OSM
-------
It is the only machine-readable, openly licensed (ODbL) inventory of *actual*
bus routes inside Maharashtra that is reachable without agreeing to a booking
site's terms. Each route is an OSM relation carrying ``operator``, ``ref``,
``from``/``to`` and sometimes ``via`` - exactly the route-level facts asked for.
Coverage is strongest for the municipal undertakings (BEST in Mumbai, TMT in
Thane, PMPML in Pune, NMMT in Navi Mumbai), which are government bodies; where
an MSRTC or private-operator route is mapped, it is captured too.

Politeness
----------
One Overpass query per run (``out tags``, no geometry), cached for a week, with
a 30 s minimum gap, which is well inside the Overpass usage policy.

Attribution
-----------
Data (c) OpenStreetMap contributors, available under the Open Database Licence.
That string is carried on every record (``source.attribution``).
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.parse
from pathlib import Path

from ..fetch import HttpClient, Response, SourceUnavailable
from ..identity import (
    derive_ref_from_name,
    normalize_ref,
    normalize_text,
)
from ..models import RouteRecord, Schedule
from .base import Candidate, Source

log = logging.getLogger("mahabus.sources.osm")

#: Public Overpass instances, tried in order. ``overpass-api.de`` publishes
#: ``Disallow: /api/`` in robots.txt, so it is listed but will be skipped by the
#: robots check rather than used without permission. ``overpass.osm.ch`` has no
#: robots.txt (404 -> no rules) and does answer the query.
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.osm.ch/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)

#: Relations whose members lie in Maharashtra. ``out tags`` keeps the response
#: small - we want the tags, not the geometry.
OVERPASS_QUERY = """
[out:json][timeout:180];
area["ISO3166-2"="IN-MH"]->.mh;
rel(area.mh)["route"="bus"];
out tags;
""".strip()

OSM_LICENSE = "ODbL-1.0"
OSM_ATTRIBUTION = "(c) OpenStreetMap contributors, ODbL 1.0"


def _endpoints() -> tuple[str, ...]:
    """Overridable with MAHABUS_OVERPASS_URLS (comma separated)."""
    override = os.environ.get("MAHABUS_OVERPASS_URLS", "").strip()
    if override:
        return tuple(url.strip() for url in override.split(",") if url.strip())
    return OVERPASS_ENDPOINTS


def _endpoints_from_name(name: str) -> tuple[str, str]:
    """Best-effort ``from``/``to`` from names like ``"Bus 81: A => B"``."""
    if not name:
        return "", ""
    for separator in ("=>", "→", "->", " to "):
        if separator in name:
            left, _, right = name.partition(separator)
            left = re.sub(r"^.*?[:\-]", "", left).strip() if ":" in left else left.strip()
            return left.strip(), right.strip()
    return "", ""


class OsmSource(Source):
    key = "osm"
    kind = "govt"
    title = "OpenStreetMap bus route relations (Maharashtra)"
    license = OSM_LICENSE
    attribution = OSM_ATTRIBUTION
    note = ("Live Overpass query (first instance whose robots.txt permits "
            "it), or a saved Overpass export via --osm-file. Route relations "
            "inside Maharashtra, cached 7 days.")

    def __init__(self, path: str | None = None):
        #: When set, parse a local Overpass/OSM JSON export instead of querying.
        self.path = path or os.environ.get("MAHABUS_OSM_FILE") or None

    def discover(self, client: HttpClient):
        """Yield a local export if given, else the first permitted endpoint."""
        if self.path:
            local = Path(self.path).expanduser().resolve()
            log.info("OSM: reading local export %s (no network)", local)
            yield Candidate(url=local.as_uri(), ttl_days=0,
                            meta={"stage": "file", "endpoint": str(local)})
            return
        chosen = None
        refused: list[str] = []
        for endpoint in _endpoints():
            try:
                if client.allowed(endpoint):
                    chosen = endpoint
                    break
                refused.append(endpoint)
                log.info("robots.txt disallows %s; trying next instance", endpoint)
            except SourceUnavailable as exc:
                refused.append(f"{endpoint} ({exc})")
                continue
        if chosen is None:
            raise SourceUnavailable(
                "no Overpass instance permits API access from here: "
                + "; ".join(refused)
                + ". Export the query once and pass --osm-file PATH."
            )
        yield Candidate(
            url=chosen,
            method="POST",
            body=urllib.parse.urlencode({"data": OVERPASS_QUERY}).encode(),
            content_type="application/x-www-form-urlencoded",
            ttl_days=7,
            min_interval=30.0,   # Overpass asks clients to be conservative
            meta={"stage": "live", "query": OVERPASS_QUERY, "endpoint": chosen},
        )

    def parse(self, candidate: Candidate, body: str,
              response: Response | None = None):
        try:
            payload = json.loads(body)
        except ValueError:
            log.warning("OSM response was not JSON (%d bytes)", len(body))
            return []
        elements = payload.get("elements") or []
        records: list[RouteRecord] = []
        for element in elements:
            if element.get("type") != "relation":
                continue
            record = self._record_from_tags(element, candidate)
            if record is not None:
                records.append(record)
        log.info("OSM: %d relations -> %d routes", len(elements), len(records))
        return records

    def _record_from_tags(self, element: dict, candidate: Candidate) -> RouteRecord | None:
        tags = element.get("tags") or {}
        operator = tags.get("operator") or tags.get("network") or ""
        if not normalize_text(operator):
            return None

        from_place = tags.get("from", "").strip()
        to_place = tags.get("to", "").strip()
        if not (from_place and to_place):
            name_from, name_to = _endpoints_from_name(tags.get("name", ""))
            from_place = from_place or name_from
            to_place = to_place or name_to
        if not (from_place and to_place):
            return None

        route_ref = normalize_ref(tags.get("ref", "")) or derive_ref_from_name(
            tags.get("name", "")
        )
        via = [part.strip() for part in re.split(r"[;]", tags.get("via", ""))
               if part.strip()]

        roundtrip = None
        if tags.get("roundtrip"):
            roundtrip = tags["roundtrip"].lower() == "yes"

        osm_id = element.get("id")
        relation_url = f"https://www.openstreetmap.org/relation/{osm_id}" if osm_id else ""

        return RouteRecord.build(
            operator_name=operator,
            from_place=from_place,
            to_place=to_place,
            source_key=self.key,
            source_kind=self.kind,
            source_url=relation_url or OVERPASS_ENDPOINT,
            source_license=self.license,
            source_attribution=self.attribution,
            route_ref=route_ref,
            route_name=tags.get("name", ""),
            via=via,
            roundtrip=roundtrip,
            schedule=Schedule(),   # OSM rarely carries departure times
            extra={
                "osm_type": "relation",
                "osm_id": osm_id,
                "osm_url": relation_url,
                "network": tags.get("network", ""),
                "network_wikidata": tags.get("network:wikidata", ""),
                "name_mr": tags.get("name:mr", ""),
                "public_transport_version": tags.get("public_transport:version", ""),
                "check_date": tags.get("check_date", ""),
                "via_endpoint": candidate.meta.get("endpoint", ""),
            },
        )
