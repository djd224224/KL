"""twc_stations.py: the station list of The Weather Company's Kalshi dashboard (Jack
2026-12-17: "make sibling precip, snow, and tornado series autoquote too"). A made-up
list; nothing is read from the network and the only files written are under a temp
directory."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest

import twc_stations as tw

# the live list's own names (2026-12-17), padded to MIN_ROWS with made-up stations
NAMED = [("KORD", "Chicago (O'Hare)", "America/Chicago"), ("KMDW", "Chicago (Midway)", "America/Chicago"),
         ("KDCA", "Washington, DC", "America/New_York"), ("KCLT", "Charlotte", "America/New_York"),
         ("KPDX", "Portland, OR", "America/Los_Angeles"), ("KPWM", "Portland, ME", "America/New_York"),
         ("KSGF", "Springfield", "America/Chicago"), ("KVSF", "Springfield, VT", "America/New_York"),
         ("KHOU", "Houston (Hobby)", "America/Chicago"),
         ("KIAH", "Houston (Bush Intercontinental)", "America/Chicago"),
         ("KSTL", "St Louis", "America/Chicago"), ("KPHX", "Phoenix", "America/Phoenix"),
         ("PHNL", "Honolulu", "Pacific/Honolulu")]


def raw(n_pad=10):
    rows = [{"icaoId": i, "stationName": n, "timezone": z} for i, n, z in NAMED]
    rows += [{"icaoId": f"KZ{j:02d}", "stationName": f"Padtown {j}", "timezone": "America/Chicago"}
             for j in range(n_pad)]
    return rows


class TestMatch(unittest.TestCase):
    def setUp(self):
        self.rows = tw.clean(raw())

    def place(self, p):
        row, st = tw.by_place(p, self.rows)
        return (row["icao"] if row else None), st

    def test_the_whole_name_first(self):
        self.assertEqual(self.place("Chicago (O'Hare)"), ("KORD", None))
        self.assertEqual(self.place("Washington DC"), ("KDCA", None))        # the rules drop the comma
        self.assertEqual(self.place("Washington, DC"), ("KDCA", None))
        self.assertEqual(self.place("Portland, OR"), ("KPDX", None))
        self.assertEqual(self.place("St. Louis"), ("KSTL", None))
        self.assertEqual(self.place("Springfield"), ("KSGF", None))
        self.assertEqual(self.place("Springfield, VT"), ("KVSF", None))

    def test_a_name_two_stations_answer_is_none(self):
        for p in ("Chicago", "Houston", "Portland", "Nowhere", "", "Chicago (Meigs)"):
            self.assertEqual(self.place(p), (None, None), p)

    def test_a_trailing_state_is_dropped_and_handed_back_to_check(self):
        self.assertEqual(self.place("Charlotte, NC"), ("KCLT", "NC"))
        # the list's one Springfield is Missouri's: the caller must refuse Illinois
        self.assertEqual(self.place("Springfield, IL"), ("KSGF", "IL"))
        self.assertEqual(self.place("Houston, TX"), (None, None))            # still two

    def test_by_id_and_standard_time(self):
        self.assertEqual(tw.by_icao("kclt", self.rows)["name"], "Charlotte")
        self.assertIsNone(tw.by_icao("KXXX", self.rows))
        self.assertEqual([tw.lst_hours(z) for z in ("America/New_York", "America/Chicago",
                                                    "America/Phoenix", "Pacific/Honolulu")],
                         [5, 6, 7, 10])
        self.assertIsNone(tw.lst_hours("Asia/Kolkata"))                      # not whole hours
        self.assertIsNone(tw.lst_hours("Not/AZone"))


class TestList(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="twc_test_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.path = os.path.join(self.dir, "twc_stations.json")
        tw._mem.clear()
        self.addCleanup(tw._mem.clear)
        self.calls = 0

    def fetch(self, rows=None, fail=False):
        def f():
            self.calls += 1
            if fail:
                raise OSError("down")
            return raw() if rows is None else rows
        return f

    def test_a_short_or_broken_list_is_no_list(self):
        self.assertEqual(tw.clean(raw(n_pad=2)), [])                         # under MIN_ROWS
        self.assertEqual(tw.clean("nope"), [])
        rows = tw.clean(raw() + [{"icaoId": "bad id", "stationName": "x", "timezone": "y"},
                                 {"icaoId": "KAAA", "stationName": "", "timezone": "y"}])
        self.assertEqual(len(rows), len(NAMED) + 10)

    def test_read_once_a_day_and_kept_on_disk(self):
        a = tw.stations(1000.0, self.fetch(), self.path)
        self.assertEqual(len(a), len(NAMED) + 10)
        tw.stations(1000.0 + 3600, self.fetch(), self.path)
        self.assertEqual(self.calls, 1)                                      # memory
        tw._mem.clear()
        tw.stations(1000.0 + 7200, self.fetch(), self.path)
        self.assertEqual(self.calls, 1)                                      # disk
        with open(self.path, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["at"], 1000.0)
        tw.stations(1000.0 + tw.TTL_SECS + 1, self.fetch(), self.path)
        self.assertEqual(self.calls, 2)                                      # a day on

    def test_a_failed_read_uses_the_old_list_for_a_while_then_nothing(self):
        tw.stations(1000.0, self.fetch(), self.path)
        tw._mem.clear()
        later = 1000.0 + tw.TTL_SECS + 5
        self.assertEqual(len(tw.stations(later, self.fetch(fail=True), self.path)), len(NAMED) + 10)
        self.assertEqual(len(tw.stations(later, self.fetch(rows=[]), self.path)), len(NAMED) + 10)
        tw._mem.clear()
        self.assertEqual(tw.stations(1000.0 + tw.STALE_MAX_SECS + 5, self.fetch(fail=True), self.path), [])
        # a failed read is not tried again at once (a writer asks per market)
        n = self.calls
        self.assertEqual(tw.stations(1000.0 + tw.STALE_MAX_SECS + 60, self.fetch(), self.path), [])
        self.assertEqual(self.calls, n)
        self.assertEqual(len(tw.stations(1000.0 + tw.STALE_MAX_SECS + 5 + tw.RETRY_SECS,
                                         self.fetch(), self.path)), len(NAMED) + 10)
        self.assertEqual(self.calls, n + 1)
        # and with no file at all: nothing, never an error
        self.assertEqual(tw.stations(5.0, self.fetch(fail=True), os.path.join(self.dir, "none.json")), [])


if __name__ == "__main__":
    unittest.main()
