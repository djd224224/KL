# Registers THE LONGSHOT TRIAL's lister task (Jack 2026-12-14: "Yes, build it", to "Should
# I build a second longshot trial on the departures and headliner series (1-2c, $50 a
# market, its own $300 stop, skipping markets already decided)?"). Safe to re-run: -Force
# replaces the definition. It ENDS on its own (EndBoundary), beside ca_ft_trial.py LS_UNTIL
# (test_ca_ft_trial TestTheLongshotTrial checks it).
#
#   "KL ls-trial"   every 15 min until 2027-01-01 01:00 local --
#                   run_ls_trial_hidden.vbs -> ca_ft_trial.py --trial ls --write
#                   (the trial's list; empty from 2027-01-01 05:00Z)
#
# Its record is the daily review's "Longshot trial" row (1b) and its test row (1c); it has
# no email of its own.
# Triggers are local wall time with no UTC offset (StartBoundary), as register_cheap_tasks.ps1.
# Preview by hand:
#   python ca_ft_trial.py --trial ls            # dry: what it would list
$Repo = "C:\Users\jackd\Documents\KL"
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\ls-trial") | Out-Null
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

# IgnoreNew so a slow read never stacks two runs
$listSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$now = Get-Date
$first = $now.Date.AddHours($now.Hour).AddMinutes([math]::Ceiling(($now.Minute + 1) / 15) * 15)
$listEnd = Get-Date "2027-01-01T01:00:00"
$listTrigger = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes 15) `
    -RepetitionDuration ($listEnd - $first)
$listTrigger.StartBoundary = $first.ToString('s')
$listTrigger.EndBoundary = $listEnd.ToString('s')
$listSettings.DeleteExpiredTaskAfter = "P7D"
Register-ScheduledTask -TaskName "KL ls-trial" -Force `
    -Action (New-ScheduledTaskAction -Execute "wscript.exe" `
        -Argument "//B `"$Repo\run_ls_trial_hidden.vbs`"" -WorkingDirectory $Repo) `
    -Trigger $listTrigger -Principal $principal -Settings $listSettings | Out-Null

Get-ScheduledTask -TaskName "KL ls-trial" | Format-Table TaskName, State -AutoSize
Write-Host ("KL ls-trial: every 15 min from {0} to {1}" -f
            $first.ToString("yyyy-MM-dd HH:mm"), $listEnd.ToString("yyyy-MM-dd HH:mm"))
