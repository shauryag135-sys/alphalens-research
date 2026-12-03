"""Market data providers. Application code depends only on ``MarketDataProvider``."""

from alphalens.data.providers.base import (
    EmptyResponseError,
    MarketDataProvider,
    ProviderError,
)

__all__ = ["EmptyResponseError", "MarketDataProvider", "ProviderError", "get_provider"]


def get_provider(name: str, **kwargs) -> MarketDataProvider:
    """Construct a provider by its configured name."""
    if name == "yfinance":
        from alphalens.data.providers.yahoo import YahooFinanceProvider

        return YahooFinanceProvider(**kwargs)
    raise ValueError(f"unknown data provider: {name!r}")
