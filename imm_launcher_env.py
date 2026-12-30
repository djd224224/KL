#!/usr/bin/env python3
"""The live bot's environment, read the way its launcher builds it.

Every process that imports incentive_mm to model the live bot (the morning
emails, the dashboard, the wave and diag tools) has to apply this env FIRST:
incentive_mm reads its config at import. run_incentive_mm.ps1 hands the bot,
in this order (a later one wins):
  1. `$env:IMM_<NAME> = "<value>"` lines: PowerShell's own env, which the
     bot's cmd inherits (IMM_SUMMARY_EMAIL=0);
  2. the `set IMM_<NAME>=...&&` pairs on the cmd line that starts
     incentive_mm.py: IMM_POLL_SECS=$PollSecs, from the parameter's default
     ("10"; the code's own default is 90);
  3. `$ProbeEnv = "set NAME=VALUE&& ..."` (the live task passes -Probe);
  4. run-logs\\incentive-mm\\env_overrides.txt, Jack's size overrides by text
     (sms_inbox -> phone_actions): each `IMM_<NAME>_SIZE_MULT=<number>` line,
     appended to $ProbeEnv LAST, so it wins over the same name above.
     PowerShell's -match ignores case.
cmd's `set NAME=` (nothing after the =) REMOVES NAME, so an empty value is
None here: unset, not "".

Until 2026-11-30 seven copies of the parser (five mirrors, two readers) read
only (3): the emails modelled
snow days without IMM_SNOW_DAYS_SIZE_MULT=10 (the one override), at the code's
POLL_SECS of 90 (the bot runs 10; no model reads it), with IMM_FORCE_EVENTS
set to "" where the bot has it unset (Jack 2026-11-30: "Do this task here: Mirror env_overrides
size mults in the IMM emails").

The bot logs the env it started with in config_history (a row each run).
bot_record() reads the newest LIVE row and drift() compares this process's
env with it, so a launcher edit that is not live yet, or a new way the
launcher sets env, shows up instead of passing silently.

NEVER IN A TEST PROCESS (2026-12-07; Jack: "Do this task here", to "Test isolation:
new-programs test loads the live launcher env"). imm_quote_gaps, send_imm_digest,
imm_saturday_tracker, imm_why and imm_deploy_probe apply this env when they are
imported, so the 37 test modules that import them (or a module that does) ran the
bot's config on the box's live launcher: whatever $ProbeEnv held that day. On 12/07
test_send_imm_new_programs then test_imm_scan_graduates failed at night: the live
IMM_ASTEST_MLB_SERIES lists KXAAAGASMAXM, and a night-pilot member stands outside
its day blocks after 20:00 ET. imm_test_sandbox keeps a test off the live run-logs,
but the launcher is a repo file. So apply_launcher_env, with the sandbox installed,
reads the launcher and returns its env but puts nothing into os.environ: a test's
config is the code's defaults plus what the test sets. A child process a test
starts has no sandbox of its own: it would still apply the env.

Stdlib only: nothing here imports incentive_mm.
"""
from __future__ import annotations

import glob
import json
import os
import re
import sys
from typing import Dict, Iterable, MutableMapping, Optional, Tuple

REPO = os.path.dirname(os.path.abspath(__file__))
LAUNCHER_PATH = os.path.join(REPO, "run_incentive_mm.ps1")
# the live box's repo: incentive_mm's own STATUS_DIR default points there
LIVE_KL = r"C:\Users\jackd\Documents\KL"


def _runlogs() -> str:
    """The bot's run-logs/incentive-mm: beside this file on the box, else the
    live box's own. A worktree or scratch copy has no run-logs, and a check run
    from one must still see the overrides the live bot runs with."""
    here = os.path.join(REPO, "run-logs", "incentive-mm")
    if glob.glob(os.path.join(here, "config_history_*.jsonl")) or os.path.exists(
            os.path.join(here, "env_overrides.txt")):
        return here
    live = os.path.join(LIVE_KL, "run-logs", "incentive-mm")
    return live if os.path.isdir(live) else here


# the live bot's sinks (config_history), whatever IMM_STATUS_DIR this process has
LIVE_STATUS_DIR = _runlogs()
# the launcher's own path: Join-Path $Repo "run-logs\incentive-mm\env_overrides.txt"
OVERRIDES_PATH = os.path.join(LIVE_STATUS_DIR, "env_overrides.txt")
# names the bot has from outside its launcher that no model reads: left out of
# drift() (a URL from the user environment; the bot pings it, a mirror never does).
# THE MIRROR's wiring (2026-12-05: run_incentive_mm.ps1's Get-MirrorEnv) is not
# config either: it says which bot and where its files are, and a model of the
# live bot is always A, unguarded. A guarded A records IMM_SIBLING=b.
DRIFT_IGNORE = frozenset({"IMM_HEARTBEAT_URL", "IMM_INSTANCE", "IMM_SIBLING",
                          "IMM_SHARED_DIR"})
REDACTED = "<redacted>"

_ENV_LINE = re.compile(r'^\s*\$env:(IMM_[A-Za-z0-9_]+)\s*=\s*"([^"]*)"', re.M)
_PARAM = re.compile(r'^\s*\[(?:string|int)\]\s*\$(\w+)\s*=\s*"?([^",)\s]*)"?', re.M)
_PROBE = re.compile(r'\$ProbeEnv\s*\+?=\s*"(set [^"]*)"')
_SET_PAIR = re.compile(r"set ([A-Za-z_][A-Za-z0-9_]*)=([^&]*)&&")
# the launcher's line, verbatim; PowerShell's -match is case-insensitive
_OVERRIDE = re.compile(r"^\s*(IMM_[A-Z0-9_]+_SIZE_MULT)=([0-9]+(\.[0-9]+)?)\s*$", re.I)


def _read(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def overrides(path: Optional[str] = None) -> Dict[str, str]:
    """env_overrides.txt as the launcher takes it: {IMM_<NAME>_SIZE_MULT:
    number}, later lines winning; any other line is ignored, as there."""
    out: Dict[str, str] = {}
    text = _read(path or OVERRIDES_PATH)
    for ln in (text or "").splitlines():
        m = _OVERRIDE.match(ln)
        if m:
            out[m.group(1).upper()] = m.group(2)
    return out


def launcher_env(launcher_path: Optional[str] = None,
                 overrides_path: Optional[str] = None) -> Dict[str, Optional[str]]:
    """{name: value} as the live launcher hands them to the bot, in the order
    it applies them; None = unset (cmd's `set NAME=`). {} when the launcher
    cannot be read: the env overrides alone mean nothing without it."""
    text = _read(launcher_path or LAUNCHER_PATH)
    if text is None:
        return {}
    env: Dict[str, Optional[str]] = {}

    def put(name: str, val: str) -> None:
        name = name.upper()                 # Windows env names ignore case
        env.pop(name, None)                 # re-insert: the dict's order is the order applied
        env[name] = val if val != "" else None

    for m in _ENV_LINE.finditer(text):                      # 1. PowerShell's env
        put(m.group(1), m.group(2))
    params = {m.group(1): m.group(2) for m in _PARAM.finditer(text)}
    for ln in text.splitlines():                            # 2. the bot's cmd line
        if "cmd.exe /c" in ln and "incentive_mm.py" in ln:
            for name, val in _SET_PAIR.findall(ln):
                if not name.upper().startswith("IMM_"):
                    continue
                if val.startswith("$"):                     # a launcher parameter
                    if val[1:] not in params:
                        continue
                    val = params[val[1:]]
                put(name, val)
    for chunk in _PROBE.findall(text):                      # 3. $ProbeEnv
        for name, val in _SET_PAIR.findall(chunk):
            put(name, val)
    for name, val in overrides(overrides_path).items():     # 4. env_overrides.txt, last
        put(name, val)
    return env


def apply(env: Dict[str, Optional[str]], environ: Optional[MutableMapping[str, str]] = None,
          keep_existing: bool = False) -> Dict[str, Optional[str]]:
    """Put `env` into `environ` (default os.environ): a value sets its name,
    None removes it. keep_existing: a name this process already has keeps its
    value (the diag tools: a workflow's own IMM_STATUS_DIR wins). Returns what
    it applied."""
    environ = os.environ if environ is None else environ
    done: Dict[str, Optional[str]] = {}
    for name, val in env.items():
        if keep_existing and name in environ:
            continue
        if val is None:
            environ.pop(name, None)
        else:
            environ[name] = val
        done[name] = val
    return done


def in_test_sandbox() -> bool:
    """Is this a test process -- imm_test_sandbox installed? (No production module
    imports it; every test module installs it before its first KL import.)"""
    sb = sys.modules.get("imm_test_sandbox")
    return bool(sb is not None and getattr(sb, "installed", lambda: False)())


def apply_launcher_env(keep_existing: bool = False, launcher_path: Optional[str] = None,
                       overrides_path: Optional[str] = None) -> Dict[str, Optional[str]]:
    """launcher_env() put into os.environ; call it BEFORE importing incentive_mm.
    Returns the env. In a test process (in_test_sandbox) it returns the env and puts
    nothing into os.environ: a test never runs on the live launcher (2026-12-07)."""
    env = launcher_env(launcher_path, overrides_path)
    if in_test_sandbox():
        return dict(env)
    return apply(env, keep_existing=keep_existing)


# The bot's switches a TOOL must share with it (Jack 2026-12-30: "Yes", to moving
# the scan and pace tools to exact prices): the tools import incentive_mm in their
# own process, where a switch set in the launcher would read its default. One off
# switch for the bot and its tools: the launcher's value, unless the tool's own
# environment already sets the name.
REWARD_EST_KEYS = ("IMM_REWARD_EST_EXACT", "IMM_REWARD_EST_SUBCENT_TICK")


def apply_launcher_keys(names=REWARD_EST_KEYS, launcher_path: Optional[str] = None,
                        overrides_path: Optional[str] = None) -> Dict[str, Optional[str]]:
    """Put only `names` of launcher_env() into os.environ, a name this process
    already has keeping its value; call it BEFORE importing incentive_mm.
    Returns what it applied. Never raises (a tool runs on the defaults when the
    launcher cannot be read), and puts nothing in a test process."""
    try:
        env = launcher_env(launcher_path, overrides_path)
        want = {n.upper() for n in names}
        env = {k: v for k, v in env.items() if k in want and v is not None}
        if in_test_sandbox():
            return {}
        return apply(env, keep_existing=True)
    except Exception:  # noqa: BLE001
        return {}


def set_values(env: Dict[str, Optional[str]], prefix: str = "") -> Dict[str, str]:
    """The names the env sets (unset ones left out), optionally by prefix:
    what a reader that looks values up wants."""
    return {k: v for k, v in env.items() if v is not None and k.startswith(prefix)}


def bot_record(status_dir: Optional[str] = None,
               days: int = 14) -> Tuple[Optional[dict], Dict[str, str]]:
    """The env the running bot started with, from its own config_history:
    ({run_id, ts, path}, {IMM_<NAME>: value}) for the newest LIVE row in the
    newest `days` day files, redacted values left out; (None, {}) if none."""
    d = status_dir or LIVE_STATUS_DIR
    for path in sorted(glob.glob(os.path.join(d, "config_history_*.jsonl")))[-days:][::-1]:
        text = _read(path)
        for ln in reversed((text or "").splitlines()):
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(row, dict) or not str(row.get("mode") or "").startswith("LIVE"):
                continue
            cfg = row.get("config") if isinstance(row.get("config"), dict) else {}
            env = {k.upper(): str(v) for k, v in cfg.items()
                   if k.upper().startswith("IMM_") and v is not None and str(v) != REDACTED}
            return {"run_id": row.get("run_id"), "ts": row.get("ts"), "path": path}, env
    return None, {}


def drift(record: Dict[str, str], environ: Optional[MutableMapping[str, str]] = None,
          names: Iterable[str] = ()) -> Dict[str, Tuple[Optional[str], Optional[str]]]:
    """{name: (the bot's value, this process's)} for every IMM_ name where
    they differ (None = unset), over the record's names and `names` (the
    launcher env's), DRIFT_IGNORE left out. Empty = this process has the
    running bot's env."""
    environ = os.environ if environ is None else environ
    out: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
    for name in sorted(set(record) | {n.upper() for n in names}):
        if not name.startswith("IMM_") or name in DRIFT_IGNORE:
            continue
        bot, here = record.get(name), environ.get(name)
        if (bot or None) != (here or None):     # "" and unset are the same to cmd
            out[name] = (bot, here)
    return out


def drift_text(meta: Optional[dict], diff: Dict[str, Tuple[Optional[str], Optional[str]]],
               limit: int = 6) -> str:
    """One line on drift() for a log or an email, worded to follow "the env"."""
    if meta is None:
        return "could not be checked: no LIVE run of the bot in config_history"
    run = f"run {meta.get('run_id')}, started {str(meta.get('ts') or '')[:16].replace('T', ' ')}Z"
    if not diff:
        return f"matches the running bot's own record ({run})"
    items = [f"{k}: bot {'unset' if b is None else b}, here {'unset' if h is None else h}"
             for k, (b, h) in list(diff.items())[:limit]]
    more = f"; {len(diff) - limit} more" if len(diff) > limit else ""
    return (f"differs from the running bot's own record ({run}) on {len(diff)}: "
            + "; ".join(items) + more
            + " -- a launcher edit not live until a restart, or env the mirror does not read")


if __name__ == "__main__":                  # python imm_launcher_env.py: the mirror and its check
    env = launcher_env()
    apply(env)
    meta, rec = bot_record()
    print(f"launcher env: {len(env)} names ({sum(v is None for v in env.values())} unset), "
          f"overrides {overrides() or 'none'}")
    print("the mirrored env " + drift_text(meta, drift(rec, names=env)))
