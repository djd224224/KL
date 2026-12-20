#!/usr/bin/env python3
"""memguard.py -- the box's memory guard: keep a big session job from starving the bots.

Jack 2026-12-08: "Yes, build it", to: "a watchdog that checks every minute. When free
memory falls under about 1 GB, any Python job other than the bots that holds over about
2 GB drops to low priority. Windows then takes memory from it before the bot. Past about
4 GB it gets stopped, and you get an email. ... Those limits are guesses for now. I'd set
them from a week of measured job sizes before switching it on, and it would have an off
switch."

WHY. On 12/08 evening the box ran short of RAM twice over (free RAM down to 76 MB): the
IMM's cycles ran at about half speed for 20 minutes, and a bot restart took 14 minutes
to its first cycle instead of 2. A session's replay job held 9.2 GB private until its own
timeout ended it. The 600 MB check sessions run before a heavy job is a START gate: it
cannot see a job that grows after it starts, and nothing protected the bot from one.

THE RULE (one check a minute, Task Scheduler "KL memguard" -> run_memguard_hidden.vbs):
  - while free RAM is under FREE_TRIGGER_MB,
  - a Python job started by a Claude Code session (lineage "session", below) that holds
    over DEMOTE_MB (private bytes, summed over the job's Python processes) drops to low
    priority: idle CPU class, very low I/O priority, very low memory priority (1 of 0-5;
    the IMM raises itself to 5). Windows trims and reuses lower-priority pages first
    (MEMORY_PRIORITY_INFORMATION); on this box on 11/28 a job at very low memory priority
    was trimmed to 18 MB of 660 MB while the IMM kept its pages. Demotion is one-way;
  - one past STOP_MB is stopped (its Python children first), largest first; free RAM is
    read again before each further stop, and the stops end once it is back over the
    trigger. Every stop is emailed.
MODE "watch" (the first week, from 2026-12-08) measured and recorded what the rule WOULD
do, and never acted. SWITCHED ON 2026-12-16 (MODE "armed"), limits set from the week
12-09 10:01 ET to 12-16 10:00 ET (`python memguard.py report --days 7`; 10,080 runs, 0
failed; all MEASURED):
  - STOP_MB 3072: the largest session job that did not coincide with a squeeze was 2.1 GB
    (12-15 07:45 ET; free RAM 832 MB, the IMM 470 MB in RAM vs its 541 MB median), rounded
    up to a whole GB. The two that did squeeze the box would be stopped: 5.3 GB (12-11
    23:21 ET; free 231 MB, the IMM down to 254 MB in RAM) and 6.6 GB (12-14 22:03 ET; free
    213 MB, the IMM down to 187 MB). A 12/08-size job (9.2 GB) is stopped too.
  - DEMOTE_MB 1536: half of STOP_MB, the floor. The week's what-if: 2 demoted (2.7 GB at
    free 49 MB; the 2.1 GB job), 2 stopped (both squeezes) in 7 days.
  - FREE_TRIGGER_MB 1024 kept: the only act while the box was comfortable was one demotion,
    and demotion is cheap.

WHAT IT NEVER TOUCHES. Only lineage "session" is eligible: a process whose nearest
claude.exe ancestor is a Claude Code session of the desktop app (exe under
...\\claude-code\\...). Everything else is protected: the bots and every scheduled job
(started by Task Scheduler: "task"), the scheduled `claude -p` runs and the Remote
Control host ("cli", WinGet's claude.exe), the app's own terminal panel ("app"), Jack's
own terminals ("user"), and a process whose parent is gone ("orphan"). Belt and braces:
a job running a bot script (NEVER_TOUCH, or a name ending "_mm.py") is never touched,
and a kl_ship.py job (a land in progress) is demoted at most, never stopped. Itself never.

WHEN THE BOT IS HURT (Jack 2026-12-09, "do 1", the 12/08 review's R-261208-01 as
recommended: alert on the bot being hurt, not on free RAM alone). The guard never touches
the Claude sessions, and on 12/08 they were what held the box's memory: claude.exe, a
median 27 processes and 10.0 GB of 15.7 GB, while free RAM sat under 1 GB in 307 of 363
minutes. Free RAM under 1 GB is the box's normal state, so an alert on it would come
every hour and mean nothing. What matters is the bot: on 12/08 its cycle stalled 590 s
and its heartbeat went 14 minutes stale. So each run also reads the IMM's heartbeat
(status_incentive_mm.json's updated_at). When the IMM is running, its heartbeat (or its
process start, after a restart) is HURT_MIN+ minutes old and free RAM is under
FREE_TRIGGER_MB, one email says so and names where the memory is: the Claude Code
sessions (count, GB, the biggest with their start times), the app, session Python jobs,
the biggest owners, the IMM. It acts on nothing: closing sessions is Jack's call. One
email per stall, at most one an hour, in watch and armed mode alike (not when OFF).
A stale heartbeat with RAM to spare is imm_health_alert.py's (a wedge, not memory).
Off: create run-logs/memguard/HURT_OFF; MEMGUARD_HURT_MIN sets the minutes.

A BOT'S FIRST MINUTES ARE NOT A STALL (Jack 2026-12-19: "Kxloxallaw and memory guard fix",
after the 12/17 review's fix -- demote and stop the Claude sessions, alert on time under
the floor -- proved wrong as written: no session is near the per-job limits, about 0.2 GB
each, and the box is under 1 GB free for 393-1,002 minutes of every full day 12/10-12/19).
What the guard did get wrong, on its own samples 12/09-12/20 (14,010 runs, MEASURED, one
read a minute): 6 of its 8 bot-hurt emails were a restarted bot's first cycle. A bot
writes no heartbeat until that cycle ends, and on the 10 restarts that crossed HURT_MIN
that took 5.1 to 8.5 minutes (the oldest heartbeat read inside any bot's first 20 minutes:
507 s), so the 5-minute rule called each one a stall and told Jack to close sessions. Now
a bot under HURT_YOUNG_MIN minutes from its start is judged at HURT_YOUNG_STALL_MIN
minutes of heartbeat age, not HURT_MIN. Replayed over the same samples (bot younger than
10/15/20/30/45 min x a bound of 5/7/8/9/10/12/15 min): 20 and 10 leave 2 emails, both the
running bot's 10-13 minute stalls of 12/15 08:22-09:33Z, and a 12/08-size start (14
minutes to its first cycle) still emails, at minute 10. The running bot's rule is
unchanged. MEMGUARD_HURT_YOUNG_MIN=0 is the old rule.

WHAT WINDOWS ITSELF HOLDS (the same change). Each sample also records the kernel's own
memory -- paged and non-paged pool, handles, threads -- and the box's uptime, from one
GetPerformanceInfo call (5 ms; `kern`), and the bot-hurt email and the report print them.
Read 2026-12-20 04:16Z, 84.5 days after the last boot: paged pool 5,952 MB (about 1.4 GB
of it in RAM by Windows' Pool Paged Resident counter), non-paged 1,415 MB, 378,679
handles. No process list shows that memory and no rule here can free it: only a restart
of the box does (imm_planned_reboot.ps1). The email no longer says the Claude sessions
hold the memory in its subject (they held 1.3 GB of 16 on 12/17): it gives the bot's age
and the box's uptime, and the body lists every holder. No alert is set on the kernel's
memory yet: there is no reading from a fresh boot to set a limit from.

OFF SWITCH. Create run-logs/memguard/OFF (any content): no demotion and no stop; one
email says it is off, and it still writes its one-line sample. Delete the file to turn it
back on. Full stop: Disable-ScheduledTask -TaskName 'KL memguard'.

FILES (run-logs/memguard/, gitignored):
  samples_<UTC day>.jsonl  one row a run: free RAM and commit, every Python process of
                           DETAIL_MB+ (lineage, job, size, peak), every session job, the
                           IMM (its age and heartbeat age too), the biggest owners by process
                           name, what Windows itself holds (kern), what it did or would do
  actions.jsonl            every demotion and stop (and, in watch mode, the first would-act
                           of each job); kept for good
  state.json               failures in a row, demoted processes, emails sent today
  pruned.jsonl             each sample file the retention prune deleted, recorded first
  memguard-last.txt / memguard-task.log   the task's console / tracebacks
Samples are kept KEEP_DAYS days (MEMGUARD_KEEP_DAYS=0 keeps all), pruned once a UTC day.

EMAILS (send_alert_email.py, the ALERT_EMAIL_* env): every stop; a change of mode or
limits (the first run included), so switching it on or off is never silent;
FAIL_ALERT_RUNS failed runs in a row, once; the IMM stalled while RAM is short (above),
once a stall and at most once an hour; and, still in watch mode WATCH_REMIND_DAYS
days after its first sample, once, that it has not been switched on, with the last 7
days' report (the plan's last step must not be dropped silently). At most
MAX_EMAILS_PER_DAY a UTC day.

  python memguard.py run [--dry-run]   one check (the task); --dry-run never acts or emails
  python memguard.py status            mode, limits, last run, recent actions
  python memguard.py report [--days 7] the measurement: free RAM, the IMM, session jobs by
                                       size, what the rule would have done at other limits;
                                       --email sends it too (--subject S; --note TEXT and/or
                                       --note-file F go above it, e.g. a switch-on decision)
  python memguard.py prune [--dry-run] the retention prune by hand

Exit codes: run 0 done, 3 the process read failed, 4 a crash it could not record;
report 0 done, 1 no samples, 5 its email failed."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "run-logs", "memguard")

MODE = "armed"              # switched on 2026-12-16 from the week's measurement ("watch" = record, never act)
FREE_TRIGGER_MB = 1024      # act only while free RAM is under this
DEMOTE_MB = 1536            # a session job holding more (private, summed) drops to low priority
STOP_MB = 3072              # ...and past this it is stopped
DETAIL_MB = 100             # Python processes / session jobs this size or more are recorded one by one
KEEP_DAYS = 30              # sample files kept; MEMGUARD_KEEP_DAYS overrides (0 = keep all)
FAIL_ALERT_RUNS = 30        # failed runs in a row before one email
MAX_EMAILS_PER_DAY = 12
WATCH_REMIND_DAYS = 9       # still in watch mode this long after the first sample: one email
HURT_MIN = 5.0              # the IMM's heartbeat this many minutes old (RAM short): one email;
                            # MEMGUARD_HURT_MIN overrides (0 = no such email). The health alert
                            # says DOWN at 6, so this lands with it and says why
HURT_EVERY_MIN = 60         # at most one bot-hurt email this often
HURT_YOUNG_MIN = 20.0       # a bot this many minutes from its start is judged at...
HURT_YOUNG_STALL_MIN = 10.0 # ...this heartbeat age, not HURT_MIN: its first cycle writes none
                            # (A BOT'S FIRST MINUTES ARE NOT A STALL; MEMGUARD_HURT_YOUNG_MIN
                            # overrides the 20, 0 = the old rule)
ELIGIBLE = ("session",)

PY_NAMES = ("python.exe", "pythonw.exe", "py.exe")
NEVER_TOUCH = ("incentive_mm.py", "memguard.py", "imm_ens_watch.py", "imm_pvd_watch.py",
               "imm_crypto_event_watch.py", "imm_dashboard_serve.py", "combo_rfq_logger.py")
NEVER_STOP = ("kl_ship.py",)
MB = 1024 * 1024
IMM_STATUS = os.path.join(HERE, "run-logs", "incentive-mm", "status_incentive_mm.json")
ET_NAME = "America/New_York"


# ---------------------------------------------------------------- small helpers

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def et(dt: datetime) -> str:
    """'12-08 21:05 ET' (UTC when the tz database is missing)."""
    try:
        from zoneinfo import ZoneInfo
        return dt.astimezone(ZoneInfo(ET_NAME)).strftime("%m-%d %H:%M ET")
    except Exception:  # noqa: BLE001
        return dt.astimezone(timezone.utc).strftime("%m-%d %H:%MZ")


def gb(mb: float) -> str:
    return f"{mb / 1024:.1f} GB"


def keep_days() -> int:
    v = os.environ.get("MEMGUARD_KEEP_DAYS")
    if v is None or v.strip() == "":
        return KEEP_DAYS
    try:
        n = int(v)
    except ValueError:
        return KEEP_DAYS
    return 0 if n <= 0 else max(n, 7)


def path(*parts: str) -> str:
    return os.path.join(OUT_DIR, *parts)


def append_jsonl(fn: str, row: dict) -> None:
    os.makedirs(os.path.dirname(fn), exist_ok=True)
    with open(fn, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n")


def read_jsonl(fn: str) -> list:
    out = []
    try:
        with open(fn, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def load_state() -> dict:
    try:
        with open(path("state.json"), encoding="utf-8") as fh:
            st = json.load(fh)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    tmp = path("state.json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, sort_keys=True)
    os.replace(tmp, path("state.json"))


def is_off() -> bool:
    return os.path.exists(path("OFF"))


def hurt_min() -> float:
    """Minutes of IMM heartbeat age that make a bot-hurt email; 0 = none (HURT_OFF file or
    MEMGUARD_HURT_MIN=0)."""
    if os.path.exists(path("HURT_OFF")):
        return 0.0
    v = (os.environ.get("MEMGUARD_HURT_MIN") or "").strip()
    if not v:
        return HURT_MIN
    try:
        return max(0.0, float(v))
    except ValueError:
        return HURT_MIN


def hurt_young_min() -> float:
    """Minutes from its start during which the IMM is a young bot (judged at
    HURT_YOUNG_STALL_MIN); MEMGUARD_HURT_YOUNG_MIN overrides, 0 = no such allowance."""
    v = (os.environ.get("MEMGUARD_HURT_YOUNG_MIN") or "").strip()
    if not v:
        return HURT_YOUNG_MIN
    try:
        return max(0.0, float(v))
    except ValueError:
        return HURT_YOUNG_MIN


def hurt_bound_s(hm: float, age_s) -> float:
    """The heartbeat age, in seconds, that makes a bot `age_s` seconds from its start a
    stalled one: HURT_YOUNG_STALL_MIN minutes while it is young (never under `hm`), else
    `hm` minutes. An age that was not read is an old bot's."""
    if age_s is not None and age_s < hurt_young_min() * 60.0:
        return max(hm, HURT_YOUNG_STALL_MIN) * 60.0
    return hm * 60.0


def limits() -> dict:
    return {"free_mb": FREE_TRIGGER_MB, "demote_mb": DEMOTE_MB, "stop_mb": STOP_MB}


# ---------------------------------------------------------------- reading the box

def read_memory() -> dict:
    """{free_mb, total_mb, commit_mb, limit_mb} from GlobalMemoryStatusEx (the numbers the
    IMM's own 'memory: LOW' line uses); psutil when that fails."""
    try:
        import ctypes

        class _MSX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        k32 = ctypes.WinDLL("kernel32")
        k32.GlobalMemoryStatusEx.argtypes = [ctypes.c_void_p]
        m = _MSX()
        m.dwLength = ctypes.sizeof(m)
        if k32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return {"free_mb": int(m.ullAvailPhys // MB), "total_mb": int(m.ullTotalPhys // MB),
                    "commit_mb": int((m.ullTotalPageFile - m.ullAvailPageFile) // MB),
                    "limit_mb": int(m.ullTotalPageFile // MB)}
    except Exception:  # noqa: BLE001
        pass
    import psutil
    vm = psutil.virtual_memory()
    return {"free_mb": int(vm.available // MB), "total_mb": int(vm.total // MB),
            "commit_mb": None, "limit_mb": None}


def read_kernel():
    """What Windows itself holds, from one GetPerformanceInfo call plus the tick count:
    {paged, nonpaged} kernel pool in MB (the paged pool's size, in RAM or paged out),
    handles, threads, procs and up_d (days since boot); None when the read fails. No
    process list shows this memory, and only a restart of the box releases a leak in it
    (WHAT WINDOWS ITSELF HOLDS)."""
    try:
        import ctypes
        from ctypes import wintypes

        class _PI(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t),
                        ("CommitLimit", ctypes.c_size_t), ("CommitPeak", ctypes.c_size_t),
                        ("PhysicalTotal", ctypes.c_size_t), ("PhysicalAvailable", ctypes.c_size_t),
                        ("SystemCache", ctypes.c_size_t), ("KernelTotal", ctypes.c_size_t),
                        ("KernelPaged", ctypes.c_size_t), ("KernelNonpaged", ctypes.c_size_t),
                        ("PageSize", ctypes.c_size_t), ("HandleCount", wintypes.DWORD),
                        ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]
        psapi = ctypes.WinDLL("psapi")
        psapi.GetPerformanceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        psapi.GetPerformanceInfo.restype = wintypes.BOOL
        p = _PI()
        p.cb = ctypes.sizeof(p)
        if not psapi.GetPerformanceInfo(ctypes.byref(p), p.cb):
            return None
        k32 = ctypes.WinDLL("kernel32")
        k32.GetTickCount64.restype = ctypes.c_ulonglong
        page = int(p.PageSize)
        return {"paged": int(p.KernelPaged * page // MB), "nonpaged": int(p.KernelNonpaged * page // MB),
                "handles": int(p.HandleCount), "threads": int(p.ThreadCount),
                "procs": int(p.ProcessCount), "up_d": round(k32.GetTickCount64() / 86400000.0, 1)}
    except Exception:  # noqa: BLE001  (not Windows, or the call is gone: the sample goes on)
        return None


def read_imm_heartbeat():
    """The IMM's last heartbeat (status_incentive_mm.json updated_at), epoch seconds, or
    None when it can't be read (the bot rewrites the file with os.replace: a read landing
    in the swap fails, and the next minute's run reads it again). The running bot's
    heartbeat is a median 28-35 s old at a sample and 3 minutes at the 99th percentile
    (12/09-12/20), and a starting bot writes none until its first cycle ends."""
    try:
        with open(IMM_STATUS, encoding="utf-8") as fh:
            st = json.load(fh)
        return datetime.strptime(st.get("updated_at", ""), "%Y-%m-%dT%H:%M:%SZ") \
            .replace(tzinfo=timezone.utc).timestamp()
    except (OSError, ValueError, TypeError, AttributeError):
        return None


_EPOCH_AS_FILETIME = 116444736000000000


def take_snapshot() -> dict:
    """{pid: {pid, ppid, name, ct, priv, peak, ws}} for every process, from ONE
    NtQuerySystemInformation(SystemProcessInformation) read: priv = private bytes (the
    commit charge, psutil's 'private'), peak = the process's peak of it, ws = working set,
    all MB; ct = create time, epoch seconds. exe / cmd / pc (CPU priority class) are read
    on demand through _field(), for the few processes that need them.

    Why not psutil.process_iter: on 12/08 at 602 MB free it took 71 s for one pass, since
    every process it can't open falls back to a whole-system snapshot of its own (~65 ms
    each under paging). This read took 63 ms for 633 processes, and matched psutil on
    parent, create time and name for all 624 psutil could open (the sizes too, but for 20
    that moved during psutil's own 40 s pass)."""
    import ctypes
    import struct
    nt = ctypes.WinDLL("ntdll")
    nt.NtQuerySystemInformation.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
                                            ctypes.POINTER(ctypes.c_ulong)]
    nt.NtQuerySystemInformation.restype = ctypes.c_long
    size = 1 << 20
    for _ in range(8):
        buf = ctypes.create_string_buffer(size)
        ret = ctypes.c_ulong(0)
        status = nt.NtQuerySystemInformation(5, buf, size, ctypes.byref(ret))  # SystemProcessInformation
        if status == 0:
            break
        if (status & 0xFFFFFFFF) == 0xC0000004:                                # STATUS_INFO_LENGTH_MISMATCH
            size = max(size * 2, ret.value + (1 << 16))
            continue
        raise OSError(f"NtQuerySystemInformation status {status & 0xFFFFFFFF:#x}")
    else:
        raise OSError("NtQuerySystemInformation: the process list kept outgrowing the buffer")
    raw = buf.raw
    procs = {}
    off = 0
    for _ in range(100000):
        # SYSTEM_PROCESS_INFORMATION, x64: NextEntryOffset @0, CreateTime @32, ImageName
        # (UNICODE_STRING: Length @56, Buffer @64), UniqueProcessId @80,
        # InheritedFromUniqueProcessId @88, WorkingSetSize @144,
        # PagefileUsage @184, PeakPagefileUsage @192
        nxt = struct.unpack_from("<I", raw, off)[0]
        ct_ft = struct.unpack_from("<q", raw, off + 32)[0]
        name_len = struct.unpack_from("<H", raw, off + 56)[0]
        name_ptr = struct.unpack_from("<Q", raw, off + 64)[0]
        pid, ppid = struct.unpack_from("<QQ", raw, off + 80)
        ws = struct.unpack_from("<Q", raw, off + 144)[0]
        pagefile, peak_pagefile = struct.unpack_from("<QQ", raw, off + 184)
        name = ctypes.wstring_at(name_ptr, name_len // 2) if (name_ptr and name_len) else ""
        procs[int(pid)] = {"pid": int(pid), "ppid": int(ppid), "name": name.lower(),
                           "ct": (ct_ft - _EPOCH_AS_FILETIME) / 1e7 if ct_ft > 0 else 0.0,
                           "priv": round(pagefile / MB, 1), "peak": round(peak_pagefile / MB, 1),
                           "ws": round(ws / MB, 1)}
        if nxt == 0:
            break
        off += nxt
    return procs


def _read_field(pid: int, ct: float, field: str):
    """exe / cmd / pc of one process through psutil; '' (None for pc) when it can't be
    read or the PID now names another process."""
    try:
        import psutil
        p = psutil.Process(pid)
        if ct and abs(p.create_time() - ct) > 1.0:
            return None if field == "pc" else ""
        if field == "exe":
            return p.exe() or ""
        if field == "cmd":
            return subprocess.list2cmdline(p.cmdline())[:400]
        if field == "pc":
            return int(p.nice())
    except Exception:  # noqa: BLE001
        pass
    return None if field == "pc" else ""


def _field(rec: dict, field: str):
    """rec[field], read once on demand (a test's records carry it already)."""
    if field not in rec:
        rec[field] = _read_field(rec["pid"], rec.get("ct") or 0.0, field)
    return rec[field]


# ---------------------------------------------------------------- what a process is

def script_of(cmd: str) -> str:
    """The script a Python command line runs: 'replay.py', '-m unittest', '-c', 'stdin',
    or the program's own name when there is none."""
    if not cmd:
        return "?"
    try:
        toks = shlex.split(cmd, posix=False)
    except ValueError:
        toks = cmd.split()
    toks = [t.strip('"') for t in toks]
    if not toks:
        return "?"
    i = 1
    while i < len(toks):
        t = toks[i]
        if t == "-m" and i + 1 < len(toks):
            return "-m " + toks[i + 1]
        if t == "-c":
            return "-c"
        if t == "-":
            return "stdin"
        if t in ("-W", "-X") and i + 1 < len(toks):
            i += 2
            continue
        if t.startswith("-"):
            i += 1
            continue
        return os.path.basename(t)
    return os.path.basename(toks[0])


def _parent(rec: dict, procs: dict):
    """The live parent record, or None when the parent is gone or its PID was reused
    (a parent can't start after its child)."""
    ppid = rec.get("ppid")
    if ppid in (None, 0) or ppid == rec.get("pid"):
        return None
    par = procs.get(ppid)
    if par is None:
        return None
    if par.get("ct") and rec.get("ct") and par["ct"] > rec["ct"] + 1.0:
        return None
    return par


def classify(pid: int, procs: dict) -> str:
    """Where a process comes from, by its nearest claude.exe ancestor, else by how its
    chain ends:
      session  a Claude Code session of the desktop app (claude.exe under \\claude-code\\)
      app      the desktop app itself (its terminal panel, its preview servers)
      cli      another claude.exe: WinGet's CLI (scheduled `claude -p`, Remote Control)
      task     Task Scheduler (the chain reaches svchost.exe, no desktop shell)
      user     a desktop shell (explorer.exe / sihost.exe): Jack's own terminal
      orphan   the chain ends at a parent that is gone before any of these
      system   anything else"""
    rec = procs.get(pid)
    if rec is None:
        return "orphan"
    names = []
    seen = {pid}
    cur = rec
    for _ in range(64):
        par = _parent(cur, procs)
        if par is None or par["pid"] in seen:
            break
        seen.add(par["pid"])
        nm = par.get("name") or ""
        if nm == "claude.exe":
            exe = (_field(par, "exe") or "").lower().replace("/", "\\")
            if "\\claude-code\\" in exe:
                return "session"
            if "\\windowsapps\\" in exe:
                return "app"
            return "cli"
        names.append(nm)
        cur = par
    if "explorer.exe" in names or "sihost.exe" in names:
        return "user"
    if "svchost.exe" in names:
        return "task"
    if not names or names[-1] not in ("services.exe", "wininit.exe", "svchost.exe", "smss.exe"):
        return "orphan"
    return "system"


def job_root(pid: int, procs: dict) -> int:
    """The topmost Python process in an unbroken Python parent chain: the job."""
    cur = procs[pid]
    for _ in range(64):
        par = _parent(cur, procs)
        if par is None or par.get("name") not in PY_NAMES:
            return cur["pid"]
        cur = par
    return cur["pid"]


def protection(scripts) -> str:
    """'never' (a bot or this guard), 'no_stop' (a land in progress), or ''."""
    lows = [s.lower() for s in scripts]
    for s in lows:
        if s in NEVER_TOUCH or (s.endswith("_mm.py") and not s.startswith("test_")):
            return "never"
    for s in lows:
        if s in NEVER_STOP:
            return "no_stop"
    return ""


def build_jobs(procs: dict, own_pid: int):
    """(python, jobs): python = every Python process with its lineage and job root, and
    its script where it was read; jobs = one entry per job (a root Python process and its
    Python descendants), with its members and sums. Command lines are read only for the
    members of eligible jobs and for processes of DETAIL_MB+ (the rest stay '')."""
    python = {}
    for pid, rec in procs.items():
        if rec.get("name") not in PY_NAMES:
            continue
        python[pid] = {"pid": pid, "lin": classify(pid, procs), "job": job_root(pid, procs),
                       "scr": ""}
    jobs = {}
    for pid, info in python.items():
        root = info["job"]
        jobs.setdefault(root, []).append(pid)
    out = []
    for root, members in jobs.items():
        lin = python[root]["lin"] if root in python else "orphan"
        rrec = procs[root]
        members = sorted(members, key=lambda p: (procs[p]["ct"], p))
        for p in members:
            if lin in ELIGIBLE or procs[p]["priv"] >= DETAIL_MB:
                python[p]["scr"] = script_of(_field(procs[p], "cmd") or "")
        scripts = [python[p]["scr"] for p in members]
        out.append({
            "root": root, "ct": rrec["ct"], "lin": lin, "scr": python[root]["scr"],
            "cmd": (rrec.get("cmd") or "")[:160],
            "members": [(p, procs[p]["ct"]) for p in members],
            "priv": round(sum(procs[p]["priv"] for p in members), 1),
            "ws": round(sum(procs[p]["ws"] for p in members), 1),
            "peak": round(max(procs[p]["peak"] for p in members), 1),
            "prot": protection(scripts),
            "self": any(p == own_pid for p in members),
        })
    out.sort(key=lambda j: -j["priv"])
    return python, out


def key_of(pid: int, ct: float) -> str:
    return f"{pid}:{int(ct)}"


def _alive(d, procs: dict) -> dict:
    """The entries of a {'pid:ct': ...} state map whose process still exists (a malformed
    key is dropped, never fatal)."""
    out = {}
    for k, v in (d or {}).items() if isinstance(d, dict) else ():
        try:
            pid, ct = (int(x) for x in str(k).split(":"))
        except ValueError:
            continue
        if pid in procs and int(procs[pid]["ct"]) == ct:
            out[k] = v
    return out


def decide(free_mb: float, jobs: list, lim: dict, demoted: dict) -> list:
    """The rule. [{'act': 'stop'|'demote', 'job': job, 'members': [(pid, ct), ...]}],
    stops first, each list largest job first. Nothing while free RAM is at or over the
    trigger; only eligible, unprotected jobs other than this guard's own."""
    if free_mb is None or free_mb >= lim["free_mb"]:
        return []
    stops, demotes = [], []
    for j in jobs:
        if j["lin"] not in ELIGIBLE or j["prot"] == "never" or j["self"]:
            continue
        if j["priv"] >= lim["stop_mb"] and j["prot"] != "no_stop":
            stops.append({"act": "stop", "job": j, "members": list(j["members"])})
        elif j["priv"] >= lim["demote_mb"]:
            todo = [m for m in j["members"] if key_of(*m) not in demoted]
            if todo:
                demotes.append({"act": "demote", "job": j, "members": todo})
    return stops + demotes


# ---------------------------------------------------------------- acting

class WinActuator:
    """Demotes and stops processes. Every call checks the PID still names the process
    that was read (its create time), so a reused PID is never touched."""

    def _proc(self, pid: int, ct: float):
        import psutil
        p = psutil.Process(pid)
        if abs(p.create_time() - ct) > 1.0:
            raise LookupError(f"pid {pid} is another process now")
        return p

    def demote(self, pid: int, ct: float):
        """(ok, detail): idle CPU class, very low I/O, very low memory priority."""
        import psutil
        try:
            p = self._proc(pid, ct)
        except (LookupError, psutil.Error) as e:
            return False, f"gone: {type(e).__name__}"
        done, failed = [], []
        try:
            p.nice(psutil.IDLE_PRIORITY_CLASS)
            done.append("cpu idle")
        except (psutil.Error, OSError) as e:
            failed.append(f"cpu {type(e).__name__}")
        try:
            p.ionice(psutil.IOPRIO_VERYLOW)
            done.append("io very low")
        except (psutil.Error, OSError, ValueError, AttributeError) as e:
            failed.append(f"io {type(e).__name__}")
        ok, err = set_memory_priority(pid, 1)
        (done if ok else failed).append("memory 1" if ok else f"memory {err}")
        return (not failed), ", ".join(done + failed)

    def stop(self, pid: int, ct: float):
        """(ok, detail): TerminateProcess, then wait up to 10 s for it to go. A process
        that is already gone counts as stopped; a PID that now names another process is
        left alone (and the one that was read is gone)."""
        import psutil
        try:
            p = self._proc(pid, ct)
        except psutil.NoSuchProcess:
            return True, "already gone"
        except LookupError:
            return True, "already gone (its pid now names another process, left alone)"
        except psutil.Error as e:
            return False, f"{type(e).__name__}"
        try:
            p.kill()
            p.wait(timeout=10)
            return True, "stopped"
        except psutil.NoSuchProcess:
            return True, "stopped"
        except (psutil.Error, OSError) as e:
            return False, f"{type(e).__name__}: {e}"[:200]


def set_memory_priority(pid: int, level: int):
    """SetProcessInformation(ProcessMemoryPriority) on another process. (ok, error)."""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                              wintypes.DWORD]
        k32.SetProcessInformation.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        h = k32.OpenProcess(0x0200, False, int(pid))      # PROCESS_SET_INFORMATION
        if not h:
            return False, f"open error {ctypes.get_last_error()}"
        try:
            v = wintypes.ULONG(int(level))
            if not k32.SetProcessInformation(h, 0, ctypes.byref(v), 4):   # ProcessMemoryPriority
                return False, f"set error {ctypes.get_last_error()}"
            return True, ""
        finally:
            k32.CloseHandle(h)
    except Exception as e:  # noqa: BLE001
        return False, type(e).__name__


def raise_own_priority() -> None:
    """Task Scheduler starts a task below normal (CPU, memory 2, I/O 1). The guard must
    not starve when the box is short of RAM, so it raises itself to normal, as the IMM
    does. Raise-only; best effort."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes
        H = wintypes.HANDLE
        k32, nt = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
        k32.GetCurrentProcess.restype = H
        k32.GetPriorityClass.argtypes = [H]
        k32.GetPriorityClass.restype = wintypes.DWORD
        k32.SetPriorityClass.argtypes = [H, wintypes.DWORD]
        k32.SetPriorityClass.restype = wintypes.BOOL
        for f in (k32.GetProcessInformation, k32.SetProcessInformation):
            f.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            f.restype = wintypes.BOOL
        nt.NtQueryInformationProcess.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                                 ctypes.c_void_p]
        nt.NtQueryInformationProcess.restype = ctypes.c_long
        nt.NtSetInformationProcess.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG]
        nt.NtSetInformationProcess.restype = ctypes.c_long
        me = k32.GetCurrentProcess()
        if int(k32.GetPriorityClass(me)) in (0x40, 0x4000):
            k32.SetPriorityClass(me, 0x20)
        v = wintypes.ULONG(0)
        if k32.GetProcessInformation(me, 0, ctypes.byref(v), 4) and v.value < 5:
            v = wintypes.ULONG(5)
            k32.SetProcessInformation(me, 0, ctypes.byref(v), 4)
        v = wintypes.ULONG(9)
        if nt.NtQueryInformationProcess(me, 33, ctypes.byref(v), 4, None) == 0 and v.value < 2:
            v = wintypes.ULONG(2)
            nt.NtSetInformationProcess(me, 33, ctypes.byref(v), 4)
    except Exception:  # noqa: BLE001
        pass


def send_email(subject: str, body: str) -> int:
    """send_alert_email.py SUBJECT BODY; its exit code (99 when it could not run)."""
    try:
        p = subprocess.run([sys.executable, os.path.join(HERE, "send_alert_email.py"), subject, body],
                           capture_output=True, text=True, timeout=90)
        print(f"email: {(p.stdout or p.stderr or '').strip()[:200]} (exit {p.returncode})")
        return p.returncode
    except Exception as e:  # noqa: BLE001
        print(f"email: could not run ({type(e).__name__})")
        return 99


# ---------------------------------------------------------------- one run

def _email(st: dict, now: datetime, sender, subject: str, body: str) -> int:
    """Send unless today's cap is reached. Returns the exit code, or -1 when capped."""
    day = now.strftime("%Y-%m-%d")
    em = st.get("emails") or {}
    if em.get("day") != day:
        em = {"day": day, "n": 0}
    if em["n"] >= MAX_EMAILS_PER_DAY:
        st["emails"] = em
        return -1
    rc = sender(subject, body)
    em["n"] += 1
    st["emails"] = em
    return rc


def _age_text(age_s: float) -> str:
    """A process age for a person: minutes under 90 min, hours under 2 days, else days."""
    if age_s < 90 * 60:
        return f"{age_s / 60.0:.0f} min"
    if age_s < 48 * 3600:
        return f"{age_s / 3600.0:.0f} h"
    return f"{age_s / 86400.0:.0f} days"


def _job_line(j: dict) -> str:
    return (f"{j['scr']} (pid {j['root']}, {len(j['members'])} Python process"
            f"{'es' if len(j['members']) != 1 else ''}, {gb(j['priv'])} private, "
            f"{gb(j['ws'])} in RAM, started {et(datetime.fromtimestamp(j['ct'], timezone.utc))})")


def _imm(procs: dict, python: dict):
    for pid, info in python.items():
        if info["scr"] == "incentive_mm.py" and "--live" in (procs[pid].get("cmd") or ""):
            r = procs[pid]
            return {"pid": pid, "priv": r["priv"], "ws": r["ws"], "pc": _field(r, "pc")}
    return None


def _top_names(procs: dict, n: int = 8) -> list:
    agg = {}
    for r in procs.values():
        a = agg.setdefault(r.get("name") or "?", [0, 0.0])
        a[0] += 1
        a[1] += r.get("priv") or 0.0
    rows = sorted(([k, v[0], round(v[1])] for k, v in agg.items()), key=lambda x: -x[2])
    return rows[:n]


def _first_sample_at():
    """The time of the oldest sample row on disk, or None."""
    try:
        names = sorted(n for n in os.listdir(OUT_DIR)
                       if n.startswith("samples_") and n.endswith(".jsonl"))
    except OSError:
        return None
    for nm in names:
        try:
            with open(path(nm), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        return parse_iso(json.loads(line)["at"])
                    except (ValueError, KeyError, TypeError):
                        continue
        except OSError:
            continue
    return None


def _watch_reminder(st: dict, now: datetime, sender, row: dict) -> None:
    """Still in watch mode WATCH_REMIND_DAYS after the first sample: one email, with the
    last 7 days' report. A failed send is tried again 6 hours later."""
    since = st.get("watch_since")
    try:
        start = parse_iso(since) if since else None
    except (TypeError, ValueError):
        start = None
    if start is None:
        start = _first_sample_at() or now
        since = st["watch_since"] = iso(start)
    if now - start < timedelta(days=WATCH_REMIND_DAYS) or st.get("watch_reminded") == since:
        return
    try:
        if now - parse_iso(st.get("watch_remind_try") or "") < timedelta(hours=6):
            return
    except (TypeError, ValueError):
        pass
    st["watch_remind_try"] = iso(now)
    lines = []
    try:
        report(days=7, end=now, out=lines.append)
    except Exception as e:  # noqa: BLE001
        lines = [f"(the report failed: {type(e).__name__}: {e})"]
    rc = _email(st, now, sender,
                f"Memory guard: still in watch mode after {(now - start).days} days -- not switched on",
                f"The memory guard has measured since {et(start)} and acts on nothing. The 12/08 "
                f"plan was to set its limits from a week of measured job sizes and then switch it "
                f"on. It is not on: the one-time Claude run scheduled to do that did not run, or "
                f"chose not to (it emails its reasons when it does)."
                + "\n\n" +
                "To switch it on: ask a Claude Code session to set the memory guard's limits from "
                "its measurement and switch it on (memory note project_memguard has the steps). "
                "To keep it measuring: nothing to do; this email is sent once. "
                f"Off switch: create {path('OFF')}."
                + "\n\n" + "\n".join(lines))
    row["remind_rc"] = rc
    if rc == 0:
        st["watch_reminded"] = since


def _claude_split(procs: dict) -> dict:
    """claude.exe by kind: the Code sessions (exe under \\claude-code\\), the desktop app
    (\\windowsapps\\) and any other (WinGet's CLI). Reads each one's exe: only for the
    email, never every minute."""
    out = {"sess": [], "app": [], "other": []}
    for r in procs.values():
        if (r.get("name") or "") != "claude.exe":
            continue
        exe = (_field(r, "exe") or "").lower().replace("/", "\\")
        k = "sess" if "\\claude-code\\" in exe else "app" if "\\windowsapps\\" in exe else "other"
        out[k].append(r)
    for v in out.values():
        v.sort(key=lambda r: -(r.get("priv") or 0.0))
    return out


def _bot_hurt(st: dict, now: datetime, sender, row: dict, procs: dict, jobs: list,
              lim: dict, mode: str, dry_run: bool) -> None:
    """The IMM stalled while RAM is short: one email per stall, at most one an hour, naming
    where the memory is (see WHEN THE BOT IS HURT). Acts on nothing."""
    hm = hurt_min()
    stall = row.get("imm_stall_s")
    if hm <= 0 or mode == "off" or stall is None:
        return
    age = row.get("imm_age_s")
    if stall < hurt_bound_s(hm, age) or row.get("free_mb") is None \
            or row["free_mb"] >= lim["free_mb"]:
        return
    key = row.get("imm_quiet_since")
    h = st.get("hurt") or {}
    rec = {"stall_min": round(stall / 60.0, 1), "since": key}
    row["hurt"] = rec
    if h.get("key") == key:
        rec["sent"] = "this stall's email already went"
        return
    try:
        last = parse_iso(h.get("at") or "")
    except (TypeError, ValueError):
        last = None
    if last is not None and now - last < timedelta(minutes=HURT_EVERY_MIN):
        rec["sent"] = f"one went at {et(last)}: at most one an hour"
        return
    if dry_run:
        rec["sent"] = "would email"
        return
    cl = _claude_split(procs)
    sess_mb = sum(r["priv"] for r in cl["sess"])
    app_mb = sum(r["priv"] for r in cl["app"])
    imm = row.get("imm")
    sj = [j for j in jobs if j["lin"] in ELIGIBLE and j["priv"] >= DETAIL_MB]
    quiet = parse_iso(key) if key else None
    lines = [f"The IMM's last heartbeat was {stall / 60.0:.0f} minutes ago"
             f"{' (' + et(quiet) + ')' if quiet else ''}, and free RAM is {row['free_mb']} MB "
             f"of {row.get('total_mb') or '?'} MB. On 12/08 this pattern stalled a cycle for "
             f"590 s and left the bot 14 minutes without a heartbeat.", "",
             "Where the memory is:",
             f"- Claude Code sessions: {len(cl['sess'])} processes, {gb(sess_mb)} private"
             + (f" (about {gb(sess_mb / len(cl['sess']))} each)" if cl["sess"] else "") + ".",
             f"- The Claude app itself: {len(cl['app'])} processes, {gb(app_mb)}."]
    if cl["other"]:
        lines.append(f"- Other claude.exe (the CLI: scheduled runs, Remote Control): "
                     f"{len(cl['other'])} processes, {gb(sum(r['priv'] for r in cl['other']))}.")
    if cl["sess"]:
        lines.append("- The biggest sessions: " + "; ".join(
            f"{gb(r['priv'])}, started {et(datetime.fromtimestamp(r['ct'], timezone.utc))}"
            for r in cl["sess"][:5] if r.get("ct")) + ".")
    lines.append("- Session Python jobs of 100 MB+: " +
                 ("; ".join(_job_line(j) for j in sj[:3]) if sj else "none") + ".")
    lines.append("- Biggest owners: " + ", ".join(f"{n} x{c} {gb(m)}" for n, c, m in (row.get("top") or [])[:5]) + ".")
    kern = row.get("kern")
    if kern:
        lines.append(f"- Windows itself (no process shows it): paged pool {gb(kern['paged'])} "
                     f"(in RAM or paged out), non-paged pool {gb(kern['nonpaged'])} (always in "
                     f"RAM), {kern['handles']:,} handles; the box has been up {kern['up_d']:g} days.")
    lines.append((f"- The IMM (pid {imm['pid']}): {gb(imm['priv'])} private, {gb(imm['ws'])} in RAM"
                  + (f", up {_age_text(age)}." if age is not None else "."))
                 if imm else "- The IMM process was not found in this read.")
    lines += ["",
              "What to do: the list above is where the memory is. Closing the Claude Code "
              "sessions and browser tabs you are not using frees theirs (the memory guard never "
              "stops a Claude session: that would end your own work). What Windows itself holds "
              "comes back only with a restart of the box (imm_planned_reboot.ps1 keeps the book). "
              "If the IMM does not recover, imm_health_alert.py's DOWN email follows.",
              "",
              f"One email per stall, at most one an hour. Off: create {path('HURT_OFF')}. "
              f"Samples: {path('samples_<UTC day>.jsonl')} (imm_stall_s, claude)."]
    bits = []
    if age is not None:
        bits.append(f"bot up {_age_text(age)}")
    if kern:
        bits.append(f"box up {kern['up_d']:.0f} days")
    subj = (f"IMM stalled {stall / 60.0:.0f} min with {row['free_mb']} MB free"
            + (f" ({', '.join(bits)})" if bits else ""))
    rc = _email(st, now, sender, subj, "\n".join(lines))
    rec["rc"] = rc
    if rc == 0:
        st["hurt"] = {"key": key, "at": iso(now)}


def announce_key(mode: str) -> str:
    lim = limits()
    return f"{mode}|{lim['free_mb']}|{lim['demote_mb']}|{lim['stop_mb']}|{','.join(ELIGIBLE)}"


def announce_text(mode: str):
    lim = limits()
    if mode == "off":
        return ("Memory guard is OFF",
                f"The memory guard found {path('OFF')} and will not demote or stop anything "
                f"until that file is deleted. It still records one sample a minute.")
    rule = (f"while free RAM is under {lim['free_mb']} MB, a Python job started by a Claude Code "
            f"session that holds over {gb(lim['demote_mb'])} drops to low priority (Windows trims "
            f"its memory before the bots'), and one past {gb(lim['stop_mb'])} is stopped, with an "
            f"email for every stop. The bots, scheduled jobs, the scheduled claude runs, Remote "
            f"Control and your own terminals are never touched.")
    if mode == "armed":
        subj = (f"Memory guard is ARMED: free RAM under {lim['free_mb']} MB -> demote over "
                f"{gb(lim['demote_mb'])}, stop over {gb(lim['stop_mb'])}")
        what = "is ARMED and acts on its rule"
    else:
        subj = "Memory guard is measuring (watch mode: it acts on nothing)"
        what = ("is measuring: it records what its rule would do and acts on nothing, until the "
                "limits are set from a week of measured job sizes and it is switched on")
    return (subj,
            f"The memory guard (memguard.py, task 'KL memguard', one check a minute) {what}."
            + "\n\n" +
            f"The rule: {rule}"
            + "\n\n" +
            f"Off switch: create {path('OFF')} (no action; samples go on). "
            f"Status: python memguard.py status. Measurement: python memguard.py report --days 7.")


def run_once(now=None, snapshot=take_snapshot, memory=read_memory, actuator=None,
             sender=send_email, dry_run=False, own_pid=None, sleep=time.sleep,
             heartbeat=None, kernel=None) -> dict:
    """One check: read, decide, act (armed) or record (watch), write the sample row.
    Returns the row. Raises only when the row itself can't be written."""
    now = now or utc_now()
    heartbeat = heartbeat or read_imm_heartbeat
    kernel = kernel or read_kernel
    t0 = time.monotonic()
    own_pid = os.getpid() if own_pid is None else own_pid
    st = load_state()
    mode = "off" if is_off() else MODE
    row = {"at": iso(now), "v": 1, "mode": mode, "dry": bool(dry_run), "lim": limits()}
    lim = limits()
    try:
        mem = memory()
        procs = snapshot()
        python, jobs = build_jobs(procs, own_pid)
    except Exception as e:  # noqa: BLE001
        row["err"] = f"{type(e).__name__}: {e}"[:300]
        st["fail_run"] = int(st.get("fail_run") or 0) + 1
        if st["fail_run"] >= FAIL_ALERT_RUNS and not st.get("fail_alerted") and not dry_run \
                and mode != "off":
            rc = _email(st, now, sender, f"Memory guard: {st['fail_run']} failed runs in a row",
                        f"memguard.py could not read the box's processes {st['fail_run']} times "
                        f"in a row (one run a minute), so it is neither measuring nor guarding.\n"
                        f"Last error: {row['err']}\nLog: {path('memguard-task.log')}")
            row["fail_email_rc"] = rc
            if rc == 0:
                st["fail_alerted"] = True
        row["fail_run"] = st["fail_run"]
        row["secs"] = round(time.monotonic() - t0, 2)
        if not dry_run:
            append_jsonl(path(f"samples_{now.strftime('%Y-%m-%d')}.jsonl"), row)
            save_state(st)
        return row
    st["fail_run"] = 0
    st["fail_alerted"] = False
    row.update(mem)
    row["py"] = []
    rest = [0, 0.0]
    for pid, info in sorted(python.items(), key=lambda kv: -procs[kv[0]]["priv"]):
        r = procs[pid]
        if r["priv"] >= DETAIL_MB:
            d = {"pid": pid, "ct": int(r["ct"]), "lin": info["lin"], "job": info["job"],
                 "scr": info["scr"], "priv": r["priv"], "peak": r["peak"], "ws": r["ws"],
                 "pc": _field(r, "pc")}
            if info["lin"] != "task":
                d["cmd"] = (r.get("cmd") or "")[:100]
            row["py"].append(d)
        else:
            rest[0] += 1
            rest[1] += r["priv"]
    row["py_rest"] = [rest[0], round(rest[1])]
    row["jobs"] = [{"root": j["root"], "ct": int(j["ct"]), "lin": j["lin"], "scr": j["scr"],
                    "n": len(j["members"]), "priv": j["priv"], "ws": j["ws"], "peak": j["peak"],
                    "prot": j["prot"]}
                   for j in jobs if j["lin"] in ELIGIBLE and j["priv"] >= DETAIL_MB]
    row["imm"] = _imm(procs, python)
    row["top"] = _top_names(procs)
    cl = [r["priv"] for r in procs.values() if (r.get("name") or "") == "claude.exe"]
    row["claude"] = [len(cl), round(sum(cl))]
    try:        # what Windows itself holds (never costs the sample)
        kern = kernel()
    except Exception:  # noqa: BLE001
        kern = None
    if kern:
        row["kern"] = kern
    # the IMM's heartbeat age: from its last heartbeat, or from its process start when that
    # is later (a restarted bot is judged from its start, at the young bot's bound)
    if row["imm"] is not None:
        started = procs.get(row["imm"]["pid"], {}).get("ct") or 0.0
        if started > 0:
            row["imm_age_s"] = round(max(0.0, now.timestamp() - started), 1)
        hb = heartbeat()
        if hb is not None:
            quiet = max(hb, started)
            row["imm_quiet_since"] = iso(datetime.fromtimestamp(quiet, timezone.utc))
            row["imm_stall_s"] = round(max(0.0, now.timestamp() - quiet), 1)

    # the demoted / would sets only hold processes that still exist
    demoted = _alive(st.get("demoted"), procs)
    acts = decide(mem["free_mb"], jobs, lim, demoted)
    row["acts"] = []
    would = _alive(st.get("would"), procs)
    stopped = []
    free_now = mem["free_mb"]
    act_live = (mode == "armed" and not dry_run)
    for a in acts:
        j = a["job"]
        rec = {"act": a["act"] if act_live else "would_" + a["act"], "job": j["root"],
               "ct": int(j["ct"]), "scr": j["scr"], "priv": j["priv"], "n": len(a["members"])}
        if act_live:
            if a["act"] == "stop":
                if stopped:          # free RAM again before a further stop
                    sleep(2)
                    try:
                        free_now = memory()["free_mb"]
                    except Exception:  # noqa: BLE001
                        pass
                    if free_now >= lim["free_mb"]:
                        rec["act"] = "stop_skipped"
                        rec["why"] = f"free RAM back to {free_now} MB"
                        row["acts"].append(rec)
                        continue
                results = []
                for pid, ct in sorted(a["members"], key=lambda m: -m[1]):   # children first
                    results.append(actuator.stop(pid, ct))
                ok = all(r[0] for r in results)
                rec["ok"] = ok
                rec["detail"] = "; ".join(sorted({r[1] for r in results}))[:200]
                if not ok:       # could not stop all of it: at least demote what is left
                    for pid, ct in a["members"]:
                        if actuator.demote(pid, ct)[0]:
                            demoted[key_of(pid, ct)] = iso(now)
                stopped.append((j, rec))
            else:
                results = [actuator.demote(pid, ct) for pid, ct in a["members"]]
                rec["ok"] = all(r[0] for r in results)
                rec["detail"] = "; ".join(sorted({r[1] for r in results}))[:200]
                for pid, ct in a["members"]:
                    demoted[key_of(pid, ct)] = iso(now)
        row["acts"].append(rec)
        first = act_live or would.get(key_of(j["root"], j["ct"])) != a["act"]
        if first and not dry_run:
            append_jsonl(path("actions.jsonl"), dict(rec, at=iso(now), mode=mode, lin=j["lin"],
                                                     cmd=j["cmd"], ws=j["ws"],
                                                     free_mb=mem["free_mb"],
                                                     members=[m[0] for m in a["members"]]))
        if not act_live:
            would[key_of(j["root"], j["ct"])] = a["act"]
    if stopped and not dry_run:
        try:
            after = memory()["free_mb"]
        except Exception:  # noqa: BLE001
            after = None
        row["free_after_mb"] = after
        imm = row["imm"]
        lines = [f"While free RAM was {mem['free_mb']} MB (under {lim['free_mb']} MB), the memory "
                 f"guard stopped {len(stopped)} Python job{'s' if len(stopped) != 1 else ''} "
                 f"a Claude Code session started:", ""]
        for j, rec in stopped:
            lines.append(f"- {_job_line(j)}: {'stopped' if rec.get('ok') else 'NOT fully stopped (' + rec.get('detail', '') + '); demoted instead'}")
            lines.append(f"  {j['cmd']}")
        lines += ["", f"Free RAM after: {after} MB." if after is not None else "",
                  (f"The IMM (pid {imm['pid']}): {gb(imm['priv'])} private, {gb(imm['ws'])} in RAM."
                   if imm else "The IMM process was not found in this read."),
                  "Biggest owners: " + ", ".join(f"{n} x{c} {gb(m)}" for n, c, m in row["top"][:5]),
                  "",
                  f"Log: {path('actions.jsonl')}. Off switch: create {path('OFF')}."]
        top = stopped[0][0]
        rc = _email(st, now, sender,
                    f"Memory guard stopped {top['scr']} ({gb(top['priv'])}) -- free RAM "
                    f"{mem['free_mb']} MB", "\n".join(x for x in lines if x is not None))
        row["stop_email_rc"] = rc
    try:
        _bot_hurt(st, now, sender, row, procs, jobs, lim, mode, dry_run)
    except Exception as e:  # noqa: BLE001  (the email's own failure never costs the sample)
        row["hurt_err"] = f"{type(e).__name__}: {e}"[:200]
    # a change of mode or limits (the first run too) is announced once
    key = announce_key(mode)
    if not dry_run and st.get("announced") != key:
        subj, body = announce_text(mode)
        rc = _email(st, now, sender, subj, body)
        row["announce_rc"] = rc
        if rc == 0:
            st["announced"] = key
    # the plan's last step is switching it on, with limits set from a week of measurement:
    # still in watch mode WATCH_REMIND_DAYS after its first sample, it says so once
    if mode == "armed":
        st.pop("watch_since", None)
    elif mode == "watch" and not dry_run:
        _watch_reminder(st, now, sender, row)
    st["demoted"] = demoted
    st["would"] = would
    st["last_run"] = iso(now)
    row["secs"] = round(time.monotonic() - t0, 2)
    me = procs.get(own_pid)
    if me:
        row["self_mb"] = me["priv"]
    if not dry_run:
        append_jsonl(path(f"samples_{now.strftime('%Y-%m-%d')}.jsonl"), row)
        save_state(st)
    return row


# ---------------------------------------------------------------- retention

def prune(now=None, dry_run=False) -> list:
    """Delete samples_<day>.jsonl dated before today - keep_days(), each recorded in
    pruned.jsonl first (a failed delete too, and the file stays). Nothing else, ever."""
    now = now or utc_now()
    keep = keep_days()
    out = []
    if keep <= 0:
        return out
    cutoff = (now - timedelta(days=keep)).strftime("%Y-%m-%d")
    try:
        names = sorted(os.listdir(OUT_DIR))
    except OSError:
        return out
    for nm in names:
        if not (nm.startswith("samples_") and nm.endswith(".jsonl")):
            continue
        day = nm[len("samples_"):-len(".jsonl")]
        if len(day) != 10 or day >= cutoff:
            continue
        fn = path(nm)
        rows = read_jsonl(fn)
        rec = {"at": iso(now), "file": nm, "rows": len(rows), "bytes": os.path.getsize(fn),
               "first": rows[0].get("at") if rows else None,
               "last": rows[-1].get("at") if rows else None, "keep_days": keep}
        if dry_run:
            rec["dry"] = True
            out.append(rec)
            continue
        try:
            append_jsonl(path("pruned.jsonl"), rec)
            os.remove(fn)
        except OSError as e:
            rec["error"] = f"delete FAILED: {type(e).__name__}"
            append_jsonl(path("pruned.jsonl"), rec)
        out.append(rec)
    return out


def prune_daily(now=None) -> None:
    now = now or utc_now()
    st = load_state()
    day = now.strftime("%Y-%m-%d")
    if st.get("pruned_day") == day:
        return
    prune(now)
    st = load_state()
    st["pruned_day"] = day
    save_state(st)


# ---------------------------------------------------------------- reading it back

def load_rows(days: float, end=None) -> list:
    end = end or utc_now()
    start = end - timedelta(days=days)
    rows = []
    d = start.date()
    while d <= end.date():
        for r in read_jsonl(path(f"samples_{d.strftime('%Y-%m-%d')}.jsonl")):
            try:
                at = parse_iso(r["at"])
            except (KeyError, ValueError):
                continue
            if start <= at <= end:
                r["_at"] = at
                rows.append(r)
        d += timedelta(days=1)
    rows.sort(key=lambda r: r["_at"])
    return rows


def pct(vals: list, q: float):
    if not vals:
        return None
    s = sorted(vals)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def job_table(rows: list) -> list:
    """One entry per session job seen: first/last seen, minutes, max private (job sum),
    max in RAM, max member peak, and the free RAM at each sample (for what-ifs)."""
    jobs = {}
    for r in rows:
        if r.get("err") or "jobs" not in r:
            continue
        for j in r["jobs"]:
            k = (j["root"], j["ct"])
            e = jobs.setdefault(k, {"root": j["root"], "ct": j["ct"], "scr": j["scr"],
                                    "lin": j["lin"], "prot": j.get("prot", ""),
                                    "first": r["_at"], "last": r["_at"], "n": 0,
                                    "priv": 0.0, "ws": 0.0, "peak": 0.0, "obs": []})
            e["last"] = r["_at"]
            e["n"] += 1
            e["priv"] = max(e["priv"], j["priv"])
            e["ws"] = max(e["ws"], j["ws"])
            e["peak"] = max(e["peak"], j.get("peak") or 0.0)
            e["obs"].append((r.get("free_mb"), j["priv"]))
    return sorted(jobs.values(), key=lambda e: -e["priv"])


def what_if(jobs: list, free_mb: int, demote_mb: int, stop_mb: int):
    """(jobs demoted, jobs stopped) had the rule run at these limits over the samples."""
    dem = stp = 0
    for e in jobs:
        if e["prot"] == "never" or e["lin"] not in ELIGIBLE:
            continue
        hit = [p for f, p in e["obs"] if f is not None and f < free_mb]
        if not hit:
            continue
        if e["prot"] != "no_stop" and max(hit) >= stop_mb:
            stp += 1
        elif max(hit) >= demote_mb:
            dem += 1
    return dem, stp


def report(days: float = 7.0, end=None, out=print) -> int:
    rows = load_rows(days, end)
    if not rows:
        out(f"No samples in the last {days:g} days under {OUT_DIR}.")
        return 1
    ok = [r for r in rows if not r.get("err")]
    out(f"MEMORY GUARD -- {len(rows)} runs, {et(rows[0]['_at'])} to {et(rows[-1]['_at'])} "
        f"(mode now: {'off' if is_off() else MODE}; limits free<{FREE_TRIGGER_MB} MB, "
        f"demote>{DEMOTE_MB} MB, stop>{STOP_MB} MB)")
    span = (rows[-1]["_at"] - rows[0]["_at"]).total_seconds() / 60.0 + 1
    gaps = [(b["_at"] - a["_at"]).total_seconds() / 60.0 for a, b in zip(rows, rows[1:])]
    big = [g for g in gaps if g > 3]
    out(f"Coverage: {len(rows)} of ~{span:.0f} minutes; {len(rows) - len(ok)} failed runs; "
        f"{len(big)} gaps over 3 min (longest {max(big):.0f} min)" if big else
        f"Coverage: {len(rows)} of ~{span:.0f} minutes; {len(rows) - len(ok)} failed runs; no gap over 3 min")
    free = [r["free_mb"] for r in ok if r.get("free_mb") is not None]
    if free:
        n = len(free)
        out(f"Free RAM (MB): p5 {pct(free, .05)}, p25 {pct(free, .25)}, median {pct(free, .5)}, "
            f"p75 {pct(free, .75)}; under 1024 in {sum(f < 1024 for f in free) / n:.0%} of runs, "
            f"under 512 {sum(f < 512 for f in free) / n:.0%}, under 256 {sum(f < 256 for f in free) / n:.0%}")
    imm = [r["imm"] for r in ok if r.get("imm")]
    if imm:
        out(f"The IMM: private median {gb(pct([i['priv'] for i in imm], .5))}, max "
            f"{gb(max(i['priv'] for i in imm))}; in RAM median {gb(pct([i['ws'] for i in imm], .5))}, "
            f"min {gb(min(i['ws'] for i in imm))}")
    cl = [r["claude"] for r in ok if r.get("claude")]
    if cl:
        out(f"Claude app (claude.exe): median {pct([c[0] for c in cl], .5)} processes, "
            f"{gb(pct([c[1] for c in cl], .5))} private; max {gb(max(c[1] for c in cl))}")
    hm = hurt_min() or HURT_MIN
    st_ = [r for r in ok if (r.get("imm_stall_s") or 0) >= hm * 60.0]
    if any("imm_stall_s" in r for r in ok):
        out(f"IMM heartbeat {hm:g}+ min old: {len(st_)} runs ({sum(1 for r in st_ if (r.get('free_mb') or 0) < FREE_TRIGGER_MB)} "
            f"with free RAM under {FREE_TRIGGER_MB} MB); bot-hurt emails {sum(1 for r in ok if (r.get('hurt') or {}).get('rc') == 0)}")
        yb = [r for r in st_ if r.get("imm_age_s") is not None
              and (r.get("imm_stall_s") or 0) < hurt_bound_s(hm, r["imm_age_s"])]
        if yb:
            out(f"  of those, {len(yb)} were a bot under {hurt_young_min():g} min from its start "
                f"(judged at {HURT_YOUNG_STALL_MIN:g} min, not a stall)")
    kn = [r["kern"] for r in ok if r.get("kern")]
    if kn:
        a, b = kn[0], kn[-1]
        out(f"Windows itself: paged pool {gb(a['paged'])} -> {gb(b['paged'])}, non-paged "
            f"{gb(a['nonpaged'])} -> {gb(b['nonpaged'])}, handles {a['handles']:,} -> "
            f"{b['handles']:,} (first -> last run); the box has been up {b['up_d']:g} days")
    names = {}
    for r in ok:
        for nm, c, m in r.get("top") or []:
            names.setdefault(nm, []).append(m)
    if names:
        tops = sorted(names.items(), key=lambda kv: -pct(kv[1], .5))[:8]
        out("Biggest owners (median private): " +
            ", ".join(f"{nm} {gb(pct(v, .5))}" for nm, v in tops))
    jobs = job_table(rows)
    out("")
    out(f"Session jobs of {DETAIL_MB} MB+ seen: {len(jobs)}")
    by = {}
    for e in jobs:
        by.setdefault(e["scr"], []).append(e["priv"])
    for scr, v in sorted(by.items(), key=lambda kv: -max(kv[1]))[:15]:
        out(f"  {scr:<34} jobs {len(v):>3}  max private: median {gb(pct(v, .5))}, "
            f"p90 {gb(pct(v, .9))}, max {gb(max(v))}")
    out("")
    out("Biggest session jobs:")
    for e in jobs[:20]:
        low = [p for f, p in e["obs"] if f is not None and f < FREE_TRIGGER_MB]
        out(f"  {et(e['first'])}  {e['scr']:<30} {gb(e['priv']):>8} private (peak member "
            f"{gb(e['peak'])}), {gb(e['ws'])} in RAM, {e['n']} min; "
            f"{len(low)} min with free RAM under the trigger{' [' + e['prot'] + ']' if e['prot'] else ''}")
    out("")
    out("What the rule would have done (jobs demoted / stopped), by limits:")
    for fmb in (512, 768, 1024, 1536):
        cells = []
        for dmb, smb in ((1536, 3072), (2048, 4096), (3072, 6144), (4096, 8192)):
            d, s = what_if(jobs, fmb, dmb, smb)
            cells.append(f"{dmb / 1024:g}/{smb / 1024:g} GB: {d}/{s}")
        out(f"  free < {fmb:>4} MB   " + "   ".join(cells))
    prot = {}
    for r in ok:
        for d in r.get("py") or []:
            if d["lin"] not in ELIGIBLE and d["priv"] >= 1024:
                k = (d["scr"], d["lin"])
                prot[k] = max(prot.get(k, 0.0), d["priv"])
    out("")
    out("Protected Python processes of 1 GB+ (not session jobs; the guard never touches these):")
    if not prot:
        out("  none")
    for (scr, lin), m in sorted(prot.items(), key=lambda kv: -kv[1])[:15]:
        out(f"  {scr:<34} {lin:<7} max {gb(m)}")
    acts = [a for a in read_jsonl(path("actions.jsonl"))
            if a.get("at") and parse_iso(a["at"]) >= rows[0]["_at"]]
    out("")
    out(f"Actions recorded in the window: {len(acts)}")
    for a in acts[-15:]:
        out(f"  {et(parse_iso(a['at']))}  {a['act']:<13} {a.get('scr')} {gb(a.get('priv') or 0)} "
            f"(free {a.get('free_mb')} MB){' ' + a.get('detail', '') if a.get('detail') else ''}")
    return 0


def status(out=print) -> int:
    st = load_state()
    out(f"mode: {'off (OFF file)' if is_off() else MODE}; limits: free < {FREE_TRIGGER_MB} MB, "
        f"demote > {DEMOTE_MB} MB, stop > {STOP_MB} MB; eligible: {', '.join(ELIGIBLE)}")
    out(f"last run: {st.get('last_run')}; failed runs in a row: {st.get('fail_run', 0)}; "
        f"emails today: {(st.get('emails') or {}).get('n', 0)}; demoted now: {len(st.get('demoted') or {})}")
    rows = load_rows(0.05)
    if rows:
        r = rows[-1]
        out(f"latest sample {et(r['_at'])}: free {r.get('free_mb')} MB, "
            f"{len(r.get('jobs') or [])} session jobs of {DETAIL_MB} MB+, acts: "
            f"{', '.join(a['act'] + ' ' + a['scr'] for a in r.get('acts') or []) or 'none'}"
            f"{', ERROR ' + r['err'] if r.get('err') else ''}")
    for a in read_jsonl(path("actions.jsonl"))[-5:]:
        out(f"  {a.get('at')} {a.get('act')} {a.get('scr')} {gb(a.get('priv') or 0)}")
    return 0


# ---------------------------------------------------------------- command line

def report_cmd(a) -> int:
    """`report`: print it; with --email, send it too, the note (if any) on top."""
    lines = []
    rc = report(a.days, out=lines.append)
    print("\n".join(lines))
    if not a.email:
        return rc
    note = a.note.strip()
    if a.note_file:
        with open(a.note_file, encoding="utf-8") as fh:
            extra = fh.read().strip()
        note = (note + "\n\n" + extra).strip()
    subj = a.subject.strip() or (f"Memory guard: {a.days:g}-day measurement "
                                 f"({'off' if is_off() else MODE} mode)")
    erc = send_email(subj, (note + "\n\n" if note else "") + "\n".join(lines))
    return rc if erc == 0 else 5


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The box's memory guard (see the module docstring).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="one check (the scheduled task runs this every minute)")
    r.add_argument("--dry-run", action="store_true", help="never act, email or save state")
    sub.add_parser("status")
    rp = sub.add_parser("report", help="the measurement (print; --email sends it too)")
    rp.add_argument("--days", type=float, default=7.0)
    rp.add_argument("--email", action="store_true", help="email it too (send_alert_email.py)")
    rp.add_argument("--subject", default="", help="the email's subject")
    rp.add_argument("--note", default="", help="text above the report in the email")
    rp.add_argument("--note-file", default="", help="a file whose text goes above the report")
    pp = sub.add_parser("prune")
    pp.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        raise_own_priority()
        try:
            row = run_once(actuator=WinActuator(), dry_run=a.dry_run)
        except Exception as e:  # noqa: BLE001
            print(f"memguard: crash: {type(e).__name__}: {e}", file=sys.stderr)
            return 4
        if not a.dry_run:
            try:
                prune_daily()
            except Exception as e:  # noqa: BLE001
                print(f"memguard: prune failed: {type(e).__name__}: {e}", file=sys.stderr)
        print(f"{row['at']} mode {row['mode']} free {row.get('free_mb')} MB; "
              f"session jobs {len(row.get('jobs') or [])}; acts "
              f"{', '.join(x['act'] + ' ' + x['scr'] for x in row.get('acts') or []) or 'none'}"
              f"{'; ERROR ' + row['err'] if row.get('err') else ''}")
        return 3 if row.get("err") else 0
    if a.cmd == "status":
        return status()
    if a.cmd == "report":
        return report_cmd(a)
    if a.cmd == "prune":
        for rec in prune(dry_run=a.dry_run):
            print(json.dumps(rec))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
