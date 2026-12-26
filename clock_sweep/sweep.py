"""The weekly clock-shift test sweep (2026-12-06).

WHY. A test that holds a fixed NOW, or dated fixtures, passes only until the box's
date crosses the dated constant behind it: a date bomb. Code asks the box's clock
wherever no now is passed down. The 2026-12-04 sweep, a scratch tool, found tests
that trip from 11/20 to 2028: two were already red and two were due within days.
This makes the sweep durable and weekly, so a bomb shows at least a week before it
goes red and blocks a commit gated on the test's exit code.

ONE RUN (`python -m clock_sweep.sweep run`, from the repo):
 1. One sweep at a time: a lock file. A STOP file stops it between runs.
 2. Clones the repo with --shared, so it reads the live repo's objects and writes
    none of them. It checks main's tip out detached in a work folder OUTSIDE the live
    tree and removes the clone's remote. The live tree is never the test tree.
 3. In the copy only, it moves imm_test_sandbox.install() above each test module's
    first KL import (sandbox_first). That way no import-time loader reads the live
    run-logs.
 4. Probes the harness (shift_site/sitecustomize.py) in a child process. The harness
    must load from this folder, move the clock and refuse a live write; otherwise
    nothing runs.
 5. Runs every test module BY NAME, `python -m unittest <module>`, never bare
    discovery, at each shift: +7, +14 and +35 days by default. Whole days keep the
    hour of day, and multiples of 7 keep the weekday. Runs go one at a time, at
    below-normal priority. Each run waits until RAM_FLOOR_MB of RAM is free and no
    other test_incentive_mm run is going. The sweep's own tests (SELF_MODULES) are
    not shifted: they run once, plainly, and are listed under self_test.
 6. A module that fails at any shift runs again at +0 under the harness, and once
    plainly (no harness, today's date). So a failure that exists today, or one only
    the harness causes, is never blamed on the clock.
 7. A test that fails at a shift but passes at +0 and plainly runs once more, alone,
    at that shift. If it fails again it is a date BOMB. If it passes it is
    UNCONFIRMED: a flake or an order dependency.
 8. Bisects each bomb to the day it trips.
 9. Writes the report atomically and appends one line to clock_sweep_log.jsonl
    beside it. The 04:30 daily review raises these as section 0 flags
    (imm_review.clock_sweep_flags):
    - the report's bombs;
    - today's red tests;
    - a stale or stopped sweep.

THE REPORT is run-logs/incentive-mm/daily_review/moat/clock_sweep.json. It holds:
- every run: module, kind, shift, rc, tests run, failing tests;
- the bombs, with their trip windows in UTC;
- red_today, harness_only, unconfirmed and incomplete;
- self_test: the modules run plainly only;
- the net connects and the refusals the harness saw.

RETENTION is deliberate, never silent:
- Each run deletes the work copies left before it, and its own when done (--keep
  keeps that one).
- Its logs go to run-logs/clock-sweep/<run_id>/. The newest KEEP_RUNS sweeps' logs
  stay. Each deletion is printed and listed in the report.
- clock_sweep_log.jsonl keeps one line per sweep, forever.

COST: on 12/04, 183 modules took 84 min at two shifts and 3h15m at four.

Tests: test_clock_sweep.py. The weekly task: register_clock_sweep.ps1 (registered
only on Jack's yes).
"""
from __future__ import annotations

import argparse
import ast
import ctypes
import glob
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import traceback
from collections import defaultdict
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SITE = os.path.join(HERE, "shift_site")
LIVE_REPO = r"C:\Users\jackd\Documents\KL"
STATUS_DIR = os.environ.get("IMM_STATUS_DIR") or os.path.join(LIVE_REPO, "run-logs", "incentive-mm")
DEFAULT_REPORT = os.path.join(STATUS_DIR, "daily_review", "moat", "clock_sweep.json")
DEFAULT_LOGS = os.path.join(os.path.dirname(os.path.normpath(STATUS_DIR)), "clock-sweep")
DEFAULT_WORK = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "KL-clock-sweep")
LOG_NAME = "clock_sweep_log.jsonl"

SHIFTS = (7.0, 14.0, 35.0)
RAM_FLOOR_MB = 600
RAM_MAX_WAIT_S = 1800          # RAM under the floor this long: the sweep stops (a partial report)
BUSY_MAX_WAIT_S = 3600         # another test_incentive_mm run this long: the sweep stops
BUSY_RECHECK_S = 60            # a light module re-reads the process list at most this often
RUN_TIMEOUT_S = 2400           # one `python -m unittest` run; its process tree is killed past this
KEEP_RUNS = 4                  # sweeps whose logs are kept
BISECT_MAX_RUNS = 30           # bisect runs per sweep, all bombs together
LOCK_STALE_S = 12 * 3600       # a lock older than this, or whose process is gone, is taken over
HEAVY = "test_incentive_mm"
# The sweep's own tests are never run shifted (R-261213-11): they start harness children and
# a whole fixture sweep of their own, so at an outer shift they check the shift, not a date,
# and two weekly sweeps called eight of them date bombs. Their plain run stays, so a real
# regression is still red today. CLOCK_SWEEP_SELF_MODULES= (empty) shifts them as before, as
# does any value that names no module, e.g. off (PowerShell 5.1 drops an empty variable). Use
# it to prove a change to this tool: --modules test_clock_sweep is otherwise a plain run.
SELF_MODULES = ("test_clock_sweep",)
BELOW_NORMAL = 0x00004000
NO_WINDOW = 0x08000000
_CF = (BELOW_NORMAL | NO_WINDOW) if os.name == "nt" else 0
_GIT_CF = NO_WINDOW if os.name == "nt" else 0
_RUN_ID = re.compile(r"^\d{8}T\d{6}Z$")
_COPY_NAME = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{10}$")


class Stop(Exception):
    """The sweep stops between runs: the STOP file, or a wait past its cap."""


# ---------------------------------------------------------------- small helpers
def iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_shift(s: Optional[float]) -> str:
    return "plain" if s is None else f"{s:+g}d"


def _load_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json_atomic(path: str, obj) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def is_inside(path: str, root: str) -> bool:
    p = os.path.normcase(os.path.abspath(path))
    r = os.path.normcase(os.path.abspath(root)).rstrip("\\/")
    return p == r or p.startswith(r + os.sep)


def rmtree(path: str) -> None:
    """shutil.rmtree that clears the read-only bit git puts on its object files."""
    def _onexc(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_onexc)
    else:
        shutil.rmtree(path, onerror=_onexc)


# ---------------------------------------------------------------- the box
class _Mem(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def avail_mb() -> float:
    """Free physical RAM in MB (GlobalMemoryStatusEx)."""
    if os.name != "nt":
        return float("inf")
    m = _Mem()
    m.dwLength = ctypes.sizeof(_Mem)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return float("inf")
    return m.ullAvailPhys / 2 ** 20


def lower_priority() -> bool:
    """This process to below-normal CPU priority (the children are started there too)."""
    if os.name != "nt":
        return False
    try:
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k.SetPriorityClass.restype = wintypes.BOOL
        return bool(k.SetPriorityClass(k.GetCurrentProcess(), BELOW_NORMAL))
    except Exception:  # noqa: BLE001
        return False


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k.GetExitCodeProcess.restype = wintypes.BOOL
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                       creationflags=_GIT_CF)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


_PS_LIST = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
            "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
# an actual `python -m unittest test_incentive_mm[.Class...]` run: the convention the other
# sessions' runners keep (12/06). A batch runner's own command line, which only LISTS the
# module among its arguments, is not a heavy run: its child is, while it runs.
_HEAVY_RUN = re.compile(r"(?:^|\s)-m\s+unittest\b.*?\s" + HEAVY + r"(?:\.\S*)?(?:\s|$)")


def other_heavy_runs(exclude=()) -> List[str]:
    """Command lines of the other `python -m unittest test_incentive_mm` runs going now
    (another session's). The box takes one heavy test run at a time: on 12/04 two
    sessions shared it."""
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_LIST],
                             capture_output=True, text=True, timeout=120, creationflags=_GIT_CF).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    hits = []
    for ln in (out or "").splitlines():
        pid, _, cmd = ln.partition("\t")
        if not pid.strip().isdigit() or int(pid) in exclude:
            continue
        if _HEAVY_RUN.search(cmd):
            hits.append(cmd.strip()[:240])
    return hits


_BUSY = {"t": 0.0}


def wait_turn(module: str, cfg: "Config", say: Callable[[str], None]) -> Optional[str]:
    """Wait until no other test_incentive_mm run is going and cfg.ram_floor MB of RAM is
    free. Returns None, or why the sweep stops: the STOP file, or a wait past its cap.
    The process list is read fresh before a test_incentive_mm run, and at most once a
    minute otherwise."""
    def _stopped():
        return f"the STOP file is there ({cfg.stop_file})" if os.path.exists(cfg.stop_file) else None
    t0 = time.time()
    told = False
    need = module == HEAVY or time.time() - _BUSY["t"] >= BUSY_RECHECK_S
    while need:
        hits = other_heavy_runs({os.getpid()})
        _BUSY["t"] = time.time()
        if not hits:
            break
        waited = time.time() - t0
        if waited >= cfg.busy_max_wait:
            return f"another test_incentive_mm run was still going after {waited / 60:.0f} min: {hits[0][:160]}"
        if not told:
            say(f"  waiting: another test_incentive_mm run is going ({hits[0][:120]})")
            told = True
        time.sleep(30)
        if _stopped():
            return _stopped()
    t1 = time.time()
    told = False
    while True:
        mb = avail_mb()
        if mb >= cfg.ram_floor:
            return None
        waited = time.time() - t1
        if waited >= cfg.ram_max_wait:
            return f"free RAM stayed under {cfg.ram_floor:.0f} MB for {waited / 60:.0f} min (last {mb:.0f} MB)"
        if not told:
            say(f"  waiting: {mb:.0f} MB of RAM free, under {cfg.ram_floor:.0f} MB")
            told = True
        time.sleep(15)
        if _stopped():
            return _stopped()


# ---------------------------------------------------------------- the lock
def take_lock(path: str) -> bool:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            info = _load_json(path, {}) or {}
            try:
                age = time.time() - float(info.get("t") or 0)
            except (TypeError, ValueError):
                age = LOCK_STALE_S
            if pid_alive(info.get("pid")) and age < LOCK_STALE_S:
                return False
            try:
                os.remove(path)
            except OSError:
                return False
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"pid": os.getpid(), "t": time.time(), "at": iso(time.time())}, fh)
        return True
    return False


def release_lock(path: str) -> None:
    info = _load_json(path, {}) or {}
    if info.get("pid") == os.getpid():
        try:
            os.remove(path)
        except OSError:
            pass


# ---------------------------------------------------------------- the copy
def git(args: List[str], cwd: str, timeout: float = 900) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
                       creationflags=_GIT_CF)
    if p.returncode:
        raise RuntimeError(f"git {' '.join(args[:4])}: rc {p.returncode}: "
                           f"{(p.stderr or p.stdout or '').strip()[-400:]}")
    return p.stdout.strip()


def prepare_copy(repo: str, rev: str, work_root: str, run_id: str,
                 say: Callable[[str], None]) -> Tuple[str, str, List[str]]:
    """Clone `repo` (--shared: the live objects are read, never written or linked) into
    WORK_ROOT/<run_id>-<sha>, check `rev` out detached, and drop the remote. First it
    deletes the copies earlier sweeps left: only folders named like one. Returns (copy,
    sha, deleted)."""
    if is_inside(work_root, LIVE_REPO) or is_inside(work_root, repo):
        raise RuntimeError(f"the work folder {work_root} must be outside the live tree and the repo")
    sha = git(["rev-parse", "--verify", f"{rev}^{{commit}}"], repo)
    common = git(["rev-parse", "--path-format=absolute", "--git-common-dir"], repo)
    crlf = subprocess.run(["git", "config", "--get", "core.autocrlf"], cwd=repo, capture_output=True,
                          text=True, creationflags=_GIT_CF).stdout.strip()
    os.makedirs(work_root, exist_ok=True)
    deleted = []
    for name in sorted(os.listdir(work_root)):
        p = os.path.join(work_root, name)
        if _COPY_NAME.match(name) and os.path.isdir(p):
            rmtree(p)
            deleted.append(p)
            say(f"retention: deleted the work copy an earlier sweep left, {p}")
    dest = os.path.join(work_root, f"{run_id}-{sha[:10]}")
    extra = ["-c", f"core.autocrlf={crlf}"] if crlf else []
    git(["clone", "--quiet", "--shared", "--no-checkout", *extra, common, dest], work_root)
    git(["-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", sha], dest)
    git(["remote", "remove", "origin"], dest)
    return dest, sha, deleted


# ------------------------------------------------- imm_test_sandbox.install() first
NEW_INSTALL = ("imm_test_sandbox.install()  # clock sweep copy: before any KL import, so no "
               "import-time loader reads the live run-logs")


def _flat(body):
    for node in body:
        yield node
        if isinstance(node, (ast.If, ast.With)):
            yield from _flat(node.body)
            yield from _flat(getattr(node, "orelse", []) or [])
        elif isinstance(node, ast.Try):
            for part in (node.body, *[h.body for h in node.handlers], node.orelse, node.finalbody):
                yield from _flat(part)


def _kl_names(node) -> List[str]:
    if isinstance(node, ast.Import):
        return [a.name.split(".")[0] for a in node.names]
    if isinstance(node, ast.ImportFrom) and node.module and not node.level:
        return [node.module.split(".")[0]]
    return []


def _is_install(node) -> bool:
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        fn = node.value.func
        return isinstance(fn, ast.Attribute) and fn.attr == "install" \
            and isinstance(fn.value, ast.Name) and fn.value.id == "imm_test_sandbox"
    return False


def sandbox_first(copy: str, dry: bool = False) -> List[dict]:
    """In each test module of `copy` that imports KL code before imm_test_sandbox.install(),
    move `import imm_test_sandbox` and an install() call to just before its first KL import.
    A no-argument install() line is moved. An install(imm) line stays where it is (it sweeps
    the bot it was handed), and an install() is added first. Each file keeps its newline
    style and must still parse. Returns one row per module changed or skipped."""
    mods = {os.path.splitext(os.path.basename(f))[0] for f in glob.glob(os.path.join(copy, "*.py"))}
    out = []
    for path in sorted(glob.glob(os.path.join(copy, "test_*.py"))):
        name = os.path.basename(path)
        try:
            with open(path, "rb") as fh:
                raw = fh.read().decode("utf-8")
            tree = ast.parse(raw)
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as x:
            out.append({"module": name, "action": "skipped", "why": f"{type(x).__name__}: {x}"[:200]})
            continue
        nl = "\r\n" if "\r\n" in raw else "\n"
        first_kl = sb_node = inst_node = None
        for node in _flat(tree.body):
            if _is_install(node):
                inst_node = node
                break
            for nm in _kl_names(node):
                if nm == "imm_test_sandbox":
                    sb_node = sb_node or node
                elif nm in mods and first_kl is None:
                    first_kl = node
        if first_kl is None:
            continue                                   # install() already comes first, or no KL import
        if inst_node is None or first_kl.col_offset != 0:
            out.append({"module": name, "action": "skipped",
                        "why": "no module-level install() after its first KL import"})
            continue
        lines = raw.split(nl)
        ins_txt = lines[inst_node.lineno - 1]
        if not re.fullmatch(r"imm_test_sandbox\.install\(([\w.]*)\)\s*(#.*)?", ins_txt):
            out.append({"module": name, "action": "skipped", "why": f"install line not plain: {ins_txt[:80]}"})
            continue
        no_arg = ins_txt.startswith("imm_test_sandbox.install()")
        head, drop = [], set()
        if sb_node is None or sb_node.lineno > first_kl.lineno:
            sb_txt = lines[sb_node.lineno - 1] if sb_node is not None else ""
            if sb_node is None or sb_node.col_offset != 0 or not sb_txt.startswith("import imm_test_sandbox"):
                out.append({"module": name, "action": "skipped", "why": "its import of imm_test_sandbox is not plain"})
                continue
            head.append(sb_txt)
            drop.add(sb_node.lineno)
        head.append(NEW_INSTALL)
        if no_arg:
            drop.add(inst_node.lineno)
        new_lines = []
        for i, ln in enumerate(lines, 1):
            if i == first_kl.lineno:
                new_lines += head
            if i not in drop:
                new_lines.append(ln)
        new = nl.join(new_lines)
        try:
            ast.parse(new)
        except SyntaxError as x:
            out.append({"module": name, "action": "skipped", "why": f"would not parse: {x}"[:200]})
            continue
        if not dry:
            with open(path, "wb") as fh:
                fh.write(new.encode("utf-8"))
        out.append({"module": name, "action": "moved" if no_arg else "added", "line": first_kl.lineno})
    return out


# ---------------------------------------------------------------- one run
def self_modules() -> Tuple[str, ...]:
    """The modules that run plainly only: SELF_MODULES, or CLOCK_SWEEP_SELF_MODULES
    (comma-separated) where it is set, and none where it is set but empty."""
    v = os.environ.get("CLOCK_SWEEP_SELF_MODULES")
    return SELF_MODULES if v is None else tuple(m.strip() for m in v.split(",") if m.strip())


def own_shift_days() -> float:
    """The days this process's own clock is shifted: the harness's SHIFT_DAYS when this
    process runs under it (a sweep inside a swept test module), else 0."""
    sc = sys.modules.get("sitecustomize")
    try:
        return float(getattr(sc, "SHIFT_DAYS", 0.0)) if getattr(sc, "ACTIVE", False) else 0.0
    except (TypeError, ValueError):
        return 0.0


def child_env(shift: Optional[float]) -> dict:
    """The environment of one test run: the harness on PYTHONPATH with CLOCK_SHIFT_DAYS, or,
    for a plain run (shift None), neither. Every other PYTHONPATH entry stays: the box's
    tasks put the user site-packages there. A sweep that itself runs under the harness hands
    its own shift on as CLOCK_SHIFT_BASE_DAYS, so its children count their shift from the
    "now" it sees (the harness's docstring: A SWEEP INSIDE A SHIFTED RUN)."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    own = own_shift_days()
    for k in ("CLOCK_SHIFT_DAYS", "CLOCK_SHIFT_BASE_DAYS", "CLOCK_SWEEP_SKIP"):
        env.pop(k, None)
    site = os.path.normcase(os.path.abspath(SITE))
    parts = [p for p in (env.get("PYTHONPATH") or "").split(os.pathsep)
             if p and os.path.normcase(os.path.abspath(p)) != site]
    if shift is not None:
        env["CLOCK_SHIFT_DAYS"] = repr(float(shift))
        if own:
            env["CLOCK_SHIFT_BASE_DAYS"] = repr(own)
        parts.insert(0, SITE)
    if parts:
        env["PYTHONPATH"] = os.pathsep.join(parts)
    else:
        env.pop("PYTHONPATH", None)
    return env


_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
# a failure header only right under unittest's own "=" * 70 line, so a log line of the
# code under test ("ERROR: fetch (timeout)") is never read as a failing test
_HEAD = re.compile(r"^={70}\n(FAIL|ERROR|UNEXPECTED SUCCESS): (\S+) \(([^)\n]*)\)", re.M)
_BLOCK_END = re.compile(r"^(?:={50,}\s*$|Ran \d+ tests? in )", re.M)
_FIXTURES = {"setUpClass", "tearDownClass", "setUpModule", "tearDownModule"}


def test_id(name: str, paren: str) -> str:
    """The runnable id of a unittest failure header 'FAIL: name (paren)'."""
    if paren.startswith("unittest.loader._FailedTest"):
        return name                                  # the module failed to import
    if name in _FIXTURES:
        return paren                                 # setUpClass (mod.Class), setUpModule (mod)
    if paren == name or paren.endswith("." + name):
        return paren                                 # 3.11+: (mod.Class.test)
    return f"{paren}.{name}"                         # before 3.11: (mod.Class)


def parse_unittest(txt: str) -> dict:
    ran = _RAN.findall(txt)
    failed: Dict[str, dict] = {}
    for m in _HEAD.finditer(txt):
        nxt = _BLOCK_END.search(txt, m.end())
        block = txt[m.end(): nxt.start() if nxt else len(txt)]
        lines = [ln.strip() for ln in block.splitlines()
                 if ln.strip() and not re.fullmatch(r"-{20,}", ln.strip())]
        failed.setdefault(test_id(m.group(2), m.group(3)),
                          {"kind": m.group(1), "detail": (lines[-1] if lines else "")[:300]})
    tail = txt[-4000:]
    status = ("OK" if re.search(r"^OK\b", tail, re.M) else
              "FAILED" if re.search(r"^FAILED \(", tail, re.M) else
              "NO TESTS RAN" if "NO TESTS RAN" in tail else None)
    refused = sorted(set(re.findall(r"^\[clock-sweep\] REFUSED (.+?)\s*$", txt, re.M)))
    net = sorted(set(re.findall(r"^\[clock-sweep\] net connect (\S+)", txt, re.M)))
    return {"ran": int(ran[-1]) if ran else None, "failed": failed, "status": status,
            "no_tests": status == "NO TESTS RAN", "refused": refused[:20], "net": net[:20]}


def run_unittest(copy: str, targets: List[str], shift: Optional[float], log_path: str,
                 cfg: "Config") -> dict:
    """`python -m unittest <targets>` in `copy` at `shift` days (None: a plain run), below
    normal priority and with no window. Its output goes to log_path. On a timeout the
    process tree is killed."""
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    t0 = time.time()
    rc = None
    with open(log_path, "wb") as fh:
        try:
            p = subprocess.Popen([cfg.python, "-m", "unittest", *targets], cwd=copy, env=child_env(shift),
                                 stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT,
                                 creationflags=_CF)
        except OSError as x:
            fh.write(f"[clock-sweep] could not start: {x}\n".encode("utf-8"))
            rc = "start-failed"
        else:
            try:
                rc = p.wait(timeout=cfg.timeout)
            except subprocess.TimeoutExpired:
                kill_tree(p.pid)
                try:
                    p.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    pass
                rc = "timeout"
    secs = time.time() - t0
    with open(log_path, encoding="utf-8", errors="replace") as fh:
        out = parse_unittest(fh.read())
    out.update(rc=rc, t0=t0, secs=round(secs, 1), shift=shift, targets=list(targets), log=log_path)
    return out


def failing(r: Optional[dict]) -> bool:
    return bool(r) and r.get("rc") != 0 and not r.get("no_tests")


def crashed(r: Optional[dict]) -> bool:
    """Failing with no test failure parsed: a timeout, a crash, an error outside any test."""
    return failing(r) and not r.get("failed")


def covers(failed: dict, tid: str) -> bool:
    """A failure of `tid`, or of its class or module (setUpClass, an import error)."""
    return any(f == tid or tid.startswith(f + ".") for f in (failed or {}))


def classify(module: str, shift_runs: Dict[float, dict], base: Optional[dict],
             plain: Optional[dict]) -> dict:
    """Sorts one module's failures:
    - red_today: the plain run (no harness, today's date) fails it;
    - harness_only: it passes plainly and fails under the harness at +0;
    - candidates: it fails at a shift and passes at +0 and plainly (the confirm run
      decides);
    - incomplete: the +0 or plain run crashed, so today's result is unknown;
    - crash_shifts: shifts whose run crashed while +0 and plain passed;
    - self_test: the module itself when it is one of the sweep's own (self_modules). Only
      its plain run is there, so its failures can only be red_today."""
    fail_at: Dict[str, List[float]] = defaultdict(list)
    detail: Dict[str, str] = {}
    for s in sorted(shift_runs):
        for tid, info in (shift_runs[s].get("failed") or {}).items():
            fail_at[tid].append(s)
            detail.setdefault(tid, info.get("detail") or "")
    base_f = (base or {}).get("failed") or {}
    plain_f = (plain or {}).get("failed") or {}
    out = {"red_today": {}, "harness_only": {}, "candidates": {}, "incomplete": {}, "crash_shifts": [],
           "self_test": {}}
    if module in self_modules():
        out["self_test"][module] = {"rc": (plain or {}).get("rc"), "ran": (plain or {}).get("ran"),
                                    "why": "the sweep's own tests: run plainly at today's date, never shifted"}
    for tid in sorted(set(fail_at) | set(base_f) | set(plain_f)):
        row = {"fails_at": fail_at.get(tid, [])}
        if covers(plain_f, tid):
            out["red_today"][tid] = dict(row, detail=(plain_f.get(tid) or {}).get("detail") or detail.get(tid, ""))
        elif covers(base_f, tid):
            out["harness_only"][tid] = dict(row, detail=(base_f.get(tid) or {}).get("detail") or detail.get(tid, ""))
        elif crashed(plain) or crashed(base):
            out["incomplete"][tid] = dict(row, detail=detail.get(tid, ""),
                                          why="the module's +0 or plain run crashed, so today's result is unknown")
        else:
            out["candidates"][tid] = dict(row, first=min(fail_at[tid]), detail=detail.get(tid, ""))

    def _crash(r):
        return f"the module's run ended rc {r.get('rc')} with no test result (a timeout or a crash)"
    if crashed(plain):
        out["red_today"].setdefault(module, {"fails_at": [], "detail": _crash(plain)})
    elif crashed(base):
        out["harness_only"].setdefault(module, {"fails_at": [], "detail": _crash(base)})
    else:
        out["crash_shifts"] = [s for s in sorted(shift_runs) if crashed(shift_runs[s])]
    return out


# ---------------------------------------------------------------- the harness probe
_PROBE = r"""
import datetime, json, os, sys, time
import sitecustomize as sc
real = time.time.__wrapped__()
out = {"site": os.path.normcase(os.path.abspath(sc.__file__)), "active": getattr(sc, "ACTIVE", False),
       "shift_days": sc.SHIFT_DAYS, "time_s": time.time() - real,
       "now_s": datetime.datetime.now(datetime.timezone.utc).timestamp() - real,
       "today": datetime.date.today().isoformat(), "priority": getattr(sc, "PRIORITY_SET", None)}
try:
    sys.audit("open", os.path.join(sys.argv[1], "clock_sweep_probe.txt"), "w", 0)
    out["guard"] = False
except PermissionError:
    out["guard"] = True
print("PROBE " + json.dumps(out))
"""


def probe_harness(copy: str, cfg: "Config", shift: float = 7.0) -> dict:
    """A child at `shift` must load this folder's sitecustomize, see the clock moved by
    the shift, and have a live write refused. The probe only raises the audit event, so
    it touches nothing."""
    try:
        p = subprocess.run([cfg.python, "-c", _PROBE, LIVE_REPO], cwd=copy, env=child_env(shift),
                           capture_output=True, text=True, timeout=180, creationflags=_CF)
        stdout, stderr, rc = p.stdout or "", p.stderr or "", p.returncode
    except (OSError, subprocess.SubprocessError) as x:
        stdout, stderr, rc = "", str(x), None
    m = re.search(r"^PROBE (.+)$", stdout, re.M)
    try:
        res = json.loads(m.group(1)) if m else {}
    except ValueError:
        res = {}
    want = os.path.normcase(os.path.abspath(os.path.join(SITE, "sitecustomize.py")))
    why = []
    if not res:
        why.append(f"no probe output (rc {rc}): {stderr.strip()[-300:]}")
    else:
        if res.get("site") != want:
            why.append(f"sitecustomize loaded from {res.get('site')}, not {want}")
        moved = shift + own_shift_days()      # from the real clock: this process's own shift comes too
        for k in ("time_s", "now_s"):
            if abs(float(res.get(k) or 0) - moved * 86400) > 120:
                why.append(f"{k} moved {float(res.get(k) or 0) / 86400:.3f} days, not {moved:g}")
        if not res.get("guard"):
            why.append("the guard let a live write through")
    return dict(res, ok=not why, why=why)


# ---------------------------------------------------------------- the sweep
class Config:
    def __init__(self, repo: str = REPO, rev: str = "main", shifts=SHIFTS, modules=None,
                 report: str = DEFAULT_REPORT, logs_root: str = DEFAULT_LOGS, work_root: str = DEFAULT_WORK,
                 keep: bool = False, bisect: bool = True, timeout: float = RUN_TIMEOUT_S,
                 ram_floor: float = RAM_FLOOR_MB, ram_max_wait: float = RAM_MAX_WAIT_S,
                 busy_max_wait: float = BUSY_MAX_WAIT_S, python: Optional[str] = None,
                 keep_runs: int = KEEP_RUNS, bisect_max: int = BISECT_MAX_RUNS):
        self.repo, self.rev = repo, rev
        self.shifts = tuple(float(s) for s in shifts)
        self.modules = list(modules) if modules else None
        self.report, self.logs_root, self.work_root = report, logs_root, work_root
        self.keep, self.bisect, self.timeout = keep, bisect, timeout
        self.ram_floor, self.ram_max_wait, self.busy_max_wait = ram_floor, ram_max_wait, busy_max_wait
        self.python = python or sys.executable
        self.keep_runs, self.bisect_max = keep_runs, bisect_max
        self.stop_file = os.path.join(logs_root, "STOP")
        self.lock_file = os.path.join(logs_root, "sweep.lock")


def list_modules(copy: str, only: Optional[List[str]] = None) -> List[str]:
    """Every test_*.py module of the copy by name, test_incentive_mm first (the longest)."""
    found = sorted(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(copy, "test_*.py")))
    if only:
        missing = [m for m in only if m not in found]
        if missing:
            raise RuntimeError(f"no such test module in the copy: {', '.join(missing)}")
        found = list(dict.fromkeys(only))
    return sorted(found, key=lambda m: (m != HEAVY, m))


def prune_logs(logs_root: str, keep: int, say: Callable[[str], None]) -> List[str]:
    """Keep the newest `keep` sweeps' log folders and delete the rest. Only folders named
    like a run id are touched."""
    try:
        runs = sorted(d for d in os.listdir(logs_root)
                      if _RUN_ID.match(d) and os.path.isdir(os.path.join(logs_root, d)))
    except OSError:
        return []
    gone = runs[:-keep] if keep > 0 else runs
    for d in gone:
        rmtree(os.path.join(logs_root, d))
        say(f"retention: deleted the logs of sweep {d} (the newest {keep} are kept)")
    return gone


def summary(rep: dict) -> str:
    shifts = "/".join(f"{s:+g}d" for s in rep.get("shifts") or [])
    bombs = rep.get("bombs") or []
    head = (f"{rep.get('status')}: {rep.get('modules_done', 0)}/{rep.get('modules_total', 0)} modules "
            f"at {shifts}")
    b = f"{len(bombs)} bomb(s)"
    if bombs:
        b += " (" + "; ".join(f"{x['test']} trips by {(x.get('trips_by') or '?')[:16]}" for x in bombs[:3]) + ")"
    parts = [head, b, f"{len(rep.get('red_today') or [])} red today",
             f"{len(rep.get('harness_only') or [])} harness-only",
             f"{len(rep.get('unconfirmed') or [])} unconfirmed",
             f"{len(rep.get('incomplete') or [])} incomplete"]
    if rep.get("self_test"):
        parts.append(f"{len(rep['self_test'])} self-test (plain run only)")
    if rep.get("secs") is not None:
        parts.append(f"{rep['secs'] / 60:.0f} min")
    if rep.get("stop_reason"):
        parts.append(f"stopped: {rep['stop_reason']}")
    if rep.get("error"):
        parts.append(f"error: {str(rep['error']).strip().splitlines()[-1][:160]}")
    return "; ".join(parts)


class Sweep:
    def __init__(self, cfg: Config, say: Optional[Callable[[str], None]] = None):
        self.cfg = cfg
        self.t0 = time.time()
        self.run_id = datetime.fromtimestamp(self.t0, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.logs = os.path.join(cfg.logs_root, self.run_id)
        self._say = say or (lambda s: print(s, flush=True))
        self.copy: Optional[str] = None
        self.bisect_runs = 0
        self.rep = {
            "version": 1, "kind": "clock_sweep", "run_id": self.run_id, "started_at": iso(self.t0),
            "ended_at": None, "status": "running", "stop_reason": None, "error": None,
            "repo": cfg.repo, "rev": cfg.rev, "sha": None, "shifts": list(cfg.shifts),
            "python": cfg.python, "ram_floor_mb": cfg.ram_floor, "logs": self.logs, "copy": None,
            "modules_total": 0, "modules_done": 0, "not_run": [], "sandbox_first": {}, "probe": None,
            "bombs": [], "red_today": [], "harness_only": [], "unconfirmed": [], "incomplete": [],
            "self_test": [], "net": {}, "refused": {}, "retention": [], "summary": "", "secs": None, "runs": []}

    def say(self, s: str) -> None:
        line = f"{datetime.now(timezone.utc):%H:%M:%SZ} {s}"
        self._say(line)
        try:
            os.makedirs(self.logs, exist_ok=True)
            with open(os.path.join(self.logs, "sweep.log"), "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    # ---- one run, gated
    def run(self, module: str, targets: List[str], kind: str, shift: Optional[float]) -> dict:
        if os.path.exists(self.cfg.stop_file):
            raise Stop(f"the STOP file is there ({self.cfg.stop_file})")
        why = wait_turn(module, self.cfg, self.say)
        if why:
            raise Stop(why)
        ram = avail_mb()
        n = len(self.rep["runs"]) + 1
        tag = "plain" if shift is None else f"{shift:+g}"
        log = os.path.join(self.logs, f"{n:04d}-{module}.{kind}{tag}.log")
        r = run_unittest(self.copy, targets, shift, log, self.cfg)
        sim = r["t0"] + (shift or 0.0) * 86400
        self.rep["runs"].append({
            "module": module, "kind": kind, "shift": shift, "targets": targets if targets != [module] else None,
            "rc": r["rc"], "ran": r["ran"], "failed": sorted(r["failed"]), "secs": r["secs"],
            "at": iso(r["t0"]), "sim_at": iso(sim), "ram_mb": None if ram == float("inf") else round(ram),
            "log": os.path.basename(log)})
        r["sim"] = sim
        for key in ("net", "refused"):
            if r[key]:
                seen = self.rep[key].setdefault(module, [])
                seen.extend(x for x in r[key] if x not in seen)
        self.say(f"  {module} {kind} {fmt_shift(shift)}: rc={r['rc']} ran={r['ran']} "
                 f"failing={len(r['failed'])} {r['secs']:.0f}s"
                 + (f" net={','.join(r['net'][:3])}" if r["net"] else "")
                 + (f" REFUSED={len(r['refused'])}" if r["refused"] else ""))
        return r

    # ---- one module
    def do_module(self, mod: str) -> None:
        own = mod in self_modules()                    # the sweep's own tests: the plain run only
        shift_runs = {} if own else {s: self.run(mod, [mod], "shift", s) for s in self.cfg.shifts}
        if not own and not any(failing(r) for r in shift_runs.values()):
            return
        base = None if own else self.run(mod, [mod], "base", 0.0)
        plain = self.run(mod, [mod], "plain", None)
        cl = classify(mod, shift_runs, base, plain)
        for key in ("red_today", "harness_only", "incomplete", "self_test"):
            for tid, x in cl[key].items():
                self.rep[key].append(dict({"test": tid, "module": mod}, **x))
        by_first: Dict[float, List[str]] = defaultdict(list)
        for tid, c in cl["candidates"].items():
            by_first[c["first"]].append(tid)
        for s, tids in sorted(by_first.items()):
            r = self.run(mod, tids, "confirm", s)
            for tid in tids:
                c = cl["candidates"][tid]
                if crashed(r):
                    self.rep["unconfirmed"].append({
                        "test": tid, "module": mod, "shift": s, "fails_at": c["fails_at"], "detail": c["detail"],
                        "why": f"the confirm run ended rc {r['rc']} with no test result"})
                elif covers(r["failed"], tid):
                    self._bomb(mod, tid, c["first"], c["fails_at"], c["detail"] or
                               (r["failed"].get(tid) or {}).get("detail", ""), base, shift_runs)
                else:
                    self.rep["unconfirmed"].append({
                        "test": tid, "module": mod, "shift": s, "fails_at": c["fails_at"], "detail": c["detail"],
                        "why": "it passed when re-run alone at the same shift (a flake or an order dependency)"})
        if cl["crash_shifts"]:
            s = cl["crash_shifts"][0]
            r = self.run(mod, [mod], "confirm", s)
            if crashed(r):
                self._bomb(mod, mod, s, cl["crash_shifts"],
                           f"the module's run ends rc {r['rc']} with no test result at {s:+g}d "
                           f"(a timeout or a crash) and passes at +0", base, shift_runs, crash=True)
            else:
                self.rep["unconfirmed"].append({
                    "test": mod, "module": mod, "shift": s, "fails_at": cl["crash_shifts"], "detail": "",
                    "why": "the module's run crashed once at this shift and ran clean on the re-run"})

    def _bomb(self, mod: str, tid: str, first: float, fails_at: List[float], detail: str,
              base: dict, shift_runs: Dict[float, dict], crash: bool = False) -> None:
        passes = [(0.0, base["sim"])] + [(s, shift_runs[s]["sim"]) for s in self.cfg.shifts
                                        if s < first and s in shift_runs and not crashed(shift_runs[s])]
        lo, lo_sim = max(passes)
        self.rep["bombs"].append({
            "test": tid, "module": mod, "last_pass_shift": lo, "first_fail_shift": first,
            "fails_at": fails_at, "_after": lo_sim, "_by": shift_runs[first]["sim"],
            "bisected": first - lo < 2, "crash": crash, "detail": detail})

    # ---- bisect each bomb to the day
    def bisect_all(self) -> None:
        for b in sorted(self.rep["bombs"], key=lambda x: x["_by"]):
            lo, hi = b["last_pass_shift"], b["first_fail_shift"]
            if hi - lo < 2:
                continue
            if b["test"] == b["module"] == HEAVY:
                b["bisect_note"] = "not bisected: every step would be a whole test_incentive_mm run"
                continue
            while hi - lo >= 2:
                if self.bisect_runs >= self.cfg.bisect_max:
                    b["bisect_note"] = f"bisect budget ({self.cfg.bisect_max} runs) spent"
                    break
                mid = lo + math.floor((hi - lo) / 2)
                try:
                    r = self.run(b["module"], [b["test"]], "bisect", mid)
                except Stop as x:
                    b["bisect_note"] = f"bisect stopped: {x}"
                    break
                self.bisect_runs += 1
                if crashed(r) and not b.get("crash"):
                    b["bisect_note"] = f"a bisect run at {mid:+g}d ended rc {r['rc']} with no test result"
                    break
                if (crashed(r) if b.get("crash") else failing(r)):
                    hi, b["_by"] = mid, r["sim"]
                else:
                    lo, b["_after"] = mid, r["sim"]
            b["last_pass_shift"], b["first_fail_shift"] = lo, hi
            b["bisected"] = hi - lo < 2

    def progress(self) -> None:
        try:
            write_json_atomic(os.path.join(self.logs, "progress.json"), self.rep)
        except OSError:
            pass

    # ---- the whole run
    def go(self) -> None:
        cfg = self.cfg
        os.makedirs(self.logs, exist_ok=True)
        if os.path.exists(cfg.stop_file):
            raise Stop(f"the STOP file is there ({cfg.stop_file})")
        self.say(f"clock sweep {self.run_id}: {cfg.repo} {cfg.rev}, shifts "
                 + ", ".join(f"{s:+g}d" for s in cfg.shifts))
        self.copy, sha, deleted = prepare_copy(cfg.repo, cfg.rev, cfg.work_root, self.run_id, self.say)
        self.rep.update(sha=sha, copy=self.copy)
        self.rep["retention"] += [f"deleted the work copy {p}" for p in deleted]
        self.say(f"copy {self.copy} at {sha[:10]}")
        sf = sandbox_first(self.copy)
        self.rep["sandbox_first"] = {
            "changed": sum(1 for x in sf if x["action"] in ("moved", "added")),
            "skipped": [x for x in sf if x["action"] == "skipped"]}
        self.say(f"sandbox_first: install() moved up in {self.rep['sandbox_first']['changed']} test modules"
                 + (f", {len(self.rep['sandbox_first']['skipped'])} skipped" if self.rep["sandbox_first"]["skipped"]
                    else ""))
        probe = probe_harness(self.copy, cfg, cfg.shifts[0] if cfg.shifts else 7.0)
        self.rep["probe"] = probe
        if not probe["ok"]:
            raise RuntimeError("the harness probe failed: " + "; ".join(probe["why"]))
        self.say(f"harness probe ok: {probe.get('today')} at {probe.get('shift_days'):+g}d, guard on")
        mods = list_modules(self.copy, cfg.modules)
        self.rep["modules_total"] = len(mods)
        for i, mod in enumerate(mods, 1):
            self.say(f"[{i}/{len(mods)}] {mod}")
            try:
                self.do_module(mod)
            except Stop:
                self.rep["not_run"] = mods[i - 1:]
                raise
            self.rep["modules_done"] = i
            if i % 10 == 0:
                self.progress()
        if cfg.bisect:
            self.bisect_all()

    def finish(self, status: str, stop_reason: Optional[str] = None, error: Optional[str] = None) -> dict:
        rep = self.rep
        now = time.time()
        rep.update(status=status, stop_reason=stop_reason, error=error, ended_at=iso(now),
                   secs=round(now - self.t0))
        rep["bombs"].sort(key=lambda b: b.get("_by") or 0)
        for b in rep["bombs"]:
            b["trips_after"] = iso(b.pop("_after", None))
            b["trips_by"] = iso(b.pop("_by", None))
        rep["summary"] = summary(rep)
        return rep


def run_sweep(cfg: Config, say: Optional[Callable[[str], None]] = None) -> dict:
    """One sweep, start to finish: the report is written (and the log line appended) unless
    another sweep holds the lock."""
    out = say or (lambda s: print(s, flush=True))
    os.makedirs(cfg.logs_root, exist_ok=True)
    if not take_lock(cfg.lock_file):
        out(f"another clock sweep holds {cfg.lock_file}: not starting")
        return {"status": "refused", "summary": f"refused: another sweep holds {cfg.lock_file}"}
    sw = Sweep(cfg, say)
    try:
        try:
            sw.go()
            sw.finish("complete")
        except Stop as x:
            sw.finish("stopped", stop_reason=str(x))
        except Exception:  # noqa: BLE001 -- the report says what broke
            sw.finish("failed", error=traceback.format_exc()[-2000:])
        finally:
            if sw.copy and not cfg.keep:
                try:
                    rmtree(sw.copy)
                    sw.rep["retention"].append(f"deleted this sweep's work copy {sw.copy}")
                except OSError as x:
                    sw.say(f"could not delete the work copy {sw.copy}: {x}")
        sw.rep["retention"] += [f"deleted the logs of sweep {d}"
                                for d in prune_logs(cfg.logs_root, cfg.keep_runs, sw.say)]
        write_json_atomic(cfg.report, sw.rep)
        line = {k: sw.rep.get(k) for k in ("run_id", "started_at", "ended_at", "status", "stop_reason", "sha",
                                           "shifts", "modules_total", "modules_done", "secs")}
        line.update(bombs=[b["test"] for b in sw.rep["bombs"]],
                    **{k: len(sw.rep[k]) for k in ("red_today", "harness_only", "unconfirmed", "incomplete")},
                    summary=sw.rep["summary"])
        with open(os.path.join(os.path.dirname(os.path.abspath(cfg.report)), LOG_NAME), "a",
                  encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
        try:
            os.remove(os.path.join(sw.logs, "progress.json"))
        except OSError:
            pass
        sw.say(f"report {cfg.report}: {sw.rep['summary']}")
        return sw.rep
    finally:
        release_lock(cfg.lock_file)


# ---------------------------------------------------------------- bisect by hand
def bisect_test(cfg: Config, test: str, lo: float, hi: float,
                say: Optional[Callable[[str], None]] = None) -> int:
    """Find the day one test trips: it must pass at `lo` days and fail at `hi` days, then
    whole days are bisected. Runs in a fresh copy of cfg.rev, like the sweep."""
    out = say or (lambda s: print(s, flush=True))
    if not take_lock(cfg.lock_file):
        out(f"a clock sweep holds {cfg.lock_file}: not starting")
        return 2
    sw = Sweep(cfg, say)
    try:
        sw.copy, sha, _ = prepare_copy(cfg.repo, cfg.rev, cfg.work_root, sw.run_id, sw.say)
        sandbox_first(sw.copy)
        probe = probe_harness(sw.copy, cfg)
        if not probe["ok"]:
            sw.say("the harness probe failed: " + "; ".join(probe["why"]))
            return 3
        mod = test.split(".")[0]
        r_lo = sw.run(mod, [test], "bisect", lo)
        if failing(r_lo):
            sw.say(f"{test} FAILS at the low end ({lo:+g}d): not a bomb in this range")
            return 1
        r_hi = sw.run(mod, [test], "bisect", hi)
        if not failing(r_hi):
            sw.say(f"{test} PASSES at the high end ({hi:+g}d): no trip in this range")
            return 1
        b = {"test": test, "module": mod, "last_pass_shift": lo, "first_fail_shift": hi, "fails_at": [hi],
             "_after": r_lo["sim"], "_by": r_hi["sim"], "bisected": hi - lo < 2, "crash": False, "detail": ""}
        sw.rep["bombs"].append(b)
        sw.cfg.bisect_max = 10 ** 6
        sw.bisect_all()
        sw.say(f"{test} at {sha[:10]}: TRIPS after {iso(b['_after'])} (passes, {b['last_pass_shift']:+g}d) "
               f"and by {iso(b['_by'])} (fails, {b['first_fail_shift']:+g}d)")
        return 0
    except Stop as x:
        sw.say(f"stopped: {x}")
        return 3
    finally:
        if sw.copy and not cfg.keep:
            try:
                rmtree(sw.copy)
            except OSError:
                pass
        release_lock(cfg.lock_file)


def show(report: str) -> int:
    rep = _load_json(report)
    if not isinstance(rep, dict):
        print(f"no report at {report}")
        return 1
    print(f"{rep.get('run_id')} at {(rep.get('sha') or '')[:10]}: {rep.get('summary')}")
    for b in rep.get("bombs") or []:
        print(f"  BOMB {b['test']}: passes {b.get('trips_after')}, fails {b.get('trips_by')}"
              f" -- {b.get('detail', '')[:160]}")
    for key, label in (("red_today", "RED TODAY"), ("harness_only", "HARNESS ONLY"),
                       ("unconfirmed", "UNCONFIRMED"), ("incomplete", "INCOMPLETE"), ("self_test", "SELF TEST")):
        for x in rep.get(key) or []:
            print(f"  {label} {x['test']}: {x.get('why') or x.get('detail', '')}"[:220])
    for mod, hosts in sorted((rep.get("net") or {}).items()):
        print(f"  NET {mod}: {', '.join(hosts)}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m clock_sweep.sweep",
                                 description="The weekly clock-shift test sweep (see the module docstring).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="one sweep: every test module by name at each shift; writes the report")
    r.add_argument("--shifts", default=",".join(f"{s:g}" for s in SHIFTS), help="days, comma-separated")
    r.add_argument("--modules", default="", help="test modules, comma-separated (default: every test_*.py)")
    b = sub.add_parser("bisect", help="the day one test trips, between LO and HI days")
    b.add_argument("test", help="a runnable id, e.g. test_x.TestY.test_z")
    b.add_argument("lo", type=float)
    b.add_argument("hi", type=float)
    for p in (r, b):
        p.add_argument("--repo", default=REPO)
        p.add_argument("--rev", default="main")
        p.add_argument("--logs", default=DEFAULT_LOGS)
        p.add_argument("--work", default=DEFAULT_WORK)
        p.add_argument("--keep", action="store_true", help="keep the work copy")
        p.add_argument("--timeout", type=float, default=RUN_TIMEOUT_S)
        p.add_argument("--ram-floor", type=float, default=RAM_FLOOR_MB)
    r.add_argument("--report", default=DEFAULT_REPORT)
    r.add_argument("--no-bisect", action="store_true")
    s = sub.add_parser("show", help="print the last report")
    s.add_argument("--report", default=DEFAULT_REPORT)
    a = ap.parse_args(argv)
    if a.cmd == "show":
        return show(a.report)
    cfg = Config(repo=a.repo, rev=a.rev, logs_root=a.logs, work_root=a.work, keep=a.keep, timeout=a.timeout,
                 ram_floor=a.ram_floor,
                 **({"shifts": [float(x) for x in a.shifts.split(",") if x.strip()],
                     "modules": [m.strip() for m in a.modules.split(",") if m.strip()] or None,
                     "report": a.report, "bisect": not a.no_bisect} if a.cmd == "run" else {}))
    lower_priority()
    if a.cmd == "bisect":
        return bisect_test(cfg, a.test, a.lo, a.hi)
    rep = run_sweep(cfg)
    return {"complete": 0, "refused": 2}.get(rep.get("status"), 3)


if __name__ == "__main__":
    sys.exit(main())
