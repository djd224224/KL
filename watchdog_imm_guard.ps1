# Recovery guard for 'KL incentive_mm', called by run_watchdog_hidden.vbs.
#
# WHY THIS EXISTS. The naive rule -- "task is Ready, so start it" -- is unsafe
# for THIS task, because run_incentive_mm.ps1 is a blocking supervisor: it
# waits on python and relaunches it forever. So a dead bot does NOT leave the
# task Ready; the launcher just restarts it. Ready means the LAUNCHER died.
#
# And when the launcher dies its python child can survive, orphaned and still
# trading. That is not hypothetical: 2026-08-06 12:41:59Z had task=Ready with
# pid 32644 alive and quoting. The watchdog was 12 minutes from starting a
# SECOND bot onto the same live account -- two instances placing, cancelling
# and colliding on the same markets. Caught by hand with minutes to spare.
#
# So: start ONLY when the task is Ready *and* no incentive_mm python exists.
# The orphan case is deliberately left alone rather than auto-killed -- taking
# down a live book unattended is a bigger call than a human should have made
# for them. imm_health_alert.py already reports it ("task Ready while pid
# alive -- launcher exited") so it gets noticed and decided.

# TaskName is a parameter ONLY so the refuse-to-start branch can be exercised
# against a throwaway task; production callers pass nothing.
# Instance (the mirror, 2026-12-05, MIRROR_RUNBOOK.md): which bot. "a", the
# default, is today's; "b" the mirror on the second account -- task
# 'KL incentive_mm b', log run-logs\incentive-mm-b\watchdog-imm.log. Only
# that bot's chain counts as alive (Get-ImmInstanceOf), so a live mirror
# never blocks A's recovery, nor A B's. A mirror whose task is not
# registered (before go-live, after the sunset) is skipped in silence.
param([string]$TaskName = '',
      [ValidatePattern('^[a-z]$')][string]$Instance = 'a')

$ErrorActionPreference = 'SilentlyContinue'
$Instance = $Instance.ToLower()
if (-not $TaskName) { $TaskName = 'KL incentive_mm' + $(if ($Instance -eq 'a') { '' } else { " $Instance" }) }
$LogPath  = 'C:\Users\jackd\Documents\KL\run-logs\incentive-mm' + $(if ($Instance -eq 'a') { '' } else { "-$Instance" }) + '\watchdog-imm.log'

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

function Write-WdLog([string]$Message) {
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ssZ')
    Add-LogLine $LogPath "$stamp $Message"
}

$task = Get-ScheduledTask -TaskName $TaskName
if (-not $task -and $Instance -ne 'a') { exit 0 }  # no mirror registered: nothing to watch
if (-not $task) { Write-WdLog "! task '$TaskName' not found"; exit 1 }
if ($Instance -ne 'a') { New-Item -ItemType Directory -Force (Split-Path $LogPath) | Out-Null }
if ($task.State -ne 'Ready') { exit 0 }          # Running/Disabled = nothing to do

# Disabled stays the deliberate pause switch; State -ne 'Ready' already covers it.
# Alive = ANY piece of the bot chain, not just python (2026-09-28): the task
# now runs the launcher under a hidden wscript wrapper
# (run_incentive_mm_hidden.vbs), so Ready can also mean only the wrapper
# died while its launcher lives on -- and a launcher inside its 30s relaunch
# sleep has no python yet, but will start one next to the task started here.
$alive = @(Get-CimInstance Win32_Process -Filter ("Name like '%python%' or " +
               "Name = 'powershell.exe' or Name = 'pwsh.exe' or Name = 'wscript.exe'") |
           Where-Object { (Get-ImmInstanceOf $_.Name $_.CommandLine) -eq $Instance })

if ($alive.Count -gt 0) {
    # -f binds tighter than +, so formatting a CONCATENATED literal silently
    # leaves {0}/{1} unexpanded in the first half. Build the string first.
    $pids = ($alive.ProcessId) -join ','
    Write-WdLog ("ORPHAN: task '$TaskName' Ready but $($alive.Count) incentive_mm chain process(es) " +
                 "alive (pid $pids); NOT starting -- would duplicate the bot " +
                 "on a live account")
    exit 0
}

Write-WdLog "task Ready and no bot process alive; starting '$TaskName'"
Start-ScheduledTask -TaskName $TaskName
