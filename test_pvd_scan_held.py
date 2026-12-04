"""pvd_scan.py HELD MARKETS RELIST (Jack 2026-12-02, of KXRPRESPRIMARY-28IA-BDON -- short 200 at 2c, skipped at the
05:00Z relight and off the list since: "it should have relisted and it should be unwinding"): a market the account
holds a position in is listed whenever its program runs, under the bar or with no quotable side, and never charged
to the budget. No network: the reads are stubbed."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

_stubs = {m: sys.modules.pop(m) for m in ("incentive_mm", "kalshi_reads")
          if m in sys.modules and not getattr(sys.modules[m], "__file__", None)}
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm  # noqa: E402,F401
imm_test_sandbox.install(imm)
import pvd_scan as ps  # noqa: E402
sys.modules.update(_stubs)

T, U = "KXFOOPRIMARY-28IA-BDON", "KXFOOPRIMARY-28IA-OTHR"


def book(yes, no):
    return {"orderbook_fp": {"yes_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in yes],
                             "no_dollars": [[f"{p / 100:.2f}", str(q)] for p, q in no]}}


class _Client:
    def __init__(self, positions=None, fail=False):
        self.positions, self.fail = positions or [], fail

    def get(self, path, params=None):
        if path == "/portfolio/positions":
            if self.fail:
                raise OSError("read failed")
            return {"market_positions": self.positions, "cursor": None}
        return {"orders": []}


class HeldRelist(unittest.TestCase):
    # BDON's book: a 2.2M-lot 1c YES bid, NO bid 98c
    YES, NO = [(1, 2198075.0)], [(96, 2500.0), (97, 2000.0), (98, 9678.0)]

    def score(self, held, pd=7.14, last="0.0300", **env):
        now = datetime.now(timezone.utc)
        cands = {t: {"start": now - timedelta(hours=8), "end": now + timedelta(hours=160), "pd": pd,
                     "target": 1000.0, "df": 0.5, "extend": False} for t in (T, U)}

        def pget(path, params=None):
            if path == "/markets":
                return {"markets": [{"ticker": t, "event_ticker": "KXFOOPRIMARY-28IA", "status": "active",
                                     "last_price_dollars": last} for t in (T, U)]}
            return book(self.YES, self.NO)
        knobs = dict(VOTE_CHECK=False, LIVE_SIZE=200, DEAD_SIZE=200, BAR=1.10, SIM_HOURS=0, REPORT=None,
                     BUDGET=0.0, OWN_BUDGET=0.0, CHEAP_TIERS=[], SERIES_TIERS={}, TIER_SKIP=set(), BAND_LO=1,
                     BAND_HI=99, WAVE_CUSHION=0, WAVE_FOLLOW_BOOK=True, HELD=dict(held), HELD_RELIST=True)
        knobs.update(env)
        summary = {}
        with mock.patch.multiple(ps, pget=pget, **knobs), mock.patch.object(ps.time, "sleep", lambda s: None), \
                mock.patch.object(ps, "log", lambda *a, **k: None):
            taken = ps.score_and_pick(_Client(), cands, {T: {"stop": "2026-12-02T05:00:00Z"}}, now, summary)
        return taken, summary

    def test_a_held_market_under_the_bar_is_relisted_for_its_unwind_and_not_charged(self):
        taken, s = self.score({T: -200.0})
        self.assertEqual([x["t"] for x in taken], [T])            # U (not held) is left out, as before
        x = taken[0]
        self.assertEqual(x["held"], -200.0)
        self.assertTrue(x["relit"])
        self.assertEqual(s["held_relisted"], 1)
        self.assertEqual(s["taken_on_own_budget"], 0)              # BUDGET 0: taken anyway, not charged

    def test_a_held_market_with_no_quotable_side_is_relisted(self):
        taken, s = self.score({T: -200.0}, last=None, BAND_LO=3, BAND_HI=97)  # 1c bid, 2c ask: both outside 3-97c
        self.assertEqual([(x["t"], x["held"], x["rate"]) for x in taken], [(T, -200.0, 0.0)])
        self.assertEqual(s["skipped"]["no quotable side"], 1)      # U only

    def test_off_switch_and_not_held(self):
        taken, _ = self.score({T: -200.0}, HELD_RELIST=False)
        self.assertEqual(taken, [])
        taken, _ = self.score({})
        self.assertEqual(taken, [])

    def test_pool_filter_lets_a_held_market_through(self):
        pr = {"pd": 0.01}
        with mock.patch.multiple(ps, HELD={T: 5.0}, HELD_RELIST=True, BAR=1.10):
            self.assertTrue(ps.pool_clears(T, pr, 100.0))
            self.assertFalse(ps.pool_clears(U, pr, 100.0))
            self.assertFalse(ps.pool_clears(T, pr, 0.5))           # under an hour left: no listing
        with mock.patch.multiple(ps, HELD={T: 5.0}, HELD_RELIST=False, BAR=1.10):
            self.assertFalse(ps.pool_clears(T, pr, 100.0))

    def test_held_positions_read(self):
        c = _Client([{"ticker": T, "position_fp": "-200.00"}, {"ticker": U, "position_fp": "0.00"},
                     {"ticker": "KXX-1", "position": 3}])
        with mock.patch.object(ps, "log", lambda *a, **k: None):
            self.assertEqual(ps.held_positions(c), {T: -200.0, "KXX-1": 3.0})
            self.assertEqual(ps.held_positions(_Client(fail=True)), {})

    def test_the_budget_never_charges_a_held_one(self):
        xs = [dict(t="A", coll=50.0, ext=False, held=None), dict(t="B", coll=500.0, ext=False, held=-200.0)]
        with mock.patch.multiple(ps, BUDGET=100.0, OWN_BUDGET=0.0):
            taken, _ = ps.pick_within_budget(xs, 60.0, 0.0)
        self.assertEqual([x["t"] for x in taken], ["B"])           # A would go over; B is held


if __name__ == "__main__":
    unittest.main()
