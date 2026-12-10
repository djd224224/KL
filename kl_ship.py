"""kl_ship.py -- P7, one approval per change (Jack 2026-12-06: "build p5 and 7").

THE RULE. Once Jack approves a change in chat, Claude takes it the whole way -- tests,
commit, landing, push, live check -- and reports once. It never asks "push / restart /
commit?" about a change he already approved: to 12/03, 144 of his 536 approvals (27%)
were that question. The rule itself lives in Claude's memory for this repo
(feedback_p7_one_approval_per_change). This tool does the chain's mechanical steps the
same guarded way in every session:

  python kl_ship.py check SHA     can SHA land on live main as a fast-forward? (reads only)
  python kl_ship.py land SHA      the guarded fast-forward, in the landing window when the
                                  change touches the bot, then the restart it needs
  python kl_ship.py scan [SHA]    the secret / private-data scan of origin/main..SHA (reads only)
  python kl_ship.py push SHA      the scan, then `git push origin SHA:main` (never a force)
  python kl_ship.py watch SHA     the live check: the bot runs SHA, no errors, cycles advancing
  python kl_ship.py log [N]       the ship log's last N rows

LANDING. Only a fast-forward of live main, and only when every guard holds: the live
tree is on main, main is an ancestor of SHA, no git operation is half done, nothing is
staged, no file the range adds already exists, and every file it modifies or deletes is
unchanged in the live tree (compared through git's own filters, so a CRLF/LF copy of the
same content passes). Deleting files needs --allow-delete. After the fast-forward every
file is checked against SHA and the set of uncommitted files must be unchanged.

THE WINDOW AND THE RESTART. A change to the bot -- incentive_mm.py, a repo module it
imports, or its launcher -- lands in ET minute 50-54 (the tool waits; --now skips it,
for a fix that can't wait). The bot's own code-change exit already waits 60 s after
the file changes and restarts only in ET minute 50-05 while hourly temp is quoted;
landing every bot change in the same 5 minutes makes it ONE restart an hour for
everything landed that hour, from every session. Then:
  incentive_mm.py changed        -> the bot restarts itself at the safe window;
  only a module it imports       -> restart_imm.ps1 (python relaunch, book handed over);
  the launcher changed           -> restart_imm.ps1 -Task (a code-change exit keeps the
                                    launcher's old env: the 2026-08-01 gotcha).
--no-restart lands and prints the restart to run instead.

THE SCAN. The repo is PUBLIC (github.com, origin). Before any push the range GitHub
lacks is scanned: added lines for private-key blocks, cloud/API token shapes, long
base64 runs, secrets assigned as literals, email addresses, and fragments of the key
files this box trades with (found through the env and the launcher; never printed);
file names that look like keys or secrets, data and log files, binary and large files;
and the commit messages. Any finding stops the push (exit 2) and goes to Jack; --allow
PATH[:KIND] passes one he has cleared. Findings never print the secret itself.

THE LIVE CHECK. After the restart the bot's config_history must show a run on SHA (or a
later commit) since the landing; after it has run a few minutes its log since that
start must hold no Traceback, cycle error or fail-safe, and its status file must be
fresh with cycles advancing. Warning kinds the bot had not logged in the 3 hours before
are listed (not a failure: the bot logs ~1,100 routine "[IMM] !" lines a day).

THE WAVE SKILL. Every wave rule lives in the market-wave skill
(.claude/skills/market-wave/), the runbook every later wave runs on (Jack 2026-12-05, and
2026-12-09: "make sure all the learnings are being fed back into the skill"; that day 4
of 13 wave changes had never reached it). check and land warn, as their last line, when
the range touches wave code and no file of that skill: a wave tool (pvd_*, wave_*
except wave_pocket*, relight_*), a fair a wave runs on (fx_event_fair, crypto_event_fair,
cpi_far_fair), the wave dashboards' watch, or incentive_mm.py with 5+ changed lines on
waves (wave, pvd_, near spot, the event fairs, relight). A warning only: the landing goes
ahead. A commit message line "Wave-skill: <why>" says the skill needs nothing and quiets
it; the reason is printed and logged.

Exit codes: 0 done; 2 refused by a guard or the scan, nothing changed; 3 failed after it
started (read the message and the ship log); 4 the watch saw no restart in time.
Every land / push / watch writes one row to run-logs/ship/ship_log.jsonl."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

KL = os.path.dirname(os.path.abspath(__file__))
SHIP_DIR = os.path.join(KL, "run-logs", "ship")
STATUS_DIR = os.path.join(KL, "run-logs", "incentive-mm")
ET = ZoneInfo("America/New_York")

WINDOW_FIRST_MIN, WINDOW_LAST_MIN = 50, 54
BOT_SOURCE = "incentive_mm.py"
LAUNCHER_FILES = ("run_incentive_mm.ps1", "run_incentive_mm_hidden.vbs")
RESTART_SCRIPT = "restart_imm.ps1"
REMOTE, BRANCH = "origin", "main"

EXIT_OK, EXIT_REFUSED, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4

LOCK_FILES = ("index.lock", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")
LOCK_DIRS = ("rebase-merge", "rebase-apply")

Out = Callable[[str], None]


class GitError(RuntimeError):
    pass


# ---------------------------------------------------------------- git helpers

def _run(args: Sequence[str], cwd: Optional[str] = None,
         timeout: float = 600) -> subprocess.CompletedProcess:
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def git(repo: str, *args: str, check: bool = True,
        timeout: float = 600) -> subprocess.CompletedProcess:
    r = _run(["git", "-C", repo, *args], timeout=timeout)
    if check and r.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()}")
    return r


def rev(repo: str, ref: str) -> Optional[str]:
    """The full sha of a commit, or None."""
    r = _run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    return (r.stdout.strip() or None) if r.returncode == 0 else None


def is_ancestor(repo: str, a: str, b: str) -> bool:
    return _run(["git", "-C", repo, "merge-base", "--is-ancestor", a, b]).returncode == 0


def blob_of(repo: str, commit: str, path: str) -> str:
    return git(repo, "rev-parse", f"{commit}:{path}", check=False).stdout.strip()


def live_hash(repo: str, path: str) -> str:
    """The live copy's blob id through git's own filters (autocrlf), so a CRLF copy of
    an LF blob hashes the same as the blob."""
    return git(repo, "hash-object", f"--path={path}", "--", path, check=False).stdout.strip()


def uncommitted(repo: str) -> List[str]:
    out = git(repo, "diff", "--name-only", "-z", check=False).stdout
    return sorted(p for p in out.split("\0") if p)


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(s) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- the ship log

def write_row(row: Dict, ship_dir: Optional[str] = None) -> None:
    d = ship_dir or SHIP_DIR
    os.makedirs(d, exist_ok=True)
    row = dict(row)
    row.setdefault("ts", now_utc().isoformat(timespec="seconds"))
    with open(os.path.join(d, "ship_log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True, default=str) + "\n")


def read_rows(ship_dir: Optional[str] = None) -> List[Dict]:
    rows: List[Dict] = []
    try:
        with open(os.path.join(ship_dir or SHIP_DIR, "ship_log.jsonl"), encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    pass
    except OSError:
        pass
    return rows


# ---------------------------------------------------------------- what the bot runs

_IMPORT_RE = re.compile(
    r"^[ \t]*(?:from[ \t]+([A-Za-z_]\w*)[ \t.]|import[ \t]+([A-Za-z_]\w*(?:[ \t]*,[ \t]*[A-Za-z_]\w*)*))",
    re.M)


def bot_modules(repo: str, commit: str) -> set:
    """The repo's own top-level .py files incentive_mm.py imports at `commit`, at module
    level or inside a function. The running bot sees a change to one only after a
    restart."""
    src = git(repo, "show", f"{commit}:{BOT_SOURCE}", check=False).stdout
    if not src:
        return set()
    files = set(git(repo, "ls-tree", "--name-only", commit, check=False).stdout.splitlines())
    out = set()
    for m in _IMPORT_RE.finditer(src):
        names = [m.group(1)] if m.group(1) else [n.strip() for n in m.group(2).split(",")]
        for n in names:
            f = f"{n}.py"
            if f in files and f != BOT_SOURCE:
                out.add(f)
    return out


# ---------------------------------------------------------------- the wave skill

WAVE_SKILL_DIR = ".claude/skills/market-wave/"
# Wave code: the wave tools by name, plus these. Test files never count (test_*).
WAVE_FILES = frozenset({
    "fx_event_fair.py", "crypto_event_fair.py", "cpi_far_fair.py",   # fairs a wave runs on
    "imm_pvd_watch.py", "bait_watch.py", "imm_crypto_event_watch.py", "fx_nearfair_model.py",
    "run_pvd_scan_waves.cmd", "run_pvd_scan_waves_hidden.vbs",
})
_WAVE_NAME_RE = re.compile(r"^(?:pvd_|wave_(?!pocket)|relight_)[^/]*\.(?:py|ps1|cmd|vbs)$")
# The bot's file changes daily for other reasons: it counts only when 5+ changed lines are
# about waves (on the 70 landings 12/06-12/09 the one hit under 5 was a comment, 089c07e).
WAVE_TERM_FILES = (BOT_SOURCE,)
WAVE_TERM_MIN_LINES = 5
_WAVE_TERM_RE = re.compile(r"(?i)\bwave|pvd_|near[_ ]spot|fx_event|crypto_event|wave_fair|cpi_far"
                           r"|crypto_open_fair|relight")
_WAVE_SKILL_WAIVER_RE = re.compile(r"(?im)^wave-skill:[ \t]*(\S.*?)\s*$")


def is_wave_file(path: str) -> bool:
    return path in WAVE_FILES or bool(_WAVE_NAME_RE.match(path))


def wave_skill_check(repo: str, base: str, sha: str, touched: Iterable[str]) -> Dict:
    """Read-only. {"files": the wave code the range base..sha changes, "waived": the
    reason a "Wave-skill:" commit message line gives, or None}. files == [] when the
    range changes no wave code or changes the market-wave skill too."""
    touched = set(touched)
    res: Dict = {"files": [], "waived": None}
    if any(f.startswith(WAVE_SKILL_DIR) for f in touched):
        return res
    files = sorted(f for f in touched if is_wave_file(f))
    for f in WAVE_TERM_FILES:
        if f not in touched:
            continue
        d = git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", base, sha, "--", f,
                check=False).stdout
        n = sum(1 for ln in d.splitlines()
                if ln[:1] in "+-" and not ln.startswith(("+++", "---")) and _WAVE_TERM_RE.search(ln))
        if n >= WAVE_TERM_MIN_LINES:
            files.append(f"{f} ({n} changed lines on waves)")
    if not files:
        return res
    res["files"] = files
    msgs = git(repo, "log", "--format=%B", f"{base}..{sha}", check=False).stdout
    m = _WAVE_SKILL_WAIVER_RE.search(msgs)
    if m:
        res["waived"] = m.group(1)
    return res


def wave_skill_line(ws: Dict) -> Optional[str]:
    if not ws.get("files"):
        return None
    if ws.get("waived"):
        return f"wave skill: not updated, by the commit message: {ws['waived']}"
    return (f"WARNING (wave skill): this change touches wave code ({', '.join(ws['files'])}) "
            f"but not the market-wave skill. Write the rule into {WAVE_SKILL_DIR} (SKILL.md; "
            f"reference.md for a gotcha; history.md for a day with numbers) and correct any line "
            f"it makes stale, in this change or the next. If the skill truly needs nothing, say "
            f"why in a commit message line \"Wave-skill: <why>\".")


# ---------------------------------------------------------------- the window

def in_window(t: datetime) -> bool:
    """ET minute 50-54. ET is a whole-hour offset from UTC, so the minute is the same
    in any of the three zones; no DST arithmetic needed."""
    return WINDOW_FIRST_MIN <= t.astimezone(timezone.utc).minute <= WINDOW_LAST_MIN


def next_window_start(t: datetime) -> datetime:
    t = t.astimezone(timezone.utc)
    if in_window(t):
        return t
    start = t.replace(minute=WINDOW_FIRST_MIN, second=0, microsecond=0)
    if t.minute > WINDOW_LAST_MIN:
        start += timedelta(hours=1)
    return start


# ---------------------------------------------------------------- check / land

def plan_landing(repo: str, sha: str, allow_delete: bool = False) -> Dict:
    """Read-only. Every guard for fast-forwarding live main to `sha`, and what the
    landing touches. problems == [] means it may land."""
    p: Dict = {"sha": None, "base": None, "problems": [], "added": [], "modified": [],
               "deleted": [], "bot_files": [], "restart": "none",
               "wave_skill": {"files": [], "waived": None}}

    def no(msg: str) -> None:
        p["problems"].append(msg)

    full = rev(repo, sha)
    if not full:
        no(f"{sha}: not a commit in this repo")
        return p
    p["sha"] = full
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
    if branch != BRANCH:
        no(f"the live tree is on {branch or '?'}, not {BRANCH}")
    head = rev(repo, "HEAD")
    p["base"] = head
    if not head:
        no("the live tree has no HEAD commit")
        return p
    if head == full:
        no(f"{full[:7]} is already live main: nothing to land")
        return p
    if not is_ancestor(repo, head, full):
        no(f"live main is at {head[:7]}, which {full[:7]} does not contain: merge main into "
           f"the change, test again, then land")
        return p
    gd = git(repo, "rev-parse", "--absolute-git-dir").stdout.strip()
    for f in LOCK_FILES:
        if os.path.exists(os.path.join(gd, f)):
            no(f"{f} is in the git dir: another git operation is running or was left half done")
    for d in LOCK_DIRS:
        if os.path.isdir(os.path.join(gd, d)):
            no("a rebase is in progress in the live tree")
    if git(repo, "diff", "--cached", "--quiet", check=False).returncode != 0:
        no("something is staged in the live index")
    parts = git(repo, "diff", "--name-status", "--no-renames", "-z", head, full).stdout.split("\0")
    for st, path in zip(parts[0::2], parts[1::2]):
        if not st:
            continue
        kind = st[0]
        if kind == "A":
            p["added"].append(path)
        elif kind == "M":
            p["modified"].append(path)
        elif kind == "D":
            p["deleted"].append(path)
        else:
            no(f"{path}: change kind {st} is not one this tool lands")
    if p["deleted"] and not allow_delete:
        no(f"the range deletes {len(p['deleted'])} file(s) ({', '.join(p['deleted'][:5])}): "
           f"pass --allow-delete if that is the approved change")
    for f in p["added"]:
        if os.path.lexists(os.path.join(repo, f)):
            no(f"{f} already exists in the live tree (untracked): the fast-forward would refuse")
    for f in p["modified"] + p["deleted"]:
        if not os.path.isfile(os.path.join(repo, f)):
            no(f"{f} is missing from the live tree")
        elif live_hash(repo, f) != blob_of(repo, head, f):
            no(f"{f} has uncommitted changes in the live tree")
    touched = set(p["added"] + p["modified"] + p["deleted"])
    mods = bot_modules(repo, full) | bot_modules(repo, head)
    p["bot_files"] = sorted(touched & ({BOT_SOURCE} | set(LAUNCHER_FILES) | mods))
    if touched & set(LAUNCHER_FILES):
        p["restart"] = "task"
    elif BOT_SOURCE in touched:
        p["restart"] = "self"
    elif touched & mods:
        p["restart"] = "python"
    p["wave_skill"] = wave_skill_check(repo, head, full, touched)
    return p


RESTART_TEXT = {
    "none": "none needed (the bot's code is unchanged)",
    "self": "the bot restarts itself at its safe window (incentive_mm.py changed)",
    "python": f"{RESTART_SCRIPT} (a module the bot imports changed)",
    "task": f"{RESTART_SCRIPT} -Task (the launcher changed)",
}


def verify_landed(repo: str, p: Dict, dirty_before: List[str]) -> List[str]:
    bad: List[str] = []
    if rev(repo, "HEAD") != p["sha"]:
        bad.append("HEAD is not the sha after the fast-forward")
    for f in p["added"] + p["modified"]:
        if live_hash(repo, f) != blob_of(repo, p["sha"], f):
            bad.append(f"{f}: the live copy does not match {p['sha'][:7]}")
    for f in p["deleted"]:
        if os.path.lexists(os.path.join(repo, f)):
            bad.append(f"{f} still exists after the fast-forward")
    after = uncommitted(repo)
    if after != dirty_before:
        bad.append(f"the live tree's uncommitted files changed: {dirty_before} -> {after}")
    if git(repo, "diff", "--cached", "--quiet", check=False).returncode != 0:
        bad.append("something is staged after the fast-forward")
    return bad


def run_restart_script(repo: str, task: bool, out: Out) -> int:
    script = os.path.join(repo, RESTART_SCRIPT)
    if not os.path.isfile(script):
        out(f"no {RESTART_SCRIPT} in {repo}: restart the bot by hand")
        return 1
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script]
    if task:
        args.append("-Task")
    out(f"restarting: {RESTART_SCRIPT}{' -Task' if task else ''} (the bot hands its book over first)")
    r = _run(args, cwd=repo, timeout=1800)
    tail = (r.stdout or "").strip().splitlines()[-6:]
    for ln in tail:
        out(f"  {ln}")
    return r.returncode


def print_plan(p: Dict, out: Out) -> None:
    out(f"{(p['sha'] or '?')[:7]} onto live main {(p['base'] or '?')[:7]}: "
        f"{len(p['added'])} added, {len(p['modified'])} modified, {len(p['deleted'])} deleted")
    if p["bot_files"]:
        out(f"touches the bot: {', '.join(p['bot_files'])}")
    out(f"restart: {RESTART_TEXT[p['restart']]}")


def check(repo: str, sha: str, allow_delete: bool = False, out: Out = print) -> int:
    p = plan_landing(repo, sha, allow_delete)
    for m in p["problems"]:
        out(f"REFUSED: {m}")
    if p["problems"]:
        return EXIT_REFUSED
    print_plan(p, out)
    out("guards OK: it can land" + ("" if p["restart"] == "none" else
                                     f" (in the window, ET minute {WINDOW_FIRST_MIN}-{WINDOW_LAST_MIN})"))
    ws = wave_skill_line(p["wave_skill"])
    if ws:
        out(ws)
    return EXIT_OK


def land(repo: str, sha: str, *, now: bool = False, reason: str = "",
         allow_delete: bool = False, restart: bool = True,
         clock: Callable[[], datetime] = now_utc, sleep: Callable[[float], None] = time.sleep,
         restart_runner: Optional[Callable[[str, bool, Out], int]] = None,
         ship_dir: Optional[str] = None, out: Out = print) -> int:
    p = plan_landing(repo, sha, allow_delete)

    def refused(problems: List[str], waited: float = 0.0) -> int:
        for m in problems:
            out(f"REFUSED: {m}")
        write_row({"step": "land", "ok": False, "sha": p["sha"] or sha, "base": p["base"],
                   "refused": problems, "waited_s": round(waited)}, ship_dir)
        return EXIT_REFUSED

    if p["problems"]:
        return refused(p["problems"])
    print_plan(p, out)
    waited = 0.0
    if p["restart"] != "none" and now:
        out(f"--now: landing outside the window ({reason or 'no reason given'})")
    elif p["restart"] != "none":
        t0 = clock()
        if not in_window(t0):
            start = next_window_start(t0)
            out(f"waiting for the landing window: {start.astimezone(ET):%H:%M} ET, "
                f"{(start - t0).total_seconds() / 60:.0f} min from now")
            while not in_window(clock()):
                rem = (next_window_start(clock()) - clock()).total_seconds()
                sleep(max(1.0, min(60.0, rem)))
            waited = (clock() - t0).total_seconds()
            p = plan_landing(repo, sha, allow_delete)       # main may have moved meanwhile
            if p["problems"]:
                return refused(p["problems"], waited)
    dirty_before = uncommitted(repo)
    r = git(repo, "merge", "--ff-only", "--quiet", p["sha"], check=False)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        out(f"FAILED: the fast-forward: {msg}")
        write_row({"step": "land", "ok": False, "sha": p["sha"], "base": p["base"],
                   "failed": f"merge --ff-only: {msg}", "waited_s": round(waited)}, ship_dir)
        return EXIT_FAILED
    landed_at = clock()
    bad = verify_landed(repo, p, dirty_before)
    restart_rc = None
    if p["restart"] in ("task", "python"):
        if restart:
            restart_rc = (restart_runner or run_restart_script)(repo, p["restart"] == "task", out)
            if restart_rc != 0:
                bad.append(f"{RESTART_SCRIPT} exited {restart_rc}")
        else:
            out(f"--no-restart: run {RESTART_TEXT[p['restart']]} yourself")
    write_row({"step": "land", "ok": not bad, "sha": p["sha"], "base": p["base"],
               "ts": landed_at.isoformat(timespec="seconds"),
               "added": p["added"], "modified": p["modified"], "deleted": p["deleted"],
               "bot_files": p["bot_files"], "restart": p["restart"], "restart_rc": restart_rc,
               "waited_s": round(waited), "now": bool(now), "reason": reason,
               "wave_skill": p["wave_skill"]["files"],
               "wave_skill_waived": p["wave_skill"]["waived"],
               "problems": bad}, ship_dir)
    for m in bad:
        out(f"PROBLEM: {m}")
    out(f"landed {p['sha'][:7]} on live main (was {p['base'][:7]})"
        + ("" if not bad else " -- WITH PROBLEMS, read them above"))
    if p["restart"] != "none":
        out(f"next: python kl_ship.py watch {p['sha'][:7]}")
    ws = wave_skill_line(p["wave_skill"])
    if ws:
        out(ws)                                         # last, so a tail of the output keeps it
    return EXIT_OK if not bad else EXIT_FAILED


# ---------------------------------------------------------------- the scan

_SECRET_NAME_RE = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\.[^/]*)?|id_(?:rsa|dsa|ecdsa|ed25519)[^/]*|[^/]*\.(?:pem|p12|pfx|ppk|kdbx|key|keystore)"
    r"|[^/]*(?:private[_-]?key|privatekey|secret|credential|password|passwd)[^/]*)$")
_DATA_RE = re.compile(
    r"(?i)(?:^|/)(?:run-logs|portfolio_daily|kalshi_daily)/"
    r"|\.(?:csv|tsv|jsonl|ndjson|parquet|feather|xlsx|xls|db|sqlite3?|log|gz|zip|7z|tar|pkl|pickle)$")
_LINE_PATTERNS: Tuple[Tuple[str, "re.Pattern"], ...] = (
    ("private_key_block", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("sk_api_key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{24,}")),
    ("stripe_live_key", re.compile(r"\b[rs]k_live_[0-9A-Za-z]{20,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("long_base64", re.compile(r"[A-Za-z0-9+/]{300,}={0,2}")),
)
_ASSIGN_RE = re.compile(
    r"""(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|private[_-]?key|"""
    r"""auth[_-]?token|bearer)\b["']?\s*[:=]\s*["']([^"'\s]{8,})["']""")
_PLACEHOLDER_RE = re.compile(
    r"(?i)x{4,}|\*{4,}|<[^>]*>|\$\{|\{\{|\{[a-z_]+\}|changeme|change[_-]me|redacted|example|placeholder"
    r"|dummy|fake|test|sample|your[_-]|os\.environ|getenv")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_EMAIL_OK_DOMAINS = ("anthropic.com", "example.com", "example.org", "example.net", "github.com",
                     "users.noreply.github.com", "kalshi.com", "test", "invalid", "localhost")
_EMAIL_OK_LOCAL = ("noreply", "no-reply", "donotreply")
# An SMS-gateway address of a fictional 555 number (a test fixture's phone; 12/06: the
# first scan's only finding was test_imm_review.py's 555 number at tmomail.net). Any
# other number at a gateway is a phone number and stays a finding.
_FICTIONAL_PHONE = re.compile(r"^1?555\d{7}$")
_B64_RUN = re.compile(r"[A-Za-z0-9+/]{32,}")
LARGE_FILE_BYTES = 5_000_000


def _mask_email(e: str) -> str:
    local, _, dom = e.partition("@")
    return f"{local[:1]}***@{dom}"


def key_files_on_box(repo: str = KL) -> List[str]:
    """Key files this box trades with: env vars that name one (…PRIVATE_KEY…, …KEY_PATH,
    …KEY_FILE) and the launcher's own `$env:NAME = '...'` lines of that kind."""
    paths = set()
    name_re = re.compile(r"(?i)(?:PRIVATE_KEY|KEY_PATH|KEY_FILE)")
    for k, v in os.environ.items():
        if name_re.search(k) and v and os.path.isfile(v):
            paths.add(os.path.abspath(v))
    for launcher in ("run_incentive_mm.ps1",):
        try:
            with open(os.path.join(repo, launcher), encoding="utf-8", errors="replace") as f:
                txt = f.read()
        except OSError:
            continue
        for m in re.finditer(r"""(?i)\$env:([A-Z0-9_]+)\s*=\s*["']([^"'\r\n]+)["']""", txt):
            if name_re.search(m.group(1)) and os.path.isfile(m.group(2)):
                paths.add(os.path.abspath(m.group(2)))
    return sorted(paths)


def key_fragments(paths: Iterable[str]) -> set:
    """32-character slices (every 16) of each key file's body, PEM armour and whitespace
    removed. Held in memory only, never printed or written."""
    frags = set()
    for p in paths:
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                body = f.read()
        except OSError:
            continue
        body = re.sub(r"-----[^-\r\n]+-----|\s", "", body)
        for i in range(0, max(0, len(body) - 32) + 1, 16):
            if len(body) >= 64:
                frags.add(body[i:i + 32])
    return frags


def _scan_text(where: str, ln: int, text: str, findings: List[Tuple], frags: set,
               patterns=_LINE_PATTERNS, assignments: bool = True) -> None:
    for kind, rx in patterns:
        m = rx.search(text)
        if m:
            findings.append((where, ln, kind, f"<{len(m.group(0))} chars>"))
    if assignments:
        for m in _ASSIGN_RE.finditer(text):
            if not _PLACEHOLDER_RE.search(m.group(1)):
                findings.append((where, ln, "secret_assignment", f"<{len(m.group(1))} chars>"))
    for m in _EMAIL_RE.finditer(text):
        e = m.group(0)
        local, _, dom = e.partition("@")
        dom = dom.lower()
        if local.lower() in _EMAIL_OK_LOCAL or _FICTIONAL_PHONE.match(local):
            continue
        if any(dom == d or dom.endswith("." + d) for d in _EMAIL_OK_DOMAINS):
            continue
        findings.append((where, ln, "email_address", _mask_email(e)))
    if frags and _B64_RUN.search(text) and any(f in text for f in frags):
        findings.append((where, ln, "box_key_material", "matches a key file this box trades with"))


def scan_range(repo: str, base: str, sha: str, allow: Iterable[str] = (),
               key_paths: Optional[Iterable[str]] = None) -> List[Tuple[str, int, str, str]]:
    """Read-only. What base..sha would publish: findings (where, line, kind, preview).
    The preview never holds the secret."""
    frags = key_fragments(key_files_on_box(repo) if key_paths is None else key_paths)
    findings: List[Tuple] = []
    parts = git(repo, "diff", "--name-status", "--no-renames", "-z", base, sha).stdout.split("\0")
    for st, path in zip(parts[0::2], parts[1::2]):
        if not st or st[0] == "D":
            continue
        if _SECRET_NAME_RE.search(path):
            findings.append((path, 0, "secret_file_name", "a key/secret-like file name"))
        if _DATA_RE.search(path):
            findings.append((path, 0, "data_file", "a data or log file: private by default"))
        size = git(repo, "cat-file", "-s", f"{sha}:{path}", check=False).stdout.strip()
        if size.isdigit() and int(size) > LARGE_FILE_BYTES:
            findings.append((path, 0, "large_file", f"{int(size) / 1e6:.1f} MB"))
    diff = git(repo, "diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", base, sha).stdout
    path: Optional[str] = None
    ln = 0
    for raw in diff.splitlines():
        if raw.startswith("diff --git "):
            path = None
        elif raw.startswith("+++ "):
            tgt = raw[4:].strip().strip('"')
            path = tgt[2:] if tgt.startswith("b/") else None
        elif raw.startswith("--- "):
            continue
        elif raw.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@", raw)
            ln = int(m.group(1)) if m else 0
        elif raw.startswith("Binary files "):
            m = re.search(r" and \"?b/(.+?)\"? differ$", raw)
            if m:
                findings.append((m.group(1), 0, "binary_file", "binary content: review by hand"))
        elif raw.startswith("+") and path is not None:
            _scan_text(path, ln, raw[1:], findings, frags)
            ln += 1
    log = git(repo, "log", "--format=%H%x00%B%x00%x00", f"{base}..{sha}").stdout
    for chunk in log.split("\0\0"):
        h, _, body = chunk.strip("\0\r\n").partition("\0")
        for i, text in enumerate(body.splitlines(), 1):
            _scan_text(f"commit {h.strip()[:7]} message", i, text, findings, frags,
                       patterns=_LINE_PATTERNS[:-1], assignments=False)
    ok = set(allow)
    return [f for f in findings if f[0] not in ok and f"{f[0]}:{f[2]}" not in ok]


def print_findings(findings: List[Tuple], out: Out) -> None:
    for where, ln, kind, preview in findings[:60]:
        out(f"  {where}{':' + str(ln) if ln else ''}: {kind}: {preview}")
    if len(findings) > 60:
        out(f"  ... and {len(findings) - 60} more")


def scan(repo: str, sha: str = "HEAD", allow: Iterable[str] = (), fetch: bool = True,
         out: Out = print) -> int:
    full = rev(repo, sha)
    if not full:
        out(f"REFUSED: {sha}: not a commit")
        return EXIT_REFUSED
    if fetch:
        git(repo, "fetch", "--quiet", REMOTE, BRANCH, check=False, timeout=300)
    remote = rev(repo, f"refs/remotes/{REMOTE}/{BRANCH}")
    if not remote:
        out(f"REFUSED: no {REMOTE}/{BRANCH} to compare with")
        return EXIT_REFUSED
    n = git(repo, "rev-list", "--count", f"{remote}..{full}").stdout.strip()
    f = scan_range(repo, remote, full, allow)
    out(f"scan {remote[:7]}..{full[:7]} ({n} commit(s)): "
        + ("clean" if not f else f"{len(f)} finding(s)"))
    print_findings(f, out)
    return EXIT_OK if not f else EXIT_REFUSED


# ---------------------------------------------------------------- push

def push(repo: str, sha: str, *, allow: Iterable[str] = (), key_paths=None,
         ship_dir: Optional[str] = None, out: Out = print) -> int:
    full = rev(repo, sha)
    if not full:
        out(f"REFUSED: {sha}: not a commit")
        return EXIT_REFUSED
    head = rev(repo, "HEAD")
    if not head or not is_ancestor(repo, full, head):
        out(f"REFUSED: {full[:7]} is not on live main: land it first (P7 pushes what landed)")
        write_row({"step": "push", "ok": False, "sha": full, "refused": ["not landed"]}, ship_dir)
        return EXIT_REFUSED
    r = git(repo, "fetch", "--quiet", REMOTE, BRANCH, check=False, timeout=300)
    if r.returncode != 0:
        out(f"FAILED: git fetch {REMOTE} {BRANCH}: {(r.stderr or r.stdout).strip()}")
        write_row({"step": "push", "ok": False, "sha": full, "failed": "fetch"}, ship_dir)
        return EXIT_FAILED
    remote = rev(repo, f"refs/remotes/{REMOTE}/{BRANCH}")
    if not remote:
        out(f"REFUSED: no {REMOTE}/{BRANCH}")
        return EXIT_REFUSED
    if remote == full or is_ancestor(repo, full, remote):
        out(f"{full[:7]} is already on {REMOTE}/{BRANCH} ({remote[:7]})")
        write_row({"step": "push", "ok": True, "sha": full, "remote_before": remote,
                   "already": True}, ship_dir)
        return EXIT_OK
    if not is_ancestor(repo, remote, full):
        out(f"REFUSED: {REMOTE}/{BRANCH} ({remote[:7]}) has commits {full[:7]} lacks: never a "
            f"force push; merge them in, test, land, then push")
        write_row({"step": "push", "ok": False, "sha": full, "remote_before": remote,
                   "refused": ["remote diverged"]}, ship_dir)
        return EXIT_REFUSED
    n = int(git(repo, "rev-list", "--count", f"{remote}..{full}").stdout.strip() or 0)
    findings = scan_range(repo, remote, full, allow, key_paths)
    if findings:
        out(f"REFUSED: the scan of {remote[:7]}..{full[:7]} ({n} commit(s)) found "
            f"{len(findings)} thing(s) that must not go to the public repo unseen:")
        print_findings(findings, out)
        write_row({"step": "push", "ok": False, "sha": full, "remote_before": remote,
                   "commits": n, "refused": [f"{w}:{k}" for w, _l, k, _p in findings[:200]]},
                  ship_dir)
        return EXIT_REFUSED
    r = git(repo, "push", "--quiet", REMOTE, f"{full}:refs/heads/{BRANCH}", check=False, timeout=600)
    if r.returncode != 0:
        out(f"FAILED: git push: {(r.stderr or r.stdout).strip()}")
        write_row({"step": "push", "ok": False, "sha": full, "remote_before": remote,
                   "commits": n, "failed": "push"}, ship_dir)
        return EXIT_FAILED
    ls = git(repo, "ls-remote", REMOTE, f"refs/heads/{BRANCH}", check=False).stdout.split()
    ok = bool(ls) and ls[0] == full
    write_row({"step": "push", "ok": ok, "sha": full, "remote_before": remote, "commits": n,
               "remote_after": ls[0] if ls else None}, ship_dir)
    out(f"pushed {full[:7]} to {REMOTE}/{BRANCH}: {n} commit(s), scan clean"
        + ("" if ok else f" -- BUT the remote reads {ls[0][:7] if ls else 'nothing'}"))
    return EXIT_OK if ok else EXIT_FAILED


# ---------------------------------------------------------------- watch

_BOT_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})Z \[IMM\]")
_HARD_ERRORS = (("traceback", "Traceback (most recent call last)"),
                ("cycle_error", "] ! cycle error"),
                ("fail_safe", "fail-safe"),
                ("failsafe_alert", "ALERT [failsafe]"))
_WARN_RE = re.compile(r"\[IMM\] ! (.{0,48})")


def _warn_kind(s: str) -> str:
    return re.sub(r"\d+", "#", s.strip())[:40]


def find_restart(repo: str, status_dir: str, sha: str, since: datetime,
                 until: Optional[datetime] = None) -> Optional[Dict]:
    """The first config_history record at/after `since` whose git_sha is `sha` or a later
    commit (another change may have landed on top)."""
    day = since.astimezone(timezone.utc).date()
    last = (until or now_utc()).astimezone(timezone.utc).date()
    while day <= last:
        path = os.path.join(status_dir, f"config_history_{day.isoformat()}.jsonl")
        try:
            with open(path, "rb") as f:
                for raw in f:
                    try:
                        rec = json.loads(raw)
                    except ValueError:
                        continue
                    ts = _parse_ts(rec.get("ts"))
                    if not ts or ts < since:
                        continue
                    rs = rev(repo, str(rec.get("git_sha") or ""))
                    if rs and is_ancestor(repo, sha, rs):
                        return {"ts": ts, "run_id": rec.get("run_id"), "git_sha": rec.get("git_sha"),
                                "config_hash": rec.get("config_hash")}
        except OSError:
            pass
        day += timedelta(days=1)
    return None


def bot_log_since(status_dir: str, start: datetime, prelude: bool = True,
                  before_h: float = 3.0, until: Optional[datetime] = None
                  ) -> Tuple[Dict[str, List[str]], Dict[str, int], set]:
    """Hard errors and warning kinds in the bot's log from the first bot line at/after
    `start` to the end; with `prelude`, also the lines since the launcher start that led
    into that run (a new process's import errors come before its first stamped line).
    And the warning kinds of the `before_h` hours before `start`. Bot lines carry UTC
    stamps; the launcher's own lines carry local time, so they are never used as a clock."""
    hard: Dict[str, List[str]] = {k: [] for k, _s in _HARD_ERRORS}
    warns: Dict[str, int] = {}
    before: set = set()
    lo = start - timedelta(hours=before_h)
    day = lo.astimezone(timezone.utc).date()
    last = (until or now_utc()).astimezone(timezone.utc).date()
    pending: List[str] = []     # lines since the last launcher start, before the run
    inside = False
    while day <= last:
        path = os.path.join(status_dir, f"incentive-mm-{day.isoformat()}.log")
        day += timedelta(days=1)
        try:
            f = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                if inside:
                    _note(line, hard, warns)
                    continue
                if "launcher: starting incentive_mm" in line:
                    pending = []
                    continue
                m = _BOT_TS_RE.match(line)
                if m:
                    ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                    if ts >= start:
                        inside = True
                        if prelude:
                            for ln in pending:
                                _note(ln, hard, warns)
                        pending = []
                        _note(line, hard, warns)
                        continue
                    if ts >= lo:
                        w = _WARN_RE.search(line)
                        if w:
                            before.add(_warn_kind(w.group(1)))
                pending.append(line)
                if len(pending) > 5000:
                    del pending[:-5000]
    return hard, warns, before


def _note(line: str, hard: Dict[str, List[str]], warns: Dict[str, int]) -> None:
    for k, s in _HARD_ERRORS:
        if s in line:
            hard[k].append(line.strip()[:200])
    w = _WARN_RE.search(line)
    if w:
        k = _warn_kind(w.group(1))
        warns[k] = warns.get(k, 0) + 1


def watch(repo: str, sha: str, *, since: Optional[datetime] = None, minutes: float = 30.0,
          settle_s: float = 240.0, expect_restart: Optional[bool] = None,
          status_dir: Optional[str] = None, ship_dir: Optional[str] = None,
          clock: Callable[[], datetime] = now_utc, sleep: Callable[[float], None] = time.sleep,
          out: Out = print) -> int:
    full = rev(repo, sha)
    if not full:
        out(f"REFUSED: {sha}: not a commit")
        return EXIT_REFUSED
    sd = status_dir or STATUS_DIR
    lands = [r for r in read_rows(ship_dir) if r.get("step") == "land" and r.get("ok")
             and r.get("sha") == full]
    land_row = lands[-1] if lands else None
    if since is None:
        since = (_parse_ts(land_row.get("ts")) if land_row else None) or (clock() - timedelta(minutes=minutes))
    if expect_restart is None:
        expect_restart = (land_row or {}).get("restart", "self") != "none"
    deadline = clock() + timedelta(minutes=minutes)
    rec = None
    if expect_restart:
        out(f"waiting for the bot to start on {full[:7]} (since {since:%H:%M:%S}Z, up to {minutes:g} min)")
        while True:
            rec = find_restart(repo, sd, full, since, until=clock())
            if rec or clock() >= deadline:
                break
            sleep(20.0)
        if not rec:
            out(f"TIMEOUT: no bot start on {full[:7]} or later since {since:%Y-%m-%d %H:%M}Z")
            write_row({"step": "watch", "ok": False, "sha": full, "timeout": True}, ship_dir)
            return EXIT_TIMEOUT
        out(f"the bot started on {rec['git_sha']} at {rec['ts']:%H:%M:%S}Z (run {rec['run_id']}, "
            f"config {rec['config_hash']})")
    start = rec["ts"] if rec else since
    while clock() < start + timedelta(seconds=settle_s):
        sleep(max(1.0, min(30.0, (start + timedelta(seconds=settle_s) - clock()).total_seconds())))
    hard, warns, before = bot_log_since(sd, start, prelude=rec is not None, until=clock())
    problems = [f"{len(v)} {k} line(s), first: {v[0]}" for k, v in hard.items() if v]
    status: Dict = {}
    try:
        with open(os.path.join(sd, "status_incentive_mm.json"), encoding="utf-8") as f:
            status = json.load(f)
    except (OSError, ValueError):
        problems.append("the bot's status file can't be read")
    upd = _parse_ts(status.get("updated_at")) if status else None
    if status and (not upd or upd < clock() - timedelta(minutes=5)):
        problems.append(f"the bot's status file is stale (updated {status.get('updated_at')})")
    if status and upd and rec and upd < rec["ts"]:
        problems.append("the bot has not written its status since the restart")
    new_kinds = sorted(k for k in warns if k not in before)
    row = {"step": "watch", "ok": not problems, "sha": full,
           "run_id": rec["run_id"] if rec else None, "started": start.isoformat(timespec="seconds"),
           "problems": problems, "new_warning_kinds": new_kinds[:20],
           "cycles_today": status.get("cycles_today"), "errors_today": status.get("errors_today")}
    write_row(row, ship_dir)
    for m in problems:
        out(f"PROBLEM: {m}")
    if new_kinds:
        out("warning kinds new since the restart (not failures; read them): " + "; ".join(new_kinds[:10]))
    out(("LIVE CHECK OK" if not problems else "LIVE CHECK FAILED")
        + f": status {status.get('updated_at')}, cycles today {status.get('cycles_today')}, "
          f"errors today {status.get('errors_today')}")
    return EXIT_OK if not problems else EXIT_FAILED


# ---------------------------------------------------------------- cli

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="kl_ship.py", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=KL, help="the live tree (default: this file's folder)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("sha")
    c.add_argument("--allow-delete", action="store_true")
    la = sub.add_parser("land")
    la.add_argument("sha")
    la.add_argument("--now", metavar="REASON", help="skip the landing window, and say why")
    la.add_argument("--allow-delete", action="store_true")
    la.add_argument("--no-restart", action="store_true")
    s = sub.add_parser("scan")
    s.add_argument("sha", nargs="?", default="HEAD")
    s.add_argument("--allow", action="append", default=[], metavar="PATH[:KIND]")
    s.add_argument("--no-fetch", action="store_true")
    pu = sub.add_parser("push")
    pu.add_argument("sha")
    pu.add_argument("--allow", action="append", default=[], metavar="PATH[:KIND]")
    w = sub.add_parser("watch")
    w.add_argument("sha")
    w.add_argument("--minutes", type=float, default=30.0)
    w.add_argument("--settle", type=float, default=240.0, help="seconds the new run must live first")
    w.add_argument("--no-restart-expected", action="store_true")
    lg = sub.add_parser("log")
    lg.add_argument("n", nargs="?", type=int, default=10)
    a = ap.parse_args(argv)
    repo = os.path.abspath(a.repo)
    # the log and the bot's folder belong to the tree being shipped, wherever this file is
    ship_dir = os.path.join(repo, "run-logs", "ship")
    status_dir = os.path.join(repo, "run-logs", "incentive-mm")
    try:
        if a.cmd == "check":
            return check(repo, a.sha, a.allow_delete)
        if a.cmd == "land":
            return land(repo, a.sha, now=a.now is not None, reason=a.now or "",
                        allow_delete=a.allow_delete, restart=not a.no_restart, ship_dir=ship_dir)
        if a.cmd == "scan":
            return scan(repo, a.sha, a.allow, fetch=not a.no_fetch)
        if a.cmd == "push":
            return push(repo, a.sha, allow=a.allow, ship_dir=ship_dir)
        if a.cmd == "watch":
            return watch(repo, a.sha, minutes=a.minutes, settle_s=a.settle,
                         expect_restart=False if a.no_restart_expected else None,
                         status_dir=status_dir, ship_dir=ship_dir)
        if a.cmd == "log":
            for r in read_rows(ship_dir)[-a.n:]:
                print(json.dumps(r, sort_keys=True))
            return EXIT_OK
    except GitError as e:
        print(f"FAILED: {e}")
        return EXIT_FAILED
    return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
