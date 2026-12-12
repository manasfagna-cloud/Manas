#!/usr/bin/env python3
"""Chart Scanner for india-scanner: scan NSE / BSE charts for setups. Standard library only.

    python3 scan.py universe                          # Nifty 500 from NSE -> trader-india/universe.txt
    python3 scan.py universe --index nifty100         # nifty50, nifty100, nifty200, nifty500, midcap150, smallcap250
    python3 scan.py universe --all                    # every NSE stock in the EQ series (EQUITY_L.csv)
    python3 scan.py daily                             # after the close or before 09:15 IST: daily setups
    python3 scan.py daily --symbols RELIANCE,TCS,INFY # or --watchlist FILE, --limit 100
    python3 scan.py orb                               # after 09:35 IST: opening-range breakouts so far
    python3 scan.py orb --at 10:00                    # cut the clock at 10:00 IST
    python3 scan.py orb --offline FOLDER --now "2026-12-11 10:00" --min-value 0

universe  NSE's index constituent files (archives.nseindia.com/content/indices/, niftyindices.com
          as a fallback), or with --all NSE's full equity list (EQUITY_L.csv) kept to the EQ
          series. BE / BZ (trade-for-trade) and SME series are out: no intraday trading there.
daily     Daily CLOSES from Yahoo's spark endpoint (20 symbols a request, 3 months of 1-day
          bars). Liquidity: last price >= --min-price (Rs 20) and the last session's traded
          value (price x volume) >= --min-value (Rs 5 crore). Setups, on closes only:
            breakout_20d     the last close is above every close of the 20 before it
            bull_flag        up more than 10 % over the 10 sessions before the last 5, then
                             the last 5 closes inside a 5 % range
            reclaim_ma20     closed under the 20-day average, then closed above it
            oversold         RSI 14 (Wilder) under 30
            oversold_bounce  RSI 14 was under 30 yesterday and today closed up
          Today's daily bar is left out until the 15:30 close.
orb       Opening-range breakouts on 5-minute bars. The range is the first --or-minutes (15:
          the 09:15, 09:20 and 09:25 bars). Stage 1: spark closes for every symbol; a chart goes
          on only if a completed bar after the range closed at or above the range's highest
          close (necessary for a breakout). Stage 2: each candidate's v8 chart with real highs
          and lows: range high = the highest high of the range bars, a hit = the first completed
          bar to CLOSE above it, at that bar's close time. At most --max-confirm (150) charts in
          stage 2, the most traded first; it says PARTIAL when it stops short. A chart is usable
          only when every 5-minute bar from 09:15 to the cutoff is there (a missing bar is a
          halt, a circuit freeze or a thin stock).

Times are IST. --now pins the clock ("2026-12-11 10:00" IST; ...Z for UTC). Yahoo's endpoints
are free, unofficial and can lag. A scan is a list of charts that match a rule, not a list of
stocks to buy. Exit code 0 when the scan found something, 1 when it did not or could not run.
"""

import argparse
import csv
import datetime
import io
import json
import os
import re
import sys
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

SPARK_MAX = 20
PAUSE = 0.3
SLEEP = time.sleep
MAX_CONFIRM = 150
MIN_DAILY_BARS = 30
DEFAULT_UNIVERSE = os.path.join(im.DATA_DIR, "universe.txt")
DEFAULT_WATCHLIST = os.path.join(im.DATA_DIR, "watchlist.json")
DEFAULT_CONFIG = os.path.join(im.DATA_DIR, "config.json")
NOTE = "A scan is a list of charts that match a rule, not a list of stocks to buy."
INDEX_FILES = {
    "nifty50": "ind_nifty50list.csv", "nifty100": "ind_nifty100list.csv",
    "nifty200": "ind_nifty200list.csv", "nifty500": "ind_nifty500list.csv",
    "midcap150": "ind_niftymidcap150list.csv", "smallcap250": "ind_niftysmallcap250list.csv",
}
INDEX_URLS = ("https://archives.nseindia.com/content/indices/%s",
              "https://www.niftyindices.com/IndexConstituent/%s")
EQUITY_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
SETUPS = [
    ("breakout_20d", "20-day closing-high breakout"),
    ("bull_flag", "bull flag"),
    ("reclaim_ma20", "reclaimed the 20-day average"),
    ("oversold", "oversold (RSI under 30)"),
    ("oversold_bounce", "oversold bounce"),
]
LABEL = dict(SETUPS)
CRORE = 1e7


class ScanError(Exception):
    pass


def progress(a, msg):
    if not getattr(a, "json", False) and not getattr(a, "quiet", False):
        print(msg, file=sys.stderr)


# ---------------------------------------------------------------- universe

def _rows(text):
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿"))))
    return [{(k or "").strip().upper(): (v or "").strip() for k, v in r.items()} for r in rows]


def build_universe(text):
    """An NSE index constituent CSV or EQUITY_L.csv -> (kept [(YAHOO_SYM, name)], dropped {why: n})."""
    rows = _rows(text)
    if not rows or "SYMBOL" not in rows[0]:
        raise ScanError("not an NSE symbol list (no SYMBOL column)")
    kept, dropped = {}, {}
    for r in rows:
        sym, series = r.get("SYMBOL", "").upper(), r.get("SERIES", "EQ").upper()
        name = r.get("COMPANY NAME") or r.get("NAME OF COMPANY") or ""
        why = None
        if series != "EQ":
            why = "series %s (no intraday)" % series if series in ("BE", "BZ") else "series %s" % (series or "blank")
        else:
            try:
                ysym = im.normalize(sym, "NSE")
            except im.MarketError:
                why = "not a plain NSE symbol"
        if why:
            dropped[why] = dropped.get(why, 0) + 1
            continue
        kept[ysym] = " ".join(name.split())
    return sorted(kept.items()), dropped


def fetch_universe(a):
    if a.offline:
        if not os.path.exists(a.offline):
            raise ScanError("no offline file %s" % a.offline)
        return im.read_text(a.offline), os.path.basename(a.offline)
    if a.all:
        urls = [EQUITY_URL]
    else:
        f = INDEX_FILES.get(a.index)
        if not f:
            raise ScanError("--index is one of %s" % ", ".join(sorted(INDEX_FILES)))
        urls = [u % f for u in INDEX_URLS]
    last = None
    for u in urls:
        try:
            return im.http_get(u, timeout=60, accept="text/csv,*/*"), u
        except urllib.error.HTTPError as e:
            last = "HTTP %d from %s" % (e.code, u.split("/")[2])
        except (urllib.error.URLError, OSError) as e:
            last = "could not reach %s: %s" % (u.split("/")[2], getattr(e, "reason", e))
    raise ScanError("%s. NSE sometimes refuses scripts: download the file in a browser and pass --offline FILE"
                    % last)


# ---------------------------------------------------------------- daily setups

def rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    g = [max(0.0, closes[i] - closes[i - 1]) for i in range(1, len(closes))]
    lo = [max(0.0, closes[i - 1] - closes[i]) for i in range(1, len(closes))]
    ag, al = sum(g[:n]) / n, sum(lo[:n]) / n
    for i in range(n, len(g)):
        ag = (ag * (n - 1) + g[i]) / n
        al = (al * (n - 1) + lo[i]) / n
    return 100 - 100 / (1 + ag / al) if al else 100.0


def daily_closes(ser, now_utc):
    """[(date, close)] of COMPLETE daily bars (today's left out until 15:30 IST)."""
    now = im.to_ist(now_utc)
    today = now.date()
    today_done = im.session(today) is None or now.time() >= im.CLOSE
    out = {}
    for ts, c in zip(ser["t"], ser["c"]):
        if ts is None or c is None:
            continue
        d = im.ist_of_ts(ts).date()
        if d > today or (d == today and not today_done):
            continue
        out[d] = float(c)
    return sorted(out.items())


def find_setups(c):
    last = c[-1]
    hi20 = max(c[-21:-1])
    ma20 = sum(c[-20:]) / 20.0
    ma20_prev = sum(c[-21:-1]) / 20.0
    run = c[-6] / c[-16] - 1
    rng5 = (max(c[-5:]) - min(c[-5:])) / last
    r, r_prev = rsi(c), rsi(c[:-1])
    tags = []
    if last > hi20:
        tags.append("breakout_20d")
    if run > 0.10 and rng5 < 0.05:
        tags.append("bull_flag")
    if c[-2] < ma20_prev and last > ma20:
        tags.append("reclaim_ma20")
    if r is not None and r < 30:
        tags.append("oversold")
    if r_prev is not None and r_prev < 30 and last > c[-2]:
        tags.append("oversold_bounce")
    return tags, r


def scan_daily(data, symbols, now_utc, min_price, min_value):
    hits, dates = [], {}
    counts = {"requested": len(symbols), "fetched": 0, "illiquid": 0, "short": 0, "scanned": 0}
    for sym in symbols:
        s = data.get(sym)
        if not s:
            continue
        counts["fetched"] += 1
        bars = daily_closes(s, now_utc)
        meta = s.get("meta") or {}
        price = meta.get("regularMarketPrice")
        if price is None and bars:
            price = bars[-1][1]
        vol = meta.get("regularMarketVolume")
        if vol is None:
            vs = [v for v in s.get("v") or [] if v]
            vol = vs[-1] if vs else None
        value = (price or 0) * (vol or 0)
        if price is None or price < min_price or (min_value > 0 and value < min_value):
            counts["illiquid"] += 1
            continue
        if len(bars) < MIN_DAILY_BARS:
            counts["short"] += 1
            continue
        counts["scanned"] += 1
        d_last = bars[-1][0]
        dates[d_last] = dates.get(d_last, 0) + 1
        closes = [c for _, c in bars]
        tags, r = find_setups(closes)
        if tags:
            hits.append({"symbol": sym, "setups": tags, "price": round(closes[-1], 2),
                         "close_date": d_last.isoformat(), "rsi": round(r, 1),
                         "traded_value_cr": round(value / CRORE, 2)})
    hits.sort(key=lambda h: (-h["traded_value_cr"], h["symbol"]))
    counts["hits"] = len(hits)
    last_date = max(dates, key=lambda d: (dates[d], d)) if dates else None
    return hits, counts, last_date


# ---------------------------------------------------------------- opening-range breakout

def slot_time(day, k):
    return datetime.datetime.combine(day, im.OPEN) + datetime.timedelta(seconds=im.BAR * k)


def session_bars(ser, day, cutoff):
    slots = im.session_slots(im.bars_of(ser), day, im.BAR, cutoff)
    return [slots[k] for k in sorted(slots)]


def usable(bars, day, cutoff, n_range):
    want = min(int((cutoff - slot_time(day, 0)).total_seconds() // im.BAR), im.SESSION_BARS)
    if want < n_range or len(bars) != want:
        return False
    return all(b["slot"] == k for k, b in enumerate(bars))


def orb_candidate(bars, n_range):
    top = max(b["c"] for b in bars[:n_range])
    return any(b["c"] >= top for b in bars[n_range:])


def orb_hit(bars, n_range):
    rng = bars[:n_range]
    oh, ol = max(b["h"] for b in rng), min(b["l"] for b in rng)
    for b in bars[n_range:]:
        if b["c"] > oh:
            return {"price": round(b["c"], 2), "at": im.ampm(b["end"]), "bar_start": im.hm(b["ist"]),
                    "bar_index": b["slot"], "or_high": round(oh, 2), "or_low": round(ol, 2),
                    "pct_over": round((b["c"] / oh - 1) * 100, 2), "_t": b["end"]}
    return None


def orb_window(now_utc, at, or_minutes, until, explicit_day=None):
    now = im.to_ist(now_utc)
    day = explicit_day or now.date()
    if or_minutes < 5 or or_minutes % 5 or or_minutes > 120:
        raise ScanError("--or-minutes wants a multiple of 5 from 5 to 120 (15 is the classic)")
    ok, why = im.trading_day(day)
    if not ok:
        raise ScanError("No normal-market session on %s (%s). Run orb on a trading day after the opening "
                        "range, or replay a past day with --offline." % (im.day_label(day), why))
    range_end = slot_time(day, or_minutes // 5)
    first_close = range_end + datetime.timedelta(minutes=5)
    close_dt = datetime.datetime.combine(day, im.CLOSE)
    if at is not None:
        cutoff = datetime.datetime.combine(day, at)
        if explicit_day is None and cutoff > now + datetime.timedelta(seconds=59):
            raise ScanError("--at %s is later than now (%s IST)." % (im.hm(at), im.ampm(now)))
        if cutoff > close_dt:
            raise ScanError("--at %s is after the 15:30 close." % im.hm(at))
    else:
        cutoff = now.replace(second=0, microsecond=0)
        if cutoff >= close_dt:
            raise ScanError("The market closed at 3:30 PM IST on %s. Replay the session with --at 10:00."
                            % im.day_label(day))
    if cutoff < first_close:
        raise ScanError("It is %s IST: the %d-minute opening range runs 9:15 to %s and the first bar after it "
                        "closes at %s. Run orb again after %s." % (
                            im.ampm(cutoff), or_minutes, im.ampm(range_end), im.ampm(first_close),
                            im.ampm(first_close)))
    if until is not None and cutoff.time() > until:
        raise ScanError("It is %s IST, after %s, your last time for new entries (no_entries_after): a breakout "
                        "found now is expired. Replay today with --at 10:00." % (im.ampm(cutoff), im.hm(until)))
    return day, cutoff


def scan_orb(stage1, symbols, day, cutoff, or_minutes, min_price=0.0, min_value=0.0, confirm=None,
             max_confirm=None):
    n_range = or_minutes // 5
    counts = {"requested": len(symbols), "fetched": 0, "unusable": 0, "illiquid": 0, "scanned": 0,
              "candidates": 0, "confirmed": 0, "unconfirmed": 0}
    hits, failed, cands = [], {}, []
    for sym in symbols:
        s = stage1.get(sym)
        if not s:
            continue
        counts["fetched"] += 1
        bars = session_bars(s, day, cutoff)
        if not usable(bars, day, cutoff, n_range):
            counts["unusable"] += 1
            continue
        value = sum(b["v"] * b["c"] for b in bars)
        if bars[-1]["c"] < min_price or value < min_value:
            counts["illiquid"] += 1
            continue
        counts["scanned"] += 1
        if orb_candidate(bars, n_range):
            cands.append((sym, bars, value))
    counts["candidates"] = len(cands)
    if confirm is not None and max_confirm and len(cands) > max_confirm:
        cands.sort(key=lambda x: -x[2])
        counts["unconfirmed"] = len(cands) - max_confirm
        cands = cands[:max_confirm]
    for sym, bars, _ in cands:
        full = bars
        if confirm is not None:
            try:
                full = session_bars(confirm(sym), day, cutoff)
            except (ScanError, im.MarketError) as e:
                failed[sym] = str(e)
                continue
            if not usable(full, day, cutoff, n_range):
                failed[sym] = "the v8 chart has a missing bar"
                continue
        counts["confirmed"] += 1
        h = orb_hit(full, n_range)
        if h:
            hits.append(dict({"symbol": sym, "setups": ["orb"]}, **h))
    hits.sort(key=lambda x: (x["_t"], x["symbol"]))
    for h in hits:
        del h["_t"]
    counts["hits"] = len(hits)
    return hits, counts, failed


# ---------------------------------------------------------------- data

def fetch_spark(symbols, rng, interval, pause, a=None):
    data, failed = {}, {}
    batches = [symbols[i:i + SPARK_MAX] for i in range(0, len(symbols), SPARK_MAX)]
    for k, batch in enumerate(batches):
        if k and pause:
            SLEEP(pause)
        try:
            got = im.parse_spark(im.yahoo_get(im.spark_path(batch, rng, interval)))
        except (im.MarketError, ValueError) as e:
            for s in batch:
                failed[s] = str(e)
            continue
        for s in batch:
            if s in got:
                data[s] = got[s]
            else:
                failed[s] = "no data from Yahoo"
        if a is not None and len(batches) > 25 and (k + 1) % 25 == 0:
            progress(a, "  spark %d of %d requests" % (k + 1, len(batches)))
    return data, failed


def load_offline(path):
    """A folder of <SYMBOL>.json chart files / spark answers, or one file: a spark answer, a v8
    chart, or a bundle {"RELIANCE.NS": <v8 chart>, ...}. -> ({SYM: series}, {SYM: error})."""
    data, errors = {}, {}

    def absorb(doc, hint):
        if isinstance(doc, dict) and "spark" in doc:
            data.update(im.parse_spark(doc))
        elif isinstance(doc, dict) and "chart" in doc:
            res = (doc["chart"].get("result") or [{}])[0] or {}
            sym = str((res.get("meta") or {}).get("symbol") or hint or "").upper()
            if not sym:
                raise ScanError("an offline v8 chart without a symbol: name the file <SYMBOL>.json")
            try:
                data[im.normalize(sym)] = im.parse_chart(doc, sym)
            except im.MarketError as e:
                errors[sym] = str(e)
        elif isinstance(doc, dict):
            for k, v in doc.items():
                absorb(v, k)
        else:
            raise ScanError("offline data is not a spark answer, a v8 chart or a bundle")

    if os.path.isdir(path):
        names = sorted(f for f in os.listdir(path) if f.endswith((".json", ".json.gz")))
        if not names:
            raise ScanError("no .json files in %s" % path)
        for f in names:
            stem = f[:-8] if f.endswith(".json.gz") else f[:-5]
            absorb(im.read_json(os.path.join(path, f)), stem)
    elif os.path.isfile(path):
        absorb(im.read_json(path), "")
    else:
        raise ScanError("no offline file or folder at %s" % path)
    return data, errors


def symbols_from_file(path):
    if not os.path.exists(path):
        raise ScanError("no file at %s" % path)
    text = im.read_text(path)
    if text.lstrip().startswith(("{", "[")):
        doc = json.loads(text)
        items = doc.get("hits", []) if isinstance(doc, dict) else doc
        return [str(x.get("symbol") if isinstance(x, dict) else x) for x in items if x]
    return [ln.split("|")[0].strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")]


def read_symbols(a, offline_syms=None):
    if a.symbols:
        raw = [s for s in re.split(r"[,\s]+", a.symbols) if s]
    elif a.watchlist:
        raw = symbols_from_file(a.watchlist)
    elif offline_syms is not None and not a.universe:
        raw = sorted(offline_syms)
    else:
        path = a.universe or DEFAULT_UNIVERSE
        if not os.path.exists(path):
            raise ScanError("no %s yet: run `scan.py universe` first, or pass --symbols" % path)
        raw = symbols_from_file(path)
    out = []
    for s in raw:
        try:
            y = im.normalize(s, a.exchange)
        except im.MarketError as e:
            raise ScanError(str(e))
        if y not in out:
            out.append(y)
    if a.limit:
        out = out[:a.limit]
    if not out:
        raise ScanError("no symbols to scan")
    return out


def n(x):
    return "{:,}".format(x)


# ---------------------------------------------------------------- commands

def cmd_universe(a):
    text, src = fetch_universe(a)
    kept, dropped = build_universe(text)
    if not a.no_write:
        d = os.path.dirname(a.out)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            for sym, name in kept:
                fh.write("%s|%s\n" % (sym, name))
    if a.json:
        print(json.dumps({"count": len(kept), "source": src, "dropped": dropped,
                          "out": None if a.no_write else a.out}, indent=2))
    else:
        print("%s: kept %s NSE stocks (EQ series)." % (src, n(len(kept))))
        if dropped:
            print("Dropped: " + ", ".join("%s %s" % (n(v), k) for k, v in sorted(dropped.items(), key=lambda kv: -kv[1])) + ".")
        if not a.no_write:
            print("Wrote %s (one SYMBOL.NS|Name a line)." % a.out)
    return 0 if kept else 1


def cmd_daily(a):
    now = im.parse_now(a.now)
    offline_syms = None
    if a.offline:
        data, failed = load_offline(a.offline)
        offline_syms = sorted(set(data) | set(failed))
    symbols = read_symbols(a, offline_syms)
    if not a.offline:
        progress(a, "Fetching daily closes for %s symbols (%d spark requests)..."
                 % (n(len(symbols)), (len(symbols) + SPARK_MAX - 1) // SPARK_MAX))
        data, failed = fetch_spark(symbols, "3mo", "1d", a.pause, a)
    hits, counts, last_date = scan_daily(data, symbols, now, a.min_price, a.min_value)
    nfailed = len(symbols) - counts["fetched"]
    doc = {"created_by": "india-scanner", "created_at": im.iso(now), "mode": "daily",
           "as_of": ("%s close" % last_date.isoformat()) if last_date else None, "universe": len(symbols),
           "scanned": counts["scanned"], "failed": nfailed, "source": "offline" if a.offline else "yahoo",
           "filters": {"min_price": a.min_price, "min_value_inr": a.min_value}, "note": NOTE, "hits": hits}
    if not a.no_write:
        im.write_json(a.out, doc)
    if a.json:
        print(json.dumps(dict(doc, counts=counts), indent=2, ensure_ascii=False))
        return 0 if hits else 1
    local = im.to_ist(now)
    print("Daily scan, %s IST, closes through %s (%s, daily closes only)." % (
        local.strftime("%a %Y-%m-%d %H:%M"), last_date.isoformat() if last_date else "nothing",
        "offline file" if a.offline else "Yahoo spark"))
    print("Fetched %s of %s charts%s. %s passed the liquidity filter (%s+ and %s+ traded)%s; %s scanned." % (
        n(counts["fetched"]), n(len(symbols)), (" (%s failed or had no data)" % n(nfailed)) if nfailed else "",
        n(counts["fetched"] - counts["illiquid"]), im.inr(a.min_price, 0), crore(a.min_value),
        (", %d had under %d days" % (counts["short"], MIN_DAILY_BARS)) if counts["short"] else "",
        n(counts["scanned"])))
    if hits:
        per = [(k, sum(1 for h in hits if k in h["setups"])) for k, _ in SETUPS]
        print("%d chart%s matched a setup: %s." % (len(hits), "" if len(hits) == 1 else "s",
                                                  ", ".join("%d %s" % (c, LABEL[k]) for k, c in per if c)))
        print("Most traded first (price x volume):")
    else:
        print("No setups.")
    for h in hits[:a.show]:
        print("  %-16s %12s  RSI %5.1f  %s" % (im.display(h["symbol"]), im.inr(h["price"]), h["rsi"],
                                                ", ".join(LABEL[t] for t in h["setups"])))
    if len(hits) > a.show:
        print("  ... and %d more in the watchlist (--show N for more)." % (len(hits) - a.show))
    if not a.no_write:
        print("Wrote %s (mode daily, %d hit%s)." % (a.out, len(hits), "" if len(hits) == 1 else "s"))
    if im.calendar_note(local.date()):
        print(im.calendar_note(local.date()))
    print(NOTE + " Next: pick one chart, then /india-entry TICKER.")
    return 0 if hits else 1


def crore(x):
    x = float(x)
    if x >= CRORE:
        return "₹%s crore" % ("%g" % (x / CRORE))
    if x >= 1e5:
        return "₹%s lakh" % ("%g" % (x / 1e5))
    return im.inr(x, 0)


def cmd_orb(a):
    now = im.parse_now(a.now)
    at = im.parse_hhmm(a.at, "--at") if a.at else None
    cfg = im.read_json(a.config, "config", required=False, default={}) or {}
    until = im.parse_hhmm(a.until or cfg.get("no_entries_after") or "15:00", "--until")
    explicit_day, offline_syms = None, None
    if a.offline:
        data, failed = load_offline(a.offline)
        offline_syms = sorted(set(data) | set(failed))
        if not a.now:
            days = [im.ist_of_ts(s["t"][-1]).date() for s in data.values() if s["t"]]
            if days:
                explicit_day = max(days)
            if at is None:
                raise ScanError("offline replay: give --at HH:MM or --now \"YYYY-MM-DD HH:MM\"")
    day, cutoff = orb_window(now, at, a.or_minutes, until, explicit_day)
    symbols = read_symbols(a, offline_syms)
    confirm = None
    if not a.offline:
        today = im.to_ist(im.utc_now()).date()
        if (today - day).days > 6:
            raise ScanError("Yahoo's free 5-minute history is short: replay %s with --offline" % day.isoformat())
        rng = "1d" if day == today else "5d"
        progress(a, "Stage 1: 5-minute closes for %s symbols (%d spark requests)..."
                 % (n(len(symbols)), (len(symbols) + SPARK_MAX - 1) // SPARK_MAX))
        data, failed = fetch_spark(symbols, rng, "5m", a.pause, a)

        def confirm(sym):
            if a.pause:
                SLEEP(a.pause)
            return im.parse_chart(im.yahoo_get(im.chart_path(sym, rng, "5m")), sym)
    hits, counts, failed2 = scan_orb(data, symbols, day, cutoff, a.or_minutes, a.min_price, a.min_value,
                                     confirm, a.max_confirm)
    failed = dict(failed or {}, **failed2)
    nfailed = len([s for s in symbols if s in failed])
    doc = {"created_by": "india-scanner", "created_at": im.iso(now), "mode": "orb",
           "as_of": "%s %s IST" % (day.isoformat(), im.hm(cutoff)), "universe": len(symbols),
           "scanned": counts["scanned"], "failed": nfailed, "unconfirmed": counts["unconfirmed"],
           "source": "offline" if a.offline else "yahoo", "or_minutes": a.or_minutes, "interval": "5m",
           "filters": {"min_price": a.min_price, "min_value_inr": a.min_value}, "note": NOTE, "hits": hits}
    if not a.no_write:
        im.write_json(a.out, doc)
    if a.json:
        print(json.dumps(dict(doc, counts=counts), indent=2, ensure_ascii=False))
        return 0 if hits else 1
    print("Opening-range breakout scan, %s %s IST: %d-minute range (9:15 to %s), 5-minute bars, %s."
          % (im.day_label(day), im.ampm(cutoff), a.or_minutes, im.ampm(slot_time(day, a.or_minutes // 5)),
             "offline files" if a.offline else "Yahoo"))
    print("Fetched %s of %s charts%s; %s usable%s; %s candidates, %s confirmed with real highs and lows." % (
        n(counts["fetched"]), n(len(symbols)), (" (%s failed or had no data)" % n(nfailed)) if nfailed else "",
        n(counts["scanned"]), (" (%s under the price / traded-value floor)" % n(counts["illiquid"]))
        if counts["illiquid"] else "", n(counts["candidates"]), n(counts["confirmed"])))
    if counts["unconfirmed"]:
        print("PARTIAL: %s more candidates were not checked (only the %s most traded are; --max-confirm 0 checks "
              "all)." % (n(counts["unconfirmed"]), n(a.max_confirm)))
    if hits:
        print("%d of %s charts closed above their opening-range high by %s:" % (
            len(hits), ("the %s checked" % n(counts["confirmed"])) if counts["unconfirmed"] else n(counts["scanned"]),
            im.ampm(cutoff)))
        for h in hits[:a.show]:
            print("  %8s  %-16s %12s  range %s to %s  %+.2f%% over" % (
                h["at"], im.display(h["symbol"]), im.inr(h["price"]), im.px(h["or_low"]), im.px(h["or_high"]),
                h["pct_over"]))
        if len(hits) > a.show:
            print("  ... and %d more in the watchlist (--show N for more)." % (len(hits) - a.show))
    else:
        print("No chart closed above its opening-range high by %s." % im.ampm(cutoff))
    if not a.no_write:
        print("Wrote %s (mode orb, %d hit%s)." % (a.out, len(hits), "" if len(hits) == 1 else "s"))
    note = im.calendar_note(day)
    if note:
        print(note)
    print(NOTE + " Next: pick one chart, then /india-entry TICKER.")
    return 0 if hits else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Chart Scanner (india-scanner): daily setups and opening-range breakouts.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("universe", help="NSE index or equity list -> trader-india/universe.txt")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--index", default="nifty500", help="one of: %s" % ", ".join(sorted(INDEX_FILES)))
    g.add_argument("--all", action="store_true", help="every EQ-series stock in NSE's EQUITY_L.csv")
    p.add_argument("--offline", metavar="FILE", help="a saved index CSV or EQUITY_L.csv")
    p.add_argument("--out", default=DEFAULT_UNIVERSE)
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--json", action="store_true")

    def common(p, min_value):
        g = p.add_mutually_exclusive_group()
        g.add_argument("--symbols", help="comma-separated tickers (RELIANCE,TCS,BSE:500325)")
        g.add_argument("--watchlist", metavar="FILE", help="a watchlist.json or a text file of tickers")
        p.add_argument("--universe", help="symbol list, one SYMBOL|Name a line (default %s)" % DEFAULT_UNIVERSE)
        p.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"], help="for bare tickers (NSE)")
        p.add_argument("--limit", type=int)
        p.add_argument("--min-price", type=float, default=20.0, help="rupees (20)")
        p.add_argument("--min-value", type=float, default=min_value, help="traded value in rupees")
        p.add_argument("--offline", metavar="PATH")
        p.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 10:00"')
        p.add_argument("--out", default=DEFAULT_WATCHLIST)
        p.add_argument("--no-write", action="store_true")
        p.add_argument("--pause", type=float, default=PAUSE)
        p.add_argument("--show", type=int, default=40)
        p.add_argument("--quiet", action="store_true")
        p.add_argument("--json", action="store_true")
        p.add_argument("--holidays", default=im.HOLIDAYS_FILE, help="extra NSE holidays (a new year's list)")

    p = sub.add_parser("daily", help="daily setups from closes")
    common(p, 5 * CRORE)
    p = sub.add_parser("orb", help="opening-range breakouts so far today")
    common(p, 0.0)
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--max-confirm", type=int, default=MAX_CONFIRM)
    p.add_argument("--at", help="cut the clock at this IST time, HH:MM")
    p.add_argument("--until", help="no new entries after HH:MM IST (default: config no_entries_after, 15:00)")
    p.add_argument("--config", default=DEFAULT_CONFIG)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        if getattr(a, "holidays", None):
            im.use_holidays_file(a.holidays)
        return {"universe": cmd_universe, "daily": cmd_daily, "orb": cmd_orb}[a.cmd](a)
    except (ScanError, im.MarketError) as e:
        print("scan.py: %s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("scan.py: stopped", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
