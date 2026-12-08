"""Tests for imm_sibling.py -- the IMM mirror's cross-account guard (the shared
order registry, its leases, heartbeats and footprint), the input sync, and
the split of every STATUS_DIR file incentive_mm names into the mirror's
inputs and each instance's own (Jack 2026-12-05: "want to mirror IMM bot on a
different kalshi account, and run both in parallel"). Temp folders only; no
incentive_mm import (its source is read as text)."""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import json
import multiprocessing
import os
import re
import shutil
import sqlite3
import tempfile
import time
import unittest

import imm_sibling as sib

HERE = os.path.dirname(os.path.abspath(__file__))


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


def _reg(path, inst, clock, **kw):
    return sib.Registry(path, inst, key_id=f"key-{inst}", run_id=f"run{inst}",
                        clock=clock, **kw).open()


class TestConfig(unittest.TestCase):
    def test_instance_default_and_letters(self):
        self.assertEqual(sib.instance_from_env({}), "a")
        self.assertEqual(sib.instance_from_env({"IMM_INSTANCE": " B "}), "b")
        for bad in ("ab", "1", "-"):
            with self.assertRaises(ValueError):
                sib.instance_from_env({"IMM_INSTANCE": bad})

    def test_sibling_defaults(self):
        self.assertEqual(sib.sibling_from_env("a", {}), "")          # unmirrored primary
        self.assertEqual(sib.sibling_from_env("a", {"IMM_SIBLING": "b"}), "b")
        self.assertEqual(sib.sibling_from_env("b", {}), "a")         # a mirror is always guarded
        with self.assertRaises(ValueError):
            sib.sibling_from_env("b", {"IMM_SIBLING": "b"})

    def test_shared_dir(self):
        a = os.path.join("x", "run-logs", "incentive-mm")
        b = os.path.join("x", "run-logs", "incentive-mm-b")
        self.assertEqual(sib.shared_dir_from_env(a, "a", {}), a)
        self.assertEqual(os.path.normcase(sib.shared_dir_from_env(b, "b", {})),
                         os.path.normcase(os.path.abspath(a)))
        self.assertEqual(sib.shared_dir_from_env(b, "b", {"IMM_SHARED_DIR": "q"}), "q")

    def test_skipped_refreshers(self):
        self.assertEqual(sib.skipped_refreshers("a", {}), frozenset())
        self.assertIn("ca-fair", sib.skipped_refreshers("b", {}))
        self.assertEqual(sib.skipped_refreshers("b", {"IMM_MIRROR_SKIP_REFRESHERS": "x, y"}),
                         frozenset({"x", "y"}))

    def test_crosses_and_toward(self):
        self.assertTrue(sib.crosses("bid", 50, 50))
        self.assertTrue(sib.crosses("bid", 50, 49.5))
        self.assertFalse(sib.crosses("bid", 50, 50.01))
        self.assertTrue(sib.crosses("ask", 50, 50))
        self.assertFalse(sib.crosses("ask", 50, 49.99))
        self.assertTrue(sib.takes_toward("bid", 40, 41))
        self.assertFalse(sib.takes_toward("bid", 41, 40))
        self.assertFalse(sib.takes_toward("bid", 40, 40))
        self.assertTrue(sib.takes_toward("ask", 60, 59))
        self.assertFalse(sib.takes_toward("ask", 59, 60))
        self.assertTrue(sib.takes_toward("ask", None, 60))


class TestRegistry(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm_sib_")
        self.path = sib.registry_path(self.dir)
        self.clock = Clock()
        self.a = _reg(self.path, "a", self.clock)
        self.b = _reg(self.path, "b", self.clock)

    def tearDown(self):
        self.a.close()
        self.b.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_take_refused_by_a_resting_sibling_order_it_would_cross(self):
        ok, _ = self.b.reserve_post("T", "ask", 50, "imm-b-1", expires=self.clock.t + 600)
        self.assertTrue(ok)
        lid, why = self.a.reserve_take("T", "bid", 50)          # a bid up to 50 reaches it
        self.assertIsNone(lid)
        self.assertIn("would be crossed", why)
        lid, _ = self.a.reserve_take("T", "bid", 49)            # short of it: fine
        self.assertIsNotNone(lid)
        self.assertIsNone(self.a.reserve_take("U", "bid", 99)[1] or None)  # another market

    def test_a_take_ignores_its_own_and_same_side_orders(self):
        self.assertTrue(self.a.reserve_post("T", "ask", 40, "imm-a-1")[0])
        self.assertTrue(self.b.reserve_post("T", "bid", 45, "imm-b-1")[0])
        lid, why = self.a.reserve_take("T", "bid", 60)          # own ask, sibling BID
        self.assertIsNotNone(lid, why)

    def test_lease_blocks_a_crossing_post_until_released(self):
        lid, _ = self.a.reserve_take("T", "bid", 50)
        self.assertIsNotNone(lid)
        ok, why = self.b.reserve_post("T", "ask", 50, "imm-b-1")
        self.assertFalse(ok)
        self.assertIn("in flight", why)
        self.assertTrue(self.b.reserve_post("T", "ask", 51, "imm-b-2")[0])   # out of reach
        self.assertTrue(self.b.reserve_post("T", "bid", 50, "imm-b-3")[0])   # same side
        self.a.release(lid)
        self.assertTrue(self.b.reserve_post("T", "ask", 50, "imm-b-4")[0])

    def test_lease_runs_out(self):
        lid, _ = self.a.reserve_take("T", "bid", 50)
        self.assertIsNotNone(lid)
        self.clock.t += self.a.lease_secs + 1
        self.assertTrue(self.b.reserve_post("T", "ask", 50, "imm-b-1")[0])

    def test_takes_block_each_other(self):
        lid, _ = self.a.reserve_take("T", "bid", 50)
        self.assertIsNotNone(lid)
        lid2, why = self.b.reserve_take("T", "ask", 48)
        self.assertIsNone(lid2)
        self.assertIn("in flight", why)

    def test_expired_sibling_order_does_not_block(self):
        self.assertTrue(self.b.reserve_post("T", "ask", 50, "imm-b-1",
                                            expires=self.clock.t + 10)[0])
        self.clock.t += 11
        self.assertIsNotNone(self.a.reserve_take("T", "bid", 55)[0])

    def test_settle_take_moves_the_row_and_drops_the_lease(self):
        self.assertTrue(self.a.reserve_post("T", "bid", 40, "imm-a-1")[0])
        self.a.confirm_post("imm-a-1", "oid-1")
        lid, _ = self.a.reserve_take("T", "bid", 45)
        self.a.settle_take(lid, "imm-a-1", "oid-1", "T", "bid", 45)
        rows = sqlite3.connect(self.path).execute(
            "SELECT px, state, order_id FROM orders WHERE instance='a'").fetchall()
        self.assertEqual(rows, [(45.0, "live", "oid-1")])
        self.assertEqual(sqlite3.connect(self.path).execute(
            "SELECT COUNT(*) FROM leases").fetchone()[0], 0)
        # the sibling's take is now judged against 45
        self.assertIsNone(self.b.reserve_take("T", "ask", 45)[0])
        self.assertIsNotNone(self.b.reserve_take("T", "ask", 46)[0])

    def test_settle_take_registers_a_taker_order(self):
        lid, _ = self.a.reserve_take("T", "ask", 30)
        self.a.settle_take(lid, "imm-a-take", "oid-t", "T", "ask", 30,
                           expires=self.clock.t + 600)
        self.assertIsNone(self.b.reserve_take("T", "bid", 31)[0])

    def test_forget_and_drop(self):
        self.assertTrue(self.b.reserve_post("T", "ask", 50, "imm-b-1")[0])
        self.b.confirm_post("imm-b-1", "oid-b1")
        self.b.forget_order("oid-b1")
        lid, _ = self.a.reserve_take("T", "bid", 60)
        self.assertIsNotNone(lid)
        self.assertFalse(self.b.reserve_post("T", "ask", 50, "imm-b-2")[0])   # the lease
        self.a.release(lid)
        self.assertTrue(self.b.reserve_post("T", "ask", 50, "imm-b-2")[0])
        self.b.drop("imm-b-2")
        self.assertIsNotNone(self.a.reserve_take("T", "bid", 60)[0])

    def test_sync_live_writes_the_read_and_ages_out_the_rest(self):
        rows = [("imm-b-1", "o1", "T", "ask", 50.0, None),
                ("imm-b-2", "o2", "T", "bid", 40.0, None)]
        self.assertEqual(self.b.sync_live(rows), (2, 0))
        self.assertEqual(self.b.sync_live(rows), (0, 0))             # unchanged: no writes
        self.assertIsNone(self.a.reserve_take("T", "bid", 50)[0])
        # the read no longer shows o1: kept for grace, then gone
        self.assertEqual(self.b.sync_live(rows[1:]), (0, 0))
        self.assertIsNone(self.a.reserve_take("T", "bid", 50)[0])
        self.clock.t += self.b.grace_secs + 1
        self.assertEqual(self.b.sync_live(rows[1:], complete=False), (0, 0))  # truncated read
        self.assertIsNone(self.a.reserve_take("T", "bid", 50)[0])
        self.assertEqual(self.b.sync_live(rows[1:]), (0, 1))
        self.assertIsNotNone(self.a.reserve_take("T", "bid", 50)[0])
        # a repriced order is rewritten
        self.assertEqual(self.b.sync_live([("imm-b-2", "o2", "T", "bid", 41.0, None)]), (1, 0))

    def test_sync_keeps_a_young_pending_row(self):
        self.assertTrue(self.b.reserve_post("T", "ask", 50, "imm-b-1")[0])
        self.assertEqual(self.b.sync_live([]), (0, 0))       # the read predates the send
        self.assertIsNone(self.a.reserve_take("T", "bid", 50)[0])

    def test_rows_survive_a_reopen(self):
        self.b.sync_live([("imm-b-1", "o1", "T", "ask", 50.0, None)])
        self.b.close()
        self.b = _reg(self.path, "b", self.clock)
        self.assertEqual(self.b.sync_live([("imm-b-1", "o1", "T", "ask", 50.0, None)]), (0, 0))

    def test_fail_closed(self):
        self.b.close()
        ok, why = self.b.reserve_post("T", "ask", 50, "imm-b-1")
        self.assertFalse(ok)
        self.assertIn("registry error", why)
        lid, why = self.b.reserve_take("T", "ask", 50)
        self.assertIsNone(lid)
        self.assertIn("registry error", why)
        self.assertGreaterEqual(self.b.errors, 2)

    def test_locked_registry_refuses_after_the_busy_timeout(self):
        a = _reg(self.path, "a", self.clock, busy_timeout=0.2)
        hog = sqlite3.connect(self.path, isolation_level=None)
        hog.execute("BEGIN IMMEDIATE")
        try:
            t0 = time.time()
            ok, why = a.reserve_post("T", "bid", 50, "imm-a-1")
            self.assertFalse(ok)
            self.assertIn("registry error", why)
            self.assertLess(time.time() - t0, 5)
        finally:
            hog.execute("ROLLBACK")
            hog.close()
            a.close()

    def test_footprint(self):
        self.a.publish_footprint({"EV1", "EV2"})
        self.assertEqual(self.b.sibling_footprint(), frozenset({"EV1", "EV2"}))
        self.clock.t += self.b.footprint_max_age + 100
        self.assertEqual(self.b.sibling_footprint(), frozenset())
        self.a.publish_footprint({"EV1", "EV2"})        # republished: current again
        self.clock.t += 20
        self.assertEqual(self.b.sibling_footprint(), frozenset({"EV1", "EV2"}))
        self.assertEqual(self.a.sibling_footprint(), frozenset())   # never its own

    def test_beats_and_primary_state(self):
        status = os.path.join(self.dir, sib.STATUS_FILE)
        state, _ = sib.primary_state(self.b, self.dir, now=self.clock.t)
        self.assertEqual(state, "down")                  # no beat, no status file
        with open(status, "w") as f:
            f.write("{}")
        os.utime(status, (self.clock.t, self.clock.t))
        state, why = sib.primary_state(self.b, self.dir, now=self.clock.t)
        self.assertEqual(state, "unguarded", why)        # running without the guard
        self.assertTrue(self.a.beat(guard=True))
        self.assertEqual(sib.primary_state(self.b, self.dir, now=self.clock.t)[0], "guarded")
        self.clock.t += 600
        self.assertEqual(sib.primary_state(self.b, self.dir, now=self.clock.t)[0], "down")
        self.b.close()
        self.assertEqual(sib.primary_state(self.b, self.dir, now=self.clock.t)[0], "error")

    def test_start_refusal(self):
        # unguarded primary: refused while the mirror is quoting
        self.assertIsNone(sib.start_refusal(self.a, "a", "", "key-a"))
        self.b.beat()
        why = sib.start_refusal(self.a, "a", "", "key-a")
        self.assertIn("IMM_SIBLING=b", why)
        self.clock.t += 1000                             # its beat is stale...
        self.assertIsNone(sib.start_refusal(self.a, "a", "", "key-a"))
        self.b.sync_live([("imm-b-1", "o1", "T", "ask", 50.0, self.clock.t + 600)])
        self.assertIsNotNone(sib.start_refusal(self.a, "a", "", "key-a"))   # ...its orders are not
        # guarded: refused on the same key
        self.assertIsNone(sib.start_refusal(self.a, "a", "b", "key-a"))
        self.assertIn("same Kalshi key", sib.start_refusal(self.a, "a", "b", "key-b"))

    def test_sibling_order_ids(self):
        self.b.sync_live([("imm-b-1", "o1", "T", "ask", 50.0, None)])
        self.assertEqual(self.a.sibling_order_ids(), {"o1"})
        self.assertEqual(self.b.sibling_order_ids(), set())

    # THE TWO ACCOUNTS' KEY LISTS (Jack 2026-12-07: "Yes, build them")

    def test_published_accounts_are_the_other_instances(self):
        self.assertTrue(self.a.publish_account("sign-a2", ["sign-a2", "label-a", ""]))
        self.assertEqual(self.a.accounts(), {})                 # never its own
        got = self.b.accounts()
        self.assertEqual(set(got), {"a"})
        self.assertEqual((got["a"]["sign_key"], got["a"]["keys"], got["a"]["ts"]),
                         ("sign-a2", {"sign-a2", "label-a"}, self.clock.t))
        self.clock.t += 5
        self.a.publish_account("sign-a2", [])                   # a failed read: replaced
        self.assertEqual(self.b.accounts()["a"]["keys"], set())

    def test_same_account_keys(self):
        f = sib.same_account_keys
        self.assertEqual(f("k1", ["k1", "k2"], "k3", ["k3"]), set())        # two accounts
        self.assertEqual(f("k1", ["k1", "k2"], "k2", ["k2", "k1"]), {"k1", "k2"})
        self.assertEqual(f("k1", [], "k2", ["k2", "k1"]), {"k1"})    # my list unread
        self.assertEqual(f("k1", [], "k1", []), {"k1"})              # both unread, one key
        self.assertEqual(f("k1", [], "k2", []), set())
        self.assertEqual(f("", [""], "", [""]), set())               # nothing known

    def test_the_rotation_case_the_label_check_missed(self):
        """12/07: the primary's account signs with its second key while KEY_ID
        stays the first (the label). Once the first is revoked, a mirror set
        up by mistake with the second key shares no id with the label, but
        its account's list holds the key the primary signs with."""
        self.a.beat()                                             # beats its label, key-a
        self.a.publish_account("key-a2", ["key-a2"])              # after the revoke
        self.assertIsNone(sib.start_refusal(self.b, "b", "a", "key-a2"))   # the label check
        why = sib.account_refusal(self.b, "key-a2", ["key-a2"])
        self.assertIn("ONE Kalshi account", why)
        self.assertIn("key-a2"[:8], why)
        self.assertIsNone(sib.account_refusal(self.b, "key-b", ["key-b", "key-b2"]))

    def test_the_mirror_counts_an_old_row_of_the_primarys(self):
        self.a.publish_account("key-a", ["key-a", "key-a2"])
        self.clock.t += 30 * 86400                                # the primary long down
        self.assertIsNotNone(sib.account_refusal(self.b, "key-a2", ["key-a2"]))

    def test_the_primary_counts_only_a_running_mirror(self):
        self.b.publish_account("key-x", ["key-x"])                # a misconfigured run...
        self.assertIsNone(sib.account_refusal(self.a, "key-a", ["key-a", "key-x"],
                                              running_only=True))   # ...that never beat
        self.b.beat()
        why = sib.account_refusal(self.a, "key-a", ["key-a", "key-x"], running_only=True)
        self.assertIn("instance b", why)
        self.clock.t += 1000                                      # stopped since
        self.assertIsNone(sib.account_refusal(self.a, "key-a", ["key-a", "key-x"],
                                              running_only=True))
        self.assertIsNone(sib.account_refusal(None, "key-a", ["key-a"]))

    def test_an_existing_registry_gains_the_accounts_table(self):
        """The live registry predates the table: opening it adds the table and
        keeps every row."""
        self.b.sync_live([("imm-b-1", "o1", "T", "ask", 50.0, None)])
        db = sqlite3.connect(self.path)
        try:
            db.execute("DROP TABLE accounts")
            db.commit()
        finally:
            db.close()
        again = _reg(self.path, "a", self.clock)
        try:
            self.assertEqual(again.sibling_order_ids(), {"o1"})
            self.assertEqual(again.accounts(), {})
            self.assertTrue(self.b.publish_account("key-b", ["key-b"]))
            self.assertEqual(set(again.accounts()), {"b"})
        finally:
            again.close()


# ---- two processes on one registry -------------------------------------------

def _race_worker(path, inst, n, out_q, go):
    """`a` takes bid leases at 50, `b` posts asks at 50, n times each, both
    released by one start gate; after every success the process looks for the
    other's conflicting record. The guard holds iff none is ever found."""
    reg = sib.Registry(path, inst, busy_timeout=10.0).open()
    wins = violations = 0
    go.wait(60)
    for i in range(n):
        if inst == "a":
            lid, _ = reg.reserve_take("T", "bid", 50)
            if lid:
                wins += 1
                n_bad = reg._q("SELECT COUNT(*) FROM orders WHERE instance='b' AND "
                               "side='ask' AND px <= 50.000001")[0][0]
                violations += int(n_bad > 0)
                reg.release(lid)
        else:
            cid = f"imm-b-{i}"
            ok, _ = reg.reserve_post("T", "ask", 50, cid)
            if ok:
                wins += 1
                n_bad = reg._q("SELECT COUNT(*) FROM leases WHERE instance='a' AND "
                               "side='bid' AND px >= 49.999999 AND until >= ?",
                               (time.time(),))[0][0]
                violations += int(n_bad > 0)
                reg.drop(cid)
        # a breath between rounds, as a bot has (an HTTP call between registry
        # writes): a hot loop can win SQLite's write lock every time and starve
        # the other process, which tests nothing (seen 12/05: b 0 wins of 1500)
        time.sleep(0.001)
    reg.close()
    out_q.put((inst, wins, violations, reg.refusals))


class TestTwoProcesses(unittest.TestCase):
    def test_a_take_and_a_crossing_post_never_coexist(self):
        d = tempfile.mkdtemp(prefix="imm_sib_race_")
        try:
            path = sib.registry_path(d)
            sib.Registry(path, "a").open().close()          # schema first
            ctx = multiprocessing.get_context("spawn")
            q = ctx.Queue()
            go = ctx.Event()
            procs = [ctx.Process(target=_race_worker, args=(path, i, 1500, q, go))
                     for i in ("a", "b")]
            for p in procs:
                p.start()
            time.sleep(1.0)                                  # both open, then race
            go.set()
            res = {}
            for _ in procs:
                inst, wins, bad, refused = q.get(timeout=240)
                res[inst] = (wins, bad, refused)
            for p in procs:
                p.join(timeout=60)
            self.assertEqual(res["a"][1], 0, res)
            self.assertEqual(res["b"][1], 0, res)
            self.assertGreater(res["a"][0], 0, res)          # both paths exercised
            self.assertGreater(res["b"][0], 0, res)
            self.assertGreater(res["a"][2] + res["b"][2], 0, res)   # and they contended
        finally:
            shutil.rmtree(d, ignore_errors=True)


# ---- input sync ------------------------------------------------------------------

class TestInputSync(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="imm_sib_sync_")
        self.src = os.path.join(self.root, "incentive-mm")
        self.dst = os.path.join(self.root, "incentive-mm-b")
        os.makedirs(self.src)
        with open(os.path.join(self.src, sib.STATUS_FILE), "w") as f:
            f.write("{}")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _put(self, rel, text, base=None):
        p = os.path.join(base or self.src, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_copy_skip_remove(self):
        names = ("market_stop.json", "UNWIND_ONLY", "dashboard/cache/series_meta.json")
        s = sib.InputSync(self.src, self.dst, names)
        self._put("market_stop.json", '{"T": 1}')
        self._put("dashboard/cache/series_meta.json", "{}")
        out = s.run()
        self.assertEqual(sorted(out["copied"]),
                         ["dashboard/cache/series_meta.json", "market_stop.json"])
        with open(os.path.join(self.dst, "market_stop.json")) as f:
            self.assertEqual(f.read(), '{"T": 1}')
        self.assertEqual(s.run()["copied"], [])                    # unchanged: not again
        p = self._put("market_stop.json", '{"T": 2, "U": 3}')       # changed: again
        os.utime(p, (time.time() + 5, time.time() + 5))
        self.assertEqual(s.run()["copied"], ["market_stop.json"])
        self._put("UNWIND_ONLY", "")                                 # a switch turned on...
        self.assertEqual(s.run()["copied"], ["UNWIND_ONLY"])
        os.remove(os.path.join(self.src, "UNWIND_ONLY"))             # ...and off
        out = s.run()
        self.assertEqual(out["removed"], ["UNWIND_ONLY"])
        self.assertFalse(os.path.exists(os.path.join(self.dst, "UNWIND_ONLY")))
        self.assertEqual(out["errors"], [])

    def test_never_against_a_dir_that_is_not_the_primarys(self):
        self._put("market_stop.json", "{}", base=self.dst)
        os.remove(os.path.join(self.src, sib.STATUS_FILE))
        out = sib.InputSync(self.src, self.dst, ("market_stop.json",)).run()
        self.assertIn("not the primary's dir", out["skipped"])
        self.assertTrue(os.path.exists(os.path.join(self.dst, "market_stop.json")))
        out = sib.InputSync(os.path.join(self.root, "gone"), self.dst,
                            ("market_stop.json",)).run()
        self.assertTrue(out["skipped"])
        self.assertTrue(os.path.exists(os.path.join(self.dst, "market_stop.json")))

    def test_same_dir_does_nothing(self):
        self._put("market_stop.json", "{}")
        out = sib.InputSync(self.src, self.src + os.sep, ("market_stop.json",)).run()
        self.assertIn("same dir", out["skipped"])


# ---- every STATUS_DIR file of incentive_mm is placed -------------------------------

def _status_dir_names(src):
    names = set(re.findall(r'os\.path\.join\(STATUS_DIR,\s*"([^"]+)"', src))
    for const in re.findall(r'os\.path\.join\(STATUS_DIR,\s*([A-Z_]+)\)', src):
        m = re.search(r'^%s\s*=\s*"([^"]+)"' % const, src, re.M)
        if m:
            names.add(m.group(1))
    for m in re.finditer(r'os\.path\.join\(STATUS_DIR,\s*f"([A-Za-z_]+)\{', src):
        names.add(m.group(1))
    for m in re.finditer(r'os\.path\.join\(STATUS_DIR,\s*astest_knob\(', src):
        names.add("<astest_knob>")
    for m in re.finditer(r'^(ASTEST_[A-Z]+_STOP_FILE|ASTEST_STOP_FILE|ASTEST_PICK_FILE)\s*=\s*"([^"]+)"',
                         src, re.M):
        names.add(m.group(2))
    names.update(_off_file_names(src))
    return names


def _off_file_names(src):
    """The OFF FILES: names off_file_present joins under STATUS_DIR (a literal or
    a constant). The joins above miss them -- the helper joins its argument."""
    names = set(re.findall(r'off_file_present\(\s*"([^"]+)"', src))
    for const in re.findall(r'off_file_present\(\s*([A-Z_]+)', src):
        m = re.search(r'^%s\s*=\s*"([^"]+)"' % const, src, re.M)
        if m:
            names.add(m.group(1))
    return names


class TestEveryStatusFileIsPlaced(unittest.TestCase):
    def test_inputs_and_own_are_disjoint(self):
        self.assertEqual(set(sib.INPUT_FILES) & set(sib.OWN_FILES), set())

    def test_each_name_the_bot_joins_is_an_input_or_its_own(self):
        with open(os.path.join(HERE, "incentive_mm.py"), encoding="utf-8") as f:
            src = f.read()
        names = _status_dir_names(src)
        self.assertGreater(len(names), 60)        # the scan still finds them
        placed = set(sib.INPUT_FILES) | set(sib.OWN_FILES)
        prefixes = tuple(n for n in sib.OWN_FILES if n.endswith("_"))
        dirs = {n.split("/")[0] for n in sib.INPUT_FILES if "/" in n}
        missing = sorted(n for n in names
                         if n not in placed and n not in dirs
                         and not n.startswith(prefixes) and n not in
                         ("<astest_knob>", "name"))
        self.assertEqual(missing, [], "a STATUS_DIR file incentive_mm names is neither "
                         "an input the mirror copies (imm_sibling.INPUT_FILES) nor an "
                         "instance's own (OWN_FILES): place it")

    def test_the_astest_family_stop_files_are_inputs(self):
        with open(os.path.join(HERE, "incentive_mm.py"), encoding="utf-8") as f:
            src = f.read()
        stops = set(re.findall(r'^ASTEST_[A-Z]+_STOP_FILE\s*=\s*"([^"]+)"', src, re.M))
        self.assertTrue(stops)
        self.assertEqual(sorted(stops - set(sib.INPUT_FILES)), [])

    def test_the_off_files_are_inputs(self):
        # a switch Jack drops in the primary's dir turns the feature off on the
        # mirror too (merge of main 8de2ef8, 2026-12-06: four came in unplaced)
        with open(os.path.join(HERE, "incentive_mm.py"), encoding="utf-8") as f:
            src = f.read()
        offs = _off_file_names(src)
        self.assertGreaterEqual(len(offs), 4)     # the scan still finds them
        self.assertEqual(sorted(offs - set(sib.INPUT_FILES)), [])

    def test_p5_files_are_placed(self):
        # P5 (2026-12-06) joins its files in imm_defense, which the scan above does not
        # read: the weekly score's overrides are an input (a defense in logging only on
        # the primary is so on the mirror), the new-series registry is each instance's
        # own (each bot writes it)
        import imm_defense
        self.assertIn(imm_defense.OVERRIDES_FILE, sib.INPUT_FILES)
        self.assertIn(imm_defense.REGISTRY_FILE, sib.OWN_FILES)
        self.assertIn("fills_", sib.OWN_FILES)         # the sink the P5 loss halt reads back

    def test_keyed_fairs_are_inputs_for_skipped_refreshers(self):
        for f in ("lowt_fair.json", "lowt_period_fair.json", "hight_fair.json",
                  "carbon_arc_fair.json", "openrouter_fair.json", "gasbuddy_fair.json"):
            self.assertIn(f, sib.INPUT_FILES)
        self.assertEqual(len(sib.SKIP_REFRESHERS_DEFAULT), 6)


if __name__ == "__main__":
    unittest.main()
