# Launcher for the AAA gas-price bot (gas_bot.py). Mirrors run_incentive_mm.ps1:
# runs under Windows Task Scheduler, logs to run-logs\gas-bot\, pulls alert
# creds from HKCU, restarts on exit (carry mode only).
#
# NOT REGISTERED AS A TASK YET (deliberate — see GAS_BOT_HANDOFF.md for the
# go-live checklist and Register-ScheduledTask commands).
#
# Modes:
#   -Mode snipe : one pass — wait inside the 02:50-04:40 ET window for the new
#                 AAA print, take stale quotes, exit. Schedule daily ~02:45 ET.
#   -Mode carry : continuous requote loop (restarts forever like the MM bots).
# Dry run unless -Live is passed.

param(
    [ValidateSet("snipe", "carry")] [string]$Mode = "carry",
    [switch]$Live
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

$Python = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
$Repo = "C:\Users\jackd\Documents\KL"

try { Start-Transcript -Path (Join-Path $Repo "run-logs\gas-bot\launcher-transcript.log") -Append | Out-Null } catch {}

Set-Location $Repo
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\gas-bot") | Out-Null

$env:PYTHONIOENCODING = "utf-8"
# Task Scheduler sessions can lack APPDATA (hides pip --user installs).
$UserSite = "C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages"
# The task session may not inherit user env vars — pull alert creds from HKCU.
foreach ($v in "ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD") {
    if (-not (Get-Item "env:$v" -ErrorAction SilentlyContinue)) {
        $val = [Environment]::GetEnvironmentVariable($v, "User")
        if ($val) { Set-Item "env:$v" $val }
    }
}

$LiveArg = if ($Live) { "--live" } else { "" }

while ($true) {
    $log = Join-Path $Repo ("run-logs\gas-bot\gas-bot-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
    Add-LogLine $log "$(Get-Date -Format u) launcher: starting gas_bot $Mode $(if ($Live) { 'LIVE' } else { 'DRY' })"
    # cmd-level redirection appends raw utf-8 bytes; PowerShell's *>> would
    # write UTF-16 and wrap stderr lines in NativeCommandError noise.
    & cmd.exe /c "set PYTHONPATH=$UserSite&& `"$Python`" `"$Repo\gas_bot.py`" --mode $Mode $LiveArg >> `"$log`" 2>&1"
    Add-LogLine $log "$(Get-Date -Format u) launcher: bot exited (code $LASTEXITCODE)"
    if ($Mode -eq "snipe") { break }   # one window per task run
    Start-Sleep -Seconds 30
}
