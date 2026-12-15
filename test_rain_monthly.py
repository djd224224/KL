#!/usr/bin/env python3
"""Unit tests for rain_monthly.py — run: python -m unittest test_rain_monthly
All network access is monkeypatched; no test touches IEM/ACIS/NWS/Kalshi."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import math
import random
import unittest
from datetime import datetime, timedelta, timezone

import pytz

import rain_monthly as rm


# MODEL GUIDANCE (2026-11-28) reads Open-Meteo: no test here touches it unless it says so
_NO_MODEL = None
_REAL_FETCH_MODEL_DAYS = rm.fetch_model_days


def setUpModule():
    global _NO_MODEL
    from unittest import mock
    _NO_MODEL = mock.patch.object(rm, "fetch_model_days", lambda c, n: {})
    _NO_MODEL.start()


def tearDownModule():
    _NO_MODEL.stop()


class TestParsePrecip(unittest.TestCase):
    def test_values(self):
        self.assertEqual(rm.parse_precip("T"), 0.0)
        self.assertEqual(rm.parse_precip(0.0001), 0.0)   # IEM trace marker
        self.assertEqual(rm.parse_precip("1.20A"), 1.20)  # ACIS accum flag
        self.assertEqual(rm.parse_precip("0.25"), 0.25)
        self.assertEqual(rm.parse_precip(0.25), 0.25)
        self.assertIsNone(rm.parse_precip("M"))
        self.assertIsNone(rm.parse_precip(None))
        self.assertIsNone(rm.parse_precip(""))


class TestDurations(unittest.TestCase):
    def test_hours(self):
        self.assertEqual(rm._iso_duration_hours("PT6H"), 6.0)
        self.assertEqual(rm._iso_duration_hours("PT4H"), 4.0)
        self.assertEqual(rm._iso_duration_hours("P1DT6H"), 30.0)

    def test_split_drops_elapsed(self):
        tz = pytz.timezone("US/Eastern")
        now = datetime(2026, 7, 28, 18, 0, tzinfo=timezone.utc)
        t0 = datetime(2026, 7, 28, 12, 0, tzinfo=timezone.utc)  # 6h period,
        parts = list(rm._split_local_days(t0, 12.0, tz, now))   # half elapsed
        total = sum(f for _d, f in parts)
        self.assertAlmostEqual(total, 0.5, places=3)            # half survives
        self.assertTrue(all(d == "2026-07-28" for d, _f in parts))

    def test_split_crosses_local_midnight(self):
        tz = pytz.timezone("US/Eastern")
        now = datetime(2026, 7, 28, 0, 0, tzinfo=timezone.utc)
        t0 = datetime(2026, 7, 29, 2, 0, tzinfo=timezone.utc)   # 10pm ET ->
        parts = dict(rm._split_local_days(t0, 6.0, tz, now))    # 4am ET
        self.assertAlmostEqual(parts["2026-07-28"], 2 / 6, places=3)
        self.assertAlmostEqual(parts["2026-07-29"], 4 / 6, places=3)


class TestEffectiveMtd(unittest.TestCase):
    def setUp(self):
        self._orig = (rm.fetch_cli_state, rm.fetch_iem_daily, rm.fetch_pday)
        self.now = datetime(2026, 7, 28, 23, 0, tzinfo=timezone.utc)  # 7pm ET

    def tearDown(self):
        rm.fetch_cli_state, rm.fetch_iem_daily, rm.fetch_pday = self._orig

    def test_gap_days_and_pday(self):
        # CLI through 7/26; obs 7/27 (0.30) is a gap day; today pday 0.10
        rm.fetch_cli_state = lambda c, y, m: {
            "mtd": 2.00, "date": "2026-07-26", "day_precip": 0.0}
        rm.fetch_iem_daily = lambda c, y, m: {
            "2026-07-26": 0.50, "2026-07-27": 0.30, "2026-07-28": 0.10}
        rm.fetch_pday = lambda c: (0.10, "2026-07-28T18:53:00")
        out = rm.effective_mtd("MIA", 2026, 7, self.now)
        self.assertAlmostEqual(out["mtd"], 2.40)      # 2.00 + .30 gap + .10 pday
        self.assertAlmostEqual(out["obs_added"], 0.40)

    def test_same_day_cli_double_count_guard(self):
        # Evening CLI for today already counted 0.05; pday now 0.12 ->
        # only the 0.07 beyond the report adds
        rm.fetch_cli_state = lambda c, y, m: {
            "mtd": 3.97, "date": "2026-07-28", "day_precip": 0.05}
        rm.fetch_iem_daily = lambda c, y, m: {}
        rm.fetch_pday = lambda c: (0.12, "2026-07-28T22:53:00")
        out = rm.effective_mtd("NYC", 2026, 7, self.now)
        self.assertAlmostEqual(out["mtd"], 4.04)
        self.assertFalse(out["stale"])

    def test_fresh_month_obs_only(self):
        rm.fetch_cli_state = lambda c, y, m: {"mtd": None, "date": None,
                                              "day_precip": None}
        rm.fetch_iem_daily = lambda c, y, m: {"2026-07-27": 0.20}
        rm.fetch_pday = lambda c: (0.05, "t")
        out = rm.effective_mtd("MIA", 2026, 7, self.now)
        self.assertAlmostEqual(out["mtd"], 0.25)

    def test_stale_cli_flag(self):
        rm.fetch_cli_state = lambda c, y, m: {
            "mtd": 1.0, "date": "2026-07-20", "day_precip": 0.0}
        rm.fetch_iem_daily = lambda c, y, m: {}
        rm.fetch_pday = lambda c: (0.0, "t")
        out = rm.effective_mtd("MIA", 2026, 7, self.now)
        self.assertTrue(out["stale"])


class TestSegments(unittest.TestCase):
    def test_missing_filtering(self):
        hist = {2001: [0.1] * 31,
                2002: [0.1] * 20 + [None] * 11,        # too many missing
                2003: [0.2] * 30 + [None]}             # one missing -> 0.0
        segs = rm.build_segments(hist, 29, 31)
        self.assertEqual(len(segs), 2)                 # 2002 dropped
        self.assertEqual(segs[1], [0.2, 0.2, 0.0])


class TestHistoryFromAcis(unittest.TestCase):
    """An ACIS date range returns every day between its ends; history keeps the
    target month only (2026-11-28: a scratch backtest that skipped this priced
    July in Seattle on December history and overstated its skill ~2x)."""

    def _reply(self, sdate, edate, val="0.10"):
        d, end, rows = datetime.strptime(sdate, "%Y-%m-%d"), datetime.strptime(edate, "%Y-%m-%d"), []
        while d <= end:
            rows.append([d.strftime("%Y-%m-%d"), "0.50" if d.month == 12 else val])
            d += timedelta(days=1)
        return {"data": rows}

    def test_only_the_target_month(self):
        h = rm.history_from_acis(self._reply("1990-07-01", "1992-07-31"), 7)
        self.assertEqual(sorted(h), [1990, 1991, 1992])
        self.assertTrue(all(len(v) == 31 and v == [0.1] * 31 for v in h.values()))   # no December 0.50s
        self.assertEqual(sorted(rm.history_from_acis(self._reply("1990-07-01", "1992-07-31"), 12)), [1990, 1991])

    def test_year_bounds_and_february(self):
        h = rm.history_from_acis(self._reply("1990-01-01", "1996-12-31"), 2, 1991, 1995)
        self.assertEqual(sorted(h), [1991, 1992, 1993, 1994, 1995])
        self.assertEqual((len(h[1992]), len(h[1993])), (29, 28))

    def test_fetch_history_reads_through_it(self):
        from unittest import mock
        reply = self._reply("1980-07-01", "2025-07-31")
        with mock.patch.object(rm, "cached_get_json", lambda key, ttl, fn: reply):
            h = rm.fetch_history("MIA", 7)
        end = datetime.now(timezone.utc).year - 1
        self.assertEqual(h, rm.history_from_acis(reply, 7, end - rm.HIST_YEARS + 1, end))
        self.assertTrue(all(v == [0.1] * 31 for v in h.values()))
        self.assertEqual(max(h), min(end, 2025))


class TestPricing(unittest.TestCase):
    def test_price_rungs(self):
        totals = sorted([0.0, 0.5, 1.0, 2.0])
        p = rm.price_rungs(4.0, totals, [3.0, 4.2, 5.0, 7.0])
        self.assertEqual(p[3.0], 1.0)                  # already crossed
        self.assertEqual(p[4.2], 0.75)                 # needs >0.2
        self.assertEqual(p[5.0], 0.25)                 # needs STRICTLY >1.0:
        #   only the 2.0 sample crosses (1.0 exactly -> total 5.0 -> NO)
        self.assertEqual(p[7.0], 0.0)
        for a, b in zip([3.0, 4.2, 5.0, 7.0][:-1], [4.2, 5.0, 7.0]):
            self.assertGreaterEqual(p[a], p[b])        # monotone

    def test_empty_totals(self):
        p = rm.price_rungs(4.0, [], [3.0, 5.0])
        self.assertEqual(p[3.0], 1.0)
        self.assertEqual(p[5.0], 0.0)

    def test_draw_day_forecast_scales(self):
        rng = random.Random(7)
        wet = {"qpf_in": 1.0, "pop": 0.9}
        dry = {"qpf_in": 0.01, "pop": 0.1}
        wet_mean = sum(rm._draw_day(wet, 1.0, rng) for _ in range(4000)) / 4000
        dry_mean = sum(rm._draw_day(dry, 1.0, rng) for _ in range(4000)) / 4000
        self.assertGreater(wet_mean, 0.7)              # ~= QPF 1.0
        self.assertLess(abs(wet_mean - 1.0), 0.25)
        self.assertLess(dry_mean, 0.05)


class TestFeesAndParsing(unittest.TestCase):
    def test_taker_fee(self):
        # 10 contracts at 50c: 0.07*10*0.25 = $0.175 -> ceil $0.18 -> 1.8c/ct
        self.assertAlmostEqual(rm.taker_fee_cents(50, 10), 1.8)
        # cheap tails are near-free: 5c, 10 contracts: 0.07*10*0.0475=$0.03325
        self.assertAlmostEqual(rm.taker_fee_cents(5, 10), 0.4)  # ceil $0.04

    def test_parse_event_month(self):
        self.assertEqual(rm.parse_event_month("KXRAINMIAM-26JUL"), (2026, 7))
        self.assertEqual(rm.parse_event_month("KXRAINSTPM-26AUG"), (2026, 8))
        self.assertIsNone(rm.parse_event_month("BADTICKER"))


def _market(strike, bid, ask, bid_sz=100, ask_sz=100, ticker="KXRAINMIAM-26JUL-5"):
    return {"ticker": ticker, "floor_strike": strike,
            "yes_bid_dollars": f"{bid/100:.4f}", "yes_ask_dollars": f"{ask/100:.4f}",
            "yes_bid_size_fp": str(bid_sz), "yes_ask_size_fp": str(ask_sz)}


class TestEvaluate(unittest.TestCase):
    def test_buy_yes_on_edge(self):
        row = rm.evaluate_market(_market(5, 27, 28), 0.45, 4.83, False, {})
        self.assertEqual(row["action"], "BUY_YES")
        self.assertEqual(row["px"], 28)
        self.assertGreaterEqual(row["yes_edge"], rm.MIN_EDGE_YES)

    def test_buy_no_on_edge(self):
        row = rm.evaluate_market(_market(5, 27, 28), 0.10, 4.0, False, {})
        self.assertEqual(row["action"], "BUY_NO")
        self.assertEqual(row["px"], 100 - 27)

    def test_no_action_inside_threshold(self):
        row = rm.evaluate_market(_market(5, 27, 28), 0.30, 4.0, False, {})
        self.assertIsNone(row["action"])

    def test_boundary_guard(self):
        row = rm.evaluate_market(_market(5, 27, 28), 0.45, 4.98, False, {})
        self.assertIsNone(row["action"])
        self.assertTrue(any("BOUNDARY" in w for w in row["why"]))

    def test_crossed_no_action(self):
        row = rm.evaluate_market(_market(5, 99, 100), 1.0, 5.5, False, {})
        self.assertIsNone(row["action"])
        self.assertIn("crossed", row["why"])

    def test_wide_book_guard(self):
        row = rm.evaluate_market(_market(5, 10, 40), 0.45, 4.0, False, {})
        self.assertIsNone(row["action"])

    def test_stale_cli_guard(self):
        row = rm.evaluate_market(_market(5, 27, 28), 0.45, 4.0, True, {})
        self.assertIsNone(row["action"])

    def test_position_cap_shrinks_and_blocks(self):
        pos = {"KXRAINMIAM-26JUL-5": rm.MAX_POS - 3}
        row = rm.evaluate_market(_market(5, 27, 28), 0.45, 4.0, False, pos)
        self.assertEqual(row["action"], "BUY_YES")
        self.assertEqual(row["size"], 3)               # room to cap only
        pos = {"KXRAINMIAM-26JUL-5": rm.MAX_POS}
        row = rm.evaluate_market(_market(5, 27, 28), 0.45, 4.0, False, pos)
        self.assertIsNone(row["action"])               # at cap

    def test_book_size_caps_order(self):
        row = rm.evaluate_market(_market(5, 27, 28, ask_sz=4), 0.45, 4.0,
                                 False, {})
        self.assertEqual(row["size"], 4)


class TestSimulate(unittest.TestCase):
    def setUp(self):
        self._orig = (rm.fetch_history, rm.fetch_forecast_days)

    def tearDown(self):
        rm.fetch_history, rm.fetch_forecast_days = self._orig

    def test_forecast_injection_raises_totals(self):
        # dry climatology, wet 3-day forecast -> totals reflect forecast
        rm.fetch_history = lambda c, m: {y: [0.0] * 31 for y in range(1990, 2020)}
        now = datetime(2026, 7, 28, 20, 0, tzinfo=timezone.utc)
        wet = {f"2026-07-{d}": {"qpf_in": 1.0, "pop": 0.95, "complete": True}
               for d in (28, 29, 30, 31)}
        rm.fetch_forecast_days = lambda c, n: wet
        sim = rm.simulate_remaining("MIA", 2026, 7, now, n_samples=3000,
                                    rng=random.Random(1))
        med = sim["totals"][len(sim["totals"]) // 2]
        self.assertGreater(med, 1.5)                   # several wet days land
        rm.fetch_forecast_days = lambda c, n: {}
        sim_dry = rm.simulate_remaining("MIA", 2026, 7, now, n_samples=1000,
                                        rng=random.Random(1))
        self.assertEqual(sim_dry["totals"][-1], 0.0)   # pure dry climatology

    def test_future_month_uses_full_month(self):
        rm.fetch_history = lambda c, m: {y: [0.1] * 31 for y in range(1990, 2020)}
        rm.fetch_forecast_days = lambda c, n: {}
        now = datetime(2026, 7, 28, 20, 0, tzinfo=timezone.utc)
        sim = rm.simulate_remaining("MIA", 2026, 8, now, n_samples=500,
                                    rng=random.Random(2))
        self.assertAlmostEqual(sim["totals"][0], 3.1, places=5)  # 31 x 0.1


class TestModelGuide(unittest.TestCase):
    """Jack 2026-11-28: "Yes, build it" -- the days past the NWS horizon a GFS /
    ECMWF run covers come from that run w.p. model_guide_weight(lead)."""

    def setUp(self):
        from unittest import mock
        self.mock = mock
        self._orig = (rm.fetch_history, rm.fetch_forecast_days, rm.fetch_model_days)
        rm.fetch_history = lambda c, m: {y: [0.0] * 31 for y in range(1990, 2020)}
        rm.fetch_forecast_days = lambda c, n: {}
        self.now = datetime(2026, 11, 28, 14, 0, tzinfo=timezone.utc)   # MIA: Nov 28 local

    def tearDown(self):
        rm.fetch_history, rm.fetch_forecast_days, rm.fetch_model_days = self._orig

    def test_lead_weights(self):
        self.assertEqual(rm._parse_lead_weights("15:0.4,8:1.0"), [(8, 1.0), (15, 0.4)])
        self.assertEqual(rm._parse_lead_weights(""), [])
        self.assertEqual(rm._parse_lead_weights("8:1.7"), [(8, 1.0)])      # clipped
        with self.mock.patch.object(rm, "MODEL_GUIDE_WEIGHTS", [(8, 1.0), (15, 0.4)]):
            self.assertEqual([rm.model_guide_weight(L) for L in (1, 8, 9, 15, 16)], [1.0, 1.0, 0.4, 0.4, 0.0])

    def test_hourly_to_local_days(self):
        # each value is the hour ENDING at its GMT stamp; US/Eastern is GMT-5 in December
        times = [f"2026-12-01T{h:02d}:00" for h in range(1, 24)] + [f"2026-12-02T{h:02d}:00" for h in range(0, 24)]
        vals = [0.1] * len(times)
        d = rm.model_days_from_hourly(times, vals, "US/Eastern")
        # Dec 1 local = 05Z Dec 1 .. 05Z Dec 2: 24 hours, complete; Nov 30 local has 4, Dec 2 local 19: dropped
        self.assertEqual(sorted(d), ["2026-12-01"])
        self.assertAlmostEqual(d["2026-12-01"], 2.4)
        # an hour past max_hours from the first stamp is a gap: Dec 1 local ends 05Z Dec 2, 28 h in
        self.assertEqual(rm.model_days_from_hourly(times, vals, "US/Eastern", max_hours=28), d)
        self.assertEqual(rm.model_days_from_hourly(times, vals, "US/Eastern", max_hours=27), {})
        vals[10] = None                                  # a gap leaves the day out
        self.assertEqual(rm.model_days_from_hourly(times, vals, "US/Eastern"), {})

    def _sim(self, model, weights=((15, 1.0),), seed=3, n=2000):
        rm.fetch_model_days = lambda c, now: model
        with self.mock.patch.object(rm, "MODEL_GUIDE_WEIGHTS", list(weights)):
            return rm.simulate_remaining("MIA", 2026, 12, self.now, n_samples=n, rng=random.Random(seed))

    def test_a_wet_run_past_the_nws_horizon_lifts_the_month(self):
        wet = {"gfs_seamless": {f"2026-12-{d:02d}": 1.0 for d in range(3, 9)}}       # 6 wet days, leads 5-10
        mean = lambda sim: sum(sim["totals"]) / len(sim["totals"])
        sim = self._sim(wet)
        self.assertEqual(sim["model_days"], 6)
        self.assertEqual((sim["models"], sim["model_scale"]), (["gfs_seamless"], 1.0))
        self.assertAlmostEqual(mean(sim), 6.0, delta=0.3)       # 6 x 1.0 x a mean-one model error
        # the error is shared over the scenario's model days and has MODEL_GUIDE_SIGMA's spread
        med = sim["totals"][len(sim["totals"]) // 2]
        self.assertAlmostEqual(med, 6.0 * math.exp(-rm.MODEL_GUIDE_SIGMA ** 2 / 2), delta=0.35)
        # weight 0 past lead 8: only leads 5-8 (Dec 3-6) count
        sim = self._sim(wet, weights=((8, 1.0),))
        self.assertEqual(sim["model_days"], 4)
        self.assertAlmostEqual(mean(sim), 4.0, delta=0.25)
        # half weight: on average half the days
        sim = self._sim(wet, weights=((15, 0.5),), n=4000)
        self.assertAlmostEqual(mean(sim), 3.0, delta=0.2)
        # the station's scale (the desert's 0.65) multiplies the runs' totals
        with self.mock.patch.object(rm, "MODEL_GUIDE_STATION_SCALE", {"MIA": 0.5}):
            sim = self._sim(wet)
        self.assertEqual(sim["model_scale"], 0.5)
        self.assertAlmostEqual(mean(sim), 3.0, delta=0.2)

    def test_station_scale_keys(self):
        self.assertEqual(rm.MODEL_GUIDE_STATION_SCALE, {"LAS": 0.65, "PHX": 0.65, "ABQ": 0.65})
        self.assertEqual([rm.model_guide_station_scale(k) for k in ("CLIPHX", "PHX", "CLILAS", "CLIMIA", "MIA")],
                         [0.65, 0.65, 0.65, 1.0, 1.0])
        self.assertEqual(rm._parse_key_floats("gfs_seamless:114, X:2,bad"), {"gfs_seamless": 114.0, "X": 2.0})
        self.assertEqual(rm.MODEL_GUIDE_MAX_HOURS, {"gfs_seamless": 114.0})
        # FORECAST ALONE (Jack 2026-12-15: "(11 days)"): a run's day to 11 days out, history
        # after, and every NWS day its draw; RMM_FORECAST_ALONE=0 brings back the fitted mix
        self.assertTrue(rm.FORECAST_ALONE)
        self.assertEqual((rm.FORECAST_WEIGHT, rm.MODEL_GUIDE_WEIGHTS), (1.0, [(11, 1.0)]))
        self.assertEqual([rm.model_guide_weight(L) for L in (0, 5, 9, 11, 12, 15)], [1.0] * 4 + [0.0] * 2)
        self.assertEqual(rm._parse_lead_weights(rm.MODEL_GUIDE_WEIGHTS_FITTED), [(4, 1.0), (8, 0.75), (15, 0.25)])
        self.assertEqual(rm.MODEL_GUIDE_SIGMA, 0.5)

    def test_an_nws_day_keeps_its_draw_and_the_run_takes_its_history_share(self):
        rm.fetch_forecast_days = lambda c, n: {"2026-12-03": {"qpf_in": 0.0, "pop": 0.0, "complete": True}}
        run = {"gfs_seamless": {"2026-12-03": 5.0, "2026-12-04": 1.0}}
        # RMM_MODEL_GUIDE_IN_NWS=0: the NWS day is the NWS draw or history, never the run
        with self.mock.patch.object(rm, "MODEL_GUIDE_IN_NWS", False), \
                self.mock.patch.object(rm, "MODEL_GUIDE_SIGMA", 0.0):
            sim = self._sim(run, n=3000)
        self.assertEqual((sim["horizon_days"], sim["model_days"]), (1, 1))     # Dec 4 only
        self.assertEqual({round(x, 6) for x in sim["totals"]}, {1.0})          # never the 5" day
        # on (the default) under the fitted mix (FORECAST_WEIGHT 0.7): the dry NWS draw keeps
        # its share; the run takes the history share (1 - 0.7), so ~30% of scenarios carry the 5" day
        with self.mock.patch.object(rm, "MODEL_GUIDE_IN_NWS", True), \
                self.mock.patch.object(rm, "FORECAST_WEIGHT", 0.7):
            self.assertEqual(self._sim(run, n=500)["model_days"], 2)
            sim = self._sim({"gfs_seamless": {"2026-12-03": 5.0}}, n=4000)
        self.assertEqual((sim["horizon_days"], sim["model_days"]), (1, 1))
        wet = sum(1 for x in sim["totals"] if x > 1.5) / len(sim["totals"])
        self.assertAlmostEqual(wet, 0.3, delta=0.04)
        # FORECAST ALONE (the default since 2026-12-15): the NWS day is its own draw in every
        # scenario (a dry forecast: never the run's 5", never history)
        self.assertEqual(rm.FORECAST_WEIGHT, 1.0)
        sim = self._sim({"gfs_seamless": {"2026-12-03": 5.0}}, n=2000)
        self.assertEqual(sum(1 for x in sim["totals"] if x > 1e-9), 0)

    def test_one_model_per_scenario(self):
        two = {"gfs_seamless": {"2026-12-03": 1.0, "2026-12-04": 1.0},
               "ecmwf_ifs025": {"2026-12-03": 2.0, "2026-12-04": 2.0}}
        with self.mock.patch.object(rm, "MODEL_GUIDE_SIGMA", 0.0):
            sim = self._sim(two, n=3000)
        self.assertEqual(sorted(sim["models"]), ["ecmwf_ifs025", "gfs_seamless"])
        # a scenario takes the GFS run (2 x 1.0) or the ECMWF run (2 x 2.0), never a mix (3.0)
        got = {round(x, 6) for x in sim["totals"]}
        self.assertEqual(got, {2.0, 4.0})
        self.assertGreater(sum(1 for x in sim["totals"] if x < 3), 1200)
        self.assertGreater(sum(1 for x in sim["totals"] if x > 3), 1200)

    def test_a_day_the_picked_model_lacks_takes_the_other(self):
        # GFS stops at its MODEL_GUIDE_MAX_HOURS: Dec 4 is ECMWF's in every scenario
        runs = {"gfs_seamless": {"2026-12-03": 1.0}, "ecmwf_ifs025": {"2026-12-03": 2.0, "2026-12-04": 2.0}}
        with self.mock.patch.object(rm, "MODEL_GUIDE_SIGMA", 0.0):
            sim = self._sim(runs, n=3000)
        self.assertEqual(sim["model_days"], 2)
        self.assertEqual({round(x, 6) for x in sim["totals"]}, {3.0, 4.0})
        # a model with no day at all is never picked
        with self.mock.patch.object(rm, "MODEL_GUIDE_SIGMA", 0.0):
            sim = self._sim({"gfs_seamless": {}, "ecmwf_ifs025": {"2026-12-04": 2.0}}, n=500)
        self.assertEqual(sim["models"], ["ecmwf_ifs025"])
        self.assertEqual({round(x, 6) for x in sim["totals"]}, {2.0})

    def test_off_or_failed_is_the_old_fair(self):
        base = self._sim({}, seed=9)["totals"]
        def boom(c, now):
            raise RuntimeError("open-meteo down")
        rm.fetch_model_days = boom
        with self.mock.patch.object(rm, "MODEL_GUIDE_WEIGHTS", [(15, 1.0)]):
            sim = rm.simulate_remaining("MIA", 2026, 12, self.now, n_samples=2000, rng=random.Random(9))
        self.assertEqual(sim["totals"], base)
        self.assertEqual(sim["model_days"], 0)
        called = []
        rm.fetch_model_days = lambda c, now: called.append(c) or {"gfs_seamless": {"2026-12-03": 1.0}}
        with self.mock.patch.object(rm, "MODEL_GUIDE", False):
            sim = rm.simulate_remaining("MIA", 2026, 12, self.now, n_samples=2000, rng=random.Random(9))
        self.assertEqual(called, [])
        self.assertEqual(sim["totals"], base)

    def test_fetch_reads_both_models_and_caches(self):
        import tempfile
        rm.fetch_model_days = _REAL_FETCH_MODEL_DAYS
        times = [f"2026-12-01T{h:02d}:00" for h in range(1, 24)] + ["2026-12-02T00:00"] +                 [f"2026-12-02T{h:02d}:00" for h in range(1, 6)]
        body = {"hourly": {"time": times, "precipitation_gfs_seamless": [0.05] * len(times),
                           "precipitation_ecmwf_ifs025": [0.0] * len(times)}}
        calls = []
        with tempfile.TemporaryDirectory() as d,                 self.mock.patch.object(rm, "CACHE_DIR", d),                 self.mock.patch.object(rm, "http_json", lambda url, *a, **k: calls.append(url) or body):
            got = rm.fetch_model_days("MIA", self.now)
            again = rm.fetch_model_days("MIA", self.now)
        self.assertEqual(len(calls), 1)                  # the second read is the cache
        self.assertIn("models=gfs_seamless,ecmwf_ifs025", calls[0])
        self.assertIn("latitude=25.7880&longitude=-80.3170", calls[0])
        self.assertEqual(got, again)
        self.assertAlmostEqual(got["gfs_seamless"]["2026-12-01"], 1.2)
        self.assertAlmostEqual(got["ecmwf_ifs025"]["2026-12-01"], 0.0)

    def test_fetch_drops_gfs_past_its_hours(self):
        import tempfile
        rm.fetch_model_days = _REAL_FETCH_MODEL_DAYS
        t0 = datetime(2026, 11, 28, 0, 0)
        times = [(t0 + timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M") for h in range(0, 16 * 24)]
        body = {"hourly": {"time": times, "precipitation_gfs_seamless": [0.01] * len(times),
                           "precipitation_ecmwf_ifs025": [0.01] * len(times)}}
        with tempfile.TemporaryDirectory() as d, self.mock.patch.object(rm, "CACHE_DIR", d), \
                self.mock.patch.object(rm, "http_json", lambda url, *a, **k: body):
            got = rm.fetch_model_days("MIA", self.now)
        # Miami local days end 05Z; 114 h from 00Z Nov 28 is 18Z Dec 2: GFS has Nov 28 - Dec 1
        self.assertEqual(max(got["gfs_seamless"]), "2026-12-01")
        self.assertEqual(min(got["gfs_seamless"]), "2026-11-28")
        self.assertGreater(max(got["ecmwf_ifs025"]), "2026-12-10")


if __name__ == "__main__":
    unittest.main()
