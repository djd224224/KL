#!/usr/bin/env python3
"""Tests for the ARRAY FLOOR BOOST (Jack 2026-12-07: "be ok going up to 250 if
needed", after "dont lead"): a KXBIGBOXARRAY / KXFASTARRAY market short of the
payout bar at its own size rests the smallest of x1.5, x2 ... that clears it,
no step past 250 a side (the last one landing on 250), its position cap 250
while boosted; it joins only -- both series are off every lead -- and never
rests a side outside the 5-93c band. Fixture: KXBIGBOXARRAY-10JAN27-T94P5's
12/07 02:40Z book (YES 21c x 3,903 in band; YES offered at 97c x 15,700, out of
band), moved to a far-off January so the month and TTL tests pass, one 20-lot
rung a side.

Run: python -m unittest test_imm_array_floor_boost
"""

import contextlib
import os
import sys
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
import test_incentive_mm as tim                                     # noqa: E402
from test_incentive_mm import FakeClient, _clean_persist             # noqa: E402

IMM = imm.IncentiveMarketMaker


def setUpModule():
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()


class TestArrayFloorBoostSteps(unittest.TestCase):
    """The steps, the 250 cut, the position cap, the lead block, the knobs."""

    def test_the_two_series_and_their_steps(self):
        self.assertEqual(imm.CA_ARRAY_FLOOR_BOOST_SERIES, ("KXBIGBOXARRAY", "KXFASTARRAY"))
        self.assertEqual((imm.CA_ARRAY_FLOOR_BOOST_SIDE_CAP, imm.CA_ARRAY_FLOOR_BOOST_MAX),
                         (250.0, 20.0))
        steps = imm.ca_array_boost_steps()
        self.assertEqual(steps, [1.5 + 0.5 * i for i in range(38)])     # x1.5 ... x20
        for s in ("KXBIGBOXARRAY", "KXFASTARRAY"):
            self.assertTrue(imm.ca_array_floor_boost_series(s), s)
            self.assertEqual(imm.floor_boost_steps(s), steps, s)
        # the other arrays, and the RT / index boosts, unchanged
        for s in ("KXSODAARRAY", "KXRIDEARRAY", "KXENERGYARRAY", "KXBIGBOXARRAYX"):
            self.assertFalse(imm.ca_array_floor_boost_series(s), s)
            self.assertEqual(imm.floor_boost_steps(s), [], s)
        self.assertEqual(imm.floor_boost_steps("KXRT"), [1.5, 2.0, 2.5])
        self.assertEqual(imm.floor_boost_steps("KXINXMAXMON"), imm.index_boost_steps())

    def test_no_step_past_250_a_side_and_the_last_lands_on_it(self):
        cut = imm.ca_array_boost_steps_within_cap
        steps = imm.ca_array_boost_steps()
        # 20 a side at x1: up to x12 by the half step, then x12.5 itself (250)
        out = cut(steps, 20, 1.0)
        self.assertEqual(out[-2:], [12.0, 12.5])
        self.assertTrue(all(m * 20 <= 250 + 1e-9 for m in out))
        # 60 a side: x4 (240), then 250 / 60
        out = cut(steps, 60, 1.0)
        self.assertEqual(out[-2], 4.0)
        self.assertAlmostEqual(out[-1] * 60, 250.0)
        # 50 a side: x5 is 250 exactly -- no duplicate step
        self.assertEqual(cut(steps, 50, 1.0)[-1], 5.0)
        self.assertEqual(cut(steps, 50, 1.0).count(5.0), 1)
        # read at its current multiple: 120 at x2 is 60 a side at its own size
        self.assertEqual(cut(steps, 120, 2.0), cut(steps, 60, 1.0))
        # 200 a side: only 250 / 200 = x1.25; 250 or more: nothing
        self.assertEqual(cut(steps, 200, 1.0), [1.25])
        self.assertEqual(cut(steps, 250, 1.0), [])
        self.assertEqual(cut(steps, 400, 1.0), [])
        # no size to scale, or no steps: nothing
        self.assertEqual(cut(steps, 0, 1.0), [])
        self.assertEqual(cut([], 20, 1.0), [])
        # 10 a side would reach x25: the x20 top binds
        self.assertEqual(cut(steps, 10, 1.0)[-1], 20.0)

    def test_the_smallest_step_that_clears_the_bar(self):
        steps = imm.ca_array_boost_steps_within_cap(imm.ca_array_boost_steps(), 20, 1.0)
        f = imm.rt_floor_boost_mult
        self.assertEqual(f(0.0, 0.10, 1.10, steps=steps), 11.0)
        self.assertEqual(f(0.0, 0.0889, 1.10, steps=steps), 12.5)         # on the cap
        self.assertIsNone(f(0.0, 0.08, 1.10, steps=steps))                # 250 short
        self.assertIsNone(f(0.0, 0.0, 1.10, steps=steps))                 # no in-band side
        self.assertEqual(f(0.30, 0.10, 1.10, steps=steps), 8.0)           # banked counts

    def test_the_position_cap_while_boosted(self):
        c = imm.index_boost_cap
        ev = "KXBIGBOXARRAY-10JAN27"
        self.assertEqual(c(150.0, "KXBIGBOXARRAY", ev, 1.0), 150.0)       # not boosted
        self.assertEqual(c(150.0, "KXBIGBOXARRAY", ev, 3.0), 250.0)
        self.assertEqual(c(150.0, "KXFASTARRAY", "KXFASTARRAY-10JAN27", 12.5), 250.0)
        self.assertEqual(c(300.0, "KXBIGBOXARRAY", ev, 3.0), 300.0)       # never lowered
        self.assertEqual(c(150.0, "KXSODAARRAY", "KXSODAARRAY-10JAN27", 3.0), 150.0)
        with mock.patch.object(imm, "CA_ARRAY_FLOOR_BOOST_SIDE_CAP", 0.0):
            self.assertEqual(c(150.0, "KXBIGBOXARRAY", ev, 3.0), 150.0)   # the boost off
        # the startup reconcile's too-big-to-be-ours test reads the same 250
        t = "KXBIGBOXARRAY-10JAN27-T94P5"
        self.assertEqual(imm.market_max_position(t, peak=True),
                         max(imm.series_max_position("KXBIGBOXARRAY", peak=True), 250.0))
        self.assertEqual(imm.market_max_position("KXSODAARRAY-10JAN27-T92", peak=True),
                         imm.series_max_position("KXSODAARRAY", peak=True))
        with mock.patch.object(imm, "CA_ARRAY_FLOOR_BOOST_SIDE_CAP", 0.0):
            self.assertEqual(imm.market_max_position(t, peak=True),
                             imm.series_max_position("KXBIGBOXARRAY", peak=True))

    def test_both_series_are_off_every_lead(self):
        # (Jack 2026-12-07: "dont lead.")
        self.assertEqual(imm.LEAD_OFF_ARRAYS, ("KXBIGBOXARRAY", "KXFASTARRAY"))
        for s in imm.LEAD_OFF_ARRAYS:
            self.assertTrue(any(s.startswith(p) for p in imm.LEAD_OFF_SERIES), s)
            self.assertNotIn(s, imm.CA_ARRAY_LEAD_SERIES)                 # no tail lead

    def test_the_knobs_and_the_off_switches(self):
        for k in ("CA_ARRAY_FLOOR_BOOST_SERIES", "CA_ARRAY_FLOOR_BOOST_SIDE_CAP",
                  "CA_ARRAY_FLOOR_BOOST_MAX"):
            self.assertIn(k, imm._CONFIG_CODE_KNOBS)
        for k, v in (("CA_ARRAY_FLOOR_BOOST_SIDE_CAP", 0.0),
                     ("CA_ARRAY_FLOOR_BOOST_MAX", 1.0),
                     ("CA_ARRAY_FLOOR_BOOST_SERIES", ())):
            with mock.patch.object(imm, k, v):
                self.assertFalse(imm.ca_array_floor_boost_series("KXBIGBOXARRAY"), k)
                self.assertEqual(imm.floor_boost_steps("KXBIGBOXARRAY"), [], k)
                self.assertEqual(imm.index_boost_cap(150.0, "KXBIGBOXARRAY",
                                                     "KXBIGBOXARRAY-10JAN27", 3.0), 150.0, k)
        with mock.patch.object(imm, "CA_ARRAY_FLOOR_BOOST_MAX", 1.0):
            self.assertEqual(imm.ca_array_boost_steps(), [])

    def test_the_env_reads(self):
        import importlib.util
        spec = importlib.util.find_spec("incentive_mm")
        with open(spec.origin, encoding="utf-8") as fh:
            src = fh.read()
        for k in ("IMM_CA_ARRAY_FLOOR_BOOST_SERIES", "IMM_CA_ARRAY_FLOOR_BOOST_SIDE_CAP",
                  "IMM_CA_ARRAY_FLOOR_BOOST_MAX"):
            self.assertIn(f'"{k}"', src, k)


class TestArrayFloorBoostCycle(unittest.TestCase):
    """Full bot cycles on T94P5's walled book: under the bar at its own 20 a side, it
    rests the step that clears it on its in-band bid only, joining the 21c touch."""

    T = "KXBIGBOXARRAY-68JAN10-T94P5"
    EV = "KXBIGBOXARRAY-68JAN10"
    CLOSE = datetime(2068, 1, 17, 15, 0, tzinfo=timezone.utc)
    YES = [[1, 1000], [5, 54], [15, 30], [21, 3903]]
    NO = [[1, 1052], [2, 250], [3, 15700]]              # YES offered at 97c: out of band

    def setUp(self):
        _clean_persist()
        self.addCleanup(_clean_persist)
        for p in (mock.patch.object(imm, "LADDER_MODE", "atref"),
                  mock.patch.object(imm, "ADMIT_SUSTAIN_SECS", 0),
                  mock.patch.object(imm, "SIZE_AIM_DOLLARS", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        tim.TestVercelFairLead._drop_holds()
        self.addCleanup(tim.TestVercelFairLead._drop_holds)

    def _cycle(self, bar=None, **patches):
        """Three cycles from a clean persist (no member carried over from an earlier
        run): (bot, our rungs by side, log lines)."""
        _clean_persist()
        client = FakeClient()
        client.programs.append(
            {"market_ticker": self.T, "incentive_type": "liquidity",
             "period_reward": 900000, "target_size_fp": "1000.00",
             "discount_factor_bps": 5000, "paid_out": False,
             "start_date": client.programs[0]["start_date"],
             "end_date": client.programs[0]["end_date"]})
        client.markets[self.T] = {
            "ticker": self.T, "event_ticker": self.EV, "status": "active",
            "close_time": self.CLOSE.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "yes_bid_dollars": "0.2100", "yes_ask_dollars": "0.9700",
            "volume_fp": "0.00"}
        client.books[self.T] = {"orderbook_fp": {
            "yes_dollars": [[f"{px / 100:.2f}", str(q)] for px, q in self.YES],
            "no_dollars": [[f"{px / 100:.2f}", str(q)] for px, q in self.NO]}}
        with contextlib.ExitStack() as st:
            for name, v in dict({"LEVELS": [(0, 20)], "MAX_JOIN_SPREAD_CENTS": 99,
                                 "JOIN_AHEAD_MODE": "off",
                                 "SERIES_HOUR_MULTS": []}, **patches).items():
                st.enter_context(mock.patch.object(imm, name, v))
            st.enter_context(mock.patch.object(imm, "series_in_blackout",
                                               return_value=False))
            if bar is not None:
                st.enter_context(mock.patch.object(imm, "floor_bar_dollars",
                                                   lambda series, banked: bar))
            bot = IMM(client=client, live=False)
            lines = []
            with mock.patch.object(imm, "log", lines.append):
                bot.run_cycle()
                bot.state.universe_at = time.time()
                bot.run_cycle()
                bot.run_cycle()
        rungs = {}
        for o in bot.state.sim_orders.values():
            if (o["ticker"] == self.T
                    and imm.PAD_BID_CENTS < o["yes_price"] < imm.PAD_ASK_CENTS):
                rungs.setdefault(o["book_side"], []).append(
                    (o["yes_price"], int(o["remaining_count"])))
        return bot, rungs, lines

    def _plain(self):
        bot, rungs, _lines = self._cycle(bar=0.0)
        self.assertIn(self.T, bot.state.selected)
        self.assertEqual(bot._rt_floor_boost, {})
        self.assertEqual(rungs, {"bid": [(21, 20)]})             # joins the 21c touch
        p = bot._est_peak[self.T][0]
        self.assertGreater(p, 0.0)
        return p

    def test_a_market_under_the_bar_rests_the_step_that_clears_it_joining_only(self):
        P = self._plain()
        bot, rungs, lines = self._cycle(bar=6.2 * P)
        self.assertIn(self.T, bot.state.selected)
        self.assertEqual(bot._rt_floor_boost, {self.T: 6.5})
        self.assertEqual(bot._market_size_mult(self.T), 6.5)
        # 130 at the 21c touch; nothing ahead of it, nothing on the 97c side
        self.assertEqual(rungs, {"bid": [(21, 130)]})
        self.assertNotIn(self.T, bot._comp_lead_px)
        self.assertTrue(any(f"array floor boost: {self.T} projects" in x
                            and "(20 a side)" in x and "x6.5 (130 a side, at most 250)" in x
                            for x in lines), lines[-40:])

    def test_the_last_step_lands_on_250(self):
        P = self._plain()
        bot, rungs, _lines = self._cycle(bar=12.4 * P)
        self.assertEqual(bot._rt_floor_boost, {self.T: 12.5})
        # 250 rests whole over the 150 per-market cap
        self.assertEqual(rungs, {"bid": [(21, 250)]})

    def test_past_250_a_side_it_stays_out(self):
        P = self._plain()
        bot, rungs, _lines = self._cycle(bar=13.0 * P)
        self.assertEqual(bot._rt_floor_boost, {})
        self.assertNotIn(self.T, bot.state.selected)
        self.assertEqual(rungs, {})
        # ...and off, the market short of the bar stays out the same way
        bot, rungs, _lines = self._cycle(bar=6.2 * P, CA_ARRAY_FLOOR_BOOST_SIDE_CAP=0.0)
        self.assertEqual(bot._rt_floor_boost, {})
        self.assertNotIn(self.T, bot.state.selected)

    def test_it_ends_at_the_secure_line(self):
        bot = IMM(client=FakeClient(), live=False)
        bot._rt_floor_boost = {self.T: 6.5}
        bot.state.selected = {self.T: None}
        bot.state.accrued_est[self.T] = 1.12
        lines = []
        with mock.patch.object(imm, "log", lines.append):
            bot._prune_near_cliff_boost()
        self.assertEqual(bot._rt_floor_boost, {})
        self.assertTrue(any(f"array floor boost: {self.T} banked $1.12" in x
                            for x in lines), lines)

    def test_a_restart_keeps_the_step(self):
        bot = IMM(client=FakeClient(), live=False)
        bot._rt_floor_boost = {self.T: 12.5}
        bot._save_persist()
        again = IMM(client=FakeClient(), live=False)
        self.assertEqual(again._rt_floor_boost, {self.T: 12.5})
        self.assertEqual(again._market_size_mult(self.T), 12.5)

    def test_a_boosted_array_has_first_call_on_its_events_room(self):
        bot = IMM(client=FakeClient(), live=False)
        meta = imm.MarketMeta(ticker=self.T, event_ticker=self.EV, series="KXBIGBOXARRAY",
                              dollars_per_day=14.61, program_end=None, target_size=1000.0,
                              discount_factor=0.5, cutoff=None, close_time=self.CLOSE,
                              mid_cents=59.0, spread_cents=76, volume=0.0)
        self.assertFalse(bot._room_priority(meta))
        bot._rt_floor_boost[self.T] = 6.5
        self.assertTrue(bot._room_priority(meta))
        with mock.patch.object(imm, "CA_ARRAY_FLOOR_BOOST_SIDE_CAP", 0.0):
            self.assertFalse(bot._room_priority(meta))


if __name__ == "__main__":
    unittest.main()
