"""Runtime settings for the MahaBus scraper.

Politeness defaults are deliberately conservative: one request at a time per
host, a minimum gap of several seconds, jitter so parallel runs do not march in
lock-step, and a hard cap on requests per run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

#: Honest, descriptive UA with a contact slot. Override with MAHABUS_CONTACT.
DEFAULT_CONTACT = os.environ.get("MAHABUS_CONTACT", "mahabus-scraper@localhost")
USER_AGENT = (
    "MahaBusBot/0.1 (+route research; polite; "
    f"contact: {DEFAULT_CONTACT})"
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Settings:
    """Everything tunable about a run."""

    # --- storage ---------------------------------------------------------
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    state_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "state")
    cache_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "cache")

    # --- politeness ------------------------------------------------------
    #: Minimum seconds between two requests to the same host.
    min_interval: float = 3.0
    #: Extra random delay in [0, jitter) seconds on top of ``min_interval``.
    jitter: float = 1.5
    #: Seconds to wait after a 429/503 when no Retry-After header is present.
    backoff_base: float = 15.0
    backoff_max: float = 180.0
    max_retries: int = 3
    timeout: float = 30.0
    #: Hard cap on network requests for a single run.
    max_requests: int = 120
    #: Re-check a URL only after this many days (conditional GET is used then).
    ttl_days: float = 7.0
    #: Ignore robots.txt Disallow rules. Never enable for a real run.
    ignore_robots: bool = False

    # --- scope -----------------------------------------------------------
    #: Stop after this many *new* records (0 = no limit).
    max_records: int = 0
    #: Only keep routes where at least one endpoint is in Maharashtra.
    require_maharashtra: bool = True

    # --- behaviour -------------------------------------------------------
    offline: bool = False
    dry_run: bool = False
    force: bool = False
    user_agent: str = USER_AGENT

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.state_dir, self.cache_dir):
            d.mkdir(parents=True, exist_ok=True)

    @property
    def routes_path(self) -> Path:
        return self.data_dir / "routes.jsonl"

    @property
    def ledger_path(self) -> Path:
        return self.state_dir / "url_ledger.json"

    @property
    def host_state_path(self) -> Path:
        return self.state_dir / "host_state.json"

    @property
    def seen_path(self) -> Path:
        return self.state_dir / "seen_uids.json"

    @property
    def lock_path(self) -> Path:
        return self.state_dir / ".scrape.lock"
