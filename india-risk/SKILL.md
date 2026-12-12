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
  risk", "risk check", "log my trade", "my capital is 2 lakh", "max loss 1000
  a trade", "set my limits", or after /india-exit writes a plan.
argument-hint: "[limits|size|check|journal add|close|show] [--capital 2L --max-loss 1000]"
---

# india-risk

Sizes and checks. It never places an order. A ticket is a plain proposal: if you
take the trade, you place it yourself in your broker's app.

```bash
python3 "${CLAUDE_SKILL_DIR}/risk.py" limits --capital "2 lakh" --max-loss 1000 --max-daily-loss 3000
python3 "${CLAUDE_SKILL_DIR}/risk.py" limits            # show what is in force
python3 "${CLAUDE_SKILL_DIR}/risk.py" size              # plan.json -> trader-india/ticket.json
python3 "${CLAUDE_SKILL_DIR}/risk.py" check             # PASS / BLOCK, exit 1 on a block
python3 "${CLAUDE_SKILL_DIR}/risk.py" journal add --fill 1266.50
python3 "${CLAUDE_SKILL_DIR}/risk.py" journal close RELIANCE --exit 1276.40
python3 "${CLAUDE_SKILL_DIR}/risk.py" journal show
```

## Limits from chat

The user says their limits in plain words; you pass them as options. Amounts can
be written the Indian way: `200000`, `2,00,000`, `"2 lakh"`, `2L`, `"1.5 crore"`,
`1.5cr`, `50k`, `"Rs 1,000"`, `₹1,000`.

- `limits --...` saves them to `trader-india/config.json` and later runs reuse
  them. Use it whenever the user states a limit they mean to keep ("my capital is
  2 lakh", "never lose more than 1,000 a trade").
- The same options on `size` or `check` apply to that run only ("just for this
  one, risk 500"). Pass the same one-off options to both `size` and `check`.
- An option beats `config.json`, which beats the pack's defaults. Every report
  ends with "Your limits: ..." and "Pack defaults ...".

| option | config key | default | meaning |
| --- | --- | --- | --- |
| `--capital` | `capital_inr` | none: ask | the rupees this is for |
| `--max-loss` | `max_loss_per_trade_inr` | 1000 | loss at the stop, charges included |
| `--max-daily-loss` | `max_daily_loss_inr` | 3000 | today's losses plus the max loss of open trades |
| `--max-trades` | `max_trades_per_day` | 3 | entries a day |
| `--min-rr` | `min_reward_risk` | 1.0 | after charges |
| `--max-position-pct` | `max_position_pct` | 50 | one position at most this share of capital |
| `--max-order` / `--min-order` | `max_order_inr` / `min_order_inr` | 100000 / 1000 | order value limits |
| `--buffer-pct` | `cash_buffer_pct` | 10 | cash never used |
| `--no-entries-before` / `--no-entries-after` / `--flat-by` | same names | 09:30 / 15:00 / 15:10 | IST, HH:MM |
| `--block SYMBOL` (repeat) | `blocked` | [] | adds to the list of stocks never to trade |
| `--brokerage-flat` / `--brokerage-pct` | `charges` | 20 / 0.03 | your broker's plan |
| `--allow-leverage --leverage N` / `--no-leverage` | `allow_leverage`, `leverage` | off | |
| (config file only) | `allow_short` | false | |

`config.example.json` is a full file to copy if the user would rather edit JSON.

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

1. If no capital is set (`size` says "no capital set", or this is the first use),
   ask the user two things in one message: the rupees this trading is for, and
   the most they will lose on one trade. Offer the other defaults in one line
   (₹3,000 a day, 3 trades, entries 09:30 to 15:00 IST, flat by 15:10) and ask
   whether to change any. Save the answers with `limits`. Never invent a capital.
2. When the user states a new limit at any point, save it with `limits`, or pass
   it to `size` and `check` if they say it is just for this trade.
3. Run `size`, then `check`. Read the share count, the max loss with charges and
   every BLOCK reason.
   Tell the user which limits were theirs and which were defaults (the last two
   lines of each report).
4. A PASS is a rules check, not a recommendation. If the user takes the trade
   in their broker's app, log it with `journal add`, and log the exit with
   `journal close`, so tomorrow's limits are right.
