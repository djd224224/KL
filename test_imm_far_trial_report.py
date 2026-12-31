"""imm_far_trial_report.py tests -- the far-dated trial's score and its armed end rule (Jack
2026-12-31: "Don't drop far dated trial. Build with KPI block lifted."). Every test runs on a temp
status folder (configure() points imm_review there); nothing reads or writes the live tree."""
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

import imm_far_trial_report as p  # noqa: E402
import imm_review as rv  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
S = "KXPRIMEENGCONSUMPTION"
T = "KXPRIMEENGCONSUMPTION-30-T"
NOW = datetime(2027, 4, 20, 12, tzinfo=timezone.utc)


class FarTrialTests(unittest.TestCase):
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

    def credits(self, *rows):
        with open(os.path.join(self.status, "reward_credits.csv"), "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["credit_date", "event_ticker", "amount", "kind"])
            w.writerows(rows)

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

    def day(self, n, rew=5.0, loss=0.0, rest=1000.0, m4c=None):
        """Trial day n (0 = the first): `rew` $ over its 24 hours, and `loss` $ of trading loss
        on one 100-contract fill of its own market."""
        d = p.START + timedelta(days=n)
        self.hours(d, [(S, h, 20, rew / 24, rest) for h in range(24)] + [("KXHIGHNY", 12, 20, 999.0, 9e6)])
        if loss or m4c is not None:
            self.fill(d, 13, "bid", 50.0, 100, 50.0 - loss, None if m4c is None else 50.0 + m4c, t=f"{T}{n}")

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
    def test_the_series_the_file_and_the_stop_are_the_bots(self):
        import imm_sibling
        import incentive_mm as imm
        self.assertEqual(p.SERIES, imm.FAR_TRIAL_SERIES)
        self.assertEqual(p.OFF_FILE, imm.FAR_TRIAL_OFF_FILE)
        self.assertEqual(p.STOP_LOSS, imm.FAR_TRIAL_DAILY_LOSS)
        self.assertIn(p.OFF_FILE, imm_sibling.INPUT_FILES)
        self.assertIn(f"{imm.FAR_TRIAL_SIZE_MULT * 20:g} a side", p.LABEL)

    # ---- the score
    def test_every_hour_of_the_trials_series_counts_and_nothing_else(self):
        d = p.START
        self.hours(d, [(S, 0, 20, 1.5, 700.0), (S, 13, 20, 2.5, 700.0), ("KXDASH", 23, 0, 1.0, 700.0),
                       ("KXHIGHNY", 13, 20, 50.0, 9e5)])
        self.fill(d, 0, "bid", 40.0, 10, 45.0, 41.0, t=S + "-A-1")                       # +$0.50, +1c
        self.fill(d, 13, "ask", 40.0, 20, 45.0, 43.0, t="KXDASH-27MAYORDERS-1")          # -$1.00, -3c
        self.fill(d, 23, "ask", 90.0, 5, 95.0, 80.0, t="KXCITYCHAMPS-A-1", is_pad=True)  # -$0.25; no mark-out
        self.fill(d, 2, "bid", 50.0, 7, 0.0, 0.0, t="KXNFLSTADIUM-A-2", is_taker=True)   # -$3.50; the same
        self.fill(d - timedelta(days=1), 23, "bid", 50.0, 100, 0.0, 0.0, t=S + "-A-3")   # before the start
        self.fill(d, 2, "bid", 50.0, 100, 0.0, 0.0, t="KXHIGHNY-A-1")                    # not in the trial
        s = self.score(0)
        a = s["tot"]
        self.assertAlmostEqual(a["rew"], 5.0)
        self.assertAlmostEqual(a["pnl"], 0.5 - 1.0 - 0.25 - 3.5)
        self.assertEqual((a["cts"], a["rest"], a["m4_cts"]), (42, 2100.0, 30))
        self.assertAlmostEqual(p.cents(a), (10 * 1.0 - 20 * 3.0) / 30)
        self.assertAlmostEqual(p.net(a), 0.75)
        self.assertEqual((s["verdict"], s["n_days"], s["n_quoted"]), ("RUNNING", 1, 1))
        self.marks.pop(S + "-A-1")                               # nothing values it: said, not guessed
        s = self.score(0)
        self.assertEqual(s["tot"]["unvalued"], 10)
        self.assertIn("; 10 contracts without a mark", p.record_of(s))
        self.assertNotIn("no rewards file", p.record_of(s))
        self.assertIn("; 1 day(s) with no rewards file", p.record_of(self.score(1)))

    def test_a_settlement_beats_the_mark(self):
        self.day(0, loss=20.0)
        self.assertAlmostEqual(self.score(0)["tot"]["pnl"], -20.0)
        with open(os.path.join(self.status, "settlements_2027-01-10.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"ticker": T + "0", "result": "yes"}) + "\n")
        self.assertAlmostEqual(self.score(0)["tot"]["pnl"], 50.0)

    def test_paid_is_kalshis_liquidity_credits_for_the_days_scored(self):
        for n in range(3):
            self.day(n)
        self.assertEqual(self.score(2)["paid"], 0.0)             # no credits file yet
        self.credits(("2027-01-01", S + "-30", "64.00", "Liquidity"),        # 12/31's Reward Day
                     ("2027-01-02", S + "-30", "1.25", "Liquidity"),         # 1/01's
                     ("2027-01-03", "KXDASH-27MAYORDERS", "2.00", "Liquidity"),
                     ("2027-01-03", S + "-30", "32.00", "Volume"),
                     ("2027-01-03", "KXHIGHNY-27JAN02", "16.00", "Liquidity"),
                     ("2027-01-04", S + "-30", "0.50", "Liquidity"),         # 1/03's
                     ("2027-01-05", S + "-30", "8.00", "Liquidity"))         # 1/04's
        self.assertAlmostEqual(self.score(0)["paid"], 1.25)
        self.assertAlmostEqual(self.score(2)["paid"], 3.75)
        self.assertIn("rewards +$15.00 (modelled; Kalshi paid +$3.75)", p.record_of(self.score(2)))
        self.assertAlmostEqual(p.net(self.score(2)["tot"]), 15.0)            # the credits are beside the net, not in it

    def test_the_read_is_day_90(self):
        for n in range(p.DAYS):
            self.day(n, loss=4.0 if n % 2 else 0.0)              # $5 a day against $2
        self.assertEqual(self.score(p.DAYS - 2)["verdict"], "RUNNING")
        s = self.score(p.DAYS - 1)
        self.assertEqual((s["verdict"], s["n_days"], s["n_quoted"]), ("PAYS", 90, 90))
        self.assertEqual(p.START + timedelta(days=p.DAYS - 1), date(2027, 3, 31))
        self.assertEqual(self.score(p.DAYS + 9)["n_days"], 100)  # it runs on
        self.fills = []
        for n in range(p.DAYS):
            self.day(n, loss=5.5)
        self.assertAlmostEqual(p.net(self.score(p.DAYS - 1)["tot"]), -45.0)
        self.assertEqual(self.score(p.DAYS - 1)["verdict"], "LOSES")

    def test_too_few_days_quoted_is_no_read(self):
        for n in range(p.MIN_DAYS - 1):
            self.day(n)
        s = self.score(p.DAYS - 1)
        self.assertEqual((s["verdict"], s["n_quoted"]), ("NO READ", 29))
        self.day(p.MIN_DAYS - 1)
        self.assertEqual(self.score(p.DAYS - 1)["verdict"], "PAYS")
        self.assertIn("4 h mark-out no fills", p.record_of(self.score(p.DAYS - 1)))

    # ---- the end rule
    def test_100_down_with_the_rewards_counted_ends_it_once(self):
        self.day(0, rew=10.0, loss=60.0)
        self.day(1, rew=10.0, loss=59.0)                         # -$119 of trading, +$20: -$99
        rc, out = self.main("--enforce", *self.through(1))
        self.assertEqual(rc, 0)
        self.assertIn("RUNNING, nothing to do", out)
        self.assertFalse(os.path.exists(self.off))
        self.day(2, rew=10.0, loss=11.0)                         # -$100 exactly
        self.assertAlmostEqual(p.net(self.score(2)["tot"]), -100.0)
        rc, out = self.main("--enforce", "--dry", *self.through(2))
        self.assertEqual(rc, 0)
        self.assertIn("would end it", out)
        self.assertFalse(os.path.exists(self.off))
        rc, out = self.main("--enforce", *self.through(2))
        self.assertEqual(rc, 3)
        self.assertIn("ENDED: its series are blocked, their positions ride", out)
        self.assertIn("Net -$100.00 since 01/01, against -$100.", out)
        with open(self.off, encoding="utf-8") as fh:
            self.assertIn("stopped after 2027-01-03", fh.read())
        self.assertEqual(self.main("--enforce", *self.through(3))[0], 0)      # the next mornings: nothing more
        self.day(3, rew=500.0)                                   # and its score stands still
        s = self.score(3)
        self.assertEqual((s["verdict"], s["n_days"]), ("STOP", 3))
        self.assertIn("end rule fired 01/03", p.record_of(s))
        self.marks[T + "0"] = {"v": 90.0}                        # a mark that moved since: still ended
        self.assertEqual(self.score(3)["stop_day"], date(2027, 1, 3))

    def test_the_file_it_writes_blocks_the_bot(self):
        import incentive_mm as imm
        blocked = imm.IncentiveMarketMaker._blocked
        self.day(0, loss=120.0)
        with mock.patch.object(imm, "STATUS_DIR", self.status):
            imm._off_files.clear()
            self.addCleanup(imm._off_files.clear)
            self.assertFalse(blocked(S + "-30-T100"))
            self.assertEqual(self.main("--enforce", *self.through(0))[0], 3)
            imm._off_files.clear()
            for s in p.SERIES:
                self.assertTrue(blocked(s + "-30-T100"), s)

    def test_ended_by_hand_reads_off(self):
        self.day(0)
        self.day(1, loss=300.0)
        with open(self.off, "w", encoding="utf-8") as fh:
            fh.write("by hand")
        self.assertEqual(self.score(1)["verdict"], "OFF")
        self.assertEqual(self.main("--enforce", *self.through(1))[0], 0)

    def test_before_the_first_day_nothing_runs(self):
        rc, out = self.main("--enforce", "--day", "2026-12-31")
        self.assertEqual(rc, 0)
        self.assertIn("the first day scored is 2027-01-01; nothing to score through 2026-12-31", out)
        self.assertEqual(self.main(*self.through(0))[0], 0)      # an empty archive
        self.assertEqual(p.review_rows(self.status, p.START - timedelta(days=1)), [])

    # ---- its callers
    def test_the_row(self):
        for n in range(p.DAYS):
            self.day(n, rew=1234.0, loss=1200.0, m4c=-12.0)
        self.save()
        r, = p.review_rows(self.status, p.START)
        self.assertEqual((r["key"], r["kind"], r["status"], r["days_left"]), ("far-trial", "ab", "RUNNING", 89.0))
        self.assertAlmostEqual(r["day"]["net"], 34.0)
        self.assertEqual(r["until"], rv.et_bounds(date(2027, 4, 1))[0])
        self.assertIn("day 1, read on day 90; net +$34.00 = ", r["record"])
        r, = p.review_rows(self.status, p.START + timedelta(days=p.DAYS - 1))
        self.assertEqual((r["status"], r["days_left"]), ("PAYS", 0.0))
        self.assertLessEqual(len(r["record"]), 255, r["record"])              # the evidence cell holds 260
        with open(self.off, "w", encoding="utf-8") as fh:
            fh.write("x imm_far_trial_report.py --enforce: stopped after 2027-01-10. y")
        r, = p.review_rows(self.status, date(2027, 1, 23))
        self.assertEqual((r["status"], r["day"]["net"]), ("STOP", 0))
        self.assertLessEqual(len(r["record"]), 255, r["record"])
        self.assertEqual(p.review_rows(self.status, date(2027, 1, 24)), [])

    def test_the_review_shows_the_row_and_a_failure_is_a_line(self):
        self.day(0)
        self.save()
        te = rv.sec_tests(p.START, {"books": {"strategies": []}})
        self.assertIn("far-trial", [r["key"] for r in te["tests"]])
        L = []
        rv._ev_tests({"tests": te}, L.append)
        self.assertIn("| Far-dated trial, 100 a side | RUNNING |", "\n".join(L))
        with mock.patch.object(p, "review_rows", side_effect=ValueError("bad row")):
            te = rv.sec_tests(p.START, {"books": {"strategies": []}})
        self.assertEqual(te["far_error"], "ValueError: bad row")
        L = []
        rv._ev_tests({"tests": te}, L.append)
        self.assertIn("The far-dated trial's row FAILED: ValueError: bad row", "\n".join(L))

    def test_the_launcher_enforces_it_every_morning(self):
        with open(os.path.join(HERE, "run_imm_daily_review.ps1"), encoding="utf-8-sig") as fh:
            s = fh.read()
        self.assertEqual(len(re.findall(r'\$ftArgs = "imm_far_trial_report\.py --enforce --day \$Day"', s)), 1)
        self.assertIn('if ($NoEmail -or $SkipClaude -or $DayGiven -or ($CodeDir -ne $Repo)) { $ftArgs += " --dry" }', s)
        self.assertLess(s.index("collect --day $Day"), s.index("$ftArgs ="))
        self.assertLess(s.index("$snArgs ="), s.index("$ftArgs ="))
        self.assertLess(s.index("$ftArgs ="), s.index("# 2. the analysis"))


if __name__ == "__main__":
    unittest.main()
