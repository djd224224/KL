# Launcher for the Polymarket US incentive market maker (polymarket_imm.py).
# Restarts the bot forever if it exits and logs to
# run-logs\polymarket-imm\<mode>\polymarket-imm-YYYY-MM-DD.log.
#
# PAPER by default. -Live places real orders: only after the account has a
# cash deposit and a paper run has been reviewed (POLYMARKET_IMM.md).
#
# NOT REGISTERED AS A SCHEDULED TASK (deliberate). No secrets live here: the
# key is read from %USERPROFILE%\.polymarket_us\credentials.json.

param(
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
$Mode = if ($Live) { "live" } else { "paper" }
$LogDir = Join-Path $Repo "run-logs\polymarket-imm\$Mode"

Set-Location $Repo
New-Item -ItemType Directory -Force $LogDir | Out-Null
$env:PYTHONIOENCODING = "utf-8"

$BotArgs = @("$Repo\polymarket_imm.py")
if ($Live) { $BotArgs += "--live" }

while ($true) {
    $log = Join-Path $LogDir ("polymarket-imm-{0}.log" -f (Get-Date -Format "yyyy-MM-dd"))
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: starting ($Mode)"
    & $Python @BotArgs *>> $log
    Add-LogLine $log "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: exited with $LASTEXITCODE; restarting in 30s"
    Start-Sleep -Seconds 30
}
