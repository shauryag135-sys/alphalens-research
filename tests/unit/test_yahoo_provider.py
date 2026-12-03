"""The Yahoo adapter, tested against frames shaped like real yfinance output (no network)."""

from datetime import date

import numpy as np
import pandas as pd
import pytest

from alphalens.data.providers.base import PRICE_COLUMNS, EmptyResponseError, ProviderError
from alphalens.data.providers.yahoo import YahooFinanceProvider, yahoo_history_to_canonical


def _yf_frame():
    # Shaped like real yfinance output around NVDA's 10:1 split (2024-06-10): prices
    # and volume are already split-adjusted; the split shows up only in "Stock Splits".
    idx = pd.DatetimeIndex(["2024-06-06", "2024-06-07", "2024-06-10"], name="Date").tz_localize(
        "America/New_York"
    )
    return pd.DataFrame(
        {
            "Open": [120.0, 121.0, 120.5],
            "High": [121.0, 122.0, 122.0],
            "Low": [119.0, 120.0, 119.0],
            "Close": [120.9, 120.89, 121.8],
            "Adj Close": [120.88, 120.87, 121.78],
            "Volume": [4_000_000, 4_100_000, 4_000_000],
            "Dividends": [0.0, 0.0, 0.0],
            "Stock Splits": [0.0, 0.0, 10.0],
        },
        index=idx,
    )


def test_maps_yfinance_frame_to_canonical_schema():
    out = yahoo_history_to_canonical(_yf_frame(), "NVDA", "yfinance")
    assert list(out.columns) == list(PRICE_COLUMNS)
    assert out["trade_date"].dt.tz is None
    assert out["trade_date"].tolist() == list(
        pd.to_datetime(["2024-06-06", "2024-06-07", "2024-06-10"])
    )
    # Yahoo's (split-adjusted) close is kept; dividend-adjusted close is separate.
    assert out.loc[0, "close"] == 120.9
    assert out.loc[0, "adjusted_close"] == 120.88
    # yfinance reports 0 for "no split"; canonical schema uses NaN.
    assert np.isnan(out.loc[0, "split_ratio"])
    assert out.loc[2, "split_ratio"] == 10.0


def test_utc_midnight_index_maps_to_correct_session():
    raw = _yf_frame()
    raw.index = raw.index.tz_convert("UTC")  # 04:00 UTC still means the same NY session
    out = yahoo_history_to_canonical(raw, "NVDA", "yfinance")
    assert out["trade_date"].iloc[0] == pd.Timestamp("2024-06-06")


def test_missing_columns_raise_provider_error():
    with pytest.raises(ProviderError, match="Adj Close"):
        yahoo_history_to_canonical(_yf_frame().drop(columns=["Adj Close"]), "X", "yfinance")


class _StubTicker:
    def __init__(self, result=None, exc=None):
        self.result, self.exc, self.kwargs = result, exc, None

    def history(self, **kwargs):
        self.kwargs = kwargs
        if self.exc:
            raise self.exc
        return self.result


def _provider(stub):
    p = YahooFinanceProvider(timeout=7)
    p._ticker = lambda ticker: stub
    return p


def test_fetch_sets_adjustment_parameters_explicitly_and_inclusive_end():
    stub = _StubTicker(result=_yf_frame())
    _provider(stub).fetch_prices("NVDA", date(2024, 6, 6), date(2024, 6, 10))
    assert stub.kwargs["auto_adjust"] is False
    assert stub.kwargs["back_adjust"] is False
    assert stub.kwargs["actions"] is True
    assert stub.kwargs["repair"] is False
    assert stub.kwargs["end"] == "2024-06-11"  # yfinance's end is exclusive
    assert stub.kwargs["timeout"] == 7


def test_empty_response_raises_empty_response_error():
    with pytest.raises(EmptyResponseError):
        _provider(_StubTicker(result=pd.DataFrame())).fetch_prices(
            "X", date(2024, 1, 1), date(2024, 1, 5)
        )


def test_library_exceptions_are_wrapped_as_provider_errors():
    with pytest.raises(ProviderError, match="ConnectionError"):
        _provider(_StubTicker(exc=ConnectionError("proxy refused"))).fetch_prices(
            "X", date(2024, 1, 1), date(2024, 1, 5)
        )
