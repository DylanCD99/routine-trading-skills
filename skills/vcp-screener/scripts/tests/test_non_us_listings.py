"""Non-US listings skip FMP: the free plan serves none of them, so each FMP
attempt is a wasted call (402, then 403) against the 250-a-day allowance."""

import fmp_client
import pytest
from fmp_client import FMPClient

ROWS = [
    {"date": "2026-12-31", "open": 1, "high": 1, "low": 1, "close": 1, "adjClose": 1, "volume": 1}
]
QUOTE = [{"symbol": "X", "price": 1.0}]


@pytest.fixture
def client(monkeypatch):
    c = FMPClient(api_key="test_key")
    calls = []

    def fake_fmp(endpoint_key, symbols_str, extra_params=None):
        calls.append((endpoint_key, symbols_str))
        return None

    monkeypatch.setattr(c, "_request_with_fallback", fake_fmp)
    monkeypatch.setattr(fmp_client, "_yf_fetch_history", lambda s, d: ROWS)
    monkeypatch.setattr(fmp_client, "_yf_quote", lambda s: QUOTE)
    c.fmp_calls = calls
    return c


@pytest.mark.parametrize("symbol", ["SAP.DE", "ASML.AS", "NOKIA.HE", "VOD.L", "NESN.SW"])
def test_non_us_listing_goes_straight_to_yfinance(client, symbol):
    assert client.get_historical_prices(symbol, days=260)["historical"] == ROWS
    assert client.get_quote(symbol) == QUOTE
    assert client.fmp_calls == []


@pytest.mark.parametrize("symbol", ["AAPL", "BRK.B", "BF.B"])
def test_us_symbols_still_try_fmp_first(client, symbol):
    client.get_historical_prices(symbol, days=260)
    client.get_quote(symbol)
    assert [k for k, _ in client.fmp_calls] == ["historical", "quote"]


def test_is_non_us_listing():
    assert fmp_client._is_non_us_listing("VOD.L")
    assert fmp_client._is_non_us_listing("sap.de")
    assert not fmp_client._is_non_us_listing("BRK.B")
    assert not fmp_client._is_non_us_listing("AAPL")
    assert not fmp_client._is_non_us_listing("^STOXX")
