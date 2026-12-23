"""imm_restart_guard.py -- a launcher restart that puts the old bot back by itself.

WHY (Jack 2026-12-22: "quoting time is really important ... for things like this that stop the
real bot, always have a backup option if the plan doesnt work as planned and im asleep / not
responding for 30min+ e.g. return to the old bot code"). restart_imm.ps1 -Task stops the bot and
starts it on the new launcher; when that went wrong the way back was a command for Jack to run.

WHAT IT DOES. Runs restart_imm.ps1 -Task, then watches until the bot QUOTES: a status written after
the restart with at least QUOTING_SHARE of the quotes it had before. A task that reads Running is
not enough.
  nothing of the bot's chain up   -> starts the task; if it will not run, starts the launcher
                                     itself (the task's own command, from this session)
  up, but not quoting in time     -> puts back the code that was running before (or the --restore
                                     files as they were at --good), restarts and watches again
THE CODE THAT WAS RUNNING is read, not told: main's own history says which commit was live when the
running launcher started and when the running python did; every bot file that differs from it today
goes back. kl_ship runs a launcher landing's restart through this file.
Every start first reads, twice, that no process of the bot's chain is up: never two bots. A process
read that fails is never taken as "nothing up".

TIME LIMITS. MEASURED (ship log, the 4 restarts that recorded it): first status 4.3-7.2 min after
the start. LIMIT_MIN is 12; while the new run is still placing orders it gets HARD_LIMIT_MIN.

The restart the bot makes by itself, when only its python code changes, is imm_code_watch.py's.

NOT COVERED: a box that is off, Kalshi down, a HALT file. The watchdog (every 15 min) still starts
a Ready task with no bot up if this process dies.

USE    python imm_restart_guard.py check [--good <sha>]        reads everything, restarts nothing
       python imm_restart_guard.py run   [--good <sha>] [--at HH:MM]
Exit: 0 quoting on the new code; 3 refused before anything was touched; 4 quoting, on the OLD code;
5 the launcher could not be stopped from this shell, the bot trades on; 6 NOT quoting. Files put back
are left as uncommitted changes: commit the revert (kl_ship refuses to land over them until then).
Log: run-logs/incentive-mm/restart-guard.log
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import psutil

import kl_ship

REPO = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.path.join(REPO, "run-logs", "incentive-mm")
TASK = "KL incentive_mm"
RESTORE = ("run_incentive_mm.ps1",)
QUOTING_SHARE = 0.5
LIMIT_MIN = 12.0
HARD_LIMIT_MIN = 18.0
POLL_S = 20.0
RESTART_MAX_S = 25 * 60       # restart_imm's own bounds add up to about 13 min
NEEDS_ELEVATION = 5           # restart_imm.ps1 $ExitNeedsElevation: nothing was touched
MAX_STARTS = 3
OK, REFUSED, OLD, DOWN = 0, 3, 4, 6


class Ops:
    """Everything that touches the box. The tests replace it."""

    def __init__(self, repo=REPO, status_dir=STATUS_DIR, task=TASK):
        self.repo, self.status_dir, self.task = repo, status_dir, task

    def now(self):
        return time.time()

    def sleep(self, s):
        time.sleep(s)

    def say(self, line):
        line = f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%SZ} {line}"
        print(line, flush=True)
        with open(os.path.join(self.status_dir, "restart-guard.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def _ps(self, code, timeout=120):
        lib = os.path.join(self.repo, "restart_imm.ps1")
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                            f". '{lib}' -LibraryOnly -TaskName '{self.task}'; {code}"],
                           capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return p.stdout

    def chain(self):
        """The bot's processes as [(rank, pid)]: 0 launcher, 3 python. None = could not be read."""
        try:
            out = self._ps("$c = @(Get-ImmChain); if ($script:ProcReadFailed) { 'FAILED' } else { "
                           "$c | ForEach-Object { \"P $($_.Rank) $($_.ProcessId)\" }; 'END' }")
        except (OSError, subprocess.SubprocessError):
            return None
        if "END" not in out.split():
            return None
        return [(int(r), int(p)) for r, p in re.findall(r"^P (\d+) (\d+)\s*$", out, re.M)]

    def status(self):
        """{"at": epoch, "quotes": n} of the bot's last status, or None."""
        try:
            with open(os.path.join(self.status_dir, "status_incentive_mm.json"), encoding="utf-8") as f:
                d = json.load(f)
            at = datetime.fromisoformat(d["updated_at"].replace("Z", "+00:00")).timestamp()
            return {"at": at, "quotes": int(re.search(r"\((\d+) quotes\)", d["markets_line"]).group(1))}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def order_bytes(self):
        """Size of the orders sink around now: it grows while the bot places orders."""
        n, day = 0, datetime.now(timezone.utc).date()
        for d in (day, day - timedelta(days=1)):
            try:
                n += os.path.getsize(os.path.join(self.status_dir, f"orders_{d}.jsonl"))
            except OSError:
                pass
        return n

    def restart(self, handoff=True, now=False):
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               os.path.join(self.repo, "restart_imm.ps1"), "-Task"]
        cmd += ([] if handoff else ["-NoHandoff"]) + (["-Now"] if now else [])
        try:
            return subprocess.run(cmd, stdin=subprocess.DEVNULL, timeout=RESTART_MAX_S).returncode
        except subprocess.TimeoutExpired:
            return -1

    def task_state(self):
        try:
            m = re.search(r"^STATE=(.*)$", self._ps("'STATE=' + (Get-ScheduledTask -TaskName $TaskName).State"), re.M)
        except (OSError, subprocess.SubprocessError):
            m = None
        return m.group(1).strip() if m else ""

    def task_running(self):
        """The task reads Running: its launcher is up, whether or not this shell can read it yet."""
        return self.task_state() == "Running"

    def task_paused(self):
        """Somebody Disabled the task: the bot is off on purpose."""
        return self.task_state() == "Disabled"

    def start_task(self):
        """'' once the task reads Running, else why not."""
        try:
            out = self._ps("'WHY=' + (Start-TaskChecked)")
        except (OSError, subprocess.SubprocessError) as e:
            return str(e)
        m = re.search(r"^WHY=(.*)$", out, re.M)
        return m.group(1).strip() if m else "no answer from the start"

    def start_direct(self):
        """The task's own command, started from this session and left running."""
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(["wscript.exe", "//B", os.path.join(self.repo, "run_incentive_mm_hidden.vbs")],
                         cwd=self.repo, creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def old_file(self, sha, path):
        """The bytes `path` had in this working tree at `sha` (line endings included)."""
        p = subprocess.run(["git", "-C", self.repo, "cat-file", "--filters", f"{sha}:{path}"],
                           capture_output=True, timeout=60)
        if p.returncode or not p.stdout:
            raise ValueError(f"{path} at {sha}: {p.stderr.decode(errors='replace').strip() or 'empty'}")
        return p.stdout

    def _git(self, *args):
        p = subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True, timeout=60)
        if p.returncode or p.stderr.strip():        # "log only goes back to ..." is a warning, exit 0
            raise ValueError(f"git {' '.join(args)}: {p.stderr.strip() or p.returncode}")
        return p.stdout.strip()

    def running_code(self):
        """{path: sha} of each bot file whose running version is not the one on main now."""
        pid = {r: p for r, p in self.chain() or []}
        live = kl_ship.live_bot(self.repo)
        if not {0, 3} <= set(pid) or not live or live["pid"] != pid[3]:
            raise ValueError("the running code could not be read")
        sha = {}
        for rank in (0, 3):
            t = datetime.fromtimestamp(psutil.Process(pid[rank]).create_time())
            sha[rank] = self._git("rev-parse", f"main@{{{t:%Y-%m-%d %H:%M:%S}}}")
        files = [(f, sha[0]) for f in kl_ship.LAUNCHER_FILES]
        files += [(f, sha[3]) for f in [kl_ship.BOT_SOURCE, *live["modules"]]]
        changed = {s: self._git("diff", "--name-only", s, "main").splitlines() for s in set(sha.values())}
        return {f: s for f, s in files if f in changed[s]}

    def parses(self, path):
        """'' when PowerShell can parse the file, else its first error."""
        out = self._ps(f"$e = $null; [void][Management.Automation.Language.Parser]::ParseFile('{path}', "
                       "[ref]$null, [ref]$e); 'PARSE=' + $(if ($e.Count) { $e[0].Message } else { 'ok' })")
        m = re.search(r"^PARSE=(.*)$", out, re.M)
        why = m.group(1).strip() if m else "no answer"
        return "" if why == "ok" else why

    def write(self, path, data):
        full = os.path.join(self.repo, path)
        with open(full + ".guard-tmp", "wb") as f:
            f.write(data)
        os.replace(full + ".guard-tmp", full)

    def landing_lock(self):
        """kl_ship's landing lock, held from now on, or None while a landing has it."""
        lk = kl_ship.FileLock(os.path.join(self.repo, "run-logs", "ship", kl_ship.BATCH_LOCK))
        return lk if lk.acquire(0) else None

    def unsettled(self):
        """Why a restart now would hit a bot in the middle of its own; '' when it is settled."""
        if os.path.exists(os.path.join(self.status_dir, "restart_in_progress.json")):
            return "another restart holds the task"
        pid = {r: p for r, p in self.chain() or []}
        s = self.status()
        try:
            if {0, 3} <= set(pid) and s and s["at"] > psutil.Process(pid[3]).create_time():
                return ""
        except psutil.Error:
            pass
        return "the bot has not finished its first cycle"


def guard_lock(status_dir, wait_s=5):
    """Held by whichever of this guard and imm_code_watch.py is at work, so that the two never
    restart the bot against each other; None while the other has it."""
    lk = kl_ship.FileLock(os.path.join(status_dir, "restart-guard.lock"))
    return lk if lk.acquire(wait_s) else None


def ranks(chain):
    return {r for r, _ in chain or []}


def ensure_up(ops, starts):
    """Starts the bot when nothing of its chain is up, seen twice. Returns the starts made so far.
    A task that reads Running is up: for its first half minute the launcher cannot be read from a
    normal shell (2026-12-22 22:51 ET: a second start was asked for; Windows refused it).
    A Disabled task is a pause, never started here."""
    if starts >= MAX_STARTS or ops.chain() != []:
        return starts
    ops.sleep(5)
    if ops.chain() != [] or ops.task_running() or ops.task_paused():
        return starts
    ops.say("nothing of the bot is up: starting the task")
    why = ops.start_task()
    if why:
        ops.say(f"the task did not start ({why})")
        ops.sleep(60)
        if ops.chain() == [] and not ops.task_running():
            ops.say("starting the launcher directly, without the task")
            ops.start_direct()
            ops.sleep(20)
    return starts + 1


def wait_quoting(ops, since, need):
    """True once a status written after `since` shows `need` quotes; brings a dead chain back up."""
    t0 = last_grow = ops.now()
    size, starts = ops.order_bytes(), 0
    while True:
        s = ops.status()
        if s and s["at"] > since and s["quotes"] >= need:
            ops.say(f"QUOTING: {s['quotes']} quotes (needed {need}), "
                    f"{(s['at'] - since) / 60:.1f} min after the restart script ended")
            return True
        before = starts
        starts = ensure_up(ops, starts)
        t = ops.now()
        if starts > before:
            t0 = t                              # a fresh start gets the whole limit
        n = ops.order_bytes()
        if n > size:
            size, last_grow = n, t
        up = (t - t0) / 60
        if up >= HARD_LIMIT_MIN or (up >= LIMIT_MIN and t - last_grow > 120):
            ops.say(f"NOT quoting {up:.0f} min on (last status: {s})")
            return False
        ops.sleep(POLL_S)


def preflight(ops, back):
    """(problems, quotes now, {path: old bytes}); writes nothing but a scratch copy to parse.
    `back` is {path: sha}, or None for the code that is running now."""
    bad, old = [], {}
    if back is None:
        try:
            back = ops.running_code()
            if not back:
                bad.append("the running code is already what is on main: no restart is needed")
        except (ValueError, OSError, psutil.Error, subprocess.SubprocessError) as e:
            bad, back = [f"no way back: {e}"], {}
    chain = ops.chain()
    if chain is None or not {0, 3} <= ranks(chain):
        bad.append(f"the bot's launcher and python are not both readable and up: {chain}")
    s = ops.status()
    if not s or ops.now() - s["at"] > 600 or s["quotes"] <= 0:
        bad.append(f"the bot is not quoting now, so there is nothing to compare with: {s}")
    for path, sha in back.items():
        try:
            old[path] = ops.old_file(sha, path)
        except (ValueError, OSError, subprocess.SubprocessError) as e:
            bad.append(f"no way back: {e}")
            continue
        copy = os.path.join(ops.status_dir, "guard_old_" + os.path.basename(path))
        with open(copy, "wb") as f:
            f.write(old[path])
        for p in (copy, os.path.join(ops.repo, path)):
            why = ops.parses(p) if p.endswith(".ps1") else ""
            if why:
                bad.append(f"{p} does not parse: {why}")
    return bad, (s or {}).get("quotes", 0), old


def run(ops, back=None):
    bad, quotes, old = preflight(ops, back)
    if bad:
        for b in bad:
            ops.say(f"REFUSED, nothing touched: {b}")
        return REFUSED
    need = max(1, int(quotes * QUOTING_SHARE))
    before = {p for r, p in ops.chain() or [] if r == 0}
    files = ", ".join(old)
    ops.say(f"restarting: {quotes} quotes now, {need} needed after; way back = {files}")
    rc = ops.restart()
    ops.say(f"restart_imm.ps1 ended with {rc}")
    since = ops.now()
    if wait_quoting(ops, since, need):
        if rc == NEEDS_ELEVATION or before & {p for r, p in ops.chain() or [] if r == 0}:
            ops.say("the bot trades on under its OLD launcher: the launcher change is not live")
            return NEEDS_ELEVATION
        return OK
    ops.say(f"GOING BACK: {files}")
    for path, data in old.items():
        ops.write(path, data)
    # a bot that never finished a cycle has no book to hand over: do not wait 10 minutes for it
    s = ops.status()
    rc = ops.restart(handoff=bool(s and s["at"] > since), now=True)
    ops.say(f"restart_imm.ps1 ended with {rc}")
    if wait_quoting(ops, ops.now(), need):
        ops.say(f"quoting on the OLD code. Put back on disk, not committed: {files}")
        return OLD
    ops.say("! STILL NOT QUOTING on the old code")
    return DOWN


def wait_until(ops, at, give_up_min=14):
    """Sleeps to HH:MM local time, then until no landing is under way and the bot is settled.
    ('' or why it gave up, the landing lock). The lock is held to the end, so nothing lands while
    the bot restarts; a change queued for the NEXT window does not hold it (2026-12-22 21:50 ET:
    the queue's length was read as a landing under way, and the restart was given up)."""
    h, m = map(int, at.split(":"))
    t = datetime.fromtimestamp(ops.now())
    target = t.replace(hour=h, minute=m, second=0, microsecond=0)
    if target > t:
        ops.sleep((target - t).total_seconds())
    end, lock = max(target.timestamp(), ops.now()) + give_up_min * 60, None
    while True:
        lock = lock or ops.landing_lock()
        why = ops.unsettled() if lock else "a landing is under way"
        if not why:
            return "", lock
        if ops.now() >= end:
            return why, lock
        ops.sleep(5)


def main(argv=None, ops=None):
    ap = argparse.ArgumentParser(description="a launcher restart that puts the old bot back by itself")
    ap.add_argument("what", choices=("check", "run"))
    ap.add_argument("--good", help="go back to this commit (default: the code that is running now)")
    ap.add_argument("--restore", nargs="+", default=list(RESTORE), help="the files, with --good")
    ap.add_argument("--at", help="HH:MM local time to restart at")
    a = ap.parse_args(argv)
    ops = ops or Ops()
    back = {f: a.good for f in a.restore} if a.good else None
    if a.what == "check":
        bad, quotes, old = preflight(ops, back)
        print(f"quotes now: {quotes}; way back: {({k: len(v) for k, v in old.items()})} bytes; "
              f"chain: {ops.chain()}; the bot: {ops.unsettled() or 'settled'}")
        print("\n".join(f"PROBLEM: {b}" for b in bad) or "ready")
        return REFUSED if bad else OK
    if a.at:
        why, lock = wait_until(ops, a.at)     # noqa: F841 -- the lock lives as long as this name
        if why:
            ops.say(f"REFUSED, nothing touched: {why}")
            return REFUSED
    mine = guard_lock(ops.status_dir, 60)     # one look of the watch's is over by then
    if not mine:
        ops.say("REFUSED, nothing touched: imm_code_watch.py is putting old code back")
        return REFUSED
    try:
        rc = run(ops, back)
    finally:
        mine.release()
    ops.say(f"guard ended with {rc}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
