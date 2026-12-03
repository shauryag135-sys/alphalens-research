"""SQLAlchemy ORM schema for AlphaLens.

Conventions
-----------
* Financial values that are queried or constrained have explicit typed columns.
  Flexible, rarely-queried payloads (hyperparameters, full run configurations,
  warnings) use JSONB.
* Run-like entities (ingestion runs, dataset versions, model runs, backtest runs,
  experiments) use application-generated string IDs such as
  ``bt_20261202T153000_3f9a1c`` so they can double as artifact directory names.
* Enumerations are stored as short strings guarded by CHECK constraints rather
  than PostgreSQL ENUM types, which are awkward to alter in migrations.
* Look-ahead safeguards that can be expressed as row-level rules are enforced in
  the database as well as in Python (e.g. a trade cannot execute on or before the
  session whose close produced its signal).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Deterministic constraint names so Alembic migrations are stable and reviewable.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

RUN_STATUSES = ("pending", "running", "succeeded", "partial", "failed")
_RUN_ID = String(64)


def _status_check(column: str = "status") -> CheckConstraint:
    values = ", ".join(f"'{s}'" for s in RUN_STATUSES)
    return CheckConstraint(f"{column} IN ({values})", name="valid_status")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# --------------------------------------------------------------------------- reference data


class Equity(Base):
    """A tradable instrument: a common stock or a benchmark ETF."""

    __tablename__ = "equities"

    equity_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticker: Mapped[str] = mapped_column(String(20), unique=True)
    company_name: Mapped[str | None] = mapped_column(String(200))
    asset_type: Mapped[str] = mapped_column(String(20), server_default="equity")
    sector: Mapped[str | None] = mapped_column(String(100))
    industry: Mapped[str | None] = mapped_column(String(100))
    exchange: Mapped[str | None] = mapped_column(String(30))
    currency: Mapped[str] = mapped_column(String(10), server_default="USD")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint("asset_type IN ('equity', 'etf')", name="valid_asset_type"),
        CheckConstraint("ticker = upper(ticker)", name="ticker_uppercase"),
    )


class Universe(Base):
    __tablename__ = "universes"

    universe_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class UniverseMember(Base):
    """Membership with an effective date range, so point-in-time universes are possible.

    ``effective_end`` is exclusive; NULL means "still a member".
    """

    __tablename__ = "universe_members"

    universe_id: Mapped[int] = mapped_column(
        ForeignKey("universes.universe_id", ondelete="CASCADE"), primary_key=True
    )
    equity_id: Mapped[int] = mapped_column(ForeignKey("equities.equity_id"), primary_key=True)
    effective_start: Mapped[date] = mapped_column(Date, primary_key=True)
    effective_end: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (
        CheckConstraint(
            "effective_end IS NULL OR effective_end > effective_start", name="valid_range"
        ),
    )


# --------------------------------------------------------------------------- ingestion & provenance


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"

    run_id: Mapped[str] = mapped_column(_RUN_ID, primary_key=True)
    provider: Mapped[str] = mapped_column(String(50))
    mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), server_default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tickers_requested: Mapped[int] = mapped_column(Integer, server_default="0")
    tickers_succeeded: Mapped[int] = mapped_column(Integer, server_default="0")
    rows_processed: Mapped[int] = mapped_column(BigInteger, server_default="0")
    rows_inserted: Mapped[int] = mapped_column(BigInteger, server_default="0")
    rows_updated: Mapped[int] = mapped_column(BigInteger, server_default="0")
    rows_rejected: Mapped[int] = mapped_column(BigInteger, server_default="0")
    parameters: Mapped[dict | None] = mapped_column(JSONB)

    __table_args__ = (
        _status_check(),
        CheckConstraint(
            "mode IN ('full', 'incremental', 'refresh_history', 'single')", name="valid_mode"
        ),
        CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="valid_times"),
    )


class IngestionError(Base):
    __tablename__ = "ingestion_errors"

    error_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("ingestion_runs.run_id", ondelete="CASCADE"), index=True
    )
    ticker: Mapped[str | None] = mapped_column(String(20))
    severity: Mapped[str] = mapped_column(String(10), server_default="error")
    error_type: Mapped[str] = mapped_column(String(50))
    description: Mapped[str] = mapped_column(Text)
    trade_date: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()

    __table_args__ = (CheckConstraint("severity IN ('warning', 'error')", name="valid_severity"),)


class DatasetVersion(Base):
    """An immutable, checksummed snapshot definition of the price data used by a run."""

    __tablename__ = "dataset_versions"

    dataset_version_id: Mapped[str] = mapped_column(_RUN_ID, primary_key=True)
    description: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(50))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    row_count: Mapped[int] = mapped_column(BigInteger)
    ticker_count: Mapped[int] = mapped_column(Integer)
    checksum: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created_at()

    __table_args__ = (CheckConstraint("end_date >= start_date", name="valid_range"),)


# --------------------------------------------------------------------------- market data


class DailyPrice(Base):
    """One trading session of OHLCV data for one instrument, as reported by the provider.

    With Yahoo, ``open/high/low/close/volume`` are split-adjusted (not dividend-adjusted)
    and ``adjusted_close`` is split- and dividend-adjusted, both relative to the latest
    corporate action. Adjusted opens are derived as ``open * adjusted_close / close``.
    """

    __tablename__ = "daily_prices"

    equity_id: Mapped[int] = mapped_column(ForeignKey("equities.equity_id"), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True, index=True)

    open_price: Mapped[float | None] = mapped_column(Double)
    high_price: Mapped[float | None] = mapped_column(Double)
    low_price: Mapped[float | None] = mapped_column(Double)
    close_price: Mapped[float] = mapped_column(Double)
    adjusted_close: Mapped[float | None] = mapped_column(Double)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    dividend: Mapped[float] = mapped_column(Double, server_default="0")
    split_ratio: Mapped[float | None] = mapped_column(Double)

    # Non-fatal validation findings, e.g. {'open_outside_range', 'extreme_return'}.
    quality_flags: Mapped[list[str]] = mapped_column(
        ARRAY(String(40)), server_default=text("'{}'::varchar[]")
    )
    data_source: Mapped[str] = mapped_column(String(50))
    ingestion_run_id: Mapped[str | None] = mapped_column(
        ForeignKey("ingestion_runs.run_id", ondelete="SET NULL")
    )
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("close_price > 0", name="close_positive"),
        CheckConstraint("open_price IS NULL OR open_price > 0", name="open_positive"),
        CheckConstraint("low_price IS NULL OR low_price > 0", name="low_positive"),
        CheckConstraint("adjusted_close IS NULL OR adjusted_close > 0", name="adj_close_positive"),
        CheckConstraint("volume IS NULL OR volume >= 0", name="volume_nonnegative"),
        CheckConstraint("dividend >= 0", name="dividend_nonnegative"),
        CheckConstraint("split_ratio IS NULL OR split_ratio > 0", name="split_positive"),
        CheckConstraint(
            "high_price IS NULL OR low_price IS NULL OR high_price >= low_price",
            name="high_gte_low",
        ),
    )


class EquityFeature(Base):
    """Feature values computed from data available at the close of ``trade_date``.

    The column set matches feature version 1.0; new features are added via migrations
    together with a new ``feature_version`` so older rows remain interpretable.
    """

    __tablename__ = "equity_features"

    equity_id: Mapped[int] = mapped_column(ForeignKey("equities.equity_id"), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    feature_version: Mapped[str] = mapped_column(String(30), primary_key=True)

    return_1d: Mapped[float | None] = mapped_column(Double)
    return_5d: Mapped[float | None] = mapped_column(Double)
    return_21d: Mapped[float | None] = mapped_column(Double)
    momentum_63d: Mapped[float | None] = mapped_column(Double)
    momentum_126d: Mapped[float | None] = mapped_column(Double)
    volatility_21d: Mapped[float | None] = mapped_column(Double)
    volatility_63d: Mapped[float | None] = mapped_column(Double)
    rsi_14: Mapped[float | None] = mapped_column(Double)
    sma_20_ratio: Mapped[float | None] = mapped_column(Double)
    sma_50_ratio: Mapped[float | None] = mapped_column(Double)
    sma_200_ratio: Mapped[float | None] = mapped_column(Double)
    volume_zscore: Mapped[float | None] = mapped_column(Double)
    bollinger_zscore: Mapped[float | None] = mapped_column(Double)

    created_at: Mapped[datetime] = _created_at()

    __table_args__ = (
        CheckConstraint("rsi_14 IS NULL OR (rsi_14 >= 0 AND rsi_14 <= 100)", name="rsi_range"),
        CheckConstraint("volatility_21d IS NULL OR volatility_21d >= 0", name="vol21_nonneg"),
        CheckConstraint("volatility_63d IS NULL OR volatility_63d >= 0", name="vol63_nonneg"),
    )


# --------------------------------------------------------------------------- machine learning


class ModelRun(Base):
    __tablename__ = "model_runs"

    model_run_id: Mapped[str] = mapped_column(_RUN_ID, primary_key=True)
    model_type: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    feature_version: Mapped[str] = mapped_column(String(30))
    dataset_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("dataset_versions.dataset_version_id")
    )
    prediction_horizon_sessions: Mapped[int] = mapped_column(Integer)
    train_start: Mapped[date] = mapped_column(Date)
    train_end: Mapped[date] = mapped_column(Date)
    validation_start: Mapped[date | None] = mapped_column(Date)
    validation_end: Mapped[date | None] = mapped_column(Date)
    test_start: Mapped[date | None] = mapped_column(Date)
    test_end: Mapped[date | None] = mapped_column(Date)
    hyperparameters: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    feature_list: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    random_seed: Mapped[int | None] = mapped_column(Integer)
    training_samples: Mapped[int | None] = mapped_column(BigInteger)
    artifact_path: Mapped[str | None] = mapped_column(String(500))
    git_commit: Mapped[str | None] = mapped_column(String(40))
    environment: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        _status_check(),
        CheckConstraint("prediction_horizon_sessions > 0", name="horizon_positive"),
        CheckConstraint("train_end >= train_start", name="train_range"),
        # Chronological ordering of splits: validation after training, test after validation.
        CheckConstraint(
            "validation_start IS NULL OR validation_start > train_end",
            name="validation_after_train",
        ),
        CheckConstraint(
            "test_start IS NULL OR test_start > COALESCE(validation_end, train_end)",
            name="test_after_validation",
        ),
    )


class ModelMetric(Base):
    __tablename__ = "model_metrics"

    model_run_id: Mapped[str] = mapped_column(
        ForeignKey("model_runs.model_run_id", ondelete="CASCADE"), primary_key=True
    )
    split: Mapped[str] = mapped_column(String(20), primary_key=True)
    fold_number: Mapped[int] = mapped_column(Integer, primary_key=True)  # 0 = aggregate
    metric_name: Mapped[str] = mapped_column(String(50), primary_key=True)
    metric_value: Mapped[float | None] = mapped_column(Double)

    __table_args__ = (
        CheckConstraint("split IN ('train', 'validation', 'test', 'cv')", name="valid_split"),
        CheckConstraint("fold_number >= 0", name="fold_nonnegative"),
    )


class Prediction(Base):
    """An out-of-sample model probability, with the cutoff of the data the model saw."""

    __tablename__ = "predictions"

    model_run_id: Mapped[str] = mapped_column(
        ForeignKey("model_runs.model_run_id", ondelete="CASCADE"), primary_key=True
    )
    equity_id: Mapped[int] = mapped_column(ForeignKey("equities.equity_id"), primary_key=True)
    prediction_date: Mapped[date] = mapped_column(Date, primary_key=True, index=True)
    probability: Mapped[float] = mapped_column(Double)
    training_cutoff: Mapped[date] = mapped_column(Date)

    __table_args__ = (
        CheckConstraint("probability >= 0 AND probability <= 1", name="probability_range"),
        # A model may only score dates strictly after the last date it trained on.
        CheckConstraint("training_cutoff < prediction_date", name="no_lookahead"),
    )


# --------------------------------------------------------------------------- strategies & backtests


class StrategyConfig(Base):
    __tablename__ = "strategy_configs"

    strategy_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100))
    strategy_type: Mapped[str] = mapped_column(String(50))
    strategy_version: Mapped[str] = mapped_column(String(30), server_default="1.0")
    parameters: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()

    __table_args__ = (UniqueConstraint("name", "strategy_version"),)


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    run_id: Mapped[str] = mapped_column(_RUN_ID, primary_key=True)
    strategy_id: Mapped[int | None] = mapped_column(ForeignKey("strategy_configs.strategy_id"))
    dataset_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("dataset_versions.dataset_version_id")
    )
    model_run_id: Mapped[str | None] = mapped_column(ForeignKey("model_runs.model_run_id"))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    initial_capital: Mapped[float] = mapped_column(Double)
    benchmark_ticker: Mapped[str] = mapped_column(String(20))
    configuration: Mapped[dict] = mapped_column(JSONB)
    warnings: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    error_message: Mapped[str | None] = mapped_column(Text)
    git_commit: Mapped[str | None] = mapped_column(String(40))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        _status_check(),
        CheckConstraint("end_date > start_date", name="valid_range"),
        CheckConstraint("initial_capital > 0", name="capital_positive"),
    )


class BacktestTrade(Base):
    __tablename__ = "backtest_trades"

    trade_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("backtest_runs.run_id", ondelete="CASCADE"), index=True
    )
    equity_id: Mapped[int] = mapped_column(ForeignKey("equities.equity_id"))
    signal_date: Mapped[date] = mapped_column(Date)
    execution_date: Mapped[date] = mapped_column(Date)
    side: Mapped[str] = mapped_column(String(4))
    quantity: Mapped[float] = mapped_column(Double)
    reference_price: Mapped[float] = mapped_column(Double)
    execution_price: Mapped[float] = mapped_column(Double)
    commission: Mapped[float] = mapped_column(Double, server_default="0")
    slippage_cost: Mapped[float] = mapped_column(Double, server_default="0")

    __table_args__ = (
        CheckConstraint("side IN ('BUY', 'SELL')", name="valid_side"),
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("reference_price > 0 AND execution_price > 0", name="prices_positive"),
        CheckConstraint("commission >= 0 AND slippage_cost >= 0", name="costs_nonnegative"),
        # Signals form after a session's close; execution is the next session at the earliest.
        CheckConstraint("execution_date > signal_date", name="no_lookahead"),
    )


class PortfolioDaily(Base):
    __tablename__ = "portfolio_daily"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("backtest_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    nav: Mapped[float] = mapped_column(Double)
    cash: Mapped[float] = mapped_column(Double)
    holdings_value: Mapped[float] = mapped_column(Double)
    daily_return: Mapped[float | None] = mapped_column(Double)
    turnover: Mapped[float] = mapped_column(Double, server_default="0")
    gross_exposure: Mapped[float] = mapped_column(Double, server_default="0")
    transaction_costs: Mapped[float] = mapped_column(Double, server_default="0")

    __table_args__ = (
        # NAV must reconcile to cash + holdings (tolerance for float rounding).
        CheckConstraint(
            "abs(nav - (cash + holdings_value)) <= 1e-6 * greatest(1.0, abs(nav))",
            name="nav_reconciles",
        ),
        CheckConstraint("turnover >= 0 AND transaction_costs >= 0", name="nonnegative_activity"),
    )


class PortfolioHolding(Base):
    __tablename__ = "portfolio_holdings"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("backtest_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    equity_id: Mapped[int] = mapped_column(ForeignKey("equities.equity_id"), primary_key=True)
    quantity: Mapped[float] = mapped_column(Double)
    market_value: Mapped[float] = mapped_column(Double)
    weight: Mapped[float] = mapped_column(Double)


class BacktestMetric(Base):
    __tablename__ = "backtest_metrics"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("backtest_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    metric_name: Mapped[str] = mapped_column(String(50), primary_key=True)
    metric_value: Mapped[float | None] = mapped_column(Double)


# --------------------------------------------------------------------------- research workflow


class Experiment(Base):
    """A reproducible research experiment. Never deleted for having poor results."""

    __tablename__ = "experiments"

    experiment_id: Mapped[str] = mapped_column(_RUN_ID, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    hypothesis: Mapped[str | None] = mapped_column(Text)
    experiment_type: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    configuration: Mapped[dict] = mapped_column(JSONB)
    dataset_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("dataset_versions.dataset_version_id")
    )
    feature_version: Mapped[str | None] = mapped_column(String(30))
    model_run_id: Mapped[str | None] = mapped_column(ForeignKey("model_runs.model_run_id"))
    backtest_run_id: Mapped[str | None] = mapped_column(ForeignKey("backtest_runs.run_id"))
    parent_experiment_id: Mapped[str | None] = mapped_column(
        ForeignKey("experiments.experiment_id")
    )
    git_commit: Mapped[str | None] = mapped_column(String(40))
    warnings: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    is_archived: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        _status_check(),
        CheckConstraint(
            "experiment_type IN ('signal', 'model', 'backtest', 'sensitivity')",
            name="valid_type",
        ),
    )


class ResearchNote(Base):
    __tablename__ = "research_notes"

    note_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    experiment_id: Mapped[str | None] = mapped_column(
        ForeignKey("experiments.experiment_id", ondelete="CASCADE"), index=True
    )
    hypothesis: Mapped[str | None] = mapped_column(Text)
    observations: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Watchlist(Base):
    __tablename__ = "watchlists"

    watchlist_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    created_at: Mapped[datetime] = _created_at()


class WatchlistMember(Base):
    __tablename__ = "watchlist_members"

    watchlist_id: Mapped[int] = mapped_column(
        ForeignKey("watchlists.watchlist_id", ondelete="CASCADE"), primary_key=True
    )
    equity_id: Mapped[int] = mapped_column(ForeignKey("equities.equity_id"), primary_key=True)
    added_at: Mapped[datetime] = _created_at()


# Composite index used by "latest feature snapshot per date" queries.
Index("ix_predictions_equity_date", Prediction.equity_id, Prediction.prediction_date)
