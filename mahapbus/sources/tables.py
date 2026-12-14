"""Generic HTML timetable-table parser.

Government transport sites publish timetables as HTML tables with slightly
different column names. Rather than write a brittle parser per site, this
module recognises a header row (``From``, ``To``, ``Dep``, ``Arr``, ``Route No``,
...) and maps columns onto route fields.

If a table cannot be recognised, **no records are produced** - the adapter logs
it and moves on. Nothing is inferred or invented.
"""

from __future__ import annotations

import logging
import re

from ..htmlutil import Element, parse
from ..identity import normalize_place
from ..models import RouteRecord, Schedule
from ..parsing import (
    parse_duration_minutes,
    parse_money,
    parse_time_24h,
    split_list,
)

log = logging.getLogger("mahabus.tables")

#: header alias -> canonical field
COLUMN_ALIASES: dict[str, str] = {
    "from": "from", "source": "from", "origin": "from", "from station": "from",
    "from stop": "from", "from place": "from", "boarding point": "from",
    "to": "to", "destination": "to", "to station": "to", "to stop": "to",
    "to place": "to", "dropping point": "to",
    "route": "route_ref", "route no": "route_ref", "route no.": "route_ref",
    "route number": "route_ref", "service": "route_ref",
    "service no": "route_ref", "service no.": "route_ref",
    "bus no": "route_ref", "bus number": "route_ref",
    "s no": None, "sr no": None, "sr. no.": None, "s.no": None,
    "dep": "departure", "departure": "departure", "dep time": "departure",
    "departure time": "departure", "start time": "departure",
    "arr": "arrival", "arrival": "arrival", "arr time": "arrival",
    "arrival time": "arrival", "reach time": "arrival",
    "via": "via", "route via": "via", "stops": "via",
    "bus type": "bus_type", "type": "bus_type", "service type": "bus_type",
    "class": "bus_type",
    "duration": "duration", "journey time": "duration",
    "travel time": "duration", "time": "duration_time",
    "fare": "fare", "adult fare": "fare", "ticket fare": "fare",
    "operator": "operator", "corporation": "operator", "depot": "operator",
    "distance": "distance", "kms": "distance", "km": "distance",
}


def _norm_header(text: str) -> str:
    text = text.lower().replace("&nbsp;", " ")
    text = re.sub(r"[^a-z0-9.\s/]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _row_cells(row: Element) -> list[str]:
    return [cell.text.strip() for cell in row.children
            if isinstance(cell, Element) and cell.tag in ("td", "th")]


def _header_map(cells: list[str]) -> dict[int, str]:
    mapping: dict[int, str] = {}
    for index, text in enumerate(cells):
        field = COLUMN_ALIASES.get(_norm_header(text))
        if field:
            mapping[index] = field
    return mapping


def parse_timetable_table(
    html: str,
    *,
    source_key: str,
    source_kind: str,
    source_url: str,
    source_license: str,
    source_attribution: str,
    default_operator: str,
    default_from: str = "",
    default_to: str = "",
    payload_sha256: str = "",
) -> list[RouteRecord]:
    """Extract routes from every recognisable timetable table on a page."""
    doc = parse(html)
    records: list[RouteRecord] = []
    for table in doc.find_all("table"):
        rows = [row for row in table.find_all("tr") if _row_cells(row)]
        if len(rows) < 2:
            continue
        mapping: dict[int, str] = {}
        header_index = -1
        for index, row in enumerate(rows[:3]):
            candidate = _header_map(_row_cells(row))
            if "from" in candidate.values() and "to" in candidate.values():
                mapping, header_index = candidate, index
                break
            if len(candidate) >= 3 and not mapping:
                mapping, header_index = candidate, index
        if not mapping or header_index < 0:
            continue

        for row in rows[header_index + 1:]:
            cells = _row_cells(row)
            if not cells:
                continue
            values = {field: cells[i] for i, field in mapping.items()
                      if i < len(cells)}
            from_place = (values.get("from", "") or "").strip() or default_from
            to_place = (values.get("to", "") or "").strip() or default_to
            if not (from_place and to_place):
                continue
            operator = values.get("operator") or default_operator
            departure = parse_time_24h(values.get("departure"))
            arrival = parse_time_24h(values.get("arrival"))
            duration = (
                parse_duration_minutes(values.get("duration"))
                or parse_duration_minutes(values.get("duration_time"))
            )
            records.append(RouteRecord.build(
                operator_name=operator,
                from_place=from_place,
                to_place=to_place,
                source_key=source_key,
                source_kind=source_kind,
                source_url=source_url,
                source_license=source_license,
                source_attribution=source_attribution,
                route_ref=values.get("route_ref", ""),
                via=split_list(values.get("via")),
                schedule=Schedule(
                    first_departure=departure,
                    duration_minutes=duration,
                    fare_min=parse_money(values.get("fare")),
                    bus_types=split_list(values.get("bus_type")),
                ),
                payload_sha256=payload_sha256,
                extra={"arrival_time": arrival} if arrival else {},
            ))
    if not records:
        log.info("no recognisable timetable table in %s", source_url)
    return records

