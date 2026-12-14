"""The source framework.

A source only has to answer two questions:

``discover(client)``
    which URLs are worth looking at (an index page, a sitemap, an API query)

``parse(candidate, body, response)``
    what routes are described by that payload

Everything else - pacing, robots, conditional GET, de-duplication, scope
filtering, accounting - is handled once, here, so every adapter behaves the same
way and "don't repeat work" is not re-implemented per site.
"""

from __future__ import annotations

import logging
import urllib.parse
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator

from ..config import Settings
from ..fetch import (
    BlockedBySite,
    BudgetExhausted,
    CacheMiss,
    FetchError,
    HttpClient,
    RateLimited,
    RobotsDisallowed,
    Response,
    SourceUnavailable,
)
from ..gazetteer import scope_with_basis
from ..models import RouteRecord
from ..store import RouteStore

log = logging.getLogger("mahabus.sources")


@dataclass
class Candidate:
    """A URL to fetch, plus whatever the parser needs to know about it."""

    url: str
    kind: str = ""          # optional override: govt | private
    ttl_days: float | None = None
    min_interval: float | None = None
    method: str = "GET"
    body: bytes | None = None
    content_type: str = "application/x-www-form-urlencoded"
    meta: dict = field(default_factory=dict)


@dataclass
class SourceResult:
    """Per-source accounting for the run report."""

    key: str
    kind: str
    title: str
    status: str = "ok"                       # ok | partial | unavailable | blocked
    discovered: int = 0
    fetched: int = 0
    skipped: int = 0
    from_cache: int = 0
    from_file: int = 0
    records_parsed: int = 0
    records_in_scope: int = 0
    records_new: int = 0
    records_duplicate: int = 0
    records_out_of_scope: int = 0
    errors: list[str] = field(default_factory=list)

    def note_error(self, message: str) -> None:
        if message not in self.errors:
            self.errors.append(message)

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "discovered": self.discovered,
            "fetched": self.fetched,
            "skipped_fresh": self.skipped,
            "parsed_from_disk_cache": self.from_cache,
            "parsed_from_file": self.from_file,
            "records_parsed": self.records_parsed,
            "records_in_scope": self.records_in_scope,
            "records_new": self.records_new,
            "records_duplicate": self.records_duplicate,
            "records_out_of_scope": self.records_out_of_scope,
            "errors": self.errors[:10],
        }


class Source(ABC):
    """Base class for adapters."""

    key: str = ""
    kind: str = "govt"            # default family; candidates may override
    title: str = ""
    license: str = ""
    attribution: str = ""
    #: shown by ``mahabus sources``; explains expected availability
    note: str = ""

    @abstractmethod
    def discover(self, client: HttpClient) -> Iterator[Candidate]:
        """Yield candidate URLs, cheaply, without fetching everything."""

    @abstractmethod
    def parse(self, candidate: Candidate, body: str,
              response: Response | None = None) -> Iterable[RouteRecord]:
        """Turn one payload into route records."""

    # -- generic driver --------------------------------------------------
    def expand(self, candidate: Candidate, body: str,
               response: Response | None) -> Iterable[Candidate]:
        """Optional: yield further candidates found inside a payload."""
        return ()

    def collect(self, client: HttpClient, settings: Settings,
                store: RouteStore) -> SourceResult:
        result = SourceResult(key=self.key, kind=self.kind, title=self.title)
        try:
            queue: deque[Candidate] = deque(self.discover(client))
        except (SourceUnavailable, BlockedBySite, RateLimited) as exc:
            result.status = "unavailable"
            result.note_error(str(exc))
            log.warning("[%s] discovery failed: %s", self.key, exc)
            return result
        except FetchError as exc:
            result.status = "error"
            result.note_error(str(exc))
            return result

        result.discovered = len(queue)
        seen_urls: set[str] = set()
        fatal = False

        while queue:
            candidate = queue.popleft()
            if candidate.url in seen_urls:
                continue
            seen_urls.add(candidate.url)
            if fatal:
                break
            if settings.max_records and result.records_new >= settings.max_records:
                log.info("[%s] record cap reached", self.key)
                break

            body: str | None = None
            response: Response | None = None
            try:
                if candidate.url.startswith("file://"):
                    # Local payload (e.g. an Overpass export): no network at all.
                    local = Path(urllib.parse.urlsplit(candidate.url).path)
                    if not local.exists():
                        result.note_error(f"file not found: {local}")
                        continue
                    body = local.read_text(encoding="utf-8", errors="replace")
                    result.fetched += 1
                    result.from_file += 1
                elif candidate.method.upper() == "POST":
                    response = client.post(
                        candidate.url,
                        candidate.body or b"",
                        candidate.content_type,
                        ttl_days=candidate.ttl_days,
                        min_interval=candidate.min_interval,
                    )
                else:
                    response = client.get(
                        candidate.url,
                        ttl_days=candidate.ttl_days,
                        min_interval=candidate.min_interval,
                    )
            except RobotsDisallowed as exc:
                result.note_error(f"robots.txt: {exc}")
                log.info("[%s] robots-disallowed, skipping %s", self.key, candidate.url)
                continue
            except CacheMiss:
                result.note_error(f"offline cache miss: {candidate.url}")
                continue
            except BudgetExhausted as exc:
                result.note_error(str(exc))
                result.status = "partial"
                log.warning("[%s] stopping: %s", self.key, exc)
                break
            except SourceUnavailable as exc:
                result.status = "unavailable"
                result.note_error(str(exc))
                log.warning("[%s] stopping: %s", self.key, exc)
                fatal = True
                break
            except (BlockedBySite, RateLimited) as exc:
                result.status = "blocked"
                result.note_error(str(exc))
                log.warning("[%s] stopping: %s", self.key, exc)
                fatal = True
                break

            if body is not None:
                # Local file payload: already loaded above, nothing to decide.
                pass
            elif response.not_modified:
                # Fresh in the ledger: parse the cached copy instead of
                # re-downloading. No network access, no duplicated data.
                body = client.cached_body(candidate.url)
                if body is None:
                    result.skipped += 1
                    continue
                result.from_cache += 1
            else:
                if response.status != 200:
                    result.note_error(f"HTTP {response.status} for {candidate.url}")
                    continue
                result.fetched += 1
                body = response.body

            try:
                records = list(self.parse(candidate, body or "", response))
            except Exception as exc:  # a parser bug must not kill the run
                result.note_error(f"parse error on {candidate.url}: {exc}")
                log.exception("[%s] parse error", self.key)
                continue

            result.records_parsed += len(records)
            in_scope: list[RouteRecord] = []
            for record in records:
                if candidate.kind:
                    record.source_kind = candidate.kind
                if settings.require_maharashtra:
                    classification = scope_with_basis(
                        record.from_place, record.to_place, record.operator_code
                    )[0]
                    if classification == "outside":
                        result.records_out_of_scope += 1
                        continue
                in_scope.append(record)

            result.records_in_scope += len(in_scope)
            added, duplicates = store.add(in_scope)
            result.records_new += added
            result.records_duplicate += duplicates

            for extra in self.expand(candidate, body or "", response):
                if extra.url not in seen_urls and len(seen_urls) < 5000:
                    queue.append(extra)
                    result.discovered += 1

        if result.status == "ok" and result.errors:
            result.status = "partial"
        return result

