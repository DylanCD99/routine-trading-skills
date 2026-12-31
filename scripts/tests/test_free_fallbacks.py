"""Tests for the fork-only keyless fallbacks (local-patches/_free_fallbacks.py)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CANONICAL = REPO_ROOT / "local-patches" / "_free_fallbacks.py"
VENDOR = REPO_ROOT / "local-patches" / "vendor_free_fallbacks.py"


def _load():
    spec = importlib.util.spec_from_file_location("_free_fallbacks_under_test", CANONICAL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ff = _load()


@pytest.fixture(autouse=True)
def _no_retry_sleep(monkeypatch):
    monkeypatch.setattr(ff, "_RETRY_DELAYS", (0.0, 0.0))


# ---------------------------------------------------------------- vendoring


def test_vendored_copies_match_canonical():
    result = subprocess.run(
        [sys.executable, str(VENDOR), "--check"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


# ---------------------------------------------------------------- screener


def _quote(symbol, cap, exchange="NMS", price=50.0, div=0.0):
    return {
        "symbol": symbol,
        "longName": f"{symbol} Inc.",
        "exchange": exchange,
        "marketCap": cap,
        "regularMarketPrice": price,
        "regularMarketVolume": 1_000_000,
        "averageDailyVolume3Month": 900_000,
        "trailingAnnualDividendRate": div,
    }


class FakeScreen:
    """Serves canned pages per sector and records each query."""

    def __init__(self, by_sector):
        self.by_sector = by_sector
        self.calls = []

    def __call__(self, spec, offset, size):
        self.calls.append((spec, offset, size))
        sector = next(args[1] for op, args in spec if op == "eq" and args[0] == "sector")
        quotes = self.by_sector.get(sector, [])
        return {"quotes": quotes[offset : offset + size]}


def test_screener_maps_fmp_params_to_yahoo_query():
    fake = FakeScreen({"Technology": [_quote("AAA", 5e9)]})
    rows = ff.yahoo_company_screener(
        {
            "sector": "Technology",
            "marketCapMoreThan": 2_000_000_000,
            "priceMoreThan": 5,
            "volumeMoreThan": 500_000,
            "exchange": "NASDAQ,NYSE",
            "limit": 100,
        },
        screen=fake,
    )
    spec = fake.calls[0][0]
    assert ("eq", ["region", "us"]) in spec
    assert ("is-in", ["exchange", "NMS", "NGM", "NCM", "NYQ"]) in spec
    assert ("gt", ["intradaymarketcap", 2e9]) in spec
    assert ("gt", ["intradayprice", 5.0]) in spec
    assert ("gt", ["eodvolume", 500_000.0]) in spec
    assert ("eq", ["sector", "Technology"]) in spec
    assert rows[0]["symbol"] == "AAA"


def test_screener_rows_have_fmp_shape():
    fake = FakeScreen({"Utilities": [_quote("UTL", 3e10, exchange="NYQ", price=60, div=2.4)]})
    (row,) = ff.yahoo_company_screener({"sector": "Utilities"}, screen=fake)
    assert row["companyName"] == "UTL Inc."
    assert row["exchangeShortName"] == "NYSE"
    assert row["exchange"] == "NYSE"
    assert row["marketCap"] == 3e10
    assert row["price"] == 60
    assert row["lastAnnualDividend"] == 2.4
    assert row["sector"] == "Utilities"
    assert row["isEtf"] is False and row["isFund"] is False
    assert row["isActivelyTrading"] is True
    assert row["source"] == "yahoo"


def test_screener_without_sector_stamps_each_sector_and_sorts_by_cap():
    fake = FakeScreen(
        {
            "Energy": [_quote("OIL", 1e10)],
            "Technology": [_quote("BIG", 9e11), _quote("MID", 5e10)],
        }
    )
    rows = ff.yahoo_company_screener({"limit": 2}, screen=fake)
    assert [r["symbol"] for r in rows] == ["BIG", "MID"]
    assert rows[0]["sector"] == "Technology"
    assert len(fake.calls) == len(ff.YAHOO_SECTORS)  # one query per sector


def test_screener_paginates_until_short_page(monkeypatch):
    monkeypatch.setattr(ff, "_PAGE_SIZE", 2)
    quotes = [_quote(f"S{i}", 1e10 - i) for i in range(5)]
    fake = FakeScreen({"Technology": quotes})
    rows = ff.yahoo_company_screener({"sector": "Technology"}, screen=fake)
    assert [c[1] for c in fake.calls] == [0, 2, 4]
    assert len(rows) == 5


def test_screener_drops_otc_rows():
    fake = FakeScreen({"Technology": [_quote("OTC", 9e9, exchange="PNK"), _quote("OK", 1e9)]})
    rows = ff.yahoo_company_screener({"sector": "Technology"}, screen=fake)
    assert [r["symbol"] for r in rows] == ["OK"]


def test_screener_dividend_filter_applied_client_side():
    fake = FakeScreen({"Energy": [_quote("PAY", 2e10, div=1.5), _quote("NOPAY", 3e10)]})
    rows = ff.yahoo_company_screener({"sector": "Energy", "dividendMoreThan": 0}, screen=fake)
    assert [r["symbol"] for r in rows] == ["PAY"]


def test_screener_returns_empty_on_failure_rather_than_partial(capsys):
    calls = {"n": 0}

    def flaky(spec, offset, size):
        calls["n"] += 1
        if any(args == ["sector", "Energy"] for _, args in spec):
            raise RuntimeError("HTTP 429")
        return {"quotes": [_quote("X", 1e10)]}

    assert ff.yahoo_company_screener({}, screen=flaky) == []
    assert "failed after retries" in capsys.readouterr().err


def test_screener_rejects_non_us_and_unknown_inputs():
    fake = FakeScreen({})
    assert ff.yahoo_company_screener({"country": "GB"}, screen=fake) == []
    assert ff.yahoo_company_screener({"exchange": "LSE"}, screen=fake) == []
    assert ff.yahoo_company_screener({"sector": "Tech"}, screen=fake) == []
    assert fake.calls == []


def test_screener_warns_on_unsupported_params(capsys):
    fake = FakeScreen({"Energy": [_quote("OIL", 1e10)]})
    ff.yahoo_company_screener({"sector": "Energy", "betaMoreThan": 1, "apikey": "x"}, screen=fake)
    err = capsys.readouterr().err
    assert "betaMoreThan" in err and "apikey" not in err


# ---------------------------------------------------------------- calendar


class FakeFrame:
    """Just enough of a DataFrame: len() and iterrows()."""

    def __init__(self, rows):
        self.rows = rows

    def __len__(self):
        return len(self.rows)

    def iterrows(self):
        return iter(self.rows)


def _event(name, when, region="US", actual=None, expected=None, last=None, revised=None):
    return (
        name,
        {
            "Region": region,
            "Event Time": when,
            "For": "Dec",
            "Actual": actual,
            "Expected": expected,
            "Last": last,
            "Revised": revised,
        },
    )


def test_calendar_maps_to_fmp_shape_and_filters_range():
    utc = timezone.utc
    rows = [
        _event("CPI YY *", datetime(2027, 1, 5, 13, 30, tzinfo=utc), expected=2.7, last=2.6),
        _event("PMI", datetime(2027, 1, 9, 9, 0, tzinfo=utc), region="DE"),  # after range
    ]
    seen = []

    def fetch(start, end, limit, offset):
        seen.append((start, end, offset))
        return FakeFrame(rows if offset == 0 else [])

    events = ff.yahoo_economic_calendar("2027-01-01", "2027-01-07", fetch=fetch)
    assert seen[0][:2] == ("2027-01-01", "2027-01-08")  # end made inclusive
    assert events == [
        {
            "date": "2027-01-05 13:30:00",
            "country": "US",
            "event": "CPI YY (Dec)",
            "currency": "USD",
            "previous": 2.6,
            "estimate": 2.7,
            "actual": None,
            "change": None,
            "impact": None,
            "changePercentage": None,
            "unit": None,
            "source": "yahoo",
        }
    ]


def test_calendar_prefers_revised_previous_even_when_zero():
    when = datetime(2027, 1, 5, tzinfo=timezone.utc)
    rows = [_event("Claims", when, last=1.0, revised=0.0)]
    events = ff.yahoo_economic_calendar(
        "2027-01-05", "2027-01-05", fetch=lambda *a: FakeFrame(rows if a[3] == 0 else [])
    )
    assert events[0]["previous"] == 0.0


def test_calendar_paginates(monkeypatch):
    monkeypatch.setattr(ff, "_CALENDAR_PAGE", 2)
    day = lambda d: datetime(2027, 1, d, tzinfo=timezone.utc)  # noqa: E731
    pages = {0: [_event("A", day(2)), _event("B", day(3))], 2: [_event("C", day(4))]}
    events = ff.yahoo_economic_calendar(
        "2027-01-01", "2027-01-07", fetch=lambda s, e, lim, off: FakeFrame(pages.get(off, []))
    )
    assert [e["event"] for e in events] == ["A (Dec)", "B (Dec)", "C (Dec)"]


def test_calendar_returns_empty_on_failure():
    def boom(*_):
        raise RuntimeError("down")

    assert ff.yahoo_economic_calendar("2027-01-01", "2027-01-02", fetch=boom) == []


# ---------------------------------------------------------------- S&P 500


def _sp500_html(n):
    rows = "".join(
        f"<tr><td><a href='#'>T{i}.B</a></td><td>Co {i}</td><td>Health Care</td>"
        f"<td>Biotech</td><td>City</td><td>2000-01-01</td><td>{i}</td><td>1900</td></tr>"
        for i in range(n)
    )
    return (
        "<table id='other'><tr><th>Symbol</th></tr><tr><td>NOPE</td></tr></table>"
        "<table class='wikitable' id='constituents'><tbody><tr><th>Symbol</th>"
        "<th>Security</th><th>GICS Sector</th><th>GICS Sub-Industry</th>"
        "<th>Headquarters Location</th><th>Date added</th><th>CIK</th><th>Founded</th>"
        f"</tr>{rows}</tbody></table>"
    )


def test_sp500_parses_constituents_table():
    rows = ff.wikipedia_sp500_constituents(fetch_html=lambda url: _sp500_html(500))
    assert len(rows) == 500
    assert rows[0] == {
        "symbol": "T0-B",
        "name": "Co 0",
        "sector": "Health Care",
        "subSector": "Biotech",
        "headQuarter": "City",
        "dateFirstAdded": "2000-01-01",
        "cik": "0",
        "founded": "1900",
        "source": "wikipedia",
    }


def test_sp500_rejects_truncated_table(capsys):
    assert ff.wikipedia_sp500_constituents(fetch_html=lambda url: _sp500_html(10)) == []
    assert "only 10 rows" in capsys.readouterr().err


def test_sp500_returns_empty_when_table_missing():
    assert ff.wikipedia_sp500_constituents(fetch_html=lambda url: "<html></html>") == []
