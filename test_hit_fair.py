"""hit_fair / hit_math: the Pyth hit family's fairs (Jack 2026-12-14). No network: the watch
runs on a fake Kalshi reader, a fake Hyperliquid poster and a fake Cboe file. Does not
import incentive_mm (no sandbox needed beyond the standard one)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import hit_fair as f
import hit_math as hm

UTC = timezone.utc
_REAL_GET_TEXT, _REAL_POST = f._get_text, f._post


def _no_network(*a, **k):
    raise OSError(f"network in a test: {a[:1]}")


def setUpModule():
    f._get_text = _no_network
    f._post = _no_network


def tearDownModule():
    f._get_text, f._post = _REAL_GET_TEXT, _REAL_POST


def utc(*a):
    return datetime(*a, tzinfo=UTC)


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# Kalshi's own rules text, as listed 12/14 (GET /markets)
GOLD_RACE = {
    "ticker": "KXGOLDHIT-30DEC272359-3500V3850-YES",
    "open_time": "2026-12-14T23:00:00Z", "close_time": "2027-12-31T04:59:00Z",
    "rules_primary": "If the Pyth gold feed records a qualifying one-minute candle close that hits "
                     "$3,500 before $3,850 in the period from listing until Dec 30, 2027 at 11:59 PM "
                     "EST, the market resolves to Yes.",
    "rules_secondary": "Use Pyth Network’s Metal.Index.1OZGOLD/USD feed in US dollars per troy "
                       "ounce. Count only one-minute candles that fall entirely within the period "
                       "from listing until Dec 30, 2027 at 11:59 PM EST and within scheduled COMEX "
                       "Gold (GC) trading hours on CME Globex. Apply CME’s holiday and "
                       "early-close schedules. Exclude weekends, daily breaks and any period when GC "
                       "trading is closed or halted for all participants. CME sets the hours only. "
                       "Futures prices and other gold feeds do not count.\n\nRound each eligible "
                       "candle close to two decimals. The first close at or below the lower price or "
                       "at or above the higher price decides the outcome. Intraminute touches do not "
                       "count. If $3,500 is hit first, the market resolves to Yes. If $3,850 is hit "
                       "first or neither is hit, it resolves to No, subject to the no-data rule.",
}
BRENT_RACE = {
    "ticker": "KXBRENTHIT-30DEC272359-80V88-YES",
    "open_time": "2026-12-14T19:00:00Z", "close_time": "2027-12-31T04:59:00Z",
    "rules_primary": "If the Pyth Brent crude oil feed records a qualifying one-minute candle close "
                     "that hits $80 before $88 in the period from listing until Dec 30, 2027 at "
                     "11:59 PM EST, the market resolves to Yes.",
    "rules_secondary": "Use Pyth Network’s Commodities.Index.BRENT/USD feed in US dollars per "
                       "barrel. Count only one-minute candles that fall entirely within the period "
                       "from listing until Dec 30, 2027 at 11:59 PM EST and within scheduled trading "
                       "hours for ICE Brent Crude futures on ICE Futures Europe. Round each eligible "
                       "candle close to two decimals. Intraminute touches do not count. If $80 is "
                       "hit first, the market resolves to Yes. If $88 is hit first or neither is "
                       "hit, it resolves to No, subject to the no-data rule.",
}
WTI_TOUCH = {
    "ticker": "KXWHENWTIHIT-90-14DEC261700-01MAY270000",
    "open_time": "2026-12-14T22:00:00Z", "close_time": "2027-05-01T04:00:00Z",
    "rules_primary": "If any one-minute closing price for WTI oil published by Pyth - WTI is at least "
                     "$90 per barrel after Dec 14, 2026 at 5:00 PM ET and before May 1, 2027 at "
                     "12:00 AM ET, the market resolves to Yes.",
    "rules_secondary": "The price is the closing value of each one-minute candlestick on Pyth - WTI "
                       "(Commodities.Index.PYTHOIL/USD, feed 3063). A candle qualifies if it closes "
                       "after Dec 14, 2026 at 5:00 PM ET and before the deadline shown for that "
                       "market. A close exactly at the threshold counts. A price reached only within "
                       "a minute does not count.",
}
DXY = {   # a hit-shaped name on a feed this module does not price (seconds, FX.USDXY)
    "ticker": "KXDXYHIT-31DEC26-T11000-YES",
    "open_time": "2026-12-03T03:00:00Z", "close_time": "2027-01-01T04:59:59Z",
    "rules_primary": "If the U.S. Dollar Index is above 110 points at any one second from issuance "
                     "(Dec 2, 2026 at 10:00:00 PM EST) through Dec 31, 2026 at 11:59:59 PM EST, "
                     "inclusive, observed as of each second, the market resolves to Yes.",
    "rules_secondary": "Use Pyth (FX.USDXY) first and ICE as the fallback.",
}

# the oil monthlies, as listed 2027-01-01
WTI_HIGH = {
    "ticker": "KXWTIHIGHM-31JAN27-T86", "strike_type": "greater",
    "open_time": "2027-01-01T05:10:00Z", "close_time": "2027-02-01T04:59:59Z",
    "rules_primary": "If any one-minute closing price for WTI crude published by Pyth - WTI is "
                     "strictly above $86 per Bbl after 12:10 AM ET on Jan 1, 2027 and before 12 AM ET "
                     "on Feb 1, 2027, the market resolves to Yes.",
    "rules_secondary": "Settlement uses the close of each one-minute candlestick from Pyth - WTI "
                       "(Commodities.Index.PYTHOIL/USD, feed 3063). A candle counts if it closes after "
                       "12:10 AM ET on Jan 1, 2027 and before 12 AM ET on Feb 1, 2027. The same window "
                       "applies to every strike.",
}
BRENT_LOW = {
    "ticker": "KXBRENTLOWM-31JAN27-T86", "strike_type": "less",
    "open_time": "2027-01-01T05:10:00Z", "close_time": "2027-02-01T04:59:59Z",
    "rules_primary": WTI_HIGH["rules_primary"].replace("WTI crude", "Brent crude").replace(
        "Pyth - WTI", "Pyth - Brent").replace("strictly above", "strictly below"),
    "rules_secondary": WTI_HIGH["rules_secondary"].replace("Pyth - WTI", "Pyth - Brent").replace(
        "PYTHOIL/USD, feed 3063", "BRENT/USD, feed 3446"),
}
BRENT_MON = {
    "ticker": "KXBRENTMON-27JAN2917-T87.99", "strike_type": "greater",
    "open_time": "2027-01-01T11:00:00Z", "close_time": "2027-01-29T22:00:00Z",
    "rules_primary": "If the close price of the 1-minute candlestick for brent crude oil on January 29, "
                     "2027 at 5:00 PM EST is above 87.99 USD/Bbl, then the market resolves to Yes.",
    "rules_secondary": "The settlement value is rounded to the nearest 2 decimal places. If no data is "
                       "published by the specified source agency for the specified time, then the most "
                       "recently available published data will be used to resolve the market.",
}


class TestRules(unittest.TestCase):
    def test_the_oil_monthlies_read(self):
        h, lo, t = (f.parse_market(m) for m in (WTI_HIGH, BRENT_LOW, BRENT_MON))
        self.assertEqual((h["shape"], h["feed"], h["level"], h["dir"]), ("touch", "WTI", 86.0, "up"))
        self.assertEqual((lo["shape"], lo["feed"], lo["level"], lo["dir"]), ("touch", "BRENT", 86.0, "down"))
        for s in (h, lo):
            self.assertEqual(s["start"], utc(2027, 1, 1, 5, 10).timestamp())     # 00:10 EST
            self.assertEqual(s["deadline"], utc(2027, 2, 1, 5).timestamp())      # 00:00 EST
        self.assertEqual((t["shape"], t["feed"], t["level"], t["dir"]), ("term", "BRENT", 87.99, "up"))
        self.assertEqual(t["deadline"], utc(2027, 1, 29, 22).timestamp())
        for s in f.MONTHLY_SERIES:
            self.assertTrue(f.SERIES_RE.fullmatch(s), s)
        # the frozen natural gas ladders, and oil's other shapes, are not this family's
        for s in ("KXNATGASHIGHM", "KXNATGASLOWM", "KXWTI", "KXBRENTD", "KXWTIHIGHY", "KXBRENT15M"):
            self.assertIsNone(f.SERIES_RE.fullmatch(s), s)

    def test_the_oil_monthlies_fail_closed(self):
        p = f.parse_market
        # a bare "brent crude oil" is read off the series' settlement source, for KXBRENTMON alone
        self.assertIn("no Pyth feed", p(dict(BRENT_MON, ticker="KXWTIMON-27JAN2917-T87.99"))["err"])
        self.assertIn("strike type", p(dict(BRENT_MON, strike_type="less"))["err"])
        self.assertIn("candle closes alone", p(dict(WTI_HIGH, rules_secondary=WTI_HIGH[
            "rules_secondary"].replace("uses the close of each one-minute candlestick",
                                       "uses each one-minute candlestick's high")))["err"])
        self.assertIn("window", p(dict(WTI_HIGH, rules_primary=WTI_HIGH["rules_primary"].replace(
            "on Feb 1, 2027", "on Jan 1, 2026")))["err"])

    def test_race_reads_kalshis_text(self):
        s = f.parse_market(GOLD_RACE)
        self.assertEqual((s["shape"], s["feed"], s["lo"], s["hi"], s["yes"]),
                         ("race", "GOLD", 3500.0, 3850.0, "lower"))
        self.assertEqual(s["deadline"], utc(2027, 12, 31, 4, 59).timestamp())   # 23:59 EST
        self.assertTrue(s["exchange_hours"])
        b = f.parse_market(BRENT_RACE)
        self.assertEqual((b["feed"], b["lo"], b["hi"], b["yes"]), ("BRENT", 80.0, 88.0, "lower"))

    def test_touch_reads_kalshis_text(self):
        s = f.parse_market(WTI_TOUCH)
        self.assertEqual((s["shape"], s["feed"], s["level"], s["dir"]), ("touch", "WTI", 90.0, "up"))
        self.assertEqual(s["deadline"], utc(2027, 5, 1, 4).timestamp())          # 00:00 EDT

    def test_fails_closed_on_what_it_does_not_read(self):
        self.assertIn("no Pyth feed", f.parse_market(DXY)["err"])
        cu = dict(GOLD_RACE, rules_secondary=GOLD_RACE["rules_secondary"].replace(
            "Metal.Index.1OZGOLD/USD", "Metal.Index.COPPER/USD"))
        self.assertIn("not one this module prices", f.parse_market(cu)["err"])
        # the YES side named the other way round, or the 'neither' rule gone
        flip = dict(GOLD_RACE, rules_secondary=GOLD_RACE["rules_secondary"].replace(
            "If $3,500 is hit first", "If $3,850 is hit first"))
        self.assertIn("YES side", f.parse_market(flip)["err"])
        nn = dict(GOLD_RACE, rules_secondary=GOLD_RACE["rules_secondary"].replace(
            "or neither is hit, it resolves to No", "it resolves to No"))
        self.assertIn("neither", f.parse_market(nn)["err"])
        # a touch whose rules do not exclude intraminute prices; a second-by-second rule
        intra = dict(WTI_TOUCH, rules_secondary=WTI_TOUCH["rules_secondary"].replace(
            " A price reached only within a minute does not count.", ""))
        self.assertIn("intraminute", f.parse_market(intra)["err"])
        sec = dict(WTI_TOUCH, rules_primary=WTI_TOUCH["rules_primary"].replace("one-minute", "one-second"),
                   rules_secondary=WTI_TOUCH["rules_secondary"].replace("one-minute", "one-second"))
        self.assertIn("one-minute", f.parse_market(sec)["err"])
        odd = dict(WTI_TOUCH, rules_primary="If WTI one-minute closes are volatile, Yes.")
        self.assertIn("neither a race nor a touch", f.parse_market(odd)["err"])
        nodl = dict(WTI_TOUCH, rules_primary=WTI_TOUCH["rules_primary"].replace(
            "before May 1, 2027 at 12:00 AM ET", "before the deadline"))
        self.assertIn("deadline", f.parse_market(nodl)["err"])


class TestMath(unittest.TestCase):
    def test_one_touch_reflection(self):
        # no drift: 2 N(-x / sqrt V)
        for x, V in ((0.05, 0.01), (0.15, 0.04), (0.3, 0.02)):
            self.assertAlmostEqual(hm.one_touch(x, V, 0.0), 2 * hm.ncdf(-x / math.sqrt(V)), places=12)
        self.assertEqual(hm.one_touch(-0.01, 0.01), 1.0)
        self.assertEqual(hm.one_touch(0.1, 0.0), 0.0)
        # a drift toward the level raises it, away lowers it
        self.assertGreater(hm.one_touch(0.1, 0.02, 0.02), hm.one_touch(0.1, 0.02, 0.0))
        self.assertLess(hm.one_touch(0.1, 0.02, -0.02), hm.one_touch(0.1, 0.02, 0.0))

    def test_race_limits(self):
        # infinite horizon, a price martingale (m = -V/2): (U - S) / (U - L) whatever the vol
        S, L, U = 3670.0, 3500.0, 3850.0
        a, b = math.log(S / L), math.log(U / S)
        for V in (5.0, 20.0):
            self.assertAlmostEqual(hm.race_first(a, b, V, -V / 2), (U - S) / (U - L), places=9)
        self.assertAlmostEqual(hm.race_first_inf(a, b, 0.0), b / (a + b), places=12)
        # a far upper price: the race is the down-touch alone (an independent closed form)
        for V, m in ((0.01, 0.0), (0.02, -0.01), (0.005, 0.004)):
            self.assertAlmostEqual(hm.race_first(0.05, 5.0, V, m), hm.one_touch(0.05, V, -m), places=6)
        # lower first + upper first + neither = 1, each in [0, 1]
        for V in (0.001, 0.01, 0.1):
            lo, up, nn = hm.race_first(a, b, V, 0.0), hm.race_first(b, a, V, 0.0), hm.race_neither(a, b, V)
            self.assertAlmostEqual(lo + up + nn, 1.0, places=9)
            self.assertTrue(0 <= nn <= 1)
        # time adds probability
        self.assertLess(hm.race_first(a, b, 0.001), hm.race_first(a, b, 0.01))
        self.assertEqual(hm.race_first(0.0, b, 0.01), 1.0)
        self.assertEqual(hm.race_first(a, 0.0, 0.01), 0.0)

    def test_horizon_var(self):
        self.assertAlmostEqual(hm.horizon_var(0.02, None, 100, 126), 0.04, places=12)
        self.assertAlmostEqual(hm.horizon_var(0.02, 0.02, 100, 126), 0.04, places=12)
        # starting above the long run: between the two flat variances, nearer now's early on
        v = hm.horizon_var(0.03, 0.02, 100, 126)
        self.assertTrue(0.04 < v < 0.09)
        self.assertGreater(hm.horizon_var(0.03, 0.02, 10, 126) / 10, hm.horizon_var(0.03, 0.02, 500, 126) / 500)
        self.assertEqual(hm.horizon_var(0.03, 0.02, 0, 126), 0.0)


    def test_one_touch_step(self):
        # no step: the plain touch, whatever the split
        for x, V, m in ((0.05, 0.01, 0.0), (0.12, 0.009, -0.0045), (0.02, 0.01, -0.005)):
            for w in (0.2, 0.6):
                self.assertAlmostEqual(hm.one_touch_step(x, V * w, m * w, 0.0, V * (1 - w), m * (1 - w)),
                                       hm.one_touch(x, V, m), places=6)
        # all before the step, or all after it
        self.assertAlmostEqual(hm.one_touch_step(0.05, 0.01, 0.0, -0.02, 0.0, 0.0), hm.one_touch(0.05, 0.01), places=9)
        self.assertAlmostEqual(hm.one_touch_step(0.05, 0.0, 0.0, -0.02, 0.01, 0.0), hm.one_touch(0.07, 0.01), places=12)
        # a step away lowers it, one toward raises it, one past the level touches
        b = hm.one_touch(0.07, 0.01)
        self.assertLess(hm.one_touch_step(0.07, 0.004, 0.0, -0.02, 0.006, 0.0), b)
        self.assertGreater(hm.one_touch_step(0.07, 0.004, 0.0, 0.02, 0.006, 0.0), b)
        self.assertGreater(hm.one_touch_step(0.02, 1e-6, 0.0, 0.03, 1e-6, 0.0), 0.999)
        self.assertEqual(hm.one_touch_step(0.0, 0.01, 0.0, 0.0, 0.01, 0.0), 1.0)
        # the 2027-01-01 simulation's cases (120k paths: 75.23 / 41.37 / 10.52 / 87.84 / 35.14)
        V = 0.0226 ** 2
        for x, c, mc in ((0.0258, -0.0225, .7523), (0.068, -0.0225, .4137), (0.14, -0.0225, .1052),
                         (0.0187, 0.0225, .8784), (0.11, 0.0225, .3514)):
            self.assertAlmostEqual(hm.one_touch_step(x, V * 8.05, -V * 4.025, c, V * 11.95, -V * 5.975), mc, delta=0.004)


class TestRoll(unittest.TestCase):
    """The Pyth oil index is a futures contract and changes it on known days."""

    def test_the_december_roll_measured_on_the_prints(self):
        cl = f.roll_closes(2026, 12)
        self.assertEqual([c.date().day for c in cl], [7, 8, 9, 10, 11])
        self.assertEqual(f.roll_contracts("BRENT", 2026, 12), ("BZG27", "BZH27"))
        self.assertEqual(f.roll_contracts("WTI", 2026, 12), ("CLF27", "CLG27"))
        # the share of the next contract at 13:00 ET: 3 / 23 / 43 / 62 / 84 % measured
        for d, want in ((7, 0.0), (8, 0.2), (9, 0.4), (10, 0.6), (11, 0.8)):
            ra = f.roll_ahead("BRENT", utc(2026, 12, d, 18), utc(2026, 12, 31, 22))
            self.assertAlmostEqual(ra["done"], want)
        self.assertIsNone(f.roll_ahead("BRENT", utc(2026, 12, 14, 18), utc(2026, 12, 31, 22)))

    def test_january_2027(self):
        # New Year's Day is no business day: the 5th to the 9th are Jan 8, 11-14
        self.assertEqual([c.date().day for c in f.roll_closes(2027, 1)], [8, 11, 12, 13, 14])
        ra = f.roll_ahead("BRENT", utc(2027, 1, 1, 15), utc(2027, 1, 29, 22))
        self.assertEqual((ra["cur"], ra["next"], ra["done"], ra["to"]), ("BZH27", "BZJ27", 0.0, 1.0))
        self.assertAlmostEqual(f.roll_step(ra, 90.26, 88.25), math.log(88.25 / 90.26))
        # part way through, only what is left still steps
        half = f.roll_ahead("BRENT", utc(2027, 1, 12, 15), utc(2027, 1, 29, 22))
        self.assertAlmostEqual(half["done"], 0.4)
        self.assertAlmostEqual(f.roll_step(half, 90.0, 88.0), math.log(88.0 / (0.6 * 90 + 0.4 * 88)))
        self.assertEqual(f.roll_contracts("WTI", 2027, 11), ("CLZ27", "CLF28"))
        self.assertIsNone(f.roll_ahead("GOLD", utc(2027, 1, 1), utc(2027, 1, 29)))
        with self.assertRaises(ValueError):                    # two rolls: nothing here prices it
            f.roll_ahead("WTI", utc(2027, 1, 1), utc(2027, 2, 27))

    def test_the_fair_carries_it(self):
        t, h, lo = (f.parse_market(m) for m in (BRENT_MON, WTI_HIGH, BRENT_LOW))
        r = (7.7, math.log(88.25 / 90.26))
        self.assertAlmostEqual(f.fair(t, 88.25 / 90.26 * 90.0, 0.0226, None, 20.3),
                               f.fair(t, 90.0, 0.0226, None, 20.3, 0.0, r), places=9)
        self.assertLess(f.fair(h, 80.4, 0.0226, None, 20.6, 0.0, r), f.fair(h, 80.4, 0.0226, None, 20.6))
        self.assertGreater(f.fair(lo, 89.7, 0.0226, None, 20.6, 0.0, r), f.fair(lo, 89.7, 0.0226, None, 20.6))
        # a point in time: half at the money less the log drift, sure at the end
        self.assertAlmostEqual(f.fair(t, 87.99, 0.0226, None, 20.3), 0.5 - 0.0203, delta=0.002)
        self.assertEqual((f.fair(t, 88.0, 0.02, None, 0.0), f.fair(t, 87.9, 0.02, None, 0.0)), (1.0, 0.0))


class TestWindowExtremes(unittest.TestCase):
    def test_prints_and_scaled_candles(self):
        T = 1_000_000 * 900.0
        # the perp sits 2% over the index, then rolls level with it: each candle by its own print
        prints = {T + 900: 90.0, T + 1800: 91.0, T + 2700: 90.5}
        rows = [(T, 92.3, 91.0, 91.8), (T + 900, 93.5, 91.5, 92.82), (T + 1800, 91.2, 90.1, 90.5)]
        hi, lo = f.window_extremes(prints, rows, T)
        self.assertAlmostEqual(hi, 93.5 * 91.0 / 92.82)
        self.assertAlmostEqual(lo, 91.0 * 90.0 / 91.8)
        # a print alone past every candle counts; before the window nothing does
        self.assertEqual(f.window_extremes({**prints, T + 3600: 99.0}, rows, T)[0], 99.0)
        self.assertEqual(f.window_extremes({**prints, T - 900: 150.0}, rows, T)[0], hi)
        self.assertIsNone(f.window_extremes({}, rows, T))
        self.assertIsNone(f.window_extremes(prints, [], T))


class TestCalendarAndLimits(unittest.TestCase):
    def test_trading_days_skip_the_weekend(self):
        # Fri 12/18 17:00 ET -> Mon 12/21 17:00 ET: 7 h of Friday + 17 h of Monday
        self.assertAlmostEqual(f.trading_days(utc(2026, 12, 18, 22), utc(2026, 12, 21, 22)), 1.0, places=9)
        self.assertAlmostEqual(f.trading_days(utc(2026, 12, 15, 15), utc(2026, 12, 15, 21)), 0.25, places=9)
        self.assertEqual(f.trading_days(utc(2026, 12, 16), utc(2026, 12, 15)), 0.0)

    def test_release_windows(self):
        wed_830 = utc(2026, 12, 16, 13, 30)          # Wed 08:30 ET
        for k in ("GOLD", "SILVER", "WTI", "BRENT"):
            self.assertIn("data window", f.release_window(wed_830, k))
        wed_1030 = utc(2026, 12, 16, 15, 30)         # Wed 10:30 ET: the EIA report, oil only
        self.assertIn("EIA", f.release_window(wed_1030, "WTI"))
        self.assertIn("EIA", f.release_window(wed_1030, "BRENT"))
        self.assertIsNone(f.release_window(wed_1030, "GOLD"))
        self.assertIsNone(f.release_window(utc(2026, 12, 17, 15, 30), "WTI"))   # a Thursday
        self.assertIsNone(f.release_window(utc(2026, 12, 19, 13, 30), "GOLD"))  # Saturday
        self.assertIn("FOMC", f.release_window(utc(2026, 12, 9, 19, 0), "GOLD"))  # 12/09 14:00 ET
        self.assertIsNone(f.release_window(utc(2026, 12, 10, 19, 0), "GOLD"))
        # 2027, the Fed's calendar as of 12/30/2026: eight meetings, January to November
        self.assertEqual(sum(1 for d in f.FOMC_DAYS if d.year == 2027), 8)
        self.assertIn("FOMC", f.release_window(utc(2027, 1, 27, 19, 0), "WTI"))
        self.assertIn("FOMC", f.release_window(utc(2027, 11, 17, 19, 0), "WTI"))

    def test_limits(self):
        self.assertEqual(f.limits(0.50, 0.48, 0.52), (47, 53))
        self.assertEqual(f.limits(0.50, 0.48, 0.52, 0.0), (48, 52))      # no pad (a year out)
        # a tail: the ask at least twice the fair
        self.assertEqual(f.limits(0.05, 0.04, 0.06), (3, 10))
        # clamped to the book
        self.assertEqual(f.limits(0.005, 0.0, 0.01), (0, 2))
        self.assertEqual(f.limits(0.995, 0.99, 1.0), (98, 100))

    def test_cboe_close(self):
        d, v = f.parse_cboe_close("DATE,OPEN,HIGH,LOW,CLOSE\n12/11/2026,30,31,29,31.2\n12/14/2026,30,31,29,30.58\n")
        self.assertEqual((d, v), (date(2026, 12, 14), 30.58))
        with self.assertRaises(ValueError):
            f.parse_cboe_close("DATE,OPEN,HIGH,LOW,CLOSE\n")
        with self.assertRaises(ValueError):
            f.parse_cboe_close("DATE,CLOSE\n12/14/2026,0.5\n")

    def test_fair_prices_the_race_both_ways(self):
        spec = f.parse_market(GOLD_RACE)
        # a long horizon, no drift: the martingale's (U - S) / (U - L)
        p = f.fair(spec, 3670.0, 0.02, None, 2000.0, 0.0)
        self.assertAlmostEqual(p, 180.0 / 350.0, places=6)
        up = dict(spec, yes="upper")
        self.assertAlmostEqual(f.fair(up, 3670.0, 0.02, None, 2000.0, 0.0), 170.0 / 350.0, places=6)
        # an up drift makes the lower price less likely first
        self.assertLess(f.fair(spec, 3670.0, 0.02, None, 250.0, 0.04), f.fair(spec, 3670.0, 0.02, None, 250.0, 0.0))
        # through a price: decided
        self.assertEqual(f.fair(spec, 3490.0, 0.02, None, 250.0), 1.0)
        self.assertEqual(f.fair(spec, 3860.0, 0.02, None, 250.0), 0.0)
        self.assertEqual(f.fair(up, 3860.0, 0.02, None, 250.0), 1.0)


# ---------------------------------------------------------------------------
# the watch, on fakes
# ---------------------------------------------------------------------------

NOW = utc(2026, 12, 15, 15, 0).timestamp()          # Tue 10:00 ET
COINS = {"GOLD": "xyz:GOLD", "SILVER": "xyz:SILVER", "WTI": "xyz:CL", "BRENT": "xyz:BRENTOIL"}


class FakeKalshi:
    def __init__(self):
        self.markets = {"KXGOLDHIT": [dict(GOLD_RACE)], "KXWHENWTIHIT": [dict(WTI_TOUCH)],
                        "KXBRENTHIT": [dict(BRENT_RACE)]}
        # exact Pyth prints, each quarter hour to NOW
        self.prints = {"KXGOLD15M": 3670.0, "KXWTI15M": 76.86, "KXBRENT15M": 83.2}
        self.print_until = NOW
        self.calls = []

    def __call__(self, path, params):
        self.calls.append((path, dict(params)))
        assert path == "/markets", path
        s = params["series_ticker"]
        if params.get("status") == "open":
            return {"markets": [dict(m) for m in self.markets.get(s, [])]}
        assert params.get("status") == "settled"
        v = self.prints.get(s)
        if v is None:
            return {"markets": []}
        q = int(self.print_until // 900) * 900
        ts = [q - 900 * k for k in range(24) if q - 900 * k >= params["min_close_ts"]]
        return {"markets": [{"close_time": iso(t), "expiration_value": str(v)} for t in ts]}


class FakeHL:
    """trade.xyz: mids now, 1m closes at the prints (perp = print / ratio), weekday 16:00 ET 1h
    candles alternating +-1%, 15m candles alternating +-0.1%."""

    def __init__(self):
        self.mid = {"GOLD": 3671.0, "WTI": 76.86, "BRENT": 83.2, "SILVER": 42.0}
        self.ratio = {"GOLD": 3670.0 / 3671.0, "WTI": 1.0, "BRENT": 1.0, "SILVER": 1.0}
        self.print_px = {"GOLD": 3670.0, "WTI": 76.86, "BRENT": 83.2, "SILVER": 42.0}
        self.spike = {}          # key -> (ts, high or None, low or None) in one 15m candle
        self.drop = set()        # coins missing from the mids

    def _key(self, coin):
        return next(k for k, c in COINS.items() if c == coin)

    def __call__(self, body, timeout=10.0):
        if body["type"] == "metaAndAssetCtxs":
            ks = [k for k in COINS if COINS[k] not in self.drop]
            return [{"universe": [{"name": COINS[k]} for k in ks]},
                    [{"midPx": str(self.mid[k])} for k in ks]]
        assert body["type"] == "candleSnapshot"
        r = body["req"]
        k, a, b = self._key(r["coin"]), r["startTime"] / 1000.0, r["endTime"] / 1000.0
        base = self.print_px[k] / self.ratio[k]
        if r["interval"] == "1m":
            t = int(a // 60) * 60
            out = []
            while t <= b:
                out.append({"t": t * 1000, "c": str(base)})
                t += 60
            return out
        if r["interval"] == "1h":
            out, d, i = [], datetime.fromtimestamp(a, f.ET).date(), 0
            while True:
                t = datetime.combine(d, datetime.min.time().replace(hour=16), f.ET).timestamp()
                if t > b:
                    break
                if t >= a and d.weekday() < 5:
                    out.append({"t": int(t * 1000), "o": str(base * math.exp(0.01 * (i % 2)))})
                    i += 1
                d += timedelta(days=1)
            return out
        assert r["interval"] == "15m"
        out, t, i = [], int(math.ceil(a / 900)) * 900, 0
        while t <= b:
            c = base * math.exp(0.001 * (i % 2))
            h, l_ = c * 1.0005, c * 0.9995
            sp = self.spike.get(k)
            if sp and t <= sp[0] < t + 900:
                h, l_ = (sp[1] or h), (sp[2] or l_)
            out.append({"t": t * 1000, "c": str(c), "h": str(h), "l": str(l_)})
            t += 900
            i += 1
        return out


def cboe(url):
    v = {"GVZ": "30.00", "OVX": "40.00", "VXSLV": "56.00"}[url.split("/")[-1].split("_")[0]]
    return f"DATE,OPEN,HIGH,LOW,CLOSE\n12/11/2026,1,1,1,{v}\n12/14/2026,1,1,1,{v}\n"


class TestWatch(unittest.TestCase):
    G, W, B = GOLD_RACE["ticker"], WTI_TOUCH["ticker"], BRENT_RACE["ticker"]

    def setUp(self):
        self.k, self.hl = FakeKalshi(), FakeHL()
        self.series = ["KXGOLDHIT", "KXWHENWTIHIT", "KXBRENTHIT"]
        self.w = f.HitWatch(self.k, lambda: list(self.series), post=self.hl, get_text=cboe)

    def test_exact_print_basis_spot_and_fairs(self):
        snap = self.w.refresh(NOW)
        self.assertEqual(snap["errors"], [])
        g = snap["feeds"]["GOLD"]
        self.assertAlmostEqual(g["basis"], 3670.0 / 3671.0, places=6)
        self.assertAlmostEqual(g["spot"], 3670.0, places=3)           # the print, moved by the perp
        self.assertEqual(g["print"], 3670.0)
        self.assertAlmostEqual(g["sigma_d"], 0.8 * 0.30 / math.sqrt(252), places=6)   # GVZ x0.8
        self.assertIn("implied GVZ", g["vol_src"])
        self.assertEqual(g["block"], "h10")
        self.assertAlmostEqual(g["sd15"], 0.001, places=6)
        self.assertAlmostEqual(snap["feeds"]["WTI"]["sigma_d"], 0.8 * 0.40 / math.sqrt(252), places=6)
        m = snap["markets"][self.G]
        spec = f.parse_market(GOLD_RACE)
        days = f.trading_days(datetime.fromtimestamp(NOW, UTC), datetime.fromtimestamp(spec["deadline"], UTC))
        want = f.fair(spec, g["spot"], g["sigma_d"], f.LONG_RUN["GOLD"], days, f.DRIFT_ANNUAL["GOLD"])
        self.assertAlmostEqual(m["p"], want, places=5)
        self.assertTrue(0.40 < m["p"] < 0.55, m["p"])                 # near the martingale's 51.4c
        self.assertIsNone(m["why"])
        self.assertTrue(m["p_lo"] < m["p"] < m["p_hi"])
        # NO PAD A YEAR OUT (Jack 2026-11-21): the race closes 381 days on, so it rests at the
        # band's own edges; the WTI touch (May 1) keeps the 1c pad past its band
        self.assertTrue(m["far"])
        self.assertEqual((m["bid_max"], m["ask_min"]),
                         (math.floor(100 * m["p_lo"] + 1e-9), math.ceil(100 * m["p_hi"] - 1e-9)))
        t = snap["markets"][self.W]
        self.assertTrue(0.30 < t["p"] < 0.60, t["p"])                 # WTI $90 by May 1
        self.assertIsNone(t["why"])
        self.assertFalse(t["far"])
        self.assertEqual((t["bid_max"], t["ask_min"]),
                         (math.floor(100 * t["p_lo"] - 1 + 1e-9), math.ceil(100 * t["p_hi"] + 1 - 1e-9)))
        # ...and the race's pad returns inside the year (a day past 12/31/2026), or with it off
        with mock.patch.object(f, "FAR_DAYS", 0.0):
            m0 = self.w.refresh(NOW + 20)["markets"][self.G]
        self.assertFalse(m0["far"])
        self.assertEqual(m0["bid_max"], math.floor(100 * m0["p_lo"] - 1 + 1e-9))
        # the touch band takes the vol -+10% too: wider than the spot shock alone
        self.assertGreater(t["p_hi"] - t["p_lo"], 0.04)
        # the standard fair-file shape, for the scorecard
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "hit_fair.json")
            f.write_status(p, snap)
            import imm_fair_marks
            with open(p, encoding="utf-8") as fh:
                got = imm_fair_marks.extract(json.load(fh))
        self.assertAlmostEqual(got[self.G][0], m["p"], places=6)

    def test_prints_are_read_once_a_quarter_hour(self):
        self.w.refresh(NOW)
        n = sum(1 for _p, q in self.k.calls if q.get("status") == "settled")
        self.w.refresh(NOW + 20)
        self.assertEqual(sum(1 for _p, q in self.k.calls if q.get("status") == "settled"), n)
        self.k.print_until = NOW + 900
        self.w.refresh(NOW + 900 + f.ANCHOR_SETTLE_SECS + 5)
        self.assertGreater(sum(1 for _p, q in self.k.calls if q.get("status") == "settled"), n)

    def test_stand_asides(self):
        # the spot within 0.35 daily sigma of the lower price
        self.hl.mid["GOLD"] = 3500.0 * 1.003 / self.hl.ratio["GOLD"]
        m = self.w.refresh(NOW)["markets"][self.G]
        self.assertIn("within 0.35 daily sigma", m["why"])
        # through it
        self.hl.mid["GOLD"] = 3490.0 / self.hl.ratio["GOLD"]
        self.assertIn("through a price", self.w.refresh(NOW + 20)["markets"][self.G]["why"])
        # the perp came within 0.15% of the upper price since the market opened
        self.hl.mid["GOLD"] = 3671.0
        self.hl.spike["GOLD"] = (NOW - 2 * 3600, 3846.0 / self.hl.ratio["GOLD"], None)
        self.w.ext_at = 0.0
        self.assertIn("possibly touched", self.w.refresh(NOW + 40)["markets"][self.G]["why"])
        # ...but not before it opened (the spike 30 h back, the market opened after it)
        self.hl.spike["GOLD"] = (utc(2026, 12, 14, 20).timestamp(), 3846.0 / self.hl.ratio["GOLD"], None)
        self.w.ext_at = 0.0
        self.assertIsNone(self.w.refresh(NOW + 60)["markets"][self.G]["why"])

    def test_early_close_and_decided(self):
        self.k.markets["KXGOLDHIT"][0]["close_time"] = "2027-03-01T15:00:00Z"
        snap = self.w.refresh(NOW)
        self.assertIn("closes early", snap["markets"][self.G]["why"])
        with mock.patch.object(f, "DECIDED_P", 0.30):
            self.assertIn("decided", self.w.refresh(NOW + 20)["markets"][self.W]["why"])

    def test_fails_closed_without_a_read(self):
        # no perp
        self.hl.drop.add("xyz:GOLD")
        snap = self.w.refresh(NOW)
        self.assertIn("no perp", snap["feeds"]["GOLD"]["err"])
        self.assertIn("no perp", snap["markets"][self.G]["err"])
        self.assertNotIn("p", snap["markets"][self.G])
        # no Pyth print at all: no basis
        k2 = FakeKalshi()
        del k2.prints["KXGOLD15M"]
        w2 = f.HitWatch(k2, lambda: ["KXGOLDHIT"], post=FakeHL(), get_text=cboe)
        snap = w2.refresh(NOW)
        self.assertIn("no settled 15-minute print", snap["markets"][self.G]["err"])
        # the newest print over 80 h old (a feed that stopped printing)
        self.hl.drop.clear()
        self.w.refresh(NOW)
        later = NOW + 81 * 3600
        snap = self.w.refresh(later)
        self.assertIn("h old", snap["feeds"]["GOLD"]["err"])
        self.assertIn("err", snap["markets"][self.G])
        # no vol at all: the implied file gone and the perp's history too short
        k3 = FakeKalshi()
        hl3 = FakeHL()
        real = hl3.__call__

        def short(body, timeout=10.0):
            if body.get("type") == "candleSnapshot" and body["req"]["interval"] == "1h":
                return []
            return real(body, timeout)
        w3 = f.HitWatch(k3, lambda: ["KXGOLDHIT"], post=short, get_text=_no_network)
        snap = w3.refresh(NOW)
        self.assertIn("vol", snap["markets"][self.G]["err"])

    def test_a_restart_in_a_long_closure_finds_the_last_prints(self):
        # 2027-01-01: gold's last print was 16 h old, and a restart left gold and silver dark
        self.k.print_until = NOW - 20 * 3600
        snap = self.w.refresh(NOW)
        self.assertEqual(snap["feeds"]["GOLD"]["print"], 3670.0)
        self.assertIsNone(snap["feeds"]["GOLD"]["err"])
        self.assertIn("p", snap["markets"][self.G])
        n = [q for _p, q in self.k.calls if q.get("series_ticker") == "KXGOLD15M"]
        self.assertEqual(len(n), 2)                       # 6 h back, then BASIS_MAX_AGE_H
        self.assertLess(n[1]["min_close_ts"], n[0]["min_close_ts"])

    def test_realized_vol_when_the_implied_file_fails(self):
        w = f.HitWatch(self.k, lambda: ["KXGOLDHIT"], post=self.hl, get_text=_no_network)
        snap = w.refresh(NOW)
        g = snap["feeds"]["GOLD"]
        self.assertIn("realized", g["vol_src"])
        self.assertTrue(0.008 < g["sigma_d"] < 0.0105, g["sigma_d"])     # +-1% days x0.9
        self.assertIn("p", snap["markets"][self.G])
        self.assertTrue(any("implied GVZ" in e for e in snap["errors"]))

    def test_jump_hold(self):
        self.w.refresh(NOW)
        self.assertIsNone(self.w.snap["feeds"]["GOLD"]["hold_until"])
        self.hl.mid["GOLD"] = 3671.0 * 1.01                           # +1% in 60 s: > 0.35 sigma
        snap = self.w.refresh(NOW + 60)
        self.assertEqual(snap["feeds"]["GOLD"]["hold_until"], NOW + 60 + f.JUMP_HOLD_SECS)

    def test_unread_markets_and_a_new_series(self):
        self.k.markets["KXDXYHIT"] = [dict(DXY)]
        self.k.markets["KXSILVERHIT"] = [dict(GOLD_RACE, ticker="KXSILVERHIT-30DEC272359-40V45-YES",
                                              rules_primary=GOLD_RACE["rules_primary"].replace(
                                                  "$3,500", "$40").replace("$3,850", "$45"),
                                              rules_secondary=GOLD_RACE["rules_secondary"].replace(
                                                  "Metal.Index.1OZGOLD/USD", "Metal.Index.SILVER/USD")
                                              .replace("$3,500", "$40").replace("$3,850", "$45"))]
        self.k.prints["KXSILVER15M"] = 42.0
        snap = self.w.refresh(NOW)
        self.assertNotIn("KXSILVERHIT-30DEC272359-40V45-YES", snap["markets"])
        # the bot meets two KX...HIT names: listed at once, not after META_REFRESH_SECS
        self.series += ["KXDXYHIT", "KXSILVERHIT", "KXNOTAFAMILY"]
        snap = self.w.refresh(NOW + 20)
        self.assertIn("no Pyth feed", snap["markets"][DXY["ticker"]]["err"])
        self.assertNotIn("feed", snap["markets"][DXY["ticker"]])
        s = snap["markets"]["KXSILVERHIT-30DEC272359-40V45-YES"]
        self.assertEqual((s["feed"], s["shape"]), ("SILVER", "race"))
        self.assertIn("p", s)
        self.assertFalse(any(q.get("series_ticker") == "KXNOTAFAMILY" for _p, q in self.k.calls))


JAN = utc(2027, 1, 5, 15, 0).timestamp()            # Tue 10:00 ET, three days before the roll


class FakeMonth(FakeKalshi):
    """Every settled quarter hour back to min_close_ts, in pages of 1,000; `past` overrides."""

    def __init__(self):
        super().__init__()
        self.markets = {"KXWTIHIGHM": [dict(WTI_HIGH)], "KXBRENTLOWM": [dict(BRENT_LOW)],
                        "KXBRENTMON": [dict(BRENT_MON)]}
        self.prints = {"KXWTI15M": 80.0, "KXBRENT15M": 90.0}
        self.print_until, self.past, self.down = JAN, {}, False

    def __call__(self, path, params):
        if params.get("status") == "open" or params["series_ticker"] not in self.prints:
            return super().__call__(path, params)
        self.calls.append((path, dict(params)))
        if self.down and params["limit"] == 1000:
            raise OSError("down")
        s, q = params["series_ticker"], int(self.print_until // 900) * 900
        ts = [t for t in range(q, int(params["min_close_ts"]) - 1, -900)]
        a = int(params.get("cursor") or 0)
        page = ts[a:a + params["limit"]]
        return {"markets": [{"close_time": iso(t), "expiration_value": str(self.past.get((s, t), self.prints[s]))}
                            for t in page],
                "cursor": str(a + len(page)) if a + len(page) < len(ts) else ""}


def futures(url, px=None):
    if "yahoo" not in url:
        return cboe(url).replace("12/14/2026", "01/04/2027")
    sym = url.split("/chart/")[1].split(".NYM")[0]
    px = px or {"CLG27": 80.0, "CLH27": 79.6, "BZH27": 90.0, "BZJ27": 88.0}
    t = [int(JAN) - 7200, int(JAN) - 3600]
    return json.dumps({"chart": {"result": [{"timestamp": t, "indicators": {"quote": [
        {"close": [px[sym], None if sym == "BZJ27" else px[sym]]}]}}]}})


class TestMonthlies(unittest.TestCase):
    H, L, M = WTI_HIGH["ticker"], BRENT_LOW["ticker"], BRENT_MON["ticker"]

    def setUp(self):
        self.k, self.hl = FakeMonth(), FakeHL()
        self.hl.mid.update(WTI=80.0, BRENT=90.0)
        self.hl.print_px.update(WTI=80.0, BRENT=90.0)
        self.text = futures
        self.w = f.HitWatch(self.k, lambda: ["KXWTIHIGHM", "KXBRENTLOWM", "KXBRENTMON"],
                            post=self.hl, get_text=lambda u: self.text(u))

    def test_priced_with_the_roll(self):
        snap = self.w.refresh(JAN)
        self.assertEqual(snap["errors"], [])
        for t in (self.H, self.L, self.M):
            e = snap["markets"][t]
            self.assertIsNone(e["why"], t)
            self.assertTrue(1 <= e["bid_max"] < 100 * e["p"] < e["ask_min"] <= 99, e)
            self.assertIn("->", e["roll"])
        self.assertAlmostEqual(snap["markets"][self.M]["roll_step_pct"], 100 * math.log(88 / 90), places=2)
        with mock.patch.object(f, "ROLL_ENABLE", False):
            flat = self.w.refresh(JAN + 20)["markets"]
        self.assertGreater(flat[self.M]["p"], snap["markets"][self.M]["p"] + 0.05)
        self.assertNotIn("roll", flat[self.M])
        # the strike a point-in-time market sits on is no barrier until the last days
        self.hl.mid["BRENT"] = 88.0
        self.assertIsNone(self.w.refresh(JAN + 40)["markets"][self.M]["why"])
        with mock.patch.object(f, "TERM_NEAR_DAYS", 30.0):
            self.assertIn("within 0.35", self.w.refresh(JAN + 60)["markets"][self.M]["why"])

    def test_no_futures_price_no_quote(self):
        self.text = lambda u: cboe(u).replace("12/14/2026", "01/04/2027") if "cboe" in u else _no_network(u)
        snap = self.w.refresh(JAN)
        for t in (self.H, self.L, self.M):
            self.assertIn("futures prices", snap["markets"][t]["err"])
        self.assertTrue(any("CLG27 CLH27" in e for e in snap["errors"]))
        # after the roll none is needed
        self.k.print_until = self.w.meta_at = 0
        self.k.print_until = utc(2027, 1, 20, 15).timestamp()
        self.text = lambda u: cboe(u).replace("12/14/2026", "01/19/2027") if "cboe" in u else _no_network(u)
        snap = self.w.refresh(utc(2027, 1, 20, 15).timestamp())
        self.assertIn("p", snap["markets"][self.M], snap["markets"][self.M])
        # a broken pair (the contracts 20% apart) is no price either
        w = f.HitWatch(self.k, lambda: ["KXBRENTMON"], post=self.hl, get_text=lambda u: futures(
            u, {"BZH27": 90.0, "BZJ27": 72.0}))
        self.k.print_until = JAN
        snap = w.refresh(JAN)
        self.assertIn("futures prices", snap["markets"][self.M]["err"])
        self.assertTrue(any("90.0 and 72.0" in e for e in snap["errors"]), snap["errors"])

    def test_a_touched_strike_stays_out_all_month(self):
        # Kalshi leaves it open: WTI printed 86.40 on Jan 2, three days back, and is 80 again
        self.k.past[("KXWTI15M", int(utc(2027, 1, 2, 12).timestamp()))] = 86.4
        snap = self.w.refresh(JAN)
        # (the perp's candle high of that quarter hour, scaled by the print: a shade over it)
        self.assertRegex(snap["markets"][self.H]["why"], r"reached 86\.4\d in this window")
        self.assertIsNone(snap["markets"][self.L]["why"])
        # inside a quarter hour, seen on the perp alone: Brent's low
        w = f.HitWatch(self.k, lambda: ["KXBRENTLOWM"], post=self.hl, get_text=futures)
        self.hl.spike["BRENT"] = (utc(2027, 1, 2, 12, 5).timestamp(), None, 85.9)
        self.assertIn("reached 85.90", w.refresh(JAN)["markets"][self.L]["why"])

    def test_no_window_read_no_quote(self):
        self.k.down = True
        snap = self.w.refresh(JAN)
        self.assertIn("high / low not read", snap["markets"][self.H]["err"])
        self.assertIn("p", snap["markets"][self.M])            # a point in time needs none
        self.k.down = False
        self.assertIn("p", self.w.refresh(JAN + f.WINDOW_RETRY_SECS + 1)["markets"][self.H])
        # a read too old for the recent check to overlap
        self.k.down = True
        t = JAN + f.TOUCH_LOOKBACK_H * 3600
        self.k.print_until = t
        self.assertIn("too old", self.w.refresh(t)["markets"][self.H]["err"])

    def test_before_its_window(self):
        m = dict(WTI_HIGH, ticker="KXWTIHIGHM-28FEB27-T86", open_time="2027-01-05T00:00:00Z",
                 close_time="2027-02-01T04:59:59Z", rules_primary=WTI_HIGH["rules_primary"].replace(
                     "on Jan 1, 2027", "on Jan 6, 2027"))
        self.k.markets["KXWTIHIGHM"] = [m]
        self.assertIn("window opens", self.w.refresh(JAN)["markets"][m["ticker"]]["why"])


if __name__ == "__main__":
    unittest.main()
