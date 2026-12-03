# Registers "KL weather-pnl-email": the weather bot's daily P&L email, made
# after Jane's (Jack 2026-11-30: "also create a version of daily Jane PnL
# email, for my weather bot"). Daily at 10:15 local (this PC runs on Eastern):
# Kalshi settles the Pacific cities' KXHIGH markets at about 10:07 ET. Wakes
# the PC, battery-safe, StartWhenAvailable so a trigger missed in standby runs
# at the next chance (the day's sent-marker keeps it to one email), one
# instance at a time, 75 min limit (up to 45 min waiting for settlement).
# Safe to re-run: -Force replaces the definition. To stop it:
#   Disable-ScheduledTask -TaskName 'KL weather-pnl-email'
$TaskName = "KL weather-pnl-email"
$settings = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 75)
$trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]"2026-11-30 10:15")
Register-ScheduledTask -TaskName $TaskName `
    -Description "Weather bot (KXHIGH) daily morning email, its only one since 12/03: yesterday / 7 / 30 days, what happened, yesterday by market, 4 weeks, cities; the bot's own fills, the newest days read from Kalshi when BigQuery's load is late (send_weather_pnl_email.py via run_weather_pnl_email.ps1). Output and task.log in run-logs\weather-pnl\." `
    -Action (New-ScheduledTaskAction -Execute "wscript.exe" `
        -Argument "//B `"C:\Users\jackd\Documents\KL\run_weather_pnl_email_hidden.vbs`"" `
        -WorkingDirectory "C:\Users\jackd\Documents\KL") `
    -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: daily 10:15 AM local (ET), from 2026-11-30."
