"""restart_imm.ps1 -Task never kills a bot before asking it to hand over.

2026-11-07 01:53Z: a code-change exit had just written restart_handoff.json
and its launcher was in the 30s relaunch sleep when -Task ran. With no bot
python up the handover step was skipped; the relaunched python took the
handoff file and the sweep after Stop-ScheduledTask killed it mid-adoption,
so the fresh task's bot cancelled the whole book (5,449 orders).

Each case dot-sources the script with -LibraryOnly (its main body never
runs) into a PowerShell harness that replaces every process, task and sleep
call with a simulation, then runs Invoke-TaskRestart and reports what it
did. Nothing here touches the live bot.
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "restart_imm.ps1")

HARNESS = r'''
param([string]$Script, [string]$Dir, [string]$Scenario)
. $Script -LibraryOnly
$StatusDir = $Dir
$LogPath = Join-Path $Dir 'restart-imm.log'
$TaskName = 'KL test task (simulated)'
$HandoffWaitSecs = 600
$NoHandoff = $false
$global:Procs = New-Object System.Collections.ArrayList
$global:Events = New-Object System.Collections.ArrayList
$global:SpawnOnTick = $null     # a bot the launcher starts at the next sleep, if it is alive
$global:StopSpawns = $null      # a bot that appears when the task is stopped (the watchdog)
$global:HandsOver = $true       # a bot hands over when asked
$global:Unkillable = @()        # pids the kill cannot end
$global:SlowDeath = @{}         # pid -> sleeps after its kill before it leaves the list
$global:Dying = @{}
$global:OtherHold = $false      # a second restart writes its own hold when the task stops
$global:Holds = New-Object System.Collections.ArrayList
$global:HoldText = ''
$HoldPath = Join-Path $Dir 'restart_in_progress.json'
function Note-Hold([string]$Where) {
    # who holds the task at this step, kept on disk too: an exit 1 ends the
    # harness before it prints anything
    $holder = 'none'
    if (Test-Path $HoldPath) {
        $global:HoldText = [System.IO.File]::ReadAllText($HoldPath)
        try { $holder = [string]($global:HoldText | ConvertFrom-Json).pid } catch { $holder = 'bad' }
    }
    [void]$global:Holds.Add("$Where $holder")
    [System.IO.File]::AppendAllText((Join-Path $Dir 'holds.txt'), "$Where $holder`r`n")
}
function P($id, $name, $rank) { [pscustomobject]@{ ProcessId = $id; Name = $name; Rank = $rank } }
function Ev([string]$What) {
    # one thing the run did, kept on disk too: an exit ends the harness before it prints
    [void]$global:Events.Add($What)
    [System.IO.File]::AppendAllText((Join-Path $Dir 'events.txt'), "$What`r`n")
}
$global:FailReads = 0           # process reads that fail (WMI busy) before they work again
$global:EmptyReads = 0          # clean reads that miss a bot that is still up
$global:ChainFails = $false     # every chain read after the task stops fails
$global:ChainFailsAlways = $false   # every chain read fails, from the first
$global:StopEndsWrapper = $false    # the task's stop ends its own wscript wrapper (as it does live)
$global:TaskStopped = $false
$global:TaskState = 'Running'
$global:StartSays = ''          # the task's start is refused with this error
$global:StartIsSlow = 0         # state reads after the start before it says Running
$global:StartDoesNothing = $false   # the start raises nothing and the task stays Ready
$global:HandoverAfter = 0       # sleeps before the bot hands over once asked
$global:RelaunchAs = $null      # the launcher's relaunch: a fresh bot python right after a handover
$global:RelaunchPid = 0
$global:Unreadable = @()        # python pids whose command line this shell can't read (S4U)
function Get-UnreadablePythons {
    @($global:Unreadable | ForEach-Object { [pscustomobject]@{ ProcessId = $_; Name = 'python.exe'; CommandLine = '' } })
}
function Set-Heartbeat([int]$Ago) {
    $at = (Get-Date).ToUniversalTime().AddSeconds(-$Ago).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    Set-Content -Path (Join-Path $Dir 'status_incentive_mm.json') -Encoding Ascii `
        -Value ('{"bot": "incentive_mm", "mode": "LIVE", "updated_at": "' + $at + '", "selected": {}}')
}
function Get-ImmChain {
    if ($global:ChainFailsAlways -or ($global:ChainFails -and $global:TaskStopped)) {
        $script:ProcReadFailed = $true; return @()
    }
    $script:ProcReadFailed = $false
    @($global:Procs | Sort-Object Rank)
}
function Get-BotProcs {
    if ($global:FailReads -gt 0) {
        $global:FailReads--; $script:ProcReadFailed = $true
        Ev "read-failed"; return @()
    }
    $script:ProcReadFailed = $false
    if ($global:EmptyReads -gt 0) { $global:EmptyReads--; Ev "read-empty"; return @() }
    @($global:Procs | Where-Object { $_.Rank -eq 3 })
}
function Invoke-ProcessKill([int]$Id) {
    # the real one's shape: a kill it is refused is raised, and the process stays
    Note-Hold 'kill'
    Ev "kill $Id"
    if ($global:Unkillable -contains $Id) { throw (New-Object ComponentModel.Win32Exception 5) }
    if ($global:SlowDeath.ContainsKey($Id)) { $global:Dying[$Id] = $global:SlowDeath[$Id]; return }
    foreach ($x in @($global:Procs | Where-Object { $_.ProcessId -eq $Id })) { $global:Procs.Remove($x) }
}
function Get-ScheduledTask {
    param($TaskName)
    if ($global:TaskState -eq 'Starting') {
        if ($global:StartIsSlow -gt 0) { $global:StartIsSlow-- } else { $global:TaskState = 'Running' }
    }
    $shown = $global:TaskState
    if ($shown -eq 'Starting') { $shown = 'Ready' }
    [pscustomobject]@{ TaskName = $TaskName; State = $shown }
}
function Stop-ScheduledTask {
    param($TaskName)
    Note-Hold 'stop-task'
    Ev "stop-task"
    $global:TaskStopped = $true
    $global:TaskState = 'Ready'
    if ($global:OtherHold) {
        [System.IO.File]::WriteAllText($HoldPath, '{"pid": 99999, "since": 1, "until": 2, "by": "restart_imm.ps1"}')
    }
    if ($global:StopEndsWrapper) {
        foreach ($x in @($global:Procs | Where-Object { $_.Rank -eq 2 })) { $global:Procs.Remove($x) }
    }
    foreach ($sp in @($global:StopSpawns | Where-Object { $_ })) {
        [void]$global:Procs.Add($sp)
        Ev "spawn $($sp.ProcessId)"
    }
    $global:StopSpawns = $null
}
function Start-ScheduledTask {
    [CmdletBinding()]
    param($TaskName)
    Note-Hold 'start-task'
    Ev "start-task"
    if ($global:StartSays) { Write-Error $global:StartSays; return }
    if (-not $global:StartDoesNothing) { $global:TaskState = 'Starting' }
}
function Start-Sleep {
    param([int]$Seconds)
    foreach ($d in @($global:Dying.Keys)) {
        $global:Dying[$d]--
        if ($global:Dying[$d] -le 0) {
            $global:Dying.Remove($d)
            foreach ($x in @($global:Procs | Where-Object { $_.ProcessId -eq $d })) { $global:Procs.Remove($x) }
        }
    }
    if ($global:SpawnOnTick -and @($global:Procs | Where-Object { $_.Rank -eq 0 }).Count -gt 0) {
        [void]$global:Procs.Add($global:SpawnOnTick)
        Ev "spawn $($global:SpawnOnTick.ProcessId)"
        $global:SpawnOnTick = $null
    }
    $req = Join-Path $StatusDir 'restart_handoff_request.json'
    if ($global:HandsOver -and (Test-Path $req) -and $global:HandoverAfter -gt 0) {
        $global:HandoverAfter--
    } elseif ($global:HandsOver -and (Test-Path $req)) {
        $n = 0
        foreach ($b in @($global:Procs | Where-Object { $_.Rank -eq 3 -and $_.ProcessId -ne $global:RelaunchPid })) {
            $global:Procs.Remove($b)
            Ev "handover $($b.ProcessId)"
            Set-Content -Path (Join-Path $StatusDir 'restart_handoff.json') -Value '{}'
            $n++
        }
        if ($n -gt 0 -and $global:RelaunchAs) {
            [void]$global:Procs.Add($global:RelaunchAs)
            $global:RelaunchPid = $global:RelaunchAs.ProcessId
            Ev "relaunch $($global:RelaunchPid)"
            $global:RelaunchAs = $null
        }
    }
}
switch ($Scenario) {
    'gap_pending' {
        # the 11/07 case: the bot has exited with its book in the file, the
        # launcher sleeps and would start a bot at its next tick
        Set-Content -Path (Join-Path $Dir 'restart_handoff.json') -Value '{}'
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 300 'wscript.exe' 2))
        $global:SpawnOnTick = (P 200 'python.exe' 3)
    }
    'gap_spawned' {
        # the launcher has just started that bot, which is adopting the file
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 110 'cmd.exe' 1))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'watchdog_after_stop' {
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
        $global:StopSpawns = (P 400 'python.exe' 3)
    }
    'no_handoff' {
        $NoHandoff = $true
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'stuck_bot' {
        $global:HandsOver = $false
        $HandoffWaitSecs = 1
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'stuck_launcher' {
        # a launcher no kill ends, and no bot up: refused before the task is touched
        $global:Unkillable = @(100)
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
    }
    'launcher_survives' {
        # 2026-12-17 17:50:26Z, kl_ship's -Task from a normal shell: the kill is refused
        # on every process of the S4U chain; the launcher would relaunch a bot that exits
        $global:Unkillable = @(100, 110, 300)
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 110 'cmd.exe' 1))
        [void]$global:Procs.Add((P 300 'wscript.exe' 2))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
        $global:RelaunchAs = (P 201 'python.exe' 3)
    }
    'launcher_alone_survives' {
        # only the launcher refuses its kill: the shim and the wrapper would have died
        $global:Unkillable = @(100)
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 110 'cmd.exe' 1))
        [void]$global:Procs.Add((P 300 'wscript.exe' 2))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'launcher_survives_no_handoff' {
        $NoHandoff = $true
        $global:Unkillable = @(100)
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 110 'cmd.exe' 1))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'launcher_reads_fail' {
        # the launcher is never seen: nothing says it is stopped
        $global:ChainFailsAlways = $true
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'launcher_slow_to_die' {
        $global:SlowDeath = @{ 100 = 1 }
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 110 'cmd.exe' 1))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'wrapper_outlives_its_kill' {
        # the launcher dies, the wrapper refuses its kill: nothing can relaunch python, so
        # the restart goes on and the task's own stop ends the wrapper
        $global:Unkillable = @(300)
        $global:StopEndsWrapper = $true
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 300 'wscript.exe' 2))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'sweep_finds_stuck_launcher' {
        # a second chain turns up when the task stops, and its launcher refuses its kill
        $global:Unkillable = @(500)
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
        $global:StopSpawns = @((P 500 'powershell.exe' 0), (P 400 'python.exe' 3))
    }
    'stuck_bot_after_stop' {
        # the bot neither hands over nor dies: the sweep refuses to start the task (exit 1)
        $global:HandsOver = $false
        $HandoffWaitSecs = 1
        $global:Unkillable = @(200)
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'start_refused' {
        # the old chain is stopped and this shell may not start the task
        $global:StartSays = 'Access is denied.'
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'start_does_nothing' {
        $global:StartDoesNothing = $true
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
    }
    'start_slow' {
        $global:StartIsSlow = 4
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'second_restart' {
        $global:OtherHold = $true
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'direct_flaky_reads' {
        # 2026-12-10 17:50:30Z (kl_ship's plain restart): the bot is shutting down
        # after its handover; reads fail, then one misses it, then it is gone
        [void]$global:Procs.Add((P 200 'python.exe' 3))
        $global:HandoverAfter = 3
        $global:FailReads = 2
        $global:EmptyReads = 1
    }
    'direct_relaunch' {
        # 2026-12-10 19:50:15Z (kl_ship's plain restart for c4398b5): the bot hands
        # over and exits, and the launcher -- still up -- starts a fresh python
        # within seconds; it adopts the book
        [void]$global:Procs.Add((P 200 'python.exe' 3))
        $global:RelaunchAs = (P 201 'python.exe' 3)
    }
    'direct_stuck_then_relaunch' {
        # the asked bot never hands over; a second bot python is up beside it
        $global:HandsOver = $false
        $HandoffWaitSecs = 1
        [void]$global:Procs.Add((P 200 'python.exe' 3))
        [void]$global:Procs.Add((P 201 'python.exe' 3))
    }
    'main_unseen' {
        # 12/16 13:52:54Z: the S4U bot (pid 164884) is up, its heartbeat fresh, and this
        # shell reads its command line empty -- the read finds no bot
        $global:Unreadable = @(164884)
        Set-Heartbeat 12
    }
    'main_unseen_task' {
        $Task = $true
        $global:Unreadable = @(164884)
        Set-Heartbeat 12
    }
    'main_relaunch_gap' {
        # the bot just handed over and exited; the launcher relaunches in ~30 s
        Set-Heartbeat 12
    }
    'main_down' {
        # a python nobody can read, but no heartbeat for 15 minutes: the bot is down
        $global:Unreadable = @(5150)
        Set-Heartbeat 900
    }
    'main_unkillable' {
        $global:HandsOver = $false
        $HandoffWaitSecs = 1
        $global:Unkillable = @(200)
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'main_slow_kill' {
        $global:HandsOver = $false
        $HandoffWaitSecs = 1
        $global:SlowDeath = @{ 200 = 3 }
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'main_handoff' {
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
    }
    'sweep_reads_fail' {
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
        [void]$global:Procs.Add((P 200 'python.exe' 3))
        $global:ChainFails = $true
    }
}
$ret = $null
if ($Scenario -like 'direct_*') { $ret = Invoke-BotHandoff -Pids @(200) }
elseif ($Scenario -like 'main_*') { Invoke-Restart }
else { Invoke-TaskRestart }
$log = ''
if (Test-Path $LogPath) { $log = [System.IO.File]::ReadAllText($LogPath) }
@{ events = @($global:Events); left = @($global:Procs | ForEach-Object { $_.ProcessId });
   handoff_file = (Test-Path (Join-Path $Dir 'restart_handoff.json')); log = $log;
   holds = @($global:Holds); hold_text = $global:HoldText; hold_after = (Test-Path $HoldPath);
   pid = $PID; ret = $ret; handoff_left = @($script:HandoffLeft) } | ConvertTo-Json -Compress
'''


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestTaskRestartHandover(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="restart_imm_test_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.harness = os.path.join(self.dir, "harness.ps1")
        with open(self.harness, "w", encoding="utf-8") as f:
            f.write(HARNESS)

    def run_raw(self, scenario):
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", self.harness,
             "-Script", SCRIPT, "-Dir", self.dir, "-Scenario", scenario],
            capture_output=True, text=True, timeout=120)

    def run_case(self, scenario):
        p = self.run_raw(scenario)
        lines = [ln for ln in p.stdout.splitlines() if ln.startswith("{")]
        self.assertTrue(lines, p.stdout + p.stderr)
        return json.loads(lines[-1])

    def test_a_handoff_waiting_in_the_relaunch_gap_is_kept(self):
        r = self.run_case("gap_pending")
        ev = r["events"]
        self.assertIn("kill 100", ev)
        self.assertIn("kill 300", ev)
        self.assertNotIn("spawn 200", ev)          # the launcher died before its relaunch
        self.assertNotIn("kill 200", ev)
        self.assertTrue(r["handoff_file"])         # the book waits for the fresh task's bot
        self.assertEqual(ev[-1], "start-task")
        self.assertIn("it stays for the fresh task's bot", r["log"])

    def test_a_bot_the_launcher_just_started_hands_over_first(self):
        r = self.run_case("gap_spawned")
        ev = r["events"]
        self.assertLess(ev.index("kill 100"), ev.index("handover 200"))
        self.assertLess(ev.index("handover 200"), ev.index("stop-task"))
        self.assertNotIn("kill 200", ev)
        self.assertTrue(r["handoff_file"])
        self.assertEqual(ev[-1], "start-task")

    def test_a_bot_found_by_the_sweep_is_asked_before_it_is_killed(self):
        r = self.run_case("watchdog_after_stop")
        ev = r["events"]
        self.assertIn("handover 200", ev)
        self.assertLess(ev.index("spawn 400"), ev.index("handover 400"))
        self.assertNotIn("kill 200", ev)
        self.assertNotIn("kill 400", ev)
        self.assertEqual(r["left"], [])
        self.assertEqual(ev[-1], "start-task")

    def test_no_handoff_still_hard_kills(self):
        r = self.run_case("no_handoff")
        ev = r["events"]
        self.assertIn("kill 200", ev)
        self.assertFalse(any(e.startswith("handover") for e in ev))
        self.assertEqual(ev[-1], "start-task")

    def test_a_bot_that_never_hands_over_is_killed_at_the_deadline(self):
        r = self.run_case("stuck_bot")
        ev = r["events"]
        self.assertIn("kill 200", ev)
        self.assertEqual(r["left"], [])
        self.assertEqual(ev[-1], "start-task")
        self.assertEqual(r["log"].count("bot still running after 1 s (the wait is 1 s)"), 1)   # asked once

    # A FAILED PROCESS READ IS NEVER "NO BOT" (2026-12-10, Jack: "Yes, fix all three"):
    # at 17:50:30Z the wait ended after 18 s on one empty read, logged "still running
    # after 600 s" and killed the bot in its shutdown.

    def test_failed_and_empty_reads_do_not_end_the_handoff_wait(self):
        r = self.run_case("direct_flaky_reads")
        ev = r["events"]
        self.assertTrue(r["ret"], r["log"])
        self.assertEqual(ev[:3], ["read-failed", "read-failed", "read-empty"])
        self.assertIn("handover 200", ev)
        self.assertFalse(any(e.startswith("kill") for e in ev), ev)
        self.assertNotIn("still running", r["log"])
        self.assertIn("handoff: bot exited and handed its book over", r["log"])

    # THE ASKED BOT, NEVER ITS RELAUNCH (2026-12-10): 19:50:15Z the wait ran 600 s on
    # "no bot python at all" while the launcher's relaunch (pid 136000) traded on the
    # adopted book, then killed it; the next relaunch cancelled 4,586 orders.

    def test_the_launchers_relaunch_ends_the_wait_and_is_never_killed(self):
        r = self.run_case("direct_relaunch")
        ev = r["events"]
        self.assertTrue(r["ret"], r["log"])
        self.assertLess(ev.index("handover 200"), ev.index("relaunch 201"))
        self.assertFalse(any(e.startswith("kill") for e in ev), ev)
        self.assertEqual(r["left"], [201])
        self.assertNotIn("still running", r["log"])
        self.assertIn("handoff: asked the bot (pid 200)", r["log"])
        self.assertIn("handed its book over (restart_handoff.json); relaunch already up (pid 201)", r["log"])

    def test_at_the_deadline_only_the_asked_bot_is_named_for_the_kill(self):
        r = self.run_case("direct_stuck_then_relaunch")
        self.assertFalse(r["ret"])
        self.assertEqual(r["handoff_left"], [200])
        self.assertIn("(the wait is 1 s); killing pid 200 (", r["log"])

    def test_a_sweep_that_cannot_read_the_processes_never_starts_the_task(self):
        p = self.run_raw("sweep_reads_fail")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        with open(os.path.join(self.dir, "restart-imm.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("could not read the processes after the sweep; NOT starting", log)

    # THE RESTART HOLDS THE TASK (Jack 2026-12-06: "Yes, fix it"). 12/07
    # 02:54:53Z: the watchdog started the task 10 s after this script stopped
    # it, and the sweep refused the chain it found (exit 1); the health alert
    # emailed DOWN from probes between the chain kill and the request.

    def test_the_task_is_held_from_the_first_kill_to_the_start(self):
        r = self.run_case("gap_spawned")
        me = str(r["pid"])
        self.assertEqual([h.split()[0] for h in r["holds"]],
                         ["kill", "kill", "stop-task", "start-task"])
        self.assertEqual({h.split()[1] for h in r["holds"]}, {me}, r["holds"])
        self.assertFalse(r["hold_after"])                 # gone once the task is started
        h = json.loads(r["hold_text"])
        self.assertEqual((h["pid"], h["by"], h["task"]),
                         (r["pid"], "restart_imm.ps1", "KL test task (simulated)"))
        # PowerShell wrote the real clock, and the weekly clock sweep shifts only this process's:
        # read the clock the shift wraps, or a shifted run looks like a date bomb (R-261213-11)
        real = getattr(time.time, "__wrapped__", time.time)
        self.assertLess(abs(h["since"] - real()), 120)
        self.assertAlmostEqual(h["until"] - h["since"], 600 + 300, places=2)

    def test_the_hold_goes_when_the_sweep_refuses_to_start_the_task(self):
        p = self.run_raw("stuck_bot_after_stop")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        with open(os.path.join(self.dir, "holds.txt"), encoding="utf-8") as f:
            holds = [ln.split() for ln in f.read().splitlines() if ln.strip()]
        kinds = [k for k, _ in holds]
        self.assertIn("kill", kinds)
        self.assertIn("stop-task", kinds)
        self.assertNotIn("start-task", kinds)
        holders = {who for _, who in holds}
        self.assertEqual(len(holders), 1, holds)          # one holder throughout...
        self.assertTrue(holders.pop().isdigit(), holds)   # ...this run's pid
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_in_progress.json")))
        with open(os.path.join(self.dir, "restart-imm.log"), encoding="utf-8") as f:
            self.assertIn("NOT starting 'KL test task (simulated)'", f.read())

    def test_a_hold_a_second_restart_wrote_since_stays(self):
        r = self.run_case("second_restart")
        self.assertEqual(r["events"][-1], "start-task")
        self.assertTrue(r["hold_after"])
        with open(os.path.join(self.dir, "restart_in_progress.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["pid"], 99999)

    # A RESTART THAT CANNOT FINISH NEVER BOUNCES THE BOT (2026-12-17). 17:50:26Z: kl_ship's
    # -Task ran from a normal shell, Stop-Process was refused on the whole S4U chain, and the
    # script stopped the task and asked three relaunched bots in a row to hand over under
    # launcher 185208, which put each one back on the OLD env.

    def read(self, name):
        path = os.path.join(self.dir, name)
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8-sig") as f:
            return f.read()

    def run_refused(self, scenario):
        """(exit code, what it did, its log, its hold steps) of a run that ends in an exit."""
        p = self.run_raw(scenario)
        events = [ln.strip() for ln in self.read("events.txt").splitlines() if ln.strip()]
        holds = [ln.split()[0] for ln in self.read("holds.txt").splitlines() if ln.strip()]
        return p.returncode, events, self.read("restart-imm.log"), holds, p

    def assert_nothing_but_the_launcher_was_touched(self, events, log, holds):
        self.assertEqual(events, ["kill 100"] * 3)                 # $LauncherKillTries, no more
        self.assertEqual(holds, ["kill"] * 3)                      # no stop-task, no start-task
        self.assertNotIn("stopping 'KL test task (simulated)'", log)
        self.assertNotIn("handoff: asked", log)
        self.assertNotIn("hard bounce", log)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_handoff_request.json")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_in_progress.json")))

    def test_a_launcher_this_shell_cannot_stop_ends_the_restart_before_it_touches_the_bot(self):
        rc, events, log, holds, p = self.run_refused("launcher_survives")
        self.assertEqual(rc, 5, p.stdout + p.stderr)
        self.assert_nothing_but_the_launcher_was_touched(events, log, holds)
        said = [ln for ln in log.splitlines() if "! " in ln]
        self.assertEqual(len(said), 1, log)                        # one clear line
        line = said[0]
        self.assertIn("NOT RESTARTED: this shell cannot stop the launcher powershell.exe (pid 100)", line)
        self.assertIn("the kill said: Access is denied", line)     # its own words
        self.assertIn("'KL test task (simulated)' was not stopped, no bot was asked to hand over", line)
        self.assertIn("the launcher change is not live", line)
        self.assertRegex(line, r'Run this from an ELEVATED PowerShell: powershell -NoProfile '
                               r'-ExecutionPolicy Bypass -File "[^"]*restart_imm\.ps1" -Task$')
        self.assertIn(line.split("Z ", 1)[1], p.stdout)            # kl_ship prints the script's tail

    def test_the_shim_and_the_wrapper_are_not_killed_while_the_launcher_is_up(self):
        rc, events, log, holds, p = self.run_refused("launcher_alone_survives")
        self.assertEqual(rc, 5, p.stdout + p.stderr)
        self.assert_nothing_but_the_launcher_was_touched(events, log, holds)

    def test_no_handoff_refuses_the_same_way_and_kills_no_bot(self):
        rc, events, log, holds, p = self.run_refused("launcher_survives_no_handoff")
        self.assertEqual(rc, 5, p.stdout + p.stderr)
        self.assert_nothing_but_the_launcher_was_touched(events, log, holds)

    def test_the_hold_goes_when_the_launcher_refusal_ends_the_run(self):
        rc, events, log, holds, p = self.run_refused("stuck_launcher")
        self.assertEqual(rc, 5, p.stdout + p.stderr)
        self.assert_nothing_but_the_launcher_was_touched(events, log, holds)
        with open(os.path.join(self.dir, "holds.txt"), encoding="utf-8") as f:
            holders = {ln.split()[1] for ln in f.read().splitlines() if ln.strip()}
        self.assertEqual(len(holders), 1, holders)                 # held by this run while it tried
        self.assertTrue(holders.pop().isdigit())

    def test_a_launcher_no_read_can_confirm_stopped_is_refused_too(self):
        rc, events, log, holds, p = self.run_refused("launcher_reads_fail")
        self.assertEqual(rc, 1, p.stdout + p.stderr)
        self.assertEqual(events, [])
        self.assertEqual(holds, [])
        self.assertIn("NOT RESTARTED: the process reads failed, so the launcher is not known to be stopped", log)
        self.assertIn("its kill was sent 0 time(s)", log)
        self.assertNotIn("stopping 'KL test task (simulated)'", log)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_in_progress.json")))

    def test_a_launcher_slow_to_die_is_not_a_refusal(self):
        r = self.run_case("launcher_slow_to_die")
        ev = r["events"]
        self.assertEqual(ev.count("kill 100"), 1)
        self.assertLess(ev.index("kill 100"), ev.index("kill 110"))   # the launcher first
        self.assertLess(ev.index("handover 200"), ev.index("stop-task"))
        self.assertEqual(ev[-1], "start-task")
        self.assertNotIn("NOT RESTARTED", r["log"])

    def test_a_wrapper_that_outlives_its_kill_does_not_stop_the_restart(self):
        r = self.run_case("wrapper_outlives_its_kill")
        ev = r["events"]
        self.assertLess(ev.index("kill 100"), ev.index("kill 300"))
        self.assertLess(ev.index("kill 300"), ev.index("handover 200"))
        self.assertLess(ev.index("handover 200"), ev.index("stop-task"))
        self.assertEqual(ev[-1], "start-task")
        self.assertEqual(r["left"], [])
        self.assertIn("the launcher is stopped but its cmd shim or wrapper is still listed; going on", r["log"])
        self.assertNotIn("NOT RESTARTED", r["log"])

    def test_the_sweep_asks_no_bot_under_a_launcher_it_cannot_stop(self):
        rc, events, log, holds, p = self.run_refused("sweep_finds_stuck_launcher")
        self.assertEqual(rc, 5, p.stdout + p.stderr)
        self.assertLess(events.index("handover 200"), events.index("stop-task"))
        self.assertIn("spawn 500", events)
        self.assertIn("spawn 400", events)
        self.assertEqual(events.count("kill 500"), 1)
        self.assertNotIn("handover 400", events)                   # 12/17: three bots in a row
        self.assertNotIn("kill 400", events)
        self.assertNotIn("start-task", events)
        self.assertEqual(log.count("handoff: asked the bot"), 1)   # pid 200, before the stop
        self.assertIn("NOT RESTARTED: this shell cannot stop the launcher powershell.exe (pid 500)", log)
        self.assertIn("is stopped and is NOT started (it would duplicate the bot)", log)
        self.assertIn("ELEVATED PowerShell", log)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_in_progress.json")))

    # A START THAT DID NOT START IS NOT A RESTART (2026-12-22): "started" was logged whatever
    # Start-ScheduledTask did, with the old chain already stopped.

    def test_a_refused_start_says_the_bot_is_down_and_how_to_start_it(self):
        rc, events, log, holds, p = self.run_refused("start_refused")
        self.assertEqual(rc, 1, p.stdout + p.stderr)
        self.assertEqual(events.count("start-task"), 1)            # never a second start
        self.assertNotIn("started (fresh launcher env + code)", log)
        said = [ln for ln in log.splitlines() if "! " in ln]
        self.assertEqual(len(said), 1, log)
        self.assertIn("THE BOT IS DOWN: 'KL test task (simulated)' did not start (its state is Ready "
                      "after 30 s; Start-ScheduledTask said: Access is denied.)", said[0])
        self.assertIn("Its book waits in restart_handoff.json", said[0])
        self.assertTrue(said[0].endswith("Run this from an ELEVATED PowerShell: Start-ScheduledTask "
                                         "-TaskName 'KL test task (simulated)'"), said[0])
        self.assertIn(said[0].split("Z ", 1)[1], p.stdout)         # kl_ship prints the script's tail
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_in_progress.json")))

    def test_a_start_that_raises_nothing_but_never_runs_is_a_failure_too(self):
        rc, events, log, holds, p = self.run_refused("start_does_nothing")
        self.assertEqual(rc, 1, p.stdout + p.stderr)
        self.assertIn("its state is Ready after 30 s; Start-ScheduledTask raised no error", log)
        self.assertNotIn("Its book waits", log)                    # no bot was up: none was handed over
        self.assertNotIn("started (fresh launcher env + code)", log)

    def test_a_task_slow_to_read_running_is_started(self):
        r = self.run_case("start_slow")
        self.assertEqual(r["events"].count("start-task"), 1)
        self.assertIn("'KL test task (simulated)' started (fresh launcher env + code)", r["log"])
        self.assertNotIn("THE BOT IS DOWN", r["log"])
        self.assertFalse(r["hold_after"])


@unittest.skipUnless(shutil.which("powershell") and os.name == "nt", "needs Windows PowerShell")
class TestTheKillOnARealProcess(unittest.TestCase):
    """THE KILL ASKS FOR NO MORE THAN IT NEEDS (2026-12-22). From a normal shell the S4U chain
    opens for TERMINATE, QUERY_LIMITED_INFORMATION and SYNCHRONIZE and for nothing else (MEASURED
    2026-12-17 and 12/22), and Windows PowerShell 5.1's Stop-Process is refused there ("Access is
    denied") though a bare terminate is allowed. A throwaway process this test starts is given an
    access for its own user, and the script's own kill is run on it."""

    # the live chain's shape for this shell: terminate 0x1, query-limited 0x1000, synchronize
    CHAIN_ACCESS = 0x1 | 0x1000 | 0x100000

    def child_with(self, access):
        import imm_proc_access as pa
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)                # Popen's own handle keeps every right
        time.sleep(0.3)
        buf, sid = pa.user_sid()
        self.assertIsNone(pa._set_dacl_entry(child.pid, sid, access, pa.SET_ACCESS, keep_old=False))
        return child

    def run_ps(self, code):
        # the script's own functions, under its SilentlyContinue; what `code` returns
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                            f". '{SCRIPT}' -LibraryOnly; $e = {code}; 'ERR=' + $e"],
                           capture_output=True, text=True, timeout=120)
        out = [ln for ln in p.stdout.splitlines() if ln.startswith("ERR=")]
        self.assertEqual(len(out), 1, p.stdout + p.stderr)
        time.sleep(1.0)
        return out[0][4:]

    def test_the_kill_ends_a_process_that_allows_only_terminate(self):
        child = self.child_with(self.CHAIN_ACCESS)
        self.assertEqual(self.run_ps(f"Stop-ChainProcess {child.pid}"), "")
        self.assertIsNotNone(child.poll(), "still running after its kill")

    def test_stop_process_is_still_refused_there(self):
        # the control: why the script must never go back to it
        child = self.child_with(self.CHAIN_ACCESS)
        said = self.run_ps("$(try { Stop-Process -Id %d -Force -ErrorAction Stop; '' } "
                           "catch { $_.Exception.Message })" % child.pid)
        self.assertIsNone(child.poll(), "Stop-Process ended a process it may only terminate: "
                          "the 12/17 refusal no longer reproduces here -- " + said)
        self.assertIn("Access is denied", said)

    def test_a_kill_that_is_refused_says_so_on_one_line(self):
        child = self.child_with(0x1000 | 0x100000)      # no terminate: the elevated command's case
        self.assertEqual(self.run_ps(f"Stop-ChainProcess {child.pid}"), "Access is denied")
        self.assertIsNone(child.poll())

    def test_no_kill_in_the_script_is_a_stop_process(self):
        with open(SCRIPT, encoding="utf-8-sig") as f:
            code = [ln.split("#", 1)[0] for ln in f.read().splitlines()]
        self.assertEqual([ln for ln in code if "Stop-Process" in ln], [])
        self.assertEqual(sum(".Kill()" in ln for ln in code), 1)


@unittest.skipUnless(shutil.which("powershell"), "needs Windows PowerShell")
class TestTheRestartRun(unittest.TestCase):
    """A BOT THIS SHELL CANNOT SEE IS NEVER "NO BOT" (2026-12-16). kl_ship's landing of e9341b8
    ran this script while the bot ran S4U in session 0: it found "no incentive_mm process",
    exited 0, and the bot quoted on the old code. Invoke-Restart, the script's own run, under
    the same simulation."""

    setUp = TestTaskRestartHandover.setUp
    run_raw = TestTaskRestartHandover.run_raw

    def run_main(self, scenario):
        p = self.run_raw(scenario)
        log_path = os.path.join(self.dir, "restart-imm.log")
        log = ""
        if os.path.exists(log_path):
            with open(log_path, encoding="utf-8-sig") as f:
                log = f.read()
        return p.returncode, log, p

    def test_a_bot_this_shell_cannot_see_is_refused_not_called_gone(self):
        rc, log, p = self.run_main("main_unseen")
        self.assertEqual(rc, 1, p.stdout + p.stderr)
        self.assertIn("python pid 164884 has a command line this shell can't read", log)
        self.assertIn("Nothing was restarted", log)
        self.assertNotIn("nothing to kill", log)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_handoff_request.json")))

    def test_task_mode_refuses_before_it_touches_the_task(self):
        rc, log, p = self.run_main("main_unseen_task")
        self.assertEqual(rc, 1, p.stdout + p.stderr)
        self.assertIn("has a command line this shell can't read", log)
        # no hold written, no kill, no stop: holds.txt records every one of them
        self.assertFalse(os.path.exists(os.path.join(self.dir, "holds.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "restart_in_progress.json")))

    def test_with_nothing_hidden_no_bot_is_the_relaunch_gap_as_before(self):
        rc, log, p = self.run_main("main_relaunch_gap")
        self.assertEqual(rc, 0, p.stdout + p.stderr)
        self.assertIn("no incentive_mm process found - nothing to kill", log)

    def test_a_stale_heartbeat_is_a_down_bot_as_before(self):
        rc, log, p = self.run_main("main_down")
        self.assertEqual(rc, 0, p.stdout + p.stderr)
        self.assertIn("nothing to kill", log)

    def test_a_kill_that_did_not_kill_is_a_failure(self):
        rc, log, p = self.run_main("main_unkillable")
        self.assertEqual(rc, 1, p.stdout + p.stderr)
        self.assertIn("killing incentive_mm python (pid 200)", log)
        self.assertIn("! bot python pid 200 may still be running after its kill (still listed)", log)

    def test_a_python_slow_to_die_is_not_a_failed_kill(self):
        rc, log, p = self.run_main("main_slow_kill")
        self.assertEqual(rc, 0, p.stdout + p.stderr)
        self.assertIn("killing incentive_mm python (pid 200)", log)
        self.assertNotIn("may still be running", log)

    def test_a_bot_that_hands_over_is_still_exit_0(self):
        rc, log, p = self.run_main("main_handoff")
        self.assertEqual(rc, 0, p.stdout + p.stderr)
        self.assertIn("bot exited and handed its book over", log)

    def test_every_process_read_fills_what_wmi_cant_read(self):
        """THE COMMAND LINE WMI CAN'T READ (2026-12-17): the S4U bot's command line reads empty
        through WMI; Read-ProcRows fills it from the query-limited read (imm_proc_cmdline.ps1,
        exercised on a real process by test_imm_proc_cmdline)."""
        with open(SCRIPT, encoding="utf-8-sig") as f:
            s = f.read()
        self.assertIn(". (Join-Path $PSScriptRoot 'imm_proc_cmdline.ps1')", s)
        body = s[s.index("function Read-ProcRows"):s.index("function Get-BotProcs")]
        self.assertIn("$rows = @(Add-QueryLimitedCommandLines $rows)", body)
        self.assertLess(s.index("imm_proc_cmdline.ps1')"), s.index("function Read-ProcRows"))
        # every bot read goes through it: no other Win32_Process read of command lines
        self.assertEqual(s.count("Get-CimInstance Win32_Process -Filter $Filter"), 1)

    def test_the_mirrors_start_outside_the_run_the_tests_call(self):
        with open(SCRIPT, encoding="utf-8-sig") as f:
            s = f.read()
        body = s[s.index("function Invoke-Restart {"):s.index("if ($LibraryOnly) { return }")]
        self.assertNotIn("Start-MirrorRestarts", body)
        tail = s[s.index("if ($LibraryOnly) { return }"):]
        self.assertLess(tail.index("Start-MirrorRestarts"), tail.index("Invoke-Restart"))


if __name__ == "__main__":
    unittest.main()
