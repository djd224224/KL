# Registers "KL imm limits-audit" -- imm_limits_audit.py run --alert every 5 minutes: an
# independent, read-only check of the IMM's resting orders and positions against the limits
# its config files set (the wave list's sizes, OFF sides, stops and max_pos; the cheap-side
# list; the switch files; the hand stops; WAVE UNWIND AT FULL SIZE as the running bot has
# it). Jack 2026-12-05: "Yes, go live". Safe to re-run: -Force replaces the definition.
#
# ALERTS, email only (no --text): a breach seen on 2 runs >= 120 s apart, once per breach
# (a failed email is sent again next run); 6 failed runs in a row (30 min), once. A failed
# run = a Kalshi read failing or still going at 150 s, a truncated read, or any crash.
# COST: ~5 s and ~63 MB a run (measured 12/06); ~0.3 MB/day of rows, kept 60 days: after a
# run, once a UTC day, older day files go, each recorded first in limits_audit\pruned.jsonl
# (Jack 2026-12-06; IMM_LIMITS_AUDIT_KEEP_DAYS=0 keeps everything). No re-registration needed.
#
# WINDOWLESS via run_imm_limits_audit_hidden.vbs (wscript //B), which waits and passes the
# exit code on. IgnoreNew so a slow run never stacks; the audit stops itself at 150 s, and the
# 10-minute limit is only the backstop. Interactive, like every KL task (the ALERT_EMAIL_* and
# Kalshi key env vars are the user's). Default priority (7, below normal).
#
# Status: python imm_limits_audit.py status
# Remove: Unregister-ScheduledTask -TaskName 'KL imm limits-audit' -Confirm:$false
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL imm limits-audit"
$Vbs = Join-Path $Repo "run_imm_limits_audit_hidden.vbs"
if (-not (Test-Path $Vbs)) {
    Write-Host "Missing $Vbs"
    exit 1
}
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\incentive-mm\limits_audit") | Out-Null

$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B `"$Vbs`"" -WorkingDirectory $Repo
$first = (Get-Date).AddMinutes(1)
$first = $first.Date.AddHours($first.Hour).AddMinutes($first.Minute)
$every = New-ScheduledTaskTrigger -Once -At $first -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$desc = "IMM limits audit (2026-12-06): every 5 min, read-only: the IMM's resting orders and positions " +
        "vs its config limits; emails a breach seen on 2 runs, and 6 failed runs in a row. " +
        "Rows: run-logs\incentive-mm\limits_audit. Remove: Unregister-ScheduledTask -TaskName 'KL imm limits-audit' -Confirm:`$false"

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $every `
    -Principal $principal -Settings $settings -Description $desc | Out-Null

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: every 5 minutes from $first."
Write-Host "Rows:   $Repo\run-logs\incentive-mm\limits_audit\audit_<UTC day>.jsonl"
Write-Host "Status: python $Repo\imm_limits_audit.py status"
