"""Every KL PowerShell log line lands, whoever else holds the log.

Jack 2026-12-05: "Yes, fix the logs", then "fix the other 29 scripts' logs
too". Add-Content's open is refused while Git Bash's `tail -F` follows a log
(Claude sessions watch logs with it), so the line failed "being used by
another process" and was lost: 11/26 the daily review's run.log, 12/05 the IMM
launcher's lines and restart-imm.log's. Every tracked script now appends
through one helper, Add-LogLine, opened for append only and sharing read,
write and delete. These cases run that helper, cut out of the real scripts, in
Windows PowerShell (and pwsh 7 when installed) against temp files, and fail if
any tracked script writes with Add-Content again. Nothing here touches the
live logs.

Measured 12/05 against Git's real tail.exe -F: Add-Content and Set-Content
fail; Out-File -Append, *>>, Tee-Object -Append and cmd's >> write fine, so
those stay. Eight writers x 300 lines on one log: the first Add-LogLine
(FileAccess.Write) kept 1,701 lines (17 corrupt), Add-Content with retries
405, append-only rights all 2,400.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CANON = "run_incentive_mm.ps1"          # the copy the others must match
BLOCK_START = "# LOG LINES A READER CANNOT BLOCK"
# the scripts converted 12/05; a script may join, none may drop the helper
CONVERTED = {
    "run_incentive_mm.ps1", "restart_imm.ps1", "watchdog_imm_guard.ps1",
    "run_imm_daily_review.ps1", "crypto_launcher_guard.ps1", "pvd_watch_keepalive.ps1",
    "remote_control_common.ps1", "run_combo_dash.ps1", "run_combo_rfq_logger.ps1",
    "run_cpi_pilot_report.ps1", "run_crypto_annual_mm.ps1", "run_crypto_touch_mm.ps1",
    "run_crypto_touch_mm_weekly.ps1", "run_crypto_updown_mm.ps1", "run_dashboards.ps1",
    "run_fast_cancel_report.ps1", "run_follow_probe.ps1", "run_gas_bot.ps1",
    "run_high_temp_digest.ps1", "run_imm_log_retention.ps1", "run_kalshi_daily_recap.ps1",
    "run_low_temp.ps1", "run_mlb_nights_report.ps1", "run_nfl_snipe.ps1",
    "run_q15_collector.ps1", "run_risk_dry_report.ps1", "run_side_lean_report.ps1",
    "run_temp_mm.ps1", "run_temp_shadow_collector.ps1", "run_trumpb_test_report.ps1",
    "run_weather_pnl_email.ps1", "run_yt_rescore.ps1", "sync_kl_main.ps1",
    "imm_planned_reboot.ps1",     # joined 12/15 (fc91f3a wrote its reboot.log with Add-Content)
    "run_kxhigh_rain_size_readout.ps1",     # joined 12/23
    "run_polymarket_imm.ps1",     # joined 2027-01-01 (ae11ea0 wrote its log with Add-Content)
}
GIT_TAIL = r"C:\Program Files\Git\usr\bin\tail.exe"
PWSH = shutil.which("pwsh")


def _text(name: str) -> str:
    with open(os.path.join(HERE, name), encoding="utf-8-sig") as f:
        return f.read()


def _tracked_scripts() -> list:
    try:
        out = subprocess.run(["git", "ls-files", "*.ps1", "*.psm1"], cwd=HERE,
                             capture_output=True, text=True, timeout=30)
        names = [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]
        if out.returncode == 0 and names:
            return names
    except OSError:
        pass
    return [os.path.basename(p) for p in glob.glob(os.path.join(HERE, "*.ps1"))]


def _helper(text: str) -> str:
    h = text.index("function Add-LogLine")
    return text[h:text.index("\n}\n", h) + 3]


def _block(text: str) -> str:
    """The helper with the comment above it."""
    s = text.index(BLOCK_START)
    return text[s:text.index("\n}\n", s) + 3]


def _function(text: str, name: str) -> str:
    f = text.index(f"function {name}(")
    first = text[f:text.index("\n", f)]
    if first.rstrip().endswith("}"):          # a one-line function
        return first + "\n"
    return text[f:text.index("\n}\n", f) + 3]


class TestEveryScriptUsesTheHelper(unittest.TestCase):
    def test_no_tracked_script_writes_through_add_content(self):
        hits = []
        for name in _tracked_scripts():
            for n, ln in enumerate(_text(name).splitlines(), 1):
                if "Add-Content" in ln and not ln.lstrip().startswith("#"):
                    hits.append(f"{name}:{n}: {ln.strip()}")
        self.assertEqual(hits, [], "use Add-LogLine: Add-Content loses lines while a reader tails the log")

    def test_one_helper_everywhere_and_defined_before_use(self):
        canon = _block(_text(CANON))
        self.assertTrue(canon.isascii(), "Windows PowerShell 5.1 reads a BOM-less script as ANSI")
        defining = set()
        for name in _tracked_scripts():
            text = _text(name)
            if "Add-LogLine" not in text:
                continue
            self.assertIn("function Add-LogLine", text, f"{name} calls Add-LogLine without its own copy")
            defining.add(os.path.basename(name))
            self.assertEqual(_block(text), canon, f"{name}: its copy drifted from {CANON}'s")
            self.assertEqual(text.count("function Add-LogLine"), 1, name)
            uses = [m.start() for m in re.finditer(r"Add-LogLine [$(\"']", text)]
            self.assertLess(text.index("function Add-LogLine"), min(uses), name)
        self.assertEqual(CONVERTED - defining, set(), "a converted script lost its helper")


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestAddLogLine(unittest.TestCase):
    exe = "powershell"

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm-loglines-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.log = os.path.join(self.dir, "x.log")
        with open(self.log, "wb") as f:
            f.write(b"before\r\n")
        self.helper = _helper(_text(CANON))

    def _ps(self, body: str, *args: str, cwd=None) -> str:
        path = os.path.join(self.dir, "h.ps1")
        with open(path, "w", encoding="utf-8") as f:
            f.write("param([string]$Log, [string]$Line)\n"
                    "$ErrorActionPreference = 'Stop'\n" + self.helper + "\n" + body + "\n")
        p = subprocess.run([self.exe, "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", path, "-Log", self.log, *args],
                           capture_output=True, text=True, timeout=120, cwd=cwd or self.dir)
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
        self.assertIn("AFTER", out)
        if self.exe != "powershell":
            # pwsh 7's Add-Content shares write access: no hazard there, but
            # the helper must still land
            self.assertTrue(self._bytes().endswith(b"\r\nlauncher: starting\r\n"), self._bytes())
            return
        # Windows PowerShell 5.1, which every task runs: the hold reproduces
        # the hazard, Add-Content loses the line...
        self.assertIn("ADD FAILED", out)
        # ...and the helper's lands
        self.assertEqual(self._bytes(), b"before\r\nlauncher: starting\r\n")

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

    def test_a_relative_path_lands_where_the_script_set_its_location(self):
        # Set-Location moves PowerShell's location, not the process directory
        # .NET resolves against; Add-Content went by the former, and so must this
        elsewhere = tempfile.mkdtemp(prefix="imm-loglines-cwd-")
        self.addCleanup(shutil.rmtree, elsewhere, True)
        self._ps("Set-Location (Split-Path $Log)\nAdd-LogLine 'rel.log' $Line",
                 "-Line", "relative", cwd=elsewhere)
        with open(os.path.join(self.dir, "rel.log"), "rb") as f:
            self.assertEqual(f.read(), b"relative\r\n")
        self.assertFalse(os.path.exists(os.path.join(elsewhere, "rel.log")))

    def test_native_output_piped_through_it_keeps_every_line_and_the_exit_code(self):
        # run_dashboards.ps1's Run-Step reads $LASTEXITCODE after this pipe
        out = self._ps(
            "$ErrorActionPreference = 'Continue'   # as the scripts run: 5.1 throws on stderr under Stop\n"
            "$py = $args[0]\n"
            "& $py -c \"import sys; print('out line'); sys.stdout.flush(); "
            "print('err line', file=sys.stderr); sys.exit(3)\" 2>&1 | "
            "ForEach-Object { Add-LogLine $Log \"$_\" }\n"
            "\"EXIT $LASTEXITCODE\"", "-Line", "unused", sys.executable)
        self.assertIn("EXIT 3", out)
        lines = self._bytes().decode("utf-8").split("\r\n")
        self.assertEqual(lines[0], "before")
        self.assertEqual(sorted(lines[1:3]), ["err line", "out line"])
        self.assertEqual(lines[3:], [""])

    def test_writers_sharing_a_log_never_overwrite_each_other(self):
        # a crypto fleet's launchers share one launcher-guard.log
        writers, per = 6, 150
        go = os.path.join(self.dir, "go")
        path = os.path.join(self.dir, "w.ps1")
        with open(path, "w", encoding="utf-8") as f:
            f.write("param([string]$Log, [string]$Go, [int]$Id, [int]$N)\n" + self.helper +
                    "\nwhile (-not (Test-Path $Go)) { Start-Sleep -Milliseconds 5 }\n"
                    "for ($i = 0; $i -lt $N; $i++) { Add-LogLine $Log (\"w$Id-$i \" + ('x' * 80)) }\n")
        procs = [subprocess.Popen([self.exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                   path, "-Log", self.log, "-Go", go, "-Id", str(w), "-N", str(per)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                 for w in range(writers)]
        time.sleep(3)                              # let every writer start
        open(go, "w").close()
        for p in procs:
            self.assertEqual(p.wait(timeout=180), 0)
        lines = self._bytes().decode("utf-8").split("\r\n")
        self.assertEqual(lines[0], "before")
        body = lines[1:-1]
        self.assertEqual(lines[-1], "")
        want = {f"w{w}-{i} " + "x" * 80 for w in range(writers) for i in range(per)}
        self.assertEqual(len(body), writers * per)
        self.assertEqual(set(body), want)

    def test_each_scripts_own_log_function_writes_through_it(self):
        # the wrappers as each script has them, their log variable pointed here
        stamp_z = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}Z"
        stamp = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
        cases = (
            ("restart_imm.ps1", "Write-RLog", rf"^{stamp_z} from Write-RLog$"),
            ("watchdog_imm_guard.ps1", "Write-WdLog", rf"^{stamp}Z? from Write-WdLog$"),
            ("run_imm_daily_review.ps1", "Log", rf"^{stamp}Z? from Log$"),
            ("run_dashboards.ps1", "Log-Line", rf"^{stamp} from Log-Line$"),
            ("remote_control_common.ps1", "Write-Log", rf"^{stamp_z} from Write-Log$"),
            ("run_mlb_nights_report.ps1", "Log", rf"^{stamp} launcher: from Log$"),
            ("run_cpi_pilot_report.ps1", "Log", rf"^{stamp} from Log$"),
            ("crypto_launcher_guard.ps1", "Write-GuardLog",
             rf"^{stamp_z} BTC-MAX launcher pid \d+: from Write-GuardLog$"),
            ("pvd_watch_keepalive.ps1", "Say", r"^from Say$"),
        )
        for name, func, want in cases:
            with self.subTest(f"{name} {func}"):
                wrapper = _function(_text(name), func)
                with open(self.log, "wb") as fh:
                    fh.write(b"before\r\n")
                out = self._ps("$LogPath = $Log; $TaskLog = $Log; $LogFile = $Log\n"
                               "$script:GuardLog = $Log; $script:GuardKey = 'BTC-MAX'\n"
                               f"{wrapper}\n$null = {func} $Line\n'DONE'", "-Line", f"from {func}")
                self.assertIn("DONE", out)
                lines = self._bytes().decode("utf-8").split("\r\n")
                self.assertEqual(lines[0], "before")
                self.assertRegex(lines[1], want)
                self.assertEqual(lines[2:], [""])


@unittest.skipUnless(PWSH, "needs pwsh 7")
class TestAddLogLineUnderPwsh(TestAddLogLine):
    """The same cases through the helper's pwsh 7 branch (Claude's PowerShell
    tool runs pwsh, so a script run by hand there must log the same)."""
    exe = PWSH


if __name__ == "__main__":
    unittest.main()
