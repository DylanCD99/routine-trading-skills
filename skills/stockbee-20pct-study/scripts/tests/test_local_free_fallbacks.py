"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run_20pct_study as mod  # noqa: E402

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


def test_stock_list_falls_back_to_yahoo_when_fmp_screener_is_restricted():
    client = mod.FMPClient(api_key="k")
    with (
        patch.object(client, "_get", return_value=None),
        patch.object(mod, "yahoo_company_screener", return_value=YAHOO) as yahoo,
    ):
        assert client.get_stock_list() == ["AAA"]
    assert yahoo.call_args[0][0]["exchange"] == "NASDAQ,NYSE,AMEX"


def test_yahoo_not_called_when_fmp_answers():
    client = mod.FMPClient(api_key="k")
    with (
        patch.object(client, "_get", return_value=[{"symbol": "FMP", "price": 10}]),
        patch.object(mod, "yahoo_company_screener") as yahoo,
    ):
        assert client.get_stock_list() == ["FMP"]
    yahoo.assert_not_called()
