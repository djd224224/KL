# Launcher for the kalshi-daily-recap Claude Code skill under Windows Task
# Scheduler. Fires claude.exe -p in non-interactive mode so it can wake the
# PC at 8:30 AM, run the recap workflow, and let the machine go back to sleep.
#
# Logs to run-logs\kalshi-daily-recap\YYYY-MM-DD.log.
#
#   run_kalshi_daily_recap.ps1 -CheckLogin   # test the login with one tiny run, nothing else

param([switch]$CheckLogin)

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

$Claude ="C:\Users\jackd\AppData\Local\Microsoft\WinGet\Packages\Anthropic.ClaudeCode_Microsoft.Winget.Source_8wekyb3d8bbwe\claude.exe"
$Repo = "C:\Users\jackd\Documents\KL"

Set-Location $Repo
$LogDir = Join-Path $Repo "run-logs\kalshi-daily-recap"
New-Item -ItemType Directory -Force $LogDir | Out-Null
$LogPath = Join-Path $LogDir ("{0:yyyy-MM-dd}.log" -f (Get-Date))

# Task Scheduler sessions do not reliably inherit user env vars — pull the
# Kalshi private key path from HKCU (set persistently at user-env level).
if (-not $env:KALSHI_PRIVATE_KEY_PATH) {
    try {
        $env:KALSHI_PRIVATE_KEY_PATH = (Get-ItemProperty -Path "HKCU:\Environment" -Name "KALSHI_PRIVATE_KEY_PATH" -ErrorAction Stop).KALSHI_PRIVATE_KEY_PATH
    } catch {}
}
$env:PYTHONIOENCODING = "utf-8"

# ONE-YEAR LOGIN (Jack 2026-10-12: "any other things need this login so it
# doesnt fail suddenly?"). The 10/12 5:45 AM run died on "Failed to
# authenticate: OAuth session expired and could not be refreshed", the same
# expired interactive login that stopped the IMM family watch's research. A
# `claude setup-token` token saved in ~/.claude/imm-research-token.txt (one
# file for both jobs; imm_family_watch.py reads it the same way) is set for
# THIS process only, so claude.exe below runs on it, not on the /login
# credentials. The API-key variables outrank it and would bill the API per
# token, so they are dropped. No file / no token = the stored login, as
# before. The token is never logged.
$Auth = "stored login"
$TokenFile = Join-Path $env:USERPROFILE ".claude\imm-research-token.txt"
if (Test-Path $TokenFile) {
    $raw = [string](Get-Content -Raw -Path $TokenFile -ErrorAction SilentlyContinue)
    $m = [regex]::Match($raw, 'sk-ant-[A-Za-z0-9_-]{20,}')
    $tok = if ($m.Success) { $m.Value } elseif ($raw.Trim() -and $raw.Trim() -notmatch '\s') { $raw.Trim() } else { "" }
    if ($tok) {
        $env:CLAUDE_CODE_OAUTH_TOKEN = $tok
        Remove-Item Env:ANTHROPIC_API_KEY, Env:ANTHROPIC_AUTH_TOKEN -ErrorAction SilentlyContinue
        $Auth = "token file"
    } else {
        $Auth = "stored login (no token in the token file)"
    }
}

# SECOND TRY ON THE STORED LOGIN (R-261227-01; Jack 2026-12-28: "Do 2-11").
# On 12/27 the token file's token was rejected (a password change revoked it)
# and the scheduled runs stopped there. When claude fails on a login error
# while running on the token file's token, the run goes once more without it,
# so claude uses the stored login (`claude`, then /login). The API-key
# variables stay dropped. claude_login.py holds the same rule for the Python
# jobs, and the hourly phone-link check still emails that the token needs
# replacing. KL_CLAUDE_TOKEN_FALLBACK=0 turns the second try off.
$LoginError = 'failed to authenticate|oauth (session|token)|not logged in|run /login|invalid api key'
$AuthFellBack = "stored login (the token file's token was rejected)"
$LoginFixBoth = " The stored login was tried next and failed too: run 'claude', then /login, to bring that back as well."
function Use-StoredLogin {
    if ($script:Auth -ne "token file") { return $false }
    if ("$env:KL_CLAUDE_TOKEN_FALLBACK".Trim() -eq "0") { return $false }
    Remove-Item Env:CLAUDE_CODE_OAUTH_TOKEN -ErrorAction SilentlyContinue
    $script:Auth = $script:AuthFellBack
    return $true
}
# END OF THE SECOND TRY BLOCK (the same text in all five launchers: test_claude_login.py)

if ($CheckLogin) {
    $out = (& $Claude -p "Reply with the single word OK." --output-format text 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -eq 0 -and $out -match 'OK') {
        "recap login OK via $Auth"
        exit 0
    }
    "recap login FAILED via ${Auth}: $out"
    if (Use-StoredLogin) {
        # the token is what this check is for: a working fallback is not a pass
        $out = (& $Claude -p "Reply with the single word OK." --output-format text 2>&1 | Out-String).Trim()
        if ($LASTEXITCODE -eq 0 -and $out -match 'OK') { "the stored login works, so a run falls back to it. Replace the token." }
        else { "the stored login FAILED too: $out" }
    }
    exit 1
}

Add-LogLine $LogPath "=== $(Get-Date -Format 'u') kalshi-daily-recap start ==="
Add-LogLine $LogPath "KALSHI_PRIVATE_KEY_PATH=$env:KALSHI_PRIVATE_KEY_PATH"
Add-LogLine $LogPath "auth: $Auth"

# Non-interactive claude session. bypassPermissions since there is no user to
# approve tool calls; the workflow only touches this repo and localhost.
$Prompt = "Run the kalshi-daily-recap scheduled task exactly as defined in C:\Users\jackd\.claude\scheduled-tasks\kalshi-daily-recap\SKILL.md. Follow every step. When done, print the narrative and the four dashboard-location lines as your final response."

$LinesBefore = @(Get-Content $LogPath -ErrorAction SilentlyContinue).Count
& $Claude -p $Prompt `
    --permission-mode bypassPermissions `
    --output-format text `
    2>&1 | Tee-Object -FilePath $LogPath -Append

$ExitCode = $LASTEXITCODE
# this run's own output only: yesterday's login error is still in the log
$RunOut = @(Get-Content $LogPath -ErrorAction SilentlyContinue | Select-Object -Skip $LinesBefore) -join "`n"
if ($ExitCode -ne 0 -and $RunOut -match $LoginError) {
    $was = $Auth
    if (Use-StoredLogin) {
        Add-LogLine $LogPath "claude login failed via $was; running once more on the stored login (KL_CLAUDE_TOKEN_FALLBACK=0 turns this off)"
        & $Claude -p $Prompt `
            --permission-mode bypassPermissions `
            --output-format text `
            2>&1 | Tee-Object -FilePath $LogPath -Append
        $ExitCode = $LASTEXITCODE
    }
}
Add-LogLine $LogPath "=== $(Get-Date -Format 'u') kalshi-daily-recap exit=$ExitCode ==="

# Never fail silently (the 7/6-7/8 "Not logged in" streak went unnoticed for
# 3 days): on nonzero exit, email the log tail via the ALERT_EMAIL_* env vars.
if ($ExitCode -ne 0) {
    foreach ($n in 'ALERT_EMAIL_FROM','ALERT_EMAIL_PASSWORD','ALERT_EMAIL_TO') {
        if (-not (Get-Item "env:$n" -ErrorAction SilentlyContinue)) {
            try { Set-Item "env:$n" (Get-ItemProperty -Path "HKCU:\Environment" -Name $n -ErrorAction Stop).$n } catch {}
        }
    }
    $tail = (Get-Content $LogPath -Tail 8) -join "`n"
    $fix = ""
    if ($tail -match $LoginError) {
        $fix = if ($Auth -eq $AuthFellBack) {
            "`n`nLOGIN: the token in $TokenFile was rejected (expired or revoked). " +
            "Run 'claude setup-token' in a terminal and paste the new token over the file's contents." + $LoginFixBoth
        } elseif ($Auth -eq "token file") {
            "`n`nLOGIN: the token in $TokenFile was rejected (expired or revoked). " +
            "Run 'claude setup-token' in a terminal and paste the new token over the file's contents."
        } else {
            "`n`nLOGIN: run 'claude setup-token' in a terminal and paste the token into " +
            "$TokenFile (one-year login), or sign in again with 'claude' then /login."
        }
    }
    python (Join-Path $Repo "send_alert_email.py") `
        "kalshi-daily-recap FAILED (exit=$ExitCode)" `
        "The 8:33 AM dashboard run failed ($Auth). Log: $LogPath`n`n$tail$fix" `
        2>&1 | ForEach-Object { Add-LogLine $LogPath "$_" }
}

exit $ExitCode
