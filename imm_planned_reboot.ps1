# THE PLANNED REBOOT (Jack 2026-12-15: "yes schedule it for 19:00-00:00 ET").
#
# WHY. The box had been up 80 days (since 09/26) and carried the cost: 1,066,869 leaked access
# tokens holding 2,210 MB of paged pool, never released since that boot (high-water 1,066,995
# = current), and MoUsoCoreWorker.exe wedged with 9,422 threads -- 39% of every thread on the
# box -- plus 702 MB private and 66 orphaned UIEOrchestrator.exe processes. RebootRequired and
# RebootPending had been set that whole time. A restart clears all of it; nothing else does.
#
# WHY IT COSTS NO REWARD TIME. Rewards accrue on orders RESTING on Kalshi, whether or not our
# process is alive. So the bot is asked to hand its book over (RESTART_REQUEST_FILE, the same
# path restart_imm.ps1 uses) and exit WITHOUT cancelling: its ~4,000 orders stay on the book
# across the restart and the relaunch adopts them. What it does cost is management: for the
# few minutes between the last quote pass and the first one after boot nothing re-prices, so
# the book is stale rather than empty. That is why the window is 19:00-00:00 ET -- 00-05Z
# measured $43-49/h of modelled accrual against $60-68/h for 05-13Z, the cheapest hours of the
# day, and thin overnight flow is the least likely to hit a stale quote.
#
# THE GUARDS, ALL OF WHICH ABORT RATHER THAN REBOOT. Every one of these has to hold:
#   1. "KL incentive_mm" has a BOOT trigger and LogonType S4U. Without it the box comes back
#      dark -- all 97 KL tasks wait for an interactive logon -- and the handed-over orders
#      would rest unmanaged to their TTL. This is the guard that matters most.
#   2. A boot probe row that is ok, from session 0, under -MaxProbeAgeHours old: proof the
#      S4U context can actually reach the launcher env and the signing key.
#   3. The clock is inside -WindowStart..-WindowEnd ET (default 19:00-00:00).
#   4. No HALT / UNWIND_ONLY switch is set, and the bot is actually running.
#   5. The handoff completes: the bot exits and leaves restart_handoff.json. If it will not
#      hand over, this does NOT reboot -- a hard shutdown would have the exit cancel the book.
# It also checks the handoff can still be adopted in time: the relaunch has to adopt it within
# IMM_RESTART_HANDOFF_MAX_AGE_SECS (1200 s) of the handoff, and the boot trigger's own delay
# plus boot time eats into that. -BootBudgetSecs (700) is what it assumes the shutdown, the boot
# and the bot's own startup take: on 12/21 the bot reached its adoption step 755-882 s after the
# handoff, the trigger's wait included (420 s was a guess).
#
# THE LAUNCHER GOES FIRST (Jack 2026-12-21: "Fix the reboot script"). The first live reboot
# (12/22 01:58Z) asked the bot to hand over with its launcher still up. The launcher relaunched
# the bot ~30 s after the exit; that copy took restart_handoff.json and adopted the 2,579
# orders, and went down with the box having handed nothing over. The bot that came back after the
# boot found no handoff and cancelled the 2,214 orders still resting. So, as restart_imm.ps1
# -Task does:
#   - the task is HELD (restart_in_progress.json: the 15-minute watchdog and the health alert
#     leave it alone) and the launcher chain is stopped BEFORE the bot is asked; the bot trades
#     on until it hands over;
#   - right before the restart no other bot may be up and the handoff file must still be there;
#   - this script stays up, holding the task, until the restart takes it down. A box still up
#     -ShutdownWaitSecs after the shutdown call is an abort.
# AN ABORT AFTER THE LAUNCHER IS STOPPED BRINGS THE BOT BACK (Restore-Bot): with no bot up the
# task is started again (a handoff file is adopted as in any restart); a bot still up is left
# trading, and the watchdog starts the task once it exits. An abort before that touched nothing.
#
#   .\imm_planned_reboot.ps1 -DryRun     # check every guard, touch nothing (do this first)
#   .\imm_planned_reboot.ps1             # the real thing: handoff, then restart the box
#
# Registered as a one-off task by register_imm_planned_reboot.ps1. Every run appends to
# run-logs\planned-reboot\reboot.log. -LibraryOnly loads the functions and returns (the tests).
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$WindowStart = "19:00",
    [string]$WindowEnd = "00:00",
    [int]$MaxProbeAgeHours = 72,
    [int]$HandoffWaitSecs = 600,
    [int]$BootBudgetSecs = 700,
    [int]$ShutdownWaitSecs = 480,
    [switch]$SkipWindow,         # for a run Jack asks for outside the window; logged loudly
    [switch]$LibraryOnly
)
$ErrorActionPreference = "Stop"
$Repo = "C:\Users\jackd\Documents\KL"
$LogDir = Join-Path $Repo "run-logs\planned-reboot"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$LogPath = Join-Path $LogDir "reboot.log"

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

function Say([string]$m) {
    # UTC, as the Z says: the bare u format stamps LOCAL time with a Z (12/15's 00:20Z abort
    # logged as "19:20:08Z")
    $line = "{0} {1}" -f (Get-Date).ToUniversalTime().ToString('u'), $m
    Write-Host $line
    Add-LogLine $LogPath $line
}
$script:Held = $false             # this run wrote the restart hold
$script:LauncherStopped = $false  # the launcher chain was stopped: an abort must bring the bot back
function Abort([string]$why) {
    Say "ABORT: $why"
    if ($script:LauncherStopped) { Restore-Bot }
    else { Say "the bot is untouched; nothing was restarted" }
    if ($script:Held) { Clear-RestartHold }
    exit 2
}

function Restore-Bot {
    # AN ABORT AFTER THE LAUNCHER IS STOPPED BRINGS THE BOT BACK (above). Never a second bot: the
    # task is started only on a read that worked and shows neither a launcher nor a bot.
    $chain = @()
    for ($try = 1; $try -le 4; $try++) {
        $chain = @(Get-ImmChain)
        if (-not $script:ProcReadFailed) { break }
        Start-Sleep -Seconds 2
    }
    if ($script:ProcReadFailed) {
        Say ("! could not read the processes, so '$TaskName' was NOT started here: the watchdog " +
             "starts it within 15 minutes if no bot is up")
        return
    }
    $bots = @($chain | Where-Object { $_.Rank -eq 3 } | ForEach-Object { [int]$_.ProcessId })
    if (@($chain | Where-Object { $_.Rank -eq 0 }).Count -gt 0) {
        Say "the launcher is still up; the bot is left to it"
        return
    }
    if ($bots.Count -gt 0) {
        Say ("the bot (pid $($bots -join ',')) is still up and trades on WITHOUT its launcher; the " +
             "watchdog starts '$TaskName' within 15 minutes of its exit")
        return
    }
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue   # a leftover wrapper's
    Start-Sleep -Seconds 2
    Start-ScheduledTask -TaskName $TaskName
    Say "no bot was up: '$TaskName' started again"
}

function Invoke-BoxRestart {
    shutdown.exe /r /t 5 /c "KL planned reboot: the IMM's book is handed over and adopted on the way back"
}

function Invoke-HandoverAndReboot {
    # Everything that touches the bot or the box, in THE LAUNCHER GOES FIRST's order
    $handoff = Join-Path $StatusDir "restart_handoff.json"
    $RestartHoldSlackSecs = $RestartHoldSlackSecs + $ShutdownWaitSecs     # the hold covers that wait too
    $script:Held = [bool](Set-RestartHold)
    if (-not $script:Held) {
        Say "! could not write the restart hold; the watchdog may start the task before the box is down"
    }
    Say "stopping the launcher chain first, so nothing relaunches the bot; it trades on until it hands over"
    $gone = Stop-SupervisorChain
    if ($null -eq $script:LauncherLeft) {
        $script:LauncherStopped = $true          # its kill may have landed
        Abort "the process reads failed, so the launcher is not known to be stopped"
    }
    if (@($script:LauncherLeft).Count -gt 0) {
        Abort ("this shell cannot stop the launcher (pid " +
               ((@($script:LauncherLeft) | ForEach-Object { $_.ProcessId }) -join ',') +
               "): $($script:LauncherKillError). Run it from an ELEVATED PowerShell, or through " +
               "register_imm_planned_reboot.ps1")
    }
    $script:LauncherStopped = $true
    if (-not $gone) { Say "! the launcher is stopped but its shim or wrapper is still listed; going on" }

    # read again: the launcher may have relaunched the bot since guard 4
    $bots = @(Get-BotProcs | ForEach-Object { [int]$_.ProcessId })
    if ($script:ProcReadFailed) { Abort "could not read the processes after the launcher's stop" }
    if ($bots.Count -gt 0) {
        Say "asking the bot to hand its book over (it keeps its ~orders resting)..."
        # THE ASKED BOT (2026-12-16): Invoke-BotHandoff waits on the pids it is given; called bare
        # it had none, logged "no bot pid to ask" and returned at once, so the live run of 12/16
        # 00:20Z aborted the reboot a second after finding pid 35788
        $ok = Invoke-BotHandoff -Pids $bots
        if (-not $ok) { Abort "the bot did not hand over and exit within $HandoffWaitSecs s" }
        Say "the bot handed over and exited"
    } elseif (Test-Path $handoff) {
        Say "no bot is up and its handoff waits: it had just exited, before the launcher's relaunch"
    }
    if (-not (Test-Path $handoff)) {
        Abort "no restart_handoff.json: the exit did not keep the book, so a reboot now would leave nothing to adopt"
    }
    Say "handoff file written $( (Get-Item $handoff).LastWriteTimeUtc.ToString('u') )"
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    $late = @(Get-BotProcs | ForEach-Object { [int]$_.ProcessId })
    if ($late.Count -gt 0) {
        Abort "another bot (pid $($late -join ',')) is up and takes the handed-over book: a reboot now would lose it"
    }
    if (-not (Test-Path $handoff)) {
        Abort "restart_handoff.json is gone again: another bot took the handed-over book"
    }
    Say "RESTARTING THE BOX NOW -- the bot's task starts it again after the boot and it adopts the book"
    Invoke-BoxRestart
    Say "shutdown /r issued; holding the task until the box goes down"
    $deadline = (Get-Date).AddSeconds($ShutdownWaitSecs)
    while ((Get-Date) -lt $deadline) { Start-Sleep -Seconds 5 }
    Abort "the box is still up $ShutdownWaitSecs s after shutdown /r"
}

function Import-RestartLibrary {
    # restart_imm.ps1's functions (Invoke-BotHandoff, Stop-SupervisorChain, the hold), dot-sourced
    # by the caller: . Import-RestartLibrary. ITS PARAMETERS LAND HERE TOO (found 12/21): it
    # declares $Task and $HandoffWaitSecs, so it replaced the task object ($task) with a switch
    # -- the boot trigger's delay was never read -- and any -HandoffWaitSecs with its own 600.
    $wait = $HandoffWaitSecs
    . (Join-Path $PSScriptRoot "restart_imm.ps1") -LibraryOnly
    $HandoffWaitSecs = $wait
    # the dot-source re-points $LogPath at restart-imm.log: 12/15's live run logged its handoff and
    # ABORT there and reboot.log stopped at "clock:" (2026-12-16). Every line of a run stays here.
    $LogPath = Join-Path $LogDir "reboot.log"
}

if ($LibraryOnly) { . Import-RestartLibrary; return }

Say "=== imm_planned_reboot $(if ($DryRun) { '(DRY RUN)' } else { '(LIVE)' }) ==="

# ---- guard 1: can the box come back on its own? -------------------------------------------
$task = Get-ScheduledTask -TaskName 'KL incentive_mm' -ErrorAction SilentlyContinue
if (-not $task) { Abort "no 'KL incentive_mm' task" }
$kinds = @($task.Triggers | ForEach-Object { $_.CimClass.CimClassName })
$logonType = $task.Principal.LogonType
$bootDelay = 180
$bt = $task.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskBootTrigger' } | Select-Object -First 1
if ("$($bt.Delay)" -match '^PT(?:(\d+)M)?(?:(\d+)S)?$') { $bootDelay = 60 * [int]$Matches[1] + [int]$Matches[2] }
Say "task: triggers $($kinds -join ', '); logontype $logonType"
if ($kinds -notcontains 'MSFT_TaskBootTrigger') {
    Abort ("'KL incentive_mm' has NO boot trigger, so the box would come back with nothing " +
           "trading until a logon. Run register_imm_boot_trigger.ps1 (elevated) first.")
}
if ("$logonType" -ne 'S4U') {
    Abort ("'KL incentive_mm' is LogonType $logonType, not S4U: its boot trigger cannot fire " +
           "without an interactive session. Run register_imm_boot_trigger.ps1 (elevated).")
}

# ---- guard 2: the S4U context is proven ---------------------------------------------------
$probe = Join-Path $Repo "run-logs\boot-probe\last.json"
if (-not (Test-Path $probe)) { Abort "no boot-probe row ($probe): run 'KL imm boot-probe'" }
$row = Get-Content $probe -Raw | ConvertFrom-Json
$probeAge = ((Get-Date).ToUniversalTime() - [datetime]::Parse($row.at).ToUniversalTime()).TotalHours
Say ("probe: ok=$($row.ok) session=$($row.session.session_id) age={0:N1} h" -f $probeAge)
if (-not $row.ok) { Abort "the boot probe says a boot-started bot would NOT work: $($row.verdict)" }
if ($row.session.session_id -ne 0) {
    Abort "the last probe ran in session $($row.session.session_id), not 0: it proves nothing about S4U"
}
if ($probeAge -gt $MaxProbeAgeHours) {
    Abort ("the probe row is {0:N1} h old (limit $MaxProbeAgeHours): run 'KL imm boot-probe' again" -f $probeAge)
}

# ---- guard 3: the window (ET = the box's local clock) --------------------------------------
$now = Get-Date
$ws = [datetime]::ParseExact($WindowStart, "HH:mm", $null)
$we = [datetime]::ParseExact($WindowEnd, "HH:mm", $null)
$mins = $now.Hour * 60 + $now.Minute
$wsM = $ws.Hour * 60 + $ws.Minute
$weM = $we.Hour * 60 + $we.Minute
if ($weM -le $wsM) { $weM += 24 * 60 }                 # 19:00-00:00 wraps midnight
$inWindow = ($mins -ge $wsM -and $mins -lt $weM) -or ($mins + 24 * 60 -ge $wsM -and $mins + 24 * 60 -lt $weM)
Say "clock: $($now.ToString('HH:mm')) local; window $WindowStart-$WindowEnd; in window: $inWindow"
if (-not $inWindow) {
    if (-not $SkipWindow) { Abort "outside $WindowStart-$WindowEnd (pass -SkipWindow to override)" }
    Say "! OUTSIDE THE WINDOW, running anyway (-SkipWindow)"
}

# ---- guard 4: the bot is running and nothing is halted ------------------------------------
foreach ($sw in @('HALT', 'UNWIND_ONLY')) {
    if (Test-Path (Join-Path $Repo "run-logs\incentive-mm\$sw")) {
        Abort "$sw is set: sort that out before restarting the box"
    }
}
. Import-RestartLibrary
$bots = @(Get-BotProcs)
if ($bots.Count -eq 0) {
    # A BOT THIS SHELL CANNOT SEE IS NEVER "NO BOT" (restart_imm.ps1, 2026-12-16)
    $why = Get-UnseenBotWhy
    if ($why) { Abort $why }
    Abort "no incentive_mm.py running: nothing to hand over (start it first)"
}
Say "bot pids: $(($bots | ForEach-Object { $_.ProcessId }) -join ', ')"

# ---- the adoption budget -------------------------------------------------------------------
$maxAge = 1200
if ($env:IMM_RESTART_HANDOFF_MAX_AGE_SECS) { $maxAge = [int]$env:IMM_RESTART_HANDOFF_MAX_AGE_SECS }
$need = $bootDelay + $BootBudgetSecs
Say "adoption budget: handoff valid $maxAge s; boot trigger delay $bootDelay s + boot $BootBudgetSecs s = $need s"
if ($need -ge $maxAge) {
    Abort ("the relaunch would start $need s after the handoff, past the $maxAge s adoption " +
           "limit: the book would be cancelled and rebuilt. Lower the boot trigger's delay " +
           "or raise IMM_RESTART_HANDOFF_MAX_AGE_SECS.")
}

if ($DryRun) {
    if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
            ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Say "note: this shell is not elevated; a live run from it could not stop the launcher and would abort"
    }
    Say "DRY RUN: every guard holds. A live run would hand the book over and restart the box."
    exit 0
}

# ---- stop the launcher, hand the book over, then restart ------------------------------------
Invoke-HandoverAndReboot
