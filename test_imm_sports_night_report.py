"""imm_sports_night_report.py tests -- the sports season ladders' overnight size, its score and
its armed stop rule (R-261218-05; Jack 2026-12-29: "Do 3"). Every test runs on a temp status
folder (configure() points imm_review there); nothing reads or writes the live tree."""
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()

import csv  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
from datetime import date, datetime, timedelta, timezone  # noqa: E402
from unittest import mock  # noqa: E402

import imm_review as rv  # noqa: E402
import imm_sports_night_report as p  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
S = "KXNHLSEASONPPTS"
T = "KXNHLSEASONPPTS-27C90-CMCD"
NOW = datetime(2027, 1, 20, 12, tzinfo=timezone.utc)


class SportsNightTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        self.hourly = os.path.join(self.status, "daily_review", "moat", "hourly")
        self.cache = os.path.join(self.status, "dashboard", "cache")
        os.makedirs(self.hourly)
        os.makedirs(self.cache)
        rv.configure(status_dir=self.status, review_dir=os.path.join(self.status, "daily_review"),
                     repo=self.root)
        self.addCleanup(rv.configure)
        self.off = os.path.join(self.status, p.OFF_FILE)
        self.marks, self.later, self.fills = {}, {}, []

    # ---- helpers
    def hours(self, d, rows):
        """moat/hourly's file of ET day `d`: (series, hour, pool, rew, rest)."""
        with open(os.path.join(self.hourly, d.isoformat() + ".csv"), "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["series", "hour", "pool", "rew", "rest_h"])
            w.writerows(rows)

    def fill(self, d, hour, side="bid", px=50.0, n=10, worth=50.0, m4=None, t=T, **kw):
        """One fill at `hour` ET of `d`, its market worth `worth` now and `m4` 4 hours on."""
        ts = rv.et_bounds(d)[0] + hour * 3600 + 60
        fid = f"f{len(self.fills)}"
        self.fills.append({"ts": ts, "ticker": t, "series": t.split("-")[0], "our_book_side": side,
                           "yes_price_cents": px, "count": n, "fill_id": fid, **kw})
        self.marks[t] = {"v": worth}
        if m4 is not None:
            self.later[fid] = {"m4": [m4]}

    def save(self):
        for name in os.listdir(self.status):
            if name.startswith("fills_"):
                os.remove(os.path.join(self.status, name))
        for f in self.fills:
            u = datetime.fromtimestamp(f["ts"], timezone.utc).date()
            with open(os.path.join(self.status, f"fills_{u}.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(f) + "\n")
        for name, x in (("markets_meta.json", self.marks), ("markouts_h.json", self.later)):
            with open(os.path.join(self.cache, name), "w", encoding="utf-8") as fh:
                json.dump(x, fh)

    def night(self, n, rew=10.0, loss=0.0, rest=1000.0, m4c=None):
        """Trial night n (0 = the first): `rew` $ on `rest` $ resting through its 7 hours, and
        `loss` $ of trading loss on one 100-contract fill of its own market."""
        d = p.START + timedelta(days=n)
        self.hours(d, [(S, h, 20, rew / 7, rest) for h in range(7)] + [(S, 12, 20, 999.0, 9e6)])
        if loss or m4c is not None:
            self.fill(d, 3, "bid", 50.0, 100, 50.0 - loss, None if m4c is None else 50.0 + m4c,
                      t=f"{T}{'N' if n < 0 else ''}{abs(n)}")

    def before(self, rew=10.0, **kw):
        for n in range(-p.BASE_DAYS, 0):
            self.night(n, rew=rew, **kw)

    def score(self, n):
        self.save()
        return p.build(self.status, p.START + timedelta(days=n), NOW)

    def main(self, *argv):
        self.save()
        out = io.StringIO()
        with redirect_stdout(out):
            rc = p.main(list(argv))
        return rc, out.getvalue()

    def through(self, n):
        return ("--day", (p.START + timedelta(days=n)).isoformat())

    # ---- the bot's side of it
    def test_the_ladders_dates_hours_and_file_are_the_bots(self):
        import incentive_mm as imm
        self.assertEqual(set(p.SERIES), set(imm.SPORTS_NIGHT_SERIES))
        self.assertEqual(p.OFF_FILE, imm.SPORTS_NIGHT_OFF_FILE)
        self.assertEqual((0, p.LAST_HOUR), imm.SPORTS_NIGHT_ET)
        self.assertEqual(p.START.isoformat(), str(imm.SPORTS_NIGHT_FROM))
        self.assertEqual((p.START + timedelta(days=p.DAYS)).isoformat(), str(imm.SPORTS_NIGHT_UNTIL))
        import imm_sibling
        self.assertIn(p.OFF_FILE, imm_sibling.INPUT_FILES)

    # ---- the score
    def test_a_night_is_its_paid_hours_and_their_fills(self):
        d = p.START
        self.hours(d, [(S, 0, 20, 1.5, 700.0), (S, 6, 20, 2.5, 700.0), (S, 7, 20, 50.0, 9e5),
                       (S, 3, 0, 8.0, 9e5), ("KXNFLSZNRECORD", 2, 5, 1.0, 700.0),
                       ("KXNCAAFTOPSEED", 2, 5, 70.0, 9e5)])
        self.fill(d, 0, "bid", 40.0, 10, 45.0, 41.0, t="KXNHLSEASONPPTS-A-1")           # +$0.50, +1c
        self.fill(d, 6, "ask", 40.0, 20, 45.0, 43.0, t="KXNHLSEASONPPTS-A-2")           # -$1.00, -3c
        self.fill(d, 2, "ask", 90.0, 5, 95.0, 80.0, t="KXNFLSZNRECORD-A-1", is_pad=True)  # -$0.25; no mark-out
        self.fill(d, 2, "bid", 50.0, 7, 0.0, 0.0, t="KXNFLSZNRECORD-A-2", is_taker=True)  # -$3.50; the same
        self.fill(d, 3, "bid", 50.0, 100, 0.0, 0.0, t="KXNHLSEASONPPTS-A-3")            # an unpaid hour
        self.fill(d, 7, "bid", 50.0, 100, 0.0, 0.0, t="KXNHLSEASONPPTS-A-4")            # by day
        self.fill(d, 2, "bid", 50.0, 100, 0.0, 0.0, t="KXNCAAFTOPSEED-A-1")             # not a member
        s = self.score(0)
        a = s["tot"]
        self.assertAlmostEqual(a["rew"], 5.0)
        self.assertAlmostEqual(a["pnl"], 0.5 - 1.0 - 0.25 - 3.5)
        self.assertEqual((a["cts"], a["rest"], a["m4_cts"]), (42, 2100.0, 30))
        self.assertAlmostEqual(p.cents(a), (10 * 1.0 - 20 * 3.0) / 30)
        self.assertAlmostEqual(p.per_1k(a), 24000 * (5.0 - 4.25) / 2100.0)
        self.assertEqual((s["verdict"], s["n_days"], s["n_quoted"]), ("RUNNING", 1, 1))
        self.marks.pop("KXNHLSEASONPPTS-A-1")                    # nothing values it: said, not guessed
        s = self.score(0)
        self.assertEqual(s["tot"]["unvalued"], 10)
        self.assertIn("; 10 contracts without a mark", p.record_of(s))

    def test_a_settlement_beats_the_mark(self):
        self.night(0, loss=20.0)
        self.assertAlmostEqual(self.score(0)["tot"]["pnl"], -20.0)
        with open(os.path.join(self.status, "settlements_2027-01-10.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"ticker": T + "0", "result": "yes"}) + "\n")
        self.assertAlmostEqual(self.score(0)["tot"]["pnl"], 50.0)

    def test_night_14_keeps_it_only_on_both_marks(self):
        self.before()
        for n in range(14):
            self.night(n, rew=15.1, rest=1500.0, m4c=-3.0)       # just over the $ per $1k, on 1.5x
        self.assertEqual(self.score(12)["verdict"], "RUNNING")
        s = self.score(13)
        self.assertEqual((s["verdict"], s["n_days"], s["n_quoted"]), ("KEEP", 14, 14))
        self.assertAlmostEqual(p.per_1k(s["tot"]) / p.per_1k(s["base"]), 15.1 / 15.0)
        self.assertEqual(self.score(20)["n_days"], 14)           # nothing past the last night counts
        self.fills = []
        for n in range(14):
            self.night(n, rew=15.1, rest=1500.0, m4c=-3.5)
        self.assertEqual(self.score(13)["verdict"], "NOT KEPT")  # the mark-out's bar is -3.4c
        self.fills = []
        for n in range(14):
            self.night(n, rew=14.0, rest=1500.0, m4c=0.0)
        self.assertEqual(self.score(13)["verdict"], "NOT KEPT")  # less per $1k than before
        self.assertEqual(p.review_rows(self.status, p.START + timedelta(days=13))[0]["status"], "NOT KEPT")

    def test_too_few_nights_is_no_read(self):
        self.before()
        for n in range(4):
            self.night(n)
        s = self.score(13)
        self.assertEqual((s["verdict"], s["n_days"], s["n_quoted"]), ("NO READ", 14, 4))
        self.night(4)
        self.assertEqual(self.score(13)["verdict"], "KEEP")      # no fills: the $ alone
        self.assertIn("4 h mark-out no fills", p.record_of(self.score(13)))
        self.assertIn("nothing resting", p.record_of(p.build(self.status, p.START, NOW, self.root)))

    # ---- the stop rule
    def test_three_losing_nights_running_end_it_once(self):
        self.before()
        for n, loss in enumerate((12.0, 11.0, 5.0, 12.0, 13.0)):     # against $10 of rewards
            self.night(n, loss=loss)
        rc, out = self.main("--enforce", *self.through(4))
        self.assertEqual(rc, 0)
        self.assertIn("RUNNING, nothing to do", out)
        self.assertIn("2 night(s) running under $0", out)
        self.assertFalse(os.path.exists(self.off))
        self.night(5, loss=40.0, rest=50.0)                      # hardly rested: no reading
        self.assertEqual(self.score(5)["run"], 2)                # night 6: no file at all
        self.night(7, loss=14.0)
        self.assertEqual(self.score(7)["stop_day"], p.START + timedelta(days=7))
        rc, out = self.main("--enforce", "--dry", *self.through(7))
        self.assertEqual(rc, 0)
        self.assertIn("would end it", out)
        self.assertFalse(os.path.exists(self.off))
        self.assertEqual(self.main("--enforce", *self.through(6))[0], 0)      # through the night before
        rc, out = self.main("--enforce", *self.through(7))
        self.assertEqual(rc, 3)
        self.assertIn("ENDED: the ladders are back at their usual overnight size", out)
        self.assertIn("(01/02 -$2.00, 01/03 -$3.00, 01/06 -$4.00)", out)
        with open(self.off, encoding="utf-8") as fh:
            self.assertIn("stopped after the night of 2027-01-06", fh.read())
        self.assertEqual(self.main("--enforce", *self.through(8))[0], 0)      # the next mornings: nothing more
        self.night(8, rew=500.0)                                 # and its score stands still
        s = self.score(8)
        self.assertEqual((s["verdict"], s["n_days"]), ("STOP", 8))
        self.assertIn("stop rule fired 01/06", p.record_of(s))
        self.marks[T + "3"] = {"v": 90.0}                        # a mark that moved since: still that night's stop
        self.assertEqual(self.score(8)["stop_day"], p.START + timedelta(days=7))

    def test_the_file_it_writes_puts_the_bot_back(self):
        import incentive_mm as imm
        for n in range(3):
            self.night(n, loss=30.0)
        at = rv.et_bounds(date(2027, 1, 3))[0] + 3 * 3600
        with mock.patch.object(imm, "STATUS_DIR", self.status):
            imm._off_files.clear()
            self.addCleanup(imm._off_files.clear)
            self.assertEqual(imm.sports_night_step(S, at), 1.5)
            self.assertEqual(self.main("--enforce", *self.through(2))[0], 3)
            imm._off_files.clear()
            self.assertEqual(imm.sports_night_step(S, at), 1.0)

    def test_ended_by_hand_reads_off(self):
        for n in range(2):
            self.night(n)
        with open(self.off, "w", encoding="utf-8") as fh:
            fh.write("by hand")
        self.assertEqual(self.score(1)["verdict"], "OFF")
        self.assertEqual(self.main("--enforce", *self.through(1))[0], 0)

    def test_before_the_first_night_nothing_runs(self):
        rc, out = self.main("--enforce", "--day", "2026-12-29")
        self.assertEqual(rc, 0)
        self.assertIn("the first is 2026-12-30; nothing to score through 2026-12-29", out)
        self.assertEqual(self.main(*self.through(0))[0], 0)      # an empty archive
        self.assertEqual(p.review_rows(self.status, p.START - timedelta(days=1)), [])

    # ---- its two callers
    def test_the_row(self):
        self.before(rew=1234.0, loss=123.0, m4c=-12.0)
        for n in range(14):
            self.night(n, rew=1234.0, loss=1300.0 if n > 11 else 1.0, m4c=-12.0)
        self.save()
        r, = p.review_rows(self.status, p.START)
        self.assertEqual((r["key"], r["kind"], r["status"], r["days_left"]), ("sports-night", "ab", "RUNNING", 13.0))
        self.assertAlmostEqual(r["day"]["net"], 1233.0)
        self.assertEqual(r["until"], rv.et_bounds(date(2027, 1, 13))[0])
        self.assertIn("night 1 of 14, 1 quoted; net ", r["record"])
        for n in (0, 12, 13):
            r, = p.review_rows(self.status, p.START + timedelta(days=n))
            self.assertLessEqual(len(r["record"]), 255, r["record"])          # the evidence cell holds 260
        last = p.START + timedelta(days=13)
        r, = p.review_rows(self.status, last + timedelta(days=14))
        self.assertEqual((r["days_left"], r["day"]["net"]), (0.0, 0))
        self.assertEqual(p.review_rows(self.status, last + timedelta(days=15)), [])

    def test_the_review_shows_the_row_and_a_failure_is_a_line(self):
        self.night(0)
        self.save()
        te = rv.sec_tests(p.START, {"books": {"strategies": []}})
        self.assertIn("sports-night", [r["key"] for r in te["tests"]])
        L = []
        rv._ev_tests({"tests": te}, L.append)
        self.assertIn("| Sports season ladders x1.5 overnight | RUNNING |", "\n".join(L))
        with mock.patch.object(p, "review_rows", side_effect=ValueError("bad row")):
            te = rv.sec_tests(p.START, {"books": {"strategies": []}})
        self.assertEqual(te["night_error"], "ValueError: bad row")
        L = []
        rv._ev_tests({"tests": te}, L.append)
        self.assertIn("The sports ladders' overnight row FAILED: ValueError: bad row", "\n".join(L))

    def test_the_launcher_enforces_it_every_morning(self):
        with open(os.path.join(HERE, "run_imm_daily_review.ps1"), encoding="utf-8-sig") as fh:
            s = fh.read()
        self.assertEqual(len(re.findall(r'\$snArgs = "imm_sports_night_report\.py --enforce --day \$Day"', s)), 1)
        self.assertIn('if ($NoEmail -or $SkipClaude -or $DayGiven -or ($CodeDir -ne $Repo)) { $snArgs += " --dry" }', s)
        self.assertLess(s.index("collect --day $Day"), s.index("$snArgs ="))
        self.assertLess(s.index("$ppArgs ="), s.index("$snArgs ="))
        self.assertLess(s.index("$snArgs ="), s.index("# 2. the analysis"))


if __name__ == "__main__":
    unittest.main()
