"""Tests for the stored login as a second try when the one-year token is
rejected (R-261227-01; Jack 2026-12-28: "Do 2-11"): claude_login.py for the
Python jobs, and the one block the five PowerShell launchers share.

No test here runs claude, reads the token file or prints an environment: the
child process is a fake, and every assertion on an environment compares names.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()

import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

import claude_login as cl  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LAUNCHERS = ("run_imm_daily_review.ps1", "run_kalshi_daily_recap.ps1", "run_cpi_pilot_report.ps1",
             "run_high_temp_digest.ps1", "run_yt_rescore.ps1")
BLOCK_RX = re.compile(r"(?s)# SECOND TRY ON THE STORED LOGIN.*?# END OF THE SECOND TRY BLOCK[^\n]*\n")


class Done:
    def __init__(self, rc, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def fake_runs(*results):
    """A subprocess.run that hands out `results` in turn and records each call's env NAMES."""
    seen, left = [], list(results)

    def run(cmd, env=None, **kw):
        seen.append((list(cmd), sorted(env or {}), dict(kw)))
        return left.pop(0)
    return run, seen


class TestPythonFallback(unittest.TestCase):
    ENV = {"PATH": "x", cl.TOKEN_VAR: "dummy", "ANTHROPIC_API_KEY": "k", "OTHER": "1"}
    REJECTED = Done(1, "Failed to authenticate: OAuth token has expired")

    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop(cl.SWITCH, None)

    def test_a_rejected_token_runs_once_more_without_it_and_without_an_api_key(self):
        run, seen = fake_runs(self.REJECTED, Done(0, "OK"))
        with mock.patch.object(subprocess, "run", run):
            p, note = cl.run(["claude", "-p"], dict(self.ENV), timeout=5, cwd="here")
        self.assertEqual((p.returncode, p.stdout, note), (0, "OK", cl.FELL_BACK))
        self.assertEqual([names for _c, names, _k in seen],
                         [sorted(self.ENV), ["OTHER", "PATH"]])           # the second: no token, no API key
        self.assertEqual([k for _c, _n, k in seen], [{"timeout": 5, "cwd": "here"}] * 2)
        self.assertEqual(seen[0][0], seen[1][0])                         # the same command

    def test_both_logins_failing_returns_the_second_failure_with_the_note(self):
        run, seen = fake_runs(self.REJECTED, Done(1, "", "Not logged in. Run /login"))
        with mock.patch.object(subprocess, "run", run):
            p, note = cl.run(["claude"], dict(self.ENV))
        self.assertEqual((p.returncode, p.stderr, note, len(seen)), (1, "Not logged in. Run /login", cl.FELL_BACK, 2))

    def test_no_second_run_without_a_login_error_a_token_or_with_the_switch_off(self):
        for first, env, switch in ((Done(0, "the oauth token was mentioned"), self.ENV, None),   # a clean exit
                                   (Done(1, "exit 1: out of budget"), self.ENV, None),           # another failure
                                   (self.REJECTED, {"PATH": "x"}, None),                         # already the stored login
                                   (self.REJECTED, self.ENV, "0")):                              # the switch
            run, seen = fake_runs(first)
            if switch is None:
                os.environ.pop(cl.SWITCH, None)
            else:
                os.environ[cl.SWITCH] = switch
            with mock.patch.object(subprocess, "run", run):
                p, note = cl.run(["claude"], dict(env))
            self.assertIs(p, first)
            self.assertEqual((note, len(seen)), ("", 1))

    def test_a_timeout_is_raised_as_subprocess_raises_it(self):
        def run(cmd, env=None, **kw):
            raise subprocess.TimeoutExpired(cmd, 5)
        with mock.patch.object(subprocess, "run", run), self.assertRaises(subprocess.TimeoutExpired):
            cl.run(["claude"], dict(self.ENV), timeout=5)

    def test_every_login_error_the_jobs_know_counts(self):
        for text in ("Failed to authenticate", "OAuth session expired", "OAuth token revoked", "Not logged in",
                     "Please run /login", "Invalid API key", '{"type":"authentication_error"}'):
            self.assertTrue(cl.login_error(Done(1, text)), text)
            self.assertTrue(cl.login_error(Done(1, "", text)), text)
            self.assertFalse(cl.login_error(Done(0, text)), text)

    def test_the_python_jobs_that_run_claude_go_through_it(self):
        # each `claude -p` child of a job that reads the token file: no bare subprocess.run on it
        for name in ("imm_family_watch.py", "sms_inbox.py", "wave_pocket_publish.py", "imm_pocket_publish.py"):
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                src = f.read()
            self.assertIn("claude_login.run(cmd, ", src, name)
            self.assertNotRegex(src, r"(?s)subprocess\.run\(cmd,[^)]{0,400}env=", name)   # none with its own env


class TestFamilyWatch(unittest.TestCase):
    """The watch's research run: the second try, and what it tells Jack."""

    @classmethod
    def setUpClass(cls):
        import imm_family_watch
        cls.fw = imm_family_watch

    def run_with(self, *results):
        run, seen = fake_runs(*results)
        with mock.patch.object(subprocess, "run", run), \
                mock.patch.object(self.fw, "research_token", lambda: "dummy"), \
                mock.patch.dict(os.environ):
            os.environ.pop(cl.SWITCH, None)
            return self.fw.run_research("x"), seen

    def test_a_rejected_token_is_researched_on_the_stored_login(self):
        (text, cost, err), seen = self.run_with(
            Done(1, '{"result": "Failed to authenticate: OAuth token has expired"}'),
            Done(0, '{"result": "RESULTS", "total_cost_usd": 0.5}'))
        self.assertEqual((text, cost, err), ("RESULTS", 0.5, ""))
        self.assertTrue(self.fw.RESEARCH_FELL_BACK)
        self.assertIn(cl.TOKEN_VAR, seen[0][1])
        self.assertNotIn(cl.TOKEN_VAR, seen[1][1])
        (_t, _c, err), _seen = self.run_with(Done(0, '{"result": "RESULTS"}'))
        self.assertEqual(err, "")
        self.assertFalse(self.fw.RESEARCH_FELL_BACK)                     # the next clean run clears it

    def test_both_failing_says_so_and_still_reads_as_a_login_failure(self):
        (text, _c, err), seen = self.run_with(
            Done(1, '{"result": "Failed to authenticate"}'),
            Done(1, '{"result": "Not logged in"}', "Please run /login"))
        self.assertEqual(len(seen), 2)
        self.assertTrue(err.startswith("the token file's token was rejected and the stored login failed too; exit 1"))
        self.assertTrue(self.fw.research_login_failure(text, err))

    def test_check_login_fails_on_a_dead_token_even_when_the_stored_login_works(self):
        import contextlib
        import io
        run, _seen = fake_runs(Done(1, '{"result": "Failed to authenticate"}'), Done(0, '{"result": "OK"}'))
        buf = io.StringIO()
        with mock.patch.object(subprocess, "run", run), mock.patch.object(self.fw, "research_token", lambda: "dummy"), \
                mock.patch.dict(os.environ), contextlib.redirect_stdout(buf):
            os.environ.pop(cl.SWITCH, None)
            rc = self.fw.check_login()
        self.assertEqual(rc, 1)
        self.assertIn("the token file's token was REJECTED; the stored login works", buf.getvalue())


def _src(name):
    with open(os.path.join(HERE, name), encoding="utf-8-sig") as f:
        return f.read().replace("\r\n", "\n")


class TestLaunchers(unittest.TestCase):
    """The five scheduled launchers carry one block and use it where claude failed to log in."""

    def test_the_block_is_the_same_text_in_all_five(self):
        blocks = {}
        for name in LAUNCHERS:
            m = BLOCK_RX.findall(_src(name))
            self.assertEqual(len(m), 1, name)
            blocks[name] = m[0]
        self.assertEqual(len(set(blocks.values())), 1, sorted(blocks))
        block = blocks[LAUNCHERS[0]]
        self.assertIn("Remove-Item Env:CLAUDE_CODE_OAUTH_TOKEN", block)
        self.assertIn("KL_CLAUDE_TOKEN_FALLBACK", block)

    def test_each_launcher_falls_back_in_its_run_and_in_its_login_check(self):
        for name in LAUNCHERS:
            src = BLOCK_RX.sub("", _src(name))
            self.assertGreaterEqual(len(re.findall(r"\(Use-StoredLogin\)", src)), 2, name)   # the run, the check
            self.assertIn("on the stored login (KL_CLAUDE_TOKEN_FALLBACK=0 turns this off)", src, name)
            self.assertIn("$LoginFixBoth", src, name)                    # the alert names both logins
            # the block sits after the token is read and before the login check that uses it
            whole = _src(name)
            self.assertLess(whole.index('$Auth = "token file"'), whole.index("# SECOND TRY ON THE STORED LOGIN"), name)
            self.assertLess(whole.index("# END OF THE SECOND TRY BLOCK"), whole.index("if ($CheckLogin) {"), name)
            # nothing puts an API key back: that would bill the API
            self.assertNotRegex(whole, r"\$env:ANTHROPIC_(API_KEY|AUTH_TOKEN)\s*=", name)

    def test_the_review_reads_a_login_error_only_off_a_failed_run(self):
        # a finished review's last lines can say "oauth token" (it reviews this very fix)
        self.assertIn("if ($r.ExitCode -ne 0 -and $tail -match $LoginError) {", _src("run_imm_daily_review.ps1"))


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestTheBlockRuns(unittest.TestCase):
    """The block itself, run by PowerShell with a dummy token in the child's environment."""
    exe = "powershell"

    def ps(self, auth, switch=None):
        d = tempfile.mkdtemp(prefix="kl-login-")
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "h.ps1")
        with open(path, "w", encoding="utf-8") as f:
            f.write("$ErrorActionPreference = 'Stop'\n$Auth = '" + auth + "'\n"
                    + BLOCK_RX.search(_src(LAUNCHERS[0])).group(0)
                    + "$a = Use-StoredLogin\n$had = [bool]$env:CLAUDE_CODE_OAUTH_TOKEN\n$b = Use-StoredLogin\n"
                      "\"$a|$had|$b|$Auth|$([bool]$env:ANTHROPIC_API_KEY)\"\n")
        env = {k: v for k, v in os.environ.items()
               if k not in (cl.TOKEN_VAR, cl.SWITCH) and k not in cl.API_VARS}
        env[cl.TOKEN_VAR] = "dummy-not-a-token"
        if switch is not None:
            env[cl.SWITCH] = switch
        p = subprocess.run([self.exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", path],
                           capture_output=True, text=True, timeout=120, cwd=d, env=env)
        self.assertEqual(p.returncode, 0, p.stderr[-400:])
        return p.stdout.strip().splitlines()[-1]

    def test_on_the_token_it_drops_the_token_once_and_says_which_login_is_in_use(self):
        self.assertEqual(self.ps("token file"),
                         "True|False|False|stored login (the token file's token was rejected)|False")

    def test_on_the_stored_login_or_with_the_switch_off_it_changes_nothing(self):
        self.assertEqual(self.ps("stored login"), "False|True|False|stored login|False")
        self.assertEqual(self.ps("token file", switch="0"), "False|True|False|token file|False")
        self.assertEqual(self.ps("token file", switch="1"),
                         "True|False|False|stored login (the token file's token was rejected)|False")


@unittest.skipUnless(shutil.which("pwsh"), "needs pwsh 7")
class TestTheBlockRunsPwsh(TestTheBlockRuns):
    exe = "pwsh"


if __name__ == "__main__":
    unittest.main()
