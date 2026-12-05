# Launcher for the weather bot's daily P&L email (Jack 2026-11-30: "also
# create a version of daily Jane PnL email, for my weather bot"). Task
# Scheduler job "KL weather-pnl-email", daily 10:15 ET, through
# run_weather_pnl_email_hidden.vbs (no console window). 10:15 because Kalshi
# settles the Pacific cities' KXHIGH markets at about 10:07 ET; the script
# waits up to 45 more minutes for any of yesterday's markets still open.
#
# Since 2026-12-03 it is the weather bot's ONE daily email (Jack: "combine
# these into a single daily morning email, and clean it up. make it succinct,
# clear, informative"): the evening claude -p digest ("KL high-temp-digest",
# run_high_temp_digest.ps1) is disabled.
#
# send_weather_pnl_email.py reads BigQuery (KXHIGH_fills_clean, the
# settlements, the CLI readings) and, for the last 3 market days, which
# BigQuery's GitHub-Actions load often has not reached by 10:15, Kalshi (the
# account's fills, market records and settled highs, read-only); values the
# bot's own fills through high_temp_digest_pnl.build() and emails yesterday,
# 7 and 30 days, what happened, yesterday by market, 4 weeks, cities. One
# email per market day (a sent-marker in run-logs\weather-pnl\); its lines
# and any traceback go to task.log there. The exit code passes through to
# Task Scheduler's Last Run Result: 0 sent / already sent, 1 the send failed.
#
#   run_weather_pnl_email.ps1                       # yesterday's email, once
#   run_weather_pnl_email.ps1 --dry                 # build and print, no email
#   run_weather_pnl_email.ps1 --test --no-wait      # send now, [TEST] in the subject
#   run_weather_pnl_email.ps1 --dry --as-if-unloaded   # check the Kalshi path: must match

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
$OutDir = Join-Path $Repo "run-logs\weather-pnl"
New-Item -ItemType Directory -Force $OutDir | Out-Null
$TaskLog = Join-Path $OutDir "task.log"

function Log([string]$Line) {
    Add-LogLine $TaskLog "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: $Line"
}

# BigQuery's client runs under gcloud's Python (CLAUDE.md: CLOUDSDK_PYTHON is
# set at user level; a task session may not inherit it)
if (-not $env:CLOUDSDK_PYTHON) { $env:CLOUDSDK_PYTHON = $Python }

# the arguments are flags and a date: no quoting needed
$argline = ($args | ForEach-Object { [string]$_ }) -join ' '
Log "start: send_weather_pnl_email.py $argline"
Set-Location $Repo
# cmd-level redirection appends the raw bytes (PowerShell 5.1's *>> would
# write UTF-16 into the same file); utf-8 output, since the task's console
# is cp1252
& cmd.exe /c "set PYTHONPATH=$UserSite&& set PYTHONIOENCODING=utf-8&& `"$Python`" `"$Repo\send_weather_pnl_email.py`" $argline >> `"$TaskLog`" 2>&1"
$rc = $LASTEXITCODE
Log "exit $rc"
exit $rc
