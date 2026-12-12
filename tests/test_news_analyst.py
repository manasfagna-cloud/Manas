import json
import os

from helpers import ToolCase, synth
import synth_filings as sf

NEWS_NOW = "2026-12-11 09:00"


class News(ToolCase):
    tool = "news"

    def setUp(self):
        super().setUp()
        sf.write_news_fixtures("fx")
        rows = synth.demo_history(upto_slot=20)
        self.put("fx/DEMO.NS.json", synth.chart_doc("DEMO.NS", rows))

    def run_news(self, *extra):
        return self.run_tool("--tickers", "DEMO", "--offline", "fx", "--now", NEWS_NOW, "--state", "s.json", *extra)

    def test_filings_headlines_and_upcoming(self):
        code, out = self.run_news()
        self.assertEqual(code, 0, out)
        self.assertIn("! 2026-12-11 08:15 IST", out)                 # board outcome: important
        self.assertIn("Outcome of Board Meeting", out)
        self.assertIn("RESULTS", out)
        self.assertIn("EX-DATE", out)
        self.assertIn("Interim Dividend", out)
        self.assertNotIn("01-Jul-2026", out)
        self.assertNotIn("Old update", out)                          # outside the 48-hour window
        self.assertEqual(out.count("shares jump after buyback"), 1)  # Yahoo and Google: one story
        self.assertIn("tags: analyst", out)
        self.assertIn("MOVING", out)

    def test_seen_items_show_once(self):
        self.run_news()
        code, out = self.run_news("--no-filings", "--no-moves")
        self.assertEqual(code, 1, out)
        self.assertIn("Nothing new.", out)
        code, out = self.run_news("--no-filings", "--no-moves", "--all")
        self.assertIn("buyback", out)

    def test_json_and_failures_are_notes(self):
        os.remove("fx/google-DEMO.xml")
        code, out = self.run_news("--json", "--dry-run")
        doc = json.loads(out)
        self.assertTrue(any("Google News" in e for e in doc["errors"]))
        self.assertTrue(doc["upcoming"])
        self.assertFalse(os.path.exists("s.json"))

    def test_watchlist_from_files(self):
        self.put("trader-india/watchlist.json", {"hits": [{"symbol": "DEMO.NS"}]})
        code, out = self.run_tool("--offline", "fx", "--now", NEWS_NOW, "--state", "s.json", "--no-moves")
        self.assertEqual(code, 0, out)
        self.assertIn("NSE:DEMO", out)

    def test_bse_code_uses_bse(self):
        self.put("fx/bse-500999.json", {"Table": [{"NEWSID": "abc", "CATEGORYNAME": "Result", "CRITICALNEWS": "1",
                                                   "NEWSSUB": "Demo Ltd - 500999 - Financial Results for Q2",
                                                   "DT_TM": "2026-12-11T08:40:00.000", "ATTACHMENTNAME": "x.pdf"}]})
        code, out = self.run_tool("--tickers", "500999", "--offline", "fx", "--now", NEWS_NOW, "--state", "s.json",
                                  "--no-headlines", "--no-moves")
        self.assertEqual(code, 0, out)
        self.assertIn("BSE filing", out)
        self.assertIn("AttachLive/x.pdf", out)


class Analyst(ToolCase):
    tool = "analyst"

    def setUp(self):
        super().setUp()
        sf.write_analyst_fixtures("fx")

    def facts(self, *extra):
        return self.run_tool("DEMO", "--offline", "fx", "--now", "2026-01-10 10:00", *extra)

    def test_quarters_from_xbrl(self):
        code, out = self.facts("--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)[0]
        self.assertEqual(doc["basis"], "consolidated")
        last = doc["quarters"][-1]
        self.assertEqual(last["label"], "Q3 FY26")
        self.assertAlmostEqual(last["revenue"], 10900.0)            # crore, from rupees in the XBRL
        self.assertAlmostEqual(last["profit"], 2100.0)              # the owners' share, not total profit
        self.assertAlmostEqual(last["revenue_yoy"], 100 * (10900 / 9400 - 1), places=3)
        self.assertAlmostEqual(last["ebitda"], 2800 + 124 - 900 + 440)
        self.assertEqual(len(doc["quarters"]), 6)
        self.assertIsNotNone(doc["ttm"])
        self.assertTrue(any("other income" in f for f in last["flags"]))
        self.assertEqual(doc["next_results"]["date"], "2026-01-16")

    def test_segment_and_ytd_columns_are_ignored(self):
        doc = json.loads(self.facts("--json")[1])[0]
        self.assertTrue(all(q["revenue"] < 20000 for q in doc["quarters"]))

    def test_text_report(self):
        code, out = self.facts()
        self.assertEqual(code, 0, out)
        self.assertIn("Q3 FY26", out)
        self.assertIn("10,900", out)
        self.assertIn("NEXT RESULTS: board meeting on 2026-01-16", out)
        self.assertIn("not whether to buy or sell", out)

    def test_comparison_fallback_says_basis_unknown(self):
        os.remove("fx/integrated-DEMO.json")
        code, out = self.facts("--json")
        self.assertEqual(code, 0, out)
        doc = json.loads(out)[0]
        self.assertEqual(doc["source"], "NSE results comparison")
        self.assertIn("does not say", doc["note"])
        self.assertAlmostEqual(doc["quarters"][-1]["revenue"], 10900.0)

    def test_standalone_basis(self):
        doc = json.loads(self.facts("--basis", "standalone", "--json")[1])[0]
        self.assertEqual(doc["basis"], "standalone")

    def test_metrics_file(self):
        code, out = self.facts("--metrics", "m.json")
        self.assertEqual(code, 0, out)
        row = self.get("m.json")["rows"]["DEMO.NS"]
        self.assertEqual(row["quarter"], "Q3 FY26")
        self.assertEqual(row["next_results"], "2026-01-16")

    def test_bse_symbol_refused(self):
        code, out = self.run_tool("BSE:500325", "--offline", "fx")
        self.assertEqual(code, 1)

    def test_fiscal_labels(self):
        import datetime
        self.assertEqual(self.mod.fiscal_label(datetime.date(2026, 6, 30)), "Q1 FY27")
        self.assertEqual(self.mod.fiscal_label(datetime.date(2026, 3, 31)), "Q4 FY26")
        self.assertEqual(self.mod.quarter_end(datetime.date(2025, 7, 1)), datetime.date(2025, 6, 30))
