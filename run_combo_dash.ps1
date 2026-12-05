# Launcher for the combo maker's READ-ONLY dashboard (combo_dash.py,
# http://127.0.0.1:8772; Jack 2026-11-06: "Yes, add the task" -- the app had
# stopped the dash's preview server when its session went idle). Restarts the
# dash whenever it exits and logs launcher lines (plus everything the dash
# prints, e.g. a traceback) to run-logs\combo-dash\launcher-YYYY-MM-DD.log.
#
# READ-ONLY: it reads the maker's files and makes a few Kalshi GETs (balance,
# fills, markets, candles); it never places, quotes, amends or cancels
# anything. It binds 127.0.0.1 only.
#
# Started by the "KL combo-dash" task (register_combo_dash.ps1) through
# run_combo_dash_hidden.vbs (no console window).
#
# Exit codes from the dash:
#   3  run-logs\combo-dash\combo_dash.stop exists        -> stop looping
#   4  port 8772 is taken (another dashboard serves it)  -> stop looping
#      (that one runs on; the task's 10-min trigger checks again)
#   anything else -> restart after 20 s
#
# Stop it: create run-logs\combo-dash\combo_dash.stop (the dash exits within
# ~2 s and this loop ends; the task's retries exit at once while the file
# exists). Delete the file to let the next 10-min trigger restart it.
# For good: also Unregister-ScheduledTask -TaskName 'KL combo-dash' -Confirm:$false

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
$DataDir = if ($env:COMBO_DASH_DIR) { $env:COMBO_DASH_DIR } else { Join-Path $Repo "run-logs\combo-dash" }

Set-Location $Repo
New-Item -ItemType Directory -Force $DataDir | Out-Null
$env:PYTHONIOENCODING = "utf-8"
if (-not $env:PYTHONPATH) { $env:PYTHONPATH = "C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages" }
# Windows PowerShell 5.1: make the *>> redirection below write UTF-8 like the launcher lines
$PSDefaultParameterValues['Out-File:Encoding'] = 'utf8'

while ($true) {
    $log = Join-Path $DataDir ("launcher-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: starting combo_dash.py"
    & $Python "$Repo\combo_dash.py" --port 8772 *>> $log
    $code = $LASTEXITCODE
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: dash exited with $code"
    if ($code -eq 3) {
        Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: stop file present; not restarting"
        exit 3
    }
    if ($code -eq 4) {
        Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: port 8772 is taken; this launcher exits"
        exit 4
    }
    Start-Sleep -Seconds 20
}
