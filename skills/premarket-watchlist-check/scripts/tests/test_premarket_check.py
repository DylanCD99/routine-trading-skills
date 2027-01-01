"""Tests for premarket_check.py (offline, fixture-driven)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import premarket_check as pc
import pytest
import yaml

ET = ZoneInfo("America/New_York")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def bars(day: str, start: str, end: str, prices, volume=1000) -> list[dict]:
    """Build 5-minute bars from start (inclusive) to end (exclusive), ET.

    ``prices`` is a float (flat) or a list of closes, one per bar.
    """
    d = datetime.fromisoformat(f"{day}T{start}").replace(tzinfo=ET)
    stop = datetime.fromisoformat(f"{day}T{end}").replace(tzinfo=ET)
    out = []
    i = 0
    while d < stop:
        c = prices if isinstance(prices, (int, float)) else prices[min(i, len(prices) - 1)]
        prev = (
            c if i == 0 or isinstance(prices, (int, float)) else prices[min(i - 1, len(prices) - 1)]
        )
        out.append(
            {
                "t": d.isoformat(),
                "o": prev,
                "h": max(prev, c),
                "l": min(prev, c),
                "c": c,
                "v": volume,
            }
        )
        d += timedelta(minutes=5)
        i += 1
    return out


def prior_session(day="2026-12-31", close=100.0, post=None, volume=1000):
    """A full prior regular session (09:30-16:00) closing at ``close``."""
    rows = bars(day, "09:30", "16:00", close, volume=volume)
    if post is not None:
        rows += bars(day, "16:00", "20:00", post, volume=0)
    return rows


def as_of(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=ET)


def write_thesis(state_dir: Path, thesis_id, ticker, status, entry=None, stop=None, target=None):
    data = {
        "thesis_id": thesis_id,
        "ticker": ticker,
        "status": status,
        "thesis_type": "pivot_breakout",
        "thesis_statement": f"{ticker} test thesis",
        "entry": {"target_price": entry} if entry is not None else {},
        "exit": {},
    }
    if stop is not None:
        data["exit"]["stop_loss"] = stop
    if target is not None:
        data["exit"]["take_profit"] = target
    (state_dir / f"{thesis_id}.yaml").write_text(yaml.safe_dump(data))


# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------


def test_load_watchlist_picks_idea_and_entry_ready(tmp_path):
    write_thesis(tmp_path, "th_a", "AAA", "IDEA", entry=50, stop=47, target=60)
    write_thesis(tmp_path, "th_b", "BBB", "ENTRY_READY", entry=20)
    write_thesis(tmp_path, "th_c", "CCC", "ACTIVE", entry=10)
    write_thesis(tmp_path, "th_d", "DDD", "CLOSED")
    (tmp_path / "_index.json").write_text("{}")

    wl = pc.load_watchlist(tmp_path)

    assert [w["ticker"] for w in wl] == ["AAA", "BBB"]
    a = wl[0]
    assert a["thesis_id"] == "th_a"
    assert a["status"] == "IDEA"
    assert a["entry"] == 50 and a["stop"] == 47 and a["target"] == 60
    assert wl[1]["stop"] is None


def test_load_watchlist_adds_extra_tickers_without_duplicates(tmp_path):
    write_thesis(tmp_path, "th_a", "AAA", "IDEA", entry=50)
    wl = pc.load_watchlist(tmp_path, extra_tickers=["aaa", "ZZZ"])
    assert [w["ticker"] for w in wl] == ["AAA", "ZZZ"]
    assert wl[1]["thesis_id"] is None and wl[1]["entry"] is None


def test_load_watchlist_missing_dir_is_empty(tmp_path):
    assert pc.load_watchlist(tmp_path / "nope") == []


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ts,expected",
    [
        ("2027-01-02T09:00:00", "weekend"),
        ("2027-01-04T03:30:00", "before_premarket"),
        ("2027-01-04T08:00:00", "premarket"),
        ("2027-01-04T10:00:00", "regular"),
        ("2027-01-04T17:00:00", "after_hours"),
        ("2027-01-04T21:00:00", "closed"),
    ],
)
def test_session_state_by_clock(ts, expected):
    assert pc.session_state(as_of(ts)) == expected


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def test_premarket_gap_after_hours_and_prev_session_skips_holiday():
    # Dec 31 (Thu) session, Jan 1 holiday (no bars), Jan 4 (Mon) pre-market.
    rows = prior_session("2026-12-31", close=100.0, post=101.0)
    rows += bars("2027-01-04", "04:00", "09:00", [102.0 + 0.1 * i for i in range(60)])

    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))

    assert m["prev_session_date"] == "2026-12-31"
    assert m["prev_close"] == pytest.approx(100.0)
    assert m["after_hours"]["last"] == pytest.approx(101.0)
    assert m["after_hours"]["change_pct"] == pytest.approx(1.0)
    pm = m["premarket"]
    assert pm["last"] == pytest.approx(107.9)
    assert pm["change_pct"] == pytest.approx(7.9)
    assert pm["high"] == pytest.approx(107.9)
    assert pm["low"] == pytest.approx(102.0)
    assert pm["trend_30m"] == "up"
    assert pm["vs_vwap"] == "above"
    assert m["opening"] is None
    assert m["last_price"] == pytest.approx(107.9)


def test_premarket_fading_gap_trend_down():
    rows = prior_session(close=100.0)
    # gaps to 104 early, fades to ~102.5 by 09:00
    path = [104.0] * 30 + [104.0 - 0.05 * i for i in range(1, 31)]
    rows += bars("2027-01-04", "04:00", "09:00", path)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))
    assert m["premarket"]["change_pct"] == pytest.approx(2.5)
    assert m["premarket"]["trend_30m"] == "down"
    assert m["premarket"]["vs_vwap"] == "below"


def test_premarket_flat_trend():
    rows = prior_session(close=100.0)
    rows += bars("2027-01-04", "07:00", "09:00", 100.5)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))
    assert m["premarket"]["trend_30m"] == "flat"


def test_no_premarket_bars():
    rows = prior_session(close=100.0)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))
    assert m["premarket"] is None
    assert "no_premarket_data" in m["notes"]
    assert m["last_price"] == pytest.approx(100.0)


def test_zero_premarket_volume_reported_as_none():
    rows = prior_session(close=100.0)
    rows += bars("2027-01-04", "08:00", "09:00", 101.0, volume=0)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))
    assert m["premarket"]["volume"] is None
    assert m["premarket"]["volume_pct_of_avg_day"] is None


def test_premarket_volume_vs_average_day():
    rows = prior_session("2026-12-30", close=99.0, volume=1000)  # 78 bars -> 78,000
    rows += prior_session("2026-12-31", close=100.0, volume=1000)
    rows += bars("2027-01-04", "08:00", "09:00", 101.0, volume=650)  # 12 bars -> 7,800
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))
    assert m["premarket"]["volume"] == 7800
    assert m["premarket"]["volume_pct_of_avg_day"] == pytest.approx(10.0)


def test_bars_after_as_of_are_ignored():
    rows = prior_session(close=100.0)
    rows += bars("2027-01-04", "08:00", "09:30", [101.0] * 12 + [110.0] * 6)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))
    assert m["premarket"]["high"] == pytest.approx(101.0)


def test_opening_momentum_breaks_or15_high_and_holds_gap():
    rows = prior_session("2026-12-30", close=99.0)
    rows += prior_session("2026-12-31", close=100.0)
    rows += bars("2027-01-04", "08:00", "09:30", 102.0)
    # first 15 min range 102.5-103, then breaks out to 104
    rows += bars("2027-01-04", "09:30", "09:50", [102.5, 103.0, 102.8, 104.0], volume=3000)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:50:00"))

    op = m["opening"]
    assert op["open"] == pytest.approx(102.5)
    assert op["or15_high"] == pytest.approx(103.0)
    assert op["or15_low"] == pytest.approx(102.5)
    assert op["last"] == pytest.approx(104.0)
    assert op["change_since_open_pct"] == pytest.approx(1.46, abs=0.01)
    assert op["range_status"] == "above_or15_high"
    assert op["gap_status"] == "holding_gap"
    assert op["trend"] == "up"
    # first 15 min volume 9000 vs prior sessions' first 15 min 3000 each
    assert op["rel_volume_15m"] == pytest.approx(3.0)
    assert m["last_price"] == pytest.approx(104.0)


def test_opening_gap_filled():
    rows = prior_session(close=100.0)
    rows += bars("2027-01-04", "09:30", "09:50", [101.5, 101.0, 100.5, 99.5])
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:50:00"))
    assert m["opening"]["gap_status"] == "gap_filled"
    assert m["opening"]["range_status"] == "below_or15_low"
    assert m["opening"]["trend"] == "down"


def test_opening_not_ready_before_first_bar_completes():
    rows = prior_session(close=100.0)
    rows += bars("2027-01-04", "08:00", "09:30", 101.0)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:32:00"))
    assert m["opening"] is None


def test_market_closed_today_note():
    rows = prior_session(close=100.0)
    m = pc.compute_metrics(rows, as_of("2027-01-01T10:00:00"))
    assert "no_regular_session_today" in m["notes"]


def test_no_prior_session():
    rows = bars("2027-01-04", "08:00", "09:00", 101.0)
    m = pc.compute_metrics(rows, as_of("2027-01-04T09:00:00"))
    assert m["prev_close"] is None
    assert m["premarket"]["change_pct"] is None
    assert "no_prior_session" in m["notes"]


# ---------------------------------------------------------------------------
# News
# ---------------------------------------------------------------------------


def _news(title, hours_ago, link=None, ref="2027-01-04T09:00:00"):
    t = as_of(ref) - timedelta(hours=hours_ago)
    return {
        "title": title,
        "publisher": "Wire",
        "link": link or f"https://example.com/{title.replace(' ', '-')}",
        "published": int(t.timestamp()),
    }


def test_filter_news_window_sort_cap_dedupe():
    items = [
        _news("old", 30),
        _news("b", 2),
        _news("a", 1),
        _news("c", 5),
        _news("dup", 3, link="https://example.com/a"),
    ]
    out = pc.filter_news(items, as_of("2027-01-04T09:00:00"), hours=24, limit=2)
    assert [n["title"] for n in out] == ["a", "b"]
    assert out[0]["published_et"] == "2027-01-04 08:00 ET"


def test_filter_news_drops_future_and_bad_items():
    items = [_news("future", -2), {"title": "no time"}, _news("ok", 1)]
    out = pc.filter_news(items, as_of("2027-01-04T09:00:00"), hours=24, limit=5)
    assert [n["title"] for n in out] == ["ok"]


# ---------------------------------------------------------------------------
# Plan flags
# ---------------------------------------------------------------------------


def _metrics(last, prev=100.0, pm_change=None):
    return {
        "last_price": last,
        "prev_close": prev,
        "premarket": {"change_pct": pm_change} if pm_change is not None else None,
        "opening": None,
    }


def test_plan_flags_chase_and_distance():
    item = {"entry": 100.0, "stop": 95.0}
    f = pc.plan_check(item, _metrics(104.0), news_count=0, max_chase_pct=3.0, max_stop_pct=None)
    assert f["distance_to_entry_pct"] == pytest.approx(4.0)
    assert f["stop_distance_pct"] == pytest.approx(5.0)
    assert "ABOVE_ENTRY_CHASE" in f["flags"]
    assert "BELOW_STOP" not in f["flags"]


def test_plan_flags_below_stop_wide_stop_gap_news():
    item = {"entry": 100.0, "stop": 92.0}
    f = pc.plan_check(
        item, _metrics(91.0, pm_change=-9.0), news_count=2, max_chase_pct=3.0, max_stop_pct=6.0
    )
    assert set(f["flags"]) >= {"BELOW_STOP", "STOP_TOO_WIDE", "LARGE_GAP", "NEWS"}


def test_plan_flags_without_plan_levels():
    f = pc.plan_check(
        {"entry": None, "stop": None},
        _metrics(100.0),
        news_count=0,
        max_chase_pct=3.0,
        max_stop_pct=6.0,
    )
    assert f["distance_to_entry_pct"] is None
    assert f["flags"] == ["NO_PLAN_LEVELS"]


# ---------------------------------------------------------------------------
# Market-wide movers
# ---------------------------------------------------------------------------


def test_flag_movers_uses_largest_out_of_hours_move():
    metrics = {
        "NVDA": {
            "premarket": {"change_pct": -6.5},
            "after_hours": {"change_pct": -4.0},
            "opening": None,
        },
        "AAPL": {"premarket": {"change_pct": 0.4}, "after_hours": None, "opening": None},
        "MSFT": {"premarket": None, "after_hours": {"change_pct": 2.5}, "opening": None},
        "AMZN": {"premarket": None, "after_hours": None, "opening": None},
    }
    movers = pc.flag_movers(metrics, threshold_pct=2.0)
    assert [m["ticker"] for m in movers] == ["NVDA", "MSFT"]
    assert movers[0]["move_pct"] == pytest.approx(-6.5)
    assert movers[0]["move_source"] == "premarket"
    assert movers[1]["move_source"] == "after_hours"


# ---------------------------------------------------------------------------
# End to end (CLI with fixture)
# ---------------------------------------------------------------------------


def _fixture(tmp_path: Path) -> Path:
    day_bars = prior_session(close=100.0, post=100.5)
    day_bars += bars("2027-01-04", "04:00", "09:00", 101.0)
    nvda = prior_session(close=200.0) + bars("2027-01-04", "04:00", "09:00", 188.0)
    fixture = {
        "bars": {
            "AAA": day_bars,
            "SPY": day_bars,
            "QQQ": day_bars,
            "NVDA": nvda,
            "AAPL": day_bars,
        },
        "news": {
            "AAA": [_news("AAA wins contract", 2)],
            "NVDA": [_news("Nvidia reinstates Jensen Huang as CEO", 3)],
        },
        "market_news": {
            "stock market": [_news("Futures slide as chip stocks drop", 1)],
        },
    }
    p = tmp_path / "fixture.json"
    p.write_text(json.dumps(fixture))
    return p


def _run(tmp_path, out_dir):
    state = tmp_path / "theses"
    state.mkdir(exist_ok=True)
    write_thesis(state, "th_a", "AAA", "ENTRY_READY", entry=100.0, stop=96.0)
    return pc.main(
        [
            "--state-dir",
            str(state),
            "--fixture",
            str(_fixture(tmp_path)),
            "--as-of",
            "2027-01-04T09:00:00",
            "--market-tickers",
            "SPY",
            "QQQ",
            "--heavyweights",
            "NVDA",
            "AAPL",
            "--market-queries",
            "stock market",
            "--output-dir",
            str(out_dir),
        ]
    )


def test_cli_end_to_end_report(tmp_path):
    out = tmp_path / "out"
    assert _run(tmp_path, out) == 0

    js = json.loads((out / "premarket_watchlist_check_2027-01-04_0900.json").read_text())
    assert js["as_of_et"] == "2027-01-04T09:00:00-05:00"
    assert js["session_state"] == "premarket"
    wl = js["watchlist"]
    assert [w["ticker"] for w in wl] == ["AAA"]
    assert wl[0]["metrics"]["premarket"]["change_pct"] == pytest.approx(1.0)
    assert wl[0]["news"][0]["title"] == "AAA wins contract"
    assert "NEWS" in wl[0]["plan"]["flags"]
    assert [m["ticker"] for m in js["market"]["indexes"]] == ["SPY", "QQQ"]
    movers = js["market"]["heavyweight_movers"]
    assert [m["ticker"] for m in movers] == ["NVDA"]
    assert movers[0]["news"][0]["title"].startswith("Nvidia reinstates")
    assert js["market"]["headlines"][0]["title"] == "Futures slide as chip stocks drop"

    md = (out / "premarket_watchlist_check_2027-01-04_0900.md").read_text()
    assert "Nvidia reinstates Jensen Huang as CEO" in md
    assert "AAA" in md
    assert "not financial advice" in md.lower()


def test_cli_is_replay_deterministic(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    _run(tmp_path, a)
    _run(tmp_path, b)
    name = "premarket_watchlist_check_2027-01-04_0900"
    for ext in ("json", "md"):
        assert (a / f"{name}.{ext}").read_bytes() == (b / f"{name}.{ext}").read_bytes()


def test_cli_missing_ticker_data_is_reported_not_fatal(tmp_path):
    state = tmp_path / "theses"
    state.mkdir()
    write_thesis(state, "th_x", "XXX", "IDEA", entry=10.0)
    fx = tmp_path / "fx.json"
    fx.write_text(json.dumps({"bars": {}, "news": {}, "market_news": {}}))
    out = tmp_path / "out"
    rc = pc.main(
        [
            "--state-dir",
            str(state),
            "--fixture",
            str(fx),
            "--as-of",
            "2027-01-04T09:00:00",
            "--market-tickers",
            "SPY",
            "--heavyweights",
            "NVDA",
            "--market-queries",
            "stock market",
            "--output-dir",
            str(out),
        ]
    )
    assert rc == 0
    js = json.loads(next(out.glob("*.json")).read_text())
    assert js["watchlist"][0]["error"] == "no_price_data"


def test_cli_includes_gate_verdicts(tmp_path):
    exp = tmp_path / "exposure.json"
    exp.write_text(json.dumps({"recommendation": "CASH_PRIORITY", "exposure_ceiling_pct": 18}))
    cb = tmp_path / "cb.json"
    cb.write_text(json.dumps({"recommendation": "TRADING_ALLOWED"}))
    state = tmp_path / "theses"
    state.mkdir()
    fx = tmp_path / "fx.json"
    fx.write_text(json.dumps({"bars": {}, "news": {}, "market_news": {}}))
    out = tmp_path / "out"
    pc.main(
        [
            "--state-dir",
            str(state),
            "--fixture",
            str(fx),
            "--as-of",
            "2027-01-04T09:00:00",
            "--market-tickers",
            "SPY",
            "--heavyweights",
            "NVDA",
            "--market-queries",
            "stock market",
            "--exposure-json",
            str(exp),
            "--circuit-breaker-json",
            str(cb),
            "--output-dir",
            str(out),
        ]
    )
    js = json.loads(next(out.glob("*.json")).read_text())
    assert js["gates"]["exposure"]["recommendation"] == "CASH_PRIORITY"
    assert js["gates"]["circuit_breaker"]["recommendation"] == "TRADING_ALLOWED"
    assert js["gates"]["new_entries_allowed"] is False
    md = next(out.glob("*.md")).read_text()
    assert "CASH_PRIORITY" in md
