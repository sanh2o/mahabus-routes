"""Adapter registry."""

from __future__ import annotations

from .base import Candidate, Source, SourceResult
from .gtfs import MsrtcGtfsSource
from .ktcl import KtclSource
from .msrtc import MsrtcSource
from .osm import OsmSource
from .zingbus import ZingbusSource

#: key -> class. Keys are what ``--sources`` accepts.
REGISTRY: dict[str, type[Source]] = {
    "msrtc": MsrtcSource,
    "msrtc_gtfs": MsrtcGtfsSource,
    "osm": OsmSource,
    "zingbus": ZingbusSource,
    "ktcl": KtclSource,
}

#: Sensible default run: the two sources that are reachable and parseable here,
#: plus the official govt adapters (which report their own status).
DEFAULT_SOURCES = ("osm", "zingbus", "msrtc_gtfs")


def build(keys: list[str] | tuple[str, ...] | None = None,
          osm_file: str | None = None,
          gtfs_file: str | None = None) -> list[Source]:
    """Instantiate sources by key (default: :data:`DEFAULT_SOURCES`)."""
    selected = list(keys or DEFAULT_SOURCES)
    unknown = [key for key in selected if key not in REGISTRY]
    if unknown:
        raise KeyError(
            f"unknown source(s): {', '.join(unknown)}. "
            f"available: {', '.join(sorted(REGISTRY))}"
        )
    sources: list[Source] = []
    for key in selected:
        if key == "osm":
            sources.append(OsmSource(path=osm_file))
        elif key == "msrtc_gtfs":
            sources.append(MsrtcGtfsSource(path=gtfs_file))
        else:
            sources.append(REGISTRY[key]())
    return sources


__all__ = [
    "Candidate",
    "Source",
    "SourceResult",
    "REGISTRY",
    "DEFAULT_SOURCES",
    "build",
]
