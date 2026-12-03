"""Ingestion run and error records."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import func, insert, update
from sqlalchemy.orm import Session

from alphalens.data.validation import ValidationIssue
from alphalens.database.models import IngestionError, IngestionRun


def create_run(
    session: Session,
    run_id: str,
    provider: str,
    mode: str,
    tickers_requested: int,
    parameters: dict | None = None,
) -> None:
    session.add(
        IngestionRun(
            run_id=run_id,
            provider=provider,
            mode=mode,
            status="running",
            tickers_requested=tickers_requested,
            parameters=parameters,
        )
    )
    session.flush()


def record_issues(session: Session, run_id: str, issues: Iterable[ValidationIssue]) -> int:
    rows = [
        {
            "run_id": run_id,
            "ticker": i.ticker,
            "severity": i.severity,
            "error_type": i.issue_type,
            "description": i.description,
            "trade_date": i.trade_date,
        }
        for i in issues
    ]
    if rows:
        session.execute(insert(IngestionError), rows)
    return len(rows)


def finish_run(session: Session, run_id: str, status: str, **totals: int) -> None:
    session.execute(
        update(IngestionRun)
        .where(IngestionRun.run_id == run_id)
        .values(status=status, finished_at=func.now(), **totals)
    )
