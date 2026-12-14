"""Deterministic identity for bus routes.

The ``uid`` is the single source of truth for "have I already got this route?".
It is derived from *semantic* fields, not from the URL or the source, so:

* the same route seen twice in one page yields one record,
* a re-scrape next week yields the same uid (idempotent),
* the same route found by two different sources collapses into one.

Rules
-----
``uid = "mhbus:" + sha256(v1 | operator | ref | from | to)[:20]``

``ref`` is the public route number when the source provides one (BEST "A 13",
PMPML "256"). When a source has no route number the ref slot stays empty and
identity falls back to the operator plus the two endpoints.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

IDENTITY_VERSION = 1
UID_PREFIX = "mhbus:"

#: Words that describe *where* a bus stands, not *which* place it is. Dropping
#: them lets "Balewadi Depot" and "Balewadi" match without merging "Pune" with
#: "Pune Station" (a bare "station" is meaningful and is kept).
_STOP_SUFFIXES = (
    "bus stand", "bus station", "bus stop", "bus depot", "bus terminal",
    "st stand", "stn", "depot", "terminal", "bs", "stand",
)

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_WS_RE = re.compile(r"\s+", re.UNICODE)

#: Operator aliases -> canonical short code. Keys are already normalised with
#: :func:`normalize_text` (lowercase, punctuation-free).
OPERATOR_ALIASES: dict[str, str] = {
    # --- Maharashtra state / municipal undertakings (govt) ---
    "msrtc": "MSRTC",
    "maharashtra state road transport corporation": "MSRTC",
    "maharashtra state road transport": "MSRTC",
    "st": "MSRTC",
    "m s r t c": "MSRTC",
    "best": "BEST",
    "best undertaking": "BEST",
    "brihanmumbai electric supply and transport undertaking": "BEST",
    "brihanmumbai electric supply transport undertaking": "BEST",
    "the brihanmumbai electric supply transport undertaking": "BEST",
    "the brihanmumbai electric supply and transport undertaking": "BEST",
    "brihanmumbai electric supply and transport": "BEST",
    "pmpml": "PMPML",
    "pune mahanagar parivahan mahamandal ltd": "PMPML",
    "pune mahanagar parivahan mahamandal limited": "PMPML",
    "pune mahanagar parivahan mahamandal": "PMPML",
    "tmt": "TMT",
    "thane municipal transport": "TMT",
    "thane muncipal transport": "TMT",  # common OSM typo
    "thane municipal transport undertaking": "TMT",
    "nmmt": "NMMT",
    "navi mumbai municipal transport": "NMMT",
    "kdmt": "KDMT",
    "kalyan dombivli municipal transport": "KDMT",
    "mbmt": "MBMT",
    "mira bhayander municipal transport": "MBMT",
    "mira bhayander municipal corporation": "MBMT",
    # --- other state undertakings (govt) ---
    "ktcl": "KTCL",
    "kadamba": "KTCL",
    "kadamba transport corporation": "KTCL",
    "kadamba transport corporation limited": "KTCL",
    "ksrtc": "KSRTC",
    "karnataka state road transport corporation": "KSRTC",
    "gsrtc": "GSRTC",
    "gujarat state road transport corporation": "GSRTC",
    "apsrtc": "APSRTC",
    "andhra pradesh state road transport corporation": "APSRTC",
    "tsrtc": "TSRTC",
    "telangana state road transport corporation": "TSRTC",
    # --- private operators ---
    "zingbus": "ZINGBUS",
    "zing bus": "ZINGBUS",
    "gozing technology private limited": "ZINGBUS",
    "paulo": "PAULO",
    "paulo travels": "PAULO",
    "maharaja paulo travels": "PAULO",
    "vrl": "VRL",
    "vrl travels": "VRL",
    "vijayanand travels": "VRL",
    "orange": "ORANGE",
    "orange travels": "ORANGE",
    "sharma": "SHARMA",
    "sharma transports": "SHARMA",
    "srs": "SRS",
    "srs travels": "SRS",
    "neeta": "NEETA",
    "neeta travels": "NEETA",
}

#: Canonical codes that represent government bodies.
GOVT_OPERATORS = frozenset(
    {"MSRTC", "BEST", "PMPML", "TMT", "NMMT", "KDMT", "MBMT",
     "KTCL", "KSRTC", "GSRTC", "APSRTC", "TSRTC"}
)


def normalize_text(value: str | None) -> str:
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    if not value:
        return ""
    text = unicodedata.normalize("NFKD", str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("&", " and ")
    text = _PUNCT_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip().lower()
def normalize_place(value: str | None) -> str:
    """Normalise a stop/city name for identity purposes."""
    text = normalize_text(value)
    if not text:
        return ""
    changed = True
    while changed:
        changed = False
        for suffix in _STOP_SUFFIXES:
            if text.endswith(" " + suffix):
                text = text[: -(len(suffix) + 1)].strip()
                changed = True
    return text


def normalize_ref(value: str | None) -> str:
    """Normalise a route number ("bus 256" -> "256", "a 13" -> "A 13")."""
    if not value:
        return ""
    text = _WS_RE.sub(" ", str(value)).strip().upper()
    text = re.sub(r"^(BUS|ROUTE|SERVICE)\s*[#:]?\s*", "", text)
    text = text.strip(" -#:")
    # "0256" and "256" are the same route in practice.
    if text.isdigit():
        text = str(int(text))
    return text


def canonical_operator(value: str | None) -> tuple[str, bool]:
    """Map a free-text operator name to ``(code, known)``.

    Unknown operators keep a readable SLUG so they are still stable across runs
    (``"Sai Travels"`` -> ``"SAI-TRAVELS"``), with ``known=False`` so the caller
    can flag it for curation.
    """
    norm = normalize_text(value)
    if not norm:
        return "", False
    if norm in OPERATOR_ALIASES:
        return OPERATOR_ALIASES[norm], True
    for junk in (" limited", " ltd", " pvt ltd", " private limited",
                 " corporation", " undertaking"):
        if norm.endswith(junk):
            trimmed = norm[: -len(junk)]
            if trimmed in OPERATOR_ALIASES:
                return OPERATOR_ALIASES[trimmed], True
    return re.sub(r"[^A-Z0-9]+", "-", norm.upper()).strip("-"), False


def derive_ref_from_name(name: str | None) -> str:
    """Pull a route number out of a route *name*.

    Handles the shapes that occur in practice:
    ``"Bus 256: Balewadi Depot => Pune Station"``, ``"AS 13"``, ``"81"``.
    """
    text = name or ""
    match = re.search(
        r"\b(?:bus|route|service)\s*(?:no\.?)?\s*([A-Z]{0,3}\s?\d+[A-Z]?)\b",
        text,
        re.I,
    )
    if match:
        return normalize_ref(match.group(1))
    match = re.match(r"^\s*([A-Z]{1,3}\s?\d{1,4}[A-Z]?)\s*[:.\-]", text)
    if match:
        return normalize_ref(match.group(1))
    stripped = normalize_ref(text)
    if stripped and re.fullmatch(r"[A-Z]{0,3}\s?\d{1,4}[A-Z]?", stripped):
        return stripped
    return ""


def ref_identity_key(value: str | None) -> str:
    """Whitespace-insensitive form of a route number, for identity only.

    ``"A 13"`` and ``"a13"`` are the same BEST route, so the uid must not
    depend on the spacing. The human-facing ``ref`` keeps its formatting.
    """
    return re.sub(r"\s+", "", normalize_ref(value))


def route_uid(
    operator_code: str,
    route_ref: str,
    from_place: str,
    to_place: str,
) -> str:
    """Compute the stable uid for a route (direction-sensitive)."""
    parts = [
        str(IDENTITY_VERSION),
        normalize_text(operator_code),
        ref_identity_key(route_ref),
        normalize_place(from_place),
        normalize_place(to_place),
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:20]
    return f"{UID_PREFIX}{digest}"


def identity_components(
    operator_code: str,
    route_ref: str,
    from_place: str,
    to_place: str,
) -> dict[str, str]:
    """Human-readable view of what the uid was computed from."""
    return {
        "algorithm": f"sha256-v{IDENTITY_VERSION}",
        "operator": normalize_text(operator_code),
        "route_ref": normalize_ref(route_ref),
        "from": normalize_place(from_place),
        "to": normalize_place(to_place),
    }


def content_sha256(payload: bytes | str) -> str:
    """Hash of a raw payload, so unchanged pages are detectable."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8", "replace")
    return hashlib.sha256(payload).hexdigest()

