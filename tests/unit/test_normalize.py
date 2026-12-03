import numpy as np
import pandas as pd
import pytest

from alphalens.data.normalize import normalize_prices
from alphalens.data.providers.base import ProviderError


def test_normalizes_types_tickers_dates_and_order(price_factory):
    raw = price_factory("aapl").iloc[[2, 0, 1]].copy()
    raw["ticker"] = " aapl "
    raw["trade_date"] = raw["trade_date"].dt.tz_localize("America/New_York")
    raw.loc[raw.index[0], "dividend"] = np.nan
    raw["volume"] = raw["volume"] + 0.4
    out = normalize_prices(raw)
    assert (out["ticker"] == "AAPL").all()
    assert out["trade_date"].dt.tz is None
    assert out["trade_date"].is_monotonic_increasing
    assert str(out["volume"].dtype) == "Int64"
    assert (out["dividend"] == 0).all()


def test_missing_prices_are_not_filled(price_factory):
    raw = price_factory("X")
    raw.loc[3, "close"] = np.nan
    out = normalize_prices(raw)
    assert np.isnan(out.loc[3, "close"])


def test_missing_columns_raise(price_factory):
    with pytest.raises(ProviderError, match="adjusted_close"):
        normalize_prices(price_factory("X").drop(columns=["adjusted_close"]))


def test_does_not_mutate_input(price_factory):
    raw = price_factory("x")
    before = raw.copy()
    normalize_prices(raw)
    pd.testing.assert_frame_equal(raw, before)
