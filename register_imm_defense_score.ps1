# Registers "KL imm defense-score" -- P5's weekly defense score (imm_defense_score.py;
# Jack 2026-12-06: "build p5 and 7", P5: "Once a week, each defense would be scored by
# comparing live results with a replay run without it. A defense that costs more than it
# saves would be narrowed or switched to logging only."). Safe to re-run: -Force replaces
# the definition.
#
# WHEN: Sundays 09:30 local (the box runs on Eastern), after the three reports it reads
# have stored Saturday: toxic halts 07:15, lone-ref 07:50, join wait 08:20. The trigger's
# StartBoundary is local wall time with no UTC offset, so it follows DST.
#
# WHAT IT RUNS: the join-wait task's own cmd.exe line with the script, its --apply flag and
# the log swapped in (the Python path and PYTHONPATH stay whatever the box uses). Literal
# paths are the fallback.
#
# NOT started on registration. Preview by hand (report only, writes no overrides):
#   python imm_defense_score.py
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL imm defense-score"
$Script = "imm_defense_score.py"
$LogName = "defense-score-task.log"
$Sibling = "KL imm join-wait"
$SiblingScript = "send_join_wait_report.py"
$SiblingLog = "join-wait-task.log"

$exe = $null; $arg = $null; $principal = $null; $from = ""
$t = Get-ScheduledTask -TaskName $Sibling -ErrorAction SilentlyContinue
if ($t) {
    $action = $t.Actions | Select-Object -First 1
    $candidate = ""
    if ($action.Arguments) {
        # the script path is quoted: the flag goes after its closing quote
        $candidate = $action.Arguments.Replace("$SiblingScript`"", "$Script`" --apply").Replace($SiblingLog, $LogName)
    }
    # Only trust the copy if every swap landed.
    if ($candidate -like "*$Script`" --apply*" -and $candidate -like "*$LogName*") {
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
           "`"$Repo\$Script`" --apply >> `"$Repo\run-logs\incentive-mm\$LogName`" 2>&1`""
    $from = "defaults (no join-wait task found)"
}
if (-not $principal) {
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME `
        -LogonType Interactive -RunLevel Limited
}

New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\incentive-mm") | Out-Null

# StartWhenAvailable so a trigger missed in standby still runs; batteries allowed; a
# 30-minute limit (the score reads three small JSON files).
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

# local wall time, no offset (follows DST); the first run is the next Sunday 09:30
$first = (Get-Date).Date.AddHours(9).AddMinutes(30)
while ($first.DayOfWeek -ne [System.DayOfWeek]::Sunday -or $first -le (Get-Date)) {
    $first = $first.AddDays(1)
}
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At $first
$trigger.StartBoundary = $first.ToString('s')

Register-ScheduledTask -TaskName $TaskName -Force `
    -Action (New-ScheduledTaskAction -Execute $exe -Argument $arg -WorkingDirectory $Repo) `
    -Trigger $trigger -Principal $principal -Settings $settings | Out-Null

"command from: $from"
"first run: $($first.ToString('yyyy-MM-dd HH:mm')) local"
Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
