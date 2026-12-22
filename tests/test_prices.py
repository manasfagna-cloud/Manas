"""The online price path: TradingView's chart socket and Moneycontrol's chart feed for bars,
the bars, then Tickertape, for quotes. No network: fakes answer in the
shapes those sites use, with synthetic numbers."""

import datetime
import json
import socket
import urllib.parse

import synth
from helpers import ToolCase

im = synth.im
NOW = "2026-12-11 09:46"


def udf(rows):
    """Chart rows -> Moneycontrol's answer {s, t, o, h, l, c, v}."""
    return {"s": "ok", "t": [r[0] for r in rows], "o": [r[1] for r in rows], "h": [r[2] for r in rows],
            "l": [r[3] for r in rows], "c": [r[4] for r in rows], "v": [r[5] for r in rows]}


def tv_down():
    raise im.MarketError("TradingView refused the connection (HTTP/1.1 403 Forbidden)")


class FakeTV:
    """TradingView's chart socket: answers resolve_symbol + create_series with a heartbeat, the
    bars in two timescale_update packets (batched into one message) and series_completed."""
    opened = 0

    def __init__(self, charts, max_bars=5000):
        FakeTV.opened += 1
        self.charts, self.max_bars = charts, max_bars
        self.sent, self.queue, self.syms = [], [], {}

    def send(self, text):
        for pkt in im.tv_packets(text):
            self.sent.append(pkt)
            if pkt.startswith("~h~"):
                continue
            msg = json.loads(pkt)
            m, p = msg["m"], msg["p"]
            if m == "resolve_symbol":
                self.syms[p[1]] = json.loads(p[2][1:])["symbol"]
            elif m == "create_series":
                cs, ser, sym_id, res, count = p[0], p[1], p[3], p[4], p[5]
                rows = self.charts.get(self.syms[sym_id])
                if rows is None:
                    self.queue.append(im.tv_wrap(json.dumps({"m": "symbol_error", "p": [cs, sym_id, "invalid symbol"]})))
                    continue
                rows = rows[-min(count, self.max_bars):]
                half = len(rows) // 2
                pk = [im.tv_wrap("~h~7")]
                for part in (rows[:half], rows[half:]):
                    pk.append(im.tv_wrap(json.dumps({"m": "timescale_update", "p": [cs, {ser: {"s": [
                        {"i": i, "v": list(r)} for i, r in enumerate(part)]}}]})))
                pk.append(im.tv_wrap(json.dumps({"m": "series_completed", "p": [cs, ser, "streaming"]})))
                self.queue.append("".join(pk))
                self.res = res

    def recv(self):
        if not self.queue:
            raise im.MarketError("TradingView closed the connection")
        return self.queue.pop(0)

    def close(self):
        pass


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
        im._tv_connect = tv_down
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
        url = f.urls[0]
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
        self.assertIn("/techCharts/indianMarket/index/history?symbol=in%3BNSX&resolution=5", f.urls[0])
        f.urls.clear()
        im.price_chart(im.normalize("BSE:DEMO"), "5d", "5m", now)
        self.assertTrue(any("symbol=DEMOB&resolution=5" in u for u in f.urls), f.urls)
        f.urls.clear()
        im.price_chart(im.normalize("M&M"), "1d", "1m", now)
        self.assertIn("symbol=M%26M&resolution=1&countback=750", f.urls[0])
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

    def test_moneycontrol_bars_after_the_close_are_dropped(self):
        # Moneycontrol's real 1-minute tail for RELIANCE on 2026-12-22: 15:27 to 15:31 IST
        raw = {"s": "ok", "t": [1797933420, 1797933480, 1797933540, 1797933600, 1797933660],
               "o": [1231.9, 1231.7, 1233.1, 1234.0, 1234.0], "h": [1233.1, 1233.4, 1234.0, 1234.0, 1234.0],
               "l": [1231.6, 1231.7, 1233.1, 1234.0, 1234.0], "c": [1231.8, 1233.1, 1233.9, 1234.0, 1234.0],
               "v": [82516, 86346, 58403, 500, -7813276]}
        res = im.udf_to_chart(raw, "RELIANCE.NS", "1m")["chart"]["result"][0]
        self.assertEqual(im.ist_of_ts(res["timestamp"][-1]).time(), datetime.time(15, 29))
        self.assertEqual(res["meta"]["regularMarketPrice"], 1233.9)
        self.assertTrue(all(v is None or v >= 0 for v in res["indicators"]["quote"][0]["volume"]))

    def test_previous_close_is_the_daily_close(self):
        # the last 5-minute bar of yesterday is not NSE's close; the daily bar is
        day = datetime.date(2026, 12, 10)
        daily = [(im.ts_of(im.ist_to_utc(datetime.datetime.combine(day, datetime.time(0, 0)))),
                  1, 1, 1, 1234.5, 0)]
        sites = self.fake(charts={"DEMO": self.rows})
        orig = sites.__call__

        def answer(url):
            if "resolution=D" in url:
                sites.urls.append(url)
                return json.dumps(udf(daily))
            return orig(url)
        self.im._opener = answer
        doc = im.price_chart("DEMO.NS", "1d", "5m", im.parse_now("2026-12-11 11:00"))
        self.assertEqual(doc["chart"]["result"][0]["meta"]["previousClose"], 1234.5)

    def test_tradingview_session_survives_a_bad_symbol(self):
        im._tv_connect = lambda: FakeTV({"NSE:DEMO": self.rows})
        tv = im.TradingView()
        with self.assertRaisesRegex(im.MarketError, "has no NSE:NOPE"):
            tv.bars("NSE:NOPE", "5", 10)
        self.assertIn('"remove_series"', tv.conn.sent[-1])
        self.assertEqual(len(tv.bars("NSE:DEMO", "5", 10)), 10)

    def test_tickertape_real_quote_shape(self):
        # the quotes API's real row: price, c = previous close, ts in epoch milliseconds
        self.fake(tt_quote={"sid": "DEMO", "type": "stock", "exchange": "NSE", "price": 1235, "o": 1234.6,
                            "h": 1237.5, "l": 1219.2, "c": 1235.5, "change": -0.5, "ts": 1797935399000})
        q = im.tickertape_quote("DEMO.NS")
        self.assertEqual(q, {"price": 1235.0, "prev_close": 1235.5, "time": "2026-12-22T10:29:59Z",
                             "source": "tickertape"})
        im._tt_sids.clear()
        with self.assertRaisesRegex(im.MarketError, "is the NSE one"):
            im.tickertape_quote("DEMO.BO")
        with self.assertRaisesRegex(im.MarketError, "no BSE scrip codes"):
            im.tickertape_quote("500325.BO")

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
        im._tv_connect = tv_down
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
        im._tv_connect = tv_down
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



class TradingViewBars(ToolCase):
    def setUp(self):
        super().setUp()
        im._sleep = lambda s: None
        im._mc_tickers.clear()
        self.rows = synth.demo_history(upto_slot=20)
        self.conns = []

        def connect():
            c = FakeTV({"NSE:DEMO": self.rows, "NSE:M_M": self.rows, "NSE:NIFTY": self.rows})
            self.conns.append(c)
            return c
        im._tv_connect = connect

    def tearDown(self):
        im._opener = None
        super().tearDown()

    def test_today_from_tradingview(self):
        doc = im.price_chart("DEMO.NS", "1d", "5m", im.parse_now("2026-12-11 11:00"))
        meta = doc["chart"]["result"][0]["meta"]
        self.assertEqual(meta["source"], "tradingview")
        bars = im.bars_of(im.parse_chart(doc, "DEMO.NS"))
        self.assertEqual(len(bars), 21)
        yesterday = [r for r in self.rows if im.ist_of_ts(r[0]).date() == datetime.date(2026, 12, 10)]
        self.assertEqual(meta["previousClose"], yesterday[-1][4])
        sent = [json.loads(p) for p in self.conns[0].sent if not p.startswith("~h~")]
        self.assertEqual([m["m"] for m in sent[:2]], ["set_auth_token", "chart_create_session"])
        self.assertEqual(sent[0]["p"], ["unauthorized_user_token"])
        series = [m for m in sent if m["m"] == "create_series"][0]
        self.assertEqual(series["p"][4:6], ["5", 150])
        self.assertIn("~h~7", self.conns[0].sent)          # heartbeat answered

    def test_symbols_and_indices(self):
        self.assertEqual(im.tv_symbol("M&M.NS"), "NSE:M_M")
        self.assertEqual(im.tv_symbol("BAJAJ-AUTO.NS"), "NSE:BAJAJ_AUTO")
        self.assertEqual(im.tv_symbol("RELIANCE.BO"), "BSE:RELIANCE")
        self.assertEqual(im.tv_symbol("^NSEI"), "NSE:NIFTY")
        self.assertIsNone(im.tv_symbol("500325.BO"))
        self.assertEqual(im.price_chart("^NSEI", "5d", "5m")["chart"]["result"][0]["meta"]["source"], "tradingview")

    def test_unknown_on_tradingview_falls_back_to_moneycontrol(self):
        im._opener = FakeSites(charts={"NOPE": self.rows})
        doc = im.price_chart("NOPE.NS", "5d", "5m", im.parse_now(NOW))
        self.assertEqual(doc["chart"]["result"][0]["meta"]["source"], "moneycontrol")

    def test_both_down_says_why(self):
        im._tv_connect = tv_down
        im._opener = FakeSites(mc_down=True)
        with self.assertRaisesRegex(im.MarketError, "TradingView refused.*Moneycontrol did not answer"):
            im.price_chart("DEMO.NS", "1d", "5m")

    def test_many_symbols_share_one_connection(self):
        im._opener = FakeSites(charts={"NOPE": self.rows})
        data, failed = im.price_charts(["DEMO.NS", "M&M.NS", "NOPE.NS", "DEMO.NS"], "5d", "5m", pause=0)
        self.assertEqual(set(data), {"DEMO.NS", "M&M.NS", "NOPE.NS"})
        self.assertEqual(failed, {})
        self.assertEqual(data["NOPE.NS"]["meta"]["source"], "moneycontrol")
        self.assertEqual(len(self.conns), 1)   # one socket for all of them, past an unknown symbol

    def test_tradingview_bar_cap(self):
        im._tv_connect = lambda: FakeTV({"NSE:DEMO": self.rows})
        doc = im.price_chart("DEMO.NS", "60d", "5m", im.parse_now("2026-12-11 11:00"))
        self.assertGreater(len(doc["chart"]["result"][0]["timestamp"]), 75 * 30)


class WebSocketFrames(ToolCase):
    def test_handshake_ping_fragments_and_masking(self):
        a, b = socket.socketpair()
        try:
            b.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n")
            b.sendall(im.WebSocket.frame(b"hi", opcode=9, mask=False))                 # ping
            b.sendall(bytes([0x01, 3]) + b"~m~")                                       # first fragment
            b.sendall(bytes([0x80, 6]) + b"2~m~ok")                                    # last fragment
            big = "x" * 70000
            b.sendall(im.WebSocket.frame(big, mask=False))
            ws = im.WebSocket("data.tradingview.com", im.TV_PATH, im.TV_ORIGIN, sock=a)
            self.assertEqual(ws.recv(), "~m~2~m~ok")
            self.assertEqual(ws.recv(), big)
            ws.send("~m~2~m~{}")
            b.settimeout(2)
            got = b""
            while got.count(b"\r\n\r\n") < 1:
                got += b.recv(4096)
            req, rest = got.split(b"\r\n\r\n", 1)
            self.assertIn(b"Upgrade: websocket", req)
            self.assertIn(b"Origin: https://www.tradingview.com", req)
            while len(rest) < 6 + 2 + 4 + 9:
                rest += b.recv(4096)
            self.assertEqual(rest[0], 0x8A)                 # pong, final
            self.assertTrue(rest[1] & 0x80)                 # masked, as a client must
            n = rest[1] & 0x7F
            key, body = rest[2:6], rest[6:6 + n]
            self.assertEqual(bytes(x ^ key[i % 4] for i, x in enumerate(body)), b"hi")
        finally:
            a.close()
            b.close()

    def test_packets(self):
        self.assertEqual(im.tv_packets("~m~3~m~abc~m~4~m~~h~1"), ["abc", "~h~1"])
        self.assertEqual(im.tv_wrap("abc"), "~m~3~m~abc")


class QuotesDown(ToolCase):
    tool = "alerts"

    def setUp(self):
        super().setUp()
        im._sleep = self.mod._sleep = lambda s: None
        im._tv_connect = tv_down
        im._tt_sids.clear()

    def tearDown(self):
        im._opener = None
        super().tearDown()

    def test_no_google_finance(self):
        self.assertFalse(hasattr(im, "google_quote"))
        self.assertNotIn("google", im.SOURCE_NAMES)

    def test_everything_down_lists_each_reason(self):
        im._opener = FakeSites(mc_down=True, tt_quote={"sid": "DEMO"})
        code, out = self.run_tool("quote", "DEMO", "--now", NOW)
        self.assertEqual(code, 1)
        for word in ("TradingView", "Moneycontrol", "Tickertape"):
            self.assertIn(word, out)


if __name__ == "__main__":
    import unittest
    unittest.main()
