"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from argparse import Namespace  # noqa: E402

import screen_parabolic as mod  # noqa: E402

WIKI = [{"symbol": "AAA"}, {"symbol": "BRK-B"}]


def test_sp500_universe_falls_back_to_wikipedia():
    client = MagicMock()
    client.get_sp500_constituents.return_value = None  # 402 on this plan
    with patch.object(mod, "wikipedia_sp500_constituents", return_value=WIKI):
        assert mod._resolve_universe(Namespace(universe="sp500"), client) == ["AAA", "BRK-B"]


def test_wikipedia_not_called_when_fmp_answers():
    client = MagicMock()
    client.get_sp500_constituents.return_value = [{"symbol": "FMP"}]
    with patch.object(mod, "wikipedia_sp500_constituents") as wiki:
        assert mod._resolve_universe(Namespace(universe="sp500"), client) == ["FMP"]
    wiki.assert_not_called()
