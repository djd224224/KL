"""polymarket_code_watch.py against a simulated box, and once against real processes, files and git
in a scratch folder: nothing here touches the bot, its task or its files.
Run: python -m unittest test_polymarket_code_watch"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import polymarket_code_watch as w  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BOT, FAIR, CLIENT, READS = "polymarket_imm.py", "polymarket_fair.py", "polymarket_us_client.py", "kalshi_reads.py"
T0 = datetime(2027, 1, 5, 14, 0, tzinfo=timezone.utc).timestamp()          # a Tuesday morning in New York
BACK = "Polymarket bot: new code did not quote, the old code is back"
NOT_BACK = "POLYMARKET BOT IS NOT QUOTING: new code failed and the old code did not help"
BOOK = 1900


def bot(kind):
    return b"import polymarket_fair\nimport kalshi_reads\n# " + kind.encode()


class Box(w.Ops):
    """One bot under its task. The last word of polymarket_imm.py is what its code does: old and new
    quote, crash dies after 5 s, mute runs its passes and rests nothing, few rests 700, hang never
    writes a status, fade takes the last run's orders over and places none, slow and crawl build
    their book at 150 and 100 orders a minute."""

    def __init__(self, **kw):
        self.dir = tempfile.mkdtemp()
        super().__init__(repo=self.dir, test_dir=os.path.join(self.dir, "run", "fair-test"))
        os.makedirs(self.path("live"))
        self.t = T0
        self.disk = {BOT: bot("old"), FAIR: b"import polymarket_us_client\n# fair 1", CLIENT: b"# client 1",
                     READS: b"# reads 1", "polymarket_daily.py": b"# daily 1"}
        self.when = dict.fromkeys(self.disk, T0 - 9000)
        self.landed = [(T0 - 9000, dict(self.disk))]
        self.state, self.exch, self.landing, self.broken = "Ready", "", False, False
        self.lines, self.mails, self.restarts, self.forced, self.put = [], [], 0, 0, []
        self.proc = self.st = None
        self.start(T0 - 7000)
        self.st = {"run": self.proc["run"], "born": T0 - 6999, "written": T0 - 5, "at": T0 - 5, "quotes": BOOK,
                   "halted_until": 0.0, "closed": False}
        self.__dict__.update(kw)

    # the box
    def start(self, at=None):
        at = self.t if at is None else at
        self.proc = {"born": at, "kind": self.disk[BOT].split()[-1].decode(), "run": f"run {at:.0f}",
                     "had": self.st["quotes"] if self.st and at - self.st["at"] < 900 else 0}

    def land(self, **files):
        for path, data in files.items():
            self.disk[path.replace("__", ".")], self.when[path.replace("__", ".")] = data, self.t
        self.landed.append((self.t, dict(self.disk)))

    def step(self):
        p = self.proc
        if p is None:
            return
        age, kind = self.t - p["born"], "mute" if self.broken else p["kind"]
        if kind == "crash":
            self.proc = None if age >= 5 else p
            return
        if kind == "hang" or age < 30:
            return
        quotes = {"old": BOOK, "new": BOOK, "mute": 0, "few": 700, "fade": max(0, p["had"] - 130 * age / 60),
                  "slow": min(BOOK, 150 * age / 60), "crawl": min(BOOK, 100 * age / 60)}[kind]
        self.st = {"run": p["run"], "born": p["born"] + 1, "written": self.t, "at": self.t, "quotes": int(quotes),
                   "halted_until": 0.0, "closed": False, **p.get("says", {})}

    def sleep(self, s):
        end = self.t + s
        while self.t < end:
            self.t = min(self.t + 5, end)
            self.step()

    def now(self):
        return self.t

    def say(self, line):
        self.lines.append(line)

    def status(self):
        return self.st and dict(self.st)

    def process(self):
        return self.proc and self.proc["born"]

    def exists(self, path):
        return path in self.disk

    def read(self, path):
        return self.disk.get(path, b""), self.when.get(path, 0.0)

    def code_at(self, path, t):
        for at, files in reversed(self.landed):
            if at <= t and path in files:
                return files[path]
        raise ValueError(f"{path} was not on main then")

    def write(self, path, data):
        self.disk[path], self.when[path] = data, self.t
        self.put.append(path)

    def task_state(self):
        return "Running" if self.proc and self.state != "Disabled" else self.state

    def start_task(self):
        if self.proc is None and self.state != "Disabled":
            self.start()

    def stop_task(self):
        self.proc, self.forced = None, self.forced + 1

    def restart(self):
        self.restarts += 1
        if self.proc and self.proc["kind"] == "hang":
            self.sleep(180)
            return 1
        self.sleep(20)
        self.proc = None
        self.start()
        for _ in range(48):
            self.sleep(5)
            if self.st and self.st["run"] == self.proc["run"] if self.proc else False:
                return 0
        return 1

    def exchange(self):
        return self.exch

    def landing_lock(self):
        return None if self.landing else object()

    def email(self, subject, body):
        self.mails.append(subject)
        self.body = body

    def head(self):
        return "abc1234"

    # the watch
    def watch(self, minutes, st):
        """A check every 2 minutes for `minutes`; [(minutes in at its start, exit code, what it saw)] of the ones that acted."""
        out, t0 = [], self.t
        while self.t - t0 < minutes * 60:
            at = round((self.t - t0) / 60)
            rc, saw = w.tick(self, st)
            if rc:
                out.append((at, rc, saw))
            self.sleep(120)
        return out

    def new_code(self, kind, st, restart=True):
        """A session lands code of this kind and restarts the bot on it."""
        self.land(**{BOT.replace(".", "__"): bot(kind)})
        if restart:
            self.restart()


def good_box(**kw):
    box, st = Box(**kw), {}
    assert w.tick(box, st) == (w.OK, f"quoting: {BOOK}"), box.lines
    return box, st


class TestGoesBack(unittest.TestCase):
    def back(self, kind, by=8, **kw):
        box, st = good_box(**kw)
        box.new_code(kind, st)
        acted = box.watch(30, st)
        self.assertEqual(box.mails, [BACK], (kind, box.lines))
        self.assertEqual((box.disk[BOT], box.put, box.proc["kind"], box.st["quotes"]), (bot("old"), [BOT], "old", BOOK))
        self.assertEqual([rc for _, rc, _ in acted], [w.OLD])
        self.assertTrue(5 <= acted[0][0] <= by, acted)
        self.assertEqual(st["good"]["files"][BOT], w.digest(bot("old")))
        return box, st

    def test_code_that_crashes(self):
        box, _ = self.back("crash")
        self.assertEqual(box.forced, 0)

    def test_code_that_runs_and_rests_nothing(self):
        self.back("mute")

    def test_code_that_rests_under_half(self):
        box, _ = self.back("few")
        self.assertIn("950 orders (half of the 1900 it had)", box.body)
        self.assertIn("not committed: polymarket_imm.py", box.body)

    def test_code_that_never_writes_a_status_is_stopped_by_force(self):
        box, _ = self.back("hang")
        self.assertEqual(box.forced, 1)

    def test_code_that_takes_the_orders_over_and_places_none_is_never_the_good_code(self):
        box, st = good_box()
        box.new_code("fade", st)
        self.assertIn("quoting: 18", w.tick(box, st)[1])                         # at first it has the old run's orders
        acted = box.watch(30, st)
        self.assertEqual((box.mails, box.disk[BOT], [rc for _, rc, _ in acted]), ([BACK], bot("old"), [w.OLD]))
        self.assertLess(acted[0][0], 20)                                           # before it would have been kept as good

    def test_the_limits_are_5_min_and_8_while_orders_are_placed(self):
        self.assertEqual((w.LIMIT_MIN, w.HARD_LIMIT_MIN, w.QUOTING_SHARE), (5.0, 8.0, 0.5))
        box, st = good_box()
        box.st["at"] = box.t - 1200                 # the orders of the last run are gone: the new one starts with none
        box.new_code("slow", st)                    # half its book after 6.3 min, and still placing at 5
        self.assertEqual((box.watch(40, st), box.mails, box.disk[BOT]), ([], [], bot("slow")))
        self.assertEqual(st["good"]["files"][BOT], w.digest(bot("slow")))
        box.st["at"] = box.t - 1200
        box.new_code("crawl", st)                   # 800 of the 950 it needs at 8 min
        acted = box.watch(30, st)
        self.assertEqual((box.mails, box.disk[BOT]), ([BACK], bot("slow")))
        self.assertTrue(8 <= acted[0][0] <= 10, acted)

    def test_old_code_that_does_not_help_is_said_and_not_tried_twice(self):
        box, st = good_box()
        box.new_code("new", st, restart=False)
        box.broken = True                           # whatever stops it, it is not the code
        box.restart()
        acted = box.watch(60, st)
        self.assertEqual((box.mails, [rc for _, rc, _ in acted], box.restarts), ([NOT_BACK], [w.DOWN], 2))
        self.assertIn("STILL NOT QUOTING", box.body)
        self.assertEqual(box.disk[BOT], bot("old"))

    def test_the_next_change_is_watched_too(self):
        box, st = self.back("crash")
        box.new_code("new", st)
        self.assertEqual(box.watch(30, st), [])
        self.assertEqual(st["good"]["files"][BOT], w.digest(bot("new")))
        box.new_code("mute", st)
        box.watch(30, st)
        self.assertEqual((box.mails, box.disk[BOT]), ([BACK, BACK], bot("new")))

    def test_a_landing_under_way_is_waited_for_but_not_for_ever(self):
        box, st = good_box(landing=True)
        box.new_code("crash", st)
        self.assertEqual((box.watch(20, st), box.mails), ([], []))
        acted = box.watch(20, st)
        self.assertEqual(([rc for _, rc, _ in acted], box.mails), ([w.OLD], [BACK]))

    def test_a_bot_that_is_not_up_is_started_before_the_new_code_is_judged(self):
        box, st = good_box()
        box.land(**{"polymarket_imm__py": bot("new")})
        box.proc = None                             # it died, and its task has not started it yet
        box.st["written"] = box.st["at"] = box.t - 600
        self.assertEqual(box.watch(30, st), [])
        self.assertEqual((box.proc["kind"], box.mails, box.restarts), ("new", [], 0))

    def test_a_damaged_copy_writes_nothing_and_is_said_once(self):
        box, st = good_box()
        with open(box.path(w.COPIES, st["good"]["files"][BOT]), "wb") as f:
            f.write(b"not the code")
        box.new_code("crash", st)
        acted = box.watch(40, st)
        self.assertEqual((box.put, box.disk[BOT], [rc for _, rc, _ in acted]), ([], bot("crash"), [w.DOWN]))
        self.assertEqual(box.mails, ["POLYMARKET BOT IS NOT QUOTING: the old code could not be put back"])


class TestLeavesAlone(unittest.TestCase):
    def quiet(self, box, st, minutes=40):
        self.assertEqual((box.watch(minutes, st), box.mails, box.put, box.forced), ([], [], [], 0), box.lines)

    def test_code_that_quotes_is_the_good_code_after_20_minutes(self):
        box, st = good_box()
        old = st["good"]["run"]
        box.new_code("new", st)
        self.quiet(box, st, 16)
        self.assertEqual(st["good"]["run"], old)
        self.quiet(box, st, 10)
        self.assertEqual((st["good"]["run"], st["good"]["files"][BOT]), (box.proc["run"], w.digest(bot("new"))))
        self.assertEqual(sorted(os.listdir(box.path(w.COPIES))), sorted(set(st["good"]["files"].values())))

    def test_every_reason_that_is_not_the_code(self):
        def file(*names):
            return lambda box: open(box.path(*names), "w").close()

        def says(**kw):
            return lambda box: box.proc.update(says=kw)
        thursday = datetime(2027, 1, 7, 8, 10, tzinfo=timezone.utc).timestamp()             # 03:10 ET, Kalshi's closure
        for name, kind, why in (
                ("a HALT file", "mute", file("..", "HALT")), ("the run's HALT file", "mute", file("live", "HALT")),
                ("UNWIND_ONLY", "mute", file("live", "UNWIND_ONLY")),
                ("a loss halt", "mute", says(halted_until=T0 + 9e4)), ("Polymarket closed", "mute", says(closed=True)),
                ("the task is Disabled", "crash", lambda box: setattr(box, "state", "Disabled")),
                ("Polymarket answers closed", "crash", lambda box: setattr(box, "exch", "Polymarket is closed")),
                ("Polymarket cannot be read", "mute", lambda box: setattr(box, "exch", "Polymarket cannot be read")),
                ("Kalshi's closure", "few", lambda box: setattr(box, "t", thursday))):
            with self.subTest(name):
                box, st = good_box()
                box.new_code(kind, st)
                why(box)
                self.quiet(box, st, 40 if name != "Kalshi's closure" else 100)
                self.assertEqual(box.disk[BOT], bot(kind))

    def test_the_clock_starts_when_the_reason_ends(self):
        box, st = good_box()
        box.new_code("mute", st)
        open(box.path("live", "HALT"), "w").close()
        self.quiet(box, st, 30)
        os.remove(box.path("live", "HALT"))
        acted = box.watch(20, st)
        self.assertEqual((box.mails, [rc for _, rc, _ in acted]), ([BACK], [w.OLD]))
        self.assertTrue(5 <= acted[0][0] <= 8, acted)

    def test_a_restart_that_was_asked_for_less_than_10_minutes_ago(self):
        box, st = good_box()
        box.new_code("mute", st)
        open(box.path("live", "RESTART"), "w").close()
        os.utime(box.path("live", "RESTART"), (box.t, box.t))
        self.quiet(box, st, 8)
        box.watch(20, st)                           # a file left behind is no reason for long
        self.assertEqual(box.mails, [BACK])

    def test_no_quotes_on_unchanged_code(self):
        box, st = good_box()
        box.broken = True
        box.restart()
        self.quiet(box, st)

    def test_no_quotes_in_the_run_that_is_the_good_code(self):
        box, st = good_box()
        box.land(**{"polymarket_imm__py": bot("new")})          # landed, not restarted on
        box.broken = True
        self.quiet(box, st)
        self.assertEqual(w.tick(box, st), (w.OK, "not quoting, in the run that is the good code"))

    def test_a_file_the_kalshi_bot_runs_too_is_never_put_back(self):
        box, st = good_box()
        self.assertNotIn(READS, st["good"]["files"])
        box.land(**{"kalshi_reads__py": b"# reads 2"})
        box.broken = True
        box.restart()
        self.quiet(box, st)
        self.assertEqual(box.disk[READS], b"# reads 2")

    def test_a_box_that_slept(self):
        box, st = good_box()
        box.new_code("mute", st)
        self.assertEqual(box.watch(4, st), [])
        box.sleep(3600)                             # the PC slept through it, the watch with it
        self.assertEqual(w.tick(box, st), (w.OK, "not quoting on new code for 0 min"))

    def test_nothing_is_known_yet(self):
        box = Box()
        box.land(**{"polymarket_imm__py": bot("crash")})
        box.restart()
        st = {}
        self.assertEqual(w.tick(box, st), (w.OK, "not quoting, and no code has been seen quoting yet"))
        self.quiet(box, st)

    def test_line_endings_are_not_a_change(self):
        box, st = good_box()
        box.land(**{"polymarket_imm__py": bot("old").replace(b"\n", b"\r\n")})
        box.broken = True
        box.restart()
        self.quiet(box, st)


class TestTheCopies(unittest.TestCase):
    def test_the_bots_own_files_and_what_they_import_through_each_other(self):
        _, st = good_box()
        self.assertEqual(sorted(st["good"]["files"]), [FAIR, BOT, CLIENT])           # not kalshi_reads, not the daily email

    def test_code_that_landed_after_the_start_is_not_what_the_bot_runs(self):
        box = Box()
        box.land(**{"polymarket_imm__py": bot("new"), "polymarket_fair__py": b"import polymarket_us_client\n# fair 2"})
        st = {}
        w.tick(box, st)
        self.assertEqual((st["good"]["files"][BOT], st["good"]["files"][FAIR]),
                         (w.digest(bot("old")), w.digest(b"import polymarket_us_client\n# fair 1")))
        with open(box.path(w.COPIES, st["good"]["files"][BOT]), "rb") as f:
            self.assertEqual(f.read(), bot("old"))

    def test_a_copy_that_cannot_be_made_keeps_the_older_good_code(self):
        box, st = good_box()
        old = dict(st["good"])
        box.new_code("new", st)
        box.watch(10, st)
        box.land(**{"polymarket_imm__py": bot("newer")})            # written after the start, and main does not have it
        box.landed = []
        acted = box.watch(20, st)
        self.assertTrue(acted and all(rc == 1 for _, rc, _ in acted), acted)
        self.assertIn("its code could not be kept", acted[0][2])
        self.assertEqual((st["good"]["run"], st["good"]["files"]), (old["run"], old["files"]))


class TestMain(unittest.TestCase):
    def setUp(self):
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def test_the_state_outlives_a_run_and_the_off_file_stops_it(self):
        box = Box()
        self.assertEqual(w.main(["tick"], box), w.OK)
        st = w.load(box)
        self.assertEqual((st["good"]["quotes"], len(st["good"]["files"])), (BOOK, 3))
        box.new_code("crash", st)
        open(box.path(w.OFF), "w").close()
        for _ in range(12):
            self.assertEqual(w.main(["tick"], box), w.OK)
            box.sleep(120)
        self.assertEqual((box.mails, box.put), ([], []))
        os.remove(box.path(w.OFF))
        codes = []
        for _ in range(8):
            codes.append(w.main(["tick"], box))
            box.sleep(120)
        self.assertEqual((box.mails, sorted(set(codes))), ([BACK], [w.OK, w.OLD]))
        self.assertEqual((w.main(["status"], box), w.main(["nonsense"], box)), (w.OK, w.REFUSED))


class TestTheRealReads(unittest.TestCase):
    def test_the_bots_status_file(self):
        ops = w.Ops(repo=tempfile.mkdtemp(), test_dir=tempfile.mkdtemp())
        self.assertIsNone(ops.status())
        os.makedirs(ops.path("live"))
        with open(ops.path("live", "status.json"), "w") as f:
            json.dump({"started": "2027-01-02T10:21:26.097222+00:00", "updated_at": "2027-01-02T10:23:00+00:00",
                       "last_pass": 1798885380.5, "orders": [{}] * 7, "halted_until": None, "closed": False}, f)
        s = ops.status()
        self.assertEqual((s["run"], s["quotes"], s["at"], s["halted_until"], s["closed"]),
                         ("2027-01-02T10:21:26.097222+00:00", 7, 1798885380.5, 0.0, False))
        self.assertEqual((round(s["born"], 3), s["written"]), (1798885286.097, 1798885380.0))
        with open(ops.path("live", "status.json"), "w") as f:
            f.write("[1, 2")
        self.assertIsNone(ops.status())

    def test_kalshis_closure_and_the_imports_of_a_file(self):
        et = lambda *a: datetime(*a, tzinfo=w.ET).timestamp()  # noqa: E731
        self.assertEqual([w.kalshi_closed(et(2027, 1, 7, h, m)) for h, m in ((2, 54), (2, 55), (4, 0), (5, 9), (5, 10))],
                         [False, True, True, True, False])
        self.assertFalse(w.kalshi_closed(et(2027, 1, 6, 4, 0)))
        self.assertEqual(w.imports(b"import a.b, c\nfrom d import e\nfrom . import f\ndef g():\n    import h\n"), {"a", "c", "d", "h"})
        self.assertEqual(w.imports(b"def broken(:"), set())

    def test_the_real_bots_files_are_its_own(self):
        ops = w.Ops(repo=HERE)
        files = sorted(w.own_files(ops, lambda path: ops.read(path)[0]))
        self.assertTrue({BOT, FAIR, CLIENT, "polymarket_match.py"} <= set(files), files)
        self.assertTrue(all(f.startswith("polymarket_") for f in files), files)
        self.assertFalse({"polymarket_watch.py", "polymarket_daily.py", "polymarket_code_watch.py"} & set(files), files)

    def test_the_scripts_name_the_real_things(self):
        for name, words in (("restart_polymarket.ps1", (w.TASK, "RESTART")),
                            ("register_polymarket_code_watch.ps1", ("KL polymarket code-watch", "run_polymarket_code_watch_hidden.vbs",
                                                                    w.OFF)),
                            ("run_polymarket_code_watch_hidden.vbs", ("polymarket_code_watch.py tick",)),
                            ("register_polymarket_fair_test.ps1", (w.TASK, BOT, "--fair-test", "--live"))):
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                text = f.read()
            for word in words:
                self.assertIn(word, text, name)

    def test_code_as_main_had_it_then_and_a_file_written_whole(self):
        repo = tempfile.mkdtemp()

        def git(*args):
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false",
                            *args], check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        ops = w.Ops(repo=repo, test_dir=tempfile.mkdtemp())
        ops.write(BOT, b"# one\n")
        git("add", BOT)
        git("commit", "-q", "-m", "one")
        time.sleep(1.2)
        then = time.time()
        time.sleep(1.2)
        ops.write(BOT, b"# two\n")
        git("commit", "-q", "-am", "two")
        unix = lambda data: data.replace(b"\r\n", b"\n")  # noqa: E731  (main's text comes with this PC's line endings)
        self.assertEqual((unix(ops.code_at(BOT, then)), unix(ops.code_at(BOT, time.time() + 1)), ops.read(BOT)[0]),
                         (b"# one\n", b"# two\n", b"# two\n"))
        self.assertTrue(ops.exists(BOT) and not ops.exists(FAIR))
        with self.assertRaises(ValueError):
            ops.code_at(FAIR, then)

    def test_only_this_folders_live_bot_is_the_process(self):
        repo = tempfile.mkdtemp()
        ops = w.Ops(repo=repo, test_dir=tempfile.mkdtemp())
        with open(os.path.join(repo, BOT), "w") as f:
            f.write("import time\ntime.sleep(60)\n")
        self.assertIsNone(ops.process())             # the real bot of this PC is another folder's
        runs = [subprocess.Popen([sys.executable, os.path.join(repo, BOT), *args]) for args in
                (["--fair-test", "--live", "--cancel-all"], ["--fair-test"], ["--fair-test", "--live"])]
        try:
            time.sleep(1.0)
            born = ops.process()
            self.assertIsNotNone(born)
            self.assertLess(abs(born - time.time()), 30)
            runs[2].kill()
            runs[2].wait()
            self.assertIsNone(ops.process())
        finally:
            for p in runs:
                p.kill()
                p.wait()


if __name__ == "__main__":
    unittest.main()
