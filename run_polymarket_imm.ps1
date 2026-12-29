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
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: starting ($Mode)" | Add-Content -Path $log -Encoding utf8
    & $Python @BotArgs *>> $log
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') launcher: exited with $LASTEXITCODE; restarting in 30s" | Add-Content -Path $log -Encoding utf8
    Start-Sleep -Seconds 30
}
