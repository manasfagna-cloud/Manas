import datetime
import os

from helpers import ToolCase, load, synth

DAY = datetime.date(2026, 12, 11)


class Scanner(ToolCase):
    tool = "scan"

    def test_orb_finds_the_scripted_breakout(self):
        os.makedirs("fx")
        self.demo_chart(upto_slot=20, name="fx/DEMO.NS.json")
        rows = synth.demo_history(symbol="FLAT.NS", seed=3, script={k: (1252, 1253, 1251, 1252) for k in range(30)},
                                  upto_slot=20)
        self.put("fx/FLAT.NS.json", synth.chart_doc("FLAT.NS", rows))
        code, out = self.run_tool("orb", "--offline", "fx", "--now", "2026-12-11 10:00", "--min-value", "0",
                                  "--out", "w.json", "--pause", "0")
        self.assertEqual(code, 0, out)
        self.assertIn("NSE:DEMO", out)
        self.assertIn("9:45 AM", out)
        self.assertIn("1,266.30", out)
        hits = self.get("w.json")
        self.assertTrue(any("DEMO" in str(h) for h in hits.get("hits", hits.get("symbols", [hits]))))

    def test_orb_too_early(self):
        os.makedirs("fx")
        self.demo_chart(upto_slot=20, name="fx/DEMO.NS.json")
        code, out = self.run_tool("orb", "--offline", "fx", "--now", "2026-12-11 09:32", "--no-write")
        self.assertEqual(code, 1, out)

    def test_daily_breakout_and_oversold(self):
        os.makedirs("fx")
        up = [100 + 0.1 * i for i in range(59)] + [112.0]
        down = [200 * (0.985 ** i) for i in range(60)]
        self.put("fx/BRK.NS.json", synth.daily_doc("BRK.NS", up, DAY, volume=800000))
        self.put("fx/DROP.NS.json", synth.daily_doc("DROP.NS", down, DAY, volume=800000))
        code, out = self.run_tool("daily", "--offline", "fx", "--now", "2026-12-11 16:00", "--no-write")
        self.assertEqual(code, 0, out)
        self.assertIn("20-day closing-high breakout", out)
        self.assertIn("NSE:BRK", out)
        self.assertIn("oversold (RSI under 30)", out)
        self.assertIn("offline file", out)

    def test_universe_from_index_csv(self):
        with open("n50.csv", "w") as fh:
            fh.write("Company Name,Industry,Symbol,Series,ISIN Code\n"
                     "Reliance Industries Ltd.,Oil,RELIANCE,EQ,INE002A01018\n"
                     "Mahindra & Mahindra Ltd.,Auto,M&M,EQ,INE101A01026\n"
                     "Some Trade For Trade Ltd.,Misc,TFT,BE,INE000000000\n")
        code, out = self.run_tool("universe", "--offline", "n50.csv", "--out", "u.txt")
        self.assertEqual(code, 0, out)
        with open("u.txt", encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("RELIANCE.NS", text)
        self.assertIn("M&M.NS", text)
        self.assertNotIn("TFT", text)


class Entry(ToolCase):
    tool = "entry"

    def setUp(self):
        super().setUp()
        self.demo_chart(upto_slot=20)

    def check(self, now, *extra):
        return self.run_tool("check", "DEMO", "--offline", "DEMO.NS.json", "--now", now, *extra)

    def test_wick_is_not_a_trigger(self):
        code, out = self.check("2026-12-11 09:42")
        self.assertEqual(code, 1, out)
        self.assertIn("WAITING", out.upper())

    def test_close_above_triggers_at_bar_close(self):
        code, out = self.check("2026-12-11 09:46", "--write", "e.json")
        self.assertEqual(code, 0, out)
        self.assertIn("9:45 AM", out)
        e = self.get("e.json")
        self.assertEqual(e["symbol"], "DEMO.NS")
        self.assertAlmostEqual(e["entry"] if "entry" in e else e["price"], 1266.30)

    def test_holiday_is_no_data(self):
        code, out = self.check("2026-12-25 10:00")
        self.assertEqual(code, 1, out)

    def test_watch_on_sim_clock(self):
        code, out = self.run_tool("watch", "DEMO", "--offline", "DEMO.NS.json", "--now", "2026-12-11 09:10",
                                  "--out", "e.json")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists("e.json"))


class Exit(ToolCase):
    tool = "exit"

    def setUp(self):
        super().setUp()
        self.demo_chart(upto_slot=20)
        code, out = self.run_tool("check", "DEMO", "--offline", "DEMO.NS.json", "--now", "2026-12-11 09:46",
                                  "--write", "e.json", mod=load("entry"))
        self.assertEqual(code, 0, out)

    def test_or_mid_stop_and_1r_target(self):
        code, out = self.run_tool("plan", "--from", "e.json", "--target", "1R", "--write", "plan.json",
                                  "--now", "2026-12-11 09:46")
        self.assertEqual(code, 0, out)
        p = self.get("plan.json")
        self.assertEqual(p["stop"], 1256.2)
        self.assertEqual(p["target"], 1276.4)
        self.assertEqual(p["flat_by"], "15:10")
        self.assertAlmostEqual(p["risk_per_share"], 10.1)

    def test_off_tick_price_stop_is_refused(self):
        code, out = self.run_tool("plan", "--from", "e.json", "--stop", "price:1260.33", "--now", "2026-12-11 09:46")
        self.assertEqual(code, 1, out)
        self.assertIn("1,260.30", out)

    def test_stop_above_entry_is_refused(self):
        code, out = self.run_tool("plan", "--from", "e.json", "--stop", "price:1270.00", "--now", "2026-12-11 09:46")
        self.assertEqual(code, 1, out)

    def test_short_is_refused(self):
        code, out = self.run_tool("plan", "--symbol", "DEMO", "--entry", "1266.3", "--or-high", "1262.4",
                                  "--or-low", "1250", "--side", "sell", "--now", "2026-12-11 09:46")
        self.assertEqual(code, 1, out)
