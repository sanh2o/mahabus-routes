"""The canonical route record."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import SCHEMA_VERSION
from . import gazetteer
from .identity import (
    GOVT_OPERATORS,
    canonical_operator,
    derive_ref_from_name,
    identity_components,
    normalize_ref,
    route_uid,
)
from .parsing import utc_now_iso


@dataclass
class Schedule:
    """Everything a source tells us about *when* the bus runs.

    All fields are optional: a route relation with no timetable is still a
    useful route record.
    """

    first_departure: str | None = None
    last_departure: str | None = None
    departures: list[str] = field(default_factory=list)
    duration_minutes: int | None = None
    distance_km: float | None = None
    fare_min: float | None = None
    fare_max: float | None = None
    currency: str = "INR"
    buses_per_day: int | None = None
    bus_types: list[str] = field(default_factory=list)
    amenities: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not any(
            [
                self.first_departure, self.last_departure, self.departures,
                self.duration_minutes, self.distance_km, self.fare_min,
                self.fare_max, self.buses_per_day, self.bus_types,
                self.amenities,
            ]
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "first_departure": self.first_departure,
            "last_departure": self.last_departure,
            "departures": list(self.departures),
            "duration_minutes": self.duration_minutes,
            "distance_km": self.distance_km,
            "fare_min": self.fare_min,
            "fare_max": self.fare_max,
            "currency": self.currency,
            "buses_per_day": self.buses_per_day,
            "bus_types": list(self.bus_types),
            "amenities": list(self.amenities),
        }



@dataclass
class RouteRecord:
    """One bus route, uniquely identified by ``uid``."""

    operator_code: str
    operator_name: str
    from_place: str
    to_place: str
    source_key: str
    source_kind: str          # "govt" | "private"
    source_url: str
    source_license: str
    source_attribution: str
    route_ref: str = ""
    route_name: str = ""
    via: list[str] = field(default_factory=list)
    roundtrip: bool | None = None
    schedule: Schedule = field(default_factory=Schedule)
    operator_known: bool = True
    observed_at: str = ""
    payload_sha256: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    uid: str = ""
    #: set when the *discovery* itself proves a Maharashtra endpoint (e.g. the
    #: route was listed on a Maharashtra city page)
    mh_hint: bool = False

    # -- construction ----------------------------------------------------
    @classmethod
    def build(
        cls,
        *,
        operator_name: str,
        from_place: str,
        to_place: str,
        source_key: str,
        source_kind: str,
        source_url: str,
        source_license: str,
        source_attribution: str,
        route_ref: str = "",
        route_name: str = "",
        via: list[str] | None = None,
        roundtrip: bool | None = None,
        schedule: Schedule | None = None,
        payload_sha256: str = "",
        extra: dict[str, Any] | None = None,
        operator_code: str = "",
        mh_hint: bool = False,
    ) -> "RouteRecord":
        if operator_code:
            code, known = operator_code, operator_code in GOVT_OPERATORS
        else:
            code, known = canonical_operator(operator_name)
        ref = normalize_ref(route_ref) or derive_ref_from_name(route_name)
        record = cls(
            operator_code=code,
            operator_name=(operator_name or code).strip(),
            from_place=(from_place or "").strip(),
            to_place=(to_place or "").strip(),
            source_key=source_key,
            source_kind=source_kind,
            source_url=source_url,
            source_license=source_license,
            source_attribution=source_attribution,
            route_ref=ref,
            route_name=route_name or "",
            via=list(via or []),
            roundtrip=roundtrip,
            schedule=schedule or Schedule(),
            operator_known=known,
            observed_at=utc_now_iso(),
            payload_sha256=payload_sha256,
            extra=dict(extra or {}),
            mh_hint=mh_hint,
        )
        record.uid = route_uid(code, ref, record.from_place, record.to_place)
        return record

    # -- derived state ---------------------------------------------------
    @property
    def operator_type(self) -> str:
        return "govt" if self.operator_code in GOVT_OPERATORS else "private"

    @property
    def scope(self) -> str:
        return gazetteer.scope_with_basis(
            self.from_place, self.to_place, self.operator_code, self.mh_hint
        )[0]

    @property
    def scope_basis(self) -> str:
        return gazetteer.scope_with_basis(
            self.from_place, self.to_place, self.operator_code, self.mh_hint
        )[1]

    def completeness(self) -> int:
        """0-100: how much of the record is actually filled in."""
        checks = [
            bool(self.from_place), bool(self.to_place), bool(self.operator_code),
            bool(self.route_ref) or bool(self.route_name), bool(self.via),
            bool(self.schedule.first_departure),
            bool(self.schedule.last_departure),
            bool(self.schedule.duration_minutes), bool(self.schedule.distance_km),
            bool(self.schedule.fare_min),
        ]
        return int(100 * sum(checks) / len(checks))

    # -- serialisation ---------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "uid": self.uid,
            "identity": identity_components(
                self.operator_code, self.route_ref, self.from_place, self.to_place
            ),
            "source": {
                "key": self.source_key,
                "kind": self.source_kind,
                "url": self.source_url,
                "license": self.source_license,
                "attribution": self.source_attribution,
            },
            "operator": {
                "code": self.operator_code,
                "name": self.operator_name,
                "type": self.operator_type,
                "known": self.operator_known,
            },
            "route": {
                "ref": self.route_ref,
                "name": self.route_name,
                "from": self.from_place,
                "to": self.to_place,
                "via": list(self.via),
                "roundtrip": self.roundtrip,
            },
            "schedule": None if self.schedule.is_empty() else self.schedule.to_dict(),
            "scope": {
                "classification": self.scope,
                "basis": self.scope_basis,
                "maharashtra_endpoints": gazetteer.maharashtra_endpoints(
                    self.from_place, self.to_place
                ),
                "out_of_state": [
                    code
                    for code in (
                        gazetteer.out_of_state(self.from_place),
                        gazetteer.out_of_state(self.to_place),
                    )
                    if code
                ],
            },
            "completeness": self.completeness(),
            "observed_at": self.observed_at,
            "payload_sha256": self.payload_sha256,
            "extra": self.extra,
        }

