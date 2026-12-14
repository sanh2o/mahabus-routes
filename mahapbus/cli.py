"""Command line interface.

    python -m mahapbus sources
    python -m mahapbus scrape                  # OSM + zingbus (polite defaults)
    python -m mahapbus scrape --sources msrtc  # official MSRTC (see notes)
    python -m mahapbus stats
    python -m mahapbus verify
    python -m mahapbus export --format csv
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

from . import __version__
from .config import Settings
from .fetch import HttpClient
from .sources import DEFAULT_SOURCES, REGISTRY, build
from .store import RouteStore

log = logging.getLogger("mahabus.cli")


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
class RunLock:
    """Stop two scrapes running at once (they would duplicate work)."""

    def __init__(self, path: Path, stale_after: float = 6 * 3600):
        self.path = path
        self.stale_after = stale_after

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            age = time.time() - self.path.stat().st_mtime
            if age < self.stale_after:
                raise SystemExit(
                    f"another scrape is running (lock: {self.path}, "
                    f"{age / 60:.0f} min old). Remove it if that is wrong."
                )
            log.warning("removing stale lock (%d min old)", age / 60)
            self.path.unlink()
        fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *exc_info):
        try:
            self.path.unlink()
        except OSError:
            pass
        return False


def _settings_from_args(args: argparse.Namespace) -> Settings:
    settings = Settings(
        min_interval=args.delay,
        jitter=args.jitter,
        timeout=args.timeout,
        max_requests=args.max_requests,
        max_records=args.max_records,
        ttl_days=args.ttl_days,
        offline=args.offline,
        force=args.force,
        dry_run=args.dry_run,
        require_maharashtra=not args.include_out_of_scope,
    )
    if args.data_dir:
        settings.data_dir = Path(args.data_dir)
    if args.state_dir:
        settings.state_dir = Path(args.state_dir)
    if args.cache_dir:
        settings.cache_dir = Path(args.cache_dir)
    return settings


def _store_for(settings: Settings) -> RouteStore:
    if settings.dry_run:
        tmp = Path(tempfile.mkdtemp(prefix="mahabus-dryrun-"))
        return RouteStore(tmp / "routes.jsonl", tmp / "seen.json")
    return RouteStore(settings.routes_path, settings.seen_path)


# ----------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------
def cmd_sources(args: argparse.Namespace) -> int:
    print(f"MahaBus {__version__} - available sources\n")
    for key, cls in sorted(REGISTRY.items()):
        source = cls()
        marker = "default" if key in DEFAULT_SOURCES else ""
        print(f"  {key:<8} [{source.kind:<7}] {source.title}  {marker}")
        if source.note:
            print(f"           {source.note}")
        print(f"           licence: {source.license}")
    print()
    return 0


def cmd_scrape(args: argparse.Namespace) -> int:
    settings = _settings_from_args(args)
    settings.ensure_dirs()
    sources = build(args.sources, osm_file=args.osm_file, gtfs_file=args.gtfs_file)
    store = _store_for(settings)

    log.info("sources: %s", ", ".join(s.key for s in sources))
    log.info("politeness: %.1fs min gap + 0-%.1fs jitter, %d request budget, "
             "cache TTL %.0f days, max %s records",
             settings.min_interval, settings.jitter, settings.max_requests,
             settings.ttl_days, settings.max_records or "unlimited")

    def run() -> int:
        client = HttpClient(settings)
        results = []
        for source in sources:
            print(f"\n== {source.key} ({source.kind}) - {source.title}")
            result = source.collect(client, settings, store)
            results.append(result)
            print(f"   status={result.status} discovered={result.discovered} "
                  f"fetched={result.fetched} fresh_skipped={result.skipped} "
                  f"from_cache={result.from_cache}")
            print(f"   parsed={result.records_parsed} "
                  f"in_scope={result.records_in_scope} "
                  f"new={result.records_new} dup={result.records_duplicate} "
                  f"out_of_scope={result.records_out_of_scope}")
            for error in result.errors:
                print(f"   ! {error}")

        report = {
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "version": __version__,
            "settings": {
                "min_interval": settings.min_interval,
                "jitter": settings.jitter,
                "ttl_days": settings.ttl_days,
                "max_requests": settings.max_requests,
                "max_records": settings.max_records,
                "offline": settings.offline,
                "force": settings.force,
                "dry_run": settings.dry_run,
            },
            "http": {
                "requests_made": client.requests_made,
                "requests_skipped_fresh": client.requests_skipped,
                "bytes_downloaded": client.bytes_downloaded,
            },
            "sources": [result.to_dict() for result in results],
            "store": {"total_uids": len(store), "file": str(store.routes_path)},
        }
        if not settings.dry_run:
            stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
            report_path = settings.data_dir / f"run_report_{stamp}.json"
            report_path.write_text(json.dumps(report, indent=2),
                                   encoding="utf-8")
            print(f"\nrun report: {report_path}")

        total_new = sum(r.records_new for r in results)
        total_dup = sum(r.records_duplicate for r in results)
        print(f"\ntotals: new={total_new} duplicates_skipped={total_dup} "
              f"total_in_store={len(store)}")
        print(f"http: requests={client.requests_made} "
              f"fresh_skipped={client.requests_skipped} "
              f"bytes={client.bytes_downloaded:,}")

        if results and all(r.status in ("unavailable", "blocked") for r in results):
            print("\nNo source could deliver data from this network.")
            return 3
        return 0

    if settings.dry_run:
        return run()
    with RunLock(settings.lock_path):
        return run()


def cmd_stats(args: argparse.Namespace) -> int:
    settings = Settings()
    store = RouteStore(settings.routes_path, settings.seen_path)
    print(json.dumps(store.stats(), indent=2))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    settings = Settings()
    store = RouteStore(settings.routes_path, settings.seen_path)
    report = store.verify()
    print(json.dumps(report, indent=2))
    if not report["ok"]:
        print("\nVERIFY FAILED", file=sys.stderr)
        return 2
    print("\nOK: every record has a unique uid and a Maharashtra endpoint.")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    settings = Settings()
    store = RouteStore(settings.routes_path, settings.seen_path)
    records = list(store.iter_records())

    if args.kind:
        records = [r for r in records
                   if r.get("source", {}).get("kind") == args.kind]
    if args.operator:
        records = [r for r in records
                   if r.get("operator", {}).get("code") == args.operator.upper()]
    if args.limit:
        records = records[:args.limit]

    if args.format == "jsonl":
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in records)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
            print(f"wrote {len(records)} records to {args.out}")
        else:
            print(text)
        return 0

    columns = [
        "uid", "source", "kind", "operator_code", "operator_name", "route_ref",
        "from", "to", "via", "first_departure", "last_departure",
        "duration_minutes", "distance_km", "fare_min", "fare_max",
        "buses_per_day", "scope", "url",
    ]
    rows = []
    for record in records:
        route = record.get("route") or {}
        schedule = record.get("schedule") or {}
        source = record.get("source") or {}
        operator = record.get("operator") or {}
        rows.append({
            "uid": record.get("uid", ""),
            "source": source.get("key", ""),
            "kind": source.get("kind", ""),
            "operator_code": operator.get("code", ""),
            "operator_name": operator.get("name", ""),
            "route_ref": route.get("ref", ""),
            "from": route.get("from", ""),
            "to": route.get("to", ""),
            "via": "|".join(route.get("via") or []),
            "first_departure": schedule.get("first_departure") or "",
            "last_departure": schedule.get("last_departure") or "",
            "duration_minutes": schedule.get("duration_minutes") or "",
            "distance_km": schedule.get("distance_km") or "",
            "fare_min": schedule.get("fare_min") or "",
            "fare_max": schedule.get("fare_max") or "",
            "buses_per_day": schedule.get("buses_per_day") or "",
            "scope": (record.get("scope") or {}).get("classification", ""),
            "url": source.get("url", ""),
        })

    handle = open(args.out, "w", newline="", encoding="utf-8") if args.out else sys.stdout
    try:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    finally:
        if args.out:
            handle.close()
            print(f"wrote {len(rows)} records to {args.out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mahapbus",
        description="Polite scraper for bus routes touching Maharashtra "
                    "(govt undertakings and private operators).",
    )
    parser.add_argument("--version", action="version",
                        version=f"MahaBus {__version__}")
    parser.add_argument("--log-level", default="INFO",
                        choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("sources", help="list adapters and their status notes")

    scrape = subparsers.add_parser("scrape", help="run one scrape")
    scrape.add_argument("--sources", nargs="+", default=list(DEFAULT_SOURCES),
                        choices=sorted(REGISTRY),
                        help=f"adapters to run (default: {' '.join(DEFAULT_SOURCES)})")
    scrape.add_argument("--delay", type=float, default=3.0,
                        help="minimum seconds between requests to one host")
    scrape.add_argument("--jitter", type=float, default=1.5,
                        help="random extra delay (0..n seconds)")
    scrape.add_argument("--timeout", type=float, default=30.0)
    scrape.add_argument("--max-requests", type=int, default=120,
                        help="hard request budget for this run")
    scrape.add_argument("--max-records", type=int, default=0,
                        help="stop after N new records per source (0 = no cap)")
    scrape.add_argument("--ttl-days", type=float, default=7.0,
                        help="re-check a URL only after this many days")
    scrape.add_argument("--force", action="store_true",
                        help="ignore the cache and re-fetch (still polite)")
    scrape.add_argument("--offline", action="store_true",
                        help="replay the local cache only; no network at all")
    scrape.add_argument("--dry-run", action="store_true",
                        help="parse and report, but write nothing to the store")
    scrape.add_argument("--include-out-of-scope", action="store_true",
                        help="keep routes with no Maharashtra endpoint")
    scrape.add_argument("--data-dir", help="where routes.jsonl is written")
    scrape.add_argument("--state-dir", help="ledger/lock location")
    scrape.add_argument("--cache-dir", help="raw response cache")
    scrape.add_argument("--osm-file",
                        help="parse a saved Overpass/OSM JSON export instead of "
                             "querying (also MAHABUS_OSM_FILE)")
    scrape.add_argument("--gtfs-file",
                        help="parse a local GTFS .zip archive for msrtc_gtfs "
                             "(also MAHABUS_GTFS_FILE)")

    subparsers.add_parser("stats", help="summarise the local store")
    subparsers.add_parser("verify", help="check uid uniqueness and MH scope")

    export = subparsers.add_parser("export", help="export the store")
    export.add_argument("--format", choices=["jsonl", "csv"], default="csv")
    export.add_argument("--out", help="output file (default: stdout)")
    export.add_argument("--kind", choices=["govt", "private"])
    export.add_argument("--operator", help="e.g. BEST, PMPML, ZINGBUS")
    export.add_argument("--limit", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    if not args.command:
        parser.print_help()
        return 0
    handlers = {
        "sources": cmd_sources,
        "scrape": cmd_scrape,
        "stats": cmd_stats,
        "verify": cmd_verify,
        "export": cmd_export,
    }
    try:
        return handlers[args.command](args)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


