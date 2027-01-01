#!/usr/bin/env python3
"""THE SWITCH-OVER, REHEARSED (Jack 2027-01-01: "Yes", to "correct the switch-over steps
and rehearse them next, with nothing actually moved"). MIRROR_RUNBOOK.md moves every bot
from account A to account B; this runs each of its steps on the live setup without
taking it, and says which ones would break.

    python switch_rehearsal.py ready      what the corrected steps still need before the day
    python switch_rehearsal.py keys       which account each way of setting a key signs as
    python switch_rehearsal.py cloud      the GitHub jobs: one secret, every job's key file
    python switch_rehearsal.py book       what would ride on A, and what would be cancelled
    python switch_rehearsal.py fleet      one dry cycle of each crypto bot, signing as B
    python switch_rehearsal.py reports    which account each report reads after the last phase
    python switch_rehearsal.py convert    B's state in A's folder, on COPIES, and back again
    python switch_rehearsal.py mainbot    the main bot itself as B, on those copies: one dry cycle
    python switch_rehearsal.py all
    (add --keep to leave the temp folder, with the output of each bot)

NOTHING MOVES. It sends GETs only: every child runs with the client's order methods
replaced by one that raises. It writes only in its own temp folder; no key is printed or
copied to disk, and no setting, task or file of the live bots is changed.

Each line is OK, NOTE, TRAP (a way the runbook warns against, seen to fail) or BLOCK (the
corrected step cannot be taken yet). Exit 1 if anything blocks."""
import base64
import glob
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import imm_account
import imm_sibling
import kalshi_key

HERE = os.path.dirname(os.path.abspath(__file__))
LIVE = r"C:\Users\jackd\Documents\KL"
A_DIR = os.path.join(LIVE, "run-logs", "incentive-mm")
B_DIR = A_DIR + "-b"
Line = Tuple[str, str, str]                      # (OK | NOTE | TRAP | BLOCK, step, what was seen)
# the crypto launchers' own key setting (MIRROR_RUNBOOK, Phase 2): a key file, for the bots only
CRYPTO_KEY_VAR = "CRYPTO_KALSHI_PRIVATE_KEY_PATH"
CRYPTO_LAUNCHERS = ("run_crypto_touch_mm.ps1", "run_crypto_annual_mm.ps1", "run_crypto_updown_mm.ps1")
A_KEY_ID = "c2283936-0000"                       # the old account's signing key, by its prefix
# A's files that describe ITS account's book: they leave with it, and B's take their place.
# Everything else in A's folder (stops, waves, fairs, history) stays for the new main bot.
ACCOUNT_FILES = ("imm_state.json", "imm_order_journal.jsonl", "restart_handoff.json",
                 "rain_directional_ledger.csv", "comp_hedge_jobs.json", "comp_lead_holds.json",
                 "politics_news_fills.json")
ACCOUNT_DAY_SINKS = ("fills_", "settlements_")   # the day's: <prefix>YYYY-MM-DD.jsonl
MIN_FREE_MB = 1536
# A one-off cycle reads ~2,200 order books one by one (the live bot has them streamed), so it takes
# far longer than a real start: 555 s on 2027-01-01.
MAIN_SECS = 900
CRYPTO = (("crypto_touch_mm", ["--market", "SOL-MAX"]), ("crypto_annual_mm", ["--asset", "SOL"]),
          ("crypto_updown_mm", ["--asset", "SOL", "--cadence", "daily,weekly"]))   # the live launcher's cadence
# Runs in every child before anything else: an order, amend, cancel or transfer raises.
NO_WRITES = """
import KalshiClientsBaseV2ApiKey_FIXED as _K
def _no(*a, **k): raise SystemExit("REHEARSAL: a write was attempted")
for _n in ("post", "delete", "put"):
    if hasattr(_K.ExchangeClient, _n): setattr(_K.ExchangeClient, _n, _no)
"""
WHO = """
def _who(c):
    ids = {str(k.get("api_key_id"))[:8] for k in c.get("/api_keys").get("api_keys", [])}
    return "B" if "4d04cbb6" in ids else "A" if "c2283936" in ids else "?"
"""


def free_mb() -> int:
    import ctypes

    class M(ctypes.Structure):
        _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (n, ctypes.c_ulonglong) for n in ("tp", "ap", "tpf", "apf", "tv", "av", "ae")]
    m = M()
    m.l = ctypes.sizeof(M)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return int(m.ap // (1 << 20))


def b_account() -> imm_account.Account:
    acct = imm_account.resolve(instance="b")
    if acct.error:
        raise SystemExit(f"account B's key is not set up: {acct.error}")
    return acct


def named_blob(pem: bytes, key_id: str) -> str:
    """The key with its id line above it, as base64 for KALSHI_PRIVATE_KEY: held in the
    child's environment, never written to disk."""
    return base64.b64encode(f"Kalshi-Key-Id: {key_id}\n".encode() + pem).decode()


def child_env(out: str, **extra: Optional[str]) -> Dict[str, str]:
    """This process's environment without any Kalshi key, alert login or paid feed key,
    with every status folder pointed at `out`. An `extra` of None removes its name."""
    env = {k: v for k, v in os.environ.items()
           if not re.match(r"(KALSHI_|IMM_|RISK_DAEMON_|ALERT_|CMM_|CUD_|CAY_|WU_API)", k)}
    env.update(CMM_STATUS_DIR=out, CUD_STATUS_DIR=out, CAY_STATUS_DIR=out, IMM_STATUS_DIR=out,
               PYTHONIOENCODING="utf-8", PYTHONPATH=os.pathsep.join(
                   [HERE] + [p for p in (env.get("PYTHONPATH"),) if p]))
    for k, v in extra.items():
        env.pop(k, None) if v is None else env.__setitem__(k, v)
    return env


def run_child(code: str, env: Dict[str, str], timeout: int = 240) -> Tuple[Optional[int], str]:
    """(exit code, output). Past `timeout` the child is stopped: None, with what it had said."""
    with tempfile.TemporaryFile() as f:
        p = subprocess.Popen([sys.executable, "-u", "-c", NO_WRITES + WHO + code], env=env, cwd=HERE,
                             stdout=f, stderr=subprocess.STDOUT)
        try:
            rc: Optional[int] = p.wait(timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            rc = None
        f.seek(0)
        return rc, f.read().decode("utf-8", "replace")


def a_key_file() -> str:
    """Account A's key file: the one the crypto bots and A's bot load today."""
    return imm_account.user_env("KALSHI_PRIVATE_KEY_PATH") or kalshi_key.LOCAL_KEY_DEFAULT


# ---------------------------------------------------------------- what is still missing

def ready(_out: str = "", repo: Optional[str] = None, read_user: Optional[Callable[[str], Optional[str]]] = None) -> List[Line]:
    """Is each corrected step possible today: the crypto launchers' own key setting, and the
    key file it names (B's key with its id line)."""
    lack = [n for n in CRYPTO_LAUNCHERS
            if CRYPTO_KEY_VAR not in open(os.path.join(repo or HERE, n), encoding="utf-8-sig").read()]
    lines: List[Line] = [("BLOCK" if lack else "OK", "crypto launchers can be given their own key file",
                          f"not built: {', '.join(lack)} do not read {CRYPTO_KEY_VAR}" if lack else "all three")]
    path = (read_user or imm_account.user_env)(CRYPTO_KEY_VAR)
    named = None
    if path and os.path.isfile(path):
        with open(path, "rb") as f:
            named = kalshi_key.named_id(f.read(kalshi_key.MAX_KEY_FILE_BYTES))
    want = b_account().key_id if read_user is None else (read_user("IMM_B_KALSHI_API_KEY_ID") or "")
    lines.append(("OK" if named and named == want.lower() else "NOTE", "the crypto bots' key file",
                  "names B's key" if named and named == want.lower() else
                  f"names {named[:8]}, not B's key" if named else
                  "not set yet (the switch's own step)" if not path else "has no id line, or is missing"))
    return lines


# ---------------------------------------------------------------- keys

def key_rules(env_a: Dict[str, str], b_id: str) -> List[Line]:
    """The settings rules alone, no network: what each way of pointing the crypto bots at B
    does to B's own bot, and what the swapped pairs of the last phase resolve to."""
    none: Callable[[str], Optional[str]] = lambda _n: None
    b = {"IMM_B_KALSHI_API_KEY_ID": b_id, "IMM_B_KALSHI_PRIVATE_KEY_PATH": "b.pem"}
    out: List[Line] = []
    r = imm_account.resolve({**env_a, **b, "KALSHI_API_KEY_ID": b_id}, none, instance="b")
    out.append(("TRAP" if r.error else "NOTE", "crypto bots on KALSHI_API_KEY_ID = B's key",
                f"B's own bot refuses its next start: {r.error}" if r.error else "B's bot still starts"))
    r = imm_account.resolve({**env_a, **b, "KALSHI_PRIVATE_KEY_PATH": "b-named.pem"}, none, instance="b")
    out.append(("BLOCK" if r.error else "OK", "crypto bots on a key FILE that names its id",
                r.error or "B's own bot still starts"))
    a = imm_account.resolve({"IMM_KALSHI_API_KEY_ID": imm_account.FLEET_KEY_ID_DEFAULT,
                             "IMM_KALSHI_PRIVATE_KEY_PATH": "a.pem",
                             "KALSHI_PRIVATE_KEY_PATH": "b-named.pem"}, none)
    ok = a.key_id == imm_account.FLEET_KEY_ID_DEFAULT and a.key_path == "a.pem"
    out.append(("OK" if ok else "BLOCK", "A pinned to its own key file",
                "keeps its label and its file whatever the crypto bots use" if ok else str(a)))
    swap = {"IMM_KALSHI_API_KEY_ID": b_id, "IMM_KALSHI_PRIVATE_KEY_PATH": "b.pem",
            "IMM_B_KALSHI_API_KEY_ID": A_KEY_ID, "IMM_B_KALSHI_PRIVATE_KEY_PATH": "a.pem"}
    a, b2 = imm_account.resolve(swap, none), imm_account.resolve(swap, none, instance="b")
    ok = a.key_id == b_id and not a.error and not b2.error and b2.key_path == "a.pem"
    out.append(("OK" if ok else "BLOCK", "last phase: the two key pairs swapped",
                "the main bot signs as B, and the reports' second account reads the old one" if ok
                else f"{a.error} / {b2.error}"))
    return out


def keys(out: str) -> List[Line]:
    acct = b_account()
    pem = open(acct.key_path, "rb").read()
    lines = key_rules({}, acct.key_id)
    code = ("import crypto_touch_mm as m\nc = m.build_client()\n"
            "print('SIGNS', str(c.key_id)[:8], _who(c))")
    tries = (
        ("today's setting", dict(KALSHI_PRIVATE_KEY_PATH=a_key_file()), "A", False),
        ("B's key with its id line", dict(KALSHI_PRIVATE_KEY=named_blob(pem, acct.key_id)), "B", False),
        ("B's key file without an id line", dict(KALSHI_PRIVATE_KEY_PATH=acct.key_path, IMM_B_KALSHI_PRIVATE_KEY_PATH=None), "stop", True),
        ("a key file path with a typo", dict(KALSHI_PRIVATE_KEY_PATH=acct.key_path + ".missing"), "A", True))
    for name, extra, want, trap in tries:
        rc, text = run_child(code, child_env(out, **extra), 60)
        m = re.search(r"SIGNS (\S+) (\S)", text)
        last = (text.strip().splitlines() or ["no output"])[-1][:150]
        got = m.group(2) if m else "stop"
        seen = f"signs {m.group(1)} on account {m.group(2)}" if m else f"does not log in ({last})"
        st = ("TRAP" if trap else "OK") if got == want else ("NOTE" if trap else "BLOCK")
        lines.append((st, f"crypto login: {name}", seen))
    return lines


# ---------------------------------------------------------------- cloud

def cloud(workflows: Optional[str] = None, scripts: Optional[str] = None) -> List[Line]:
    """Each GitHub job that signs: its key file must be one kalshi_key looks at, and its
    script must sign through the shared client (or kalshi_key itself), so the id line wins."""
    wf = workflows or os.path.join(HERE, ".github", "workflows")
    src, bad, n, old = scripts or HERE, [], 0, set()
    for p in sorted(glob.glob(os.path.join(wf, "*.yml"))):
        t = open(p, encoding="utf-8").read()
        if "secrets.KALSHI_PRIVATE_KEY" not in t:
            continue
        n += 1
        name = os.path.basename(p)
        old |= set(re.findall(r"secrets\.(KALSHI_API_KEY(?:_ID)?)\b", t))
        files = set(re.findall(r">\s*([\w.-]+\.(?:txt|pem))", t))
        if not files or not files <= set(kalshi_key.FILE_NAMES):
            bad.append(f"{name} writes {sorted(files) or 'no key file'}")
        for s in set(re.findall(r"python ([\w/]+\.py)", t)):
            f = os.path.join(src, s)
            code = open(f, encoding="utf-8", errors="replace").read() if os.path.exists(f) else ""
            if re.search(r"API_KEY|PRIVATE_KEY|sign_pss", code) and not re.search(
                    r"KalshiClientsBaseV2ApiKey_FIXED|kalshi_key|import incentive_mm", code):
                bad.append(f"{name}: {s} signs on its own")
    return [("BLOCK" if bad or not n else "OK", f"{n} GitHub jobs sign from the one secret",
             "; ".join(bad) or "every key file is one the id line is read from, and every script "
             "signs through the shared code"),
            ("NOTE", "old id secrets", f"{', '.join(sorted(old)) or 'none'} can stay: the id line wins")]


# ---------------------------------------------------------------- the old account's book

def family(ticker: str) -> str:
    s = ticker.split("-")[0]
    if re.match(r"KX(BTC|ETH|SOL|XRP|DOGE|ZEC|HYPE|BNB)(MAXMON|MINMON|MAXY|MINY|D|Y|D26|D27)$", s):
        return "crypto bots"
    if s.startswith(("KXHIGH", "KXLOWT")):
        return "weather bots"
    return "main bot"


def book(_out: str) -> List[Line]:
    import imm_two_accounts as two
    k = two.reads_as("a")
    o = k.kalshi_get_all("/portfolio/orders", {"status": "resting", "limit": 1000}, items_key="orders")
    pos = k.kalshi_get_all("/portfolio/positions", {"limit": 1000, "count_filter": "position"},
                           items_key="market_positions")
    lines: List[Line] = []
    by: Dict[str, List[float]] = {}
    for p in pos:
        if float(p.get("position_fp") or p.get("position") or 0):
            v = by.setdefault(family(p["ticker"]), [0, 0.0])
            v[0] += 1
            v[1] += abs(float(p.get("market_exposure_dollars") or 0))
    for f, (n, usd) in sorted(by.items()):
        lines.append(("NOTE", f"rides on A: {f}", f"{n:,.0f} positions, ${usd:,.0f} at cost"))
    ours: Dict[str, int] = {}
    for x in o:
        pre = str(x.get("client_order_id") or "").split("-")[0][:4]
        ours[pre] = ours.get(pre, 0) + 1
    known = {"imm", "cmm", "cay", "cud"}
    lines.append(("NOTE", "orders to cancel on A", ", ".join(f"{p or 'no prefix'} {n:,}" for p, n in sorted(ours.items()))))
    hand = {p: n for p, n in ours.items() if p not in known}
    lines.append(("BLOCK" if hand else "OK", "orders no bot would cancel", f"{hand}" if hand else "none"))
    return lines


# ---------------------------------------------------------------- the crypto bots, dry, as B

def would_quote(text: str) -> str:
    """What a dry cycle would have sent. A bot with no open event only proves its login."""
    n = sum(1 for x in text.splitlines()
            if re.search(r"\bDRY\b.*\bplace", x) and "mode=DRY RUN" not in x)   # not the banner
    if n:
        return f"{n} orders it would place"
    return "idle, so this proves its login and reads only" if "idle" in text else "no order to place"


def fleet(out: str) -> List[Line]:
    acct = b_account()
    blob = named_blob(open(acct.key_path, "rb").read(), acct.key_id)
    lines: List[Line] = []
    for mod, argv in CRYPTO:
        code = (f"import {mod} as m, crypto_touch_mm as t\nc = t.build_client()\n"
                f"print('SIGNS', str(c.key_id)[:8], _who(c), flush=True)\n"
                f"import sys\nsys.exit(m.main({argv + ['--once']!r}))")
        t0 = time.time()
        rc, text = run_child(code, child_env(out, KALSHI_PRIVATE_KEY=blob, CRYPTO_RISK_GATE="on"), 180)
        m = re.search(r"SIGNS (\S+) (\S)", text)
        errs = [x for x in text.splitlines() if re.search(r"cycle error|Traceback|REHEARSAL:", x)]
        ok = rc == 0 and m is not None and m.group(2) == "B" and not errs and "DRY" in text
        with open(os.path.join(out, mod + ".txt"), "w", encoding="utf-8") as f:
            f.write(text)
        lines.append(("OK" if ok else "BLOCK", f"{mod} {' '.join(argv)}, dry",
                      f"one cycle on account {m.group(2) if m else '?'} in {time.time() - t0:.0f} s, "
                      f"exit {rc}, " + would_quote(text) + (f"; {errs[0][:160]}" if errs else "")))
    return lines


# ---------------------------------------------------------------- the reports after the last phase

def reports(out: str) -> List[Line]:
    """With the two key pairs swapped (the last phase), which account does each report's two
    logins read? They must be one each."""
    acct = b_account()
    with open(a_key_file(), "rb") as f:
        a_id = kalshi_key.named_id(f.read()) or ""
    env = child_env(out, KALSHI_PRIVATE_KEY_PATH=a_key_file(), IMM_KALSHI_API_KEY_ID=acct.key_id,
                    IMM_KALSHI_PRIVATE_KEY_PATH=acct.key_path, IMM_B_KALSHI_API_KEY_ID=a_id,
                    IMM_B_KALSHI_PRIVATE_KEY_PATH=a_key_file())
    rc, text = run_child(
        "import crypto_touch_mm as m, imm_two_accounts as two\n"
        "print('READS', _who(m.build_client()), _who(two.reads_as('a').signed_client()), "
        "_who(two.reads_as('b').signed_client()))", env, 90)
    m = re.search(r"READS (\S) (\S) (\S)", text)
    if not m:
        return [("BLOCK", "the reports' logins", (text.strip().splitlines() or ["?"])[-1][:160])]
    crypto, first, second = m.groups()
    return [("OK" if (first, second) == ("B", "A") else "BLOCK", "dashboard, review and limits audit",
             f"first account {first}, second account {second}"),
            ("OK" if {crypto, second} == {"A", "B"} else "BLOCK", "portfolio email",
             f"its two parts read {crypto} and {second}" + (
                 ": one account twice, the other not at all" if crypto == second else ""))]


# ---------------------------------------------------------------- B becomes the main bot, on copies

def swap_files(a_dir: str, b_dir: str, archive: str, day: str) -> Dict[str, List[str]]:
    """The last phase's file step: A's account files go to `archive`, B's come in. Copies B's
    (its folder stays whole for the way back). Returns what moved."""
    names = list(ACCOUNT_FILES) + [f"{p}{day}.jsonl" for p in ACCOUNT_DAY_SINKS]
    os.makedirs(archive, exist_ok=False)
    out: Dict[str, List[str]] = {"archived": [], "brought": []}
    for n in names:
        if os.path.exists(os.path.join(a_dir, n)):
            os.replace(os.path.join(a_dir, n), os.path.join(archive, n))
            out["archived"].append(n)
    for n in names:
        if os.path.exists(os.path.join(b_dir, n)):
            shutil.copy2(os.path.join(b_dir, n), os.path.join(a_dir, n))
            out["brought"].append(n)
    return out


def undo_swap(a_dir: str, archive: str, brought: List[str]) -> None:
    """The way back: what came from B leaves, A's files return as they were."""
    for n in brought:
        os.remove(os.path.join(a_dir, n))
    for n in os.listdir(archive):
        os.replace(os.path.join(archive, n), os.path.join(a_dir, n))


def digest(folder: str) -> Dict[str, str]:
    import hashlib
    return {n: hashlib.sha256(open(os.path.join(folder, n), "rb").read()).hexdigest()
            for n in sorted(os.listdir(folder)) if os.path.isfile(os.path.join(folder, n))}


STATE_CODE = """
import imm_launcher_env; imm_launcher_env.apply_launcher_env(keep_existing=True)
import incentive_mm as imm
b = imm.IncentiveMarketMaker(None, live=False)
print("STATE", "REFUSED" if b.state_account_mismatch() else "ACCEPTED",
      sum(1 for v in b.pnl.pos.values() if v), flush=True)
"""


def copies(out: str) -> Tuple[str, str, str]:
    """Copies of both bots' inputs and account files in `out`: A's folder, B's, the day."""
    day = time.strftime("%Y-%m-%d")
    a, b = os.path.join(out, "incentive-mm"), os.path.join(out, "incentive-mm-b")
    for src, dst in ((A_DIR, a), (B_DIR, b)):
        os.makedirs(dst)
        for n in list(imm_sibling.INPUT_FILES) + list(ACCOUNT_FILES) + [f"{p}{day}.jsonl" for p in ACCOUNT_DAY_SINKS]:
            if os.path.isfile(os.path.join(src, n)):
                os.makedirs(os.path.dirname(os.path.join(dst, n)), exist_ok=True)
                shutil.copy2(os.path.join(src, n), os.path.join(dst, n))
    return a, b, day


def main_as_b(a: str) -> Dict[str, str]:
    """The main bot's settings after the last phase: it signs as B and runs on A's folder."""
    acct = b_account()
    return dict(IMM_KALSHI_API_KEY_ID=acct.key_id, IMM_KALSHI_PRIVATE_KEY_PATH=acct.key_path,
                IMM_STATUS_DIR=a, IMM_SHARED_DIR=a)


# The bot itself, dry: no live run-logs file can be written and no email sent (the test suite's
# guard), and the paid feeds are left to the live bot. First it takes over B's resting orders
# from a hand-over note, as the real start would; then one whole cycle.
MAIN_CODE = """
import imm_test_sandbox; imm_test_sandbox._install_guard()
import imm_launcher_env; imm_launcher_env.apply_launcher_env(keep_existing=True)
import json, time
import imm_sibling, incentive_mm as imm
imm.MIRROR_SKIP_REFRESHERS = frozenset(imm_sibling.SKIP_REFRESHERS_DEFAULT)
c = imm.build_client()
print("SIGNS", str(c.key_id)[:8], _who(c), flush=True)
json.dump({"ts": time.time(), "run_id": "rehearse"}, open(imm.restart_handoff_path(), "w"))
b = imm.IncentiveMarketMaker(c, live=False)
print("ADOPTED", b._adopt_restart_handoff(), len(b._get_resting_orders_global()), flush=True)
t0 = time.time()
rc = imm.main(["--once"])
print("CYCLE", rc, round(time.time() - t0), flush=True)
import os; os._exit(0)
"""


def mainbot(out: str) -> List[Line]:
    a, b, day = copies(out)
    swap_files(a, b, os.path.join(out, "archive"), day)
    rc, text = run_child(MAIN_CODE, child_env(a, **main_as_b(a)), MAIN_SECS)
    with open(os.path.join(out, "mainbot.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    last = (text.strip().splitlines() or ["no output"])[-1][:200]
    who = re.search(r"SIGNS (\S+) (\S)", text)
    got, cyc = re.search(r"ADOPTED (\w+) (\d+)", text), re.search(r"CYCLE (\w+) (\d+)", text)
    errs = [x for x in text.splitlines() if re.search(r"! cycle error|Traceback|REHEARSAL:", x)]
    lines = [("OK" if who and who.group(2) == "B" else "BLOCK", "the main bot's login",
              f"signs {who.group(1)} on account {who.group(2)}" if who else last)]
    lines.append(("OK" if got and got.group(1) == got.group(2) else "BLOCK", "B's resting orders taken over",
                  f"{got.group(1)} of {got.group(2)}" if got else last))
    if cyc:
        st, seen = ("OK" if cyc.group(1) == "0" else "BLOCK"), f"finished in {cyc.group(2)} s"
    elif rc is None:
        st, seen = "NOTE", f"stopped unfinished after {MAIN_SECS} s"
    else:
        st, seen = "BLOCK", last
    lines.append(("BLOCK" if errs else st, "one whole cycle, dry",
                  f"{seen}, {len(errs)} errors" + (f": {errs[0][:160]}" if errs else "")))
    return lines


def convert(out: str) -> List[Line]:
    acct = b_account()
    a, b, day = copies(out)
    before, lines = digest(a), []
    env = main_as_b(a)

    def state(step: str, want: str) -> None:
        rc, text = run_child(STATE_CODE, child_env(a, **env), 240)
        m = re.search(r"STATE (\w+) (\d+)", text)
        got = m.group(1) if m else "no answer"
        lines.append(("OK" if got == want else "BLOCK", step, f"{got.lower()}, {m.group(2) if m else '?'} positions"
                      + ("" if m else ": " + (text.strip().splitlines() or ["?"])[-1][:160])))
    state("B's key on A's saved state (must be refused)", "REFUSED")
    moved = swap_files(a, b, os.path.join(out, "archive"), day)
    lines.append(("OK", "file step", f"{len(moved['archived'])} of A's files archived, {len(moved['brought'])} of B's brought in"))
    state("B's key on B's state in A's folder", "ACCEPTED")
    # the registry: B's orders still rest in it, so an unguarded start is refused until it goes
    reg = os.path.join(a, "mirror", "registry.sqlite")
    os.makedirs(os.path.dirname(reg))
    src = sqlite3.connect("file:" + os.path.join(A_DIR, "mirror", "registry.sqlite").replace("\\", "/") + "?mode=ro", uri=True)
    dst = sqlite3.connect(reg)
    src.backup(dst)
    src.close()
    dst.close()
    r = imm_sibling.Registry(reg, "a", key_id=acct.key_id, run_id="rehearse").open()
    try:
        why = imm_sibling.start_refusal(r, "a", "", acct.key_id)
    finally:
        r.close()
    lines.append(("NOTE" if why else "OK", "the shared order list left in place",
                  "the new main bot refuses to start, so the step moves it aside first" if why else "start allowed"))
    undo_swap(a, os.path.join(out, "archive"), moved["brought"])
    same = {n: h for n, h in digest(a).items()} == before
    lines.append(("OK" if same else "BLOCK", "the way back", "A's folder is byte for byte as it was" if same else "A's files differ"))
    return lines


STEPS: Dict[str, Callable[[str], List[Line]]] = {
    "ready": ready, "reports": reports, "keys": keys, "cloud": lambda _o: cloud(), "book": book, "fleet": fleet, "convert": convert, "mainbot": mainbot}


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    keep = "--keep" in args                       # leave the temp folder, to read the bots' output
    args = [x for x in args if x != "--keep"] or ["all"]
    todo = list(STEPS) if args == ["all"] else args
    if any(x not in STEPS for x in todo):
        print(__doc__)
        return 2
    blocked = 0
    for name in todo:
        if name in ("fleet", "convert", "mainbot") and free_mb() < MIN_FREE_MB:
            print(f"{name}: not run, {free_mb():,} MB free (needs {MIN_FREE_MB:,})")
            blocked += 1
            continue
        out = tempfile.mkdtemp(prefix="switch-rehearsal-")
        t0 = time.time()
        try:
            lines = STEPS[name](out)
        finally:
            if keep:
                print(f"kept {out}")
            else:
                shutil.rmtree(out, ignore_errors=True)
        print(f"\n{name} ({time.time() - t0:.0f} s)")
        for st, what, seen in lines:
            print(f"  {st:5}  {what}: {seen}", flush=True)
        blocked += sum(1 for x in lines if x[0] == "BLOCK")
    print(f"\n{blocked} blocking" if blocked else "\nnothing blocks")
    return 1 if blocked else 0


if __name__ == "__main__":
    sys.exit(main())
