"""Tests for the HARD ORDER CAP (incentive_mm IMM_HARD_ORDER_MAX, Jack
2026-12-07: "Yes, build them"): with the cap on, no order the bot sends rests
more than that many contracts -- a placement, an amend's new size, a comp
hedge leg, a rain take -- whatever the size rules wanted. The mirror's first
live run (12/07) rested 2-7,500 contracts an order under a "token" env of
IMM_MAX_POSITION=5 / IMM_LEVELS=0:2 / IMM_COLLATERAL_BUDGET=100: those only
lower defaults that the family sizes outrank. Off (0, the default) nothing
changes.

A fake client, temp folders only (imm_test_sandbox)."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()
import inspect
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import incentive_mm as imm
imm_test_sandbox.install(imm)
from incentive_mm import IncentiveMarketMaker, Quote, diff_orders, hard_order_cap  # noqa: E402

T = "KXGOOD-99DEC31-A"


class Client:
    def __init__(self):
        self.created, self.amended = [], []

    def create_order(self, **kw):
        self.created.append(kw)
        return {"order": {"order_id": f"oid-{len(self.created)}"}}

    def amend_order(self, **kw):
        self.amended.append(kw)
        return {}


class TestTheCut(unittest.TestCase):
    def test_off_changes_nothing(self):
        qs = [Quote(T, "bid", 1, 7500), Quote(T, "ask", 12, 300)]
        out, cut, top = hard_order_cap(qs, 0)
        self.assertEqual((out, cut, top), (qs, 0, 0.0))
        self.assertEqual(imm.HARD_ORDER_MAX, 0)        # the default: off

    def test_every_quote_over_the_cap_is_cut_and_nothing_else_changes(self):
        qs = [Quote(T, "bid", 1, 7500, is_pad=True),
              Quote(T, "ask", 12, 300, price_exact=12.15),
              Quote(T, "bid", 40, 3)]
        out, cut, top = hard_order_cap(qs, 5)
        self.assertEqual([q.count for q in out], [5, 5, 3])
        self.assertEqual((cut, top), (2, 7500.0))
        self.assertEqual([(q.ticker, q.book_side, q.price_cents, q.is_pad, q.price_exact)
                          for q in out],
                         [(T, "bid", 1, True, None), (T, "ask", 12, False, 12.15),
                          (T, "bid", 40, False, None)])

    def test_the_module_cap_is_the_default(self):
        with mock.patch.object(imm, "HARD_ORDER_MAX", 4):
            out, cut, _ = hard_order_cap([Quote(T, "bid", 1, 7500)])
        self.assertEqual((out[0].count, cut), (4, 1))

    def test_a_cut_quote_matches_the_order_resting_at_the_cap(self):
        """No churn: the cycle cuts BEFORE the diff, so the order resting at the
        cap is kept, not amended back toward 7,500 every cycle."""
        now = time.time()
        resting = [{"order_id": "o1", "ticker": T, "side": "yes", "action": "buy",
                    "yes_price": 1, "remaining_count": 5, "status": "resting"}]
        desired, _, _ = hard_order_cap([Quote(T, "bid", 1, 7500)], 5)
        to_place, to_cancel, to_amend = diff_orders(desired, resting, {"o1": now}, now)
        self.assertEqual((to_place, to_cancel, to_amend), ([], [], []))

    def test_the_cycle_cuts_last_before_the_diff(self):
        src = inspect.getsource(IncentiveMarketMaker.run_cycle)
        cut = src.index("hard_order_cap(desired)")
        self.assertLess(src.index("desired = self._shard_cash_fit(desired"), cut)
        self.assertLess(src.index("desired = self._name_bid_cap(desired"), cut)
        self.assertLess(cut, src.index("diff_orders("))
        # nothing resizes `desired` between the cut and the diff
        between = src[cut:src.index("diff_orders(")]
        self.assertNotIn("desired = ", between)
        self.assertNotIn("desired.", between)


class SendBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_cap_")
        self.client = Client()
        self.bot = IncentiveMarketMaker(self.client, live=True)
        self.now = time.time()
        p = mock.patch.object(imm, "HARD_ORDER_MAX", 5)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class TestTheSends(SendBase):
    def test_a_placement_rests_at_the_cap(self):
        self.assertTrue(self.bot.place_order(Quote(T, "bid", 1, 7500), self.now))
        self.assertEqual(self.client.created[0]["count"], 5)
        led = next(iter(self.bot.state.ledger.values()))
        self.assertEqual(led["remaining_count"], 5.0)

    def test_a_placement_under_the_cap_is_unchanged(self):
        self.bot.place_order(Quote(T, "ask", 60, 3), self.now)
        self.assertEqual(self.client.created[0]["count"], 3)

    def test_an_amend_rests_at_the_cap_on_top_of_its_fills(self):
        o = {"order_id": "o1", "ticker": T, "side": "yes", "action": "buy",
             "yes_price": 40, "remaining_count": 5, "fill_count": 2}
        self.assertTrue(self.bot.amend_order_inplace(o, Quote(T, "bid", 41, 300), self.now))
        a = self.client.amended[0]
        self.assertEqual((a["yes_price_cents"], a["total_count"]), (41, 7.0))

    def test_a_comp_hedge_leg_rests_at_the_cap(self):
        job = {"id": "j1", "mode": "on", "until": self.now + 600}
        oid = self.bot._comp_hedge_send(T, "bid", 40, 300, job, self.now)
        self.assertTrue(oid)
        self.assertEqual(self.client.created[0]["count"], 5)

    def test_a_rain_take_is_cut_too(self):
        led = os.path.join(self.dir, "rain.csv")
        with mock.patch.object(imm, "RAIN_DIR_ENABLE", True), \
                mock.patch.object(imm, "RAIN_DIR_SIZE", 9), \
                mock.patch.object(imm, "RAIN_DIR_LEDGER", led):
            self.bot.rain_directional_take(T, 25, 30, 50.0, False, True, self.now)
        self.assertEqual(self.client.created[0]["count"], 5)
        with open(led, encoding="utf-8") as f:
            row = f.read().strip().splitlines()[-1].split(",")
        self.assertEqual(row[1:4], [T, "yes", "5"])

    def test_off_sends_the_size_asked(self):
        with mock.patch.object(imm, "HARD_ORDER_MAX", 0):
            self.bot.place_order(Quote(T, "bid", 1, 7500), self.now)
            self.bot._comp_hedge_send(T, "bid", 40, 300, {"id": "j2", "mode": "on",
                                                          "until": self.now + 600},
                                      self.now)
        self.assertEqual([c["count"] for c in self.client.created], [7500, 300])


if __name__ == "__main__":
    unittest.main()
