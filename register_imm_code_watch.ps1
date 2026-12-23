# Registers "KL imm code-watch" -- imm_code_watch.py tick every 2 minutes: when the bot restarts
# itself on new python code and does not get back to half its quotes in 12 min (18 while it is still
# placing orders), the code it ran before goes back and Jack gets an email. Jack 2026-12-23: "Yes".
# Safe to re-run: -Force replaces the definition.
#
# WINDOWLESS via run_imm_code_watch_hidden.vbs (wscript //B), which waits and passes the exit code
# on. IgnoreNew: a way back takes up to about 45 min and no second look starts beside it; the
# 90-minute limit is only the backstop. Interactive, like every KL task but the bot's own (the
# ALERT_EMAIL_* and Kalshi key env vars are the user's). Default priority (7, below normal).
#
# Status: python imm_code_watch.py status
# Off:    an empty file run-logs\incentive-mm\code_watch.off
# Remove: Unregister-ScheduledTask -TaskName 'KL imm code-watch' -Confirm:$false
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL imm code-watch"
$Vbs = Join-Path $Repo "run_imm_code_watch_hidden.vbs"
if (-not (Test-Path $Vbs)) {
    Write-Host "Missing $Vbs"
    exit 1
}

$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B `"$Vbs`"" -WorkingDirectory $Repo
$first = (Get-Date).AddMinutes(1)
$first = $first.Date.AddHours($first.Hour).AddMinutes($first.Minute)
$every = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes 2)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 90)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$desc = "IMM code watch (2026-12-23): every 2 min: puts the bot's old python code back when new code " +
        "stops the quoting, and emails. Off: run-logs\incentive-mm\code_watch.off. " +
        "Remove: Unregister-ScheduledTask -TaskName 'KL imm code-watch' -Confirm:`$false"

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $every `
    -Principal $principal -Settings $settings -Description $desc | Out-Null

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: every 2 minutes from $first."
Write-Host "Status: python $Repo\imm_code_watch.py status"
