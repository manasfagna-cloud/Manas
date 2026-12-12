#!/usr/bin/env python3
"""News Monitor for india-news: headlines, exchange filings, results dates and ex-dates for the
NSE / BSE stocks you watch, only what is new since the last check, newest first, in IST.
Standard library only, no keys. It reads and reports; it never trades.

    python3 news.py                                   # watchlist + plan + today's open journal trades
    python3 news.py --tickers RELIANCE TCS INFY --hours 12
    python3 news.py --tickers RELIANCE --all --hours 72
    python3 news.py --no-headlines                    # exchange filings only
    python3 news.py --no-google --no-moves --json

Your stocks, when --tickers is not given: every hit in trader-india/watchlist.json
(india-scanner), the symbol in trader-india/plan.json (india-exit) and today's open trades in
trader-india/journal.json (india-risk).

Sources, one request each per stock, a pause between calls to the same site:
  - Exchange filings (the Indian 8-K: SEBI LODR Regulation 30 disclosures): NSE's corporate
    announcements, www.nseindia.in/api/corporate-announcements?index=equities&symbol=<SYM>.
    For a BSE scrip code (500325, BSE:500325) BSE's announcements instead,
    api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w.
  - Results dates: NSE's forthcoming board meetings (/api/corporate-board-meetings). A board
    meeting "to consider financial results" is when the quarter's numbers come out.
  - Ex-dates: NSE's corporate actions (/api/corporates-corporateActions): dividends, splits,
    bonuses, rights. On the ex-date the price opens lower by about the entitlement.
  - Headlines: Yahoo Finance's headline RSS for <SYM>.NS (region IN), and Google News' RSS
    search (news.google.com/rss/search, India edition) for the company's name.
  - The move: TradingView's chart feed (Moneycontrol's if it fails), the last price against the
    previous close.

NSE's website refuses scripts at times; when it does the check says so and carries on with the
rest. Times print in IST. State: trader-india/state/news.json remembers what was shown (30
days). Offline (the tests): --offline DIR reads nse-ann-<SYM>.json, nse-board-<SYM>.json,
nse-actions-<SYM>.json, bse-<CODE>.json, yahoo-<SYM>.xml, google-<SYM>.xml and <SYM>.NS.json.

Headlines are leads, not facts: open the filing or the story before acting. Not advice.
Exit code 0 when something new was found, 1 when nothing was.
"""

import argparse
import datetime
import email.utils
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

YAHOO_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%s&region=IN&lang=en-IN"
GOOGLE_RSS = "https://news.google.com/rss/search?q=%s&hl=en-IN&gl=IN&ceid=IN:en"
BSE_ATTACH = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
DD = im.DATA_DIR
P = {k: os.path.join(DD, v) for k, v in {
    "watchlist": "watchlist.json", "plan": "plan.json", "journal": "journal.json",
    "state": os.path.join("state", "news.json"), "universe": "universe.txt"}.items()}
KEEP_DAYS = 30
MOVE_PCT = 3.0
AHEAD_DAYS = 21                # results dates and ex-dates this far ahead are shown
PAUSE = 0.5

# A filing marked "!" is one a day trader must read before the trade: results, a results date,
# people leaving, ratings, deals, capital raising, pledges, defaults, regulators, and the
# exchange asking the company to explain a price or volume move.
IMPORTANT = re.compile(
    r"financial result|outcome of board meeting|board meeting intimation|resignation|cessation|"
    r"credit rating|acquisition|amalgamation|merger|scheme of arrangement|demerger|buy ?back|"
    r"insolvency|\bnclt\b|\bcirp\b|default|fraud|preferential|qualified institution|\bqip\b|"
    r"rights issue|pledge|encumbrance|clarification|spurt in|change in (?:director|management|auditor|kmp)|"
    r"auditor|penalt|show cause|sebi order|delist|suspension|\bsearch(?:es)?\b|\braids?\b|"
    r"open offer|takeover|offer for sale|\bofs\b", re.I)
KEYWORDS = [
    ("results", r"financial result|\bresults?\b|\bQ[1-4]\b|\bearnings\b|\bprofit\b|\brevenue\b|\bEBITDA\b|\bguidance\b"),
    ("analyst", r"\bupgrade[sd]?\b|\bdowngrade[sd]?\b|target price|price target|\boutperform\b|\bunderperform\b|"
                r"\bbuy rating\b|\bsell rating\b|brokerage|analysts? meet|con\.? call|earnings call"),
    ("legal", r"\blawsuit\b|\bcourt\b|\bNCLT\b|\bNCLAT\b|\btribunal\b|\blitigation\b|\barbitration\b|\bprobe\b|"
              r"\binvestigation\b|\bshow cause\b|\bpenalt"),
    ("deal", r"\bacqui(?:re|res|red|sition)\b|\bmerger\b|\bamalgamation\b|\bdemerger\b|\bstake\b|\bjoint venture\b|"
             r"\bopen offer\b|\btakeover\b|\border win\b|\bbags?\b.*\border\b|\bcontract\b"),
    ("capital", r"\bdividend\b|\bbuy ?back\b|\bbonus\b|\bsplit\b|\bsub-division\b|\brights issue\b|\bQIP\b|"
                r"\bpreferential\b|\ballotment\b|\bOFS\b|\boffer for sale\b|\bblock deal\b|\bbulk deal\b|\bpledge"),
    ("people", r"\bCEO\b|\bCFO\b|\bMD\b|\bmanaging director\b|\bchairman\b|\bresign|\bcessation\b|\bappoint|\bKMP\b|"
               r"\bauditor\b"),
    ("risk", r"\bdefault\b|\binsolvency\b|\bfraud\b|\bdowngrade\b|\bfire\b|\bshutdown\b|\bstrike\b|\bcyber\b|"
             r"\bdelist|\bwilful defaulter\b|\braids?\b|\bsearch(?:es)?\b|\bincome tax\b"),
    ("surveillance", r"\bASM\b|\bGSM\b|\bESM\b|\bcircuit\b|\bprice band\b|\bspurt\b|\bclarification\b|\bsuspension\b|"
                     r"\btrade for trade\b|\bT2T\b"),
    ("regulatory", r"\bSEBI\b|\bRBI\b|\bIRDAI\b|\bCCI\b|\bUSFDA\b|\bFDA\b|\bDCGI\b|\bapproval\b|\blicen[cs]e\b|"
                   r"\bwarning letter\b|\bobservation\b|\bEIR\b"),
    ("macro", r"\bRBI policy\b|\brepo rate\b|\bMPC\b|\binflation\b|\bCPI\b|\bGDP\b|\bbudget\b|\bGST\b|\bFII\b|\bFPI\b|"
              r"\bDII\b|\bNifty\b|\bSensex\b|\brupee\b|\bcrude\b|\btariff"),
]


class NewsError(Exception):
    pass


# ---------------------------------------------------------------- sources

class Source:
    """Online: the exchanges, Yahoo and Google. Offline: files in a folder."""

    def __init__(self, offline=None, pause=PAUSE):
        self.offline = offline
        self.pause = pause
        self._last = {}

    def _wait(self, site):
        if self.offline or not self.pause:
            return
        t = self._last.get(site)
        if t is not None:
            gap = time.time() - t
            if gap < self.pause:
                im._sleep(self.pause - gap)
        self._last[site] = time.time()

    def _file(self, name, required=True):
        path = os.path.join(self.offline, name)
        if not os.path.exists(path):
            if required:
                raise NewsError("no offline file %s" % name)
            return None
        return im.read_text(path)

    def text(self, url, name, site):
        if self.offline:
            return self._file(name)
        self._wait(site)
        try:
            return im.http_get(url, accept="application/rss+xml, application/xml, text/xml, */*")
        except Exception as e:  # urllib raises several kinds
            raise NewsError("%s did not answer (%s)" % (site, e))

    def nse(self, path, params, name):
        if self.offline:
            t = self._file(name)
            return json.loads(t)
        self._wait("nse")
        try:
            return im.nse_get(path, params)
        except im.MarketError as e:
            raise NewsError(str(e))

    def bse(self, path, params, name):
        if self.offline:
            return json.loads(self._file(name))
        self._wait("bse")
        try:
            return im.bse_get(path, params)
        except im.MarketError as e:
            raise NewsError(str(e))

    def chart(self, ysym):
        if self.offline:
            return im.read_json(im.offline_chart_file(self.offline, ysym), "offline chart")
        self._wait("prices")
        return im.price_chart(ysym, "1d", "5m")


# ---------------------------------------------------------------- watch list

def watch_from_files(paths, today):
    syms = []
    doc = im.read_json(paths["watchlist"], "watchlist", required=False, default={}) or {}
    for h in (doc.get("hits", []) if isinstance(doc, dict) else doc):
        syms.append(h.get("symbol") if isinstance(h, dict) else h)
    plan = im.read_json(paths["plan"], "plan", required=False, default={}) or {}
    if isinstance(plan, dict) and plan.get("symbol"):
        syms.append(plan["symbol"])
    j = im.read_json(paths["journal"], "journal", required=False, default={}) or {}
    for t in j.get("trades", []) if isinstance(j, dict) else []:
        if t.get("status") == "open" and t.get("date") == today:
            syms.append(t.get("symbol"))
    out = []
    for s in syms:
        try:
            y = im.normalize(s)
        except im.MarketError:
            continue
        if y not in out:
            out.append(y)
    return out


# ---------------------------------------------------------------- parsers

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _text(el, name):
    for c in el.iter():
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def rss_time(value):
    """RFC 822 (RSS) or ISO 8601 -> naive UTC, or None."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        d = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        d = None
    if d is None:
        try:
            d = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        return d
    return (d - d.utcoffset()).replace(tzinfo=None)


def _strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def parse_rss(data, ysym, source):
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise NewsError("%s feed for %s is not valid XML: %s" % (source, im.display(ysym), e))
    out = []
    for it in root.iter("item"):
        title = _strip_html(_text(it, "title"))
        link = _text(it, "link")
        publisher = _text(it, "source")
        if source == "Google News" and publisher and title.endswith(" - " + publisher):
            title = title[: -len(publisher) - 3]
        out.append({"id": "rss:" + (_text(it, "guid") or link or title), "source": source, "kind": "headline",
                    "symbol": ysym, "title": title, "publisher": publisher or source,
                    "summary": _strip_html(_text(it, "description"))[:400], "link": link,
                    "time": rss_time(_text(it, "pubDate"))})
    return out


def parse_nse_announcements(doc, ysym):
    rows = doc if isinstance(doc, list) else (doc or {}).get("data", [])
    out = []
    for r in rows or []:
        cat = (r.get("desc") or "").strip()
        text = (r.get("attchmntText") or "").strip()
        when = im.parse_nse_time(r.get("an_dt")) or im.parse_nse_time(r.get("sort_date")) or \
            im.parse_nse_time(r.get("dt"))
        out.append({"id": "nse:%s" % (r.get("seq_id") or r.get("attchmntFile") or "%s|%s" % (cat, r.get("an_dt"))),
                    "source": "NSE filing", "kind": "filing", "symbol": ysym, "category": cat,
                    "title": cat + (": " + text if text else ""), "publisher": "NSE",
                    "summary": text, "link": r.get("attchmntFile") or "", "time": when,
                    "important": bool(IMPORTANT.search(cat) or IMPORTANT.search(text[:200]))})
    return out


def parse_bse_announcements(doc, ysym):
    rows = (doc or {}).get("Table") or []
    out = []
    for r in rows:
        cat = (r.get("CATEGORYNAME") or "").strip()
        sub = (r.get("NEWSSUB") or r.get("HEADLINE") or "").strip()
        att = (r.get("ATTACHMENTNAME") or "").strip()
        out.append({"id": "bse:%s" % (r.get("NEWSID") or att or sub), "source": "BSE filing", "kind": "filing",
                    "symbol": ysym, "category": cat, "title": sub, "publisher": "BSE",
                    "summary": _strip_html(r.get("HEADLINE") or "")[:400],
                    "link": (BSE_ATTACH + att) if att else (r.get("NSURL") or ""),
                    "time": im.parse_nse_time(r.get("DT_TM") or r.get("NEWS_DT")),
                    "important": bool(str(r.get("CRITICALNEWS") or "0") == "1" or IMPORTANT.search(cat + " " + sub))})
    return out


def parse_board_meetings(doc, ysym, today):
    rows = doc if isinstance(doc, list) else (doc or {}).get("data", [])
    out = []
    for r in rows or []:
        d = im.ist_date(r.get("bm_date"))
        if not d or d < today or (d - today).days > AHEAD_DAYS:
            continue
        purpose = (r.get("bm_purpose") or r.get("bm_desc") or "").strip()
        results = bool(re.search(r"financial result|\bresults\b", purpose, re.I))
        out.append({"symbol": ysym, "date": d.isoformat(), "kind": "results" if results else "board meeting",
                    "what": purpose, "link": r.get("attachment") or ""})
    return out


def parse_actions(doc, ysym, today):
    rows = doc if isinstance(doc, list) else (doc or {}).get("data", [])
    out = []
    for r in rows or []:
        d = im.ist_date(r.get("exDate"))
        if not d or d < today or (d - today).days > AHEAD_DAYS:
            continue
        out.append({"symbol": ysym, "date": d.isoformat(), "kind": "ex-date",
                    "what": (r.get("subject") or "").strip(), "record_date": r.get("recDate")})
    return out


def parse_move(doc, ysym):
    ser = im.parse_chart(doc, ysym)
    meta = ser["meta"]
    bars = im.bars_of(ser)
    price = meta.get("regularMarketPrice") or (bars[-1]["c"] if bars else None)
    prev = meta.get("previousClose") or meta.get("chartPreviousClose")
    if bars and not meta.get("previousClose"):
        last_day = im.ist_of_ts(bars[-1]["t"]).date()
        before = [b for b in bars if im.ist_of_ts(b["t"]).date() < last_day]
        if before:
            prev = before[-1]["c"]
    if not price or not prev:
        raise NewsError("no price and previous close for %s" % im.display(ysym))
    t = meta.get("regularMarketTime") or (bars[-1]["t"] if bars else None)
    return {"symbol": ysym, "price": float(price), "prev_close": float(prev),
            "pct": 100.0 * (float(price) / float(prev) - 1), "time": im.utc_of(int(t)) if t else None}


# ---------------------------------------------------------------- tagging

def mention_patterns(watch, names):
    pats = {}
    for y in watch:
        b = im.bare(y)
        alts = [r"\b(?:NSE|BSE)\s*:\s*%s\b" % re.escape(b)]
        if len(b) >= 3 and not b.isdigit():
            alts.append(r"\b%s\b" % re.escape(b))
        name = names.get(y)
        if name:
            short = re.sub(r"\s+(?:Limited|Ltd\.?|Industries|Corporation|Company)\b.*$", "", name, flags=re.I).strip()
            for n in {name, short}:
                if len(n) >= 4:
                    alts.append(r"\b%s\b" % re.escape(n).replace(r"\ ", r"[\s-]"))
        pats[y] = re.compile("|".join(alts), re.I)
    return pats


def tag(items, watch, names):
    pats = mention_patterns(watch, names)
    for it in items:
        hay = "%s %s %s" % (it.get("category", ""), it["title"], it.get("summary") or "")
        touches = {it["symbol"]} if it["symbol"] in watch else set()
        for y, rx in pats.items():
            if rx.search(hay):
                touches.add(y)
        it["touches"] = sorted(touches)
        it["tags"] = [label for label, rx in KEYWORDS if re.search(rx, hay, re.I)]
        it.setdefault("important", False)
    return items


def dedupe(items):
    """One item per story: same id, same link, or the same title on the same day."""
    seen, out = {}, []
    for it in items:
        keys = [it["id"], it["link"], "%s|%s" % (re.sub(r"\W+", " ", it["title"].lower()).strip(),
                                                  it["time"].date() if it["time"] else "")]
        hit = next((seen[k] for k in keys if k and k in seen), None)
        if hit is not None:
            for t in it.get("touches", []):
                if t not in hit["touches"]:
                    hit["touches"].append(t)
            hit["touches"].sort()
            hit["important"] = hit["important"] or it.get("important", False)
            continue
        for k in keys:
            if k:
                seen[k] = it
        out.append(it)
    return out


def fingerprint(it):
    return hashlib.sha1(it["id"].encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------- the check

def google_query(ysym, names):
    name = names.get(ysym)
    q = '"%s"' % name if name else '"%s" share' % im.bare(ysym)
    return urllib.parse.quote(q + " when:3d")


def collect(src, watch, names, now, hours, filings=True, headlines=True, google=True, errors=None):
    errors = [] if errors is None else errors
    items, upcoming = [], []
    today = im.to_ist(now).date()
    start = im.to_ist(now - datetime.timedelta(hours=max(hours, 24))).date()
    for y in watch:
        b, exch = im.bare(y), im.exchange_of(y)
        if filings:
            if exch == "BSE" and b.isdigit():
                try:
                    doc = src.bse("AnnSubCategoryGetData/w", {
                        "pageno": 1, "strCat": "-1", "subcategory": "-1", "strPrevDate": start.strftime("%Y%m%d"),
                        "strToDate": today.strftime("%Y%m%d"), "strSearch": "P", "strScrip": b, "strType": "C"},
                        "bse-%s.json" % b)
                    items += parse_bse_announcements(doc, y)
                except NewsError as e:
                    errors.append("BSE filings for %s: %s" % (im.display(y), e))
            elif exch == "NSE":
                try:
                    doc = src.nse("corporate-announcements", {
                        "index": "equities", "symbol": b, "from_date": start.strftime("%d-%m-%Y"),
                        "to_date": today.strftime("%d-%m-%Y")}, "nse-ann-%s.json" % b)
                    items += parse_nse_announcements(doc, y)
                except NewsError as e:
                    errors.append("NSE filings for %s: %s" % (im.display(y), e))
                try:
                    upcoming += parse_board_meetings(src.nse("corporate-board-meetings", {
                        "index": "equities", "symbol": b}, "nse-board-%s.json" % b), y, today)
                except NewsError as e:
                    errors.append("NSE board meetings for %s: %s" % (im.display(y), e))
                try:
                    upcoming += parse_actions(src.nse("corporates-corporateActions", {
                        "index": "equities", "symbol": b, "from_date": today.strftime("%d-%m-%Y"),
                        "to_date": (today + datetime.timedelta(days=AHEAD_DAYS)).strftime("%d-%m-%Y")},
                        "nse-actions-%s.json" % b), y, today)
                except NewsError as e:
                    errors.append("NSE corporate actions for %s: %s" % (im.display(y), e))
            else:
                errors.append("BSE filings for %s need its 6-digit scrip code (e.g. BSE:500325)" % im.display(y))
        if headlines and not y.startswith("^"):
            try:
                items += parse_rss(src.text(YAHOO_RSS % urllib.parse.quote(y), "yahoo-%s.xml" % b, "yahoo"),
                                   y, "Yahoo Finance")
            except NewsError as e:
                errors.append("Yahoo headlines for %s: %s" % (im.display(y), e))
            if google:
                try:
                    items += parse_rss(src.text(GOOGLE_RSS % google_query(y, names), "google-%s.xml" % b, "google"),
                                       y, "Google News")
                except NewsError as e:
                    errors.append("Google News for %s: %s" % (im.display(y), e))
    upcoming.sort(key=lambda u: (u["date"], u["symbol"]))
    return items, upcoming


def collect_moves(src, watch, errors):
    out = []
    for y in watch:
        try:
            out.append(parse_move(src.chart(y), y))
        except (NewsError, im.MarketError) as e:
            errors.append("price for %s: %s" % (im.display(y), e))
    return out


def select(items, state, now, hours=48, show_all=False):
    seen = state.setdefault("seen", {})
    cutoff = now - datetime.timedelta(hours=hours)
    ahead = now + datetime.timedelta(minutes=10)
    out = []
    for it in items:
        if it["time"] is not None and (it["time"] < cutoff or it["time"] > ahead):
            continue
        it["new"] = fingerprint(it) not in seen
        if it["new"] or show_all:
            out.append(it)
    out.sort(key=lambda i: i["time"] or now, reverse=True)
    return out


def remember(items, state, now):
    seen = state.setdefault("seen", {})
    stamp = im.iso(now)
    for it in items:
        seen.setdefault(fingerprint(it), stamp)
    cutoff = im.iso(now - datetime.timedelta(days=KEEP_DAYS))
    state["seen"] = {k: v for k, v in seen.items() if v >= cutoff}
    state["last_check"] = stamp


# ---------------------------------------------------------------- output

def ist(utc, fmt="%Y-%m-%d %H:%M"):
    return im.to_ist(utc).strftime(fmt) + " IST" if utc else "time unknown"


def render(items, upcoming, moves, errors, now, move_pct=MOVE_PCT):
    out = []
    for m in moves:
        flag = "  MOVING" if abs(m["pct"]) >= move_pct else ""
        out.append("%-16s %s %+.2f%% vs previous close %s%s%s" % (
            im.display(m["symbol"]), im.inr(m["price"]), m["pct"], im.px(m["prev_close"]),
            (" at " + ist(m["time"], "%H:%M")) if m.get("time") else "", flag))
    if moves:
        out.append("")
    if upcoming:
        out.append("Coming up (next %d days):" % AHEAD_DAYS)
        for u in upcoming:
            label = {"results": "RESULTS", "board meeting": "board meeting", "ex-date": "EX-DATE"}[u["kind"]]
            out.append("  %s  %-16s %-13s %s" % (u["date"], im.display(u["symbol"]), label, u["what"][:160]))
        out.append("")
    if not items:
        out.append("Nothing new.")
    for it in items:
        mark = "!" if it.get("important") else " "
        who = ",".join(im.display(t) for t in it["touches"]) or im.display(it["symbol"])
        src = it["source"] if it["kind"] == "filing" else it.get("publisher") or it["source"]
        out.append("%s %s  %-16s %-14s %s" % (mark, ist(it["time"]), who, src[:14], it["title"][:200]))
        extra = []
        if it["tags"]:
            extra.append("tags: " + ", ".join(it["tags"]))
        if it["link"]:
            extra.append(it["link"])
        if extra:
            out.append("      " + "  ".join(extra))
    for e in errors:
        out.append("note: %s" % e)
    out.append("Checked %s. Headlines are leads, not facts: open the filing or the story before acting. "
               "Not financial advice." % ist(now))
    return "\n".join(out) + "\n"


def _json_ready(items):
    return [dict(it, time=im.iso(it["time"]) if it["time"] else None) for it in items]


def main(argv=None):
    ap = argparse.ArgumentParser(description="News monitor for NSE / BSE stocks (india-news).")
    ap.add_argument("--tickers", nargs="+", metavar="SYM")
    ap.add_argument("--hours", type=float, default=48, help="how far back to look (48)")
    ap.add_argument("--all", action="store_true", help="also show items already seen")
    ap.add_argument("--no-filings", action="store_true", help="skip NSE / BSE filings, results dates, ex-dates")
    ap.add_argument("--no-headlines", action="store_true", help="skip Yahoo and Google News headlines")
    ap.add_argument("--no-google", action="store_true", help="skip Google News")
    ap.add_argument("--no-moves", action="store_true", help="skip the price line per stock")
    ap.add_argument("--move-pct", type=float, default=MOVE_PCT)
    ap.add_argument("--offline", metavar="DIR")
    ap.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 09:00"')
    ap.add_argument("--state", default=P["state"])
    ap.add_argument("--watchlist", default=P["watchlist"])
    ap.add_argument("--plan", default=P["plan"])
    ap.add_argument("--journal", default=P["journal"])
    ap.add_argument("--universe", default=P["universe"], help="SYMBOL.NS|Name lines, for company names")
    ap.add_argument("--dry-run", action="store_true", help="leave the state file alone")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        now = im.parse_now(a.now)
        today = im.to_ist(now).date().isoformat()
        if a.tickers:
            watch = []
            for t in a.tickers:
                y = im.normalize(t)
                if y not in watch:
                    watch.append(y)
        else:
            watch = watch_from_files({"watchlist": a.watchlist, "plan": a.plan, "journal": a.journal}, today)
        if not watch:
            raise NewsError("no stocks to check: give --tickers RELIANCE TCS, or run /india-scanner first")
        names = im.company_names(a.universe)
        src = Source(a.offline)
        errors = []
        items, upcoming = collect(src, watch, names, now, a.hours, filings=not a.no_filings,
                                  headlines=not a.no_headlines, google=not a.no_google, errors=errors)
        items = dedupe(tag(items, watch, names))
        state = im.read_json(a.state, "news state", required=False, default={}) or {}
        shown = select(items, state, now, a.hours, a.all)
        moves = [] if a.no_moves else collect_moves(src, watch, errors)
        if not a.dry_run:
            remember(shown, state, now)
            im.write_json(a.state, state)
    except (NewsError, im.MarketError) as e:
        print("news.py: %s" % e, file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps({"checked_at": im.iso(now), "symbols": watch, "items": _json_ready(shown),
                          "upcoming": upcoming, "moves": [dict(m, time=im.iso(m["time"]) if m["time"] else None)
                                                         for m in moves],
                          "errors": errors}, indent=2, ensure_ascii=False))
    else:
        sys.stdout.write(render(shown, upcoming, moves, errors, now, a.move_pct))
    return 0 if (any(it.get("new") for it in shown) or upcoming) else 1


if __name__ == "__main__":
    sys.exit(main())
