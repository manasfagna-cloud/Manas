---
name: india-risk
description: >-
  Risk Manager for Indian intraday trades. Sizes the plan in whole shares so the
  loss at the stop, with STT, exchange, SEBI, stamp duty, GST and brokerage
  included, stays under your rupee limit. Then checks the ticket against your
  rules (daily loss, trades a day, entry window in IST, market holidays, tick
  grid, cash, position cap, blocked list, no shorts or leverage unless you allow
  them) and says PASS or BLOCK. Keeps a journal of trades you took yourself.
  Use when the user says "how many shares", "size this", "is this within my
  risk", "risk check", "log my trade", or after /india-exit writes a plan.
argument-hint: "[size|check|journal add|close|show]"
---

# india-risk

Sizes and checks. It never places an order. A ticket is a plain proposal: if you
take the trade, you place it yourself in your broker's app.

```bash
cp "${CLAUDE_SKILL_DIR}/config.example.json" trader-india/config.json   # once, then edit
python3 "${CLAUDE_SKILL_DIR}/risk.py" size              # plan.json -> trader-india/ticket.json
python3 "${CLAUDE_SKILL_DIR}/risk.py" check             # PASS / BLOCK, exit 1 on a block
python3 "${CLAUDE_SKILL_DIR}/risk.py" journal add --fill 1266.50
python3 "${CLAUDE_SKILL_DIR}/risk.py" journal close RELIANCE --exit 1276.40
python3 "${CLAUDE_SKILL_DIR}/risk.py" journal show
```

## Config (`trader-india/config.json`)

| key | example | meaning |
| --- | --- | --- |
| `capital_inr` | 200000 | the rupees this is for |
| `cash_buffer_pct` | 10 | cash never used |
| `max_position_pct` | 50 | one position at most this share of capital |
| `max_order_inr` / `min_order_inr` | 100000 / 1000 | order value limits |
| `max_loss_per_trade_inr` | 1000 | loss at the stop, charges included |
| `max_daily_loss_inr` | 3000 | today's losses plus the max loss of open trades |
| `max_trades_per_day` | 3 | entries a day |
| `min_reward_risk` | 1.0 | after charges |
| `no_entries_before` / `no_entries_after` / `flat_by` | 09:30 / 15:00 / 15:10 | IST |
| `blocked` | [] | symbols never to trade |
| `allow_short` / `allow_leverage` / `leverage` | false / false / 1 | |
| `charges` | `{"brokerage_flat": 20, "brokerage_pct": 0.03}` | your broker's plan |

## Charges (estimates)

Intraday equity, per round trip:

- STT: 0.025% on the sell side.
- Exchange transaction charge: NSE 0.00307% (including IPFT) or BSE 0.00375%, on both sides.
- SEBI fee: ₹10 a crore.
- Stamp duty: 0.003% on the buy side.
- GST: 18% on brokerage, exchange and SEBI charges.
- Brokerage: the lower of ₹20 and 0.03% an order.

Override any of these in `charges`. Your contract note is the real figure.

## Example (synthetic plan)

The plan: entry ₹1,266.30, stop ₹1,256.20, 2R target ₹1,286.50, on the example
config.

- **Size:** 78 shares (the position cap decides it).
- **Max loss:** ₹869.82 including ₹82.02 of charges.
- **Reward:risk:** 2.00 before charges, 1.72 after.
- **Result:** PASS at 09:46 IST, and BLOCK at 15:05 IST (after no_entries_after).
- **A 1R target is refused:** with this risk, charges cut reward:risk to 0.81.

## Steps

1. Run `size`, then `check`. Read the share count, the max loss with charges and
   every BLOCK reason.
2. A PASS is a rules check, not a recommendation. If the user takes the trade
   in their broker's app, log it with `journal add`, and log the exit with
   `journal close`, so tomorrow's limits are right.
