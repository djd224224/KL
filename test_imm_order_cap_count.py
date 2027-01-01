"""THE ORDER CAP COUNTS WHAT STILL RESTS (Jack 2027-01-01: "build both fixes, then restart
B's test"). 07:17:17 ET that day account B's bot, at its cap of 20, left two identical
renewals resting and placed two new orders in their slots: 22 rested."""
import imm_test_sandbox
imm_test_sandbox.install()

import random
import time
import unittest
from unittest import mock

import incentive_mm as imm
imm_test_sandbox.install(imm)
from incentive_mm import IncentiveMarketMaker, Quote  # noqa: E402


class TestOrderCapCount(unittest.TestCase):
    CAP = 20

    def setUp(self):
        self.now = time.time()
        p = mock.patch.object(imm, "MAX_TOTAL_RESTING_ORDERS", self.CAP)
        p.start()
        self.addCleanup(p.stop)
        self.bot = IncentiveMarketMaker(client=None, live=False)
        self.book, self.most, self.n = {}, 0, 0
        self.bot.cancel_order = self._cancel
        self.bot.place_order = self._place

    def _cancel(self, oid, reason=""):
        if oid in self.stuck:
            return False
        self.book.pop(oid, None)
        return True

    def _place(self, q, now_ts):
        self.n += 1
        self.book[f"new{self.n}"] = (q.ticker, q.book_side, q.price_cents)
        self.most = max(self.most, len(self.book))
        return True

    stuck = frozenset()

    def _rest(self, n, secs=3600):
        """n orders of ours, one a market, each good for `secs` more."""
        out = []
        for i in range(n):
            o = {"order_id": f"o{i}", "ticker": f"T{i}", "book_side": "bid", "yes_price": 40,
                 "remaining_count": 5, "status": "resting", "expiration_time": self.now + secs}
            out.append(o)
            self.book[o["order_id"]] = (o["ticker"], "bid", 40)
        self.most = len(self.book)
        return out

    def _run(self, places, resting, replaces=None):
        return self.bot.place_with_caps(places, resting, set(), self.now, replaces=replaces or {},
                                        failed_cancels=[])

    def test_new_orders_do_not_take_the_slots_of_renewals_still_resting(self):
        resting = self._rest(20)
        places = [Quote("T0", "bid", 40, 5), Quote("T1", "bid", 40, 5),       # identical renewals
                  Quote("NEW1", "bid", 40, 5), Quote("NEW2", "bid", 40, 5)]
        self._run(places, resting, {0: "o0", 1: "o1"})
        self.assertLessEqual(self.most, 20)
        self.assertFalse({"NEW1", "NEW2"} & {t for t, _s, _p in self.book.values()})
        self.assertEqual(len(self.book), 20)          # both renewals still rest, old or new

    def test_a_swap_goes_ahead_at_the_cap(self):
        resting = self._rest(20)
        placed = self._run([Quote("NEW", "bid", 40, 5), Quote("T0", "bid", 41, 5)], resting, {1: "o0"})
        self.assertEqual(placed, 1)
        self.assertIn(("T0", "bid", 41), self.book.values())
        self.assertNotIn(("NEW", "bid", 40), self.book.values())
        self.assertEqual((len(self.book), self.most), (20, 20))

    def test_a_free_slot_is_filled_and_no_more(self):
        placed = self._run([Quote(f"NEW{i}", "bid", 40, 5) for i in range(5)], self._rest(18))
        self.assertEqual((placed, len(self.book), self.most), (2, 20, 20))

    def test_over_the_cap_it_only_comes_down(self):
        # B's restart with its cap lowered: 22 adopted under a cap of 20
        resting = self._rest(22)
        self._run([Quote("T0", "bid", 41, 5), Quote("T1", "bid", 40, 5), Quote("NEW", "bid", 40, 5)],
                  resting, {0: "o0", 1: "o1"})
        self.assertEqual(self.most, 22)
        self.assertEqual(len(self.book), 21)
        self.assertNotIn("o0", self.book)             # re-priced: the stale price leaves
        self.assertIn("o1", self.book)                # identical: it keeps resting

    def test_an_order_whose_cancel_fails_still_counts(self):
        self.stuck = {"o0"}
        resting = self._rest(20)
        self._run([Quote("T0", "bid", 41, 5), Quote("NEW", "bid", 40, 5)], resting, {0: "o0"})
        self.assertEqual((len(self.book), self.most), (20, 20))

    def test_never_over_the_cap_whatever_the_mix(self):
        rnd = random.Random(7)
        for _ in range(400):
            self.book, self.most = {}, 0
            n = rnd.randint(0, 20)
            resting = self._rest(n, secs=rnd.choice((30, 3600)))
            self.stuck = {f"o{i}" for i in range(n) if rnd.random() < 0.1}
            places, rep = [], {}
            for i in range(n):
                if rnd.random() < 0.6:
                    rep[len(places)] = f"o{i}"
                    places.append(Quote(f"T{i}", "bid", rnd.choice((40, 40, 41)), 5))
            new = [Quote(f"N{i}", "bid", 40, 5) for i in range(rnd.randint(0, 12))]
            with mock.patch.object(imm, "MAX_PLACEMENTS_PER_CYCLE", rnd.choice((3, 20, 500))):
                self._run(places + new, resting, rep)
            self.assertLessEqual(self.most, 20)

    def test_far_under_the_cap_nothing_changes(self):
        with mock.patch.object(imm, "MAX_TOTAL_RESTING_ORDERS", 12000):
            placed = self._run([Quote("T0", "bid", 40, 5), Quote("NEW", "bid", 40, 5)],
                               self._rest(20), {0: "o0"})
        self.assertEqual((placed, len(self.book)), (2, 21))


if __name__ == "__main__":
    unittest.main()
