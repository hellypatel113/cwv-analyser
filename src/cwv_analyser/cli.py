"""Command-line entry point: ``cwv collect`` and ``cwv report``."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from cwv_analyser import store
from cwv_analyser.analyse import rank_by_impact, summarise_latest
from cwv_analyser.psi import STRATEGIES, PageSpeedClient, PSIError
from cwv_analyser.report import short_label, write_report

log = logging.getLogger("cwv_analyser")

DEFAULT_DB = Path("data/cwv.db")
DEFAULT_URLS = Path("urls.txt")
DEFAULT_OUT = Path("reports")


def read_urls(path: Path) -> list[str]:
    """One URL per line; blank lines and # comments are ignored."""
    lines = (line.split("#", 1)[0].strip() for line in path.read_text().splitlines())
    return [line for line in lines if line]


def cmd_collect(args: argparse.Namespace) -> int:
    api_key = os.environ.get("PAGESPEED_API_KEY")
    if not api_key:
        log.warning("PAGESPEED_API_KEY is not set; unauthenticated quota is very low")

    urls = args.urls or read_urls(args.urls_file)
    strategies = STRATEGIES if args.strategy == "both" else (args.strategy,)
    client = PageSpeedClient(api_key, timeout=args.timeout)
    batch_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

    conn = store.connect(args.db)
    saved = failed = 0
    for run in range(1, args.runs + 1):
        for url in urls:
            for strategy in strategies:
                log.info("run %d/%d %-7s %s", run, args.runs, strategy, url)
                try:
                    result = client.fetch(url, strategy)
                except PSIError as exc:
                    # One bad page shouldn't sink the whole batch.
                    log.error("failed %s %s: %s", strategy, url, exc)
                    failed += 1
                    continue
                store.save_result(conn, batch_id, result)
                saved += 1
    conn.close()
    log.info("batch %s: saved %d runs, %d failed -> %s", batch_id, saved, failed, args.db)
    return 0 if saved else 1


def _load(db: Path):
    if not db.exists():
        raise SystemExit(f"No database at {db}. Run `cwv collect` first.")
    with closing(store.connect(db)) as conn:
        runs = store.load_runs(conn)
    if runs.empty:
        raise SystemExit(f"{db} has no runs yet. Run `cwv collect` first.")
    return runs


def cmd_analyse(args: argparse.Namespace) -> int:
    runs = _load(args.db)
    ranking = rank_by_impact(summarise_latest(runs))
    ranking["url"] = ranking["url"].map(short_label)
    columns = ["url", "strategy", "impact_score", "lcp_excess", "cls_excess", "interaction_excess"]
    print(ranking[columns].to_string(index=False))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    path = write_report(_load(args.db), args.out, args.tolerance)
    log.info("wrote %s", path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cwv", description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="SQLite file (default: %(default)s)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    collect = sub.add_parser("collect", help="fetch PSI data and store it")
    collect.add_argument("urls", nargs="*", help="URLs to test (default: read --urls-file)")
    collect.add_argument("--urls-file", type=Path, default=DEFAULT_URLS)
    collect.add_argument("--strategy", choices=[*STRATEGIES, "both"], default="both")
    collect.add_argument("--runs", type=int, default=1, help="repeat each test N times for a median")
    collect.add_argument("--timeout", type=float, default=120, help="per-request timeout in seconds")
    collect.set_defaults(func=cmd_collect)

    analyse = sub.add_parser("analyse", help="print the impact ranking")
    analyse.set_defaults(func=cmd_analyse)

    report = sub.add_parser("report", help="write charts and report.md")
    report.add_argument("--out", type=Path, default=DEFAULT_OUT)
    report.add_argument("--tolerance", type=float, default=10.0,
                        help="regression tolerance in percent (default: %(default)s)")
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
