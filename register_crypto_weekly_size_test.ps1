# Registers "KL crypto-weekly-size-test": the check behind the weekly small
# coins' size test (crypto_weekly_size_test.py, Jack 2027-01-01: "Yes"). Every
# 15 minutes it marks the test's P&L, writes the off file at the $100 stop, and
# after the 2027-02-26 expiry settles it emails the readout once. The bots rest
# 2 contracts whenever its last good run is over 3 hours old. Battery-safe,
# one instance at a time, 10 min limit; the trigger ends by itself on 3/06.
# Safe to re-run: -Force replaces the definition. To stop it:
#   Unregister-ScheduledTask -TaskName 'KL crypto-weekly-size-test'
$TaskName = "KL crypto-weekly-size-test"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$start = (Get-Date).AddMinutes(1)
$trigger = New-ScheduledTaskTrigger -Once -At $start `
    -RepetitionInterval (New-TimeSpan -Minutes 15) `
    -RepetitionDuration ([datetime]"2027-03-06" - $start)
Register-ScheduledTask -TaskName $TaskName `
    -Description "Weekly small coins size test, 4 v 2 contracts a rung: P&L, `$100 stop, readout after 2027-02-26 (crypto_weekly_size_test.py --check). Log: run-logs\crypto-updown\weekly_size_test_task.log." `
    -Action (New-ScheduledTaskAction -Execute "wscript.exe" `
        -Argument "//B `"C:\Users\jackd\Documents\KL\run_crypto_weekly_size_test_hidden.vbs`"" `
        -WorkingDirectory "C:\Users\jackd\Documents\KL") `
    -Trigger $trigger -Settings $settings -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Get-ScheduledTaskInfo | Format-Table TaskName, NextRunTime -AutoSize
