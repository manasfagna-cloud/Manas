---
name: india-news
description: >-
  News Monitor for NSE/BSE stocks. Tracks what moves the stocks you watch: each
  company's exchange filings (SEBI LODR disclosures on NSE, or BSE for a scrip
  code), upcoming results dates from board-meeting notices, ex-dates for
  dividends, splits and bonuses, Yahoo Finance and Google News India headlines,
  and how far each stock is from the previous close. Shows only what is new
  since the last check, newest first, in IST. Tags each item (results,
  analyst, deal, capital, people, risk, surveillance, regulatory, macro) and
  marks filings a trader must read with "!". Use when the user says "any news
  on RELIANCE", "why is TCS moving", "morning briefing", "pre-market news",
  "check the filings", "when are results", "is there an ex-date", or after
  /india-scanner finds setups.
argument-hint: "[symbols]"
---

# india-news

A chart can look perfect and still be about to gap on a results day, an
ex-dividend open, or a filing. Before a setup becomes a trade, this skill
reads the feeds that carry that news first and reports only what is new.

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py"                               # watchlist + plan + open journal trades
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers RELIANCE TCS INFY --hours 12
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers BSE:500325          # BSE filings by scrip code
python3 "${CLAUDE_SKILL_DIR}/news.py" --no-headlines --json
```

Exit code 1 means nothing is new. `--all` re-shows items already seen, and
`--dry-run` leaves the state file alone.

## Sources

| feed | what |
| --- | --- |
| NSE corporate announcements | every SEBI LODR Regulation 30 disclosure: results, board outcomes, ratings, resignations, deals, pledges, and replies to an exchange query on a price move |
| NSE board meetings | the next board meeting "to consider financial results", which is the results date |
| NSE corporate actions | ex-dates for dividends, splits, bonuses and rights |
| BSE announcements | used for a 6-digit BSE scrip code |
| Yahoo Finance RSS, Google News (India) | headlines |
| TradingView chart feed (Moneycontrol as backup) | the last price against the previous close |

NSE's website moved to www.nseindia.in in November 2026; the tool tries that
first, then www.nseindia.com. NSE refuses scripts at times. When it does, the
check says so in a `note:` line and reports the rest. The fix is to retry in a
few minutes, or to read the company's page on nseindia.in in a browser.

For company names in Google News searches, run `/india-scanner universe` once
so `trader-india/universe.txt` exists. Without it, the search uses the symbol.

## The rules

- **Headlines are leads, not facts.** Open the filing or the story before
  saying something happened, and link it. Never sum up a story you couldn't read.
- **Filings beat headlines.** A filing is what the company told the exchange.
- **"!" filings come first:** results, board outcomes, results dates,
  resignations (especially of an auditor), credit ratings, deals, buybacks,
  QIPs and preferential issues, pledges, defaults, SEBI orders, and
  clarifications the exchange asked for on a price or volume spurt.
- **Coming up:** a results date or an ex-date inside the planned trade is the
  first thing to tell the user. On the ex-date the stock opens lower by about
  the dividend, and on results day it can gap past any stop.
- **MOVING** marks a stock 3% or more from the previous close (`--move-pct`).
  A move with no news is worth saying out loud too.
- **No predictions.** Report what was published and the move, never what the
  stock will do next.

## Steps

1. Run the check.
2. Read every `!` filing, anything tagged results, risk, surveillance,
   regulatory or legal, and every MOVING stock.
3. Write a short brief per stock: what happened, the source and link, the
   move, and one line on why it matters to the setup.
4. If something changes the picture, say so before `/india-entry` and
   `/india-exit`. Never act on a headline alone.

During the session, run `/loop 15m /india-news`, or a scheduled task each
morning around 08:45 IST, before the 09:00 pre-open.

## Safety

This skill only reads and reports, and it is not financial advice. Nothing in
this pack places an order: if the user trades, they do it themselves in their
broker's app.
