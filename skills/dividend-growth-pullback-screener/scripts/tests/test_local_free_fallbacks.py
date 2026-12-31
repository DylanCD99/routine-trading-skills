"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import screen_dividend_growth_rsi as mod  # noqa: E402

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


def test_screen_stocks_falls_back_to_yahoo_when_fmp_screener_is_restricted():
    client = mod.FMPClient(api_key="k")
    with (
        patch.object(client, "_get", return_value=None),
        patch.object(mod, "yahoo_company_screener", return_value=YAHOO) as yahoo,
    ):
        assert client.screen_stocks(min_market_cap=2_000_000_000) == YAHOO
    assert yahoo.call_args[0][0] == {"marketCapMoreThan": 2_000_000_000}


def test_yahoo_not_called_when_fmp_answers():
    client = mod.FMPClient(api_key="k")
    with (
        patch.object(client, "_get", return_value=[{"symbol": "FMP"}]),
        patch.object(mod, "yahoo_company_screener") as yahoo,
    ):
        client.screen_stocks()
    yahoo.assert_not_called()
