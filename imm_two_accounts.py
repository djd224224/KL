#!/usr/bin/env python3
"""THE TWO ACCOUNTS, FOR THE REPORTS (Jack 2027-01-01: "Build both": "Two-account
reporting plus combined position caps"). The IMM runs on account A (instance "a",
run-logs/incentive-mm) and is moving to account B (instance "b",
run-logs/incentive-mm-b). Every report keeps BOTH until A's old positions settle; this
is the one place they ask which accounts there are, where each one's bot writes, and
for a read signed by that account's own key.

READ ONLY: GETs and file reads, never an order, a transfer or a write in either
bot's folder. A report that cannot read B says so beside B's name; it never drops
B's numbers silently and never fails A's.

Off: IMM_REPORT_B=0 (every report as it was with one account)."""
import importlib.util
import os
import sys
import threading
from typing import Any, List, Optional, Tuple

import imm_account
import imm_sibling

PRIMARY = imm_sibling.PRIMARY
HERE = os.path.dirname(os.path.abspath(__file__))
RUN_LOGS = os.path.join(HERE, "run-logs")
NAMES = {"a": "Account A", "b": "Account B"}
STATE_FILE = "imm_state.json"
OFF_ENV = "IMM_REPORT_B"
_lock = threading.Lock()
# The old account's key ids (the first 8 characters): its state-file label, and the key it
# has signed with since 2026-12-07. The main bot on any other key runs on the new account.
OLD_ACCOUNT_KEYS = ("c3204983", "c2283936")


def letters(environ=None, read_user_env=None) -> Tuple[str, str]:
    """The letters of the accounts that instances "a" and "b" read: a letter stays with its
    account. ("A", "B") until the main bot moves (MIRROR_RUNBOOK.md, Phase 3: the two key
    pairs change places), then ("B", "A")."""
    acct = imm_account.resolve(environ, read_user_env)
    moved = not acct.error and acct.key_path is not None and acct.key_id[:8].lower() not in OLD_ACCOUNT_KEYS
    return ("B", "A") if moved else ("A", "B")


def status_dir(instance: str, run_logs: Optional[str] = None) -> str:
    """The folder that instance's bot writes: incentive-mm, or incentive-mm-<instance>."""
    base = run_logs or RUN_LOGS
    return os.path.join(base, "incentive-mm" if instance == PRIMARY else f"incentive-mm-{instance}")


def sibling_dir(a_dir: str, instance: str = "b") -> str:
    """The other instance's folder beside A's own (a test's temp folder included)."""
    return f"{os.path.normpath(a_dir)}-{instance}"


def report_b_on(environ=None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(OFF_ENV, "1").strip().lower() not in ("0", "off", "false", "no")


def accounts(run_logs: Optional[str] = None, a_dir: Optional[str] = None, environ=None) -> List[str]:
    """The instances a report covers: always "a"; "b" once its bot has saved a state there
    (it has traded or quoted), running or not."""
    if not report_b_on(environ):
        return [PRIMARY]
    d = sibling_dir(a_dir) if a_dir else status_dir("b", run_logs)
    return [PRIMARY, "b"] if os.path.isfile(os.path.join(d, STATE_FILE)) else [PRIMARY]


def reads_as(instance: str) -> Any:
    """kalshi_reads signed by `instance`'s own key: a second copy of the module, since
    it resolves its one account when it is imported. Raises when that instance's key is
    unset or is another account's (imm_account.resolve never falls back for "b")."""
    name = f"kalshi_reads_{instance}"
    with _lock:
        mod = sys.modules.get(name)
        if mod is not None:
            return mod
        acct = imm_account.resolve(instance=instance)
        if acct.error:
            raise RuntimeError(acct.error)
        was = os.environ.get("IMM_INSTANCE")
        os.environ["IMM_INSTANCE"] = instance
        try:
            spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, "kalshi_reads.py"))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        finally:
            if was is None:
                os.environ.pop("IMM_INSTANCE", None)
            else:
                os.environ["IMM_INSTANCE"] = was
        if mod.KEY_ID != acct.key_id:
            raise RuntimeError(f"the reader took key {mod.KEY_ID[:8]}, not instance {instance}'s")
        sys.modules[name] = mod
        return mod
