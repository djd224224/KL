# Registers "KL payout-floor watch" -- the daily check for Kalshi's liquidity payout
# minimum moving from $1.00 to $0.01 (payout_floor_watch.py; Jack 2026-12-10: "keep an
# eye on it and make sure my systems and strategy adjust correspondingly"). Safe to
# re-run: -Force replaces the definition.
#
# WHEN: 09:20 local (the box runs on Eastern) every day. The trigger's StartBoundary is
# written as local wall time with no UTC offset, so it follows DST.
#
# WHAT IT RUNS: the comp-lead email task's own cmd.exe line with the script and log
# names swapped (the Python path and PYTHONPATH stay whatever the box uses). Literal
# paths are the fallback.
#
# NOT started on registration. Preview by hand instead:
#   python payout_floor_watch.py --dry
# Retire it once the switch plan (daily_review\moat\payout_floor_switch.md) has run:
#   python payout_floor_watch.py --retire
# and keep the task: a retired watch goes on reading the CFTC list for the rewards program's
# next filing (its term ends June 1, 2027).
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL payout-floor watch"
$Script = "payout_floor_watch.py"
$LogName = "payout-floor-task.log"
$Sibling = "KL imm comp lead"
$SiblingScript = "send_comp_lead_monitor.py"
$SiblingLog = "comp-lead-task.log"

$exe = $null; $arg = $null; $principal = $null; $from = ""
$t = Get-ScheduledTask -TaskName $Sibling -ErrorAction SilentlyContinue
if ($t) {
    $action = $t.Actions | Select-Object -First 1
    $candidate = ""
    if ($action.Arguments) {
        $candidate = $action.Arguments.Replace($SiblingScript, $Script).Replace($SiblingLog, $LogName)
    }
    # Only trust the copy if BOTH swaps landed.
    if ($candidate -like "*$Script*" -and $candidate -like "*$LogName*") {
        $exe = $action.Execute
        $arg = $candidate
        $principal = $t.Principal
        $from = $Sibling
    }
}
if (-not $arg) {
    $exe = "cmd.exe"
    $arg = '/c "set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& ' +
           '"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe" ' +
           "`"$Repo\$Script`" >> `"$Repo\run-logs\incentive-mm\$LogName`" 2>&1`""
    $from = "defaults (no comp-lead task found)"
}
if (-not $principal) {
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME `
        -LogonType Interactive -RunLevel Limited
}

New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\incentive-mm") | Out-Null

# StartWhenAvailable so a trigger missed in standby still runs; batteries allowed; 30 min
# covers three reads and the send retries.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

# local wall time, no offset (follows DST); the first run is the next 09:20
$first = (Get-Date).Date.AddHours(9).AddMinutes(20)
if ($first -le (Get-Date)) { $first = $first.AddDays(1) }
$trigger = New-ScheduledTaskTrigger -Daily -At $first
$trigger.StartBoundary = $first.ToString('s')

Register-ScheduledTask -TaskName $TaskName -Force `
    -Action (New-ScheduledTaskAction -Execute $exe -Argument $arg -WorkingDirectory $Repo) `
    -Trigger $trigger -Principal $principal -Settings $settings | Out-Null

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host ("Registered: daily 09:20 local time from {0} (command taken from {1})." -f
            $first.ToString("yyyy-MM-dd"), $from)
Write-Host "Preview without sending:  python $Repo\$Script --dry"
