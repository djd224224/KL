"""watchdog_imm_guard.ps1 leaves a Ready task to restart_imm.ps1 -Task while
the script holds it (Jack 2026-12-06: "Yes, fix it").

12/07 02:54:53Z, the mirror landing: restart_imm.ps1 -Task had stopped the
task 10 s earlier to start it fresh. The 15-minute watchdog run (:54:43,
inside the :50-:54 landing window) found it Ready with no bot process and
started it, and the script's sweep then found that chain and refused to
start a second (exit 1, a false PROBLEM in kl_ship's landing). The script
now writes restart_in_progress.json for the length of the bounce, and the
watchdog believes it only while its holder is that same live PowerShell.

Each case dot-sources the script with -LibraryOnly (it never reaches a task
or a process) into a harness that fakes Get-ScheduledTask,
Start-ScheduledTask and Get-CimInstance, points the status dir and the log
at a temp dir, and runs one Invoke-WatchdogPass. Nothing here touches the
live bot, its task or its logs.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "watchdog_imm_guard.ps1")
KL = r"C:\Users\jackd\Documents\KL"

HARNESS = r'''
param([string]$Script, [string]$Dir, [string]$Inst)
. $Script -LibraryOnly -Instance $Inst
$StatusDir = $Dir
$LogPath = Join-Path $Dir 'watchdog-imm.log'
$Now = [DateTimeOffset]::UtcNow
$NowTs = $Now.ToUnixTimeMilliseconds() / 1000.0
$Inv = [Globalization.CultureInfo]::InvariantCulture
$global:TaskState = 'Ready'
$global:Procs = @()
$global:Started = @()
function Row([int]$Id, [string]$Name, [string]$Cl, [double]$AgeSecs) {
    [pscustomobject]@{ ProcessId = $Id; Name = $Name; CommandLine = $Cl;
                       CreationDate = $Now.AddSeconds(-$AgeSecs).LocalDateTime }
}
function Write-Hold([int]$HolderId, [double]$SinceAgo, [double]$UntilIn) {
    [System.IO.File]::WriteAllText((Join-Path $Dir 'restart_in_progress.json'),
        ('{"pid": ' + $HolderId + ', "since": ' + ($NowTs - $SinceAgo).ToString('F3', $Inv) +
         ', "until": ' + ($NowTs + $UntilIn).ToString('F3', $Inv) +
         ', "by": "restart_imm.ps1", "task": "KL incentive_mm"}'))
}
function Get-ScheduledTask {
    param([string]$TaskName)
    if ($global:TaskState -eq 'none') { return $null }
    return [pscustomobject]@{ TaskName = $TaskName; State = $global:TaskState }
}
function Start-ScheduledTask { param([string]$TaskName) $global:Started += $TaskName }
# THE COMMAND LINE WMI CAN'T READ: what the query-limited read returns, by pid (never a real
# process's)
$global:Hidden = @{}
function Get-QueryLimitedCommandLine([int]$ProcessId) { $global:Hidden[$ProcessId] }
function Get-CimInstance {
    param([string]$ClassName, [string]$Filter)
    if ($Filter -match '^ProcessId=(\d+)$') {
        return @($global:Procs | Where-Object { $_.ProcessId -eq [int]$Matches[1] })
    }
    return @($global:Procs)
}
### CASE ###
$rc = @(Invoke-WatchdogPass)[-1]
$log = ''
if (Test-Path $LogPath) { $log = [System.IO.File]::ReadAllText($LogPath) }
@{ rc = $rc; started = @($global:Started); log = $log } | ConvertTo-Json -Compress
'''

# restart_imm.ps1 -Task as kl_ship runs it, started 40 s ago
RESTARTER = ('$global:Procs += (Row 4242 "powershell.exe" "powershell -NoProfile -ExecutionPolicy '
             'Bypass -File C:\\Users\\jackd\\Documents\\KL\\restart_imm.ps1 -Task" 40)\n')
# A's bot python, still trading
BOT = ('$global:Procs += (Row 777 "python.exe" "python.exe C:\\Users\\jackd\\Documents\\KL\\'
       'incentive_mm.py --live" 3600)\n')
HELD = "Write-Hold 4242 10 890\n"        # written 10 s ago, deadline 15 min out


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestWatchdogPass(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="watchdog_imm_test_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_ps(self, body, *args):
        path = os.path.join(self.dir, "harness.ps1")
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(body)
        return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy",
                               "Bypass", "-File", path] + list(args),
                              capture_output=True, text=True, timeout=120)

    def run_case(self, case="", inst="a"):
        for name in ("watchdog-imm.log", "restart_in_progress.json"):    # each case on its own
            path = os.path.join(self.dir, name)
            if os.path.exists(path):
                os.remove(path)
        p = self.run_ps(HARNESS.replace("### CASE ###", case),
                        "-Script", SCRIPT, "-Dir", self.dir, "-Inst", inst)
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
        self.assertTrue(lines, p.stdout + p.stderr)
        return json.loads(lines[-1])

    def assertStarted(self, r, task="KL incentive_mm"):
        self.assertEqual((r["rc"], r["started"]), (0, [task]), r)
        self.assertIn(f"task Ready and no bot process alive; starting '{task}'", r["log"])

    # -- the hold ---------------------------------------------------------

    def test_a_ready_task_under_a_restarts_hold_is_left_to_the_script(self):
        r = self.run_case(RESTARTER + HELD)
        self.assertEqual((r["rc"], r["started"]), (0, []), r)
        self.assertRegex(r["log"], r"task 'KL incentive_mm' Ready while restart_imm\.ps1 "
                                   r"\(pid 4242, \d+ s in\) restarts it; leaving the start to the script")
        self.assertNotIn("starting", r["log"])

    def test_the_hold_is_read_before_the_orphan_check(self):
        # the handoff wait: launcher chain gone, the bot still trading
        r = self.run_case(RESTARTER + BOT + HELD)
        self.assertEqual((r["rc"], r["started"]), (0, []), r)
        self.assertIn("Ready while restart_imm.ps1 (pid 4242", r["log"])
        self.assertNotIn("ORPHAN", r["log"])

    def test_a_hold_whose_process_is_gone_is_no_hold(self):
        self.assertStarted(self.run_case(HELD))       # the script died without its finally

    def test_a_pid_windows_gave_to_a_newer_process_is_no_hold(self):
        # 4242 now names a PowerShell started 5 s ago, after the hold was written
        self.assertStarted(self.run_case(
            '$global:Procs += (Row 4242 "powershell.exe" "powershell -NoProfile" 5)\n' + HELD))

    def test_a_hold_held_by_anything_but_powershell_is_no_hold(self):
        self.assertStarted(self.run_case(
            '$global:Procs += (Row 4242 "notepad.exe" "notepad.exe" 40)\n' + HELD))

    def test_a_hold_past_its_own_deadline_is_no_hold(self):
        self.assertStarted(self.run_case(RESTARTER + "Write-Hold 4242 30 -5\n"))

    def test_a_hold_past_the_ceiling_is_no_hold(self):
        # whatever its deadline says, an hour-old hold is not believed
        self.assertStarted(self.run_case(
            '$global:Procs += (Row 4242 "powershell.exe" "powershell -File restart_imm.ps1" 4000)\n'
            "Write-Hold 4242 3700 900\n"))

    def test_an_unreadable_hold_is_no_hold(self):
        for text in ("{not json", '{"since": 1}', '{"pid": 4242, "since": "x", "until": "y"}'):
            case = RESTARTER + ("[System.IO.File]::WriteAllText((Join-Path $Dir "
                                f"'restart_in_progress.json'), '{text}')\n")
            self.assertStarted(self.run_case(case))

    def test_a_hold_never_starts_a_task_that_is_not_ready(self):
        r = self.run_case(RESTARTER + HELD + "$global:TaskState = 'Running'\n")
        self.assertEqual((r["rc"], r["started"], r["log"]), (0, [], ""))

    # -- unchanged without a hold ----------------------------------------

    def test_a_chain_wmi_reads_empty_is_still_an_orphan(self):
        """THE COMMAND LINE WMI CAN'T READ (2026-12-17): the S4U bot's chain lists with empty
        command lines; the query-limited read names it, so the watchdog never starts a second
        bot beside it."""
        hidden = ('$global:Procs += (Row 2492 "python.exe" "" 3600)\n'
                  '$global:Procs += (Row 183876 "powershell.exe" "" 3600)\n'
                  '$global:Hidden[2492] = "python.exe C:\\Users\\jackd\\Documents\\KL\\incentive_mm.py --live"\n'
                  '$global:Hidden[183876] = "powershell -File C:\\Users\\jackd\\Documents\\KL\\run_incentive_mm.ps1"\n')
        r = self.run_case(hidden)
        self.assertEqual((r["rc"], r["started"]), (0, []), r)
        self.assertIn("ORPHAN: task 'KL incentive_mm' Ready but 2 incentive_mm chain process(es) "
                      "alive (pid 2492,183876); NOT starting", r["log"])
        # the mirror's watchdog still tells A's chain from its own
        r = self.run_case(hidden + "$global:TaskState = 'Ready'\n", inst="b")
        self.assertEqual(r["started"], ["KL incentive_mm b"], r)
        # unreadable both ways: nothing names it, as before (the task is Running while its
        # chain is that new)
        r = self.run_case('$global:Procs += (Row 2492 "python.exe" "" 3600)\n')
        self.assertStarted(r)

    def test_without_a_hold_the_guard_is_unchanged(self):
        r = self.run_case(BOT)
        self.assertEqual((r["rc"], r["started"]), (0, []), r)
        self.assertIn("ORPHAN: task 'KL incentive_mm' Ready but 1 incentive_mm chain process(es) "
                      "alive (pid 777); NOT starting", r["log"])
        self.assertStarted(self.run_case(""))
        for state in ("Running", "Disabled"):
            r = self.run_case(f"$global:TaskState = '{state}'\n")
            self.assertEqual((r["rc"], r["started"], r["log"]), (0, [], ""), state)

    def test_no_mirror_task_is_silence_and_no_primary_task_an_error(self):
        r = self.run_case("$global:TaskState = 'none'\n", inst="b")
        self.assertEqual((r["rc"], r["started"], r["log"]), (0, [], ""))
        r = self.run_case("$global:TaskState = 'none'\n")
        self.assertEqual((r["rc"], r["started"]), (1, []))
        self.assertIn("! task 'KL incentive_mm' not found", r["log"])

    def test_the_mirror_honours_its_own_restarts_hold(self):
        r = self.run_case(RESTARTER + HELD, inst="b")
        self.assertEqual((r["rc"], r["started"]), (0, []), r)
        self.assertIn("task 'KL incentive_mm b' Ready while restart_imm.ps1 (pid 4242", r["log"])
        self.assertStarted(self.run_case("", inst="b"), task="KL incentive_mm b")

    def test_each_bot_reads_the_hold_in_its_own_status_dir(self):
        for inst, suffix, task in (("a", "", "KL incentive_mm"), ("b", "-b", "KL incentive_mm b")):
            p = self.run_ps("param([string]$Script, [string]$Inst)\n"
                            "function New-Item { }\n"          # the load makes no dir anywhere
                            ". $Script -LibraryOnly -Instance $Inst\n"
                            "Write-Output $StatusDir\nWrite-Output $LogPath\nWrite-Output $TaskName\n",
                            "-Script", SCRIPT, "-Inst", inst)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            d = KL + r"\run-logs\incentive-mm" + suffix
            self.assertEqual(p.stdout.splitlines()[:3], [d, d + r"\watchdog-imm.log", task])


if __name__ == "__main__":
    unittest.main()
