"""Persistence: app-state JSON, the URL ledger and the de-duplicating store.

Three jobs, deliberately separated:

``JsonFile``
    Atomically read/write a JSON document (write to ``.tmp`` then ``os.replace``)
    so an interrupted run cannot corrupt state.

``UrlLedger``
    Remembers every URL we have requested: status, validators, content hash and
    *when*. This is what stops the scraper asking for the same page twice - both
    inside a run and across runs - and it is what enables conditional GETs.

``RouteStore``
    Append-only ``data/routes.jsonl`` plus an index of seen uids. Writing is
    idempotent: a uid that already exists is never appended a second time.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable, Iterator

from .models import RouteRecord

log = logging.getLogger("mahabus.store")


class JsonFile:
    """A small JSON document with atomic saves."""

    def __init__(self, path: Path, default: Any = None):
        self.path = Path(path)
        self.default = {} if default is None else default
        self.data: Any = self._load()

    def _load(self) -> Any:
        if not self.path.exists():
            return json.loads(json.dumps(self.default))
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError) as exc:
            log.warning("could not read %s (%s); starting fresh", self.path, exc)
            return json.loads(json.dumps(self.default))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent),
                                   prefix=self.path.name, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self.data, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


class UrlLedger(JsonFile):
    """URL -> last access fingerprint.

    ``age_days`` is computed on read so the TTL check never sees a stale value.
    """

    def __init__(self, path: Path):
        super().__init__(path, default={})

    def get(self, url: str) -> dict[str, Any] | None:
        entry = self.data.get(url)
        if not entry:
            return None
        age = (time.time() - float(entry.get("fetched_at", 0))) / 86400.0
        return {**entry, "age_days": age}

    def seen(self, url: str) -> bool:
        return url in self.data

    def record_ok(self, url: str, *, status: int, etag: str | None = None,
                  last_modified: str | None = None, sha256: str | None = None,
                  size: int = 0) -> None:
        previous = self.data.get(url, {})
        self.data[url] = {
            "url": url,
            "status": status,
            "etag": etag,
            "last_modified": last_modified,
            "sha256": sha256,
            "size": size,
            "fetched_at": time.time(),
            "fetches": int(previous.get("fetches", 0)) + 1,
        }
        self.save()

    def record(self, url: str, *, status: int, sha256: str | None = None,
               attempts: int = 1) -> None:
        previous = self.data.get(url, {})
        self.data[url] = {
            "url": url,
            "status": status,
            "etag": previous.get("etag"),
            "last_modified": previous.get("last_modified"),
            "sha256": sha256 or previous.get("sha256"),
            "fetched_at": time.time(),
            "fetches": int(previous.get("fetches", 0)) + 1,
            "attempts": attempts,
        }
        self.save()

    def touch(self, url: str) -> None:
        """A 304 means 'still current': refresh the timestamp, keep the body."""
        entry = self.data.get(url)
        if entry:
            entry["fetched_at"] = time.time()
            entry["fetches"] = int(entry.get("fetches", 0)) + 1
            self.save()


class RouteStore:
    """Append-only route store keyed on the deterministic ``uid``.

    Guarantees
    ----------
    * the same uid is appended **once**, even if it is discovered repeatedly
      within a run or in later runs;
    * every write is a single JSON line, so a crashed run never loses earlier
      records;
    * a companion index (``state/seen_uids.json``) makes the "have I seen this?"
      check O(1) and records which sources contributed each route.
    """

    def __init__(self, routes_path: Path, seen_path: Path):
        self.routes_path = Path(routes_path)
        self.seen_file = JsonFile(seen_path, default={})
        self.routes_path.parent.mkdir(parents=True, exist_ok=True)

    # -- reads -----------------------------------------------------------
    @property
    def seen(self) -> dict[str, Any]:
        return self.seen_file.data

    def __len__(self) -> int:
        return len(self.seen_file.data)

    def __contains__(self, uid: str) -> bool:
        return uid in self.seen_file.data

    def iter_records(self) -> Iterator[dict[str, Any]]:
        if not self.routes_path.exists():
            return
        with self.routes_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    log.warning("skipping malformed line in %s", self.routes_path)

    # -- writes ----------------------------------------------------------
    def add(self, records: Iterable[RouteRecord]) -> tuple[int, int]:
        """Append new records. Returns ``(added, duplicates)``."""
        added = 0
        duplicates = 0
        new_lines: list[str] = []
        for record in records:
            existing = self.seen_file.data.get(record.uid)
            if existing is not None:
                duplicates += 1
                sources = existing.setdefault("sources", [])
                if record.source_key not in sources:
                    sources.append(record.source_key)
                existing["last_seen"] = record.observed_at
                log.debug("duplicate uid %s (%s -> %s)", record.uid,
                          record.from_place, record.to_place)
                continue
            new_lines.append(json.dumps(record.to_dict(), ensure_ascii=False))
            self.seen_file.data[record.uid] = {
                "first_seen": record.observed_at,
                "last_seen": record.observed_at,
                "sources": [record.source_key],
                "operator": record.operator_code,
                "route_ref": record.route_ref,
                "from": record.from_place,
                "to": record.to_place,
                "kind": record.source_kind,
            }
            added += 1

        if new_lines:
            with self.routes_path.open("a", encoding="utf-8") as handle:
                for line in new_lines:
                    handle.write(line + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        if new_lines or duplicates:
            self.seen_file.save()
        return added, duplicates

    # -- reporting -------------------------------------------------------
    def stats(self) -> dict[str, Any]:
        by_operator: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        by_source: dict[str, int] = {}
        with_schedule = 0
        for record in self.iter_records():
            operator = record.get("operator", {}).get("code", "?")
            by_operator[operator] = by_operator.get(operator, 0) + 1
            kind = record.get("source", {}).get("kind", "?")
            by_kind[kind] = by_kind.get(kind, 0) + 1
            source = record.get("source", {}).get("key", "?")
            by_source[source] = by_source.get(source, 0) + 1
            if record.get("schedule"):
                with_schedule += 1
        return {
            "total": len(self.seen_file.data),
            "with_schedule": with_schedule,
            "by_operator": dict(sorted(by_operator.items(), key=lambda kv: -kv[1])),
            "by_source": dict(sorted(by_source.items(), key=lambda kv: -kv[1])),
            "by_kind": by_kind,
            "routes_file": str(self.routes_path),
        }

    def verify(self) -> dict[str, Any]:
        """Integrity check: unique uids, usable records, MH scope respected."""
        seen: set[str] = set()
        duplicates: list[str] = []
        problems: list[dict[str, Any]] = []
        outside = 0
        unverified = 0
        for index, record in enumerate(self.iter_records(), start=1):
            uid = record.get("uid")
            route = record.get("route") or {}
            scope = record.get("scope") or {}
            if not uid:
                problems.append({"line": index, "issue": "missing uid"})
                continue
            if uid in seen:
                duplicates.append(uid)
            seen.add(uid)
            if not route.get("from") or not route.get("to"):
                problems.append({"line": index, "uid": uid,
                                 "issue": "missing endpoint"})
            if not record.get("identity"):
                problems.append({"line": index, "uid": uid,
                                 "issue": "missing identity block"})
            classification = scope.get("classification")
            if classification == "outside":
                outside += 1
                problems.append({"line": index, "uid": uid,
                                 "issue": "route is outside Maharashtra"})
            elif classification == "unverified":
                unverified += 1
        return {
            "records": len(seen),
            "duplicate_uids": duplicates,
            "problems": problems,
            "outside_maharashtra": outside,
            "unverified_scope": unverified,
            "ok": not duplicates and not problems,
        }

