---
name: india-exit
description: >-
  Exit Planner for NSE/BSE intraday trades. Sets the stop (opening-range
  midpoint or low, a percent, an ATR multiple or your price) and the target in
  R before entry, rounded to NSE's tick size for the price, plus a flat-by time
  (15:10 IST) ahead of the broker's intraday square-off. Use when the user says
  "where do I put my stop", "plan my exit", "set a target", "what's 2R", or
  right after /india-entry triggers.
argument-hint: "[--stop or-mid|or-low|pct:X|atr:K|price:X] [--target 2R]"
---

# india-exit

Turns an entry into a plan: stop, target, risk a share, flat-by time. Written to
`trader-india/plan.json` for `/india-replay`, `/india-risk` and
`/india-alerts`. It never places an order.

```bash
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --write                     # or-mid stop, 2R target
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --stop atr:1.5 --target 1.5R --write
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1266.30 --or-high 1262.40 --or-low 1250.00
python3 "${CLAUDE_SKILL_DIR}/exit.py" show
```

## Tick sizes

NSE cash-market tick by price band (from 15 April 2025):

| price | tick |
| --- | --- |
| under ₹250 | 0.01 |
| ₹250 to ₹1,000 | 0.05 |
| ₹1,000 to ₹5,000 | 0.10 |
| ₹5,000 to ₹10,000 | 0.50 |
| ₹10,000 to ₹20,000 | 1.00 |
| above ₹20,000 | 5.00 |

A stop rounds down to the tick, and a target rounds to the nearest tick. A
`price:` level that is off the grid is refused, and the nearest valid prices are
suggested. NSE resets each stock's tick monthly from a past close, so use
`--tick 0.05` when your broker shows a different tick.

## Example (synthetic data)

Entry ₹1,266.30. The or-mid stop is (1,262.40 + 1,250.00) / 2 = ₹1,256.20. A 1R
target is ₹1,276.40. Risk ₹10.10 a share. Flat by 15:10 IST.

## Steps

1. Run `plan --write` and read the stop, target, risk and flat-by back to the user.
2. Next run `/india-replay` to see the odds, and `/india-risk` to size and check
   the trade. A stop is a plan, not a guarantee: a gap or a circuit freeze can
   fill far past it.
