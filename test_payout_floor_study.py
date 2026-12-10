"""payout_floor_study: the floored-away accrual from the recon's calibration, and the markets
the last FULL selection refresh held out as payout_floor. Temp files only."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import payout_floor_study as pfs

CALIB = {"settled_cutoff": "2026-12-06T05:00:00Z",
         "post_amendment": {"cutover": "2026-08-01T19:13", "events": 3, "realization_factor": 1.07,
                            "series": {"KXRT": {"est": 10.0, "est_floor": 6.5, "n": 2},
                                       "KXA": {"est": 5.0, "est_floor": 5.0, "n": 1}}}}


def row(ts, ticker, decision, series="KXGRAMMY", rate=0.5, proj=0.8):
    return {"ts": ts, "ticker": ticker, "decision": decision, "series": series,
            "est_dollars_per_day": rate, "projected_total": proj}


class Study(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pfs-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_floored_away(self):
        fa = pfs.floored_away(CALIB)
        self.assertEqual((fa["est"], fa["est_floor"], fa["floored_away"], fa["share"]), (15.0, 11.5, 3.5, 0.2333))
        self.assertEqual((fa["days"], fa["per_day"]), (126.4, 0.03))        # 08-01 19:13 -> 12-06 05:00
        self.assertEqual(fa["top"], [{"series": "KXRT", "floored_away": 3.5, "events": 2}])

    def test_last_full_refresh_held_out(self):
        p = os.path.join(self.tmp, "selection_snapshot_2026-12-10.jsonl")
        full = [row("2026-12-10T17:00:00Z", f"KXG-{i}", "payout_floor" if i < 3 else "selected") for i in range(1000)]
        full.append(row("2026-12-10T17:00:00Z", "KXP-1", "payout_floor", series="KXPERF", rate=2.0, proj=0.05))
        partial = [row("2026-12-10T17:30:00Z", "KXG-1", "payout_floor")]        # a partial pass: skipped
        with open(p, "w", encoding="utf-8") as f:
            for r in full + partial:
                f.write(json.dumps(r) + "\n")
            f.write("not json\n")
        with mock.patch.object(pfs, "MIN_REFRESH_ROWS", 1000):
            s = pfs.study(self.tmp)
        ho = s["held_out"]
        self.assertEqual((ho["ts"], ho["markets"], ho["est_per_day"], ho["projected_total"]),
                         ("2026-12-10T17:00:00Z", 4, 3.5, 2.45))
        self.assertEqual(ho["projected_bands"], {"$0.50-1.10": 3, "under $0.10": 1})
        self.assertEqual([t["series"] for t in ho["top"]], ["KXPERF", "KXGRAMMY"])
        self.assertIn("error", s["floored_away"])                    # no calibration file here
        self.assertIn("Held out as payout_floor at the 2026-12-10T17:00:00Z refresh: 4 markets", pfs.render(s))


if __name__ == "__main__":
    unittest.main()
