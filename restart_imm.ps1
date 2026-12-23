# Windowed restart for the live IMM bot (Jack 2026-08-24: "always restart
# bot in the :45 - 1:05 timeframe, if there is an hourly temp market. since
# hourly temp isnt quoted" — window shifted later the same day, Jack:
# "actually shift to :50 - :05").
#
# WHY THE WINDOW. Hourly temp (KXTEMP<CITY>H) is the richest family in the
# feed and its quoting lives mid-hour: the program activates ~hh:11 and the
# close-anchored cutoff ends quoting ~hh:50 (close-10). Between :50 and the
# next :11 the family has nothing at risk, so a restart there is free;
# a mid-hour restart forfeits quoting minutes on the top pools and re-clears
# floors from scratch. The :50-:05 window IS that dead zone: at :50 the
# hour's quotes are at their cutoff-capped expiry (killing python does NOT
# cancel resting orders — they die server-side at TTL/cutoff), and a kill
# at :05 has the bot back ~:06, ahead of the ~:11 activation.
# Minute-of-hour is timezone-agnostic (ET is a whole-hour offset), so local
# clock minutes are exactly ET minutes.
#
# WHEN THE WINDOW APPLIES. Only while hourly temp is actually in play,
# detected from the bot's own state: selected_tickers in imm_state.json
# (rewritten every cycle) matching ^KXTEMP[A-Z]+H-. Temp absent (program
# hours over, family dark) -> restart immediately, nothing to protect.
# Bot process not running at all -> also immediately: a down bot quotes
# nothing, and waiting 40 minutes to revive it would be the expensive
# direction. Unreadable state with a live process fails toward WAITING.
#
# WHAT IT RESTARTS. Default: kill the incentive_mm.py python; the launcher
# (run_incentive_mm.ps1) relaunches it ~30s later with freshly imported
# code — the right tool after a sync-kl-main code pull. -Task: full
# scheduled-task bounce (stop task, sweep the surviving chain, start task) —
# REQUIRED when the launcher's $ProbeEnv changed: a python kill keeps the
# launcher's stale env (the 2026-08-01 gotcha), and Stop-ScheduledTask can
# orphan the python child (observed same day), hence the sweep. Since
# 2026-09-28 the task runs the launcher under a hidden wscript wrapper
# (run_incentive_mm_hidden.vbs -- the visible console was closed by accident
# and took the bot with it), so ending the task can orphan the LAUNCHER as
# well, and an orphaned launcher relaunches python 30s after the sweep, next
# to the fresh task's bot: two bots on one account. The sweep therefore
# takes the whole chain -- launcher, cmd shim, wrapper, python, in that
# order so nothing respawns mid-pass -- and refuses to start the task while
# any of it survives.
# -Now skips the window wait (emergencies).
#
# THE BOOK IS HANDED OVER, NOT CANCELLED (Jack 2026-10-01, "both"). Either
# mode used to kill python outright, so the next process cancelled every
# leftover order and rebuilt the book at the per-cycle placement cap: the
# 10/1 14:59Z -Task bounce cancelled 1,391 orders and the book was back only
# ~15:19Z. Now, with a bot running, the script drops
# run-logs\incentive-mm\restart_handoff_request.json and waits (up to
# -HandoffWaitSecs) for the bot to finish its cycle, hand its resting book
# over (restart_handoff.json, the same handoff a code-change exit makes) and
# exit; the relaunch adopts the book. -Task first kills the launcher chain
# (launcher, cmd shim, wrapper -- python keeps trading meanwhile) so nothing
# can relaunch python on the OLD env, then starts the task once python is
# gone. Default mode leaves the launcher alone, which relaunches python ~30s
# after the handoff exit. A bot that has not exited by the deadline is
# killed exactly as before (its relaunch cancels the leftovers). -NoHandoff
# restores the old hard kill.
#
# NO BOT IS KILLED BEFORE IT IS ASKED (2026-11-07). 01:53Z: a code-change
# exit had just handed its book over (restart_handoff.json) and its launcher
# was in the 30s relaunch sleep when -Task ran. No python was up, so the old
# check skipped the handover; the launcher relaunched python, that python
# took the handoff file, and the sweep after Stop-ScheduledTask killed it
# mid-adoption -- the fresh task's bot found no handoff and cancelled the
# book (5,449 orders, rebuilt by ~02:09Z). Now -Task kills the launcher
# chain FIRST whether or not a bot is up (so no relaunch can start), asks a
# bot that is up to hand over, and leaves a waiting restart_handoff.json for
# the fresh task's bot; and the sweep asks any bot python it finds (one the
# task's stop left, or one the watchdog started meanwhile) to hand over
# before it kills anything. -LibraryOnly loads the functions and stops (the
# tests dot-source the script that way; it never touches the bot).
#
# TWO BOTS (the mirror, Jack 2026-12-05, MIRROR_RUNBOOK.md). -Instance b
# restarts the mirror on the second account: task 'KL incentive_mm b',
# status dir and log run-logs\incentive-mm-b. Every process is matched to
# its bot (Get-ImmInstanceOf), so a restart of one never asks, kills or
# counts the other's chain. A restart that names no bot is a restart of
# both (THE MIRROR FOLLOWS, below): the mirror must stay A's copy, the same
# code and the same launcher env.
#
# THE RESTART HOLDS THE TASK (Jack 2026-12-06: "Yes, fix it"). From the
# moment -Task kills the launcher chain until it starts the task again, the
# task reads Ready by design, and both monitors read Ready as a dead
# launcher. The 15-minute watchdog (:09:43, :24:43, :39:43, :54:43 -- one run
# inside the :50-:54 landing window) started the task 10 s after this script
# stopped it (12/07 02:54:53Z, the mirror landing); the sweep then found that
# fresh chain and refused to start a second (exit 1: a false PROBLEM in
# kl_ship's landing). And imm_health_alert.py emailed "IMM DOWN: task Ready
# (launcher exited)" when its 5-minute probe fell in the ~25 s between the
# chain kill and the handoff request (11/27 19:55Z, 11/30 14:46Z, 12/06
# 23:20Z). So -Task writes restart_in_progress.json in the bot's status dir
# (its pid, when, and its deadline: the handoff wait plus
# $RestartHoldSlackSecs) before it kills anything, and removes it however it
# ends (finally: its exit 1 too). The watchdog leaves the task to the script
# while that pid lives (Get-RestartHold); the health alert reads a fresh one
# as a planned restart.
#
# A BOT THIS SHELL CANNOT SEE IS NEVER "NO BOT" (2026-12-16). Since 12/15 22:52Z the task runs
# S4U (the boot trigger) and its chain starts in session 0, where a normal PowerShell lists its
# processes but reads every command line empty. kl_ship's landing of e9341b8 (12/16 13:52:54Z)
# ran this script, which found "no incentive_mm process", exited 0 -- and the bot ran the old
# code. The bot now grants its own user read and stop on its chain at every live start
# (imm_proc_access.py), which makes it visible here again; and this script no longer takes a
# miss for an answer. With no bot python in the read, while some python's command line reads
# empty and the bot's heartbeat (status_incentive_mm.json updated_at) is under
# $HeartbeatFreshSecs old, it refuses (exit 1) before touching anything, in either mode. With
# nothing hidden, or a stale heartbeat, "no bot" is believed as before (a relaunch gap, a dead
# bot: the launcher and the watchdog's job). And a hard kill is checked: a bot python still up
# after its kill is exit 1, never a quiet exit 0.
# THE COMMAND LINE WMI CAN'T READ (Jack 2026-12-17: "Build it"). Measured after the grant went
# live (12/16 20:51Z): this shell may now stop the bot, but WMI still reads its command line
# empty -- the bot runs above this shell's integrity level, which no permission entry lifts.
# Every process read now fills an empty chain command line from a query-limited read
# (imm_proc_cmdline.ps1, the read psutil makes), so the bot is visible here again; what still
# reads empty after that is refused as above. Off: IMM_CMDLINE_FALLBACK=0.
#
# A RESTART THAT CANNOT FINISH NEVER BOUNCES THE BOT (2026-12-17). kl_ship's window batch 10a02f5
# changed the launcher's env and ran -Task from a normal shell at 17:50:26Z. Stop-Process ended
# nothing: launcher 185208 was "killed" in all four passes, its cmd shim and the wrapper too. The
# script logged "launcher chain survived its sweep; no handoff -- hard bounce", stopped the task,
# and its sweep then asked each bot python it found to hand over -- under the launcher it could
# not stop, which relaunched each one on the OLD env. Three bots were asked (17:53:19Z, 17:56:40Z,
# 18:01:55Z) and each handed its book over and stopped (17:55:52Z, 18:01:06Z, 18:06:56Z by the
# bot's log; every order kept each time); the launcher change never went live and the task was
# left Ready over an orphan chain. The run itself ended at 18:02:08Z without a last line: the
# session whose kl_ship had started it stopped that command, and the script died with it (its
# handoff request stayed behind, which is what the third bot obeyed).
# WHY THE KILL FAILED (MEASURED 12/17, on the live chain's handles and on throwaway processes
# given the same access): a normal shell may open the S4U chain to TERMINATE it but not to QUERY
# it -- though the bot's access entry grants both, which is the pattern of the integrity rule (a
# chain above the shell's level; inferred, its token can't be read from here) -- and Windows
# PowerShell 5.1's Stop-Process is refused there: "Access is denied", silent under this script's
# SilentlyContinue, while [Diagnostics.Process]::Kill() and pwsh 7's Stop-Process end the same
# process. An elevated shell's Stop-Process works (Jack's run of 21:59:32Z: started 22:03:43Z).
# So: (1) THE LAUNCHER DIES FIRST, AND ALONE. Nothing else is touched until a process read shows
# it gone. Still listed after $LauncherKillTries kills, the script logs one line -- Stop-Process's
# own error and the elevated command -- and exits $ExitNeedsElevation: no shim or wrapper killed,
# the task not stopped, no bot asked. Reads that fail that long refuse the same way (exit 1).
# -NoHandoff takes the same first step. (2) The sweep after the task's stop never asks a bot to
# hand over while a launcher it has just killed is still listed. kl_ship reads the exit code and
# says the launcher change is not live, with the command.
#
# THE KILL ASKS FOR NO MORE THAN IT NEEDS (Jack 2026-12-22: "Why always need elevated command? How
# to not need it anymore", then "Yes"). Since 12/18 every -Task from a normal shell ended in the
# refusal above and an elevated run by hand (5 refusals to 12/22). Every kill here is now
# [Diagnostics.Process]::Kill() (Invoke-ProcessKill): it opens the process to TERMINATE it and for
# nothing else, which the live chain grants this user's normal shell (MEASURED 12/22 on all four
# of its processes, handles opened and closed; on a throwaway process given that same access
# Stop-Process was refused and Kill() ended it). The refusal stays for a chain that has not granted
# even that (IMM_CHAIN_ACCESS=0, or one whose bot has not started yet): exit 5, the elevated command.
# The start needs no elevation either (MEASURED 12/22: a normal shell started 'KL imm boot-probe',
# S4U and Limited like the bot's task; it ran in session 0 and ended with 0).
# A START THAT DID NOT START IS NOT A RESTART (same day). -Task logged "started" whatever
# Start-ScheduledTask did, silent under SilentlyContinue, with the old chain already stopped. It now
# reads the task until it says Running; one that has not in $StartWaitSecs is exit 1 and one line:
# the bot is DOWN, and the elevated command that starts it.

param(
    [switch]$Task,
    [switch]$Now,
    # the old hard kill: no handoff request, the relaunch cancels the book
    [switch]$NoHandoff,
    # load the functions and return: test_restart_imm.py dot-sources the
    # script this way and never reaches anything that touches the bot
    [switch]$LibraryOnly,
    # how long to wait for the bot to finish its cycle, hand over and exit
    [int]$HandoffWaitSecs = 600,
    [int]$HandoffGoneReads = 3,
    # Parameterized ONLY so a throwaway task can exercise -Task safely;
    # production callers pass nothing (same convention as the watchdog).
    [string]$TaskName = 'KL incentive_mm',
    # which bot (TWO BOTS, above): "a" today's, "b" the mirror
    [ValidatePattern('^[a-z]$')]
    [string]$Instance = 'a'
)

$ErrorActionPreference = 'SilentlyContinue'
$Repo = 'C:\Users\jackd\Documents\KL'
. (Join-Path $PSScriptRoot 'imm_proc_cmdline.ps1')    # THE COMMAND LINE WMI CAN'T READ
$Instance = $Instance.ToLower()
$SelfPath = $PSCommandPath
$StatusDir = Join-Path $Repo ('run-logs\incentive-mm' + $(if ($Instance -eq 'a') { '' } else { "-$Instance" }))
if ($Instance -ne 'a' -and -not $PSBoundParameters.ContainsKey('TaskName')) { $TaskName = "KL incentive_mm $Instance" }
$LogPath = Join-Path $StatusDir 'restart-imm.log'
# THE RESTART HOLDS THE TASK: the hold's deadline is the handoff wait plus
# this, for the chain kill before it and the stop and sweep after it
$RestartHoldSlackSecs = 300
# A BOT THIS SHELL CANNOT SEE: a heartbeat this fresh says the bot is running
$HeartbeatFreshSecs = 180
# A RESTART THAT CANNOT FINISH NEVER BOUNCES THE BOT: kills the launcher gets before the script
# refuses, and the exit code of that refusal (kl_ship.py RESTART_NEEDS_ELEVATION is the same number)
$LauncherKillTries = 3
$ExitNeedsElevation = 5
# A START THAT DID NOT START IS NOT A RESTART: how long the task gets to read Running
$StartWaitSecs = 30
New-Item -ItemType Directory -Force $StatusDir | Out-Null

# LOG LINES A READER CANNOT BLOCK (Jack 2026-12-05: "Yes, fix the logs", then
# "fix the other 29 scripts' logs too"). Add-Content's open is refused while
# Git Bash's tail -F follows the log (Claude sessions watch logs with it): the
# line fails "being used by another process" and is lost. This opens the log
# for append only, sharing read, write and delete, so a reader never blocks
# it, and Windows puts each write at the end of the file, so writers sharing
# one log (a crypto fleet's launcher-guard.log) never overwrite each other's
# lines. A busy file gets 5 tries over a second; it never throws. Every
# tracked KL script that writes a log carries this same copy;
# test_ps_log_lines.py keeps the copies identical and fails on Add-Content.
function Add-LogLine([string]$Path, [string]$Line) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Line + "`r`n")
    for ($try = 1; $try -le 5; $try++) {
        try {
            $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
            $rights = [Security.AccessControl.FileSystemRights]::AppendData
            $share = [IO.FileShare]'ReadWrite, Delete'
            if ($PSVersionTable.PSEdition -eq 'Core') {
                # pwsh 7: FileStream has no constructor taking rights
                $fs = [IO.FileSystemAclExtensions]::Create([IO.FileInfo]::new($full),
                    [IO.FileMode]::Append, $rights, $share, 4096, [IO.FileOptions]::None, $null)
            } else {
                $fs = [IO.FileStream]::new($full, [IO.FileMode]::Append, $rights, $share,
                    4096, [IO.FileOptions]::None)
            }
            try { $fs.Write($bytes, 0, $bytes.Length) } finally { $fs.Dispose() }
            return
        } catch {
            [Threading.Thread]::Sleep(200)
        }
    }
}

function Write-RLog([string]$Message) {
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ssZ')
    Add-LogLine $LogPath "$stamp $Message"
    Write-Host $Message
}

# WHICH BOT A PROCESS IS (the mirror, 2026-12-05). Two IMM chains can run
# side by side: "a", today's bot, whose command lines are unchanged, and a
# mirror on its own account ("b"), whose launcher runs with "-Instance b",
# its python with "--instance b", under run_incentive_mm_b_hidden.vbs.
# Returns the bot's letter, or '' for a process of neither chain. Kept
# identical in restart_imm.ps1 and watchdog_imm_guard.ps1 by
# test_imm_chain_instance.py.
function Get-ImmInstanceOf([string]$Name, [string]$CommandLine) {
    $cl = [string]$CommandLine
    if ($Name -like 'python*' -and $cl -like '*incentive_mm.py*') {
        if ($cl -match '\s--instance[\s=]+([a-z])\b') { return $Matches[1].ToLower() }
        return 'a'
    }
    if ($Name -in @('powershell.exe', 'pwsh.exe') -and $cl -like '*run_incentive_mm.ps1*') {
        if ($cl -match '\s-Instance[\s:]+([a-z])\b') { return $Matches[1].ToLower() }
        return 'a'
    }
    if ($Name -eq 'wscript.exe') {
        if ($cl -like '*run_incentive_mm_hidden.vbs*') { return 'a' }
        if ($cl -match 'run_incentive_mm_([a-z])_hidden\.vbs') { return $Matches[1].ToLower() }
    }
    return ''
}

# A FAILED PROCESS READ IS NEVER "NO BOT" (2026-12-10, Jack: "Yes, fix all three").
# This script runs under ErrorActionPreference SilentlyContinue, so a
# Get-CimInstance that errors (WMI busy, a RAM-starved box) returned nothing --
# read as "no bot". At 17:50:30Z the handoff wait asked the bot to hand over,
# ended 18 s later on such a read with the bot still in its shutdown, logged
# "still running after 600 s" and killed it (the handoff file was already
# written 11 s before, so the relaunch adopted all 4,802 orders: luck). The
# same empty read could skip a restart ("nothing to kill") or let the sweep
# start the task beside a live bot. Every read now goes through Read-ProcRows:
# 3 tries 1 s apart, the error logged, and $script:ProcReadFailed set when all
# fail -- each caller then keeps waiting, retries or refuses (never "gone").
$script:ProcReadFailed = $false
$script:HandoffLeft = @()     # the asked bot pids still up when Invoke-BotHandoff gave up

function Read-ProcRows([string]$Filter) {
    $err = ''
    for ($try = 1; $try -le 3; $try++) {
        try {
            $rows = @(Get-CimInstance Win32_Process -Filter $Filter -ErrorAction Stop)
            $script:ProcReadFailed = $false
            # THE COMMAND LINE WMI CAN'T READ: an S4U chain's, filled from a query-limited read
            if (Get-Command Add-QueryLimitedCommandLines -ErrorAction SilentlyContinue) {
                $rows = @(Add-QueryLimitedCommandLines $rows)
            }
            return $rows
        } catch {
            $err = "$($_.Exception.Message)".Trim()
            if ($try -lt 3) { Start-Sleep -Seconds 1 }
        }
    }
    $script:ProcReadFailed = $true
    Write-RLog "! process read failed 3 times ($err); no decision is taken on it"
    return @()
}

function Get-BotProcs {
    @(Read-ProcRows "Name like '%python%'" |
      Where-Object { (Get-ImmInstanceOf $_.Name $_.CommandLine) -eq $Instance })
}

function Get-ImmChain {
    # Every live process of the bot chain, in kill order: the launcher
    # powershell (rank 0: it relaunches python, so it dies first), the cmd
    # shim it runs python through (1), the hidden wscript wrapper (2), the
    # bot python (3). Matched on command lines -- a launcher inside its 30s
    # relaunch sleep has no python child to walk up from -- plus each bot
    # python's parent cmd. Never a process in this script's own ancestry,
    # and never one of the other bot's chain (TWO BOTS).
    $procs = @(Read-ProcRows ("Name like '%python%' or " +
        "Name = 'cmd.exe' or Name = 'powershell.exe' or Name = 'pwsh.exe' or " +
        "Name = 'wscript.exe'"))
    $byId = @{}
    foreach ($p in $procs) { $byId[[int]$p.ProcessId] = $p }
    $mine = @()
    $cur = $PID
    for ($i = 0; $i -lt 8 -and $cur; $i++) {
        $mine += $cur
        $me = Get-CimInstance Win32_Process -Filter "ProcessId=$cur"
        if (-not $me) { break }
        $cur = [int]$me.ParentProcessId
    }
    $rank = @{}
    foreach ($p in $procs) {
        if ((Get-ImmInstanceOf $p.Name $p.CommandLine) -ne $Instance) { continue }
        if ($p.Name -like 'python*') {
            $rank[[int]$p.ProcessId] = 3
            $parent = $byId[[int]$p.ParentProcessId]
            if ($parent -and $parent.Name -eq 'cmd.exe') { $rank[[int]$parent.ProcessId] = 1 }
        } elseif ($p.Name -in @('powershell.exe', 'pwsh.exe')) {
            $rank[[int]$p.ProcessId] = 0
        } elseif ($p.Name -eq 'wscript.exe') {
            $rank[[int]$p.ProcessId] = 2
        }
    }
    foreach ($m in $mine) { $rank.Remove([int]$m) }
    $rank.GetEnumerator() | Sort-Object Value | ForEach-Object {
        [pscustomobject]@{ ProcessId = $_.Key; Name = $byId[$_.Key].Name; Rank = $_.Value }
    }
}

function Get-HeartbeatAgeSecs {
    # Seconds since the bot's last cycle stamped status_incentive_mm.json (updated_at, every
    # cycle); $null when the file or its stamp can't be read. Opened sharing write and delete:
    # the bot replaces the file every cycle and a reader must never block that.
    $f = Join-Path $StatusDir 'status_incentive_mm.json'
    $text = $null
    for ($try = 1; $try -le 3 -and $null -eq $text; $try++) {
        try {
            $fs = [IO.File]::Open($f, [IO.FileMode]::Open, [IO.FileAccess]::Read,
                                  [IO.FileShare]'ReadWrite, Delete')
            try { $text = (New-Object IO.StreamReader($fs)).ReadToEnd() } finally { $fs.Dispose() }
        } catch {
            if (-not (Test-Path $f)) { return $null }
            [Threading.Thread]::Sleep(200)
        }
    }
    # -match (not -notmatch) is what fills $Matches
    if ($null -eq $text -or -not ($text -match '"updated_at"\s*:\s*"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)"')) {
        return $null
    }
    $styles = [Globalization.DateTimeStyles]::AssumeUniversal -bor [Globalization.DateTimeStyles]::AdjustToUniversal
    $at = [datetime]::ParseExact($Matches[1], "yyyy-MM-dd'T'HH:mm:ss'Z'",
                                 [Globalization.CultureInfo]::InvariantCulture, $styles)
    return [int][math]::Round(((Get-Date).ToUniversalTime() - $at).TotalSeconds)
}

function Get-UnreadablePythons {
    # python processes whose command line this shell can't read (an S4U chain's, from a
    # normal PowerShell)
    @(Read-ProcRows "Name like '%python%'" | Where-Object { -not [string]$_.CommandLine })
}

function Get-UnseenBotWhy {
    # A BOT THIS SHELL CANNOT SEE IS NEVER "NO BOT" (above). Called when the process read found
    # no bot python: the reason to refuse, or $null when nothing is hidden or the heartbeat is
    # old (the bot really is down, or between its exit and the launcher's relaunch).
    $age = Get-HeartbeatAgeSecs
    if ($null -eq $age -or $age -gt $HeartbeatFreshSecs) { return $null }
    $hidden = @(Get-UnreadablePythons)
    if ($script:ProcReadFailed -or $hidden.Count -eq 0) { return $null }
    return ("! no incentive_mm python is visible from this shell, but the bot's heartbeat " +
            "(status_incentive_mm.json) is $age s old and python pid " +
            (($hidden | ForEach-Object { $_.ProcessId }) -join ',') + " has a command line this " +
            "shell can't read, through WMI or the query-limited read (imm_proc_cmdline.ps1): its " +
            "task runs S4U above this shell's integrity, and the chain has not granted this user " +
            "access (a chain that has just started, or IMM_CHAIN_ACCESS=0 / " +
            "IMM_CMDLINE_FALLBACK=0). Nothing was restarted. Run this from an elevated PowerShell.")
}

function Test-InWindow {
    $m = (Get-Date).Minute
    return ($m -ge 50) -or ($m -le 5)
}

function Test-HourlyTempLive {
    # Unreadable state while a bot is running -> $true (fail toward the
    # window: waiting costs at most ~40 min; a mid-hour restart on live
    # temp costs the top pools). Missing file -> $false (bot never ran
    # here; nothing to protect).
    $stateFile = Join-Path $StatusDir 'imm_state.json'
    if (-not (Test-Path $stateFile)) { return $false }
    try {
        $state = Get-Content $stateFile -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        return @($state.selected_tickers | Where-Object { $_ -match '^KXTEMP[A-Z]+H-' }).Count -gt 0
    } catch {
        return $true
    }
}

function Invoke-BotHandoff {
    # Ask the running bot (pids $Pids) to hand its book over and exit (THE BOOK
    # IS HANDED OVER, above). $true once none of $Pids is left; $false when the
    # request could not be written or one of them is still running at the
    # deadline -- $script:HandoffLeft then names those, and the caller kills
    # them as before. The request is written atomically (temp file + rename)
    # and removed again either way.
    #
    # THE ASKED BOT, NEVER ITS RELAUNCH (2026-12-10). The wait used to end on
    # "no bot python at all". Without -Task the launcher stays up and starts a
    # fresh python ~10 s after the handoff exit, and that python adopts the
    # book. 17:50:30Z: the wait saw the gap, but its re-check a moment later
    # found the relaunch, logged "still running after 600 s" and killed it
    # (pid 143448, before it took the handoff file: luck). 6b6ddea then made
    # the wait need 3 empty reads in a row, which the 10 s gap never gives:
    # 19:50:15Z the wait ran the full 600 s and killed the relaunch (pid
    # 136000) ten minutes after it had adopted 4,586 orders, so the next
    # relaunch cancelled them all. Now the wait follows the pids it asked: a
    # new pid is the relaunch, and only an asked pid is ever killed.
    param([int[]]$Pids = @())
    $Pids = @($Pids | Where-Object { $_ })
    $script:HandoffLeft = @($Pids)
    if ($Pids.Count -eq 0) {
        Write-RLog "! handoff: no bot pid to ask; falling back to the hard kill"
        return $false
    }
    $req = Join-Path $StatusDir 'restart_handoff_request.json'
    $tmp = "$req.tmp"
    $ts = ([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0).ToString(
        'F3', [Globalization.CultureInfo]::InvariantCulture)
    Set-Content -Path $tmp -Value ('{"ts": ' + $ts + ', "by": "restart_imm.ps1"}') -Encoding Ascii
    Move-Item -Path $tmp -Destination $req -Force
    if (-not (Test-Path $req)) {
        Write-RLog "! handoff: could not write $req; falling back to the hard kill"
        return $false
    }
    $ids = ($Pids -join ',')
    Write-RLog "handoff: asked the bot (pid $ids) to hand its book over and exit; waiting up to $HandoffWaitSecs s"
    $t0 = Get-Date
    $deadline = $t0.AddSeconds($HandoffWaitSecs)
    # gone = $HandoffGoneReads clean reads in a row with none of $Pids up (a
    # failed read counts as still running; another bot pid is the relaunch)
    $gone = 0
    while ((Get-Date) -lt $deadline) {
        $up = @(Get-BotProcs | Where-Object { $Pids -contains [int]$_.ProcessId })
        if ($script:ProcReadFailed) { $gone = 0 }
        elseif ($up.Count -gt 0) { $gone = 0; $script:HandoffLeft = @($up | ForEach-Object { [int]$_.ProcessId }) }
        else { $gone++ }
        if ($gone -ge $HandoffGoneReads) { $script:HandoffLeft = @(); break }
        Start-Sleep -Seconds 2
    }
    Remove-Item -Path $req -ErrorAction SilentlyContinue
    $waited = [int][math]::Round(((Get-Date) - $t0).TotalSeconds)
    if ($gone -lt $HandoffGoneReads) {
        Write-RLog ("! handoff: bot still running after $waited s (the wait is $HandoffWaitSecs s); " +
                    "killing pid " + ($script:HandoffLeft -join ',') +
                    " (its relaunch cancels the leftover orders)")
        return $false
    }
    $relaunch = @(Get-BotProcs | Where-Object { $Pids -notcontains [int]$_.ProcessId } |
                  ForEach-Object { [int]$_.ProcessId })
    $after = if ($relaunch.Count -gt 0) { "; relaunch already up (pid " + ($relaunch -join ',') + ")" } else { '' }
    if (Test-Path (Join-Path $StatusDir 'restart_handoff.json')) {
        Write-RLog "handoff: bot exited and handed its book over (restart_handoff.json)$after"
    } elseif ($relaunch.Count -gt 0) {
        Write-RLog "handoff: bot exited; restart_handoff.json already gone (the relaunch took it, or there was none)$after"
    } else {
        Write-RLog "handoff: bot exited WITHOUT a handoff (its exit cancelled the book)"
    }
    return $true
}

$script:LauncherLeft = @()        # launchers Stop-SupervisorChain could not stop; $null = not known
$script:LauncherKillError = ''    # what the kill said about the last one it could not stop
$script:LauncherKills = 0         # kill passes the launcher got

function Invoke-ProcessKill([int]$Id) {
    # THE KILL ASKS FOR NO MORE THAN IT NEEDS (above): never Stop-Process here
    [Diagnostics.Process]::GetProcessById($Id).Kill()
}

function Stop-ChainProcess([int]$Id) {
    # The kill of one chain process; '' when it raised nothing, else its error on one line (a
    # refused kill was silent on 12/17: "Access is denied" on every process of the chain, unseen).
    # No decision is taken on the text: a process is gone when a process read no longer lists it.
    try { Invoke-ProcessKill $Id; return '' }
    catch { return ("$($_.Exception.GetBaseException().Message)" -replace '\s+', ' ').Trim() }
}

function Stop-SupervisorChain {
    # Kill the launcher chain -- launcher, cmd shim, wrapper: every rank under the bot python;
    # $true once a read that worked lists none of it.
    # THE LAUNCHER DIES FIRST, AND ALONE (A RESTART THAT CANNOT FINISH NEVER BOUNCES THE BOT,
    # above): the shim and the wrapper are not touched until a read shows no launcher. One still
    # listed after $LauncherKillTries kills ends it: $false, $script:LauncherLeft names it and
    # nothing else was killed. $script:LauncherLeft is $null when four reads in a row failed (the
    # launcher is not known to be gone) and empty when the launcher is gone, whatever is returned.
    $script:LauncherLeft = @()
    $script:LauncherKillError = ''
    $script:LauncherKills = 0
    $failed = 0
    $sup = @()
    while ($true) {
        $sup = @(Get-ImmChain | Where-Object { $_.Rank -lt 3 })
        if ($script:ProcReadFailed) {
            $failed++
            if ($failed -ge 4) { $script:LauncherLeft = $null; return $false }
            Start-Sleep -Seconds 2
            continue
        }
        $failed = 0
        $launchers = @($sup | Where-Object { $_.Rank -eq 0 })
        if ($launchers.Count -eq 0) { break }
        if ($script:LauncherKills -ge $LauncherKillTries) {
            $script:LauncherLeft = @($launchers)
            return $false
        }
        $script:LauncherKills++
        foreach ($p in $launchers) {
            Write-RLog "  killing $($p.Name) (pid $($p.ProcessId))"
            $err = Stop-ChainProcess ([int]$p.ProcessId)
            if ($err) { $script:LauncherKillError = $err }
        }
        Start-Sleep -Seconds 2
    }
    # no launcher is left to relaunch python: the shim and the wrapper, in up to four passes
    for ($pass = 1; $pass -le 4; $pass++) {
        if (-not $script:ProcReadFailed) {
            if ($sup.Count -eq 0) { return $true }
            foreach ($p in $sup) {
                Write-RLog "  killing $($p.Name) (pid $($p.ProcessId))"
                [void](Stop-ChainProcess ([int]$p.ProcessId))
            }
        }
        Start-Sleep -Seconds 2
        $sup = @(Get-ImmChain | Where-Object { $_.Rank -lt 3 })
    }
    if ($script:ProcReadFailed) { $script:LauncherLeft = $null; return $false }
    $script:LauncherLeft = @($sup | Where-Object { $_.Rank -eq 0 })
    return ($sup.Count -eq 0)
}

function Get-ElevatedCommand {
    # the command to run from an elevated PowerShell: this script, -Task, for this bot
    $cmd = "powershell -NoProfile -ExecutionPolicy Bypass -File `"$SelfPath`" -Task"
    if ($Instance -ne 'a') { $cmd += " -Instance $Instance" }
    return $cmd
}

function Get-LauncherRefusal {
    # the one line of A RESTART THAT CANNOT FINISH NEVER BOUNCES THE BOT, for the launchers in
    # $Left; $TaskStopped says which side of the task's stop it was found on
    param($Left, [bool]$TaskStopped)
    $who = (@($Left) | ForEach-Object { "$($_.Name) (pid $($_.ProcessId))" }) -join ', '
    $said = 'the kill raised no error'
    if ($script:LauncherKillError) { $said = "the kill said: $($script:LauncherKillError)" }
    $touched = ("nothing else was touched: '$TaskName' was not stopped, no bot was asked to " +
                "hand over, nothing of the chain but the launcher was sent a kill")
    if ($TaskStopped) {
        $touched = ("'$TaskName' is stopped and is NOT started (it would duplicate the bot); " +
                    "no bot was asked to hand over under that launcher")
    }
    return ("! NOT RESTARTED: this shell cannot stop the launcher $who -- still listed after its " +
            "kill ($said). So $touched. A bot that exits under that launcher is relaunched on its " +
            "OLD env: the launcher change is not live. Run this from an ELEVATED PowerShell: " +
            (Get-ElevatedCommand))
}

function Start-TaskChecked {
    # A START THAT DID NOT START IS NOT A RESTART (above). '' once the task reads Running, else why
    # not. Asked once: a second start could only add a second chain.
    $said = 'Start-ScheduledTask raised no error'
    try { Start-ScheduledTask -TaskName $TaskName -ErrorAction Stop }
    catch { $said = 'Start-ScheduledTask said: ' + ("$($_.Exception.Message)" -replace '\s+', ' ').Trim() }
    $state = ''
    for ($t = 0; $t -lt $StartWaitSecs; $t += 2) {
        $state = [string](Get-ScheduledTask -TaskName $TaskName).State
        if ($state -eq 'Running') { return '' }
        Start-Sleep -Seconds 2
    }
    if (-not $state) { $state = 'unreadable' }
    return "its state is $state after $StartWaitSecs s; $said"
}

function Set-RestartHold {
    # THE RESTART HOLDS THE TASK (above). Written atomically (temp file +
    # rename, like the handoff request); $true once it is there.
    $hold = Join-Path $StatusDir 'restart_in_progress.json'
    $tmp = "$hold.tmp"
    $inv = [Globalization.CultureInfo]::InvariantCulture
    $since = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
    $until = $since + $HandoffWaitSecs + $RestartHoldSlackSecs
    $taskJson = $TaskName.Replace('\', '\\').Replace('"', '\"')
    Set-Content -Path $tmp -Encoding Ascii -Value ('{"pid": ' + $PID +
        ', "since": ' + $since.ToString('F3', $inv) + ', "until": ' + $until.ToString('F3', $inv) +
        ', "by": "restart_imm.ps1", "task": "' + $taskJson + '"}')
    Move-Item -Path $tmp -Destination $hold -Force
    return (Test-Path $hold)
}

function Clear-RestartHold {
    # This run's hold goes; another run's (a second restart that wrote its
    # own since) stays.
    $hold = Join-Path $StatusDir 'restart_in_progress.json'
    if (-not (Test-Path $hold)) { return }
    try {
        $h = Get-Content -Path $hold -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
        if ([int]$h.pid -ne $PID) { return }
    } catch { }
    Remove-Item -Path $hold -Force -ErrorAction SilentlyContinue
}

function Invoke-TaskRestart {
    # -Task: bounce the scheduled task, the book handed over (see NO BOT IS
    # KILLED BEFORE IT IS ASKED, above), with the task held for the whole
    # bounce (THE RESTART HOLDS THE TASK); the hold goes however the bounce
    # ends, its exit 1 included.
    $t = Get-ScheduledTask -TaskName $TaskName
    if (-not $t) { Write-RLog "! task '$TaskName' not found"; exit 1 }
    if (-not (Set-RestartHold)) {
        Write-RLog ("! could not write the restart hold (restart_in_progress.json); " +
                    "the watchdog may start the task before this restart does")
    }
    try { Invoke-TaskBounce } finally { Clear-RestartHold }
}

function Invoke-TaskBounce {
    # the bounce itself, under Invoke-TaskRestart's hold
    $asked = @()          # bot pids already asked to hand over (asked once)
    # Launcher chain first and python left alone: the launcher would
    # relaunch python on the OLD env the moment it exits. Killing the
    # wrapper ends the task's own process, so the task falls back to Ready
    # -- and the watchdog still refuses to start it while python lives.
    # With no bot up the chain dies all the same: a launcher in its 30s
    # relaunch sleep would start a bot that takes the handoff file.
    $pending = Test-Path (Join-Path $StatusDir 'restart_handoff.json')
    if ($NoHandoff) {
        Write-RLog ("task restart: -NoHandoff -- stopping the launcher chain of '$TaskName' " +
                    "(no handover: the sweep kills the bot)")
    } else {
        Write-RLog ("task restart: handing over -- stopping the launcher chain " +
                    "of '$TaskName'; the bot trades on until it hands over")
    }
    # A RESTART THAT CANNOT FINISH NEVER BOUNCES THE BOT: the launcher goes first, in either
    # mode, and while it is up -- or not known to be gone -- the task is not stopped and no bot
    # is asked or killed
    $chainGone = Stop-SupervisorChain
    if ($null -eq $script:LauncherLeft) {
        Write-RLog ("! NOT RESTARTED: the process reads failed, so the launcher is not known to " +
                    "be stopped (its kill was sent $($script:LauncherKills) time(s)). Nothing else " +
                    "was touched: '$TaskName' was not stopped and no bot was asked to hand over. " +
                    "Run it again.")
        exit 1
    }
    if (@($script:LauncherLeft).Count -gt 0) {
        Write-RLog (Get-LauncherRefusal -Left $script:LauncherLeft -TaskStopped $false)
        exit $ExitNeedsElevation
    }
    if (-not $chainGone) {
        Write-RLog ("! the launcher is stopped but its cmd shim or wrapper is still listed; " +
                    "going on (nothing is left to relaunch python: the task's stop and the " +
                    "sweep take the rest)")
    }
    if (-not $NoHandoff) {
        $bots = @(Get-BotProcs | ForEach-Object { [int]$_.ProcessId })
        if ($bots.Count -gt 0) {
            $asked += $bots
            [void](Invoke-BotHandoff -Pids $bots)
        } elseif ($pending) {
            Write-RLog ("task restart: no bot up and a handoff waiting " +
                        "(restart_handoff.json) -- it stays for the fresh task's bot")
        }
    }
    Write-RLog "task restart: stopping '$TaskName'"
    Stop-ScheduledTask -TaskName $TaskName
    Start-Sleep -Seconds 2
    # Stop-ScheduledTask can leave the chain under the task's own process
    # alive -- the python child, still trading (2026-08-01), and under the
    # hidden wrapper the launcher itself, which would relaunch python next
    # to the fresh task's bot. Sweep it all before starting or two bots
    # collide on one account. A bot python found here may hold the book (a
    # handover it adopted), so unless -NoHandoff one not asked yet is asked
    # to hand over first, and killed only if it has not gone by the deadline.
    for ($pass = 1; $pass -le 4; $pass++) {
        $chain = @(Get-ImmChain)
        if ($script:ProcReadFailed) { Start-Sleep -Seconds 2; continue }
        if ($chain.Count -eq 0) { break }
        $swept = @()      # launchers this pass sent a kill
        foreach ($p in @($chain | Where-Object { $_.Rank -lt 3 })) {
            Write-RLog "  killing surviving $($p.Name) (pid $($p.ProcessId))"
            $err = Stop-ChainProcess ([int]$p.ProcessId)
            if ($p.Rank -eq 0) {
                $swept += [int]$p.ProcessId
                if ($err) { $script:LauncherKillError = $err }
            }
        }
        if ($swept.Count -gt 0) {
            # A RESTART THAT CANNOT FINISH NEVER BOUNCES THE BOT: a launcher was found after
            # the task's stop. No bot is asked to hand over (or killed) while one of them is
            # still listed -- it would relaunch each bot that exits on its OLD env, and this
            # loop asked the next one (12/17: three in a row). A read that fails is another pass.
            Start-Sleep -Seconds 2
            $still = @(Get-ImmChain | Where-Object { $_.Rank -eq 0 -and $swept -contains [int]$_.ProcessId })
            if ($script:ProcReadFailed) { continue }
            if ($still.Count -gt 0) { break }
        }
        $new = @($chain | Where-Object { $_.Rank -eq 3 -and $asked -notcontains [int]$_.ProcessId })
        if ($new.Count -gt 0 -and -not $NoHandoff) {
            $newIds = @($new | ForEach-Object { [int]$_.ProcessId })
            $asked += $newIds
            if (Invoke-BotHandoff -Pids $newIds) { continue }
        }
        foreach ($p in @(Get-ImmChain | Where-Object { $_.Rank -eq 3 })) {
            Write-RLog "  killing surviving $($p.Name) (pid $($p.ProcessId))"
            [void](Stop-ChainProcess ([int]$p.ProcessId))
        }
        Start-Sleep -Seconds 2
    }
    $left = @(Get-ImmChain)
    if ($script:ProcReadFailed) {
        Write-RLog ("! could not read the processes after the sweep; NOT starting '$TaskName' -- " +
                    "a bot may still be up and the fresh task would duplicate it")
        exit 1
    }
    $launchersLeft = @($left | Where-Object { $_.Rank -eq 0 })
    if ($launchersLeft.Count -gt 0) {
        Write-RLog (Get-LauncherRefusal -Left $launchersLeft -TaskStopped $true)
        exit $ExitNeedsElevation
    }
    if ($left.Count -gt 0) {
        Write-RLog ("! bot chain still alive after the sweep (pid " +
                    (($left | ForEach-Object { $_.ProcessId }) -join ',') +
                    "); NOT starting '$TaskName' -- it would duplicate the bot")
        exit 1
    }
    $why = Start-TaskChecked
    if ($why) {
        $book = ''
        if (Test-Path (Join-Path $StatusDir 'restart_handoff.json')) {
            $book = ' Its book waits in restart_handoff.json for the next bot.'
        }
        Write-RLog ("! THE BOT IS DOWN: '$TaskName' did not start ($why). The old chain is stopped " +
                    "and nothing is trading.$book Run this from an ELEVATED PowerShell: " +
                    "Start-ScheduledTask -TaskName '$TaskName'")
        exit 1
    }
    Write-RLog "task restart: '$TaskName' started (fresh launcher env + code)"
}

function Start-MirrorRestarts {
    # THE MIRROR FOLLOWS (2026-12-05). While the mirror runs it must stay
    # A's copy -- the same code, the same launcher env ("full mirror") --
    # so a restart that names no bot restarts both: this run handles A, and
    # for each mirror whose task is registered and not Disabled the same
    # script starts again, detached, with the same switches and -Instance
    # <letter>: its own window wait, handover and log
    # (run-logs\incentive-mm-<letter>\restart-imm.log). -Instance or
    # -TaskName names one bot, and then nothing follows. Returns the
    # letters started.
    param($Bound)
    $started = @()
    if ($Instance -ne 'a' -or $Bound.ContainsKey('Instance') -or $Bound.ContainsKey('TaskName')) {
        return $started
    }
    foreach ($m in @('b')) {
        $mt = Get-ScheduledTask -TaskName "KL incentive_mm $m" -ErrorAction SilentlyContinue
        if (-not $mt -or [string]$mt.State -eq 'Disabled') { continue }
        $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$SelfPath`"", '-Instance', $m)
        if ($Task) { $argList += '-Task' }
        if ($Now) { $argList += '-Now' }
        if ($NoHandoff) { $argList += '-NoHandoff' }
        if ($Bound.ContainsKey('HandoffWaitSecs')) { $argList += @('-HandoffWaitSecs', "$HandoffWaitSecs") }
        $mp = Start-Process -FilePath 'powershell.exe' -ArgumentList $argList -WindowStyle Hidden -PassThru
        if ($mp) {
            Write-RLog ("mirror ${m}: the same restart started for 'KL incentive_mm $m' " +
                        "(pid $($mp.Id); log run-logs\incentive-mm-$m\restart-imm.log)")
            $started += $m
        } else {
            Write-RLog "! mirror ${m}: could not start its restart; run restart_imm.ps1 -Instance $m"
        }
    }
    return $started
}

function Invoke-Restart {
    # This script's own run, after the mirrors start (-LibraryOnly stops before both; the tests
    # run it with every process, task and sleep call simulated).
    $procs = Get-BotProcs
    if ($script:ProcReadFailed) {
        Write-RLog "! could not read the processes; nothing done (run it again)"
        exit 1
    }
    if ($procs.Count -eq 0) {
        # A BOT THIS SHELL CANNOT SEE IS NEVER "NO BOT": refused in either mode, before -Task
        # touches the task (it would stop it without the handoff and start it beside a chain
        # it can't see)
        $why = Get-UnseenBotWhy
        if ($why) { Write-RLog $why; exit 1 }
    }
    if ($procs.Count -eq 0 -and -not $Task) {
        Write-RLog ("no incentive_mm process found - nothing to kill; the " +
                    "launcher relaunches a crashed bot itself and the watchdog " +
                    "revives a dead task (or re-run with -Task to bounce the task)")
        exit 0
    }

    if (-not $Now -and $procs.Count -gt 0 -and (Test-HourlyTempLive) -and -not (Test-InWindow)) {
        $now = Get-Date
        $target = $now.Date.AddHours($now.Hour).AddMinutes(50)
        $waitSecs = [int]([math]::Ceiling(($target - $now).TotalSeconds))
        Write-RLog ("hourly temp in play (imm_state.json) and outside the " +
                    ":50-:05 window - waiting $waitSecs s until " +
                    $target.ToString('HH:mm') + " (use -Now to skip)")
        Start-Sleep -Seconds $waitSecs
    }

    if ($Task) {
        Invoke-TaskRestart
    } else {
        # Re-fetch: the window wait can be ~40 min and the launcher may have
        # cycled the python (new pid) in the meantime.
        $procs = Get-BotProcs
        if ($script:ProcReadFailed) {
            Write-RLog "! could not read the processes after the window wait; nothing done (run it again)"
            exit 1
        }
        if ($procs.Count -eq 0) {
            $why = Get-UnseenBotWhy
            if ($why) { Write-RLog $why; exit 1 }
            Write-RLog "bot process gone after the window wait - launcher already cycling it; nothing to kill"
            exit 0
        }
        if (-not $NoHandoff) {
            # the launcher stays up and relaunches python ~30s after the handoff
            # exit; the relaunch adopts the book
            if (Invoke-BotHandoff -Pids @($procs | ForEach-Object { [int]$_.ProcessId })) { exit 0 }
            # deadline passed: kill the asked bot as before -- never the launcher's relaunch
            $procs = @(Get-BotProcs | Where-Object { $script:HandoffLeft -contains [int]$_.ProcessId })
        }
        $killed = @()
        foreach ($p in $procs) {
            Write-RLog "killing incentive_mm python (pid $($p.ProcessId)); launcher relaunches in ~30s with fresh code"
            [void](Stop-ChainProcess ([int]$p.ProcessId))
            $killed += [int]$p.ProcessId
        }
        if ($killed.Count -gt 0) {
            # A KILL THAT DID NOT KILL IS NOT A RESTART (2026-12-16): a chain that has not
            # granted this user the stop refuses it, and nothing is said here. A python that
            # is slow to go gets 10 s before the kill is called failed.
            $left = @()
            for ($look = 1; $look -le 5; $look++) {
                Start-Sleep -Seconds 2
                $left = @(Get-BotProcs | Where-Object { $killed -contains [int]$_.ProcessId })
                if (-not $script:ProcReadFailed -and $left.Count -eq 0) { break }
            }
            if ($script:ProcReadFailed -or $left.Count -gt 0) {
                Write-RLog ("! bot python pid " + ($killed -join ',') + " may still be running after " +
                            "its kill (" + $(if ($script:ProcReadFailed) { 'the process read failed' }
                                            else { 'still listed' }) + "); nothing was restarted. " +
                            "Run this from an elevated PowerShell.")
                exit 1
            }
        }
    }
}

if ($LibraryOnly) { return }

[void](Start-MirrorRestarts -Bound $PSBoundParameters)

Invoke-Restart
