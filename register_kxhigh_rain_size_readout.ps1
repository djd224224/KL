# Registers "KL kxhigh-rain-size-readout": the six-week readout of the weather
# bot's rain-day sizing (Jack 2026-12-23: "Yes", to scheduling it). 11:00
# local (this PC runs on Eastern) on 2027-01-13, and again on 1/14 and 1/15 in
# case the first run fails; the launcher's sent-marker keeps it to one email.
# Wakes the PC, battery-safe, StartWhenAvailable so a trigger missed in
# standby runs at the next chance, one instance at a time, 30 min limit.
# Safe to re-run: -Force replaces the definition. To stop it:
#   Unregister-ScheduledTask -TaskName 'KL kxhigh-rain-size-readout'
$TaskName = "KL kxhigh-rain-size-readout"
$settings = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
$triggers = "2027-01-13", "2027-01-14", "2027-01-15" |
    ForEach-Object { New-ScheduledTaskTrigger -Once -At ([datetime]"$_ 11:00") }
Register-ScheduledTask -TaskName $TaskName `
    -Description "Weather bot (KXHIGH) six-week readout of the rain-day sizing, market days Dec 02 - Jan 12, emailed once (kxhigh_rain_size_readout.py via run_kxhigh_rain_size_readout.ps1). Output and task.log in run-logs\kxhigh-rain-size\." `
    -Action (New-ScheduledTaskAction -Execute "wscript.exe" `
        -Argument "//B `"C:\Users\jackd\Documents\KL\run_kxhigh_rain_size_readout_hidden.vbs`"" `
        -WorkingDirectory "C:\Users\jackd\Documents\KL") `
    -Trigger $triggers -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo | Format-Table TaskName, NextRunTime -AutoSize
