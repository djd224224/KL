"""pvd_scan.py judges a market on the wave's HARD $ file at the level its tune lists it at (Jack
2026-12-06, on the 2028 wave's D primaries the 12/11 renewal would leave dark: "why deny them based
on $1k when they step up to 2.5k in actuality", then "yes, build it. raise to 1.5k"): the file $ caps
the $ step past scan_max_mult, a stepped market is judged AT its level, and a relit entry keeps the
level. No network: the reads are stubbed."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
import json
import os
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
sys.modules.update(_stubs)

T = "KXFOOPRIMARY-28XX-ABC"
# a long shot: a 1c bid behind 5,000, the ask at 2c (NO bid 98: 98c a contract). At the bank max 300,
# x10 on the 1c bid: x multiple M rests 3,000M / 300M, $324M at the touch.
YES, NO = [(1, 5000.0)], [(98, 3000.0)]
WAVE = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True, CHEAP_TIERS=[(2.0, 10.0), (5.0, 5.0)],
            MAX_MULT=2.0, MULT_BASE=300)
REC = {"lvl": 2500.0, "lvl_at": "2026-12-05T10:00:00Z", "lvl_why": "stepped", "steps": 2, "cap": 1500.0}


def book(yes, no):
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in yes],
                             "no_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in no]}}


class _Client:
    def get(self, path, params=None):
        return {"orders": []}


def share(b, a):
    return imm.estimate_reward_share([[p, q] for p, q in YES], [[p, q] for p, q in NO],
                                     [("bid", 1, b), ("ask", 2, a)], 1000.0, 0.5, own_in_book=False)[0]


class HardLevel(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pvdscan_level_")
        self.capf = os.path.join(self.d, "cap_usd_w.json")
        self.caps({"KXFOOPRIMARY": 1500})

    def caps(self, c):
        with open(self.capf, "w", encoding="utf-8") as fh:
            json.dump(c, fh)

    def score(self, pd, L=None, **env):
        now = datetime.now(timezone.utc)
        cands = {T: {"start": now - timedelta(hours=1), "end": now + timedelta(hours=24), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False}}
        mk = {"ticker": T, "event_ticker": "KXFOOPRIMARY-28XX", "status": "active", "last_price_dollars": None}
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=1e9, SERIES_TIERS={}, TIER_SKIP=set(), CARRY=False, USD_MAX={},
                     MULT_FILE=os.path.join(self.d, "size_mult_w.json"), CAP_FILE=self.capf, CAP_STEP=True,
                     SIDE_MULTS={}, COST_MULTS={}, HELD={}, HELD_RELIST=True)
        knobs.update(WAVE)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=lambda path, params=None: ({"markets": [mk]} if path == "/markets"
                                                                     else book(YES, NO)), **knobs), \
                mock.patch.object(ps.time, "sleep", lambda s: None), mock.patch.object(ps, "log", lambda *a, **k: None):
            taken = ps.score_and_pick(_Client(), cands, L or {}, now, summary)
        return taken, summary

    def old(self, **uc):
        return {T: {"stop": "2026-12-04T05:00:00Z", "size": 200,
                    "usd_cap": dict(REC, hard=True, period="2026-11-27T05:00:00Z", since="x",
                                    pre={"bid_size": 9000}, set={"bid_size": 30000}, usd=900.0, why="w", **uc)}}

    def test_the_file_dollar_caps_the_step_past_scan_max_mult(self):
        # clears at x4.5 ($1,458), not x4.25
        self.assertLess(share(12750, 1275), share(13500, 1350) / 1.0001)
        pd = 1.10 / share(13500, 1350) * 1.0001
        # before: only the series' scan_usd_max, $1,000 -> x3 ($972), under the bar
        taken, s = self.score(pd, CAP_FILE=None, USD_MAX={"KXFOOPRIMARY": 1000.0})
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        # its file's $1,500, with or without the series' $1,000
        for usd_max in ({}, {"KXFOOPRIMARY": 1000.0}):
            taken, s = self.score(pd, USD_MAX=usd_max)
            x = taken[0]
            self.assertEqual((x["mult"], x["sized"], x["usd"], x["lvl"]), (4.5, (13500, 1350), 1458.0, None))
            self.assertEqual((s["usd_sized_taken"], s["lvl_taken"], s["sized_taken"]), (1, 0, 0))
        # a ticker's $ over its series'
        self.caps({T: 1000, "KXFOOPRIMARY": 5000})
        taken, _s = self.score(pd)
        self.assertEqual(taken, [])
        # not on the file: nothing
        self.caps({"KXBARPRIMARY": 5000})
        taken, _s = self.score(pd)
        self.assertEqual(taken, [])
        # no multiples file: no $ step, as with scan_usd_max
        self.caps({"KXFOOPRIMARY": 1500})
        taken, _s = self.score(pd, MULT_FILE=None)
        self.assertEqual(taken, [])

    def test_a_side_on_the_markets_own_cap_is_out_of_its_level_and_its_cut(self):
        # TICKER:C:N (Jack 2026-12-26: "Do 2"): the tune sizes the bid to the level as if the ask were off
        for L, want in ((self.old(), 250000), (None, 100)):        # its $2,500 level; its file's $1 cut (of $2)
            if L is None:
                self.caps({"KXFOOPRIMARY": 1})
            got = []
            for caps in ([("ALL", 90.01, 0)], [("ALL", 90.01, 0), (T, 50.0, 700)]):
                taken, _s = self.score(1e6, L=L, SIDE_CAPS=caps, HARD_CUT=True)
                x = taken[0]
                got.append(x.get("cut") or x["sized"])
            self.assertEqual((got[0][1], got[1][1]), (0, 700), got)
            self.assertEqual(got[0][0], got[1][0], got)
            self.assertEqual(got[1][0], want)                                  # (1c bids)

    def test_a_stepped_market_is_judged_at_its_level(self):
        # $2,500 from x1 (3,000 / 300, $324): x 2500/324 -> 23,148 / 2,314 ($2,499.20)
        sized = (23148, 2314)
        self.assertLess(share(13500, 1350), share(*sized) / 1.0001)
        pd = 1.10 / share(*sized) * 1.0001
        # the level not counted (the wave doesn't step): its file's $1,500 at most, under the bar
        taken, s = self.score(pd, L=self.old(), CAP_STEP=False)
        self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        taken, s = self.score(pd, L=self.old())
        x = taken[0]
        self.assertEqual((x["lvl"], x["sized"], x["mult"], x["usd"], x["tiered"]), (2500.0, sized, 1.0, None, None))
        self.assertEqual(x["lvl_rec"], REC)                       # the level's record, as the tune carries it
        self.assertAlmostEqual(x["coll"], 23148 * 1 / 100 + 2314 * 98 / 100)
        self.assertAlmostEqual(x["proj"], share(*sized) * pd)
        self.assertEqual((s["lvl_taken"], s["lvl_under_bar"], s["sized_taken"], s["usd_sized_taken"]), (1, 0, 0, 0))
        # under the bar even at its level: left out, and counted
        taken, s = self.score(pd * 0.9, L=self.old())
        self.assertEqual((taken, s["lvl_under_bar"], s["skipped"]["under bar"]), ([], 1, 1))

    def test_judged_at_its_level_even_when_a_smaller_size_clears(self):
        pd = 1.10 / share(200, 200) * 1.5                          # clears at the flat 200 a side
        taken, _s = self.score(pd, L=self.old())
        x = taken[0]
        self.assertEqual((x["lvl"], x["sized"]), (2500.0, (23148, 2314)))
        self.assertAlmostEqual(x["proj"], share(23148, 2314) * pd)

    def test_a_level_under_the_file_dollar_is_judged_at_the_file_dollar(self):
        pd = 1.10 / share(200, 200) * 1.5
        taken, _s = self.score(pd, L={T: {"stop": "x", "usd_cap": dict(REC, lvl=1000.0, hard=True)}})
        x = taken[0]
        # $1,500 from $324: x 4.6296 -> 13,888 / 1,388
        self.assertEqual((x["lvl"], x["sized"]), (1500.0, (13888, 1388)))
        self.assertEqual(x["lvl_rec"]["lvl"], 1000.0)               # the record as it was: the tune takes the max

    def test_an_own_size_or_paced_level_is_not_a_hard_one(self):
        pd = 1.10 / share(23148, 2314) * 1.0001
        for uc in ({"lvl": 2500.0, "own": True, "period": "p"}, {"lvl": 2500.0, "lvl_at": "x", "period": "p"}):
            taken, s = self.score(pd, L={T: {"stop": "x", "usd_cap": uc}})
            self.assertEqual((taken, s["skipped"]["under bar"]), ([], 1))
        self.assertEqual(ps.hard_level(T, {"KXFOOPRIMARY": 1500.0}, {"usd_cap": {"lvl": 2500.0, "own": True}}),
                         (1500.0, None, None))
        with mock.patch.object(ps, "CAP_STEP", True):
            self.assertEqual(ps.hard_level(T, {"KXFOOPRIMARY": 1500.0}, {"usd_cap": {"lvl": "bad", "cap": 1}}),
                             (1500.0, None, None))
            self.assertEqual(ps.hard_level(T, {}, {"usd_cap": dict(REC, hard=True)}), (None, None, None))

    def test_a_held_market_under_the_bar_at_its_level_is_relisted_without_it(self):
        pd = 1.10 / share(23148, 2314) * 0.9
        taken, s = self.score(pd, L=self.old(), HELD={T: -200.0})
        x = taken[0]
        self.assertEqual((x["held"], x["lvl"]), (-200.0, 2500.0))
        e = {}
        ps.keep_level(e, x, "2026-12-11T05:00Z")
        self.assertNotIn("usd_cap", e)
        self.assertIn("WITHOUT its level", e["scan_level"])

    def test_the_relit_entry_keeps_the_level(self):
        x = {"lvl": 2500.0, "sized": (23148, 2314), "proj": 1.12, "held": None, "lvl_rec": dict(REC)}
        e = {"size": 200}
        ps.keep_level(e, x, "2026-12-11T05:00Z")
        self.assertEqual(e["usd_cap"], REC)                          # no "period": the tune's new period
        self.assertIsNot(e["usd_cap"], x["lvl_rec"])
        self.assertIn("$2,500", e["scan_level"])

    def test_the_cap_file_read(self):
        self.assertEqual(ps.load_cap_file(self.capf), {"KXFOOPRIMARY": 1500.0})
        bad = os.path.join(self.d, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{nope")
        with mock.patch.object(ps, "log", lambda *a, **k: None):
            self.assertEqual(ps.load_cap_file(bad), {})
            self.assertEqual(ps.load_cap_file(os.path.join(self.d, "missing.json")), {})
        with mock.patch.object(ps, "CAP_FILE", None):
            self.assertEqual(ps.load_cap_file(), {})

    def test_off(self):
        pd = 1.10 / share(23148, 2314) * 1.0001
        taken, s = self.score(pd, L=self.old(), CAP_FILE=None)
        self.assertEqual((taken, s["lvl_taken"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
