---
layout: default
title: "Premarket Watchlist Check"
grand_parent: English
parent: Skill Guides
nav_order: 51
lang_peer: /ja/skills/premarket-watchlist-check/
permalink: /en/skills/premarket-watchlist-check/
generated: true
---

# Premarket Watchlist Check
{: .no_toc }

Run just before the US market opens to review the trader-memory-core watchlist (IDEA and ENTRY_READY theses) plus market-wide context. Reports each watchlist name's after-hours and pre-market move, 30-minute pre-market trend, opening momentum once the bell has rung, recent headlines, and a check against the planned entry and stop; flags index heavyweights moving sharply out of hours and gathers general market-moving news (for example a mega-cap leadership change) even when it concerns stocks not on the watchlist. Use when the user asks for a pre-market check, pre-open review, morning watchlist check, or what moved overnight. Report-only; never places orders or gives buy/sell advice.
{: .fs-6 .fw-300 }

<span class="badge badge-free">No API</span>

[Download Skill Package (.skill)](https://github.com/tradermonty/claude-trading-skills/raw/main/skill-packages/premarket-watchlist-check.skill){: .btn .btn-primary .fs-5 .mb-4 .mb-md-0 .mr-2 }
[View Source on GitHub](https://github.com/tradermonty/claude-trading-skills/tree/main/skills/premarket-watchlist-check){: .btn .fs-5 .mb-4 .mb-md-0 }

<details open markdown="block">
  <summary>Table of Contents</summary>
  {: .text-delta }
- TOC
{:toc}
</details>

---

## 1. Overview

Run this check in the last half hour before the US open (about 09:00–09:30 ET), or shortly after
the open for opening momentum. It answers three questions:

1. **What moved the market overnight?** Index ETFs (SPY, QQQ, IWM) out of hours, the largest index
   stocks that moved 2% or more with their headlines, and general market headlines. This catches
   market-wide news from stocks that are not on the watchlist.
2. **What is each watchlist name doing?** After-hours move, pre-market move against the previous
   close, pre-market high/low, 30-minute trend, and — once the session has started — opening range,
   gap holding or filled, and opening relative volume.
3. **Does the plan still hold?** Distance from the planned entry and stop recorded in the thesis,
   with flags for a stop already hit, a price too far above entry to chase, an oversized stop, a large
   gap, and news.

`scripts/premarket_check.py` gathers and measures. Claude then judges which news matters and writes
the brief. Nothing here recommends buying, selling or sizing; trade decisions stay with the trader
and the `pre-trade-discipline-gate` skill.

---

## 2. When to Use

- The user asks for a pre-market check, pre-open review, or morning watchlist check.
- The user asks what moved overnight or in pre-market for the watchlist.
- Before any planned entry on a trading day, after the weekend screen has put names on the watchlist.
- Shortly after 09:30 ET to see opening momentum on the watchlist.

---

## 3. Prerequisites

- Python 3.9+ with `yfinance` and `PyYAML` (`requirements.txt`). No API key.
- A trader-memory-core thesis directory. Watchlist = theses with status `IDEA` or `ENTRY_READY`.
  Record the planned entry in `entry.target_price` and the stop in `exit.stop_loss` so the plan check
  can run.
- Optional: the latest `exposure-coach` JSON and `drawdown-circuit-breaker` JSON, to show the gates.
- WebSearch, for the market-news step.

---

## 4. Quick Start

```bash
python3 skills/premarket-watchlist-check/scripts/premarket_check.py \
  --state-dir state/theses \
  --exposure-json reports/exposure_posture_<latest>.json \
  --circuit-breaker-json reports/circuit_breaker_decision_<latest>.json \
  --max-stop-pct 6 \
  --output-dir reports/
```

---

## 5. Workflow

### Step 1 — Refresh the gates (recommended)

If the latest market check is older than the last close, rerun the `market-regime-daily` workflow
(`market-breadth-analyzer`, `uptrend-analyzer`, `exposure-coach`) and
`drawdown-circuit-breaker`. Pass both JSON files to the script in Step 2. If either blocks new
entries, still run the check (it is useful for review), and state in the brief that new entries are
not allowed today.

### Step 2 — Run the check

```bash
python3 skills/premarket-watchlist-check/scripts/premarket_check.py \
  --state-dir state/theses \
  --exposure-json reports/exposure_posture_<latest>.json \
  --circuit-breaker-json reports/circuit_breaker_decision_<latest>.json \
  --max-stop-pct 6 \
  --output-dir reports/
```

Useful options:

| Option | Default | Use |
|---|---|---|
| `--tickers T ...` | none | Extra tickers not in the journal |
| `--max-chase-pct` | 3.0 | Flag `ABOVE_ENTRY_CHASE` when price is this far above entry |
| `--max-stop-pct` | off | Flag `STOP_TOO_WIDE` when the stop is further below entry than this; set from the trader's risk rules |
| `--mover-threshold` | 2.0 | Heavyweight move (%) that counts as market-moving |
| `--heavyweights T ...` | 12 largest S&P 500 names | Stocks scanned for market-moving moves |
| `--market-queries Q ...` | "stock market", "Federal Reserve", "S&P 500" | General headline searches |
| `--news-hours` | 24 | Headline window |
| `--as-of` | now (ET) | Replay a past time; prices replay, headlines do not (Yahoo serves current news) |
| `--fixture` | none | Offline JSON data for tests and replays |

Outputs `reports/premarket_watchlist_check_<YYYY-MM-DD_HHMM>.json` and `.md`.

### Step 3 — Triage market-moving news

Read `references/news-triage.md`. Then:

1. Read the report's heavyweight movers and market headlines.
2. Run WebSearch for overnight developments the feed can miss: "stock futures today",
   "premarket movers today", and "<TICKER> news today" for each flagged heavyweight mover. Prefer
   Tier 1–2 sources from the triage reference.
3. Keep only items that can move the index or a sector: policy and macro data, mega-cap corporate
   events (CEO changes, guidance, regulatory action, large M&A), geopolitical shocks.
4. Rank them with the impact rubric in the triage reference and note which watchlist names or
   sectors each one touches.

### Step 4 — Review each watchlist name

For each name, in flag order:

- `BELOW_STOP`: the price is at or below the planned stop; the setup as written has failed.
- `ABOVE_ENTRY_CHASE`: the price has run past the planned entry by more than the chase limit.
- `STOP_TOO_WIDE`: the planned stop is further away than the trader's rule allows.
- `LARGE_GAP`: a gap of 3% or more; read the news before anything else.
- `NEWS`: read the headlines and say whether they touch the thesis (catalyst, guidance, downgrade,
  offering, legal) or are noise.
- `NO_PLAN_LEVELS`: no entry or stop recorded; the plan check could not run.

Describe momentum plainly: pre-market trend (up / down / flat over 30 minutes), price versus VWAP,
and after the open the range status (above / inside / below the first 15 minutes) and whether the gap
is holding or filled. Never turn a flag into a buy or sell instruction.

### Step 5 — Write the brief

Save `reports/premarket_brief_<YYYY-MM-DD>.md` with:

1. **Gates:** new entries allowed or not, and why.
2. **Market-moving news:** ranked list, each with source, time, impact and what it touches.
3. **Market tone:** index ETFs out of hours and at the open.
4. **Watchlist:** one line per name — move, momentum, flags, and news relevance.
5. **Questions for the trader:** for example "AAA gapped 4% above entry — does the plan allow a
   late entry?"
6. The script's disclaimer.

---

## 6. Resources

**References:**

- `skills/premarket-watchlist-check/references/metrics.md`
- `skills/premarket-watchlist-check/references/news-triage.md`

**Scripts:**

- `skills/premarket-watchlist-check/scripts/premarket_check.py`
