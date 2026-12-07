"""Tests for imm_ideas.py -- the floor screen, the tape's block scores, the bar,
BH, and a run on a synthetic STATUS_DIR (dashboard caches, kept tapes) with
the tape reads faked. No network, no incentive_mm."""
import json
import os
import pickle
import random
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_ideas as ii

UTC = timezone.utc


def ts(*a):
    return datetime(*a, tzinfo=UTC).timestamp()


NOW = ts(2026, 11, 27, 19, 49)            # Fri 14:49 ET
SUN = ts(2026, 11, 29, 5)                 # Sun 00:00 ET


def tape_rows(series, events, night_mark, day_mark, ct=200.0):
    """Synthetic tape: per event, one row per ET hour 0-23 of mid-price trades;
    the maker's +24h and end marks are night_mark c/ct in 00-06 ET and
    day_mark otherwise."""
    rows = []
    for ev in events:
        for h in range(24):
            m = night_mark if h < 7 else day_mark
            vals = [ct, 10, ct, 0.0, ct, 0.0, ct, 0.0, ct, m * ct, 0.0, 0.0, ct, m * ct]
            rows.append([series, ev, h, "wd", "24+", "m", "o"] + vals)
    return rows


def jump_rows(series, night_jumps, day_jumps, pairs=1000.0):
    return [[series, "EV", h, pairs, night_jumps if h < 7 else day_jumps, 0.0, 0.0] for h in range(24)]


class TestFloorScreen(unittest.TestCase):
    def test_windows_left_counts_only_the_hours_before_the_period_ends(self):
        n, hours, first = ii.windows_left(ii.BLOCKS[0], NOW, SUN)
        self.assertEqual((n, hours), (1, 7.0))                    # Sat 00-07 ET only
        self.assertEqual(first, ts(2026, 11, 28, 5))
        n, hours, _ = ii.windows_left(ii.BLOCKS[3], NOW, SUN)       # 17-24: Fri 12:00-19:00Z... from now
        self.assertEqual(n, 2)                                      # Fri and Sat evenings
        self.assertAlmostEqual(hours, 7.0 + 7.0, places=6)
        # inside a window: only what is left of it
        n, hours, _ = ii.windows_left(ii.BLOCKS[0], ts(2026, 11, 28, 9), SUN)
        self.assertEqual((n, hours), (1, 3.0))
        # an unknown end looks a week ahead
        self.assertEqual(ii.windows_left(ii.BLOCKS[0], NOW, None)[0], 7)

    def test_the_11_27_night_series(self):
        # the average bar market must reach $1.10 in the windows left:
        # USACOMPANYSTAKE ($39.7/day over 19 bar markets, one night) cannot,
        # AIMILLENNIUM ($32.1 over 4) can -- the bot's own picks that night
        usa = ii.window_prize({"x3": 39.7, "x3_bar": 19, "n": 23, "end": SUN}, ii.BLOCKS[0], NOW)
        self.assertFalse(usa["clears"])
        self.assertEqual(usa["prize"], 0.0)
        ai = ii.window_prize({"x3": 32.1, "x3_bar": 4, "n": 5, "end": SUN}, ii.BLOCKS[0], NOW)
        self.assertTrue(ai["clears"])
        self.assertAlmostEqual(ai["prize"], 32.1 * 7 / 24, places=2)
        self.assertEqual(ai["total"], ai["prize"])                  # one window left
        # no market clears even all day: nothing, whatever the average says
        self.assertFalse(ii.window_prize({"x3": 99.0, "x3_bar": 0, "n": 5, "end": SUN}, ii.BLOCKS[0], NOW)["clears"])
        # a gap row (no bar count) averages over every market
        g = ii.window_prize({"x3": 20.0, "x3_bar": None, "n": 2, "end": SUN}, ii.BLOCKS[0], NOW)
        self.assertAlmostEqual(g["window_accrual"], 10.0 * 7 / 24, places=3)


class TestBlockScore(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(7)
        self.row = {"x3": 48.0, "x3_bar": 4, "n": 4, "end": ts(2026, 12, 3, 5), "pool": 480.0}

    def test_a_quiet_paying_night_passes(self):
        tape = {"days": 45, "rows": tape_rows("KXA", ["E1", "E2", "E3", "E4"], night_mark=-1.0, day_mark=-12.0),
                "jrows": jump_rows("KXA", night_jumps=0.0, day_jumps=6.0)}
        sc = ii.score_block(self.row, tape, ii.BLOCKS[0], NOW, self.rng)
        self.assertTrue(sc["zero_code"])
        self.assertAlmostEqual(sc["prize"], 48.0 * 7 / 24, places=2)
        # trading: 0.3 x (48/480) x (4 events x 7 h x 200 ct / 45 d) x (-1 - 2)c
        ct_day = 4 * 7 * 200.0 / 45
        self.assertAlmostEqual(sc["trading"], 0.3 * 0.1 * ct_day * (-3.0) / 100.0, places=2)
        self.assertEqual(sc["markout"]["worst"], -1.0)
        self.assertEqual(sc["jumps"]["in"], 0.0)
        self.assertTrue(sc["bar"]["quiet"] and sc["bar"]["live"] and sc["bar"]["data"] and sc["bar"]["rewards"])
        self.assertTrue(sc["passes"])
        self.assertIsNotNone(sc["p"])
        self.assertEqual(sc["windows_left"], 5)
        # the day blocks lose more than they earn and are not quiet
        day = ii.score_block(self.row, tape, ii.BLOCKS[1], NOW, self.rng)
        self.assertFalse(day["bar"]["quiet"])

    def test_noisy_or_thin_or_unfloored_nights_fail(self):
        noisy = {"days": 45, "rows": tape_rows("KXA", ["E1", "E2", "E3"], -1.0, -1.0),
                 "jrows": jump_rows("KXA", night_jumps=5.0, day_jumps=5.0)}
        self.assertFalse(ii.score_block(self.row, noisy, ii.BLOCKS[0], NOW, self.rng)["bar"]["quiet"])
        thin = {"days": 45, "rows": tape_rows("KXA", ["E1", "E2"], -1.0, -12.0),
                "jrows": jump_rows("KXA", 0.0, 6.0)}
        sc = ii.score_block(self.row, thin, ii.BLOCKS[0], NOW, self.rng)
        self.assertTrue(sc["thin"])
        self.assertIsNone(sc["p"])                                  # under 3 events: no test
        weak = dict(self.row, x3_bar=40)                            # the average market cannot reach $1.10
        self.assertFalse(ii.score_block(weak, noisy, ii.BLOCKS[0], ts(2026, 12, 2, 20), self.rng)["bar"]["rewards"])

    def test_the_settled_mark_counts_in_the_worst(self):
        # open markets marked to their last mid look fine; the settled ones lost
        rows = tape_rows("KXA", ["E1", "E2", "E3"], night_mark=-1.0, day_mark=-1.0)
        for ev in ("S1", "S2", "S3"):
            for h in range(7):
                vals = [100.0, 5, 100.0, 0.0, 100.0, 0.0, 100.0, 0.0, 100.0, 0.0, 0.0, 0.0, 100.0, -1500.0]
                rows.append(["KXA", ev, h, "wd", "24+", "m", "s"] + vals)
        st = ii.block_stats(rows, set(range(7)))
        self.assertAlmostEqual(st["mk"]["settled"], -15.0, places=6)
        self.assertEqual(st["settled_events"], 3)
        tape = {"days": 45, "rows": rows, "jrows": jump_rows("KXA", 0.0, 6.0)}
        sc = ii.score_block(self.row, tape, ii.BLOCKS[0], NOW, self.rng)
        self.assertEqual(sc["markout"]["worst"], -15.0)
        self.assertEqual(sc["markout"]["settled"], -15.0)

    def test_bh(self):
        q = ii.bh([0.01, None, 0.04, 0.03, 0.5])
        self.assertIsNone(q[1])
        self.assertAlmostEqual(q[0], 0.04, places=6)                # 0.01 x 4 / 1
        self.assertAlmostEqual(q[3], 0.0533, places=4)              # min(0.03 x 4/2, 0.04 x 4/3)
        self.assertAlmostEqual(q[2], 0.0533, places=4)
        self.assertAlmostEqual(q[4], 0.5, places=6)


class TestRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ideas_")
        cache = os.path.join(self.tmp, "dashboard", "cache")
        os.makedirs(cache)
        for p in (mock.patch.object(ii, "STATUS_DIR", self.tmp),
                  mock.patch.object(ii, "CACHE_DIR", cache),
                  mock.patch.object(ii, "REVIEW_DIR", os.path.join(self.tmp, "daily_review")),
                  mock.patch.object(ii, "TAPE_DIR", os.path.join(self.tmp, "daily_review", "moat", "ideas", "tape")),
                  # the stop labels read git and the bot's source: never the real ones from a test
                  mock.patch.object(ii, "git_subjects", return_value=([], None)),
                  mock.patch.object(ii, "BOT_SRC", os.path.join(self.tmp, "no_bot_here.py"))):
            p.start()
            self.addCleanup(p.stop)
        end = ts(2026, 12, 3, 5)
        rows = [{"series": "KXGOOD", "pool": 480.0, "x1": 16.0, "x3": 48.0, "x3_bar": 4, "n": 4, "end": end,
                 "reason": "not in allowlist", "call": "WATCH", "why": "news by day", "title": "Good",
                 "fam": "Other"},
                {"series": "KXNOISY", "pool": 400.0, "x1": 14.0, "x3": 40.0, "x3_bar": 4, "n": 4, "end": end,
                 "reason": "not in allowlist", "call": "PASS", "why": "", "title": "Noisy", "fam": "Other"},
                {"series": "KXTINY", "pool": 10.0, "x1": 0.1, "x3": 0.3, "x3_bar": 1, "n": 1, "end": end,
                 "reason": "not in allowlist", "call": "", "why": "", "title": "Tiny", "fam": "Other"},
                {"series": "KXMEMBER", "pool": 900.0, "x1": 30.0, "x3": 90.0, "x3_bar": 9, "n": 9, "end": end,
                 "reason": "not in allowlist", "call": "", "why": "", "title": "Member", "fam": "Other"}]
        with open(os.path.join(cache, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": NOW - 1800, "val": {"rows": rows}}, fh)
        gaps = [{"series": "KXBLOCKED", "reason": "blocklisted (ENDORSE)", "pool": 300.0, "est": 8.0, "n": 3,
                 "end": end}]
        with open(os.path.join(cache, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": NOW - 900, "val": {"rows": gaps}}, fh)
        self.tapes = {
            "KXGOOD": {"series": "KXGOOD", "at": NOW, "days": 45, "meta": {"markets": 4},
                       "rows": tape_rows("KXGOOD", ["E1", "E2", "E3", "E4"], -1.0, -12.0),
                       "jrows": jump_rows("KXGOOD", 0.0, 6.0)},
            "KXNOISY": {"series": "KXNOISY", "at": NOW, "days": 45, "meta": {"markets": 4},
                        "rows": tape_rows("KXNOISY", ["E1", "E2", "E3"], -1.0, -1.0),
                        "jrows": jump_rows("KXNOISY", 5.0, 5.0)},
            "KXBLOCKED": {"series": "KXBLOCKED", "at": NOW, "days": 45, "meta": {"markets": 3},
                          "rows": tape_rows("KXBLOCKED", ["E1", "E2", "E3"], 0.0, 0.0),
                          "jrows": jump_rows("KXBLOCKED", 0.0, 0.0)}}
        self.calls = []

    def fake_fetch(self, series, now_ts):
        self.calls.append(series)
        return dict(self.tapes[series], at=now_ts), 100

    def test_a_run_finds_the_quiet_night_and_writes_the_file(self):
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"})
        # the member is quoted already; the tiny pool never earns $2 a window
        self.assertNotIn("KXMEMBER", self.calls)
        self.assertNotIn("KXTINY", self.calls)
        self.assertEqual(sorted(self.calls), ["KXBLOCKED", "KXGOOD", "KXNOISY"])
        self.assertEqual(res["reads"]["used"], 300)
        names = [(sc["series"], sc["block"]) for sc in res["ideas"]]
        self.assertIn(("KXGOOD", "00-07"), names)
        self.assertNotIn(("KXNOISY", "00-07"), names)               # its nights jump like its days
        good = next(sc for sc in res["ideas"] if sc["series"] == "KXGOOD" and sc["block"] == "00-07")
        self.assertTrue(good["zero_code"])
        self.assertEqual(good["why_not_quoted"], "not in allowlist")
        self.assertIsNotNone(good["q"])
        blocked = [sc for sc in res["ideas"] if sc["series"] == "KXBLOCKED"]
        self.assertTrue(all(sc["source"] == "gap scan, blocklisted" for sc in blocked))
        self.assertTrue(all(sc["why_not_quoted"] == "blocklisted (ENDORSE)" for sc in blocked))
        p = os.path.join(ii.REVIEW_DIR, "2026-11-27", "ideas.json")
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["blocks_tested"], res["blocks_tested"])
        self.assertTrue(any("PASS KXGOOD 00-07" in ln for ln in ii.summary_lines(res)))
        # the tapes are kept: the next run reads none
        self.calls.clear()
        again = ii.run(date(2026, 11, 28), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"})
        self.assertEqual(self.calls, [])
        self.assertEqual(again["series_scored"], 3)

    def test_every_night_block_is_kept_for_the_nights_email(self):
        # Jack 2026-11-30: the nights email shows every series considered and not added; the
        # ideas / near lists keep only their top, so the whole 00-07 table is written too
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"})
        rows = res["night_blocks"]
        self.assertEqual(sorted(r["series"] for r in rows), ["KXBLOCKED", "KXGOOD", "KXNOISY"])
        self.assertEqual((rows[0]["series"], rows[0]["passes"], rows[0]["offered"]), ("KXGOOD", True, True))
        noisy = next(r for r in rows if r["series"] == "KXNOISY")
        self.assertEqual((noisy["passes"], noisy["bar"]["quiet"], noisy["offered"]), (False, False, False))
        for r in rows:
            self.assertEqual(set(r), set(ii.NIGHT_ROW_KEYS) | {"offered"})
        self.assertEqual(res["night_pool"]["pool_series"], 4)         # the member is left out
        self.assertEqual(res["night_pool"]["tested"], 3)
        self.assertEqual(res["night_pool"]["untested"], [])
        with open(os.path.join(ii.REVIEW_DIR, "2026-11-27", "ideas.json"), encoding="utf-8") as fh:
            self.assertEqual(len(json.load(fh)["night_blocks"]), 3)

    def test_every_pass_is_an_idea_with_no_cap(self):
        # Jack 2026-11-30: "yes the review email should allow unlimited ideas" -- the scan kept its
        # top 10, and on 11/28 its list was cut at exactly 10
        end = ts(2026, 12, 3, 5)
        names = [f"KXQUIET{i:02d}" for i in range(12)]
        rows = [{"series": s, "pool": 480.0, "x1": 16.0, "x3": 48.0, "x3_bar": 4, "n": 4, "end": end,
                 "reason": "not in allowlist", "call": "WATCH", "why": "news by day", "title": s, "fam": "Other"}
                for s in names]
        with open(os.path.join(ii.CACHE_DIR, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": NOW - 1800, "val": {"rows": rows}}, fh)
        with open(os.path.join(ii.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": NOW - 900, "val": {"rows": []}}, fh)
        for s in names:
            self.tapes[s] = {"series": s, "at": NOW, "days": 45, "meta": {"markets": 4},
                             "rows": tape_rows(s, ["E1", "E2", "E3", "E4"], -1.0, -12.0),
                             "jrows": jump_rows(s, 0.0, 6.0)}
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), budget=10000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"})
        self.assertEqual(sorted(self.calls), names)
        self.assertEqual(sorted(sc["series"] for sc in res["ideas"] if sc["block"] == "00-07"), names)
        self.assertGreater(len(res["ideas"]), 10)
        passing = [r for r in res["night_blocks"] if r["passes"]]
        self.assertEqual(len(passing), 12)
        self.assertTrue(all(r["offered"] for r in passing))           # on the list, every one

    def test_the_read_budget_and_a_failed_read(self):
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), budget=150, now=now, fetch=self.fake_fetch, members={"KXMEMBER"})
        self.assertEqual(len(self.calls), 2)                         # 100 + 100 > 150: then stop
        self.assertEqual(len(res["untested"]), res["inputs"]["with_prize"] - 2)

        def boom(series, now_ts):
            raise RuntimeError("429")
        tmp_tape = ii.TAPE_DIR
        for f in os.listdir(tmp_tape):
            os.remove(os.path.join(tmp_tape, f))
        res = ii.run(date(2026, 11, 27), budget=150, now=now, fetch=boom, members=set(), write=False)
        self.assertTrue(res["reads"]["failed"])
        self.assertEqual(res["ideas"], [])

    def test_vetoes_and_enrolment(self):
        """A night block reads night evidence only (Jack 2026-12-06: "evaluate markets only based
        on their night time behaviors"): KXGOOD lost 3 whole days and a live feed settles it, yet
        its 00-07 block is still offered -- no night record; KXNOISY lost on 3 nights inside
        00-07 ET and is vetoed; an ADD pass goes to enrolment. The all-day veto stays for the
        day blocks (veto())."""
        adir = os.path.join(ii.CACHE_DIR, "day_archive")
        os.makedirs(adir)
        f = ["rew", "pnl", "real", "fills"]
        for i, d in enumerate(("2026-10-01", "2026-10-02", "2026-10-03")):
            with open(os.path.join(adir, d + ".json"), "w", encoding="utf-8") as fh:
                json.dump({"f": f, "m": {"KXGOOD-E1-T1": [2.0, -9.0, 0.0, 3], "KXOTHER-E-T": [1.0, 1.0, 0.0, 1]}}, fh)
        own = ii.own_history({"KXGOOD"})
        self.assertEqual(own["KXGOOD"]["days"], 3)
        self.assertAlmostEqual(own["KXGOOD"]["net"], 3 * (2.0 - 9.0), places=6)
        self.assertEqual((own["KXGOOD"]["first"], own["KXGOOD"]["last"]), ("2026-10-01", "2026-10-03"))
        # KXNOISY's own nights: $1 modelled in the 02:00 ET hour of 3 nights (and $50 at 11:00 ET,
        # not read); a night fill bought 100 at 60c, marked 20c; a day fill, not read
        hourly = {}
        for d in (1, 2, 3):
            hourly[int(ts(2026, 10, d, 6) // 3600)] = 1.0             # 02:00 EDT
            hourly[int(ts(2026, 10, d, 15) // 3600)] = 50.0           # 11:00 EDT
        with open(os.path.join(ii.STATUS_DIR, "reward_est_hourly_cache.json"), "w", encoding="utf-8") as fh:
            json.dump({"cycle_log_2026-10-01.csv": {"sig": "x", "markets": {
                "KXNOISY-E1-T1": {str(h): x for h, x in hourly.items()}}}}, fh)
        fills = [{"ts": ts(2026, 10, 2, 6, 30), "ticker": "KXNOISY-E1-T1", "series": "KXNOISY",
                  "yes_price_cents": 60.0, "pos_before": 0.0, "pos_after": 100.0},
                 {"ts": ts(2026, 10, 2, 15, 30), "ticker": "KXNOISY-E1-T1", "series": "KXNOISY",
                  "yes_price_cents": 60.0, "pos_before": 100.0, "pos_after": 500.0}]
        with open(os.path.join(ii.STATUS_DIR, "fills_2026-10-02.jsonl"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(json.dumps(x) for x in fills) + "\n")
        with open(os.path.join(adir, "2026-11-20.json"), "w", encoding="utf-8") as fh:
            json.dump({"f": ["rew", "pnl", "real", "fills", "mk1"], "m": {"KXNOISY-E1-T1": [0, 0, 0, 0, 20.0]}}, fh)
        night = ii.own_block_history({"KXNOISY", "KXGOOD"}, ii.BLOCKS[0], ii.STATUS_DIR)
        self.assertNotIn("KXGOOD", night)                              # never quoted at night
        n = night["KXNOISY"]
        self.assertEqual((n["days"], n["first"], n["last"]), (3, "2026-10-01", "2026-10-03"))
        self.assertEqual((n["rew"], n["pnl"], n["net"], n["fills"], n["unmarked"]), (3.0, -40.0, -37.0, 1, 0))
        self.assertEqual(n["hours"], "00-07 ET")
        # the day blocks keep the all-day veto
        self.assertIn("we quoted it 3 days", ii.veto({"call": "WATCH"}, own["KXGOOD"]))
        self.assertIn("live feed", ii.veto({"call": "PASS", "why": "a live feed settles it (X)"}, None))
        u = os.path.join(ii.CACHE_DIR, "api_unquoted.pkl")
        with open(u, "rb") as fh:
            blob = pickle.load(fh)
        for r in blob["val"]["rows"]:
            if r["series"] in ("KXGOOD", "KXNOISY"):      # both settled by a live feed
                r.update(call="PASS", why="a live feed settles it (YouTube Charts): whoever watches it prices first")
        blob["val"]["rows"].append({"series": "KXADDME", "pool": 480.0, "x1": 16.0, "x3": 48.0, "x3_bar": 4, "n": 4,
                                    "end": ts(2026, 12, 3, 5), "reason": "not in allowlist", "call": "ADD",
                                    "why": "weekly public data", "title": "Add me", "fam": "Other"})
        with open(u, "wb") as fh:
            pickle.dump(blob, fh)
        self.tapes["KXNOISY"]["jrows"] = jump_rows("KXNOISY", 0.0, 6.0)
        self.tapes["KXNOISY"]["rows"] = tape_rows("KXNOISY", ["E1", "E2", "E3"], -1.0, -12.0)
        self.tapes["KXADDME"] = dict(self.tapes["KXGOOD"], series="KXADDME",
                                     rows=tape_rows("KXADDME", ["E1", "E2", "E3"], -1.0, -12.0))
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"},
                     write=False)
        ideas = {(sc["series"], sc["block"]): sc for sc in res["ideas"]}
        self.assertIn(("KXGOOD", "00-07"), ideas)
        good = ideas[("KXGOOD", "00-07")]
        self.assertIsNone(good["veto"])
        self.assertIsNone(good["own"])
        self.assertAlmostEqual(good["own_all_day"]["net"], -21.0, places=6)
        self.assertNotIn("KXNOISY", {s for s, _b in ideas})
        self.assertNotIn("KXADDME", {s for s, _b in ideas})
        vet = {sc["series"]: sc["veto"] for sc in res["vetoed"]}
        self.assertIn("we quoted it 3 nights 00-07 ET (2026-10-01 to 2026-10-03): net -37.00", vet["KXNOISY"])
        self.assertNotIn("live feed", vet["KXNOISY"])
        self.assertNotIn("KXGOOD", vet)
        self.assertEqual({sc["series"] for sc in res["enroll"]}, {"KXADDME"})
        rows = {r["series"]: r for r in res["night_blocks"]}
        self.assertEqual(rows["KXNOISY"]["own"]["net"], -37.0)
        self.assertEqual(rows["KXNOISY"]["own_all_day"]["days"], 0)        # on the archive, never quoted
        lines = "\n".join(ii.summary_lines(res))
        self.assertIn("VETOED KXNOISY", lines)
        self.assertIn("ENROLL KXADDME", lines)

    def test_a_stopped_series_is_labelled_and_sorted_after_the_clean_ones(self):
        # R-261127-06: on 11/27 six of the ten passes were CPI blocks Jack had stopped on 11/11
        g = os.path.join(ii.CACHE_DIR, "api_gaps.pkl")
        with open(g, "rb") as fh:
            blob = pickle.load(fh)
        blob["val"]["rows"][0]["est"] = 80.0          # out-earns KXGOOD: the old order put it first
        with open(g, "wb") as fh:
            pickle.dump(blob, fh)
        commits = [("abc1234", "2026-11-20", 'imm: KXBLOCKED off (Jack 2026-11-20: "stop quoting KXBLOCKED")')]
        now = datetime.fromtimestamp(NOW, UTC)
        with mock.patch.object(ii, "git_subjects", return_value=(commits, None)):
            res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"},
                         write=False)
        ser = [sc["series"] for sc in res["ideas"]]
        self.assertIn("KXGOOD", ser)
        self.assertIn("KXBLOCKED", ser)
        best = {s: max(sc["net_total"] for sc in res["ideas"] if sc["series"] == s) for s in ("KXGOOD", "KXBLOCKED")}
        self.assertGreater(best["KXBLOCKED"], best["KXGOOD"])
        self.assertLess(max(i for i, s in enumerate(ser) if s == "KXGOOD"),
                        min(i for i, s in enumerate(ser) if s == "KXBLOCKED"))
        b = next(sc for sc in res["ideas"] if sc["series"] == "KXBLOCKED")
        self.assertEqual(b["stop"], 'blocked in the bot; Jack 2026-11-20: "stop quoting KXBLOCKED" (abc1234, 2026-11-20)')
        self.assertEqual(b["stopped"]["decision"]["sha"], "abc1234")
        self.assertIsNone(next(sc for sc in res["ideas"] if sc["series"] == "KXGOOD")["stop"])
        self.assertEqual(res["stops"]["stopped"], 1)
        self.assertEqual(res["stops"]["commits"], 1)
        self.assertTrue(res["stops"]["errors"])                      # no bot source in the temp dir: said so
        self.assertIn("STOPPED: blocked in the bot", "\n".join(ii.summary_lines(res)))

    def test_no_tape_reads_nothing(self):
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), now=now, tape=False, fetch=self.fake_fetch, members=set(), write=False)
        self.assertEqual(self.calls, [])
        self.assertEqual(res["series_scored"], 0)


FAKE_BOT = '''import os


def _series_block_default(gb):
    """The default IMM_BLOCK_SERIES_PATTERNS. Comma-separated, so no regex
    here may contain a comma ("{3,}" is spelled [A-Z][A-Z][A-Z]+)."""
    return (("KXGASD[A-Z][A-Z]+," if gb else "KXGASD[A-Z]+,")
            # a comment inside the function
            + "(?!.*PARTYCOMBO$).*CPI.*,KXCOREUND,"
            "KX[A-Z0-9]+HEADCOUNT")


SERIES_BLOCK_PATTERNS = ()
'''

COMMITS = [
    ("1c07a68", "2026-11-16", "test: the CPI fair gate tests run with the pilot open; the ended pilot rests nothing"),
    ("6a1eb4f", "2026-11-12", 'imm: party combos out of the CPI name block (Jack 2026-11-13: "be open to quoting '
                              'these type of upcoming combo markets KXLEPENEURCOMBO-27JUN, KXCPIPARTYCOMBO-30MAR")'),
    ("4a2d4eb", "2026-11-10", 'imm: CPI pilot ended -- the block closes over KXCPICORE and KXCPICOREYOY again '
                              '(Jack 2026-11-11: "stop quoting CPI")'),
    ("c40a00b", "2026-09-28", 'imm: CPI core pilot (Jack 2026-09-28: "try the least bad version")')]


class TestStops(unittest.TestCase):
    def test_the_bots_default_block_patterns_read_as_text(self):
        tmp = tempfile.mkdtemp(prefix="bot_")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, True))
        p = os.path.join(tmp, "incentive_mm.py")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(FAKE_BOT)
        pats, err = ii.bot_block_patterns(p)
        self.assertIsNone(err)
        # both branches, the docstring left out
        self.assertEqual(pats, ["KXGASD[A-Z][A-Z]+", "KXGASD[A-Z]+", "(?!.*PARTYCOMBO$).*CPI.*", "KXCOREUND",
                                "KX[A-Z0-9]+HEADCOUNT"])
        self.assertEqual(ii.bot_block_patterns(os.path.join(tmp, "nope.py"))[0], [])
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("X = 1\n")
        self.assertIn("no _series_block_default", ii.bot_block_patterns(p)[1])

    def test_the_decision_is_jacks_dated_stop(self):
        # the series' own name first, else its block pattern's word; a test fix that says
        # "ended" and a re-open that says "block" are not stops
        d = ii.stop_decision("KXCPICOREYOY", "CPI", COMMITS)
        self.assertEqual((d["sha"], d["said"], d["quote"], d["how"]), ("4a2d4eb", "2026-11-11", "stop quoting CPI",
                                                                       "names it"))
        d = ii.stop_decision("KXCPIYOY", "CPI", COMMITS)
        self.assertEqual((d["sha"], d["how"]), ("4a2d4eb", "its block's word CPI"))
        self.assertIsNone(ii.stop_decision("KXCPIYOY", None, COMMITS))
        self.assertIsNone(ii.stop_decision("KXCPICOR", None, COMMITS))      # not inside KXCPICORE
        self.assertEqual(ii._stop_keyword("(?!.*PARTYCOMBO$).*CPI.*", "KXCPIYOY"), "CPI")
        self.assertEqual(ii._stop_keyword("KX[A-Z0-9]+HEADCOUNT", "KXMETAHEADCOUNT"), "HEADCOUNT")

    def test_a_run_of_quotes_is_read_whole(self):
        # 12/06 (Jack: "Yes, fix it"): only the quote right after "Jack DATE:" was read, so
        # the review offered KXEIACRUDEW, which his second quote had stopped on 11/19
        self.assertEqual(ii.jack_quotes('x (Jack 2026-11-19: "a", then "b"; 2026-11-20: "c" -> "d", on "e")'),
                         [("2026-11-19", "a", 0), ("2026-11-19", "b", 1), ("2026-11-20", "c", 2),
                          ("2026-11-20", "d", 3)])                     # "e" is what he answered: not read
        self.assertEqual(ii.jack_quotes('x (Jack 2026-11-19: "a" -- the commit\'s "b")'), [("2026-11-19", "a", 0)])
        self.assertEqual(ii.jack_quotes("no quote here"), [])

    def test_a_later_quote_stops_the_series_it_means(self):
        runs = [
            ("2d23c19", "2026-11-18", 'imm: an S&P 500 fair for KXINXEVENT on the FX event gate; KXEIACRUDEW out of '
                                      'the graduate family (Jack 2026-11-19: "Build a fair, then list", "dont quote, '
                                      'realtime pickoff risk?")'),
            ("ec7b262", "2026-12-02", 'imm: KXONIONACT cut -- the Onion Futures Act repeal ladder is blocked as an exact '
                                      'series (Jack 2026-12-02: "why is KXONIONACT-30JAN01 quoting", then "Yes, take '
                                      'it off")'),
            ("01ecb6b", "2026-11-26", 'imm: named events -- KX30YMORTW-26DEC03 and KXNBAFRANCHISECOST-31DEC26LV quote '
                                      'at x3, out two days before their end (12/01 16:59Z; 00:00 ET 12/30) (Jack '
                                      '2026-11-26: "quote KX30YMORTW-26DEC03 at 3x", "stop 2 days before end (so '
                                      '12/1)", "same for KXNBAFRANCHISECOST-31DEC26LV")'),
            ("89b956f", "2026-11-01", 'imm: KXTOKENUSE leads hold at any share (Jack 2026-11-01: "Yes, hold always", '
                                      'on "Stop fighting, and hold leads at any share?")'),
            ("aaaa001", "2026-11-20", 'imm: KXFOO and KXBAR (Jack 2026-11-20: "keep KXFOO", "stop KXBAR")'),
            ("aaaa002", "2026-11-24", 'imm: KXZED off (Jack 2026-11-23: "keep KXZED for now"; 2026-11-24: "stop it")'),
        ]
        d = ii.stop_decision("KXEIACRUDEW", None, runs)
        self.assertEqual((d["sha"], d["said"], d["quote"], d["how"]),
                         ("2d23c19", "2026-11-19", "dont quote, realtime pickoff risk?", "names it"))
        self.assertIsNone(ii.stop_decision("KXINXEVENT", None, runs))   # "Build a fair, then list" was its quote
        self.assertEqual(ii.stop_decision("KXONIONACT", None, runs)["quote"], "Yes, take it off")
        self.assertIsNone(ii.stop_decision("KX30YMORTW", None, runs))   # one event's exit, not the series'
        self.assertIsNone(ii.stop_decision("KXNBAFRANCHISECOST", None, runs))
        self.assertIsNone(ii.stop_decision("KXTOKENUSE", None, runs))   # the question he answered is not his word
        self.assertEqual(ii.stop_decision("KXBAR", None, runs)["quote"], "stop KXBAR")
        self.assertIsNone(ii.stop_decision("KXFOO", None, runs))        # the later quote names another market
        d = ii.stop_decision("KXZED", None, runs)
        self.assertEqual((d["said"], d["quote"]), ("2026-11-24", "stop it"))
        # the first quote of a run still speaks for every series the subject names (CPI above)
        self.assertEqual(ii.stop_decision("KXCPICOREYOY", "CPI", COMMITS + runs)["sha"], "4a2d4eb")

    def test_stop_facts(self):
        with mock.patch.object(ii, "bot_block_patterns", return_value=(["(?!.*PARTYCOMBO$).*CPI.*"], None)), \
                mock.patch.object(ii, "git_subjects", return_value=(COMMITS, None)), \
                mock.patch.object(ii, "bot_rejections", return_value=({}, None)):     # TestRejections
            facts, meta = ii.stop_facts({"KXCPIYOY": "blocklisted", "KXCPIPARTYCOMBO": "blocklisted",
                                         "KXFREE": "not in allowlist", "KXFROZE": "frozen"})
        self.assertEqual(facts["KXCPIYOY"]["line"], 'blocked in the bot (pattern (?!.*PARTYCOMBO$).*CPI.*); '
                                                    'Jack 2026-11-11: "stop quoting CPI" (4a2d4eb, 2026-11-10)')
        # named only in a re-open, and no default pattern takes it: blocked, with no decision
        self.assertEqual(facts["KXCPIPARTYCOMBO"]["line"],
                         f"blocked in the bot; no dated decision in {ii.STOP_LOOKBACK_DAYS} days of git log")
        self.assertIsNone(facts["KXFREE"]["line"])
        self.assertTrue(facts["KXFROZE"]["line"].startswith("frozen in the bot"))
        self.assertEqual(meta, {"patterns": 1, "commits": 4, "errors": [], "stopped": 3})


REJECT_BOT = '''import os
# REJECTED and why: KXUSOPENPRICE (live resale-ticket feed, matchup news), KXDDR5EMS/MS (Ornn
# daily prints -> knowable monthly drift, busy book, the GPU-class capacity call), KXUE
SCAN_EXCLUDE_PREFIXES = tuple(p for p in os.environ.get(
    "IMM_SCAN_EXCLUDE_PREFIXES",
    # other bots' books
    "KXBTC,KXETH,"
    # live feeds
    "KXOIL,KXDDR5,KXUE,"
    ).split(",") if p)
X = 1
'''


class TestRejections(unittest.TestCase):
    """12/03 (the 12/02 review, Jack: "Also fix the review"): the review offered DDR5 as
    a program nobody had decided on; the bot had rejected it on 9/02 in a code note,
    keeps KXDDR5 on its scan exclusion list, and its source is a live feed by its rule."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bot_")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.bot = os.path.join(self.tmp, "incentive_mm.py")
        with open(self.bot, "w", encoding="utf-8") as fh:
            fh.write(REJECT_BOT)

    def test_the_exclusion_list_and_the_note_read_as_text(self):
        self.assertEqual(ii._env_default_list(REJECT_BOT, "SCAN_EXCLUDE_PREFIXES"),
                         ["KXBTC", "KXETH", "KXOIL", "KXDDR5", "KXUE"])
        rej, err = ii.bot_rejections(["KXDDR5MS", "KXOAIPERSONALAGENT"], {"KXDDR5MS": "Ornn"}, path=self.bot)
        self.assertIsNone(err)
        d = rej["KXDDR5MS"]
        self.assertEqual((d["excluded"], d["live"]), ("KXDDR5", "Ornn"))
        self.assertEqual(d["notes"][0][0], 2)
        self.assertIn("knowable monthly drift", d["notes"][0][1])          # the note runs on to the next line
        self.assertEqual(rej["KXOAIPERSONALAGENT"], {"excluded": None, "live": None, "notes": []})
        self.assertEqual(ii.bot_rejections(["KXA"], path=os.path.join(self.tmp, "nope.py"))[0]["KXA"]["excluded"],
                         None)

    def test_stop_facts_say_so(self):
        with mock.patch.object(ii, "BOT_SRC", self.bot), \
                mock.patch.object(ii, "git_subjects", return_value=([], None)):
            facts, meta = ii.stop_facts({"KXDDR5MS": "not in allowlist", "KXOAIPERSONALAGENT": "not in allowlist"},
                                        {"KXDDR5MS": "Ornn"})
        line = facts["KXDDR5MS"]["line"]
        self.assertIn("on the bot's scan exclusion list (KXDDR5)", line)
        self.assertIn("settles on a live source (Ornn)", line)
        self.assertIn("bot note incentive_mm.py:2:", line)
        self.assertIsNone(facts["KXOAIPERSONALAGENT"]["line"])
        self.assertEqual(meta["stopped"], 1)

    def test_a_note_alone_is_not_a_stop(self):
        # a comment naming a series that nothing stops is context, not a stop
        with open(self.bot, "a", encoding="utf-8") as fh:
            fh.write("# KXNEWTHING enrolled 12/01 (Jack)\n")
        with mock.patch.object(ii, "BOT_SRC", self.bot), \
                mock.patch.object(ii, "git_subjects", return_value=([], None)):
            facts, _ = ii.stop_facts({"KXNEWTHING": "not in allowlist"})
        self.assertIsNone(facts["KXNEWTHING"]["line"])
        self.assertTrue(facts["KXNEWTHING"]["notes"])

    def test_the_live_cache(self):
        with open(os.path.join(self.tmp, ii.UNQUOTED_TAPE_CACHE), "w", encoding="utf-8") as fh:
            json.dump({"meta": {"KXDDR5MS": {"live": "Ornn"}, "KXA": {"live": ""}, "KXB": "junk"}}, fh)
        self.assertEqual(ii.cached_live_sources(self.tmp), {"KXDDR5MS": "Ornn"})
        self.assertEqual(ii.cached_live_sources(os.path.join(self.tmp, "nope")), {})

    def test_the_real_bot_still_rejects_ddr5(self):
        # the live source of the rule: if the list is renamed or reshaped, this says so
        rej, err = ii.bot_rejections(["KXDDR5MS"], path=ii.BOT_SRC)
        self.assertIsNone(err)
        self.assertEqual(rej["KXDDR5MS"]["excluded"], "KXDDR5")
        self.assertTrue(any("Ornn" in t for _n, t in rej["KXDDR5MS"]["notes"]), rej["KXDDR5MS"]["notes"])


class TestFetchTape(unittest.TestCase):
    def test_marks_each_trades_maker(self):
        # one market: hourly candles at a 40c mid through the one ending
        # 03:00Z, then 60c; one trade at 01:30Z where the taker bought YES at
        # 40c (the maker sold)
        t0 = ts(2026, 11, 20, 0)
        mk = {"ticker": "KXA-1", "event_ticker": "KXA-E", "volume": 500, "open_time": "2026-11-19T00:00:00Z",
              "close_time": "2026-11-30T00:00:00Z", "result": ""}
        candles = []
        for h in range(1, 60):
            mid = 0.40 if h <= 3 else 0.60
            candles.append({"end_period_ts": int(t0 + h * 3600),
                            "yes_bid": {"close_dollars": str(mid - 0.01)}, "yes_ask": {"close_dollars": str(mid + 0.01)}})
        trade = {"created_time": "2026-11-20T01:30:00.123456789Z", "yes_price_dollars": "0.40", "count_fp": "10",
                 "taker_side": "yes"}

        def get_all(path, params, items_key="markets", max_pages=1, pace=0.0):
            return [mk] if path == "/markets" else [trade]

        def get(path, params):
            return {"markets": [{"market_ticker": "KXA-1", "candlesticks": candles}]}

        tape = ii.fetch_tape("KXA", ts(2026, 11, 22, 12), get=get, get_all=get_all, days=10)
        self.assertEqual(tape["meta"]["trades"], 1)
        (row,) = tape["rows"]
        vals = dict(zip(ii.VAL_COLS, row[7:]))
        self.assertEqual(row[2], 20)                                 # 01:30Z = 20:30 ET the day before
        # the maker sold 10 at 40c; by +24h the mid is 60c: -20c x 10
        self.assertAlmostEqual(vals["p24"] / vals["c24"], -20.0, places=6)
        self.assertAlmostEqual(vals["p1"] / vals["c1"], 0.0, places=6)   # +1h (02:30Z): still 40c
        # one 20c move between hourly mids, landing in the 22:00 ET hour
        self.assertTrue(any(r[2] == 22 and r[4] == 1 for r in tape["jrows"]))


if __name__ == "__main__":
    unittest.main()
