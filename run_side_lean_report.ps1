# Launcher for the one-time side-sizing tests report -- the family side leans
# and the event long-shot cut (Jack 2026-10-22: "Both leans now but 1.5x the
# winning side and .75 the losing side. And send me email on its
# performance", then "1, and give me email report"), Task Scheduler
# "KL side-lean-report", once at
# 8:15 AM ET Thu 2026-11-05 (two weeks of the leans, after the Trump B report
# at 8:00), through run_side_lean_report_hidden.vbs so no console window shows.
#
# Plain python, read-only (the report is arithmetic on the IMM dashboard's
# data object):
#  1. imm_side_lean_report.py writes
#     run-logs\incentive-mm\side_lean_report_<ET date>.md and prints its path.
#  2. md_report_email.py renders it as a page and send_html_email.py emails it
#     (the ALERT_EMAIL_* account, as every KL report), the verdicts in the
#     subject. A failure emails the log tail instead.
#  3. A run that emailed the report unregisters the task: it is one-shot.
#
#   run_side_lean_report.ps1             # the scheduled run
#   run_side_lean_report.ps1 -NoEmail    # a test: report + page, no email, task kept
#
# Logs to run-logs\side-lean-report\YYYY-MM-DD.log (the day of the run).

param(
    [switch]$NoEmail
)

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
$TaskName = "KL side-lean-report"
$Subject = "IMM side tests (family leans + long-shot cut): 2-week report"

$LogDir = Join-Path $Repo "run-logs\side-lean-report"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$LogPath = Join-Path $LogDir ("{0:yyyy-MM-dd}.log" -f (Get-Date))
function Log([string]$Line) {
    Add-LogLine $LogPath "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $Line"
}

# Task Scheduler sessions do not reliably inherit user env vars (see
# run_cpi_pilot_report.ps1): take the mail account from HKCU.
foreach ($n in 'ALERT_EMAIL_FROM','ALERT_EMAIL_PASSWORD','ALERT_EMAIL_TO') {
    if (-not (Get-Item "env:$n" -ErrorAction SilentlyContinue)) {
        try { Set-Item "env:$n" (Get-ItemProperty -Path "HKCU:\Environment" -Name $n -ErrorAction Stop).$n } catch {}
    }
}
if ((Test-Path $UserSite) -and (($env:PYTHONPATH -split ';') -notcontains $UserSite)) {
    $env:PYTHONPATH = (@($UserSite) + @($env:PYTHONPATH -split ';' | Where-Object { $_ })) -join ';'
}
$env:PYTHONIOENCODING = "utf-8"
Set-Location $Repo

function Send-Failure([string]$Why) {
    Log "FAILED: $Why"
    if ($NoEmail) { return }
    $tail = (Get-Content -Path $LogPath -Tail 40 -ErrorAction SilentlyContinue) -join "`n"
    $page = Join-Path $LogDir "failure.html"
    $esc = [System.Net.WebUtility]::HtmlEncode("$Why`n`n$tail")
    "<html><body><pre>$esc</pre></body></html>" | Set-Content -Path $page -Encoding utf8
    & $Python (Join-Path $Repo "send_html_email.py") "$Subject FAILED" $page 2>&1 |
        ForEach-Object { Log "email: $_" }
}

Log "start (NoEmail=$NoEmail)"
$out = @(& $Python (Join-Path $Repo "imm_side_lean_report.py") 2>&1 | ForEach-Object { "$_" })
$code = $LASTEXITCODE
$out | ForEach-Object { Log "report: $_" }
$md = $out | Where-Object { $_ -match 'side_lean_report_.*\.md$' } | Select-Object -Last 1
if ($code -ne 0 -or -not $md -or -not (Test-Path $md)) {
    Send-Failure "imm_side_lean_report.py exited $code without a report"
    exit 1
}
# the verdicts (first line "# IMM side tests: ASK lean KEEP, BID lean WATCH,
# long-shot cut KEEP") lead the subject
$first = (Get-Content -Path $md -TotalCount 1)
if ($first -match 'ASK lean (KEEP|STOP|WATCH), BID lean (KEEP|STOP|WATCH), long-shot cut (KEEP|STOP|WATCH)') {
    $Subject = "IMM side tests: ASK lean $($Matches[1]), BID lean $($Matches[2]), long-shot cut $($Matches[3]) (2 weeks)"
}
$html = [System.IO.Path]::ChangeExtension($md, ".html")
& $Python (Join-Path $Repo "md_report_email.py") $html $Subject $md 2>&1 |
    ForEach-Object { Log "render: $_" }
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $html)) {
    Send-Failure "md_report_email.py could not render $md"
    exit 1
}
if ($NoEmail) {
    Log "NoEmail: report $md, page $html"
    exit 0
}
& $Python (Join-Path $Repo "send_html_email.py") $Subject $html 2>&1 |
    ForEach-Object { Log "email: $_" }
if ($LASTEXITCODE -ne 0) {
    Log "email FAILED (exit $LASTEXITCODE); the task stays registered"
    exit 1
}
Log "emailed $Subject"
try {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
    Log "task '$TaskName' unregistered (one-shot)"
} catch {
    Log "unregister failed: $_"
}
exit 0
