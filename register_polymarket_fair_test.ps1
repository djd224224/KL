# Registers "KL polymarket fair test" -- polymarket_imm.py --fair-test. Paper from
# 2026-12-28 (Jack: "Do 1 and 3. Btw I previously had a Polymarket US test already"),
# LIVE from 2026-12-29 (Jack: "Start live"):
#   -Live   real orders; the bot refuses unless run-logs\polymarket-imm\fair-test\test.json
#           says "live": true. Also registers "KL polymarket watch" (polymarket_watch.py,
#           every 5 minutes: one email when the bot stops, hits a stop or passes a limit).
#   without it: paper, live reads and simulated orders.
# One task either way, so the two never run together. Stop a running one first:
#   Stop-ScheduledTask "KL polymarket fair test"
# For new code alone there is no need to register again: restart_polymarket.ps1.
#
# WINDOWLESS: pythonw.exe, as the dashboard server does. Two triggers: at logon,
# and every 15 minutes as a watchdog (IgnoreNew skips it while the bot runs, and
# the bot's own lock stops a second one). Positions, accruals and the day's totals
# survive a restart. Safe to re-run: -Force replaces the definition.
#
# Read:  python polymarket_imm_eval.py --fair-test [--live]
# Stop:  an empty file run-logs\polymarket-imm\HALT cancels every order and idles (that first:
#        a stopped process leaves its orders resting up to 15 minutes, for the next one). Then
#        Disable-ScheduledTask "KL polymarket fair test"; Stop-ScheduledTask "KL polymarket fair test"
param([switch]$Live)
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

$action = New-ScheduledTaskAction -Execute $pyw -Argument ("`"$Script`" --fair-test" + $(if ($Live) { " --live" })) -WorkingDirectory $Repo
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
$mode = if ($Live) { "live" } else { "paper" }
Write-Host "Registered: at logon + 15-minute watchdog, $pyw. Mode: $mode."
Write-Host "Log:     $Repo\run-logs\polymarket-imm\fair-test\$mode\bot_<date>.log"

if ($Live) {
    $Watch = Join-Path $Repo "polymarket_watch.py"
    $WatchLog = Join-Path $Repo "run-logs\polymarket-imm\fair-test\watch.log"
    $every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) `
        -RepetitionInterval (New-TimeSpan -Minutes 5)
    $quick = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
    Register-ScheduledTask -TaskName "KL polymarket watch" -Force -Trigger $every5 -Principal $principal `
        -Action (New-ScheduledTaskAction -Execute $pyw -Argument "`"$Watch`" --log `"$WatchLog`"" -WorkingDirectory $Repo) `
        -Settings $quick | Out-Null
    Get-ScheduledTask -TaskName "KL polymarket watch" | Format-Table TaskName, State -AutoSize
    Write-Host "Watch:   every 5 minutes, log $WatchLog"
}
