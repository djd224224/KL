# Registers "KL polymarket code-watch" -- polymarket_code_watch.py tick every 2 minutes: when the
# Polymarket bot starts on changed python code and does not get back to half its orders in 12 min
# (18 while its order count still grows), the code it ran before goes back, the bot is restarted and
# Jack gets an email. Jack 2027-01-02: "Yes", to "Want me to build that automatic return to the old
# code for the Polymarket bot?". Safe to re-run: -Force replaces the definition.
#
# WINDOWLESS via run_polymarket_code_watch_hidden.vbs (wscript //B), which waits and passes the exit
# code on. IgnoreNew: a way back takes up to about 30 min and no second look starts beside it; the
# 60-minute limit is only the backstop. Interactive, like the bot's own task (the ALERT_EMAIL_* env
# vars are the user's). Default priority (7, below normal).
#
# Status: python polymarket_code_watch.py status
# Off:    an empty file run-logs\polymarket-imm\fair-test\code_watch_off.txt
# Remove: Unregister-ScheduledTask -TaskName 'KL polymarket code-watch' -Confirm:$false
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL polymarket code-watch"
$Vbs = Join-Path $Repo "run_polymarket_code_watch_hidden.vbs"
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
    -ExecutionTimeLimit (New-TimeSpan -Minutes 60)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$desc = "Polymarket code watch (2027-01-02): every 2 min: puts the Polymarket bot's old python code " +
        "back when new code stops the quoting, and emails. Off: run-logs\polymarket-imm\fair-test\code_watch_off.txt. " +
        "Remove: Unregister-ScheduledTask -TaskName 'KL polymarket code-watch' -Confirm:`$false"

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $every `
    -Principal $principal -Settings $settings -Description $desc | Out-Null

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: every 2 minutes from $first."
Write-Host "Status: python $Repo\polymarket_code_watch.py status"
