#!/usr/bin/env python3
"""Tests for natnom_level_seed.py: THE OWN-LEVEL CAP's first history, built
from the order log the way the bot would have sampled it. Names and numbers
are made up.

Run: python -m unittest test_natnom_level_seed
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
import natnom_level_seed as seed  # noqa: E402

T0 = 1_800_000_000.0


def place(ts, side, px, oid, ex=None):
    return (T0 + ts, "place", side, px, oid, ex)


def end(ts, oid):
    return (T0 + ts, "end", None, 0.0, oid, None)


class TestInForce(unittest.TestCase):
    def test_the_best_real_price_resting_at_each_time(self):
        rows = [place(0, "bid", 3.9, "a"), end(1000, "a"),
                place(900, "bid", 4.1, "b"),                     # no end, no expiry: 30 min
                place(950, "bid", 3.0, "c", ex=T0 + 5000),       # a deeper rung, to its expiry
                place(0, "ask", 6.0, "d"), place(100, "ask", 5.5, "e"), end(400, "e")]
        times = [T0 + t for t in (-10, 0, 500, 950, 1000, 2700, 2701, 5000, 5001)]
        self.assertEqual(seed.in_force(rows, "bid", times),
                         [None, 3.9, 3.9, 4.1, 4.1, 4.1, 3.0, 3.0, None])
        self.assertEqual(seed.in_force(rows, "ask", [T0 + t for t in (50, 100, 400, 401, 1801)]),
                         [6.0, 5.5, 5.5, 6.0, None])
        self.assertEqual(seed.in_force([], "bid", times), [None] * 9)

    def test_a_second_end_row_does_not_move_the_first(self):
        rows = [place(0, "bid", 3.9, "a"), end(100, "a"), end(900, "a")]
        self.assertEqual(seed.in_force(rows, "bid", [T0 + 50, T0 + 500]), [3.9, None])


class TestShortAndRef(unittest.TestCase):
    def test_short_from_the_fill_that_made_it_until_the_one_that_closed_it(self):
        fills = [(T0 + 100, -300.0), (T0 + 900, -0.01), (T0 + 2000, 500.0)]
        self.assertEqual(seed.short_at(fills, [T0 + t for t in (0, 100, 899, 900, 2500)]),
                         [False, True, True, False, False])
        self.assertEqual(seed.short_at([], [T0]), [False])

    def test_the_reference_is_the_newest_candle_already_ended(self):
        candles = [(T0, 5.3, 5.4), (T0 + 3600, 5.9, None), (T0 + 7200, None, None)]
        times = [T0 - 1, T0, T0 + 3599, T0 + 3600, T0 + 9000]
        # the bid's: the national ask, its bid when it has none
        self.assertEqual(seed.ref_at(candles, times, "bid"), [None, 5.4, 5.4, 5.9, None])
        # the ask's: the national bid
        self.assertEqual(seed.ref_at(candles, times, "ask"), [None, 5.3, 5.3, 5.9, None])


class TestBuildHist(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch.object(imm, "NATNOM_LEVEL_SAMPLE_S", 1200.0),
                  mock.patch.object(imm, "NATNOM_LEVEL_HOURS", 24.0),
                  mock.patch.object(imm, "NATNOM_LEVEL_MAX_AGE_H", 168.0),
                  mock.patch.object(imm, "NATNOM_LEVEL_ASK", True)):
            p.start()
            self.addCleanup(p.stop)

    def test_the_history_the_bot_would_have_sampled(self):
        times = [T0 + 1200.0 * i for i in range(6)]
        rows = [place(-10, "bid", 3.9, "a", ex=T0 + 2500),           # samples 0-2
                place(3500, "bid", 5.5, "b", ex=T0 + 9000),          # samples 3-5 (walked up)
                place(-10, "ask", 6.0, "c", ex=T0 + 9000)]
        candles = [(T0 - 3600, 5.3, 5.4)]
        fills = [(T0 + 4000, -300.0)]                                # short from sample 4 on
        h = seed.build_hist(imm, rows, fills, candles, times)
        self.assertEqual(h["bid"], [[round(times[0]), round(3.9 / 5.4, 4)],
                                    [round(times[1]), round(3.9 / 5.4, 4)],
                                    [round(times[2]), round(3.9 / 5.4, 4)],
                                    [round(times[3]), round(5.5 / 5.4, 4)]])   # 4 and 5: short
        self.assertEqual(len(h["ask"]), 6)
        self.assertEqual(h["ask"][0], [round(times[0]), round(6.0 / 5.3, 4)])
        # and it reads back as the bot's own history
        back = imm.natnom_level_load(imm.natnom_level_payload({"KXA-1": h}, times[-1]))
        self.assertEqual(back["KXA-1"]["bid"][0], [float(round(times[0])), round(3.9 / 5.4, 4)])

    def test_no_national_price_no_sample_and_asks_off(self):
        times = [T0 + 1200.0 * i for i in range(3)]
        rows = [place(-10, "bid", 3.9, "a", ex=T0 + 9000), place(-10, "ask", 6.0, "c", ex=T0 + 9000)]
        self.assertEqual(seed.build_hist(imm, rows, [], [], times), {})
        with mock.patch.object(imm, "NATNOM_LEVEL_ASK", False):
            h = seed.build_hist(imm, rows, [], [(T0 - 3600, 5.3, 5.4)], times)
        self.assertEqual(sorted(h), ["bid"])


if __name__ == "__main__":
    unittest.main()
