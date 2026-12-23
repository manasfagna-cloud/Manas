# The Day Trader skill, for Indian stocks

Nine Claude skills for intraday trading on NSE and BSE. They scan charts, follow
the news and exchange filings, read quarterly results, time
the entry and the exit, replay a trade 10,000 times before you risk a rupee,
size it and check it against your limits with Indian charges included, and
ring price alerts, and practise on paper before using money. Everything is in IST, uses the NSE holiday calendar, and
reads free price data for `.NS` / `.BO` symbols.

**Nothing in this pack talks to a broker or places an order.** The tools write
plain files you read. If you take a trade, you place it yourself in your
broker's app.

This is an adaptation of [Jake Schincariol's day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill)
(MIT). That pack was built for US stocks. The method and most of the
algorithms come from it: the opening-range rules, the bar-close trigger, the
R-based exits, and the 10,000-session time machine. What changed for India:

- **Hours and calendar:** IST, the 09:15 to 15:30 normal market (75
  five-minute bars), NSE holidays, and the MIS square-off.
- **Symbols and data:** NSE/BSE symbols, NSE tick sizes, and NSE universe files.
- **Costs:** Indian statutory charges.

The news monitor and the earnings analyst read NSE and BSE filings in place
of the SEC's 8-Ks and XBRL facts.

The broker and Pelosi skills, and the US-only parts (SEC EDGAR, Nasdaq symbol
lists, NYSE early closes, daylight saving), are left out.

## Install

In Claude Code, as a plugin:

```
/plugin marketplace add manasfagna-cloud/Manas
/plugin install day-trader-skill-india@day-trader-skill-india
```

Or copy the folders, so you get plain `/india-scanner` and the rest:

```bash
git clone https://github.com/manasfagna-cloud/Manas.git day-trader-skill-india
cp -r day-trader-skill-india/india-* ~/.claude/skills/
```

The tools need Python 3.8 or newer and only the standard library. There is
nothing to pip install, no signup and no API key.

## The nine

| command | job | what it does |
| --- | --- | --- |
| `/india-scanner` | Chart Scanner | Builds the Nifty 50/100/200/500, Midcap 150 or Smallcap 250 universe (or every EQ-series stock). Scans daily closes for 20-day breakouts, bull flags, MA20 reclaims and RSI oversold bounces. Scans the morning for opening-range breakouts. |
| `/india-news` | News Monitor | Tracks NSE/BSE filings, upcoming results dates and ex-dates, and Yahoo and Google News India headlines for every stock you watch. Shows only what is new, flags what a trader must read, and gives each stock's move. |
| `/india-entry` | Entry Timer | Watches an opening-range breakout, or a close above a level, bar by bar. Says the bar close to get in: never on a wick, and not before 09:30 or after 15:00 IST. |
| `/india-exit` | Exit Planner | Sets the stop and the R target before entry, on NSE's tick grid, with a 15:10 flat-by time ahead of the broker's 15:15 to 15:25 square-off. |
| `/india-replay` | Replay | Runs 10,000 simulated rest-of-sessions from the stock's own last 60 days, plus the same rule on every past session. Shows the charges in R, then gives a verdict. |
| `/india-risk` | Risk Manager | Sizes in whole shares so the loss at the stop, charges included, fits your rupee limit. Gives PASS or BLOCK against daily loss, trades a day, the IST entry window, holidays, tick grid, cash, position cap, and no shorts or leverage. Keeps a journal of the trades you took. |
| `/india-analyst` | Earnings Analyst | Reads the quarterly results each company filed with NSE (XBRL, consolidated by default): revenue, EBITDA margin, profit and EPS against a year earlier, the last four quarters, one-offs, and the next results date. |
| `/india-alerts` | Price Alerts | Turns the plan into stop, target and flat-by alerts. Adds levels, percent moves, the 09:15 opening bell and the NSE clock. Each alert rings once. Saves quotes for sizing. |
| `/india-paper` | Paper Trader | Practice trades in stocks and single Nifty option lots on real prices, with charges and spread. It stamps the time itself and fills from the next 1-minute bar, so no hindsight. One shared account and one hard daily loss limit. |

## How to use it

Everything lands in a `trader-india/` folder in your project, and each skill
reads what the last one wrote:

```
/india-scanner orb            -> trader-india/watchlist.json
/india-news                   -> filings, results dates, ex-dates, headlines for the watchlist
/india-analyst RELIANCE       -> what the last results said, and when the next ones are
/india-entry RELIANCE         -> trader-india/entry.json     (triggered at the 09:40 bar's close, 9:45 AM)
/india-exit                   -> trader-india/plan.json      (stop, target, flat by 15:10)
/india-replay                 -> trader-india/replay.json    (odds, history, charges in R)
/india-risk size / check      -> trader-india/ticket.json    (shares, max loss with charges, PASS/BLOCK)
/india-alerts add --from-plan -> trader-india/alerts.json    (then `check` every few minutes)
```

Then, if you take it, you place the order in your broker's app and log it with
`/india-risk journal add`. Log the exit with `journal close`.

Set your limits by just saying them in chat: "my capital is 2 lakh, max loss
₹1,000 a trade, ₹3,000 a day". `/india-risk` saves them (`risk.py limits
--capital "2 lakh" --max-loss 1000 --max-daily-loss 3000`) and uses them from
then on; "just for this trade, risk 500" applies to one trade only. If you have
not given a capital, Claude asks for it instead of guessing. Editing
`trader-india/config.json` by hand (start from `india-risk/config.example.json`)
works too.

Symbols: `RELIANCE` means NSE. `NSE:TCS`, `BSE:RELIANCE`, `RELIANCE.BO`, a
six-digit BSE code (`500325`), `M&M`, `BAJAJ-AUTO`, and the `^NSEI` / `^BSESN`
indices all work.

## Things to know

- **Holidays.** The NSE 2026 list is built in. NSE publishes the next year's
  list in December. Until it does, the tools warn that a holiday can look like
  a trading day. Add the list in `trader-india/holidays.json`; there is a
  template in `india-scanner/holidays.example.json`. Muhurat trading and the
  pre-open session are not traded by these tools.
- **Tick sizes.** The tick comes from NSE's price bands (0.01 under ₹250, up to
  5.00 above ₹20,000). NSE sets each stock's tick monthly from a past close, so
  pass `--tick` when your broker shows a different one.
- **Charges are estimates:**
  - STT: 0.025% on the sell side.
  - Exchange charge: NSE 0.00307% or BSE 0.00375%.
  - SEBI fee: ₹10 a crore.
  - Stamp duty: 0.003% on the buy side.
  - GST: 18%.
  - Brokerage: the lower of ₹20 and 0.03% an order. Set your own plan in
    `config.json`.

  A ₹1,00,000 round trip costs about ₹83. On a tight stop that can be a big
  share of the risk, and `/india-risk` refuses trades where it eats the
  reward. Your contract note is the real figure.
- **Data.** Price bars (1-, 5-, 15-minute and daily) come from
  TradingView's chart feed, the one its own charts use, without logging in;
  Moneycontrol's chart feed takes over for any stock TradingView will not
  give. The latest price comes from the same TradingView feed, then
  Moneycontrol, then Tickertape. All of them are free, unofficial and
  undocumented. (Google Finance was dropped in December 2026: it now answers
  scripts with a browser check instead of the quote.) Universe files come from NSE's index CSVs. Filings and results
  come from NSE's and BSE's website JSON (NSE moved to www.nseindia.in in
  November 2026; the tools try it first, then .com). Headlines come from
  Yahoo and Google News RSS. All of these are unofficial and can change or
  refuse scripts; the tools say so when they do. Your broker's price is the
  one that fills.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The tests run offline on seeded synthetic charts (`tests/synth.py`). These are
random walks on the NSE session grid, with a scripted breakout morning; they are
not real market data. The tests also check that every skill carries the same
`inmarket.py`, that the skill files are valid, and that no code talks to a
broker. After editing `common/inmarket.py`, run `python3 tools/sync_common.py`.
To use the skills in the Claude app on your phone, run `python3 tools/build_phone_zips.py`
and upload the zips in `phone-skills/` to claude.ai (Settings, Capabilities, Skills).
On Windows, type `python` where these say `python3`.

## Fine print

Not investment advice. A scan, a trigger, a replay or a PASS is a rule
applied to data, not a recommendation. Intraday trading loses money for most
people: SEBI's July 2024 study found that about 71% of individual intraday
traders in the equity cash segment made a net loss in FY2022-23. A stop is a
plan, not a guarantee: a gap, a halt or a stock frozen at its circuit limit can
fill far past it, or not at all. MIT licensed; see `LICENSE`.
