"""imm_restart_guard.py against a simulated box: nothing here touches the bot, its task or its files."""
import os
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import imm_restart_guard as g  # noqa: E402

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
        self.running = False          # the task reads Running
        self.paused = False           # the task reads Disabled
        self.__dict__.update(kw)

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def say(self, line):
        self.lines.append(line)

    def parses(self, path):
        return ""

    def landing_lock(self):
        return "lock"

    def unsettled(self):
        return ""

    def running_code(self):
        return {"run_incentive_mm.ps1": "a93f835"}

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

    def task_running(self):
        return self.running

    def task_paused(self):
        return self.paused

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
        rc = g.run(box)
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
        self.assertEqual((rc, box.calls), (g.NEEDS_ELEVATION, [("restart", True, False)]))

    def test_an_unreadable_process_list_never_starts_a_bot(self):
        box = Box(pids=[], unread=1)
        self.assertEqual(g.ensure_up(box, 0), 0)
        self.assertEqual(box.calls, [])
        box = Box(pids=[])                                     # read once as empty, then unreadable
        reads = [[], None]
        box.chain = lambda: reads.pop(0)
        self.assertEqual(g.ensure_up(box, 0), 0)
        self.assertEqual(box.calls, [])

    def test_a_running_task_is_not_started_again_nor_doubled_by_the_launcher(self):
        box = Box(pids=[], running=True)            # its launcher is up, not readable yet
        self.assertEqual((g.ensure_up(box, 0), box.calls), (0, []))
        box = Box(pids=[], task_why="its state is Queued")      # it runs a moment after the check
        states = [False, True]
        box.task_running = lambda: states.pop(0)
        self.assertEqual((g.ensure_up(box, 0), box.calls), (1, ["start_task"]))

    def test_a_disabled_task_is_a_pause(self):
        box = Box(pids=[], paused=True)
        self.assertEqual((g.ensure_up(box, 0), box.calls), (0, []))

    def test_the_guard_waits_for_the_code_watch_and_then_refuses(self):
        box = Box()
        other = g.guard_lock(box.status_dir)                 # imm_code_watch.py is at work
        clock = mock.Mock(side_effect=[0, 59, 61])
        with mock.patch.object(g.kl_ship.time, "monotonic", clock):
            self.assertEqual((g.main(["run"], box), box.calls), (g.REFUSED, []))
        other.release()
        self.assertEqual((g.main(["run"], box), box.calls), (g.OK, [("restart", True, False)]))
        self.assertTrue(other.acquire(0))                    # given back when it ended
        other.release()

    def test_no_way_back_means_no_restart(self):
        box = Box()

        def gone(sha, path):
            raise ValueError("no such commit")
        box.old_file = gone
        self.assertEqual(g.run(box), g.REFUSED)
        box = Box()
        box.parses = lambda path: "Missing closing '}'"
        self.assertEqual(g.run(box), g.REFUSED)
        self.assertEqual(box.calls, [])

    def test_running_code_that_cannot_be_read_means_no_restart(self):
        box = Box()

        def unread():
            raise ValueError("the running code could not be read")
        box.running_code = unread
        self.assertEqual((g.run(box), box.calls), (g.REFUSED, []))
        box.running_code = dict                  # another landing has restarted it on main's code
        self.assertEqual((g.run(box), box.calls), (g.REFUSED, []))

    def test_a_bot_that_is_not_quoting_beforehand_is_not_restarted(self):
        box = Box()
        box.status = lambda: {"at": box.t - 3600, "quotes": 2700}
        self.assertEqual(g.run(box), g.REFUSED)
        self.assertEqual(box.calls, [])

    def test_a_landing_and_a_first_cycle_are_waited_for_and_then_given_up_on(self):
        box = Box()
        hhmm = time.strftime("%H:%M", time.localtime(box.t))
        locks, said = [None, None, "lock"], ["first cycle", "first cycle", ""]
        box.landing_lock = lambda: locks.pop(0)              # asked for no more once it is held
        box.unsettled = lambda: said.pop(0)
        self.assertEqual(g.wait_until(box, hhmm), ("", "lock"))
        self.assertEqual((locks, said), ([], []))
        t = box.t
        box.landing_lock = lambda: None
        self.assertEqual(g.wait_until(box, hhmm), ("a landing is under way", None))
        self.assertLess(box.t - t, 20 * 60)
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
        self.assertFalse(ops.task_running() or ops.task_paused())
        ops._ps = lambda code, timeout=120: "STATE=Disabled"
        self.assertEqual((ops.task_running(), ops.task_paused()), (False, True))

    def test_the_running_code_is_read_from_mains_own_history(self):
        d = tempfile.mkdtemp()

        def git(*args):
            subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                           check=True, capture_output=True)

        def commit(files):
            for name, text in files.items():
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
            git("add", "-A")
            git("commit", "-q", "-m", "x")
            time.sleep(2.1)                       # the history is read to the second
            # git stamps its history, and Windows a process's start, on the box's own clock, and the
            # weekly clock sweep shifts only this process's: read the clock the shift wraps, or a
            # shifted run looks like a date bomb (R-261227-03; test_restart_imm does the same)
            return getattr(time.time, "__wrapped__", time.time)() - 1
        git("init", "-q", "-b", "main")
        names = [*g.kl_ship.LAUNCHER_FILES, "incentive_mm.py", "m1.py", "m2.py", "tool.py"]
        t_launcher = commit({n: "1\n" for n in names})
        t_python = commit({"run_incentive_mm.ps1": "2\n", "m1.py": "2\n"})
        commit({"m2.py": "3\n", "tool.py": "3\n"})
        ops = g.Ops(repo=d, status_dir=d)
        ops.chain = lambda: [(0, 11), (3, 33)]
        born = {11: t_launcher, 33: t_python}
        live = {"pid": 33, "modules": ["m1.py", "m2.py"]}
        with mock.patch.object(g.kl_ship, "live_bot", lambda repo: live), \
                mock.patch.object(g.psutil, "Process", lambda pid: mock.Mock(create_time=lambda: born[pid])):
            back = ops.running_code()
            # the launcher's change came after the launcher started, m2's after the python did;
            # m1's is what the python runs, and tool.py is not the bot's
            self.assertEqual(sorted(back), ["m2.py", "run_incentive_mm.ps1"])
            self.assertEqual([ops.old_file(s, f).strip() for f, s in sorted(back.items())], [b"1", b"1"])
            born[11] = t_launcher - 86400         # older than the history: unknown, not a guess
            with self.assertRaises(ValueError):
                ops.running_code()

    def test_the_landing_lock_is_kl_ships_own(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, "run-logs", "ship"))
        ops = g.Ops(repo=d, status_dir=d)
        batch = g.kl_ship.FileLock(os.path.join(d, "run-logs", "ship", g.kl_ship.BATCH_LOCK))
        self.assertTrue(batch.acquire(0))                    # a window batch is being landed
        self.assertIsNone(ops.landing_lock())
        batch.release()
        mine = ops.landing_lock()
        self.assertIsNotNone(mine)
        self.assertFalse(batch.acquire(0))                   # nothing lands during the restart
        mine.release()

    def test_a_bot_in_its_first_cycle_is_not_settled(self):
        d = tempfile.mkdtemp()
        ops = g.Ops(repo=d, status_dir=d)
        ops.chain = lambda: [(0, 11), (3, 33)]
        ops.status = lambda: {"at": 1000.0, "quotes": 2700}
        for born, said in ((900.0, ""), (1100.0, "first cycle")):
            with mock.patch.object(g.psutil, "Process", lambda pid: mock.Mock(create_time=lambda: born)):
                self.assertIn(said, ops.unsettled())
                self.assertEqual(bool(said), bool(ops.unsettled()))
        ops.chain = lambda: [(0, 11)]                        # the launcher between two pythons
        self.assertIn("first cycle", ops.unsettled())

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
