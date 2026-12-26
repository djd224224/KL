"""The weekly clock-shift test sweep (clock_sweep/, 2026-12-06).

- The harness moves every clock a test reads and keeps the real datetime types.
- It refuses live writes and email.
- The runner tells a date bomb from a test that fails today, from one only the
  harness breaks, and from a flake.

Every child here runs in a temp folder, and the guard's own refusals are tried on a
temp root made live by CLOCK_SWEEP_LIVE_ROOTS: the real live tree only ever sees an
audit event, never a write."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()
from clock_sweep import sweep  # noqa: E402

DAY = 86400.0


def child(code: str, shift=7.0, env=None, args=(), timeout=180, nested=False):
    """`code` in a fresh Python under the harness at `shift` days (None: no harness).
    Returns (process, the JSON its last stdout line printed, or None).

    The shift is from the REAL clock: these tests check the harness itself, so the child
    does not take this run's own shift on top (the weekly sweep runs this module at
    +7/+14/+35; with the shift handed on, a child at 7 read 14 and five tests looked like
    date bombs, 2026-12-21). `nested=True` is the sweep's own way: its shift comes too."""
    e = sweep.child_env(shift)
    if not nested:
        e.pop("CLOCK_SHIFT_BASE_DAYS", None)
    e.update(env or {})
    p = subprocess.run([sys.executable, "-c", textwrap.dedent(code), *args], env=e,
                       cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=timeout)
    lines = [ln for ln in (p.stdout or "").splitlines() if ln.strip()]
    try:
        out = json.loads(lines[-1]) if lines else None
    except ValueError:
        out = None
    return p, out


_REFUSED = """
def refused(name, f):
    try:
        f()
        r[name] = False
    except PermissionError:
        r[name] = True
"""


class TestHarnessClock(unittest.TestCase):

    def test_a_sweep_inside_a_shifted_run_hands_its_own_shift_on(self):
        """Found 2026-12-20: the weekly sweep read three of this module's end-to-end tests as
        date bombs (first failing at +26 days, and at +1). Their fixture sweep ran its children
        from the real date while its own clock, and the fixture's deadline, sat N days on."""
        e = sweep.child_env(7.0)
        self.assertEqual(e["CLOCK_SHIFT_DAYS"], "7.0")
        if not sweep.own_shift_days():                # this module run plainly: nothing to hand on
            self.assertNotIn("CLOCK_SHIFT_BASE_DAYS", e)
        fake = type(sys)("sitecustomize")
        fake.ACTIVE, fake.SHIFT_DAYS = True, 26.0
        with mock.patch.dict(sys.modules, {"sitecustomize": fake}), \
                mock.patch.dict(os.environ, {"CLOCK_SHIFT_DAYS": "26.0"}):
            e = sweep.child_env(7.0)
            self.assertEqual((e["CLOCK_SHIFT_DAYS"], e["CLOCK_SHIFT_BASE_DAYS"]), ("7.0", "26.0"))
            self.assertNotIn("CLOCK_SHIFT_BASE_DAYS", sweep.child_env(None))   # a plain run: real clock
            self.assertNotIn("CLOCK_SHIFT_DAYS", sweep.child_env(None))
            # a third level adds up: the child at 7 + 26 hands 33 on
            p, out = child("""
                import json, sys, time
                sys.path.insert(0, sys.argv[1])
                from clock_sweep import sweep
                real = time.time.__wrapped__()
                e = sweep.child_env(14.0)
                print(json.dumps({"days": (time.time() - real) / 86400.0, "own": sweep.own_shift_days(),
                                  "shift": e["CLOCK_SHIFT_DAYS"], "base": e.get("CLOCK_SHIFT_BASE_DAYS")}))
            """, shift=7.0, nested=True, args=(os.path.dirname(os.path.abspath(__file__)),))
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        self.assertAlmostEqual(out["days"], 33.0, places=3)
        self.assertEqual((out["own"], out["shift"], out["base"]), (33.0, "14.0", "33.0"))

    def test_every_clock_a_test_reads_moves_by_the_shift(self):
        p, out = child("""
            import calendar, datetime, json, time
            real = time.time.__wrapped__()
            D = 86400.0
            r = {
                "time": time.time() - real,
                "time_ns": time.time_ns() / 1e9 - real,
                "now_utc": datetime.datetime.now(datetime.timezone.utc).timestamp() - real,
                "now_naive": datetime.datetime.now().timestamp() - real,
                "utcnow": datetime.datetime.utcnow().replace(tzinfo=datetime.timezone.utc).timestamp() - real,
                "dt_today": datetime.datetime.today().timestamp() - real,
                "localtime": time.mktime(time.localtime()) - real,
                "gmtime": calendar.timegm(time.gmtime()) - real,
                "date_today": datetime.date.today().isoformat(),
                "want_date": datetime.datetime.fromtimestamp(real + 7 * D).date().isoformat(),
                "strftime": time.strftime("%Y-%m-%d %H"),
                "want_strftime": time.strftime("%Y-%m-%d %H", time.localtime(real + 7 * D)),
                "ctime_given": time.ctime(0) == time.ctime.__wrapped__(0),
                "localtime_given": time.localtime(0) == time.localtime.__wrapped__(0),
                "naive": datetime.datetime.now().tzinfo is None and datetime.datetime.utcnow().tzinfo is None,
            }
            print(json.dumps(r))
        """)
        self.assertIsNotNone(out, p.stderr)
        for k in ("time", "time_ns", "now_utc", "now_naive", "utcnow", "dt_today", "localtime", "gmtime"):
            self.assertAlmostEqual(out[k], 7 * DAY, delta=5, msg=k)
        self.assertEqual(out["date_today"], out["want_date"])
        self.assertEqual(out["strftime"], out["want_strftime"])
        self.assertTrue(out["ctime_given"] and out["localtime_given"] and out["naive"])

    def test_shift_zero_moves_nothing_and_keeps_the_guard_a_fraction_moves_back(self):
        code = """
            import datetime, json, sys, time
            real = time.time.__wrapped__()
            r = {"time": time.time() - real,
                 "now": datetime.datetime.now(datetime.timezone.utc).timestamp() - real}
            try:
                sys.audit("open", r"C:\\Users\\jackd\\Documents\\KL\\run-logs\\x.json", "w", 0)
                r["guard"] = False
            except PermissionError:
                r["guard"] = True
            print(json.dumps(r))
        """
        p, out = child(code, shift=0.0)
        self.assertIsNotNone(out, p.stderr)
        self.assertAlmostEqual(out["time"], 0, delta=2)
        self.assertAlmostEqual(out["now"], 0, delta=2)
        self.assertTrue(out["guard"])
        p, out = child(code, shift=-1.5)
        self.assertAlmostEqual(out["time"], -1.5 * DAY, delta=5)
        self.assertAlmostEqual(out["now"], -1.5 * DAY, delta=5)

    def test_file_times_move_with_the_clock_so_a_fresh_file_looks_fresh(self):
        p, out = child("""
            import json, os, pathlib, tempfile, time
            import sitecustomize as sc
            real = time.time.__wrapped__()
            d = tempfile.mkdtemp(prefix="clk_stat_")
            f = os.path.join(d, "x.txt")
            with open(f, "w") as fh:
                fh.write("x")
            r = {"fresh": time.time() - os.path.getmtime(f),
                 "stat_int": os.stat(f)[8] - time.time(),
                 "ns": os.stat(f).st_mtime_ns / 1e9 - os.stat(f).st_mtime,
                 "pathlib": pathlib.Path(f).stat().st_mtime - os.stat(f).st_mtime,
                 "lstat": os.lstat(f).st_mtime - os.stat(f).st_mtime}
            with open(f) as fh:
                r["fstat"] = os.fstat(fh.fileno()).st_mtime - os.stat(f).st_mtime
            os.utime(f, (time.time() - 3600, time.time() - 3600))
            r["utime_round_trip"] = time.time() - 3600 - os.stat(f).st_mtime
            r["real_moved_back"] = sc._real_stat(f).st_mtime - (real - 3600)
            os.utime(f, ns=(time.time_ns() - 7200 * 10**9, time.time_ns() - 7200 * 10**9))
            r["utime_ns"] = time.time() - 7200 - os.stat(f).st_mtime
            os.remove(f)
            os.rmdir(d)
            print(json.dumps(r))
        """)
        self.assertIsNotNone(out, p.stderr)
        for k, v in out.items():
            self.assertAlmostEqual(v, 0, delta=5, msg=k)

    def test_the_real_datetime_types_stay_no_subclass_swap(self):
        """12/04: a datetime SUBCLASS swapped in for datetime.datetime crashed pandas at
        import (stack overflow 0xC00000FD). The harness sets now/today on the real types."""
        p, out = child("""
            import datetime, importlib.util, json, pickle, time
            import sitecustomize as sc
            real = time.time.__wrapped__()

            class Fake(datetime.datetime):
                @classmethod
                def now(cls, tz=None):
                    return cls(2020, 1, 2)

            class Sub(datetime.datetime):
                pass

            r = {"same_types": datetime.datetime is sc._real_datetime and datetime.date is sc._real_date,
                 "now_type": type(datetime.datetime.now()) is datetime.datetime,
                 "today_type": type(datetime.date.today()) is datetime.date,
                 "mro": datetime.datetime.__mro__[1] is datetime.date,
                 "isinstance": isinstance(datetime.datetime(2026, 1, 2), datetime.date),
                 "strptime": datetime.datetime.strptime("2026-12-04 05:00", "%Y-%m-%d %H:%M").hour == 5,
                 "pickle": pickle.loads(pickle.dumps(datetime.datetime.now())) <= datetime.datetime.now(),
                 "fake_override": Fake.now() == datetime.datetime(2020, 1, 2),
                 "sub_now": type(Sub.now()) is Sub
                            and abs(Sub.now().timestamp() - real - 7 * 86400) < 5}
            if importlib.util.find_spec("pandas"):
                import pandas as pd
                ts = pd.Timestamp(datetime.datetime.now(datetime.timezone.utc))
                r["pandas"] = abs(ts.timestamp() - real - 7 * 86400) < 60 and \\
                    pd.to_datetime("2026-12-04").year == 2026
            print(json.dumps(r))
        """)
        self.assertIsNotNone(out, p.stderr[-2000:])
        for k, v in out.items():
            self.assertTrue(v, k)

    def test_a_child_process_keeps_the_shift(self):
        p, out = child("""
            import json, subprocess, sys
            got = subprocess.run([sys.executable, "-c",
                                  "import time; print(time.time() - time.time.__wrapped__())"],
                                 capture_output=True, text=True).stdout
            print(json.dumps({"moved": float(got.strip())}))
        """)
        self.assertIsNotNone(out, p.stderr)
        self.assertAlmostEqual(out["moved"], 7 * DAY, delta=5)

    @unittest.skipUnless(os.name == "nt", "Windows priority classes")
    def test_a_run_is_below_normal_priority(self):
        p, out = child("""
            import ctypes, json
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32")
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.GetPriorityClass.argtypes = (wintypes.HANDLE,)
            print(json.dumps({"cls": k.GetPriorityClass(k.GetCurrentProcess())}))
        """)
        self.assertEqual(out["cls"], 0x4000)


class TestHarnessGuard(unittest.TestCase):

    def setUp(self):
        self.live = tempfile.mkdtemp(prefix="clk_live_")
        self.outside = tempfile.mkdtemp(prefix="clk_out_")
        with open(os.path.join(self.live, "keep.txt"), "w") as fh:
            fh.write("x")
        with open(os.path.join(self.outside, "src.txt"), "w") as fh:
            fh.write("s")

    def tearDown(self):
        for d in (self.live, self.outside):
            sweep.rmtree(d)

    def test_live_writes_deletes_renames_mkdir_and_sqlite_are_refused_and_reads_pass(self):
        p, out = child(_REFUSED + """
import json, os, shutil, sqlite3, sys
live, outside = sys.argv[1], sys.argv[2]
keep = os.path.join(live, "keep.txt")
r = {}
refused("open_w", lambda: open(os.path.join(live, "new.txt"), "w"))
refused("open_a", lambda: open(keep, "a"))
refused("open_rplus", lambda: open(keep, "r+"))
refused("os_open", lambda: os.open(os.path.join(live, "n2"), os.O_WRONLY | os.O_CREAT))
refused("remove", lambda: os.remove(keep))
refused("rename_out", lambda: os.rename(keep, os.path.join(outside, "moved.txt")))
refused("rename_in", lambda: os.rename(os.path.join(outside, "src.txt"), os.path.join(live, "in.txt")))
refused("replace", lambda: os.replace(keep, os.path.join(live, "k2.txt")))
refused("mkdir", lambda: os.mkdir(os.path.join(live, "d")))
refused("rmtree", lambda: shutil.rmtree(live))
refused("sqlite", lambda: sqlite3.connect(os.path.join(live, "db.sqlite")))
refused("sqlite_uri", lambda: sqlite3.connect("file:" + os.path.join(live, "db2.sqlite") + "?mode=rwc", uri=True))
refused("copy_in", lambda: shutil.copyfile(os.path.join(outside, "src.txt"), os.path.join(live, "c.txt")))
refused("real_live_tree", lambda: sys.audit("open", r"C:\\Users\\jackd\\Documents\\KL\\run-logs\\x.json", "w", 0))
refused("real_kl_data", lambda: sys.audit("os.remove", r"C:\\Users\\jackd\\Documents\\KL-data\\y", -1))
refused("kl_lookalike", lambda: sys.audit("open", r"C:\\Users\\jackd\\Documents\\KLX\\y.txt", "w", 0))
r["read"] = open(keep).read()
w = os.path.join(outside, "ok.txt")
with open(w, "w") as fh:
    fh.write("y")
r["outside_write"] = open(w).read()
print(json.dumps(r))
""", env={"CLOCK_SWEEP_LIVE_ROOTS": self.live}, args=(self.live, self.outside))
        self.assertIsNotNone(out, p.stderr)
        for k in ("open_w", "open_a", "open_rplus", "os_open", "remove", "rename_out", "rename_in", "replace",
                  "mkdir", "rmtree", "sqlite", "sqlite_uri", "copy_in", "real_live_tree", "real_kl_data"):
            self.assertTrue(out[k], f"{k} was not refused")
        self.assertFalse(out["kl_lookalike"])
        self.assertEqual(out["read"], "x")
        self.assertEqual(out["outside_write"], "y")
        self.assertEqual(sorted(os.listdir(self.live)), ["keep.txt"])           # nothing made, nothing gone
        with open(os.path.join(self.live, "keep.txt")) as fh:
            self.assertEqual(fh.read(), "x")
        self.assertIn("[clock-sweep] REFUSED", p.stderr)

    def test_email_is_refused_and_net_connects_are_logged_once(self):
        p, out = child(_REFUSED + """
import imaplib, json, smtplib, socket, sys
r = {}
refused("smtp", lambda: smtplib.SMTP("127.0.0.1", 2525, timeout=2))
refused("smtp_ssl", lambda: smtplib.SMTP_SSL("127.0.0.1", 465, timeout=2))
refused("imap", lambda: imaplib.IMAP4("127.0.0.1", 1143))
refused("mail_port_socket", lambda: socket.create_connection(("127.0.0.1", 587), timeout=1))
for _ in range(2):
    sys.audit("socket.connect", None, ("192.0.2.7", 443))
sys.audit("socket.connect", None, ("127.0.0.1", 8080))
print(json.dumps(r))
""")
        self.assertIsNotNone(out, p.stderr)
        for k, v in out.items():
            self.assertTrue(v, f"{k} was not refused")
        self.assertEqual(p.stderr.count("[clock-sweep] net connect 192.0.2.7:443"), 1)
        self.assertNotIn("127.0.0.1:8080", p.stderr)

    def test_the_skip_switch_isolates_a_part(self):
        p, out = child("""
            import json, sys, time
            r = {"moved": time.time() - getattr(time.time, "__wrapped__", time.time)()}
            try:
                sys.audit("open", r"C:\\Users\\jackd\\Documents\\KL\\x.json", "w", 0)
                r["guard"] = False
            except PermissionError:
                r["guard"] = True
            print(json.dumps(r))
        """, env={"CLOCK_SWEEP_SKIP": "hook,time"})
        self.assertIsNotNone(out, p.stderr)
        self.assertFalse(out["guard"])
        self.assertAlmostEqual(out["moved"], 0, delta=2)


class TestRunnerPieces(unittest.TestCase):

    def test_child_env_plain_has_no_harness_and_keeps_other_paths(self):
        with mock.patch.dict(os.environ, {"PYTHONPATH": os.pathsep.join([r"C:\x\site-packages", sweep.SITE]),
                                          "CLOCK_SHIFT_DAYS": "3", "CLOCK_SWEEP_SKIP": "hook"}):
            plain = sweep.child_env(None)
            moved = sweep.child_env(14.0)
        self.assertNotIn("CLOCK_SHIFT_DAYS", plain)
        self.assertNotIn("CLOCK_SWEEP_SKIP", plain)
        self.assertEqual(plain["PYTHONPATH"], r"C:\x\site-packages")
        self.assertEqual(moved["CLOCK_SHIFT_DAYS"], "14.0")
        self.assertEqual(moved["PYTHONPATH"].split(os.pathsep), [sweep.SITE, r"C:\x\site-packages"])
        self.assertNotIn("CLOCK_SWEEP_SKIP", moved)

    def test_the_probe_passes_on_this_harness(self):
        d = tempfile.mkdtemp(prefix="clk_probe_")
        try:
            pr = sweep.probe_harness(d, sweep.Config(work_root=d, logs_root=d, report=os.path.join(d, "r.json")), 7.0)
        finally:
            sweep.rmtree(d)
        self.assertTrue(pr["ok"], pr["why"])
        self.assertTrue(pr["guard"])
        # the probe's child is the sweep's own: this run's shift comes on top of the 7
        self.assertAlmostEqual(pr["time_s"], (7 + sweep.own_shift_days()) * DAY, delta=60)

    def test_parse_reads_failures_by_runnable_id_and_never_a_log_line(self):
        sep1, sep2 = "=" * 70, "-" * 70
        txt = "\n".join([
            "ERROR: fetch (timeout)",                       # the code under test logging: not a failure
            "..F.E",
            sep1, "ERROR: test_b (test_x.TestA.test_b)", sep2,
            "Traceback (most recent call last):", '  File "test_x.py", line 9, in test_b',
            '    raise ValueError("boom")', "ValueError: boom", "",
            sep1, "ERROR: setUpClass (test_x.TestC)", sep2,
            "Traceback (most recent call last):", "RuntimeError: no fixture", "",
            sep1, "FAIL: test_a (test_x.TestA.test_a) (i=2)", "The docstring's first line", sep2,
            "Traceback (most recent call last):", "AssertionError: 1 != 2", "",
            sep1, "FAIL: test_old (test_x.TestOld)", sep2, "AssertionError: old format", "",
            sep1, "ERROR: test_gone (unittest.loader._FailedTest.test_gone)", sep2,
            "ImportError: Failed to import test module: test_gone", "ModuleNotFoundError: No module named 'q'", "",
            sep2, "Ran 7 tests in 0.010s", "", "FAILED (failures=2, errors=3)",
            "[clock-sweep] REFUSED open C:\\Users\\jackd\\Documents\\KL\\x", "[clock-sweep] net connect 1.2.3.4:443",
            "[clock-sweep] net connect 1.2.3.4:443", "ERROR: after (the summary)"])
        r = sweep.parse_unittest(txt)
        self.assertEqual(r["ran"], 7)
        self.assertEqual(r["status"], "FAILED")
        self.assertEqual(sorted(r["failed"]), ["test_gone", "test_x.TestA.test_a", "test_x.TestA.test_b",
                                               "test_x.TestC", "test_x.TestOld.test_old"])
        self.assertEqual(r["failed"]["test_x.TestA.test_b"]["detail"], "ValueError: boom")
        self.assertEqual(r["failed"]["test_x.TestA.test_a"]["detail"], "AssertionError: 1 != 2")
        self.assertEqual(r["failed"]["test_gone"]["detail"], "ModuleNotFoundError: No module named 'q'")
        self.assertEqual(r["refused"], ["open C:\\Users\\jackd\\Documents\\KL\\x"])
        self.assertEqual(r["net"], ["1.2.3.4:443"])
        ok = sweep.parse_unittest("....\n" + "-" * 70 + "\nRan 4 tests in 0.1s\n\nOK (skipped=1)\n")
        self.assertEqual((ok["ran"], ok["status"], ok["failed"]), (4, "OK", {}))
        none = sweep.parse_unittest("\n" + "-" * 70 + "\nRan 0 tests in 0.000s\n\nNO TESTS RAN\n")
        self.assertTrue(none["no_tests"])
        self.assertFalse(sweep.failing(dict(none, rc=5)))

    def test_classify_tells_a_bomb_from_red_today_harness_only_and_a_crash(self):
        def run(failed=(), rc=None):
            f = {t: {"kind": "FAIL", "detail": f"{t} broke"} for t in failed}
            return {"rc": (1 if f else 0) if rc is None else rc, "failed": f, "no_tests": False}
        shift_runs = {7.0: run(["m.T.red", "m.T.harness"]),
                      14.0: run(["m.T.red", "m.T.harness", "m.T.bomb"]),
                      35.0: run(["m.T.red", "m.T.harness", "m.T.bomb", "m.T.late"])}
        cl = sweep.classify("m", shift_runs, base=run(["m.T.harness"]), plain=run(["m.T.red"]))
        self.assertEqual(list(cl["red_today"]), ["m.T.red"])
        self.assertEqual(cl["red_today"]["m.T.red"]["fails_at"], [7.0, 14.0, 35.0])
        self.assertEqual(list(cl["harness_only"]), ["m.T.harness"])
        self.assertEqual({t: c["first"] for t, c in cl["candidates"].items()}, {"m.T.bomb": 14.0, "m.T.late": 35.0})
        self.assertEqual(cl["crash_shifts"], [])
        # a class-level failure (setUpClass) covers its tests
        cl = sweep.classify("m", {7.0: run(["m.T.a"])}, base=run(), plain=run(["m.T"]))
        self.assertEqual(list(cl["red_today"]), ["m.T", "m.T.a"])
        # a shift run that crashed while +0 and plain ran clean: the confirm run decides
        cl = sweep.classify("m", {7.0: run(), 14.0: run(rc="timeout")}, base=run(), plain=run())
        self.assertEqual(cl["crash_shifts"], [14.0])
        # the plain run crashed: the module is red today and nothing is called a bomb
        cl = sweep.classify("m", {7.0: run(["m.T.x"])}, base=run(), plain=run(rc=3))
        self.assertIn("m", cl["red_today"])
        self.assertEqual(list(cl["incomplete"]), ["m.T.x"])
        self.assertEqual(cl["candidates"], {})
        self.assertEqual(cl["self_test"], {})

    def test_the_sweeps_own_module_is_listed_and_a_red_plain_run_is_still_red(self):
        """R-261213-11: at an outer shift this module checks the shift, not a date, and the weekly
        sweep called its tests date bombs. It has a plain run only, and that one still counts."""
        def plain(failed=(), rc=None):
            f = {t: {"kind": "FAIL", "detail": f"{t} broke"} for t in failed}
            return {"rc": (1 if f else 0) if rc is None else rc, "ran": 3, "failed": f, "no_tests": False}
        me = "test_clock_sweep"
        with mock.patch.dict(os.environ):
            os.environ.pop("CLOCK_SWEEP_SELF_MODULES", None)
            self.assertEqual(sweep.self_modules(), (me,))
            cl = sweep.classify(me, {}, None, plain())
            self.assertEqual((cl["self_test"][me]["rc"], cl["self_test"][me]["ran"]), (0, 3))
            self.assertEqual((cl["red_today"], cl["harness_only"], cl["candidates"], cl["incomplete"],
                              cl["crash_shifts"]), ({}, {}, {}, {}, []))
            cl = sweep.classify(me, {}, None, plain([me + ".T.broken"]))
            self.assertEqual((list(cl["red_today"]), list(cl["self_test"])), ([me + ".T.broken"], [me]))
            cl = sweep.classify(me, {}, None, plain(rc="timeout"))
            self.assertEqual((list(cl["red_today"]), cl["crash_shifts"]), ([me], []))
            for v, want in (("", ()), ("off", ("off",)), ("test_a, test_b", ("test_a", "test_b"))):
                os.environ["CLOCK_SWEEP_SELF_MODULES"] = v
                self.assertEqual(sweep.self_modules(), want)
                self.assertEqual(sweep.classify(me, {}, None, plain())["self_test"], {})

    def test_a_hung_run_times_out_and_its_tree_is_killed(self):
        d = tempfile.mkdtemp(prefix="clk_hang_")
        try:
            with open(os.path.join(d, "test_hang.py"), "w") as fh:
                fh.write("import time, unittest\nclass T(unittest.TestCase):\n"
                         "    def test_hang(self):\n        time.sleep(120)\n")
            cfg = sweep.Config(work_root=d, logs_root=d, report=os.path.join(d, "r.json"), timeout=4)
            t0 = time.time()
            r = sweep.run_unittest(d, ["test_hang"], 7.0, os.path.join(d, "logs", "hang.log"), cfg)
            self.assertEqual(r["rc"], "timeout")
            self.assertLess(time.time() - t0, 60)
            self.assertTrue(sweep.crashed(r))
        finally:
            sweep.rmtree(d)

    def test_wait_turn_waits_out_another_heavy_run_and_low_ram_then_gives_up(self):
        cfg = sweep.Config(busy_max_wait=3600, ram_max_wait=3600)
        say = []
        sweep._BUSY["t"] = 0.0
        with mock.patch.object(sweep, "other_heavy_runs", side_effect=[["python -m unittest test_incentive_mm"]] * 2 + [[]]) as ps, \
                mock.patch.object(sweep, "avail_mb", side_effect=[100.0, 900.0]), \
                mock.patch.object(sweep.time, "sleep") as sl:
            self.assertIsNone(sweep.wait_turn(sweep.HEAVY, cfg, say.append))
        self.assertEqual(ps.call_count, 3)
        self.assertEqual(sl.call_count, 3)                     # two busy waits, one RAM wait
        self.assertEqual(len(say), 2)                          # each wait said once
        # a light module re-reads the process list at most once a minute
        with mock.patch.object(sweep, "other_heavy_runs", return_value=[]) as ps, \
                mock.patch.object(sweep, "avail_mb", return_value=900.0):
            sweep.wait_turn("test_light", cfg, say.append)
        self.assertEqual(ps.call_count, 0)
        # past its cap the sweep stops, and says why
        cfg = sweep.Config(busy_max_wait=0, ram_max_wait=0)
        sweep._BUSY["t"] = 0.0
        with mock.patch.object(sweep, "other_heavy_runs", return_value=["python -m unittest test_incentive_mm"]):
            self.assertIn("another test_incentive_mm run", sweep.wait_turn(sweep.HEAVY, cfg, say.append))
        with mock.patch.object(sweep, "other_heavy_runs", return_value=[]), \
                mock.patch.object(sweep, "avail_mb", return_value=100.0):
            self.assertIn("under 600 MB", sweep.wait_turn(sweep.HEAVY, cfg, say.append))
        # the STOP file ends a wait too, not only the next run
        d = tempfile.mkdtemp(prefix="clk_stopwait_")
        try:
            cfg = sweep.Config(logs_root=d, busy_max_wait=3600, ram_max_wait=3600)
            open(cfg.stop_file, "w").close()
            sweep._BUSY["t"] = 0.0
            with mock.patch.object(sweep, "other_heavy_runs", return_value=["python -m unittest test_incentive_mm"]), \
                    mock.patch.object(sweep.time, "sleep"):
                self.assertIn("STOP file", sweep.wait_turn(sweep.HEAVY, cfg, say.append))
            with mock.patch.object(sweep, "other_heavy_runs", return_value=[]), \
                    mock.patch.object(sweep, "avail_mb", return_value=100.0), mock.patch.object(sweep.time, "sleep"):
                self.assertIn("STOP file", sweep.wait_turn(sweep.HEAVY, cfg, say.append))
        finally:
            sweep.rmtree(d)

    def test_a_heavy_run_is_a_unittest_of_the_bot_module_not_a_batch_that_lists_it(self):
        """12/06: another session's batch runner lists test_incentive_mm among its arguments
        for its whole run; only its `-m unittest test_incentive_mm` child is the heavy run."""
        for c in (r"C:\Py\python.exe -m unittest test_incentive_mm",
                  "python -m unittest test_incentive_mm.TestScreen.test_x",
                  "python.exe -m unittest test_imm_review test_incentive_mm"):
            self.assertRegex(c, sweep._HEAVY_RUN)
        for c in ("python -I p4/run_mods2.py wt out test_imm_defense test_incentive_mm test_bait_watch",
                  "python -m unittest test_incentive_mm_extra",
                  "python -m clock_sweep.sweep run --modules test_incentive_mm"):
            self.assertNotRegex(c, sweep._HEAVY_RUN)

    def test_sandbox_first_moves_install_above_the_first_kl_import_and_keeps_crlf(self):
        d = tempfile.mkdtemp(prefix="clk_sbx_")
        try:
            files = {
                "kl_mod.py": "X = 1\n",
                "test_a.py": "import os\r\nimport sys\r\nimport kl_mod\r\nimport imm_test_sandbox\r\n"
                             "imm_test_sandbox.install()\r\n",
                "test_b.py": "import imm_test_sandbox\nimport kl_mod\nimm_test_sandbox.install(kl_mod)\n",
                "test_c.py": "import imm_test_sandbox\nimm_test_sandbox.install()\nimport kl_mod\n",
                "test_d.py": "import kl_mod\n",
            }
            for name, body in files.items():
                with open(os.path.join(d, name), "wb") as fh:
                    fh.write(body.encode())
            rows = {r["module"]: r for r in sweep.sandbox_first(d)}

            def read(n):
                with open(os.path.join(d, n), "rb") as fh:
                    return fh.read().decode()
            self.assertEqual(rows["test_a.py"]["action"], "moved")
            self.assertEqual(read("test_a.py"), "import os\r\nimport sys\r\nimport imm_test_sandbox\r\n"
                                                + sweep.NEW_INSTALL + "\r\nimport kl_mod\r\n")
            self.assertEqual(rows["test_b.py"]["action"], "added")
            self.assertEqual(read("test_b.py"), "import imm_test_sandbox\n" + sweep.NEW_INSTALL
                                                + "\nimport kl_mod\nimm_test_sandbox.install(kl_mod)\n")
            self.assertNotIn("test_c.py", rows)                    # install() already first
            self.assertEqual(read("test_c.py"), files["test_c.py"])
            self.assertEqual(rows["test_d.py"]["action"], "skipped")   # no install() to move
        finally:
            sweep.rmtree(d)

    def test_retention_keeps_the_newest_sweeps_logs_and_names_the_rest(self):
        d = tempfile.mkdtemp(prefix="clk_ret_")
        try:
            runs = [f"202611{n:02d}T030000Z" for n in range(1, 7)]
            for n in runs + ["notes"]:
                os.makedirs(os.path.join(d, n))
            said = []
            gone = sweep.prune_logs(d, 4, said.append)
            self.assertEqual(gone, runs[:2])
            self.assertEqual(sorted(os.listdir(d)), sorted(runs[2:] + ["notes"]))
            self.assertEqual(len(said), 2)
        finally:
            sweep.rmtree(d)

    def test_the_lock_refuses_a_second_sweep_and_a_dead_owner_is_taken_over(self):
        d = tempfile.mkdtemp(prefix="clk_lock_")
        try:
            cfg = sweep.Config(logs_root=d, work_root=os.path.join(d, "w"), report=os.path.join(d, "r.json"))
            self.assertTrue(sweep.take_lock(cfg.lock_file))
            rep = sweep.run_sweep(cfg, say=lambda s: None)
            self.assertEqual(rep["status"], "refused")
            self.assertFalse(os.path.exists(cfg.report))
            sweep.release_lock(cfg.lock_file)
            self.assertFalse(os.path.exists(cfg.lock_file))
            with open(cfg.lock_file, "w") as fh:                  # a sweep that died
                json.dump({"pid": 0, "t": time.time()}, fh)
            self.assertTrue(sweep.take_lock(cfg.lock_file))
            sweep.release_lock(cfg.lock_file)
        finally:
            sweep.rmtree(d)


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=clock-sweep-test", "-c", "user.email=clock-sweep@example.invalid",
                    *args], cwd=cwd, check=True, capture_output=True)


class TestSweepEndToEnd(unittest.TestCase):
    """A fake repo of six test modules swept at +7 / +14 / +35:
    - a date bomb that trips 9.5 days out;
    - a test red today;
    - a test only the harness breaks;
    - a flake that fails once at +14;
    - a clean module;
    - one named like the sweep's own tests, which any shift breaks."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="clk_e2e_")
        repo = os.path.join(cls.tmp, "repo")
        os.makedirs(repo)
        cls.deadline = time.time() + 9.5 * DAY
        marker = os.path.join(cls.tmp, "flaky_marker")
        files = {
            "test_bomb.py": "import time, unittest\nDEADLINE = %r\n\n\nclass T(unittest.TestCase):\n"
                            "    def test_before_the_deadline(self):\n"
                            "        self.assertLess(time.time(), DEADLINE, 'past the fixture date')\n\n"
                            "    def test_always(self):\n        pass\n" % cls.deadline,
            "test_red.py": "import unittest\n\n\nclass T(unittest.TestCase):\n"
                           "    def test_red(self):\n        self.fail('red today')\n",
            "test_harness.py": "import os, unittest\n\n\nclass T(unittest.TestCase):\n"
                               "    def test_plain_only(self):\n"
                               "        self.assertNotIn('CLOCK_SHIFT_DAYS', os.environ)\n",
            "test_flaky.py": "import os, unittest\nM = %r\n\n\nclass T(unittest.TestCase):\n"
                             "    def test_once(self):\n"
                             "        if os.environ.get('CLOCK_SHIFT_DAYS') == '14.0' and not os.path.exists(M):\n"
                             "            open(M, 'w').close()\n            self.fail('once')\n" % marker,
            "test_ok.py": "import unittest\n\n\nclass T(unittest.TestCase):\n"
                          "    def test_ok(self):\n        pass\n",
            "test_clock_sweep.py": "import os, unittest\n\n\nclass T(unittest.TestCase):\n"
                                   "    def test_unshifted(self):\n"
                                   "        self.assertNotIn('CLOCK_SHIFT_DAYS', os.environ)\n",
        }
        for name, body in files.items():
            with open(os.path.join(repo, name), "w", encoding="utf-8") as fh:
                fh.write(body)
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "fixture")
        cls.work = os.path.join(cls.tmp, "work")
        os.makedirs(os.path.join(cls.work, "20261101T030000Z-0123456789"))       # a copy an old sweep left
        os.makedirs(os.path.join(cls.work, "not-a-copy"))
        cls.cfg = sweep.Config(repo=repo, rev="main", shifts=(7, 14, 35),
                               report=os.path.join(cls.tmp, "moat", "clock_sweep.json"),
                               logs_root=os.path.join(cls.tmp, "logs"), work_root=cls.work, timeout=120,
                               ram_max_wait=5, busy_max_wait=5)
        cls.said = []
        with mock.patch.object(sweep, "other_heavy_runs", return_value=[]), \
                mock.patch.object(sweep, "avail_mb", return_value=8000.0), mock.patch.dict(os.environ):
            os.environ.pop("CLOCK_SWEEP_SELF_MODULES", None)       # the default, whatever this run was given
            cls.rep = sweep.run_sweep(cls.cfg, say=cls.said.append)

    @classmethod
    def tearDownClass(cls):
        sweep.rmtree(cls.tmp)

    def test_it_completes_over_every_module_and_shift(self):
        rep = self.rep
        self.assertEqual(rep["status"], "complete", rep.get("error"))
        self.assertEqual((rep["modules_total"], rep["modules_done"]), (6, 6))
        shift_rows = [r for r in rep["runs"] if r["kind"] == "shift"]
        self.assertEqual(len(shift_rows), 15)
        self.assertEqual({(r["module"], r["shift"]) for r in shift_rows},
                         {(m, s) for m in ("test_bomb", "test_flaky", "test_harness", "test_ok", "test_red")
                          for s in (7.0, 14.0, 35.0)})
        self.assertTrue(all(r["rc"] == 0 for r in shift_rows if r["module"] == "test_ok"))
        self.assertFalse(any(r["module"] == "test_ok" and r["kind"] in ("base", "plain") for r in rep["runs"]))
        self.assertTrue(rep["probe"]["ok"])
        self.assertEqual(len(rep["sha"]), 40)

    def test_the_bomb_is_confirmed_and_bisected_to_the_day(self):
        bombs = self.rep["bombs"]
        self.assertEqual([b["test"] for b in bombs], ["test_bomb.T.test_before_the_deadline"])
        b = bombs[0]
        self.assertEqual((b["last_pass_shift"], b["first_fail_shift"]), (9.0, 10.0))
        self.assertTrue(b["bisected"])
        self.assertEqual(b["fails_at"], [14.0, 35.0])
        self.assertIn("past the fixture date", b["detail"])
        after = sweep.datetime.strptime(b["trips_after"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=sweep.timezone.utc).timestamp()
        by = sweep.datetime.strptime(b["trips_by"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=sweep.timezone.utc).timestamp()
        self.assertLess(after, self.deadline)
        self.assertGreaterEqual(by, self.deadline)
        self.assertLess(by - after, 1.2 * DAY)
        self.assertEqual(sum(1 for r in self.rep["runs"] if r["kind"] == "bisect"), 3)

    def test_today_harness_and_flake_are_never_called_bombs(self):
        rep = self.rep
        self.assertEqual([x["test"] for x in rep["red_today"]], ["test_red.T.test_red"])
        self.assertEqual([x["test"] for x in rep["harness_only"]], ["test_harness.T.test_plain_only"])
        self.assertEqual([x["test"] for x in rep["unconfirmed"]], ["test_flaky.T.test_once"])
        self.assertEqual(rep["incomplete"], [])

    def test_the_sweeps_own_module_runs_plainly_and_at_no_shift(self):
        rep = self.rep
        self.assertEqual([(r["kind"], r["shift"], r["rc"]) for r in rep["runs"] if r["module"] == "test_clock_sweep"],
                         [("plain", None, 0)])
        self.assertEqual([(x["test"], x["rc"], x["ran"]) for x in rep["self_test"]], [("test_clock_sweep", 0, 1)])
        self.assertIn("1 self-test (plain run only)", rep["summary"])

    def test_the_empty_switch_shifts_the_sweeps_own_module_as_before(self):
        cfg = sweep.Config(repo=self.cfg.repo, shifts=(7,), modules=["test_clock_sweep"], timeout=120,
                           report=os.path.join(self.tmp, "moat_self", "clock_sweep.json"),
                           logs_root=os.path.join(self.tmp, "logs_self"),
                           work_root=os.path.join(self.tmp, "work_self"))
        with mock.patch.object(sweep, "other_heavy_runs", return_value=[]), \
                mock.patch.object(sweep, "avail_mb", return_value=8000.0), \
                mock.patch.dict(os.environ, {"CLOCK_SWEEP_SELF_MODULES": ""}):
            rep = sweep.run_sweep(cfg, say=lambda s: None)
        self.assertEqual(rep["status"], "complete", rep.get("error"))
        self.assertEqual([(r["kind"], r["shift"]) for r in rep["runs"]],
                         [("shift", 7.0), ("base", 0.0), ("plain", None)])
        self.assertEqual([x["test"] for x in rep["harness_only"]], ["test_clock_sweep.T.test_unshifted"])
        self.assertEqual(rep["self_test"], [])
        self.assertNotIn("self-test", rep["summary"])

    def test_the_report_the_log_line_retention_and_the_lock(self):
        with open(self.cfg.report, encoding="utf-8") as fh:
            on_disk = json.load(fh)
        self.assertEqual(on_disk["run_id"], self.rep["run_id"])
        self.assertIn("1 bomb(s)", on_disk["summary"])
        with open(os.path.join(os.path.dirname(self.cfg.report), sweep.LOG_NAME), encoding="utf-8") as fh:
            lines = [json.loads(x) for x in fh if x.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["bombs"], ["test_bomb.T.test_before_the_deadline"])
        self.assertEqual((lines[0]["red_today"], lines[0]["harness_only"], lines[0]["unconfirmed"]), (1, 1, 1))
        self.assertEqual(sorted(os.listdir(self.work)), ["not-a-copy"])        # the old copy and this one: gone
        self.assertTrue(any("20261101T030000Z-0123456789" in x for x in self.rep["retention"]))
        self.assertFalse(os.path.exists(self.cfg.lock_file))
        logs = os.path.join(self.cfg.logs_root, self.rep["run_id"])
        self.assertTrue(os.path.exists(os.path.join(logs, "sweep.log")))
        self.assertFalse(os.path.exists(os.path.join(logs, "progress.json")))

    def test_show_prints_the_report(self):
        p = subprocess.run([sys.executable, "-m", "clock_sweep.sweep", "show", "--report", self.cfg.report],
                           cwd=HERE, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("BOMB test_bomb.T.test_before_the_deadline", p.stdout)
        self.assertIn("RED TODAY test_red.T.test_red", p.stdout)
        self.assertIn("SELF TEST test_clock_sweep: the sweep's own tests", p.stdout)

    def test_the_stop_file_stops_a_sweep_before_any_run_and_says_so(self):
        logs = os.path.join(self.tmp, "logs_stop")
        os.makedirs(logs)
        cfg = sweep.Config(repo=self.cfg.repo, report=os.path.join(self.tmp, "moat_stop", "clock_sweep.json"),
                           logs_root=logs, work_root=os.path.join(self.tmp, "work_stop"))
        open(cfg.stop_file, "w").close()
        rep = sweep.run_sweep(cfg, say=lambda s: None)
        self.assertEqual(rep["status"], "stopped")
        self.assertIn("STOP", rep["stop_reason"])
        self.assertEqual(rep["runs"], [])
        self.assertTrue(os.path.exists(cfg.report))


if __name__ == "__main__":
    unittest.main()
