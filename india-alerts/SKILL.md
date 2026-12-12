---
name: india-alerts
description: >-
  Price Alerts and the NSE clock. Turns the trade plan into a stop alert, a
  target alert and a flat-by alert (15:10 IST) in one go, plus above / below
  levels, percent moves from the previous close, any IST time, and the 09:15
  opening bell, each ringing once. Knows NSE hours and the 2026 holidays, and
  fetches free quotes from Google Finance (TradingView, Moneycontrol and
  Tickertape as backups) for .NS / .BO stocks and the ^NSEI / ^BSESN / ^NSEBANK indices into trader-india/prices.json for /india-risk. Use when the user says
  "alert me when", "watch my stop", "is the market open", "when does NSE open",
  "get me a price for RELIANCE", or after /india-exit writes a plan.
argument-hint: "[symbol] [price]"
---

# india-alerts

An alert is information, never an order. When a stop alert rings, nothing is
sold. Exit in your broker's app yourself. A stop-loss order you placed at your
broker is what actually stops you out.

```bash
python3 "${CLAUDE_SKILL_DIR}/alerts.py" clock                       # NSE open or closed, next open
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --from-plan             # stop, target, flat-by
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --opening-bell
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol RELIANCE --stop 1256.20
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol INFY --pct 3 --direction down
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --at 15:10 --label "flat by" --symbol RELIANCE
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check                       # exit 0 = something rang
python3 "${CLAUDE_SKILL_DIR}/alerts.py" quote RELIANCE ^NSEI --write
python3 "${CLAUDE_SKILL_DIR}/alerts.py" list
python3 "${CLAUDE_SKILL_DIR}/alerts.py" reset reliance-ns-plan-stop
```

## Rule types

| type | rings when | rings again |
| --- | --- | --- |
| `above` / `target` | price at or above `price` | after `reset`, or by itself with `"rearm": true` once the price falls back |
| `below` / `stop` | price at or below `price` | same |
| `pct_move` | moved `pct` % from the previous close (optional `direction`) | once a day |
| `time` | the IST clock passed `at` on a trading day | once a trading day |
| `opening_bell` | the normal market is open | once a trading day |

A rule with a `date` is watched on that IST date only. Rules from `--from-plan`
carry the plan's date. Rules live in `trader-india/alerts.json` (see
`alerts.example.json`), and which ones rang is kept in
`trader-india/state/alerts.json`.

## Steps

1. Right after `/india-exit`, run `add --from-plan` and read the three alerts back.
2. Run `check` every few minutes while the trade is open, from a scheduled task
   or `/loop`. A check reads the latest delayed quote, so a price can pass a
   level between two checks.
3. Tell the user what rang, in one line each. Never act for them.
