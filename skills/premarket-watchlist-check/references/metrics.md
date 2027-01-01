# Metrics and data notes

All times are US Eastern (America/New_York). The script uses 5-minute bars with extended hours.
A bar counts only once it is complete (its start + 5 minutes is at or before the check time).

## Sessions

| Segment | ET window |
|---|---|
| Pre-market | 04:00–09:30 |
| Regular | 09:30–16:00 |
| After hours | 16:00–20:00 |

`session_state` comes from the clock only (`weekend`, `before_premarket`, `premarket`, `regular`,
`after_hours`, `closed`). Exchange holidays are not known in advance; a holiday shows up as the
notes `no_premarket_data` and, after 09:35, `no_regular_session_today`.

## Previous session

The previous session is the latest day before today with regular-session bars, so weekends and
holidays are skipped. `prev_close` is the close of its last regular bar (15:55–16:00). This can differ
by a few cents from the official closing auction price.

## After hours (`after_hours`)

- `last`: last after-hours trade of the previous session.
- `change_pct`: versus `prev_close`.

## Pre-market (`premarket`)

- `last`, `high`, `low`: from today's pre-market bars.
- `change_pct`: `last` versus `prev_close` (the pre-market gap).
- `change_30m_pct`, `trend_30m`: `last` versus the close 30 minutes earlier. `up` at +0.25% or
  more, `down` at −0.25% or less, otherwise `flat`.
- `volume`, `volume_pct_of_avg_day`, `vwap`, `vs_vwap`: need volume. **Yahoo Finance reports zero
  volume for extended-hours bars**, so with live Yahoo data these are usually `null`. They work with
  data sources that report it.

## Opening (`opening`), once at least one regular bar is complete

- `open`, `gap_pct`: first regular bar's open, and its gap versus `prev_close`.
- `or5_high/low`, `or15_high/low`: first 5 and first 15 minutes' range (`or15_complete` is false
  until three bars exist).
- `change_since_open_pct`, `trend`: last versus open, same ±0.25% rule.
- `range_status`: `forming` (still inside the first 15 minutes), `above_or15_high`,
  `inside_or15`, `below_or15_low`.
- `gap_status`: `holding_gap`, `gap_filled` (price has traded back to `prev_close`), `no_gap`.
- `vs_vwap`: last versus the session VWAP.
- `rel_volume_15m`: first 15 minutes' volume versus the average first 15 minutes of up to five
  previous sessions.

## Plan check (`plan`)

Uses the thesis's `entry.target_price` and `exit.stop_loss`, and the latest price (opening last,
else pre-market last, else after-hours last, else previous close).

| Flag | Rule |
|---|---|
| `BELOW_STOP` | latest price ≤ stop |
| `ABOVE_ENTRY_CHASE` | latest price more than `--max-chase-pct` above entry |
| `STOP_TOO_WIDE` | (entry − stop) ÷ entry above `--max-stop-pct` |
| `LARGE_GAP` | pre-market or opening gap of 3% or more either way |
| `NEWS` | at least one headline in the window |
| `NO_PLAN_LEVELS` | no entry and no stop recorded |

## Heavyweight movers

For each heavyweight, the move is the opening price versus `prev_close` if the market is open,
else the pre-market change, else the after-hours change. Moves of `--mover-threshold` or more are
listed, largest first, with their headlines.

## News

Headlines come from Yahoo Finance search (one search per ticker and per market query). Only items
published in the last `--news-hours` before the check time are kept, newest first, duplicates
removed. Yahoo serves current headlines only, so a replay with `--as-of` in the past shows few or
none.
