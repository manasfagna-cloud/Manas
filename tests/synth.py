"""Synthetic Yahoo-shaped charts for the offline tests. These are NOT real market data: they are
seeded random walks on the NSE session grid (09:15 to 15:30 IST, 5-minute bars), with a scripted
morning on the test day, so every number in the tests can be reproduced anywhere."""

import datetime
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "common"))
import inmarket as im  # noqa: E402


def ts_ist(day, minutes_after_open):
    ist = datetime.datetime.combine(day, im.OPEN) + datetime.timedelta(minutes=minutes_after_open)
    return im.ts_of(im.ist_to_utc(ist))


def trading_days(end, n):
    """n NSE trading days up to and including `end`, oldest first."""
    return list(reversed(im.trading_days_back(end, n)))


def walk_session(rng, day, start, vol=0.0018, nbars=im.SESSION_BARS, script=None):
    """[(ts, o, h, l, c, v)] for one session. script = {slot: (o, h, l, c)} overrides bars."""
    out, p = [], start
    for k in range(nbars):
        if script and k in script:
            o, h, l, c = script[k]
        else:
            o = p * (1 + rng.gauss(0, vol / 4))
            c = o * (1 + rng.gauss(0, vol))
            h = max(o, c) * (1 + abs(rng.gauss(0, vol / 2)))
            l = min(o, c) * (1 - abs(rng.gauss(0, vol / 2)))
        v = int(rng.uniform(20000, 90000) * (3 if k == 0 else 1))
        out.append((ts_ist(day, 5 * k), round(o, 2), round(h, 2), round(l, 2), round(c, 2), v))
        p = c
    return out


def chart_doc(symbol, rows, interval="5m", market_time=None, prev_close=None):
    ts = [r[0] for r in rows]
    q = {"open": [r[1] for r in rows], "high": [r[2] for r in rows], "low": [r[3] for r in rows],
         "close": [r[4] for r in rows], "volume": [r[5] for r in rows]}
    last = rows[-1] if rows else None
    meta = {"symbol": symbol, "currency": "INR", "exchangeName": "NSI", "dataGranularity": interval,
            "regularMarketPrice": last[4] if last else None,
            "regularMarketTime": market_time if market_time is not None else (last[0] + 300 if last else None),
            "previousClose": prev_close, "chartPreviousClose": prev_close,
            "regularMarketVolume": sum(r[5] for r in rows[-75:]) if rows else None}
    return {"chart": {"result": [{"meta": meta, "timestamp": ts, "indicators": {"quote": [q]}}], "error": None}}


# The scripted morning used across the tests: a 15-minute opening range of 1,250.00 to 1,262.40,
# a wick above the high at 09:30 that closes back under it, and the 09:45 bar closing at 1,266.30.
ORB_SCRIPT = {
    0: (1252.00, 1258.90, 1250.00, 1257.10),
    1: (1257.10, 1262.40, 1254.20, 1259.80),
    2: (1259.80, 1261.00, 1255.60, 1256.90),
    3: (1256.90, 1263.10, 1255.00, 1261.50),   # wick above 1262.40, close under: not a trigger
    4: (1261.50, 1262.20, 1258.30, 1260.70),
    5: (1260.70, 1267.00, 1260.10, 1266.30),   # 09:40 bar closes 1266.30 at 09:45: the trigger
}


def demo_history(symbol="DEMO.NS", test_day=datetime.date(2026, 12, 11), sessions=40, seed=7,
                 upto_slot=None, script=ORB_SCRIPT, start=1200.0):
    """`sessions` full past sessions plus the test day (full, or cut after `upto_slot`)."""
    rng = random.Random(seed)
    rows, p = [], start
    for d in trading_days(test_day, sessions + 1):
        if d == test_day:
            n = im.SESSION_BARS if upto_slot is None else upto_slot + 1
            day_rows = walk_session(rng, d, 1252.0, nbars=n, script=script)
        else:
            day_rows = walk_session(rng, d, p)
        rows += day_rows
        p = day_rows[-1][4]
    return rows


def daily_doc(symbol, closes, end, volume=500000):
    days = trading_days(end, len(closes))
    rows = [(ts_ist(d, 0), c, c * 1.01, c * 0.99, c, volume) for d, c in zip(days, closes)]
    doc = chart_doc(symbol, rows, interval="1d")
    doc["chart"]["result"][0]["meta"]["regularMarketVolume"] = volume
    return doc


def spark_doc(charts):
    """{symbol: chart_doc} -> a spark answer."""
    return {"spark": {"result": [{"symbol": s, "response": d["chart"]["result"]} for s, d in charts.items()],
                      "error": None}}
