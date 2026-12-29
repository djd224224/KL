# Registers "KL polymarket dashboard" -- pm_dashboard.py every 5 minutes (Jack
# 2026-12-29: "Build an IMM dashboard for Polymarket that's the same as the
# kalshi and have it on Tailscale too"). It writes
# run-logs\polymarket-imm\fair-test\dashboard\pm_dashboard.html from the bot's own
# files (a build takes about a second: no exchange, no keys), and the running
# "KL imm dashboard serve" puts it on the tailnet at /pm_dashboard.html.
#
# WINDOWLESS: pythonw.exe, as "KL imm dashboard" does. Safe to re-run: -Force
# replaces the definition. Started once here so the page exists at once.
# Off: Disable-ScheduledTask "KL polymarket dashboard" (the last page stays up).
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL polymarket dashboard"
$Script = Join-Path $Repo "pm_dashboard.py"
$Log = Join-Path $Repo "run-logs\polymarket-imm\fair-test\dashboard\dashboard-task.log"

$pyw = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\pythonw.exe"
if (-not (Test-Path $pyw)) {
    Write-Host "pythonw.exe not found at $pyw -- edit this script's `$pyw and re-run."
    exit 1
}
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$Script`" --log `"$Log`"" -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings | Out-Null
Start-ScheduledTask -TaskName $TaskName

Get-ScheduledTask -TaskName $TaskName | Format-Table TaskName, State -AutoSize
Write-Host "Registered: every 5 minutes with $pyw."
Write-Host "Page: http://127.0.0.1:8790/pm_dashboard.html, and /pm_dashboard.html on the tailnet address"
Write-Host "Log:  $Log"
