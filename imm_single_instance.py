"""imm_single_instance.py -- ONE LIVE IMM BOT PER INSTANCE (2026-12-17).

WHY. From 12/16 12:21 ET to 12/17 14:33Z three run_incentive_mm.ps1 launchers lived on the
box: the task's own (wscript -> powershell 185208) and two started by hand or by a session
(183876, 193548). From 05:00Z 12/17 two of their bots traded account A at once (runs
d3be0d67 and 3cf29701). Each bot takes every resting "imm-" order as its own, so the two
mostly trimmed each other back to one book (48 of 3,876 sides doubled at 14:05Z) and the
rewards looked normal. But they cancelled each other's orders 24,000 times in two hours,
doubled the order traffic, stacked two $2.4k bids on cheap primary names past the $2,500
market cap, and split the fills between them, so each bot's pick-off rule saw part of the
flow. Nothing caught it: since 12/15 the task runs S4U and the WMI finders (the watchdog's
ORPHAN guard, restart_imm.ps1, imm_health_alert) cannot read the bot's command line. A review
subagent found it in the limits audit 9 hours in. Jack had both strays stopped and asked for
the root fix ("Do this task here", on "IMM single-instance guard: one bot per account").

THE GUARD. A live bot holds an exclusive lock on one byte of
<status dir>/imm_live_<instance>.lock for its whole life. The operating system frees the lock
when the process ends, however it ends (a clean exit, a crash, a kill), so there is no stale
lock to clear by hand. A second live start of the same instance waits up to
IMM_SINGLE_INSTANCE_WAIT_SECS (45 s, for an exiting run's teardown) and then refuses before it
builds the bot: it places, amends and cancels nothing, logs who holds the lock (the holder's
pid, run id and start from imm_live_<instance>.holder.json), sends one alert an hour at most,
and exits with REFUSED_EXIT (88). The launcher backs off on that code and exits after a few
refusals in a row (run_incentive_mm.ps1).

A byte-range lock works across logon sessions on one box: the S4U task's bot (session 0) and a
bot started from the desktop (session 1) take the same lock on the same file. It cannot see a
bot on another box or a run of older code that takes no lock; incentive_mm's resting-orders
read alerts on those (another run's orders created after this run started).

Off: IMM_SINGLE_INSTANCE=0.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Callable, Optional, Tuple

REFUSED_EXIT = 88                       # the launcher backs off on this code
LOCK_NAME = "imm_live_{instance}.lock"
HOLDER_NAME = "imm_live_{instance}.holder.json"
ALERT_STAMP_NAME = "imm_live_{instance}.refused_alert"
ALERT_EVERY_SECS = 3600.0


def enabled(environ=None) -> bool:
    env = os.environ if environ is None else environ
    return str(env.get("IMM_SINGLE_INSTANCE", "1")).strip() != "0"


def wait_secs(environ=None) -> float:
    env = os.environ if environ is None else environ
    try:
        return max(0.0, float(env.get("IMM_SINGLE_INSTANCE_WAIT_SECS", "45")))
    except (TypeError, ValueError):
        return 45.0


def paths(status_dir: str, instance: str) -> Tuple[str, str]:
    """(the lock file, the holder's note) for this instance."""
    return (os.path.join(status_dir, LOCK_NAME.format(instance=instance)),
            os.path.join(status_dir, HOLDER_NAME.format(instance=instance)))


def _try_lock(fh) -> bool:
    """Take the exclusive lock on byte 0 without waiting; False when another
    process holds it."""
    fh.seek(0)
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


class InstanceLock:
    """The held lock: keep the object alive for the process's life (closing
    the file frees the lock)."""

    def __init__(self, path: str, holder_path: str, fh):
        self.path = path
        self.holder_path = holder_path
        self._fh = fh

    @property
    def held(self) -> bool:
        return self._fh is not None

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            fh.seek(0)
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            fh.close()


def read_holder(holder_path: str) -> dict:
    try:
        with open(holder_path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def acquire(status_dir: str, instance: str, run_id: str, wait: float = 45.0,
            poll: float = 1.0, pid: Optional[int] = None,
            clock: Callable[[], float] = time.time,
            sleep: Callable[[float], None] = time.sleep,
            ) -> Tuple[Optional[InstanceLock], dict]:
    """Take this instance's lock, waiting up to `wait` seconds for a holder
    that is exiting. Returns (the lock, {}) or (None, the holder's note)."""
    os.makedirs(status_dir, exist_ok=True)
    lock_path, holder_path = paths(status_dir, instance)
    fh = open(lock_path, "a+b")          # creates it; never truncates
    deadline = clock() + max(0.0, wait)
    while True:
        if _try_lock(fh):
            note = {"pid": os.getpid() if pid is None else pid, "run_id": run_id,
                    "instance": instance, "started": clock(),
                    "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                 time.gmtime(clock()))}
            try:
                tmp = holder_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(note, f)
                os.replace(tmp, holder_path)
            except OSError:
                pass                     # the lock is what counts; the note is for people
            return InstanceLock(lock_path, holder_path, fh), {}
        if clock() >= deadline:
            fh.close()
            return None, read_holder(holder_path)
        sleep(min(poll, max(0.0, deadline - clock())) or poll)


def refusal(instance: str, holder: dict, waited: float, lock_path: str) -> str:
    """The one line a refused start logs (and alerts)."""
    who = ("pid %s, run %s, started %s" % (holder.get("pid", "?"), holder.get("run_id", "?"),
                                           holder.get("started_utc", "?"))
           if holder else "holder unknown (no holder note)")
    return (f"another live IMM bot holds instance {instance} ({who}); this start waited "
            f"{waited:g}s and places nothing (lock {lock_path}). Stop one of the two "
            f"launcher chains -- the task's own runs under wscript "
            f"run_incentive_mm_hidden.vbs -- or set IMM_SINGLE_INSTANCE=0 to allow it.")


def alert_due(status_dir: str, instance: str, now: Optional[float] = None,
              every: float = ALERT_EVERY_SECS) -> bool:
    """True at most once per `every` seconds across processes (a stamp file):
    a stray launcher's refusals alert once, not once each."""
    now = time.time() if now is None else now
    stamp = os.path.join(status_dir, ALERT_STAMP_NAME.format(instance=instance))
    try:
        if now - os.path.getmtime(stamp) < every:
            return False
    except OSError:
        pass
    try:
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)))
        os.utime(stamp, (now, now))
    except OSError:
        pass
    return True
