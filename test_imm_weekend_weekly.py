#!/usr/bin/env python3
"""Tests for the weekly series on weekends only (Jack 2026-12-05: "Yes, set it up /
it should only quote weekends / up until 7am EST"): every week's KX30YMORTW event
quotes only from 00:00 ET on the Saturday before the Monday of its print week to
07:00 ET that Monday, x3 on 1-99c with no leads. The run_cycle stand-aside itself
is TestGuardSkipSink's in test_incentive_mm.

Run: python -m unittest test_imm_weekend_weekly
"""

import os
import sys
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)

ET = ZoneInfo("America/New_York")
UTC = timezone.utc
B = imm.IncentiveMarketMaker


def et(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=ET).astimezone(UTC)


class WeekendWindow(unittest.TestCase):
    def test_dec10_sat_0000_to_mon_0700_et(self):
        w = imm.weekend_weekly_window("KX30YMORTW-26DEC10-T7.10")
        self.assertEqual(w, (et(2026, 12, 5), et(2026, 12, 7, 7)))
        self.assertEqual(w, (datetime(2026, 12, 5, 5, tzinfo=UTC), datetime(2026, 12, 7, 12, tzinfo=UTC)))
        self.assertEqual(imm.weekend_weekly_window("KX30YMORTW-26DEC10"), w)
        self.assertEqual(imm.weekend_weekly_stop("KX30YMORTW-26DEC10"), w[1])

    def test_a_wednesday_print_week(self):
        # Thanksgiving week: Freddie printed Wednesday 11/25
        self.assertEqual(imm.weekend_weekly_window("KX30YMORTW-26NOV25"),
                         (et(2026, 11, 21), et(2026, 11, 23, 7)))

    def test_the_clocks_fall_back_inside_the_weekend(self):
        # Sun 11/01/2026 02:00: Sat 00:00 EDT (04:00Z) to Mon 07:00 EST (12:00Z)
        self.assertEqual(imm.weekend_weekly_window("KX30YMORTW-26NOV05"),
                         (datetime(2026, 10, 31, 4, tzinfo=UTC), datetime(2026, 11, 2, 12, tzinfo=UTC)))

    def test_summer_time(self):
        # Thursday 7/1/2027: Sat 6/26 00:00 EDT to Mon 6/28 07:00 EDT
        self.assertEqual(imm.weekend_weekly_window("KX30YMORTW-27JUL01-T6.80"),
                         (datetime(2027, 6, 26, 4, tzinfo=UTC), datetime(2027, 6, 28, 11, tzinfo=UTC)))

    def test_only_dated_events_of_the_series(self):
        for t in ("KX30YMORTW-X", "KX30YMORTW", "", "KXFM30YMTG-26EOY", "KXMORTGAGERATE-27DEC30",
                  "KX10YRDIRHM-26DEC10"):
            self.assertIsNone(imm.weekend_weekly_window(t), t)
            self.assertIsNone(imm.weekend_weekly_wait(t, et(2026, 12, 4)), t)

    def test_a_named_event_keeps_its_own_row(self):
        self.assertIsNotNone(imm.named_event_of("KX30YMORTW-26DEC03"))
        self.assertIsNone(imm.weekend_weekly_window("KX30YMORTW-26DEC03-T7.10"))
        with mock.patch.object(imm, "NAMED_EVENTS_ENABLE", False):
            self.assertEqual(imm.weekend_weekly_window("KX30YMORTW-26DEC03-T7.10"),
                             (et(2026, 11, 28), et(2026, 11, 30, 7)))

    def test_the_switch(self):
        with mock.patch.object(imm, "WEEKEND_WEEKLY_ENABLE", False):
            self.assertIsNone(imm.weekend_weekly_window("KX30YMORTW-26DEC10-T7.10"))
            self.assertIsNone(imm.weekend_weekly_stop("KX30YMORTW-26DEC10"))
            self.assertIsNone(imm.weekend_weekly_wait("KX30YMORTW-26DEC10-T7.10", et(2026, 12, 4)))


class WeekendQuoting(unittest.TestCase):
    T = "KX30YMORTW-26DEC10-T7.20"
    EV = "KX30YMORTW-26DEC10"

    def test_it_waits_for_saturday_and_the_stop_is_the_cutoff(self):
        w = imm.weekend_weekly_wait
        self.assertEqual(w(self.T, et(2026, 12, 3, 17)), et(2026, 12, 5))     # Thu: the last print's day
        self.assertEqual(w(self.T, et(2026, 12, 4, 23, 59)), et(2026, 12, 5))  # Fri night
        for now in (et(2026, 12, 5), et(2026, 12, 5, 12, 25), et(2026, 12, 6, 20), et(2026, 12, 7, 6, 59),
                    et(2026, 12, 7, 7), et(2026, 12, 9)):
            self.assertIsNone(w(self.T, now), now)       # the weekend; after it the stop holds it out

    def test_out_at_0700_et_monday(self):
        close = datetime(2026, 12, 10, 16, 59, tzinfo=UTC)
        f = imm.apply_series_cutoff_adjustments
        base = imm.trade_cutoff_utc(self.EV, None, close)
        self.assertEqual(f("KX30YMORTW", self.EV, base, close_time=close), et(2026, 12, 7, 7))
        self.assertEqual(f("KX30YMORTW", self.EV, None, close_time=close), et(2026, 12, 7, 7))
        early = et(2026, 12, 6, 12)
        self.assertEqual(f("KX30YMORTW", self.EV, early, close_time=close), early)   # earlier wins
        with mock.patch.object(imm, "WEEKEND_WEEKLY_ENABLE", False):
            self.assertEqual(f("KX30YMORTW", self.EV, base, close_time=close), base)

    def test_past_the_weekly_block_and_the_allowlist(self):
        self.assertTrue(imm.series_pattern_blocked("KX30YMORTW"))
        with mock.patch.object(imm, "ALLOWLIST_ONLY", True):
            for t in (self.T, self.EV, "KX30YMORTW-26DEC17-T7.20"):
                self.assertFalse(B._blocked(t), t)
                self.assertTrue(B._allowed(t), t)
            self.assertTrue(B._blocked("KX30YMORTW-X"))          # the family probe
            self.assertFalse(B._allowed("KX30YMORTW-X"))
            with mock.patch.object(imm, "SERIES_BLOCKLIST_PREFIXES",
                                   tuple(imm.SERIES_BLOCKLIST_PREFIXES) + ("KX30YMORTW",)):
                self.assertTrue(B._blocked(self.T))               # a prefix block still wins
            with mock.patch.object(imm, "WEEKEND_WEEKLY_ENABLE", False):
                self.assertTrue(B._blocked(self.T))
                self.assertFalse(B._allowed(self.T))

    def test_x3_on_1_99c(self):
        self.assertEqual(imm.SERIES_OVERRIDES["KX30YMORTW"].size_mult, 3.0)
        self.assertEqual((imm.series_price_min("KX30YMORTW"), imm.series_price_max("KX30YMORTW")), (1, 99))
        self.assertEqual(imm.WEEKEND_WEEKLY["KX30YMORTW"], (3.0, 1, 99, 7))

    def test_no_leads(self):
        meta = SimpleNamespace(series="KX30YMORTW", ticker=self.T)
        self.assertIsNone(B._lead_source(None, meta))
        self.assertIsNone(B._lead_source(None, meta, stop=False))

    def test_the_knobs_are_recorded_and_the_guard_classified(self):
        for k in ("WEEKEND_WEEKLY_ENABLE", "WEEKEND_WEEKLY"):
            self.assertIn(k, imm._CONFIG_CODE_KNOBS)
        import imm_risk_controls as irc
        self.assertIn("weekend_weekly_wait", irc.BLACKOUT_GUARDS)
        self.assertEqual(irc.GUARD_LABELS["weekend_weekly_wait"], "weekly before its weekend")


if __name__ == "__main__":
    unittest.main()
