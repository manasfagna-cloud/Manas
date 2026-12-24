#!/usr/bin/env python3
"""Paper Trader: practice trades on real prices, never real money.

You say what and why; the tool stamps the time itself. The fill is the open of the first
1-minute bar that starts AFTER that stamp, read later from the price feed, so a price can not be
typed in or picked with hindsight. Stops are checked before targets inside a bar.
One account is shared by stocks and options, so one daily loss limit covers everything."""

import argparse
import datetime
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

HOME = os.path.join(os.path.expanduser("~"), "trader-india")
OPTION = re.compile(r"^(NIFTY)(\d{6})([CP])(\d{4,6})$")
LOT = {"NIFTY": 65}
FIRST, LAST, FLAT = datetime.time(9, 30), datetime.time(15, 0), datetime.time(15, 10)
LAST_TRIGGER = datetime.time(14, 25)        # an armed trade not reached by then is dropped
OPT_SLIP, STOCK_SLIP = 0.25, 0.0002        # a side: rupees of premium; share of price
DEFAULTS = {"capital_inr": 10000.0, "max_daily_loss_inr": 2000.0, "max_loss_per_trade_inr": 100.0,
            "max_option_loss_inr": 500.0, "max_trades_per_day": 3, "max_option_trades_per_day": 2,
            "profit_target_inr": 500.0, "max_position_pct": 50.0, "cash_buffer_pct": 10.0,
            "min_reward_risk": 1.5, "require_checklist": False}
BRAKE, HALT = 0.05, 0.10                   # fall from the best balance: half risk, then no new trades
GATE = 50
CHECK_MINUTES = 10                         # a checklist is good for one trade, for this long
MOVED = 0.6                                # share of a usual day's range that earns a "may be late" warning
UNPROVEN = 0.25                            # an idea that has not passed its tests may risk this share of the limit


class PaperError(Exception):
    pass


def option_charges(buy, sell):
    """Estimated rupees for one option round trip (two orders at Rs 20)."""
    t = buy + sell
    return round((40 + 0.0003503 * t + 1e-6 * t) * 1.18 + 0.0015 * sell + 0.00003 * buy, 2)


def costs(tr, entry, exit_):
    b, s = (entry, exit_) if tr["side"] == "long" else (exit_, entry)
    b, s = b * tr["qty"], s * tr["qty"]
    if tr["kind"] == "option":
        return option_charges(b, s)
    return im.intraday_charges(b, s, im.exchange_of(tr["symbol"]))["total"]


def slip(tr, price, buying):
    d = OPT_SLIP if tr["kind"] == "option" else price * STOCK_SLIP
    return round(price + d if buying else max(0.0, price - d), 2)


def parse_symbol(text):
    s = text.upper().replace(" ", "")
    m = OPTION.match(s)
    if m:
        try:
            exp = datetime.datetime.strptime(m.group(2), "%y%m%d").date()
        except ValueError:
            raise PaperError("%s has no valid expiry date" % s)
        return s, "option", LOT[m.group(1)], exp
    if s.startswith("^"):
        raise PaperError("an index can not be traded itself: use an option, like NIFTY261229P25200")
    return im.normalize(s), "stock", 1, None


def bars_for(tr):
    """1-minute bars [(ts, o, h, l, c)], oldest first."""
    if tr["kind"] == "option":
        tv = im.TradingView()
        try:
            rows = tv.bars("NSE:" + tr["symbol"], "1", im.TV_MAX_BARS)
        finally:
            tv.close()
        return [r[:5] for r in rows]
    ser = im.parse_chart(im.price_chart(tr["symbol"], "5d", "1m"), tr["symbol"])
    return [(b["t"], b["o"], b["h"], b["l"], b["c"]) for b in im.bars_of(ser)]


def settle(tr, bars, now):
    """Fill and, when the bars show it, close one trade. now is IST. Returns True if it changed."""
    stamp = datetime.datetime.fromisoformat(tr["decided"])
    day = stamp.date()
    over = now >= datetime.datetime.combine(day, datetime.time(16, 0))
    rows = [(im.ist_of_ts(b[0]),) + tuple(b[1:5]) for b in bars]
    if not over and rows:
        rows = rows[:-1]                       # the newest bar may still be forming
    rows = [r for r in rows if r[0].date() == day and r[0] > stamp and None not in r]
    if not rows:
        if over:
            tr["warning"] = "no price bars after the entry time; needs a look"
        return False
    long_, changed = tr["side"] == "long", False
    sign = 1 if long_ else -1
    if tr["status"] == "waiting":
        level, first = tr.get("trigger"), None
        latest = min(LAST_TRIGGER, datetime.time.fromisoformat(tr.get("prove_by") or "14:25"))
        if level and ((rows[0][1] > level) if long_ else (rows[0][1] < level)):
            tr.update(status="cancelled", exit_reason="its price was already passed; not chased")
            return True
        for i, (t, o, h, l, _c) in enumerate(rows):
            if t.time() >= (latest if level else FLAT) or (tr.get("close_asked") and level
                                                                 and t.isoformat() > tr["close_asked"]):
                tr.update(status="cancelled", exit_reason="never reached its price" if level
                          else "no fill before 15:10")
                return True
            if not level or ((h > level) if long_ else (l < level)):
                first = i
                break
        if first is None:
            if over:
                tr.update(status="cancelled", exit_reason="never reached its price")
            return over
        t, o = rows[first][:2]
        raw = o if not level else (max(o, level) if long_ else min(o, level))
        tr.update(status="open", entry=slip(tr, raw, long_), entry_time=t.isoformat())
        rows, changed = rows[first:], True
    rows = [r for r in rows if r[0].isoformat() >= tr["entry_time"]]
    want = tr.get("close_asked")
    want = datetime.datetime.fromisoformat(want) if want else None
    out = None
    for t, o, h, l, _c in rows:
        if t.time() >= FLAT:
            out = (t, o, "flat by 15:10")
        elif tr.get("prove_by") and t.time() >= datetime.time.fromisoformat(tr["prove_by"]) \
                and not tr.get("proved") and t.isoformat() > tr["entry_time"]:
            if (o - tr["entry"]) * sign > 0:
                tr["proved"] = changed = True
            else:
                out = (t, o, "did not move as planned by " + tr["prove_by"])
        if out:
            break
        if want and t > want:
            out = (t, o, "closed by choice")
        elif (l <= tr["stop"]) if long_ else (h >= tr["stop"]):
            opened = tr["stop"] if t.isoformat() == tr["entry_time"] and tr.get("trigger") else o
            out = (t, min(opened, tr["stop"]) if long_ else max(opened, tr["stop"]), "stop")
        elif tr["target"] and ((h > tr["target"]) if long_ else (l < tr["target"])):
            out = (t, tr["target"], "target")
        if out:
            break
    if not out and over:
        out = (rows[-1][0], rows[-1][4], "last price of the day")
    if not out:
        return changed
    price = out[1] if out[2] == "target" else slip(tr, out[1], not long_)
    fees = costs(tr, tr["entry"], price)
    pnl = round((price - tr["entry"]) * sign * tr["qty"] - fees, 2)
    tr.update(status="closed", exit=price, exit_time=out[0].isoformat(), exit_reason=out[2], charges=fees,
              pnl=pnl, r=round(pnl / tr["planned_loss"], 2))
    return True


def load(path, cfg):
    book = im.read_json(path, "paper book", required=False, default=None)
    return book or {"_readme": "Paper trades only. Written by india-paper; do not edit by hand.",
                    "start_capital": cfg["capital_inr"], "trades": []}


def refresh(book, now):
    notes = []
    for tr in book["trades"]:
        if tr["status"] in ("waiting", "open"):
            try:
                settle(tr, bars_for(tr), now)
            except (im.MarketError, OSError, ValueError) as e:
                notes.append("#%d %s: could not get prices (%s)" % (tr["id"], tr["symbol"], e))
    return notes


def worst(tr):
    """The most this trade is allowed to count for: an option can lose its whole price."""
    return tr["cost"] if tr["kind"] == "option" else tr["planned_loss"]


def today(book, day):
    mine = [t for t in book["trades"] if t["decided"][:10] == day.isoformat() and t["status"] != "cancelled"]
    done = sum(t["pnl"] for t in mine if t["status"] == "closed")
    live = [t for t in mine if t["status"] in ("waiting", "open")]
    return mine, done, live


def drawdown(book):
    """How far the account is below its best balance, as a share of that best."""
    now = best = book["start_capital"]
    for t in sorted((t for t in book["trades"] if t["status"] == "closed"), key=lambda t: t.get("exit_time", "")):
        now += t["pnl"]
        best = max(best, now)
    return 1 - now / best


def checklist(a, now):
    """The questions to answer before a trade. Raises when an answer says no trade."""
    for name in ("world", "news", "evidence"):
        if len(getattr(a, name).split()) < 3:
            raise PaperError("answer --%s in a few real words" % name)
    if not (a.usual_range > 0 and abs(a.moved) < 100):
        raise PaperError("--moved and --usual-range are percentages, like -0.9 and 1.0")
    if (a.mood == "bearish" and a.way == "up") or (a.mood == "bullish" and a.way == "down"):
        raise PaperError("the market is %s: no trade that needs it to go %s" % (a.mood, a.way))
    if a.mood != "mixed" and a.way == "flat":
        raise PaperError("the market is %s, not calm: no trade that needs it to stay flat" % a.mood)
    gone = abs(a.moved) if a.way == "flat" else a.moved * (1 if a.way == "up" else -1)
    late = None
    if gone >= MOVED * a.usual_range:
        late = "may be late: it has already moved %.1f%% and a usual day's range is %.1f%%" % (gone, a.usual_range)
    if a.tested == "failed":
        raise PaperError("this idea failed its tests: no trade")
    sym = "NIFTY" if a.symbol.upper().startswith("NIFTY") else parse_symbol(a.symbol)[0]
    return {"symbol": sym, "way": a.way, "at": now.replace(microsecond=0).isoformat(), "world": a.world, "mood": a.mood,
            "news": a.news, "moved_pct": a.moved, "usual_range_pct": a.usual_range, "tested": a.tested,
            "evidence": a.evidence, "risk_share": 1.0 if a.tested == "passed" else UNPROVEN, "warning": late}


def ticket(folder, sym, way, now):
    """The unused checklist for this trade, or no trade."""
    t = im.read_json(os.path.join(folder, "checklist.json"), "checklist", required=False, default=None)
    sym = "NIFTY" if sym.startswith("NIFTY") else sym
    if not t or t.get("used") or t["symbol"] != sym or t["way"] != way:
        raise PaperError("no checklist, no trade: run the checklist for %s going %s first" % (sym, way))
    age = (now - datetime.datetime.fromisoformat(t["at"])).total_seconds()
    if not 0 <= age <= CHECK_MINUTES * 60:
        raise PaperError("the checklist is older than %d minutes: do it again" % CHECK_MINUTES)
    return t


def use_ticket(folder, t):
    im.write_json(os.path.join(folder, "checklist.json"), dict(t, used=True))


def plan(a, cfg, book, now):
    sym, kind, lot, exp = parse_symbol(a.symbol)
    if not im.trading_day(now.date())[0]:
        raise PaperError("NSE is closed today")
    if not FIRST <= now.time() < LAST:
        raise PaperError("new trades only between 09:30 and 15:00; it is %s" % now.strftime("%H:%M"))
    side = "short" if a.short else "long"
    if kind == "option":
        if a.short:
            raise PaperError("options are bought here, never sold first: a sold option can lose without limit")
        if exp <= now.date():
            raise PaperError("this option expires today or has expired: pick a later expiry")
    if a.target is None:
        raise PaperError("no plan, no trade: every trade needs a --target as well as a --stop")
    try:
        by = datetime.time.fromisoformat(a.prove_by).strftime("%H:%M")
    except ValueError:
        raise PaperError("--prove-by must be a time like 11:30")
    if not now.strftime("%H:%M") < by < FLAT.strftime("%H:%M"):
        raise PaperError("--prove-by must be later than now and before 15:10")
    if not a.path.strip():
        raise PaperError("say in --path how the price should move to reach the target")
    if min(a.price, a.stop, a.target) <= 0:
        raise PaperError("price, stop and target must be above zero")
    sign = 1 if side == "long" else -1
    risk = (a.price - a.stop) * sign
    gain = (a.target - a.price) * sign
    if risk <= 0 or gain <= 0:
        raise PaperError("for a %s trade the stop and target must sit on opposite sides of the price" % side)
    if gain / risk < cfg["min_reward_risk"] - 1e-9:
        raise PaperError("the target is only %.2f times the risk; at least %.1f is needed"
                         % (gain / risk, cfg["min_reward_risk"]))
    equity = book["start_capital"] + sum(t.get("pnl", 0) for t in book["trades"])
    limit = cfg["max_option_loss_inr"] if kind == "option" else cfg["max_loss_per_trade_inr"]
    done_check = None
    if cfg["require_checklist"]:
        down = a.short or (kind == "option" and OPTION.match(sym).group(3) == "P")
        done_check = ticket(a.dir, sym, "down" if down else "up", now)
        limit *= done_check["risk_share"]
    fall = drawdown(book)
    if fall >= HALT:
        raise PaperError("the account is %.0f%% below its best: no new trades until the plan is reviewed" % (100 * fall))
    if fall >= BRAKE:
        limit /= 2
    room = equity * cfg["max_position_pct"] / 100
    probe = dict(symbol=sym, kind=kind, side=side, qty=lot)

    def loss(q):
        p = dict(probe, qty=q)
        return round((slip(p, a.price, sign > 0) - slip(p, a.stop, sign < 0)) * sign * q
                     + costs(p, a.price, a.stop), 2)
    if kind == "option":
        qty = lot
    else:
        qty = int(room / a.price)
        while qty > 0 and loss(qty) > limit:
            qty -= 1
        if qty < 1:
            raise PaperError("even one share risks or costs more than your limits")
    cost, lose = round(a.price * qty, 2), loss(qty)
    if lose > limit:
        raise PaperError("one lot would lose about %s at the stop; the limit is %s" % (im.inr(lose), im.inr(limit)))
    if cost > room:
        raise PaperError("this costs %s; one trade may use %s" % (im.inr(cost), im.inr(room)))
    mine, done, live = today(book, now.date())
    if len(mine) >= cfg["max_trades_per_day"]:
        raise PaperError("already %d trades today, the most allowed" % len(mine))
    if kind == "option" and sum(t["kind"] == "option" for t in mine) >= cfg["max_option_trades_per_day"]:
        raise PaperError("already the most option trades allowed today")
    if any(t["symbol"] == sym for t in live):
        raise PaperError("%s is already open" % sym)
    if cost + sum(t["cost"] for t in live) > equity * (1 - cfg["cash_buffer_pct"] / 100):
        raise PaperError("not enough paper cash left after the safety buffer")
    tr = dict(probe, qty=qty, cost=cost, planned_loss=lose)
    risked = sum(worst(t) for t in live) + worst(tr)
    if done - risked < -cfg["max_daily_loss_inr"]:
        raise PaperError("if everything open went wrong the day could lose %s; the hard limit is %s"
                         % (im.inr(risked - done), im.inr(cfg["max_daily_loss_inr"])))
    if done >= cfg["profit_target_inr"]:
        if not a.great:
            raise PaperError("the day's target is reached (%s): stop here, or add --great only for an "
                             "exceptional setup" % im.inr(done))
        if risked > done / 2:
            raise PaperError("after the target a trade may risk half the day's profit (%s) at most"
                             % im.inr(done / 2))
    tr.update(id=len(book["trades"]) + 1, decided=now.replace(microsecond=0).isoformat(), price_seen=a.price,
              stop=a.stop, target=a.target, path=a.path, prove_by=by, setup=a.setup, why=a.why, status="waiting")
    if a.trigger:
        tr["trigger"] = a.price
    if done_check:
        tr["checklist"] = done_check
        use_ticket(a.dir, done_check)
    return tr


def line(t):
    s = "#%d %s %s x%d [%s]" % (t["id"], t["side"], im.display(t["symbol"]) if t["kind"] == "stock"
                                else t["symbol"], t["qty"], t["setup"])
    if t["status"] == "closed":
        return s + " in %.2f, out %.2f (%s): %s after %s charges, %+.2fR" % (
            t["entry"], t["exit"], t["exit_reason"], signed(t["pnl"]), im.inr(t["charges"]), t["r"])
    if t["status"] == "open":
        return s + " open from %.2f, stop %.2f, target %s" % (
            t["entry"], t["stop"], "%.2f" % t["target"] if t["target"] else "none (out at 15:10)")
    if t["status"] == "waiting" and t.get("trigger"):
        return s + " armed: enters only if the price goes %s %.2f before %s" % (
            "above" if t["side"] == "long" else "below", t["trigger"],
            min("14:25", t.get("prove_by") or "14:25"))
    return s + (" waiting for its fill (prices arrive about 15 minutes late)" if t["status"] == "waiting"
                else " cancelled: " + t.get("exit_reason", ""))


def signed(x):
    return ("+" if x >= 0 else "-") + im.inr(abs(x))


def score(rows):
    n = len(rows)
    wins = [t["pnl"] for t in rows if t["pnl"] > 0]
    return "%d trades, %d%% won, %s in all, average %+.2fR" % (
        n, round(100 * len(wins) / n), signed(sum(t["pnl"] for t in rows)), sum(t["r"] for t in rows) / n)


def show(book, cfg, now):
    closed = [t for t in book["trades"] if t["status"] == "closed"]
    print("PAPER ACCOUNT (not real money): %s, started with %s" % (
        im.inr(book["start_capital"] + sum(t["pnl"] for t in closed)), im.inr(book["start_capital"])))
    mine, done, live = today(book, now.date())
    print("Today: %s from %d trade(s). Could still lose %s on open trades. Hard daily stop %s." % (
        signed(done), len(mine), im.inr(sum(worst(t) for t in live)), im.inr(cfg["max_daily_loss_inr"])))
    for t in mine + [t for t in book["trades"] if t["status"] in ("waiting", "open") and t not in mine]:
        print("  " + line(t) + (" WARNING: " + t["warning"] if t.get("warning") else ""))
    if closed:
        print("All closed: " + score(closed))
        for name in sorted({t["setup"] for t in closed}):
            print("  %s: %s" % (name, score([t for t in closed if t["setup"] == name])))
    print("Gate: %d of %d closed paper trades. Few trades prove nothing either way." % (len(closed), GATE))


def main(argv=None, now=None):
    p = argparse.ArgumentParser(description="Paper trading on real prices. Never real money.")
    p.add_argument("--dir", default=HOME, help="folder of the paper book and config.json")
    sub = p.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("open", help="decide a paper trade now")
    o.add_argument("symbol", help="RELIANCE, or a Nifty option like NIFTY261229P25200")
    o.add_argument("--price", type=float, required=True, help="the live price you see; used for sizing, not the fill")
    o.add_argument("--stop", type=float, required=True)
    o.add_argument("--target", type=float, help="required: at least 1.5 times as far away as the stop")
    o.add_argument("--path", required=True, help="how the price should move to reach the target")
    o.add_argument("--prove-by", required=True, help="HH:MM: out if the trade is not in profit by then")
    o.add_argument("--trigger", action="store_true",
                   help="arm it: enter only when the price trades through --price")
    o.add_argument("--short", action="store_true", help="stocks only")
    o.add_argument("--setup", required=True, help="short name of the setup, for the score")
    o.add_argument("--why", required=True, help="the reason, in one sentence")
    o.add_argument("--great", action="store_true", help="an exceptional setup after the day's target")
    k = sub.add_parser("checklist", help="answer the questions that come before a trade")
    k.add_argument("symbol", help="RELIANCE, or NIFTY for its options and futures")
    k.add_argument("--way", choices=("up", "down", "flat"), required=True, help="what the trade needs the price to do")
    k.add_argument("--world", required=True, help="what world markets are doing")
    k.add_argument("--mood", choices=("bullish", "bearish", "mixed"), required=True, help="stocks up against down")
    k.add_argument("--news", required=True, help="news, results or events on it")
    k.add_argument("--moved", type=float, required=True, help="percent moved since yesterday's close, like -0.9")
    k.add_argument("--usual-range", type=float, required=True, help="percent between high and low on a usual day")
    k.add_argument("--tested", choices=("passed", "unproven", "failed"), required=True, help="how the idea did in tests")
    k.add_argument("--evidence", required=True, help="where that test result is")
    c = sub.add_parser("close", help="get out at the next bar")
    c.add_argument("id", type=int)
    sub.add_parser("check", help="fill and close trades from the latest bars, then show the score")
    sub.add_parser("show", help="show the score without fetching prices")
    n = sub.add_parser("lesson", help="write one lesson into lessons.md")
    n.add_argument("text")
    a = p.parse_args(argv)
    now = now or im.to_ist(im.utc_now())
    path = os.path.join(a.dir, "paper.json")
    try:
        im.use_holidays_file(os.path.join(a.dir, "holidays.json"))
        cfg = dict(DEFAULTS)
        saved = im.read_json(os.path.join(a.dir, "config.json"), "config", required=False, default=None) or {}
        cfg.update({k: v for k, v in saved.items() if k in cfg})
        book = load(path, cfg)
        if a.cmd == "lesson":
            os.makedirs(a.dir, exist_ok=True)
            with open(os.path.join(a.dir, "lessons.md"), "a", encoding="utf-8") as fh:
                fh.write("- %s: %s\n" % (now.date().isoformat(), a.text))
            print("Lesson saved.")
            return 0
        if a.cmd == "checklist":
            t = checklist(a, now)
            im.write_json(os.path.join(a.dir, "checklist.json"), t)
            print("Checklist passed for %s going %s, good for %d minutes and one trade. It may risk %d%% of the usual limit."
                  % (t["symbol"], t["way"], CHECK_MINUTES, 100 * t["risk_share"]))
            if t["warning"]:
                print("Warning: " + t["warning"])
            return 0
        notes = refresh(book, now) if a.cmd in ("open", "check", "close") else []
        if a.cmd == "open":
            if notes:
                im.write_json(path, book)
                raise PaperError("open trades could not be checked, so no new trade: " + "; ".join(notes))
            try:
                tr = plan(a, cfg, book, now)
            finally:
                im.write_json(path, book)
            book["trades"].append(tr)
            print("PAPER trade noted at %s: %s. Planned loss %s, uses %s." % (
                now.strftime("%H:%M:%S"), line(tr), im.inr(tr["planned_loss"]), im.inr(tr["cost"])))
        elif a.cmd == "close":
            tr = next((t for t in book["trades"] if t["id"] == a.id), None)
            if not tr or tr["status"] not in ("waiting", "open"):
                raise PaperError("trade #%d is not open" % a.id)
            tr.setdefault("close_asked", now.replace(microsecond=0).isoformat())
            print("Will close #%d at the first bar after %s." % (a.id, now.strftime("%H:%M:%S")))
        if a.cmd != "show":
            im.write_json(path, book)
        for x in notes:
            print(x)
        if a.cmd in ("check", "show"):
            show(book, cfg, now)
        return 0
    except (PaperError, im.MarketError) as e:
        print("No: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
