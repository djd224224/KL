"""The IMM PowerShell scripts' log lines land while a reader holds the log.

Jack 2026-12-05: "Yes, fix the logs". Add-Content opens a log denying other
writers, so while Git Bash's `tail -F` followed one (Claude sessions watch
these logs with it) every line failed "being used by another process" and was
lost: 11/26 the daily review's run.log, 12/05 the IMM launcher's lines and
restart-imm.log's. Each script now appends through one shared-mode helper,
Add-LogLine; these cases run that helper, cut out of the real launcher, in
Windows PowerShell against temp files. Nothing here touches the live logs.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import os
import shutil
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = ("run_incentive_mm.ps1", "restart_imm.ps1", "watchdog_imm_guard.ps1",
           "run_imm_daily_review.ps1")
GIT_TAIL = r"C:\Program Files\Git\usr\bin\tail.exe"


def _text(name: str) -> str:
    with open(os.path.join(HERE, name), encoding="utf-8-sig") as f:
        return f.read()


def _helper(text: str) -> str:
    h = text.index("function Add-LogLine")
    return text[h:text.index("\n}\n", h) + 3]


class TestEveryScriptUsesTheHelper(unittest.TestCase):
    def test_one_helper_defined_before_its_first_use(self):
        copies = {}
        for name in SCRIPTS:
            text = _text(name)
            copies[name] = _helper(text)
            first_call = min(i for i in (text.find("Add-LogLine $"),
                                         text.find("Add-LogLine \""))
                             if i >= 0)
            self.assertLess(text.index("function Add-LogLine"), first_call, name)
        self.assertEqual(len(set(copies.values())), 1, "the copies drifted apart")

    def test_no_log_line_goes_through_add_content(self):
        for name in SCRIPTS:
            code = [ln for ln in _text(name).splitlines()
                    if "Add-Content" in ln and not ln.lstrip().startswith("#")]
            self.assertEqual(code, [], name)


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestAddLogLine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm-loglines-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.log = os.path.join(self.dir, "x.log")
        with open(self.log, "wb") as f:
            f.write(b"before\r\n")
        self.helper = _helper(_text("run_incentive_mm.ps1"))

    def _ps(self, body: str, *args: str) -> str:
        path = os.path.join(self.dir, "h.ps1")
        with open(path, "w", encoding="utf-8") as f:
            f.write("param([string]$Log, [string]$Line)\n"
                    "$ErrorActionPreference = 'Stop'\n" + self.helper + "\n" + body + "\n")
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", path, "-Log", self.log, *args],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p.stdout

    def _bytes(self) -> bytes:
        with open(self.log, "rb") as f:
            return f.read()

    def test_a_line_lands_while_a_reader_holds_the_log_with_write_access(self):
        out = self._ps(
            "$h = [IO.FileStream]::new($Log, [IO.FileMode]::Open, "
            "[IO.FileAccess]::ReadWrite, [IO.FileShare]'ReadWrite, Delete')\n"
            "try { Add-Content -Path $Log -Value 'via add-content' -ErrorAction Stop; 'ADD OK' }"
            " catch { 'ADD FAILED' }\n"
            "Add-LogLine $Log $Line\n"
            "$h.Dispose()\n'AFTER'", "-Line", "launcher: starting")
        # the hold reproduces the hazard: Add-Content loses the line...
        self.assertIn("ADD FAILED", out)
        # ...and the helper's lands
        self.assertEqual(self._bytes(), b"before\r\nlauncher: starting\r\n")
        self.assertIn("AFTER", out)

    @unittest.skipUnless(os.path.exists(GIT_TAIL), "needs Git Bash's tail.exe")
    def test_a_line_lands_while_git_tail_follows_the_log(self):
        tail = subprocess.Popen([GIT_TAIL, "-n", "0", "-F", self.log],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(tail.wait, 10)
        self.addCleanup(tail.kill)
        # wait (5 s at most) until tail holds the log: Add-Content then fails
        out = self._ps(
            "$held = $false\n"
            "for ($i = 0; $i -lt 50 -and -not $held; $i++) {\n"
            "    try { Add-Content -Path $Log -Value 'probe' -ErrorAction Stop;"
            " [Threading.Thread]::Sleep(100) } catch { $held = $true }\n"
            "}\n"
            "if ($held) { 'HELD' } else { 'NOT HELD' }\n"
            "Add-LogLine $Log $Line", "-Line", "handoff: bot exited")
        if "NOT HELD" in out:
            self.skipTest("tail.exe never held the log here")
        self.assertTrue(self._bytes().endswith(b"handoff: bot exited\r\n"), self._bytes())

    def test_a_log_locked_outright_costs_a_second_and_never_throws(self):
        t0 = time.time()
        out = self._ps(
            "$h = [IO.FileStream]::new($Log, [IO.FileMode]::Open, "
            "[IO.FileAccess]::ReadWrite, [IO.FileShare]::None)\n"
            "Add-LogLine $Log $Line\n"
            "$h.Dispose()\n'AFTER'", "-Line", "lost")
        self.assertIn("AFTER", out)               # the script went on
        self.assertEqual(self._bytes(), b"before\r\n")
        self.assertLess(time.time() - t0, 30)

    def test_utf8_crlf_and_no_bom_even_for_a_new_log(self):
        os.remove(self.log)
        self._ps("Add-LogLine $Log $Line\nAdd-LogLine $Log 'two'", "-Line", "caf\u00e9 ok")
        self.assertEqual(self._bytes(), "caf\u00e9 ok\r\ntwo\r\n".encode("utf-8"))

    def test_each_scripts_own_log_function_writes_through_it(self):
        # the wrappers as each script has them, its $LogPath pointed here
        stamp = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}Z? "
        for name, func in (("restart_imm.ps1", "Write-RLog"),
                           ("watchdog_imm_guard.ps1", "Write-WdLog"),
                           ("run_imm_daily_review.ps1", "Log")):
            with self.subTest(name):
                text = _text(name)
                f = text.index(f"function {func}(")
                wrapper = text[f:text.index("\n}\n", f) + 3]
                with open(self.log, "wb") as fh:
                    fh.write(b"before\r\n")
                self._ps(f"$LogPath = $Log\n{wrapper}\n{func} $Line", "-Line", f"from {func}")
                lines = self._bytes().decode("utf-8").split("\r\n")
                self.assertEqual(lines[0], "before")
                self.assertRegex(lines[1], f"^{stamp}from {func}$")
                self.assertEqual(lines[2:], [""])


if __name__ == "__main__":
    unittest.main()
