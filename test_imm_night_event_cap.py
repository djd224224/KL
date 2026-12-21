#!/usr/bin/env python3
"""Tests for A MEMBER'S OWN EVENT CAP (Jack 2026-12-21: "Raise event cap to 2k
instead of 900", on the pardon market's first night): a series named in
ASTEST_EVENT_CAP_SERIES takes its own event cap in place of its AS-test
family's; every other member keeps the family's; a series outside the AS-test
families is untouched; IMM_ASTEST_EVENT_CAP_SERIES="" puts the family's back.

Run: python -m unittest test_imm_night_event_cap
"""

import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
import test_incentive_mm as tim                                     # noqa: E402


def setUpModule():
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()


MEMBER = "KXNIGHTCAPTEST"              # a night member with its own event cap
PLAIN = "KXNIGHTPLAINTEST"             # a night member on the family's
OUTSIDE = "KXDAYCAPTEST"               # no AS-test family at all
EV, EV_PLAIN, EV_OUT = f"{MEMBER}-68DEC31", f"{PLAIN}-68DEC31", f"{OUTSIDE}-68DEC31"


class Base(unittest.TestCase):
    def setUp(self):
        stop = os.path.join(imm.STATUS_DIR, imm.ASTEST_MLB_STOP_FILE)
        if os.path.exists(stop):
            os.remove(stop)
        for p in (mock.patch.dict(imm._astest_family_stop["MLB"], {"checked": 0.0, "stopped": False}),
                  mock.patch.object(imm, "ASTEST_ENABLE", True),
                  mock.patch.object(imm, "ASTEST_MLB_ENABLE", True),
                  mock.patch.object(imm, "ASTEST_MLB_UNTIL_TS", float("inf")),
                  mock.patch.object(imm, "ASTEST_MLB_SERIES", {MEMBER, PLAIN}),
                  mock.patch.object(imm, "ASTEST_MLB_EVENT_CAP", 900.0),
                  mock.patch.object(imm, "ASTEST_EVENT_CAP_SERIES", {MEMBER: 2000.0})):
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(imm.astest_family(MEMBER), "MLB")
        self.assertEqual(imm.astest_family(PLAIN), "MLB")
        self.assertIsNone(imm.astest_family(OUTSIDE))


class TestOwnEventCap(Base):
    def test_a_named_member_takes_its_own_cap_and_the_rest_keep_the_familys(self):
        self.assertEqual(imm._event_cap_static(EV), (2000.0, True))
        self.assertEqual(imm._event_cap_static(EV_PLAIN), (900.0, True))
        # own=True: EVENT ROOM FOLLOWS SIZE leaves it as it is, so this is what the quote loop splits
        self.assertEqual(imm.event_cap_contracts(EV), 2000.0)
        self.assertEqual(imm.event_cap_contracts(EV_PLAIN), 900.0)

    def test_the_first_nights_arithmetic(self):
        """12/21: 21 quoted markets shared 900 (42 a side); at 2,000 they share 95."""
        self.assertEqual(int(imm.event_cap_contracts(EV_PLAIN) // 21), 42)
        self.assertEqual(int(imm.event_cap_contracts(EV) // 21), 95)

    def test_it_replaces_the_familys_cap_lower_too(self):
        with mock.patch.object(imm, "ASTEST_EVENT_CAP_SERIES", {MEMBER: 500.0}):
            self.assertEqual(imm.event_cap_contracts(EV), 500.0)
            self.assertEqual(imm.event_cap_contracts(EV_PLAIN), 900.0)

    def test_an_empty_list_puts_the_familys_cap_back(self):
        with mock.patch.object(imm, "ASTEST_EVENT_CAP_SERIES", {}):
            self.assertEqual(imm.event_cap_contracts(EV), 900.0)

    def test_a_series_outside_the_as_test_families_is_untouched(self):
        with mock.patch.object(imm, "ASTEST_EVENT_CAP_SERIES", {}):
            before = imm._event_cap_static(EV_OUT)
        with mock.patch.object(imm, "ASTEST_EVENT_CAP_SERIES", {MEMBER: 2000.0, OUTSIDE: 7777.0}):
            self.assertEqual(imm._event_cap_static(EV_OUT), before)
        self.assertNotEqual(before[0], 7777.0)

    def test_the_albums_room_still_wins_when_it_is_larger(self):
        with mock.patch.object(imm, "album_event_room", lambda e: 3000.0):
            self.assertEqual(imm.event_cap_contracts(EV), 3000.0)
        with mock.patch.object(imm, "album_event_room", lambda e: 1000.0):
            self.assertEqual(imm.event_cap_contracts(EV), 2000.0)


class TestTheKnob(unittest.TestCase):
    def test_the_parser(self):
        f = imm._parse_series_contracts
        self.assertEqual(f("", "X"), {})
        self.assertEqual(f(" kxa:2000 , KXB:150.5,", "X"), {"KXA": 2000.0, "KXB": 150.5})
        for bad in ("KXA", "KXA:0", "KXA:-5", "KXA:10001", ":2000", "KXA:two", "KXA:1:2"):
            with self.assertRaises(ValueError, msg=bad):
                f(bad, "X")

    def test_the_shipped_default_is_the_pardon_market_at_2000_and_it_is_a_night_member(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "incentive_mm.py"),
                  encoding="utf-8") as fh:
            src = fh.read()
        m = re.search(r'"IMM_ASTEST_EVENT_CAP_SERIES",\s*"([^"]*)"\)', src)
        self.assertIsNotNone(m)
        self.assertEqual(imm._parse_series_contracts(m.group(1), "X"), {"KXTRUMPPARDON": 2000.0})
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "run_incentive_mm.ps1"),
                  encoding="utf-8", errors="replace") as fh:
            ps = fh.read()
        lists = re.findall(r"IMM_ASTEST_MLB_SERIES=([A-Z0-9,]+)", ps)
        self.assertTrue(lists)
        self.assertTrue(all("KXTRUMPPARDON" in x.split(",") for x in lists), "not a nights member in the launcher")

    def test_the_run_config_records_it(self):
        self.assertIn("ASTEST_EVENT_CAP_SERIES", imm._CONFIG_CODE_KNOBS)
        self.assertEqual(imm._CONFIG_CODE_KNOBS.count("ASTEST_EVENT_CAP_SERIES"), 1)

if __name__ == "__main__":
    unittest.main()
