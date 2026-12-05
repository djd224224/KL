# Launcher for the IMM log retention (review R-261124-03; Jack 2026-11-25:
# "Yes, 35 days"). Task Scheduler job "KL imm log-retention", daily 02:40 ET,
# through run_imm_log_retention_hidden.vbs (no console window). The task's
# action carries the job's arguments (register_imm_log_retention.ps1 sets
# them): --apply --not-before 2026-11-27 --max-gb 10.
#
# imm_log_retention.py gzips the bot's text logs older than 35 days in place,
# and (from 2026-11-30) the crypto fleet's console logs in run-logs\crypto-touch,
# crypto-updown and crypto-annual once 7 days pass with no write to them
# (IMM_RETENTION_FLEET_DIRS= turns that part off; restore puts them back).
# Each copy is verified byte for byte before the plain file goes, and each
# file gets one manifest line. Nothing is deleted outright. Its own lines go
# to run-logs\incentive-mm\retention\run.log; this launcher's lines and any
# traceback go to task.log there. The exit code passes through to Task
# Scheduler's Last Run Result, which the daily review reads, along with
# last_run.json:
#   0 ok (a dry run or off included), 1 a file failed (its original is kept),
#   2 a .gz conflict (stopped), 3 refused (the readers are not .gz-aware),
#   4 another run holds the lock.
#
#   run_imm_log_retention.ps1                  # a dry run: lists what would compress
#   run_imm_log_retention.ps1 --apply --max-gb 10
#   Stop: IMM_LOG_RETENTION=0, or create run-logs\incentive-mm\retention\STOP
#   Undo: python imm_log_retention.py restore --all   (create STOP first)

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
$OutDir = Join-Path $Repo "run-logs\incentive-mm\retention"
New-Item -ItemType Directory -Force $OutDir | Out-Null
$TaskLog = Join-Path $OutDir "task.log"

function Log([string]$Line) {
    Add-LogLine $TaskLog "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: $Line"
}

# the job's arguments are flags, dates and numbers: no quoting needed
$argline = ($args | ForEach-Object { [string]$_ }) -join ' '
Log "start: imm_log_retention.py $argline"
Set-Location $Repo
# cmd-level redirection appends the raw bytes (PowerShell 5.1's *>> would
# write UTF-16 into the same file)
& cmd.exe /c "set PYTHONPATH=$UserSite&& set PYTHONIOENCODING=utf-8&& `"$Python`" `"$Repo\imm_log_retention.py`" $argline >> `"$TaskLog`" 2>&1"
$rc = $LASTEXITCODE
Log "exit $rc"
exit $rc
