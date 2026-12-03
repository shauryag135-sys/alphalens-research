"""Historical price ingestion pipeline.

For each ticker: decide the request window, fetch with retries, normalize, validate,
upsert, and record every finding. A failure on one ticker is recorded and the run
continues with the next one.

Modes
-----
``full``             Fetch the whole configured history (first load).
``refresh_history``  Same request as ``full``, used to pick up provider revisions;
                     changed rows are overwritten and counted as ``updated``.
``incremental``      Fetch from ``overlap`` sessions before the latest stored session.
                     Tickers with no stored data get the full history.
``single``           Full history for explicitly named tickers.

Adjustment basis
----------------
Yahoo's OHLC and volume are split-adjusted, and its adjusted close is split- and
dividend-adjusted, both relative to the *most recent* corporate action. After a new
split the provider rescales every earlier close; after a new dividend it rescales
every earlier adjusted close. An incremental run that appended new rows to old ones
would mix two bases and create a fake return at the seam (a 10:1 split would look
like a -90% day). So incremental runs compare the re-fetched ``close`` and
``adjusted_close`` on the overlapping sessions with what is stored; if either
changed, that ticker's full history is re-fetched and rewritten.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Literal

import numpy as np
import pandas as pd
from sqlalchemy import Engine

from alphalens.config import AppConfig
from alphalens.data.calendar import last_completed_session, sessions_before, trading_sessions
from alphalens.data.normalize import normalize_prices
from alphalens.data.providers.base import MarketDataProvider, ProviderError
from alphalens.data.retry import call_with_retries
from alphalens.data.validation import ValidationIssue, validate_prices
from alphalens.database.engine import session_scope
from alphalens.database.repositories import ingestion as runs
from alphalens.database.repositories.prices import (
    get_coverage,
    get_equity_ids,
    get_stored_closes,
    upsert_prices,
)
from alphalens.ids import new_run_id
from alphalens.logging_utils import get_logger

Mode = Literal["full", "incremental", "refresh_history", "single"]
log = get_logger("data_ingestion")

ADJUSTMENT_BASIS_CHANGED = "adjustment_basis_changed"
INCOMPLETE_SESSION_DROPPED = "incomplete_session_dropped"
FETCH_FAILED = "fetch_failed"
# Relative tolerance when comparing stored and re-fetched adjustment ratios.
_ADJ_RTOL = 1e-6


@dataclass
class TickerResult:
    ticker: str
    status: Literal["succeeded", "failed", "up_to_date"]
    requested_start: date | None = None
    requested_end: date | None = None
    rows_fetched: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    rejected: int = 0
    flagged: int = 0
    full_refresh_triggered: bool = False
    message: str = ""


@dataclass
class IngestionReport:
    run_id: str
    mode: Mode
    end_session: date
    results: list[TickerResult] = field(default_factory=list)

    @property
    def failed(self) -> list[str]:
        return [r.ticker for r in self.results if r.status == "failed"]

    @property
    def status(self) -> str:
        if not self.results:
            return "succeeded"
        if len(self.failed) == len(self.results):
            return "failed"
        return "partial" if self.failed else "succeeded"

    def total(self, attr: str) -> int:
        return sum(getattr(r, attr) for r in self.results)


class IngestionPipeline:
    def __init__(
        self,
        provider: MarketDataProvider,
        engine: Engine,
        config: AppConfig,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.provider = provider
        self.engine = engine
        self.cfg = config.ingestion
        self.extreme = config.validation.extreme_return_threshold
        self.clock = clock
        self._sleep = sleep

    # ------------------------------------------------------------------ public API

    def run(self, mode: Mode, tickers: list[str] | None = None) -> IngestionReport:
        now = self.clock()
        end_session = last_completed_session(now, self.cfg.exchange_calendar)

        with session_scope(self.engine) as s:
            equity_ids = get_equity_ids(s, tickers)
            coverage = get_coverage(s)
        if tickers is not None:
            unknown = sorted(set(tickers) - equity_ids.keys())
            if unknown:
                raise ValueError(
                    f"unknown or inactive tickers (run seed_database.py first?): {unknown}"
                )

        run_id = new_run_id("ing", now)
        with session_scope(self.engine) as s:
            runs.create_run(
                s,
                run_id,
                self.provider.name,
                mode,
                len(equity_ids),
                parameters={
                    "tickers": tickers,
                    "end_session": end_session.date().isoformat(),
                    "start_date": self.cfg.start_date.isoformat(),
                },
            )
        report = IngestionReport(run_id, mode, end_session.date())
        log.info(
            "ingestion started", extra={"run_id": run_id, "mode": mode, "tickers": len(equity_ids)}
        )

        for ticker, equity_id in equity_ids.items():
            cov = coverage.get(equity_id)
            try:
                result = self._ingest_ticker(
                    run_id,
                    ticker,
                    equity_id,
                    mode,
                    cov.last_date if cov else None,
                    end_session,
                    now.date(),
                )
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                result = TickerResult(ticker, "failed", message=message)
                with session_scope(self.engine) as s:
                    runs.record_issues(
                        s, run_id, [ValidationIssue(ticker, "error", FETCH_FAILED, message)]
                    )
                log.error(
                    "ticker failed", extra={"run_id": run_id, "ticker": ticker, "error": message}
                )
            report.results.append(result)

        with session_scope(self.engine) as s:
            runs.finish_run(
                s,
                run_id,
                report.status,
                tickers_succeeded=len(report.results) - len(report.failed),
                rows_processed=report.total("rows_fetched"),
                rows_inserted=report.total("inserted"),
                rows_updated=report.total("updated"),
                rows_rejected=report.total("rejected"),
            )
        log.info(
            "ingestion finished",
            extra={
                "run_id": run_id,
                "status": report.status,
                "failed": report.failed,
                "rows_inserted": report.total("inserted"),
                "rows_updated": report.total("updated"),
            },
        )
        return report

    # ------------------------------------------------------------------ internals

    def _fetch(self, ticker: str, start: date, end: date) -> pd.DataFrame:
        kwargs = {"sleep": self._sleep} if self._sleep is not None else {}
        raw = call_with_retries(
            lambda: self.provider.fetch_prices(ticker, start, end),
            retry_on=(ProviderError,),
            max_retries=self.cfg.max_retries,
            backoff_initial=self.cfg.backoff_initial_seconds,
            backoff_multiplier=self.cfg.backoff_multiplier,
            context={"ticker": ticker, "component": "data_ingestion"},
            **kwargs,
        )
        return normalize_prices(raw)

    def _request_start(self, mode: Mode, last_stored: date | None) -> date:
        if mode == "incremental" and last_stored is not None:
            back = sessions_before(
                pd.Timestamp(last_stored),
                self.cfg.incremental_overlap_sessions,
                self.cfg.exchange_calendar,
            )
            return max(back.date(), self.cfg.start_date)
        return self.cfg.start_date

    def _basis_changed(self, equity_id: int, fetched: pd.DataFrame) -> bool:
        """True if any overlapping session's close or adjusted close differs from storage.

        Comparing values (not the adjusted/close ratio) catches both new dividends
        (adjusted close rescaled) and new splits (close and adjusted close rescaled
        together, which leaves their ratio unchanged).
        """
        if fetched.empty:
            return False
        with session_scope(self.engine) as s:
            stored = get_stored_closes(
                s,
                equity_id,
                fetched["trade_date"].min().date(),
                fetched["trade_date"].max().date(),
            )
        new = fetched.set_index("trade_date")[["close", "adjusted_close"]]
        both = stored.join(new, how="inner", suffixes=("_old", "_new"))
        for col in ("close", "adjusted_close"):
            pair = both[[f"{col}_old", f"{col}_new"]].dropna()
            if not np.allclose(pair.iloc[:, 0], pair.iloc[:, 1], rtol=_ADJ_RTOL, atol=0.0):
                return True
        return False

    def _ingest_ticker(
        self,
        run_id: str,
        ticker: str,
        equity_id: int,
        mode: Mode,
        last_stored: date | None,
        end_session: pd.Timestamp,
        today: date,
    ) -> TickerResult:
        start = self._request_start(mode, last_stored)
        end = end_session.date()
        result = TickerResult(ticker, "succeeded", requested_start=start, requested_end=end)
        if start > end:
            result.status = "up_to_date"
            return result

        issues: list[ValidationIssue] = []
        df = self._fetch(ticker, start, end)

        if mode == "incremental" and last_stored is not None and self._basis_changed(equity_id, df):
            issues.append(
                ValidationIssue(
                    ticker,
                    "warning",
                    ADJUSTMENT_BASIS_CHANGED,
                    "stored closes were rescaled by the provider (new dividend or split); "
                    "re-fetching full history",
                )
            )
            result.full_refresh_triggered = True
            result.requested_start = start = self.cfg.start_date
            df = self._fetch(ticker, start, end)

        # Never store a bar for a session that had not closed when the run started.
        incomplete = df["trade_date"] > end_session
        if incomplete.any():
            issues.append(
                ValidationIssue(
                    ticker,
                    "warning",
                    INCOMPLETE_SESSION_DROPPED,
                    f"dropped {int(incomplete.sum())} row(s) after last completed session {end}",
                )
            )
            df = df.loc[~incomplete]

        result.rows_fetched = len(df)
        sessions = trading_sessions(start, end, self.cfg.exchange_calendar)
        checked = validate_prices(
            df, sessions=sessions, today=today, extreme_return_threshold=self.extreme
        )
        issues.extend(checked.issues)

        with session_scope(self.engine) as s:
            counts = upsert_prices(s, equity_id, checked.valid, run_id)
            runs.record_issues(s, run_id, issues)

        result.inserted, result.updated, result.unchanged = (
            counts.inserted,
            counts.updated,
            counts.unchanged,
        )
        result.rejected = len(checked.rejected)
        result.flagged = checked.flagged_count
        log.info(
            "ticker ingested",
            extra={
                "run_id": run_id,
                "ticker": ticker,
                "start": start,
                "end": end,
                "records_processed": result.rows_fetched,
                "inserted": result.inserted,
                "updated": result.updated,
                "rejected": result.rejected,
                "flagged": result.flagged,
            },
        )
        return result
