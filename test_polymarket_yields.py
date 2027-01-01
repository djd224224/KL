"""Unit tests for polymarket_yields.py -- run: python -m unittest test_polymarket_yields"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import random
import tempfile
import unittest
from datetime import date, datetime, timedelta

import polymarket_yields as py

HI, LW, DAY = "tenyc-10yr-hi-mth-01-2027-gte5pt30", "tenyc-10yr-lw-mth-01-2027-lte4pt70", "tenyc-10yr-day-01-08-2027-gte5pt00"
HI_YEAR, LW_YEAR = "thryc-30yr-hi-yr-2027-12-31-gte6pt00", "twoyc-2yr-lw-yr-2027-12-31-lt4pt00"


def et(*a):
    return datetime(*a, tzinfo=py.ET)


TUE = et(2027, 1, 5, 12, 0)


def state(now, **kw):
    """treasury_yield_state.json as the Kalshi bot writes it."""
    d = {"read_at": now.isoformat(), "quotes": {f"US{n}Y": {"y": y, "ts": now.isoformat(), "status": "REG_MKT"}
                                                for n, y in ((2, 4.98), (5, 5.03), (10, 5.20), (30, 5.58))},
         "sigma_bp": {"US2Y": 7.0, "US5Y": 7.0, "US10Y": 6.5, "US30Y": 6.0, "US10Y-US2Y": 4.5}, "sigma_raw_bp": {}, "frozen": {}, "fix_est": {},
         "knobs": {"RELEASE_WINDOWS_ET": "08:25-08:45,09:55-10:10", "QUOTE_TTL_SESSION_MIN": 10.0, "QUOTE_TTL_OFF_MIN": 90.0, "SIGMA_WIDEN": 1.25}}
    return {**d, **kw}


def weekend(now, until=0.0, **kw):
    """fx_event_fair.json, the parts that count."""
    return {"checked_ts": now.timestamp(), "series": {"KXINXEVENT": {}, **{f"KX{n}YRRATEEVENT": {"hold_until": until} for n in (2, 5, 10, 30)}}, **kw}


class TestBets(unittest.TestCase):
    def test_what_a_slug_asks(self):
        for slug, want in ((HI, (10, "hi", date(2027, 1, 1), date(2027, 1, 29), 5.295)), (LW, (10, "lw", date(2027, 1, 1), date(2027, 1, 29), 4.705)),
                           (DAY, (10, "day", date(2027, 1, 8), date(2027, 1, 8), 4.995)),
                           (HI_YEAR, (30, "hi", date(2027, 1, 1), date(2027, 12, 31), 5.995)),
                           (LW_YEAR, (2, "lw", date(2027, 1, 1), date(2027, 12, 31), 3.995)),          # "less than": 4.00 itself is not
                           ("fivyc-5yr-hi-mth-05-2027-gte5pt00", (5, "hi", date(2027, 5, 1), date(2027, 5, 28), 4.995))):       # the 31st is a holiday
            b = py.bet(slug)
            self.assertEqual(b[:4], want[:4], slug)
            self.assertAlmostEqual(b.edge, want[4], msg=slug)

    def test_other_shapes_are_none_of_its(self):
        for slug in ("tenyc-10yr-hi-mth-13-2027-gte5pt30", "tenyc-10yr-day-02-30-2027-gte5pt00", "tenyc-5yr-hi-mth-01-2027-gte5pt30", "tenyc-10yr-hi-mth-01-2027-lte5pt30",
                     "tenyc-10yr-lw-mth-01-2027-gte5pt30", "tenyc-10yr-hi-mth-01-2027-gte5", "tenyc-x", "rdc-boc-2027-03-03-cut25", "sevyc-7yr-hi-mth-01-2027-gte5pt30"):
            self.assertIsNone(py.bet(slug), slug)

    def test_events_and_directions(self):
        self.assertEqual(py.event_of(HI), "tenyc-10yr-hi-mth-01-2027")
        self.assertEqual([py.direction(s) for s in (HI, LW, DAY, HI_YEAR, LW_YEAR)], [1, -1, 1, 1, -1])

    def test_the_bond_markets_holidays_are_the_kalshi_bots(self):
        try:
            import treasury_fair as tf
        except ImportError:
            self.skipTest("numpy is not here")
        self.assertEqual({str(d) for d in tf.HOLIDAYS if str(d) >= "2026-01-01"}, set(py.HOLIDAYS))


class TestClock(unittest.TestCase):
    def test_out_from_midnight_of_the_last_day(self):
        for now, why in ((et(2027, 1, 28, 23, 59), None), (et(2027, 1, 29, 0, 0), "its last day is today"), (et(2027, 1, 30), "its date has passed")):
            self.assertEqual(py.aside(py.bet(HI), now), why)
        self.assertEqual(py.aside(py.bet(DAY), et(2027, 1, 8)), "its last day is today")

    def test_not_before_its_first_330(self):
        feb = py.bet("tenyc-10yr-hi-mth-02-2027-gte5pt30")
        self.assertIsNotNone(py.aside(feb, et(2027, 1, 29, 15, 29)))
        self.assertIsNone(py.aside(feb, et(2027, 1, 29, 15, 31)))         # the next one is Monday, February 1
        self.assertIsNone(py.aside(py.bet(DAY), et(2026, 12, 28)))         # a single day is listed a week ahead

    def test_when_treasuries_are_shut(self):
        for now, want in ((TUE, False), (et(2027, 1, 8, 16, 59), False), (et(2027, 1, 8, 17), True), (et(2027, 1, 9, 12), True),
                          (et(2027, 1, 10, 17, 59), True), (et(2027, 1, 10, 18), False), (et(2027, 1, 18, 12), True), (et(2027, 1, 6, 3), False)):
            self.assertEqual(py.shut(now), want, now)


class TestChance(unittest.TestCase):
    def test_a_single_day(self):
        """Tuesday noon to Friday 3:30: 3.5 hours and three days."""
        b = py.bet(DAY)
        sd = 5.2 * math.sqrt(3.5 / 24 + 3)
        self.assertAlmostEqual(py.chance(b, 5.10, 5.2, TUE), 0.5 * math.erfc(-10.5 / sd / math.sqrt(2)))
        self.assertAlmostEqual(py.chance(b, 4.995, 5.2, TUE), 0.5)

    def test_reached_is_certain_and_further_is_less_likely(self):
        b = py.bet(HI)
        self.assertEqual(py.chance(b, 5.30, 5.2, TUE), 1.0)
        ps = [py.chance(b, y, 5.2, TUE) for y in (5.25, 5.20, 5.10, 5.00)]
        self.assertEqual(ps, sorted(ps, reverse=True))
        low = py.chance(py.bet("tenyc-10yr-lw-mth-01-2027-lte5pt10"), 5.20, 5.2, TUE)
        self.assertAlmostEqual(low, py.chance(b, 5.20, 5.2, TUE))           # as far down as 5.30 is up

    def test_against_a_walk_that_is_looked_at_once_a_day(self):
        rnd, b, now = random.Random(7), py.bet(HI), et(2027, 1, 5, 9, 30)
        first, days = py._next(now)[1], py._days_after(date(2027, 1, 5), b.last)
        self.assertEqual((round(first, 4), days), (0.25, 17))               # without the 18th, a holiday
        for y in (5.25, 5.15, 5.05):
            hit, n = 0, 5000
            for _ in range(n):
                x = y + rnd.gauss(0, 0.052 * math.sqrt(first))
                for _ in range(days):
                    if x >= b.edge:
                        break
                    x += rnd.gauss(0, 0.052)
                hit += x >= b.edge
            self.assertAlmostEqual(py.chance(b, y, 5.2, now), hit / n, delta=0.02)

    def test_after_330_the_next_look_is_a_day_away(self):
        self.assertEqual(py._next(et(2027, 1, 5, 15, 31)), (date(2027, 1, 6), 1.0))
        self.assertEqual(py._next(et(2027, 1, 15, 16)), (date(2027, 1, 19), 1.0))         # a long weekend moves it one day's worth
        self.assertEqual(py._next(et(2027, 1, 5, 15, 29))[1], py.MIN_STEP)
        self.assertIsNone(py.chance(py.bet(DAY), 5.0, 5.2, et(2027, 1, 8, 15, 31)))

    def test_with_one_look_left_a_month_is_a_single_day(self):
        eve = et(2027, 1, 28, 16, 0)
        self.assertAlmostEqual(py.chance(py.bet(HI), 5.25, 5.2, eve), 0.5 * math.erfc(4.5 / 5.2 / math.sqrt(2)))


class TestYields(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.y, self.now = py.Yields(), TUE

    def write(self, name, obj, text=None):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text if text is not None else json.dumps(obj))
        os.utime(path, (self.now.timestamp(), self.now.timestamp()))
        self.y.read(self.dir)

    def why(self, slug=HI, now=None, **kw):
        """Why there is no price with this state, or ''."""
        now = now or TUE
        self.now += timedelta(seconds=1)
        self.write(py.Yields.STATE, state(now, **kw))
        return self.y.price(slug, now)[2]

    def test_a_price(self):
        self.assertEqual(self.y.price(HI, TUE), (None, 0.0, "no live yield from the Kalshi bot"))
        self.write(py.Yields.STATE, state(TUE))
        p, ts, why = self.y.price(HI, TUE)
        self.assertEqual((p, ts, why), (py.chance(py.bet(HI), 5.20, 5.2, TUE), TUE.timestamp(), ""))      # 6.5 without its widening

    def test_the_measured_move_comes_first(self):
        self.write(py.Yields.STATE, state(TUE, sigma_raw_bp={"US10Y": 7.5}))
        self.assertEqual(self.y.price(HI, TUE)[0], py.chance(py.bet(HI), 5.20, 7.5, TUE))
        self.assertEqual(self.y.state["sigma"]["US2Y"], 5.6)

    def test_an_old_yield_is_no_yield(self):
        for read, traded, want in ((180, 600, ""), (181, 0, "no live yield from the Kalshi bot"), (0, 601, "its yield has not traded lately")):
            at = lambda s: (TUE - timedelta(seconds=s)).isoformat()
            self.assertEqual(self.why(read_at=at(read), quotes={"US10Y": {"y": 5.20, "ts": at(traded)}}), want)
        night, old = et(2027, 1, 5, 22, 0), {"US10Y": {"y": 5.20, "ts": et(2027, 1, 5, 20, 31).isoformat()}}
        self.assertEqual(self.why(now=night, quotes=old), "")                # overnight it trades less often

    def test_the_minutes_when_data_comes_out(self):
        for h, m, want in ((8, 24, ""), (8, 25, "data comes out now"), (8, 44, "data comes out now"), (8, 45, ""), (10, 0, "data comes out now")):
            self.assertEqual(self.why(now=et(2027, 1, 5, h, m)), want, (h, m))
        self.assertEqual(self.y.price(HI, et(2027, 1, 5, 10, 0), steady=True)[2], "")          # a ranking looks past them

    def test_a_fast_move(self):
        until = {"US10Y": (TUE + timedelta(minutes=5)).isoformat(), "US2Y": TUE.isoformat()}
        self.assertEqual((self.why(frozen=until), self.why("twoyc-2yr-hi-mth-01-2027-gte5pt10", frozen=until)), ("its yield is moving fast", ""))

    def test_at_the_strike(self):
        at = lambda y: {"US10Y": {"y": y, "ts": TUE.isoformat()}}
        for y, want in ((5.274, ""), (5.276, "its yield is at the strike"), (5.314, "its yield is at the strike")):
            self.assertEqual(self.why(quotes=at(y)), want, y)
        self.assertEqual(self.why(quotes=at(5.33)), "as good as decided")
        later = "tenyc-10yr-day-01-15-2027-gte5pt00"
        self.assertEqual((self.why(DAY, quotes=at(5.0)), self.why(later, quotes=at(5.0))), ("its yield is at the strike", ""))

    def test_the_days_own_330(self):
        """It reached the strike at 3:30 and came back: Treasury's curve may have it."""
        late = et(2027, 1, 5, 16, 0)
        for y, want in ((5.27, ""), (5.28, "today's 3:30 yield was at the strike or past it"), (5.35, "today's 3:30 yield was at the strike or past it")):
            self.assertEqual(self.why(now=late, fix_est={"US10Y": ["2027-01-05", y]}), want, y)
        self.assertEqual(self.why(now=late, fix_est={"US10Y": ["2026-12-31", 5.35]}), "")      # before its month
        self.assertEqual(self.why("tenyc-10yr-lw-mth-01-2027-lte5pt10", now=late, fix_est={"US10Y": ["2027-01-05", 5.11]}),
                         "today's 3:30 yield was at the strike or past it")

    def test_while_treasuries_are_shut(self):
        sat, old = et(2027, 1, 9, 12), {"US10Y": {"y": 5.20, "ts": et(2027, 1, 8, 16, 59).isoformat()}}
        alone = "Treasuries are shut and nobody watches the S&P"
        self.assertEqual(self.why(now=sat, quotes=old), alone)
        for w, want in ((weekend(sat), ""), (weekend(sat - timedelta(seconds=181)), alone), (weekend(sat, sat.timestamp() + 1), "the S&P moved while Treasuries are shut"),
                        ({"checked_ts": sat.timestamp(), "series": {"KX10YRRATEEVENT": {}}}, alone),
                        ({"checked_ts": sat.timestamp(), "series": {"KXINXEVENT": {}, "KX2YRRATEEVENT": {}}}, alone)):
            self.now += timedelta(seconds=1)
            self.write(py.Yields.WEEKEND, w)
            self.assertEqual(self.why(now=sat, quotes=old), want)
        self.assertEqual(self.y.price(HI, sat, steady=True)[2], "")

    def test_decided(self):
        self.assertEqual(self.why("tenyc-10yr-hi-mth-01-2027-gte6pt00"), "as good as decided")
        self.assertEqual(self.y.price("tenyc-10yr-hi-mth-01-2027-gte6pt00", TUE, steady=True)[2], "as good as decided")

    def test_a_ranking_still_goes_by_a_yield_of_half_an_hour_ago(self):
        self.write(py.Yields.STATE, state(TUE))
        for s, want in ((1799, ""), (1801, "no live yield from the Kalshi bot")):
            self.assertEqual(self.y.price(HI, TUE + timedelta(seconds=s), steady=True)[2], want)

    def test_half_a_file_keeps_the_last(self):
        self.write(py.Yields.STATE, state(TUE))
        for text in ("{", "[]", '{"read_at": "x"}', "null"):
            self.now += timedelta(seconds=1)
            self.write(py.Yields.STATE, None, text)
            self.assertEqual(self.y.price(HI, TUE)[2], "", text)
        self.y.read(os.path.join(self.dir, "none"))
        self.assertEqual(self.y.price(HI, TUE)[2], "")


class TestLadder(unittest.TestCase):
    def setUp(self):
        self.asked, self.rows = [], {}

    def get(self, path, params):
        self.asked.append(params["event_ticker"])
        rows = self.rows[params["event_ticker"]]
        if isinstance(rows, Exception):
            raise rows
        return {"markets": rows}

    @staticmethod
    def row(strike, bid, ask, size=100, up=True, **kw):
        return {"status": "active", "strike_type": "greater" if up else "less", "floor_strike" if up else "cap_strike": strike,
                "yes_bid_dollars": str(bid), "yes_ask_dollars": str(ask), "yes_bid_size_fp": str(size), "yes_ask_size_fp": str(size), **kw}

    def test_a_bid_under_what_an_easier_strike_sells_for(self):
        """Kalshi's 'above 5.29' is our 'at or above 5.30'."""
        self.rows["KX10YRDIRHM-27JAN29H"] = [self.row(5.19, 0.60, 0.66), self.row(5.29, 0.40, 0.48), self.row(5.49, 0.10, 0.18)]
        slugs = ["tenyc-10yr-hi-mth-01-2027-gte" + k for k in ("5pt30", "5pt40", "5pt50", "5pt60")] + [DAY, HI_YEAR]
        got = py.ladder_limits(slugs, self.get, 50)
        self.assertEqual(self.asked, ["KX10YRDIRHM-27JAN29H"])
        self.assertEqual(got, dict(zip(slugs, ((0.48, 0.40), (0.48, 0.10), (0.18, 0.10), (0.18, None)))))

    def test_lows_run_the_other_way(self):
        self.rows["KX10YRDIRLM-27JAN29L"] = [self.row(4.71, 0.05, 0.12, up=False), self.row(4.91, 0.20, 0.28, up=False)]
        slugs = ["tenyc-10yr-lw-mth-01-2027-lte" + k for k in ("4pt70", "4pt80", "4pt90", "5pt00")]
        self.assertEqual(py.ladder_limits(slugs, self.get, 50), dict(zip(slugs, ((0.12, 0.05), (0.28, 0.05), (0.28, 0.20), (None, 0.20)))))

    def test_what_is_too_small_shut_or_of_another_kind_says_nothing(self):
        self.rows["KX10YRDIRHM-27JAN29H"] = [self.row(5.29, 0.40, 0.48, size=49), self.row(5.29, 0.40, 0.48, status="closed"), self.row(5.29, 0.40, 0.48, up=False),
                                             self.row(5.29, 0, 1.0)]
        self.assertEqual(py.ladder_limits([HI], self.get, 50), {HI: (None, None)})

    def test_a_read_that_fails_leaves_the_others(self):
        self.rows = {"KX10YRDIRHM-27JAN29H": RuntimeError("429"), "KX10YRDIRLM-27JAN29L": [self.row(4.71, 0.05, 0.12, up=False)], "KX5YRDIRHM-27JAN29H": []}
        self.assertEqual(py.ladder_limits([HI, LW, "fivyc-5yr-hi-mth-01-2027-gte5pt15"], self.get, 50), {LW: (0.12, 0.05)})


if __name__ == "__main__":
    unittest.main()
