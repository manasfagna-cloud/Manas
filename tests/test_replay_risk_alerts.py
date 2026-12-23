import json
import os

from helpers import ToolCase, load

NOW = "2026-12-11 09:46"


def make_plan(case, target="2R"):
    case.demo_chart(upto_slot=20)
    code, out = case.run_tool("check", "DEMO", "--offline", "DEMO.NS.json", "--now", NOW, "--write", "e.json",
                              mod=load("entry"))
    case.assertEqual(code, 0, out)
    code, out = case.run_tool("plan", "--from", "e.json", "--target", target, "--write", "plan.json", "--now", NOW,
                              mod=load("exit"))
    case.assertEqual(code, 0, out)
    return case.get("plan.json")


class Replay(ToolCase):
    tool = "replay"

    def test_closing_auction_days_count_as_whole(self):
        bar = lambda i: {"slot": i, "o": 1.0, "h": 2.0, "l": 0.5, "c": 1.5}
        early = {i: bar(i) for i in range(72)}
        gap = {i: bar(i) for i in range(72) if i != 30}
        full, short = self.mod.full_sessions(
            {"2026-07-01": early, "2026-09-01": early, "2026-09-02": gap}, "2026-12-22")
        self.assertEqual([d for d, _ in full], ["2026-09-01"])
        self.assertEqual(len(short), 2)
        self.assertEqual((full[0][1][74]["h"], full[0][1][74]["l"]), (1.5, 1.5))

    def setUp(self):
        super().setUp()
        make_plan(self, "1R")
        self.demo_chart(name="DEMO.NS-60d5m.json")

    def test_run_is_reproducible(self):
        args = ("run", "--plan", "plan.json", "--offline", "DEMO.NS-60d5m.json", "--until", "15:10",
                "--replays", "2000", "--now", NOW, "--json")
        c1, o1 = self.run_tool(*args)
        c2, o2 = self.run_tool(*args)
        self.assertEqual(c1, 0, o1)
        self.assertEqual(o1, o2)
        doc = json.loads(o1)
        text = json.dumps(doc)
        self.assertIn("verdict", text)

    def test_text_report_and_chart(self):
        code, out = self.run_tool("run", "--plan", "plan.json", "--offline", "DEMO.NS-60d5m.json", "--until",
                                  "15:10", "--replays", "1000", "--now", NOW, "--write", "r.json")
        self.assertEqual(code, 0, out)
        self.assertIn("NSE:DEMO", out)
        self.assertIn("₹", out)
        self.assertTrue(os.path.exists("r.json"))
        code, out = self.run_tool("chart", "--from", "r.json")
        self.assertEqual(code, 0, out)


class Risk(ToolCase):
    tool = "risk"

    def setUp(self):
        super().setUp()
        make_plan(self, "2R")
        with open(os.path.join(os.path.dirname(self.mod.__file__), "config.example.json")) as fh:
            cfg = json.load(fh)
        self.put("config.json", cfg)
        self.base = ("--config", "config.json", "--prices", "none.json", "--portfolio", "none.json")

    def size(self, *extra, now=NOW):
        return self.run_tool("size", *self.base, "--plan", "plan.json", "--out", "ticket.json", "--now", now, *extra)

    def check(self, now=NOW, journal="j.json"):
        return self.run_tool("check", *self.base, "--ticket", "ticket.json", "--journal", journal, "--out", "risk.json",
                             "--now", now)

    def test_size_respects_max_loss_with_charges(self):
        code, out = self.size()
        self.assertEqual(code, 0, out)
        t = self.get("ticket.json")
        self.assertEqual(t["qty"], 78)
        self.assertLessEqual(t["max_loss"], 1000)
        self.assertGreater(t["charges_at_stop"], 0)
        self.assertIn("Nothing here sends an order", t["note"])

    def test_charges_can_kill_a_1r_trade(self):
        p = self.get("plan.json")
        p["target"] = 1276.4
        self.put("plan.json", p)
        code, out = self.size()
        self.assertEqual(code, 1)
        self.assertIn("reward:risk after charges", out)

    def test_tight_loss_limit_decides(self):
        cfg = self.get("config.json")
        cfg["max_loss_per_trade_inr"] = 300
        self.put("config.json", cfg)
        code, out = self.size()
        self.assertEqual(code, 0, out)
        t = self.get("ticket.json")
        self.assertEqual(t["decided_by"], "loss")
        self.assertLessEqual(t["max_loss"], 300)

    def test_fresh_price_raises_the_entry(self):
        self.put("p.json", {"as_of": "2026-12-11T04:16:00Z", "prices": {"DEMO.NS": 1270.0}})
        code, out = self.run_tool("size", "--config", "config.json", "--portfolio", "none.json", "--prices", "p.json",
                                  "--plan", "plan.json", "--no-write", "--now", NOW)
        self.assertEqual(code, 0, out)
        self.assertIn("sized from 1,270.00", out)

    def test_stale_price_is_ignored(self):
        self.put("p.json", {"as_of": "2026-12-11T03:00:00Z", "prices": {"DEMO.NS": 1270.0}})
        code, out = self.run_tool("size", "--config", "config.json", "--portfolio", "none.json", "--prices", "p.json",
                                  "--plan", "plan.json", "--no-write", "--now", NOW)
        self.assertIn("older than 15 minutes", out)

    def test_blocked_and_old_plan(self):
        cfg = self.get("config.json")
        cfg["blocked"] = ["NSE:DEMO"]
        self.put("config.json", cfg)
        self.assertEqual(self.size()[0], 1)
        cfg["blocked"] = []
        self.put("config.json", cfg)
        code, out = self.size(now="2026-12-14 09:46")
        self.assertEqual(code, 1)
        self.assertIn("not today", out)

    def test_check_pass_and_window_block(self):
        self.size()
        code, out = self.check()
        self.assertEqual(code, 0, out)
        self.assertIn("PASS", out)
        code, out = self.check(now="2026-12-11 15:05")
        self.assertEqual(code, 1)
        self.assertIn("no new entries after 15:00", out)
        code, out = self.check(now="2026-12-11 09:20")
        self.assertIn("no new entries before 09:30", out)

    def test_check_blocks_off_tick_stop_and_holiday(self):
        self.size()
        t = self.get("ticket.json")
        t["stop"] = 1256.23
        self.put("ticket.json", t)
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("tick grid", out)
        t["stop"], t["date"] = 1256.2, "2026-12-25"
        self.put("ticket.json", t)
        code, out = self.check(now="2026-12-25 10:00")
        self.assertIn("Christmas", out)

    def test_check_blocks_short_and_no_stop(self):
        self.size()
        t = self.get("ticket.json")
        t["side"] = "sell"
        t.pop("stop")
        self.put("ticket.json", t)
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("short", out)
        self.assertIn("no stop", out)

    def test_journal_feeds_daily_limits(self):
        self.size()
        self.check()
        jargs = ("--config", "config.json", "--journal", "j.json")
        code, out = self.run_tool("journal", "add", *jargs, "--ticket", "ticket.json", "--risk-state", "risk.json",
                                  "--fill", "1266.5", "--now", "2026-12-11 09:47")
        self.assertEqual(code, 0, out)
        code, out = self.check(now="2026-12-11 09:48")
        self.assertEqual(code, 1)
        self.assertIn("duplicate", out)
        code, out = self.run_tool("journal", "close", "DEMO", "--exit", "1256.2", *jargs, "--now", "2026-12-11 10:30")
        self.assertEqual(code, 0, out)
        j = self.get("j.json")["trades"][0]
        self.assertLess(j["net_result"], 0)
        self.assertLess(j["r"], -1.0)                  # charges make a stop-out worse than -1R
        # two more losses of that size would cross the 3,000 daily limit
        cfg = self.get("config.json")
        cfg["max_daily_loss_inr"] = 1500
        self.put("config.json", cfg)
        code, out = self.check(now="2026-12-11 10:31")
        self.assertEqual(code, 1)
        self.assertIn("daily loss", out)
        cfg["max_daily_loss_inr"], cfg["max_trades_per_day"] = 3000, 1
        self.put("config.json", cfg)
        code, out = self.check(now="2026-12-11 10:31")
        self.assertIn("1 a day", out)

    def test_config_required(self):
        code, out = self.run_tool("size", "--config", "missing.json", "--plan", "plan.json", "--now", NOW)
        self.assertEqual(code, 1)
        self.assertIn("Ask the user", out)

    def test_capital_from_chat_without_a_config(self):
        code, out = self.run_tool("size", "--config", "missing.json", "--prices", "none.json", "--portfolio",
                                  "none.json", "--plan", "plan.json", "--no-write", "--now", NOW,
                                  "--capital", "2 lakh", "--max-loss", "Rs 1,000")
        self.assertEqual(code, 0, out)
        self.assertIn("Your limits: capital ₹2,00,000; max loss a trade ₹1,000", out)
        self.assertIn("Pack defaults", out)
        self.assertFalse(os.path.exists("missing.json"))

    def test_chat_limit_beats_config_for_one_run(self):
        code, out = self.size("--max-loss", "300")
        self.assertEqual(code, 0, out)
        t = self.get("ticket.json")
        self.assertEqual(t["decided_by"], "loss")
        self.assertLessEqual(t["max_loss"], 300)
        self.assertEqual(self.get("config.json")["max_loss_per_trade_inr"], 1000)

    def test_limits_saves_and_reuses(self):
        code, out = self.run_tool("limits", "--config", "new.json", "--capital", "1.5L", "--max-loss", "₹500",
                                  "--max-trades", "2", "--block", "tcs", "--flat-by", "15:05")
        self.assertEqual(code, 0, out)
        doc = self.get("new.json")
        self.assertEqual(doc["capital_inr"], 150000)
        self.assertEqual(doc["max_loss_per_trade_inr"], 500)
        self.assertEqual(doc["max_trades_per_day"], 2)
        self.assertEqual(doc["flat_by"], "15:05")
        self.assertEqual(doc["blocked"], ["TCS.NS"])
        code, out = self.run_tool("limits", "--config", "new.json", "--block", "INFY")
        self.assertEqual(self.get("new.json")["blocked"], ["TCS.NS", "INFY.NS"])
        self.assertEqual(self.get("new.json")["capital_inr"], 150000)
        code, out = self.run_tool("size", "--config", "new.json", "--prices", "none.json", "--portfolio", "none.json",
                                  "--plan", "plan.json", "--no-write", "--now", NOW)
        self.assertEqual(code, 0, out)
        self.assertIn("max loss a trade ₹500", out)

    def test_limits_with_nothing_set_asks(self):
        code, out = self.run_tool("limits", "--config", "none-yet.json")
        self.assertEqual(code, 0, out)
        self.assertIn("No capital set yet", out)
        self.assertFalse(os.path.exists("none-yet.json"))

    def test_amounts_in_indian_words(self):
        pm = self.mod.parse_money
        for text, want in [("200000", 2e5), ("2,00,000", 2e5), ("2 lakh", 2e5), ("2L", 2e5), ("2 lakhs", 2e5),
                           ("1.5 crore", 1.5e7), ("1.5cr", 1.5e7), ("50k", 5e4), ("Rs 1,000", 1e3),
                           ("₹1,000", 1e3), ("INR 5000", 5e3)]:
            self.assertEqual(pm(text), want, text)
        for bad in ("2 bananas", "", "lakh", "-5"):
            with self.assertRaises(self.mod.RiskError):
                pm(bad)

    def test_nonsense_limits_refused(self):
        code, out = self.size("--max-loss", "5 lakh")
        self.assertEqual(code, 1)
        self.assertIn("not below capital", out)
        code, out = self.size("--max-daily-loss", "500")
        self.assertEqual(code, 1)
        self.assertIn("no trade could pass", out)


class Alerts(ToolCase):
    tool = "alerts"

    def setUp(self):
        super().setUp()
        make_plan(self, "1R")
        os.makedirs("fx")
        self.demo_chart(upto_slot=20, name="fx/DEMO.NS.json")
        self.files = ("--rules", "r.json", "--state", "s.json")

    def check(self, now):
        return self.run_tool("check", "--offline", "fx", *self.files, "--prices-out", "p.json", "--now", now)

    def test_clock(self):
        self.assertEqual(self.run_tool("clock", "--now", NOW)[0], 0)
        code, out = self.run_tool("clock", "--now", "2026-12-25 11:00")
        self.assertEqual(code, 1)
        self.assertIn("Christmas", out)
        self.assertIn("2026-12-28 09:15", out)
        code, out = self.run_tool("clock", "--now", "2026-12-11 09:05")
        self.assertIn("pre-open", out)

    def test_plan_alerts_ring_once(self):
        code, out = self.run_tool("add", "--from-plan", "--plan", "plan.json", *self.files)
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.get("r.json")["rules"]), 3)
        code, out = self.check("2026-12-11 11:00")           # DEMO is at 1,275.82: under the 1,276.40 target
        self.assertEqual(code, 1, out)
        code, out = self.check("2026-12-11 15:12")
        self.assertEqual(code, 0, out)
        self.assertIn("Flat by", out)
        self.assertIn("broker's app", out)
        self.assertEqual(self.check("2026-12-11 15:14")[0], 1)
        self.assertIn("DEMO.NS", self.get("p.json")["prices"])

    def test_level_and_pct_alerts(self):
        self.run_tool("add", "--symbol", "DEMO", "--above", "1270", *self.files)
        self.run_tool("add", "--symbol", "NSE:DEMO", "--pct", "50", *self.files)
        code, out = self.check("2026-12-11 11:00")
        self.assertEqual(code, 0, out)
        self.assertIn("at or above your alert level ₹1,270.00", out)
        self.assertNotIn("moved", out)

    def test_old_plan_rules_do_not_ring_another_day(self):
        self.run_tool("add", "--from-plan", "--plan", "plan.json", *self.files)
        code, out = self.check("2026-12-14 15:12")
        self.assertEqual(code, 1, out)

    def test_bad_rule(self):
        code, out = self.run_tool("add", "--at", "25:00", *self.files)
        self.assertEqual(code, 1)

    def test_no_order_language(self):
        with open(self.mod.__file__, encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotIn("flatten", src)
        self.assertNotIn("ticket.py", src)
