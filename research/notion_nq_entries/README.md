# Notion "NQ Entries" page — analysis

Source: https://awesome-tail-e77.notion.site/NQ-Entries-5d4f5f4c08a740a98ce3ee7801aceaf6

This page is the user's personal trade journal of MNQ 1-minute entries, scraped via
Notion's public API (`loadPageChunk` / `getSignedFileUrls`) since the page is
JS-rendered and not readable via a plain HTML fetch.

## Structure found

- Page title: **"NQ Entries"**
- A quote block at the top states the session window: **"9:30 am to 11 am (New York Time)"**
  — i.e. the full AM session (NY open + initial balance), not the narrower classic
  ICT Silver Bullet window (10:00–11:00 NY). This matches the user's note that their
  setup is "not exactly Silver Bullet."
- Below that, entries are grouped under 7 `sub_header` blocks, each labeled with a
  shape notation describing how price moved across the session (down leg = `\`,
  up leg = `/`):

  | label | meaning (session shape) | count |
  |---|---|---|
  | `\` | down only | 20 |
  | `\/` | down then up | 31 |
  | `\/\` | down, up, down | 14 |
  | `/` | up only | 19 |
  | `/\` | up then down | 13 |
  | `/\/` | up, down, up | 9 |
  | `/\/\/\/\/\/\` (messy) | choppy, many swings | 8 |

  Total: **114 toggle entries**, each a numbered toggle ("01", "02", ...) containing
  one TradingView screenshot. (This is a different, smaller set than the ~238-image
  folder on the user's desktop — likely a curated subset or an earlier/parallel
  journal.)

## Chart markup conventions observed (from 7 sampled screenshots, one per category)

- **Solid black horizontal lines**: session/daily reference levels (high/low), used
  as liquidity targets.
- **Dashed/dotted black horizontal lines**: a secondary reference level (e.g. prior
  day level or midnight open) — tracked separately from the solid lines.
- **Blue shaded zone with a dashed purple midline**: a Fair Value Gap (FVG), midline
  = consequent encroachment (CE), i.e. the classic ICT 50%-of-FVG entry trigger.
- **Teal/green shaded zone with a dashed diagonal**: the displacement leg (the
  impulse candle(s) that created the FVG) — just a visual highlight, not a trade
  marker itself.
- **Pink/red shaded zone**: looks like an alternate or secondary FVG / order-block
  zone, sometimes stacked with the blue zone, sometimes used for a second
  entry later in the session.

Mechanically this is standard ICT: liquidity sweep → displacement → FVG forms →
price retraces into the FVG (often to the CE) → entry → target the opposite
session liquidity level. What's non-standard versus textbook Silver Bullet:

1. Entry window is the full 9:30–11:00 NY session, not the 10:00–11:00 sub-window.
2. The user explicitly categorizes setups by the *overall session shape* (how many
   swings / which direction dominates), suggesting multiple entries can happen in
   one session, and the "messy" category is tracked separately — implying those are
   either skipped or handled with different rules.
3. Two colored zones (blue FVG + pink zone) appear together in some charts, meaning
   there may be two distinct retracement/entry types in play, not just one FVG
   model.

## Files

- `metadata.json` — all 114 entries: category shape, entry number, original
  screenshot filename (with capture timestamp — capture times cluster around
  23:00–00:00, consistent with the user screenshotting from China time after a NY
  AM session), and the stable (unsigned) S3 source URL for each image.
- `samples/` — one representative screenshot per shape category, already
  downloaded, for reference without re-scraping Notion.

## Open questions for the user

- Confirm the FVG / CE entry read above is correct, and what the pink zone
  specifically represents (second FVG? order block? different timeframe?).
- What happens on "messy" sessions — skip entirely, or a separate rule set?
- Is there a stop-loss / target rule visible across entries (e.g. always stop
  beyond the sweep wick, target opposite liquidity) that should be confirmed from
  more samples?
- How does this 114-entry Notion journal relate to the ~238-image desktop folder —
  same strategy, different time range, or different strategy variant?
