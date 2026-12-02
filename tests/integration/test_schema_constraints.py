"""Financial invariants enforced by the database itself."""

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from alphalens.database.models import (
    BacktestRun,
    BacktestTrade,
    DailyPrice,
    Equity,
    ModelRun,
    PortfolioDaily,
    Prediction,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def equity(db_session):
    eq = Equity(ticker="TEST", company_name="Test Corp", sector="Testing")
    db_session.add(eq)
    db_session.flush()
    return eq


def _price(equity_id, **overrides):
    values = dict(
        equity_id=equity_id,
        trade_date=date(2024, 1, 2),
        open_price=100.0,
        high_price=101.0,
        low_price=99.0,
        close_price=100.5,
        adjusted_close=100.5,
        volume=1_000,
        data_source="fixture",
    )
    values.update(overrides)
    return DailyPrice(**values)


def _assert_rejected(session, obj, constraint):
    with pytest.raises(IntegrityError, match=constraint), session.begin_nested():
        session.add(obj)
        session.flush()


def test_valid_price_row_is_accepted_with_defaults(db_session, equity):
    db_session.add(_price(equity.equity_id))
    db_session.flush()
    row = db_session.get(DailyPrice, (equity.equity_id, date(2024, 1, 2)))
    db_session.refresh(row)
    assert row.quality_flags == []
    assert row.dividend == 0


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"close_price": 0.0}, "close_positive"),
        ({"close_price": -5.0}, "close_positive"),
        ({"open_price": 0.0}, "open_positive"),
        ({"volume": -1}, "volume_nonnegative"),
        ({"high_price": 98.0}, "high_gte_low"),
        ({"adjusted_close": 0.0}, "adj_close_positive"),
    ],
)
def test_invalid_prices_are_rejected(db_session, equity, overrides, constraint):
    _assert_rejected(db_session, _price(equity.equity_id, **overrides), constraint)


def test_duplicate_ticker_date_is_rejected(db_session, equity):
    db_session.add(_price(equity.equity_id))
    db_session.flush()
    _assert_rejected(db_session, _price(equity.equity_id), "pk_daily_prices")


def test_lowercase_ticker_is_rejected(db_session):
    _assert_rejected(db_session, Equity(ticker="aapl"), "ticker_uppercase")


@pytest.fixture
def backtest(db_session):
    run = BacktestRun(
        run_id="bt_test",
        start_date=date(2024, 1, 1),
        end_date=date(2024, 12, 31),
        initial_capital=100_000,
        benchmark_ticker="SPY",
        configuration={},
    )
    db_session.add(run)
    db_session.flush()
    return run


def _trade(equity_id, signal_date, execution_date):
    return BacktestTrade(
        run_id="bt_test",
        equity_id=equity_id,
        signal_date=signal_date,
        execution_date=execution_date,
        side="BUY",
        quantity=10,
        reference_price=100.0,
        execution_price=100.05,
    )


def test_trade_cannot_execute_on_its_signal_date(db_session, equity, backtest):
    same_day = _trade(equity.equity_id, date(2024, 1, 31), date(2024, 1, 31))
    _assert_rejected(db_session, same_day, "no_lookahead")


def test_trade_executing_next_session_is_accepted(db_session, equity, backtest):
    db_session.add(_trade(equity.equity_id, date(2024, 1, 31), date(2024, 2, 1)))
    db_session.flush()


def test_nav_must_reconcile_to_cash_plus_holdings(db_session, backtest):
    bad = PortfolioDaily(
        run_id="bt_test",
        trade_date=date(2024, 1, 2),
        nav=100_000.0,
        cash=50_000.0,
        holdings_value=49_000.0,
    )
    _assert_rejected(db_session, bad, "nav_reconciles")


def test_prediction_must_postdate_training_cutoff(db_session, equity):
    db_session.add(
        ModelRun(
            model_run_id="m_test",
            model_type="logistic_regression",
            feature_version="1.0",
            prediction_horizon_sessions=5,
            train_start=date(2016, 1, 1),
            train_end=date(2021, 12, 31),
        )
    )
    db_session.flush()
    leaky = Prediction(
        model_run_id="m_test",
        equity_id=equity.equity_id,
        prediction_date=date(2021, 6, 1),
        probability=0.6,
        training_cutoff=date(2021, 12, 31),
    )
    _assert_rejected(db_session, leaky, "no_lookahead")


def test_model_splits_must_be_chronological(db_session):
    overlapping = ModelRun(
        model_run_id="m_bad",
        model_type="random_forest",
        feature_version="1.0",
        prediction_horizon_sessions=5,
        train_start=date(2016, 1, 1),
        train_end=date(2021, 12, 31),
        validation_start=date(2021, 6, 1),
        validation_end=date(2022, 12, 31),
    )
    _assert_rejected(db_session, overlapping, "validation_after_train")
