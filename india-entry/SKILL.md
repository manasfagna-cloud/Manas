---
name: india-entry
description: >-
  Entry Timer for NSE/BSE stocks. Watches an opening-range breakout or a close
  above a level bar by bar on 5-minute (or 1-minute) bars in IST, and says the
  exact bar close to get in, never on a wick, never before 09:30 or after 15:00
  IST by default. Use when the user says "when do I get in", "time my entry",
  "has RELIANCE broken its opening range", "watch TCS for a breakout above
  3450", or after /india-scanner finds a setup.
argument-hint: "[symbol] [--setup orb|level --level PRICE]"
---

# india-entry

Says when a setup triggered, and at what price. It does not buy anything. If you
take the trade, you place it yourself in your broker's app.

```bash
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --write      # -> trader-india/entry.json
python3 "${CLAUDE_SKILL_DIR}/entry.py" check TCS --setup level --level 3450
python3 "${CLAUDE_SKILL_DIR}/entry.py" watch RELIANCE --until 15:00
python3 "${CLAUDE_SKILL_DIR}/entry.py" watchlist                   # the scanner's hits
```

## Rules

- Opening range: the 09:15, 09:20 and 09:25 five-minute bars (`--or-minutes 15`).
- Trigger: the first completed bar after the range that closes above the range
  high. The trigger time is the bar's close time: the 09:40 bar closes at 9:45 AM.
- No entries before `no_entries_before` (09:30) or after `no_entries_after`
  (15:00) in `trader-india/config.json`. Brokers square off intraday (MIS)
  positions on their own from about 15:15 to 15:25.
- `--min-volume-x 1.5` also asks the trigger bar for 1.5 times the range's
  average volume.

## Example (synthetic test data, not a real stock)

`check DEMO --offline DEMO.NS.json --now "2026-12-11 09:46"`: range 1,250.00 to
1,262.40. The 09:30 bar wicks to 1,263.10 but closes at 1,261.50, which is not a
trigger. The 09:40 bar closes at 1,266.30, so it TRIGGERED at 9:45 AM at ₹1,266.30.

## Steps

1. Run `check` (or `watch` to follow the bars), then report the status in one line.
2. On a trigger, run `/india-exit` before anything else: the stop comes first.
