"""Synthetic NSE / Yahoo / Google answers for the india-news and india-analyst tests. The
SHAPES follow real responses (field names from NSE's and BSE's own JSON, as recorded by the
open-source NseIndiaApi / BseIndiaApi clients); every company, number and headline here is
MADE UP. DEMO is not a real company."""

import datetime
import json
import os

QUARTERS = [  # quarter end, revenue, other income, expenses, finance, depreciation, pbt, tax, profit, eps (crore / Rs)
    ("2024-09-30", 9000.0, 150.0, 7600.0, 120.0, 400.0, 1550.0, 390.0, 1160.0, 11.60),
    ("2024-12-31", 9400.0, 160.0, 7900.0, 125.0, 410.0, 1660.0, 415.0, 1245.0, 12.45),
    ("2025-03-31", 9900.0, 140.0, 8350.0, 130.0, 420.0, 1690.0, 420.0, 1270.0, 12.70),
    ("2025-06-30", 9800.0, 170.0, 8200.0, 128.0, 425.0, 1770.0, 445.0, 1325.0, 13.25),
    ("2025-09-30", 10200.0, 180.0, 8500.0, 126.0, 430.0, 1880.0, 470.0, 1410.0, 14.10),
    ("2025-12-31", 10900.0, 900.0, 9000.0, 124.0, 440.0, 2800.0, 700.0, 2100.0, 21.00),
]


def _q(end):
    e = datetime.date.fromisoformat(end)
    m = e.month - 2
    s = datetime.date(e.year if m > 0 else e.year - 1, m if m > 0 else m + 12, 1)
    return s.isoformat(), end


def xbrl(current_index, prefix="in-capmkt", ns="http://www.sebi.gov.in/xbrl/2025-01-31", basis="Consolidated"):
    """One results filing: the quarter, the one before and the same quarter a year earlier
    (when there is one), a year-to-date column and a segment column that must be ignored."""
    cols = {"OneD": current_index, "TwoD": current_index - 1, "ThreeD": current_index - 4}
    ctx, facts = [], []
    for cid, idx in cols.items():
        if idx < 0:
            continue
        s, e = _q(QUARTERS[idx][0])
        ctx.append('<xbrli:context id="%s"><xbrli:entity><xbrli:identifier scheme="x">INE000D01010</xbrli:identifier>'
                   '</xbrli:entity><xbrli:period><xbrli:startDate>%s</xbrli:startDate><xbrli:endDate>%s</xbrli:endDate>'
                   '</xbrli:period></xbrli:context>' % (cid, s, e))
        _, rev, oth, exp, fin, dep, pbt, tax, profit, eps = QUARTERS[idx]
        for name, v in (("RevenueFromOperations", rev), ("OtherIncome", oth), ("Income", rev + oth), ("Expenses", exp),
                        ("FinanceCosts", fin), ("DepreciationDepletionAndAmortisationExpense", dep),
                        ("ProfitBeforeTax", pbt), ("TaxExpense", tax), ("ProfitLossForPeriod", profit + 30),
                        ("ProfitOrLossAttributableToOwnersOfParent", profit)):
            facts.append('<%s:%s contextRef="%s" unitRef="INR" decimals="-5">%d</%s:%s>'
                         % (prefix, name, cid, round(v * 1e7), prefix, name))
        facts.append('<%s:DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations contextRef="%s" '
                     'unitRef="INRPerShare" decimals="2">%.2f</%s:DilutedEarningsLossPerShareFromContinuingAndDiscontinuedOperations>'
                     % (prefix, cid, eps, prefix))
    s, e = _q(QUARTERS[current_index][0])
    ctx.append('<xbrli:context id="FourD"><xbrli:entity><xbrli:identifier scheme="x">INE000D01010</xbrli:identifier>'
               '</xbrli:entity><xbrli:period><xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>%s</xbrli:endDate>'
               '</xbrli:period></xbrli:context>' % e)
    facts.append('<%s:RevenueFromOperations contextRef="FourD" unitRef="INR" decimals="-5">999999990000000</%s:RevenueFromOperations>'
                 % (prefix, prefix))
    ctx.append('<xbrli:context id="OneD_Seg1"><xbrli:entity><xbrli:identifier scheme="x">INE000D01010</xbrli:identifier>'
               '<xbrli:segment><xbrldi:explicitMember dimension="x:Seg">x:Retail</xbrldi:explicitMember></xbrli:segment>'
               '</xbrli:entity><xbrli:period><xbrli:startDate>%s</xbrli:startDate><xbrli:endDate>%s</xbrli:endDate>'
               '</xbrli:period></xbrli:context>' % (s, e))
    facts.append('<%s:RevenueFromOperations contextRef="OneD_Seg1" unitRef="INR" decimals="-5">1</%s:RevenueFromOperations>'
                 % (prefix, prefix))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!-- SYNTHETIC test filing, not a real company -->\n'
            '<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" '
            'xmlns:%s="%s">%s%s<%s:NatureOfReportStandaloneConsolidated contextRef="OneD">%s'
            '</%s:NatureOfReportStandaloneConsolidated></xbrli:xbrl>'
            % (prefix, ns, "".join(ctx), "".join(facts), prefix, basis, prefix))


def write_analyst_fixtures(folder, with_board=True):
    os.makedirs(folder, exist_ok=True)
    rows = []
    for idx in (5, 4, 3):
        end = datetime.date.fromisoformat(QUARTERS[idx][0])
        for basis in ("Consolidated", "Non-Consolidated"):
            name = "INTEGRATED_DEMO_%s_%s.xml" % (end.strftime("%Y%m%d"), basis[:3].upper())
            with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
                fh.write(xbrl(idx, basis=basis))
            rows.append({"symbol": "DEMO", "cmName": "Demo Industries Limited", "qe_Date": end.strftime("%d-%b-%Y"),
                         "consolidated": basis, "audited": "Un-Audited" if idx != 3 else "Audited",
                         "broadcast_Date": (end + datetime.timedelta(days=40)).strftime("%d-%b-%Y 18:30:00"),
                         "revised_Date": None, "type": "Integrated Filing- Financials", "type_Sub": "Original",
                         "xbrl": "https://nsearchives.nseindia.com/corporate/xbrl/" + name,
                         "pdf_attach": "https://nsearchives.nseindia.com/corporate/DEMO_results.pdf"})
    with open(os.path.join(folder, "integrated-DEMO.json"), "w") as fh:
        json.dump({"data": rows, "size": 20, "page": 1, "totalCount": len(rows)}, fh)
    with open(os.path.join(folder, "results-DEMO.json"), "w") as fh:
        json.dump([], fh)
    board = [{"bm_symbol": "DEMO", "bm_date": "16-Jan-2026", "bm_desc": "Board Meeting Intimation",
              "bm_purpose": "Demo Industries Limited has informed the Exchange about Board Meeting to be held on "
                            "16-Jan-2026 to consider and approve the Quarterly Unaudited Financial results for the "
                            "period ended December 2025.", "bm_timestamp": "05-Jan-2026 17:00:00",
              "attachment": ""}] if with_board else []
    with open(os.path.join(folder, "board-DEMO.json"), "w") as fh:
        json.dump(board, fh)
    cmp_rows = []
    for end, rev, oth, exp, fin, dep, pbt, tax, profit, eps in QUARTERS[1:]:
        s, e = _q(end)
        lakh = lambda v: str(round(v * 100))  # noqa: E731  crore -> lakh, as NSE sends it
        cmp_rows.append({"re_from_dt": datetime.date.fromisoformat(s).strftime("%d-%b-%Y").upper(),
                         "re_to_dt": datetime.date.fromisoformat(e).strftime("%d-%b-%Y").upper(),
                         "re_net_sale": lakh(rev), "re_oth_inc_new": lakh(oth), "re_total_inc": lakh(rev + oth),
                         "re_oth_tot_exp": lakh(exp), "re_int_new": lakh(fin), "re_depr_und_exp": lakh(dep),
                         "re_pro_loss_bef_tax": lakh(pbt), "re_tax": lakh(tax), "re_net_profit": lakh(profit),
                         "re_dilut_eps_for_cont_dic_opr": "%.2f" % eps, "re_res_type": "U"})
    with open(os.path.join(folder, "comparison-DEMO.json"), "w") as fh:
        json.dump({"resCmpData": list(reversed(cmp_rows)), "bankNonBnking": "N"}, fh)


def rss(items):
    body = "".join("<item><title>%s</title><link>%s</link><guid>%s</guid><pubDate>%s</pubDate>"
                   "<description>%s</description>%s</item>"
                   % (t, link, link, date, desc, ("<source url=\"x\">%s</source>" % src) if src else "")
                   for t, link, date, desc, src in items)
    return '<?xml version="1.0"?><rss version="2.0"><channel><title>SYNTHETIC</title>%s</channel></rss>' % body


def write_news_fixtures(folder):
    """DEMO on Friday 2026-12-11 (synthetic). Filings and headlines around 08:00 to 09:00 IST."""
    os.makedirs(folder, exist_ok=True)
    ann = [
        {"symbol": "DEMO", "desc": "Outcome of Board Meeting", "dt": "11122026081500",
         "attchmntFile": "https://nsearchives.nseindia.com/corporate/DEMO_11122026081500_outcome.pdf",
         "sm_name": "Demo Industries Limited", "an_dt": "11-Dec-2026 08:15:00", "sort_date": "2026-12-11 08:15:00",
         "seq_id": "900001", "attchmntText": "Demo Industries Limited has informed the Exchange that the Board approved "
                                             "a buyback of equity shares."},
        {"symbol": "DEMO", "desc": "Credit Rating", "dt": "10122026190000",
         "attchmntFile": "https://nsearchives.nseindia.com/corporate/DEMO_rating.pdf",
         "sm_name": "Demo Industries Limited", "an_dt": "10-Dec-2026 19:00:00", "seq_id": "900000",
         "attchmntText": "Demo Industries Limited has informed the Exchange regarding Credit Rating."},
        {"symbol": "DEMO", "desc": "Updates", "dt": "01122026100000", "attchmntFile": "", "an_dt": "01-Dec-2026 10:00:00",
         "seq_id": "899000", "attchmntText": "Old update outside the window."},
    ]
    with open(os.path.join(folder, "nse-ann-DEMO.json"), "w") as fh:
        json.dump(ann, fh)
    with open(os.path.join(folder, "nse-board-DEMO.json"), "w") as fh:
        json.dump([{"bm_symbol": "DEMO", "bm_date": "14-Dec-2026", "bm_desc": "Board Meeting Intimation",
                    "bm_purpose": "to consider and approve the Quarterly Unaudited Financial results",
                    "attachment": ""}], fh)
    with open(os.path.join(folder, "nse-actions-DEMO.json"), "w") as fh:
        json.dump([{"symbol": "DEMO", "series": "EQ", "subject": "Interim Dividend - Rs 5 Per Share",
                    "exDate": "18-Dec-2026", "recDate": "18-Dec-2026"},
                   {"symbol": "DEMO", "subject": "Dividend - Rs 2 Per Share", "exDate": "01-Jul-2026"}], fh)
    with open(os.path.join(folder, "yahoo-DEMO.xml"), "w") as fh:
        fh.write(rss([("Demo Industries shares jump after buyback announcement", "https://example.com/demo-buyback",
                       "Fri, 11 Dec 2026 03:00:00 GMT", "The board approved a buyback.", "")]))
    with open(os.path.join(folder, "google-DEMO.xml"), "w") as fh:
        fh.write(rss([("Demo Industries shares jump after buyback announcement - Example Times",
                       "https://example.com/demo-buyback", "Fri, 11 Dec 2026 03:00:00 GMT", "", "Example Times"),
                      ("Brokerage upgrades Demo Industries, raises target price - Example Wire",
                       "https://example.com/demo-upgrade", "Fri, 11 Dec 2026 02:30:00 GMT", "", "Example Wire")]))
