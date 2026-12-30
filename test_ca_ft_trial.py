"""Tests for ca_ft_trial.py, THE FOOT TRAFFIC LONGSHOT TRIAL's lister (Jack
2026-12-10: "1-2c only", to "Build it at up to 5c, $50 a market, with the $300
trial stop?").

Every path is a temp dir: the tests never touch run-logs/ or the live list.
"""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()  # before any KL import
import ca_ft_trial as F  # noqa: E402
import cheap_scan as cs  # noqa: E402
import incentive_mm as imm  # noqa: E402
import payout_floor  # noqa: E402
imm_test_sandbox.install(imm)

T = "KXMCDFT-06JAN27-T93P5"
T2 = "KXMCDFT-06JAN27-T80"


def book(yes, no):
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.4f}", f"{n:.2f}"] for p, n in yes],
                             "no_dollars": [[f"{p / 100:.4f}", f"{n:.2f}"] for p, n in no]}}


# a favourite at 97x99: 1,500 YES bid at 97c, 300 NO bid at 1c (YES ask 99c); mid 98
LONG = book([(97, 1500)], [(1, 300)])
# the same market back in the band: 60x62, mid 61
INBAND = book([(60, 1500)], [(38, 1500)])


_UNTIL = cs.zs(datetime.now(timezone.utc) + timedelta(days=30))


def args(**kw):
    # the trial's end 30 days past the real clock, never F.UNTIL: TestRun's fixture
    # programs end 2 days past the real clock, so a fixed end made both run tests
    # fail from 2 days before it (R-261213-02/03, the 12/14 clock sweep). ONE end per
    # module run (12/15): read per call, two runs a second apart had two ends, and the
    # second rewrote a list whose rungs had not moved (the file states its end)
    a = {"write": True, "until": _UNTIL, "max_usd": 50.0, "bar": 1.10}
    a.update(kw)
    return SimpleNamespace(**a)


class TestDecide(unittest.TestCase):
    NOW = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
    PR = {"pd": 24.33, "target": 1000.0, "df": 0.5,
          "start": datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc),
          "end": datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc)}

    def d(self, ob=LONG, listed=None, own=(), foreign=(), held=0.0, a=None, banked=None):
        mid = F.book_mid(ob, list(own))
        return F.decide(T, listed or {}, self.PR, ob, list(own), [], set(foreign), held, mid,
                        self.NOW, a or args(), 0.01, banked=banked)

    def test_the_band(self):
        self.assertEqual(F.book_mid(LONG, []), 98.0)
        self.assertEqual(F.book_mid(INBAND, []), 61.0)
        self.assertIsNone(F.book_mid(book([(97, 1500)], []), []))      # one side empty
        self.assertTrue(F.out_of_band(98.0))
        self.assertTrue(F.out_of_band(2.0))
        self.assertFalse(F.out_of_band(90.0))                          # the bot's 5-90 holds 90
        self.assertFalse(F.out_of_band(5.0))
        self.assertFalse(F.out_of_band(None))
        # the bot's own rung is not the book: a 2c NO bid of ours leaves the mid at 98
        self.assertEqual(F.book_mid(book([(97, 1500)], [(2, 1000), (1, 300)]), [("ask", 98, 1000.0)]), 98.0)

    def test_a_longshot_lists_at_1_2c_within_50(self):
        e, why = self.d()
        self.assertEqual(why, "LIST")
        self.assertEqual(e["side"], "no")
        self.assertIn(e["px"], (1, 2))
        self.assertIsInstance(e["px"], int)
        self.assertLessEqual(e["size"] * e["px"] / 100.0, 50.0 + 1e-9)
        self.assertEqual(e["stop"], "2026-12-13T05:00:00Z")
        self.assertEqual((e["mid"], e["event"]), (98.0, "KXMCDFT-06JAN27"))
        # ...and the bot's own loader takes it (a whole cent, $50, its category)
        self.assertIsNotNone(imm.cheap_px(e["px"]))

    def test_what_never_lists(self):
        self.assertEqual(self.d(own=[("bid", 60, 100.0)])[1], "the bot quotes it")
        self.assertEqual(self.d(foreign=[T])[1], "your orders there")
        self.assertEqual(self.d(held=-500.0)[1], "the bot holds a position there")
        self.assertEqual(self.d(ob=INBAND)[1], "in band (mid 61.0c)")
        self.assertEqual(self.d(ob=book([(97, 1500)], []))[1], "in band (a side is empty)")
        self.assertTrue(self.d(a=args(bar=1e9))[1].startswith("under bar"))
        # a $5 cap cannot hold the smallest 1-2c rung (1,000 at 1c is $10)
        self.assertEqual(self.d(a=args(max_usd=5.0))[1], "no 1-2c rung earns")

    def test_a_listed_market(self):
        e, _ = self.d()
        listed = {T: dict(e, added="first")}
        # held: kept exactly as listed, even back in band
        kept, why = self.d(ob=INBAND, listed=listed, held=-300.0)
        self.assertIs(kept, listed[T])
        self.assertTrue(why.startswith("held"))
        # unheld and back in band: off (normal quoting takes over)
        self.assertEqual(self.d(ob=INBAND, listed=listed), (None, "back in band (mid 61.0c)"))
        # unheld, the same rung: the entry as first listed (its note kept); no bar for it
        same, why = self.d(listed=listed, a=args(bar=1e9))
        self.assertEqual((same["added"], why), ("first", "kept"))
        # its own rung in the book is netted out (the bot's NO bid)
        own = [("ask", 100 - e["px"], float(e["size"]))]
        nos = {1: 300.0}
        nos[e["px"]] = nos.get(e["px"], 0.0) + e["size"]
        same, why = self.d(ob=book([(97, 1500)], sorted(nos.items())), listed=listed, own=own)
        self.assertEqual(why, "kept")
        # ...and where its rung is the whole cheap side (no mid without it), it stays
        alone = book([(97, 1500)], [(e["px"], float(e["size"]))])
        self.assertIsNone(F.book_mid(alone, own))
        same, why = self.d(ob=alone, listed=listed, own=own)
        self.assertIsNotNone(same)
        self.assertNotIn("band", why)

    def test_a_listed_rung_must_reach_the_1_dollar_minimum(self):
        # Jack 2026-12-23: "Yes", to pulling any foot traffic rung that can't reach $1
        # before its stop
        self.assertEqual(F.FLOOR_USD, imm.PAYOUT_FLOOR_DOLLARS)
        e, _ = self.d()
        listed = {T: dict(e)}
        rungs = [{"side": "no", "px": 2, "size": n, "share": 0.02, "usd_day": proj * 24 / 61, "proj": proj,
                  "risk": n * 0.02} for n, proj in ((1000, 0.55), (2500, 0.70))]       # 61 h to the stop

        def at(banked, **kw):
            with mock.patch.object(cs, "rung_cands", lambda *a, **k: [dict(c) for c in rungs]),                     mock.patch.object(cs, "pick_rung", lambda cands, max_usd: cands[0]),                     mock.patch.object(F, "FLOOR_USD", kw.pop("floor", 1.0)):
                got, why = self.d(listed=listed, banked=banked, **kw)
            return got and got["size"], why
        self.assertEqual(at(0.46)[0], 1000)                    # $0.46 + $0.55: there
        self.assertEqual(at(0.40)[0], 2500)                    # the larger rung gets there
        self.assertEqual(at(0.25), (None, "cannot reach $1 by its stop ($0.95, $0.25 of it so far)"))
        self.assertEqual(at(1.72)[0], 1000)                    # past it already: every cent more pays
        self.assertEqual(at(None)[0], 1000)                    # unknown: never dropped blind
        self.assertEqual(at(0.0, floor=0.0)[0], 1000)          # off
        # held: as listed (the trial's $300 stop counts the listed markets only)
        self.assertEqual(at(0.0, held=-300.0), (e["size"], "held: kept as listed to its stop"))

    def test_under_the_one_cent_minimum_the_rule_is_a_day_rate(self):
        # Jack 2026-12-30: "Yes", to the trial's "cannot reach $1 by its stop" rule reading the
        # switch: Kalshi pays every cent there, so a listed rung is never topped up toward a
        # dollar and leaves only when it earns under the cheap books' rate
        e, _ = self.d()
        listed = {T: dict(e)}
        rungs = [{"side": "no", "px": 2, "size": n, "share": 0.02, "usd_day": day, "proj": day * 61 / 24,
                  "risk": n * 0.02} for n, day in ((1000, 0.19), (2500, 0.30))]

        def at(banked, listed=listed, floor_rule=True):
            with mock.patch.object(cs, "rung_cands", lambda *a, **k: [dict(c) for c in rungs]), \
                    mock.patch.object(cs, "pick_rung", lambda cands, max_usd: cands[0]):
                got, why = F.decide(T, listed, self.PR, LONG, [], [], set(), 0.0, F.book_mid(LONG, []),
                                    self.NOW, args(), 0.01, banked=banked, floor_rule=floor_rule)
            return got and got["size"], why
        self.assertEqual(at(0.30)[0], 2500)                    # today: sized up to reach $1
        self.assertEqual(at(0.30, listed={}), (None, "under bar ($0.48 by its end)"))
        sw = mock.patch.object(payout_floor, "_sw", payout_floor.Switch(self.PR["start"] - timedelta(days=1)))
        sw.start()
        self.addCleanup(sw.stop)
        self.assertEqual(at(0.10)[0], 1000)                    # $0.19 a day: no top-up, it stays
        self.assertEqual(at(0.10, listed={}), (None, "under bar ($0.19 a day, under $0.20)"))
        rungs[0]["usd_day"] = 0.17
        self.assertEqual(at(0.10), (None, "earns $0.17 a day, under $0.18 (Kalshi pays from $0.01 now)"))
        self.assertEqual(at(0.10, floor_rule=False)[0], 1000)  # the longshot trial has no such rule
        rungs[0]["usd_day"] = 0.21
        self.assertEqual(at(None, listed={})[0], 1000)         # a new rung over the rate lists


class _FakeClient:
    def __init__(self, rows):
        self.rows = rows

    def get(self, path, params=None):
        assert path == "/incentive_programs", path
        return {"incentive_programs": self.rows, "next_cursor": None}


class TestTheEnd(unittest.TestCase):
    def test_the_trial_runs_to_1_31_et(self):
        # Jack 2026-12-23 "Yes", to "Should I extend the trial from 12/31 to 1/31?":
        # 1/31 24:00 ET (12/31 before, Jack 2026-12-14)
        self.assertEqual(F.UNTIL, "2027-02-01T05:00:00Z")
        # January's rungs stop a week before their month ends, inside it
        self.assertEqual(F.month_stop("KXMCDFT-05FEB27-T80"), datetime(2027, 1, 25, 5, 0, tzinfo=timezone.utc))
        self.assertEqual((imm.CA_TRIAL_MAX_USD, imm.CA_TRIAL_STOP_USD), (100.0, 300.0))

    def test_every_rung_stops_a_week_before_its_month_ends(self):
        # Jack 2026-12-23: "add a caveat to only quote 1 week before end of the month to
        # limit pickoffs"
        self.assertEqual(F.MONTH_STOP_DAYS, 7.0)
        self.assertEqual(F.month_stop(T), datetime(2026, 12, 25, 5, 0, tzinfo=timezone.utc))
        self.assertEqual(F.month_stop("KXMCDFT-06NOV26-T80"),            # 7 x 24 h before 11/1
                         datetime(2026, 10, 25, 4, 0, tzinfo=timezone.utc))
        self.assertIsNone(F.month_stop("KXMCDFT-SOON-T80"))
        with mock.patch.object(F, "MONTH_STOP_DAYS", 0.0):
            self.assertIsNone(F.month_stop(T))

    def test_the_cap_is_the_bots(self):
        seen = {}
        d = tempfile.mkdtemp(prefix="ca_trial_main_")
        self.addCleanup(shutil.rmtree, d, True)
        self.addCleanup(F.use, "ca")
        with mock.patch.object(F, "run", lambda a: seen.setdefault(a.trial, a.max_usd) and 0), \
                mock.patch.object(F, "HERE", d):
            F.main(["--trial", "ls"])
            F.use("ca")                                  # its folders, under the scratch HERE
            F.main([])
        self.assertEqual(seen, {"ca": 100.0, "ls": 50.0})

    def test_the_tasks_outlast_the_end(self):
        # register_ca_ft_trial.ps1: the lister runs to the trial's end, and the email
        # runs one morning past it (its last day's report)
        with open(os.path.join(os.path.dirname(os.path.abspath(F.__file__)), "register_ca_ft_trial.ps1"),
                  encoding="utf-8") as fh:
            ps = fh.read()
        end = datetime.fromisoformat(F.UNTIL.replace("Z", "+00:00")).astimezone(imm.ET).replace(tzinfo=None)
        lst = datetime.fromisoformat(ps.split('$listEnd = Get-Date "')[1].split('"')[0])
        mail = datetime.fromisoformat(ps.split('$mailTrigger.EndBoundary = (Get-Date "')[1].split('"')[0])
        self.assertTrue(timedelta(0) <= lst - end <= timedelta(hours=2), (lst, end))
        self.assertTrue(timedelta(hours=8) <= mail - end <= timedelta(days=1), (mail, end))


class TestScope(unittest.TestCase):
    def test_in_scope(self):
        cats = {"KXMCDFT": "foot traffic", "KXMCDFTD": "foot traffic", "KXFASTFTARRAY": "foot traffic",
                "KXMCDAPP": "app"}
        with mock.patch.object(imm, "ca_category", lambda s: cats.get(s)):
            self.assertTrue(F.in_scope("KXMCDFT-06JAN27-T93"))
            self.assertFalse(F.in_scope("KXMCDFTD-26DEC01-T5"))         # a daily
            self.assertFalse(F.in_scope("KXFASTFTARRAY-26DEC-A"))       # an array
            self.assertFalse(F.in_scope("KXMCDAPP-06JAN27-T5"))
            self.assertFalse(F.in_scope("KXOTHERFT-06JAN27-T5"))        # not Carbon Arc

    def test_the_running_period_not_the_next(self):
        now = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)

        def row(t, start, end, reward=7000000):
            return {"market_ticker": t, "incentive_type": "liquidity", "period_reward": reward,
                    "target_size_fp": "1000.00", "discount_factor_bps": 5000,
                    "start_date": start, "end_date": end}
        rows = [row(T, "2026-12-06T05:00:00Z", "2026-12-13T05:00:00Z"),
                row(T, "2026-12-13T05:00:00Z", "2026-12-20T05:00:00Z"),      # posted ahead
                row(T2, "2026-12-01T05:00:00Z", "2026-12-08T05:00:00Z"),     # over
                row("KXOTHER-27-A", "2026-12-06T05:00:00Z", "2026-12-13T05:00:00Z")]
        out = F.active_programs(_FakeClient(rows), lambda t: t.startswith("KXMCDFT"), now)
        self.assertEqual(set(out), {T})
        self.assertEqual(out[T]["end"], datetime(2026, 12, 13, 5, 0, tzinfo=timezone.utc))
        self.assertAlmostEqual(out[T]["pd"], 100.0)                        # $700 over 7 days


class TestTheDecidedGuard(unittest.TestCase):
    """THE DECIDED GUARD (THE LONGSHOT TRIAL; Jack 2026-12-14: "skipping markets already
    decided"), on Kalshi's own market record."""
    NOW = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)

    def m(self, **kw):
        base = {"ticker": "KXHEADLINE-BOS27DEC31-ZAC", "status": "active", "result": "",
                "close_time": "2027-12-31T04:59:00Z", "previous_yes_bid_dollars": "0.0100",
                "previous_yes_ask_dollars": "0.0200", "last_price_dollars": "0.0100",
                "previous_price_dollars": "0.0100", "volume_24h_fp": "0.00"}
        base.update(kw)
        return base

    def test_what_reads_decided(self):
        w = F.decided_why
        self.assertEqual(w(self.m(), self.NOW, 1.5), "")
        self.assertEqual(w({}, self.NOW), "")
        self.assertEqual(w(self.m(result="no"), self.NOW, 1.5), "result no")
        self.assertEqual(w(self.m(close_time="2026-12-20T04:59:00Z"), self.NOW, 1.5), "closes in 5.1 days")
        left = self.m(previous_yes_bid_dollars="0.1200", previous_yes_ask_dollars="0.1300")
        self.assertEqual(w(left, self.NOW, 1.5), "left the band: its mid 24 h ago was 12.5c")
        self.assertEqual(w(left, self.NOW, None), "left the band: its mid 24 h ago was 12.5c")  # one-sided now
        self.assertEqual(w(left, self.NOW, 14.0), "")          # in the band now too: the lister's "in band"
        self.assertEqual(w(self.m(previous_yes_bid_dollars="0.0000", previous_yes_ask_dollars="0.1300"),
                           self.NOW, 1.5), "")                  # a side empty 24 h ago: no read
        moved = self.m(last_price_dollars="0.0200", previous_price_dollars="0.0800", volume_24h_fp="3000.00")
        self.assertEqual(w(moved, self.NOW, 1.5), "moved -6c in 24 h")
        moved["volume_24h_fp"] = "0.00"                          # no trade in 24 h: a stale last price
        self.assertEqual(w(moved, self.NOW, 1.5), "")

    def test_decide_drops_a_decided_market_held_or_not(self):
        pr = TestDecide.PR
        mid = F.book_mid(LONG, [])
        listed = {T: {"side": "no", "px": 2, "size": 1000, "stop": "2026-12-13T05:00:00Z"}}
        done = self.m(result="yes")
        for held in (0.0, -1000.0):
            e, why = F.decide(T, listed, pr, LONG, [], [], set(), held, mid, TestDecide.NOW,
                              args(decided=True), 0.01, market=done)
            self.assertEqual((e, why), (None, "decided (result yes)"), held)
        # the foot traffic trial (no guard): held, it stays as listed
        e, why = F.decide(T, listed, pr, LONG, [], [], set(), -1000.0, mid, TestDecide.NOW, args(), 0.01,
                          market=done)
        self.assertEqual(why, "held: kept as listed to its stop")
        # undecided: it lists as before
        e, why = F.decide(T, {}, pr, LONG, [], [], set(), 0.0, mid, TestDecide.NOW, args(decided=True), 0.01,
                          market=self.m())
        self.assertEqual(why, "LIST")


class TestTheLongshotTrial(unittest.TestCase):
    """THE LONGSHOT TRIAL's lister: its scope, its list, its log folder, its end and its task."""

    def test_its_profile_and_scope(self):
        try:
            p = F.use("ls")
            self.assertTrue(F.OUT_DIR.endswith(os.path.join("run-logs", "ls-trial")))
            self.assertEqual(F.HISTORY, os.path.join(F.OUT_DIR, "list_history.jsonl"))
            self.assertEqual(F.LOCK, os.path.join(F.OUT_DIR, "lister.lock"))
            self.assertEqual(p["path"](), imm.ls_trial_path())
            self.assertTrue(p["decided"])
        finally:
            F.use("ca")
        self.assertTrue(F.OUT_DIR.endswith(os.path.join("run-logs", "ca-ft-trial")))
        self.assertFalse(F.PROFILES["ca"]["decided"])
        self.assertTrue(F.ls_in_scope("KXTRUMPADMINLEAVE-26DEC31-DCOL"))
        self.assertTrue(F.ls_in_scope("KXHEADLINE-BOS27DEC31-ZAC"))
        self.assertFalse(F.ls_in_scope(T))

    def test_the_other_carbon_arc_markets(self):
        # Jack 2026-12-15: "For other carbon arc longshots can rest all day": the longshot
        # trial's scope (the bot's) takes every Carbon Arc market the foot traffic trial's doesn't
        cats = {"KXMCDFT": "foot traffic", "KXMCDFTD": "foot traffic", "KXDGCC": "credit card",
                "KXSODAARRAY": "point of sale", "KXAMUSEMENTADS": "advertising"}
        with mock.patch.object(imm, "ca_category", lambda s: cats.get(s)), \
                mock.patch.object(imm, "carbon_arc_settled", lambda s: s in cats):
            for t in ("KXDGCC-05JAN27B-T81", "KXSODAARRAY-10JAN27-T96", "KXAMUSEMENTADS-10JAN27-T161",
                      "KXMCDFTD-26DEC20-T5"):
                self.assertTrue(F.ls_in_scope(t), t)
                self.assertFalse(F.in_scope(t), t)
            self.assertTrue(F.in_scope("KXMCDFT-06JAN27-T93"))
            self.assertFalse(F.ls_in_scope("KXMCDFT-06JAN27-T93"))     # the foot traffic trial's
            self.assertFalse(F.ls_in_scope("KXOTHERCC-05JAN27B-T5"))   # not Carbon Arc
            with mock.patch.object(imm, "LS_TRIAL_CA", False):
                self.assertFalse(F.ls_in_scope("KXDGCC-05JAN27B-T81"))
                self.assertTrue(F.ls_in_scope("KXHEADLINE-BOS27DEC31-ZAC"))

    def test_its_end_and_its_task(self):
        self.assertEqual(F.LS_UNTIL, "2027-01-01T05:00:00Z")
        here = os.path.dirname(os.path.abspath(F.__file__))
        with open(os.path.join(here, "register_ls_trial.ps1"), encoding="utf-8") as fh:
            ps = fh.read()
        end = datetime.fromisoformat(F.LS_UNTIL.replace("Z", "+00:00")).astimezone(imm.ET).replace(tzinfo=None)
        lst = datetime.fromisoformat(ps.split('$listEnd = Get-Date "')[1].split('"')[0])
        self.assertTrue(timedelta(0) <= lst - end <= timedelta(hours=2), (lst, end))
        self.assertIn('-TaskName "KL ls-trial"', ps)
        self.assertIn("run_ls_trial_hidden.vbs", ps)
        with open(os.path.join(here, "run_ls_trial_hidden.vbs"), encoding="utf-8") as fh:
            vbs = fh.read()
        self.assertIn('ca_ft_trial.py"""" --trial ls --write', vbs)
        self.assertIn(r"run-logs\ls-trial\lister-task.log", vbs)

    def test_main_runs_it_to_its_own_end_and_cap(self):
        d = tempfile.mkdtemp(prefix="ls_trial_main_")
        seen = {}
        try:
            with mock.patch.object(F, "HERE", d), \
                    mock.patch.object(F, "run", lambda a: seen.setdefault("a", a) and 0):
                F.main(["--trial", "ls", "--max-usd", "200"])
                lock = F.LOCK
        finally:
            F.use("ca")
            shutil.rmtree(d, ignore_errors=True)
        a = seen["a"]
        self.assertEqual((a.trial, a.until, a.decided, a.max_usd),
                         ("ls", F.LS_UNTIL, True, imm.LS_TRIAL_MAX_USD))
        self.assertTrue(lock.startswith(d))
        self.assertFalse(os.path.exists(lock))


class TestReadBooks(unittest.TestCase):
    """read_books: Kalshi's batch read, 100 books a call; what it leaves out, or a failed
    call, read one at a time (12/15: single reads took the run to 20 min)."""

    def test_batches_then_single_reads_for_the_rest(self):
        calls, singles = [], []

        class C:
            markets_url = "/markets"

            def get(self, path, params):
                calls.append((path, list(params["tickers"])))
                return {"orderbooks": [{"ticker": t, "orderbook_fp": {"yes_dollars": [["0.01", "5"]]}}
                                       for t in params["tickers"] if t != "B"]}

        def single(t):
            singles.append(t)
            return t, {"orderbook_fp": {"single": t}}
        tick = [f"T{i}" for i in range(150)] + ["B"]
        out = F.read_books(C(), tick, single)
        self.assertEqual([(p, len(ts)) for p, ts in calls], [("/markets/orderbooks", 100),
                                                             ("/markets/orderbooks", 51)])
        self.assertEqual(singles, ["B"])                      # the one the batch left out
        self.assertEqual(set(out), set(tick))
        self.assertEqual(out["T0"], {"orderbook_fp": {"yes_dollars": [["0.01", "5"]]}})
        self.assertEqual(out["B"], {"orderbook_fp": {"single": "B"}})

        # a failed batch call: its books read one at a time, and it says so
        class Bad:
            def get(self, path, params):
                raise RuntimeError("503")
        singles.clear()
        lines = []
        with mock.patch.object(F, "log", lines.append):
            out = F.read_books(Bad(), ["X", "Y"], single)
        self.assertEqual((sorted(singles), sorted(out)), (["X", "Y"], ["X", "Y"]))
        self.assertTrue(any("batch book read failed" in x and "2 single read(s)" in x for x in lines), lines)
        # IMM_TRIAL_BATCH_BOOKS=0: single reads only
        singles.clear()
        calls.clear()
        with mock.patch.object(F, "BATCH_BOOKS", False):
            F.read_books(C(), ["X"], single)
        self.assertEqual((calls, singles), ([], ["X"]))


class TestRun(unittest.TestCase):
    """run(): the whole pass against stubbed reads, writing to a temp dir."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ca_ft_trial_test_")
        self.path = os.path.join(self.dir, "ca_cheap_trial.json")
        self.books = {T: LONG, T2: INBAND}
        self.now = datetime.now(timezone.utc)
        end = self.now + timedelta(days=2)
        self.progs = {t: {"pd": 24.33, "target": 1000.0, "df": 0.5,
                          "start": self.now - timedelta(days=4), "end": end} for t in (T, T2)}
        self.own = {}
        self.stops = {}
        self.banked = {}
        self.held = {"KXSOMEWHERE-27-A": (10.0, 50.0)}

        def rd(path, params=None):
            if path == "/markets":
                return {"markets": [{"ticker": t, "status": "active"}
                                    for t in params["tickers"].split(",")]}
            return self.books.get(path.split("/")[2])
        self.patches = [
            mock.patch.object(F, "OUT_DIR", self.dir),
            mock.patch.object(F, "LOCK", os.path.join(self.dir, "lister.lock")),
            mock.patch.object(F, "HISTORY", os.path.join(self.dir, "list_history.jsonl")),
            mock.patch.object(imm, "ca_trial_path", lambda: self.path),
            mock.patch.object(imm, "_fair_reader_client", lambda: object()),
            mock.patch.object(F, "active_programs", lambda c, keep, now: dict(self.progs)),
            mock.patch.object(cs, "own_orders", lambda c: (dict(self.own), {}, set())),
            mock.patch.object(cs, "held_positions", lambda path=None: dict(self.held)),
            mock.patch.object(cs, "period_banked", lambda path=None: dict(self.banked)),
            mock.patch.object(cs, "rd", rd),
            mock.patch.object(F.time, "sleep", lambda s: None),
            mock.patch.object(F, "month_stop", lambda t: self.stops.get(t)),
            mock.patch.object(imm.IncentiveMarketMaker, "_blocked", staticmethod(lambda t: False)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def listed(self):
        with open(self.path, encoding="utf-8") as fh:
            return json.load(fh)["markets"]

    def history(self):
        if not os.path.exists(F.HISTORY):
            return []
        with open(F.HISTORY, encoding="utf-8") as fh:
            return [json.loads(x) for x in fh if x.strip()]

    def test_writes_keeps_and_drops(self):
        self.assertEqual(F.run(args()), 0)
        L = self.listed()
        self.assertEqual(sorted(L), [T])                   # T2 sits in band
        self.assertEqual(len(self.history()), 1)
        self.assertEqual(sorted(self.history()[0]["markets"][T]), ["px", "side", "size", "stop"])
        # the same books: nothing written
        mt = os.path.getmtime(self.path)
        self.assertEqual(F.run(args()), 0)
        self.assertEqual((os.path.getmtime(self.path), len(self.history())), (mt, 1))
        # a failed book read keeps it as it is
        self.books[T] = None
        self.assertEqual(F.run(args()), 0)
        self.assertEqual(sorted(self.listed()), [T])
        # back in band, unheld: off
        self.books[T] = INBAND
        self.assertEqual(F.run(args()), 0)
        self.assertEqual(self.listed(), {})
        self.assertEqual(len(self.history()), 2)

    def test_the_month_end_stop(self):
        F.run(args())
        self.assertEqual(self.listed()[T]["stop"], cs.zs(self.progs[T]["end"]))
        # a stop before the program end: the list says so, held or not
        self.stops[T] = self.now + timedelta(days=1)
        F.run(args())
        self.assertEqual(self.listed()[T]["stop"], cs.zs(self.stops[T]))
        self.held[T] = (-1000.0, 98.0)
        self.stops[T] = self.now + timedelta(hours=12)
        F.run(args())
        self.assertEqual(self.listed()[T]["stop"], cs.zs(self.stops[T]))
        # a later one never lengthens a held rung
        self.stops[T] = self.now + timedelta(days=9)
        F.run(args())
        self.assertEqual(self.listed()[T]["stop"], cs.zs(self.now + timedelta(hours=12)))
        # past it: off, held or not (the position rides to settlement), and nothing new lists
        self.stops[T] = self.now - timedelta(minutes=1)
        F.run(args())
        self.assertEqual(self.listed(), {})
        self.held.pop(T)
        F.run(args())
        self.assertEqual(self.listed(), {})

    def test_a_rung_short_of_the_1_dollar_minimum_leaves(self):
        F.run(args())
        self.assertEqual(sorted(self.listed()), [T])
        start = self.progs[T]["start"]
        self.stops[T] = self.now + timedelta(minutes=3)            # no time left to earn
        self.banked[T] = (start - timedelta(days=7), 0.2)          # last period's $: unknown, kept
        F.run(args())
        self.assertEqual(sorted(self.listed()), [T])
        self.banked[T] = (start, 1.5)                              # the $1 is made: it stays
        F.run(args())
        self.assertEqual(sorted(self.listed()), [T])
        self.banked[T] = (start, 0.2)
        F.run(args())
        self.assertEqual(self.listed(), {})
        with open(os.path.join(self.dir, "lister.log"), encoding="utf-8") as fh:
            self.assertIn("cannot reach $1 by its stop", fh.read())

    def test_held_stays_and_the_trial_ends(self):
        F.run(args())
        self.held[T] = (-1000.0, 98.0)
        self.books[T] = INBAND
        F.run(args())
        self.assertEqual(sorted(self.listed()), [T])       # held: kept to its stop
        # a program read that fails: nothing written
        with mock.patch.object(F, "active_programs", mock.Mock(side_effect=RuntimeError("503"))):
            self.assertEqual(F.run(args()), 1)
        self.assertEqual(sorted(self.listed()), [T])
        # positions unread (no imm_state.json): nothing written while something is listed
        self.held.clear()
        self.assertEqual(F.run(args()), 1)
        self.assertEqual(sorted(self.listed()), [T])
        # past --until: empty, whatever is held
        self.held[T] = (-1000.0, 98.0)
        past = (self.now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(F.run(args(until=past)), 0)
        self.assertEqual(self.listed(), {})

    def test_a_program_past_the_trial_is_not_listed(self):
        # T's program ends 2 days out; a trial ending in 1 day lists nothing
        F.run(args(until=cs.zs(self.now + timedelta(days=1))))
        self.assertEqual(self.listed(), {})

    def test_a_new_end_is_written_with_no_rung_moved(self):
        # the trial moved its end (12/16 -> 12/31, Jack 2026-12-14): the file states the
        # new end at the next run even though no rung changed (the trial email reads it)
        a = args()
        F.run(a)
        mt = os.path.getmtime(self.path)
        F.run(a)
        self.assertEqual(os.path.getmtime(self.path), mt)          # same end, same rungs: left as is
        later = cs.zs(self.now + timedelta(days=40))
        self.assertEqual(F.run(args(until=later)), 0)
        with open(self.path, encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual((doc["stop"], sorted(doc["markets"])), (later, [T]))
        self.assertIn(f"until {later}", doc["last_write"])

    def test_the_longshot_trial_writes_its_own_list_and_skips_decided(self):
        def rd(path, params=None):
            if path == "/markets":
                return {"markets": [dict({"ticker": t, "status": "active"},
                                         **({"result": "no"} if t == T2 else {}))
                                    for t in params["tickers"].split(",")]}
            return self.books.get(path.split("/")[2])
        self.books[T2] = LONG
        other = os.path.join(self.dir, "not_this_one.json")
        with mock.patch.object(cs, "rd", rd), mock.patch.object(imm, "ls_trial_path", lambda: self.path), \
                mock.patch.object(imm, "ca_trial_path", lambda: other):
            self.assertEqual(F.run(args(trial="ls", decided=True)), 0)
        self.assertEqual(sorted(self.listed()), [T])                 # T2 carries a result
        self.assertFalse(os.path.exists(other))
        with open(os.path.join(self.dir, "lister.log"), encoding="utf-8") as fh:
            log = fh.read()
        self.assertIn("ca_ft_trial --trial ls: 1 listed", log)
        self.assertIn("'decided': 1", log)
        # THE $1 MINIMUM is the foot traffic trial's alone: minutes from its stop, still listed
        self.banked[T] = (self.progs[T]["start"], 0.0)
        self.progs[T]["end"] = self.now + timedelta(minutes=3)
        with mock.patch.object(cs, "rd", rd), mock.patch.object(imm, "ls_trial_path", lambda: self.path):
            self.assertEqual(F.run(args(trial="ls", decided=True)), 0)
        self.assertEqual(sorted(self.listed()), [T])

    def test_dry_writes_nothing(self):
        self.assertEqual(F.run(args(write=False)), 0)
        self.assertFalse(os.path.exists(self.path))

    def test_max_usd_capped_at_the_bots(self):
        seen = {}
        with mock.patch.object(F, "run", lambda a: seen.setdefault("a", a) and 0):
            F.main(["--max-usd", "200"])
        self.assertEqual(seen["a"].max_usd, imm.CA_TRIAL_MAX_USD)
        self.assertFalse(os.path.exists(F.LOCK))


if __name__ == "__main__":
    unittest.main()
