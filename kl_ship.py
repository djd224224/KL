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
  python kl_ship.py land SHA --tests "MODULES"
                                  a bot change joins the window's batch (below)
  python kl_ship.py queue         what waits for the window's batch, and how the last ones went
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
  only a module it loaded        -> the same, while the running bot watches its modules
                                    (bot_modules.json, below); else restart_imm.ps1
                                    (python relaunch, book handed over);
  the launcher changed           -> restart_imm.ps1 -Task (a code-change exit keeps the
                                    launcher's old env: the 2026-08-01 gotcha).
--no-restart lands and prints the restart to run instead.

THE LAUNCHER IT COULD NOT STOP (2026-12-17). The window batch 10a02f5 changed the launcher's env
and this tool ran restart_imm.ps1 -Task from a normal shell: the script could not stop the task's
launcher (Windows PowerShell's Stop-Process is refused on the S4U chain), stopped the task anyway
and had three relaunched bots in a row hand their books over, each one back on the old env. The
script now ends before it touches the task or a bot, with exit 5 (RESTART_NEEDS_ELEVATION), and
this tool reads that as what it is: the landing is on main, the launcher change is NOT live, and
the PROBLEM line carries the command to run from an elevated PowerShell (exit 3). Any other
non-zero exit is reported as before ("restart_imm.ps1 exited N").

THE BOT SAYS WHAT IT LOADED (2026-12-16). The landing of e9341b8 changed four weather modules;
restart_imm.ps1 could not see the bot (its task runs S4U, in session 0, since 12/15), logged "no
incentive_mm process found - nothing to kill" and exited 0, so this tool read the landing OK
while the bot ran the old code. And bot_modules() knows only the modules incentive_mm.py names:
46 of the 92 repo modules reachable through them (nbm_text.py among them) landed as "not the
bot". Now the bot's code-change exit watches every repo module it has loaded, and the live bot
writes run-logs/incentive-mm/bot_modules.json (its pid, module_watch, the modules). While that
pid is a live python, its modules count as bot files and a change to one is "self": no script
has to reach the bot. A module incentive_mm.py imports that the running bot has not loaded yet is
"load": no restart, since the bot reads the new code the first time it imports it; it still lands
in the window's batch with its tests, and `watch` checks the log without waiting for a start. A
missing file, a gone pid or module_watch false (IMM_EXIT_ON_MODULE_CHANGE=0) is the old way:
incentive_mm.py's own imports, and restart_imm.ps1.

THE WINDOW BATCH (Jack 2026-12-10: "Yes, build C"). A bot change landed with --tests
"MODULES" (the test modules P7 runs for it) joins the window's queue instead of racing the
hour's other changes. One waiting kl_ship merges every queued change onto live main in a
temporary worktree, runs the union of their test modules on the merged commit, and at minute 50
fast-forwards live main to it: one landing and one restart for all of them. A change whose merge
conflicts, whose own modules fail there, or whose files are hand-edited in the live tree is held
(exit 2, the reason printed); the rest land. One alone on top of main lands as its own sha, not
re-tested (only load-checked). Every other landing waits while a batch holds the landing lock,
so main can't move under it. Without --tests a bot change waits and races as before.

THE BATCH PLAN (Jack 2026-12-12: "Do this task here: Fix kl_ship window batches running out of
time"). The batch starts as early as the queue's tests need -- each module's longest of its last
5 batch runs (test_times.json in the ship folder), x1.25, plus a minute -- from minute 45 back to
minute 25 at the earliest, so it is done by minute 50; and it takes the queued changes oldest
first while they fit before minute 54: one that doesn't waits for the next window, first in
line there. Fixed at minute 45 the batch had 10 minutes, and the 07:50 and 08:50 ET batches of
12/12 (6 changes, 14-18 modules, ~11+ min run one by one) ran out of time and landed nothing,
twice, while the queue only grew: three --now landings that day got the changes out.

TIMING NEW MODULES (Jack 2026-12-15: "a"). Before a --tests change joins the queue, each of its
modules no batch has run yet is run once on the change's own commit -- a fresh worktree, one at a
time, the batch's own runner -- and that time plans it in place of the plan's guess (60 s,
TEST_S_DEFAULT). The guess priced 14 never-batched modules of the 12/15 toxic-fill change at
17.5 min (they ran in ~1.5 one at a time) and its 23-module plan at 31 min, more than any window
holds: it waited 3 windows and was refused. A module is only timed when a batch runs it, so it never would
have been. The time rides on the change's queue entry; a batch's own runs replace it. A module
that fails or times out there refuses the land (exit 2), as a failure on the batch holds it.

THE LOAD CHECK (Jack 2026-12-23: "Yes", to refusing code that fails its load check). Every landing
that touches the bot first starts the bot's code, without running it: a child python in a worktree
on that commit sets the launcher's env, imports incentive_mm and then each bot module the change
touches. Until then a change that landed alone was never run at all by this tool, and the bot,
which made the same check on its way out, cancelled its whole book and relaunched into the broken
code until someone repaired it. Code that does not load is refused (exit 2) before it waits for
the window or joins the queue, with the error and its line. The window batch checks the merged
code once more (its tests reuse what that compiled); when that fails, change by change, so only
the one that breaks it is held. Up to a minute when nothing is compiled yet. It is not a test: a
change that loads can still be wrong. `land SHA --now REASON --no-load-check` lands without it,
for a fix the check itself stands in the way of.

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
The status is written at the end of a cycle, and the first cycle after a restart
re-prices the whole handed-over book: on 12/17 it took 6-8 min (about 4,200 orders),
and both watches that day failed at 4 min on a healthy bot. So a run that has not
written its status yet is waited for, up to FIRST_STATUS_MIN (15) minutes from its
start (--first-status-min), with the orders it places shown meanwhile; past that it
fails as before, saying whether the run placed any orders at all.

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
import contextlib
import json
import os
import re
import shutil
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
# THE LAUNCHER IT COULD NOT STOP (2026-12-17): restart_imm.ps1's $ExitNeedsElevation -- its -Task
# run could not stop the task's launcher from this shell and touched nothing
RESTART_NEEDS_ELEVATION = 5
# A LAUNCHER RESTART HAS A WAY BACK (Jack 2026-12-22: "always have a backup option if the plan
# doesnt work as planned ... e.g. return to the old bot code"): it runs through imm_restart_guard.py,
# which puts the code that was running back when the bot does not quote on the new one. Its exits:
GUARD_SCRIPT = "imm_restart_guard.py"
GUARD_REFUSED, GUARD_WENT_BACK, GUARD_DOWN = 3, 4, 6
GUARD_MAX_S = 2 * 3600        # two restarts and two waits, each at its longest, are about 65 min
BOT_MODULES_FILE = "bot_modules.json"   # THE BOT SAYS WHAT IT LOADED (incentive_mm.py writes it)
REMOTE, BRANCH = "origin", "main"

EXIT_OK, EXIT_REFUSED, EXIT_FAILED, EXIT_TIMEOUT = 0, 2, 3, 4

# THE FIRST CYCLE (Jack 2026-12-17: "Do this task here: kl_ship watch: wait out the IMM's
# slow first cycle"). The live check waits this long from the new run's start for its
# first status. Measured: every watch through 12/16 found it inside 4 min; on 12/17 the
# first cycle took 6-8 min re-pricing ~4,200 handed-over orders (54502bb, f939ff4).
FIRST_STATUS_MIN = 15.0
FIRST_STATUS_POLL_S = 20.0
FIRST_STATUS_SAY_S = 120.0      # a progress line at most this often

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
    "fx_event_fair.py", "ccl_fair.py", "brl_fair.py", "crypto_event_fair.py", "cpi_far_fair.py",   # fairs a wave runs on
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

def restart_of(touched: set, mods: set, self_watch: bool = False,
               loaded: Optional[set] = None) -> str:
    """The restart a change to `touched` needs (`mods`: the repo modules the bot imports;
    `self_watch`: the running bot restarts itself when a module it loaded changes, and
    `loaded` names those modules)."""
    if touched & set(LAUNCHER_FILES):
        return "task"
    if BOT_SOURCE in touched:
        return "self"
    if not touched & mods:
        return "none"
    if not self_watch:
        return "python"
    return "self" if touched & (loaded or set()) else "load"


def _pid_is_python(pid: int) -> bool:
    """Is `pid` a running python? tasklist lists every session's processes, an S4U bot's
    in session 0 included (Win32_Process does too; only its command line is hidden)."""
    if os.name != "nt":
        return False
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    first = (r.stdout or "").strip().split(",")[0].strip('"').lower()
    return first.startswith("python")


def live_bot(repo: str, pid_alive: Optional[Callable[[int], bool]] = None) -> Optional[Dict]:
    """THE BOT SAYS WHAT IT LOADED: the running bot's bot_modules.json (its pid, module_watch,
    the repo modules it loaded), or None when there is none, it can't be read, or the run that
    wrote it is gone (its pid no longer a running python). Read-only."""
    path = os.path.join(repo, "run-logs", "incentive-mm", BOT_MODULES_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        pid = int(d["pid"])
        mods = [str(m) for m in d.get("modules") or []]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if not (pid_alive or _pid_is_python)(pid):
        return None
    return {"pid": pid, "module_watch": d.get("module_watch") is True, "modules": mods,
            "run_id": d.get("run_id")}


def live_modules(live: Optional[Dict]) -> set:
    """The repo modules the running bot says it loaded (live_bot), as file names."""
    return {m for m in (live or {}).get("modules", []) if m.endswith(".py") and "/" not in m
            and "\\" not in m and m != BOT_SOURCE}


def change_files(repo: str, sha: str) -> Dict:
    """Read-only. The change's own files -- from its merge base with live main to `sha`, so
    the commits main gained since don't count -- and the restart they need."""
    head = rev(repo, "HEAD") or sha
    mb = git(repo, "merge-base", head, sha, check=False).stdout.strip() or head
    parts = git(repo, "diff", "--name-status", "--no-renames", "-z", mb, sha).stdout.split("\0")
    c: Dict = {"base": mb, "added": [], "modified": [], "deleted": []}
    for st, path in zip(parts[0::2], parts[1::2]):
        if st:
            c.get({"A": "added", "D": "deleted"}.get(st[0], "modified")).append(path)
    touched = set(c["added"] + c["modified"] + c["deleted"])
    live = live_bot(repo)
    loaded = live_modules(live)
    mods = bot_modules(repo, sha) | bot_modules(repo, head) | loaded
    c["bot_files"] = sorted(touched & ({BOT_SOURCE} | set(LAUNCHER_FILES) | mods))
    c["restart"] = restart_of(touched, mods, bool(live and live["module_watch"]), loaded)
    return c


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
    live = live_bot(repo)
    loaded = live_modules(live)
    mods = bot_modules(repo, full) | bot_modules(repo, head) | loaded
    p["bot_files"] = sorted(touched & ({BOT_SOURCE} | set(LAUNCHER_FILES) | mods))
    p["restart"] = restart_of(touched, mods, bool(live and live["module_watch"]), loaded)
    p["wave_skill"] = wave_skill_check(repo, head, full, touched)
    return p


RESTART_TEXT = {
    "none": "none needed (the bot's code is unchanged)",
    "self": ("the bot restarts itself at its safe window (incentive_mm.py changed, or a "
             "module the running bot loaded: its module watch)"),
    "load": ("no restart: the running bot has not loaded the changed module(s) yet and reads "
             "the new code the first time it imports them"),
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
    guard = os.path.join(repo, GUARD_SCRIPT)
    if task and os.path.isfile(guard):
        out(f"restarting through {GUARD_SCRIPT} (it puts the running code back if the bot does not "
            f"quote on the new one)")
        r = _run([sys.executable, guard, "run"], cwd=repo, timeout=GUARD_MAX_S)
        for ln in (r.stdout or "").strip().splitlines()[-8:]:
            out(f"  {ln}")
        if r.returncode != GUARD_REFUSED:
            return r.returncode
        out("the guard refused before touching anything: restarting without it")
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script]
    if task:
        args.append("-Task")
    out(f"restarting: {RESTART_SCRIPT}{' -Task' if task else ''} (the bot hands its book over first)")
    r = _run(args, cwd=repo, timeout=1800)
    tail = (r.stdout or "").strip().splitlines()[-6:]
    for ln in tail:
        out(f"  {ln}")
    return r.returncode


def elevated_restart_command(repo: str, task: bool = True) -> str:
    """The restart to run by hand from an elevated PowerShell."""
    return (f'powershell -NoProfile -ExecutionPolicy Bypass -File "{os.path.join(repo, RESTART_SCRIPT)}"'
            + (" -Task" if task else ""))


def restart_problem(repo: str, task: bool, rc: int) -> str:
    """What a restart that did not exit 0 means for the landing, in plain words."""
    if task and rc == RESTART_NEEDS_ELEVATION:
        return ("the launcher change is NOT LIVE: the landing is on main, but "
                f"{RESTART_SCRIPT} -Task could not stop the task's launcher from this shell, so it "
                "touched nothing -- the task was not stopped and no bot was asked to hand over; "
                "the bot runs on under the launcher's OLD env. Run this from an ELEVATED "
                f"PowerShell: {elevated_restart_command(repo)}")
    if task and rc == GUARD_WENT_BACK:
        return ("the landing is on main but NOT LIVE: the bot did not quote on it, so "
                f"{GUARD_SCRIPT} put the code that ran before back on disk and the bot quotes on that. "
                "The files put back are uncommitted: commit the revert, then find out why")
    if task and rc == GUARD_DOWN:
        return ("THE BOT IS NOT QUOTING: not on this landing, and not on the code that ran before it, "
                f"which {GUARD_SCRIPT} put back. Read run-logs/incentive-mm/restart-guard.log now")
    return f"{RESTART_SCRIPT} exited {rc}"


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
    if p["restart"] != "none":
        out('a bot change: `land SHA --tests "MODULES"` joins the window\'s batch (merged with the '
            "hour's other changes, tested together, one landing and one restart)")
    ws = wave_skill_line(p["wave_skill"])
    if ws:
        out(ws)
    return EXIT_OK


# THE LOAD CHECK (Jack 2026-12-23; the docstring's section). The last line is its proof: a module
# that ends the process quietly (sys.exit at import) did not load either.
LOAD_CHECK_CODE = """
import importlib, sys
names, sys.argv[1:] = sys.argv[1:], []
try:
    import imm_launcher_env as le
except ModuleNotFoundError:
    le = None
if le:
    le.apply(le.launcher_env())
import incentive_mm
for name in names:
    importlib.import_module(name)
print("THE BOT LOADS")
"""
LOAD_CHECK_TIMEOUT_S = 300    # measured 12/23: 46 s with nothing compiled on a busy box, 2 s after


def run_load_check(wt: str, files: Iterable[str]) -> str:
    """Does the bot's code in the worktree `wt` load, with its launcher's env? `files`: the bot
    files the change touches (each module among them is imported too). "" when it does, else the
    error and its line."""
    mods = [f[:-3] for f in files if f.endswith(".py") and "/" not in f and f != BOT_SOURCE
            and os.path.isfile(os.path.join(wt, f))]
    try:
        r = subprocess.run([sys.executable, "-c", LOAD_CHECK_CODE, *mods], cwd=wt,
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=LOAD_CHECK_TIMEOUT_S, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    except subprocess.TimeoutExpired:
        return f"it had not loaded after {LOAD_CHECK_TIMEOUT_S} s"
    if r.returncode == 0 and "THE BOT LOADS" in (r.stdout or ""):
        return ""
    lines = [ln.strip() for ln in (r.stderr or "").splitlines() if ln.strip()]
    at = re.findall(r'File "([^"]+)", line ([0-9]+)', r.stderr or "")
    return ((lines[-1][:300] if lines else f"it ended with exit code {r.returncode} and no error")
            + (f" ({os.path.basename(at[-1][0])} line {at[-1][1]})" if at else ""))


def load_problem(repo: str, sha: str, files: Iterable[str],
                 load_check: Callable[[str, Iterable[str]], str], out: Out) -> List[str]:
    """THE LOAD CHECK on one commit, in a worktree of its own: [] or what to refuse it with."""
    out(f"load check: does the bot's code load on {sha[:7]}? (up to a minute)")
    with sha_worktree(repo, sha) as wt:
        why = load_check(wt, files)
    if why:
        return [f"the bot's code does not load on {sha[:7]}: {why}. Fix it, test again, land again"]
    out("  it loads")
    return []


def land(repo: str, sha: str, *, now: bool = False, reason: str = "",
         allow_delete: bool = False, restart: bool = True,
         clock: Callable[[], datetime] = now_utc, sleep: Callable[[float], None] = time.sleep,
         restart_runner: Optional[Callable[[str, bool, Out], int]] = None,
         ship_dir: Optional[str] = None, out: Out = print, tests=None,
         test_runner: Optional[Callable[[str, str], int]] = None, time_modules: bool = True,
         time_runner: Optional[Callable[[str, str], int]] = None,
         load_check: Optional[Callable[[str, Iterable[str]], str]] = run_load_check) -> int:
    ship_dir = ship_dir or SHIP_DIR
    p = plan_landing(repo, sha, allow_delete)
    tests = parse_tests(tests)

    def refused(problems: List[str], waited: float = 0.0) -> int:
        for m in problems:
            out(f"REFUSED: {m}")
        write_row({"step": "land", "ok": False, "sha": p["sha"] or sha, "base": p["base"],
                   "refused": problems, "waited_s": round(waited)}, ship_dir)
        return EXIT_REFUSED

    if load_check is None and not now:
        return refused(["--no-load-check goes with --now REASON: it is for a fix that cannot wait"])
    # THE WINDOW BATCH: a bot change with its test modules waits in the window's queue; main
    # having moved since it was tested is fine there (the batch merges and re-tests)
    if tests and not now and p["sha"]:
        moved_only = bool(p["problems"]) and all("does not contain" in m for m in p["problems"])
        ch = change_files(repo, p["sha"]) if (not p["problems"] or moved_only) else None
        if ch and ch["restart"] != "none":
            if ch["deleted"] and not allow_delete:
                return refused([f"the change deletes {len(ch['deleted'])} file(s) "
                                f"({', '.join(ch['deleted'][:5])}): pass --allow-delete if that is "
                                f"the approved change"])
            bad = live_tree_problems(repo, ch, p["base"]) if moved_only else []
            if bad:
                return refused(bad)
            out(f"{p['sha'][:7]} (its own change on {ch['base'][:7]}): {len(ch['added'])} added, "
                f"{len(ch['modified'])} modified, {len(ch['deleted'])} deleted; restart: "
                f"{RESTART_TEXT[ch['restart']]}")
            runner = test_runner or (lambda wt, m: run_test_module(wt, m, ship_dir))
            return _land_queued(repo, p, ch, tests, clock=clock, sleep=sleep, ship_dir=ship_dir,
                                out=out, test_runner=runner, restart=restart,
                                restart_runner=restart_runner, refused=refused,
                                time_runner=(time_runner or runner) if time_modules else None,
                                load_check=load_check)
    if p["problems"]:
        return refused(p["problems"])
    print_plan(p, out)
    if p["restart"] != "none" and load_check is None:
        out("--no-load-check: NOT checked that the bot's code loads")
    elif p["restart"] != "none":
        bad = load_problem(repo, p["sha"], p["bot_files"], load_check, out)
        if bad:
            return refused(bad)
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
    # the landing lock: never while a window batch is being built and landed
    t_lock = clock()
    lk = hold_landing_lock(ship_dir, clock, sleep, out)
    waited += (clock() - t_lock).total_seconds()        # the ship log counts the lock's wait too
    if lk is None:
        return refused([f"a window batch held the landing lock for {BATCH_LOCK_WAIT_S // 60} min: "
                        f"`python kl_ship.py queue`, then land again"], waited)
    try:
        p = plan_landing(repo, sha, allow_delete)       # main may have moved meanwhile
        if p["problems"]:
            if any("does not contain" in m for m in p["problems"]) and not tests \
                    and change_files(repo, p["sha"])["restart"] != "none":
                out('tip: land a bot change with --tests "MODULES" to join the window\'s batch')
            return refused(p["problems"], waited)
        return _fast_forward(repo, p, waited=waited, now=now, reason=reason, restart=restart,
                             restart_runner=restart_runner, clock=clock, ship_dir=ship_dir, out=out,
                             extra={"load_check": False} if load_check is None else None)
    finally:
        lk.release()


def _fast_forward(repo: str, p: Dict, *, waited: float, now: bool, reason: str, restart: bool,
                  restart_runner, clock, ship_dir: str, out: Out, extra: Optional[Dict] = None) -> int:
    """Fast-forward live main to the planned sha (under the landing lock), check it, run the
    restart it needs, and log it."""
    dirty_before = uncommitted(repo)
    r = git(repo, "merge", "--ff-only", "--quiet", p["sha"], check=False)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        out(f"FAILED: the fast-forward: {msg}")
        write_row({"step": "land", "ok": False, "sha": p["sha"], "base": p["base"],
                   "failed": f"merge --ff-only: {msg}", "waited_s": round(waited)}, ship_dir)
        return EXIT_FAILED
    landed_at = clock()
    p["landed_at"] = landed_at.isoformat(timespec="seconds")
    bad = verify_landed(repo, p, dirty_before)
    restart_rc = None
    if p["restart"] in ("task", "python"):
        if restart:
            restart_rc = (restart_runner or run_restart_script)(repo, p["restart"] == "task", out)
            if restart_rc != 0:
                bad.append(restart_problem(repo, p["restart"] == "task", restart_rc))
        else:
            out(f"--no-restart: run {RESTART_TEXT[p['restart']]} yourself")
    row = {"step": "land", "ok": not bad, "sha": p["sha"], "base": p["base"],
           "ts": landed_at.isoformat(timespec="seconds"),
           "added": p["added"], "modified": p["modified"], "deleted": p["deleted"],
           "bot_files": p["bot_files"], "restart": p["restart"], "restart_rc": restart_rc,
           "waited_s": round(waited), "now": bool(now), "reason": reason,
           "wave_skill": p["wave_skill"]["files"],
           "wave_skill_waived": p["wave_skill"]["waived"],
           "problems": bad}
    row.update(extra or {})
    write_row(row, ship_dir)
    for m in bad:
        out(f"PROBLEM: {m}")
    out(f"landed {p['sha'][:7]} on live main (was {p['base'][:7]})"
        + ("" if not bad else " -- WITH PROBLEMS, read them above"))
    if p["restart"] == "task" and restart_rc == RESTART_NEEDS_ELEVATION:
        out(f"next: the elevated restart above, then python kl_ship.py watch {p['sha'][:7]}")
    elif p["restart"] != "none":
        out(f"next: python kl_ship.py watch {p['sha'][:7]}")
    ws = wave_skill_line(p["wave_skill"])
    if ws:
        out(ws)                                         # last, so a tail of the output keeps it
    return EXIT_OK if not bad else EXIT_FAILED


# ---------------------------------------------------------------- the window batch
#
# THE WINDOW BATCH (Jack 2026-12-10: "Yes, build C"). 12/06-12/10 eight bot changes each lost
# an hour or two (600 min in all): 4 waited for the window while a change that lands any time
# moved live main (at minute 50 the tested commit no longer sat on top: refused), and 4 lost
# the race inside the window to another bot change (their next-hour landings cost ~3 extra
# bot restarts). Now a bot change landed with --tests joins the window's queue. From ET minute
# 45 one waiting process (the batch lock) merges every queued change onto live main, in queue
# order, in a temporary worktree; runs the union of their test modules on that merged commit;
# and at minute 50 fast-forwards live main to it: every change in one landing, one restart.
# - A change whose merge conflicts, whose own test modules fail on the batch (a module two list:
#   the newer is held first), or whose files are hand-edited in the live tree, is held: its land
#   exits 2 with the reason, and the rest land. A failing module's output tail is in the ship
#   folder as batch_test_MODULE.txt.
# - A change that alone sits on top of live main lands as its own sha, not re-tested.
# - THE LOAD CHECK (12/23): each change's own code before it queues, then the merged code (change
#   by change when that does not load, so only the one that breaks it is held).
# - THE BATCH PLAN (12/12): it starts as early as its queue's tests need (BATCH_EARLIEST_MIN at
#   the earliest, BATCH_START_MIN at the latest), planned on each module's measured time; and it
#   takes the changes oldest first while their tests fit before minute 54 -- the rest wait for
#   the next window, first in line there. Still out of time by minute 54 (a plan short of the
#   run: the run's times are kept, so the next plan is longer): everything waits for the next
#   window (BATCH_MAX_WINDOWS at most).
# - TIMING NEW MODULES (12/15): a module no batch has run is timed once on the change's own code
#   before it queues (time_new_modules), so the plan never rests on the 60 s guess; a failure
#   there refuses the land.
# - While the batch is built and landed, every other landing waits for the batch lock, so main
#   cannot move under it; a change waiting in the queue whose kl_ship process has gone is
#   dropped, never landed unwatched.
# - The locks are OS locks (msvcrt / flock) held by an open file: they go the moment their
#   process dies, so there is never a stale lock to clear.
BATCH_START_MIN = 45          # the latest the batch starts; earlier when its queue's tests need it
BATCH_EARLIEST_MIN = 25       # ... but never before this minute
BATCH_MARGIN = 1.25           # each module's planned time = its longest recent run x this
BATCH_OVERHEAD_S = 60.0       # the batch's worktree, merges and landing checks (the load check
                              # compiles what its first test of the bot would have)
TEST_TIMES_FILE = "test_times.json"     # {module: [seconds of its last batch runs]}
TEST_TIMES_KEEP = 5
TEST_S_DEFAULT = 60.0         # a module no batch has run yet
# a module no batch has run yet: the longest of its runs on the box 2026-12-12 (one at a time,
# the box short of RAM), rounded up; the batch's own runs replace these
TEST_S_SEED = {"test_incentive_mm": 270.0, "test_imm_test_sandbox": 170.0, "test_imm_dashboard": 80.0,
               "test_risk_daemon": 40.0, "test_pvd_scan_budget": 40.0, "test_pvd_scan_left_out": 40.0,
               "test_imm_quote_gaps": 40.0, "test_pvd_scan_held": 30.0,
               "test_imm_earnings_overrides": 30.0}
TIME_WORKTREE_PREFIX = "kl-ship-time-"    # the pre-queue timing's worktrees (a batch's are kl-ship-batch-)
TIME_WORKTREE_STALE_S = 24 * 3600         # one a killed kl_ship left: no timing runs this long
BATCH_POLL_S = 20.0
BATCH_LOCK_WAIT_S = 35 * 60   # a batch from minute 25 holds the landing lock until it lands (50-54)
BATCH_MAX_WINDOWS = 3
TEST_TIMEOUT_S = 600          # the window's whole budget (:45-:54): past it the batch is late
QUEUE_FILE, QUEUE_LOCK, BATCH_LOCK, WAIT_DIR = "queue.json", "queue.lock", "batch.lock", "wait"
KEEP_DAYS = 2
_MODULE_RE = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")


class FileLock:
    """An OS lock on the first byte of `path` (msvcrt on Windows, flock elsewhere): held while
    this object holds it, released the moment its process dies. A second handle -- another
    process, or another FileLock in this one -- can't take it meanwhile."""

    def __init__(self, path: str):
        self.path = path
        self.f = None

    def acquire(self, wait_s: float = 0.0) -> bool:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        f = open(self.path, "a+")
        t0 = time.monotonic()
        while True:
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.f = f
                return True
            except OSError:
                if time.monotonic() - t0 >= wait_s:
                    f.close()
                    return False
                time.sleep(0.05)

    def release(self) -> None:
        f, self.f = self.f, None
        if f is None:
            return
        try:
            f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            f.close()

    def held_elsewhere(self) -> bool:
        """Does another handle hold it? (takes and gives it back when free)"""
        if self.f is not None or not os.path.exists(self.path):
            return False
        if self.acquire(0):
            self.release()
            return False
        return True


def window_id(t: datetime) -> str:
    """The landing window's hour, "YYYY-MM-DDTHH" UTC (an ET hour is a UTC hour)."""
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")


def window_end(t: datetime) -> datetime:
    """The last second of the hour's landing window (minute 54)."""
    t = t.astimezone(timezone.utc)
    return t.replace(minute=WINDOW_LAST_MIN, second=59, microsecond=0)


def in_batch_phase(t: datetime, start_min: int = BATCH_START_MIN) -> bool:
    return start_min <= t.astimezone(timezone.utc).minute <= WINDOW_LAST_MIN


def next_batch_start(t: datetime, start_min: int = BATCH_START_MIN) -> datetime:
    t = t.astimezone(timezone.utc)
    if in_batch_phase(t, start_min):
        return t
    start = t.replace(minute=start_min, second=0, microsecond=0)
    if t.minute > WINDOW_LAST_MIN:
        start += timedelta(hours=1)
    return start


# ---------------------------------------------------------------- the batch plan

def test_times(ship_dir: str) -> Dict[str, List[float]]:
    """{module: [seconds of its last batch runs]}; {} when unread."""
    d = _read_json(os.path.join(ship_dir, TEST_TIMES_FILE), {})
    if not isinstance(d, dict):
        return {}
    out: Dict[str, List[float]] = {}
    for m, v in d.items():
        if isinstance(v, list):
            secs = [float(x) for x in v if isinstance(x, (int, float)) and x >= 0]
            if secs:
                out[str(m)] = secs[-TEST_TIMES_KEEP:]
    return out


def note_test_time(ship_dir: str, module: str, secs: float) -> None:
    """Keep a batch run's time (only the batch, under the batch lock, writes the file)."""
    d = test_times(ship_dir)
    d[module] = (d.get(module, []) + [round(max(0.0, secs), 1)])[-TEST_TIMES_KEEP:]
    os.makedirs(ship_dir, exist_ok=True)
    p = os.path.join(ship_dir, TEST_TIMES_FILE)
    tmp = p + f".{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=1, sort_keys=True)
        os.replace(tmp, p)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass


def module_secs(times: Dict[str, List[float]], module: str) -> float:
    """A module's planned run: its longest of the last runs kept; else the seed, else default."""
    runs = times.get(module) or []
    return max(runs) if runs else TEST_S_SEED.get(module, TEST_S_DEFAULT)


def plan_times(entries: Sequence[Dict], times: Dict[str, List[float]]) -> Dict[str, List[float]]:
    """TIMING NEW MODULES: the batch runs' times, plus each queued change's own run ("secs" on its
    entry) of a module no batch has run yet -- the longest when two changes timed it. A batch's
    run always wins. Idempotent."""
    out = dict(times)
    for e in entries:
        secs = e.get("secs")
        if not isinstance(secs, dict):
            continue
        for m, s in secs.items():
            if times.get(m) or isinstance(s, bool) or not isinstance(s, (int, float)) or s < 0:
                continue
            out[m] = [max([float(s)] + list(out.get(m) or []))]
    return out


def batch_modules(entries: Sequence[Dict]) -> List[str]:
    """The union of the entries' test modules, in queue order."""
    mods: List[str] = []
    for e in entries:
        for m in e.get("tests") or []:
            if m not in mods:
                mods.append(m)
    return mods


def plan_secs(modules: Sequence[str], times: Dict[str, List[float]]) -> float:
    return BATCH_OVERHEAD_S + BATCH_MARGIN * sum(module_secs(times, m) for m in modules)


def batch_start_min(entries: Sequence[Dict], times: Dict[str, List[float]]) -> int:
    """The minute the batch starts so its planned tests are done by minute 50: minute 45 at the
    latest, BATCH_EARLIEST_MIN at the earliest."""
    need_min = -(-plan_secs(batch_modules(entries), plan_times(entries, times)) // 60)  # ceil
    return int(max(BATCH_EARLIEST_MIN, min(BATCH_START_MIN, WINDOW_FIRST_MIN - need_min)))


def fit_batch(entries: Sequence[Dict], budget_s: float,
              times: Dict[str, List[float]]) -> Tuple[List[Dict], List[Dict]]:
    """(the entries the batch takes, the ones that wait): oldest first, each taken while the
    union of the taken ones' modules is planned to run inside budget_s; one that doesn't fit
    waits (a later one whose modules do still fits)."""
    times = plan_times(entries, times)
    take: List[Dict] = []
    wait: List[Dict] = []
    for e in entries:
        if plan_secs(batch_modules(take + [e]), times) <= budget_s:
            take.append(e)
        else:
            wait.append(e)
    return take, wait


def _read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _queue_load(ship_dir: str) -> Dict:
    q = _read_json(os.path.join(ship_dir, QUEUE_FILE), {})
    q = q if isinstance(q, dict) else {}
    q.setdefault("entries", [])
    q.setdefault("outcomes", {})
    q.setdefault("windows", {})
    return q


def queue_read(ship_dir: str) -> Dict:
    """The queue, read under its lock (on Windows a reader holding queue.json open would make a
    writer's replace fail)."""
    lk = FileLock(os.path.join(ship_dir, QUEUE_LOCK))
    if not lk.acquire(wait_s=60):
        raise GitError("the landing queue's lock was held for 60 s")
    try:
        return _queue_load(ship_dir)
    finally:
        lk.release()


def queue_update(ship_dir: str, fn: Callable[[Dict], object], now: Optional[datetime] = None):
    """Read-modify-write queue.json under the queue lock; returns fn(q). Outcomes and windows
    older than KEEP_DAYS go."""
    lk = FileLock(os.path.join(ship_dir, QUEUE_LOCK))
    if not lk.acquire(wait_s=60):
        raise GitError("the landing queue's lock was held for 60 s")
    try:
        q = _queue_load(ship_dir)
        res = fn(q)
        cut = (now or now_utc()) - timedelta(days=KEEP_DAYS)
        q["outcomes"] = {k: v for k, v in q["outcomes"].items()
                         if (_parse_ts(v.get("at")) or cut) >= cut}
        q["windows"] = {k: v for k, v in q["windows"].items()
                        if (_parse_ts(v.get("at")) or cut) >= cut}
        path = os.path.join(ship_dir, QUEUE_FILE)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(q, f, indent=1, sort_keys=True)
        for i in range(20):                 # an older kl_ship or an editor may hold it open a moment
            try:
                os.replace(path + ".tmp", path)
                break
            except PermissionError:
                if i == 19:
                    raise
                time.sleep(0.1)
        return res
    finally:
        lk.release()


def wait_lock(ship_dir: str, sha: str) -> FileLock:
    return FileLock(os.path.join(ship_dir, WAIT_DIR, f"{sha}.lock"))


def parse_tests(spec) -> List[str]:
    if not spec:
        return []
    if isinstance(spec, str):
        spec = re.split(r"[\s,]+", spec)
    out: List[str] = []
    for m in spec:
        m = str(m).strip()
        if m and m not in out:
            out.append(m)
    return out


def live_tree_problems(repo: str, ch: Dict, head: str) -> List[str]:
    """The live tree against one change's own files (change_files): an untracked file where it
    adds one, uncommitted edits where it changes one. The batch holds that change alone."""
    bad = []
    for f in ch["added"]:
        tracked = git(repo, "cat-file", "-e", f"{head}:{f}", check=False).returncode == 0
        if not tracked and os.path.lexists(os.path.join(repo, f)):
            bad.append(f"{f} already exists in the live tree (untracked)")
    for f in ch["modified"] + ch["deleted"]:
        if git(repo, "cat-file", "-e", f"{head}:{f}", check=False).returncode != 0:
            continue                            # gone from main since: the merge decides
        if not os.path.isfile(os.path.join(repo, f)) or live_hash(repo, f) != blob_of(repo, head, f):
            bad.append(f"{f} has uncommitted changes in the live tree")
    return bad


def tests_problems(repo: str, sha: str, tests: List[str]) -> List[str]:
    bad = []
    for m in tests:
        if not _MODULE_RE.match(m):
            bad.append(f"--tests: {m!r} is not a module name")
        elif git(repo, "cat-file", "-e", f"{sha}:{m.replace('.', '/')}.py", check=False).returncode != 0:
            bad.append(f"--tests: {m}.py is not in {sha[:7]}")
    return bad


def run_test_module(wt: str, module: str, log_dir: Optional[str] = None) -> int:
    """`python -m unittest MODULE` in the batch's worktree (never discovery); its exit code
    (124 on a timeout). A failure's output tail goes to log_dir/batch_test_MODULE.txt."""
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", module], cwd=wt, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=TEST_TIMEOUT_S)
        rc, tail = r.returncode, ((r.stdout or "") + (r.stderr or ""))[-20000:]
    except subprocess.TimeoutExpired:
        rc, tail = 124, f"timed out after {TEST_TIMEOUT_S} s"
    if rc != 0 and log_dir:
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, f"batch_test_{module}.txt"), "w", encoding="utf-8") as f:
            f.write(tail)
    return rc


def _time_worktree(repo: str, sha: str) -> str:
    """A fresh folder for a worktree on one commit (sha_worktree), beside the batch's (the tests
    find the same files beside them). Those worktrees a killed kl_ship left a day ago are removed."""
    d = os.path.join(repo, ".claude", "worktrees")
    os.makedirs(d, exist_ok=True)
    for name in os.listdir(d):
        if not name.startswith(TIME_WORKTREE_PREFIX):
            continue
        p = os.path.join(d, name)
        try:
            stale = time.time() - os.path.getmtime(p) > TIME_WORKTREE_STALE_S
        except OSError:
            continue
        if stale:
            git(repo, "worktree", "remove", "--force", p, check=False)
            shutil.rmtree(p, ignore_errors=True)
    git(repo, "worktree", "prune", check=False)
    return os.path.join(d, f"{TIME_WORKTREE_PREFIX}{sha[:7]}-{os.getpid()}")


@contextlib.contextmanager
def sha_worktree(repo: str, sha: str):
    """A fresh worktree on `sha`, gone afterwards (the load check's and the pre-queue timing's)."""
    wt = _time_worktree(repo, sha)

    def remove() -> None:
        git(repo, "worktree", "remove", "--force", wt, check=False)
        shutil.rmtree(wt, ignore_errors=True)
        git(repo, "worktree", "prune", check=False)
    if os.path.lexists(wt):
        remove()
    git(repo, "worktree", "add", "--detach", "--quiet", wt, sha)
    try:
        yield wt
    finally:
        remove()


def time_new_modules(repo: str, sha: str, tests: Sequence[str], times: Dict[str, List[float]], *,
                     clock: Callable[[], datetime], runner: Callable[[str, str], int],
                     out: Out) -> Tuple[Dict[str, float], List[str]]:
    """TIMING NEW MODULES (Jack 2026-12-15: "a"): ({module: seconds}, [failures]) for each of
    `tests` no batch has run yet -- each run once, one at a time, on the change's own commit in a
    fresh worktree, by the batch's own runner. Every run's time is kept, as the batch keeps its
    runs'; a failure (or the runner's timeout) is listed."""
    new = [m for m in tests if not times.get(m)]
    secs: Dict[str, float] = {}
    failed: List[str] = []
    if not new:
        return secs, failed
    out(f"timing {len(new)} module(s) no batch has run yet (the plan can only guess them), "
        f"on {sha[:7]}'s own code, one at a time:")
    with sha_worktree(repo, sha) as wt:
        for m in new:
            t1 = clock()
            rc = runner(wt, m)
            secs[m] = round(max(0.0, (clock() - t1).total_seconds()), 1)
            if rc != 0:
                failed.append(f"{m} (exit {rc}{', timed out' if rc == 124 else ''})")
            out(f"  {m}: {secs[m]:.0f} s" + ("" if rc == 0 else f", FAILED (exit {rc})"))
    guess = plan_secs(tests, times)
    timed = plan_secs(tests, plan_times([{"secs": secs}], times))
    out(f"  its own {len(tests)} module(s) plan at ~{timed / 60:.0f} min "
        f"(~{guess / 60:.0f} min on the guess)")
    return secs, failed


def _batch_worktree(repo: str) -> str:
    """A fresh folder for the batch's worktree, under the repo's own .claude/worktrees (where
    every session tests: the tests find the same files beside them). Batch worktrees a killed
    kl_ship left are removed first; the caller holds the batch lock, so none is in use."""
    d = os.path.join(repo, ".claude", "worktrees")
    os.makedirs(d, exist_ok=True)
    for name in os.listdir(d):
        if name.startswith("kl-ship-batch-"):
            git(repo, "worktree", "remove", "--force", os.path.join(d, name), check=False)
            shutil.rmtree(os.path.join(d, name), ignore_errors=True)
    git(repo, "worktree", "prune", check=False)
    return os.path.join(d, f"kl-ship-batch-{os.getpid()}")


def build_batch(repo: str, entries: List[Dict], *, clock: Callable[[], datetime],
                deadline: datetime, test_runner: Callable[[str, str], int], out: Out,
                load_check: Callable[[str, Iterable[str]], str] = run_load_check) -> Dict:
    """Merge `entries` ({"sha", "tests"}) onto live main in order in a temporary worktree and
    test the result. {"sha": the commit to land or None, "base", "included": [entries],
    "held": {sha: why}, "late": out of time, "tested": [modules]}. Live main is not touched.
    A failing module holds the latest-queued change that lists it, and the rest is tested
    again (a module two changes list fails for one of them, mostly the newer). THE LOAD CHECK
    runs once on the merged code; when that does not load, the merges are made again with the
    check after each, and a change that breaks it is held."""
    base = rev(repo, "HEAD")
    held: Dict[str, str] = {}
    res: Dict = {"sha": None, "base": base, "included": [], "held": held, "late": False, "tested": []}
    files = {e["sha"]: change_files(repo, e["sha"])["bot_files"] for e in entries}
    wt = _batch_worktree(repo)

    def loads(es: List[Dict]) -> str:
        return load_check(wt, sorted({f for e in es for f in files[e["sha"]]}))
    check_each = False                  # the merged code did not load: which change breaks it
    git(repo, "worktree", "add", "--detach", "--quiet", wt, base)
    try:
        while True:
            git(wt, "reset", "--hard", "--quiet", base)
            included: List[Dict] = []
            for e in entries:
                if e["sha"] in held:
                    continue
                before = rev(wt, "HEAD")
                if not included and is_ancestor(repo, base, e["sha"]):
                    r = git(wt, "merge", "--ff-only", "--quiet", e["sha"], check=False)
                else:
                    r = git(wt, "merge", "--no-ff", "--no-edit", "--quiet", "-m",
                            f"kl_ship window batch: merge {e['sha'][:7]}", e["sha"], check=False)
                onto = f"live main {base[:7]}" + "".join(f" + {x['sha'][:7]}" for x in included)
                if r.returncode != 0:
                    git(wt, "merge", "--abort", check=False)
                    git(wt, "reset", "--hard", "--quiet", "HEAD", check=False)
                    held[e["sha"]] = (f"its merge onto {onto} conflicts: merge main into the change, "
                                      f"test again, land again")
                    continue
                why = loads(included + [e]) if check_each else ""
                if why:
                    git(wt, "reset", "--hard", "--quiet", before)
                    held[e["sha"]] = (f"the bot's code does not load with it merged onto {onto}: {why}. "
                                      f"Merge main into the change, fix it, test again, land again")
                    out(f"window batch: holding {e['sha'][:7]}: the bot's code does not load with it")
                    continue
                included.append(e)
            res["included"], res["tested"] = included, []
            if not included:
                return res
            sha = rev(wt, "HEAD")
            alone = len(included) == 1 and sha == included[0]["sha"]
            # alone on main it is the commit its own check saw before it queued ("load_checked")
            if not check_each and not (alone and included[0].get("load_checked")):
                why = loads(included)
                if why:
                    out(f"window batch: {sha[:7]} does not load ({why}): merging again, a check each")
                    check_each = True
                    continue
            if alone:
                res["sha"] = sha                    # one change on top of main: its own tested sha
                return res
            mods: List[str] = []
            for e in included:
                for m in e["tests"]:
                    if m not in mods:
                        mods.append(m)
            out(f"window batch: {sha[:7]} = live main {base[:7]} + "
                f"{' + '.join(e['sha'][:7] for e in included)}; testing {len(mods)} module(s)")
            failed: List[str] = []
            for m in mods:
                if clock() >= deadline:
                    res["late"] = True
                    return res
                rc = test_runner(wt, m)
                out(f"  {m}: {'OK' if rc == 0 else f'FAILED (exit {rc})'}")
                if rc != 0:
                    failed.append(m)
            if clock() > deadline:
                res["late"] = True
                return res
            if not failed:
                res["sha"], res["tested"] = sha, mods
                return res
            culprit = next(e for e in reversed(included) if any(m in failed for m in e["tests"]))
            bad = [m for m in culprit["tests"] if m in failed]
            held[culprit["sha"]] = (
                f"{', '.join(bad)} failed on the window's batch (live main {base[:7]} + "
                f"{' + '.join(x['sha'][:7] for x in included)}; log: batch_test_<module>.txt in "
                f"the ship folder): merge main into the change, test again, land again")
            out(f"window batch: holding {culprit['sha'][:7]} and testing the rest again")
    finally:
        git(repo, "worktree", "remove", "--force", wt, check=False)
        shutil.rmtree(wt, ignore_errors=True)
        git(repo, "worktree", "prune", check=False)


def run_window_batch(repo: str, *, clock: Callable[[], datetime], sleep: Callable[[float], None],
                     ship_dir: str, out: Out, test_runner: Callable[[str, str], int], restart_runner,
                     load_check: Callable[[str, Iterable[str]], str] = run_load_check) -> None:
    """The batch for this hour's window, by the process holding the batch lock: every queued
    change whose kl_ship still waits, merged, tested, landed as one at minute 50. Writes each
    change's outcome to the queue for its waiting process."""
    t0 = clock()
    wid = window_id(t0)
    head = rev(repo, "HEAD")
    snap = queue_read(ship_dir)["entries"]
    entries, gone, live_already = [], [], []
    for e in snap:
        if head and is_ancestor(repo, e["sha"], head):
            live_already.append(e["sha"])
        elif wait_lock(ship_dir, e["sha"]).held_elsewhere():
            entries.append(e)
        else:
            gone.append(e["sha"])               # its kl_ship has gone: never land it unwatched

    def stamp() -> str:
        return clock().isoformat(timespec="seconds")

    def note(q: Dict, shas, outcome: Optional[Dict]) -> None:
        q["entries"] = [x for x in q["entries"] if x["sha"] not in set(shas)]
        if outcome is not None:
            for s in shas:
                q["outcomes"][s] = dict(outcome, at=stamp())

    def mark_window(landed: Optional[str] = None, late: bool = False) -> None:
        def f(q: Dict) -> None:
            st = q["windows"].setdefault(wid, {"landed": [], "late": False})
            if landed:
                st["landed"] = list(st.get("landed") or []) + [landed]
            st["late"] = bool(st.get("late")) or late
            st["at"] = stamp()
        queue_update(ship_dir, f, clock())

    if gone or live_already:
        queue_update(ship_dir, lambda q: (note(q, gone, None),
                                          note(q, live_already, {"ok": True, "rc": EXIT_OK,
                                                                 "batch": None,
                                                                 "why": "already on live main"})),
                     clock())
        for s in gone:
            out(f"window batch: {s[:7]} dropped: its kl_ship is no longer waiting")
    if not entries:
        return
    out(f"window batch {wid}: {len(entries)} change(s) queued: "
        f"{', '.join(e['sha'][:7] for e in entries)}")
    # THE BATCH PLAN: oldest first while the tests fit before minute 54; the rest wait
    times = plan_times(entries, test_times(ship_dir))
    budget = (window_end(t0) - clock()).total_seconds()
    take, wait = fit_batch(entries, budget, times)
    if not take and head and is_ancestor(repo, head, entries[0]["sha"]):
        take, wait = [entries[0]], entries[1:]          # alone on main it lands untested
    for e in wait:
        own = plan_secs(e.get("tests") or [], times)
        out(f"window batch: {e['sha'][:7]} waits for the next window: its tests would run past "
            f"minute {WINDOW_LAST_MIN} (planned ~{plan_secs(batch_modules(take + [e]), times) / 60:.0f}"
            f" min with the rest, {budget / 60:.0f} min left)"
            + (f"; on its own they need ~{own / 60:.0f} min, more than any window has: land it with "
               f"--now and a reason" if own > (WINDOW_LAST_MIN + 1 - BATCH_EARLIEST_MIN) * 60 else ""))
    if not take:
        mark_window(late=True)
        return
    if wait:
        entries = take
    out(f"window batch plan: {len(batch_modules(entries))} module(s), ~"
        f"{plan_secs(batch_modules(entries), times) / 60:.0f} min planned, {budget / 60:.0f} min "
        f"left before minute {WINDOW_LAST_MIN}")

    def timed_runner(wt: str, module: str) -> int:
        t1 = clock()
        rc = test_runner(wt, module)
        note_test_time(ship_dir, module, (clock() - t1).total_seconds())
        return rc
    pre: Dict[str, str] = {}
    for e in entries:
        bad = live_tree_problems(repo, change_files(repo, e["sha"]), head)
        if bad:
            pre[e["sha"]] = "; ".join(bad) + ": commit or undo that edit, then land again"
    rest = [e for e in entries if e["sha"] not in pre]
    res = (build_batch(repo, rest, clock=clock, deadline=window_end(t0), test_runner=timed_runner,
                       out=out, load_check=load_check) if rest else
           {"sha": None, "base": head, "included": [], "held": {}, "late": False, "tested": []})
    held = {**pre, **res["held"]}
    if held:
        for s, why in held.items():
            out(f"window batch: {s[:7]} held: {why}")
            write_row({"step": "land", "ok": False, "sha": s, "base": res["base"],
                       "refused": [f"window batch: {why}"], "ts": stamp()}, ship_dir)
        queue_update(ship_dir, lambda q: [note(q, [s], {"ok": False, "rc": EXIT_REFUSED, "batch": None,
                                                        "why": why}) for s, why in held.items()],
                     clock())
    if res["late"]:
        out(f"window batch: out of time before minute {WINDOW_LAST_MIN}: "
            f"{len(res['included'])} change(s) wait for the next window")
        mark_window(late=True)
        return
    if not res["sha"]:
        mark_window()
        return
    while not in_window(clock()) and clock() <= window_end(t0):
        rem = (next_window_start(clock()) - clock()).total_seconds()
        sleep(max(1.0, min(30.0, rem)))
    if not in_window(clock()) or window_id(clock()) != wid:
        out("window batch: past the window before it could land: the next window builds again")
        mark_window(late=True)
        return
    shas = [e["sha"] for e in res["included"]]
    # deletions were each change's own, checked when it queued
    p = plan_landing(repo, res["sha"], allow_delete=True)
    if p["problems"]:
        for m in p["problems"]:
            out(f"window batch REFUSED: {m}")
        if any("does not contain" in m for m in p["problems"]):
            mark_window(late=True)              # main moved past the lock (an old kl_ship): next window
            return
        why = "window batch refused: " + "; ".join(p["problems"])
        queue_update(ship_dir, lambda q: note(q, shas, {"ok": False, "rc": EXIT_REFUSED, "batch": None,
                                                        "why": why}), clock())
        mark_window()
        return
    print_plan(p, out)
    restart = all(e.get("restart", True) for e in res["included"])
    rc = _fast_forward(repo, p, waited=(clock() - t0).total_seconds(), now=False, reason="",
                       restart=restart, restart_runner=restart_runner, clock=clock, ship_dir=ship_dir,
                       out=out, extra={"batch_of": shas, "held": held, "tested": res["tested"]})
    for s in shas:
        if s != p["sha"]:
            write_row({"step": "land", "ok": rc == EXIT_OK, "sha": s, "base": p["base"],
                       "in_batch": p["sha"], "restart": p["restart"],
                       "ts": p.get("landed_at") or stamp()}, ship_dir)
    why = (f"landed in the window's batch {p['sha'][:7]} with "
           f"{', '.join(x[:7] for x in shas)}" if len(shas) > 1 else f"landed as {p['sha'][:7]}")
    queue_update(ship_dir, lambda q: note(q, shas, {"ok": rc == EXIT_OK, "rc": rc, "batch": p["sha"],
                                                    "restart": p["restart"], "why": why}), clock())
    mark_window(landed=p["sha"] if rc in (EXIT_OK, EXIT_FAILED) else None)


def _land_queued(repo: str, p: Dict, ch: Dict, tests: List[str], *, clock, sleep, ship_dir: str,
                 out: Out, test_runner, restart: bool, restart_runner, refused, time_runner=None,
                 load_check: Callable[[str, Iterable[str]], str] = run_load_check) -> int:
    """A bot change with --tests: queue it for the window's batch and wait for its outcome,
    building the batch itself when it is the first waiting process to take the batch lock."""
    full = p["sha"]
    bad = tests_problems(repo, full, tests)
    if bad:
        return refused(bad)
    wl = wait_lock(ship_dir, full)
    if not wl.acquire(0):
        return refused([f"{full[:7]} is already waiting for the window in another kl_ship"])
    t0 = clock()
    ws = wave_skill_line(wave_skill_check(repo, ch["base"], full,
                                          ch["added"] + ch["modified"] + ch["deleted"]))
    try:
        bad = load_problem(repo, full, ch["bot_files"], load_check, out)
        if bad:
            return refused(bad, (clock() - t0).total_seconds())
        # TIMING NEW MODULES (Jack 2026-12-15: "a"): the modules no batch has run, on its own code
        secs: Dict[str, float] = {}
        if time_runner is not None:
            secs, failed = time_new_modules(repo, full, tests, test_times(ship_dir), clock=clock,
                                            runner=time_runner, out=out)
            if failed:
                return refused([f"{', '.join(failed)} failed on {full[:7]}'s own code before it "
                                f"queued (log: batch_test_<module>.txt in the ship folder): fix it, "
                                f"test again, land again"], (clock() - t0).total_seconds())
        t_q = clock()

        def put(q: Dict) -> None:
            q["entries"] = [x for x in q["entries"] if x["sha"] != full]
            e = {"sha": full, "tests": tests, "restart": restart, "load_checked": True,
                 "at": t_q.isoformat(timespec="seconds")}
            if secs:
                e["secs"] = secs
            q["entries"].append(e)
            q["outcomes"].pop(full, None)
        queue_update(ship_dir, put, t_q)
        q0 = queue_read(ship_dir)
        out(f"queued for the landing window's batch with {len(tests)} test module(s): "
            f"{' '.join(tests)}; the batch is built from ET minute "
            f"{batch_start_min(q0['entries'], test_times(ship_dir))} (as early as the queue's tests "
            f"need, from {BATCH_EARLIEST_MIN} to {BATCH_START_MIN}) and lands at {WINDOW_FIRST_MIN}")
        seen, ran = set(), set()        # windows waited through; batches this process ran
        while True:
            q = queue_read(ship_dir)
            oc = q["outcomes"].get(full)
            if oc:
                waited = round((clock() - t0).total_seconds())
                if oc.get("ok"):
                    out(f"{oc.get('why')}; waited {waited / 60:.0f} min")
                    tip = oc.get("batch") or full
                    out(f"next: python kl_ship.py push {tip[:7]}"
                        + (f", then python kl_ship.py watch {full[:7]}"
                           if oc.get("restart", "none") != "none" else ""))
                    if ws and not ran:          # a batch this process ran printed its range's line
                        out(ws)
                    return EXIT_OK
                out(f"{'REFUSED' if oc.get('rc') == EXIT_REFUSED else 'PROBLEM'}: {oc.get('why')}")
                return int(oc.get("rc") or EXIT_REFUSED)
            head = rev(repo, "HEAD")
            if head and is_ancestor(repo, full, head):
                out(f"{full[:7]} is on live main ({head[:7]}): landed outside the queue")
                return EXIT_OK
            t = clock()
            start_min = batch_start_min(q["entries"], test_times(ship_dir))
            if in_batch_phase(t, start_min):
                wid = window_id(t)
                seen.add(wid)
                if len(seen) > BATCH_MAX_WINDOWS:
                    return refused([f"not landed in {BATCH_MAX_WINDOWS} windows: read the ship log and "
                                    f"`python kl_ship.py queue`"], (clock() - t0).total_seconds())
                st = q["windows"].get(wid) or {}
                if not st.get("late") and wid not in ran:
                    bl = FileLock(os.path.join(ship_dir, BATCH_LOCK))
                    if bl.acquire(0):
                        ran.add(wid)
                        if st.get("landed"):
                            out(f"this hour's batch landed before {full[:7]} joined it: a batch of its "
                                f"own now, if the window has the time (else next hour)")
                        try:
                            run_window_batch(repo, clock=clock, sleep=sleep, ship_dir=ship_dir, out=out,
                                             test_runner=test_runner, restart_runner=restart_runner,
                                             load_check=load_check)
                        finally:
                            bl.release()
                        continue
            t = clock()
            rem = (next_batch_start(t, start_min) - t).total_seconds()
            # past the earliest start the queue can grow and move the start earlier: look each minute
            cap = 60.0 if BATCH_EARLIEST_MIN <= t.astimezone(timezone.utc).minute <= WINDOW_LAST_MIN \
                else 300.0
            sleep(BATCH_POLL_S if rem <= 0 else max(1.0, min(cap, rem)))
    finally:
        try:
            queue_update(ship_dir, lambda q: q.__setitem__(
                "entries", [x for x in q["entries"] if x["sha"] != full]), clock())
        finally:
            wl.release()
            try:
                os.remove(wl.path)
            except OSError:
                pass


def hold_landing_lock(ship_dir: str, clock, sleep, out: Out) -> Optional[FileLock]:
    """The batch lock, for one landing outside the batch: waits while a window batch holds it
    (main must not move under a batch), up to BATCH_LOCK_WAIT_S; None when it never came free."""
    bl = FileLock(os.path.join(ship_dir, BATCH_LOCK))
    t0 = clock()
    said = False
    while not bl.acquire(0):
        if not said:
            out("waiting: the landing window's batch is being built and landed")
            said = True
        if (clock() - t0).total_seconds() >= BATCH_LOCK_WAIT_S:
            return None
        sleep(10.0)
    return bl


def show_queue(ship_dir: str, out: Out = print) -> int:
    q = queue_read(ship_dir)
    out(f"queued for the window's batch: {len(q['entries'])}")
    if q["entries"]:
        times = plan_times(q["entries"], test_times(ship_dir))
        mods = batch_modules(q["entries"])
        out(f"  plan: {len(mods)} module(s), ~{plan_secs(mods, times) / 60:.0f} min "
            f"(each module's longest recent batch run, else its change's own run before it "
            f"queued, x{BATCH_MARGIN}); the batch starts at ET minute "
            f"{batch_start_min(q['entries'], times)}")
    for e in q["entries"]:
        alive = wait_lock(ship_dir, e["sha"]).held_elsewhere()
        out(f"  {e['sha'][:7]} since {e.get('at')}: {' '.join(e.get('tests') or [])}"
            + ("" if alive else "  (its kl_ship has gone: the batch drops it)"))
    for wid, st in sorted(q["windows"].items())[-6:]:
        out(f"  window {wid}: "
            + (f"landed {', '.join(s[:7] for s in st['landed'])}" if st.get("landed") else "nothing landed")
            + (", out of time" if st.get("late") else ""))
    for s, oc in sorted(q["outcomes"].items(), key=lambda kv: kv[1].get("at") or "")[-10:]:
        out(f"  {s[:7]} {oc.get('at')}: {'OK' if oc.get('ok') else 'held'} -- {oc.get('why')}")
    return EXIT_OK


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


# the bot's own line when code on disk fails its load check and it stays on the code it runs
# (incentive_mm.py, STAY_ON_BAD_CODE)
STAYED_MARK = "NEW CODE DOES NOT LOAD"
LOG_TAIL_BYTES = 4_000_000


def stayed_on_old_code(status_dir: str, since: datetime, until: datetime) -> str:
    """The bot's last line at/after `since` saying it did not take the code on disk, or ""."""
    found = ""
    day = since.astimezone(timezone.utc).date()
    while day <= until.astimezone(timezone.utc).date():
        try:
            with open(os.path.join(status_dir, f"incentive-mm-{day.isoformat()}.log"), "rb") as f:
                f.seek(max(0, os.fstat(f.fileno()).st_size - LOG_TAIL_BYTES))
                for raw in f:
                    line = raw.decode("utf-8", errors="replace").strip()
                    m = _BOT_TS_RE.match(line) if STAYED_MARK in line else None
                    if m and datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(
                            tzinfo=timezone.utc) >= since:
                        found = line
        except OSError:
            pass
        day += timedelta(days=1)
    return found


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


def _read_status(status_dir: str) -> Tuple[Dict, Optional[datetime]]:
    """The bot's status file and its updated_at; ({}, None) when it can't be read."""
    try:
        with open(os.path.join(status_dir, "status_incentive_mm.json"), encoding="utf-8") as f:
            status = json.load(f)
    except (OSError, ValueError):
        return {}, None
    if not isinstance(status, dict):
        return {}, None
    return status, _parse_ts(status.get("updated_at"))


class _RunOrders:
    """Counts one run's rows in the orders sink (orders_<utc day>.jsonl) as they are
    written: only the bytes added since the last look are read, never the whole file."""

    def __init__(self, status_dir: str, run_id: str):
        self.dir = status_dir
        self.key = f'"run_id": "{run_id}"'.encode()
        self.offsets: Dict[str, int] = {}
        self.n = 0

    def _path(self, day) -> str:
        return os.path.join(self.dir, f"orders_{day.isoformat()}.jsonl")

    def start(self, now: datetime) -> None:
        """From here on: what each file already holds is not counted."""
        for day in {now.date(), (now - timedelta(minutes=5)).date()}:
            try:
                self.offsets[self._path(day)] = os.path.getsize(self._path(day))
            except OSError:
                self.offsets[self._path(day)] = 0

    def poll(self, now: datetime) -> int:
        for day in {now.date(), (now - timedelta(minutes=5)).date()}:
            p = self._path(day)
            off = self.offsets.get(p, 0)
            try:
                with open(p, "rb") as f:
                    f.seek(off)
                    data = f.read()
            except OSError:
                continue
            cut = data.rfind(b"\n") + 1     # a half-written last row waits for the next look
            self.n += data[:cut].count(self.key)
            self.offsets[p] = off + cut
        return self.n


def await_first_status(status_dir: str, run_id: str, start: datetime, *,
                       first_status_min: float = FIRST_STATUS_MIN,
                       clock: Callable[[], datetime] = now_utc,
                       sleep: Callable[[float], None] = time.sleep,
                       out: Out = print) -> Dict:
    """Wait for the new run's first status write, up to first_status_min from its start.
    The status is written at a cycle's end, and the first cycle re-prices the whole book
    handed over. Returns {"seen": updated_at or None, "orders": rows the run wrote while
    waited for, "waited_s": seconds waited}."""
    _, upd = _read_status(status_dir)
    if upd and upd >= start:
        return {"seen": upd, "orders": None, "waited_s": 0.0}
    deadline = start + timedelta(minutes=first_status_min)
    t0 = clock()
    orders = _RunOrders(status_dir, run_id)
    orders.start(t0)
    out(f"the bot has not written its status since the restart: its first cycle re-prices the "
        f"book it was handed; waiting up to {first_status_min:g} min from its start "
        f"({deadline:%H:%M:%S}Z), counting the orders run {run_id} places meanwhile")
    said = t0
    while clock() < deadline:
        sleep(max(1.0, min(FIRST_STATUS_POLL_S, (deadline - clock()).total_seconds())))
        n = orders.poll(clock())
        _, upd = _read_status(status_dir)
        if upd and upd >= start:
            out(f"first status since the restart at {upd:%H:%M:%S}Z, "
                f"{(upd - start).total_seconds() / 60:.1f} min after the start "
                f"(run {run_id} placed {n} order(s) while waited for)")
            return {"seen": upd, "orders": n, "waited_s": (clock() - t0).total_seconds()}
        if (clock() - said).total_seconds() >= FIRST_STATUS_SAY_S:
            said = clock()
            out(f"  still in its first cycle at {(clock() - start).total_seconds() / 60:.1f} min: "
                f"run {run_id} placed {n} order(s) since {t0:%H:%M:%S}Z")
    return {"seen": None, "orders": orders.poll(clock()),
            "waited_s": (clock() - t0).total_seconds()}


def watch(repo: str, sha: str, *, since: Optional[datetime] = None, minutes: float = 30.0,
          settle_s: float = 240.0, expect_restart: Optional[bool] = None,
          first_status_min: float = FIRST_STATUS_MIN,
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
        expect_restart = (land_row or {}).get("restart", "self") not in ("none", "load")
    deadline = clock() + timedelta(minutes=minutes)
    rec = None
    if expect_restart:
        out(f"waiting for the bot to start on {full[:7]} (since {since:%H:%M:%S}Z, up to {minutes:g} min)")
        while True:
            rec = find_restart(repo, sd, full, since, until=clock())
            stayed = "" if rec else stayed_on_old_code(sd, since, clock())
            if rec or stayed or clock() >= deadline:
                break
            sleep(20.0)
        if stayed:
            out(f"PROBLEM: the bot did not take {full[:7]}: it keeps quoting on the code it ran "
                f"before: {stayed[:600]}")
            write_row({"step": "watch", "ok": False, "sha": full, "stayed": stayed[:600]}, ship_dir)
            return EXIT_FAILED
        if not rec:
            out(f"TIMEOUT: no bot start on {full[:7]} or later since {since:%Y-%m-%d %H:%M}Z")
            write_row({"step": "watch", "ok": False, "sha": full, "timeout": True}, ship_dir)
            return EXIT_TIMEOUT
        out(f"the bot started on {rec['git_sha']} at {rec['ts']:%H:%M:%S}Z (run {rec['run_id']}, "
            f"config {rec['config_hash']})")
    start = rec["ts"] if rec else since
    while clock() < start + timedelta(seconds=settle_s):
        sleep(max(1.0, min(30.0, (start + timedelta(seconds=settle_s) - clock()).total_seconds())))
    first = None
    if rec:     # THE FIRST CYCLE: its status comes at the cycle's end
        first = await_first_status(sd, rec["run_id"], rec["ts"], first_status_min=first_status_min,
                                   clock=clock, sleep=sleep, out=out)
    hard, warns, before = bot_log_since(sd, start, prelude=rec is not None, until=clock())
    problems = [f"{len(v)} {k} line(s), first: {v[0]}" for k, v in hard.items() if v]
    status, upd = _read_status(sd)
    if not status:
        problems.append("the bot's status file can't be read")
    if status and upd and rec and upd < rec["ts"]:
        n = (first or {}).get("orders")
        problems.append(
            f"the bot has not written its status since the restart, "
            f"{(clock() - rec['ts']).total_seconds() / 60:.1f} min ago (a first cycle gets "
            f"{first_status_min:g} min); "
            + (f"its run placed {n} order(s) while waited for: stuck in its first cycle?"
               if n else "its run placed no orders while waited for: dead or stuck?"))
    elif status and (not upd or upd < clock() - timedelta(minutes=5)):
        problems.append(f"the bot's status file is stale (updated {status.get('updated_at')})")
    new_kinds = sorted(k for k in warns if k not in before)
    row = {"step": "watch", "ok": not problems, "sha": full,
           "run_id": rec["run_id"] if rec else None, "started": start.isoformat(timespec="seconds"),
           "problems": problems, "new_warning_kinds": new_kinds[:20],
           "cycles_today": status.get("cycles_today"), "errors_today": status.get("errors_today")}
    if first and first.get("waited_s"):     # how long first cycles take, kept for the next bound
        seen = first.get("seen")
        row["first_status_s"] = round((seen - rec["ts"]).total_seconds()) if seen else None
        row["first_cycle_orders"] = first.get("orders")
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
    la.add_argument("--no-load-check", action="store_true",
                    help="with --now: land without checking that the bot's code loads")
    la.add_argument("--no-restart", action="store_true")
    la.add_argument("--tests", metavar="MODULES",
                    help="a bot change's test modules (space or comma separated): it joins the "
                         "window's batch, merged with the hour's other changes and tested together")
    sub.add_parser("queue")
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
    w.add_argument("--first-status-min", type=float, default=FIRST_STATUS_MIN,
                   help="minutes from the new run's start its first status may take")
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
                        allow_delete=a.allow_delete, restart=not a.no_restart, ship_dir=ship_dir,
                        tests=a.tests, load_check=None if a.no_load_check else run_load_check)
        if a.cmd == "queue":
            return show_queue(ship_dir)
        if a.cmd == "scan":
            return scan(repo, a.sha, a.allow, fetch=not a.no_fetch)
        if a.cmd == "push":
            return push(repo, a.sha, allow=a.allow, ship_dir=ship_dir)
        if a.cmd == "watch":
            return watch(repo, a.sha, minutes=a.minutes, settle_s=a.settle,
                         expect_restart=False if a.no_restart_expected else None,
                         first_status_min=a.first_status_min,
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
