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
# (one per line, # starts a comment) is never (re)started here, and a dashboard still running
# on it is stopped. Its wave's tune pass then logs "bank sizing SKIPPED" and leaves sizes as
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
$OffFile = Join-Path $KL 'run-logs\pvd-scan\dash_off.txt'
$NowU = (Get-Date).ToUniversalTime()
# -- off list parse --
$OffPorts = @()
$OnWindow = @{}
if (Test-Path $OffFile) {
    foreach ($raw in @(Get-Content $OffFile)) {
        $l = ($raw -replace '#.*$', '').Trim()
        if ($l -notmatch '^(\d+)(\s|$)') { continue }
        $wp = [int]$Matches[1]
        if ($l -match '^\d+\s+on\s+(\S+Z)\s+(\S+Z)$') {
            $wf = $Matches[1]; $wt = $Matches[2]; $from = $null; $to = $null
            try { $from = [DateTimeOffset]::Parse($wf, [Globalization.CultureInfo]::InvariantCulture).UtcDateTime } catch {}
            try { $to = [DateTimeOffset]::Parse($wt, [Globalization.CultureInfo]::InvariantCulture).UtcDateTime } catch {}
            if ($from -and $to -and $NowU -ge $from -and $NowU -lt $to) { $OnWindow[$wp] = "$wf to $wt"; continue }
        }
        $OffPorts += $wp
    }
}
# -- end off list parse --
foreach ($d in $Dash) {
    if ($OffPorts -contains [int]$d.Port) {
        $offScript = if ($d.Script) { $d.Script } else { 'imm_pvd_watch.py' }
        $running = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
            Where-Object { $_.CommandLine -like "*$([IO.Path]::GetFileNameWithoutExtension($offScript))*" -and $_.CommandLine -like "*--port*$($d.Port)*" })
        foreach ($x in $running) { Stop-Process -Id $x.ProcessId -Force -Confirm:$false -ErrorAction SilentlyContinue }
        $stopped = if ($running.Count) { " -> stopped pid $(($running | ForEach-Object { $_.ProcessId }) -join ',')" } else { '' }
        Say "$stamp keepalive :$($d.Port) off (dash_off.txt)$stopped"
        continue
    }
    if ($OnWindow.ContainsKey([int]$d.Port)) { Say "$stamp keepalive :$($d.Port) on window $($OnWindow[[int]$d.Port]) (dash_off.txt)" }
    $dir = Join-Path $KL ('run-logs\' + $d.Dir)
    $hist = Join-Path $dir 'history.json'
    $listening = [bool](Get-NetTCPConnection -LocalPort $d.Port -State Listen -ErrorAction SilentlyContinue)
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
