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
param([string]$TaskName = 'KL incentive_mm')

$ErrorActionPreference = 'SilentlyContinue'
$LogPath  = 'C:\Users\jackd\Documents\KL\run-logs\incentive-mm\watchdog-imm.log'

# LOG LINES A READER CANNOT BLOCK (Jack 2026-12-05: "Yes, fix the logs").
# Add-Content opens the log denying other writers and fails "being used by
# another process" while a reader holds it with write access -- Git Bash's
# tail -F does, and Claude sessions watch these logs with it (11/26 the daily
# review's run.log lost 8 lines; 12/05 the IMM launcher's lines and
# restart-imm.log's). This appends sharing read, write and delete, tries a
# busy file 5 times over a second, and never throws. The same function sits
# in run_incentive_mm.ps1, restart_imm.ps1, watchdog_imm_guard.ps1 and
# run_imm_daily_review.ps1; test_ps_log_lines.py keeps the copies identical.
function Add-LogLine([string]$Path, [string]$Line) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Line + "`r`n")
    for ($try = 1; $try -le 5; $try++) {
        try {
            $fs = [IO.FileStream]::new($Path, [IO.FileMode]::Append,
                [IO.FileAccess]::Write, [IO.FileShare]'ReadWrite, Delete')
            try { $fs.Write($bytes, 0, $bytes.Length) } finally { $fs.Dispose() }
            return
        } catch {
            [Threading.Thread]::Sleep(200)
        }
    }
}

function Write-WdLog([string]$Message) {
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-dd HH:mm:ssZ')
    Add-LogLine $LogPath "$stamp $Message"
}

$task = Get-ScheduledTask -TaskName $TaskName
if (-not $task) { Write-WdLog "! task '$TaskName' not found"; exit 1 }
if ($task.State -ne 'Ready') { exit 0 }          # Running/Disabled = nothing to do

# Disabled stays the deliberate pause switch; State -ne 'Ready' already covers it.
# Alive = ANY piece of the bot chain, not just python (2026-09-28): the task
# now runs the launcher under a hidden wscript wrapper
# (run_incentive_mm_hidden.vbs), so Ready can also mean only the wrapper
# died while its launcher lives on -- and a launcher inside its 30s relaunch
# sleep has no python yet, but will start one next to the task started here.
$alive = @(Get-CimInstance Win32_Process -Filter ("Name like '%python%' or " +
               "Name = 'powershell.exe' or Name = 'pwsh.exe' or Name = 'wscript.exe'") |
           Where-Object {
               ($_.Name -like 'python*' -and $_.CommandLine -like '*incentive_mm.py*') -or
               ($_.Name -in @('powershell.exe', 'pwsh.exe') -and
                $_.CommandLine -like '*run_incentive_mm.ps1*') -or
               ($_.Name -eq 'wscript.exe' -and
                $_.CommandLine -like '*run_incentive_mm_hidden.vbs*') })

if ($alive.Count -gt 0) {
    # -f binds tighter than +, so formatting a CONCATENATED literal silently
    # leaves {0}/{1} unexpanded in the first half. Build the string first.
    $pids = ($alive.ProcessId) -join ','
    Write-WdLog ("ORPHAN: task Ready but $($alive.Count) incentive_mm chain process(es) " +
                 "alive (pid $pids); NOT starting -- would duplicate the bot " +
                 "on a live account")
    exit 0
}

Write-WdLog "task Ready and no bot process alive; starting '$TaskName'"
Start-ScheduledTask -TaskName $TaskName
