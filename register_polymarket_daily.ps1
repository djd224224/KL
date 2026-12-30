# Registers "KL polymarket daily email" -- polymarket_daily.py at 7:15am ET (Jack
# 2026-12-29: "Build Daily email on Polymarket performance, similar to the kalshi
# daily review"), after the Kalshi review's 04:30 job, whose 2x figures it quotes.
#
# It runs every 15 minutes for 3 hours and sends once a day: the runs after the
# first do nothing unless the mail failed. The box's clock is ET.
#
# WINDOWLESS: pythonw.exe. Safe to re-run: -Force replaces the definition. It does
# not send on registration. By hand: python polymarket_daily.py --day D --dry (or --test).
# Off: Disable-ScheduledTask "KL polymarket daily email".
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL polymarket daily email"
$Script = Join-Path $Repo "polymarket_daily.py"
$Log = Join-Path $Repo "run-logs\polymarket-imm\fair-test\email\email-task.log"

$pyw = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\pythonw.exe"
if (-not (Test-Path $pyw)) {
    Write-Host "pythonw.exe not found at $pyw -- edit this script's `$pyw and re-run."
    exit 1
}
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$Script`" --log `"$Log`"" -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -Daily -At "7:15am"
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At "7:15am" `
    -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 3)).Repetition
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 14)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings | Out-Null

Get-ScheduledTaskInfo -TaskName $TaskName | Format-Table TaskName, NextRunTime -AutoSize
Write-Host "Registered: 7:15am, then every 15 minutes for 3 hours until it has gone out."
Write-Host "Log:  $Log"
