# Registers "KL imm dashboard serve" -- the local web server behind the
# Tailscale route to the IMM dashboard (Jack 2026-11-28: "set up the Tailscale
# route"). imm_dashboard_serve.py listens on 127.0.0.1:8790 only and serves
# the one page; `tailscale serve --bg http://127.0.0.1:8790` publishes it on
# the box's https://<name>.<tailnet>.ts.net/ address to signed-in tailnet
# devices. Never `tailscale funnel`: that would put the book on the internet.
#
# WINDOWLESS: pythonw.exe, as the dashboard task does. Two triggers: at logon,
# and every 15 minutes as a watchdog (IgnoreNew skips it while the server
# runs, so it only restarts a server that died). Safe to re-run: -Force
# replaces the definition.
#
# Stop:  Stop-ScheduledTask "KL imm dashboard serve"; Disable-ScheduledTask "KL imm dashboard serve"
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL imm dashboard serve"
$Script = Join-Path $Repo "imm_dashboard_serve.py"

$pyw = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\pythonw.exe"
$sib = Get-ScheduledTask -TaskName "KL imm dashboard" -ErrorAction SilentlyContinue
if ($sib) {
    $exe = ($sib.Actions | Select-Object -First 1).Execute
    if ($exe -and (Test-Path $exe)) { $pyw = $exe }
}
if (-not (Test-Path $pyw)) {
    Write-Host "pythonw.exe not found at $pyw -- edit this script's `$pyw and re-run."
    exit 1
}

$action = New-ScheduledTaskAction -Execute $pyw -Argument "`"$Script`"" -WorkingDirectory $Repo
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
Write-Host "Registered: at logon + 15-minute watchdog, $pyw."
Write-Host "Serves:  http://127.0.0.1:8790/imm_dashboard.html"
Write-Host "Log:     $Repo\run-logs\incentive-mm\dashboard\serve.log"
