---
name: india-paper
description: >-
  Paper Trader for NSE stocks and single Nifty option lots. Practice trades on
  real prices with charges and spread, never real money. Stamps the decision
  time itself and fills from the next 1-minute bar, checks stops before
  targets, shares one account and one hard daily loss limit across stocks and
  options, protects the day's profit after the target, and keeps a score for
  each setup. Use when the user says "paper trade", "practice trade", "how is
  the paper account doing", or wants to test a setup before using money.
argument-hint: "[checklist|open|check|close|show] [symbol]"
---

# india-paper

```bash
python3 "${CLAUDE_SKILL_DIR}/paper.py" open RELIANCE --price 1235 --stop 1225 --target 1255 --setup orb15 --why "one sentence" --path "holds above 1230, then steps up" --prove-by 11:30
python3 "${CLAUDE_SKILL_DIR}/paper.py" open NIFTY261229P25200 --price 28 --stop 21.5 --target 45 --setup breakdown --why "one sentence" --path "keeps making lower highs" --prove-by 11:30
python3 "${CLAUDE_SKILL_DIR}/paper.py" check             # fill, close and score from the latest bars
python3 "${CLAUDE_SKILL_DIR}/paper.py" close 3           # out at the next bar
python3 "${CLAUDE_SKILL_DIR}/paper.py" show
python3 "${CLAUDE_SKILL_DIR}/paper.py" lesson "what this trade taught"
```

The book is `paper.json` in `trader-india` in the user's home folder (`--dir`
changes it). Limits come from `config.json` there.

`--trigger` arms a breakout: the trade starts only if the price goes through
`--price` before 14:25 (or before `--prove-by`, if that is earlier).

## Checklist before a trade

With `"require_checklist": true` in `config.json`, `open` refuses a trade until this is answered:

```bash
python3 "${CLAUDE_SKILL_DIR}/paper.py" checklist RELIANCE --way up --world "US up, Asia flat" --mood mixed --news "no news found today" --moved 0.3 --usual-range 1.6 --tested unproven --evidence "where the test result is"
```

- Look each answer up; never guess. `--tested` must match a written test result.
- Refused: a trade against the market's mood, a "stay flat" trade when the mood is not
  mixed, an idea that failed its tests.
- Warned, not refused: a price that has already moved 60% of a usual day's range that
  way. Say so to the user before opening the trade.
- `unproven` (not tested, or no clear result) may risk a quarter of the usual limit.
- One checklist is good for one trade in that symbol and direction, for 10 minutes.

## Rules it enforces

- **No plan, no trade.** Every trade needs a stop, a target at least 1.5 times as
  far away as the stop, the expected path (`--path`) and a time (`--prove-by`).
  If the trade is not in profit at that time, it is closed.
- `--price` is the live price you see. It sizes the trade; it is never the fill.
- A stock trade may lose the per-trade limit, charges included. An option trade
  is one lot, bought, never sold first, with its stop on the option's price.
- For the daily limit an option counts for its **whole price**, because a gap can
  jump over a stop. With a 2,000 rupee limit one lot must cost less than that.
- No new trade before 09:30 or after 15:00, none on expiry day, out at 15:10.
- 5% below the account's best balance, the risk per trade is halved. At 10% below,
  no new trades until the plan is reviewed.
- Once the day's target is made, stop. `--great` allows an exceptional setup that
  risks at most half of the day's profit.

## Steps

1. Read `lessons.md` and `show` first. No clear setup means no trade.
2. Get a live price. The free chart feed is about 15 minutes late, so fills and
   stops show up late too. Run `check` again later; do not guess the result.
3. After each closed trade write one lesson. Judge a setup only on many trades.
4. Say plainly that it is paper and not advice. Fills are estimates: real spreads
   and fast markets are worse.
