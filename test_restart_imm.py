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
$global:Unkillable = @()        # pids Stop-Process cannot end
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
$global:FailReads = 0           # process reads that fail (WMI busy) before they work again
$global:EmptyReads = 0          # clean reads that miss a bot that is still up
$global:ChainFails = $false     # every chain read after the task stops fails
$global:TaskStopped = $false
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
    if ($global:ChainFails -and $global:TaskStopped) { $script:ProcReadFailed = $true; return @() }
    $script:ProcReadFailed = $false
    @($global:Procs | Sort-Object Rank)
}
function Get-BotProcs {
    if ($global:FailReads -gt 0) {
        $global:FailReads--; $script:ProcReadFailed = $true
        [void]$global:Events.Add("read-failed"); return @()
    }
    $script:ProcReadFailed = $false
    if ($global:EmptyReads -gt 0) { $global:EmptyReads--; [void]$global:Events.Add("read-empty"); return @() }
    @($global:Procs | Where-Object { $_.Rank -eq 3 })
}
function Stop-Process {
    param([int]$Id, [switch]$Force)
    Note-Hold 'kill'
    [void]$global:Events.Add("kill $Id")
    if ($global:Unkillable -contains $Id) { return }
    if ($global:SlowDeath.ContainsKey($Id)) { $global:Dying[$Id] = $global:SlowDeath[$Id]; return }
    foreach ($x in @($global:Procs | Where-Object { $_.ProcessId -eq $Id })) { $global:Procs.Remove($x) }
}
function Get-ScheduledTask { param($TaskName) [pscustomobject]@{ TaskName = $TaskName } }
function Stop-ScheduledTask {
    param($TaskName)
    Note-Hold 'stop-task'
    [void]$global:Events.Add("stop-task")
    $global:TaskStopped = $true
    if ($global:OtherHold) {
        [System.IO.File]::WriteAllText($HoldPath, '{"pid": 99999, "since": 1, "until": 2, "by": "restart_imm.ps1"}')
    }
    if ($global:StopSpawns) {
        [void]$global:Procs.Add($global:StopSpawns)
        [void]$global:Events.Add("spawn $($global:StopSpawns.ProcessId)")
        $global:StopSpawns = $null
    }
}
function Start-ScheduledTask {
    param($TaskName)
    Note-Hold 'start-task'
    [void]$global:Events.Add("start-task")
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
        [void]$global:Events.Add("spawn $($global:SpawnOnTick.ProcessId)")
        $global:SpawnOnTick = $null
    }
    $req = Join-Path $StatusDir 'restart_handoff_request.json'
    if ($global:HandsOver -and (Test-Path $req) -and $global:HandoverAfter -gt 0) {
        $global:HandoverAfter--
    } elseif ($global:HandsOver -and (Test-Path $req)) {
        $n = 0
        foreach ($b in @($global:Procs | Where-Object { $_.Rank -eq 3 -and $_.ProcessId -ne $global:RelaunchPid })) {
            $global:Procs.Remove($b)
            [void]$global:Events.Add("handover $($b.ProcessId)")
            Set-Content -Path (Join-Path $StatusDir 'restart_handoff.json') -Value '{}'
            $n++
        }
        if ($n -gt 0 -and $global:RelaunchAs) {
            [void]$global:Procs.Add($global:RelaunchAs)
            $global:RelaunchPid = $global:RelaunchAs.ProcessId
            [void]$global:Events.Add("relaunch $($global:RelaunchPid)")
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
        # a launcher no kill ends: the sweep refuses to start the task (exit 1)
        $global:Unkillable = @(100)
        [void]$global:Procs.Add((P 100 'powershell.exe' 0))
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
        self.assertLess(abs(h["since"] - time.time()), 120)
        self.assertAlmostEqual(h["until"] - h["since"], 600 + 300, places=2)

    def test_the_hold_goes_when_the_sweep_refuses_to_start_the_task(self):
        p = self.run_raw("stuck_launcher")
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
