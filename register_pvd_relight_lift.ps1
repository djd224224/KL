# Registers "KL pvd relight-lift <WAVE>": a one-time run of pvd_relight_lift.py, which gives a
# wave's hand offs (0s in its --size-mult-file) back their multiples at the next relight
# (Jack 2026-11-27, on the 102 w1111-elec2028 markets turned off under $0.75: "Yes, at the
# relight"). Safe to re-run: -Force replaces the definition.
#
# WHEN: once, at -At (UTC; default 2026-12-04 04:58Z = 23:58 ET 12/03, two minutes before the
# period's 05:00Z stop), converted to the box's local clock. StartWhenAvailable, so a trigger
# missed in standby runs at the next wake. The script refuses before its file's "after" and
# runs only once (it stamps "done" in run-logs\pvd-scan\lift_at_relight_<WAVE>.json).
#
# Preview by hand:   python pvd_relight_lift.py w1111-elec2028 --dry --now 2026-12-04T04:58:30Z
# Remove after it has run:
#   Unregister-ScheduledTask -TaskName 'KL pvd relight-lift w1111-elec2028' -Confirm:$false
param(
    [string]$Wave = "w1111-elec2028",
    [string]$At = "2026-12-04T04:58:00Z"
)
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL pvd relight-lift $Wave"
$Log = "$Repo\run-logs\pvd-scan\relight-lift-task.log"

$exe = "cmd.exe"
$arg = '/c "set PYTHONPATH=C:\Users\jackd\AppData\Roaming\Python\Python312\site-packages&& ' +
       '"C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe" ' +
       "`"$Repo\pvd_relight_lift.py`" $Wave >> `"$Log`" 2>&1`""
$start = ([datetime]::Parse($At, [Globalization.CultureInfo]::InvariantCulture,
          [Globalization.DateTimeStyles]::AdjustToUniversal -bor [Globalization.DateTimeStyles]::AssumeUniversal)).ToLocalTime()

$principal = (Get-ScheduledTask -TaskName "KL pvd-scan waves" -ErrorAction SilentlyContinue).Principal
if (-not $principal) {
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
}
# 1h: the script waits up to 15 min for a running wave pass, its tune up to 10 more
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName $TaskName -Force `
    -Action (New-ScheduledTaskAction -Execute $exe -Argument $arg -WorkingDirectory $Repo) `
    -Trigger (New-ScheduledTaskTrigger -Once -At $start) `
    -Principal $principal -Settings $settings | Out-Null

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host ("Registered: once at {0} local ({1} UTC), log {2}" -f
            $start.ToString("ddd yyyy-MM-dd HH:mm"), $At, $Log)
