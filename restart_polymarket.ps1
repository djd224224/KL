# Restarts the Polymarket live bot and leaves its orders resting (Jack 2026-12-30: "Restarts should
# leave orders up to maximize quote time, like on kalshi"). Run it after new code has landed:
#   powershell -NoProfile -ExecutionPolicy Bypass -File restart_polymarket.ps1
#
# It asks with an empty file, RESTART, in the run's folder. The bot finishes its pass, saves what it
# was quoting, leaves its orders and ends; the task starts the new one, which takes the orders over
# at its first pass. A bot that does not answer in time is left running, and this ends with code 1.
#
# If this script dies between the two: the task's own trigger starts the bot within 15 minutes, by
# when its orders have expired, and polymarket_watch.py emails after 10 minutes without a pass.
#
# To cancel at a restart instead, as before: an empty file cancel_on_restart.txt in
# run-logs\polymarket-imm\fair-test\.
param([int]$WaitStop = 180, [int]$WaitStart = 240)
$Task = "KL polymarket fair test"
$Root = Join-Path $PSScriptRoot "run-logs\polymarket-imm"
$Dir = Join-Path $Root "fair-test\live"
$Ask = Join-Path $Dir "RESTART"
$Status = Join-Path $Dir "status.json"

function Say($text) { Write-Host "$(Get-Date -Format HH:mm:ss) $text" }
function Read-Status {
    # The bot replaces the file, so a read can hit the moment it is not there.
    foreach ($i in 1..10) {
        try { return Get-Content $Status -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop }
        catch { Start-Sleep -Milliseconds 200 }
    }
}
function Running { (Get-ScheduledTask -TaskName $Task).State -eq "Running" }

if (-not (Get-ScheduledTask -TaskName $Task -ErrorAction SilentlyContinue)) { Say "No task named $Task here."; exit 1 }
if (Test-Path (Join-Path $Root "HALT")) { Say "A HALT file is there: the bot will not quote until it is gone." }
$was = Read-Status
$last = $was

if (Running) {
    New-Item -ItemType File -Path $Ask -Force | Out-Null
    Say "Asked the bot to end after its pass ($(@($was.orders).Count) orders out)."
    $until = (Get-Date).AddSeconds($WaitStop)
    while ((Running) -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 250 }
    if (Running) {
        Remove-Item $Ask -Force -ErrorAction SilentlyContinue
        Say "It did not end in $WaitStop seconds and still runs, with its orders. Nothing changed."
        Say "To stop it by force (its orders stay too): Stop-ScheduledTask `"$Task`"; Start-ScheduledTask `"$Task`""
        exit 1
    }
    Say "It ended."
    $last = Read-Status
}
Start-ScheduledTask -TaskName $Task
Say "Started."

$until = (Get-Date).AddSeconds($WaitStart)
while ((Get-Date) -lt $until) {
    Start-Sleep -Milliseconds 500
    $now = Read-Status
    if ($now.started -ne $was.started -and $now.cycles -ge 1 -and $now.last_pass) {
        $gap = if ($last) { "$([math]::Round($now.last_pass - $last.last_pass)) seconds after the old bot's last" } else { "no earlier one" }
        Say "First pass done, $gap. $($now.kept) orders taken over, $(@($now.orders).Count) out now, $(@($now.markets).Count) markets."
        exit 0
    }
}
Say "No pass yet after $WaitStart seconds. Look at the log in $Dir."
Say "The old orders expire within 15 minutes. To cancel them now: python polymarket_imm.py --fair-test --cancel-all"
exit 1
