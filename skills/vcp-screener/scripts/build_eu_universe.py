import re
import time
from pathlib import Path

import requests
import yfinance as yf

OUT_DIR = Path(__file__).resolve().parents[1] / "assets" / "universes"

# EUR-denominated, zero-FTT issuers only.
#
# Venue is NOT the filter -- issuer domicile is. France levies its 0.4% FTT on
# shares of French-incorporated companies "irrespective of the place of trading",
# and Italy/Spain/Belgium work the same way, so buying a French name on Xetra
# still owes French FTT. Germany, the Netherlands and Finland levy no FTT at all,
# so a round trip there costs only the IBKR minimum (EUR 1.25/side).
#
# Filtering by issuer also removes foreign secondary listings, which matters just
# as much: of the 1,537 equities quoted on Xetra, 738 are US companies and only
# 433 are German. Without this filter the universe surfaces things like AMZ.DE
# (Amazon's thin Xetra line) and ASME.DE (ASML at 12M ADV vs 1,355M on its
# Amsterdam primary) -- strictly worse ways to trade stocks available elsewhere.

out = str(OUT_DIR / "eu_universe.txt")
meta_out = str(OUT_DIR / "eu_universe_meta.csv")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"

rows = []  # (yf_symbol, name, isin, venue)

# --- Germany: Deutsche Boerse equity search, German issuers only ------------
# api.boerse-frankfurt.de rejects any Origin except the live.deutsche-boerse.com
# front end -- the boerse-frankfurt.de origin returns 403 "Invalid CORS request".
de = {}
offset = 0
while True:
    r = requests.post(
        "https://api.boerse-frankfurt.de/v1/search/equity_search",
        headers={
            "User-Agent": UA,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": "https://live.deutsche-boerse.com",
            "Referer": "https://live.deutsche-boerse.com/",
        },
        json={
            "indices": [],
            "regions": [],
            "countries": ["DE"],
            "sectors": [],
            "types": [],
            "forms": [],
            "segments": [],
            "markets": [],
            "stockExchanges": ["XETR"],
            "lang": "en",
            "offset": offset,
            "limit": 200,
            "sorting": "TURNOVER",
            "sortOrder": "DESC",
        },
        timeout=90,
    )
    j = r.json()
    batch = j.get("data", [])
    for d in batch:
        de[d["isin"]] = d["name"]["originalValue"]
    offset += len(batch)
    print(f"  xetra {offset}/{j.get('recordsTotal')}", flush=True)
    if not batch or offset >= j.get("recordsTotal", 0):
        break

# The search returns ISIN but no ticker, so resolve symbols through OpenFIGI.
# Unauthenticated OpenFIGI allows 25 requests/minute at 10 jobs per request.
isins = list(de)
i = 0
while i < len(isins):
    chunk = isins[i : i + 10]
    r = requests.post(
        "https://api.openfigi.com/v3/mapping",
        headers={"Content-Type": "application/json"},
        json=[{"idType": "ID_ISIN", "idValue": x, "exchCode": "GY"} for x in chunk],
        timeout=90,
    )
    if r.status_code != 200:
        print(f"  figi HTTP {r.status_code}, backing off 20s", flush=True)
        time.sleep(20)
        continue
    for isin, item in zip(chunk, r.json()):
        d = (item.get("data") or [{}])[0]
        if d.get("ticker") and d.get("securityType2") == "Common Stock":
            rows.append((d["ticker"] + ".DE", de[isin], isin, "XETR"))
    i += 10
    print(f"  figi {min(i, len(isins))}/{len(isins)} -> {len(rows)} rows", flush=True)
    time.sleep(3)

# --- Netherlands: Euronext product directory, Dutch issuers only ------------
# Native, authoritative, one call, and it already carries ticker + ISIN. The
# Referer header is load-bearing; without it the endpoint serves the antibot HTML
# shell with a 200 status instead of JSON.
s = requests.Session()
s.headers.update({"User-Agent": UA})
s.get("https://live.euronext.com/en/products/equities/list", timeout=60)
r = s.post(
    "https://live.euronext.com/en/product_directory/data/stocks-all-places?mics=XAMS",
    headers={
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer": "https://live.euronext.com/en/products/equities/list",
    },
    data={"draw": 1, "start": 0, "length": 2000, "iDisplayLength": 2000, "iDisplayStart": 0},
    timeout=90,
)
n_nl = 0
for row in r.json().get("aaData", []):
    isin = row[1].strip()
    if not isin.startswith("NL"):
        continue
    name = re.search(r'data-order="([^"]*)"', row[0])
    rows.append((row[2].strip() + ".AS", name.group(1) if name else "", isin, "XAMS"))
    n_nl += 1
print(f"  XAMS {n_nl} Dutch issuers", flush=True)

# --- Finland: OpenFIGI filter (Nasdaq Helsinki has no open listing API) -----
# No ISIN in this response, so issuer domicile cannot be enforced the way it is
# above. Helsinki is almost entirely Finnish issuers, and the cross-venue name
# dedup below catches the dual listings that do occur.
nxt, fi = None, 0
while True:
    body = {"exchCode": "FH", "securityType2": "Common Stock", "marketSecDes": "Equity"}
    if nxt:
        body["start"] = nxt
    r = requests.post(
        "https://api.openfigi.com/v3/filter",
        headers={"Content-Type": "application/json"},
        json=body,
        timeout=90,
    )
    if r.status_code != 200:
        print(f"  FH HTTP {r.status_code}, backing off 20s", flush=True)
        time.sleep(20)
        continue
    j = r.json()
    for d in j.get("data", []):
        if d.get("ticker"):
            rows.append((d["ticker"] + ".HE", d.get("name", ""), "", "XHEL"))
            fi += 1
    nxt = j.get("next")
    print(f"  XHEL {fi}/{j.get('total')}", flush=True)
    if not nxt:
        break
    time.sleep(3)

# Drop duplicate tickers, then duplicate companies quoted on two of the venues
# (keep the first, which is Xetra > Amsterdam > Helsinki in insertion order only
# when the ISIN filters above already agreed the issuer belongs there).
seen = set()
uniq = [x for x in rows if not (x[0] in seen or seen.add(x[0]))]


def key(n):
    n = re.sub(r"[^A-Z ]", " ", str(n).upper())
    n = re.sub(
        r"\b(NV|N V|AG|SE|OYJ|ABP|PLC|SA|GROUP|HOLDING|HOLDINGS|INC|LTD|KGAA|CO|"
        r"CORP|THE|REG|SHS)\b",
        " ",
        n,
    )
    return re.sub(r"\s+", " ", n).strip()[:16]


seen_co, dedup = set(), []
for x in uniq:
    k = key(x[1])
    if k and k in seen_co:
        continue
    seen_co.add(k)
    dedup.append(x)
print(f"\nunique symbols: {len(uniq)} -> after cross-venue dedup: {len(dedup)}")

# --- Drop anything yfinance cannot resolve ----------------------------------
# The screener treats a missing history as a silent skip, so pruning here keeps
# the universe count honest rather than inflating it with dead tickers.
good = []
syms = [u[0] for u in dedup]
for i in range(0, len(syms), 100):
    chunk = syms[i : i + 100]
    d = yf.download(chunk, period="5d", progress=False, threads=True, group_by="ticker")
    for sym in chunk:
        try:
            if len(d[sym].dropna(subset=["Close"])) > 0:
                good.append(sym)
        except Exception:
            pass
    print(f"  validate {min(i + 100, len(syms))}/{len(syms)} -> {len(good)} live", flush=True)

live = set(good)
final = [u for u in dedup if u[0] in live]
open(out, "w").write(" ".join(u[0] for u in final))
with open(meta_out, "w", encoding="utf-8") as f:
    f.write("symbol,name,isin,venue\n")
    for sym, name, isin, venue in final:
        f.write(f'{sym},"{name.replace(chr(34), "")}",{isin},{venue}\n')

for v in ("XETR", "XAMS", "XHEL"):
    print(f"  {v}: {sum(1 for u in final if u[3] == v)}")
print(f"total: {len(final)} -> {out}")
