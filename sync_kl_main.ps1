# Plain git fast-forward sync of KL main. Replaces the Claude Desktop
# 'sync-kl-main' scheduled task (disabled 2026-07-08 after its agent runs
# hung and leaked a claude.exe process every 30 minutes).
#
# Runs from Windows Task Scheduler ('KL sync-kl-main', every 30 min) via
# run_sync_kl_main.vbs so no console window flashes.
#
# -Repo exists only for test_kl_sync_automerge.py's end-to-end test, which runs
# this script against a scratch repository; the task passes nothing.
param([string]$Repo = "C:\Users\jackd\Documents\KL")

# LOG LINES A READER CANNOT BLOCK (Jack 2026-12-05: "Yes, fix the logs", then
# "fix the other 29 scripts' logs too"). Add-Content's open is refused while
# Git Bash's tail -F follows the log (Claude sessions watch logs with it): the
# line fails "being used by another process" and is lost. This opens the log
# for append only, sharing read, write and delete, so a reader never blocks
# it, and Windows puts each write at the end of the file, so writers sharing
# one log (a crypto fleet's launcher-guard.log) never overwrite each other's
# lines. A busy file gets 5 tries over a second; it never throws. Every
# tracked KL script that writes a log carries this same copy;
# test_ps_log_lines.py keeps the copies identical and fails on Add-Content.
function Add-LogLine([string]$Path, [string]$Line) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($Line + "`r`n")
    for ($try = 1; $try -le 5; $try++) {
        try {
            $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
            $rights = [Security.AccessControl.FileSystemRights]::AppendData
            $share = [IO.FileShare]'ReadWrite, Delete'
            if ($PSVersionTable.PSEdition -eq 'Core') {
                # pwsh 7: FileStream has no constructor taking rights
                $fs = [IO.FileSystemAclExtensions]::Create([IO.FileInfo]::new($full),
                    [IO.FileMode]::Append, $rights, $share, 4096, [IO.FileOptions]::None, $null)
            } else {
                $fs = [IO.FileStream]::new($full, [IO.FileMode]::Append, $rights, $share,
                    4096, [IO.FileOptions]::None)
            }
            try { $fs.Write($bytes, 0, $bytes.Length) } finally { $fs.Dispose() }
            return
        } catch {
            [Threading.Thread]::Sleep(200)
        }
    }
}

$LiveRepo = "C:\Users\jackd\Documents\KL"
$Log = Join-Path $Repo "run-logs\sync-kl-main.log"
New-Item -ItemType Directory -Force (Split-Path $Log) | Out-Null

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
# THE FETCH IS CHECKED, NOT DISCARDED (Jack 2026-10-10: "yes fix the sync
# logging"). Its output used to go to Out-Null, so a failing fetch would leave
# origin/main stale and the merge below would still log "Already up to date"
# -- a broken sync read exactly like a healthy one. (The 10/10 scare that
# prompted this was not one: 3ffa643/8641439 were committed 23:30 ET 10/09 but
# only pushed at 07:26 ET 10/10, so the overnight "Already up to date" lines
# were true.) Now a failed fetch logs its exit code and git's message, and
# every run cross-checks KL's HEAD against what GitHub actually has (ls-remote),
# so a stale sync can't read as healthy. Problem lines start with "!".
$fetchOut = (git -C $Repo fetch origin 2>&1 | ForEach-Object { "$_" }) -join ' | '
$fetchRc = $LASTEXITCODE
if ($fetchRc -ne 0) {
    Add-LogLine $Log "$stamp ! FETCH FAILED (exit $fetchRc): $fetchOut"
}
$branch = (git -C $Repo branch --show-current 2>&1 | ForEach-Object { "$_" }) -join ''
$out = (git -C $Repo merge --ff-only origin/main 2>&1 | ForEach-Object { "$_" }) -join ' | '
$mergeRc = $LASTEXITCODE
# AUTO-MERGE (R-261125-02, Jack 2026-11-27: "Yes, build it"). The ff-only
# merge above refuses whenever the box's main holds commits GitHub lacks and
# GitHub main moved on too. The nightly high-temp digest did exactly that and
# wedged this sync for hours (11/24, 11/26). kl_sync_automerge.py merges only
# when every incoming path is under run-logs/ and the merge is clean: it
# computes the merge off the live tree, then fast-forwards, and a merged run
# logs "AUTO-MERGED" with no "!". Anything else (code on GitHub's side, a
# conflict, a dirty incoming file) still fails loudly here. Off switch:
# KL_SYNC_AUTO_MERGE=0, or the file run-logs\sync-auto-merge.off.
$autoLine = $null
if ($mergeRc -ne 0 -and $out -match 'Not possible to fast-forward') {
    $py = "C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe"
    if (-not (Test-Path $py)) { $py = "python" }
    try {
        $amOut = (& $py (Join-Path $Repo "kl_sync_automerge.py") --repo $Repo 2>&1 | ForEach-Object { "$_" }) -join ' | '
        $amRc = $LASTEXITCODE
    } catch {
        $amOut = "could not run kl_sync_automerge.py: $($_.Exception.Message)"
        $amRc = 2
    }
    if ($amRc -eq 0) {
        $out = "AUTO-MERGED: $amOut"
        $mergeRc = 0
    } else {
        $autoLine = "$stamp ! AUTO-MERGE refused (exit $amRc): $amOut"
    }
}
$mark = if ($mergeRc -ne 0) { "! MERGE FAILED (exit $mergeRc): " } else { "" }
$onBranch = if ($branch -and $branch -ne 'main') { " [! KL is on branch '$branch', not main]" } else { "" }
Add-LogLine $Log "$stamp $mark$out$onBranch"
if ($autoLine) { Add-LogLine $Log $autoLine }
# what GitHub has vs what KL runs (a fetch that "worked" but left KL behind
# shows up here too)
$remoteLine = (git -C $Repo ls-remote origin refs/heads/main 2>&1 | ForEach-Object { "$_" }) -join ' | '
$lsRc = $LASTEXITCODE
$head = (git -C $Repo rev-parse HEAD 2>&1 | ForEach-Object { "$_" }) -join ''
if ($lsRc -ne 0) {
    Add-LogLine $Log "$stamp ! ls-remote FAILED (exit $lsRc): $remoteLine"
} else {
    $remoteSha = ($remoteLine -split '\s+')[0]
    if ($remoteSha -and $head -and $remoteSha -ne $head) {
        $isAncestor = $false
        git -C $Repo merge-base --is-ancestor $remoteSha $head 2>$null
        if ($LASTEXITCODE -eq 0) { $isAncestor = $true }
        if (-not $isAncestor) {
            Add-LogLine $Log "$stamp ! BEHIND origin: GitHub main is $($remoteSha.Substring(0,7)), KL runs $($head.Substring(0,7))"
        }
    }
}

# Everything below acts on this machine: its scheduled tasks and the bot. A
# run against any other folder (the end-to-end test) stops here.
if ($Repo -ne $LiveRepo) { exit 0 }

# One-time bootstrap: the first sync after register_dashboard_task.ps1 lands,
# register the daily 7 AM dashboard rebuild and kick its first run — so the
# task appears on this machine with no manual step. No-op once it exists.
$dashTask = Get-ScheduledTask -TaskName "KL dashboards-daily" -ErrorAction SilentlyContinue
if (-not $dashTask) {
    $reg = Join-Path $Repo "register_dashboard_task.ps1"
    if (Test-Path $reg) {
        $regOut = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $reg 2>&1) -join ' | '
        $ok = [bool](Get-ScheduledTask -TaskName "KL dashboards-daily" -ErrorAction SilentlyContinue)
        Add-LogLine $Log "$stamp dashboard-task bootstrap: $(if ($ok) { 'registered' } else { 'FAILED (run register_dashboard_task.ps1 from an admin PowerShell)' }) | $regOut"
        if ($ok) { Start-ScheduledTask -TaskName "KL dashboards-daily" }
    }
} elseif ($dashTask.State -ne 'Running' -and
          -not (Test-Path (Join-Path $Repo "Kalshi-Settlements-archive.csv")) -and
          ((Test-Path (Join-Path $Repo "seed_settlements_*.csv")) -or
           (Test-Path (Join-Path $Repo "KalshiRecentActivitySettlement*.csv")))) {
    # A seed export was dropped in but the settlements archive hasn't been
    # built yet: run the rebuild now instead of waiting for the 7 AM slot.
    # Self-limiting — the archive exists after the first successful run.
    Start-ScheduledTask -TaskName "KL dashboards-daily"
    Add-LogLine $Log "$stamp dashboards kicked to build first settlements archive from seed"
} elseif ($dashTask.State -ne 'Running' -and
          -not (Test-Path (Join-Path $Repo "run-logs\dashboards-archive-v3.rebuilt")) -and
          (Test-Path (Join-Path $Repo "Kalshi-Settlements-archive.csv"))) {
    # One-time heal v3 (2026-09-03, supersedes the v2 dedup kick): the
    # merge's format auto-detect false-positived on real API pulls (a
    # fractional position pushes the floored avg-price column past the old
    # 1.5 threshold), so whole daily files were treated as cents — costs
    # /100, P&L ~= gross payout — and those rows are baked into the
    # archive. No dedup can repair them, so delete and rebuild clean: the
    # seed export (mid-June onward) plus today's API window re-cover the
    # archive's whole range. If the seed file has been removed, rebuild
    # anyway — a correct API-window archive beats a corrupt long one, and
    # re-dropping any seed later folds the older weeks back in.
    New-Item -ItemType File -Force (Join-Path $Repo "run-logs\dashboards-archive-v3.rebuilt") | Out-Null
    Remove-Item (Join-Path $Repo "Kalshi-Settlements-archive.csv") -Force
    Start-ScheduledTask -TaskName "KL dashboards-daily"
    $seedNote = if ((Test-Path (Join-Path $Repo "seed_settlements_*.csv")) -or
                    (Test-Path (Join-Path $Repo "KalshiRecentActivitySettlement*.csv"))) { "seed present" }
                else { "NO seed found - archive restarts at the API window; re-drop an export to recover mid-June onward" }
    Add-LogLine $Log "$stamp settlements archive deleted for v3 rebuild (cents-detector false positive, $seedNote); dashboards kicked"
}

# One-time bootstrap (2026-09-13): register the daily "new incentive
# programs" email once register_imm_new_programs.ps1 lands on main — same
# pattern as the dashboards task above, so the task appears on this machine
# with no manual step. No-op once it exists. Deliberately NOT started here:
# the first run of that email is its own seeding run and kicking it would
# fire it at an arbitrary minute; its next scheduled trigger is fine.
if (-not (Get-ScheduledTask -TaskName "KL imm new-programs" -ErrorAction SilentlyContinue)) {
    $npReg = Join-Path $Repo "register_imm_new_programs.ps1"
    if (Test-Path $npReg) {
        $npOut = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $npReg 2>&1) -join ' | '
        $npOk = [bool](Get-ScheduledTask -TaskName "KL imm new-programs" -ErrorAction SilentlyContinue)
        Add-LogLine $Log "$stamp imm new-programs bootstrap: $(if ($npOk) { 'registered' } else { 'FAILED (run register_imm_new_programs.ps1 from PowerShell)' }) | $npOut"
    }
}

# One-shot windowed IMM restart (Jack 2026-08-24 "restart for me at that
# time"): bumping $RestartRequest in a main push makes the NEXT sync run
# dispatch restart_imm.ps1 exactly once on this machine — the script itself
# waits for the :50-:05 hourly-temp dead window before killing the bot, and
# the launcher relaunches it on the freshly synced code. The done-stamp is
# LOCAL (run-logs\incentive-mm\ is untracked), so each request id fires
# once here; a future restart request = push a new id. Dispatched DETACHED
# on purpose: the window wait can be ~45 min and this sync runs every 30 —
# a blocking call would pile syncs up behind it. Note the two-tick latency:
# the sync that PULLS a new id is still executing the old script, so the
# id dispatches on the run after (~30-60 min post-push), then the window.
# Stamp is written AFTER a successful dispatch — a failed Start-Process
# retries next sync (a duplicate windowed restart is harmless; a silently
# lost one is not).
# -2: retry (2026-08-24 pm) — the first id's outcome was unobservable from
# the cloud side and KXTRUEV was still dark after a proven-good dry run;
# ids are cheap. Once the in-bot self-restart (incentive_mm
# code_change_exit_due) is running, future code deploys need no dispatch
# at all — this stays for env changes and belt-and-suspenders.
# 2026-09-02: belt-and-suspenders invoked for real — order-history
# forensics (imm_deploy_probe run 4) proved the bot padded and quoted
# KXMAMDANIMENTION-26SEP01 straight through its live window on 09-01
# (121 pad-priced orders to 14:41Z, 3,270 contracts filled), 34h after
# the live-event depth gate merged: the self-restart never fired, so the
# sync itself is the suspect. If THIS file's new id is executing, the
# sync recovered — dispatch the restart.
$RestartRequest = '20260902-event-depth-gate-deploy'
if ($RestartRequest) {
    $rrDir = Join-Path $Repo "run-logs\incentive-mm"
    $rrStamp = Join-Path $rrDir "restart_request_$RestartRequest.done"
    $rrScript = Join-Path $Repo "restart_imm.ps1"
    if (-not (Test-Path $rrStamp) -and (Test-Path $rrScript)) {
        New-Item -ItemType Directory -Force $rrDir | Out-Null
        $rrProc = Start-Process -PassThru -WindowStyle Hidden powershell.exe -ArgumentList @(
            "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $rrScript)
        if ($rrProc) {
            Add-LogLine $Log "$stamp restart request '$RestartRequest' dispatched (restart_imm.ps1 pid $($rrProc.Id), waits for :50-:05 window)"
            New-Item -ItemType File -Force $rrStamp | Out-Null
        } else {
            Add-LogLine $Log "$stamp ! restart request '$RestartRequest' FAILED to dispatch; will retry next sync"
        }
    }
}

# Cap the log at ~500 lines so it never grows unbounded
$lines = @(Get-Content $Log)
if ($lines.Count -gt 500) { $lines[-200..-1] | Set-Content -Path $Log -Encoding utf8 }
