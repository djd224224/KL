# Registers "KL risk-daemon" -- the independent risk daemon (risk_daemon.py) in SHADOW mode,
# R2 of the north star's risk workstream (run-logs/incentive-mm/daily_review/moat/northstar/
# risk_daemon.md). Jack 2026-12-09: "approve" (the task), "auto-release" (the ack).
#
# SHADOW: it reads the account every 5 minutes on its OWN Kalshi key (the user environment
# variables RISK_DAEMON_A_KALSHI_API_KEY_ID / RISK_DAEMON_A_KALSHI_PRIVATE_KEY_PATH) and the
# IMM's sinks, judges the 8 limits and logs what it would do to run-logs\risk\shadow_<ET day>.jsonl.
# It holds no cancel, HALT or order call.
#
# WINDOWLESS: pythonw.exe with --quiet (pythonw has no stdout). Two triggers: at logon, and
# every 15 minutes as a watchdog (IgnoreNew skips it while the daemon runs, so it only restarts
# one that died), plus Task Scheduler's own restart every minute on failure. Interactive logon
# like every KL task and the bot itself: it runs while Jack is signed in. Safe to re-run:
# -Force replaces the definition.
#
# Stop:  Stop-ScheduledTask "KL risk-daemon"; Disable-ScheduledTask "KL risk-daemon"
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL risk-daemon"
$Script = Join-Path $Repo "risk_daemon.py"

$pyw = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\pythonw.exe"
$sib = Get-ScheduledTask -TaskName "KL imm dashboard" -ErrorAction SilentlyContinue
if ($sib) {
    $exe = ($sib.Actions | Select-Object -First 1).Execute
    if ($exe -and ($exe -like "*pythonw.exe") -and (Test-Path $exe)) { $pyw = $exe }
}
if (-not (Test-Path $pyw)) {
    Write-Host "pythonw.exe not found at $pyw -- edit this script's `$pyw and re-run."
    exit 1
}
$kid = [Environment]::GetEnvironmentVariable("RISK_DAEMON_A_KALSHI_API_KEY_ID", "User")
$kpath = [Environment]::GetEnvironmentVariable("RISK_DAEMON_A_KALSHI_PRIVATE_KEY_PATH", "User")
if (-not $kid -or -not $kpath -or -not (Test-Path $kpath)) {
    Write-Host "Note: the daemon's own key is not fully set; limits 1, 2 and 8 will read no_key."
}

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$Script`" --quiet" -WorkingDirectory $Repo
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$watchdog = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 15)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger @($atLogon, $watchdog) `
    -Principal $principal -Settings $settings | Out-Null
Start-ScheduledTask -TaskName $TaskName

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: at logon + 15-minute watchdog, $pyw (shadow mode, every 5 minutes)."
Write-Host "Log:     $Repo\run-logs\risk\shadow_<ET day>.jsonl"
