#!/usr/bin/env python3
"""THE SWITCH-OVER'S FILE STEPS (MIRROR_RUNBOOK.md, Phase 3; Jack 2027-01-01: "Yes", to
building the portfolio email fix). When the main bot moves to the second account, two sets
of files must move with it, or a report reads one account's record under the other's name:

    python switch_accounts.py bots          each bot's own account files: run-logs/incentive-mm
                                            and run-logs/incentive-mm-b change places
    python switch_accounts.py email         the portfolio email's kept mornings: account A's
                                            and account B's change places

Without --do it only says what it would move. Swap the two key pairs FIRST: each step asks
which account the main bot now signs as, and does nothing when its files already match. So
the way back is the key pairs as they were, then the same two commands again.

`bots` takes both bots' start locks (imm_single_instance) and refuses while either bot
runs. Each step keeps a copy of everything it touches, and puts all of it back if any one
file will not move. It signs nothing, sends nothing and reads no key file."""
import argparse
import glob
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import imm_account
import imm_single_instance
import imm_two_accounts as two

LIVE = r"C:\Users\jackd\Documents\KL"
A_DIR = os.path.join(LIVE, "run-logs", "incentive-mm")
B_DIR = A_DIR + "-b"
DATA_DIR = os.path.join(LIVE, "portfolio_daily")
# A bot's files that describe ITS account's book. Everything else in the main folder (stops,
# waves, fairs, history) is an input or a record of the bot, and stays.
ACCOUNT_FILES = ("imm_state.json", "imm_order_journal.jsonl", "restart_handoff.json",
                 "rain_directional_ledger.csv", "comp_hedge_jobs.json", "comp_lead_holds.json",
                 "politics_news_fills.json", "status_incentive_mm.json")
DAY_SINKS = ("fills_", "settlements_")           # <prefix>YYYY-MM-DD.jsonl, a UTC day
# The guard's own files: the main bot runs alone afterwards, and refuses to start while the
# order list still holds the other bot's orders.
GUARD_LIST = ("registry.sqlite", "registry.sqlite-wal", "registry.sqlite-shm")
SIBLING_FILE, OFF_SUFFIX = "mirror_sibling.txt", ".switched"
Pair = Tuple[str, str]


def day_names(now: Optional[datetime] = None) -> List[str]:
    """Today's and yesterday's day files: what the reports read of a bot's fills."""
    t = now or datetime.now(timezone.utc)
    return [f"{p}{(t - timedelta(days=k)).date()}.jsonl" for p in DAY_SINKS for k in (0, 1)]


def exchange(pairs: Sequence[Pair], keep: str) -> List[Pair]:
    """Each pair of files changes places; either may be missing. Copies go to `keep` first
    (a new folder). All or nothing: one that will not move puts the earlier ones back."""
    todo = [(a, b) for a, b in pairs if os.path.exists(a) or os.path.exists(b)]
    os.makedirs(keep, exist_ok=False)
    for k, pair in enumerate(todo):
        for side, p in zip("ab", pair):
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(keep, f"{k:03d}-{side}-{os.path.basename(p)}"))

    def swap(a: str, b: str) -> None:
        tmp, had_a, had_b = a + ".swap", os.path.exists(a), os.path.exists(b)
        if had_a:
            os.replace(a, tmp)
        try:
            if had_b:
                os.replace(b, a)
            if had_a:
                os.replace(tmp, b)
        except OSError:                          # this pair back as it was, then the earlier ones
            if had_b and not os.path.exists(b):
                os.replace(a, b)
            if had_a:
                os.replace(tmp, a)
            raise
    done: List[Pair] = []
    try:
        for a, b in todo:
            swap(a, b)
            done.append((a, b))
    except OSError:
        for a, b in reversed(done):
            swap(a, b)
        raise
    return todo


# ---------------------------------------------------------------- the bots' files

def bot_pairs(a_dir: str, b_dir: str, now: Optional[datetime] = None) -> List[Pair]:
    return [(os.path.join(a_dir, n), os.path.join(b_dir, n)) for n in list(ACCOUNT_FILES) + day_names(now)]


def state_key(folder: str) -> str:
    """The account a bot's saved state is of (its key id's first 8 characters), or ""."""
    try:
        with open(os.path.join(folder, "imm_state.json"), encoding="utf-8") as f:
            return str(json.load(f).get("account_key_id") or "")[:8].lower()
    except (OSError, ValueError):
        return ""


def move_bots(a_dir: str, b_dir: str, keep: str, now: Optional[datetime] = None) -> List[Pair]:
    """The bots step on two folders: account files change places, the guard's order list goes
    to `keep`, and mirror_sibling.txt is set aside (or comes back, on the way back)."""
    moved = exchange(bot_pairs(a_dir, b_dir, now), keep)
    for n in GUARD_LIST:
        p = os.path.join(a_dir, "mirror", n)
        if os.path.exists(p):
            os.replace(p, os.path.join(keep, n))
    sib = os.path.join(a_dir, SIBLING_FILE)
    if os.path.exists(sib):
        os.replace(sib, sib + OFF_SUFFIX)
    elif os.path.exists(sib + OFF_SUFFIX):
        os.replace(sib + OFF_SUFFIX, sib)
    return moved


# ---------------------------------------------------------------- the email's kept mornings

def email_pairs(data_dir: str) -> List[Pair]:
    days = set()
    for p in glob.glob(os.path.join(data_dir, "*.json")):
        m = re.fullmatch(r"(?:pf|account_b)_snapshot_(\d{4}-\d{2}-\d{2})\.json", os.path.basename(p))
        if m:
            days.add(m.group(1))
    names = [("balance_history.csv", "account_b_history.csv")] + [
        (f"pf_snapshot_{d}.json", f"account_b_snapshot_{d}.json") for d in sorted(days)]
    return [(os.path.join(data_dir, a), os.path.join(data_dir, b)) for a, b in names]


def kept_letter(data_dir: str) -> str:
    """Whose mornings the main set is ("A" or "B"), by the keys its newest one names; "" when
    it names none (kept before 2027-01-02)."""
    files = sorted(glob.glob(os.path.join(data_dir, "pf_snapshot_????-??-??.json")))
    try:
        with open(files[-1], encoding="utf-8") as f:
            ids = json.load(f).get("account") or []
    except (IndexError, OSError, ValueError):
        return ""
    return "" if not ids else "A" if set(ids) & set(two.OLD_ACCOUNT_KEYS) else "B"


def move_email(data_dir: str, cache_dir: str, keep: str) -> List[Pair]:
    """The email step: the mornings change places, and the dashboard's cash pieces (worked out
    from the main set, one file a day) go to `keep`, to be worked out again."""
    moved = exchange(email_pairs(data_dir), keep)
    for p in glob.glob(os.path.join(cache_dir, "cash_seg_*.json")):
        shutil.move(p, os.path.join(keep, os.path.basename(p)))
    return moved


# ---------------------------------------------------------------- the command

def step_bots(do: bool, a_dir: str = A_DIR, b_dir: str = B_DIR, main_key: Optional[str] = None,
              say: Callable[[str], None] = print) -> int:
    key = (main_key or imm_account.resolve().key_id)[:8].lower()
    have, other = state_key(a_dir), state_key(b_dir)
    say(f"bots: the main bot signs for {key}; its folder holds {have or 'no state'}, the other {other or 'no state'}")
    if have == key:
        say("bots: the files already match the key. Nothing to do.")
        return 0
    if other != key:
        say("bots: REFUSED, neither folder's saved state is of the main bot's key. Swap the key pairs first.")
        return 2
    pairs = [p for p in bot_pairs(a_dir, b_dir) if os.path.exists(p[0]) or os.path.exists(p[1])]
    say("bots: change places: " + ", ".join(os.path.basename(a) for a, _ in pairs))
    if not do:
        say("bots: nothing moved (--do moves them)")
        return 0
    locks = []
    try:
        for d, inst in ((a_dir, "a"), (b_dir, "b")):
            lock, holder = imm_single_instance.acquire(d, inst, "switch_accounts", wait=0)
            if lock is None:
                say(f"bots: REFUSED, bot {inst} is running (pid {holder.get('pid')}): stop it first (Phase 3, steps 1-3)")
                return 2
            locks.append(lock)
        keep = os.path.join(b_dir, time.strftime("switch-%Y%m%d-%H%M%S"))
        move_bots(a_dir, b_dir, keep)
    finally:
        for lock in locks:
            lock.release()
    ok = state_key(a_dir) == key
    say(f"bots: {'done' if ok else 'NOT RIGHT, check'}: the main folder holds {state_key(a_dir)}. Copies of it all: {keep}")
    return 0 if ok else 1


def step_email(do: bool, data_dir: str = DATA_DIR, cache_dir: Optional[str] = None,
               main_letter: Optional[str] = None, now: Optional[datetime] = None,
               say: Callable[[str], None] = print) -> int:
    want, have = main_letter or two.letters()[0], kept_letter(data_dir)
    pairs = [p for p in email_pairs(data_dir) if os.path.exists(p[0]) or os.path.exists(p[1])]
    say(f"email: the main account is {want}; its kept mornings are {have or 'unnamed'}'s")
    if have == want:
        say("email: the mornings already match. Nothing to do.")
        return 0
    if not have:
        say("email: REFUSED, the newest morning does not name its account (it does from 2027-01-02)")
        return 2
    say(f"email: {len(pairs)} pairs change places, {os.path.basename(pairs[0][0])} to {os.path.basename(pairs[-1][0])}")
    if not do:
        say("email: nothing moved (--do moves them)")
        return 0
    et = (now or datetime.now(timezone.utc)).astimezone(eastern())
    if (et.hour, et.minute) >= (6, 50) and (et.hour, et.minute) < (7, 45):
        say("email: REFUSED between 06:50 and 07:45 ET, while the email is written")
        return 2
    keep = os.path.join(data_dir, time.strftime("account_b_switch-%Y%m%d-%H%M%S"))
    move_email(data_dir, cache_dir or os.path.join(A_DIR, "dashboard", "cache"), keep)
    ok = kept_letter(data_dir) == want
    say(f"email: {'done' if ok else 'NOT RIGHT, check'}. Copies of it all: {keep}")
    return 0 if ok else 1


def eastern():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/New_York")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("step", choices=("bots", "email"))
    ap.add_argument("--do", action="store_true", help="move them (default: only say what would move)")
    args = ap.parse_args(argv)
    steps: Dict[str, Callable[[bool], int]] = {"bots": step_bots, "email": step_email}
    return steps[args.step](args.do)


if __name__ == "__main__":
    sys.exit(main())
