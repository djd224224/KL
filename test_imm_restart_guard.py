"""imm_restart_guard.py against a simulated box: nothing here touches the bot, its task or its files."""
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone

import imm_restart_guard as g

HERE = os.path.dirname(os.path.abspath(__file__))
NEW, OLD_BYTES = b"new launcher", b"old launcher"
T0 = 1_000_000.0


class Box(g.Ops):
    """One bot, its launcher and its task. `works` says which launcher bytes quote."""

    def __init__(self, **kw):
        self.dir = tempfile.mkdtemp()
        super().__init__(repo=self.dir, status_dir=self.dir)
        self.t, self.works, self.first = T0, (NEW, OLD_BYTES), 300
        self.disk, self.calls, self.lines = NEW, [], []
        self.pids, self.born, self.loaded = [(0, 1), (3, 2)], T0 - 9999, OLD_BYTES
        self.quotes, self.rcs, self.task_why, self.next = 2700, [0], "", 10
        self.unread = 0               # chain reads that fail
        self.trickle = 0              # orders keep being placed until this long after the start
        self.two = False
        self.__dict__.update(kw)

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def say(self, line):
        self.lines.append(line)

    def parses(self, path):
        return ""

    def busy(self):
        return ""

    def old_file(self, sha, path):
        return OLD_BYTES

    def up(self):
        self.two = self.two or bool(self.pids)
        self.pids, self.born, self.loaded = [(0, self.next), (3, self.next + 1)], self.t, self.disk
        self.next += 2

    def chain(self):
        self.t += 2
        if self.unread:
            self.unread -= 1
            return None
        return list(self.pids)

    def status(self):
        if self.pids and self.loaded in self.works and self.t - self.born >= self.first:
            return {"at": self.t - 5, "quotes": self.quotes if self.born > T0 else 2700}
        return {"at": min(self.born, T0) - 5, "quotes": 2700}

    def order_bytes(self):
        return int(min(self.t - self.born, self.trickle)) if self.pids else 0

    def restart(self, handoff=True, now=False):
        self.calls.append(("restart", handoff, now))
        rc = self.rcs.pop(0) if self.rcs else 0
        self.t += 240
        if rc != g.NEEDS_ELEVATION:
            self.pids = []
            if rc == 0:
                self.up()
        return rc

    def start_task(self):
        self.calls.append("start_task")
        if not self.task_why:
            self.up()
        return self.task_why

    def start_direct(self):
        self.calls.append("start_direct")
        self.up()

    def write(self, path, data):
        self.calls.append(("write", path))
        self.disk = data


class TestGuard(unittest.TestCase):
    def go(self, **kw):
        box = Box(**kw)
        rc = g.run(box, "a93f835")
        self.assertFalse(box.two, "a second bot was started")
        return rc, box

    def test_a_good_restart_is_left_alone(self):
        rc, box = self.go()
        self.assertEqual((rc, box.calls), (g.OK, [("restart", True, False)]))

    def test_a_slow_first_cycle_is_not_rolled_back(self):
        rc, box = self.go(first=11 * 60)                       # the slowest measured is 7.2 min
        self.assertEqual((rc, len(box.calls)), (g.OK, 1))

    def test_still_placing_orders_gets_the_longer_limit(self):
        rc, box = self.go(first=16 * 60, trickle=16 * 60)
        self.assertEqual((rc, len(box.calls)), (g.OK, 1))
        rc, box = self.go(first=16 * 60)                       # the same bot, placing nothing
        self.assertGreater(len(box.calls), 1)

    def test_a_new_launcher_that_does_not_quote_goes_back_to_the_old_one(self):
        rc, box = self.go(works=(OLD_BYTES,))
        self.assertEqual(rc, g.OLD)
        self.assertEqual(box.calls, [("restart", True, False), ("write", "run_incentive_mm.ps1"),
                                     ("restart", False, True)])   # no cycle done: no book to wait for
        self.assertEqual(box.loaded, OLD_BYTES)
        self.assertLess(box.t - T0, 30 * 60, "back within the 30 minutes Jack named")

    def test_quoting_a_fraction_of_the_book_is_not_quoting(self):
        rc, box = self.go(quotes=300)
        self.assertEqual(rc, g.DOWN)
        self.assertIn(("restart", True, True), box.calls)      # it did a cycle: its book is handed over

    def test_a_task_that_was_left_stopped_is_started(self):
        rc, box = self.go(rcs=[1])
        self.assertEqual((rc, box.calls), (g.OK, [("restart", True, False), "start_task"]))

    def test_a_task_that_will_not_start_falls_back_to_the_launcher_itself(self):
        rc, box = self.go(rcs=[1], task_why="its state is Ready")
        self.assertEqual((rc, box.calls), (g.OK, [("restart", True, False), "start_task", "start_direct"]))

    def test_a_restart_script_that_hangs_is_followed_up_too(self):
        rc, box = self.go(rcs=[-1])
        self.assertEqual((rc, box.calls[1:]), (g.OK, ["start_task"]))

    def test_a_refused_restart_leaves_the_old_bot_and_says_so(self):
        rc, box = self.go(rcs=[g.NEEDS_ELEVATION])
        self.assertEqual((rc, box.calls), (g.OLD, [("restart", True, False)]))

    def test_an_unreadable_process_list_never_starts_a_bot(self):
        box = Box(pids=[], unread=1)
        self.assertEqual(g.ensure_up(box, 0), 0)
        self.assertEqual(box.calls, [])
        box = Box(pids=[])                                     # read once as empty, then unreadable
        reads = [[], None]
        box.chain = lambda: reads.pop(0)
        self.assertEqual(g.ensure_up(box, 0), 0)
        self.assertEqual(box.calls, [])

    def test_no_way_back_means_no_restart(self):
        box = Box()

        def gone(sha, path):
            raise ValueError("no such commit")
        box.old_file = gone
        self.assertEqual(g.run(box, "nope"), g.REFUSED)
        box = Box()
        box.parses = lambda path: "Missing closing '}'"
        self.assertEqual(g.run(box, "a93f835"), g.REFUSED)
        self.assertEqual(box.calls, [])

    def test_a_bot_that_is_not_quoting_beforehand_is_not_restarted(self):
        box = Box()
        box.status = lambda: {"at": box.t - 3600, "quotes": 2700}
        self.assertEqual(g.run(box, "a93f835"), g.REFUSED)
        self.assertEqual(box.calls, [])

    def test_another_landing_is_waited_for_and_then_given_up_on(self):
        box = Box()
        hhmm = time.strftime("%H:%M", time.localtime(box.t))
        said = ["1 change(s) queued to land", ""]
        box.busy = lambda: said.pop(0)
        self.assertEqual(g.wait_until(box, hhmm), "")
        box.busy = lambda: "1 change(s) queued to land"
        self.assertIn("queued", g.wait_until(box, hhmm))
        self.assertEqual(box.calls, [])


class TestTheRealReads(unittest.TestCase):
    """The parts that talk to PowerShell and git, on files and a task name of this test's own."""

    def test_parse_check_and_git_bytes(self):
        d = tempfile.mkdtemp()
        ops = g.Ops(repo=HERE, status_dir=d)
        good, bad = os.path.join(d, "good.ps1"), os.path.join(d, "bad.ps1")
        for path, text in ((good, "$a = 1\n"), (bad, "if ($a {\n")):
            with open(path, "w") as f:
                f.write(text)
        self.assertEqual(ops.parses(good), "")
        self.assertTrue(ops.parses(bad))
        with self.assertRaises(ValueError):
            ops.old_file("HEAD", "no_such_file.ps1")
        self.assertIn(b"while ($true)", ops.old_file("HEAD", "run_incentive_mm.ps1"))

    def test_the_task_start_is_restart_imms_own_checked_start(self):
        ops = g.Ops(repo=HERE, status_dir=tempfile.mkdtemp(), task="KL no such task (test)")
        real = ops._ps
        ops._ps = lambda code, timeout=120: real("$StartWaitSecs = 2; " + code, timeout)
        self.assertIn("its state is unreadable", ops.start_task())

    def test_status_reads_the_quotes(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "status_incentive_mm.json"), "w") as f:
            f.write('{"updated_at": "2026-12-23T02:21:48Z", '
                    '"markets_line": "1968/2472 mkts quoted (2787 quotes), est $1405.76/day"}')
        s = g.Ops(repo=HERE, status_dir=d).status()
        self.assertEqual(s, {"quotes": 2787,
                             "at": datetime(2026, 12, 23, 2, 21, 48, tzinfo=timezone.utc).timestamp()})


if __name__ == "__main__":
    unittest.main()
