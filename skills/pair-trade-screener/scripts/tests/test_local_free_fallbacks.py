"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import find_pairs as mod  # noqa: E402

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


def test_sector_stocks_fall_back_to_yahoo_when_fmp_screener_is_restricted():
    with (
        patch.object(mod.requests, "get", return_value=_resp(402)),
        patch.object(mod, "yahoo_company_screener", return_value=YAHOO) as yahoo,
    ):
        stocks = mod.fetch_sector_stocks("Energy", "k")
    assert stocks[0]["symbol"] == "AAA" and stocks[0]["exchange"] == "NYSE"
    assert yahoo.call_args[0][0]["sector"] == "Energy"


def test_yahoo_not_called_when_fmp_answers():
    ok = _resp(200)
    ok.json.return_value = [{"symbol": "FMP", "sector": "Energy"}]
    with (
        patch.object(mod.requests, "get", return_value=ok),
        patch.object(mod, "yahoo_company_screener") as yahoo,
    ):
        mod.fetch_sector_stocks("Energy", "k")
    yahoo.assert_not_called()
