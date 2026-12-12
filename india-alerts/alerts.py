#!/usr/bin/env python3
"""Price Alerts for india-alerts: rings when a price, a stop, a target, a percent move, a time of
day or the NSE opening bell hits, each once, so you are not spammed. Standard library only.
An alert is information, never an order: nothing here talks to a broker.

    python3 alerts.py clock                          # NSE open or closed (IST), next open
    python3 alerts.py add --from-plan                # stop, target and flat-by from trader-india/plan.json
    python3 alerts.py add --opening-bell
    python3 alerts.py add --symbol RELIANCE --stop 1256.20
    python3 alerts.py add --symbol NSE:TCS --above 3500
    python3 alerts.py add --symbol INFY --pct 3 --direction down
    python3 alerts.py add --at 15:10 --label "flat by" --symbol RELIANCE
    python3 alerts.py check                          # exit 0 = something rang
    python3 alerts.py quote RELIANCE ^NSEI --write   # -> trader-india/prices.json
    python3 alerts.py quote --holdings --write       # the plan's and the journal's open stocks
    python3 alerts.py list
    python3 alerts.py reset reliance-ns-plan-stop

--now "2026-12-11 09:46" pins the clock (IST); --offline DIR reads saved chart JSON
(<SYMBOL>.json, e.g. RELIANCE.NS.json) instead of the network.

Quotes come from Moneycontrol's chart feed (1-minute bars: price, previous close, today's open)
for .NS / .BO symbols and the ^NSEI / ^BSESN / ^NSEBANK indices, with Tickertape's quote as the
backup when Moneycontrol fails. Both are free, unofficial and can lag. Good enough to ring an alert or check a size; your broker's price is the one that
fills. Exit codes: check 0 = rang, 1 = nothing rang; clock 0 = open, 1 = closed.
"""

import argparse
import datetime
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

DD = im.DATA_DIR
P = {k: os.path.join(DD, v) for k, v in {
    "rules": "alerts.json", "state": os.path.join("state", "alerts.json"), "prices": "prices.json",
    "plan": "plan.json", "config": "config.json", "journal": "journal.json"}.items()}
PAUSE = 0.5
TYPES = {"above", "below", "stop", "target", "pct_move", "opening_bell", "time"}
NO_QUOTE = {"opening_bell", "time"}
ACT = ("An alert is information, not an order: nothing was bought or sold. If you want out, exit in your "
       "broker's app yourself (and log it: india-risk journal close).")


class AlertError(Exception):
    pass


_sleep = time.sleep


# ---------------------------------------------------------------- clock

def market_status(now_utc):
    local = im.to_ist(now_utc)
    d = local.date()
    ok, why = im.trading_day(d)
    st = {"now_ist": local.strftime("%Y-%m-%d %H:%M"), "date": d.isoformat(), "weekday": local.strftime("%A"),
          "calendar_known": im.calendar_known(d), "open": False, "reason": why or ""}
    if ok:
        st["opens"], st["closes"] = im.hm(im.OPEN), im.hm(im.CLOSE)
        t = local.time()
        if im.OPEN <= t < im.CLOSE:
            st["open"], st["reason"] = True, "normal market"
        elif im.PRE_OPEN <= t < im.OPEN:
            st["reason"] = "pre-open call auction (09:00 to 09:15)"
        elif t < im.PRE_OPEN:
            st["reason"] = "before the open"
        else:
            st["reason"] = "after the close"
    st["next_open"] = im.next_open(d, local.time()) if not st["open"] else None
    return st


# ---------------------------------------------------------------- quotes

def quote_of(doc, ysym):
    ser = im.parse_chart(doc, ysym)
    meta = ser["meta"]
    if not im.chart_symbol_ok(meta, ysym):
        raise AlertError("the price data is for %s, not %s" % (meta.get("symbol"), ysym))
    bars = im.bars_of(ser)
    price = meta.get("regularMarketPrice")
    if price is None and bars:
        price = bars[-1]["c"]
    if price is None:
        raise AlertError("no price for %s" % im.display(ysym))
    t = meta.get("regularMarketTime") or (bars[-1]["t"] if bars else None)
    prev = meta.get("previousClose")
    day_open = None
    if bars:
        last_day = im.ist_of_ts(bars[-1]["t"]).date()
        today = [b for b in bars if im.ist_of_ts(b["t"]).date() == last_day]
        before = [b for b in bars if im.ist_of_ts(b["t"]).date() < last_day]
        day_open = today[0]["o"]
        if not prev and before:
            prev = before[-1]["c"]
    prev = prev or meta.get("chartPreviousClose")
    return {"price": round(float(price), 2), "prev_close": round(float(prev), 2) if prev else None,
            "open": day_open,
            "time": im.iso(im.utc_of(int(t))) if t else None, "currency": meta.get("currency"),
            "source": meta.get("source") or "offline"}


def get_quotes(symbols, offline=None, pause=PAUSE):
    """{YSYM: quote} and [errors]. Moneycontrol's 1-minute bars first (price, previous close and
    today's open); Tickertape's quote if Moneycontrol fails. One request per symbol, paced."""
    quotes, errors = {}, []
    for i, ysym in enumerate(symbols):
        try:
            if offline:
                doc = im.read_json(im.offline_chart_file(offline, ysym), "offline chart")
            else:
                if i and pause:
                    _sleep(pause)
                try:
                    doc = im.price_chart(ysym, "1d", "1m")
                except im.MarketError as e:
                    try:
                        quotes[ysym] = dict(im.tickertape_quote(ysym), open=None, currency="INR")
                        continue
                    except im.MarketError as e2:
                        raise im.MarketError("%s; %s" % (e, e2))
            quotes[ysym] = quote_of(doc, ysym)
        except (AlertError, im.MarketError) as e:
            errors.append("%s: %s" % (im.display(ysym), e))
    return quotes, errors


def write_prices(path, quotes, now_utc):
    old = im.read_json(path, "prices", required=False, default={}) or {}
    prices, detail = dict(old.get("prices", {})), dict(old.get("detail", {}))
    stamp = im.iso(now_utc)
    for s, q in quotes.items():
        prices[s] = q["price"]
        detail[s] = {"prev_close": q.get("prev_close"), "time": q.get("time"), "source": q["source"], "fetched": stamp}
    doc = {"as_of": stamp, "source": ",".join(sorted({q["source"] for q in quotes.values()})) or old.get("source"),
           "note": "Free, delayed, unofficial quotes for alerts and size checks. Your broker's price is the one "
                   "that fills. detail.time is the source's quote time; india-risk only uses a price under 15 minutes old.",
           "prices": prices, "detail": detail}
    im.write_json(path, doc)
    return doc


# ---------------------------------------------------------------- rules

def _time(text):
    try:
        return im.parse_hhmm(text)
    except im.MarketError:
        return None


def validate(rule):
    t = rule.get("type")
    rid = rule.get("id")
    if t not in TYPES:
        raise AlertError("rule %s: unknown type %r" % (rid, t))
    if t not in NO_QUOTE and not rule.get("symbol"):
        raise AlertError("rule %s needs a symbol" % rid)
    if rule.get("symbol"):
        im.normalize(rule["symbol"])
    if t in ("above", "below", "stop", "target") and not isinstance(rule.get("price"), (int, float)):
        raise AlertError("rule %s needs a numeric price" % rid)
    if t == "pct_move" and not isinstance(rule.get("pct"), (int, float)):
        raise AlertError("rule %s needs a numeric pct" % rid)
    if t == "time" and _time(rule.get("at")) is None:
        raise AlertError("rule %s needs \"at\" as an IST time like \"15:10\"" % rid)
    if rule.get("date") and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(rule["date"])):
        raise AlertError("rule %s: date must be YYYY-MM-DD" % rid)


def active(rule, today):
    """A rule with a "date" is watched on that IST date only."""
    return not rule.get("date") or str(rule["date"]) == today


def _rang_today(stamp, today):
    utc = im.parse_utc(stamp)
    return bool(utc) and im.to_ist(utc).date().isoformat() == today


def _n(x):
    x = float(x)
    return str(int(x)) if x == int(x) else "%.2f" % x


def rule_id(r):
    if r.get("id"):
        return r["id"]
    base = im.normalize(r["symbol"]).lower().replace(".", "-") if r.get("symbol") else "market"
    return "%s-%s" % (base, r["type"])


def evaluate(rules, quotes, status, state, now_utc):
    """Pure. (rings, new_state); each ring {id, symbol, message}."""
    state = json.loads(json.dumps(state or {}))
    rung = state.setdefault("rung", {})
    today = status["date"]
    local = im.to_ist(now_utc)
    stamp = im.iso(now_utc)
    rings = []
    for r in rules:
        validate(r)
        rid = rule_id(r)
        if not active(r, today):
            continue
        typ = {"stop": "below", "target": "above"}.get(r["type"], r["type"])
        if typ == "opening_bell":
            if status["open"] and not _rang_today(rung.get(rid), today):
                rings.append({"id": rid, "symbol": "", "message": "Opening bell: the NSE normal market is open "
                              "(%s IST, closes 15:30)." % status["now_ist"]})
                rung[rid] = stamp
            continue
        if typ == "time":
            at = _time(r["at"])
            if status.get("opens") and local.time() >= at and not _rang_today(rung.get(rid), today):
                label = r.get("label") or "time alert"
                msg = "%s%s: it is %s IST (set for %s)" % (label[:1].upper(), label[1:], local.strftime("%H:%M"),
                                                           im.hm(at))
                msg += ", the market closes at 15:30." if status["open"] else ", the market has closed."
                sym = ""
                if r.get("symbol"):
                    sym = im.normalize(r["symbol"])
                    msg += (" If %s is still open, exit it yourself in your broker's app: most brokers square off "
                            "intraday (MIS) positions themselves from about 15:15 to 15:25, often with a fee."
                            % im.display(sym))
                rings.append({"id": rid, "symbol": sym, "message": msg})
                rung[rid] = stamp
            continue
        sym = im.normalize(r["symbol"])
        q = quotes.get(sym)
        if not q:
            continue
        p = q["price"]
        if typ in ("above", "below"):
            hit = p >= r["price"] if typ == "above" else p <= r["price"]
            if hit and rid not in rung:
                word = "at or above" if typ == "above" else "at or below"
                label = {"stop": "stop", "target": "target"}.get(r["type"], "alert level")
                rings.append({"id": rid, "symbol": sym, "message": "%s %s %s: %s your %s %s%s." % (
                    im.display(sym), "is" if status["open"] else "last", im.inr(p), word, label, im.inr(r["price"]),
                    (" (" + r["note"] + ")") if r.get("note") else "")})
                rung[rid] = stamp
            elif not hit and rid in rung and r.get("rearm"):
                del rung[rid]
        elif typ == "pct_move":
            ref = r.get("ref") or q.get("prev_close") or q.get("open")
            if not ref:
                continue
            move = 100.0 * (p / float(ref) - 1)
            want = r.get("direction")
            hit = abs(move) >= r["pct"] and (not want or (want == "up") == (move > 0))
            if hit and not _rang_today(rung.get(rid), today):
                rings.append({"id": rid, "symbol": sym, "message": "%s moved %+.2f%% to %s (from %s)." % (
                    im.display(sym), move, im.inr(p), im.inr(ref))})
                rung[rid] = stamp
    state["last_check"] = stamp
    return rings, state


def rules_from_plan(plan, cfg_flat_by=None):
    """trader-india/plan.json -> a stop alert, a target alert and a flat-by time alert, for the plan's day."""
    if not isinstance(plan, dict) or not plan.get("symbol"):
        raise AlertError("the plan has no symbol (run /india-exit first)")
    sym = im.normalize(plan["symbol"])
    base = sym.lower().replace(".", "-")
    out = []
    for key in ("stop", "target"):
        v = plan.get(key)
        if not isinstance(v, (int, float)) or v <= 0:
            raise AlertError("the plan has no %s (run /india-exit)" % key)
        label = plan.get("%s_label" % key)
        out.append({"id": "%s-plan-%s" % (base, key), "symbol": sym, "type": key, "price": float(v),
                    "note": "plan %s%s" % (key, (": " + label) if label else "")})
    flat = plan.get("flat_by") or cfg_flat_by or "15:10"
    if _time(flat) is None:
        raise AlertError("the plan's flat_by %r is not an IST time like 15:10" % flat)
    out.append({"id": "%s-flat-by" % base, "symbol": sym, "type": "time", "at": flat, "label": "flat by"})
    if plan.get("date"):
        for r in out:
            r["date"] = str(plan["date"])
    return out


# ---------------------------------------------------------------- commands

def _dedupe(items):
    out = []
    for s in items:
        if s and s not in out:
            out.append(s)
    return out


def holdings(a, today):
    syms = []
    plan = im.read_json(a.plan, "plan", required=False, default={}) or {}
    if isinstance(plan, dict) and plan.get("symbol"):
        syms.append(im.normalize(plan["symbol"]))
    j = im.read_json(a.journal, "journal", required=False, default={}) or {}
    for t in j.get("trades", []) if isinstance(j, dict) else []:
        if t.get("status") == "open" and t.get("date") == today and t.get("symbol"):
            syms.append(im.normalize(t["symbol"]))
    return syms


def cmd_clock(a):
    st = market_status(im.parse_now(a.now))
    if a.json:
        print(json.dumps(st, indent=2))
        return 0 if st["open"] else 1
    print("India %s IST (%s): NSE/BSE %s, %s." % (st["now_ist"], st["weekday"], "OPEN" if st["open"] else "closed",
                                                  st["reason"]))
    if st.get("opens"):
        print("Today's normal market: %s to %s IST (pre-open 09:00 to 09:15)." % (st["opens"], st["closes"]))
    if st.get("next_open"):
        print("Next open: %s IST." % st["next_open"])
    note = im.calendar_note(datetime.date.fromisoformat(st["date"]))
    if note:
        print(note)
    return 0 if st["open"] else 1


def cmd_quote(a):
    now = im.parse_now(a.now)
    syms = _dedupe([im.normalize(s) for s in a.symbols] +
                   (holdings(a, im.to_ist(now).date().isoformat()) if a.holdings else []))
    if not syms:
        raise AlertError("which stocks? alerts.py quote RELIANCE NSE:TCS, or --holdings")
    quotes, errors = get_quotes(syms, a.offline)
    if a.write and quotes:
        write_prices(a.write, quotes, now)
    if a.json:
        print(json.dumps({"quotes": quotes, "errors": errors}, indent=2, ensure_ascii=False))
    else:
        for s in syms:
            q = quotes.get(s)
            if q:
                chg = ""
                if q.get("prev_close"):
                    chg = " (%+.2f%% vs prev close %s)" % (100.0 * (q["price"] / q["prev_close"] - 1), im.px(q["prev_close"]))
                when = im.to_ist(im.parse_utc(q["time"])).strftime("%Y-%m-%d %H:%M IST") if q.get("time") else ""
                print("%-16s %s%s  %s" % (im.display(s), im.inr(q["price"]), chg, when))
        for e in errors:
            print("error: " + e)
        if a.write and quotes:
            print("Wrote %d price(s) to %s." % (len(quotes), a.write))
        print("Quotes are free, delayed and unofficial: for alerts only. Your broker's price is the one that fills.")
    return 0 if quotes else 1


def cmd_check(a):
    doc = im.read_json(a.rules, "rules", required=False, default=None)
    if not doc or not doc.get("rules"):
        raise AlertError("no rules in %s: add some with alerts.py add --from-plan" % a.rules)
    rules = doc["rules"]
    now = im.parse_now(a.now)
    status = market_status(now)
    watched = [r for r in rules if active(r, status["date"])]
    syms = _dedupe([im.normalize(r["symbol"]) for r in watched if r.get("type") not in NO_QUOTE and r.get("symbol")])
    quotes, errors = get_quotes(syms, a.offline) if syms else ({}, [])
    state = im.read_json(a.state, "alert state", required=False, default={}) or {}
    rings, state = evaluate(rules, quotes, status, state, now)
    if not a.no_write:
        im.write_json(a.state, state)
        if quotes:
            write_prices(a.prices_out, quotes, now)
    if a.json:
        print(json.dumps({"market": status, "rings": rings, "errors": errors,
                          "quotes": {s: q["price"] for s, q in quotes.items()}}, indent=2, ensure_ascii=False))
        return 0 if rings else 1
    print("NSE %s (%s IST, %s)." % ("OPEN" if status["open"] else "closed", status["now_ist"], status["reason"]))
    for r in rings:
        print("ALERT " + r["message"])
    if not rings:
        print("Nothing hit. %d rule(s) watched today%s." % (len(watched), (": " + ", ".join(
            "%s %s" % (im.display(s), im.inr(quotes[s]["price"])) for s in syms if s in quotes)) if quotes else ""))
    for e in errors:
        print("error: " + e)
    if rings:
        print(ACT)
    return 0 if rings else 1


def cmd_add(a):
    doc = im.read_json(a.rules, "rules", required=False, default={"rules": []}) or {"rules": []}
    doc.setdefault("rules", [])
    if a.from_plan:
        plan = im.read_json(a.plan, "plan (run /india-exit first)")
        cfg = im.read_json(a.config, "config", required=False, default={}) or {}
        new = rules_from_plan(plan, cfg.get("flat_by"))
        ids = {r["id"] for r in new}
        doc["rules"] = [r for r in doc["rules"] if r.get("id") not in ids] + new
        state = im.read_json(a.state, "alert state", required=False, default={}) or {}
        if state.get("rung"):
            for i in ids:
                state["rung"].pop(i, None)
            im.write_json(a.state, state)
        im.write_json(a.rules, doc)
        for r in new:
            print("Added %s: %s" % (r["id"], json.dumps(r, ensure_ascii=False)))
        print("Run alerts.py check every few minutes while the trade is open (a scheduled task or /loop). Free "
              "quotes are delayed: a stop-loss order you place at your broker is what actually stops you out.")
        return 0
    if a.opening_bell:
        rule = {"id": a.id or "opening-bell", "type": "opening_bell"}
    elif a.at:
        if _time(a.at) is None:
            raise AlertError("--at wants an IST time like 15:10")
        rule = {"id": a.id or ("time-%s" % a.at.replace(":", "")), "type": "time", "at": a.at,
                "label": a.label or "time alert"}
        if a.symbol:
            rule["symbol"] = im.normalize(a.symbol)
    else:
        if not a.symbol:
            raise AlertError("--symbol is required (or --from-plan, --at, --opening-bell)")
        sym = im.normalize(a.symbol)
        for key, typ in (("above", "above"), ("below", "below"), ("stop", "stop"), ("target", "target")):
            if getattr(a, key) is not None:
                rule = {"type": typ, "price": getattr(a, key)}
                break
        else:
            if a.pct is None:
                raise AlertError("give one of --above, --below, --stop, --target or --pct")
            rule = {"type": "pct_move", "pct": a.pct}
            if a.direction:
                rule["direction"] = a.direction
        val = rule.get("price", rule.get("pct"))
        rule = dict({"id": a.id or "%s-%s-%s" % (sym.lower().replace(".", "-"), rule["type"], _n(val))},
                    symbol=sym, **rule)
        if a.rearm:
            rule["rearm"] = True
        if a.note:
            rule["note"] = a.note
    if a.date:
        rule["date"] = a.date
    validate(rule)
    if any(r.get("id") == rule["id"] for r in doc["rules"]):
        raise AlertError("a rule with id %s already exists" % rule["id"])
    doc["rules"].append(rule)
    im.write_json(a.rules, doc)
    print("Added %s: %s" % (rule["id"], json.dumps(rule, ensure_ascii=False)))
    return 0


def cmd_list(a):
    doc = im.read_json(a.rules, "rules", required=False, default={"rules": []}) or {"rules": []}
    state = im.read_json(a.state, "alert state", required=False, default={}) or {}
    if not doc.get("rules"):
        print("No rules yet.")
        return 1
    for r in doc["rules"]:
        rid = rule_id(r)
        rung = state.get("rung", {}).get(rid)
        print("%-26s %s%s" % (rid, json.dumps({k: v for k, v in r.items() if k != "id"}, ensure_ascii=False),
                              ("  (rang %s)" % rung) if rung else ""))
    return 0


def cmd_reset(a):
    state = im.read_json(a.state, "alert state", required=False, default={}) or {}
    if a.id not in state.get("rung", {}):
        print("%s has not rung (nothing to reset)." % a.id)
        return 1
    del state["rung"][a.id]
    im.write_json(a.state, state)
    print("Re-armed %s." % a.id)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Price alerts and the NSE clock in IST (india-alerts).")
    sub = ap.add_subparsers(dest="cmd")

    def base(p):
        p.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 09:46"')
        p.add_argument("--holidays", default=im.HOLIDAYS_FILE)
        p.add_argument("--json", action="store_true")

    p = sub.add_parser("clock", help="is the NSE open?")
    base(p)
    p = sub.add_parser("quote", help="latest delayed quotes")
    base(p)
    p.add_argument("symbols", nargs="*")
    p.add_argument("--offline", metavar="DIR")
    p.add_argument("--holdings", action="store_true", help="add the plan's stock and today's open journal trades")
    p.add_argument("--plan", default=P["plan"])
    p.add_argument("--journal", default=P["journal"])
    p.add_argument("--write", nargs="?", const=P["prices"], metavar="PATH", help="merge into trader-india/prices.json")
    p = sub.add_parser("check", help="check every rule, ring what hit")
    base(p)
    p.add_argument("--offline", metavar="DIR")
    p.add_argument("--rules", default=P["rules"])
    p.add_argument("--state", default=P["state"])
    p.add_argument("--prices-out", default=P["prices"])
    p.add_argument("--no-write", action="store_true")
    p = sub.add_parser("add", help="add a rule")
    p.add_argument("--rules", default=P["rules"])
    p.add_argument("--state", default=P["state"])
    p.add_argument("--symbol")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--above", type=float)
    g.add_argument("--below", type=float)
    g.add_argument("--stop", type=float)
    g.add_argument("--target", type=float)
    g.add_argument("--pct", type=float)
    g.add_argument("--opening-bell", action="store_true")
    g.add_argument("--at", metavar="HH:MM", help="a time alert, IST")
    g.add_argument("--from-plan", action="store_true", help="stop, target and flat-by from the plan")
    p.add_argument("--plan", default=P["plan"])
    p.add_argument("--config", default=P["config"], help="flat_by when the plan has none")
    p.add_argument("--label")
    p.add_argument("--date", help="watch this rule on this IST date only (YYYY-MM-DD)")
    p.add_argument("--direction", choices=["up", "down"])
    p.add_argument("--rearm", action="store_true")
    p.add_argument("--note")
    p.add_argument("--id")
    p = sub.add_parser("list", help="list the rules")
    p.add_argument("--rules", default=P["rules"])
    p.add_argument("--state", default=P["state"])
    p = sub.add_parser("reset", help="re-arm a rule that rang")
    p.add_argument("id")
    p.add_argument("--state", default=P["state"])
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        im.use_holidays_file(getattr(a, "holidays", None))
        return {"clock": cmd_clock, "quote": cmd_quote, "check": cmd_check, "add": cmd_add, "list": cmd_list,
                "reset": cmd_reset}[a.cmd](a)
    except (AlertError, im.MarketError) as e:
        print("alerts.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
