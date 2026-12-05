# Registers THE MIRROR's two scheduled tasks (Jack 2026-12-05: "want to
# mirror IMM bot on a different kalshi account, and run both in parallel
# before eventually sunsetting the current kalshi account"), BOTH DISABLED:
# registering starts nothing and trades nothing. MIRROR_RUNBOOK.md says when
# to enable them (after the second account's key is in HKCU, A runs guarded
# and the probe-size knobs are in run-logs\incentive-mm-b\mirror_env.txt).
#
#   'KL incentive_mm b'       the mirror bot, at logon like 'KL incentive_mm':
#                             run_incentive_mm_b_hidden.vbs ->
#                             run_incentive_mm.ps1 -Probe -Instance b
#   'KL imm health-alert b'   its liveness alerter every 5 min, like
#                             'KL imm health-alert': run_imm_health_alert_b_hidden.vbs
#
# The watchdog ('KL crypto_touch_mm WATCHDOG' -> run_watchdog_hidden.vbs)
# already runs watchdog_imm_guard.ps1 -Instance b; it starts to cover the
# mirror once its task exists and is enabled. Nothing to register for it.
#
# Settings copy A's two tasks as they stood on the box 2026-12-05: Interactive
# principal, Limited, IgnoreNew, never stopped or refused on battery; the bot
# with no time limit (PT0S: without it Task Scheduler's 72 h default kills the
# wscript wrapper every 3 days, see fix_crypto_task_time_limit.ps1), the
# alerter with 5 minutes.
#
# Safe to re-run with -Force (it re-registers both, Disabled again). To undo:
#   Unregister-ScheduledTask -TaskName 'KL incentive_mm b' -Confirm:$false
#   Unregister-ScheduledTask -TaskName 'KL imm health-alert b' -Confirm:$false
param([switch]$Force)

$Repo = "C:\Users\jackd\Documents\KL"
$Tasks = @(
    @{ Name = "KL incentive_mm b"; Vbs = "run_incentive_mm_b_hidden.vbs" },
    @{ Name = "KL imm health-alert b"; Vbs = "run_imm_health_alert_b_hidden.vbs" }
)
foreach ($t in $Tasks) {
    if (-not (Test-Path (Join-Path $Repo $t.Vbs))) { Write-Host "Missing $($t.Vbs)"; exit 1 }
    if ((Get-ScheduledTask -TaskName $t.Name -ErrorAction SilentlyContinue) -and -not $Force) {
        Write-Host "'$($t.Name)' is already registered; -Force re-registers it (Disabled)"
        exit 1
    }
}

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

# the mirror bot
$action = New-ScheduledTaskAction -Execute "wscript.exe" `
    -Argument "//B `"$(Join-Path $Repo 'run_incentive_mm_b_hidden.vbs')`"" -WorkingDirectory $Repo
$logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -Disable
Register-ScheduledTask -TaskName "KL incentive_mm b" -Force -Action $action -Trigger $logon `
    -Principal $principal -Settings $settings `
    -Description ("THE MIRROR (2026-12-05): incentive_mm on the second Kalshi account " +
                  "(MIRROR_RUNBOOK.md). Logs: KL\run-logs\incentive-mm-b. Registered Disabled.") | Out-Null

# its liveness alerter
$action = New-ScheduledTaskAction -Execute "wscript.exe" `
    -Argument "//B `"$(Join-Path $Repo 'run_imm_health_alert_b_hidden.vbs')`"" -WorkingDirectory $Repo
$every5 = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -Disable
Register-ScheduledTask -TaskName "KL imm health-alert b" -Force -Action $action -Trigger $every5 `
    -Principal $principal -Settings $settings `
    -Description ("THE MIRROR's liveness alerter (2026-12-05, MIRROR_RUNBOOK.md): " +
                  "imm_health_alert.py with IMM_INSTANCE=b. Registered Disabled.") | Out-Null

foreach ($t in $Tasks) {
    Disable-ScheduledTask -TaskName $t.Name | Out-Null      # belt and braces: never armed here
    $s = Get-ScheduledTask -TaskName $t.Name
    Write-Host ("{0}: {1} (timeLimit={2}, multiple={3})" -f $s.TaskName, $s.State,
                $s.Settings.ExecutionTimeLimit, $s.Settings.MultipleInstances)
}
Write-Host "Both Disabled. Go-live: MIRROR_RUNBOOK.md, then Enable-ScheduledTask for each."
