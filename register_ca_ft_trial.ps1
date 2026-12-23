# Registers THE FOOT TRAFFIC LONGSHOT TRIAL's two tasks (Jack 2026-12-10: "1-2c only",
# to "Build it at up to 5c, $50 a market, with the $300 trial stop?"). Safe to re-run:
# -Force replaces each definition. Both END on their own (EndBoundary). The trial ran
# one period to 12/16, then to 12/31 ET (Jack 2026-12-14: "yes do it"), then to 1/31 ET
# (Jack 2026-12-23: "Yes", to "Should I extend the trial from 12/31 to 1/31?"): re-run this
# script to move the tasks, and keep their ends beside ca_ft_trial.py UNTIL
# (test_ca_ft_trial TestTheEnd checks it).
#
#   "KL ca-ft-trial"           every 15 min until 2027-02-01 01:00 local --
#                              run_ca_ft_trial_hidden.vbs -> ca_ft_trial.py --write
#                              (the trial's list; empty from 2027-02-01 05:00Z)
#   "KL imm ca-trial-report"   daily 08:45 local, 2026-12-11 to 2027-02-01 --
#                              run_ca_trial_report_hidden.vbs -> send_cheap_report.py --trial
#
# Triggers are local wall time with no UTC offset (StartBoundary), as register_cheap_tasks.ps1.
# Preview by hand:
#   python ca_ft_trial.py                       # dry: what it would list
#   python send_cheap_report.py --trial --dry
$Repo = "C:\Users\jackd\Documents\KL"
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\ca-ft-trial") | Out-Null
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

# the lister: IgnoreNew so a slow read never stacks two runs
$listSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$now = Get-Date
$first = $now.Date.AddHours($now.Hour).AddMinutes([math]::Ceiling(($now.Minute + 1) / 15) * 15)
$listEnd = Get-Date "2027-02-01T01:00:00"
$listTrigger = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes 15) `
    -RepetitionDuration ($listEnd - $first)
$listTrigger.StartBoundary = $first.ToString('s')
$listTrigger.EndBoundary = $listEnd.ToString('s')
$listSettings.DeleteExpiredTaskAfter = "P7D"
Register-ScheduledTask -TaskName "KL ca-ft-trial" -Force `
    -Action (New-ScheduledTaskAction -Execute "wscript.exe" `
        -Argument "//B `"$Repo\run_ca_ft_trial_hidden.vbs`"" -WorkingDirectory $Repo) `
    -Trigger $listTrigger -Principal $principal -Settings $listSettings | Out-Null

# the daily email: a 2h limit covers the cycle-log read and the 8x5min send retries
$mailSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
$mailSettings.DeleteExpiredTaskAfter = "P7D"
$mail = Get-Date "2026-12-11T08:45:00"
$mailTrigger = New-ScheduledTaskTrigger -Daily -At $mail
$mailTrigger.StartBoundary = $mail.ToString('s')
$mailTrigger.EndBoundary = (Get-Date "2027-02-01T12:00:00").ToString('s')
Register-ScheduledTask -TaskName "KL imm ca-trial-report" -Force `
    -Action (New-ScheduledTaskAction -Execute "wscript.exe" `
        -Argument "//B `"$Repo\run_ca_trial_report_hidden.vbs`"" -WorkingDirectory $Repo) `
    -Trigger $mailTrigger -Principal $principal -Settings $mailSettings | Out-Null

Get-ScheduledTask -TaskName "KL ca-ft-trial", "KL imm ca-trial-report" | Format-Table TaskName, State -AutoSize
Write-Host ("KL ca-ft-trial: every 15 min from {0} to {1}; KL imm ca-trial-report: daily 08:45, 12/11-02/01" -f
            $first.ToString("yyyy-MM-dd HH:mm"), $listEnd.ToString("yyyy-MM-dd HH:mm"))
