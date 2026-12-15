# Gives "KL incentive_mm" a BOOT TRIGGER so the box recovers from a restart with nobody
# logged on (2026-12-15). GATED on the boot probe: it refuses unless a recent S4U probe run
# says the bot would have what it needs.
#
# WHAT IT CHANGES. The task keeps its logon trigger and gains an at-startup one, and its
# principal moves from LogonType=Interactive to S4U ("run whether user is logged on or not").
# Both triggers then work with no interactive session, and MultipleInstances=IgnoreNew keeps
# the two from stacking. The bot's own cross-account guard (attach_sibling) refuses a second
# instance while another is quoting, so a logon after a boot start cannot double-quote.
#
# WHY IT IS GATED. S4U is the one thing here nothing has ever used -- all 97 KL tasks are
# Interactive. If the S4U context cannot reach the launcher env or the Kalshi key, the task
# fails under BOTH triggers, which is strictly worse than today (today's logon trigger at
# least works). So this refuses to run until run-logs\boot-probe\last.json shows an ok run
# from session 0 (a real S4U run), no more than MaxAgeHours old.
#
#   1. elevated:  .\register_imm_boot_probe.ps1     # proves the context, writes last.json
#   2. read it:   type run-logs\boot-probe\last.json # want "ok": true and session_id 0
#   3. elevated:  .\register_imm_boot_trigger.ps1    # this script
#
# REVERT (back to exactly today's behaviour):
#   .\register_imm_boot_trigger.ps1 -Revert
# which restores LogonType=Interactive and drops the boot trigger.
#
# Registering or changing an S4U task needs an ELEVATED shell (SeTcbPrivilege).
[CmdletBinding()]
param(
    [switch]$Revert,
    [int]$MaxAgeHours = 48,
    [switch]$Force      # skip the probe gate (say why in chat before you use it)
)
$ErrorActionPreference = "Stop"

# A RUN MUST LEAVE EVIDENCE (2026-12-15). Launched with Start-Process -Verb RunAs this runs
# in a NEW window that closes the instant the script ends, so on 12/15 a run left nothing at
# all behind: no task registered, no registration event, and nothing on screen to say why
# (the elevation check had refused, or UAC was dismissed). Every run now appends a transcript
# to run-logs\boot-probe\register.log, and the window is told to stay open.
$LogDir = "C:\Users\jackd\Documents\KL\run-logs\boot-probe"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$LogPath = Join-Path $LogDir "register.log"
try { Start-Transcript -Path $LogPath -Append | Out-Null } catch { }
function Done([int]$code) {
    try { Stop-Transcript | Out-Null } catch { }
    Write-Host ""
    Write-Host "---- this run is logged in $LogPath ----"
    if ($Host.Name -eq "ConsoleHost" -and -not $env:KL_NO_PAUSE) {
        Write-Host "Press Enter to close..."
        try { [void][System.Console]::ReadLine() } catch { }
    }
    exit $code
}
Write-Host "=== $($MyInvocation.MyCommand.Name) $(Get-Date -Format u) ==="
Write-Host "elevated: $(([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator))"
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL incentive_mm"

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
        ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Changing an S4U principal needs an ELEVATED PowerShell -- this one is not."
    Write-Host "Run:  Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -NoExit -ExecutionPolicy Bypass -File ""$PSCommandPath""'"
    Done 1
}
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if (-not $task) { Write-Host "No task '$TaskName'"; Done 1 }

$settings = $task.Settings
$action = $task.Actions
$logon = $task.Triggers | Where-Object { $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' }

# AN EMPTY DESCRIPTION IS NOT A DESCRIPTION (2026-12-15). "KL incentive_mm" carries none, and
# Register-ScheduledTask REJECTS -Description "" ("the argument is null or empty") -- so
# passing the task's own description straight through failed after every guard had passed.
# The parameter is only supplied when there is something to supply; the arm path, which is
# changing what the task means, writes one when the task has none.
function New-RegArgs([object]$Trigger, [object]$Principal, [string]$Desc) {
    $a = @{ TaskName = $TaskName; Force = $true; Action = $action; Trigger = $Trigger
            Principal = $Principal; Settings = $settings }
    if (-not [string]::IsNullOrWhiteSpace($Desc)) { $a.Description = $Desc }
    return $a
}

if ($Revert) {
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    $reg = New-RegArgs $logon $principal $task.Description
    Register-ScheduledTask @reg | Out-Null
    Write-Host "reverted '$TaskName': Interactive, logon trigger only (today's behaviour)."
    Write-Host "The bot is NOT restarted; this only changes how it starts next time."
    Done 0
}

# ---- the gate: a recent, ok, session-0 probe run ----
$last = Join-Path $Repo "run-logs\boot-probe\last.json"
if (-not $Force) {
    if (-not (Test-Path $last)) {
        Write-Host "REFUSED: no $last -- run .\register_imm_boot_probe.ps1 (elevated) first."
        Done 2
    }
    $row = Get-Content $last -Raw | ConvertFrom-Json
    $age = ((Get-Date).ToUniversalTime() - [datetime]::Parse($row.at).ToUniversalTime()).TotalHours
    if (-not $row.ok) {
        Write-Host "REFUSED: the last probe says a boot-started bot would NOT work:"
        Write-Host "  $($row.verdict)"
        Done 2
    }
    if ($row.session.session_id -ne 0) {
        Write-Host ("REFUSED: the last probe ran in session $($row.session.session_id), not 0 -- " +
                    "that was an interactive run, so it proves nothing about S4U. " +
                    "Run the registered 'KL imm boot-probe' task.")
        Done 2
    }
    if ($age -gt $MaxAgeHours) {
        Write-Host ("REFUSED: the last probe is {0:N1} h old (limit $MaxAgeHours). Run it again." -f $age)
        Done 2
    }
    Write-Host ("probe gate OK: session 0, ok, {0:N1} h old" -f $age)
}

$atBoot = New-ScheduledTaskTrigger -AtStartup
$atBoot.Delay = "PT3M"      # let the network and Tailscale come up first
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Limited
$desc = $task.Description
if ([string]::IsNullOrWhiteSpace($desc)) {
    $desc = "The IMM bot. S4U with a boot trigger (2026-12-15) so the box recovers from a " +
            "restart with nobody logged on -- every other KL task waits for an interactive " +
            "logon. Proven by 'KL imm boot-probe' before this was armed. " +
            "Revert: register_imm_boot_trigger.ps1 -Revert"
}
$reg = New-RegArgs @($logon, $atBoot) $principal $desc
Register-ScheduledTask @reg | Out-Null
Write-Host "'$TaskName' now starts at boot (3 min in) as well as at logon, S4U."
Write-Host "The running bot is untouched -- this only changes how the next start happens."
Write-Host "Revert with:  .\register_imm_boot_trigger.ps1 -Revert"
Done 0
