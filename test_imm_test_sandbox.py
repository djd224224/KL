"""THE TEST SANDBOX AT IMPORT (2026-11-29, imm_test_sandbox.py): no test process may read
or write the live run-logs, however its tests are run. At 02:08Z 11/29 a TestCase of
test_incentive_mm run from a debug script's own TestSuite skipped setUpModule and deleted
the live wave list and the UNWIND_ONLY_WAVES switch."""
import ast
import glob
import importlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm  # noqa: E402
imm_test_sandbox.install(imm)
sb = imm_test_sandbox


class TestSandbox(unittest.TestCase):

    def test_incentive_mm_keeps_no_live_path(self):
        self.assertFalse(sb.is_live(imm.STATUS_DIR), imm.STATUS_DIR)
        self.assertEqual(sb.live_paths(imm), [])
        for p in (imm.UNWIND_WAVES_ONLY_FILE, imm.HALT_FILE, imm.pvd_path(),
                  imm.IncentiveMarketMaker.PERSIST_PATH, imm.IncentiveMarketMaker.ORDER_JOURNAL_PATH):
            self.assertFalse(sb.is_live(p), p)

    def test_every_test_module_installs_it_before_any_kl_import(self):
        """12/04: 70 test modules imported the code they test before install(), so its
        import-time loads read the LIVE run-logs -- importing this module put 8,146 live
        wave markets in PVD_MARKETS. In every test module an imm_test_sandbox.install()
        call now comes before the first import of any other KL module (module level, into
        if / try / with bodies)."""
        mods = {os.path.splitext(os.path.basename(f))[0]
                for f in glob.glob(os.path.join(HERE, "*.py"))}

        def flat(body):
            for node in body:
                yield node
                if isinstance(node, (ast.If, ast.With)):
                    yield from flat(node.body)
                    yield from flat(getattr(node, "orelse", None) or [])
                elif isinstance(node, ast.Try):
                    for part in (node.body, *[h.body for h in node.handlers],
                                 node.orelse, node.finalbody):
                        yield from flat(part)

        def installs(node):
            fn = node.value.func if isinstance(node, ast.Expr) \
                and isinstance(node.value, ast.Call) else None
            return isinstance(fn, ast.Attribute) and fn.attr == "install" \
                and isinstance(fn.value, ast.Name) and fn.value.id == "imm_test_sandbox"

        late = []
        for f in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
            for node in flat(ast.parse(open(f, encoding="utf-8").read()).body):
                if installs(node):
                    break
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.module \
                    and not node.level else []
                kl = [n.split(".")[0] for n in names
                      if n.split(".")[0] in mods and n.split(".")[0] != "imm_test_sandbox"]
                if kl:
                    late.append(f"{os.path.basename(f)}:{node.lineno} imports {kl[0]} first")
                    break
        self.assertEqual(late, [])

    def test_the_early_kl_modules_in_words(self):
        """_early_kl_modules: KL files only, never this module, __main__ or a test module."""
        from types import SimpleNamespace as NS

        def kl(n):
            return NS(__file__=os.path.join(HERE, n + ".py"))
        mods = {"incentive_mm": kl("incentive_mm"), "imm_rows": kl("imm_rows"),
                "test_x": kl("test_x"), "__main__": kl("some_script"),
                "imm_test_sandbox": kl("imm_test_sandbox"), "json": json, "builtin_like": NS(),
                "elsewhere": NS(__file__=os.path.join(tempfile.gettempdir(), "elsewhere.py"))}
        self.assertEqual(sb._early_kl_modules(mods), ["imm_rows", "incentive_mm"])
        self.assertEqual(sb._early_kl_modules({}), [])

    def test_kl_code_imported_before_the_sandbox_is_refused(self):
        """12/04: install()'s first call raises when KL code was imported before it,
        naming the module -- not a test module (its own first lines install it). A child
        process; the probes are KL files for the run only, and touch no live path."""
        import shutil
        d = tempfile.mkdtemp(prefix="imm_sandbox_early_")
        self.addCleanup(shutil.rmtree, d, True)
        for name in ("early_kl_probe_mod", "test_early_kl_probe"):
            with open(os.path.join(d, name + ".py"), "w", encoding="utf-8") as fh:
                fh.write("X = 1\n")
        code = textwrap.dedent('''
            import os, sys
            sys.path.insert(0, __HERE__)
            sys.path.insert(0, __D__)
            import imm_test_sandbox as sb
            sb._KL_DIRS.add(os.path.normcase(__D__))
            import test_early_kl_probe
            print("EARLY A", sb._early_kl_modules())
            import early_kl_probe_mod
            print("EARLY B", sb._early_kl_modules())
            try:
                sb.install()
                print("INSTALLED")
            except RuntimeError as e:
                print("REFUSED", "early_kl_probe_mod" in str(e), sb._state["tmp"] is None)
        ''').replace("__HERE__", repr(HERE)).replace("__D__", repr(d))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env,
                             capture_output=True, text=True, timeout=120)
        txt = (out.stdout or "") + (out.stderr or "")
        self.assertIn("EARLY A []", txt, txt)
        self.assertIn("EARLY B ['early_kl_probe_mod']", txt, txt)
        self.assertIn("REFUSED True True", txt, txt)

    def test_the_bot_imported_after_the_sandbox_reads_nothing_live(self):
        """12/04: a test process that installs the sandbox first, then imports
        incentive_mm, opens no file under the live run-logs -- each import-time loader
        reads the sandbox -- and the state they fill is the sandbox's: empty. Imported
        first (the old order), this module's import opened 15 live files. A child
        process with no IMM_STATUS_DIR of its own (this process's points at its
        sandbox), and an audit hook listing every open of a live path."""
        code = textwrap.dedent('''
            import os, sys
            sys.path.insert(0, __HERE__)
            import imm_test_sandbox as sb
            opened = []
            def rec(event, args):
                if event == "open" and args and not isinstance(args[0], int):
                    p = os.fsdecode(os.fspath(args[0]))
                    if sb.is_live(p):
                        opened.append(p)
            sys.addaudithook(rec)
            sb.install()
            import incentive_mm as imm
            sb.install(imm)
            print("LIVE OPENS", len(opened), opened[:5])
            print("STATE", len(imm.PVD_MARKETS), len(imm.ELECTION_EXTRA_SERIES),
                  len(imm.FAMILY_VERDICTS), len(imm.POLITICS_NEWS_OUT), len(imm.ELECTION_DATES_EXTRA),
                  len(imm.AWARDS_DATES_EXTRA), len(imm.INFO_RISK_HELD), imm.SAT_GATE_STATE["verdict"] == "")
        ''').replace("__HERE__", repr(HERE))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        env.pop("IMM_STATUS_DIR", None)
        out = subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=HERE, env=env,
                             capture_output=True, text=True, timeout=600)
        txt = (out.stdout or "") + (out.stderr or "")
        self.assertIn("LIVE OPENS 0 []", txt, txt[-3000:])
        self.assertIn("STATE 0 0 0 0 0 0 0 True", txt, txt[-3000:])

    def test_install_is_idempotent(self):
        self.assertEqual(sb.install(imm), sb.install(imm))
        self.assertTrue(sb._state.get("guard"))             # one guard, however often

    def test_refuse_live(self):
        for p in (r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm\post_vote_dead_books.json",
                  os.path.join(sb.LIVE_RUNLOGS, "incentive-mm", "UNWIND_ONLY_WAVES"),
                  r"c:\users\jackd\documents\kl\RUN-LOGS"):
            with self.assertRaises(RuntimeError, msg=p):
                sb.refuse_live(p)
        ok = os.path.join(tempfile.gettempdir(), "x.json")
        self.assertEqual(sb.refuse_live(ok), ok)
        self.assertFalse(sb.is_live(r"C:\Users\jackd\Documents\KL\run-logs-elsewhere\x"))

    def test_every_test_module_installs_it_at_import(self):
        """A test module that imports incentive_mm installs the sandbox on the next line,
        so no runner -- a custom suite, a subclass in another file -- can skip it."""
        missing = []
        for f in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
            lines = open(f, encoding="utf-8").read().splitlines()
            idx = [i for i, l in enumerate(lines) if l.startswith("import incentive_mm as imm")]
            if not idx:
                continue
            nxt = lines[idx[0] + 1: idx[0] + 3]
            if not any(l.startswith("imm_test_sandbox.install(imm)") for l in nxt):
                missing.append(os.path.basename(f))
        self.assertEqual(missing, [])

    def test_every_test_module_reaching_incentive_mm_installs_it(self):
        """12/01 ~14:10Z: test_send_rt_settled_monitor reached incentive_mm through
        send_rt_settled_monitor -> send_comp_lead_monitor, never installed the sandbox, and
        its tearDown deleted five live files. Every test module whose imports reach
        incentive_mm -- at any depth, an import inside a function included -- calls
        imm_test_sandbox.install() at module level."""
        mods = {os.path.splitext(os.path.basename(f))[0]: f
                for f in glob.glob(os.path.join(HERE, "*.py"))}
        src, deps = {}, {}
        for m, f in mods.items():
            src[m] = open(f, encoding="utf-8", errors="replace").read()
            try:
                tree = ast.parse(src[m])
            except SyntaxError:
                deps[m] = set()
                continue
            names = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.Import):
                    names |= {a.name.split(".")[0] for a in n.names}
                elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
                    names.add(n.module.split(".")[0])
            deps[m] = {x for x in names if x in mods}

        def reaches(m):
            seen, todo = set(), [m]
            while todo:
                for d in deps.get(todo.pop(), ()):
                    if d not in seen:
                        seen.add(d)
                        todo.append(d)
            return "incentive_mm" in seen

        def installs(m):
            for node in ast.parse(src[m]).body:
                if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
                    fn = node.value.func
                    if isinstance(fn, ast.Attribute) and fn.attr == "install" \
                            and isinstance(fn.value, ast.Name) and fn.value.id == "imm_test_sandbox":
                        return True
            return False

        missing = sorted(m for m in mods if m.startswith("test_") and reaches(m) and not installs(m))
        self.assertEqual(missing, [])
        self.assertTrue(reaches("test_send_rt_settled_monitor"))
        # 12/03 (review R-261201-01): EVERY test module, not only those reaching
        # incentive_mm -- the crypto bots', the SMS inbox's, the fair writers' keep live
        # run-logs paths of their own
        missing_any = sorted(m for m in mods if m.startswith("test_") and not installs(m))
        self.assertEqual(missing_any, [])

    def test_the_guard_refuses_live_writes_and_lets_reads_pass(self):
        """12/03: whatever path a test builds, a write, delete or rename inside a live
        run-logs folder raises PermissionError before the OS sees it; a read passes. The
        probe's folder does not exist, so even a broken guard could write nothing."""
        import shutil
        probe = os.path.join(sb.LIVE_RUNLOGS, "__sandbox_guard_probe__", "x.json")
        probe2 = os.path.join(sb._LIVE_DEFAULT, "__sandbox_guard_probe__", "y.json")
        d = tempfile.mkdtemp(prefix="imm_sandbox_guard_")
        src = os.path.join(d, "src.json")
        with open(src, "w", encoding="utf-8") as fh:        # outside: not refused
            fh.write("{}")
        tries = {
            "open w": lambda: open(probe, "w"),
            "open a": lambda: open(probe2, "a"),
            "open r+": lambda: open(probe, "r+"),
            "open x": lambda: open(probe, "x"),
            "os.open": lambda: os.open(probe, os.O_WRONLY | os.O_CREAT),
            "remove": lambda: os.remove(probe),
            "unlink": lambda: os.unlink(probe2),
            "replace onto": lambda: os.replace(src, probe),
            "rename from": lambda: os.rename(probe, os.path.join(d, "z.json")),
            "rmdir": lambda: os.rmdir(os.path.dirname(probe)),
            "rmtree": lambda: shutil.rmtree(os.path.dirname(probe2)),
        }
        for what, fn in tries.items():
            with self.assertRaises(PermissionError, msg=what):
                fn()
        with self.assertRaises(FileNotFoundError):          # a read is not refused
            open(probe, "r")
        self.assertTrue(os.path.exists(src))
        self.assertIn(("open", probe), sb.refused())
        self.assertIn(("os.rename", probe), sb.refused())

    def test_the_guard_kill_switch(self):
        """IMM_TEST_SANDBOX_GUARD=0 leaves the guard out (a child process: an audit hook
        lasts its process). The probe's folder does not exist, so the open fails with
        FileNotFoundError, not the guard's PermissionError."""
        code = textwrap.dedent('''
            import os, sys
            sys.path.insert(0, HERE)
            import imm_test_sandbox as sb
            sb.install()
            try:
                open(os.path.join(sb.LIVE_RUNLOGS, "__sandbox_guard_probe__", "x.json"), "w")
            except PermissionError:
                print("GUARD ON")
            except FileNotFoundError:
                print("GUARD OFF")
        ''').replace("HERE", repr(HERE))
        for env_val, want in (("0", "GUARD OFF"), ("1", "GUARD ON")):
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", IMM_TEST_SANDBOX_GUARD=env_val)
            out = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertIn(want, out.stdout + out.stderr, out.stdout + out.stderr)

    def test_no_test_sends_email(self):
        """12/03 (the 12/02 14:38Z "IMM wave_breaker alert" a test emailed Jack): an SMTP
        connection or send, and any socket to a mail port, raises PermissionError before
        the network. The probes are safe even with a broken guard: an .invalid host never
        resolves, and nothing listens on 127.0.0.1's mail ports."""
        import smtplib
        import socket
        probe = "sandbox-probe.invalid"
        with self.assertRaises(PermissionError):
            smtplib.SMTP(probe, 587, timeout=2)
        with self.assertRaises(PermissionError):
            smtplib.SMTP_SSL(probe, 465, timeout=2)
        class _Sock:                     # smtplib audits a send only on an open socket
            sent = []

            def sendall(self, b):
                self.sent.append(b)

            def close(self):
                pass
        c = smtplib.SMTP()                                    # no host: no connect
        c.sock = _Sock()
        with self.assertRaises(PermissionError):
            c.send(b"QUIT\r\n")
        self.assertEqual(_Sock.sent, [])
        c.sock = None
        for port in (25, 465, 587):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            try:
                with self.assertRaises(PermissionError, msg=port):
                    s.connect(("127.0.0.1", port))
            finally:
                s.close()
        got = sb.refused()
        self.assertIn(("smtplib.connect", f"{probe}:587"), got)
        self.assertIn(("smtplib.connect", f"{probe}:465"), got)
        self.assertIn(("socket.connect", "127.0.0.1:25"), got)
        self.assertTrue(any(e == "smtplib.send" for e, _ in got), got)

    def test_no_test_reads_the_inbox(self):
        """12/06 (imm_review's section 6c reads Jack's inbox over IMAP, and collect runs in
        tests): an IMAP connection, and any socket to an IMAP port, raises PermissionError
        before the network. The probes are safe with a broken guard too: an .invalid host
        never resolves, and nothing listens on 127.0.0.1's IMAP ports."""
        import imaplib
        import socket
        probe = "sandbox-probe.invalid"
        with self.assertRaises(PermissionError):
            imaplib.IMAP4_SSL(probe, 993, timeout=2)
        with self.assertRaises(PermissionError):
            imaplib.IMAP4(probe, 143, timeout=2)
        for port in (143, 993):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            try:
                with self.assertRaises(PermissionError, msg=port):
                    s.connect(("127.0.0.1", port))
            finally:
                s.close()
        got = sb.refused()
        self.assertIn(("imaplib.open", f"{probe}:993"), got)
        self.assertIn(("imaplib.open", f"{probe}:143"), got)
        self.assertIn(("socket.connect", "127.0.0.1:993"), got)

    def test_the_bots_alerter_is_stopped_and_the_test_runs_on(self):
        """The 12/02 path: the bot's Alerter with credentials and a recipient. Its
        send_message catches the refusal and returns False; nothing reached Gmail. The
        credentials here are fakes and the recipient an .invalid address, and the guard
        is checked on an .invalid host first, so a broken guard fails before Gmail."""
        import smtplib
        with self.assertRaises(PermissionError):
            smtplib.SMTP("sandbox-probe.invalid", 25, timeout=2)
        from unittest import mock
        before = len(sb.refused())
        with mock.patch.multiple(imm, ALERT_EMAIL_FROM="sandbox-from@example.invalid",
                                 ALERT_EMAIL_PASSWORD="not-a-password",
                                 ALERT_RECIPIENTS=["sandbox-to@example.invalid"]):
            al = imm.Alerter("SANDBOX", live=False)
            self.assertTrue(al.enabled)
            self.assertFalse(al.send_message("sandbox probe", subject="sandbox probe"))
        new = sb.refused()[before:]
        self.assertEqual(new, [("smtplib.connect", "smtp.gmail.com:465")], new)

    def test_the_kill_switch_lets_email_through_the_guard(self):
        """IMM_TEST_SANDBOX_GUARD=0 leaves the email refusal out too: the .invalid host then
        fails to resolve (an OSError that is not PermissionError) -- still nothing sent."""
        code = textwrap.dedent('''
            import smtplib, sys
            sys.path.insert(0, HERE)
            import imm_test_sandbox as sb
            sb.install()
            try:
                smtplib.SMTP("sandbox-probe.invalid", 25, timeout=2)
            except PermissionError:
                print("MAIL REFUSED")
            except OSError:
                print("MAIL NOT GUARDED")
        ''').replace("HERE", repr(HERE))
        for env_val, want in (("0", "MAIL NOT GUARDED"), ("1", "MAIL REFUSED")):
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", IMM_TEST_SANDBOX_GUARD=env_val)
            out = subprocess.run([sys.executable, "-c", code], cwd=HERE, env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertIn(want, out.stdout + out.stderr, out.stdout + out.stderr)

    def test_a_module_imported_after_install_is_swept_and_the_env_points_home(self):
        """A KL module imported AFTER install() -- a test's own lazy import -- has its live
        paths swept as soon as it runs, and a folder it takes from IMM_STATUS_DIR is the
        sandbox's."""
        self.assertFalse(sb.is_live(os.environ["IMM_STATUS_DIR"]), os.environ["IMM_STATUS_DIR"])
        self.assertTrue(os.environ["IMM_STATUS_DIR"].startswith(sb.install(imm)))
        d = tempfile.mkdtemp(prefix="imm_sandbox_late_")
        name = "late_kl_module_for_sandbox_test"
        with open(os.path.join(d, name + ".py"), "w", encoding="utf-8") as fh:
            fh.write("import os\n"
                     "LIVE = r'C:\\Users\\jackd\\Documents\\KL\\run-logs\\incentive-mm\\x.json'\n"
                     "DIR = os.environ.get('IMM_STATUS_DIR', r'C:\\Users\\jackd\\Documents\\KL"
                     "\\run-logs\\incentive-mm')\n"
                     "class K:\n"
                     "    P = r'C:\\Users\\jackd\\Documents\\KL\\run-logs\\gas-bot\\y.json'\n")
        old_dirs = set(sb._KL_DIRS)
        sb._KL_DIRS.add(os.path.normcase(d))
        sys.path.insert(0, d)
        try:
            mod = importlib.import_module(name)
            self.assertFalse(sb.is_live(mod.LIVE), mod.LIVE)
            self.assertFalse(sb.is_live(mod.DIR), mod.DIR)
            self.assertFalse(sb.is_live(mod.K.P), mod.K.P)
            self.assertTrue(mod.LIVE.endswith(os.path.join("incentive-mm", "x.json")), mod.LIVE)
        finally:
            sys.path.remove(d)
            sys.modules.pop(name, None)
            sb._KL_DIRS.clear()
            sb._KL_DIRS.update(old_dirs)

    def test_the_0208_run_now_touches_nothing_live(self):
        """The 02:08Z run again, in a child process: a subclass of TestPostVoteDeadBooks in
        __main__, run by a hand-built TestSuite, writing and deleting the wave list. A
        tripwire turns any write, delete or rename of a live path into an error first."""
        code = textwrap.dedent('''
            import builtins, os, sys, unittest
            sys.path.insert(0, HERE)
            import imm_test_sandbox as sb
            _open, _rm, _unl, _rep, _ren = builtins.open, os.remove, os.unlink, os.replace, os.rename
            def trip(p):
                if sb.is_live(str(p)):
                    raise SystemExit("TRIPWIRE-LIVE-TOUCH " + str(p))
            def g_open(p, mode="r", *a, **k):
                if any(c in mode for c in "wax+"):
                    trip(p)
                return _open(p, mode, *a, **k)
            builtins.open = g_open
            os.remove = lambda p, *a, **k: (trip(p), _rm(p, *a, **k))[1]
            os.unlink = lambda p, *a, **k: (trip(p), _unl(p, *a, **k))[1]
            os.replace = lambda s, d, *a, **k: (trip(s), trip(d), _rep(s, d, *a, **k))[2]
            os.rename = lambda s, d, *a, **k: (trip(s), trip(d), _ren(s, d, *a, **k))[2]
            import test_incentive_mm as T
            class D(T.TestPostVoteDeadBooks):
                def test_x(self):
                    self._write({"KXGOOD-99DEC31-A": {"bid_max": 49, "ask_min": 51, "size": 200}})
                    open(T.imm.UNWIND_WAVES_ONLY_FILE, "w").close()
                    self.addCleanup(lambda: os.path.exists(T.imm.UNWIND_WAVES_ONLY_FILE)
                                    and os.remove(T.imm.UNWIND_WAVES_ONLY_FILE))
                    T._clean_persist()
                    assert not sb.is_live(T.imm.pvd_path()), T.imm.pvd_path()
            r = unittest.TextTestRunner(verbosity=0).run(unittest.TestSuite([D("test_x")]))
            print("RESULT", r.wasSuccessful(), len(r.errors), len(r.failures))
        ''').replace("HERE", repr(HERE))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=HERE, env=env,
                             capture_output=True, text=True, timeout=600)
        txt = (out.stdout or "") + (out.stderr or "")
        self.assertNotIn("TRIPWIRE-LIVE-TOUCH", txt, txt[-2000:])
        self.assertIn("RESULT True 0 0", txt, txt[-2000:])


if __name__ == "__main__":
    unittest.main()
