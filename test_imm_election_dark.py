#!/usr/bin/env python3
"""Tests for the legislation election-week dark (Jack 2026-12-04: "Yes, build
it"): a Politics auto member, or a series in LAWMAKING_EXTRA_SERIES, quotes
nothing from 00:00 ET on each US general election day for
LAWMAKING_ELECTION_DARK_DAYS days, through the blackout path. The run_cycle
stand-aside itself is TestGuardSkipSink's in test_incentive_mm.

Run: python -m unittest test_imm_election_dark
"""

import os
import sys
import unittest
from datetime import date, datetime, timezone
from unittest import mock
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)

ET = ZoneInfo("America/New_York")
UTC = timezone.utc


def et(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=ET).astimezone(UTC)


class ElectionDay(unittest.TestCase):
    def test_the_tuesday_after_the_first_monday_in_november(self):
        for y, d in ((2024, 5), (2025, 4), (2026, 3), (2027, 2), (2028, 7), (2029, 6),
                     (2030, 5), (2032, 2), (2033, 8)):
            got = imm.us_general_election_day(y)
            self.assertEqual(got, date(y, 11, d), y)
            self.assertEqual(got.weekday(), 1, y)


class ElectionWeekDark(unittest.TestCase):
    MEMBER = "KXMEDICAIDWORKHOUSE"     # the 11/07 -$554 fill's series
    EXTRA = "KXTXINCOMETAX"

    def setUp(self):
        for p in (mock.patch.object(imm, "LAWMAKING_ELECTION_DARK", True),
                  mock.patch.object(imm, "LAWMAKING_ELECTION_DARK_DAYS", 6.0),
                  mock.patch.object(imm, "LAWMAKING_ELECTION_DAYS_EXTRA", ()),
                  mock.patch.object(imm, "LAWMAKING_EXTRA_SERIES", (self.EXTRA,)),
                  mock.patch.object(imm, "POLITICS_AUTO_SERIES", {self.MEMBER})):
            p.start()
            self.addCleanup(p.stop)

    def test_2026_the_measured_week(self):
        f = imm.lawmaking_election_dark
        end = et(2026, 11, 9)
        self.assertIsNone(f(self.MEMBER, et(2026, 11, 2, 23, 59)))
        self.assertEqual(f(self.MEMBER, et(2026, 11, 3)), end)
        self.assertEqual(f(self.MEMBER, et(2026, 11, 7, 12, 21)), end)
        self.assertEqual(f(self.MEMBER, et(2026, 11, 8, 23, 59)), end)
        self.assertIsNone(f(self.MEMBER, et(2026, 11, 9)))
        self.assertIsNone(f(self.MEMBER, et(2026, 12, 4, 12)))

    def test_2027_the_clocks_fall_back_inside_the_week(self):
        f = imm.lawmaking_election_dark
        start, end = et(2027, 11, 2), et(2027, 11, 8)
        self.assertEqual(start, datetime(2027, 11, 2, 4, tzinfo=UTC))      # 00:00 EDT
        self.assertEqual(end, datetime(2027, 11, 8, 5, tzinfo=UTC))        # 00:00 EST
        self.assertIsNone(f(self.EXTRA, datetime(2027, 11, 2, 3, 59, tzinfo=UTC)))
        self.assertEqual(f(self.EXTRA, start), end)
        self.assertEqual(f(self.EXTRA, datetime(2027, 11, 8, 4, 59, tzinfo=UTC)), end)
        self.assertIsNone(f(self.EXTRA, end))

    def test_2028(self):
        f = imm.lawmaking_election_dark
        self.assertIsNone(f(self.MEMBER, et(2028, 11, 6, 23, 59)))
        self.assertEqual(f(self.MEMBER, et(2028, 11, 7)), et(2028, 11, 13))
        self.assertIsNone(f(self.MEMBER, et(2028, 11, 13)))

    def test_only_legislation_series(self):
        f = imm.lawmaking_election_dark
        at = et(2026, 11, 7, 12)
        for s in ("KXAPRPOTUS", "KXHOUSERACE", "KXFBUSTERX", "", None):
            self.assertIsNone(f(s, at), s)
        self.assertIsNotNone(f(self.MEMBER, at))
        self.assertIsNotNone(f(self.EXTRA, at))

    def test_members_are_covered_with_the_family_switched_off(self):
        with mock.patch.object(imm, "POLITICS_AUTO", False):
            self.assertIsNotNone(imm.lawmaking_election_dark(self.MEMBER, et(2026, 11, 7, 12)))

    def test_the_switch_and_the_length(self):
        at = et(2026, 11, 7, 12)
        with mock.patch.object(imm, "LAWMAKING_ELECTION_DARK", False):
            self.assertIsNone(imm.lawmaking_election_dark(self.EXTRA, at))
        with mock.patch.object(imm, "LAWMAKING_ELECTION_DARK_DAYS", 0.0):
            self.assertIsNone(imm.lawmaking_election_dark(self.EXTRA, at))
        with mock.patch.object(imm, "LAWMAKING_ELECTION_DARK_DAYS", 2.0):
            self.assertIsNone(imm.lawmaking_election_dark(self.EXTRA, at))   # Saturday: past Thursday
            self.assertEqual(imm.lawmaking_election_dark(self.EXTRA, et(2026, 11, 4, 12)),
                             et(2026, 11, 5))

    def test_a_hand_added_election_day(self):
        with mock.patch.object(imm, "LAWMAKING_ELECTION_DAYS_EXTRA", (date(2027, 3, 9),)):
            self.assertIsNone(imm.lawmaking_election_dark(self.EXTRA, et(2027, 3, 8, 23, 59)))
            self.assertEqual(imm.lawmaking_election_dark(self.EXTRA, et(2027, 3, 10, 9)),
                             et(2027, 3, 15))
            self.assertIsNone(imm.lawmaking_election_dark(self.EXTRA, et(2027, 3, 15)))

    def test_overlapping_windows_end_at_the_later(self):
        with mock.patch.object(imm, "LAWMAKING_ELECTION_DAYS_EXTRA", (date(2026, 11, 6),)):
            self.assertEqual(imm.lawmaking_election_dark(self.EXTRA, et(2026, 11, 7, 12)),
                             et(2026, 11, 12))

    def test_the_days_parse(self):
        ok, bad = imm._parse_election_days("2027-03-09, 2028-11-07,,junk,2027-03-09,2027-13-01")
        self.assertEqual(ok, (date(2027, 3, 9), date(2028, 11, 7)))
        self.assertEqual(bad, ("junk", "2027-13-01"))
        self.assertEqual(imm._parse_election_days(""), ((), ()))
        self.assertEqual(imm._parse_election_days(None), ((), ()))

    def test_the_next_window(self):
        f = imm.next_lawmaking_election_window
        self.assertEqual(f(et(2026, 12, 4, 12)), (et(2027, 11, 2), et(2027, 11, 8)))
        self.assertEqual(f(et(2026, 11, 5, 12)), (et(2026, 11, 3), et(2026, 11, 9)))
        self.assertEqual(f(et(2026, 1, 2)), (et(2026, 11, 3), et(2026, 11, 9)))


class Wiring(unittest.TestCase):
    def test_the_knobs_are_recorded_and_the_guard_classified(self):
        for k in ("LAWMAKING_ELECTION_DARK", "LAWMAKING_ELECTION_DARK_DAYS",
                  "LAWMAKING_EXTRA_SERIES", "LAWMAKING_ELECTION_DAYS_EXTRA"):
            self.assertIn(k, imm._CONFIG_CODE_KNOBS)
        import imm_risk_controls as irc
        self.assertIn("election_week_dark", irc.BLACKOUT_GUARDS)
        self.assertIn("election_week_dark", irc.GUARD_LABELS)

    def test_the_extra_list_is_a_sorted_tuple(self):
        # a tuple, not a set: config_history records str() of it, and a set's
        # order would change the config hash on every restart
        self.assertIsInstance(imm.LAWMAKING_EXTRA_SERIES, tuple)
        self.assertEqual(list(imm.LAWMAKING_EXTRA_SERIES), sorted(imm.LAWMAKING_EXTRA_SERIES))


if __name__ == "__main__":
    unittest.main()
