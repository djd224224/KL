"""run_incentive_mm.ps1 relaunches a planned restart in 2s, anything else in 30s.

RESTART GAP (Jack 2026-12-05: "Yes, build both"): a planned restart hands its
book over (restart_handoff.json) and exits 0; the book then rests unwatched
until the relaunch adopts it, and the launcher's flat 30s sleep was half of
that gap. Each case cuts the relaunch-wait block out of the real launcher and
runs it in PowerShell against a temp repo dir, with Start-Sleep replaced by a
recorder. Nothing here touches the live bot or its run-logs.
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
LAUNCHER = os.path.join(HERE, "run_incentive_mm.ps1")
START = "    $wait = 30"
END = "    Start-Sleep -Seconds $wait"


def _block() -> str:
    """The launcher's log helper (Add-LogLine) and its relaunch-wait block."""
    with open(LAUNCHER, encoding="utf-8-sig") as f:
        text = f.read()
    h = text.index("function Add-LogLine")
    helper = text[h:text.index("\n}\n", h) + 3]
    i = text.index(START)
    j = text.index(END, i) + len(END)
    return helper + text[i:j]


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestRelaunchWait(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm-relaunch-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        os.makedirs(os.path.join(self.dir, "run-logs", "incentive-mm"))
        self.handoff = os.path.join(self.dir, "run-logs", "incentive-mm",
                                    "restart_handoff.json")
        self.log = os.path.join(self.dir, "launcher.log")
        self.harness = os.path.join(self.dir, "harness.ps1")
        with open(self.harness, "w", encoding="utf-8") as f:
            f.write("param([string]$Repo, [string]$log, [int]$code, [string]$LogDir)\n"
                    "function Start-Sleep { param([int]$Seconds) "
                    "Write-Output \"SLEPT $Seconds\" }\n" + _block() + "\n")

    def _wait(self, code: int, log_dir: str = None) -> int:
        # the launcher's $LogDir: the bot's own folder (A's unless a mirror's is given)
        log_dir = log_dir or os.path.join(self.dir, "run-logs", "incentive-mm")
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             self.harness, "-Repo", self.dir, "-log", self.log, "-code", str(code),
             "-LogDir", log_dir],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        slept = [ln for ln in p.stdout.splitlines() if ln.startswith("SLEPT ")]
        self.assertEqual(len(slept), 1, p.stdout + p.stderr)
        with open(self.log, encoding="utf-8") as f:
            self.assertIn("restarting in", f.read())
        return int(slept[0].split()[1])

    def _write_handoff(self, age_s: float = 0.0):
        with open(self.handoff, "w", encoding="utf-8") as f:
            f.write("{}")
        if age_s:
            t = time.time() - age_s
            os.utime(self.handoff, (t, t))

    def test_a_clean_exit_with_a_fresh_handoff_relaunches_in_2s(self):
        self._write_handoff()
        self.assertEqual(self._wait(0), 2)

    def test_a_clean_exit_without_a_handoff_keeps_30s(self):
        self.assertEqual(self._wait(0), 30)

    def test_a_crash_keeps_30s_even_with_a_handoff(self):
        self._write_handoff()
        self.assertEqual(self._wait(1), 30)
        self.assertEqual(self._wait(86), 30)      # the hang watchdog's exit

    def test_a_stale_handoff_keeps_30s(self):
        self._write_handoff(age_s=300)
        self.assertEqual(self._wait(0), 30)

    def test_each_bot_relaunches_on_its_own_handoff_only(self):
        # THE MIRROR (Jack 2026-12-05): each bot's launcher reads the handoff in
        # its own folder, so A's fresh handoff never cuts B's wait, nor B's A's
        b_dir = os.path.join(self.dir, "run-logs", "incentive-mm-b")
        os.makedirs(b_dir)
        self._write_handoff()                                   # A's
        self.assertEqual(self._wait(0, b_dir), 30)
        with open(os.path.join(b_dir, "restart_handoff.json"), "w", encoding="utf-8") as f:
            f.write("{}")
        self.assertEqual(self._wait(0, b_dir), 2)
        os.remove(self.handoff)
        self.assertEqual(self._wait(0), 30)                     # A's folder has none now


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestRefusedStart(unittest.TestCase):
    """ONE LIVE BOT PER INSTANCE (2026-12-17): code 88 is a start refused
    because another live bot holds the instance's lock (imm_single_instance).
    The launcher retries in 60s, and after 3 refusals in a row it exits -- a
    second chain; the bot holding the lock has a launcher of its own."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="imm-refused-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.log_dir = os.path.join(self.dir, "run-logs", "incentive-mm")
        os.makedirs(self.log_dir)
        self.log = os.path.join(self.dir, "launcher.log")
        self.harness = os.path.join(self.dir, "harness.ps1")
        with open(self.harness, "w", encoding="utf-8") as f:
            f.write("param([string]$Repo, [string]$log, [int]$code, [string]$LogDir, "
                    "[int]$Refused = 0)\n"
                    "function Start-Sleep { param([int]$Seconds) "
                    "Write-Output \"SLEPT $Seconds\" }\n" + _block() + "\n"
                    "Write-Output \"REFUSED $Refused\"\n")

    def _run(self, code: int, refused: int):
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             self.harness, "-Repo", self.dir, "-log", self.log, "-code", str(code),
             "-LogDir", self.log_dir, "-Refused", str(refused)],
            capture_output=True, text=True, timeout=60)
        slept = [int(ln.split()[1]) for ln in p.stdout.splitlines() if ln.startswith("SLEPT ")]
        count = [int(ln.split()[1]) for ln in p.stdout.splitlines() if ln.startswith("REFUSED ")]
        with open(self.log, encoding="utf-8") as f:
            text = f.read()
        return p.returncode, slept, count, text

    def test_a_refusal_retries_in_60s_and_counts(self):
        rc, slept, count, text = self._run(88, 0)
        self.assertEqual((rc, slept, count), (0, [60], [1]))
        self.assertIn("bot exited (code 88); restarting in 60s", text)

    def test_the_third_refusal_in_a_row_ends_the_launcher(self):
        rc, slept, count, text = self._run(88, 2)
        self.assertEqual((rc, slept, count), (88, [], []))
        self.assertIn("bot refused 3 times in a row", text)
        self.assertIn("this launcher exits", text)

    def test_any_other_exit_resets_the_count(self):
        rc, slept, count, _ = self._run(1, 2)
        self.assertEqual((rc, slept, count), (0, [30], [0]))


if __name__ == "__main__":
    unittest.main()
