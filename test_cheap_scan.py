"""Tests for cheap_scan.py's new-series check (Jack 2026-11-08: "Add it" -- the
daily email flags new far-dated program series for him to approve).

Every path is a temp dir: the tests never touch run-logs/ or the live list.
Run with IMM_STATUS_DIR pointed at a scratch dir, like the other IMM tests.
"""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import cheap_scan as cs
import incentive_mm as imm
import payout_floor
imm_test_sandbox.install(imm)


class _TempPaths(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="cheapscan_test_")
        self.list_path = os.path.join(self.dir, "cheap_side_books.json")
        self.patches = [
            mock.patch.object(cs, "OUT_DIR", self.dir),
            mock.patch.object(cs, "LOCK", os.path.join(self.dir, "scan.lock")),
            mock.patch.object(cs, "SERIES_FILE", os.path.join(self.dir, "series.json")),
            mock.patch.object(cs, "DISCOVER_OUT", os.path.join(self.dir, "discover.json")),
            mock.patch.object(cs, "DISCOVER_LOCK", os.path.join(self.dir, "discover.lock")),
            mock.patch.object(imm, "cheap_path", lambda: self.list_path),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


class TestSeriesScope(_TempPaths):
    def test_pat_match(self):
        self.assertEqual(cs.pat_match("KXGRAMMYNOMAOTY", cs.REJECTED_1108), "KXGRAMMYNOM*")
        self.assertEqual(cs.pat_match("KXBOND", cs.REJECTED_1108), "KXBOND")
        self.assertIsNone(cs.pat_match("KXBONDYIELD", cs.REJECTED_1108))   # exact, not a prefix
        self.assertIsNone(cs.pat_match("KXSTATE51", cs.REJECTED_1108))
        self.assertEqual(cs.pat_match("KXPNP", cs.REJECTED_1108), "KXPNP")   # "can be settled tomororw"

    def test_scope_prefixes_approvals_rejections(self):
        st = {"approved": {"KXFOO": {}}, "rejected": {"KXMOONMAN": {}}, "seen": {}}
        prefixes, approved, keep = cs.scope("KXSTATE51,KXMOONMAN", st)
        self.assertEqual(prefixes, ("KXSTATE51", "KXMOONMAN"))
        self.assertTrue(keep("KXSTATE51-29-CA"))
        self.assertTrue(keep("KXFOO-27-A"))
        self.assertFalse(keep("KXFOOBAR-27-A"))        # an approval names a series exactly
        self.assertFalse(keep("KXMOONMAN-31-E"))       # rejected, though a --series prefix starts it
        self.assertFalse(keep("KXBOND-30-TH"))

    def test_the_default_series_is_the_scheduled_list(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(cs.__file__)),
                               "run_cheap_scan_hidden.vbs"), encoding="utf-8") as fh:
            self.assertIn("--series " + cs.TRULY_FAR + " ", fh.read())

    def test_state_missing_corrupt_strict(self):
        st, ok = cs.load_series_state()
        self.assertTrue(ok)
        self.assertEqual(st, {"approved": {}, "rejected": {}, "seen": {}})
        with open(cs.SERIES_FILE, "w") as fh:
            fh.write("{not json")
        st, ok = cs.load_series_state()
        self.assertFalse(ok)
        self.assertEqual(st["approved"], {})
        with self.assertRaises(ValueError):
            cs.load_series_state(strict=True)


class TestDecide(_TempPaths):
    def _args(self, **kw):
        a = dict(series=cs.TRULY_FAR, approve=None, reject=None, why="", write=False, cap_usd=None, market_usd=None)
        a.update(kw)
        return SimpleNamespace(**a)

    def test_approve_then_reject_delists(self):
        self.assertEqual(cs.decide(self._args(approve="kxfoo")), 0)
        st, _ = cs.load_series_state(strict=True)
        self.assertIn("KXFOO", st["approved"])
        with open(self.list_path, "w", encoding="utf-8") as fh:
            json.dump({"markets": {
                "KXFOO-27-A": {"side": "yes", "px": 1, "size": 5000, "stop": "2026-11-15T05:00:00Z"},
                "KXSTATE51-29-CA": {"side": "yes", "px": 1, "size": 5000, "stop": "2026-11-13T05:00:00Z"}}}, fh)
        self.assertEqual(cs.decide(self._args(reject="KXFOO", why="lands in March")), 0)
        st, _ = cs.load_series_state(strict=True)
        self.assertNotIn("KXFOO", st["approved"])
        self.assertEqual(st["rejected"]["KXFOO"]["why"], "lands in March")
        with open(self.list_path, encoding="utf-8") as fh:
            self.assertEqual(sorted((json.load(fh))["markets"]), ["KXSTATE51-29-CA"])
        with open(os.path.join(self.dir, "list_history.jsonl"), encoding="utf-8") as fh:
            hist = [json.loads(x) for x in fh]
        self.assertEqual(sorted(hist[-1]["markets"]), ["KXSTATE51-29-CA"])   # the email's span closes

    def test_an_approval_carries_its_dollar_cap(self):
        self.assertEqual(cs.decide(self._args(approve="KXFOO", why="Jack", cap_usd=630.0)), 0)
        st, _ = cs.load_series_state(strict=True)
        self.assertEqual(st["approved"]["KXFOO"]["cap_usd"], 630.0)
        self.assertEqual(cs.decide(self._args(approve="KXFOO")), 0)          # again without: lifted
        st, _ = cs.load_series_state(strict=True)
        self.assertNotIn("cap_usd", st["approved"]["KXFOO"])
        self.assertEqual(cs.decide(self._args(approve="KXFOO", cap_usd=0.0)), 1)
        self.assertEqual(cs.decide(self._args(reject="KXFOO", cap_usd=5.0)), 1)

    def test_an_approval_carries_its_dollars_a_market(self):
        self.assertEqual(cs.decide(self._args(approve="KXFOO,KXBAR", why="Jack", market_usd=200.0)), 0)
        st, _ = cs.load_series_state(strict=True)
        for s in ("KXFOO", "KXBAR"):
            self.assertEqual(st["approved"][s]["market_usd"], 200.0)
            self.assertEqual(st["approved"][s]["market_from"], st["approved"][s]["at"])
        self.assertEqual(cs.decide(self._args(approve="KXFOO")), 0)          # again without: back to --max-usd
        st, _ = cs.load_series_state(strict=True)
        self.assertNotIn("market_usd", st["approved"]["KXFOO"])
        self.assertIn("market_usd", st["approved"]["KXBAR"])
        for bad in (0.0, imm.CHEAP_MAX_USD + 1):                             # the bot would refuse the rung
            self.assertEqual(cs.decide(self._args(approve="KXFOO", market_usd=bad)), 1)
        self.assertEqual(cs.decide(self._args(reject="KXFOO", market_usd=200.0)), 1)

    def test_the_series_cap_keeps_the_best_rungs_that_fit(self):
        """Jack 2026-12-23 approved KXFRPRES1RDEPT1ST at $630; the scan then read $1,443."""
        def row(t, risk, usd_day, same=False, verdict="LIST"):
            return {"ticker": t, "verdict": verdict, "same_period": same,
                    "pick": {"risk": risk, "usd_day": usd_day} if verdict == "LIST" else None}
        rows = [row("KXFOO-27-A", 75, 1.0), row("KXFOO-27-B", 40, 5.0), row("KXFOO-27-C", 75, 0.5, same=True),
                row("KXFOO-27-D", 30, 0.3), row("KXFOO-27-E", 0, 0, verdict="none"),
                row("KXFOOBAR-27-A", 500, 1.0), row("KXBAR-27-A", 500, 1.0)]
        st = {"approved": {"KXFOO": {"cap_usd": 150.0}, "KXBAR": {"at": "x"}}}
        self.assertEqual(cs.cap_series(rows, st), 1)
        # C is listed already, B pays the most a $, A does not fit, D still does
        self.assertEqual([r["ticker"] for r in rows if r["verdict"] == "LIST"],
                         ["KXFOO-27-B", "KXFOO-27-C", "KXFOO-27-D", "KXFOOBAR-27-A", "KXBAR-27-A"])
        self.assertEqual(rows[0]["verdict"], "over the series cap")
        self.assertEqual(cs.cap_series(rows, {"approved": {}}), 0)

    def test_a_corrupt_state_is_not_overwritten(self):
        with open(cs.SERIES_FILE, "w") as fh:
            fh.write("{not json")
        self.assertEqual(cs.decide(self._args(approve="KXFOO")), 1)
        with open(cs.SERIES_FILE) as fh:
            self.assertEqual(fh.read(), "{not json")


def _book(yes, no):
    """A /markets/{t}/orderbook reply: yes / no bid levels as (cents, size)."""
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.2f}", f"{n:.2f}"] for p, n in yes],
                             "no_dollars": [[f"{p / 100:.2f}", f"{n:.2f}"] for p, n in no]}}


class TestDiscover(_TempPaths):
    def _args(self, **kw):
        a = dict(series="KXSTATE51", min_days=182.0, max_usd=50.0, bar=1.10)
        a.update(kw)
        return SimpleNamespace(**a)

    def test_discover_writes_the_series_that_would_list(self):
        now = datetime.now(timezone.utc)
        end = now + timedelta(days=4)
        far = (now + timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
        near = (now + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        pr = {"pd": 20.0, "start": now - timedelta(days=3), "end": end, "target": 1000.0, "df": 0.5}
        progs = {t: dict(pr) for t in ("KXSTATE51-29-CA", "KXGRAMMYNOMAOTY-69-X", "KXNEWFAR-28-A",
                                       "KXNEWFAR-28-B", "KXNEWFAR-28-C", "KXNEARDATE-26-A",
                                       "KXMIDBOOK-28-A")}

        def mkt(t, exp, yb, ya):
            return {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "status": "active",
                    "expected_expiration_time": exp, "close_time": exp, "yes_bid_dollars": yb,
                    "yes_ask_dollars": ya, "yes_sub_title": t[-1], "title": f"Will {t[-1]} happen?"}
        markets = {"KXNEWFAR-28-A": mkt("KXNEWFAR-28-A", far, "0.01", "0.03"),
                   "KXNEWFAR-28-B": mkt("KXNEWFAR-28-B", far, "0.01", "0.03"),
                   "KXNEWFAR-28-C": mkt("KXNEWFAR-28-C", far, "0.01", "0.03"),
                   "KXNEARDATE-26-A": mkt("KXNEARDATE-26-A", near, "0.01", "0.03"),
                   "KXMIDBOOK-28-A": mkt("KXMIDBOOK-28-A", far, "0.40", "0.45")}
        # an empty YES side, 5,000 NO bids at 97c (a YES ask at 3c): a lone 1c YES bid holds the side
        books = {t: _book([], [(97, 5000)]) for t in markets}
        read = []

        def rd(path, params=None):
            read.append(path)
            if path == "/markets":
                return {"markets": [markets[t] for t in params["tickers"].split(",") if t in markets]}
            if path.endswith("/orderbook"):
                return books.get(path.split("/")[2])
            if path.startswith("/series/"):
                return {"series": {"title": "New far thing", "category": "Politics"}}
            return None
        asked = []

        def claude(prompt):
            asked.append(prompt)
            return '{"KXNEWFAR": {"timing": "scheduled", "why": "decided by the 2028 vote"}}', 0.03, ""
        with mock.patch.object(cs, "programs", lambda client, keep, now: progs), \
                mock.patch.object(cs, "rd", rd), \
                mock.patch.object(cs, "own_orders", lambda client: ({}, {}, {"KXNEWFAR-28-C"})), \
                mock.patch.object(imm, "_fair_reader_client", lambda: None), \
                mock.patch.object(imm.IncentiveMarketMaker, "_blocked", staticmethod(lambda t: False)), \
                mock.patch.object(cs, "run_claude", claude), \
                mock.patch.object(cs.time, "sleep", lambda s: None):
            self.assertEqual(cs.discover(self._args()), 0)
        self.assertEqual(len(asked), 1)
        self.assertIn('"series": "KXNEWFAR"', asked[0])
        self.assertIn("Will A happen?", asked[0])                # the market titles go in
        with open(cs.DISCOVER_OUT, encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual(d["outside"], 5)                       # KXSTATE51 in scope, the Grammy noms rejected
        self.assertEqual(d["rejected_markets"], 1)
        self.assertEqual(d["far_near_best"], 3)                 # 30 days out, and a 40x45 book, never read
        self.assertNotIn("/markets/KXMIDBOOK-28-A/orderbook", read)
        self.assertEqual([c["series"] for c in d["candidates"]], ["KXNEWFAR"])
        c = d["candidates"][0]
        self.assertTrue(c["new"])
        self.assertEqual(c["n_list"], 2)
        self.assertEqual(c["yours"], 1)                         # your orders on C: the standoff
        self.assertEqual(c["category"], "Politics")
        self.assertEqual(c["top"][0]["side"], "yes")
        self.assertEqual((c["timing"], c["timing_why"]), ("scheduled", "decided by the 2028 vote"))
        st, _ = cs.load_series_state(strict=True)
        self.assertIn("KXNEWFAR", st["seen"])
        self.assertEqual(st["seen"]["KXNEWFAR"]["timing"]["label"], "scheduled")

        # one email shows it, then it waits; the timing call is reused, not re-asked
        cs.mark_emailed(["KXNEWFAR"], "2026-11-09")
        with mock.patch.object(cs, "programs", lambda client, keep, now: progs), \
                mock.patch.object(cs, "rd", rd), \
                mock.patch.object(cs, "own_orders", lambda client: ({}, {}, set())), \
                mock.patch.object(imm, "_fair_reader_client", lambda: None), \
                mock.patch.object(imm.IncentiveMarketMaker, "_blocked", staticmethod(lambda t: False)), \
                mock.patch.object(cs, "run_claude", claude), \
                mock.patch.object(cs.time, "sleep", lambda s: None):
            cs.discover(self._args())
        with open(cs.DISCOVER_OUT, encoding="utf-8") as fh:
            c = json.load(fh)["candidates"][0]
        self.assertFalse(c["new"])
        self.assertEqual(c["n_list"], 3)
        self.assertEqual(len(asked), 1)
        self.assertEqual(c["timing"], "scheduled")


    def test_every_book_read_is_kept_with_why_it_is_out(self):
        """R-261230-12: 193 books read, 9 named, and nothing said about the other 184."""
        now = datetime.now(timezone.utc)
        far = (now + timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
        near = (now + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")

        def prog(pd, hrs_left=96.0, days=5.0):
            end = now + timedelta(hours=hrs_left)
            return {"pd": pd, "start": end - timedelta(days=days), "end": end, "target": 1000.0, "df": 0.5}
        lone = _book([], [(97, 5000)])                 # an empty YES side: a 1c bid holds it
        spec = {"KXF-28-LISTS": (prog(20.0), lone, "0.01"),
                "KXF-28-LATE": (prog(4.0, hrs_left=6.0), lone, "0.01"),        # $2/day, 6 hours left
                "KXF-28-POOR": (prog(0.2), lone, "0.01"),                      # $0.10/day for a whole period
                "KXF-28-MINE": (prog(20.0), lone, "0.01"),
                "KXF-28-FULL": (prog(20.0), _book([(9, 900000)], [(90, 900000)]), "0.09"),
                "KXF-28-SHORT": (prog(20.0), _book([], [(97, 100)]), "0.01"),  # 100 NO against a 1,000 target
                "KXF-28-DEAD": (prog(20.0), None, "0.01"),
                "KXF-26-NEAR": (prog(20.0), lone, "0.01"),
                "KXF-28-MID": (prog(20.0), lone, "0.40")}
        markets = {t: {"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "status": "active",
                       "expected_expiration_time": near if "NEAR" in t else far,
                       "close_time": near if "NEAR" in t else far, "yes_bid_dollars": yb,
                       "yes_ask_dollars": "0.45" if yb == "0.40" else "0.10", "yes_sub_title": t[-4:], "title": t}
                   for t, (_p, _b, yb) in spec.items()}

        def rd(path, params=None):
            if path == "/markets":
                return {"markets": [markets[t] for t in params["tickers"].split(",") if t in markets]}
            if path.endswith("/orderbook"):
                return spec[path.split("/")[2]][1]
            return None
        with mock.patch.object(cs, "programs", lambda client, keep, now: {t: p for t, (p, _b, _y) in spec.items()}), \
                mock.patch.object(cs, "rd", rd), \
                mock.patch.object(cs, "own_orders", lambda client: ({}, {}, {"KXF-28-MINE"})), \
                mock.patch.object(cs, "day_rate", lambda pr, now=None: None), \
                mock.patch.object(imm, "_fair_reader_client", lambda: None), \
                mock.patch.object(imm.IncentiveMarketMaker, "_blocked", staticmethod(lambda t: False)), \
                mock.patch.object(cs, "run_claude", lambda prompt: ("{}", 0.0, "")), \
                mock.patch.object(cs.time, "sleep", lambda s: None):
            self.assertEqual(cs.discover(self._args()), 0)
        with open(cs.DISCOVER_OUT, encoding="utf-8") as fh:
            d = json.load(fh)
        got = {r["ticker"][7:]: r for r in d["scored"]}
        self.assertEqual({k: r["outcome"] for k, r in got.items()},
                         {"LISTS": "lists", "LATE": "under the bar", "POOR": "under the bar",
                          "MINE": "your orders there", "FULL": "side full", "SHORT": "other side short",
                          "DEAD": "book unread"})
        self.assertEqual(len(d["scored"]), d["far_near_best"])                  # one outcome a book, none dropped
        self.assertEqual((d["books"], len(d["candidates"])), (6, 1))
        self.assertEqual(d["scored"][0]["ticker"], "KXF-28-LISTS")              # in OUTCOMES' order
        self.assertEqual(d["not_read"], {"not active or blocked": 0, "under the days bar": 1, "no side near 0": 1,
                                         "past the read cap": 0})
        # a late rung is not a poor one: the same $/day over the whole period clears the bar
        self.assertLess(got["LATE"]["proj"], 1.10)
        self.assertGreater(got["LATE"]["proj_full"], 1.10)
        self.assertLess(got["POOR"]["proj_full"], 1.10)
        # the nearest miss and the bot's own words for it
        self.assertIn("the other side is under target", got["SHORT"]["why"])
        self.assertGreater(got["SHORT"]["share"], 0.9)
        self.assertTrue(got["FULL"]["why"].startswith("the rung"), got["FULL"]["why"])
        # a reason that cannot be read never costs the check its run
        with mock.patch.object(cs.imm, "cheap_side_quote", side_effect=ValueError):
            with self.assertRaises(ValueError):
                cs.rung_why(prog(20.0), lone, [], [], 50.0)

    def test_the_reviews_words_cover_every_outcome(self):
        import imm_review as rv
        self.assertEqual(tuple(rv.CHEAP_OUT_WORDS), cs.OUTCOMES)


class TestTimingCheck(_TempPaths):
    def _cands(self):
        return [{"series": s, "title": f"{s} title", "category": "Science", "horizon_min": "2028-01-07T15:00:00Z",
                 "usd_day": u, "top": [{"title": f"{s}?", "sub": "x", "rules": "If ...", "early": ""}]}
                for s, u in (("KXPROOF", 0.5), ("KXVOTE", 2.0))]

    def test_parse_and_a_failed_run_leaves_them_unchecked(self):
        st = {"approved": {}, "rejected": {}, "seen": {}}
        now = datetime(2026, 11, 9, 13, 30, tzinfo=timezone.utc)
        cands = self._cands()
        reply = ('Sure:\n{"KXPROOF": {"timing": "Sudden", "why": "a proof can land any day"},'
                 ' "KXVOTE": {"timing": "scheduled", "why": "the 2028 vote"}, "KXOTHER": {"timing": "slow"}}')
        with mock.patch.object(cs, "run_claude", lambda p: (reply, 0.02, "")):
            self.assertAlmostEqual(cs.timing_check(cands, st, now), 0.02)
        self.assertEqual([(c["timing"], c["timing_why"]) for c in cands],
                         [("sudden", "a proof can land any day"), ("scheduled", "the 2028 vote")])
        cands = self._cands()
        with mock.patch.object(cs, "run_claude", lambda p: ("", 0.0, "exit 1: Failed to authenticate")):
            cs.timing_check(cands, st, now)
        self.assertTrue(all("timing" not in c and "authenticate" in c["timing_err"] for c in cands))
        cands = self._cands()
        with mock.patch.object(cs, "run_claude", lambda p: ("no json here", 0.01, "")):
            cs.timing_check(cands, st, now)
        self.assertTrue(all("unreadable reply" in c["timing_err"] for c in cands))
        cands = self._cands()
        with mock.patch.object(cs, "TIMING_MODE", "off"), \
                mock.patch.object(cs, "run_claude", lambda p: self.fail("asked with the check off")):
            cs.timing_check(cands, st, now)
        self.assertTrue(all("off" in c["timing_err"] for c in cands))

    def test_a_cached_call_covers_its_events_only(self):
        now = datetime(2026, 11, 9, 13, 30, tzinfo=timezone.utc)
        st = {"approved": {}, "rejected": {}, "seen": {"KXVOTE": {"timing": {
            "label": "scheduled", "why": "2028 vote", "at": "2026-11-01T13:30:00Z", "events": ["KXVOTE-28"]}}}}
        asked = []
        c = dict(self._cands()[1], events=["KXVOTE-28"])
        with mock.patch.object(cs, "run_claude", lambda p: (asked.append(p) or "{}", 0.0, "")):
            cs.timing_check([c], st, now)
        self.assertEqual((asked, c["timing"]), ([], "scheduled"))
        c = dict(self._cands()[1], events=["KXVOTE-26", "KXVOTE-28"])    # a new event: asked again
        with mock.patch.object(cs, "run_claude", lambda p: (asked.append(p) or
                                                            '{"KXVOTE": {"timing": "soon", "why": "2026"}}', 0.0, "")):
            cs.timing_check([c], st, now)
        self.assertEqual((len(asked), c["timing"]), (1, "soon"))

    def test_the_prompt_carries_the_desks_calls_and_the_cutoff(self):
        seen = []
        now = datetime(2026, 11, 9, 13, 30, tzinfo=timezone.utc)
        with mock.patch.object(cs, "run_claude", lambda p: (seen.append(p) or "{}", 0.0, "")):
            cs.timing_check(self._cands(), {"approved": {}, "rejected": {}, "seen": {}}, now)
        self.assertIn("2027-05-10", seen[0])                     # today + 182 days
        self.assertIn("KXPNP", seen[0])
        self.assertIn('"series": "KXVOTE"', seen[0])


class TestRenderDiscover(unittest.TestCase):
    def _c(self, s, new, usd=3.0, timing="scheduled"):
        return {"series": s, "title": f"{s} title", "category": "Politics", "first_seen": "2026-11-09T13:30:00Z",
                "timing": timing, "timing_why": f"{s} why",
                "new": new, "n_list": 2, "yours": 0, "bot_more": 0, "usd_day": usd, "risk": 100.0, "proj": 9.0,
                "horizon_min": "2028-11-07T15:00:00Z", "horizon_max": "2028-11-07T15:00:00Z",
                "program_end": "2026-11-15T05:00:00Z", "early": "This market will close early if the event occurs.",
                "top": [{"ticker": f"{s}-28-A", "sub": "A", "side": "yes", "px": 1, "size": 5000,
                         "share": 0.25, "usd_day": 2.0}]}

    def test_missing_none_new_waiting_stale(self):
        now = datetime(2026, 11, 9, 13, 40, tzinfo=timezone.utc)
        lines, n = cs.render_discover(None, now)
        self.assertEqual(n, 0)
        self.assertIn("did not run", lines[-1])
        d = {"at": "2026-11-09T13:30:00Z", "books": 300, "watching": ["A", "B"], "candidates": []}
        lines, n = cs.render_discover(d, now)
        self.assertIn("none:", lines[-1])
        d["candidates"] = [self._c("KXNEW", True), self._c("KXOLD", False)]
        lines, n = cs.render_discover(d, now)
        text = "\n".join(lines)
        self.assertEqual(n, 1)
        self.assertIn("NEW KXNEW -- KXNEW title [Politics]", text)
        self.assertIn("KXNEW-28-A (A): YES bid 1c x5,000, 25% of its side", text)
        self.assertIn("waiting since 2026-11-09: KXOLD", text)
        self.assertIn("approve <series>", text)
        self.assertIn("Could it settle tomorrow", text)
        self.assertIn('Kalshi on an early close: "This market will close early if the event occurs."', text)
        self.assertNotIn("STALE", text)
        self.assertIn("Timing check: SCHEDULED -- KXNEW why", text)
        lines, _ = cs.render_discover(d, now + timedelta(days=2))
        self.assertIn("STALE", lines[1])

    def test_left_out_and_unchecked(self):
        now = datetime(2026, 11, 9, 13, 40, tzinfo=timezone.utc)
        unchecked = self._c("KXUNK", True, timing=None)
        unchecked["timing_err"] = "exit 1: Failed to authenticate"
        d = {"at": "2026-11-09T13:30:00Z", "books": 300, "watching": ["A"],
             "candidates": [self._c("KXPROOF", True, timing="sudden"), self._c("KXOLDSUD", False, timing="soon"),
                            unchecked]}
        lines, n = cs.render_discover(d, now)
        text = "\n".join(lines)
        self.assertEqual(n, 1)                                  # the unchecked one; the left-out is not "new"
        self.assertIn("1 new, 0 still waiting, 1 left out", text)
        self.assertIn("Left out by the timing check", text)
        self.assertIn("KXPROOF -- KXPROOF title (sudden: KXPROOF why", text)
        self.assertNotIn("KXOLDSUD", text)                      # named once, already emailed
        self.assertIn("Timing check: NOT CHECKED (exit 1: Failed to authenticate) -- judge it yourself", text)
        d["candidates"] = [self._c("KXPROOF", True, timing="sudden")]
        lines, n = cs.render_discover(d, now)
        self.assertEqual(n, 0)
        self.assertIn("and that the timing check passes", "\n".join(lines))


class TestMarketUsd(_TempPaths):
    """Jack 2026-12-26: "Yes", to "Should I raise the CPI and El Nino cheap books
    to $200 a market, starting with their next reward programs?" """
    T, OTHER = "KXFOO-28-A", "KXBAR-28-A"

    def _scan(self, start, st, write=True, end=None):
        """One --write run on two 1c books whose programs began at `start`; {ticker: listed entry}."""
        now = datetime.now(timezone.utc)
        pr = {"pd": 20.0, "start": start, "end": end or now + timedelta(days=5), "target": 20000.0, "df": 0.5}
        far = (now + timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
        mk = [{"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "status": "active",
               "expected_expiration_time": far, "close_time": far} for t in (self.T, self.OTHER)]

        def rd(path, params=None):
            return {"markets": mk} if path == "/markets" else _book([(1, 20000)], [(97, 20000)])
        cs.save_series_state(st)
        a = SimpleNamespace(series="KXNONE", min_days=182.0, max_usd=100.0, bar=1.10, floor_aim=1.20, floor=1.00,
                            floor_max_usd=200.0, include_quoted=False, report=None, write=write)
        with mock.patch.object(cs, "programs", lambda c, keep, n: {t: dict(pr) for t in (self.T, self.OTHER)}),                 mock.patch.object(cs, "rd", rd),                 mock.patch.object(cs, "own_orders", lambda c: ({}, {}, set())),                 mock.patch.object(cs, "period_banked", lambda path=None: {}),                 mock.patch.object(cs, "held_positions", lambda: {}),                 mock.patch.object(cs, "cap_unwinding", lambda: set()),                 mock.patch.object(imm, "_fair_reader_client", lambda: None),                 mock.patch.object(imm.IncentiveMarketMaker, "_blocked", staticmethod(lambda t: False)):
            self.assertEqual(cs.scan(a), 0)
        with open(self.list_path, encoding="utf-8") as fh:
            return json.load(fh)["markets"]

    def test_the_next_program_lists_the_bigger_rung(self):
        now = datetime.now(timezone.utc)
        big = {"at": cs.zs(now - timedelta(days=2)), "market_usd": 200.0, "market_from": cs.zs(now - timedelta(days=2))}
        st = {"approved": {"KXFOO": big, "KXBAR": {"at": big["at"]}}, "rejected": {}, "seen": {}}
        # the program already running at the approval keeps --max-usd
        old = self._scan(now - timedelta(days=3), st)
        self.assertEqual(old[self.T]["risk_usd"], 75.0)
        self.assertEqual(old[self.T]["size"], old[self.OTHER]["size"])
        # the next one: the best rung up to $200, on this series alone, and the later hourly runs hold it
        new = self._scan(now - timedelta(days=1), st)
        self.assertEqual(new[self.T]["risk_usd"], 200.0)
        self.assertEqual(new[self.OTHER]["size"], old[self.OTHER]["size"])
        self.assertEqual(self._scan(now - timedelta(days=1), st)[self.T]["risk_usd"], 200.0)

    def _new_minimum(self, **kw):
        """Kalshi's $0.01 minimum on, from a year ago (payout_floor's switch)."""
        p = mock.patch.object(payout_floor, "_sw", payout_floor.Switch(
            datetime.now(timezone.utc) - timedelta(days=365), **kw))
        p.start()
        self.addCleanup(p.stop)

    def test_under_the_one_cent_minimum_a_rung_lists_and_stays_on_a_day_rate(self):
        # Jack 2026-12-30: "Yes", to the cheap-book rules on a per-day rate once Kalshi's
        # $0.01 minimum covers a period
        now = datetime.now(timezone.utc)
        st = {"approved": {"KXFOO": {"at": cs.zs(now - timedelta(days=2))},
                           "KXBAR": {"at": cs.zs(now - timedelta(days=2))}}, "rejected": {}, "seen": {}}
        start = now - timedelta(days=1)
        end = (now + timedelta(days=5)).replace(microsecond=0)     # one period: a listed rung is "same"
        today = self._scan(start, st, end=end)                      # today's rule: $1.10 over the period
        day = today[self.T]["est_usd_day"]
        self.assertGreater(day, 0.25)
        self.assertEqual(cs.day_rate({"start": start}, now), None)
        self.assertTrue(cs.under_bar({"usd_day": 0.5, "proj": 1.0}, 1.10, None))
        self.assertFalse(cs.under_bar({"usd_day": 0.5, "proj": 1.0}, 1.10, 0.20))
        self.assertTrue(cs.under_bar({"usd_day": 0.19, "proj": 5.0}, 1.10, 0.20))
        with mock.patch.object(cs, "apply_floor") as topup:
            self._new_minimum()
            self.assertEqual(cs.day_rate({"start": start}, now), 0.20)
            new = self._scan(start, st, end=end)                    # listed, earning over the rate: it stays
            self.assertEqual(new[self.T]["size"], today[self.T]["size"])
            topup.assert_not_called()                      # ...and nothing is topped up toward $1
        self._new_minimum(cheap=day * 1.05)                # a listed rung just under the rate stays
        self.assertIn(self.T, self._scan(start, st, end=end))
        self._new_minimum(cheap=day * 1.2)                 # ...and leaves under EXIT_FRAC of it
        self.assertEqual(self._scan(start, st, end=end), {})
        with open(os.path.join(self.dir, "scan.log"), encoding="utf-8") as fh:
            self.assertIn("Kalshi pays from $0.01 now", fh.read())
        self._new_minimum(cheap=day * 0.9)                 # back over the rate: listed again
        self.assertIn(self.T, self._scan(start, st, end=end))
        self._new_minimum(cheap=day * 1.05)                # a NEW rung needs the rate itself
        os.remove(self.list_path)
        cs.save_series_state(st)
        self.assertEqual(self._scan(start, st, end=end), {})
        self._new_minimum(cheap=None)                      # --no-cheap-rules: today's rules
        self.assertIsNone(cs.day_rate({"start": start}, now))

    def test_which_program_it_covers(self):
        now = datetime(2026, 12, 30, tzinfo=timezone.utc)
        st = {"approved": {"KXFOO": {"market_usd": 200.0, "market_from": "2026-12-26T18:00:00Z"}, "KXBAR": {}}}

        def usd(t, start):
            return cs.market_usd(t, {"start": start}, st, now)
        self.assertEqual(usd(self.T, now - timedelta(days=1)), 200.0)
        self.assertIsNone(usd(self.T, now - timedelta(days=7)))      # running at the approval
        self.assertIsNone(usd(self.T, now + timedelta(hours=1)))     # not started yet
        self.assertIsNone(usd(self.OTHER, now - timedelta(days=1)))
        self.assertIsNone(usd("KXFOOBAR-28-A", now - timedelta(days=1)))


class TestDollarFloor(_TempPaths):
    """Jack 2026-11-09: "Build it" -- the $1 floor in the hourly scan: a listed
    market projecting under ~$1.20 for its period has its rung raised toward
    $200; when even $200 can't reach $1 it comes off the list."""
    HRS = 39.0                                  # 11/09 13:51Z -> the period's end 11/11 05:00Z

    @staticmethod
    def _c(size, usd_day, px=1, side="yes"):
        return {"side": side, "px": px, "size": size, "share": 0.0, "usd_day": usd_day,
                "risk": size * px / 100.0, "proj": usd_day * TestDollarFloor.HRS / 24.0}

    def _cands(self, per10k):
        """A 1c ladder whose $/day grows with size (10,000 earns `per10k`)."""
        return [self._c(n, per10k * n / 10000.0) for n in (5000, 10000, 15000, 20000)]

    def test_pick_rung_stays_within_the_list_cap(self):
        cands = self._cands(0.40)
        self.assertEqual(cs.pick_rung(cands, 100.0)["size"], 10000)   # 5,000 earns only 50%
        self.assertEqual(cs.pick_rung(cands, 200.0)["size"], 15000)   # 75% of 20,000's $/day
        self.assertEqual(cs.pick_rung(cands, 200.0, frac=0.95)["size"], 20000)
        self.assertIsNone(cs.pick_rung([self._c(20000, 1.0)], 100.0))

    def test_less_at_stake_for_75_percent(self):
        """Jack 2026-11-10: "dont quote the full $100 if you can earn 75% of the
        share of earnings with less dollars at stake" -- KXFRENCHPRES-27-SLEC at
        04:00Z: 0.2c x 37,500 ($75) earned $5.88/day, x 15,000 ($30) $4.65"""
        self.assertEqual(cs.PICK_FRAC, 0.75)
        slec = [self._c(n, d, px=0.2) for n, d in
                ((5000, 2.10), (10000, 3.70), (15000, 4.65), (25000, 5.40), (37500, 5.88), (50000, 5.90))]
        pick = cs.pick_rung(slec, 100.0)
        self.assertEqual((pick["size"], pick["risk"]), (15000, 30.0))     # 4.65 >= 0.75 x 5.90
        self.assertEqual(cs.pick_rung(slec, 100.0, frac=0.95)["size"], 37500)

    def test_tops_up_to_the_smallest_rung_that_reaches_the_aim(self):
        # E45 at 13:51Z: banked $0.35, 10,000 at 1c earns ~$0.29/day -> $0.82 for the period
        # 15,000 projects 0.35 + 0.71 = $1.06, 20,000 projects 0.35 + 0.94 = $1.29: the aim
        rung, act = cs.floor_rung(self._cands(0.29), 0.35, self.HRS, 1.20, 1.00)
        self.assertEqual((rung["size"], act), (20000, "aim"))

    def test_actions(self):
        cands = self._cands(0.40)                   # 10,000: $0.65 over 39h; 20,000: $1.30
        rung, act = cs.floor_rung(cands, 0.30, self.HRS, 1.20, 1.00)
        self.assertEqual((rung["size"], act), (15000, "aim"))     # 0.30 + 0.975 = 1.275
        rung, act = cs.floor_rung(cands, 0.0, self.HRS, 1.40, 1.00)
        self.assertEqual((rung["size"], act), (20000, "short"))   # 1.30: short of 1.40, over $1
        rung, act = cs.floor_rung(self._cands(0.08), 0.03, self.HRS, 1.20, 1.00)
        self.assertEqual((rung, act), (None, "drop"))             # PRIMEENG-like: $0.29 at best
        # unknown banked (the bot's state is on another period): never dropped blind
        rung, act = cs.floor_rung(self._cands(0.08), None, self.HRS, 1.20, 1.00)
        self.assertEqual((rung["size"], act), (20000, "short"))
        self.assertEqual(cs.floor_rung([], 0.5, self.HRS, 1.20, 1.00), (None, "drop"))

    def test_period_banked_from_the_bots_state(self):
        p = os.path.join(self.dir, "imm_state.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"accrued_est": {"A-1": 0.8435, "B-1": 2.43, "C-1": 1.0},
                       "period_base": {"A-1": 0.4945},
                       "period_start": {"A-1": "2026-11-04T05:00:00+00:00",
                                        "B-1": "2026-11-06T14:25:26+00:00"}}, fh)
        bk = cs.period_banked(p)
        start = datetime(2026, 11, 4, 5, tzinfo=timezone.utc)
        self.assertAlmostEqual(cs.banked_for(bk, "A-1", start), 0.349, places=3)
        self.assertAlmostEqual(cs.banked_for(bk, "B-1", datetime(2026, 11, 6, 14, 25, 26,
                                                                 tzinfo=timezone.utc)), 2.43)
        self.assertIsNone(cs.banked_for(bk, "B-1", start))          # the state is on another period
        self.assertIsNone(cs.banked_for(bk, "C-1", start))          # no period start in the state
        self.assertIsNone(cs.banked_for(bk, "D-1", start))
        self.assertEqual(cs.period_banked(os.path.join(self.dir, "missing.json")), {})

    def test_apply_floor_moves_the_row(self):
        a = SimpleNamespace(floor_aim=1.20, floor=1.00, floor_max_usd=200.0)
        why = {"floor top-up": 0, "floor drop": 0}
        cands = self._cands(0.40)
        pick = cs.pick_rung(cands, 100.0)
        r = {"verdict": "LIST", "pick": pick}
        cs.apply_floor(r, "KXA-1", pick, cands, 0.30, self.HRS, a, why)
        self.assertEqual((r["verdict"], r["pick"]["size"]), ("LIST", 15000))
        self.assertAlmostEqual(r["proj_total"], 1.275, places=2)     # 0.30 + 0.975
        self.assertEqual(r["floor"]["action"], "aim")
        self.assertEqual(why["floor top-up"], 1)
        # banked enough already: untouched
        r = {"verdict": "LIST", "pick": pick}
        cs.apply_floor(r, "KXA-1", pick, cands, 0.90, self.HRS, a, why)
        self.assertEqual((r["pick"]["size"], r.get("floor")), (10000, None))
        # even $200 can't reach $1: off the list
        cands = self._cands(0.08)
        pick = cs.pick_rung(cands, 100.0)
        r = {"verdict": "LIST", "pick": pick}
        cs.apply_floor(r, "KXB-1", pick, cands, 0.03, self.HRS, a, why)
        self.assertEqual((r["verdict"], r["floor"]["action"]), ("floor drop", "drop"))
        self.assertEqual(why["floor drop"], 1)
        with open(os.path.join(self.dir, "scan.log"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("floor: KXA-1 banked $0.30", text)
        self.assertIn("-> YES 1c x15000 ($150)", text)
        self.assertIn("KXB-1", text)
        self.assertIn("OFF the list", text)


class TestSeriesCapFit(_TempPaths):
    """Jack 2026-12-31: "Yes", to "should I fix the cap problem in the scanner? Today a top-up
    past a cap takes the market off the list, which is how both Greece bids came off. With the
    fix, the market would keep its smaller bid, as long as that bid still earns enough." """
    HRS = 24.0                                  # (so a rung's $/day is what it projects)
    A = SimpleNamespace(floor_aim=1.20, floor=1.00, floor_max_usd=200.0)
    T38, T40 = "KXFOO-27-38", "KXFOO-27-40"

    def _c(self, risk, usd_day):
        return {"side": "yes", "px": 1, "size": int(risk * 100), "share": 0.1, "usd_day": usd_day,
                "risk": float(risk), "proj": usd_day * self.HRS / 24.0}

    def _market(self, t, ladder, listed, banked=0.0, rate=None, same=True):
        """(row, alt) as scan() leaves them: `ladder` = {risk $: $/day}, `listed` = $ on the list now."""
        cands = [self._c(k, v) for k, v in sorted(ladder.items())]
        pick = cs.pick_rung(cands, 100.0)
        r = {"ticker": t, "verdict": "LIST", "same_period": same, "pick": pick}
        if same and rate is None:
            cs.apply_floor(r, t, pick, cands, banked, self.HRS, self.A, {"floor top-up": 0, "floor drop": 0})
        return r, {"cands": cands, "base": pick, "max_usd": 100.0, "frac": None, "hrs": self.HRS, "rate": rate,
                   "banked": banked, "listed": float(listed)}

    def _cap(self, cap, *markets):
        rows = [r for r, _ in markets]
        alts = {r["ticker"]: alt for r, alt in markets if r["same_period"]}
        n = cs.cap_series(rows, {"approved": {"KXFOO": {"cap_usd": float(cap)}}}, alts, self.A, True)
        on = {r["ticker"]: r["pick"]["risk"] for r in rows if r["verdict"] == "LIST"}
        self.assertLessEqual(sum(on.values()), cap + 1e-6)
        self.assertEqual(n, len(rows) - len(on))
        return on

    def test_a_top_up_past_the_cap_stops_at_it(self):
        r, alt = self._market(self.T38, {20: 0.50, 40: 0.70, 80: 0.85, 100: 1.00}, listed=40, banked=0.35)
        self.assertEqual(r["pick"]["risk"], 80.0)               # the top-up the cap has no room for
        self.assertEqual(self._cap(40, (r, alt)), {self.T38: 40.0})
        self.assertEqual(r["proj_total"], 1.05)                 # over $1, short of the $1.20 aim
        self.assertIn("$80", r["capped"])
        with open(os.path.join(self.dir, "scan.log"), encoding="utf-8") as fh:
            self.assertIn(f"series cap: {self.T38} held at YES 1c x4000 ($40)", fh.read())

    def test_an_ordinary_pick_past_the_cap_is_held_too(self):
        r, alt = self._market(self.T40, {20: 1.30, 40: 2.00, 80: 3.50}, listed=20)
        self.assertEqual((r["pick"]["risk"], r.get("floor")), (80.0, None))
        self.assertEqual(self._cap(40, (r, alt)), {self.T40: 40.0})     # it grows into the room there is
        self.assertNotIn("floor", r)

    def test_one_markets_growth_never_takes_another_off(self):
        big = self._market(self.T38, {20: 2.0, 40: 4.0, 80: 9.0}, listed=20)
        small = self._market(self.T40, {20: 1.3}, listed=20)
        self.assertEqual(big[0]["pick"]["risk"], 80.0)
        self.assertEqual(self._cap(40, big, small), {self.T38: 20.0, self.T40: 20.0})
        big = self._market(self.T38, {20: 2.0, 40: 4.0, 80: 9.0}, listed=20)
        small = self._market(self.T40, {20: 1.3}, listed=20)
        self.assertEqual(self._cap(60, big, small), {self.T38: 40.0, self.T40: 20.0})

    def test_the_room_left_goes_first_to_a_market_short_of_the_dollar_aim(self):
        rich = self._market(self.T38, {20: 2.0, 40: 4.0, 80: 9.0}, listed=20)
        short = self._market(self.T40, {20: 1.05, 40: 1.25, 80: 1.26}, listed=20)
        self.assertEqual(short[0]["pick"]["risk"], 40.0)
        self.assertEqual(self._cap(60, rich, short), {self.T38: 20.0, self.T40: 40.0})

    def test_a_rung_that_cannot_earn_enough_inside_the_cap_comes_off(self):
        poor = self._market(self.T38, {20: 0.30, 40: 0.60, 80: 1.10, 100: 1.25}, listed=40)
        good = self._market(self.T40, {20: 1.3, 40: 2.5}, listed=20)
        self.assertEqual(poor[0]["pick"]["risk"], 100.0)
        self.assertEqual(self._cap(60, poor, good), {self.T40: 40.0})   # ...and its room is used
        self.assertEqual(poor[0]["verdict"], "over the series cap")
        with open(os.path.join(self.dir, "scan.log"), encoding="utf-8") as fh:
            self.assertIn("nothing that fits KXFOO's $60 earns enough: OFF the list", fh.read())

    def test_a_market_that_needs_more_takes_it_from_the_room_left(self):
        need = self._market(self.T38, {20: 0.60, 40: 1.05, 80: 1.30}, listed=20)
        good = self._market(self.T40, {20: 1.3}, listed=20)
        self.assertEqual(self._cap(60, need, good), {self.T38: 40.0, self.T40: 20.0})

    def test_a_listed_market_that_fits_and_every_new_one_read_as_before(self):
        # under the cap together: nothing is held, whatever each rests now
        a = self._market(self.T38, {20: 2.0, 40: 4.0}, listed=20)
        b = self._market(self.T40, {20: 1.3}, listed=20)
        self.assertEqual(self._cap(60, a, b), {self.T38: 40.0, self.T40: 20.0})
        self.assertNotIn("capped", a[0])
        # a market new to the list is all or nothing, and comes after every listed one
        new = self._market("KXFOO-27-41", {20: 5.0, 40: 15.0}, listed=0, same=False)
        old = self._market(self.T40, {20: 1.3, 40: 2.5}, listed=20)
        self.assertEqual(self._cap(60, new, old), {self.T40: 40.0})
        self.assertEqual(new[0]["verdict"], "over the series cap")

    def test_under_the_one_cent_minimum_the_day_rate_decides(self):
        # (payout_floor's switch: a listed rung leaves under rate x EXIT_FRAC, no $1 to reach)
        ladder = {20: 0.19, 40: 0.40, 80: 0.80}
        self.assertEqual(self._cap(20, self._market(self.T38, ladder, listed=20, rate=0.20)), {self.T38: 20.0})
        self.assertEqual(self._cap(20, self._market(self.T38, ladder, listed=20, rate=0.40)), {})

    def test_an_hourly_scan_keeps_it_listed_and_then_holds_still(self):
        """The whole run, --write: a rung listed before its series got a $40 cap."""
        scan = TestMarketUsd._scan
        me = SimpleNamespace(T=self.T38, OTHER="KXBAR-28-A", assertEqual=self.assertEqual, list_path=self.list_path)
        now = datetime.now(timezone.utc)
        start, end = now - timedelta(days=1), (now + timedelta(days=5)).replace(microsecond=0)
        st = {"approved": {"KXFOO": {}, "KXBAR": {}}, "rejected": {}, "seen": {}}
        first = scan(me, start, st, end=end)
        self.assertGreater(first[self.T38]["risk_usd"], 40.0)
        st["approved"]["KXFOO"] = {"cap_usd": 40.0}
        held = scan(me, start, st, end=end)
        self.assertLessEqual(held[self.T38]["risk_usd"], 40.0)
        self.assertGreater(held[self.T38]["risk_usd"], 0.0)
        self.assertEqual(held["KXBAR-28-A"], first["KXBAR-28-A"])        # no cap: untouched
        self.assertEqual(scan(me, start, st, end=end), held)             # ...and the next hour moves nothing


class TestHeldKeep(_TempPaths):
    """Jack 2026-11-10: "if i already have $100 of exposure, stop quoting that
    side. and try to unwind at breakeven or better" -- the bot unwinds only a
    listed market, so one it holds $100+ on stays listed while held."""

    def test_held_positions_and_keep(self):
        p = os.path.join(self.dir, "imm_state.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"own_pos": {"G-1": 10000.0, "S-1": 120.0, "N-1": -5000.0, "B-1": "x"},
                       "own_avg": {"G-1": 1.0, "S-1": 0.4, "N-1": 98.0}}, fh)
        held = cs.held_positions(p)
        self.assertEqual(held["G-1"], (10000.0, 1.0))
        self.assertEqual(held["N-1"], (-5000.0, 98.0))
        self.assertNotIn("B-1", held)
        self.assertEqual(cs.held_positions(os.path.join(self.dir, "missing.json")), {})
        now = datetime(2026, 11, 12, 4, 0, tzinfo=timezone.utc)
        listed = {"G-1": {"side": "yes", "px": 0.6, "size": 1667, "stop": "2026-11-12T05:00:00Z"},
                  "S-1": {"side": "yes", "px": 0.4, "size": 18750, "stop": "2026-11-12T05:00:00Z"},
                  "N-1": {"side": "no", "px": 2, "size": 5000, "stop": "2026-11-20T05:00:00Z"},
                  "T-1": {"side": "yes", "px": 1, "size": 10000, "stop": "2026-11-12T05:00:00Z"}}
        out = cs.held_keep(listed, {"T-1"}, lambda t: True, held, now)
        self.assertEqual(set(out), {"G-1", "N-1"})                 # $100 / $100; S-1 is $0.48
        self.assertEqual(out["G-1"]["stop"], "2026-11-13T16:00:00Z")   # 1h left: rolled 36h
        self.assertEqual(out["N-1"]["stop"], "2026-11-20T05:00:00Z")   # far enough: kept as is
        self.assertIn("$100 stop", out["G-1"]["held"])
        self.assertEqual(listed["G-1"]["stop"], "2026-11-12T05:00:00Z")  # the input untouched
        self.assertEqual(cs.held_keep(listed, set(), lambda t: t != "G-1", held, now).keys(), {"N-1"})
        # (G-1 and N-1 also fill their sides to the cap: THE AT-CAP UNWIND keeps them)
        with mock.patch.object(imm, "CHEAP_STOP_USD", 0.0):
            self.assertEqual(set(cs.held_keep(listed, set(), lambda t: True, held, now)),
                             {"G-1", "N-1"})
        with mock.patch.object(imm, "CHEAP_STOP_USD", 0.0), \
                mock.patch.object(imm, "CHEAP_CAP_UNWIND", False):
            self.assertEqual(cs.held_keep(listed, set(), lambda t: True, held, now), {})

    def test_an_at_cap_unwind_stays_listed(self):
        """THE AT-CAP UNWIND (Jack 2026-11-15 "Yes, build it"): a listed market
        whose side a fill took to its cap stays listed while the bot holds it,
        and so does one still unwinding from that (the bot's state), under $100"""
        p = os.path.join(self.dir, "imm_state.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"own_pos": {"F-1": 18750.0, "M-1": 1000.0, "E-1": 7440.0},
                       "own_avg": {"F-1": 0.4, "M-1": 0.4, "E-1": 1.0},
                       "cheap_cap_unwind": {"M-1": 1763000000.0, "bad": "x"}}, fh)
        self.assertEqual(cs.cap_unwinding(p), {"M-1"})
        self.assertEqual(cs.cap_unwinding(os.path.join(self.dir, "missing.json")), set())
        held = cs.held_positions(p)
        now = datetime(2026, 11, 15, 18, 0, tzinfo=timezone.utc)
        listed = {"F-1": {"side": "yes", "px": 0.4, "size": 2500, "stop": "2026-11-15T20:00:00Z"},
                  "M-1": {"side": "yes", "px": 0.4, "size": 2500, "stop": "2026-11-15T20:00:00Z"},
                  "E-1": {"side": "yes", "px": 1, "size": 7500, "stop": "2026-11-15T20:00:00Z"}}
        out = cs.held_keep(listed, set(), lambda t: True, held, now, cs.cap_unwinding(p))
        self.assertEqual(set(out), {"F-1", "M-1"})               # E-1: room left, $74
        self.assertIn("at-cap unwind", out["F-1"]["held"])
        self.assertEqual(out["F-1"]["stop"], "2026-11-17T06:00:00Z")
        self.assertEqual(set(cs.held_keep(listed, set(), lambda t: True, held, now)), {"F-1"})
        with mock.patch.object(imm, "CHEAP_CAP_UNWIND", False):
            self.assertEqual(cs.held_keep(listed, set(), lambda t: True, held, now, {"M-1"}), {})


class TestSubPenny(unittest.TestCase):
    """Jack 2026-11-10: "it's ok to go lower to 0.1% to catch markets like
    KXFRENCHPRES-27" -- on a market priced in tenths of a cent the scan also
    tries 0.1-0.9c rungs, sized in dollars."""
    PR = {"pd": 14.29, "target": 1000.0, "df": 0.5}

    @staticmethod
    def _book(yes, no):
        return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.4f}", f"{n:.2f}"] for p, n in yes],
                                 "no_dollars": [[f"{p / 100:.4f}", f"{n:.2f}"] for p, n in no]}}

    def test_prices_tried(self):
        whole = cs.rung_prices([[1.0, 300]], [[97.0, 1500]])
        self.assertEqual([p for p, _ in whole], [1, 2])
        self.assertEqual([p for p, _ in cs.rung_prices([[1.0, 300]], [[97.0, 1500]], step=0.001)],
                         [1, 2] + [k / 10 for k in range(1, 10)])
        sub = dict(cs.rung_prices([[0.2, 4]], [[99.7, 5000]]))     # read off the book
        self.assertEqual(sub[0.2][:3], (5000, 7500, 10000))         # $10, $15, $20 at 0.2c
        self.assertEqual(sub[0.1][-1], 200000)                      # $200 at 0.1c
        self.assertEqual(len(cs.rung_prices([[0.2, 4]], [[99.7, 5000]], step=0.01)), 2)
        with mock.patch.object(imm, "CHEAP_PX_MIN", 1.0):
            self.assertEqual(len(cs.rung_prices([[0.2, 4]], [[99.7, 5000]])), 2)

    def test_picks_the_subpenny_rung(self):
        # KXFRENCHPRES-27-MPAN at 11/10 02:50Z: YES 0.2x0.3, 11,112 at 0.1c, 4 at 0.2c
        ob = self._book([(0.1, 11112), (0.2, 4)], [(99.7, 5000)])
        cands = cs.rung_cands("KXFRENCHPRES-27-MPAN", self.PR, ob, [], [], 100.0, 48.0, step=0.001)
        self.assertTrue(cands)
        self.assertFalse([c for c in cands if c["px"] >= 1])        # a 1c bid would cross
        self.assertEqual({c["px"] for c in cands}, {0.1, 0.2})      # 0.3c+ steps down to 0.2c
        pick = cs.pick_rung(cands, 100.0)
        self.assertEqual((pick["side"], pick["px"], pick["size"]), ("yes", 0.2, 5000))
        self.assertAlmostEqual(pick["risk"], 10.0)
        self.assertAlmostEqual(pick["usd_day"], 5000 / 5004 / 2 * 14.29, places=3)
        self.assertEqual(cs._rung_s(pick), "YES 0.2c x5000 ($10)")
        # the same book on a whole-cent market: nothing
        self.assertEqual(cs.rung_cands("X-1", self.PR, ob, [], [], 100.0, 48.0, step=0.01), [])

    def test_what_the_bot_earns_there_now_is_read_on_exact_prices(self):
        # (Jack 2026-12-30: "Yes") our 5,000 at 0.1c behind 3,000 at 0.2c: the first
        # 1,000 contracts are all at 0.2c, so ours earn nothing; merged into one cent
        # they read 5,000 of 9,000
        ob = self._book([(0.1, 6000), (0.2, 3000)], [(99.7, 5000)])
        own, own_x = [("bid", 0, 5000.0)], [("bid", 0.1, 5000.0)]
        taper = ((0, 1000, 10), (1000, 9000, 100), (9000, 10000, 10))
        pick, cur = cs.best_rung("KXFRENCHPRES-27-MPAN", self.PR, ob, own, own_x, 100.0, 48.0,
                                 step=0.001, ranges=taper)
        self.assertIsNotNone(pick)
        self.assertEqual(cur, 0.0)
        with mock.patch.object(imm, "REWARD_EST_EXACT", False):        # the bot's switch off: as before
            _p, cur_off = cs.best_rung("KXFRENCHPRES-27-MPAN", self.PR, ob, own, own_x, 100.0, 48.0,
                                       step=0.001, ranges=taper)
        self.assertAlmostEqual(cur_off, 5000.0 / 9000.0 / 2 * 14.29, places=6)
        # the step read off the book when the caller has none
        _p, cur_book = cs.best_rung("KXFRENCHPRES-27-MPAN", self.PR, ob, own, own_x, 100.0, 48.0)
        self.assertEqual(cur_book, 0.0)

    def test_a_joined_whole_cent_rung_lists_its_own_px_and_size(self):
        # Jack 2026-11-15 ("Yes, fix it"): on a sub-penny book the bot rests a
        # 1c rung at the walk's 1.1c reference, fewer contracts at the same
        # dollars -- but the LIST keeps 1c and the size asked for (14:26Z the
        # scan wrote px 1.1 / size 6,818 and the loader skipped 8 markets)
        ob = self._book([(1.1, 33451), (1.0, 961), (0.8, 625)], [(98.8, 10246)])
        cands = cs.rung_cands("KXSCOTUSPOWER-29-29JAN20-R9-0", self.PR, ob, [], [],
                              100.0, 48.0, step=0.001)
        whole = [c for c in cands if c["px"] >= 1]
        self.assertTrue(whole)
        self.assertTrue(all(c["px"] in (1, 2) for c in whole), whole)
        one = [c for c in whole if c["side"] == "yes" and c["px"] == 1]
        self.assertTrue(one)
        self.assertTrue(all(c["size"] in cs.SIZES for c in one), one)
        self.assertTrue(all(abs(c["risk"] - c["size"] / 100.0) < 1e-9 for c in one), one)
        # every listed rung loads (imm.cheap_px: 1-2c or 0.1-0.9c)
        self.assertTrue(all(c["px"] in (1, 2) or round(c["px"] * 10) == c["px"] * 10
                            for c in cands), cands)


if __name__ == "__main__":
    unittest.main()
