"""pvd_scan.py judges and counts a market on the wave's HARD $ file at the file $ the tune cuts it to
(Jack 2026-12-08: "Fix the scan"). At the 12/08 20:01 ET crypto relight 136 new BTC strikes were
judged at their relight carry, 7,500 a side (~$6.5k each), so 61 filled the wave's own $400k budget
and 75 were held over budget, while the tune listed every one at its $2,250 file $ (~2,600 a side).
Now a market with no level of its own is judged and counted at most at its file $, and a live entry
the tune cuts by its listing counts at that $ toward the budgets. No network: the reads are stubbed."""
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

T = "KXFOOEVENT-26DEC11-T100"
OTHER = "KXFOOEVENT-26DEC11-T200"
# a 1c bid behind 5,000 and the ask at 2c (NO bid 98: 98c a contract). The bank max 300, x10 on the
# 1c bid: carried at x5 it lists 15,000 / 1,500 -- $150 + $1,470 = $1,620 at the touch.
YES, NO = [(1, 5000.0)], [(98, 3000.0)]
WAVE = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True, CHEAP_TIERS=[(2.0, 10.0), (5.0, 5.0)],
            MAX_MULT=1.0, MULT_BASE=300)
CARRIED = (15000, 1500)
CUT_600 = (5555, 555)          # $600 / $1,620 = 0.37037: floor(15,000 x) / floor(1,500 x) = $599.45


def book(yes, no):
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in yes],
                             "no_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in no]}}


class _Client:
    def get(self, path, params=None):
        return {"orders": []}


def share(b, a):
    return imm.estimate_reward_share([[p, q] for p, q in YES], [[p, q] for p, q in NO],
                                     [("bid", 1, b), ("ask", 2, a)], 1000.0, 0.5, own_in_book=False)[0]


def live(coll, **uc):
    later = (datetime.now(timezone.utc) + timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    e = {"added": "scan 2026-12-09T01:03Z (new; ROI 0.1%/day)", "stop": later, "coll_usd": coll}
    if uc:
        e["usd_cap"] = uc
    return e


class HardCut(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pvdscan_hardcut_")
        self.capf = os.path.join(self.d, "cap_usd_w.json")
        self.multf = os.path.join(self.d, "size_mult_w.json")
        self.caps({"KXFOOEVENT": 600})
        with open(self.multf, "w", encoding="utf-8") as fh:
            json.dump({T: 5}, fh)

    def caps(self, c):
        with open(self.capf, "w", encoding="utf-8") as fh:
            json.dump(c, fh)

    def score(self, pd, L=None, **env):
        now = datetime.now(timezone.utc)
        cands = {T: {"start": now - timedelta(hours=1), "end": now + timedelta(hours=24), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False}}
        mk = {"ticker": T, "event_ticker": "KXFOOEVENT-26DEC11", "status": "active", "last_price_dollars": None}
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=1e9, OWN_BUDGET=0.0, SERIES_TIERS={}, TIER_SKIP=set(), CARRY=True, USD_MAX={},
                     MULT_FILE=self.multf, CAP_FILE=self.capf, CAP_STEP=True, HARD_CUT=True,
                     SIDE_MULTS={}, COST_MULTS={}, HELD={}, HELD_RELIST=True,
                     MARKET_CAP=0.0)     # the bot's market $ cap has its own tests (test_pvd_scan_market_cap)
        knobs.update(WAVE)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=lambda path, params=None: ({"markets": [mk]} if path == "/markets"
                                                                     else book(YES, NO)), **knobs), \
                mock.patch.object(ps.time, "sleep", lambda s: None), mock.patch.object(ps, "log", lambda *a, **k: None):
            taken = ps.score_and_pick(_Client(), cands, L or {}, now, summary)
        return taken, summary

    def test_a_carried_market_over_its_file_dollar_is_judged_and_counted_at_the_cut(self):
        pd = 1.10 / share(*CUT_600) * 1.5
        taken, s = self.score(pd)
        x = taken[0]
        # the carry and its multiple as before (the tune multiplies, then cuts), judged at the cut
        self.assertEqual((x["mult"], x["sized"], x["cut"], x["cut_usd"]), (5.0, CARRIED, CUT_600, 600.0))
        self.assertTrue(x["carried"])
        self.assertEqual(x["cut_from"], (15000, 1500, 1620.0))
        self.assertAlmostEqual(x["coll"], CUT_600[0] * x["qb"] / 100 + CUT_600[1] * (100 - x["qa"]) / 100)
        self.assertLessEqual(x["coll"], 600.0)
        self.assertAlmostEqual(x["proj"], share(*CUT_600) * pd)
        self.assertEqual((s["cut_taken"], s["cut_under_bar"], s["taken_collateral"]), (1, 0, round(x["coll"], 2)))

    def test_under_the_bar_only_once_cut_is_left_out_and_counted(self):
        pd = 1.10 / share(*CUT_600) * 0.9
        self.assertGreaterEqual(share(*CARRIED) * pd, 1.10)          # the carried size would clear
        taken, s = self.score(pd)
        self.assertEqual((taken, s["skipped"]["under bar"], s["cut_under_bar"]), ([], 1, 1))
        # under the bar even at the carried size: not counted as "only once cut"
        taken, s = self.score(1.10 / share(*CARRIED) * 0.9)
        self.assertEqual((taken, s["skipped"]["under bar"], s["cut_under_bar"]), ([], 1, 0))

    def test_a_market_under_its_file_dollar_is_not_cut(self):
        self.caps({"KXFOOEVENT": 5000})
        pd = 1.10 / share(*CUT_600) * 1.5
        taken, s = self.score(pd)
        x = taken[0]
        self.assertEqual((x["sized"], x["cut"], s["cut_taken"]), (CARRIED, None, 0))
        self.assertAlmostEqual(x["proj"], share(*CARRIED) * pd)

    def test_a_market_not_on_the_file_is_not_cut(self):
        self.caps({"KXBAREVENT": 600})
        taken, _s = self.score(1.10 / share(*CUT_600) * 1.5)
        self.assertEqual((taken[0]["sized"], taken[0]["cut"]), (CARRIED, None))

    def test_a_stepped_level_is_judged_at_its_level_not_cut(self):
        rec = {"lvl": 900.0, "lvl_at": "2026-12-08T10:00:00Z", "cap": 600.0, "hard": True}
        taken, _s = self.score(1.10 / share(*CUT_600) * 1.5, L={T: {"stop": "x", "usd_cap": rec}})
        x = taken[0]
        self.assertEqual((x["lvl"], x["cut"]), (900.0, None))

    def test_off(self):
        pd = 1.10 / share(*CUT_600) * 0.9
        taken, s = self.score(pd, HARD_CUT=False)
        x = taken[0]
        self.assertEqual((x["sized"], x["cut"], s["cut_taken"]), (CARRIED, None, 0))
        # PVD_SCAN_CAP_LEVEL=0 (no cap file) leaves it as it was too
        taken, _s = self.score(pd, CAP_FILE=None)
        self.assertEqual((taken[0]["sized"], taken[0]["cut"]), (CARRIED, None))

    def test_a_live_entry_the_tune_cuts_counts_at_its_file_dollar_toward_the_budget(self):
        pd = 1.10 / share(*CUT_600) * 1.5
        # another strike listed before the fix: judged at $6,525, the tune lists it at $2,250
        L = {OTHER: live(6525.0, hard=True, cap=2250.0, set={"bid_size": 2586, "ask_size": 2586})}
        taken, s = self.score(pd, L=L, BUDGET=3000.0)
        self.assertEqual([x["t"] for x in taken], [T])
        self.assertEqual(s["scan_collateral_live"], 2250.0)
        # counted at its stored $ (the old count): over the budget
        taken, s = self.score(pd, L=L, BUDGET=3000.0, HARD_CUT=False)
        self.assertEqual((taken, s["scan_collateral_live"]), ([], 6525.0))


class EntryColl(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(ps, "MARKET_CAP", 0.0)    # the hard file alone (test_pvd_scan_market_cap: the cap)
        p.start()
        self.addCleanup(p.stop)

    def test_counts(self):
        with mock.patch.object(ps, "HARD_CUT", True):
            self.assertEqual(ps.entry_coll({"coll_usd": 6525}), 6525.0)
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0)), 2250.0)
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0, lvl=3000.0)), 3000.0)
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0, lvl=9000.0)), 6525.0)  # never above
            self.assertEqual(ps.entry_coll(live(1500.0, hard=True, cap=2250.0)), 1500.0)
            self.assertEqual(ps.entry_coll(live(6525.0, cap=1000.0)), 6525.0)          # a paced cut: released
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True)), 6525.0)          # no file $ on the record
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap="bad")), 6525.0)
            self.assertEqual(ps.entry_coll({"coll_usd": "bad"}), 0.0)
            self.assertEqual(ps.entry_coll({}), 0.0)
        with mock.patch.object(ps, "HARD_CUT", False):
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0)), 6525.0)

    def test_own_live_collateral_counts_the_cut(self):
        now = datetime.now(timezone.utc)
        L = {T: live(6525.0, hard=True, cap=2250.0), OTHER: live(6525.0, hard=True, cap=2250.0),
             "KXFOOEVENT-26DEC11-T300": live(1000.0), "KXBAREVENT-1": live(6525.0, hard=True, cap=2250.0)}
        with mock.patch.multiple(ps, OWN_SERIES=("KXFOOEVENT",), SERIES_PREFIXES=None, HARD_CUT=True):
            self.assertEqual(ps.own_live_collateral(L, now, {}), 5500.0)
        with mock.patch.multiple(ps, OWN_SERIES=("KXFOOEVENT",), SERIES_PREFIXES=None, HARD_CUT=False):
            self.assertEqual(ps.own_live_collateral(L, now, {}), 14050.0)

    def test_the_switches(self):
        for env, want in (({}, True), ({"PVD_SCAN_HARD_CUT": "0"}, False), ({"PVD_SCAN_CAP_LEVEL": "0"}, False),
                          ({"PVD_CAP_USD": "off"}, False)):
            with mock.patch.dict(os.environ, env):
                for k in ("PVD_SCAN_HARD_CUT", "PVD_SCAN_CAP_LEVEL", "PVD_CAP_USD"):
                    if k not in env:
                        os.environ.pop(k, None)
                with open(ps.__file__, encoding="utf-8") as fh:
                    src = fh.read()
                start = src.index("HARD_CUT = (")
                end = src.index("\n\n", start)
                ns = {"os": os}
                exec(src[start:end], ns)        # the knob's own line, as the module reads it at import
                self.assertEqual(ns["HARD_CUT"], want, env)


if __name__ == "__main__":
    unittest.main()
