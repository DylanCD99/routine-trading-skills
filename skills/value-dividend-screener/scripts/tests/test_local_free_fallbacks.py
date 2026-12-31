"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import screen_dividend_stocks as mod  # noqa: E402

YAHOO = [
    {
        "symbol": "AAA",
        "marketCap": 9e9,
        "price": 50,
        "lastAnnualDividend": 3,
        "sector": "Energy",
        "companyName": "AAA Inc.",
        "exchangeShortName": "NYSE",
    }
]


def test_universe_falls_back_to_yahoo_when_fmp_screener_is_restricted():
    client = mod.FMPClient(api_key="k")

    def fake_get(endpoint, params=None):
        if endpoint == "stock-screener":
            return None  # 402 on this plan
        return [{"priceToEarningsRatio": 10, "priceToBookRatio": 1.5}]  # ratios/AAA

    with (
        patch.object(client, "_get", side_effect=fake_get),
        patch.object(mod, "yahoo_company_screener", return_value=YAHOO) as yahoo,
    ):
        survivors = client.screen_stocks(dividend_yield_min=3.0, pe_max=20, pb_max=3)
    assert [s["symbol"] for s in survivors] == ["AAA"]  # 3/50 = 6% yield
    assert yahoo.call_args[0][0]["exchange"] == "NASDAQ,NYSE"


def test_yahoo_not_called_when_fmp_answers():
    client = mod.FMPClient(api_key="k")
    with (
        patch.object(client, "_get", return_value=[]),
        patch.object(mod, "yahoo_company_screener", return_value=[]) as yahoo,
    ):
        client.screen_stocks(dividend_yield_min=3.0, pe_max=20, pb_max=3)
    # an empty FMP answer is still "nothing", so the fallback is consulted
    yahoo.assert_called_once()
    with (
        patch.object(client, "_get", return_value=[{"symbol": "F", "price": 0}]),
        patch.object(mod, "yahoo_company_screener") as yahoo,
    ):
        client.screen_stocks(dividend_yield_min=3.0, pe_max=20, pb_max=3)
    yahoo.assert_not_called()
