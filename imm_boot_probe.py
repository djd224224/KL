"""THE BOOT PROBE: can the IMM run with nobody logged on? (2026-12-15)

WHY. Every one of the box's 97 "KL *" scheduled tasks runs with LogonType=Interactive,
so after a reboot NOTHING trades until Jack logs in: the IMM, the 31 crypto bots and the
whole task fleet all wait for an interactive session. On 2026-12-15 the box also had
RebootRequired and RebootPending set (since the 09/26 boot, 80 days), so an unplanned
Windows restart would have left the account dark with ~4,000 orders resting to their TTL
and nothing managing them.

The fix is a boot-triggered launcher, which needs the task to run S4U ("run whether user
is logged on or not"). NOTHING on this box has ever run that way, and the bot leans on
things an interactive logon provides: the user's environment (the launcher's IMM_* vars,
ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD, CLOUDSDK_PYTHON) and the Kalshi key the account
signs with. A broken S4U context would fail SILENTLY at the next reboot -- the worst
possible moment to learn it.

So this probe answers the question BEFORE anything depends on it. It TRADES NOTHING and
places no order: it loads the launcher env exactly as the bot does, checks the environment
the bot needs, loads the signing key, and makes ONE read-only Kalshi call. Run it as S4U
(the registered task) and the row it writes says whether a boot-started bot would work.

  python imm_boot_probe.py            # probe now, print the row
  python imm_boot_probe.py --json     # the row as JSON
  python imm_boot_probe.py --quiet    # write the row, print nothing (the task)

OUTPUT. One row per run appended to run-logs/boot-probe/probe_<UTC day>.jsonl, and
run-logs/boot-probe/last.json. Exit 0 when a boot-started bot would have everything it
needs, 1 when something is missing (the row says what), 2 on a crash.
Never writes to the bot's state, never cancels, never places.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "run-logs", "boot-probe")

# The env the bot cannot run without, by what breaks when it is missing. Values are never
# recorded -- only whether each name arrived and, for the key, that it parsed.
NEEDED = (
    ("IMM_ORDER_TTL_SECS", "the launcher's own env (run_incentive_mm.ps1 sets it inline)"),
    ("IMM_LADDER_MODE", "the launcher's own env"),
)
WANTED = (
    ("ALERT_EMAIL_FROM", "alerts would be log-only"),
    ("ALERT_EMAIL_PASSWORD", "alerts would be log-only"),
    ("CLOUDSDK_PYTHON", "bq / gcloud calls from the box"),
    ("KALSHI_PRIVATE_KEY_PATH", "the signing key's path"),
)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def session_facts() -> dict:
    """What kind of logon this process got, for the row."""
    out = {"user": os.environ.get("USERNAME") or "?",
           "userprofile": bool(os.environ.get("USERPROFILE")),
           "session_name": os.environ.get("SESSIONNAME") or None}
    try:
        import ctypes
        import ctypes.wintypes          # DWORD lives here, not on ctypes itself
        sid = ctypes.wintypes.DWORD()
        pid = ctypes.windll.kernel32.GetCurrentProcessId()
        if ctypes.windll.kernel32.ProcessIdToSessionId(pid, ctypes.byref(sid)):
            out["session_id"] = int(sid.value)   # 0 = a service session (S4U), 1+ = interactive
        else:
            out["session_id"] = None
    except Exception as e:  # noqa: BLE001 -- a refinement, never the verdict
        out["session_id"] = None
        out["session_id_err"] = f"{type(e).__name__}: {str(e)[:80]}"
    return out


def probe() -> dict:
    row: dict = {"at": iso(datetime.now(timezone.utc)), "ok": False, "missing": [],
                 "warn": [], "session": session_facts()}

    # 1. the launcher's env, applied exactly as every KL tool applies it
    sys.path.insert(0, HERE)
    try:
        import imm_launcher_env
        imm_launcher_env.apply_launcher_env()
        row["launcher_env"] = "applied"
    except Exception as e:  # noqa: BLE001
        row["launcher_env"] = f"FAILED: {type(e).__name__}: {str(e)[:160]}"
        row["missing"].append("launcher env")

    for name, why in NEEDED:
        if not os.environ.get(name):
            row["missing"].append(f"{name} ({why})")
    for name, why in WANTED:
        if not os.environ.get(name):
            row["warn"].append(f"{name} ({why})")

    # 2. the signing key: does it load in this context?
    try:
        import kalshi_reads as kr
        kr.load_private_key()
        row["key"] = "loaded"
    except Exception as e:  # noqa: BLE001
        row["key"] = f"FAILED: {type(e).__name__}: {str(e)[:160]}"
        row["missing"].append("the Kalshi signing key")

    # 3. ONE read-only signed call -- proof the account can be reached from here
    if row.get("key") == "loaded":
        try:
            js = kr.read("/exchange/status")
            row["exchange_status"] = ("trading" if js.get("trading_active")
                                      else "not trading")
        except Exception as e:  # noqa: BLE001
            row["exchange_status"] = f"FAILED: {type(e).__name__}: {str(e)[:160]}"
            row["missing"].append("a signed Kalshi read")

    row["ok"] = not row["missing"]
    row["verdict"] = ("a boot-started bot would have what it needs"
                      if row["ok"] else
                      "a boot-started bot would NOT work: " + "; ".join(row["missing"]))
    return row


def write_row(row: dict) -> None:
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        day = row["at"][:10]
        with open(os.path.join(OUT_DIR, f"probe_{day}.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
        with open(os.path.join(OUT_DIR, "last.json"), "w", encoding="utf-8") as fh:
            json.dump(row, fh, indent=1, sort_keys=True)
    except OSError as e:
        print(f"! could not write the row: {e}", file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="print the row as JSON")
    ap.add_argument("--quiet", action="store_true", help="write the row, print nothing")
    a = ap.parse_args(argv)
    try:
        row = probe()
    except Exception:  # noqa: BLE001 -- a crash is still an answer
        row = {"at": iso(datetime.now(timezone.utc)), "ok": False,
               "verdict": "the probe itself crashed",
               "traceback": traceback.format_exc()[-800:]}
        write_row(row)
        if not a.quiet:
            print(row["traceback"], file=sys.stderr)
        return 2
    write_row(row)
    if not a.quiet:
        if a.json:
            print(json.dumps(row, indent=1, sort_keys=True))
        else:
            s = row["session"]
            print(f"{row['at']}  session {s.get('session_id')} "
                  f"({'service / S4U' if s.get('session_id') == 0 else 'interactive'}), "
                  f"user {s.get('user')}")
            print(f"  launcher env : {row.get('launcher_env')}")
            print(f"  signing key  : {row.get('key')}")
            print(f"  exchange     : {row.get('exchange_status')}")
            if row.get("warn"):
                print("  missing (not fatal): " + "; ".join(row["warn"]))
            print(f"  -> {row['verdict']}")
    return 0 if row["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
