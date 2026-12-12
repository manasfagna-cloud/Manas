"""inmarket: the Indian-market basics every skill in this pack shares. Standard library only.

    IST clock        India Standard Time is UTC+5:30 all year (no daylight saving), worked
                     out here so the computer's own time zone never matters.
    NSE / BSE clock  normal market 09:15 to 15:30 IST, Monday to Friday, minus the exchange
                     holidays below. Pre-open (09:00 to 09:15) is not a trading session for
                     these tools. BSE keeps the same equity holidays and hours as NSE.
    Symbols          RELIANCE -> RELIANCE.NS (NSE, the default), NSE:RELIANCE, RELIANCE.BO
                     or BSE:RELIANCE -> BSE, a 6-digit BSE scrip code (500325) -> 500325.BO.
                     M&M and BAJAJ-AUTO keep their & and -. Index quotes: ^NSEI, ^BSESN.
    Tick size        NSE cash market, from April 15 2025 (NSE circulars CMTR/66133 and later):
                     under Rs 250: 0.01, 250 to 1,000: 0.05, 1,000 to 5,000: 0.10,
                     5,000 to 10,000: 0.50, 10,000 to 20,000: 1.00, above 20,000: 5.00.
                     NSE sets each stock's tick monthly from a past close, so a stock near a
                     boundary can carry the other tick: pass the real one with --tick.
    Charges          intraday equity (MIS-style, bought and sold the same day): STT 0.025% on
                     the sell side, exchange transaction charge (NSE 0.00297% + IPFT 0.0001%,
                     BSE 0.00375%) on both sides, SEBI fee Rs 10 a crore on both sides, stamp
                     duty 0.003% on the buy side, GST 18% on brokerage + exchange + SEBI fee,
                     and brokerage (default: the lower of Rs 20 and 0.03% an executed order).
                     All of them can be overridden in trader-india/config.json "charges".
    Prices           Bars (1-, 5-, 15-minute and daily): TradingView's chart socket
                     (data.tradingview.com, not logged in), then Moneycontrol's chart feed
                     (priceapi.moneycontrol.com/techCharts) if TradingView fails. The latest
                     price: Google Finance's quote page, then TradingView, Moneycontrol and
                     Tickertape. All are free, unofficial and undocumented: they can lag, refuse
                     scripts or change without notice. Never an order feed. Exchange filings (news,
                     results) come from NSE's website JSON (www.nseindia.in, NSE's domain since
                     November 2026, with www.nseindia.com as a fallback) and BSE's
                     (api.bseindia.com): public, unofficial, undocumented, and they can refuse
                     scripts or change without notice.

This file is copied into every skill folder (tools/sync_common.py); edit common/inmarket.py.
"""

import datetime
import base64
import gzip
import html
import http.cookiejar
import json
import os
import random
import re
import socket
import ssl
import string
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

VERSION = "1.0.0"
UA = "Mozilla/5.0 (compatible; day-trader-skill-india/1.0)"
DATA_DIR = "trader-india"
IST = datetime.timedelta(hours=5, minutes=30)
EPOCH = datetime.datetime(1970, 1, 1)
OPEN = datetime.time(9, 15)
CLOSE = datetime.time(15, 30)
PRE_OPEN = datetime.time(9, 0)
BAR = 300                       # seconds in a 5-minute bar
SESSION_BARS = 75               # 09:15 to 15:30 in 5-minute bars
OPEN_MIN = 9 * 60 + 15
CLOSE_MIN = 15 * 60 + 30

# NSE trading holidays (equity segment), as published by NSE for 2026 (circular of Dec 2025,
# cross-checked against broker calendars on 2026-12-12). Weekend holidays are left out: the
# market is shut anyway. BSE follows the same list.
HOLIDAYS = {
    "2026-01-26": "Republic Day",
    "2026-03-03": "Holi",
    "2026-03-26": "Shri Ram Navami",
    "2026-03-31": "Shri Mahavir Jayanti",
    "2026-04-03": "Good Friday",
    "2026-04-14": "Dr. Baba Saheb Ambedkar Jayanti",
    "2026-05-01": "Maharashtra Day",
    "2026-05-28": "Bakri Id",
    "2026-06-26": "Muharram",
    "2026-09-14": "Ganesh Chaturthi",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-10-20": "Dussehra",
    "2026-11-10": "Diwali Balipratipada",
    "2026-11-24": "Prakash Gurpurb Sri Guru Nanak Dev",
    "2026-12-25": "Christmas",
}
# Special sessions these tools do not trade: Muhurat trading is about an hour on Diwali,
# usually on a holiday or weekend, at times NSE announces in a circular each year.
SPECIAL_SESSIONS = {
    "2026-11-08": "Muhurat trading (Diwali Laxmi Pujan), a short special session",
}
KNOWN_YEARS = {2026}            # years whose holiday list is loaded; add more with holidays.json
HOLIDAYS_FILE = os.path.join(DATA_DIR, "holidays.json")

TICKS = [  # (up to and including this price, tick) for the NSE cash market
    (Decimal("250"), Decimal("0.01")),   # strictly under 250 is 0.01; 250 itself is 0.05
    (Decimal("1000"), Decimal("0.05")),
    (Decimal("5000"), Decimal("0.10")),
    (Decimal("10000"), Decimal("0.50")),
    (Decimal("20000"), Decimal("1.00")),
]
TOP_TICK = Decimal("5.00")

CHARGES = {
    "brokerage_flat": 20.0,        # rupees an executed order, at most
    "brokerage_pct": 0.03,         # percent of the order value, if that is lower
    "stt_sell_pct": 0.025,         # intraday equity, sell side
    "txn_pct": {"NSE": 0.00307, "BSE": 0.00375},   # NSE 0.00297 + IPFT 0.0001
    "sebi_per_crore": 10.0,        # both sides
    "stamp_buy_pct": 0.003,        # intraday equity, buy side
    "gst_pct": 18.0,               # on brokerage + exchange charge + SEBI fee
}


class MarketError(Exception):
    pass


# ---------------------------------------------------------------- IST clock

def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0, tzinfo=None)


def to_ist(utc):
    return utc.replace(tzinfo=None) + IST


def ist_to_utc(local):
    return local.replace(tzinfo=None) - IST


def utc_of(ts):
    return EPOCH + datetime.timedelta(seconds=int(ts))


def ts_of(utc):
    return int((utc.replace(tzinfo=None) - EPOCH).total_seconds())


def ist_of_ts(ts):
    return to_ist(utc_of(ts))


def iso(utc):
    return utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_now(text):
    """--now -> naive UTC. "2026-12-14 09:45" (or ...T09:45, or 09:45 for today) is IST;
    an explicit offset or Z makes it absolute. Empty -> the real clock."""
    if not text:
        return utc_now()
    t = str(text).strip()
    if t.upper().endswith(" IST"):
        t = t[:-4].strip()
    if re.match(r"^\d{1,2}:\d{2}$", t):
        t = "%s %s" % (to_ist(utc_now()).date().isoformat(), t.zfill(5))
    t = t.replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(t)
    except ValueError:
        raise MarketError('--now wants an IST time like "2026-12-14 09:45" (or ...Z for UTC)')
    if dt.tzinfo is None:
        return ist_to_utc(dt)
    return (dt - dt.utcoffset()).replace(tzinfo=None)


def parse_utc(text):
    if not text:
        return None
    try:
        dt = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = (dt - dt.utcoffset()).replace(tzinfo=None)
    return dt


def parse_hhmm(text, what="time"):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(text or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise MarketError("%s wants an IST time like 15:10, not %r" % (what, text))
    return datetime.time(int(m.group(1)), int(m.group(2)))


def parse_clock(text, what="time"):
    """'9:35 AM', '09:35', '2:05 PM', '14:05' -> time. A bare 1 to 3 o'clock means p.m.
    (the session ends at 15:30)."""
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*(?:([AaPp])\.?\s*[Mm]\.?)?\s*$", str(text or ""))
    if not m:
        raise MarketError("%s wants an IST time like 9:35 AM or 14:05, not %r" % (what, text))
    h, mi, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower()
    if mi > 59 or h > 23 or (ap and not 1 <= h <= 12):
        raise MarketError("%s %r is not a clock time" % (what, text))
    if ap == "p" and h != 12:
        h += 12
    elif ap == "a" and h == 12:
        h = 0
    elif not ap and 1 <= h <= 3:
        h += 12
    return datetime.time(h, mi)


def hm(t):
    return "%02d:%02d" % (t.hour, t.minute)


def ampm(t):
    h = t.hour % 12 or 12
    return "%d:%02d %s" % (h, t.minute, "AM" if t.hour < 12 else "PM")


def clock12(minutes):
    h, m = divmod(int(minutes), 60)
    return "%d:%02d %s" % (h % 12 or 12, m, "AM" if h < 12 else "PM")


def clock24(minutes):
    return "%02d:%02d" % divmod(int(minutes), 60)


def day_label(d):
    return "%s %s" % (d.strftime("%a"), d.isoformat())


# ---------------------------------------------------------------- the NSE calendar

def use_holidays_file(path=None):
    """Merge a holidays file: {"years": [2027], "holidays": {"2027-01-26": "Republic Day"},
    "special_sessions": {...}}. Use it when NSE publishes a new year's list. Returns the years added."""
    path = path or HOLIDAYS_FILE
    if not path or not os.path.exists(path):
        return []
    doc = read_json(path, "holidays file")
    if not isinstance(doc, dict):
        raise MarketError("%s should be {\"years\": [...], \"holidays\": {...}}" % path)
    def day(d):
        try:
            return datetime.date.fromisoformat(str(d)).isoformat()
        except ValueError:
            raise MarketError("%s: %r is not a date like 2027-01-26" % (path, d))
    for d, name in (doc.get("holidays") or {}).items():
        HOLIDAYS[day(d)] = str(name)
    for d, name in (doc.get("special_sessions") or {}).items():
        SPECIAL_SESSIONS[day(d)] = str(name)
    years = [int(y) for y in doc.get("years") or []]
    KNOWN_YEARS.update(years)
    return years


def trading_day(d):
    """(is_trading_day, reason) for the normal market."""
    k = d.isoformat()
    if d.weekday() >= 5:
        why = "weekend"
        if k in SPECIAL_SESSIONS:
            why += "; %s only, which these tools do not trade" % SPECIAL_SESSIONS[k]
        return False, why
    if k in HOLIDAYS:
        return False, "NSE holiday: " + HOLIDAYS[k]
    if k in SPECIAL_SESSIONS:
        return False, "%s only, which these tools do not trade" % SPECIAL_SESSIONS[k]
    return True, ""


def session(d):
    """(open, close) IST times of the normal market, or None when it is shut all day."""
    return (OPEN, CLOSE) if trading_day(d)[0] else None


def calendar_known(d):
    return d.year in KNOWN_YEARS


def calendar_note(d):
    if calendar_known(d):
        return ""
    return ("The NSE holiday list for %d is not loaded (this pack ships %s). When NSE publishes it, put it "
            "in %s; until then a holiday can look like a trading day."
            % (d.year, ", ".join(map(str, sorted(KNOWN_YEARS))), HOLIDAYS_FILE))


def next_open(d, after_time=None):
    """The next normal-market open on or after day d (after d if after_time is past the open)."""
    if after_time is not None and session(d) and after_time < OPEN:
        return "%s 09:15" % d.isoformat()
    nd = d + datetime.timedelta(days=1)
    for _ in range(20):
        if session(nd):
            return "%s 09:15" % nd.isoformat()
        nd += datetime.timedelta(days=1)
    return None


def trading_days_back(today, n):
    out, d = [], today
    for _ in range(n * 3 + 20):
        if session(d):
            out.append(d)
            if len(out) == n:
                break
        d -= datetime.timedelta(days=1)
    return out


# ---------------------------------------------------------------- symbols

NSE_SYM = re.compile(r"^[A-Z0-9][A-Z0-9&\-]{0,19}$")
BSE_CODE = re.compile(r"^\d{6}$")


def normalize(sym, default="NSE"):
    """Any way a user writes an Indian ticker -> the pack's symbol (RELIANCE.NS, 500325.BO)."""
    s = str(sym or "").strip().upper().replace(" ", "")
    if not s:
        raise MarketError("no ticker given")
    if s.startswith("^"):
        if not re.match(r"^\^[A-Z0-9.\-]{2,15}$", s):
            raise MarketError("%r is not an index symbol like ^NSEI" % sym)
        return s
    exch = None
    m = re.match(r"^(NSE|BSE)[:_](.+)$", s)
    if m:
        exch, s = m.group(1), m.group(2)
    elif s.endswith(".NS"):
        exch, s = "NSE", s[:-3]
    elif s.endswith(".BO"):
        exch, s = "BSE", s[:-3]
    if exch is None:
        exch = "BSE" if BSE_CODE.match(s) else (default or "NSE").upper()
    if exch == "NSE" and BSE_CODE.match(s):
        raise MarketError("%s is a BSE scrip code; NSE uses names like RELIANCE" % s)
    if not NSE_SYM.match(s):
        raise MarketError("%r does not look like an NSE or BSE ticker (RELIANCE, M&M, BAJAJ-AUTO, 500325)" % sym)
    return s + (".NS" if exch == "NSE" else ".BO")


def exchange_of(ysym):
    return "BSE" if str(ysym).upper().endswith(".BO") else "NSE"


def display(ysym):
    """RELIANCE.NS -> NSE:RELIANCE."""
    s = str(ysym).upper()
    if s.startswith("^"):
        return s
    return "%s:%s" % (exchange_of(s), s.rsplit(".", 1)[0])


def yq(ysym):
    """URL-quote a symbol (M&M.NS -> M%26M.NS)."""
    return urllib.parse.quote(str(ysym).upper(), safe=".^-")


# ---------------------------------------------------------------- tick size and money

def D(x, what="a number"):
    try:
        if isinstance(x, Decimal):
            return x
        if isinstance(x, float):
            return Decimal(repr(x))
        return Decimal(str(x).strip().lstrip("₹").replace("Rs", "").replace(",", "").strip())
    except Exception:
        raise MarketError("%s is not a number: %r" % (what, x))


def tick_for(price, override=None):
    """The NSE cash-market tick for a price (see the module docstring)."""
    if override:
        t = D(override, "--tick")
        if t <= 0:
            raise MarketError("--tick must be above 0")
        return t
    p = D(price)
    if p < TICKS[0][0]:
        return TICKS[0][1]
    for top, tick in TICKS[1:]:
        if p <= top:
            return tick
    return TOP_TICK


def _to_tick(x, tick, mode):
    x, tick = D(x), D(tick)
    return ((x / tick).quantize(Decimal(1), rounding=mode) * tick).quantize(Decimal("0.01"))


def tick_down(x, tick):
    return _to_tick(x, tick, ROUND_FLOOR)


def tick_up(x, tick):
    return _to_tick(x, tick, ROUND_CEILING)


def tick_near(x, tick):
    return _to_tick(x, tick, ROUND_HALF_UP)


def on_tick(x, tick):
    x, tick = D(x), D(tick)
    return (x / tick) == (x / tick).to_integral_value()


def paise(x):
    return D(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def group_in(n):
    """1234567 -> '12,34,567' (Indian digit grouping)."""
    s = str(int(n))
    neg = s.startswith("-")
    s = s.lstrip("-")
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if neg else "") + s


def inr(x, decimals=2):
    """Rupees with Indian grouping: Rs 1,23,456.70 -> '₹1,23,456.70'."""
    v = D(x).quantize(Decimal(1) if decimals == 0 else Decimal("0.01"), rounding=ROUND_HALF_UP)
    neg = v < 0
    v = abs(v)
    whole = int(v)
    frac = ("%.2f" % (v - whole))[1:] if decimals else ""
    return ("-" if neg else "") + "₹" + group_in(whole) + frac


def px(x):
    """A price for sentences: 1,234.50 (no rupee sign)."""
    v = D(x).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return group_in(int(v)) + ("%.2f" % (v - int(v)))[1:]


# ---------------------------------------------------------------- charges

def charge_rates(cfg=None):
    rates = json.loads(json.dumps(CHARGES))
    over = (cfg or {}).get("charges") if isinstance(cfg, dict) else None
    for k, v in (over or {}).items():
        if k == "txn_pct" and isinstance(v, dict):
            rates["txn_pct"].update(v)
        elif k in rates:
            rates[k] = v
    return rates


def brokerage(value, rates):
    flat, pct = rates.get("brokerage_flat"), rates.get("brokerage_pct")
    cands = []
    if flat is not None:
        cands.append(float(flat))
    if pct is not None:
        cands.append(float(value) * float(pct) / 100.0)
    return min(cands) if cands else 0.0


def intraday_charges(buy_value, sell_value, exchange="NSE", cfg=None):
    """Estimated charges for one intraday round trip (one buy order, one sell order), in rupees.
    An estimate: the contract note rounds some items and your broker's plan may differ."""
    r = charge_rates(cfg)
    b, s = float(buy_value), float(sell_value)
    turnover = b + s
    brk = brokerage(b, r) + brokerage(s, r)
    stt = s * float(r["stt_sell_pct"]) / 100.0
    txn = turnover * float(r["txn_pct"].get(exchange, r["txn_pct"]["NSE"])) / 100.0
    sebi = turnover * float(r["sebi_per_crore"]) / 1e7
    stamp = b * float(r["stamp_buy_pct"]) / 100.0
    gst = (brk + txn + sebi) * float(r["gst_pct"]) / 100.0
    total = brk + stt + txn + sebi + stamp + gst
    return {"brokerage": round(brk, 2), "stt": round(stt, 2), "exchange": round(txn, 2),
            "sebi": round(sebi, 2), "stamp_duty": round(stamp, 2), "gst": round(gst, 2),
            "total": round(total, 2)}


# ---------------------------------------------------------------- files

def read_text(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return fh.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def read_json(path, what="file", required=True, default=None):
    if not path or not os.path.exists(path):
        if required:
            raise MarketError("no %s at %s" % (what, path))
        return default
    try:
        return json.loads(read_text(path))
    except ValueError as e:
        raise MarketError("%s is not valid JSON: %s" % (path, e))


def write_json(path, doc, indent=2):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=indent, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def read_config(path, defaults):
    cfg = dict(defaults)
    doc = read_json(path, "config", required=False, default={}) if path else {}
    if not isinstance(doc, dict):
        raise MarketError("%s should be a JSON object" % path)
    cfg.update({k: v for k, v in doc.items() if v is not None or k in defaults})
    return cfg


# ---------------------------------------------------------------- prices: Moneycontrol, Tickertape

BACKOFF = 5.0
PRICE_PAUSE = 0.4             # seconds between price requests to one site
_sleep = time.sleep           # tests swap these
_opener = None

MC_CHARTS = "https://priceapi.moneycontrol.com/techCharts"
MC_SITE = "https://www.moneycontrol.com/"
TT_API = "https://api.tickertape.in"
TT_QUOTES = "https://quotes-api.tickertape.in"
TT_SITE = "https://www.tickertape.in/"
# Moneycontrol's codes for the indices (its own pricefeed codes, "in;<code>").
MC_INDEX = {"^NSEI": "in;NSX", "^BSESN": "in;SEN", "^NSEBANK": "in;nbx", "^CNXIT": "in;cnit",
            "^CNXAUTO": "in;cnxa", "^CNXPHARMA": "in;cpr", "^CNXFMCG": "in;cfm", "^CNXMETAL": "in;CNXM",
            "^INDIAVIX": "in;IDXN"}
TT_INDEX = {"^NSEI": ".NSEI", "^BSESN": ".SENSEX", "^NSEBANK": ".NSEBANK"}
RESOLUTION = {"1m": "1", "5m": "5", "15m": "15", "1d": "D"}
STEP = {"1m": 60, "5m": 300, "15m": 900, "1d": 86400}
BARS_A_DAY = {"1m": 375, "5m": 75, "15m": 25, "1d": 1}
SESSIONS = {"1d": 1, "5d": 5, "1mo": 23, "60d": 60, "3mo": 66, "6mo": 130, "1y": 260, "2y": 520}
_mc_tickers = {}              # BSE symbol -> Moneycontrol chart ticker
_tt_sids = {}                 # symbol -> Tickertape sid


def http_get(url, timeout=20, accept="*/*"):
    if _opener is not None:
        return _opener(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _site_json(url, site, name):
    """JSON from Moneycontrol or Tickertape, sent as their own web pages send it. One retry after a
    pause on a 429 or 5xx. Both are unofficial and undocumented: an error says so plainly."""
    headers = {"User-Agent": BROWSER_UA, "Accept": "application/json, text/plain, */*",
               "Accept-Language": "en-IN,en;q=0.9", "Referer": site, "Origin": site.rstrip("/")}
    last = "no answer"
    for attempt in (0, 1):
        try:
            text = _web_get(url, headers)
            try:
                return json.loads(text)
            except ValueError:
                raise MarketError("%s sent a page, not data (it may be refusing scripts): try again later" % name)
        except urllib.error.HTTPError as e:
            last = "HTTP %d" % e.code
            e.close()
            if e.code == 429 or e.code >= 500:
                if attempt == 0:
                    _sleep(BACKOFF)
                    continue
            break
        except (urllib.error.URLError, OSError) as e:
            last = "could not connect: %s" % (getattr(e, "reason", e),)
            break
    raise MarketError("%s did not answer (%s) for %s" % (name, last, url.split("?")[0]))


def mc_ticker(ysym):
    """(kind, symbol) for Moneycontrol's chart feed: ("index", "in;NSX") or ("stock", "RELIANCE")."""
    s = str(ysym).upper()
    if s.startswith("^"):
        if s not in MC_INDEX:
            raise MarketError("no Moneycontrol code for %s: indices known are %s" % (s, ", ".join(sorted(MC_INDEX))))
        return "index", MC_INDEX[s]
    base = bare(s)
    if exchange_of(s) == "NSE":
        return "stock", base
    if s not in _mc_tickers:
        found = _site_json("%s/indianMarket/stock/search?%s" % (MC_CHARTS, _qs({"query": base, "limit": 10})),
                           MC_SITE, "Moneycontrol")
        rows = [r for r in (found if isinstance(found, list) else []) if isinstance(r, dict)]
        bse = [r for r in rows if str(r.get("exchange") or "").upper() == "BSE"]
        if not bse:
            raise MarketError("Moneycontrol has no BSE chart for %s: try the NSE listing" % display(s))
        _mc_tickers[s] = str(bse[0].get("ticker") or bse[0].get("symbol") or base).strip()
    return "stock", _mc_tickers[s]


def chart_doc(ysym, t, o, h, l, c, v, interval, source, prev_close=None, as_of=None):
    """Bars -> the chart document every tool in the pack reads (and offline files hold)."""
    last = t[-1] if t else None
    rmt = None
    if last is not None:
        rmt = last + STEP.get(interval, 0) if interval != "1d" else last
        if as_of is not None:
            rmt = min(rmt, int(as_of))
    meta = {"symbol": ysym, "currency": "INR", "dataGranularity": interval, "source": source,
            "regularMarketPrice": c[-1] if c else None, "regularMarketTime": rmt, "previousClose": prev_close}
    return {"chart": {"result": [{"meta": meta, "timestamp": list(t),
                                  "indicators": {"quote": [{"open": list(o), "high": list(h), "low": list(l),
                                                            "close": list(c), "volume": list(v)}]}}],
                      "error": None}}


def udf_to_chart(doc, ysym, interval, rng="5d", as_of=None):
    """Moneycontrol's chart answer {s, t, o, h, l, c, v} -> a chart document. Daily bars are
    stamped 09:15 IST of their IST date; a "1d" range keeps the latest session only and takes
    the previous close from the session before it."""
    if not isinstance(doc, dict) or "s" not in doc:
        raise MarketError("Moneycontrol's answer for %s is not chart data" % display(ysym))
    if doc.get("s") == "no_data":
        raise MarketError("Moneycontrol has no %s bars for %s" % (interval, display(ysym)))
    if doc.get("s") != "ok":
        raise MarketError("Moneycontrol: %s for %s" % (doc.get("errmsg") or "error", display(ysym)))
    t = doc.get("t") or []
    n = len(t)

    def col(k):
        x = doc.get(k)
        return list(x)[:n] + [None] * (n - len(x)) if isinstance(x, list) else [None] * n
    rows = sorted(zip(t, col("o"), col("h"), col("l"), col("c"), col("v")), key=lambda r: r[0])
    out, seen = [], set()
    for r in rows:
        if r[0] is None or r[4] is None:
            continue
        ts = int(r[0])
        if interval == "1d":
            d = ist_of_ts(ts).date()
            ts = ts_of(ist_to_utc(datetime.datetime.combine(d, OPEN)))
        if ts in seen:
            continue
        seen.add(ts)
        out.append((ts,) + tuple(r[1:]))
    prev = None
    if out and interval != "1d":
        last_day = ist_of_ts(out[-1][0]).date()
        before = [r for r in out if ist_of_ts(r[0]).date() < last_day]
        if before:
            prev = before[-1][4]
        if rng == "1d":
            out = [r for r in out if ist_of_ts(r[0]).date() == last_day]
    elif len(out) > 1:
        prev = out[-2][4]
    cols = list(zip(*out)) if out else [[]] * 6
    return chart_doc(ysym, *[list(x) for x in cols], interval=interval, source="moneycontrol",
                     prev_close=prev, as_of=as_of)


def mc_chart(ysym, rng, interval, now_utc=None):
    """Bars for one symbol from Moneycontrol's chart feed (the one behind its own charts), as a
    chart document. rng is how far back: 1d (today's session), 5d, 1mo, 60d, 3mo, 6mo, 1y."""
    if interval not in RESOLUTION:
        raise MarketError("bar size %s is not one of %s" % (interval, ", ".join(RESOLUTION)))
    if rng not in SESSIONS:
        raise MarketError("range %s is not one of %s" % (rng, ", ".join(SESSIONS)))
    kind, sym = mc_ticker(ysym)
    now = ts_of(now_utc or utc_now())
    sessions = SESSIONS[rng] + (1 if interval != "1d" else 2)
    path = "indianMarket/stock/history" if kind == "stock" else "history"
    url = "%s/%s?%s" % (MC_CHARTS, path, _qs({"symbol": sym, "resolution": RESOLUTION[interval],
                                               "countback": sessions * BARS_A_DAY[interval], "to": now,
                                               "currencyCode": "INR"}))
    return udf_to_chart(_site_json(url, MC_SITE, "Moneycontrol"), ysym, interval, rng, as_of=now)


# ---------------------------------------------------------------- TradingView, Google Finance

TV_HOST = "data.tradingview.com"
TV_PATH = "/socket.io/websocket?from=chart%2F&type=chart"
TV_ORIGIN = "https://www.tradingview.com"
TV_TIMEOUT = 20
TV_MAX_BARS = 5000
TV_RES = {"1m": "1", "5m": "5", "15m": "15", "1d": "1D"}
TV_INDEX = {"^NSEI": "NSE:NIFTY", "^BSESN": "BSE:SENSEX", "^NSEBANK": "NSE:BANKNIFTY", "^CNXIT": "NSE:CNXIT",
            "^CNXAUTO": "NSE:CNXAUTO", "^CNXPHARMA": "NSE:CNXPHARMA", "^CNXFMCG": "NSE:CNXFMCG",
            "^CNXMETAL": "NSE:CNXMETAL", "^INDIAVIX": "NSE:INDIAVIX"}
GF_QUOTE = "https://www.google.com/finance/quote/"
GF_INDEX = {"^NSEI": "NIFTY_50:INDEXNSE", "^BSESN": "SENSEX:INDEXBOM", "^NSEBANK": "NIFTY_BANK:INDEXNSE",
            "^CNXIT": "NIFTY_IT:INDEXNSE", "^INDIAVIX": "INDIA_VIX:INDEXNSE"}
_tv_connect = None            # tests swap in a fake connection factory


def tv_symbol(ysym):
    """RELIANCE.NS -> NSE:RELIANCE, M&M.NS -> NSE:M_M, BAJAJ-AUTO.NS -> NSE:BAJAJ_AUTO, ^NSEI -> NSE:NIFTY.
    A 6-digit BSE code has no TradingView name: None."""
    s = str(ysym).upper()
    if s.startswith("^"):
        return TV_INDEX.get(s)
    base = bare(s)
    if BSE_CODE.match(base):
        return None
    return "%s:%s" % (exchange_of(s), base.replace("&", "_").replace("-", "_"))


def _proxy_for(host):
    for k in ("HTTPS_PROXY", "https_proxy"):
        url = os.environ.get(k)
        if url:
            break
    else:
        return None
    for k in ("NO_PROXY", "no_proxy"):
        for item in (os.environ.get(k) or "").split(","):
            item = item.strip().lstrip(".").lower()
            if item and (item == "*" or host == item or host.endswith("." + item)):
                return None
    u = urllib.parse.urlparse(url if "://" in url else "http://" + url)
    return u.hostname, u.port or 8080, u


class WebSocket:
    """A small text-only WebSocket client (RFC 6455) over TLS, through an HTTPS proxy if one is
    set. Enough for TradingView's chart socket; the standard library has no client of its own."""

    def __init__(self, host, path, origin, timeout=TV_TIMEOUT, sock=None):
        self.sock = sock or self._open(host, timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nOrigin: %s\r\nUser-Agent: %s\r\n\r\n"
               % (path, host, key, origin, BROWSER_UA))
        self.sock.sendall(req.encode())
        head = self._read_head()
        if not head.startswith(("HTTP/1.1 101", "HTTP/1.0 101")):
            raise MarketError("TradingView refused the connection (%s)" % head.split("\r\n", 1)[0][:60])

    @staticmethod
    def _open(host, timeout):
        prox = _proxy_for(host)
        if prox:
            raw = socket.create_connection(prox[:2], timeout=timeout)
            auth = ""
            if prox[2].username:
                tok = base64.b64encode(("%s:%s" % (urllib.parse.unquote(prox[2].username),
                                                   urllib.parse.unquote(prox[2].password or ""))).encode()).decode()
                auth = "Proxy-Authorization: Basic %s\r\n" % tok
            raw.sendall(("CONNECT %s:443 HTTP/1.1\r\nHost: %s:443\r\n%s\r\n" % (host, host, auth)).encode())
            got = b""
            while b"\r\n\r\n" not in got:
                chunk = raw.recv(4096)
                if not chunk:
                    break
                got += chunk
            if not got.split(b"\r\n", 1)[0].split(b" ")[1:2] == [b"200"]:
                raw.close()
                raise MarketError("the network proxy refused %s (%s)" % (host, got.split(b"\r\n", 1)[0][:60].decode("latin-1")))
        else:
            raw = socket.create_connection((host, 443), timeout=timeout)
        ctx = ssl.create_default_context()
        return ctx.wrap_socket(raw, server_hostname=host)

    def _read_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise MarketError("TradingView closed the connection")
            buf += chunk
        return buf

    def _read_head(self):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(1)
            if not chunk:
                break
            buf += chunk
        return buf.decode("latin-1")

    @staticmethod
    def frame(payload, opcode=1, mask=True):
        data = payload.encode("utf-8") if isinstance(payload, str) else payload
        n = len(data)
        head = bytes([0x80 | opcode])
        mbit = 0x80 if mask else 0
        if n < 126:
            head += bytes([mbit | n])
        elif n < 65536:
            head += bytes([mbit | 126]) + n.to_bytes(2, "big")
        else:
            head += bytes([mbit | 127]) + n.to_bytes(8, "big")
        if not mask:
            return head + data
        key = os.urandom(4)
        return head + key + bytes(b ^ key[i % 4] for i, b in enumerate(data))

    def send(self, text):
        self.sock.sendall(self.frame(text))

    def recv(self):
        """The next text message (pings answered, fragments joined)."""
        parts = []
        while True:
            b1, b2 = self._read_exact(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = int.from_bytes(self._read_exact(2), "big")
            elif n == 127:
                n = int.from_bytes(self._read_exact(8), "big")
            key = self._read_exact(4) if b2 & 0x80 else None
            data = self._read_exact(n) if n else b""
            if key:
                data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
            if op == 9:
                self.sock.sendall(self.frame(data, opcode=10))
                continue
            if op == 8:
                raise MarketError("TradingView closed the connection")
            if op in (0, 1, 2):
                parts.append(data)
                if b1 & 0x80:
                    return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self.sock.sendall(self.frame(b"", opcode=8))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def tv_packets(text):
    """Split TradingView's "~m~<len>~m~<payload>" stream into payloads."""
    out, i = [], 0
    while text.startswith("~m~", i):
        j = text.index("~m~", i + 3)
        n = int(text[i + 3:j])
        out.append(text[j + 3:j + 3 + n])
        i = j + 3 + n
    return out


def tv_wrap(payload):
    return "~m~%d~m~%s" % (len(payload), payload)


class TradingView:
    """One connection to TradingView's chart socket (the one its own charts use, not logged in),
    serving bars for many symbols in turn. Unofficial: TradingView can limit or change it."""

    def __init__(self):
        self.conn = (_tv_connect or (lambda: WebSocket(TV_HOST, TV_PATH, TV_ORIGIN)))()
        self.cs = "cs_" + "".join(random.choice(string.ascii_lowercase) for _ in range(12))
        self.n = 0
        self.call("set_auth_token", ["unauthorized_user_token"])
        self.call("chart_create_session", [self.cs, ""])

    def call(self, m, p):
        self.conn.send(tv_wrap(json.dumps({"m": m, "p": p}, separators=(",", ":"))))

    def bars(self, tsym, resolution, count):
        """[(t, o, h, l, c, v)] for one TradingView symbol, oldest first."""
        self.n += 1
        sym_id, ser_id = "sym_%d" % self.n, "s%d" % self.n
        self.call("resolve_symbol", [self.cs, sym_id, "=" + json.dumps({"symbol": tsym, "adjustment": "splits",
                                                                         "session": "regular"})])
        self.call("create_series", [self.cs, ser_id, ser_id, sym_id, resolution, int(count)])
        rows = {}
        deadline = time.time() + TV_TIMEOUT
        while True:
            if time.time() > deadline:
                raise MarketError("TradingView sent no bars for %s in %d seconds" % (tsym, TV_TIMEOUT))
            for pkt in tv_packets(self.conn.recv()):
                if pkt.startswith("~h~"):
                    self.conn.send(tv_wrap(pkt))
                    continue
                try:
                    msg = json.loads(pkt)
                except ValueError:
                    continue
                m, p = msg.get("m"), msg.get("p") or []
                if m in ("symbol_error", "series_error") and len(p) > 1 and p[1] in (sym_id, ser_id):
                    raise MarketError("TradingView has no %s: %s" % (tsym, p[2] if len(p) > 2 else m))
                if m in ("critical_error", "protocol_error"):
                    raise MarketError("TradingView: %s" % (p[-1] if p else m))
                if m in ("timescale_update", "du") and len(p) > 1 and isinstance(p[1], dict):
                    for item in ((p[1].get(ser_id) or {}).get("s") or []):
                        v = item.get("v") or []
                        if len(v) >= 5:
                            rows[int(v[0])] = (int(v[0]), v[1], v[2], v[3], v[4], v[5] if len(v) > 5 else 0)
                if m == "series_completed" and len(p) > 1 and p[1] == ser_id:
                    self.call("remove_series", [self.cs, ser_id])
                    return [rows[k] for k in sorted(rows)]

    def close(self):
        self.conn.close()


def _rows_to_udf(rows):
    return {"s": "ok" if rows else "no_data", "t": [r[0] for r in rows], "o": [r[1] for r in rows],
            "h": [r[2] for r in rows], "l": [r[3] for r in rows], "c": [r[4] for r in rows],
            "v": [r[5] for r in rows]}


def tv_chart(ysym, rng, interval, now_utc=None, client=None):
    """Bars for one symbol from TradingView, as a chart document (source "tradingview")."""
    if interval not in TV_RES:
        raise MarketError("bar size %s is not one of %s" % (interval, ", ".join(TV_RES)))
    if rng not in SESSIONS:
        raise MarketError("range %s is not one of %s" % (rng, ", ".join(SESSIONS)))
    tsym = tv_symbol(ysym)
    if not tsym:
        raise MarketError("TradingView has no name for %s" % display(ysym))
    now = ts_of(now_utc or utc_now())
    count = min(TV_MAX_BARS, (SESSIONS[rng] + (1 if interval != "1d" else 2)) * BARS_A_DAY[interval])
    own = client is None
    tv = client or TradingView()
    try:
        rows = [r for r in tv.bars(tsym, TV_RES[interval], count) if r[0] < now]
    finally:
        if own:
            tv.close()
    doc = udf_to_chart(_rows_to_udf(rows), ysym, interval, rng, as_of=now)
    doc["chart"]["result"][0]["meta"]["source"] = "tradingview"
    return doc


def price_chart(ysym, rng, interval, now_utc=None, client=None):
    """Bars for one symbol: TradingView first, Moneycontrol's chart feed if TradingView fails.
    rng is how far back: 1d (today's session), 5d, 1mo, 60d, 3mo, 6mo, 1y."""
    if rng not in SESSIONS:
        raise MarketError("range %s is not one of %s" % (rng, ", ".join(SESSIONS)))
    errors = []
    if tv_symbol(ysym):
        try:
            return tv_chart(ysym, rng, interval, now_utc, client)
        except (MarketError, OSError, ValueError) as e:
            errors.append(str(e) if isinstance(e, MarketError) else "TradingView: %s" % e)
    try:
        return mc_chart(ysym, rng, interval, now_utc)
    except MarketError as e:
        errors.append(str(e))
    raise MarketError("; ".join(errors))


def price_charts(symbols, rng, interval, pause=PRICE_PAUSE, progress=None):
    """{SYM: series} and {SYM: error} for many symbols over one TradingView connection (a new one
    if it drops, at most three times), each falling back to Moneycontrol on its own."""
    data, failed = {}, {}
    tv, drops = None, 0
    for i, s in enumerate(symbols):
        try:
            if tv_symbol(s) and drops < 3:
                try:
                    if tv is None:
                        tv = TradingView()
                    data[s] = parse_chart(tv_chart(s, rng, interval, client=tv), s)
                    continue
                except (MarketError, OSError, ValueError) as e:
                    if not str(e).startswith("TradingView has no "):     # the socket itself failed
                        if tv is not None:
                            try:
                                tv.close()
                            except Exception:
                                pass
                        tv = None
                        drops += 1
            if i and pause:
                _sleep(pause)
            data[s] = parse_chart(mc_chart(s, rng, interval), s)
        except MarketError as e:
            failed[s] = str(e)
        finally:
            if progress and len(symbols) > 50 and (i + 1) % 50 == 0:
                progress("  %d of %d symbols" % (i + 1, len(symbols)))
    if tv is not None:
        tv.close()
    return data, failed


SOURCE_NAMES = {"tradingview": "TradingView", "moneycontrol": "Moneycontrol", "google": "Google Finance",
                "tickertape": "Tickertape"}


def source_label(sources):
    """{"tradingview", "moneycontrol"} -> "TradingView and Moneycontrol"; nothing -> "offline files"."""
    names = [SOURCE_NAMES.get(s, s) for s in sorted({s for s in sources if s}, key=lambda x: (x != "tradingview", x))]
    if not names:
        return "offline files"
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def gf_symbol(ysym):
    """RELIANCE.NS -> RELIANCE:NSE, 500325.BO -> 500325:BOM, ^NSEI -> NIFTY_50:INDEXNSE."""
    s = str(ysym).upper()
    if s.startswith("^"):
        return GF_INDEX.get(s)
    return "%s:%s" % (bare(s), "NSE" if exchange_of(s) == "NSE" else "BOM")


def _gf_number(text):
    t = html.unescape(str(text or "")).replace(",", "").replace("₹", "").replace("\u20b9", "").strip()
    m = re.search(r"-?\d+(?:\.\d+)?", t)
    return float(m.group(0)) if m else None


def parse_google_quote(page, ysym=""):
    """A Google Finance quote page -> {price, prev_close, time, currency, source}."""
    m = re.search(r'class="YMlKec fxKbKc"[^>]*>([^<]+)<', page)
    price = _gf_number(m.group(1)) if m else None
    if price is None:
        m = re.search(r'data-last-price="([\d.]+)"', page)
        price = float(m.group(1)) if m else None
    if price is None:
        raise MarketError("Google Finance has no price for %s" % display(ysym))
    prev = None
    m = re.search(r'Previous close</div>(.{0,600}?)class="P6K39c"[^>]*>([^<]+)<', page, re.S)
    if m:
        prev = _gf_number(m.group(2))
    cur = re.search(r'data-currency-code="([A-Z]{3})"', page)
    if cur and cur.group(1) != "INR":
        raise MarketError("Google Finance's page for %s is in %s, not rupees" % (display(ysym), cur.group(1)))
    ts = re.search(r'data-last-normal-market-timestamp="(\d{9,11})"', page)
    return {"price": round(price, 2), "prev_close": round(prev, 2) if prev is not None else None,
            "time": iso(utc_of(int(ts.group(1)))) if ts else None, "currency": "INR", "source": "google"}


def google_quote(ysym):
    sym = gf_symbol(ysym)
    if not sym:
        raise MarketError("no Google Finance name for %s" % display(ysym))
    headers = {"User-Agent": BROWSER_UA, "Accept": "text/html,application/xhtml+xml",
               "Accept-Language": "en-IN,en;q=0.9", "Cookie": "CONSENT=YES+"}
    url = GF_QUOTE + urllib.parse.quote(sym, safe=":_-") + "?hl=en"
    try:
        page = _web_get(url, headers)
    except urllib.error.HTTPError as e:
        e.close()
        raise MarketError("Google Finance answered HTTP %d for %s" % (e.code, display(ysym)))
    except (urllib.error.URLError, OSError) as e:
        raise MarketError("Google Finance did not answer: %s" % (getattr(e, "reason", e),))
    return parse_google_quote(page, ysym)



def latest_quote(ysym, now_utc=None):
    """The latest price: Google Finance, then TradingView or Moneycontrol 1-minute bars, then
    Tickertape. -> ({price, prev_close, time, currency, source}, chart document or None)."""
    errors = []
    try:
        return google_quote(ysym), None
    except MarketError as e:
        errors.append(str(e))
    try:
        return None, price_chart(ysym, "1d", "1m", now_utc)
    except MarketError as e:
        errors.append(str(e))
    try:
        return dict(tickertape_quote(ysym), currency="INR"), None
    except MarketError as e:
        errors.append(str(e))
    raise MarketError("; ".join(errors))


def tt_sid(ysym):
    """Tickertape's id for a stock (RELIANCE -> RELI), from its search."""
    s = str(ysym).upper()
    if s.startswith("^"):
        if s not in TT_INDEX:
            raise MarketError("no Tickertape id for %s" % s)
        return TT_INDEX[s]
    if s not in _tt_sids:
        base = bare(s)
        doc = _site_json("%s/search?%s" % (TT_API, _qs({"text": base, "types": "stock"})), TT_SITE, "Tickertape")
        stocks = ((doc or {}).get("data") or {}).get("stocks") or [] if isinstance(doc, dict) else []
        stocks = [x for x in stocks if isinstance(x, dict) and x.get("sid")]
        exact = [x for x in stocks if str(x.get("ticker") or "").upper() == base]
        if not (exact or (stocks and not BSE_CODE.match(base))):
            raise MarketError("Tickertape found no stock %s" % display(s))
        _tt_sids[s] = (exact or stocks)[0]["sid"]
    return _tt_sids[s]


def tickertape_quote(ysym):
    """The latest price from Tickertape: {price, prev_close, time, source}. A backup for quotes:
    Tickertape's charts have no open/high/low, so bars always come from Moneycontrol."""
    sid = tt_sid(ysym)
    doc = _site_json("%s/quotes?%s" % (TT_QUOTES, _qs({"sids": sid})), TT_SITE, "Tickertape")
    rows = doc.get("data") if isinstance(doc, dict) else None
    rows = rows if isinstance(rows, list) else ([rows] if isinstance(rows, dict) else [])
    q = next((r for r in rows if isinstance(r, dict) and str(r.get("sid") or sid) == sid), None)
    price = f_or_none((q or {}).get("price") if q else None)
    if price is None:
        price = f_or_none((q or {}).get("lp"))
    if price is None:
        raise MarketError("Tickertape has no price for %s" % display(ysym))
    chg = f_or_none(q.get("change"))
    prev = round(price - chg, 2) if chg is not None else f_or_none(q.get("close"))
    when = q.get("date") or q.get("time")
    return {"price": round(price, 2), "prev_close": prev, "time": when if isinstance(when, str) else None,
            "source": "tickertape"}


def f_or_none(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v else None


def chart_range(day, today, interval):
    """The smallest range that still holds `day`'s session."""
    back = (today - day).days
    if back <= 0:
        return "1d"
    if back <= 6:
        return "5d"
    if interval == "1m":
        raise MarketError("1-minute bars go back about a week: use 5-minute bars for %s" % day)
    if back <= 28:
        return "1mo"
    if back <= 58:
        return "60d"
    raise MarketError("5-minute bars go back about 60 days: %s is too far back" % day)


def series(res):
    """One Yahoo chart result -> {t, o, h, l, c, v, meta} as plain lists."""
    q = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    t = res.get("timestamp") or []
    n = len(t)

    def col(k):
        v = q.get(k)
        return list(v) + [None] * (n - len(v)) if isinstance(v, list) else [None] * n
    return {"t": list(t), "o": col("open"), "h": col("high"), "l": col("low"), "c": col("close"),
            "v": col("volume"), "meta": res.get("meta") or {}}


def parse_chart(text_or_doc, ysym=""):
    """A chart document (also a saved Yahoo v8 chart, or Moneycontrol's raw {s, t, o, ...} answer,
    taken as 5-minute bars unless its gaps say daily) -> series."""
    try:
        doc = json.loads(text_or_doc) if isinstance(text_or_doc, str) else text_or_doc
        if isinstance(doc, dict) and "s" in doc and "t" in doc and "chart" not in doc:
            t = sorted(x for x in doc.get("t") or [] if x is not None)
            gaps = [b - a for a, b in zip(t, t[1:])]
            gap = min(gaps) if gaps else 300
            iv = "1d" if gap >= 6 * 3600 else ("1m" if gap == 60 else ("15m" if gap == 900 else "5m"))
            doc = udf_to_chart(doc, ysym, iv, "60d")
        chart = doc["chart"]
    except (ValueError, KeyError, TypeError):
        raise MarketError("the price data for %s is not a chart this tool knows" % ysym)
    res = chart.get("result")
    if not res:
        err = chart.get("error") or {}
        raise MarketError("no price data for %s: %s" % (ysym, err.get("description") or "unknown ticker"))
    return series(res[0])


def parse_spark(text_or_doc):
    """Spark JSON -> {YAHOO_SYMBOL: series}. Unknown symbols are simply missing."""
    doc = json.loads(text_or_doc) if isinstance(text_or_doc, str) else text_or_doc
    sp = doc.get("spark") if isinstance(doc, dict) else None
    if not isinstance(sp, dict):
        raise MarketError("this spark file is not the shape this tool knows")
    out = {}
    for item in sp.get("result") or []:
        resp = item.get("response") or []
        if not resp:
            continue
        sym = (item.get("symbol") or (resp[0].get("meta") or {}).get("symbol") or "").upper()
        if sym:
            out[sym] = series(resp[0])
    if sp.get("error") and not out:
        err = sp["error"]
        raise MarketError("spark file: %s" % (err.get("description") or err.get("code") or err))
    return out


def bars_of(ser):
    """series -> [{t, o, h, l, c, v}] with null closes dropped (a missing o/h/l takes the close)."""
    out = []
    for i, t in enumerate(ser["t"]):
        c = ser["c"][i]
        if t is None or c is None:
            continue
        o, h, lo = ser["o"][i], ser["h"][i], ser["l"][i]
        out.append({"t": int(t), "o": float(c if o is None else o), "h": float(c if h is None else h),
                    "l": float(c if lo is None else lo), "c": float(c), "v": int(ser["v"][i] or 0)})
    return out


def session_slots(bars, day, step=BAR, cutoff=None):
    """{slot: bar} for one IST normal-market session: on the bar grid, between 09:15 and 15:30,
    and (with cutoff, a naive IST datetime) complete by then. An off-grid live tick is dropped."""
    open_dt = datetime.datetime.combine(day, OPEN)
    close_dt = datetime.datetime.combine(day, CLOSE)
    out = {}
    for b in bars:
        if b["t"] % step:
            continue
        et = ist_of_ts(b["t"])
        if et.date() != day or not (open_dt <= et < close_dt):
            continue
        end = et + datetime.timedelta(seconds=step)
        if cutoff is not None and end > cutoff:
            continue
        slot = int((et - open_dt).total_seconds()) // step
        out[slot] = dict(b, ist=et, end=end, slot=slot)
    return out


def chart_symbol_ok(meta, ysym):
    got = str((meta or {}).get("symbol") or "").upper()
    return not got or got == str(ysym).upper()


def offline_chart_file(path, ysym, suffixes=("",)):
    """A file, or a folder holding <SYMBOL><suffix>.json(.gz) (RELIANCE.NS.json, RELIANCE.json)."""
    if os.path.isdir(path):
        base = ysym.upper()
        for stem in (base, base.rsplit(".", 1)[0]):
            for suf in suffixes:
                for ext in (".json", ".json.gz"):
                    p = os.path.join(path, stem + suf + ext)
                    if os.path.exists(p):
                        return p
        raise MarketError("no offline chart for %s in %s (want %s.json)" % (ysym, path, base))
    if not os.path.exists(path):
        raise MarketError("no offline file %s" % path)
    return path


# ---------------------------------------------------------------- NSE / BSE websites

NSE_HOSTS = ("https://www.nseindia.in", "https://www.nseindia.com")
NSE_ARCHIVES = "https://nsearchives.nseindia.com"
BSE_API = "https://api.bseindia.com/BseIndiaAPI/api"
BSE_SITE = "https://www.bseindia.com/"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36"
EXCHANGE_PAUSE = 1.0          # seconds between calls to one exchange website
_jar = http.cookiejar.CookieJar()
_web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_jar))
_warm = set()


def _web_get(url, headers, timeout=25):
    if _opener is not None:
        return _opener(url)
    req = urllib.request.Request(url, headers=headers)
    with _web.open(req, timeout=timeout) as r:
        data = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return data.decode("utf-8", "replace")


def _qs(params):
    return urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})


def nse_get(path, params=None):
    """JSON from NSE's website API (/api/<path>). NSE answers only after its home page has set
    cookies, so the first call to a host loads that page. Tries www.nseindia.in, then .com."""
    last = "no answer"
    for host in NSE_HOSTS:
        headers = {"User-Agent": BROWSER_UA, "Accept": "application/json, text/plain, */*",
                   "Accept-Language": "en-IN,en;q=0.9", "Referer": host + "/"}
        try:
            if host not in _warm and _opener is None:
                _web_get(host + "/", dict(headers, Accept="text/html"))
                _warm.add(host)
                _sleep(EXCHANGE_PAUSE)
            text = _web_get("%s/api/%s?%s" % (host, path, _qs(params)), headers)
            return json.loads(text)
        except urllib.error.HTTPError as e:
            last = "HTTP %d" % e.code
            _warm.discard(host)
        except (urllib.error.URLError, OSError) as e:
            last = "could not connect: %s" % (getattr(e, "reason", e),)
        except ValueError:
            last = "an answer that is not JSON (NSE may be refusing scripts)"
    raise MarketError("NSE did not answer /api/%s (%s). NSE often refuses scripts: try again in a few "
                      "minutes, or read the page in a browser" % (path, last))


def nse_archive_get(url):
    """A file from nsearchives.nseindia.com (XBRL, attachments)."""
    if not url.startswith(NSE_ARCHIVES + "/"):
        raise MarketError("not an NSE archive link: %s" % url)
    try:
        return _web_get(url, {"User-Agent": BROWSER_UA, "Accept": "*/*", "Referer": NSE_HOSTS[0] + "/"})
    except (urllib.error.URLError, OSError) as e:
        raise MarketError("could not read %s (%s)" % (url, getattr(e, "reason", e)))


def bse_get(path, params=None):
    """JSON from BSE's website API (api.bseindia.com/BseIndiaAPI/api/<path>)."""
    headers = {"User-Agent": BROWSER_UA, "Accept": "application/json, text/plain, */*",
               "Origin": BSE_SITE.rstrip("/"), "Referer": BSE_SITE}
    try:
        return json.loads(_web_get("%s/%s?%s" % (BSE_API, path, _qs(params)), headers))
    except urllib.error.HTTPError as e:
        raise MarketError("BSE answered HTTP %d for %s" % (e.code, path))
    except (urllib.error.URLError, OSError) as e:
        raise MarketError("BSE did not answer (%s)" % (getattr(e, "reason", e),))
    except ValueError:
        raise MarketError("BSE sent something that is not JSON for %s" % path)


def parse_nse_time(text):
    """NSE / BSE time strings (IST) -> naive UTC. '18-Oct-2023 22:11:42', '18-Oct-2023',
    '2023-10-18 22:11:42', '2023-10-18T22:11:42.027', '18102023221142'. None if unreadable."""
    t = str(text or "").strip()
    if not t or t == "-":
        return None
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d", "%d%m%Y%H%M%S", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return ist_to_utc(datetime.datetime.strptime(t.split(".")[0].title() if "%b" in fmt else
                                                         t.split(".")[0], fmt))
        except ValueError:
            continue
    return None


def ist_date(text):
    utc = parse_nse_time(text)
    return to_ist(utc).date() if utc else None


def bare(ysym):
    """RELIANCE.NS -> RELIANCE, 500325.BO -> 500325."""
    return ysym.rsplit(".", 1)[0] if ysym.endswith((".NS", ".BO")) else ysym


def company_names(path=None):
    """{YSYM: name} from trader-india/universe.txt (india-scanner universe), if it is there."""
    path = path or os.path.join(DATA_DIR, "universe.txt")
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                sym, _, name = line.strip().partition("|")
                if sym and name:
                    out[sym.upper()] = name.strip()
    return out
