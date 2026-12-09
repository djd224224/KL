# Registers "KL memguard" -- memguard.py run every minute: the box's memory guard (Jack
# 2026-12-08: "Yes, build it"). While free RAM is under its trigger, a Python job that a
# Claude Code session started and that holds over the demote line drops to low priority; one
# past the stop line is stopped and emailed. The bots, scheduled jobs, scheduled claude runs,
# Remote Control and Jack's own terminals are never touched. WATCH MODE first (memguard.MODE):
# it records what it would do and acts on nothing until the limits are set from a week of
# measured job sizes. Safe to re-run: -Force replaces the definition.
#
# COST: ~0.1 s a run (measured 12/08: one NtQuerySystemInformation read of every process,
# psutil only for the few command lines it needs); about 1-2 MB of samples a day, kept 30
# days (pruned once a UTC day, each file recorded in run-logs\memguard\pruned.jsonl first).
#
# WINDOWLESS via run_memguard_hidden.vbs (wscript //B), which waits and passes the exit code
# on. IgnoreNew so a slow run never stacks; the 5-minute limit is the backstop. Normal
# priority (4), not the default 7: the guard has to run when the box is short of RAM, and it
# raises its own memory and I/O priority to normal too. Interactive, like every KL task (the
# ALERT_EMAIL_* env vars are the user's).
#
# Status:  python memguard.py status        Measurement:  python memguard.py report --days 7
# Off:     create run-logs\memguard\OFF     (or Disable-ScheduledTask -TaskName 'KL memguard')
# Remove:  Unregister-ScheduledTask -TaskName 'KL memguard' -Confirm:$false
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL memguard"
$Vbs = Join-Path $Repo "run_memguard_hidden.vbs"
if (-not (Test-Path $Vbs)) {
    Write-Host "Missing $Vbs"
    exit 1
}
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\memguard") | Out-Null

$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B `"$Vbs`"" -WorkingDirectory $Repo
$first = (Get-Date).AddMinutes(1)
$first = $first.Date.AddHours($first.Hour).AddMinutes($first.Minute)
$every = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes 1)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -Priority 4
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$desc = "Memory guard (2026-12-08): every minute; while free RAM is low it demotes, then stops, a big " +
        "Python job that a Claude Code session started (watch mode first: it records only). " +
        "Rows: run-logs\memguard. Off: create run-logs\memguard\OFF. " +
        "Remove: Unregister-ScheduledTask -TaskName 'KL memguard' -Confirm:`$false"

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $every `
    -Principal $principal -Settings $settings -Description $desc | Out-Null

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: every minute from $first."
Write-Host "Rows:   $Repo\run-logs\memguard\samples_<UTC day>.jsonl"
Write-Host "Status: python $Repo\memguard.py status"
