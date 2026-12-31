"""LOCAL PATCH (fork-only): FMP plan-restricted endpoint falls back keylessly.

See LOCAL-PATCHES.md. FMP stays primary; the fallback runs only when FMP
returns nothing.
"""

import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json  # noqa: E402

import get_economic_calendar as mod  # noqa: E402
import pytest  # noqa: E402

ARGV = ["get_economic_calendar.py", "--api-key", "k", "--from", "2027-01-04", "--to", "2027-01-08"]
YAHOO = [{"date": "2027-01-05 13:30:00", "country": "US", "event": "CPI", "impact": None}]


def test_main_falls_back_to_yahoo_on_restricted_endpoint(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ARGV)
    with (
        patch.object(
            mod, "fetch_economic_calendar", side_effect=ValueError("402 Payment Required")
        ),
        patch.object(mod, "yahoo_economic_calendar", return_value=YAHOO) as yahoo,
        pytest.raises(SystemExit) as exc,
    ):
        mod.main()
    assert exc.value.code == 0
    yahoo.assert_called_once_with("2027-01-04", "2027-01-08")
    out = capsys.readouterr()
    assert json.loads(out.out) == YAHOO
    assert "Yahoo" in out.err


def test_main_reports_fmp_error_when_yahoo_also_empty(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ARGV)
    with (
        patch.object(
            mod, "fetch_economic_calendar", side_effect=ValueError("402 Payment Required")
        ),
        patch.object(mod, "yahoo_economic_calendar", return_value=[]),
        pytest.raises(SystemExit) as exc,
    ):
        mod.main()
    assert exc.value.code == 1
    assert "Error: 402 Payment Required" in capsys.readouterr().err


def test_yahoo_not_called_when_fmp_answers(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ARGV)
    with (
        patch.object(mod, "fetch_economic_calendar", return_value=[]),
        patch.object(mod, "yahoo_economic_calendar") as yahoo,
        pytest.raises(SystemExit),
    ):
        mod.main()
    yahoo.assert_not_called()
