"""Typed configuration loading.

Two sources, kept deliberately separate:

* ``Settings`` reads environment variables (and a local ``.env``). Secrets and
  machine-specific values live here and are never committed.
* ``AppConfig`` and ``UniverseConfig`` read the YAML files under ``config/``.
  These hold non-secret research defaults and are version controlled so that
  experiments are reproducible.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"

_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,19}$")


class Settings(BaseSettings):
    """Environment-driven settings. Values come from env vars, then ``.env``."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://alphalens:password@localhost:5432/alphalens"
    )
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    data_provider: Literal["yfinance"] = "yfinance"
    default_benchmark: str = "SPY"
    default_start_date: date = date(2016, 1, 1)
    default_initial_capital: float = Field(default=100_000, gt=0)
    default_transaction_cost_bps: float = Field(default=10, ge=0)
    default_random_seed: int = 42

    openai_api_key: SecretStr | None = None

    @field_validator("openai_api_key", mode="before")
    @classmethod
    def _empty_key_is_none(cls, value: object) -> object:
        return None if value in ("", None) else value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return process-wide settings (cached; call ``get_settings.cache_clear()`` in tests)."""
    return Settings()


# --------------------------------------------------------------------------- YAML


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class IngestionConfig(_Strict):
    provider: Literal["yfinance"] = "yfinance"
    start_date: date = date(2016, 1, 1)
    incremental_overlap_sessions: int = Field(default=5, ge=0)
    max_retries: int = Field(default=3, ge=0)
    backoff_initial_seconds: float = Field(default=1.0, ge=0)
    backoff_multiplier: float = Field(default=2.0, ge=1)
    request_timeout_seconds: float = Field(default=30, gt=0)
    exchange_calendar: str = "XNYS"


class ValidationConfig(_Strict):
    extreme_return_threshold: float = Field(default=0.40, gt=0)


class FeaturesConfig(_Strict):
    version: str = "1.0"


class BacktestDefaults(_Strict):
    initial_capital: float = Field(default=100_000, gt=0)
    benchmark: str = "SPY"
    commission_bps: float = Field(default=5, ge=0)
    slippage_bps: float = Field(default=5, ge=0)
    execution_timing: Literal["next_session_open"] = "next_session_open"


class PortfolioDefaults(_Strict):
    max_positions: int = Field(default=10, ge=1)
    max_position_weight: float = Field(default=0.15, gt=0, le=1)
    max_sector_weight: float = Field(default=0.35, gt=0, le=1)
    min_history_sessions: int = Field(default=252, ge=0)
    min_avg_dollar_volume: float = Field(default=5_000_000, ge=0)
    max_leverage: float = Field(default=1.0, gt=0)
    allow_shorting: bool = False
    fractional_shares: bool = True

    @model_validator(mode="after")
    def _feasible(self) -> PortfolioDefaults:
        # With N positions capped at w each, at most N*w of capital can be invested.
        # That is allowed (the rest stays in cash) but a cap below 1/N is worth
        # knowing about, so we only reject the impossible case of leverage < cap.
        if self.max_position_weight > self.max_leverage:
            raise ValueError("max_position_weight cannot exceed max_leverage")
        return self


class PathsConfig(_Strict):
    artifacts: Path = Path("artifacts")
    models: Path = Path("artifacts/models")
    reports: Path = Path("artifacts/reports")
    experiments: Path = Path("artifacts/experiments")


class AppConfig(_Strict):
    ingestion: IngestionConfig = IngestionConfig()
    validation: ValidationConfig = ValidationConfig()
    features: FeaturesConfig = FeaturesConfig()
    backtest: BacktestDefaults = BacktestDefaults()
    portfolio: PortfolioDefaults = PortfolioDefaults()
    paths: PathsConfig = PathsConfig()


def _normalize_ticker(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("ticker must be a string")
    ticker = value.strip().upper()
    if not _TICKER_RE.match(ticker):
        raise ValueError(f"invalid ticker symbol: {value!r}")
    return ticker


class EquitySpec(_Strict):
    ticker: str
    company_name: str
    sector: str

    _ticker = field_validator("ticker", mode="before")(_normalize_ticker)


class BenchmarkSpec(_Strict):
    ticker: str
    company_name: str
    purpose: str

    _ticker = field_validator("ticker", mode="before")(_normalize_ticker)


class UniverseConfig(_Strict):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    equities: tuple[EquitySpec, ...] = Field(min_length=1)
    benchmarks: tuple[BenchmarkSpec, ...] = ()

    @model_validator(mode="after")
    def _unique_tickers(self) -> UniverseConfig:
        tickers = [e.ticker for e in self.equities] + [b.ticker for b in self.benchmarks]
        dupes = sorted({t for t in tickers if tickers.count(t) > 1})
        if dupes:
            raise ValueError(f"duplicate tickers in universe: {', '.join(dupes)}")
        return self

    @property
    def tickers(self) -> list[str]:
        return [e.ticker for e in self.equities]

    @property
    def benchmark_tickers(self) -> list[str]:
        return [b.ticker for b in self.benchmarks]


def _read_yaml(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return data


def load_app_config(path: Path | None = None) -> AppConfig:
    """Load and validate ``config/settings.yaml``."""
    return AppConfig.model_validate(_read_yaml(path or CONFIG_DIR / "settings.yaml"))


def load_universe(path: Path | None = None) -> UniverseConfig:
    """Load and validate ``config/universe.yaml``."""
    return UniverseConfig.model_validate(_read_yaml(path or CONFIG_DIR / "universe.yaml"))
