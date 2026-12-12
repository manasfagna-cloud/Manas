---
name: india-replay
description: >-
  Replay (a time machine for NSE/BSE trades). Before you risk a rupee, replays
  the planned intraday trade 10,000 times from the stock's own last 60 days of
  5-minute bars (75 bars a session, 09:15 to 15:30 IST) and runs the same rule
  on every past session. Gives the odds of the target before the stop, average
  R, how much the intraday charges cost in R, and a plain verdict. Use when the
  user says "replay this trade", "what are the odds", "backtest my plan",
  "would this have worked", or after /india-exit writes a plan.
argument-hint: "[--until 15:10] [--seed 19]"
---

# india-replay

```bash
python3 "${CLAUDE_SKILL_DIR}/replay.py" run --until 15:10 --write   # trader-india/plan.json -> replay.json
python3 "${CLAUDE_SKILL_DIR}/replay.py" chart --from                # ASCII fan chart
python3 "${CLAUDE_SKILL_DIR}/replay.py" run --symbol RELIANCE --date 2026-12-11 --entry 1266.30 \
    --stop 1256.20 --target 1276.40 --entry-time "9:45 AM"
```

## What it reports

- **Odds:** target first, stop first, neither by `--until`, and green; also average R.
- **History:** the plan's rule on each past full session (short sessions and
  special sessions are left out), with the stop on the tick grid.
- **Charges:** the round trip's estimated statutory charges at the entry price,
  as rupees per ₹1,00,000 and as a share of the risk (R). A tight stop makes the
  costs a big share of R.
- **Verdict:** compares the target's share with the break-even share at the
  plan's R, 1 / (1 + R).

Same plan, data and seed give the same numbers on any machine. A simulation
built from 60 days is not a prediction. Results, news, circuit limits and halts
can do what those days never did.

## Steps

1. Run `run --until <flat_by> --write`. Report the odds, the history and the
   verdict in a few lines.
2. If the average R after charges is at or below zero, say so plainly.
