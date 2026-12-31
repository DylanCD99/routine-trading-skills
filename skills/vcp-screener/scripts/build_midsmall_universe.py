import re
from pathlib import Path

import requests

OUT_DIR = Path(__file__).resolve().parents[1] / "assets" / "universes"

out = str(OUT_DIR / "midsmall_universe.txt")
pages = {
    "sp400": "https://en.wikipedia.org/wiki/List_of_S%26P_400_companies",
    "sp600": "https://en.wikipedia.org/wiki/List_of_S%26P_600_companies",
}

tickers = []
for name, url in pages.items():
    html = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60).text
    m = re.search(r'id="constituents".*?</table>', html, re.S)
    table = m.group(0) if m else ""
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table, re.S)
    found = []
    for row in rows:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        if not cells:
            continue
        first = cells[0]
        a = re.search(r"<a[^>]*>([^<]+)</a>", first)
        sym = (a.group(1) if a else re.sub(r"<[^>]+>", "", first)).strip()
        if re.fullmatch(r"[A-Z][A-Z.\-]{0,6}", sym):
            found.append(sym)
    print(name, len(found), found[:5])
    tickers += found

seen = set()
uniq = [t for t in tickers if not (t in seen or seen.add(t))]
open(out, "w").write(" ".join(uniq))
print("total unique:", len(uniq), "->", out)
