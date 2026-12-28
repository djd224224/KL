"""The stored login as a second try when the one-year token is rejected.

Every scheduled Claude job on the box runs `claude -p` on the one-year
`claude setup-token` token in ~/.claude/imm-research-token.txt, passed as
CLAUDE_CODE_OAUTH_TOKEN to that one child process. On 2026-12-27 the token was
rejected (Jack's password change revoked it) and the 04:30 review stopped with
no analysis, though the box's stored login (`claude` then /login) may have
worked (R-261227-01; Jack 2026-12-28: "Do 2-11").

run() is subprocess.run for such a child. When the child fails with a login
error AND it ran on the token, it runs once more without the token, so claude
falls back to the stored login. The API-key variables are never put back: they
would bill the API. Nothing here reads, prints or logs the token.

A dead token still needs replacing: the hourly phone-link check tests it and
emails (remote_control_common.ps1). KL_CLAUDE_TOKEN_FALLBACK=0 turns the second
try off, here and in the five PowerShell launchers that carry the same rule
(run_imm_daily_review, run_kalshi_daily_recap, run_cpi_pilot_report,
run_high_temp_digest, run_yt_rescore).
"""
import os
import re
import subprocess
from typing import Dict, Tuple

TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"
API_VARS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
SWITCH = "KL_CLAUDE_TOKEN_FALLBACK"
LOGIN_RE = re.compile(r"failed to authenticate|oauth (?:session|token)|not logged in|run /login|"
                      r"invalid api key|authentication_error", re.I)
FELL_BACK = "the token file's token was rejected; ran again on the stored login"


def fallback_on() -> bool:
    return os.environ.get(SWITCH, "1").strip() != "0"


def stored_login_env(env: Dict[str, str]) -> Dict[str, str]:
    """`env` without the token, and without the API-key variables."""
    return {k: v for k, v in env.items() if k != TOKEN_VAR and k not in API_VARS}


def login_error(p) -> bool:
    """Did this finished child fail on a login error? A clean exit never did."""
    if p.returncode == 0:
        return False
    return bool(LOGIN_RE.search(f"{p.stdout or ''}\n{p.stderr or ''}"))


def run(cmd, env: Dict[str, str], **kw) -> Tuple[subprocess.CompletedProcess, str]:
    """(the finished child, note). The note is FELL_BACK when the token was
    rejected and the result is the second run's, on the stored login; else ''.
    A timeout or an OS error is raised as subprocess.run raises it."""
    p = subprocess.run(cmd, env=env, **kw)
    if not (env.get(TOKEN_VAR) and fallback_on() and login_error(p)):
        return p, ""
    return subprocess.run(cmd, env=stored_login_env(env), **kw), FELL_BACK
