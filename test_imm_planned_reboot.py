"""THE PLANNED REBOOT's tests (2026-12-15). The scripts are the only way this reaches the box,
and the one that matters restarts a live trading machine -- so pin every guard that must abort
rather than reboot, by reading the scripts. Nothing here runs them."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_test_sandbox  # noqa: E402
imm_test_sandbox.install()  # before any KL import: never the live run-logs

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
        # the shutdown is the last thing, after the handoff checks
        self.assertLess(self.s.index("no restart_handoff.json"), self.s.index("shutdown.exe"))

    def test_it_checks_the_book_can_still_be_adopted(self):
        """The relaunch has to start inside IMM_RESTART_HANDOFF_MAX_AGE_SECS (1200 s) or the
        new process cancels everything and rebuilds."""
        self.assertIn("IMM_RESTART_HANDOFF_MAX_AGE_SECS", self.s)
        self.assertIn("BootBudgetSecs", self.s)
        self.assertIn("past the $maxAge s adoption", self.s)
        self.assertIn("1200", self.s)

    def test_a_dry_run_touches_nothing(self):
        """The -DryRun exit has to come BEFORE anything that touches the bot or the box."""
        self.assertIn("$DryRun", self.s)
        self.assertLess(self.s.index("if ($DryRun) {"), self.s.index("Invoke-BotHandoff"))
        self.assertLess(self.s.index("if ($DryRun) {"), self.s.index("shutdown.exe"))

    def test_it_reuses_restart_imm_rather_than_reimplementing(self):
        """restart_imm.ps1 -LibraryOnly dot-sources its functions without touching the bot."""
        self.assertIn("restart_imm.ps1\") -LibraryOnly", self.s)
        self.assertIn("Stop-SupervisorChain", self.s)

    def test_every_abort_leaves_the_bot_alone(self):
        self.assertIn("the bot is untouched; nothing was restarted", self.s)
        # no abort path may sit after the handoff has been asked for
        self.assertLess(self.s.index("function Abort"), self.s.index("Invoke-BotHandoff"))

    def test_the_handoff_is_given_the_bots_it_found(self):
        """12/16 00:20Z (19:20 ET): the live run found pid 35788, called Invoke-BotHandoff with
        no pids, which logged "no bot pid to ask" and returned at once: ABORT in the same
        second, no reboot."""
        self.assertIn("Invoke-BotHandoff -Pids @($bots | ForEach-Object { [int]$_.ProcessId })", self.s)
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
