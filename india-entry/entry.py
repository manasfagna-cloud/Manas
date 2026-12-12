#!/usr/bin/env python3
"""Entry Timer for india-entry: watches an NSE / BSE setup bar by bar and says the moment to get
in. Standard library only. Long side only. It never places an order.

    python3 entry.py check RELIANCE                       # opening-range breakout, 5-minute bars
    python3 entry.py check RELIANCE --write               # also save trader-india/entry.json
    python3 entry.py check TCS --setup level --level 3450.00
    python3 entry.py check BSE:500325 --interval 1m --min-volume-x 1.5
    python3 entry.py watch RELIANCE --until 15:00         # one line per closed bar, stops on the trigger
    python3 entry.py watchlist                            # every hit in trader-india/watchlist.json
    python3 entry.py check DEMO --offline DEMO.NS.json --now "2026-12-11 09:50"

Setups:
  orb    opening-range breakout. The range is the high and low of the first --or-minutes
         (default 15: the 09:15, 09:20 and 09:25 five-minute bars). It triggers on the first
         COMPLETED bar after the range that CLOSES above the range high. A wick is not a trigger.
  level  the first completed bar that closes above --level (a 20-day high from the scanner).
  --min-volume-x X   the trigger bar also needs X times the range bars' average volume (the
         09:15 bar carries the pre-open auction's volume, so 1.0 is already strict).

A trigger's time is the bar's CLOSE time (the 09:40 bar closes at 9:45 AM); its price is that
close. Only bars on the interval grid count (a live off-grid tick is dropped) and only once closed.

Statuses: triggered; waiting (not open yet, range forming, or no close above the level yet);
expired (no trigger by no_entries_after, default 15:00 IST, well before brokers' intraday
square-off around 15:15 to 15:25); no-data (market shut today, or no bars came back).

trader-india/config.json (optional): "no_entries_before" (09:30) and "no_entries_after" (15:00).
Data: TradingView's chart feed (Moneycontrol's if it fails) for .NS / .BO symbols, free,
unofficial and can lag.
Exit codes: check 0 = triggered, else 1. watch 0 on a trigger, else 1. watchlist 0 if any triggered.
"""

import argparse
import datetime
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

PAUSE = 0.5
GRACE = 2
SETTLE = 60
INTERVALS = {"1m": 60, "5m": 300}
DEFAULTS = {"no_entries_before": "09:30", "no_entries_after": "15:00"}
D_ENTRY = os.path.join(im.DATA_DIR, "entry.json")
D_CONFIG = os.path.join(im.DATA_DIR, "config.json")
D_WATCH = os.path.join(im.DATA_DIR, "watchlist.json")


class EntryError(Exception):
    pass


def read_config(path):
    cfg = dict(DEFAULTS)
    doc = im.read_json(path, "config", required=False, default={}) or {}
    for k in DEFAULTS:
        if doc.get(k):
            cfg[k] = doc[k]
    for k in DEFAULTS:
        im.parse_hhmm(cfg[k], k)
    return cfg


def get_chart(ysym, interval, day=None, offline=None, today=None):
    if offline:
        text = im.read_text(im.offline_chart_file(offline, ysym))
    else:
        today = today or im.to_ist(im.utc_now()).date()
        text = im.price_chart(ysym, im.chart_range(day or today, today, interval), interval)
    ser = im.parse_chart(text, ysym)
    if not im.chart_symbol_ok(ser["meta"], ysym):
        raise EntryError("the chart holds %s, not %s" % (ser["meta"].get("symbol"), ysym))
    gran = ser["meta"].get("dataGranularity")
    if gran and gran != interval:
        raise EntryError("%s has %s bars, not %s: use --interval %s" % (ysym, gran, interval, gran))
    m = ser["meta"]
    return {"symbol": ysym, "source": m.get("source") or ("offline" if offline else None), "bars": im.bars_of(ser), "prev_close": m.get("previousClose") or m.get("chartPreviousClose"),
            "data_time": m.get("regularMarketTime")}


def r2(x):
    return None if x is None else round(float(x), 2) + 0.0


def evaluate(chart, now_utc, setup="orb", or_minutes=15, interval="5m", level=None, min_volume_x=None, cfg=None):
    """Pure: the setup's status at now_utc from one session's bars."""
    cfg = cfg or dict(DEFAULTS)
    if interval not in INTERVALS:
        raise EntryError("--interval is 5m or 1m")
    step = INTERVALS[interval]
    if or_minutes <= 0 or (or_minutes * 60) % step:
        raise EntryError("--or-minutes must be a whole number of %s bars" % interval)
    if setup not in ("orb", "level"):
        raise EntryError("--setup is orb or level")
    if setup == "level" and level is None:
        raise EntryError("--setup level needs --level PRICE (for example a 20-day high)")
    n_or = or_minutes * 60 // step
    local = im.to_ist(now_utc)
    day = local.date()
    res = {"symbol": chart["symbol"], "source": chart.get("source"), "setup": setup, "side": "buy", "date": day.isoformat(), "interval": interval,
           "or_minutes": or_minutes, "now": local.strftime("%Y-%m-%d %H:%M:%S"), "status": "waiting", "phase": "",
           "reason": "", "opening_range": None, "level": None, "trigger": None, "last": None, "forming": None,
           "min_volume_x": min_volume_x, "prev_close": chart.get("prev_close"),
           "calendar_note": im.calendar_note(day), "_bars": []}
    dt = chart.get("data_time")
    res["data_time"] = im.ist_of_ts(dt).strftime("%Y-%m-%d %H:%M:%S") if dt else None
    ok, why = im.trading_day(day)
    if not ok:
        res.update(status="no-data", phase="closed", reason="the market is shut today (%s)" % why,
                   next_open=im.next_open(day))
        return res
    open_dt = datetime.datetime.combine(day, im.OPEN)
    close_dt = datetime.datetime.combine(day, im.CLOSE)
    before = datetime.datetime.combine(day, im.parse_hhmm(cfg["no_entries_before"], "no_entries_before"))
    cutoff = datetime.datetime.combine(day, im.parse_hhmm(cfg["no_entries_after"], "no_entries_after"))
    or_end = open_dt + datetime.timedelta(minutes=or_minutes)
    res.update(opens=im.hm(im.OPEN), closes=im.hm(im.CLOSE), no_entries_before=im.hm(before),
               no_entries_after=im.hm(cutoff))
    slots = im.session_slots(chart["bars"], day, step)
    bars, pending = [], None
    now_ts = im.ts_of(now_utc)
    top = max(slots) if slots else -1
    for k in sorted(slots):
        b = slots[k]
        end_ts = b["t"] + step
        if end_ts <= now_ts:
            if dt is None or dt >= end_ts or k < top or now_ts >= end_ts + SETTLE:
                bars.append(b)
            else:
                pending = b
                res["forming"] = {"bar_start": im.hm(b["ist"]), "closes": im.ampm(b["end"]), "price": r2(b["c"])}
                res["lag_note"] = ("the data's last trade is %s, before the %s bar's close: it counts once the "
                                   "feed catches up (a minute at most)" % (im.ist_of_ts(dt).strftime("%H:%M:%S"),
                                                                       im.hm(b["ist"])))
        elif b["ist"] <= local:
            res["forming"] = {"bar_start": im.hm(b["ist"]), "closes": im.ampm(b["end"]), "price": r2(b["c"])}
    res["_bars"] = bars
    res["bars_closed"] = len(bars)
    if local < open_dt:
        res.update(phase="pre-open", reason="the normal market opens at 9:15 AM IST%s" % (
            " and the %d-minute range is set at %s" % (or_minutes, im.ampm(or_end)) if setup == "orb" else ""))
        return res
    or_bars = [b for b in bars if b["slot"] < n_or]
    avg_vol = (sum(b["v"] for b in or_bars) / float(len(or_bars))) if or_bars else None
    if or_bars:
        res["opening_range"] = {"high": r2(max(b["h"] for b in or_bars)), "low": r2(min(b["l"] for b in or_bars)),
                                "minutes": or_minutes, "bars": len(or_bars), "of": n_or,
                                "complete": local >= or_end, "avg_volume": int(round(avg_vol))}
    if setup == "orb":
        if local < or_end:
            res.update(phase="forming", reason="%d of %d range bars closed; the range is set at %s"
                       % (len(or_bars), n_or, im.ampm(or_end)))
            return res
        if not or_bars:
            res.update(status="no-data", phase="open", reason="no bars came back for the opening range")
            return res
        lvl = max(b["h"] for b in or_bars)
    else:
        lvl = float(level)
    res["level"] = r2(lvl)
    first = n_or if setup == "orb" else 0
    trig, thin = None, []
    for b in bars:
        if b["slot"] < first or b["end"] < before or b["end"] > cutoff:
            continue
        if b["c"] > lvl:
            vx = (b["v"] / avg_vol) if avg_vol else None
            if min_volume_x and (vx is None or vx < min_volume_x):
                thin.append(b)
                continue
            trig = b
            break
    last = bars[-1] if bars else None
    if last:
        res["last"] = {"bar_start": im.hm(last["ist"]), "close": r2(last["c"]),
                       "vs_level_pct": r2(100.0 * (last["c"] / lvl - 1))}
    what = "the range high" if setup == "orb" else "the level"
    if trig:
        vx = (trig["v"] / avg_vol) if avg_vol else None
        res.update(status="triggered", phase="open" if local < close_dt else "after-close",
                   reason="the %s bar closed above %s" % (im.hm(trig["ist"]), what))
        res["trigger"] = {"time": im.ampm(trig["end"]), "close_time": im.hm(trig["end"]),
                          "bar_start": im.hm(trig["ist"]), "bar_index": trig["slot"], "price": r2(trig["c"]),
                          "volume": trig["v"], "volume_x": r2(vx), "pct_over": r2(100.0 * (trig["c"] / lvl - 1))}
        res["minutes_since"] = int((local - trig["end"]).total_seconds() // 60)
        if dt and dt < im.ts_of(im.ist_to_utc(trig["end"])):
            res["data_note"] = ("the data's last trade is %s, before this bar closed: its close can still move a tick"
                                % im.ist_of_ts(dt).strftime("%H:%M:%S"))
        return res
    if not bars:
        res.update(status="no-data", phase="open", reason="no bars came back for %s yet" % day.isoformat())
        return res
    if local >= cutoff and not (pending and pending["end"] <= cutoff):
        res.update(status="expired", phase="after-close" if local >= close_dt else "after-cutoff",
                   reason="no close above %s %s by %s, the last time for a new entry" % (
                       what, im.inr(lvl), im.hm(cutoff)))
        return res
    res["phase"] = "open"
    if last["c"] > lvl and last in thin:
        res["reason"] = "the %s bar closed above at %s but on %.2fx the range's volume, under your %.2fx" % (
            im.hm(last["ist"]), im.inr(last["c"]), last["v"] / avg_vol if avg_vol else 0, min_volume_x)
    elif last["c"] > lvl and last["end"] < before:
        res["reason"] = "the %s bar closed above at %s, but no entries before %s (config)" % (
            im.hm(last["ist"]), im.inr(last["c"]), im.hm(before))
    else:
        gap = lvl - last["c"]
        res["reason"] = "last close %s (%s bar), %s %s %s %s (%+.2f%%)" % (
            im.inr(last["c"]), im.hm(last["ist"]), im.inr(abs(gap)), "under" if gap >= 0 else "over", what,
            im.inr(lvl), 100.0 * (last["c"] / lvl - 1))
    return res


def public(res):
    return {k: v for k, v in res.items() if not k.startswith("_")}


def entry_doc(res, now_utc):
    t = res.get("trigger") or {}
    orr = res.get("opening_range")
    return {"created_by": "india-entry", "symbol": res["symbol"], "exchange": im.exchange_of(res["symbol"]),
            "setup": res["setup"], "side": "buy", "date": res["date"], "status": res["status"], "time": t.get("time"),
            "bar_start": t.get("bar_start"), "bar_index": t.get("bar_index"), "price": t.get("price"),
            "level": res.get("level"), "interval": res["interval"],
            "opening_range": {"high": orr["high"], "low": orr["low"], "minutes": orr["minutes"]} if orr else None,
            "source": res.get("source") or "offline", "checked_at": im.iso(now_utc), "reason": res.get("reason")}


LABEL = {"triggered": "TRIGGERED", "waiting": "WAITING", "expired": "EXPIRED", "no-data": "NO DATA"}
PHASE_LABEL = {"pre-open": "NOT OPEN YET", "forming": "RANGE FORMING", "closed": "MARKET SHUT"}
SHORT = {"pre-open": "not open", "forming": "forming", "closed": "shut"}


def describe(res):
    when = datetime.datetime.strptime(res["now"], "%Y-%m-%d %H:%M:%S")
    setup = ("opening-range breakout (%d-minute range)" % res["or_minutes"]) if res["setup"] == "orb" else (
        "close above %s" % im.inr(res["level"]) if res["level"] is not None else "close above a level")
    head = "%s  %s %s IST  %s on %s bars (%s, free, can lag)" % (
        im.display(res["symbol"]), when.strftime("%a %Y-%m-%d"), when.strftime("%H:%M"), setup,
        "5-minute" if res["interval"] == "5m" else "1-minute", im.source_label([res.get("source")]))
    out = [head]
    orr = res.get("opening_range")
    if orr:
        end = datetime.datetime.combine(when.date(), im.OPEN) + datetime.timedelta(minutes=orr["minutes"])
        out.append("Opening range 9:15-%s: high %s, low %s (%d of %d bars%s)." % (
            "%d:%02d" % (end.hour, end.minute), im.inr(orr["high"]), im.inr(orr["low"]), orr["bars"], orr["of"],
            "" if orr["complete"] else ", still forming"))
    t = res.get("trigger")
    if t:
        out.append("TRIGGERED %s at %s: the %s bar (bar %d) closed above %s %s (%+.2f%%%s)." % (
            t["time"], im.inr(t["price"]), t["bar_start"], t["bar_index"],
            "the range high" if res["setup"] == "orb" else "the level", im.inr(res["level"]), t["pct_over"],
            (", %.2fx the range's volume" % t["volume_x"]) if res.get("min_volume_x") and t.get("volume_x") else ""))
        step = INTERVALS[res["interval"]] // 60
        late = res.get("minutes_since", 0) > step
        if late and res.get("last"):
            out.append("That was %d minutes ago; the last close is %s (%s bar). A late entry is a different trade: "
                       "the price, the stop distance and the odds have moved." % (
                           res["minutes_since"], im.inr(res["last"]["close"]), res["last"]["bar_start"]))
        if res.get("data_note"):
            out.append(res["data_note"] + ".")
        out.append("Nothing was placed." if late else
                   "This is the moment to get in, if you take the trade. Nothing was placed.")
        out.append("Next: set the stop and target BEFORE you buy: /india-exit (exit.py plan --write).")
    else:
        label = PHASE_LABEL.get(res["phase"]) or LABEL.get(res["status"], res["status"].upper())
        out.append("%s  %s." % (label, res["reason"]))
        f = res.get("forming")
        if res.get("lag_note") and res["status"] == "waiting":
            out.append(res["lag_note"] + ".")
        elif f and res["status"] == "waiting" and res["phase"] in ("open", "forming"):
            out.append("The %s bar is still forming (%s so far, closes %s); it does not count until it closes." % (
                f["bar_start"], im.inr(f["price"]), f["closes"]))
        if res["status"] == "expired":
            out.append("No entry on this setup today. Nothing was placed.")
        if res.get("next_open"):
            out.append("Next open: %s IST." % res["next_open"])
    if res.get("calendar_note"):
        out.append(res["calendar_note"])
    return out


def bar_line(b, res):
    orr = res.get("opening_range") or {}
    lvl, t = res.get("level"), res.get("trigger")
    n_or = orr.get("of") or 0
    if res["setup"] == "orb" and b["slot"] < n_or:
        seen = [x for x in res["_bars"] if x["slot"] <= b["slot"]]
        note = "range so far %s to %s" % (im.px(min(x["l"] for x in seen)), im.px(max(x["h"] for x in seen)))
        if b["slot"] == n_or - 1:
            note = "opening range set: high %s, low %s" % (im.inr(orr["high"]), im.inr(orr["low"]))
    elif t and t["bar_index"] == b["slot"]:
        note = "TRIGGERED: closed above %s (%+.2f%%). Get in now if you take it: %s, %s" % (
            im.inr(lvl), t["pct_over"], t["time"], im.inr(t["price"]))
    elif lvl is None:
        note = ""
    elif b["c"] > lvl:
        note = "above %s" % im.inr(lvl)
        if res.get("min_volume_x") and orr.get("avg_volume"):
            note += ", but volume %.2fx is under %.2fx" % (b["v"] / float(orr["avg_volume"]), res["min_volume_x"])
        elif b["end"] < datetime.datetime.combine(b["ist"].date(), im.parse_hhmm(res["no_entries_before"])):
            note += ", but no entries before %s" % res["no_entries_before"]
    else:
        note = "%s under %s" % (im.inr(lvl - b["c"]), im.inr(lvl))
    return "%5s bar  closed %s  %s" % (im.hm(b["ist"]), im.inr(b["c"]), note)


class SimClock(object):
    """A clock that moves only when it sleeps: replays a day without waiting."""

    def __init__(self, start):
        self.t = start

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += datetime.timedelta(seconds=max(1, int(round(seconds))))


def watch_loop(provider, clock, sleep, emit, opts, every=30, until=None, max_errors=5, on_trigger=None):
    """Poll bar by bar until a trigger (0), expiry, the close or --until (1)."""
    step = INTERVALS[opts.get("interval", "5m")]
    printed, errors, said_pre, first, next_fetch = -1, 0, False, True, None
    while True:
        now = clock()
        if next_fetch is not None and now < next_fetch:
            sleep(max(1, min(every, (next_fetch - now).total_seconds())))
            continue
        local = im.to_ist(now)
        day = local.date()
        if not im.session(day):
            emit("%s: market shut today (%s). Nothing to watch." % (day.isoformat(), im.trading_day(day)[1]))
            return 1, None
        open_dt = datetime.datetime.combine(day, im.OPEN)
        close_dt = datetime.datetime.combine(day, im.CLOSE)
        if local < open_dt + datetime.timedelta(seconds=step):
            if not said_pre:
                emit("%s IST  %s: watching from the first bar's close at %s." % (
                    local.strftime("%H:%M"), "not open yet" if local < open_dt else "open, no bar closed yet",
                    im.ampm(open_dt + datetime.timedelta(seconds=step))))
                said_pre = True
            next_fetch = im.ist_to_utc(open_dt) + datetime.timedelta(seconds=step + GRACE)
            continue
        try:
            chart = provider(now)
            errors = 0
        except (EntryError, im.MarketError) as e:
            errors += 1
            emit("%s IST  could not read bars: %s" % (local.strftime("%H:%M:%S"), e))
            if errors >= max_errors:
                emit("Stopping after %d failed reads in a row." % errors)
                return 1, None
            next_fetch = now + datetime.timedelta(seconds=every)
            continue
        res = evaluate(chart, now, **opts)
        bars, lines, fresh = res["_bars"], describe(res), first
        if first:
            emit(lines[0])
            if len(lines) > 1 and lines[1].startswith("Opening range"):
                emit(lines[1])
            if bars and not res.get("trigger"):
                emit(bar_line(bars[-1], res))
            printed = bars[-1]["slot"] if bars else -1
            first = False
        else:
            for b in bars:
                if b["slot"] > printed:
                    emit(bar_line(b, res))
                    printed = b["slot"]
        if res["status"] == "triggered":
            for line in lines[1:]:
                if line.startswith("Opening range") or (line.startswith("TRIGGERED") and not fresh):
                    continue
                emit(line)
            if on_trigger:
                on_trigger(res, now)
            return 0, res
        if res["status"] == "expired" or local >= close_dt:
            emit("EXPIRED  %s." % (res["reason"] or "the market closed without a trigger"))
            return 1, res
        if until and local >= until:
            emit("Stopped at --until %s without a trigger. %s." % (im.hm(until), res["reason"]))
            return 1, res
        cur = int((local - open_dt).total_seconds()) // step
        behind = (not bars) or bars[-1]["slot"] < cur - 1
        wait = every if behind else (open_dt + datetime.timedelta(seconds=(cur + 1) * step + GRACE) - local).total_seconds()
        cutoff = datetime.datetime.combine(day, im.parse_hhmm(res.get("no_entries_after") or "15:00"))
        for stop_at in (until, cutoff, close_dt):
            if stop_at and stop_at > local:
                wait = min(wait, (stop_at - local).total_seconds())
        next_fetch = now + datetime.timedelta(seconds=max(1, wait))


def _opts(a, cfg):
    if a.side in ("sell", "short"):
        raise EntryError("this pack plans longs only: no short entries. Watch for a buy instead.")
    if a.setup == "orb" and a.level is not None:
        raise EntryError("--level is for --setup level (an orb's level is its range high)")
    if a.min_volume_x is not None and a.min_volume_x <= 0:
        raise EntryError("--min-volume-x must be above 0")
    if a.level is not None and a.level <= 0:
        raise EntryError("--level must be a price above 0")
    return {"setup": a.setup, "or_minutes": a.or_minutes, "interval": a.interval, "level": a.level,
            "min_volume_x": a.min_volume_x, "cfg": cfg}


def _load(a, ysym, now):
    real_today = im.to_ist(im.utc_now()).date()
    if a.offline and now is None:
        ch = get_chart(ysym, a.interval, offline=a.offline)
        return ch, (im.utc_of(ch["data_time"]) if ch.get("data_time") else im.utc_now())
    now = now or im.utc_now()
    return get_chart(ysym, a.interval, im.to_ist(now).date(), a.offline, real_today), now


def cmd_check(a):
    cfg = read_config(a.config)
    opts = _opts(a, cfg)
    ysym = im.normalize(a.symbol, a.exchange)
    chart, now = _load(a, ysym, im.parse_now(a.now) if a.now else None)
    res = evaluate(chart, now, **opts)
    if a.write:
        im.write_json(a.write, entry_doc(res, now))
    if a.json:
        print(json.dumps(public(res), indent=2, ensure_ascii=False))
    else:
        print("\n".join(describe(res)))
        if a.write:
            print("Wrote %s (status %s)." % (a.write, res["status"]))
    return 0 if res["status"] == "triggered" else 1


def cmd_watch(a):
    cfg = read_config(a.config)
    opts = _opts(a, cfg)
    ysym = im.normalize(a.symbol, a.exchange)
    if a.every <= 0:
        raise EntryError("--every must be above 0 seconds")
    start = im.parse_now(a.now) if a.now else None
    if a.offline or start is not None:
        if start is None:
            start = _load(a, ysym, None)[1]
        clock = SimClock(start)
        now_fn, sleep_fn = clock.now, clock.sleep
    else:
        now_fn, sleep_fn = im.utc_now, time.sleep
    real_today = im.to_ist(im.utc_now()).date()

    def provider(now):
        return get_chart(ysym, a.interval, im.to_ist(now).date(), a.offline, real_today)

    until = None
    if a.until:
        until = datetime.datetime.combine(im.to_ist(now_fn()).date(), im.parse_hhmm(a.until, "--until"))

    def on_trigger(res, now):
        im.write_json(a.out, entry_doc(res, now))
        print("Wrote %s." % a.out, flush=True)

    code, _ = watch_loop(provider, now_fn, sleep_fn, lambda s: print(s, flush=True), opts, every=a.every,
                         until=until, on_trigger=on_trigger)
    return code


def cmd_watchlist(a):
    cfg = read_config(a.config)
    opts = _opts(a, cfg)
    doc = im.read_json(a.watchlist, "watchlist (run /india-scanner first)")
    hits = [h for h in (doc.get("hits") or []) if isinstance(h, dict) and h.get("symbol")]
    if not hits:
        raise EntryError("no hits in %s: the scanner found nothing to watch" % a.watchlist)
    if a.offline and not os.path.isdir(a.offline):
        raise EntryError("watchlist --offline wants a folder of <SYMBOL>.json files")
    now = im.parse_now(a.now) if a.now else None
    rows = []
    for i, h in enumerate(hits):
        sym = str(h["symbol"])
        o = dict(opts)
        if a.setup == "level" and o["level"] is None:
            o["level"] = h.get("level")
        try:
            ysym = im.normalize(sym, a.exchange)
            if a.setup == "level" and o["level"] is None:
                raise EntryError("needs a level: --level PRICE or a \"level\" in the watchlist")
            if i and not a.offline:
                time.sleep(PAUSE)
            chart, when = _load(a, ysym, now)
            rows.append((ysym, evaluate(chart, when, **o), None))
        except (EntryError, im.MarketError) as e:
            rows.append((sym, None, str(e)))
    if a.json:
        print(json.dumps([{"symbol": s, "result": public(r) if r else None, "error": e} for s, r, e in rows],
                         indent=2, ensure_ascii=False))
    else:
        print("%-16s  %-9s  %-8s  %-11s  %-11s  %-11s  %s" % ("SYMBOL", "STATUS", "TIME", "PRICE", "LEVEL", "LAST",
                                                            "VS LEVEL"))
        for s, r, e in rows:
            if e:
                print("%-16s  error: %s" % (s, e))
                continue
            t, last = r.get("trigger") or {}, r.get("last") or {}
            status = "triggered" if r["status"] == "triggered" else SHORT.get(r["phase"], r["status"])
            print("%-16s  %-9s  %-8s  %-11s  %-11s  %-11s  %s" % (
                im.display(s), status[:9], t.get("time") or "-", im.px(t["price"]) if t else "-",
                im.px(r["level"]) if r.get("level") is not None else "-", im.px(last["close"]) if last else "-",
                ("%+.2f%%" % last["vs_level_pct"]) if last.get("vs_level_pct") is not None else "-"))
        nt = sum(1 for _, r, _ in rows if r and r["status"] == "triggered")
        print("%d of %d triggered. Pick one, then: entry.py check <TICKER> --write, and /india-exit." % (nt, len(rows)))
        print("Free, unofficial bars that can lag. Nothing was placed.")
    return 0 if any(r and r["status"] == "triggered" for _, r, _ in rows) else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="Entry Timer (india-entry): watches a setup bar by bar.")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--setup", choices=["orb", "level"], default="orb")
        p.add_argument("--or-minutes", type=int, default=15)
        p.add_argument("--interval", choices=["5m", "1m"], default="5m")
        p.add_argument("--level", type=float)
        p.add_argument("--min-volume-x", type=float)
        p.add_argument("--side", default="buy", choices=["buy", "long", "sell", "short"])
        p.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"], help="for bare tickers (NSE)")
        p.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 09:50"')
        p.add_argument("--offline", metavar="PATH", help="saved chart JSON (or a raw {s, t, o, h, l, c, v} answer), or a folder of them")
        p.add_argument("--config", default=D_CONFIG)
        p.add_argument("--holidays", default=im.HOLIDAYS_FILE)

    p = sub.add_parser("check", help="the setup's status right now")
    p.add_argument("symbol")
    common(p)
    p.add_argument("--write", nargs="?", const=D_ENTRY, metavar="PATH")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("watch", help="poll bar by bar until it triggers or expires")
    p.add_argument("symbol")
    common(p)
    p.add_argument("--every", type=float, default=30)
    p.add_argument("--until", help="stop at this IST time (HH:MM)")
    p.add_argument("--out", default=D_ENTRY)
    p = sub.add_parser("watchlist", help="check every hit in trader-india/watchlist.json")
    common(p)
    p.add_argument("--watchlist", default=D_WATCH)
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        im.use_holidays_file(a.holidays)
        return {"check": cmd_check, "watch": cmd_watch, "watchlist": cmd_watchlist}[a.cmd](a)
    except (EntryError, im.MarketError) as e:
        print("entry.py: %s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("entry.py: stopped.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
