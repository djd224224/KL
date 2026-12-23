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
  up, but not quoting in time     -> puts the --restore files back as they were at --good (the
                                     last commit that quoted), restarts again, watches again
Every start first reads, twice, that no process of the bot's chain is up: never two bots. A process
read that fails is never taken as "nothing up".

TIME LIMITS. MEASURED (ship log, the 4 restarts that recorded it): first status 4.3-7.2 min after
the start. LIMIT_MIN is 12; while the new run is still placing orders it gets HARD_LIMIT_MIN.

NOT COVERED: a box that is off, Kalshi down, a HALT file. The watchdog (every 15 min) still starts
a Ready task with no bot up if this process dies.

USE    python imm_restart_guard.py check --good <sha>          reads everything, restarts nothing
       python imm_restart_guard.py run   --good <sha> [--at HH:MM]
Exit: 0 quoting on the new launcher; 3 refused before anything was touched; 4 quoting, on the OLD
launcher; 1 NOT quoting. Files put back are left as uncommitted changes: commit the revert, or the
next restart takes the new launcher again.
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
OK, REFUSED, OLD, DOWN = 0, 3, 4, 1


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

    def busy(self):
        """Why now is not the time: another restart or landing under way. '' when clear."""
        if os.path.exists(os.path.join(self.status_dir, "restart_in_progress.json")):
            return "another restart holds the task"
        p = subprocess.run([sys.executable, os.path.join(self.repo, "kl_ship.py"), "queue"],
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        m = re.search(r"queued for the window's batch: (\d+)", p.stdout)
        if not m:
            return "the ship queue could not be read"
        return "" if m.group(1) == "0" else f"{m.group(1)} change(s) queued to land"


def ranks(chain):
    return {r for r, _ in chain or []}


def ensure_up(ops, starts):
    """Starts the bot when nothing of its chain is up, seen twice. Returns the starts made so far."""
    if starts >= MAX_STARTS or ops.chain() != []:
        return starts
    ops.sleep(5)
    if ops.chain() != []:
        return starts
    ops.say("nothing of the bot is up: starting the task")
    why = ops.start_task()
    if why:
        ops.say(f"the task did not start ({why})")
        if ops.chain() == []:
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


def preflight(ops, good, restore):
    """(problems, quotes now, {path: old bytes}); writes nothing but a scratch copy to parse."""
    bad, old = [], {}
    chain = ops.chain()
    if chain is None or not {0, 3} <= ranks(chain):
        bad.append(f"the bot's launcher and python are not both readable and up: {chain}")
    s = ops.status()
    if not s or ops.now() - s["at"] > 600 or s["quotes"] <= 0:
        bad.append(f"the bot is not quoting now, so there is nothing to compare with: {s}")
    for path in restore:
        try:
            old[path] = ops.old_file(good, path)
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


def run(ops, good, restore=RESTORE):
    bad, quotes, old = preflight(ops, good, restore)
    if bad:
        for b in bad:
            ops.say(f"REFUSED, nothing touched: {b}")
        return REFUSED
    need = max(1, int(quotes * QUOTING_SHARE))
    before = {p for r, p in ops.chain() or [] if r == 0}
    ops.say(f"restarting: {quotes} quotes now, {need} needed after; way back = {', '.join(restore)} at {good}")
    rc = ops.restart()
    ops.say(f"restart_imm.ps1 ended with {rc}")
    since = ops.now()
    if wait_quoting(ops, since, need):
        after = {p for r, p in ops.chain() or [] if r == 0}
        if rc == NEEDS_ELEVATION or after & before:
            ops.say("the bot trades on under its OLD launcher: the launcher change is not live")
            return OLD
        return OK
    ops.say(f"GOING BACK to {good}: {', '.join(restore)}")
    for path, data in old.items():
        ops.write(path, data)
    # a bot that never finished a cycle has no book to hand over: do not wait 10 minutes for it
    s = ops.status()
    rc = ops.restart(handoff=bool(s and s["at"] > since), now=True)
    ops.say(f"restart_imm.ps1 ended with {rc}")
    if wait_quoting(ops, ops.now(), need):
        ops.say(f"quoting on the OLD launcher. Commit the revert of {', '.join(restore)}: until then the "
                "next restart of the task takes whatever is on disk")
        return OLD
    ops.say("! STILL NOT QUOTING on the old launcher")
    return DOWN


def wait_until(ops, at, stop_after_min=14):
    """Sleeps to HH:MM local time, then until nothing else is landing; '' or why it gave up."""
    h, m = map(int, at.split(":"))
    t = datetime.fromtimestamp(ops.now())
    target = t.replace(hour=h, minute=m, second=0, microsecond=0)
    if target > t:
        ops.sleep((target - t).total_seconds())
    end = max(target.timestamp(), ops.now()) + stop_after_min * 60
    while True:
        why = ops.busy()
        if not why:
            return ""
        if ops.now() >= end:
            return why
        ops.sleep(30)


def main(argv=None, ops=None):
    ap = argparse.ArgumentParser(description="a launcher restart that puts the old bot back by itself")
    ap.add_argument("what", choices=("check", "run"))
    ap.add_argument("--good", required=True, help="the last commit whose launcher quoted")
    ap.add_argument("--restore", nargs="+", default=list(RESTORE))
    ap.add_argument("--at", help="HH:MM local time to restart at")
    a = ap.parse_args(argv)
    ops = ops or Ops()
    if a.what == "check":
        bad, quotes, old = preflight(ops, a.good, a.restore)
        print(f"quotes now: {quotes}; way back: {({k: len(v) for k, v in old.items()})} bytes; "
              f"chain: {ops.chain()}; other landings: {ops.busy() or 'none'}")
        print("\n".join(f"PROBLEM: {b}" for b in bad) or "ready")
        return REFUSED if bad else OK
    if a.at:
        why = wait_until(ops, a.at)
        if why:
            ops.say(f"REFUSED, nothing touched: {why}")
            return REFUSED
    rc = run(ops, a.good, tuple(a.restore))
    ops.say(f"guard ended with {rc}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
