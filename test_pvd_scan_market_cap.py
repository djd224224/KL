"""pvd_scan.py judges and counts a market at no more than the bot's MARKET $ CAP (Jack 2026-12-18:
"Yes", to "build the scan fix, so it judges and counts each market at no more than the bot's $2,500
cap"). At the 12/18 05:00Z relight of the 2028 Democratic primaries ten markets were judged at their
relight carry on a 5-6c book -- 153k-346k contracts, $9k-$21k each -- and held over the wave's $2M
budget, while the bot adds $2,500 a market at most: the wave's live entries, charged $1,999,178,
could add $1,409,394. No network: the reads are stubbed."""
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

T = "KXFOOPRIMARY-28CO-ABES"
OTHER = "KXFOOPRIMARY-28ID-ABES"
# a 1c bid behind 5,000 and the ask at 2c (NO bid 98: 98c a contract). The bank max 300, x10 on the
# 1c bid: carried at x5 it lists 15,000 / 1,500 -- $150 + $1,470 = $1,620 at risk.
YES, NO = [(1, 5000.0)], [(98, 3000.0)]
WAVE = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True, CHEAP_TIERS=[(2.0, 10.0), (5.0, 5.0)],
            MAX_MULT=1.0, MULT_BASE=300)
CARRIED = (15000, 1500)
CUT_600 = (5555, 555)          # $600 / $1,620 = 0.37037: floor(15,000 x) / floor(1,500 x) = $599.45
CUT_300 = (2780, 277)          # the hard file's 5,555 / 555 ($599.45) cut again to $300: $299.26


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
    e = {"added": "scan 2026-12-18T05:06Z (relit; ROI 0.1%/day)", "stop": later, "coll_usd": coll}
    if uc:
        e["usd_cap"] = uc
    return e


class MarketCap(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pvdscan_mcap_")
        self.capf = os.path.join(self.d, "cap_usd_w.json")
        self.multf = os.path.join(self.d, "size_mult_w.json")
        self.left = os.path.join(self.d, "left_out.json")
        with open(self.capf, "w", encoding="utf-8") as fh:
            json.dump({"KXFOOPRIMARY": 600}, fh)
        with open(self.multf, "w", encoding="utf-8") as fh:
            json.dump({T: 5}, fh)

    def score(self, pd, L=None, **env):
        now = datetime.now(timezone.utc)
        cands = {T: {"start": now - timedelta(hours=1), "end": now + timedelta(hours=24), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False}}
        mk = {"ticker": T, "event_ticker": "KXFOOPRIMARY-28CO", "status": "active", "last_price_dollars": None}
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=1e9, OWN_BUDGET=0.0, SERIES_TIERS={}, TIER_SKIP=set(), CARRY=True, USD_MAX={},
                     MULT_FILE=self.multf, CAP_FILE=None, CAP_STEP=False, HARD_CUT=True,
                     SIDE_MULTS={}, COST_MULTS={}, HELD={}, HELD_RELIST=True, SIDE_CAPS=[], LEFT_OUT=None,
                     MARKET_CAP=600.0)
        knobs.update(WAVE)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=lambda path, params=None: ({"markets": [mk]} if path == "/markets"
                                                                     else book(YES, NO)), **knobs), \
                mock.patch.object(ps.time, "sleep", lambda s: None), mock.patch.object(ps, "log", lambda *a, **k: None):
            taken = ps.score_and_pick(_Client(), cands, L or {}, now, summary)
        return taken, summary

    def test_a_carried_market_over_the_cap_is_judged_and_counted_at_the_cap(self):
        pd = 1.10 / share(*CUT_600) * 1.5
        taken, s = self.score(pd)
        x = taken[0]
        # the carry and its multiple as before (the tune multiplies, the bot cuts), judged at the cap
        self.assertEqual((x["mult"], x["sized"], x["mcap"], x["judged"]), (5.0, CARRIED, CUT_600, CUT_600))
        self.assertTrue(x["carried"])
        self.assertEqual(x["mcap_from"], (15000, 1500, 1620.0))
        self.assertAlmostEqual(x["coll"], 599.45)
        self.assertLessEqual(x["coll"], 600.0)
        self.assertAlmostEqual(x["proj"], share(*CUT_600) * pd)
        self.assertEqual((s["market_cap"], s["mcap_scored"], s["mcap_taken"], s["mcap_under_bar"],
                          s["taken_collateral"]), (600.0, 1, 1, 0, 599.45))

    def test_clearing_the_bar_only_above_the_cap_is_left_out_and_counted(self):
        pd = 1.10 / share(*CUT_600) * 0.9
        self.assertGreaterEqual(share(*CARRIED) * pd, 1.10)          # the carried size would clear
        taken, s = self.score(pd)
        self.assertEqual((taken, s["skipped"]["under bar"], s["mcap_under_bar"]), ([], 1, 1))
        # under the bar even at the carried size: not counted as "only once cut"
        taken, s = self.score(1.10 / share(*CARRIED) * 0.9)
        self.assertEqual((taken, s["skipped"]["under bar"], s["mcap_under_bar"]), ([], 1, 0))

    def test_a_market_under_the_cap_is_not_cut(self):
        pd = 1.10 / share(*CUT_600) * 1.5
        for cap in (1620.0, 2500.0):                                  # at the cap exactly: it fits
            taken, s = self.score(pd, MARKET_CAP=cap)
            x = taken[0]
            self.assertEqual((x["sized"], x["mcap"], x["mcap_from"], s["mcap_taken"]), (CARRIED, None, None, 0))
            self.assertAlmostEqual(x["coll"], 1620.0)
            self.assertAlmostEqual(x["proj"], share(*CARRIED) * pd)

    def test_off(self):
        pd = 1.10 / share(*CUT_600) * 0.9
        taken, s = self.score(pd, MARKET_CAP=0.0)
        x = taken[0]
        self.assertEqual((x["sized"], x["mcap"], s["mcap_taken"], s["market_cap"]), (CARRIED, None, 0, 0.0))
        self.assertAlmostEqual(x["coll"], 1620.0)

    def test_a_series_own_cap_is_the_one_judged_at(self):
        pd = 1.10 / share(*CUT_600) * 1.5
        env = {k: v for k, v in os.environ.items() if k != "PVD_SCAN_MARKET_CAP"}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(ps.imm, "MARKET_USD_CAP_SERIES", {"KXFOOPRIMARY": 600.0}):
                x = self.score(pd, MARKET_CAP=300.0)[0][0]
            self.assertEqual((x["mcap"], x["judged"]), (CUT_600, CUT_600))
            with mock.patch.object(ps.imm, "MARKET_USD_CAP_SERIES", {"KXOTHER": 600.0}):
                x = self.score(pd * 2, MARKET_CAP=300.0)[0][0]
            self.assertLessEqual(x["coll"], 300.0)

    def test_it_cuts_after_the_hard_file(self):
        pd = 1.10 / share(*CUT_300) * 1.5
        taken, s = self.score(pd, CAP_FILE=self.capf, CAP_STEP=True, MARKET_CAP=300.0)
        x = taken[0]
        self.assertEqual((x["cut"], x["mcap"], x["mcap_from"]), (CUT_600, CUT_300, (5555, 555, 599.45)))
        self.assertAlmostEqual(x["coll"], 299.26)
        self.assertAlmostEqual(x["proj"], share(*CUT_300) * pd)
        # a file $ under the cap: the hard cut alone
        taken, _s = self.score(1.10 / share(*CUT_600) * 1.5, CAP_FILE=self.capf, CAP_STEP=True, MARKET_CAP=2500.0)
        self.assertEqual((taken[0]["cut"], taken[0]["mcap"]), (CUT_600, None))

    def test_a_stepped_level_past_the_cap_is_cut_to_it(self):
        # stepped to $900 on a $600 file: the tune lists it at $900, the bot rests $600 of it
        rec = {"lvl": 900.0, "lvl_at": "2026-12-08T10:00:00Z", "cap": 600.0, "hard": True}
        taken, _s = self.score(1.10 / share(*CUT_600) * 3, L={T: {"stop": "x", "usd_cap": rec}},
                               CAP_FILE=self.capf, CAP_STEP=True)
        x = taken[0]
        self.assertEqual(x["lvl"], 900.0)
        self.assertIsNotNone(x["mcap"])
        self.assertLessEqual(x["coll"], 600.0)
        self.assertGreater(x["coll"], 598.0)
        self.assertGreater(x["mcap_from"][2], 880.0)

    def test_a_live_entry_counts_at_no_more_than_the_cap_toward_the_budget(self):
        pd = 1.10 / share(*CARRIED) * 1.5
        # another state listed before the fix, judged at $20,790 (CO-ABES, 12/18): the bot adds $2,500
        L = {OTHER: live(20790.0)}
        taken, s = self.score(pd, L=L, BUDGET=4500.0, MARKET_CAP=2500.0)
        self.assertEqual(([x["t"] for x in taken], s["scan_collateral_live"]), ([T], 2500.0))
        # counted at its stored $ (the old count): over the budget
        taken, s = self.score(pd, L=L, BUDGET=4500.0, MARKET_CAP=0.0)
        self.assertEqual((taken, s["scan_collateral_live"], s["over_budget"]), ([], 20790.0, 1))

    def test_the_held_list_asks_for_the_capped_dollars(self):
        # held over budget: the raise that lists it is its capped $, not the size above it
        taken, s = self.score(1.10 / share(*CUT_600) * 1.5, L={OTHER: live(500.0)}, BUDGET=1000.0,
                              LEFT_OUT=self.left)
        self.assertEqual(taken, [])
        self.assertEqual([(h["t"], h["bid"], h["ask"], h["usd"]) for h in s["_held_out"]], [(T, 5555, 555, 599.45)])
        self.assertAlmostEqual(s["_budget"]["more"], 500.0 + 599.45 - 1000.0)

    def test_what_clears_is_searched_at_the_sizes_the_bot_rests(self):
        pd = 1.10 / share(*CUT_600) * 0.9
        taken, s = self.score(pd, LEFT_OUT=self.left)
        x = s["_left_out"][0]
        self.assertEqual((taken, x["why"], x["market_cap"]), ([], "under bar", 600.0))
        self.assertEqual((x["tried"]["bid"], x["tried"]["ask"]), CUT_600)
        self.assertIsNone(x["clears"]["x"])                    # no size the bot rests clears it
        self.assertLessEqual(x["clears"]["bid"] * 1 / 100 + x["clears"]["ask"] * 98 / 100, 600.0)
        self.assertLess(x["clears"]["proj"], 1.10)
        # with the cap off the same market clears at its carried size
        taken, s = self.score(pd, LEFT_OUT=self.left, MARKET_CAP=0.0)
        self.assertEqual([t["t"] for t in taken], [T])

    def test_the_entry_says_it_was_judged_at_the_cap(self):
        pd = 1.10 / share(*CUT_600) * 1.5
        taken, _s = self.score(pd)
        self.assertEqual((taken[0]["mcap"], taken[0]["mcap_from"]), (CUT_600, (15000, 1500, 1620.0)))
        with open(ps.__file__, encoding="utf-8") as fh:
            self.assertIn('e["scan_market_cap"] = ', fh.read())


class MarketCut(unittest.TestCase):
    def test_cut(self):
        self.assertEqual(ps.market_cut(15000, 1500, 1, 98, 600.0), (CUT_600, 1620.0))
        self.assertIsNone(ps.market_cut(15000, 1500, 1, 98, 1620.0))           # fits exactly
        self.assertIsNone(ps.market_cut(15000, 1500, 1, 98, 0.0))              # off
        self.assertIsNone(ps.market_cut(0, 0, 1, 98, 600.0))
        # one side quoted: the other is left as it is and not counted
        self.assertEqual(ps.market_cut(346500, 300, 6, None, 2500.0), ((41666, 300), 20790.0))
        self.assertEqual(ps.market_cut(300, 5000, None, 99, 2500.0), ((300, 2525), 4950.0))
        self.assertIsNone(ps.market_cut(300, 999999, 6, None, 2500.0))
        # a sub-cent reference (0.2c a contract)
        self.assertEqual(ps.market_cut(2_000_000, 0, 0.2, None, 2500.0), ((1_250_000, 0), 4000.0))

    def test_never_over_the_cap(self):
        for sb, sa, cb, ca in ((346500, 3000, 6, 94), (153000, 0, 6.3, 93.7), (7, 9, 55, 45), (99999, 99999, 1, 99),
                               (41667, 0, 6, 94), (3, 2600, 0.4, 96.5)):
            for cap in (2500.0, 600.0, 2.0):
                m = ps.market_cut(sb, sa, cb, ca, cap)
                b, a = m[0] if m else (sb, sa)
                self.assertLessEqual(b * cb / 100 + a * ca / 100, cap + 1e-6 if m else 1e18, (sb, sa, cb, ca, cap))
                self.assertTrue(0 <= b <= sb and 0 <= a <= sa)

    def test_the_default_cap_is_read_at_call_time(self):
        with mock.patch.object(ps, "MARKET_CAP", 600.0):
            self.assertEqual(ps.market_cut(15000, 1500, 1, 98)[0], CUT_600)
        with mock.patch.object(ps, "MARKET_CAP", 0.0):
            self.assertIsNone(ps.market_cut(15000, 1500, 1, 98))


class EntryCollAtTheCap(unittest.TestCase):
    def test_counts(self):
        with mock.patch.multiple(ps, HARD_CUT=True, MARKET_CAP=2500.0):
            self.assertEqual(ps.entry_coll({"coll_usd": 20790}), 2500.0)
            self.assertEqual(ps.entry_coll({"coll_usd": 2500.01}), 2500.0)
            self.assertEqual(ps.entry_coll({"coll_usd": 866}), 866.0)
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0)), 2250.0)             # its file $, under the cap
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0, lvl=4500.0)), 2500.0)  # a step past the cap
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap="bad")), 2500.0)
            self.assertEqual(ps.entry_coll({"coll_usd": "bad"}), 0.0)
            self.assertEqual(ps.entry_coll({}), 0.0)
        with mock.patch.multiple(ps, HARD_CUT=False, MARKET_CAP=2500.0):
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0)), 2500.0)
        with mock.patch.multiple(ps, HARD_CUT=True, MARKET_CAP=0.0):
            self.assertEqual(ps.entry_coll({"coll_usd": 20790}), 20790.0)
            self.assertEqual(ps.entry_coll(live(6525.0, hard=True, cap=2250.0, lvl=4500.0)), 4500.0)

    def test_a_series_own_cap(self):
        """Jack 2026-12-18: $5,000 on the FX and Treasury after-events strikes only; FX $6,000 since 12/19"""
        fx, gold = "KXEURUSDEVENT-23DEC261100-T10475", "KXGOLDEVENT-23DEC261100-T4400"
        env = {k: v for k, v in os.environ.items() if k != "PVD_SCAN_MARKET_CAP"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.multiple(ps, HARD_CUT=True, MARKET_CAP=2500.0):
            self.assertEqual((ps.market_cap_of(fx), ps.market_cap_of(gold), ps.market_cap_of("")),
                             (6000.0, 2500.0, 2500.0))
            self.assertEqual(ps.market_cap_of("KX10YRRATEEVENT-14JAN270845-T485"), 5000.0)
            self.assertEqual(ps.entry_coll({"coll_usd": 20790}, fx), 6000.0)
            self.assertEqual(ps.entry_coll({"coll_usd": 20790}, gold), 2500.0)
            now = datetime.now(timezone.utc)
            with mock.patch.multiple(ps, OWN_SERIES=("KXEURUSDEVENT", "KXGOLDEVENT"), SERIES_PREFIXES=None):
                self.assertEqual(ps.own_live_collateral({fx: live(20790.0), gold: live(20790.0)}, now, {}), 8500.0)
            with mock.patch.object(ps, "MARKET_CAP", 0.0):
                self.assertEqual(ps.market_cap_of(fx), 0.0)                       # off is off everywhere
            with mock.patch.dict(os.environ, {"PVD_SCAN_MARKET_CAP": "1500"}), mock.patch.object(ps, "MARKET_CAP", 1500.0):
                self.assertEqual(ps.market_cap_of(fx), 1500.0)                    # the scan's own override: every market

    def test_own_live_collateral_counts_the_cap(self):
        now = datetime.now(timezone.utc)
        L = {T: live(20790.0), OTHER: live(9180.0), "KXFOOPRIMARY-28MD-RWAR": live(866.0), "KXBAR-1": live(20790.0)}
        with mock.patch.multiple(ps, OWN_SERIES=("KXFOOPRIMARY",), SERIES_PREFIXES=None, MARKET_CAP=2500.0):
            self.assertEqual(ps.own_live_collateral(L, now, {}), 5866.0)
        with mock.patch.multiple(ps, OWN_SERIES=("KXFOOPRIMARY",), SERIES_PREFIXES=None, MARKET_CAP=0.0):
            self.assertEqual(ps.own_live_collateral(L, now, {}), 30836.0)


class TheKnob(unittest.TestCase):
    def cap(self, env, bot=2500.0):
        with mock.patch.dict(os.environ, env), mock.patch.object(ps.imm, "MARKET_USD_CAP", bot):
            if "PVD_SCAN_MARKET_CAP" not in env:
                os.environ.pop("PVD_SCAN_MARKET_CAP", None)
            return ps._market_cap()

    def test_it_is_the_bots_own_cap_unless_set_here(self):
        self.assertEqual(self.cap({}), 2500.0)
        self.assertEqual(self.cap({}, bot=5000.0), 5000.0)            # a cap Jack raises is read, not copied
        self.assertEqual(self.cap({}, bot=0.0), 0.0)                  # the bot's off: off here
        self.assertEqual(self.cap({"PVD_SCAN_MARKET_CAP": "0"}), 0.0)
        self.assertEqual(self.cap({"PVD_SCAN_MARKET_CAP": "1500"}), 1500.0)
        self.assertEqual(self.cap({"PVD_SCAN_MARKET_CAP": " "}), 2500.0)
        self.assertEqual(self.cap({"PVD_SCAN_MARKET_CAP": "bad"}), 2500.0)
        self.assertEqual(self.cap({"PVD_SCAN_MARKET_CAP": "-5"}), 0.0)

    def test_the_module_reads_the_bots_live_default(self):
        self.assertEqual(imm.MARKET_USD_CAP, 2500.0)                  # Jack 12/10: "Yes, $2,500"
        if not os.environ.get("PVD_SCAN_MARKET_CAP", "").strip():
            self.assertEqual(ps.MARKET_CAP, imm.MARKET_USD_CAP)


if __name__ == "__main__":
    unittest.main()
