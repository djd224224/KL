#!/usr/bin/env python3
r"""
imm_health_alert.py — READ-ONLY liveness alerter for incentive_mm.

Emails on every health TRANSITION (down -> up, up -> down) and stays silent
otherwise. Writes no bot state and never restarts anything: recovery is
run_watchdog_hidden.vbs's job (every 15 min, Ready-only). This exists so an
outage is NOTICED, not merely repaired — the two are different guarantees and
today proved you need both.

WHY IT EXISTS. On 2026-08-05 the bot's python process died at 13:00:37, the
launcher exited with it, the scheduled task fell back to Ready, and nothing
was watching: 23 minutes of ~670 orders resting unmanaged, discovered only
because a human noticed markets missing. The crypto fleet had watchdog cover;
the incentive bot never did.

THREE FAILURE MODES, all of which were true at once that day. Any single check
would have slept through at least one of them:
  * process gone
  * scheduled task back to Ready (launcher exited, nothing self-heals)
  * heartbeat stale while the process is alive (a wedged syscall — the bot is
    single-threaded, so one hung call freezes everything silently)

State is kept in a tiny JSON file next to the bot's status so repeated runs
under Task Scheduler do not re-send. SMS is dead (tmomail gateway bounces
since 2026-06-29) — email only.

OUTSIDE HEARTBEAT (Jack 2026-10-12, healthchecks.io). Everything above runs
ON the trading box, so it goes quiet with it: after a restart this
Entra-joined PC waits at the sign-in screen (no auto sign-in), and nothing,
this alerter included, runs until someone signs in, while the bot's resting
orders sit unmanaged. So every scheduled run first pings the URL in
IMM_HEARTBEAT_URL (user env / HKCU\Environment, like the ALERT_EMAIL_*
pair), with the bot's state as the body. A restart, crash, sleep, dead
battery or lost internet stops the pings, and healthchecks.io says so from
outside. The ping goes out even when probe() raises, so a bug here cannot
pose as the box going dark. --status / --test do not ping.

SHARD CASH (Jack 2026-10-15): every scheduled run also checks each Kalshi
exchange shard's cash and emails when one runs out; see check_shard_cash.

Usage:
    python imm_health_alert.py            # check once, email on transition
    python imm_health_alert.py --status   # print state, send nothing
    python imm_health_alert.py --test     # force a test email
    python imm_health_alert.py --shards   # dry-run the shard-cash check
"""

import argparse
import copy
import csv
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone


def _env_from_registry(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except (OSError, ImportError):     # ImportError: non-Windows (tests)
        return ""


for _v in ("ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD"):
    if not os.environ.get(_v):
        _val = _env_from_registry(_v)
        if _val:
            os.environ[_v] = _val

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from incentive_mm import (STATUS_DIR, Alerter, log,  # noqa: E402
                          RESTART_HANDOFF_FILE, RESTART_HANDOFF_MAX_AGE_SECS,
                          RESTART_REQUEST_FILE, INSTANCE, MARKET_USD_CAP, MARKET_USD_CAP_SERIES,
                          market_usd_cap_now,
                          FALLBACK_CUTOFF_FILE)
import imm_sibling  # noqa: E402

STATUS_PATH = os.path.join(STATUS_DIR, "status_incentive_mm.json")
STATE_PATH = os.path.join(STATUS_DIR, "imm_health_alert_state.json")
# THE MIRROR (Jack 2026-12-05, MIRROR_RUNBOOK.md). Run with IMM_INSTANCE=b
# (run_imm_health_alert_b_hidden.vbs, task 'KL imm health-alert b') this
# watches the mirror instead: its status dir (incentive_mm's STATUS_DIR, so
# its own state file and orders log), its task, its python (the one with
# "--instance b"), its own account's shard cash (kalshi_reads signs as
# IMM_INSTANCE's account) and "[mirror b]" before every subject. The
# outside heartbeat stays A's run's: one box, one ping.
TASK = os.environ.get("IMM_HEALTH_TASK", "KL incentive_mm" + (
    "" if INSTANCE == imm_sibling.PRIMARY else f" {INSTANCE}"))
# Cycles run about once a minute; 6 minutes is ~6 missed cycles, comfortably
# past normal jitter (a restart's own startup takes ~60s) but well inside the
# 23 minutes that went unnoticed.
STALE_MIN = float(os.environ.get("IMM_HEALTH_STALE_MIN", "6"))
# Three reads 1s apart span ~2s. The bot's write window is milliseconds, so a
# collision cannot survive all three; a genuinely dead/corrupt file fails all
# three and still alerts, only ~2s later.
READ_TRIES = int(os.environ.get("IMM_HEALTH_READ_TRIES", "3"))
READ_RETRY_SECS = float(os.environ.get("IMM_HEALTH_READ_RETRY_SECS", "1.0"))
# A DELIBERATE RESTART IS NOT AN OUTAGE (2026-10-01). restart_imm.ps1 -Task
# now stops the launcher first (task Ready) and waits up to a cycle for the
# bot to hand its book over and exit; the relaunch then takes ~1-2 min to
# bring python back. A planned code-change exit leaves python down ~30-90s
# the same way. While a fresh request or handoff file says a restart is
# under way, "task not Running" and "process gone" read as "restarting"
# instead of paging DOWN and then UP. Bounded: past RESTARTING_MAX_SECS on the
# request (the script's own 600s wait plus slack) or
# RESTART_HANDOFF_MAX_AGE_SECS on the handoff, a restart that never completed
# alerts as usual. A stale heartbeat on a live process is never excused.
RESTART_REQUEST_PATH = os.path.join(STATUS_DIR, RESTART_REQUEST_FILE)
RESTART_HANDOFF_PATH = os.path.join(STATUS_DIR, RESTART_HANDOFF_FILE)
RESTARTING_MAX_SECS = float(os.environ.get("IMM_HEALTH_RESTARTING_MAX_SECS", "660"))
# THE RESTART HOLDS THE TASK (Jack 2026-12-06: "Yes, fix it"). -Task kills the
# launcher chain (task Ready) ~25 s before it writes the request, and a probe
# in that gap emailed "IMM DOWN: task Ready (launcher exited)" and then the
# recovery (11/27 19:55Z, 11/30 14:46Z, 12/06 23:20Z). The script now writes
# this hold before it kills anything and removes it when it ends (the
# watchdog honours it too); a fresh one reads as restarting, bounded by
# RESTARTING_MAX_SECS like the request. Named here, not in incentive_mm: the
# bot never reads it.
RESTART_HOLD_FILE = "restart_in_progress.json"
RESTART_HOLD_PATH = os.path.join(STATUS_DIR, RESTART_HOLD_FILE)
# A DEPLOY RESTART IS NOT AN OUTAGE EITHER (2026-11-25, review R-261124-04;
# Jack: "also fix the 'worth knowing' issues"). The bot exits on its own when
# its source changes (a synced deploy) and the launcher -- still Running --
# brings python back within ~1-2 min, with no request or handoff file. All 4
# DOWN lines on 11/24 and 8 on the 11/25 morning were that gap, or a probe
# whose two PowerShell reads both came back empty (task "?"), each with a
# heartbeat under 3 minutes old: a DOWN email and a recovered email each time.
# While the heartbeat is this fresh, "no python + launcher Running" reads as
# restarting and "task state unreadable" as unknown, not DOWN; past it they
# alert as before. A launcher that is NOT Running with no python is still the
# 2026-08-05 crash shape and alerts at once. 0 turns the grace off.
RESTART_GRACE_MIN = float(os.environ.get("IMM_HEALTH_RESTART_GRACE_MIN", "3"))

# THE PROCESS READ IS CONFIRMED (Jack 2026-12-12: "fix the false DOWN alert too").
# 12/12 04:37:11Z "DOWN -- PROCESS GONE -- pid=NONE task=Running heartbeat=3.4m",
# then "OK -- alive" at 04:40:17Z, and the bot never stopped: it logged every
# minute 04:34-04:40Z and placed orders at 04:37:00Z. One Get-CimInstance read came
# back empty on a busy box while a slow cycle had aged the heartbeat just past the
# restart grace above, and one empty read was taken as death -- the 08/05 status
# read's mistake (READ_TRIES) made on the process list. Now a missing pid is read
# again (PID_TRIES reads, PID_RETRY_SECS apart), and one still missing is checked
# against the bot's own log: a line python wrote itself ("<time>Z [IMM] ...", the
# cmd redirect of its output) in the last LOG_ALIVE_SECS means it is running, the
# probe reads "alive" and says so. A python that died stops writing, so a real
# crash still pages, at the next probe (~3 min) at the latest.
# IMM_HEALTH_PID_TRIES=1 skips the re-read; IMM_HEALTH_LOG_ALIVE_SECS=0 the log check.
PID_TRIES = max(1, int(os.environ.get("IMM_HEALTH_PID_TRIES", "2")))
PID_RETRY_SECS = float(os.environ.get("IMM_HEALTH_PID_RETRY_SECS", "5"))
LOG_ALIVE_SECS = float(os.environ.get("IMM_HEALTH_LOG_ALIVE_SECS", "90"))
LOG_ALIVE_TAIL_BYTES = 1 << 20
_LOG_ALIVE_RE = re.compile(rb"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})Z \[IMM\]", re.M)


def bot_log_age_secs(now_ts=None):
    """Seconds since python last wrote a line of its own ("<time>Z [IMM] ...") to
    the bot's newest log in STATUS_DIR, read from the log's last MiB; None when
    there is no log, no such line there, or the read fails."""
    try:
        logs = _bot_logs(STATUS_DIR)
        if not logs:
            return None
        size = os.path.getsize(logs[-1])
        with open(logs[-1], "rb") as f:
            f.seek(max(0, size - LOG_ALIVE_TAIL_BYTES))
            stamps = _LOG_ALIVE_RE.findall(f.read())
        if not stamps:
            return None
        last = datetime.strptime(stamps[-1].decode("ascii"), "%Y-%m-%d %H:%M:%S") \
            .replace(tzinfo=timezone.utc).timestamp()
        return (time.time() if now_ts is None else now_ts) - last
    except Exception:                                # noqa: BLE001  a check, never a crash
        return None


def read_pid() -> str:
    """The bot's python pid, re-read up to PID_TRIES times when a read comes
    back empty (THE PROCESS READ IS CONFIRMED); '' when every read was empty."""
    pid = ""
    for attempt in range(PID_TRIES):
        pid = _ps(pid_query(INSTANCE))
        if pid:
            break
        if attempt < PID_TRIES - 1:
            time.sleep(PID_RETRY_SECS)
    return pid


def restart_in_progress(now_ts=None) -> bool:
    """A planned restart's hold, request or handoff file, fresh enough to
    explain a missing process or a task that is not Running."""
    now_ts = time.time() if now_ts is None else now_ts
    for path, limit in ((RESTART_HOLD_PATH, RESTARTING_MAX_SECS),
                        (RESTART_REQUEST_PATH, RESTARTING_MAX_SECS),
                        (RESTART_HANDOFF_PATH, RESTART_HANDOFF_MAX_AGE_SECS)):
        try:
            if 0 <= now_ts - os.path.getmtime(path) <= limit:
                return True
        except OSError:
            pass
    return False


# A FRESH START IS NOT AN OUTAGE (Jack 2026-12-07: "Yes, build them"). The
# mirror's first live start emailed "IMM DOWN: heartbeat unreadable" at
# 09:59:35 ET with its task Running and its python up: the bot writes its
# status file after each cycle, and its first cycle ended at 10:01:39, 3.4
# minutes after the task started (the recovery email followed at 10:04).
# Within START_GRACE_MIN of the TASK's last start, a task that is Running
# with no status file, or one written before that start (a previous run's),
# reads as "starting", not DOWN. The task's start, not python's: a launcher
# that relaunches a crashing python keeps its task's start, so a crash loop
# still alerts once the grace is over. A status file this run wrote is judged
# as before; a task that is not Running still alerts at once. 0 turns it off.
START_GRACE_MIN = float(os.environ.get("IMM_HEALTH_START_GRACE_MIN", "10"))


def task_start_query(task: str) -> str:
    """PowerShell printing when `task` last started, as unix seconds."""
    return (f"$i = Get-ScheduledTaskInfo -TaskName '{task}' -ErrorAction SilentlyContinue; "
            "if ($i -and $i.LastRunTime) { "
            "([DateTimeOffset]$i.LastRunTime).ToUnixTimeSeconds() }")


def task_started_at():
    """When the bot's task last started (unix seconds), or None unread."""
    out = _ps(task_start_query(TASK))
    try:
        return float(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


def start_grace(state: str, hb_ts, now_ts=None):
    """" (task started Xm ago; ...)" while a fresh task start explains a
    missing or previous-run heartbeat (hb_ts None or older than the start),
    else None (see START_GRACE_MIN)."""
    if START_GRACE_MIN <= 0 or state != "Running":
        return None
    now_ts = time.time() if now_ts is None else now_ts
    started = task_started_at()
    if started is None or not 0 <= now_ts - started <= START_GRACE_MIN * 60.0:
        return None
    if hb_ts is not None and hb_ts >= started:
        return None                    # this run's own heartbeat: judged as usual
    return (f" (task started {(now_ts - started) / 60.0:.1f}m ago; its first "
            f"status not written yet)")


def _ps(cmd: str) -> str:
    # -ExecutionPolicy Bypass (2026-12-17): Windows PowerShell 5.1 runs Restricted on this box
    # (PowerShell 7 is RemoteSigned), and pid_query dot-sources imm_proc_cmdline.ps1 -- refused
    # without it, as every KL task's own powershell already passes
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-Command", cmd],
                           capture_output=True, text=True, timeout=45)
        return r.stdout.strip()
    except Exception:
        return ""


# THE COMMAND LINE WMI CAN'T READ (Jack 2026-12-17: "Build it"). The bot's task runs S4U above
# this probe's integrity level, so WMI reads its python's command line empty: from 12/15 22:55Z
# to 12/17 16:15Z, 496 of this probe's 497 passes found no pid, and 488 called the live bot
# "restarting" on its heartbeat alone. The query now fills an empty command line from a
# query-limited read (imm_proc_cmdline.ps1, the read psutil makes).
# Off: IMM_CMDLINE_FALLBACK=0.
PROC_CMDLINE_PS1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "imm_proc_cmdline.ps1")


def pid_query(instance: str) -> str:
    """PowerShell printing the pid of `instance`'s bot python. THE MIRROR:
    the other bot's python never counts -- A's command line has no
    --instance (or --instance a), a mirror's has --instance <letter>: the
    rule of restart_imm.ps1's Get-ImmInstanceOf (test_imm_chain_instance)."""
    if instance == imm_sibling.PRIMARY:
        which = "$_.CommandLine -notmatch '\\s--instance[\\s=]+[b-z]\\b'"
    else:
        which = f"$_.CommandLine -match '\\s--instance[\\s=]+{instance}\\b'"
    return (f". '{PROC_CMDLINE_PS1}'; "
            "$r = @(Get-CimInstance Win32_Process -Filter \"Name like '%python%'\"); "
            "if (Get-Command Add-QueryLimitedCommandLines -ErrorAction SilentlyContinue) { "
            "$r = @(Add-QueryLimitedCommandLines $r) }; "
            "($r | Where-Object { $_.CommandLine -like '*incentive_mm.py*' -and " + which + " } | "
            "Select-Object -First 1).ProcessId")


def probe():
    """(ok, headline, detail) — read-only."""
    pid = read_pid()
    state = _ps(f"(Get-ScheduledTask -TaskName '{TASK}').State")
    # RETRY, don't cry wolf. The bot rewrites this file every ~11s via
    # os.replace(), and on Windows a reader landing inside that swap gets
    # PermissionError. Treating one failed read as death emailed a false
    # "IMM DOWN" at 2026-08-05 23:38:48Z — the same second the file's own
    # updated_at was stamped. A dead bot stays unreadable across retries; a
    # write collision does not, so re-read before concluding anything.
    err = None
    for attempt in range(READ_TRIES):
        try:
            with open(STATUS_PATH, encoding="utf-8") as f:
                st = json.load(f)
            hb = datetime.strptime(st.get("updated_at", ""), "%Y-%m-%dT%H:%M:%SZ") \
                .replace(tzinfo=timezone.utc)
            age = (datetime.now(timezone.utc) - hb).total_seconds() / 60.0
            break
        except Exception as e:
            err = e
            if attempt < READ_TRIES - 1:
                time.sleep(READ_RETRY_SECS)
    else:
        # a fresh task start has no status file until its first cycle ends
        g = start_grace(state, None) if isinstance(err, FileNotFoundError) else None
        if g:
            return (True, "starting", f"no status file yet; task={state} "
                    f"pid={pid or 'NONE'}" + g)
        return (False, "heartbeat unreadable",
                f"{type(err).__name__} reading {STATUS_PATH} on "
                f"{READ_TRIES} attempts; task={state or '?'} "
                f"pid={pid or 'NONE'}")

    base = f"pid={pid or 'NONE'} task={state or '?'} heartbeat={age:.1f}m"
    if (not pid or state != "Running") and restart_in_progress():
        return True, "restarting", base + " (planned restart under way)"
    fresh = RESTART_GRACE_MIN > 0 and age <= RESTART_GRACE_MIN
    if not pid and fresh and state == "Running":
        return True, "restarting", base + " (deploy restart: launcher up, python coming back)"
    if not state and fresh:
        return True, "alive" if pid else "restarting", base + " (task state unread; heartbeat fresh)"
    if (not pid or age > STALE_MIN) and state == "Running":
        # a fresh task start: the status file is a previous run's
        g = start_grace(state, hb.timestamp())
        if g:
            return True, "starting", base + g
    if not pid:
        log_age = bot_log_age_secs() if LOG_ALIVE_SECS > 0 else None
        if log_age is not None and log_age <= LOG_ALIVE_SECS:
            # THE PROCESS READ IS CONFIRMED: python is writing its log
            return True, "alive", base + (f" (process list read empty {PID_TRIES}x; "
                                          f"the bot logged {max(0.0, log_age):.0f}s ago)")
        return False, "PROCESS GONE", base
    if not state and LOG_ALIVE_SECS > 0:
        # AN UNREAD TASK STATE IS CONFIRMED TOO (review R-261214-02; Jack
        # 2026-12-15: "fix"). 12/14 21:58 ET "DOWN -- task -- pid=165928 task=?
        # heartbeat=7.1m (launcher exited)", three minutes into the 21:55 deploy
        # restart: python was up, the Get-ScheduledTask read came back empty on a
        # busy box, and the old run's heartbeat had aged past the grace while the
        # new run's first cycle ran (0 dark minutes that day). An empty state is
        # no reading, not "exited": it is checked against the bot's own log, as a
        # missing pid is above. A python writing its log is running; a silent one
        # pages, under its own name. A state that reads Ready, Disabled or Queued
        # is judged as before. IMM_HEALTH_LOG_ALIVE_SECS=0 restores the old reading.
        log_age = bot_log_age_secs()
        if log_age is not None and log_age <= LOG_ALIVE_SECS:
            return True, "alive", base + (f" (task state unread; the bot logged "
                                          f"{max(0.0, log_age):.0f}s ago)")
        return False, "TASK STATE UNREAD", base + (
            " (no bot log line found)" if log_age is None
            else f" (task state unread; the bot last logged {log_age:.0f}s ago)")
    if state == "Ready" and LOG_ALIVE_SECS > 0:
        # A TASK THAT READS READY OVER A BOT STILL WRITING ITS LOG IS NOT DOWN
        # (review R-261217-11; Jack 2026-12-19: "Do 1,2"). From 12/17 22:04Z the
        # task read Ready while its launcher (started 2 s after the task's last
        # run) kept supervising the bot: Task Scheduler had stopped tracking the
        # chain at the elevated restart. This probe then wrote "DOWN -- task
        # Ready -- ... (launcher exited)" every five minutes for two days (288
        # lines on 12/18 against 997 clean cycles, 0 dark minutes), so a real
        # outage would have changed nothing in the log or the inbox. A Ready task
        # is now checked against the bot's own log, as an empty pid and an unread
        # state are above: a python that logged inside LOG_ALIVE_SECS is running,
        # and the line says UNKNOWN (what holds the bot up is not the task); a
        # silent one pages as before. Disabled and Queued are judged as before.
        # IMM_HEALTH_LOG_ALIVE_SECS=0 restores the old reading.
        log_age = bot_log_age_secs()
        if log_age is not None and log_age <= LOG_ALIVE_SECS:
            return True, "UNKNOWN", base + (f" (task reads Ready, yet the bot logged "
                                            f"{max(0.0, log_age):.0f}s ago: its launcher "
                                            f"is not running under the task)")
    if state != "Running":
        return False, f"task {state}", base + " (launcher exited)"
    if age > STALE_MIN:
        return False, f"HEARTBEAT STALE {age:.0f}m", base + " (wedged?)"
    return True, "alive", base


def load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(d: dict) -> None:
    try:
        os.makedirs(STATUS_DIR, exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, STATE_PATH)
    except OSError as e:
        log(f"! health-alert state write failed: {e}")


CREDITS_PATH = os.path.join(STATUS_DIR, "reward_credits.csv")
# 3 since 2026-12-26 (Jack: "Yes", to a daily pull of the rewards Kalshi has paid). The recon
# reads them at 07:50 ET every day, and since 8/1 no two days in a row went without a credit, so a
# ledger over 3 days behind means the pull is failing. It was 8, then 30, while the ledger grew
# only when a rewards statement was pasted; he is not asked for one (12/18), and the email still
# asks for nothing.
CREDIT_STALE_DAYS = 3


def check_credit_staleness(alerter, state: dict, now: str) -> None:
    """Alert when the reward-credit ledger stops being updated.

    reward_credits.csv is the record of money actually PAID. The daily pull
    (imm_reward_recon.pull_credits, task "KL imm program-history") fills it
    from Kalshi's own credit list, and refuses to write on a read it can't
    trust. Nothing else would show that it stopped: the digest and the
    calibration would quietly reconcile against an older ledger.

    At most one email per day, and never raises — a health alerter must not
    die on a side check."""
    try:
        if not os.path.exists(CREDITS_PATH):
            return
        latest = ""
        with open(CREDITS_PATH, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                d = (row.get("credit_date") or "").strip()
                if d > latest:
                    latest = d
        if not latest:
            return
        today = datetime.now(timezone.utc).date()
        behind = (today - datetime.strptime(latest, "%Y-%m-%d").date()).days
        if behind <= CREDIT_STALE_DAYS:
            if state.pop("credit_alert_date", None):
                log(f"credit ledger inside its {CREDIT_STALE_DAYS}-day bar (latest {latest})")
            return
        if state.get("credit_alert_date") == today.isoformat():
            return                       # already warned today
        state["credit_alert_date"] = today.isoformat()
        log(f"! credit ledger {behind}d stale (latest {latest})")
        alerter.send_message(
            f"The daily pull of paid rewards is not getting through: the ledger is "
            f"{behind} days old as of {now}. Nothing to do on your side.\n\n"
            f"  Latest credit in reward_credits.csv: {latest}\n"
            f"  Why it stopped: the last 'credits:' or 'credit pull FAILED' line of\n"
            f"  {os.path.join(STATUS_DIR, 'reward-recon-task.log')}\n"
            f"  (task KL imm program-history, 07:50 ET)\n\n"
            f"Reward figures since then are the bot's own estimates, not checked "
            f"against what Kalshi paid. Quoting is not affected.\n",
            subject=f"IMM reward ledger {behind}d stale")
    except Exception as e:
        log(f"! credit staleness check failed ({e}); continuing")


# SHARD CASH (Jack 2026-10-15: "email alert me if a shard ever runs out of
# cash"). Kalshi splits the account's cash by exchange shard (0 default,
# 1 combos, 2 crypto/commodities, 3 baseball/basketball/tennis). Cash on one
# shard cannot back an order on another, and resting orders reserve nothing,
# so a dry shard shows up only as bots quietly failing: every MLB MVP order
# was refused on the unfunded shard 3 for two days (10/13-10/15), and the
# crypto fleets sat out the end of September on a dry shard 2. Two triggers,
# per shard:
#   * LOW: a shard that has ever held cash is under its floor
#     (IMM_SHARD_CASH_FLOORS "shard:dollars,...", default shard 0 $3,000,
#     the mirror's $1,000; any other shard IMM_SHARD_CASH_FLOOR_OTHER, $100);
#   * REFUSED: at least IMM_SHARD_REFUSAL_MIN orders in the IMM orders log
#     refused for cash since the last run. This catches a shard that was
#     never funded, which LOW cannot.
# One email per shard per IMM_SHARD_REALERT_HOURS while it lasts, then an
# all-clear once the shard is back over SHARD_RECOVER_MULT x its floor.
# Read-only: it never moves money; the transfer command in the email is
# Jack's to run. balance_breakdown is ACCOUNT-WIDE, so a subaccount's cash
# counts on its shard (the sniper's $300 sits on shard 0).
# SHARD 0 AT $3,000 (Jack 2026-12-31: "adjust from 5k to 3k", the same day as
# "Yes" to $1,000 -> $5,000). At $1,000 it came after the bot was already short:
# one market's orders may add $2,500 (MARKET_USD_CAP) and one order takes at
# most 90% of its shard's free cash (SHARD_CASH_FIT), so under $2,778 the usual
# market is cut. $3,000 is just ahead of that; it does not fund the after-events
# FX and Treasury strikes, which may ask $5,000-8,000 each, nor the bids refused
# on 11/30 ($3,300-4,600, before the $2,500 cap). The measure is the cash itself.
# Collateral Kalshi has handed back early is spendable and is not netted out:
# the payouts it was advanced against cover it. The mirror keeps $1,000: its
# account was planned with about $5k on shard 0 (MIRROR_RUNBOOK.md).
SHARD_FLOORS_DEFAULT = "0:3000"
SHARD_FLOORS_DEFAULT_MIRROR = "0:1000"
SHARD_NAMES = {0: "default: the IMM's main book, KXHIGH",
               1: "combos",
               2: "crypto + commodities: the crypto bots",
               3: "sports (baseball, basketball, tennis): the IMM's MLB MVPs"}
SHARD_FLOOR_OTHER = float(os.environ.get("IMM_SHARD_CASH_FLOOR_OTHER", "100"))
SHARD_REALERT_HOURS = float(os.environ.get("IMM_SHARD_REALERT_HOURS", "6"))
SHARD_REFUSAL_MIN = int(os.environ.get("IMM_SHARD_REFUSAL_MIN", "3"))
SHARD_RECOVER_MULT = 1.25
# The orders log runs ~235 MB a day: it is read incrementally from a saved
# offset, and at most this much per run (after a long sleep, the newest part)
SHARD_LOG_READ_MAX = 30 * 1024 * 1024
# Kalshi's wording for a refusal for cash (crypto_touch_mm's markers)
CASH_REFUSAL_MARKERS = ("insufficient", "balance_too_low", "available_balance")
SHARD_TOPUP_DOLLARS = 500.0
# RETIRED shards (Jack 2026-12-06, on shard 1, combos, $0 since 11/14: "its
# retired."). An empty retired shard is the plan, not a problem: it sends no
# LOW alert, and a LOW alert still open closes without an email (an
# all-clear would say the cash came back). REFUSED still alerts: an order
# refused for cash there means something still trades on a shard Jack
# retired. IMM_SHARD_CASH_RETIRED="1,3" replaces the list; "" retires none.
SHARD_RETIRED_DEFAULT = "1"
HERE = os.path.dirname(os.path.abspath(__file__))


def shard_retired(spec: str = None) -> set:
    """{shard} Jack retired, from IMM_SHARD_CASH_RETIRED ("1,3")."""
    if spec is None:
        spec = os.environ.get("IMM_SHARD_CASH_RETIRED", SHARD_RETIRED_DEFAULT)
    out = set()
    for part in spec.split(","):
        try:
            out.add(int(part))
        except ValueError:
            continue
    return out


def shard_floors(spec: str = None) -> dict:
    """{shard: floor $} from IMM_SHARD_CASH_FLOORS ("0:3000,3:200")."""
    if spec is None:
        spec = os.environ.get("IMM_SHARD_CASH_FLOORS",
                              SHARD_FLOORS_DEFAULT if INSTANCE == imm_sibling.PRIMARY
                              else SHARD_FLOORS_DEFAULT_MIRROR)
    out = {}
    for part in spec.split(","):
        k, _, v = part.partition(":")
        try:
            out[int(k)] = float(v)
        except ValueError:
            continue
    return out


def _kalshi_get(path: str, params: dict = None):
    import kalshi_reads                  # lazy: tests never reach the network
    return kalshi_reads.kalshi_get(path, params)


def read_shard_cash(get=None) -> dict:
    """{exchange_index: free cash $} from /portfolio/balance's breakdown."""
    js = (get or _kalshi_get)("/portfolio/balance") or {}
    return {int(r["exchange_index"]): float(r["balance"])
            for r in js.get("balance_breakdown") or []}


def new_cash_refusals(sc: dict, status_dir: str, today: str) -> list:
    """The IMM orders log's reject rows refused for cash since the last run.
    sc["log"] = [file name, byte offset]; the first run starts at the end
    (no alerts on history). A UTC day roll finishes yesterday's file first.
    Only whole lines are consumed; a half-written last line waits."""
    name = f"orders_{today}.jsonl"
    pos = sc.get("log")
    if not pos:
        path = os.path.join(status_dir, name)
        sc["log"] = [name, os.path.getsize(path) if os.path.exists(path) else 0]
        return []
    todo = [(pos[0], int(pos[1]))]
    if pos[0] != name:
        todo.append((name, 0))
    rows = []
    for fname, off in todo:
        path = os.path.join(status_dir, fname)
        if not os.path.exists(path):
            continue
        size = os.path.getsize(path)
        if size < off:                   # replaced or truncated
            off = 0
        skip_first = size - off > SHARD_LOG_READ_MAX
        if skip_first:
            log(f"[IMM-HEALTH] shard cash: {fname} ran {size - off} bytes ahead; "
                f"reading its last {SHARD_LOG_READ_MAX} only")
            off = size - SHARD_LOG_READ_MAX
        with open(path, "rb") as f:
            f.seek(off)
            chunk = f.read(size - off)
        end = chunk.rfind(b"\n") + 1
        lines = chunk[:end].split(b"\n")
        if skip_first:
            lines = lines[1:]            # the seek landed mid-line
        for raw in lines:
            if b'"reject"' not in raw:
                continue
            if not any(m.encode() in raw.lower() for m in CASH_REFUSAL_MARKERS):
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            body = str(row.get("error_body") or "").lower()
            if row.get("kind") == "reject" and any(m in body for m in CASH_REFUSAL_MARKERS):
                rows.append(row)
        sc["log"] = [fname, off + end]
    return rows


def _event_shard(sc: dict, event: str, get, ticker: str = ""):
    """The event's exchange shard (cached in state), None when unreadable.
    The orders log's event_ticker is the bot's own grouping, which for a
    four-part ticker is not Kalshi's event: KXMLBSERIESHR-26TBMILWS-
    TBBWILLIAMSON15-1 logs KXMLBSERIESHR-26TBMILWS-TBBWILLIAMSON15, the event
    is KXMLBSERIESHR-26TBMILWS, and the read 404'd into "an unknown shard"
    (2026-10-26). A failed event read falls back to the market's own record,
    which carries exchange_index too."""
    cache = sc.setdefault("event_shard", {})
    if event in cache:
        return cache[event]
    shard, errs = None, []
    reads = [(f"/events/{event}", "event")] + ([(f"/markets/{ticker}", "market")] if ticker else [])
    for path, key in reads:
        try:
            shard = int(((get(path) or {}).get(key) or {})["exchange_index"])
            break
        except Exception as e:
            errs.append(f"{path}: {e!r}")
    if shard is None:
        log(f"[IMM-HEALTH] ! shard lookup failed for {event}: {'; '.join(errs)}")
        return None
    cache[event] = shard
    for k in list(cache)[:-300]:         # bounded, oldest first
        del cache[k]
    return shard


def transfer_command(src: int, dst: int, dollars: float) -> str:
    """The one-liner Jack ran on 10/15 to move cash between shards
    (amount in centicents: $1 = 10,000). For the mirror it pins
    IMM_INSTANCE inside the python it runs, so it moves the MIRROR's cash
    and leaves no IMM_INSTANCE behind in Jack's shell."""
    body = ("{'source': 'event_contract', 'destination': 'event_contract', "
            f"'amount': {int(round(dollars * 10000))}, "
            f"'source_exchange_shard': {src}, 'destination_exchange_shard': {dst}" + "}")
    pin = ("" if INSTANCE == imm_sibling.PRIMARY
           else f"import os; os.environ['IMM_INSTANCE'] = '{INSTANCE}'; ")
    return ("python -c \"import sys, json; " + pin + "sys.path.insert(0, r'" + HERE + "'); "
            "import kalshi_subaccount as ks; print(ks.client().post("
            "path='/portfolio/intra_exchange_instance_transfer', body=json.dumps("
            + body + ")))\"")


def _all_shards_line(cash: dict) -> str:
    return " | ".join(f"{n} = ${v:,.2f}" for n, v in sorted(cash.items()))


def _shard_problem_message(n, v, floor, series: dict, cash: dict, now: str,
                           rec: dict, retired: bool = False) -> tuple:
    label = f"shard {n}" if n is not None else "an unknown shard"
    name = SHARD_NAMES.get(n, "")
    nref = sum(series.values())
    if retired:
        subj = f"Kalshi {label} is retired, but {nref} bot orders were refused for cash on it"
    elif v is None:
        subj = f"Kalshi {label}: {nref} bot orders refused for cash"
    elif v < 1.0:
        subj = f"Kalshi {label} out of cash: ${v:,.2f}"
    elif v < floor:
        subj = f"Kalshi {label} low on cash: ${v:,.2f} (floor ${floor:,.0f})"
    else:
        subj = f"Kalshi {label}: {nref} bot orders refused for cash (${v:,.2f} left)"
    lines = [f"Kalshi exchange {label}" + (f" ({name})" if name else "")
             + (f" has ${v:,.2f} of free cash as of {now}. Its alert floor is ${floor:,.0f}."
                if v is not None else f": the shard could not be read, as of {now}.")]
    if nref:
        top = ", ".join(f"{s} {c}" for s, c in sorted(series.items(), key=lambda x: -x[1])[:8])
        lines.append(f"Bot orders refused for cash on it since the last check: {nref} ({top}).")
    lines.append(f"All shards: {_all_shards_line(cash)}")
    lines.append("Cash on one shard cannot back an order on another, and resting orders "
                 "reserve nothing, so the bots on this shard keep getting refused (the "
                 "crypto bots hold their quotes instead) until it is topped up.")
    if retired:
        lines.append(f"Shard {n} is retired (IMM_SHARD_CASH_RETIRED), so the question is "
                     f"which bot still places orders on it, not whether to fund it.")
    if n is not None and n != 0:
        lines.append(f"To move ${SHARD_TOPUP_DOLLARS:,.0f} from shard 0 to shard {n} (you run "
                     f"this; nothing moves automatically; change the amount as needed, "
                     f"$1 = 10,000):\n\n  {transfer_command(0, n, SHARD_TOPUP_DOLLARS)}")
    elif n == 0:
        donors = [(m, w) for m, w in cash.items() if m != 0 and w >= 2 * SHARD_FLOOR_OTHER]
        if donors:
            src = max(donors, key=lambda x: x[1])[0]
            lines.append(f"Shard 0 is the main pool: deposit to the account, or move spare "
                         f"cash back from shard {src} (you run this; change the amount as "
                         f"needed, $1 = 10,000):\n\n  "
                         f"{transfer_command(src, 0, SHARD_TOPUP_DOLLARS)}")
        else:
            lines.append("Shard 0 is the main pool: deposit to the account.")
    if retired:
        lines.append(f"Flagged since {rec.get('since', now)}. Next reminder in "
                     f"{SHARD_REALERT_HOURS:g}h while refusals continue; the alert closes "
                     f"without an email after {SHARD_REALERT_HOURS:g}h with none.")
    else:
        lines.append(f"Flagged since {rec.get('since', now)}. Next reminder in "
                     f"{SHARD_REALERT_HOURS:g}h while it lasts; an all-clear follows once the "
                     f"shard is back over ${floor * SHARD_RECOVER_MULT:,.0f}.")
    return subj, "\n\n".join(lines)


def check_shard_cash(alerter, state: dict, now: str, get=None,
                     status_dir: str = None, now_ts: float = None,
                     send: bool = True) -> list:
    """Email when a Kalshi exchange shard runs out of cash (see SHARD CASH).
    Mutates state["shard_cash"]. Returns the (subject, body) pairs sent, or
    that would be sent with send=False. Never raises: a health alerter must
    not die on a side check."""
    out = []
    try:
        get = get or _kalshi_get
        status_dir = status_dir or STATUS_DIR
        now_ts = time.time() if now_ts is None else now_ts
        sc = state.setdefault("shard_cash", {})
        cash = read_shard_cash(get)
        today = datetime.fromtimestamp(now_ts, timezone.utc).strftime("%Y-%m-%d")
        refused = {}                     # shard (None = unknown) -> {series: n}
        for r in new_cash_refusals(sc, status_dir, today):
            ev = r.get("event_ticker") or str(r.get("ticker", "")).rsplit("-", 1)[0]
            n = _event_shard(sc, ev, get, str(r.get("ticker") or "")) if ev else None
            per = refused.setdefault(n, {})
            s = r.get("series") or "?"
            per[s] = per.get(s, 0) + 1
        funded = set(sc.get("funded") or []) | {n for n, v in cash.items() if v >= 1.0}
        sc["funded"] = sorted(funded)
        floors = shard_floors()
        retired = shard_retired()
        alerts = sc.setdefault("alerts", {})
        keys = set(cash) | set(refused) | {None if k == "?" else int(k) for k in alerts}
        for n in sorted(keys, key=lambda x: (x is None, x if x is not None else 0)):
            v = cash.get(n)
            floor = floors.get(n, SHARD_FLOOR_OTHER)
            series = refused.get(n, {})
            low = v is not None and n in funded and v < floor and n not in retired
            hit = sum(series.values()) >= SHARD_REFUSAL_MIN
            key = "?" if n is None else str(n)
            rec = alerts.get(key)
            if low or hit:
                rec = rec or {"since": now}
                if hit:
                    rec["refused"] = True
                alerts[key] = rec
                if now_ts - rec.get("sent_ts", 0) >= SHARD_REALERT_HOURS * 3600:
                    msg = _shard_problem_message(n, v, floor, series, cash, now, rec,
                                                 retired=n in retired)
                    out.append(msg)
                    rec["sent_ts"] = now_ts
                    log(f"[IMM-HEALTH] ! {msg[0]}")
                    if send:
                        alerter.send_message(msg[1], subject=msg[0])
            elif rec is not None and n in retired and (
                    not rec.get("refused")
                    or now_ts - rec.get("sent_ts", 0) >= SHARD_REALERT_HOURS * 3600):
                # RETIRED: a LOW alert closes at once, a REFUSED one after a
                # quiet re-alert window; no all-clear (no cash came back)
                del alerts[key]
                log(f"[IMM-HEALTH] shard {n} is retired: its open cash alert (since "
                    f"{rec.get('since', '?')}) closed without an email")
            elif rec is not None and v is not None and v >= floor * SHARD_RECOVER_MULT:
                subj = f"Kalshi shard {n} cash OK again: ${v:,.2f}"
                body = (f"Kalshi exchange shard {n} has ${v:,.2f} of free cash again as of "
                        f"{now} (alert floor ${floor:,.0f}; flagged since "
                        f"{rec.get('since', '?')}).\n\nAll shards: {_all_shards_line(cash)}")
                out.append((subj, body))
                del alerts[key]
                log(f"[IMM-HEALTH] {subj}")
                if send:
                    alerter.send_message(body, subject=subj)
    except Exception as e:
        log(f"[IMM-HEALTH] ! shard cash check failed ({e!r}); continuing")
    return out


# WAVE TRIMS (Jack 2026-12-09: "i want alerts when wave skill is trimming due to not enough
# cash"). The bot's SHARD CASH FIT sizes a new order down to SHARD_CASH_FIT (90%) of its shard's
# free cash -- Kalshi checks each order alone against that cash, resting orders reserve nothing --
# and logs "shard cash fit: T SIDE a x -> b x @ px ($A -> $B; one order may cost $C: 90% of shard
# N's $D free)" when a fit starts or moves 20%+. Every run reads the bot log's new lines; a fit of
# a market on the wave list (post_vote_dead_books.json) that cuts WAVE_TRIM_MIN_CUT (5%) or more
# of its contracts opens a per-shard alert:
#   * an email at once: the trimmed sides of the last WAVE_TRIM_WINDOW_HOURS, what they asked for
#     and got, and the cash that would rest them all (the biggest asked order / 90%), with the
#     transfer to run (Jack's: nothing moves automatically);
#   * a reminder every WAVE_TRIM_REALERT_HOURS while new trims keep coming;
#   * an all-clear once none came for WAVE_TRIM_CLEAR_HOURS and the shard's free cash funds the
#     biggest order trimmed (the alert closes quietly if no email went out).
# The first run starts at the log's end (no alerts on history); a new log file (a restart) is
# read from its start after the old one is finished.
# Measured 12/09: shard 2 at $894 held 219 of the crypto wave's 272 sides to $805 an order (64%
# of their listed contracts) and refused a $950 bid; shard 0's 2028 primary bids asked for
# $6-15k orders and were fitted to $4.4-6.4k. IMM_WAVE_TRIM_ALERT=0 turns it off.
# ASKED UP TO THE MARKET $ CAP (Jack 2026-12-12: "i thought the cap is $2.5k, so why is it
# trimming?", then "yes fix the email"): the bot's MARKET $ CAP (MARKET_USD_CAP, $2,500 a
# market) runs AFTER the cash fit, so a fit line's "asked" is the size before that cap. At 09:34Z
# 12/12 a 2028 primary bid asked 121,473 contracts ($7,167) and the fit rested $2,428: the email
# named a $7,167 ask and said shard 0 needed $7,963 free, when no order there rests over $2,500
# and $2,778 would fund it; the all-clear waited for the same $7,963. Now a side asks at most
# MARKET_USD_CAP here (its contracts scaled down by the same ratio), a fit that rests the cap or
# more is no trim, and the cash needed and the all-clear are worked from the capped ask.
WAVE_TRIM_ALERT = os.environ.get("IMM_WAVE_TRIM_ALERT", "1").strip() != "0"
WAVE_TRIM_MIN_CUT = float(os.environ.get("IMM_WAVE_TRIM_MIN_CUT", "0.05"))
WAVE_TRIM_WINDOW_HOURS = float(os.environ.get("IMM_WAVE_TRIM_WINDOW_HOURS", "6"))
WAVE_TRIM_REALERT_HOURS = float(os.environ.get("IMM_WAVE_TRIM_REALERT_HOURS", "6"))
WAVE_TRIM_CLEAR_HOURS = float(os.environ.get("IMM_WAVE_TRIM_CLEAR_HOURS", "2"))
# A record with no trim for this long closes quietly (its markets may be gone: the bot logs a fit
# only when it starts or moves 20%+, so quiet alone never says the cash came back)
WAVE_TRIM_FORGET_HOURS = float(os.environ.get("IMM_WAVE_TRIM_FORGET_HOURS", "48"))
WAVE_TRIM_FIT_SHARE = 0.9          # the bot's SHARD_CASH_FIT: one order <= 90% of free cash
WAVE_TRIM_LIST_FILE = "post_vote_dead_books.json"
WAVE_TRIM_TOP = 12                 # trims named in the email
_FIT_RE = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\dZ) .*?shard cash fit: (\S+) (BID|ASK) (\d+)x -> (\d+)x "
    r"@ ([\d.]+)c \(\$([\d,]+) -> \$([\d,]+); one order may cost \$([\d,]+): \d+% of shard "
    r"(\d+)'s \$([\d,]+) free")


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def parse_fit_line(line: str):
    """A bot "shard cash fit:" log line as a dict, else None."""
    m = _FIT_RE.search(line)
    if not m:
        return None
    try:
        ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None
    return {"ts": ts, "ticker": m.group(2), "side": m.group(3).lower(),
            "want": int(m.group(4)), "got": int(m.group(5)), "px": float(m.group(6)),
            "want_usd": _num(m.group(7)), "got_usd": _num(m.group(8)),
            "cap": _num(m.group(9)), "shard": int(m.group(10)), "free": _num(m.group(11))}


def _bot_logs(status_dir: str) -> list:
    """The bot's own logs in `status_dir` (incentive-mm-<date>.log), oldest write first."""
    paths = glob.glob(os.path.join(status_dir, "incentive-mm-20*.log"))
    return sorted(paths, key=lambda p: (os.path.getmtime(p), p))


def new_fit_lines(wt: dict, status_dir: str) -> list:
    """The bot log's "shard cash fit:" lines since the last run, parsed. wt["log"] = [file name,
    byte offset]; the first run starts at the newest log's end. When the bot starts a new log
    (a restart), the old one is finished and the new one read from its start. Only whole lines
    are consumed; a half-written last line waits."""
    logs = _bot_logs(status_dir)
    if not logs:
        return []
    newest = os.path.basename(logs[-1])
    pos = wt.get("log")
    if not pos:
        wt["log"] = [newest, os.path.getsize(logs[-1])]
        return []
    todo = [(pos[0], int(pos[1]))]
    if pos[0] != newest:
        todo.append((newest, 0))
    out = []
    for fname, off in todo:
        path = os.path.join(status_dir, fname)
        if not os.path.exists(path):
            continue
        size = os.path.getsize(path)
        if size < off:                   # replaced or truncated
            off = 0
        skip_first = size - off > SHARD_LOG_READ_MAX
        if skip_first:
            log(f"[IMM-HEALTH] wave trims: {fname} ran {size - off} bytes ahead; "
                f"reading its last {SHARD_LOG_READ_MAX} only")
            off = size - SHARD_LOG_READ_MAX
        with open(path, "rb") as f:
            f.seek(off)
            chunk = f.read(size - off)
        end = chunk.rfind(b"\n") + 1
        lines = chunk[:end].split(b"\n")
        if skip_first:
            lines = lines[1:]            # the seek landed mid-line
        for raw in lines:
            if b"shard cash fit:" not in raw:
                continue
            fit = parse_fit_line(raw.decode("utf-8", "replace"))
            if fit is not None:
                out.append(fit)
        wt["log"] = [fname, off + end]
    return out


def wave_list_tickers(status_dir: str):
    """The tickers on the wave list, or None when it cannot be read."""
    try:
        with open(os.path.join(status_dir, WAVE_TRIM_LIST_FILE), encoding="utf-8") as f:
            mk = (json.load(f) or {}).get("markets")
        return set(mk) if isinstance(mk, dict) else None
    except (OSError, ValueError):
        return None


def _market_cap_of(ticker: str) -> float:
    """The bot's market $ cap on one market: its series' own ($5,000 on the FX and Treasury *EVENT
    strikes, Jack 2026-12-18), else MARKET_USD_CAP; 0 = off. More where the wave tuner stepped the
    strike past its series' own, close to $1 (its "usd_max"; up to $8,000, Jack 2026-12-19)."""
    if not MARKET_USD_CAP or MARKET_USD_CAP <= 0:
        return 0.0
    own = float(MARKET_USD_CAP_SERIES.get(str(ticker or "").split("-")[0].upper(), MARKET_USD_CAP))
    return max(own, float(market_usd_cap_now(ticker)))


def capped_fit(f: dict) -> dict:
    """A parsed fit with its ask cut to its market's cap (the bot's market $ cap, applied after the
    cash fit): want_usd at most the cap, want scaled by the same ratio and never under got. The
    bot's own ask stays in want_raw_usd. Unchanged at or under the cap or with the cap off;
    applying it twice changes nothing."""
    cap = _market_cap_of(f.get("ticker"))
    w = float(f.get("want_usd") or 0.0)
    if cap <= 0 or w <= cap:
        return f
    g = dict(f)
    g["want"] = max(int(f.get("got") or 0), int(int(f["want"]) * cap / w))
    g["want_usd"] = cap
    g.setdefault("want_raw_usd", w)
    return g


def _is_trim(f: dict) -> bool:
    """A (capped) fit that cut WAVE_TRIM_MIN_CUT or more of the contracts it asked for."""
    return f["got"] <= (1.0 - WAVE_TRIM_MIN_CUT) * f["want"]


def _trim_amount(gap: float) -> float:
    """A transfer that covers `gap`, rounded up to the next $100."""
    return max(100.0, 100.0 * int((gap + 99.99) // 100))


def _own_caps(sides: list) -> dict:
    """{cap $: {series}} of the trimmed sides whose series has its own market $ cap."""
    out: dict = {}
    for s in sides:
        c = _market_cap_of(s["ticker"])
        if c != MARKET_USD_CAP:
            out.setdefault(c, set()).add(s["ticker"].split("-")[0])
    return out


def _wave_trim_message(n: int, rec: dict, cash: dict, now: str) -> tuple:
    sides = sorted(rec["sides"].values(), key=lambda s: -s["want_usd"])
    want = sum(s["want"] for s in sides)
    got = sum(s["got"] for s in sides)
    want_usd = sum(s["want_usd"] for s in sides)
    got_usd = sum(s["got_usd"] for s in sides)
    markets = {s["ticker"] for s in sides}
    biggest = max(s["want_usd"] for s in sides)
    need = biggest / WAVE_TRIM_FIT_SHARE
    v = cash.get(n)
    last = max(sides, key=lambda s: s["ts"])
    name = SHARD_NAMES.get(n, "")
    free_txt = f"${v:,.0f} free" if v is not None else f"${last['free']:,.0f} free at the last trim"
    subj = (f"Wave orders trimmed for cash: shard {n}, {len(sides)} side"
            f"{'' if len(sides) == 1 else 's'} ({free_txt})")
    when = datetime.fromtimestamp(last["ts"], timezone.utc).strftime("%H:%MZ")
    lines = [
        f"The IMM is sizing wave orders down to the cash on Kalshi shard {n}"
        + (f" ({name})" if name else "") + f": one new order may cost at most "
        f"{WAVE_TRIM_FIT_SHARE:.0%} of the shard's free cash, ${last['cap']:,.0f} of "
        f"${last['free']:,.0f} at the last trim ({when}). Kalshi checks each order alone "
        f"against its shard's free cash; resting orders reserve nothing.",
        f"Trimmed in the last {WAVE_TRIM_WINDOW_HOURS:g} h: {len(sides)} side"
        f"{'' if len(sides) == 1 else 's'} on {len(markets)} wave market"
        f"{'' if len(markets) == 1 else 's'}, {got:,} of {want:,} contracts "
        f"({got / max(want, 1):.0%}), ${got_usd:,.0f} of ${want_usd:,.0f}.",
        f"For all of them to rest at full size, shard {n} needs about ${need:,.0f} free (the "
        f"biggest order asked for, ${biggest:,.0f}, / {WAVE_TRIM_FIT_SHARE:.0%})"
        + (f"; it has ${v:,.0f} now." if v is not None else "."),
        "Biggest trims (contracts asked -> rested, price, cost"
        + (f"; an ask counts up to the ${MARKET_USD_CAP:,.0f} market cap"
           + "".join(f" (${c:,.0f} here on {', '.join(sorted(ss))})" for c, ss in _own_caps(sides).items())
           + f", which the bot applies "
           f"after this fit" if MARKET_USD_CAP > 0 else "") + "):"]
    rows = [f"  {s['ticker']} {s['side']} {s['want']:,} -> {s['got']:,} @ {s['px']:g}c "
            f"(${s['want_usd']:,.0f} -> ${s['got_usd']:,.0f})" for s in sides[:WAVE_TRIM_TOP]]
    if len(sides) > WAVE_TRIM_TOP:
        rows.append(f"  ... and {len(sides) - WAVE_TRIM_TOP} more")
    lines[-1] += "\n" + "\n".join(rows)
    lines.append(f"All shards: {_all_shards_line(cash)}" if cash else
                 "All shards: the balance read failed this run.")
    gap = need - (v if v is not None else last["free"])
    if n != 0 and gap > 0:
        amt = _trim_amount(gap)
        src = cash.get(0)
        lines.append(
            f"To move ${amt:,.0f} from shard 0 to shard {n} (you run this; nothing moves "
            f"automatically; shard 0's own orders lose the same room"
            + (f", it has ${src:,.0f} free" if src is not None else "") + "):\n\n  "
            + (f"python kalshi_subaccount.py shard {amt:.0f} --from 0 --to {n}"
               if INSTANCE == imm_sibling.PRIMARY else transfer_command(0, n, amt)))
    elif n == 0 and gap > 0:
        lines.append("Shard 0 is the main pool: deposit to the account, or move spare cash "
                     "back from another shard.")
    lines.append(f"Flagged since {rec.get('since', now)}. A reminder every "
                 f"{WAVE_TRIM_REALERT_HOURS:g} h while trims continue; an all-clear once none "
                 f"come for {WAVE_TRIM_CLEAR_HOURS:g} h and the shard funds the biggest trimmed "
                 f"order. IMM_WAVE_TRIM_ALERT=0 turns these off.")
    return subj, "\n\n".join(lines)


def check_wave_trims(alerter, state: dict, now: str, get=None, status_dir: str = None,
                     now_ts: float = None, send: bool = True) -> list:
    """Email when the bot trims wave orders for shard cash (see WAVE TRIMS). Mutates
    state["wave_trim"]. Returns the (subject, body) pairs sent, or that would be sent with
    send=False. Never raises: a health alerter must not die on a side check."""
    out = []
    if not WAVE_TRIM_ALERT:
        return out
    try:
        status_dir = status_dir or STATUS_DIR
        now_ts = time.time() if now_ts is None else now_ts
        wt = state.setdefault("wave_trim", {})
        shards = wt.setdefault("shards", {})
        fits = new_fit_lines(wt, status_dir)
        if fits:
            wave = wave_list_tickers(status_dir)
            if wave is None:
                log("[IMM-HEALTH] ! wave trims: the wave list could not be read; "
                    f"{len(fits)} fit line(s) skipped")
                fits = []
            for f in fits:
                f = capped_fit(f)
                if f["ticker"] not in wave or not _is_trim(f):
                    continue
                rec = shards.setdefault(str(f["shard"]), {"since": now, "sides": {}})
                rec["sides"][f"{f['ticker']} {f['side']}"] = f
                rec["last_ts"] = max(float(rec.get("last_ts") or 0.0), f["ts"])
        if not shards:
            return out
        cash = None
        for key in list(shards):
            rec = shards[key]
            n = int(key)
            cut = now_ts - WAVE_TRIM_WINDOW_HOURS * 3600
            own = [_market_cap_of(s["ticker"]) for s in rec["sides"].values()]   # its sides' own caps
            # a side kept from before the market $ cap counted is capped (and judged) again
            rec["sides"] = {k: c for k, c in ((k, capped_fit(s)) for k, s in rec["sides"].items())
                            if c["ts"] >= cut and _is_trim(c)}
            if rec["sides"]:
                rec["biggest"] = max(s["want_usd"] for s in rec["sides"].values())
            if MARKET_USD_CAP > 0 and rec.get("biggest"):
                # no side left to say which market it was: bounded when its sides were last read
                rec["biggest"] = min(float(rec["biggest"]),
                                     max(own or [float(MARKET_USD_CAP), *MARKET_USD_CAP_SERIES.values()]))
            if now_ts - float(rec.get("last_ts") or 0.0) >= WAVE_TRIM_FORGET_HOURS * 3600:
                log(f"[IMM-HEALTH] wave trims: shard {n}'s alert (since {rec.get('since', '?')}) "
                    f"closed: no trim for {WAVE_TRIM_FORGET_HOURS:g} h")
                del shards[key]
                continue
            if cash is None:
                try:
                    cash = read_shard_cash(get)
                except Exception as e:
                    log(f"[IMM-HEALTH] ! wave trims: balance read failed ({e!r})")
                    cash = {}
            fresh = [s for s in rec["sides"].values() if s["ts"] > rec.get("sent_ts", 0.0)]
            if fresh and now_ts - rec.get("sent_ts", 0.0) >= WAVE_TRIM_REALERT_HOURS * 3600:
                msg = _wave_trim_message(n, rec, cash, now)
                out.append(msg)
                rec["sent_ts"] = now_ts
                log(f"[IMM-HEALTH] ! {msg[0]}")
                if send and alerter is not None:
                    alerter.send_message(msg[1], subject=msg[0])
                continue
            quiet = now_ts - float(rec.get("last_ts") or 0.0) >= WAVE_TRIM_CLEAR_HOURS * 3600
            biggest = float(rec.get("biggest") or 0.0)
            v = cash.get(n)
            if quiet and v is not None and v * WAVE_TRIM_FIT_SHARE >= biggest:
                if rec.get("sent_ts"):
                    subj = f"Wave orders funded again: shard {n} (${v:,.0f} free)"
                    body = (f"No wave order on Kalshi shard {n} has been trimmed for cash for "
                            f"{WAVE_TRIM_CLEAR_HOURS:g} h, and its ${v:,.0f} of free cash funds "
                            f"the biggest order trimmed (${biggest:,.0f} at "
                            f"{WAVE_TRIM_FIT_SHARE:.0%}) as of {now}. Flagged since "
                            f"{rec.get('since', '?')}.\n\nAll shards: {_all_shards_line(cash)}")
                    out.append((subj, body))
                    log(f"[IMM-HEALTH] {subj}")
                    if send and alerter is not None:
                        alerter.send_message(body, subject=subj)
                del shards[key]
    except Exception as e:
        log(f"[IMM-HEALTH] ! wave trim check failed ({e!r}); continuing")
    return out


class MirrorSubjects:
    """THE MIRROR: every email the mirror's run sends says which bot it is
    about, "[mirror b] IMM DOWN: ..."; everything else is the Alerter's."""

    def __init__(self, inner, label: str):
        self._inner, self._label = inner, label

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def send_message(self, body, subject="", *args, **kwargs):
        return self._inner.send_message(body, f"{self._label} {subject}".strip(),
                                        *args, **kwargs)


HEARTBEAT_ENV = "IMM_HEARTBEAT_URL"
HEARTBEAT_TIMEOUT_SECS = 10


def heartbeat(body: str = "") -> bool:
    """Ping the outside heartbeat (see OUTSIDE HEARTBEAT); True when it
    answered. No URL configured = nothing to do. A failed ping is logged and
    swallowed: the email alerting below must still run, and a missed ping is
    exactly what the outside check exists to notice."""
    url = (os.environ.get(HEARTBEAT_ENV) or _env_from_registry(HEARTBEAT_ENV)).strip()
    if not url:
        return False
    try:
        req = urllib.request.Request(url, data=body.encode("utf-8")[:10000],
                                     method="POST")
        with urllib.request.urlopen(req, timeout=HEARTBEAT_TIMEOUT_SECS) as r:
            r.read()
        return True
    except Exception as e:
        log(f"[IMM-HEALTH] ! heartbeat ping failed: {e!r}")
        return False


# THE CUTOFF BREAKER (review R-261211-01; Jack 2026-12-13: "R-261211-01 do it"): the bot's
# ticker-date stand-down (FALLBACK CUTOFFS) is off while its breaker holds, and on 12/11-12/13
# it held 32 h with nothing said. The bot keeps when it tripped and the events it counted on
# FALLBACK_CUTOFF_FILE; held FALLBACK_ALERT_MIN minutes this emails, again every
# FALLBACK_REALERT_HOURS while it holds, and an all-clear when it resets (only after an email).
# IMM_FALLBACK_BREAKER_ALERT=0 turns it off.
FALLBACK_ALERT = os.environ.get("IMM_FALLBACK_BREAKER_ALERT", "1").strip() != "0"
FALLBACK_ALERT_MIN = float(os.environ.get("IMM_FALLBACK_BREAKER_MAX_MIN", "60") or 60)
FALLBACK_REALERT_HOURS = 6.0


def check_fallback_breaker(alerter, state: dict, now: str, path: str = None,
                           now_ts: float = None, send: bool = True) -> list:
    """Email when the bot's cutoff breaker has held FALLBACK_ALERT_MIN minutes. Returns the
    (subject, body) pairs it sent, or would send with send=False. Never raises."""
    out = []
    try:
        if not FALLBACK_ALERT or FALLBACK_ALERT_MIN <= 0:
            return out
        now_ts = time.time() if now_ts is None else float(now_ts)
        try:
            with open(path or FALLBACK_CUTOFF_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return out
        if not isinstance(data, dict):
            return out
        rec = state.get("fallback_breaker") or {}
        at = data.get("tripped_at")
        held = (now_ts - float(at)) if (data.get("tripped") is True
                                        and isinstance(at, (int, float))) else None
        if held is None:
            if rec.get("emailed"):
                since = datetime.fromtimestamp(rec["tripped_at"], timezone.utc)
                out.append((
                    "IMM: ticker-date stand-downs back on (cutoff breaker reset)",
                    f"The bot's cutoff breaker reset as of {now}: events on an unconfirmed "
                    f"ticker date stand down again. It had held since {since:%Y-%m-%d %H:%MZ}."))
            if send:
                state.pop("fallback_breaker", None)
            return _fallback_send(alerter, out, send)
        if held < FALLBACK_ALERT_MIN * 60.0:
            return out
        if rec.get("tripped_at") != at:
            rec = {"tripped_at": at, "emailed": None}
        if rec.get("emailed") and now_ts - rec["emailed"] < FALLBACK_REALERT_HOURS * 3600.0:
            return out
        counted = data.get("counted") or [None, None, []]
        n_un, n_all, names = (counted + [None, None, []])[:3]
        names = [str(x) for x in (names or [])]
        listed = "\n".join(f"  {x}" for x in names[:20]) or "  (not on the file)"
        more = (f"\n  and {n_un - 20} more" if isinstance(n_un, int) and n_un > 20 else "")
        since = datetime.fromtimestamp(float(at), timezone.utc)
        ev = names[0] if names else "<EVENT>"
        out.append((
            f"IMM: ticker-date stand-down off for {held / 3600.0:.0f} h (cutoff breaker)",
            f"As of {now} the bot's cutoff breaker has held for {held / 3600.0:.1f} h "
            f"(since {since:%Y-%m-%d %H:%MZ}).\n\n"
            f"While it holds, no event on an unconfirmed ticker date stands down: the bot reads "
            f"{n_un} of {n_all} ticker-dated events with no Kalshi expiration backing their date "
            f"as a data fault (Kalshi dropping the field), not as {n_un} bad dates.\n\n"
            f"The events it counts:\n{listed}{more}\n\n"
            f"To check one: python kalshi_reads.py events/{ev} --public -- if its markets carry "
            f"an expected_expiration_time, the field is there and these are real unconfirmed "
            f"dates (a family whose dates a series rule should set), not a data fault.\n\n"
            f"Nothing here acts on its own. IMM_FALLBACK_BREAKER_ALERT=0 turns this email off."))
        if send:
            rec["emailed"] = now_ts
            state["fallback_breaker"] = rec
        return _fallback_send(alerter, out, send)
    except Exception as e:      # noqa: BLE001 -- a side check never stops the alerter
        log(f"! cutoff breaker check failed ({e!r}); continuing")
        return out


def _fallback_send(alerter, msgs: list, send: bool) -> list:
    if send and alerter is not None:
        for subj, body in msgs:
            log(f"! {subj}")
            alerter.send_message(body, subject=subj)
    return msgs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--status", action="store_true", help="print, send nothing")
    ap.add_argument("--test", action="store_true", help="force a test email")
    ap.add_argument("--shards", action="store_true",
                    help="dry-run the shard-cash check: print, send and save nothing")
    ap.add_argument("--wave-trims", action="store_true",
                    help="dry-run the wave-trim check over the newest bot log's last "
                         "IMM_WAVE_TRIM_WINDOW_HOURS: print, send and save nothing")
    args = ap.parse_args(argv)

    if args.wave_trims:
        now_dt = datetime.now(timezone.utc)
        logs = _bot_logs(STATUS_DIR)
        if not logs:
            print("no bot log")
            return 1
        st = {"wave_trim": {"log": [os.path.basename(logs[-1]),
                                    max(0, os.path.getsize(logs[-1]) - SHARD_LOG_READ_MAX)]}}
        msgs = check_wave_trims(None, st, now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), send=False)
        print(f"wave trims, last {WAVE_TRIM_WINDOW_HOURS:g} h of {os.path.basename(logs[-1])}: "
              f"{len(msgs)} email(s)")
        for subj, body in msgs:
            print(f"\n=== WOULD SEND: {subj}\n{body}")
        return 0

    if args.shards:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        st = copy.deepcopy(load_state())
        print(f"shard cash: {_all_shards_line(read_shard_cash())}")
        for subj, body in check_shard_cash(None, st, now, send=False):
            print(f"\n=== WOULD SEND: {subj}\n{body}")
        return 0

    scheduled = not (args.status or args.test or args.shards)
    mirror = INSTANCE != imm_sibling.PRIMARY
    ping = scheduled and not mirror        # one box, one ping: A's run's
    try:
        ok, headline, detail = probe()
    except Exception as e:
        if ping:
            heartbeat(f"probe failed: {e!r}")
        raise
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log(f"[IMM-HEALTH] {'OK' if ok else 'DOWN'} — {headline} — {detail}")
    if ping:
        heartbeat(f"IMM {'OK' if ok else 'DOWN'} -- {headline} -- {detail}")
    if args.status:
        return 0

    alerter = Alerter("IMM-HEALTH", live=True)
    if mirror:
        alerter = MirrorSubjects(alerter, f"[mirror {INSTANCE}]")
    if args.test:
        alerter.send_message(f"IMM health test at {now}\n{headline} — {detail}",
                             subject="IMM health: test")
        return 0
    if not alerter.enabled:
        log("! alert credentials not configured — cannot email")
        return 1

    prev = load_state()

    # Credit-ledger staleness. Deliberately runs BEFORE the transition check
    # below, which returns early whenever the bot's up/down state is unchanged
    # — a stale ledger has nothing to do with whether the process is alive.
    check_credit_staleness(alerter, prev, now)
    # Shard cash, same reason: independent of the bot's up/down transitions.
    check_shard_cash(alerter, prev, now)
    # Wave orders the bot trimmed for shard cash (Jack 2026-12-09), the same.
    check_wave_trims(alerter, prev, now)
    # The cutoff breaker held an hour (R-261211-01, Jack 2026-12-13), the same.
    check_fallback_breaker(alerter, prev, now)

    was_ok = prev.get("ok")
    if was_ok is not None and bool(was_ok) == ok:
        save_state(prev)              # keep any credit-alert bookkeeping
        return 0                      # no transition, stay quiet

    if not ok:
        who = f" (the mirror, instance {INSTANCE})" if mirror else ""
        body = (f"incentive_mm{who} looks DOWN as of {now}.\n\n"
                f"  {headline}\n  {detail}\n\n"
                f"Automatic recovery: run_watchdog_hidden.vbs runs every 15 "
                f"minutes and restarts '{TASK}' when it sits in "
                f"Ready, so this should self-heal within ~15 min. If it does "
                f"not, the launcher itself is wedged and needs a manual "
                f"Start-ScheduledTask.\n\n"
                f"This alerter does not restart anything.")
        subj = f"IMM DOWN: {headline}"
    else:
        down_since = prev.get("since", "?")
        body = (f"incentive_mm is back up as of {now}.\n\n  {detail}\n\n"
                f"Was down since {down_since}.")
        subj = "IMM recovered"
    alerter.send_message(body, subject=subj)
    # Merge, don't replace: check_credit_staleness records its own last-alert
    # date in this dict and a bare overwrite would re-arm it every transition.
    save_state({**prev, "ok": ok, "since": now, "headline": headline})
    return 0


if __name__ == "__main__":
    sys.exit(main())
