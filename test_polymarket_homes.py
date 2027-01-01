"""Unit tests for polymarket_homes.py -- run: python -m unittest test_polymarket_homes"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import math
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone

import polymarket_homes as ph
import zillow_home_fair as zf

MIAMI, AUSTIN = "hpizlw-miamizhvi-dec-2027-01-16-gt475k", "hpizlw-austinzhvi-dec-2027-01-16-gt405k"
T = datetime(2027, 1, 3, 15, 0, tzinfo=timezone.utc).timestamp()
FILE = T - 18 * 86400.0          # when Zillow posted its last


class _Files(unittest.TestCase):
    def setUp(self):
        self.root, self.bot = tempfile.mkdtemp(), tempfile.mkdtemp()
        for d in (self.root, self.bot):
            self.addCleanup(shutil.rmtree, d, True)
        self.h, self.n = ph.Homes(), 0

    def write(self, where, name, obj):
        self.n += 1
        path = os.path.join(where, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(obj if isinstance(obj, str) else json.dumps(obj))
        os.utime(path, (T + self.n, T + self.n))
        return self.h.read(self.root, self.bot)

    def ours(self, at=FILE + 7200, month=(2026, 12), **cities):
        row = lambda mid: {"month": list(month), "mu": math.log(mid), "sd": 0.008}
        return self.write(self.root, "homes.json", {"generated_at": datetime.fromtimestamp(at, timezone.utc).isoformat(),
                                                    "cities": {c: row(v) for c, v in (cities or {"miami": 473000}).items()}})

    def watch(self, at=T, posted=FILE):
        return self.write(self.bot, "home_value_fair.json", {"checked_ts": at, "release_ts": posted})


class TestBets(unittest.TestCase):
    def test_what_a_slug_asks(self):
        self.assertEqual(ph.bet(AUSTIN), ("austin", (2026, 12), 405000.0))
        self.assertEqual(ph.bet("hpizlw-sanfranciscozhvi-jan-2027-02-16-gt1120k"), ("sanfrancisco", (2027, 1), 1120000.0))
        self.assertEqual(ph.bet("hpizlw-miamizhvi-feb-2027-03-16-gt475pt5k").strike, 475500.0)
        for slug in ("hpizlw-austinzhvi-xyz-2027-01-16-gt405k", "hpizlw-austinzhvi-dec-2027-01-16-lt405k", "hpizlw-austin-dec-2027-01-16-gt405k", "tac-x", ""):
            self.assertIsNone(ph.bet(slug), slug)

    def test_the_chance_is_the_kalshi_bots(self):
        for strike in (460000, 473000, 480000):
            self.assertAlmostEqual(ph.chance(math.log(473000), 0.008, strike), zf.p_above(math.log(473000), 0.008, strike))


class TestHomes(_Files):
    def test_within_fifteen_cents_of_the_model(self):
        self.assertTrue(self.ours())
        self.assertFalse(self.watch())                                       # the watch alone is nothing new to price
        self.assertEqual(self.h.out(MIAMI, T), "")
        p = ph.chance(math.log(473000), 0.008, 475000)
        hi, lo, ticker = self.h.limits(MIAMI)
        self.assertEqual((round(hi - p, 9), round(p - lo, 9), ticker), (0.15, 0.15, ""))

    def test_nothing_without_a_reading_of_its_city_and_month(self):
        none = "no forecast for its city and month"
        self.watch()
        self.assertEqual(self.h.out(MIAMI, T), none)
        self.ours()
        self.assertEqual([self.h.out(s, T) for s in (MIAMI, AUSTIN, MIAMI.replace("dec-2027-01", "jan-2027-02"))], ["", none, none])

    def test_a_new_file(self):
        """An hour without quotes, and until it is read."""
        self.ours()
        self.watch(posted=T - 60)
        self.assertEqual(self.h.out(MIAMI, T), "Zillow has just posted a new file")
        self.assertTrue(self.h.due())
        self.watch(at=T + 3600, posted=T - 60)
        self.assertEqual(self.h.out(MIAMI, T + 3600), "no forecast for its city and month")      # December's is no forecast any more
        self.ours(at=T + 60, month=(2027, 1))                               # began while the files were still coming
        self.assertTrue(self.h.due())
        self.ours(at=T + 1800, month=(2027, 1))
        self.assertFalse(self.h.due())
        self.assertEqual(self.h.out(MIAMI.replace("dec-2027-01", "jan-2027-02"), T + 3600), "")

    def test_nobody_watching(self):
        self.ours()
        self.assertEqual(self.h.out(MIAMI, T), "nobody watches Zillow's files")
        self.assertFalse(self.h.due())                                       # and nothing to read after
        self.watch()
        self.assertEqual([self.h.out(MIAMI, T + s) for s in (1800, 1801)], ["", "nobody watches Zillow's files"])

    def test_half_a_file_keeps_the_last(self):
        self.ours()
        self.watch()
        for text in ("{", "[]", "{}", '{"generated_at": "x", "cities": {}}', '{"cities": {"miami": {}}}'):
            self.assertFalse(self.write(self.root, "homes.json", text), text)
            self.write(self.bot, "home_value_fair.json", text)
            self.assertEqual(self.h.out(MIAMI, T), "", text)


class TestChild(_Files):
    MONTHS = [(2014 + i // 12, i % 12 + 1) for i in range(155)]              # to November 2026

    def rows(self, url, rids):
        self.reads.append((url, sorted(rids)))
        # rising a little each month, now less and now more
        values = [300000 * 1.003 ** i * (1 + 0.002 * math.sin(i)) for i in range(155)]
        return {r: {"months": self.MONTHS, "values": values} for r in rids if r != self.without}

    def test_both_files_are_read_and_every_city_forecast(self):
        self.reads, self.without = [], None
        now = datetime.fromtimestamp(FILE + 7200, timezone.utc)
        self.assertEqual(ph.child(self.root, self.rows, lambda: now), "8 cities")
        self.assertEqual([len(r) for _, r in self.reads], [7, 1])
        for (url, _), geo in zip(self.reads, ("Metro", "Neighborhood")):
            self.assertEqual(url, zf.file_url(geo, "uc_sfrcondo_tier_0.33_0.67_sm_sa"))      # the index the rules name
        self.watch()
        self.assertEqual([self.h.out(f"hpizlw-{c}zhvi-dec-2027-01-16-gt400k", T) for c in ph.REGIONS], [""] * 8)
        values = self.rows("", [1])[1]["values"]
        self.assertEqual(self.h.cities["miami"][1:], tuple(round(x, 6) for x in zf.first_print_dist(values, 1, "Metro")))

    def test_a_city_that_is_missing_is_said(self):
        self.reads, self.without = [], ph.REGIONS["austin"][1]
        self.assertEqual(ph.child(self.root, self.rows), "7 cities, nothing for austin")

    def test_a_read_that_fails_writes_nothing(self):
        def fail(url, rids):
            raise OSError("no route")
        with self.assertRaises(OSError):
            ph.child(self.root, fail)
        self.assertEqual(os.listdir(self.root), [])


if __name__ == "__main__":
    unittest.main()
