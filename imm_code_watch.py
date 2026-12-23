"""imm_code_watch.py -- the old bot code comes back when new code stops the quoting.

WHY (Jack 2026-12-23: "Yes" to "should I extend the automatic backup to the restarts the bot does
itself when only its code changes?"; the rule is 2026-12-22's "always have a backup option if the
plan doesnt work as planned and im asleep / not responding for 30min+ e.g. return to the old bot
code"). imm_restart_guard.py covers a launcher restart. When only python code changes the bot
restarts ITSELF, whoever landed the change, and nothing put the old code back.

WHAT IT DOES, every 2 minutes (task "KL imm code-watch"):
  the bot quotes  -> keeps a copy of the code it runs (last_good_code/) and its quote count
  it does not, and the code on disk is not that code, for LIMIT_MIN (HARD_LIMIT_MIN while orders
  are still being placed)
                  -> puts the copy back, restarts python if it is up (the launcher relaunches a
                     crashed one within 30 s), watches it quote and emails Jack
"Quotes" is the guard's word: a status written by the running process with at least half the quotes
the last good run had.

IT NEVER GOES BACK FOR A REASON THAT IS NOT THE CODE. The clock stands at zero while the process
that quoted is still up, the code on disk is the code that quoted, no launcher is up (the watchdog
starts it; a Disabled task is a pause), a HALT or UNWIND_ONLY file is there, a loss halt or low-risk
stop is running, Kalshi is closed or cannot be read, a restart or the guard is at work, or this
watch itself was not running (the box asleep).

NOT COVERED: code that quotes first and fails later (it is the good code by then); a change of the
launcher (the guard's), of data files or of settings; a box that is off or has nobody logged on; a
python that hangs while it imports (it has not let its user end it yet, imm_proc_access.py: the
email then says the old code did not help).

USE    python imm_code_watch.py tick      one check (the task)
       python imm_code_watch.py status    what it knows; changes nothing
Off:   an empty file run-logs/incentive-mm/code_watch.off
Files put back are left as uncommitted changes: kl_ship refuses to land over them until the revert
or the fix is committed. State: code_watch.json; log: restart-guard.log.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime

import psutil

import imm_restart_guard as g
import kl_ship

LIMIT_MIN, HARD_LIMIT_MIN = g.LIMIT_MIN, g.HARD_LIMIT_MIN
STALE_S = 15 * 60             # a status this old is no quoting, whatever it says
GAP_S = 10 * 60               # no check for this long: the clock starts again
HOLD_S = 25 * 60              # a restart's hold file older than this is a leftover
PLACING_S = 180               # "still placing orders": the orders sink grew this recently
LOCK_WAIT_S = 20 * 60         # how long a landing under way is waited for
STATE, COPIES, OFF = "code_watch.json", "last_good_code", "code_watch.off"


def digest(data):
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


class Ops(g.Ops):
    """The guard's reads and restarts, and what this watch needs besides."""

    def path(self, *names):
        return os.path.join(self.status_dir, *names)

    def started(self, pid):
        """When the process started, or None when it is gone."""
        try:
            return psutil.Process(int(pid)).create_time()
        except (psutil.Error, ValueError):
            return None

    def live(self):
        """{"run_id", "pid", "started", "modules"} of the bot that finished a cycle and is up."""
        d = kl_ship.live_bot(self.repo, pid_alive=lambda pid: self.started(pid) is not None)
        born = d and self.started(d["pid"])
        return born and {"run_id": d["run_id"], "pid": d["pid"], "started": born, "modules": d["modules"]}

    def raw_status(self):
        try:
            with open(self.path("status_incentive_mm.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def read(self, path):
        """(the bytes on disk, when they were written); (b"", 0) when the file is gone."""
        full = os.path.join(self.repo, path)
        try:
            with open(full, "rb") as f:
                return f.read(), os.path.getmtime(full)
        except OSError:
            return b"", 0.0

    def code_at(self, path, t):
        """The bytes `path` had on main at time t."""
        when = f"{datetime.fromtimestamp(t):%Y-%m-%d %H:%M:%S}"
        return self.old_file(self._git("rev-parse", f"main@{{{when}}}"), path)

    def kalshi_closed(self):
        """Why Kalshi itself explains no quotes; '' when it is trading."""
        import imm_limits_audit
        import kalshi_reads
        paused, note = imm_limits_audit.read_exchange_paused(kalshi_reads.read)
        return f"Kalshi: {note}" if paused is None or paused & {-1, 0} else ""

    def restart_python(self, handoff):
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               os.path.join(self.repo, "restart_imm.ps1"), "-Instance", "a", "-Now"]
        try:
            return subprocess.run(cmd + ([] if handoff else ["-NoHandoff"]), stdin=subprocess.DEVNULL,
                                  timeout=g.RESTART_MAX_S).returncode
        except subprocess.TimeoutExpired:
            return -1

    def guard_lock(self):
        return g.guard_lock(self.status_dir)

    def email(self, subject, body):
        try:
            p = subprocess.run([sys.executable, os.path.join(self.repo, "send_alert_email.py"), subject, body],
                               capture_output=True, text=True, timeout=90)
            self.say(f"code watch: email '{subject}': exit {p.returncode}")
        except (OSError, subprocess.SubprocessError) as e:
            self.say(f"code watch: ! email '{subject}' not sent: {type(e).__name__}")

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
    tmp = ops.path(STATE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, ops.path(STATE))


def half(good):
    return max(1, int(good["quotes"] * g.QUOTING_SHARE))


def remember(ops, st, live, quotes):
    """The run that quotes is the good one: its quote count, and a copy of the code it loaded.
    A file changed since the process started is taken from main as it stood then."""
    good = st.get("good") or {}
    new = good.get("run_id") != live["run_id"]
    files = {} if new else dict(good["files"])
    for path in [kl_ship.BOT_SOURCE, *live["modules"]]:
        if path in files:
            continue
        data, written = ops.read(path)
        if not data or (new and written > live["started"]):
            data = ops.code_at(path, live["started"])
        files[path] = digest(data)
        copy = ops.path(COPIES, files[path])
        if not os.path.exists(copy):
            os.makedirs(os.path.dirname(copy), exist_ok=True)
            with open(copy + ".tmp", "wb") as f:
                f.write(data)
            os.replace(copy + ".tmp", copy)
    st["good"] = {"run_id": live["run_id"], "started": live["started"], "quotes": quotes,
                  "at": ops.now(), "files": files}
    if files != good.get("files"):
        save(ops, st)                         # first the record, then the copies it no longer names
        for name in set(os.listdir(ops.path(COPIES))) - set(files.values()):
            os.remove(ops.path(COPIES, name))
    if new:
        ops.say(f"code watch: run {live['run_id']} quotes ({quotes}): its {len(files)} files are the good code now")


def changed(ops, good):
    """The files on disk that are not the code that quoted."""
    return sorted(p for p, d in good["files"].items() if digest(ops.read(p)[0]) != d)


def excuse(ops):
    """Why no quotes is not the code's fault; '' when nothing else explains it."""
    for name in ("HALT", "UNWIND_ONLY"):
        if os.path.exists(ops.path(name)):
            return f"a {name} file is there"
    s, now = ops.raw_status(), ops.now()
    if float(s.get("halted_until") or 0) > now:
        return "the bot is in a loss halt"
    low = s.get("low_risk") or {}
    if low.get("tripped_at"):
        until = low.get("out_until")
        if not until or datetime.fromisoformat(until.replace("Z", "+00:00")).timestamp() > now:
            return "the low-risk stop is on"
    try:
        if now - os.path.getmtime(ops.path("restart_in_progress.json")) < HOLD_S:
            return "a restart is under way"
    except OSError:
        pass
    if ops.chain() == []:
        return "no launcher is up (the watchdog starts it, unless its task is Disabled)"
    return ops.kalshi_closed()


def go_back(ops, st, bad):
    """Puts the good code back, gets it running and says how it went."""
    good, minutes = st["good"], (ops.now() - st["down_since"]) / 60
    need, names, sha, old = half(good), ", ".join(bad), ops.head(), {}
    for path in bad:
        with open(ops.path(COPIES, good["files"][path]), "rb") as f:
            old[path] = f.read()
        if digest(old[path]) != good["files"][path]:
            raise ValueError(f"the copy of {path} is damaged")
    ops.say(f"code watch: GOING BACK, {minutes:.0f} min without quotes on new code (main {sha}): {names}")
    for path, data in old.items():
        ops.write(path, data)
    since = ops.now()
    ops.sleep(2)
    chain = ops.chain()
    if chain is None:
        ops.sleep(10)
        chain = ops.chain()
    # a python started after the write runs the old code already
    for pid in [p for r, p in chain or [] if r == 3]:
        born, s = ops.started(pid), ops.status()
        if born and born < since:             # one that finished no cycle has no book to hand over
            rc = ops.restart_python(handoff=bool(s and s["at"] > born))
            ops.say(f"code watch: restart_imm.ps1 ended with {rc}")
            since = ops.now()
    ok = g.wait_quoting(ops, since, need)
    ops.say(f"code watch: {'quoting on the OLD code' if ok else '! STILL NOT QUOTING on the old code'}")
    ops.email(
        "IMM: new code did not quote, the old code is back" if ok
        else "IMM IS NOT QUOTING: new code failed and the old code did not help",
        f"The bot did not get back to {need} quotes (half of the {good['quotes']} it had) within "
        f"{minutes:.0f} minutes of a code change, so the code it ran before was put back.\n\n"
        + ("It is quoting again on the old code." if ok
           else "IT IS STILL NOT QUOTING, so the code may not be the cause.")
        + f"\n\nMain is at {sha}. Put back on disk, not committed: {names}\n"
        "Next: commit the revert or a fix. Nothing lands over these files until then.\n"
        "Log: run-logs/incentive-mm/restart-guard.log\n")
    return g.OLD if ok else g.DOWN


def tick(ops, st):
    """One check. Returns (exit code, what it saw)."""
    now = ops.now()
    if now - st.get("tick", 0) > GAP_S:
        st["down_since"] = None
    st["tick"] = now

    def fine(why, rc=g.OK):
        st["down_since"] = None
        return rc, why

    live, s, good = ops.live(), ops.status(), st.get("good")
    same = bool(live and good and live["run_id"] == good["run_id"]
                and abs(live["started"] - good["started"]) < 2)
    if live and s and s["at"] > live["started"] and now - s["at"] < STALE_S \
            and s["quotes"] >= (half(good) if good and not same else 1):
        try:
            remember(ops, st, live, s["quotes"])
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return fine(f"quoting, but its code could not be kept: {e}", 1)
        return fine(f"quoting: {s['quotes']}")
    if not good:
        return fine("not quoting, and no code has been seen quoting yet")
    if same:
        return fine("not quoting, in the process that did")
    bad = changed(ops, good)
    if not bad:
        return fine("not quoting, but the code on disk is the code that did")
    lock, landing = ops.guard_lock(), None
    if not lock:
        return fine("the guard is restarting the bot")
    try:
        why = excuse(ops)
        if why:
            return fine(f"not quoting: {why}")
        size = ops.order_bytes()
        if not st.get("down_since"):
            st.update(down_since=now, placing=now)
        elif size > st["size"]:
            st["placing"] = now
        st["size"] = size
        up = (now - st["down_since"]) / 60
        saw = f"not quoting on new code for {up:.0f} min"
        if up < LIMIT_MIN or (up < HARD_LIMIT_MIN and now - st["placing"] <= PLACING_S):
            return g.OK, saw
        landing = ops.landing_lock()
        if not landing and (up - LIMIT_MIN) * 60 < LOCK_WAIT_S:
            return g.OK, saw + "; a landing is under way"
        try:
            rc = go_back(ops, st, bad)
        except (OSError, ValueError) as e:
            ops.say(f"code watch: ! could not go back: {e}")
            ops.email("IMM IS NOT QUOTING: the old code could not be put back", f"{e}\n\nFiles: {', '.join(bad)}")
            rc = g.DOWN
        st["tick"] = ops.now()
        return fine(saw + "; went back", rc)
    finally:
        for lk in (landing, lock):
            if hasattr(lk, "release"):
                lk.release()


def main(argv=None, ops=None):
    what = (sys.argv[1:] if argv is None else argv) or ["status"]
    ops = ops or Ops()
    st = load(ops)
    if what == ["status"]:
        good = st.get("good")
        print(json.dumps({**st, "good": good and {**good, "files": len(good["files"])},
                          "off": os.path.exists(ops.path(OFF)),
                          "changed_on_disk": good and changed(ops, good)}, indent=1))
        return g.OK
    if what != ["tick"]:
        print(__doc__)
        return g.REFUSED
    if os.path.exists(ops.path(OFF)):
        print("off")
        return g.OK
    rc, saw = tick(ops, st)
    save(ops, st)
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {saw}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
