"""Enforce the canonical price schema on any provider's output."""

from __future__ import annotations

import pandas as pd

from alphalens.data.providers.base import PRICE_COLUMNS, ProviderError

_FLOAT_COLUMNS = ("open", "high", "low", "close", "adjusted_close", "dividend", "split_ratio")


def normalize_prices(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy with canonical columns, dtypes and ordering.

    * tickers are stripped and upper-cased;
    * ``trade_date`` becomes a tz-naive midnight ``datetime64``;
    * prices are ``float64``; volume is nullable ``Int64`` (fractional volumes are
      rounded, which some providers emit for adjusted data);
    * missing dividends become 0 (no dividend), missing split ratios stay NaN;
    * rows are sorted by ticker and date.

    Missing prices are never filled: they stay NaN so validation can reject them.
    """
    missing = set(PRICE_COLUMNS) - set(df.columns)
    if missing:
        raise ProviderError(f"provider frame missing columns: {sorted(missing)}")
    out = df.loc[:, list(PRICE_COLUMNS)].copy()
    out["ticker"] = out["ticker"].astype(str).str.strip().str.upper()
    dates = pd.to_datetime(out["trade_date"])
    if getattr(dates.dt, "tz", None) is not None:
        dates = dates.dt.tz_convert("America/New_York").dt.tz_localize(None)
    out["trade_date"] = dates.dt.normalize().astype("datetime64[ns]")
    for col in _FLOAT_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce").astype("float64")
    out["dividend"] = out["dividend"].fillna(0.0)
    out["volume"] = pd.to_numeric(out["volume"], errors="coerce").round().astype("Int64")
    out["source"] = out["source"].astype(str)
    return out.sort_values(["ticker", "trade_date"], kind="stable").reset_index(drop=True)
