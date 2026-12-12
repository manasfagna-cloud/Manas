"""The online price path: Moneycontrol's chart feed for bars, Tickertape's quote as the backup.
No network: a fake opener answers in the shapes those sites use (synthetic numbers)."""

import datetime
import json
import urllib.parse

import synth
from helpers import ToolCase

im = synth.im
NOW = "2026-12-11 09:46"


def udf(rows):
    """Chart rows -> Moneycontrol's answer {s, t, o, h, l, c, v}."""
    return {"s": "ok", "t": [r[0] for r in rows], "o": [r[1] for r in rows], "h": [r[2] for r in rows],
            "l": [r[3] for r in rows], "c": [r[4] for r in rows], "v": [r[5] for r in rows]}


class FakeSites:
    def __init__(self, charts=None, mc_down=False, tt_quote=None):
        self.charts = charts or {}       # Moneycontrol symbol -> rows
        self.mc_down = mc_down
        self.tt_quote = tt_quote
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.netloc == "priceapi.moneycontrol.com":
            if self.mc_down:
                raise im.MarketError("Moneycontrol did not answer (HTTP 403)")
            if u.path.endswith("/search"):
                return json.dumps([{"symbol": "DEMOB", "ticker": "DEMOB", "exchange": "BSE", "type": "stock"},
                                   {"symbol": "DEMO", "ticker": "DEMO", "exchange": "NSE", "type": "stock"}])
            rows = self.charts.get(q["symbol"])
            if rows is None:
                return json.dumps({"s": "no_data"})
            return json.dumps(udf(rows[-int(q["countback"]):]))
        if u.netloc == "api.tickertape.in":
            return json.dumps({"success": True, "data": {"stocks": [{"sid": "DEMO", "ticker": q["text"]}]}})
        if u.netloc == "quotes-api.tickertape.in":
            return json.dumps({"success": True, "data": [self.tt_quote]})
        raise AssertionError("unexpected host " + u.netloc)


class Prices(ToolCase):
    def setUp(self):
        super().setUp()
        im._sleep = lambda s: None
        im._mc_tickers.clear()
        im._tt_sids.clear()
        self.rows = synth.demo_history(upto_slot=20)

    def tearDown(self):
        im._opener = None
        super().tearDown()

    def fake(self, **kw):
        f = FakeSites(**kw)
        self.im._opener = f
        return f

    def test_today_from_moneycontrol(self):
        f = self.fake(charts={"DEMO": self.rows})
        now = im.parse_now("2026-12-11 11:00")
        doc = im.price_chart("DEMO.NS", "1d", "5m", now)
        url = f.urls[-1]
        self.assertIn("/techCharts/indianMarket/stock/history?symbol=DEMO&resolution=5&countback=150", url)
        meta = doc["chart"]["result"][0]["meta"]
        bars = im.bars_of(im.parse_chart(doc, "DEMO.NS"))
        self.assertEqual(len(bars), 21)                       # today only
        self.assertEqual({im.ist_of_ts(b["t"]).date() for b in bars}, {datetime.date(2026, 12, 11)})
        yesterday = [r for r in self.rows if im.ist_of_ts(r[0]).date() == datetime.date(2026, 12, 10)]
        self.assertEqual(meta["previousClose"], yesterday[-1][4])
        self.assertEqual(meta["source"], "moneycontrol")
        self.assertEqual(meta["dataGranularity"], "5m")

    def test_forming_bar_is_not_complete(self):
        self.fake(charts={"DEMO": self.rows})
        now = im.ist_to_utc(datetime.datetime(2026, 12, 11, 10, 57))    # the 10:55 bar is still forming
        doc = im.price_chart("DEMO.NS", "1d", "5m", now)
        self.assertEqual(doc["chart"]["result"][0]["meta"]["regularMarketTime"], im.ts_of(now))

    def test_daily_bars_land_on_their_ist_date(self):
        day = datetime.date(2026, 12, 10)
        midnight_utc = im.ts_of(datetime.datetime.combine(day, datetime.time(0, 0)))
        midnight_ist = im.ts_of(im.ist_to_utc(datetime.datetime.combine(day, datetime.time(0, 0))))
        for t in (midnight_utc, midnight_ist):
            doc = im.udf_to_chart({"s": "ok", "t": [t - 86400, t], "o": [1, 2], "h": [1, 2], "l": [1, 2],
                                   "c": [1.5, 2.5], "v": [10, 20]}, "DEMO.NS", "1d", "3mo")
            res = doc["chart"]["result"][0]
            self.assertEqual(im.ist_of_ts(res["timestamp"][-1]), datetime.datetime(2026, 12, 10, 9, 15))
            self.assertEqual(res["meta"]["previousClose"], 1.5)

    def test_index_bse_and_symbols(self):
        f = self.fake(charts={"in;NSX": self.rows, "DEMOB": self.rows, "M&M": self.rows})
        now = im.parse_now(NOW)
        im.price_chart("^NSEI", "5d", "5m", now)
        self.assertIn("/techCharts/history?symbol=in%3BNSX", f.urls[-1])
        im.price_chart(im.normalize("BSE:DEMO"), "5d", "5m", now)
        self.assertIn("symbol=DEMOB", f.urls[-1])
        im.price_chart(im.normalize("M&M"), "1d", "1m", now)
        self.assertIn("symbol=M%26M&resolution=1&countback=750", f.urls[-1])
        with self.assertRaises(im.MarketError):
            im.price_chart("^NOSUCH", "1d", "5m", now)

    def test_no_data_and_bad_answers(self):
        self.fake(charts={})
        with self.assertRaisesRegex(im.MarketError, "no 5m bars"):
            im.price_chart("DEMO.NS", "1d", "5m")
        with self.assertRaisesRegex(im.MarketError, "not chart data"):
            im.udf_to_chart({"chart": {}}, "DEMO.NS", "5m")
        with self.assertRaisesRegex(im.MarketError, "range"):
            im.price_chart("DEMO.NS", "10y", "5m")

    def test_raw_moneycontrol_file_reads_offline(self):
        ser = im.parse_chart(json.dumps(udf(self.rows)), "DEMO.NS")
        self.assertEqual(ser["meta"]["dataGranularity"], "5m")
        self.assertEqual(len(im.bars_of(ser)), len(self.rows))

    def test_many_symbols_keep_going_past_a_failure(self):
        self.fake(charts={"DEMO": self.rows})
        data, failed = im.price_charts(["DEMO.NS", "NOPE.NS"], "5d", "5m", pause=0)
        self.assertIn("DEMO.NS", data)
        self.assertIn("no 5m bars", failed["NOPE.NS"])

    def test_tickertape_quote(self):
        f = self.fake(tt_quote={"sid": "DEMO", "price": 1270.5, "change": -4.5, "date": "2026-12-11T04:16:00.000Z"})
        q = im.tickertape_quote("DEMO.NS")
        self.assertEqual(q, {"price": 1270.5, "prev_close": 1275.0, "time": "2026-12-11T04:16:00.000Z",
                             "source": "tickertape"})
        self.assertIn("api.tickertape.in/search?text=DEMO&types=stock", f.urls[0])
        self.assertIn("quotes-api.tickertape.in/quotes?sids=DEMO", f.urls[1])


class AlertQuotes(ToolCase):
    tool = "alerts"

    def setUp(self):
        super().setUp()
        im._sleep = self.mod._sleep = lambda s: None
        im._mc_tickers.clear()
        im._tt_sids.clear()

    def tearDown(self):
        im._opener = None
        super().tearDown()

    def test_quote_from_moneycontrol(self):
        rows = synth.demo_history(upto_slot=20)
        one_min = [(r[0] + 60 * k, r[1], r[2], r[3], r[4], r[5] // 5) for r in rows for k in range(5)]
        im._opener = FakeSites(charts={"DEMO": one_min})
        code, out = self.run_tool("quote", "DEMO", "--write", "p.json", "--now", NOW)
        self.assertEqual(code, 0, out)
        doc = self.get("p.json")
        self.assertEqual(doc["source"], "moneycontrol")
        self.assertEqual(doc["detail"]["DEMO.NS"]["source"], "moneycontrol")
        self.assertIn("vs prev close", out)

    def test_tickertape_backs_up_moneycontrol(self):
        im._opener = FakeSites(mc_down=True, tt_quote={"sid": "DEMO", "price": 1270.5, "change": 2.5,
                                                       "date": "2026-12-11T04:16:00Z"})
        code, out = self.run_tool("quote", "DEMO", "--write", "p.json", "--now", NOW)
        self.assertEqual(code, 0, out)
        doc = self.get("p.json")
        self.assertEqual(doc["prices"]["DEMO.NS"], 1270.5)
        self.assertEqual(doc["detail"]["DEMO.NS"]["source"], "tickertape")
        self.assertIn("vs prev close 1,268.00", out)


class ScannerOnline(ToolCase):
    tool = "scan"

    def setUp(self):
        super().setUp()
        im._sleep = lambda s: None
        im._mc_tickers.clear()

    def tearDown(self):
        im._opener = None
        super().tearDown()

    def test_daily_scan_uses_moneycontrol(self):
        end = datetime.date(2026, 12, 10)
        closes = [100 + 0.1 * i for i in range(60)] + [110]
        days = synth.trading_days(end, len(closes))
        rows = [(synth.ts_ist(d, 0), c, c * 1.01, c * 0.99, c, 2000000) for d, c in zip(days, closes)]
        f = FakeSites(charts={"DEMO": rows})
        im._opener = f
        with open("u.txt", "w") as fh:
            fh.write("DEMO.NS|Demo Ltd\n")
        code, out = self.run_tool("daily", "--universe", "u.txt", "--now", "2026-12-11 08:00", "--out", "w.json",
                                  "--pause", "0")
        self.assertIn("Moneycontrol", out)
        self.assertIn("resolution=D", f.urls[-1])
        self.assertEqual(self.get("w.json")["source"], "moneycontrol")
        self.assertIn("20-day closing-high breakout", out)


if __name__ == "__main__":
    import unittest
    unittest.main()
