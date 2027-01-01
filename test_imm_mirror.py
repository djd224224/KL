"""Tests for the IMM mirror's hooks in incentive_mm.py (Jack 2026-12-05: "want
to mirror IMM bot on a different kalshi account, and run both in parallel
before eventually sunsetting the current kalshi account"): every order path
that could take -- an amend toward the other side, the rain directional take
-- asks the shared registry (imm_sibling) first; every post is registered
before it is sent; cancels clear it; the cycle syncs it and checks for one
account under two instances; the mirror honours the primary's HALT, copies
its inputs, idles while the primary runs unguarded, and stands off the
primary's hand-traded events. The bot without IMM_SIBLING is unchanged.

A fake client, temp folders only (imm_test_sandbox)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

import imm_sibling as sib
import incentive_mm as imm
imm_test_sandbox.install(imm)
from incentive_mm import HttpError, IncentiveMarketMaker, Quote  # noqa: E402

T = "KXGOOD-99DEC31-A"


class Client:
    def __init__(self):
        self.created, self.amended, self.cancelled = [], [], []
        self.orders = []
        self.api_keys = None
        self.fail_create = None
        self.fail_amend = None

    def create_order(self, **kw):
        if self.fail_create is not None:
            raise self.fail_create
        self.created.append(kw)
        return {"order": {"order_id": f"oid-{len(self.created)}"}}

    def amend_order(self, **kw):
        if self.fail_amend is not None:
            raise self.fail_amend
        self.amended.append(kw)
        return {}

    def cancel_order(self, order_id, exchange_index=None, market_ticker=None):
        self.cancelled.append(order_id)
        return {}

    def get_orders(self, **kw):
        return {"orders": list(self.orders), "cursor": None}

    def get_order(self, order_id):
        return {"order": {}}

    def get(self, path, params=None):
        if path == "/api_keys" and self.api_keys is not None:
            return self.api_keys
        raise RuntimeError(f"unexpected GET {path}")


def _rows(path, inst):
    import sqlite3
    db = sqlite3.connect(path)
    try:
        return db.execute("SELECT cid, order_id, ticker, side, px, state FROM orders "
                          "WHERE instance=? ORDER BY cid", (inst,)).fetchall()
    finally:
        db.close()


class MirrorBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_mirror_")
        self.path = sib.registry_path(self.dir)
        self.client = Client()
        self.bot = IncentiveMarketMaker(self.client, live=True)
        self.bot._sib = sib.Registry(self.path, "a", key_id="key-a", run_id="ra").open()
        self.other = sib.Registry(self.path, "b", key_id="key-b", run_id="rb").open()
        self.now = time.time()

    def tearDown(self):
        self.bot._sib.close()
        self.other.close()
        shutil.rmtree(self.dir, ignore_errors=True)


class TestPosts(MirrorBase):
    def test_a_place_is_registered_then_confirmed(self):
        self.assertTrue(self.bot.place_order(Quote(T, "bid", 45, 10), self.now))
        self.assertEqual(len(self.client.created), 1)
        rows = _rows(self.path, "a")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:], ("oid-1", T, "bid", 45.0, "live"))
        self.assertEqual(rows[0][0], self.client.created[0]["client_order_id"])

    def test_a_place_waits_while_a_sibling_take_would_reach_it(self):
        lid, _ = self.other.reserve_take(T, "ask", 44)    # an ask down to 44 reaches a 45 bid
        self.assertIsNotNone(lid)
        self.assertFalse(self.bot.place_order(Quote(T, "bid", 45, 10), self.now))
        self.assertEqual(self.client.created, [])         # never sent
        self.assertTrue(self.bot.place_order(Quote(T, "bid", 43, 10), self.now))   # short of it
        self.other.release(lid)
        self.assertTrue(self.bot.place_order(Quote(T, "bid", 45, 10), self.now))

    def test_a_rejected_place_leaves_no_row(self):
        self.client.fail_create = HttpError("post only cross", 400)
        self.assertFalse(self.bot.place_order(Quote(T, "ask", 55, 10), self.now))
        self.assertEqual(_rows(self.path, "a"), [])

    def test_an_uncertain_place_keeps_its_row(self):
        self.client.fail_create = RuntimeError("read timeout")
        self.assertFalse(self.bot.place_order(Quote(T, "ask", 55, 10), self.now))
        self.assertEqual([r[5] for r in _rows(self.path, "a")], ["pending"])

    def test_a_subpenny_place_is_registered_at_its_exact_price(self):
        self.assertTrue(self.bot.place_order(
            Quote(T, "bid", 19, 10, price_exact=19.15), self.now))
        self.assertEqual(_rows(self.path, "a")[0][4], 19.15)

    def test_a_cancel_clears_the_row(self):
        self.bot.place_order(Quote(T, "bid", 45, 10), self.now)
        self.assertTrue(self.bot.cancel_order("oid-1"))
        self.assertEqual(_rows(self.path, "a"), [])


class TestAmends(MirrorBase):
    def _order(self, side="bid", px=45):
        return {"order_id": "oid-x", "client_order_id": "imm-ra-x", "ticker": T,
                "book_side": side, "yes_price": px, "remaining_count": 10.0}

    def test_an_amend_toward_a_sibling_order_is_not_sent(self):
        self.other.sync_live([("imm-rb-1", "ob1", T, "ask", 47.0, None)])
        self.assertFalse(self.bot.amend_order_inplace(self._order(), Quote(T, "bid", 47, 10),
                                                      self.now))
        self.assertEqual(self.client.amended, [])
        self.assertTrue(self.bot.amend_order_inplace(self._order(), Quote(T, "bid", 46, 10),
                                                     self.now))
        self.assertEqual(len(self.client.amended), 1)
        self.assertEqual(_rows(self.path, "a")[0][4], 46.0)
        # the lease is gone: the sibling may post above it
        self.assertTrue(self.other.reserve_post(T, "ask", 46.5, "imm-rb-2")[0])

    def test_an_amend_away_needs_no_lease(self):
        lid, _ = self.other.reserve_take(T, "ask", 40)    # in flight
        self.assertTrue(self.bot.amend_order_inplace(self._order(), Quote(T, "bid", 43, 10),
                                                     self.now))
        self.assertEqual(_rows(self.path, "a")[0][4], 43.0)
        self.other.release(lid)

    def test_a_same_price_resize_needs_no_lease(self):
        self.other.sync_live([("imm-rb-1", "ob1", T, "ask", 45.0, None)])
        self.assertTrue(self.bot.amend_order_inplace(self._order(), Quote(T, "bid", 45, 11),
                                                     self.now))

    def test_an_ask_amended_down_is_a_take(self):
        self.other.sync_live([("imm-rb-1", "ob1", T, "bid", 52.0, None)])
        self.assertFalse(self.bot.amend_order_inplace(self._order("ask", 55),
                                                      Quote(T, "ask", 52, 10), self.now))
        self.assertTrue(self.bot.amend_order_inplace(self._order("ask", 55),
                                                     Quote(T, "ask", 53, 10), self.now))

    def test_an_amend_that_may_have_landed_holds_the_new_price(self):
        self.client.fail_amend = RuntimeError("read timeout")
        self.assertFalse(self.bot.amend_order_inplace(self._order(), Quote(T, "bid", 47, 10),
                                                      self.now))
        self.assertEqual(_rows(self.path, "a")[0][4], 47.0)
        self.assertIsNone(self.other.reserve_take(T, "ask", 47)[0])    # judged at 47

    def test_a_refused_amend_releases_its_lease(self):
        self.client.fail_amend = HttpError("bad request", 400)
        self.assertFalse(self.bot.amend_order_inplace(self._order(), Quote(T, "bid", 47, 10),
                                                      self.now))
        self.assertTrue(self.other.reserve_post(T, "ask", 47, "imm-rb-9")[0])

    def test_a_gone_order_is_forgotten(self):
        self.bot._sib.sync_live([("imm-ra-x", "oid-x", T, "bid", 45.0, None)])
        self.client.fail_amend = HttpError("not found", 404)
        self.assertFalse(self.bot.amend_order_inplace(self._order(), Quote(T, "bid", 44, 10),
                                                      self.now))
        self.assertEqual(_rows(self.path, "a"), [])


class TestRainTake(MirrorBase):
    def _take(self):
        with mock.patch.object(imm, "RAIN_DIR_ENABLE", True), \
                mock.patch.object(imm, "RAIN_DIR_LEDGER", os.path.join(self.dir, "led.csv")):
            self.bot.rain_directional_take(T, 25, 30, 50.0, False, True, self.now)

    def test_a_take_through_a_sibling_ask_is_skipped(self):
        self.other.sync_live([("imm-rb-1", "ob1", T, "ask", 30.0, None)])
        self._take()
        self.assertEqual(self.client.created, [])
        self.assertNotIn(T, self.bot.state.rain_dir_done)  # the next cycle may take it

    def test_a_take_is_registered(self):
        self._take()
        self.assertEqual(len(self.client.created), 1)
        self.assertFalse(self.client.created[0]["post_only"])
        rows = _rows(self.path, "a")
        self.assertEqual([(r[2], r[3], r[4]) for r in rows], [(T, "bid", 30.0)])
        self.assertIsNone(self.other.reserve_take(T, "ask", 30)[0])


class TestCycleHooks(MirrorBase):
    def test_the_read_is_synced_and_a_shared_order_id_is_a_clash(self):
        resting = [{"order_id": "o1", "client_order_id": "imm-ra-1", "ticker": T,
                    "book_side": "bid", "yes_price": 45, "remaining_count": 5.0}]
        with mock.patch.object(imm, "STATUS_DIR", self.dir):
            self.assertFalse(self.bot._sib_after_read(resting, self.now))
            self.assertEqual(_rows(self.path, "a")[0][:5], ("imm-ra-1", "o1", T, "bid", 45.0))
            self.other.sync_live([("imm-rb-1", "o1", T, "ask", 50.0, None)])   # same id
            self.assertFalse(self.bot._sib_after_read(resting, self.now))      # not yet due
            self.bot._sib_clash_checked = 0.0
            with mock.patch.object(self.bot.alerter, "alert") as alert:
                self.assertTrue(self.bot._sib_after_read(resting, self.now))
            alert.assert_called_once()
            self.assertTrue(os.path.exists(os.path.join(self.dir, sib.CLASH_FILE)))
            with mock.patch.object(IncentiveMarketMaker, "cancel_all_bot_orders") as ca:
                self.assertTrue(self.bot._sib_gate(self.now))
            ca.assert_not_called()                     # a clash idles without cancels

    def test_a_truncated_read_removes_nothing(self):
        self.bot._sib.sync_live([("imm-ra-1", "o1", T, "bid", 45.0, None)])
        self.bot._sib.clock = lambda: self.now + 1000
        self.bot.resting_read_truncated = True
        self.bot._sib_after_read([], self.now)
        self.assertEqual(len(_rows(self.path, "a")), 1)
        self.bot.resting_read_truncated = False
        self.bot._sib_after_read([], self.now)
        self.assertEqual(_rows(self.path, "a"), [])

    def test_the_footprint_both_ways(self):
        self.other.publish_footprint({"KXEV-1"})
        evs = self.bot.manual_events({})
        self.assertIn("KXEV-1", evs)
        self.bot._foreign_resting = {"KXHAND-26-X": 1}      # a hand order on this account
        self.bot.manual_events({})
        self.other._fp_sib = (frozenset(), -1e18)
        self.assertIn(self.bot._event_of("KXHAND-26-X"), self.other.sibling_footprint())

    def test_the_primary_beats_every_cycle(self):
        self.assertFalse(self.bot._sib_gate(self.now))
        self.assertIn("a", self.other.beats())

    # THE HEARTBEAT INSIDE THE CYCLE (Jack 2027-01-01: "build both fixes"): A's first cycle
    # after a restart outlasted the 180 s, and B pulled its book twice that morning
    def _aged(self, secs=400.0):
        """The primary's last beat is its cycle's top, `secs` ago."""
        reg = self.bot._sib
        real, reg.clock = reg.clock, lambda: time.time() - secs
        self.assertFalse(self.bot._sib_gate(time.time() - secs))
        reg.clock = real
        self.bot._sib_beat_at = time.time() - secs

    def _state(self):
        return sib.primary_state(self.other, self.dir)[0]

    def test_a_long_cycle_beats_as_it_goes(self):
        self._aged()
        self.assertEqual(self._state(), "down")
        self.bot._ws_cycle_tick()                      # a book read, or a write
        self.assertEqual(self._state(), "guarded")
        with mock.patch.object(self.bot._sib, "beat") as beat:
            self.bot._ws_cycle_tick()
        beat.assert_not_called()                       # at most one every SIB_BEAT_SECS

    def test_the_status_file_never_moves_ahead_of_the_heartbeat(self):
        self._aged()
        with mock.patch.object(imm, "STATUS_DIR", self.dir):
            self.bot.write_status(imm.datetime.now(imm.timezone.utc))
        self.assertTrue(os.path.exists(os.path.join(self.dir, sib.STATUS_FILE)))
        self.assertEqual(self._state(), "guarded")

    def test_a_clash_never_beats(self):
        self._aged()
        self.bot._sib_clash = "one account"
        with mock.patch.object(imm, "STATUS_DIR", self.dir):
            self.bot._ws_cycle_tick()
            self.bot.write_status(imm.datetime.now(imm.timezone.utc))
        self.assertEqual(self._state(), "unguarded")   # running, and not to be quoted beside

    def test_no_second_account_no_heartbeat(self):
        reg, self.bot._sib = self.bot._sib, None
        self.bot._ws_cycle_tick()
        self.bot._sib = reg
        self.assertNotIn("a", self.other.beats())


class TestMirrorInstance(unittest.TestCase):
    """The mirror (INSTANCE b): the primary's HALT, the inputs, the primary's
    guard."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="imm_mirror_b_")
        self.shared = os.path.join(self.root, "incentive-mm")
        self.own = os.path.join(self.root, "incentive-mm-b")
        os.makedirs(self.shared)
        os.makedirs(self.own)
        self.patches = [mock.patch.object(imm, "INSTANCE", "b"),
                        mock.patch.object(imm, "SIBLING", "a"),
                        mock.patch.object(imm, "STATUS_DIR", self.own),
                        mock.patch.object(imm, "SHARED_DIR", self.shared),
                        mock.patch.object(imm, "HALT_FILE", os.path.join(self.own, "HALT")),
                        mock.patch.object(imm, "SHARED_HALT_FILE",
                                          os.path.join(self.shared, "HALT"))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.root, ignore_errors=True)

    def _touch(self, path, text="{}"):
        with open(path, "w") as f:
            f.write(text)

    def test_the_primarys_halt_halts_the_mirror(self):
        self.assertFalse(imm.halt_present())
        self._touch(os.path.join(self.shared, "HALT"), "")
        self.assertTrue(imm.halt_present())
        with mock.patch.object(imm, "INSTANCE", "a"):
            self.assertFalse(imm.halt_present())          # never the other way

    def _bot(self):
        bot = IncentiveMarketMaker(Client(), live=True)
        bot._sib = sib.Registry(sib.registry_path(self.shared), "b",
                                key_id="key-b").open()
        self.addCleanup(bot._sib.close)
        return bot

    def test_the_mirror_idles_and_pulls_while_the_primary_is_unguarded(self):
        self._touch(os.path.join(self.shared, sib.STATUS_FILE))    # running, no beat
        bot = self._bot()
        with mock.patch.object(IncentiveMarketMaker, "cancel_all_bot_orders",
                               return_value=7) as ca, \
                mock.patch.object(bot.alerter, "alert") as alert:
            self.assertTrue(bot._sib_gate(time.time()))
        ca.assert_called_once()
        alert.assert_called_once()
        prim = sib.Registry(sib.registry_path(self.shared), "a", key_id="key-a").open()
        self.addCleanup(prim.close)
        prim.beat(guard=True)
        prim.publish_positions({})         # CAPS OVER BOTH ACCOUNTS: flat, and known to be
        with mock.patch.object(IncentiveMarketMaker, "cancel_all_bot_orders") as ca:
            self.assertFalse(bot._sib_gate(time.time()))
        ca.assert_not_called()

    def test_the_mirror_quotes_while_the_primary_is_down(self):
        p = os.path.join(self.shared, sib.STATUS_FILE)
        self._touch(p)
        os.utime(p, (time.time() - 3600, time.time() - 3600))
        bot = self._bot()
        prim = sib.Registry(sib.registry_path(self.shared), "a", key_id="key-a").open()
        self.addCleanup(prim.close)
        prim.publish_positions({T: (900.0, 40.0)})       # what it held when it stopped
        self.assertFalse(bot._sib_gate(time.time()))

    def test_the_mirror_copies_the_primarys_inputs_every_cycle(self):
        self._touch(os.path.join(self.shared, sib.STATUS_FILE))
        os.utime(os.path.join(self.shared, sib.STATUS_FILE),
                 (time.time() - 3600, time.time() - 3600))
        bot = self._bot()
        bot._sib_sync = sib.InputSync(self.shared, self.own)
        self._touch(os.path.join(self.shared, "market_stop.json"), '{"X": 1}')
        bot._sib_gate(time.time())
        self.assertTrue(os.path.exists(os.path.join(self.own, "market_stop.json")))
        os.remove(os.path.join(self.shared, "market_stop.json"))
        bot._sib_gate(time.time())
        self.assertFalse(os.path.exists(os.path.join(self.own, "market_stop.json")))

    def test_keyed_refreshers_are_not_run(self):
        with mock.patch.object(imm, "MIRROR_SKIP_REFRESHERS", frozenset({"ca-fair"})):
            self.assertTrue(imm.mirror_skips_refresher("ca-fair"))
            self.assertFalse(imm.mirror_skips_refresher("rain-fair"))


class TestAttach(unittest.TestCase):
    """attach_sibling: the live start's mirror checks."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="imm_attach_")
        self.shared = os.path.join(self.root, "incentive-mm")
        self.own = os.path.join(self.root, "incentive-mm-b")
        os.makedirs(self.shared)
        os.makedirs(self.own)
        with open(os.path.join(self.shared, sib.STATUS_FILE), "w") as f:
            f.write("{}")
        self.client = Client()
        self.bot = IncentiveMarketMaker(self.client, live=True)
        self.addCleanup(lambda: self.bot._sib is not None and self.bot._sib.close())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _env(self, instance, sibling, status_dir, key="key-self"):
        return [mock.patch.object(imm, "INSTANCE", instance),
                mock.patch.object(imm, "SIBLING", sibling),
                mock.patch.object(imm, "STATUS_DIR", status_dir),
                mock.patch.object(imm, "SHARED_DIR", self.shared),
                mock.patch.object(imm, "KEY_ID", key)]

    def _attach(self, *patches):
        for p in patches:
            p.start()
        try:
            return self.bot.attach_sibling()
        finally:
            for p in reversed(patches):
                p.stop()

    def _other(self, inst, key):
        r = sib.Registry(sib.registry_path(self.shared), inst, key_id=key).open()
        self.addCleanup(r.close)
        return r

    def test_an_unmirrored_primary_starts_and_creates_nothing(self):
        self.assertIsNone(self._attach(*self._env("a", "", self.shared)))
        self.assertFalse(os.path.exists(sib.registry_path(self.shared)))
        self.assertIsNone(self.bot._sib)

    def test_an_unguarded_primary_is_refused_while_the_mirror_quotes(self):
        self._other("b", "key-b").beat()
        why = self._attach(*self._env("a", "", self.shared))
        self.assertIn("IMM_SIBLING=b", why)

    def test_a_guarded_primary_attaches_and_beats(self):
        self.assertIsNone(self._attach(*self._env("a", "b", self.shared, "key-a")))
        self.assertIsNotNone(self.bot._sib)
        self.assertIn("a", self._other("b", "key-b").beats())

    def test_the_mirror_needs_its_own_dir(self):
        why = self._attach(*self._env("b", "a", self.shared, "key-b"))
        self.assertIn("its own state", why)

    def test_the_mirror_refuses_the_primarys_account(self):
        with mock.patch.object(imm.imm_account, "resolve",
                               return_value=mock.Mock(key_id="key-a")):
            self.client.api_keys = {"api_keys": [{"api_key_id": "key-b"},
                                                 {"api_key_id": "key-a"}]}
            why = self._attach(*self._env("b", "a", self.own, "key-b"))
            self.assertIn("IS the primary's", why)
            self.client.api_keys = {"api_keys": [{"api_key_id": "key-b"}]}
            self.assertIsNone(self._attach(*self._env("b", "a", self.own, "key-b")))

    def test_a_shared_order_id_refuses_the_start(self):
        self._other("a", "key-a").sync_live([("imm-x", "o-77", T, "bid", 40.0, None)])
        self.client.api_keys = {"api_keys": [{"api_key_id": "key-b"}]}
        self.client.orders = [{"order_id": "o-77", "client_order_id": "imm-x", "ticker": T,
                               "status": "resting", "side": "yes", "action": "buy",
                               "yes_price": 40}]
        with mock.patch.object(imm.imm_account, "resolve",
                               return_value=mock.Mock(key_id="key-a")):
            why = self._attach(*self._env("b", "a", self.own, "key-b"))
        self.assertIn("ONE account", why)

    def test_a_clash_file_refuses_the_start(self):
        with open(os.path.join(self.own, sib.CLASH_FILE), "w") as f:
            f.write("x")
        with mock.patch.object(imm.imm_account, "resolve",
                               return_value=mock.Mock(key_id="key-a")):
            why = self._attach(*self._env("b", "a", self.own, "key-b"))
        self.assertIn(sib.CLASH_FILE, why)

    # THE TWO ACCOUNTS' KEY LISTS (Jack 2026-12-07: "Yes, build them"). Since
    # the 12/07 rotation the primary's client signs with the account's second
    # key (key-a2 here) while KEY_ID stays the first, the account's label.

    def _published(self):
        return self._other("z", "key-z").accounts()

    def _as_b(self, key="key-b"):
        with mock.patch.object(imm.imm_account, "resolve",
                               return_value=mock.Mock(key_id="key-a")):
            return self._attach(*self._env("b", "a", self.own, key))

    def test_the_mirror_does_not_start_without_its_own_key_list(self):
        why = self._as_b()                          # GET /api_keys fails
        self.assertIn("could not read this account's API keys", why)
        self.assertIsNone(self.bot._sib)
        self.assertEqual(self._published(), {})

    def test_the_mirror_refuses_an_account_that_holds_the_primarys_signing_key(self):
        """After the first key's revoke, a mirror set up by mistake with the
        primary's second key: no label matches, the key lists do."""
        self._other("a", "key-a").publish_account("key-a2", ["key-a2"])
        self.client.key_id = "key-a2"
        self.client.api_keys = {"api_keys": [{"api_key_id": "key-a2"}]}
        why = self._as_b("key-a2")
        self.assertIn("ONE Kalshi account", why)
        self.assertNotIn("b", self._published())    # a refused start publishes nothing

    def test_the_mirror_on_its_own_account_starts_and_publishes(self):
        self._other("a", "key-a").publish_account("key-a2", ["key-a", "key-a2"])
        self.client.api_keys = {"api_keys": [{"api_key_id": "key-b"},
                                             {"api_key_id": "key-b2"}]}
        self.assertIsNone(self._as_b())
        b = self._published()["b"]
        self.assertEqual((b["sign_key"], b["keys"]), ("key-b", {"key-b", "key-b2"}))

    def test_the_primary_publishes_its_signing_key_and_its_list(self):
        self.client.key_id = "key-a2"
        self.client.api_keys = {"api_keys": [{"api_key_id": "key-a"},
                                             {"api_key_id": "key-a2"}]}
        self.assertIsNone(self._attach(*self._env("a", "b", self.shared, "key-a")))
        a = self._published()["a"]
        self.assertEqual((a["sign_key"], a["keys"]), ("key-a2", {"key-a", "key-a2"}))

    def test_the_primary_starts_when_its_list_cannot_be_read(self):
        """Its quoting must not hang on one read: the signing key alone is
        published, and still names its account to the mirror's check."""
        self.client.key_id = "key-a2"
        self.assertIsNone(self._attach(*self._env("a", "b", self.shared, "key-a")))
        a = self._published()["a"]
        self.assertEqual((a["sign_key"], a["keys"]), ("key-a2", set()))

    def test_the_primary_refuses_a_running_mirror_on_its_account(self):
        b = self._other("b", "key-x")
        b.publish_account("key-x", ["key-x"])
        b.beat()
        self.client.api_keys = {"api_keys": [{"api_key_id": "key-a"},
                                             {"api_key_id": "key-x"}]}
        why = self._attach(*self._env("a", "b", self.shared, "key-a"))
        self.assertIn("ONE Kalshi account", why)

    def test_the_primary_ignores_a_stopped_mirrors_row(self):
        b = sib.Registry(sib.registry_path(self.shared), "b", key_id="key-x",
                         clock=lambda: time.time() - 3600).open()
        self.addCleanup(b.close)
        b.publish_account("key-x", ["key-x"])
        b.beat()                                    # an hour ago
        self.client.api_keys = {"api_keys": [{"api_key_id": "key-a"},
                                             {"api_key_id": "key-x"}]}
        self.assertIsNone(self._attach(*self._env("a", "b", self.shared, "key-a")))


class TestMain(unittest.TestCase):
    def test_a_wrong_instance_marker_is_refused(self):
        with mock.patch.object(imm, "build_client") as bc:
            self.assertEqual(imm.main(["--instance", "b"]), 2)
        bc.assert_not_called()

    def test_a_misconfigured_account_is_refused_before_any_client(self):
        bad = imm.imm_account.Account("", None, "instance b key, unset", error="unset")
        with mock.patch.object(imm, "IMM_ACCOUNT", bad), \
                mock.patch.object(imm, "build_client") as bc:
            self.assertEqual(imm.main(["--live"]), 2)
        bc.assert_not_called()


class TestUnmirroredPrimaryUnchanged(unittest.TestCase):
    def test_no_registry_no_rows(self):
        bot = IncentiveMarketMaker(Client(), live=True)
        self.assertIsNone(bot._sib)
        self.assertTrue(bot.place_order(Quote(T, "bid", 45, 10), time.time()))
        self.assertEqual(imm.SIBLING, "")
        self.assertEqual(imm.INSTANCE, "a")
        self.assertEqual(imm.IncentiveMarketMaker.TAG, "IMM")
        self.assertFalse(os.path.exists(sib.registry_path(imm.SHARED_DIR)))


if __name__ == "__main__":
    unittest.main()
