"""imm_code_watch.py against a simulated box, and once against real processes, files and git in a
scratch folder: nothing here touches the bot, its task or its files."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import imm_code_watch as w  # noqa: E402

g = w.g
HERE = os.path.dirname(os.path.abspath(__file__))
BOT, FAIR, CCL = "incentive_mm.py", "cpi_fair.py", "ccl_fair.py"
T0 = 1_000_000.0
BACK = "IMM: new code did not quote, the old code is back"


class Box(w.Ops):
    """One bot under a launcher that relaunches it 30 s after an exit. The first word of
    incentive_mm.py is what its code does: old and new quote, crash dies after 5 s, mute runs its
    cycles and quotes nothing, few quotes a little, hang never finishes a cycle."""

    def __init__(self, **kw):
        self.dir = tempfile.mkdtemp()
        super().__init__(repo=self.dir, status_dir=self.dir)
        self.t = T0
        self.disk = {BOT: b"old", FAIR: b"fair 1", CCL: b"ccl 1"}
        self.when = dict.fromkeys(self.disk, T0 - 9000)
        self.history = dict(self.disk)
        self.launcher, self.next, self.relaunch = True, 10, None
        self.first, self.trickle = 300, 0      # s to the first cycle; s of placing after a start
        self.kalshi, self.landing, self.guard, self.state = "", False, False, "Running"
        self.lines, self.mails, self.restarts, self.placed = [], [], [], 0
        self.start()
        self.born = T0 - 7000
        self.last = {"at": T0 - 5, "quotes": 2700}
        self.__dict__.update(kw)

    # the box
    def start(self):
        self.pid, self.next = self.next, self.next + 1
        self.born, self.code, self.exit_at = self.t, self.disk[BOT].split()[0], None

    def stop(self, wait):
        self.pid, self.relaunch = None, self.t + wait

    def sleep(self, s):
        end = self.t + s
        while self.t < end:
            self.t = min(self.t + 5, end)
            if self.pid is None:
                if self.launcher and self.t >= self.relaunch:
                    self.start()
                continue
            up = self.t - self.born
            if self.code == b"crash" and up >= 5:
                self.stop(30)
            elif self.exit_at and self.t >= self.exit_at:
                self.stop(2)
            else:
                self.placed += up <= self.trickle
                if up >= self.first and self.code != b"hang":
                    self.last = {"at": self.t, "quotes": {b"mute": 0, b"few": 900}.get(self.code, 2600)}

    def land(self, **files):
        """New files on disk; the bot restarts itself a minute later."""
        for name, data in files.items():
            self.disk[name + ".py"], self.when[name + ".py"] = data, self.t
        self.exit_at = self.t + 60

    def ticks(self, st, minutes):
        """The task, every 2 minutes: [(exit code, what it saw)]."""
        out, end = [], self.t + minutes * 60
        while self.t < end:
            out.append(w.tick(self, st))
            self.sleep(120)
        return out

    # what the watch reads and does
    def now(self):
        return self.t

    def say(self, line):
        self.lines.append(line)

    def started(self, pid):
        return self.born if pid == self.pid else None

    def live(self):
        return self.pid and {"run_id": f"run{self.pid}", "pid": self.pid, "started": self.born,
                             "modules": [FAIR, CCL]}

    def status(self):
        return self.last

    def read(self, path):
        return self.disk.get(path, b""), self.when.get(path, 0.0)

    def write(self, path, data):
        self.disk[path], self.when[path] = data, self.t

    def code_at(self, path, t):
        return self.history[path]

    def chain(self):
        return [(0, 1)] * self.launcher + ([(3, self.pid)] if self.pid else [])

    def order_bytes(self):
        return self.placed

    def task_state(self):
        return self.state

    def start_task(self):
        raise AssertionError("the watch started the task")

    start_direct = start_task

    def restart_python(self, handoff):
        self.restarts.append(handoff)
        self.stop(2 if handoff else 30)
        return 0

    def kalshi_closed(self):
        return self.kalshi

    def landing_lock(self):
        return None if self.landing else "lock"

    def guard_lock(self):
        return None if self.guard else "lock"

    def email(self, subject, body):
        self.mails.append((subject, body))

    def head(self):
        return "abc1234"


def watched(**kw):
    """A box whose old code the watch has seen quoting."""
    box, st = Box(**kw), {}
    seen = w.tick(box, st)
    assert seen == (g.OK, "quoting: 2700"), seen
    box.sleep(120)
    return box, st


class TestGoesBack(unittest.TestCase):
    def check(self, code, restarts):
        box, st = watched()
        box.land(incentive_mm=code, cpi_fair=b"fair 2")
        t = box.t
        seen = box.ticks(st, 45)
        self.assertEqual([rc for rc, _ in seen if rc], [g.OLD])
        self.assertEqual(box.disk, {BOT: b"old", FAIR: b"fair 1", CCL: b"ccl 1"})
        self.assertEqual(box.when[CCL], T0 - 9000, "a file that had not changed was written")
        self.assertEqual((box.code, box.last["quotes"]), (b"old", 2600))
        self.assertEqual(box.restarts, restarts)
        self.assertEqual([m[0] for m in box.mails], [BACK])
        self.assertIn(f"{FAIR}, {BOT}", box.mails[0][1])
        self.assertIn("abc1234", next(ln for ln in box.lines if "GOING BACK" in ln))
        after = (box.when[BOT] - t) / 60
        self.assertTrue(12 <= after <= 24, after)
        return box, st

    def test_code_that_crashes(self):
        self.check(b"crash", [])                                # the launcher picks the old files up

    def test_code_that_runs_and_quotes_nothing(self):
        self.check(b"mute", [True])                             # its book is handed over

    def test_code_that_quotes_under_half(self):
        self.check(b"few", [True])

    def test_code_that_never_finishes_a_cycle_is_not_asked_for_its_book(self):
        self.check(b"hang", [False])

    def test_the_limits_are_12_min_and_18_while_orders_are_placed(self):
        for trickle, low, high in ((0, 12, 16), (10 ** 6, 18, 22)):
            box, st = watched(trickle=trickle)
            box.land(incentive_mm=b"hang")
            t = box.t
            box.ticks(st, 40)
            after = (box.when[BOT] - t) / 60
            self.assertTrue(low <= after <= high, (trickle, after))

    def test_old_code_that_does_not_help_is_said_and_not_tried_twice(self):
        box, st = watched()
        box.land(incentive_mm=b"crash")
        box.ticks(st, 6)
        box.first = 10 ** 9                                     # something else is wrong too
        seen = box.ticks(st, 90)
        self.assertEqual([rc for rc, _ in seen if rc], [g.DOWN])
        self.assertEqual(len(box.mails), 1)
        self.assertIn("IMM IS NOT QUOTING", box.mails[0][0])

    def test_the_next_change_is_watched_too(self):
        box, st = self.check(b"crash", [])
        box.land(incentive_mm=b"new")
        box.ticks(st, 20)
        self.assertEqual((box.code, len(box.mails)), (b"new", 1))
        box.land(incentive_mm=b"mute")
        box.ticks(st, 40)
        self.assertEqual((box.code, len(box.mails)), (b"new", 2))

    def test_a_landing_under_way_is_waited_for_but_not_for_ever(self):
        box, st = watched(landing=True)
        box.land(incentive_mm=b"crash")
        t = box.t
        box.ticks(st, 25)
        self.assertEqual(box.disk[BOT], b"crash")
        box.ticks(st, 40)
        self.assertEqual(box.disk[BOT], b"old")
        self.assertTrue(32 <= (box.when[BOT] - t) / 60 <= 36)


class TestLeavesAlone(unittest.TestCase):
    def untouched(self, box, st, minutes=60):
        disk = dict(box.disk)
        seen = box.ticks(st, minutes)
        self.assertEqual((box.disk, box.restarts, box.mails), (disk, [], []))
        self.assertFalse([rc for rc, _ in seen if rc])
        return seen

    def test_code_that_quotes(self):
        for first in (120, 9 * 60):
            box, st = watched(first=first)
            box.land(incentive_mm=b"new", ccl_fair=b"ccl 2")
            self.untouched(box, st)
            self.assertEqual(st["good"]["run_id"], f"run{box.pid}")
            self.assertEqual(st["good"]["files"][CCL], w.digest(b"ccl 2"))
            # only the copies of the code that is good now are kept
            self.assertEqual(set(os.listdir(box.path(w.COPIES))), set(st["good"]["files"].values()))

    def test_every_reason_that_is_not_the_code(self):
        def file(name):
            return lambda box: open(box.path(name), "w").close()

        def status(**s):
            return lambda box: setattr(box, "raw_status", lambda: s)

        def hold(box):
            file("restart_in_progress.json")(box)
            real = os.path.getmtime
            patch = mock.patch.object(w.os.path, "getmtime", lambda p: (
                box.t - 60 if p.endswith("restart_in_progress.json") else real(p)))
            patch.start()
            self.addCleanup(patch.stop)
        ahead = datetime.fromtimestamp(T0 + 10 ** 6, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for said, why in (
                ("a HALT file", file("HALT")), ("a UNWIND_ONLY file", file("UNWIND_ONLY")),
                ("loss halt", status(halted_until=T0 + 10 ** 6)),
                ("low-risk stop", status(low_risk={"on": True, "tripped_at": "x", "out_until": ahead})),
                ("low-risk stop", status(low_risk={"on": True, "tripped_at": "x"})),
                ("Kalshi: closed", lambda box: setattr(box, "kalshi", "Kalshi: closed")),
                ("the guard is", lambda box: setattr(box, "guard", True)),
                ("no launcher is up", lambda box: box.__dict__.update(launcher=False)),
                ("a restart is under way", hold)):
            with self.subTest(said):
                box, st = watched()
                box.land(incentive_mm=b"crash")
                why(box)
                self.assertIn(said, self.untouched(box, st)[-1][1])
                self.assertIsNone(st["down_since"])

    def test_the_clock_starts_when_the_reason_ends(self):
        box, st = watched(kalshi="Kalshi: closed")
        box.land(incentive_mm=b"crash")
        self.untouched(box, st, 120)
        box.kalshi, t = "", box.t
        box.ticks(st, 30)
        self.assertTrue(12 <= (box.when[BOT] - t) / 60 <= 16)

    def test_a_low_risk_stop_that_is_over_is_no_reason(self):
        box = Box(raw_status=lambda: {"halted_until": T0 - 5, "low_risk": {
            "tripped_at": "x", "out_until": "1970-01-02T00:00:00Z"}})
        self.assertEqual(w.excuse(box), "")

    def test_no_quotes_on_unchanged_code_and_in_the_process_that_quoted(self):
        box, st = watched()
        box.stop(30)                                            # a crash of the good code
        box.first = 10 ** 9
        self.assertIn("is the code that did", self.untouched(box, st)[-1][1])
        box, st = watched()
        box.code = b"mute"
        box.disk[BOT] = b"landed, not loaded yet"
        self.assertIn("in the process that did", self.untouched(box, st)[-1][1])

    def test_a_box_that_slept(self):
        box, st = watched()
        box.land(incentive_mm=b"crash")
        box.ticks(st, 10)
        box.sleep(8 * 3600)
        self.assertEqual(w.tick(box, st), (g.OK, "not quoting on new code for 0 min"))

    def test_nothing_is_known_yet(self):
        box = Box(last={"at": T0 - 8000, "quotes": 2700})
        box.code = b"crash"
        box.disk[BOT] = b"crash"
        self.assertIn("no code has been seen", self.untouched(box, {}, 30)[-1][1])

    def test_line_endings_are_not_a_change(self):
        box, st = watched()
        box.disk[BOT], st["good"]["files"][BOT] = b"old\r\n", w.digest(b"old\n")
        self.assertEqual(w.changed(box, st["good"]), [])


class TestTheCopies(unittest.TestCase):
    def test_code_that_landed_after_the_start_is_not_what_the_bot_runs(self):
        box, st = Box(), {}
        box.land(incentive_mm=b"crash")                         # on disk, not loaded yet
        w.tick(box, st)
        self.assertEqual(st["good"]["files"][BOT], w.digest(b"old"))
        box.ticks(st, 40)
        self.assertEqual((box.disk[BOT], box.code), (b"old", b"old"))

    def test_code_the_bot_would_not_load_is_not_what_it_runs(self):
        """STAY ON BAD CODE (Jack 2026-12-23): the bot quotes on beside new code that does not
        load. Were it to stop for another reason, the launcher would start it on that code."""
        box, st = watched()
        box.land(incentive_mm=b"crash")
        box.exit_at = None                                      # it does not leave
        self.assertEqual({rc for rc, _ in box.ticks(st, 60)}, {g.OK})
        self.assertEqual((box.disk[BOT], box.code, box.mails), (b"crash", b"old", []))
        self.assertEqual(st["good"]["files"][BOT], w.digest(b"old"))
        box.stop(30)
        box.ticks(st, 40)
        self.assertEqual((box.disk[BOT], box.code), (b"old", b"old"))
        self.assertEqual([m[0] for m in box.mails], [BACK])

    def test_a_module_loaded_later_is_added(self):
        box, st = watched()
        live = box.live()
        box.disk["late.py"], box.when["late.py"] = b"late", T0
        box.live = lambda: {**live, "modules": [FAIR, CCL, "late.py"]}
        w.tick(box, st)
        self.assertEqual(st["good"]["files"]["late.py"], w.digest(b"late"))
        self.assertTrue(os.path.exists(box.path(w.COPIES, w.digest(b"late"))))

    def test_a_copy_that_cannot_be_made_keeps_the_older_good_code(self):
        box, st = watched()
        old = dict(st["good"])
        box.land(incentive_mm=b"new")
        box.sleep(600)
        box.when[CCL] = box.t
        box.code_at = mock.Mock(side_effect=ValueError("no history"))
        rc, saw = w.tick(box, st)
        self.assertEqual((rc, st["good"]), (1, old))
        self.assertIn("no history", saw)

    def test_a_damaged_copy_writes_nothing_and_is_said(self):
        box, st = watched()
        with open(box.path(w.COPIES, w.digest(b"old")), "wb") as f:
            f.write(b"half a fi")
        box.land(incentive_mm=b"crash", cpi_fair=b"fair 2")
        self.assertEqual([rc for rc, _ in box.ticks(st, 24) if rc], [g.DOWN])
        self.assertEqual((box.disk[BOT], box.disk[FAIR]), (b"crash", b"fair 2"))
        self.assertIn("could not be put back", box.mails[0][0])


class TestMain(unittest.TestCase):
    def test_the_state_outlives_a_run_and_the_off_file_stops_it(self):
        box = Box()
        with mock.patch("builtins.print") as out:
            self.assertEqual(w.main(["tick"], box), g.OK)
            self.assertEqual(w.load(box)["good"]["quotes"], 2700)
            self.assertEqual(w.main(["status"], box), g.OK)
            self.assertEqual(json.loads(out.call_args[0][0])["good"]["files"], 3)
            box.land(incentive_mm=b"crash")
            open(box.path(w.OFF), "w").close()
            for _ in range(20):
                box.sleep(120)
                self.assertEqual(w.main(["tick"], box), g.OK)
            self.assertEqual(box.disk[BOT], b"crash")
            self.assertEqual(w.main(["what"], box), g.REFUSED)


class TestTheRealReads(unittest.TestCase):
    def test_a_kalshi_that_is_closed_or_cannot_be_read_is_a_reason(self):
        import imm_limits_audit
        ops = w.Ops(repo=HERE, status_dir=tempfile.mkdtemp())
        for paused, said in ((set(), ""), ({3}, ""), ({-1}, "Kalshi: n"), ({0}, "Kalshi: n"), (None, "Kalshi: n")):
            with mock.patch.object(imm_limits_audit, "read_exchange_paused", lambda get: (paused, "n")):
                self.assertEqual(ops.kalshi_closed(), said)

    def test_the_restart_script_takes_the_switches(self):
        ops, ran = w.Ops(repo=HERE, status_dir=tempfile.mkdtemp()), []
        real = subprocess.run

        def library(cmd, **kw):                                 # the script's library mode: it touches nothing
            ran.append(cmd[6:])
            return real(cmd + ["-LibraryOnly"], **kw)
        with mock.patch.object(w.subprocess, "run", library):
            self.assertEqual([ops.restart_python(h) for h in (True, False)], [0, 0])
        plain = ["-Instance", "a", "-Now"]
        self.assertEqual(ran, [plain, plain + ["-NoHandoff"]])

    def test_the_guard_and_the_watch_take_turns(self):
        ops = w.Ops(repo=HERE, status_dir=tempfile.mkdtemp())
        mine = ops.guard_lock()
        self.assertTrue(mine)
        with mock.patch.object(g.kl_ship.time, "monotonic", mock.Mock(side_effect=[0, 9])):
            self.assertIsNone(ops.guard_lock())
        mine.release()


FAKE_BOT = """import json, os, time, uuid, m1
if CRASH:
    raise SystemExit("new code")
def put(name, d):
    p = os.path.join("run-logs", "incentive-mm", name)
    with open(p + ".tmp", "w") as f:
        json.dump(d, f)
    os.replace(p + ".tmp", p)
put("bot_modules.json", {"pid": os.getpid(), "run_id": uuid.uuid4().hex[:8], "module_watch": True,
                         "modules": ["m1.py"]})
while True:
    put("status_incentive_mm.json", {"updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                     "markets_line": "9/9 mkts quoted (%d quotes)" % m1.N})
    if os.path.exists("exit_now"):
        os.remove("exit_now")
        raise SystemExit(0)
    time.sleep(0.3)
"""
FAKE_LAUNCHER = """import subprocess, sys, time
while True:
    subprocess.run([sys.executable, "-B", "incentive_mm.py"], stderr=subprocess.DEVNULL)
    time.sleep(0.5)
"""


class TestDrill(unittest.TestCase):
    """Real processes, files, locks and git; only the limits, the process finder, Kalshi and the
    mail are not the box's own."""

    def test_the_old_code_comes_back(self):
        # The drill's processes and git history keep the box's own clock, which the weekly clock
        # sweep cannot shift: under a shift the watch's own clock runs days ahead of both, it
        # answered DOWN (6) where the drill expects OLD (4), and that read as a date bomb
        # (R-261227-02). On the box's own clock, the sweep's +0 run included, the drill runs whole.
        moved = time.time() - getattr(time.time, "__wrapped__", time.time)()
        if abs(moved) > 60:
            self.skipTest(f"the clock sweep moved this process's clock by {moved / 86400:+.0f} d; "
                          "the drill's real processes and git keep the box's")
        d = tempfile.mkdtemp()
        sd = os.path.join(d, "run-logs", "incentive-mm")
        os.makedirs(sd)

        def put(name, text):
            with open(os.path.join(d, name), "w", newline="\n") as f:
                f.write(text)

        def git(*args):
            return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                                  check=True, capture_output=True, text=True).stdout
        put(".gitignore", "run-logs/\nexit_now\n__pycache__/\n")
        put("incentive_mm.py", FAKE_BOT.replace("CRASH", "False"))
        put("m1.py", "N = 100\n")
        git("init", "-q", "-b", "main")
        git("add", "-A")
        git("commit", "-q", "-m", "old")
        time.sleep(1.1)
        launcher = subprocess.Popen([sys.executable, "-c", FAKE_LAUNCHER], cwd=d)
        me = w.psutil.Process(launcher.pid)

        def stop(procs):
            for p in procs:
                try:
                    p.kill()
                except w.psutil.Error:
                    pass
        self.addCleanup(launcher.wait, 10)
        self.addCleanup(lambda: stop([me, *me.children(recursive=True)]))
        mails = []

        class Ops(w.Ops):
            def chain(self):
                return [(0, me.pid)] + [(3, p.pid) for p in me.children()]

            def restart_python(self, handoff):
                stop(me.children(recursive=True))
                return 0

            def kalshi_closed(self):
                return ""

            def email(self, subject, body):
                mails.append(subject)
        ops, st, said = Ops(repo=d, status_dir=sd), {}, []

        def tick_until(done, limit=60):
            end = time.time() + limit
            while time.time() < end:
                rc, saw = w.tick(ops, st)
                said.append(saw)
                if done(rc, saw):
                    return rc
                time.sleep(0.3)
            self.fail(f"not within {limit} s: {said[-3:]}")
        with mock.patch.multiple(g, LIMIT_MIN=0.4, HARD_LIMIT_MIN=0.6, POLL_S=0.3), \
                mock.patch.multiple(w, LIMIT_MIN=0.05, HARD_LIMIT_MIN=0.1), mock.patch("builtins.print"):
            tick_until(lambda rc, saw: saw == "quoting: 100")
            for name, text in (("m1.py", "N = 3\n"),                                # up, 3 quotes of 100
                               ("incentive_mm.py", FAKE_BOT.replace("CRASH", "True"))):   # a crash loop
                run = st["good"]["run_id"]
                put(name, text)
                git("commit", "-qam", "new " + name)
                put("exit_now", "")                                                 # it restarts itself
                self.assertEqual(tick_until(lambda rc, saw: rc), g.OLD, said[-3:])
                tick_until(lambda rc, saw: saw == "quoting: 100")
                self.assertNotEqual(st["good"]["run_id"], run)
                self.assertEqual(git("status", "--porcelain").split(), ["M", name])    # back, not committed
                git("commit", "-qam", "revert")
        self.assertEqual(mails, [BACK] * 2)


if __name__ == "__main__":
    unittest.main()
