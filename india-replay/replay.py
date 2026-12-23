#!/usr/bin/env python3
"""Replay for india-replay (the Time Machine, for NSE / BSE). Standard library only.

Replays a planned intraday trade before you risk a rupee: 10,000 simulated runs of the rest of
the session from your entry, plus the same rule on every past session in the data.

    python3 replay.py run                          # trader-india/plan.json, 10,000 replays, seed 19
    python3 replay.py run --write                  # also save trader-india/replay.json
    python3 replay.py run --until 15:10            # end each replay at your flat-by time
    python3 replay.py run --symbol RELIANCE --date 2026-12-11 --entry 1266.30 \\
        --stop 1256.20 --target 1276.40 --entry-time "9:45 AM"
    python3 replay.py chart --from                 # ASCII fan chart of the saved run

How it works:
  1. Fetch 60 days of 5-minute bars (TradingView, Moneycontrol if it fails). Keep only FULL
     sessions before the plan's date: all 75 bars, 09:15 to 15:30 IST. Short days (a halt, a
     missing bar, a special session) and the plan's own day are left out.
  2. The pool: for every bar slot 1..74, each past session's bar as ratios to the previous bar's
     close: (open, high, low, close) / prev close.
  3. One replay starts at the entry price. For each bar left it picks slot j = i +- --window
     (2), then one past bar from pool[j], and scales it to the current price. The stop is checked
     before the target in every bar, so a bar that touches both counts as the stop.
  4. Outcomes: target first, stop first, or neither (still open at --until, default 15:30).
     green = target first, or above the entry at --until. R = the target's R at the target, -1 at
     the stop, else (price at --until - entry) / risk. A gap through the stop still counts -1R; a
     real fill can be worse, and a stock frozen at its circuit limit may not fill at all.
  5. History: the plan's own rule (orb with the same range length, stop rule and target R, stops
     on the NSE tick grid) on every one of those past full sessions.
  6. Charges: the statutory intraday charges on a round trip at the entry price, as a share of
     the risk, so a plan whose stop is a few ticks away shows how much the costs eat.

The verdict compares the target's share of the replays that hit one side with the break-even
share at the plan's R, 1 / (1 + R): under 5 points "Close to a coin flip" (1R) or "Close to
break-even", 5 to 15 "Leans toward", 15 or more "Strongly toward". Same plan, data and --seed:
same numbers on any machine. A simulation from the stock's own last 60 days is not a prediction:
results, news, circuit limits and halts can do what those days never did.
"""

import argparse
import datetime
import json
import math
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

N = im.SESSION_BARS
MIN_SESSIONS = 20
SAMPLE_PATHS = 160
BAND_PATHS = 2000
BAND_Q = (0.05, 0.25, 0.5, 0.75, 0.95)
HIST_BINS = 24
COIN_FLIP, STRONG, MANY_NEITHER = 0.05, 0.15, 0.40
D_PLAN = os.path.join(im.DATA_DIR, "plan.json")
D_OUT = os.path.join(im.DATA_DIR, "replay.json")
D_CONFIG = os.path.join(im.DATA_DIR, "config.json")


class TMError(Exception):
    pass


def minutes(t):
    return t.hour * 60 + t.minute


# ---------------------------------------------------------------- data

def fetch_text(ysym, offline):
    if offline:
        return im.read_text(im.offline_chart_file(offline, ysym, ("-60d5m", "")))
    return im.price_chart(ysym, "60d", "5m")


def parse_bars(ser, now_utc):
    """Regular-session 5-minute bars, complete by the earlier of --now and the data's own time."""
    as_of = now_utc
    rmt = ser["meta"].get("regularMarketTime")
    if isinstance(rmt, (int, float)) and im.utc_of(rmt) < as_of:
        as_of = im.utc_of(rmt)
    dropped = {"no_price": 0, "off_grid": 0, "not_complete": 0, "outside_hours": 0}
    bars = {}
    for i, ts in enumerate(ser["t"]):
        o, h, l, c, v = ser["o"][i], ser["h"][i], ser["l"][i], ser["c"][i], ser["v"][i]
        if ts is None or None in (o, h, l, c):
            dropped["no_price"] += 1
            continue
        ts = int(ts)
        if ts % im.BAR:
            dropped["off_grid"] += 1
            continue
        local = im.ist_of_ts(ts)
        m = minutes(local) - im.OPEN_MIN
        if m < 0 or m >= N * 5:
            dropped["outside_hours"] += 1
            continue
        if im.utc_of(ts + im.BAR) > as_of:
            dropped["not_complete"] += 1
            continue
        bars[ts] = {"date": local.date().isoformat(), "slot": m // 5, "start": local.strftime("%H:%M"),
                    "o": o, "h": h, "l": l, "c": c, "v": v or 0}
    return [bars[t] for t in sorted(bars)], dropped


def split_sessions(bars):
    days = {}
    for b in bars:
        days.setdefault(b["date"], {})[b["slot"]] = b
    return days


# NSE's first closing auction: stocks with futures and options stopped normal trading at 15:15.
EARLY_END = ("2026-08-03", "2026-12-04")


def full_sessions(days, before):
    """Whole past days. A day that stopped at 15:15 for the closing auction counts too, its last
    bars held flat at the last traded price."""
    full, short = [], []
    for d in sorted(days):
        if d >= before:
            continue
        s = days[d]
        if EARLY_END[0] <= str(d) <= EARLY_END[1] and all(i in s for i in range(N - 3)):
            s = dict(s)
            for i in range(N - 3, N):
                c = s[i - 1]["c"]
                s.setdefault(i, dict(s[i - 1], slot=i, o=c, h=c, l=c, c=c))
        if len(s) == N:
            full.append((d, [s[i] for i in range(N)]))
        else:
            short.append({"date": d, "bars": len(s)})
    return full, short


# ---------------------------------------------------------------- the simulation

def build_pool(sessions):
    pool = [[] for _ in range(N)]
    for _, S in sessions:
        for i in range(1, N):
            pc = S[i - 1]["c"]
            pool[i].append((S[i]["o"] / pc, S[i]["h"] / pc, S[i]["l"] / pc, S[i]["c"] / pc))
    return pool


def pct(a, q):
    return a[min(len(a) - 1, int(q * len(a)))]


def simulate(pool, entry, stop, target, k, last, replays=10000, seed=19, window=2):
    risk = entry - stop
    r_target = round((target - entry) / risk, 4)

    def slot(rng, i):
        return i if window == 0 else min(N - 1, max(1, i + rng.randint(-window, window)))

    rng = random.Random(seed)
    outcomes, closes, paths = [], [], []
    for n in range(replays):
        p, outcome, keep, path = entry, None, n < SAMPLE_PATHS, [entry]
        for i in range(k + 1, last + 1):
            o, h, l, c = rng.choice(pool[slot(rng, i)])
            if outcome is None:
                if p * l <= stop:
                    outcome = "stop"
                elif p * h >= target:
                    outcome = "target"
            p = p * c
            if keep:
                path.append(round(p, 2))
        outcomes.append(outcome or "close")
        closes.append(p)
        if keep:
            paths.append(path)
    cnt = {x: outcomes.count(x) for x in ("target", "stop", "close")}
    green = sum(1 for o, p in zip(outcomes, closes) if o == "target" or (o == "close" and p > entry))
    Rs = [r_target if o == "target" else -1.0 if o == "stop" else (p - entry) / risk for o, p in zip(outcomes, closes)]
    srt = sorted(closes)
    rng = random.Random(seed)
    allp = []
    for _ in range(BAND_PATHS):
        p, path = entry, [entry]
        for i in range(k + 1, last + 1):
            p *= rng.choice(pool[slot(rng, i)])[3]
            path.append(p)
        allp.append(path)
    bands = []
    for j in range(last - k + 1):
        col = sorted(pp[j] for pp in allp)
        bands.append([round(pct(col, q), 2) for q in BAND_Q])
    lo_, hi_ = pct(srt, 0.01), pct(srt, 0.99)
    W = (hi_ - lo_) / HIST_BINS
    bins = [0] * HIST_BINS
    for c in srt:
        b = int((c - lo_) / W) if W > 0 else 0
        if 0 <= b < HIST_BINS:
            bins[b] += 1
    return {"replays": replays, "seed": seed, "window": window, "bars_left": last - k,
            "p_target": round(cnt["target"] / replays, 4), "p_stop": round(cnt["stop"] / replays, 4),
            "p_neither": round(cnt["close"] / replays, 4), "p_green": round(green / replays, 4),
            "median_close": round(pct(srt, 0.5), 2), "p5_close": round(pct(srt, 0.05), 2),
            "p95_close": round(pct(srt, 0.95), 2), "avg_R": round(statistics.mean(Rs), 3),
            "r_at_target": r_target, "band_paths": BAND_PATHS, "bands": bands, "sample_paths": paths,
            "hist": {"lo": round(lo_, 2), "hi": round(hi_, 2), "bins": bins}}


# ---------------------------------------------------------------- history

def opening_range(S, n):
    rows = [S[i] for i in range(n)]
    return max(b["h"] for b in rows), min(b["l"] for b in rows)


def rule_stop(rule, oh, ol, entry, tick=None):
    tk = im.tick_for(entry, tick)
    r = rule["stop_rule"]
    if r == "or_mid":
        raw = (oh + ol) / 2
    elif r == "or_low":
        raw = ol
    else:
        raw = entry * (1 - rule["stop_pct"] / 100.0)
    return float(im.tick_down(raw, tk))


def history_replay(sessions, rule, last, tick=None):
    n = rule["or_minutes"] // 5
    trades = []
    for d, S in sessions:
        oh, ol = opening_range(S, n)
        kk = next((i for i in range(n, last + 1) if S[i]["c"] > oh), None)
        if kk is None:
            continue
        e = round(S[kk]["c"], 2)
        s = rule_stop(rule, oh, ol, e, tick)
        risk = e - s
        if risk <= 0:
            continue
        t = float(im.tick_near(e + rule["target_r"] * risk, im.tick_for(e, tick)))
        oc = None
        for b in S[kk + 1:last + 1]:
            if b["l"] <= s:
                oc = "stop"
                break
            if b["h"] >= t:
                oc = "target"
                break
        cl = S[last]["c"]
        R = (t - e) / risk if oc == "target" else -1.0 if oc == "stop" else (cl - e) / risk
        trades.append({"date": d, "time": im.clock12(im.OPEN_MIN + 5 * (kk + 1)), "entry": e, "stop": s,
                       "target": t, "outcome": oc or "close", "R": round(R, 2)})
    return {"sessions": len(sessions), "triggered": len(trades),
            "target": sum(1 for x in trades if x["outcome"] == "target"),
            "stop": sum(1 for x in trades if x["outcome"] == "stop"),
            "close": sum(1 for x in trades if x["outcome"] == "close"),
            "green": sum(1 for x in trades if x["R"] > 0),
            "avg_R": round(statistics.mean(x["R"] for x in trades), 3) if trades else None,
            "rule": rule, "trades": trades}


# ---------------------------------------------------------------- the plan

def _num(v, what):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise TMError("the plan needs a number for %s, got %r" % (what, v))
    if not x > 0 or math.isinf(x):
        raise TMError("the plan's %s must be a positive price, got %r" % (what, v))
    return x


def load_plan(a, now_utc):
    if a.symbol:
        missing = [f for f in ("entry", "stop", "target", "entry_time") if getattr(a, f) is None]
        if missing:
            raise TMError("with --symbol also give %s" % ", ".join("--" + m.replace("_", "-") for m in missing))
        raw = {"symbol": im.normalize(a.symbol, a.exchange), "side": "buy",
               "date": a.date or im.to_ist(now_utc).date().isoformat(), "entry": a.entry, "stop": a.stop,
               "target": a.target, "entry_time": a.entry_time, "setup": a.setup,
               "opening_range": {"minutes": a.or_minutes}, "stop_rule": a.stop_rule, "interval": "5m",
               "tick": a.tick}
        return normalize_plan(raw, "flags")
    raw = im.read_json(a.plan, "plan (run /india-exit first, or pass --symbol --date --entry --stop --target "
                               "--entry-time)")
    if not isinstance(raw, dict):
        raise TMError("%s is not a plan" % a.plan)
    return normalize_plan(raw, a.plan)


def normalize_plan(raw, src="flags"):
    sym = im.normalize(raw.get("symbol") or "")
    if str(raw.get("side") or "buy").lower() not in ("buy", "long"):
        raise TMError("this pack replays longs only")
    if str(raw.get("interval") or "5m") != "5m":
        raise TMError("5-minute bars only: 60 days of 5-minute bars, but only about a week of 1-minute bars")
    try:
        date = datetime.date.fromisoformat(str(raw.get("date") or "")).isoformat()
    except ValueError:
        raise TMError("the plan needs a date like 2026-12-11, got %r" % raw.get("date"))
    entry, stop, target = (_num(raw.get(k), k) for k in ("entry", "stop", "target"))
    if not stop < entry < target:
        raise TMError("a buy needs stop < entry < target (got stop %s, entry %s, target %s)" % (stop, entry, target))
    k = None
    if raw.get("entry_time"):
        close_min = minutes(im.parse_clock(raw["entry_time"], "entry_time"))
        if (close_min - im.OPEN_MIN) % 5:
            raise TMError("entry_time %s is not on the 5-minute grid (use the bar's close, e.g. 9:45 AM)"
                          % raw["entry_time"])
        k = (close_min - im.OPEN_MIN) // 5 - 1
    if raw.get("entry_bar") is not None:
        kb = int(raw["entry_bar"])
        if k is not None and kb != k:
            raise TMError("the plan disagrees with itself: entry_bar %d but entry_time %s is bar %d"
                          % (kb, raw["entry_time"], k))
        k = kb
    if k is None:
        raise TMError("the plan needs entry_time (the entry bar's close, e.g. 9:45 AM) or entry_bar")
    if not 0 <= k <= N - 2:
        raise TMError("the entry must close between 9:20 AM and 3:25 PM to leave bars to replay")
    orng = raw.get("opening_range") or {}
    or_min = int(orng.get("minutes", 15) if isinstance(orng, dict) else 15)
    if or_min < 5 or or_min % 5 or or_min >= 375:
        raise TMError("opening_range.minutes must be a multiple of 5 (got %s)" % or_min)
    risk = entry - stop
    return {"symbol": sym, "side": "buy", "date": date, "setup": str(raw.get("setup") or "orb"), "entry": entry,
            "entry_time": im.clock12(im.OPEN_MIN + 5 * (k + 1)), "entry_bar": k, "stop": stop, "target": target,
            "risk_per_share": round(risk, 2), "target_r": round((target - entry) / risk, 2),
            "opening_range": dict(orng, minutes=or_min) if isinstance(orng, dict) else {"minutes": or_min},
            "stop_rule": str(raw.get("stop_rule") or "auto"), "interval": "5m", "tick": raw.get("tick"),
            "flat_by": raw.get("flat_by"), "from": src}


def resolve_rule(plan, entry_day):
    if plan["setup"].lower() != "orb":
        return None
    n = plan["opening_range"]["minutes"] // 5
    rule = {"setup": "orb", "or_minutes": plan["opening_range"]["minutes"], "stop_rule": plan["stop_rule"],
            "target_r": plan["target_r"], "stop_pct": round(100.0 * plan["risk_per_share"] / plan["entry"], 4)}
    if rule["stop_rule"] == "auto":
        rule["stop_rule"] = "pct"
        if all(i in entry_day for i in range(n)):
            oh, ol = opening_range(entry_day, n)
            for name in ("or_mid", "or_low"):
                if abs(rule_stop(dict(rule, stop_rule=name), oh, ol, plan["entry"], plan.get("tick")) - plan["stop"]) < 0.005:
                    rule["stop_rule"] = name
                    break
    elif rule["stop_rule"] not in ("or_mid", "or_low"):
        rule["stop_rule"] = "pct"
    if rule["stop_rule"] != "pct":
        del rule["stop_pct"]
    return rule


# ---------------------------------------------------------------- the run

def _until12(mc):
    return im.clock12(minutes(im.parse_hhmm(mc.get("until") or "15:30")))


def lean(mc):
    pt, ps = mc["p_target"], mc["p_stop"]
    if pt + ps <= 0:
        return None
    r = mc.get("r_at_target") or 1.0
    share, even = pt / (pt + ps), 1.0 / (1.0 + r)
    return share - even, share, even


def verdict(mc):
    pt, ps = mc["p_target"], mc["p_stop"]
    lv = lean(mc)
    if lv is None:
        return "No replay reached the target or the stop by %s: the price at %s decides every one." % (
            _until12(mc), _until12(mc))
    d, share, even = lv
    r = mc.get("r_at_target") or 1.0
    one_r = abs(r - 1.0) < 0.005
    if abs(d) < COIN_FLIP:
        head = "Close to a coin flip" if one_r else "Close to break-even"
    elif abs(d) < STRONG:
        head = "Leans toward the target" if d > 0 else "Leans toward the stop"
    else:
        head = "Strongly toward the target" if d > 0 else "Strongly toward the stop"
    odds = "target first %.1f %% vs stop first %.1f %%" % (100 * pt, 100 * ps)
    if one_r:
        return "%s: %s." % (head, odds)
    return ("%s: at %gR the target has to come first in %.0f %% of the replays that hit one side; it did in "
            "%.0f %% (%s)." % (head, round(r, 2), 100 * even, 100 * share, odds))


def verdict_notes(mc, cost_r=None):
    notes = []
    lv = lean(mc)
    if mc.get("p_neither", 0) > MANY_NEITHER and lv is not None:
        notes.append("%.1f %% of the replays hit neither by %s; the price at %s decides those."
                     % (100 * mc["p_neither"], _until12(mc), _until12(mc)))
    avg = mc.get("avg_R")
    if lv and abs(lv[0]) >= COIN_FLIP and avg and (avg > 0) != (lv[0] > 0):
        notes.append("Average R is %+.3f all the same: the replays that hit neither pull it the other way." % avg)
    if cost_r is not None and avg is not None and avg > 0 and avg - cost_r <= 0:
        notes.append("Charges of about %.2fR a round trip are larger than the %+.3fR average: after costs it is "
                     "negative." % (cost_r, avg))
    return notes


def time_machine(text, plan, now_utc, replays=10000, seed=19, window=2, until=None, source=None, cfg=None):
    if not 1 <= replays <= 1000000:
        raise TMError("--replays must be between 1 and 1,000,000")
    if not 0 <= window <= 10:
        raise TMError("--window must be between 0 and 10 bars")
    sym = plan["symbol"]
    ser = im.parse_chart(text, sym)
    if not im.chart_symbol_ok(ser["meta"], sym):
        raise TMError("the data is for %s but the plan is for %s" % (ser["meta"].get("symbol"), sym))
    gran = ser["meta"].get("dataGranularity")
    if gran and gran != "5m":
        raise TMError("the data has %s bars; the replay needs 5-minute bars" % gran)
    bars, dropped = parse_bars(ser, now_utc)
    if not bars:
        raise TMError("no complete 5-minute bars for %s in the data" % sym)
    k = plan["entry_bar"]
    until_min = im.CLOSE_MIN if until is None else minutes(im.parse_clock(until, "--until"))
    if (until_min - im.OPEN_MIN) % 5 or until_min > im.CLOSE_MIN:
        raise TMError("--until must be on the 5-minute grid and no later than 3:30 PM")
    last = (until_min - im.OPEN_MIN) // 5 - 1
    if last <= k:
        raise TMError("--until %s leaves nothing to replay after the %s entry" % (im.clock12(until_min),
                                                                             plan["entry_time"]))
    days = split_sessions(bars)
    entry_day = days.get(plan["date"], {})
    if k not in entry_day:
        reason = "no bars for that day" if not entry_day else "the data stops at the %s bar" % entry_day[max(entry_day)]["start"]
        raise TMError("the entry is not in the data: no complete %s bar (closing %s) on %s for %s (%s)" % (
            im.clock24(im.OPEN_MIN + 5 * k), plan["entry_time"], plan["date"], sym, reason))
    eb = entry_day[k]
    warn = []
    if not eb["l"] - 0.01 <= plan["entry"] <= eb["h"] + 0.01:
        warn.append("the plan's entry %.2f is outside that bar's range %.2f to %.2f" % (plan["entry"], eb["l"], eb["h"]))
    sessions, short = full_sessions(days, plan["date"])
    if len(sessions) < MIN_SESSIONS:
        raise TMError("only %d full session(s) of %s before %s in the data; the replay needs at least %d"
                      % (len(sessions), sym, plan["date"], MIN_SESSIONS))
    pool = build_pool(sessions)
    mc = simulate(pool, plan["entry"], plan["stop"], plan["target"], k, last, replays, seed, window)
    mc.update(until=im.clock24(until_min), pool_sessions=len(sessions), pool_from=sessions[0][0],
              pool_to=sessions[-1][0], band_times=[im.clock24(im.OPEN_MIN + 5 * (j + 1)) for j in range(k, last + 1)])
    rule = resolve_rule(plan, entry_day)
    plan_out = {kk: v for kk, v in plan.items() if v is not None}
    if rule:
        plan_out["stop_rule"] = rule["stop_rule"]
        history = history_replay(sessions, rule, last, plan.get("tick"))
    else:
        history = {"sessions": len(sessions), "triggered": 0, "rule": None, "trades": [],
                   "note": "skipped: the history replay knows the opening-range breakout (orb) only, this plan's "
                           "setup is %r" % plan["setup"]}
    notional = 100000.0
    qty = notional / plan["entry"]
    ch = im.intraday_charges(notional, notional, im.exchange_of(sym), cfg)
    stat = ch["total"] - ch["brokerage"] - ch["brokerage"] * 0.18
    cost_r = round(ch["total"] / qty / plan["risk_per_share"], 3)
    costs = {"on_notional_inr": notional, "total_inr": ch["total"], "statutory_inr": round(stat, 2),
             "pct_of_turnover": round(100 * ch["total"] / (2 * notional), 4), "cost_R": cost_r}
    return {"created_by": "india-replay", "created_at": im.iso(now_utc),
            "source": source or ser["meta"].get("source") or "offline",
            "data": {"symbol": sym, "interval": "5m", "range": "60d",
                     "last_bar": "%s %s IST" % (bars[-1]["date"], bars[-1]["start"]), "dropped": dropped,
                     "short_sessions_left_out": short},
            "plan": plan_out, "mc": mc, "history": history, "costs": costs, "verdict": verdict(mc),
            "verdict_notes": verdict_notes(mc, cost_r), "warnings": warn,
            "note": ("A simulation built from %s's own last %d full sessions. It is not a prediction: results, news, "
                     "circuit limits and halts can do things those sessions never did. Same seed, same numbers."
                     % (im.display(sym), len(sessions)))}


def pc(x):
    return "%.1f %%" % (100.0 * x)


def report(doc):
    p, m, h, c = doc["plan"], doc["mc"], doc["history"], doc.get("costs") or {}
    until = im.clock12(minutes(im.parse_hhmm(m["until"])))
    wd = datetime.date.fromisoformat(p["date"]).strftime("%A")
    lines = [
        "%s buy, %s %s: entry %s at %s (bar %d), stop %s, target %s (%gR, risk %s a share)." % (
            im.display(p["symbol"]), wd, p["date"], im.px(p["entry"]), p["entry_time"], p["entry_bar"],
            im.px(p["stop"]), im.px(p["target"]), p["target_r"], im.px(p["risk_per_share"])),
        "%s replays of the rest of the session, %s to %s (%d five-minute bars), seed %d." % (
            "{:,}".format(m["replays"]), p["entry_time"], until, m["bars_left"], m["seed"]),
        "Each bar is drawn whole from %s's own 5-min bars at the same time of day (+-%d bars) over its last %d full "
        "sessions (%s to %s)." % (im.display(p["symbol"]), m["window"], m["pool_sessions"], m["pool_from"], m["pool_to"]),
        "",
        "  target first   %s" % pc(m["p_target"]),
        "  stop first     %s" % pc(m["p_stop"]),
        "  neither        %-8s still open at %s" % (pc(m["p_neither"]), until),
        "  green          %-8s target first, or above the entry at %s" % (pc(m["p_green"]), until),
        "",
        "  Price at %s: median %s, 90 %% of replays between %s and %s." % (
            until, im.px(m["median_close"]), im.px(m["p5_close"]), im.px(m["p95_close"])),
        "  Average R: %+.3f (R = the %s risk: +%gR at the target, -1R at the stop), before charges." % (
            m["avg_R"], im.px(p["risk_per_share"]), m["r_at_target"]),
    ]
    if c:
        lines.append("  Charges: about %s on a %s round trip (%.3f %% of turnover), %.2fR on this stop." % (
            im.inr(c["total_inr"]), im.inr(c["on_notional_inr"], 0), c["pct_of_turnover"], c["cost_R"]))
    lines.append("")
    if h.get("rule"):
        ru = h["rule"]
        words = {"or_mid": "opening-range midpoint", "or_low": "opening-range low"}.get(
            ru["stop_rule"], "%.2f %% under the entry" % ru.get("stop_pct", 0))
        if h["triggered"]:
            lines.append("History: the same rule (%d-min opening range, stop at the %s, %gR target) on each of those "
                         "%d real sessions fired %d times: %d target, %d stop, %d neither. Average R %+.3f." % (
                             ru["or_minutes"], words, ru["target_r"], h["sessions"], h["triggered"], h["target"],
                             h["stop"], h["close"], h["avg_R"]))
        else:
            lines.append("History: the same rule never fired in those %d sessions." % h["sessions"])
    else:
        lines.append("History: " + h.get("note", "skipped."))
    lines += ["", doc["verdict"]] + list(doc.get("verdict_notes") or []) + [""]
    for w in doc.get("warnings") or []:
        lines.append("Note: " + w + ".")
    if doc["data"]["short_sessions_left_out"]:
        lines.append("Left out %d short session(s): %s." % (
            len(doc["data"]["short_sessions_left_out"]), ", ".join(x["date"] for x in doc["data"]["short_sessions_left_out"])))
    lines.append(doc["note"] + " Repeat this run with --seed %d." % m["seed"])
    return lines


def render_chart(doc, height=17):
    p, m = doc["plan"], doc["mc"]
    bands, times = m["bands"], m["band_times"]
    lo = min([b[0] for b in bands] + [p["stop"], p["target"]])
    hi = max([b[4] for b in bands] + [p["stop"], p["target"]])
    pad = (hi - lo) * 0.04 or 0.01
    lo, hi = lo - pad, hi + pad
    step = (hi - lo) / (height - 1)

    def row(price):
        return max(0, min(height - 1, int(round((hi - price) / step))))
    grid = [[" "] * len(bands) for _ in range(height)]
    for j, b in enumerate(bands):
        r5, r25, r50, r75, r95 = [row(x) for x in b]
        for r in range(r95, r5 + 1):
            grid[r][j] = "."
        for r in range(r75, r25 + 1):
            grid[r][j] = ":"
        grid[r50][j] = "*"
    marks = {row(p["target"]): "target", row(p["stop"]): "stop"}
    if row(p["entry"]) not in marks:
        marks[row(p["entry"])] = "entry"
    for r in (row(p["target"]), row(p["stop"])):
        grid[r] = ["-" if ch == " " else ch for ch in grid[r]]
    out = ["%s %s, %s replay paths from the %s entry (seed %d)" % (
        im.display(p["symbol"]), p["date"], "{:,}".format(m.get("band_paths", BAND_PATHS)), p["entry_time"], m["seed"])]
    for r in range(height):
        label = marks.get(r)
        price = {"target": p["target"], "stop": p["stop"], "entry": p["entry"]}.get(label, hi - r * step)
        left = ("%10.2f |" % price) if (label or r in (0, height - 1)) else "           |"
        out.append(left + "".join(grid[r]) + ("  " + label if label else ""))
    axis = [" "] * len(bands)
    for j in sorted({0, len(bands) // 2, len(bands) - 1}):
        t = times[j]
        lab = "%d:%s" % (int(t[:2]) % 12 or 12, t[3:])
        s = max(0, min(j, len(bands) - len(lab)))
        axis[s:s + len(lab)] = list(lab)
    out.append("           +" + "-" * len(bands))
    out.append("            " + "".join(axis))
    out.append("* median   : middle half of the paths   . 90 % of the paths   - stop and target")
    return out


def compute(a):
    now = im.parse_now(a.now)
    plan = load_plan(a, now)
    cfg = im.read_json(a.config, "config", required=False, default={}) or {}
    text = fetch_text(plan["symbol"], a.offline)
    return time_machine(text, plan, now, a.replays, a.seed, a.window, a.until, "offline" if a.offline else None, cfg)


def cmd_run(a):
    doc = compute(a)
    if a.write:
        im.write_json(a.write, doc, indent=1)
    if a.json:
        print(json.dumps(dict(doc, mc={k: v for k, v in doc["mc"].items() if k != "sample_paths"}), indent=2,
                         ensure_ascii=False))
    else:
        print("\n".join(report(doc)))
        if a.write:
            print("Wrote %s." % a.write)
        print("Next: /india-risk sizes it to your max loss and checks your limits.")
    return 0


def cmd_chart(a):
    if a.from_file:
        doc = im.read_json(a.from_file, "replay result (run replay.py run --write first)")
        if not isinstance(doc, dict) or "bands" not in (doc.get("mc") or {}):
            raise TMError("%s is not a replay result" % a.from_file)
    else:
        doc = compute(a)
    print("\n".join(render_chart(doc)))
    print("\n".join([doc.get("verdict", "")] + list(doc.get("verdict_notes") or [])))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Replay a planned intraday trade (india-replay).")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--plan", default=D_PLAN)
        p.add_argument("--symbol")
        p.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"])
        p.add_argument("--date")
        p.add_argument("--entry", type=float)
        p.add_argument("--stop", type=float)
        p.add_argument("--target", type=float)
        p.add_argument("--entry-time", help='the entry bar\'s close, e.g. "9:45 AM"')
        p.add_argument("--setup", default="orb")
        p.add_argument("--or-minutes", type=int, default=15)
        p.add_argument("--stop-rule", default="auto", choices=["auto", "or_mid", "or_low", "pct"])
        p.add_argument("--tick")
        p.add_argument("--replays", type=int, default=10000)
        p.add_argument("--seed", type=int, default=19)
        p.add_argument("--window", type=int, default=2)
        p.add_argument("--until", help="end each replay at this IST time (default 15:30)")
        p.add_argument("--offline", metavar="FILE")
        p.add_argument("--config", default=D_CONFIG)
        p.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 09:45"')

    p = sub.add_parser("run", help="10,000 simulated sessions plus the history")
    common(p)
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", nargs="?", const=D_OUT, metavar="PATH")
    p = sub.add_parser("chart", help="ASCII fan chart of the replays")
    common(p)
    p.add_argument("--from", dest="from_file", nargs="?", const=D_OUT, metavar="PATH")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"run": cmd_run, "chart": cmd_chart}[a.cmd](a)
    except (TMError, im.MarketError) as e:
        print("replay.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
