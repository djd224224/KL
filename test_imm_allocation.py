"""Tests for imm_allocation.py (evidence section 14: where the next dollar of
size goes). A synthetic moat (family_daily.csv) and change registry
(changes.jsonl) in a temp dir; nothing reads or writes the live tree."""

import hashlib
import json
import os
import random
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_allocation as al
import imm_review as rv
import send_imm_review as sr

DAY = date(2026, 11, 25)


def et_noon(d):
    return datetime(d.year, d.month, d.day, 12, tzinfo=rv.ET).timestamp()


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        self.review = os.path.join(self.status, "daily_review")
        os.makedirs(os.path.join(self.review, "moat"))
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)
        # each readout's family from its series, by a fixed map (the dashboard's rules in production)
        fam = {**{f"KXADD{i}": "Waves" for i in range(4)}, "KXADD4": "Good", "KXADD5": "Good",
               **{f"KXCUT{i}": "Cutters" for i in range(5)}, "KXTINY": "Cutters"}
        p = mock.patch.object(rv, "family_of", side_effect=lambda s: (fam.get(s, s), fam.get(s, s)))
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        rv.configure()
        shutil.rmtree(self.root, ignore_errors=True)

    def family_daily(self, fams, days=30, seed=7, last=None):
        """fams: {name: (rew, pnl, rest, noise, n_days, share)} -> 30 ET days to DAY;
        last: {name: ($ resting, fills)} on the window's last al.LIVE_DAYS days (a live book that moved)."""
        rnd = random.Random(seed)
        rows = []
        for i in range(days):
            d = (DAY - timedelta(days=days - 1 - i)).isoformat()
            for f, (rew, pnl, rest, noise, n_days, share) in fams.items():
                if i < days - n_days:
                    continue
                rest_i, fills_i = (last[f] if last and f in last and i >= days - al.LIVE_DAYS else (rest, 10))
                rows.append({"day": d, "family": f, "rew": round(rew + rnd.uniform(-noise, noise), 4),
                             "pnl": round(pnl + rnd.uniform(-noise, noise), 4), "rest": rest_i, "cts": 100.0,
                             "fills": fills_i, "share": share if share is not None and i >= days - 8 else None})
        for r in rows:
            r["net"] = round(r["rew"] + r["pnl"], 4)
        rv._write_rows(os.path.join(rv.MOAT_DIR, "family_daily.csv"), rows, rv.FAMILY_DAILY_COLS)

    def readout(self, split, rest_b, rest_a, rew_b, rew_a, pnl_b, pnl_a, sup=1.0, key="k1", scope=None,
                complete=True, book=False):
        sk = scope or {"series": [f"KX{key.upper()}"]}
        b = {"rest": rest_b, "rew": rew_b, "pnl": pnl_b, "net": rew_b + pnl_b}
        a = {"rest": rest_a, "rew": rew_a, "pnl": pnl_a, "net": rew_a + pnl_a}
        return {"op": "readout", "day": DAY.isoformat(), "keys": [key], "horizon": 7,
                "result": {"split": split, "horizon": 7, "scope": key, "scope_key": sk, "book": book,
                           "complete": complete, "before": b, "after": a, "supply_ratio": sup,
                           "series_sample": sk.get("series", [])}}

    def changes(self, rows):
        with open(os.path.join(rv.REVIEW_DIR, "changes.jsonl"), "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    def history(self, extra=(), good_pays=True):
        """6 adds that doubled capital: 4 in "Waves" earned no more rewards, 2
        in "Good" earned in proportion (unless good_pays=False); 5 cuts
        ("Cutters") that behaved as the proportional model says; and the
        readouts that must not count: supply moved, a small move, book-wide,
        incomplete, a duplicate."""
        rows = []
        for i in range(6):
            k = f"add{i}"
            rows.append({"op": "register", "key": k, "subject": f"imm: {k} x2"})
            rows.append(self.readout(f"2026-11-0{i + 1}", 10000.0 * (i + 1), 20000.0 * (i + 1), 50.0,
                                     100.0 if i >= 4 and good_pays else 50.0, -10.0, -12.0, key=k))
        for i in range(5):
            k = f"cut{i}"
            rows.append({"op": "register", "key": k, "subject": f"imm: {k} halved"})
            rows.append(self.readout(f"2026-11-1{i}", 10000.0 * (i + 1), 5000.0 * (i + 1), 40.0, 20.0,
                                     -30.0, -15.0, key=k))
        rows += [self.readout("2026-11-12", 10000, 30000, 50, 500, 0, 0, sup=2.0, key="sup"),
                 self.readout("2026-11-12", 10000, 11000, 50, 55, 0, 0, key="small"),
                 self.readout("2026-11-12", 10000, 30000, 50, 50, 0, 0, key="book", book=True),
                 self.readout("2026-11-12", 10000, 30000, 50, 50, 0, 0, key="part", complete=False),
                 self.readout("2026-11-12", 10000, 900, 50, 4.5, 0, 0, key="tiny"),    # 0.09x: counts
                 self.readout("2026-11-01", 10050, 20100, 50, 50, -10, -12, key="dup")]  # = add0's money
        self.changes(rows + list(extra))


class TrackRecordTests(Base):
    def test_only_real_capital_moves_count_and_each_direction_is_calibrated(self):
        self.history()
        moves = al.capital_moves(DAY)
        keys = sorted(m["scope"] for m in moves)
        self.assertEqual(keys, sorted([f"add{i}" for i in range(6)] + [f"cut{i}" for i in range(5)] + ["tiny"]))
        adds_m = [m for m in moves if m["k"] > 1]
        cuts_m = [m for m in moves if m["k"] < 1]
        self.assertEqual({m["family"] for m in adds_m}, {"Waves", "Good"})
        add_cal = al.family_calibration(adds_m, ["Stars"])
        cut_cal = al.family_calibration(cuts_m, ["Stars"])
        adds, cuts = al.direction(adds_m, add_cal), al.direction(cuts_m, cut_cal)
        self.assertEqual((adds["n"], adds["calibrated"]), (6, True))
        # in dollars: 300 predicted, 100 measured; each readout one vote: 2 of 6 paid in full
        self.assertEqual((adds["pred_rew"], adds["meas_rew"], adds["pool_rew"], adds["pool_pnl"]),
                         (300.0, 100.0, 0.333, 0.2))
        self.assertEqual(adds["marginal_per_1k"], round(1000 * (100 - 12.0) / 210000.0, 2))
        by = {b["family"]: b for b in adds["by_family"]}
        self.assertEqual((by["Waves"]["own_rew"], by["Good"]["own_rew"]), (0.0, 1.0))
        # each family's own ratio, shrunk toward the OTHER families' by 5 readouts
        self.assertEqual(add_cal["Waves"], (round(5 / 9, 4), 0.2))
        self.assertEqual(add_cal["Good"], (round(2 / 7, 4), 0.2))
        self.assertEqual(add_cal["Stars"], (round(2 / 6, 4), 0.2))   # no readouts: the book's mean
        self.assertEqual((cuts["n"], cut_cal["Cutters"], cut_cal["Stars"]), (6, (1.0, 1.0), (1.0, 1.0)))
        self.assertEqual(al.direction([], {})["calibrated"], False)
        # a readout read again (extended) replaces the earlier one
        self.history([self.readout("2026-11-01", 10000.0, 20000.0, 50.0, 80.0, -10.0, -12.0, key="add0")])
        add0 = [m for m in al.capital_moves(DAY) if m["scope"] == "add0"]
        self.assertEqual([m["rew_a"] for m in add0], [80.0])

    def test_the_model_and_the_calibration_rules(self):
        self.assertAlmostEqual(al.gain(100, -40, 0.0, 1.5, 1.0, 1.0), 50 - 20)
        self.assertAlmostEqual(al.gain(90, 0, 0.5, 2.0, 1.0, 1.0), 90 * (2 / 1.5 - 1))   # a full share saturates
        self.assertAlmostEqual(al.gain(100, -40, None, 2 / 3, 1.0, 0.5), 100 * (2 / 3 - 1) + 0.5 * -40 * (2 / 3 - 1))
        self.assertEqual(al.gain(100, -40, 0.0, 1.5, 0.0, 0.0), 0.0)
        self.assertEqual((al._ratio(-5, 10), al._ratio(50, 10), al._ratio(1, 0)), (0.0, 2.0, None))
        # a readout that predicted under $1/day has no ratio of its own
        m = {"k": 2.0, "rew_b": 0.5, "rew_a": 9.0, "pnl_b": -10.0, "pnl_a": -15.0}
        self.assertEqual(al.readout_ratios(m), (None, 0.5))
        # fewer than CAL_MIN_N readouts: the proportional model for everyone
        few = [{"family": "A", "r_rew": 0.0, "r_pnl": 0.0}] * (al.CAL_MIN_N - 1)
        self.assertEqual(al.family_calibration(few, ["B"]), {"A": (1.0, 1.0), "B": (1.0, 1.0)})

    def test_one_big_wave_cannot_set_every_familys_calibration(self):
        # the 186f8da flaw: dollar-weighted, 8 election readouts with 50x the money
        # zeroed every family's adds. Each readout one vote, shrunk per family:
        wave = [{"family": "Elections", "r_rew": 0.0, "r_pnl": 0.5, "rew_b": 5000.0, "k": 2.0}] * 8
        rt = [{"family": "RT", "r_rew": 1.0, "r_pnl": 0.5, "rew_b": 100.0, "k": 2.0}] * 4
        cal = al.family_calibration(wave + rt, ["AI"])
        self.assertEqual(cal["Elections"][0], round((0 + 5 * 1.0) / 13, 4))   # its own 0, pulled up
        self.assertEqual(cal["RT"][0], round((4 + 5 * 0.0) / 9, 4))           # its own 1, pulled down
        self.assertEqual(cal["AI"][0], round(4 / 12, 4))                     # the book: 4 of 12 votes paid
        self.assertEqual({c[1] for c in cal.values()}, {0.5})


class SectionTests(Base):
    FAMS = {
        "Losers": (10.0, -40.0, 5000.0, 4.0, 30, 0.04),     # trading eats the rewards: a cut gains
        "Recent": (10.0, -40.0, 5000.0, 4.0, 30, 0.04),     # the same, but changed 2 days ago: waits
        "Stars": (100.0, 5.0, 4000.0, 6.0, 30, 0.05),       # the best-measured: the add experiment
        "Thin": (10.0, -60.0, 5000.0, 2.0, 5, None),        # 5 days: never proposed
        "Steady": (30.0, -5.0, 20000.0, 3.0, 30, None),     # a cut loses money: nothing to do
    }

    def setup_book(self, extra=(), last=None):
        self.family_daily(self.FAMS, last=last)
        self.history([{"op": "register", "key": "rec1", "subject": "imm: Recent family re-tuned",
                       "scope": {"basis": "family in the subject", "families": ["Recent"]},
                       "live_at": et_noon(DAY - timedelta(days=2))},
                      {"op": "register", "key": "old1", "subject": "imm: Losers tuned a month ago",
                       "scope": {"families": ["Losers"]}, "live_at": et_noon(DAY - timedelta(days=20))},
                      {"op": "register", "key": "book1", "subject": "imm: a book-wide change",
                       "scope": {"basis": "names no series, wave or family"},
                       "live_at": et_noon(DAY - timedelta(days=1))}] + list(extra))

    @staticmethod
    def star_change(expect=None):
        """A change to Stars (whose add clears the bar) live 2 days ago; `expect`
        its expected move in net $/day, on a scope row the review wrote."""
        rows = [{"op": "register", "key": "star1", "subject": "imm: Stars re-tuned",
                 "scope": {"families": ["Stars"]}, "live_at": et_noon(DAY - timedelta(days=2))}]
        if expect is not None:
            rows.append({"op": "scope", "key": "star1", "scope": {"families": ["Stars"]}, "metric": "net",
                         "expect": "Stars net moves a little", "expect_usd_day": expect, "by": "review",
                         "day": (DAY - timedelta(days=2)).isoformat()})
        return rows

    def test_an_add_on_a_changed_family_is_a_holdout_and_a_cut_there_still_waits(self):
        # R-261205-10: on 12/05 11 of 14 families (99.3% of resting) carried a change,
        # and every add that cleared the bar waited
        self.setup_book(self.star_change())
        sec = al.sec_allocation(DAY)
        self.assertEqual([(p["kind"], p["family"]) for p in sec["proposals"]], [("cut", "Losers")])
        self.assertEqual([(w["kind"], w["family"]) for w in sec["waits"]], [("cut", "Recent")])
        h, = sec["holdouts"]
        self.assertEqual((h["kind"], h["family"], h["k"], h["salt"], h["read_days"]),
                         ("holdout", "Stars", round(al.STEP_UP, 3), al.HOLDOUT_SALT, al.HOLDOUT_DAYS))
        self.assertGreater(h["p10"], 0)
        self.assertEqual((h["carries"], h["unknown"]), (["star1"], ["star1"]))
        self.assertEqual(h["arm_capital"], round(h["capital"] / 2, 0))
        self.assertTrue(sec["rules"]["holdout"])
        # the add experiment still comes from a family no change touched
        self.assertEqual(sec["experiment"]["family"], "Steady")
        rows = list(rv._iter_jsonl(os.path.join(rv.MOAT_DIR, al.ALLOC_LOG)))
        self.assertEqual([(r["kind"], r["family"]) for r in rows],
                         [("cut", "Losers"), ("holdout", "Stars"), ("experiment", "Steady")])
        self.assertEqual((rows[1]["carries"], rows[1]["salt"]), (["star1"], al.HOLDOUT_SALT))
        self.assertNotIn("recent", rows[1])

    def test_an_expected_move_under_the_adds_p10_makes_it_a_plain_proposal(self):
        self.setup_book(self.star_change(expect=-0.5))            # a size, either way
        sec = al.sec_allocation(DAY, log=False)
        props = {p["family"]: p for p in sec["proposals"]}
        self.assertEqual([p["family"] for p in sec["proposals"]], ["Stars", "Losers"])
        self.assertEqual((sec["holdouts"], sec["experiment"]), ([], None))
        self.assertEqual([(c["key"], c["expect_usd_day"]) for c in props["Stars"]["beside"]], [("star1", 0.5)])
        L = []
        rv.render_allocation(sec, L.append)
        self.assertIn("Beside the family's changes in the last 7 days, each expected to move it less than this "
                      "add's p10: star1 (2026-11-23, $0.50/day expected)", "\n".join(L))
        # a change expected to move the family by the add's p10 or more could be all of its gain
        p10 = props["Stars"]["p10"]
        self.setup_book(self.star_change(expect=p10))
        self.assertEqual([h["family"] for h in al.sec_allocation(DAY, log=False)["holdouts"]], ["Stars"])
        # a later scope row with no number keeps the one on file; a value that is not a number is not read
        self.setup_book(self.star_change(expect=0.5) + [{"op": "scope", "key": "star1", "metric": "rew"},
                                                         {"op": "scope", "key": "star1", "expect_usd_day": "lots"}])
        self.assertEqual(al.recent_changes(DAY)["Stars"][0]["expect_usd_day"], 0.5)
        # IMM_REVIEW_ALLOC_HOLDOUT=0: both off, the 7-day freeze as before
        with mock.patch.object(al, "HOLDOUT", False):
            sec = al.sec_allocation(DAY, log=False)
        self.assertEqual(sorted((w["kind"], w["family"]) for w in sec["waits"]), [("add", "Stars"), ("cut", "Recent")])
        self.assertEqual(([p["family"] for p in sec["proposals"]], sec["holdouts"]), (["Losers"], []))
        L = []
        rv.render_allocation(sec, L.append)
        self.assertNotIn("an expected move on file", "\n".join(L))
        self.assertNotIn("ADD HOLDOUTS", "\n".join(L))

    def test_a_holdout_splits_series_as_the_bots_size_test_does(self):
        arms = [al.holdout_arm("Stars", f"KXS{i}") for i in range(400)]
        self.assertEqual(arms, [al.holdout_arm("Stars", f"KXS{i}") for i in range(400)])     # fixed
        self.assertTrue(160 <= arms.count("step") <= 240, arms.count("step"))
        # incentive_mm.size_test_arm with IMM_SIZE_TEST_SALT="alloc-holdout:<family>": the hash's
        # first byte, odd = the test half
        for s in ("KXS0", "KXS1", "KXS2", "KXS3"):
            b = hashlib.sha256(f"alloc-holdout:Stars:{s}".encode()).digest()[0]
            self.assertEqual(al.holdout_arm("Stars", s), "step" if b % 2 else "hold")
        self.assertNotEqual(arms, [al.holdout_arm("Losers", f"KXS{i}") for i in range(400)])

    def test_render_and_chip_of_a_holdout(self):
        self.setup_book(self.star_change())
        sec = al.sec_allocation(DAY, log=False)
        L = []
        rv.render_allocation(sec, L.append)
        text = "\n".join(L)
        for s in ("or an add whose family's changes each have an expected move on file under its p10",
                  "ADD HOLDOUTS (R-261205-10", "- HOLDOUT Stars x1.50 on half its series for 7 days",
                  'sha256("alloc-holdout:Stars:<series>")', "the step half minus the hold half",
                  # R-261230-09: no bot in this tree, so the split is not checked and says so
                  "Which series would step was not checked: the bot's source could not be read.",
                  '$env:IMM_SIZE_TEST_FAMILY = "Stars"; $env:IMM_SIZE_TEST_SALT = "alloc-holdout:Stars"; '
                  '$env:IMM_SIZE_TEST_MULT = "1.5"; $env:IMM_SIZE_TEST_DAYS = "7"',
                  "Both halves carry 1 change(s) (star1); 1 with no expected move on file under the p10."):
            self.assertIn(s, text)
        self.assertNotIn("needs a family filter", text)       # the bot has had it since 12/26
        chips = dict(sr.health_checks({"allocation": sec}))
        mv = [c for c in chips if c.startswith("Allocation: 1 move, +$")]
        self.assertEqual(len(mv), 1)
        self.assertTrue(mv[0].endswith("/day modelled; 1 add holdout"), mv[0])
        self.assertEqual(chips[mv[0]], "green")
        only = [(c, k) for c, k in sr.health_checks({"allocation": dict(sec, proposals=[])})
                if c.startswith("Allocation")]
        self.assertEqual(len(only), 1)
        self.assertTrue(only[0][0].startswith("Allocation: no plain move; 1 add holdout (Stars first, the whole "
                                              "step +$"), only[0])
        self.assertTrue(only[0][0].endswith("/day modelled); Steady add experiment"), only[0])
        self.assertEqual(only[0][1], "gray")

    # R-261230-09: the card said "needs a family filter" for five runs after the bot had one

    def test_the_bots_own_split_names_who_steps(self):
        """The bot's real module in its own process: its knob is there to find, its
        arms are holdout_arm's, and what it leaves out has no arm."""
        fam = "Econ & rates"
        with mock.patch.object(rv, "LIVE_REPO", al.HERE):
            got = al.bot_arms(fam, ["KXCPI", "KXCPIYOY", "KXCPICORE", "KXRT"])
        self.assertNotIn("why", got)
        for s in ("KXCPI", "KXCPIYOY", "KXCPICORE"):
            self.assertEqual(got["arms"][s], {"step": "test", "hold": "control"}[al.holdout_arm(fam, s)], s)
        self.assertIsNone(got["arms"]["KXRT"])                # another family's, and sized by hand
        # a bot without the knob: named, never run
        with open(os.path.join(self.root, "incentive_mm.py"), "w") as fh:
            fh.write("SIZE_TEST_SALT = 1\n")
        with mock.patch.object(al.subprocess, "run") as run:
            self.assertTrue(al.bot_arms(fam, ["KXCPI"])["no_knob"])
        run.assert_not_called()

    def stars(self, arms):
        """The Stars holdout with the bot's split given: {series: (arm, $ resting)}."""
        self.setup_book(self.star_change())
        self.live_archive({s: r for s, (_a, r) in arms.items()})
        base = rv.family_of
        with mock.patch.object(rv, "family_of", side_effect=lambda s: ("Stars", s) if s in arms else base(s)), \
                mock.patch.object(al, "bot_arms", side_effect=lambda f, ss: {"arms": {s: arms[s][0] for s in ss}}):
            sec = al.sec_allocation(DAY, log=False)
        L = []
        rv.render_allocation(sec, L.append)
        return sec, "\n".join(L)

    def test_a_holdout_whose_family_the_bot_leaves_out_waits(self):
        sec, text = self.stars({"KXSA": (None, 3000.0), "KXSB": ("control", 1000.0)})
        self.assertEqual(sec["holdouts"], [])
        w = sec["waits"][0]
        self.assertEqual((w["family"], w["check"]["verdict"], w["check"]["step"], w["check"]["out"]),
                         ("Stars", "empty", [0, 0], [1, 3000.0]))
        self.assertIn("- WAITS: the add holdout on Stars would clear the bar (+$", text)
        self.assertIn("0 of its 2 series resting ($0/day) would step, 1 ($1,000) hold and 1 ($3,000) are out of the "
                      "test, sized by hand or excluded", text)
        self.assertNotIn("- HOLDOUT Stars", text)

    def test_a_holdout_says_whether_its_reading_could_tell(self):
        arms = {"KXSA": ("test", 1000.0), "KXSB": ("control", 2000.0), "KXSC": (None, 1000.0)}
        sec, text = self.stars(arms)
        h, = sec["holdouts"]
        ck, sd = h["check"], {r["family"]: r for r in sec["families"]}["Stars"]["sd"]
        # a quarter of the resting steps and three quarters are in the test at all
        self.assertAlmostEqual(ck["gain"], h["p50"] / 4, delta=0.01)
        self.assertAlmostEqual(ck["sd"], sd * 0.75 ** 0.5, delta=0.01)
        self.assertAlmostEqual(ck["t"] / (h["p50"] / 4 / (sd * 0.75 ** 0.5) * 7 ** 0.5), 1.0, delta=0.01)
        self.assertEqual(ck["verdict"], "runs")
        self.assertIn("The bot's own split of the 3 series resting now: 1 step ($1,000/day: KXSA), 1 hold ($2,000), "
                      "1 out of the test, sized by hand or excluded ($1,000).", text)
        self.assertNotIn("TOO NOISY", text)
        # the same step on a family that moves far more from one day to the next
        ck = al.holdout_check({"family": "Stars", "p50": 24.0, "read_days": 7}, 233.0, {})
        self.assertEqual((ck["verdict"], ck["t"], ck["gain"], ck["days_t2"]), ("blind", 0.14, 12.0, 1509))
        noisy = dict(sec, proposals=[], experiment=None,
                     holdouts=[{"family": "Weather", "k": 1.5, "p50": 24.0, "p10": 5.0, "p90": 40.0, "read_days": 7,
                                "salt": al.HOLDOUT_SALT, "check": ck}])
        L = []
        rv.render_allocation(noisy, L.append)
        self.assertIn("Expected t after 7 days: about 0.14, before the baseline's own noise (the test's scorer calls "
                      "KEEP at 1); a t of 2 takes about 1,509 days. TOO NOISY TO READ: do not file it as a card.", "\n".join(L))
        chip, = [c for c, _k in sr.health_checks({"allocation": noisy}) if c.startswith("Allocation")]
        self.assertIn("1 add holdout, too noisy to read (Weather first", chip)

    def test_moves_use_each_familys_calibration_and_a_changed_family_waits(self):
        self.setup_book()
        sec = al.sec_allocation(DAY)
        self.assertEqual(sec["window"]["days"], 30)
        props = {p["kind"]: p for p in sec["proposals"]}
        self.assertEqual({(k, p["family"]) for k, p in props.items()}, {("cut", "Losers"), ("add", "Stars")})
        cut, add = props["cut"], props["add"]
        self.assertGreater(cut["p10"], 0)
        self.assertAlmostEqual(cut["p50"], 10.0, delta=1.5)    # cut 1/3: +13.3 trading, -3.3 rewards
        # Stars has no readouts of its own: the book's 1-in-3 for rewards, 0.2 for trading
        self.assertEqual(add["cal"], {"rew": round(2 / 6, 4), "pnl": 0.2})
        self.assertGreater(add["p10"], 0)
        self.assertAlmostEqual(add["p50"], 100 * (1.5 / 1.025 - 1) / 3 + 0.2 * 5 * 0.5, delta=2.0)
        self.assertEqual([p["family"] for p in sec["proposals"]], ["Stars", "Losers"])   # by p50
        self.assertEqual([(w["kind"], w["family"]) for w in sec["waits"]], [("cut", "Recent")])
        self.assertEqual(sec["waits"][0]["recent"][0]["key"], "rec1")
        self.assertIsNone(sec["experiment"])                       # an add cleared the bar itself
        fam = {r["family"]: r for r in sec["families"]}
        self.assertEqual(fam["Stars"]["cal"]["add"], (round(2 / 6, 4), 0.2))
        self.assertEqual(fam["Thin"]["days"], 5)
        self.assertLess(fam["Steady"]["cut"]["p50"], 0)
        self.assertEqual(fam["Losers"]["recent"], [])             # its change was 20 days ago
        self.assertAlmostEqual(fam["Losers"]["share"], 0.04)
        # the same day gives the same intervals
        self.assertEqual(al.sec_allocation(DAY, log=False)["proposals"], sec["proposals"])
        # logged once a day, with the book's calibration beside each move's own
        rows = list(rv._iter_jsonl(os.path.join(rv.MOAT_DIR, al.ALLOC_LOG)))
        self.assertEqual([(r["kind"], r["family"]) for r in rows], [("add", "Stars"), ("cut", "Losers")])
        self.assertEqual((rows[0]["book_cal"]["adds"]["pool_rew"], rows[0]["cal"]["rew"]), (0.333, round(2 / 6, 4)))
        self.assertEqual(al.sec_allocation(DAY)["logged"], 0)

    def test_when_adds_have_paid_nothing_the_best_family_is_an_add_experiment(self):
        self.family_daily(self.FAMS)
        self.history(good_pays=False)
        sec = al.sec_allocation(DAY, log=False)
        self.assertTrue(all(p["kind"] == "cut" for p in sec["proposals"]))   # no add clears the bar
        ex = sec["experiment"]
        self.assertEqual((ex["family"], ex["k"], ex["cal"]), ("Stars", al.EXP_STEP, {"rew": 0.0, "pnl": 0.2}))
        self.assertGreater(ex["proportional"], ex["calibrated"])
        self.assertAlmostEqual(ex["calibrated"], 0.2 * 5 * 0.25, places=1)

    def test_a_day_with_nothing_to_do_logs_a_none_row(self):
        # a noisy near-zero family: no cut or add gains, and t is far under 2
        self.family_daily({"Noisy": (30.0, -28.0, 20000.0, 40.0, 30, None)})
        self.history()
        sec = al.sec_allocation(DAY)
        self.assertEqual((sec["proposals"], sec["experiment"]), ([], None))
        rows = list(rv._iter_jsonl(os.path.join(rv.MOAT_DIR, al.ALLOC_LOG)))
        self.assertEqual([r["kind"] for r in rows], ["none"])

    def test_without_a_track_record_the_proportional_model_stands_in(self):
        self.family_daily({"Stars": self.FAMS["Stars"]})
        self.changes([])
        sec = al.sec_allocation(DAY, log=False)
        self.assertEqual((sec["track"]["adds"]["n"], sec["track"]["adds"]["calibrated"]), (0, False))
        # uncalibrated, a profitable family's add clears the bar on the proportional model
        self.assertEqual([(p["kind"], p["family"]) for p in sec["proposals"]], [("add", "Stars")])
        self.assertIsNone(sec["experiment"])

    def live_archive(self, resting):
        """The day archive on the window's last al.LIVE_DAYS days: {series: $ resting} each day."""
        ix = list(rv.DAY_FIELDS).index("rest")
        os.makedirs(rv.ARCHIVE_DIR, exist_ok=True)
        for k in range(al.LIVE_DAYS):
            d = DAY - timedelta(days=k)
            s, e = rv.et_bounds(d)
            m = {}
            for ser, rest in resting.items():
                row = [0] * len(rv.DAY_FIELDS)
                row[ix] = rest
                m[f"{ser}-26DEC31"] = row
            with open(os.path.join(rv.ARCHIVE_DIR, d.isoformat() + ".json"), "w") as fh:
                json.dump({"v": 1, "s": s, "e": e, "ok": True, "f": list(rv.DAY_FIELDS), "fx": list(rv.FX_KEYS),
                           "m": m}, fh)

    def groups(self):
        """Losers in two of the dashboard's groups (Base maps every other series)."""
        base = rv.family_of
        grp = {"KXLOSA": ("Losers", "Losers A"), "KXLOSB": ("Losers", "Losers B"), "KXSTAR": ("Stars", "Stars")}
        return mock.patch.object(rv, "family_of", side_effect=lambda s: grp.get(s) or base(s))

    def test_a_move_on_a_family_whose_live_book_is_gone_waits_naming_what_still_rests(self):
        # R-261203-07: on 12/03 and 12/04 the only proposal was a cut to a family whose
        # losing books had rested nothing for six days
        self.setup_book(last={"Losers": (500.0, 0)})          # 10% of its resting, no fill
        self.live_archive({"KXLOSA": 500.0, "KXLOSB": 0.0, "KXSTAR": 4000.0})
        with self.groups():
            sec = al.sec_allocation(DAY, log=False)
        self.assertEqual([(p["kind"], p["family"]) for p in sec["proposals"]], [("add", "Stars")])   # steady: kept
        self.assertEqual([(w["kind"], w["family"]) for w in sec["waits"]], [("cut", "Losers"), ("cut", "Recent")])
        self.assertEqual(sec["waits"][0]["live"],
                         {"rest3": 500.0, "rest30": 4550.0, "fills3": 0, "low": True, "no_fills": True, "days": 3,
                          "groups": [("Losers A", 500.0)], "groups_n": 1})
        self.assertEqual(sec["window"]["live_days"], [(DAY - timedelta(days=k)).isoformat() for k in (2, 1, 0)])
        fam = {r["family"]: r for r in sec["families"]}
        self.assertEqual((fam["Losers"]["rest3"], fam["Losers"]["fills3"]), (500.0, 0.0))
        self.assertEqual((fam["Stars"]["rest3"], fam["Stars"]["fills3"]), (4000.0, 30.0))
        L = []
        rv.render_allocation(sec, L.append)
        text = "\n".join(L)
        self.assertIn("but its live book is $500/day over the last 3 days against a $4,550/day 30-day average and "
                      "0 fills: nothing to resize. Its groups resting in those days ($/day): Losers A $500.", text)
        self.assertIn("- WAITS: cut Losers would clear the bar (+$", text)
        self.assertIn("; and a live book: the window's last 3 days rest at least 25% of its average and took a fill",
                      text)
        self.assertIn("| Resting $/day, last 3 days | Fills, last 3 days |", text)
        self.assertIn("| $500 | 0 |", [l for l in L if l.startswith("| Losers |")][0])
        self.assertIn("| $4,000 | 30 |", [l for l in L if l.startswith("| Stars |")][0])
        self.assertNotIn("- CUT Losers", text)
        # still resting but no fill: it waits too, worded for that, naming each group that rests
        self.setup_book(last={"Losers": (5000.0, 0)})
        self.live_archive({"KXLOSA": 3000.0, "KXLOSB": 2000.0})
        with self.groups():
            sec = al.sec_allocation(DAY, log=False)
        w = sec["waits"][0]
        self.assertEqual((w["family"], w["live"]["low"], w["live"]["no_fills"]), ("Losers", False, True))
        L = []
        rv.render_allocation(sec, L.append)
        self.assertIn("but its live book is $5,000/day over the last 3 days against a $5,000/day 30-day average and "
                      "0 fills: the window it was priced on traded and these days did not; read why before "
                      "resizing. Its groups resting in those days ($/day): Losers A $3,000, Losers B $2,000.",
                      "\n".join(L))
        # a family that rested nothing at all: no group to name
        self.setup_book(last={"Losers": (0.0, 0)})
        self.live_archive({})
        with self.groups():
            sec = al.sec_allocation(DAY, log=False)
        L = []
        rv.render_allocation(sec, L.append)
        self.assertIn("and 0 fills: nothing to resize. None of its groups rested anything in those days.", "\n".join(L))
        # a quarter or more of its resting with a fill: the proposal stands
        self.setup_book(last={"Losers": (1200.0, 1)})        # 1,200 >= 0.25 x 4,620
        with self.groups():
            sec = al.sec_allocation(DAY, log=False)
        self.assertEqual([p["family"] for p in sec["proposals"]], ["Stars", "Losers"])
        # IMM_REVIEW_ALLOC_LIVE_GUARD=0: as before
        self.setup_book(last={"Losers": (500.0, 0)})
        with mock.patch.object(al, "LIVE_GUARD", False), self.groups():
            sec = al.sec_allocation(DAY, log=False)
        self.assertEqual([p["family"] for p in sec["proposals"]], ["Stars", "Losers"])
        L = []
        rv.render_allocation(sec, L.append)
        self.assertNotIn("and a live book", "\n".join(L))

    def test_the_live_guard_holds_a_holdout_and_the_experiment_too(self):
        # an add holdout on a family whose live book is gone: it waits, like a plain move
        self.setup_book(self.star_change(), last={"Stars": (400.0, 0)})
        sec = al.sec_allocation(DAY, log=False)
        self.assertEqual(sec["holdouts"], [])
        self.assertIn(("add", "Stars"), [(w["kind"], w["family"]) for w in sec["waits"]])
        # the add experiment skips it for the next best-measured family
        self.family_daily(self.FAMS, last={"Stars": (400.0, 0)})
        self.history(good_pays=False)
        self.assertEqual(al.sec_allocation(DAY, log=False)["experiment"]["family"], "Steady")
        with mock.patch.object(al, "LIVE_GUARD", False):
            self.assertEqual(al.sec_allocation(DAY, log=False)["experiment"]["family"], "Stars")

    def test_render_chip_and_the_switch(self):
        self.setup_book()
        sec = al.sec_allocation(DAY, log=False)
        L = []
        rv.render_allocation(sec, L.append)
        text = "\n".join(L)
        for s in ("## 14. Capital allocation", "Adds: 6 readouts",
                  "Each readout one vote, the book's ratio: rewards x0.33, trading x0.20",
                  "  - Good: 2 readouts", "used x0.29 / x0.20", "  - Waves: 4 readouts", "used x0.56 / x0.20",
                  "- CUT Losers x0.67", "- ADD Stars x1.50", "WAITS: cut Recent", "rec1", "| Losers |"):
            self.assertIn(s, text)
        self.assertIn("x0.33 / x0.20 |", [l for l in L if l.startswith("| Stars |")][0])
        self.assertNotIn("ADD EXPERIMENT", text)
        chips = dict(sr.health_checks({"allocation": sec}))
        self.assertIn("Allocation: 2 moves, +$", " ".join(chips))
        none = dict(sr.health_checks({"allocation": dict(sec, proposals=[])}))
        self.assertEqual(none.get("Allocation: no move clears the bar"), "gray")
        ex = dict(sr.health_checks({"allocation": dict(sec, proposals=[], experiment={"family": "Stars"})}))
        self.assertEqual(ex.get("Allocation: no move clears the bar; Stars add experiment"), "gray")
        self.assertFalse([c for c, _ in sr.health_checks({"allocation": {"error": "x"}}) if c.startswith("Allocation")])
        L = []
        rv.render_allocation({}, L.append)
        self.assertIn("IMM_REVIEW_ALLOCATION=0", "\n".join(L))
        with mock.patch.dict(os.environ, {"IMM_REVIEW_ALLOCATION": "0"}):
            ev = rv.collect(DAY, only=["allocation"])
        self.assertNotIn("allocation", ev)
        ev = rv.collect(DAY, only=["allocation"])
        self.assertEqual([p["family"] for p in ev["allocation"]["proposals"]], ["Stars", "Losers"])


if __name__ == "__main__":
    unittest.main()
