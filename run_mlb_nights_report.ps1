# Launcher for the nights pilot's morning email (Jack 2026-11-26: "give
# email daily report", for MLB next team; 2026-11-27: "Yes, extend it", to
# every series in the night family). Task Scheduler job
# "KL imm mlb-nights", daily 07:15 ET with no end date (the script sends
# through the morning the pilot ends, by the bot's run config), through
# run_mlb_nights_report_hidden.vbs (no console window).
#
# send_mlb_nights_report.py reads the bot's sinks (run config, fills, cycle
# log, selection snapshot, guard sink, bot state) read-only, takes the
# family's members from the bot's own run config, prices the fills at
# Kalshi's last trade, and emails the night (00:00-07:00 ET) and the total
# since each series' first night, series by series. One email a day (a sent-marker in
# run-logs\incentive-mm\mlb_nights\); its lines and any traceback go to
# task.log there. The exit code passes through to Task Scheduler's Last
# Run Result: 0 sent / nothing to send / already sent, 1 the send failed.
#
#   run_mlb_nights_report.ps1                 # today's night, emailed once
#   run_mlb_nights_report.ps1 --dry           # build and print, no email
#   run_mlb_nights_report.ps1 --day 2026-11-27 --test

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

$Repo = "C:\Users\jackd\Documents\KL"
$Python = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
$UserSite = "C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages"
$OutDir = Join-Path $Repo "run-logs\incentive-mm\mlb_nights"
New-Item -ItemType Directory -Force $OutDir | Out-Null
$TaskLog = Join-Path $OutDir "task.log"

function Log([string]$Line) {
    Add-LogLine $TaskLog "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: $Line"
}

# the arguments are flags and a date: no quoting needed
$argline = ($args | ForEach-Object { [string]$_ }) -join ' '
Log "start: send_mlb_nights_report.py $argline"
Set-Location $Repo
# cmd-level redirection appends the raw bytes (PowerShell 5.1's *>> would
# write UTF-16 into the same file); utf-8 output, since the task's console
# is cp1252
& cmd.exe /c "set PYTHONPATH=$UserSite&& set PYTHONIOENCODING=utf-8&& `"$Python`" `"$Repo\send_mlb_nights_report.py`" $argline >> `"$TaskLog`" 2>&1"
$rc = $LASTEXITCODE
Log "exit $rc"
exit $rc
