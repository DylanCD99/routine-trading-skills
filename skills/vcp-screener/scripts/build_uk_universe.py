import tempfile
import time
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

OUT_DIR = Path(__file__).resolve().parents[1] / "assets" / "universes"

# UK universe, carrying per-stock stamp duty because it is not uniform.
#
# SDRT is charged on the PURCHASE of shares in UK-incorporated companies at 0.5%,
# which is what kept the LSE out of the EU universe -- it roughly doubles the
# round-trip cost of a $300 position versus Xetra. But two large carve-outs make
# a big slice of the LSE as cheap as Germany:
#   * AIM is a recognised growth market and is fully SDRT-exempt (since 2014).
#   * Companies incorporated outside the UK (Jersey, Guernsey, BVI, Bermuda...)
#     are outside SDRT provided the share register is kept offshore, which is the
#     standard arrangement for their LSE listings.
# Ireland is the trap in the other direction: Irish-incorporated companies carry
# 1% Irish stamp duty, worse than the UK.
#
# The stamp_pct column in the meta CSV is the number that matters when choosing
# between two otherwise equal setups -- 0.0 costs about a third of 0.5.

out = str(OUT_DIR / "uk_universe.txt")
meta_out = str(OUT_DIR / "uk_universe_meta.csv")
XLSX = str(Path(tempfile.gettempdir()) / "lse_instruments.xlsx")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
BASE = "https://docs.londonstockexchange.com/sites/default/files/reports/Instrument%20list_{}.xlsx"

# The LSE now publishes the list at a fixed, unversioned path and indexes it in
# latest.json (what the reports page's download widget reads).
idx = requests.get(
    "https://docs.londonstockexchange.com/reports/instruments/latest.json",
    headers={"User-Agent": UA},
    timeout=30,
).json()
url = next(d["downloadLink"] for d in idx["Data"] if d["reportType"] == "latest-instrument-list")
print(f"instrument list: {url.rsplit('/', 1)[-1]} (published {idx['Data'][0]['publishedDate']})")

# The file is ~8 MB and the CDN drops the connection part-way often enough to
# matter, surfacing as ChunkedEncodingError rather than a bad status code.
for attempt in range(5):
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=180)
        if len(r.content) > 1_000_000:
            break
        print(f"  short read ({len(r.content)} bytes), retrying")
    except requests.exceptions.RequestException as e:
        print(f"  download failed ({type(e).__name__}), retrying")
    time.sleep(5)
else:
    raise SystemExit("could not download the LSE instrument list after 5 attempts")
open(XLSX, "wb").write(r.content)

# Row 8 is the header; rows above it are the report title and instrument count.
d = pd.read_excel(XLSX, sheet_name="1.1 Shares", header=8)
d = d.dropna(subset=["TIDM"])
print(f"  all shares: {len(d)}")

# SFS and "admission to trading only" are specialist segments with no retail
# order book worth screening. Non-sterling lines are foreign secondary listings.
d = d[d["LSE Market"].isin(["MAIN MARKET", "AIM"])]
d = d[d["Trading Currency"].isin(["GBX", "GBP"])]
print(f"  main+aim, sterling: {len(d)}")

# Closed-ended funds are ~300 of the LSE share list and they rank well on a VCP
# screen -- Herald, Polar Capital Tech and Murray International all placed top-12
# on the first run. A base pattern on a closed-end fund is a chart of a NAV
# wrapper, not of a business, so the setup does not mean what Minervini's method
# assumes. Shells and preference/non-voting lines go for the same reason.
DROP_CATEGORIES = {
    "Closed-ended investment funds",
    "Equity shares (shell companies)",
    "Non-equity shares and non-voting equity shares",
    "Debt and debt-like securities",
}
before = len(d)
d = d[~d["FCA Listing Category"].isin(DROP_CATEGORIES)]
# AIM has no FCA listing category at all (it is exchange-regulated, not
# FCA-listed), so the category filter cannot see AIM investment vehicles. Only
# one currently matches, but the pattern costs nothing to keep.
d = d[
    ~d["Issuer Name"]
    .str.upper()
    .str.contains(
        r"INVESTMENT TRUST|\bVCT\b|INVESTMENT COMPANY|CAPITAL TRUST|INCOME TRUST|GROWTH TRUST",
        regex=True,
        na=False,
    )
]
print(f"  after dropping funds/shells/prefs: {len(d)}  (-{before - len(d)})")


# A transaction tax follows the issuer's country of incorporation, not the venue,
# so a Spanish or French issuer bought on the LSE still owes its home FTT. AIM's
# relief only waives UK SDRT -- it cannot reach another country's tax, so the home
# jurisdiction has to be tested before the AIM carve-out.
HOME_FTT = {
    "Ireland": 1.0,
    "France": 0.4,
    "Belgium": 0.35,
    "Spain": 0.2,
    "Italy": 0.1,
    "Switzerland": 0.075,
}


def stamp(row):
    c = str(row["Country of Incorporation"]).strip()
    if c in HOME_FTT:
        return HOME_FTT[c]
    if c == "United Kingdom":
        return 0.0 if row["LSE Market"] == "AIM" else 0.5
    return 0.0  # Jersey, Guernsey, Isle of Man, BVI, Bermuda, Cayman: no FTT


d["stamp_pct"] = d.apply(stamp, axis=1)
# BP and United Utilities carry a trailing dot in their TIDM (BP., UU.); yfinance
# wants the bare root plus .L.
d["symbol"] = d.TIDM.astype(str).str.strip().str.rstrip(".") + ".L"
d = d.drop_duplicates("symbol")
print("  stamp duty split:", d.stamp_pct.value_counts().to_dict())

# --- Drop anything yfinance cannot resolve ----------------------------------
# The screener treats a missing history as a silent skip, so pruning here keeps
# the universe count honest rather than inflating it with dead tickers.
good = []
syms = d.symbol.tolist()
for i in range(0, len(syms), 100):
    chunk = syms[i : i + 100]
    hist = yf.download(chunk, period="5d", progress=False, threads=True, group_by="ticker")
    for sym in chunk:
        try:
            if len(hist[sym].dropna(subset=["Close"])) > 0:
                good.append(sym)
        except Exception:
            pass
    print(f"  validate {min(i + 100, len(syms))}/{len(syms)} -> {len(good)} live", flush=True)

final = d[d.symbol.isin(good)].copy()
open(out, "w").write(" ".join(final.symbol))
# The Dec 2026 instrument list dropped the market-cap column; leave it blank then.
mc = next((c for c in final.columns if "Mkt Cap" in c), None)
final["mktcap_gbpm"] = pd.to_numeric(final[mc], errors="coerce") if mc else float("nan")
final.rename(
    columns={
        "Issuer Name": "name",
        "LSE Market": "market",
        "Country of Incorporation": "country",
        "ICB Super-Sector Name": "sector",
    },
    inplace=True,
)
final[["symbol", "name", "ISIN", "market", "country", "stamp_pct", "sector", "mktcap_gbpm"]].to_csv(
    meta_out, index=False, encoding="utf-8"
)

print("\n  transaction tax bands (% per buy):")
for pct, n in sorted(final.stamp_pct.value_counts().items()):
    print(f"    {pct:>5.3f}%  {n:>4}")
print(f"total: {len(final)} -> {out}")
