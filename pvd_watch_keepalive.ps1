# Keepalive for the wave dashboards (imm_pvd_watch.py), run first by the
# "KL pvd-scan waves" task every 15 min. Jack 2026-11-07: "Yes, add it" -- the
# dashboards were started by hand and die with a reboot; bank-early sizing
# (pvd_wave_tune.py) reads the 8773 dashboard's history.json, so a dead or hung
# 8773 would leave every 2028 market at 200 a side.
# 2026-11-14 (Jack: "Yes, do 1-5"): the 8773 (2028 since 11/06) and 8771 (political
# 11/06) dashboards are RETIRED -- their markets are registry waves with their own
# dashboards (w1111-elec2028 / w1111-w28 / w1111-pol); history stays on disk.
#
# A dashboard is (re)started when its port isn't listening, or when it listens
# but its history.json hasn't been written for $StaleMin minutes (a hung poller).
# Add a wave: one more entry in $Dash (port, history dir, go-live, exact series).
#
# -AutoOnly (the task's last pass, after pass 7 has relit what it relit): only starts an
# off-list page whose wave now has a running period and whose port isn't listening; it
# logs nothing else and never stops or restarts a page (Jack 2026-12-08: "Yes, build it").
param([switch]$AutoOnly)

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

$ErrorActionPreference = 'Continue'
$KL = 'C:\Users\jackd\Documents\KL'
$Py = 'C:\Users\jackd\AppData\Local\Programs\Python\Python312\python.exe'
$StaleMin = 40
$Dash = @(
    # the 11/04 election wave = the list less the 11/06 waves (Exclude); fresh history from 02:26:40Z
    # (the old pvd-watch history was days stale: its first poll would have credited days at today's rate)
    @{ Port = 8774; Dir = 'pvd-watch-1104b'; GoLive = '2026-11-07T02:26:40Z';
       Exclude = 'KXHOUSERACE,KXDPRESPRIMARY,KXRPRESPRIMARY,KXPRESSTATE,KXPRESDISTRICT,KXPOPVOTE,KXGOVRACE,KXCHINA1,KXDPRESPRIMWIN,KXGOPDELMAJ,KXRPRESPRIMWIN,KXDEMDELMAJ,KXRPRESWINCOUNT,KXPAMINWAGE,KXDPRESWINCOUNT,KXRPRESSWEEP,KXTRUMPFIRSTENDORSE,KXGOPFIRSTWINNOM,KXJEFFRIESFIRST,KXDEMFIRSTWINNOM,KXWIMEDICAIDEXP,KXDPRESSWEEP,KXTHIRDPARTYSTATEWIN,KXRPRESFRACTURED,KXDPRESFRACTURED,KXDCSTATEHOODHOUSE,KXGOPIMPEACHVOTES,KXGOVTSHUTLENGTH,KXHAGCHAIR,KXHEDUCATIONCHAIR,KXHJUDICIARYRM,KXHOUSEEXPANDLAW,KXITALYEXITTAX,KXJUDGECOUNTYEAR,KXNPVICSTATES,KXNRCCCHAIR,KXOVERSIGHTRM,KXPRSTATEHOUSE,KXROEHOUSE,KXSBANKINGCHAIR,KXSCOTUSEXPANDHOUSE,KXSCOTUSEXPANDLAW,KXSCOTUSTERMHOUSE,KXSHELPRM,KXSJUDICIARYRM,KXTARIFFREPEAL,KXTRUMPGOPCONVICT,KXTPPRESPCT,KXTRUMPNOMNUM,KXWIRTWREPEAL,KXMINWAGEHOUSE,KXGAMEDICAIDEXP,KXKSMEDICAIDEXP,KXACASUBSIDYHOUSE,KXMEDICAIDWORKHOUSE,KXWIMARIJUANA,KXPUBLICOPTIONHOUSE,KXPAMARIJUANA' }
)
# the crypto after-events page (Jack 2026-11-14: "Yes, keep it alive"): imm_pvd_watch's page run by
# its own wrapper, which picks its markets from the programs feed (Script = the file to start).
# Ahead of the registry waves, so registry wave w1114-cryptoev (port 8783) keeps this page.
$Dash += @{ Port = 8783; Dir = 'crypto-event-watch'; GoLive = '2026-11-14T01:09:35Z'; Script = 'imm_crypto_event_watch.py' }
# Registry waves (pvd_waves.py add, the market-wave playbook): one dashboard each, and their
# series kept off the catch-all (Exclude) dashboards.
$RegFile = Join-Path $KL 'run-logs\pvd-scan\waves.json'
function ConvertTo-IsoUtc($v) {
    # A wave's go_live as imm_pvd_watch reads it (ISO UTC, Z). PowerShell 7's ConvertFrom-Json
    # turns '2026-11-11T12:13:09Z' into a [datetime] that [string] prints in the culture's format
    # ('11/11/2026 12:13:09'); the watch died on it (2026-12-07, a keepalive run from pwsh took
    # down :8778 and :8782). Windows PowerShell 5.1 keeps the text, which passes as it is.
    if ($v -is [datetime]) {
        $u = if ($v.Kind -eq [DateTimeKind]::Unspecified) { [datetime]::SpecifyKind($v, [DateTimeKind]::Utc) } else { $v.ToUniversalTime() }
        return $u.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture)
    }
    return [string]$v
}
$RegSeries = @()
if (Test-Path $RegFile) {
    try {
        $reg = Get-Content $RegFile -Raw | ConvertFrom-Json
        foreach ($p in $reg.waves.PSObject.Properties) {
            $w = $p.Value
            if ($w.enabled -eq $false) { continue }
            $all = @($w.series) + @($w.near) | Where-Object { $_ }
            $RegSeries += $all
            # a port a fixed entry above already serves keeps that entry's page (w1114-cryptoev
            # banks off the crypto page on 8783)
            if (@($Dash | Where-Object { $_.Port -eq [int]$w.port }).Count) { continue }
            $Dash += @{ Port = [int]$w.port; Dir = [string]$w.dir; GoLive = (ConvertTo-IsoUtc $w.go_live); Series = ($all -join ',') }
        }
    } catch { }
}
# phone access on the home network (imm_pvd_watch PHONE ACCESS): key in run-logs\pvd-scan\dash_token.txt
$TokFile = Join-Path $KL 'run-logs\pvd-scan\dash_token.txt'
if (Test-Path $TokFile) {
    $env:PVD_WATCH_TOKEN = (Get-Content $TokFile -Raw).Trim()
    $env:PVD_WATCH_HOST = '0.0.0.0'
}
$stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
# The task calls this with output to nul and it logs here itself: a dashboard
# started from a shell whose stdout is redirected to the task log inherits that
# handle and holds the log open, and every later ">> log" pass then fails.
$LogFile = Join-Path $KL 'run-logs\pvd-scan\waves-task.log'
function Say($m) { Add-LogLine $LogFile "$m"; $m }
# THE OFF LIST (Jack 2026-11-27, the box out of RAM: "the only wave dashboards i need are
# http://localhost:8778/, http://127.0.0.1:8782/"). A port in run-logs\pvd-scan\dash_off.txt
# (one per line, # starts a comment) is not (re)started here, and a dashboard still running
# on it is stopped -- except while its wave has a running period (A WAVE'S PERIOD, below). Its wave's tune pass then logs "bank sizing SKIPPED" and leaves sizes as
# they are, and the $1-floor resize skips on the dead read. Delete the port's line to bring
# its dashboard back at the next pass (every 15 min).
# A DATED ON-WINDOW (Jack 2026-12-03, the crypto relight 12/04-12/06: "Yes, turn it on for
# the crypto period"): "<port> on <from> <to>" in UTC, e.g.
#     8783  on 2026-12-04T02:00Z 2026-12-06T05:15Z
# keeps the port off except from <from> to <to>: the dashboard comes back for one program
# period and goes off again with nobody touching the file. A port line whose window doesn't
# parse (no Z, a bad date) keeps the port off. Open the window before the period's first
# quotes: a page back after days off credits nothing for the gap (imm_pvd_watch
# GAP_MAX_SECS) and banks from its first read on.
# A WAVE'S PERIOD BRINGS ITS PAGE BACK (Jack 2026-12-08, of "Build the keepalive change so a
# wave's page comes up by itself while that wave has a live period?": "Yes, build it"). An
# off-list port whose registry wave has list entries in a running period (`pvd_waves.py
# pages`: the wave's series, stop still ahead) runs its page like any other, and the first
# pass with none stops it again: a relit wave's $1-floor resize and bank sizing read its page
# (w1119-inx's page was off from 11/27 and its resize failed every pass, 1,696 times by
# 12/08). "<port> off" keeps a port off even then. The task's last pass runs this again with
# -AutoOnly, so a page whose wave pass 7 just relit starts that pass, not 15 min later. If
# `pages` fails, off-list pages are left as they are (none started, none stopped).
$OffFile = Join-Path $KL 'run-logs\pvd-scan\dash_off.txt'
$NowU = (Get-Date).ToUniversalTime()
# -- off list parse --
$OffPorts = @()
$HardOff = @()
$OnWindow = @{}
if (Test-Path $OffFile) {
    foreach ($raw in @(Get-Content $OffFile)) {
        $l = ($raw -replace '#.*$', '').Trim()
        if ($l -notmatch '^(\d+)(\s|$)') { continue }
        $wp = [int]$Matches[1]
        if ($l -match '^\d+\s+off$') { $HardOff += $wp; $OffPorts += $wp; continue }
        if ($l -match '^\d+\s+on\s+(\S+Z)\s+(\S+Z)$') {
            $wf = $Matches[1]; $wt = $Matches[2]; $from = $null; $to = $null
            try { $from = [DateTimeOffset]::Parse($wf, [Globalization.CultureInfo]::InvariantCulture).UtcDateTime } catch {}
            try { $to = [DateTimeOffset]::Parse($wt, [Globalization.CultureInfo]::InvariantCulture).UtcDateTime } catch {}
            if ($from -and $to -and $NowU -ge $from -and $NowU -lt $to) { $OnWindow[$wp] = "$wf to $wt"; continue }
        }
        $OffPorts += $wp
    }
}
# which off-list ports a wave's running period brings back ($AutoOn: port -> why)
$AutoOn = @{}
$PortWave = @{}
$PagesKnown = $true
$soft = @($OffPorts | Where-Object { $HardOff -notcontains $_ })
if ($soft.Count) {
    $rows = @(); $rc = -1
    try { $rows = @(& $Py (Join-Path $KL 'pvd_waves.py') pages 2>$null); $rc = $LASTEXITCODE } catch { $rc = -1 }
    if ($rc -eq 0) {
        foreach ($r in $rows) {
            if ("$r" -notmatch '^(\d+)\s+(\S+)\s+(\d+)\s+(\S+)$') { continue }
            $pp = [int]$Matches[1]
            $PortWave[$pp] = $Matches[2]
            if ([int]$Matches[3] -gt 0 -and $soft -contains $pp) {
                $AutoOn[$pp] = "$($Matches[2]) has $($Matches[3]) market(s) in a running period, to $($Matches[4])"
            }
        }
    } else {
        $PagesKnown = $false
        Say "$stamp keepalive: pvd_waves.py pages exited $rc -- off-list pages left as they are this pass"
    }
}
function Get-PageAction([int]$Port) {
    # auto = an off-list page its wave's period brings back; run = a page kept up; off = stopped;
    # hold = off-list, its wave's period unknown this pass (left as it is); skip = not -AutoOnly's
    if ($AutoOn.ContainsKey($Port)) { return 'auto' }
    if ($AutoOnly) { return 'skip' }
    if ($OffPorts -contains $Port) {
        if (-not $PagesKnown -and $HardOff -notcontains $Port) { return 'hold' }
        return 'off'
    }
    return 'run'
}
# -- end off list parse --
foreach ($d in $Dash) {
    $port = [int]$d.Port
    $act = Get-PageAction $port
    if ($act -eq 'skip') { continue }
    if ($act -eq 'hold') {
        Say "$stamp keepalive :$port left as it is (dash_off.txt; its wave's period unknown this pass)"
        continue
    }
    if ($act -eq 'off') {
        $offScript = if ($d.Script) { $d.Script } else { 'imm_pvd_watch.py' }
        $running = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
            Where-Object { $_.CommandLine -like "*$([IO.Path]::GetFileNameWithoutExtension($offScript))*" -and $_.CommandLine -like "*--port*$($d.Port)*" })
        foreach ($x in $running) { Stop-Process -Id $x.ProcessId -Force -Confirm:$false -ErrorAction SilentlyContinue }
        $stopped = if ($running.Count) { " -> stopped pid $(($running | ForEach-Object { $_.ProcessId }) -join ',')" } else { '' }
        $again = if ($PortWave.ContainsKey($port) -and $HardOff -notcontains $port) { "; on again while $($PortWave[$port]) has a running period" } else { '' }
        Say "$stamp keepalive :$($d.Port) off (dash_off.txt$again)$stopped"
        continue
    }
    if ($OnWindow.ContainsKey($port)) { Say "$stamp keepalive :$($d.Port) on window $($OnWindow[$port]) (dash_off.txt)" }
    $dir = Join-Path $KL ('run-logs\' + $d.Dir)
    $hist = Join-Path $dir 'history.json'
    $listening = [bool](Get-NetTCPConnection -LocalPort $d.Port -State Listen -ErrorAction SilentlyContinue)
    # -AutoOnly starts a page that is down and nothing else: pass 0 judges a hung one
    if ($AutoOnly -and $listening) { continue }
    if ($act -eq 'auto') { Say "$stamp keepalive :$($d.Port) on: $($AutoOn[$port]) (dash_off.txt: on while its wave has a period)" }
    $ageMin = if (Test-Path $hist) { ((Get-Date) - (Get-Item $hist).LastWriteTime).TotalMinutes } else { 1e9 }
    if ($listening -and $ageMin -le $StaleMin) {
        Say "$stamp keepalive :$($d.Port) ok (history $([math]::Round($ageMin)) min old)"
        continue
    }
    $why = if (-not $listening) { 'not listening' } else { "history $([math]::Round($ageMin)) min old (hung)" }
    $script = if ($d.Script) { $d.Script } else { 'imm_pvd_watch.py' }
    # a hung one still holds its port: stop that exact dashboard first
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.CommandLine -like "*$([IO.Path]::GetFileNameWithoutExtension($script))*" -and $_.CommandLine -like "*--port*$($d.Port)*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -Confirm:$false -ErrorAction SilentlyContinue }
    if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Force $dir | Out-Null }
    $env:PVD_WATCH_GO_LIVE = $d.GoLive
    $env:PVD_WATCH_DIR = $dir
    if ($d.Series) { $env:PVD_WATCH_SERIES = $d.Series } else { Remove-Item Env:PVD_WATCH_SERIES -ErrorAction SilentlyContinue }
    if ($d.Exclude) {
        $ex = $d.Exclude
        if ($RegSeries.Count) { $ex = $ex + ',' + ($RegSeries -join ',') }
        $env:PVD_WATCH_EXCLUDE = $ex
    } else { Remove-Item Env:PVD_WATCH_EXCLUDE -ErrorAction SilentlyContinue }
    $p = Start-Process -FilePath $Py -ArgumentList (Join-Path $KL $script), '--port', "$($d.Port)" `
        -WorkingDirectory $KL -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $dir 'watch.out.log') -RedirectStandardError (Join-Path $dir 'watch.err.log')
    Say "$stamp keepalive :$($d.Port) $why -> started pid $($p.Id)"
}
