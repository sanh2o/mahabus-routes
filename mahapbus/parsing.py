"""Small, well-tested parsers for the values that show up in bus schedules."""

from __future__ import annotations

import re
from datetime import datetime, timezone

_TIME_RE = re.compile(
    r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*([AaPp]\.?\s?[Mm]\.?)?(?![\d:])"
)
_DURATION_RE = re.compile(
    r"(?:(\d+)\s*d(?:ays?)?)?\s*(?:(\d+)\s*h(?:rs?|ours?)?)?\s*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?",
    re.I,
)
_MONEY_RE = re.compile(r"([\d][\d,]*(?:\.\d+)?)")
_KM_RE = re.compile(r"([\d]+(?:\.\d+)?)\s*(?:km|kms|kilometres|kilometers)\b", re.I)


def parse_time_24h(value: str | None) -> str | None:
    """``"9:45 PM"`` -> ``"21:45"``. Returns ``None`` if it is not a time."""
    if not value:
        return None
    match = _TIME_RE.search(str(value))
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    meridiem = (match.group(3) or "").replace(".", "").replace(" ", "").lower()
    if not meridiem and hour <= 23 and minute <= 59 and match.group(2):
        return f"{hour:02d}:{minute:02d}" if hour or minute else None
    if minute > 59:
        return None
    if meridiem.startswith("p") and hour < 12:
        hour += 12
    elif meridiem.startswith("a") and hour == 12:
        hour = 0
    if hour > 23:
        return None
    return f"{hour:02d}:{minute:02d}"


def time_to_minutes(value: str | None) -> int | None:
    """Minutes since midnight, ``None`` when unparseable."""
    parsed = parse_time_24h(value)
    if not parsed:
        return None
    hh, mm = parsed.split(":")
    return int(hh) * 60 + int(mm)


def parse_duration_minutes(value: str | None) -> int | None:
    """``"2h 50m"`` / ``"12h"`` / ``"1h"`` -> total minutes."""
    if not value:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    match = _DURATION_RE.fullmatch(text.strip())
    if not match or not any(match.groups()):
        # e.g. "2.5 h"
        alt = re.fullmatch(r"(\d+(?:\.\d+)?)\s*h", text)
        if alt:
            return int(float(alt.group(1)) * 60)
        return None
    days, hours, mins = (int(g) if g else 0 for g in match.groups())
    total = days * 24 * 60 + hours * 60 + mins
    return total or None


def parse_money(value: str | None) -> float | None:
    """``"₹ 1,207"`` -> ``1207.0``."""
    if not value:
        return None
    match = _MONEY_RE.search(str(value).replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def parse_km(value: str | None) -> float | None:
    """``"132 km"`` -> ``132.0``."""
    if not value:
        return None
    match = _KM_RE.search(str(value))
    if not match:
        numeric = parse_money(value)
        return numeric
    try:
        return float(match.group(1))
    except ValueError:
        return None


def parse_int(value: str | None) -> int | None:
    """First integer in a string (``"5 buses"`` -> ``5``)."""
    if value is None:
        return None
    match = re.search(r"-?\d+", str(value))
    return int(match.group(0)) if match else None


def split_list(value: str | None, pattern: str = r"[,;/|]") -> list[str]:
    """Split a delimited string into trimmed, non-empty items."""
    if not value:
        return []
    return [item.strip() for item in re.split(pattern, str(value)) if item.strip()]


def utc_now_iso() -> str:
    """Timestamp for ``observed_at`` (UTC, second precision)."""
    return (datetime.now(timezone.utc).replace(microsecond=0)
            .isoformat().replace("+00:00", "Z"))
