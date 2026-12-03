"""Download, validate and store daily price history.

    python scripts/ingest_data.py --all                 # full history, every ticker
    python scripts/ingest_data.py --ticker AAPL MSFT    # full history, named tickers
    python scripts/ingest_data.py --incremental         # only new sessions (+ overlap)
    python scripts/ingest_data.py --refresh-history     # re-download and overwrite revisions
    python scripts/ingest_data.py --report              # data health only, no download

Add ``--snapshot`` to record a checksummed dataset version after ingestion.
Exit code is 0 when every ticker succeeded, 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime

from alphalens.config import get_settings, load_app_config
from alphalens.data.calendar import last_completed_session
from alphalens.data.ingestion import IngestionPipeline, IngestionReport
from alphalens.data.providers import get_provider
from alphalens.data.quality import data_health
from alphalens.database.engine import get_engine, session_scope
from alphalens.database.repositories.datasets import create_dataset_version
from alphalens.logging_utils import configure_logging


def _print_report(report: IngestionReport) -> None:
    print(
        f"\nIngestion run {report.run_id}  mode={report.mode}  "
        f"through {report.end_session}  status={report.status.upper()}"
    )
    print(
        f"{'ticker':<7}{'status':<12}{'fetched':>8}{'new':>7}{'updated':>8}"
        f"{'rejected':>9}{'flagged':>8}  note"
    )
    for r in report.results:
        note = "full refresh (adjustments changed)" if r.full_refresh_triggered else r.message
        print(
            f"{r.ticker:<7}{r.status:<12}{r.rows_fetched:>8}{r.inserted:>7}{r.updated:>8}"
            f"{r.rejected:>9}{r.flagged:>8}  {note[:80]}"
        )
    print(
        f"\nTotals: {report.total('rows_fetched')} fetched, {report.total('inserted')} new, "
        f"{report.total('updated')} updated, {report.total('rejected')} rejected, "
        f"{report.total('flagged')} flagged"
    )
    if report.failed:
        print(
            f"FAILED tickers: {', '.join(report.failed)} "
            f"(details: ingestion_errors where run_id = '{report.run_id}')"
        )


def _print_health(engine, calendar: str) -> None:
    as_of = last_completed_session(datetime.now(UTC), calendar).date()
    with session_scope(engine) as s:
        h = data_health(s, as_of, calendar=calendar)
    print(f"\nData health as of {h.as_of}")
    print(f"  Instruments tracked:        {h.instruments} ({h.instruments_with_data} with data)")
    print(f"  Historical observations:    {h.observations:,}")
    print(f"  Coverage of expected:       {h.coverage:.2%}")
    print(
        f"  Tickers requiring review:   {len(h.tickers_requiring_review)}"
        + (f" ({', '.join(h.tickers_requiring_review)})" if h.tickers_requiring_review else "")
    )
    if not h.by_sector.empty:
        print("  By sector:")
        for row in h.by_sector.itertuples():
            shown = f"{row.coverage:>8.2%}" if row.expected else "   no data"
            print(f"    {row.sector:<26}{shown}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="full history for every ticker")
    group.add_argument("--ticker", nargs="+", metavar="TICKER", help="full history for tickers")
    group.add_argument("--incremental", action="store_true", help="new sessions only")
    group.add_argument("--refresh-history", action="store_true", help="re-download everything")
    group.add_argument("--report", action="store_true", help="print data health and exit")
    parser.add_argument("--snapshot", action="store_true", help="record a dataset version")
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)
    config = load_app_config()
    engine = get_engine()

    if args.report:
        _print_health(engine, config.ingestion.exchange_calendar)
        return 0

    provider = get_provider(
        config.ingestion.provider, timeout=config.ingestion.request_timeout_seconds
    )
    pipeline = IngestionPipeline(provider, engine, config)
    if args.ticker:
        report = pipeline.run("single", [t.strip().upper() for t in args.ticker])
    elif args.incremental:
        report = pipeline.run("incremental")
    elif args.refresh_history:
        report = pipeline.run("refresh_history")
    else:
        report = pipeline.run("full")

    _print_report(report)
    if args.snapshot:
        with session_scope(engine) as s:
            v = create_dataset_version(
                s, f"after ingestion run {report.run_id}", source=provider.name
            )
            print(
                f"\nDataset version {v.dataset_version_id}: {v.row_count:,} rows, "
                f"{v.ticker_count} tickers, {v.start_date}..{v.end_date}, "
                f"sha256 {v.checksum[:16]}…"
            )
    _print_health(engine, config.ingestion.exchange_calendar)
    return 0 if report.status == "succeeded" else 1


if __name__ == "__main__":
    sys.exit(main())
