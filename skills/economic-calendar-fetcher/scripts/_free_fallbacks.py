"""Keyless fallbacks for FMP endpoints that lower FMP plans restrict (HTTP 402).

LOCAL PATCH (fork-only, see LOCAL-PATCHES.md). Canonical source:
``local-patches/_free_fallbacks.py``. Each skill that uses it carries a
byte-identical copy at ``skills/<skill>/scripts/_free_fallbacks.py``;
``scripts/tests/test_free_fallbacks.py`` fails if a copy drifts. Edit the
canonical file, then run ``python3 local-patches/vendor_free_fallbacks.py``.

FMP stays the primary path. Callers use these only when FMP returned nothing:

- ``yahoo_company_screener``  -> stands in for /stable/company-screener
- ``yahoo_economic_calendar`` -> stands in for /stable/economic-calendar
- ``wikipedia_sp500_constituents`` -> stands in for /stable/sp500-constituent

Every function returns rows shaped like the FMP response it replaces, tags
each row ``"source"``, and returns ``[]`` (with a stderr warning) on any
failure, so a caller's existing "no data" handling still applies.
"""

from __future__ import annotations

import json
import math
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Yahoo company screener (stand-in for FMP /stable/company-screener)
# ---------------------------------------------------------------------------

# FMP exchange names -> Yahoo exchange codes. OTC (PNK/OQX/...) is excluded on
# purpose: FMP's NASDAQ/NYSE/AMEX filter never returns OTC names either.
_FMP_TO_YAHOO_EXCHANGE = {
    "NASDAQ": ("NMS", "NGM", "NCM"),
    "NYSE": ("NYQ",),
    "AMEX": ("ASE",),
}
_YAHOO_TO_FMP_EXCHANGE = {
    code: fmp for fmp, codes in _FMP_TO_YAHOO_EXCHANGE.items() for code in codes
}

# Yahoo and FMP use the same sector names.
YAHOO_SECTORS = (
    "Basic Materials",
    "Communication Services",
    "Consumer Cyclical",
    "Consumer Defensive",
    "Energy",
    "Financial Services",
    "Healthcare",
    "Industrials",
    "Real Estate",
    "Technology",
    "Utilities",
)

# FMP screener param -> (Yahoo field, operator).
_RANGE_PARAMS = {
    "marketCapMoreThan": ("intradaymarketcap", "gt"),
    "marketCapLowerThan": ("intradaymarketcap", "lt"),
    "priceMoreThan": ("intradayprice", "gt"),
    "priceLowerThan": ("intradayprice", "lt"),
    # FMP's screener `volume` is the latest session's volume; eodvolume matches.
    "volumeMoreThan": ("eodvolume", "gt"),
    "volumeLowerThan": ("eodvolume", "lt"),
}
# Params that need no Yahoo filter: Yahoo's equity screener already returns
# only actively trading common equities (no ETFs or funds), and apikey/limit
# are not filters.
_NOOP_PARAMS = {"apikey", "limit", "isActivelyTrading", "isEtf", "isFund"}

_PAGE_SIZE = 250  # Yahoo's maximum page size
_MAX_PAGES_PER_QUERY = 60  # 15,000 rows; the whole US listed universe is ~6k
_RETRY_DELAYS = (2.0, 6.0)


def _warn(message: str) -> None:
    print(f"WARNING: {message}", file=sys.stderr)


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(out) else out


def _first_num(*values: Any) -> float | None:
    for value in values:
        out = _num(value)
        if out is not None:
            return out
    return None


def _default_screen() -> Callable[..., dict] | None:
    try:
        import yfinance as yf
    except ImportError:
        _warn("yfinance is not installed; the Yahoo screener fallback is unavailable")
        return None

    def screen(query_spec: list, offset: int, size: int) -> dict:
        query = yf.EquityQuery("and", [yf.EquityQuery(op, args) for op, args in query_spec])
        return yf.screen(
            query, offset=offset, size=size, sortField="intradaymarketcap", sortAsc=False
        )

    return screen


def _with_retries(fn: Callable[[], Any], what: str) -> Any:
    for attempt, delay in enumerate((0.0, *_RETRY_DELAYS)):
        if delay:
            time.sleep(delay)
        try:
            return fn()
        except Exception as exc:  # network / rate limit / Yahoo schema errors
            last = exc
            if attempt == len(_RETRY_DELAYS):
                _warn(f"{what} failed after retries: {last}")
    return None


def _yahoo_row(quote: dict, sector: str | None) -> dict | None:
    symbol = quote.get("symbol")
    exchange = _YAHOO_TO_FMP_EXCHANGE.get(quote.get("exchange") or "")
    if not symbol or not exchange:
        return None
    return {
        "symbol": symbol,
        "companyName": quote.get("longName") or quote.get("shortName") or symbol,
        "marketCap": _num(quote.get("marketCap")) or 0,
        "price": _num(quote.get("regularMarketPrice")) or 0,
        "volume": _num(quote.get("regularMarketVolume")) or 0,
        "avgVolume": _num(quote.get("averageDailyVolume3Month")),
        "lastAnnualDividend": _num(quote.get("trailingAnnualDividendRate")) or 0,
        "beta": None,
        "sector": sector,
        "industry": None,
        "exchange": exchange,
        "exchangeShortName": exchange,
        "country": "US",
        "isEtf": False,
        "isFund": False,
        "isActivelyTrading": True,
        "source": "yahoo",
    }


def yahoo_company_screener(
    params: dict[str, Any],
    *,
    screen: Callable[[list, int, int], dict] | None = None,
) -> list[dict]:
    """Return FMP company-screener-shaped rows from Yahoo's equity screener.

    ``params`` takes the same FMP query params the caller already builds.
    Rows come back sorted by market cap, largest first, cut to ``limit``.
    ``sector`` is always filled in: without a sector filter, the screen runs
    once per sector so every row is stamped with its sector.
    """
    params = dict(params or {})
    if str(params.get("country") or "US").upper() != "US":
        _warn(f"Yahoo screener fallback covers US listings only, not {params['country']!r}")
        return []
    params.pop("country", None)

    base: list = [("eq", ["region", "us"])]

    exchanges = [e.strip().upper() for e in str(params.pop("exchange", "") or "").split(",")]
    exchanges = [e for e in exchanges if e] or list(_FMP_TO_YAHOO_EXCHANGE)
    unknown = [e for e in exchanges if e not in _FMP_TO_YAHOO_EXCHANGE]
    if unknown:
        _warn(f"Yahoo screener fallback: unsupported exchange(s) {unknown}")
        return []
    codes = [c for e in exchanges for c in _FMP_TO_YAHOO_EXCHANGE[e]]
    base.append(("is-in", ["exchange", *codes]))

    for key, (field, op) in _RANGE_PARAMS.items():
        value = _num(params.pop(key, None))
        if value is not None:
            base.append((op, [field, value]))

    min_dividend = _num(params.pop("dividendMoreThan", None))
    sector = params.pop("sector", None)
    limit = int(_num(params.get("limit")) or 10_000)

    ignored = sorted(k for k in params if k not in _NOOP_PARAMS)
    if ignored:
        _warn(f"Yahoo screener fallback ignores unsupported FMP params: {ignored}")

    if sector and sector not in YAHOO_SECTORS:
        _warn(f"Yahoo screener fallback: unknown sector {sector!r}")
        return []

    screen = screen or _default_screen()
    if screen is None:
        return []

    rows: list[dict] = []
    for sec in [sector] if sector else YAHOO_SECTORS:
        spec = [*base, ("eq", ["sector", sec])]
        offset = 0
        sector_rows = 0
        for _ in range(_MAX_PAGES_PER_QUERY):
            page = _with_retries(
                lambda spec=spec, offset=offset: screen(spec, offset, _PAGE_SIZE),
                f"Yahoo screener ({sec})",
            )
            if page is None:
                return []  # a partial universe would silently bias the screen
            quotes = page.get("quotes") or []
            for quote in quotes:
                row = _yahoo_row(quote, sec)
                if row:
                    rows.append(row)
                    sector_rows += 1
            offset += len(quotes)
            # Pages are sorted by market cap, so a sector's top `limit` rows are
            # all the global top-`limit` cut can ever take from it.
            if len(quotes) < _PAGE_SIZE or sector_rows >= limit:
                break

    if min_dividend is not None:
        rows = [r for r in rows if r["lastAnnualDividend"] > min_dividend]
    rows.sort(key=lambda r: r["marketCap"], reverse=True)
    return rows[:limit]


# ---------------------------------------------------------------------------
# Yahoo economic calendar (stand-in for FMP /stable/economic-calendar)
# ---------------------------------------------------------------------------

_REGION_CURRENCY = {
    "US": "USD", "CA": "CAD", "MX": "MXN", "BR": "BRL", "GB": "GBP", "UK": "GBP",
    "EU": "EUR", "EMU": "EUR", "DE": "EUR", "FR": "EUR", "IT": "EUR", "ES": "EUR",
    "NL": "EUR", "BE": "EUR", "AT": "EUR", "IE": "EUR", "PT": "EUR", "FI": "EUR",
    "GR": "EUR", "CH": "CHF", "SE": "SEK", "NO": "NOK", "DK": "DKK", "PL": "PLN",
    "CZ": "CZK", "HU": "HUF", "TR": "TRY", "RU": "RUB", "ZA": "ZAR", "JP": "JPY",
    "CN": "CNY", "HK": "HKD", "TW": "TWD", "KR": "KRW", "SG": "SGD", "IN": "INR",
    "ID": "IDR", "TH": "THB", "MY": "MYR", "PH": "PHP", "AU": "AUD", "NZ": "NZD",
    "AE": "AED", "SA": "SAR", "IL": "ILS",
}  # fmt: skip

_CALENDAR_PAGE = 100
_MAX_CALENDAR_PAGES = 40


def _default_calendar_fetch() -> Callable[[str, str, int, int], Any] | None:
    try:
        import yfinance as yf
    except ImportError:
        _warn("yfinance is not installed; the Yahoo economic calendar fallback is unavailable")
        return None

    def fetch(start: str, end: str, limit: int, offset: int):
        cal = yf.Calendars(start=start, end=end)
        return cal.get_economic_events_calendar(limit=limit, offset=offset, force=True)

    return fetch


def _cell(row: Any, key: str) -> Any:
    try:
        value = row[key]
    except (KeyError, IndexError, TypeError):
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    try:  # pandas NaT / NA
        if value != value:
            return None
    except Exception:
        pass
    return value


def yahoo_economic_calendar(
    from_date: str,
    to_date: str,
    *,
    fetch: Callable[[str, str, int, int], Any] | None = None,
) -> list[dict]:
    """Return FMP economic-calendar-shaped events from Yahoo, oldest first.

    Yahoo gives no impact rating, so ``impact`` is None; currency comes from
    the event's country. Dates are UTC ``YYYY-MM-DD HH:MM:SS`` like FMP's.
    """
    fetch = fetch or _default_calendar_fetch()
    if fetch is None:
        return []
    start = date.fromisoformat(from_date)
    stop = date.fromisoformat(to_date)
    end_exclusive = (stop + timedelta(days=1)).isoformat()

    events: list[dict] = []
    seen: set = set()
    offset = 0
    for _ in range(_MAX_CALENDAR_PAGES):
        frame = _with_retries(
            lambda offset=offset: fetch(start.isoformat(), end_exclusive, _CALENDAR_PAGE, offset),
            "Yahoo economic calendar",
        )
        if frame is None:
            return []
        if len(frame) == 0:
            break
        for name, row in frame.iterrows():
            when = _cell(row, "Event Time")
            if when is None:
                continue
            if not isinstance(when, datetime):
                when = datetime.fromisoformat(str(when))
            if when.tzinfo is not None:
                when = when.astimezone(timezone.utc).replace(tzinfo=None)
            if not start <= when.date() <= stop:
                continue
            country = str(_cell(row, "Region") or "").upper()
            event = str(name).rstrip("* ").strip()
            key = (when, country, event)
            if key in seen:
                continue
            seen.add(key)
            period = _cell(row, "For")
            events.append(
                {
                    "date": when.strftime("%Y-%m-%d %H:%M:%S"),
                    "country": country,
                    "event": f"{event} ({period})" if period else event,
                    "currency": _REGION_CURRENCY.get(country),
                    "previous": _first_num(_cell(row, "Revised"), _cell(row, "Last")),
                    "estimate": _num(_cell(row, "Expected")),
                    "actual": _num(_cell(row, "Actual")),
                    "change": None,
                    "impact": None,
                    "changePercentage": None,
                    "unit": None,
                    "source": "yahoo",
                }
            )
        if len(frame) < _CALENDAR_PAGE:
            break
        offset += len(frame)

    events.sort(key=lambda e: e["date"])
    return events


# ---------------------------------------------------------------------------
# Wikipedia S&P 500 constituents (stand-in for FMP /stable/sp500-constituent)
# ---------------------------------------------------------------------------

SP500_WIKIPEDIA_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
_MIN_SP500_ROWS = 450  # fewer means the page layout changed; don't trust it


class _ConstituentsTable(HTMLParser):
    """Collect the text cells of <table id="constituents">."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._depth = 0  # table nesting depth once inside the target table
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self._depth or dict(attrs).get("id") == "constituents":
                self._depth += 1
            return
        if not self._depth:
            return
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if not self._depth:
            return
        if tag == "table":
            self._depth -= 1
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def _default_fetch_html(url: str) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": "trading-skills-sp500-fallback/1.0"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", errors="replace")


def wikipedia_sp500_constituents(*, fetch_html: Callable[[str], str] | None = None) -> list[dict]:
    """Return FMP sp500-constituent-shaped rows parsed from Wikipedia.

    Symbols use Yahoo/FMP class-share notation (``BRK-B``, not ``BRK.B``).
    """
    fetch_html = fetch_html or _default_fetch_html
    html = _with_retries(lambda: fetch_html(SP500_WIKIPEDIA_URL), "Wikipedia S&P 500 list")
    if not html:
        return []
    parser = _ConstituentsTable()
    try:
        parser.feed(html)
    except Exception as exc:
        _warn(f"Wikipedia S&P 500 list could not be parsed: {exc}")
        return []
    if not parser.rows:
        _warn("Wikipedia S&P 500 list: constituents table not found")
        return []

    header = [h.lower() for h in parser.rows[0]]
    try:
        col = {
            "symbol": header.index("symbol"),
            "name": header.index("security"),
            "sector": header.index("gics sector"),
            "subSector": header.index("gics sub-industry"),
        }
    except ValueError:
        _warn(f"Wikipedia S&P 500 list: unexpected columns {parser.rows[0]}")
        return []
    optional = {
        "headQuarter": "headquarters location",
        "dateFirstAdded": "date added",
        "cik": "cik",
        "founded": "founded",
    }

    out = []
    for cells in parser.rows[1:]:
        if len(cells) <= max(col.values()):
            continue
        row = {key: cells[i] for key, i in col.items()}
        row["symbol"] = row["symbol"].replace(".", "-").strip()
        for key, name in optional.items():
            if name in header and header.index(name) < len(cells):
                row[key] = cells[header.index(name)]
        row["source"] = "wikipedia"
        if row["symbol"]:
            out.append(row)

    if len(out) < _MIN_SP500_ROWS:
        _warn(f"Wikipedia S&P 500 list returned only {len(out)} rows; ignoring it")
        return []
    return out


if __name__ == "__main__":  # manual smoke test: python3 _free_fallbacks.py
    print(json.dumps(wikipedia_sp500_constituents()[:3], indent=2))
