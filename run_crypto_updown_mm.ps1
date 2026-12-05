# Launcher for the crypto ABOVE/BELOW market maker (crypto_updown_mm.py).
# Sibling of run_crypto_touch_mm.ps1; runs under Windows Task Scheduler (at
# logon), restarts the bot forever if it exits, and logs to
# run-logs\crypto-updown\<asset>-<cadence>-YYYY-MM-DD.log.
# One scheduled task per asset: pass -Asset (and optionally -Cadence/-PollSecs).
#
# These are TERMINAL binaries (settle on the price AT the hour), not one-touch.
# They are priced by a different model in a different module — do not point this
# launcher at crypto_touch_mm.py.
#
# No secrets live in this file: alert credentials are read from the user-level
# environment (HKCU\Environment).

param(
    [string]$Asset = "BTC",
    [string]$Cadence = "both",     # hourly | daily | weekly | both | all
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
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\crypto-updown") | Out-Null
# The Kraken/Coinbase data cache is shared with the one-touch fleet on purpose
# (per-IP rate limits); make sure its directory exists even if that fleet is off.
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\crypto-touch") | Out-Null

# CUD_*, not CMM_*: this bot has its own namespace so it can never be retuned
# by (or retune) the live one-touch tasks.
$env:CUD_POLL_SECS = $PollSecs
$env:PYTHONIOENCODING = "utf-8"
# The fleet-wide risk gate (crypto_risk.py, Jack 2026-11-30: "$300 per coin,
# $800 on 10%, $2000 on 20%", raised the same day: "raise to $500 per coin, $1.2k for all
# coins. then go live"): CRYPTO_RISK_GATE off | dry | on (on), and its limits
# -- the $ the whole crypto book may lose on a +-10% move in one coin, and on
# BTC +-10% / +-20% with every coin scaled by its 90-day beta. Dry logs what
# on would cut and quotes as before; on cuts. Same values in all three crypto launchers.
$RiskGate = "on"
$env:CRYPTO_RISK_GATE = $RiskGate
$env:CRYPTO_RISK_COIN_10 = "500"
$env:CRYPTO_RISK_ALL_10 = "1200"
$env:CRYPTO_RISK_ALL_20 = "2000"
$RiskEnv = "set CRYPTO_RISK_GATE=$RiskGate&& set CRYPTO_RISK_COIN_10=500&& set CRYPTO_RISK_ALL_10=1200&& set CRYPTO_RISK_ALL_20=2000&& "
# Task Scheduler sessions can lack APPDATA, which hides pip --user installs.
# Set PYTHONPATH inside the cmd line below — env set here has not reliably
# reached python under the task context.
$UserSite = "C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages"
foreach ($v in "ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD") {
    if (-not (Get-Item "env:$v" -ErrorAction SilentlyContinue)) {
        $val = [Environment]::GetEnvironmentVariable($v, "User")
        if ($val) { Set-Item "env:$v" $val }
    }
}

function Get-DayLog {
    # A comma cadence list ("daily,weekly") is sanitized for the filename.
    $CadenceTag = $Cadence.ToLower() -replace ",", "+"
    Join-Path $Repo ("run-logs\crypto-updown\{0}-{1}-{2}.log" -f $Asset.ToLower(), $CadenceTag, (Get-Date -Format "yyyy-MM-dd"))
}

# One supervisor per asset (crypto_launcher_guard.ps1): exit when this task
# run ends, stand by behind an older launcher, adopt a bot that is already up.
# Per ASSET, not asset+cadence: the bot's singleton lock is per asset.
# Set up before the jitter sleep, while the task's wrapper is surely alive.
try {
    . (Join-Path $Repo "crypto_launcher_guard.ps1")
    Initialize-LauncherGuard -Launcher "run_crypto_updown_mm.ps1" -Wrapper "run_crypto_updown_mm_hidden.vbs" `
        -Bot "crypto_updown_mm.py" -ArgName "asset" -ArgValue $Asset `
        -GuardLog (Join-Path $Repo "run-logs\crypto-updown\launcher-guard.log")
} catch {
    Add-LogLine (Get-DayLog) "$(Get-Date -Format u) launcher: ! crypto_launcher_guard.ps1 failed to load ($_); not starting"
    exit 1
}

# Spread startups so the fleet doesn't hammer the data APIs simultaneously.
Start-Sleep -Seconds (Get-Random -Maximum 45)

while ($true) {
    # The guard may hold us for days (standby / adopted bot): date the log after it.
    if (-not (Wait-LauncherTurn)) { exit 0 }
    $log = Get-DayLog
    Add-LogLine $log "$(Get-Date -Format u) launcher: starting updown $Asset ($Cadence) live"
    # cmd-level redirection appends raw utf-8 bytes; PowerShell's *>> would
    # write UTF-16 and wrap stderr lines in NativeCommandError noise.
    Add-LogLine $log "launcher env: PYTHONPATH=$UserSite CUD_POLL_SECS=$env:CUD_POLL_SECS CRYPTO_RISK_GATE=$env:CRYPTO_RISK_GATE"
    $code = Invoke-GuardedBot "set PYTHONPATH=$UserSite&& ${RiskEnv}set CUD_POLL_SECS=$PollSecs&& `"$Python`" `"$Repo\crypto_updown_mm.py`" --asset $Asset --cadence $Cadence --live >> `"$log`" 2>&1" $Repo
    if ($null -eq $code) {
        Write-GuardLog "task ended ($GuardParentDesc gone); exiting, bot left running for the next task run to adopt"
        exit 0
    }
    Add-LogLine $log "$(Get-Date -Format u) launcher: bot exited (code $code); restarting in 30s"
    Start-Sleep -Seconds 30
}
