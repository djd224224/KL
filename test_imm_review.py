"""Tests for imm_review.py and send_imm_review.py -- the IMM daily review's
deterministic half. Every test builds a synthetic run-logs tree in a temp dir
(configure() points the module there); nothing reads or writes the live tree,
calls Kalshi, PowerShell or git, or sends mail."""

import contextlib
import io
import json
import math
import os
import pickle
import shutil
import tempfile
import time
import unittest
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs: its imports reach incentive_mm (2026-12-01)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import imm_review as rv
import send_imm_review as sr

DAY = date(2026, 11, 24)
_REAL_BOMB_RERUN = rv._bomb_rerun_run          # Base replaces it: it clones the repo and starts test runs


class LiveRead(BaseException):
    """A Kalshi read from a test. A BaseException, so no `except Exception` in
    the review can swallow it: the test errors instead."""


def _ts(day: date, hh=12, mm=0) -> float:
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=rv.ET).timestamp()


def _row(**kw):
    v = {k: 0 for k in rv.DAY_FIELDS}
    v["settled"] = 0
    fx = kw.pop("fx", None)
    v.update(kw)
    v["fx"] = fx if fx is not None else 0
    return [v[k] for k in rv.DAY_FIELDS]


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.status = os.path.join(self.root, "run-logs", "incentive-mm")
        self.review = os.path.join(self.status, "daily_review")
        os.makedirs(os.path.join(self.status, "dashboard", "cache", "day_archive"))
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)
        # the ideas section reads the public tape: never from a test (11/27, a
        # collect here once fetched 14 live tapes before the dirs were passed in)
        import imm_ideas
        for p in (mock.patch.object(imm_ideas, "fetch_tape", side_effect=AssertionError("no tape reads in tests")),
                  # ... nor the stop labels' git log and bot source (R-261127-06)
                  mock.patch.object(imm_ideas, "git_subjects", return_value=([], None)),
                  mock.patch.object(imm_ideas, "BOT_SRC", os.path.join(self.root, "no_bot_here.py"))):
            p.start()
            self.addCleanup(p.stop)
        # the day's email (section 6c) reads Jack's inbox: never from a test (2026-12-06). Every
        # collect here runs with it off and its fetch replaced; EmailTests pass their own rows.
        for p in (mock.patch.dict(os.environ, {"IMM_REVIEW_EMAIL": "0"}),
                  mock.patch.object(rv, "imap_fetch", side_effect=AssertionError("no inbox reads in tests"))):
            p.start()
            self.addCleanup(p.stop)
        # the per-contract scoreboard reads the account's fills from Kalshi (R-261207-14): never
        # from a test. Every collect here runs with the account part off and Kalshi replaced;
        # PerContractTests turn it on with their own reader.
        for p in (mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT_ACCOUNT": "0"}),
                  mock.patch.object(rv, "_kalshi_get", side_effect=LiveRead("no Kalshi reads in tests"))):
            p.start()
            self.addCleanup(p.stop)
        # the re-run of the clock sweep's red modules clones the repo and starts test processes
        # (R-261214-05): never from a test. TestClockSweepFlags pass their own result.
        p = mock.patch.object(rv, "_bomb_rerun_run", side_effect=AssertionError("no test re-runs in tests"))
        p.start()
        self.addCleanup(p.stop)
        self._fam = (rv._FAM_FN, dict(rv._FAM_CACHE), rv._META)
        rv._FAM_CACHE.clear()
        rv._FAM_FN = lambda s: (("Fam " + s[:4]), s)
        rv._META = {}

    def tearDown(self):
        rv._FAM_FN, cache, rv._META = self._fam
        rv._FAM_CACHE.clear()
        rv._FAM_CACHE.update(cache)
        rv.configure()
        shutil.rmtree(self.root, ignore_errors=True)

    # helpers
    def archive(self, day: date, rows: dict, ok=True):
        s, e = rv.et_bounds(day)
        blob = {"v": 1, "s": s, "e": e, "ok": ok, "f": list(rv.DAY_FIELDS), "fx": list(rv.FX_KEYS),
                "m": rows}
        with open(os.path.join(rv.ARCHIVE_DIR, day.isoformat() + ".json"), "w") as fh:
            json.dump(blob, fh)

    def write(self, rel, text, mode="w"):
        p = os.path.join(self.status, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, mode, encoding="utf-8") as fh:
            fh.write(text)
        return p

    def jsonl(self, rel, rows):
        return self.write(rel, "".join(json.dumps(r) + "\n" for r in rows))


class ScorecardTests(Base):
    def setUp(self):
        super().setUp()
        # three days: net 100, -50, 30
        self.archive(DAY - timedelta(days=2), {"KXAAA-1-T1": _row(rew=120, pnl=-20, rest=1000)})
        self.archive(DAY - timedelta(days=1), {"KXAAA-1-T1": _row(rew=10, pnl=-60, rest=1000)})
        self.archive(DAY, {"KXAAA-1-T1": _row(rew=50, pnl=-10, fills=2, cts=40, rest=2000,
                                              fx=[1, 40, -2, 40, -4, 40, -6, 40]),
                           "KXBBB-2-T5": _row(rew=0, pnl=-10, pos1=-5)})
        self.write("dashboard/imm_dashboard_summary.json", json.dumps(
            {"generated": 1.0, "days": [{"d": DAY.isoformat(), "rew": 50.0, "pnl": -20.0}],
             "windows": {"today": {"rew": 5, "pnl": -1, "fills": 1}}}))
        self.write("reward_credits.csv", "credit_date,event_ticker,amount,kind\n"
                                         "2026-11-18,X-1,2.00,Liquidity\n2026-11-15,X-2,3.00,Liquidity\n"
                                         "2026-03-21,X-3,0.31,Volume\n")

    def test_day_totals_and_windows(self):
        sc = rv.sec_scorecard(DAY)
        d = sc["day_totals"]
        self.assertAlmostEqual(d["rew"], 50)
        self.assertAlmostEqual(d["pnl"], -20)
        self.assertAlmostEqual(d["net"], 30)
        self.assertEqual(d["markets"], 2)
        self.assertEqual(d["markets_rew"], 1)
        self.assertAlmostEqual(d["inv_cts"], 5)
        w = sc["7d"]
        self.assertEqual(w["n"], 3)
        self.assertAlmostEqual(w["mean"], round(80 / 3, 2))
        self.assertAlmostEqual(w["max_dd"], -50.0)
        self.assertEqual(w["worst"], -50.0)
        self.assertEqual(w["green"], 2)
        sd = math.sqrt(sum((x - 80 / 3) ** 2 for x in (100, -50, 30)) / 3)
        self.assertAlmostEqual(w["sharpe"], round((80 / 3) / sd * math.sqrt(365), 2))
        self.assertAlmostEqual(w["tax"], round(100 / 180, 3))   # trading -100 against rewards 180
        self.assertEqual(sc["dash_check"]["diff_rew"], 0.0)
        self.assertEqual(sc["dash_check"]["diff_pnl"], 0.0)
        self.assertEqual(sc["credits"]["through"], "2026-11-18")
        self.assertEqual(sc["credits"]["age_days"], 7)
        self.assertAlmostEqual(sc["credits"]["last7_credited"], 5.0)

    def _summary(self, mids):
        days = [{"d": (DAY - timedelta(days=i)).isoformat(), "rew": 0.0, "pnl": p, "pnl_mid": m}
                for i, (p, m) in enumerate(zip((-20.0, -60.0, -20.0), mids))]
        self.write("dashboard/imm_dashboard_summary.json", json.dumps({
            "generated": 1.0, "generated_et": "x", "days": days,
            "windows": {"today": {"rew": 5, "pnl": -1, "pnl_mid": None if mids[0] is None else 2.5, "fills": 1}}}))

    def test_the_day_at_the_middle_of_the_book(self):
        """Jack 2027-01-01: "Do 2". The last trade stays the basis."""
        self._summary((30.0, -55.0, -20.0))
        sc = rv.sec_scorecard(DAY)
        self.assertEqual((sc["day_totals"]["pnl"], sc["mid_gap"], sc["7d"]["mid_gap_mean"]), (-20.0, 50.0, 18.33))
        out = []
        rv._ev_scorecard({"day": DAY.isoformat(), "scorecard": sc}, out.append)
        page = "\n".join(out)
        self.assertIn("| Net | +$30.00 | +$26.67 |", page)
        self.assertIn("| Trading at the middle of the book | +$30.00 | -$15.00 |", page)
        self.assertIn("| Net at the middle of the book | +$80.00 | +$45.00 |", page)
        self.assertIn("trading -$1.00 (+$2.50 at the middle of the book), fills 1", page)
        row = next(x for x in out if x.startswith(f"| {DAY.isoformat()} |"))
        self.assertTrue(row.endswith(" +$80.00 |"), row)
        # a past day whose marks are not read yet: that day n/a, no 7-day figure
        self._summary((30.0, None, -20.0))
        sc = rv.sec_scorecard(DAY)
        self.assertNotIn("mid_gap_mean", sc["7d"])
        out = []
        rv._ev_scorecard({"day": DAY.isoformat(), "scorecard": sc}, out.append)
        self.assertIn("| Net at the middle of the book | +$80.00 | n/a |", "\n".join(out))
        self.assertTrue(next(x for x in out if x.startswith(f"| {(DAY - timedelta(days=1)).isoformat()} |"))
                        .endswith(" n/a |"))
        # none at all: the tables as they were
        self._summary((None, None, None))
        out = []
        rv._ev_scorecard({"day": DAY.isoformat(), "scorecard": rv.sec_scorecard(DAY)}, out.append)
        self.assertNotIn("middle", "\n".join(out))

    def test_paid_against_estimated_names_the_series_far_apart(self):
        ser = {"KXLOW": (900.0, 1000.0), "KXHIGH": (90.0, 6.0), "KXNEAR": (980.0, 1000.0),
               "KXSMALL": (1.0, 15.0), "KXBIG": (1030.0, 1000.0)}
        self.write("reward_calibration.json", json.dumps({
            "realization_factor": 1.02, "ledger_through": "2026-11-18", "recent": {
                "from": "2026-10-22", "to": "2026-11-18", "days": 28, "paid": 3001.0, "est": 3021.0,
                "ratio": 0.9934,
                "series": {k: {"paid": p, "est": e, "n_paid": 1, "n_est": 1} for k, (p, e) in ser.items()}}}))
        sc = rv.sec_scorecard(DAY)
        less, more = rv.paid_gaps(sc["calibration"]["recent"])
        self.assertEqual([r[0] for r in less], ["KXLOW"])       # KXNEAR is 2% off, KXSMALL $14
        self.assertEqual([r[0] for r in more], ["KXHIGH"])      # KXBIG is 3% over
        out = []
        rv._ev_scorecard({"day": DAY.isoformat(), "scorecard": sc}, out.append)
        line = next(x for x in out if x.startswith("Paid [M] against"))
        self.assertIn("$3,001.00 / $3,021.00 = 0.993", line)
        self.assertIn("ran high: KXLOW $900.00 / $1,000.00.", line)
        self.assertIn("more than estimated: KXHIGH $90.00 / $6.00 ", line)

    def test_a_calibration_from_before_the_daily_pull_adds_no_line(self):
        self.write("reward_calibration.json", json.dumps({"realization_factor": 1.02}))
        out = []
        rv._ev_scorecard({"day": DAY.isoformat(), "scorecard": rv.sec_scorecard(DAY)}, out.append)
        self.assertFalse([x for x in out if x.startswith("Paid [M] against")])

    def test_not_ok_days_are_left_out_of_windows(self):
        self.archive(DAY - timedelta(days=3), {"KXAAA-1-T1": _row(rew=999)}, ok=False)
        sc = rv.sec_scorecard(DAY)
        self.assertEqual(sc["inception"]["n"], 3)

    def test_totals_cache_is_reused_and_refreshed(self):
        rv.all_day_totals()
        self.assertTrue(os.path.exists(os.path.join(self.review, "archive_totals_cache.json")))
        self.archive(DAY, {"KXAAA-1-T1": _row(rew=1, pnl=1)})
        os.utime(os.path.join(rv.ARCHIVE_DIR, DAY.isoformat() + ".json"),
                 (1e9 + 5, 1e9 + 5))
        self.assertAlmostEqual(rv.all_day_totals()[DAY.isoformat()]["net"], 2)

    def test_scorecard_csv_upserts(self):
        sc = rv.sec_scorecard(DAY)
        rv.append_scorecard(DAY, sc)
        rv.append_scorecard(DAY, sc)
        with open(os.path.join(self.review, "scorecard.csv")) as fh:
            lines = fh.read().strip().splitlines()
        self.assertEqual(len(lines), 2)


class AttributionTests(Base):
    def test_families_events_and_losers(self):
        for i in range(8):
            d = DAY - timedelta(days=i)
            self.archive(d, {"KXLOSE-26NOV-T1": _row(rew=1, pnl=-10, fills=1, cts=10,
                                                     fx=[0, 10, -1, 10, -2, 10, -50, 10]),
                             "KXWINS-26NOV-T2": _row(rew=20, pnl=1)})
        at = rv.sec_attribution(DAY)
        fams = {f["family"]: f for f in at["families"]}
        self.assertAlmostEqual(fams["Fam KXLO"]["day"]["net"], -9)
        self.assertAlmostEqual(fams["Fam KXLO"]["d7"]["net"], -63)
        self.assertAlmostEqual(fams["Fam KXLO"]["d30"]["net"], -72)
        self.assertEqual(fams["Fam KXLO"]["d30"]["mt_c"], -500.0)
        self.assertEqual(at["worst_events"][0]["event"], "KXLOSE-26NOV")
        self.assertEqual(at["persistent_losers"][0]["series"], "KXLOSE")
        self.assertEqual(at["top_series_30d"][0]["series"], "KXWINS")

    def test_git_log_parse_multiline_body(self):
        out = ("\x1eabc1234\x1f1795600000\x1fimm: fix the thing (review R-261124-03)\x1f"
               "First body line\nCo-Authored-By: X\n\x1d\n\nincentive_mm.py\ntest_incentive_mm.py\n"
               "\x1edef5678\x1f1795600100\x1fdocs only\x1f\x1d\n\nREADME.md\n")
        rows = rv.parse_git_log(out)
        self.assertEqual([r["sha"] for r in rows], ["abc1234", "def5678"])
        self.assertEqual(rows[0]["ids"], ["R-261124-03"])
        self.assertTrue(rows[0]["bot"])
        self.assertEqual(rows[0]["files"], 2)
        self.assertFalse(rows[1]["bot"])
        self.assertEqual(rows[1]["files"], 1)

    def test_only_the_subject_ships_an_item(self):
        # d4d28c2 (11/26): the body opens "On the daily review's R-261125-01 ..." and
        # shipped something else; reading the body would have marked R-261125-01 shipped
        out = ("\x1ed4d28c2\x1f1795600000\x1fimm: the RCP weekly stands down mornings (Jack: \"Yes, build it\")\x1f"
               "On the daily review's R-261125-01 and Jack's question\n\x1d\n\nincentive_mm.py\n"
               "\x1e205a966\x1f1795600100\x1fimm: state save retry (review R-261124-05, -06 and -07; Jack)\x1f\x1d\n\nx.py\n")
        rows = rv.parse_git_log(out)
        self.assertEqual((rows[0]["ids"], rows[0]["mentions"]), ([], ["R-261125-01"]))
        self.assertEqual(rows[1]["ids"], ["R-261124-05", "R-261124-06", "R-261124-07"])
        rv.ledger_append({"op": "create", "id": "R-261125-01", "day": "2026-11-25", "first_seen": "2026-11-25",
                          "status": "proposed", "kind": "strategy", "fingerprint": "s", "title": "x5 size"})
        led = rv.sec_ledger(DAY, rows)
        self.assertEqual(led["shipped_detected"], [])
        self.assertEqual(rv.ledger_state()["R-261125-01"]["status"], "proposed")

    def test_env_diff_ignores_set_order(self):
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        rows = [{"ts": iso(_ts(DAY - timedelta(days=1), 22)), "run_id": "a", "config": {
                    "code:S": "frozenset({'KXA', 'KXB'})", "IMM_X": "1", "code:T": "frozenset({'KXA'})"}},
                {"ts": iso(_ts(DAY, 9)), "run_id": "b", "config": {
                    "code:S": "frozenset({'KXB', 'KXA'})", "IMM_X": "2", "code:T": "frozenset({'KXA', 'KXC'})"}}]
        for u in sorted({r["ts"][:10] for r in rows}):
            self.jsonl(f"config_history_{u}.jsonl", [r for r in rows if r["ts"][:10] == u])
        ch = {c["key"]: c for c in rv.config_runs(DAY)["env_changes"]}
        self.assertNotIn("code:S", ch)
        self.assertEqual((ch["IMM_X"]["old"], ch["IMM_X"]["new"]), ("1", "2"))
        self.assertEqual((ch["code:T"]["old"], ch["code:T"]["new"]), ("", "+KXC"))

    def test_worst_events_carry_a_tick_and_a_net_inside_it_is_labelled(self):
        # R-261130-07: 166,940 contracts held at 1c move $166.94 on a 0.1c mark tick
        self.archive(DAY, {"KXFRENCHPRES-27-X": _row(pnl=-150.0, pos0=166940, pos1=166940, mk0=1, mk1=1),
                           "KXLOSE-26NOV-T1": _row(rew=1, pnl=-300, pos0=500, pos1=1000, mk1=40)})
        with mock.patch.dict(os.environ, {"IMM_REVIEW_SIDE_SPLIT": "0"}):
            at = rv.sec_attribution(DAY)
        we = {r["event"]: r for r in at["worst_events"]}
        fr, lo = we["KXFRENCHPRES-27"], we["KXLOSE-26NOV"]
        self.assertEqual((fr["held"], fr["tick"], fr["within_tick"]), (166940, 166.94, True))
        self.assertEqual((lo["held"], lo["tick"], lo["within_tick"]), (1000, 1.0, False))  # the larger of start and end
        L = []
        rv._ev_attribution({"attribution": at}, L.append)
        md = "\n".join(L)
        self.assertIn("- KXFRENCHPRES-27: net -$150.00 (rew +$0.00, trading -$150.00, 0 fills / 0 cts, mark-out to "
                      "date n/a; 0.1c tick $166.94 on 166,940 held): **WITHIN A TICK**", md)
        line = next(x for x in L if x.startswith("- KXLOSE-26NOV:"))
        self.assertIn("0.1c tick $1.00 on 1,000 held)", line)
        self.assertNotIn("WITHIN A TICK", line)

    def test_event_of_prefers_markets_meta(self):
        rv._META = {"KXQ-26-T1.5": {"ev": "KXQ-26"}}
        self.assertEqual(rv.event_of("KXQ-26-T1.5"), "KXQ-26")
        self.assertEqual(rv.event_of("KXZ-26NOV-B3"), "KXZ-26NOV")


class FingerprintAndLogTests(Base):
    def test_fingerprint_normalises(self):
        a = rv.fingerprint("[IMM] ! 3 position(s) unmarkable (valued at cost): KXA-26-B1, KXB-27-T2")
        b = rv.fingerprint("[IMM] ! 9 position(s) unmarkable (valued at cost): KXC-28-X")
        self.assertEqual(a, b)
        p = rv.fingerprint(r"[IMM] ! state save failed: [WinError 5] Access is denied: 'C:\x\imm_state.json.tmp' -> 'C:\x\y'")
        self.assertIn("<PATH>", p)
        self.assertIn("<URL>", rv.fingerprint("read failed for url: https://x.y/z?q=1"))

    def test_the_toxic_halts_market_codes_fold_into_one_signature(self):
        # R-261125-05: one alert class read NEW or Gone nearly every day, one signature per
        # event's market suffixes
        msg = "KXHIGHTDSM-26NOV28 picked off on {n} markets in 4min ({c}) -- halting the whole event 30min"
        fps = {rv.fingerprint(msg.format(n=3, c=c)) for c in ("DSM, ORD", "TN, TN", "2, 7")}
        self.assertEqual(len(fps), 1, fps)
        self.assertIn("(...)", next(iter(fps)))
        # a single code in parentheses and lower-case text are left alone
        self.assertIn("(YES)", rv.fingerprint("side (YES) refused"))
        self.assertIn("(dry)", rv.fingerprint("candidate breaker (dry): tripped"))

    def test_a_weather_station_is_not_a_signature(self):
        # R-261215-08: 63 NEW lines on 12/15, one a station; four lines read as two
        lines = ["[precip-days] ! readings BOS failed: ReadTimeout: x", "[precip-days] ! readings KATL failed: ReadTimeout: x",
                 "[snow-days] ! blend KBOS failed (HTTPError: 502)", "[snow-days] ! blend KDEN failed (HTTPError: 502)"]
        fps = {rv.fingerprint(x) for x in lines}
        self.assertEqual(fps, {"[precip-days] ! readings <STN> failed: ReadTimeout: x",
                               "[snow-days] ! blend <STN> failed (HTTPError: N)"})
        self.assertEqual(rv.fingerprint("! NBE KATL failed"), "! NBE <STN> failed")
        self.assertEqual(rv.fingerprint("! blend KBOS NBE 12-26 13Z failed"), "! blend <STN> NBE N-N NZ failed")
        self.assertEqual(rv.fingerprint("! climate report KDCA failed"), "! climate report <STN> failed")
        self.assertIn("blend NBE", rv.fingerprint("! blend NBE is late"))     # a product, not a station
        db = rv.fold_signature_keys({f"! readings {s} failed": {"days": {"2026-12-15": n}, "first": "2026-12-15",
                                                                "last": "2026-12-15"}
                                     for s, n in (("BOS", 2), ("AUS", 3))})
        self.assertEqual({k: v["days"] for k, v in db.items()}, {"! readings <STN> failed": {"2026-12-15": 5}})
        # the stored history folds too, so the change mints no NEW and no Gone
        db = {"ALERT [toxic_halt] <T> picked off on N markets in Nmin (DSM, ORD) -- x":
              {"days": {"2026-11-20": 2, "2026-11-21": 1}, "first": "2026-11-20", "last": "2026-11-21", "sev": "ALERT"},
              "ALERT [toxic_halt] <T> picked off on N markets in Nmin (TN, TN) -- x":
              {"days": {"2026-11-21": 4, "2026-11-23": 1}, "first": "2026-11-21", "last": "2026-11-23", "sev": "ALERT"},
              "other": {"days": {"2026-11-22": 1}, "first": "2026-11-22", "last": "2026-11-22"}}
        out = rv.fold_signature_keys(db)
        k = "ALERT [toxic_halt] <T> picked off on N markets in Nmin (...) -- x"
        self.assertEqual(sorted(out), sorted([k, "other"]))
        self.assertEqual(out[k]["days"], {"2026-11-20": 2, "2026-11-21": 5, "2026-11-23": 1})
        self.assertEqual((out[k]["first"], out[k]["last"]), ("2026-11-20", "2026-11-23"))

    def test_order_ids_fold_into_one_signature(self):
        # R-261203-06: 2,074 cancel-failed lines over 997 order ids made 25 NEW signatures on 12/03
        import uuid
        rnd = __import__("random").Random(7)
        line = "[IMM] ! cancel failed {}: HttpError({} {})"
        ids = [str(uuid.UUID(int=rnd.getrandbits(128))) for _ in range(997)]
        fps = {rv.fingerprint(line.format(i, 503, "Service Unavailable")) for i in ids}
        self.assertEqual(fps, {"[IMM] ! cancel failed <ID>: HttpError(N Service Unavailable)"})
        self.assertEqual(rv.fingerprint(line.format(ids[0].upper(), 503, "Service Unavailable")), next(iter(fps)))
        # the reason after the id still tells a 503 from a 502
        self.assertNotEqual(rv.fingerprint(line.format(ids[0], 503, "Service Unavailable")),
                            rv.fingerprint(line.format(ids[1], 502, "Bad Gateway")))
        # the market-code fold and the 8-hex run id are as they were
        self.assertIn("(...)", rv.fingerprint("x picked off on 3 markets (DSM, ORD) -- halting"))
        self.assertEqual(rv.fingerprint("run 6cd78c33 started"), "run <ID> started")
        # the history the old template stored folds on load: one key, the days summed
        old = ("[IMM] ! cancel failed <ID>-N-NfN-acN-cfNcNdNdN: HttpError(N Service Unavailable)",
               "[IMM] ! cancel failed <ID>-eNbN-NcNf-NfdN-bNfNdNa: HttpError(N Service Unavailable)",
               "[IMM] ! cancel failed <ID>-N-N-abea-fNaNfNeN: HttpError(N Internal Server Error)")
        db = {old[0]: {"days": {"2026-12-03": 1}, "first": "2026-12-03", "last": "2026-12-03", "sev": "!"},
              old[1]: {"days": {"2026-11-19": 2, "2026-12-03": 1}, "first": "2026-11-19", "last": "2026-12-03",
                       "sev": "!"},
              old[2]: {"days": {"2026-12-03": 4}, "first": "2026-12-03", "last": "2026-12-03", "sev": "!"}}
        out = rv.fold_signature_keys(db)
        k503 = "[IMM] ! cancel failed <ID>: HttpError(N Service Unavailable)"
        k500 = "[IMM] ! cancel failed <ID>: HttpError(N Internal Server Error)"
        self.assertEqual(sorted(out), sorted([k503, k500]))
        self.assertEqual(out[k503]["days"], {"2026-11-19": 2, "2026-12-03": 2})
        self.assertEqual(out[k503]["first"], "2026-11-19")
        self.assertEqual(out[k500]["days"], {"2026-12-03": 4})

    def test_a_signatures_example_is_the_newest_days_line(self):
        # R-261208-06 (Jack 2026-12-09): the example was set once, on the first day ever seen, so
        # 12/08's NEW 1,471-line signature showed an 11/11 line on another series
        fp = "[IMM] ! order refused <T> ASK Nx @ N.Nc"

        def day(iso, ex, n=1):
            return {iso: {"fp": {fp: n}, "sev": {fp: "!"}, "ex": {fp: ex}}}

        db = rv.update_signatures(day("2026-11-11", "KXSENATENOM-SCR-28-TSCO ASK 200x @ 88.40c"))
        self.assertEqual(db[fp]["example_day"], "2026-11-11")
        db = rv.update_signatures(day("2026-12-08", "KXDPRESPRIMARY-28NH-GNEW ASK 300x @ 10.80c", 1471))
        self.assertEqual((db[fp]["example"], db[fp]["example_day"], db[fp]["first"]),
                         ("KXDPRESPRIMARY-28NH-GNEW ASK 300x @ 10.80c", "2026-12-08", "2026-11-11"))
        # a re-collect of an older day does not take the example back
        db = rv.update_signatures(day("2026-11-12", "an older line"))
        self.assertEqual(db[fp]["example_day"], "2026-12-08")
        # a record stored before the fix (no example_day) reads as its first day, so any newer
        # day's line replaces it
        with open(os.path.join(rv.REVIEW_DIR, "error_signatures.json"), "w") as fh:
            json.dump({fp: {"days": {"2026-11-11": 1}, "first": "2026-11-11", "last": "2026-11-11",
                            "sev": "!", "example": "old"}}, fh)
        db = rv.update_signatures(day("2026-12-08", "new"))
        self.assertEqual(db[fp]["example"], "new")
        # two keys a template change folds together: the newer one's example wins
        out = rv.fold_signature_keys({
            "x (A, B) y": {"days": {"2026-12-01": 1}, "first": "2026-12-01", "last": "2026-12-01",
                           "example": "old line"},
            "x (C, D) y": {"days": {"2026-12-07": 1}, "first": "2026-12-07", "last": "2026-12-07",
                           "example": "new line", "example_day": "2026-12-07"}})
        self.assertEqual(out["x (...) y"]["example"], "new line")
        out = rv.fold_signature_keys({
            "x (C, D) y": {"days": {"2026-12-07": 1}, "first": "2026-12-07", "example": "new line",
                           "example_day": "2026-12-07"},
            "x (A, B) y": {"days": {"2026-12-01": 1}, "first": "2026-12-01", "example": "old line"}})
        self.assertEqual(out["x (...) y"]["example"], "new line")

    def test_new_lines_group_their_variants(self):
        # R-261203-06: a class of id the masks miss still shows as one line with its count
        db = {f"[IMM] ! hold failed for {v}: timeout": {"days": {DAY.isoformat(): n}, "sev": "!",
                                                         "first": DAY.isoformat(), "example": f"e{n}"}
              for v, n in (("abNcdNefNa", 5), ("NbbNcNdaNf", 3), ("fNNeNcNbNd", 1))}
        db["[IMM] ! other new thing"] = {"days": {DAY.isoformat(): 2}, "sev": "!", "first": DAY.isoformat()}
        c = rv.classify_signatures(db, DAY)
        self.assertEqual(len(c["new"]), 4)
        self.assertEqual(c["new_groups_n"], 2)
        g = c["new_groups"][0]
        self.assertEqual((g["template"], g["variants"], g["n"], g["top"]["n"]),
                         ("[IMM] ! hold failed for <V>: timeout", 3, 9, 5))
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0,
                                 "system": {"log": {"files": 1, "by_severity": {}, "starts": 0, "exits": {},
                                                    **c}}})
        self.assertIn("NEW signatures (not seen in the prior 14 days): 2 line(s)", md)
        self.assertIn("x5: [IMM] ! hold failed for abNcdNefNa: timeout -- and 2 more variant(s) of the "
                      "same line, x9 in all", md)
        new_block = md[md.index("NEW signatures"):md.index("Top signatures")]
        self.assertEqual(new_block.count("hold failed"), 1)
        # words are not ids: "Need" and a ticker stay as they are
        self.assertEqual(rv.sig_template("Need <T> fNa"), "Need <T> fNa")
        # the email counts lines, not variants
        self.assertIn(("2 new error type(s)", "amber"), sr.health_checks({"system": {"log": {"by_severity": {}, **c}}}))
        self.assertIn(("4 new error type(s)", "amber"),                  # an older pack: no groups
                      sr.health_checks({"system": {"log": {"by_severity": {}, "new": c["new"]}}}))

    def _log(self, day, lines):
        name = f"incentive-mm-{day.isoformat()}.log"
        p = self.write(name, "\n".join(lines) + "\n")
        os.utime(p, None)
        return p

    def test_a_listed_signature_says_when_it_fired_and_how_long_the_day_ran_without_it(self):
        # 12/27: x41 of the resort snow fair's error, all before the 06:50 ET restart onto its fix,
        # read as "still raises 41 times a day" (R-261226-04's follow-up)
        z = lambda d, hh, mm: datetime.fromtimestamp(_ts(d, hh, mm), timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        err = " [resort-snow-fair] ! KXALTASNOW-26DEC: ValueError: no usable book straddles 50% to fit the scale on"
        self._log(DAY, [z(DAY, 0, 1) + " [IMM] kalshi account: key abc",
                        z(DAY, 0, 5) + err, z(DAY, 3, 10) + err, z(DAY, 6, 50) + err,
                        z(DAY, 6, 52) + " [IMM] kalshi account: key abc",
                        z(DAY, 9, 0) + " [IMM] kalshi account: key abc",
                        z(DAY, 23, 30) + " [IMM] ! balance read failed (HttpError(429 Too Many Requests))",
                        z(DAY, 23, 50) + " [IMM] ! balance read failed (HttpError(429 Too Many Requests))"])
        r = rv.scan_bot_logs([DAY])[DAY.isoformat()]
        snow = next(fp for fp in r["fp"] if "resort-snow-fair" in fp)
        bal = next(fp for fp in r["fp"] if "balance read failed" in fp)
        sp = rv.signature_spans(DAY, r, [snow, bal, "not in the day"], now=_ts(DAY, 23, 59) + 10 * 86400)
        self.assertEqual(sorted(sp), sorted([snow, bal]))
        self.assertEqual((sp[snow]["first"], sp[snow]["last"]), (_ts(DAY, 0, 5), _ts(DAY, 6, 50)))
        self.assertEqual((sp[snow]["quiet_h"], sp[snow]["starts_after"]), (17.2, 2))
        self.assertEqual((sp[bal]["quiet_h"], sp[bal]["starts_after"]), (0.2, 0))
        lg = {"spans": sp}
        self.assertEqual(rv._sig_when(lg, snow), " -- 00:05-06:50 ET; none in the day's last 17.2 h "
                                                 "(2 bot starts since: check git log for a fix before raising it)")
        self.assertEqual(rv._sig_when(lg, bal), " -- 23:30-23:50 ET")
        self.assertEqual(rv._sig_when(lg, "not listed"), "")
        self.assertEqual(rv._sig_when({}, snow), "")                    # a pack built before 12/28
        # a day still running is quiet only to now, and one line is one time
        early = rv.signature_spans(DAY, r, [snow], now=_ts(DAY, 8, 50))
        self.assertEqual((early[snow]["quiet_h"], early[snow]["starts_after"]), (2.0, 1))
        self.assertEqual(rv._sig_when({"spans": early}, snow), " -- 00:05-06:50 ET")
        one = {"spans": {"x": {"first": _ts(DAY, 4, 0), "last": _ts(DAY, 4, 0), "quiet_h": 20.0, "starts_after": 0}}}
        self.assertEqual(rv._sig_when(one, "x"), " -- 04:00 ET; none in the day's last 20 h (no bot start since)")
        with mock.patch.dict(os.environ, {"IMM_REVIEW_SIG_SPANS": "0"}):
            self.assertEqual(rv.signature_spans(DAY, r, [snow]), {})
        # the pack's lists carry it, and the section prints it
        sy = rv.sec_system(DAY, bootstrap_days=0, reruns={})
        self.assertEqual(sy["log"]["spans"][snow]["starts_after"], 2)
        out = []
        rv._ev_system({"system": sy}, out.append)
        text = "\n".join(out)
        self.assertIn("x3: " + snow + " -- 00:05-06:50 ET; none in the day's last 17.2 h (2 bot starts since", text)

    def test_scan_buckets_by_et_day(self):
        z = lambda d, hh, mm: datetime.fromtimestamp(_ts(d, hh, mm), timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        self._log(DAY, [
            z(DAY, 1, 0) + " [IMM] kalshi account: key abc",
            z(DAY, 1, 1) + " [IMM] ! balance read failed (HttpError(429 Too Many Requests)); floor check skipped",
            z(DAY, 2, 0) + " [IMM] ! balance read failed (HttpError(429 Too Many Requests)); floor check skipped",
            z(DAY, 3, 0) + " [IMM] ALERT [toxic_halt] KXA-26-T1 BID picked off 2x in 3h",
            z(DAY, 4, 0) + " [IMM] !! no cycle heartbeat for 600s -- hard-exiting",
            z(DAY, 5, 0) + " [IMM] source file changed on disk (synced deploy); clean exit at the safe window",
            "[create_order->V2] {noise}",
            z(DAY, 6, 0) + " [IMM] cycle",
            "Traceback (most recent call last):",
            '  File "x.py", line 1, in <module>',
            "ValueError: bad 12",
            z(DAY + timedelta(days=1), 3, 0) + " [IMM] ! next-day line",
        ])
        res = rv.scan_bot_logs([DAY])[DAY.isoformat()]
        fps = res["fp"]
        self.assertEqual(sum(n for fp, n in fps.items() if "balance read failed" in fp), 2)
        self.assertEqual(res["starts"], 1)
        self.assertEqual(res["exits"]["clean exit (code change)"], 1)
        self.assertEqual(res["exits"]["watchdog hard exit"], 1)
        self.assertTrue(any(fp.startswith("TRACEBACK ValueError") for fp in fps))
        self.assertTrue(any(fp.startswith("ALERT [toxic_halt]") for fp in fps))
        self.assertTrue(any(res["sev"][fp] == "!!" for fp in fps))
        self.assertFalse(any("next-day" in fp for fp in fps))

    def test_new_spike_gone(self):
        db = {"old": {"days": {(DAY - timedelta(days=i)).isoformat(): 2 for i in range(1, 8)},
                      "sev": "!", "first": "2026-11-01"},
              "spiky": {"days": {**{(DAY - timedelta(days=i)).isoformat(): 2 for i in range(1, 8)},
                                 DAY.isoformat(): 30}, "sev": "!", "first": "2026-11-01"},
              "fresh": {"days": {DAY.isoformat(): 1}, "sev": "!!", "first": DAY.isoformat(),
                        "example": "e"}}
        c = rv.classify_signatures(db, DAY)
        self.assertEqual([x["fp"] for x in c["new"]], ["fresh"])
        self.assertEqual([x["fp"] for x in c["spikes"]], ["spiky"])
        self.assertEqual([x["fp"] for x in c["gone"]], ["old"])

    def test_health_alert_counts_restart_downs(self):
        z = datetime.fromtimestamp(_ts(DAY, 9, 0), timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        z2 = datetime.fromtimestamp(_ts(DAY, 15, 0), timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        self.write("health-alert.log", f"{z} [IMM-HEALTH] DOWN \u2014 PROCESS GONE \u2014 pid=NONE\n"
                                       f"{z2} [IMM-HEALTH] DOWN \u2014 HEARTBEAT STALE\n"
                                       f"{z2} [IMM-HEALTH] recovered\n")
        h = rv.health_alert(DAY, [_ts(DAY, 9, 2)])
        self.assertEqual(h["down_lines"], 2)
        self.assertEqual(h["within_10min_of_restart"], 1)
        self.assertEqual(h["recovered"], 1)


class MonitorTests(Base):
    def test_latest_day_at_or_before(self):
        self.write("toxic_halts_profit.json", json.dumps({"days": {
            "2026-11-23": {"halts_net": 1.5, "n_halts": 2, "junk": {"x": 1}},
            "2026-11-25": {"halts_net": 9.9}}}))
        self.write("join_wait_report.json", json.dumps({"2026-11-24": {"level": "WATCH", "net": -4.06}}))
        mons = {m["monitor"]: m for m in rv.sec_monitors(DAY)["monitors"]}
        t = mons["toxic halts"]
        self.assertEqual((t["day"], t["lag_days"]), ("2026-11-23", 1))
        self.assertEqual(t["fields"], {"halts_net": 1.5, "n_halts": 2})
        self.assertEqual(mons["join wait"]["fields"], {"level": "WATCH", "net": -4.06})
        self.assertEqual(mons["cheap-side books"]["status"], "missing")


class CounterfactualTests(Base):
    def test_classes_predictions_and_selection(self):
        rows = [{"event": "KXA-1", "series": "KXA", "pool": 900, "est": 10.0, "n": 9, "n_est": 9,
                 "reason": "capacity (cap/budget), under payout floor", "title": "a"},
                {"event": "KXB-1", "series": "KXB", "pool": 2000, "est": 0, "n": 30, "n_est": 0,
                 "reason": "not in allowlist", "title": "b"},
                {"event": "KXC-1", "series": "KXC", "pool": 500, "est": 2.0, "n": 5, "n_est": 5,
                 "reason": "blocklisted", "title": "c"}]
        with open(os.path.join(rv.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": 1.0, "val": {"rows": rows, "ctx": {"programs": 10, "unest_pool": 2000}}}, fh)
        s = _ts(DAY, 3)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        snap = [{"ts": iso(s), "ticker": "KXP-1-T1", "event_ticker": "KXP-1", "decision": "selected",
                 "est_dollars_per_day": 10.0, "program_end": iso(_ts(DAY, 20)),
                 "accrued_lifetime": 5.5, "period_base": 5.0},
                {"ts": iso(s + 3600), "ticker": "KXP-1-T1", "event_ticker": "KXP-1", "decision": "selected",
                 "est_dollars_per_day": 10.0, "program_end": iso(_ts(DAY, 20)),
                 "accrued_lifetime": 5.95, "period_base": 5.0},
                {"ts": iso(s), "ticker": "KXQ-1-T1", "event_ticker": "KXQ-1", "decision": "payout_floor",
                 "est_dollars_per_day": 4.0}]
        for u in rv.utc_dates(DAY):
            self.jsonl(f"selection_snapshot_{u}.jsonl", [r for r in snap if r["ts"][:10] == u])
        cf = rv.sec_counterfactual(DAY)
        self.assertEqual(cf["by_class"]["capacity"]["rows"], 1)
        self.assertAlmostEqual(cf["by_class"]["capacity"]["est_adj"], 7.2)
        self.assertEqual(cf["top_estimated"][0]["event"], "KXA-1")
        self.assertEqual(cf["top_unestimated_pool"][0]["event"], "KXB-1")
        sel = cf["selection"]
        self.assertEqual(sel["snapshots"], 2)
        self.assertAlmostEqual(sel["decisions"]["payout_floor"]["avg_est_day"], 2.0)
        self.assertEqual(sel["floor_misses"]["near_090_100"], 1)   # banked 0.95 at period end
        preds = list(rv._iter_jsonl(os.path.join(self.review, "counterfactual.jsonl")))
        self.assertEqual({p["event"] for p in preds}, {"KXA-1", "KXC-1"})
        rv.sec_counterfactual(DAY)                              # idempotent per day
        self.assertEqual(len(list(rv._iter_jsonl(os.path.join(self.review, "counterfactual.jsonl")))), 2)

    def test_unmeasured_pool_by_class(self):
        # R-261124-21: the gap scan's unread pool, split by who (if anyone) measures it
        rows = [{"event": "KXBLK-1", "series": "KXBLK", "pool": 100, "est": None, "n": 3, "n_est": 0,
                 "reason": "blocklisted", "title": "blk"},
                {"event": "KXNE-1", "series": "KXNE", "pool": 200, "est": None, "n": 4, "n_est": 0,
                 "reason": "not in allowlist", "title": "ne1"},
                {"event": "KXNE-2", "series": "KXNE", "pool": 50, "est": None, "n": 2, "n_est": 0,
                 "reason": "not in allowlist", "title": "ne2"},
                {"event": "KXNS-1", "series": "KXNS", "pool": 30, "est": None, "n": 1, "n_est": 0,
                 "reason": "not in allowlist", "title": "ns"},
                {"event": "KXP-2", "series": "KXP", "pool": 300, "est": None, "n": 2, "n_est": 0,
                 "reason": "screened: extreme_mid", "title": "p2"},
                {"event": "KXZ-1", "series": "KXZ", "pool": 40, "est": None, "n": 1, "n_est": 0,
                 "reason": "capacity (cap/budget)", "title": "z"},
                {"event": "KXA-1", "series": "KXA", "pool": 999, "est": 5.0, "n": 2, "n_est": 2,
                 "reason": "capacity (cap/budget)", "title": "a"}]
        with open(os.path.join(rv.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": 1.0, "val": {"rows": rows, "ctx": {"unest_pool": 720}}}, fh)
        with open(os.path.join(rv.CACHE_DIR, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": 1.0, "val": {"rows": [{"series": "KXNE", "scored": 4, "x1": 2.0, "x3": 5.0}],
                                            "ctx": {}}}, fh)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        snap = [{"ts": iso(_ts(DAY, 3)), "ticker": "KXP-2-T2", "event_ticker": "KXP-2",
                 "decision": "extreme_mid", "est_dollars_per_day": 9.0},       # superseded by the later read
                {"ts": iso(_ts(DAY, 9)), "ticker": "KXP-2-T1", "event_ticker": "KXP-2",
                 "decision": "extreme_mid", "est_dollars_per_day": 0.6},
                {"ts": iso(_ts(DAY, 9)), "ticker": "KXP-2-T2", "event_ticker": "KXP-2",
                 "decision": "extreme_mid", "est_dollars_per_day": 3.0}]
        for u in rv.utc_dates(DAY):
            self.jsonl(f"selection_snapshot_{u}.jsonl", [r for r in snap if r["ts"][:10] == u])
        cf = rv.sec_counterfactual(DAY)
        um = cf["unmeasured"]
        c = um["classes"]
        self.assertEqual(um["gap_scan_unest_pool"], 720)
        self.assertEqual(c["blocked on purpose"]["pool"], 100)
        self.assertEqual((c["not enrolled: estimated"]["events"], c["not enrolled: estimated"]["pool"]), (2, 250))
        self.assertEqual(c["not enrolled: estimated"]["est_x1"], 2.0)       # per series, counted once
        self.assertEqual(c["not enrolled: estimated"]["est_x3"], 5.0)
        self.assertEqual(c["not enrolled: unscored"]["pool"], 30)
        self.assertAlmostEqual(c["allowed: estimated by the bot"]["est"], 3.6)
        self.assertAlmostEqual(c["allowed: estimated by the bot"]["est_under_1_per_mkt"], 0.6)
        self.assertEqual(c["allowed: not in the bot's snapshot"]["pool"], 40)
        self.assertEqual(um["unmeasured_pool"], 170)
        self.assertEqual(um["unmeasured_not_blocked"], 70)
        by = {x["event"]: x["measured_by"] for x in cf["top_unestimated_pool"]}
        self.assertEqual(by["KXP-2"], "allowed: estimated by the bot")
        self.assertEqual(by["KXBLK-1"], "blocked on purpose")
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0, "counterfactual": cf})
        self.assertIn("Unmeasured pool by class (R-261124-21)", md)
        self.assertIn("| blocked on purpose | 1 | $100 | none |", md)

    def test_the_blocked_series_are_listed_with_their_verdicts(self):
        # R-261220-16 (R-261201-08, open since 12/01): the pack priced none of them
        def b(s, pool, x1, call, why="blocked in the bot"):
            return {"series": s, "title": s.title(), "fam": "Econ", "pool": pool, "x1": x1, "why": why,
                    "open_call": call, "open_why": "its own reason"}
        small = [b(f"KXS{i}", 10.0, 0.5 + i / 100.0, "PASS") for i in range(12)]
        val = {"rows": [], "ctx": {"calls": {}, "blocked": {"calls": {"PASS": 13, "ADD": 1}}},
               "blocked": small + [b("KXBIGPOOL", 511.0, 0.01, "PASS", "blocked in the bot; Jack stopped it"),
                                   b("KXWOULDADD", 5.0, 0.02, "ADD")]}
        with open(os.path.join(rv.CACHE_DIR, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": 1.0, "val": val}, fh)
        cf = rv.sec_counterfactual(DAY)
        bl = cf["blocked_scored"]
        self.assertEqual((bl["series"], bl["pool"]), (14, 636.0))
        got = [x["series"] for x in bl["rows"]]
        self.assertEqual(len(got), rv.BLOCKED_TOP + 2)                     # the top, the big pool, the ADD
        self.assertEqual(got[0], "KXS11")
        self.assertTrue({"KXBIGPOOL", "KXWOULDADD"} <= set(got))
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0, "counterfactual": cf})
        self.assertIn("Blocked on purpose, scored too (R-261220-16): 14 paying series", md)
        self.assertIn('- KXBIGPOOL "Kxbigpool" (Econ): pool $511/day, x1 now $0.01/day; blocked in the bot; '
                      'Jack stopped it; if open: PASS - its own reason', md)
        self.assertIsNone(rv.blocked_scored({"rows": []}))                 # a scan with none: no block
        self.assertEqual(rv.blocked_scored({"ctx": {"blocked": {"error": "x"}}}), {"error": "x"})

    def test_floor_misses_split_forced_and_cost(self):
        # R-261124-23: misses split by whether the bot quoted them to the end, the
        # wave that forced them, what they cost and the size they needed
        pe = _ts(DAY, 20)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        base = {"program_end": iso(pe), "period_base": 1.0, "est_dollars_per_day": 1.0}
        snap = [dict(base, ts=iso(_ts(DAY, 18)), ticker="KXW-1-T1", event_ticker="KXW-1",
                     decision="selected", accrued_lifetime=1.4),
                dict(base, ts=iso(_ts(DAY, 18)), ticker="KXW-1-T2", event_ticker="KXW-1",
                     decision="selected", accrued_lifetime=1.1),
                dict(base, ts=iso(_ts(DAY, 18)), ticker="KXD-1-T1", event_ticker="KXD-1",
                     decision="hopeless", accrued_lifetime=1.3)]
        for u in rv.utc_dates(DAY):
            self.jsonl(f"selection_snapshot_{u}.jsonl", [r for r in snap if r["ts"][:10] == u])
        self.write("post_vote_dead_books.json", json.dumps({"markets": {
            "KXW-1-T1": {"event": "KXW-1", "stop": iso(pe + 7 * 86400),
                         "band": "2026-11-24T05:00:00Z: 1-99c (wave w1111-test)"},
            "KXOLD-1": {"event": "KXD-1", "stop": iso(pe - 10 * 86400)}}}))
        self.archive(DAY, {"KXW-1-T1": _row(pnl=-5.0, fills=2, rest=100.0),
                           "KXW-1-T2": _row(pnl=-1.0, fills=1, rest=50.0),
                           "KXD-1-T1": _row(pnl=1.5, fills=1, rest=10.0)})
        self.archive(DAY - timedelta(days=8), {"KXW-1-T1": _row(pnl=-100.0, fills=9, rest=1.0)})
        fm = rv.selection_day(DAY)["floor_misses"]
        self.assertEqual(fm["under_090"], 3)
        self.assertEqual(fm["split"]["quoted_to_end"]["n"], 2)
        self.assertEqual(fm["split"]["dropped"]["n"], 1)
        self.assertEqual(fm["wave_forced"]["n"], 2)                  # the wave forces its whole event
        self.assertEqual(fm["wave_forced"]["by_wave"], [("w1111-test", 2)])
        self.assertEqual(fm["size_needed"], {"<=2x": 0, "2-3x": 1, "3-5x": 0, ">5x": 1})
        q = fm["cost_7d"]["quoted_to_end"]
        self.assertEqual((q["pnl"], q["fills"], q["rest_avg"]), (-6.0, 3, 75.0))   # day -8 is outside
        self.assertEqual(fm["cost_7d"]["dropped"]["pnl"], 1.5)
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0, "counterfactual": {"selection": {
            "decisions": {"selected": {"tickers": 2, "avg_est_day": 1.0}}, "floor_misses": fm}}})
        self.assertIn("2 QUOTED TO THE END", md)
        self.assertIn("1 DROPPED by the floor logic", md)

    def test_floor_miss_cost_without_wave_lists_or_archive(self):
        pe = _ts(DAY, 20)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        self.jsonl(f"selection_snapshot_{rv.utc_dates(DAY)[0]}.jsonl",
                   [{"ts": iso(_ts(DAY, 18)), "ticker": "KXQ-1-T1", "event_ticker": "KXQ-1",
                     "decision": "selected", "program_end": iso(pe), "accrued_lifetime": 0.5,
                     "period_base": 0.0}])
        fm = rv.selection_day(DAY)["floor_misses"]
        self.assertEqual(fm["wave_forced"]["n"], 0)
        self.assertEqual(fm["cost_7d"]["quoted_to_end"], {"pnl": 0.0, "fills": 0, "rest_avg": 0.0})
        self.assertEqual(fm["size_needed"]["<=2x"], 1)

    def test_a_period_paid_by_the_reward_day_is_no_floor_miss(self):
        pe = _ts(DAY, 20)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
        self.jsonl(f"selection_snapshot_{rv.utc_dates(DAY)[0]}.jsonl",
                   [{"ts": iso(_ts(DAY, 18)), "ticker": f"KXQ-1-T{i}", "event_ticker": "KXQ-1",
                     "decision": "selected", "program_end": iso(pe), "accrued_lifetime": 0.5,
                     "period_base": 0.0, "period_start": iso(pe - days * 86400)} for i, days in ((1, 7), (2, 1))])
        self.assertEqual(rv.selection_day(DAY)["floor_misses"]["under_090"], 2)
        at = datetime.fromtimestamp(pe - 2 * 86400, timezone.utc)
        with mock.patch.object(rv.payout_floor, "_sw", rv.payout_floor.Switch(at)):
            fm = rv.selection_day(DAY)["floor_misses"]
            self.assertEqual((fm["under_090"], fm["paid_by_day"], fm["periods_ending"]), (1, 1, 2))
            md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0,
                                     "counterfactual": {"selection": {
                                         "decisions": {"selected": {"tickers": 2, "avg_est_day": 1.0}},
                                         "floor_misses": fm}}})
            self.assertIn("Payout minimum: $0.01 a market per Reward Day", md)
            self.assertIn("1 of the market-periods below are under it and count no miss", md)

    def test_whole_day_from_every_hourly_scan(self):
        # R-261124-24: the review adds up the day's archived gap scans, each scan
        # standing for the time to the next (<= 2h; the first also since midnight)
        s, _e = rv.et_bounds(DAY)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        A = {"event": "KXA-1", "series": "KXA", "n": 2, "n_est": 2, "pool": 100.0, "est": 24.0,
             "reason": "screened: extreme_mid"}
        B = {"event": "KXB-1", "series": "KXB", "n": 1, "n_est": 1, "pool": 200.0, "est": 48.0,
             "reason": "not in allowlist"}
        C = {"event": "KXC-1", "series": "KXC", "n": 3, "n_est": 0, "pool": 50.0, "est": None,
             "reason": "blocklisted"}
        by_u = defaultdict(list)
        for ts, scan in ((s + 3600, [A, B, C]), (s + 3900, [A, C]), (s + 13 * 3600, [A, C])):
            by_u[datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")].append(
                {"ts": iso(ts), "source": "scan", "ctx": {}, "rows": scan})
        for u, recs in by_u.items():
            self.jsonl(f"gap_scans_{u}.jsonl", recs)
        with open(os.path.join(rv.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:      # the morning scan: A, C
            pickle.dump({"at": 1.0, "val": {"rows": [dict(A), dict(C)], "ctx": {"unest_pool": 50}}}, fh)
        cf = rv.sec_counterfactual(DAY)
        wd = cf["whole_day"]
        cover = 3900 + 7200 + 7200
        self.assertEqual(wd["scans"], 3)
        self.assertEqual(wd["covered_hours"], round(cover / 3600, 1))
        top = {x["event"]: x for x in wd["top"]}
        self.assertAlmostEqual(top["KXA-1"]["est_days"], round(24.0 * cover / 86400, 2))
        self.assertAlmostEqual(top["KXB-1"]["est_days"], round(48.0 * 3900 / 86400, 2))
        self.assertFalse(top["KXB-1"]["in_morning_scan"])
        self.assertTrue(top["KXA-1"]["in_morning_scan"])
        self.assertEqual(wd["ended_before_review"]["events"], 1)
        self.assertEqual(wd["ended_before_review"]["top"][0]["event"], "KXB-1")
        self.assertAlmostEqual(wd["unread_pool_days"], round(50.0 * cover / 86400, 2))
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0,
                                 "counterfactual": cf})
        self.assertIn("THE WHOLE ET DAY", md)
        self.assertIn("KXB-1 [not enrolled: not in allowlist]", md)
        self.assertIn("ENDED BEFORE THE REVIEW", md)

    def test_whole_day_without_an_archive_says_so(self):
        wd = rv.sec_counterfactual(DAY)["whole_day"]
        self.assertEqual(wd["scans"], 0)
        self.assertIn("no gap_scans file", wd["note"])

    def test_whole_day_reads_compressed_gap_scans(self):
        # gap_scans joined imm_log_retention's ALLOW: a re-run for a day past 35 days
        # reads the .gz copies and adds up the same day
        import imm_log_retention as ret
        self.assertEqual(ret.ALLOW.get("gap_scans"), "jsonl")
        s, _e = rv.et_bounds(DAY)
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        A = {"event": "KXA-1", "series": "KXA", "n": 2, "n_est": 2, "pool": 100.0, "est": 24.0,
             "reason": "screened: extreme_mid"}
        by_u = defaultdict(list)
        for ts in (s + 3600, s + 13 * 3600, s + 22 * 3600):          # 22:00 ET is the next UTC day
            by_u[datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")].append(
                {"ts": iso(ts), "source": "scan", "ctx": {}, "rows": [A]})
        self.assertEqual(len(by_u), 2)
        for u, recs in by_u.items():
            self.jsonl(f"gap_scans_{u}.jsonl", recs)
        scans, wd = rv.gap_scans_of_day(DAY), rv.sec_counterfactual(DAY)["whole_day"]
        self.assertEqual(wd["scans"], 3)
        for name in os.listdir(self.status):
            if name.startswith("gap_scans_"):
                self.assertEqual(ret.compress_file(os.path.join(self.status, name))["action"], "compressed")
        self.assertEqual(sorted(n for n in os.listdir(self.status) if n.startswith("gap_scans_")),
                         sorted(f"gap_scans_{u}.jsonl.gz" for u in by_u))
        self.assertEqual(rv.gap_scans_of_day(DAY), scans)
        self.assertEqual(rv.sec_counterfactual(DAY)["whole_day"], wd)

    def test_reason_class(self):
        self.assertEqual(rv.reason_class("screened: extreme_mid, under payout floor"), "market screen")
        self.assertEqual(rv.reason_class("under payout floor, screened: x"), "economics")
        self.assertEqual(rv.reason_class("yielded to manual, not in allowlist"), "deliberate")

    def test_calibration_scores_later_quotes(self):
        old = DAY - timedelta(days=5)
        self.jsonl("daily_review/counterfactual.jsonl",
                   [{"day": old.isoformat(), "event": f"KXE{i}-1", "est": 10.0} for i in range(16)])
        for k in range(1, 3):
            self.archive(old + timedelta(days=k),
                         {f"KXE{i}-1-T1": _row(rew=5.0) for i in range(16)})
        out = rv.calibrate_predictions(DAY)
        self.assertEqual(out["n"], 16)
        self.assertAlmostEqual(out["factor"], 0.5)
        self.assertEqual(rv.realisation_factor()[0], 0.5)


class CoverageDataConfigTests(Base):
    def test_cycle_gaps(self):
        s = _ts(DAY, 0, 0)
        times = [s + 30 * i for i in range(10)] + [s + 30 * 9 + 1800]
        for u in rv.utc_dates(DAY):
            lines = ["ts,ticker,x"]
            for t in times:
                z = datetime.fromtimestamp(t, timezone.utc)
                if z.date().isoformat() == u:
                    stamp = z.strftime("%Y-%m-%dT%H:%M:%SZ")
                    lines += [f"{stamp},KXA-1,1", f"{stamp},KXB-1,1"]
            self.write(f"cycle_log_{u}.csv", "\n".join(lines) + "\n")
        cv = rv.sec_coverage(DAY)
        self.assertEqual(cv["cycles"], 11)
        self.assertEqual(cv["gap_max_s"], 1800.0)
        self.assertAlmostEqual(cv["dark_minutes"], 20.0)

    def test_sink_status(self):
        for i in range(1, 15):
            d = (DAY - timedelta(days=i)).isoformat()
            self.write(f"orders_{d}.jsonl", "x" * 1000)
            self.write(f"marks_{d}.jsonl", "x" * 1000)
        self.write(f"orders_{DAY.isoformat()}.jsonl", "x" * 100)
        self.write(f"imm_toxic_halts_sent_{DAY.isoformat()}.marker", "x")
        with mock.patch.object(rv, "SINK_NOISE_FLOOR_BYTES", 0):
            dh = rv.sec_data(DAY)
        st = {r["sink"]: r["status"] for r in dh["sinks"]}
        self.assertEqual(st["orders"], "LOW")
        self.assertEqual(st["marks"], "MISSING")
        self.assertNotIn("imm_toxic_halts_sent", st)
        # a sink whose usual day is under the noise floor is event-driven: not LOW
        st2 = {r["sink"]: r["status"] for r in rv.sec_data(DAY)["sinks"]}
        self.assertEqual(st2["orders"], "ok")
        self.assertEqual(st2["marks"], "MISSING")          # missing is still missing

    def test_undocumented_sinks_over_the_window(self):
        # R-261124-16: a sink that wrote nothing on the review day was never checked, and
        # a mention anywhere in the doc counted as documented
        self.write(f"quietsink_{(DAY - timedelta(days=3)).isoformat()}.jsonl", "x")
        self.write(f"docsink_{DAY.isoformat()}.jsonl", "x")
        self.write(f"mentioned_{DAY.isoformat()}.jsonl", "x")
        with open(os.path.join(self.root, "IMM_LOGGING.md"), "w", encoding="utf-8") as fh:
            fh.write("| `docsink_*.jsonl` | per x | y |\nRetention keeps mentioned files for 35 days.\n")
        self.assertEqual(rv.sec_data(DAY)["undocumented"], ["mentioned", "quietsink"])

    def test_activity_sinks_are_judged_by_their_own_activity(self):
        # R-261127-04: on 11/27 ca_shadow, heightened and ws_stale read as broken; all were quiet
        u = DAY.isoformat()
        for i in range(1, 15):
            d = (DAY - timedelta(days=i)).isoformat()
            self.write(f"ca_shadow_{d}.jsonl", "x" * 1000)
            self.write(f"heightened_{d}.jsonl", "x" * 900_000)
            self.write(f"ws_stale_{d}.jsonl", "x" * 900_000)
        trip = json.dumps({"ev": "trip", "ts": "t", "ticker": "KXA-1"})
        actor = json.dumps({"ev": "actor", "ts": "t", "ticker": "KXA-1"})
        self.write(f"heightened_{u}.jsonl", "\n".join([actor] * 5 + [trip] * 2) + "\n")
        self.write(f"ws_stale_{u}.jsonl", "\n".join([actor] * 3) + "\n")
        sel = [{"ts": "t", "ticker": "KXZYNPOS-26NOV-T1", "decision": "cutoff"},
               {"ts": "t", "ticker": "KXOTHER-1", "decision": "selected"}]
        self.jsonl(f"selection_snapshot_{u}.jsonl", sel)
        rv._FAM_FN = lambda s: (("Carbon Arc consumer", "*POS") if s.endswith("POS") else ("Other", s))
        rows = {r["sink"]: r for r in rv.sec_data(DAY)["sinks"]}
        self.assertEqual((rows["ca_shadow"]["status"], rows["ca_shadow"]["activity"]), ("quiet", 0))
        self.assertIn("no Carbon Arc market was selected", rows["ca_shadow"]["note"])
        self.assertEqual((rows["heightened"]["status"], rows["heightened"]["activity"]), ("quiet", 2))
        self.assertEqual((rows["ws_stale"]["status"], rows["ws_stale"]["activity"]), ("quiet", 3))
        # ... and flagged still when the activity says it should have written
        sel.append({"ts": "t", "ticker": "KXZYNPOS-26NOV-T2", "decision": "selected"})
        self.jsonl(f"selection_snapshot_{u}.jsonl", sel)
        self.write(f"heightened_{u}.jsonl", actor + "\n")          # no trips at all
        rows = {r["sink"]: r for r in rv.sec_data(DAY)["sinks"]}
        self.assertEqual((rows["ca_shadow"]["status"], rows["ca_shadow"]["activity"]), ("MISSING", 1))
        self.assertEqual((rows["heightened"]["status"], rows["heightened"]["activity"]), ("LOW", 0))

    def test_the_exit_book(self):
        # R-261125-07: what we still hold where the program ended, and whether the exit works
        u = DAY.isoformat()
        snap = [{"ts": "2026-11-25T09:00:00+00:00", "ticker": t, "series": t.split("-")[0], "pos": pos,
                 "avg_cents": avg, "mark_cents": mark, "last_cents": mark}
                for t, pos, avg, mark in (("KXHOUSERACE-AZ09-28-R", -2113.0, 84.0, 95.0),
                                          ("KXHOUSERACE-IN04-28-D", 951.0, 40.0, 6.5),
                                          ("KXPAID-1-T1", 10.0, 50.0, 55.0),
                                          ("KXFLAT-1-T1", 0.0, 50.0, 50.0))]
        self.jsonl("marks_2026-11-25.jsonl", snap)
        os.makedirs(os.path.dirname(rv.hourly_path(u)), exist_ok=True)
        with open(rv.hourly_path(u), "w", encoding="utf-8", newline="") as fh:
            fh.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\n"
                     "KXHOUSERACE,9,0,0,5000,1,1\nKXPAID,9,1.2,40,100,1,1\n")
        fills = [{"ts": _ts(DAY, 10), "fill_id": f"f{i}", "ticker": t, "series": t.split("-")[0],
                  "event_ticker": t.rsplit("-", 1)[0], "our_book_side": side, "yes_price_cents": 90.0,
                  "count": n, "is_taker": False, "is_pad": False}
                 for i, (t, side, n) in enumerate((("KXHOUSERACE-AZ09-28-R", "bid", 175.0),
                                                   ("KXHOUSERACE-AZ09-28-R", "ask", 5.0)))]
        for u2 in rv.utc_dates(DAY):
            self.jsonl(f"fills_{u2}.jsonl", [f for f in fills
                                             if datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat() == u2])
        with mock.patch.object(rv, "ensure_hourly", return_value={}), \
                mock.patch.object(rv.time, "time", return_value=datetime(2026, 11, 25, 9, 30, tzinfo=timezone.utc).timestamp()):
            ex = rv.sec_exits(DAY)
        rows = {x["ticker"]: x for x in ex["rows"]}
        self.assertEqual(sorted(rows), ["KXHOUSERACE-AZ09-28-R", "KXHOUSERACE-IN04-28-D"])   # paid and flat left out
        az = rows["KXHOUSERACE-AZ09-28-R"]
        self.assertEqual((az["closed_day"], az["days_to_flat"]), (175.0, round(2113 / 175, 1)))   # the adding fill not counted
        self.assertAlmostEqual(az["unrealized"], -232.43)
        self.assertEqual(rows["KXHOUSERACE-IN04-28-D"]["days_to_flat"], None)
        self.assertEqual((ex["markets"], ex["riding"], ex["closed_day"]), (2, 1, 175.0))
        L = []
        rv._ev_attribution({"attribution": {}, "exits": ex}, L.append)
        md = "\n".join(L)
        self.assertIn("**The exit book**", md)
        self.assertIn("| KXHOUSERACE-AZ09-28-R | -2,113 | 84.0c | 95.0c | -$232.43 | 175 | 12.1 |", md)
        self.assertIn("none closed", md)

    def test_config_versioning(self):
        self.write("extra_allow_series.json", json.dumps({"a": 1}))
        self.write("UNWIND_ONLY_WAVES", "")
        self.write("status_incentive_mm.json", "{}")
        first = rv.snapshot_config(DAY - timedelta(days=1))
        self.assertEqual(first["tracked_files"], 2)
        self.write("extra_allow_series.json", json.dumps({"a": 1, "b": 2}))
        self.write("payout_floor_switch.json", "{}")         # Kalshi's $0.01 minimum, set or moved
        out = rv.snapshot_config(DAY)
        self.assertEqual([(c["file"], c["change"]) for c in out["changes"][1:]],
                         [("payout_floor_switch.json", "added")])
        self.assertEqual(out["changes"][0]["file"], "extra_allow_series.json")
        self.assertIn("+1 keys (b)", out["changes"][0]["change"])


class LedgerTests(Base):
    def findings(self, day, items, **extra):
        p = os.path.join(self.review, day.isoformat(), "findings.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            json.dump({"findings": items, **extra}, fh)
        return p

    def test_lifecycle(self):
        f = {"fingerprint": "ops:sync-wedged", "kind": "ops", "severity": "p1", "title": "Sync wedged",
             "decision_needed": True, "metric": {"eval_after_days": 3, "recipe": "x"},
             "impact": {"usd_day": 0, "basis": "measured"}}
        self.findings(DAY, [f, {"title": "No fingerprint", "kind": "weird"}], lessons=["learned x"])
        res = rv.ledger_ingest(DAY)
        iid = res["ids"]["ops-sync-wedged"]
        self.assertEqual(iid, "R-261124-01")
        self.assertEqual(len(res["created"]), 2)
        it = rv.ledger_state()[iid]
        self.assertEqual(it["status"], "proposed")
        self.assertEqual(it["severity"], "P1")
        self.assertEqual(rv.ledger_state()["R-261124-02"]["kind"], "review")
        # same day again: no duplicate rows
        rv.ledger_ingest(DAY)
        self.assertEqual(len(rv.ledger_state()), 2)
        # next day: matched by fingerprint, seen twice
        d2 = DAY + timedelta(days=1)
        self.findings(d2, [f])
        res2 = rv.ledger_ingest(d2)
        self.assertEqual(res2["seen"], [iid])
        self.assertEqual(rv.ledger_state()[iid]["seen_days"], [DAY.isoformat(), d2.isoformat()])
        # decide, ship (by commit id), due, eval
        rv.ledger_append({"op": "decide", "id": iid, "status": "approved", "by": "jack", "note": "yes"})
        ev = rv.sec_ledger(d2, [{"sha": "abc1234", "subject": f"imm: fix ({iid})", "ids": [iid]}])
        self.assertEqual(ev["shipped_detected"], [iid])
        it = rv.ledger_state()[iid]
        self.assertEqual(it["status"], "shipped")
        ship_day = datetime.fromtimestamp(rv._ts_of(it["ship"]["at"]), rv.ET).date()
        self.assertEqual(rv.ledger_due(ship_day + timedelta(days=2)), [])
        self.assertEqual(rv.ledger_due(ship_day + timedelta(days=3))[0]["id"], iid)
        d3 = ship_day + timedelta(days=3)
        self.findings(d3, [], evaluations=[{"id": iid, "verdict": "verified", "delta_usd_day": 12.5}],
                      closures=[{"id": "R-261124-02", "status": "wontfix", "note": "by design"}])
        rv.ledger_ingest(d3)
        st = rv.ledger_state()
        self.assertEqual(st[iid]["status"], "verified")
        self.assertEqual(st["R-261124-02"]["status"], "wontfix")
        self.assertEqual(rv.ledger_stats()["verified_delta_usd_day"], 12.5)
        self.assertEqual(rv.ledger_due(d3), [])
        with open(os.path.join(self.review, "lessons.md")) as fh:
            self.assertIn("learned x", fh.read())

    def test_closed_fingerprint_reopens_as_new_item(self):
        f = {"fingerprint": "bug:x", "kind": "bug", "title": "x"}
        self.findings(DAY, [f])
        a = rv.ledger_ingest(DAY)["ids"]["bug-x"]
        rv.ledger_append({"op": "close", "id": a, "status": "closed"})
        d2 = DAY + timedelta(days=1)
        self.findings(d2, [f])
        b = rv.ledger_ingest(d2)["ids"]["bug-x"]
        self.assertNotEqual(a, b)

    def test_a_second_ingest_after_its_own_verdict_opens_no_duplicate(self):
        # R-261219-11, the 12/19 shape: the day's file sees the fingerprint AND evaluates its
        # item "verified" (terminal). The second ingest of that day used to open a new row.
        f = {"fingerprint": "book:dark-ls-trial", "kind": "data", "title": "dark"}
        self.findings(DAY, [f])
        a = rv.ledger_ingest(DAY)["ids"]["book-dark-ls-trial"]
        d2 = DAY + timedelta(days=1)
        self.findings(d2, [f], evaluations=[{"id": a, "verdict": "verified", "note": "re-confirmed"}])
        first = rv.ledger_ingest(d2)
        self.assertEqual((first["ids"]["book-dark-ls-trial"], first["created"]), (a, []))
        self.assertEqual(rv.ledger_state()[a]["status"], "verified")
        again = rv.ledger_ingest(d2)
        self.assertEqual((again["ids"]["book-dark-ls-trial"], again["created"]), (a, []))
        st = rv.ledger_state()
        self.assertEqual(list(st), [a])
        self.assertEqual(st[a]["seen_days"], [DAY.isoformat(), d2.isoformat()])
        self.assertEqual(len(st[a]["evals"]), 1)                 # and the verdict is not written twice
        # the day after, the closed fingerprint is a new finding, as before
        d3 = d2 + timedelta(days=1)
        self.findings(d3, [f])
        self.assertNotEqual(rv.ledger_ingest(d3)["ids"]["book-dark-ls-trial"], a)

    def test_a_same_day_rejection_holds_through_a_second_ingest(self):
        # Jack rejects the item during the day; the launcher's catch-up ingests the same file
        # again. It must stay one rejected row, not come back as a new proposed one.
        f = {"fingerprint": "strategy:close-the-book", "kind": "strategy", "title": "close it",
             "decision_needed": True}
        self.findings(DAY, [f])
        a = rv.ledger_ingest(DAY)["ids"]["strategy-close-the-book"]
        rv.ledger_append({"op": "decide", "id": a, "status": "rejected", "by": "jack", "note": "no"})
        again = rv.ledger_ingest(DAY)
        self.assertEqual((again["ids"]["strategy-close-the-book"], again["created"]), (a, []))
        st = rv.ledger_state()
        self.assertEqual((list(st), st[a]["status"]), ([a], "rejected"))

    def test_an_open_item_takes_the_fingerprint_over_a_closed_one_of_the_day(self):
        f = {"fingerprint": "bug:y", "kind": "bug", "title": "y"}
        self.findings(DAY, [f])
        a = rv.ledger_ingest(DAY)["ids"]["bug-y"]
        rv.ledger_append({"op": "close", "id": a, "status": "closed"})
        d2 = DAY + timedelta(days=1)
        self.findings(d2, [f])
        b = rv.ledger_ingest(d2)["ids"]["bug-y"]                  # a later day: a new item
        self.findings(d2, [f], closures=[{"id": a, "status": "closed", "note": "again"}])
        self.assertEqual(rv.ledger_ingest(d2)["ids"]["bug-y"], b)   # the open one, not the row the file closes

    def test_put_writes_only_whitelisted_files(self):
        p = rv.put(DAY, "findings.json", '{"findings": []}')
        self.assertTrue(p.endswith(os.path.join(DAY.isoformat(), "findings.json")))
        self.assertEqual(rv._load_json(p), {"findings": []})
        with self.assertRaises(SystemExit):
            rv.put(DAY, "findings.json", "[1, 2]")
        with self.assertRaises(SystemExit):
            rv.put(DAY, "findings.json", "{not json")
        with self.assertRaises(SystemExit):
            rv.put(DAY, "../../incentive_mm.py", "x")
        p2 = rv.put(DAY, "review.md", "# hi\n\n\n")
        with open(p2, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "# hi\n")

    def test_cli_decide_and_show(self):
        self.findings(DAY, [{"fingerprint": "data:y", "kind": "data", "title": "y"}])
        rv.ledger_ingest(DAY)
        self.assertEqual(rv.main(["ledger", "decide", "R-261124-01", "rejected", "--note", "no"]), 0)
        self.assertEqual(rv.ledger_state()["R-261124-01"]["status"], "rejected")
        self.assertEqual(rv.main(["ledger", "show", "R-999999-01"]), 1)
        self.findings(DAY, [{"fingerprint": "data:z", "kind": "data", "title": "z"}])
        rv.ledger_ingest(DAY)
        iid = [k for k, v in rv.ledger_state().items() if v["fingerprint"] == "data-z"][0]
        self.assertEqual(rv.main(["ledger", "close", iid, "--status", "fixed-elsewhere", "--note", "x"]), 0)
        self.assertEqual(rv.ledger_state()[iid]["status"], "fixed-elsewhere")


class RenderTests(unittest.TestCase):
    def test_tables_lists_money_and_ids(self):
        md = "\n".join([
            "Lead line with **bold** and `code`.", "",
            "| Market | Trading |", "|---|---:|", "| KXA | -$88 |", "| KXB | +$46 |", "",
            "- **One:** first", "  - nested", "- **Two:** see R-261124-02", "",
            "1. step one", "2. step two", ""])
        h = sr.md_html(md)
        self.assertIn("<b>bold</b>", h)
        self.assertIn("<code", h)
        self.assertIn("<table", h)
        self.assertIn("text-align:right", h)                          # ---: aligns right
        self.assertIn(f"color:{sr.RED}", h)                           # -$88 in red
        self.assertIn(f"color:{sr.GREEN}", h)                         # +$46 in green
        self.assertEqual(h.count("<ul"), 2)                           # nested list
        self.assertIn("<ol", h)
        self.assertIn("R-261124-02</span>", h)                        # id tag
        self.assertNotIn("**", h)

    def test_table_inside_a_numbered_item_keeps_the_list_together(self):
        md = "\n".join(["1. **First**", "   - a", "", "     | x | y |", "     |---|---:|", "     | 1 | 2 |", "",
                        "   - b", "", "2. **Second** with **`code` inside bold**", ""])
        h = sr.md_html(md)
        self.assertEqual(h.count("<ol"), 1)                               # one list: numbers continue
        self.assertLess(h.index("<table"), h.index("Second"))            # the table stays in item 1
        self.assertLess(h.index('">b</li>'), h.index("Second"))          # so does the bullet after it
        self.assertIn("<b><code", h)                                     # bold wraps code
        self.assertNotIn("**", h)
        self.assertIn('start="3"', sr.md_html("3. third\n4. fourth\n"))  # a list starting at 3

    def test_escapes_html(self):
        self.assertIn("&lt;script&gt;", sr.md_html("a <script>x</script> b"))

    def test_split_review(self):
        title, intro, secs = sr.split_review("\n".join([
            "# Tue: verdict", "Intro line.", "", "## What happened", "- a", "## Data", "b", ""]))
        self.assertEqual(title, "Tue: verdict")
        self.assertEqual(intro, "Intro line.")
        self.assertEqual([h for h, _ in secs], ["What happened", "Data"])


class MoatTests(Base):
    def _cycle_log(self, day, rows):
        """rows: (hh, mm, ticker, est_frac, pool) -> cycle_log files by UTC date."""
        by_u = defaultdict(list)
        for hh, mm, t, frac, pool in rows:
            z = datetime.fromtimestamp(_ts(day, hh, mm), timezone.utc)
            by_u[z.date().isoformat()].append(f"{z.strftime('%Y-%m-%dT%H:%M:%SZ')},{t},1,2,{frac},{pool}")
        for u, lines in by_u.items():
            self.write(f"cycle_log_{u}.csv", "ts,ticker,ext_bid,ext_ask,est_frac,pool_per_day\n"
                       + "\n".join(lines) + "\n")

    def test_cycle_share_is_pool_weighted(self):
        self._cycle_log(DAY, [(9, 0, "KXAAA-1-T1", 0.10, 100), (9, 0, "KXAAA-2-T1", 0.30, 300),
                              (9, 1, "KXAAA-1-T1", 0.10, 100), (9, 1, "KXAAA-2-T1", 0.30, 300),
                              (9, 1, "KXBBB-1-T1", 0.50, 0)])            # no pool: ignored
        sh = rv.cycle_share(DAY)
        self.assertAlmostEqual(sh["Fam KXAA"]["share"], (0.1 * 100 + 0.3 * 300) / 400)
        self.assertAlmostEqual(sh["Fam KXAA"]["pool_cov"], 400.0)       # per cycle, 2 cycles
        self.assertNotIn("Fam KXBB", sh)

    def test_a_rerun_for_an_old_day_reads_compressed_logs(self):
        # R-261124-03: day files older than 35 days are .gz; a re-run for one reads the same
        import imm_log_retention as ret
        self._cycle_log(DAY, [(9, 0, "KXAAA-1-T1", 0.10, 100), (9, 1, "KXAAA-1-T1", 0.10, 100),
                              (21, 0, "KXAAA-1-T1", 0.20, 100)])           # 21:00 ET is the next UTC day
        snap = self.jsonl(f"selection_snapshot_{DAY.isoformat()}.jsonl", [{"ts": "x", "ticker": "KXAAA-1-T1"}])
        share, times = rv.cycle_share(DAY), rv.cycle_times(DAY)
        rows = list(rv._iter_jsonl(snap))
        for name in os.listdir(self.status):
            if name.startswith(("cycle_log_", "selection_snapshot_")):
                self.assertEqual(ret.compress_file(os.path.join(self.status, name))["action"], "compressed")
        self.assertFalse(os.path.exists(snap))
        self.assertEqual((rv.cycle_share(DAY), rv.cycle_times(DAY)), (share, times))
        self.assertEqual(list(rv._iter_jsonl(snap)), rows)
        self.assertEqual(len(times), 3)

    def test_history_priors_and_edge_watch(self):
        # 28 days: KXGOOD steady; KXFADE's reward per $ resting halves in the last 7
        for i in range(28):
            d = DAY - timedelta(days=27 - i)
            fade = 5.0 if i >= 21 else 10.0
            self.archive(d, {"KXGOOD-1-T1": _row(rew=10, pnl=-2, rest=1000),
                             "KXFADE-1-T1": _row(rew=fade, pnl=-1, rest=1000)})
        self._cycle_log(DAY, [(9, 0, "KXGOOD-1-T1", 0.2, 100)])
        mo = rv.sec_moat(DAY)
        rows = rv._read_rows(os.path.join(rv.MOAT_DIR, "family_daily.csv"))
        self.assertEqual(len(rows), 56)
        self.assertEqual(mo["assets"]["days"], 28)
        today = {r["family"]: r for r in rows if r["day"] == DAY.isoformat()}
        self.assertAlmostEqual(float(today["Fam KXGO"]["share"]), 0.2)
        edge = {e["family"]: e for e in mo["edge"]}
        self.assertEqual(edge["Fam KXFA"]["verdict"], "eroding")
        self.assertAlmostEqual(edge["Fam KXFA"]["rew_per_1k_ratio"], 0.5)
        self.assertNotIn("Fam KXGO", edge)                                # steady
        self.assertTrue(all(e["share_ratio"] is None for e in mo["edge"]))  # 1 share day: not used
        pri = rv._load_json(os.path.join(rv.MOAT_DIR, "priors.json"))
        g = pri["families"]["Fam KXGO"]
        self.assertAlmostEqual(g["raw"]["rew_per_1k"], 10.0)
        self.assertAlmostEqual(g["raw"]["tax"], 0.2)
        # second run: nothing re-added except the day itself; share kept
        mo2 = rv.sec_moat(DAY)
        self.assertEqual(mo2["rows_added"], 2)
        self.assertEqual(len(rv._read_rows(os.path.join(rv.MOAT_DIR, "family_daily.csv"))), 56)

    def test_the_dashboards_family_lines_are_the_files_own_numbers(self):
        """Jack 2026-12-28: "1-5", to "where the tax comes from" and "pool share by family"."""
        self.assertEqual(rv.family_brief(DAY), {})                              # no file yet
        for i in range(28):                                                      # as in the edge-watch test above
            d = DAY - timedelta(days=27 - i)
            fade = 5.0 if i >= 21 else 10.0
            self.archive(d, {"KXGOOD-1-T1": _row(rew=10, pnl=-2, rest=1000),
                             "KXFADE-1-T1": _row(rew=fade, pnl=-1, rest=1000)})
        mo = rv.sec_moat(DAY)
        b = rv.family_brief(DAY)
        self.assertEqual((b["to"], b["from"], b["days"], b["days_read"]),
                         (DAY.isoformat(), (DAY - timedelta(days=6)).isoformat(), 7, 7))
        self.assertEqual([(f["family"], f["rew"], f["pnl"], f["net"], f["tax"], f["days"]) for f in b["fams"]],
                         [("Fam KXGO", 70.0, -14.0, 56.0, 0.2, 7), ("Fam KXFA", 35.0, -7.0, 28.0, 0.2, 7)])   # largest loss first
        self.assertEqual(b["book"], {"rew": 105.0, "pnl": -21.0, "net": 84.0, "tax": 0.2})
        # every family the edge watch could read, steady ones too (the review's own section lists only the movers)
        self.assertEqual([(e["family"], e["verdict"], e["rew_per_1k_ratio"]) for e in b["edge"]],
                         [("Fam KXFA", "eroding", 0.5), ("Fam KXGO", "steady", 1.0)])
        self.assertEqual([(e["family"], e["verdict"]) for e in mo["edge"]], [("Fam KXFA", "eroding")])
        self.assertEqual((b["edge"][0]["family"], b["edge"][0]["verdict"], b["edge"][0]["rew_per_1k"],
                          b["edge"][0]["rew_per_1k_base"]), ("Fam KXFA", "eroding", 5.0, 10.0))
        self.assertEqual(b["edge_days"], [rv.EDGE_RECENT, rv.EDGE_BASE])
        # the review has not written today's row yet: the window ends on the file's newest day
        late = rv.family_brief(DAY + timedelta(days=2))
        self.assertEqual((late["to"], late["fams"]), (b["to"], b["fams"]))
        self.assertEqual(rv.family_brief(DAY - timedelta(days=40)), {})        # before the file's first day
        self.assertEqual(rv.family_brief(DAY, days=2)["book"]["rew"], 30.0)

    def test_the_family_lines_split_trading_only_where_every_row_has_the_split(self):
        rows = [{"day": "2026-11-23", "family": "A", "rew": 10, "pnl": -6, "pnl_new": -4, "pnl_carry": -2},
                {"day": "2026-11-24", "family": "A", "rew": 10, "pnl": -3, "pnl_new": -1, "pnl_carry": -2},
                {"day": "2026-11-23", "family": "B", "rew": 0, "pnl": 5},                 # an older row: no split
                {"day": "2026-11-24", "family": "B", "rew": 0, "pnl": -1, "pnl_new": -1, "pnl_carry": 0},
                {"day": "2026-11-10", "family": "A", "rew": 99, "pnl": -99}]                # before the window
        rv._write_rows(os.path.join(rv.MOAT_DIR, "family_daily.csv"), rows, rv.FAMILY_DAILY_COLS)
        b = rv.family_brief(DAY)
        a, bb = b["fams"]
        self.assertEqual((a["family"], a["pnl"], a["pnl_new"], a["pnl_carry"], a["tax"]), ("A", -9.0, -5.0, -4.0, 0.45))
        self.assertEqual((bb["family"], bb["pnl"], bb["pnl_new"], bb["pnl_carry"], bb["tax"], bb["net"]),
                         ("B", 4.0, None, None, None, 4.0))
        self.assertEqual((b["days_read"], b["book"], b["edge"]), (2, {"rew": 20.0, "pnl": -5.0, "net": 15.0, "tax": 0.25}, []))

    def test_the_family_lines_carry_four_weeks_beside_the_last_one(self):
        """Jack 2026-12-28: "Yes", to "28 days beside 7 in the tax table, plus a count of weeks over 90%"."""
        rows = [{"day": "2026-11-24", "family": "A", "rew": 100, "pnl": -95, "pnl_new": -90, "pnl_carry": -5},   # over: 95%
                {"day": "2026-11-17", "family": "A", "rew": 100, "pnl": -50},              # half its rewards: not over
                {"day": "2026-11-10", "family": "A", "rew": 10, "pnl": -30},               # over
                {"day": "2026-11-03", "family": "A", "rew": 0, "pnl": -40},                # a loss on no rewards: over
                {"day": "2026-10-27", "family": "A", "rew": 999, "pnl": -999},             # a day before the 28
                {"day": "2026-11-24", "family": "B", "rew": 0, "pnl": -4, "pnl_new": -4, "pnl_carry": 0},   # under $25: noise
                {"day": "2026-11-10", "family": "B", "rew": 50, "pnl": 10},
                {"day": "2026-11-03", "family": "C", "rew": 20, "pnl": -19}]               # 95% of $20: under $25
        rv._write_rows(os.path.join(rv.MOAT_DIR, "family_daily.csv"), rows, rv.FAMILY_DAILY_COLS)
        b = rv.family_brief(DAY)
        self.assertEqual((b["long_days"], b["long_from"], b["long_days_read"], b["weeks"], b["days_read"]),
                         (28, "2026-10-28", 4, 4, 1))
        self.assertEqual((b["week_over"], b["week_min_usd"]), (rv.FAM_WEEK_OVER, rv.FAM_WEEK_MIN_USD))
        self.assertEqual(b["book"], {"rew": 100.0, "pnl": -99.0, "net": 1.0, "tax": 0.99})
        self.assertEqual(b["book_long"], {"rew": 280.0, "pnl": -228.0, "net": 52.0, "tax": 0.8143})
        a, bb, c = b["fams"]
        self.assertEqual((a["family"], a["pnl"], a["tax"], a["rew_long"], a["pnl_long"], a["net_long"], a["tax_long"],
                          a["days_long"], a["weeks_over"], a["weeks_read"]),
                         ("A", -95.0, 0.95, 210.0, -215.0, -5.0, 1.0238, 4, 3, 4))
        self.assertEqual([(w["to"], w["tax"], w["over"]) for w in a["weeks"]],                # oldest first
                         [("2026-11-03", None, True), ("2026-11-10", 3.0, True), ("2026-11-17", 0.5, False),
                          ("2026-11-24", 0.95, True)])
        self.assertEqual((bb["family"], bb["tax_long"], bb["net_long"], bb["weeks_over"], bb["weeks_read"]),
                         ("B", -0.12, 56.0, 0, 2))
        # a family with rows only in the longer window: listed, with nothing in the shorter one
        self.assertEqual((c["family"], c["days"], c["pnl"], c["pnl_new"], c["tax"], c["pnl_long"], c["weeks_over"],
                          c["weeks_read"]), ("C", 0, 0.0, None, None, -19.0, 0, 1))
        two = rv.family_brief(DAY, long_days=14)
        self.assertEqual((two["weeks"], [f["family"] for f in two["fams"]]), (2, ["A", "B"]))
        self.assertEqual((two["fams"][0]["weeks_over"], two["fams"][0]["tax_long"]), (1, 0.725))

    def test_inside_a_family_its_series_tie_to_its_line(self):
        """Jack 2026-12-28: "Yes", to "tap a family to see its series"."""
        self.archive(DAY, {"KXGOOD-1-T1": _row(rew=10, pnl=-6, cr=-4, cs=1, cts=50),
                           "KXGOLD-1-T1": _row(rew=5, pnl=2), "KXGONE-1-T1": _row(), "KXGOAL-1-T1": _row(rew=1, pnl=-1),
                           "KXGOSH-1-T1": _row(),                                 # nothing in either window: not a line
                           "KXFADE-A-T1": _row(rew=3, pnl=-2), "KXFADE-A-T2": _row(rew=1, pnl=-1),
                           "KXFADE-B-T1": _row(rew=2, pnl=1)})
        self.archive(DAY - timedelta(days=1), {"KXGOOD-1-T1": _row(rew=500, pnl=-500)}, ok=False)   # a day not ok: left out
        self.archive(DAY - timedelta(days=10), {"KXGOOD-1-T1": _row(rew=20, pnl=-30), "KXGONE-1-T1": _row(pnl=-7)})
        self.archive(DAY - timedelta(days=40), {"KXGOOD-1-T1": _row(rew=999, pnl=-999)})            # before the 28
        s = rv.family_series(DAY)
        self.assertEqual((s["to"], s["from"], s["days"], s["long_days"], s["days_read"], s["long_days_read"]),
                         (DAY.isoformat(), (DAY - timedelta(days=6)).isoformat(), 7, 28, 1, 2))
        self.assertEqual(len(s["missing"]), 26)
        self.assertIn((DAY - timedelta(days=1)).isoformat(), s["missing"])
        g = s["fams"]["Fam KXGO"]
        self.assertEqual((g["by"], g["n"], [r["name"] for r in g["rows"]], g["other"]["n"]),
                         ("series", 4, ["KXGOOD", "KXGOAL", "KXGONE", "KXGOLD"], 0))          # largest loss first
        self.assertEqual(g["rows"][0], {"name": "KXGOOD", "pnl": -6.0, "pnl_new": -3.0, "pnl_carry": -3.0, "rew": 10.0,
                                        "net": 4.0, "tax": 0.6, "cts": 50, "pnl_long": -36.0, "rew_long": 30.0,
                                        "net_long": -6.0, "tax_long": 1.2})
        self.assertEqual(g["sum"], {"pnl": -5.0, "rew": 16.0, "pnl_long": -42.0, "rew_long": 36.0, "net": 11.0,
                                    "tax": 0.3125, "net_long": -6.0, "tax_long": 1.1667})
        self.assertEqual(g["sum"]["pnl"], rv.family_rows_for(DAY.isoformat())["Fam KXGO"]["pnl"])   # the family's own line
        # one series is no table: the family is cut by event
        f = s["fams"]["Fam KXFA"]
        self.assertEqual((f["by"], [(r["name"], r["pnl"], r["rew"]) for r in f["rows"]]),
                         ("event", [("KXFADE-A", -3.0, 4.0), ("KXFADE-B", 1.0, 2.0)]))
        # what is left out is summed, so the rows and "other" still come to the family
        with mock.patch.object(rv, "FAM_SERIES_WORST", 1), mock.patch.object(rv, "FAM_SERIES_WORST_LONG", 1), \
                mock.patch.object(rv, "FAM_SERIES_BEST", 1):
            g = rv.family_series(DAY)["fams"]["Fam KXGO"]
        self.assertEqual(([r["name"] for r in g["rows"]], g["other"]),
                         (["KXGOOD", "KXGOLD"], {"n": 2, "pnl": -1.0, "rew": 1.0, "pnl_long": -8.0, "rew_long": 1.0}))
        self.assertEqual(sum(r["pnl"] for r in g["rows"]) + g["other"]["pnl"], g["sum"]["pnl"])
        self.assertEqual(rv.family_series(DAY - timedelta(days=60))["fams"], {})

    def test_family_trading_splits_into_new_fills_and_carry(self):
        # R-261208-08 (Jack 2026-12-09): the Politics floor watch could not tell a quoting loss
        # from 59 dead markets re-marking. family_daily.csv now carries pnl_new + pnl_carry = pnl
        # (the archive's cr + cs), old rows are back-filled when their family still sums to the
        # same pnl, and the family watch reads the split, skipping a day without one.
        d0, d1 = DAY - timedelta(days=2), DAY - timedelta(days=1)
        for d in (d0, d1, DAY):
            # a new fill lost $8 and the old position re-marked -$30 and settled +$5: pnl -$33
            self.archive(d, {"KXAAA-1-T1": _row(rew=20, pnl=-33, cr=-30, cs=5, rest=1000),
                             "KXBBB-1-T1": _row(rew=4, pnl=1, cr=0, cs=0, rest=100)})
        os.makedirs(rv.MOAT_DIR, exist_ok=True)
        path = os.path.join(rv.MOAT_DIR, "family_daily.csv")
        # rows written before the split: d0 sums the same (back-filled); d1's KXAA was grouped
        # differently then (another pnl), so it stays blank rather than mis-split
        rv._write_rows(path, [
            {"day": d0.isoformat(), "family": "Fam KXAA", "rew": 20, "pnl": -33, "net": -13, "rest": 1000},
            {"day": d0.isoformat(), "family": "Fam KXBB", "rew": 4, "pnl": 1, "net": 5, "rest": 100},
            {"day": d1.isoformat(), "family": "Fam KXAA", "rew": 20, "pnl": -50, "net": -30, "rest": 1000},
            {"day": d1.isoformat(), "family": "Fam KXBB", "rew": 4, "pnl": 1, "net": 5, "rest": 100}],
            rv.FAMILY_DAILY_COLS)
        mo = rv.sec_moat(DAY)
        rows = {(r["day"], r["family"]): r for r in rv._read_rows(path)}
        a = rows[(DAY.isoformat(), "Fam KXAA")]
        self.assertEqual((float(a["pnl_new"]), float(a["pnl_carry"]), float(a["pnl"])), (-8.0, -25.0, -33.0))
        self.assertEqual(float(rows[(d0.isoformat(), "Fam KXAA")]["pnl_new"]), -8.0)
        self.assertEqual(rows[(d1.isoformat(), "Fam KXAA")]["pnl_new"], "")
        self.assertEqual(float(rows[(d1.isoformat(), "Fam KXBB")]["pnl_carry"]), 0.0)
        self.assertEqual(mo["split_filled"], 3)                   # d0 x2 and d1's KXBB
        for r in rows.values():
            if r["pnl_new"] != "":
                self.assertAlmostEqual(float(r["pnl_new"]) + float(r["pnl_carry"]), float(r["pnl"]))
        self.assertEqual(rv.sec_moat(DAY)["split_filled"], 0)    # d1's KXAA stays blank
        # the watch: 3 days of KXAA, d1 skipped (no split), never read as 0
        res = rv.watches_ingest(DAY, [
            {"type": "family", "title": "aa new", "family": "Fam KXAA", "metric": "pnl_new", "days": 3, "min": -10},
            {"type": "family", "title": "aa carry", "family": "Fam KXAA", "metric": "pnl_carry", "days": 3,
             "min": -100},
            {"type": "family", "title": "aa net new", "family": "Fam KXAA", "metric": "net_new", "days": 3,
             "min": 0},
            {"type": "family", "title": "aa net", "family": "Fam KXAA", "metric": "net", "days": 3, "min": -60}], [])
        self.assertEqual(len(res["added"]), 4, res)
        st = {r["title"]: (r["state"], r.get("value")) for r in rv.eval_watches(DAY)["results"]}
        self.assertEqual(st["aa new"], ("FIRING", -16.0))
        self.assertEqual(st["aa carry"], ("ok", -50.0))
        self.assertEqual(st["aa net new"], ("ok", 24.0))          # rewards 40 + new fills -16
        self.assertEqual(st["aa net"], ("ok", -56.0))             # net reads every day, d1 too
        # a window with no split stored reads as a missing input
        rv._write_rows(path, [{"day": DAY.isoformat(), "family": "Fam KXAA", "rew": 1, "pnl": -1, "net": 0}],
                       rv.FAMILY_DAILY_COLS)
        self.assertIsNone(rv._family_value(DAY, {"family": "Fam KXAA", "metric": "pnl_new", "days": 1}))
        self.assertEqual(rv._family_value(DAY, {"family": "Fam KXAA", "metric": "net", "days": 1}), 0.0)

    def test_counterfactual_nets_by_family_tax(self):
        os.makedirs(rv.MOAT_DIR, exist_ok=True)
        rv._write_json(os.path.join(rv.MOAT_DIR, "priors.json"), {
            "book": {"tax": 0.5}, "families": {"Fam KXTA": {"prior": {"tax": 0.8}}}})
        rows = [{"event": "KXTAX-1", "series": "KXTAX", "pool": 100, "est": 10.0, "n": 1, "n_est": 1,
                 "reason": "capacity"},
                {"event": "KXNEW-1", "series": "KXNEW", "pool": 100, "est": 8.0, "n": 1, "n_est": 1,
                 "reason": "capacity"}]
        with open(os.path.join(rv.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": 1.0, "val": {"rows": rows, "ctx": {}}}, fh)
        top = {x["event"]: x for x in rv.sec_counterfactual(DAY)["top_estimated"]}
        self.assertAlmostEqual(top["KXTAX-1"]["est_net"], round(10 * 0.72 * 0.2, 2))
        self.assertAlmostEqual(top["KXNEW-1"]["est_net"], round(8 * 0.72 * 0.5, 2))  # book tax
        self.assertEqual([x["event"] for x in rv.sec_counterfactual(DAY)["top_estimated"]],
                         ["KXNEW-1", "KXTAX-1"])                          # ranked by net

    def test_playbook_rules_are_appended_by_ingest(self):
        p = os.path.join(self.review, DAY.isoformat(), "findings.json")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            json.dump({"findings": [], "playbook": [
                {"rule": "new ladders start at x1", "applies_to": "event ladders", "evidence": "R-261124-02"},
                {"rule": "  "}]}, fh)
        rv.ledger_ingest(DAY)
        with open(os.path.join(rv.MOAT_DIR, "playbook.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("[R-261124-02] event ladders: new ladders start at x1", text)
        self.assertEqual(text.count("\n- "), 1)

    def test_edge_line_in_the_email(self):
        ev = {"moat": {"edge": [{"family": "Elections", "verdict": "eroding", "lead": 0.65,
                                 "share_ratio": 0.65},
                                {"family": "Rotten Tomatoes", "verdict": "strengthening", "lead": 1.4,
                                 "share_ratio": None}]}}
        self.assertEqual(sr.edge_line(ev), "Elections pool share -35% (eroding); "
                                           "Rotten Tomatoes rewards per $1k resting +40% (strengthening)")


class PriorsLineTests(unittest.TestCase):
    def test_every_family_prior_prints(self):
        # R-261125-04: a 12-entry cut dropped exactly the three worst families
        tops = [{"family": f"F{i:02d}", "net_per_1k": 10 - i, "rew_per_1k": 1.0, "tax": 0.5, "days": 30}
                for i in range(15)]
        L = []
        rv._ev_moat({"moat": {"assets": {}, "priors_book": {}, "priors_top": tops}}, L.append)
        md = "\n".join(L)
        self.assertIn("all 15 families", md)
        for i in range(15):
            self.assertIn(f"- F{i:02d}: net", md)
        self.assertLess(md.index("- F00:"), md.index("- F14:"))       # best net first


class RetentionStatusTests(Base):
    """R-261124-03: the evidence pack reports imm_log_retention's last run."""

    def test_reads_last_run_and_the_manifest(self):
        import time
        self.assertEqual(rv.retention_status(), {"present": False})
        rdir = os.path.join(self.status, "retention")
        os.makedirs(rdir)
        now = time.time()
        with open(os.path.join(rdir, "last_run.json"), "w") as fh:
            json.dump({"ts": datetime.fromtimestamp(now - 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "mode": "apply", "compressed": 2, "in_gb": 1.5, "freed_gb": 1.2, "remaining": 3,
                       "remaining_gb": 4.0, "held": 1, "held_reasons": {"ET day not in the day archive": 1},
                       "failed": [{"file": "orders_2026-10-01.jsonl", "reason": "verify failed"}],
                       "conflicts": []}, fh)
        with open(os.path.join(rdir, "manifest.jsonl"), "w") as fh:
            for r in ({"action": "compressed", "size": 1000, "gz_size": 100},
                      {"action": "removed_plain", "size": 500},
                      {"action": "failed", "size": 7},
                      {"action": "restored", "size": 1000}):
                fh.write(json.dumps(r) + "\n")
        rt = rv.retention_status(now=now)
        self.assertEqual((rt["mode"], rt["compressed"], rt["age_h"]), ("apply", 2, 1.0))
        self.assertEqual((rt["lifetime_files"], rt["lifetime_restored"]), (2, 1))
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": now,
                                 "system": {"retention": rt}})
        self.assertIn("Log retention (imm_log_retention, R-261124-03)", md)
        self.assertIn("2 files compressed (1.5 GB in), 1.2 GB freed", md)
        self.assertIn("Log retention FAILURES", md)
        self.assertNotIn("STALE", md)
        md0 = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": now,
                                  "system": {"retention": {"present": False}}})
        self.assertIn("Log retention: no run yet", md0)

    def test_the_crypto_fleets_logs_stay_out_of_the_ratio_the_runway_uses(self):
        # 2026-11-30: the job also gzips the crypto fleet's console logs (kind fleet_log); gzip
        # keeps 7-10% of them against ~15% of the IMM's day files, which the runway model
        # applies the ratio to
        import time
        rdir = os.path.join(self.status, "retention")
        os.makedirs(rdir)
        now = time.time()
        with open(os.path.join(rdir, "last_run.json"), "w") as fh:
            json.dump({"ts": datetime.fromtimestamp(now - 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "mode": "apply", "compressed": 2, "in_gb": 2.0, "freed_gb": 1.8, "remaining": 0,
                       "remaining_gb": 0.0, "held": 0, "failed": [], "conflicts": [],
                       "fleet_candidates": 1, "fleet_candidates_gb": 1.0, "fleet_freed_gb": 0.92,
                       "fleet_idle_days": 7}, fh)
        with open(os.path.join(rdir, "manifest.jsonl"), "w") as fh:
            for r in ({"action": "compressed", "kind": "cycle_log", "size": 1000, "gz_size": 150},
                      {"action": "compressed", "kind": "fleet_log", "dir": "crypto-touch",
                       "size": 1_000_000_000, "gz_size": 80_000_000}):
                fh.write(json.dumps(r) + "\n")
        rt = rv.retention_status(now=now)
        self.assertEqual(rt["lifetime_gz_ratio"], 0.15)              # the IMM's file alone
        self.assertEqual(rt["lifetime_fleet_freed_gb"], 0.9)
        self.assertEqual(rt["lifetime_files"], 2)
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": now,
                                 "system": {"retention": rt}})
        self.assertIn("the crypto fleet's logs idle 7+ days: 1 files, 1.0 GB, 0.92 GB freed", md)
        self.assertIn("(0.9 GB of it crypto fleet logs)", md)


class MeasureTests(Base):
    def test_before_after(self):
        split = DAY
        for i in range(1, 4):
            self.archive(split - timedelta(days=i), {"KXRT-A-1": _row(rew=10, pnl=-5), "KXZZ-B-1": _row(rew=99)})
            self.archive(split + timedelta(days=i), {"KXRT-A-1": _row(rew=12, pnl=1), "KXZZ-B-1": _row(rew=99)})
        out = rv.measure("^KXRT", None, split.isoformat(), 3, 3)
        self.assertEqual(out["before"]["days"], 3)
        self.assertAlmostEqual(out["before"]["net_day"], 5)
        self.assertAlmostEqual(out["after"]["net_day"], 13)
        self.assertAlmostEqual(out["delta_net_day"], 8)

    def test_rewards_per_supply_are_not_compared_across_the_complete_program_read(self):
        """12/05: program_history's totals step up the first day refresh_programs
        reads Kalshi's whole program list (its rows say "read": "complete")."""
        split = DAY
        for i in range(1, 4):
            self.archive(split - timedelta(days=i), {"KXRT-A-1": _row(rew=10)})
            self.archive(split + timedelta(days=i), {"KXRT-A-1": _row(rew=10)})
        self.jsonl("program_history.jsonl", [
            {"date": (split + timedelta(days=i)).isoformat(), "series": "KXRT",
             "total_reward_raw": 1e6 if i < 0 else 3e6, **({"read": "complete"} if i > 0 else {})}
            for i in range(-3, 4) if i])
        out = rv.measure("^KXRT", None, split.isoformat(), 3, 3)
        self.assertEqual((out["before"]["rew_per_supply"], out["after"]["rew_per_supply"]), (None, None))
        self.assertIn("from " + (split + timedelta(days=1)).isoformat(), out["supply_note"])
        # one read on both sides: compared as before
        self.jsonl("program_history.jsonl", [{"date": (split + timedelta(days=i)).isoformat(), "series": "KXRT",
                                              "total_reward_raw": 1e6} for i in range(-3, 4) if i])
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)    # drops the day caches
        out = rv.measure("^KXRT", None, split.isoformat(), 3, 3)
        self.assertEqual((out["before"]["rew_per_supply"], out["after"]["rew_per_supply"]), (10.0, 10.0))
        self.assertNotIn("supply_note", out)

    def test_idle_days_do_not_crash(self):
        """The 11/26 headless run: measure died on a scope idle for a day."""
        split = DAY
        for i in range(1, 4):
            self.archive(split - timedelta(days=i), {"KXZZ-B-1": _row(rew=99)})          # the scope idle before
            self.archive(split + timedelta(days=i), {"KXRT-A-1": _row(rew=12, fills=2, rest=500)})
        out = rv.measure("^KXRT", None, split.isoformat(), 3, 3)
        self.assertEqual((out["before"]["net_day"], out["after"]["net_day"]), (0.0, 12.0))


class CollectAndSendTests(Base):
    def setUp(self):
        super().setUp()
        self.archive(DAY, {"KXAAA-1-T1": _row(rew=50, pnl=-10)})
        self.write("status_incentive_mm.json", json.dumps({"updated_at": "2026-11-25T09:00:00Z",
                                                           "markets_line": "1/2 mkts quoted"}))
        os.makedirs(os.path.join(self.root, "run-logs"), exist_ok=True)
        with open(os.path.join(self.root, "run-logs", "sync-kl-main.log"), "w") as fh:
            fh.write("2026-11-24 00:15:02 Already up to date.\n2026-11-24 00:45:02 ! MERGE FAILED (exit 128)\n")

    def _collect(self):
        with mock.patch.object(rv, "_ps_json", return_value=[{"n": "KL imm x", "s": "Ready", "r": 1, "l": "t"}]), \
                mock.patch.object(rv, "_run", return_value=(0, "")):
            return rv.collect(DAY, bootstrap_days=0)

    def test_collect_writes_pack_and_survives_missing_inputs(self):
        ev = self._collect()
        d = os.path.join(self.review, DAY.isoformat())
        self.assertTrue(os.path.exists(os.path.join(d, "evidence.json")))
        with open(os.path.join(d, "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 1. Scorecard", md)
        self.assertIn("## 9. Ledger", md)
        md.encode("cp1252", errors="strict")
        self.assertAlmostEqual(ev["scorecard"]["day_totals"]["net"], 40)
        self.assertEqual(ev["system"]["sync"]["failure_streak"], 1)
        self.assertEqual(ev["system"]["tasks"]["failing"][0]["task"], "KL imm x")
        self.assertIn("counterfactual", ev)
        with mock.patch.object(rv, "sec_attribution", side_effect=RuntimeError("boom")), \
                mock.patch.object(rv, "_ps_json", return_value=[]), \
                mock.patch.object(rv, "_run", return_value=(0, "")):
            ev2 = rv.collect(DAY, bootstrap_days=0)
        self.assertIn("boom", ev2["errors"]["attribution"])

    def test_a_due_recheck_renders_and_a_failing_section_keeps_the_pack(self):
        # R-261127-05: on 11/27 the first recheck row that came due had no "shipped" key; the
        # renderer's KeyError left evidence.md at 0 bytes, collect exited 1, nothing alerted
        d = os.path.join(self.review, DAY.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump({"findings": [{"fingerprint": "loss:rain", "kind": "loss", "title": "rain books",
                                     "recheck_on": DAY.isoformat()}], "compound": [], "watches": []}, fh)
        rv.ledger_ingest(DAY)
        due = rv.ledger_due(DAY)
        self.assertEqual([x["why"] for x in due], ["recheck"])
        self.assertEqual(set(due[0]), {"id", "title", "why", "due", "shipped", "status", "metric"})
        ev = self._collect()
        with open(os.path.join(d, "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn(f"recheck due {DAY.isoformat()}", md)
        self.assertNotIn("FAILED TO RENDER", md)
        self.assertNotIn("render", ev["errors"])
        # a section that raises: the rest of the pack renders, the failure is named under the head
        # and in evidence.json, and collect returns
        boom = lambda ev, a: a("partial line") or {}["missing"]  # noqa: E731
        sections = tuple((n, boom if n.startswith("9.") else f) for n, f in rv.EV_SECTIONS)
        with mock.patch.object(rv, "EV_SECTIONS", sections):
            ev2 = self._collect()
        with open(os.path.join(d, "evidence.md"), encoding="utf-8") as fh:
            md2 = fh.read()
        self.assertIn("**Section 9. Ledger FAILED TO RENDER** (KeyError: 'missing'", md2)
        self.assertIn("**Sections that failed to render", md2)
        self.assertLess(md2.index("Sections that failed to render"), md2.index("## 1. Scorecard"))
        self.assertIn("partial line", md2)
        self.assertIn("## 10. The moat", md2)
        self.assertIn("## 15. Farming ideas", md2)
        self.assertIn("9. Ledger: KeyError", ev2["errors"]["render"])
        with open(os.path.join(d, "evidence.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["render_failed"][0]["section"], "9. Ledger")
        self.assertFalse(os.path.exists(os.path.join(d, "evidence.md.tmp")))

    def test_the_pack_is_also_written_in_sections(self):
        # R-261209-08 (Jack 2026-12-10: "do 4"): the 12/09 pack ran 327 KB, past one read
        d = os.path.join(self.review, DAY.isoformat())
        sd = os.path.join(d, "sections")
        os.makedirs(sd, exist_ok=True)
        with open(os.path.join(sd, "99.md"), "w", encoding="utf-8") as fh:
            fh.write("an older run's section")
        self._collect()
        with open(os.path.join(d, "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        files = sorted(os.listdir(sd))
        self.assertNotIn("99.md", files)                       # the older run's file is gone
        want = {"index.md", "head.md"} | {rv.section_key(n) + ".md" for n, _f in rv.EV_SECTIONS}
        want.remove("6g.md")                                   # account B: no part without its state
        self.assertEqual(set(files), want)
        for f in want - {"index.md"}:                          # the same render as the pack
            with open(os.path.join(sd, f), encoding="utf-8") as fh:
                part = fh.read().strip("\n")
            self.assertIn(part, md, f)
        with open(os.path.join(sd, "index.md"), encoding="utf-8") as fh:
            index = fh.read()
        self.assertIn("| 6e | 6e. Risk daemon (warnings) |", index)
        self.assertIn("| head | Head |", index)
        # the CLI's reader: from evidence.json, in pack order, by number or by words
        with open(os.path.join(d, "evidence.json"), encoding="utf-8") as fh:
            ev = json.load(fh)
        text, unknown = rv.evidence_text(ev, ["15", "risk daemon", "head", "nope"])
        self.assertEqual(unknown, ["nope"])
        self.assertTrue(text.startswith("# "), text[:40])      # the head first
        self.assertLess(text.index("6e. Risk daemon"), text.index("15. Farming ideas"))
        self.assertNotIn("## 1. Scorecard", text)
        idx, unknown = rv.evidence_text(ev, [])
        self.assertEqual(unknown, [])
        self.assertIn("| 0b | 0b. North star |", idx)
        self.assertEqual(rv.pick_sections(["0B", "6"]),
                         (["0b. North star", "6. System health"], []))          # a number matches exactly
        # a fault writing the sections costs only the sections: the pack and collect stand
        os.remove(os.path.join(d, "evidence.md"))
        with mock.patch.object(rv, "write_evidence_sections", side_effect=OSError("disk")):
            self._collect()
        self.assertTrue(os.path.exists(os.path.join(d, "evidence.md")))

    def test_a_head_that_fails_leaves_a_stub_and_raises(self):
        d = os.path.join(self.review, DAY.isoformat())
        with mock.patch.object(rv, "_ev_head", side_effect=KeyError("day")):
            with self.assertRaises(RuntimeError):
                self._collect()
        with open(os.path.join(d, "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("The pack failed to render", md)
        self.assertLess(len(md.encode("utf-8")), 8192)     # under the launcher's floor, so it alerts
        with open(os.path.join(d, "evidence.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["errors"]["render"], "the whole pack failed to render")

    def _write_review(self):
        d = os.path.join(self.review, DAY.isoformat())
        with open(os.path.join(d, "review.md"), "w", encoding="utf-8") as fh:
            fh.write("# Verdict\n\n1. Fix the sync [[fp:ops:sync-wedged]]\n")
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump({"verdict": "A clean day; one thing needs you.", "findings": [
                {"fingerprint": "ops:sync-wedged", "kind": "ops", "severity": "P1", "title": "t",
                 "decision_needed": True,
                 "email": {"headline": "The repo sync is stuck", "why": "GitHub and the box diverged.",
                           "fix": "Merge and push.", "value": "keeps code backed up"}},
                {"fingerprint": "bug:long", "kind": "bug", "severity": "P2",
                 "title": "A very long technical title " + "x" * 120,
                 "summary": "First sentence explains it. Second sentence does not show.",
                 "impact": {"usd_day": 12.4, "basis": "measured"}}]}, fh)
        rv.ledger_ingest(DAY)
        return d

    def test_email_fields_fall_back_to_short_versions(self):
        f = {"title": "word " * 40, "summary": "It breaks. Then more.", "plan": {"change": "Do X. And Y."},
             "impact": {"usd_day": 25, "basis": "modelled"}}
        e = sr.email_fields(f)
        self.assertLessEqual(len(e["headline"]), 93)
        self.assertTrue(e["headline"].endswith("..."))
        self.assertEqual(e["why"], "It breaks.")
        self.assertEqual(e["fix"], "Do X.")
        self.assertEqual(e["value"], "~$25/day (modelled)")

    def test_email_cards_numbers_and_attachment(self):
        self._collect()
        d = self._write_review()
        subject, page, text, attach = sr.build(DAY)
        self.assertEqual(subject, "IMM review Tue 11/24: +$40 net | 1 waiting on you, 1 new | The repo sync is stuck")
        self.assertIn("Today&#x27;s decisions", page)
        self.assertIn("WAITING ON YOU (1)", text)
        self.assertIn("The repo sync is stuck", page)
        self.assertIn("do R-261124-01", page)
        self.assertIn("A very long technical title", page)          # in Everything found today
        self.assertIn("Everything found today", page)
        self.assertIn("A clean day; one thing needs you.", page)
        self.assertIn("Fix the sync", page)                          # the review.md body is in the email
        self.assertIn("Health checks", page)
        self.assertNotIn("[[fp:", page)
        self.assertLess(len(page), 100_000)                          # under Gmail's clip size
        self.assertIn('Approve: text "do R-261124-01"', text)
        self.assertIn("Fix the sync R-261124-01", text)               # review.md, ids substituted
        name, ev_page = attach[0]
        self.assertEqual(name, "IMM-evidence-2026-11-24.html")
        self.assertIn("Scorecard", ev_page)
        sent = []

        class FakeSMTP:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def login(self, *a):
                pass

            def sendmail(self, frm, rcpt, msg):
                sent.append(rcpt)

        env = {"ALERT_EMAIL_FROM": "bot@example.test", "ALERT_EMAIL_PASSWORD": "pw",
               "ALERT_EMAIL_TO": "owner@example.test"}
        with mock.patch.dict(os.environ, env), mock.patch.object(sr.smtplib, "SMTP_SSL", FakeSMTP):
            self.assertEqual(sr.main(["--day", DAY.isoformat()]), 0)
            self.assertEqual(sr.main(["--day", DAY.isoformat()]), 0)      # marker: no second send
        self.assertEqual(sent, [["owner@example.test"]])
        self.assertTrue(os.path.exists(os.path.join(d, "sent.marker")))

    def test_fallback_when_no_review(self):
        self._collect()
        subject, page, text, attach = sr.build(DAY, fallback=True, reason="claude exit 1")
        self.assertEqual(subject, "IMM review Tue 11/24: +$40 net | numbers only, analysis did not run | "
                                  "nothing waiting on you")
        self.assertIn("The analysis did not run", page)
        self.assertIn("claude exit 1", page)
        self.assertNotIn("Needs your OK", page)
        self.assertIn("The analysis did not run (claude exit 1)", text)
        self.assertEqual(attach[0][0], "IMM-evidence-2026-11-24.html")
        self.assertIn("Scorecard", attach[0][1])
        self.assertIn("1. Scorecard", page)                          # the evidence pack in the body
        _, p2, _, _ = sr.build(DAY)                                         # no review.md at all
        self.assertIn("no review was written", p2)

    def test_dry_run_writes_html_only(self):
        self._collect()
        with mock.patch.object(sr, "send") as snd:
            self.assertEqual(sr.main(["--day", DAY.isoformat(), "--dry", "--fallback"]), 0)
        snd.assert_not_called()
        self.assertTrue(os.path.exists(os.path.join(self.review, DAY.isoformat(), "email.html")))


class CompoundTests(Base):
    """The daily self-question (Jack 2026-11-26: "what else should this skill be
    doing daily to compound and improve itself? everyday it should ask itself
    this question and come with opportunities")."""

    def _findings(self, extra=None):
        d = os.path.join(self.review, DAY.isoformat())
        os.makedirs(d, exist_ok=True)
        data = {"findings": [{"fingerprint": "ops:x", "kind": "ops", "severity": "P2", "title": "x",
                              "decision_needed": True}],
                "compound": [
                    {"fingerprint": "review:trace-tool", "title": "a market timeline tool",
                     "gap": "fills+marks grepped by hand in 3 runs", "change": "imm_review.py trace",
                     "email": {"headline": "Give the review a market timeline", "fix": "one command"}},
                    {"fingerprint": "review:watch-saves", "title": "watch state saves", "self_apply": "watch",
                     "applied": "added a watch"}],
                "watches": [{"type": "log", "title": "state saves failing", "contains": "state save failed",
                             "max": 3, "why": "R-261124-06"}],
                "lessons": ["one lesson"],
                "playbook": [{"rule": "a rule", "applies_to": "all", "evidence": "R-1"}]}
        data.update(extra or {})
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump(data, fh)
        return d

    def test_compound_answers_become_review_items_and_reingest_is_idempotent(self):
        d = self._findings()
        res = rv.ledger_ingest(DAY)
        items = rv.ledger_state()
        self.assertEqual(len(items), 3)
        by_fp = {it["fingerprint"]: it for it in items.values()}
        tool, watch = by_fp["review-trace-tool"], by_fp["review-watch-saves"]
        self.assertEqual((tool["kind"], tool["compound"], tool["status"]), ("review", True, "proposed"))
        self.assertEqual(tool["summary"], "fills+marks grepped by hand in 3 runs")      # gap -> summary
        self.assertEqual(tool["plan"], {"change": "imm_review.py trace"})
        self.assertEqual((watch["status"], watch["self_apply"]), ("open", "watch"))    # needs no one
        self.assertEqual(res["watches"]["added"], ["W-261124-01"])
        self.assertEqual(rv.ledger_stats()["compound"], 2)
        # a second ingest of the same day doubles nothing
        rv.ledger_ingest(DAY)
        self.assertEqual(len(rv.ledger_state()), 3)
        with open(os.path.join(self.review, "lessons.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().count("one lesson"), 1)
        with open(os.path.join(rv.MOAT_DIR, "playbook.md"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().count("a rule"), 1)
        self.assertEqual(len(rv.load_watches()), 1)
        ing = rv._load_json(os.path.join(d, "ingested.json"))
        self.assertEqual(len(ing["created"]), 3)                  # "new today" survives the re-ingest
        self.assertEqual(ing["watches"]["added"], ["W-261124-01"])

    def test_put_normalises_crlf_so_tables_survive(self):
        md = "# T\r\n\r\n## S\r\n| A | B |\r\n|---|---:|\r\n| x | 1 |\r\n"
        p = rv.put(DAY, "review.md", md)
        with open(p, "rb") as fh:
            self.assertEqual(fh.read().count(b"\r\r\n"), 0)
        _t, _i, secs = sr.split_review(sr._read(p))
        self.assertIn("<table", sr.md_html(secs[0][1]))

    def test_reingest_keeps_the_day_counts(self):
        self._findings({"findings": [{"fingerprint": "bug:a", "kind": "bug", "title": "a"}],
                        "compound": [], "watches": []})
        iid = rv.ledger_ingest(DAY)["ids"]["bug-a"]
        d = self._findings({"findings": [{"fingerprint": "bug:a", "kind": "bug", "title": "a"}], "compound": [],
                            "watches": [], "closures": [{"id": iid, "status": "false-positive", "note": "x"}]})
        rv.ledger_ingest(DAY)
        rv.ledger_ingest(DAY)                                         # the launcher's catch-up, say
        ing = rv._load_json(os.path.join(d, "ingested.json"))
        self.assertEqual((ing["closes"], ing["created"]), (1, [iid]))
        closes = [e for e in rv._iter_jsonl(rv.ledger_path()) if e.get("op") == "close"]
        self.assertEqual(len(closes), 1)

    def test_recheck_on_comes_due_shipped_or_not(self):
        self._findings({"findings": [{"fingerprint": "loss:rain", "kind": "loss", "title": "rain books",
                                      "recheck_on": "2026-11-30"}], "compound": [], "watches": []})
        rv.ledger_ingest(DAY)
        iid = next(iter(rv.ledger_state()))
        self.assertEqual(rv.ledger_due(date(2026, 11, 29)), [])
        due = rv.ledger_due(date(2026, 11, 30))
        self.assertEqual([(x["id"], x["why"], x["due"]) for x in due], [(iid, "recheck", "2026-11-30")])
        rv.ledger_append({"op": "eval", "id": iid, "day": "2026-11-30", "verdict": "inconclusive"})
        self.assertEqual(rv.ledger_due(date(2026, 12, 1)), [])
        # the CLI sets a new date on an existing item
        with mock.patch("sys.stdout"):
            self.assertEqual(rv.main(["ledger", "recheck", iid, "--on", "2026-12-04"]), 0)
        self.assertEqual(rv.ledger_state()[iid]["recheck_on"], "2026-12-04")
        self.assertEqual([x["why"] for x in rv.ledger_due(date(2026, 12, 4))], ["recheck"])

    def test_false_positive_closure_counts_in_precision(self):
        self._findings({"compound": [], "watches": [], "findings": [
            {"fingerprint": "bug:a", "kind": "bug", "title": "a"}, {"fingerprint": "bug:b", "kind": "bug", "title": "b"},
            {"fingerprint": "bug:c", "kind": "bug", "title": "c"}]})
        ids = rv.ledger_ingest(DAY)["ids"]
        rv.ledger_append({"op": "close", "id": ids["bug-a"], "status": "false-positive", "note": "wrong"})
        rv.ledger_append({"op": "close", "id": ids["bug-b"], "status": "closed",
                          "note": "FALSE POSITIVE: the live bot quoted all 13"})       # the 11/25 way
        rv.ledger_append({"op": "eval", "id": ids["bug-c"], "day": "2026-11-30", "verdict": "verified",
                          "delta_usd_day": 5})
        st = rv.ledger_stats()
        self.assertEqual(st["false_positives"], 2)
        self.assertEqual(st["precision"], 1.0)
        self.assertEqual(rv.ledger_state()[ids["bug-a"]]["status"], "false-positive")

    def test_watches_evaluate_each_type(self):
        s, _e = rv.et_bounds(DAY)
        stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
        self.write("incentive-mm-2026-11-24.log", "".join(
            f"{stamp(s + 60 * i)} [IMM] ! state save failed: WinError 5\n" for i in range(4))
            + f"{stamp(s - 600)} [IMM] ! state save failed: before the day\n"
            + f"{stamp(s + 900)} [IMM] fine line\n")
        self.jsonl("toxic_halts_2026-11-24.jsonl", [{"kind": "pickoff", "ts": s + 10}, {"kind": "pickoff", "ts": s + 20},
                                                    {"kind": "event", "ts": s + 30}, {"kind": "pickoff", "ts": s - 99}])
        self.write("status_incentive_mm.json", json.dumps({"errors_today": 7, "reward": {"paid": 2}}))
        old = self.write("rain_day_fair.json", "{}")
        os.utime(old, (time_now() - 5 * 3600, time_now() - 5 * 3600))
        rv._write_rows(os.path.join(rv.MOAT_DIR, "family_daily.csv"),
                       [{"day": "2026-11-23", "family": "Weather", "rew": 10, "pnl": -30, "net": -20},
                        {"day": "2026-11-24", "family": "Weather", "rew": 10, "pnl": -5, "net": 5}],
                       rv.FAMILY_DAILY_COLS)
        res = rv.watches_ingest(DAY, [
            {"type": "log", "title": "saves", "contains": "state save failed", "max": 3},
            {"type": "sink", "title": "pickoffs", "sink": "toxic_halts", "field": "kind", "equals": "pickoff", "max": 5},
            {"type": "file_age", "title": "rain fair fresh", "path": "incentive-mm/rain_day_fair.json", "max_hours": 3},
            {"type": "json", "title": "errors", "path": "incentive-mm/status_incentive_mm.json", "key": "errors_today",
             "max": 10},
            {"type": "json", "title": "a moved key", "path": "incentive-mm/status_incentive_mm.json",
             "key": "reward.gone", "max": 10},
            {"type": "family", "title": "weather net", "family": "Weather", "metric": "net", "days": 2, "min": -10},
        ], [])
        self.assertEqual(len(res["added"]), 5)                    # 5 new a run at most
        self.assertEqual(res["rejected"][0]["why"][:5], "limit")
        res2 = rv.watches_ingest(DAY + timedelta(days=1), [
            {"type": "family", "title": "weather net", "family": "Weather", "metric": "net", "days": 2, "min": -10}], [])
        self.assertEqual(len(res2["added"]), 1)
        ev = rv.eval_watches(DAY)
        st = {r["title"]: (r["state"], r.get("value")) for r in ev["results"]}
        self.assertEqual(st["saves"], ("FIRING", 4.0))            # the line before the day is not counted
        self.assertEqual(st["pickoffs"], ("ok", 2.0))
        self.assertEqual(st["rain fair fresh"][0], "FIRING")
        self.assertGreater(st["rain fair fresh"][1], 4.9)
        self.assertEqual(st["errors"], ("ok", 7.0))
        self.assertEqual(st["a moved key"], ("FIRING", None))     # a missing input fires
        self.assertEqual(st["weather net"], ("FIRING", -15.0))
        with open(os.path.join(self.review, "watch_results.jsonl")) as fh:
            n = len(fh.readlines())
        self.assertEqual(n, 6)
        rv.eval_watches(DAY, record=False)
        with open(os.path.join(self.review, "watch_results.jsonl")) as fh:
            self.assertEqual(len(fh.readlines()), n)
        self.assertEqual(rv.eval_watches(DAY)["fires"]["W-261124-01"], 1)   # a re-run day counts once
        with mock.patch.dict(os.environ, {"IMM_REVIEW_WATCHES": "0"}):
            self.assertTrue(rv.eval_watches(DAY)["off"])

    def test_watch_validation_retire_and_stale(self):
        bad = [{"type": "file_age", "title": "t", "path": "../secrets.txt", "max_hours": 1},
               {"type": "file_age", "title": "t", "path": "C:/Windows/x", "max_hours": 1},
               {"type": "log", "title": "t", "contains": "abc", "regex": "(", "max": 1},
               {"type": "log", "title": "t", "contains": "ab", "max": 1},
               {"type": "log", "title": "t", "contains": "abcd"},
               {"type": "shell", "title": "t", "max": 1},
               {"type": "json", "title": "t", "path": "incentive-mm/x.json", "key": "a;b", "max": 1}]
        res = rv.watches_ingest(DAY, bad, [])
        self.assertEqual(res["added"], [])
        self.assertEqual(len(res["rejected"]), len(bad))
        w = {"type": "log", "title": "saves", "contains": "state save failed", "max": 3}
        first = rv.watches_ingest(DAY - timedelta(days=40), [w], [])["added"][0]
        again = rv.watches_ingest(DAY, [dict(w, title="saves, renamed")], [])
        self.assertEqual((again["added"], again["updated"]), ([], [first]))   # same spec: no copy
        self.assertEqual(rv.eval_watches(DAY)["stale"], [first])             # 40 days, never fired
        rv.watches_ingest(DAY, [], [{"id": first, "note": "not needed"}])
        self.assertEqual(rv.eval_watches(DAY)["active"], 0)
        with mock.patch("sys.stdout"):
            self.assertEqual(rv.main(["watch", "list", "--all"]), 0)

    def _stream(self, day_iso, cmds, error=None, turns=40, ms=1_200_000, cost=5.5):
        d = os.path.join(self.review, day_iso)
        os.makedirs(d, exist_ok=True)
        rows = [{"type": "system", "subtype": "init"}]
        for i, c in enumerate(cmds):
            rows.append({"type": "assistant", "message": {"content": [
                {"type": "tool_use", "id": f"t{i}", "name": "Bash", "input": {"command": c}}]}})
        rows.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": "x"}}]}})
        if error:
            rows.append({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "t0", "is_error": True, "content": error}]}})
        rows.append({"type": "result", "subtype": "success", "num_turns": turns, "duration_ms": ms,
                     "total_cost_usd": cost, "is_error": False, "usage": {"output_tokens": 900}})
        with open(os.path.join(d, "claude_stream.jsonl"), "w") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in rows))
        with open(os.path.join(d, "run.log"), "w", encoding="utf-8-sig") as fh:
            fh.write(f"x collect exit=0 timedout=False: evidence for {day_iso} in 1181.1s -> y\n"
                     "x === done in 52 min, exit=0 ===\n")

    def test_run_traces_and_work_done_by_hand(self):
        grep = "grep -h 'KXA' run-logs/incentive-mm/fills_2026-11-23.jsonl | python -c 'import sys'"
        snip = "python - <<'EOF'\nimport json\nopen('run-logs/incentive-mm/marks_2026-11-23.jsonl')\nEOF"
        chunk = 'F="$TEMP/f.json" && cat >> "$F" <<\'EOF\'\n{"a": 1}\nEOF'
        self._stream("2026-11-23", [grep, grep, snip, chunk, "python imm_review.py ledger list"],
                     error="Permission to use Bash with command rm -f x has been denied.")
        self._stream("2026-11-24", [grep, snip, "python imm_review.py ledger due --day 2026-11-24",
                                    "cd /c/x && git show abc --stat"])
        self.assertEqual(rv.cmd_kind(grep), "grep on fills")
        self.assertEqual(rv.cmd_kind(snip), "python snippet on marks")
        self.assertEqual(rv.cmd_kind(chunk), "assembling an output file in chunks")
        self.assertEqual(rv.cmd_kind("python imm_review.py measure --pattern x"), "imm_review measure")
        self.assertEqual(rv.cmd_kind("cd /c/x && git show abc"), "git show")
        self.assertEqual(rv.cmd_kind("grep -h x run-logs/incentive-mm/incentive-mm-2026-11-24.log"), "grep on bot log")
        tr = rv.run_trace("2026-11-23")
        self.assertEqual((tr["turns"], tr["minutes"], tr["cost_usd"]), (40, 20.0, 5.5))
        self.assertEqual((tr["bash"], tr["n_errors"], tr["denials"], tr["output_calls"]), (5, 1, 1, 1))
        self.assertEqual((tr["collect_secs"], tr["total_min"], tr["exit"]), (1181.1, 52, 0))
        self.assertEqual(tr["tools"]["Read"], 1)
        rep = rv.repeated_manual([rv.run_trace("2026-11-24"), tr])
        self.assertEqual([(x["kind"], x["runs"], x["calls"]) for x in rep],
                         [("grep on fills", 2, 3)])               # the snippet: 2 calls; ledger + git: by design
        self.assertIsNone(rv.run_trace("2026-11-20"))

    def test_self_section_outside_overlaps_memory_and_budget(self):
        # an open item about KXFOO and one about imm_health_alert.py
        rv.ledger_append({"op": "create", "id": "R-261120-01", "day": "2026-11-20", "first_seen": "2026-11-20",
                          "status": "proposed", "kind": "strategy", "fingerprint": "strategy-foo",
                          "title": "KXFOO at x5 loses money"})
        rv.ledger_append({"op": "create", "id": "R-261120-02", "day": "2026-11-20", "first_seen": "2026-11-20",
                          "status": "open", "kind": "review", "compound": True, "fingerprint": "review-alert",
                          "title": "alerts", "plan": {"files": ["imm_health_alert.py"]}})
        rv.ledger_append({"op": "decide", "id": "R-261120-01", "status": "approved", "note": "yes"})
        commits = [{"sha": "abc1234", "at": "11-24 10:00", "subject": "imm: KXFOO stands down mornings (Jack: \"yes\")",
                    "ids": [], "bot": True, "names": ["incentive_mm.py"], "body": ""},
                   {"sha": "def5678", "at": "11-24 11:00", "subject": "imm: grace", "ids": [], "bot": False,
                    "names": ["imm_health_alert.py"], "body": ""},
                   {"sha": "aaa0000", "at": "11-24 12:00", "subject": "imm: R-261120-09 done", "ids": ["R-261120-09"],
                    "bot": False, "names": [], "body": ""},
                   # bookkeeping, never a miss; and the commit that shipped R-261120-02 is no "overlap"
                   {"sha": "bbb1111", "at": "11-24 13:00", "subject": "Merge GitHub main into the box's main",
                    "ids": [], "bot": True, "names": ["incentive_mm.py", "imm_health_alert.py"], "body": ""},
                   {"sha": "ccc2222", "at": "11-24 14:00", "subject": "High-temp digest for 2026-11-23", "ids": [],
                    "bot": False, "names": [], "body": ""},
                   {"sha": "ddd3333", "at": "11-24 15:00", "subject": "imm: alert grace (review R-261120-02)",
                    "ids": ["R-261120-02"], "bot": False, "names": ["imm_health_alert.py"], "body": ""}]
        mem = os.path.join(self.root, "memory")
        os.makedirs(mem)
        s, _e = rv.et_bounds(DAY)
        for name, desc, t in (("note_a.md", "R-261120-01 re-measured: it is morning carry", s + 3600),
                              ("note_old.md", "old news", s - 86400)):
            p = os.path.join(mem, name)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(f"---\nname: {name[:-3]}\ndescription: \"{desc}\"\n---\n\nbody\n")
            os.utime(p, (t, t))
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root, memory_dir=mem)
        self._stream("2026-11-23", ["grep x run-logs/incentive-mm/fills_2026-11-23.jsonl"])
        launcher = os.path.join(self.root, "run_imm_daily_review.ps1")
        with open(launcher, "w") as fh:
            fh.write("$CollectTimeoutMin = 35\n$ClaudeTimeoutMin = 100\n")
        ev = {"generated": time_now() - 30, "changes": {"commits": commits},
              "moat": {"_secs": 12.5}, "system": {"_secs": 40.0}}
        with mock.patch.object(rv, "HERE", self.root):
            se = rv.sec_self(DAY, ev)
        self.assertIn("compound", se["question"])
        self.assertEqual([c["sha"] for c in se["outside"]["commits"]], ["abc1234", "def5678"])
        self.assertEqual([n["file"] for n in se["outside"]["memory"]], ["note_a.md"])
        ov = {(o["id"], o["by"], o["match"]) for o in se["overlaps"]}
        self.assertIn(("R-261120-01", "commit abc1234", "KXFOO"), ov)
        self.assertIn(("R-261120-02", "commit def5678", "imm_health_alert.py"), ov)
        self.assertIn(("R-261120-01", "memory note_a.md", "names the id"), ov)
        self.assertFalse({o["by"] for o in se["overlaps"]} & {"commit bbb1111", "commit ccc2222", "commit ddd3333"})
        self.assertEqual(se["overlaps"][0]["match"], "names the id")      # a named item leads
        self.assertEqual([b["id"] for b in se["backlog"]], ["R-261120-02"])
        self.assertEqual(se["record"]["approved_unapplied"][0]["id"], "R-261120-01")
        b = se["budget"]
        self.assertEqual((b["collect_limit_s"], b["claude_limit_min"]), (2100.0, 100.0))
        self.assertEqual(b["slowest"][0], ("system", 40.0))
        self.assertGreaterEqual(b["collect_so_far_s"], 30)
        self.assertEqual(se["runs"][0]["day"], "2026-11-23")
        md = []
        rv.render_self(se, md.append)
        text = "\n".join(md)
        self.assertIn("## 11. The review itself", text)
        self.assertIn("KXFOO stands down mornings", text)
        text.encode("cp1252", errors="strict")

    def test_cycle_pass_handles_mid_file_headers_junk_and_growth(self):
        z = lambda hh, mm: datetime.fromtimestamp(_ts(DAY, hh, mm), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        u, u2 = rv.utc_dates(DAY)
        lines = ["ts,ticker,est_frac,pool_per_day",
                 f"{z(9, 0)},KXAAA-1-T1,0.10,100", "garbage line", f"{z(9, 0)},KXAAA-2-T1,0.30,nan",
                 "ts,ticker,x,pool_per_day,est_frac",                      # a restart wrote a new header
                 f"{z(9, 5)},KXAAA-1-T1,zz,100,0.50"]
        self.write(f"cycle_log_{u}.csv", "\n".join(lines) + "\n")
        nxt = self.write(f"cycle_log_{u2}.csv", "ts,ticker,est_frac,pool_per_day\n")
        self.assertEqual(len(rv.cycle_times(DAY)), 2)
        self.assertAlmostEqual(rv.cycle_share(DAY)["Fam KXAA"]["share"], (0.1 * 100 + 0.5 * 100) / 200)
        # the next UTC file keeps growing during the collect (the live bot): it was
        # written long past this day's window, so the second section reuses the scan
        with open(nxt, "a") as fh:
            fh.write(f"{z(23, 30)},KXAAA-1-T1,0.10,100\n")              # 23:30 ET: past the day
        with mock.patch.object(rv.imm_logfiles, "open_bin", side_effect=AssertionError("re-read")):
            self.assertEqual(len(rv.cycle_times(DAY)), 2)

    def test_cycle_pass_rereads_a_file_still_inside_the_window(self):
        now = time_now()
        day = datetime.fromtimestamp(now, rv.ET).date()                    # today: the window is open
        s, _e = rv.et_bounds(day)
        t1, t2 = max(now - 600, s + 1), max(now - 300, s + 2)
        z = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        u = datetime.fromtimestamp(t1, timezone.utc).date().isoformat()
        p = self.write(f"cycle_log_{u}.csv", f"ts,ticker,est_frac,pool_per_day\n{z(t1)},KXAAA-1-T1,0.1,100\n")
        self.assertEqual(len(rv.cycle_times(day)), 1)
        with open(p, "a") as fh:
            fh.write(f"{z(t2)},KXAAA-1-T1,0.1,100\n")
        self.assertEqual(len(rv.cycle_times(day)), 2)


def time_now() -> float:
    import time as _t
    return _t.time()


class WaitingIngestTests(Base):
    """findings.json "waiting" and a finding's decide_by (Jack 2026-12-28: "one 'waiting on you'
    list at the top ... sort by deadline, then dollars")."""
    ASK = {"fingerprint": "ops:a", "kind": "ops", "severity": "P2", "title": "Sync stuck", "decision_needed": True}

    def ingest(self, day, findings=(), waiting=()):
        d = os.path.join(self.review, day.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump({"findings": list(findings), "waiting": list(waiting)}, fh)
        return rv.ledger_ingest(day)

    def dated(self, iid="R-261124-01"):
        it = rv.ledger_state()[iid]
        return it.get("decide_by"), it.get("decide_why")

    def test_a_finding_brings_its_own_deadline(self):
        self.ingest(DAY, [dict(self.ASK, decide_by="2026-11-28", decide_why="the program ends " + "x" * 200)])
        by, why = self.dated()
        self.assertEqual(by, "2026-11-28")
        self.assertEqual(len(why), rv.DECIDE_WHY_MAX)
        # seen again the next day without one: the day on file stays
        self.ingest(DAY + timedelta(days=1), [self.ASK])
        self.assertEqual(self.dated()[0], "2026-11-28")

    def test_a_past_or_bad_day_on_a_finding_is_left_out(self):
        res = self.ingest(DAY, [dict(self.ASK, decide_by="2026-11-20", decide_why="w"),
                                dict(self.ASK, fingerprint="ops:b", decide_by="soon", decide_why="w")])
        self.assertEqual(self.dated(), (None, None))
        self.assertEqual(self.dated("R-261124-02"), (None, None))
        self.assertEqual(res["waiting"]["rejected"], ["ops-a: decide_by 2026-11-20 is before the review's day"])

    def test_an_earlier_item_gets_a_day_once_and_can_lose_it(self):
        self.ingest(DAY, [self.ASK])
        d2 = DAY + timedelta(days=1)
        w = [{"id": "R-261124-01", "decide_by": "2026-11-30", "why": "the test ends"}]
        self.assertEqual(self.ingest(d2, waiting=w)["waiting"], {"dated": ["R-261124-01"], "rejected": []})
        self.assertEqual(self.dated(), ("2026-11-30", "the test ends"))
        n = len(list(rv._iter_jsonl(rv.ledger_path())))
        self.ingest(d2, waiting=w)                              # the same file again writes nothing
        self.assertEqual(len(list(rv._iter_jsonl(rv.ledger_path()))), n)
        self.ingest(DAY + timedelta(days=2), waiting=[{"id": "R-261124-01", "decide_by": None}])
        self.assertEqual(self.dated(), (None, None))

    def test_what_it_rejects_and_why(self):
        self.ingest(DAY, [self.ASK, dict(self.ASK, fingerprint="ops:b")])
        rv.ledger_append({"op": "decide", "id": "R-261124-02", "status": "rejected", "by": "jack"})
        res = self.ingest(DAY + timedelta(days=1), waiting=[
            {"id": "R-990101-01", "decide_by": "2026-11-30"}, {"id": "R-261124-02", "decide_by": "2026-11-30"},
            {"id": "R-261124-01"}, {"id": "R-261124-01", "decide_by": "Friday"},
            {"id": "R-261124-01", "decide_by": "2026-11-24"}, {"why": "x"}, "text",
            {"todo": "Sign the login back in", "how": "run it"}])["waiting"]
        self.assertEqual(res["dated"], [])
        self.assertEqual([r.rsplit(": ", 1)[1] for r in res["rejected"]], [
            "no such item", "rejected, so it no longer waits", "decide_by missing (null takes the day off)",
            "decide_by Friday is not a day", "decide_by 2026-11-24 is before the review's day",
            "needs an id or a todo", "needs an id or a todo"])
        self.assertEqual(self.dated(), (None, None))

    def test_the_todos_are_read_from_the_file(self):
        fj = {"waiting": [{"todo": "Sign the login back in", "how": "run `claude auth login`", "decide_by": "2026-11-26",
                           "why": "the token dies"}, {"todo": "Late one", "decide_by": "2026-11-01"},
                          {"id": "R-261124-01", "decide_by": None}, {"todo": " "}, "text"]}
        self.assertEqual(rv.waiting_todos(fj, DAY), [
            {"todo": "Sign the login back in", "how": "run `claude auth login`", "decide_by": "2026-11-26",
             "decide_why": "the token dies"},
            {"todo": "Late one", "how": "", "decide_by": None, "decide_why": ""}])
        self.assertEqual(rv.waiting_todos({"waiting": "x"}, DAY), [])
        self.assertEqual(rv.waiting_todos({}, DAY), [])

    def test_section_9_prints_each_with_its_deadline(self):
        self.ingest(DAY, [dict(self.ASK, decide_by="2026-11-28", decide_why="the program ends"),
                          dict(self.ASK, fingerprint="ops:b", title="Another")])
        lg = rv.sec_ledger(DAY, [])
        self.assertEqual(lg["awaiting_n"], 2)
        L = []
        rv._ev_ledger({"ledger": lg}, L.append)
        line = next(x for x in L if x.startswith("Awaiting Jack's decision"))
        self.assertIn("Awaiting Jack's decision (2;", line)
        self.assertIn("Sync stuck (since 2026-11-24, decide by 2026-11-28: the program ends)", line)
        self.assertIn("Another (since 2026-11-24, no deadline)", line)
        line.encode("cp1252", errors="strict")


class CompoundEmailTests(Base):
    def setUp(self):
        super().setUp()
        self.archive(DAY, {"KXAAA-1-T1": _row(rew=50, pnl=-10)})
        self.write("status_incentive_mm.json", json.dumps({"updated_at": "2026-11-25T09:00:00Z"}))

    def _build(self, findings):
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            rv.collect(DAY, bootstrap_days=0)
        d = os.path.join(self.review, DAY.isoformat())
        with open(os.path.join(d, "review.md"), "w", encoding="utf-8") as fh:
            fh.write("# V\n\n## How the review gets better\n- two misses\n")
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump(findings, fh)
        rv.ledger_ingest(DAY)
        return sr.build(DAY)

    def test_compound_block_sits_outside_the_decision_cards(self):
        subject, page, text, _ = self._build({"verdict": "ok", "findings": [
            {"fingerprint": "ops:a", "kind": "ops", "severity": "P1", "title": "a", "decision_needed": True,
             "email": {"headline": "The sync is stuck"}}],
            "compound": [{"fingerprint": "review:trace", "title": "trace tool", "severity": "P1",
                          "email": {"headline": "Give the review a market timeline", "why": "hand greps",
                                    "fix": "one command", "value": "~8 turns a run"}},
                         {"fingerprint": "review:w", "title": "watch saves", "self_apply": "watch",
                          "applied": "added a state-save watch",
                          "email": {"headline": "The review watches state saves itself"}}],
            "watches": [{"type": "json", "title": "errors today", "path": "incentive-mm/status_incentive_mm.json",
                         "key": "errors_today", "max": 5}]})
        self.assertIn("| 2 waiting on you, 2 new |", subject)            # the list holds the compound item...
        self.assertIn("TODAY'S DECISIONS (1)", text)                     # ...which is not a card
        self.assertIn("Making the review better", page)
        self.assertIn("Give the review a market timeline", page)
        self.assertIn("Build it: text", page)
        self.assertIn("Done by the review itself: added a state-save watch (W-261124-01)", page)
        self.assertIn("findings so far", page)
        self.assertIn("MAKING THE REVIEW BETTER (2)", text)
        self.assertIn("How the review gets better", page)                # review.md's narrative section
        self.assertLess(page.index("The sync is stuck"), page.index("Making the review better"))

    def test_tags_for_earlier_items_resolve_through_the_ledger(self):
        rv.ledger_append({"op": "create", "id": "R-261120-04", "day": "2026-11-20", "first_seen": "2026-11-20",
                          "status": "proposed", "kind": "data", "fingerprint": "data-moat-durable-backup",
                          "title": "backup"})
        _, page, text, _ = self._build({"verdict": "ok", "findings": []})
        d = os.path.join(self.review, DAY.isoformat())
        with open(os.path.join(d, "review.md"), "w", encoding="utf-8") as fh:
            fh.write("# V\n\n## Still waiting on you\n- the backup [[fp:data:moat-durable-backup]] waits\n")
        _, page, text, _ = sr.build(DAY)
        self.assertIn("the backup R-261120-04 waits", text)

    def test_a_day_without_an_answer_says_so(self):
        _, page, text, _ = self._build({"verdict": "ok", "findings": []})
        self.assertIn("did not answer its daily question", page)
        self.assertIn("did not answer its daily question", text)
        evj = rv._load_json(os.path.join(self.review, DAY.isoformat(), "evidence.json"))
        self.assertIn("self", evj)
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            self.assertIn("## 11. The review itself", fh.read())


class RegistryTests(Base):
    """The change registry (section 12): every IMM change, measured at 7 days."""

    FAMS = {"KXVERA": ("AI & tech", "Vercel shares"), "KXVERB": ("AI & tech", "Vercel shares"),
            "KXSPA": ("Sports & awards", "Sports ladders")}

    def setUp(self):
        super().setUp()
        rv._FAM_FN = lambda s: self.FAMS.get(s, ("Fam " + s[:4], s))

    def repo_file(self, name, text=""):
        with open(os.path.join(self.root, name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_bot_modules_and_change_kinds(self):
        self.repo_file("incentive_mm.py", "import os\nimport foo_fair\n    from bar import x\ndef f():\n"
                                          "    import baz as b, qux\n    import imm_dashboard\n"
                                          '"""\nfrom the docstring\n"""\n')
        self.repo_file("foo_fair.py", "import kalshi_lib\n")
        for n in ("bar.py", "baz.py", "kalshi_lib.py", "imm_dashboard.py", "email_mod.py"):
            self.repo_file(n)
        self.repo_file("pvd_scan.py", "import email_mod\n")          # a writer's imports are not followed
        self.assertEqual(rv.bot_modules(), {"foo_fair.py", "bar.py", "baz.py", "kalshi_lib.py"})
        self.assertEqual(rv.change_kind(["incentive_mm.py", "test_incentive_mm.py"]), "bot")
        self.assertEqual(rv.change_kind(["run_incentive_mm.ps1"]), "launcher")
        self.assertEqual(rv.change_kind(["kalshi_lib.py"]), "input")
        self.assertEqual(rv.change_kind(["pvd_scan.py", "test_pvd_scan.py"]), "input")
        self.assertEqual(rv.change_kind(["imm_info_risk.py", "test_imm_info_risk.py"]), "input")      # R-261215-07:
        self.assertEqual(rv.change_kind(["ca_ft_trial.py"]), "input")                   # obeyed through a file
        self.assertIsNone(rv.not_the_imm(["imm_info_risk.py"]))
        self.assertTrue(all(os.path.isfile(os.path.join(os.path.dirname(os.path.abspath(rv.__file__)), n))
                            for n in rv.WRITER_FILES))
        self.assertIsNone(rv.change_kind(["email_mod.py"]))
        self.assertIsNone(rv.change_kind(["imm_dashboard.py", "imm_review.py"]))
        self.assertIsNone(rv.change_kind(["README.md", ".claude/skills/x/SKILL.md"]))

    def _crypto_repo(self):
        # the live shape: the IMM's crypto fair imports the fleet's modules for their price helpers
        self.repo_file("incentive_mm.py", "import crypto_event_fair\nimport kalshi_lib\nimport high_temp_model\n")
        self.repo_file("crypto_event_fair.py", "import crypto_touch_mm as ctm\n")
        self.repo_file("crypto_touch_mm.py", "import crypto_risk\n")
        self.repo_file("crypto_risk.py", "import crypto_updown_mm\nimport crypto_annual_mm\n")
        for n in ("crypto_updown_mm.py", "crypto_annual_mm.py", "kalshi_lib.py", "high_temp_model.py",
                  "crypto_touch_mm_weekly.py", "send_portfolio_digest.py"):
            self.repo_file(n)

    def test_other_bots_files_are_not_the_imm(self):
        """R-261201-11: 12/01's 34a220d, a74c290 and 1195c59 (the crypto fleet's monthly
        touch programs) registered as IMM inputs and read LOSING against its Crypto family."""
        self._crypto_repo()
        self.assertTrue({"crypto_touch_mm.py", "crypto_risk.py", "crypto_updown_mm.py",
                         "crypto_annual_mm.py"} <= rv.bot_modules())
        self.assertEqual(rv.change_kind(["crypto_touch_mm.py"]), "input")      # a change still, but not the IMM's
        self.assertEqual(rv.not_the_imm(["crypto_touch_mm.py", "crypto_touch_mm_weekly.py", "test_crypto_touch_mm.py"]),
                         "not the IMM: the crypto fleet's crypto_touch_mm.py")                        # 34a220d
        self.assertEqual(rv.not_the_imm(["crypto_risk.py", "crypto_touch_mm.py", "test_crypto_risk.py"]),
                         "not the IMM: the crypto fleet's crypto_risk.py, crypto_touch_mm.py")        # a74c290
        self.assertIsNone(rv.not_the_imm(["incentive_mm.py", "test_imm_shard_cash_fit.py"]))        # d8ff57a
        self.assertIsNone(rv.not_the_imm(["incentive_mm.py", "test_incentive_mm.py"]))              # 6073855
        # the IMM's own crypto fair, a shared module, the launcher and the wave tooling stay the IMM's
        self.assertIsNone(rv.not_the_imm(["crypto_event_fair.py"]))
        self.assertIsNone(rv.not_the_imm(["crypto_touch_mm.py", "kalshi_lib.py"]))
        self.assertIsNone(rv.not_the_imm(["crypto_touch_mm.py", "run_incentive_mm.ps1"]))
        self.assertIsNone(rv.not_the_imm(["crypto_touch_mm.py", "pvd_waves.py"]))
        # the weather bots' and the portfolio digest's files are other bots' too
        self.assertEqual(rv.not_the_imm(["high_temp_model.py", "crypto_annual_mm.py"]),
                         "not the IMM: the weather bots' high_temp_model.py; the crypto fleet's crypto_annual_mm.py")
        self.assertEqual(rv.other_bot_of("send_portfolio_digest.py"), "the portfolio digest")
        self.assertEqual(rv.other_bot_of("kxhigh_orderbook_logger.py"), "the weather bots")
        self.assertIsNone(rv.other_bot_of("hight_fair.py"))           # the IMM's KXHIGH fair
        self.assertIsNone(rv.other_bot_of("lowt_fair.py"))
        self.assertIsNone(rv.not_the_imm(["send_portfolio_digest.py"]))      # not a bot change at all

    def test_sync_registers_other_bots_commits_skipped(self):
        self._crypto_repo()
        mk = lambda c, ct, subj, files: {"full": c * 40, "ct": ct, "subject": subj, "body": "", "files": files}
        commits = [mk("a", 1000, "crypto monthly: x2.5 ladder (8 -> 20 a level)", ["crypto_touch_mm.py"]),
                   mk("b", 1001, "imm: shard cash fit", ["incentive_mm.py"])]
        pats = [mock.patch.object(rv, "registry_commits", side_effect=lambda since: list(commits)),
                mock.patch.object(rv, "bot_runs", return_value=[]),
                mock.patch.object(rv, "_recent_series", return_value=[]),
                mock.patch.object(rv, "registry_dag", return_value=([], {})),
                mock.patch.object(rv, "registry_reflog", return_value=[]),
                mock.patch.object(rv, "resolve_live", return_value={})]
        for p in pats:
            p.start()
            self.addCleanup(p.stop)
        res = rv.registry_sync(DAY, now=_ts(DAY))
        self.assertEqual(res["registered"], ["aaaaaaa", "bbbbbbb"])
        self.assertEqual(res["other_bots"], ["aaaaaaa"])
        st = rv.registry_state()
        self.assertTrue(st["aaaaaaa"]["other_bot"])
        self.assertEqual(st["aaaaaaa"]["skipped"], "not the IMM: the crypto fleet's crypto_touch_mm.py")
        self.assertFalse(rv._registry_due(dict(st["aaaaaaa"], live_at=1000.0), DAY + timedelta(days=30)))
        self.assertNotIn("skipped", st["bbbbbbb"])
        # the kill switch: registered and measured, as before
        commits.append(mk("c", 1002, "crypto monthly: caps x2.5", ["crypto_risk.py"]))
        with mock.patch.dict(os.environ, {"IMM_REVIEW_BOT_FILTER": "0"}):
            self.assertEqual(rv.registry_sync(DAY, now=_ts(DAY))["other_bots"], [])
        self.assertNotIn("skipped", rv.registry_state()["ccccccc"])
        # the section lists other bots' commits apart from the went-live table
        lines = []
        rv.render_registry({"board": {}, "sync": {"registered": ["aaaaaaa"], "env": 0, "other_bots": ["aaaaaaa"]},
                            "went_live": [], "n_went_live": 0,
                            "went_live_other": [{"key": "aaaaaaa", "at": "2026-11-24 09:00",
                                                 "subject": "crypto monthly",
                                                 "why": "not the IMM: the crypto fleet's crypto_touch_mm.py"}]},
                           lines.append)
        text = "\n".join(lines)
        self.assertIn("1 of them other bots' commits, skipped", text)
        self.assertIn("aaaaaaa 2026-11-24 09:00 (the crypto fleet's crypto_touch_mm.py)", text)

    def test_scope_from_what_the_commit_names(self):
        al = rv._family_aliases(["KXVERA", "KXVERB", "KXSPA"])
        self.assertEqual(al["vercel"], ("groups", "Vercel shares"))
        self.assertEqual(al["sports"], ("families", "Sports & awards"))
        s = rv.infer_scope("imm: the RCP weekly (KXAPRPOTUS) stands down; Vercel too", "", al)
        self.assertEqual(s["series"], ["KXAPRPOTUS"])
        self.assertNotIn("groups", s)                 # a named series is not widened to a family
        self.assertEqual(rv.infer_scope("imm: the Vercel bid-edge margin 3c -> 2c", "", al)["groups"],
                         ["Vercel shares"])
        s = rv.infer_scope("imm: sports ladders x4", "", al)
        self.assertEqual(s["groups"], ["Sports ladders"])  # the longest alias wins
        self.assertNotIn("families", s)
        self.assertEqual(rv.infer_scope("imm: RT ladder lean x2.25", "", al)["series"], ["KXRT"])
        s = rv.infer_scope("imm: a held market's close is never held back", "e.g. KXFOO-26 and KXBAR", al)
        self.assertEqual(s["series"], ["KXFOO", "KXBAR"])
        self.assertIn("body", s["basis"])
        self.assertEqual(rv.infer_scope("pvd waves: --cost-mult", "the w1111-elec2028 long shots", al)["waves"],
                         ["w1111-elec2028"])
        self.assertTrue(rv.infer_scope("imm: state save retries", "", al)["book"])
        sc, why = rv.clean_scope({"series": "KXA, KXB", "families": "Elections"})
        self.assertEqual((sc["series"], sc["families"]), (["KXA", "KXB"], ["Elections"]))
        self.assertIsNone(rv.clean_scope({"pattern": "("})[0])
        self.assertIsNone(rv.clean_scope({})[0])

    def test_live_times(self):
        A, B, C, D = "1" * 40, "2" * 40, "3" * 40, "4" * 40
        order, parents = [D, C, B, A], {D: [C], C: [B], B: [A], A: []}
        reflog = [(100, A), (200, B), (300, D)]                       # C reached main with D
        runs = [{"ts": 150.0, "run_id": "r1", "sha": A[:7], "src": 90.0},
                {"ts": 260.0, "run_id": "r2", "sha": B[:7], "src": 250.0},   # the file changed after B landed
                {"ts": 400.0, "run_id": "r3", "sha": D[:7], "src": 300.0}]
        commits = [{"full": A, "kind": "bot", "ct": 95}, {"full": B, "kind": "bot", "ct": 190},
                   {"full": C, "kind": "bot", "ct": 280}, {"full": D, "kind": "input", "ct": 290}]
        live = rv.resolve_live(order, parents, reflog, runs, commits)
        self.assertEqual(live[A][0], 150.0)
        self.assertEqual(live[B][0], 260.0)
        self.assertEqual(live[C][0], 260.0)           # the run on its uncommitted edits, not r3
        self.assertIn("before they were committed", live[C][1])
        self.assertEqual(live[D][0], 300.0)           # an input writer: when main got it
        self.assertEqual(rv.resolve_live(order, parents, reflog, runs[:1], commits[2:3]), {})   # not live yet

    def test_env_changes_skip_reordered_sets_and_secrets(self):
        runs = [{"ts": 1.0, "run_id": "r1", "sha": "x", "config": {
                    "IMM_A": "1", "IMM_SET": "frozenset({'X', 'Y'})", "IMM_HEARTBEAT_URL": "u1", "code:Z": 1}},
                {"ts": 2.0, "run_id": "r2", "sha": "x", "config": {
                    "IMM_A": "2", "IMM_SET": "frozenset({'Y', 'X'})", "IMM_HEARTBEAT_URL": "u2", "code:Z": 2,
                    "IMM_BLOCK": "['KXFOO', 'KXBAR']"}}]
        ch = {c["key"]: c for c in rv.env_changes(runs)}
        self.assertEqual(sorted(ch), ["env:IMM_A@r2", "env:IMM_BLOCK@r2"])
        self.assertEqual(ch["env:IMM_A@r2"]["change"], "1 -> 2")
        self.assertEqual(ch["env:IMM_BLOCK@r2"]["tokens"], ["KXBAR", "KXFOO"])

    def _days(self, split, before, after, extra=None):
        for i in range(1, 8):
            self.archive(split - timedelta(days=i), {**before(i), **(extra or {})})
            self.archive(split + timedelta(days=i), {**after(i), **(extra or {})})

    def test_readout_and_its_call(self):
        S = DAY - timedelta(days=8)
        self._days(S, lambda i: {"KXAA-E1-T1": _row(rew=10 + i % 2, pnl=-5, rest=1000)},
                   lambda i: {"KXAA-E1-T1": _row(rew=20 + i % 2, pnl=5, rest=1000)},
                   {"KXZZ-E-T1": _row(rew=50)})
        self.jsonl("program_history.jsonl", [{"date": (S + timedelta(days=i)).isoformat(), "series": "KXAA",
                                              "total_reward_raw": 1e6} for i in range(-7, 8) if i])
        end = S + timedelta(days=7)
        r = rv.change_readout({"series": ["KXAA"]}, S, 7, end)
        self.assertEqual((r["before_days"], r["after_days"]), (7, 7))
        self.assertAlmostEqual(r["delta"]["net"], 20.0, places=1)
        self.assertEqual(r["call"], "better")
        self.assertAlmostEqual(r["outside"]["delta"], 0.0)
        self.assertEqual(r["supply_ratio"], 1.0)
        self.assertEqual(rv.change_readout({"book": True}, S, 7, end)["call"], "book-wide")
        self.assertEqual(rv.change_readout({"series": ["KXNONE"]}, S, 7, end)["call"], "no activity")
        self.assertEqual(rv.change_readout({"series": ["KXAA"]}, S, 7, end, metric="fills")["call"],
                         "no clear change")
        self.assertEqual(rv.change_readout({"series": ["KXAA"]}, S, 7, S + timedelta(days=3))["after_days"], 3)

    def test_supply_is_not_compared_across_the_complete_program_read(self):
        """12/05: refresh_programs reads Kalshi's whole program list, and most
        series' program_history totals step up the first day it does (each list
        had stopped at 200 pages). A readout whose days mix the two reads has no
        supply ratio and says why, rather than a false 3x."""
        S = DAY - timedelta(days=8)
        self._days(S, lambda i: {"KXAA-E1-T1": _row(rew=10 + i % 2, rest=1000)},
                   lambda i: {"KXAA-E1-T1": _row(rew=10 + i % 2, rest=1000)})
        self.jsonl("program_history.jsonl", [
            {"date": (S + timedelta(days=i)).isoformat(), "series": "KXAA",
             "total_reward_raw": 1e6 if i < 3 else 3e6, **({"read": "complete"} if i >= 3 else {})}
            for i in range(-7, 8) if i])
        r = rv.change_readout({"series": ["KXAA"]}, S, 7, S + timedelta(days=7))
        self.assertIsNone(r["supply_ratio"])
        self.assertIn("from " + (S + timedelta(days=3)).isoformat(), r["supply_note"])
        # one read on both sides: compared as before
        self.jsonl("program_history.jsonl", [
            {"date": (S + timedelta(days=i)).isoformat(), "series": "KXAA", "read": "complete",
             "total_reward_raw": 1e6 if i < 0 else 2e6} for i in range(-7, 8) if i])
        rv.configure(status_dir=self.status, review_dir=self.review, repo=self.root)    # drops the day caches
        r = rv.change_readout({"series": ["KXAA"]}, S, 7, S + timedelta(days=7))
        self.assertEqual(r["supply_ratio"], 2.0)
        self.assertNotIn("supply_note", r)

    def test_exact_permutation_p_fdr_and_power(self):
        self.assertEqual(rv.perm_p([0.0] * 7, [1.0] * 7), round(2 / 3432, 5))   # the two extreme splits of 3,432
        self.assertEqual(rv.perm_p([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]), 1.0)
        self.assertIsNone(rv.perm_p([1.0], [2.0, 3.0]))
        big = rv.perm_p([0.0, 1.0] * 8, [5.0, 6.0] * 8)                            # C(32,16): sampled, seeded
        self.assertLess(big, 0.001)
        self.assertEqual(big, rv.perm_p([0.0, 1.0] * 8, [5.0, 6.0] * 8))
        self.assertEqual(rv.bh_qvalues([0.01, 0.04, 0.03, 0.2, None]), [0.04, 0.05333, 0.05333, 0.2, None])
        a, b = [0, 2, 0, 2, 0, 2, 0], [1, 3, 1, 3, 1, 3, 1]
        import statistics as st_
        self.assertAlmostEqual(rv.mde(a, b), round(2.8 * math.sqrt(st_.variance(a) / 7 + st_.variance(b) / 7), 2))
        r = {"before_days": 7, "after_days": 7, "metric": "net", "p": 0.01,
             "before": {"net": 5, "fills": 2, "rest": 500}, "after": {"net": 25}, "delta": {"net": 20}}
        self.assertEqual(rv.change_call(r), "better")                   # a lone readout
        self.assertEqual(rv.change_call(dict(r, fdr_ok=False)), "no clear change")   # fails the batch's FDR
        self.assertEqual(rv.change_call(dict(r, p=0.2)), "no clear change")

    def test_overlapping_readouts_count_once(self):
        """The 11/26 headless run: two weekend-rain readouts were the same -$63/day."""
        rs = [{"split": "2026-11-10", "group": "g1", "keys": ["a"], "_fp": frozenset({"KXAA"}), "p": 0.01},
              {"split": "2026-11-10", "group": "g2", "keys": ["b"], "_fp": frozenset({"KXAA", "KXBB"}), "p": 0.02},
              {"split": "2026-11-11", "group": "g3", "keys": ["c"], "_fp": frozenset({"KXAA"}), "p": 0.03},
              {"split": "2026-11-10", "group": "g4", "keys": ["d"], "_fp": frozenset({"KXCC"}), "p": 0.04},
              {"split": "2026-11-10", "group": "g5", "keys": ["e"], "_fp": None, "p": None}]
        rv.registry_clusters(rs)
        self.assertEqual((rs[0]["same_money_as"], rs[0]["cluster"]), (["b"], "g2"))  # no call: the widest leads
        self.assertNotIn("same_money_as", rs[1])
        self.assertNotIn("same_money_as", rs[2])                     # the next day: its own window
        self.assertNotIn("same_money_as", rs[3])                     # other series
        self.assertNotIn("cluster", rs[4])                           # whole book: never merged
        # a narrow change that was called leads a wider one that was not
        rs2 = [{"split": "2026-11-10", "group": "w", "keys": ["wide"], "_fp": frozenset({"KXAA", "KXBB", "KXCC"}),
                "p": 0.6, "call": "no clear change"},
               {"split": "2026-11-10", "group": "n", "keys": ["narrow"], "_fp": frozenset({"KXAA"}), "p": 0.004,
                "q": 0.05, "call": "worse", "metric": "net", "delta": {"net": -63.0}}]
        rv.registry_clusters(rs2)
        self.assertEqual(rs2[0]["same_money_as"], ["narrow"])
        self.assertNotIn("same_money_as", rs2[1])
        st = {"a": {"kind": "bot", "readouts": {"7": {"group": "g1", "result": {
                  "call": "worse", "metric": "net", "delta": {"net": -60.0}, "same_money_as": ["b"]}}}},
              "b": {"kind": "bot", "readouts": {"7": {"group": "g2", "result": {
                  "call": "worse", "metric": "net", "delta": {"net": -63.0}}}}}}
        b = rv.registry_board(st)
        self.assertEqual((b["calls"], b["worse_usd_day"], b["merged"], b["read_out"]), ({"worse": 1}, -63.0, 1, 2))

    def test_registry_off_switch(self):
        with mock.patch.dict(os.environ, {"IMM_REVIEW_REGISTRY": "0"}), \
                mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, only=["registry"])
        self.assertNotIn("registry", ev)
        a = []
        rv.render_registry({}, a.append)
        self.assertIn("IMM_REVIEW_REGISTRY=0", "\n".join(a))

    def test_small_moves_and_new_scopes(self):
        S = DAY - timedelta(days=8)
        self._days(S, lambda i: {"KXAA-E1-T1": _row(rew=100 + i % 2, rest=1000)},
                   lambda i: {"KXAA-E1-T1": _row(rew=103 + i % 2, rest=1000),       # +3/day: under $5
                              "KXNEW-E1-T1": _row(rew=30 + i % 3, rest=500)})
        end = S + timedelta(days=7)
        self.assertEqual(rv.change_readout({"series": ["KXAA"]}, S, 7, end)["call"], "no clear change")
        self.assertEqual(rv.change_readout({"series": ["KXNEW"]}, S, 7, end)["call"], "new, better")

    # an end-to-end registry: git (mocked), bot runs, archives
    def _seed(self):
        self.S = S = DAY - timedelta(days=8)
        self.P, self.C1, self.C2, self.C3 = P, C1, C2, C3 = "a" * 40, "b" * 40, "c" * 40, "d" * 40
        self.k1, self.k3 = C1[:7], C3[:7]
        ct = {P: int(_ts(DAY - timedelta(days=20))), C1: int(_ts(S, 10, 0)), C2: int(_ts(S, 11, 0)),
              C3: int(_ts(DAY, 9, 0))}
        meta = [(C3, "imm launcher: collateral budget 100 -> 200 (Jack 2026-11-24: \"yes\")", "",
                 ["run_incentive_mm.ps1"]),
                (C2, "docs: the handoff", "", ["INCENTIVE_MM_HANDOFF.md"]),
                (C1, "imm: KXAA quotes x2 (Jack 2026-11-16: \"yes\")", "", ["incentive_mm.py", "test_incentive_mm.py"])]
        self.log_out = "".join(f"\x1e{h}\x1f{ct[h]}\x1f{s}\x1f{b}\x1d\n" + "\n".join(f) + "\n" for h, s, b, f in meta)
        self.rev_out = f"{C3} {C2}\n{C2} {C1}\n{C1} {P}\n{P}\n"
        self.reflog_out = "".join(f"{h}\x1fmain@{{{ct[h]}}}\n" for h in (C3, C2, C1, P))
        runs = [(_ts(S - timedelta(days=1)), "r0", P, ct[P], "100"),
                (_ts(S, 10, 3), "r1", C1, _ts(S, 10, 0), "100"),
                (_ts(DAY, 9, 2), "r2", C3, _ts(S, 10, 0), "200")]
        by_day = defaultdict(list)
        for ts, rid, h, src, budget in runs:
            u = datetime.fromtimestamp(ts, timezone.utc)
            by_day[u.date().isoformat()].append({"ts": u.isoformat(), "run_id": rid, "git_sha": h[:7],
                                                 "source_mtime": src,
                                                 "config": {"IMM_COLLATERAL_BUDGET": budget}})
        for u, rows in by_day.items():
            self.jsonl(f"config_history_{u}.jsonl", rows)
        self._days(S, lambda i: {"KXAA-E1-T1": _row(rew=10 + i % 2, rest=1000)},
                   lambda i: {"KXAA-E1-T1": _row(rew=30 + i % 2, rest=1000)}, {"KXZZ-E-T1": _row(rew=50)})
        self.now = _ts(DAY + timedelta(days=1), 4)

    def fake_git(self, *args, timeout=60):
        return {"log": (0, self.log_out), "rev-list": (0, self.rev_out),
                "reflog": (0, self.reflog_out)}.get(args[0], (1, ""))

    def _sec(self, day=DAY, now=None):
        with mock.patch.object(rv, "_git", side_effect=self.fake_git):
            return rv.sec_registry(day, now=now or self.now)

    def test_registers_resolves_and_reads_out(self):
        self._seed()
        rg = self._sec()
        st = rv.registry_state()
        env = "env:IMM_COLLATERAL_BUDGET@r2"
        self.assertTrue(rg["sync"]["first"])
        self.assertEqual(sorted(st), sorted([self.k1, self.k3, env]))          # not the docs commit
        self.assertEqual(st[self.k1]["kind"], "bot")
        self.assertEqual(st[self.k1]["scope"]["series"], ["KXAA"])
        self.assertAlmostEqual(st[self.k1]["live_at"], round(_ts(self.S, 10, 3), 1))
        self.assertAlmostEqual(st[self.k3]["live_at"], round(_ts(DAY, 9, 2), 1))
        self.assertIn("launcher commit " + self.k3, st[env]["skipped"])         # one change, measured once
        self.assertEqual(rg["n_readouts"], 1)
        r = rg["readouts"][0]
        self.assertEqual((r["keys"], r["call"]), ([self.k1], "better"))
        self.assertAlmostEqual(r["delta"]["net"], 20.0, places=1)
        self.assertEqual((r["p"], r["q"], r["fdr_ok"]), (round(2 / 3432, 5), round(2 / 3432, 5), True))
        self.assertIsNotNone(r["mde"])
        self.assertFalse(r["expect_pre"])                                       # nothing was registered
        self.assertEqual(sorted(w["key"] for w in rg["went_live"]), sorted([self.k3, env]))
        self.assertEqual(rg["board"]["read_out"], 1)
        self.assertEqual(rg["next_due"], [])
        # an expectation written the day it went live is pre-registered; a second
        # collect of the day recomputes and registers nothing new
        rv.registry_ingest(self.S, [{"sha": self.k1, "expect": "KXAA net up with x2 size"}])
        rg2 = self._sec()
        self.assertEqual((rg2["sync"]["registered"], rg2["n_readouts"]), ([], 1))
        self.assertTrue(rg2["readouts"][0]["expect_pre"])
        # the next day: nothing due again
        self.assertEqual(self._sec(DAY + timedelta(days=1), self.now + 86400)["n_readouts"], 0)
        a = []
        rv.render_registry(rg, a.append)
        md = "\n".join(a)
        self.assertIn("## 12. Change registry", md)
        self.assertIn(self.k1, md)
        self.assertIn("better", md)

    def test_ingest_scopes_judges_and_extends(self):
        self._seed()
        self._sec()
        d = os.path.join(self.review, DAY.isoformat())
        rv._write_json(os.path.join(d, "findings.json"), {"findings": [], "changes": [
            {"sha": self.k1, "verdict": "worked", "note": "x2 paid for itself"},
            {"sha": self.k3, "scope": {"book": True}, "metric": "rew", "expect": "more rewards for the collateral"},
            {"sha": "deadbee", "verdict": "worked"},
            {"sha": self.k1, "verdict": "great"}]})
        res = rv.ledger_ingest(DAY)["changes"]
        self.assertEqual((res["judged"], res["scoped"], len(res["rejected"])), ([self.k1], [self.k3], 2))
        n = len(list(rv._iter_jsonl(rv.registry_path())))
        rv.ledger_ingest(DAY)                                     # idempotent
        self.assertEqual(len(list(rv._iter_jsonl(rv.registry_path()))), n)
        st = rv.registry_state()
        self.assertEqual(st[self.k1]["verdict"], "worked")
        self.assertEqual((st[self.k3]["metric"], st[self.k3]["scope_by"]), ("rew", "review"))
        # a scope changed after its readout is read out again
        nxt = DAY + timedelta(days=1)
        self.assertFalse(rv._registry_due(st[self.k1], nxt))
        rv.registry_ingest(nxt, [{"sha": self.k1, "scope": {"series": ["KXZZ"]}}])
        self.assertTrue(rv._registry_due(rv.registry_state()[self.k1], nxt))
        # extend: read again at 14 days
        rv.registry_ingest(nxt, [{"sha": self.k1, "verdict": "extend", "note": "confounded"}])
        it = rv.registry_state()[self.k1]
        self.assertEqual(rv._horizon(it), rv.REGISTRY_EXTEND_DAYS)
        self.assertFalse(rv._registry_due(it, self.S + timedelta(days=13)))
        self.assertTrue(rv._registry_due(it, self.S + timedelta(days=14)))

    def test_an_expected_move_in_dollars_is_kept_for_section_14(self):
        # R-261205-10: the allocation gate reads this number, never the prose
        self._seed()
        self._sec()
        res = rv.registry_ingest(self.S, [{"sha": self.k1, "expect": "KXAA net up ~$20/day", "expect_usd_day": 20},
                                          {"sha": self.k3, "expect_usd_day": "about 20"}])
        self.assertEqual(res["scoped"], [self.k1])
        self.assertEqual([r["why"] for r in res["rejected"]], ["expect_usd_day must be a number ($/day)"])
        st = rv.registry_state()
        self.assertEqual((st[self.k1]["expect_usd_day"], st[self.k1]["expect"]), (20.0, "KXAA net up ~$20/day"))
        self.assertNotIn("expect_usd_day", st[self.k3])
        # a later scope with no number keeps it; the CLI writes one, a size either way
        rv.registry_ingest(self.S, [{"sha": self.k1, "metric": "rew"}])
        self.assertEqual(rv.registry_state()[self.k1]["expect_usd_day"], 20.0)
        self.assertEqual(rv.main(["changes", "scope", self.k3, "--expect-usd-day", "-7.5"]), 0)
        self.assertEqual(rv.registry_state()[self.k3]["expect_usd_day"], 7.5)
        for bad in (["--expect-usd-day", "nan"], []):
            with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                rv.main(["changes", "scope", self.k3] + bad)
        self.assertEqual((rv.usd_day(True), rv.usd_day("x"), rv.usd_day(float("inf")), rv.usd_day("-3.456")),
                         (None, None, None, 3.46))

    def test_confounds_and_early_warning(self):
        self._seed()
        # a second change on KXAA three days after the first, and one that is crashing now
        C4 = "e" * 40
        ct4 = int(_ts(self.S + timedelta(days=3), 9))
        self.log_out = f"\x1e{C4}\x1f{ct4}\x1fimm: KXAA asks x3\x1f\x1d\nincentive_mm.py\n" + self.log_out
        # main: P - C1 - C2 - C4 - C3
        self.rev_out = (f"{self.C3} {C4}\n{C4} {self.C2}\n{self.C2} {self.C1}\n{self.C1} {self.P}\n{self.P}\n")
        self.reflog_out = f"{C4}\x1fmain@{{{ct4}}}\n" + self.reflog_out
        self.jsonl(f"config_history_{(self.S + timedelta(days=3)).isoformat()}.jsonl",
                   [{"ts": datetime.fromtimestamp(ct4 + 120, timezone.utc).isoformat(), "run_id": "r9",
                     "git_sha": C4[:7], "source_mtime": ct4, "config": {"IMM_COLLATERAL_BUDGET": "100"}}])
        rg = self._sec()
        r = next(x for x in rg["readouts"] if x["keys"] == [self.k1])
        self.assertEqual([c["key"] for c in r["confounds"]], [C4[:7]])
        self.assertEqual(r["confounds"][0]["side"], "after")
        self.assertEqual(r["clean_days"], 2)

    def test_email_block(self):
        self._seed()
        rg = self._sec()
        d = os.path.join(self.review, DAY.isoformat())
        rv._write_json(os.path.join(d, "evidence.json"), {"day": DAY.isoformat(), "registry": rg})
        rv._write_json(os.path.join(d, "findings.json"), {"verdict": "ok", "findings": [], "changes": [
            {"sha": self.k1, "verdict": "worked", "note": "x2 paid for itself"}]})
        with open(os.path.join(d, "review.md"), "w", encoding="utf-8") as fh:
            fh.write("# V\n\n## What happened\n- fine\n")
        rv.ledger_ingest(DAY)
        _, page, text, _ = sr.build(DAY)
        block = page[page.index("Changes measured at 7 days"):]
        self.assertIn("KXAA quotes x2", block)
        self.assertNotIn("Jack 2026-11-16", block[:2500])          # the quote is cut from the title
        self.assertIn("Review: worked", block)
        self.assertIn("none of 1 worse", page)                     # the health chip
        self.assertIn("CHANGES MEASURED AT 7 DAYS (1)", text)
        self.assertIn("review: worked - x2 paid for itself", text)
        self.assertEqual(sr._change_title('imm waves: --cost-mult (Jack 2026-11-26: "5x only")'), "Waves: --cost-mult")
        self.assertEqual(sr._change_title("imm fair lead: within 5c of the model"), "Fair lead: within 5c of the model")
        self.assertEqual(sr._change_title("imm: the RCP weekly stands down (review R-261125-01)"),
                         "The RCP weekly stands down")
        self.assertEqual(sr._change_title("wave_fair: the weekday FX anchor"), "wave_fair: the weekday FX anchor")
        self.assertEqual(sr._change_title("imm Trump mentions: both halved"), "Trump mentions: both halved")
        self.assertEqual(sr._change_title("the Vercel bid-edge: 2c"), "The Vercel bid-edge: 2c")
        self.assertEqual(sr._change_title("env IMM_A: 1 -> 2"), "Setting IMM_A: 1 -> 2")

    def test_email_mixes_worse_and_better_when_crowded(self):
        rows = ([{"call": "worse", "verdict": "", "n": i} for i in range(7)]
                + [{"call": "better", "verdict": "", "n": 7 + i} for i in range(3)]
                + [{"call": "no clear change", "verdict": "worked", "n": 10}])
        got = [r["n"] for r in sr.pick_changes(rows)]
        self.assertEqual(got, [0, 1, 2, 3, 4, 7, 8, 9])         # 5 worse, then 3 better, in order
        self.assertEqual(len(sr.pick_changes(rows[:4])), 4)       # all of them when they fit


class BackupStatusTests(Base):
    """The moat's BigQuery backup as the review sees it (R-261124-20)."""

    def test_status_render_and_chip(self):
        import time as _t
        self.assertEqual(rv.backup_status()["state"], "never run")
        path = os.path.join(self.review, "backup_state.json")
        os.makedirs(self.review, exist_ok=True)
        rv._write_json(path, {"at": rv._now_iso(), "ok": True, "dataset": "p:imm_review",
                              "added": {"lines": {"ledger_lines": 2}, "files": 3, "days_changed": 1},
                              "totals": {"files": 3, "day_archive": 1, "ledger_lines": 2, "changes_lines": 0}})
        ok = rv.backup_status()
        self.assertEqual((ok["state"], ok["totals"]["files"]), ("ok", 3))
        self.assertEqual(rv.backup_status(now=_t.time() + 40 * 3600)["state"], "stale")
        self.assertIn(("Moat backed up", "green"), sr.health_checks({"moat": {"backup": ok}}))
        rv._write_json(path, {"at": rv._now_iso(), "ok": False,
                              "refused": ["ledger_lines: daily_review/ledger.jsonl has 1 lines, the copy 2"]})
        bad = rv.backup_status()
        self.assertEqual(bad["state"], "FAILED")
        self.assertIn(("Moat backup FAILED", "red"), sr.health_checks({"moat": {"backup": bad}}))
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": _t.time(),
                                 "moat": {"assets": {}, "priors_book": {}, "backup": bad}})
        self.assertIn("**Backup** (BigQuery", md)
        self.assertIn("backup problem: ledger_lines", md)
        self.assertIn("raise it as P1", md)
        with open(path, "w") as fh:
            fh.write('{"at": "2026-11-26T00:00:00Z", "off": true, "ok": true}')
        self.assertEqual(rv.backup_status()["state"], "off")


class SplitDayMeasureTests(Base):
    """R-261126-05: measure printed "after: days 0" for the day Goodreads lost
    -$236 -- the split day was in neither window, and nothing said so."""

    def test_a_scope_new_on_the_split_day_counts_it_after(self):
        for i in range(1, 8):
            self.archive(DAY - timedelta(days=i), {"KXZZ-B-1": _row(rew=99)})     # the scope did not exist
        self.archive(DAY, {"KXGR-26X-A": _row(rew=58.85, pnl=-295.23, fills=37, rest=4327),
                           "KXZZ-B-1": _row(rew=99)})
        out = rv.measure("^KXGR", None, DAY.isoformat(), 7, 1)
        self.assertEqual(out["split_day"]["counted"], "after")
        self.assertEqual(out["after"]["days"], 1)
        self.assertAlmostEqual(out["after"]["net_day"], -236.38)
        self.assertEqual(out["after"]["markets"], 1)
        self.assertEqual(out["before"]["markets"], 0)
        self.assertIn("no exposure", out["before"]["note"])
        self.assertAlmostEqual(out["delta_net_day"], -236.38)
        self.assertIn("own net", out["delta_note"])

    def test_an_existing_scope_holds_a_date_split_day_out_and_shows_it(self):
        for i in range(1, 4):
            self.archive(DAY - timedelta(days=i), {"KXRT-A-1": _row(rew=10, pnl=-5)})
            self.archive(DAY + timedelta(days=i), {"KXRT-A-1": _row(rew=12, pnl=1)})
        self.archive(DAY, {"KXRT-A-1": _row(rew=50, pnl=-100)})                  # the mixed day
        out = rv.measure("^KXRT", None, DAY.isoformat(), 3, 3)
        self.assertEqual(out["split_day"]["counted"], "out")
        self.assertAlmostEqual(out["split_day"]["net_day"], -50)
        self.assertEqual((out["before"]["days"], out["after"]["days"]), (3, 3))
        self.assertAlmostEqual(out["after"]["net_day"], 13)                       # the mixed day is not in it
        self.assertEqual(out["daily"]["split_day"], [(DAY.isoformat(), -50.0)])
        # --split-day after, or an explicit 00:00, counts it
        out2 = rv.measure("^KXRT", None, DAY.isoformat(), 3, 3, "after")
        self.assertEqual([d for d, _ in out2["daily"]["after"]],
                         [DAY.isoformat(), (DAY + timedelta(days=1)).isoformat(),
                          (DAY + timedelta(days=2)).isoformat()])
        self.assertEqual(rv.measure("^KXRT", None, DAY.isoformat() + "T00:00", 3, 3)["split_day"]["counted"],
                         "after")
        # "out" holds it out even for a new scope
        self.assertEqual(rv.measure("^KXNEW", None, DAY.isoformat(), 3, 3, "out")["split_day"]["counted"], "out")

    def test_a_bare_time_is_et_and_an_empty_window_says_so(self):
        self.archive(DAY - timedelta(days=1), {"KXRT-A-1": _row(rew=10)})
        self.archive(DAY, {"KXRT-A-1": _row(rew=10)})
        # 02:00 ET is still DAY; read as UTC (the old way) it was 21:00 ET the day before
        out = rv.measure("^KXRT", None, DAY.isoformat() + "T02:00", 1, 2)
        self.assertEqual(out["split_day"]["day"], DAY.isoformat())
        self.assertEqual(out["split_day"]["counted"], "out")                     # a mid-day time: mixed
        self.assertEqual(out["after"]["days"], 0)
        self.assertIn("archive ends " + DAY.isoformat(), out["after"]["note"])
        self.assertEqual(rv.measure("^KXRT", None, DAY.isoformat() + "T02:00Z", 1, 2)["split_day"]["day"],
                         (DAY - timedelta(days=1)).isoformat())                  # an explicit Z still honoured
        with self.assertRaises(SystemExit):
            rv.measure("^KXRT", None, "not-a-date", 1, 1)


class EventSinkTests(Base):
    """R-261126-06: ws_cand was called MISSING for a day with no candidate-breaker
    trip; an event-only sink is checked against the bot log's own lines."""

    BANNER = ("{d} 05:02:32Z candidate breaker (2026-11-15): on -- a maker fill of 200+ on a name in a "
              "per-state series (KXDPRESPRIMARY-28AK-MKEL) holds that name's side in every state 10 min\n")
    TRIP = ("{d} 13:57:12Z [IMM] candidate breaker (on): KXDPRESPRIMARY-28AK-MKEL ASK @ 2c hit (200) -> "
            "holding MKEL ASKs across KXDPRESPRIMARY 10 min: 9 order(s) in 8 other state(s)\n")

    def setUp(self):
        super().setUp()
        for i in range(1, 15):
            d = (DAY - timedelta(days=i)).isoformat()
            self.write(f"ws_cand_{d}.jsonl", '{"ev": "trip"}\n')
        self.u = DAY.isoformat()

    def sink_rows(self):
        return {r["sink"]: r for r in rv.sec_data(DAY)["sinks"]}

    def test_no_events_logged_is_quiet_not_missing(self):
        self.write(f"incentive-mm-{self.u}.log", self.BANNER.format(d=self.u))   # a start banner is no trip
        r = self.sink_rows()["ws_cand"]
        self.assertEqual(r["status"], "quiet")
        self.assertEqual(r["events_logged"], 0)
        self.assertIn("no candidate-breaker trips", r["note"])
        self.assertNotIn("ws_cand quiet", rv.sec_data(DAY)["alerts"])

    def test_events_logged_with_no_rows_is_missing(self):
        prev = (DAY - timedelta(days=1)).isoformat()
        self.write(f"incentive-mm-{prev}.log", self.BANNER.format(d=self.u) + self.TRIP.format(d=self.u)
                   + self.TRIP.format(d=prev))                                   # the day before does not count
        r = self.sink_rows()["ws_cand"]
        self.assertEqual((r["status"], r["events_logged"]), ("MISSING", 1))
        self.assertIn("1 candidate-breaker trips in the bot log", r["note"])
        self.assertIn("ws_cand MISSING", rv.sec_data(DAY)["alerts"])

    def test_counts_cross_a_chunk_boundary(self):
        filler = "".join(f"{self.u} 10:00:{i % 60:02d}Z noise line {i}\n" for i in range(3000))
        self.write(f"incentive-mm-{self.u}.log", filler + self.TRIP.format(d=self.u) * 3 + filler)
        for size in (97, 4096, 1 << 24):         # lines split across reads are joined first
            with mock.patch.object(rv, "_LOG_CHUNK", size):
                self.assertEqual(rv.event_log_counts(self.u, ["ws_cand", "ws_sweep"]),
                                 {"ws_cand": 3, "ws_sweep": 0})

    def test_fair_hold_reads_its_pull_lines(self):
        # the 12/07 review's data note: an episode sink, quiet on a day with no fair hold
        for i in range(1, 15):
            self.write(f"fair_hold_{(DAY - timedelta(days=i)).isoformat()}.jsonl", '{"ev": "pull"}\n')
        pull = ("{d} 14:02:11Z [IMM] fair hold pull: crypto BTC (jump 2.1% in 60s) -> 12 of 12 order(s) "
                "on 6 market(s) pulled in 0.4s\n")
        self.write(f"incentive-mm-{self.u}.log", self.BANNER.format(d=self.u))
        r = self.sink_rows()["fair_hold"]
        self.assertEqual((r["status"], r["events_logged"]), ("quiet", 0))
        self.assertIn("no fair-hold pulls", r["note"])
        self.write(f"incentive-mm-{self.u}.log", self.BANNER.format(d=self.u) + pull.format(d=self.u) * 2)
        r = self.sink_rows()["fair_hold"]
        self.assertEqual((r["status"], r["events_logged"]), ("MISSING", 2))

    def test_the_twin_check_reads_its_re_prices(self):
        # R-261223-08: quiet on a day with no rung past its bound; the banner, a clear and the
        # exempt cheap rung's line write no row
        for i in range(1, 15):
            self.write(f"twin_check_{(DAY - timedelta(days=i)).isoformat()}.jsonl", '{"t": "x"}\n')
        other = (f"{self.u} 05:02:32Z twin check (2026-11-11): on -- in every mutually exclusive event a bid rests\n"
                 f"{self.u} 06:00:00Z [IMM] twin check KXA-28-B: clear\n"
                 f"{self.u} 06:00:01Z [IMM] twin check KXA-28-B bid: cheap rung 2c x500 rests past the bound\n")
        self.write(f"incentive-mm-{self.u}.log", other)
        r = self.sink_rows()["twin_check"]
        self.assertEqual((r["status"], r["events_logged"]), ("quiet", 0))
        self.write(f"incentive-mm-{self.u}.log", other
                   + f"{self.u} 06:35:42Z [IMM] twin check KXA-28-B bid: 3.1c -> 3c -- its 10 sibling(s) are bid 99c\n"
                   + f"{self.u} 06:35:43Z [IMM] twin check (dry) KXA-28-C ask: 86c -> 87c -- KXA-28-B is offered\n")
        r = self.sink_rows()["twin_check"]
        self.assertEqual((r["status"], r["events_logged"]), ("MISSING", 2))

    def test_a_day_without_a_bot_start_is_quiet_for_the_sinks_a_start_writes(self):
        # R-261213-10, R-261224-01: 12/13 and 12/24 had no start in the UTC day
        for i in range(1, 15):
            d = (DAY - timedelta(days=i)).isoformat()
            self.write(f"config_history_{d}.jsonl", "{}\n")
            self.write(f"floor_state_{d}.jsonl", "x" * 900_000)
        self.write(f"floor_state_{self.u}.jsonl", "x" * 9_000)
        start = "{d} 18:51:33Z === incentive_mm_v1.2 run=22ab1b8d mode=LIVE config=6b4cf1b7 ===\n"
        prev = (DAY - timedelta(days=1)).isoformat()
        self.write(f"incentive-mm-{prev}.log", start.format(d=prev) + f"{self.u} 01:00:00Z [IMM] cycle ok\n")
        rows = self.sink_rows()
        self.assertEqual((rows["config_history"]["status"], rows["config_history"]["events_logged"]), ("quiet", 0))
        self.assertIn("no bot starts in the bot log", rows["config_history"]["note"])
        self.assertEqual(rows["floor_state"]["status"], "LOW")                   # the status stands, with the reason
        self.assertIn("no bot start that day", rows["floor_state"]["note"])
        self.write(f"incentive-mm-{self.u}.log", start.format(d=self.u))
        rows = self.sink_rows()
        self.assertEqual((rows["config_history"]["status"], rows["config_history"]["events_logged"]), ("MISSING", 1))
        self.assertNotIn("note", rows["floor_state"])

    def test_a_sink_without_a_marker_keeps_the_plain_rule(self):
        for i in range(1, 15):
            self.write(f"orders_{(DAY - timedelta(days=i)).isoformat()}.jsonl", "x" * 1000)
        self.assertEqual(self.sink_rows()["orders"]["status"], "MISSING")
        md = rv.render_evidence({"day": self.u, "window_et": ["a", "b"], "generated": 0,
                                 "data": rv.sec_data(DAY)})
        self.assertIn("checked against the bot log", md)


class TaskReasonTests(Base):
    """R-261126-04: a failing task carries the line from its own log that says why."""

    def test_failing_tasks_say_why_and_since_when(self):
        log = os.path.join(self.root, "x-task.log")
        with open(log, "w", encoding="utf-8") as fh:
            fh.write("12:30:05Z [SCORE] ok line\n12:30:13Z [SCORE] send: FAILED to me@example.com\n"
                     "12:31:00Z [SCORE] done\n")
        rc = os.path.join(rv.RUN_LOGS, "remote-control")
        os.makedirs(rc)
        with open(os.path.join(rc, "check-2026-11-27.log"), "w", encoding="utf-8") as fh:
            fh.write("2026-11-27 12:07:28Z login DEAD: exit 1: Failed to authenticate: OAuth session expired\n"
                     "2026-11-27 12:07:28Z alert 'login' held (last sent 2026-11-27 16:07:21Z)\n")
        os.makedirs(self.review, exist_ok=True)
        rv._write_json(os.path.join(self.review, "task_state.json"),
                       {"KL x": {"s": "Ready", "r": 2, "since": "2026-11-20"},
                        "KL old": {"s": "Ready", "r": 5}})          # failing before tracking began
        tasks = [{"n": "KL x", "s": "Ready", "r": 2, "l": "2026-11-27T07:30:01",
                  "a": f'cmd.exe /c "set P=1&& python x.py --email >> "{log}" 2>&1"'},
                 {"n": "KL remote-control check", "s": "Ready", "r": 1, "l": "2026-11-27T12:07:01",
                  "a": "wscript.exe //B run_remote_control_check_hidden.vbs"},
                 {"n": "KL off", "s": "Disabled", "r": 3, "l": "", "a": ""},
                 {"n": "KL old", "s": "Ready", "r": 5, "l": "", "a": ""},
                 {"n": "KL fine", "s": "Ready", "r": 0, "l": "", "a": ""}]
        with mock.patch.object(rv, "_ps_json", return_value=tasks):
            tk = rv.scheduled_tasks(today="2026-11-27")
        f = {x["task"]: x for x in tk["failing"]}
        self.assertEqual(sorted(f), ["KL old", "KL remote-control check", "KL x"])
        self.assertEqual((f["KL old"]["chronic"], f["KL old"]["since"]), (True, None))   # start unknown, not today
        self.assertEqual(tk["disabled"], ["KL off"])
        self.assertTrue(f["KL x"]["chronic"])
        self.assertEqual(f["KL x"]["since"], "2026-11-20")                        # carried
        self.assertIn("send: FAILED to <email>", f["KL x"]["why"])                # the address masked
        self.assertNotIn("example.com", f["KL x"]["why"])
        self.assertEqual(f["KL remote-control check"]["log"], "check-2026-11-27.log")
        self.assertIn("login DEAD", f["KL remote-control check"]["why"])
        self.assertEqual(f["KL remote-control check"]["since"], "2026-11-27")    # first seen today
        st = rv._load_json(os.path.join(self.review, "task_state.json"))
        self.assertEqual(st["KL x"]["since"], "2026-11-20")
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0,
                                 "system": {"tasks": tk}})
        self.assertIn("KL x says why (x-task.log)", md)
        self.assertIn("failing since 2026-11-20", md)
        self.assertIn("KL old 0x5 (last , chronic, start unknown", md)

    def test_remote_control_login_state_and_since(self):
        rc = os.path.join(rv.RUN_LOGS, "remote-control")
        os.makedirs(rc)
        with open(os.path.join(rc, "check-2026-11-09.log"), "w", encoding="utf-8") as fh:
            fh.write("2026-11-09 22:07:13Z host up: pid 7\n2026-11-09 22:07:13Z login ok\n"
                     "2026-11-09 23:07:22Z login ok\n")
        with open(os.path.join(rc, "check-2026-11-10.log"), "w", encoding="utf-8") as fh:
            fh.write("2026-11-10 00:07:11Z host up: pid 7\n"
                     "2026-11-10 00:07:11Z login DEAD: exit 1: Failed to authenticate: OAuth session expired\n"
                     "alert sent to me@example.com\n"
                     "2026-11-10 01:07:00Z login probe inconclusive: probe timed out after 3 min\n"
                     "2026-11-10 02:07:12Z login DEAD: exit 1: Failed to authenticate: OAuth session expired\n")
        now = datetime(2026, 11, 27, 13, 0, tzinfo=rv.ET)
        s = rv.remote_control_status(now=now)
        self.assertEqual((s["login"], s["since"], s["since_known"], s["host"]),
                         ("dead", "2026-11-10 00:07:11", True, "up"))
        self.assertTrue(s["p1"])
        self.assertAlmostEqual(s["hours"], 420.9, places=1)
        md = rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0,
                                 "system": {"remote_control": s}})
        self.assertIn("the claude login is DEAD since 2026-11-10 00:07:11 ET (17.5 days)", md)
        self.assertIn("`claude auth login`", md)
        self.assertIn(("Phone access down 17.5d (claude login)", "red"),
                      sr.health_checks({"system": {"remote_control": s}}))
        # back to ok
        with open(os.path.join(rc, "check-2026-11-27.log"), "w", encoding="utf-8") as fh:
            fh.write("2026-11-27 12:07:28Z login ok\n")
        s2 = rv.remote_control_status(now=now)
        self.assertEqual((s2["login"], s2["since"], s2["p1"]), ("ok", "2026-11-27 12:07:28", False))
        self.assertIn(("Phone access OK", "green"), sr.health_checks({"system": {"remote_control": s2}}))
        # a window that starts dead cannot say when it began
        os.remove(os.path.join(rc, "check-2026-11-09.log"))
        os.remove(os.path.join(rc, "check-2026-11-27.log"))
        self.assertFalse(rv.remote_control_status(now=now)["since_known"])


class EveFillsTests(Base):
    """Section 3b (R-261207-10): the fills in the last 24 h before each market's own clock."""

    def setUp(self):
        super().setUp()
        d0, d1 = rv.et_bounds(DAY)
        self.d0, self.d1 = d0, d1
        cut_a = d1 - 3600                                          # 23:00 ET on the day
        cut_b = rv.et_bounds(DAY - timedelta(days=3))[1] - 7200    # 22:00 ET three days before
        iso = lambda ts: datetime.fromtimestamp(ts, timezone.utc).isoformat()   # noqa: E731
        snap = [{"ts": iso(d0 + 60), "ticker": t, "decision": "selected", "cutoff": c, "series": t.split("-")[0]}
                for t, c in (("KXAAAA-E1-T1", iso(cut_a)), ("KXAAAA-E1-T2", iso(d1 + 5 * 86400)),
                             ("KXBBBB-E2-T1", iso(cut_b)), ("KXCCCC-E3-T1", None))]
        self.jsonl(f"selection_snapshot_{datetime.fromtimestamp(d0, timezone.utc).date()}.jsonl", snap)
        # the Vercel ladder measures the UTC day after DAY and has no snapshot row: its clock is 00:00Z of that day
        vd = DAY + timedelta(days=1)
        self.vt = f"KXOPENVREQ-{vd.day:02d}{vd.strftime('%b').upper()}{vd.year % 100:02d}-T20P0"
        v_clock = datetime(vd.year, vd.month, vd.day, tzinfo=timezone.utc).timestamp()

        def fill(fid, t, ts, side, px, n, taker=False):
            return {"ts": ts, "ticker": t, "series": t.split("-")[0], "event_ticker": t.rsplit("-", 1)[0],
                    "count": n, "yes_price_cents": px, "our_book_side": side, "is_taker": taker, "fill_id": fid}

        fills = [fill("f1", "KXAAAA-E1-T1", cut_a - 1.5 * 3600, "bid", 60, 100),   # 21:30 ET, settles NO
                 fill("f2", "KXAAAA-E1-T1", cut_a - 8 * 3600, "ask", 30, 20),      # 15:00 ET
                 fill("f3", "KXAAAA-E1-T1", cut_a + 1800, "bid", 50, 10),          # after its clock
                 fill("f4", "KXAAAA-E1-T1", cut_a - 3600, "bid", 50, 5, taker=True),
                 fill("f5", "KXAAAA-E1-T2", d0 + 10 * 3600, "bid", 50, 40),        # days from its clock
                 fill("f6", "KXBBBB-E2-T1", cut_b - 3 * 3600, "bid", 50, 30),      # settles YES
                 fill("f7", "KXCCCC-E3-T1", d0 + 12 * 3600, "bid", 50, 7),         # no clock
                 fill("f8", self.vt, v_clock - 5 * 3600, "bid", 40, 60)]           # no value yet
        by_u = defaultdict(list)
        for f in fills:
            by_u[datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat()].append(f)
        for u, rows in by_u.items():
            self.jsonl(f"fills_{u}.jsonl", rows)
        self.jsonl(f"settlements_{datetime.fromtimestamp(d1, timezone.utc).date()}.jsonl",
                   [{"ticker": "KXAAAA-E1-T1", "result": "no"}, {"ticker": "KXBBBB-E2-T1", "result": "yes"}])
        self.write("dashboard/cache/markouts_h.json",
                   json.dumps({"f1": {"m5": [55, cut_a - 1.4 * 3600], "m4": [40, cut_a + 3600]}}))

    def test_eve_fills_by_family_flags_and_counts_apart(self):
        ef = rv.sec_eve_fills(DAY, now=self.d1 + 7200)
        self.assertEqual((ef["fills"], ef["tickers"], ef["outside"]), (8, 5, 1))
        self.assertEqual(ef["clocks"], {"snapshot": 3, "measured day": 1})
        self.assertEqual([r["family"] for r in ef["families"]], ["Fam KXAA", "Fam KXOP", "Fam KXBB"])
        self.assertEqual(ef["flagged"], ["Fam KXAA"])
        a = ef["families"][0]
        self.assertEqual({k: a[k] for k in ("fills", "cts", "usd", "c", "m5_c", "m4_c", "day_cts", "day_usd", "day_c",
                                            "hours", "et_hours", "flag")},
                         {"fills": 2, "cts": 120.0, "usd": -54.0, "c": -45.0, "m5_c": -5.0, "m4_c": -20.0,
                          "day_cts": 120.0, "day_usd": -54.0, "day_c": -45.0, "hours": [100.0, 0.0, 20.0, 0.0],
                          "et_hours": [[21, 100.0], [15, 20.0]], "flag": "day+window"})
        self.assertEqual({k: a["events"][0][k] for k in ("event", "cts", "usd", "c", "h_min", "h_max", "day")},
                         {"event": "KXAAAA-E1", "cts": 120.0, "usd": -54.0, "c": -45.0, "h_min": 1.5, "h_max": 8.0,
                          "day": DAY.isoformat()})
        op, bb = ef["families"][1], ef["families"][2]
        self.assertEqual((op["cts"], op["c"], op["hours"], op["flag"]), (60.0, None, [0.0, 60.0, 0.0, 0.0], None))
        self.assertEqual((bb["usd"], bb["c"], bb["day_cts"], bb["flag"]), (15.0, 50.0, 0.0, None))
        self.assertEqual((ef["total"]["fills"], ef["total"]["cts"], ef["total"]["usd"], ef["total"]["c"]),
                         (4, 210.0, -39.0, -26.0))
        self.assertEqual(ef["apart"], {"taker_pad": {"fills": 1, "cts": 5.0, "top": [["Fam KXAA", 5.0]]},
                                       "after": {"fills": 1, "cts": 10.0, "top": [["Fam KXAA", 10.0]]},
                                       "no_clock": {"fills": 1, "cts": 7.0, "top": [["Fam KXCC", 7.0]]}})
        L = []
        rv._ev_eve_fills({"eve_fills": ef}, L.append)
        text = "\n".join(L)
        for s in ("## 3b. Fills before the decision", "(8 fills on 5 markets)",
                  "the cutoff the bot's selection snapshot records (3 markets), else the Vercel families' measured "
                  "day 00:00Z (1)", "at -5.0c a contract or worse on 50+ contracts",
                  "| Fam KXAA | 120, -$54.00 (-45.0c) | 2, 120, -$54.00 (-45.0c) | -5.0c / -20.0c | 100 / 0 / 20 / 0 | "
                  "21h 100, 15h 20 | **DAY+WINDOW** |",
                  "| Fam KXBB | none | 1, 30, +$15.00 (+50.0c) |",
                  "- FLAG Fam KXAA (day and window): KXAAAA-E1 120 ct -$54.00 (-45.0c), 1.5-8.0 h before its clock, "
                  "last fill " + DAY.isoformat(),
                  "Counted apart: 1 taker or pad fills inside the window (5 ct; most: Fam KXAA 5); 1 fills after "
                  "their market's clock (10 ct; most: Fam KXAA 10); 1 fills on markets with no clock (7 ct; most: "
                  "Fam KXCC 7)."):
            self.assertIn(s, text)
        self.assertNotIn("FLAG Fam KXBB", text)
        # under 50 valued contracts is no flag, however bad the mark
        with mock.patch.object(rv, "EVE_FLAG_CTS", 121.0):
            self.assertEqual(rv.sec_eve_fills(DAY, now=self.d1 + 7200)["flagged"], [])
        # the pack runs it after section 3; IMM_REVIEW_EVEFILLS=0 turns it off
        self.assertIn(("3b. Fills before the decision", rv._ev_eve_fills), rv.EV_SECTIONS)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_EVEFILLS": "0"}):
            self.assertNotIn("eve_fills", rv.collect(DAY, only=["eve_fills"]))
        L = []
        rv._ev_eve_fills({}, L.append)
        self.assertIn("IMM_REVIEW_EVEFILLS=0", "\n".join(L))
        self.assertEqual(rv.collect(DAY, only=["eve_fills"])["eve_fills"]["fills"], 8)


class LossCasesTests(Base):
    """Section 3d (Jack 2026-12-29: "each large loss or consistent pattern of losses should be
    picked up and investigated on daily review email, with a proposed suggestion if needed"):
    the day's loss cases market by market, on trading alone, and the series where they repeat.
    The names and numbers are made up; the shape is a bid walked up 0.1c at a time."""

    WALK = "KXWALK-28AA-X1"

    def setUp(self):
        super().setUp()
        d0, d1 = rv.et_bounds(DAY)
        self.d0, self.d1, self.now = d0, d1, d1 + 7200
        iso = lambda ts: datetime.fromtimestamp(ts, timezone.utc).isoformat()   # noqa: E731

        def fill(fid, t, ts, side, px, n, pb, pa, avg=0.0):
            return {"ts": ts, "ticker": t, "series": t.split("-")[0], "event_ticker": t.rsplit("-", 1)[0],
                    "count": n, "yes_price_cents": px, "our_book_side": side, "is_taker": False, "fill_id": fid,
                    "pos_before": pb, "pos_after": pa, "avg_before": avg, "order_age_secs": 180, "ext_bid": 4,
                    "ext_ask": 6}

        day = 86400
        self.t_walk = d0 + 17 * 3600
        fills = [fill("w1", self.WALK, self.t_walk, "bid", 4.2, 6000, 0, 6000),            # held: outside book 2.5c
                 fill("w2", "KXWALK-28BB-X2", d0 - day + 9 * 3600, "bid", 5.0, 1000, 0, 1000),
                 fill("w3", "KXWALK-28BB-X2", d0 - day + 15 * 3600, "ask", 3.5, 1000, 1000, 0, 5.0),   # a round trip
                 fill("w4", "KXWALK-28CC-X3", d0 - 2 * day + 12 * 3600, "bid", 6.0, 1000, 0, 1000),   # held: 3c
                 fill("l1", "KXLONE-E1-T1", d0 + 10 * 3600, "bid", 50, 100, 0, 100),          # settles NO
                 fill("o1", "KXFINE-E1-T1", d0 + 11 * 3600, "bid", 50, 10, 0, 10)]            # 49c: no case
        fills += [fill(f"d{k}", "KXDRIP-E1-T1", d0 - k * day + 8 * 3600, "bid", 50, 200, 200 * (4 - k), 200 * (5 - k))
                  for k in (4, 3, 2, 1, 0)]                                                 # 40c: -$20 a day
        by_u = defaultdict(list)
        for f in sorted(fills, key=lambda f: f["ts"]):
            by_u[datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat()].append(f)
        for u, rows in by_u.items():
            self.jsonl(f"fills_{u}.jsonl", rows)
        # the newest position snapshot: the last trade is our own fill, the outside book is lower
        snap_ts = iso(self.now - 600)
        self.jsonl(f"marks_{datetime.fromtimestamp(self.now - 600, timezone.utc).date()}.jsonl", [
            {"ts": snap_ts, "ticker": self.WALK, "pos": 6000, "last_cents": 4.2, "mark_cents": 2.5,
             "halt_mark_cents": 2.5},
            {"ts": snap_ts, "ticker": "KXWALK-28CC-X3", "pos": 1000, "last_cents": 6.0, "mark_cents": 3.0,
             "halt_mark_cents": 3.0},
            {"ts": snap_ts, "ticker": "KXFINE-E1-T1", "pos": 10, "last_cents": 49, "mark_cents": 49,
             "halt_mark_cents": 49},
            {"ts": snap_ts, "ticker": "KXDRIP-E1-T1", "pos": 1000, "last_cents": 50, "mark_cents": 40,
             "halt_mark_cents": 40}])
        self.jsonl(f"settlements_{datetime.fromtimestamp(d1, timezone.utc).date()}.jsonl",
                   [{"ticker": "KXLONE-E1-T1", "result": "no"}])
        # the walk in the orders sink: our bid stepping up behind an outside book that stood still
        orders = []
        for k, px in enumerate((3.2, 3.2, 3.5, 3.9, 4.2)):
            ts = self.t_walk - (5 - k) * 1800 + 60
            orders.append({"ts": iso(ts), "kind": "place", "ticker": self.WALK, "book_side": "bid",
                           "price_cents": int(px), "yes_price_exact": px, "is_pad": False, "quote_is_pad": False,
                           "ext_bid": 3, "ext_ask": 7})
            orders.append({"ts": iso(ts), "kind": "place", "ticker": self.WALK, "book_side": "bid",
                           "price_cents": 1, "yes_price_exact": 1.0, "is_pad": True, "quote_is_pad": True,
                           "ext_bid": 3, "ext_ask": 7})                    # a pad: never the path
        orders.append({"ts": iso(self.t_walk - 900), "kind": "cancel", "ticker": self.WALK, "book_side": "bid"})
        by_u = defaultdict(list)
        for o in orders:
            by_u[o["ts"][:10]].append(o)
        for u, rows in by_u.items():
            self.jsonl(f"orders_{u}.jsonl", rows)
        stamp = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")   # noqa: E731
        self.write(f"incentive-mm-{DAY.isoformat()}.log",
                   f"{stamp(self.t_walk - 3600)} [IMM] join wait {self.WALK} bid: joins 4c after 1,168s\n"
                   f"{stamp(self.t_walk - 1800)} [IMM] cycle 12: 900 markets\n"
                   f"{stamp(self.t_walk + 600)} [IMM] wave unwind {self.WALK}: ask 6000 @ 4.1c past cost 4.2c\n"
                   f"{stamp(self.t_walk + 700)} [IMM] join wait KXOTHER-1-T1 bid: joins 9c after 60s\n")

    def test_cases_patterns_traces_and_flags(self):
        lc = rv.sec_loss_cases(DAY, now=self.now)
        # the round-tripped market is flat with no record: its two fills have no value, its trip does
        self.assertEqual((lc["fills"], lc["unvalued"]), (11, 2))
        cases = {c["ticker"]: c for c in lc["cases"]}
        self.assertEqual(sorted(cases), ["KXLONE-E1-T1", self.WALK])
        w = cases[self.WALK]
        # at the outside book (2.5c), not at the last trade (4.2c, our own fill: no loss at all)
        self.assertEqual((w["kind"], w["usd"], w["value"], w["value_src"], w["last"], w["pattern"]),
                         ("marked", -102.0, 2.5, "outside book", 4.2, "KXWALK"))
        self.assertEqual((cases["KXLONE-E1-T1"]["usd"], cases["KXLONE-E1-T1"]["value_src"],
                          cases["KXLONE-E1-T1"]["pattern"]), (-50.0, "settled", None))
        pats = {p["series"]: p for p in lc["patterns"]}
        self.assertEqual(sorted(pats), ["KXDRIP", "KXWALK"])
        p = pats["KXWALK"]
        self.assertEqual((p["kind"], p["markets"], p["days"], p["usd"], p["day_cases"], p["round_trips"]),
                         ("cases", 3, 3, -147.0, 1, 1))
        self.assertEqual([(c["ticker"], c["kind"], c["usd"]) for c in p["cases"]],
                         [(self.WALK, "marked", -102.0), ("KXWALK-28CC-X3", "marked", -30.0),
                          ("KXWALK-28BB-X2", "round trip", -15.0)])
        d = pats["KXDRIP"]
        self.assertEqual((d["kind"], d["days"], d["usd"]), ("drip", 5, -100.0))
        self.assertEqual([c["ticker"] for c in lc["earlier"]], ["KXWALK-28CC-X3", "KXWALK-28BB-X2"])
        # the trace: our bid stepping up while the outside book stood, pads out, a line only where it moved
        tr = lc["traces"][self.WALK]
        self.assertEqual([(x["bid"], x["ext_bid"], x["ext_ask"]) for x in tr["path"]],
                         [(3.2, 3.0, 7.0), (3.5, 3.0, 7.0), (3.9, 3.0, 7.0), (4.2, 3.0, 7.0)])
        self.assertEqual(len(tr["log"]), 2)
        self.assertIn("join wait KXWALK-28AA-X1 bid: joins 4c", tr["log"][0])
        self.assertIn("wave unwind", tr["log"][1])
        self.assertIn("KXLONE-E1-T1", lc["traces"])
        # section 0: each pattern under its series, the lone case under its market and day
        flags = {f["fingerprint"]: f for f in rv.loss_case_flags(DAY, {"loss_cases": lc})}
        self.assertEqual(sorted(flags), ["loss-pattern:kxdrip", "loss-pattern:kxwalk",
                                         f"loss:kxlone-e1-t1:{DAY.isoformat()}"])
        self.assertEqual({f["kind"] for f in flags.values()}, {"loss"})
        self.assertIn("loss cases in 3 markets on 3 of the last 7 days, -$147.00 to date, 1 of them round trips",
                      flags["loss-pattern:kxwalk"]["title"])
        self.assertIn("fills marked under zero on 5 of the last 7 days, -$100.00 to date",
                      flags["loss-pattern:kxdrip"]["title"])
        self.assertIn("the day's fills are marked -$50.00 to date",
                      flags[f"loss:kxlone-e1-t1:{DAY.isoformat()}"]["title"])
        self.assertEqual(rv.loss_case_flags(DAY, {}), [])
        self.assertEqual(rv.loss_case_flags(DAY, {"loss_cases": {"error": "x"}}), [])
        L = []
        rv._ev_loss_cases({"loss_cases": lc}, L.append)
        text = "\n".join(L)
        for s_ in ("## 3d. Loss cases to investigate", "Rewards are NOT netted here",
                   "- **PATTERN KXWALK** (Fam KXWA): cases in 3 markets on 3 days, -$147.00 to date",
                   "- **PATTERN KXDRIP** (Fam KXDR): marked under zero on 5 of 7 days, -$100.00 to date",
                   "- **KXWALK-28AA-X1** (Fam KXWA, pattern KXWALK): marked -$102.00",
                   "value now 2.5c (outside book) -$102.00; last trade 4.2c +$0.00 (our own fill)",
                   "our bid 4.2c x 6,000, order 3 min old, position 0 -> 6,000, outside book 4.0 / 6.0",
                   "bid 3.9 ask None | 3.0 / 7.0", "`", "join wait KXWALK-28AA-X1 bid: joins 4c",
                   "Earlier in the window (2 shown, largest first)"):
            self.assertIn(s_, text)

    def _marks(self, **rows):
        """The day's one fill a market (100 bought at 80c, or sold at 20c for a name ending -S), against
        the given mark rows."""
        d = datetime.fromtimestamp(self.now - 600, timezone.utc)
        rows = {f"KXTWO-E1-{k.replace('_', '-')}": v for k, v in rows.items()}
        u = datetime.fromtimestamp(self.d0 + 9 * 3600, timezone.utc).date().isoformat()
        self.jsonl(f"fills_{u}.jsonl", [
            {"ts": self.d0 + 9 * 3600, "ticker": t, "series": "KXTWO", "event_ticker": "KXTWO-E1", "count": 200,
             "yes_price_cents": 20 if t.endswith("-S") else 80, "our_book_side": "ask" if t.endswith("-S") else "bid",
             "fill_id": f"two-{t}", "pos_before": 0, "pos_after": -200 if t.endswith("-S") else 200} for t in rows])
        self.jsonl(f"marks_{d.date()}.jsonl", [dict(ts=d.isoformat(), ticker=t, pos=1, **v) for t, v in rows.items()])

    def test_a_case_clears_the_bar_on_the_smaller_loss_of_its_two_marks(self):
        # R-261230-08: on 12/30 three of the four cases flagged were priced at what a one-sided book would
        # pay us, one of them -$124 at a 1c bid with the market at 71 / 73
        self._marks(
            DUMP=dict(last_cents=80, mark_cents=79, halt_mark_cents=1),            # our own fill last, one side gone
            THEIRS=dict(last_cents=76, mark_cents=76, halt_mark_cents=1),          # somebody else traded at 76c
            SHORT_S=dict(last_cents=20, mark_cents=20, halt_mark_cents=78),        # the same on a sold market
            BLOCK=dict(last_cents=80, mark_cents=55, halt_mark_cents=55),          # our own fill last, a real middle
            BOTH=dict(last_cents=50, mark_cents=52, halt_mark_cents=40),           # a loss at either: the smaller
            WORSE=dict(last_cents=10, mark_cents=60, halt_mark_cents=60))          # the outside book is the smaller
        lc = rv.sec_loss_cases(DAY, now=self.now)
        got = {c["ticker"].split("-", 2)[2]: (c["usd"], c["value"], c["value_src"], c["outside_usd"], c["last_usd"],
                                              c["last_own"]) for c in lc["cases"] if c["series"] == "KXTWO"}
        self.assertEqual(got, {"BLOCK": (-50.0, 55.0, "outside book", -50.0, 0.0, True),
                               "BOTH": (-60.0, 50.0, "last trade", -80.0, -60.0, False),
                               "WORSE": (-40.0, 60.0, "outside book", -40.0, -140.0, False)})
        self.assertEqual([(c["ticker"].split("-", 2)[2], c["outside_usd"], c["usd"], c["value_src"], c["last_own"])
                          for c in lc["set_aside"]],
                         [("DUMP", -158.0, -2.0, "bot's own mark", True), ("THEIRS", -158.0, -8.0, "last trade", False),
                          ("SHORT-S", -116.0, 0.0, "bot's own mark", True)])
        # the pattern's $ is the cases' own: no set-aside market in it
        p = {p["series"]: p for p in lc["patterns"]}["KXTWO"]
        self.assertEqual((p["usd"], p["markets"], sorted(c["ticker"].split("-", 2)[2] for c in p["cases"])),
                         (-150.0, 3, ["BLOCK", "BOTH", "WORSE"]))
        self.assertFalse([f for f in rv.loss_case_flags(DAY, {"loss_cases": lc}) if "dump" in f["fingerprint"]])
        L = []
        rv._ev_loss_cases({"loss_cases": lc}, L.append)
        text = "\n".join(L)
        self.assertIn("value now 50.0c (last trade) -$60.00; outside book 40.0c -$80.00", text)
        self.assertIn("Set aside, over the bar at the outside book alone (3, the day's first; no flag): 11-24 "
                      "KXTWO-E1-DUMP -$158.00 at the outside book's 1.0c, -$2.00 at the bot's own mark, 79.0c", text)

    def test_our_own_newest_fill_names_the_last_trade_even_after_the_day(self):
        self._marks(BLOCK=dict(last_cents=81, mark_cents=55, halt_mark_cents=55))      # not the 80c we paid ...
        self.assertEqual([c["ticker"] for c in rv.sec_loss_cases(DAY, now=self.now)["cases"]
                          if c["series"] == "KXTWO"], [])
        ts = self.d1 + 1800                                                            # ... until we buy more at 81c
        u = datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
        self.jsonl(f"fills_{u}.jsonl", [{"ts": ts, "ticker": "KXTWO-E1-BLOCK", "count": 5, "yes_price_cents": 81,
                                         "our_book_side": "bid", "fill_id": "late"}])
        c = [c for c in rv.sec_loss_cases(DAY, now=self.now)["cases"] if c["series"] == "KXTWO"]
        self.assertEqual([(x["usd"], x["last_own"], x["n_fills"]) for x in c], [(-50.0, True, 1)])

    def test_a_round_trip_is_read_at_our_own_prices_and_an_unwind_is_not_one(self):
        lc = rv.sec_loss_cases(DAY - timedelta(days=1), now=self.now)
        c = {c["ticker"]: c for c in lc["cases"]}["KXWALK-28BB-X2"]
        self.assertEqual((c["kind"], c["usd"], c["rt_usd"], c["bought"], c["sold"]),
                         ("round trip", -15.0, -15.0, 1000.0, 1000.0))
        self.assertEqual([(g["dir"], g["contracts"], g["open_c"], g["close_c"], g["usd"]) for g in c["legs"]],
                         [("long", 1000.0, 5.0, 3.5, -15.0)])
        # a sale of a lot held from before the window closes old inventory: no round trip
        rows = [{"ts": self.d0 + 60, "ticker": "KXOLD-1-T1", "count": 500, "yes_price_cents": 10,
                 "our_book_side": "ask", "pos_before": 500, "pos_after": 0, "avg_before": 30, "fill_id": "x1"}]
        self.assertEqual(rv.loss_round_trips(rows, self.d0 - 86400), {})
        # ... and one opened more than LOSS_RT_HOURS before its close is not one either
        rows = [{"ts": self.d0, "ticker": "KXSLOW-1-T1", "count": 500, "yes_price_cents": 30,
                 "our_book_side": "bid", "pos_before": 0, "pos_after": 500, "fill_id": "s1"},
                {"ts": self.d0 + 30 * 3600, "ticker": "KXSLOW-1-T1", "count": 500, "yes_price_cents": 10,
                 "our_book_side": "ask", "pos_before": 500, "pos_after": 0, "fill_id": "s2"}]
        self.assertEqual(rv.loss_round_trips(rows, self.d0 - 86400), {})
        self.assertEqual(len(rv.loss_round_trips(rows, self.d0 - 86400, hours=36.0)["KXSLOW-1-T1"]), 1)

    def test_the_bars_the_pack_and_the_switch(self):
        with mock.patch.object(rv, "LOSS_PATTERN_USD", 200.0), mock.patch.object(rv, "LOSS_DRIP_USD", 150.0):
            lc = rv.sec_loss_cases(DAY, now=self.now)
            self.assertEqual(lc["patterns"], [])
            self.assertEqual({c["pattern"] for c in lc["cases"]}, {None})
            self.assertEqual(sorted(f["fingerprint"] for f in rv.loss_case_flags(DAY, {"loss_cases": lc})),
                             [f"loss:kxlone-e1-t1:{DAY.isoformat()}", f"loss:kxwalk-28aa-x1:{DAY.isoformat()}"])
        with mock.patch.object(rv, "LOSS_FLAGS_MAX", 1), mock.patch.object(rv, "LOSS_PATTERN_USD", 200.0), \
                mock.patch.object(rv, "LOSS_DRIP_USD", 150.0):
            lc = rv.sec_loss_cases(DAY, now=self.now)        # the largest lone case only
            self.assertEqual([f["fingerprint"] for f in rv.loss_case_flags(DAY, {"loss_cases": lc})],
                             [f"loss:kxwalk-28aa-x1:{DAY.isoformat()}"])
        # a day with no fills in the window; a failed trace read leaves the cases standing
        empty = rv.sec_loss_cases(DAY + timedelta(days=30), now=self.now + 30 * 86400)
        self.assertEqual((empty["fills"], empty["cases"], empty["patterns"]), (0, [], []))
        with mock.patch.object(rv, "loss_traces", side_effect=OSError("no sink")):
            lc = rv.sec_loss_cases(DAY, now=self.now)
        self.assertEqual((len(lc["cases"]), lc["traces"], lc["traces_error"]), (2, {}, "OSError: no sink"))
        L = []
        rv._ev_loss_cases({"loss_cases": lc}, L.append)
        self.assertIn("the traces failed to read: OSError: no sink", "\n".join(L))
        # the pack lists it after 3c; section 0 carries its flags; IMM_REVIEW_LOSS_CASES=0 turns it off
        labels = [h for h, _fn in rv.EV_SECTIONS]
        self.assertEqual(labels.index("3d. Loss cases to investigate"),
                         labels.index("3c. Kept sides of the breakers") + 1)
        with mock.patch("time.time", return_value=self.now):
            ev = rv.collect(DAY, only=["loss_cases"])
        self.assertEqual(len(ev["loss_cases"]["cases"]), 2)
        fps = [f["fingerprint"] for f in rv.sec_flags(DAY, ev)["flags"]]
        self.assertIn("loss-pattern:kxwalk", fps)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_LOSS_CASES": "0"}):
            self.assertNotIn("loss_cases", rv.collect(DAY, only=["loss_cases"]))
        L = []
        rv._ev_loss_cases({}, L.append)
        self.assertIn("IMM_REVIEW_LOSS_CASES=0", "\n".join(L))


class SinceLiveTests(Base):
    """R-261126-07: the registry read a change only at day 7 (early warnings from
    day 2); a change's own first day went unread."""

    def setUp(self):
        super().setUp()
        for i in range(1, 8):          # the usual week: the RT scope earns, KXGR does not exist
            self.archive(DAY - timedelta(days=i), {"KXRT-A-1": _row(rew=30, pnl=-5, rest=1000),
                                                   "KXZZ-B-1": _row(rew=20, pnl=0)})
        self.archive(DAY, {
            "KXGR-26X-A": _row(rew=58.85, pnl=-295.23, fills=37, cts=4918, rest=4327, pos1=-595, mk1=78,
                               fx=[0, 0, -148, 4918, 0, 0, -236, 4918]),
            "KXRT-A-1": _row(rew=10, pnl=-30, rest=1000),
            "KXZZ-B-1": _row(rew=20, pnl=0)})
        mk = lambda k, hh, mm, sc, subj: {"key": k, "live_at": _ts(DAY, hh, mm), "scope": sc,   # noqa: E731
                                          "metric": "net", "subject": subj, "ids": []}
        self.st = {"aaa1111": mk("aaa1111", 15, 19, {"series": ["KXGR"]}, "imm: KXGR quotes 1-99c"),
                   "bbb2222": mk("bbb2222", 16, 45, {"series": ["KXGR"]}, "imm: KXGR x5"),
                   "ccc3333": mk("ccc3333", 9, 0, {"series": ["KXRT"]}, "imm: RT lean"),
                   "ddd4444": mk("ddd4444", 9, 0, {"book": True}, "imm: state save retries"),
                   "old5555": {**mk("old5555", 9, 0, {"series": ["KXZZ"]}, "imm: old"),
                               "live_at": _ts(DAY - timedelta(days=5), 9, 0)}}

    def run_it(self):
        universe = {"KXGR", "KXRT", "KXZZ"}
        return rv.since_live(DAY, self.st, self.st, universe, {})

    def test_a_new_scope_losing_on_its_first_day_is_flagged(self):
        sl = self.run_it()
        self.assertEqual((sl["n"], sl["book_wide"], sl["flagged"]), (2, 1, 1))  # old5555 is outside 3 days
        gr = sl["rows"][0]
        self.assertEqual(gr["keys"], ["aaa1111", "bbb2222"])                     # same day, same scope: one row
        self.assertEqual(gr["flags"], ["losing"])
        self.assertTrue(gr["new"])
        self.assertAlmostEqual(gr["net"], -236.38)
        self.assertAlmostEqual(gr["vs_usual"], -236.38)
        self.assertAlmostEqual(gr["mt_c"], -4.8, places=1)
        self.assertEqual(gr["largest"]["ticker"], "KXGR-26X-A")
        self.assertAlmostEqual(gr["largest"]["at_risk"], 130.9)                  # a short at 78c can lose 22c more
        self.assertAlmostEqual(gr["live_share"], 0.36, places=2)
        rt = sl["rows"][1]
        self.assertEqual(rt["keys"], ["ccc3333"])
        self.assertEqual(rt["flags"], [])                    # -$20 vs a $25 usual: a loss of $20 is under $50
        self.assertAlmostEqual(rt["vs_usual"], -45.0)

    def test_picked_off_and_render(self):
        # R-261202-06: rewards above the fills' trading loss is not a pick-off (b319d8b+d02ddd7
        # read PICKED OFF at -10.1c on 125 contracts while +$44 net)...
        self.archive(DAY, {"KXRT-A-1": _row(rew=10, pnl=5, fills=3, cts=50, fx=[0, 0, 0, 0, 0, 0, -7.5, 50])})
        rv._REG_DAYS.clear()
        rt = [r for r in self.run_it()["rows"] if r["keys"] == ["ccc3333"]][0]
        self.assertEqual((rt["mt_c"], rt["flags"]), (-15.0, []))
        # ...a trading loss above them is
        self.archive(DAY, {"KXRT-A-1": _row(rew=10, pnl=-15, fills=3, cts=50, fx=[0, 0, 0, 0, 0, 0, -7.5, 50])})
        rv._REG_DAYS.clear()
        sl = self.run_it()
        rt = [r for r in sl["rows"] if r["keys"] == ["ccc3333"]][0]
        self.assertEqual(rt["flags"], ["picked off"])                            # -15c on 50 contracts
        L = []
        rv.render_since_live(sl, L.append)
        md = "\n".join(L)
        self.assertIn("**Since it went live**", md)
        self.assertIn("PICKED OFF", md)
        html = sr.render_since_live(sl)
        self.assertIn("Losing since it went live", html)
        self.assertIn("RT lean", html)
        self.assertEqual(sr.render_since_live({"rows": [{"flags": []}]}), "")
        self.assertIn(("1 new change(s) losing since live", "amber"),
                      sr.health_checks({"registry": {"since_live": sl}}))

    def test_the_hours_before_a_change_are_not_its_figures(self):
        # R-261216-13: 4620ce3 read LOSING on 12/16 for two fills 95 minutes before it went live
        self.archive(DAY, {"KXGR-26X-A": _row(rew=24, pnl=-300, fills=2, cts=1000, rest=4327, pos1=-600, mk1=78,
                                              fx=[0, 0, 0, 0, 0, 0, -300, 1000]),
                           "KXRT-A-1": _row(rew=10, pnl=-30, rest=1000), "KXZZ-B-1": _row(rew=20, pnl=0)})
        fill = lambda i, hh, mm, n, px: {"ts": _ts(DAY, hh, mm), "fill_id": i, "ticker": "KXGR-26X-A",   # noqa: E731
                                         "our_book_side": "ask", "yes_price_cents": px, "count": n}
        self.jsonl(f"fills_{DAY.isoformat()}.jsonl", [fill("a", 13, 0, 600, 28.0), fill("b", 20, 0, 400, 78.0)])
        row = lambda sl: [r for r in sl["rows"] if r["keys"] == ["aaa1111", "bbb2222"]][0]     # noqa: E731
        gr = row(self.run_it())
        self.assertEqual((gr["flags"], gr["net_new"], gr["fills"], gr["cts"]), ([], 24.0, 1, 400.0))
        self.assertEqual(gr["pre"], {"fills": 1, "cts": 600.0, "new_fills": -300.0, "rew": None})
        self.assertEqual(gr["mt_c"], 0.0)                     # the fill after it marks at its own price
        # with the hourly file the hours' rewards leave too, and the usual day counts by its share
        os.makedirs(os.path.dirname(rv.hourly_path(DAY.isoformat())), exist_ok=True)
        with open(rv.hourly_path(DAY.isoformat()), "w", encoding="utf-8", newline="") as fh:
            fh.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\nKXGR,2,18,10,7,7,1\nKXGR,20,6,10,5,5,1\n"
                     "KXRT,20,10,10,5,5,1\n")
        sl = self.run_it()
        gr = row(sl)
        self.assertEqual((gr["pre"]["rew"], gr["rew"], gr["net_new"]), (18.0, 6.0, 6.0))
        rt = [r for r in sl["rows"] if r["keys"] == ["ccc3333"]][0]
        self.assertAlmostEqual(rt["vs_usual"], -20 - 25 * 15 / 24, places=1)          # live 09:00: 15 of 24 h
        L = []
        rv.render_since_live(sl, L.append)
        self.assertIn("- aaa1111, bbb2222, the hours before it on its live day (not in its row): 1 fills, 600 "
                      "contracts, -$300.00 at the day's end, rewards +$18.00", "\n".join(L))
        # the same loss after it went live is its own; off = the whole live day
        self.jsonl(f"fills_{DAY.isoformat()}.jsonl", [fill("a", 16, 0, 600, 28.0), fill("b", 20, 0, 400, 78.0)])
        self.assertIn("losing", row(self.run_it())["flags"])
        self.jsonl(f"fills_{DAY.isoformat()}.jsonl", [fill("a", 13, 0, 600, 28.0), fill("b", 20, 0, 400, 78.0)])
        with mock.patch.dict(os.environ, {"IMM_REVIEW_SINCE_LIVE_SPLIT": "0"}):
            gr = row(self.run_it())
        self.assertEqual((gr["flags"], gr["net_new"], gr["pre"]), (["losing", "picked off"], -276.0, None))

    def test_a_loss_inside_one_tick_is_never_losing(self):
        # R-261130-07: a change read LOSING on one 0.1c mark move on 166,940 contracts at 1c
        gr = self.run_it()["rows"][0]
        self.assertEqual((gr["held"], gr["tick"], gr["within_tick"], gr["flags"]), (595, 0.595, False, ["losing"]))
        self.archive(DAY, {"KXGR-26X-A": _row(pnl=-150.0, pos0=166940, pos1=166940, mk0=1, mk1=1, rest=4327),
                           "KXRT-A-1": _row(rew=10, pnl=-30, rest=1000), "KXZZ-B-1": _row(rew=20, pnl=0)})
        rv._REG_DAYS.clear()
        sl = self.run_it()
        gr = [r for r in sl["rows"] if r["keys"] == ["aaa1111", "bbb2222"]][0]
        self.assertAlmostEqual(gr["net"], -150.0)
        self.assertEqual((gr["held"], gr["tick"], gr["within_tick"], gr["flags"]), (166940, 166.94, True, []))
        self.assertEqual(sl["flagged"], 0)
        L = []
        rv.render_since_live(sl, L.append)
        md = "\n".join(L)
        self.assertIn("-$150.00 (0.1c tick $166.94 on 166,940 held)", md)
        row = next(x for x in L if x.startswith("| aaa1111, bbb2222 |"))
        self.assertTrue(row.endswith("| WITHIN A TICK |"), row)
        self.assertNotIn("LOSING", row)
        self.assertEqual(sr.render_since_live(sl), "")                 # the email shows flagged rows only
        self.assertFalse([c for c in sr.health_checks({"registry": {"since_live": sl}})
                          if "losing since live" in c[0]])
        # a loss past the tick still flags
        self.archive(DAY, {"KXGR-26X-A": _row(pnl=-170, pos0=166940, pos1=166940, mk0=1, mk1=1),
                           "KXRT-A-1": _row(rew=10, pnl=-30, rest=1000), "KXZZ-B-1": _row(rew=20, pnl=0)})
        rv._REG_DAYS.clear()
        gr = [r for r in self.run_it()["rows"] if r["keys"] == ["aaa1111", "bbb2222"]][0]
        self.assertEqual((gr["within_tick"], gr["flags"]), (False, ["losing"]))

    def test_old_inventory_re_marking_is_not_losing(self):
        # R-261202-06: 2c419dd, a release pause, read LOSING on one 73-lot long bought before it
        self.archive(DAY, {"KXRT-A-1": _row(rew=10, pnl=-80, cr=-80, rest=1000, pos1=73, mk1=21),
                           "KXZZ-B-1": _row(rew=20, pnl=0)})
        rv._REG_DAYS.clear()
        sl = self.run_it()
        rt = [r for r in sl["rows"] if r["keys"] == ["ccc3333"]][0]
        self.assertEqual((rt["net"], rt["new_fills"], rt["carry_remark"], rt["net_new"]), (-70.0, 0.0, -80.0, 10.0))
        self.assertAlmostEqual(rt["vs_usual"], -95.0)                         # the old test would flag it
        self.assertEqual((rt["flags"], rt["inventory"]), ([], True))
        self.assertEqual((sl["flagged"], sl["inventory"]), (0, 1))             # inventory is not a flag
        L = []
        rv.render_since_live(sl, L.append)
        md = "\n".join(L)
        row = next(x for x in L if x.startswith("| ccc3333 |"))
        self.assertTrue(row.endswith("| INVENTORY (carry) |"), row)
        self.assertIn("| +$10.00 / +$0.00 / -$80.00 |", row)
        self.assertIn("- INVENTORY, the carry and not the change: ccc3333: imm: RT lean; rewards +$10.00, "
                      "trading -$80.00 since live (new fills +$0.00; carry re-marked -$80.00, settled +$0.00)", md)
        self.assertIn("1 losing on inventory", md)
        self.assertNotIn("RT lean", sr.render_since_live(sl))                 # the email: flagged rows only
        # the same loss made by new fills is LOSING
        self.archive(DAY, {"KXRT-A-1": _row(rew=0, pnl=-60, rest=1000), "KXZZ-B-1": _row(rew=20, pnl=0)})
        rv._REG_DAYS.clear()
        rt = [r for r in self.run_it()["rows"] if r["keys"] == ["ccc3333"]][0]
        self.assertEqual((rt["new_fills"], rt["flags"], rt["inventory"]), (-60.0, ["losing"], False))
        self.assertAlmostEqual(rt["vs_usual_new"], -85.0)
        # carry settled counts as carry too
        self.archive(DAY, {"KXRT-A-1": _row(rew=10, pnl=-80, cs=-80, rest=1000), "KXZZ-B-1": _row(rew=20, pnl=0)})
        rv._REG_DAYS.clear()
        rt = [r for r in self.run_it()["rows"] if r["keys"] == ["ccc3333"]][0]
        self.assertEqual((rt["carry_settled"], rt["flags"], rt["inventory"]), (-80.0, [], True))

    def test_series_command_splits_the_days(self):
        # R-261202-06: the day-archive snippet four runs wrote by hand
        for i, (rew, pnl, cr, cs) in enumerate(((5, -2, -1, 0), (7, 3, 4, -2), (1, -9, -3, -1))):
            self.archive(DAY - timedelta(days=2 - i), {
                "KXFOO-26X-A": _row(rew=rew, pnl=pnl, cr=cr, cs=cs, rest=100 * (i + 1), fills=i, cts=10 * i),
                "KXFOOBAR-26X-A": _row(rew=100, pnl=100),                    # ^KXFOO$ is not KXFOOBAR
                "KXBAR-26X-A": _row(rew=50)})
        res = rv.series_days("^KXFOO$", 3, DAY, split=(DAY - timedelta(days=1)).isoformat())
        d = res["days"]
        self.assertEqual([r["day"] for r in d], [(DAY - timedelta(days=k)).isoformat() for k in (2, 1, 0)])
        self.assertEqual([(r["rew"], r["pnl"], r["new_fills"], r["cr"], r["cs"], r["net"]) for r in d],
                         [(5, -2, -1, -1, 0, 3), (7, 3, 1, 4, -2, 10), (1, -9, -5, -3, -1, -8)])
        self.assertEqual([(r["rest"], r["fills"], r["cts"], r["markets"]) for r in d],
                         [(100, 0, 0, 1), (200, 1, 10, 1), (300, 2, 20, 1)])
        self.assertEqual((res["before"]["n_days"], res["before"]["net"]), (1, 3))
        self.assertEqual((res["after"]["n_days"], res["after"]["net"], res["after"]["net_day"],
                          res["after"]["new_fills"]), (2, 2, 1.0, -4))
        txt = rv.series_text(res)
        self.assertIn("new fills", txt)
        self.assertIn("(2 days, net/day 1.00)", txt)
        # a day with no archive says so; the CLI prints the table
        res = rv.series_days("^KXFOO$", 9, DAY)                     # setUp archives the 7 days before DAY
        self.assertTrue(res["days"][0].get("missing"))
        self.assertIn("(no day archive)", rv.series_text(res))
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(rv.main(["series", "--pattern", "^KXFOO$", "--days", "3", "--day", DAY.isoformat(),
                                      "--json"]), 0)
        self.assertEqual(json.loads(buf.getvalue())["days"][2]["pnl"], -9)

    def test_off_switch_and_errors_stay_inside_the_section(self):
        L = []
        rv.render_since_live({"error": "boom"}, L.append)
        self.assertIn("ERROR boom", L[0])
        L = []
        rv.render_since_live({}, L.append)
        self.assertEqual(L, [])

    def test_largest_position_reads_cost_mark_and_unrealized(self):
        # R-261128-05: "@ 3c ($195 at risk)" read as the price paid
        with mock.patch.object(rv, "_snapshot_avgs", return_value={"KXGR-26X-A": 70.0}):
            sl = self.run_it()
        big = sl["rows"][0]["largest"]
        self.assertAlmostEqual(big["unrealized"], -47.6)              # short 595 sold at 70c, marked 78c
        self.assertEqual(rv._pos_str(big), "KXGR-26X-A short 595 YES sold at 70.0c, mark 78c, -$47.60 "
                                           "unrealized; $130.90 still at risk")
        self.assertIn("long 10 YES bought at 11.0c, mark 3c, -$0.80 unrealized",
                      rv._pos_str({"ticker": "T", "pos": 10, "mark_c": 3, "at_risk": 0.3, "avg_c": 11.0,
                                   "unrealized": -0.8}))
        self.assertIn("short 595 YES cost n/a, mark 78c; $130.90 still at risk",
                      rv._pos_str(dict(big, avg_c=None, unrealized=None)))
        self.assertIn("short 595 YES sold at 70.0c", sr.render_since_live(sl))


def _tape(series, events, night_mark, day_mark, night_jumps, day_jumps, ct=200.0):
    """A kept imm_ideas tape: per event, mid-price trades in every ET hour
    marked night_mark c/ct in 00-06 ET and day_mark otherwise."""
    rows, jrows = [], []
    for ev in events:
        for h in range(24):
            m = night_mark if h < 7 else day_mark
            rows.append([series, ev, h, "wd", "24+", "m", "o",
                         ct, 10, ct, 0.0, ct, 0.0, ct, 0.0, ct, m * ct, 0.0, 0.0, ct, m * ct])
    for h in range(24):
        jrows.append([series, "EV", h, 1000.0, night_jumps if h < 7 else day_jumps, 0.0, 0.0])
    return {"series": series, "at": datetime.now(timezone.utc).timestamp(), "days": 45,
            "meta": {"markets": 4}, "rows": rows, "jrows": jrows}


class IdeasTests(Base):
    """Trading ideas from the data (Jack 2026-11-27: "IMM review should
    investigate and bring trading ideas like the 'mlb overnight' one based on
    looking at the data")."""

    def _seed(self):
        end = datetime.now(timezone.utc).timestamp() + 6 * 86400
        with open(os.path.join(rv.CACHE_DIR, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": datetime.now(timezone.utc).timestamp(), "val": {"rows": [
                {"series": "KXGOOD", "pool": 480.0, "x1": 16.0, "x3": 48.0, "x3_bar": 4, "n": 4, "end": end,
                 "reason": "not in allowlist", "call": "PASS",
                 "why": "a one-off with no sign the answer comes out slowly in public", "title": "Good",
                 "fam": "Other"}]}}, fh)
        tdir = os.path.join(self.review, "moat", "ideas", "tape")
        os.makedirs(tdir)
        with open(os.path.join(tdir, "KXGOOD.json"), "w", encoding="utf-8") as fh:
            json.dump(_tape("KXGOOD", ["E1", "E2", "E3", "E4"], -1.0, -12.0, 0.0, 6.0), fh)

    def test_section_15_scores_the_pool_inside_the_review_dirs(self):
        import imm_ideas
        live = (imm_ideas.CACHE_DIR, imm_ideas.REVIEW_DIR, imm_ideas.TAPE_DIR)
        self._seed()
        ev = rv.collect(DAY, bootstrap_days=0, only=["ideas"])
        idx = ev["ideas"]
        self.assertNotIn("error", idx)
        self.assertIn(("KXGOOD", "00-07"), [(sc["series"], sc["block"]) for sc in idx["ideas"]])
        self.assertEqual((idx["reads"]["refreshed"], idx["reads"]["failed"]), ([], {}))   # the kept tape: no reads
        self.assertTrue(os.path.exists(os.path.join(self.review, DAY.isoformat(), "ideas.json")))
        self.assertEqual((imm_ideas.CACHE_DIR, imm_ideas.REVIEW_DIR, imm_ideas.TAPE_DIR), live)   # restored
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 15. Farming ideas", md)
        self.assertIn("| KXGOOD | Good | 00-07 |", md)                  # the series' Kalshi title beside it (12/05)
        self.assertEqual(idx["program_life"]["error"], "reward_programs.json missing")
        self.assertIn("| unknown |", md)                                 # no program file: the column says so
        # off by switch
        with mock.patch.dict(os.environ, {"IMM_REVIEW_IDEAS": "0"}):
            self.assertNotIn("ideas", rv.collect(DAY, bootstrap_days=0, only=["ideas"]))

    def test_ideas_are_filed_and_get_their_own_email_block(self):
        self.archive(DAY, {"KXAAA-1-T1": _row(rew=50, pnl=-10)})
        self.write("status_incentive_mm.json", json.dumps({"updated_at": "2026-11-25T09:00:00Z"}))
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            rv.collect(DAY, bootstrap_days=0)
        d = os.path.join(self.review, DAY.isoformat())
        with open(os.path.join(d, "review.md"), "w", encoding="utf-8") as fh:
            fh.write("# V\n\n## Farming ideas\n- one idea\n")
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump({"verdict": "ok", "findings": [
                {"fingerprint": "ops:a", "kind": "ops", "severity": "P1", "title": "a", "decision_needed": True,
                 "email": {"headline": "The sync is stuck"}}],
                "ideas": [{"fingerprint": "idea:kxgood-nights", "title": "quote KXGOOD 00-07 ET", "severity": "P2",
                           "email": {"headline": "Quote the Good series at night", "why": "news lands by day",
                                     "fix": "join the night family to 12/03", "value": "+$13/night (modelled)"},
                           "plan": {"change": "IMM_ASTEST_MLB_SERIES += KXGOOD"}}]}, fh)
        rv.ledger_ingest(DAY)
        it = next(x for x in rv.ledger_state().values() if x["fingerprint"] == "idea-kxgood-nights")
        self.assertEqual((it["kind"], it["idea"], it["status"]), ("idea", True, "proposed"))
        subject, page, text, _ = sr.build(DAY)
        self.assertIn("| 2 waiting on you, 2 new |", subject)            # the list holds the idea...
        self.assertIn("TODAY'S DECISIONS (1)", text)                     # ...which is not one of the cards
        self.assertIn("Farming ideas", page)                          # Jack 2026-12-10: "propose farming ideas"
        self.assertNotIn("Trading ideas", page)
        self.assertIn("Quote the Good series at night", page)
        self.assertIn("Run the pilot: text", page)
        self.assertIn("FARMING IDEAS (1)", text)
        self.assertLess(page.index("The sync is stuck"), page.index("Quote the Good series at night"))
        # a day with none says so
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump({"verdict": "ok", "findings": [], "ideas": []}, fh)
        _, page, text, _ = sr.build(DAY)
        self.assertIn("No farming idea worth a pilot today.", page)
        self.assertIn(f"do {it['id']}</b>", page)                        # the 11/24 one, still proposed
        with mock.patch.object(sr, "WAITLIST", False):
            self.assertIn("Earlier ideas still waiting", sr.build(DAY)[1])

    def test_every_idea_and_every_waiting_one_reaches_the_email(self):
        # Jack 2026-11-30: "yes the review email should allow unlimited ideas" -- the review wrote 2
        # a day and the email showed 6 of the waiting ones
        self.archive(DAY, {"KXAAA-1-T1": _row(rew=50, pnl=-10)})
        self.write("status_incentive_mm.json", json.dumps({"updated_at": "2026-11-25T09:00:00Z"}))
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            rv.collect(DAY, bootstrap_days=0)

        def ideas(lo, hi):
            return [{"fingerprint": f"idea:kxs{i:02d}-nights", "title": f"quote KXS{i:02d} 00-07 ET",
                     "severity": "P2", "email": {"headline": f"Quote series {i:02d} at night",
                                                 "why": "news lands by day", "fix": "join the night family",
                                                 "value": "+$5/night (modelled)"}} for i in range(lo, hi)]

        def file_day(day, xs):
            d = os.path.join(self.review, day.isoformat())
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "findings.json"), "w") as fh:
                json.dump({"verdict": "ok", "findings": [], "ideas": xs}, fh)
            rv.ledger_ingest(day)
            return d

        file_day(DAY - timedelta(days=1), ideas(0, 9))          # the day before: 9, still waiting on Jack
        d = file_day(DAY, ideas(9, 14))                          # today: 5
        with open(os.path.join(d, "review.md"), "w", encoding="utf-8") as fh:
            fh.write("# V\n\n## Farming ideas\n- every one\n")
        _, page, text, _ = sr.build(DAY)
        self.assertIn("FARMING IDEAS (5)", text)
        for i in range(9, 14):
            self.assertIn(f"Quote series {i:02d} at night", page)
            self.assertIn(f"Quote series {i:02d} at night", text)
        lst = page[page.index("Waiting on you <span"):page.index("The north star")] \
            if "The north star" in page else page[page.index("Waiting on you <span"):page.index("Today&#x27;s decisions")]
        for i in range(14):                                       # the list has every one, a row each
            self.assertEqual(lst.count(f"Quote series {i:02d} at night"), 1)
        with mock.patch.object(sr, "WAITLIST", False):
            _, page, _, _ = sr.build(DAY)
        w0 = page.index("Earlier ideas still waiting")
        waiting = page[w0:page.index("</div>", w0)]                # the backlog line alone
        for i in range(9):
            self.assertIn(f"Quote series {i:02d} at night", waiting)
        self.assertNotIn("Quote series 09 at night", waiting)    # today's are cards, not the backlog

    def test_the_pack_lists_every_open_idea(self):
        # no cap since 2026-11-30: the pack showed 10, so an 11th open idea could be offered twice
        out = []
        rv.render_ideas({"open_ideas": [{"id": f"R-261129-{i:02d}", "status": "proposed", "title": f"idea {i}"}
                                        for i in range(1, 15)]}, out.append)
        line = next(ln for ln in out if ln.startswith("Open ideas in the ledger"))
        for i in range(1, 15):
            self.assertIn(f"R-261129-{i:02d} proposed: idea {i}", line)

    def test_the_record_column_carries_the_pick_offs(self):
        # R-261129-06: every block prints its own 3-day pick-offs and 7-day 5-minute mark-out; a row
        # scored before 12/07 has neither and prints as before
        base = {"series": "KXGOOD", "block": "07-12", "net": 4.0, "windows_left": 5, "prize": 4.2, "trading": -0.2,
                "markout": {"worst": -1.0, "settled": None}, "events": 4, "thin": False,
                "jumps": {"in": 0.0, "rest": 0.0}, "q": 0.01, "stop": None, "own": None, "veto": None,
                "pickoffs_3d": 0, "m5_7d": 1.5, "m5_7d_cts": 200.0, "pickoff_hours": "all day",
                "pickoffs_all_day": None}
        hot = dict(base, series="KXHOT", pickoffs_3d=5, m5_7d=-30.0, m5_7d_cts=80.0,
                   veto="picked off in our own book: 5 pick-offs in 3 ET days and today (toxic-halts sink)")
        old = {k: v for k, v in base.items() if k not in rv.IDEA_KEEP[-5:]}
        self.assertEqual(rv.IDEA_KEEP[-5:], ("pickoffs_3d", "m5_7d", "m5_7d_cts", "pickoff_hours", "pickoffs_all_day"))
        out = []
        rv.render_ideas({"ideas": [base, dict(old, series="KXOLD")], "vetoed": [hot], "bar": {}}, out.append)
        rows = {ln.split(" | ")[0][2:]: ln for ln in out if ln.startswith("| KX")}
        self.assertTrue(rows["KXGOOD"].endswith("| never quoted; pick-offs 3d 0, m5 7d +1.50c on 200 cts |"))
        self.assertTrue(rows["KXHOT"].endswith("| picked off in our own book: 5 pick-offs in 3 ET days and today "
                                               "(toxic-halts sink); pick-offs 3d 5, m5 7d -30.00c on 80 cts |"))
        # no stop, no numbers; the program (MODELLED) cell sits between (unknown: not read here)
        self.assertTrue(rows["KXOLD"].endswith("|  | unknown | never quoted |"), rows["KXOLD"])

    def test_a_night_row_at_the_familys_size_and_the_members_table(self):
        # THE NIGHTS FIXES (2026-12-09): a night block says its size and takes no family tax; the
        # members' size check prints whole, its family line first
        night = {"series": "KXNIGHT", "block": "00-07", "net": 3.0, "windows_left": 6, "prize": 3.5,
                 "trading": -0.5, "markout": {"worst": -1.0, "settled": None}, "events": 4, "thin": False,
                 "jumps": {"in": 0.0, "rest": 1.0}, "q": 0.02, "stop": None, "own": None, "veto": None,
                 "family": "Politics", "tax": 0.9, "call": "ADD", "not_enrolled_call": "ADD: weekly data",
                 "size": {"mult": 6.0, "rewards_x": 1.464, "fills_x": 1.66}}
        day = dict(night, series="KXDAY", block="07-12", size=None)
        nm = {"size": 6.0, "step": 8.0, "rewards_x": 1.171, "fills_x": 1.234, "window": ["2026-11-11", "2026-12-08"],
              "min_nights": 5, "min_gain": 0.5, "family_min_gain": 5.0, "cap": 6.67, "daily_loss": 100.0,
              "cap_note": "the night total-size cap (x6.67) trims only the deep-book multiplier, never the family's "
                          "own size: it does not bind the step",
              "family": {"gain_night": 6.1, "p": 0.0, "members": 4, "thin": 2, "losing": ["KXLOSE"],
                         "gain_without_losing": 6.6, "call": "SIZE UP"},
              "rows": [{"series": "KXUP", "call": "SIZE UP", "program": "pays now, to 12/12 00:00 ET",
                        "nights": 6, "nights_at_size": 6, "first": "2026-12-02",
                        "last": "2026-12-07", "rew_night": 40.0, "trading_night": 0.0, "net_night": 40.0, "tax": 0.0,
                        "gain_night": 6.86, "fills": 6, "unmarked": 0},
                       {"series": "KXNEVER", "call": "THIN", "nights": 0, "nights_at_size": 0, "first": None,
                        "last": None, "rew_night": None, "trading_night": None, "net_night": None, "tax": None,
                        "gain_night": None, "fills": 0, "unmarked": 0}]}
        out = []
        rv.render_ideas({"ideas": [night, day], "bar": {"night_size": 6.0, "night_keep": True,
                                                        "size_model": {"rewards": 0.55, "fills": 0.731}},
                         "night_members": nm}, out.append)
        text = "\n".join(out)
        rows = {ln.split(" | ")[0][2:]: ln for ln in out if ln.startswith("| KX")}
        self.assertIn("| 00-07 at x6 |", rows["KXNIGHT"])
        self.assertIn("Politics (tax n/a: a night keeps the tape's net)", rows["KXNIGHT"])
        self.assertIn("| 07-12 |", rows["KXDAY"])
        self.assertIn("Politics (0.9)", rows["KXDAY"])
        self.assertIn("Night blocks are priced at the family's size, x6", text)
        self.assertIn("Nights members' size (THE NIGHTS FIXES, 12/09", text)
        self.assertIn("SIZE UP: the step adds +6.10 a night over 4 paid members", text)
        self.assertIn("losing KXLOSE, without them +6.60", text)
        self.assertIn("(reward_programs.json). The night total-size cap (x6.67)", text)
        self.assertTrue(rows["KXUP"].startswith("| KXUP | SIZE UP | pays now, to 12/12 00:00 ET | 6 (6) | 2026-12-02 | "
                                                "2026-12-07 | 40.0 | 0.0 |"), rows["KXUP"])
        self.assertTrue(rows["KXNEVER"].startswith("| KXNEVER | THIN | unknown | 0 (0) |  |  | n/a |"), rows["KXNEVER"])

    def test_the_night_tables_say_the_realisation_factor(self):
        # THE NIGHT REALISATION (Jack 2026-12-21: "Yes, calibrate the scan's share estimate"): the
        # line under the night pricing gives the run's factor, its count and its spread
        real = {"factor": 0.1927, "n": 24, "nights": 67, "window": ["2026-11-06", "2026-12-21"],
                "why": "the median of 24 series that joined the family: their first nights earned x0.19 of what "
                       "their night block said (middle half x0.04-0.37; together x0.23)"}
        out = []
        rv.render_ideas({"ideas": [], "bar": {"night_size": 6.0, "night_keep": True,
                                              "size_model": {"rewards": 0.55, "fills": 0.731},
                                              "night_realisation": real}}, out.append)
        line = next(ln for ln in out if "THE NIGHT REALISATION" in ln)
        self.assertTrue(line.startswith("...and at what joined series went on to earn (THE NIGHT REALISATION, 12/21): "
                                        "night rewards are x0.1927 of the scan's figure [MODELLED]: the median of 24 "
                                        "series"), line)
        self.assertIn("Fills and trading are not scaled (67 series-nights, the joins since 2026-11-06). The rewards "
                      "column is after the factor, the floor check before it.", line)
        self.assertIn("Day blocks are not scaled", line)
        # R-261223-01: the check after the factor, and the block's own count in its row
        out = []
        low = {"series": "KXLOW", "block": "00-07", "clear_floor": 1, "clear_of": 7, "period_days": 14.0,
               "under_floor": True}
        rv.render_ideas({"ideas": [dict(low, series="KXHIGHER", clear_floor=5, under_floor=False), low],
                         "bar": {"night_realisation": real, "night_floor": {"after_factor": True}}}, out.append)
        line = next(ln for ln in out if "THE NIGHT REALISATION" in ln)
        self.assertIn("The rewards column is after the factor, and so is the floor check (R-261223-01", line)
        self.assertNotIn("the floor check before it", line)
        row = {k: next(ln for ln in out if ln.startswith(f"| {k} |")) for k in ("KXLOW", "KXHIGHER")}
        self.assertIn("UNDER THE FLOOR: 1 of 7 markets reach the payout floor in the 14-day period", row["KXLOW"])
        self.assertIn("5 of 7 markets reach the payout floor", row["KXHIGHER"])
        self.assertNotIn("UNDER THE FLOOR", row["KXHIGHER"])
        self.assertTrue({"clear_floor", "clear_of", "period_days", "under_floor"} <= set(rv.IDEA_KEEP))
        # nothing measured: the line says why, and claims no factor
        out = []
        rv.render_ideas({"ideas": [], "bar": {"night_realisation": {
            "factor": None, "n": 0, "rows": [], "why": "no series joined the nights family in the window"}}},
            out.append)
        line = next(ln for ln in out if "THE NIGHT REALISATION" in ln)
        self.assertTrue(line.endswith("night rewards are not scaled to what joined series earned: no series joined "
                                      "the nights family in the window."), line)
        self.assertNotIn("rewards column", line)
        # an archive from before the measure: no line
        out = []
        rv.render_ideas({"ideas": [], "bar": {"night_size": 6.0}}, out.append)
        self.assertFalse([ln for ln in out if "THE NIGHT REALISATION" in ln])
        self.assertIn("size", rv.IDEA_KEEP)
        # a failed check says so; none at all prints nothing
        out = []
        rv.render_night_members({"error": "ValueError: x", "rows": []}, out.append)
        self.assertIn("FAILED: ValueError: x", "\n".join(out))
        out = []
        rv.render_night_members({}, out.append)
        self.assertEqual(out, [])



CYCLE_HEADER = ("ts,ticker,ext_bid,ext_ask,yes_depth,no_depth,target,est_frac,qual_sides,acct_pos,own_pos,"
                "pool_per_day,quoted,own_bid_ct,own_ask_ct,own_bid_top,own_ask_top,own_pad_bid_ct,own_pad_ask_ct,"
                "want_bid_ct,want_ask_ct,want_pad_ct,hour_mult,rung_lo,room_buy,room_sell,vol24h,discount,"
                "is_scan,is_sticky,reduce_only,fast,run_id,config_hash")


def _cycle_row(t: float, ticker: str, frac: float, pool: float, bid_ct: float, ask_ct: float,
               bid_top, ask_top, pad_b=0.0, pad_a=0.0, mult=1.0) -> str:
    z = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bt = "" if bid_top is None else str(bid_top)
    at = "" if ask_top is None else str(ask_top)
    return (f"{z},{ticker},40,42,1000,1000,1000,{frac},2,0,0,{pool},{bid_ct + ask_ct},{bid_ct},{ask_ct},{bt},{at},"
            f"{pad_b},{pad_a},0,0,0,{mult},2,0,0,0,0.5,0,0,0,0,run1,cfg1")


class HourlyMoatTests(Base):
    """The hourly moat (Jack 2026-11-27, the quoted-windows ideas): the review's
    cycle-log pass keeps rewards and resting per series and ET hour, by the
    dashboard's own rule, so the hours of a day sum to the day archive."""

    def _logs(self):
        s, e = rv.et_bounds(DAY)
        u1, u2 = rv.utc_dates(DAY)
        split = datetime.fromisoformat(u2 + "T00:00:00+00:00").timestamp()
        f1, f2 = [], []
        # file 1: cycles before the ET day (they set the first gap), 09:00 ET on
        # at 30 s, a 40-minute silence (capped at 900 s), a pad and a one-sided book
        ts1 = [s - 60, s - 30] + [_ts(DAY, 9, 0) + 30 * i for i in range(5)] + [_ts(DAY, 9, 42), _ts(DAY, 9, 43)]
        for t in ts1:
            f1.append(_cycle_row(t, "KXAAA-1-T1", 0.10, 100.0, 50, 30, 40, 42, mult=2.0))
            f1.append(_cycle_row(t, "KXAAA-2-T1", 0.05, 0.0, 10, 0, 12, None, pad_b=10, mult=2.0))
            f1.append(_cycle_row(t, "KXBBB-1-T1", 0.20, 50.0, 0, 0, None, None))
        # file 2 (the next UTC day): its first cycle earns nothing, by the dashboard's rule
        ts2 = [split + 30, split + 60, split + 90, e - 30, e + 30]
        for t in ts2:
            f2.append(_cycle_row(t, "KXAAA-1-T1", 0.10, 100.0, 50, 30, 40, 42))
            f2.append(_cycle_row(t, "KXBBB-1-T1", 0.20, 50.0, 5, 5, 30, 35, mult=1.5))
        p1 = self.write(f"cycle_log_{u1}.csv", CYCLE_HEADER + "\n" + "\n".join(f1) + "\n")
        p2 = self.write(f"cycle_log_{u2}.csv", CYCLE_HEADER + "\n" + "\n".join(f2) + "\n")
        return p1, p2

    def test_the_hours_are_the_dashboards_hours(self):
        import imm_dashboard
        paths = self._logs()
        rows = rv.hourly_rows(DAY)
        mine = {(r["series"], r["hour"]): r for r in rows}
        # the dashboard's own parse of the same files, per series and ET hour of the day
        s, e = rv.et_bounds(DAY)
        want_rew, want_rest = defaultdict(float), defaultdict(float)
        for p in paths:
            v = imm_dashboard.parse_cycle_file(p)
            for src, dst in ((v["hourly"], want_rew), (v["rest"], want_rest)):
                for t, hs in src.items():
                    for h, x in hs.items():
                        if s <= h * 3600 < e:
                            dst[(t.split("-")[0], datetime.fromtimestamp(h * 3600, rv.ET).hour)] += x
        self.assertTrue(want_rew and want_rest)
        for k, x in want_rew.items():
            self.assertAlmostEqual(mine[k]["rew"], x, places=5, msg=k)
        for k, x in want_rest.items():
            self.assertAlmostEqual(mine[k]["rest_h"], x / 3600.0, places=3, msg=k)
        self.assertEqual({k for k, r in mine.items() if r["rew"] > 0}, {k for k, x in want_rew.items() if x > 0})
        # 09:00 ET: 4 gaps of 30 s after the 09:00 cycle, whose own gap is capped at 900 s
        a9 = mine[("KXAAA", 9)]
        self.assertAlmostEqual(a9["rew"], 0.10 * 100.0 * (900 + 4 * 30 + 900 + 60) / 86400.0, places=6)
        self.assertEqual(a9["hour_mult"], 2.0)                    # what was resting rested at x2
        # the pad (10 x 1c) and the one-sided book rest too: the 12c bid on the other 0 contracts
        self.assertGreater(mine[("KXAAA", 9)]["rest_h"], 0)
        self.assertNotIn(("KXBBB", 9), {k for k, r in mine.items() if r["rest_h"] > 0})   # nothing rested
        self.assertEqual(mine[("KXBBB", 19)]["hour_mult"], 1.5)

    def test_save_and_fill_the_window_within_the_budget(self):
        self._logs()
        self.assertEqual(rv.save_hourly(DAY), len(rv.hourly_rows(DAY)))
        with open(rv.hourly_path(DAY.isoformat()), encoding="utf-8") as fh:
            self.assertEqual(fh.readline().strip(), ",".join(rv.HOURLY_COLS))
        # the budget caps the passes over days with no file; a day with no cycle log writes nothing
        os.remove(rv.hourly_path(DAY.isoformat()))
        res = rv.ensure_hourly(DAY, days=5, budget=2)
        older = [(DAY - timedelta(days=i)).isoformat() for i in range(1, 5)]
        self.assertEqual(res["written"], [DAY.isoformat(), older[0]])   # the day before sits in this UTC file too
        self.assertEqual((res["no_log"], res["missing"]), ([older[1]], older[2:]))
        self.assertIs(rv.ensure_hourly(DAY, days=5, budget=2), res)   # one fill per collect
        again = rv.ensure_hourly(DAY, days=5, budget=4)            # a bigger budget runs again
        self.assertEqual((again["no_log"], again["missing"]), (older[1:], []))
        mo = rv.sec_moat(DAY)
        self.assertEqual(mo["assets"]["hourly_days"], 2)


class QuotedWindowsTests(Base):
    """Section 15's second half: the groups the bot already quotes, block by
    block (imm_quoted_windows.py)."""

    def test_section_15_shows_a_losing_block(self):
        import csv as _csv
        hd = os.path.join(rv.MOAT_DIR, "hourly")
        os.makedirs(hd, exist_ok=True)
        fills, settles = [], []
        for i in range(10):
            d = DAY - timedelta(days=9 - i)
            with open(os.path.join(hd, d.isoformat() + ".csv"), "w", newline="", encoding="utf-8") as fh:
                w = _csv.DictWriter(fh, fieldnames=rv.HOURLY_COLS)
                w.writeheader()
                w.writerow({"series": "KXLOSE", "hour": 8, "rew": 1.0, "pool": 10.0, "rest_h": 500.0, "mkt_h": 1.0,
                            "hour_mult": 1.0})
                w.writerow({"series": "KXLOSE", "hour": 14, "rew": 1.0, "pool": 10.0, "rest_h": 500.0, "mkt_h": 1.0,
                            "hour_mult": 1.0})
            t = _ts(d, 8, 30)
            fills.append({"ts": t, "fill_id": f"x{i}", "ticker": f"KXLOSE-D{i}-T1", "series": "KXLOSE",
                          "our_book_side": "bid", "yes_price_cents": 50.0, "count": 20.0})
            settles.append({"ts": datetime.fromtimestamp(t + 60, timezone.utc).isoformat(),
                            "ticker": f"KXLOSE-D{i}-T1", "result": "no"})
        by_u = defaultdict(list)
        for f in fills:
            by_u[datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat()].append(f)
        for u, rows in by_u.items():
            self.jsonl(f"fills_{u}.jsonl", rows)
        by_u = defaultdict(list)
        for x in settles:
            by_u[x["ts"][:10]].append(x)
        for u, rows in by_u.items():
            self.jsonl(f"settlements_{u}.jsonl", rows)
        ev = rv.collect(DAY, bootstrap_days=0, only=["ideas"])
        q = ev["ideas"]["quoted"]
        self.assertNotIn("error", q)
        self.assertEqual([(r["group"], r["block"]) for r in q["stand_down"]], [("KXLOSE", "07-12")])
        self.assertEqual(q["stand_down"][0]["net"], 10 * (1.0 - 10.0))
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("### Quoted windows", md)
        self.assertIn("STAND DOWN: the block's fills lose more than it earns", md)
        self.assertIn("| KXLOSE (Fam KXLO) | 07-12 |", md)
        self.assertIn("net by hour 08:-90", md)
        md.encode("cp1252", errors="strict")
        # off by switch: the pool's ideas still run
        with mock.patch.dict(os.environ, {"IMM_IDEAS_QUOTED": "0"}):
            ev = rv.collect(DAY, bootstrap_days=0, only=["ideas"])
        self.assertEqual(ev["ideas"]["quoted"], {"off": True})


class FlagsTests(Base):
    """Jack 2026-11-29: "these should be flagged, fix the root issue of why they
    werent flagged" -- the 11/28 review left out the 02:08Z test that deleted
    the live wave list and UNWIND_ONLY_WAVES, and 37 files of uncommitted live
    code, though its own pack held both. Now they are found by rule."""

    @staticmethod
    def lines():
        t = lambda hh, mm: _ts(DAY, hh, mm)   # noqa: E731
        return [(t(21, 4), "[IMM] post-vote dead books: 7804 market(s) in 1500 event(s) listed (0 changed)"),
                (t(21, 8), "[IMM] WAVES UNWIND ONLY OFF: the listed wave markets quote both sides again"),
                (t(21, 8), "[IMM] post-vote dead books: 24 market(s) in 0 event(s) listed (7780 changed)"),
                (t(21, 33), "[IMM] WAVES UNWIND ONLY ON (C:\\x\\UNWIND_ONLY_WAVES): every listed wave market"),
                (t(22, 14), "[IMM] post-vote dead books: 7804 market(s) in 1500 event(s) listed (7780 changed)")]

    def test_the_0208_incident_is_flagged_by_rule(self):
        fl = rv.switch_flags(DAY, self.lines(), starts=[])
        self.assertEqual(len(fl), 1)
        self.assertEqual((fl[0]["severity"], fl[0]["fingerprint"]),
                         ("P1", "incident:switch-waves-unwind-only-2026-11-24"))
        self.assertIn("went OFF at 21:08 ET and back ON 25 min later", fl[0]["title"])
        lf = rv.list_flags(DAY, self.lines())
        self.assertEqual(len(lf), 1)
        self.assertEqual((lf[0]["severity"], lf[0]["fingerprint"]), ("P1", "incident:wave-list-collapse-2026-11-24"))
        self.assertIn("fell from 7,804 to 24 markets at 21:08 ET; back to 7,804 at 22:14 ET (66 min later)",
                      lf[0]["title"])

    def test_what_is_not_an_incident(self):
        # a bot start reads a switch that was already there: ON, not a flip
        self.assertEqual(rv.switch_flags(DAY, [(_ts(DAY, 9, 1), "[IMM] WAVES UNWIND ONLY ON (x): every")],
                                         starts=[_ts(DAY, 9, 0)]), [])
        # one change with no flip back: a P2 line for the review to explain
        one = rv.switch_flags(DAY, [(_ts(DAY, 9, 1), "[IMM] UNWIND ONLY OFF: both sides quote again")], starts=[])
        self.assertEqual(one[0]["severity"], "P2")
        # a small list shrinking is nothing; a big one that stays down is P2 (a wave may have ended)
        self.assertEqual(rv.list_flags(DAY, [(_ts(DAY, 9), "post-vote dead books: 150 market(s) in 3 event(s)"),
                                             (_ts(DAY, 10), "post-vote dead books: 10 market(s) in 1 event(s)")]), [])
        lf = rv.list_flags(DAY, [(_ts(DAY, 9), "post-vote dead books: 900 market(s) in 3 event(s)"),
                                 (_ts(DAY, 10), "post-vote dead books: 300 market(s) in 1 event(s)")])
        self.assertEqual(lf[0]["severity"], "P2")
        self.assertIn("still 300", lf[0]["title"])

    def test_halt_file(self):
        hf = rv.halt_flags(DAY, [(_ts(DAY, 9, m), "[IMM] HALT file present (x); cancelled 0; idle") for m in range(3)])
        self.assertEqual((hf[0]["severity"], hf[0]["fingerprint"]), ("P1", "incident:halt-file-2026-11-24"))
        self.assertIn("(3 cycles)", hf[0]["title"])
        self.assertEqual(rv.halt_flags(DAY, []), [])

    def test_fixture_rows_in_a_live_sink(self):
        u = rv.utc_dates(DAY)[-1]
        self.jsonl(f"marks_{u}.jsonl", [{"ts": "x", "ticker": "KXGOOD-99DEC31-A", "pos": 1},
                                        {"ts": "x", "ticker": "KXHIGHNY-26NOV29-B99", "pos": 1},
                                        {"ts": "x", "ticker": "KXRT-99X", "pnl": -99.5}])
        hits = rv.fixture_rows(DAY)
        self.assertEqual(hits, {f"marks_{u}.jsonl": {"KXGOOD-99DEC31-A": 1}})
        ff = rv.fixture_flags(DAY, hits)
        self.assertEqual((ff[0]["severity"], ff[0]["fingerprint"]), ("P1", "incident:test-rows-in-live-sinks-2026-11-24"))
        self.assertEqual(rv.fixture_flags(DAY, {}), [])

    def test_an_incident_note(self):
        notes = [{"file": "a.md", "name": "a", "at": "11-24 21:36", "description": "a test deleted the live wave list"},
                 {"file": "b.md", "name": "b", "at": "11-24 10:00", "description": "monthly rain asks one-way"}]
        self.assertEqual([f["fingerprint"] for f in rv.memory_incident_flags(DAY, notes)], ["incident:note-a"])

    def test_uncommitted_code_is_reported_whatever_its_age(self):
        for name, text in (("incentive_mm.py", "import helper_mod\nimport os\n"), ("helper_mod.py", "x = 1\n"),
                           ("tool.py", "import newmod\n"), ("test_tool.py", "import newmod\nimport tool\n"),
                           ("newmod.py", ""), ("notes.csv", "a,b\n")):
            with open(os.path.join(self.root, name), "w") as fh:
                fh.write(text)
        dirty = [("M", "incentive_mm.py", 0.5), ("M", "helper_mod.py", 30.0), ("M", "tool.py", 2.0),
                 ("M", "test_tool.py", 1.0), ("M", "notes.csv", 50.0)]
        uc = rv.uncommitted_code(dirty, ["newmod.py", "scratch.txt"], {"incentive_mm.py": (80, 10)})
        self.assertEqual(uc["by_kind"], {"bot": 2, "code": 1, "test": 1})          # the .csv is not code
        self.assertEqual([r["path"] for r in uc["bot"]], ["incentive_mm.py", "helper_mod.py"])
        self.assertEqual(uc["bot_oldest_h"], 30.0)
        self.assertEqual([(x["path"], x["imported_by"]) for x in uc["untracked_imported"]], [("newmod.py", 2)])
        cf = rv.code_flags({"uncommitted_code": uc})
        self.assertEqual((cf[0]["fingerprint"], cf[0]["severity"]), ("ops:uncommitted-live-code", "P1"))
        self.assertIn("4 code files are uncommitted (2 in the bot, 1 other scripts, 1 tests; 90 lines)", cf[0]["title"])
        # a fresh edit in the bot is still reported: P2, its commit left to the session at work
        fresh = rv.uncommitted_code([("M", "incentive_mm.py", 0.5)], [], {})
        self.assertEqual(rv.code_flags({"uncommitted_code": fresh})[0]["severity"], "P2")
        self.assertEqual(rv.code_flags({"uncommitted_code": rv.uncommitted_code([], [], {})}), [])

    def test_section_0_and_the_email_card(self):
        flags = rv.switch_flags(DAY, self.lines(), []) + rv.list_flags(DAY, self.lines())
        ev = {"day": DAY.isoformat(), "flags": {"flags": flags, "uncommitted": {}}}
        L = []
        rv._ev_flags(ev, L.append)
        md = "\n".join(L)
        self.assertIn("## 0. Flags the review must raise", md)
        self.assertIn("`incident:switch-waves-unwind-only-2026-11-24`", md)
        ctx = {"ev": ev, "day": DAY, "decisions": [],
               "rows": [{"fp": rv._slug("incident:switch-waves-unwind-only-2026-11-24"), "id": "R-261124-01"}]}
        html = sr.render_flags(ctx)
        self.assertIn("R-261124-01", html)
        self.assertIn("NOT RAISED by the review", html)          # the list collapse: no finding under it
        self.assertIn("1 of 2 not raised today", html)
        self.assertIn("1 flag not raised", sr.subject_for(ctx))
        self.assertIn(("2 incident(s) flagged", "red"), sr.health_checks(ev))
        self.assertIn("(the analysis did not run)", sr.render_flags(ctx, fallback=True))
        self.assertIn("NOT RAISED by the review", "\n".join(sr.flag_text(ctx)))
        self.assertEqual(sr.render_flags({"ev": {"flags": {"flags": []}}, "rows": []}), "")
        self.assertIn(("No incidents flagged", "green"), sr.health_checks({"flags": {"flags": []}}))

    def test_collect_finds_them_in_the_bot_log(self):
        z = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")   # noqa: E731
        self.write(f"incentive-mm-{DAY.isoformat()}.log", "".join(f"{z(t)} {m}\n" for t, m in self.lines()))
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["system", "flags"])
        fps = [f["fingerprint"] for f in ev["flags"]["flags"]]
        self.assertIn("incident:switch-waves-unwind-only-2026-11-24", fps)
        self.assertIn("incident:wave-list-collapse-2026-11-24", fps)
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertLess(md.index("## 0. Flags"), md.index("## 6."))
        with mock.patch.dict(os.environ, {"IMM_REVIEW_FLAGS": "0"}), \
                mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            self.assertNotIn("flags", rv.collect(DAY, bootstrap_days=0, only=["system", "flags"]))


def _z(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class RiskDaemonTests(Base):
    """Section 6e: the risk daemon's shadow day (risk_daemon.py, north star R2; Jack 2026-12-09:
    "Yes" to this readout). It warns only (Jack 2026-12-11) and sends nothing in shadow; the review
    keeps its record, asks for a verdict on each would-be TRIP email, and raises what it cannot
    report itself."""

    def risk_lines(self, name, rows):
        d = os.path.join(rv.RUN_LOGS, "risk")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name), "a", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")

    @staticmethod
    def limits(**over):
        lim = {"1_account_drop": {"warn": 2000.0, "trip": 3000.0, "value": -500.0, "state": "ok"},
               "2_resting_ratio": {"warn": 16.0, "trip": 20.0, "value": 14.0, "state": "ok"},
               "3_fill_burst_5m": {"warn": 10000.0, "trip": 30000.0, "value": 100.0, "state": "ok"},
               "4_dead_bot": {"warn": None, "trip": 600.0, "value": 20.0, "state": "ok"},
               "5_name_bids": {"warn": 100000.0, "trip": 125000.0, "value": 70000.0, "key": "PBUT", "state": "ok"},
               "6_event_resting": {"warn": 75000.0, "trip": 100000.0, "value": 36000.0, "key": "KXBTCX",
                                   "state": "ok"},
               "7_group_stress": {"warn": 1500.0, "trip": 2000.0, "value": 1715.0, "key": "rain:2026-12",
                                  "state": "warn"},
               "8_venue": {"value": "trading", "state": "ok"}}
        for k, v in over.items():
            lim[k] = {**lim[k], **v}
        return lim

    def shadow_day(self):
        """Every 5 min from 18:00 ET (the go-live) to 23:55 ET; none 20:05-20:25 (a 30-min gap);
        a WARN email for rain at 18:00 and for the account at 19:00; event KXBTCX over its trip
        at 21:00 and 21:05 (confirmed: one TRIP email); a failed read at 22:00; no key
        23:00-23:10."""
        out = []
        t, end = _ts(DAY, 18, 0), rv.et_bounds(DAY)[1]
        act = "TRIP email: event KXBTCX's resting orders over the trip line"
        while t < end:
            hm = datetime.fromtimestamp(t, rv.ET).strftime("%H:%M")
            t0, t = t, t + 300
            if "20:05" <= hm <= "20:25":
                continue
            r = {"t": t0, "et": hm, "mode": "shadow", "key": "ok",
                 "limits": self.limits(), "would": [], "rss_mb": 60.0, "read_s": 4.0}
            if hm == "18:00":
                r["would"] = ["7_group_stress: WARN email (rain:2026-12)"]
            if hm == "19:00":
                r["limits"] = self.limits(**{"1_account_drop": {"value": 2500.0, "state": "warn"}})
                r["would"] = ["1_account_drop: WARN email (*)"]
            if hm in ("21:00", "21:05"):
                r["limits"] = self.limits(**{"6_event_resting": {"value": 120000.0, "state":
                                                                 "trip_pending" if hm == "21:00" else "trip"}})
            if hm == "21:05":
                r["would"] = [f"6_event_resting: {act}"]
            if hm == "22:00":
                r = {"t": t0, "et": hm, "mode": "shadow", "key": "ok", "error": "OSError: disk", "limits": {},
                     "would": []}
            if hm in ("23:00", "23:05", "23:10"):
                r["key"] = "no_key"
                for n in ("1_account_drop", "2_resting_ratio", "8_venue"):
                    r["limits"][n] = {"state": "no_key", "value": None}
            if hm == "23:55":
                r["rss_mb"] = 80.0
            out.append(r)
        return out

    def test_a_day_with_the_emails_live_says_what_was_sent_failed_and_off(self):
        """12/11: the emails go out (mode "warn"); the day's lines carry "email"."""
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600
        rows = []
        for i, hm in enumerate(("18:00", "18:05", "18:10", "18:15", "18:20")):
            t0 = _ts(DAY, 18, 5 * i)
            r = {"t": t0, "et": hm, "mode": "shadow" if i == 0 else "warn", "key": "ok",
                 "limits": self.limits(), "would": [], "rss_mb": 60.0, "read_s": 4.0}
            if i == 1:
                r["would"] = ["7_group_stress: WARN email (rain:2026-12)"]
                r["email"] = {"subject": "RISK DAEMON WARN: 7. Group stress: 1.14x its $1,500 cap", "items": 1,
                              "retried": 0, "sent": False, "rc": 1, "why": "SMTP down", "queued": 1}
            if i == 2:
                r["email"] = {"subject": "RISK DAEMON WARN: 7. Group stress: 1.14x its $1,500 cap", "items": 1,
                              "retried": 1, "sent": True}
            if i == 3:
                r["limits"] = self.limits(**{"6_event_resting": {"value": 120000.0, "state": "trip"}})
                r["would"] = ["6_event_resting: TRIP email: event KXBTCX's resting orders over the trip line"]
                r["email"] = {"subject": "RISK DAEMON TRIP: 6. Resting per event: KXBTCX $120,000", "items": 1,
                              "retried": 0, "sent": True}
            if i == 4:
                r["email"] = {"off": "run-logs/risk/DISABLE", "items": 1}
            rows.append(r)
        rows.append({"t": now - 120, "mode": "warn", "key": "ok", "limits": self.limits(), "would": []})
        self.risk_lines(f"shadow_{DAY.isoformat()}.jsonl", rows[:-1])
        self.risk_lines(f"shadow_{(DAY + timedelta(days=1)).isoformat()}.jsonl", rows[-1:])
        rd = rv.sec_risk_daemon(DAY, now=now)
        self.assertEqual(rd["live_from"], _ts(DAY, 18, 5))
        self.assertEqual({k: rd["emails"][k] for k in ("sent", "sent_items", "failed", "off", "why", "off_why")},
                         {"sent": 2, "sent_items": 2, "failed": 1, "off": 1, "why": {"SMTP down": 1},
                          "off_why": {"run-logs/risk/DISABLE": 1}})
        fl = {f["fingerprint"]: f for f in rv.risk_daemon_flags(DAY, rd, {})}
        w = fl["incident:risk-daemon-would-act-2026-11-24"]
        self.assertIn("The risk daemon sent 1 TRIP warning email(s) on the day (6_event_resting)", w["title"])
        self.assertIn("It never cancels or halts: warnings only (Jack 12/11). For each TRIP decide: a real risk",
                      w["detail"])
        f = fl["ops:risk-daemon-email-failed-2026-11-24"]
        self.assertEqual((f["severity"], f["title"]),
                         ("P2", "The risk daemon could not send its warning email on 1 read(s)"))
        L = []
        rv._ev_risk_daemon({"risk_daemon": rd}, L.append)
        md = "\n".join(L)
        for s_ in ("## 6e. Risk daemon (risk_daemon.py, task \"KL risk-daemon\": WARNING EMAILS, every 5 min)",
                   "live from 11-24 18:05 ET",
                   "Emails in the day: 2 sent (2 item(s)), 1 failed (SMTP down x1), 1 off "
                   "(run-logs/risk/DISABLE x1).",
                   "- sent 18:15 ET: RISK DAEMON TRIP: 6. Resting per event: KXBTCX $120,000",
                   "**TRIP emails sent (1):**", "WARN emails sent: 1"):
            self.assertIn(s_, md)
        self.assertNotIn("In shadow it sends nothing", md)

    def test_not_live(self):
        rd = rv.sec_risk_daemon(DAY)
        self.assertEqual(rd, {"live": False})
        self.assertEqual(rv.risk_daemon_flags(DAY, rd, {"count": 3}), [])
        L = []
        rv._ev_risk_daemon({"risk_daemon": rd}, L.append)
        self.assertIn("Not live", "\n".join(L))
        L = []
        rv._ev_risk_daemon({"risk_daemon": {"error": "KeyError: 'x'"}}, L.append)
        self.assertIn("- ERROR: KeyError: 'x'", "\n".join(L))

    def test_the_shadow_day_its_trip_emails_and_blind_reads(self):
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600                          # the 04:30 ET review
        self.risk_lines(f"shadow_{DAY.isoformat()}.jsonl", self.shadow_day())
        nxt = (DAY + timedelta(days=1)).isoformat()
        self.risk_lines(f"shadow_{nxt}.jsonl", [{"t": now - 120, "mode": "shadow", "key": "ok",
                                                 "limits": self.limits(), "would": [], "held": []}])
        rd = rv.sec_risk_daemon(DAY, now=now)
        self.assertEqual((rd["live"], rd["since"], rd["from"], rd["to"]), (True, _ts(DAY, 18), _ts(DAY, 18), e))
        self.assertEqual((rd["reads"], rd["expected"], rd["failed"]), (67, 72, 1))
        self.assertEqual(rd["failed_kinds"], {"OSError": 1})
        self.assertEqual(rd["key_reads"], {"ok": 64, "no_key": 3})
        self.assertEqual([(g["from"], g["to"], g["min"]) for g in rd["gaps"]],
                         [(round(_ts(DAY, 20, 0)), round(_ts(DAY, 20, 30)), 30.0)])
        self.assertNotIn("ack", rd)
        lim = {x["name"]: x for x in rd["limits"]}
        self.assertEqual(list(lim)[0], "1_account_drop")
        self.assertEqual((lim["1_account_drop"]["max"], lim["1_account_drop"]["max_at"]), (2500.0, _ts(DAY, 19)))
        self.assertEqual(lim["1_account_drop"]["states"], {"ok": 62, "warn": 1, "no_key": 3})
        self.assertEqual((lim["6_event_resting"]["max"], lim["6_event_resting"]["max_key"]), (120000.0, "KXBTCX"))
        self.assertEqual(lim["6_event_resting"]["states"], {"ok": 64, "trip_pending": 1, "trip": 1})
        self.assertEqual(lim["7_group_stress"]["over_keys"], ["rain:2026-12"])
        # one TRIP email; nothing held (warnings only)
        self.assertEqual([(x["limit"], x["what"], x["first"], x["reads"]) for x in rd["actions"]],
                         [("6_event_resting", "TRIP email: event KXBTCX's resting orders over the trip line",
                           _ts(DAY, 21, 5), 1)])
        self.assertFalse({"holds", "held_hours", "held_cost_modelled", "releases"} & set(rd))
        self.assertEqual([x["limit"] for x in rd["warn_emails"]], ["7_group_stress", "1_account_drop"])
        self.assertEqual((rd["last_read_ago_min"], rd["key_now"], rd["blind_now"]), (2.0, "ok", []))
        self.assertEqual(rd["rss_max_mb"], 80.0)

        fl = {f["fingerprint"]: f for f in rv.risk_daemon_flags(DAY, rd, {})}
        self.assertEqual(sorted(fl), ["incident:risk-daemon-would-act-2026-11-24",
                                      "ops:risk-daemon-blind-2026-11-24"])      # reading now: not stopped
        w = fl["incident:risk-daemon-would-act-2026-11-24"]
        self.assertEqual(w["severity"], "P1")
        self.assertIn("would have sent 1 TRIP warning(s) on the day (6_event_resting)", w["title"])
        self.assertIn("it never cancels or halts: warnings only (Jack 12/11)", w["detail"])
        self.assertNotIn("held", w["detail"])
        b = fl["ops:risk-daemon-blind-2026-11-24"]
        self.assertEqual(b["severity"], "P2")
        self.assertIn("3 read(s) without its own key (no_key x3)", b["title"])
        self.assertIn("30 min in 1 gap(s) over 15 min", b["title"])

        L = []
        rv._ev_risk_daemon({"risk_daemon": rd}, L.append)
        md = "\n".join(L)
        for s in ("## 6e. Risk daemon",
                  "Reads in the day: 67 of ~72 expected (11-24 18:00 -> 11-25 00:00 ET); on its own key 64 "
                  "(no_key 3); failed 1 (OSError x1); longest gap 30.0 min; peak RAM 80.0 MB.",
                  "| 1. Account drop since the 5am-CT roll | down $2,000 | down $3,000 | down $2,500 (19:00) | "
                  "62 / 1 / 0, no_key 3 |",
                  "| 6. Resting per event | $75,000 | $100,000 | $120,000 (KXBTCX, 21:00) | 64 / 0 / 2 |",
                  "| 7. Group stress | $1,500 | $2,000 | $1,715 (rain:2026-12, 18:00) | 0 / 66 / 0 |",
                  "| 8. Venue | - | alert | n/a | 63 / 0 / 0, no_key 3 |\n\n**TRIP emails",
                  "WARN emails it would have sent: 2 (7_group_stress 18:00: rain:2026-12; 1_account_drop 19:00: *)",
                  "Warnings only (Jack 12/11): it never cancels or halts.",
                  "**TRIP emails it would have sent (1):**",
                  "- 6_event_resting: TRIP email: event KXBTCX's resting orders over the trip line (first 11-24 "
                  "21:05 ET, 1 read(s))",
                  "WARN emails it would have sent: 2",
                  "last read 2 min ago, key ok."):
            self.assertIn(s, md)

    def test_limit_6_reads_the_ladder_series_at_their_own_line(self):
        """risk_daemon 4663802: an event of the 15 raised-cap ladder series is judged at its
        series' line, and top_general leaves it out. The review shows that worst event too."""
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600
        def lim(fx):
            out = self.limits()
            out["6_event_resting"] = {"warn": 75000.0, "trip": 100000.0, "value": 146000.0, "key": "KXFRENCHPRES-27",
                                      "by_key": {"KXFRENCHPRES-27": [200000.0, 250000.0]},
                                      "by_series": {"series": ["KXEURUSDEVENT"], "lines": [[200000.0, 250000.0]]},
                                      "top_general": [["KXBTCY", 36000.0]],
                                      "top_by_key": [["KXFRENCHPRES-27", 146000.0]],
                                      "top_by_series": [["KXEURUSDEVENT-27JAN270930", fx]], "state": "ok"}
            return out
        rows = [{"t": _ts(DAY, 22, 45) + 300 * i, "mode": "warn", "key": "ok", "limits": lim(110000.0 + 1000 * i),
                 "would": [], "held": []} for i in range(9)]
        self.risk_lines(f"shadow_{DAY.isoformat()}.jsonl", rows)
        self.risk_lines(f"shadow_{(DAY + timedelta(days=1)).isoformat()}.jsonl",
                        [{"t": now - 60, "mode": "warn", "key": "ok", "limits": lim(1.0), "would": []}])
        rd = rv.sec_risk_daemon(DAY, now=now)
        lim6 = {x["name"]: x for x in rd["limits"] if x["limit"] == "6_event_resting"}
        self.assertEqual(sorted(lim6), ["6_event_resting", "6_event_resting:KXFRENCHPRES-27",
                                        "6_event_resting:the raised-cap ladder series"])
        ld = lim6["6_event_resting:the raised-cap ladder series"]
        self.assertEqual((ld["max"], ld["max_key"], ld["warn"], ld["trip"]),
                         (118000.0, "KXEURUSDEVENT-27JAN270930", 200000.0, 250000.0))
        self.assertEqual(lim6["6_event_resting"]["max"], 36000.0)          # the general line: every other event

    def test_limit_6_per_its_own_lines_limit_7_per_cap_and_the_start_at_the_first_keyed_read(self):
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600
        def lim(fr, gen, x):
            out = self.limits()
            out["6_event_resting"] = {"warn": 75000.0, "trip": 100000.0, "value": fr, "key": "KXFRENCHPRES-27",
                                      "by_key": {"KXFRENCHPRES-27": [200000.0, 250000.0]},
                                      "top_general": [["KXBTCY", gen], ["KXBTCZ", 1000.0]],
                                      "top_by_key": [["KXFRENCHPRES-27", fr]], "state": "ok"}
            out["7_group_stress"] = {"warn_x_cap": 1.5, "trip_x_cap": 2.0, "value": 1000.0 * x, "key": "rain:2026-12",
                                     "cap": 1000.0, "x_cap": x, "state": "warn" if x >= 1.5 else "ok"}
            return out
        rows = [{"t": _ts(DAY, 19, 51), "mode": "shadow", "key": "none", "limits": lim(140000.0, 30000.0, 1.6),
                 "would": [], "held": []}]                                   # the dry run before the key
        rows += [{"t": _ts(DAY, 22, 45) + 300 * i, "mode": "shadow", "key": "ok",
                  "limits": lim(146000.0 + i, 36000.0 - i, 1.72 if i == 3 else 1.7), "would": [], "held": []}
                 for i in range(15)]                                         # 22:45 .. 23:55
        self.risk_lines(f"shadow_{DAY.isoformat()}.jsonl", rows)
        self.risk_lines(f"shadow_{(DAY + timedelta(days=1)).isoformat()}.jsonl",
                        [{"t": now - 60, "mode": "shadow", "key": "ok", "limits": lim(1.0, 1.0, 1.0), "would": []}])
        rd = rv.sec_risk_daemon(DAY, now=now)
        self.assertEqual((rd["since"], rd["reads"], rd["expected"], rd["key_reads"], rd["gaps"]),
                         (_ts(DAY, 22, 45), 15, 15, {"ok": 15}, []))
        lim6 = {x["name"]: x for x in rd["limits"] if x["limit"] == "6_event_resting"}
        self.assertEqual(sorted(lim6), ["6_event_resting", "6_event_resting:KXFRENCHPRES-27"])
        g, fr = lim6["6_event_resting"], lim6["6_event_resting:KXFRENCHPRES-27"]
        self.assertEqual((g["max"], g["max_key"], g["trip"], g["of_trip"]), (36000.0, "KXBTCY", 100000.0, 0.36))
        self.assertEqual((fr["max"], fr["warn"], fr["trip"], fr["states"]), (146014.0, 200000.0, 250000.0, {}))
        l7 = next(x for x in rd["limits"] if x["limit"] == "7_group_stress")
        self.assertEqual((l7["max"], l7["max_usd"], l7["warn"], l7["trip"]), (1.72, 1720.0, 1.5, 2.0))
        L = []
        rv._ev_risk_daemon({"risk_daemon": rd}, L.append)
        md = "\n".join(L)
        for s in ("| 6. Resting per event: every other event | $75,000 | $100,000 | $36,000 (KXBTCY, 22:45) | 15 / 0 / 0 |",
                  "| 6. Resting per event: KXFRENCHPRES-27 (its own lines) | $200,000 | $250,000 | $146,014 (23:55) | (above) |",
                  "| 7. Group stress | 1.50x cap | 2.00x cap | 1.72x cap ($1,720 loss, rain:2026-12, 23:00) | 0 / 15 / 0 |"):
            self.assertIn(s, md)
        self.assertEqual(rv.risk_daemon_flags(DAY, rd, {}), [])          # a clean day raises nothing

    def test_a_stopped_daemon_is_p1_and_a_quiet_day_is_not_flagged(self):
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600
        rows = [{"t": _ts(DAY, 23, 0), "mode": "shadow", "key": "ok", "limits": self.limits(), "would": [],
                 "held": []}]
        self.risk_lines(f"shadow_{DAY.isoformat()}.jsonl", rows)
        rd = rv.sec_risk_daemon(DAY, now=now)
        self.assertEqual(rd["actions"], [])
        os.makedirs(rv.REVIEW_DIR, exist_ok=True)
        with open(os.path.join(rv.REVIEW_DIR, "task_state.json"), "w", encoding="utf-8") as fh:
            json.dump({rv.RISK_DAEMON_TASK: {"s": "Disabled"}}, fh)
        fl = {f["fingerprint"]: f for f in rv.risk_daemon_flags(DAY, rd, {"count": 1})}
        # stopped after 23:00: the hour to midnight is also a gap in the day's record
        self.assertEqual(sorted(fl), ["ops:risk-daemon-blind-2026-11-24", "ops:risk-daemon-stopped"])
        self.assertIn("60 min in 1 gap(s) over 15 min", fl["ops:risk-daemon-blind-2026-11-24"]["title"])
        st = fl["ops:risk-daemon-stopped"]
        self.assertEqual(st["severity"], "P1")
        self.assertIn('the task "KL risk-daemon" is disabled', st["title"])
        self.assertIn("its last read was 330 min before this pack", st["title"])
        L = []
        rv._ev_risk_daemon({"risk_daemon": rd}, L.append)
        self.assertIn("**TRIP emails:** none", "\n".join(L))
        self.assertIn(("6e. Risk daemon (warnings)", rv._ev_risk_daemon), rv.EV_SECTIONS)

class PayoutFloorTests(Base):
    """Section 6f: the payout-floor watch (payout_floor_watch.py; Jack 2026-12-10: Kalshi's $1.00
    liquidity payout minimum goes to $0.01, date unknown). A signal or the switch is P1 every day
    until the plan has run; a stopped or blind watch is P2; a retired one raises nothing."""

    NOW = datetime(2026, 12, 11, 9, 30, tzinfo=timezone.utc).timestamp()

    def write_status(self, **kw):
        st = {"status": "watching", "since": None, "updated": "2026-12-11T09:20:00Z", "ledger_through": "2026-12-06",
              "ledger_stale": False, "findings": [], "blind_checks": [], "last_errors": {},
              "plan": "moat/payout_floor_switch.md", "task": rv.PAYOUT_FLOOR_TASK}
        st.update(kw)
        os.makedirs(rv.STATUS_DIR, exist_ok=True)
        with open(os.path.join(rv.STATUS_DIR, "payout_floor_status.json"), "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        return rv.sec_payout_floor(DAY, now=self.NOW)

    def task_state(self, state="Ready"):
        os.makedirs(rv.REVIEW_DIR, exist_ok=True)
        with open(os.path.join(rv.REVIEW_DIR, "task_state.json"), "w", encoding="utf-8") as fh:
            json.dump({rv.PAYOUT_FLOOR_TASK: {"s": state}} if state else {"KL other": {"s": "Ready"}}, fh)
        return {"count": 1}

    def test_watching_raises_nothing(self):
        pf = self.write_status()
        self.assertEqual((pf["live"], pf["status"], pf["age_h"]), (True, "watching", 0.2))
        self.assertEqual(rv.payout_floor_flags(DAY, pf, self.task_state()), [])
        L = []
        rv._ev_payout_floor({"payout_floor": pf}, L.append)
        md = "\n".join(L)
        self.assertIn("Status **watching**; last run 2026-12-11T09:20:00Z (0.2 h before this pack); "
                      "rewards ledger through 2026-12-06.", md)
        self.assertIn(("6f. Payout-floor watch", rv._ev_payout_floor), rv.EV_SECTIONS)

    def test_signal_and_confirmed_are_p1(self):
        f = {"key": "changelog:dec20", "check": "changelog", "level": "signal",
             "title": "changelog Wed, 16 Dec 2026: Liquidity incentive payouts under $1.00",
             "first_seen": "2026-12-16T14:20:02Z"}
        pf = self.write_status(status="signal", since=f["first_seen"], findings=[f])
        fl = rv.payout_floor_flags(DAY, pf, self.task_state())
        self.assertEqual([(x["fingerprint"], x["severity"]) for x in fl], [("strategy:payout-floor-signal", "P1")])
        self.assertIn("set the switch's date", fl[0]["title"])
        self.assertIn("changelog: changelog Wed, 16 Dec 2026", fl[0]["evidence"][0])
        c = dict(f, key="credits:under-floor", check="credits", level="confirmed",
                 title="2 liquidity credit(s) under $1.00 on the ledger, the first on 2026-12-20")
        pf = self.write_status(status="confirmed", since="2026-12-21T14:20:02Z", findings=[f, c])
        fl = rv.payout_floor_flags(DAY, pf, self.task_state())
        self.assertEqual([x["fingerprint"] for x in fl], ["strategy:payout-floor-confirmed"])
        self.assertIn("run the payout-floor switch plan", fl[0]["title"])
        self.assertIn("moat/payout_floor_switch.md", fl[0]["detail"])

    def test_stopped_or_blind_watch_is_p2(self):
        pf = self.write_status(updated="2026-12-08T09:20:00Z", blind_checks=["spec"],
                         last_errors={"spec": "HTTPError: 429"})
        fl = rv.payout_floor_flags(DAY, pf, self.task_state("Disabled"))
        self.assertEqual([(x["fingerprint"], x["severity"]) for x in fl], [("ops:payout-floor-watch", "P2")])
        self.assertIn('the task "KL payout-floor watch" is disabled; its last run was 72 h before this pack; '
                      "blind check(s): spec", fl[0]["title"])
        self.assertEqual(fl[0]["evidence"], ["spec: HTTPError: 429"])
        os.remove(os.path.join(rv.STATUS_DIR, "payout_floor_status.json"))
        pf = rv.sec_payout_floor(DAY, now=self.NOW)
        self.assertEqual(pf, {"live": False})
        self.assertEqual(rv.payout_floor_flags(DAY, pf, self.task_state(None)), [])   # never run: as 6e
        pf = self.write_status()
        fl = rv.payout_floor_flags(DAY, pf, self.task_state(None))
        self.assertEqual(fl[0]["title"], 'The payout-floor watch is not watching: the task "KL payout-floor watch" '
                                         "is missing")

    def test_retired_raises_nothing(self):
        pf = self.write_status(status="retired", updated="2026-11-01T00:00:00Z")
        self.assertEqual(rv.payout_floor_flags(DAY, pf, self.task_state(None)), [])


class LimitsAuditTests(Base):
    """Section 6b: the independent limits audit (imm_limits_audit.py, every 5 min; Jack
    2026-12-06: "Yes, add it"). It emails its own breaches and blind spells; the review
    keeps the record and raises the one failure the audit cannot report: that it stopped."""

    K1, K2 = "past_stop|KXA-1|bid", "cheap_book|KXB-2|ask"

    def audit_rows(self, rows, state=None):
        by_day = defaultdict(list)
        for r in rows:
            by_day[r["ts"][:10]].append(r)
        for u, rs in by_day.items():
            self.jsonl(f"limits_audit/audit_{u}.jsonl", rs)
        if state is not None:
            self.write("limits_audit/state.json", json.dumps(state))

    def pruned_today(self, now, **kw):
        pl = {"day": datetime.fromtimestamp(now, timezone.utc).date().isoformat(), "keep_days": 60,
              "deleted": [], "bytes": 0, "errors": []}
        pl.update(kw)
        self.write("limits_audit/prune_last.json", json.dumps(pl))

    def day_rows(self):
        """Every 5 min from 18:00 ET (the go-live) to 23:55 ET; none in 20:05-20:35 (a 40-min
        gap); a deadline failure that sent the blind alert and a truncated read that still
        saw K1; K1 confirmed at 21:05 (emailed); K2 confirmed at 22:00, its email failed,
        so confirmed again at 22:05 and sent."""
        out = []
        t, end = _ts(DAY, 18, 0), rv.et_bounds(DAY)[1]
        while t < end:
            hm = datetime.fromtimestamp(t, rv.ET).strftime("%H:%M")
            t0, t = t, t + 300
            if "20:05" <= hm <= "20:35":
                continue
            r = {"ts": _z(t0), "ok": True, "err": None, "breaches": 0, "by_rule": {}, "findings": [],
                 "warn_count": 1, "warns": [{"ticker": "KXC-3", "side": "ask", "rule": "held_over_cap",
                                             "detail": "held short 375 past the entry's cap 250"}],
                 "unwind_full": {"c": 50.0, "how": "default"}}
            if hm == "19:00":
                r.update(ok=False, err="read: TimeoutError: run deadline: 150 s passed before GET /portfolio/orders",
                         fail_streak=6, blind_alert_rc=0)
                for k in ("breaches", "by_rule", "findings", "warn_count", "warns"):
                    r.pop(k)
            if hm in ("21:00", "21:05", "21:10"):
                r.update(breaches=1, by_rule={"past_stop": 1},
                         findings=[{"key": self.K1, "rule": "past_stop", "detail": "bid 40 rests past the stop"}])
            if hm == "21:10":
                r.update(ok=False, truncated=True, err="read truncated: past the page cap, part of the book unchecked")
            if hm == "21:05":
                r.update(new_confirmed=[self.K1], alert_rc=0)
            if hm in ("22:00", "22:05"):
                r.update(breaches=1, by_rule={"cheap_book": 1},
                         findings=[{"key": self.K2, "rule": "cheap_book", "detail": "ask 3 under the floor"}],
                         new_confirmed=[self.K2], alert_rc=1 if hm == "22:00" else 0)
            if hm == "22:05":   # R-261211-07: the size the bot placed under, the list's write
                r["findings"][0].update(cap=1000.0, post=1500.0, written="2026-11-25T03:01:19Z",
                                        bot_size=1500, bot_size_from="before the write")
            if hm == "23:00":
                r["warn_count"] = 4
            out.append(r)
        return out

    def test_not_live(self):
        la = rv.sec_limits_audit(DAY)
        self.assertEqual(la, {"live": False})
        self.assertEqual(rv.limits_audit_flags(DAY, la, {"count": 3}), [])
        L = []
        rv._ev_limits_audit({"limits_audit": la}, L.append)
        self.assertIn("Not live", "\n".join(L))
        L = []
        rv._ev_limits_audit({"limits_audit": {"error": "KeyError: 'x'"}}, L.append)
        self.assertIn("- ERROR: KeyError: 'x'", "\n".join(L))
        self.assertEqual(rv.limits_audit_flags(DAY, {"error": "x"}, {}), [])

    def test_the_day_counts_gaps_breaches_and_now(self):
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600                          # the 04:30 ET review
        self.audit_rows(self.day_rows(), {"last_run": _z(now - 120), "last_ok": _z(now - 120), "fail_streak": 0,
                                          "open": {}})
        self.pruned_today(now)
        la = rv.sec_limits_audit(DAY, now=now)
        self.assertEqual((la["live"], la["since"], la["from"], la["to"]), (True, _ts(DAY, 18), _ts(DAY, 18), e))
        self.assertEqual((la["runs"], la["expected"], la["ok"], la["failed"]), (65, 72, 63, 2))
        self.assertEqual(la["failed_kinds"], {"read: TimeoutError": 1, "read truncated": 1})
        self.assertEqual([(g["from"], g["to"], g["min"]) for g in la["gaps"]],
                         [(round(_ts(DAY, 20, 0)), round(_ts(DAY, 20, 40)), 40.0)])
        self.assertEqual(la["longest_gap_min"], 40.0)
        # K1 on 3 runs (the truncated read's findings count), K2 on 2
        self.assertEqual((la["breach_keys"], la["breach_runs"]), (2, 5))
        self.assertEqual(la["by_rule"], {"past_stop": 3, "cheap_book": 2})
        self.assertEqual([(b["key"], b["runs"]) for b in la["breaches"]], [(self.K1, 3), (self.K2, 2)])
        # each breach confirmed once; K2's failed email (exit 1) then its resend (0)
        self.assertEqual(la["confirmed_n"], 2)
        self.assertEqual([(c["key"], c["at"], c["alert_rcs"]) for c in la["confirmed"]],
                         [(self.K1, _ts(DAY, 21, 5), [0]), (self.K2, _ts(DAY, 22, 0), [1, 0])])
        self.assertEqual([b["at"] for b in la["blind_alerts"]], [_ts(DAY, 19, 0)])
        self.assertEqual((la["warn_count"], la["warn_peak"]), (1, 4))
        self.assertEqual(la["unwind_full"], {"c": 50.0, "how": "default"})
        self.assertEqual((la["last_run_ago_min"], la["fail_streak_now"], la["open_now"]), (2.0, 0, 0))

        fl = {f["fingerprint"]: f for f in rv.limits_audit_flags(DAY, la, {})}
        self.assertEqual(sorted(fl), ["incident:limits-breach-2026-11-24", "ops:limits-audit-failed-runs-2026-11-24",
                                      "ops:limits-audit-gaps-2026-11-24"])        # running now: not stopped
        b = fl["incident:limits-breach-2026-11-24"]
        self.assertEqual(b["severity"], "P1")
        self.assertIn("confirmed 2 breach(es) on the day (cheap_book, past_stop)", b["title"])
        self.assertIn(f"{self.K2} confirmed 11-24 22:00 ET, email exit 1/0", "\n".join(b["evidence"]))
        g = fl["ops:limits-audit-gaps-2026-11-24"]
        self.assertEqual(g["severity"], "P2")
        self.assertIn("did not run for 40 min of the day (1 gap(s) over 15 min; the longest 40.0 min)", g["title"])
        f = fl["ops:limits-audit-failed-runs-2026-11-24"]
        self.assertIn("failed 2 of its 65 runs on the day and sent 1 blind alert(s)", f["title"])

        L = []
        rv._ev_limits_audit({"limits_audit": la}, L.append)
        md = "\n".join(L)
        for s in ("## 6b. Limits audit",
                  "Runs in the day: 65 of ~72 expected (every 5 min from 11-24 18:00 ET (its go-live) to 11-25 00:00 ET); "
                  "ok 63, failed 2 (read: TimeoutError x1; read truncated x1); longest gap 40.0 min.",
                  "- gap 11-24 20:00 -> 11-24 20:40 ET: 40.0 min with no run",
                  "Breaches: 2 distinct on 5 runs (breach-runs by rule: past_stop 3, cheap_book 2); confirmed and "
                  "emailed: 2.",
                  f"- CONFIRMED {self.K2} at 11-24 22:00 ET (email exit 1/0)",
                  "- BLIND ALERT at 11-24 19:00 ET (email exit 0)",
                  "1 at the day's last clean run, peak 4",
                  "- KXC-3 [ask] held_over_cap: held short 375 past the entry's cap 250",
                  "under 50c (default)",
                  "last run 2 min ago", "failed runs in a row 0; open breaches 0, 0 of them confirmed."):
            self.assertIn(s, md)
        self.assertIn("| past_stop / KXA-1 / bid | 3 | 11-24 21:00 | 11-24 21:10 |  |  |  | bid 40 rests past the "
                      "stop |", md)
        self.assertIn("| cheap_book / KXB-2 / ask | 2 | 11-24 22:00 | 11-24 22:05 |  |  | 1,500 before the list's "
                      "22:01 ET write (now 1,000) | ask 3 under the floor |", md)
        self.assertEqual(rv._la_bot_cell({"bot_size": 500, "from": "now", "written": None}), "500, the list now")
        self.assertEqual(rv._la_bot_cell({"bot_size": None, "from": "unknown", "written": "2026-11-25T03:01:19Z"}),
                         "? (list written 22:01 ET, nothing before it on file)")

    def test_each_breach_has_its_dollars_and_its_class(self):
        # R-261217-13: ruling 12/17's breaches took five hand calls
        self.jsonl(f"config_history_{(DAY - timedelta(days=3)).isoformat()}.jsonl", [
            {"ts": (DAY - timedelta(days=3)).isoformat() + "T12:00:00+00:00", "config": {
                "code:MARKET_USD_CAP": "2500.0", "code:MARKET_USD_CAP_SERIES": "{'KXFXEVENT': 6000.0}"}}])
        rv._BOOK_MEMO.clear()

        def f(rule, t, side, lots, held=0.0, **kw):
            n = sum(x for x, _p in lots)
            return {"key": f"{rule}|{t}|{side}", "rule": rule, "ticker": t, "side": side, "resting": n, "pos": held,
                    "post": held + n, "prices": sorted({p for _n, p in lots}),
                    "detail": f"{n:g} resting on the {side} (" + ", ".join(f"{x:g}@{p:g}c" for x, p in lots) + ")", **kw}
        fs = [f("position_cap", "KXA-1", "bid", [(10198.0, 7.7)], bot_size=5400, bot_size_from="now", cap=5400.0),
              f("position_cap", "KXA-2", "bid", [(20000.0, 7.7)], held=20000.0),             # held + resting $3,080
              f("position_cap", "KXFXEVENT-3", "ask", [(5000.0, 40.0)]),                    # $3,000 of its own $6,000
              f("position_cap", "KXA-4", "ask", [(5000.0, 40.0)], basis="usd", cap_usd=2500.0),
              f("past_stop", "KXA-5", "ask", [(300.0, 95.9), (300.0, 96.1)], held=300.0),
              f("cheap_book", "KXA-6", "bid_size", [(2400.0, 2.0)], held=100.0)]
        self.audit_rows([{"ts": _z(_ts(DAY, 21, 5)), "ok": True, "breaches": 6, "findings": fs,
                          "new_confirmed": ["position_cap|KXA-1|bid"], "alert_rc": 0}])
        la = rv.sec_limits_audit(DAY, now=rv.et_bounds(DAY)[1] + 600)
        self.assertEqual({b["key"].split("|")[1]: (b["cls"], b["usd"], b["cap_usd"]) for b in la["breaches"]}, {
            "KXA-1": ("unit mismatch", 785.25, 2500.0), "KXA-2": ("overage", 1540.0, 2500.0),
            "KXFXEVENT-3": ("unit mismatch", 3000.0, 6000.0), "KXA-4": ("overage", 3000.0, 2500.0),
            "KXA-5": ("duplicate lot", 24.0, None), "KXA-6": ("overage", 48.0, None)})
        self.assertEqual(la["classes"]["unit mismatch"], {"n": 2, "usd": 3785.25})
        L = []
        rv._ev_limits_audit({"limits_audit": la}, L.append)
        md = "\n".join(L)
        self.assertIn("| $785 ($2,500) | unit mismatch | 5,400, the list now |", md)
        self.assertIn("overage 3 ($4,588 resting); unit mismatch 2 ($3,785 resting); duplicate lot 1 ($24 resting)", md)
        self.assertIn("- CONFIRMED position_cap|KXA-1|bid at 11-24 21:05 ET (email exit 0) [unit mismatch; $785 "
                      "($2,500); bot's size 5,400, the list now; held 0]", md)

    def run_record(self, rows, junk=()):
        """limits_audit/runs_<UTC day>.jsonl (R-261206-03), by each row's own UTC day; `junk`
        lines go into the first file as written."""
        by_day = defaultdict(list)
        for r in rows:
            by_day[r["at"][:10]].append(json.dumps(r))
        for i, (u, ls) in enumerate(sorted(by_day.items())):
            self.write(f"limits_audit/runs_{u}.jsonl", "".join(x + "\n" for x in (list(junk) if i == 0 else []) + ls))

    def test_each_gap_says_what_the_run_record_holds(self):
        # R-261206-03: 12/06's 41-minute gap had no record of a run's time or exit
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600
        self.audit_rows(self.day_rows(), {"last_run": _z(now - 120), "fail_streak": 0, "open": {}})
        self.pruned_today(now)
        g0, g1 = _ts(DAY, 20, 0), _ts(DAY, 20, 40)

        def start(t, pid, mb):
            return {"ev": "start", "at": _z(t), "pid": pid, "avail_mb": mb}

        def end(t, pid, secs, rc, mb=800):
            return {"ev": "end", "at": _z(t), "pid": pid, "secs": secs, "exit": rc, "avail_mb": mb}

        # no file for the gap's UTC day: said, never guessed
        la = rv.sec_limits_audit(DAY, now=now)
        self.assertEqual(la["gaps"][0]["record"], {"record": False, "missing": ["2026-11-25"]})
        # the box choking: the run before finished; three started and never finished; one finished
        # with no audit row; the run that ended the gap (a start 5 s before it) is not inside it
        self.run_record([start(g0 - 305, 90, 950), end(g0 - 270, 90, 35.0, 0),
                         start(g0 - 5, 101, 900), end(g0 + 25, 101, 30.2, 0),
                         start(g0 + 300, 201, 150), start(g0 + 600, 202, 120), start(g0 + 900, 203, None),
                         start(g0 + 1200, 204, 400), end(g0 + 1600, 204, 400.0, 3),
                         start(g1 - 5, 301, 700), end(g1 + 30, 301, 35.0, 0)],
                        junk=["not json", "[1, 2]", json.dumps({"ev": "start", "at": _z(g0 + 60)}),
                              json.dumps({"ev": "other", "at": _z(g0 + 60), "pid": 7}),
                              json.dumps({"ev": "start", "at": "yesterday", "pid": 8})])
        la = rv.sec_limits_audit(DAY, now=now)
        rec = la["gaps"][0]["record"]
        self.assertEqual(rec["before"], {"at": g0 - 5, "pid": 101, "avail_mb": 900, "end": g0 + 25, "secs": 30.2,
                                         "exit": 0, "end_avail_mb": 800})
        self.assertEqual([x["pid"] for x in rec["unfinished"]], [201, 202, 203])
        self.assertEqual([(x["pid"], x["secs"], x["exit"]) for x in rec["finished"]], [(204, 400.0, 3)])
        txt = ("the run before it (started 19:59:55 ET, pid 101, 900 MB free) ran 30 s, exit 0; 3 run(s) started, "
               "never finished (pids 201, 202, 203; free RAM at start 120-150 MB); 1 run(s) started and finished "
               "with no audit row in the gap (20:20:00 ET, 400 s (6.7 min), exit 3)")
        self.assertEqual(rv._la_gap_record_text(rec), txt)
        L = []
        rv._ev_limits_audit({"limits_audit": la}, L.append)
        i = L.index("- gap 11-24 20:00 -> 11-24 20:40 ET: 40.0 min with no run")
        self.assertEqual(L[i + 1], "  - run record: " + txt)
        g = {f["fingerprint"]: f for f in rv.limits_audit_flags(DAY, la, {})}["ops:limits-audit-gaps-2026-11-24"]
        self.assertEqual(g["evidence"], ["11-24 20:00 -> 11-24 20:40 ET (40.0 min): " + txt])
        # a run held past its slot: the task started nothing behind it
        self.run_record([start(g0 - 5, 101, 900), end(g0 + 2475, 101, 2480.0, 0)])
        rec = rv.sec_limits_audit(DAY, now=now)["gaps"][0]["record"]
        self.assertEqual(rv._la_gap_record_text(rec), "the run before it (started 19:59:55 ET, pid 101, 900 MB free) "
                                                      "ran 2,480 s (41.3 min), exit 0; the task started no run")
        # the run before never finished, and a pid that comes back later is another run
        self.run_record([start(g0 - 5, 101, None), start(g0 + 600, 101, 300), end(g0 + 630, 101, 30.0, 0)])
        rec = rv.sec_limits_audit(DAY, now=now)["gaps"][0]["record"]
        self.assertIsNone(rec["before"]["end"])
        self.assertEqual(rv._la_gap_record_text(rec), "the run before it (started 19:59:55 ET, pid 101) never "
                                                      "finished; 1 run(s) started and finished with no audit row in "
                                                      "the gap (20:10:00 ET, 30 s, exit 0)")
        # an empty file: on record, and nothing in it
        self.run_record([])
        self.write("limits_audit/runs_2026-11-25.jsonl", "")
        rec = rv.sec_limits_audit(DAY, now=now)["gaps"][0]["record"]
        self.assertEqual(rv._la_gap_record_text(rec), "no run on record before it; the task started no run")
        # a record that cannot be read is the gap's own line, never the section's
        with mock.patch.object(rv, "_la_runs_day", side_effect=OSError("disk")):
            la = rv.sec_limits_audit(DAY, now=now)
        self.assertEqual(la["gaps"][0]["record"], {"error": "OSError: disk"})
        self.assertEqual(rv._la_gap_record_text(la["gaps"][0]["record"]), "run record not read (OSError: disk)")
        self.assertEqual(la["runs"], 65)

    def test_a_day_without_a_single_problem_raises_nothing(self):
        s, e = rv.et_bounds(DAY)
        # live since the evening before: the whole day is expected, 288 runs
        rows = [{"ts": _z(t), "ok": True, "breaches": 0, "findings": [], "warn_count": 0}
                for t in [int(s) - 3600] + list(range(int(s) + 60, int(e), 300))]
        self.audit_rows(rows, {"last_run": _z(e + 4.5 * 3600 - 60), "fail_streak": 0, "open": {}})
        self.pruned_today(e + 4.5 * 3600)
        la = rv.sec_limits_audit(DAY, now=e + 4.5 * 3600)
        self.assertEqual((la["since"], la["from"]), (s - 3600, s))
        self.assertEqual((la["runs"], la["expected"], la["failed"], la["gaps"]), (288, 288, 0, []))
        self.assertEqual(rv.limits_audit_flags(DAY, la, {}), [])
        L = []
        rv._ev_limits_audit({"limits_audit": la}, L.append)
        self.assertIn("(every 5 min from 11-24 00:00 ET to 11-25 00:00 ET); ok 288, failed 0; longest gap 5.0 min.",
                      "\n".join(L))

    def test_stopped_is_p1_however_it_stopped(self):
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600
        rows = [{"ts": _z(t), "ok": True, "breaches": 0, "findings": []} for t in range(int(_ts(DAY, 0, 1)), int(e), 300)]

        def stopped(state, tasks=None, task_state=None):
            shutil.rmtree(os.path.join(self.status, "limits_audit"), ignore_errors=True)
            self.audit_rows(rows, state)
            if task_state is not None:
                os.makedirs(self.review, exist_ok=True)
                with open(os.path.join(self.review, "task_state.json"), "w") as fh:
                    json.dump(task_state, fh)
            la = rv.sec_limits_audit(DAY, now=now)
            return [f for f in rv.limits_audit_flags(DAY, la, tasks or {}) if f["fingerprint"] == "ops:limits-audit-stopped"]

        fresh = {"last_run": _z(now - 60), "fail_streak": 0}
        self.assertEqual(stopped(fresh), [])
        s = stopped({"last_run": _z(now - 40 * 60), "fail_streak": 0})              # the box slept, the task stopped
        self.assertEqual(s[0]["severity"], "P1")
        self.assertIn("its last run was 40 min before this pack", s[0]["title"])
        s = stopped({"last_run": _z(now - 60), "fail_streak": 6})                   # running, but blind
        self.assertIn("its last 6 runs all failed", s[0]["title"])
        self.assertEqual(stopped({"last_run": _z(now - 60), "fail_streak": 5}), [])
        self.assertIn("no run is recorded", stopped(None)[0]["title"])              # rows, but no state
        # the task itself, from the system section's read (task_state.json, which it just wrote)
        others = {"KL imm other": {"s": "Ready", "r": 0, "l": ""}}
        s = stopped(fresh, {"count": 2}, dict(others, **{rv.LIMITS_AUDIT_TASK: {"s": "Disabled", "r": 0, "l": ""}}))
        self.assertIn('the task "KL imm limits-audit" is disabled', s[0]["title"])
        self.assertIn('Task Scheduler: the task "KL imm limits-audit" is disabled', s[0]["evidence"])
        s = stopped(fresh, {"count": 1}, others)
        self.assertIn('the task "KL imm limits-audit" is missing', s[0]["title"])
        # a task read that failed: its stale task_state.json is not trusted
        self.assertEqual(stopped(fresh, {"error": "task query failed: x"}, others), [])
        s = stopped({"last_run": _z(now - 40 * 60)}, {"count": 1}, others)          # both reasons, one flag
        self.assertEqual(len(s), 1)
        self.assertIn("missing; its last run was 40 min before this pack", s[0]["title"])

    def test_open_confirmed_breaches_now(self):
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600
        self.audit_rows([{"ts": _z(_ts(DAY, 12)), "ok": True, "breaches": 1, "findings": []}],
                        {"last_run": _z(now - 60), "fail_streak": 0,
                         "open": {self.K1: {"first_seen": now - 3600, "confirmed_at": now - 3000, "alerted_at": now - 3000,
                                            "detail": "bid 40 rests past the stop"},
                                  self.K2: {"first_seen": now - 600, "confirmed_at": now - 300, "detail": "ask 3"},
                                  "x|KXD-4|bid": {"first_seen": now - 60, "detail": "seen once"}}})
        la = rv.sec_limits_audit(DAY, now=now)
        self.assertEqual(la["open_now"], 3)
        self.assertEqual([(x["key"], x["alerted"]) for x in la["open_confirmed_now"]],
                         [(self.K2, False), (self.K1, True)])
        L = []
        rv._ev_limits_audit({"limits_audit": la}, L.append)
        md = "\n".join(L)
        self.assertIn("open breaches 3, 2 of them confirmed:", md)
        self.assertIn(f"- OPEN {self.K2} since 11-25 04:20 ET (NOT emailed yet): ask 3", md)
        self.assertIn(f"- OPEN {self.K1} since 11-25 03:30 ET: bid 40 rests past the stop", md)

    def test_live_only_after_the_day(self):
        e = rv.et_bounds(DAY)[1]
        self.audit_rows([{"ts": _z(e + 3600), "ok": True, "breaches": 0, "findings": []}],
                        {"last_run": _z(e + 3600), "fail_streak": 0})
        self.pruned_today(e + 3700)
        la = rv.sec_limits_audit(DAY, now=e + 3700)
        self.assertEqual((la["runs"], la["expected"], la["gaps"], la["longest_gap_min"]), (0, 0, [], 0.0))
        self.assertEqual(rv.limits_audit_flags(DAY, la, {}), [])
        L = []
        rv._ev_limits_audit({"limits_audit": la}, L.append)
        self.assertIn("Not running in the day: it went live 11-25 01:00 ET.", "\n".join(L))

    def test_retention_the_prune_and_its_flag(self):
        """The audit deletes its own day files past 60 days, once a UTC day (Jack 2026-12-06:
        "Yes, add the 60-day retention prune"); the review shows what went and flags a prune
        that fails, stops, or leaves files past the keep."""
        e = rv.et_bounds(DAY)[1]
        now = e + 4.5 * 3600                                    # 11-25 09:30Z
        rows = [{"ts": _z(t), "ok": True, "breaches": 0, "findings": []} for t in range(int(e - 8 * 3600), int(e + 7200), 300)]   # 21:00Z 11-24 to 07:00Z 11-25: two day files
        self.audit_rows(rows, {"last_run": _z(now - 60), "fail_streak": 0, "open": {}})
        self.jsonl("limits_audit/pruned.jsonl", [
            {"at": "2026-11-23T05:01:00Z", "file": "audit_2026-09-23.jsonl", "action": "delete", "rows": 288,
             "bytes": 300000, "confirmed_n": 0},                 # the day before: not listed
            {"at": "2026-11-24T05:01:00Z", "file": "audit_2026-09-24.jsonl", "action": "delete", "rows": 288,
             "bytes": 345678, "confirmed_n": 1},
            {"at": "2026-11-24T05:01:00Z", "file": "audit_2026-09-20.jsonl", "action": "delete FAILED",
             "err": "audit_2026-09-20.jsonl: PermissionError: in use"}])
        self.pruned_today(now, deleted=["audit_2026-09-25.jsonl"], bytes=345678)

        def check(now_=now):
            la = rv.sec_limits_audit(DAY, now=now_)
            fl = [f for f in rv.limits_audit_flags(DAY, la, {}) if f["fingerprint"] == "ops:limits-audit-retention"]
            L = []
            rv._ev_limits_audit({"limits_audit": la}, L.append)
            return la, fl, "\n".join(L)

        la, fl, md = check()
        rt = la["retention"]
        self.assertEqual((rt["files"], rt["oldest_day"], rt["last"]["day"]), (2, "2026-11-24", "2026-11-25"))
        self.assertEqual([(x["file"], x["action"]) for x in rt["pruned_in_day"]],
                         [("audit_2026-09-24.jsonl", "delete"), ("audit_2026-09-20.jsonl", "delete FAILED")])
        self.assertEqual(fl, [])
        self.assertIn("oldest 2026-11-24; kept 60 days, pruned once a UTC day; last prune 2026-11-25: deleted 1 "
                      "file(s), 345,678 bytes.", md)
        self.assertIn("- pruned audit_2026-09-24.jsonl: 288 rows, 1 breach(es) confirmed that day, 345,678 bytes", md)
        self.assertIn("- prune delete FAILED audit_2026-09-20.jsonl: audit_2026-09-20.jsonl: PermissionError: in use", md)

        self.pruned_today(now, errors=["audit_2026-09-20.jsonl: PermissionError: in use"])
        la, fl, md = check()
        self.assertEqual((fl[0]["severity"], fl[0]["kind"]), ("P2", "ops"))
        self.assertIn("its last prune (2026-11-25) could not delete 1 file(s)", fl[0]["title"])
        self.assertIn(", 1 FAILED.", md)

        self.write("limits_audit/prune_last.json", json.dumps({"day": "2026-11-23", "keep_days": 60, "errors": []}))
        self.assertIn("it runs but its prune has not since 2026-11-23", check()[1][0]["title"])
        os.remove(os.path.join(self.status, "limits_audit", "prune_last.json"))
        la, fl, md = check()
        self.assertIn("it runs but its prune has not run at all", fl[0]["title"])
        self.assertIn("no prune recorded yet", md)
        self.write("limits_audit/state.json", json.dumps({"last_run": _z(now - 40 * 60), "fail_streak": 0}))
        self.assertEqual(check()[1], [])                        # stopped: the stopped flag says it, not this one

        self.write("limits_audit/state.json", json.dumps({"last_run": _z(now - 60), "fail_streak": 0}))
        self.jsonl("limits_audit/audit_2026-09-01.jsonl", [{"ts": "2026-09-01T00:00:00Z", "ok": True}])
        self.pruned_today(now)
        self.assertIn("its oldest day file is 85 days old, past the 60-day keep", check()[1][0]["title"])
        self.pruned_today(now, keep_days=0)                     # pruning off: deliberate, shown, not flagged
        la, fl, md = check()
        self.assertEqual(fl, [])
        self.assertIn("pruning OFF (keep everything; set 2026-11-25)", md)

    def test_collect_renders_6b_and_flags_a_disabled_task(self):
        self.audit_rows([{"ts": _z(_ts(DAY, h)), "ok": True, "breaches": 0, "findings": []} for h in range(24)],
                        {"last_run": _z(rv.time.time() - 60), "fail_streak": 0, "open": {}})
        tasks = [{"n": "KL imm limits-audit", "s": "Disabled", "r": 0, "l": "2026-11-24T23:55:00"},
                 {"n": "KL imm other", "s": "Ready", "r": 0, "l": "2026-11-24T23:00:00"}]
        with mock.patch.object(rv, "_ps_json", return_value=tasks), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["system", "limits_audit", "flags"])
        self.assertFalse(ev["limits_audit"].get("error"))
        fl = {f["fingerprint"]: f for f in ev["flags"]["flags"]}
        self.assertIn('the task "KL imm limits-audit" is disabled', fl["ops:limits-audit-stopped"]["title"])
        self.assertIn("ops:limits-audit-gaps-2026-11-24", fl)      # hourly rows: 23 gaps of an hour
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertLess(md.index("## 6. System health"), md.index("## 6b. Limits audit"))
        self.assertIn("Runs in the day: 24 of ~", md)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_LIMITS_AUDIT": "0"}), \
                mock.patch.object(rv, "_ps_json", return_value=tasks), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["system", "limits_audit", "flags"])
        self.assertNotIn("limits_audit", ev)
        self.assertFalse([f for f in ev["flags"]["flags"] if "limits" in f["fingerprint"]])


_UIDS = iter(range(1, 10 ** 6))


def _mrow(ts, subject, **kw):
    """One header row as imm_review.imap_fetch returns it (a message from outside by default)."""
    uid = str(next(_UIDS))
    r = {"uid": uid, "thr": "", "ts": ts, "self": False, "from_dom": "example.com", "from_name": "Someone",
         "noreply": False, "to_self": True, "to_phone": False, "to_other": False, "subject": subject,
         "inbox": True, "sent": False, "starred": False, "seen": False, "cat": "", "list": False, "bulk": False,
         "auto": False, "gh": ""}
    r.update(kw)
    if r["self"]:
        r.update(from_dom="self", from_name="", sent=True)
    r["thr"] = r["thr"] or uid
    return r


def _box(ts, subject, **kw):
    """One of the box's own mails (from the account to itself unless told otherwise)."""
    return _mrow(ts, subject, self=True, **kw)


class EmailTests(Base):
    """Section 6c: the day's email (Jack 2026-12-06: "daily review should also comb through
    emails of the day and flag any that still need actioning"). The fetch is always replaced:
    no test reads mail (imm_test_sandbox refuses IMAP too)."""

    H = 3600

    def fetch(self, rows, sent=None, capped=False):
        def f(s, e, now):
            self.asked = (s, e, now)
            return {"rows": rows, "sent": sent or [], "capped": capped}
        return f

    def states(self, shard_open=True, release_items=None, runs=None):
        self.write("imm_health_alert_state.json", json.dumps({"shard_cash": {"alerts": (
            {"1": {"since": "2026-11-14T18:51:10Z", "sent_ts": 1.0}} if shard_open else {})}}))
        self.write("family_watch_state.json", json.dumps({"release_cal": {"items": release_items or {}}}))
        if runs is not None:
            self.write("overrides_last_runs.json", json.dumps(runs))

    def test_imap_parsing(self):
        meta = (b'7 (X-GM-THRID 1849 X-GM-LABELS ("\\\\Inbox" "\\\\Sent" Work "My (x) label") UID 42 '
                b'FLAGS (\\Seen) INTERNALDATE " 5-Dec-2026 23:45:01 -0500" BODY[HEADER.FIELDS (FROM)] {10}')
        self.assertEqual(rv._imap_list(meta, b"X-GM-LABELS"), ["\\Inbox", "\\Sent", "Work", "My (x) label"])
        self.assertEqual(rv._imap_list(meta, b"FLAGS"), ["\\Seen"])
        self.assertEqual(rv._imap_list(meta, b"NOPE"), [])
        self.assertEqual(rv._imap_date(meta), datetime(2026, 12, 6, 4, 45, 1, tzinfo=timezone.utc).timestamp())
        self.assertIsNone(rv._imap_date(b'INTERNALDATE "garbage"'))

    def test_a_row_never_keeps_the_address(self):
        me = "owner@example.com"
        meta = b'1 (X-GM-THRID 9 X-GM-LABELS ("\\\\Sent") UID 5 FLAGS () INTERNALDATE "24-Nov-2026 12:00:00 -0500"'
        raw = (b"From: Owner <owner@example.com>\r\nTo: owner@example.com, 5551234567@tmomail.net\r\n"
               b"Subject: IMM shutdown alert\r\n\r\n")
        r = rv._mail_row(meta, raw, me, {"updates": {b"5"}})
        self.assertTrue(r["self"] and r["to_self"] and r["to_phone"])
        self.assertFalse(r["to_other"] or r["inbox"] or r["seen"])
        self.assertEqual((r["from_dom"], r["from_name"], r["cat"], r["thr"], r["uid"], r["subject"]),
                         ("self", "", "updates", "9", "5", "IMM shutdown alert"))
        self.assertEqual(r["ts"], _ts(DAY, 12, 0))
        self.assertNotIn("owner@", json.dumps(r))
        self.assertNotIn("5551234567", json.dumps(r))
        raw2 = (b"From: =?utf-8?q?Kalshi?= <no-reply@kalshi.com>\r\nTo: owner@example.com\r\n"
                b"Subject: Bought 5 shares\r\nList-Unsubscribe: <mailto:x@kalshi.com>\r\n\r\n")
        r2 = rv._mail_row(meta.replace(b"UID 5", b"UID 6"), raw2, me, {})
        self.assertEqual((r2["self"], r2["from_dom"], r2["from_name"], r2["noreply"], r2["list"], r2["sent"]),
                         (False, "kalshi.com", "Kalshi", True, True, True))
        self.assertNotIn("no-reply@", json.dumps(r2))

    def test_the_bots_alerts_group_by_kind_whatever_their_subject_says(self):
        # 2026-12-09: the bot's alert subjects carry what happened after "IMM <kind> alert"
        s, e = rv.et_bounds(DAY)
        h, now = self.H, e + 4.5 * self.H
        rows = ([_box(s + 8 * h, "IMM shutdown alert"),
                 _box(s + 9 * h, "IMM shutdown alert: restart, 4,555 resting orders handed to the relaunch"),
                 _box(s + 10 * h, "IMM shutdown alert: bot STOPPED, its resting orders cancelled"),
                 _box(s + 11 * h, "IMM rate_limit alert: Kalshi rejected 12 order write(s) in 2 min -- "
                                  "this bot 8, 1 other bot(s) 4"),
                 _box(s + 12 * h, "IMM rate_limit alert: Kalshi rejected 3 order write(s) in 2 min -- "
                                  "this bot 3"),
                 _box(s + 13 * h, "IMM failsafe alert: 4 consecutive cycle errors (last: "
                                  "RuntimeError('1 cancel(s) failed')); cancelled all"),
                 _box(s + 14 * h, "IMM-B failsafe alert (DRY): 4 consecutive cycle errors")])
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        by = {b["key"]: b for b in em["box"]}
        self.assertEqual(set(by), {"bot-shutdown", "bot-alert-rate_limit", "bot-alert-failsafe"})
        self.assertEqual((by["bot-shutdown"]["n"], by["bot-shutdown"]["distinct"]), (3, 3))
        self.assertEqual(by["bot-alert-rate_limit"]["n"], 2)
        self.assertEqual(by["bot-alert-failsafe"]["n"], 2)
        # a report, as the bare subjects were: "failed" in the subject flags nothing
        self.assertEqual({(b["who"], b["sev"], b["open"]) for b in by.values()}, {("fyi", None, False)})

    def test_the_series_a_flagged_alert_names_are_priced(self):
        # R-261221-06: "1 new paying family not enrolled: KXNEW $700/day" with nothing to answer it with
        s, e = rv.et_bounds(DAY)
        h, now = self.H, e + 4.5 * self.H
        self.states(runs=[
            {"ts": datetime.fromtimestamp(s + 7 * h, timezone.utc).isoformat(),
             "action_lines": ["FEED AUDIT: new paying family", "  KXNEW $700/day", "  KXSHUT-26DEC-A (4 mkts)"]},
            {"ts": datetime.fromtimestamp(s - h, timezone.utc).isoformat(), "action_lines": ["KXOLDASK $9/day"]}])
        rows = [_box(s + 7 * h, "IMM overrides ACTION: 1 new paying family not enrolled: KXNEW $700/day (PASS)"),
                _box(s + 9 * h, "IMM watch: 1 not quoted ~$11/day (KXHELD) | QUOTE 1"),
                _box(s + 10 * h, "IMM shutdown alert: KXNEVER was mentioned")]
        with open(os.path.join(rv.CACHE_DIR, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": "x", "val": {
                "rows": [{"series": "KXNEW", "pool": 700.0, "x1": 12.5, "call": "PASS", "why": "one person decides"}],
                "blocked": [{"series": "KXSHUT", "pool": 90.0, "x1": 3.0, "open_call": "KEEP OFF",
                             "open_why": "the tape picks us off"}]}}, fh)
        with open(os.path.join(rv.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": "x", "val": {"rows": [
                {"series": "KXHELD", "event": "KXHELD-1", "est": 7.0, "pool": 40.0, "reason": "past cutoff"},
                {"series": "KXHELD", "event": "KXHELD-2", "est": 4.0, "pool": 20.0, "reason": "past cutoff"}]}}, fh)
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        by = {x["fp"]: x for x in em["needs"]}
        self.assertEqual(by["email:overrides-action"]["priced"], [
            "KXNEW: not enrolled, the scan calls PASS: $12.50/day to us now, on a $700.00/day pool (one person decides)",
            "KXSHUT: blocked on purpose, $3.00/day to us if opened, on a $90.00/day pool; its numbers say KEEP OFF "
            "(the tape picks us off)"])
        self.assertEqual(by["email:family-watch-call"]["priced"], [
            "KXHELD: enrolled, 2 event(s) unquoted, $11.00/day to us if quoted, on a $60.00/day pool (past cutoff)"])
        L = []
        rv._ev_email({"email": em}, L.append)
        md = "\n".join(L)
        self.assertIn("What email:overrides-action names is worth (MODELLED, the hourly scans):\n- KXNEW: not", md)
        self.assertNotIn("KXNEVER", md.split("The box's other alerts")[0])
        fl = {f["fingerprint"]: f for f in rv.email_flags(DAY, em)}
        self.assertTrue(any(x.startswith("MODELLED, KXNEW: not enrolled")
                            for x in fl["email:overrides-action"]["evidence"]))
        # no scan on file: the flag stands and says so; a scan that breaks the pricing never drops it
        for n in ("api_unquoted.pkl", "api_gaps.pkl"):
            os.remove(os.path.join(rv.CACHE_DIR, n))
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        self.assertEqual({x["fp"]: x for x in em["needs"]}["email:family-watch-call"]["priced"],
                         ["KXHELD: no hourly scan prices it (quoted now, or nothing pays it)"])
        with mock.patch.object(rv, "price_mail_series", side_effect=ValueError("boom")):
            em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        self.assertEqual(len(em["needs"]), 2)
        self.assertIn("could not be priced: ValueError: boom", em["needs"][0]["priced"][0])

    def test_the_boxs_alerts_are_judged_by_the_state_behind_them(self):
        s, e = rv.et_bounds(DAY)
        h, now = self.H, e + 4.5 * self.H
        self.states(shard_open=True, release_items={}, runs=[
            {"ts": datetime.fromtimestamp(s + 7 * h, timezone.utc).isoformat(),
             "action_lines": ["FEED AUDIT: KXNEW is not in the allowlist", "  KXNEW $700/day"]},
            {"ts": datetime.fromtimestamp(s - h, timezone.utc).isoformat(), "action_lines": ["yesterday's ask"]}])
        rows = ([_box(s + k * 6 * h + 60, "remote-control DOWN: claude login expired") for k in range(4)]
                + [_box(s + 5 * h + k * 6 * h, "Kalshi shard 1 out of cash: $0.00", inbox=False) for k in range(3)]
                + [_box(s + k * 2 * h, "IMM-WATCH release calendar: 1 report(s) with no upcoming date")
                   for k in range(1, 5)]
                + [_box(s + 8 * h + k * 600, "IMM shutdown alert", seen=True) for k in range(5)]
                + [_box(s + 7 * h, "IMM overrides ACTION: audit 1 new")]
                + [_box(s + 20 * h, "Widget pass ERROR: boom")]
                + [_box(s + k * h, "Gizmo FAILED: x") for k in (1, 2, 3)]
                + [_box(s + 9 * h, "Kalshi crypto MM digest 2026-11-24")]
                + [_box(s + 10 * h, "")]                                          # a note to yourself
                + [_box(s + 11 * h, "", to_self=False, to_phone=True)])           # a text to your phone
        ev = {"system": {"remote_control": {"present": True, "login": "dead", "hours": 30.5,
                                            "since": "2026-11-23 06:00:00"}}}
        em = rv.sec_email(DAY, ev, fetch=self.fetch(rows), now=now)
        self.assertEqual(self.asked[:2], (s, e))
        by = {b["key"]: b for b in em["box"]}
        rc = by["remote-control-login"]
        self.assertEqual((rc["open"], rc["sev"], rc["fp"], rc["n"]), (True, "P1", "ops-remote-control-claude-login-dead", 4))
        self.assertIn("DEAD, 30.5h", rc["status"])
        sh = by["shard-cash-1"]
        self.assertEqual((sh["open"], sh["fp"], sh["n"], sh["inbox"]), (True, "email:shard-cash-1", 3, 0))
        self.assertIn("since 2026-11-14 18:51Z", sh["status"])
        rel = by["release-calendar"]
        self.assertFalse(rel["open"])
        self.assertTrue(rel["status"].startswith("cleared"), rel["status"])
        ov = by["overrides-action"]
        self.assertTrue(ov["open"])
        self.assertIn("KXNEW is not in the allowlist", ov["status"])
        self.assertNotIn("yesterday", ov["status"])
        self.assertEqual((by["bot-shutdown"]["status"], by["bot-shutdown"]["open"]), ("report", False))
        w = by["~Widget pass ERROR: boom"]
        self.assertEqual((w["open"], w["who"], w["sev"], w["status"]), (True, "check", "P3", "sent once"))
        g = by["~Gizmo FAILED: x"]
        self.assertFalse(g["open"])
        self.assertTrue(g["status"].startswith("went quiet"), g["status"])
        self.assertEqual(by["~Kalshi crypto MM digest #"]["status"], "report")
        self.assertEqual((em["box_n"], em["texts_out"]), (len(rows) - 2, 1))
        self.assertNotIn("notes", em)                         # a note to yourself is personal (12/13)
        fps = [x["fp"] for x in em["needs"]]
        self.assertEqual(fps[0], "ops-remote-control-claude-login-dead")
        self.assertEqual(set(fps), {"ops-remote-control-claude-login-dead", "email:shard-cash-1",
                                    "email:overrides-action", "email:alert-widget-pass-error-boom"})
        # the state wins over the firing: the same alerts with the release calendar still open
        self.states(shard_open=False, release_items={"src:nass_cattle": {"first": 1.0}})
        em = rv.sec_email(DAY, ev, fetch=self.fetch(rows), now=now)
        by = {b["key"]: b for b in em["box"]}
        self.assertTrue(by["release-calendar"]["open"])
        self.assertIn("nass_cattle", by["release-calendar"]["status"])
        self.assertEqual(by["release-calendar"]["fp"], "ops-release-calendar-feeds-without-dates")
        self.assertFalse(by["shard-cash-1"]["open"])
        self.assertIn("back over its floor, or retired", by["shard-cash-1"]["status"])   # 12/06

    def test_a_kind_sent_with_new_counts_across_midnight_is_not_one_email_repeated(self):
        # R-261208-05 (12/09): 9 different "your call" mails over 24 h read "8 (+1 after),
        # 00:03-00:09" beside the latest subject, and the review called it one email sent nine
        # times in six minutes. The span now carries the dates and the count says the subjects
        # differ.
        s, e = rv.et_bounds(DAY)
        h, now = self.H, e + 4.5 * self.H
        rows = ([_box(s + 180 + k * 2.75 * h, f"market-wave: WAVE? Your call: {9 + k} events held for you, "
                                              f"0 greenlit, {k} denied") for k in range(8)]
                + [_box(e + 540, "market-wave: WAVE? Your call: 13 events held for you, 0 greenlit, 2 denied")])
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        n = next(x for x in em["needs"] if x["fp"] == "email:wave-your-call")
        self.assertEqual(n["when"], "11-24 00:03 to 11-25 00:09")
        self.assertEqual(n["sent"], "8 (+1 after), each a different subject")
        self.assertTrue(n["what"].endswith("(the latest)"), n["what"])
        self.assertIn("sent this kind 8 (+1 after), each a different subject time(s), 11-24 00:03 to 11-25 00:09 ET",
                      n["detail"])
        # one subject sent again and again in one evening: as before, no dates and no subject count
        rows = [_box(s + 20 * h + k * 60, "Gizmo ERROR: boom") for k in range(5)]
        b = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)["box"][0]
        self.assertEqual((b["distinct"], rv._sent_txt(b), rv._span([b["first"], b["last"]])),
                         (1, "5", "20:00-20:04"))
        b2 = dict(b, n=4, n_after=1, distinct=3)
        self.assertEqual(rv._sent_txt(b2), "4 (+1 after), 3 different subjects")

    def test_the_wave_pick_off_record_and_the_wave_check_error_have_rules(self):
        # R-261210-06: the pick-off record read "no rule here knows this alert yet" on every firing
        # because "stood down" holds the word DOWN; R-261223-05: the wave check's own error too
        s, e = rv.et_bounds(DAY)
        h, now = self.H, e + 4.5 * self.H
        pick = "market-wave pick-off: PICK-OFF: 1 wave mkt -$35 new (1 flagged, -$35 in 6h); 1 stood down"
        err = "market-wave: WAVE check ERROR: wave_detect: Kalshi 503"
        self.assertEqual([rv._box_entry(x)[0]["kind"] for x in (pick, err)], ["wave-pick-off", "wave-check-error"])
        # the record is listed and never flagged, however often it fires
        rows = [_box(s + 3 * h, pick), _box(e + 3 * h, pick.replace("-$35", "-$41"))]
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        self.assertEqual(em["needs"], [])
        self.assertEqual([b["key"] for b in em["box"]], ["wave-pick-off"])
        # its round-trips head is the same record
        self.assertEqual(rv._box_entry("market-wave pick-off: ROUND TRIPS: 1 wave mkt -$30 new")[0]["kind"],
                         "wave-pick-off")
        # the check's error is a known kind under its own fingerprint while it keeps firing
        rows = [_box(s + 20 * h + k * 900, err) for k in range(3)] + [_box(e + 4.4 * h, err)]
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        n = next(x for x in em["needs"] if x["fp"] == "email:wave-check-error")
        self.assertEqual(n["sev"], "P3")
        self.assertNotIn("no rule here knows", json.dumps(n))
        # the wave alert's other subjects are not swallowed by either rule
        for other in ("market-wave: WAVE: 12 events listed", "market-wave dark: 3 dark", "market-wave relight: x"):
            self.assertIsNone(rv._box_entry(other)[0], other)

    def test_the_bots_health_alert_is_one_kind_per_instance(self):
        # R-261207-05: "[mirror b] IMM DOWN: ..." (12/07) and the primary's "IMM DOWN: ..." (12/06)
        # read "no rule here knows this alert yet"; each now reads its own instance's
        # health-alert state, and the recovered mail joins its group
        s, e = rv.et_bounds(DAY)
        h, now = self.H, e + 4.5 * self.H
        self.write("imm_health_alert_state.json",
                   json.dumps({"ok": True, "since": "2026-11-24T23:25:14Z", "headline": "alive"}))
        mirror = self.status + "-b"
        os.makedirs(mirror)
        with open(os.path.join(mirror, "imm_health_alert_state.json"), "w") as fh:
            json.dump({"ok": False, "since": "2026-11-24T15:00:00Z", "headline": "heartbeat unreadable"}, fh)
        rows = [_box(s + 9 * h, "[mirror b] IMM DOWN: heartbeat unreadable"),
                _box(s + 10 * h, "IMM DOWN: task Ready (launcher exited)"),
                _box(s + 10 * h + 240, "IMM recovered"),
                _box(s + 11 * h, "IMM shutdown alert")]                       # still its own kind
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        by = {b["key"]: b for b in em["box"]}
        self.assertEqual(set(by), {"imm-health-a", "imm-health-b", "bot-shutdown"})
        a, b = by["imm-health-a"], by["imm-health-b"]
        self.assertEqual((a["n"], a["open"], a["fp"]), (2, False, "email:imm-health-a"))
        self.assertTrue(a["status"].startswith("cleared: its health alert reads the bot up again"), a["status"])
        self.assertEqual((b["n"], b["open"], b["sev"], b["fp"]), (1, True, "P2", "email:imm-health-b"))
        self.assertIn("mirror b DOWN, since 2026-11-24 15:00Z: heartbeat unreadable", b["status"])
        self.assertEqual([x["fp"] for x in em["needs"]], ["email:imm-health-b"])
        # the mirror back up: cleared, nothing needs action
        with open(os.path.join(mirror, "imm_health_alert_state.json"), "w") as fh:
            json.dump({"ok": True, "since": "2026-11-24T15:04:31Z", "headline": "alive"}, fh)
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        b = {x["key"]: x for x in em["box"]}["imm-health-b"]
        self.assertFalse(b["open"])
        self.assertIn("reads mirror b up again (since 2026-11-24 15:04Z)", b["status"])
        self.assertEqual(em["needs"], [])
        # no state to read: the timing rules, and it says why
        os.remove(os.path.join(mirror, "imm_health_alert_state.json"))
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
        b = {x["key"]: x for x in em["box"]}["imm-health-b"]
        self.assertTrue(b["open"])
        self.assertIn("no up/down state in mirror b's imm_health_alert_state.json", b["status"])
        self.assertNotIn("no rule here knows", b["do"])

    def test_the_release_calendar_reads_waiting_and_closed_reports(self):
        # R-261124-18 (12/06): the watch keeps a closed report against a flap and marks one
        # waiting on its publisher; neither needs action, and a "new:" series notice is no report
        s, e = rv.et_bounds(DAY)
        h, now = self.H, e + 4.5 * self.H
        rows = [_box(s + k * 2 * h, "IMM-WATCH release calendar: 2 report(s) with no upcoming date")
                for k in range(1, 3)]

        def rel(items):
            self.states(shard_open=False, release_items=items)
            em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=now)
            return {b["key"]: b for b in em["box"]}["release-calendar"], em

        b, em = rel({"src:nass_cattle": {"first": 1.0, "waiting": "2026-12-04"},
                     "src:eia_qcr": {"first": 1.0, "waiting": "2026-11-24"},
                     "src:nass_milk": {"first": 1.0, "sent": 1.0, "closed": 2.0},
                     "new:KXFOO": {"first": 1.0, "sent": 1.0}})
        self.assertFalse(b["open"])
        self.assertTrue(b["status"].startswith("waiting: 2 report(s)"), b["status"])
        self.assertIn("eia_qcr, nass_cattle;", b["status"])
        self.assertNotIn("nass_milk", b["status"])
        self.assertNotIn("KXFOO", b["status"])
        self.assertNotIn("ops-release-calendar-feeds-without-dates", [x["fp"] for x in em["needs"]])
        b, _em = rel({"src:nass_cattle": {"first": 1.0, "waiting": "2026-12-04"}, "src:eia_qcr": {"first": 1.0}})
        self.assertTrue(b["open"])
        self.assertIn("2 report(s) still have no upcoming date: eia_qcr, nass_cattle (1 of them waiting "
                      "on a publisher)", b["status"])
        b, _em = rel({"src:nass_milk": {"first": 1.0, "sent": 1.0, "closed": 2.0}, "new:KXFOO": {"first": 1.0}})
        self.assertFalse(b["open"])
        self.assertTrue(b["status"].startswith("cleared"), b["status"])

    def test_an_alert_with_no_state_is_open_while_it_keeps_firing(self):
        s, e = rv.et_bounds(DAY)
        h = self.H
        subj = "IMM reward ledger 8d stale"
        firing = [_box(s + 9 * h, subj), _box(s + 15 * h, subj), _box(e + 3 * h, subj)]
        em = rv.sec_email(DAY, {}, fetch=self.fetch(firing), now=e + 4.5 * h)
        b = em["box"][0]
        self.assertEqual((b["key"], b["n"], b["n_after"], b["open"]), ("reward-ledger-stale", 2, 1, True))
        self.assertTrue(b["status"].startswith("still firing"), b["status"])
        self.assertEqual(em["needs"][0]["sent"], "2 (+1 after)")
        self.assertEqual(em["read"], {"day": 2, "after": 1, "sent": 0})
        quiet = [_box(s + k * h, subj) for k in (1, 3, 5)]
        b = rv.sec_email(DAY, {}, fetch=self.fetch(quiet), now=e + 4.5 * h)["box"][0]
        self.assertFalse(b["open"])
        self.assertIn("usual gap 2.0h", b["status"])
        late = [_box(e - 3 * h, subj), _box(e - 1 * h, subj)]     # 2h apart, last 5.5h before the pack
        b = rv.sec_email(DAY, {}, fetch=self.fetch(late), now=e + 0.5 * h)["box"][0]
        self.assertTrue(b["open"])
        self.assertTrue(b["status"].startswith("not due again yet"), b["status"])

    def test_mail_from_outside_is_the_systems_own_only(self):
        """PERSONAL MAIL IS LEFT OUT (Jack 2026-12-13, of the review's "Two emails: an AXS email verification and one personal email from Saturday are still unanswered.": "remove anything in the review about personal emails"). The same day's
        mail as before 12/13: only GitHub's and Kalshi's mail is read; the sign-in, the friend, the
        lawyer, the invitation, the bills and the newsletters are never counted, listed or flagged."""
        s, e = rv.et_bounds(DAY)
        h = self.H
        gh = "[owner/KL] Run failed: MLB Bot - {b} ({sha})"
        rows = [
            _mrow(s + 8 * h, gh.format(b="main", sha="dfbf5ec"), from_dom="github.com", gh="ci_activity",
                  list=True, inbox=False),
            _mrow(s + 16 * h, gh.format(b="main", sha="e538765"), from_dom="github.com", gh="ci_activity", list=True),
            _mrow(s + 9 * h, gh.format(b="feature-x", sha="abc1234"), from_dom="github.com", gh="ci_activity",
                  list=True),
            _mrow(s + 10 * h, "Bought 5 shares of Yes at 40c - X", from_dom="kalshi.com", from_name="Kalshi",
                  noreply=True),
            _mrow(s + 11 * h, "Action required: verify your identity", from_dom="kalshi.com", from_name="Kalshi"),
            _mrow(s + 12 * h, "50% off everything", cat="promotions", from_name="Shop"),
            _mrow(s + 12.5 * h, "Who blocked the bill?", list=True, from_name="A Newsletter"),
            _mrow(s + 13 * h, "Unusual sign-in activity", from_dom="accounts.google.com", from_name="Google",
                  noreply=True),
            _mrow(s + 13.5 * h, "Suspicious login attempt", from_dom="bank.example", from_name="Bank", noreply=True,
                  inbox=False),
            _mrow(s + 14 * h, "You have logged into DraftKings.", from_dom="auth.draftkings.com",
                  from_name="DraftKings", noreply=True),
            _mrow(s + 15 * h, "lunch next week?", from_dom="friend.example", from_name="A Friend", thr="t-friend",
                  seen=True),
            _mrow(s + 15.5 * h, "contract draft", from_dom="law.example", from_name="A Lawyer", thr="t-law"),
            _mrow(s + 16.5 * h, "Invitation: Sync @ Tue", from_dom="google.com", from_name="Google Calendar",
                  noreply=True),
            _mrow(s + 17 * h, "Notification: Collect Rent @ Sat", from_dom="google.com",
                  from_name="Google Calendar", noreply=True),
            _mrow(s + 18 * h, "Your payment failed", from_dom="power.example", from_name="Power Co", noreply=True),
            _mrow(s + 18.5 * h, "Your receipt from X #1", from_dom="x.example", from_name="X", noreply=True),
            _mrow(s + 19 * h, "Cronjob failed: KXHIGH orderbook logger dispatch", from_dom="cron-job.org",
                  from_name="cron-job.org", noreply=True, thr="t-cron"),
            _mrow(e + 1 * h, "Your payment failed again", from_dom="power2.example", from_name="Power 2",
                  noreply=True),
            _mrow(e + 2 * h, gh.format(b="main", sha="e538765"), from_dom="github.com", gh="ci_activity", list=True),
        ]
        sent = [_box(s + 16 * h, "Re: contract draft", thr="t-law", to_self=False, to_other=True),
                _box(s + 17 * h, "", thr="t-friend", to_self=False, to_phone=True)]      # a text is no reply
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows, sent), now=e + 4.5 * h)
        fps = {x["fp"]: x for x in em["needs"]}
        g = fps["email:gh-failing-mlb-bot"]
        self.assertEqual((g["sev"], g["sent"], g["src"]), ("P2", "2 (+1 after)", "github"))
        self.assertFalse(any("feature-x" in x["what"] for x in em["needs"]))
        got = {x["what"].split(": ", 1)[1]: x["sev"] for x in em["needs"] if x["src"] == "mail"}
        self.assertEqual(got, {"Action required: verify your identity": "P2",          # Kalshi's
                               "Cronjob failed: KXHIGH orderbook logger dispatch": "P2"})   # R-261210-05
        cron = [x for x in em["needs"] if x["fp"] == "email:thr-t-cron"][0]
        self.assertIn("the outside monitor (cron-job.org) says a job failed", cron["status"])
        self.assertNotIn("payment", cron["status"])
        self.assertEqual(em["needs"][0]["fp"], "email:gh-failing-mlb-bot")
        self.assertFalse(any(x["fp"].startswith("email:thr-t-") and x["fp"] != "email:thr-t-cron"
                             for x in em["needs"]))
        self.assertEqual([t["subject"] for t in em["ext"]], ["Action required: verify your identity",
                                                              "Cronjob failed: KXHIGH orderbook logger dispatch"])
        self.assertEqual(em["fyi"], {"kalshi-trade": {"Kalshi": 1}})
        self.assertEqual(em["ext_n"], 6)                      # 3 GitHub + 2 Kalshi + 1 cron-job.org
        self.assertEqual(rv._ext_class(rows[7])[0], "personal")
        L = []
        rv._ev_email({"email": em}, L.append)
        text = "\n".join(L)
        self.assertIn("**Still needs action**", text)
        self.assertIn("Action required: verify your identity", text)
        self.assertIn("6 from GitHub, Kalshi and cron-job.org", text)
        self.assertIn("Personal mail is left out (Jack 2026-12-13).", text)
        for personal in ("Unusual sign-in activity", "Suspicious login", "lunch next week", "A Friend",
                         "contract draft", "Invitation: Sync", "Collect Rent", "payment failed", "receipt",
                         "DraftKings", "50% off everything", "Who blocked the bill", "newsletters",
                         "notes to yourself", "emails you sent"):
            self.assertNotIn(personal, text)
        self.assertNotIn("Unusual sign-in", json.dumps(em))   # nor in the evidence

    def test_flags_and_a_failed_read(self):
        s, e = rv.et_bounds(DAY)
        self.states(shard_open=False)
        rows = [_box(s + self.H * (k + 1), "Kalshi shard 1 out of cash: $0.00") for k in range(2)]
        em = rv.sec_email(DAY, {}, fetch=self.fetch(rows), now=e + self.H)
        self.assertEqual(em["needs"], [])                     # the health alert cleared it
        self.assertEqual(rv.email_flags(DAY, em), [])
        self.assertEqual(rv.email_flags(DAY, None), [])
        L = []
        rv._ev_email({"email": em}, L.append)
        self.assertIn("Nothing in the day's email still needs action", "\n".join(L))

        def boom(s, e, now):
            raise RuntimeError("LOGIN failed for owner@example.com")
        em2 = rv._section("email", rv.sec_email, DAY, {}, fetch=boom)
        self.assertNotIn("owner@example.com", json.dumps(em2))
        self.assertIn("<account>", em2["error"])
        fl = rv.email_flags(DAY, em2)
        self.assertEqual([(f["fingerprint"], f["severity"]) for f in fl], [("ops:email-pass-failed", "P2")])
        L = []
        rv._ev_email({"email": em2}, L.append)
        self.assertIn("FAILED", "\n".join(L))
        many = {"needs": [{"fp": f"email:x{i}", "sev": "P3", "title": "t", "detail": "d", "evidence": []}
                          for i in range(rv.EMAIL_FLAGS_MAX + 3)]}
        fl = rv.email_flags(DAY, many)
        self.assertEqual(len(fl), rv.EMAIL_FLAGS_MAX)
        self.assertIn("and 3 more in section 6c", fl[-1]["evidence"][-1])

    def test_a_read_that_hangs_is_given_up_and_never_costs_the_other_flags(self):
        import threading
        gate = threading.Event()

        def hang(s, e, now):
            gate.wait(5)
            return {"rows": []}
        try:
            with mock.patch.object(rv, "EMAIL_DEADLINE_S", 0.2):
                em = rv._section("email", rv.sec_email, DAY, {}, fetch=hang)
        finally:
            gate.set()
        self.assertIn("TimeoutError", em["error"])
        self.assertLess(em["_secs"], 3)
        self.assertEqual([f["fingerprint"] for f in rv.email_flags(DAY, em)], ["ops:email-pass-failed"])
        # a bug in the email flags is a flag of its own: section 0 keeps the rest
        with mock.patch.object(rv, "email_flags", side_effect=KeyError("boom")):
            out = rv.sec_flags(DAY, {"email": {"needs": []}})
        self.assertIn("ops:email-pass-failed", [f["fingerprint"] for f in out["flags"]])

    def test_collect_reads_it_only_with_the_switch_on(self):
        s, e = rv.et_bounds(DAY)
        self.states()
        rows = [_box(s + self.H, "Kalshi shard 1 out of cash: $0.00")]
        with mock.patch.object(rv, "imap_fetch", self.fetch(rows)):
            ev = rv.collect(DAY, bootstrap_days=0, only=["email", "flags"])      # Base: IMM_REVIEW_EMAIL=0
            self.assertNotIn("email", ev)
            with mock.patch.dict(os.environ, {"IMM_REVIEW_EMAIL": "1"}):
                ev = rv.collect(DAY, bootstrap_days=0, only=["email", "flags"])
        self.assertEqual([b["key"] for b in ev["email"]["box"]], ["shard-cash-1"])
        self.assertIn("email:shard-cash-1", [f["fingerprint"] for f in ev["flags"]["flags"]])
        with open(os.path.join(rv.REVIEW_DIR, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            pack = fh.read()
        self.assertIn("## 6c. Email", pack)
        self.assertIn("Kalshi shard 1 out of cash", pack)


class CheapApprovalsTests(Base):
    """Evidence section 6d (Jack 2026-12-06: "bring 'cheap book suggestions for
    you to approve' into the daily review email so its centralized"): the
    cheap-side check's far-dated series, in the review email, marked shown
    after a real send."""
    SERIES = {"approved": {"KXAPPR": {"at": "2026-12-06T20:00:00Z", "note": ""}},
              "rejected": {"KXREJ": {"at": "2026-12-06T20:00:00Z", "why": "no"}},
              "seen": {"KXOLD": {"first_seen": "2026-11-20", "emailed": "2026-11-21"},
                       "KXOLDSUD": {"first_seen": "2026-11-20", "emailed": "2026-11-21"},
                       "KXNEW": {"first_seen": "2026-12-06"}}}

    def _c(self, s, usd=3.0, timing="scheduled", new=True):
        return {"series": s, "title": f"{s} title", "category": "Politics", "first_seen": "2026-11-20T13:30:00Z",
                "timing": timing, "timing_why": f"{s} why", "new": new, "n_list": 2, "yours": 1, "bot_more": 0,
                "usd_day": usd, "risk": 100.0, "proj": 9.0, "horizon_min": "2028-11-07T15:00:00Z",
                "horizon_max": "2028-11-07T15:00:00Z", "program_end": "2026-12-13T05:00:00Z",
                "early": "This market will close early if the event occurs.",
                "top": [{"ticker": f"{s}-28-A", "sub": "A", "side": "yes", "px": 1, "size": 5000,
                         "share": 0.25, "usd_day": 2.0, "risk": 50.0}]}

    def _cands(self):
        unk = self._c("KXUNK", usd=1.0, timing=None)
        unk["timing_err"] = "exit 1: Failed to authenticate"
        # the check's own flags call every one new: series.json, read at collect, decides
        return [self._c("KXNEW"), self._c("KXOLD", usd=5.0), self._c("KXPROOF", timing="sudden"),
                self._c("KXOLDSUD", timing="soon"), unk, self._c("KXAPPR"), self._c("KXREJ")]

    def _write(self, cands, hours_ago=20.0, series=None):
        d = rv.cheap_dir()
        self.assertTrue(d.startswith(self.root))              # never the live run-logs
        os.makedirs(d, exist_ok=True)
        at = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(os.path.join(d, "discover.json"), "w", encoding="utf-8") as fh:
            json.dump({"at": at, "bar": 1.1, "max_usd": 100, "books": 1234, "watching": ["A", "B"],
                       "candidates": cands}, fh)
        if series is not None:
            with open(os.path.join(d, "series.json"), "w", encoding="utf-8") as fh:
                fh.write(series if isinstance(series, str) else json.dumps(series))

    def _series(self):
        with open(os.path.join(rv.cheap_dir(), "series.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def _collect(self):
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            return rv.collect(DAY, bootstrap_days=0, only=["cheap"])

    def test_the_split_reads_new_and_decided_from_series_json_now(self):
        self._write(self._cands(), series=self.SERIES)
        ca = rv.sec_cheap_approvals(DAY)
        self.assertEqual([c["series"] for c in ca["new"]], ["KXNEW", "KXUNK"])       # the biggest $/day first
        self.assertEqual([c["series"] for c in ca["waiting"]], ["KXOLD"])            # emailed 11/21
        self.assertEqual(ca["n_waiting"], 1)
        self.assertEqual([c["series"] for c in ca["out_new"]], ["KXPROOF"])         # KXOLDSUD was named once
        self.assertEqual(ca["out_seen"], ["KXOLDSUD"])
        self.assertEqual(ca["decided"], ["KXAPPR", "KXREJ"])                        # approved / rejected since
        self.assertEqual(ca["mark"], ["KXNEW", "KXUNK", "KXPROOF"])
        self.assertFalse(ca["stale"])
        self.assertEqual((ca["books"], ca["watching"]), (1234, 2))
        self.assertEqual(ca["new"][0]["top"][0], {"ticker": "KXNEW-28-A", "sub": "A", "side": "yes", "px": 1,
                                                  "size": 5000, "share": 0.25, "usd_day": 2.0})
        self.assertNotIn("new", ca["new"][0])                                       # the check's flag is not kept

    def test_every_far_book_is_counted_with_why_it_is_out(self):
        # R-261230-12: the check read 193 far books and the pack named 9
        def row(t, out, usd=None, full=None, **kw):
            r = {"ticker": t, "series": t.split("-")[0], "sub": "A", "outcome": out, "hrs_left": 10.0}
            if usd is not None:
                r.update(side="yes", px=2, size=4000, share=0.5, usd_day=usd, risk=80.0, proj=usd * 10 / 24,
                         proj_full=full, bot_usd_day=0.0)
            return dict(r, **kw)
        self._write([], series=self.SERIES)
        self.assertNotIn("scored", rv.sec_cheap_approvals(DAY))                 # a check that predates it: no line
        p = os.path.join(rv.cheap_dir(), "discover.json")
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        d["scored"] = [row("KXA-28-A", "lists", 3.0, 6.0), row("KXB-28-A", "under the bar", 0.3, 0.6),
                       row("KXB-28-B", "under the bar", 2.0, 4.0), row("KXC-28-A", "side full", why="x", share=0.0),
                       row("KXC-28-B", "side full", why="x", share=0.0)]
        d["not_read"] = {"under the days bar": 700, "past the read cap": 0}
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(d, fh)
        sc = rv.sec_cheap_approvals(DAY)["scored"]
        self.assertEqual(sc["rows"], [("lists", 1, 1, 3.0, 80.0), ("under the bar", 2, 1, 2.3, 160.0),
                                      ("side full", 2, 1, None, None)])
        self.assertEqual((sc["n"], sc["n_under"], sc["late"]), (5, 2, {"n": 1, "usd_day": 2.0, "risk": 80.0}))
        self.assertEqual([r["ticker"] for r in sc["near"]], ["KXB-28-B", "KXB-28-A"])
        L = []
        rv._ev_cheap(self._collect(), L.append)
        text = "\n".join(L)
        self.assertIn("EVERY FAR BOOK READ, with why it is out (5 books;", text)
        self.assertIn("| under the bar | 2 | 1 | 2.30 | 160 |", text)
        self.assertIn("| side full | 2 | 1 |  |  |", text)
        self.assertIn("Under the $1.10 bar: 1 of 2 clear it over a whole program period ($2.00/day, $80 if filled)", text)
        self.assertIn("- KXB-28-B (A): YES 2c x 4,000, 50% of its side, $2.00/day, $0.83 in the 10h left ($4.00 over a "
                      "whole period), $80 if filled", text)
        self.assertIn("Not read, outside the list's series: under the days bar 700.", text)

    def test_an_unreadable_series_json_falls_back_and_is_never_written_over(self):
        self._write([self._c("KXNEW"), self._c("KXOLD", new=False)], series="{not json")
        ca = rv.sec_cheap_approvals(DAY)
        self.assertTrue(ca["series_unreadable"])
        self.assertEqual([c["series"] for c in ca["new"]], ["KXNEW"])
        self.assertEqual([c["series"] for c in ca["waiting"]], ["KXOLD"])
        self.assertIn("NOT marked", rv.mark_cheap_emailed(["KXNEW"], "2026-12-07"))
        with open(os.path.join(rv.cheap_dir(), "series.json"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{not json")
        self.assertIn("none new", rv.mark_cheap_emailed([], "2026-12-07"))

    def test_missing_stale_and_none(self):
        ca = rv.sec_cheap_approvals(DAY)
        self.assertTrue(ca["missing"])
        self.assertIn("has not run", sr.render_cheap({"ev": {"cheap": ca}}))
        self.assertIn("The daily check has not run", "\n".join(sr.cheap_text({"ev": {"cheap": ca}})))
        self._write([], hours_ago=30)
        ca = rv.sec_cheap_approvals(DAY)
        self.assertTrue(ca["stale"])
        h = sr.render_cheap({"ev": {"cheap": ca}})
        self.assertIn("STALE, 30h old", h)
        self.assertIn("None waiting", h)
        self.assertIn("$1.10 by its program end at $100 a market", h)
        self._write([self._c("KXOLDSUD", timing="soon")], series=self.SERIES)
        h = sr.render_cheap({"ev": {"cheap": rv.sec_cheap_approvals(DAY)}})
        self.assertIn("None waiting", h)
        self.assertIn("and the timing check passes (1 left out in an earlier email: KXOLDSUD)", h)
        self.assertEqual(sr.render_cheap({"ev": {}}), "")                 # not collected (IMM_REVIEW_CHEAP=0)
        self.assertEqual(sr.cheap_text({"ev": {}}), [])
        self.assertEqual(sr.cheap_counts({}), (0, 0, 0))

    def test_the_pack_the_card_the_text_and_the_subject(self):
        self._write(self._cands(), series=self.SERIES)
        ev = self._collect()
        self.assertEqual(len(ev["cheap"]["new"]), 2)
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 6d. Cheap-side books", md)
        self.assertIn("- NEW KXNEW -- KXNEW title [Politics]: 2 market(s) pay $3.00/day modelled", md)
        self.assertIn("2 new, 1 waiting, 1 new left out by the timing check; 2 approved or rejected since the "
                      "check (KXAPPR, KXREJ)", md)
        self.assertIn("never make one of them a decision card", md)
        self.assertIn("- waiting since 2026-11-20: KXOLD", md)
        self.assertIn("- left out (sudden: KXPROOF why): KXPROOF", md)
        md.encode("cp1252", errors="strict")
        ctx = sr.load_ctx(DAY)
        h = sr.render_cheap(ctx)
        self.assertIn("Cheap-side books: series for your OK", h)
        self.assertIn("approve KXNEW for the cheap-side books", h)
        self.assertIn("reject KXNEW", h)
        self.assertIn("KXNEW-28-A (A): YES bid 1c x 5,000, 25% of its side, $2.00 a day", h)
        self.assertIn("Kalshi dates it Nov 7, 2028; 1 more with your orders there", h)
        self.assertIn("SCHEDULED", h)
        self.assertIn("Timing check: NOT CHECKED", h)
        self.assertNotIn("Still waiting on you", h)           # KXOLD is a row of the list at the top
        self.assertIn("2 new, 1 waiting (in the list at the top)", h)
        self.assertIn("Still waiting on you", sr.render_cheap(dict(ctx, waitlist=None)))
        self.assertIn("Left out by the timing check", h)
        self.assertIn("KXPROOF", h)
        self.assertIn("2 approved or rejected since", h)
        for s in ("KXOLDSUD", "KXAPPR", "KXREJ"):
            self.assertNotIn(s, h)
        text = "\n".join(sr.cheap_text(ctx))
        self.assertIn("CHEAP-SIDE BOOKS: SERIES FOR YOUR OK (2 new, 1 waiting)", text)
        self.assertIn('Approve: tell Claude "approve KXNEW for the cheap-side books"', text)
        self.assertIn("| 3 waiting on you, 2 new", sr.subject_for(ctx))
        self.assertTrue(sr.subject_for(dict(ctx, waitlist=None)).endswith(
            "nothing needs you | 2 cheap-side series to approve"))
        page = sr.render_html(ctx)
        self.assertLess(page.index("Today&#x27;s decisions"), page.index("Cheap-side books: series for your OK"))
        subject, page, text, _ = sr.build(DAY)               # no review.md: the fallback email shows them too
        self.assertTrue(subject.endswith("analysis did not run | 3 waiting on you, 2 new"))
        self.assertIn("approve KXNEW for the cheap-side books", page)
        self.assertIn("CHEAP-SIDE BOOKS: SERIES FOR YOUR OK", text)

    def test_only_a_real_send_marks_the_shown_series(self):
        self._write(self._cands(), series=self.SERIES)
        self._collect()
        with mock.patch.object(sr, "send", return_value=True):
            self.assertEqual(sr.main(["--day", DAY.isoformat(), "--dry"]), 0)
            self.assertEqual(sr.main(["--day", DAY.isoformat(), "--test"]), 0)
        with mock.patch.object(sr, "send", return_value=False):
            self.assertEqual(sr.main(["--day", DAY.isoformat()]), 1)
        self.assertEqual(self._series(), self.SERIES)                             # untouched
        with mock.patch.object(sr, "send", return_value=True):
            self.assertEqual(sr.main(["--day", DAY.isoformat()]), 0)
        st, today = self._series(), datetime.now(rv.ET).date().isoformat()
        for s in ("KXNEW", "KXUNK", "KXPROOF"):
            self.assertEqual(st["seen"][s]["emailed"], today)
        self.assertEqual(st["seen"]["KXNEW"]["first_seen"], "2026-12-06")         # kept
        self.assertEqual(st["seen"]["KXOLD"], self.SERIES["seen"]["KXOLD"])        # not re-marked
        self.assertEqual((st["approved"], st["rejected"]), (self.SERIES["approved"], self.SERIES["rejected"]))
        ca = rv.sec_cheap_approvals(DAY)                                          # the next pack: all waiting
        self.assertEqual((ca["new"], ca["out_new"]), ([], []))
        self.assertEqual(sorted(c["series"] for c in ca["waiting"]), ["KXNEW", "KXOLD", "KXUNK"])


class ConcentrationTests(Base):
    """R-261128-06: nothing showed a one-way book building inside a program
    that still paid (monthly rain at x15, 11/28: LA -1,611 net, 100% sold)."""

    def test_a_one_way_build_past_the_base_cap(self):
        u = DAY.isoformat()
        snap = [{"ts": "2026-11-25T09:00:00+00:00", "ticker": t, "series": t.split("-")[0], "pos": pos,
                 "avg_cents": avg, "mark_cents": mark, "last_cents": mark}
                for t, pos, avg, mark in (("KXRAINLAXM-26DEC-3", -1200.0, 20.0, 25.0),
                                          ("KXRAINLAXM-26DEC-4", -411.0, 10.0, 12.0),
                                          ("KXRAINBOSM-26DEC-2", -300.0, 30.0, 30.0),
                                          ("KXSLOW-1-T1", 50.0, 50.0, 50.0))]
        self.jsonl("marks_2026-11-25.jsonl", snap)
        os.makedirs(os.path.dirname(rv.hourly_path(u)), exist_ok=True)
        with open(rv.hourly_path(u), "w", encoding="utf-8", newline="") as fh:
            fh.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\n"
                     "KXRAINLAXM,9,1,40,100,1,1\nKXRAINBOSM,9,1,40,100,1,1\n")
        fills = [{"ts": _ts(DAY, 10), "fill_id": f"f{i}", "ticker": t, "series": t.split("-")[0],
                  "event_ticker": t.rsplit("-", 1)[0], "our_book_side": side, "yes_price_cents": 20.0,
                  "count": n, "is_taker": False, "is_pad": False}
                 for i, (t, side, n) in enumerate((("KXRAINLAXM-26DEC-3", "ask", 900.0),
                                                   ("KXRAINLAXM-26DEC-4", "ask", 711.0),
                                                   ("KXRAINBOSM-26DEC-2", "ask", 200.0),
                                                   ("KXRAINBOSM-26DEC-2", "bid", 200.0)))]
        for u2 in rv.utc_dates(DAY):
            self.jsonl(f"fills_{u2}.jsonl", [f for f in fills
                                             if datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat() == u2])
        with mock.patch.object(rv, "ensure_hourly", return_value={}), \
                mock.patch.object(rv.time, "time", return_value=datetime(2026, 11, 25, 9, 30, tzinfo=timezone.utc).timestamp()):
            cc = rv.sec_concentration(DAY)
        self.assertEqual((cc["past_base"], cc["past_base_paying"], cc["one_way"], cc["flagged"]), (1, 1, 1, 1))
        la = cc["rows"][0]
        self.assertEqual((la["event"], la["net"], la["paying"]), ("KXRAINLAXM-26DEC", -1611.0, True))
        self.assertEqual(la["flag"], ["past 1,000 net", "100% sold"])
        self.assertAlmostEqual(la["cost"], 1329.9)                # 1,200 x 80c + 411 x 90c, short YES
        self.assertAlmostEqual(la["unrealized"], -68.22)
        L = []
        rv._ev_concentration({"concentration": cc}, L.append)
        md = "\n".join(L)
        self.assertIn("## 2b. Concentration", md)
        self.assertIn("| KXRAINLAXM-26DEC | yes | n/a | n/a | -1,611 | 1,611 | 2 | $1,330 | -$68.22 | 0 / 1,611 | "
                      "past 1,000 net, 100% sold |", md)          # no program list on file: n/a, never a failure
        self.assertIn("The program list did not read (reward_programs.json is missing)", md)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_CONCENTRATION": "0"}), \
                mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            self.assertNotIn("concentration", rv.collect(DAY, bootstrap_days=0, only=["concentration"]))

    def test_days_left_and_ended_beside_each_flagged_event_and_a_build_into_a_program_end(self):
        """R-261129-05: monthly rain built one way on its pool's last day; nothing said the pool was ending."""
        snap = [{"ts": "2026-11-25T09:00:00+00:00", "ticker": t, "series": t.split("-")[0], "pos": pos,
                 "avg_cents": avg, "mark_cents": avg, "last_cents": avg}
                for t, pos, avg in (("KXRAINLAXM-26DEC-3", -1200.0, 20.0), ("KXRAINLAXM-26DEC-4", -411.0, 10.0),
                                    ("KXFAR-26-A", 1500.0, 40.0), ("KXROLL-26-A", 600.0, 50.0),
                                    ("KXROLLEND-26-A", 1200.0, 50.0),
                                    ("KXOLD-26-A", -1200.0, 30.0), ("KXNONE-1-A", 1100.0, 50.0))]
        self.jsonl("marks_2026-11-25.jsonl", snap)
        u = DAY.isoformat()
        os.makedirs(os.path.dirname(rv.hourly_path(u)), exist_ok=True)
        with open(rv.hourly_path(u), "w", encoding="utf-8", newline="") as fh:
            fh.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\nKXRAINLAXM,9,1,40,100,1,1\n")
        fills = [{"ts": _ts(DAY, 10), "fill_id": f"f{i}", "ticker": t, "series": t.split("-")[0],
                  "event_ticker": t.rsplit("-", 1)[0], "our_book_side": side, "yes_price_cents": 20.0,
                  "count": n, "is_taker": False, "is_pad": False}
                 for i, (t, side, n) in enumerate((("KXRAINLAXM-26DEC-3", "ask", 900.0),
                                                   ("KXRAINLAXM-26DEC-4", "ask", 711.0),
                                                   ("KXFAR-26-A", "bid", 1500.0), ("KXROLL-26-A", "bid", 600.0)))]
        for u2 in rv.utc_dates(DAY):
            self.jsonl(f"fills_{u2}.jsonl", [f for f in fills
                                             if datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat() == u2])

        def per(a, b):
            return [f"2026-{a}:00Z", f"2026-{b}:00Z", False]

        # the review day 11/24 ends 11/25 05:00Z: the LA strike -3's program ended then, -4's runs 1.5 days more
        self.write("reward_programs.json", json.dumps({
            "KXRAINLAXM-26DEC-3": {"reward": 10000, "periods": [per("11-23T06:01", "11-25T05:00")]},
            "KXRAINLAXM-26DEC-4": {"reward": 10000, "periods": [per("11-23T06:01", "11-26T17:00")]},
            "KXRAINLAXM-26DEC-5": {"reward": 10000, "periods": [per("11-23T06:01", "11-25T05:00")]},  # not held
            "KXFAR-26-A": {"reward": 10000, "periods": [per("11-01T05:00", "12-25T05:00")]},
            # a rolling program is listed a period or two ahead as it renews: 1 day left is no end ...
            "KXROLL-26-A": {"reward": 10000, "periods": [per(f"11-{d:02d}T05:00", f"11-{d + 1:02d}T05:00")
                                                         for d in range(21, 26)]},
            # ... but a list that stops at the day's end did not renew
            "KXROLLEND-26-A": {"reward": 10000, "periods": [per(f"11-{d:02d}T05:00", f"11-{d + 1:02d}T05:00")
                                                            for d in range(20, 25)]},
            "KXOLD-26-A": {"reward": 10000, "periods": [per("11-10T05:00", "11-20T05:00")]},
            "KXOTHER-26-A": {"reward": 10000, "periods": [per("11-10T05:00", "11-25T05:00")]}}))
        now = datetime(2026, 11, 25, 9, 30, tzinfo=timezone.utc).timestamp()
        with mock.patch.object(rv, "ensure_hourly", return_value={}), mock.patch.object(rv.time, "time", return_value=now):
            cc = rv.sec_concentration(DAY)
        self.assertEqual([r["event"] for r in cc["rows"]],
                         ["KXRAINLAXM-26DEC", "KXROLLEND-26", "KXFAR-26", "KXROLL-26", "KXOLD-26", "KXNONE-1"])
        self.assertEqual((cc["flagged"], cc["into_end"], cc["programs_error"]), (6, 2, None))
        la, rend, far, roll, old, none = cc["rows"]
        self.assertEqual(la["flag"], ["BUILDING INTO A PROGRAM END", "past 1,000 net", "100% sold"])
        self.assertEqual({k: la["program"][k] for k in ("markets", "ended", "days_left", "rolling")},
                         {"markets": 3, "ended": 2, "days_left": 1.5, "rolling": None})
        self.assertEqual((rend["flag"], rend["program"]["days_left"], rend["program"]["rolling"]),
                         (["BUILDING INTO A PROGRAM END", "past 1,000 net"], 0.0, 5))
        self.assertEqual((roll["flag"], roll["program"]["days_left"], roll["program"]["rolling"]),
                         (["100% bought"], 1.0, 5))
        self.assertEqual((far["flag"], far["program"]["days_left"]), (["past 1,000 net", "100% bought"], 30.0))
        self.assertEqual((old["flag"], old["program"]["days_left"]), (["past 1,000 net"], -5.0))   # long ended
        self.assertEqual(none["program"], {"markets": 0})
        L = []
        rv._ev_concentration({"concentration": cc}, L.append)
        md = "\n".join(L)
        self.assertIn("| Event | Pays | Program left | Ended | Net |", md)
        self.assertIn("| KXRAINLAXM-26DEC | yes | 1.5 d | 2 of 3 | -1,611 | 1,611 | 2 | $1,330 | +$0.00 | 0 / 1,611 | "
                      "BUILDING INTO A PROGRAM END, past 1,000 net, 100% sold |", md)
        self.assertIn("| KXROLLEND-26 | no | 0.0 d (rolling x5) | 1 of 1 | +1,200 |", md)
        self.assertIn("| KXROLL-26 | no | 1.0 d (rolling x5) | 0 of 1 | +600 |", md)
        self.assertIn("| KXFAR-26 | no | 30.0 d | 0 of 1 | +1,500 |", md)
        self.assertIn("| KXOLD-26 | no | ended 11-20 00:00 | 1 of 1 | -1,200 |", md)
        self.assertIn("| KXNONE-1 | no | no program | - | +1,100 |", md)
        self.assertIn("**BUILDING INTO A PROGRAM END** (2 today)", md)
        # a program end never falls off the table: the cut keeps the builds into an end
        with mock.patch.object(rv, "CONC_SHOW", 2), mock.patch.object(rv, "ensure_hourly", return_value={}), \
                mock.patch.object(rv.time, "time", return_value=now):
            self.assertEqual([r["event"] for r in rv.sec_concentration(DAY)["rows"]],
                             ["KXRAINLAXM-26DEC", "KXROLLEND-26"])
        # a program list that fails to read leaves n/a cells and the rest of the section
        with mock.patch.object(rv, "program_events", side_effect=ValueError("bad list")), \
                mock.patch.object(rv, "ensure_hourly", return_value={}), mock.patch.object(rv.time, "time", return_value=now):
            cc = rv.sec_concentration(DAY)
        self.assertEqual((cc["programs_error"], cc["into_end"], cc["rows"][0]["flag"]),
                         ("ValueError: bad list", 0, ["past 1,000 net", "100% sold"]))


class SideSplitTests(Base):
    """R-261130-06: the pack split losses by family, series and market, never by our bid against
    our ask, so a one-sided leak took a hand script each time. A fixture whose bids lose and asks earn."""
    NOW = datetime(2026, 11, 25, 9, 30, tzinfo=timezone.utc).timestamp()

    def book(self):
        for i in range(8):                        # two persistent losers in the day archive
            self.archive(DAY - timedelta(days=i), {"KXMOON-26-A": _row(rew=1, pnl=-10),
                                                   "KXTWO-26-A": _row(rew=1, pnl=-5)})
        early = DAY - timedelta(days=10)
        fills = [  # (day, hour, ticker, side, price, contracts, taker, pad)
            (DAY, 10, "KXMOON-26-A", "bid", 60.0, 400.0, False, False),      # settled NO: -$240, mid band
            (DAY, 11, "KXMOON-26-B", "ask", 30.0, 200.0, False, False),      # held at 20c: +$20, mid band
            (DAY, 12, "KXMOON-26-A", "bid", 70.0, 50.0, True, False),        # a taker: left out
            (DAY, 12, "KXMOON-26-B", "ask", 30.0, 10.0, False, True),        # a pad: left out
            (DAY, 13, "KXMOON-26-C", "bid", 10.0, 25.0, False, False),       # no value now: left out
            (early, 9, "KXMOON-26-A", "bid", 5.0, 100.0, False, False),      # 10 days back: -$5, the 30 days only
            (DAY, 14, "KXTWO-26-A", "bid", 50.0, 100.0, False, False)]       # the market's value 30c: -$20
        rows = [{"ts": _ts(d, h), "fill_id": f"f{i}", "ticker": t, "series": t.split("-")[0],
                 "event_ticker": t.rsplit("-", 1)[0], "our_book_side": sd, "yes_price_cents": px, "count": n,
                 "is_taker": tk, "is_pad": pd} for i, (d, h, t, sd, px, n, tk, pd) in enumerate(fills)]
        by_u = defaultdict(list)
        for r in rows:
            by_u[datetime.fromtimestamp(r["ts"], timezone.utc).date().isoformat()].append(r)
        for u, rr in by_u.items():
            self.jsonl(f"fills_{u}.jsonl", rr)
        self.jsonl(f"settlements_{DAY.isoformat()}.jsonl", [{"ticker": "KXMOON-26-A", "result": "no"}])
        self.jsonl("marks_2026-11-25.jsonl", [{"ts": "2026-11-25T09:00:00+00:00", "ticker": "KXMOON-26-B",
                                               "series": "KXMOON", "pos": -1500.0, "avg_cents": 30.0,
                                               "mark_cents": 20.0, "last_cents": 20.0}])
        rv._META = {"KXTWO-26-A": {"v": 30.0}}

    MOON_30 = {"bid": {"fills": 2, "cts": 500.0, "usd": -245.0, "mid_cts": 400.0, "mid_usd": -240.0, "c": -49.0},
               "ask": {"fills": 1, "cts": 200.0, "usd": 20.0, "mid_cts": 200.0, "mid_usd": 20.0, "c": 10.0},
               "apart": {"fills": 2, "cts": 60.0}, "unvalued_cts": 25.0, "loss_share": 1.0, "one_sided": "bid"}

    def test_the_persistent_losers_split_by_our_book_side_over_30_days(self):
        self.book()
        with mock.patch.object(rv.time, "time", return_value=self.NOW):
            at = rv.sec_attribution(DAY)
        self.assertEqual(at["side_split"], {"days": 30, "from": "2026-10-26", "to": "2026-11-24"})
        lo = {r["series"]: r for r in at["persistent_losers"]}
        self.assertEqual(lo["KXMOON"]["sides"], self.MOON_30)
        two = lo["KXTWO"]["sides"]
        self.assertEqual((two["bid"]["usd"], two["loss_share"], two["one_sided"]), (-20.0, 1.0, None))  # 100 ct only
        L = []
        rv._ev_attribution({"attribution": at}, L.append)
        text = "\n".join(L)
        self.assertIn("Fills by our book side, 2026-10-26 to 2026-11-24 (30 days) [M] (R-261130-06)", text)
        self.assertIn("- KXMOON: bids 500 ct -$245.00 (-49.0c; mid band 400 ct -$240.00); asks 200 ct +$20.00 "
                      "(+10.0c; mid band 200 ct +$20.00); 2 taker/pad fill(s), 60 ct, left out; 25 ct with no value "
                      "now, left out. **ONE-SIDED: the bids carry 100% of the loss**.", text)
        self.assertIn("- KXTWO: bids 100 ct -$20.00 (-20.0c; mid band 100 ct -$20.00); asks none.", text)
        self.assertLess(text.index("Persistent losers"), text.index("Fills by our book side"))

    def test_the_flagged_events_split_over_a_week_and_the_switch_turns_both_off(self):
        self.book()
        with mock.patch.object(rv, "ensure_hourly", return_value={}), \
                mock.patch.object(rv.time, "time", return_value=self.NOW):
            cc = rv.sec_concentration(DAY)
        self.assertEqual(cc["side_split"], {"days": 7, "from": "2026-11-18", "to": "2026-11-24"})
        x = cc["rows"][0]
        self.assertEqual((x["event"], x["flag"]), ("KXMOON-26", ["past 1,000 net"]))
        self.assertEqual((x["sides"]["bid"]["cts"], x["sides"]["bid"]["usd"], x["sides"]["one_sided"]),
                         (400.0, -240.0, "bid"))                          # the fill 10 days back is out
        L = []
        rv._ev_concentration({"concentration": cc}, L.append)
        text = "\n".join(L)
        self.assertIn("Fills by our book side, 2026-11-18 to 2026-11-24 (1 week)", text)
        self.assertIn("- KXMOON-26: bids 400 ct -$240.00 (-60.0c; mid band 400 ct -$240.00); asks 200 ct", text)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_SIDE_SPLIT": "0"}), \
                mock.patch.object(rv, "ensure_hourly", return_value={}), \
                mock.patch.object(rv.time, "time", return_value=self.NOW):
            cc = rv.sec_concentration(DAY)
            at = rv.sec_attribution(DAY)
        self.assertEqual((cc["side_split"], "sides" in cc["rows"][0]), (None, False))
        self.assertNotIn("side_split", at)
        self.assertTrue(all("sides" not in r for r in at["persistent_losers"]))
        L = []
        rv._ev_attribution({"attribution": at}, L.append)
        rv._ev_concentration({"concentration": cc}, L.append)
        self.assertNotIn("Fills by our book side", "\n".join(L))
        # a failed split is a line of its own, never the section
        with mock.patch.object(rv, "fills_by_side", side_effect=ValueError("bad fills")), \
                mock.patch.object(rv.time, "time", return_value=self.NOW):
            at = rv.sec_attribution(DAY)
        L = []
        rv._ev_attribution({"attribution": at}, L.append)
        self.assertIn("Fills by our book side: FAILED (ValueError: bad fills).", "\n".join(L))
        self.assertEqual(at["persistent_losers"][0]["series"], "KXMOON")


class BooksTests(Base):
    """Section 1b (Jack 2026-11-29: "does the review email summarize perf of
    overnight quotes, cheap sides, etc? it should ideally capture the entire
    IMM bot"): the day split by the bot's own strategies, then by family."""

    CFG = {
        "code:ASTEST_ENABLE": True, "code:ASTEST_MLB_ENABLE": True,
        "code:ASTEST_MLB_SERIES": "frozenset({'KXNIGHT'})",
        "code:ASTEST_MLB_UNTIL": "2099-01-01 00:00:00+00:00",
        "code:ASTEST_MLB_WINDOW_ET": "('00:00', '07:00')", "code:ASTEST_MLB_SIZE_MULT": 3.0,
        "code:NAMED_EVENTS_ENABLE": True,
        "code:NAMED_EVENTS": "{'KXNAMED-26DEC01': (3.0, datetime.datetime(2099, 1, 1, 0, 0, "
                             "tzinfo=datetime.timezone.utc), 1, 99)}",
        "code:SCAN_TOP_N": 0, "code:SCAN_DAILY_OPENINGS": 0,
        "code:NEAR_ELECTION_UNTIL": "2026-12-04 05:00:00+00:00",     # mapped: not a strategy of its own
        "code:POKE_SIZE_BOOST_UNTIL": "2026-12-06 05:00:00+00:00",   # mapped too (R-261207-04)
        "code:SOME_SIZE_MULT": 2.0}                                    # not strategy-shaped

    def setUp(self):
        super().setUp()
        self.config(self.CFG)
        self.write(os.path.join("..", "pvd-scan", "waves.json"), json.dumps({"waves": {
            "w1": {"series": ["KXWAVE"], "go_live": "2026-11-20T00:00:00Z", "enabled": True, "note": "t"}}}))
        self.write("post_vote_dead_books.json", json.dumps({"markets": {
            # relit after the day (its own stamps start 11/27), in the wave since its go-live 11/20
            "KXWAVE-26X-A": {"event": "KXWAVE-26X", "added": "scan 2026-11-27T05:15Z (relit)",
                             "period_start": "2026-11-27T05:11:09Z", "stop": "2026-12-04T05:00:00Z",
                             "pinned": "300 a side (wave w1)"},
            # a night-family market also on the wave list: the nights pilot claims it first
            "KXNIGHT-26X-B": {"event": "KXNIGHT-26X", "added": "scan 2026-11-20T01:00Z (wave w1)",
                              "stop": "2026-12-04T05:00:00Z"},
            # its last period stopped before the day: its family's
            "KXOLD-1-A": {"event": "KXOLD-1", "added": "scan 2026-11-01T01:00Z (wave w1)",
                          "stop": "2026-11-10T05:00:00Z"},
            # no wave stamp: the 11/04 post-vote list's
            "KXPV-1-A": {"event": "KXPV-1", "added": "scan 2026-11-05T03:18Z", "stop": "2026-12-01T05:00:00Z"}}}))
        self.write("cheap_report.json", json.dumps({"launch": "2026-11-08T05:00:00Z", "days": {
            DAY.isoformat(): {"by_ticker": {"KXCHEAP-29-A": 0.4}, "rewards": 0.4, "fill_cost": 0.0, "markets": 1}}}))
        self.write("cheap_side_books.json", json.dumps({"markets": {"KXCHEAP-29-A": {
            "added": "cheap_scan 2026-11-20T05:25Z", "stop": "2026-12-02T05:00:00Z"}}}))
        self.write("graduate_auto_series.json", json.dumps({"series": {"KXGRAD": {"since": "2026-10-13T00:00:00Z"}}}))
        self.rows = {"KXNIGHT-26X-A": _row(rew=2, pnl=-1, cr=-0.5), "KXNIGHT-26X-B": _row(rew=1),
                     "KXNAMED-26DEC01-T1": _row(rew=3, pnl=0.5), "KXCHEAP-29-A": _row(rew=0.4, pnl=1),
                     "KXWAVE-26X-A": _row(rew=4, pnl=-2), "KXOLD-1-A": _row(pnl=-0.25, pos1=10),
                     "KXPV-1-A": _row(rew=0.6), "KXGRAD-26-T1": _row(rew=1.5, pnl=0.5),
                     "KXOTHER-1-T1": _row(rew=5, pnl=1)}
        self.archive(DAY, self.rows)
        self.archive(DAY - timedelta(days=1), {"KXNIGHT-26X-A": _row(rew=1)})

    def config(self, cfg, day=None):
        d = day or DAY - timedelta(days=1)
        self.jsonl(f"config_history_{d.isoformat()}.jsonl",
                   [{"ts": datetime(d.year, d.month, d.day, 17, 0, tzinfo=timezone.utc).isoformat(),
                     "run_id": "r1", "config": cfg}])
        rv._BOOK_MEMO.clear()

    def books(self):
        with mock.patch.object(rv, "ensure_hourly", return_value={}):
            return rv.sec_books(DAY)

    def test_partition_precedence_and_tie_out(self):
        bk = self.books()
        by = {r["key"]: r for r in bk["strategies"]}
        n = by["nights"]
        self.assertEqual((n["status"], n["day"]["markets"], n["day"]["rew"], n["day"]["pnl"]), ("live", 2, 3.0, -1.0))
        self.assertEqual(n["also_later"], 1)                     # KXNIGHT-26X-B is on the wave list too
        self.assertEqual((n["d7"]["net"], n["d7"]["days"], n["since"]["net"], n["since_from"]),
                         (3.0, 2, 3.0, (DAY - timedelta(days=1)).isoformat()))
        self.assertIn("00:00-07:00 ET only, x3", n["how"])
        self.assertEqual((by["named"]["day"]["rew"], by["named"]["day"]["pnl"]), (3.0, 0.5))
        self.assertEqual((by["cheap"]["status"], by["cheap"]["day"]["markets"], by["cheap"]["day"]["net"]),
                         ("live", 1, 1.4))
        w = by["wave:w1"]
        self.assertEqual((w["label"], w["status"], w["day"]["markets"], w["day"]["net"]), ("Wave w1", "live", 1, 2.0))
        self.assertEqual((by[rv.WAVE_UNTAGGED]["day"]["markets"], by[rv.WAVE_UNTAGGED]["day"]["rew"]), (1, 0.6))
        self.assertEqual((by["graduates"]["day"]["markets"], by["graduates"]["day"]["net"]), (1, 2.0))
        fams = {f["family"]: f["day"] for f in bk["families"]}
        self.assertEqual((fams["Fam KXOT"]["rew"], fams["Fam KXOT"]["pnl"]), (5.0, 1.0))
        self.assertEqual((fams["Fam KXOL"]["markets"], fams["Fam KXOL"]["pnl"]), (1, -0.25))   # stopped before the day
        self.assertEqual(bk["tie"], {"rew": 17.5, "pnl": -0.25, "net": 17.25, "day_rew": 17.5, "day_pnl": -0.25,
                                     "day_net": 17.25, "diff": 0.0, "ok": True})
        quiet = {r["key"]: r["status"] for r in bk["quiet"]}
        self.assertEqual(quiet.get("as-vh"), "off")
        self.assertEqual(quiet.get("scan"), "off")
        self.assertEqual((bk["dark"], bk["unmapped"]), ([], []))
        self.assertIn("PRECIP_DAYS_PULL_UNTIL", rv.BOOK_KEYS_KNOWN)          # R-261223-04: the pull test's end
        self.assertEqual(bk["cheap_report"], {"rewards": 0.4, "fill_cost": 0.0, "markets": 1})
        self.assertEqual(rv.book_flags(DAY, {"books": bk}), [])
        L = []
        rv._ev_books({"books": bk}, L.append)
        md = "\n".join(L)
        self.assertIn("## 1b. Every strategy", md)
        self.assertIn("net +$17.25: the day's total exactly.", md)
        self.assertIn("| Nights pilot | live |", md)
        self.assertIn("+$3.00 since 11-23", md)

    def test_a_sub_penny_book_shows_its_tick_and_the_cheap_split(self):
        # R-261130-07: the cheap-side book held 166,940 contracts at about 1c, so a 0.1c re-mark of
        # the carried inventory is $166.94 -- most of a strategy day that read as a loss
        rows = dict(self.rows, **{"KXCHEAP-29-A": _row(rew=0.4, pnl=-180.4, cr=-166.94, fills=4, cts=400,
                                                       pos0=166940, pos1=166940, mk0=1, mk1=1)})
        self.archive(DAY, rows)
        bk = self.books()
        ch = {r["key"]: r for r in bk["strategies"]}["cheap"]["day"]
        self.assertEqual((ch["net"], ch["held"], ch["tick"], ch["new_fills"]), (-180.0, 166940, 166.94, -13.46))
        L = []
        rv._ev_books({"books": bk}, L.append)
        md = "\n".join(L)
        row = next(x for x in L if x.startswith("| Cheap-side books |"))
        self.assertIn("| **-$180.00** | $166.94 on 166,940 held |", row)          # past one tick: not labelled
        self.assertIn("Cheap-side books, the day split: net -$180.00 = rewards +$0.40 and new fills -$13.46, against "
                      "carry -$166.94 (the inventory held into the day, re-marked -$166.94 and settled +$0.00); "
                      "166,940 contracts held, so one 0.1c tick is $166.94.", md)
        nights = next(x for x in L if x.startswith("| Nights pilot |"))
        self.assertIn("| none held |", nights)
        # inside one tick: the row and the split say so
        rows["KXCHEAP-29-A"] = _row(rew=0.4, pnl=-150.0, cr=-166.94, fills=4, cts=400, pos0=166940, pos1=166940,
                                    mk0=1, mk1=1)
        self.archive(DAY, rows)
        L = []
        rv._ev_books({"books": self.books()}, L.append)
        md = "\n".join(L)
        row = next(x for x in L if x.startswith("| Cheap-side books |"))
        self.assertIn("| **-$149.60** | $166.94 on 166,940 held **WITHIN A TICK** |", row)
        self.assertIn("so one 0.1c tick is $166.94: **WITHIN A TICK**.", md)

    def test_a_series_past_its_end_falls_to_its_family(self):
        self.config(dict(self.CFG, **{"code:ASTEST_MLB_UNTIL": "2026-11-24 05:00:00+00:00"}))   # ends at the day's start
        bk = self.books()
        n = {r["key"]: r for r in bk["strategies"]}["nights"]       # it held markets the day before
        self.assertEqual((n["status"], n["day"]["markets"], n["d7"]["net"]), ("ended", 0, 1.0))
        fams = {f["family"]: f["day"] for f in bk["families"]}
        self.assertEqual((fams["Fam KXNI"]["markets"], fams["Fam KXNI"]["net"]), (1, 1.0))
        w = {r["key"]: r for r in bk["strategies"]}["wave:w1"]   # KXNIGHT-26X-B: on the wave list too
        self.assertEqual((w["day"]["markets"], w["day"]["net"]), (2, 3.0))
        self.assertTrue(bk["tie"]["ok"])

    def test_flags_unmapped_keys_dark_strategies_and_a_broken_tie(self):
        self.config(dict(self.CFG, **{"code:ASTEST_ZZ_ENABLE": True, "code:FOO_PILOT_UNTIL": "2099-01-01"}))
        rows = dict(self.rows)
        rows.pop("KXNAMED-26DEC01-T1")                            # the named event rests nothing all day
        self.archive(DAY, rows)
        bk = self.books()
        self.assertEqual(sorted(u["key"] for u in bk["unmapped"]), ["ASTEST_ZZ_ENABLE", "FOO_PILOT_UNTIL"])
        self.assertEqual(bk["dark"], ["named"])
        fps = {f["fingerprint"]: f for f in rv.book_flags(DAY, {"books": bk})}
        self.assertEqual(sorted(fps), ["book:dark-named", "book:unmapped-astest-zz-enable",
                                       "book:unmapped-foo-pilot-until"])
        self.assertEqual(fps["book:dark-named"]["severity"], "P2")
        bad = dict(bk, tie=dict(bk["tie"], ok=False, net=1.0))
        tie = [f for f in rv.book_flags(DAY, {"books": bad}) if f["fingerprint"] == "book:tie-out"]
        self.assertEqual((len(tie), tie[0]["severity"], tie[0]["kind"]), (1, "P1", "data"))
        with mock.patch.object(rv, "ensure_hourly", return_value={}):
            fl = rv.sec_flags(DAY, {"books": bk, "system": {}})
        self.assertIn("book:dark-named", {f["fingerprint"] for f in fl["flags"]})

    def test_a_running_tests_own_end_date_maps_itself(self):
        # R-261229-17 / -19: SPORTS_NIGHT_UNTIL flagged on 12/29 as PRECIP_DAYS_PULL_UNTIL had on 12/23,
        # each answered by hand with one more name in BOOK_KEYS_KNOWN
        self.config(dict(self.CFG, **{"code:SPORTS_NIGHT_UNTIL": "2027-01-13", "code:FOO_PILOT_UNTIL": "2099-01-01",
                                      "code:SPORTS_NIGHT_ENABLE": "x", "code:LATE_FOO_UNTIL": "2027-02-01"}))
        bk = self.books()
        self.assertEqual(sorted(u["key"] for u in bk["unmapped"]),
                         ["FOO_PILOT_UNTIL", "LATE_FOO_UNTIL", "SPORTS_NIGHT_UNTIL"])
        end = rv.et_bounds(date(2027, 1, 13))[0]
        te = {"tests": [{"key": "sports-night", "label": "Sports ladders", "until": end},
                        {"key": "tox-halve", "label": "Halving", "until": end}, {"key": "cheap", "label": "Cheap"}],
              "ends": [{"key": "late-foo", "label": "Late foo", "until": rv.et_bounds(date(2027, 2, 2))[0]}]}
        fl = {f["fingerprint"]: f for f in rv.book_flags(DAY, {"books": bk, "tests": te})
              if f["fingerprint"].startswith("book:unmapped")}
        # the same words and another day is still a flag, and says what section 1c has
        self.assertEqual(sorted(fl), ["book:unmapped-foo-pilot-until", "book:unmapped-late-foo-until"])
        self.assertIn("section 1c: Late foo ends Feb 1 ET", fl["book:unmapped-late-foo-until"]["evidence"][0])
        self.assertEqual(fl["book:unmapped-foo-pilot-until"]["evidence"], ["FOO_PILOT_UNTIL = 2099-01-01"])
        L = []
        rv._ev_books({"books": bk, "tests": te}, L.append)
        md = "\n".join(L)
        self.assertIn("Running tests' own end dates (section 1c): `SPORTS_NIGHT_UNTIL` = 2027-01-13 (Sports ladders).", md)
        # no section 1c, or a failed one: every key stands
        for x in (None, {"error": "x"}):
            self.assertEqual(len(rv.test_end_keys(bk, x)[1]), 3)
        # an end written as a time reads as the ET day it falls on
        got = rv.test_end_keys({"unmapped": [{"key": "SPORTS_NIGHT_UNTIL", "value": "2027-01-13 05:00:00+00:00"},
                                             {"key": "SPORTS_NIGHT_UNTIL", "value": "None"}]}, te)
        self.assertEqual(([u["test"] for u in got[0]], len(got[1])), (["Sports ladders"], 1))

    def test_the_dated_tests_ends_are_the_bots_own_keys(self):
        # sec_tests carries each dated report's end even after its row stops showing, under words its key has
        import imm_precip_pull_report as pull
        import imm_sports_night_report as night
        ends = [rv._test_end(m) for m in (pull, night)]
        bk = {"unmapped": [{"key": "PRECIP_DAYS_PULL_UNTIL", "value": "2027-01-21"},
                           {"key": "SPORTS_NIGHT_UNTIL", "value": "2027-01-13"}]}
        self.assertEqual([(u["key"], u["test"]) for u in rv.test_end_keys(bk, {"tests": [], "ends": ends})[0]],
                         [("PRECIP_DAYS_PULL_UNTIL", pull.LABEL), ("SPORTS_NIGHT_UNTIL", night.LABEL)])

    def test_time_of_day_rewards_fills_and_carry(self):
        os.makedirs(os.path.dirname(rv.hourly_path(DAY.isoformat())), exist_ok=True)
        with open(rv.hourly_path(DAY.isoformat()), "w", encoding="utf-8", newline="") as fh:
            fh.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\n"
                     "KXOTHER,2,1.5,10,700,7,3\nKXOTHER,13,3.5,10,500,5,1\n")
        fills = [{"ts": _ts(DAY, 2), "fill_id": "a", "ticker": "KXOTHER-1-T1", "our_book_side": "bid",
                  "yes_price_cents": 40.0, "count": 10.0},
                 {"ts": _ts(DAY, 13), "fill_id": "b", "ticker": "KXOTHER-1-T1", "our_book_side": "ask",
                  "yes_price_cents": 50.0, "count": 4.0}]
        for u in rv.utc_dates(DAY):
            self.jsonl(f"fills_{u}.jsonl", [f for f in fills if
                                            datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat() == u])
        rows = {"KXOTHER-1-T1": dict(zip(rv.DAY_FIELDS, _row(rew=5, pnl=1.0, cr=0.3, mk1=45)))}
        with mock.patch.object(rv, "ensure_hourly", return_value={}):
            td = rv.time_of_day(DAY, rows)
        b = {x["block"]: x for x in td["blocks"]}
        self.assertEqual((b["00-07"]["rew"], b["00-07"]["trading"], b["00-07"]["fills"], b["00-07"]["size"]),
                         (1.5, 0.5, 1, 3.0))                      # bought 10 at 40c, marked 45c
        self.assertEqual((b["12-17"]["rew"], b["12-17"]["trading"], b["12-17"]["cts"]), (3.5, 0.2, 4))  # sold 4 at 50c
        self.assertEqual((b["07-12"]["fills"], b["17-24"]["rew"]), (0, 0.0))
        self.assertEqual((td["carry"], td["unplaced"], td["rew_hours"], td["rew_archive"]), (0.3, 0.0, 5.0, 5.0))

    def test_the_nights_row_split_beside_its_own_email(self):
        # Jack 2026-12-08: "Yes, build it". The row is the family's ET day at midnight marks; the 12/07
        # review called it "the night" (-$27.55) while the night's 07:15 email read +$34.70
        rows = dict(self.rows)
        rows["KXNIGHT-26X-A"] = _row(rew=2, pnl=0.2, cr=-0.5, mk1=45)     # bought 10 at 40c in the window,
        rows["KXNIGHT-26X-B"] = _row(rew=1, pnl=-60, cr=-20, mk1=60)      # sold 4 at 50c by day; sold 100 at 20c
        self.archive(DAY, rows)
        fills = [{"ts": _ts(DAY, 2), "fill_id": "a", "ticker": "KXNIGHT-26X-A", "our_book_side": "bid",
                  "yes_price_cents": 40.0, "count": 10.0},
                 {"ts": _ts(DAY, 13), "fill_id": "b", "ticker": "KXNIGHT-26X-A", "our_book_side": "ask",
                  "yes_price_cents": 50.0, "count": 4.0},
                 {"ts": _ts(DAY, 3), "fill_id": "c", "ticker": "KXNIGHT-26X-B", "our_book_side": "ask",
                  "yes_price_cents": 20.0, "count": 100.0},
                 {"ts": _ts(DAY, 3), "fill_id": "c", "ticker": "KXNIGHT-26X-B", "our_book_side": "ask",
                  "yes_price_cents": 20.0, "count": 100.0},                 # the sink's double write: once
                 {"ts": _ts(DAY, 4), "fill_id": "d", "ticker": "KXOTHER-1-T1", "our_book_side": "bid",
                  "yes_price_cents": 10.0, "count": 50.0}]                  # not the family's
        for u in rv.utc_dates(DAY):
            self.jsonl(f"fills_{u}.jsonl", [f for f in fills if
                                            datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat() == u])
        bk = self.books()
        n = next(r for r in bk["strategies"] if r["key"] == "nights")
        sp = n["split"]
        self.assertEqual((sp["window"], sp["rew"], sp["net"]), ("00:00-07:00", 3.0, n["day"]["net"]))
        self.assertEqual((sp["night_fills"], sp["n_night"]), (-39.5, 2))        # +0.50 and -40.00 at midnight
        self.assertEqual((sp["day_fills"], sp["n_day"], sp["carry"], sp["unplaced"]), (0.2, 1, -20.5, 0.0))
        self.assertIsNone(sp["email"])                                       # the email left no record
        self.assertEqual([(m["series"], m["night_net"]) for m in sp["past_bar"]], [("KXNIGHT", -36.5)])
        self.assertEqual([(m["series"], m["carry"]) for m in sp["carry_past_bar"]], [("KXNIGHT", -20.5)])
        txt = rv.nights_split_text(sp)
        self.assertIn("this row is the ET DAY marked at midnight, not the night", txt)
        self.assertIn("the 00:00-07:00 ET window's 2 fills at midnight marks -$39.50", txt)
        self.assertIn("left no record", txt)
        self.assertIn("**KXNIGHT -$36.50 PAST**", txt)
        self.assertIn("(carry, not this night): KXNIGHT -$20.50", txt)
        # the night's own email: its first record (a forced resend appends a second)
        self.jsonl(os.path.join("mlb_nights", "nights.jsonl"), [
            {"night": DAY.isoformat(), "at": "2026-11-24T12:15:03+00:00", "rew": 2.5, "pnl": -2.0, "net": 0.5,
             "fills": [{}, {}]},
            {"night": DAY.isoformat(), "at": "2026-11-24T18:00:00+00:00", "rew": 2.5, "pnl": -9.0, "net": -6.5},
            {"night": (DAY - timedelta(days=1)).isoformat(), "rew": 9, "pnl": 9, "net": 18}])
        sp = next(r for r in self.books()["strategies"] if r["key"] == "nights")["split"]
        self.assertEqual(sp["email"], {"at": "2026-11-24T12:15:03+00:00", "rew": 2.5, "pnl": -2.0, "net": 0.5,
                                       "fills": 2})
        self.assertEqual((sp["moved_after"], sp["rew_outside"]), (-37.5, 0.5))
        txt = rv.nights_split_text(sp)
        self.assertIn("The night's own email (07:15 ET) said +$0.50 (rewards +$2.50, trading -$2.00 at its "
                      "marks); the window's fills moved -$37.50 after it, and +$0.50 of the day's rewards came "
                      "outside the window.", txt)
        L = []
        rv._ev_books({"books": self.books()}, L.append)
        self.assertIn("Nights pilot, the day split:", "\n".join(L))
        # the email card and its text part carry it in one line
        ctx = {"day": DAY, "ev": {"books": self.books()}}
        line = ("the ET day at midnight marks, not the night; the night's 07:15 email +$0; its fills after -$38; "
                "earlier nights -$20; past the -$15 night bar: KXNIGHT -$36")
        self.assertIn(sr.esc(line), sr.render_books(ctx))
        self.assertIn("  " + line, "\n".join(sr.books_text(ctx)))
        # no split on another row, and a failed split is a line, never the section
        self.assertEqual(sr.nights_split_line({"key": "cheap"}), "")
        with mock.patch.object(rv, "nights_split", side_effect=ValueError("bad")):
            sp = next(r for r in self.books()["strategies"] if r["key"] == "nights")["split"]
        self.assertEqual(sp, {"error": "ValueError: bad"})
        self.assertIn("FAILED (ValueError: bad)", rv.nights_split_text(sp))

    def test_the_email_card_and_its_compact_form(self):
        bk = self.books()
        ctx = {"day": DAY, "ev": {"books": bk}}
        card = sr.render_books(ctx)
        self.assertIn("Every strategy", card)
        self.assertIn("<b>Nights pilot</b>", card)
        self.assertIn("since 11/23", card)
        self.assertIn("Everything else, by family", card)
        self.assertIn("All of it: +$17, the day's net to the cent.", card)
        self.assertIn("Not running:", card)
        ctx["books_compact"] = True
        small = sr.render_books(ctx)
        self.assertNotIn("Everything else, by family", small)
        self.assertIn("attached evidence pack (section 1b)", small)
        self.assertLess(len(small), len(card))
        txt = "\n".join(sr.books_text(ctx))
        self.assertIn("- Nights pilot: +$2 / +$3 / +$3 since 11/23 (2 markets; rewards +$3, trading -$1)", txt)
        self.assertIn("All of it: +$17, the day's net.", txt)
        bad = dict(bk, tie=dict(bk["tie"], ok=False, net=1.0))
        self.assertIn("not the day", sr.render_books({"day": DAY, "ev": {"books": bad}}))
        self.assertEqual(sr.render_books({"day": DAY, "ev": {}}), "")
        self.assertIn("did not build", sr.render_books({"day": DAY, "ev": {"books": {"error": "x"}}}))

    def test_collect_wires_it_and_the_switch_turns_it_off(self):
        with mock.patch.object(rv, "ensure_hourly", return_value={}), \
                mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["books"])
            self.assertTrue(ev["books"]["tie"]["ok"])
            md = open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8").read()
            self.assertIn("## 1b. Every strategy", md)
            self.assertNotIn("Section 1b. Every strategy FAILED TO RENDER", md)
            with mock.patch.dict(os.environ, {"IMM_REVIEW_BOOKS": "0"}):
                self.assertNotIn("books", rv.collect(DAY, bootstrap_days=0, only=["books"]))

    def test_a_period_stopping_at_the_day_start_is_not_in_it(self):
        s, e = rv.et_bounds(DAY)
        self.assertFalse(rv._covers((s - 86400, s), DAY))          # periods stop at 05:00Z, 00:00 ET
        self.assertTrue(rv._covers((s - 86400, s + 1), DAY))
        self.assertTrue(rv._covers((None, None), DAY))
        self.assertFalse(rv._covers((e, None), DAY))                # starts as the day ends

    def test_the_cheap_report_fields_reach_the_monitor_line(self):
        self.write("cheap_report.json", json.dumps({"days": {DAY.isoformat(): {
            "rewards": 3.79, "fill_cost": 1.5, "markets": 28, "by_ticker": {"X": 1.0}}}}))
        mons = {m["monitor"]: m for m in rv.sec_monitors(DAY)["monitors"]}
        self.assertEqual(mons["cheap-side books"]["fields"], {"rewards": 3.79, "fill_cost": 1.5, "markets": 28})


class DiskRunwayTests(Base):
    """The machine line's days to full (11/30): the 11/29 pack divided free space by
    the folder's GROSS writes and said 53 days, leaving out what retention gives
    back each night and what the rest of the disk does."""

    TODAY = date(2026, 11, 30)

    def _machine(self, free=100.0, gross=2.0, comp=1.5, days_back=36):
        plain = {(self.TODAY - timedelta(days=i)).isoformat(): comp for i in range(days_back)}
        return {"disk_free_gb": free, "disk_total_gb": 500.0, "status_dir_gb": 90.0, "growth_gb_day": gross,
                "compressible_gb_day": comp, "compressible_gb_by_day": plain}

    def _hist(self, other_per_day=0.0, n=4):
        """n collects a day apart: (ts, free, total, folder), the rest of the disk
        (total - free - folder) moving other_per_day a day."""
        t0 = _ts(self.TODAY) - n * 86400
        return [(t0 + i * 86400, 500.0 - 90.0 - (300.0 + other_per_day * i), 500.0, 90.0) for i in range(n)]

    def test_retention_is_counted_and_the_gross_rate_is_not_the_runway(self):
        m = self._machine()
        rt = {"cutoff_days": 35, "lifetime_gz_ratio": 0.15}
        r = rv.disk_runway(m, rt, self._hist(0.0), today_utc=self.TODAY)
        # each night gives back 85% of a 1.5 GB day: the folder nets 2.0 - 1.275 = 0.725 GB a day
        self.assertAlmostEqual(r["folder_net_gb_day_7d"], 0.725, delta=0.006)
        self.assertAlmostEqual(r["folder_net_gb_day_steady"], 0.725, delta=0.006)
        self.assertEqual(r["days_to_full"], 138)                 # 100 / 0.725, not 100 / 2.0 = 50
        self.assertEqual(r["other_gb_day"], 0.0)
        self.assertEqual(r["runway_basis"], "modelled")
        line = rv._runway_text(dict(m, **r))
        self.assertIn("~138 days to full (MODELLED", line)
        self.assertIn("gives back 85% of each day once it is 35 days old", line)

    def test_the_rest_of_the_disk_counts_only_when_it_grows(self):
        m = self._machine()
        rt = {"cutoff_days": 35, "lifetime_gz_ratio": 0.15}
        grow = rv.disk_runway(m, rt, self._hist(1.0), today_utc=self.TODAY)
        self.assertAlmostEqual(grow["other_gb_day"], 1.0, places=2)
        self.assertEqual(grow["days_to_full"], 58)               # 100 / 1.725
        shrink = rv.disk_runway(m, rt, self._hist(-1.0), today_utc=self.TODAY)
        self.assertAlmostEqual(shrink["other_gb_day"], -1.0, places=2)
        self.assertEqual(shrink["days_to_full"], 138)            # a shrinking rest never lengthens it
        few = rv.disk_runway(m, rt, self._hist(1.0, n=2), today_utc=self.TODAY)
        self.assertIsNone(few["other_gb_day"])
        self.assertIn("not known yet (2 collects", rv._runway_text(dict(m, **few)))

    def test_night_one_takes_the_backlog_and_bigger_days_age_out_later(self):
        rt = {"cutoff_days": 35, "lifetime_gz_ratio": 0.15}
        m = self._machine(free=10.0, gross=2.0, comp=1.5)
        base = rv.disk_runway(m, rt, [], today_utc=self.TODAY)
        m2 = self._machine(free=10.0, gross=2.0, comp=1.5)
        m2["compressible_gb_by_day"]["2026-09-01"] = 8.0         # long past the cutoff, still plain
        backlog = rv.disk_runway(m2, rt, [], today_utc=self.TODAY)
        self.assertGreater(backlog["days_to_full"], base["days_to_full"])
        # small days aging out first: the next week nets more than the steady state
        m3 = self._machine(free=100.0, gross=2.0, comp=1.5)
        for i in range(30, 40):
            m3["compressible_gb_by_day"][(self.TODAY - timedelta(days=i)).isoformat()] = 0.5
        r3 = rv.disk_runway(m3, rt, [], today_utc=self.TODAY)
        self.assertGreater(r3["folder_net_gb_day_7d"], r3["folder_net_gb_day_steady"])

    def test_a_folder_that_gives_back_more_than_it_writes_is_over_a_year(self):
        r = rv.disk_runway(self._machine(gross=1.0, comp=1.5), {"cutoff_days": 35, "lifetime_gz_ratio": 0.15},
                           [], today_utc=self.TODAY)
        self.assertIsNone(r["days_to_full"])
        self.assertIn("over a year to full", rv._runway_text(dict(self._machine(), **r)))
        self.assertEqual(rv.disk_runway({"disk_free_gb": None}, {}, []), {})
        self.assertIn("runway model FAILED (KeyError: 'x')",
                      rv._runway_text({"runway_error": "KeyError: 'x'", "growth_gb_day": 2.0}))

    def test_machine_state_counts_what_retention_compresses_and_the_history_reads_old_packs(self):
        self.write("orders_2026-11-23.jsonl", "x" * 3000)              # an ALLOW sink, plain
        self.write("orders_2026-10-01.jsonl.gz", "x" * 100)            # already compressed
        self.write("book_depth/book_depth_2026-11-23_ab.jsonl.gz", "x" * 5000)   # gzipped when written
        self.write("notes_2026-11-23.jsonl", "x" * 700)               # not retention's
        du = mock.Mock(total=500e9, used=400e9, free=100e9)
        with mock.patch.object(rv.shutil, "disk_usage", return_value=du):
            m = rv.machine_state(DAY)
        self.assertEqual(m["compressible_gb_by_day"], {"2026-11-23": 0.0})     # 3,000 bytes, rounded
        self.assertEqual((m["disk_free_gb"], m["growth_gb_day"], m["compressible_gb_day"]), (100.0, 0.0, 0.0))
        self.assertIn("days_to_full_gross", m)                     # the old rule, kept as an input only
        self.assertNotIn("days_to_full", m)                        # disk_runway sets it, in the system section
        now = _ts(DAY + timedelta(days=1), 4, 30)
        for i, free in enumerate((104.0, 103.0, 102.0)):
            d = DAY - timedelta(days=3 - i)
            p = os.path.join(self.review, d.isoformat(), "evidence.json")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                json.dump({"generated": now - (3 - i) * 86400,
                           "system": {"machine": {"disk_free_gb": free, "disk_total_gb": 500.0,
                                                  "status_dir_gb": 50.0}}}, fh)
        old = os.path.join(self.review, "2026-10-01", "evidence.json")
        os.makedirs(os.path.dirname(old), exist_ok=True)
        with open(old, "w") as fh:                                     # outside the 8 days: left out
            json.dump({"generated": now - 60 * 86400, "system": {"machine": {
                "disk_free_gb": 1.0, "disk_total_gb": 500.0, "status_dir_gb": 1.0}}}, fh)
        hist = rv.disk_history({"disk_free_gb": 101.0, "disk_total_gb": 500.0, "status_dir_gb": 50.0}, now=now)
        self.assertEqual([h[1] for h in hist], [104.0, 103.0, 102.0, 101.0])
        r = rv.disk_runway(dict(m, disk_free_gb=101.0), {"cutoff_days": 35}, hist, today_utc=DAY)
        self.assertAlmostEqual(r["other_gb_day"], 1.0, places=2)
        self.assertEqual(r["gz_ratio"], 0.15)                          # no manifest yet: the default


class HunkAgeTests(Base):
    """Uncommitted code aged by its hunks (11/30): a commit landed past the dirty tree
    rewrites the file, so the 11/29 pack called incentive_mm.py's 11/26-11/29
    changes 6 hours old and the review left them out of its commit plan."""

    DIFF = ("diff --git a/incentive_mm.py b/incentive_mm.py\n"
            "index 1..2 100644\n--- a/incentive_mm.py\n+++ b/incentive_mm.py\n"
            "@@ -100,0 +101,2 @@ def f():\n+# WAVE UNWIND FROM 100 CONTRACTS (Jack 2026-11-28)\n"
            "+WAVE_UNWIND_MIN_CONTRACTS = 100.0\n"
            "@@ -200 +202 @@ def g():\n--- an old comment line that starts with two dashes\n"
            "+-- its replacement\n\\ No newline at end of file\n"
            "diff --git a/new_tool.py b/new_tool.py\nnew file mode 100644\n--- /dev/null\n+++ b/new_tool.py\n"
            "@@ -0,0 +1 @@\n+x = 1\n")

    def test_hunks_keep_their_fingerprint_when_lines_shift(self):
        h = rv.diff_hunks(self.DIFF)
        self.assertEqual(sorted(h), ["incentive_mm.py", "new_tool.py"])
        fps = [x[0] for x in h["incentive_mm.py"]]
        self.assertEqual(len(fps), 2)
        self.assertEqual(h["incentive_mm.py"][1][1], ["-- an old comment line that starts with two dashes"])
        self.assertEqual(h["incentive_mm.py"][1][2], ["-- its replacement"])
        shifted = rv.diff_hunks(self.DIFF.replace("@@ -100,0 +101,2 @@", "@@ -140,0 +141,2 @@"))
        self.assertEqual([x[0] for x in shifted["incentive_mm.py"]], fps)

    def test_first_seen_survives_and_the_mtime_is_only_a_floor(self):
        h = rv.diff_hunks(self.DIFF)
        now = 1_000_000.0
        per, state = rv.hunk_ages(h, {}, now, {"incentive_mm.py": now - 3600, "new_tool.py": now - 7200})
        self.assertEqual(per["incentive_mm.py"], {"oldest_h": 1.0, "newest_h": 1.0, "hunks": 2})
        later = now + 3 * 86400
        # a landing rewrote the file a minute ago; the hunks keep their first sighting
        per2, state2 = rv.hunk_ages(h, state, later, {"incentive_mm.py": later - 60})
        self.assertEqual(per2["incentive_mm.py"]["oldest_h"], 73.0)
        self.assertEqual(state2, state)
        # a new edit is a new hunk: newest resets, oldest stands; a committed hunk drops out
        h3 = rv.diff_hunks(self.DIFF.replace("+-- its replacement", "+-- edited again"))
        per3, state3 = rv.hunk_ages(h3, state2, later, {"incentive_mm.py": later - 60, "new_tool.py": later})
        self.assertEqual((per3["incentive_mm.py"]["oldest_h"], per3["incentive_mm.py"]["newest_h"]), (73.0, 0.0))
        self.assertEqual(len(state3), 3)

    def test_a_backup_dates_a_hunk_it_already_held(self):
        bdir = os.path.join(self.review, "uncommitted_backups", "2026-11-28")
        os.makedirs(bdir)
        with open(os.path.join(bdir, "incentive_mm.py.diff"), "w") as fh:     # -U3, other line numbers
            fh.write("diff --git a/incentive_mm.py b/incentive_mm.py\n--- a/incentive_mm.py\n+++ b/incentive_mm.py\n"
                     "@@ -95,6 +95,8 @@\n ctx\n ctx\n+# WAVE UNWIND FROM 100 CONTRACTS (Jack 2026-11-28)\n"
                     "+WAVE_UNWIND_MIN_CONTRACTS = 100.0\n ctx\n")
        now = os.path.getmtime(os.path.join(bdir, "incentive_mm.py.diff")) + 47 * 3600
        backups = rv.hunk_backups()
        self.assertEqual(len(backups), 1)
        per, _ = rv.hunk_ages(rv.diff_hunks(self.DIFF), {}, now, {"incentive_mm.py": now - 600}, backups)
        self.assertEqual(per["incentive_mm.py"]["oldest_h"], 47.0)      # the backup's time, not the mtime
        self.assertEqual(per["incentive_mm.py"]["newest_h"], 0.2)       # the other hunk: not in the backup

    def test_uncommitted_code_and_its_flag_read_the_hunk_ages(self):
        with open(os.path.join(self.root, "incentive_mm.py"), "w") as fh:
            fh.write("import os\n")
        uc = rv.uncommitted_code([("M", "incentive_mm.py", 0.2)], [], {"incentive_mm.py": (102, 21)},
                                 hunks={"incentive_mm.py": {"oldest_h": 101.0, "newest_h": 20.0, "hunks": 20}})
        self.assertEqual(uc["bot_oldest_h"], 101.0)
        self.assertEqual((uc["bot"][0]["age_h"], uc["bot"][0]["oldest_h"]), (20.0, 101.0))
        cf = rv.code_flags({"uncommitted_code": uc})[0]
        self.assertEqual(cf["severity"], "P1")
        self.assertIn("incentive_mm.py +102/-21, uncommitted for 101h (newest change 20h ago)", cf["evidence"])
        self.assertEqual(rv._age_note("incentive_mm.py", 0.2, {"incentive_mm.py": {
            "oldest_h": 101.0, "newest_h": 20.0, "hunks": 20}}), "oldest change 101h, newest 20h, 20 hunks")
        self.assertEqual(rv._age_note("tool.py", 30.0, {}), "30h old by mtime")


class TaskScriptTests(Base):
    """Untracked scripts that scheduled tasks run (11/30: imm_dashboard_serve.py and
    pvd_relight_lift.py ran from tasks, neither in git, and no check named them)."""

    def test_task_scripts_follow_one_wrapper_and_stay_in_the_repo(self):
        for name, text in (("pvd_relight_lift.py", "import replace_retry\n"), ("inner.py", "x = 1\n"),
                           ("run_wrapper.ps1", '& $Python "$Repo\\inner.py" --live\n# not.a.py.file\n')):
            with open(os.path.join(self.root, name), "w") as fh:
                fh.write(text)
        lift = os.path.join(self.root, "pvd_relight_lift.py")
        wrap = os.path.join(self.root, "run_wrapper.ps1")
        tasks = [{"n": "KL pvd relight-lift", "a": f'cmd.exe /c "set X=1&& "C:\\py\\python.exe" "{lift}" w1111"'},
                 {"n": "KL wrapped", "a": f"powershell.exe -File {wrap}"},
                 {"n": "KL elsewhere", "a": "C:\\elsewhere\\x.py"}]
        rows = rv.task_scripts(tasks)
        self.assertEqual([(r["task"], r["script"], r["via"]) for r in rows],
                         [("KL pvd relight-lift", "pvd_relight_lift.py", None),
                          ("KL wrapped", "run_wrapper.ps1", None),
                          ("KL wrapped", "inner.py", "run_wrapper.ps1")])
        uc = rv.uncommitted_code([], ["pvd_relight_lift.py", "inner.py"], {}, task_scripts=rows)
        self.assertEqual([(s["path"], s["tasks"]) for s in uc["untracked_task_scripts"]],
                         [("inner.py", ["KL wrapped"]), ("pvd_relight_lift.py", ["KL pvd relight-lift"])])
        cf = rv.code_flags({"uncommitted_code": uc})
        self.assertEqual(len(cf), 1)                         # no dirty file at all, still raised
        self.assertIn("2 untracked script(s) scheduled tasks run", cf[0]["title"])

    def test_an_untracked_module_brings_its_untracked_test(self):
        for name, text in (("tool.py", "import newmod\n"), ("newmod.py", ""), ("test_newmod.py", "")):
            with open(os.path.join(self.root, name), "w") as fh:
                fh.write(text)
        uc = rv.uncommitted_code([("M", "tool.py", 30.0)], ["newmod.py", "test_newmod.py"], {})
        self.assertEqual(uc["untracked_imported"][0]["tests"], ["test_newmod.py"])
        self.assertIn("its test test_newmod.py is untracked too", " ".join(rv.code_flags(
            {"uncommitted_code": uc})[0]["evidence"]))


TARGET_BOT = '''import os
from datetime import datetime, timezone


def _series_block_default():
    """the bot's default series block patterns"""
    return ("KX30YMORTW,"
            "KXOTHER[A-Z]+")


# REJECTED and why: KXUSOPENPRICE (live resale-ticket feed, matchup news), KXDDR5EMS/MS (Ornn
# daily prints -> knowable monthly drift, busy book, the GPU-class capacity call), KXUE
SCAN_EXCLUDE_PREFIXES = tuple(p for p in os.environ.get(
    "IMM_SCAN_EXCLUDE_PREFIXES",
    "KXBTC,KXDDR5,KXUE,"
    ).split(",") if p)
NAMED_EVENTS: Dict[str, Tuple[float, datetime, int, int]] = {
    # event ticker: (size multiple, stop UTC, price min c, price max c)
    "KX30YMORTW-26DEC03": (
        3.0, datetime(2026, 12, 3, 16, 59, tzinfo=timezone.utc), 1, 99),
    "KXMASHAM-26DEC18": (
        2.0, datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc),
        PRICE_MIN_CENTS, PRICE_MAX_CENTS),
}
'''


class TargetCheckTests(Base):
    """12/03 (the 12/02 review, Jack: "Also fix the review"): two of that email's three
    decision cards were wrong about their target -- DDR5 "nobody decided" (rejected by
    the bot on 9/02), and the mortgage weekly's named-events row (it stopped that day,
    and the series stays pattern-blocked)."""

    PUT = datetime(2026, 12, 3, 10, 5, tzinfo=timezone.utc)      # when the 12/02 review put its plans

    def setUp(self):
        super().setUp()
        import imm_ideas
        with open(os.path.join(self.root, "incentive_mm.py"), "w", encoding="utf-8") as fh:
            fh.write(TARGET_BOT)
        p = mock.patch.object(imm_ideas, "BOT_SRC", os.path.join(self.root, "incentive_mm.py"))
        p.start()
        self.addCleanup(p.stop)
        self.write("dashboard/cache/unquoted_tape.json", json.dumps(
            {"meta": {"KXDDR5MS": {"live": "Ornn"}, "KXDDR5EMS": {"live": "Ornn"}}}))

    def ids(self, text, now=None):
        return [c["id"] for c in rv.target_checks(text, {}, now or self.PUT)]

    def test_the_12_02_ddr5_card_is_stopped(self):
        text = ('Add "KXDDR5MS" and "KXDDR5EMS" to the "series" list in '
                'run-logs/incentive-mm/extra_allow_series.json. Enrol KXDDR5MS and KXDDR5EMS at x1?')
        checks = rv.target_checks(text, {}, self.PUT)
        self.assertEqual([c["id"] for c in checks], ["stopped:KXDDR5MS", "stopped:KXDDR5EMS"])
        msg = checks[0]["msg"]
        for want in ("scan exclusion list (KXDDR5)", "live source (Ornn)", "incentive_mm.py:", "knowable monthly drift"):
            self.assertIn(want, msg)
        # through plan_checks, as `put findings.json` runs it; checks_ok answers it
        f = {"fingerprint": "missed:ddr5", "plan": {"change": text}}
        self.assertEqual([c["id"] for c in rv.plan_checks({"findings": [f]})],
                         ["stopped:KXDDR5MS", "stopped:KXDDR5EMS"])
        f["plan"]["checks_ok"] = {"stopped:KXDDR5MS": "x", "stopped:KXDDR5EMS": "x"}
        self.assertEqual(rv.plan_checks({"findings": [f]}), [])

    def test_a_clean_enrolment_and_a_pattern_block(self):
        self.assertEqual(self.ids("Add KXOAIPERSONALAGENT to extra_allow_series.json at x1"), [])
        self.assertEqual(self.ids("Re-open KXOTHERX through the allowlist"), ["stopped:KXOTHERX"])
        self.assertEqual(self.ids("Size KXDDR5MS down by half"), [])            # not an enrolment

    def test_a_held_one_person_series_is_flagged_for_the_main_strategy_only(self):
        # 12/10 (Jack: "its ok for overnight/cheap books to suggest this, but dont suggest this
        # for main IMM strategy"): the 12/08 card "Add KXTRUMPMEETM to extra_allow_series.json"
        self.write("info_risk_verdicts.json", json.dumps({"series": {
            "KXTRUMPMEETM": {"verdict": "hold", "kind": "a pick", "why": 'a "who" market'},
            "KXKEPT": {"verdict": "hold", "kind": "a pick"},
            "KXOAIPERSONALAGENT": {"verdict": "open"}}}))
        self.write("info_risk_keep.json", json.dumps({"series": {"KXKEPT": {"why": "Jack's keep"}}}))
        checks = rv.target_checks("Add KXTRUMPMEETM to extra_allow_series.json at x1 for 14 days", {}, self.PUT)
        self.assertEqual([c["id"] for c in checks], ["info-risk-held:KXTRUMPMEETM"])
        self.assertIn('(a pick: a "who" market): one person decides or announces it', checks[0]["msg"])
        self.assertIn("don't suggest it for the main IMM strategy", checks[0]["msg"])
        self.assertEqual(self.ids("Add KXKEPT to extra_allow_series.json"), [])               # Jack kept it
        self.assertEqual(self.ids("Add KXOAIPERSONALAGENT to extra_allow_series.json"), [])   # open
        # a nights or cheap-book plan may name it; a plan that takes it out is no check
        self.assertEqual(self.ids("Add KXTRUMPMEETM to IMM_ASTEST_MLB_SERIES: quote it 00-07 ET only"), [])
        self.assertEqual(self.ids("Enrol KXTRUMPMEETM in the cheap-book trial"), [])
        self.assertEqual(self.ids("Remove KXTRUMPMEETM from extra_allow_series.json"), [])
        with mock.patch.dict(os.environ, {"IMM_INFO_RISK_KEEP": "KXTRUMPMEETM"}):
            self.assertEqual(self.ids("Add KXTRUMPMEETM to extra_allow_series.json"), [])

    def test_the_12_02_mortgage_card_targets_a_row_that_ends(self):
        text = ("In incentive_mm.py's NAMED_EVENTS table, change the KX30YMORTW row from x3 to x1 dark all day, "
                "from the Dec 10 weekly. Keep the Dec 3 event untouched: it closes today.")
        checks = rv.target_checks(text, {}, self.PUT)
        self.assertEqual([c["id"] for c in checks], ["named-event:KX30YMORTW"])
        self.assertIn("KX30YMORTW-26DEC03 (x3) stops 12-03 16:59Z", checks[0]["msg"])
        self.assertIn("blocked by the bot's pattern KX30YMORTW", checks[0]["msg"])
        # three days earlier the row still ran for days: nothing to flag
        self.assertEqual(self.ids(text, datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)), [])

    def test_a_named_event_plan_with_no_row(self):
        self.assertEqual(self.ids("Take KXFOO out of the named-events table"), ["named-event:KXFOO"])
        self.assertEqual(self.ids("Add KXFOO-26DEC10 to NAMED_EVENTS at x2"), [])      # adding: no row yet
        self.assertEqual(self.ids("KXMASHAM named event: halve it"), [])               # runs past a day

    def test_the_missed_lines_carry_the_stop(self):
        cf = {"top_estimated": [{"event": "KXDDR5MS-27DEC", "series": "KXDDR5MS", "reason": "not in allowlist"},
                                {"event": "KXOAIPERSONALAGENT-27JAN01", "series": "KXOAIPERSONALAGENT",
                                 "reason": "not in allowlist"}],
              "whole_day": {"top": [{"event": "KXDDR5EMS-27DEC", "reason": "not in allowlist"}]}}
        info = rv.attach_stops(cf)
        self.assertEqual((info["series"], info["stopped"]), (3, 2))
        self.assertIn("scan exclusion list (KXDDR5)", cf["top_estimated"][0]["stop"])
        self.assertIsNone(cf["top_estimated"][1]["stop"])
        self.assertIn("live source (Ornn)", cf["whole_day"]["top"][0]["stop"])
        self.assertIn("STOPPED BY THE BOT OR JACK", rv._stop_txt(cf["top_estimated"][0]))
        self.assertEqual(rv._stop_txt(cf["top_estimated"][1]), "")

    def test_each_row_takes_the_stop_of_its_own_verdict(self):
        # R-261209-05 (Jack 2026-12-10: "do the housekeeping"): KXCPI-27JAN blocked under
        # Jack's CPI stop beside KXCPI-27MAY quoted off the far-CPI fair -- one series, two
        # verdicts; the first row no longer speaks for both, in either order
        for first in ("under payout floor", "blocklisted"):
            other = "blocklisted" if first != "blocklisted" else "under payout floor"
            cf = {"top_estimated": [{"event": "KXOTHERX-27MAY", "series": "KXOTHERX", "reason": first},
                                    {"event": "KXOTHERX-27JAN", "series": "KXOTHERX", "reason": other}],
                  "whole_day": {"top": [{"event": "KXOTHERX-27FEB",
                                         "reason": "far CPI: no fair (fair file 99 min old)"}]}}
            with mock.patch.dict(os.environ, {"IMM_GAPS_FAR_CPI": "1"}):
                info = rv.attach_stops(cf)
            self.assertEqual((info["series"], info["stopped"]), (1, 1))
            by = {x["reason"]: x["stop"] for x in cf["top_estimated"]}
            self.assertIn("blocked in the bot (pattern KXOTHER[A-Z]+)", by["blocklisted"])
            self.assertIsNone(by["under payout floor"])
            self.assertIsNone(cf["whole_day"]["top"][0]["stop"])


PL_NOW = datetime(2026, 12, 5, 9, 30, tzinfo=timezone.utc).timestamp()      # 04:30 ET 12/05, the 12/04 review
PL_END = datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc).timestamp()       # the ISM boost's end, 12-06 00:00 ET


def _programs_1205(shift: float = 0.0) -> dict:
    """reward_programs.json for the 12/05 cases as the live file held them (ISM's and South Africa's
    records as written, to the second; OpenAI's ladder simplified), moved by `shift` seconds."""
    iso = lambda t: datetime.fromtimestamp(t + shift, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ts = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()

    def rec(periods, reward):
        ps = [[iso(ts(a) if isinstance(a, str) else a), iso(ts(b) if isinstance(b, str) else b), False]
              for a, b in periods]
        return {"start": ps[0][0], "end": ps[-1][1], "paid": False, "reward": reward, "periods": ps}

    out = {}
    for i in range(15):          # ISM services: a $300 listing boost, after one $1,500 October program
        out[f"KXUSISMSERV-27JAN07-T5{i:02d}"] = rec([("2026-12-04T18:01:19Z", "2026-12-06T05:00:00Z")], 200000)
        out[f"KXUSISMSERV-26NOV04-T5{i:02d}"] = rec([("2026-10-05T16:02:27.76729Z", "2026-10-11T03:59:59.999999Z")],
                                                   1000000)
    for i in range(10):          # South Africa's trade balance: its 2nd program since 9/30
        out[f"KXSATRADEBAL-26DEC31-T{i}"] = rec([("2026-12-01T20:00:52Z", "2026-12-06T05:00:00Z")], 800000)
        out[f"KXSATRADEBAL-26OCT30-T{i}"] = rec([("2026-09-30T17:02:12.98372Z", "2026-10-04T03:59:59.999999Z")],
                                                600000)
    weeks = [(PL_END + 3 * 86400 - (k + 1) * 7 * 86400, PL_END + 3 * 86400 - k * 7 * 86400) for k in reversed(range(10))]
    for m in ("27FEB01", "27APR01"):   # OpenAI's agent ladder, simplified: a program every week since 9/30
        out[f"KXOAIPERSONALAGENT-27JAN01-{m}"] = rec(weeks, 950000)
    return out


def _unquoted_1205(shift: float = 0.0) -> list:
    """The not-enrolled scan's rows for the same series (12/05's pools and x1)."""
    return [{"series": "KXUSISMSERV", "title": "United States ISM Services PMI", "fam": "Econ & rates",
             "pool": 205.84, "x1": 30.28, "x3": 67.04, "call": "ADD", "why": "monthly public data, makers +19.4c/ct",
             "end": PL_END + shift, "frequency": "monthly", "reason": "not in allowlist"},
            {"series": "KXSATRADEBAL", "title": "South Africa Trade Balance", "fam": "Econ & rates",
             "pool": 182.88, "x1": 7.46, "x3": 19.04, "call": "ADD WITH CARE", "why": "public data, thin tape",
             "end": PL_END + shift, "frequency": "monthly", "reason": "not in allowlist"},
            {"series": "KXOAIPERSONALAGENT", "title": "OpenAI personal agent", "fam": "Tech", "pool": 27.14,
             "x1": 6.2, "x3": 15.0, "call": "ADD", "why": "weekly, makers held up", "end": PL_END + 3 * 86400 + shift,
             "frequency": "weekly", "reason": "not in allowlist"}]


class ProgramLifeTests(Base):
    """12/05 (Jack: "Do this task here", on "Review: price enrolment ideas over the program's
    life"). The 12/04 review asked a yes for KXUSISMSERV at "+$18/day" off a $300 listing
    boost ending 12/06 05:00Z, its 2nd program since 10/05; the 12/01 review called
    KXSATRADEBAL "Saudi" (it is South Africa). The scans price today's pool only."""

    def seed(self, shift: float = 0.0, programs: bool = True):
        if programs:
            self.write("reward_programs.json", json.dumps(_programs_1205(shift)))
        with open(os.path.join(rv.CACHE_DIR, "api_unquoted.pkl"), "wb") as fh:
            pickle.dump({"at": PL_NOW + shift, "val": {"rows": _unquoted_1205(shift), "ctx": {"calls": {"ADD": 2}}}}, fh)
        return _unquoted_1205(shift)

    def md(self, cf):
        return rv.render_evidence({"day": DAY.isoformat(), "window_et": ["a", "b"], "generated": 0,
                                   "counterfactual": cf})

    def test_the_not_enrolled_list_ranks_by_x1_over_the_next_90_days(self):
        rows = self.seed()
        cf = {}
        cf["program_life"] = meta = rv.attach_program_life(cf, [], rows, now_ts=PL_NOW)
        top = cf["not_enrolled_top"]
        self.assertEqual([x["series"] for x in top], ["KXOAIPERSONALAGENT", "KXUSISMSERV", "KXSATRADEBAL"])
        self.assertEqual((meta["ranked_by"], meta["series"], meta["flagged"]), ("x1_90d", 3, 2))
        oai, ism, sa = top
        self.assertEqual((oai["x1_90d"], oai["x1_avg"], oai["life_flags"]), (6.2, 6.2, []))   # pays every day
        self.assertEqual((ism["x1_90d"], ism["x1_avg"]), (4.19, 3.96))         # $30.28/day today, under the bar
        self.assertEqual(sa["x1_90d"], 0.84)                                   # $7.46/day today
        self.assertAlmostEqual(ism["x1_left"], 30.28 * 19.5 / 24, delta=0.05)
        self.assertEqual(len(ism["life_flags"]), 2)                            # ends in 20h, paid 10%; a boost
        self.assertEqual(ism["life"]["history"]["programs"], 2)
        md = self.md(cf)
        self.assertIn('- KXSATRADEBAL "South Africa Trade Balance" (Econ & rates): pool $183/day, x1 now 7.46', md)
        self.assertNotIn("Saudi", md)
        self.assertIn("ranked by x1 over the NEXT 90 DAYS (12/05)", md)
        self.assertIn("Step 5's $5/day bar is on x1 90d", md)
        self.assertIn("x1 now 30.28 x3 67.04 $/day, x1 90d $4.19/day (avg $3.96), call ADD", md)
        self.assertIn("  - program: pays $206/day now until 12-06 00:00 ET (12-06 05:00Z), 20h left", md)
        self.assertIn("  - SHORT-LIVED: everything paying it now ends by 12-06 00:00 ET (12-06 05:00Z), 20h from now, "
                      "and it paid on only 10% of its last 61 days; today's $206/day is a short boost (~$28.51/day "
                      "over the next 90 days)", md)
        self.assertIn("Program life (12/05)", md)
        self.assertLess(md.index("KXOAIPERSONALAGENT \"OpenAI"), md.index("KXUSISMSERV \"United"))

    def test_a_boost_with_the_top_x1_today_still_shows_beside_its_90_days(self):
        rows = self.seed()
        cf = {}
        with mock.patch.object(rv, "NOT_ENROLLED_TOP_AVG", 1), mock.patch.object(rv, "NOT_ENROLLED_TOP_NOW", 1):
            cf["program_life"] = rv.attach_program_life(cf, [], rows, now_ts=PL_NOW)
        self.assertEqual([(x["series"], x["listed_for"]) for x in cf["not_enrolled_top"]],
                         [("KXOAIPERSONALAGENT", "x1 90d"), ("KXUSISMSERV", "x1 now")])
        self.assertIn("[listed for x1 now]", self.md(cf))

    def test_no_program_file_ranks_by_today_and_says_life_is_unknown(self):
        rows = self.seed(programs=False)
        cf = {}
        cf["program_life"] = meta = rv.attach_program_life(cf, [], rows, now_ts=PL_NOW)
        self.assertEqual((meta["error"], meta["ranked_by"]), ("reward_programs.json missing", "x1"))
        self.assertEqual([x["series"] for x in cf["not_enrolled_top"]],
                         ["KXUSISMSERV", "KXSATRADEBAL", "KXOAIPERSONALAGENT"])
        self.assertNotIn("life_txt", cf["not_enrolled_top"][0])
        md = self.md(cf)
        self.assertIn("ranked by x1 on TODAY's pool -- each series' program life is unknown this run "
                      "(reward_programs.json missing)", md)
        self.assertIn("  - program: [ends 12-06 00:00 ET (12-06 05:00Z), 20h left] (its history is unknown)", md)
        self.assertIn("UNKNOWN this run: reward_programs.json missing", md)
        # an unreadable file is the same: unknown, never "no program"
        self.write("reward_programs.json", "[]")
        meta = rv.attach_program_life({}, [], rows, now_ts=PL_NOW)
        self.assertEqual(meta["error"], "reward_programs.json is not a JSON object")

    def test_the_gap_lines_carry_their_end_and_the_series_history(self):
        self.seed()
        cf = {"top_estimated": [{"event": "KXUSISMSERV-27JAN07", "series": "KXUSISMSERV", "reason": "not in allowlist",
                                 "class": "not enrolled", "pool": 205.84, "est": 30.0, "est_adj": 21.6, "est_net": 18.0,
                                 "family": "Econ", "tax": 0.17, "n": 15, "n_est": 15, "title": "ISM services",
                                 "end": PL_END - 1800}],
              "top_unestimated_pool": [{"event": "KXNEW-1", "series": "KXNEW", "reason": "not in allowlist",
                                        "class": "not enrolled", "pool": 40.0, "n": 2, "title": "new", "end": None}]}
        cf["program_life"] = rv.attach_program_life(cf, [], None, now_ts=PL_NOW)
        self.assertNotIn("not_enrolled_top", cf)                              # no not-enrolled scan: no list
        self.assertTrue(cf["top_estimated"][0]["series_programs"].startswith("61d: 2 progs, 10% paid, $"))
        self.assertEqual(cf["top_unestimated_pool"][0]["series_programs"], "none on record")
        md = self.md(cf)
        self.assertIn("15/15 mkts read - ISM services [ends 12-05 23:30 ET (12-06 04:30Z), 19h left; series' programs "
                      "61d: 2 progs, 10% paid, $", md)
        self.assertIn("2 mkts - new [series' programs none on record]", md)

    def test_a_program_listed_since_the_file_was_written_comes_from_the_scan(self):
        rows = self.seed()
        rows.append({"series": "KXNEWBOOST", "title": "A new boost", "fam": "Other", "pool": 100.0, "x1": 9.0,
                     "x3": 20.0, "call": "ADD", "why": "w", "end": PL_NOW + 30 * 3600})
        cf = {}
        cf["program_life"] = rv.attach_program_life(cf, [], rows, now_ts=PL_NOW)
        new = next(x for x in cf["not_enrolled_top"] if x["series"] == "KXNEWBOOST")
        self.assertTrue(new["life"]["now"]["from_scan"])
        self.assertIn("(from the hourly scan: listed after reward_programs.json was written)", new["life_txt"])
        self.assertTrue(new["life_flags"][0].startswith("everything paying it now ends by"))
        self.assertNotIn("x1_avg", new)                                       # no history to average
        self.assertEqual(new["x1_90d"], 0.13)                                 # $9/day for 30h, then nothing known
        self.assertIn("x1 now 9.0 x3 20.0 $/day, x1 90d $0.13/day (no history to average), call ADD", self.md(cf))

    def test_the_counterfactual_section_carries_it(self):
        shift = time.time() - PL_NOW                                          # the cases, moved to now
        self.seed(shift)
        with open(os.path.join(rv.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": 1.0, "val": {"rows": [
                {"event": "KXUSISMSERV-27JAN07", "series": "KXUSISMSERV", "pool": 205.84, "est": 30.0, "n": 15,
                 "n_est": 15, "reason": "not in allowlist", "title": "ISM services", "end": PL_END + shift}],
                "ctx": {"programs": 1}}}, fh)
        cf = rv.sec_counterfactual(DAY)
        self.assertEqual(cf["program_life"]["ranked_by"], "x1_90d")
        self.assertEqual(cf["not_enrolled_top"][0]["series"], "KXOAIPERSONALAGENT")
        self.assertTrue(cf["top_estimated"][0]["series_programs"].startswith("61d: 2 progs"))
        json.dumps(cf)                                                        # evidence.json keeps it
        md = self.md(cf)
        self.assertIn('KXUSISMSERV "United States ISM Services PMI"', md)
        self.assertIn("SHORT-LIVED", md)

    def test_ideas_rows_carry_the_title_and_the_program(self):
        self.seed()
        idx = {"enroll": [{"series": "KXUSISMSERV", "title": "", "block": "all day", "pool": 205.84,
                           "period_end": datetime.fromtimestamp(PL_END, timezone.utc).isoformat()}],
               "ideas": [{"series": "KXOAIPERSONALAGENT", "title": "OpenAI personal agent", "block": "00-07",
                          "pool": 27.14}]}
        meta = rv.attach_idea_life(idx, now_ts=PL_NOW)
        self.assertEqual(meta["series"], 2)
        ism = idx["enroll"][0]
        self.assertEqual(ism["title"], "United States ISM Services PMI")       # from the not-enrolled scan
        self.assertTrue(ism["life"].startswith("SHORT-LIVED: to 12-06 00:00 ET (12-06 05:00Z), 20h; 61d: 2 progs"))
        self.assertEqual(idx["ideas"][0]["life_flags"], [])
        idx["program_life"] = meta
        out = []
        rv.render_ideas(idx, out.append)
        md = "\n".join(out)
        self.assertIn("| series | title | block ET |", md)
        self.assertIn("| program (MODELLED) |", md)
        self.assertIn("| KXUSISMSERV | United States ISM Services PMI | all day |", md)
        self.assertIn("| SHORT-LIVED: to 12-06 00:00 ET (12-06 05:00Z), 20h; 61d: 2 progs", md)
        self.assertIn("Program (12/05):", md)
        self.assertEqual(rv.attach_idea_life({}, now_ts=PL_NOW), {"as_of": PL_NOW, "series": 0})

    def test_the_plan_check_prices_an_enrolment_over_the_program_life(self):
        self.seed()
        now = datetime.fromtimestamp(PL_NOW, timezone.utc)
        ids = lambda t: [c["id"] for c in rv.target_checks(t, {}, now)]
        checks = rv.target_checks("Add KXUSISMSERV to extra_allow_series.json at x1", {}, now)
        self.assertEqual([c["id"] for c in checks], ["program-ends:KXUSISMSERV"])
        msg = checks[0]["msg"]
        self.assertEqual(msg, "KXUSISMSERV (United States ISM Services PMI): everything paying it now ends by 12-06 "
                              "00:00 ET (12-06 05:00Z), 20h from now, and it paid on only 10% of its last 61 days; "
                              "today's $206/day is a short boost (~$28.51/day over the next 90 days). Price the plan "
                              "on the next 90 days -- ~$28.51/day of listed pool: what pays now until it ends, then its "
                              "61-day average of $26.89/day -- not today's $/day, or say why it will keep paying")
        self.assertEqual(ids("Add KXOAIPERSONALAGENT to extra_allow_series.json at x1"), [])   # pays every day
        self.assertEqual(ids("Enrol KXSATRADEBAL at x1 with a release pause"), ["program-ends:KXSATRADEBAL"])
        self.assertEqual(ids("Remove KXUSISMSERV from extra_allow_series.json"), [])           # takes it out
        self.assertEqual(ids("Add KXNOSUCH to extra_allow_series.json"), ["program-ends:KXNOSUCH"])
        self.assertEqual(ids("Size KXUSISMSERV down by half"), [])                             # not an enrolment
        # two days on the boost has ended: nothing pays it now, and it is still flagged
        later = datetime.fromtimestamp(PL_NOW + 2 * 86400, timezone.utc)
        self.assertEqual([c["id"] for c in rv.target_checks("Add KXUSISMSERV to extra_allow_series.json", {}, later)],
                         ["program-ends:KXUSISMSERV"])

    def test_a_failure_is_its_own_line_and_never_takes_the_rest(self):
        self.seed()
        now = datetime.fromtimestamp(PL_NOW, timezone.utc)
        with mock.patch.object(rv, "program_end_checks", side_effect=RuntimeError("boom")):
            checks = rv.target_checks("Add KXUSISMSERV to extra_allow_series.json", {}, now)
        self.assertEqual([c["id"] for c in checks], ["program-ends:error"])
        self.assertIn("(RuntimeError: boom)", checks[0]["msg"])
        with open(os.path.join(rv.CACHE_DIR, "api_gaps.pkl"), "wb") as fh:
            pickle.dump({"at": 1.0, "val": {"rows": [], "ctx": {}}}, fh)
        with mock.patch.object(rv, "attach_program_life", side_effect=RuntimeError("boom")):
            cf = rv.sec_counterfactual(DAY)                                   # the section stands
        self.assertEqual(cf["program_life"], {"error": "RuntimeError: boom", "ranked_by": "x1"})
        self.assertEqual([x["series"] for x in cf["not_enrolled_top"]],
                         ["KXUSISMSERV", "KXSATRADEBAL", "KXOAIPERSONALAGENT"])   # today's x1, as before 12/05
        self.assertNotIn("life_txt", cf["not_enrolled_top"][0])
        self.assertIn("ranked by x1 on TODAY's pool -- each series' program life is unknown this run "
                      "(RuntimeError: boom)", self.md(cf))

    def test_no_program_file_no_check_and_checks_ok_answers_it(self):
        self.seed(programs=False)
        now = datetime.fromtimestamp(PL_NOW, timezone.utc)
        self.assertEqual(rv.target_checks("Add KXUSISMSERV to extra_allow_series.json", {}, now), [])
        shift = time.time() - PL_NOW                                          # plan_checks runs at the clock's now
        self.seed(shift)
        f = {"fingerprint": "missed:ism", "plan": {"change": "Add KXUSISMSERV to extra_allow_series.json at x1"}}
        self.assertEqual([c["id"] for c in rv.plan_checks({"findings": [f]})], ["program-ends:KXUSISMSERV"])
        f["plan"]["checks_ok"] = {"program-ends:KXUSISMSERV": "the January print lists its own program"}
        self.assertEqual(rv.plan_checks({"findings": [f]}), [])


class PlanCheckTests(Base):
    """The mechanism checks on a plan (11/30): two of the 11/29 email's three plans
    would not have worked as written."""

    def setUp(self):
        super().setUp()
        self.archive(DAY, {"KXAAA-1-T1": _row(rew=50, pnl=-10)})
        with open(os.path.join(self.root, "incentive_mm.py"), "w") as fh:
            fh.write('RAIN_MONTHLY_SIZE_MULT = _env_float("IMM_RAIN_MONTHLY_SIZE_MULT", 15.0)\n'
                     'RAIN_MONTHLY_FLOOR_BOOST_MAX = _env_float("IMM_RAIN_MONTHLY_FLOOR_BOOST_MAX", 30.0)\n'
                     'UNTIL = os.environ.get("IMM_ASTEST_MLB_UNTIL", "2026-12-03T05:00:00+00:00")\n')

    def _ids(self, plan, **extra):
        return [c["id"] for c in rv.plan_checks({"findings": [dict({"fingerprint": "loss:rain", "plan": plan},
                                                                    **extra)]})]

    def test_the_11_29_rain_plan_fails_twice(self):
        ids = self._ids({"change": "Add RAIN_MONTHLY_SIZE_MULT=2 to env_overrides.txt (it takes *_SIZE_MULT lines "
                                   "only, so this one qualifies); then restart_imm.ps1 -Task",
                         "kill_switch": "IMM_RAIN_MONTHLY_SIZE_MULT=15 restores today's size"})
        self.assertEqual(ids, ["env-prefix:RAIN_MONTHLY_SIZE_MULT", "boost:IMM_RAIN_MONTHLY_FLOOR_BOOST_MAX"])

    def test_the_corrected_plan_passes_and_checks_ok_answers_a_check(self):
        good = {"change": "Add IMM_RAIN_MONTHLY_SIZE_MULT=2 to env_overrides.txt, and set "
                          "IMM_RAIN_MONTHLY_FLOOR_BOOST_MAX=2 in run_incentive_mm.ps1's ProbeEnv"}
        self.assertEqual(self._ids(good), [])
        answered = {"change": "Add IMM_RAIN_MONTHLY_SIZE_MULT=2 to env_overrides.txt",
                    "checks_ok": {"boost:IMM_RAIN_MONTHLY_FLOOR_BOOST_MAX": "Jack wants the boost kept"}}
        self.assertEqual(self._ids(answered), [])
        self.assertEqual(self._ids({"change": "IMM_RAIN_MONTHLY_SIZE_MULT=20"}), [])     # a size-up
        self.assertEqual(self._ids({"change": "IMM_RAIN_MONTHLY_SIZE_MULT=40"}), [])     # past the boost

    def test_env_overrides_takes_only_size_lines(self):
        ids = self._ids({"change": "add IMM_ASTEST_MLB_UNTIL=2026-12-31T05:00:00+00:00 to env_overrides.txt"})
        self.assertEqual(ids, ["env-overrides:IMM_ASTEST_MLB_UNTIL"])
        self.assertEqual(self._ids({"change": "set IMM_ASTEST_MLB_UNTIL=2026-12-31T05:00:00+00:00&& in the "
                                              "launcher's ProbeEnv"}), [])

    def test_the_11_29_disk_plan_fails_on_a_gzipped_sink_and_plain_readers(self):
        self.write("book_depth/book_depth_2026-11-28_ab.jsonl.gz", "x")
        self.write("book_depth/book_depth_2026-11-29_ab.jsonl.gz", "x")
        self.write("orders_2026-11-29.jsonl", "x")
        for name, text in (
                ("reader_plain.py", 'p = os.path.join(d, f"orders_{day}.jsonl")\nopen(p)\n'),
                ("reader_gz.py", 'import imm_logfiles\nfh = imm_logfiles.open_text(imm_logfiles.resolve(\n'
                                 '    os.path.join(d, f"orders_{day}.jsonl")))\n'),
                ("reader_wrapped.py", 'import imm_logfiles\n\ndef _load(p):\n    return imm_logfiles.open_text(p)\n\n'
                                      '\ndef go(d):\n    return _load(f"orders_{d}.jsonl")\n'),
                ("reader_pair.py", 'files = _day_files(d, "orders", ".jsonl")\n'),
                ("test_reader.py", 'open(f"orders_{d}.jsonl")\n')):
            with open(os.path.join(self.root, name), "w") as fh:
                fh.write(text)
        checks = rv.plan_checks({"findings": [{"fingerprint": "ops:disk", "plan": {
            "change": "imm_log_retention.py: compress book_depth and orders at 3 days instead of 35",
            "files": ["imm_log_retention.py"]}}]})
        self.assertEqual([c["id"] for c in checks], ["sink-gz:book_depth", "readers:orders"])
        self.assertIn("2 of 2 files are .gz", checks[0]["msg"])
        self.assertIn("2 script(s) open orders day files by their plain names, not through imm_logfiles "
                      "(reader_pair.py, reader_plain.py)", checks[1]["msg"])
        # a plan that does not compress anything is not read for sinks
        self.assertEqual(rv.plan_checks({"findings": [{"fingerprint": "x", "plan": {
            "change": "count orders and book_depth rows"}}]}), [])

    def test_put_prints_the_checks_and_the_email_shows_them(self):
        obj = {"verdict": "v", "findings": [{"fingerprint": "loss:rain", "kind": "loss", "severity": "P1",
                                             "title": "rain", "decision_needed": True,
                                             "email": {"headline": "Hold rain at x2", "why": "w", "fix": "f",
                                                       "value": "v"},
                                             "plan": {"change": "Add RAIN_MONTHLY_SIZE_MULT=2 to env_overrides.txt"}}]}
        rv.put(DAY, "findings.json", json.dumps(obj))
        lines = rv.plan_check_lines(DAY, "findings.json")
        self.assertEqual(lines[0], "PLAN CHECK loss-rain [env-prefix:RAIN_MONTHLY_SIZE_MULT]: `RAIN_MONTHLY_SIZE_MULT=2` "
                                   "sets nothing: the bot reads IMM_RAIN_MONTHLY_SIZE_MULT, and env_overrides.txt "
                                   "takes only IMM_<NAME>_SIZE_MULT=<number> lines")
        self.assertTrue(lines[-1].startswith("2 plan check(s) to answer"))
        saved = rv._load_json(os.path.join(self.review, DAY.isoformat(), "plan_checks.json"))
        self.assertEqual(len(saved["checks"]), 2)
        rv.put(DAY, "review.md", "Fix: add `RAIN_MONTHLY_SIZE_MULT=2` to env_overrides.txt\n")
        self.assertEqual(rv.plan_check_lines(DAY, "review.md")[0][:59],
                         "PLAN CHECK review.md [env-prefix:RAIN_MONTHLY_SIZE_MULT]: `")
        rv.ledger_ingest(DAY)
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            rv.collect(DAY, bootstrap_days=0)
        _, page, _, _ = sr.build(DAY)
        self.assertIn("Plan check:", page)
        self.assertIn("sets nothing: the bot reads IMM_RAIN_MONTHLY_SIZE_MULT", page)
        self.assertIn("and env_overrides.txt", page)


class RulesActedTests(Base):
    """Section 8b (P4; Jack 2026-12-03: the wave pacer "reports what it did instead of
    asking"): every registry wave's pace-offs and every family size step in the ET day, read
    from the rules' own records, and the email's chips for them."""

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("IMM_SIZE_STEPS_FILE", "IMM_SIZE_CEILINGS_FILE"):
            os.environ.pop(k, None)
        self.s, self.e = rv.et_bounds(DAY)

    def iso(self, t, z=True):
        d = datetime.fromtimestamp(t, timezone.utc)
        return d.strftime("%Y-%m-%dT%H:%M:%SZ") if z else d.isoformat(timespec="seconds")

    def poff(self, ticker, proj, t):
        return {"at": self.iso(t), "wave": "(wave x)", "ticker": ticker, "proj": proj, "reads": 2,
                "first": self.iso(t - 900), "period": "2026-11-23T05:00:00Z", "hours_in": 20.4, "under": 0.75,
                "pre": {"bid_size": 200, "ask_size": 200}}

    def test_pace_offs_and_steps_in_the_day_reported_not_asked(self):
        s, e = self.s, self.e
        self.write(os.path.join("..", "pvd-scan", "waves.json"), json.dumps({"waves": {
            "w-a": {"series": ["KXA"], "dir": "pvd-watch-w-a", "enabled": True},
            "w-b": {"series": ["KXB"], "dir": "pvd-watch-w-b", "enabled": True},
            "w-c": {"series": ["KXC"], "dir": "pvd-watch-w-c", "enabled": True},       # nothing in the day
            "w-nodir": {"series": ["KXD"], "enabled": True}}}))
        self.jsonl(os.path.join("..", "pvd-watch-w-a", "pace_off.jsonl"), [
            self.poff("KXA-1-B", 0.52, s + 3600), self.poff("KXA-1-A", 0.11, e - 60),
            self.poff("KXA-1-C", 0.40, s - 60)])                                     # the day before
        self.jsonl(os.path.join("..", "pvd-watch-w-b", "pace_off.jsonl"), [self.poff("KXB-1-A", 0.3, s + 7200)])
        self.jsonl(os.path.join("..", "pvd-watch-w-c", "pace_off.jsonl"), [self.poff("KXC-1-A", 0.3, e)])
        self.write("size_steps.json", json.dumps({"families": {
            "Rotten Tomatoes": {"mult": 2.25, "history": [
                {"at": self.iso(s - 86400, z=False), "from": 1.0, "to": 1.5, "dir": "up", "key": "step:rt@1",
                 "why": "first step: the ceiling is set"},
                {"at": self.iso(s + 34200, z=False), "from": 1.5, "to": 2.25, "dir": "up", "key": "step:rt@2",
                 "why": "the last step's readout: net +$3.10/day after vs before, positive (better)"}]},
            "Weather": {"mult": 1.0, "hold": "2026-11-20", "history": []}}}))
        self.write("size_ceilings.json", json.dumps({"ceilings": {
            "Rotten Tomatoes": {"size": 2.25, "event": 8000}, "Weather": {"size": 1.5}}}))
        with mock.patch.object(rv, "RULES_LIST_MAX", 1):
            sec = rv.sec_rules(DAY)
        po = sec["pace_offs"]
        self.assertEqual(po["n"], 3)
        self.assertEqual([w["wave"] for w in po["waves"]], ["w-a", "w-b"])
        self.assertEqual(po["waves"][0]["n"], 2)
        self.assertEqual([m["ticker"] for m in po["waves"][0]["markets"]], ["KXA-1-A"])     # lowest pace first
        ss = sec["size_steps"]
        self.assertEqual([(m["key"], m["from"], m["to"], m["reg"]) for m in ss["moves"]],
                         [("Rotten Tomatoes", 1.5, 2.25, "step:rt@2")])
        self.assertEqual({f["key"]: f.get("hold") for f in ss["families"]},
                         {"Rotten Tomatoes": None, "Weather": "2026-11-20"})
        L = []
        rv._ev_rules({"rules": sec}, L.append)
        txt = "\n".join(L)
        self.assertIn("## 8b. What the rules did on their own (reported, not asked)", txt)
        self.assertIn("3 market(s) on 2 wave(s)", txt)
        self.assertIn("- w-a: 2 off under $0.75: KXA-1-A $0.11 (20 h in), and 1 more", txt)
        self.assertIn("Rotten Tomatoes: x1.5 -> x2.25 (up: the last step's readout", txt)
        self.assertIn("Weather x1 HELD since 2026-11-20", txt)
        self.assertIn("Rotten Tomatoes size x2.25 event 8,000", txt)
        chips = sr.health_checks({"rules": sec})
        self.assertIn(("Wave pace-offs: 3 markets on 2 waves", "gray"), chips)
        self.assertIn(("Size step: Rotten Tomatoes x1.5 -> x2.25", "gray"), chips)
        # two moves: counted by direction
        sec2 = dict(sec, size_steps=dict(ss, moves=ss["moves"] + [dict(ss["moves"][0], dir="back")]))
        self.assertIn(("Size steps: 2 (back 1, up 1)", "gray"), sr.health_checks({"rules": sec2}))
        # in the pack: collect runs it, the pack renders it after section 8
        ev = {"rules": rv._section("rules", rv.sec_rules, DAY)}
        self.assertEqual(ev["rules"]["pace_offs"]["n"], 3)
        self.assertIn(("8b. What the rules did", rv._ev_rules), rv.EV_SECTIONS)
        labels = [x[0] for x in rv.EV_SECTIONS]
        self.assertEqual(labels.index("8b. What the rules did"), labels.index("8. Changes") + 1)

    def test_nothing_done_says_so_and_no_chip(self):
        sec = rv.sec_rules(DAY)                 # no waves file, no steps, no ceilings
        self.assertEqual(sec["pace_offs"], {"n": 0, "waves": []})
        self.assertEqual(sec["size_steps"], {"moves": [], "families": [], "ceilings": []})
        L = []
        rv._ev_rules({"rules": sec}, L.append)
        txt = "\n".join(L)
        self.assertIn("none in the day", txt)
        self.assertIn("no family has a ceiling", txt)
        chips = [c for c, _ in sr.health_checks({"rules": sec})]
        self.assertFalse([c for c in chips if c.startswith(("Wave pace-offs", "Size step"))])
        # a failed section: FAILED in the pack, no chip
        L = []
        rv._ev_rules({"rules": {"error": "ValueError: x"}}, L.append)
        self.assertIn("FAILED: ValueError: x", "\n".join(L))
        self.assertFalse([c for c, _ in sr.health_checks({"rules": {"error": "x"}}) if c.startswith("Wave")])
        # IMM_REVIEW_RULES=0: collect leaves it out
        with mock.patch.dict(os.environ, {"IMM_REVIEW_RULES": "0"}), \
                mock.patch.object(rv, "sec_rules", side_effect=AssertionError("ran")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["rules"])
        self.assertNotIn("rules", ev)


class NorthStarTests(Base):
    """Section 0b and the email's north-star block (Jack 2026-12-06: "100x'ing my current
    profit with robust risk controls and a bulletproof system ... the daily review should be
    the place that you holistically review the gap between now and the ideal")."""

    COLS = ("date", "cash", "positions_value", "equity", "kalshi_positions_value", "perps_equity",
            "unpaid_rewards_est", "subs_equity", "deposited", "withdrawn")
    END = date(2026, 12, 10)

    def balance(self, rows):
        p = os.path.join(self.root, "portfolio_daily", "balance_history.csv")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(",".join(self.COLS) + "\n")
            for r in rows:
                fh.write(",".join("" if r.get(k) is None else str(r[k]) for k in self.COLS) + "\n")
        return p

    def firm(self, profits, deposits=None, totals_from=0):
        """One row a day to END, each at the profit level given. Kalshi values the positions
        at 50,000 and our marks at 70,000 (the collateral it released early, counted twice);
        the perps hold $20; cash makes up the rest. `deposits` {row: $} adds money that is not
        profit; rows before `totals_from` record no deposit totals (the history before 10/05)."""
        n, dep, rows = len(profits), 10000.0, []
        for i, p in enumerate(profits):
            dep += (deposits or {}).get(i, 0.0)
            cash = dep + p - 50000.0
            rows.append({"date": (self.END - timedelta(days=n - 1 - i)).isoformat(), "cash": round(cash, 2),
                         "positions_value": 70000.0, "equity": round(cash + 70000.0, 2),
                         "kalshi_positions_value": 50000.0, "perps_equity": 20.0, "unpaid_rewards_est": 100.0,
                         "subs_equity": 0.0, "deposited": dep if i >= totals_from else None,
                         "withdrawn": 0.0 if i >= totals_from else None})
        self.balance(rows)
        return rows

    def plan(self, **kw):
        plan = {"created": "2026-12-06", "target_multiple": 100,
                "baseline": {"day": "2026-12-06", "usd_day": 50.0, "basis": "profit", "window_days": 30},
                "workstreams": [
                    {"id": "edge", "name": "Edge", "ideal": "many engines", "now": "one engine",
                     "milestones": [{"id": "E1", "title": "first", "status": "done"},
                                    {"id": "E2", "title": "second", "status": "todo", "due": "2026-12-08"}]},
                    {"id": "risk", "name": "Risk", "ideal": "firm-wide limits", "now": "per bot",
                     "milestones": [{"id": "R1", "title": "a firm loss limit", "status": "todo"}]}]}
        plan.update(kw)
        rv._write_json(rv.northstar_path(), plan)
        return plan

    def _collect(self):
        self.archive(self.END, {"KXAAA-1-T1": _row(rew=50, pnl=-10)})
        self.write("status_incentive_mm.json", json.dumps({"updated_at": "2026-12-11T09:00:00Z"}))
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            return rv.collect(self.END, bootstrap_days=0)

    def _build(self, findings, review_md="# V\n\n## The north star\nThe gap is capacity, not edge.\n\n"
                                         "## What happened\n- fine\n"):
        self._collect()
        d = os.path.join(self.review, self.END.isoformat())
        with open(os.path.join(d, "review.md"), "w", encoding="utf-8") as fh:
            fh.write(review_md)
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump(findings, fh)
        res = rv.ledger_ingest(self.END)
        return res, sr.build(self.END)

    def test_it_reads_the_test_tree_never_the_live_one(self):
        self.assertTrue(rv.BALANCE_CSV.startswith(self.root))

    def test_the_dashboards_brief_is_the_sections_own_numbers(self):
        """Jack 2026-12-28: "Build all", to "progress to 2x" and "risk line" on the dashboard."""
        self.assertEqual(rv.firm_brief(self.END), {})                       # no rows yet
        levels = [100.0 * i for i in range(60)]
        levels[50:] = [x - 900.0 for x in levels[50:]]                      # one bad morning, ten days back
        self.firm(levels)
        self.plan()
        ns, b = rv.sec_northstar(self.END, {}), rv.firm_brief(self.END)
        self.assertEqual((b["as_of"], b["window_days"], b["account_value"]),
                         (ns["firm"]["as_of"], ns["window_days"], ns["firm"]["account_value"]))
        self.assertEqual(b["rate"], ns["firm"]["rates"]["30d"])
        self.assertEqual((b["multiple"], b["baseline"], b["milestone"]),
                         (ns["multiple"], {"usd_day": 50.0, "source": "plan"},
                          {"multiple": 2.0, "usd_day": 100.0, "reached": ns["milestone"]["reached"]}))
        self.assertEqual((b["drawdown_now"], b["peak"]), (ns["firm"]["drawdown_now"], {"d": ns["firm"]["peak"]["d"]}))
        self.assertEqual(b["risk"], {"days": 30, "worst": -800.0, "worst_day": "2026-12-01", "max_dd": -800.0,
                                     "green": 29, "mean": 70.0})
        self.assertEqual(rv.firm_brief(self.END, risk_days=5)["risk"]["worst"], 100.0)
        os.remove(rv.northstar_path())                                      # no plan: a provisional baseline or none
        self.assertNotEqual(rv.firm_brief(self.END).get("baseline", {}).get("source"), "plan")

    def test_profit_is_kalshis_valuation_less_deposits_never_our_marks(self):
        self.firm([100.0 * i for i in range(40)], deposits={20: 5000.0})
        rows = rv.firm_rows(self.END.isoformat())
        self.assertEqual(rows[-1]["profit"], 3900.0 + 20.0)        # not +20,000 of released collateral
        self.assertEqual(rows[-1]["est"], 3900.0 + 20.0 + 100.0)
        self.assertEqual({v for _, v in rv.firm_daily(rows)}, {100.0})   # the 5,000 deposit is not profit
        ns = rv.sec_northstar(self.END, {})
        self.assertEqual(ns["firm"]["rates"]["28d"], {"usd_day": 100.0, "days": 28, "from": "2026-11-12",
                                                      "to": "2026-12-10", "full": True})
        self.assertEqual(ns["firm"]["net_invested"], 15000.0)
        self.assertEqual(ns["firm"]["account_value"], 15000.0 + 3900.0 + 20.0)

    def test_the_renamed_equity_column_reads_the_same(self):
        # north star C1 (R-261210-18): the digest writes cash_plus_own_marks for the old
        # "equity", plus released_collateral and account_value; firm_rows reads either file
        rows = self.firm([100.0 * i for i in range(10)])
        old = rv.firm_rows(self.END.isoformat())
        new_cols = ("date", "cash", "positions_value", "cash_plus_own_marks", "kalshi_positions_value",
                    "perps_equity", "unpaid_rewards_est", "subs_equity", "deposited", "withdrawn",
                    "released_collateral", "account_value")
        for r in rows:
            r["cash_plus_own_marks"] = r.pop("equity")
            r["released_collateral"] = 20000.0
            r["account_value"] = round(r["cash"] + 50000.0 + 20.0, 2)
        rows[0]["kalshi_positions_value"] = None                   # a row before Kalshi's column
        with mock.patch.object(self, "COLS", new_cols):
            self.balance(rows)
        new = rv.firm_rows(self.END.isoformat())
        self.assertEqual(new[1:], old[1:])
        self.assertEqual(new[0]["av"], round(rows[0]["cash_plus_own_marks"] + 20.0, 2))   # our marks

    def test_the_same_numbers_as_the_portfolio_digest(self):
        import send_portfolio_digest as spd
        rows = self.firm([0.0, 250.0, 180.0, 900.0], deposits={2: 1000.0})
        hist = [{k: (r[k] if k == "date" else ("" if r[k] is None else float(r[k]))) for k in self.COLS}
                for r in rows]
        want = [(d.isoformat(), p, e) for d, p, e in spd.profit_series(hist, transfers=[])]
        got = [(x["d"], x["profit"], x["est"]) for x in rv.firm_rows(self.END.isoformat())]
        self.assertEqual(got, want)

    def test_without_a_plan_the_baseline_is_the_8_weeks_to_the_day_jack_set_it(self):
        self.firm([100.0 * i for i in range(70)])
        ns = rv.sec_northstar(self.END, {})
        self.assertEqual(ns["window_days"], 56)
        self.assertEqual((ns["baseline"]["day"], ns["baseline"]["window_days"]), ("2026-12-06", 56))
        self.assertIn("provisional: the 8 weeks", ns["baseline"]["source"])
        self.assertEqual((ns["baseline"]["usd_day"], ns["multiple"], ns["target_usd_day"], ns["log_progress"]),
                         (100.0, 1.0, 10000.0, 0.0))
        # the working target is the first milestone, 2x (Jack 2026-12-06: "100x is aspirational
        # ... can start with trying to 2x as a first milestone"); the pace is read against it
        self.assertEqual(ns["milestone_multiple"], 2.0)
        self.assertEqual(ns["milestone"], {"multiple": 2.0, "usd_day": 200.0, "reached": False, "log_progress": 0.0})
        self.assertEqual(sorted(ns["pace"]["needs"]), ["12", "24", "6"])
        self.assertAlmostEqual(ns["pace"]["needs"]["6"], 2 ** (28 / 182.5), places=3)
        self.assertAlmostEqual(ns["pace"]["needs"]["12"], 2 ** (28 / 365), places=3)
        self.assertAlmostEqual(ns["pace"]["needs"]["24"], 2 ** (28 / 730), places=3)
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        text = "\n".join(L)
        self.assertIn("## 0b. The north star: 2x the firm's profit first, 100x in time", text)
        self.assertIn("**The milestone, 2x:** the baseline is $100/day (56 days to 2026-12-06;", text)
        self.assertIn("2x is $200/day; on a log scale the firm is 0% of the way.", text)
        self.assertIn("**The north star, 100x** (aspirational, no deadline): $10,000/day", text)
        self.assertIn("2x in 6 / 12 / 24 months needs 1.11x / 1.05x / 1.03x every 4 weeks, sustained", text)

    def test_whole_weeks_hold_every_sunday_batch_once_so_the_count_never_moves_the_rate(self):
        # Kalshi pays most rewards in one batch before the Sunday 07:00 ET row: $700 a week
        start, level, profits = self.END - timedelta(days=139), 0.0, []
        for i in range(140):
            level += 700.0 if (start + timedelta(days=i)).weekday() == 6 else 0.0
            profits.append(level)
        self.firm(profits)
        rows = rv.firm_rows(self.END.isoformat())
        ends = [(self.END - timedelta(days=k)).isoformat() for k in range(7)]
        for n in (7, 28, 56, 91):
            self.assertEqual({rv.firm_rate(rows, "profit", n, end=e)["usd_day"] for e in ends}, {100.0}, n)
        # 30 days hold 4 or 5 batches: the same steady business reads $93 or $117 a day
        self.assertEqual({rv.firm_rate(rows, "profit", 30, end=e)["usd_day"] for e in ends}, {93.33, 116.67})
        ns = rv.sec_northstar(self.END, {})
        self.assertEqual((ns["multiple"], ns["firm"]["rates"]["56d"]["usd_day"]), (1.0, 100.0))
        self.assertEqual(sorted(k for k in ns["firm"]["rates"] if not k.endswith("_est")),
                         ["28d", "56d", "7d", "91d"])

    def test_the_multiple_and_the_pace_against_the_plan(self):
        self.plan(milestone_multiple=5)                     # a baseline of $50/day over its own 30 days
        self.firm([100.0 * i for i in range(70)])           # $100/day in every window
        ns = rv.sec_northstar(self.END, {})
        self.assertEqual(ns["window_days"], 30)             # the plan's window, so both sides match
        self.assertEqual((ns["multiple"], ns["target_usd_day"]), (2.0, 5000.0))
        self.assertAlmostEqual(ns["log_progress"], math.log(2) / math.log(100), places=3)
        # the plan names the next milestone, 5x: the pace is read against it, not 100x
        self.assertEqual((ns["milestone_multiple"], ns["milestone"]["usd_day"], ns["milestone"]["reached"]),
                         (5.0, 250.0, False))
        self.assertAlmostEqual(ns["milestone"]["log_progress"], math.log(2) / math.log(5), places=3)
        self.assertEqual((ns["pace"]["days"], ns["pace"]["growth"]), (28, 1.0))
        self.assertAlmostEqual(ns["pace"]["needs"]["12"], 2.5 ** (28 / 365), places=3)
        self.assertAlmostEqual(ns["pace"]["needs"]["24"], 2.5 ** (28 / 730), places=3)
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        text = "\n".join(L)
        self.assertIn("## 0b. The north star: 5x the firm's profit first", text)
        self.assertIn("Now **2.00x** of it, over the 30 days to 2026-12-10", text)
        self.assertIn("5x is $250/day; on a log scale the firm is 43% of the way.", text)
        self.assertIn("the last 4 weeks ran 1.00x the 4 weeks before them", text)
        self.assertIn("5x in 6 / 12 / 24 months needs", text)
        self.assertIn("every 4 weeks, sustained", text)

    def test_reaching_the_milestone_asks_jack_for_the_next_and_a_bad_one_falls_back_to_2x(self):
        self.plan()                                         # $50/day baseline; the firm runs $100/day
        self.firm([100.0 * i for i in range(70)])
        ns = rv.sec_northstar(self.END, {})
        self.assertEqual(ns["milestone"], {"multiple": 2.0, "usd_day": 100.0, "reached": True, "log_progress": 1.0})
        self.assertNotIn("needs", ns["pace"])               # no pace to hold once it is reached
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        self.assertIn("**Reached**: the next milestone is Jack's call", "\n".join(L))
        s = sr._ns_lines(ns)
        self.assertEqual(s["bar"], 1.0)
        self.assertIn("2x reached: the next milestone is Jack's call", s["progress"])
        self.assertIn("100x, the aspirational north star, is $5,000/day", s["progress"])
        self.assertIn("the milestone is $100/day, 2x the baseline $50/day of 2026-12-06", s["rate"])
        # a milestone past the target, at or under 1x, or not a number reads as 2x
        for bad in (500, 1, 0.5, "soon"):
            self.plan(milestone_multiple=bad)
            self.assertEqual(rv.sec_northstar(self.END, {})["milestone_multiple"], 2.0, bad)

    def test_a_missing_morning_breaks_no_window_and_rows_without_totals_count_nothing(self):
        rows = self.firm([100.0 * i for i in range(40)], totals_from=5)
        del rows[20]                                        # the digest missed a morning
        self.balance(rows)
        got = rv.firm_rows(self.END.isoformat())
        self.assertIsNone(got[0]["profit"])
        self.assertEqual(len(rv.firm_daily(got)), 32)       # 14 pairs before the gap, 18 after
        self.assertEqual(rv.firm_rate(got, "profit", 30)["usd_day"], 100.0)
        r = rv.firm_rate(got, "profit", 90)
        self.assertEqual((r["usd_day"], r["days"], r["from"], r["full"]), (100.0, 34, got[5]["d"], False))
        self.assertIsNone(rv.firm_rate(got[:1], "profit", 30))

    def test_risk_reads_the_drawdown_from_the_peak_and_cash_is_never_net_of_the_advances(self):
        """Jack 2026-12-31: "didn't kalshi automatically give back collateral". The collateral it hands
        back early is spendable and the payouts cover it; cash less it is no shortfall."""
        self.firm([0, 500, 1000, 400, 700, 600])
        with open(os.path.join(self.root, "portfolio_daily", f"pf_snapshot_{self.END.isoformat()}.json"), "w") as fh:
            json.dump({"collateral_returned": 12345.67}, fh)
        f = rv.sec_northstar(self.END, {})["firm"]
        self.assertEqual((f["peak"], f["drawdown_now"]), ({"d": "2026-12-07", "profit": 1020.0}, -400.0))
        self.assertEqual((f["risk_all"]["worst"], f["risk_all"]["max_dd"], f["risk_all"]["green"]), (-600.0, -600.0, 3))
        self.assertNotIn("collateral_returned", f)
        L = []
        rv._ev_northstar({"northstar": rv.sec_northstar(self.END, {})}, L.append)
        cap = next(x for x in L if x.startswith("- **Capital [M]:**"))
        self.assertTrue(cap.endswith(f"; cash {rv._usd(f['cash'], False)}."), cap)
        self.assertNotIn("net of it", "\n".join(L))
        self.assertNotIn("$12,346", cap)

    # ---- the capital map (north star C2, R-261227-09)
    def capital(self, positions_value=225.0, **kw):
        pf = {"created_utc": f"{self.END.isoformat()}T12:00:00Z", "cash": 1000.0, "collateral_returned": 300.0,
              "account_value": 925.0, "positions_value": positions_value, "tickers": {
                  "KXA-1": {"KXA-1-T1": {"pos": 100, "cost": 30.0, "mark": 0.5, "last": 0.4}},       # 100 x 40c
                  "KXB-1": {"KXB-1-T1": {"pos": -200, "cost": 150.0, "mark": 0.3, "last": 0.2}},     # 200 NO x 80c
                  "KXC-1": {"KXC-1-T1": {"pos": 50, "cost": 20.0, "mark": 0.1, "last": None},        # no last: the mark
                            "KXC-1-T2": {"pos": 0, "cost": 0.0, "mark": 0.5, "last": 0.5}},          # flat: not held
                  "KXBTCD-1": {"KXBTCD-1-T1": {"pos": 10, "cost": 5.0, "mark": 0.5, "last": 0.6}},
                  "KXHIGHNY-1": {"KXHIGHNY-1-B1": {"pos": -10, "cost": 4.0, "mark": None, "last": None}},
                  "KXZ-1": {"KXZ-1-T1": {"pos": 20, "cost": 10.0, "mark": 0.5, "last": 0.5}}}}
        pf.update(kw)
        os.makedirs(os.path.join(self.root, "portfolio_daily"), exist_ok=True)
        with open(os.path.join(self.root, "portfolio_daily", f"pf_snapshot_{self.END.isoformat()}.json"), "w") as fh:
            json.dump(pf, fh)
        day = lambda n: (self.END + timedelta(days=n)).isoformat() + "T05:00:00Z"      # noqa: E731
        self.write("reward_programs.json", json.dumps({
            "KXA-1-T1": {"periods": [[day(-1), day(6), False]]},                                  # pays at 12:00Z
            "KXB-1-T1": {"periods": [[day(-9), day(-2), True], [day(2), day(9), False]]},        # one ahead
            "KXC-1-T1": {"periods": [[day(-9), day(-2), True]]},                                  # ended
            "KXZ-1-T1": {"periods": [[day(-1), day(6), False]]},                                  # pays, in no bot's book
            "KXNOTHELD-1-T1": {"periods": [[day(-1), day(6), False]]}}))
        book = {"KXA-1-T1": {"pos": 100}, "KXB-1-T1": {"pos": -200}, "KXC-1-T1": {"pos": 50}, "KXGONE-1-T1": {"pos": 5}}
        import imm_quoted_windows
        self.snap_at = _ts(self.END, 19, 0)
        p = mock.patch.object(imm_quoted_windows, "latest_snapshot", lambda status, now: (book, self.snap_at))
        p.start()
        self.addCleanup(p.stop)

    def test_the_capital_map_splits_every_position_by_engine_and_by_what_pays(self):
        self.capital()
        cm = rv.capital_map(self.END.isoformat())
        got = {g["key"]: (g["markets"], g["contracts"], g["cost"], g["value"]) for g in cm["rows"]}
        self.assertEqual(got, {"imm_pays": (1, 100, 30.0, 40.0), "imm_ahead": (1, 200, 150.0, 160.0),
                               "imm_none": (1, 50, 20.0, 5.0), "crypto": (1, 10, 5.0, 6.0),
                               "weather": (1, 10, 4.0, 4.0), "other": (1, 20, 10.0, 10.0)})
        self.assertEqual((cm["value"], cm["positions_value"], cm["gap"], cm["unmarked"]), (225.0, 225.0, 0.0, 1))
        self.assertEqual((cm["imm_book"], cm["programs"], cm["bot_snapshot"]), (4, 5, self.snap_at))
        fam = {x["family"]: (x["markets"], x["value"]) for x in cm["idle_families"]}
        want = {}
        for s_, v in (("KXB", 160.0), ("KXC", 5.0)):
            k = rv.family_of(s_)[0]
            want[k] = (want.get(k, (0, 0.0))[0] + 1, want.get(k, (0, 0.0))[1] + v)
        self.assertEqual(fam, want)
        self.firm([0, 500, 1000])
        ns = rv.sec_northstar(self.END, {})
        self.assertEqual(ns["firm"]["capital_map"]["value"], 225.0)
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        text = "\n".join(L)
        self.assertIn("| IMM: a program pays the market now | 1 | 100 | $30 | $40 | 17.8% |", text)
        self.assertIn("| IMM: none now, a program ahead on Kalshi's list | 1 | 200 | $150 | $160 | 71.1% |", text)
        self.assertIn("| IMM: no program now or ahead | 1 | 50 | $20 | $5 | 2.2% |", text)
        self.assertIn("| Other (in no bot's book) | 1 | 20 | $10 | $10 | 4.4% |", text)
        self.assertIn("| **All positions** | 6 | 390 | $219 | $225 | 100.0% |", text)
        self.assertIn("ties to the digest's positions value $225; 1 market(s) had no last trade or mark and are "
                      "valued at cost. Cash $1,000. Kalshi's own valuation of the account is $925: it counts once the "
                      "$300 Kalshi has already paid out on positions that are certain to return it", text)
        self.assertIn("The IMM's $165 that no program pays now (73.3% of positions), by family: ", text)
        self.assertLess(text.index("**Capital [M]:**"), text.index("**Where the capital sits [M]**"))
        self.assertLess(text.index("**Where the capital sits [M]**"), text.index("**Day by day [M]**"))

    def test_the_capital_map_says_a_gap_an_unread_file_and_obeys_its_switch(self):
        self.capital(positions_value=300.0)
        L = []
        rv._capital_map_lines(rv.capital_map(self.END.isoformat()), L.append)
        self.assertIn("ties to the digest's positions value $300 with a gap of -$75: a data finding", "\n".join(L))
        with mock.patch.dict(os.environ, {"IMM_REVIEW_CAPITAL_MAP": "0"}):
            self.assertEqual(rv.capital_map(self.END.isoformat()), {"off": True})
            L = []
            rv._capital_map_lines(rv.capital_map(self.END.isoformat()), L.append)
            self.assertEqual(L, [])
        os.remove(os.path.join(self.status, "reward_programs.json"))
        self.assertIn("reward_programs.json unreadable", rv.capital_map(self.END.isoformat())["error"])
        self.capital(tickers=None)
        cm = rv.capital_map(self.END.isoformat())
        self.assertEqual(cm, {"error": f"pf_snapshot_{self.END.isoformat()}.json has no positions by market"})
        L = []
        rv._capital_map_lines(cm, L.append)
        self.assertEqual(L, [f"- **Where the capital sits:** not read (pf_snapshot_{self.END.isoformat()}.json has no "
                             "positions by market)."])
        self.assertEqual(rv.capital_map("2020-01-01")["error"], "pf_snapshot_2020-01-01.json has no positions by market")

    def test_no_history_and_no_plan_say_so_and_never_raise(self):
        ns = rv.sec_northstar(self.END, {})
        self.assertEqual(ns["firm"]["rows"], 0)
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        text = "\n".join(L)
        self.assertIn("No firm history to read", text)
        self.assertIn("No plan yet", text)

    def test_collect_puts_it_under_the_flags_and_the_switch_turns_it_off(self):
        self.plan()
        self.firm([100.0 * i for i in range(40)])
        ev = self._collect()
        self.assertNotIn("error", ev["northstar"])
        with open(os.path.join(self.review, self.END.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertLess(md.index("## 0. Flags"), md.index("## 0b. The north star"))
        self.assertLess(md.index("## 0b. The north star"), md.index("## 1. Scorecard"))
        self.assertIn("Now **2.00x** of it", md)
        self.assertIn("| Edge | one engine | many engines | 1/2 | E2 second [todo] due 2026-12-08 **overdue: E2** |", md)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_NORTHSTAR": "0"}):
            ev = self._collect()
        self.assertNotIn("northstar", ev)

    def test_steps_file_as_northstar_items_and_lead_the_email_without_taking_a_card(self):
        self.plan()
        self.firm([100.0 * i for i in range(40)])
        res, (subject, page, text, _) = self._build({"verdict": "ok", "findings": [
            {"fingerprint": "ops:a", "kind": "ops", "severity": "P1", "title": "a", "decision_needed": True,
             "email": {"headline": "The sync is stuck"}}],
            "northstar": [{"fingerprint": "northstar:firm-loss-limit", "title": "a firm-wide loss limit",
                           "workstream": "risk", "milestone": "R1",
                           "email": {"headline": "Add one loss limit across every bot", "why": "each bot stops alone",
                                     "fix": "a daily firm drawdown stop", "value": "caps a bad day"}}]})
        iid = res["ids"]["northstar-firm-loss-limit"]
        it = rv.ledger_state()[iid]
        self.assertEqual((it["kind"], it["status"], it["workstream"], it["milestone"]),
                         ("northstar", "proposed", "risk", "R1"))
        self.assertIn("| 2 waiting on you, 2 new |", subject)  # the list holds the step...
        self.assertIn("TODAY'S DECISIONS (1)", text)           # ...which is not one of the 3 cards
        self.assertIn("Add one loss limit across every bot", page)
        self.assertIn(f"do {iid}", page)
        self.assertLess(page.index("The gap is capacity"), page.index("Today&#x27;s decisions"))
        self.assertEqual(page.count("The gap is capacity"), 1)  # not again among review.md's sections
        block = page[page.index("The north star: 2x"):page.index("Today&#x27;s decisions")]
        self.assertIn("Add one loss limit", block)             # its card, above the decision cards
        self.assertNotIn("The sync is stuck", block)
        self.assertIn("THE NORTH STAR: 2X THE FIRM'S PROFIT FIRST, 100X IN TIME", text)
        self.assertIn("The north star: 2x the firm&#x27;s profit first, 100x in time", page)
        self.assertIn("2.00x of the baseline", text)
        self.assertIn(f'Do it: text "do {iid}"', text)
        # the next day it waits in the list; approved, it moves to the block's "not built yet" line
        nxt = self.END + timedelta(days=1)
        ctx = sr.load_ctx(nxt)
        self.assertIn(f"do {iid}", [w["how"] for w in ctx["waitlist"]])
        self.assertEqual(ctx["northstar_backlog"], [])
        with mock.patch.object(sr, "WAITLIST", False):
            ctx = sr.load_ctx(nxt)
        self.assertEqual([b["id"] for b in ctx["northstar_backlog"]], [iid])
        self.assertNotIn(iid, [w["id"] for w in ctx["waiting"]])
        rv.ledger_append({"op": "decide", "id": iid, "status": "approved", "by": "jack"})
        ctx = sr.load_ctx(nxt)
        self.assertNotIn(f"do {iid}", [w["how"] for w in ctx["waitlist"]])
        self.assertEqual([b["id"] for b in ctx["northstar_backlog"]], [iid])
        page = sr.render_northstar(dict(sr.load_ctx(self.END), northstar_backlog=ctx["northstar_backlog"]))
        self.assertIn("Approved, not built yet: Add one loss limit", page)

    def test_a_day_without_a_step_or_a_gap_review_says_so(self):
        self.plan()
        self.firm([100.0 * i for i in range(40)])
        _, (_, page, text, _) = self._build({"verdict": "ok", "findings": []}, review_md="# V\n\n## What happened\n- x\n")
        self.assertIn("The review set no step toward the north star today.", page)
        self.assertIn("The review wrote no gap review today.", page)
        self.assertIn("The review set no step toward the north star today.", text)

    # ---- the gap in dollars (Jack 2026-12-28: "Daily review should continue to offer suggestions to
    # push towards the 2x goal", "Need to look for bigger opportunities to reach the goal")

    def item(self, iid, usd, status="proposed", basis="modelled", **kw):
        rv.ledger_append(dict({"op": "create", "id": iid, "day": "2026-12-01", "first_seen": "2026-12-01",
                               "status": status, "kind": "idea", "fingerprint": iid.lower() + "-fp", "title": f"item {iid}",
                               "impact": {"usd_day": usd, "basis": basis, "confidence": "low"}}, **kw))

    def gap_ns(self, rate=400.0, target=1000.0):
        return {"window_days": 56, "milestone_multiple": 2.0, "milestone": {"usd_day": target},
                "firm": {"rates": {"56d": {"usd_day": rate}}}}

    def test_the_gap_counts_open_money_that_lasts_once(self):
        self.item("R-261201-01", 33.25)
        self.item("R-261201-02", 33.25)                               # the same money, filed twice
        self.item("R-261201-03", 160.0, basis="measured", lasts="2027-01-01")
        self.item("R-261201-04", 5.0)
        self.item("R-261201-05", 5.0, status="approved")              # whole dollars repeat by chance: both count
        self.item("R-261201-06", 0.0)
        self.item("R-261201-07", 70.0, status="shipped")
        self.item("R-261201-08", 80.0, status="rejected")
        self.item("R-261201-09", 12.5, same_as="R-261201-04")
        self.item("R-261201-10", 40.0, lasts="2026-12-10")            # gone by the morning the email is read
        self.item("R-261201-11", 9.0, first_seen="2026-12-11")        # filed after the day
        g = rv.goal_gap(self.END, self.gap_ns())
        self.assertEqual((g["gap"], g["n"], g["usd_day"], g["left"]), (600.0, 3, 43.25, 556.75))
        self.assertEqual(g["share"], round(43.25 / 600, 3))
        self.assertEqual((g["approved"], g["measured"], g["no_dollars"]), (1, 0, 1))
        self.assertEqual(g["ending"], {"n": 1, "usd_day": 160.0, "last": "2027-01-01"})
        same = {r["id"]: r["same_as"] for r in g["rows"]}
        self.assertEqual((same["R-261201-02"], same["R-261201-09"], same["R-261201-05"]),
                         ("R-261201-01", "R-261201-04", None))
        rv.ledger_append({"op": "decide", "id": "R-261201-01", "status": "rejected", "by": "jack"})
        g = rv.goal_gap(self.END, self.gap_ns())                      # its twin now counts
        self.assertEqual((g["n"], g["usd_day"]), (3, 43.25))
        self.assertEqual(rv.goal_gap(self.END, self.gap_ns(rate=1500.0))["gap"], 0)
        self.assertIsNone(rv.goal_gap(self.END, self.gap_ns(rate=1500.0))["share"])
        for bad in ({}, None, {"firm": {}}, {"milestone": {}, "firm": {"rates": {"56d": {"usd_day": 5}}}}):
            self.assertEqual(rv.goal_gap(self.END, bad), {})

    def test_two_items_that_name_each_other_still_count_once(self):
        self.item("R-261201-01", 10.5, same_as="R-261201-02")
        self.item("R-261201-02", 20.5, same_as="r-261201-01-fp")      # a fingerprint resolves too
        g = rv.goal_gap(self.END, self.gap_ns())
        self.assertEqual((g["n"], g["usd_day"]), (1, 10.5))

    def test_the_past_record_needs_enough_items_and_is_in_dollars(self):
        for i in range(rv.GOAL_RECORD_MIN):
            iid = f"R-261101-{i:02d}"
            self.item(iid, 10.0)
            rv.ledger_append({"op": "eval", "id": iid, "day": "2026-12-05", "verdict": "verified" if i % 2 else "failed",
                              "delta_usd_day": 7.0 if i % 2 else -1.0})
            if i == rv.GOAL_RECORD_MIN - 2:
                self.assertEqual(rv.goal_record(rv.ledger_state()), {})
        self.assertEqual(rv.goal_record(rv.ledger_state()),
                         {"n": 8, "promised": 80.0, "earned": 24.0, "ratio": 0.3})
        self.item("R-261201-01", 100.0)
        self.assertEqual(rv.goal_gap(self.END, self.gap_ns())["expected"], 30.0)

    def goal_day(self, goal=None, usd=40.0, **kw):
        """A collected day with a gap, and findings with one north-star step worth `usd`."""
        self.plan(baseline={"day": "2026-12-06", "usd_day": 80.0, "basis": "profit", "window_days": 28})
        self.firm([100.0 * i for i in range(40)])
        step = {"fingerprint": "northstar:more-pools", "title": "quote one more pool", "workstream": "edge",
                "email": {"headline": "Quote one more pool", "fix": "enrol it", "value": "a pool"},
                "impact": {"usd_day": usd, "basis": "modelled", "confidence": "low"}}
        f = dict({"verdict": "ok", "findings": [], "northstar": [step] if usd is not None else []}, **kw)
        if goal is not None:
            f["goal"] = goal
        return f

    def test_the_email_says_the_gap_the_step_and_where_it_looked(self):
        self.item("R-261201-01", 6.25)
        f = self.goal_day({"step": "northstar:more-pools", "looked": [
            {"what": "a third venue", "call": "drop", "usd_day": 3, "why": "its pool is $200 a day"}]})
        res, (_, page, text, _) = self._build(f)
        iid = res["ids"]["northstar-more-pools"]
        for t in (page, text):
            self.assertIn("$60 a day short of 2x", t)                 # 160 needed, 100 now
            self.assertIn("The 2 open proposals with a dollar figure would add $46 a day", t)      # today's step is in it
            self.assertIn("77% of the gap. $14 a day has no proposal yet.", t)
            self.assertIn("profit step: Quote one more pool (~$40/day, modelled). Text do " + iid, t)
            self.assertIn("Looked at a third venue (~$3/day), dropped: its pool is $200 a day", t)
            self.assertNotIn("did not say", t)
        self.assertEqual(res["goal"]["looked"], ["a third venue"])
        self.assertEqual(rv.goal_checks(self.END, f), [])
        # the next pack lists it, a second ingest writes it once, and the switch takes everything out
        rv.ledger_ingest(self.END)
        self.assertEqual(len(list(rv._iter_jsonl(rv.goal_looks_path()))), 1)
        L = []
        rv._ev_northstar({"northstar": rv.sec_northstar(self.END, {})}, L.append)
        md = "\n".join(L)
        self.assertIn("**The gap in dollars:** $60/day to 2x ($160 needed, $100 now [M])", md)
        self.assertIn(f"| {iid} quote one more pool | 40.00 | modelled | proposed | yes |", md)
        self.assertIn("2026-12-10 drop: a third venue, $3/day. its pool is $200 a day", md)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_GOAL_GAP": "0"}):
            self.assertNotIn("goal", rv.sec_northstar(self.END, {}))
            self.assertEqual(rv.goal_checks(self.END, {}), [])
            self.assertNotIn("short of 2x", sr.build(self.END)[1])

    def test_a_day_without_a_profit_step_says_so(self):
        _, (_, page, text, _) = self._build(self.goal_day(usd=0))     # a step, but worth no dollars
        for t in (page, text):
            self.assertIn("The review offered no profit step today and did not say why.", t)
            self.assertIn("The review did not say where it looked for a bigger opportunity.", t)
            self.assertIn("No open proposal has a dollar figure that counts toward it.", t)
        self.assertEqual([c["id"] for c in rv.goal_checks(self.END, self.goal_day(usd=0))], ["goal:step", "goal:looked"])
        f = self.goal_day({"why_none": "the best near miss is $2 a day", "looked": [{"what": "x", "call": "maybe"}]}, usd=0)
        self.assertEqual([c["id"] for c in rv.goal_checks(self.END, f)], ["goal:x"])
        _, (_, page, text, _) = self._build(f)
        self.assertIn("No profit step today: the best near miss is $2 a day", text)
        self.assertFalse(os.path.exists(rv.goal_looks_path()))        # no call, not kept
        f = self.goal_day({"step": "not-filed", "looked": [{"what": "x", "call": "watch", "why": "y"}]})
        self.assertEqual([c["id"] for c in rv.goal_checks(self.END, f)], ["goal:step"])

    def test_put_prints_the_goal_check(self):
        self._build(self.goal_day())
        lines = rv.plan_check_lines(self.END, "findings.json")
        self.assertTrue(any(ln.startswith("GOAL CHECK [goal:looked]") for ln in lines), lines)

    def test_a_profit_step_can_be_an_idea_or_a_decision_never_an_fyi(self):
        idea = {"fingerprint": "idea:a", "title": "an idea", "impact": {"usd_day": 5}}
        fyi = {"fingerprint": "loss:b", "kind": "loss", "title": "an FYI", "impact": {"usd_day": 9}}
        obj = {"ideas": [idea], "findings": [fyi], "goal": {"step": "idea:a"}}
        self.assertEqual(rv.goal_today(obj, {"idea-a": "R-1"})["step"]["id"], "R-1")
        self.assertTrue(rv.goal_today(dict(obj, goal={"step": "loss:b"}))["bad"])
        self.assertIsNone(rv.goal_today(dict(obj, goal={}))["step"])   # an idea counts only when it is named
        fyi["decision_needed"] = True
        self.assertEqual(rv.goal_today(dict(obj, goal={"step": "loss:b"}))["step"]["usd_day"], 9)
        for junk in (None, [], {"goal": "x"}, {"goal": {"looked": "x", "step": 3}}, {"northstar": ["x"]}):
            self.assertEqual(rv.goal_today(junk)["looked"], [])

    def test_notes_mark_money_that_ends_or_repeats(self):
        for i, usd in ((1, 10.5), (2, 20.5), (3, 30.5)):
            self.item(f"R-261201-0{i}", usd)
        rv.ledger_append({"op": "decide", "id": "R-261201-03", "status": "rejected", "by": "jack"})
        res, _ = self._build(self.goal_day({"notes": [
            {"id": "R-261201-01", "lasts": "2027-01-01"}, {"id": "R-261201-02", "same_as": "R-261201-01"},
            {"id": "R-261201-03", "lasts": "2027-01-01"}, {"id": "R-9", "lasts": "2027-01-01"},
            {"id": "R-261201-01", "lasts": "soon"}, {"id": "R-261201-01", "same_as": "R-261201-01"},
            {"id": "R-261201-01"}, "x"]}))
        self.assertEqual(res["goal"]["noted"], ["R-261201-01", "R-261201-02"])
        self.assertEqual(len(res["goal"]["rejected"]), 6)
        st = rv.ledger_state()
        self.assertEqual((st["R-261201-01"]["lasts"], st["R-261201-02"]["same_as"]), ("2027-01-01", "R-261201-01"))
        res, _ = self._build(self.goal_day({"notes": [{"id": "R-261201-01", "lasts": None}]}))
        self.assertIsNone(rv.ledger_state()["R-261201-01"]["lasts"])
        # a new finding carries them inside its own impact
        c = rv._clean_finding({"title": "t", "impact": {"usd_day": 3, "lasts": "2027-01-05", "same_as": "R-1"}})
        self.assertEqual((c["lasts"], c["same_as"]), ("2027-01-05", "R-1"))

    def test_milestones_move_once_and_count_as_progress(self):
        self.plan()
        self.firm([100.0 * i for i in range(40)])
        d = os.path.join(self.review, self.END.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump({"verdict": "v", "northstar_milestones": [
                {"workstream": "edge", "milestone": "E2", "status": "done", "note": "shipped abc123"},
                {"workstream": "risk", "milestone": "R2", "title": "a stress test", "status": "in_progress",
                 "due": "2026-12-20"},
                {"workstream": "nope", "milestone": "X1", "status": "done"},
                {"workstream": "risk", "milestone": "R1", "status": "finished"},
                {"workstream": "risk", "milestone": "R9", "status": "todo"},
                {"workstream": "edge", "now": "two engines"}]}, fh)
        res = rv.ledger_ingest(self.END)["northstar"]
        self.assertEqual((res["updated"], res["added"], len(res["rejected"])), (["edge/E2", "edge"], ["risk/R2"], 3))
        rv.ledger_ingest(self.END)                           # a second ingest moves nothing twice
        self.assertEqual(len(list(rv._iter_jsonl(rv.northstar_log_path()))), 3)
        plan = rv._load_json(rv.northstar_path())
        e2 = plan["workstreams"][0]["milestones"][1]
        self.assertEqual((e2["status"], e2["done_on"], e2["note"]), ("done", "2026-12-10", "shipped abc123"))
        self.assertEqual(plan["workstreams"][0]["now"], "two engines")
        r2 = plan["workstreams"][1]["milestones"][1]
        self.assertEqual((r2["id"], r2["status"], r2["due"]), ("R2", "in_progress", "2026-12-20"))
        st = rv.sec_northstar(self.END, {})["steps"]
        self.assertEqual((st["last_forward"], st["stalled"]), ("2026-12-10", False))
        self.assertEqual(sorted(st["moved_1d"]), ["edge/E2 done", "risk/R2 in_progress"])

    def test_milestones_without_a_plan_are_rejected_not_lost(self):
        d = os.path.join(self.review, self.END.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump({"northstar_milestones": [{"workstream": "edge", "milestone": "E1", "status": "done"}]}, fh)
        res = rv.ledger_ingest(self.END)["northstar"]
        self.assertEqual(res["rejected"][0]["why"], "no moat/northstar.json plan to update")
        self.assertFalse(os.path.exists(rv.northstar_log_path()))

    def test_two_days_without_a_step_forward_is_said_plainly(self):
        self.plan(created="2026-12-07")
        self.firm([100.0 * i for i in range(40)])
        st = rv.sec_northstar(self.END, {})["steps"]
        self.assertEqual((st["stalled"], st["plan_age_days"], st["days_since"]), (True, 3, None))
        rv.ledger_append({"op": "create", "id": "R-261209-01", "day": "2026-12-09", "first_seen": "2026-12-09",
                          "status": "approved", "kind": "northstar", "fingerprint": "northstar-x", "title": "x",
                          "workstream": "risk"})
        rv.ledger_append({"op": "ship", "id": "R-261209-01", "ref": "abc", "at": "2026-12-09T20:00:00Z"})
        st = rv.sec_northstar(self.END, {})["steps"]
        self.assertEqual((st["stalled"], st["days_since"]), (False, 1))
        self.assertEqual(st["set_yesterday"], [{"id": "R-261209-01", "title": "x", "status": "shipped",
                                                "workstream": "risk"}])

    def test_the_numbers_show_even_when_the_analysis_did_not_run(self):
        self.plan(created="2026-12-07")
        self.firm([100.0 * i for i in range(40)])
        self._collect()
        subject, page, text, _ = sr.build(self.END)          # no review.md: the fallback email
        self.assertIn("analysis did not run", subject)
        self.assertIn("2.00x", page)
        self.assertIn("No step forward for 3 days.", page)
        self.assertNotIn("set no step toward the north star", page)   # the analysis did not run: not its miss
        self.assertIn("NO STEP FORWARD FOR 3 DAYS.", text)


class TestProgramEndBuilds(Base):
    """R-261228-07: what the events flagged BUILDING INTO A PROGRAM END went on to do."""
    D1, D2, D3 = date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 9)

    def row(self, **kw):
        return [kw.get(k, 0.0) for k in rv.DAY_FIELDS]

    def pack(self, day, rows, into_end=None):
        conc = {"rows": rows, "into_end": sum("end_flag" in r for r in rows) if into_end is None else into_end}
        os.makedirs(os.path.join(self.review, day.isoformat()), exist_ok=True)
        rv._write_json(os.path.join(self.review, day.isoformat(), "evidence.json"), {"concentration": conc})

    def flagged(self, ev, **kw):
        return {"event": ev, "family": "Fam", "flag": [rv.CONC_END_FLAG], "end_flag": True, "net": 100.0, "way": "bought",
                "program": {"end_et": "12-09 00:00"}, **kw}

    def go(self, *argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(rv.main(["measure-flag", "program-end", *argv]), 0)
        return buf.getvalue()

    def test_one_count_an_event_from_its_first_flag_split_into_the_build_and_the_rest(self):
        self.pack(self.D1, [self.flagged("KXA-1"), {"event": "KXC-1", "flag": ["past 1,000 net"]}])
        self.pack(self.D2, [self.flagged("KXA-1"), self.flagged("KXB-1")], into_end=3)
        # KXA-1-X held 100 and ends the day at 400: three quarters of it was built that day
        self.archive(self.D1, {"KXA-1-X": self.row(rew=5.0, pnl=-30.0, cr=-10.0, pos0=100, pos1=400),
                               "KXB-1-X": self.row(rew=50.0, pnl=-500.0), "KXC-1-X": self.row(pnl=-900.0)})
        self.archive(self.D2, {"KXA-1-X": self.row(rew=2.0, pnl=-48.0, cr=-40.0, pos0=400, pos1=450),
                               "KXB-1-X": self.row(rew=1.0, pnl=7.0, pos0=0, pos1=-50)})
        self.archive(self.D3, {"KXA-1-X": self.row(pnl=20.0, cs=20.0, pos0=450, pos1=0),
                               "KXB-1-X": self.row(pnl=60.0, cr=60.0, pos0=-50, pos1=-50)})
        res = rv.program_end_builds()
        a, b = (next(r for r in res["rows"] if r["event"] == e) for e in ("KXA-1", "KXB-1"))
        self.assertEqual(len(res["rows"]), 2)
        self.assertEqual((a["flag_days"], a["fills_first"], a["carry_first"], a["fills_later"], a["carry_later"]),
                         (["2026-12-07", "2026-12-08"], -20.0, -10.0, -8.0, -20.0))
        self.assertEqual((a["build_carry"], a["build"], a["rew_first"], a["net"]), (-15.0, -35.0, 5.0, -51.0))
        self.assertEqual((b["fills_first"], b["build"], b["net"]), (7.0, 67.0, 68.0))     # from 12/08, not the day before
        self.assertEqual(res["cut"], {"2026-12-08": 1})
        text = self.go()
        for part in ("2 events flagged 2026-12-07 to 2026-12-09", "net +$17.00 = rewards +$8.00, trading +$9.00",
                     "gives up at most $6.00 of rewards: -$38.00 for the class", "1 of 2 lost",
                     "Without its largest event (KXB-1, +$67.00) the build is -$35.00 and the rule +$30.00",
                     "1 flags the packs' tables cut off (12-08 1)"):
            self.assertIn(part, text)
        # the rows are kept, and an event whose pack is gone stays in the count
        path = os.path.join(rv.MOAT_DIR, rv.PROGRAM_END_FILE)
        with open(path, encoding="utf-8") as fh:
            kept = [json.loads(x) for x in fh]
        self.assertEqual([(r["event"], r["to"]) for r in kept], [("KXA-1", "2026-12-09"), ("KXB-1", "2026-12-09")])
        shutil.rmtree(os.path.join(self.review, self.D1.isoformat()))
        self.pack(self.D2, [self.flagged("KXB-1")])
        self.assertEqual(rv.program_end_builds()["rows"], res["rows"])

    def test_a_read_of_other_days_keeps_nothing_and_no_flags_is_said(self):
        self.pack(self.D1, [self.flagged("KXA-1"), self.flagged("KXGONE-1")])
        self.archive(self.D1, {"KXA-1-X": self.row(rew=5.0, pnl=-30.0, pos1=400)})
        self.assertIn("1 flagged event(s) have no archive row", self.go("--to", "2026-12-07"))
        self.assertFalse(os.path.exists(os.path.join(rv.MOAT_DIR, rv.PROGRAM_END_FILE)))
        self.assertIn("No event flagged", self.go("--since", "2026-12-08"))
        self.assertEqual(json.loads(self.go("--to", "2026-12-07", "--json"))["to"], "2026-12-07")


class TestClockSweepFlags(Base):
    """The weekly clock-shift test sweep's report (clock_sweep/sweep.py,
    2026-12-06) raises section 0 flags."""
    NOW = datetime(2026, 12, 8, 9, 30, tzinfo=timezone.utc).timestamp()       # Tue 12/08 04:30 ET
    BOMB = {"test": "test_x.TestY.test_z", "module": "test_x", "last_pass_shift": 3.0, "first_fail_shift": 4.0,
            "fails_at": [7.0, 14.0, 35.0], "trips_after": "2026-12-10T03:00:00Z",
            "trips_by": "2026-12-11T03:00:00Z", "detail": "AssertionError: 3 != 4"}

    def rep(self, **kw):
        r = {"run_id": "20261207T030000Z", "sha": "a" * 40, "status": "complete",
             "started_at": "2026-12-07T03:00:00Z", "ended_at": "2026-12-07T05:40:00Z",
             "modules_total": 194, "modules_done": 194, "bombs": [], "red_today": [], "summary": "s"}
        r.update(kw)
        return r

    def test_no_report_or_a_clean_one_raises_nothing(self):
        self.assertEqual(rv.clock_sweep_flags(DAY, rep={}, now=self.NOW), [])
        self.assertEqual(rv.clock_sweep_flags(DAY, rep=self.rep(), now=self.NOW), [])
        self.assertEqual(rv.clock_sweep_flags(DAY, now=self.NOW), [])           # no file: the task waits on Jack
        os.makedirs(rv.MOAT_DIR, exist_ok=True)
        with open(os.path.join(rv.MOAT_DIR, rv.CLOCK_SWEEP_FILE), "w") as fh:
            fh.write("{not json")
        self.assertEqual(rv.clock_sweep_flags(DAY, now=self.NOW), [])

    def test_a_bomb_is_p1_within_a_week_p2_beyond_and_keeps_its_fingerprint(self):
        far = dict(self.BOMB, test="test_x.TestY.test_far", trips_after="2027-01-05T03:00:00Z",
                   trips_by="2027-01-06T03:00:00Z")
        fl = rv.clock_sweep_flags(DAY, rep=self.rep(bombs=[self.BOMB, far]), now=self.NOW)
        self.assertEqual([(f["kind"], f["severity"]) for f in fl], [("bug", "P1"), ("bug", "P2")])
        self.assertIn("bug", rv.KINDS)
        self.assertTrue(fl[0]["fingerprint"].startswith("tests:clock-bomb-test-x-testy-test-z-"), fl[0]["fingerprint"])
        self.assertNotEqual(fl[0]["fingerprint"], fl[1]["fingerprint"])
        self.assertIn("goes red between 2026-12-10T03:00 and 2026-12-11T03:00 UTC", fl[0]["title"])
        self.assertIn("python -m clock_sweep.sweep bisect test_x.TestY.test_z 3 4", fl[0]["detail"])
        self.assertEqual(fl[0]["evidence"], ["AssertionError: 3 != 4", "passes at +3d; fails at +7d, +14d, +35d"])
        later = rv.clock_sweep_flags(DAY, rep=self.rep(bombs=[self.BOMB]), now=self.NOW + 7 * 86400)
        self.assertEqual(later[0]["fingerprint"], fl[0]["fingerprint"])     # next week: the same ledger item
        self.assertIn("is red now", later[0]["title"])
        self.assertEqual(later[0]["severity"], "P1")

    def test_red_today_is_one_flag_per_sweep(self):
        red = [{"test": "test_a.T.test_1", "detail": "boom"},
               {"test": "test_b", "detail": "the module's run ended rc timeout with no test result"}]
        fl = rv.clock_sweep_flags(DAY, rep=self.rep(red_today=red), now=self.NOW)
        self.assertEqual([(f["fingerprint"], f["kind"], f["severity"]) for f in fl],
                         [("tests:red-on-main-20261207", "bug", "P2")])
        self.assertIn("2 test(s) fail on main", fl[0]["title"])
        self.assertEqual(fl[0]["evidence"][0], "test_a.T.test_1: boom")

    def test_a_stale_stopped_or_failed_sweep_is_an_ops_flag_and_the_switch_turns_it_off(self):
        fl = rv.clock_sweep_flags(DAY, rep=self.rep(ended_at="2026-11-25T05:00:00Z"), now=self.NOW)
        self.assertEqual([(f["fingerprint"], f["severity"]) for f in fl], [("ops:clock-sweep-stale", "P2")])
        self.assertIn("in 13 days", fl[0]["title"])
        fl = rv.clock_sweep_flags(DAY, rep=self.rep(status="stopped", modules_done=12,
                                                    stop_reason="the STOP file is there (x)"), now=self.NOW)
        self.assertEqual([f["fingerprint"] for f in fl], ["ops:clock-sweep-stopped-20261207"])
        self.assertIn("20261207 stopped: the STOP file is there", fl[0]["title"])
        self.assertIn("12 of 194 test modules ran", fl[0]["detail"])
        fl = rv.clock_sweep_flags(DAY, rep=self.rep(status="failed", error="Traceback (x)\nRuntimeError: the "
                                                    "harness probe failed: y"), now=self.NOW)
        self.assertEqual([f["fingerprint"] for f in fl], ["ops:clock-sweep-failed-20261207"])
        self.assertIn("RuntimeError: the harness probe failed: y", fl[0]["title"])
        with mock.patch.dict(os.environ, {"IMM_REVIEW_CLOCK_SWEEP": "0"}):
            self.assertEqual(rv.clock_sweep_flags(DAY, rep=self.rep(bombs=[self.BOMB]), now=self.NOW), [])

    # ---- which bombs are new since the sweep before (R-261227-08)
    def log_rows(self):
        a, b_, c = "test_a.T.test_1", "test_b.T.test_2", "test_c.T.test_3"
        return [{"run_id": "20261116T030000Z", "status": "complete", "modules_total": 190, "bombs": [b_]},
                {"run_id": "20261123T030000Z", "status": "complete", "modules_total": 192, "bombs": [a, b_]},
                {"run_id": "20261126T120000Z", "status": "complete", "modules_total": 2, "bombs": []},      # by hand
                {"run_id": "20261130T030000Z", "status": "complete", "modules_total": 193, "bombs": [a, b_, c]},
                {"run_id": "20261203T030000Z", "status": "stopped", "modules_total": 193, "bombs": []},
                {"run_id": "20261207T030000Z", "status": "complete", "modules_total": 194, "bombs": [a, "test_x.TestY.test_z"]},
                {"run_id": "20261214T030000Z", "status": "complete", "modules_total": 194, "bombs": []}]     # a later one

    def test_the_sweeps_own_log_says_which_bombs_are_new_which_stayed_and_which_left(self):
        a = dict(self.BOMB, test="test_a.T.test_1", module="test_a")
        h = rv.bomb_history(self.rep(bombs=[self.BOMB, a]), self.log_rows())
        self.assertEqual(h["prev"], "20261130T030000Z")                  # not the stopped sweep, nor the later one
        self.assertEqual(h["since"], {"test_x.TestY.test_z": ("20261207T030000Z", 1),      # new in this sweep
                                      "test_a.T.test_1": ("20261123T030000Z", 3)})         # the 2-module run is no gap
        self.assertEqual(h["left"], ["test_b.T.test_2", "test_c.T.test_3"])
        # no earlier sweep, a report that did not finish, no log: nothing to compare with
        for rep, rows in ((self.rep(bombs=[a]), self.log_rows()[:0]),
                          (self.rep(bombs=[a], status="stopped"), self.log_rows()),
                          (self.rep(bombs=[a], run_id="20261101T030000Z"), self.log_rows())):
            self.assertEqual(rv.bomb_history(rep, rows), {"prev": None, "since": {}, "left": []})
        self.assertEqual(rv.bomb_history(self.rep(bombs=[a])), {"prev": None, "since": {}, "left": []})   # no file
        # a report on a few modules by hand is no list either: nothing "left" it
        self.assertEqual(rv.bomb_history(self.rep(bombs=[], modules_total=2), self.log_rows()),
                         {"prev": None, "since": {}, "left": []})

    def test_a_bomb_flag_says_new_or_since_when_what_left_and_what_main_did_since(self):
        os.makedirs(rv.MOAT_DIR, exist_ok=True)
        with open(os.path.join(rv.MOAT_DIR, rv.CLOCK_SWEEP_LOG), "w") as fh:
            fh.write("".join(json.dumps(r) + "\n" for r in self.log_rows()) + "{torn\n")
        a = dict(self.BOMB, test="test_a.T.test_1", module="test_a")
        asked = []

        def git(*args, **kw):
            asked.append(args)
            return (0, "abc1234 pin the clock\n") if "test_a.py" in args else (0, "")
        with mock.patch.object(rv, "_git", git):
            fl = rv.clock_sweep_flags(DAY, rep=self.rep(bombs=[self.BOMB, a]), now=self.NOW)
        self.assertEqual(fl[0]["evidence"][2:],
                         ["NEW in this sweep: the sweep of 11-30 did not list it",
                          "left the list since the sweep of 11-30: test_b.T.test_2, test_c.T.test_3",
                          "no commit on main since the swept sha touches test_x.py or the module it tests"])
        self.assertEqual(fl[1]["evidence"][2:],
                         ["listed since the sweep of 11-23, 3 sweeps running",        # what left is said once
                          "on main since the swept sha, touching test_a: abc1234 pin the clock"])
        self.assertEqual(asked[0], ("log", "-3", "--format=%h %s", "a" * 40 + "..main", "--", "test_x.py", "x.py"))
        # git cannot say (the sha is not here): no line about commits, and nothing else changes
        with mock.patch.object(rv, "_git", lambda *a_, **k: (128, "fatal: bad revision")):
            fl = rv.clock_sweep_flags(DAY, rep=self.rep(bombs=[self.BOMB]), now=self.NOW)
        self.assertEqual(len(fl[0]["evidence"]), 4)
        self.assertNotIn("commit", " ".join(fl[0]["evidence"]))

    def test_a_bomb_that_fails_from_the_first_day_of_any_shift_is_called_a_likely_harness_mix(self):
        # 12/20, 12/26 and 12/28: each such "bomb" was a test setting the shifted clock beside the box's own
        mix = dict(self.BOMB, last_pass_shift=0.0, first_fail_shift=1.0)
        fl = rv.clock_sweep_flags(DAY, rep=self.rep(bombs=[mix, self.BOMB]), now=self.NOW)
        self.assertIn("it fails from the first day of any shift, so no calendar date is behind it", fl[0]["evidence"][-1])
        self.assertEqual(len(fl[1]["evidence"]), 2)                      # passes at +3d: a date may be behind it

    def test_section_0_reads_the_report_where_the_sweep_writes_it(self):
        from clock_sweep import sweep
        self.assertEqual(os.path.relpath(sweep.DEFAULT_REPORT, sweep.STATUS_DIR),
                         os.path.join("daily_review", "moat", rv.CLOCK_SWEEP_FILE))
        self.assertEqual(os.path.relpath(rv.MOAT_DIR, rv.STATUS_DIR), os.path.join("daily_review", "moat"))
        os.makedirs(rv.MOAT_DIR, exist_ok=True)
        ended = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(os.path.join(rv.MOAT_DIR, rv.CLOCK_SWEEP_FILE), "w") as fh:
            json.dump(self.rep(ended_at=ended, red_today=[{"test": "test_a.T.test_1", "detail": "boom"}]), fh)
        fps = [f["fingerprint"] for f in rv.sec_flags(DAY, {"system": {}})["flags"]]
        self.assertIn("tests:red-on-main-20261207", fps)
        with mock.patch.object(rv, "clock_sweep_flags", side_effect=ValueError("bad report")):
            fl = rv.sec_flags(DAY, {"system": {}})["flags"]
        self.assertEqual([(f["fingerprint"], f["title"]) for f in fl if "clock" in f["fingerprint"]],
                         [("ops:clock-sweep-read-failed", "The clock-shift sweep's report could not be read")])

    # ---- the morning's re-run of what the sweep called red (R-261214-05)
    def rerun(self, **mods):
        return {"at": "2026-12-15T09:41:07Z", "sha": "b" * 10, "error": None, "not_run": {},
                "modules": {m: {"rc": rc, "ran": 22, "secs": 14.2, "failed": failed} for m, (rc, failed) in mods.items()}}

    def test_a_tripped_bomb_green_on_the_morning_rerun_is_not_flagged(self):
        tripped = self.NOW + 7 * 86400                              # 12/15: the bomb tripped on 12/11
        rep = self.rep(bombs=[self.BOMB])
        self.assertEqual(len(rv.clock_sweep_flags(DAY, rep=rep, now=tripped)), 1)         # no re-run: as before
        self.assertEqual(rv.clock_sweep_flags(DAY, rep=rep, now=tripped, rerun=self.rerun(test_x=(0, []))), [])
        # still red: the flag stays P1 and says what the re-run saw
        fl = rv.clock_sweep_flags(DAY, rep=rep, now=tripped,
                                  rerun=self.rerun(test_x=(1, ["test_x.TestY.test_z"])))
        self.assertEqual((fl[0]["severity"], fl[0]["evidence"][-1]),
                         ("P1", "re-run at 2026-12-15T09:41 UTC (main bbbbbbbbbb): test_x rc 1, this test failed again"))
        self.assertIn("is red now", fl[0]["title"])
        # its class failing (setUpClass) is this test failing; another test's failure is said as such
        fl = rv.clock_sweep_flags(DAY, rep=rep, now=tripped, rerun=self.rerun(test_x=(1, ["test_x.TestY"])))
        self.assertTrue(fl[0]["evidence"][-1].endswith("this test failed again"))
        fl = rv.clock_sweep_flags(DAY, rep=rep, now=tripped, rerun=self.rerun(test_x=(1, ["test_x.TestQ.test_other"])))
        self.assertTrue(fl[0]["evidence"][-1].endswith("test_x rc 1, this test is not among its 1 failure(s)"))
        # a timeout is not green
        fl = rv.clock_sweep_flags(DAY, rep=rep, now=tripped, rerun=self.rerun(test_x=("timeout", [])))
        self.assertTrue(fl[0]["evidence"][-1].endswith("test_x rc timeout, no test result (a timeout or a crash)"))
        # not re-run: the flag stays and says why
        nr = dict(self.rerun(), not_run={"test_x": "310 MB of RAM free, under the sweep's 600 MB floor"})
        fl = rv.clock_sweep_flags(DAY, rep=rep, now=tripped, rerun=nr)
        self.assertEqual(fl[0]["evidence"][-1],
                         "not re-run this morning: 310 MB of RAM free, under the sweep's 600 MB floor")
        # the switch off, or a re-run that never looked at the module: the report's flag, unchanged
        for rr in ({"off": True}, self.rerun(test_other=(0, [])), {}):
            self.assertEqual(rv.clock_sweep_flags(DAY, rep=rep, now=tripped, rerun=rr),
                             rv.clock_sweep_flags(DAY, rep=rep, now=tripped))
        # a bomb whose date is still ahead keeps its flag whatever the module did today
        ahead = rv.clock_sweep_flags(DAY, rep=rep, now=self.NOW, rerun=self.rerun(test_x=(0, [])))
        self.assertEqual(ahead, rv.clock_sweep_flags(DAY, rep=rep, now=self.NOW))
        self.assertIn("goes red", ahead[0]["title"])

    def test_red_today_keeps_only_what_is_still_red_on_the_rerun(self):
        red = [{"test": "test_a.T.test_1", "detail": "boom"}, {"test": "test_b.T.test_2", "detail": "bang"}]
        rep = self.rep(red_today=red)
        fl = rv.clock_sweep_flags(DAY, rep=rep, now=self.NOW,
                                  rerun=self.rerun(test_a=(0, []), test_b=(1, ["test_b.T.test_2"])))
        self.assertEqual(len(fl), 1)
        self.assertIn("1 test(s) fail on main", fl[0]["title"])
        self.assertIn("1 more the sweep called red are green on this morning's re-run and are left out.", fl[0]["detail"])
        self.assertEqual(fl[0]["evidence"], ["re-run at 2026-12-15T09:41 UTC (main bbbbbbbbbb): test_b rc 1, "
                                             "this test failed again", "test_b.T.test_2: bang"])
        self.assertEqual(rv.clock_sweep_flags(DAY, rep=rep, now=self.NOW,
                                              rerun=self.rerun(test_a=(0, []), test_b=(0, []))), [])

    def test_the_rerun_names_only_tripped_bombs_and_red_tests_by_module(self):
        far = dict(self.BOMB, test="test_far.T.test_f", module="test_far", trips_by="2027-01-06T03:00:00Z")
        odd = [{"test": "..\\evil.T.test_1"}, {"test": "os.path"}, {"test": "test_b"}, {"test": ""}]
        rep = self.rep(bombs=[self.BOMB, far], red_today=odd)
        self.assertEqual(rv.bomb_rerun_targets(rep, self.NOW), ["test_b"])                 # no bomb has tripped yet
        self.assertEqual(rv.bomb_rerun_targets(rep, self.NOW + 7 * 86400), ["test_b", "test_x"])
        self.assertEqual(rv.bomb_rerun_targets({}, self.NOW), [])
        rv._bomb_rerun_run.side_effect = None
        rv._bomb_rerun_run.return_value = {"at": "t", "modules": {}}
        self.assertEqual(rv.clock_sweep_rerun(DAY, rep=rep, now=self.NOW + 7 * 86400), {"at": "t", "modules": {}})
        rv._bomb_rerun_run.assert_called_once_with(DAY, ["test_b", "test_x"])
        rv._bomb_rerun_run.reset_mock()
        self.assertEqual(rv.clock_sweep_rerun(DAY, rep=self.rep(bombs=[far]), now=self.NOW), {})   # nothing red now
        self.assertEqual(rv.clock_sweep_rerun(DAY, now=self.NOW), {})                              # no report
        with mock.patch.dict(os.environ, {"IMM_REVIEW_BOMB_RERUN": "0"}):
            self.assertEqual(rv.clock_sweep_rerun(DAY, rep=rep, now=self.NOW + 7 * 86400), {"off": True})
        with mock.patch.dict(os.environ, {"IMM_REVIEW_CLOCK_SWEEP": "0"}):
            self.assertEqual(rv.clock_sweep_rerun(DAY, rep=rep, now=self.NOW + 7 * 86400), {})
        rv._bomb_rerun_run.assert_not_called()

    def test_the_real_rerun_is_the_sweeps_plain_run_in_its_own_copy(self):
        from clock_sweep import sweep
        calls = []
        copy = os.path.join(self.root, "work", "20261215T094100Z-cccccccccc")
        os.makedirs(copy)
        for m in ("test_x", "test_slow"):
            open(os.path.join(copy, m + ".py"), "w").close()

        def run(cp, targets, shift, log, cfg):
            calls.append((cp, targets, shift, log, cfg.timeout, cfg.work_root, cfg.repo, cfg.rev))
            return ({"rc": 0, "ran": 22, "secs": 14.2, "failed": {}} if targets == ["test_x"] else
                    {"rc": "timeout", "ran": None, "secs": 300.0, "failed": {}})

        with mock.patch.dict(os.environ, {"IMM_REVIEW_BOMB_RERUN_WORK": os.path.join(self.root, "work")}), \
                mock.patch.object(sweep, "avail_mb", return_value=4000.0), \
                mock.patch.object(sweep, "prepare_copy", return_value=(copy, "c" * 40, [])) as prep, \
                mock.patch.object(sweep, "sandbox_first", return_value=[]) as first, \
                mock.patch.object(sweep, "run_unittest", side_effect=run), \
                mock.patch.object(sweep, "rmtree") as rm:
            out = _REAL_BOMB_RERUN(DAY, ["test_gone", "test_slow", "test_x"])
        self.assertEqual((prep.call_args[0][0], prep.call_args[0][1], prep.call_args[0][2]),
                         (self.root, "main", os.path.join(self.root, "work")))
        first.assert_called_once_with(copy)                           # install() above the KL imports, in the copy
        rm.assert_called_once_with(copy)
        logs = os.path.join(self.review, DAY.isoformat(), "bomb_rerun")
        self.assertEqual([(c[1], c[2], c[3], c[4]) for c in calls],  # one module a run, by name, plain, 300 s
                         [(["test_slow"], None, os.path.join(logs, "test_slow.log"), 300.0),
                          (["test_x"], None, os.path.join(logs, "test_x.log"), 300.0)])
        self.assertTrue(all(c[0] == copy for c in calls))
        self.assertNotEqual(os.path.normcase(calls[0][5]), os.path.normcase(sweep.DEFAULT_WORK))   # never the sweep's folder
        self.assertEqual((out["sha"], out["error"], out["not_run"]),
                         ("c" * 10, None, {"test_gone": "no such test module at main"}))
        self.assertEqual(out["modules"], {"test_slow": {"rc": "timeout", "ran": None, "secs": 300.0, "failed": []},
                                          "test_x": {"rc": 0, "ran": 22, "secs": 14.2, "failed": []}})
        # under the sweep's RAM floor nothing is cloned or run
        with mock.patch.object(sweep, "avail_mb", return_value=310.0), \
                mock.patch.object(sweep, "prepare_copy", side_effect=AssertionError("no clone")):
            out = _REAL_BOMB_RERUN(DAY, ["test_x"])
        self.assertEqual((out["modules"], out["not_run"]),
                         ({}, {"test_x": "310 MB of RAM free, under the sweep's 600 MB floor"}))
        # a clone that fails leaves every module not re-run, and the error is kept
        with mock.patch.object(sweep, "avail_mb", return_value=4000.0), \
                mock.patch.object(sweep, "prepare_copy", side_effect=RuntimeError("git clone: rc 128")):
            out = _REAL_BOMB_RERUN(DAY, ["test_x"])
        self.assertEqual((out["error"], out["not_run"]),
                         ("RuntimeError: git clone: rc 128", {"test_x": "the re-run failed before it"}))

    def test_the_reruns_see_no_claude_sign_in_and_the_collector_keeps_its_own(self):
        # R-261227-04: the review's launcher exports the sign-in; a test that asserts it is absent
        # read red only inside the review
        from clock_sweep import sweep
        copy = os.path.join(self.root, "work", "20261228T094100Z-dddddddddd")
        os.makedirs(copy)
        open(os.path.join(copy, "test_x.py"), "w").close()
        seen = []
        mine = {"CLAUDE_CODE_OAUTH_TOKEN": "tok", "ANTHROPIC_API_KEY": "key", "ANTHROPIC_AUTH_TOKEN": "auth",
                "IMM_REVIEW_BOMB_RERUN_WORK": os.path.join(self.root, "work")}

        def run(cp, targets, shift, log, cfg):
            seen.append(sweep.child_env(shift))                # what the real run hands its test process
            return {"rc": 0, "ran": 1, "secs": 1.0, "failed": {}}

        for prep in ({"return_value": (copy, "d" * 40, [])}, {"side_effect": RuntimeError("git clone: rc 128")}):
            with mock.patch.dict(os.environ, mine), \
                    mock.patch.object(sweep, "avail_mb", return_value=4000.0), \
                    mock.patch.object(sweep, "prepare_copy", **prep), \
                    mock.patch.object(sweep, "sandbox_first", return_value=[]), \
                    mock.patch.object(sweep, "run_unittest", side_effect=run), \
                    mock.patch.object(sweep, "rmtree"):
                _REAL_BOMB_RERUN(DAY, ["test_x"])
                for k in rv.RERUN_ENV_DROP:                      # back, also after a re-run that failed
                    self.assertEqual(os.environ[k], mine[k])
        self.assertEqual(len(seen), 1)
        # names only: a failure here must never print the environment, which holds the box's secrets
        self.assertEqual([k for k in rv.RERUN_ENV_DROP if k in seen[0]], [])
        self.assertEqual(seen[0]["IMM_REVIEW_BOMB_RERUN_WORK"], mine["IMM_REVIEW_BOMB_RERUN_WORK"])   # the rest stays

    def test_the_tests_of_the_days_changed_files_are_named_smallest_first(self):
        for m, n in (("test_foo", 900), ("test_bar", 50), ("test_incentive_mm", 9), ("test_done", 5)):
            with open(os.path.join(self.root, m + ".py"), "w") as fh:
                fh.write("#" * n)
        commits = [{"names": ["foo.py", "bar.py", "incentive_mm.py", "notes.md", "no_tests_here.py"]},
                   {"names": ["test_foo.py", "test_incentive_mm.py", "done.py", "clock_sweep/bar.py"]}, {}]
        self.assertEqual(rv.touched_test_modules(commits, ("test_done",)), ["test_bar", "test_foo"])
        self.assertEqual(rv.touched_test_modules([]), [])
        rv._bomb_rerun_run.side_effect = None
        rv._bomb_rerun_run.return_value = {"at": "t", "modules": {}}
        with mock.patch.object(rv, "sec_changes_commits", return_value=commits):
            self.assertEqual(rv.touched_rerun(DAY, ("test_done",)), {"at": "t", "modules": {}})
            # R-261223-11: by risk under a time budget (foo_fair-like files first), not the 3 smallest
            rv._bomb_rerun_run.assert_called_once_with(DAY, ["test_bar", "test_foo"], rv.TOUCHED_NO_CAP, 300.0, True)
            rv._bomb_rerun_run.reset_mock()
            with mock.patch.dict(os.environ, {"IMM_REVIEW_TOUCHED_TESTS_SECS": "0"}):
                rv.touched_rerun(DAY, ("test_done",))
            rv._bomb_rerun_run.assert_called_once_with(DAY, ["test_bar", "test_foo"], 3, 300.0, True)
            rv._bomb_rerun_run.reset_mock()
            rv._write_json(os.path.join(rv.MOAT_DIR, rv.CLOCK_SWEEP_FILE), {"run_id": "r", "bombs": [
                {"test": "test_foo.X.test_y", "module": "test_foo"}], "red_today": []})
            with mock.patch.dict(os.environ, {"IMM_REVIEW_TOUCHED_TESTS_SECS": "90"}):
                rv.touched_rerun(DAY, ("test_done",))
            rv._bomb_rerun_run.assert_called_once_with(DAY, ["test_foo", "test_bar"], rv.TOUCHED_NO_CAP, 90.0, True)
            rv._bomb_rerun_run.reset_mock()
            with mock.patch.dict(os.environ, {"IMM_REVIEW_RERUN_TOUCHED": "0"}):
                self.assertEqual(rv.touched_rerun(DAY), {"off": True})
        with mock.patch.object(rv, "sec_changes_commits", return_value=[]):
            self.assertEqual(rv.touched_rerun(DAY), {})
        rv._bomb_rerun_run.assert_not_called()

    def test_the_budget_holds_the_whole_run_and_the_cap_holds(self):
        from clock_sweep import sweep
        copy = os.path.join(self.root, "work", "c")
        os.makedirs(copy)
        for m in ("test_a", "test_b", "test_c"):
            open(os.path.join(copy, m + ".py"), "w").close()
        clock, seen = [1000.0], []

        def run(cp, targets, shift, log, cfg):
            seen.append((targets[0], round(cfg.timeout)))
            clock[0] += 200.0
            return {"rc": 0, "ran": 1, "secs": 200.0, "failed": {}}

        def go(mods, **kw):
            clock[0], seen[:] = 1000.0, []
            with mock.patch.object(sweep, "avail_mb", return_value=4000.0), \
                    mock.patch.object(sweep, "prepare_copy", return_value=(copy, "c" * 40, [])), \
                    mock.patch.object(sweep, "sandbox_first", return_value=[]), \
                    mock.patch.object(sweep, "run_unittest", side_effect=run), \
                    mock.patch.object(sweep, "rmtree"), \
                    mock.patch.object(rv.time, "time", side_effect=lambda: clock[0]):
                return _REAL_BOMB_RERUN(DAY, mods, **kw)

        out = go(["test_a", "test_b", "test_c"], cap=3, budget_s=300.0, all_in=True)
        self.assertEqual(seen, [("test_a", 300), ("test_b", 100)])          # the second gets what is left
        self.assertEqual(out["not_run"], {"test_c": "past the re-run's 300 s budget"})
        out = go(["test_a", "test_b"], cap=1, budget_s=300.0, all_in=True)
        self.assertEqual(out["not_run"], {"test_b": "past the cap of 1 modules a morning"})

    def test_the_budget_cut_is_no_timeout_and_the_quick_ones_go_first(self):
        # R-261228-04: test_imm_dashboard got the last 65 s of the budget and read "rc timeout";
        # by hand it was green in 115 s
        from clock_sweep import sweep
        copy = os.path.join(self.root, "work", "c")
        os.makedirs(copy)
        for m in ("test_a", "test_b", "test_c", "test_d"):
            open(os.path.join(copy, m + ".py"), "w").close()
        times = os.path.join(rv.MOAT_DIR, rv.TEST_TIMES_FILE)
        clock, need, seen = [1000.0], {}, []

        def run(cp, targets, shift, log, cfg):
            seen.append(targets[0])
            t = min(need[targets[0]], cfg.timeout)
            clock[0] += t
            return {"rc": 0 if t == need[targets[0]] else "timeout", "ran": 1, "secs": t, "failed": {}}

        def go(mods, all_in=True, **secs):
            clock[0], seen[:] = 1000.0, []
            need.clear()
            need.update(secs)
            with mock.patch.object(sweep, "avail_mb", return_value=4000.0), \
                    mock.patch.object(sweep, "prepare_copy", return_value=(copy, "c" * 40, [])), \
                    mock.patch.object(sweep, "sandbox_first", return_value=[]), \
                    mock.patch.object(sweep, "run_unittest", side_effect=run), \
                    mock.patch.object(sweep, "rmtree"), \
                    mock.patch.object(rv.time, "time", side_effect=lambda: clock[0]):
                return _REAL_BOMB_RERUN(DAY, mods, 200, 300.0, all_in)

        # never timed: it gets what is left and is cut; only the green one's time is kept
        out = go(["test_a", "test_b"], test_a=235.0, test_b=115.0)
        self.assertEqual(out["modules"]["test_b"], {"rc": "BUDGET CUT", "ran": 1, "secs": 65.0, "failed": [],
                                                    "given_secs": 65.0, "known_secs": None})
        self.assertEqual(rv.test_times(), {"test_a": 235.0})
        self.assertEqual(rv._load_json(times)["test_a"]["sha"], "c" * 10)
        self.assertEqual(rv.touched_flags(out), [])
        line = rv._touched_line(out)
        self.assertIn("ran 1 of 2 touched modules, 1 cut by the budget, 0 never reached. At ", line)
        self.assertIn("test_b BUDGET CUT after 65 s, no result (never timed)", line)
        self.assertNotIn("timeout", line)
        # known to need more than is left: not started, and the next one that fits runs
        rv._write_json(times, {"test_b": {"secs": 115.0}, "test_c": {"secs": 30.0}, "test_odd": 3})
        out = go(["test_a", "test_b", "test_c"], test_a=235.0, test_b=115.0, test_c=31.0)
        self.assertEqual(seen, ["test_a", "test_c"])
        self.assertEqual(out["not_run"], {"test_b": "needs about 115 s, 65 s left of the re-run's 300 s budget"})
        self.assertEqual(rv.test_times(), {"test_a": 235.0, "test_b": 115.0, "test_c": 31.0})
        self.assertIn("ran 2 of 3 touched modules, 0 cut by the budget, 1 never reached", rv._touched_line(out))
        # a little over its last time and cut: the budget. Far over it: a timeout, as before
        rv._write_json(times, {"test_b": {"secs": 60.0}, "test_c": {"secs": 20.0}})
        out = go(["test_a", "test_b"], test_a=235.0, test_b=70.0)
        self.assertEqual((out["modules"]["test_b"]["rc"], out["modules"]["test_b"]["known_secs"]), ("BUDGET CUT", 60.0))
        self.assertIn("after 65 s, no result (its last green run took 60 s)", rv._touched_line(out))
        out = go(["test_a", "test_c"], test_a=235.0, test_c=900.0)
        self.assertEqual(out["modules"]["test_c"], {"rc": "timeout", "ran": 1, "secs": 65.0, "failed": []})
        # the sweep's own re-run has no such budget: its 300 s stay a timeout
        self.assertEqual(go(["test_d"], all_in=False, test_d=900.0)["modules"]["test_d"]["rc"], "timeout")
        # the order: risk first, then the known times, then the never timed by size
        for m, n in (("test_q", 10), ("test_r", 20), ("test_s", 30), ("test_t", 5)):
            with open(os.path.join(self.root, m + ".py"), "w") as fh:
                fh.write("#" * n)
        rv._write_json(times, {"test_r": {"secs": 9.0}, "test_s": {"secs": 2.0}})
        commits = [{"names": ["q.py", "r.py", "s.py", "t.py"]}]
        with mock.patch.object(rv, "change_kind", return_value=""):
            self.assertEqual(rv.touched_test_modules(commits, (), set()), ["test_s", "test_r", "test_t", "test_q"])
            self.assertEqual(rv.touched_test_modules(commits, (), {"test_q"}), ["test_q", "test_s", "test_r", "test_t"])
        self.assertEqual(rv.touched_test_modules(commits), ["test_t", "test_q", "test_r", "test_s"])   # the old cap

    def test_a_red_module_of_the_days_commits_is_a_flag_and_a_line(self):
        rr = self.rerun(test_x=(1, ["test_x.TestY.test_z"]), test_ok=(0, []), test_slow=("timeout", []))
        rr["not_run"] = {"test_big": "past the cap of 3 modules a morning"}
        flags = rv.touched_flags(rr)
        self.assertEqual([(f["fingerprint"], f["kind"], f["severity"]) for f in flags],
                         [("tests:red-on-main-" + rv._slug("test_x"), "bug", "P2")])
        self.assertIn("test_x.TestY.test_z", flags[0]["evidence"])
        for none in (None, {}, {"off": True}, {"error": "x", "modules": {}, "not_run": {}}):
            self.assertEqual(rv.touched_flags(none), [])
        line = rv._touched_line(rr)
        for part in ("test_x rc 1", "test_ok rc 0", "test_slow rc timeout", "test_big NOT RUN (past the cap"):
            self.assertIn(part, line)
        self.assertEqual(rv._touched_line({}), "")
        self.assertTrue(rv._touched_line({"off": True}).endswith("OFF (IMM_REVIEW_RERUN_TOUCHED=0)."))
        # through collect: the flag in section 0, the line in section 6, a crash costs neither
        rv._bomb_rerun_run.side_effect = None
        rv._bomb_rerun_run.return_value = rr
        for side, want in ((None, 1), (OSError("disk"), 0)):
            rv._bomb_rerun_run.side_effect = side
            with mock.patch.object(rv, "_ps_json", return_value=[]), \
                    mock.patch.object(rv, "_run", return_value=(0, "")), \
                    mock.patch.object(rv, "touched_test_modules", return_value=["test_x"]):
                ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
            self.assertNotIn("error", ev["system"])
            fl = [f for f in rv.sec_flags(DAY, ev)["flags"] if f["fingerprint"].startswith("tests:red-on-main-")]
            self.assertEqual(len(fl), want)
            with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
                self.assertIn("Tests of the files the day's commits changed (R-261220-11", fh.read())

    REFUSED = "566 MB of RAM free, under the sweep's 600 MB floor"

    def test_modules_refused_for_memory_are_tried_once_more_and_flagged_if_still_not_run(self):
        # R-261226-10: on 12/26 none of the day's 42 modules ran, and only section 6 said so
        low = {"at": "2026-12-26T08:40:00Z", "sha": None, "error": None, "modules": {},
               "not_run": {"test_b": self.REFUSED, "test_a": self.REFUSED}}
        with mock.patch.object(rv, "_ps_json", return_value=[]),                 mock.patch.object(rv, "_run", return_value=(0, "")),                 mock.patch.object(rv, "touched_test_modules", return_value=["test_b", "test_a"]):
            for second, runs, flagged in ((self.rerun(test_b=(0, []), test_a=(0, [])), 2, None),
                                          (dict(self.rerun(test_b=(0, [])), not_run={"test_a": self.REFUSED}), 2,
                                           "1 of 2 test modules"),
                                          (dict(low), 2, "2 of 2 test modules"),
                                          (OSError("disk"), 2, "2 of 2 test modules")):
                rv._bomb_rerun_run.reset_mock()
                rv._bomb_rerun_run.side_effect = [dict(low, not_run=dict(low["not_run"])), second]
                ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
                self.assertEqual(rv._bomb_rerun_run.call_count, runs)
                # the same modules, in the order of risk, under the same budget
                self.assertEqual(*[c.args for c in rv._bomb_rerun_run.call_args_list])
                fl = [f for f in rv.sec_flags(DAY, ev)["flags"] if "commit-tests-not-run" in f["fingerprint"]]
                self.assertEqual([f["fingerprint"] for f in fl],
                                 [f"ops:commit-tests-not-run-{DAY.isoformat()}"] if flagged else [])
                if flagged:
                    self.assertIn(flagged, fl[0]["title"])
                    self.assertIn("566 MB", str(fl[0]["evidence"]))
            # the switch off: inside the system section, one try, the flag still raised
            rv._bomb_rerun_run.reset_mock()
            rv._bomb_rerun_run.side_effect = [low]
            with mock.patch.dict(os.environ, {"IMM_REVIEW_COMMIT_TESTS_FIRST": "0"}):
                ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
            self.assertEqual(rv._bomb_rerun_run.call_count, 1)
            self.assertEqual(len(rv.touched_not_run_flags(DAY, ev["system"]["touched_rerun"])), 1)

    def test_only_a_memory_refusal_is_retried_or_flagged(self):
        rr = dict(self.rerun(test_x=(0, [])), not_run={"test_y": "past the re-run's 300 s budget",
                                                       "test_z": "no such test module at main"})
        self.assertEqual(rv.touched_not_run_flags(DAY, rr), [])
        rv.retry_ram_refused(DAY, {"touched_rerun": rr, "clock_sweep_rerun": {}})
        rv._bomb_rerun_run.assert_not_called()
        for none in (None, {}, {"off": True}, {"error": "x", "modules": {}, "not_run": {}}):
            self.assertEqual(rv.touched_not_run_flags(DAY, none), [])
        # one the sweep's own second try ran is not run again for the commits
        rv._bomb_rerun_run.side_effect = [self.rerun(test_x=(0, []))]
        sy = {"clock_sweep_rerun": {"modules": {}, "not_run": {"test_x": self.REFUSED}},
              "touched_rerun": {"modules": {}, "not_run": {"test_x": self.REFUSED}}}
        rv.retry_ram_refused(DAY, sy)
        rv._bomb_rerun_run.assert_called_once_with(DAY, ["test_x"])
        self.assertEqual(sy["touched_rerun"]["not_run"], {})

    def test_the_refusal_the_sweep_floor_gives_is_the_one_the_retry_reads(self):
        from clock_sweep import sweep
        with mock.patch.object(sweep, "avail_mb", return_value=566.0):
            out = _REAL_BOMB_RERUN(DAY, ["test_b", "test_a"])
        self.assertEqual(rv.ram_refused(out), ["test_b", "test_a"])

    def test_the_commit_tests_run_before_the_heavy_sections(self):
        order = []
        with mock.patch.object(rv, "commit_test_pass", side_effect=lambda d: order.append("tests") or {}),                 mock.patch.object(rv, "sec_exits", side_effect=lambda d: order.append("exits") or {}),                 mock.patch.object(rv, "sec_system", side_effect=lambda d, **kw: order.append("system") or {}):
            rv.collect(DAY, bootstrap_days=0, only=["exits", "system"])
            self.assertEqual(order, ["tests", "exits", "system"])
            order.clear()
            rv.collect(DAY, bootstrap_days=0, only=["exits"])
            self.assertEqual(order, ["exits"])

    def test_collect_reruns_and_section_0_and_6_read_it(self):
        ended = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        gone = dict(self.BOMB, trips_after="2026-11-01T03:00:00Z", trips_by="2026-11-02T03:00:00Z")
        self.write_rep(self.rep(ended_at=ended, shifts=[7.0], bombs=[gone]))
        rv._bomb_rerun_run.side_effect = None
        rv._bomb_rerun_run.return_value = self.rerun(test_x=(0, []))
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
        rv._bomb_rerun_run.assert_called_once_with(DAY, ["test_x"])
        self.assertEqual(ev["system"]["clock_sweep_rerun"]["modules"]["test_x"]["rc"], 0)
        self.assertEqual([f for f in rv.sec_flags(DAY, ev)["flags"] if "clock-bomb" in f["fingerprint"]], [])
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read().splitlines()
        i = next(n for n, x in enumerate(md) if x.startswith(self.HEAD))
        self.assertEqual(md[i + 1], "Re-run of what the sweep called red (R-261214-05, each module by name at main, "
                                    "plain, today's date): at 2026-12-15T09:41 UTC on bbbbbbbbbb: test_x rc 0 "
                                    "(22 tests, 14 s). GREEN NOW, their section 0 flags dropped: test_x.")
        # still red: the flag is there, and the line says none is green
        rv._bomb_rerun_run.return_value = self.rerun(test_x=(1, ["test_x.TestY.test_z"]))
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
        self.assertEqual(len([f for f in rv.sec_flags(DAY, ev)["flags"] if "clock-bomb" in f["fingerprint"]]), 1)
        self.assertTrue(rv._clock_sweep_rerun_line(ev["system"]["clock_sweep_rerun"]).endswith(
            "test_x rc 1 (22 tests, 14 s). None is green: every flag stays."))
        # a re-run that blows up never costs the system section, and the flag stays
        rv._bomb_rerun_run.side_effect = OSError("disk")
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
        self.assertNotIn("error", ev["system"])
        self.assertEqual(ev["system"]["clock_sweep_rerun"]["error"], "OSError: disk")
        self.assertEqual(len([f for f in rv.sec_flags(DAY, ev)["flags"] if "clock-bomb" in f["fingerprint"]]), 1)
        self.assertIn("nothing ran; the re-run failed (OSError: disk)", rv._clock_sweep_rerun_line(ev["system"]["clock_sweep_rerun"]))
        self.assertEqual(rv._clock_sweep_rerun_line({}), "")
        self.assertTrue(rv._clock_sweep_rerun_line({"off": True}).endswith("OFF (IMM_REVIEW_BOMB_RERUN=0); section 0 "
                                                                         "shows the report's flags as they are."))

    def write_rep(self, rep):
        os.makedirs(rv.MOAT_DIR, exist_ok=True)
        with open(os.path.join(rv.MOAT_DIR, rv.CLOCK_SWEEP_FILE), "w") as fh:
            fh.write(rep if isinstance(rep, str) else json.dumps(rep))

    HEAD = "Clock-shift test sweep (clock_sweep/sweep.py, R-261206-12): "

    def test_section_6_prints_the_last_sweep_in_one_line_of_counts(self):
        self.assertEqual(rv.clock_sweep_status(now=self.NOW), {"present": False})
        self.assertEqual(rv._clock_sweep_line({"present": False}),
                         self.HEAD + 'no sweep result on file (daily_review/moat/clock_sweep.json; task '
                                     '"KL clock-sweep", Sundays 22:00 ET)')
        self.write_rep(self.rep(shifts=[7.0], harness_only=[{"test": "a"}] * 4, unconfirmed=[], incomplete=[]))
        cs = rv.clock_sweep_status(now=self.NOW)
        self.assertEqual({k: cs[k] for k in ("present", "run_id", "status", "age_days", "stale", "shifts", "bombs",
                                             "red_today", "harness_only", "sha", "flags_off")},
                         {"present": True, "run_id": "20261207T030000Z", "status": "complete", "age_days": 1.2,
                          "stale": False, "shifts": [7.0], "bombs": 0, "red_today": 0, "harness_only": 4,
                          "sha": "a" * 10, "flags_off": False})
        self.assertEqual(rv._clock_sweep_line(cs),
                         self.HEAD + "last run 20261207T030000Z finished 12-07 00:40 ET (1.2 days before this pack), "
                                     "complete at aaaaaaaaaa: 194 of 194 modules at +7d; 0 date bomb(s), 0 red today, "
                                     "0 unconfirmed, 0 incomplete, 4 harness-only.")
        # counts only: the bomb and the red test stay section 0's flags, named there
        self.write_rep(self.rep(shifts=[7.0, 14.0], bombs=[self.BOMB], red_today=[{"test": "t", "detail": "x"}]))
        line = rv._clock_sweep_line(rv.clock_sweep_status(now=self.NOW))
        self.assertIn("modules at +7d, +14d; 1 date bomb(s), 1 red today,", line)
        self.assertTrue(line.endswith(". Section 0 flags it."), line)
        self.assertNotIn("test_x", line)
        self.write_rep(self.rep(status="stopped", modules_done=12, stop_reason="the STOP file is there (x)",
                                ended_at="2026-11-25T05:00:00Z"))
        line = rv._clock_sweep_line(rv.clock_sweep_status(now=self.NOW))
        self.assertIn("finished 11-25 00:00 ET (13.2 days before this pack), stopped (the STOP file is there (x)) "
                      "at aaaaaaaaaa: 12 of 194 modules (no shift recorded); 0 date bomb(s),", line)
        self.assertIn("; **STALE**: past the 9-day bar. Section 0 flags it.", line)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_CLOCK_SWEEP": "0"}):
            line = rv._clock_sweep_line(rv.clock_sweep_status(now=self.NOW))
        self.assertTrue(line.endswith("Its section 0 flags are OFF (IMM_REVIEW_CLOCK_SWEEP=0)."), line)
        self.write_rep("{not json")
        self.assertEqual(rv.clock_sweep_status(now=self.NOW), {"present": False})

    def test_the_system_section_carries_it_beside_the_retention_line(self):
        ended = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.write_rep(self.rep(ended_at=ended, shifts=[7.0]))
        with mock.patch.object(rv, "_ps_json", return_value=[]), mock.patch.object(rv, "_run", return_value=(0, "")):
            ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
        self.assertEqual((ev["system"]["clock_sweep"]["present"], ev["system"]["clock_sweep"]["modules_done"]),
                         (True, 194))
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read().splitlines()
        i = next(n for n, x in enumerate(md) if x.startswith("Log retention"))
        self.assertTrue(md[i + 1].startswith(self.HEAD + "last run 20261207T030000Z finished "), md[i + 1])
        with mock.patch.object(rv, "clock_sweep_status", side_effect=OSError("disk")):
            with mock.patch.object(rv, "_ps_json", return_value=[]), \
                    mock.patch.object(rv, "_run", return_value=(0, "")):
                ev = rv.collect(DAY, bootstrap_days=0, only=["system"])
        self.assertNotIn("error", ev["system"])                       # never the whole section
        self.assertEqual(rv._clock_sweep_line(ev["system"]["clock_sweep"]), self.HEAD + "report unreadable (OSError: disk)")


class TaxSplitTests(Base):
    """Section 0b's trading tax, two ways: as measured, and without the losses the
    review tagged as incidents (moat/incidents.json), with the incident rate and
    the untagged losses to judge (a tax study, 2026-12-07)."""
    END = date(2026, 12, 10)

    def d(self, k: int) -> date:
        return self.END - timedelta(days=k)

    def registry(self, *incs):
        rv._write_json(rv.incidents_path(), {"version": 1, "incidents": list(incs)})

    def findings(self, obj):
        d = os.path.join(self.review, self.END.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "findings.json"), "w") as fh:
            json.dump(obj, fh)
        return rv.ledger_ingest(self.END)["incidents"]

    def book(self):
        self.archive(self.d(28), {"KXBBB-26-Y": _row(pnl=-999)})            # the day before the window
        self.archive(self.d(27), {"KXAAA-26-X": _row(rew=100, pnl=-50), "KXBBB-26-Y": _row(pnl=-400)})
        self.archive(self.END, {"KXAAA-26-X": _row(rew=100, pnl=-50),
                                "KXCCC-26DEC-T1": _row(rew=10, pnl=-300, cr=-100),
                                "KXDDM-1-A": _row(pnl=-100), "KXEEEVENT-03DEC-T1": _row(pnl=-20),
                                "KXBBB-26-Y": _row(pnl=-30)})
        self.registry(
            {"id": "INC-1", "title": "a wave re-mark", "status": "ruled", "rule": "wave defenses",
             "rule_live": self.d(26).isoformat(),
             "scope": {"series": ["KXBBB"], "from": self.d(27).isoformat(), "to": self.d(27).isoformat()}},
            {"id": "INC-2", "title": "a one-way burst", "status": "open", "scope": {"series_re": "^KXD+M$"}},
            {"id": "INC-3", "title": "judged ordinary", "status": "dropped", "scope": {"events": ["KXEEEVENT-03DEC"]}})

    def test_the_tax_two_ways_the_incidents_and_the_losses_left_to_judge(self):
        self.book()
        tx = rv.tax_split(self.END)
        self.assertEqual((tx["from"], tx["to"], tx["days_read"], len(tx["missing"]), tx["not_ok"]),
                         ("2026-11-13", "2026-12-10", 2, 26, []))
        # rewards 210 and trading -950 over the 2 days read; -500 of it inside the two incidents that tag
        self.assertEqual((tx["rew_day"], tx["pnl_day"], tx["tax"]), (105.0, -475.0, 4.524))
        self.assertEqual((tx["incident_usd"], tx["incident_usd_day"], tx["pnl_ex_day"], tx["tax_ex"]),
                         (-500.0, -250.0, -225.0, 2.143))
        self.assertEqual(tx["tax_ex_ruled"], 2.619)              # the open incident has no rule yet
        inc = tx["incidents"]
        self.assertEqual({k: inc[k] for k in ("n", "n_ruled", "n_open", "usd", "usd_ruled", "usd_open")},
                         {"n": 2, "n_ruled": 1, "n_open": 1, "usd": -500.0, "usd_ruled": -400.0, "usd_open": -100.0})
        self.assertEqual(inc["rows"][0], {"id": "INC-1", "title": "a wave re-mark", "status": "ruled",
                                          "rule": "wave defenses", "rule_live": "2026-11-14", "usd": -400.0,
                                          "rew": 0.0, "days": 1, "first": "2026-11-13", "last": "2026-11-13"})
        self.assertEqual([r["id"] for r in inc["rows"]], ["INC-1", "INC-2"])
        # the dropped incident tags nothing, and KXBBB after INC-1's scope is untagged again
        self.assertEqual(tx["candidates"], [{"day": "2026-12-10", "series": "KXCCC", "usd": -300.0, "rew": 10.0,
                                             "markets": 1, "new": -200.0, "carry": -100.0, "today": True,
                                             "family": "Fam KXCC", "recurs": None}])
        self.assertEqual((tx["n_candidates"], tx["n_today"], tx["candidates_usd"]), (1, 1, -300.0))
        self.assertEqual(tx["registry"], {"exists": True, "n": 3, "tagging": 2, "errors": []})
        L = []
        rv._ev_tax_split(tx, L.append)
        text = "\n".join(L)
        self.assertIn("- **The IMM's trading tax, two ways** (2 days, 2026-11-13 to 2026-12-10; 26 of the 28 days "
                      "unread): **4.52** as measured (trading -$475/day [M] against rewards $105/day [MOD]); "
                      "**2.14** without the 2 tagged incidents, which cost -$500 in the window (-$250/day): 1 ruled, "
                      "1 open with no rule yet (2.62 without only the ruled ones).", text)
        self.assertIn("  - Incidents in the window: INC-1 a wave re-mark [ruled 2026-11-14: wave defenses] -$400; "
                      "INC-2 a one-way burst [open] -$100.", text)
        self.assertIn("  - **Untagged losses to judge** (1 in the window, -$300 in all; a series-day at -$250 or worse "
                      "that lost over 1x its own rewards, in no incident). On 2026-12-10: KXCCC -$300 (rewards $10; "
                      "new fills -$200, carry -$100). Judge the review day's: tag each", text)
        self.assertNotIn("The window's largest before it", text)

    def test_scope_selectors_and_day_bounds(self):
        sc, err = rv._incident_scope({"scope": {"events": ["kxeur-03dec"], "from": "2026-11-28"},
                                      "to": "2026-11-29"})
        self.assertIsNone(err)
        self.assertEqual(sc, {"events": ["KXEUR-03DEC"], "from": "2026-11-28", "to": "2026-11-29"})
        t = rv._scope_test(sc)
        self.assertTrue(t("2026-11-28", "KXEUR-03DEC-T1.16"))
        self.assertTrue(t("2026-11-29", "KXEUR-03DEC-T1.16"))           # both bounds inclusive
        self.assertFalse(t("2026-11-27", "KXEUR-03DEC-T1.16"))
        self.assertFalse(t("2026-11-30", "KXEUR-03DEC-T1.16"))
        self.assertFalse(t("2026-11-28", "KXEUR-03DEC2-T1"))            # another event, same letters
        t = rv._scope_test(rv._incident_scope({"series_re": r"^KXRAIN[A-Z]+M$"})[0])
        self.assertTrue(t("2020-01-01", "KXRAINNYCM-26DEC-T3"))         # no bounds: any day
        self.assertFalse(t("2020-01-01", "KXRAINNYC-26DEC06-T1"))       # the day series, not the month
        t = rv._scope_test(rv._incident_scope({"prefixes": ["KXHOUSE"], "series": "kxaprpotus"})[0])
        self.assertTrue(t("2026-12-01", "KXHOUSERACE-28-X"))
        self.assertTrue(t("2026-12-01", "KXAPRPOTUS-26DEC-A"))
        self.assertFalse(t("2026-12-01", "KXSENATE-28-X"))
        self.assertIsNone(rv._scope_test(rv._incident_scope({"from": "2026-12-01"})[0]))   # selects nothing
        self.assertIn("is not a regex", rv._incident_scope({"series_re": "("})[1])
        self.assertEqual(rv._incident_scope({"series": ["A"], "to": "12/05"})[1],
                         "to '12/05' is not an ET day (YYYY-MM-DD)")
        self.assertIn("is not an ET day", rv._incident_scope({"series": ["A"], "from": "2026-12-05T10:00"})[1])
        self.assertEqual(rv._incident_scope({"series": ["A"], "to": None})[0], {"series": ["A"], "to": None})

    def test_the_candidate_rule_its_cap_and_a_loss_that_recurs_after_a_rule(self):
        self.registry({"id": "INC-R", "title": "r", "status": "ruled", "rule": "a cap",
                       "rule_live": self.d(3).isoformat(), "scope": {"series": ["KXRRR"], "to": self.d(5).isoformat()}})
        self.archive(self.d(10), {"KXRRR-1-A": _row(pnl=-500)})                # inside the incident
        self.archive(self.d(4), {"KXRRR-1-A": _row(pnl=-500)})                 # after its scope, before its rule
        self.archive(self.d(3), {"KXRRR-1-A": _row(pnl=-500, cr=-500)})        # after its rule, but all carry
        self.archive(self.d(2), {f"KXZ{i:02d}-1-A": _row(pnl=-260) for i in range(12)})
        self.archive(self.d(1), {"KXP-1-A": _row(pnl=-250), "KXQ-1-A": _row(pnl=-249),
                                 "KXR-1-A": _row(rew=300, pnl=-300), "KXS-1-A": _row(rew=299, pnl=-300),
                                 "KXT-1-A": _row(pnl=-200), "KXT-2-B": _row(pnl=-100), "KXRRR-1-A": _row(pnl=-500)})
        self.archive(self.END, {"KXSMALL-1-A": _row(pnl=-251)})                # the review day's, smallest of all
        tx = rv.tax_split(self.END)
        self.assertEqual((tx["n_candidates"], tx["n_today"]), (19, 1))
        got = [(c["day"], c["series"], c["usd"], c["markets"], c["recurs"]) for c in tx["candidates"]]
        self.assertEqual(got[:7], [(self.END.isoformat(), "KXSMALL", -251.0, 1, None),   # never cut by the cap
                                   (self.d(4).isoformat(), "KXRRR", -500.0, 1, None),
                                   (self.d(3).isoformat(), "KXRRR", -500.0, 1, None),
                                   (self.d(1).isoformat(), "KXRRR", -500.0, 1, "INC-R"),
                                   (self.d(1).isoformat(), "KXS", -300.0, 1, None),
                                   (self.d(1).isoformat(), "KXT", -300.0, 2, None),
                                   (self.d(2).isoformat(), "KXZ00", -260.0, 1, None)])
        self.assertEqual(len(got), 1 + rv.TAX_CANDIDATES_SHOWN)
        self.assertNotIn("KXP", [c["series"] for c in tx["candidates"]])   # 10 before the day; it is 18th by size
        self.assertEqual(tx["incidents"]["rows"][0]["usd"], -500.0)
        L = []
        rv._ev_tax_split(tx, L.append)
        text = "\n".join(L)
        self.assertIn(f"On {self.END.isoformat()}: KXSMALL -$251 (rewards $0; new fills -$251, carry $0). The window's "
                      f"largest before it: {self.d(4).isoformat()} KXRRR -$500", text)
        self.assertIn(f"{self.d(3).isoformat()} KXRRR -$500 (rewards $0; new fills $0, carry -$500); ", text)
        self.assertIn(f"{self.d(1).isoformat()} KXRRR -$500 (rewards $0; new fills -$500, carry $0) **recurs after "
                      "INC-R's rule**", text)
        # exactly at the bar counts; a cent under it, or a loss within 1x its rewards, does not
        self.registry()
        series = {(c["day"], c["series"]) for c in rv.tax_split(self.END, days=2)["candidates"]}
        self.assertEqual(series, {(self.END.isoformat(), "KXSMALL")}
                         | {(self.d(1).isoformat(), s) for s in ("KXP", "KXS", "KXT", "KXRRR")})

    def test_an_incidents_inventory_after_its_fills(self):
        # R-261222-07: a ruled rain burst's strikes re-marked for weeks after its last fill
        inc = {"id": "INC-RAIN", "title": "a rain burst", "status": "ruled", "rule": "tighter tolerance",
               "rule_live": self.d(5).isoformat(),
               "scope": {"series": ["KXWET"], "from": self.d(6).isoformat(), "to": self.d(5).isoformat(),
                         "carry_to": self.d(1).isoformat()}}
        self.registry(inc)
        self.archive(self.d(5), {"KXWET-1-A": _row(rew=100, pnl=-500)})                   # inside the scope
        self.archive(self.d(2), {"KXWET-1-A": _row(pnl=-300, cr=-300)})                   # carry only
        self.archive(self.d(1), {"KXWET-1-A": _row(rew=100, pnl=-400, cr=-60, cs=-40)})   # -300 of it new fills
        self.archive(self.END, {"KXWET-1-A": _row(pnl=-260, cr=-260)})                    # past carry_to
        tx = rv.tax_split(self.END)
        self.assertEqual((tx["tax"], tx["tax_ex"], tx["tax_ex_carry"], tx["carry_usd"]), (7.3, 4.8, 2.8, -400.0))
        r = tx["incidents"]["rows"][0]
        self.assertEqual((r["usd"], r["carry_usd"], r["days"]), (-500.0, -400.0, 1))
        self.assertEqual([(c["day"], c["usd"], c["new"], c["carry"], c["recurs"]) for c in tx["candidates"]],
                         [(self.END.isoformat(), -260.0, 0.0, -260.0, None),
                          (self.d(1).isoformat(), -300.0, -300.0, 0.0, "INC-RAIN")])      # the rule did not hold
        L = []
        rv._ev_tax_split(tx, L.append)
        text = "\n".join(L)
        self.assertIn("1 ruled, 0 open; **2.80** without their inventory's re-marks after those days either (-$400, "
                      "-$100/day).", text)
        self.assertIn("tighter tolerance] -$500 (its inventory after: -$400).", text)
        # an incident whose fills left the window still explains its inventory, and is not counted as a cost
        tx = rv.tax_split(self.END, days=4)
        self.assertEqual((tx["incidents"]["n"], tx["incidents"]["rows"][0]["carry_usd"], tx["tax_ex"]), (0, -400.0, 9.6))
        # the switch reads the tax as before
        with mock.patch.dict(os.environ, {"IMM_REVIEW_INCIDENT_CARRY": "0"}):
            off = rv.tax_split(self.END)
        self.assertNotIn("tax_ex_carry", off)
        self.assertEqual((off["tax_ex"], off["n_candidates"]), (4.8, 3))
        # ingest checks it like `to`, and an update can set it alone
        res = self.findings({"incidents": [
            {"title": "t", "series": ["B"], "carry_to": "2026-12-05"},
            {"title": "t", "series": ["B"], "to": "2026-12-05", "carry_to": "2026-12-01"},
            {"title": "t", "series": ["B"], "to": "2026-12-05", "carry_to": "soon"},
            {"id": "INC-RAIN", "carry_to": self.END.isoformat()}]})
        self.assertEqual([x["why"] for x in res["rejected"]], [
            "carry_to needs a to: it carries the inventory held after the scope's last day",
            "carry_to 2026-12-01 is before to 2026-12-05", "carry_to 'soon' is not an ET day (YYYY-MM-DD)"])
        self.assertEqual(res["updated"], ["INC-RAIN"])
        self.assertEqual(rv.tax_split(self.END)["carry_usd"], -660.0)

    def test_ingest_adds_updates_rejects_and_logs_each_change_once(self):
        bad = [{"title": "no scope"},
               {"title": "bad re", "series_re": "("},
               {"title": "bad day", "series": ["A"], "to": "12/05"},
               {"id": "INC-NOPE", "status": "ruled", "rule": "r"},
               {"title": "t", "series": ["B"], "status": "fixed"},
               {"title": "t", "series": ["B"], "status": "ruled"},
               {"title": "t", "series": ["B"], "from": "2026-12-05", "to": "2026-12-01"},
               {"title": "t", "series": ["B"], "rule_live": "soon"},
               {"id": "bad id!", "title": "t", "series": ["B"]}]
        entries = [{"title": "a public vote's final round", "mechanism": "voters move the book",
                    "scope": {"series": ["kxgr"], "from": "2026-11-24", "to": "2026-12-05"}},
                   {"id": "INC-X", "title": "x", "series_re": "^KXD+M$"}] + bad
        res = self.findings({"incidents": entries})
        self.assertEqual(res["added"], ["INC-261124-01", "INC-X"])
        self.assertEqual([r["why"] for r in res["rejected"]], [
            "its scope selects nothing: give series, series_re, events or prefixes",
            "series_re '(' is not a regex: missing ), unterminated subpattern at position 0",
            "to '12/05' is not an ET day (YYYY-MM-DD)",
            "no incident 'INC-NOPE': a new one needs a title and a scope",
            "status must be one of open, ruled, dropped",
            "a ruled incident names its rule",
            "from 2026-12-05 is after to 2026-12-01",
            "rule_live 'soon' is not an ET day (YYYY-MM-DD)",
            "id 'bad id!': letters, digits, '-', '_' and '.' only"])
        reg = rv._load_json(rv.incidents_path())
        self.assertEqual(reg["incidents"][0], {
            "id": "INC-261124-01", "status": "open", "added": "2026-12-10", "source": "daily review 2026-12-10",
            "title": "a public vote's final round", "mechanism": "voters move the book",
            "scope": {"series": ["KXGR"], "from": "2026-11-24", "to": "2026-12-05"}})
        self.assertEqual(reg["incidents"][1]["scope"], {"series_re": "^KXD+M$"})
        self.assertEqual(self.findings({"incidents": entries})["added"], [])     # a second ingest adds nothing
        self.assertEqual(len(list(rv._iter_jsonl(rv.incidents_log_path()))), 2)
        # the rule goes live: ruled, with the rule, and the scope ends the day before
        res = self.findings({"incidents": [
            {"id": "INC-261124-01", "status": "ruled", "rule": "half size from the round's open",
             "rule_live": "2026-12-12", "to": "2026-12-11", "note": "built abc"},
            {"id": "INC-X", "status": "open"}]})                                  # changes nothing
        self.assertEqual((res["added"], res["updated"], res["rejected"]), ([], ["INC-261124-01"], []))
        inc = rv._load_json(rv.incidents_path())["incidents"][0]
        self.assertEqual((inc["status"], inc["rule_live"], inc["updated"], inc["scope"]),
                         ("ruled", "2026-12-12", "2026-12-10",
                          {"series": ["KXGR"], "from": "2026-11-24", "to": "2026-12-11"}))
        log = list(rv._iter_jsonl(rv.incidents_log_path()))
        self.assertEqual(len(log), 3)
        self.assertEqual((log[-1]["op"], log[-1]["from"]["status"], log[-1]["to"]["status"], log[-1]["note"]),
                         ("update", "open", "ruled", "built abc"))
        self.assertEqual(log[-1]["from"]["scope"]["to"], "2026-12-05")
        ing = rv._load_json(os.path.join(self.review, self.END.isoformat(), "ingested.json"))
        self.assertEqual(ing["incidents"], {"added": ["INC-261124-01", "INC-X"], "updated": ["INC-261124-01"],
                                            "rejected": []})
        # a registry this can't read is never overwritten
        with open(rv.incidents_path(), "w") as fh:
            fh.write("{not json")
        res = self.findings({"incidents": [{"title": "new", "series": ["Z"]}]})
        self.assertIn("is not a registry", res["rejected"][0]["why"])
        with open(rv.incidents_path()) as fh:
            self.assertEqual(fh.read(), "{not json")
        tx = rv.tax_split(self.END)
        self.assertTrue(tx["registry"]["exists"])
        self.assertIn("is not a registry", tx["registry"]["errors"][0])

    def test_hand_edits_the_scan_cannot_use_are_shown_not_raised(self):
        self.archive(self.END, {"KXAAA-26-X": _row(rew=100, pnl=-50)}, ok=True)
        self.archive(self.d(1), {"KXAAA-26-X": _row(rew=999, pnl=-999)}, ok=False)
        self.registry({"id": "INC-A", "status": "fixed", "scope": {"series": ["KXAAA"]}},
                      {"id": "INC-B", "status": "open", "scope": {"series_re": "("}},
                      {"id": "INC-C", "scope": {"from": "2026-12-01"}})
        tx = rv.tax_split(self.END)
        self.assertEqual((tx["days_read"], tx["not_ok"], tx["tax"], tx["tax_ex"]), (1, ["2026-12-09"], 0.5, 0.5))
        self.assertEqual(len(tx["registry"]["errors"]), 3)
        self.assertIn("INC-A: status 'fixed' is not one of open, ruled, dropped", tx["registry"]["errors"])
        self.assertIn("INC-C: its scope selects no market", tx["registry"]["errors"])
        L = []
        rv._ev_tax_split(tx, L.append)
        text = "\n".join(L)
        self.assertIn("**0.50** without the 0 tagged incidents", text)
        self.assertIn("  - **The incident registry:** INC-A: status 'fixed'", text)
        self.assertIn("  - No untagged loss to judge (a series-day at -$250 or worse", text)

    def test_section_0b_reads_it_under_the_imm_line_and_the_switch_turns_it_off(self):
        ev = {"scorecard": {"30d": {"n": 30, "mean": 10.0, "rew_mean": 20.0, "pnl_mean": -10.0, "max_dd": -5.0,
                                    "worst": -5.0, "tax": 0.5, "sharpe": 1.0}}}
        L = []
        rv._ev_northstar({"northstar": rv.sec_northstar(self.END, ev)}, L.append)
        self.assertIn("- **The IMM's trading tax, two ways:** no day archive to read in the 28 days to 2026-12-10: "
                      "a finding of kind data.", "\n".join(L))
        self.archive(self.END, {"KXAAA-26-X": _row(rew=100, pnl=-50), "KXCCC-1-A": _row(pnl=-300)})
        ns = rv.sec_northstar(self.END, ev)
        self.assertEqual((ns["tax"]["days_read"], ns["tax"]["tax"]), (1, 3.5))
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        text = "\n".join(L)
        self.assertLess(text.index("**The IMM, 30 days:**"), text.index("**The IMM's trading tax, two ways**"))
        self.assertIn("No incident registry yet (moat/incidents.json): tag the first in findings.json `incidents`",
                      text)
        self.assertIn("On 2026-12-10: KXCCC -$300 (rewards $0; new fills -$300, carry $0).", text)   # all untagged
        with mock.patch.dict(os.environ, {"IMM_REVIEW_TAX_SPLIT": "0"}):
            self.assertNotIn("tax", rv.sec_northstar(self.END, ev))
        with mock.patch.object(rv, "tax_split", side_effect=ValueError("boom")):
            ns = rv.sec_northstar(self.END, ev)
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        self.assertIn("**The IMM's trading tax, two ways:** FAILED (ValueError: boom): a finding of kind review.",
                      "\n".join(L))
        self.assertIn("firm", ns)                                           # the rest of 0b stands


class RulesSinceTests(Base):
    """Section 0b's "Did each incident's rule hold?" (R-261221-11): a ruled incident's
    selectors, new fills only, from the day after its rule went live."""
    END = date(2026, 12, 25)

    def iso(self, d: int) -> str:
        return date(2026, 12, d).isoformat()

    def registry(self, *incs):
        rv._write_json(rv.incidents_path(), {"version": 1, "incidents": list(incs)})

    def inc(self, k, series, live, status="ruled", **scope):
        return {"id": k, "title": f"the {k} loss", "status": status, "rule": "a cap", "rule_live": live,
                "scope": {"series": [series], **scope}}

    def book(self):
        self.registry(self.inc("INC-HELD", "KXHLD", self.iso(10), **{"from": self.iso(8), "to": self.iso(9)}),
                      self.inc("INC-BACK", "KXBCK", self.iso(10), **{"from": self.iso(9), "to": self.iso(9)}),
                      self.inc("INC-THIN", "KXTHN", self.iso(10), to=self.iso(9)),
                      self.inc("INC-GONE", "KXGNE", self.iso(10), to=self.iso(9)),
                      self.inc("INC-OPEN", "KXOPN", None, status="open"))
        self.archive(date(2026, 12, 9), {"KXHLD-1-A": _row(rew=5, pnl=-600, cts=2000),
                                         "KXBCK-1-A": _row(rew=5, pnl=-600, cts=2000),
                                         "KXTHN-1-A": _row(rew=5, pnl=-100, cts=500),
                                         "KXGNE-1-A": _row(rew=5, pnl=-100, cts=500)})
        # the day the rule went live is in neither side
        self.archive(date(2026, 12, 10), {"KXHLD-1-A": _row(rew=5, pnl=-5000, cts=9000)})
        self.archive(date(2026, 12, 12), {"KXHLD-1-A": _row(rew=50, pnl=-1299, cr=-900, cs=-100, cts=4000),
                                          "KXBCK-1-A": _row(rew=50, pnl=-200, cts=100),
                                          "KXBCK-1-B": _row(rew=50, pnl=-100, cts=100),
                                          "KXTHN-1-A": _row(rew=50, pnl=-9, cts=999),
                                          "KXGNE-1-A": _row(rew=0, pnl=-9, cts=5000)})
        self.archive(date(2026, 12, 26), {"KXHLD-1-A": _row(rew=5, pnl=-5000, cts=9000)})   # past the review day

    def test_held_recurred_untested_on_new_fills_alone(self):
        self.book()
        rs = rv.rules_since(self.END)
        got = {r["id"]: r for r in rs["rows"]}
        self.assertEqual({k: r["verdict"] for k, r in got.items()},
                         {"INC-HELD": "held", "INC-BACK": "recurred", "INC-THIN": "untested", "INC-GONE": "untested"})
        # -1,299 on the day, 1,000 of it re-marks and settlements of what was already held
        self.assertEqual(got["INC-HELD"]["since"], {"new": -299.0, "cts": 4000, "rew": 50.0, "days": 1,
                                                    "worst": -299.0, "worst_day": self.iso(12), "c": -7.5})
        self.assertEqual((got["INC-HELD"]["then"]["c"], got["INC-HELD"]["from"]), (-30.0, self.iso(11)))
        self.assertEqual(got["INC-BACK"]["since"]["worst"], -300.0)        # exactly half of -600, over two strikes
        L = []
        rv._ev_rules_since(rs, L.append)
        self.assertEqual(len(L), 1)
        self.assertIn("1 recurred, 1 held, 2 untested, of 4. **RECURRED:** INC-BACK the INC-BACK loss -150.0c a "
                      "contract on 200 in 1 days (-30.0c in the incident), worst day -$300 on 2026-12-12.", L[0])
        self.assertIn("Held: INC-HELD ", L[0])
        self.assertIn("no rewards): INC-THIN, INC-GONE.", L[0])

    # ---- the next test (R-261227-10)
    def test_an_untested_rule_says_when_its_flow_is_due_and_goes_due_past_the_day(self):
        self.book()
        reg = rv._load_json(rv.incidents_path())
        by = {x["id"]: x for x in reg["incidents"]}
        by["INC-THIN"].update(next_test="2027-01-06", next_test_what="the next reveal on the bot's table")
        by["INC-GONE"].update(next_test=self.iso(20), next_test_what="its program was to re-list")
        by["INC-HELD"].update(next_test=self.iso(1))                       # held: its date is not read
        rv._write_json(rv.incidents_path(), reg)
        rs = rv.rules_since(self.END)
        got = {r["id"]: r for r in rs["rows"]}
        self.assertEqual({k: r["test"] for k, r in got.items()},
                         {"INC-HELD": None, "INC-BACK": None, "INC-THIN": "waiting", "INC-GONE": "due"})
        L = []
        rv._ev_rules_since(rs, L.append)
        self.assertIn("1 recurred, 1 held, 2 untested, of 4.", L[0])
        self.assertIn(" **DUE, still untested:** INC-GONE the INC-GONE loss, due 2026-12-20 (its program was to "
                      "re-list): 5,000 contracts and $0 of rewards since its rule. A finding each: read that flow by "
                      "hand, then set its next date, or a test_scope when its own markets are finished.", L[0])
        self.assertIn("no rewards): INC-THIN (waiting to 2027-01-06: the next reveal on the bot's table).", L[0])
        self.assertNotIn("with no next-test date", L[0])
        # the day itself is due; no date at all is said once, by count
        by["INC-GONE"]["next_test"] = self.END.isoformat()
        del by["INC-THIN"]["next_test"]
        rv._write_json(rv.incidents_path(), reg)
        rs = rv.rules_since(self.END)
        self.assertEqual({r["id"]: r["test"] for r in rs["rows"] if r["verdict"] == "untested"},
                         {"INC-THIN": "undated", "INC-GONE": "due"})
        L = []
        rv._ev_rules_since(rs, L.append)
        self.assertIn("no rewards): INC-THIN. 1 of them with no next-test date: set one (findings.json incidents: "
                      "next_test, next_test_what).", L[0])
        with mock.patch.dict(os.environ, {"IMM_REVIEW_INCIDENT_NEXT_TEST": "0"}):
            rs = rv.rules_since(self.END)
            self.assertNotIn("test", rs["rows"][0])
            L = []
            rv._ev_rules_since(rs, L.append)
            self.assertIn("no rewards): INC-THIN, INC-GONE.", L[0])
            self.assertNotIn("DUE", L[0])
            self.assertNotIn("next-test", L[0])

    def test_a_test_scope_reads_the_markets_that_test_a_rule_whose_own_are_finished(self):
        # one settled event: nothing of its own trades again, the series' later events do
        inc = self.inc("INC-EVT", "KXNONE", self.iso(10), to=self.iso(9))
        inc["scope"] = {"events": ["KXFX-1"], "to": self.iso(9)}
        self.registry(inc)
        self.archive(date(2026, 12, 9), {"KXFX-1-A": _row(rew=5, pnl=-600, cts=2000),
                                         "KXFX-2-A": _row(rew=5, pnl=-5000, cts=2000)})     # not the incident's
        self.archive(date(2026, 12, 12), {"KXFX-2-A": _row(rew=50, pnl=-40, cts=3000),
                                          "KXOTHER-1-A": _row(rew=50, pnl=-900, cts=3000)})
        r = rv.rules_since(self.END)["rows"][0]
        self.assertEqual((r["verdict"], r["test"], r["test_scope"], r["since"]["cts"]), ("untested", "undated", False, 0))
        reg = rv._load_json(rv.incidents_path())
        reg["incidents"][0]["test_scope"] = {"series": ["KXFX"]}
        rv._write_json(rv.incidents_path(), reg)
        r = rv.rules_since(self.END)["rows"][0]
        self.assertEqual((r["verdict"], r["test"], r["test_scope"]), ("held", None, True))
        self.assertEqual((r["since"]["cts"], r["since"]["new"]), (3000, -40.0))
        self.assertEqual((r["then"]["cts"], r["then"]["worst"]), (2000, -600.0))           # its own event alone
        L = []
        rv._ev_rules_since(rv.rules_since(self.END), L.append)
        self.assertIn("(-30.0c in the incident), worst day -$40 on 2026-12-12, read on its test scope.", L[0])
        with mock.patch.dict(os.environ, {"IMM_REVIEW_INCIDENT_NEXT_TEST": "0"}):
            self.assertEqual(rv.rules_since(self.END)["rows"][0]["verdict"], "untested")

    def test_the_review_sets_a_next_test_through_findings_and_a_bad_one_is_refused(self):
        self.registry(self.inc("INC-A", "KXAAA", self.iso(10), to=self.iso(9)))
        res = rv.incidents_ingest(self.END, [
            {"id": "INC-A", "next_test": "2027-01-06", "next_test_what": " SAG nominations ",
             "test_scope": {"series": "kxsagnom", "from": "2026-12-01"}},
            {"id": "INC-A", "next_test": "January"},
            {"id": "INC-A", "test_scope": {"from": "2026-12-01"}},
            {"id": "INC-A", "test_scope": "KXSAGNOM"}], lambda *a: True)
        self.assertEqual(res["updated"], ["INC-A"])
        self.assertEqual([x["why"] for x in res["rejected"]],
                         ["next_test 'January' is not an ET day (YYYY-MM-DD)",
                          "test_scope selects nothing: give series, series_re, events or prefixes",
                          "test_scope is an object of selectors (series, series_re, events, prefixes)"])
        x = rv._load_json(rv.incidents_path())["incidents"][0]
        self.assertEqual((x["next_test"], x["next_test_what"], x["test_scope"]),
                         ("2027-01-06", "SAG nominations", {"series": ["KXSAGNOM"]}))
        self.assertEqual(x["scope"], {"series": ["KXAAA"], "to": self.iso(9)})           # its own scope untouched

    def test_a_small_loss_is_never_the_loss_come_back(self):
        # half of a small incident's worst day is noise: the $250 floor holds
        self.registry(self.inc("INC-S", "KXSML", self.iso(10), to=self.iso(9)))
        self.archive(date(2026, 12, 9), {"KXSML-1-A": _row(rew=5, pnl=-20, cts=500)})
        self.archive(date(2026, 12, 12), {"KXSML-1-A": _row(rew=5, pnl=-249, cts=2000)})
        self.assertEqual(rv.rules_since(self.END)["rows"][0]["verdict"], "held")
        self.archive(date(2026, 12, 13), {"KXSML-1-A": _row(rew=5, pnl=-250, cts=2000)})
        self.assertEqual(rv.rules_since(self.END)["rows"][0]["verdict"], "recurred")

    def test_nothing_to_say(self):
        L = []
        for rs in (None, rv.rules_since(self.END)):                        # off, and no registry
            rv._ev_rules_since(rs, L.append)
        self.assertEqual(L, [])
        rv._ev_rules_since({"error": "OSError: disk"}, L.append)
        self.assertIn("FAILED (OSError: disk)", L[0])

    def test_section_0b_carries_it_unless_switched_off(self):
        self.book()
        self.assertEqual(rv.sec_northstar(self.END, {})["rules"]["n"], 4)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_RULES_SINCE": "0"}):
            self.assertNotIn("rules", rv.sec_northstar(self.END, {}))


class PoolShareTests(Base):
    """Section 0b's pool-share line (R-261206-16): Kalshi's whole reward pool by pool_v2's
    method, our credits over the same whole weeks, our share now and 4 weeks earlier, and
    moat/pool_share.csv, a row a day, append-only."""
    END = date(2026, 12, 10)

    def programs(self, progs, text=None):
        return self.write("reward_programs.json", text if text is not None else json.dumps(progs))

    def credits(self, rows):
        return self.write("reward_credits.csv", "credit_date,event_ticker,amount,kind\n"
                          + "".join(f"{d},{e},{a},{k}\n" for d, e, a, k in rows))

    SMALL = {
        # $200 over two whole UTC days: $100 a day
        "KXAAA-26-A": {"start": "2026-11-01T00:00:00Z", "end": "2026-11-03T00:00:00Z", "paid": False,
                       "reward": 2000000, "periods": [["2026-11-01T00:00:00Z", "2026-11-03T00:00:00Z", False]]},
        # each period's own reward wins over the program's: $1, then $3
        "KXBBB-26-B": {"reward": 999, "period_rewards": [10000, 30000],
                       "periods": [["2026-11-01T00:00:00Z", "2026-11-02T00:00:00Z", True],
                                   ["2026-11-02T00:00:00Z", "2026-11-03T00:00:00Z", False]]},
        # 30 minutes counts its $5 in full (no 1-hour clamp)
        "KXCCC-26-C": {"reward": 50000, "periods": [["2026-11-02T10:00:00Z", "2026-11-02T10:30:00Z", False]]},
        "KXDDD-26-D": {"reward": 1000000},                                       # no periods: not counted
        # $24 across UTC midnight: $12 a side
        "KXEEE-26-E": {"reward": 240000, "periods": [["2026-11-01T12:00:00.000Z", "2026-11-02T12:00:00+00:00", 0]]},
        "KXFFF-26-F": {"reward": 10000, "periods": [["2026-11-02T05:00:00Z", "2026-11-02T05:00:00Z", False]]},
        # an offset the fast path does not read: 10:00Z to 11:00Z, $2
        "KXGGG-26-G": {"reward": 20000, "periods": [["2026-11-02T05:00:00-05:00", "2026-11-02T06:00:00-05:00", 0]]},
    }

    def test_the_pool_is_pool_v2s_spread_streamed_from_any_chunking(self):
        self.programs(self.SMALL)
        pp = rv.programs_pass()
        self.assertEqual(pp["days"], {"2026-11-01": 113.0, "2026-11-02": 122.0})
        self.assertEqual((pp["records"], pp["periods"], pp["bad"], pp["cached"]), (7, 6, 0, False))
        # 64-character chunks cut every record somewhere: the same pool; compact JSON and a bad record too
        rv._POOL_MEMO.clear()
        text = json.dumps(self.SMALL, separators=(",", ":"))[:-1] + ',"KXBAD-1-X":{"reward":oops}}'
        self.programs(None, text=text)
        with mock.patch.object(rv, "POOL_CHUNK", 64):
            pp = rv.programs_pass()
        self.assertEqual(pp["days"], {"2026-11-01": 113.0, "2026-11-02": 122.0})
        self.assertEqual((pp["records"], pp["bad"]), (7, 1))
        # a file that is not a program list: an error, never a pool of zero
        rv._POOL_MEMO.clear()
        self.programs(None, text="[" + "1," * 400 + "1]")
        with mock.patch.object(rv, "POOL_CHUNK", 64):
            self.assertIn("no program record in", rv.programs_pass()["error"])
        os.remove(rv.programs_path())
        self.assertEqual(rv.programs_pass(), {"error": "reward_programs.json is missing"})

    def test_the_pass_is_cached_by_the_files_size_and_mtime(self):
        p = self.programs(self.SMALL)
        first = rv.programs_pass()
        rv._POOL_MEMO.clear()                     # a new process: the disk cache answers
        with mock.patch.object(rv, "stream_programs", side_effect=AssertionError("re-read")):
            pp = rv.programs_pass()
        self.assertTrue(pp["cached"])
        self.assertEqual(pp["days"], first["days"])
        rv._POOL_MEMO.clear()
        progs = dict(self.SMALL, **{"KXHHH-26-H": {"reward": 10000,
                                                    "periods": [["2026-11-03T00:00:00Z", "2026-11-04T00:00:00Z", 0]]}})
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(progs, fh)
        pp = rv.programs_pass()                   # a new file: read again
        self.assertFalse(pp["cached"])
        self.assertEqual(pp["days"]["2026-11-03"], 1.0)

    def book(self):
        # $1,000 a day over both windows (56 days from 10/14), $500 more over the last 4 weeks
        self.programs({"KXAAA-26-A": {"reward": 560000000,
                                      "periods": [["2026-10-14T00:00:00Z", "2026-12-09T00:00:00Z", False]]},
                       "KXBBB-26-B": {"reward": 140000000,
                                      "periods": [["2026-11-11T00:00:00Z", "2026-12-09T00:00:00Z", False]]}})
        self.credits([("2026-10-13", "KXAAA-26", "99", "Liquidity"),       # before both windows
                      ("2026-10-20", "KXAAA-26", "140", "Liquidity"),
                      ("2026-11-15", "KXAAA-26", "210", "Liquidity"),
                      ("2026-12-08", "KXBBB-26", "210", "Liquidity"),
                      ("2026-12-08", "KXBBB-26", "1000", "Volume")])       # not a liquidity reward

    def test_share_over_whole_weeks_to_the_last_credit_and_four_weeks_earlier(self):
        self.book()
        ps = rv.pool_share(self.END, record=False)
        self.assertEqual((ps["end"], ps["credits_through"], ps["credits_age_days"], ps["credits_from"]),
                         ("2026-12-08", "2026-12-08", 2, "2026-10-13"))
        self.assertEqual(ps["now"], {"from": "2026-11-11", "to": "2026-12-08", "pool_usd": 1500.0,
                                     "credited_usd": 15.0, "share": 0.01, "pool_gaps": 0})
        self.assertEqual(ps["prior"], {"from": "2026-10-14", "to": "2026-11-10", "pool_usd": 1000.0,
                                       "credited_usd": 5.0, "share": 0.005, "pool_gaps": 0})
        self.assertNotIn("recorded", ps)
        self.assertFalse(os.path.exists(rv.pool_share_path()))
        L = []
        rv._ev_pool_share(ps, L.append)
        self.assertEqual(L, ["- **Our share of Kalshi's reward pool [M]** (4 weeks, 2026-11-11 to 2026-12-08): "
                             "Kalshi's whole pool $1,500/day, our credits $15/day, share **1.00%**; 4 weeks earlier "
                             "(2026-10-14 to 2026-11-10) 0.50% of $1,000/day; the weeks end at the last credit on "
                             "file, 2026-12-08, 2 days before the review day. A row a day in moat/pool_share.csv."])
        # credits on file only from inside the window, and days the program list does not pay
        self.credits([("2026-11-20", "KXAAA-26", "28", "Liquidity"), ("2026-12-12", "KXAAA-26", "1", "Liquidity")])
        ps = rv.pool_share(self.END, record=False)
        self.assertEqual((ps["end"], ps["credits_age_days"]), ("2026-12-10", -2))
        self.assertEqual((ps["now"]["pool_gaps"], ps["now"]["credits_partial"], ps["now"]["credited_usd"]),
                         (2, True, 1.0))
        L = []
        rv._ev_pool_share(ps, L.append)
        self.assertIn("; the program list pays nothing on 2 of the current window's days; the credits on file start "
                      "2026-11-20, inside the current window (its share reads low); the credits on file start "
                      "2026-11-20, inside the earlier window (its share reads low).", L[0])
        self.assertNotIn("the weeks end at the last credit", L[0])

    def test_the_csv_gets_a_row_a_day_appended_and_never_rewritten(self):
        self.book()
        self.assertEqual(rv.pool_share(self.END)["recorded"], "appended")
        p = rv.pool_share_path()
        with open(p, encoding="utf-8", newline="") as fh:
            first = fh.read()
        lines = first.splitlines()
        self.assertEqual(lines[0], "day,pool_usd,credited_usd,share,source")
        self.assertTrue(lines[1].startswith("2026-12-10,1500.0,15.0,0.01,2026-11-11..2026-12-08; credits through "
                                            "2026-12-08; programs 20"), lines[1])
        self.assertEqual(len(lines), 2)
        self.assertEqual(rv.pool_share(self.END)["recorded"], "kept")          # a re-run adds nothing
        self.assertEqual(rv.pool_share(self.END + timedelta(days=1))["recorded"], "appended")
        with open(p, encoding="utf-8", newline="") as fh:
            now = fh.read()
        self.assertTrue(now.startswith(first))                                  # appended, never rewritten
        self.assertEqual(len(now.splitlines()), 3)
        # a failed read leaves a row saying why; a re-run that reads adds the numbers; a failed one adds nothing
        day = self.END + timedelta(days=2)
        os.remove(os.path.join(self.status, "reward_credits.csv"))
        ps = rv.pool_share(day)
        self.assertEqual((ps["error"], ps["recorded"]), ("reward_credits.csv unreadable", "appended"))
        self.assertEqual(rv.pool_share(day)["recorded"], "kept")
        self.book()
        self.assertEqual(rv.pool_share(day)["recorded"], "appended")
        self.assertEqual(rv.pool_share(day)["recorded"], "kept")
        rows = rv._read_rows(p)
        self.assertEqual([(r["day"], r["share"]) for r in rows],
                         [("2026-12-10", "0.01"), ("2026-12-11", "0.01"), ("2026-12-12", ""),
                          ("2026-12-12", "0.01")])
        self.assertEqual(rows[2]["source"], "not read: reward_credits.csv unreadable")
        # a last row cut short by a crash: the next row starts on a line of its own
        with open(p, "a", encoding="utf-8", newline="") as fh:
            fh.write("2026-12-13,1")
        rv.pool_share(self.END + timedelta(days=4))
        self.assertEqual([r["day"] for r in rv._read_rows(p)][-2:], ["2026-12-13", "2026-12-14"])

    def test_section_0b_prints_it_before_the_tax_and_the_switch_turns_it_off(self):
        self.book()
        ev = {"scorecard": {"30d": {"n": 30, "mean": 10.0, "rew_mean": 20.0, "pnl_mean": -10.0, "max_dd": -5.0,
                                    "worst": -5.0, "tax": 0.5, "sharpe": 1.0}}}
        ns = rv.sec_northstar(self.END, ev)
        self.assertEqual((ns["pool"]["now"]["share"], ns["pool"]["recorded"]), (0.01, "appended"))
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        text = "\n".join(L)
        i = text.index("- **Our share of Kalshi's reward pool [M]** (4 weeks, 2026-11-11 to 2026-12-08)")
        self.assertLess(text.index("**The IMM, 30 days:**"), i)
        self.assertLess(i, text.index("**The IMM's trading tax, two ways"))
        with mock.patch.dict(os.environ, {"IMM_REVIEW_POOL_SHARE": "0"}):
            ns = rv.sec_northstar(self.END + timedelta(days=1), ev)
        self.assertNotIn("pool", ns)
        self.assertIn("tax", ns)
        self.assertEqual(len(rv._read_rows(rv.pool_share_path())), 1)            # no row while it is off
        with mock.patch.object(rv, "programs_pass", return_value={"error": "reward_programs.json is missing"}):
            ns = rv.sec_northstar(self.END, ev)
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        self.assertIn("- **Our share of Kalshi's reward pool:** not read (reward_programs.json is missing): a finding "
                      "of kind data.", "\n".join(L))


class PerContractTests(Base):
    """Section 0b's per-contract scoreboard (R-261207-14; Jack 2026-12-08: "yes build all five"):
    trading cents a contract filled by engine, family and Kalshi category; the IMM from its sink
    at 5 min, 4 h and to date, the account's other fills read once a day and marked at the
    settlement or the last trade."""

    def setUp(self):
        super().setUp()
        self.now = _ts(DAY + timedelta(days=1), 4, 30)

        def fill(fid, t, ts, side, px, n):
            return {"ts": ts, "ticker": t, "series": t.split("-")[0], "event_ticker": t.rsplit("-", 1)[0],
                    "count": n, "yes_price_cents": px, "our_book_side": side, "is_taker": False, "fill_id": fid}

        fills = [fill("f1", "KXAAA-1-T1", _ts(DAY - timedelta(days=1)), "bid", 40, 10),     # settles YES
                 fill("f2", "KXAAA-1-T1", _ts(DAY - timedelta(days=10)), "ask", 70, 20),    # 30 days only
                 fill("f3", "KXBBB-1-T1", _ts(DAY, 9), "ask", 50, 5),                       # the record: 40
                 fill("f0", "KXAAA-1-T1", _ts(DAY - timedelta(days=31)), "bid", 10, 99)]    # before the window
        by_u = defaultdict(list)
        for f in fills:
            by_u[datetime.fromtimestamp(f["ts"], timezone.utc).date().isoformat()].append(f)
        for u, rows in by_u.items():
            self.jsonl(f"fills_{u}.jsonl", rows)
        self.jsonl(f"settlements_{datetime.fromtimestamp(_ts(DAY), timezone.utc).date()}.jsonl",
                   [{"ticker": "KXAAA-1-T1", "result": "yes"}])
        self.write("dashboard/cache/markouts_h.json", json.dumps({"f1": {"m5": [45, 0], "m4": [50, 0]},
                                                                  "f2": {"m5": [68, 0]}}))
        # Kalshi's category: the dashboard's series cache, else the bot's scan_series_meta
        self.write("dashboard/cache/series_meta.json", json.dumps({"series": {"KXAAA": {"c": "Economics"}}}))
        self.write("imm_state.json", json.dumps({"scan_series_meta": {"KXBBB": {"category": "Politics"}}}))
        rv._META = {"KXBBB-1-T1": {"v": 40}}

    @staticmethod
    def af(fid, t, book_side, yes_c, n, fee="0.000000", ts=None, labels=None):
        """A /portfolio/fills record as Kalshi returns it (12/08's raw shapes: a bid reads
        ("yes", "buy"), an ask ("no", "sell") -- a taker's ask can read ("no", "buy") -- and
        only book_side says which)."""
        side, action = labels or (("yes", "buy") if book_side == "bid" else ("no", "sell"))
        return {"fill_id": fid, "trade_id": fid, "order_id": "o-" + fid, "ticker": t, "market_ticker": t,
                "side": side, "action": action, "book_side": book_side, "outcome_side": side,
                "yes_price_dollars": f"{yes_c / 100:.4f}",
                "no_price_dollars": f"{1 - yes_c / 100:.4f}", "count_fp": f"{n:.2f}", "fee_cost": fee,
                "is_taker": False, "subaccount_number": 0,
                "ts": int(ts if ts is not None else _ts(DAY - timedelta(days=1), 15))}

    def reader(self, by_day, markets, calls, fail_day=None):
        """A fake Kalshi: /portfolio/fills two to a page, /markets by ticker; every call logged."""
        def get(path, params):
            calls.append((path, dict(params)))
            if path == "/portfolio/fills":
                day = datetime.fromtimestamp(params["min_ts"], rv.ET).date()
                if day == fail_day:
                    raise RuntimeError("HTTP 503")
                rows = by_day.get(day, [])
                if params.get("cursor") == "p2":
                    return {"fills": rows[2:], "cursor": ""}
                return {"fills": rows[:2], "cursor": "p2" if len(rows) > 2 else ""}
            if path == "/markets":
                want = params["tickers"].split(",")
                return {"markets": [m for m in markets if m["ticker"] in want]}
            raise AssertionError(path)
        return get

    def row(self, pc, w, engine, family, category):
        return next(r for r in pc["windows"][str(w)]
                    if (r["engine"], r["family"], r["category"]) == (engine, family, category))

    def test_imm_rows_by_family_and_category_at_5_min_4_h_and_to_date(self):
        pc = rv.per_contract(DAY, now=self.now)
        self.assertEqual((pc["from"], pc["to"], pc["account"]), ("2026-10-26", "2026-11-24", {"off": True}))
        t = self.row(pc, 30, "IMM", "*", "*")
        # to date: f1 +$6.00 (settled YES), f2 -$6.00, f3 +$0.50 (the record's 40c): +$0.50 on 35
        self.assertEqual({k: t[k] for k in ("fills", "contracts", "m5_cts", "c_m5", "m4_cts", "c_m4", "val_cts",
                                            "c_to_date", "usd_to_date", "fee_cts", "c_fee")},
                         {"fills": 3, "contracts": 35.0, "m5_cts": 30.0, "c_m5": 3.0, "m4_cts": 10.0, "c_m4": 10.0,
                          "val_cts": 35.0, "c_to_date": 1.43, "usd_to_date": 0.5, "fee_cts": 0.0, "c_fee": None})
        s = self.row(pc, 7, "IMM", "*", "*")
        self.assertEqual((s["contracts"], s["c_to_date"], s["c_m5"], s["c_m4"]), (15.0, 43.33, 5.0, 10.0))
        self.assertEqual([(r["family"], r["category"], r["contracts"], r["c_to_date"]) for r in pc["windows"]["30"]],
                         [("*", "*", 35.0, 1.43), ("*", "Economics", 30.0, 0.0), ("*", "Politics", 5.0, 10.0),
                          ("Fam KXAA", "Economics", 30.0, 0.0), ("Fam KXBB", "Politics", 5.0, 10.0)])
        # the busiest categories at both ends (Jack 2026-12-10: farming, not a flow business to flip)
        self.assertEqual(pc["busy"], ["Economics", "Politics"])
        self.assertEqual(pc["cheapest"], [{"category": "Politics", "contracts": 5.0, "c_to_date": 10.0,
                                           "c_short": 10.0},
                                          {"category": "Economics", "contracts": 30.0, "c_to_date": 0.0,
                                           "c_short": 60.0}])
        self.assertEqual(pc["costliest"], list(reversed(pc["cheapest"])))
        self.assertNotIn("flip", pc)
        L = []
        rv._ev_per_contract(pc, L.append)
        text = "\n".join(L)
        for x in ("- **Per contract filled, by engine, family and Kalshi category [M]** (trading only, before fees; "
                  "30 days, 2026-10-26 to 2026-11-24, marked 11-25 04:30 ET): IMM 35 contracts **+1.4c** to date "
                  "(5 min +3.0c, 4 h +10.0c), +$0.50; 7 days +43.3c on 15.",
                  "  - The account's other fills: not read (IMM_REVIEW_PERCONTRACT_ACCOUNT=0); the IMM's rows only.",
                  "  - **Cheapest to farm** (of the IMM's 2 busiest categories over 30 days, the 2 that cost least "
                  "a contract to date): Politics +10.0c on 5 contracts (7 days +10.0c) **trading made money**; "
                  "Economics +0.0c on 30 contracts (7 days +60.0c).",
                  "  - **Costliest to farm** (the 2 that cost most a contract to date; judge each against the rewards "
                  "it earns, the tax, before calling it a problem): Economics +0.0c on 30 contracts (7 days +60.0c); "
                  "Politics +10.0c on 5 contracts (7 days +10.0c) **trading made money**.",
                  "| engine | family | category | contracts 30d | 5 min | 4 h | to date | $ to date | contracts 7d | "
                  "to date 7d |",
                  "| IMM | Fam KXAA | Economics | 30 | +3.0c | +10.0c | +0.0c | $0.00 | 10 | +60.0c |",
                  "| IMM | Fam KXBB | Politics | 5 | n/a | n/a | +10.0c | +$0.50 | 5 | +10.0c |"):
            self.assertIn(x, text)
        self.assertNotIn("Closest to the flip", text)
        # a pack written before 12/10 ("flip") still renders its cheap end
        old = {k: v for k, v in pc.items() if k not in ("cheapest", "costliest")}
        old["flip"] = pc["cheapest"]
        L2 = []
        rv._ev_per_contract(old, L2.append)
        self.assertIn("  - **Cheapest to farm** (of the IMM's 2 busiest categories", "\n".join(L2))

    def test_account_fills_are_read_once_kept_and_marked_at_settlement_or_last_trade(self):
        y = DAY - timedelta(days=1)
        by_day = {y: [self.af("f1", "KXAAA-1-T1", "bid", 40, 10, fee="0.070000"),          # the IMM's own fill
                      self.af("c1", "KXBTCD-26NOV23-T100", "bid", 30, 10),                  # crypto, settles YES
                      self.af("w1", "KXHIGHNY-26NOV23-B50", "ask", 60, 4),                  # weather, last 55c
                      self.af("o1", "KXCHESS-26-X", "ask", 20, 3, labels=("no", "buy"))]}   # other, no mark
        markets = [{"ticker": "KXBTCD-26NOV23-T100", "status": "finalized", "result": "yes",
                    "settlement_value_dollars": "1.0000", "last_price_dollars": "0.9900"},
                   {"ticker": "KXHIGHNY-26NOV23-B50", "status": "active", "result": "", "last_price_dollars": "0.5500"}]
        calls = []
        with mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT_ACCOUNT": "1"}):
            pc = rv.per_contract(DAY, now=self.now, get=self.reader(by_day, markets, calls))
        ac = pc["account"]
        self.assertEqual({k: ac[k] for k in ("days", "on_file", "failed", "not_over", "days_covered", "imm_matched",
                                             "imm_lacking", "others", "unmarked_cts")},
                         {"days": 30, "on_file": 0, "failed": {}, "not_over": [], "days_covered": 30, "imm_matched": 1,
                          "imm_lacking": 2, "others": 3, "unmarked_cts": 3.0})
        self.assertEqual(len(ac["read"]), 30)
        self.assertEqual([c[0] for c in calls].count("/portfolio/fills"), 31)         # 30 days, one second page
        self.assertEqual([c[1]["tickers"] for c in calls if c[0] == "/markets"],
                         ["KXBTCD-26NOV23-T100,KXCHESS-26-X,KXHIGHNY-26NOV23-B50"])
        cr, we, ot = (self.row(pc, 30, e, "*", "*") for e in ("Crypto", "Weather", "Other"))
        self.assertEqual((cr["contracts"], cr["c_to_date"], cr["usd_to_date"], cr["c_m5"]), (10.0, 70.0, 7.0, None))
        self.assertEqual((we["contracts"], we["c_to_date"], we["usd_to_date"]), (4.0, 5.0, 0.2))
        self.assertEqual((ot["contracts"], ot["val_cts"], ot["c_to_date"]), (3.0, 0.0, None))
        self.assertEqual(self.row(pc, 30, "Crypto", "Fam KXBT", "?")["contracts"], 10.0)
        imm = self.row(pc, 30, "IMM", "*", "*")
        self.assertEqual((imm["contracts"], imm["fee_cts"], imm["c_fee"]), (35.0, 10.0, 0.7))   # f1's fee, by fill id
        p = os.path.join(rv.per_contract_dir(), f"acct_fills_{y.isoformat()}.jsonl")
        self.assertEqual([r["id"] for r in rv._iter_jsonl(p)], ["f1", "c1", "w1", "o1"])
        self.assertEqual(rv._load_json(os.path.join(rv.per_contract_dir(), "settled.json")),
                         {"KXBTCD-26NOV23-T100": 100.0})
        # the next run reads no day again, and no settled market: only the ones still open
        calls.clear()
        with mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT_ACCOUNT": "1"}):
            pc2 = rv.per_contract(DAY, now=self.now, get=self.reader(by_day, markets, calls))
        self.assertEqual((pc2["account"]["on_file"], pc2["account"]["read"]), (30, []))
        self.assertEqual([(c[0], c[1].get("tickers")) for c in calls],
                         [("/markets", "KXCHESS-26-X,KXHIGHNY-26NOV23-B50")])
        self.assertEqual(self.row(pc2, 30, "Crypto", "*", "*")["c_to_date"], 70.0)
        L = []
        rv._ev_per_contract(pc, L.append)
        text = "\n".join(L)
        for x in ("Crypto 10 contracts **+70.0c** to date, +$7.00; 7 days +70.0c on 10",
                  "Weather 4 contracts **+5.0c** to date, +$0.20",
                  "Other 3 contracts **n/a** to date, $0.00",
                  "; Kalshi's fees 0.70c a contract on the 10 read",
                  "  - The account's other fills [M] (read-only, as the 07:00 ET digest reads them; to date at the "
                  "settlement or Kalshi's last trade; no 5 min or 4 h marks): 30 of the 30 days on file (30 read this "
                  "run); 1 of the account's fills were the IMM's by fill id; **2 of the IMM's sink fills on those days "
                  "are not among the account's**: a finding of kind data; 3 contracts with no mark.",
                  "| Crypto | Fam KXBT | ? | 10 | - | - | +70.0c | +$7.00 | 10 | +70.0c |"):
            self.assertIn(x, text)
        # the engines by the 07:00 ET digest's rule
        self.assertEqual([rv.pc_engine(s) for s in ("KXBTCD", "KXETH15M", "KXHIGHNY", "KXLOWTCHI", "KXTEMPMIAH",
                                                    "KXRAINNYCM", "KXCHESS")],
                         ["Crypto", "Crypto", "Weather", "Weather", "Weather", "Other", "Other"])

    def test_a_failed_read_keeps_nothing_for_that_day_and_the_next_run_reads_it(self):
        bad = DAY - timedelta(days=5)
        calls = []
        with mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT_ACCOUNT": "1"}):
            pc = rv.per_contract(DAY, now=self.now, get=self.reader({}, [], calls, fail_day=bad))
        ac = pc["account"]
        self.assertEqual(sorted(ac["failed"]), [(bad + timedelta(days=i)).isoformat() for i in range(6)])
        self.assertEqual(ac["failed"][bad.isoformat()], "RuntimeError: HTTP 503")
        self.assertEqual((len(ac["read"]), ac["days_covered"]), (24, 24))
        self.assertFalse(os.path.exists(os.path.join(rv.per_contract_dir(), f"acct_fills_{bad.isoformat()}.jsonl")))
        self.assertEqual(self.row(pc, 30, "IMM", "*", "*")["contracts"], 35.0)       # the IMM's rows stand
        L = []
        rv._ev_per_contract(pc, L.append)
        self.assertIn(f"24 of the 30 days on file (24 read this run); **6 not read** ({bad.isoformat()} to "
                      f"{DAY.isoformat()}: RuntimeError: HTTP 503); the next run tries them again", "\n".join(L))
        calls.clear()
        with mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT_ACCOUNT": "1"}):
            pc = rv.per_contract(DAY, now=self.now, get=self.reader({}, [], calls))
        self.assertEqual((pc["account"]["on_file"], len(pc["account"]["read"]), pc["account"]["failed"]),
                         (24, 6, {}))
        # a day not over yet is never kept
        with mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT_ACCOUNT": "1"}):
            pc = rv.per_contract(DAY + timedelta(days=1), now=self.now, get=self.reader({}, [], calls))
        self.assertEqual(pc["account"]["not_over"], [(DAY + timedelta(days=1)).isoformat()])
        self.assertFalse(os.path.exists(os.path.join(rv.per_contract_dir(),
                                                     f"acct_fills_{(DAY + timedelta(days=1)).isoformat()}.jsonl")))

    def test_a_sold_touch_that_settles_yes_is_a_loss_and_no_side_is_ever_guessed(self):
        # Jack 2026-12-08: "how is crypto positive cents per contract if ovrall its been down"
        y = DAY - timedelta(days=1)
        # the 12/04 shape: a MIN touch sold at 10c touched and settled YES; a buyback at 95c
        by_day = {y: [self.af("s1", "KXBTCMINMON-26NOV-T40", "ask", 10, 5),
                      self.af("b1", "KXBTCMINMON-26NOV-T40", "bid", 95, 2)]}
        markets = [{"ticker": "KXBTCMINMON-26NOV-T40", "status": "finalized", "result": "yes",
                    "settlement_value_dollars": "1.0000"}]
        with mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT_ACCOUNT": "1"}):
            pc = rv.per_contract(DAY, now=self.now, get=self.reader(by_day, markets, []))
        cr = self.row(pc, 30, "Crypto", "*", "*")
        # sold 5 at 10c: -$4.50; bought 2 at 95c: +$0.10. The labels read both as buys: +$4.60
        self.assertEqual((cr["contracts"], cr["usd_to_date"], cr["c_to_date"]), (7.0, -4.4, -62.86))
        self.assertEqual(pc["account"]["stale"], [])
        # a day kept before the fix (no side_from: its sides came from the labels) is read again
        p = os.path.join(rv.per_contract_dir(), f"acct_fills_{y.isoformat()}.jsonl")
        kept = list(rv._iter_jsonl(p))
        self.assertEqual(sorted((r["id"], r["side"], r["side_from"]) for r in kept),
                         [("b1", "bid", "book_side"), ("s1", "ask", "book_side")])
        rv._write_text(p, "".join(json.dumps({k: v for k, v in dict(r, side="bid").items() if k != "side_from"}) + "\n"
                                  for r in kept))
        res = rv.acct_fills([y], get=self.reader(by_day, markets, []), now=self.now)
        self.assertEqual((res["stale"], res["read"], res["on_file"]), ([y.isoformat()], [y.isoformat()], 0))
        self.assertEqual(sorted(r["side"] for r in rv._iter_jsonl(p)), ["ask", "bid"])
        # a fill with no book_side: the day is not read (never guessed from the labels), and says why
        nb = self.af("n1", "KXBTCD-26NOV22-T1", "bid", 50, 1)
        del nb["book_side"]
        with self.assertRaisesRegex(RuntimeError, r"^1 fill\(s\) without Kalshi's book_side$"):
            rv._acct_read_day(y, self.reader({y: [nb, self.af("n2", "KXBTCD-26NOV22-T1", "ask", 50, 1)]}, [], []))

    def test_the_days_rows_replace_its_earlier_ones_in_the_csv(self):
        p = rv.per_contract_path()
        rv._write_rows(p, [{"day": "2026-11-01", "window": "7", "engine": "IMM", "family": "*", "category": "*",
                            "contracts": 1}], rv.PER_CONTRACT_COLS)
        pc = rv.per_contract(DAY, now=self.now)
        n = len(pc["windows"]["7"]) + len(pc["windows"]["30"])
        self.assertEqual(pc["recorded"], f"{n} rows")
        rv.per_contract(DAY, now=self.now + 3600)
        rows = rv._read_rows(p)
        self.assertEqual([r["day"] for r in rows], ["2026-11-01"] + [DAY.isoformat()] * n)
        t = next(r for r in rows if (r["day"], r["window"], r["engine"], r["family"], r["category"])
                 == (DAY.isoformat(), "30", "IMM", "*", "*"))
        self.assertEqual((t["from"], t["contracts"], t["c_to_date"], t["marked_at"]),
                         ("2026-10-26", "35.0", "1.43", "2026-11-25 05:30"))
        self.assertEqual(rv.per_contract(DAY, now=self.now, record=False).get("recorded"), None)

    def test_section_0b_shows_it_after_the_plan_and_the_switch_turns_it_off(self):
        ns = rv.sec_northstar(DAY, {})
        self.assertEqual(ns["per_contract"]["windows"]["30"][0]["contracts"], 35.0)
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        text = "\n".join(L)
        self.assertLess(text.index("No plan yet"), text.index("- **Per contract filled, by engine, family and Kalshi"))
        with mock.patch.dict(os.environ, {"IMM_REVIEW_PERCONTRACT": "0"}):
            self.assertNotIn("per_contract", rv.sec_northstar(DAY, {}))
        with mock.patch.object(rv, "per_contract", side_effect=ValueError("bad row")):
            ns = rv.sec_northstar(DAY, {})
        L = []
        rv._ev_northstar({"northstar": ns}, L.append)
        self.assertIn("- **Per contract filled, by engine, family and Kalshi category:** FAILED (ValueError: bad row): "
                      "a finding of kind review.", "\n".join(L))

    def test_an_account_record_takes_its_side_from_book_side_never_the_labels(self):
        # 12/08: the raw feed's ask reads ("no", "sell"), and the bot's table called it a bid
        r = rv._acct_row({"ts": 1796705970, "count_fp": "22.00", "yes_price_dollars": "0.8000", "fee_cost": "0.000000",
                          "side": "no", "action": "sell", "book_side": "ask", "outcome_side": "no", "is_taker": False,
                          "fill_id": "x1", "order_id": "o1", "ticker": "KXHIGHLAX-26DEC07-B69.5"})
        self.assertEqual(r, {"id": "x1", "oid": "o1", "ts": 1796705970.0, "t": "KXHIGHLAX-26DEC07-B69.5", "side": "ask",
                             "side_from": "book_side", "px": 80.0, "n": 22.0, "taker": False, "fee": 0.0})
        # every shape the feed sends: book_side alone decides
        for side, action, bs in (("yes", "buy", "bid"), ("no", "sell", "ask"), ("no", "buy", "ask")):
            self.assertEqual(rv._acct_row(self.af("y1", "KXA-1", bs, 50, 1, labels=(side, action)))["side"], bs)
        r = rv._acct_row({"created_time": "2026-12-08T04:59:30Z", "count": 3, "yes_price": 12, "side": "yes",
                          "action": "sell", "book_side": "ask", "trade_id": "t9", "market_ticker": "KXA-1"})
        self.assertEqual((r["id"], r["ts"], r["t"], r["side"], r["px"], r["n"], r["fee"]),
                         ("t9", datetime(2026, 12, 8, 4, 59, 30, tzinfo=timezone.utc).timestamp(), "KXA-1", "ask",
                          12.0, 3.0, None))
        # no book_side: no row, whatever the labels say
        self.assertIsNone(rv._acct_row({"ticker": "KXA-1", "ts": 1, "count_fp": "1.00", "yes_price_dollars": "0.5",
                                        "side": "yes", "action": "buy"}))
        self.assertIsNone(rv._acct_row({"ticker": "KXA-1", "ts": 1, "count_fp": "0.00", "yes_price_dollars": "0.5",
                                        "book_side": "bid"}))
        self.assertEqual([rv._market_value(m) for m in (
            {"result": "no", "last_price_dollars": "0.9"}, {"status": "finalized", "settlement_value_dollars": "0.4200"},
            {"status": "active", "last_price_dollars": "0.3100"}, {"status": "active", "last_price_dollars": "0.0000"})],
            [(0.0, "settled"), (42.0, "settled"), (31.0, "last"), (None, "")])


class CaptureTests(Base):
    """5b. Program capture speed (imm_capture; Jack 2026-12-10, of the farming levers:
    "focus on 1 and 3")."""

    def seed(self):
        import imm_capture
        end = datetime.combine(DAY + timedelta(days=1), datetime.min.time(), tzinfo=rv.ET).timestamp()
        s = end - 2 * 86400
        z = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(os.path.join(self.status, imm_capture.PROGRAMS_FILE), "w") as fh:
            json.dump({"KXAAA-1-T1": {"periods": [[z(s), z(s + 86400), False]], "period_rewards": [100000]}}, fh)
        with open(os.path.join(self.status, imm_capture.HOURLY_FILE), "w") as fh:
            json.dump({"cycle_log_x.csv": {"sig": "1", "markets": {"KXAAA-1-T1": {str(int(s // 3600) + 3): 0.48}}}}, fh)

    def test_the_section_is_collected_and_rendered(self):
        self.seed()
        ev = rv.collect(DAY, bootstrap_days=0, only=["capture"])
        cp = ev["capture"]
        self.assertNotIn("error", cp)
        self.assertEqual((cp["periods"], cp["captured"]["n"], cp["captured"]["median_h"]), (1, 1, 3))
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 5b. Program capture speed", md)
        self.assertIn("| Fam KXAA | 1 | 0% | 3 h | 3 h |", md)
        self.assertIn(("5b. Program capture speed", rv._ev_capture), rv.EV_SECTIONS)
        labels = [x[0] for x in rv.EV_SECTIONS]
        self.assertEqual(labels.index("5b. Program capture speed"), labels.index("5. Coverage and uptime") + 1)

    def test_off_by_switch_and_missing_files(self):
        with mock.patch.dict(os.environ, {"IMM_REVIEW_CAPTURE": "0"}):
            self.assertNotIn("capture", rv.collect(DAY, bootstrap_days=0, only=["capture"]))
        ev = rv.collect(DAY, bootstrap_days=0, only=["capture"])
        self.assertEqual(ev["capture"]["missing"], ["reward_programs.json", "reward_est_hourly_cache.json"])


class KeepSideTests(Base):
    """3c. The breakers' kept sides read directly, and the change registry's keep metrics
    (imm_keep_report; Jack 2026-12-13: "1, 2, 4")."""

    def seed(self):
        import imm_keep_report as kr
        t0, _t1 = kr.et_bounds(DAY)
        t = t0 + 10 * 3600
        d = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")
        z = lambda x: datetime.fromtimestamp(x, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000000+00:00")
        with open(os.path.join(self.status, f"ws_tape_{d}.jsonl"), "w") as fh:
            fh.write(json.dumps({"ev": "trip", "ts": t, "mode": "on", "ab": "pause", "event": "KXE-1",
                                 "ticker": "KXE-1-A", "hits": "bid", "hold_s": 60.0,
                                 "pull": [["KXE-1-A", "p1", "bid", 40.0, 10.0]],
                                 "keep": {"side": "ask", "markets": "all"},
                                 "kept": [["KXE-1-A", "k1", "ask", 45.0, 20.0]]}) + "\n")
        with open(os.path.join(self.status, f"fills_{d}.jsonl"), "w") as fh:
            fh.write(json.dumps({"ts": t + 10, "order_id": "k1", "ticker": "KXE-1-A", "our_book_side": "ask",
                                 "our_price_cents": 45, "count": 20.0}) + "\n")
        with open(os.path.join(self.status, f"cycle_log_{d}.csv"), "w") as fh:
            fh.write("ts,ticker,ext_bid,ext_ask,yes_depth,no_depth,target,est_frac,pool_per_day,"
                     "own_bid_ct,own_ask_ct\n")
            for x, b, a in ((t - 60, 40, 46), (t + 320, 40, 44), (t + 4 * 3600 + 20, 48, 50)):
                fh.write(f"{z(x)},KXE-1-A,{b},{a},1000,1000,100,0.5,86.4,100,100\n")
        with open(os.path.join(self.status, "event_exclusive.json"), "w") as fh:
            json.dump({"events": {"KXE-1": {"x": False, "at": 0}}}, fh)

    def test_the_section_is_collected_and_rendered(self):
        self.seed()
        ev = rv.collect(DAY, bootstrap_days=0, only=["keep"])
        kp = ev["keep"]
        self.assertNotIn("error", kp)
        self.assertEqual((kp["day"]["kept_orders"], kp["day"]["total"]["ct"]), (1, 20))
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 3c. Kept sides of the breakers", md)
        self.assertIn("| tape / hit market / not exclusive |", md)
        labels = [x[0] for x in rv.EV_SECTIONS]
        self.assertEqual(labels.index("3c. Kept sides of the breakers"),
                         labels.index("3b. Fills before the decision") + 1)
        with mock.patch.dict(os.environ, {"IMM_REVIEW_KEEP": "0"}):
            self.assertNotIn("keep", rv.collect(DAY, bootstrap_days=0, only=["keep"]))

    def _days(self, split, nets, metric="keep"):
        import imm_keep_report as kr
        for i, n in enumerate(nets, 1):
            m = {"windows": 10, "kept_h": 1.0, "filled": 1, "ct": 5.0, "p5": 0.0, "p4": n - 1.0,
                 "pnow": 0.0, "rew": 1.0, "net": n, "net_now": n}
            kr.save_day(self.status, {"day": (split + timedelta(days=i)).isoformat(), "final": True,
                                      "kept_orders": 3, "metrics": {metric: m}})

    def test_a_keep_metric_reads_the_kept_sides_against_zero(self):
        split = DAY - timedelta(days=8)
        self._days(split, [20.0, 18.0, 25.0, 12.0, 30.0, 16.0, 22.0])
        r = rv.change_readout({"book": True}, split, 7, DAY, "keep")
        self.assertEqual((r["after_days"], r["before_days"], r["book"]), (7, 0, False))
        self.assertAlmostEqual(r["delta"]["net"], 20.43, places=2)
        self.assertEqual(r["delta"]["keep"], r["delta"]["net"])
        self.assertEqual(r["p"], round(2 / 128, 4))
        self.assertEqual(r["call"], "new, better")
        self.assertEqual(r["scope_key"], rv.scope_key({"book": True}))
        self.assertIn("kept sides", r["scope"])
        self.assertEqual(rv.change_readout({"book": True}, split, 7, DAY, "keep:sweep-other")["call"],
                         "no data")

    def test_a_mixed_keep_readout_is_no_clear_change(self):
        split = DAY - timedelta(days=8)
        self._days(split, [20.0, -18.0, 25.0, -12.0, 3.0, -16.0, 2.0])
        r = rv.change_readout({"book": True}, split, 7, DAY, "keep")
        self.assertEqual(r["call"], "new, no clear change")
        self.assertIsNotNone(r["mde"])

    def test_keep_metrics_are_registry_metrics(self):
        for m in rv.KEEP_METRICS:
            self.assertIn(m, rv.CHANGE_METRICS)


def _own_tests_only(cls):
    """A test class that borrows another's fixture runs only its own tests."""
    for n in dir(cls):
        if n.startswith("test") and n not in cls.__dict__:
            setattr(cls, n, None)
    return cls


@_own_tests_only
class TrialRowAndEndingTests(BooksTests):
    """Jack 2026-12-14: "cheap books / night books / Foot traffic longshot trial look to perform
    well ... why arent these brought up in the daily review?". The trial gets its own 1b row,
    and a strategy ending within 3 days is a section 0 flag."""

    MCD, GONE, BK, LATER = ("KXMCDFT-06JAN27-T93P5", "KXGONEFT-06JAN27-T1", "KXBKFT-06JAN27-T5",
                            "KXLATERFT-06JAN27-T1")

    def setUp(self):
        super().setUp()
        e = {"side": "no", "px": 2, "size": 1000, "stop": "2026-11-27T05:00:00Z"}
        self.jsonl(os.path.join("..", "ca-ft-trial", "list_history.jsonl"), [
            {"at": "2026-11-23T14:00:00Z", "markets": {self.MCD: e, self.GONE: e}},     # in force at the day's start
            {"at": "2026-11-24T10:00:00Z", "markets": {self.MCD: e, self.BK: e}},       # written in the day
            {"at": "2026-11-25T12:00:00Z", "markets": {self.LATER: e}}])                # after the day
        self.write("ca_cheap_trial.json", json.dumps({"stop": "2026-11-27T05:00:00Z", "markets": {self.BK: e}}))
        self.write("ca_trial_report.json", json.dumps({"days": {DAY.isoformat(): {
            "rewards": 1.9, "fill_cost": 0.0, "markets": 3}}}))
        self.archive(DAY, dict(self.rows, **{self.MCD: _row(rew=1.5, pnl=0.2), self.BK: _row(rew=0.5),
                                             self.LATER: _row(rew=0.3)}))
        rv._BOOK_MEMO.clear()
        self.lives = ({"KXBKFT": {"now": {"ends_last": rv._ts_of("2026-11-30T05:00:00Z")},
                                  "history": {"programs": 9, "avg_day": 50.0, "share_paid": 0.8}},
                       "KXMCDFT": {"history": {"programs": 4, "avg_day": 20.0, "share_paid": 0.5}}}, {"as_of": 0})

    def test_the_trial_row_holds_what_its_list_held_in_the_day(self):
        self.assertEqual(rv.trial_markets(DAY), {self.MCD, self.GONE, self.BK})
        with mock.patch.object(rv, "program_lives", return_value=self.lives):
            bk = self.books()
        by = {r["key"]: r for r in bk["strategies"]}
        t = by["ca-trial"]
        self.assertEqual((t["kind"], t["status"], t["day"]["markets"], t["day"]["rew"], t["day"]["pnl"]),
                         ("trial", "live", 2, 2.0, 0.2))
        self.assertIn("1 listed now, to Nov 26 ET (11-27 05:00Z)", t["how"])
        self.assertEqual(t["until"], rv._ts_of("2026-11-27T05:00:00Z"))
        self.assertTrue(bk["tie"]["ok"])                                 # LATER stays in its family
        self.assertEqual(bk["trial_report"], {"rewards": 1.9, "fill_cost": 0.0, "markets": 3})
        pe = t["after_end"]
        self.assertEqual((pe["series"], pe["past"], pe["past_sample"], pe["programs_90d"], pe["avg_day"]),
                         (4, 1, ["KXBKFT"], 13, 70.0))
        L = []
        rv._ev_books({"books": bk}, L.append)
        md = "\n".join(L)
        self.assertIn("| Foot traffic trial | live |", md)
        self.assertIn("Cross-check: the foot traffic trial's own email reads rewards +$1.90 over 3 markets", md)
        self.assertIn("**Foot traffic trial ends Nov 26 ET (11-27 05:00Z)** (a flag in section 0): 1 of its 4 "
                      "series have a program paying past", md)

    def test_an_end_within_three_days_is_a_flag(self):
        with mock.patch.object(rv, "program_lives", return_value=self.lives):
            bk = self.books()
        fl = {f["fingerprint"]: f for f in rv.book_flags(DAY, {"books": bk})}
        f = fl["book:ending-ca-trial-20261127"]
        self.assertEqual((f["kind"], f["severity"]), ("strategy", "P2"))
        self.assertIn("Foot traffic trial ends Nov 26 ET (11-27 05:00Z), 2.0 days after the review day: extend "
                      "it, change it or let it end", f["title"])
        self.assertTrue(f["evidence"][0].startswith("since 2026-11-24: net +$2.20 = rewards +$2.00 MODELLED"),
                        f["evidence"][0])
        self.assertIn("paid on a median 80% of days", f["evidence"][1])
        # an end further out, or already past: no flag
        for stop in ("2026-11-29T05:00:00Z", "2026-11-24T04:00:00Z"):
            self.write("ca_cheap_trial.json", json.dumps({"stop": stop, "markets": {self.BK: {}}}))
            rv._BOOK_MEMO.clear()
            with mock.patch.object(rv, "program_lives", return_value=self.lives):
                bk = self.books()
            self.assertFalse([x for x in rv.book_flags(DAY, {"books": bk}) if x["fingerprint"].startswith(
                "book:ending")], stop)

    def test_the_longshot_trial_has_its_own_row(self):
        # THE LONGSHOT TRIAL (Jack 2026-12-14: "Yes, build it"): its own row from its own
        # list history, after the foot traffic trial's (the bot loads its list first)
        L1, L2 = "KXTRUMPADMINLEAVE-26DEC31-DCOL", "KXHEADLINE-BOS27DEC31-ZAC"
        e = {"side": "yes", "px": 2, "size": 1000, "stop": "2026-11-27T05:00:00Z"}
        self.jsonl(os.path.join("..", "ls-trial", "list_history.jsonl"), [
            {"at": "2026-11-24T09:00:00Z", "markets": {L1: e, L2: e, self.MCD: e}}])
        self.write("longshot_trial.json", json.dumps({"stop": "2026-12-31T05:00:00Z", "markets": {L1: e}}))
        self.archive(DAY, dict(self.rows, **{self.MCD: _row(rew=1.5, pnl=0.2), self.BK: _row(rew=0.5),
                                             L1: _row(rew=0.7, pnl=-0.1), L2: _row(rew=0.2)}))
        rv._BOOK_MEMO.clear()
        with mock.patch.object(rv, "program_lives", return_value=self.lives):
            bk = self.books()
        by = {r["key"]: r for r in bk["strategies"]}
        ls = by["ls-trial"]
        self.assertEqual((ls["label"], ls["kind"], ls["status"], ls["day"]["markets"], round(ls["day"]["rew"], 2)),
                         ("Longshot trial", "trial", "live", 2, 0.9))
        self.assertEqual(by["ca-trial"]["day"]["markets"], 2)          # MCD stays the foot traffic trial's
        self.assertIn("1 listed now, to Dec 30 ET (12-31 05:00Z)", ls["how"])
        self.assertTrue(bk["tie"]["ok"])
        self.assertEqual(rv.TEST_STOP_RULES["ls-trial"][:22], "no rung of its rests o")
        with mock.patch.dict(os.environ, {"IMM_REVIEW_LS_TRIAL": "0"}):
            rv._BOOK_MEMO.clear()
            self.assertNotIn("ls-trial", [sp["key"] for sp in rv.book_specs(DAY)])

    def dark_books(self, writes, rows):
        """The trial live with `writes` as its list history and no market of its own in the day."""
        self.jsonl(os.path.join("..", "ca-ft-trial", "list_history.jsonl"),
                   [{"at": at, "markets": {t: {"side": "no", "px": 2} for t in mk}} for at, mk in writes])
        self.archive(DAY, rows)
        rv._BOOK_MEMO.clear()
        with mock.patch.object(rv, "program_lives", return_value=self.lives):
            bk = self.books()
        self.assertTrue(bk["tie"]["ok"])
        L = []
        rv._ev_books({"books": bk}, L.append)
        fps = [f["fingerprint"] for f in rv.book_flags(DAY, {"books": bk})]
        return {r["key"]: r for r in bk["strategies"]}["ca-trial"], "book:dark-ca-trial" in fps, "\n".join(L)

    def test_a_trial_whose_lister_listed_nothing_is_not_dark(self):
        # R-261224-03: the foot traffic trial's own rules emptied its list; it read dark five mornings running
        r, flagged, md = self.dark_books([("2026-11-23T14:00:00Z", [self.MCD]), ("2026-11-24T05:00:00Z", [])],
                                         self.rows)
        self.assertFalse(flagged)
        self.assertEqual(r["dark_why"], "its lister listed nothing from 11/24 00:00 ET (its own rules), so there "
                                        "was nothing to rest")
        self.assertIn("Live with no market of its own on the day, and why (no flag): Foot traffic trial: its "
                      "lister listed nothing", md)
        # the same list held all day with nothing rested: a real dark book
        r, flagged, md = self.dark_books([("2026-11-23T14:00:00Z", [self.MCD])], self.rows)
        self.assertTrue(flagged)
        self.assertIsNone(r.get("dark_why"))
        self.assertNotIn("(no flag)", md)
        # and held for hours before it emptied: dark too
        self.assertTrue(self.dark_books([("2026-11-23T14:00:00Z", [self.MCD]), ("2026-11-24T17:00:00Z", [])],
                                        self.rows)[1])

    def test_a_strategy_whose_markets_earned_under_an_earlier_row_is_not_dark(self):
        # R-261223-10: the longshot trial's markets are the nights pilot's, which claims them first
        r, flagged, md = self.dark_books([("2026-11-23T14:00:00Z", ["KXNIGHT-26X-A"])], self.rows)
        self.assertFalse(flagged)
        self.assertEqual(r["dark_why"], "claimed by Nights pilot (1 market): its listed tickers earned +$2.00 "
                                        "MODELLED under that row")
        # claimed but earning nothing there: nothing rested, so it stays dark
        r, flagged, _ = self.dark_books([("2026-11-23T14:00:00Z", ["KXNIGHT-26X-A"])],
                                        dict(self.rows, **{"KXNIGHT-26X-A": _row(rew=0, pnl=-1)}))
        self.assertTrue(flagged)

    def test_the_nights_pilot_ending_flags_too_and_the_row_can_be_off(self):
        self.config(dict(self.CFG, **{"code:ASTEST_MLB_UNTIL": "2026-11-26 05:00:00+00:00"}))
        self.write("ca_cheap_trial.json", json.dumps({"stop": "2026-12-31T05:00:00Z", "markets": {}}))
        with mock.patch.object(rv, "program_lives", return_value=({}, {"error": "reward_programs.json missing"})):
            bk = self.books()
        fl = {f["fingerprint"]: f for f in rv.book_flags(DAY, {"books": bk})}
        self.assertIn("book:ending-nights-20261126", fl)
        self.assertIn("unread (reward_programs.json missing)", fl["book:ending-nights-20261126"]["evidence"][1])
        with mock.patch.dict(os.environ, {"IMM_REVIEW_CA_TRIAL": "0"}):
            rv._BOOK_MEMO.clear()
            self.assertNotIn("ca-trial", [sp["key"] for sp in rv.book_specs(DAY)])


@_own_tests_only
class RunningTestsSectionTests(BooksTests):
    """Section 1c (Jack 2026-12-14: "is the bot coming up with new ideas to test? and
    suggestions on improving the existing test? it should")."""

    def snap(self, utc, rows):
        self.jsonl(f"selection_snapshot_{utc}.jsonl", rows)

    def test_each_test_and_what_sat_out_on_price(self):
        def r(ts, t, pool, mid=99.0, dec="extreme_mid", end="2026-11-26T05:00:00+00:00", sp=0.0):
            return {"ts": ts, "ticker": t, "decision": dec, "series": t.split("-")[0], "dollars_per_day": pool,
                    "mid_cents": mid, "program_end": end, "spread_cents": sp}
        self.snap("2026-11-24", [
            r("2026-11-24T12:00:00+00:00", "KXRT-X-45", 100.0),
            r("2026-11-24T14:00:00+00:00", "KXRT-X-45", 80.0),            # its latest row of the day counts
            r("2026-11-24T14:00:00+00:00", "KXRT-X-90", 50.0, mid=4.0, sp=2.0),
            r("2026-11-24T14:00:00+00:00", "KXCHEAP-29-A", 10.0),        # rests a cheap-side rung
            r("2026-11-24T14:00:00+00:00", "KXEND-1-A", 70.0, end="2026-11-24T13:00:00+00:00"),   # program over
            r("2026-11-24T14:00:00+00:00", "KXSEL-1-A", 70.0, dec="selected"),
            r("2026-11-24T03:00:00+00:00", "KXEARLY-1-A", 70.0)])                                 # the day before
        self.snap("2026-11-25", [r("2026-11-25T03:00:00+00:00", "KXLATE-1-A", 30.0, mid=1.0)])
        ev = {"books": self.books()}
        te = rv.sec_tests(DAY, ev)
        keys = [x["key"] for x in te["tests"]]
        self.assertIn("nights", keys)
        self.assertIn("cheap", keys)
        n = next(x for x in te["tests"] if x["key"] == "nights")
        self.assertEqual((n["since"]["net"], n["per_day_7"], n["stop_rule"][:20]), (3.0, 1.5, "the family's $100/da"))
        # each test names the series it covers: the digest makes no size call on them
        self.assertTrue(n["series"])
        self.assertTrue(all(isinstance(x, str) and "-" not in x for t in te["tests"] for x in t["series"]))
        so = te["sat_out"]
        self.assertEqual((so["markets"], so["n_series"], so["pool"], so["covered"], so["pool_covered"]),
                         (4, 3, 170.0, 1, 10.0))
        self.assertEqual([(b["series"], b["markets"], b["pool"], b["long"]) for b in so["series"]],
                         [("KXRT", 2, 130.0, 1), ("KXLATE", 1, 30.0, 0), ("KXCHEAP", 1, 10.0, 1)])
        # R-261221-07: what a rung would cost: the cheap side's median mid (1c on the long market's NO side,
        # 4c on the other), and only the first has its cheap bid at 2c or under (4c less half of 2c is 3c)
        self.assertEqual([(b["median_mid_cheap_side"], b["n_touch_1_2c"]) for b in so["series"]],
                         [(2.5, 1), (1.0, 1), (1.0, 1)])
        ev["tests"] = te
        L = []
        rv._ev_tests(ev, L.append)
        md = "\n".join(L)
        self.assertIn("## 1c. Running tests: improve, extend or end, and what to test next", md)
        self.assertIn("| Nights pilot | live |", md)
        self.assertIn("4 markets in 3 series on $170.00/day of listed pool", md)
        self.assertIn("| KXRT | Fam KXRT | 2 | $130.00 | 1 | 2.5c | 1 | 0 ($0.00) |", md)
        self.assertEqual(rv.EV_SECTIONS[4][0], "1c. Running tests")

    def test_no_snapshot_and_a_failed_1b(self):
        te = rv.sec_tests(DAY, {"books": self.books()})
        self.assertEqual(te["sat_out"], {"error": "no selection snapshot for the day"})
        self.assertEqual(rv.sec_tests(DAY, {"books": {"error": "x"}}), {"error": "section 1b failed: x"})

    def test_put_checks_every_test_has_a_call_and_a_next(self):
        d = os.path.join(self.review, DAY.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "evidence.json"), "w", encoding="utf-8") as fh:
            json.dump({"tests": {"tests": [{"key": "nights", "label": "Nights pilot"},
                                           {"key": "ca-trial", "label": "Foot traffic trial"},
                                           {"key": "cheap", "label": "Cheap-side books"}]}}, fh)
        obj = {"tests": [{"key": "nights", "call": "keep", "why": "x"},
                         {"key": "ca-trial", "call": "extend", "why": "y"}]}
        got = {c["id"]: c["msg"] for c in rv.tests_checks(DAY, obj)}
        self.assertEqual(sorted(got), ["tests:ca-trial", "tests:cheap", "tests:next"])
        self.assertIn("file the change as an idea", got["tests:ca-trial"])
        self.assertIn("no call", got["tests:cheap"])
        obj = {"tests": [{"key": "nights", "call": "size-down", "why": "x", "idea": "Nights X6"},
                         {"key": "ca-trial", "call": "extend", "why": "y", "idea": "ft-extend"},
                         {"key": "cheap", "call": "keep", "why": "z"}],
               "ideas": [{"fingerprint": "nights-x6"}, {"fingerprint": "ft-extend"}, {"fingerprint": "rt-rung"}],
               "tests_next": {"idea": "rt-rung"}}
        self.assertEqual(rv.tests_checks(DAY, obj), [])
        obj["tests_next"] = {"idea": "not-filed"}
        self.assertEqual([c["id"] for c in rv.tests_checks(DAY, obj)], ["tests:next"])
        obj["tests_next"] = {"why_none": "lever by lever ..."}
        obj["tests"][2]["call"] = "maybe"
        self.assertEqual([c["id"] for c in rv.tests_checks(DAY, obj)], ["tests:cheap"])
        os.remove(os.path.join(d, "evidence.json"))           # no section 1c that day: nothing to check
        self.assertEqual(rv.tests_checks(DAY, {}), [])

    AB_ROW = {"key": "tox-pause", "label": "Toxic-fill pause A/B", "kind": "ab", "status": "RUNNING",
              "how": "live A/B", "until": 1799798400.0, "days_left": 27.0, "since_from": "2026-12-16",
              "day": {"net": -1.0, "rew": None, "pnl": None, "markets": None}, "d7": {},
              "since": {"net": -1.0, "rew": -0.2, "pnl": None, "days": 1}, "per_day_7": None,
              "per_day_before": None, "stop_rule": "STOP: treated trail control by $150 at 4 h",
              "record": "day 1 of 28; 1 treated / 1 control units", "verdict": "RUNNING"}

    def test_the_live_ab_rows_join_and_a_failure_is_a_line(self):
        """The toxic-fill A/Bs (Jack 2026-12-15: "Yes, build it") come from their own scorer."""
        import imm_tox_ab_report
        with mock.patch.object(imm_tox_ab_report, "review_rows", return_value=[dict(self.AB_ROW)]) as m:
            te = rv.sec_tests(DAY, {"books": self.books()})
        m.assert_called_once_with(rv.STATUS_DIR, DAY)
        self.assertEqual(te["tests"][-1]["key"], "tox-pause")
        self.assertNotIn("ab_error", te)
        L = []
        rv._ev_tests({"tests": te}, L.append)
        md = "\n".join(L)
        self.assertIn("| Toxic-fill pause A/B | RUNNING |", md)
        self.assertIn("day 1 of 28; 1 treated / 1 control units", md)
        with mock.patch.object(imm_tox_ab_report, "review_rows", side_effect=ValueError("bad line")):
            te = rv.sec_tests(DAY, {"books": self.books()})
        self.assertEqual(te["ab_error"], "ValueError: bad line")
        self.assertIn("nights", [x["key"] for x in te["tests"]])      # the books' rows stand
        L = []
        rv._ev_tests({"tests": te}, L.append)
        self.assertIn("The toxic-fill A/B rows FAILED: ValueError: bad line", "\n".join(L))
        self.assertEqual(rv.sec_tests(DAY, {"books": self.books()}).get("ab_error"), None)   # no file: no row

    def test_a_running_ab_takes_keep_or_end_only(self):
        d = os.path.join(self.review, DAY.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "evidence.json"), "w", encoding="utf-8") as fh:
            json.dump({"tests": {"tests": [dict(self.AB_ROW),
                                           dict(self.AB_ROW, key="tox-halve", label="Book-move halving A/B",
                                                status="INCONCLUSIVE")]}}, fh)
        obj = {"ideas": [{"fingerprint": "x"}], "tests_next": {"idea": "x"},
               "tests": [{"key": "tox-pause", "call": "narrow", "why": "w", "idea": "x"},
                         {"key": "tox-halve", "call": "extend", "why": "w", "idea": "x"}]}
        got = {c["id"]: c["msg"] for c in rv.tests_checks(DAY, obj)}
        self.assertEqual(sorted(got), ["tests:tox-pause"])            # past its read: Jack's call, any idea
        self.assertIn("preregistered A/B before its read day", got["tests:tox-pause"])
        obj["tests"][0]["call"] = "keep"
        self.assertEqual(rv.tests_checks(DAY, obj), [])
        obj["tests"][0]["call"] = "end"
        self.assertEqual(rv.tests_checks(DAY, obj), [])


class SizeStepTests(Base):
    """A size step is judged on its own readout, never inside its cluster (Jack 2026-12-14)."""

    def test_what_is_a_size_step(self):
        self.assertTrue(rv.is_size_step({"key": "env:IMM_ASTEST_MLB_SIZE_MULT@bcb19afa"}))
        self.assertTrue(rv.is_size_step({"key": "env:IMM_SERIES_HOUR_MULT@1"}))
        self.assertFalse(rv.is_size_step({"key": "env:IMM_ASTEST_MLB_SERIES@df127d18"}))
        self.assertTrue(rv.is_size_step({"key": "2b6511a", "subject": "imm nights pilot x6 (was x4)",
                                         "body": "IMM_ASTEST_MLB_SIZE_MULT=6 on the launcher's line"}))
        self.assertTrue(rv.is_size_step({"key": "35cde2f", "subject": "imm: Pokemon family size x2 -> x3"}))
        self.assertTrue(rv.is_size_step({"key": "a", "subject": "z", "expect": "goes x4 to x6 across members"}))
        self.assertFalse(rv.is_size_step({"key": "b", "subject": "imm: the nights email reads the window"}))

    def test_a_size_step_inside_a_cluster_is_flagged_with_its_own_numbers(self):
        ro = [{"size_step": True, "same_money_as": ["ebda2e2"], "keys": ["2b6511a"], "split": "2026-12-06",
               "scope": "29 series", "call": "no clear change", "metric": "net", "horizon": 7,
               "delta": {"net": -20.56, "rew": 1.76, "pnl": -22.31}, "t": {"net": -1.6}, "p": 0.141, "mde": 36.04,
               "expect_usd_day": 25.0, "subjects": ["imm nights pilot x6 (was x4)"]},
              {"size_step": True, "keys": ["lead"], "metric": "net", "delta": {"net": 5.0}},       # its own lead, up
              {"size_step": True, "keys": ["down"], "metric": "net", "delta": {"net": -3.0}, "horizon": 7},
              {"size_step": False, "same_money_as": ["x"], "keys": ["other"], "delta": {"net": -9.0}}]
        rows = rv.size_step_rows(ro)
        self.assertEqual([r["keys"] for r in rows], [["2b6511a"], ["down"]])
        fl = rv.registry_flags(DAY, {"registry": {"size_steps": rows}})
        f = fl[0]
        self.assertEqual((f["fingerprint"], f["kind"], f["severity"]), ("registry:size-step-2b6511a-7", "strategy", "P2"))
        self.assertEqual(f["title"], "Size step 2b6511a reads -$20.56/day net on its own readout (rewards +$1.76, "
                                     "trading -$22.31): judge it on its own")
        self.assertIn("expected +$25.00/day when it went live", f["evidence"][1])
        self.assertIn("SAME MONEY as ebda2e2", f["evidence"][2])
        self.assertEqual(fl[1]["evidence"][2], "the lead of its own readout")
        self.assertEqual(rv.registry_flags(DAY, {}), [])


class LosersAheadTests(Base):
    """2d. The programs about to start on series that lately lost money (12/26: monthly rain's
    January programs were on Kalshi's list and nothing set them beside December's loss)."""

    def collect(self, **env):
        with mock.patch.dict(os.environ, env):
            return rv.collect(DAY, bootstrap_days=0, only=["losers_ahead"])

    def seed(self):
        end = rv.et_bounds(DAY)[1]
        iso = lambda h: datetime.fromtimestamp(end + h * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        def prog(a, b, usd_):
            return {"periods": [[iso(a), iso(b), False]], "reward": usd_ * 10000}
        self.write("reward_programs.json", json.dumps({
            "KXRAINAAAM-26DEC-1": prog(24, 120, 100), "KXRAINAAAM-26DEC-2": prog(25, 120, 50),
            "KXRAINBBBM-26DEC-1": prog(24, 120, 100),
            "KXRT-GOOD-90": prog(24, 48, 700),                   # its series made money
            "KXRAINCCCM-26NOV-1": prog(-24, 12, 900),            # already running at the day's end
            "KXRAINCCCM-26DEC-1": prog(24 * 9, 24 * 20, 900)}))  # further out than the horizon
        F = {k: 0 for k in rv.DAY_FIELDS}

        def row(**kw):
            return [dict(F, **kw)[k] for k in rv.DAY_FIELDS]
        self.archive(DAY, {"KXRAINAAAM-26NOV-1": row(rew=10, pnl=-90, cr=-20, cs=-10, fills=3, cts=300),
                           "KXRAINCCCM-26NOV-1": row(rew=0, pnl=-900, fills=9, cts=900),
                           "KXRT-GOOD-80": row(rew=50, pnl=-20, fills=1, cts=10)})
        self.archive(DAY - timedelta(days=1), {"KXRAINBBBM-26NOV-1": row(rew=5, pnl=-45, fills=2, cts=100)})

    def test_a_losing_familys_next_programs_are_listed_as_one_batch(self):
        self.seed()
        la = self.collect()["losers_ahead"]
        self.assertNotIn("error", la)
        self.assertEqual((la["ahead"], la["days"]), (2, 2))
        r, = la["batches"]                      # -80 and -40: neither city alone is over the bar
        self.assertEqual((r["series"], r["markets"], r["pool"], r["in_h"]), (2, 3, 250, 24.0))
        self.assertEqual((r["rew"], r["pnl"], r["new_fills"], r["net"]), (15.0, -135.0, -105.0, -120.0))
        self.assertEqual((r["fills"], r["cts"]), (5, 400))
        self.assertEqual(r["worst"], [["KXRAINAAAM", -80.0], ["KXRAINBBBM", -40.0]])
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 2d. Losers with a new program ahead", md)
        self.assertIn("| 24 h | 2 | 3 | $250 | -$120.00 | +$15.00 | -$135.00 | -$105.00 | 5 | 400 | "
                      "KXRAINAAAM -$80.00, KXRAINBBBM -$40.00 |", md)

    def test_one_losing_series_lists_a_batch_that_made_money(self):
        self.seed()
        with mock.patch.object(rv, "LOSERS_AHEAD_NET", -60.0), \
                mock.patch.object(rv, "family_of", return_value=("One family", "")):
            self.archive(DAY, {"KXRAINAAAM-26NOV-1": [dict({k: 0 for k in rv.DAY_FIELDS}, rew=10, pnl=-90)[k]
                                                      for k in rv.DAY_FIELDS],
                               "KXRAINBBBM-26NOV-2": [dict({k: 0 for k in rv.DAY_FIELDS}, rew=500)[k]
                                                      for k in rv.DAY_FIELDS]})
            la = rv.sec_losers_ahead(DAY)
        r = next(x for x in la["batches"] if x["series"] == 2)
        self.assertGreater(r["net"], 0)
        self.assertEqual(r["worst"], [["KXRAINAAAM", -80.0]])

    def test_nothing_ahead_a_missing_file_and_the_switch(self):
        self.write("reward_programs.json", json.dumps({}))
        L = []
        rv._ev_losers_ahead(self.collect(), L.append)
        self.assertIn("None of the 0 batches ahead.", L)
        os.remove(rv.programs_path())
        self.assertIn("unreadable", self.collect()["losers_ahead"]["error"])
        ev = self.collect(IMM_REVIEW_LOSERS_AHEAD="0")
        self.assertNotIn("losers_ahead", ev)
        L = []
        rv._ev_losers_ahead(ev, L.append)
        self.assertIn("IMM_REVIEW_LOSERS_AHEAD=0", "\n".join(L))


class Next7Tests(Base):
    """1d. The next 7 days (Jack 2026-12-28: "add a 'next 7 days' block. Cover settlements with
    dollars at risk, test read dates and program end dates"; "Build all")."""

    def setUp(self):
        super().setUp()
        self.end = rv.et_bounds(DAY)[1]
        self.now = self.end + 4.5 * 3600
        self.calls = []
        utc = datetime.fromtimestamp(self.now, timezone.utc)
        self.jsonl(f"marks_{utc:%Y-%m-%d}.jsonl", [
            {"ts": self.iso(4.4), "ticker": t, "pos": q, "avg_cents": avg, "last_cents": last, "mark_cents": mark}
            for t, q, avg, last, mark in (("KXRTA-X-50", 100, 40.0, 70.0, 65.0), ("KXRTB-Y-1", -10, 90.0, None, 80.0),
                                          ("KXRTC-Z-1", 50, 99.0, 98.0, 98.0))])

    def iso(self, h):
        return datetime.fromtimestamp(self.end + h * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def get(self, path, params):
        self.calls.append((path, params["tickers"]))
        when = {"KXRTA-X-50": 30, "KXRTB-Y-1": 60, "KXRTC-Z-1": 60}
        return {"markets": [{"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "title": "T " + t,
                             "close_time": self.iso(when[t])} for t in params["tickers"].split(",")]}

    def programs(self):
        def prog(*pers):
            return {"periods": [[self.iso(a), self.iso(b), False] for a, b in pers], "reward": 10000}
        self.write("reward_programs.json", json.dumps({
            "KXRTA-X-50": prog((-24, 0), (0, 24), (24, 48), (48, 72)), "KXRTB-Y-1": prog((-24, 48)),
            "KXRTC-Z-1": prog((-24, -1)), "KXNOTOURS-1-1": prog((0, 24 * 9))}))
        F = {k: 0 for k in rv.DAY_FIELDS}
        self.archive(DAY, {t: [dict(F, rew=v)[k] for k in rv.DAY_FIELDS]
                           for t, v in (("KXRTA-X-50", 8), ("KXRTB-Y-1", 2), ("KXRTC-Z-1", 1), ("KXGONE-1-1", 4))})

    def test_settlements_programs_and_dates(self):
        self.programs()
        d1, d2 = ((DAY + timedelta(days=n)).isoformat() for n in (2, 3))
        ev = {"tests": {"tests": [{"key": "nights", "label": "Nights pilot", "until": self.end + 47 * 3600},
                                  {"key": "open", "label": "No end"}]},
              "northstar": {"rules": {"rows": [{"id": "INC-1", "title": "a rule", "next_test": d2}]}}}
        led = {"R-1": {"title": "look again", "recheck_on": d1, "status": "proposed"},
               "R-2": {"title": "done", "recheck_on": d1, "status": "rejected"}}
        with mock.patch.object(rv, "ledger_state", return_value=led):
            n7 = rv.sec_next7(DAY, ev, now=self.now, get=self.get)
        self.assertEqual((n7["from"], n7["to"]), ((DAY + timedelta(days=1)).isoformat(),
                                                  (DAY + timedelta(days=7)).isoformat()))
        s = n7["settle"]
        self.assertEqual(self.calls, [("/markets", "KXRTA-X-50,KXRTB-Y-1,KXRTC-Z-1")])
        # 100 YES at 70c; 10 NO at a mark of 80c, no last trade; 50 YES at 98c: as good as decided
        self.assertEqual([(d["day"], d["markets"], d["worth"], d["risk"]) for d in s["days"]],
                         [(d1, 1, 70.0, 70.0), (d2, 2, 51.0, 2.0)])
        p = n7["programs"]
        self.assertEqual((p["listed"], p["last_end"], p["earned"], p["earned_markets"]),
                         (3, (DAY + timedelta(days=9)).isoformat(), 15.0, 4))
        self.assertEqual([(d["day"], d["markets"], d["usd"], d["rolling"]) for d in p["days"]],
                         [(d1, 1, 2.0, 0.0), (d2, 1, 8.0, 8.0)])
        self.assertEqual([(r["day"], r["kind"], r["id"]) for r in n7["dates"]],
                         [(d1, "test", "nights"), (d1, "recheck", "R-1"), (d2, "rule", "INC-1")])
        L = []
        rv._ev_next7({"next7": n7}, L.append)
        md = "\n".join(L)
        md.encode("cp1252")
        self.assertIn("## 1d. The next 7 days", md)
        self.assertIn("$72 at risk on 3 markets", md)
        self.assertNotIn("Market dates:", md)

    def test_a_failed_read_keeps_the_last_runs_dates(self):
        # Kalshi's Thursday closure covers the 04:30 collect
        rv.sec_next7(DAY, {}, now=self.now, get=self.get)
        down = mock.Mock(side_effect=OSError("closed"))
        with mock.patch.object(rv, "ledger_state", return_value={}):
            n7 = rv.sec_next7(DAY, {}, now=self.now, get=down)
        s = n7["settle"]
        self.assertEqual((s["risk"], s["kept"], s["reads"], s["read_error"]), (72.0, 3, 1, "OSError: closed"))
        self.assertIn("unreadable", n7["programs"]["error"])        # no program list here: the rest stands
        L = []
        rv._ev_next7({"next7": n7}, L.append)
        self.assertIn("Market dates: 1 reads, the last error OSError: closed; 3 kept from the last run.", L)
        self.assertIn("3 dates from an earlier read (today's failed).", "\n".join(L))

    def test_two_failures_in_a_row_end_the_reads(self):
        down = mock.Mock(side_effect=OSError("closed"))
        recs, info = rv._next7_records([f"KXA-1-{i}" for i in range(400)], get=down)
        self.assertEqual((recs, info["reads"], down.call_count, info["kept"]), ({}, 2, 2, 0))
        self.assertFalse(os.path.exists(rv.next7_dates_path()))

    def test_collect_the_switch_and_a_missing_snapshot(self):
        with mock.patch.dict(os.environ, {"IMM_REVIEW_NEXT7": "0"}):
            self.assertNotIn("next7", rv.collect(DAY, bootstrap_days=0, only=["next7"]))
        with mock.patch("imm_quoted_windows.latest_snapshot", return_value=({}, None)):
            n7 = rv.collect(DAY, bootstrap_days=0, only=["next7"])["next7"]
        self.assertIn("no position snapshot", n7["settle"]["error"])
        self.assertEqual(n7["dates"], [])
        L = []
        rv._ev_next7({"next7": {"error": "boom"}}, L.append)
        self.assertIn("FAILED: boom", L[1])
        self.assertIn("1d. The next 7 days", [h for h, _f in rv.EV_SECTIONS])


class ExitValueTests(Base):
    """2c. The exit book priced (imm_exit_value, R-261214-09; Jack 2026-12-15: "yes"): the
    block is collected after the moat, rendered after 2b, switched off by its env, and a
    failure in it leaves the pack standing. Synthetic numbers only."""

    NOW = datetime(2026, 11, 25, 9, 30, tzinfo=timezone.utc).timestamp()

    def seed(self):
        self.jsonl("marks_2026-11-25.jsonl", [
            {"ts": "2026-11-25T09:00:00+00:00", "ticker": "KXHOUSERACE-AZ09-28-R", "series": "KXHOUSERACE",
             "event_ticker": "KXHOUSERACE-AZ09-28", "pos": -300.0, "avg_cents": 84.0, "mark_cents": 8.0,
             "last_cents": 8.0}])
        os.makedirs(os.path.dirname(rv.hourly_path(DAY.isoformat())), exist_ok=True)
        with open(rv.hourly_path(DAY.isoformat()), "w", encoding="utf-8", newline="") as fh:
            fh.write("series,hour,rew,pool,rest_h,mkt_h,hour_mult\nKXHOUSERACE,9,0,0,5000,1,1\n")
        os.makedirs(rv.MOAT_DIR, exist_ok=True)
        with open(os.path.join(rv.MOAT_DIR, "priors.json"), "w", encoding="utf-8") as fh:
            json.dump({"as_of": DAY.isoformat(), "book": {"net_per_1k": 1.0}}, fh)

    def collect(self, **env):
        with mock.patch.dict(os.environ, env), mock.patch.object(rv, "ensure_hourly", return_value={}), \
                mock.patch.object(rv.time, "time", return_value=self.NOW):
            return rv.collect(DAY, bootstrap_days=0, only=["exit_value"])

    def test_the_block_is_collected_rendered_and_written(self):
        self.seed()
        ev = self.collect()
        xv = ev["exit_value"]
        self.assertNotIn("error", xv)
        self.assertNotIn("lines", xv)                                   # the pack keeps totals and the top
        t = xv["totals"]
        self.assertEqual((t["lines"], t["close"]["lines"]), (1, 1))     # NO at 92c, modelled bid 89c, 2028
        self.assertEqual(xv["top"][0]["ticker"], "KXHOUSERACE-AZ09-28-R")
        self.assertEqual(xv["top"][0]["bid_c"], 89.0)
        p = os.path.join(self.review, DAY.isoformat(), "exit_value.json")
        with open(p, encoding="utf-8") as fh:
            self.assertEqual(len(json.load(fh)["lines"]), 1)
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 2c. The exit book priced", md)
        self.assertIn("**CLOSE: 1 lines free", md)
        self.assertIn("| 1 | KXHOUSERACE-AZ09-28-R | 300 NO | 92.0c | 89.0c [MOD] |", md)
        labels = [x[0] for x in rv.EV_SECTIONS]
        self.assertIn(("2c. Exit book priced", rv._ev_exit_value), rv.EV_SECTIONS)
        self.assertEqual(labels.index("2c. Exit book priced"), labels.index("2b. Concentration") + 1)

    def test_off_by_its_switch(self):
        self.seed()
        self.assertNotIn("exit_value", self.collect(IMM_REVIEW_EXIT_VALUE="0"))
        self.assertFalse(os.path.exists(os.path.join(self.review, DAY.isoformat(), "exit_value.json")))
        L = []
        rv._ev_exit_value({}, L.append)
        self.assertIn("IMM_REVIEW_EXIT_VALUE=0", "\n".join(L))

    def test_a_failure_leaves_the_pack_standing(self):
        self.seed()
        import imm_exit_value
        with mock.patch.object(imm_exit_value, "build", side_effect=RuntimeError("boom")):
            ev = self.collect()
        self.assertIn("RuntimeError: boom", ev["exit_value"]["error"])
        with open(os.path.join(self.review, DAY.isoformat(), "evidence.md"), encoding="utf-8") as fh:
            md = fh.read()
        self.assertIn("## 2c. The exit book priced", md)
        self.assertIn("- ERROR: RuntimeError: boom", md)
        self.assertNotIn("FAILED TO RENDER", md)
        # a render fault costs only its own section
        L = []
        with mock.patch.object(imm_exit_value, "render", side_effect=KeyError("x")):
            text, failed = rv.render_evidence_parts(ev)
        self.assertEqual([x["section"] for x in failed], ["2c. Exit book priced"])
        self.assertIn("## 2. Attribution", text)


if __name__ == "__main__":
    unittest.main()
