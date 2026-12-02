from datetime import date
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from alphalens.config import (
    AppConfig,
    PortfolioDefaults,
    Settings,
    UniverseConfig,
    load_app_config,
    load_universe,
)


def test_committed_settings_yaml_is_valid():
    cfg = load_app_config()
    assert isinstance(cfg, AppConfig)
    assert cfg.ingestion.start_date == date(2016, 1, 1)
    assert cfg.backtest.execution_timing == "next_session_open"
    assert cfg.portfolio.allow_shorting is False


def test_committed_universe_has_50_unique_equities_and_4_benchmarks():
    universe = load_universe()
    assert len(universe.tickers) == 50
    assert len(set(universe.tickers)) == 50
    assert universe.benchmark_tickers == ["SPY", "QQQ", "IWM", "DIA"]
    assert all(e.sector for e in universe.equities)


def test_tickers_are_normalized_to_uppercase():
    u = UniverseConfig(
        name="t", equities=[{"ticker": " aapl ", "company_name": "Apple", "sector": "IT"}]
    )
    assert u.tickers == ["AAPL"]


@pytest.mark.parametrize("bad", ["", "1ABC", "AA PL", "A" * 21, "AAPL;DROP"])
def test_invalid_tickers_are_rejected(bad):
    with pytest.raises(ValidationError):
        UniverseConfig(name="t", equities=[{"ticker": bad, "company_name": "x", "sector": "x"}])


def test_duplicate_tickers_across_equities_and_benchmarks_are_rejected():
    with pytest.raises(ValidationError, match="duplicate tickers in universe: SPY"):
        UniverseConfig(
            name="t",
            equities=[{"ticker": "SPY", "company_name": "x", "sector": "x"}],
            benchmarks=[{"ticker": "spy", "company_name": "x", "purpose": "x"}],
        )


def test_unknown_yaml_keys_are_rejected(tmp_path: Path):
    path = tmp_path / "settings.yaml"
    path.write_text(yaml.safe_dump({"ingestion": {"max_retires": 3}}))  # typo
    with pytest.raises(ValidationError):
        load_app_config(path)


def test_empty_yaml_uses_defaults(tmp_path: Path):
    path = tmp_path / "settings.yaml"
    path.write_text("")
    assert load_app_config(path) == AppConfig()


def test_negative_costs_rejected():
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"backtest": {"commission_bps": -1}})


def test_position_weight_cannot_exceed_leverage():
    with pytest.raises(ValidationError):
        PortfolioDefaults(max_position_weight=0.5, max_leverage=0.4)


def test_settings_read_from_environment(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:secret@h:5432/db")
    monkeypatch.setenv("DEFAULT_TRANSACTION_COST_BPS", "25")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    s = Settings(_env_file=None)
    assert s.default_transaction_cost_bps == 25
    assert s.openai_api_key is None
    # Secrets are masked in reprs and logs.
    assert "secret" not in repr(s)
    assert s.database_url.get_secret_value().endswith("@h:5432/db")


def test_settings_reject_invalid_values(monkeypatch):
    monkeypatch.setenv("DEFAULT_INITIAL_CAPITAL", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
