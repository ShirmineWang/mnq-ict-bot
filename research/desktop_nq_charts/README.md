# Desktop NQ screenshots (238+ images) + strategy backtest — analysis

Source: the user's local folder `~/Documents/desktop-bin/NQ` on their Mac — a personal
trading-journal/chart-markup archive, spanning **2024-03 to 2025-05**, separate from
the Notion "NQ Entries" page analyzed in `../notion_nq_entries/`.

## Relationship to `../notion_nq_entries/`

Answering the open question left in that README: these are **two different,
overlapping artifacts from the same trading practice**, not duplicates.

- This folder (`screenshots/`) is the user's **raw working folder**: 236 loose
  screenshots in the root (filenames like `24.3.26.10.png` or
  `Screenshot 2024-04-22 at 10.53.21 PM.png`), plus two hand-curated subfolders:
  - `screenshots/NQ回测/` — 4 self-labeled categories (`第一种情况` / `第二种情况` /
    `第三种情况` / `第四种情况震荡`, 32 images total) — the user's own taxonomy of
    setup types, with the 4th ("震荡" / choppy) explicitly marked as a no-trade
    condition.
  - `screenshots/NQ好的入场/` — 13 images, a curated "good entries" highlight reel
    (includes one explicitly labeled `3pm-entry`, i.e. the PM killzone).
- The Notion page (114 entries) looks like a **later, more disciplined journal**:
  every entry logged with a session-shape label, scraped from a page the user
  actively maintains. This folder is earlier/messier and includes some entries with
  the user's own handwritten Chinese annotations (trade rationale + "what I'd do
  differently"), which the Notion entries apparently don't carry.
- Both are the **same underlying strategy** (confirmed independently): sweep of a
  prior high/low → MSS → FVG forms in the displacement leg → entry on retracement
  into the FVG → target the opposite liquidity. Time windows, FVG/CE markup colors,
  and the "some sessions are too choppy to trade" filter all match across both
  sources.

## ⚠️ Correction (found on independent re-verification — read this before the "highlights" below)

A second (cloud) session pulled this project and actually *ran* the code to verify
the v3.3 "current best" numbers below, rather than taking the write-up on faith.
They don't reproduce: `run_backtest`'s `session_start`/`session_end` params, when
narrowed to a 1-hour Silver Bullet window, were also narrowing the swing/sweep/MSS
*detection* context itself (not just filtering which signals count) — starving
detection of the pre-window structure it needs and badly undercounting real
signals. Separately, the "ICT Daily Bias" filter credited below as the single
biggest improvement was never actually wired into the pipeline — `trend.py`
defines `compute_ict_daily_bias` (the real previous-day-range version) but nothing
ever calls it; the filter that *was* wired in (`require_discount_premium`, using
the current trade's own swept-leg range) is a different, weaker mechanism.

Both are now fixed in `strategy_backtest/src/backtest.py`. The reconciled,
actually-reproducible numbers are in **STRATEGY.md's "⚠️ 对账修正" section at the
bottom** — short version: the verified baseline (Silver Bullet AM/PM windows,
fib-half-leg target, no daily bias, no fill timeout) is **117 trades / 3.6 years,
45.3% win rate, +20.0R total**, and the real Daily Bias filter *hurts* results
(+20.0R → +5.0R) rather than helping — the opposite of what's claimed below. The
v3.4–v3.6 refinements (hybrid entry, fill-timeout sweep, entry/stop variants) were
all tested under the broken windowing and have **not** been re-verified yet — don't
treat their numbers as reliable until someone reruns them with `killzone_windows`.

## Full write-up: see `strategy_backtest/`

Rather than re-deriving the chart-markup conventions here, the complete analysis —
every concept extracted from these screenshots, mapped to what actually got
implemented and backtested — is in **`strategy_backtest/docs/STRATEGY.md`**. That
document is organized as a changelog (v1 → v3.6), each version stating what was
tried, the exact backtest numbers, and what was kept vs. reverted — **but see the
correction above first; the v3.3+ headline numbers in the "highlights" just below
are the ones that turned out not to reproduce**:

- **Core model**: liquidity sweep → MSS (Market Structure Shift) → FVG forms in the
  displacement leg → retrace-into-FVG entry → stop beyond the sweep → target =
  `entry + 0.5 × (size of the swept leg)` (the one target formula that
  back-tested better than a plain "nearest prior swing" target).
- **Session windows**: strict ICT Silver Bullet discipline — AM 10:00–11:00 and PM
  14:00–15:00 New York time — beats both a wider window and a set of guessed
  "macro" sub-windows.
- **ICT Daily Bias filter**: premium/discount of the *previous trading day's*
  high/low range (long only in discount, short only in premium) — the single
  biggest accuracy improvement found, and it specifically fixed an earlier
  long/short asymmetry (shorts had looked structurally weaker before this filter;
  after it, shorts are the stronger side).
- **Hybrid entry** (retrace-first, MSS-direct-entry fallback after a timeout) raises
  both win rate and trade count over pure "wait for retrace," but per the user's
  explicit preference the shipped/recommended config still uses **pure FVG-retrace
  entry only** (no MSS-direct fallback) — win rate was prioritized over trade
  frequency.
- **Known, logged dead ends** (kept in STRATEGY.md precisely so they aren't
  re-tried): "wait for an in-FVG reaction before entering" (tested, hurt results
  even after fixing a look-ahead bug), CE (50%-gap-midpoint) entry instead of the
  gap edge (worse), tightening the stop to the FVG's first candle (more trades, but
  materially lower win rate), a daily-SMA trend filter (not an ICT concept, dropped),
  and a London (03:00–04:00 NY) killzone add-on (decent volume, but the Daily Bias
  filter actively hurts results there — likely too early for a "previous RTH day"
  reference range to still apply).
- **Data**: MNQ continuous front-month, 1-minute OHLCV, 2023-01 to 2025-12, sourced
  from Databento (`GLBX.MDP3`) after a free Kaggle dataset was caught and discarded
  for having fabricated/wrong prices (cross-checked against one of these very
  screenshots — see STRATEGY.md's "v1" section for the catch).
- **Current best (recommended) config**: FVG-edge entry, stop at the swept price,
  target = entry ± 0.5× swept-leg size, strict AM/PM Silver Bullet windows, ICT
  Daily Bias filter, 30-minute fill timeout → **35 resolved trades over 3.6 years,
  62.9% win rate, +18.5R total**, consistent across 2023/2024/2025 split and across
  both directions. Low trade frequency (~10/year) is the acknowledged tradeoff for
  prioritizing win rate; see STRATEGY.md v3.3–v3.6 for the volume/quality tradeoff
  curve if a higher-frequency variant is wanted later.

## Contents

- `screenshots/` — the full original folder, copied as-is (236 root images +
  `NQ回测/` 4 subfolders + `NQ好的入场/`).
- `strategy_backtest/` — the Python backtest project:
  - `src/` — swing/sweep/MSS/FVG detection, the signal builder, the backtest
    engine, the ICT Daily Bias filter (`trend.py`), and the Databento data loader.
  - `docs/STRATEGY.md` — the full versioned write-up described above.
  - `data/raw/mnq_1min.dbn.zst`, `data/processed/mnq_1min.parquet` — the actual
    historical MNQ 1-minute data used for every backtest number quoted here.
  - `backtests/*.html` — interactive Plotly charts generated during the analysis
    (swing/sweep/MSS verification, and 4 sample winning/losing trades fully
    annotated with entry/stop/target markers). Several are superseded iterations
    (e.g. `trade_AM_win.html` → `trade_AM_win_fixed.html` after a mislabeled
    entry-time bug was caught and fixed) — kept for the debugging trail, not
    because both are "correct."
  - `README.md`, `requirements.txt` — project setup (`pip install -r
    requirements.txt`, Python 3.13; no `.venv` or `.env` included — the Databento
    API key is a local secret and was deliberately not copied here).

## Suggested next step

Cross-reference `metadata.json` in `../notion_nq_entries/` against the screenshot
filenames/timestamps here — if any images overlap (same trading day), that would
pin down the Notion journal as a strict subset/re-curation of this folder rather
than a separate parallel log, confirming the "later, more disciplined journal"
guess above.
