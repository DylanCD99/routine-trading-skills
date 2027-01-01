#!/usr/bin/env python3
"""Pre-market watchlist check.

Run just before the US open. For every watchlist name in a trader-memory-core
state directory (theses in IDEA or ENTRY_READY), report:

- last night's after-hours move and this morning's pre-market move versus the
  previous regular close, with pre-market high/low, volume and 30-minute trend;
- opening momentum once the regular session has started (opening range,
  gap holding or filled, relative opening volume);
- recent headlines;
- a check against the thesis's planned entry and stop.

It also reports market-wide context: index ETFs, the largest index stocks that
moved sharply out of hours (with their headlines), and general market headlines.

Data comes from Yahoo Finance via yfinance (no API key), or from a fixture file
for offline and replay runs. The script gathers and measures; it never places
orders and gives no buy/sell advice.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BAR_MINUTES = 5

PREMARKET_START = time(4, 0)
REGULAR_START = time(9, 30)
REGULAR_END = time(16, 0)
POST_END = time(20, 0)

WATCHLIST_STATUSES = ("IDEA", "ENTRY_READY")
DEFAULT_MARKET_TICKERS = ["SPY", "QQQ", "IWM"]
# Largest S&P 500 weights; a big out-of-hours move in any of these usually
# means news that moves the whole index.
DEFAULT_HEAVYWEIGHTS = [
    "NVDA",
    "AAPL",
    "MSFT",
    "AMZN",
    "GOOGL",
    "META",
    "AVGO",
    "TSLA",
    "BRK-B",
    "JPM",
    "LLY",
    "WMT",
]
DEFAULT_MARKET_QUERIES = ["stock market", "Federal Reserve", "S&P 500"]

TREND_THRESHOLD_PCT = 0.25
LARGE_GAP_PCT = 3.0
FLAG_ORDER = [
    "BELOW_STOP",
    "ABOVE_ENTRY_CHASE",
    "STOP_TOO_WIDE",
    "LARGE_GAP",
    "NEWS",
    "NO_PLAN_LEVELS",
]
BLOCKING_EXPOSURE = {"CASH_PRIORITY", "REDUCE_ONLY"}

DISCLAIMER = (
    "This report gathers prices and headlines for review. It is not financial advice "
    "and places no orders; the trader makes every decision."
)


# ---------------------------------------------------------------------------
# Watchlist
# ---------------------------------------------------------------------------


def load_watchlist(state_dir: Path, extra_tickers: list[str] | None = None) -> list[dict]:
    """Return watchlist items from IDEA / ENTRY_READY theses, plus extra tickers."""
    import yaml

    items: list[dict] = []
    seen: set[str] = set()
    state_dir = Path(state_dir)
    if state_dir.is_dir():
        for path in sorted(state_dir.glob("*.yaml")):
            try:
                data = yaml.safe_load(path.read_text()) or {}
            except (OSError, yaml.YAMLError) as exc:
                print(f"WARNING: skipping {path.name}: {exc}", file=sys.stderr)
                continue
            if data.get("status") not in WATCHLIST_STATUSES:
                continue
            ticker = str(data.get("ticker") or "").upper()
            if not ticker or ticker in seen:
                continue
            seen.add(ticker)
            entry = data.get("entry") or {}
            exit_ = data.get("exit") or {}
            items.append(
                {
                    "ticker": ticker,
                    "thesis_id": data.get("thesis_id"),
                    "status": data.get("status"),
                    "setup_type": data.get("setup_type"),
                    "entry": _num(entry.get("target_price")),
                    "stop": _num(exit_.get("stop_loss")),
                    "target": _num(exit_.get("take_profit")),
                }
            )
    for raw in extra_tickers or []:
        ticker = raw.strip().upper()
        if ticker and ticker not in seen:
            seen.add(ticker)
            items.append(
                {
                    "ticker": ticker,
                    "thesis_id": None,
                    "status": None,
                    "setup_type": None,
                    "entry": None,
                    "stop": None,
                    "target": None,
                }
            )
    return items


def _num(v: Any) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Sessions and metrics
# ---------------------------------------------------------------------------


def session_state(now: datetime) -> str:
    """Where the US equity clock is at ``now`` (ET). Holidays are not known here."""
    now = now.astimezone(ET)
    if now.weekday() >= 5:
        return "weekend"
    t = now.time()
    if t < PREMARKET_START:
        return "before_premarket"
    if t < REGULAR_START:
        return "premarket"
    if t < REGULAR_END:
        return "regular"
    if t < POST_END:
        return "after_hours"
    return "closed"


def _parse_bars(rows: list[dict], now: datetime) -> list[dict]:
    """Normalize bars to ET datetimes and keep only bars complete at ``now``."""
    out = []
    for r in rows:
        try:
            t = datetime.fromisoformat(str(r["t"])).astimezone(ET)
            bar = {
                "t": t,
                "o": float(r["o"]),
                "h": float(r["h"]),
                "l": float(r["l"]),
                "c": float(r["c"]),
                "v": float(r.get("v") or 0),
            }
        except (KeyError, TypeError, ValueError):
            continue
        if t + timedelta(minutes=BAR_MINUTES) <= now:
            out.append(bar)
    out.sort(key=lambda b: b["t"])
    return out


def _segment(t: datetime) -> str:
    tt = t.time()
    if PREMARKET_START <= tt < REGULAR_START:
        return "pre"
    if REGULAR_START <= tt < REGULAR_END:
        return "regular"
    if REGULAR_END <= tt < POST_END:
        return "post"
    return "other"


def _pct(a: float | None, b: float | None) -> float | None:
    if a is None or b in (None, 0):
        return None
    return round((a - b) / b * 100, 2)


def _trend(change_pct: float | None) -> str | None:
    if change_pct is None:
        return None
    if change_pct >= TREND_THRESHOLD_PCT:
        return "up"
    if change_pct <= -TREND_THRESHOLD_PCT:
        return "down"
    return "flat"


def _vwap(bars: list[dict]) -> float | None:
    vol = sum(b["v"] for b in bars)
    if vol <= 0:
        return None
    return sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in bars) / vol


def _vs(price: float, ref: float | None) -> str | None:
    if ref is None:
        return None
    return "above" if price >= ref else "below"


def compute_metrics(rows: list[dict], now: datetime) -> dict:
    """Measure after-hours, pre-market and opening behaviour from 5-minute bars."""
    now = now.astimezone(ET)
    today: date = now.date()
    bars = _parse_bars(rows, now)
    notes: list[str] = []

    by_day: dict[date, dict[str, list[dict]]] = {}
    for b in bars:
        by_day.setdefault(b["t"].date(), {"pre": [], "regular": [], "post": [], "other": []})[
            _segment(b["t"])
        ].append(b)

    prior_days = sorted(d for d, seg in by_day.items() if d < today and seg["regular"])
    prev_day = prior_days[-1] if prior_days else None
    prev = by_day.get(prev_day) if prev_day else None
    prev_close = round(prev["regular"][-1]["c"], 4) if prev else None
    if prev is None:
        notes.append("no_prior_session")

    after_hours = None
    if prev and prev["post"]:
        last = prev["post"][-1]["c"]
        after_hours = {"last": round(last, 4), "change_pct": _pct(last, prev_close)}

    today_seg = by_day.get(today, {"pre": [], "regular": [], "post": [], "other": []})

    # Average regular-session volume and first-15-minute volume of prior sessions.
    recent = prior_days[-5:]
    day_vols = [sum(b["v"] for b in by_day[d]["regular"]) for d in recent]
    day_vols = [v for v in day_vols if v > 0]
    avg_day_vol = sum(day_vols) / len(day_vols) if day_vols else None
    open_vols = [sum(b["v"] for b in by_day[d]["regular"][:3]) for d in recent]
    open_vols = [v for v in open_vols if v > 0]
    avg_open_vol = sum(open_vols) / len(open_vols) if open_vols else None

    premarket = None
    pre = today_seg["pre"]
    if pre:
        last = pre[-1]["c"]
        cutoff = pre[-1]["t"] - timedelta(minutes=30)
        earlier = [b for b in pre if b["t"] <= cutoff]
        base = earlier[-1]["c"] if earlier else pre[0]["o"]
        vol = sum(b["v"] for b in pre)
        vwap = _vwap(pre)
        premarket = {
            "last": round(last, 4),
            "last_bar_et": pre[-1]["t"].strftime("%H:%M"),
            "change_pct": _pct(last, prev_close),
            "high": round(max(b["h"] for b in pre), 4),
            "low": round(min(b["l"] for b in pre), 4),
            "volume": int(vol) if vol > 0 else None,
            "volume_pct_of_avg_day": (
                round(vol / avg_day_vol * 100, 2) if vol > 0 and avg_day_vol else None
            ),
            "vwap": round(vwap, 4) if vwap is not None else None,
            "vs_vwap": _vs(last, vwap),
            "change_30m_pct": _pct(last, base),
            "trend_30m": _trend(_pct(last, base)),
        }
    else:
        notes.append("no_premarket_data")

    opening = None
    reg = today_seg["regular"]
    if reg:
        first15 = reg[:3]
        o = reg[0]["o"]
        last = reg[-1]["c"]
        or_high = max(b["h"] for b in first15)
        or_low = min(b["l"] for b in first15)
        if len(reg) <= len(first15):
            range_status = "forming"
        elif last > or_high:
            range_status = "above_or15_high"
        elif last < or_low:
            range_status = "below_or15_low"
        else:
            range_status = "inside_or15"
        gap_status = None
        if prev_close is not None:
            if o > prev_close:
                gap_status = (
                    "gap_filled" if min(b["l"] for b in reg) <= prev_close else "holding_gap"
                )
            elif o < prev_close:
                gap_status = (
                    "gap_filled" if max(b["h"] for b in reg) >= prev_close else "holding_gap"
                )
            else:
                gap_status = "no_gap"
        vol15 = sum(b["v"] for b in first15)
        vwap = _vwap(reg)
        opening = {
            "open": round(o, 4),
            "gap_pct": _pct(o, prev_close),
            "or5_high": round(reg[0]["h"], 4),
            "or5_low": round(reg[0]["l"], 4),
            "or15_high": round(or_high, 4),
            "or15_low": round(or_low, 4),
            "or15_complete": len(first15) == 3,
            "last": round(last, 4),
            "change_since_open_pct": _pct(last, o),
            "change_vs_prev_close_pct": _pct(last, prev_close),
            "trend": _trend(_pct(last, o)),
            "range_status": range_status,
            "gap_status": gap_status,
            "vs_vwap": _vs(last, vwap),
            "rel_volume_15m": (
                round(vol15 / avg_open_vol, 2) if vol15 > 0 and avg_open_vol else None
            ),
        }
    elif session_state(now) in ("regular", "after_hours", "closed") and now.time() >= time(9, 35):
        notes.append("no_regular_session_today")

    if opening:
        last_price = opening["last"]
    elif premarket:
        last_price = premarket["last"]
    elif after_hours:
        last_price = after_hours["last"]
    else:
        last_price = prev_close

    return {
        "prev_session_date": prev_day.isoformat() if prev_day else None,
        "prev_close": prev_close,
        "after_hours": after_hours,
        "premarket": premarket,
        "opening": opening,
        "last_price": last_price,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# News
# ---------------------------------------------------------------------------


def filter_news(items: list[dict], now: datetime, hours: float, limit: int) -> list[dict]:
    """Keep headlines published in the last ``hours``; newest first, no duplicates."""
    start = now - timedelta(hours=hours)
    kept = []
    for it in items or []:
        try:
            ts = datetime.fromtimestamp(int(it["published"]), tz=ET)
        except (KeyError, TypeError, ValueError, OSError):
            continue
        if not (start <= ts <= now) or not it.get("title"):
            continue
        kept.append((ts, it))
    kept.sort(key=lambda p: p[0], reverse=True)
    out, links = [], set()
    for ts, it in kept:
        key = it.get("link") or it["title"]
        if key in links:
            continue
        links.add(key)
        out.append(
            {
                "title": it["title"],
                "publisher": it.get("publisher"),
                "link": it.get("link"),
                "published_et": ts.strftime("%Y-%m-%d %H:%M ET"),
                "related_tickers": it.get("related_tickers") or [],
            }
        )
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Plan check and movers
# ---------------------------------------------------------------------------


def _gap_pct(metrics: dict) -> float | None:
    if metrics.get("opening"):
        return metrics["opening"].get("gap_pct")
    if metrics.get("premarket"):
        return metrics["premarket"].get("change_pct")
    return None


def plan_check(
    item: dict,
    metrics: dict,
    news_count: int,
    max_chase_pct: float,
    max_stop_pct: float | None,
) -> dict:
    """Compare the latest price with the thesis's planned entry and stop."""
    price = metrics.get("last_price")
    entry, stop = item.get("entry"), item.get("stop")
    flags: set[str] = set()

    dist_entry = _pct(price, entry) if price is not None else None
    dist_stop = _pct(price, stop) if price is not None else None
    stop_width = (
        round((entry - stop) / entry * 100, 2) if entry and stop is not None and entry > 0 else None
    )

    if entry is None and stop is None:
        flags.add("NO_PLAN_LEVELS")
    if price is not None and stop is not None and price <= stop:
        flags.add("BELOW_STOP")
    if dist_entry is not None and dist_entry > max_chase_pct:
        flags.add("ABOVE_ENTRY_CHASE")
    if max_stop_pct is not None and stop_width is not None and stop_width > max_stop_pct:
        flags.add("STOP_TOO_WIDE")
    gap = _gap_pct(metrics)
    if gap is not None and abs(gap) >= LARGE_GAP_PCT:
        flags.add("LARGE_GAP")
    if news_count > 0:
        flags.add("NEWS")

    return {
        "reference_price": price,
        "distance_to_entry_pct": dist_entry,
        "distance_to_stop_pct": dist_stop,
        "stop_distance_pct": stop_width,
        "flags": [f for f in FLAG_ORDER if f in flags],
    }


def _out_of_hours_move(m: dict) -> tuple[float | None, str | None]:
    op = m.get("opening")
    if op and op.get("change_vs_prev_close_pct") is not None:
        return op["change_vs_prev_close_pct"], "opening"
    pm = m.get("premarket")
    if pm and pm.get("change_pct") is not None:
        return pm["change_pct"], "premarket"
    ah = m.get("after_hours")
    if ah and ah.get("change_pct") is not None:
        return ah["change_pct"], "after_hours"
    return None, None


def flag_movers(metrics_by_ticker: dict[str, dict], threshold_pct: float) -> list[dict]:
    """Heavyweights whose latest move versus the previous close is >= threshold."""
    movers = []
    for ticker, m in metrics_by_ticker.items():
        move, source = _out_of_hours_move(m)
        if move is not None and abs(move) >= threshold_pct:
            movers.append({"ticker": ticker, "move_pct": move, "move_source": source})
    movers.sort(key=lambda x: (-abs(x["move_pct"]), x["ticker"]))
    return movers


# ---------------------------------------------------------------------------
# Data providers
# ---------------------------------------------------------------------------


class FixtureProvider:
    """Offline provider: {"bars": {T: [...]}, "news": {T: [...]}, "market_news": {q: [...]}}."""

    def __init__(self, path: Path):
        data = json.loads(Path(path).read_text())
        self._bars = data.get("bars", {})
        self._news = data.get("news", {})
        self._market = data.get("market_news", {})

    def bars(self, ticker: str, now: datetime) -> list[dict]:
        return self._bars.get(ticker, [])

    def news(self, ticker: str) -> list[dict]:
        return self._news.get(ticker, [])

    def market_news(self, query: str) -> list[dict]:
        return self._market.get(query, [])


class YahooProvider:
    """Live provider using yfinance: 5-minute bars with extended hours, and news."""

    def __init__(self, days: int = 7):
        import yfinance  # noqa: F401  (fail early with a clear message)

        self.days = days

    def bars(self, ticker: str, now: datetime) -> list[dict]:
        import yfinance as yf

        df = yf.Ticker(ticker).history(period=f"{self.days}d", interval="5m", prepost=True)
        rows = []
        for ts, r in df.iterrows():
            if r["Close"] != r["Close"]:  # NaN
                continue
            rows.append(
                {
                    "t": ts.tz_convert(ET).isoformat(),
                    "o": float(r["Open"]),
                    "h": float(r["High"]),
                    "l": float(r["Low"]),
                    "c": float(r["Close"]),
                    "v": float(r.get("Volume") or 0),
                }
            )
        return rows

    @staticmethod
    def _norm(items: list[dict]) -> list[dict]:
        out = []
        for n in items or []:
            out.append(
                {
                    "title": n.get("title"),
                    "publisher": n.get("publisher"),
                    "link": n.get("link"),
                    "published": n.get("providerPublishTime"),
                    "related_tickers": n.get("relatedTickers") or [],
                }
            )
        return out

    def _search(self, query: str, count: int = 10) -> list[dict]:
        import yfinance as yf

        return self._norm(yf.Search(query, news_count=count, max_results=1).news)

    def news(self, ticker: str) -> list[dict]:
        return self._search(ticker)

    def market_news(self, query: str) -> list[dict]:
        return self._search(query)


def _safe(fn, *args, default=None, label=""):
    try:
        return fn(*args)
    except Exception as exc:  # network / provider errors must not stop the check
        print(f"WARNING: {label} failed: {exc}", file=sys.stderr)
        return default


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def _read_json(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"WARNING: could not read {path}: {exc}", file=sys.stderr)
        return {"error": str(exc)}


def build_gates(exposure: dict | None, breaker: dict | None) -> dict:
    gates: dict[str, Any] = {"exposure": None, "circuit_breaker": None, "new_entries_allowed": None}
    if exposure is not None:
        gates["exposure"] = {
            "recommendation": exposure.get("recommendation"),
            "exposure_ceiling_pct": exposure.get("exposure_ceiling_pct"),
            "confidence": exposure.get("confidence"),
        }
    if breaker is not None:
        gates["circuit_breaker"] = {"recommendation": breaker.get("recommendation")}
    if exposure is not None or breaker is not None:
        blocked = False
        if exposure is not None and exposure.get("recommendation") in BLOCKING_EXPOSURE | {None}:
            blocked = True
        if breaker is not None and breaker.get("recommendation") != "TRADING_ALLOWED":
            blocked = True
        gates["new_entries_allowed"] = not blocked
    return gates


def _f(v: Any, suffix: str = "") -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:+.2f}{suffix}" if suffix == "%" else f"{v:.2f}{suffix}"
    return f"{v}{suffix}"


def _opening_text(op: dict | None) -> str:
    if not op:
        return "not open yet"
    return (
        f"{_f(op['change_since_open_pct'], '%')} since open, {op['trend']}, "
        f"{op['range_status'].replace('_', ' ')}, {(op['gap_status'] or '—').replace('_', ' ')}"
    )


def render_markdown(report: dict) -> str:
    L: list[str] = []
    L.append(f"# Pre-Market Watchlist Check — {report['as_of_et'][:16].replace('T', ' ')} ET")
    L.append("")
    L.append(f"**Session:** {report['session_state']} · **Data:** {report['data_source']}")
    L.append("")

    g = report["gates"]
    L.append("## Gates")
    L.append("")
    if g["exposure"] is None and g["circuit_breaker"] is None:
        L.append("- Not supplied. Run the market check and the circuit breaker before any entry.")
    else:
        if g["exposure"] is not None:
            e = g["exposure"]
            L.append(
                f"- Exposure coach: **{e.get('recommendation')}** "
                f"(ceiling {e.get('exposure_ceiling_pct')}%, confidence {e.get('confidence')})"
            )
        if g["circuit_breaker"] is not None:
            L.append(f"- Circuit breaker: **{g['circuit_breaker'].get('recommendation')}**")
        L.append(f"- New entries allowed: **{'yes' if g['new_entries_allowed'] else 'no'}**")
    L.append("")

    mk = report["market"]
    L.append("## Market")
    L.append("")
    L.append("| Ticker | Prev close | After hours | Pre-market | 30m trend | Opening |")
    L.append("|---|---|---|---|---|---|")
    for row in mk["indexes"]:
        m = row.get("metrics")
        if not m:
            L.append(f"| {row['ticker']} | — | — | — | — | {row.get('error', '—')} |")
            continue
        ah, pm = m["after_hours"] or {}, m["premarket"] or {}
        L.append(
            f"| {row['ticker']} | {_f(m['prev_close'])} | {_f(ah.get('change_pct'), '%')} | "
            f"{_f(pm.get('change_pct'), '%')} | {pm.get('trend_30m') or '—'} | "
            f"{_opening_text(m['opening'])} |"
        )
    L.append("")
    L.append(f"### Index heavyweights moving ≥{mk['mover_threshold_pct']}% out of hours")
    L.append("")
    if not mk["heavyweight_movers"]:
        L.append("- None.")
    for mv in mk["heavyweight_movers"]:
        L.append(
            f"- **{mv['ticker']}** {_f(mv['move_pct'], '%')} ({mv['move_source'].replace('_', ' ')})"
        )
        for n in mv.get("news", []):
            L.append(f"  - {n['published_et']} · {n['title']} ({n.get('publisher') or '—'})")
    L.append("")
    L.append("### Market headlines")
    L.append("")
    if not mk["headlines"]:
        L.append("- None found in the window.")
    for n in mk["headlines"]:
        L.append(f"- {n['published_et']} · {n['title']} ({n.get('publisher') or '—'})")
    L.append("")

    L.append("## Watchlist")
    L.append("")
    if not report["watchlist"]:
        L.append("No IDEA or ENTRY_READY theses in the journal, and no extra tickers given.")
        L.append("")
    else:
        L.append(
            "| Ticker | Status | Prev close | After hours | Pre-market | 30m trend | vs VWAP | "
            "Opening | To entry | Flags |"
        )
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for w in report["watchlist"]:
            m = w.get("metrics")
            if not m:
                L.append(
                    f"| {w['ticker']} | {w.get('status') or '—'} | — | — | — | — | — | — | — | "
                    f"{w.get('error')} |"
                )
                continue
            ah, pm = m["after_hours"] or {}, m["premarket"] or {}
            vs = (m["opening"] or {}).get("vs_vwap") or pm.get("vs_vwap")
            L.append(
                f"| {w['ticker']} | {w.get('status') or '—'} | {_f(m['prev_close'])} | "
                f"{_f(ah.get('change_pct'), '%')} | {_f(pm.get('change_pct'), '%')} | "
                f"{pm.get('trend_30m') or '—'} | {vs or '—'} | {_opening_text(m['opening'])} | "
                f"{_f(w['plan']['distance_to_entry_pct'], '%')} | "
                f"{', '.join(w['plan']['flags']) or '—'} |"
            )
        L.append("")
        for w in report["watchlist"]:
            L.append(f"### {w['ticker']}")
            L.append("")
            p = w.get("plan") or {}
            width = p.get("stop_distance_pct")
            L.append(
                f"- Plan: entry {_f(w.get('entry'))}, stop {_f(w.get('stop'))}, "
                f"target {_f(w.get('target'))}; stop "
                f"{f'{width:.2f}% below entry' if width is not None else 'width —'}"
            )
            m = w.get("metrics")
            if m and m.get("premarket"):
                pm = m["premarket"]
                if pm["volume"] is None:
                    vol = "volume not reported by the data source"
                else:
                    share = pm["volume_pct_of_avg_day"]
                    vol = f"volume {pm['volume']:,}" + (
                        f" ({share:.1f}% of an average day)" if share is not None else ""
                    )
                L.append(
                    f"- Pre-market (to {pm['last_bar_et']}): last {_f(pm['last'])}, "
                    f"high {_f(pm['high'])}, low {_f(pm['low'])}, {vol}"
                )
            if m and m.get("opening"):
                op = m["opening"]
                L.append(
                    f"- Opening: open {_f(op['open'])} (gap {_f(op['gap_pct'], '%')}), "
                    f"15-min range {_f(op['or15_low'])}–{_f(op['or15_high'])}, "
                    f"relative volume {_f(op['rel_volume_15m'])}x"
                )
            if m and m.get("notes"):
                L.append(f"- Notes: {', '.join(m['notes'])}")
            if w.get("news"):
                L.append("- News:")
                for n in w["news"]:
                    L.append(
                        f"  - {n['published_et']} · {n['title']} ({n.get('publisher') or '—'})"
                    )
            else:
                L.append("- News: none in the window.")
            L.append("")

    L.append("---")
    L.append("")
    L.append(f"*{DISCLAIMER}*")
    L.append("")
    return "\n".join(L)


def run(args: argparse.Namespace) -> dict:
    now = (
        datetime.fromisoformat(args.as_of).replace(tzinfo=None).replace(tzinfo=ET)
        if args.as_of
        else datetime.now(ET).replace(second=0, microsecond=0)
    )
    provider = FixtureProvider(args.fixture) if args.fixture else YahooProvider()
    data_source = "fixture" if args.fixture else "yahoo_finance"

    def metrics_for(ticker: str) -> tuple[dict | None, str | None]:
        rows = _safe(provider.bars, ticker, now, default=[], label=f"{ticker} prices")
        if not rows:
            return None, "no_price_data"
        m = compute_metrics(rows, now)
        if m["prev_close"] is None and m["premarket"] is None and m["opening"] is None:
            return None, "no_price_data"
        return m, None

    def news_for(ticker: str) -> list[dict]:
        items = _safe(provider.news, ticker, default=[], label=f"{ticker} news")
        return filter_news(items, now, args.news_hours, args.max_news)

    watchlist = []
    for item in load_watchlist(Path(args.state_dir), args.tickers):
        m, err = metrics_for(item["ticker"])
        news = news_for(item["ticker"])
        row = dict(item)
        row["news"] = news
        if err:
            row["error"] = err
            row["metrics"] = None
            row["plan"] = {"flags": ["NEWS"] if news else [], "distance_to_entry_pct": None}
        else:
            row["metrics"] = m
            row["plan"] = plan_check(item, m, len(news), args.max_chase_pct, args.max_stop_pct)
        watchlist.append(row)

    indexes = []
    for t in args.market_tickers:
        m, err = metrics_for(t)
        indexes.append({"ticker": t, "metrics": m} if m else {"ticker": t, "error": err})

    heavy = {}
    for t in args.heavyweights:
        m, _ = metrics_for(t)
        if m:
            heavy[t] = m
    movers = flag_movers(heavy, args.mover_threshold)
    for mv in movers:
        mv["news"] = news_for(mv["ticker"])

    headlines: list[dict] = []
    for q in args.market_queries:
        headlines += _safe(provider.market_news, q, default=[], label=f"market news '{q}'")
    headlines = filter_news(headlines, now, args.news_hours, args.max_market_news)

    return {
        "schema_version": 1,
        "skill": "premarket-watchlist-check",
        "as_of_et": now.isoformat(),
        "session_state": session_state(now),
        "data_source": data_source,
        "settings": {
            "news_hours": args.news_hours,
            "max_chase_pct": args.max_chase_pct,
            "max_stop_pct": args.max_stop_pct,
            "mover_threshold_pct": args.mover_threshold,
        },
        "gates": build_gates(_read_json(args.exposure_json), _read_json(args.circuit_breaker_json)),
        "market": {
            "indexes": indexes,
            "mover_threshold_pct": args.mover_threshold,
            "heavyweight_movers": movers,
            "headlines": headlines,
        },
        "watchlist": watchlist,
        "disclaimer": DISCLAIMER,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Pre-market check of a trader-memory-core watchlist.")
    p.add_argument("--state-dir", default="state/theses", help="trader-memory-core thesis dir")
    p.add_argument("--tickers", nargs="*", default=[], help="Extra tickers to check")
    p.add_argument("--as-of", help="ET time to evaluate, e.g. 2027-01-04T09:15 (default: now)")
    p.add_argument("--fixture", help="Offline JSON fixture instead of live Yahoo data")
    p.add_argument("--market-tickers", nargs="*", default=DEFAULT_MARKET_TICKERS)
    p.add_argument("--heavyweights", nargs="*", default=DEFAULT_HEAVYWEIGHTS)
    p.add_argument("--market-queries", nargs="*", default=DEFAULT_MARKET_QUERIES)
    p.add_argument("--mover-threshold", type=float, default=2.0, help="Heavyweight move %% to flag")
    p.add_argument("--news-hours", type=float, default=24.0)
    p.add_argument("--max-news", type=int, default=5, help="Headlines per ticker")
    p.add_argument("--max-market-news", type=int, default=10)
    p.add_argument(
        "--max-chase-pct", type=float, default=3.0, help="Flag price this far above entry"
    )
    p.add_argument("--max-stop-pct", type=float, help="Flag stops wider than this %% of entry")
    p.add_argument("--exposure-json", help="exposure-coach JSON to include as a gate")
    p.add_argument("--circuit-breaker-json", help="drawdown-circuit-breaker JSON to include")
    p.add_argument("--output-dir", default="reports/")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        report = run(args)
    except ImportError as exc:
        print(f"ERROR: {exc}. Install yfinance, or pass --fixture.", file=sys.stderr)
        return 1
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(report["as_of_et"]).strftime("%Y-%m-%d_%H%M")
    base = out / f"premarket_watchlist_check_{stamp}"
    base.with_suffix(".json").write_text(json.dumps(report, indent=2, sort_keys=False) + "\n")
    base.with_suffix(".md").write_text(render_markdown(report))
    print(f"JSON report: {base.with_suffix('.json')}")
    print(f"Markdown report: {base.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
