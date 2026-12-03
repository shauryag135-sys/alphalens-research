"""Yahoo Finance provider via ``yfinance``.

Data-rights note: Yahoo Finance data is intended for personal use. Do not redistribute
downloaded data or serve it from a public deployment.

Adjustment parameters are set explicitly rather than relying on library defaults:
``auto_adjust=False`` returns OHLC without dividend adjustment plus a separate
``Adj Close``. Yahoo's OHLC and volume are nevertheless *split*-adjusted (AAPL's
2020-08-28 close is reported as ~$124.81, not the ~$499 that traded), and Yahoo
encodes spin-offs as fractional "splits" (e.g. PFE 2020-11-17, ratio 1.054);
``back_adjust=False``; ``actions=True`` returns dividends and splits; ``repair=False``
so no values are silently altered by the library.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from alphalens.data.providers.base import (
    ACTION_COLUMNS,
    PRICE_COLUMNS,
    EmptyResponseError,
    MarketDataProvider,
    ProviderError,
)

_RENAME = {
    "Open": "open",
    "High": "high",
    "Low": "low",
    "Close": "close",
    "Adj Close": "adjusted_close",
    "Volume": "volume",
    "Dividends": "dividend",
    "Stock Splits": "split_ratio",
}


def _session_dates(index: pd.Index) -> pd.DatetimeIndex:
    """Convert a (usually tz-aware, exchange-local) index to tz-naive session dates."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is not None:
        idx = idx.tz_convert("America/New_York").tz_localize(None)
    return idx.normalize()


def yahoo_history_to_canonical(raw: pd.DataFrame, ticker: str, source: str) -> pd.DataFrame:
    """Map a ``yfinance`` ``history(auto_adjust=False, actions=True)`` frame to the
    canonical schema. Pure function, unit tested without network access."""
    missing = {"Open", "High", "Low", "Close", "Adj Close", "Volume"} - set(raw.columns)
    if missing:
        raise ProviderError(f"{ticker}: provider response missing columns {sorted(missing)}")
    df = raw.rename(columns=_RENAME)
    out = pd.DataFrame(
        {
            "ticker": ticker,
            "trade_date": _session_dates(raw.index),
            "open": df["open"].to_numpy(dtype="float64"),
            "high": df["high"].to_numpy(dtype="float64"),
            "low": df["low"].to_numpy(dtype="float64"),
            "close": df["close"].to_numpy(dtype="float64"),
            "adjusted_close": df["adjusted_close"].to_numpy(dtype="float64"),
            "volume": df["volume"].to_numpy(dtype="float64"),
            "dividend": (
                df["dividend"].fillna(0.0).to_numpy(dtype="float64") if "dividend" in df else 0.0
            ),
            # yfinance reports 0 on days without a split.
            "split_ratio": (
                df["split_ratio"].where(df["split_ratio"] > 0).to_numpy(dtype="float64")
                if "split_ratio" in df
                else float("nan")
            ),
            "source": source,
        }
    )
    return out.loc[:, list(PRICE_COLUMNS)].reset_index(drop=True)


class YahooFinanceProvider(MarketDataProvider):
    name = "yfinance"

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout

    def _ticker(self, ticker: str):
        import yfinance as yf

        return yf.Ticker(ticker)

    def fetch_prices(self, ticker: str, start: date, end: date) -> pd.DataFrame:
        try:
            raw = self._ticker(ticker).history(
                start=start.isoformat(),
                end=(end + timedelta(days=1)).isoformat(),  # yfinance `end` is exclusive
                interval="1d",
                auto_adjust=False,
                back_adjust=False,
                actions=True,
                repair=False,
                timeout=self.timeout,
                raise_errors=True,
            )
        except Exception as exc:  # yfinance raises many unrelated exception types
            raise ProviderError(f"{ticker}: {type(exc).__name__}: {exc}") from exc
        if raw is None or raw.empty:
            raise EmptyResponseError(f"{ticker}: no rows returned for {start}..{end}")
        return yahoo_history_to_canonical(raw, ticker, self.name)

    def fetch_corporate_actions(self, ticker: str) -> pd.DataFrame:
        try:
            actions = self._ticker(ticker).actions
        except Exception as exc:
            raise ProviderError(f"{ticker}: {type(exc).__name__}: {exc}") from exc
        if actions is None or actions.empty:
            return pd.DataFrame(columns=list(ACTION_COLUMNS))
        out = pd.DataFrame(
            {
                "ticker": ticker,
                "action_date": _session_dates(actions.index),
                "dividend": actions.get("Dividends", pd.Series(0.0, index=actions.index))
                .fillna(0.0)
                .to_numpy(dtype="float64"),
                "split_ratio": actions.get(
                    "Stock Splits", pd.Series(0.0, index=actions.index)
                ).to_numpy(dtype="float64"),
            }
        )
        out["split_ratio"] = out["split_ratio"].where(out["split_ratio"] > 0)
        return out.reset_index(drop=True)
