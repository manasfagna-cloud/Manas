---
name: india-scanner
description: >-
  Chart Scanner for Indian stocks. Builds an NSE universe (Nifty 50/100/200/500,
  Midcap 150, Smallcap 250 or every EQ-series stock), then scans daily closes
  for 20-day breakouts, bull flags, 20-day-average reclaims and RSI oversold
  bounces, or scans the morning for opening-range breakouts on 5-minute bars,
  all in IST with the NSE holiday calendar. Free price bars from TradingView (Moneycontrol
  as the backup) for .NS and .BO symbols. Use when the user says "scan the market", "what's breaking out on
  NSE", "find setups in the Nifty 500", "ORB scan", "anything breaking its
  opening range", or wants a watchlist for /india-entry.
argument-hint: "[daily|orb|universe] [--index nifty100]"
---

# india-scanner

Finds charts that match a rule. A match is a chart to look at, not a stock to
buy. Nothing here places an order: you trade, if at all, in your broker's app.

`${CLAUDE_SKILL_DIR}` is this skill's folder.

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe                  # Nifty 500 -> trader-india/universe.txt
python3 "${CLAUDE_SKILL_DIR}/scan.py" universe --index nifty100
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                     # after 15:30 or before 09:15 IST
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols RELIANCE,TCS,INFY
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb                       # after 09:35 IST
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --at 10:00
```

## Symbols

`RELIANCE` means NSE (`RELIANCE.NS`). `NSE:TCS`, `BSE:RELIANCE`, `RELIANCE.BO`
and a six-digit BSE code (`500325`) also work. `M&M` and `BAJAJ-AUTO` keep their
`&` and `-`. Output shows `NSE:RELIANCE`.

## Files

| file | what |
| --- | --- |
| `trader-india/universe.txt` | `SYMBOL.NS|Name`, one a line |
| `trader-india/watchlist.json` | the last scan's hits, for `/india-entry watchlist` |
| `trader-india/holidays.json` | optional: next year's NSE holidays when NSE publishes them |

## Market hours

Normal market 09:15 to 15:30 IST, Monday to Friday, no daylight saving. Pre-open
(09:00 to 09:15) and Muhurat trading are not scanned. The NSE 2026 trading
holidays are built in: Jan 26, Mar 3, Mar 26, Mar 31, Apr 3, Apr 14, May 1,
May 28, Jun 26, Sep 14, Oct 2, Oct 20, Nov 10, Nov 24, Dec 25. Exchanges publish
the next year's list in December. Until then the tools say the year is
unknown. Add the list yourself:

```json
{"years": [2027], "holidays": {"2027-01-26": "Republic Day"}, "special_sessions": {}}
```

## Steps

1. Before the open, or after the close, run `daily`. Report the hits per setup in
   one line each.
2. After 09:35 IST run `orb` (or `--at` a later time), then hand the hits to
   `/india-entry watchlist`.
3. Say the data is free, delayed and unofficial. Say a scan is not advice.
   SEBI's study of FY23 found that about 7 in 10 individual intraday traders in
   the equity cash segment lost money.

## Data and speed

Bars come from TradingView's chart feed (the one its own charts use, not logged
in) over one connection, one symbol after another. A stock TradingView will not
give, or every stock if TradingView is unreachable, comes from Moneycontrol's
chart feed instead, 0.4 seconds apart (`--pause`); then a Nifty 500 scan takes
3 to 4 minutes. The report says which source the bars came from. For a quick
ORB check in the morning, prefer `--index nifty100` or a short watchlist. Both
feeds are free, unofficial and undocumented: if one refuses or changes, the scan
says so. Saved files for `--offline` can be chart JSON from earlier runs or a raw
`{"s": "ok", "t": [...], ...}` answer.
