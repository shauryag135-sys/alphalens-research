"""Provider interface and the canonical price schema every provider must return."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date

import pandas as pd

#: Columns (in order) of the canonical daily price frame.
PRICE_COLUMNS: tuple[str, ...] = (
    "ticker",
    "trade_date",
    "open",
    "high",
    "low",
    "close",
    "adjusted_close",
    "volume",
    "dividend",
    "split_ratio",
    "source",
)

#: Columns of the canonical corporate-action frame.
ACTION_COLUMNS: tuple[str, ...] = ("ticker", "action_date", "dividend", "split_ratio")


class ProviderError(Exception):
    """A provider request failed. Treated as transient and retried."""


class EmptyResponseError(ProviderError):
    """The provider returned no rows for a request that should have data."""


class MarketDataProvider(ABC):
    """Source of daily equity data.

    ``fetch_prices`` returns one row per session in the canonical schema
    (``PRICE_COLUMNS``) with:

    * ``trade_date``: tz-naive midnight ``Timestamp`` of the exchange session;
    * ``open/high/low/close`` and ``volume``: as the provider reports them. For Yahoo
      these are **split-adjusted but not dividend-adjusted**, relative to the latest
      split (they are not the prices that printed on the day);
    * ``adjusted_close``: split- and dividend-adjusted close;
    * ``dividend``: cash dividend with ex-date on that session (0 if none);
    * ``split_ratio``: split factor effective that session (NaN if none).

    ``start`` and ``end`` are both inclusive.
    """

    name: str

    @abstractmethod
    def fetch_prices(self, ticker: str, start: date, end: date) -> pd.DataFrame: ...

    @abstractmethod
    def fetch_corporate_actions(self, ticker: str) -> pd.DataFrame: ...
