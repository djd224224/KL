"""Tests for imm_ideas.py -- the floor screen, the tape's block scores, the bar,
BH, and a run on a synthetic STATUS_DIR (dashboard caches, kept tapes) with
the tape reads faked. No network, no incentive_mm."""
import gzip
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


def pickoff(ticker, fill_ts, kind="pickoff"):
    """A toxic_halts row as the bot writes it: our fill at fill_ts, judged 5 minutes later."""
    return {"kind": kind, "ts": fill_ts + 300.0, "ticker": ticker, "event": ticker.rsplit("-", 1)[0], "side": "ask",
            "fill_px": 60.0, "fill_ts": fill_ts, "mark": 66.0, "exempt": False, "run_id": "r1", "config_hash": "c1"}


def fill(fid, ticker, t, side, px, n=100.0, **kw):
    """A fills_<utc>.jsonl row: our maker fill on the YES book's `side`."""
    r = {"ts": t, "fill_id": fid, "ticker": ticker, "series": ticker.split("-")[0],
         "event_ticker": ticker.rsplit("-", 1)[0], "side": "yes" if side == "bid" else "no", "action": "buy",
         "count": n, "yes_price_cents": px, "is_taker": False, "is_pad": False, "our_book_side": side}
    r.update(kw)
    return r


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

    def test_the_bar_is_kalshis_own_minimum_once_the_one_cent_rule_is_in(self):
        # Jack 2026-12-30: "Idea scan doesn't need to judge on 1.1". No date set: the $1.10 stands
        pf = ii.payout_floor
        self.addCleanup(setattr, pf, "_sw", pf._sw)
        pf._sw = None
        self.assertEqual(ii.scan_bar(NOW), ii.BAR_USD)
        before, after, end = ts(2027, 1, 4, 12), ts(2027, 1, 8, 12), ts(2027, 1, 10, 5)
        # $0.20 a day for the average bar market: five nights come to $0.29, one to $0.06
        row = {"x3": 3.8, "x3_bar": 19, "n": 23, "end": end}
        self.assertFalse(ii.window_prize(row, ii.BLOCKS[0], before)["clears"])
        # a date set and not reached: still $1.10
        pf._sw = pf.parse({"effective_at": "2027-01-05T05:00:00Z"})
        self.assertEqual(ii.scan_bar(before), ii.BAR_USD)
        self.assertFalse(ii.window_prize(row, ii.BLOCKS[0], before)["clears"])
        # past it a period that starts now pays from $0.01: the same block counts, on one night
        self.assertEqual(ii.scan_bar(after), 0.01)
        w = ii.window_prize(row, ii.BLOCKS[0], after)
        self.assertEqual((w["clears"], w["windows_left"]), (True, 1))
        self.assertAlmostEqual(w["prize"], 3.8 * 7 / 24, places=2)
        # no market over the scan's own count: still nothing, whatever the bar
        self.assertFalse(ii.window_prize(dict(row, x3_bar=0), ii.BLOCKS[0], after)["clears"])
        # the date taken back: $1.10 again
        pf._sw = None
        self.assertEqual(ii.scan_bar(after), ii.BAR_USD)
        self.assertFalse(ii.window_prize(row, ii.BLOCKS[0], after)["clears"])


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


class TestQuietRule(unittest.TestCase):
    """R-261201-12 (Jack 2026-12-08: "yes build all five"): at most 1 jump per 1k market-hours
    AND no noisier than the rest of the day, or at most half the rest of the day's."""

    def test_both_bounds_or_half_the_rest(self):
        q = ii.quiet_test
        self.assertFalse(q(0.52, 0.07))                     # KXPERFORMROLE007 17-24 ET, 12/01: 7x the rest
        self.assertTrue(q(0.52, 0.07, ratio_rule=False))    # ... which the old OR passed
        self.assertTrue(q(0.5, 0.6))                        # under 1 and no noisier than the rest
        self.assertTrue(q(1.64, 5.75))                      # KXNCAAFNEXTCOACH's night, 12/07: under half the rest
        self.assertFalse(q(1.5, 2.0))                       # over 1 and over half the rest
        self.assertTrue(q(0.0, 0.0))                        # no jump anywhere
        self.assertFalse(q(0.3, 0.0))                       # jumps inside the window only
        self.assertFalse(q(0.3, None))                      # no hours outside: only a window with none
        self.assertTrue(q(0.0, None))
        self.assertFalse(q(None, 1.0))
        with mock.patch.dict(os.environ, {"IMM_IDEAS_JUMP_RATIO": "0"}):
            self.assertTrue(q(0.52, 0.07))                  # the kill switch: the old OR
        self.assertAlmostEqual(ii.jump_ratio(0.52, 0.07), 7.4286, places=3)
        self.assertIsNone(ii.jump_ratio(0.3, 0.0))
        self.assertIsNone(ii.jump_ratio(None, 1.0))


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

    def test_a_companys_earnings_date_is_never_offered(self):
        """Jack 2026-12-26 on KXMETAEARN, a night block this scan had put forward on 12/20:
        "don't quote this shape again" -- not read, not scored, by name or by its verdict."""
        import incentive_mm as imm
        self.assertEqual((ii.NEVER_OFFER_NAME, ii.NEVER_OFFER_SERIES, ii.NEVER_OFFER_KIND),
                         (imm._EARNINGS_DATE_NAME_RE.pattern, imm.EARNINGS_DATE_SERIES, imm.EARNINGS_DATE_KIND))
        p = os.path.join(ii.CACHE_DIR, "api_unquoted.pkl")
        with open(p, "rb") as fh:
            d = pickle.load(fh)
        good = next(r for r in d["val"]["rows"] if r["series"] == "KXGOOD")
        for s in ("KXMETAEARN", "KXMETA10QK", "KXWHENNKEREPORTS"):
            d["val"]["rows"].append(dict(good, series=s))
            self.tapes[s] = dict(self.tapes["KXGOOD"], series=s)
        with open(p, "wb") as fh:
            pickle.dump(d, fh)
        with open(os.path.join(self.tmp, "info_risk_verdicts.json"), "w", encoding="utf-8") as fh:
            json.dump({"series": {"KXWHENNKEREPORTS": {"verdict": "hold", "kind": ii.NEVER_OFFER_KIND},
                                  "KXGOOD": {"verdict": "hold", "kind": "a pick"}}}, fh)
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"})
        self.assertEqual(sorted(self.calls), ["KXBLOCKED", "KXGOOD", "KXNOISY"])
        self.assertEqual(res["series_scored"], 3)
        self.assertIn(("KXGOOD", "00-07"), [(sc["series"], sc["block"]) for sc in res["ideas"]])

    def write_config(self, rows):
        """config_history rows [(utc iso, size)] for a nights family of KXMEMBER, one file a UTC day."""
        for t, size in rows:
            c = {"code:ASTEST_MLB_ENABLE": "True", "code:ASTEST_MLB_SERIES": "frozenset({'KXMEMBER'})",
                 "code:ASTEST_MLB_SIZE_MULT": str(size), "code:NIGHT_TOTAL_SIZE_MULT_CAP": "6.666666666666667",
                 "code:ASTEST_MLB_DAILY_LOSS": "100.0"}
            with open(os.path.join(ii.STATUS_DIR, f"config_history_{t[:10]}.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": t, "model_version": "x", "config": c}) + "\n")

    def test_night_blocks_are_priced_at_the_familys_size(self):
        """THE NIGHTS FIXES (2026-12-09): a night window at the family's x6 from the bot's run
        config, not the pool's x3 -- rewards x 2^0.55, our fills x 2^0.73 (MODELLED); the day
        blocks as before; IMM_IDEAS_NIGHT_SIZE=0 prices at x3."""
        self.write_config([("2026-11-20T01:00:00+00:00", 3.0), ("2026-11-26T23:01:00+00:00", 6.0)])
        self.assertEqual(ii.night_members(), {"KXMEMBER"})
        self.assertEqual(ii.night_size(), 6.0)
        now = datetime.fromtimestamp(NOW, UTC)
        res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, write=False)
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_SIZE": "0"}):
            x3 = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, write=False)
        self.assertNotIn("KXMEMBER", self.calls)                        # still read from the run config
        good = next(sc for sc in res["ideas"] if sc["series"] == "KXGOOD" and sc["block"] == "00-07")
        good3 = next(sc for sc in x3["ideas"] if sc["series"] == "KXGOOD" and sc["block"] == "00-07")
        rs, fs = 2 ** 0.55, 1.66
        self.assertEqual(good["size"], {"mult": 6.0, "rewards_x": round(rs, 3), "fills_x": round(fs, 3)})
        self.assertIsNone(good3["size"])
        self.assertAlmostEqual(good3["prize"], 48.0 * 7 / 24, places=2)
        self.assertAlmostEqual(good["prize"], 48.0 * 7 / 24 * rs, places=2)
        self.assertLess(good["trading"], good3["trading"])           # a losing tape loses more at x6
        self.assertEqual((res["bar"]["night_size"], x3["bar"]["night_size"]), (6.0, None))
        # every scored night block is priced up
        nb = {r["series"]: r["prize"] for r in res["night_blocks"]}
        nb3 = {r["series"]: r["prize"] for r in x3["night_blocks"]}
        self.assertTrue(nb3 and all(nb[k] > nb3[k] for k in nb3 if nb3[k]))
        # our fills x 1.66 at night (a deep tape, so the rounding does not hide it); a day block as before
        row = {"x3": 48.0, "x3_bar": 4, "n": 4, "end": ts(2026, 12, 3, 5), "pool": 480.0}
        deep = {"days": 45, "rows": tape_rows("KXA", ["E1", "E2", "E3", "E4"], -1.0, -12.0, ct=20000.0),
                "jrows": jump_rows("KXA", 0.0, 6.0)}
        n6 = ii.score_block(row, deep, ii.BLOCKS[0], NOW, random.Random(3), size=6.0)
        n3 = ii.score_block(row, deep, ii.BLOCKS[0], NOW, random.Random(3))
        self.assertAlmostEqual(n6["trading"] / n3["trading"], fs, places=2)
        self.assertAlmostEqual(n6["fills_day"] / n3["fills_day"], fs, places=2)
        a = ii.score_block(row, deep, ii.BLOCKS[1], NOW, random.Random(3), size=6.0)
        b = ii.score_block(row, deep, ii.BLOCKS[1], NOW, random.Random(3))
        self.assertIsNone(a["size"])
        self.assertEqual((a["prize"], a["trading"]), (b["prize"], b["trading"]))
        self.assertIn("at x6 ", "\n".join(ii.summary_lines(res)))
        # the member, never quoted at night: THIN, and the lines say so
        nm = res["night_members"]
        self.assertEqual((nm["size"], nm["step"]), (6.0, 8.0))
        self.assertEqual([(r["series"], r["call"], r["nights"]) for r in nm["rows"]], [("KXMEMBER", "THIN", 0)])
        self.assertIsNone(nm["family"])
        self.assertEqual(nm["programs"], {"error": "reward_programs.json missing"})
        self.assertIn("does not bind the step", nm["cap_note"])
        self.assertIn("Nights members' size", "\n".join(ii.summary_lines(res)))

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

    def _only(self, specs):
        """The pool becomes `specs` [(series, tape)], each row priced as KXGOOD's."""
        end = ts(2026, 12, 3, 5)
        rows = [{"series": s, "pool": 480.0, "x1": 16.0, "x3": 48.0, "x3_bar": 4, "n": 4, "end": end,
                 "reason": "not in allowlist", "call": "WATCH", "why": "news by day", "title": s, "fam": "Other"}
                for s, _ in specs]
        with open(os.path.join(ii.CACHE_DIR, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": NOW - 1800, "val": {"rows": rows}}, fh)
        with open(os.path.join(ii.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": NOW - 900, "val": {"rows": []}}, fh)
        for s, t in specs:
            self.tapes[s] = dict(t, series=s, at=NOW, days=45, meta={"markets": 4})

    def test_a_window_noisier_than_its_day_is_a_near_miss_with_its_ratio(self):
        """R-261201-12 (Jack 2026-12-08: "yes build all five"): KXPERFORMROLE007 17-24 ET
        passed on 12/01 at 0.52 jumps per 1k market-hours inside its window against 0.07
        outside, on the absolute bound alone."""
        jr = [["KXEVE", "EV", h, 1000.0, 0.52 if h >= 17 else 0.07, 0.0, 0.0] for h in range(24)]
        self._only([("KXEVE", {"rows": tape_rows("KXEVE", ["E1", "E2", "E3", "E4"], -1.0, -1.0), "jrows": jr})])
        now = datetime.fromtimestamp(NOW, UTC)
        run = lambda: ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members=set(),
                             write=False)
        res = run()
        names = {(sc["series"], sc["block"]) for sc in res["ideas"]}
        self.assertEqual(names, {("KXEVE", "00-07"), ("KXEVE", "07-12"), ("KXEVE", "12-17")})
        eve = next(sc for sc in res["near"] if sc["block"] == "17-24")
        self.assertTrue(eve["moved_by_ratio"] and eve["news_in_window"])
        self.assertEqual(eve["jumps"], {"in": 0.52, "rest": 0.07, "ratio": 7.43})
        self.assertEqual((res["quiet_moved"], res["bar"]["quiet_rule"]), (1, "and"))
        lines = ii.summary_lines(res)
        self.assertTrue(any("near KXEVE 17-24 ET: misses quiet" in ln and
                            "(7.43x): the news lands in this window (quiet under the old OR)" in ln for ln in lines))
        self.assertTrue(any("1 blocks the old OR called quiet" in ln for ln in lines))
        # the kill switch: the old OR passes it on the absolute bound
        with mock.patch.dict(os.environ, {"IMM_IDEAS_JUMP_RATIO": "0"}):
            res = run()
        self.assertIn(("KXEVE", "17-24"), {(sc["series"], sc["block"]) for sc in res["ideas"]})
        self.assertEqual((res["quiet_moved"], res["bar"]["quiet_rule"]), (0, "or"))

    def test_day_blocks_rank_and_pass_on_the_net_after_their_familys_tax(self):
        """R-261202-05 (Jack 2026-12-08: "yes build all five", daytime windows only): 12 of
        12/02's 23 clean passes were Politics & approval blocks, a family whose fills gave
        back 1.25 of its rewards."""
        quiet = lambda s: [[s, "EV", h, 1000.0, 0.0, 0.0, 0.0] for h in range(24)]
        self._only([(s, {"rows": tape_rows(s, ["E1", "E2", "E3", "E4"], -1.0, -1.0), "jrows": quiet(s)})
                    for s in ("KXPOL", "KXAI")])
        taxes = {"KXPOL": ("Politics & approval", 1.25), "KXAI": ("AI & tech", 0.03)}
        now = datetime.fromtimestamp(NOW, UTC)
        run = lambda **kw: ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members=set(),
                                  write=False, **kw)
        res = run(tax_fn=taxes.get)
        ideas = {(sc["series"], sc["block"]): sc for sc in res["ideas"]}
        # the politics day blocks give back more than they earn: out, each a near miss saying why
        self.assertEqual(sorted(b for s, b in ideas if s == "KXPOL"), ["00-07"])
        pols = [sc for sc in res["near"] if sc["series"] == "KXPOL"]
        self.assertEqual(sorted(sc["block"] for sc in pols), ["07-12", "12-17", "17-24"])
        self.assertTrue(all("gives back 1.25" in sc["rewards_why"] and sc["net_kept"] < 0 < sc["net"] for sc in pols))
        self.assertEqual(res["tax_cut"], 3)
        # a night block keeps the tape's net (it is judged on its own night record)
        night = ideas[("KXPOL", "00-07")]
        self.assertEqual((night["net_kept"], night["kept_basis"]), (night["net"], "tape (a night block)"))
        # AI & tech keeps 97% of its rewards: the worse of that and the tape's net
        ai = ideas[("KXAI", "07-12")]
        self.assertEqual((ai["family"], ai["tax"], ai["kept_basis"]), ("AI & tech", 0.03, "tax"))
        self.assertAlmostEqual(ai["net_kept"], min(round(ai["prize"] * 0.97, 2), ai["net"]), places=2)
        kept = [sc["net_kept_total"] for sc in res["ideas"]]
        self.assertEqual(kept, sorted(kept, reverse=True))           # ranked on what is kept
        self.assertTrue(any("kept +" in ln and "(AI & tech, tax 0.03)" in ln for ln in ii.summary_lines(res)))
        self.assertEqual(ai["not_enrolled_call"], "WATCH: news by day")
        # the kill switch, and a run with no tax: the tape's net, as before
        with mock.patch.dict(os.environ, {"IMM_IDEAS_TAX_NET": "0"}):
            self.assertIn(("KXPOL", "07-12"), {(sc["series"], sc["block"]) for sc in run(tax_fn=taxes.get)["ideas"]})
        plain = run()
        self.assertIn(("KXPOL", "07-12"), {(sc["series"], sc["block"]) for sc in plain["ideas"]})
        self.assertFalse(plain["bar"]["tax_net"])
        self.assertTrue(res["bar"]["tax_net"])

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
        00-07 ET and is vetoed; an ADD series' night pass stays a night idea (THE NIGHTS FIXES,
        2026-12-09; IMM_IDEAS_NIGHT_KEEP=0 sends it to enrolment, the old routing). The all-day
        veto stays for the day blocks (veto())."""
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
        self.assertNotIn("by_day", night["KXNOISY"])
        # by night, for the members' size check: the same totals, night by night
        bd = ii.own_block_history({"KXNOISY"}, ii.BLOCKS[0], ii.STATUS_DIR, by_day=True)["KXNOISY"]["by_day"]
        self.assertEqual(sorted(bd), ["2026-10-01", "2026-10-02", "2026-10-03"])
        self.assertEqual([round(sum(v[i] for v in bd.values()), 6) for i in range(4)], [3.0, -40.0, 1, 0])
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
        self.assertIn(("KXADDME", "00-07"), ideas)                      # the night pass stays an idea
        self.assertEqual(ideas[("KXADDME", "00-07")]["call"], "ADD")
        vet = {sc["series"]: sc["veto"] for sc in res["vetoed"]}
        self.assertIn("we quoted it 3 nights 00-07 ET (2026-10-01 to 2026-10-03): net -37.00", vet["KXNOISY"])
        self.assertNotIn("live feed", vet["KXNOISY"])
        self.assertNotIn("KXGOOD", vet)
        self.assertEqual(res["enroll"], [])                              # its day blocks lose
        rows = {r["series"]: r for r in res["night_blocks"]}
        self.assertEqual(rows["KXNOISY"]["own"]["net"], -37.0)
        self.assertEqual(rows["KXNOISY"]["own_all_day"]["days"], 0)        # on the archive, never quoted
        lines = "\n".join(ii.summary_lines(res))
        self.assertIn("VETOED KXNOISY", lines)
        self.assertIn("PASS KXADDME 00-07 ET", lines)
        self.assertIn("[all day: ADD]", lines)
        self.assertNotIn("ENROLL KXADDME", lines)
        # the old routing, by its switch
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_KEEP": "0"}):
            old = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"},
                         write=False)
        self.assertNotIn("KXADDME", {sc["series"] for sc in old["ideas"]})
        self.assertEqual({sc["series"] for sc in old["enroll"]}, {"KXADDME"})
        self.assertIn("ENROLL KXADDME", "\n".join(ii.summary_lines(old)))
        self.assertFalse(old["bar"]["night_keep"])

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

    # ---- picked off in our own book (R-261129-06) -----------------------------------------
    # NOW is Fri 11/27 14:49 ET: the pick-off count opens Tue 11/24 00:00 ET (05:00Z), the
    # 5-minute mark-out Fri 11/20 00:00 ET (05:00Z).

    def _sink(self, name, day, rows, gz=False):
        p = os.path.join(self.tmp, f"{name}_{day}.jsonl" + (".gz" if gz else ""))
        data = "".join(json.dumps(r) + "\n" for r in rows)
        with (gzip.open(p, "wt", encoding="utf-8") if gz else open(p, "w", encoding="utf-8")) as fh:
            fh.write(data)

    def _markouts(self, marks):
        with open(os.path.join(ii.CACHE_DIR, "markouts_h.json"), "w", encoding="utf-8") as fh:
            json.dump(marks, fh)

    def _quiet_all_day(self, series):
        """Every block of the series passes the bar: quiet all day, a -1c maker."""
        self.tapes[series] = dict(self.tapes[series], rows=tape_rows(series, ["E1", "E2", "E3", "E4"], -1.0, -1.0),
                                  jrows=jump_rows(series, 0.0, 0.0))

    def _run_now(self):
        return ii.run(date(2026, 11, 27), budget=1000, now=datetime.fromtimestamp(NOW, UTC), fetch=self.fake_fetch,
                      members={"KXMEMBER"}, write=False)

    def test_a_pass_on_a_series_picked_off_in_our_own_book_is_vetoed(self):
        """R-261129-06: on 11/29 the scan's two best passes were KXOPENSOURCESHARE day blocks
        while the bot was being picked off on it that same day. A pick-off row of ours in the
        toxic-halts sink inside the last 3 ET days now vetoes the series' blocks; a row before
        the window or after now, a halt row, or another series' row does not."""
        self._quiet_all_day("KXGOOD")
        self._markouts({})
        res = self._run_now()
        good = {sc["block"]: sc for sc in res["ideas"] if sc["series"] == "KXGOOD"}
        self.assertEqual(sorted(good), ["00-07", "07-12", "12-17", "17-24"])     # all four pass the bar
        self.assertTrue(all(sc["pickoffs_3d"] == 0 and sc["m5_7d"] is None and sc["veto"] is None
                            for sc in good.values()))
        self.assertIn("PASS KXGOOD 07-12 ET", "\n".join(ii.summary_lines(res)))
        # Fri 10:00 ET: KXGOOD picked off by day; none of KXBLOCKED's rows counts
        self._sink("toxic_halts", "2026-11-27", [
            pickoff("KXGOOD-E1-T1", ts(2026, 11, 27, 15)),
            pickoff("KXGOOD-E1-T1", ts(2026, 11, 27, 15, 1), kind="side_halt"),    # the halt, not a pick-off
            pickoff("KXOTHER-E1-T1", ts(2026, 11, 27, 15)),                        # not a series scored
            pickoff("KXBLOCKED-E1-T1", NOW + 600)])                                # after now
        self._sink("toxic_halts", "2026-11-24", [pickoff("KXBLOCKED-E1-T1", ts(2026, 11, 24, 4, 30))])  # Mon 23:30 ET
        self._sink("toxic_halts", "2026-11-23", [pickoff("KXBLOCKED-E1-T1", ts(2026, 11, 23, 15))])     # 4 days back
        res = self._run_now()
        vet = {(sc["series"], sc["block"]): sc["veto"] for sc in res["vetoed"]}
        for b in ("07-12", "12-17", "17-24"):
            self.assertEqual(vet[("KXGOOD", b)],
                             "picked off in our own book: 1 pick-off in 3 ET days and today (toxic-halts sink)")
        ideas = {(sc["series"], sc["block"]): sc for sc in res["ideas"]}
        self.assertNotIn(("KXGOOD", "07-12"), ideas)
        # the night block reads night evidence only (Jack 2026-12-06): a 10:00 ET pick-off is none
        night = ideas[("KXGOOD", "00-07")]
        self.assertEqual((night["pickoffs_3d"], night["pickoff_hours"], night["pickoffs_all_day"]["pickoffs_3d"]),
                         (0, "00-07 ET", 1))
        for b in ("00-07", "07-12", "12-17", "17-24"):
            self.assertEqual(ideas[("KXBLOCKED", b)]["pickoffs_3d"], 0)
        po = res["pickoffs"]
        self.assertEqual((po["pickoffs"], po["toxic_files"], po["vetoed"], po["series_vetoed"], po["errors"]),
                         (1, 2, 3, 1, []))
        self.assertEqual((po["since_3d"], po["since_7d"]), ("2026-11-24T00:00:00-05:00", "2026-11-20T00:00:00-05:00"))
        lines = "\n".join(ii.summary_lines(res))
        self.assertIn("Picked off in our own book (R-261129-06): 3 blocks of 1 series vetoed", lines)
        self.assertIn("VETOED KXGOOD 07-12 ET (net", lines)
        self.assertIn("PASS KXGOOD 00-07 ET", lines)
        self.assertIn("our own book: 00-07 ET: pick-offs 3d 0, m5 7d n/a (no marked fill); all day: pick-offs 3d 1, "
                      "m5 7d n/a (no marked fill)", lines)
        self.assertIn("our own book: pick-offs 3d 0, m5 7d n/a (no marked fill)", lines)    # every pass says so

    def test_a_night_block_is_vetoed_on_a_pick_off_inside_its_hours(self):
        self._quiet_all_day("KXGOOD")
        self._markouts({})
        self._sink("toxic_halts", "2026-11-26", [pickoff("KXGOOD-E2-T1", ts(2026, 11, 26, 7))])       # Thu 02:00 ET
        res = self._run_now()
        vet = {(sc["series"], sc["block"]): sc["veto"] for sc in res["vetoed"]}
        self.assertEqual(vet[("KXGOOD", "00-07")],
                         "picked off in our own book 00-07 ET: 1 pick-off in 3 ET days and today (toxic-halts sink)")
        self.assertIn(("KXGOOD", "12-17"), vet)                       # all day it counts too
        row = next(r for r in res["night_blocks"] if r["series"] == "KXGOOD")
        self.assertEqual((row["pickoffs_3d"], row["passes"], row["offered"]), (1, True, False))
        self.assertTrue(row["veto"].startswith("picked off in our own book 00-07 ET: "))

    def test_the_5_minute_markout_vetoes_at_minus_5c_or_worse(self):
        """Our maker fills over 7 ET days at the dashboard's own 5-minute marks (markouts_h.json):
        KXGOOD's -5c vetoes, KXBLOCKED's -4.9c does not. A pad, a taker, a fill before the
        window, a row written twice, and fills with no mark are left out of the mark-out."""
        self._quiet_all_day("KXGOOD")
        t = ts(2026, 11, 26, 15)                                       # Thu 10:00 ET
        self._sink("fills", "2026-11-26", [
            fill("g1", "KXGOOD-E1-T1", t, "bid", 50.0),                # bought at 50c, 45c at 5 min: -5c
            fill("b1", "KXBLOCKED-E1-T1", t, "ask", 50.0),             # sold at 50c, 54.9c at 5 min: -4.9c
            fill("b1", "KXBLOCKED-E1-T1", t, "ask", 50.0),             # the same fill written twice
            fill("b2", "KXBLOCKED-E1-T1", t, "bid", 50.0, is_pad=True),
            fill("b3", "KXBLOCKED-E1-T1", t, "bid", 50.0, is_taker=True),
            fill("b4", "KXBLOCKED-E1-T1", t, "bid", 50.0),             # no mark came in time
            fill("b5", "KXBLOCKED-E1-T1", t, "bid", 50.0)])            # not marked yet
        self._sink("fills", "2026-11-20", [fill("b6", "KXBLOCKED-E1-T1", ts(2026, 11, 20, 4), "bid", 50.0)])  # 11/19 ET
        self._markouts({"g1": {"m5": [45.0, t + 300], "m4": [40.0, t + 14400]}, "b1": {"m5": [54.9, t + 300]},
                        "b2": {"m5": [1.0, t + 300]}, "b3": {"m5": [1.0, t + 300]}, "b4": {"m5": None},
                        "b6": {"m5": [1.0, ts(2026, 11, 20, 4, 5)]}})
        res = self._run_now()
        vet = {(sc["series"], sc["block"]): sc["veto"] for sc in res["vetoed"]}
        self.assertEqual(vet[("KXGOOD", "07-12")], "picked off in our own book: 5-minute mark-out -5.00c a contract on "
                                                   "100 contracts over 7 ET days and today")
        ideas = {(sc["series"], sc["block"]): sc for sc in res["ideas"]}
        self.assertIn(("KXGOOD", "00-07"), ideas)                     # a 10:00 ET fill is no night evidence
        b = ideas[("KXBLOCKED", "07-12")]
        self.assertEqual((b["m5_7d"], b["m5_7d_cts"], b["pickoffs_3d"], b["veto"]), (-4.9, 100.0, 0, None))
        po = res["pickoffs"]
        self.assertEqual((po["fills"], po["marked"]), (4, 2))         # g1 b1 b4 b5: the maker fills in the window
        self.assertIn("PASS KXBLOCKED 07-12 ET", "\n".join(ii.summary_lines(res)))
        self.assertIn("our own book: pick-offs 3d 0, m5 7d -4.90c on 100 cts", "\n".join(ii.summary_lines(res)))

    def test_the_kill_switch_shows_the_numbers_and_vetoes_nothing(self):
        self._quiet_all_day("KXGOOD")
        self._markouts({})
        self._sink("toxic_halts", "2026-11-27", [pickoff("KXGOOD-E1-T1", ts(2026, 11, 27, 15))])
        with mock.patch.dict(os.environ, {"IMM_IDEAS_PICKOFF_VETO": "0"}):
            res = self._run_now()
        ideas = {(sc["series"], sc["block"]): sc for sc in res["ideas"]}
        self.assertEqual((ideas[("KXGOOD", "07-12")]["pickoffs_3d"], ideas[("KXGOOD", "07-12")]["veto"]), (1, None))
        self.assertEqual(res["vetoed"], [])
        self.assertEqual((res["pickoffs"]["on"], res["pickoffs"]["vetoed"]), (False, 0))
        self.assertIn("the veto is OFF (IMM_IDEAS_PICKOFF_VETO=0)", "\n".join(ii.summary_lines(res)))

    def test_each_sink_is_read_once_a_run_and_a_gz_day_counts(self):
        """The 04:30 collect's time budget: one read of each day file for every series scored,
        not one per series or block; a day compressed by imm_log_retention still counts."""
        import imm_logfiles
        self._quiet_all_day("KXGOOD")
        t = ts(2026, 11, 25, 15)                                       # Wed 10:00 ET
        self._sink("toxic_halts", "2026-11-25", [pickoff("KXGOOD-E1-T1", t)], gz=True)
        self._sink("fills", "2026-11-25", [fill("g1", "KXGOOD-E1-T1", t, "bid", 50.0),
                                           fill("b1", "KXBLOCKED-E1-T1", t, "bid", 50.0)], gz=True)
        self._markouts({"g1": {"m5": [49.0, t + 300]}, "b1": {"m5": [52.0, t + 300]}})
        opened = []
        real = imm_logfiles.open_text

        def spy(path, *a, **kw):
            fh = real(path, *a, **kw)
            opened.append(os.path.basename(path))
            return fh
        with mock.patch.object(imm_logfiles, "open_text", side_effect=spy), \
                mock.patch.object(ii, "own_pickoffs", wraps=ii.own_pickoffs) as reads, \
                mock.patch.dict(os.environ, {"IMM_IDEAS_QUOTED": "0"}):
            res = self._run_now()
        self.assertEqual(reads.call_count, 1)                          # once for the whole run
        self.assertEqual(sorted(opened), ["fills_2026-11-25.jsonl.gz", "toxic_halts_2026-11-25.jsonl.gz"])
        vet = {(sc["series"], sc["block"]): sc for sc in res["vetoed"]}
        self.assertEqual((vet[("KXGOOD", "07-12")]["pickoffs_3d"], vet[("KXGOOD", "07-12")]["m5_7d"]), (1, -1.0))
        b = next(sc for sc in res["ideas"] if (sc["series"], sc["block"]) == ("KXBLOCKED", "07-12"))
        self.assertEqual((b["pickoffs_3d"], b["m5_7d"], b["m5_7d_cts"]), (0, 2.0, 100.0))

    def test_a_failed_read_vetoes_nothing_on_what_it_missed_and_says_so(self):
        self._quiet_all_day("KXGOOD")
        with open(os.path.join(ii.CACHE_DIR, "markouts_h.json"), "w", encoding="utf-8") as fh:
            fh.write("{half a file")
        self._sink("toxic_halts", "2026-11-27", [pickoff("KXGOOD-E1-T1", ts(2026, 11, 27, 15))])
        with open(os.path.join(self.tmp, "toxic_halts_2026-11-26.jsonl.gz"), "wb") as fh:
            fh.write(b"not gzip at all")
        res = self._run_now()
        po = res["pickoffs"]
        self.assertEqual((po["ok_3d"], po["ok_7d"], len(po["errors"])), (False, False, 2))
        self.assertTrue(po["errors"][0].startswith("toxic_halts_2026-11-26.jsonl.gz: "), po["errors"])
        self.assertTrue(po["errors"][1].startswith("markouts_h.json (the dashboard's 5-minute marks): "), po["errors"])
        vet = {(sc["series"], sc["block"]): sc for sc in res["vetoed"]}
        self.assertEqual(vet[("KXGOOD", "07-12")]["pickoffs_3d"], 1)          # what was read still counts
        b = next(sc for sc in res["ideas"] if (sc["series"], sc["block"]) == ("KXBLOCKED", "07-12"))
        self.assertEqual((b["pickoffs_3d"], b["m5_7d"], b["m5_7d_cts"], b["veto"]), (None, None, None, None))
        lines = "\n".join(ii.summary_lines(res))
        self.assertIn("; reads FAILED, nothing vetoed on what they missed: toxic_halts_2026-11-26.jsonl.gz", lines)
        self.assertIn("our own book: pick-offs 3d n/a (read failed), m5 7d n/a (read failed)", lines)


    # ---- THE EVENT CAP ON A NIGHT WINDOW (Jack 2026-12-21: "Yes fix") ----

    def write_cap_config(self, own=None, cap="900.0", levels="[(0, 20)]"):
        """A run config with the nights family at x6, its event cap and the ladder."""
        c = {"code:ASTEST_MLB_ENABLE": "True", "code:ASTEST_MLB_SERIES": "frozenset({'KXMEMBER'})",
             "code:ASTEST_MLB_SIZE_MULT": "6.0", "code:ASTEST_MLB_DAILY_LOSS": "100.0"}
        if cap is not None:
            c["code:ASTEST_MLB_EVENT_CAP"] = cap
        if levels is not None:
            c["code:LEVELS"] = levels
        if own is not None:
            c["code:ASTEST_EVENT_CAP_SERIES"] = repr(own)
        with open(os.path.join(ii.STATUS_DIR, "config_history_2026-11-26.jsonl"), "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": "2026-11-26T23:01:00+00:00", "model_version": "x", "config": c}) + "\n")

    def write_programs(self, counts, start=NOW - 86400, end=NOW + 5 * 86400):
        """reward_programs.json: {series: {event: markets}}, every market paying start..end."""
        iso = lambda x: datetime.fromtimestamp(x, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        progs = {f"{s}-{ev}-M{i}": {"start": iso(start), "end": iso(end), "paid": False, "reward": 1400000,
                                    "periods": [[iso(start), iso(end), False]], "period_rewards": [1400000]}
                 for s, evs in counts.items() for ev, n in evs.items() for i in range(n)}
        with open(os.path.join(ii.STATUS_DIR, "reward_programs.json"), "w", encoding="utf-8") as fh:
            json.dump(progs, fh)

    def test_the_run_configs_event_cap(self):
        self.write_cap_config()
        self.assertEqual(ii.night_caps(), {"family": 900.0, "own": {}, "side": 20.0})
        self.write_cap_config(own={"KXTRUMPPARDON": 2000.0, "KXB": 150.0}, levels="[(0, 20), (2, 10)]")
        self.assertEqual(ii.night_caps(), {"family": 900.0, "own": {"KXTRUMPPARDON": 2000.0, "KXB": 150.0},
                                           "side": 30.0})
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_EVENT_CAP": "0"}):
            self.assertIsNone(ii.night_caps())
        self.write_cap_config(cap=None)                     # an older run config: nothing is capped
        self.assertIsNone(ii.night_caps())
        self.write_cap_config(levels=None)
        self.assertIsNone(ii.night_caps())
        self.assertIsNone(ii.night_caps(os.path.join(self.tmp, "nope")))

    def test_an_events_markets_are_counted_from_the_programs(self):
        self.assertEqual(ii.night_event_markets({"KXA"}, self.tmp, NOW), ({}, "reward_programs.json missing"))
        self.write_programs({"KXA": {"27DEC31": 23}, "KXB": {"E1": 3, "E2": 40}, "KXAA": {"E1": 7}})
        got, err = ii.night_event_markets({"KXA", "KXB", "KXNONE"}, self.tmp, NOW)
        self.assertIsNone(err)
        self.assertEqual(got, {"KXA": {"KXA-27DEC31": 23}, "KXB": {"KXB-E1": 3, "KXB-E2": 40}})   # never KXAA's
        # nothing pays it now: its next programs' markets; ended ones count for nothing
        self.write_programs({"KXA": {"E1": 5}}, start=NOW + 3600, end=NOW + 86400)
        self.assertEqual(ii.night_event_markets({"KXA"}, self.tmp, NOW)[0], {"KXA": {"KXA-E1": 5}})
        self.write_programs({"KXA": {"E1": 5}}, start=NOW - 86400, end=NOW - 3600)
        self.assertEqual(ii.night_event_markets({"KXA"}, self.tmp, NOW)[0], {})

    def test_what_the_cap_leaves_of_the_familys_size(self):
        caps = {"family": 900.0, "own": {"KXOWN": 2000.0}, "side": 20.0}
        # the pardon market on 12/21: one event, 23 programmed markets, 900 -> 39 a side where x6 is 120
        c = ii.capped_night("KXTRUMPPARDON", 6.0, caps, {"E": 23})
        self.assertEqual(c, {"mult": 1.957, "event_cap": 900.0, "markets": 23, "listed": 23, "events": 1})
        # its own cap of 2,000 -> 87 a side
        self.assertEqual(ii.capped_night("KXOWN", 6.0, caps, {"E": 23})["mult"], 4.348)
        self.assertEqual(ii.capped_night("KXOWN", 6.0, caps, {"E": 23})["event_cap"], 2000.0)
        # an event the cap does not cut (900 / 7 / 20 = 6.4 > 6), and exactly at the size
        self.assertIsNone(ii.capped_night("KXA", 6.0, caps, {"E": 7}))
        self.assertIsNone(ii.capped_night("KXA", 6.0, caps, {"E1": 3, "E2": 4}))
        # two events, one cut: the market-weighted size (3 x 6 + 45 x 1) / 48
        m = ii.capped_night("KXA", 6.0, caps, {"E1": 3, "E2": 45})
        self.assertEqual((m["mult"], m["markets"], m["events"]), (round((3 * 6 + 45 * 1.0) / 48, 3), 45, 2))
        for bad in ((None, caps, {"E": 23}), (6.0, None, {"E": 23}), (6.0, caps, None), (6.0, caps, {})):
            self.assertIsNone(ii.capped_night("KXA", *bad))
        # QUOTED markets share the cap, not listed ones: the college coach series on 12/21 (35
        # listed, 6 quoted) rested the full 120 a side; the pardon market quoted all of its own
        self.assertIsNone(ii.capped_night("KXNCAAFCOACHOUT", 6.0, caps, {"E": 35}, 6 / 35))
        self.assertEqual(ii.capped_night("KXA", 6.0, caps, {"E": 40}, 0.5),
                         {"mult": 2.25, "event_cap": 900.0, "markets": 20, "listed": 40, "events": 1})
        self.assertIsNone(ii.capped_night("KXA", 6.0, caps, {"E": 40}, 0.0))
        self.assertEqual(ii.quoted_share({"n": 23, "x3_bar": 23}), 1.0)
        self.assertAlmostEqual(ii.quoted_share({"n": 35, "x3_bar": 6}), 6 / 35)
        self.assertEqual(ii.quoted_share({"n": 35, "x3_bar": None}), 1.0)        # a gap-scan row: no bar count
        self.assertEqual(ii.quoted_share({"n": 0, "x3_bar": 4}), 1.0)
        self.assertEqual(ii.quoted_share({"n": 4, "x3_bar": 9}), 1.0)
        self.assertEqual(ii.quoted_share({"n": 4, "x3_bar": 0}), 0.0)

    def test_the_pardon_markets_first_night_as_the_scan_now_prices_it(self):
        """The 12/20 run's own inputs (x3 67.39 a day, 23 markets, x6): it said 28.78 a window;
        under the 900 cap 9.39 (the night earned 2.49, MODELLED), 20.85 at a cap of 2,000."""
        row, night = {"x3": 67.39}, ii.BLOCKS[0]
        caps = {"family": 900.0, "own": {}, "side": 20.0}
        c = ii.capped_night("KXTRUMPPARDON", 6.0, caps, {"E": 23})
        self.assertAlmostEqual(ii.at_size(row, night, 6.0)["x3"] * 7 / 24, 28.78, places=2)
        self.assertAlmostEqual(ii.at_size(row, night, 6.0, c)["x3"] * 7 / 24, 9.39, places=2)
        with mock.patch.dict(os.environ, {"IMM_IDEAS_CAP_ELASTICITY": "0.55"}):
            self.assertAlmostEqual(ii.at_size(row, night, 6.0, c)["x3"] * 7 / 24, 15.54, places=2)
        with mock.patch.dict(os.environ, {"IMM_IDEAS_CAP_ELASTICITY": "junk"}):
            self.assertEqual(ii.cap_elasticity(), 1.0)
        c2 = ii.capped_night("KXTRUMPPARDON", 6.0, dict(caps, own={"KXTRUMPPARDON": 2000.0}), {"E": 23})
        self.assertAlmostEqual(ii.at_size(row, night, 6.0, c2)["x3"] * 7 / 24, 20.85, places=2)
        # the scales: rewards the family's x (capped / family), fills (capped / 3)^0.73; uncapped as before
        rs, fs = ii.night_scales(6.0, c)
        self.assertAlmostEqual(rs, 2 ** 0.55 * 1.957 / 6.0, places=6)
        self.assertAlmostEqual(fs, ii.size_scales(1.957)[1], places=6)
        self.assertEqual(ii.night_scales(6.0), ii.size_scales(6.0))
        # the floor check stays at the family's size (the bot drops a market under the floor and
        # the rest take its room): a block that cleared before still clears, its prize cut
        end = NOW + 3 * 86400
        thin = {"x3": 40.0, "x3_bar": 23, "n": 23, "end": end}
        a = ii.window_prize(ii.at_size(thin, night, 6.0), night, NOW)
        b = ii.window_prize(ii.at_size(thin, night, 6.0, c), night, NOW)
        self.assertTrue(a["clears"] and b["clears"])
        # (checked on the cut rewards the average market would fall under the bar)
        self.assertLess(a["window_accrual"] * 1.957 / 6.0, ii.BAR_USD)
        self.assertEqual((a["per_market_day"], a["window_accrual"]), (b["per_market_day"], b["window_accrual"]))
        self.assertAlmostEqual(b["prize"] / a["prize"], 1.957 / 6.0, places=2)
        self.assertEqual(ii.at_size(thin, night, 6.0, c)["x3_floor"], ii.at_size(thin, night, 6.0)["x3"])
        self.assertNotIn("x3_floor", ii.at_size(thin, night, 6.0))
        # a day block is never cut; a family at the pool's x3 still is
        self.assertIs(ii.at_size(row, ii.BLOCKS[1], 6.0, c), row)
        c3 = ii.capped_night("KXA", 3.0, caps, {"E": 30})
        self.assertAlmostEqual(ii.at_size(row, night, 3.0, c3)["x3"], 67.39 * 1.5 / 3.0, places=6)
        self.assertIs(ii.at_size(row, night, 3.0), row)
        self.assertEqual(ii.size_text({"mult": 6.0}), "at x6")
        self.assertEqual(ii.size_text({"mult": 1.957, "family": 6.0, "event_cap": 900.0, "event_markets": 23}),
                         "at x1.957 (x6 under the 900-contract event cap over 23 quoted markets)")
        self.assertEqual(ii.size_text(None), "")

    def test_a_run_prices_a_many_market_event_under_the_cap(self):
        now = datetime.fromtimestamp(NOW, UTC)
        self.write_cap_config()
        base = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, write=False)
        # no program file: nothing is cut, and the bar says why
        self.assertEqual(base["bar"]["night_event_cap"],
                         {"family": 900.0, "own": {}, "side": 20.0, "capped": 0, "elasticity": 1.0,
                          "error": "reward_programs.json missing"})
        self.write_programs({"KXGOOD": {"E1": 30}, "KXNOISY": {"E1": 2, "E2": 2}})
        self.assertEqual(ii.quoted_share({"n": 4, "x3_bar": 4}), 1.0)       # the pool rows here: every market over the bar
        res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, write=False)
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_EVENT_CAP": "0"}):
            off = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, write=False)
        row = lambda r, s: next(x for x in r["night_blocks"] if x["series"] == s)
        good, good0, goodx = row(res, "KXGOOD"), row(base, "KXGOOD"), row(off, "KXGOOD")
        rs = 2 ** 0.55
        self.assertEqual(good0["size"], {"mult": 6.0, "rewards_x": round(rs, 3), "fills_x": 1.66})
        self.assertEqual(goodx["size"], good0["size"])
        self.assertIsNone(off["bar"]["night_event_cap"])
        self.assertAlmostEqual(good0["prize"], 48.0 * 7 / 24 * rs, places=2)
        # 30 markets share 900: 30 a side, x1.5 -> a quarter of the family-size rewards
        self.assertEqual(good["size"], {"mult": 1.5, "rewards_x": round(rs * 0.25, 3),
                                        "fills_x": round(ii.size_scales(1.5)[1], 3), "family": 6.0,
                                        "event_cap": 900.0, "event_markets": 30, "event_listed": 30, "events": 1})
        self.assertAlmostEqual(good["prize"], 48.0 * 7 / 24 * rs * 0.25, places=2)
        self.assertAlmostEqual(goodx["prize"], good0["prize"], places=2)
        # an event the cap does not cut is priced as before
        self.assertEqual(row(res, "KXNOISY")["size"], row(base, "KXNOISY")["size"])
        self.assertEqual(row(res, "KXNOISY")["prize"], row(base, "KXNOISY")["prize"])
        self.assertEqual(res["bar"]["night_event_cap"]["capped"], 1)
        self.assertIsNone(res["bar"]["night_event_cap"]["error"])
        # the member's own cap from the run config
        self.write_cap_config(own={"KXGOOD": 2400.0})
        own = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, write=False)
        self.assertEqual((row(own, "KXGOOD")["size"]["mult"], row(own, "KXGOOD")["size"]["event_cap"]), (4.0, 2400.0))
        # listed, not quoted: a row whose prize counts 1 market in 4 over the bar quotes 7.5 of the 30
        # (900 / 7.5 / 20 = 6: no cut), so it is priced at the family's size
        import pickle
        pk = os.path.join(ii.CACHE_DIR, "api_unquoted.pkl")
        with open(pk, "rb") as fh:
            blob = pickle.load(fh)
        for r in blob["val"]["rows"]:
            if r["series"] == "KXGOOD":
                r["x3_bar"] = 1
        with open(pk, "wb") as fh:
            pickle.dump(blob, fh)
        self.write_cap_config()
        few = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, write=False)
        self.assertEqual(row(few, "KXGOOD")["size"], {"mult": 6.0, "rewards_x": round(rs, 3), "fills_x": 1.66})
        self.assertEqual(few["bar"]["night_event_cap"]["capped"], 0)
        # the day blocks are untouched
        day = lambda r: sorted((sc["series"], sc["block"], sc["prize"]) for k in ("ideas", "vetoed", "near")
                               for sc in r.get(k) or [] if sc["block"] != "00-07")
        self.assertEqual(day(res), day(base))


    # ---- THE NIGHT REALISATION (Jack 2026-12-21: "Yes, calibrate the scan's share estimate") ----

    def write_family(self, rows):
        """config_history rows [(utc iso, members or None = no family, size)], one file a UTC day."""
        for t, members, size in rows:
            c = {"code:ASTEST_MLB_SIZE_MULT": str(size), "code:ASTEST_MLB_DAILY_LOSS": "100.0"}
            if members is not None:
                c["code:ASTEST_MLB_ENABLE"] = "True"
                c["code:ASTEST_MLB_SERIES"] = repr(frozenset(members))
            with open(os.path.join(ii.STATUS_DIR, f"config_history_{t[:10]}.jsonl"), "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": t, "model_version": "x", "config": c}) + "\n")

    def write_archive(self, day, generated, blocks, key="night_blocks"):
        """daily_review/<day>/ideas.json as a run of `generated` (utc iso) left it."""
        d = os.path.join(ii.REVIEW_DIR, day)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "ideas.json"), "w", encoding="utf-8") as fh:
            json.dump({"day": day, "generated": generated, key: blocks}, fh)

    def write_hourly(self, rewards):
        """reward_est_hourly_cache.json: {ticker: {(y, m, d, ET hour): $}}."""
        markets = {t: {str(int(datetime(*k, tzinfo=ii.ET).timestamp() // 3600)): x for k, x in hrs.items()}
                   for t, hrs in rewards.items()}
        with open(os.path.join(ii.STATUS_DIR, "reward_est_hourly_cache.json"), "w", encoding="utf-8") as fh:
            json.dump({"cycle_log_2026-11-21.csv": {"sig": "1:1", "markets": markets}}, fh)

    JOINED = [f"KXJ{i}" for i in range(9)]

    def night_block(self, s, prize=10.0, **kw):
        return dict({"series": s, "prize": prize, "period_end": "2026-11-25T05:00:00+00:00",
                     "size": {"mult": 6.0, "rewards_x": 1.464, "fills_x": 1.66}}, **kw)

    def joined_family(self, blocks=None, extra_hours=None):
        """Nine series join the family on 11/20 15:00Z on a night block of 10.00 a window archived
        the morning before (its program ends 11/25 00:00 ET: the nights of 11/21-11/24 are inside
        it); KXJ<i> then earns i a night on 11/21 and 11/22 and nothing on 11/23 and 11/24."""
        self.write_family([("2026-11-10T01:00:00+00:00", {"KXMEMBER"}, 6.0),
                           ("2026-11-20T15:00:00+00:00", {"KXMEMBER", *self.JOINED}, 6.0)])
        self.write_archive("2026-11-18", "2026-11-19T09:45:00+00:00",
                           blocks if blocks is not None else [self.night_block(s) for s in self.JOINED])
        hrs = {f"{s}-E1-M1": {(2026, 11, 21, 2): float(i), (2026, 11, 22, 2): float(i)}
               for i, s in enumerate(self.JOINED)}
        for t, more in (extra_hours or {}).items():
            hrs.setdefault(t, {}).update(more)
        self.write_hourly(hrs)

    def test_the_familys_joins_are_read_from_the_run_config_history(self):
        self.write_family([("2026-11-10T01:00:00+00:00", {"KXMEMBER"}, 3.0),
                           ("2026-11-10T02:00:00+00:00", {"KXMEMBER"}, 3.0),                # no change: no row
                           ("2026-11-12T15:00:00+00:00", {"KXMEMBER", "KXJOIN"}, 3.0),
                           ("2026-11-14T15:00:00+00:00", {"KXJOIN"}, 3.0),
                           ("2026-11-15T15:00:00+00:00", None, 3.0),                        # the family off
                           ("2026-11-16T15:00:00+00:00", {"KXJOIN", "KXNEW"}, 6.0)])
        hist = ii.night_member_history(self.tmp)
        self.assertEqual(hist, [(ts(2026, 11, 10, 1), frozenset({"KXMEMBER"})),
                                (ts(2026, 11, 12, 15), frozenset({"KXMEMBER", "KXJOIN"})),
                                (ts(2026, 11, 14, 15), frozenset({"KXJOIN"})),
                                (ts(2026, 11, 15, 15), frozenset()),
                                (ts(2026, 11, 16, 15), frozenset({"KXJOIN", "KXNEW"}))])
        # a first-row member has no join in view; a series counts at its first join only
        self.assertEqual(ii.night_joins(hist), {"KXJOIN": (ts(2026, 11, 12, 15), ts(2026, 11, 15, 15)),
                                                "KXNEW": (ts(2026, 11, 16, 15), None)})
        # the files from a week before the day asked for
        self.assertEqual(ii.night_member_history(self.tmp, date(2026, 11, 22))[0],
                         (ts(2026, 11, 15, 15), frozenset()))
        self.assertEqual(ii.night_member_history(os.path.join(self.tmp, "nope")), [])
        self.assertEqual(ii.night_joins([]), {})

    def test_what_joined_series_went_on_to_earn(self):
        day = date(2026, 11, 27)
        none = ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)
        self.assertEqual((none["factor"], none["why"]), (None, "no series joined the nights family in the window"))
        # rewards outside the night's hours, and on a night after the priced program ended, do not count
        self.joined_family(extra_hours={"KXJ8-E1-M1": {(2026, 11, 21, 8): 100.0, (2026, 11, 25, 2): 100.0}})
        r = ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)
        # KXJ<i>: 4 nights said 10.00 each, earned i + i + 0 + 0 -> i / 20; the median of 9 is KXJ4's
        self.assertEqual([(x["series"], x["nights"], x["said"], x["earned"], x["ratio"]) for x in r["rows"]],
                         [(f"KXJ{i}", 4, 10.0, round(i / 2.0, 2), round(i / 20.0, 4)) for i in range(9)])
        self.assertEqual((r["factor"], r["measured"], r["n"], r["nights"], r["q1"], r["q3"], r["sum_ratio"]),
                         (0.2, 0.2, 9, 36, 0.1, 0.3, 0.2))
        self.assertEqual(r["window"], ["2026-10-13", "2026-11-27"])
        self.assertNotIn("KXMEMBER", [x["series"] for x in r["rows"]])      # in the first row: no join in view
        self.assertEqual(ii.realisation_text(r),
                         "Night rewards are x0.2 of the scan's figure [MODELLED]: the median of 9 series that joined "
                         "the family: their first nights earned x0.20 of what their night block said (middle half "
                         "x0.10-0.30; together x0.20). Fills and trading are not scaled")
        # only the nights the review day has seen: 11/21 and 11/22 -> i / 10
        early = ii.night_realisation(date(2026, 11, 22), self.tmp, ii.REVIEW_DIR)
        self.assertEqual((early["factor"], early["nights"]), (0.4, 18))
        # at most NIGHT_REAL_NIGHTS nights a series
        with mock.patch.object(ii, "NIGHT_REAL_NIGHTS", 1):
            self.assertEqual(ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["factor"], 0.4)
        # too few series: measured, not used
        with mock.patch.object(ii, "NIGHT_REAL_MIN_SERIES", 10):
            few = ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)
        self.assertEqual((few["factor"], few["measured"]), (None, 0.2))
        self.assertIn("only 9 joined series", few["why"])
        self.assertIn("not scaled", ii.realisation_text(few))
        # held inside the bounds: never under the floor, never over 1
        with mock.patch.object(ii, "NIGHT_REAL_BOUNDS", (0.25, 1.0)):
            self.assertEqual(ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["factor"], 0.25)
        with mock.patch.object(ii, "NIGHT_REAL_BOUNDS", (0.05, 0.1)):
            self.assertEqual(ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["factor"], 0.1)
        # the switch: off, a number (at most 1), junk = measured
        for v, want in (("0", None), ("0.5", 0.5), ("3", 1.0), ("junk", 0.2)):
            with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_REALISATION": v}):
                self.assertEqual(ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["factor"], want, v)
        # a member that left stops counting: KXJ8 out 11/23 15:00Z -> the nights of 11/21-11/23, 16 of 30
        self.write_family([("2026-11-23T15:00:00+00:00", {"KXMEMBER", *self.JOINED[:8]}, 6.0)])
        left = {x["series"]: x for x in ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["rows"]}
        self.assertEqual((left["KXJ8"]["nights"], left["KXJ8"]["ratio"]), (3, 0.5333))
        self.assertEqual(left["KXJ7"]["nights"], 4)

    def test_the_block_a_join_is_measured_on(self):
        day = date(2026, 11, 27)
        # the figure before the factor where the archive has it; a block priced at the pool's x3
        # is moved to the night's own family size (x6: 2^0.55)
        blocks = [self.night_block(s) for s in self.JOINED]
        blocks[4] = self.night_block("KXJ4", prize=2.0, prize_raw=10.0, realisation=0.2)
        blocks[5] = self.night_block("KXJ5", prize=10.0 / 2 ** 0.55, size=None)
        self.joined_family(blocks)
        r = ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)
        got = {x["series"]: x for x in r["rows"]}
        self.assertEqual((got["KXJ4"]["said"], got["KXJ4"]["ratio"]), (10.0, 0.2))
        self.assertEqual((got["KXJ5"]["said"], got["KXJ5"]["ratio"]), (10.0, 0.25))
        self.assertEqual(r["factor"], 0.2)
        # the newest block before the join; one archived after it, or over a week before, is not read
        self.write_archive("2026-11-19", "2026-11-20T09:45:00+00:00", [self.night_block("KXJ4", prize=20.0)])
        self.write_archive("2026-11-21", "2026-11-22T09:45:00+00:00", [self.night_block("KXJ4", prize=999.0)])
        self.write_archive("2026-11-11", "2026-11-12T09:45:00+00:00", [self.night_block("KXJ3", prize=999.0)])
        got = {x["series"]: x for x in ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["rows"]}
        self.assertEqual((got["KXJ4"]["pred_day"], got["KXJ4"]["said"], got["KXJ4"]["ratio"]),
                         ("2026-11-19", 20.0, 0.1))
        self.assertEqual((got["KXJ3"]["pred_day"], got["KXJ3"]["said"]), ("2026-11-18", 10.0))
        # a block that cleared nothing said nothing: not measured; nor a join with no block
        self.write_archive("2026-11-18", "2026-11-19T09:45:00+00:00",
                           [self.night_block(s, prize=0.0 if s == "KXJ0" else 10.0) for s in self.JOINED[:8]])
        got = ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)
        self.assertEqual([x["series"] for x in got["rows"]], [f"KXJ{i}" for i in range(1, 8)])
        self.assertIsNone(got["factor"])                                    # 7 series: under the minimum
        # the first archives kept no night table: a 00-07 block on the other lists is read, a day block is not
        self.write_archive("2026-11-18", "2026-11-19T09:45:00+00:00",
                           [dict(self.night_block("KXJ1"), block="00-07"),
                            dict(self.night_block("KXJ2"), block="07-12")], key="ideas")
        # (KXJ4's block is the 11/19 archive's, above)
        self.assertEqual([x["series"] for x in ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["rows"]],
                         ["KXJ1", "KXJ4"])
        # an archive that will not read is skipped
        for d in ("2026-11-18", "2026-11-19"):
            with open(os.path.join(ii.REVIEW_DIR, d, "ideas.json"), "w", encoding="utf-8") as fh:
                fh.write("{not json")
        self.assertEqual(ii.night_realisation(day, self.tmp, ii.REVIEW_DIR)["why"],
                         "no joined series has a night block archived before its join")

    def test_a_night_blocks_rewards_carry_the_factor_and_its_fills_do_not(self):
        row = {"x3": 48.0, "x3_bar": 4, "n": 4, "end": ts(2026, 12, 3, 5), "pool": 480.0}
        tape = {"days": 45, "rows": tape_rows("KXA", ["E1", "E2", "E3", "E4"], -1.0, -12.0, ct=20000.0),
                "jrows": jump_rows("KXA", 0.0, 6.0)}
        night, dayb = ii.BLOCKS[0], ii.BLOCKS[1]
        raw = ii.score_block(row, tape, night, NOW, random.Random(3), size=6.0)
        cal = ii.score_block(row, tape, night, NOW, random.Random(3), size=6.0, real=0.25)
        self.assertNotIn("prize_raw", raw)
        self.assertIsNone(raw["realisation"])
        self.assertEqual((cal["prize_raw"], cal["realisation"]), (raw["prize"], 0.25))
        self.assertAlmostEqual(cal["prize"], raw["prize"] * 0.25, places=2)
        self.assertEqual((cal["trading"], cal["fills_day"], cal["size"]), (raw["trading"], raw["fills_day"], raw["size"]))
        self.assertAlmostEqual(cal["net"], cal["prize"] + cal["trading"], places=2)
        self.assertAlmostEqual(cal["total"], cal["prize"] * cal["windows_left"], places=1)
        # the floor check is after the factor (R-261223-01): 80 markets reach the bar on the scan's
        # figure (48 x 2^0.55 / 80 a day over 35 h = 1.28) and do not on a quarter of it; the
        # figure before the factor stays in the row
        thin = dict(row, x3_bar=80, n=80)
        a, b = (ii.score_block(thin, tape, night, NOW, random.Random(3), size=6.0, real=x) for x in (None, 0.25))
        self.assertTrue(a["clears"])
        self.assertFalse(b["clears"])
        self.assertAlmostEqual(b["window_accrual"], a["window_accrual"] * 0.25, places=2)
        self.assertEqual((b["prize"], b["prize_raw"], b["under_floor"]), (0.0, a["prize"], True))
        self.assertFalse(a["under_floor"])
        # ...and before it with the switch off, as it was
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_FLOOR_AFTER_FACTOR": "0"}):
            a, b = (ii.score_block(thin, tape, night, NOW, random.Random(3), size=6.0, real=x) for x in (None, 0.25))
        self.assertTrue(a["clears"] and b["clears"])
        self.assertEqual((a["window_accrual"], a["per_market_day"]), (b["window_accrual"], b["per_market_day"]))
        self.assertAlmostEqual(b["prize"], a["prize"] * 0.25, places=2)
        self.assertNotIn("under_floor", b)
        # under the event cap too: the cap first, then the factor
        capped = {"mult": 1.5, "event_cap": 900.0, "markets": 30, "listed": 30, "events": 1}
        c0 = ii.score_block(row, tape, night, NOW, random.Random(3), size=6.0, capped=capped)
        c1 = ii.score_block(row, tape, night, NOW, random.Random(3), size=6.0, capped=capped, real=0.25)
        self.assertEqual(c1["prize_raw"], c0["prize"])
        self.assertAlmostEqual(c1["prize"], c0["prize"] * 0.25, places=2)
        self.assertEqual((c1["clears"], c1["trading"]), (c0["clears"], c0["trading"]))
        self.assertAlmostEqual(c1["window_accrual"], c0["window_accrual"] * 0.25, places=2)
        # a night with no family size (the pool's x3) is scaled as well; a factor of 1 or none is no factor
        n3 = ii.score_block(row, tape, night, NOW, random.Random(3))
        h3 = ii.score_block(row, tape, night, NOW, random.Random(3), real=0.5)
        self.assertEqual((h3["prize_raw"], h3["prize"]), (n3["prize"], round(n3["prize"] * 0.5, 2)))
        for x in (1.0, 0.0, None):
            self.assertNotIn("prize_raw", ii.score_block(row, tape, night, NOW, random.Random(3), size=6.0, real=x))
        # a day block is never scaled
        d0 = ii.score_block(row, tape, dayb, NOW, random.Random(3), size=6.0)
        d1 = ii.score_block(row, tape, dayb, NOW, random.Random(3), size=6.0, real=0.25)
        self.assertEqual((d1["prize"], d1["trading"], d1["realisation"]), (d0["prize"], d0["trading"], None))
        self.assertNotIn("prize_raw", d1)

    def test_a_run_prices_its_nights_at_the_measured_factor(self):
        now = datetime.fromtimestamp(NOW, UTC)
        base = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"},
                      write=False)
        self.assertEqual(base["bar"]["night_realisation"]["factor"], None)   # nothing joined: nothing scaled
        self.assertIn("Night rewards are not scaled to what joined series earned: no series joined",
                      "\n".join(ii.summary_lines(base)))
        self.joined_family()
        with mock.patch.object(ii, "own_block_history", wraps=ii.own_block_history) as read:
            res = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"})
        # one read of the hourly rewards: the series with a prize, the member and the measured joins
        self.assertEqual(read.call_count, 1)
        self.assertLessEqual({"KXGOOD", "KXMEMBER", *self.JOINED}, set(read.call_args[0][0]))
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_REALISATION": "0"}):
            off = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"},
                         write=False)
        nr = res["bar"]["night_realisation"]
        self.assertEqual((nr["factor"], nr["n"], nr["nights"]), (0.2, 9, 36))
        self.assertEqual(off["bar"]["night_realisation"]["why"], "off (IMM_IDEAS_NIGHT_REALISATION=0)")
        row = lambda r, s: next(x for x in r["night_blocks"] if x["series"] == s)
        good, good0 = row(res, "KXGOOD"), row(off, "KXGOOD")
        raw = 48.0 * 7 / 24 * 2 ** 0.55                                     # the family's x6 from the run config
        self.assertAlmostEqual(good0["prize"], raw, places=2)
        self.assertIsNone(good0["prize_raw"])
        self.assertEqual((good["prize_raw"], good["realisation"]), (good0["prize"], 0.2))
        self.assertAlmostEqual(good["prize"], raw * 0.2, places=2)
        self.assertEqual((good["trading"], good["fills_day"]), (good0["trading"], good0["fills_day"]))
        self.assertTrue(good["passes"])                                     # 4.10 a window, over the minimum
        text = "\n".join(ii.summary_lines(res))
        self.assertIn("Night rewards are x0.2 of the scan's figure [MODELLED]: the median of 9 series", text)
        self.assertIn(f"(rewards {good['prize']:.2f} floor-checked, x0.2 of the scan's {good['prize_raw']:.2f}, trading",
                      text)
        # the archive keeps the figure before the factor, so the next measure never reads its own output
        with open(os.path.join(ii.REVIEW_DIR, "2026-11-27", "ideas.json"), encoding="utf-8") as fh:
            kept = next(x for x in json.load(fh)["night_blocks"] if x["series"] == "KXGOOD")
        self.assertEqual((kept["prize"], kept["prize_raw"]), (good["prize"], good["prize_raw"]))
        self.assertEqual(ii._said_basis(kept), (good["prize_raw"], 6.0))
        # the day blocks are untouched (the lists are cut to their best, so the ones on both)
        day = lambda r: {(sc["series"], sc["block"]): (sc["prize"], sc["trading"], sc.get("prize_raw"))
                         for k in ("ideas", "vetoed", "near") for sc in r.get(k) or [] if sc["block"] != "00-07"}
        both = set(day(res)) & set(day(off))
        self.assertGreaterEqual(len(both), 6)
        self.assertEqual({k: day(res)[k] for k in both}, {k: day(off)[k] for k in both})
        self.assertTrue(all(v[2] is None for v in day(res).values()))
        # a measure that fails leaves the scan standing, nothing scaled
        with mock.patch.object(ii, "night_real_picks", side_effect=ValueError("boom")):
            bad = ii.run(date(2026, 11, 27), budget=1000, now=now, fetch=self.fake_fetch, members={"KXMEMBER"},
                         write=False)
        self.assertEqual((bad["bar"]["night_realisation"]["factor"], bad["bar"]["night_realisation"]["why"]),
                         (None, "FAILED: ValueError: boom"))
        self.assertEqual(row(bad, "KXGOOD")["prize"], good0["prize"])

    # ---- THE NIGHT FLOOR AFTER THE FACTOR (R-261223-01, standing approval S1) ----

    def test_the_markets_over_the_floor_are_counted_in_their_own_period(self):
        night, day = ii.BLOCKS[0], 86400.0
        row = {"x3": 24.0, "x3_bar": 4, "n": 6, "end": ts(2026, 12, 3, 5)}
        # 6.00 a market a day, x0.2 = 1.20: 0.35 a night. The nights left in the market's own
        # period decide, not the block's: three reach the $1.00 (1.05), two do not (0.70)
        per = 6.0 * 0.2
        a = NOW - 9 * day
        long, short = (a, NOW + 3 * day, 10.0), (a, NOW + 2 * day, 10.0)
        self.assertEqual(ii.markets_over_floor(per, row, night, NOW, [long] * 3 + [short]),
                         {"clear_floor": 3, "clear_of": 4, "period_days": 12.0})
        # the best-paid markets the prize counts (4 of the 6), each moved by its own pool
        pools = [(a, NOW + 5 * day, u) for u in (30.0, 5.0, 1.0, 1.0, 1.0, 1.0)]
        self.assertEqual(ii.markets_over_floor(per, row, night, NOW, pools),
                         {"clear_floor": 1, "clear_of": 4, "period_days": 14.0})
        self.assertEqual(ii.markets_over_floor(per, dict(row, x3_bar=None), night, NOW, [long] * 6)["clear_of"], 6)
        for none in (None, []):
            self.assertEqual(ii.markets_over_floor(per, row, night, NOW, none),
                             {"clear_floor": None, "clear_of": None, "period_days": None})
        # the floor is payout_floor.py's, never a $1 of its own
        with mock.patch.object(ii.payout_floor, "floor_of", return_value=0.01) as fl:
            self.assertEqual(ii.markets_over_floor(per, row, night, NOW, [short] * 4)["clear_floor"], 4)
        self.assertEqual(fl.call_args, mock.call(a, at=NOW + 2 * day))
        # under half of the markets: under the floor, though the average one clears; half is not
        r = dict(row, x3_raw=120.0, floor_real=0.2, x3_floor=120.0)
        w = ii.window_prize(r, night, NOW, [(a, NOW + 5 * day, u) for u in (97.0, 1.0, 1.0, 1.0)])
        self.assertEqual((w["clears"], w["clear_floor"], w["clear_of"], w["under_floor"]), (True, 1, 4, True))
        w = ii.window_prize(r, night, NOW, [(a, NOW + 5 * day, u) for u in (49.0, 49.0, 1.0, 1.0)])
        self.assertEqual((w["clears"], w["clear_floor"], w["under_floor"]), (True, 2, False))
        # a day block is not counted
        self.assertNotIn("under_floor", ii.window_prize(r, ii.BLOCKS[1], NOW, [long] * 4))

    def test_a_markets_current_period_is_the_one_paying_now(self):
        self.write_programs({"KXA": {"E1": 2}})
        p = os.path.join(ii.STATUS_DIR, "reward_programs.json")
        with open(p, encoding="utf-8") as fh:
            progs = json.load(fh)
        iso = lambda x: datetime.fromtimestamp(x, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        d = 86400
        per = [(NOW - 15 * d, NOW - d), (NOW - d, NOW + 6 * d), (NOW + 6 * d, NOW + 20 * d)]
        progs["KXA-E1-M0"].update(periods=[[iso(a), iso(b), False] for a, b in per], period_rewards=[1400000] * 3)
        ahead = [[iso(NOW + d), iso(NOW + 15 * d), False]]
        progs["KXB-E1-M0"] = dict(progs["KXA-E1-M1"], start=ahead[0][0], end=ahead[0][1], periods=ahead)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(progs, fh)
        recs, err = ii.night_programs({"KXA", "KXB"}, ii.STATUS_DIR)
        self.assertIsNone(err)
        got = ii.night_periods(recs, NOW)
        self.assertEqual(sorted((a, b) for a, b, _u in got["KXA"]), [(NOW - d, NOW + 5 * d), (NOW - d, NOW + 6 * d)])
        # nothing pays this one now: its next period
        self.assertEqual([(a, b) for a, b, _u in got["KXB"]], [(NOW + d, NOW + 15 * d)])

    def floor_pool(self):
        """Two series beside KXGOOD on its quiet tape, both out-earning it before the factor (0.2,
        joined_family): KXTHIN's 100 markets reach the $1 only on the scan's figure; KXSKEW's
        average market clears after it too, but one market has nearly all of the pool."""
        p = os.path.join(ii.CACHE_DIR, "api_unquoted.pkl")
        with open(p, "rb") as fh:
            blob = pickle.load(fh)
        good = next(r for r in blob["val"]["rows"] if r["series"] == "KXGOOD")
        blob["val"]["rows"] += [dict(good, series="KXTHIN", x3=60.0, x3_bar=100, n=100),
                                dict(good, series="KXSKEW", x3=96.0)]
        with open(p, "wb") as fh:
            pickle.dump(blob, fh)
        for s in ("KXTHIN", "KXSKEW"):
            self.tapes[s] = dict(self.tapes["KXGOOD"], series=s)
        self.joined_family()
        self.write_programs({"KXGOOD": {"E1": 4}, "KXTHIN": {"E1": 100}, "KXSKEW": {"E1": 4}, "KXNOISY": {"E1": 4}},
                            start=NOW - 9 * 86400)
        p = os.path.join(ii.STATUS_DIR, "reward_programs.json")
        with open(p, encoding="utf-8") as fh:
            progs = json.load(fh)
        for i in (1, 2, 3):
            progs[f"KXSKEW-E1-M{i}"].update(reward=14000, period_rewards=[14000])
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(progs, fh)

    def floor_run(self, **env):
        with mock.patch.dict(os.environ, env):
            res = ii.run(date(2026, 11, 27), budget=2000, now=datetime.fromtimestamp(NOW, UTC), fetch=self.fake_fetch,
                         members={"KXMEMBER"}, write=False)
        return res, {r["series"]: r for r in res["night_blocks"]}

    def test_a_night_under_the_floor_only_after_the_factor_is_labelled_and_sorted_last(self):
        self.floor_pool()
        res, nb = self.floor_run()
        self.assertEqual(res["bar"]["night_realisation"]["factor"], 0.2)
        self.assertEqual(res["bar"]["night_floor"], {"after_factor": True, "min_share": 0.5, "error": None})
        cols = lambda s: tuple(nb[s][k] for k in ("clear_floor", "clear_of", "period_days", "under_floor", "passes"))
        # the clean one stays, with the period's length beside its count
        self.assertEqual(cols("KXGOOD"), (4, 4, 14.0, False, True))
        self.assertAlmostEqual(nb["KXGOOD"]["prize"], nb["KXGOOD"]["prize_raw"] * 0.2, places=2)
        # over the $1 only before the factor: no rewards, no pass, still shown with the scan's figure
        self.assertEqual(cols("KXTHIN"), (0, 100, 14.0, True, False))
        self.assertEqual(nb["KXTHIN"]["prize"], 0.0)
        self.assertAlmostEqual(nb["KXTHIN"]["prize_raw"], 60.0 * 7 / 24 * 2 ** 0.55, places=2)
        # the average market clears and three of its four do not: it passes, labelled
        self.assertEqual(cols("KXSKEW"), (1, 4, 14.0, True, True))
        # sorted after the clean ones, like a stopped one, whatever it earns
        self.assertGreater(nb["KXSKEW"]["net"], nb["KXGOOD"]["net"])
        order = [r["series"] for r in res["night_blocks"]]
        self.assertLess(order.index("KXGOOD"), order.index("KXSKEW"))
        self.assertLess(order.index("KXSKEW"), order.index("KXTHIN"))
        ideas = [(sc["series"], sc["block"]) for sc in res["ideas"]]
        clean = [i for i, sc in enumerate(res["ideas"]) if not sc["stop"] and not sc.get("under_floor")]
        self.assertLess(max(clean), ideas.index(("KXSKEW", "00-07")))
        self.assertIn(("KXGOOD", "00-07"), ideas)
        self.assertNotIn(("KXTHIN", "00-07"), ideas)
        text = "\n".join(ii.summary_lines(res))
        under = sum(1 for r in res["night_blocks"] if r["under_floor"])
        self.assertIn(f"Night floor after the factor (R-261223-01): {under} of {len(nb)} night blocks are UNDER THE FLOOR",
                      text)
        self.assertIn("  UNDER THE FLOOR KXTHIN 00-07 ET: 0 of 100 markets reach the payout floor in the 14-day period; "
                      f"rewards 0.00 a window, the scan's figure {nb['KXTHIN']['prize_raw']:.2f}", text)
        self.assertIn("; UNDER THE FLOOR; 1 of 4 markets reach the payout floor in the 14-day period", text)
        self.assertNotIn("UNDER THE FLOOR KXGOOD", text)

    def test_the_night_floors_kill_switch_restores_the_old_order(self):
        self.floor_pool()
        res, nb = self.floor_run(IMM_IDEAS_NIGHT_FLOOR_AFTER_FACTOR="0")
        self.assertFalse(res["bar"]["night_floor"]["after_factor"])
        for s in ("KXGOOD", "KXTHIN", "KXSKEW"):
            self.assertTrue(nb[s]["passes"], s)
            self.assertAlmostEqual(nb[s]["prize"], nb[s]["prize_raw"] * 0.2, places=2)
            self.assertEqual([nb[s][k] for k in ("clear_floor", "clear_of", "period_days", "under_floor")], [None] * 4)
        order = [r["series"] for r in res["night_blocks"] if r["passes"]]
        self.assertLess(order.index("KXSKEW"), order.index("KXTHIN"))       # by net alone
        self.assertLess(order.index("KXTHIN"), order.index("KXGOOD"))
        text = "\n".join(ii.summary_lines(res))
        self.assertNotIn("UNDER THE FLOOR", text)
        self.assertNotIn("Night floor after the factor", text)

    def test_a_missing_program_file_leaves_the_night_floor_on_the_average_market(self):
        self.floor_pool()
        os.remove(os.path.join(ii.STATUS_DIR, "reward_programs.json"))
        res, nb = self.floor_run()
        self.assertEqual(res["bar"]["night_floor"]["error"], "reward_programs.json missing")
        self.assertEqual([(s, nb[s]["clear_of"], nb[s]["period_days"], nb[s]["under_floor"])
                          for s in ("KXGOOD", "KXTHIN", "KXSKEW")],
                         [("KXGOOD", None, None, False), ("KXTHIN", None, None, True), ("KXSKEW", None, None, False)])
        text = "\n".join(ii.summary_lines(res))
        self.assertIn("the markets' periods are unknown (reward_programs.json missing): none counted", text)
        self.assertIn("  UNDER THE FLOOR KXTHIN 00-07 ET: markets not counted;", text)

    def test_most_markets_over_the_floor_under_the_checks_bar_is_said_not_labelled(self):
        res = {"bar": {"night_floor": {"after_factor": True}},
               "night_blocks": [{"series": "KXA", "prize": 0.0, "prize_raw": 9.0, "under_floor": False,
                                 "clear_floor": 8, "clear_of": 8, "period_days": 7.0}]}
        self.assertEqual(ii.floor_lines(res), [
            "Night floor after the factor (R-261223-01): 0 of 1 night blocks are UNDER THE FLOOR, 0 of them over it "
            "on the scan's own figure",
            "  under the bar KXA 00-07 ET: 8 of 8 markets reach the payout floor in the 7-day period, the average one "
            "under the check's $1.10; rewards 0.00 a window, the scan's figure 9.00"])


class TestPickoffWords(unittest.TestCase):
    """R-261129-06: the veto's line, and both numbers in the record column."""

    def test_the_veto_and_the_record_words(self):
        day = {"pickoffs_3d": 5, "m5_7d": -30.25, "m5_7d_cts": 80.0, "pickoff_hours": "all day"}
        self.assertEqual(ii.pickoff_text(day), "pick-offs 3d 5, m5 7d -30.25c on 80 cts")
        self.assertEqual(ii.pickoff_veto(day), "picked off in our own book: 5 pick-offs in 3 ET days and today "
                                               "(toxic-halts sink), 5-minute mark-out -30.25c a contract on 80 "
                                               "contracts over 7 ET days and today")
        self.assertIsNone(ii.pickoff_veto(dict(day, pickoffs_3d=0, m5_7d=-4.99)))
        self.assertIsNone(ii.pickoff_veto(dict(day, pickoffs_3d=None, m5_7d=None)))     # unread: no veto
        self.assertEqual(ii.pickoff_veto(dict(day, pickoffs_3d=0, m5_7d=-5.0)),
                         "picked off in our own book: 5-minute mark-out -5.00c a contract on 80 contracts over 7 ET "
                         "days and today")
        night = {"pickoffs_3d": 0, "m5_7d": None, "m5_7d_cts": 0.0, "pickoff_hours": "00-07 ET",
                 "pickoffs_all_day": {"pickoffs_3d": 4, "m5_7d": -2.5, "m5_cts": 1500.0, "fills": 20}}
        self.assertEqual(ii.pickoff_text(night), "00-07 ET: pick-offs 3d 0, m5 7d n/a (no marked fill); all day: "
                                                  "pick-offs 3d 4, m5 7d -2.50c on 1,500 cts")
        self.assertIsNone(ii.pickoff_veto(night))                      # the day's numbers do not veto a night
        self.assertEqual(ii.pickoff_text({"series": "KXOLD"}), "")    # a row scored before 12/07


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

    def test_a_declined_offer_is_a_decision(self):
        # 12/27: an offer he turned down is not made again
        c = [("abc1234", "2026-12-27", 'KXACTBLUETOP is not enrolled, and not offered again '
                                       '(Jack 2026-12-27: "Decline KXACTBLUETOP")')]
        d = ii.stop_decision("KXACTBLUETOP", None, c)
        self.assertEqual((d["said"], d["quote"], d["how"]), ("2026-12-27", "Decline KXACTBLUETOP", "names it"))
        self.assertIsNone(ii.stop_decision("KXACTBLUE", None, c))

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
                mock.patch.object(ii, "bot_rejections", return_value=({}, None)), \
                mock.patch.object(ii, "bot_hand_cuts", return_value=([], None)):     # TestHandCuts
            facts, meta = ii.stop_facts({"KXCPIYOY": "blocklisted", "KXCPIPARTYCOMBO": "blocklisted",
                                         "KXFREE": "not in allowlist", "KXFROZE": "frozen"})
        self.assertEqual(facts["KXCPIYOY"]["line"], 'blocked in the bot (pattern (?!.*PARTYCOMBO$).*CPI.*); '
                                                    'Jack 2026-11-11: "stop quoting CPI" (4a2d4eb, 2026-11-10)')
        # named only in a re-open, and no default pattern takes it: blocked, with no decision
        self.assertEqual(facts["KXCPIPARTYCOMBO"]["line"],
                         f"blocked in the bot; no dated decision in {ii.STOP_LOOKBACK_DAYS} days of git log")
        self.assertIsNone(facts["KXFREE"]["line"])
        self.assertTrue(facts["KXFROZE"]["line"].startswith("frozen in the bot"))
        self.assertEqual(meta, {"patterns": 1, "commits": 4, "hand_cuts": 0, "errors": [], "stopped": 3,
                                "reopened": 0})

    def test_the_verdict_before_the_pattern(self):
        # R-261209-05 (Jack 2026-12-10: "do the housekeeping"): a far KXCPI market the bot
        # quotes off cpi_far_fair.json read STOPPED under the pattern's word "CPI"
        why = {"KXCPI": "under payout floor, screened: extreme_mid", "KXCPIYOY": "blocklisted",
               "KXECONSTATCPI": "far CPI: no fair (fair file 120 min old)", "KXCPICORE": ""}
        stop = 'Jack 2026-11-11: "stop quoting CPI" (4a2d4eb, 2026-11-10)'

        def run(env):
            with mock.patch.object(ii, "bot_block_patterns", return_value=(["(?!.*PARTYCOMBO$).*CPI.*"], None)), \
                    mock.patch.object(ii, "git_subjects", return_value=(COMMITS, None)), \
                    mock.patch.object(ii, "bot_rejections", return_value=({}, None)), \
                    mock.patch.object(ii, "bot_hand_cuts", return_value=([], None)), \
                    mock.patch.dict(os.environ, env):
                return ii.stop_facts(why)
        facts, meta = run({"IMM_GAPS_FAR_CPI": "1"})
        for s in ("KXCPI", "KXECONSTATCPI"):                   # the bot let them past the pattern
            self.assertEqual((facts[s]["line"], facts[s]["pattern"], facts[s]["blocked"]), (None, None, None), s)
        self.assertEqual(facts["KXCPIYOY"]["line"], "blocked in the bot (pattern (?!.*PARTYCOMBO$).*CPI.*); " + stop)
        # no verdict (the not-enrolled scan, the plan checks): the pattern still speaks
        self.assertEqual(facts["KXCPICORE"]["pattern"], "(?!.*PARTYCOMBO$).*CPI.*")
        self.assertEqual(facts["KXCPICORE"]["line"], stop)
        self.assertEqual(meta["stopped"], 2)
        facts, meta = run({"IMM_GAPS_FAR_CPI": "0"})            # the kill switch: the pattern alone
        self.assertEqual(facts["KXCPI"]["line"], stop)
        self.assertEqual(facts["KXECONSTATCPI"]["line"], stop)
        self.assertEqual(meta["stopped"], 4)


# beca42d's subject, cut to what is read: Jack's word, the clause that re-opens core CPI, and
# the one that keeps headline CPI blocked
REOPEN = ("beca42d", "2026-11-28",
          'imm launcher: KXTRUMPADMINLEAVE joins the nights family and core CPI re-opens (review R-261127-09 + '
          'R-261127-08; Jack 2026-11-28: "do 3,4,5") -- (1) KXTRUMPADMINLEAVE goes on IMM_ASTEST_MLB_SERIES: its '
          '00-07 ET block is quiet. (2) IMM_CPI_PILOT_UNTIL=2099-01-01T00:00:00+00:00 re-opens KXCPICOREYOY '
          '(CPI_PILOT_FAMILIES) under the pilot\'s own guards: the weekday 08:25-11:05 ET blackout, out 7 days '
          'before each release, normal size; headline CPI stays blocked.')
STOP_FOO = ("s1", "2026-11-20", 'imm: KXFOO off (Jack 2026-11-20: "stop KXFOO")')


class TestReopen(unittest.TestCase):
    """12/10: KXCPICOREYOY read "Jack stopped it" (4a2d4eb, 11/11: "stop quoting CPI") two
    weeks after he re-opened it (beca42d, 11/28: "do 3,4,5" on "... re-opens KXCPICOREYOY"):
    a later re-open of the same series now supersedes his stop."""

    def test_the_11_28_re_open_supersedes_the_11_11_stop(self):
        commits = [REOPEN] + COMMITS
        stop, r = ii.stop_record("KXCPICOREYOY", "CPI", commits)
        self.assertEqual((stop["sha"], stop["said"], stop["how"]), ("4a2d4eb", "2026-11-11", "names it"))
        self.assertEqual((r["sha"], r["date"], r["said"], r["quote"], r["how"], r["words"]),
                         ("beca42d", "2026-11-28", "2026-11-28", "do 3,4,5", "the commit re-opens it on his word",
                          "re-opens KXCPICOREYOY"))
        self.assertIsNone(ii.stop_decision("KXCPICOREYOY", "CPI", commits))
        self.assertIsNone(ii.stop_decision("KXCPICOREYOY", None, commits))
        # what the commit does not re-open: headline CPI by the block's word ("core CPI re-opens"
        # is not its re-open), KXCPICORE by its name in the stop
        self.assertEqual(ii.stop_decision("KXCPIYOY", "CPI", commits)["sha"], "4a2d4eb")
        self.assertEqual(ii.stop_decision("KXCPICORE", "CPI", commits)["sha"], "4a2d4eb")
        self.assertIsNone(ii.stop_record("KXCPICORE", "CPI", commits)[1])
        with mock.patch.dict(os.environ, {"IMM_IDEAS_REOPEN": "0"}):         # the kill switch
            self.assertEqual(ii.stop_record("KXCPICOREYOY", "CPI", commits), (stop, None))
            self.assertEqual(ii.stop_decision("KXCPICOREYOY", "CPI", commits)["sha"], "4a2d4eb")

    def test_his_own_words_and_his_block_word(self):
        own = ("r1", "2026-11-25", 'imm: KXFOO (Jack 2026-11-25: "ok, turn KXFOO back on")')
        self.assertEqual(ii.stop_record("KXFOO", None, [own, STOP_FOO])[1]["how"], "his words name it")
        self.assertIsNone(ii.stop_decision("KXFOO", None, [own, STOP_FOO]))
        # naming only the block's word, his word lifts a stop by that word, never one by name
        word = ("r2", "2026-11-30", 'imm: the CPI family (Jack 2026-11-30: "quote CPI again")')
        _s, r = ii.stop_record("KXCPIYOY", "CPI", [word] + COMMITS)
        self.assertEqual((r["sha"], r["how"]), ("r2", "his words name its block's word CPI"))
        self.assertIsNone(ii.stop_decision("KXCPIYOY", "CPI", [word] + COMMITS))
        self.assertEqual(ii.stop_decision("KXCPICORE", "CPI", [word] + COMMITS)["sha"], "4a2d4eb")

    def test_what_is_not_a_re_open(self):
        cases = {
            "dated before the stop": 'imm: re-opens KXFOO (Jack 2026-11-19: "yes")',
            "a negation": 'imm: the pilot does not re-open KXFOO (Jack 2026-11-25: "ok")',
            "his word is about another market": 'imm: KXFOO and KXBAR back on (Jack 2026-11-25: "re-open KXBAR")',
            "an event of it": 'imm: KXFOO-26DEC back on (Jack 2026-11-25: "yes")',
            "a wave relight": 'wave_alert: KXFOO relight listed (Jack 2026-11-25: "reword the alert")',
            "a guard resume": 'imm: KXFOO resumes after its breaker (Jack 2026-11-25: "ok")',
            "no word of his": "imm: re-opens KXFOO",
            "too far apart": 'imm: re-opens the pilot family with its own guards for KXFOO (Jack 2026-11-25: "yes")',
            "an out-word between": 'imm: KXFOO stays out, back in March (Jack 2026-11-25: "yes")',
            "a question he answered": 'imm: KXFOO (Jack 2026-11-25: "yes", on "re-open KXFOO?")',
        }
        for why, subj in cases.items():
            self.assertEqual(ii.stop_decision("KXFOO", None, [("r", "2026-11-25", subj), STOP_FOO])["sha"], "s1", why)
        # a stop's own commit re-opens nothing: his stop word there is the newer stop
        for subj in ('imm: KXFOO off; KXBAR re-opens (Jack 2026-11-25: "stop KXFOO")',
                     'imm: KXFOO re-opens later (Jack 2026-11-25: "pause it for now")'):
            self.assertEqual(ii.stop_decision("KXFOO", None, [("b1", "2026-11-25", subj), STOP_FOO])["sha"], "b1")
        # "un-block" is no stop word: his re-open (with the kill switch, the newest stop, as before)
        unb = [("u1", "2026-11-25", 'imm: KXFOO (Jack 2026-11-25: "un-block KXFOO")'), STOP_FOO]
        self.assertEqual(ii.stop_record("KXFOO", None, unb)[1]["sha"], "u1")
        self.assertIsNone(ii.stop_decision("KXFOO", None, unb))
        self.assertIsNone(ii.stop_decision("KXFOO", None, unb[:1]))       # and alone it stops nothing
        with mock.patch.dict(os.environ, {"IMM_IDEAS_REOPEN": "0"}):
            self.assertEqual(ii.stop_decision("KXFOO", None, unb)["sha"], "u1")
        # "dont quote it again" stays his stop
        dq = ("d1", "2026-11-25", 'imm: KXFOO (Jack 2026-11-25: "dont quote KXFOO again")')
        self.assertEqual(ii.stop_decision("KXFOO", None, [dq, STOP_FOO])["sha"], "d1")

    def test_a_later_stop_stands_again(self):
        reopen = ("r1", "2026-11-25", 'imm: re-opens KXFOO (Jack 2026-11-25: "yes")')
        stop2 = ("s2", "2026-12-01", 'imm: KXFOO off again (Jack 2026-12-01: "stop KXFOO")')
        reopen2 = ("r2", "2026-12-05", 'imm: KXFOO back on the list (Jack 2026-12-05: "do 2")')
        self.assertIsNone(ii.stop_decision("KXFOO", None, [reopen, STOP_FOO]))
        self.assertEqual(ii.stop_decision("KXFOO", None, [stop2, reopen, STOP_FOO])["sha"], "s2")
        stop, r = ii.stop_record("KXFOO", None, [reopen2, stop2, reopen, STOP_FOO])
        self.assertEqual((stop["sha"], r["sha"], r["words"]), ("s2", "r2", "KXFOO back on"))

    def _facts(self, why, env=None):
        with mock.patch.object(ii, "bot_block_patterns", return_value=(["(?!.*PARTYCOMBO$).*CPI.*"], None)), \
                mock.patch.object(ii, "git_subjects", return_value=([REOPEN] + COMMITS, None)), \
                mock.patch.object(ii, "bot_rejections", return_value=({}, None)), \
                mock.patch.object(ii, "bot_hand_cuts", return_value=([], None)), \
                mock.patch.dict(os.environ, env or {}):
            return ii.stop_facts(why)

    def test_stop_facts(self):
        # blocked (the pilot's blackout, 7 days before a release): the block stays, his re-open beside it
        facts, meta = self._facts({"KXCPICOREYOY": "blocklisted"})
        f = facts["KXCPICOREYOY"]
        self.assertIsNone(f["decision"])
        self.assertEqual(f["line"], 'blocked in the bot (pattern (?!.*PARTYCOMBO$).*CPI.*); Jack 2026-11-28 re-opened '
                                    'it: "do 3,4,5" (beca42d, 2026-11-28: "re-opens KXCPICOREYOY"), after his '
                                    '2026-11-11 stop (4a2d4eb)')
        self.assertEqual((f["reopened"]["sha"], f["reopened"]["stop"]["sha"]), ("beca42d", "4a2d4eb"))
        # no verdict (the not-enrolled page, the plan checks) or an admitted one: clean
        facts, meta = self._facts({"KXCPICOREYOY": "", "KXCPIYOY": "", "KXCPICORE": "under payout floor"})
        self.assertEqual((facts["KXCPICOREYOY"]["line"], facts["KXCPICOREYOY"]["decision"]), (None, None))
        self.assertEqual(facts["KXCPIYOY"]["decision"]["sha"], "4a2d4eb")
        self.assertEqual(facts["KXCPICORE"]["decision"]["sha"], "4a2d4eb")
        self.assertIsNone(facts["KXCPIYOY"]["reopened"])
        self.assertEqual((meta["stopped"], meta["reopened"]), (2, 1))
        facts, meta = self._facts({"KXCPICOREYOY": ""}, {"IMM_IDEAS_REOPEN": "0"})     # the kill switch
        self.assertEqual(facts["KXCPICOREYOY"]["decision"]["sha"], "4a2d4eb")
        self.assertEqual((meta["stopped"], meta["reopened"]), (1, 0))


class TestMemberSizes(unittest.TestCase):
    """THE NIGHTS FIXES (2026-12-09): each member on its own nights, every night re-priced to
    today's size, the next step priced on them."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="members_")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        for t, size in (("2026-11-20T01:00:00+00:00", 3.0), ("2026-12-01T03:12:00+00:00", 6.0)):
            c = {"code:ASTEST_MLB_ENABLE": "True", "code:ASTEST_MLB_SIZE_MULT": str(size),
                 "code:NIGHT_TOTAL_SIZE_MULT_CAP": "6.666666666666667", "code:ASTEST_MLB_DAILY_LOSS": "100.0"}
            with open(os.path.join(self.tmp, f"config_history_{t[:10]}.jsonl"), "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": t, "config": c}) + "\n")

    @staticmethod
    def nights(days, rew, pnl, fills=1):
        return {"by_day": {d: [rew, pnl, fills, 0] for d in days}}

    def test_calls_and_the_familys_step(self):
        hist = ii.night_size_history(self.tmp)
        self.assertEqual([x for _t, x in hist], [3.0, 6.0])
        self.assertEqual(ii.size_at(hist, ts(2026, 11, 25)), 3.0)
        self.assertEqual(ii.size_at(hist, ts(2026, 12, 5)), 6.0)
        new = [f"2026-12-0{d}" for d in range(2, 8)]                  # 6 nights at x6
        old = [f"2026-11-{d}" for d in range(25, 30)]                 # 5 nights at x3
        own = {"KXUP": self.nights(new, 40.0, 0.0), "KXLOSE": self.nights(new, 1.0, -3.0),
               "KXHOLD": self.nights(new, 1.0, 0.0), "KXTHIN": self.nights(new[:2], 50.0, 0.0),
               "KXOLD": self.nights(old, 2.0, -1.0)}
        paid = ({s: "pays now" for s in own} | {"KXNEVER": "pays now"}, None)
        nm = ii.member_sizes(set(own) | {"KXNEVER"}, 6.0, self.tmp, date(2026, 12, 8), own=own,
                             rng=random.Random(5), programs=paid)
        rs, fs = ii.size_scales(8.0, 6.0)
        self.assertEqual((nm["step"], nm["rewards_x"], nm["fills_x"]), (8.0, round(rs, 3), round(fs, 3)))
        rows = {r["series"]: r for r in nm["rows"]}
        self.assertEqual({s: r["call"] for s, r in rows.items()},
                         {"KXUP": "SIZE UP", "KXLOSE": "LOSING", "KXHOLD": "HOLD", "KXTHIN": "THIN",
                          "KXOLD": "HOLD", "KXNEVER": "THIN"})
        self.assertAlmostEqual(rows["KXUP"]["gain_night"], 40.0 * (rs - 1), delta=0.01)
        self.assertAlmostEqual(rows["KXLOSE"]["gain_night"], 1.0 * (rs - 1) - 3.0 * (fs - 1), delta=0.01)
        self.assertEqual(rows["KXLOSE"]["tax"], 3.0)
        # the x3 nights, re-priced to x6: rewards x 2^0.55, trading x 1.66
        r3, f3 = ii.size_scales(6.0, 3.0)
        self.assertEqual((rows["KXOLD"]["nights"], rows["KXOLD"]["nights_at_size"]), (5, 0))
        self.assertAlmostEqual(rows["KXOLD"]["rew_night"], 2.0 * r3, delta=0.01)
        self.assertAlmostEqual(rows["KXOLD"]["trading_night"], -1.0 * f3, delta=0.01)
        self.assertEqual(rows["KXUP"]["nights_at_size"], 6)
        self.assertEqual(nm["rows"][0]["series"], "KXUP")             # best step first, THIN last
        self.assertEqual({r["series"] for r in nm["rows"][-2:]}, {"KXTHIN", "KXNEVER"})
        fam = nm["family"]
        gains = [40.0 * (rs - 1), 1.0 * (rs - 1) - 3.0 * (fs - 1), 1.0 * (rs - 1), 2.0 * r3 * (rs - 1) - f3 * (fs - 1)]
        self.assertAlmostEqual(fam["gain_night"], sum(gains), delta=0.01)
        self.assertEqual((fam["call"], fam["p"], fam["members"], fam["thin"], fam["losing"]),
                         ("SIZE UP", 0.0, 4, 2, ["KXLOSE"]))
        self.assertAlmostEqual(fam["gain_without_losing"], sum(gains) - gains[1], delta=0.01)
        self.assertEqual((nm["cap"], nm["daily_loss"]), (6.67, 100.0))
        lines = "\n".join(ii.member_lines(nm))
        self.assertIn("SIZE UP: the step adds", lines)
        self.assertIn("SIZE UP KXUP", lines)
        self.assertIn("LOSING KXLOSE", lines)
        # a night outside the 28 days is not read; a smaller family does not clear $5
        self.assertEqual(nm["programs"], {"paid": 6, "none": 0})
        small = ii.member_sizes({"KXHOLD", "KXLOSE"}, 6.0, self.tmp, date(2026, 12, 8), own=own, programs=paid)
        self.assertEqual(small["family"]["call"], "HOLD")
        late = ii.member_sizes({"KXOLD"}, 6.0, self.tmp, date(2027, 1, 30), own=own, programs=paid)
        self.assertEqual(late["rows"][0]["nights"], 0)
        # ONLY A PAID MEMBER COUNTS (12/09): KXUP's program ended, so the family's step is HOLD
        ended = ({s: v for s, v in paid[0].items() if s != "KXUP"}, None)
        nm2 = ii.member_sizes(set(own), 6.0, self.tmp, date(2026, 12, 8), own=own, rng=random.Random(5),
                              programs=ended)
        rows2 = {r["series"]: r for r in nm2["rows"]}
        self.assertEqual((rows2["KXUP"]["call"], rows2["KXUP"]["program"]), ("NO PROGRAM", "none now"))
        self.assertEqual(nm2["rows"][-1]["series"], "KXUP")             # sorted last
        self.assertEqual((nm2["family"]["call"], nm2["family"]["members"], nm2["family"]["no_program"]),
                         ("HOLD", 3, 1))
        self.assertAlmostEqual(nm2["family"]["gain_night"], sum(gains) - gains[0], delta=0.01)
        self.assertEqual(nm2["programs"], {"paid": 4, "none": 1})
        self.assertIn("1 with no program", "\n".join(ii.member_lines(nm2)))
        # the file unreadable: unknown, every member priced, and the lines say so
        unk = ii.member_sizes(set(own), 6.0, self.tmp, date(2026, 12, 8), own=own, rng=random.Random(5),
                              programs=({}, "reward_programs.json missing"))
        self.assertEqual(unk["family"]["call"], "SIZE UP")
        self.assertIsNone(unk["rows"][0]["program"])
        self.assertIn("Programs UNKNOWN (reward_programs.json missing)", "\n".join(ii.member_lines(unk)))
        self.assertEqual(ii.member_programs({"KXUP"}, self.tmp, ts(2026, 12, 8)), ({}, "reward_programs.json missing"))
        # the step by its knob; no size, no check
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_STEP": "9"}):
            self.assertEqual(ii.member_sizes({"KXUP"}, 6.0, self.tmp, date(2026, 12, 8), own=own,
                                             programs=paid)["step"], 9.0)
        self.assertEqual(ii.member_sizes({"KXUP"}, None, self.tmp, date(2026, 12, 8), own=own)["rows"], [])
        self.assertEqual(ii.member_sizes(set(), 6.0, self.tmp, date(2026, 12, 8), own=own)["rows"], [])

    def test_member_programs_read_the_program_file(self):
        # reward_programs.json as the hourly job writes it: market ticker -> its periods
        now = ts(2026, 12, 8, 12)
        iso = lambda x: datetime.fromtimestamp(x, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec = lambda a, b: {"start": iso(a), "end": iso(b), "paid": False, "reward": 2000000,
                            "periods": [[iso(a), iso(b), False]], "period_rewards": [2000000]}
        progs = {"KXNOW-26DEC-T1": rec(now - 86400, now + 3 * 86400),
                 "KXSOON-26DEC-T1": rec(now + 6 * 3600, now + 4 * 86400),
                 "KXGONE-26DEC-T1": rec(now - 9 * 86400, now - 5 * 86400)}
        with open(os.path.join(self.tmp, "reward_programs.json"), "w", encoding="utf-8") as fh:
            json.dump(progs, fh)
        got, err = ii.member_programs({"KXNOW", "KXSOON", "KXGONE", "KXNEVER"}, self.tmp, now)
        self.assertIsNone(err)
        self.assertTrue(got["KXNOW"].startswith("pays now, to "))
        self.assertTrue(got["KXSOON"].startswith("next from "))
        self.assertIsNone(got["KXGONE"])
        self.assertIsNone(got["KXNEVER"])

    def test_the_run_configs_size(self):
        self.assertEqual(ii.night_size(self.tmp), 6.0)
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_SIZE": "4"}):
            self.assertEqual(ii.night_size(self.tmp), 4.0)
        with mock.patch.dict(os.environ, {"IMM_IDEAS_NIGHT_SIZE": "0"}):
            self.assertIsNone(ii.night_size(self.tmp))
        self.assertIsNone(ii.night_size(os.path.join(self.tmp, "nope")))
        row = {"x3": 30.0}
        self.assertIs(ii.at_size(row, ii.BLOCKS[1], 6.0), row)
        self.assertAlmostEqual(ii.at_size(row, ii.BLOCKS[0], 6.0)["x3"], 30.0 * 2 ** 0.55, places=6)


CUT_BOT = '''import os
# CUT 2026-10-03 (Jack: "yes do 1 - 4"): the KPI and food classes.
_CUT_KPI_SERIES = (
    "KXBA", "KXPM")
_CUT_FOOD_SERIES = (
    "KXSBUXSAR",
    # the rest of the class (Jack 2026-12-04: "Yes, do those")
    "KXMCDSBIGMAC")

# GAS AND DIESEL OFF (Jack 2026-11-16: "turn off gas and diesel markets from IMM").
_CUT_FUEL_PREFIXES = ("KXAAAGAS", "KXDIESEL")
# KXONIONACT CUT (Jack 2026-12-02: "why is KXONIONACT-30JAN01 quoting", then
# "Yes, take it off").
_CUT_1202_SERIES = ("KXONIONACT",)
# NATURAL GAS TOO (Jack 2026-11-16, the same evening: "Block natural gas too").
_CUT_NATGAS_PREFIXES = ("KXNATGAS",)
_CUT_FUEL_ENTRIES = (_CUT_FUEL_PREFIXES + _CUT_NATGAS_PREFIXES)
_CA_SUFFIX_CATEGORY = (("ADS", "advertising"), ("APP", "app"),
                       ("POS", "point of sale"), ("TTSARRAY", "tiktok shop"))
# CARBON ARC POINT OF SALE + APPS OFF (Jack 2026-11-08: "turn off POS +
# Apps"), after the by-data-month review.
_CA_FAMILY_BLOCK_RAW = os.environ.get("IMM_CA_FAMILY_BLOCK", "point of sale,app").strip().lower()
SERIES_BLOCKLIST_PREFIXES = tuple(
    ["KXHIGH"]
    + ["KXOWNED"]                                    # another bot
    # KXTRUEV SUNSET (Jack 2026-09-11: "block KXTRUEV going forward").
    + ["KXTRUEV"]
    # (Jack 2026-09-26: "blocklist KXMLBPLAYOFFS-26")
    + ["KXMLBPLAYOFFS-26"]
)
X = 1
'''


class TestHandCuts(unittest.TestCase):
    """THE NIGHTS FIXES (2026-12-09): the 12/08 night scan read the gas monthly minimum as "no
    dated decision", under Jack's 11/16 "turn off gas and diesel markets from IMM" -- a prefix
    cut whose commit names no series. The stop column reads the bot's hand cuts."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cuts_")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, True))
        self.bot = os.path.join(self.tmp, "incentive_mm.py")
        with open(self.bot, "w", encoding="utf-8") as fh:
            fh.write(CUT_BOT)

    def test_each_cut_with_jacks_words(self):
        cuts = ii.hand_cuts(CUT_BOT)
        got = lambda s: (lambda c: c and (c["name"], c["prefix"], c["said"], c["quote"]))(ii.hand_cut_for(s, cuts))
        self.assertEqual(got("KXBA"), ("_CUT_KPI_SERIES", False, "2026-10-03", "yes do 1 - 4"))
        self.assertIsNone(got("KXBAX"))                                 # an exact series, not a prefix
        self.assertEqual(got("KXSBUXSAR"), ("_CUT_FOOD_SERIES", False, "2026-10-03", "yes do 1 - 4"))
        self.assertEqual(got("KXMCDSBIGMAC"), ("_CUT_FOOD_SERIES", False, "2026-12-04", "Yes, do those"))
        self.assertEqual(got("KXAAAGASMINM"), ("_CUT_FUEL_PREFIXES", True, "2026-11-16",
                                               "turn off gas and diesel markets from IMM"))
        self.assertEqual(got("KXONIONACT"), ("_CUT_1202_SERIES", False, "2026-12-02", "Yes, take it off"))
        self.assertEqual(got("KXNATGASW"), ("_CUT_NATGAS_PREFIXES", True, "2026-11-16", "Block natural gas too"))
        self.assertEqual(got("KXTRUEV"), ("SERIES_BLOCKLIST_PREFIXES", True, "2026-09-11",
                                          "block KXTRUEV going forward"))
        self.assertIsNone(got("KXMLBPLAYOFFS"))                         # an event prefix takes no series
        self.assertIsNone(got("KXOWNED"))                               # no word of Jack's: not his cut
        self.assertIsNone(got("KXHIGH"))
        # the Carbon Arc family block, by the bot's suffix map: only for a series the scan calls blocked
        pos = ii.hand_cut_for("KXROGUEPOS", cuts, blocked=True)
        self.assertEqual((pos["name"], pos["suffix"], pos["said"], pos["quote"]),
                         ("CA_FAMILY_BLOCK (point of sale)", True, "2026-11-08", "turn off POS + Apps"))
        self.assertIsNone(ii.hand_cut_for("KXROGUEPOS", cuts))           # not blocked: the suffix proves nothing
        self.assertEqual(ii.hand_cut_for("KXTIKTOKAPP", cuts, blocked=True)["name"], "CA_FAMILY_BLOCK (app)")
        self.assertIsNone(ii.hand_cut_for("KXCASINOADS", cuts, blocked=True))   # advertising quotes
        self.assertIsNone(ii.hand_cut_for("KXNICOTINEARRAY", cuts, blocked=True))

    def test_stop_facts_name_the_cut_and_a_newer_commit_wins(self):
        with mock.patch.object(ii, "BOT_SRC", self.bot), \
                mock.patch.object(ii, "git_subjects", return_value=([], None)):
            facts, meta = ii.stop_facts({"KXAAAGASMINM": "blocklisted", "KXFREE": "not in allowlist"})
        f = facts["KXAAAGASMINM"]
        self.assertIn("cut by hand in the bot (_CUT_FUEL_PREFIXES prefix KXAAAGAS, incentive_mm.py:", f["line"])
        self.assertIn('Jack 2026-11-16: "turn off gas and diesel markets from IMM" (incentive_mm.py:', f["line"])
        self.assertNotIn("no dated decision", f["line"])
        self.assertEqual(f["decision"]["how"], "the bot's hand cut _CUT_FUEL_PREFIXES")
        self.assertEqual(f["cut"]["entry"], "KXAAAGAS")
        with mock.patch.object(ii, "BOT_SRC", self.bot), \
                mock.patch.object(ii, "git_subjects", return_value=([], None)):
            pos, _ = ii.stop_facts({"KXROGUEPOS": "blocklisted", "KXFREEPOS": "not in allowlist"})
        self.assertIn("cut by hand in the bot (CA_FAMILY_BLOCK (point of sale) suffix POS", pos["KXROGUEPOS"]["line"])
        self.assertIn('Jack 2026-11-08: "turn off POS + Apps"', pos["KXROGUEPOS"]["line"])
        self.assertIsNone(pos["KXFREEPOS"]["line"])
        self.assertIsNone(facts["KXFREE"]["line"])
        self.assertEqual(meta["hand_cuts"], len(ii.hand_cuts(CUT_BOT)))
        newer = [("abc1234", "2026-11-20", 'imm: gas min out (Jack 2026-11-20: "stop KXAAAGASMINM now")')]
        with mock.patch.object(ii, "BOT_SRC", self.bot), \
                mock.patch.object(ii, "git_subjects", return_value=(newer, None)):
            facts, _ = ii.stop_facts({"KXAAAGASMINM": "blocklisted"})
        self.assertEqual(facts["KXAAAGASMINM"]["decision"]["sha"], "abc1234")

    def test_the_real_bot_cuts_gas(self):
        # the live source of the rule: if the cut lists are renamed or reshaped, this says so
        cuts, err = ii.bot_hand_cuts(ii.BOT_SRC)
        self.assertIsNone(err)
        c = ii.hand_cut_for("KXAAAGASMINM", cuts)
        self.assertEqual((c["said"], c["prefix"]), ("2026-11-16", True))
        self.assertIn("gas", c["quote"])
        self.assertGreater(len(cuts), 50)
        p = ii.hand_cut_for("KXROGUEPOS", cuts, blocked=True)
        self.assertEqual((p["said"], p["entry"]), ("2026-11-08", "POS"))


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
