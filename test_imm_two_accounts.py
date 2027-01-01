"""CAPS OVER BOTH ACCOUNTS (Jack 2027-01-01: "Build both", of "position caps that count
both accounts"): each bot publishes its own book to the shared registry, and what the
other account holds uses up this one's room in every position cap. The other account only
ever SHRINKS a room; a close of our own position is never held back by it; with no
sibling, a flat one, or the switch off, every order is exactly as before.

Fake clients, temp folders only (imm_test_sandbox)."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()
import os
import random
import shutil
import tempfile
import time
import unittest
from unittest import mock

import imm_sibling as sib
import incentive_mm as imm
imm_test_sandbox.install(imm)
import test_incentive_mm as tim  # noqa: E402 -- its FakeClient and its clean state file
from incentive_mm import IncentiveMarketMaker  # noqa: E402

T = "KXGOOD-99DEC31-A"
T2 = "KXGOOD-99DEC31-B"
EV = "KXGOOD-99DEC31"


def setUpModule():
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()


class TestRoomBeside(unittest.TestCase):
    def test_what_the_other_holds_uses_up_the_side_that_adds_to_it(self):
        self.assertEqual(sib.room_beside(150.0, 100.0), 50.0)
        self.assertEqual(sib.room_beside(150.0, 400.0), 0.0)

    def test_the_other_way_gives_no_room_back(self):
        self.assertEqual(sib.room_beside(150.0, -400.0), 150.0)
        self.assertEqual(sib.room_beside(0.0, -400.0), 0.0)

    def test_our_own_close_is_never_held_back(self):
        self.assertEqual(sib.room_beside(350.0, 900.0, own_close=200.0), 200.0)
        # ... and a room already under the close is left as it was
        self.assertEqual(sib.room_beside(40.0, 900.0, own_close=200.0), 40.0)

    def test_it_only_ever_shrinks(self):
        rnd = random.Random(7)
        for _ in range(5000):
            room, adds, close = rnd.uniform(-500, 2000), rnd.uniform(-3000, 3000), rnd.choice(
                [0.0, rnd.uniform(0, 1500)])
            got = sib.room_beside(room, adds, close)
            self.assertLessEqual(got, room + 1e-9)
            self.assertGreaterEqual(got, min(room, close) - 1e-9)


class TestRegistryBook(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_two_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.t = 1000.0
        p = sib.registry_path(self.dir)
        self.a = sib.Registry(p, "a", clock=lambda: self.t).open()
        self.b = sib.Registry(p, "b", clock=lambda: self.t).open()
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)

    def test_never_published_is_unknown_and_an_empty_book_is_flat(self):
        self.assertIsNone(self.b.sibling_positions()[0])
        self.a.publish_positions({})
        self.t += 20
        self.assertEqual(self.b.sibling_positions(), ({}, 1000.0))

    def test_the_book_crosses_with_its_marks_and_not_to_itself(self):
        self.a.publish_positions({T: (120.0, 41.5), T2: (0.0, 50.0)})
        self.assertEqual(self.b.sibling_positions(), ({T: (120.0, 41.5)}, 1000.0))
        self.assertIsNone(self.a.sibling_positions()[0])

    def test_a_fill_is_published_at_once_and_a_still_book_once_a_minute(self):
        self.a.publish_positions({T: (120.0, 41.0)})
        self.t += 5
        self.a.publish_positions({T: (120.0, 44.0)})      # only the mark moved
        self.assertEqual(self.b.sibling_positions(every=0)[1], 1000.0)
        self.a.publish_positions({T: (125.0, 44.0)})
        self.assertEqual(self.b.sibling_positions(every=0), ({T: (125.0, 44.0)}, 1005.0))
        self.t += 61
        self.a.publish_positions({T: (125.0, 45.0)})
        self.assertEqual(self.b.sibling_positions(every=0)[1], 1066.0)

    def test_a_stopped_bots_book_never_expires(self):
        self.a.publish_positions({T: (120.0, 41.5)})
        self.t += 90 * 86400
        self.assertEqual(self.b.sibling_positions()[0], {T: (120.0, 41.5)})

    def test_a_bad_row_or_a_dead_registry_keeps_the_last_good_read(self):
        self.a.publish_positions({T: (120.0, 41.5)})
        self.b.sibling_positions()
        for bad in ('{"X": ["nan", 1]}', "not json", '{"X": 3}'):
            self.a._q("UPDATE positions SET book=? WHERE instance='a'", (bad,))
            self.t += 20
            self.assertEqual(self.b.sibling_positions()[0], {T: (120.0, 41.5)}, bad)
        self.assertGreaterEqual(self.b.errors, 3)
        self.b.close()
        self.t += 20
        self.assertEqual(self.b.sibling_positions()[0], {T: (120.0, 41.5)})


class TestEventRooms(unittest.TestCase):
    def test_the_other_accounts_net_uses_up_the_side_that_adds(self):
        self.assertEqual(imm.event_rooms_beside(EV, 1000.0, 1000.0, 0.0, 700.0), (300.0, 1000.0))
        self.assertEqual(imm.event_rooms_beside(EV, 1000.0, 1000.0, 0.0, -700.0), (1000.0, 300.0))
        self.assertEqual(imm.event_rooms_beside(EV, 1000.0, 1000.0, 0.0, 0.0), (1000.0, 1000.0))

    def test_our_own_net_still_closes(self):
        # long 400 ourselves, the other short 5,000: no new shorts, but the 400 may go
        self.assertEqual(imm.event_rooms_beside(EV, 600.0, 1400.0, 400.0, -5000.0), (600.0, 400.0))

    def test_a_fill_cap_the_two_reach_together_darkens_the_side(self):
        with mock.patch.object(imm, "wx_day_cap_side",
                               lambda e, n: 1 if n >= 500 else -1 if n <= -500 else 0):
            self.assertEqual(imm.event_rooms_beside(EV, 9000.0, 9000.0, 200.0, 300.0), (0.0, 9000.0))
            self.assertEqual(imm.event_rooms_beside(EV, 9000.0, 9000.0, 200.0, 299.0), (8701.0, 9000.0))
            self.assertEqual(imm.event_rooms_beside(EV, 9000.0, 9000.0, -200.0, -300.0), (9000.0, 0.0))

    def test_the_fill_caps_are_the_ones_the_cycle_reads(self):
        for ev in ("KXTRUMPSAY-27JAN11", "KXRAINNYCM-27JAN", "KXRAINNYC-27JAN05", EV):
            for n in (-1e6, -1.0, 0.0, 1.0, 1e6):
                want = 0
                if imm.twk_say_series(imm.series_of(ev)):
                    c = imm.twk_say_fill_cap(ev)
                    want = 1 if n >= c else -1 if n <= -c else 0
                want = want or imm.rain_monthly_cap_side(ev, n) or imm.wx_day_cap_side(ev, n)
                self.assertEqual(imm.event_fill_cap_side(ev, n), want, (ev, n))


class TestGroupRooms(unittest.TestCase):
    TK = "KXDENHOME-31DEC26-GT550000"

    def setUp(self):
        p = mock.patch.object(imm, "HOME_SERIES", frozenset({"KXDENHOME"}))
        p.start()
        self.addCleanup(p.stop)

    def test_the_smaller_room_of_the_two_books(self):
        own = imm.corr_group_stress({self.TK: 100.0}, lambda _t: 50.0)
        both = imm.corr_group_stress({self.TK: 1100.0}, lambda _t: 50.0)
        self.assertTrue(own, "the ticker must be in a group, or this tests nothing")
        alone = imm.corr_side_rooms(self.TK, 50.0, own)
        beside = imm.corr_side_rooms_both(self.TK, 50.0, own, both)
        self.assertLess(beside[0], alone[0])
        self.assertEqual(beside[1], alone[1])        # the other's long gives no short room
        self.assertEqual(imm.corr_side_rooms_both(self.TK, 50.0, own, None), alone)


class TestGroupStressOfBoth(unittest.TestCase):
    TK = "KXDENHOME-31DEC26-GT550000"

    def setUp(self):
        p = mock.patch.object(imm, "HOME_SERIES", frozenset({"KXDENHOME"}))
        p.start()
        self.addCleanup(p.stop)
        self.bot = IncentiveMarketMaker(tim.FakeClient(), live=False)
        self.bot.pnl.pos.clear()
        self.bot.pnl.pos[self.TK] = 1000.0
        self.own = imm.corr_group_stress(self.bot.pnl.pos, lambda _t: 50.0)

    def test_the_two_books_add_up_and_a_side_at_its_cap_only_with_both_is_named(self):
        got = self.bot._sib_group_stress({self.TK: (9000.0, 50.0)}, {}, self.own)
        self.assertEqual(got["home:zillow"]["net"], 10000.0)
        self.assertEqual(len(self.bot._sib_cut_keys), 1)
        self.assertIsNone(self.bot._sib_group_stress({}, {}, self.own))
        self.assertEqual(self.bot._sib_cut_keys, frozenset())

    def test_a_failure_leaves_this_accounts_own_caps_alone(self):
        with mock.patch.object(imm, "corr_group_stress", side_effect=KeyError("x")), \
                mock.patch.object(imm, "log") as lg:
            self.assertIsNone(self.bot._sib_group_stress({self.TK: (9000.0, 50.0)}, {}, self.own))
        self.assertIn("own group caps alone", lg.call_args[0][0])


class CycleBase(unittest.TestCase):
    """The shipped cycle, dry, beside another account's published book."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_two_cyc_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def orders(self, other=None, own=None, registry=True, caps=True, two=False, cheap=None):
        """{(ticker, side): contracts off the pads} after two cycles; other = what the
        other account holds ({} flat, None never published)."""
        tim._clean_persist()
        c = tim.FakeClient()
        if two:
            c.programs.append(dict(c.programs[0], market_ticker=T2))
            c.markets[T2] = dict(c.markets[T], ticker=T2)
            c.books[T2] = c.books[T]
        bot = IncentiveMarketMaker(client=c, live=False)
        for t, q in (own or {}).items():
            bot.pnl.pos[t], bot.pnl.avg[t] = q, 50.0
            c.positions[t] = q
        if registry:
            d = tempfile.mkdtemp(dir=self.dir)
            bot._sib = sib.Registry(sib.registry_path(d), "a").open()
            self.addCleanup(bot._sib.close)
            if other is not None:
                o = sib.Registry(sib.registry_path(d), "b").open()
                self.addCleanup(o.close)
                o.publish_positions({t: (q, 50.0) for t, q in other.items()})
        self.bot = bot
        with mock.patch.object(imm, "SIB_POS_CAPS", caps):
            bot.run_cycle()
            bot.run_cycle()
        out = {}
        for o in bot.state.sim_orders.values():
            px = float(o.get("price_cents", o.get("price", 50)))
            if 2 < px < 98:
                k = (o["ticker"], o["book_side"])
                out[k] = out.get(k, 0.0) + float(o.get("remaining_count", o.get("count", 0)))
        return out


class TestCycle(CycleBase):
    def test_the_quotes_are_the_same_with_no_sibling_a_flat_one_or_the_switch_off(self):
        plain = self.orders(registry=False)
        self.assertGreater(plain.get((T, "bid"), 0), 0)
        self.assertGreater(plain.get((T, "ask"), 0), 0)
        self.assertEqual(self.orders(other=None), plain)
        self.assertEqual(self.orders(other={}), plain)
        self.assertEqual(self.orders(other={T: 9e5}, caps=False), plain)

    def test_the_other_accounts_long_stops_our_bids_and_leaves_our_asks(self):
        plain = self.orders(other={})
        got = self.orders(other={T: 9e5})
        self.assertEqual(got.get((T, "bid"), 0), 0)
        self.assertEqual(got[(T, "ask")], plain[(T, "ask")])
        self.assertIn(T, self.bot._sib_cut_mkts)

    def test_the_other_accounts_short_stops_our_asks_and_leaves_our_bids(self):
        plain = self.orders(other={})
        got = self.orders(other={T: -9e5})
        self.assertEqual(got.get((T, "ask"), 0), 0)
        self.assertEqual(got[(T, "bid")], plain[(T, "bid")])

    def test_a_long_on_a_sibling_strike_uses_the_events_room(self):
        plain = self.orders(other={}, two=True)
        self.assertGreater(plain.get((T, "bid"), 0), 0)
        got = self.orders(other={T2: 9e5}, two=True)
        self.assertEqual(got.get((T, "bid"), 0), 0)          # T itself: nothing held there
        self.assertEqual(got.get((T2, "bid"), 0), 0)
        self.assertGreater(got.get((T, "ask"), 0), 0)

    def test_our_own_short_is_still_bought_back(self):
        own = {T: -12.0}
        self.assertGreater(self.orders(other={}, own=own).get((T, "bid"), 0), 0)
        got = self.orders(other={T: 9e5}, own=own).get((T, "bid"), 0)
        self.assertGreater(got, 0)
        self.assertLessEqual(got, 12)                        # the close, nothing past flat

    def test_no_order_is_ever_bigger_for_the_other_accounts_book(self):
        plain = self.orders(other={}, two=True)
        rnd = random.Random(3)
        for _ in range(6):
            other = {t: rnd.choice([-1, 1]) * rnd.choice([5, 60, 400, 5000]) for t in (T, T2)}
            got = self.orders(other=other, two=True)
            # a market left without room frees its event share for the next one, so the
            # bound is the event's total a side, not each market's
            for side in ("bid", "ask"):
                self.assertLessEqual(sum(v for (t, s), v in got.items() if s == side),
                                     sum(v for (t, s), v in plain.items() if s == side), (other, side))

    def test_the_cycle_publishes_this_accounts_own_book(self):
        self.orders(other={}, own={T: 20.0})
        r = sib.Registry(self.bot._sib.path, "b").open()
        self.addCleanup(r.close)
        book, _at = r.sibling_positions()
        self.assertEqual(book[T][0], 20.0)
        self.assertEqual(book[T][1], 50.0)


class TestUnknownBook(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_two_gate_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        p = sib.registry_path(self.dir)
        self.prim = sib.Registry(p, "a").open()
        self.addCleanup(self.prim.close)
        self.prim.beat(guard=True)
        self.bot = IncentiveMarketMaker(tim.FakeClient(), live=False)
        self.bot._sib = sib.Registry(p, "b").open()
        self.addCleanup(self.bot._sib.close)

    def _gate(self, caps=True):
        with mock.patch.object(imm, "INSTANCE", "b"), mock.patch.object(imm, "SIBLING", "a"), \
                mock.patch.object(imm, "SHARED_DIR", self.dir), \
                mock.patch.object(imm, "SIB_POS_CAPS", caps), \
                mock.patch.object(IncentiveMarketMaker, "cancel_all_bot_orders", return_value=3) as ca:
            return self.bot._sib_gate(time.time()), ca.called

    def test_a_mirror_idles_until_the_primary_has_published(self):
        self.assertEqual(self._gate(), (True, True))
        self.assertEqual(self._gate(caps=False), (False, False))
        self.prim.publish_positions({})
        self.bot._sib._pos_sib = (None, 0.0, -1e18)          # the 15 s read cache
        self.assertEqual(self._gate(), (False, False))


if __name__ == "__main__":
    unittest.main()
