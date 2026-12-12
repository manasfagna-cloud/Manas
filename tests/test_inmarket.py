import datetime
import os
import unittest

from helpers import synth

im = synth.im


class Clock(unittest.TestCase):
    def test_ist_is_utc_plus_530(self):
        utc = im.parse_now("2026-12-11 09:15")
        self.assertEqual(utc, datetime.datetime(2026, 12, 11, 3, 45))
        self.assertEqual(im.to_ist(utc).strftime("%H:%M"), "09:15")
        self.assertEqual(im.parse_now("2026-12-11T03:45:00Z"), utc)

    def test_no_daylight_saving(self):
        for month in (1, 4, 7, 10):
            utc = im.parse_now("2026-%02d-15 12:00" % month)
            self.assertEqual(utc.hour * 60 + utc.minute, 6 * 60 + 30)

    def test_session_is_75_bars(self):
        self.assertEqual((im.CLOSE_MIN - im.OPEN_MIN) * 60 // im.BAR, im.SESSION_BARS)

    def test_clock_parsing(self):
        self.assertEqual(im.parse_clock("9:45 AM"), datetime.time(9, 45))
        self.assertEqual(im.parse_clock("2:05"), datetime.time(14, 5))
        with self.assertRaises(im.MarketError):
            im.parse_hhmm("25:00")


class Calendar(unittest.TestCase):
    def test_2026_holidays(self):
        for d in ("2026-01-26", "2026-03-03", "2026-10-02", "2026-11-10", "2026-12-25"):
            ok, why = im.trading_day(datetime.date.fromisoformat(d))
            self.assertFalse(ok, d)
            self.assertIn("NSE holiday", why)
        self.assertEqual(len([d for d in im.HOLIDAYS if d.startswith("2026")]), 15)

    def test_weekends_and_trading_days(self):
        self.assertFalse(im.trading_day(datetime.date(2026, 12, 12))[0])
        self.assertTrue(im.trading_day(datetime.date(2026, 12, 11))[0])

    def test_muhurat_is_not_traded(self):
        ok, why = im.trading_day(datetime.date(2026, 11, 8))
        self.assertFalse(ok)
        self.assertIn("Muhurat", why)

    def test_next_open_skips_holiday(self):
        self.assertEqual(im.next_open(datetime.date(2026, 12, 24), datetime.time(16, 0)), "2026-12-28 09:15")
        self.assertEqual(im.next_open(datetime.date(2026, 12, 11), datetime.time(8, 0)), "2026-12-11 09:15")

    def test_unknown_year_warns(self):
        self.assertIn("2027", im.calendar_note(datetime.date(2027, 3, 1)))
        self.assertEqual(im.calendar_note(datetime.date(2026, 3, 2)), "")


class HolidaysFile(unittest.TestCase):
    def test_merge_a_new_year(self):
        import json, os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "h.json")
        with open(path, "w") as fh:
            json.dump({"years": [2031], "holidays": {"2031-01-27": "test holiday"}}, fh)
        try:
            self.assertEqual(im.use_holidays_file(path), [2031])
            self.assertFalse(im.trading_day(datetime.date(2031, 1, 27))[0])
            self.assertEqual(im.calendar_note(datetime.date(2031, 5, 5)), "")
        finally:
            im.HOLIDAYS.pop("2031-01-27", None)
            im.KNOWN_YEARS.discard(2031)

    def test_template_placeholders_are_a_clear_error(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "india-scanner",
                            "holidays.example.json")
        with self.assertRaises(im.MarketError):
            im.use_holidays_file(path)


class Symbols(unittest.TestCase):
    def test_normalize(self):
        cases = {"RELIANCE": "RELIANCE.NS", "reliance": "RELIANCE.NS", "NSE:TCS": "TCS.NS",
                 "BSE:RELIANCE": "RELIANCE.BO", "RELIANCE.BO": "RELIANCE.BO", "500325": "500325.BO",
                 "M&M": "M&M.NS", "BAJAJ-AUTO": "BAJAJ-AUTO.NS", "^NSEI": "^NSEI"}
        for raw, want in cases.items():
            self.assertEqual(im.normalize(raw), want, raw)

    def test_display_and_quote(self):
        self.assertEqual(im.display("RELIANCE.NS"), "NSE:RELIANCE")
        self.assertEqual(im.display("500325.BO"), "BSE:500325")
        self.assertIn("%26", im.yq("M&M.NS"))
        self.assertEqual(im.exchange_of("TCS.BO"), "BSE")

    def test_bad_symbol(self):
        for bad in ("RELI@NCE", "", "NSE:500325", "A" * 25):
            with self.assertRaises(im.MarketError, msg=bad):
                im.normalize(bad)


class Ticks(unittest.TestCase):
    def test_bands(self):
        for price, tick in ((99, "0.01"), (249.99, "0.01"), (250, "0.05"), (1266.3, "0.10"),
                            (5000.5, "0.50"), (12000, "1.00"), (25000, "5.00")):
            self.assertEqual(str(im.tick_for(price)), tick, price)

    def test_override(self):
        self.assertEqual(str(im.tick_for(1266.3, "0.05")), "0.05")

    def test_rounding(self):
        self.assertEqual(str(im.tick_down(1256.27, "0.10")), "1256.20")
        self.assertEqual(str(im.tick_up(1256.21, "0.10")), "1256.30")
        self.assertEqual(str(im.tick_near(1276.44, "0.10")), "1276.40")
        self.assertTrue(im.on_tick(1256.2, "0.10"))
        self.assertFalse(im.on_tick(1260.33, "0.05"))


class Money(unittest.TestCase):
    def test_indian_grouping(self):
        self.assertEqual(im.inr(123456.7), "₹1,23,456.70")
        self.assertEqual(im.inr(10000000, 0), "₹1,00,00,000")
        self.assertEqual(im.inr(-885.42), "-₹885.42")
        self.assertEqual(im.px(1266.3), "1,266.30")

    def test_charges_one_lakh_round_trip(self):
        c = im.intraday_charges(100000, 100000, "NSE")
        self.assertEqual(c["brokerage"], 40.0)          # min(20, 0.03 % of 1 lakh = 30) x 2
        self.assertEqual(c["stt"], 25.0)                # 0.025 % of the sell
        self.assertEqual(c["exchange"], 6.14)           # 0.00307 % of 2 lakh
        self.assertEqual(c["sebi"], 0.2)
        self.assertEqual(c["stamp_duty"], 3.0)
        self.assertAlmostEqual(c["gst"], round((40 + 6.14 + 0.2) * 0.18, 2), places=2)
        self.assertAlmostEqual(c["total"], 82.68, places=1)

    def test_small_order_brokerage_is_pct(self):
        c = im.intraday_charges(10000, 10000, "NSE")
        self.assertEqual(c["brokerage"], 6.0)

    def test_bse_and_override(self):
        self.assertGreater(im.intraday_charges(1e5, 1e5, "BSE")["exchange"], im.intraday_charges(1e5, 1e5)["exchange"])
        zero = im.intraday_charges(1e5, 1e5, "NSE", {"charges": {"brokerage_flat": 0}})
        self.assertEqual(zero["brokerage"], 0.0)


if __name__ == "__main__":
    unittest.main()
