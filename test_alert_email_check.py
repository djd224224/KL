"""Tests for alert_email_check.py and its wiring into the hourly
remote_control_check.ps1 (Jack 2026-12-28: "Ensure there are no issues
communicating between mobile and Claude and desktop going forward"). A fake
stands in for Gmail: nothing here signs in anywhere or reads the registry."""

import os
import re
import smtplib
import unittest
from unittest import mock

import imm_test_sandbox  # noqa: E402  never the live run-logs
imm_test_sandbox.install()  # before any KL import
import alert_email_check as ck

HERE = os.path.dirname(os.path.abspath(__file__))


def fake_smtp(script):
    """An SMTP_SSL stand-in: `script` lists, per connection, None (signs in),
    an exception class/instance raised at the sign-in, or ("connect", exc)."""
    calls = {"n": 0, "logins": [], "quits": 0}

    class Server:
        def __init__(self, host, port, timeout=None):
            self.step = script[min(calls["n"], len(script) - 1)]
            calls["n"] += 1
            if isinstance(self.step, tuple):
                raise self.step[1]

        def login(self, frm, pw):
            calls["logins"].append((frm, pw))
            if self.step is not None:
                raise self.step

        def quit(self):
            calls["quits"] += 1

    return Server, calls


REFUSED = smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
DROPPED = smtplib.SMTPServerDisconnected("Connection unexpectedly closed")     # 2026-12-27's shape


class ProbeTests(unittest.TestCase):
    def test_a_working_sign_in_is_ok_and_signs_out(self):
        smtp, calls = fake_smtp([None])
        self.assertEqual(ck.probe("a@b", "pw", smtp=smtp), ("ok", ""))
        self.assertEqual((calls["logins"], calls["quits"]), ([("a@b", "pw")], 1))

    def test_gmail_turning_the_sign_in_down_is_refused(self):
        for exc in (REFUSED, DROPPED):
            with self.subTest(type(exc).__name__):
                smtp, calls = fake_smtp([exc])
                state, why = ck.probe("a@b", "pw", smtp=smtp)
                self.assertEqual(state, "refused")
                self.assertIn(type(exc).__name__, why)
                self.assertEqual(calls["quits"], 1)

    def test_not_reaching_gmail_says_nothing_about_the_password(self):
        smtp, calls = fake_smtp([("connect", OSError("getaddrinfo failed"))])
        self.assertEqual(ck.probe("a@b", "pw", smtp=smtp)[0], "unreachable")
        self.assertEqual(calls["logins"], [])
        smtp, _ = fake_smtp([TimeoutError("timed out")])                   # a stall inside the sign-in
        self.assertEqual(ck.probe("a@b", "pw", smtp=smtp)[0], "unreachable")

    def test_the_reason_never_carries_the_password(self):
        smtp, _ = fake_smtp([smtplib.SMTPAuthenticationError(535, b"bad credentials")])
        self.assertNotIn("s3cret-pw", ck.probe("a@b", "s3cret-pw", smtp=smtp)[1])


class CheckTests(unittest.TestCase):
    def run_(self, script, tries=2):
        smtp, calls = fake_smtp(script)
        waits = []
        out = ck.check("a@b", "pw", tries=tries, wait_s=10, smtp=smtp, sleep=waits.append)
        return out, calls, waits

    def test_ok_on_the_first_try_asks_once(self):
        out, calls, waits = self.run_([None])
        self.assertEqual((out, calls["n"], waits), (("ok", ""), 1, []))

    def test_refused_needs_every_try_refused(self):
        out, calls, waits = self.run_([DROPPED, DROPPED])
        self.assertEqual((out[0], calls["n"], waits), ("refused", 2, [10]))
        out, _, _ = self.run_([DROPPED, None])                                 # one dropped line, then fine
        self.assertEqual(out, ("ok", ""))
        out, _, _ = self.run_([DROPPED, ("connect", OSError("no route"))])    # could not confirm
        self.assertEqual(out[0], "unreachable")
        self.assertIn("no route", out[1])

    def test_main_exit_codes(self):
        real = ck.check
        cases = (([None], 0, "ok"), ([REFUSED, REFUSED], 3, "refused: "),
                 ([("connect", OSError("x"))], 4, "unreachable: "))
        for script, want, line in cases:
            smtp, _ = fake_smtp(script)
            with self.subTest(want), mock.patch.object(ck, "setting", lambda n: "s3cret-value"), \
                    mock.patch.object(ck, "check", lambda f, p: real(f, p, smtp=smtp, sleep=lambda s: None)), \
                    mock.patch("builtins.print") as out:
                self.assertEqual(ck.main(), want)
                printed = out.call_args[0][0]
                self.assertTrue(printed.startswith(line), printed)
                self.assertNotIn("s3cret-value", printed)
        with mock.patch.object(ck, "setting", lambda n: ""), mock.patch("builtins.print"):
            self.assertEqual(ck.main(), 2)

    def test_the_registry_wins_over_a_stale_process_environment(self):
        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        fake = mock.Mock()
        fake.OpenKey.return_value = Key()
        fake.QueryValueEx.return_value = ("from-registry", 1)
        with mock.patch.dict("sys.modules", {"winreg": fake}), \
                mock.patch.dict(os.environ, {"ALERT_EMAIL_PASSWORD": "stale"}):
            self.assertEqual(ck.setting("ALERT_EMAIL_PASSWORD"), "from-registry")
        fake.QueryValueEx.side_effect = FileNotFoundError()
        with mock.patch.dict("sys.modules", {"winreg": fake}), \
                mock.patch.dict(os.environ, {"ALERT_EMAIL_PASSWORD": "from-env"}):
            self.assertEqual(ck.setting("ALERT_EMAIL_PASSWORD"), "from-env")


class WiringTests(unittest.TestCase):
    """The hourly check runs both new probes, and its texts say what is true."""

    def read(self, name):
        with open(os.path.join(HERE, name), encoding="ascii") as fh:      # ASCII only: PowerShell 5.1
            return fh.read()

    def test_the_hourly_check_runs_the_email_and_token_probes(self):
        src = self.read("remote_control_check.ps1")
        for call in ("Test-AlertEmailLogin", "Get-ResearchToken", "Test-ClaudeLogin $tok",
                     "Send-AlertThrottled 'token'", "Clear-Alert 'token'", "alert_email_dead.txt"):
            self.assertIn(call, src, call)
        # the email probe comes first: it decides whether any alert below can go out
        self.assertLess(src.index("Test-AlertEmailLogin"), src.index("Test-ClaudeLogin $tok"))
        self.assertLess(src.index("Test-ClaudeLogin $tok"), src.index("$probe = Test-ClaudeLogin"))

    def test_the_shared_file_has_the_probes_and_never_logs_the_token(self):
        src = self.read("remote_control_common.ps1")
        for fn in ("function Test-AlertEmailLogin", "function Get-ResearchToken", "function Test-ClaudeLogin([string]$Token"):
            self.assertIn(fn, src, fn)
        self.assertIn("alert_email_check.py", src)
        self.assertIn("EnvironmentVariables['CLAUDE_CODE_OAUTH_TOKEN'] = $Token", src)
        for line in src.splitlines():
            if re.search(r"Write-Log|Add-LogLine \$LogPath", line):
                self.assertNotRegex(line, r"\$Token\b|\$tok\b", line)
        # 12/27 proved the old sentence wrong: the token died with the login
        self.assertNotIn("Not affected: the IMM research and the daily recap", src)


if __name__ == "__main__":
    unittest.main()
