"""pvd_scan.py names the markets it left out (Jack 2026-12-08, of "RELIGHT: 1 event (2 mkts) listed
(~$1/day), 43 mkts denied": "which 43 denied? says 42 under the bar...is that based on previous
resting size? whats needed to get it over the bar?", then "yes fix both"): a registry wave's pass
writes each left-out market -- the most the wave would list it at, what that projects in the hours
left, and the size that would clear the bar -- and a market the wave's own side caps hold at 0 is
"off on purpose", not "under bar". No network: the reads are stubbed."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

# test_pvd_waves puts stand-ins for incentive_mm / kalshi_reads in sys.modules: import the real
# ones for pvd_scan here, then put the stand-ins back for that module's tests
_stubs = {m: sys.modules.pop(m) for m in ("incentive_mm", "kalshi_reads")
          if m in sys.modules and not getattr(sys.modules[m], "__file__", None)}
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)   # idempotent: checks the real module's STATUS_DIR is the sandbox's
import pvd_scan as ps  # noqa: E402
import payout_floor  # noqa: E402
sys.modules.update(_stubs)

T, T2 = "KXFOOPRIMARY-28XX-ABC", "KXFOOPRIMARY-28YY-DEF"
# the hard-level test's long shot: a 1c bid behind 5,000, the ask at 2c. At the bank max 300, x10 on
# the 1c bid: multiple M rests 3,000M / 300M, $324M at the touch
YES, NO = [(1, 5000.0)], [(98, 3000.0)]
WAVE = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True, CHEAP_TIERS=[(2.0, 10.0), (5.0, 5.0)],
            MAX_MULT=2.0, MULT_BASE=300)


def book(yes, no):
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in yes],
                             "no_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in no]}}


class _Client:
    def get(self, path, params=None):
        return {"orders": []}


def share(b, a):
    return imm.estimate_reward_share([[p, q] for p, q in YES], [[p, q] for p, q in NO],
                                     [("bid", 1, b), ("ask", 2, a)], 1000.0, 0.5, own_in_book=False)[0]


class LeftOut(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pvdscan_left_")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.out = os.path.join(self.d, "left_out_w_main.json")

    def score(self, pds, **env):
        now = datetime.now(timezone.utc)
        cands = {t: {"start": now - timedelta(hours=1), "end": now + timedelta(hours=24), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False} for t, pd in pds.items()}
        mks = [{"ticker": t, "event_ticker": t.rsplit("-", 1)[0], "status": "active", "last_price_dollars": None}
               for t in pds]
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=1e9, SERIES_TIERS={}, TIER_SKIP=set(), CARRY=False, USD_MAX={"KXFOOPRIMARY": 1000.0},
                     MULT_FILE=os.path.join(self.d, "size_mult_w.json"), CAP_FILE=None, CAP_STEP=True,
                     SIDE_MULTS={}, COST_MULTS={}, HELD={}, HELD_RELIST=True, SIDE_CAPS=[], LEFT_OUT=self.out)
        knobs.update(WAVE)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=lambda path, params=None: ({"markets": mks} if path == "/markets"
                                                                     else book(YES, NO)), **knobs), \
                mock.patch.object(ps.time, "sleep", lambda s: None), mock.patch.object(ps, "log", lambda *a, **k: None):
            taken = ps.score_and_pick(_Client(), cands, {}, now, summary)
        return taken, summary

    def test_each_market_is_named_with_the_most_it_lists_at_and_what_clears_it(self):
        # T clears at x4.5 ($1,458), past the series' $1,000 ceiling (x3, $972): left out under the
        # bar. T2's pool clears at no size. Each "what clears" reads ITS OWN book and pool (worked out
        # in the loop: after it, rate() would read the last market's)
        pd = 1.10 / share(13500, 1350) * 1.0001
        self.assertLess(share(12750, 1275) * pd, 1.10)
        for order in ((T, T2), (T2, T)):
            pds = {t: (pd if t == T else 0.5) for t in order}
            taken, s = self.score(pds)
            self.assertEqual(taken, [])
            self.assertEqual((s["skipped"]["under bar"], s["skipped"].get("off on purpose", 0)), (2, 0))
            left = {x["t"]: x for x in s["_left_out"]}
            a = left[T]
            self.assertEqual((a["why"], a["book"], a["sides"]), ("under bar", "1x2", ["bid", "ask"]))
            self.assertEqual(a["tried"], {"bid": 9000, "ask": 900, "usd": 972.0,
                                          "proj": round(share(9000, 900) * pd, 3)})
            self.assertEqual(a["ahead"], {"bid": 5000.0, "ask": 3000.0})
            self.assertEqual((a["hrs"], a["usd_max"], a["pool_day"]), (24.0, 1000.0, round(pd, 2)))
            self.assertEqual(a["clears"], {"x": 4.5, "bid": 13500, "ask": 1350, "usd": 1458.0,
                                           "proj": round(share(13500, 1350) * pd, 3)})
            b = left[T2]
            self.assertIsNone(b["clears"]["x"])                    # no size clears a $0.50/day pool
            self.assertLess(b["clears"]["proj"], 0.5)
            self.assertEqual([x["t"] for x in s["_left_out"]], [T, T2])   # closest to the bar first

    def test_under_the_one_cent_minimum_the_bar_is_a_day_rate_and_nothing_is_sized_up(self):
        # Jack 2026-12-30: "Yes", to "stop the steps and top-ups that exist to cross $1 and keep
        # sizes where they are. Move the listing bars and pauses to a per-day rate"
        pd = 1.10 / share(13500, 1350) * 1.0001          # today: clears $1.10 only past its $ ceiling
        self.assertEqual(self.score({T: pd})[0], [])
        now = datetime.now(timezone.utc)
        pr = {"start": now - timedelta(hours=1)}
        self.assertEqual(ps.bar_for(pr, 24.0, now), (1.10, True))
        p = mock.patch.object(payout_floor, "_sw", payout_floor.Switch(now - timedelta(hours=2)))
        p.start()
        self.addCleanup(p.stop)
        bar, up = ps.bar_for(pr, 12.0, now)
        self.assertAlmostEqual(bar, 0.05)                                 # $0.10 a day over 12 h
        self.assertFalse(up)
        self.assertTrue(ps.pool_clears(T, dict(pr, pd=0.11), 24.0))
        self.assertFalse(ps.pool_clears(T, dict(pr, pd=0.09), 24.0))
        taken, s = self.score({T: pd})
        self.assertEqual([x["t"] for x in taken], [T])                    # listed at the wave's own size
        self.assertEqual((taken[0]["mult"], taken[0].get("sized")), (1.0, None))
        self.assertGreater(taken[0]["rate"], 0.10)
        # the size the wave rests it at is its cheap-side tier, 2,000 x 200: $0.11 a day there
        # lists it, $0.09 leaves it out -- judged at that size, never at x3 of the bank max
        taken, s = self.score({T: 0.11 / share(2000, 200)})
        self.assertEqual((taken[0]["tiered"], taken[0]["mult"], taken[0]["sized"]), ((2000, 200), 1.0, None))
        taken, s = self.score({T: 0.09 / share(2000, 200)})
        self.assertEqual(taken, [])
        x = s["_left_out"][0]
        self.assertEqual((x["why"], x["tried"]["bid"], x["tried"]["ask"]), ("under bar", 2000, 200))
        with mock.patch.object(payout_floor, "_sw", payout_floor.Switch(now - timedelta(hours=2), wave=None)):
            self.assertEqual(self.score({T: pd})[0], [])                  # --no-wave-rules: today's bar

    def test_a_market_the_side_caps_hold_at_zero_is_off_on_purpose(self):
        pd = 1.10 / share(13500, 1350) * 1.0001
        taken, s = self.score({T: pd}, SIDE_CAPS=[("KXFOOPRIMARY", 0.0, 0)])
        self.assertEqual((s["skipped"]["under bar"], s["skipped"]["off on purpose"]), (0, 1))
        x = s["_left_out"][0]
        self.assertEqual((x["why"], x["caps"]), ("off on purpose", {"bid": 0, "ask": 0}))
        self.assertNotIn("clears", x)
        # one side capped at 0 and the other free: under the bar, judged on the free side
        taken, s = self.score({T: 0.5}, SIDE_CAPS=[("KXFOOPRIMARY", 90.01, 0)])
        self.assertEqual((s["skipped"]["under bar"], s["skipped"].get("off on purpose", 0)), (1, 0))
        self.assertEqual(s["_left_out"][0]["tried"]["ask"], 0)
        # the count is the same without the file; nothing is named
        taken, s = self.score({T: pd}, SIDE_CAPS=[("KXFOOPRIMARY", 0.0, 0)], LEFT_OUT=None)
        self.assertEqual(s["skipped"]["off on purpose"], 1)
        self.assertNotIn("_left_out", s)

    def test_what_clears_stops_at_its_time_budget(self):
        pd = 1.10 / share(13500, 1350) * 1.0001
        taken, s = self.score({T: pd, T2: pd}, LEFT_OUT_CLEARS_SEC=0.0)
        self.assertEqual([("clears" in x) for x in s["_left_out"]], [False, False])
        self.assertEqual(len(s["_left_out"]), 2)                 # still named

    def test_clears_at_finds_the_smallest_quarter_step(self):
        rate = lambda sb, sa: (sb + sa) / 600 * 0.25           # noqa: E731  x M projects 0.25 M in 24 h
        size_at = lambda x: (int(300 * x), int(300 * x))         # noqa: E731
        usd_at = lambda sb, sa: (sb + sa) * 0.5                  # noqa: E731
        with mock.patch.object(ps, "BAR", 1.10):
            self.assertEqual(ps.clears_at(rate, size_at, usd_at, 24.0), {"x": 4.5, "bid": 1350, "ask": 1350,
                                                                           "usd": 1350.0, "proj": 1.125})
            self.assertEqual(ps.clears_at(rate, size_at, usd_at, 24.0, x0=4.3)["x"], 4.5)   # off a quarter step
            self.assertEqual(ps.clears_at(rate, size_at, usd_at, 12.0)["x"], 9.0)          # half the hours left
            flat = lambda sb, sa: min(0.5, rate(sb, sa))         # noqa: E731
            got = ps.clears_at(flat, size_at, usd_at, 24.0, top=64.0)
            self.assertEqual((got["x"], got["proj"], got["bid"]), (None, 0.5, 19200))

    def test_held_over_budget_are_named_with_the_raise_that_lists_them(self):
        # Jack 2026-12-09, of "... 13 mkts denied, 2 held over budget": "why 15 not quoting", then "yes fix
        # both": the pass names the markets that cleared the bar but found no room, best ROI first, at the
        # size it judged them at, and the smallest raise of the wave's budget that lists them all
        pds = {T: 50.0, T2: 20.0}
        taken, s = self.score(pds, OWN_BUDGET=0.0)
        self.assertEqual(len(taken), 2)
        best = [x["t"] for x in sorted(taken, key=lambda x: -x["roi"])]
        self.assertEqual(best, [T2, T])       # T2 clears only at its cheap tier (2,000 on the 1c bid): better ROI
        c = {x["t"]: x["coll"] for x in taken}
        j = {x["t"]: x["judged"] for x in taken}
        self.assertEqual((s["_held_out"], s["_budget"]["more"]), ([], 0.0))
        b = min(c.values()) - 1.0                     # room for neither
        taken, s = self.score(pds, BUDGET=b, OWN_BUDGET=0.0)
        self.assertEqual(taken, [])
        h = s["_held_out"]
        self.assertEqual([x["t"] for x in h], best)
        self.assertEqual((h[0]["usd"], (h[0]["bid"], h[0]["ask"])), (round(c[T2], 2), j[T2]))
        self.assertEqual(j[T2], (2000, 200))                                  # the size judged, not the x1 base
        self.assertEqual((h[1]["hrs"], h[1]["relit"]), (24.0, False))
        self.assertGreater(h[0]["usd_day"] / h[0]["usd"], h[1]["usd_day"] / h[1]["usd"])
        bud = s["_budget"]
        self.assertAlmostEqual(bud["more"], c[T] + c[T2] - b, places=2)
        self.assertAlmostEqual(bud["held_usd"], c[T] + c[T2], places=2)
        # the raise is exact: that much more lists both, a little less leaves one held
        taken, s = self.score(pds, BUDGET=b + bud["more"] + 0.01, OWN_BUDGET=0.0)
        self.assertEqual((len(taken), s["_held_out"]), (2, []))
        taken, s = self.score(pds, BUDGET=b + bud["more"] - 0.05, OWN_BUDGET=0.0)
        self.assertEqual(len(s["_held_out"]), 1)
        # room for the best only: it is taken, the other named, and the raise counts what this pass took
        taken, s = self.score(pds, BUDGET=c[T2] + 1.0, OWN_BUDGET=0.0)
        self.assertEqual(([x["t"] for x in taken], [x["t"] for x in s["_held_out"]]), ([T2], [T]))
        self.assertAlmostEqual(s["_budget"]["more"], c[T] - 1.0, places=2)
        self.assertAlmostEqual(s["_budget"]["used"], c[T2], places=2)
        # under the wave's OWN budget (the shared one full): a raise moves both by the same $
        o = c[T] - 1.0
        taken, s = self.score(pds, BUDGET=0.0, OWN_BUDGET=o)
        more = s["_budget"]["more"]
        self.assertAlmostEqual(more, c[T] + c[T2] - o, places=2)
        taken, s = self.score(pds, BUDGET=more + 0.01, OWN_BUDGET=o + more + 0.01)
        self.assertEqual((len(taken), s["_held_out"]), (2, []))
        # no file: nothing named
        taken, s = self.score(pds, BUDGET=b, OWN_BUDGET=0.0, LEFT_OUT=None)
        self.assertNotIn("_held_out", s)

    def test_the_file_carries_the_held_and_the_budget(self):
        now = datetime(2026, 12, 9, 6, 46, 40, tzinfo=timezone.utc)
        with mock.patch.multiple(ps, LEFT_OUT=self.out, SERIES_PREFIXES=["KXRPRESPRIMARY"]):
            ps.write_left_out([], {"under bar": 0}, now, [{"t": "KXA-1", "usd": 10.0}], {"more": 5.0})
        doc = json.load(open(self.out, encoding="utf-8"))
        self.assertEqual((doc["held"], doc["budget"]), ([{"t": "KXA-1", "usd": 10.0}], {"more": 5.0}))
        # the scan's own step: the names leave the summary (last_scan.json) and go to the file
        summary = {"skipped": {"under bar": 1}, "_left_out": [{"t": "KXB-1", "why": "under bar"}],
                   "_held_out": [{"t": "KXC-1", "usd": 20.0}], "_budget": {"more": 7.0}}
        with mock.patch.multiple(ps, LEFT_OUT=self.out, SERIES_PREFIXES=["KXRPRESPRIMARY"]):
            ps.left_out_file(summary, now)
        doc = json.load(open(self.out, encoding="utf-8"))
        self.assertEqual((doc["markets"], doc["held"], doc["budget"]),
                         ([{"t": "KXB-1", "why": "under bar"}], [{"t": "KXC-1", "usd": 20.0}], {"more": 7.0}))
        self.assertEqual(summary, {"skipped": {"under bar": 1}})
        summary = {"_held_out": [{"t": "KXC-1"}], "_budget": {}}
        with mock.patch.object(ps, "LEFT_OUT", None):
            ps.left_out_file(summary, now)
        self.assertEqual(summary, {})

    def test_the_file_is_swapped_in_whole(self):
        now = datetime(2026, 12, 8, 13, 17, 30, tzinfo=timezone.utc)
        with mock.patch.multiple(ps, LEFT_OUT=self.out, SERIES_PREFIXES=["KXDPRESPRIMARY"]):
            ps.write_left_out([{"t": "KXA-1", "why": "under bar"}], {"under bar": 1}, now)
        doc = json.load(open(self.out, encoding="utf-8"))
        self.assertEqual(doc, {"at": "2026-12-08T13:17:30Z", "bar": ps.BAR, "series": ["KXDPRESPRIMARY"],
                               "skipped": {"under bar": 1}, "markets": [{"t": "KXA-1", "why": "under bar"}]})
        self.assertEqual(os.listdir(self.d), [os.path.basename(self.out)])     # no .tmp left


if __name__ == "__main__":
    unittest.main()
