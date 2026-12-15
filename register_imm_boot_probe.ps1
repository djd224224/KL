# Registers "KL imm boot-probe" -- imm_boot_probe.py, the read-only check of whether the IMM
# could run with NOBODY LOGGED ON (2026-12-15).
#
# WHY. All 97 "KL *" tasks on this box run LogonType=Interactive, so after a reboot nothing
# trades until Jack logs in -- the IMM, the 31 crypto bots, the whole fleet. On 2026-12-15 the
# box also had RebootRequired/RebootPending set since the 09/26 boot (80 days), so an unplanned
# Windows restart would have left the account dark with ~4,000 orders resting to their TTL.
# The fix is a boot trigger, which needs the task to run S4U ("whether user is logged on or
# not"). NOTHING here has ever run that way, and a broken S4U context would fail SILENTLY at
# the next reboot. This probe proves the context FIRST: it trades nothing and places nothing,
# it loads the launcher env, loads the signing key and makes one read-only Kalshi call.
#
# THIS TASK IS S4U ON PURPOSE -- that is the whole point: it runs in the same session type a
# boot-triggered bot would get. Registering S4U needs an ELEVATED shell (SeTcbPrivilege);
# an unelevated one gets "Access is denied".
#
# Runs at boot (3 min in, so the network is up) and once a day at 03:10 ET, so the answer stays
# current and a Windows change that breaks the context shows up before a reboot needs it.
#
# Read it:   python imm_boot_probe.py           (interactive, for comparison)
#            type run-logs\boot-probe\last.json  (what the S4U run found: session 0 = S4U)
# Off:       Disable-ScheduledTask -TaskName 'KL imm boot-probe'
# Remove:    Unregister-ScheduledTask -TaskName 'KL imm boot-probe' -Confirm:$false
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
$TaskName = "KL imm boot-probe"
$Py = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
$Script = Join-Path $Repo "imm_boot_probe.py"

if (-not (Test-Path $Script)) { Write-Host "Missing $Script"; Done 1 }
if (-not (Test-Path $Py)) { Write-Host "Missing $Py"; Done 1 }
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
        ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Registering an S4U task needs an ELEVATED PowerShell -- this one is not."
    Write-Host "Run:  Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -NoExit -ExecutionPolicy Bypass -File ""$PSCommandPath""'"
    Done 1
}
New-Item -ItemType Directory -Force (Join-Path $Repo "run-logs\boot-probe") | Out-Null

$action = New-ScheduledTaskAction -Execute $Py `
    -Argument "`"$Script`" --quiet" -WorkingDirectory $Repo
# at boot, 3 minutes in (network/Tailscale up), and once a day so the answer stays current
$atBoot = New-ScheduledTaskTrigger -AtStartup
$atBoot.Delay = "PT3M"
$daily = New-ScheduledTaskTrigger -Daily -At "03:10"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -Priority 6
# S4U: runs whether or not Jack is logged on -- the context a boot-started bot would get
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Limited
$desc = "THE BOOT PROBE (2026-12-15): can the IMM run with nobody logged on? Read-only -- " +
        "loads the launcher env, loads the Kalshi key, one signed read; trades NOTHING. " +
        "Rows: run-logs\boot-probe. Gate for register_imm_boot_trigger.ps1. " +
        "Remove: Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger @($atBoot, $daily) `
    -Principal $principal -Settings $settings -Description $desc | Out-Null
Write-Host "registered '$TaskName' (S4U, at boot + daily 03:10)"
Write-Host "running it once now to get the answer..."
Start-ScheduledTask -TaskName $TaskName
Start-Sleep -Seconds 30
$info = Get-ScheduledTaskInfo -TaskName $TaskName
Write-Host ("last result: 0x{0:X}" -f $info.LastTaskResult)
$last = Join-Path $Repo "run-logs\boot-probe\last.json"
if (Test-Path $last) { Get-Content $last } else { Write-Host "no row written -- the probe did not run" }
Done 0
