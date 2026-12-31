# Local patches

This is a fork of [tradermonty/claude-trading-skills](https://github.com/tradermonty/claude-trading-skills).
Everything here is upstream's except the six files below.

Keeping the list short is deliberate — the fewer files that differ, the less there is to
resolve on `git merge upstream/main`.

## What differs from upstream

| File | Why |
|---|---|
| `skills/canslim-screener/scripts/fmp_client.py` | yfinance fallback (quote, history, income statement, profile, institutional) |
| `skills/ftd-detector/scripts/fmp_client.py` | yfinance fallback (quote, history) |
| `skills/vcp-screener/scripts/fmp_client.py` | yfinance fallback + batch prefetch |
| `skills/vcp-screener/scripts/report_generator.py` | `_unit`/`_px` — price formatting in the quote currency. yfinance returns `.L` names in **pence**, so a bare `$` prefix reports London prices ~100x wrong |
| `skills/vcp-screener/scripts/screen_vcp.py` | `build_usd_factors` — USD turnover floors, so the non-US universes aren't screened against a share-count threshold that means nothing across currencies |
| `skills/macro-regime-detector/scripts/calculators/utils.py` | NaN guard: `close == 0` misses `float('nan')`, which passes through as a valid close |
| `skills/earnings-trade-analyzer/scripts/fmp_client.py` | yfinance fallback incl. `_yf_profile` and `_YF_EXCHANGE_MAP`. Without the exchange map, yfinance returns `NYQ`/`PCX`/`ASE`/`BTS` where the filter expects `NYSE`/`NYSEArca`/`AMEX`/`BATS`, and **every US name is silently dropped** |
| `skills/earnings-trade-analyzer/scripts/analyze_earnings_trades.py` | the "Filter funnel" diagnostic — prints which filter cut the candidates, so a zero-candidate run is legible instead of mysterious |
| `skills/pead-screener/scripts/fmp_client.py` | yfinance fallback |
| `skills/pead-screener/scripts/screen_pead.py` | fallback wiring |

The FMP free tier returns 402/403 on the endpoints these screeners need, which is what the
yfinance fallbacks are for. FMP stays the primary path on purpose — the fallback only engages
when FMP declines.

## Keyless fallbacks for plan-restricted endpoints (added 2026-12-31)

Some `/stable` endpoints return **402 Restricted Endpoint** below FMP's higher plans. Probed
live on this repo's key: `company-screener`, `sp500-constituent`, `economic-calendar`,
`institutional-ownership/*`, `etf/holdings`, `commitment-of-traders-*` and `profile-bulk`.
Prices, quotes, profiles, fundamentals, dividends, earnings calendar and treasury rates work.

Three of those now fall back to free sources:

| FMP endpoint | Fallback | Used by |
|---|---|---|
| `company-screener` | Yahoo `yf.screen` | dividend-growth-pullback, value-dividend, downtrend-duration, pair-trade, stockbee-20pct, stockbee-exhaustion-hammer, stockbee-momentum-burst |
| `economic-calendar` | Yahoo `yf.Calendars` | economic-calendar-fetcher |
| `sp500-constituent` | Wikipedia "List of S&P 500 companies" | vcp-screener, parabolic-short-trade-planner |

The logic lives in **one fork-owned file**, `local-patches/_free_fallbacks.py`, vendored
byte-identical to `skills/<skill>/scripts/_free_fallbacks.py`. Edit the canonical file, then:

```bash
python3 local-patches/vendor_free_fallbacks.py          # rewrite the copies
python3 local-patches/vendor_free_fallbacks.py --check  # drift gate (also run by the tests)
```

New files never conflict on `git merge upstream/main`. What can conflict is the small hook in
each caller, every one marked `# LOCAL PATCH`: an import block plus a two-to-four-line
`if not data: data = <fallback>(params)` right after the FMP call. To find them all:

```bash
grep -rn "LOCAL PATCH" skills/*/scripts --include=*.py
```

Upstream test files touched: two, each to patch the new fallback out of an "everything fails"
test (`downtrend-duration-analyzer/.../test_fetch_stock_list.py`,
`economic-calendar-fetcher/.../test_get_economic_calendar.py`). Wiring tests are fork-only, in
`tests/test_local_free_fallbacks.py` per skill; adapter tests are in
`scripts/tests/test_free_fallbacks.py`.

What the fallbacks do **not** reproduce:

- **Yahoo screener:** US-listed NASDAQ/NYSE/AMEX common stock only (no OTC, no ETFs); `beta`
  and `industry` are null; volume filters use the last session's volume. If any page fails the
  whole call returns `[]`, because a partial universe would silently bias a screen.
- **Yahoo economic calendar:** no impact rating (`impact` is null) and estimates are often
  missing; currency is inferred from the country.
- **Wikipedia S&P 500:** GICS sectors as Wikipedia lists them; rejected if under 450 rows.
- **Not covered at all:** COT data, 13F institutional-ownership history (so
  institutional-flow-tracker still needs a higher FMP plan), and full ETF holdings
  (theme-detector keeps its built-in stock lists).

`.skill` packages are not rebuilt for these, same as the earlier patches; `sync_plugin.sh`
is how they reach the installed plugin.

## Keeping up with upstream

```bash
git fetch upstream
git merge upstream/main
```

Conflicts should only ever appear in the files in the first table, or at a `# LOCAL PATCH`
hook from the keyless-fallbacks section.

## Note on the old `~/.claude/skill-patches` snapshot

That directory held 16 files, but it was a snapshot of the installed plugin rather than a set
of deltas, and it was **not a complete inventory**. Two lessons, both learned the hard way:

**It was partly stale.** Ten of its sixteen files were *older* than current upstream and would
have reverted real work if committed — upstream had since added `encoding="utf-8"` on report
writes, a more complete yfinance fallback in `market-top-detector`, `theme_match_score` ranking
in `theme-detector`, a futures position subsystem in `thesis_store.py`, and a field-name fix in
`thesis_ingest.py` (it was reading `status`/`stop_loss`, which never exist in a real PEAD
record, leaving every stop unset).

**It was also incomplete.** `earnings-trade-analyzer` and `pead-screener` carried local patches
that were never mirrored into it — including a funnel diagnostic added the same day. Syncing
upstream over the plugin on the assumption that those 16 files were the whole patch set
destroyed them. They were recovered from the pre-sync backup.

So: the authoritative inventory is **the installed plugin diffed against upstream**, never a
side copy. And judge staleness by diffing, not by file mtime — the mtime records when a file
was patched, not which upstream commit it descends from.

## Reconciliation — done 2026-08-14

Both `earnings-trade-analyzer` and `pead-screener` `fmp_client.py` forked from upstream
`634b364` (2026-06-14). Reconciling them turned out to be small:

- **pead-screener** — upstream has not touched that file since `634b364`. Its base *is*
  current upstream. Nothing to do.
- **earnings-trade-analyzer** — exactly one upstream commit diverged, `9a4edc3`, a four-line
  auth fix: FMP's v3 API authenticates via the `apikey` **query parameter**, not an HTTP
  header. A header is silently ignored, so every FMP call returned 401/403 and fell through to
  yfinance. Ported.

That bug mattered more than its size suggests. The fallback masked it completely — the screener
worked, just never via FMP. It would also have survived a paid upgrade, which defeats the point
of keeping FMP as the primary path.

Four files are now **pure supersets** of upstream HEAD — additions only, zero deletions:
both `earnings-trade-analyzer` files, `pead-screener/fmp_client.py`, and
`ftd-detector/fmp_client.py`.

The other six carry deletions, and that is expected rather than a warning sign. A fallback has
to *hook into* the existing code path, so lines get replaced, not just added — `vcp-screener/
fmp_client.py` is +219/−49 because the FMP-then-yfinance ordering restructures the request
path, and `macro-regime-detector/calculators/utils.py` is +2/−1 because the NaN guard replaces
the `close == 0` test rather than sitting beside it.

### How this was worked out

Find the base by diffing the local file against every historical upstream version of it and
taking the closest match:

```bash
for c in $(git log --format=%H upstream/main -- "$FILE"); do
  git show "$c:$FILE" > /tmp/base.py
  echo "$(git diff --no-index --numstat /tmp/base.py "$FILE" | awk '{print $1+$2}') $c"
done | sort -n | head -1
```

Then `git log <base>..upstream/main -- "$FILE"` lists exactly what has to be ported — usually a
much shorter list than the raw diff against HEAD suggests.

Do **not** use "zero deletions" as the pass condition. It holds for a bolt-on patch but not for
one that hooks into an existing path, and six of these legitimately delete lines. The check that
actually matters is whether any upstream *behaviour* is gone, which means reading the deleted
lines. Counting them tells you nothing on its own — that assumption is what caused
`skill-patches` to look healthy while it was quietly reverting upstream work.
