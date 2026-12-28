"""imm_precip_pull_report.py tests -- the precipitation pull's split test, its score and its
armed stop rule (R-261222-03; Jack 2026-12-23: "Do all"). Every test runs on a temp status
folder (configure() points imm_review there); nothing reads or writes the live tree."""
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()

import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
from datetime import date, timedelta  # noqa: E402

import imm_review as rv  # noqa: E402
import imm_precip_pull_report as p  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
S = "KXPRECIPDAYSWEEKDAYS-01DEC26-01JUN27-"
TENS, TWENTIES = ("ATL", "DEN", "PHX"), ("BOS", "CHI", "MIA")


class PrecipPullTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        os.makedirs(self.status)
        rv.configure(status_dir=self.status, review_dir=os.path.join(self.status, "daily_review"),
                     repo=self.root)
        self.addCleanup(rv.configure)
        self.off = os.path.join(self.status, p.OFF_FILE)

    # ---- helpers
    def day(self, n, r10=1.0, m10=-0.05, m20=-0.05, rest=1000.0, cts=100.0, series=S):
        """Test day n (0 = the first): $10 per $1k resting in the 20c half, r10 times that in
        the 10c half, `cts` contracts a city at m10 / m20 $ a contract after 4 hours."""
        f = ["rew", "pnl", "rest", "fills", "cts", "m4", "m4_cts"]
        m = {}
        for cities, x, mo in ((TENS, r10, m10), (TWENTIES, 1.0, m20)):
            for i, c in enumerate(cities):
                q = cts * (i + 1)
                m[series + c] = [rest * x / 100.0, -1.0, rest, 1, q, mo * q * (1 + i / 10.0), q]
        m["KXRAINNYC-26DEC24-T0"] = [900.0, 0.0, 1.0, 1, 9.0, -99.0, 9.0]      # not in the test
        os.makedirs(rv.ARCHIVE_DIR, exist_ok=True)
        iso = (p.START + timedelta(days=n)).isoformat()
        with open(os.path.join(rv.ARCHIVE_DIR, iso + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"f": f, "m": m}, fh)

    def score(self, n):
        return p.build(self.status, p.START + timedelta(days=n))

    def main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = p.main(list(argv))
        return rc, out.getvalue()

    # ---- the bot's side of it
    def test_the_halves_file_and_dates_are_the_bots(self):
        import incentive_mm as imm
        cities = ("ATL AUS BAL BOS CAE CHI CLT DAL DC DEN DET EWR HOU LAX LV MIA MIN MKE NASH NOLA NYC OKC "
                  "PDX PHL PHX PIT SAC SEA SFO SLC STL STP TPA").split()
        for c in cities:
            for s in p.SERIES:
                self.assertEqual(p.tight(s + "-01DEC26-01JUN27-" + c), imm.precip_pull_tight(s + "-X-" + c), c)
        self.assertTrue(all(p.tight(S + c) for c in TENS))
        self.assertFalse(any(p.tight(S + c) for c in TWENTIES))
        self.assertEqual(p.OFF_FILE, imm.PRECIP_DAYS_PULL_OFF_FILE)
        self.assertEqual((p.START + timedelta(days=p.DAYS)).isoformat(), imm.PRECIP_DAYS_PULL_UNTIL)
        self.assertEqual((imm.PRECIP_DAYS_PULL_C_ARM, imm.PRECIP_DAYS_BOOK_BAND_CENTS), (10, 20))

    # ---- the score
    def test_a_running_day(self):
        self.day(0, r10=0.9, m10=-0.02, m20=-0.05)
        s = self.score(0)
        self.assertEqual((s["verdict"], s["n_days"], s["run"]), ("RUNNING", 1, 0))
        self.assertAlmostEqual(s["ratio"], 0.9)
        self.assertAlmostEqual(s["m10"], -0.02 * (100 + 220 + 360) / 600 * 100)
        self.assertAlmostEqual(s["m20"], -0.05 * (100 + 220 + 360) / 600 * 100)
        self.assertEqual(s["t10"]["m4_cts"], 600.0)
        r, = p.review_rows(self.status, p.START)
        self.assertEqual((r["key"], r["kind"], r["status"], r["days_left"]), ("precip-pull", "ab", "RUNNING", 27.0))
        self.assertAlmostEqual(r["day"]["net"], 27.0 + 30.0 - 6.0)
        self.assertEqual(r["day"]["markets"], 6)
        self.assertEqual(r["until"], rv.et_bounds(date(2027, 1, 21))[0])
        self.assertEqual(r["series"], sorted(p.series_set(self.status)))
        self.assertIn("KXPRECIPDAYSWEEKDAYS", r["series"])
        self.assertIn("day 1 of 28; 4 h mark-out a contract: 10c half -2.3c (600 contracts), 20c half -5.7c "
                      "(600 contracts), 90% range of the gap ", r["record"])
        self.assertIn("; rewards per $1k 10c/20c 0.90x", r["record"])
        self.assertLessEqual(len(r["record"]), 255)              # the evidence cell holds 260

    def test_the_winner_is_the_better_4_hour_mark_out_and_only_on_day_28(self):
        for n in range(28):
            self.day(n, r10=0.8, m10=-0.02, m20=-0.05)           # fewer rewards, better fills: 10c
        self.assertEqual(self.score(26)["verdict"], "RUNNING")
        s = self.score(27)
        self.assertEqual(s["verdict"], "10C WINS")
        self.assertGreater(s["range"][0], 0)
        self.assertNotIn("too close", p.record_of(s))
        self.assertEqual(self.score(40)["n_days"], 28)           # nothing past the last day counts
        for n in range(28):
            self.day(n, m10=-0.0502 if n % 2 else 0.0498, m20=0.0)
        s = self.score(27)
        self.assertEqual(s["verdict"], "20C WINS")
        self.day(27, m10=0.4, m20=-0.4, cts=0.0)
        for n in range(27):
            self.day(n, cts=0.0)
        self.assertEqual(self.score(27)["verdict"], "NO READ")
        self.assertIn("10c half no fills", p.record_of(self.score(27)))

    def test_a_gap_the_cities_disagree_on_reads_too_close(self):
        self.day(0)
        path = os.path.join(rv.ARCHIVE_DIR, p.START.isoformat() + ".json")
        with open(path, encoding="utf-8") as fh:
            b = json.load(fh)
        for c, v in zip(TENS, (-30.0, 25.0, 12.0)):
            b["m"][S + c][5] = v
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(b, fh)
        s = self.score(0)
        self.assertTrue(s["range"][0] < 0 < s["range"][1])
        self.assertIn("(too close to call)", p.record_of(s))
        self.assertEqual(s["range"], self.score(0)["range"])     # the same draw every time

    def test_the_row_starts_with_the_test_and_ends_two_weeks_after_it(self):
        self.assertEqual(p.review_rows(self.status, p.START - timedelta(days=1)), [])
        for n in range(28):
            self.day(n)
        last = p.START + timedelta(days=27)
        r, = p.review_rows(self.status, last + timedelta(days=14))
        self.assertEqual((r["days_left"], r["day"]["net"]), (0.0, 0))
        self.assertEqual(p.review_rows(self.status, last + timedelta(days=15)), [])

    def test_a_series_the_writer_enrolled_since_counts(self):
        self.day(0, series="KXPRECIPNEW-01JAN27-")
        self.assertEqual(self.score(0)["t10"]["markets"], 0)
        with open(os.path.join(self.status, p.FAIR_FILE), "w", encoding="utf-8") as fh:
            json.dump({"series": {"KXPRECIPNEW": {"kind": "x"}}, "markets": {}}, fh)
        self.assertEqual(self.score(0)["t10"]["markets"], 3)
        with open(os.path.join(self.status, p.FAIR_FILE), "w", encoding="utf-8") as fh:
            fh.write("[1")
        self.assertEqual(p.series_set(self.status), set(p.SERIES))

    # ---- the stop rule
    def test_three_days_running_end_it_once(self):
        for n, r in enumerate((0.7, 0.7, 0.8, 0.7, 0.75)):
            self.day(n, r10=r)
        rc, out = self.main("--enforce")
        self.assertEqual(rc, 0)
        self.assertIn("RUNNING, nothing to do", out)
        self.assertIn("2 day(s) running at 0.75x or less", out)
        self.assertFalse(os.path.exists(self.off))
        self.day(5, r10=0.5, rest=20.0)                          # hardly rested: no reading
        self.assertEqual(self.score(5)["run"], 2)
        self.day(7, r10=0.6)                                     # day 6: no archive at all
        self.assertEqual(self.score(7)["stop_day"], p.START + timedelta(days=7))
        rc, out = self.main("--enforce", "--dry")
        self.assertEqual(rc, 0)
        self.assertIn("would end it", out)
        self.assertFalse(os.path.exists(self.off))
        rc, out = self.main("--enforce", "--day", (p.START + timedelta(days=6)).isoformat())
        self.assertEqual(rc, 0)                                  # through the day before: not yet
        rc, out = self.main("--enforce")
        self.assertEqual(rc, 3)
        self.assertIn("ENDED: every city pulls at 20c again", out)
        self.assertIn("(12/27 0.70x, 12/28 0.75x, 12/31 0.60x)", out)
        with open(self.off, encoding="utf-8") as fh:
            self.assertIn("12/31 0.60x", fh.read())
        rc, out = self.main("--enforce")                         # the next mornings: nothing more
        self.assertEqual(rc, 0)
        self.day(8, m10=9.0)                                     # and its score stands still
        s = self.score(8)
        self.assertEqual((s["verdict"], s["n_days"]), ("STOP", 8))
        self.assertIn("stop rule fired 12/31", p.record_of(s))

    def test_the_file_it_writes_puts_the_bot_back_at_20c(self):
        import incentive_mm as imm
        from unittest import mock
        t, now = S + "ATL", rv.et_bounds(date(2027, 1, 3))[0]
        for n in range(3):
            self.day(n, r10=0.5)
        with mock.patch.object(imm, "STATUS_DIR", self.status):
            imm._off_files.clear()
            self.addCleanup(imm._off_files.clear)
            self.assertEqual(imm.precip_days_band_c(t, now), 10)
            self.assertEqual(self.main("--enforce")[0], 3)
            imm._off_files.clear()
            self.assertEqual(imm.precip_days_band_c(t, now), 20)

    def test_ended_by_hand_reads_off(self):
        self.day(0)
        with open(self.off, "w", encoding="utf-8") as fh:
            fh.write("by hand")
        self.assertEqual(self.score(0)["verdict"], "OFF")
        self.assertEqual(self.main("--enforce")[0], 0)

    def test_before_the_first_day_nothing_runs(self):
        os.makedirs(rv.ARCHIVE_DIR, exist_ok=True)
        rc, out = self.main("--enforce", "--day", "2026-12-23")
        self.assertEqual(rc, 0)
        self.assertIn("its first full day is 2026-12-24", out)
        self.assertEqual(self.main()[0], 0)                      # an empty archive

    # ---- its two callers
    def test_the_review_shows_the_row_and_a_failure_is_a_line(self):
        from unittest import mock
        self.day(0)
        te = rv.sec_tests(p.START, {"books": {"strategies": []}})
        self.assertEqual([r["key"] for r in te["tests"]], ["precip-pull"])
        L = []
        rv._ev_tests({"tests": te}, L.append)
        self.assertIn("| Precipitation pull 10c / 20c | RUNNING |", "\n".join(L))
        with mock.patch.object(p, "review_rows", side_effect=ValueError("bad row")):
            te = rv.sec_tests(p.START, {"books": {"strategies": []}})
        L = []
        rv._ev_tests({"tests": te}, L.append)
        self.assertIn("The precipitation pull test's row FAILED: ValueError: bad row", "\n".join(L))

    def test_the_launcher_enforces_it_every_morning(self):
        with open(os.path.join(HERE, "run_imm_daily_review.ps1"), encoding="utf-8-sig") as fh:
            s = fh.read()
        self.assertEqual(len(re.findall(r'\$ppArgs = "imm_precip_pull_report\.py --enforce --day \$Day"', s)), 1)
        self.assertIn('if ($NoEmail -or $SkipClaude -or $DayGiven -or ($CodeDir -ne $Repo)) { $ppArgs += " --dry" }', s)
        self.assertLess(s.index("collect --day $Day"), s.index("$ppArgs ="))
        self.assertLess(s.index("$ppArgs ="), s.index("# 2. the analysis"))


if __name__ == "__main__":
    unittest.main()
