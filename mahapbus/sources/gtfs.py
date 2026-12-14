"""MSRTC GTFS feed adapter (stdlib-only, offline-reproducible).

Ingests a GTFS ``.zip`` archive (such as the community-maintained MSRTC feed
from ``reclaimchennai/India_GTFS``, built by OCR of MSRTC's published
divisional bus-stand timetable PDFs) into canonical directional
:class:`~mahapbus.models.RouteRecord` entries with full departure schedules
and stop coordinates.
"""

from __future__ import annotations

import csv
import hashlib
import io
import logging
import os
import statistics
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from ..fetch import HttpClient, Response
from ..models import RouteRecord, Schedule
from .base import Candidate, Source

log = logging.getLogger("mahabus.sources.gtfs")

DEFAULT_GTFS_URL = (
    "https://raw.githubusercontent.com/reclaimchennai/India_GTFS/main/"
    "maharashtra/msrtc/bus.zip"
)
DEFAULT_LOCAL_REL = Path("data/inputs/msrtc_bus_gtfs_2026-11-21.zip")
GTFS_ATTRIBUTION = (
    "MSRTC bus-stand timetables via reclaimchennai/India_GTFS "
    "(reclaim.city, Nov 2026; stops/roads via OpenStreetMap ODbL)"
)
GTFS_LICENSE = "community GTFS (unofficial OCR of MSRTC published timetables; OSM ODbL stops)"


def _parse_gtfs_minutes(t: str) -> int | None:
    """Parse ``HH:MM:SS`` (including >=24:00:00 overnight GTFS times) to minutes."""
    raw = (t or "").strip()
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) < 2:
        return None
    try:
        hh, mm = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if hh < 0 or mm < 0 or mm >= 60:
        return None
    return hh * 60 + mm


def _fmt_hhmm(total_min: int) -> str:
    hh = (total_min // 60) % 24
    mm = total_min % 60
    return f"{hh:02d}:{mm:02d}"


def _read_csv(zf: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    if name not in zf.namelist():
        return []
    raw = zf.read(name).decode("utf-8-sig", errors="replace")
    return list(csv.DictReader(io.StringIO(raw)))


def parse_gtfs_zip(
    zip_path: Path,
    *,
    source_key: str = "msrtc_gtfs",
    source_kind: str = "govt",
    source_url: str = DEFAULT_GTFS_URL,
    source_license: str = GTFS_LICENSE,
    source_attribution: str = GTFS_ATTRIBUTION,
    default_operator: str = "MSRTC",
) -> list[RouteRecord]:
    """Parse a local GTFS ``.zip`` archive into directional :class:`RouteRecord`s."""
    raw_bytes = zip_path.read_bytes()
    digest = hashlib.sha256(raw_bytes).hexdigest()

    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        agencies = {
            row["agency_id"]: row.get("agency_name", "").strip()
            for row in _read_csv(zf, "agency.txt")
            if row.get("agency_id")
        }
        stops = {
            row["stop_id"]: {
                "name": (row.get("stop_name") or "").strip(),
                "lat": row.get("stop_lat", "").strip(),
                "lon": row.get("stop_lon", "").strip(),
            }
            for row in _read_csv(zf, "stops.txt")
            if row.get("stop_id")
        }
        routes = {
            row["route_id"]: row
            for row in _read_csv(zf, "routes.txt")
            if row.get("route_id")
        }
        feed_info = _read_csv(zf, "feed_info.txt")
        feed_version = feed_info[0].get("feed_version", "").strip() if feed_info else ""
        publisher = feed_info[0].get("feed_publisher_name", "").strip() if feed_info else ""

        trips_by_id: dict[str, dict[str, str]] = {}
        for row in _read_csv(zf, "trips.txt"):
            tid = row.get("trip_id")
            if tid and row.get("route_id") in routes:
                trips_by_id[tid] = row

        # Collect ordered stop_times per trip
        trip_stops: dict[str, list[tuple[int, str, str, str]]] = defaultdict(list)
        for row in _read_csv(zf, "stop_times.txt"):
            tid = row.get("trip_id")
            if tid not in trips_by_id:
                continue
            try:
                seq = int(row.get("stop_sequence") or "0")
            except ValueError:
                continue
            trip_stops[tid].append((
                seq,
                row.get("stop_id", ""),
                row.get("departure_time", ""),
                row.get("arrival_time", ""),
            ))

    # Group trips by (route_id, origin_stop_id, dest_stop_id)
    grouped: dict[tuple[str, str, str], dict] = {}
    for tid, st_list in trip_stops.items():
        if len(st_list) < 2:
            continue
        st_list.sort(key=lambda x: x[0])
        origin_id = st_list[0][1]
        dest_id = st_list[-1][1]
        if not origin_id or not dest_id or origin_id == dest_id:
            continue
        origin = stops.get(origin_id)
        dest = stops.get(dest_id)
        if not origin or not dest or not origin["name"] or not dest["name"]:
            continue

        route_id = trips_by_id[tid]["route_id"]
        key = (route_id, origin_id, dest_id)
        bucket = grouped.get(key)
        if bucket is None:
            bucket = {
                "dep_mins": [],
                "durations": [],
                "via_counts": Counter(),
                "trip_count": 0,
            }
            grouped[key] = bucket

        bucket["trip_count"] += 1
        dep_m = _parse_gtfs_minutes(st_list[0][2] or st_list[0][3])
        arr_m = _parse_gtfs_minutes(st_list[-1][3] or st_list[-1][2])
        if dep_m is not None:
            bucket["dep_mins"].append(dep_m)
            if arr_m is not None and arr_m >= dep_m:
                dur = arr_m - dep_m
                if 0 < dur <= 36 * 60:
                    bucket["durations"].append(dur)

        via_names = tuple(
            stops[sid]["name"]
            for _, sid, _, _ in st_list[1:-1]
            if sid in stops and stops[sid]["name"]
        )
        if via_names:
            bucket["via_counts"][via_names] += 1

    records: list[RouteRecord] = []
    for (route_id, origin_id, dest_id), bucket in sorted(grouped.items()):
        rrow = routes[route_id]
        origin = stops[origin_id]
        dest = stops[dest_id]
        agency_id = (rrow.get("agency_id") or "").strip()
        agency_name = agencies.get(agency_id) or default_operator

        dep_mins_sorted = sorted(set(bucket["dep_mins"]))
        departures = [_fmt_hhmm(m) for m in dep_mins_sorted]
        first_dep = departures[0] if departures else None
        last_dep = departures[-1] if departures else None
        dur_min = int(round(statistics.median(bucket["durations"]))) if bucket["durations"] else None
        via = list(bucket["via_counts"].most_common(1)[0][0]) if bucket["via_counts"] else []

        sched = Schedule(
            first_departure=first_dep,
            last_departure=last_dep,
            departures=departures,
            duration_minutes=dur_min,
            buses_per_day=bucket["trip_count"],
        )

        extra = {
            "gtfs_route_id": route_id,
            "gtfs_feed_version": feed_version,
            "gtfs_publisher": publisher,
            "from_stop_id": origin_id,
            "to_stop_id": dest_id,
            "times_estimated_after_origin": True,
        }
        try:
            if origin["lat"] and origin["lon"]:
                extra["from_coords"] = [float(origin["lat"]), float(origin["lon"])]
            if dest["lat"] and dest["lon"]:
                extra["to_coords"] = [float(dest["lat"]), float(dest["lon"])]
        except ValueError:
            pass

        rec = RouteRecord.build(
            operator_name=agency_name,
            operator_code=default_operator if agency_id.upper() == "MSRTC" else "",
            from_place=origin["name"],
            to_place=dest["name"],
            source_key=source_key,
            source_kind=source_kind,
            source_url=source_url,
            source_license=source_license,
            source_attribution=source_attribution,
            route_ref=(rrow.get("route_short_name") or "").strip(),
            route_name=(rrow.get("route_long_name") or "").strip(),
            via=via,
            schedule=sched,
            payload_sha256=digest,
            extra=extra,
            mh_hint=True,
        )
        records.append(rec)

    return records


class MsrtcGtfsSource(Source):
    key = "msrtc_gtfs"
    kind = "govt"
    title = "MSRTC statewide timetables via community GTFS (reclaimchennai/India_GTFS)"
    license = GTFS_LICENSE
    attribution = GTFS_ATTRIBUTION
    note = (
        "Reads a local MSRTC GTFS .zip via --gtfs-file (default: "
        "data/inputs/msrtc_bus_gtfs_2026-11-21.zip). Built from OCR of MSRTC's "
        "31 divisional bus-stand timetable PDFs (~2,800 routes, ~13,500 daily trips)."
    )

    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("MAHABUS_GTFS_FILE") or None

    def _resolve_zip(self) -> Path:
        if self.path:
            return Path(self.path).expanduser().resolve()
        # Look relative to cwd or package root
        for base in (Path.cwd(), Path(__file__).resolve().parent.parent.parent):
            cand = (base / DEFAULT_LOCAL_REL).resolve()
            if cand.is_file():
                return cand
        return (Path.cwd() / DEFAULT_LOCAL_REL).resolve()

    def discover(self, client: HttpClient):
        local = self._resolve_zip()
        log.info("MSRTC GTFS: reading local archive %s (no network)", local)
        yield Candidate(
            url=local.as_uri(),
            ttl_days=0,
            meta={"stage": "gtfs_zip", "zip_path": str(local)},
        )

    def parse(
        self,
        candidate: Candidate,
        body: str,
        response: Response | None = None,
    ) -> Iterable[RouteRecord]:
        zip_path = Path(candidate.meta["zip_path"])
        return parse_gtfs_zip(
            zip_path,
            source_key=self.key,
            source_kind=self.kind,
            source_url=DEFAULT_GTFS_URL,
            source_license=self.license,
            source_attribution=self.attribution,
            default_operator="MSRTC",
        )
