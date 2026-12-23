# Session notes

Handover from the cloud session that built this pack, written 22 December 2026, and
updated 23 December 2026 after the first local session on the user's Windows PC.
Read this and `README.md` before changing anything. It is a summary, not a transcript.

## What the user asked for, in order

1. Adapt `jakeschincariol/day-trader-skill` (US stocks) to India: NSE/BSE tickers,
   IST market hours and holidays, Indian price data. Scanning, alerts, entry and
   exit timing, risk checks and replays.
2. **Hard rule: leave out anything that places real orders with a broker.**
   There is no broker or order code in the pack. Keep it that way.
3. Add news and results-analysis skills for India.
4. Put it on GitHub, and install it on their phone (zips uploaded to claude.ai).
5. Let the risk skill take its limits from chat ("my capital is 2 lakh").
6. Get prices from Moneycontrol or Tickertape instead of Yahoo.
7. Then: use Google Finance and TradingView for stock information.
8. Move the work from the cloud to their Windows computer.
9. (Local, 23 Dec) Test every price source live, fix what fails, then push.
10. (Local, 23 Dec) Remove Google Finance; update the README; rebuild the phone zips.

## How it is built

- Nine skills: `india-scanner`, `india-alerts`, `india-entry`, `india-exit`,
  `india-risk`, `india-replay`, `india-news`, `india-analyst`, `india-paper`.
- Python standard library only.
- `common/inmarket.py` is the source of truth. Each skill folder holds a copy.
  Edit the common one, then run `tools/sync_common.py`.
- Skills write their working files to `trader-india/`.
- NSE hours are 09:15 to 15:30 IST. The holiday list covers **2026 only**, so the
  2027 holidays need adding.
- From 3 Aug to 4 Dec 2026 stocks with futures and options stopped normal trading at 15:15
  (closing auction); from 7 Dec it is 15:30 again. Those days have no 15:15-15:30 stock bars.
- TradingView without a login is **15 minutes delayed** for NSE (its own `delay: 900` flag).
- Delays measured 23 Dec 2026, 09:25-09:31 IST (RELIANCE, Nifty): Kite quote about 1-3 s (one sample);
  Moneycontrol 1-minute bars a few seconds, up to about 20 s; Tickertape about 60 s; TradingView 15 min
  (no bars for today until about 09:30). `price_chart` tries TradingView first, so live use gets
  the delayed bars; Moneycontrol first would be faster (not changed yet).
  But Moneycontrol bars can miss true highs and lows: on 23 Dec SRF's opening high was 2577 there, 2595 on
  Kite and TradingView; IREDA's range was short at both ends. Do not switch to it without a range check.

## Where prices come from

| Need | Order tried |
|---|---|
| Bars | TradingView chart WebSocket, then Moneycontrol |
| Latest quote | 1-minute bars from TradingView or Moneycontrol, then Tickertape |
| Previous close (intraday charts) | Daily bars from the same source: NSE's official close |

- TradingView names: `M&M` is `NSE:M_M`, `BAJAJ-AUTO` is `NSE:BAJAJ_AUTO`.
  Six-digit BSE codes skip TradingView (it has none) and Tickertape (its search has
  none); Moneycontrol serves them. BSE names (`BSE:RELIANCE`) work on TradingView.
- **Google Finance was removed on 23 Dec.** It answers scripts with a "Verifying..."
  browser check (`/sgsync`), and its redesigned quote page no longer carries the
  markers the old parser read. Do not try to get past the check.
- Yahoo is no longer used for prices. `india-news` still uses Yahoo and Google
  News for headlines. The user was offered its removal and has not answered.

## What has and has not been checked

Live test on 23 Dec at about 00:15 IST, so after the 22 Dec close, with RELIANCE, M&M,
the Nifty 50 and BSE 500325 (Reliance). The sources agree:

| Source | RELIANCE | M&M | Nifty 50 | 500325 |
|---|---|---|---|---|
| TradingView | 1,235.00 / prev 1,235.50 | 3,478.20 / 3,484.60 | 25,465.20 / 25,562.55 | not supported |
| Moneycontrol | same | same | same | 1,234.40 / 1,234.45 |
| Tickertape | same | same | same | not supported |

Found and fixed in `common/inmarket.py` (commit 8fdedc7):

- Moneycontrol indices: the path is `techCharts/indianMarket/index/history`. The old
  `techCharts/history` answered HTTP 400. All nine index codes in `MC_INDEX` work.
- Moneycontrol adds 15:30 and 15:31 IST bars after the close with negative volume.
  `udf_to_chart` now drops intraday bars outside 09:15 to 15:30.
- The previous close came from the last intraday bar of the day before. NSE's close
  is an average of the last 30 minutes, so the day's move had the wrong sign
  (RELIANCE +0.24% against the real -0.04%). `price_chart` now takes it from daily
  bars, and live, after 15:30, takes the price from the daily close too.
- TradingView: after a `symbol_error` the series must be removed, or the session
  refuses the next `create_series`. In a scan the next stock silently fell back to
  Moneycontrol.
- Tickertape's quotes API: time is `ts` in epoch milliseconds, previous close is `c`,
  and each row has `exchange`. Searches now need an exact ticker match (the old code
  could take another stock's price), BSE codes are refused, and an NSE price is not
  passed off as a BSE one.
- Windows: printing the rupee sign crashed every tool when its output was piped
  (code page cp1252). `inmarket.py` now switches stdout and stderr to UTF-8.

Still not checked:

- **Live prices during market hours**, including the bar that is still forming.
  Run the probe again between 09:15 and 15:30 IST.
- The NSE and BSE filing feeds (`india-news`, `india-analyst`) were not live-tested.
- 102 unit tests pass on Windows (Python 3.12). Use `python`, not `python3`, there.

## Next steps

1. Live-test prices once during NSE hours (09:15 to 15:30 IST) and compare sources.
2. Live-test the filing feeds in `india-news` and `india-analyst`.
3. Add the NSE 2027 holiday list when NSE publishes it.
4. After any code change: `python tools/sync_common.py`, the unit tests, then
   `python tools/build_phone_zips.py` and upload the zips in `phone-skills/` to
   claude.ai again (Settings, Capabilities, Skills). The zips are not tracked by git.
5. Still open from the cloud session: the user was offered removing Yahoo from
   `india-news` headlines and has not answered.
6. Git on the PC has no global name or email; commits so far use
   `Claude <noreply@anthropic.com>` per commit (`git -c user.name=... commit`).

`claude --teleport` listed no sessions for this repo, which is why these notes exist.

## Paper Trader: no plan, no trade (23 Dec 2026, night)
- `open` now needs `--target` (at least 1.5x the stop distance), `--path` and `--prove-by HH:MM` (out if not in profit then).
- Brake: 5% below the best balance halves the risk per trade; 10% below stops new trades.
- The plan, the steady-plan tracker and the pattern and indicator studies are in `trader-india` in the home folder, not in this repo.
