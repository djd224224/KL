# Registers "KL polymarket fair test" -- polymarket_imm.py --fair-test, the paper
# run of 2026-12-28 (Jack: "Do 1 and 3. Btw I previously had a Polymarket US test
# already"). PAPER: live reads, simulated orders. The bot refuses --live until
# run-logs\polymarket-imm\fair-test\test.json says "live": true, which is Jack's go.
#
# WINDOWLESS: pythonw.exe, as the dashboard server does. Two triggers: at logon,
# and every 15 minutes as a watchdog (IgnoreNew skips it while the bot runs, and
# the bot's own lock stops a second one). Positions, accruals and the day's totals
# survive a restart. Safe to re-run: -Force replaces the definition.
#
# Read:  python polymarket_imm_eval.py --fair-test
# Stop:  Stop-ScheduledTask "KL polymarket fair test"; Disable-ScheduledTask "KL polymarket fair test"
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL polymarket fair test"
$Script = Join-Path $Repo "polymarket_imm.py"

$pyw = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\pythonw.exe"
if (-not (Test-Path $pyw)) {
    Write-Host "pythonw.exe not found at $pyw -- edit this script's `$pyw and re-run."
    exit 1
}
if (-not (Test-Path (Join-Path $Repo "run-logs\polymarket-imm\fair-test\test.json"))) {
    Write-Host "No run-logs\polymarket-imm\fair-test\test.json: the budget and the pass bar live there."
    exit 1
}

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$Script`" --fair-test" -WorkingDirectory $Repo
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger @($atLogon, $watchdog) `
    -Principal $principal -Settings $settings | Out-Null
Start-ScheduledTask -TaskName $TaskName

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: at logon + 15-minute watchdog, $pyw. Paper only."
Write-Host "Log:     $Repo\run-logs\polymarket-imm\fair-test\paper\bot_<date>.log"
