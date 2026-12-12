#!/usr/bin/env python3
"""Exit Planner for india-exit: sets the stop and the target BEFORE you enter, on the NSE tick
grid. Standard library only. Long side only. It never places an order.

    python3 exit.py plan                                    # from trader-india/entry.json: or-mid stop, 2R target
    python3 exit.py plan --stop or-mid --target 1R --write  # -> trader-india/plan.json
    python3 exit.py plan --symbol RELIANCE --entry 1266.30 --or-high 1262.40 --or-low 1250.00
    python3 exit.py plan --stop atr:1.5 --offline DEMO.NS.json
    python3 exit.py plan --symbol TCS --entry 3452.10 --setup level --stop pct:0.8
    python3 exit.py show

Stops (a long's stop rounds DOWN to the tick, away from the entry):
  or-mid     the opening-range midpoint (the default for an orb entry)
  or-low     the opening-range low
  price:X    your price (must sit on the tick grid)
  pct:X      X percent under the entry
  atr:K      K times the 14-bar ATR under the entry, on the session's bars up to the entry bar
Targets (round to the nearest tick): 2R (default), 1R, 1.5R ... or price:X.

The tick is NSE's cash-market tick for the entry price (0.01 under Rs 250, 0.05 to 1,000, 0.10 to
5,000, 0.50 to 10,000, 1.00 to 20,000, 5.00 above); --tick overrides it when NSE has set a stock's
tick from an older close.

Refused, with the reason: a stop at or above the entry, a target at or below it, a risk under
the larger of 0.05% of the price and two ticks (too tight to survive the spread), an entry.json
that has not triggered (unless you give --entry), a short.

flat_by (default 15:10 IST, or "flat_by" in trader-india/config.json): out by then, win or lose.
Brokers square off intraday (MIS) positions on their own from about 15:15 to 15:25 and may
charge for it; planning to be flat first keeps the exit yours.
"""

import argparse
import datetime
import json
import os
import re
import sys
from decimal import Decimal, ROUND_HALF_UP

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

INTERVALS = {"1m": 60, "5m": 300}
DEFAULTS = {"flat_by": "15:10", "min_reward_risk": 1.0}
ATR_BARS = 14
MIN_RISK_PCT = Decimal("0.05")
D_ENTRY = os.path.join(im.DATA_DIR, "entry.json")
D_PLAN = os.path.join(im.DATA_DIR, "plan.json")
D_CONFIG = os.path.join(im.DATA_DIR, "config.json")
NOTE = "A stop is a plan, not a guarantee: a gap, a circuit limit or a fast market can fill past it."
D = im.D
WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


class PlanError(Exception):
    pass


def tk(x):
    return "%.2f" % float(x)


def num(x):
    return format(D(x).normalize(), "f")


def ratio(x):
    s = "%.2f" % float(x)
    return s[:-1] if s.endswith("0") else s


def parse_stop(text):
    t = str(text).strip().lower()
    if t in ("or-mid", "or_mid", "mid"):
        return "or_mid", None
    if t in ("or-low", "or_low", "low"):
        return "or_low", None
    m = re.match(r"^(price|pct|atr):\s*(?:₹|rs\.?)?\s*([0-9][0-9,]*\.?[0-9]*)$", t)
    if not m:
        raise PlanError("--stop is or-mid, or-low, price:X, pct:X or atr:K (got %r)" % text)
    kind, val = m.group(1), D(m.group(2), "--stop")
    if val <= 0:
        raise PlanError("--stop %s needs a number above 0" % kind)
    if kind == "pct" and val >= 100:
        raise PlanError("--stop pct:X needs X under 100")
    return kind, val


def parse_target(text):
    t = str(text).strip()
    m = re.match(r"^([0-9]*\.?[0-9]+)\s*[Rr]$", t)
    if m:
        r = D(m.group(1), "--target")
        if r <= 0:
            raise PlanError("--target needs an R multiple above 0, like 1R or 2R")
        return "r", r
    m = re.match(r"^price:\s*(?:₹|rs\.?)?\s*([0-9][0-9,]*\.?[0-9]*)$", t.lower())
    if m:
        return "price", D(m.group(1), "--target")
    raise PlanError("--target is 2R, 1R, 1.5R ... or price:X (got %r)" % text)


def r_label(r):
    n = int(r) if r == r.to_integral_value() else None
    return "%sR (%s times the risk)" % (num(r), WORDS.get(n, num(r)))


def compute(entry, stop_rule, stop_param, target_rule, target_param, or_high=None, or_low=None,
            atr=None, atr_bars=None, tick=None):
    """Stop, target and risk on the tick grid, in exact Decimals. Raises PlanError with the reason."""
    e = im.paise(entry)
    if e <= 0:
        raise PlanError("the entry price must be above ₹0")
    tick_ = im.tick_for(e, tick)
    detail = ""
    if stop_rule in ("or_mid", "or_low"):
        if or_high is None or or_low is None:
            raise PlanError("an %s stop needs the opening range (--or-high and --or-low)" % stop_rule.replace("_", "-"))
        oh, ol = im.paise(or_high), im.paise(or_low)
        if oh <= ol:
            raise PlanError("the opening-range high %s must be above its low %s" % (im.inr(oh), im.inr(ol)))
        if stop_rule == "or_mid":
            raw, label = (oh + ol) / 2, "opening-range midpoint"
            detail = "(%s + %s) / 2 = %s" % (im.inr(oh), im.inr(ol), num(raw))
        else:
            raw, label = ol, "opening-range low"
    elif stop_rule == "price":
        raw, label = stop_param, "your price"
        if not im.on_tick(raw, tick_):
            raise PlanError("the stop %s is not on the %s tick grid for a %s stock: use %s or %s" % (
                num(raw), tk(tick_), im.inr(e), im.px(im.tick_down(raw, tick_)), im.px(im.tick_up(raw, tick_))))
    elif stop_rule == "pct":
        raw = e * (1 - stop_param / 100)
        label = "%s%% under the entry" % num(stop_param)
        detail = "%s x (1 - %s%%) = %s" % (im.inr(e), num(stop_param), num(raw.quantize(Decimal("0.0001"))))
    elif stop_rule == "atr":
        if atr is None:
            raise PlanError("an atr stop needs the session's bars")
        a = D(round(atr, 6))
        raw = e - stop_param * a
        label = "%s x ATR(%d) under the entry" % (num(stop_param), atr_bars)
        detail = "ATR %s over the %d bars to the entry%s" % (
            num(a.quantize(Decimal("0.0001"))), atr_bars, " (fewer than 14 so far)" if atr_bars < ATR_BARS else "")
    else:
        raise PlanError("unknown stop rule %r" % stop_rule)
    stop = im.tick_down(raw, tick_)
    if stop != D(raw):
        detail = (detail + ", rounded down to the %s tick" % tk(tick_)) if detail else \
            "%s rounded down to the %s tick" % (num(raw), tk(tick_))
    if stop >= e:
        raise PlanError("the stop %s (%s) is at or above the entry %s: a long's stop goes under the entry"
                        % (im.inr(stop), label, im.inr(e)))
    if stop <= 0:
        raise PlanError("the stop works out to %s: pick a stop above ₹0" % im.inr(stop))
    risk = e - stop
    floor = max(e * MIN_RISK_PCT / 100, 2 * tick_)
    if risk < floor:
        raise PlanError("the stop is %s under the entry, less than %s (the larger of 0.05%% of the price and two %s "
                        "ticks): too tight to survive the spread. Widen it." % (
                            im.inr(risk), im.inr(floor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)), tk(tick_)))
    if target_rule == "r":
        target, t_label = im.tick_near(e + target_param * risk, tick_), r_label(target_param)
    else:
        target, t_label = im.paise(target_param), None
        if not im.on_tick(target, tick_):
            raise PlanError("the target %s is not on the %s tick grid: use %s or %s" % (
                num(target), tk(tick_), im.px(im.tick_down(target, tick_)), im.px(im.tick_up(target, tick_))))
    if target <= e:
        raise PlanError("the target %s is at or below the entry %s: a long's target goes above it"
                        % (im.inr(target), im.inr(e)))
    rr = ((target - e) / risk).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if t_label is None:
        t_label = "your price (%sR)" % ratio(rr)
    return {"entry": e, "stop": stop, "stop_label": label, "stop_detail": detail, "target": target,
            "target_r": target_param if target_rule == "r" else rr, "target_label": t_label,
            "risk": risk, "reward_risk": rr, "tick": tick_}


def atr_of(bars, n=ATR_BARS):
    trs, prev = [], None
    for b in bars:
        tr = b["h"] - b["l"]
        if prev is not None:
            tr = max(tr, abs(b["h"] - prev), abs(b["l"] - prev))
        trs.append(tr)
        prev = b["c"]
    use = trs[-n:]
    return sum(use) / len(use), len(use)


def session_bars(ysym, interval, day, upto_slot, offline, now_utc):
    if offline:
        text = im.read_text(im.offline_chart_file(offline, ysym))
    else:
        today = im.to_ist(im.utc_now()).date()
        text = im.yahoo_get(im.chart_path(ysym, im.chart_range(day, today, interval), interval))
    ser = im.parse_chart(text, ysym)
    if not im.chart_symbol_ok(ser["meta"], ysym):
        raise PlanError("the chart holds %s, not %s" % (ser["meta"].get("symbol"), ysym))
    if now_utc is None and ser["meta"].get("regularMarketTime"):
        now_utc = im.utc_of(ser["meta"]["regularMarketTime"])
    cutoff = im.to_ist(now_utc) if now_utc else None
    slots = im.session_slots(im.bars_of(ser), day, INTERVALS[interval], cutoff)
    return [slots[k] for k in sorted(slots) if upto_slot is None or k <= upto_slot]


def resolve_flat_by(explicit, cfg, entry_time):
    t = im.parse_hhmm(explicit or cfg.get("flat_by") or DEFAULTS["flat_by"], "--flat-by" if explicit else "flat_by")
    if t >= im.CLOSE or t <= im.OPEN:
        raise PlanError("flat-by %s must be inside the session, 09:15 to 15:30 IST" % im.hm(t))
    if entry_time and entry_time >= t:
        raise PlanError("the entry at %s is at or after your flat-by %s: there is no time left to hold it"
                        % (im.ampm(entry_time), im.hm(t)))
    return im.hm(t)


def gather(a):
    if a.symbol and a.from_path:
        raise PlanError("use --from or --symbol, not both")
    if a.side in ("sell", "short"):
        raise PlanError("this pack plans longs only: no stops above a short entry. Plan a buy instead.")
    if a.symbol:
        if a.entry is None:
            raise PlanError("--symbol needs --entry PRICE")
        if (a.or_high is None) != (a.or_low is None):
            raise PlanError("give both --or-high and --or-low, or neither")
        return {"symbol": im.normalize(a.symbol, a.exchange), "entry": a.entry,
                "setup": a.setup or ("orb" if a.or_high is not None else "level"), "date": a.date,
                "entry_time": a.time, "entry_bar": a.entry_bar, "interval": a.interval or "5m",
                "or_high": a.or_high, "or_low": a.or_low, "or_minutes": a.or_minutes}
    path = a.from_path or D_ENTRY
    doc = im.read_json(path, "entry (run /india-entry first, or give --symbol and --entry)")
    if str(doc.get("side") or "buy").lower() not in ("buy", "long"):
        raise PlanError("%s is a %s: this pack plans longs only" % (path, doc.get("side")))
    if doc.get("status") != "triggered" and a.entry is None:
        raise PlanError("%s says %s is %s, not triggered: plan once it triggers, or give --entry PRICE to plan ahead"
                        % (path, doc.get("symbol"), doc.get("status") or "unknown"))
    orr = doc.get("opening_range") or {}
    info = {"symbol": im.normalize(doc.get("symbol") or "", a.exchange),
            "entry": a.entry if a.entry is not None else doc.get("price"),
            "setup": a.setup or doc.get("setup") or "orb", "date": a.date or doc.get("date"),
            "entry_time": a.time or (doc.get("time") if a.entry is None else None),
            "entry_bar": a.entry_bar if a.entry_bar is not None else (doc.get("bar_index") if a.entry is None else None),
            "interval": a.interval or doc.get("interval") or "5m",
            "or_high": a.or_high if a.or_high is not None else orr.get("high"),
            "or_low": a.or_low if a.or_low is not None else orr.get("low"),
            "or_minutes": orr.get("minutes") or a.or_minutes}
    if info["entry"] is None:
        raise PlanError("%s has no price" % path)
    return info


def build_plan(a, now_utc):
    info = gather(a)
    if info["interval"] not in INTERVALS:
        raise PlanError("interval is 5m or 1m")
    cfg = im.read_config(a.config, DEFAULTS)
    stop_text = a.stop
    if not stop_text:
        if info["setup"] != "orb":
            raise PlanError("a %s setup has no opening-range stop to default to: give --stop price:X, pct:X or atr:K"
                            % info["setup"])
        stop_text = "or-mid"
    stop_rule, stop_param = parse_stop(stop_text)
    target_rule, target_param = parse_target(a.target or "2R")
    try:
        day = datetime.date.fromisoformat(str(info["date"])) if info["date"] else im.to_ist(now_utc).date()
    except ValueError:
        raise PlanError("date wants YYYY-MM-DD, not %r" % info["date"])
    entry_time = im.parse_clock(info["entry_time"], "the entry time") if info["entry_time"] else None
    atr = atr_n = None
    if stop_rule == "atr":
        bars = session_bars(info["symbol"], info["interval"], day, info["entry_bar"], a.offline,
                            im.parse_now(a.now) if a.now else None)
        if len(bars) < 3:
            raise PlanError("an atr stop needs at least 3 closed %s bars of %s on %s by the entry; found %d"
                            % (info["interval"], info["symbol"], day, len(bars)))
        atr, atr_n = atr_of(bars)
    c = compute(info["entry"], stop_rule, stop_param, target_rule, target_param, info["or_high"], info["or_low"],
                atr, atr_n, a.tick)
    flat_by = resolve_flat_by(a.flat_by, cfg, entry_time)
    orr = None
    if info["or_high"] is not None and info["or_low"] is not None:
        orr = {"high": float(im.paise(info["or_high"])), "low": float(im.paise(info["or_low"])),
               "minutes": int(info["or_minutes"] or 15)}
    plan = {"created_by": "india-exit", "symbol": info["symbol"], "exchange": im.exchange_of(info["symbol"]),
            "side": "buy", "date": day.isoformat(), "setup": info["setup"], "entry": float(c["entry"]),
            "entry_time": im.ampm(entry_time) if entry_time else None, "entry_bar": info["entry_bar"],
            "interval": info["interval"], "opening_range": orr, "tick": float(c["tick"]),
            "stop": float(c["stop"]), "stop_rule": stop_rule, "stop_label": c["stop_label"],
            "target": float(c["target"]), "target_r": float(c["target_r"]), "target_label": c["target_label"],
            "risk_per_share": float(c["risk"]), "reward_risk": float(c["reward_risk"]), "flat_by": flat_by,
            "stop_detail": c["stop_detail"], "created_at": im.iso(now_utc), "note": NOTE}
    if atr is not None:
        plan["atr"], plan["atr_bars"] = round(atr, 4), atr_n
    warnings = []
    mrr = cfg.get("min_reward_risk")
    if mrr is not None and c["reward_risk"] < D(mrr):
        warnings.append("Reward:risk %s is under your min_reward_risk %s: india-risk checks that (after charges)."
                        % (ratio(c["reward_risk"]), num(D(mrr))))
    if not im.session(day):
        warnings.append("%s is not a trading day (%s)." % (day.isoformat(), im.trading_day(day)[1]))
    today = im.to_ist(now_utc).date()
    if day != today:
        warnings.append("This plan is for %s, not today (%s)." % (day.isoformat(), today.isoformat()))
    return plan, warnings


def describe(plan):
    day = datetime.date.fromisoformat(plan["date"])
    setup = {"orb": "opening-range breakout", "level": "close above a level"}.get(plan["setup"], plan["setup"])
    e, risk = D(plan["entry"]), D(plan["risk_per_share"])
    pct = (risk / e * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    when = ""
    if plan.get("entry_time"):
        when = " at %s" % plan["entry_time"] + (" (bar %d)" % plan["entry_bar"] if plan.get("entry_bar") is not None else "")
    out = ["Exit plan: %s long, %s, %s on %s bars (tick %s)" % (
        im.display(plan["symbol"]), day.strftime("%a %Y-%m-%d"), setup,
        "5-minute" if plan["interval"] == "5m" else "1-minute", tk(plan.get("tick") or im.tick_for(e)))]
    out.append("  Entry         %s%s" % (im.inr(plan["entry"]), when))
    out.append("  Stop          %s  %s%s" % (im.inr(plan["stop"]), plan["stop_label"],
                                             (": " + plan["stop_detail"]) if plan.get("stop_detail") else ""))
    out.append("  Target        %s  %s" % (im.inr(plan["target"]), plan["target_label"]))
    out.append("  Risk a share  %s (%s%% of the entry)" % (im.inr(plan["risk_per_share"]), pct))
    out.append("  Reward:risk   %s before charges (india-risk counts them)" % ratio(plan["reward_risk"]))
    out.append("  Flat by       %s IST, win or lose: before the broker's intraday square-off, no overnight hold"
               % plan["flat_by"])
    out.append("Set before the entry. If price hits the stop, you are out; never move it further away.")
    out.append(NOTE)
    return out


def cmd_plan(a):
    now = im.parse_now(a.now)
    plan, warnings = build_plan(a, now)
    if a.write:
        im.write_json(a.write, plan)
    if a.json:
        print(json.dumps(dict(plan, warnings=warnings), indent=2, ensure_ascii=False))
        return 0
    print("\n".join(describe(plan)))
    for w in warnings:
        print("Note: " + w)
    if a.write:
        print("Wrote %s." % a.write)
    print("Next: /india-replay replays it, then /india-risk sizes it to your max loss and checks your limits. "
          "Nothing was placed.")
    return 0


def cmd_show(a):
    if not os.path.exists(a.plan):
        print("No plan at %s yet. Make one: exit.py plan --write" % a.plan)
        return 1
    plan = im.read_json(a.plan, "plan")
    for k in ("symbol", "date", "entry", "stop", "target", "risk_per_share", "reward_risk", "flat_by"):
        if plan.get(k) is None:
            raise PlanError("%s is missing %r: make a new plan with exit.py plan --write" % (a.plan, k))
    if a.json:
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        return 0
    print("\n".join(describe(dict({"setup": "orb", "interval": "5m", "stop_label": "", "target_label": ""}, **plan))))
    today = im.to_ist(im.parse_now(a.now)).date().isoformat()
    if plan["date"] != today:
        print("Note: this plan is for %s, not today (%s)." % (plan["date"], today))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Exit Planner (india-exit): the stop and target before the entry.")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan", help="set the stop and target")
    p.add_argument("--from", dest="from_path", metavar="PATH", help="entry.json (default %s)" % D_ENTRY)
    p.add_argument("--symbol")
    p.add_argument("--exchange", default="NSE", choices=["NSE", "BSE"])
    p.add_argument("--entry", type=float)
    p.add_argument("--or-high", type=float)
    p.add_argument("--or-low", type=float)
    p.add_argument("--or-minutes", type=int, default=15)
    p.add_argument("--setup", choices=["orb", "level"])
    p.add_argument("--date")
    p.add_argument("--time", help="entry time, e.g. 9:45 AM")
    p.add_argument("--entry-bar", type=int)
    p.add_argument("--interval", choices=["5m", "1m"])
    p.add_argument("--side", default="buy", choices=["buy", "long", "sell", "short"])
    p.add_argument("--stop", help="or-mid (orb default), or-low, price:X, pct:X, atr:K")
    p.add_argument("--target", help="2R (default), 1R, 1.5R, price:X")
    p.add_argument("--tick", help="the stock's tick size if NSE set another (0.05, 0.10 ...)")
    p.add_argument("--flat-by", help="HH:MM IST (default: config flat_by, 15:10)")
    p.add_argument("--config", default=D_CONFIG)
    p.add_argument("--offline", metavar="PATH", help="saved Yahoo chart JSON for an atr stop")
    p.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 09:45"')
    p.add_argument("--write", nargs="?", const=D_PLAN, metavar="PATH")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("show", help="print the current plan")
    p.add_argument("--plan", default=D_PLAN)
    p.add_argument("--now")
    p.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        return {"plan": cmd_plan, "show": cmd_show}[a.cmd](a)
    except (PlanError, im.MarketError) as e:
        print("exit.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
