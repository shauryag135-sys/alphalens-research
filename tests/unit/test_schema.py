"""Static checks on the ORM metadata (no database required)."""

from alphalens.database.models import Base

EXPECTED_TABLES = {
    "equities",
    "universes",
    "universe_members",
    "ingestion_runs",
    "ingestion_errors",
    "dataset_versions",
    "daily_prices",
    "equity_features",
    "model_runs",
    "model_metrics",
    "predictions",
    "strategy_configs",
    "backtest_runs",
    "backtest_trades",
    "portfolio_daily",
    "portfolio_holdings",
    "backtest_metrics",
    "experiments",
    "research_notes",
    "watchlists",
    "watchlist_members",
}


def test_all_blueprint_tables_are_defined():
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_required_indexes_exist():
    def indexed(table: str) -> set[tuple[str, ...]]:
        return {tuple(c.name for c in ix.columns) for ix in Base.metadata.tables[table].indexes}

    assert ("trade_date",) in indexed("daily_prices")
    assert ("trade_date",) in indexed("equity_features")
    assert ("prediction_date",) in indexed("predictions")
    assert ("run_id",) in indexed("backtest_trades")


def test_lookahead_guards_are_declared():
    def checks(table: str) -> set[str]:
        return {c.name for c in Base.metadata.tables[table].constraints if c.name}

    assert "ck_backtest_trades_no_lookahead" in checks("backtest_trades")
    assert "ck_predictions_no_lookahead" in checks("predictions")
