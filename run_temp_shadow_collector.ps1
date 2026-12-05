# Launcher for the hourly-temp shadow test's recorder (temp_shadow_collector.py,
# TEMP_SHADOW.md). Restarts the collector whenever it exits and logs launcher
# lines (plus anything the collector prints, e.g. a traceback) to
# KL-data\temp-shadow\launcher-YYYY-MM-DD.log; the collector keeps its own
# collector.log and collector_status.json beside it.
#
# READ-ONLY recorder: it never places, amends or cancels an order.
#
# Started by the "KL temp-shadow collector" task (register_temp_shadow_collector.ps1)
# through run_temp_shadow_collector_hidden.vbs (no console window).
#
# Exit codes from the collector:
#   3  past SHADOW_UNTIL_UTC or KL-data\temp-shadow\HALT exists -> stop looping
#   4  another live collector holds collector.lock            -> stop looping
#      (that one's own launcher restarts it)
#   anything else -> restart after 20 s
#
# Stop the test: create KL-data\temp-shadow\HALT (the collector exits within a
# second and this loop ends), then
#   Unregister-ScheduledTask -TaskName 'KL temp-shadow collector' -Confirm:$false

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

$Python = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
$Repo = "C:\Users\jackd\Documents\KL"
$DataDir = if ($env:TEMP_SHADOW_DATA) { $env:TEMP_SHADOW_DATA } else { "C:\Users\jackd\Documents\KL-data\temp-shadow" }

Set-Location $Repo
New-Item -ItemType Directory -Force $DataDir | Out-Null
$env:PYTHONIOENCODING = "utf-8"
if (-not $env:PYTHONPATH) { $env:PYTHONPATH = "C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages" }
# Windows PowerShell 5.1: make the *>> redirection below write UTF-8 like the launcher lines
$PSDefaultParameterValues['Out-File:Encoding'] = 'utf8'

while ($true) {
    $log = Join-Path $DataDir ("launcher-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: starting temp_shadow_collector.py"
    & $Python "$Repo\temp_shadow_collector.py" *>> $log
    $code = $LASTEXITCODE
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: collector exited with $code"
    if ($code -eq 3) {
        Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: past SHADOW_UNTIL or HALT present; not restarting"
        exit 3
    }
    if ($code -eq 4) {
        Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: another collector holds collector.lock; this launcher exits"
        exit 4
    }
    Start-Sleep -Seconds 20
}
