"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import analyze_downtrends as mod  # noqa: E402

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


def _resp(status):
    r = MagicMock()
    r.status_code = status
    return r


def test_stock_list_falls_back_to_yahoo_when_fmp_screener_is_restricted():
    with (
        patch.object(mod.requests, "get", return_value=_resp(402)),
        patch.object(mod, "yahoo_company_screener", return_value=YAHOO) as yahoo,
    ):
        assert mod.fetch_stock_list("k", sector="Energy") == YAHOO
    params = yahoo.call_args[0][0]
    assert params["sector"] == "Energy" and params["limit"] == 500


def test_yahoo_not_called_when_fmp_answers():
    ok = _resp(200)
    ok.json.return_value = [{"symbol": "FMP"}]
    with (
        patch.object(mod.requests, "get", return_value=ok),
        patch.object(mod, "yahoo_company_screener") as yahoo,
    ):
        mod.fetch_stock_list("k")
    yahoo.assert_not_called()
