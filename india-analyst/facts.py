#!/usr/bin/env python3
"""Earnings Analyst for india-analyst: reads the quarterly results an NSE company filed and sums
up what changed. Standard library only, no keys. Numbers only: it never says buy or sell.

    python3 facts.py RELIANCE
    python3 facts.py TCS INFY --quarters 8
    python3 facts.py HDFCBANK --basis standalone
    python3 facts.py RELIANCE TCS --metrics trader-india/metrics.json
    python3 facts.py RELIANCE --json

What it reads (NSE's website JSON, public and unofficial; www.nseindia.in, then .com):
  1. The filings list. Results for quarters ended March 2025 onward are "Integrated Filing -
     Financials": /api/integrated-filing-results?index=equities&symbol=<SYM>&type=...;
     older ones: /api/corporates-financial-results?index=equities&symbol=<SYM>&period=Quarterly.
     Each row says Consolidated or Standalone (Non-Consolidated), Audited or not, and links
     the XBRL file on nsearchives.nseindia.com.
  2. The XBRL files of the newest filings for the basis you asked for (consolidated by
     default, standalone when a company files no consolidated results). A results filing
     carries three quarter columns, the quarter, the one before and the same quarter a year
     earlier, so a few files give two years. A period reported twice takes the newest filing.
  3. If the XBRL route fails, NSE's results comparison (/api/results-comparision, NSE's
     spelling): the last five quarters in rupees lakh. NSE does not say there whether the
     numbers are standalone or consolidated, and the report says so.
  4. The next results date: a forthcoming board meeting "to consider financial results"
     (/api/corporate-board-meetings).

Line items are matched by XBRL name, whatever the taxonomy prefix (in-bse-fin before 2025,
in-capmkt for integrated filings): RevenueFromOperations, OtherIncome, Expenses,
FinanceCosts, DepreciationDepletionAndAmortisationExpense, ProfitBeforeTax,
ProfitLossForPeriod, ProfitOrLossAttributableToOwnersOfParent, Diluted / Basic EPS. Only
facts with no segment dimension count. A name not found prints as "-", never as zero.

Derived and marked so: operating profit = profit before tax + finance costs - other income
(exceptional items, if any, are inside it and flagged); EBITDA = operating profit +
depreciation. Banks and NBFCs have no "revenue" in this sense: their margins stay blank.
Money prints in rupees crore. India's financial year runs April to March: Q1 is April to
June, so the quarter ended 31 December 2025 is Q3 FY26.

Offline (the tests): --offline DIR reads integrated-<SYM>.json, results-<SYM>.json,
comparison-<SYM>.json, board-<SYM>.json and XBRL files named as the link's last part.
Exit code 0 when every company was read, 1 otherwise.
"""

import argparse
import datetime
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import inmarket as im  # noqa: E402

CRORE = 1e7
LAKH = 1e5
CONCEPTS = {
    "revenue": ["RevenueFromOperations", "TotalRevenueFromOperations", "RevenueFromOperationsNet"],
    "other_income": ["OtherIncome"],
    "total_income": ["Income", "TotalIncome", "IncomeTotal"],
    "expenses": ["Expenses", "TotalExpenses", "ExpensesTotal"],
    "finance_costs": ["FinanceCosts", "FinanceCost"],
    "depreciation": ["DepreciationDepletionAndAmortisationExpense", "DepreciationAndAmortisationExpense",
                     "DepreciationAmortisationAndImpairmentExpense"],
    "exceptional": ["ExceptionalItemsBeforeTax", "ExceptionalItems"],
    "pbt": ["ProfitBeforeTax", "ProfitLossBeforeTax", "ProfitLossFromContinuingOperationsBeforeTax",
            "ProfitLossBeforeTaxFromContinuingOperations"],
    "tax": ["TaxExpense", "TotalTaxExpense", "IncomeTaxExpenseContinuingOperations"],
    "net_profit": ["ProfitLossForPeriod", "ProfitLossForThePeriod", "ProfitLoss",
                   "ProfitLossForPeriodFromContinuingOperations"],
    "owners_profit": ["ProfitOrLossAttributableToOwnersOfParent", "ProfitLossAttributableToOwnersOfParent"],
    "eps_diluted": ["DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                    "DilutedEarningsPerShareFromContinuingAndDiscontinuedOperations",
                    "DilutedEarningsLossPerShareFromContinuingOperations", "DilutedEarningsLossPerShare",
                    "DilutedEarningsPerShare"],
    "eps_basic": ["BasicEarningsLossPerShareFromContinuingAndDiscontinuedOperations",
                  "BasicEarningsPerShareFromContinuingAndDiscontinuedOperations",
                  "BasicEarningsLossPerShareFromContinuingOperations", "BasicEarningsLossPerShare",
                  "BasicEarningsPerShare"],
    "interest_earned": ["InterestEarned", "InterestIncome"],
}
PER_SHARE = {"eps_diluted", "eps_basic"}
# NSE results comparison (rupees lakh; EPS in rupees)
COMPARISON = {
    "revenue": ["re_net_sale"], "other_income": ["re_oth_inc_new", "re_oth_inc"], "total_income": ["re_total_inc"],
    "expenses": ["re_oth_tot_exp"], "finance_costs": ["re_int_new"], "depreciation": ["re_depr_und_exp"],
    "exceptional": ["re_excepn_items_new", "re_excepn_items"], "pbt": ["re_pro_loss_bef_tax"], "tax": ["re_tax"],
    "net_profit": ["re_net_profit", "re_con_pro_loss", "re_proloss_ord_act"],
    "eps_diluted": ["re_dilut_eps_for_cont_dic_opr", "re_diluted_eps", "re_dil_eps_bfr_exi"],
    "eps_basic": ["re_basic_eps_for_cont_dic_opr", "re_basic_eps", "re_bsc_eps_bfr_exi"],
    "interest_earned": ["re_int_earned"],
}
INTEGRATED_TYPE = "Integrated Filing- Financials"


class FactsError(Exception):
    pass


# ---------------------------------------------------------------- sources

class Source:
    def __init__(self, offline=None):
        self.offline = offline

    def _file(self, name):
        path = os.path.join(self.offline, name)
        if not os.path.exists(path):
            raise FactsError("no offline file %s" % name)
        return im.read_text(path)

    def nse(self, path, params, name):
        if self.offline:
            return json.loads(self._file(name))
        try:
            doc = im.nse_get(path, params)
        except im.MarketError as e:
            raise FactsError(str(e))
        im._sleep(im.EXCHANGE_PAUSE)
        return doc

    def xbrl(self, url):
        if self.offline:
            return self._file(url.rsplit("/", 1)[-1])
        try:
            text = im.nse_archive_get(url)
        except im.MarketError as e:
            raise FactsError(str(e))
        im._sleep(im.EXCHANGE_PAUSE)
        return text


# ---------------------------------------------------------------- quarters and labels

def fiscal_label(end):
    """2025-12-31 -> 'Q3 FY26' (April to March years)."""
    q = {6: 1, 9: 2, 12: 3, 3: 4}.get(end.month)
    fy = end.year + 1 if end.month >= 4 else end.year
    return ("Q%d FY%02d" % (q, fy % 100)) if q else end.isoformat()


def quarter_end(d):
    """Snap a date to its quarter's last day (a period ending 30-Jun or 01-Jul -> 30-Jun)."""
    if d.month in (1, 4, 7, 10) and d.day <= 3:
        d = d - datetime.timedelta(days=d.day)
    m = ((d.month - 1) // 3 + 1) * 3
    first_after = datetime.date(d.year + 1, 1, 1) if m == 12 else datetime.date(d.year, m + 1, 1)
    return first_after - datetime.timedelta(days=1)


def is_quarter(start, end):
    return 80 <= (end - start).days <= 100


# ---------------------------------------------------------------- XBRL

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_xbrl(text):
    """XBRL instance -> {quarter_end: {key: value}} for the undimensioned quarter-length periods,
    plus the company's basis if the file says it. Rupee amounts in rupees, EPS in rupees."""
    try:
        root = ET.fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    except ET.ParseError as e:
        raise FactsError("the XBRL file is not valid XML: %s" % e)
    contexts = {}
    for c in root.iter():
        if _local(c.tag) != "context":
            continue
        if any(_local(x.tag) in ("segment", "scenario") for x in c.iter()):
            continue
        start = end = None
        for x in c.iter():
            if _local(x.tag) == "startDate":
                start = x.text.strip()
            elif _local(x.tag) == "endDate":
                end = x.text.strip()
        if start and end:
            try:
                s, e = datetime.date.fromisoformat(start), datetime.date.fromisoformat(end)
            except ValueError:
                continue
            if is_quarter(s, e):
                contexts[c.get("id")] = quarter_end(e)
    wanted = {}
    for key, names in CONCEPTS.items():
        for rank, n in enumerate(names):
            wanted.setdefault(n.lower(), (key, rank))
    found = {}
    info = {}
    for el in root.iter():
        name = _local(el.tag)
        low = name.lower()
        if low in ("natureofreportstandaloneconsolidated", "whetherresultsareauditedorunaudited"):
            info[low] = (el.text or "").strip()
        if low not in wanted:
            continue
        q = contexts.get(el.get("contextRef"))
        if q is None:
            continue
        try:
            v = float((el.text or "").strip())
        except ValueError:
            continue
        key, rank = wanted[low]
        cur = found.setdefault(q, {})
        if key not in cur or rank < cur[key][1]:
            cur[key] = (v, rank)
    out = {q: {k: v for k, (v, _) in vals.items()} for q, vals in found.items()}
    return out, info


# ---------------------------------------------------------------- filings

def _basis(text):
    t = str(text or "").lower()
    return "standalone" if ("non" in t or "standalone" in t) else ("consolidated" if "consolidated" in t else "")


def filing_rows(src, sym, errors):
    """Every results filing NSE lists for sym: {end, basis, audited, xbrl, filed, source}."""
    rows = []
    try:
        doc = src.nse("integrated-filing-results", {"index": "equities", "symbol": sym, "type": INTEGRATED_TYPE,
                                                   "page": 1, "size": 20, "period_ended": "all"},
                      "integrated-%s.json" % sym)
        for r in (doc.get("data") if isinstance(doc, dict) else doc) or []:
            end = im.ist_date(r.get("qe_Date"))
            if end and r.get("xbrl"):
                rows.append({"end": quarter_end(end), "basis": _basis(r.get("consolidated")),
                             "audited": r.get("audited"), "xbrl": r["xbrl"], "source": "integrated filing",
                             "filed": r.get("revised_Date") or r.get("broadcast_Date") or r.get("creation_Date"),
                             "pdf": r.get("pdf_attach")})
    except FactsError as e:
        errors.append("integrated filings: %s" % e)
    try:
        doc = src.nse("corporates-financial-results", {"index": "equities", "symbol": sym, "period": "Quarterly"},
                      "results-%s.json" % sym)
        for r in doc if isinstance(doc, list) else (doc or {}).get("data", []):
            end = im.ist_date(r.get("toDate"))
            if end and r.get("xbrl") and str(r["xbrl"]).endswith(".xml"):
                rows.append({"end": quarter_end(end), "basis": _basis(r.get("consolidated")),
                             "audited": r.get("audited"), "xbrl": r["xbrl"], "source": "financial results",
                             "filed": r.get("broadCastDate") or r.get("filingDate"), "pdf": None})
    except FactsError as e:
        errors.append("financial results list: %s" % e)
    rows.sort(key=lambda r: (r["end"], im.parse_nse_time(r["filed"]) or datetime.datetime.min), reverse=True)
    return rows


def from_xbrl(src, sym, basis, files, errors):
    rows = filing_rows(src, sym, errors)
    if not rows:
        return None
    have = {r["basis"] for r in rows}
    use = basis if basis in have else ("standalone" if "standalone" in have else rows[0]["basis"])
    note = None
    if use != basis:
        note = "NSE lists no %s results for %s: these are %s" % (basis, sym, use or "of an unstated basis")
    picked, seen_end = [], set()
    for r in rows:
        if r["basis"] == use and r["end"] not in seen_end:
            picked.append(r)
            seen_end.add(r["end"])
        if len(picked) >= files:
            break
    quarters, filed = {}, {}
    for r in reversed(picked):                     # oldest first, so the newest filing wins
        try:
            vals, _ = parse_xbrl(src.xbrl(r["xbrl"]))
        except FactsError as e:
            errors.append("XBRL for the quarter ended %s: %s" % (r["end"], e))
            continue
        for q, v in vals.items():
            quarters.setdefault(q, {}).update(v)
            filed[q] = r
    if not quarters:
        return None
    for q in quarters:
        for k in list(quarters[q]):
            if k not in PER_SHARE:
                quarters[q][k] = quarters[q][k] / CRORE
    latest = picked[0] if picked else None
    return {"basis": use, "source": "NSE results filings (XBRL)", "quarters": quarters, "note": note,
            "latest_filing": latest and {"end": latest["end"].isoformat(), "audited": latest["audited"],
                                         "filed": latest["filed"], "xbrl": latest["xbrl"], "pdf": latest["pdf"]}}


def _num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def from_comparison(src, sym, errors):
    try:
        doc = src.nse("results-comparision", {"symbol": sym}, "comparison-%s.json" % sym)
    except FactsError as e:
        errors.append("results comparison: %s" % e)
        return None
    quarters = {}
    for r in (doc or {}).get("resCmpData") or []:
        end = im.ist_date(r.get("re_to_dt"))
        start = im.ist_date(r.get("re_from_dt"))
        if not end or (start and not is_quarter(start, end)):
            continue
        vals = {}
        for key, fields in COMPARISON.items():
            for fname in fields:
                v = _num(r.get(fname))
                if v is not None:
                    vals[key] = v if key in PER_SHARE else v * LAKH / CRORE
                    break
        quarters[quarter_end(end)] = vals
    if not quarters:
        return None
    bank = str((doc or {}).get("bankNonBnking") or "").upper().startswith("B")
    return {"basis": "", "source": "NSE results comparison", "quarters": quarters, "bank": bank,
            "note": "NSE's results comparison does not say whether these are standalone or consolidated numbers",
            "latest_filing": None}


def next_results(src, sym, today, errors):
    try:
        doc = src.nse("corporate-board-meetings", {"index": "equities", "symbol": sym}, "board-%s.json" % sym)
    except FactsError as e:
        errors.append("board meetings: %s" % e)
        return None
    best = None
    for r in doc if isinstance(doc, list) else (doc or {}).get("data", []):
        d = im.ist_date(r.get("bm_date"))
        purpose = r.get("bm_purpose") or r.get("bm_desc") or ""
        if d and d >= today and re.search(r"financial result|\bresults\b", purpose, re.I):
            if best is None or d < best["date"]:
                best = {"date": d, "purpose": purpose.strip()}
    return best and {"date": best["date"].isoformat(), "days": (best["date"] - today).days, "purpose": best["purpose"]}


# ---------------------------------------------------------------- analysis

def pct(a, b):
    if a is None or b is None or b == 0:
        return None
    return 100.0 * (a / b - 1) if b > 0 else 100.0 * (a - b) / abs(b)


def margin(part, whole):
    if part is None or not whole:
        return None
    return 100.0 * part / whole


def derive(v):
    d = dict(v)
    pbt, fin, oth, dep = v.get("pbt"), v.get("finance_costs"), v.get("other_income"), v.get("depreciation")
    if pbt is not None and fin is not None:
        d["operating_profit"] = pbt + fin - (oth or 0.0)
        if dep is not None:
            d["ebitda"] = d["operating_profit"] + dep
    d["profit"] = v.get("owners_profit") if v.get("owners_profit") is not None else v.get("net_profit")
    return d


def analyse(data, quarters=6):
    qs = sorted(data["quarters"])
    rows = {q: derive(data["quarters"][q]) for q in qs}
    bank = data.get("bank") or any(rows[q].get("interest_earned") is not None and rows[q].get("revenue") is None
                                   for q in qs)
    out = []
    for i, q in enumerate(qs):
        r = rows[q]
        rev = r.get("revenue") if r.get("revenue") is not None else (r.get("interest_earned") if bank else None)
        yoy_q = next((p for p in qs if abs((q - p).days - 365) <= 10), None)
        prev_q = qs[i - 1] if i and 80 <= (q - qs[i - 1]).days <= 100 else None
        y, p = rows.get(yoy_q, {}), rows.get(prev_q, {})
        y_rev = y.get("revenue") if y.get("revenue") is not None else (y.get("interest_earned") if bank else None)
        out.append({
            "end": q.isoformat(), "label": fiscal_label(q), "revenue": rev, "other_income": r.get("other_income"),
            "ebitda": None if bank else r.get("ebitda"), "operating_profit": None if bank else r.get("operating_profit"),
            "pbt": r.get("pbt"), "profit": r.get("profit"), "exceptional": r.get("exceptional"),
            "eps_diluted": r.get("eps_diluted") if r.get("eps_diluted") is not None else r.get("eps_basic"),
            "ebitda_margin": None if bank else margin(r.get("ebitda"), rev),
            "net_margin": None if bank else margin(r.get("profit"), rev),
            "revenue_yoy": pct(rev, y_rev), "profit_yoy": pct(r.get("profit"), y.get("profit")),
            "eps_yoy": pct(r.get("eps_diluted"), y.get("eps_diluted")),
            "revenue_qoq": pct(rev, p.get("revenue") if not bank else p.get("interest_earned")),
            "flags": flags(r, bank),
        })
    out = out[-quarters:]
    ttm = None
    last4 = qs[-4:]
    if len(last4) == 4 and all(80 <= (b - a).days <= 100 for a, b in zip(last4, last4[1:])):
        def s(k):
            vals = [rows[q].get(k) for q in last4]
            return None if any(v is None for v in vals) else sum(vals)
        ttm = {"from": last4[0].isoformat(), "to": last4[-1].isoformat(), "revenue": s("revenue"),
               "profit": s("profit"), "eps_diluted": s("eps_diluted")}
    return {"quarters": out, "ttm": ttm, "bank": bool(bank)}


def flags(r, bank):
    out = []
    pbt, oth, exc = r.get("pbt"), r.get("other_income"), r.get("exceptional")
    if exc:
        out.append("exceptional items of %s crore are inside profit before tax" % _cr(exc))
    if not bank and pbt and oth and pbt > 0 and oth / pbt >= 0.25:
        out.append("other income is %.0f%% of profit before tax: income outside the business carries the profit"
                   % (100 * oth / pbt))
    if pbt is not None and r.get("profit") is not None and r["profit"] > pbt > 0:
        out.append("profit after tax is above profit before tax: a tax credit or a share of associates is inside it")
    if pbt is not None and pbt < 0:
        out.append("a loss before tax")
    return out


def changes(result):
    q = result["quarters"]
    if not q:
        return []
    last = q[-1]
    lines = []
    if last.get("revenue_yoy") is not None:
        lines.append("Revenue %s %s%% against %s a year earlier." % (
            "up" if last["revenue_yoy"] >= 0 else "down", "%.1f" % abs(last["revenue_yoy"]), last["label"][:2]))
    if last.get("profit_yoy") is not None:
        lines.append("Profit %s %.1f%%." % ("up" if last["profit_yoy"] >= 0 else "down", abs(last["profit_yoy"])))
    if len(q) >= 2 and last.get("ebitda_margin") is not None and q[-2].get("ebitda_margin") is not None:
        lines.append("EBITDA margin %.1f%%, %+.1f points on the quarter before." % (
            last["ebitda_margin"], last["ebitda_margin"] - q[-2]["ebitda_margin"]))
    lines += [f[:1].upper() + f[1:] + "." for f in last["flags"]]
    return lines


# ---------------------------------------------------------------- output

def _cr(v):
    if v is None:
        return "-"
    return im.group_in(round(v)) if abs(v) >= 100 else ("%.1f" % v)


def _p(v):
    return "-" if v is None else "%+.1f%%" % v


def _m(v):
    return "-" if v is None else "%.1f%%" % v


def _eps(v):
    return "-" if v is None else "%.2f" % v


def render(sym, name, data, result, nxt, today):
    out = ["%s%s: %s, from %s. Rupees crore; EPS in rupees." % (
        im.display(im.normalize(sym)), (" (%s)" % name) if name else "",
        ("%s results" % data["basis"]) if data["basis"] else "quarterly results (standalone or consolidated: not stated)",
        data["source"])]
    out.append("  %-9s %10s %8s %8s %10s %8s %10s %8s %8s %8s" % (
        "quarter", "revenue", "YoY", "QoQ", "EBITDA", "margin", "profit", "YoY", "EPS", "YoY"))
    for q in result["quarters"]:
        out.append("  %-9s %10s %8s %8s %10s %8s %10s %8s %8s %8s" % (
            q["label"], _cr(q["revenue"]), _p(q["revenue_yoy"]), _p(q["revenue_qoq"]), _cr(q["ebitda"]),
            _m(q["ebitda_margin"]), _cr(q["profit"]), _p(q["profit_yoy"]), _eps(q["eps_diluted"]), _p(q["eps_yoy"])))
    t = result["ttm"]
    if t:
        out.append("  Last four quarters (%s to %s): revenue %s crore, profit %s crore, EPS %s." % (
            fiscal_label(datetime.date.fromisoformat(t["from"])), fiscal_label(datetime.date.fromisoformat(t["to"])),
            _cr(t["revenue"]), _cr(t["profit"]), _eps(t["eps_diluted"])))
    for line in changes(result):
        out.append("  " + line)
    if result["bank"]:
        out.append("  A bank or lender: revenue here is interest earned, and EBITDA and margins are left blank.")
    out.append("  EBITDA is derived: profit before tax + finance costs - other income + depreciation. Profit is the "
               "owners' share when the filing gives it.")
    if data.get("note"):
        out.append("  NOTE: " + data["note"] + ".")
    lf = data.get("latest_filing")
    if lf:
        out.append("  Latest filing: quarter ended %s, %s, filed %s. XBRL: %s%s" % (
            lf["end"], lf["audited"] or "audit status not given", lf["filed"] or "?", lf["xbrl"],
            ("  PDF: " + lf["pdf"]) if lf.get("pdf") else ""))
    if nxt:
        out.append("  NEXT RESULTS: board meeting on %s (%s): %s" % (
            nxt["date"], "today" if nxt["days"] == 0 else "in %d day%s" % (nxt["days"], "" if nxt["days"] == 1 else "s"),
            nxt["purpose"][:180]))
        if nxt["days"] <= 1:
            out.append("  Results can come out during market hours or after the close: the stock can gap past any stop.")
    else:
        out.append("  Next results date: none announced on NSE yet (companies give notice at least two working "
                   "days before the board meeting).")
    return out


def metrics_row(sym, data, result, nxt):
    last = result["quarters"][-1] if result["quarters"] else {}
    t = result["ttm"] or {}
    return {"symbol": im.normalize(sym), "basis": data["basis"], "source": data["source"], "quarter": last.get("label"),
            "quarter_end": last.get("end"), "revenue_cr": last.get("revenue"), "profit_cr": last.get("profit"),
            "eps_diluted": last.get("eps_diluted"), "revenue_yoy_pct": last.get("revenue_yoy"),
            "profit_yoy_pct": last.get("profit_yoy"), "ebitda_margin_pct": last.get("ebitda_margin"),
            "net_margin_pct": last.get("net_margin"), "ttm_revenue_cr": t.get("revenue"), "ttm_profit_cr": t.get("profit"),
            "ttm_eps": t.get("eps_diluted"), "next_results": nxt and nxt["date"]}


def run_one(src, sym, args, today, names):
    errors = []
    data = None
    if args.source in ("auto", "xbrl"):
        data = from_xbrl(src, sym, args.basis, args.files, errors)
    if data is None and args.source in ("auto", "comparison"):
        data = from_comparison(src, sym, errors)
    if data is None:
        raise FactsError("no results read for %s (%s)" % (sym, "; ".join(errors) or "nothing listed"))
    result = analyse(data, args.quarters)
    nxt = None if args.no_next else next_results(src, sym, today, errors)
    return data, result, nxt, errors


def main(argv=None):
    ap = argparse.ArgumentParser(description="Quarterly results reader for NSE companies (india-analyst).")
    ap.add_argument("symbols", nargs="+", help="NSE symbols: RELIANCE TCS M&M")
    ap.add_argument("--basis", choices=["consolidated", "standalone"], default="consolidated")
    ap.add_argument("--source", choices=["auto", "xbrl", "comparison"], default="auto")
    ap.add_argument("--quarters", type=int, default=6)
    ap.add_argument("--files", type=int, default=4, help="XBRL filings to read per company (4)")
    ap.add_argument("--no-next", action="store_true", help="skip the next-results-date lookup")
    ap.add_argument("--metrics", metavar="FILE", help="merge one row per company into this JSON file")
    ap.add_argument("--universe", default=os.path.join(im.DATA_DIR, "universe.txt"))
    ap.add_argument("--offline", metavar="DIR")
    ap.add_argument("--now", help='pretend it is this IST time, e.g. "2026-12-11 09:00"')
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        today = im.to_ist(im.parse_now(a.now)).date()
    except im.MarketError as e:
        print("facts.py: %s" % e, file=sys.stderr)
        return 1
    names = im.company_names(a.universe)
    src = Source(a.offline)
    code, docs, rows = 0, [], {}
    for raw in a.symbols:
        try:
            y = im.normalize(raw)
            if im.exchange_of(y) != "NSE":
                raise FactsError("%s: this tool reads NSE filings; use the company's NSE symbol" % raw)
            sym = im.bare(y)
            data, result, nxt, errors = run_one(src, sym, a, today, names)
        except (FactsError, im.MarketError) as e:
            print("facts.py: %s" % e, file=sys.stderr)
            code = 1
            continue
        rows[y] = metrics_row(sym, data, result, nxt)
        if a.json:
            docs.append({"symbol": y, "basis": data["basis"], "source": data["source"], "note": data.get("note"),
                         "latest_filing": data.get("latest_filing"), "next_results": nxt, "errors": errors, **result})
        else:
            print("\n".join(render(sym, names.get(y), data, result, nxt, today)))
            for e in errors:
                print("  note: %s" % e)
            print()
    if a.metrics and rows:
        doc = im.read_json(a.metrics, "metrics", required=False, default={}) or {}
        doc.setdefault("rows", {}).update(rows)
        doc["updated_at"] = im.iso(im.utc_now())
        doc["note"] = "Rupees crore. Filed numbers from NSE; EBITDA is derived. Not advice."
        im.write_json(a.metrics, doc)
    if a.json:
        print(json.dumps(docs, indent=2, ensure_ascii=False))
    elif rows:
        print("Numbers as filed with NSE. This is what changed, not whether to buy or sell.")
    return code


if __name__ == "__main__":
    sys.exit(main())
