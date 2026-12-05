# Launcher for the crypto WEEKLY one-touch market maker
# (crypto_touch_mm_weekly.py). Sibling of run_crypto_touch_mm.ps1; runs under
# Windows Task Scheduler (at logon), restarts the bot forever if it exits, and
# logs to run-logs\crypto-touch-weekly\<market>-YYYY-MM-DD.log.
# One scheduled task per market: pass -Market (and optionally -PollSecs).
#
# NOTE: as of 2026-08-05 Kalshi lists no open weekly crypto one-touch events,
# so a bot started here will log "no open weekly event" and idle (placing
# nothing) until one appears. Check with:
#     python crypto_touch_mm_weekly.py --discover
#
# No secrets live in this file: alert credentials are read from the user-level
# environment (HKCU\Environment) — set via
# [Environment]::SetEnvironmentVariable(..,'User').

param(
    [string]$Market = "BTC-MAX",
    [string]$PollSecs = "30"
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

Set-Location $Repo
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\crypto-touch-weekly") | Out-Null
# The Kraken/Coinbase data cache is shared with the monthly fleet on purpose
# (per-IP rate limits); make sure its directory exists even if that fleet is
# not running.
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\crypto-touch") | Out-Null

# CTW_*, not CMM_*: the weekly bot has its own namespace so it can never be
# retuned by (or retune) the 16 live monthly tasks.
$env:CTW_POLL_SECS = $PollSecs
$env:PYTHONIOENCODING = "utf-8"
# Task Scheduler sessions can lack APPDATA, which hides pip --user installs
# (requests/pytz/cryptography live in the user site-packages). Set PYTHONPATH
# inside the cmd line below — env set here has not reliably reached python
# under the task context.
$UserSite = "C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages"
# The task session may not inherit user env vars — pull alert creds from HKCU.
foreach ($v in "ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD") {
    if (-not (Get-Item "env:$v" -ErrorAction SilentlyContinue)) {
        $val = [Environment]::GetEnvironmentVariable($v, "User")
        if ($val) { Set-Item "env:$v" $val }
    }
}

function Get-DayLog {
    Join-Path $Repo ("run-logs\crypto-touch-weekly\{0}-{1}.log" -f $Market.ToLower(), (Get-Date -Format "yyyy-MM-dd"))
}

# One supervisor per market (crypto_launcher_guard.ps1): exit when this task
# run ends, stand by behind an older launcher, adopt a bot that is already up.
# Set up before the jitter sleep, while the task's wrapper is surely alive.
try {
    . (Join-Path $Repo "crypto_launcher_guard.ps1")
    Initialize-LauncherGuard -Launcher "run_crypto_touch_mm_weekly.ps1" -Wrapper "run_crypto_touch_mm_weekly_hidden.vbs" `
        -Bot "crypto_touch_mm_weekly.py" -ArgName "market" -ArgValue $Market `
        -GuardLog (Join-Path $Repo "run-logs\crypto-touch-weekly\launcher-guard.log")
} catch {
    Add-LogLine (Get-DayLog) "$(Get-Date -Format u) launcher: ! crypto_launcher_guard.ps1 failed to load ($_); not starting"
    exit 1
}

# Spread startups so the fleet doesn't hammer the data APIs simultaneously —
# Kraken temp-bans the IP.
Start-Sleep -Seconds (Get-Random -Maximum 45)

while ($true) {
    # The guard may hold us for days (standby / adopted bot): date the log after it.
    if (-not (Wait-LauncherTurn)) { exit 0 }
    $log = Get-DayLog
    Add-LogLine $log "$(Get-Date -Format u) launcher: starting weekly $Market live"
    # cmd-level redirection appends raw utf-8 bytes; PowerShell's *>> would
    # write UTF-16 and wrap stderr lines in NativeCommandError noise.
    Add-LogLine $log "launcher env: PYTHONPATH=$UserSite CTW_POLL_SECS=$env:CTW_POLL_SECS"
    $code = Invoke-GuardedBot "set PYTHONPATH=$UserSite&& set CTW_POLL_SECS=$PollSecs&& `"$Python`" `"$Repo\crypto_touch_mm_weekly.py`" --market $Market --live >> `"$log`" 2>&1" $Repo
    if ($null -eq $code) {
        Write-GuardLog "task ended ($GuardParentDesc gone); exiting, bot left running for the next task run to adopt"
        exit 0
    }
    Add-LogLine $log "$(Get-Date -Format u) launcher: bot exited (code $code); restarting in 30s"
    Start-Sleep -Seconds 30
}
