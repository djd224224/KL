"""imm_single_instance: one live IMM bot per instance (2026-12-17).

Two bots traded account A at once for 9 hours on 12/16-17 (runs d3be0d67 and
3cf29701), unseen. A live bot now holds an OS lock on one byte of
<status dir>/imm_live_<instance>.lock for its life; a second live start of the
instance waits for an exiting holder, then refuses. Every case runs in a temp
folder; nothing here touches the live run-logs.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

import imm_single_instance as si

HERE = os.path.dirname(os.path.abspath(__file__))


class _Dir(unittest.TestCase):
    def setUp(self):
        # cleanups run last-in first-out: a test's child process is killed and
        # every lock released before the folder goes
        td = tempfile.TemporaryDirectory(prefix="imm-single-")
        self.addCleanup(td.cleanup)
        self.dir = td.name
        self.locks = []
        self.addCleanup(lambda: [lk.release() for lk in self.locks])

    def _take(self, instance="a", run="run1", wait=0.0, **kw):
        lk, holder = si.acquire(self.dir, instance, run, wait=wait, **kw)
        if lk is not None:
            self.locks.append(lk)
        return lk, holder


class TestAcquire(_Dir):
    def test_the_first_start_holds_the_lock_and_says_who_holds_it(self):
        lk, holder = self._take(run="aaaa1111", pid=4242)
        self.assertIsNotNone(lk)
        self.assertTrue(lk.held)
        self.assertEqual(holder, {})
        note = si.read_holder(si.paths(self.dir, "a")[1])
        self.assertEqual((note["pid"], note["run_id"], note["instance"]), (4242, "aaaa1111", "a"))
        self.assertTrue(note["started_utc"].endswith("Z"))

    def test_a_second_start_is_refused_and_told_who_holds_it(self):
        self._take(run="aaaa1111", pid=4242)
        lk2, holder = self._take(run="bbbb2222")
        self.assertIsNone(lk2)
        self.assertEqual((holder["pid"], holder["run_id"]), (4242, "aaaa1111"))
        # the refused start did not overwrite the holder's note
        self.assertEqual(si.read_holder(si.paths(self.dir, "a")[1])["run_id"], "aaaa1111")

    def test_a_released_lock_is_taken_by_the_next_start(self):
        lk, _ = self._take(run="aaaa1111")
        lk.release()
        self.assertFalse(lk.held)
        lk2, _ = self._take(run="bbbb2222")
        self.assertIsNotNone(lk2)
        self.assertEqual(si.read_holder(si.paths(self.dir, "a")[1])["run_id"], "bbbb2222")

    def test_a_start_waits_for_a_holder_that_is_exiting(self):
        # a planned restart's predecessor may still be tearing down: the new
        # start polls, and takes the lock the moment it frees
        first, _ = self._take(run="old00000")
        t = [1000.0]
        slept = []

        def sleep(s):
            slept.append(s)
            t[0] += s
            if len(slept) == 3:
                first.release()

        lk, holder = self._take(run="new00000", wait=45.0, poll=1.0,
                                clock=lambda: t[0], sleep=sleep)
        self.assertIsNotNone(lk)
        self.assertEqual(slept, [1.0, 1.0, 1.0])

    def test_the_wait_is_bounded(self):
        self._take(run="old00000")
        t = [1000.0]

        def sleep(s):
            t[0] += s

        lk, holder = self._take(run="new00000", wait=10.0, poll=1.0,
                                clock=lambda: t[0], sleep=sleep)
        self.assertIsNone(lk)
        self.assertEqual(holder["run_id"], "old00000")
        self.assertGreaterEqual(t[0], 1010.0)
        self.assertLess(t[0], 1012.0)

    def test_instances_do_not_block_each_other(self):
        # the mirror (instance b) is guarded by its own registry, not this lock
        a, _ = self._take(instance="a", run="aaaa")
        b, _ = self._take(instance="b", run="bbbb")
        self.assertIsNotNone(a)
        self.assertIsNotNone(b)
        self.assertNotEqual(a.path, b.path)

    def test_a_missing_folder_is_made(self):
        sub = os.path.join(self.dir, "new", "incentive-mm")
        lk, _ = si.acquire(sub, "a", "run1", wait=0)
        self.locks.append(lk)
        self.assertIsNotNone(lk)
        self.assertTrue(os.path.isfile(si.paths(sub, "a")[0]))


_HOLDER = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
import imm_single_instance as si
lk, _ = si.acquire(sys.argv[2], "a", "child000", wait=0)
print("HELD" if lk else "REFUSED", flush=True)
time.sleep(120)
"""


class TestAcrossProcesses(_Dir):
    """The lock is the operating system's: another process sees it, and a
    kill frees it -- no stale lock to clear by hand."""

    def _child(self):
        p = subprocess.Popen([sys.executable, "-c", _HOLDER, HERE, self.dir],
                             stdout=subprocess.PIPE, text=True)
        self.addCleanup(lambda: (p.kill(), p.wait(10), p.stdout.close()))
        self.assertEqual(p.stdout.readline().strip(), "HELD")
        return p

    def test_another_process_holding_it_refuses_this_one(self):
        self._child()
        lk, holder = self._take(run="parent00")
        self.assertIsNone(lk)
        self.assertEqual(holder["run_id"], "child000")

    def test_a_killed_holder_frees_the_lock(self):
        p = self._child()
        p.kill()
        p.wait(10)
        lk = None
        for _ in range(50):                 # the OS frees it as the process ends
            lk, _h = self._take(run="parent00")
            if lk is not None:
                break
            time.sleep(0.1)
        self.assertIsNotNone(lk)


class TestRefusalAndAlert(_Dir):
    def test_the_refusal_names_the_holder_and_the_way_out(self):
        msg = si.refusal("a", {"pid": 2492, "run_id": "d3be0d67",
                               "started_utc": "2026-12-16T20:51:44Z"}, 45, "X.lock")
        for part in ("instance a", "pid 2492", "run d3be0d67", "2026-12-16T20:51:44Z",
                     "waited 45s", "places nothing", "run_incentive_mm_hidden.vbs",
                     "IMM_SINGLE_INSTANCE=0"):
            self.assertIn(part, msg)
        self.assertIn("holder unknown", si.refusal("a", {}, 0, "X.lock"))

    def test_one_alert_an_hour_across_processes(self):
        self.assertTrue(si.alert_due(self.dir, "a", now=10_000.0))
        self.assertFalse(si.alert_due(self.dir, "a", now=10_000.0 + 3599))
        self.assertTrue(si.alert_due(self.dir, "a", now=10_000.0 + 3601))
        self.assertTrue(si.alert_due(self.dir, "b", now=10_000.0 + 3602))


class TestKnobs(unittest.TestCase):
    def test_on_unless_zero(self):
        self.assertTrue(si.enabled({}))
        self.assertTrue(si.enabled({"IMM_SINGLE_INSTANCE": "1"}))
        self.assertFalse(si.enabled({"IMM_SINGLE_INSTANCE": "0"}))

    def test_wait(self):
        self.assertEqual(si.wait_secs({}), 45.0)
        self.assertEqual(si.wait_secs({"IMM_SINGLE_INSTANCE_WAIT_SECS": "90"}), 90.0)
        self.assertEqual(si.wait_secs({"IMM_SINGLE_INSTANCE_WAIT_SECS": "-5"}), 0.0)
        self.assertEqual(si.wait_secs({"IMM_SINGLE_INSTANCE_WAIT_SECS": "x"}), 45.0)

    def test_the_refused_code_is_the_launchers(self):
        with open(os.path.join(HERE, "run_incentive_mm.ps1"), encoding="utf-8-sig") as f:
            self.assertIn(f"if ($code -eq {si.REFUSED_EXIT})", f.read())


if __name__ == "__main__":
    unittest.main()
