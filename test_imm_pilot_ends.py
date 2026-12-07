"""imm_pilot_ends.py tests -- a pilot's end, armed (Jack 2026-12-07, "yes to all of these asks", of
"Enrol KXSATRADEBAL at x1 as a pilot ... and end it at -$25 cumulative?"). Every test runs on a
temp status folder (configure() points imm_review there); nothing reads or writes the live tree."""
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()

import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from unittest import mock  # noqa: E402

import imm_review as rv  # noqa: E402
import imm_pilot_ends as pe  # noqa: E402

T0 = datetime(2026, 12, 10, 9, 40, tzinfo=timezone.utc)     # 04:40 ET, the review runner's hour
S = "KXSATRADEBAL"
ALLOW = ["KXALBERTASNAP", S, "KXUSISMSERV", "KXWMTFT"]


class PilotEndTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        os.makedirs(self.status)
        rv.configure(status_dir=self.status, review_dir=os.path.join(self.status, "daily_review"),
                     repo=self.root)
        self.addCleanup(rv.configure)
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("IMM_PILOT_ENDS_FILE", "IMM_EXTRA_ALLOW_FILE", "IMM_PILOT_ENDS"):
            os.environ.pop(k, None)
        self.assertTrue(pe.pilots_path().startswith(self.root))
        self.assertTrue(pe.allow_path().startswith(self.root))
        self.write(pe.allow_path(), {"series": ALLOW, "_note": "kept"})

    # ---- helpers
    def write(self, path, obj):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def pilot(self, frm="2026-12-07", end=-25, **extra):
        e = {"from": frm, "end_usd": end, "why": "test"}
        e.update(extra)
        self.write(pe.pilots_path(), {"_comment": "kept", "pilots": {S: e}})

    def day(self, iso, rows, ok=True):
        """One archived ET day: {ticker: (rew, pnl)}."""
        self.write(os.path.join(rv.ARCHIVE_DIR, iso + ".json"),
                   {"ok": ok, "f": ["rew", "pnl", "fills"],
                    "m": {t: [r, p, 1] for t, (r, p) in rows.items()}})

    def days(self, *nets):
        """Consecutive days from 12/07, each with the pilot's (rew, pnl) and another series'."""
        for i, (r, p) in enumerate(nets):
            self.day(f"2026-12-{7 + i:02d}", {f"{S}-26DEC31-T8.00": (r, p),
                                              "KXUSISMSERV-27JAN07-T55.0": (5.0, -900.0)})

    def main(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = pe.main(list(argv))
        return rc, buf.getvalue()

    # ---- the rule
    def test_no_pilot_nothing_happens(self):
        rc, out = self.main()
        self.assertEqual(rc, 0)
        self.assertIn("no pilot with an end is running", out)
        self.assertFalse(os.path.exists(pe.pilots_path()))
        self.assertEqual(self.read(pe.allow_path())["series"], ALLOW)

    def test_running_pilot_counts_its_own_series_from_its_day(self):
        self.pilot()
        self.day("2026-12-06", {f"{S}-26DEC31-T8.00": (0.0, -500.0)})     # before "from": not counted
        self.days((2.0, -10.0), (1.5, -3.0))                              # -9.50 so far
        lines, ended, blocked = pe.run(now=T0)
        self.assertEqual((ended, blocked), ([], False))
        self.assertIn("net -$9.50 over 2 day(s) from 2026-12-07", lines[0])
        self.assertIn("rewards +$3.50 modelled, trading -$13.00 marked", lines[0])
        self.assertIn("running (+$15.50 above the end)", lines[0])
        self.assertEqual(self.read(pe.allow_path())["series"], ALLOW)
        self.assertNotIn("ended", self.read(pe.pilots_path())["pilots"][S])

    def test_end_takes_it_out_and_stays_ended(self):
        self.pilot()
        self.days((2.0, -10.0), (1.0, -18.0))                             # -25.00: at the end
        rc, out = self.main()
        self.assertEqual(rc, pe.EXIT_ENDED)
        self.assertIn("ENDED -- out of extra_allow_series.json", out)
        allow = self.read(pe.allow_path())
        self.assertEqual(allow["series"], [x for x in ALLOW if x != S])  # the rest, in order
        self.assertEqual(allow["_note"], "kept")
        pil = self.read(pe.pilots_path())
        self.assertEqual(pil["_comment"], "kept")
        x = pil["pilots"][S]["ended"]
        self.assertEqual((x["net"], x["days"], x["last_day"], x["removed"]),
                         (-25.0, 2, "2026-12-08", True))
        # Jack puts it back by hand: the ended pilot is never judged again
        self.write(pe.allow_path(), {"series": ALLOW})
        self.days((2.0, -10.0), (1.0, -18.0), (0.0, -40.0))
        rc, out = self.main()
        self.assertEqual(rc, 0)
        self.assertIn("no pilot with an end is running", out)
        self.assertEqual(self.read(pe.allow_path())["series"], ALLOW)

    def test_already_out_of_the_allow_file(self):
        self.pilot()
        self.write(pe.allow_path(), {"series": ["KXWMTFT"]})
        self.days((0.0, -30.0))
        lines, ended, _ = pe.run(now=T0)
        self.assertEqual(ended, [S])
        self.assertIn("it was not in extra_allow_series.json any more", lines[0])
        self.assertFalse(self.read(pe.pilots_path())["pilots"][S]["ended"]["removed"])

    def test_a_missing_day_is_not_judged(self):
        self.pilot()
        self.day("2026-12-07", {f"{S}-26DEC31-T8.00": (0.0, -10.0)})
        self.day("2026-12-09", {f"{S}-26DEC31-T8.00": (0.0, -30.0)})       # 12/08 missing
        rc, out = self.main()
        self.assertEqual(rc, 1)
        self.assertIn("NOT JUDGED -- the archive is missing 2026-12-08", out)
        self.assertEqual(self.read(pe.allow_path())["series"], ALLOW)
        self.assertNotIn("ended", self.read(pe.pilots_path())["pilots"][S])

    def test_an_unreadable_day_is_not_judged(self):
        self.pilot()
        self.days((0.0, -30.0))
        with open(os.path.join(rv.ARCHIVE_DIR, "2026-12-08.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        rc, out = self.main()
        self.assertEqual(rc, 1)
        self.assertIn("2026-12-08 (will not read)", out)
        self.assertEqual(self.read(pe.allow_path())["series"], ALLOW)

    def test_dry_and_the_switch_change_nothing(self):
        self.pilot()
        self.days((0.0, -30.0))
        before = self.read(pe.pilots_path())
        rc, out = self.main("--dry")
        self.assertEqual(rc, 0)
        self.assertIn("DRY ", out)
        self.assertIn("WOULD END", out)
        os.environ["IMM_PILOT_ENDS"] = "0"
        rc, out = self.main()
        self.assertEqual(rc, 0)
        self.assertIn("WOULD END", out)
        self.assertIn("[IMM_PILOT_ENDS=0: nothing changed]", out)
        self.assertEqual(self.read(pe.allow_path())["series"], ALLOW)
        self.assertEqual(self.read(pe.pilots_path()), before)

    def test_files_that_will_not_read_change_nothing(self):
        self.days((0.0, -30.0))
        for bad in ({"pilots": {S: {"from": "2026-12-07", "end_usd": 25}}},     # not negative
                    {"pilots": {S: {"from": "12/07", "end_usd": -25}}},
                    {"pilots": [S]}):
            self.write(pe.pilots_path(), bad)
            rc, out = self.main()
            self.assertEqual(rc, 1, bad)
            self.assertIn("nothing ended, nothing saved", out)
        self.pilot()
        self.write(pe.allow_path(), {"series": "KXSATRADEBAL"})
        rc, out = self.main()
        self.assertEqual(rc, 1)
        self.assertNotIn("ended", self.read(pe.pilots_path())["pilots"][S])

    def test_show(self):
        self.pilot()
        self.days((2.0, -10.0))
        rc, out = self.main("show")
        self.assertEqual(rc, 0)
        self.assertIn(f"{S}: net -$8.00 over 1 day(s) from 2026-12-07, end at -$25.00", out)

    def test_a_pilot_before_its_first_archived_day(self):
        self.pilot(frm="2026-12-11")
        self.days((0.0, -30.0))                                          # all before "from"
        lines, ended, blocked = pe.run(now=T0)
        self.assertEqual((ended, blocked), ([], False))
        self.assertIn("net +$0.00 over 0 day(s)", lines[0])


if __name__ == "__main__":
    unittest.main()
