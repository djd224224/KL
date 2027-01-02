"""polymarket_code_watch.py -- the Polymarket bot's old code comes back when new code stops its quoting.

WHY (Jack 2027-01-02: "Yes", to "Want me to build that automatic return to the old code for the
Polymarket bot?"; the rule is 2026-12-22's "always have a backup option if the plan doesnt work as
planned and im asleep / not responding for 30min+ e.g. return to the old bot code"). imm_code_watch.py
does this for the Kalshi bot. The Polymarket bot (polymarket_imm.py --fair-test --live) runs new code
from its next start: after restart_polymarket.ps1, or when its task starts it again. Until now a
start that did not quote was an email from polymarket_watch.py and nothing more.

WHAT IT DOES, every 2 minutes (task "KL polymarket code-watch"):
  a run has quoted for GOOD_AFTER_S
                  -> keeps a copy of the code it runs (last_good_code/) and its order count
  a run does not quote, it is not the run that is the good code, and the code on disk is not
  that code, for LIMIT_MIN (HARD_LIMIT_MIN while its order count still grows)
                  -> puts the copy back, restarts the bot (restart_polymarket.ps1; by force when
                     it does not answer), watches it quote and emails Jack
"Quotes": the process that wrote the status is up, a pass finished in the last 5 minutes, and it has
at least half the orders the last good run had.
"Has quoted for GOOD_AFTER_S" (20 minutes): orders live 15 minutes, so a run that takes the last
run's orders over and cannot place its own is caught before its code is kept as good.
"The code it runs": polymarket_imm.py and every polymarket_*.py it imports, directly or through
another, as they stood when its process started (a file changed since is read from main as of then).

THE LIMITS ARE THE BOT'S OWN RECORD, not the Kalshi watch's 12 and 18 minutes: over its 45 live
starts from 2026-12-29 to 2027-01-02 it had half its earlier orders back in 26 seconds at the
median and 231 at the worst (43 at the worst of the 38 since a restart leaves the orders up).
5 minutes is past every one of them, and its orders live 15.

IT NEVER GOES BACK FOR A REASON THAT IS NOT THE CODE. The clock stands at zero while the process
that quoted is still up, the code on disk is the code that quoted, a HALT or UNWIND_ONLY file is
there, a loss halt is on, Polymarket is closed or cannot be read, Kalshi is in its Thursday closure
(the markets priced from it are out), a restart is under way, the bot's task is Disabled (a pause),
or this watch itself was not running (the box asleep). While the clock runs and no bot process is
up, each check starts the bot's task, so the new code has been tried before it is judged.

NOT COVERED: the files the Kalshi bot runs too (kalshi_reads.py, the *_fair.py the prices come from:
putting one back would change the Kalshi bot's code under it, so a change there that stops this
bot is only polymarket_watch.py's email); code that quotes for 20 minutes and fails later (it is
the good code by then); test.json, settings and data files; the watch's, the daily email's and the
dashboard's own code; a box that is off or has nobody logged on.

It imports none of the bot's code: code that cannot be imported must not take this down with it.

USE    python polymarket_code_watch.py tick      one check (the task)
       python polymarket_code_watch.py status    what it knows; changes nothing
Off:   an empty file run-logs/polymarket-imm/fair-test/code_watch_off.txt
Files put back are left as uncommitted changes, until the revert or a fix is committed.
State: code_watch.json, log: code-watch.log, both in run-logs/polymarket-imm/fair-test/.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
BOT = "polymarket_imm.py"
TASK = "KL polymarket fair test"
TEST_DIR = os.path.join(HERE, "run-logs", "polymarket-imm", "fair-test")
ET = ZoneInfo("America/New_York")

LIMIT_MIN, HARD_LIMIT_MIN = 5.0, 8.0        # measured on the bot's own starts: the notes above
QUOTING_SHARE = 0.5           # the Kalshi watch's, and polymarket_watch.QUIET
STALE_S = 5 * 60              # no finished pass for this long is no quoting (a pass takes under a minute)
GOOD_AFTER_S = 20 * 60        # a run is the good code once it has quoted this long: every order out is its own
ALIVE_S = 3 * 60              # no process seen, but a status written this recently: its process is taken as up
OWN_S = 5.0                   # a process writes "started" after it is created: one created later wrote another status
GAP_S = 10 * 60               # no check for this long: the clock starts again
HOLD_S = 10 * 60              # a RESTART file older than this is a leftover
PLACING_S = 180               # "still placing orders": the order count grew this recently
LOCK_WAIT_S = 20 * 60         # how long a landing under way is waited for
POLL_S = 10
RESTART_MAX_S = 10 * 60       # restart_polymarket.ps1's own waits add up to 7 min
STARTS = 3                    # times a bot that is not up is started while the old code is watched
STATE, COPIES, OFF, LOG = "code_watch.json", "last_good_code", "code_watch_off.txt", "code-watch.log"
OTHER_RUNS = {"--scan", "--once", "--preflight", "--cancel-all", "--earnings"}
OK, REFUSED, OLD, DOWN = 0, 3, 4, 6


def digest(data):
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def imports(data):
    """The top names a python file imports, wherever in it; none from code that does not parse."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError):
        return set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def _ts(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def kalshi_closed(now):
    """Kalshi's weekly maintenance with the bot's own margin, Thursday 02:55 to 05:10 ET."""
    t = datetime.fromtimestamp(now, ET)
    return t.weekday() == 3 and (2, 55) <= (t.hour, t.minute) < (5, 10)


class Ops:
    """Everything that touches the box, so that the tests can stand in for it."""

    def __init__(self, repo=HERE, test_dir=TEST_DIR, task=TASK):
        self.repo, self.test_dir, self.task = repo, test_dir, task

    def now(self):
        return time.time()

    def sleep(self, s):
        time.sleep(s)

    def path(self, *names):
        return os.path.join(self.test_dir, *names)

    def say(self, line):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}"
        print(line, flush=True)
        try:
            with open(self.path(LOG), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def status(self):
        """What the bot last wrote: its run (when it started), its last finished pass, its orders."""
        try:
            with open(self.path("live", "status.json"), encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(d, dict):
            return None
        born, written = _ts(d.get("started")), _ts(d.get("updated_at"))
        if born is None or written is None:
            return None
        return {"run": d["started"], "born": born, "written": written, "at": float(d.get("last_pass") or 0),
                "quotes": len(d.get("orders") or []), "halted_until": float(d.get("halted_until") or 0),
                "closed": bool(d.get("closed"))}

    def process(self):
        """When the live bot's process started (this folder's bot); None when none is up."""
        born, mine = [], os.path.normcase(os.path.abspath(os.path.join(self.repo, BOT)))
        for p in psutil.process_iter(["cmdline", "create_time", "cwd"]):
            cmd = p.info.get("cmdline") or []
            if not {"--fair-test", "--live"} <= set(cmd) or OTHER_RUNS & set(cmd):
                continue
            for a in cmd:
                if os.path.basename(a).lower() == BOT and os.path.normcase(os.path.abspath(
                        os.path.join(p.info.get("cwd") or self.repo, a))) == mine:
                    born.append(p.info["create_time"])
        return min(born) if born else None

    def exists(self, path):
        return os.path.exists(os.path.join(self.repo, path))

    def read(self, path):
        """(the bytes on disk, when they were written); (b"", 0) when the file is gone."""
        full = os.path.join(self.repo, path)
        try:
            with open(full, "rb") as f:
                return f.read(), os.path.getmtime(full)
        except OSError:
            return b"", 0.0

    def _git(self, *args, text=True):
        p = subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=text, timeout=60)
        if p.returncode or not p.stdout:
            err = p.stderr if text else p.stderr.decode(errors="replace")
            raise ValueError(f"git {' '.join(args)}: {err.strip() or p.returncode}")
        return p.stdout.strip() if text else p.stdout

    def code_at(self, path, t):
        """The bytes `path` had on main at time t (line endings as in this working tree)."""
        when = f"{datetime.fromtimestamp(t):%Y-%m-%d %H:%M:%S}"
        return self._git("cat-file", "--filters", f"{self._git('rev-parse', f'main@{{{when}}}')}:{path}", text=False)

    def write(self, path, data):
        full = os.path.join(self.repo, path)
        with open(full + ".watch-tmp", "wb") as f:
            f.write(data)
        os.replace(full + ".watch-tmp", full)

    def _ps(self, code, timeout=120):
        return subprocess.run(["powershell", "-NoProfile", "-Command", code], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=timeout)

    def task_state(self):
        """"Running" | "Ready" | "Disabled" | ...; None when it cannot be read."""
        try:
            p = self._ps(f"(Get-ScheduledTask -TaskName '{self.task}').State")
            return p.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None

    def start_task(self):
        try:
            self._ps(f"Start-ScheduledTask -TaskName '{self.task}'")
        except (OSError, subprocess.SubprocessError) as e:
            self.say(f"! the task was not started: {type(e).__name__}")

    def stop_task(self):
        try:
            self._ps(f"Stop-ScheduledTask -TaskName '{self.task}'")
        except (OSError, subprocess.SubprocessError) as e:
            self.say(f"! the task was not stopped: {type(e).__name__}")

    def restart(self):
        """restart_polymarket.ps1: asks a running bot to end after its pass (its orders stay), starts
        the task, waits for a first pass. Its exit code; -1 when it took too long."""
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               os.path.join(self.repo, "restart_polymarket.ps1")]
        try:
            return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=RESTART_MAX_S).returncode
        except subprocess.TimeoutExpired:
            return -1

    def exchange(self):
        """Why Polymarket itself explains no quotes; '' when it answers (or this cannot tell)."""
        try:
            from polymarket_us_client import PolymarketUSClient, PolymarketUSError
        except Exception:                        # the client is the bot's code too: no excuse from it
            return ""
        try:
            PolymarketUSClient(signed=False).markets(limit=1)
        except PolymarketUSError as e:
            if e.status == 503:
                return "Polymarket is closed"
            return "Polymarket cannot be read" if e.status == 0 or e.status >= 500 else ""
        except Exception:
            return ""
        return ""

    def landing_lock(self):
        """kl_ship's landing lock, held from now on, or None while a landing has it."""
        try:
            import kl_ship
            lk = kl_ship.FileLock(os.path.join(self.repo, "run-logs", "ship", kl_ship.BATCH_LOCK))
        except Exception:
            return object()
        return lk if lk.acquire(0) else None

    def email(self, subject, body):
        try:
            p = subprocess.run([sys.executable.replace("pythonw", "python"), os.path.join(self.repo, "send_alert_email.py"),
                                subject, body], capture_output=True, text=True, timeout=120,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.say(f"email '{subject}': exit {p.returncode}")
        except (OSError, subprocess.SubprocessError) as e:
            self.say(f"! email '{subject}' not sent: {type(e).__name__}")

    def head(self):
        try:
            return self._git("rev-parse", "--short", "main")
        except (ValueError, OSError, subprocess.SubprocessError):
            return "?"


def load(ops):
    try:
        with open(ops.path(STATE), encoding="utf-8") as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save(ops, st):
    os.makedirs(ops.path(), exist_ok=True)
    tmp = ops.path(STATE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, ops.path(STATE))


def half(good):
    return max(1, int(good["quotes"] * QUOTING_SHARE))


def own_files(ops, read):
    """The bot's file and the polymarket_*.py it imports, directly or through another: {path: bytes}.
    `read(path)` gives a file's bytes, b"" for one that is no code of the run."""
    files, todo = {}, [BOT]
    while todo:
        path = todo.pop()
        if path in files:
            continue
        files[path] = read(path)
        todo += [name + ".py" for name in imports(files[path]) if name.startswith("polymarket_") and ops.exists(name + ".py")]
    return {p: d for p, d in files.items() if d}


def remember(ops, st, s, born):
    """This run is the good one now: its order count, and a copy of the code its process loaded,
    each file as it stood when the process started: one written since is read from main as of
    then, and one that was not there then is no code of this run."""
    born = born or s["born"]

    def read(path):
        data, written = ops.read(path)
        if data and written <= born:
            return data
        try:
            return ops.code_at(path, born)
        except (ValueError, OSError, subprocess.SubprocessError):
            if path == BOT:
                raise
            return b""
    kept = own_files(ops, read)
    files = {path: digest(data) for path, data in kept.items()}
    os.makedirs(ops.path(COPIES), exist_ok=True)
    for path, data in kept.items():
        copy = ops.path(COPIES, files[path])
        if not os.path.exists(copy):
            with open(copy + ".tmp", "wb") as f:
                f.write(data)
            os.replace(copy + ".tmp", copy)
    st["good"] = {"run": s["run"], "born": born, "quotes": s["quotes"], "at": ops.now(), "files": files}
    save(ops, st)                             # first the record, then the copies it no longer names
    for name in set(os.listdir(ops.path(COPIES))) - set(files.values()):
        os.remove(ops.path(COPIES, name))
    ops.say(f"the run of {s['run']} quotes ({s['quotes']} orders): its {len(files)} files are the good code now")


def changed(ops, good):
    """The files on disk that are not the code that quoted."""
    return sorted(p for p, d in good["files"].items() if digest(ops.read(p)[0]) != d)


def excuse(ops, s):
    """Why no quotes is not the code's fault; '' when nothing else explains it."""
    now = ops.now()
    for path in (ops.path("..", "HALT"), ops.path("live", "HALT"), ops.path("live", "UNWIND_ONLY")):
        if os.path.exists(path):
            return f"a {os.path.basename(path)} file is there"
    if s and now - s["written"] < STALE_S:
        if s["halted_until"] > now:
            return "the bot is in a loss halt"
        if s["closed"]:
            return "Polymarket is closed"
    if kalshi_closed(now):
        return "Kalshi's weekly closure: the markets priced from it are out"
    try:
        if now - os.path.getmtime(ops.path("live", "RESTART")) < HOLD_S:
            return "a restart is under way"
    except OSError:
        pass
    if ops.task_state() == "Disabled":
        return "the bot's task is Disabled (a pause)"
    return ops.exchange()


def wait_quoting(ops, since, need):
    """True once a run started after `since` shows `need` orders; starts a bot that is not up."""
    t0 = last_grow = ops.now()
    size = starts = 0
    while True:
        s, t = ops.status(), ops.now()
        fresh = s if s and s["born"] > since else None
        if fresh and fresh["at"] > since and fresh["quotes"] >= need:
            ops.say(f"QUOTING: {fresh['quotes']} orders (needed {need}), {(t - since) / 60:.1f} min after the old code went back")
            return True
        if ops.process() is None and starts < STARTS and t - t0 > 30:
            starts, t0 = starts + 1, t            # a fresh start gets the whole limit
            ops.say(f"no bot process is up: starting its task ({starts} of {STARTS})")
            ops.start_task()
        if fresh and fresh["quotes"] > size:
            size, last_grow = fresh["quotes"], t
        up = (t - t0) / 60
        if up >= HARD_LIMIT_MIN or (up >= LIMIT_MIN and t - last_grow > 120):
            ops.say(f"NOT quoting {up:.0f} min on (last status: {s})")
            return False
        ops.sleep(POLL_S)


def go_back(ops, st, bad):
    """Puts the good code back, gets it running and says how it went."""
    good, minutes = st["good"], (ops.now() - st["down_since"]) / 60
    need, names, sha, old = half(good), ", ".join(bad), ops.head(), {}
    for path in bad:
        with open(ops.path(COPIES, good["files"][path]), "rb") as f:
            old[path] = f.read()
        if digest(old[path]) != good["files"][path]:
            raise ValueError(f"the copy of {path} is damaged")
    ops.say(f"GOING BACK, {minutes:.0f} min without quotes on new code (main {sha}): {names}")
    for path, data in old.items():
        ops.write(path, data)
    since = ops.now()
    rc = ops.restart()
    ops.say(f"restart_polymarket.ps1 ended with {rc}")
    born = ops.process()
    if born is not None and born < since:         # it did not answer: the new code's process is still up
        ops.say("the bot did not end when asked: stopping its task and starting it again (its orders stay)")
        ops.stop_task()
        ops.sleep(5)
        ops.start_task()
    ok = wait_quoting(ops, since, need)
    ops.say("quoting on the OLD code" if ok else "! STILL NOT QUOTING on the old code")
    ops.email(
        "Polymarket bot: new code did not quote, the old code is back" if ok
        else "POLYMARKET BOT IS NOT QUOTING: new code failed and the old code did not help",
        f"The bot did not get back to {need} orders (half of the {good['quotes']} it had) within "
        f"{minutes:.0f} minutes of starting on changed code, so the code it ran before was put back.\n\n"
        + ("It is quoting again on the old code." if ok
           else "IT IS STILL NOT QUOTING, so the code may not be the cause.")
        + f"\n\nMain is at {sha}. Put back on disk, not committed: {names}\n"
        "Next: commit the revert or a fix.\n"
        "Log: run-logs/polymarket-imm/fair-test/code-watch.log\n")
    return OLD if ok else DOWN


def tick(ops, st):
    """One check. Returns (exit code, what it saw)."""
    now = ops.now()
    if now - st.get("tick", 0) > GAP_S:
        st["down_since"] = None
    st["tick"] = now

    def fine(why, rc=OK):
        st["down_since"] = None
        return rc, why

    s, born, good = ops.status(), ops.process(), st.get("good")
    # the process that wrote the status is up: it is the one seen, or none is seen and the status is new
    own = bool(s) and (born <= s["born"] + OWN_S if born is not None else now - s["written"] < ALIVE_S)
    passes = own and s["at"] >= s["born"] and now - s["at"] < STALE_S
    if own and good and s["run"] == good["run"]:
        if passes and s["quotes"] >= 1:
            good.update(quotes=s["quotes"], at=now)
            return fine(f"quoting: {s['quotes']}")
        return fine("not quoting, in the run that is the good code")
    if passes and s["quotes"] >= (half(good) if good else 1):
        age = now - s["born"]
        if age < GOOD_AFTER_S:
            return fine(f"quoting: {s['quotes']}, a run {age / 60:.0f} min old (the good code after {GOOD_AFTER_S / 60:.0f})")
        try:
            remember(ops, st, s, born)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return fine(f"quoting, but its code could not be kept: {e}", 1)
        return fine(f"quoting: {s['quotes']}")
    if not good:
        return fine("not quoting, and no code has been seen quoting yet")
    bad = changed(ops, good)
    if not bad:
        return fine("not quoting, but the code on disk is the code that did")
    if st.get("stuck") == [good["run"], bad]:
        return fine("not quoting on new code, and the old code could not be put back (told)")
    why = excuse(ops, s)
    if why:
        return fine(f"not quoting: {why}")
    size = s["quotes"] if own else 0
    if not st.get("down_since"):
        st.update(down_since=now, placing=now)
    elif size > st.get("size", 0):
        st["placing"] = now
    st["size"] = size
    mins = (now - st["down_since"]) / 60
    saw = f"not quoting on new code for {mins:.0f} min"
    if born is None:
        ops.start_task()                          # so that the new code is tried before it is judged
        saw += "; no bot process is up: started its task"
    if mins < LIMIT_MIN or (mins < HARD_LIMIT_MIN and now - st["placing"] <= PLACING_S):
        return OK, saw
    landing = ops.landing_lock()
    if not landing and (mins - LIMIT_MIN) * 60 < LOCK_WAIT_S:
        return OK, saw + "; a landing is under way"
    try:
        rc = go_back(ops, st, bad)
    except (OSError, ValueError) as e:
        ops.say(f"! could not go back: {e}")
        ops.email("POLYMARKET BOT IS NOT QUOTING: the old code could not be put back", f"{e}\n\nFiles: {', '.join(bad)}")
        rc, st["stuck"] = DOWN, [good["run"], bad]          # said once: not tried again on the same files
    finally:
        if hasattr(landing, "release"):
            landing.release()
    st["tick"] = ops.now()
    return fine(saw + "; went back", rc)


def main(argv=None, ops=None):
    what = (sys.argv[1:] if argv is None else argv) or ["status"]
    ops = ops or Ops()
    st = load(ops)
    if what == ["status"]:
        good = st.get("good")
        print(json.dumps({**st, "good": good and {**good, "files": len(good["files"])},
                          "off": os.path.exists(ops.path(OFF)),
                          "changed_on_disk": good and changed(ops, good)}, indent=1))
        return OK
    if what != ["tick"]:
        print(__doc__)
        return REFUSED
    if os.path.exists(ops.path(OFF)):
        print("off")
        return OK
    rc, saw = tick(ops, st)
    save(ops, st)
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {saw}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
