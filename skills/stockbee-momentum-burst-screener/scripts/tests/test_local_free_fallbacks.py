"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import screen_momentum_burst as mod  # noqa: E402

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
    with (
        patch.object(client, "_request", return_value=None),
        patch.object(mod, "yahoo_company_screener", return_value=YAHOO) as yahoo,
    ):
        universe = client.get_universe(1e9, 5, 100_000, 50)
    assert [r["symbol"] for r in universe] == ["AAA"]
    params = yahoo.call_args[0][0]
    assert params["marketCapMoreThan"] == 1_000_000_000
    assert params["exchange"] == "NASDAQ,NYSE,AMEX"


def test_yahoo_not_called_when_fmp_answers():
    client = mod.FMPClient(api_key="k")
    fmp = [{"symbol": "FMP", "marketCap": 1e10}]
    with (
        patch.object(client, "_request", return_value=fmp),
        patch.object(mod, "yahoo_company_screener") as yahoo,
    ):
        universe = client.get_universe(1e9, 5, 100_000, 50)
    assert [r["symbol"] for r in universe] == ["FMP"]
    yahoo.assert_not_called()
