# Registers "KL imm mlb-nights": the nights pilot's morning email (Jack
# 2026-11-26: "give email daily report"). Daily at 07:15 local (this PC runs
# on Eastern), a quarter hour after each 00:00-07:00 ET quote window closes
# and before the 7:25 opportunistic email, from 11/27 with no end date: the
# script sends through the morning the pilot ends, by the bot's run config
# (IMM_ASTEST_MLB_UNTIL in run_incentive_mm.ps1; 12/31 05:00Z since 11/30),
# and nothing after. Until 11/30 the trigger ended 12/03 23:59, and
# extending the pilot to 12/31 left it behind (Jack 2026-11-30: "Yes, fix it
# here"). Wakes the PC, battery-safe, StartWhenAvailable so a trigger missed
# in standby runs at the next chance (the day's marker keeps it to one
# email), one instance at a time, 20 min limit.
# Safe to re-run: -Force replaces the definition. Remove after the pilot:
#   Unregister-ScheduledTask -TaskName 'KL imm mlb-nights' -Confirm:$false
$TaskName = "KL imm mlb-nights"
$settings = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
$trigger = New-ScheduledTaskTrigger -Daily -At ([datetime]"2026-11-27 07:15")
Register-ScheduledTask -TaskName $TaskName `
    -Description "Nights pilot (the night family, 00:00-07:00 ET, x3, to the end in the bot's run config): the morning email of the night's fills, modelled rewards, trading at last trade, positions, price moves and stops (send_mlb_nights_report.py via run_mlb_nights_report.ps1). Output and task.log in run-logs\incentive-mm\mlb_nights\." `
    -Action (New-ScheduledTaskAction -Execute "wscript.exe" `
        -Argument "//B `"C:\Users\jackd\Documents\KL\run_mlb_nights_report_hidden.vbs`"" `
        -WorkingDirectory "C:\Users\jackd\Documents\KL") `
    -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: daily 7:15 AM local (ET) from 2026-11-27, no end date (the script stops after the morning the pilot ends)."
