# Registers "KL imm planned-reboot" -- a ONE-OFF task that runs imm_planned_reboot.ps1 at the
# time you pick inside the 19:00-00:00 ET window (Jack 2026-12-15: "yes schedule it for
# 19:00-00:00 ET"). It restarts the box after handing the IMM's book over, so no reward time
# is lost; see imm_planned_reboot.ps1's header for the five guards, every one of which aborts
# rather than reboots.
#
# ONE-OFF ON PURPOSE. This is not a recurring job: the leak it clears took 80 days to build.
# The task deletes nothing by itself -- remove it once the box is back.
#
# WHY S4U AND HIGHEST. S4U so it fires whether or not Jack is logged on at that hour (and
# because the same elevated session is already arming the boot trigger); RunLevel Highest so
# shutdown.exe has the privilege it needs. Needs an ELEVATED shell, like the other two.
#
#   .\register_imm_planned_reboot.ps1 -At "22:20"            # schedule it
#   .\register_imm_planned_reboot.ps1 -At "22:20" -DryRunTask # schedule a GUARD CHECK only:
#                                                             # it logs and reboots nothing
#   Get-ScheduledTaskInfo -TaskName 'KL imm planned-reboot'   # when it will run
#   Unregister-ScheduledTask -TaskName 'KL imm planned-reboot' -Confirm:$false   # call it off
#
# The run appends to run-logs\planned-reboot\reboot.log either way, so the morning after tells
# you what happened even if it aborted.
[CmdletBinding()]
param(
    [string]$At = "22:20",          # local = ET on this box; inside 19:00-00:00
    [switch]$DryRunTask,            # the task runs with -DryRun: guards only, no reboot
    [string]$WindowStart = "19:00",
    [string]$WindowEnd = "00:00"
)
$ErrorActionPreference = "Stop"
$Repo = "C:\Users\jackd\Documents\KL"
$TaskName = "KL imm planned-reboot"
$Script = Join-Path $Repo "imm_planned_reboot.ps1"
$LogDir = Join-Path $Repo "run-logs\planned-reboot"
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

if (-not (Test-Path $Script)) { Write-Host "Missing $Script"; Done 1 }
if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
        ).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "Registering this task needs an ELEVATED PowerShell -- this one is not."
    Write-Host "Run:  Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile -NoExit -ExecutionPolicy Bypass -File ""$PSCommandPath""'"
    Done 1
}

# the time has to be inside the window, or the script itself would just abort
$t = [datetime]::ParseExact($At, "HH:mm", $null)
$ws = [datetime]::ParseExact($WindowStart, "HH:mm", $null)
$we = [datetime]::ParseExact($WindowEnd, "HH:mm", $null)
$m = $t.Hour * 60 + $t.Minute
$a = $ws.Hour * 60 + $ws.Minute
$b = $we.Hour * 60 + $we.Minute
if ($b -le $a) { $b += 24 * 60 }
if (-not (($m -ge $a -and $m -lt $b) -or ($m + 1440 -ge $a -and $m + 1440 -lt $b))) {
    Write-Host "REFUSED: -At $At is outside $WindowStart-$WindowEnd, so the run would abort anyway."
    Done 2
}

# the next occurrence of $At (today if it is still ahead, else tomorrow)
$when = (Get-Date).Date.AddHours($t.Hour).AddMinutes($t.Minute)
if ($when -le (Get-Date)) { $when = $when.AddDays(1) }

$argline = "-NoProfile -ExecutionPolicy Bypass -File `"$Script`" -WindowStart $WindowStart -WindowEnd $WindowEnd"
if ($DryRunTask) { $argline += " -DryRun" }
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argline -WorkingDirectory $Repo
$trigger = New-ScheduledTaskTrigger -Once -At $when
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -Priority 4
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType S4U -RunLevel Highest
$desc = "THE PLANNED REBOOT (2026-12-15): hands the IMM's book over, then restarts the box, to " +
        "clear the 80-day token leak (1.07M tokens / 2.2 GB paged pool) and MoUsoCoreWorker's " +
        "9,422 threads. Five guards, all of which abort rather than reboot -- the first is that " +
        "'KL incentive_mm' must have a boot trigger, or the box comes back dark. " +
        "Log: run-logs\planned-reboot\reboot.log. Call it off: " +
        "Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"

Register-ScheduledTask -TaskName $TaskName -Force -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Description $desc | Out-Null
Write-Host "registered '$TaskName'$(if ($DryRunTask) { ' (GUARD CHECK ONLY -- it will not reboot)' })"
Write-Host "it runs once at: $($when.ToString('yyyy-MM-dd HH:mm')) local (= ET on this box)"
Write-Host ""
Write-Host "Check the guards now, without touching anything:"
Write-Host "  powershell -ExecutionPolicy Bypass -File `"$Script`" -DryRun"
Write-Host "Call it off:"
Write-Host "  Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"
Done 0
