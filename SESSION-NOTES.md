# Session notes

Handover from the cloud session that built this pack, written 22 December 2026.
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

## How it is built

- Eight skills: `india-scanner`, `india-alerts`, `india-entry`, `india-exit`,
  `india-risk`, `india-replay`, `india-news`, `india-analyst`.
- Python standard library only.
- `common/inmarket.py` is the source of truth. Each skill folder holds a copy.
  Edit the common one, then run `tools/sync_common.py`.
- Skills write their working files to `trader-india/`.
- NSE hours are 09:15 to 15:30 IST. The holiday list covers **2026 only**, so the
  2027 holidays need adding.

## Where prices come from

| Need | Order tried |
|---|---|
| Bars | TradingView chart WebSocket, then Moneycontrol |
| Latest quote | Google Finance page, then 1-minute bars from TradingView or Moneycontrol, then Tickertape |

- TradingView names: `M&M` is `NSE:M_M`, `BAJAJ-AUTO` is `NSE:BAJAJ_AUTO`.
  Six-digit BSE codes skip TradingView.
- Yahoo is no longer used for prices. `india-news` still uses Yahoo and Google
  News for headlines. The user was offered its removal and has not answered.

## What has and has not been checked

- All 100 unit tests pass on Linux, using made-up data.
- **No price source has been tried against the real site.** The cloud session's
  network blocked them all. The formats come from open-source clients and
  published scrapers.
- Least certain: Tickertape's quote field names, and Moneycontrol's paths for
  indices and BSE codes.
- Nothing has been run on Windows. A search of the code for common Windows
  problems found none.

## Next steps

1. Run the unit tests: `python -m unittest discover -s tests`
   (`python3` on Mac and Linux).
2. Live-test each source separately: TradingView, Google Finance, Moneycontrol,
   Tickertape. Use RELIANCE, M&M, the Nifty 50 index and one BSE code where
   supported, and compare results across sources. Testing in NSE hours also
   checks live prices and the current day's bars.
3. Fix failures in `common/inmarket.py`, run `tools/sync_common.py`, retest.
4. Show the user the results before pushing.
5. If code changed, rebuild the zips in `phone-skills/` (not tracked by git, so
   a fresh clone has none) for the user to upload to claude.ai again.

`claude --teleport` listed no sessions for this repo, which is why these notes exist.
