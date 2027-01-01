"""Tests for imm_tox_ab_report.py (the toxic-fill live A/Bs' score) and its
7am card (imm_live_tests.tox_card / tox_cards). Temp folders only.
Run: python -m unittest test_imm_tox_ab_report"""
import json
import os
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs
imm_test_sandbox.install()
import imm_tox_ab_report as rep  # noqa: E402
import imm_live_tests as lt  # noqa: E402

DAY = date(2026, 12, 16)
T0 = datetime(2026, 12, 16, tzinfo=timezone.utc).timestamp()
A = "KXOPENAIVSPEND-26DEC31-T5"
B = "KXHIGHNY-26DEC16-B40"
SP, SH = "tox-pause-2026-12-15", "tox-halve-2026-12-15"
K = 1.0 - 0.5 ** 0.55          # the halving's reward cut


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def key_for(prefix, salt, treated):
    """A unit key whose draw lands in the arm wanted at frac 0.5."""
    for i in range(1000):
        k = f"{prefix}{i}"
        if (rep.draw_of(k, salt) < 0.5) == treated:
            return k
    raise AssertionError("no key")


def jl(d, name, rows):
    with open(os.path.join(d, name), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def fill(ts, t, side, px, ct, fid, **kw):
    r = {"ts": int(ts), "fill_id": fid, "ticker": t, "count": float(ct), "is_taker": False,
         "is_pad": False, "our_book_side": side, "our_price_cents": px,
         "side": "yes" if side == "bid" else "no", "action": "buy"}
    r.update(kw)
    return r


def popen(hkey, t, side, fts, arm, frac=0.5, **kw):
    r = {"ab": "pause", "ev": "open", "ts": fts + 5, "fill_ts": fts, "window_at": fts + 60,
         "until": fts + 3660, "ticker": t, "event": t.rsplit("-", 1)[0], "family": "AI & tech",
         "side": side, "arm": arm, "u": round(rep.draw_of(hkey, SP), 8), "frac": frac, "mode": "ab",
         "hkey": hkey, "salt": SP, "held": "", "est_day": 8.64, "pool_day": 50.0}
    r.update(kw)
    return r


def hopen(hkey, t, side, ts, arm, **kw):
    r = {"ab": "halve", "ev": "open", "ts": ts, "ticker": t, "event": t.rsplit("-", 1)[0],
         "family": "Weather & quakes", "side": side, "arm": arm, "u": round(rep.draw_of(hkey, SH), 8),
         "frac": 0.5, "mode": "ab", "hkey": hkey, "salt": SH, "held": "", "est_day": 8.64,
         "pool_day": 50.0}
    r.update(kw)
    return r


def make_fixture(d):
    """One UTC day (12/16): two pause units (one each arm), two halving
    episodes (one each arm), a unit in mode on, and their fills and marks.
    Returns the unit keys."""
    kp1 = key_for(f"{A}|bid|tp", SP, True)
    kp2 = key_for(f"{B}|ask|tc", SP, False)
    kh1 = key_for(f"{A}|ask|", SH, True)
    kh2 = key_for(f"{B}|bid|", SH, False)
    tox = [
        {"ab": "boot", "ts": T0 + 1.0, "pause": "ab", "halve": "ab", "frac": 0.5},
        # P1 PAUSE: A bid, filled at +1000; dark from its pull at +1070 to its close at +4670
        popen(kp1, A, "bid", T0 + 1000, "pause"),
        {"ab": "pause", "ev": "close", "ts": T0 + 4670, "hkey": kp1, "reason": "end",
         "pull_ts": T0 + 1070, "rate_usd": 0.05, "rate_s": 3600.0},
        # P2 CONTROL: B ask, filled at +3000, window +3060 .. +6660
        popen(kp2, B, "ask", T0 + 3000, "control", family="Weather & quakes"),
        {"ab": "pause", "ev": "close", "ts": T0 + 6670, "hkey": kp2, "reason": "end",
         "pull_ts": None, "rate_usd": 0.2, "rate_s": 3600.0},
        # a unit in mode on: outside the A/B
        dict(popen("ON|bid|x", A, "bid", T0 + 50000, "pause"), mode="on", u=None),
        # H1 HALVE: A ask, +10000 .. close +10900, cut from +10030
        hopen(kh1, A, "ask", T0 + 10000, "halve"),
        {"ab": "halve", "ev": "close", "ts": T0 + 10900, "hkey": kh1, "reason": "end",
         "cut_at": T0 + 10030, "rate_usd": 0.01, "rate_s": 900.0},
        # H2 CONTROL: B bid, +20000, no close: the boot at +21000 ends it
        hopen(kh2, B, "bid", T0 + 20000, "control"),
        {"ab": "boot", "ts": T0 + 21000, "pause": "ab", "halve": "ab", "frac": 0.5},
    ]
    jl(d, "tox_ab_2026-12-16.jsonl", tox)
    fills = [
        fill(T0 + 1000, A, "bid", 40, 10, "f0"),                      # P1's own fill: before its window
        fill(T0 + 4000, B, "ask", 60, 10, "f2"),                      # P2, in its window
        fill(T0 + 4000, B, "ask", 60, 10, "f2"),                      # the same fill twice: once
        fill(T0 + 4100, B, "ask", 60, 99, "taker", is_taker=True),   # a taker fill: not ours to score
        fill(T0 + 4200, B, "ask", 99, 99, "pad", is_pad=True),       # a pad: not in the test
        fill(T0 + 7000, B, "ask", 60, 10, "f3"),                      # P2, the 30 min after
        fill(T0 + 10500, A, "ask", 55, 4, "f4"),                      # H1, in its episode
        fill(T0 + 11000, A, "ask", 55, 2, "f5"),                      # H1, 30 min after (read only)
        fill(T0 + 20500, B, "bid", 30, 10, "f6"),                     # H2, in its episode
    ]
    jl(d, "fills_2026-12-16.jsonl", fills)
    marks = [
        (T0 + 4300, B, 70), (T0 + 5800, B, 65), (T0 + 7300, B, 60), (T0 + 8800, B, 60),
        (T0 + 10800, A, 57),                       # f4 5 min: 57
        (T0 + 11300, A, 54),                       # f5 5 min: 54
        (T0 + 13300, A, 50),                       # f4 30 min due +12300: 1000 s late, past its 900 s
        (T0 + 18400, B, 50),                       # f2 4 h
        (T0 + 20800, B, 31), (T0 + 21400, B, 62),  # f6 5 min; f3 4 h
        (T0 + 22300, B, 29),                       # f6 30 min
        (T0 + 24900, A, 50),                       # f4 4 h
        (T0 + 25400, A, 55),                       # f5 4 h
        (T0 + 34900, B, 35),                       # f6 4 h
    ]
    jl(d, "marks_2026-12-16.jsonl",
       [{"ts": _iso(ts), "ticker": t, "pos": 0.0, "mark_cents": m, "run_id": "x"}
        for ts, t, m in sorted(marks)])
    return kp1, kp2, kh1, kh2


class _Dir(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)


class TestUnits(_Dir):
    def test_spans_extensions_off_and_the_next_day(self):
        lines = [
            popen("p1", A, "bid", T0 + 100, "pause"),
            {"ab": "pause", "ev": "extend", "hkey": "p1", "until": T0 + 3800},   # a lead-in fill
            {"ab": "pause", "ev": "extend", "hkey": "p1", "until": T0 + 3700},   # never shortens
            {"ab": "pause", "ev": "close", "ts": T0 + 3810, "hkey": "p1", "reason": "end"},
            popen("p2", A, "ask", T0 + 100, "control"),
            {"ab": "pause", "ev": "close", "ts": T0 + 500, "hkey": "p2", "reason": "off"},
            popen("p3", B, "ask", T0 + 86000, "pause"),                     # its close is tomorrow's
            {"ab": "pause", "ev": "close", "ts": T0 + 89700, "hkey": "p3", "reason": "end"},
            popen("old", B, "bid", T0 - 100, "pause"),                     # yesterday's unit
            hopen("h1", A, "bid", T0 + 1000, "halve"),
            hopen("h2", A, "ask", T0 + 2000, "halve"),                     # no close, no boot after
            {"ab": "boot", "ts": T0 + 500},                                # before h1/h2: ends neither
        ]
        u = rep.units_of(lines, DAY)
        p = {x["key"]: x for x in u["pause"]}
        self.assertEqual(sorted(p), ["p1", "p2", "p3"])
        self.assertEqual((p["p1"]["a"], p["p1"]["end"], p["p1"]["span_end"]),
                         (T0 + 160, T0 + 3800, T0 + 3800 + 1800))
        self.assertEqual(p["p2"]["end"], T0 + 500)                         # switched off early
        self.assertEqual(p["p3"]["close"]["ts"], T0 + 89700)
        h = {x["key"]: x for x in u["halve"]}
        self.assertEqual((h["h1"]["a"], h["h1"]["end"]), (T0 + 1000, T0 + 1000 + rep.HALVE_MAX_S))
        self.assertEqual(h["h2"]["span_end"], h["h2"]["end"])

    def test_a_pause_span_is_not_cut_at_the_next_window(self):
        """The first fill after a window opens the next one: a cut there would
        leave every 30 min after empty."""
        lines = [popen("p1", A, "bid", T0 + 100, "pause"),
                 popen("p2", A, "bid", T0 + 3800, "control")]
        p = {x["key"]: x for x in rep.units_of(lines, DAY)["pause"]}
        self.assertEqual(p["p1"]["span_end"], T0 + 100 + 3660 + 1800)
        self.assertGreater(p["p1"]["span_end"], p["p2"]["t0"])


class TestMarkouts(_Dir):
    def test_the_sign_the_window_and_the_next_day(self):
        jl(self.d, "marks_2026-12-16.jsonl", [
            {"ts": _iso(T0 + 400), "ticker": A, "mark_cents": None},   # no mark: not a read
            {"ts": _iso(T0 + 401), "ticker": A, "mark_cents": 45.5},
            {"ts": _iso(T0 + 2000), "ticker": A + "X", "mark_cents": 1}])   # another market
        jl(self.d, "marks_2026-12-17.jsonl", [
            {"ts": _iso(T0 + 86400 + 100), "ticker": A, "mark_cents": 30}])
        fills = {(A, "bid"): [(T0 + 100, "b", 40.0, 10.0)],
                 (A, "ask"): [(T0 + 72000, "s", 40.0, 10.0)]}
        m = rep.markouts(self.d, fills, [DAY, DAY + timedelta(days=1)])
        self.assertAlmostEqual(m["b"][0], 0.55)          # (45.5 - 40) x 10 / 100
        self.assertEqual(m["b"][1:], [None, None])       # nothing at 30 min or 4 h
        self.assertEqual(m["s"][:2], [None, None])
        self.assertAlmostEqual(m["s"][2], 1.0)           # an ask: -(30 - 40) x 10 / 100, the next day

    def test_a_mark_past_the_window_is_none(self):
        jl(self.d, "marks_2026-12-16.jsonl", [{"ts": _iso(T0 + 100 + 300 + 601), "ticker": A,
                                               "mark_cents": 50}])
        m = rep.markouts(self.d, {(A, "bid"): [(T0 + 100, "b", 40.0, 1.0)]}, [DAY])
        self.assertEqual(m["b"], [None, None, None])


class TestDay(_Dir):
    def test_the_fixture_day(self):
        make_fixture(self.d)
        ag = rep.day_agg(self.d, DAY)
        p, h = ag["pause"], ag["halve"]
        model_p = 8.64 / 2 * 3600 / 86400                  # P1 dark +1070 .. +4670
        self.assertEqual((p["T"]["n"], p["C"]["n"], p["other"], p["bad_draws"]), (1, 1, 1, 0))
        self.assertAlmostEqual(p["T"]["model"], model_p)
        self.assertAlmostEqual(p["T"]["forgone"], model_p * 1.25)
        self.assertEqual([round(x, 6) for x in p["T"]["v"]], [round(-model_p * 1.25, 6)] * 3)
        # P2: f2 (ask 60) 5m 70 / 30m 65 / 4h 50 -> -1.0 / -0.5 / +1.0; f3 0 / 0 / -0.2
        self.assertEqual([round(x, 6) for x in p["C"]["v"]], [-1.0, -0.5, 0.8])
        self.assertEqual((p["C"]["fills"], p["C"]["ct"], p["C"]["post_fills"]), (2, 20.0, 1))
        self.assertEqual([round(x, 6) for x in p["C"]["post"]], [0.0, 0.0, -0.2])
        self.assertEqual((p["C"]["forgone"], p["C"]["rate"], p["T"]["rate"]), (0.0, 0.2, 0.05))
        # H1: f4 (ask 55 x4) 5m 57 -> -0.08, 30m none, 4h 50 -> +0.2; cut +10030 .. +10900
        model_h = 8.64 / 2 * K * 870 / 86400
        self.assertAlmostEqual(h["T"]["model"], model_h)
        self.assertEqual([round(x, 6) for x in h["T"]["v"]],
                         [round(-0.08 - 1.25 * model_h, 6), round(-1.25 * model_h, 6),
                          round(0.2 - 1.25 * model_h, 6)])
        self.assertEqual(h["T"]["unm"], [0, 1, 0])
        # f5 (ask 55 x2): 5m 54 -> +0.02, 30m 50 at +13300 (due +12800) -> +0.1, 4h 55 -> 0
        self.assertEqual((h["T"]["post_fills"], [round(x, 6) for x in h["T"]["post"]]),
                         (1, [0.02, 0.1, 0.0]))                              # read only
        # H2: f6 (bid 30 x10) 31 / 29 / 35; ended by the boot at +21000
        self.assertEqual([round(x, 6) for x in h["C"]["v"]], [0.1, -0.1, 0.5])
        self.assertEqual(h["C"]["no_close"], 1)
        self.assertEqual(sorted(p["fams"]), ["AI & tech", "Weather & quakes"])

    def test_a_draw_that_does_not_recompute_is_counted(self):
        kp1, *_ = make_fixture(self.d)
        path = os.path.join(self.d, "tox_ab_2026-12-16.jsonl")
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        for r in rows:
            if r.get("hkey") == kp1 and r.get("ev") == "open":
                r["arm"] = "control"                   # a treated draw logged as a control
        jl(self.d, "tox_ab_2026-12-16.jsonl", rows)
        self.assertEqual(rep.day_agg(self.d, DAY)["pause"]["bad_draws"], 1)

    def test_no_units_reads_no_logs(self):
        with mock.patch.object(rep, "load_fills", side_effect=AssertionError("read")):
            ag = rep.day_agg(self.d, DAY)
        self.assertEqual(ag["pause"]["T"]["n"], 0)


class TestScore(_Dir):
    def test_the_effect_the_shortfall_and_the_record(self):
        make_fixture(self.d)
        sc = rep.build(self.d, rep.START, DAY, now_ts=T0 + 2 * 86400)
        p = sc["pause"]
        model_p = 8.64 / 2 * 3600 / 86400 * 1.25
        # 2 units in 1 day: (mean treated - mean control) x 2
        self.assertAlmostEqual(p["eff"]["4h"], (-model_p - 0.8) * 2)
        self.assertAlmostEqual(p["eff"]["5m"], (-model_p + 1.0) * 2)
        self.assertAlmostEqual(p["short"], -model_p - 0.8)
        self.assertEqual((p["first"], p["n_days"], p["verdict"]), (DAY, 1, "RUNNING"))
        # the reward given up, measured: control 0.2 - treated 0.05, over the model
        self.assertAlmostEqual(p["ratio"], 0.15 / (model_p / 1.25))
        self.assertEqual(p["daily"][0]["T"], 1)
        self.assertIn("day 1 of 28", rep.record_of(p))
        self.assertEqual(sc["halve"]["min_days"], 42)

    def test_days_with_no_unit_count(self):
        """A quiet day is a day: the effect is a day's, and the bootstrap draws it."""
        make_fixture(self.d)
        sc = rep.build(self.d, rep.START, DAY + timedelta(days=1), now_ts=T0 + 9 * 86400)
        self.assertEqual(sc["pause"]["n_days"], 2)
        self.assertAlmostEqual(sc["pause"]["eff"]["4h"], (-8.64 / 2 * 3600 / 86400 * 1.25 - 0.8))

    def test_nothing_yet(self):
        sc = rep.build(self.d, rep.START, DAY)
        self.assertIsNone(sc["pause"]["first"])
        self.assertEqual(rep.review_rows(self.d, DAY), [])
        self.assertEqual(rep.record_of(sc["halve"]), "no units yet")


class TestVerdict(unittest.TestCase):
    E = {"5m": 1.0, "30m": 1.0, "4h": 5.0}
    CI = {"5m": (0.1, 2.0), "30m": (0.1, 2.0), "4h": (1.0, 9.0)}

    def test_the_rules(self):
        v = rep.verdict_of
        self.assertEqual(v("pause", self.E, self.CI, -150.01, None, 3), "STOP")
        self.assertEqual(v("pause", self.E, self.CI, -150.0, None, 3), "RUNNING")
        self.assertEqual(v("pause", self.E, self.CI, 0.0, (1.26, 2.0), 7), "STOP")
        self.assertEqual(v("pause", self.E, self.CI, 0.0, (1.26, 2.0), 6), "RUNNING")   # 7 days first
        self.assertEqual(v("pause", self.E, self.CI, 0.0, (1.2, 2.0), 28), "GO")
        harm = {"5m": (0, 0), "30m": (0, 0), "4h": (-9.0, -0.1)}
        self.assertEqual(v("halve", {"5m": 0, "30m": 0, "4h": -3.0}, harm, 0.0, None, 21), "STOP")
        self.assertEqual(v("halve", {"5m": 0, "30m": 0, "4h": -3.0}, harm, 0.0, None, 20), "RUNNING")
        self.assertEqual(v("pause", self.E, self.CI, 0.0, None, 27), "RUNNING")       # no early GO
        self.assertEqual(v("halve", self.E, self.CI, 0.0, None, 41), "RUNNING")
        self.assertEqual(v("halve", self.E, self.CI, 0.0, None, 42), "GO")
        self.assertEqual(v("pause", dict(self.E, **{"30m": -0.1}), self.CI, 0.0, None, 28),
                         "INCONCLUSIVE")
        wide = dict(self.CI, **{"4h": (-1.0, 9.0)})
        self.assertEqual(v("pause", self.E, wide, 0.0, None, 28), "INCONCLUSIVE")
        self.assertEqual(v("pause", dict(self.E, **{"4h": 0.0}), wide, 0.0, None, 28), "NO-GO")


class TestCache(_Dir):
    def test_a_final_day_is_cached_and_read_back(self):
        make_fixture(self.d)
        before = rep.day_aggs(self.d, [DAY], now_ts=T0 + 86400 + 3600)     # not final yet
        self.assertFalse(os.path.exists(os.path.join(self.d, rep.CACHE_NAME)))
        rep.day_aggs(self.d, [DAY], now_ts=T0 + 86400 + rep.FINAL_AFTER_S)
        with mock.patch.object(rep, "day_agg", side_effect=AssertionError("re-read")):
            got = rep.day_aggs(self.d, [DAY], now_ts=T0 + 9 * 86400)
        self.assertEqual(json.loads(json.dumps(before)), got)

    def test_new_params_drop_the_cache(self):
        make_fixture(self.d)
        rep.day_aggs(self.d, [DAY], now_ts=T0 + 9 * 86400)
        with mock.patch.object(rep, "PARAMS", dict(rep.PARAMS, post_s=600.0)):
            self.assertEqual(rep._cache_load(self.d), {})


class TestEnded(_Dir):
    """Jack 2027-01-01: "End the toxic fill pause AB and Book-move halving AB test and turn both on
    100%": the coin flip's last day is scored, nothing after it, and no report shows a test."""
    def test_the_last_coin_flip_day(self):
        self.assertEqual(rep.ENDED, date(2027, 1, 1))

    def test_a_score_stops_at_the_last_coin_flip_day_and_gives_no_verdict(self):
        make_fixture(self.d)
        now = T0 + 9 * 86400
        with mock.patch.object(rep, "ENDED", DAY):
            on, later = (rep.build(self.d, rep.START, DAY + timedelta(days=n), now_ts=now) for n in (0, 5))
            self.assertEqual([on[t]["verdict"] for t in rep.TESTS], ["ENDED", "ENDED"])
            self.assertEqual([later[t]["n_days"] for t in rep.TESTS], [1, 1])
            self.assertEqual(later["pause"]["eff"], on["pause"]["eff"])
            before = rep.build(self.d, rep.START, DAY - timedelta(days=1), now_ts=now)
        self.assertEqual(rep.build(self.d, rep.START, DAY, now_ts=now)["pause"]["verdict"], "RUNNING")
        self.assertIsNone(before["pause"]["first"])

    def test_the_report_says_who_ended_it(self):
        make_fixture(self.d)
        with mock.patch.object(rep, "ENDED", DAY), mock.patch("sys.stdout"):
            self.assertEqual(rep.main(["--dir", self.d, "--until", (DAY + timedelta(days=3)).isoformat()]), 0)
        md = next(n for n in os.listdir(self.d) if n.startswith("tox_ab_report_") and n.endswith(".md"))
        with open(os.path.join(self.d, md), encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("Jack ended it 2027-01-01", txt)
        self.assertIn("tox_pause_off.txt", txt)
        self.assertNotIn("{t}", txt)

    def test_no_review_row_and_no_card_from_that_day(self):
        make_fixture(self.d)
        with mock.patch.object(rep, "ENDED", DAY + timedelta(days=1)):
            self.assertEqual(len(rep.review_rows(self.d, DAY)), 2)
            self.assertEqual(rep.review_rows(self.d, DAY + timedelta(days=1)), [])
            self.assertEqual(len(lt.tox_cards(self.d, TestCard.NOW)), 2)
            with mock.patch.object(lt.tox_ab, "build", side_effect=AssertionError("scored")):
                self.assertEqual(lt.tox_cards(self.d, TestCard.NOW + timedelta(days=1)), [])


class TestReviewAndReport(_Dir):
    def test_review_rows(self):
        make_fixture(self.d)
        rows = rep.review_rows(self.d, DAY)
        self.assertEqual([r["key"] for r in rows], ["tox-pause", "tox-halve"])
        r = rows[0]
        self.assertEqual((r["kind"], r["status"], r["since_from"], r["days_left"]),
                         ("ab", "RUNNING", "2026-12-16", 27))
        self.assertIn("treating all would add", r["record"])
        self.assertIn("STOP:", r["stop_rule"])
        self.assertTrue(all(r["book_wide"] for r in rows))   # the digest's size gate: on no one line
        self.assertEqual(json.loads(json.dumps(rows))[0]["key"], "tox-pause")

    def test_main_writes_the_report(self):
        make_fixture(self.d)
        with mock.patch("sys.stdout"):
            self.assertEqual(rep.main(["--dir", self.d, "--until", DAY.isoformat()]), 0)
        md = [n for n in os.listdir(self.d) if n.startswith("tox_ab_report_") and n.endswith(".md")]
        self.assertEqual(len(md), 1)
        with open(os.path.join(self.d, md[0]), encoding="utf-8") as f:
            txt = f.read()
        self.assertIn("## Toxic-fill pause A/B", txt)
        self.assertIn("## Book-move halving A/B", txt)
        self.assertIn("0 draw(s) do not recompute", txt)
        self.assertIn("NOT in the value", txt)


class TestCard(_Dir):
    NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)

    def test_the_cards(self):
        make_fixture(self.d)
        cards = lt.tox_cards(self.d, self.NOW)
        self.assertEqual([c["name"] for c in cards], ["Toxic-fill pause A/B", "Book-move halving A/B"])
        c = cards[0]
        self.assertEqual((c["status"], c["day"], c["of"], c["ends"]),
                         ("RUNNING", 1, 28, DAY + timedelta(days=27)))
        self.assertEqual([f["label"] for f in c["facts"]],
                         ["Yesterday", "So far", "30 min check", "Reward given up"])
        self.assertIn("1 paused, 1 controls so far", c["what"])
        self.assertIn("The read is day 28", c["next"])
        self.assertIn("day 1 of 28", "\n".join(lt.text_lines(cards)))
        self.assertIn("Book-move halving A/B", lt.html(cards))

    def test_no_file_no_score(self):
        with mock.patch.object(lt.tox_ab, "build", side_effect=AssertionError("scored")):
            self.assertEqual(lt.tox_cards(self.d, self.NOW), [])

    def test_quiet_a_week_no_card(self):
        make_fixture(self.d)
        sc = rep.build(self.d, rep.START, DAY + timedelta(days=8), now_ts=T0 + 20 * 86400)
        self.assertEqual([lt.tox_card(sc[t]) for t in rep.TESTS], [None, None])

    def test_the_next_line_by_verdict(self):
        make_fixture(self.d)
        sc = rep.build(self.d, rep.START, DAY, now_ts=T0 + 2 * 86400)
        for v, want in (("STOP", "tox_pause_off.txt"), ("GO", "IMM_TOX_PAUSE=on"),
                        ("NO-GO", "Off (tox_pause_off.txt)"), ("INCONCLUSIVE", "run on, or")):
            self.assertIn(want, lt.tox_card(dict(sc["pause"], verdict=v))["next"])
        self.assertIn("to day 56 at most", lt.tox_card(dict(sc["halve"], verdict="INCONCLUSIVE"))["next"])

    def test_a_failure_is_one_error_card(self):
        with mock.patch.object(lt, "tox_cards", side_effect=RuntimeError("x")), \
                mock.patch.object(lt.imm_quote_trials, "cards", return_value=([], None)), \
                mock.patch.object(lt, "size_card", return_value=None), \
                mock.patch.object(lt, "tape_card", return_value=None):
            cards = lt.collect(self.d, self.NOW)
        self.assertEqual(cards, [{"name": "Toxic-fill A/Bs", "error": "RuntimeError: x"}])


if __name__ == "__main__":
    unittest.main()
