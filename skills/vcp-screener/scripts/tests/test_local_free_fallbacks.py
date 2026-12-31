"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import screen_vcp as mod  # noqa: E402

WIKI = [
    {"symbol": "AAA", "name": "AAA Corp", "sector": "Industrials"},
    {"symbol": "BRK-B", "name": "Berkshire", "sector": "Financials"},
]


class _UniverseBuilt(Exception):
    """Raised by the fake client to stop main() once the universe exists."""


def _client(constituents):
    client = MagicMock()
    client.get_sp500_constituents.return_value = constituents

    def stop(symbols):
        raise _UniverseBuilt(list(symbols))

    client.get_batch_quotes.side_effect = stop
    return client


def _run_main(monkeypatch, client):
    monkeypatch.setattr(sys, "argv", ["screen_vcp.py", "--api-key", "k"])
    with patch.object(mod, "FMPClient", return_value=client), pytest.raises(_UniverseBuilt) as exc:
        mod.main()
    return exc.value.args[0]


def test_sp500_universe_falls_back_to_wikipedia(monkeypatch):
    with patch.object(mod, "wikipedia_sp500_constituents", return_value=WIKI):
        symbols = _run_main(monkeypatch, _client(None))  # FMP 402 -> None
    assert symbols == ["AAA", "BRK-B"]


def test_wikipedia_not_called_when_fmp_answers(monkeypatch):
    with patch.object(mod, "wikipedia_sp500_constituents") as wiki:
        symbols = _run_main(monkeypatch, _client([{"symbol": "FMP", "sector": "Tech"}]))
    assert symbols == ["FMP"]
    wiki.assert_not_called()


def test_exits_when_both_sources_fail(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["screen_vcp.py", "--api-key", "k"])
    with (
        patch.object(mod, "FMPClient", return_value=_client(None)),
        patch.object(mod, "wikipedia_sp500_constituents", return_value=[]),
        pytest.raises(SystemExit) as exc,
    ):
        mod.main()
    assert exc.value.code == 1
