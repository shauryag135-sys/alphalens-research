"""End-to-end ingestion against PostgreSQL, using an in-memory fake provider."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest
from sqlalchemy import delete, func, select, text

from alphalens.config import AppConfig, UniverseConfig
from alphalens.data.ingestion import ADJUSTMENT_BASIS_CHANGED, IngestionPipeline
from alphalens.data.validation import CONFLICTING_DUPLICATE, NONPOSITIVE_PRICE
from alphalens.database.engine import session_scope
from alphalens.database.models import DailyPrice, IngestionError, IngestionRun
from alphalens.database.repositories.equities import sync_universe_config
from alphalens.database.repositories.prices import get_prices

pytestmark = pytest.mark.integration

TICKERS = ["AAA", "BBB", "CCC"]
# Thursday 2024-03-28, after the 16:00 ET close.
AFTER_CLOSE = datetime(2024, 3, 28, 21, 0, tzinfo=UTC)
CONFIG = AppConfig.model_validate(
    {
        "ingestion": {
            "start_date": "2024-01-02",
            "incremental_overlap_sessions": 3,
            "max_retries": 2,
            "backoff_initial_seconds": 0,
        }
    }
)


@pytest.fixture
def clean_db(migrated_engine):
    with migrated_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE daily_prices, ingestion_errors, ingestion_runs, dataset_versions, "
                "universe_members, universes, equities RESTART IDENTITY CASCADE"
            )
        )
    universe = UniverseConfig(
        name="test",
        equities=[{"ticker": t, "company_name": t, "sector": "Test"} for t in TICKERS],
    )
    with session_scope(migrated_engine) as s:
        sync_universe_config(s, universe, date(2024, 1, 2))
    return migrated_engine


@pytest.fixture
def provider(fake_provider_cls, price_factory):
    return fake_provider_cls({t: price_factory(t, seed=i) for i, t in enumerate(TICKERS)})


def _pipeline(provider, engine, now=AFTER_CLOSE):
    return IngestionPipeline(provider, engine, CONFIG, clock=lambda: now, sleep=lambda _: None)


def _count(engine, model, *where):
    with engine.connect() as conn:
        return conn.scalar(select(func.count()).select_from(model).where(*where))


def test_full_ingestion_stores_every_session(clean_db, provider):
    report = _pipeline(provider, clean_db).run("full")
    expected = len(provider.data["AAA"])  # 61 sessions in Q1 2024 through 28 March
    assert report.status == "succeeded"
    assert report.end_session == date(2024, 3, 28)
    assert report.total("inserted") == 3 * expected
    assert _count(clean_db, DailyPrice) == 3 * expected

    with clean_db.connect() as conn:
        run = conn.execute(select(IngestionRun)).one()
    assert run.status == "succeeded"
    assert run.rows_inserted == 3 * expected
    assert run.finished_at is not None


def test_stored_values_round_trip_exactly(clean_db, provider):
    _pipeline(provider, clean_db).run("full")
    with session_scope(clean_db) as s:
        stored = get_prices(s, ["AAA"])
    src = provider.data["AAA"].reset_index(drop=True)
    for col in ("open", "high", "low", "close", "adjusted_close"):
        assert (stored[col].to_numpy() == src[col].to_numpy()).all(), col
    assert stored["trade_date"].tolist() == src["trade_date"].tolist()


def test_rerun_is_idempotent(clean_db, provider):
    _pipeline(provider, clean_db).run("full")
    before = _count(clean_db, DailyPrice)
    report = _pipeline(provider, clean_db).run("full")
    assert report.total("inserted") == 0
    assert report.total("updated") == 0
    assert report.total("unchanged") == before
    assert _count(clean_db, DailyPrice) == before


def test_one_failing_ticker_does_not_stop_the_run(clean_db, provider):
    provider.always_fail.add("BBB")
    report = _pipeline(provider, clean_db).run("full")
    assert report.status == "partial"
    assert report.failed == ["BBB"]
    assert {r.ticker for r in report.results if r.status == "succeeded"} == {"AAA", "CCC"}
    # BBB was attempted 1 + max_retries times.
    assert sum(1 for c in provider.calls if c[0] == "BBB") == 3
    with clean_db.connect() as conn:
        err = conn.execute(select(IngestionError).where(IngestionError.ticker == "BBB")).one()
        run = conn.execute(select(IngestionRun)).one()
    assert err.error_type == "fetch_failed"
    assert "simulated outage" in err.description
    assert run.status == "partial"
    assert run.tickers_succeeded == 2


def test_all_tickers_failing_marks_run_failed(clean_db, provider):
    provider.always_fail.update(TICKERS)
    assert _pipeline(provider, clean_db).run("full").status == "failed"


def test_transient_errors_are_retried(clean_db, provider):
    provider.fail_times["AAA"] = 2
    report = _pipeline(provider, clean_db).run("full")
    assert report.status == "succeeded"
    assert sum(1 for c in provider.calls if c[0] == "AAA") == 3


def test_incremental_requests_only_new_sessions_plus_overlap(clean_db, provider, price_factory):
    full = provider.data["AAA"]
    for t in TICKERS:
        provider.data[t] = provider.data[t][provider.data[t]["trade_date"] <= "2024-03-15"]
    _pipeline(provider, clean_db, datetime(2024, 3, 15, 21, 0, tzinfo=UTC)).run("full")

    provider.data["AAA"] = full
    provider.calls.clear()
    report = _pipeline(provider, clean_db).run("incremental", ["AAA"])
    [(ticker, start, end)] = provider.calls
    # Last stored session is Fri 15 March; 3 sessions earlier is Tue 12 March.
    assert (ticker, start, end) == ("AAA", date(2024, 3, 12), date(2024, 3, 28))
    [r] = report.results
    assert r.inserted == 9  # 18..28 March
    assert r.unchanged == 4  # the overlap 12..15 March
    assert not r.full_refresh_triggered


def test_incremental_with_no_stored_data_fetches_full_history(clean_db, provider):
    _pipeline(provider, clean_db).run("incremental", ["AAA"])
    assert provider.calls[0][1] == date(2024, 1, 2)


def test_new_dividend_rescaling_triggers_full_refresh(clean_db, provider, price_factory):
    """After a dividend, the provider rescales all historical adjusted closes. Appending
    only new rows would mix two adjustment bases; the pipeline must rewrite history."""
    original = price_factory("AAA", seed=0, end="2024-03-15")
    provider.data["AAA"] = original
    _pipeline(provider, clean_db, datetime(2024, 3, 15, 21, 0, tzinfo=UTC)).run("single", ["AAA"])

    rescaled = price_factory("AAA", seed=0, adj_factor=0.99)  # same closes, new basis
    provider.data["AAA"] = rescaled
    report = _pipeline(provider, clean_db).run("incremental", ["AAA"])
    [r] = report.results
    assert r.full_refresh_triggered
    assert r.requested_start == date(2024, 1, 2)
    assert r.updated == len(original)  # every historical adjusted close rewritten
    assert r.inserted == len(rescaled) - len(original)

    with session_scope(clean_db) as s:
        stored = get_prices(s, ["AAA"])
    ratio = stored["adjusted_close"] / stored["close"]
    assert ratio.to_numpy() == pytest.approx(0.99, rel=1e-12)  # one consistent basis
    with clean_db.connect() as conn:
        types = set(conn.scalars(select(IngestionError.error_type)))
    assert ADJUSTMENT_BASIS_CHANGED in types


def test_new_split_rescaling_triggers_full_refresh(clean_db, provider, price_factory):
    """Yahoo's close and volume are split-adjusted. After a 10:1 split the provider
    divides every historical close by 10 while adjusted/close stays the same, so the
    pipeline must compare values, not the ratio, or it would store a fake -90% day."""
    before_split = price_factory("AAA", seed=0, end="2024-03-15", adj_factor=0.99)
    provider.data["AAA"] = before_split
    _pipeline(provider, clean_db, datetime(2024, 3, 15, 21, 0, tzinfo=UTC)).run("single", ["AAA"])

    after_split = price_factory("AAA", seed=0, adj_factor=0.99)
    for col in ("open", "high", "low", "close", "adjusted_close"):
        after_split[col] /= 10
    after_split["volume"] *= 10
    provider.data["AAA"] = after_split

    [r] = _pipeline(provider, clean_db).run("incremental", ["AAA"]).results
    assert r.full_refresh_triggered
    assert r.updated == len(before_split)

    with session_scope(clean_db) as s:
        stored = get_prices(s, ["AAA"])
    daily = stored["close"].pct_change().dropna()
    assert daily.abs().max() < 0.1  # no artificial -90% session anywhere


def test_partial_bar_for_open_session_is_never_stored(clean_db, provider):
    # 15:00 UTC on 28 March: the market is open, so the last completed session is 27 March.
    report = _pipeline(provider, clean_db, datetime(2024, 3, 28, 15, 0, tzinfo=UTC)).run(
        "full", ["AAA"]
    )
    assert report.end_session == date(2024, 3, 27)
    with clean_db.connect() as conn:
        latest = conn.scalar(select(func.max(DailyPrice.trade_date)))
    assert latest == date(2024, 3, 27)


def test_invalid_rows_are_rejected_and_recorded(clean_db, provider):
    df = provider.data["AAA"].copy()
    df.loc[5, "close"] = 0.0
    dup = df.iloc[[8]].copy()
    dup["close"] *= 1.1
    provider.data["AAA"] = pd.concat([df, dup], ignore_index=True)

    report = _pipeline(provider, clean_db).run("full", ["AAA"])
    [r] = report.results
    assert r.rejected == 3  # zero close + both copies of the conflicting duplicate
    assert _count(clean_db, DailyPrice) == len(df) - 2
    with clean_db.connect() as conn:
        reasons = set(
            conn.scalars(
                select(IngestionError.error_type).where(IngestionError.severity == "error")
            )
        )
    assert reasons == {NONPOSITIVE_PRICE, CONFLICTING_DUPLICATE}


def test_flagged_rows_are_stored_with_flags(clean_db, provider):
    df = provider.data["AAA"].copy()
    df.loc[4, "open"] = df.loc[4, "high"] * 1.05
    provider.data["AAA"] = df
    _pipeline(provider, clean_db).run("full", ["AAA"])
    with clean_db.connect() as conn:
        flags = conn.scalar(
            select(DailyPrice.quality_flags).where(
                DailyPrice.trade_date == df.loc[4, "trade_date"].date()
            )
        )
    assert flags == ["open_outside_range"]


def test_refresh_history_overwrites_provider_corrections(clean_db, provider):
    _pipeline(provider, clean_db).run("full")
    corrected = provider.data["BBB"].copy()
    corrected.loc[10, "volume"] += 12_345  # provider revises an old observation
    provider.data["BBB"] = corrected
    report = _pipeline(provider, clean_db).run("refresh_history")
    by_ticker = {r.ticker: r for r in report.results}
    assert by_ticker["BBB"].updated == 1
    assert by_ticker["AAA"].updated == 0


def test_unknown_ticker_is_rejected_before_any_request(clean_db, provider):
    with pytest.raises(ValueError, match="ZZZ"):
        _pipeline(provider, clean_db).run("single", ["ZZZ"])
    assert provider.calls == []
    assert _count(clean_db, IngestionRun) == 0


def test_errors_cascade_when_run_deleted(clean_db, provider):
    provider.always_fail.add("AAA")
    report = _pipeline(provider, clean_db).run("single", ["AAA"])
    with clean_db.begin() as conn:
        conn.execute(delete(IngestionRun).where(IngestionRun.run_id == report.run_id))
    assert _count(clean_db, IngestionError) == 0
