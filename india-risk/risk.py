#!/usr/bin/env python3
"""Risk Manager for india-risk: sizes an intraday trade to your max loss (charges included) and
checks it against your limits. Standard library only, no network. It never places an order:
it writes a ticket you can read, and you place the trade yourself at your broker, if at all.

    python3 risk.py size                      # trader-india/plan.json -> trader-india/ticket.json
    python3 risk.py size --no-write --json
    python3 risk.py check                     # PASS / BLOCK for trader-india/ticket.json
    python3 risk.py check --now "2026-12-11 09:46"
    python3 risk.py journal add               # you placed the ticket yourself: log it (--fill PRICE)
    python3 risk.py journal close RELIANCE --exit 1276.40
    python3 risk.py journal show              # today's trades and how much of your limits they use
    python3 risk.py limits --capital "2 lakh" --max-loss 1000 --max-daily-loss 3000
                                              # save the limits you say in chat to trader-india/config.json
    python3 risk.py limits                    # show the limits in force, yours and the pack's defaults
    python3 risk.py size --capital 2L --max-loss 1500   # or give them for one run only

Limits from chat: every limit has an option (--capital, --max-loss, --max-daily-loss,
--max-trades, --min-rr, --max-position-pct, --max-order, --min-order, --buffer-pct,
--no-entries-before, --no-entries-after, --flat-by, --block, --brokerage-flat,
--brokerage-pct, --allow-leverage/--leverage). An option beats trader-india/config.json, which
beats the pack's defaults. Amounts read the way people say them: 200000, 2,00,000, "2 lakh",
2L, "1.5 crore", 1.5cr, 50k, Rs 1,000, ₹1,000. Every report says which limits are yours and
which are defaults.

size   The whole shares that fit inside four limits, the smallest wins:
         loss      qty x (entry - stop) + the round trip's charges at the stop <= max_loss_per_trade_inr
         position  capital x max_position_pct / entry
         order     max_order_inr / entry
         cash      (cash - the cash buffer) x leverage / entry   (leverage 1 unless allow_leverage)
       The entry it sizes at is the HIGHER of the plan's entry and a fresh price (under 15 minutes
       old) in trader-india/prices.json: a price that ran up means a bigger loss at the same stop.
       Refused, with the reason: zero shares, under min_order_inr, reward:risk after charges under
       min_reward_risk, stop not below / target not above the entry, a plan for another day, a
       blocked ticker, a short.
check  Blocks a ticket on any of: format (an NSE / BSE symbol, whole shares, a buy), blocked,
       size, position, cash or leverage, stop (required, below the entry, on the tick grid),
       target (above, on the grid), loss (charges included), reward:risk after charges, daily
       loss (today's journal: open trades at their full max loss, closed ones at their real loss),
       trades per day, an open trade in the same stock, the entry window (no_entries_before /
       no_entries_after, IST) and the market being shut (weekend, NSE holiday).
journal What you tell it you did at your broker. It is the only record of today's trades the
       daily limits can see, so log every trade you take, including ones this pack did not plan.

Charges are estimates (see inmarket.py): STT, exchange, SEBI, stamp duty, GST and your brokerage
plan from "charges" in the config. Your contract note is the real figure.
Exit codes: size 0 = a ticket, 1 = refused. check 0 = every ticket passed, 1 = a block.
"""

import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

DEFAULTS = {
    "capital_inr": None, "cash_buffer_pct": 10, "max_position_pct": 50, "max_order_inr": 100000,
    "min_order_inr": 1000, "max_loss_per_trade_inr": 1000, "max_daily_loss_inr": 3000,
    "max_trades_per_day": 3, "min_reward_risk": 1.0, "require_stop": True,
    "no_entries_before": "09:30", "no_entries_after": "15:00", "flat_by": "15:10",
    "blocked": [], "allow_short": False, "allow_leverage": False, "leverage": 1, "charges": {},
}
MAX_LEVERAGE = 5          # SEBI's peak-margin rules cap intraday equity leverage at about 5x (20 % margin)
FRESH_MINUTES = 15
DD = im.DATA_DIR
P = {k: os.path.join(DD, v) for k, v in {
    "plan": "plan.json", "ticket": "ticket.json", "config": "config.json", "portfolio": "portfolio.json",
    "prices": "prices.json", "journal": "journal.json", "risk": os.path.join("state", "risk.json")}.items()}
NOTE = ("A ticket is a proposal for you to read. Nothing here sends an order to a broker: if you take the trade, "
        "you place it yourself.")


class RiskError(Exception):
    pass


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# (option, config key, kind, words for reports)
LIMITS = [
    ("--capital", "capital_inr", "money", "capital"),
    ("--max-loss", "max_loss_per_trade_inr", "money", "max loss a trade"),
    ("--max-daily-loss", "max_daily_loss_inr", "money", "max loss a day"),
    ("--max-trades", "max_trades_per_day", "int", "trades a day"),
    ("--min-rr", "min_reward_risk", "float", "min reward:risk"),
    ("--max-position-pct", "max_position_pct", "float", "max position % of capital"),
    ("--max-order", "max_order_inr", "money", "max order"),
    ("--min-order", "min_order_inr", "money", "min order"),
    ("--buffer-pct", "cash_buffer_pct", "float", "cash buffer %"),
    ("--no-entries-before", "no_entries_before", "time", "no entries before"),
    ("--no-entries-after", "no_entries_after", "time", "no entries after"),
    ("--flat-by", "flat_by", "time", "flat by"),
    ("--leverage", "leverage", "float", "leverage"),
]
MONEY_WORDS = {"k": 1e3, "thousand": 1e3, "l": 1e5, "lac": 1e5, "lacs": 1e5, "lakh": 1e5, "lakhs": 1e5,
               "cr": 1e7, "crore": 1e7, "crores": 1e7}


def parse_money(text):
    """'2 lakh' -> 200000.0; also 2L, 2,00,000, '1.5 crore', 1.5cr, 50k, Rs 1,000, INR 1000."""
    t = str(text).strip().lower().replace("₹", "").replace(",", "")
    t = re.sub(r"^(?:rs\.?|inr)\s*", "", t).strip()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([a-z]*)\.?$", t)
    if not m or (m.group(2) and m.group(2) not in MONEY_WORDS):
        raise RiskError("%r is not an amount: write it like 200000, 2,00,000, 2 lakh, 2L, 1.5 crore or 50k" % text)
    v = float(m.group(1)) * MONEY_WORDS.get(m.group(2), 1)
    if v < 0:
        raise RiskError("an amount cannot be negative: %r" % text)
    return v


def _cast(kind, text, flag):
    if kind == "money":
        return parse_money(text)
    if kind == "time":
        im.parse_hhmm(text, flag)
        h, m = str(text).strip().split(":")
        return "%02d:%02d" % (int(h), int(m))
    try:
        v = float(str(text).strip().rstrip("%").rstrip("x").rstrip("X"))
    except ValueError:
        raise RiskError("%s wants a number, not %r" % (flag, text))
    return int(v) if kind == "int" else v


def chat_limits(a):
    """The limits given as options on this run: {config key: value}."""
    out = {}
    for flag, key, kind, _ in LIMITS:
        v = getattr(a, flag[2:].replace("-", "_"), None)
        if v is not None:
            out[key] = _cast(kind, v, flag)
    if getattr(a, "block", None):
        out["blocked"] = [im.normalize(b) for b in a.block]
    if getattr(a, "allow_leverage", None):
        out["allow_leverage"] = True
    if getattr(a, "no_leverage", None):
        out["allow_leverage"], out["leverage"] = False, 1
    charges = {}
    if getattr(a, "brokerage_flat", None) is not None:
        charges["brokerage_flat"] = parse_money(a.brokerage_flat)
    if getattr(a, "brokerage_pct", None) is not None:
        charges["brokerage_pct"] = _cast("float", a.brokerage_pct, "--brokerage-pct")
    if charges:
        out["charges"] = charges
    return out


def merge_blocked(old, new):
    out = [im.normalize(b) for b in old or []]
    return out + [b for b in new if b not in out]


def load_config(path, a=None, require_capital=True):
    file_doc = im.read_json(path, "config", required=False, default={}) or {}
    if not isinstance(file_doc, dict):
        raise RiskError("%s should be a JSON object" % path)
    cfg = im.read_config(path, DEFAULTS)
    over = chat_limits(a) if a is not None else {}
    yours = {k for k in file_doc if not k.startswith("_")} | set(over)
    if "charges" in over:
        cfg["charges"] = dict(cfg.get("charges") or {}, **over.pop("charges"))
    if "blocked" in over:
        over["blocked"] = merge_blocked(cfg.get("blocked"), over["blocked"])
    cfg.update(over)
    cfg["_yours"] = sorted(yours)
    if require_capital and (f(cfg.get("capital_inr")) is None or f(cfg["capital_inr"]) <= 0):
        raise RiskError("no capital set. Ask the user how many rupees this trading is for and their max loss a trade, "
                        "then run: risk.py limits --capital \"2 lakh\" --max-loss 1000 (or add --capital to this "
                        "command)")
    cap, per, day = f(cfg.get("capital_inr")), f(cfg.get("max_loss_per_trade_inr")), f(cfg.get("max_daily_loss_inr"))
    if cap and per and per >= cap:
        raise RiskError("max loss a trade (%s) is not below capital (%s): check the amounts" % (im.inr(per, 0), im.inr(cap, 0)))
    if per and day and day < per:
        raise RiskError("max loss a day (%s) is below max loss a trade (%s): no trade could pass" % (im.inr(day, 0), im.inr(per, 0)))
    lev = f(cfg.get("leverage")) or 1
    if cfg.get("allow_leverage") and not 1 <= lev <= MAX_LEVERAGE:
        raise RiskError("leverage must be between 1 and %d" % MAX_LEVERAGE)
    return cfg


def load_prices(path):
    doc = im.read_json(path, "prices", required=False, default={}) or {}
    prices = doc.get("prices", {}) if isinstance(doc, dict) else {}
    as_of = im.parse_utc(doc.get("as_of")) if isinstance(doc, dict) else None
    detail = doc.get("detail") or {} if isinstance(doc, dict) else {}
    out = {}
    for s, p in prices.items():
        if f(p) is None:
            continue
        d = detail.get(s) or {}
        out[str(s).upper()] = (float(p), im.parse_utc(d.get("time")) or im.parse_utc(d.get("fetched")) or as_of)
    return out


def fresh_price(prices, sym, now_utc):
    p = prices.get(sym)
    if not p or p[1] is None:
        return None, bool(p)
    age = (now_utc - p[1]).total_seconds()
    return (p[0], False) if -60 <= age <= FRESH_MINUTES * 60 else (None, True)


def cash_of(cfg, portfolio):
    if portfolio and f(portfolio.get("cash")) is not None:
        return f(portfolio["cash"]), "trader-india/portfolio.json"
    return f(cfg["capital_inr"]), "your capital"


def round_trip(qty, entry, exit_price, exchange, cfg):
    return im.intraday_charges(qty * entry, qty * exit_price, exchange, cfg)["total"]


def economics(qty, entry, stop, target, exchange, cfg):
    """Loss at the stop and gain at the target for qty shares, both with the round trip's charges."""
    c_stop = round_trip(qty, entry, stop, exchange, cfg)
    c_tgt = round_trip(qty, entry, target, exchange, cfg) if target else 0.0
    loss = qty * (entry - stop) + c_stop
    gain = qty * (target - entry) - c_tgt if target else None
    return {"gross_loss": round(qty * (entry - stop), 2), "charges_at_stop": round(c_stop, 2),
            "max_loss": round(loss, 2), "charges_at_target": round(c_tgt, 2),
            "net_gain_at_target": round(gain, 2) if gain is not None else None,
            "rr_gross": round((target - entry) / (entry - stop), 2) if target else None,
            "rr_net": round(gain / loss, 2) if gain is not None and loss > 0 else None}


# ---------------------------------------------------------------- journal

def journal_today(journal, today):
    return [t for t in (journal or {}).get("trades", []) if t.get("date") == today]


def used_today(trades):
    """(entries, loss counted against the daily limit, open symbols)."""
    loss, open_syms = 0.0, set()
    for t in trades:
        if t.get("status") == "open":
            loss += f(t.get("max_loss")) or 0.0
            open_syms.add(t.get("symbol"))
        else:
            net = f(t.get("net_result"))
            if net is not None and net < 0:
                loss += -net
    return len(trades), round(loss, 2), open_syms


# ---------------------------------------------------------------- size

def size(plan, cfg, prices, portfolio, now_utc):
    sym = im.normalize(plan.get("symbol") or "")
    exch = im.exchange_of(sym)
    if str(plan.get("side") or "buy").lower() not in ("buy", "long"):
        raise RiskError("this pack sizes longs only")
    today = im.to_ist(now_utc).date().isoformat()
    if plan.get("date") and plan["date"] != today:
        raise RiskError("the plan is for %s, not today (%s): make a new one with /india-exit" % (plan["date"], today))
    if sym in {im.normalize(b) for b in cfg.get("blocked") or []}:
        raise RiskError("%s is on your blocked list" % im.display(sym))
    pe, stop, target = f(plan.get("entry")), f(plan.get("stop")), f(plan.get("target"))
    if not pe or not stop:
        raise RiskError("the plan needs an entry and a stop (run /india-exit)")
    live, stale = fresh_price(prices, sym, now_utc)
    ref, ref_from = pe, "the plan's entry"
    notes = []
    if live and live > pe + 0.005:
        ref, ref_from = live, "the latest price"
        notes.append("%s last %s is above the plan's entry %s: sized from %s" % (
            im.display(sym), im.px(live), im.px(pe), im.px(live)))
    elif stale:
        notes.append("the %s price in trader-india/prices.json is older than %d minutes: not used" % (
            im.display(sym), FRESH_MINUTES))
    if stop >= ref:
        raise RiskError("the stop %s is not below the entry %s: the move already went through it" % (im.px(stop), im.px(ref)))
    if target and target <= ref:
        raise RiskError("the target %s is not above the entry %s: the move it waited for already happened"
                        % (im.px(target), im.px(ref)))
    capital = f(cfg["capital_inr"])
    cash, cash_from = cash_of(cfg, portfolio)
    lev = (f(cfg.get("leverage")) or 1) if cfg.get("allow_leverage") else 1
    buffer_ = capital * float(cfg.get("cash_buffer_pct") or 0) / 100.0
    risk = ref - stop
    max_loss = f(cfg.get("max_loss_per_trade_inr"))
    q_loss = int(max_loss // risk) if max_loss else 10 ** 9
    while q_loss > 0 and economics(q_loss, ref, stop, target, exch, cfg)["max_loss"] > max_loss + 0.005:
        q_loss -= 1
    limits = [
        ("loss", q_loss, "%s max loss / %s risk a share, charges included" % (im.inr(max_loss, 0), im.px(risk))),
        ("position", int(capital * float(cfg.get("max_position_pct") or 100) / 100.0 // ref),
         "%s%% of %s / %s" % (cfg.get("max_position_pct"), im.inr(capital, 0), im.px(ref))),
        ("order", int(float(cfg.get("max_order_inr") or 1e15) // ref),
         "%s max order / %s" % (im.inr(cfg.get("max_order_inr") or 0, 0), im.px(ref))),
        ("cash", int(max(0.0, (cash - buffer_) * lev) // ref),
         "(%s %s - %s buffer)%s / %s" % (cash_from, im.inr(cash, 0), im.inr(buffer_, 0),
                                         (" x %gx leverage" % lev) if lev > 1 else "", im.px(ref))),
    ]
    qty = max(0, min(q for _, q, _ in limits))
    decided = min(limits, key=lambda x: x[1])[0]
    if qty <= 0:
        why = {"loss": "one share risks %s at the stop with charges, more than your %s max loss" % (
            im.inr(economics(1, ref, stop, target, exch, cfg)["max_loss"]), im.inr(max_loss, 0)),
               "cash": "no cash left above your buffer", "position": "your position cap is under one share",
               "order": "your max order is under one share"}[decided]
        raise RiskError("0 shares: %s. Use a closer stop from /india-exit, or skip the trade." % why)
    econ = economics(qty, ref, stop, target, exch, cfg)
    value = round(qty * ref, 2)
    if value < float(cfg.get("min_order_inr") or 0) - 0.005:
        raise RiskError("%d shares = %s, under your %s minimum order" % (qty, im.inr(value), im.inr(cfg["min_order_inr"], 0)))
    mrr = f(cfg.get("min_reward_risk"))
    if mrr and econ["rr_net"] is not None and econ["rr_net"] < mrr - 1e-9:
        raise RiskError("reward:risk after charges is %.2f (gross %.2f), under your minimum %g: the charges on %d shares "
                        "(%s at the stop, %s at the target) eat the edge. Skip it, or plan a farther target."
                        % (econ["rr_net"], econ["rr_gross"], mrr, qty, im.inr(econ["charges_at_stop"]),
                           im.inr(econ["charges_at_target"])))
    ticket = {"created_by": "india-risk", "created_at": im.iso(now_utc), "date": today, "symbol": sym,
              "exchange": exch, "side": "buy", "qty": qty, "product": "intraday", "order_hint": "buy %d %s; stop-loss "
              "%s; target %s; flat by %s IST" % (qty, im.display(sym), im.px(stop), im.px(target) if target else "none",
                                                 plan.get("flat_by") or cfg["flat_by"]),
              "entry_ref": round(ref, 2), "entry_from": ref_from, "stop": stop, "target": target,
              "tick": plan.get("tick"), "flat_by": plan.get("flat_by") or cfg["flat_by"], "value": value,
              "leverage": lev, "decided_by": decided,
              "limits": [{"limit": n, "shares": q, "math": m} for n, q, m in limits], "setup": plan.get("setup"),
              "entry_time": plan.get("entry_time"), "note": NOTE}
    ticket.update(econ)
    return ticket, notes


def size_lines(t, notes):
    out = ["Size: %s, %s, entry %s (%s), stop %s, target %s." % (
        im.display(t["symbol"]), t["date"], im.px(t["entry_ref"]), t["entry_from"], im.px(t["stop"]),
        im.px(t["target"]) if t["target"] else "none")]
    for lim in t["limits"]:
        out.append("  %-9s %-8s %s%s" % (lim["limit"], "%d" % lim["shares"] if lim["shares"] < 10 ** 8 else "-",
                                         lim["math"], "   <- decides it" if lim["limit"] == t["decided_by"] else ""))
    out.append("%d shares = %s%s." % (t["qty"], im.inr(t["value"]), (" on %gx leverage" % t["leverage"])
                                       if t["leverage"] > 1 else ""))
    out.append("Max loss at the stop: %s (%s on the shares + %s charges)." % (
        im.inr(t["max_loss"]), im.inr(t["gross_loss"]), im.inr(t["charges_at_stop"])))
    if t["target"]:
        out.append("Reward:risk %.2f before charges, %.2f after (charges %s at the target)." % (
            t["rr_gross"], t["rr_net"], im.inr(t["charges_at_target"])))
    for n in notes:
        out.append("Note: " + n + ".")
    out.append("A stop is a plan, not a guarantee: a gap or a stock frozen at its circuit limit can fill far past it.")
    return out


# ---------------------------------------------------------------- check

def fingerprint(t):
    core = {k: t.get(k) for k in ("symbol", "side", "qty", "entry_ref", "stop", "target", "date")}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def window_reasons(now_utc, cfg):
    local = im.to_ist(now_utc)
    d, t = local.date(), local.time().replace(second=0, microsecond=0)
    ok, why = im.trading_day(d)
    stamp = local.strftime("%a %Y-%m-%d %H:%M")
    if not ok:
        return ["window: the market is shut today (%s, %s IST)" % (why, stamp)]
    if local.time() < im.OPEN or local.time() >= im.CLOSE:
        return ["window: the normal market is closed (%s IST; it runs 09:15 to 15:30)" % stamp]
    before = cfg.get("no_entries_before")
    after = cfg.get("no_entries_after")
    if before and t < im.parse_hhmm(before, "no_entries_before"):
        return ["window: no new entries before %s IST (it is %s)" % (before, im.hm(t))]
    if after and t > im.parse_hhmm(after, "no_entries_after"):
        return ["window: no new entries after %s IST (it is %s)" % (after, im.hm(t))]
    return []


def check(tickets, cfg, portfolio=None, prices=None, journal=None, now_utc=None):
    now_utc = now_utc or im.utc_now()
    local = im.to_ist(now_utc)
    today = local.date().isoformat()
    prices = prices or {}
    trades = journal_today(journal, today)
    n_today, loss_today, open_syms = used_today(trades)
    capital = f(cfg["capital_inr"])
    cash, _ = cash_of(cfg, portfolio)
    lev = (f(cfg.get("leverage")) or 1) if cfg.get("allow_leverage") else 1
    buffer_ = capital * float(cfg.get("cash_buffer_pct") or 0) / 100.0
    blocked = set()
    for b in cfg.get("blocked") or []:
        try:
            blocked.add(im.normalize(b))
        except im.MarketError:
            pass
    win = window_reasons(now_utc, cfg)
    top_warn = [x for x in [im.calendar_note(local.date())] if x]
    if lev > 1:
        top_warn.append("leverage is on (%gx): a loss is a loss of your own cash, the borrowed part included" % lev)
    results, batch_n, batch_loss, seen = [], 0, 0.0, set()
    for i, t in enumerate(tickets, 1):
        reasons, warns, info = [], [], []
        try:
            sym = im.normalize(t.get("symbol") or "")
        except im.MarketError as e:
            sym = str(t.get("symbol"))
            reasons.append("format: %s" % e)
        exch = im.exchange_of(sym)
        side = str(t.get("side") or "").lower()
        qty = t.get("qty")
        if side != "buy":
            reasons.append("short: this pack checks buys only" if side in ("sell", "short") and not cfg.get("allow_short")
                           else "format: side must be buy, got %r" % t.get("side"))
        if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
            reasons.append("format: qty must be a whole number of shares above 0, got %r" % qty)
            qty = 0
        if t.get("date") and t["date"] != today:
            reasons.append("date: the ticket is for %s, not today (%s): size it again" % (t["date"], today))
        ref, stop, target = f(t.get("entry_ref") or t.get("entry")), f(t.get("stop")), f(t.get("target"))
        live, stale = fresh_price(prices, sym, now_utc)
        if ref and live and live > ref + 0.005:
            info.append("%s last %s is above the ticket's entry %s: the risk is measured from %s" % (
                im.display(sym), im.px(live), im.px(ref), im.px(live)))
            ref = live
        elif stale:
            warns.append("the %s price in prices.json is older than %d minutes: not used" % (im.display(sym), FRESH_MINUTES))
        if not ref:
            reasons.append("price: no entry price on the ticket")
        if sym in blocked:
            reasons.append("blocked: %s is on your blocked list" % im.display(sym))
        value = qty * ref if ref else 0.0
        if ref:
            if value < float(cfg.get("min_order_inr") or 0) - 0.005:
                reasons.append("size: %s is under your %s minimum order" % (im.inr(value), im.inr(cfg["min_order_inr"], 0)))
            if cfg.get("max_order_inr") and value > float(cfg["max_order_inr"]) + 0.005:
                reasons.append("size: %s is over your %s max order" % (im.inr(value), im.inr(cfg["max_order_inr"], 0)))
            cap = capital * float(cfg.get("max_position_pct") or 100) / 100.0
            if value > cap + 0.005:
                reasons.append("position: %s is %.1f%% of your %s capital, over your %s%% cap" % (
                    im.inr(value), 100 * value / capital, im.inr(capital, 0), cfg.get("max_position_pct")))
            room = (cash - buffer_) * lev
            if value > room + 0.005:
                reasons.append("cash: needs %s but only %s is free above your %s buffer%s" % (
                    im.inr(value), im.inr(max(room, 0)), im.inr(buffer_, 0),
                    "" if cfg.get("allow_leverage") else " (leverage is off)"))
        econ = None
        if not stop:
            if cfg.get("require_stop", True):
                reasons.append("stop: no stop. Every entry needs one (\"require_stop\": true): /india-exit sets it")
        elif ref:
            tick = im.tick_for(ref, t.get("tick"))
            if stop >= ref - 0.005:
                reasons.append("stop: the stop %s must be below the entry %s" % (im.px(stop), im.px(ref)))
            elif not im.on_tick(stop, tick):
                reasons.append("stop: %s is not on the %.2f tick grid; the exchange rejects it" % (im.px(stop), float(tick)))
            if target and target <= ref + 0.005:
                reasons.append("target: the target %s must be above the entry %s" % (im.px(target), im.px(ref)))
            elif target and not im.on_tick(target, tick):
                reasons.append("target: %s is not on the %.2f tick grid" % (im.px(target), float(tick)))
            if stop < ref and qty:
                econ = economics(qty, ref, stop, target if target and target > ref else None, exch, cfg)
                ml = f(cfg.get("max_loss_per_trade_inr"))
                if ml and econ["max_loss"] > ml + 0.005:
                    reasons.append("loss: %d x %s = %s at the stop + %s charges = %s, over your %s max loss per trade" % (
                        qty, im.px(ref - stop), im.inr(econ["gross_loss"]), im.inr(econ["charges_at_stop"]),
                        im.inr(econ["max_loss"]), im.inr(ml, 0)))
                mrr = f(cfg.get("min_reward_risk"))
                if mrr and econ["rr_net"] is not None and econ["rr_net"] < mrr - 1e-9:
                    reasons.append("reward:risk: %.2f after charges (%.2f before) is under your minimum %g" % (
                        econ["rr_net"], econ["rr_gross"], mrr))
                elif mrr and not target:
                    reasons.append("reward:risk: no target to measure it against (min_reward_risk %g)" % mrr)
        daily = f(cfg.get("max_daily_loss_inr"))
        if daily and econ:
            used = loss_today + batch_loss
            if used + econ["max_loss"] > daily + 0.005:
                reasons.append("daily loss: %s already counted today + %s for this one = %s, over your %s daily limit"
                               % (im.inr(used), im.inr(econ["max_loss"]), im.inr(used + econ["max_loss"]), im.inr(daily, 0)))
        cap_t = int(cfg.get("max_trades_per_day") or 0)
        if cap_t and n_today + batch_n >= cap_t:
            reasons.append("trades: %d taken today + %d passed in this batch; your limit is %d a day" % (
                n_today, batch_n, cap_t))
        if sym in open_syms:
            reasons.append("duplicate: an open %s trade is already in today's journal" % im.display(sym))
        if sym in seen:
            reasons.append("duplicate: a second %s ticket in this batch" % im.display(sym))
        seen.add(sym)
        reasons.extend(win)
        if econ:
            info.append("entry %s, stop %s, target %s: risk %s a share, %d shares = %s" % (
                im.px(ref), im.px(stop), im.px(target) if target else "none", im.px(ref - stop), qty, im.inr(value)))
            info.append("max loss %s with charges (limit %s), reward:risk %s after charges (min %g)" % (
                im.inr(econ["max_loss"]), im.inr(cfg.get("max_loss_per_trade_inr") or 0, 0),
                "%.2f" % econ["rr_net"] if econ["rr_net"] is not None else "n/a", f(cfg.get("min_reward_risk")) or 0))
        info.append("today before this: %d of %s trades, %s of %s daily loss" % (
            n_today + batch_n, cap_t or "unlimited", im.inr(loss_today + batch_loss), im.inr(daily, 0) if daily else "no limit"))
        verdict = "BLOCK" if reasons else "PASS"
        if verdict == "PASS":
            batch_n += 1
            batch_loss += econ["max_loss"] if econ else 0.0
            cash -= value / lev
        results.append({"index": i, "symbol": sym, "qty": qty, "verdict": verdict, "reasons": reasons,
                        "warnings": warns, "info": info, "fingerprint": fingerprint(t),
                        "max_loss": econ["max_loss"] if econ else None, "rr_net": econ["rr_net"] if econ else None})
    return {"date": today, "now_ist": local.strftime("%Y-%m-%d %H:%M"), "results": results,
            "pass": sum(1 for r in results if r["verdict"] == "PASS"),
            "block": sum(1 for r in results if r["verdict"] == "BLOCK"), "warnings": top_warn,
            "today": {"trades": n_today, "loss_counted": loss_today}}


def check_lines(res):
    out = ["WARNING: " + w for w in res["warnings"]]
    if out:
        out.append("")
    for r in res["results"]:
        out.append("%-5s #%d buy %s %d shares" % (r["verdict"], r["index"], im.display(r["symbol"]), r["qty"]))
        out += ["          " + x for x in r["info"]]
        out += ["        - " + x for x in r["reasons"]]
        out += ["        ~ " + x for x in r["warnings"]]
    out.append("")
    out.append("%d passed, %d blocked at %s IST." % (res["pass"], res["block"], res["now_ist"]))
    out.append("A blocked ticket should not be traded. Fix the plan or your rules, then check again." if res["block"]
               else "Every ticket passed. A PASS is a rules check, not a recommendation: whether to trade is your call, "
                    "and you place it yourself at your broker.")
    return out


# ---------------------------------------------------------------- commands

def _tickets(path):
    doc = im.read_json(path, "ticket (run risk.py size first)")
    items = doc.get("tickets", [doc]) if isinstance(doc, dict) else doc
    if not isinstance(items, list) or not items:
        raise RiskError("no tickets in %s" % path)
    return items


def limits_lines(cfg):
    yours = set(cfg.get("_yours") or [])
    mine, dflt = [], []
    for _, key, kind, words in LIMITS:
        v = cfg.get(key)
        if v is None or (key == "leverage" and not cfg.get("allow_leverage")):
            continue
        shown = im.inr(v, 0) if kind == "money" else ("%g" % v if isinstance(v, (int, float)) else str(v))
        (mine if key in yours else dflt).append("%s %s" % (words, shown))
    if cfg.get("blocked"):
        (mine if "blocked" in yours else dflt).append("blocked %s" % ", ".join(im.display(im.normalize(b))
                                                                            for b in cfg["blocked"]))
    ch = cfg.get("charges") or {}
    if "brokerage_flat" in ch or "brokerage_pct" in ch:
        b = "brokerage " + " / ".join(x for x in (
            im.inr(ch["brokerage_flat"], 0) + " an order" if "brokerage_flat" in ch else "",
            "%g%%" % ch["brokerage_pct"] if "brokerage_pct" in ch else "") if x)
        (mine if "charges" in yours else dflt).append(b)
    out = []
    if mine:
        out.append("Your limits: " + "; ".join(mine) + ".")
    if dflt:
        out.append("Pack defaults (say if you want them different): " + "; ".join(dflt) + ".")
    return out


def cmd_limits(a):
    over = chat_limits(a)
    cfg = load_config(a.config, a, require_capital=False)
    if over:
        doc = im.read_json(a.config, "config", required=False, default={}) or {}
        if "charges" in over:
            doc["charges"] = dict(doc.get("charges") or {}, **over.pop("charges"))
        if "blocked" in over:
            over["blocked"] = merge_blocked(doc.get("blocked"), over["blocked"])
        doc.update(over)
        doc.setdefault("_readme", "Your india-risk limits. Set from chat with risk.py limits; edit freely.")
        im.write_json(a.config, doc)
        cfg = load_config(a.config, None, require_capital=False)
        print("Saved to %s." % a.config)
    if f(cfg.get("capital_inr")) is None:
        print("No capital set yet. Tell me the rupees this trading is for and your max loss a trade, e.g. "
              "risk.py limits --capital \"2 lakh\" --max-loss 1000.")
    print("\n".join(limits_lines(cfg)))
    return 0


def cmd_size(a):
    now = im.parse_now(a.now)
    cfg = load_config(a.config, a)
    plan = im.read_json(a.plan, "plan (run /india-exit first)")
    t, notes = size(plan, cfg, load_prices(a.prices), im.read_json(a.portfolio, "portfolio", required=False), now)
    if not a.no_write:
        im.write_json(a.out, t)
    if a.json:
        print(json.dumps(dict(t, notes=notes), indent=2, ensure_ascii=False))
        return 0
    print("\n".join(size_lines(t, notes) + limits_lines(cfg)))
    if not a.no_write:
        print("Wrote %s. Next: risk.py check. %s" % (a.out, NOTE))
    return 0


def cmd_check(a):
    now = im.parse_now(a.now)
    cfg = load_config(a.config, a)
    res = check(_tickets(a.ticket), cfg, im.read_json(a.portfolio, "portfolio", required=False),
                load_prices(a.prices), im.read_json(a.journal, "journal", required=False, default={}), now)
    if not a.no_write:
        im.write_json(a.out, dict(res, checked_at=im.iso(im.utc_now()), ticket_file=a.ticket))
    print(json.dumps(res, indent=2, ensure_ascii=False) if a.json else "\n".join(check_lines(res) + limits_lines(cfg)))
    return 1 if res["block"] else 0


def cmd_journal(a):
    now = im.parse_now(a.now)
    today = im.to_ist(now).date().isoformat()
    journal = im.read_json(a.journal, "journal", required=False, default={"trades": []}) or {"trades": []}
    journal.setdefault("trades", [])
    cfg = load_config(a.config, a, require_capital=False)
    if a.action == "add":
        t = _tickets(a.ticket)[0]
        sym = im.normalize(t["symbol"])
        state = im.read_json(a.risk_state, "risk verdicts", required=False, default={}) or {}
        passed = any(r.get("fingerprint") == fingerprint(t) and r.get("verdict") == "PASS" for r in state.get("results", []))
        if state.get("date") != today:
            passed = False
        fill = a.fill if a.fill is not None else f(t.get("entry_ref"))
        qty = a.qty or t["qty"]
        econ = economics(qty, fill, f(t["stop"]), f(t.get("target")), im.exchange_of(sym), cfg)
        rec = {"date": today, "symbol": sym, "qty": qty, "entry": fill, "stop": t["stop"], "target": t.get("target"),
               "max_loss": econ["max_loss"], "status": "open", "logged_at": im.iso(now), "risk_passed": passed}
        journal["trades"].append(rec)
        im.write_json(a.journal, journal)
        print("Logged %s: %d shares at %s, stop %s, max loss %s with charges.%s" % (
            im.display(sym), qty, im.px(fill), im.px(t["stop"]), im.inr(econ["max_loss"]),
            "" if passed else " Note: this exact ticket did not pass risk.py check today."))
        return 0
    if a.action == "close":
        if not a.symbol or a.exit is None:
            raise RiskError("journal close needs a symbol and --exit PRICE")
        sym = im.normalize(a.symbol)
        opens = [t for t in journal["trades"] if t.get("symbol") == sym and t.get("status") == "open" and t.get("date") == today]
        if not opens:
            raise RiskError("no open %s trade in today's journal" % im.display(sym))
        t = opens[-1]
        ch = round_trip(t["qty"], t["entry"], a.exit, im.exchange_of(sym), cfg)
        net = round(t["qty"] * (a.exit - t["entry"]) - ch, 2)
        risk = t["qty"] * (t["entry"] - t["stop"])
        t.update(status="closed", exit=a.exit, charges=round(ch, 2), net_result=net,
                 r=round(net / risk, 2) if risk > 0 else None, closed_at=im.iso(now))
        im.write_json(a.journal, journal)
        print("Closed %s at %s: %+.2fR after %s charges.%s" % (
            im.display(sym), im.px(a.exit), t["r"] or 0, im.inr(ch),
            (" %s counts against today's daily loss limit." % im.inr(-net)) if net < 0 else ""))
        return 0
    trades = journal_today(journal, today)
    n, loss, open_syms = used_today(trades)
    print("Journal for %s: %d trade(s), %d open." % (today, n, len(open_syms)))
    for t in trades:
        print("  %-16s %4d @ %-10s stop %-10s %s" % (im.display(t["symbol"]), t["qty"], im.px(t["entry"]), im.px(t["stop"]),
              ("open, max loss %s" % im.inr(t["max_loss"])) if t["status"] == "open" else
              ("closed at %s, %+.2fR" % (im.px(t["exit"]), t.get("r") or 0))))
    print("Counted against your limits: %d of %s trades, %s of %s daily loss." % (
        n, cfg.get("max_trades_per_day") or "unlimited", im.inr(loss),
        im.inr(cfg["max_daily_loss_inr"], 0) if cfg.get("max_daily_loss_inr") else "no limit"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Risk Manager (india-risk): size and check an intraday trade.")
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--config", default=P["config"])
        p.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 09:46"')
        p.add_argument("--holidays", default=im.HOLIDAYS_FILE)
        g = p.add_argument_group("limits from chat (beat config.json for this run; 'limits' saves them)")
        for flag, _key, kind, words in LIMITS:
            g.add_argument(flag, metavar="AMOUNT" if kind == "money" else ("HH:MM" if kind == "time" else "N"),
                           help=words.replace("%", "%%"))       # argparse reads a bare % as a format
        g.add_argument("--block", action="append", metavar="SYMBOL", help="add a stock you will not trade (repeatable)")
        g.add_argument("--brokerage-flat", metavar="AMOUNT", help="brokerage a side in rupees (cap)")
        g.add_argument("--brokerage-pct", metavar="PCT", help="brokerage a side as a percent of value")
        g.add_argument("--allow-leverage", action="store_true", help="allow intraday leverage (use with --leverage)")
        g.add_argument("--no-leverage", action="store_true", help="turn leverage back off")

    p = sub.add_parser("size", help="size the plan into a ticket")
    common(p)
    p.add_argument("--plan", default=P["plan"])
    p.add_argument("--prices", default=P["prices"])
    p.add_argument("--portfolio", default=P["portfolio"])
    p.add_argument("--out", default=P["ticket"])
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("check", help="PASS / BLOCK the ticket against your limits")
    common(p)
    p.add_argument("--ticket", default=P["ticket"])
    p.add_argument("--prices", default=P["prices"])
    p.add_argument("--portfolio", default=P["portfolio"])
    p.add_argument("--journal", default=P["journal"])
    p.add_argument("--out", default=P["risk"])
    p.add_argument("--no-write", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("limits", help="save the limits you said in chat, or show the ones in force")
    common(p)
    p = sub.add_parser("journal", help="log trades you placed yourself")
    common(p)
    p.add_argument("action", choices=["add", "close", "show"])
    p.add_argument("symbol", nargs="?")
    p.add_argument("--ticket", default=P["ticket"])
    p.add_argument("--journal", default=P["journal"])
    p.add_argument("--risk-state", default=P["risk"])
    p.add_argument("--fill", type=float, help="the price you actually got")
    p.add_argument("--qty", type=int, help="the shares you actually bought, if not the ticket's")
    p.add_argument("--exit", type=float, help="the price you sold at (journal close)")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    try:
        im.use_holidays_file(a.holidays)
        return {"size": cmd_size, "check": cmd_check, "journal": cmd_journal, "limits": cmd_limits}[a.cmd](a)
    except (RiskError, im.MarketError) as e:
        print("risk.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
