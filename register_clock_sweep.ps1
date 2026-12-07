# Registers "KL clock-sweep", the weekly clock-shift test sweep (clock_sweep/sweep.py,
# 2026-12-06). It runs every test module by name with the box's clock
# moved +7, +14 and +35 days, so a date bomb shows a week or more before it goes red.
# Its report, run-logs\incentive-mm\daily_review\moat\clock_sweep.json, feeds the 04:30
# daily review's section 0 flags: bombs, tests red on main, a stale or stopped sweep.
#
# A DRY RUN unless -Register: it prints what it would register and changes nothing.
# Registering a schedule is Jack's call (12/06: drafted, not registered).
#
# WHEN: Sundays 22:00 local time (the box runs on Eastern). The trigger is written as
# local wall time with no UTC offset, so it follows DST (see
# register_imm_unquoted_weekly.ps1). A sweep takes about 2-3 h at three shifts (on
# 12/04, two shifts of 183 modules took 84 min). So it ends before the 02:40 ET log
# retention and the 04:30 review.
#
# HOW: wscript //B clock_sweep\run_hidden.vbs, so no console window stays open for
# hours.
# - The sweep runs at below-normal priority, and waits for 600 MB of free RAM and for
#   any other test_incentive_mm run.
# - One sweep at a time: its own lock, plus IgnoreNew here.
# - StartWhenAvailable: a Sunday missed in standby runs when the box wakes.
# - It does not start on battery, and stops if the box goes on battery: a 2-3 h CPU
#   job on a laptop battery, and on battery the bot's cycles slow (11/28).
# - ExecutionTimeLimit 6 h.
#
# Stop one run: create KL\run-logs\clock-sweep\STOP. The sweep stops between runs and
# writes a partial report; delete the file to let the next one run.
# Stop it for good:
#   Unregister-ScheduledTask -TaskName 'KL clock-sweep' -Confirm:$false
# Run it now by hand, from KL:
#   python -m clock_sweep.sweep run
param([switch]$Register)
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL clock-sweep"
$Vbs = Join-Path $Repo "clock_sweep\run_hidden.vbs"
$Logs = Join-Path $Repo "run-logs\clock-sweep"
if (-not (Test-Path $Vbs)) {
    Write-Host "Missing $Vbs"
    exit 1
}

# local wall time, no offset (follows DST); the first run is the next Sunday 22:00
$first = (Get-Date).Date.AddHours(22)
while ($first.DayOfWeek -ne [DayOfWeek]::Sunday -or $first -le (Get-Date)) { $first = $first.AddDays(1) }
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At $first
$trigger.StartBoundary = $first.ToString('s')
$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B `"$Vbs`"" -WorkingDirectory $Repo
# no -AllowStartIfOnBatteries / -DontStopIfGoingOnBatteries: the defaults keep it off battery
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
$desc = "Weekly clock-shift test sweep (2026-12-06, clock_sweep/sweep.py): every test module by name at " +
        "+7/+14/+35 days. Report: run-logs\incentive-mm\daily_review\moat\clock_sweep.json (the daily " +
        "review's section 0). Logs: run-logs\clock-sweep. Stop: create run-logs\clock-sweep\STOP; for good, " +
        "Unregister-ScheduledTask -TaskName 'KL clock-sweep' -Confirm:`$false"

if (-not $Register) {
    Write-Host "DRY RUN: nothing registered. With -Register this would register:"
    Write-Host ("  task      {0}" -f $TaskName)
    Write-Host ("  trigger   weekly, Sundays 22:00 local time, first {0}" -f $first.ToString("yyyy-MM-dd HH:mm"))
    Write-Host ("  action    wscript.exe //B `"{0}`" (in {1})" -f $Vbs, $Repo)
    Write-Host ("  settings  StartWhenAvailable, IgnoreNew, a 6 h limit, no start on battery, stops on battery")
    Write-Host ("  principal {0}, interactive, limited" -f $env:USERNAME)
    Write-Host ("  logs      {0}" -f $Logs)
    $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($t) { Write-Host ("  NOTE: a task named {0} exists already ({1})" -f $TaskName, $t.State) }
    exit 0
}

New-Item -ItemType Directory -Force $Logs | Out-Null
Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Description $desc | Out-Null
$t = Get-ScheduledTask -TaskName $TaskName
$t | Format-Table TaskName, State -AutoSize
Write-Host ("Registered: Sundays 22:00 local time from {0}; not started now." -f $first.ToString("yyyy-MM-dd"))
Write-Host ("timeLimit={0} startOnBattery={1} stopOnBattery={2} multiple={3}" -f `
    $t.Settings.ExecutionTimeLimit, (-not $t.Settings.DisallowStartIfOnBatteries), `
    $t.Settings.StopIfGoingOnBatteries, $t.Settings.MultipleInstances)
Write-Host "Run it by hand: python -m clock_sweep.sweep run (from $Repo); the last report: python -m clock_sweep.sweep show"
