"""pvd_scan.py judges a side whose reference sits under 1c at that exact reference (WAVE SUB-CENT
REFERENCE, Jack 2026-12-08, of "Build it: a 0.1c wave floor on 0.1c-tick markets, bot + scan, so
these bids rest at their reference?": "Yes, build it"). The 2028 relight's new D-primary books,
KXDPRESPRIMARY-28AR-JPRI at 22:2xZ 12/08: YES 1,000 at 0.1c and 100 at 0.2c under a 100-lot 1c top,
the ask 7.8c. The whole-cent reference read 0c, under the wave's 1c band, and with the over-90c ask
capped at 0 the market was "off on purpose"; the bot rests that bid at 0.2c. No network: the reads
are stubbed."""
import imm_test_sandbox  # never the live run-logs, however the tests run: BEFORE any KL import
imm_test_sandbox.install()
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
sys.modules.update(_stubs)

T = "KXFOOPRIMARY-28AR-JPRI"
# (price c, size): the exact book, as Kalshi's 4-decimal dollars
YES = [(0.1, 1000.0), (0.2, 100.0), (1.0, 100.01)]
NO = [(1.0, 30101.01), (3.0, 500.0), (12.0, 125.0), (92.2, 5000.0)]
# the 2028 wave's band and over-90c ask cap (PVD_SCAN_SIDE_CAPS ALL:90.01:0)
WAVE = dict(BAND_LO=1, BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True, CHEAP_TIERS=[],
            MAX_MULT=1.0, MULT_BASE=300, SIDE_CAPS=[("KXFOOPRIMARY", 90.01, 0)])


def book(yes, no):
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.4f}", f"{q:.2f}"] for p, q in yes],
                             "no_dollars": [[f"{p / 100:.4f}", f"{q:.2f}"] for p, q in no]}}


class _Client:
    def __init__(self, orders=()):
        self.orders = list(orders)

    def get(self, path, params=None):
        return {"orders": self.orders}


class SubcentReference(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pvdscan_subcent_")
        self.addCleanup(shutil.rmtree, self.d, True)

    def score(self, pd=50.0, yes=YES, no=NO, orders=(), mode="on", last=None, ranges=None, **env):
        now = datetime.now(timezone.utc)
        cands = {T: {"start": now - timedelta(hours=1), "end": now + timedelta(hours=24), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False}}
        mks = [{"ticker": T, "event_ticker": T.rsplit("-", 1)[0], "status": "active", "last_price_dollars": last}]
        if ranges:
            mks[0]["price_ranges"] = ranges
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=1e9, SERIES_TIERS={}, TIER_SKIP=set(), CARRY=False, USD_MAX={},
                     MULT_FILE=None, CAP_FILE=None, CAP_STEP=True, SIDE_MULTS={}, COST_MULTS={}, HELD={},
                     HELD_RELIST=True, LEFT_OUT=None)
        knobs.update(WAVE)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=lambda path, params=None: ({"markets": mks} if path == "/markets"
                                                                     else book(yes, no)), **knobs), \
                mock.patch.object(ps.time, "sleep", lambda s: None), mock.patch.object(ps, "log", lambda *a, **k: None), \
                mock.patch.object(imm, "PVD_SUBCENT_REF_MODE", mode):
            taken = ps.score_and_pick(_Client(orders), cands, {}, now, summary)
        return taken, summary

    def test_the_bid_is_judged_at_its_exact_reference(self):
        taken, s = self.score()
        self.assertEqual([x["t"] for x in taken], [T])
        x = taken[0]
        self.assertEqual((x["qb"], x["bs"], x["book"]), (0.2, 200, "1x8"))
        self.assertEqual(s["subcent_ref_sides"], 1)
        # the model: our 200 at 0.2c over the 0c bucket, behind the 100-lot 1c top; the ask capped at 0
        f, _ = imm.estimate_reward_share([[0, 1100.0], [1, 100.01]], [[1, 30101.01], [3, 500.0], [12, 125.0], [92, 5000.0]],
                                         [("bid", 0.2, 200)], 1000.0, 0.5, own_in_book=False)
        self.assertAlmostEqual(x["rate"], f * 50.0, places=6)
        self.assertAlmostEqual(x["coll"], 200 * 0.2 / 100, places=6)     # 0.2c a contract, not the 1c touch
        # switched off: the 0c reference is under the band and the capped ask leaves nothing
        taken, s = self.score(mode="off")
        self.assertEqual(taken, [])
        self.assertEqual(s["skipped"].get("off on purpose"), 1)
        self.assertEqual(s["subcent_ref_sides"], 0)
        # a band that stops above 1c does not reach it either
        taken, s = self.score(BAND_LO=3)
        self.assertEqual(taken, [])

    def test_our_own_orders_are_netted_out_exactly(self):
        """our 100 at 0.2c is not the book's: without it the reference is 0.1c"""
        o = {"client_order_id": imm.CLIENT_ORDER_PREFIX + "-1", "ticker": T, "side": "yes", "action": "buy",
             "yes_price_dollars": "0.0020", "remaining_count_fp": "100.00"}
        taken, _ = self.score(yes=[(0.1, 1000.0), (0.2, 200.0), (1.0, 100.01)], orders=[o])
        self.assertEqual(taken[0]["qb"], 0.2)          # the other 100 at 0.2c still reaches 200
        taken, _ = self.score(yes=[(0.1, 1000.0), (0.2, 100.0), (1.0, 100.01)], orders=[o])
        self.assertEqual(taken[0]["qb"], 0.1)

    def test_a_whole_cent_reference_is_unchanged(self):
        taken, s = self.score(yes=[(0.2, 100.0), (2.0, 1300.0)])        # 2c is the reference
        self.assertEqual(taken[0]["qb"], 2)
        self.assertEqual(s["subcent_ref_sides"], 0)

    def test_a_market_priced_finer_than_a_cent_is_scored_on_its_exact_book(self):
        """(Jack 2026-12-30: "Yes", to moving the scan and pace tools to exact prices) the whole-cent
        rungs are scored where the bot rests them, on the best level inside their cent: the bid at
        6c on 6.4c (400 there, the 600 at 6.3c one tick under), the ask at 10c on 9.9c (NO 90.1)"""
        yes, no = [(6.3, 600.0), (6.4, 400.0)], [(90.0, 2000.0), (90.1, 500.0)]
        taper = [{"start": "0.0000", "end": "0.1000", "step": "0.0010"},
                 {"start": "0.1000", "end": "0.9000", "step": "0.0100"},
                 {"start": "0.9000", "end": "1.0000", "step": "0.0010"}]
        taken, _ = self.score(yes=yes, no=no, ranges=taper, SIDE_CAPS=[])
        x = taken[0]
        self.assertEqual((x["qb"], x["qa"], x["book"]), (6, 10, "6x10"))
        b, a = float(x["bs"]), float(x["as_"])
        exact = (b / (400 + b + 0.5 * 600) + a / (500 + a + 0.5 * 2000)) / 2
        cent = (b / (1000 + b) + a / (2500 + a)) / 2
        self.assertAlmostEqual(x["rate"], exact * 50.0, places=6)
        self.assertGreater(exact, cent)
        # a market on the penny grid, and the bot's switch off: the cent-merged book, as before
        taken, _ = self.score(yes=yes, no=no, SIDE_CAPS=[])
        self.assertAlmostEqual(taken[0]["rate"], cent * 50.0, places=6)
        with mock.patch.object(imm, "REWARD_EST_EXACT", False):
            taken, _ = self.score(yes=yes, no=no, ranges=taper, SIDE_CAPS=[])
        self.assertAlmostEqual(taken[0]["rate"], cent * 50.0, places=6)

    def test_the_ask_mirror(self):
        """NO 1,000 at 0.1c and 100 at 0.2c under a 100-lot NO 1c: the YES ask at 99.8c; the bid's
        side capped at 0 (over 90c)"""
        taken, s = self.score(yes=[(92.0, 5000.0)], no=[(0.1, 1000.0), (0.2, 100.0), (1.0, 100.01)])
        self.assertEqual([(x["qa"], x["book"]) for x in taken], [(99.8, "92x99")])
        self.assertEqual(s["subcent_ref_sides"], 1)

    def test_a_losers_1c_ask_is_judged_as_the_bot_rests_it(self):
        """Jack 2026-12-26: "Drop the 1c ask, keep the 10c ask": last trade 1c, the ask's reference in the
        1c bucket. Quotable on a wave whose band starts at 1c, at 1c itself but not under it (the bot rests
        nothing there), and never past the wave's 90c+ side cap"""
        kw = dict(yes=[(0.3, 5000.0)], last="0.0100", BAND_LO=1, SIDE_CAPS=[])
        qa = lambda **k: [x["qa"] for x in self.score(**dict(kw, **k))[0] if x["as_"] > 0]
        self.assertEqual(qa(no=[(99.0, 5000.0)]), [1])
        self.assertEqual(qa(no=[(98.1, 5000.0)]), [2])          # KY's 1.9c: the 2c bucket, as before
        ok = lambda **k: self.score(**dict(kw, **k))
        # the ask alone (the sub-cent reference off: no 0.3c bid)
        for k, n in ((dict(no=[(99.0, 5000.0)]), 1),
                     (dict(no=[(99.1, 5000.0)]), 0),                   # 0.9c: under a cent
                     (dict(no=[(99.0, 5000.0)], BAND_LO=2), 0),        # the wave's band from 2c
                     (dict(no=[(99.0, 5000.0)], SIDE_CAPS=[("KXFOOPRIMARY", 90.01, 0)]), 0)):
            self.assertEqual(len(ok(mode="off", **k)[0]), n, k)
        with mock.patch.object(imm, "PVD_DECIDED_ASK_OWN_BAND", False):
            self.assertEqual(ok(mode="off", no=[(99.0, 5000.0)])[0], [])

    def test_subcent_ref(self):
        ob = book(YES, NO)
        self.assertEqual(ps.subcent_ref(ob, [], "bid", 1000.0), 0.2)
        self.assertIsNone(ps.subcent_ref(ob, [], "bid", 10000.0))           # 1,200 never reaches 2,000
        self.assertIsNone(ps.subcent_ref(book([(0.05, 9000.0)], NO), [], "bid", 1000.0))   # under the tick
        self.assertIsNone(ps.subcent_ref(ob, [], "ask", 1000.0))            # the NO reference is 1c: 99c
        with mock.patch.object(imm, "PVD_SUBCENT_REF_MODE", "off"):
            self.assertIsNone(ps.subcent_ref(ob, [], "bid", 1000.0))

    def test_the_entry_limits_stay_whole_cents(self):
        """the list loader reads bid_max / ask_min with int(): a 0.2c reference's limit is 1c, not 0"""
        self.assertEqual(ps.ref_limits(0.2, 99.8), (1, 99))
        self.assertEqual(ps.ref_limits(4, 96), (4, 96))                 # whole cents as they were
        self.assertTrue(all(isinstance(v, int) for v in ps.ref_limits(0.2, 99.8)))


if __name__ == "__main__":
    unittest.main()
