import datetime
import unittest

from helpers import ToolCase, synth

DAY = datetime.date(2026, 12, 22)
OPT = "NIFTY261229P25200"


PLAN = ("--path", "up in steps", "--prove-by", "15:05")


def at(h, m, s=0):
    return datetime.datetime.combine(DAY, datetime.time(h, m, s))


def bars(start, rows):
    t0 = synth.im.ts_of(synth.im.ist_to_utc(start))
    return [(t0 + 60 * i,) + tuple(r) for i, r in enumerate(rows)]


class Paper(ToolCase):
    tool = "paper"

    def setUp(self):
        super().setUp()
        self.feed = []
        self.mod.bars_for = lambda tr: self.feed

    def go(self, now, *argv):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = self.mod.main(["--dir", self.dir] + list(argv), now=now)
        return code, out.getvalue()

    def buy(self, now, sym="RELIANCE", price="1000", stop="990", target="1020", *more):
        return self.go(now, "open", sym, "--price", price, "--stop", stop, "--target", target,
                       "--setup", "t", "--why", "test", *PLAN, *more)

    def trades(self):
        return self.get("paper.json")["trades"]

    def test_fill_is_the_next_bar_not_the_typed_price(self):
        self.assertEqual(self.buy(at(10, 0, 30))[0], 0)
        self.assertLessEqual(self.trades()[0]["planned_loss"], 100)
        self.feed = bars(at(10, 0), [(900, 900, 900, 900), (1003, 1004, 1002, 1003), (1003, 1003, 1003, 1003)])
        self.go(at(10, 20), "check")
        t = self.trades()[0]
        self.assertEqual((t["status"], t["entry"]), ("open", 1003.2))

    def test_stop_beats_target_in_one_bar_and_a_gap_fills_at_the_open(self):
        self.buy(at(10, 0, 30))
        self.feed = bars(at(10, 1), [(1000, 1001, 999, 1000), (1000, 1030, 980, 1000), (1000,) * 4])
        self.go(at(10, 20), "check")
        t = self.trades()[0]
        self.assertEqual((t["exit_reason"], t["exit"]), ("stop", 989.8))
        self.buy(at(11, 0, 30))
        self.feed = bars(at(11, 1), [(1000, 1001, 999, 1000), (970, 975, 960, 970), (1000,) * 4])
        self.go(at(11, 20), "check")
        self.assertAlmostEqual(self.trades()[1]["exit"], 969.81)

    def test_target_needs_a_trade_through_and_flat_at_1510(self):
        self.buy(at(14, 59, 30))
        self.feed = bars(at(15, 0), [(1000, 1020, 999, 1000)] + [(1002, 1020, 999, 1002)] * 9 + [(1005, 1050, 900, 1005)] * 2)
        self.go(at(15, 40), "check")
        t = self.trades()[0]
        self.assertEqual((t["exit_reason"], t["exit"]), ("flat by 15:10", 1004.8))

    def test_forming_bar_is_ignored(self):
        self.buy(at(10, 0, 30))
        self.feed = bars(at(10, 1), [(1000, 1000, 900, 950)])
        self.go(at(10, 2), "check")
        self.assertEqual(self.trades()[0]["status"], "waiting")

    def test_armed_trade_waits_for_its_price(self):
        self.go(at(9, 31, 10), "open", "RELIANCE", "--price", "1000", "--stop", "980", "--trigger",
                "--setup", "t", "--why", "w", "--target", "1100", *PLAN)
        self.feed = bars(at(9, 31), [(1010, 1010, 1010, 1010), (995, 1000, 994, 999), (999, 999, 999, 999)])
        self.go(at(9, 50), "check")
        self.assertEqual(self.trades()[0]["status"], "waiting")
        self.feed = self.feed[:2] + bars(at(9, 33), [(999, 1002, 998, 1001), (1050, 1060, 1040, 1055), (1055,) * 4])
        self.go(at(9, 55), "check")
        t = self.trades()[0]
        self.assertEqual((t["status"], t["entry"]), ("open", 1000.2))
        self.go(at(16, 5), "check")
        self.assertEqual(self.trades()[0]["exit_reason"], "last price of the day")

    def test_armed_trade_that_never_triggers_is_cancelled_and_not_counted(self):
        self.go(at(9, 31), "open", "RELIANCE", "--price", "1000", "--stop", "980", "--trigger", "--setup", "t",
                "--why", "w", "--target", "1100", *PLAN)
        self.feed = bars(at(14, 24), [(990, 991, 989, 990), (1001, 1005, 1000, 1001), (1001,) * 4])
        out = self.go(at(14, 45), "check")[1]
        self.assertEqual(self.trades()[0]["status"], "cancelled")
        self.assertIn("from 0 trade(s)", out)

    def test_armed_trade_does_not_chase_a_level_already_passed(self):
        self.go(at(9, 31), "open", "RELIANCE", "--price", "1000", "--stop", "980", "--trigger", "--setup", "t",
                "--why", "w", "--target", "1100", *PLAN)
        self.feed = bars(at(9, 32), [(1005, 1006, 999, 1004), (1004,) * 4])
        self.go(at(9, 50), "check")
        self.assertIn("not chased", self.trades()[0]["exit_reason"])

    def test_armed_trade_stopped_in_its_first_bar(self):
        self.go(at(9, 31), "open", "RELIANCE", "--price", "1000", "--stop", "980", "--trigger", "--setup", "t",
                "--why", "w", "--target", "1100", *PLAN)
        self.feed = bars(at(9, 32), [(970, 1001, 969, 1000), (1000,) * 4])
        self.go(at(9, 50), "check")
        t = self.trades()[0]
        self.assertEqual((t["exit_reason"], t["exit"]), ("stop", 979.8))

    def test_short_stock(self):
        self.assertEqual(self.buy(at(10, 0, 30), "RELIANCE", "1000", "1010", "980", "--short")[0], 0)
        self.feed = bars(at(10, 1), [(1000, 1001, 999, 1000), (990, 991, 979, 980), (980,) * 4])
        self.go(at(10, 20), "check")
        t = self.trades()[0]
        self.assertEqual((t["exit_reason"], t["exit"]), ("target", 980))
        self.assertGreater(t["pnl"], 0)

    def test_option_limits(self):
        self.assertEqual(self.buy(at(10, 0), OPT, "28", "23", "45")[0], 0)
        self.assertEqual(self.trades()[0]["qty"], 65)
        for argv, words in (((OPT.replace("P", "C"), "35", "30", "50"), "hard limit"),
                            (("NIFTY261229C26000", "28", "15", "60"), "one lot would lose"),
                            (("NIFTY261222P25200", "10", "8", "20"), "expires today"),
                            (("^NSEI", "10", "8", "20"), "use an option"),
                            (("NIFTY261229C26000", "10", "12", "5", "--short"), "never sold first")):
            code, out = self.buy(at(10, 1), *argv)
            self.assertEqual(code, 2, out)
            self.assertIn(words, out)
        self.assertEqual(len(self.trades()), 1)

    def test_time_window_and_wrong_side(self):
        self.assertIn("between 09:30", self.buy(at(9, 20))[1])
        self.assertIn("between 09:30", self.buy(at(15, 0))[1])
        self.assertIn("opposite sides", self.buy(at(10, 0), "RELIANCE", "1000", "1010", "1020")[1])
        self.assertIn("closed", self.go(datetime.datetime(2026, 12, 25, 10, 0), "open", "TCS", "--price", "10",
                                        "--stop", "9", "--target", "12", "--setup", "t", "--why", "w", *PLAN)[1])

    def test_no_plan_no_trade(self):
        self.assertIn("1.00 times the risk", self.buy(at(10, 0), "RELIANCE", "1000", "990", "1010")[1])
        self.assertIn("later than now", self.buy(at(10, 0), "TCS", "1000", "990", "1020", "--prove-by", "09:50")[1])
        self.assertIn("how the price should move", self.buy(at(10, 0), "TCS", "1000", "990", "1020", "--path", " ")[1])
        out = self.go(at(10, 0), "open", "TCS", "--price", "1000", "--stop", "990", "--setup", "t", "--why", "w", *PLAN)
        self.assertIn("no plan, no trade", out[1])
        self.assertEqual(self.trades(), [])

    def test_out_when_not_in_profit_by_the_planned_time(self):
        self.buy(at(10, 0, 30), "RELIANCE", "1000", "990", "1020", "--prove-by", "10:03")
        self.feed = bars(at(10, 1), [(1000, 1001, 999, 1000)] * 2 + [(998, 999, 997, 998)] * 3)
        self.go(at(10, 20), "check")
        t = self.trades()[0]
        self.assertEqual((t["exit"], t["exit_reason"]), (997.8, "did not move as planned by 10:03"))

    def test_in_profit_at_the_planned_time_keeps_running(self):
        self.buy(at(10, 0, 30), "RELIANCE", "1000", "990", "1020", "--prove-by", "10:03")
        self.feed = bars(at(10, 1), [(1000, 1001, 999, 1000)] * 2 + [(1005, 1006, 1004, 1005), (998, 999, 997, 998)] * 2)
        self.go(at(10, 20), "check")
        self.assertEqual(self.trades()[0]["status"], "open")

    def _book(self, *pnls):
        self.put("paper.json", {"start_capital": 10000, "trades": [
            {"id": i + 1, "symbol": "TCS.NS", "kind": "stock", "side": "long", "qty": 1, "setup": "t", "cost": 100,
             "decided": at(9, 40).isoformat(), "status": "closed", "entry": 1, "exit": 1, "exit_reason": "x",
             "charges": 1, "planned_loss": 100, "pnl": p, "r": p / 100} for i, p in enumerate(pnls)]})

    def test_brake_after_a_fall_from_the_best_balance(self):
        self._book(1000, -600)
        self.assertEqual(self.buy(at(10, 0), "RELIANCE", "1000", "990", "1020", "--great")[0], 0)
        self.assertLessEqual(self.trades()[-1]["planned_loss"], 50)
        self._book(1000, -1200)
        self.assertIn("no new trades until the plan is reviewed", self.buy(at(10, 0))[1])

    def test_hard_daily_loss_counts_losses_already_made(self):
        self._book(-1970)
        self.mod.HALT = 1
        self.addCleanup(setattr, self.mod, "HALT", 0.10)
        code, out = self.buy(at(10, 0))
        self.assertEqual(code, 2)
        self.assertIn("hard limit", out)

    def test_profit_is_protected_after_the_target(self):
        self._book(600)
        self.assertIn("target is reached", self.buy(at(10, 0))[1])
        self.assertEqual(self.buy(at(10, 0), "RELIANCE", "1000", "990", "1020", "--great")[0], 0)
        self._book(600)
        self.assertIn("half the day", self.buy(at(10, 0), OPT, "28", "23", "45", "--great")[1])

    def test_no_new_trade_when_open_ones_can_not_be_priced(self):
        self.buy(at(10, 0))

        def broken(tr):
            raise self.mod.im.MarketError("feed down")
        self.mod.bars_for = broken
        self.assertIn("could not be checked", self.buy(at(10, 5), "TCS")[1])

    def test_close_by_choice_and_score(self):
        self.buy(at(10, 0, 30))
        self.go(at(10, 3, 30), "close", "1")
        self.feed = bars(at(10, 1), [(1000, 1001, 999, 1000)] * 3 + [(1010, 1011, 1009, 1010)] * 2)
        out = self.go(at(10, 30), "check")[1]
        self.assertEqual(self.trades()[0]["exit"], 1009.8)
        self.assertIn("1 trades, 100% won", out)
        self.assertIn("Gate: 1 of 50", out)

    def ask(self, now, sym="RELIANCE", **kw):
        d = dict(way="up", world="Asia and US slightly higher", mood="mixed", news="no news found today",
                 moved="0.2", usual_range="1.5", tested="passed", evidence="see results file one")
        d.update(kw)
        argv = [x for k, v in d.items() for x in ("--" + k.replace("_", "-"), v)]
        return self.go(now, "checklist", sym, *argv)

    def test_checklist_refuses_bad_answers(self):
        now = at(10, 0)
        for kw, word in ((dict(mood="bearish"), "bearish"), (dict(mood="bullish", way="down"), "bullish"),
                         (dict(mood="bearish", way="flat"), "not calm"),
                         (dict(tested="failed"), "failed its tests"), (dict(news="none"), "--news")):
            code, out = self.ask(now, **kw)
            self.assertEqual(code, 2, kw)
            self.assertIn(word, out)

    def test_a_long_move_is_a_warning_not_a_refusal(self):
        for kw, late in ((dict(moved="0.9"), True), (dict(way="down", moved="-0.9"), True),
                         (dict(way="flat", moved="-0.9"), True), (dict(way="down", moved="0.9"), False)):
            code, out = self.ask(at(10, 0), **kw)
            self.assertEqual((code, "may be late" in out), (0, late), kw)

    def test_no_trade_without_its_own_fresh_checklist(self):
        self.put("config.json", {"require_checklist": True})
        self.assertIn("no checklist", self.buy(at(10, 0))[1])
        self.ask(at(10, 0), "INFY")
        self.assertIn("no checklist", self.buy(at(10, 1))[1])
        self.ask(at(10, 0), way="down")
        self.assertIn("no checklist", self.buy(at(10, 1))[1])
        self.ask(at(10, 0))
        self.assertIn("older than", self.buy(at(10, 11))[1])
        self.assertEqual(self.buy(at(10, 5))[0], 0)
        self.assertEqual(self.trades()[0]["checklist"]["mood"], "mixed")
        self.assertIn("no checklist", self.buy(at(10, 6), "INFY")[1])

    def test_refused_trade_keeps_the_checklist_and_unproven_idea_risks_a_quarter(self):
        self.put("config.json", {"require_checklist": True, "capital_inr": 100000})
        self.ask(at(10, 0), tested="unproven")
        self.assertEqual(self.buy(at(10, 1), target="1005")[0], 2)
        self.assertEqual(self.buy(at(10, 2))[0], 0)
        self.assertLessEqual(self.trades()[0]["planned_loss"], 25)

    def test_option_checklist_follows_put_or_call(self):
        self.put("config.json", {"require_checklist": True})
        self.ask(at(10, 0), "NIFTY")
        self.assertIn("NIFTY going down", self.buy(at(10, 1), OPT, "28", "24", "40")[1])
        self.ask(at(10, 0), "NIFTY", way="down")
        self.assertEqual(self.buy(at(10, 1), OPT, "28", "24", "40")[0], 0)

    def test_option_charges(self):
        self.assertAlmostEqual(self.mod.option_charges(6500, 6500), 62.51, delta=0.6)


if __name__ == "__main__":
    unittest.main()
