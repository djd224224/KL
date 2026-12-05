# Launcher for the NFL prop sniper (nfl_snipe_bot.py), a taker bot separate
# from the IMM. Restarts the bot if it exits and logs the bot's output to
# run-logs\nfl-snipe\launcher-YYYY-MM-DD.log (the bot keeps its own
# snipe_<date>.log, orders / fills jsonl and books beside it).
#
# DRY RUN by default. -Live trades, in the numbered Kalshi subaccount given by
# -Subaccount (Jack 2026-10-08: "yes subaccount, $250 at risk"): create and
# fund it first with kalshi_subaccount.py. $250 at risk is the bot's default
# total; -MaxRiskTotal overrides it.
#
# NOT REGISTERED AS A SCHEDULED TASK (deliberate, like the Polymarket bot):
# Jack starts it. Start it detached, e.g.
#   Start-Process powershell -WindowStyle Hidden -ArgumentList '-ExecutionPolicy','Bypass','-File','C:\Users\jackd\Documents\KL\run_nfl_snipe.ps1','-Live','-Subaccount','1'
# Stop: create run-logs\nfl-snipe\HALT (the bot idles while it exists), or end
# the powershell / python processes running run_nfl_snipe.ps1 / nfl_snipe_bot.py.

param(
    [switch]$Live,
    [int]$Subaccount = 0,
    [double]$MaxRiskTotal = 0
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
$LogDir = Join-Path $Repo "run-logs\nfl-snipe"

if ($Live -and $Subaccount -le 0) {
    Write-Host "-Live needs -Subaccount N (the bot trades its own subaccount; see kalshi_subaccount.py)"
    exit 1
}

Set-Location $Repo
New-Item -ItemType Directory -Force $LogDir | Out-Null
$env:PYTHONIOENCODING = "utf-8"

$BotArgs = @("$Repo\nfl_snipe_bot.py")
if ($Live) { $BotArgs += "--live" }
if ($Subaccount -gt 0) { $BotArgs += @("--subaccount", "$Subaccount") }
if ($MaxRiskTotal -gt 0) { $BotArgs += @("--max-risk-total", "$MaxRiskTotal") }
$Mode = if ($Live) { "live, subaccount $Subaccount" } else { "dry run" }

while ($true) {
    $log = Join-Path $LogDir ("launcher-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: starting ($Mode)"
    & $Python @BotArgs *>> $log
    $code = $LASTEXITCODE
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: exited with $code"
    if ($code -eq 2) {
        # 2 = refused to start (unfunded subaccount, unreadable balance): a restart would not help
        Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: not restarting (see above)"
        exit 2
    }
    Start-Sleep -Seconds 30
}
