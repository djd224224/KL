"""THE PLANNED REBOOT's tests (2026-12-15). The scripts are the only way this reaches the box,
and the one that matters restarts a live trading machine -- so pin every guard that must abort
rather than reboot, by reading the scripts. The handover itself (TestTheHandover, 2026-12-21) runs
the script's own functions against test_restart_imm's simulated processes, task, sleeps and
shutdown: nothing here touches the live bot or the box."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()  # before any KL import: never the live run-logs

from test_restart_imm import HARNESS  # noqa: E402

REBOOT = "imm_planned_reboot.ps1"
REGISTER = "register_imm_planned_reboot.ps1"


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as fh:
        return fh.read()


class TestRebootGuards(unittest.TestCase):
    def setUp(self):
        self.s = read(REBOOT)

    def test_the_boot_trigger_guard_is_first_and_aborts(self):
        """The guard that matters: without it the box comes back with nothing trading, and the
        handed-over orders rest unmanaged to their TTL."""
        self.assertIn("MSFT_TaskBootTrigger", self.s)
        self.assertIn("NO boot trigger", self.s)
        # it must abort, not warn
        i = self.s.index("NO boot trigger")
        self.assertIn("Abort", self.s[max(0, i - 400):i + 400])
        # ...and S4U, or a boot trigger cannot fire at all
        self.assertIn("not S4U", self.s)

    def test_it_requires_a_proven_s4u_probe(self):
        self.assertIn("boot-probe\\last.json", self.s.replace("/", "\\"))
        self.assertIn("session_id -ne 0", self.s)
        self.assertIn("-not $row.ok", self.s)
        self.assertIn("MaxProbeAgeHours", self.s)

    def test_the_window_wraps_midnight(self):
        """19:00-00:00 crosses midnight; a naive compare would never be 'in window'."""
        self.assertIn('$WindowStart = "19:00"', self.s)
        self.assertIn('$WindowEnd = "00:00"', self.s)
        self.assertIn("$weM += 24 * 60", self.s)
        self.assertIn("SkipWindow", self.s)          # an override exists, and is logged loudly

    def test_it_refuses_while_halted_or_with_no_bot(self):
        self.assertIn("'HALT', 'UNWIND_ONLY'", self.s)
        self.assertIn("no incentive_mm.py running", self.s)

    def test_it_will_not_reboot_without_a_handoff(self):
        """A reboot with no handoff has the exit CANCEL the book -- the whole point is lost."""
        self.assertIn("Invoke-BotHandoff", self.s)
        self.assertIn("did not hand over and exit", self.s)
        self.assertIn("restart_handoff.json", self.s)
        self.assertIn("no restart_handoff.json", self.s)
        # the shutdown is the last thing, after the handoff checks (TestTheHandover runs them)
        self.assertLess(self.s.index("no restart_handoff.json"), self.s.index("\n    Invoke-BoxRestart\n"))
        self.assertEqual(self.s.count("shutdown.exe"), 1)

    def test_it_checks_the_book_can_still_be_adopted(self):
        """The relaunch has to start inside IMM_RESTART_HANDOFF_MAX_AGE_SECS (1200 s) or the
        new process cancels everything and rebuilds."""
        self.assertIn("IMM_RESTART_HANDOFF_MAX_AGE_SECS", self.s)
        self.assertIn("BootBudgetSecs", self.s)
        self.assertIn("past the $maxAge s adoption", self.s)
        self.assertIn("1200", self.s)

    def test_a_dry_run_touches_nothing(self):
        """The -DryRun exit has to come BEFORE anything that touches the bot or the box."""
        main = self.s[self.s.index("# ---- guard 1"):]          # what a run does, past the functions
        dry = main.index("if ($DryRun) {")
        self.assertLess(dry, main.index("exit 0", dry))
        self.assertLess(main.index("exit 0", dry), main.index("\nInvoke-HandoverAndReboot"))
        for touch in ("Invoke-BotHandoff", "Stop-SupervisorChain", "Stop-ScheduledTask", "Set-RestartHold",
                      "Start-ScheduledTask", "Invoke-BoxRestart", "shutdown.exe"):
            self.assertNotIn(touch, main)                        # only that one call reaches them

    def test_it_reuses_restart_imm_rather_than_reimplementing(self):
        """restart_imm.ps1 -LibraryOnly dot-sources its functions without touching the bot."""
        self.assertIn("restart_imm.ps1\") -LibraryOnly", self.s)
        self.assertIn("Stop-SupervisorChain", self.s)

    def test_a_guards_abort_leaves_the_bot_alone(self):
        """(What an abort after the launcher's stop does: TestTheHandover.)"""
        self.assertIn("the bot is untouched; nothing was restarted", self.s)
        self.assertIn("if ($script:LauncherStopped) { Restore-Bot }", self.s)

    def test_the_boot_delay_is_read_before_the_shared_script_replaces_the_task(self):
        """Found 12/21: restart_imm.ps1's own $Task switch replaced the task object, so the
        budget always used the 180 s default."""
        main = self.s[self.s.index("# ---- guard 1"):]
        self.assertLess(main.index("$bt.Delay"), main.index(". Import-RestartLibrary"))
        self.assertNotIn("$task.", main[main.index(". Import-RestartLibrary"):])

    def test_the_handoff_is_given_the_bots_it_found(self):
        """12/16 00:20Z (19:20 ET): the live run found pid 35788, called Invoke-BotHandoff with
        no pids, which logged "no bot pid to ask" and returned at once: ABORT in the same
        second, no reboot."""
        self.assertIn("Invoke-BotHandoff -Pids $bots", self.s)
        self.assertIsNone(re.search(r"Invoke-BotHandoff[ \t]*\r?$", self.s, re.M))

    def test_a_bot_it_cannot_see_is_named_not_called_absent(self):
        """From a normal shell the S4U bot reads as no bot at all (restart_imm.ps1's
        Get-UnseenBotWhy, 2026-12-16)."""
        self.assertLess(self.s.index("Get-UnseenBotWhy"), self.s.index("no incentive_mm.py running"))

    def test_its_stamps_are_utc(self):
        self.assertNotIn("Get-Date -Format u", self.s)
        self.assertIn("(Get-Date).ToUniversalTime().ToString('u')", self.s)

    def test_its_log_stays_its_own_after_the_dot_source(self):
        dot = self.s.index('restart_imm.ps1") -LibraryOnly')
        self.assertGreater(self.s.index('$LogPath = Join-Path $LogDir "reboot.log"', dot), dot)
        self.assertLess(self.s.index('$LogPath = Join-Path $LogDir "reboot.log"', dot),
                        self.s.index("Get-BotProcs", dot))

    def test_it_logs_every_run(self):
        self.assertIn("planned-reboot", self.s)
        self.assertIn("reboot.log", self.s)


# test_restart_imm's simulation up to its own scenarios, then this script's
SIM = HARNESS[:HARNESS.index("switch ($Scenario) {")] + r'''
$ShutdownWaitSecs = 1
$global:LauncherStarts = (P 201 'python.exe' 3)   # what a launcher still up relaunches after an exit
$global:LosesBook = $false                        # the bot exits without a handoff file
$global:BoxGoesDown = $true
$BaseSleep = ${function:Start-Sleep}
$HandoffFile = Join-Path $Dir 'restart_handoff.json'
function Start-Sleep {
    param([int]$Seconds)
    $up = @(Get-SimBots).Count
    & $BaseSleep -Seconds $Seconds
    if ($up -gt 0 -and @(Get-SimBots).Count -eq 0) {
        if ($global:LosesBook) { Remove-Item $HandoffFile }
        if ($global:LauncherStarts -and @($global:Procs | Where-Object { $_.Rank -eq 0 }).Count -gt 0) {
            [void]$global:Procs.Add($global:LauncherStarts)
            Remove-Item $HandoffFile          # it adopts the book
            Ev "relaunch $($global:LauncherStarts.ProcessId)"
        }
    }
}
function Get-SimBots { @($global:Procs | Where-Object { $_.Rank -eq 3 }) }
function Invoke-BoxRestart {
    Note-Hold 'box'
    Ev "box-restart, bots up $(@(Get-SimBots).Count), handoff file $(Test-Path $HandoffFile)"
    if ($global:BoxGoesDown) { exit 0 }
}
[void]$global:Procs.Add((P 100 'powershell.exe' 0))
[void]$global:Procs.Add((P 110 'cmd.exe' 1))
[void]$global:Procs.Add((P 300 'wscript.exe' 2))
[void]$global:Procs.Add((P 200 'python.exe' 3))
switch ($Scenario) {
    'launcher_survives' { $global:Unkillable = @(100) }
    'reads_fail' { $global:ChainFailsAlways = $true }
    'stuck_bot' { $global:HandsOver = $false; $HandoffWaitSecs = 1 }
    'loses_the_book' { $global:LosesBook = $true }
    'late_bot' { $global:StopSpawns = (P 400 'python.exe' 3) }
    'box_stays_up' { $global:BoxGoesDown = $false }
    'just_exited' {
        $global:Procs.RemoveAt(3)
        Set-Content -Path $HandoffFile -Value '{}'
    }
    'bot_gone' { $global:Procs.RemoveAt(3) }
}
Invoke-HandoverAndReboot
'''


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestTheHandover(unittest.TestCase):
    """THE LAUNCHER GOES FIRST (Jack 2026-12-21: "Fix the reboot script"). The first live reboot
    asked the bot to hand over with its launcher up: the relaunch took the handoff file, and the
    bot that came back after the boot cancelled 2,214 orders."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="planned_reboot_test_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.harness = os.path.join(self.dir, "harness.ps1")
        with open(self.harness, "w", encoding="utf-8") as f:
            f.write(SIM)

    def read(self, name):
        p = os.path.join(self.dir, name)
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8-sig") as f:
            return f.read()

    def run_case(self, scenario):
        p = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", self.harness,
             "-Script", os.path.join(HERE, REBOOT), "-Dir", self.dir, "-Scenario", scenario],
            capture_output=True, text=True, timeout=120)
        self.ev = self.read("events.txt").splitlines()
        self.log = self.read("restart-imm.log")
        self.holds = self.read("holds.txt").splitlines()
        self.held_after = os.path.exists(os.path.join(self.dir, "restart_in_progress.json"))
        self.assertTrue(self.ev or self.log, p.stdout + p.stderr)
        return p.returncode

    def assert_no_reboot(self):
        self.assertFalse([e for e in self.ev if e.startswith("box-restart")], self.ev)
        self.assertFalse(self.held_after)           # the watchdog is back on duty
        self.assertIn("ABORT: ", self.log)

    def test_the_launcher_is_stopped_before_the_bot_is_asked(self):
        self.assertEqual(self.run_case("ok"), 0)
        self.assertEqual(self.ev, ["kill 100", "kill 110", "kill 300", "handover 200", "stop-task",
                                   "box-restart, bots up 0, handoff file True"])
        self.assertNotIn("ABORT", self.log)

    def test_the_task_is_held_from_the_first_kill_until_the_box_goes_down(self):
        self.run_case("ok")
        self.assertEqual([h.split()[0] for h in self.holds], ["kill"] * 3 + ["stop-task", "box"])
        pids = {h.split()[1] for h in self.holds}
        self.assertEqual(len(pids), 1)
        self.assertTrue(pids.pop().isdigit())       # one holder all along, never "none"
        self.assertTrue(self.held_after)

    def test_a_launcher_it_cannot_stop_ends_it_with_the_bot_untouched(self):
        self.assertEqual(self.run_case("launcher_survives"), 2)
        self.assertEqual(set(self.ev), {"kill 100"})
        self.assert_no_reboot()
        self.assertIn("ELEVATED", self.log)
        self.assertIn("the bot is untouched", self.log)

    def test_reads_that_fail_ask_nothing_and_start_nothing(self):
        self.assertEqual(self.run_case("reads_fail"), 2)
        self.assertEqual(self.ev, [])
        self.assert_no_reboot()
        self.assertIn("was NOT started here", self.log)

    def test_a_bot_that_never_hands_over_is_left_trading(self):
        self.assertEqual(self.run_case("stuck_bot"), 2)
        self.assertNotIn("kill 200", self.ev)
        self.assertNotIn("start-task", self.ev)     # never a second bot beside it
        self.assert_no_reboot()
        self.assertIn("(pid 200) is still up and trades on WITHOUT its launcher", self.log)

    def test_an_exit_without_a_handoff_starts_the_bot_again(self):
        self.assertEqual(self.run_case("loses_the_book"), 2)
        self.assertEqual(self.ev[-1], "start-task")
        self.assert_no_reboot()
        self.assertIn("no restart_handoff.json", self.log)

    def test_another_bot_found_before_the_restart_stops_it(self):
        self.assertEqual(self.run_case("late_bot"), 2)
        self.assertNotIn("start-task", self.ev)
        self.assertNotIn("kill 400", self.ev)
        self.assert_no_reboot()
        self.assertIn("another bot (pid 400)", self.log)

    def test_a_box_that_stays_up_gets_its_bot_back(self):
        self.assertEqual(self.run_case("box_stays_up"), 2)
        self.assertEqual(self.ev[-2:], ["stop-task", "start-task"])
        self.assertIn("box-restart, bots up 0, handoff file True", self.ev)
        self.assertFalse(self.held_after)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "restart_handoff.json")))   # adopted
        self.assertIn("the box is still up", self.log)

    def test_a_bot_that_had_just_exited_still_reboots_on_its_handoff(self):
        self.assertEqual(self.run_case("just_exited"), 0)
        self.assertEqual(self.ev[-1], "box-restart, bots up 0, handoff file True")
        self.assertNotIn("relaunch 201", self.ev)

    def test_no_bot_and_no_handoff_starts_the_bot_again(self):
        self.assertEqual(self.run_case("bot_gone"), 2)
        self.assertEqual(self.ev[-1], "start-task")
        self.assert_no_reboot()

    def test_the_shared_script_no_longer_replaces_this_ones_settings(self):
        cmd = (f". '{os.path.join(HERE, REBOOT)}' -LibraryOnly -HandoffWaitSecs 77; "
               "\"$HandoffWaitSecs|$LogPath|$([bool](Get-Command Set-RestartHold))\"")
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
                             capture_output=True, text=True, timeout=120).stdout.strip().splitlines()[-1]
        wait, log, lib = out.split("|")
        self.assertEqual((wait, os.path.basename(log), lib), ("77", "reboot.log", "True"))


class TestRegistrar(unittest.TestCase):
    def setUp(self):
        self.s = read(REGISTER)

    def test_it_is_one_off_not_recurring(self):
        self.assertIn("New-ScheduledTaskTrigger -Once", self.s)
        self.assertNotIn("-Daily", self.s)
        self.assertNotIn("RepetitionInterval", self.s)

    def test_it_refuses_a_time_outside_the_window(self):
        self.assertIn("is outside $WindowStart-$WindowEnd", self.s)

    def test_it_runs_as_s4u_with_the_shutdown_privilege(self):
        self.assertIn("-LogonType S4U", self.s)
        self.assertIn("-RunLevel Highest", self.s)

    def test_it_refuses_unelevated_and_leaves_evidence(self):
        self.assertIn("IsInRole", self.s)
        self.assertIn("Start-Transcript", self.s)
        self.assertIn("-NoExit -ExecutionPolicy Bypass -File", self.s)
        bare = [n for n, L in enumerate(self.s.splitlines(), 1)
                if L.strip().startswith("exit ") and "$code" not in L]
        self.assertEqual(bare, [])

    def test_it_can_schedule_a_guard_check_that_never_reboots(self):
        self.assertIn("DryRunTask", self.s)
        self.assertIn("-DryRun", self.s)

    def test_it_says_how_to_call_it_off(self):
        self.assertIn("Unregister-ScheduledTask", self.s)

    def test_the_default_time_is_inside_the_window(self):
        at = re.search(r'\$At = "(\d\d:\d\d)"', self.s).group(1)
        h, m = (int(x) for x in at.split(":"))
        self.assertTrue(19 <= h < 24, f"-At default {at} is outside 19:00-00:00")
        # ...and clear of the :25-:54 landing-batch window, so it cannot collide with a deploy
        self.assertTrue(m < 25 or m > 54, f"-At default {at} lands in the kl_ship batch window")


if __name__ == "__main__":
    unittest.main()
