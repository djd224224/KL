# Launcher for the six-week readout of the weather bot's rain-day sizing
# (Jack 2026-12-23: "Yes", to scheduling the 1/13 readout). Task Scheduler job
# "KL kxhigh-rain-size-readout", 11:00 ET on 2027-01-13, through
# run_kxhigh_rain_size_readout_hidden.vbs (no console window). 11:00 because
# Kalshi settles the last KXHIGH markets of Jan 12 at about 10:07 ET.
#
# kxhigh_rain_size_readout.py reads the 42 market days Dec 02 - Jan 12 and
# emails the result with its ACTION line. The task tries again at 11:00 on
# 1/14 and 1/15; once the email is out, the sent-marker in
# run-logs\kxhigh-rain-size\ makes those runs do nothing. A run that fails
# emails the end of the log. Exit code 0 sent / already sent, else failed.
#
#   run_kxhigh_rain_size_readout.ps1             # what the task runs
#   run_kxhigh_rain_size_readout.ps1 -NoEmail    # print to the log only, no marker
param([switch]$NoEmail, [string]$Start = "2026-12-02", [string]$End = "2027-01-12")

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
$OutDir = Join-Path $Repo "run-logs\kxhigh-rain-size"
New-Item -ItemType Directory -Force $OutDir | Out-Null
$TaskLog = Join-Path $OutDir "task.log"
$Marker = Join-Path $OutDir "sent_$End.txt"

function Log([string]$Line) {
    Add-LogLine $TaskLog "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: $Line"
}

if (-not $NoEmail -and (Test-Path $Marker)) {
    Log "already sent ($Marker): nothing to do"
    exit 0
}

# BigQuery's client runs under gcloud's Python (CLAUDE.md: CLOUDSDK_PYTHON is
# set at user level; a task session may not inherit it)
if (-not $env:CLOUDSDK_PYTHON) { $env:CLOUDSDK_PYTHON = $Python }

$argline = "--start $Start --end $End"
if (-not $NoEmail) { $argline += " --email" }
Log "start: kxhigh_rain_size_readout.py $argline"
Set-Location $Repo
# cmd-level redirection appends the raw bytes (PowerShell 5.1's *>> would
# write UTF-16 into the same file); utf-8 output, since the task's console
# is cp1252
& cmd.exe /c "set PYTHONPATH=$UserSite&& set PYTHONIOENCODING=utf-8&& `"$Python`" `"$Repo\kxhigh_rain_size_readout.py`" $argline >> `"$TaskLog`" 2>&1"
$rc = $LASTEXITCODE
Log "exit $rc"
if ($NoEmail) { exit $rc }
if ($rc -eq 0) {
    Set-Content -Path $Marker -Value (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') -Encoding ascii
    exit 0
}
$page = Join-Path $OutDir "failed.html"
$tail = (Get-Content -Path $TaskLog -Tail 30 -Encoding utf8) -join "`n"
$esc = [System.Net.WebUtility]::HtmlEncode("kxhigh_rain_size_readout.py exited $rc`n`n$tail")
"<html><body><pre>$esc</pre></body></html>" | Set-Content -Path $page -Encoding utf8
& cmd.exe /c "set PYTHONPATH=$UserSite&& set PYTHONIOENCODING=utf-8&& `"$Python`" `"$Repo\send_html_email.py`" `"Weather rain-day sizing readout FAILED`" `"$page`" >> `"$TaskLog`" 2>&1"
Log "failure email exit $LASTEXITCODE"
exit $rc
