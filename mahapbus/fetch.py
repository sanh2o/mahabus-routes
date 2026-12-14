"""Polite HTTP.

Everything the scraper fetches goes through :class:`HttpClient`, which gives us
one place to enforce the rules that matter for "slow and nice":

* **robots.txt** is fetched once per host and honoured; a disallowed URL is
  never requested. ``Crawl-delay`` is respected when the site advertises one.
* **One request at a time per host**, with a configured minimum gap plus jitter,
  and the last-hit time persisted so back-to-back runs cannot burst.
* **Conditional GET** (``If-None-Match`` / ``If-Modified-Since``) so an
  unchanged page comes back as ``304`` and is not parsed again.
* **Backoff** on ``429``/``5xx``, honouring ``Retry-After``.
* **A hard request budget** per run.
"""

from __future__ import annotations

import json
import logging
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .identity import content_sha256
from .store import JsonFile, UrlLedger

log = logging.getLogger("mahabus.fetch")


class FetchError(Exception):
    """Base class for fetch problems."""


class RobotsDisallowed(FetchError):
    """robots.txt forbids the URL."""


class SourceUnavailable(FetchError):
    """The host could not be reached from this network."""


class BlockedBySite(FetchError):
    """The site returned an explicit bot/rate-limit wall (e.g. 403)."""


class RateLimited(FetchError):
    """The host kept returning 429/503 after the retry budget."""


class BudgetExhausted(FetchError):
    """The per-run request budget ran out."""


class CacheMiss(FetchError):
    """Offline mode, but the URL is not in the on-disk cache."""


@dataclass
class Response:
    url: str
    status: int
    body: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    sha256: str | None = None
    from_cache: bool = False
    not_modified: bool = False
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.body is not None


class HttpClient:
    """Rate-limited, robots-aware, caching HTTP client."""

    MAX_BODY_BYTES = 8 * 1024 * 1024

    def __init__(self, settings: Settings, ledger: UrlLedger | None = None,
                 cache_dir: Path | None = None):
        self.settings = settings
        self.ledger = ledger or UrlLedger(settings.ledger_path)
        self.cache_dir = Path(cache_dir or settings.cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._host_state = JsonFile(settings.host_state_path, default={})
        self._robots_cache = JsonFile(settings.state_dir / "robots.json", default={})
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.requests_made = 0
        self.bytes_downloaded = 0
        self.requests_skipped = 0

    # ------------------------------------------------------------------
    # bookkeeping
    # ------------------------------------------------------------------
    def _check_budget(self) -> None:
        limit = self.settings.max_requests
        if limit and self.requests_made >= limit:
            raise BudgetExhausted(f"request budget of {limit} exhausted")

    def _cache_paths(self, url: str) -> tuple[Path, Path]:
        digest = content_sha256(url)[:32]
        return (self.cache_dir / f"{digest}.body",
                self.cache_dir / f"{digest}.meta.json")

    def _read_cache(self, url: str) -> Response | None:
        body_path, meta_path = self._cache_paths(url)
        if not body_path.exists() or not meta_path.exists():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            body = body_path.read_text(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            return None
        return Response(
            url=url,
            status=int(meta.get("status", 200)),
            body=body,
            etag=meta.get("etag"),
            last_modified=meta.get("last_modified"),
            sha256=meta.get("sha256"),
            from_cache=True,
            headers=meta.get("headers", {}),
        )

    def cached_body(self, url: str) -> str | None:
        """Body previously cached on disk (used to re-parse without a request)."""
        cached = self._read_cache(url)
        return cached.body if cached else None

    def _write_cache(self, response: Response) -> None:
        body_path, meta_path = self._cache_paths(response.url)
        if response.body is not None:
            body_path.write_text(response.body, encoding="utf-8")
        meta = {
            "url": response.url,
            "status": response.status,
            "etag": response.etag,
            "last_modified": response.last_modified,
            "sha256": response.sha256,
            "headers": response.headers,
            "cached_at": _iso(_utc_now()),
        }
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    # pacing
    # ------------------------------------------------------------------
    def _pace(self, host: str, min_interval: float | None = None) -> None:
        interval = self.settings.min_interval if min_interval is None else min_interval
        jitter = random.uniform(0, self.settings.jitter) if self.settings.jitter else 0.0
        state = self._host_state.data.get(host, {})
        last_hit = float(state.get("last_hit", 0) or 0)
        wait = (last_hit + interval + jitter) - _utc_now()
        if wait > 0:
            log.debug("pacing %s: sleeping %.2fs", host, wait)
            time.sleep(wait)

    def _mark_hit(self, host: str) -> None:
        self._host_state.data[host] = {"last_hit": _utc_now()}
        self._host_state.save()



    # ------------------------------------------------------------------
    # robots.txt
    # ------------------------------------------------------------------
    def _robots_for(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        parts = urllib.parse.urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin in self._robots:
            return self._robots[origin]

        parser = urllib.robotparser.RobotFileParser()
        cached = self._robots_cache.data.get(origin)
        if cached and _utc_now() - float(cached.get("fetched_at", 0)) < 7 * 86400:
            parser.parse((cached.get("text") or "").splitlines())
            self._robots[origin] = parser
            return parser

        robots_url = origin + "/robots.txt"
        text = ""
        try:
            self._pace(parts.netloc)
            req = urllib.request.Request(
                robots_url,
                headers={"User-Agent": self.settings.user_agent,
                         "Accept-Encoding": "identity"},
            )
            self._check_budget()
            with urllib.request.urlopen(req, timeout=self.settings.timeout) as resp:
                text = resp.read(200_000).decode("utf-8", "replace")
            self.requests_made += 1
            self._mark_hit(parts.netloc)
            self.ledger.record(robots_url, status=200, sha256=content_sha256(text))
        except urllib.error.HTTPError as exc:
            # 401/403 on robots.txt: no rules published, so nothing to obey.
            text = ""
            self.ledger.record(robots_url, status=exc.code)
        except Exception as exc:  # unreachable host
            log.info("robots.txt unreachable for %s (%s)", parts.netloc, exc)
            self._robots[origin] = None
            raise SourceUnavailable(
                f"{parts.netloc} unreachable while reading robots.txt: {exc}"
            ) from exc

        parser.parse(text.splitlines())
        self._robots_cache.data[origin] = {"text": text, "fetched_at": _utc_now()}
        self._robots_cache.save()
        self._robots[origin] = parser
        return parser

    def crawl_delay(self, url: str) -> float | None:
        parser = self._robots_for(url)
        return parser.crawl_delay(self.settings.user_agent) if parser else None

    def allowed(self, url: str) -> bool:
        """Is this URL allowed for our user agent?"""
        if self.settings.ignore_robots:
            return True
        parser = self._robots_for(url)
        if parser is None:
            return True
        if not (parser.default_entry or parser.entries):
            return True  # empty robots.txt -> everything allowed
        return parser.can_fetch(self.settings.user_agent, url)

    # ------------------------------------------------------------------
    # requests
    # ------------------------------------------------------------------
    def get(self, url: str, *, ttl_days: float | None = None,
            min_interval: float | None = None,
            extra_headers: dict[str, str] | None = None) -> Response:
        """GET ``url`` obeying freshness, robots and pacing rules.

        Returns ``not_modified=True`` (and no body) when the URL was fetched
        recently or the server answered ``304`` - the caller should then skip
        parsing, which is what keeps repeat runs cheap and kind.
        """
        ttl = self.settings.ttl_days if ttl_days is None else ttl_days
        entry = self.ledger.get(url) or {}

        if self.settings.offline:
            cached = self._read_cache(url)
            if cached is None:
                raise CacheMiss(f"{url} is not in the offline cache")
            return cached

        if (
            not self.settings.force
            and entry.get("status") == 200
            and float(entry.get("age_days", 1e9)) <= ttl
        ):
            self.requests_skipped += 1
            log.info("skip (cached %.1f days old) %s", entry.get("age_days", 0), url)
            return Response(
                url=url, status=200, from_cache=True, not_modified=True,
                etag=entry.get("etag"), last_modified=entry.get("last_modified"),
            )

        if not self.allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")

        headers = {
            "Accept": ("text/html,application/xhtml+xml,"
                       "application/json;q=0.9,*/*;q=0.8"),
            "Accept-Language": "en-IN,en;q=0.9",
            "Accept-Encoding": "identity",
        }
        if entry.get("etag"):
            headers["If-None-Match"] = entry["etag"]
        if entry.get("last_modified"):
            headers["If-Modified-Since"] = entry["last_modified"]
        if extra_headers:
            headers.update(extra_headers)
        headers.setdefault("User-Agent", self.settings.user_agent)
        return self._request("GET", url, None, headers, min_interval)

    def post(self, url: str, body: bytes, content_type: str, *,
             ttl_days: float | None = None, min_interval: float | None = None,
             extra_headers: dict[str, str] | None = None) -> Response:
        """POST ``body`` (used for APIs such as Overpass)."""
        if self.settings.offline:
            cached = self._read_cache(url)
            if cached is None:
                raise CacheMiss(f"{url} is not in the offline cache")
            return cached
        if not self.allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        headers = {
            "Accept": "application/json,text/plain,*/*",
            "Accept-Encoding": "identity",
            "Content-Type": content_type,
            "User-Agent": self.settings.user_agent,
        }
        if extra_headers:
            headers.update(extra_headers)
        ttl = self.settings.ttl_days if ttl_days is None else ttl_days
        entry = self.ledger.get(url) or {}
        if (
            not self.settings.force
            and entry.get("status") == 200
            and float(entry.get("age_days", 1e9)) <= ttl
        ):
            self.requests_skipped += 1
            log.info("skip (cached %.1f days old) POST %s",
                     entry.get("age_days", 0), url)
            return Response(url=url, status=200, from_cache=True, not_modified=True)
        return self._request("POST", url, body, headers, min_interval)

    def _request(self, method: str, url: str, body: bytes | None,
                 headers: dict[str, str],
                 min_interval: float | None) -> Response:
        parts = urllib.parse.urlsplit(url)
        host = parts.netloc
        robots_delay = self.crawl_delay(url) or 0.0
        interval = max(min_interval or self.settings.min_interval, robots_delay)
        attempt = 0

        while True:
            attempt += 1
            self._check_budget()
            self._pace(host, interval)
            request = urllib.request.Request(
                url, data=body, headers=headers, method=method
            )
            request.add_header("User-Agent", self.settings.user_agent)
            try:
                with urllib.request.urlopen(request, timeout=self.settings.timeout) as resp:
                    self.requests_made += 1
                    self._mark_hit(host)
                    raw = resp.read(self.MAX_BODY_BYTES)
                    self.bytes_downloaded += len(raw)
                    charset = resp.headers.get_content_charset() or "utf-8"
                    text = raw.decode(charset, "replace")
                    response = Response(
                        url=url,
                        status=resp.status,
                        body=text,
                        etag=resp.headers.get("ETag"),
                        last_modified=resp.headers.get("Last-Modified"),
                        sha256=content_sha256(raw),
                        headers={
                            "content_type": resp.headers.get("Content-Type", ""),
                            "server": resp.headers.get("Server", ""),
                        },
                    )
                    self._write_cache(response)
                    self.ledger.record_ok(
                        url, status=response.status, etag=response.etag,
                        last_modified=response.last_modified,
                        sha256=response.sha256, size=len(raw),
                    )
                    return response

            except urllib.error.HTTPError as exc:
                self.requests_made += 1
                self._mark_hit(host)
                status = exc.code
                try:
                    error_body = exc.read(4000).decode("utf-8", "replace")
                except Exception:
                    error_body = ""

                if status == 304:
                    self.ledger.touch(url)
                    return Response(url=url, status=304, not_modified=True,
                                    from_cache=True, etag=exc.headers.get("ETag"),
                                    last_modified=exc.headers.get("Last-Modified"))

                if status in (429, 500, 502, 503, 504) and attempt <= self.settings.max_retries:
                    wait = self._retry_after(exc) or min(
                        self.settings.backoff_base * (2 ** (attempt - 1)),
                        self.settings.backoff_max,
                    )
                    wait += random.uniform(0, 2)
                    log.warning("%s returned %s; backing off %.1fs (attempt %d/%d)",
                                host, status, wait, attempt, self.settings.max_retries)
                    time.sleep(wait)
                    continue

                self.ledger.record(url, status=status, attempts=attempt)
                if status == 429:
                    raise RateLimited(f"{url} kept returning 429") from exc
                if status == 403:
                    if "too many requests" in error_body.lower():
                        raise BlockedBySite(
                            f"{host} answered 403 'too many requests' (bot wall); "
                            "this IP is throttled"
                        ) from exc
                    raise BlockedBySite(f"{host} answered 403 for {url}") from exc
                log.info("%s -> HTTP %s", url, status)
                return Response(url=url, status=status, body=None,
                                headers={"error": error_body[:200]})

            except Exception as exc:
                reason = f"{type(exc).__name__}: {exc}"
                if attempt <= self.settings.max_retries:
                    wait = min(self.settings.backoff_base * (2 ** (attempt - 1)),
                               self.settings.backoff_max)
                    log.warning("%s failed (%s); retrying in %.1fs",
                                host, reason, wait)
                    time.sleep(wait)
                    continue
                raise SourceUnavailable(f"{host} unreachable: {reason}") from exc

    @staticmethod
    def _retry_after(exc: urllib.error.HTTPError) -> float | None:
        value = exc.headers.get("Retry-After") if exc.headers else None
        if not value:
            return None
        try:
            return float(value)
        except ValueError:
            return None


def _utc_now() -> float:
    return datetime.now(timezone.utc).timestamp()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).replace(microsecond=0).isoformat()


