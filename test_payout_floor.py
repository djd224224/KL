"""payout_floor: dormant with no file, the $0.01 rule by period from the date set, D1's half,
Reward Days, and a file that cannot be read changing nothing. Temp folders only."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import payout_floor as pf

UTC = timezone.utc
AT = datetime(2027, 1, 5, 5, 0, tzinfo=UTC)
BEFORE, AFTER = AT - timedelta(hours=1), AT + timedelta(hours=1)
NEW_EV = next(e for e in (f"KXFOO-27JAN{i:02d}" for i in range(1, 32)) if pf.split_half(e))
OLD_EV = next(e for e in (f"KXFOO-27JAN{i:02d}" for i in range(1, 32)) if not pf.split_half(e))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="pf-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, val in (("_sw", None), ("_seen", ()), ("error", ""), ("STATUS_DIR", self.dir)):
            p = mock.patch.object(pf, name, val)
            p.start()
            self.addCleanup(p.stop)
        self.path = os.path.join(self.dir, pf.FILE)
        self.n = 0

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))
        self.n += 1                                      # a new mtime every write
        os.utime(self.path, (1.8e9 + self.n, 1.8e9 + self.n))

    def on(self, **kw):
        self.write(dict({"effective_at": AT.isoformat()}, **kw))
        self.assertTrue(pf.load(self.dir))


class Dormant(Base):
    def test_no_file_is_todays_rule(self):
        self.assertFalse(pf.load(self.dir))
        self.assertIsNone(pf.current())
        far = datetime(2028, 1, 1, tzinfo=UTC)
        self.assertFalse(pf.is_new(far, far))
        self.assertEqual(pf.floor_of(far, 1.0, far), 1.0)
        self.assertIsNone(pf.entry_rate(NEW_EV, far, far))
        self.assertEqual(pf.pay_units([(0.0, 3 * 86400.0)], 1.0), [(0, 0.0, 3 * 86400.0, 1.0, False)])
        self.assertIn("$1.00 a market per period", pf.describe())

    def test_a_file_without_a_date_is_todays_rule(self):
        self.write({"effective_at": None, "note": "waiting"})
        self.assertFalse(pf.load(self.dir))
        self.assertIsNone(pf.current())
        self.assertEqual(pf.error, "")


class Load(Base):
    def test_set_reload_and_remove(self):
        self.on(note="notice of 1/02")
        self.assertEqual(pf.current(), pf.Switch(AT, note="notice of 1/02"))
        self.assertFalse(pf.load(self.dir))               # unchanged file
        self.write({"effective_at": AT.isoformat(), "running_periods": True, "note": "notice of 1/02"})
        self.assertTrue(pf.load(self.dir))
        self.assertTrue(pf.current().running)
        os.remove(self.path)
        self.assertTrue(pf.load(self.dir))
        self.assertIsNone(pf.current())

    def test_an_unreadable_file_changes_nothing(self):
        self.on()
        for bad in ("{", "[]", {"effective_at": "soon"}, {"effective_at": "2026-12-30T00:00:00Z"},
                    {"effective_at": AT.isoformat(), "new_bar_per_day": "0.2"},
                    {"effective_at": AT.isoformat(), "new_bar_per_day": -1},
                    {"effective_at": AT.isoformat(), "split_days": True}):
            self.write(bad)
            self.assertFalse(pf.load(self.dir), bad)
            self.assertEqual(pf.current(), pf.Switch(AT), bad)
            self.assertTrue(pf.error, bad)
        self.on(split_days=0)                             # a good file clears it
        self.assertEqual(pf.error, "")

    def test_an_unreadable_first_file_is_todays_rule(self):
        self.write("{")
        self.assertFalse(pf.load(self.dir))
        self.assertIsNone(pf.current())
        self.assertIn("JSONDecodeError", pf.error)


class Rule(Base):
    def test_a_period_is_new_from_the_date(self):
        self.on()
        self.assertFalse(pf.is_new(AT, BEFORE))           # not before the date, whatever its start
        self.assertTrue(pf.is_new(AT, AT))
        self.assertTrue(pf.is_new(AFTER.isoformat(), AFTER))
        self.assertTrue(pf.is_new(AFTER.timestamp(), AFTER))
        self.assertTrue(pf.is_new("2027-01-05T05:00:00Z", AFTER))
        self.assertFalse(pf.is_new(BEFORE, AFTER))        # running at the date: the filing is silent
        for unknown in (None, "", "soon", True):
            self.assertFalse(pf.is_new(unknown, AFTER), unknown)
        self.assertEqual((pf.floor_of(AT, 1.0, AFTER), pf.floor_of(BEFORE, 1.0, AFTER)), (0.01, 1.0))

    def test_running_periods_when_the_notice_says_so(self):
        self.on(running_periods=True)
        self.assertTrue(pf.is_new(BEFORE, AFTER))
        self.assertFalse(pf.is_new(BEFORE, BEFORE))
        self.assertFalse(pf.is_new(None, AFTER))

    def test_the_bar_and_its_random_half(self):
        self.on()
        self.assertEqual(pf.NEW_BAR_PER_DAY, 0.20)        # Jack 2026-12-10: "Yes, flat $0.20"
        self.assertEqual(pf.entry_rate(NEW_EV, AT, AFTER), 0.20)
        self.assertIsNone(pf.entry_rate(OLD_EV, AT, AFTER))
        self.assertIsNone(pf.entry_rate(NEW_EV, BEFORE, AFTER))
        last = AT + timedelta(days=14)
        self.assertIsNone(pf.entry_rate(OLD_EV, AT, last - timedelta(seconds=1)))
        self.assertEqual(pf.entry_rate(OLD_EV, AT, last), 0.20)

    def test_no_split_and_no_new_bar(self):
        self.on(split_days=0)
        self.assertEqual(pf.entry_rate(OLD_EV, AT, AFTER), 0.20)
        self.on(new_bar_per_day=None)
        self.assertIsNone(pf.entry_rate(NEW_EV, AT, AFTER))
        self.assertTrue(pf.is_new(AT, AFTER))             # the minimum moves without the bar

    def test_the_half_is_about_a_half(self):
        evs = [f"KXS{i}-27JAN05" for i in range(2000)]
        share = sum(map(pf.split_half, evs)) / len(evs)
        self.assertTrue(0.45 < share < 0.55, share)


class RewardDays(Base):
    def test_a_new_period_is_paid_by_the_day(self):
        self.on()
        a, day = AT.timestamp(), 86400.0
        old = (a - 7 * day, a - day / 2)
        self.assertEqual(pf.pay_units([old, (a, a + 2.5 * day)], 1.0),
                         [(0, *old, 1.0, False),
                          (1, a, a + day, 0.01, True), (1, a + day, a + 2 * day, 0.01, True),
                          (1, a + 2 * day, a + 2.5 * day, 0.01, True)])
        self.assertEqual(len(pf.pay_units([(a, a + 7 * day)], 1.0)), 7)

    def test_a_period_across_the_date(self):
        a, day = AT.timestamp(), 86400.0
        self.on()
        self.assertEqual(len(pf.pay_units([(a - day, a + day)], 1.0)), 1)
        self.on(running_periods=True)
        self.assertEqual(len(pf.pay_units([(a - day, a + day)], 1.0)), 2)

    def test_what_a_unit_pays(self):
        self.assertEqual(pf.paid(0.99, 1.0, False), 0.0)
        self.assertEqual(pf.paid(1.004, 1.0, False), 1.004)
        self.assertEqual(pf.paid(0.0099, 0.01, True), 0.0)
        self.assertEqual(pf.paid(0.01, 0.01, True), 0.01)
        self.assertAlmostEqual(pf.paid(0.2399, 0.01, True), 0.23)
        self.assertAlmostEqual(pf.paid(0.29, 0.01, True), 0.29)      # 28.999999999999996 cents


class Cli(Base):
    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = pf.main(list(argv))
        return rc, out.getvalue()

    def test_status_set_off(self):
        self.assertEqual(self.run_main("status"), (0, "payout minimum: $1.00 a market per period "
                                                      "(no date set for $0.01)\n"))
        self.assertFalse(os.path.exists(self.path))
        rc, out = self.run_main("set", "--at", "2027-01-05T00:00-05:00", "--note", "notice of 1/02")
        self.assertEqual(rc, 0)
        self.assertIn("for periods that start from 2027-01-05 05:00Z; a new market needs $0.20 a day "
                      "(a fixed half of the events keeps $1.10 to 2027-01-19 05:00Z)", out)
        self.assertEqual(pf.current(), pf.Switch(AT, note="notice of 1/02"))
        rc, out = self.run_main("set", "--at", "2027-01-05T05:00Z", "--running", "--no-new-bar")
        self.assertIn("in every period from 2027-01-05 05:00Z; a new market keeps the $1.10 bar", out)
        self.assertEqual(self.run_main("off")[0], 0)
        self.assertFalse(os.path.exists(self.path))
        self.assertIsNone(pf.current())
        self.assertEqual(self.run_main("off")[0], 0)      # twice is fine

    def test_a_bad_time_is_refused_and_writes_nothing(self):
        for at in ("2027-01-05T05:00", "2026-12-30T05:00Z", "tomorrow"):
            rc, out = self.run_main("set", "--at", at)
            self.assertEqual(rc, 1, at)
            self.assertTrue(out.startswith("! "), out)
            self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main()
