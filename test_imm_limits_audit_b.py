"""THE TWO ACCOUNTS IN THE LIMITS AUDIT (Jack 2027-01-01: "Build both"): a second pass over
account B's bot, and the both_accounts rule -- a side resting past what its cap leaves
beside the other account's position. Temp folders and canned reads only."""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

import imm_test_sandbox
imm_test_sandbox.install()

import imm_limits_audit as A
import imm_sibling
import test_imm_limits_audit as T

AHEAD = T.AHEAD


def setUpModule():
    T.setUpModule()


def tearDownModule():
    T.tearDownModule()


class TestBothAccountsRule(unittest.TestCase):
    W = {"KX-A": dict(T.FULL, max_position=300)}

    def _run(self, orders, pos=None, beside=None, **kw):
        br, warns, cover = A.evaluate(T.T0, T.cfg(waves=self.W, **kw), T.knobs(usd_basis=False), orders,
                                      pos or {}, beside=beside)
        return [f for f in br if f["rule"] == "both_accounts"], cover

    def test_a_side_past_the_room_the_other_leaves(self):
        o = [T.order("KX-A", "bid", 5, 300)]
        self.assertEqual(self._run(o)[0], [])
        self.assertEqual(self._run(o, beside={"KX-A": -250.0})[0], [])      # the other way: nothing
        f, cover = self._run(o, beside={"KX-A": 250.0})
        self.assertEqual([(x["ticker"], x["side"]) for x in f], [("KX-A", "bid")])
        self.assertIn("50 left of its 300 cap", f[0]["detail"])
        self.assertEqual(cover["both_accounts"], {"held_by_other": 1, "sides_checked": 1})
        self.assertEqual(self._run([T.order("KX-A", "bid", 5, 50)], beside={"KX-A": 250.0})[0], [])

    def test_a_close_of_our_own_position_is_never_a_breach(self):
        o = [T.order("KX-A", "bid", 5, 120)]
        self.assertEqual(self._run(o, pos={"KX-A": -120.0}, beside={"KX-A": 9000.0})[0], [])
        self.assertEqual(len(self._run([T.order("KX-A", "bid", 5, 200)], pos={"KX-A": -120.0},
                                       beside={"KX-A": 9000.0})[0]), 1)

    def test_it_is_the_bots_own_rule(self):
        for cap in (40, 300):
            for held in (-500, -20, 0, 20, 290, 400):
                for sib in (-50, 0, 10, 280, 5000):
                    room = max(0.0, imm_sibling.room_beside(cap - held, sib, max(0.0, -held)))
                    for n in (1, room, room + 2, room + 400):
                        got = A.past_both(cap, held, n, sib, 0.0, 1.0)
                        self.assertEqual(got is not None, sib > 0 and n > room + 1.0, (cap, held, sib, n))

    def test_a_cheap_books_size(self):
        c = {"KX-C": {"side": "yes", "px": 2, "size": 500, "stop": AHEAD}}
        k = T.knobs()
        cf = T.cfg(cheap=c, k=k)
        self.assertIn("KX-C", cf["cheap"], "the fixture entry must load, or this tests nothing")
        o = [T.order("KX-C", "bid", 2, 500)]
        for beside, want in (({}, 0), ({"KX-C": 200.0}, 1), ({"KX-C": -200.0}, 0)):
            br, _w, _c = A.evaluate(T.T0, cf, k, o, {}, beside=beside)
            self.assertEqual(sum(f["rule"] == "both_accounts" for f in br), want, beside)


class TestBesideBook(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="la_b_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.a = os.path.join(self.root, "incentive-mm")
        self.b = self.a + "-b"
        for d in (self.a, self.b):
            os.makedirs(d)

    def test_each_reads_the_others_published_book(self):
        self.assertEqual(A.beside_book(self.a), {})
        p = imm_sibling.registry_path(self.a)
        for inst, book in (("a", {"KX-A": (7.0, 40.0)}), ("b", {"KX-A": (-3.0, 40.0)})):
            r = imm_sibling.Registry(p, inst).open()
            r.publish_positions(book)
            r.close()
        self.assertEqual(A.beside_book(self.a), {"KX-A": -3.0})
        self.assertEqual(A.beside_book(self.b), {"KX-A": 7.0})

    def test_an_older_registry_has_nothing_to_count(self):
        os.makedirs(os.path.join(self.a, "mirror"))
        sqlite3.connect(imm_sibling.registry_path(self.a)).close()
        self.assertEqual(A.beside_book(self.b), {})

    def _main(self, seen, rc=(0, 0)):
        def run(args, *a, **k):
            seen.append(args.status_dir)
            return rc[len(seen) - 1]
        with mock.patch.object(A, "run", run), contextlib.redirect_stdout(io.StringIO()):
            return A.main(["run", "--status-dir", self.a])

    def test_b_is_audited_once_it_has_a_state_and_the_worse_code_is_returned(self):
        seen = []
        self._main(seen)
        self.assertEqual(seen, [self.a])
        with open(os.path.join(self.b, "imm_state.json"), "w") as f:
            json.dump({}, f)
        seen = []
        self.assertEqual(self._main(seen, rc=(0, 3)), 3)
        self.assertEqual([os.path.normpath(x) for x in seen], [self.a, self.b])
        self.assertTrue(os.path.isdir(os.path.join(self.b, "limits_audit")))
        seen = []
        with mock.patch.dict(os.environ, {"IMM_REPORT_B": "0"}):
            self._main(seen)
        self.assertEqual(seen, [self.a])

    def test_bs_alerts_say_so_and_as_do_not_change(self):
        got = []
        send = lambda *a: got.append(a) or 0  # noqa: E731
        A.sender_for(A.instance_of(self.a), send)("t", "IMM LIMITS: 1", "see run-logs/incentive-mm/limits_audit", False)
        A.sender_for(A.instance_of(self.b), send)("t", "IMM LIMITS: 1", "see run-logs/incentive-mm/limits_audit", False)
        self.assertEqual(got[0], ("t", "IMM LIMITS: 1", "see run-logs/incentive-mm/limits_audit", False))
        self.assertTrue(got[1][1].startswith("IMM LIMITS: 1") and got[1][1].endswith("[ACCOUNT B]"))
        self.assertIn("run-logs/incentive-mm-b/limits_audit", got[1][2])


if __name__ == "__main__":
    unittest.main()
