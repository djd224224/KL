# Shared by run_remote_control.ps1 (the Remote Control host launcher) and
# remote_control_check.ps1 (its hourly check). Dot-source it AFTER setting
# $Repo, $Claude, $LogDir and $LogPath.
#
# Jack 2026-10-12: "i do want to use remote control when i dont have access to
# PC. ensure that im never in a position where i cant access". That day the
# host had been down since 9/26 and nothing said so, and the /login it runs on
# had expired ("OAuth session expired and could not be refreshed") while
# `claude auth status` still reported loggedIn=true.

# ASCII only: Windows PowerShell 5.1 reads a BOM-less script as ANSI.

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

function Write-Log($msg) {
    Add-LogLine $LogPath ("{0:u} {1}" -f (Get-Date), $msg)
}

# Task Scheduler sessions do not reliably inherit user env vars (same reason
# the recap launcher pulls its Kalshi key from HKCU).
function Import-AlertEnv {
    foreach ($n in 'ALERT_EMAIL_FROM','ALERT_EMAIL_PASSWORD','ALERT_EMAIL_TO') {
        if (-not (Get-Item "env:$n" -ErrorAction SilentlyContinue)) {
            try {
                Set-Item "env:$n" (Get-ItemProperty -Path "HKCU:\Environment" -Name $n -ErrorAction Stop).$n
            } catch {}
        }
    }
}

function Send-Alert($subject, $body) {
    Import-AlertEnv
    try {
        python (Join-Path $Repo "send_alert_email.py") $subject $body 2>&1 |
            ForEach-Object { Add-LogLine $LogPath "$_" }
        return ($LASTEXITCODE -eq 0)
    } catch {
        Write-Log "alert email itself failed: $_"
        return $false
    }
}

# ALERT THROTTLE: one file per trouble, run-logs\remote-control\alert_<key>.txt,
# holding when its email last went out. The 5-minute retry trigger relaunches
# a host that keeps failing, so without this a dead login would email every 5
# minutes. Re-sent every $hours while the trouble lasts; Clear-Alert re-arms it
# and sends one all-clear.
function Send-AlertThrottled($key, $hours, $subject, $body) {
    $f = Join-Path $LogDir "alert_$key.txt"
    if (Test-Path $f) {
        try {
            $last = [datetime]::Parse((Get-Content -Raw $f).Trim(), $null,
                [Globalization.DateTimeStyles]::RoundtripKind).ToUniversalTime()
            if (((Get-Date).ToUniversalTime() - $last).TotalHours -lt $hours) {
                Write-Log "alert '$key' held (last sent $($last.ToString('u')))"
                return
            }
        } catch {}
    }
    if (Send-Alert $subject $body) {
        (Get-Date).ToUniversalTime().ToString('o') | Set-Content -Path $f -Encoding ascii
    }
}

function Clear-Alert($key, $subject, $body) {
    $f = Join-Path $LogDir "alert_$key.txt"
    if (-not (Test-Path $f)) { return }
    Remove-Item $f -ErrorAction SilentlyContinue
    Write-Log "alert '$key' cleared"
    if ($subject) { [void](Send-Alert $subject $body) }
}

# What a dead login looks like in the CLI's output (10/12: "Failed to
# authenticate: OAuth session expired and could not be refreshed"; the host
# printed an expired-token 401 as plain text before).
$LoginErrorRe = 'failed to authenticate|oauth (session|token)|could not be refreshed|' +
                'not logged in|run /login|log ?in again|sign ?in again|' +
                'authentication_error|invalid api key|\b401\b'

# LOGIN PROBE: one REAL request on the stored /login credentials. `claude auth
# status` cannot tell a dead login from a live one (it said loggedIn=true all
# through the 10/12 outage). Remote Control needs the full /login -- a `claude
# setup-token` token can't establish it -- so the probe drops the token and
# API-key variables to test exactly the login the host runs on. Haiku, no MCP,
# no saved session: a few cents of plan usage.
# Returns @{ ok; auth; why }. auth = the LOGIN is dead (alert). ok and auth
# both false = timeout / network: the host reconnects by itself when the
# network returns, so that is no reason to keep it down.
#
# With -Token (2026-12-28) the same request runs on that token instead: the
# one-year `claude setup-token` token the scheduled Claude jobs use. On
# 2026-12-27 it was revoked in the same minute as the /login and nothing
# noticed until the 04:30 review failed on it 12 hours later.
function Test-ClaudeLogin([string]$Token = "") {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Claude
    $psi.Arguments = '-p "Reply with the single word OK." --output-format text ' +
                     '--model haiku --no-session-persistence --strict-mcp-config'
    $psi.WorkingDirectory = $Repo
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    foreach ($v in 'CLAUDE_CODE_OAUTH_TOKEN','ANTHROPIC_API_KEY','ANTHROPIC_AUTH_TOKEN') {
        if ($psi.EnvironmentVariables.ContainsKey($v)) { $psi.EnvironmentVariables.Remove($v) }
    }
    if ($Token) { $psi.EnvironmentVariables['CLAUDE_CODE_OAUTH_TOKEN'] = $Token }
    try {
        $p = [System.Diagnostics.Process]::Start($psi)
    } catch {
        return @{ ok = $false; auth = $false; why = "probe could not start: $_" }
    }
    $p.StandardInput.Close()
    $o = $p.StandardOutput.ReadToEndAsync()
    $e = $p.StandardError.ReadToEndAsync()
    if (-not $p.WaitForExit(180000)) {
        try { $p.Kill() } catch {}
        return @{ ok = $false; auth = $false; why = "probe timed out after 3 min" }
    }
    $out = [regex]::Replace(($o.Result + "`n" + $e.Result), "$([char]27)\[[0-9;?]*[A-Za-z]", '').Trim()
    if ($p.ExitCode -eq 0 -and $out -match '\bOK\b') {
        return @{ ok = $true; auth = $false; why = "" }
    }
    $tail = (($out -split "`r?`n") | Where-Object { $_.Trim() } | Select-Object -Last 2) -join ' | '
    return @{ ok = $false; auth = [bool]($out -match $LoginErrorRe); why = "exit $($p.ExitCode): $tail" }
}

# The one-year token the scheduled Claude jobs run on, read as their launchers
# read it (run_imm_daily_review.ps1): "" when there is no file or no token in
# it, and those jobs then use the stored /login. Never logged.
$ResearchTokenFile = Join-Path $env:USERPROFILE ".claude\imm-research-token.txt"
function Get-ResearchToken {
    if (-not (Test-Path $ResearchTokenFile)) { return "" }
    $raw = [string](Get-Content -Raw -Path $ResearchTokenFile -ErrorAction SilentlyContinue)
    $m = [regex]::Match($raw, 'sk-ant-[A-Za-z0-9_-]{20,}')
    if ($m.Success) { return $m.Value }
    if ($raw.Trim() -and $raw.Trim() -notmatch '\s') { return $raw.Trim() }
    return ""
}

# THE ALERT EMAIL'S OWN SIGN-IN (2026-12-28). Every alert on the box goes out
# through one Gmail app password; when it dies (12/27: a Google password
# change cancelled it) no alert can say so. alert_email_check.py signs in and
# out without sending: exit 0 works, 3 refused on every try, anything else =
# could not tell (network, python). Returns @{ state = ok|refused|unknown; why }.
function Test-AlertEmailLogin {
    try {
        $out = (python (Join-Path $Repo "alert_email_check.py") 2>&1 | Out-String).Trim()
        $code = $LASTEXITCODE
    } catch {
        return @{ state = 'unknown'; why = "probe could not start: $_" }
    }
    $line = (($out -split "`r?`n") | Where-Object { $_.Trim() } | Select-Object -Last 1)
    if ($code -eq 0) { return @{ state = 'ok'; why = '' } }
    if ($code -eq 3) { return @{ state = 'refused'; why = "$line" } }
    return @{ state = 'unknown'; why = "exit ${code}: $line" }
}

# The host process(es) for this session name, as [CimInstance]s.
function Get-HostProcesses($sessionName) {
    # PowerShell unrolls a returned array, and a lone CimInstance has no
    # usable .Count: callers wrap the call in @() before counting.
    try {
        return @(Get-CimInstance Win32_Process -Filter "Name='claude.exe'" -ErrorAction Stop |
            Where-Object { $_.CommandLine -and $_.CommandLine -like '*remote-control*' -and
                           $_.CommandLine -like "*$sessionName*" })
    } catch {
        return @()
    }
}

# A forced restart stops the WHOLE chain first. Ending the task kills the
# wscript wrapper but is not guaranteed to take the powershell launcher under
# it (the IMM bot's wrapper notes the same, 2026-08-01), and a surviving
# launcher keeps relaunching its host: a second host would register
# 'trading-box' twice. So: every run_remote_control.ps1 powershell, then its
# hosts, then the task.
function Stop-LauncherChain($taskName, $sessionName) {
    Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    try {
        Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction Stop |
            Where-Object { $_.CommandLine -and $_.CommandLine -like '*run_remote_control.ps1*' -and
                           $_.ProcessId -ne $PID } |
            ForEach-Object {
                Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
                Write-Log "stopped launcher pid=$($_.ProcessId)"
            }
    } catch {
        Write-Log "launcher sweep failed (non-fatal): $_"
    }
    foreach ($h in (Get-HostProcesses $sessionName)) {
        Stop-Process -Id $h.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Log "stopped host pid=$($h.ProcessId)"
    }
}

$LoginDeadBody = ("The claude CLI login on the trading box has expired, so the Remote " +
    "Control host 'trading-box' can NOT be reached from your phone until you " +
    "sign in again on the PC:`n`n" +
    "    claude auth login`n`n" +
    "The host retries every 5 minutes by itself and comes back on its own " +
    "once the login works; you get an all-clear email then.`n`n" +
    "Still reachable meanwhile, probably: sessions open in the Claude desktop " +
    "app (it signs in on its own) and any remote-desktop tool you set up.`n" +
    "The scheduled Claude jobs (daily review, recap, family research, text " +
    "replies) run on the one-year token in ~/.claude/imm-research-token.txt. " +
    "It can die with the login (it did on 12/27): this check tests it every " +
    "hour too and emails separately if it is rejected.")

$TokenDeadBody = ("The one-year claude token on the trading box " +
    "(~/.claude/imm-research-token.txt) is REJECTED, so every scheduled Claude " +
    "job fails until it is replaced: the 04:30 daily review's analysis, the " +
    "05:45 Kalshi recap, the family-watch research, replies to your texts, " +
    "the Wave Pocket publish, the CPI pilot report and the YouTube rescore.`n`n" +
    "Fix on the PC, in a PowerShell window:`n`n" +
    "    claude setup-token`n`n" +
    "approve it in the browser, then paste the token it prints (one long " +
    "line starting sk-ant-oat01-) over the file's contents:`n`n" +
    "    notepad `$env:USERPROFILE\.claude\imm-research-token.txt`n`n" +
    "'claude auth login' does NOT fix this one: that is the phone link's " +
    "login, a separate thing. You get an all-clear email within the hour.")
