#!/usr/bin/env python3
r"""imm_review.py -- the deterministic half of the IMM daily review.

Jack 2026-11-25: "create a skill that on a daily basis goes through IMM bot in
incredible detail and evaluates the prior day from a wholistic standpoint
including overall performance, any attractive markets that counterfactually
should have quoted that didnt, making sure all relevant data is tracked logged
and continaully analyzed to improve the quoting strategies, and scans the
system itself for any bugs / errors, and suggests fixes to me in a morning
email. the goal is a self-improving system that compounds on itself over time
and maximizes risk-adjusted returns with minimal involvement."

This file gathers, checks and remembers. It never judges, trades, edits the
bot, restarts anything or sends mail. The skill (.claude/skills/imm-daily-review)
reads what it writes and judges; send_imm_review.py sends the email; the
launcher (run_imm_daily_review.ps1) runs the three every morning.

    python imm_review.py collect [--day YYYY-MM-DD]     # evidence pack for an ET day
    python imm_review.py ledger list [--all]            # open findings
    python imm_review.py ledger show ID
    python imm_review.py ledger due [--day D]           # shipped items due a re-measure
    python imm_review.py ledger stats
    python imm_review.py ledger ingest --day D [--file F]   # the skill's findings.json
    python imm_review.py ledger decide ID approved|rejected|deferred --note "..." [--by jack]
    python imm_review.py ledger ship ID --ref <commit> [--note "..."]
    python imm_review.py ledger close ID --status closed|fixed-elsewhere|wontfix|reverted|false-positive --note "..."
    python imm_review.py ledger recheck ID --on YYYY-MM-DD [--note "..."]   # a promise to look again
    python imm_review.py watch list [--all] | eval [--day D] | retire W-... --note "..."
    python imm_review.py changes list [--all] | show KEY | sync | readout KEY [--day D]
    python imm_review.py changes add SHA | skip KEY --note "..." | verdict KEY worked|hurt|... --note "..."
    python imm_review.py changes scope KEY [--series A,B] [--family F] [--group G] [--event E] [--wave W]
                                 [--pattern RX] [--book] [--metric net|rew|pnl|...] [--expect "..."]
                                 [--expect-usd-day N]
    python imm_review.py measure (--pattern REGEX | --family NAME) --split YYYY-MM-DD[THH:MM ET]
                                 [--before 7] [--after 7] [--split-day auto|after|out]
    python imm_review.py put findings.json|review.md --day D  < content   # the unattended run's writes

Everything it writes lives under REVIEW_DIR (run-logs/incentive-mm/daily_review,
untracked, so the 30-min sync never touches it):
    <D>/evidence.json, <D>/evidence.md     the pack (collect)
    <D>/findings.json, <D>/review.md       written by the skill
    <D>/ids.json                           fingerprint -> ledger id (ingest)
    ledger.jsonl                           the append-only findings ledger
    scorecard.csv                          one row per reviewed ET day
    error_signatures.json                  bot-log fingerprints per day (new / spiking)
    counterfactual.jsonl                   each day's missed-market predictions
    config_manifest.jsonl, config_store/   versions of the reloadable config files
    task_state.json                        the previous run's scheduled-task results
    lessons.md                             what the unattended runs learned (curated later)
    watches.json, watch_results.jsonl      the review's own read-only checks and their history
                                           (added by the skill through findings.json "watches")
    changes.jsonl                          the change registry: every IMM change, when it went
                                           live, its scope and its 7-day readout and verdict

Basis tags: every number is MEASURED (Kalshi fills / marks / settlements, logs,
files) or MODELLED (the bot's reward estimator, one-reading estimates).
Read-only on the bot: no Kalshi calls, no writes outside REVIEW_DIR. Section 6c reads
the day's email headers over IMAP, read-only, from the account the alerts go to
(IMM_REVIEW_EMAIL=0 turns it off); the pack keeps senders and subjects, never a body.
"""
from __future__ import annotations

import argparse
import ast
import calendar
import csv
import email
import email.header
import email.utils
import glob
import gzip
import hashlib
import io
import itertools
import json
import math
import os
import pickle
import random
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter, defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

# Day files older than 35 days are .gz (imm_log_retention, R-261124-03): a
# re-run for an old day finds and opens them through imm_logfiles.
import imm_logfiles  # noqa: E402
import payout_floor  # noqa: E402

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - tzdata is installed on the box
    ET = timezone(timedelta(hours=-5))

try:  # the task console is cp1252: never die on a glyph
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")
except Exception:
    pass

VERSION = "1.0"
HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Paths (configure() re-derives them; tests point them at a temp dir)
# ---------------------------------------------------------------------------
LIVE_REPO = STATUS_DIR = REVIEW_DIR = DASH_DIR = CACHE_DIR = ARCHIVE_DIR = RUN_LOGS = MOAT_DIR = ""
BALANCE_CSV = ""              # the portfolio digest's 07:00 ET firm rows (section 0b)


MEMORY_DIR = ""
# the change registry's per-process caches (section 12): per-day event sums of
# the day archive, program supply per day, the bot's module closure
_REG_DAYS: dict = {}
_HOURLY_RUNS: dict = {}       # ensure_hourly: one fill per collect (the moat and ideas sections share it)
_SUPPLY_CACHE: dict = {}
_SUPPLY_BASIS: dict = {}       # day -> "complete" | "capped": how that day's program_history read Kalshi's list
_BOT_MODULES = None
_BOOK_MEMO: dict = {}          # sec_books: the config timeline, the wave lists, each day's partition
_POOL_MEMO: dict = {}          # pool_share: the program list's pass, by the file's size and mtime


def configure(status_dir: Optional[str] = None, review_dir: Optional[str] = None,
              repo: Optional[str] = None, memory_dir: Optional[str] = None) -> None:
    global LIVE_REPO, STATUS_DIR, REVIEW_DIR, DASH_DIR, CACHE_DIR, ARCHIVE_DIR, RUN_LOGS, MOAT_DIR, MEMORY_DIR
    global _BOT_MODULES, BALANCE_CSV
    _REG_DAYS.clear()
    _HOURLY_RUNS.clear()
    _SUPPLY_CACHE.clear()
    _SUPPLY_BASIS.clear()
    _BOOK_MEMO.clear()
    _POOL_MEMO.clear()
    _BOT_MODULES = None
    LIVE_REPO =repo or os.environ.get("IMM_REVIEW_REPO") or r"C:\Users\jackd\Documents\KL"
    # Claude Code's project memory for the repo: the notes other sessions write
    # (section 11 lists the ones written on the review day)
    MEMORY_DIR = memory_dir or os.environ.get("IMM_REVIEW_MEMORY_DIR") or os.path.join(
        os.path.expanduser("~"), ".claude", "projects", re.sub(r"[^A-Za-z0-9]", "-", LIVE_REPO), "memory")
    STATUS_DIR = status_dir or os.environ.get("IMM_STATUS_DIR") or os.path.join(
        LIVE_REPO, "run-logs", "incentive-mm")
    REVIEW_DIR = review_dir or os.environ.get("IMM_REVIEW_DIR") or os.path.join(
        STATUS_DIR, "daily_review")
    DASH_DIR = os.path.join(STATUS_DIR, "dashboard")
    CACHE_DIR = os.path.join(DASH_DIR, "cache")
    ARCHIVE_DIR = os.path.join(CACHE_DIR, "day_archive")
    RUN_LOGS = os.path.dirname(os.path.normpath(STATUS_DIR))
    MOAT_DIR = os.path.join(REVIEW_DIR, "moat")
    # the whole firm's 07:00 ET rows, every account and engine (section 0b, the north star)
    BALANCE_CSV = os.environ.get("IMM_REVIEW_BALANCE_CSV") or os.path.join(
        LIVE_REPO, "portfolio_daily", "balance_history.csv")


configure()

# The dashboard's per-market day rows (imm_dashboard.DAY_FIELDS / FX_KEYS).
DAY_FIELDS = ("rew", "pnl", "real", "du", "xfer", "fills", "cts", "usd", "mk", "mk_n",
              "mk_cts", "rest", "pos0", "pos1", "mk0", "mk1", "settled", "cr", "cs", "fx")
FX_KEYS = ("fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts", "mt", "mt_cts")
SUM_KEYS = ("rew", "pnl", "real", "du", "xfer", "fills", "cts", "usd", "mk", "mk_n", "mk_cts",
            "rest", "cr", "cs") + FX_KEYS

# Sinks the bot writes per UTC day (IMM_LOGGING.md + the newer ones in code).
SINKS = ("cycle_log", "orders", "fills", "realized", "settlements", "marks", "selection_events",
         "selection_snapshot", "floor_state", "guard_skips", "config_history", "toxic_halts",
         "ws_stale", "ws_sweep", "join_wait", "back_of_line", "risk_dry", "heightened",
         "ws_tape", "ws_group", "ws_cand", "comp_hedge", "book_depth")

# The scheduled IMM jobs' own logs (agent survey 11/25), relative to RUN_LOGS.
TASK_LOGS = (
    ("new-programs", "incentive-mm/new-programs-task.log"),
    ("earnings-overrides", "incentive-mm/earnings-overrides-task.log"),
    ("back-of-line", "incentive-mm/back-of-line-task.log"),
    ("portfolio digest", "portfolio-digest/digest-task.log"),
    ("toxic-halts", "incentive-mm/toxic-halts-task.log"),
    ("opportunistic", "incentive-mm/opportunistic-task.log"),
    ("carbon-arc", "incentive-mm/carbon-arc-task.log"),
    ("lone-ref", "incentive-mm/lone-ref-task.log"),
    ("program-history", "incentive-mm/reward-recon-task.log"),
    ("comp lead", "incentive-mm/comp-lead-task.log"),
    ("rt-settled", "incentive-mm/rt-settled-task.log"),
    ("join-wait", "incentive-mm/join-wait-task.log"),
    ("cheap-report", "incentive-mm/cheap-report-task.log"),
    ("family-watch", "incentive-mm/family-watch.log"),
    ("saturday-tracker", "incentive-mm/saturday-tracker-task.log"),
    ("dashboard", "incentive-mm/dashboard/dashboard-task.log"),
    ("fair-marks", "incentive-mm/fair-marks-task.log"),
)
TASK_LOG_ERR = re.compile(r"FAILED|Traceback|timed out|unavailable|PermissionError|"
                          r"WinError|UnicodeEncodeError|Too Many Requests|\bERROR\b|send: FAILED")

# Monitor stores: (label, file, field whitelist). Each is {day: {...}} or {"days": {...}}.
MONITORS = (
    ("toxic halts", "toxic_halts_profit.json",
     ("halts_net", "blocked", "forgone", "n_halts", "n_picks", "picks_5m", "picks_now")),
    ("lone-ref guard (dry)", "lone_ref_monitor.json",
     ("level", "verdict", "net", "cost", "holds", "would_net", "let_thru")),
    ("join wait", "join_wait_report.json",
     ("level", "net", "better", "cost", "kept", "joined", "gone")),
    ("back of line", "bol_report.json",
     ("level", "saved", "saved_4h", "avoided_ct", "cost", "bol_amends")),
    # the cheap report keeps rewards, fill_cost and markets a day (11/29: the old
    # whitelist matched rewards alone, so the pack showed no cost and no count)
    ("cheap-side books", "cheap_report.json",
     ("level", "verdict", "net", "rewards", "fill_cost", "markets", "fills", "pnl")),
    ("RT settled strikes", "rt_settled_report.json",
     ("level", "verdict", "net", "rewards", "pnl", "swing")),
    ("risk controls", "risk_controls_history.json", ()),
)

# Gap reasons from imm_quote_gaps.classify_and_estimate -> a class the review reasons about.
REASON_CLASSES = (
    ("deliberate", ("blocklist", "frozen", "excluded family", "yielded to manual")),
    ("not enrolled", ("not in allowlist",)),
    ("capacity", ("capacity",)),
    ("unread", ("not read",)),          # imm_quote_gaps: no book read reached it (R-261124-22)
    ("economics", ("under payout floor", "under rate floor", "zero est yield",
                   "admission clock", "no-new")),
    ("market screen", ("screened",)),
    ("open scan", ("open-scan", "open scan")),
)
# Single-reading estimates realise ~0.71-0.74x of themselves at admission
# (incentive_mm.py comment at the admission clock). Replaced by the measured
# calibration of our own predictions once there is enough history.
DEFAULT_REALISATION = 0.72

LOG_TS = re.compile(rb"^(\d{4}-\d{2}-\d{2}) (\d{2}):(\d{2}):(\d{2})Z ")
OK_TASK_CODES = {0, 267009, 267011, 267045}
LEDGER_ID = re.compile(r"\bR-\d{6}-\d{2}\b")

STATUSES = ("open", "proposed", "approved", "rejected", "deferred", "shipped", "verified",
            "failed", "inconclusive", "closed", "fixed-elsewhere", "wontfix", "reverted",
            "false-positive")
# false-positive (11/26): a finding the review got wrong, closed as such, so
# its precision is a number rather than a lesson buried in a note
TERMINAL = {"rejected", "verified", "closed", "fixed-elsewhere", "wontfix", "reverted", "false-positive"}
# "allocation" (11/26): a size move from evidence section 14, so its realised /
# predicted ratio is calibrated apart (review_calibration groups by kind)
# "northstar" (2026-12-06): a step toward the north star (section 0b), tied to a
# workstream of moat/northstar.json; its own block in the email, never a card
KINDS = ("bug", "ops", "data", "missed", "loss", "strategy", "experiment", "review", "allocation", "idea",
         "northstar")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _f(v, default: float = 0.0) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def usd_day(v) -> Optional[float]:
    """A registry change's expect_usd_day: its expected move in net $/day, as a size
    (the larger end of a range, either way); None when absent or not a number.
    Section 14 reads it (imm_allocation.gate, R-261205-10)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        x = abs(float(v))
    except (TypeError, ValueError):
        return None
    return round(x, 2) if math.isfinite(x) else None


def _load_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _load_pickle(path: str):
    try:
        with open(path, "rb") as fh:
            return pickle.load(fh)
    except Exception:
        return None


def _iter_jsonl(path: str) -> Iterable[dict]:
    try:
        with imm_logfiles.open_text(imm_logfiles.resolve(path), encoding="utf-8",
                                    errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def _write_text(path: str, text: str) -> None:
    """Whole-file replace, like _write_json: a reader never meets a half-written
    or empty file (11/27: evidence.md was opened, then the render raised, and
    the file stayed at 0 bytes)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    for i in range(5):                 # Windows: a reader can hold the target open
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.5 * (i + 1))
    os.replace(tmp, path)


def _write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True, default=str)
    for i in range(5):                 # Windows: a reader can hold the target open
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.5 * (i + 1))
    os.replace(tmp, path)


def _ts_of(v) -> Optional[float]:
    """epoch seconds from an epoch number or an ISO string (Z or offset)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.timestamp()
    except ValueError:
        try:
            return float(s)
        except ValueError:
            return None


def usd(x, signed: bool = True) -> str:
    x = _f(x)
    if signed:
        return ("-" if x < 0 else "+") + "${:,.2f}".format(abs(x))
    return "${:,.2f}".format(x)


def usd0(x, signed: bool = True) -> str:
    x = _f(x)
    if signed:
        return ("-" if x < 0 else "+") + "${:,.0f}".format(abs(x))
    return "${:,.0f}".format(x)


def cpc(dollars, cts) -> Optional[float]:
    """cents per contract, None without contracts."""
    c = _f(cts)
    return round(_f(dollars) / c * 100.0, 2) if c > 0 else None


def et_bounds(day: date) -> Tuple[float, float]:
    s = datetime.combine(day, dtime(0), tzinfo=ET).timestamp()
    e = datetime.combine(day + timedelta(days=1), dtime(0), tzinfo=ET).timestamp()
    return s, e


def utc_dates(day: date) -> List[str]:
    s, e = et_bounds(day)
    a = datetime.fromtimestamp(s, timezone.utc).date()
    b = datetime.fromtimestamp(e - 1, timezone.utc).date()
    out, d = [], a
    while d <= b:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def prior_et_day(now: Optional[float] = None) -> date:
    n = datetime.fromtimestamp(now if now is not None else time.time(), ET)
    return n.date() - timedelta(days=1)


def et_str(ts: Optional[float], fmt: str = "%m-%d %H:%M") -> str:
    if ts is None:
        return "n/a"
    return datetime.fromtimestamp(ts, ET).strftime(fmt)


def series_of(ticker: str) -> str:
    return (ticker or "").split("-", 1)[0]


_META = None


def event_of(ticker: str) -> str:
    global _META
    if _META is None:
        _META = _load_json(os.path.join(CACHE_DIR, "markets_meta.json"), {}) or {}
    rec = _META.get(ticker)
    if isinstance(rec, dict) and rec.get("ev"):
        return rec["ev"]
    parts = (ticker or "").rsplit("-", 1)
    return parts[0] if len(parts) == 2 else ticker


_FAM_CACHE: Dict[str, Tuple[str, str]] = {}
_FAM_FN = None


def family_of(series: str) -> Tuple[str, str]:
    """(family, group) by the dashboard's rules; series prefix when they can't load."""
    global _FAM_FN
    if series in _FAM_CACHE:
        return _FAM_CACHE[series]
    if _FAM_FN is None:
        try:
            if HERE not in sys.path:
                sys.path.insert(0, HERE)
            import imm_dashboard  # light: constants + pure functions; no bot import
            imm_dashboard.STATUS_DIR = STATUS_DIR
            imm_dashboard.CACHE_DIR = CACHE_DIR
            _FAM_FN = imm_dashboard.family_of
        except Exception:
            _FAM_FN = False
    out = (series, series)
    if _FAM_FN:
        try:
            out = tuple(_FAM_FN(series))[:2]
        except Exception:
            out = (series, series)
    _FAM_CACHE[series] = out
    return out


def _run(cmd: List[str], cwd: Optional[str] = None, timeout: int = 60) -> Tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:  # missing binary, timeout
        return -1, f"{type(e).__name__}: {e}"


def _git(*args: str, timeout: int = 60) -> Tuple[int, str]:
    return _run(["git", "-c", "core.quotepath=off"] + list(args), cwd=LIVE_REPO, timeout=timeout)


def _section(name: str, fn, *a, **kw) -> dict:
    t0 = time.time()
    try:
        out = fn(*a, **kw)
        if not isinstance(out, dict):
            out = {"value": out}
    except Exception as e:
        out = {"error": f"{type(e).__name__}: {e}",
               "trace": traceback.format_exc(limit=4)[-1200:]}
    out["_secs"] = round(time.time() - t0, 1)
    return out


# ---------------------------------------------------------------------------
# Day archive (the dashboard's per-market, per-ET-day rows)
# ---------------------------------------------------------------------------

def archive_days() -> List[str]:
    try:
        return sorted(n[:10] for n in os.listdir(ARCHIVE_DIR)
                      if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", n))
    except OSError:
        return []


def load_archive(iso: str) -> Optional[dict]:
    blob = _load_json(os.path.join(ARCHIVE_DIR, iso + ".json"))
    return blob if isinstance(blob, dict) and isinstance(blob.get("m"), dict) else None


def market_rows(blob: dict) -> Iterable[Tuple[str, dict]]:
    f = blob.get("f") or list(DAY_FIELDS)
    fxk = blob.get("fx") or list(FX_KEYS)
    for t, row in (blob.get("m") or {}).items():
        v = dict(zip(f, row))
        fx = v.get("fx")
        if isinstance(fx, list):
            for k, x in zip(fxk, fx):
                v[k] = x
        yield t, v


def day_totals(blob: dict) -> dict:
    tot = defaultdict(float)
    n = n_rew = n_fill = 0
    for _t, v in market_rows(blob):
        n += 1
        for k in SUM_KEYS:
            tot[k] += _f(v.get(k))
        tot["inv_cts"] += abs(_f(v.get("pos1")))
        if _f(v.get("rew")) > 0:
            n_rew += 1
        if _f(v.get("fills")) > 0:
            n_fill += 1
    out = {k: round(x, 4) for k, x in tot.items()}
    out["net"] = round(tot["rew"] + tot["pnl"], 4)
    out["markets"] = n
    out["markets_rew"] = n_rew
    out["markets_filled"] = n_fill
    out["ok"] = bool(blob.get("ok", True))
    return out


def all_day_totals() -> Dict[str, dict]:
    """{iso: totals} for every archived day; cached by file size+mtime."""
    cache_path = os.path.join(REVIEW_DIR, "archive_totals_cache.json")
    cache = _load_json(cache_path, {}) or {}
    out, dirty = {}, False
    for iso in archive_days():
        p = os.path.join(ARCHIVE_DIR, iso + ".json")
        try:
            st = os.stat(p)
        except OSError:
            continue
        sig = f"{st.st_size}:{int(st.st_mtime)}"
        c = cache.get(iso)
        if c and c.get("sig") == sig:
            out[iso] = c["t"]
            continue
        blob = load_archive(iso)
        if not blob:
            continue
        out[iso] = day_totals(blob)
        cache[iso] = {"sig": sig, "t": out[iso]}
        dirty = True
    if dirty:
        try:
            _write_json(cache_path, cache)
        except OSError:
            pass
    return out


def window_stats(vals: List[float]) -> dict:
    n = len(vals)
    if not n:
        return {"n": 0}
    mean = sum(vals) / n
    sd = statistics.pstdev(vals) if n > 1 else 0.0
    down = [min(v, 0.0) for v in vals]
    dsd = math.sqrt(sum(d * d for d in down) / n) if n else 0.0
    cum = peak = 0.0
    mdd = 0.0
    for v in vals:
        cum += v
        peak = max(peak, cum)
        mdd = min(mdd, cum - peak)
    return {"n": n, "sum": round(sum(vals), 2), "mean": round(mean, 2), "sd": round(sd, 2),
            "sharpe": round(mean / sd * math.sqrt(365), 2) if sd > 0 else None,
            "sortino": round(mean / dsd * math.sqrt(365), 2) if dsd > 0 else None,
            "max_dd": round(mdd, 2), "worst": round(min(vals), 2), "best": round(max(vals), 2),
            "green": sum(1 for v in vals if v > 0)}


# ---------------------------------------------------------------------------
# 1. Scorecard
# ---------------------------------------------------------------------------

def sec_scorecard(day: date) -> dict:
    iso = day.isoformat()
    totals = all_day_totals()
    days = sorted(d for d in totals if d <= iso and totals[d].get("ok", True))
    out: dict = {"day": iso, "basis": {"rew": "MODELLED (bot estimator, pre-floor)",
                                       "pnl": "MEASURED (MTM at last trade, dashboard replay)"}}
    d = totals.get(iso)
    out["day_totals"] = d
    if d is None:
        out["missing_day"] = True
    for label, k in (("7d", 7), ("30d", 30), ("inception", 100000)):
        sel = days[-k:]
        nets = [totals[x]["net"] for x in sel]
        rews = [totals[x]["rew"] for x in sel]
        pnls = [totals[x]["pnl"] for x in sel]
        st = window_stats(nets)
        st["from"] = sel[0] if sel else None
        st["rew_mean"] = round(sum(rews) / len(sel), 2) if sel else None
        st["pnl_mean"] = round(sum(pnls) / len(sel), 2) if sel else None
        st["tax"] = round(-sum(pnls) / sum(rews), 3) if sel and sum(rews) > 0 else None
        rest = [totals[x].get("rest", 0.0) for x in sel]
        st["rest_mean"] = round(sum(rest) / len(sel), 0) if sel else None
        st["net_per_1k_rest"] = (round(st["mean"] / (st["rest_mean"] / 1000.0), 3)
                                 if sel and st.get("rest_mean") else None)
        if label == "30d" and sel:
            worst = min(sel, key=lambda x: totals[x]["net"])
            st["worst_day"] = worst
        out[label] = st
    out["recent"] = [{"d": x, "rew": round(totals[x]["rew"], 2), "pnl": round(totals[x]["pnl"], 2),
                      "net": round(totals[x]["net"], 2), "fills": int(totals[x].get("fills", 0)),
                      "cts": round(totals[x].get("cts", 0.0)), "rest": round(totals[x].get("rest", 0.0))}
                     for x in days[-14:]]
    # the dashboard's own numbers for the day (the page and the 7:00 email use these)
    summ = _load_json(os.path.join(DASH_DIR, "imm_dashboard_summary.json"), {}) or {}
    row = next((r for r in summ.get("days") or [] if r.get("d") == iso), None)
    if row and d:
        out["dash_check"] = {"dash_rew": row.get("rew"), "dash_pnl": row.get("pnl"),
                             "archive_rew": round(d["rew"], 2), "archive_pnl": round(d["pnl"], 2),
                             "diff_rew": round(_f(row.get("rew")) - d["rew"], 2),
                             "diff_pnl": round(_f(row.get("pnl")) - d["pnl"], 2)}
    out["dash_generated"] = summ.get("generated")
    tw = (summ.get("windows") or {}).get("today") or {}
    if tw:
        out["today_so_far"] = {"rew": tw.get("rew"), "pnl": tw.get("pnl"), "fills": tw.get("fills"),
                               "as_of": summ.get("generated_et")}
    st = _load_json(os.path.join(STATUS_DIR, "status_incentive_mm.json"), {}) or {}
    if st:
        out["now"] = {k: st.get(k) for k in (
            "updated_at", "mode", "markets_line", "selected", "reward_est_today",
            "reward_paid_today", "reward_est_lifetime", "reward_paid_lifetime", "unrealized_mtm",
            "unrealized_ext", "inventory_contracts", "pnl_today", "fills_today", "cycles_today",
            "errors_today", "halted_until", "programs_seen")}
        out["now"]["alerts_today"] = st.get("alerts_today")
    cal = _load_json(os.path.join(STATUS_DIR, "reward_calibration.json"), {}) or {}
    if cal:
        fam = ((cal.get("post_amendment") or {}).get("by_family") or {})
        out["calibration"] = {
            "realization_factor": cal.get("realization_factor"),
            "ledger_through": cal.get("ledger_through"), "generated_at": cal.get("generated_at"),
            "by_family": {k: v.get("realization_factor") for k, v in fam.items()
                          if isinstance(v, dict)},
            "recent": cal.get("recent")}
    out["credits"] = credit_ledger(day)
    return out


PAID_GAP_ROWS = 6         # the series named each way beside the paid / estimated total


def paid_gaps(recent: dict) -> tuple:
    """(series paid less than estimated, series paid more), widest first, each
    (series, paid, est), from the calibration's `recent` block: imm_rewards_paid
    has the rule, for this and the two emails."""
    from imm_rewards_paid import gaps
    return gaps(recent)


def credit_ledger(day: date) -> dict:
    path = os.path.join(STATUS_DIR, "reward_credits.csv")
    last = None
    by_day = defaultdict(float)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for r in csv.DictReader(fh):
                cd = (r.get("credit_date") or "")[:10]
                if not cd:
                    continue
                last = cd if last is None or cd > last else last
                if (r.get("kind") or "").lower().startswith("liq"):
                    by_day[cd] += _f(r.get("amount"))
    except OSError:
        return {"error": "reward_credits.csv unreadable"}
    out = {"through": last}
    if last:
        out["age_days"] = (day + timedelta(days=1) - date.fromisoformat(last)).days
        lo = (date.fromisoformat(last) - timedelta(days=6)).isoformat()
        out["last7_credited"] = round(sum(v for k, v in by_day.items() if lo <= k <= last), 2)
    return out


# ---------------------------------------------------------------------------
# 1b. Every strategy: the whole day split by the bot's own strategies, then by
# family (Jack 2026-11-29)
# ---------------------------------------------------------------------------
# Jack 2026-11-29: "does the review email summarize perf of overnight quotes,
# cheap sides, etc? it should ideally capture the entire IMM bot". It did not.
# The pack split the day only by series family (the dashboard's family_of),
# and the bot's strategies -- the nights pilot, the cheap-side books, the
# registry waves, the named events, the CPI pilot, the open-scan tier -- cut
# across the families with no tag, so each reached the email only when the
# model chose to write about it: neither the 11/27 nor the 11/28 review gave a
# night's result, and the cheap-side line carried its rewards alone (the
# report had renamed its other fields).
#
# This section PARTITIONS the day archive's market rows: each market goes to
# the first strategy in the order below that claims it on that day, the rest
# to its family, so the rows sum to the day's total exactly (a mismatch is a
# flag). Membership is the bot's own record of each day:
#   - the config every bot run logged at its start (config_history, kept
#     since 2026-09-06): the AS families' series, windows and end dates (the
#     nights pilot is the AS family MLB), the CPI pilot's series and events,
#     the named events, the open-scan switches;
#   - the wave lists the bot reads (post_vote_dead_books.json): an entry is
#     its wave's from the day it was added to its last period's stop;
#   - the cheap-side book: the cheap report's own markets for the day
#     (cheap_report.json), else cheap_side_books.json by its dates;
#   - the series the open scan graduated (graduate_auto_series.json, from
#     each one's "since"), and the open-scan tier's own markets (is_scan in the
#     day's selection snapshot, read only on a day the config had it on).
# Nothing the bot runs can sit out of the table unseen: every market is in a
# row, and book_flags raises a strategy-shaped config key (an AS family
# switch, a pilot's key, an end date, a quote window) the registry does not
# map, a live strategy that rested nothing all day, and a partition that does
# not tie. IMM_REVIEW_BOOKS=0 turns the section off.
BOOK_AS = (("MLB", "nights", "Nights pilot"), ("VH", "as-vh", "VoteHub nights"),
           ("BB", "as-bb", "Billboard"), ("PICK", "as-pick", "Daily picks"), ("GAS", "as-gas", "Gas test"))
WAVE_LABELS = {
    "w1107-mixed": "Auto wave 11/07 (mixed)", "w1108-mixed": "Auto wave 11/08 (mixed)",
    "w1109-control": "Chamber control", "w1111-elec2028": "2028 primaries",
    "w1111-w28": "2028 races", "w1111-pol": "Politics", "w1111-statenom": "Senate and governor nominees",
    "w1113-fxmetals": "FX and metals after events", "w1114-cryptoev": "Crypto after events",
    "w1119-inx": "S&P 500 after events"}
WAVE_UNTAGGED = "wave:post-vote"          # the 11/04 post-vote list's entries (no registry name)
# a config key shaped like a strategy of its own; each is mapped below to the
# strategy that reports it, or to why it is not one
BOOK_KEY_RX = re.compile(r"^code:(ASTEST_[A-Z0-9]+_ENABLE|[A-Z0-9_]+_PILOT_[A-Z0-9_]+|[A-Z0-9_]+_UNTIL|"
                         r"[A-Z0-9_]+_WINDOW_ET)$")
BOOK_KEYS_KNOWN = {
    "ASTEST_MLB_ENABLE": "nights", "ASTEST_MLB_UNTIL": "nights", "ASTEST_MLB_WINDOW_ET": "nights",
    "ASTEST_VH_ENABLE": "as-vh", "ASTEST_VH_WINDOW_ET": "as-vh",
    "ASTEST_BB_ENABLE": "as-bb", "ASTEST_PICK_ENABLE": "as-pick", "ASTEST_GAS_WINDOW_ET": "as-gas",
    "CPI_PILOT_BLACKOUT_ET": "cpi-pilot", "CPI_PILOT_CUTOFF_BEFORE_CLOSE_DAYS": "cpi-pilot",
    "CPI_PILOT_EVENTS": "cpi-pilot", "CPI_PILOT_FAMILIES": "cpi-pilot", "CPI_PILOT_UNTIL": "cpi-pilot",
    "NEAR_ELECTION_UNTIL": "not a strategy: the Elections family's x3 sizing until its end date (its family row)",
    # R-261207-04: the Pokemon family's dated x2 step for the December listing (POKE_SIZE_BOOST,
    # ended 2026-12-06 05:00Z): a size knob with an end date, read on the family's own row
    "POKE_SIZE_BOOST_UNTIL": "not a strategy: the Pokemon family's dated x2 step until its end date (its family row)",
    # R-261223-04: the 10c / 20c precipitation pull test's last day (its row is in section 1c)
    "PRECIP_DAYS_PULL_UNTIL": "not a strategy: the precipitation pull test's end date (its test row)",
}
_BOOK_CFG_EXTRA = frozenset((
    "code:ASTEST_ENABLE", "code:ASTEST_MLB_SERIES", "code:ASTEST_VH_SERIES", "code:ASTEST_BB_SERIES",
    "code:ASTEST_GAS_STATES", "code:ASTEST_MLB_SIZE_MULT", "code:ASTEST_VH_SIZE_MULT", "code:ASTEST_BB_SIZE_MULT",
    "code:NAMED_EVENTS", "code:NAMED_EVENTS_ENABLE", "code:SCAN_TOP_N", "code:SCAN_DAILY_OPENINGS",
    "code:GRADUATE_AUTO", "IMM_SCAN_TOP_N",
    "code:MARKET_USD_CAP", "code:MARKET_USD_CAP_SERIES"))            # section 6b's $ caps
BOOK_SINCE_MAX_DAYS = 120         # the furthest back "since launch" partitions the archive
BOOK_FAMILY_DAYS = 30             # the families' long window
BOOK_SCAN_DAYS = 7                # the open-scan tier's markets are read for this many days back
# A strategy that ends within this many days after the review day is an extend-or-end decision
# (book_flags; Jack 2026-12-14, after the foot traffic trial's 12/16 end reached no review)
BOOK_ENDING_DAYS = 3
TOD_BLOCKS = (("00-07", 0, 7), ("07-12", 7, 12), ("12-17", 12, 17), ("17-24", 17, 24))   # imm_ideas.BLOCKS


def _cfg_items(v) -> List[str]:
    """The items of a logged set / tuple / list value or a comma list, sorted."""
    if v is None:
        return []
    if isinstance(v, (list, tuple, set, frozenset)):
        return sorted(str(x) for x in v)
    it = _set_items(v)
    if it is not None:
        return it
    s = str(v).strip()
    if not s or s in ("None", "()", "[]", "{}", "set()", "frozenset()"):
        return []
    return sorted(x.strip() for x in s.split(",") if x.strip())


def _cfg_tuple(v) -> Tuple[str, ...]:
    """A logged tuple of strings in its own order: "('20:00', '05:00')"."""
    if isinstance(v, (list, tuple)):
        return tuple(str(x) for x in v)
    return tuple(a or b for a, b in _QUOTED.findall(str(v or "")))


def _cfg_bool(v, default: bool) -> bool:
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    return default if not s else s in ("true", "1", "yes", "on")


def _cfg_num(v) -> Optional[float]:
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _cfg_ts(v) -> Optional[float]:
    """A logged datetime ("2026-12-03 05:00:00+00:00") as epoch seconds."""
    s = str(v or "").strip()
    if not s or s == "None":
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return _ts_of(s)


_NAMED_KEY_RX = re.compile(r"'([A-Z0-9][A-Z0-9.\-]+)':\s*\(")
_NAMED_DT_RX = re.compile(r"datetime\.datetime\(([0-9, ]+)")


def _named_events(v) -> Dict[str, dict]:
    """{event: {"mult", "until"}} from the logged NAMED_EVENTS table:
    "{'KX30YMORTW-26DEC03': (3.0, datetime.datetime(2026, 12, 1, 16, 59, tzinfo=...), 1, 99), ...}"."""
    s = str(v or "")
    keys = list(_NAMED_KEY_RX.finditer(s))
    out = {}
    for i, m in enumerate(keys):
        seg = s[m.end(): keys[i + 1].start() if i + 1 < len(keys) else len(s)]
        mult = _cfg_num((seg.split(",", 1)[0] or "").strip())
        until = None
        dm = _NAMED_DT_RX.search(seg)
        if dm:
            try:
                parts = [int(x) for x in dm.group(1).replace(" ", "").split(",") if x]
                until = datetime(*parts[:6], tzinfo=timezone.utc).timestamp()
            except (TypeError, ValueError):
                until = None
        out[m.group(1)] = {"mult": mult, "until": until}
    return out


def config_timeline() -> List[Tuple[float, dict]]:
    """Every bot run's start, oldest first: (ts, the strategy keys of the
    config it logged) from config_history (STATUS_DIR, kept since 2026-09-06).
    Memoised on the files' names and sizes."""
    try:
        names = sorted(n for n in os.listdir(STATUS_DIR)
                       if re.fullmatch(r"config_history_\d{4}-\d{2}-\d{2}\.jsonl(\.gz)?", n))
    except OSError:
        names = []
    sig = []
    for n in names:
        try:
            sig.append((n, os.path.getsize(os.path.join(STATUS_DIR, n))))
        except OSError:
            continue
    sig = tuple(sig)
    memo = _BOOK_MEMO.get("timeline")
    if memo and memo[0] == (STATUS_DIR, sig):
        return memo[1]
    rows: List[Tuple[float, dict]] = []
    seen = set()
    for n, _sz in sig:
        base = n[:-3] if n.endswith(".gz") else n
        if base in seen:
            continue
        seen.add(base)
        for r in _iter_jsonl(os.path.join(STATUS_DIR, base)):
            ts = _ts_of(r.get("ts"))
            cfg = r.get("config")
            if ts is None or not isinstance(cfg, dict):
                continue
            rows.append((ts, {k: v for k, v in cfg.items() if k in _BOOK_CFG_EXTRA or BOOK_KEY_RX.match(k)}))
    rows.sort(key=lambda x: x[0])
    _BOOK_MEMO["timeline"] = ((STATUS_DIR, sig), rows)
    return rows


def _first_cfg_ts(key: str, test) -> Optional[float]:
    """The first bot start whose config passes `test` (a strategy's launch),
    memoised under `key` for the run."""
    memo = _BOOK_MEMO.setdefault("launch", {})
    if key in memo:
        return memo[key]
    out = None
    for ts, c in config_timeline():
        try:
            if test(c):
                out = ts
                break
        except Exception:                # noqa: BLE001 -- a malformed row is not a launch
            continue
    memo[key] = out
    return out


def day_configs(day: date) -> List[dict]:
    """The strategy keys of every bot run in force during the ET day: the
    last start before it and each start inside it."""
    s, e = et_bounds(day)
    tl = config_timeline()
    before = [c for ts, c in tl if ts < s]
    inside = [c for ts, c in tl if s <= ts < e]
    return ([before[-1]] if before else []) + inside


def _span_of(v: dict) -> Tuple[Optional[float], Optional[float]]:
    """A list entry's (first day, last stop): from its "added" stamp (or its
    period's start) to the latest stop of its period and the one before it."""
    starts, stops = [], []
    for k in ("added", "period_start"):
        x = v.get(k)
        if isinstance(x, str):
            m = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?Z?", x)
            t = _ts_of(m.group(0) if m and m.group(0).endswith("Z") else (m.group(0) + "Z" if m else None))
            if t is not None:
                starts.append(t)
    pp = v.get("prev_period")
    if isinstance(pp, dict):
        for k, acc in (("start", starts), ("period_start", starts), ("stop", stops)):
            t = _ts_of(pp.get(k))
            if t is not None:
                acc.append(t)
    t = _ts_of(v.get("stop"))
    if t is not None:
        stops.append(t)
    return (min(starts) if starts else None), (max(stops) if stops else None)


def _covers(span: Tuple[Optional[float], Optional[float]], day: date) -> bool:
    """An entry is in force on the ET day if its span reaches into it (an
    open end runs on; an entry with no start counts from the beginning). A
    stop AT the day's first instant is not in it: periods stop at 05:00Z,
    00:00 ET (11/29: three post-vote entries stopping 11/27 05:00Z read as
    in force all of 11/27 and flagged the list dark)."""
    s, e = et_bounds(day)
    a, b = span
    return (a is None or a < e) and (b is None or b > s)


def wave_entries() -> Dict[str, Tuple[str, Tuple[Optional[float], Optional[float]]]]:
    """{ticker: (wave key, span)} from the bot's wave lists
    (post_vote_dead_books.json): the registry wave its "(wave wNNN)" stamps
    name, else the 11/04 post-vote list's (WAVE_UNTAGGED). Memoised on the
    file's size and time."""
    p = os.path.join(STATUS_DIR, "post_vote_dead_books.json")
    try:
        st = os.stat(p)
        sig = (p, st.st_size, int(st.st_mtime))
    except OSError:
        return {}
    memo = _BOOK_MEMO.get("waves")
    if memo and memo[0] == sig:
        return memo[1]
    d = _load_json(p, {}) or {}
    out = {}
    for t, v in ((d.get("markets") or {}) if isinstance(d, dict) else {}).items():
        if not isinstance(v, dict):
            continue
        tags = set()
        for x in v.values():
            if isinstance(x, str):
                tags.update(_WAVE_RE.findall(x))
        key = ("wave:" + sorted(tags)[0]) if tags else WAVE_UNTAGGED
        out[t] = (key, _span_of(v))
    _BOOK_MEMO["waves"] = (sig, out)
    return out


def wave_registry() -> Dict[str, dict]:
    """The registry waves (run-logs/pvd-scan/waves.json): {name: {series,
    go_live, enabled, note}}."""
    w = _load_json(os.path.join(RUN_LOGS, "pvd-scan", "waves.json"), {}) or {}
    w = w.get("waves") if isinstance(w, dict) else None
    out = {}
    for name, x in (w.items() if isinstance(w, dict) else []):
        if isinstance(x, dict):
            out[name] = {"series": _cfg_items(x.get("series")), "go_live": _ts_of(x.get("go_live")),
                         "enabled": _cfg_bool(x.get("enabled"), False), "note": str(x.get("note") or "")}
    return out


def cheap_book() -> Tuple[Dict[str, set], Dict[str, Tuple[Optional[float], Optional[float]]], Optional[float], dict]:
    """The cheap-side book: ({day: markets} from the cheap report's own days,
    {ticker: span} from cheap_side_books.json, its launch, the report's day
    rows for the cross-check)."""
    rep = _load_json(os.path.join(STATUS_DIR, "cheap_report.json"), {}) or {}
    days = rep.get("days") if isinstance(rep.get("days"), dict) else {}
    by_day = {k: set((v.get("by_ticker") or {}).keys()) for k, v in days.items()
              if isinstance(v, dict) and isinstance(v.get("by_ticker"), dict)}
    books = _load_json(os.path.join(STATUS_DIR, "cheap_side_books.json"), {}) or {}
    spans = {t: _span_of(v) for t, v in ((books.get("markets") or {}) if isinstance(books, dict) else {}).items()
             if isinstance(v, dict)}
    return by_day, spans, _ts_of(rep.get("launch")), days


# THE FOOT TRAFFIC LONGSHOT TRIAL in 1b (Jack 2026-12-14, of the trial's +$142 in four
# days: "why arent these brought up in the daily review?"). It had no row: its markets fell
# into the Carbon Arc consumer family (-$105 that day), and the reviews of 12/10-12/13 never
# named it, nor its 12/16 end. Its row holds the markets its list held at any time in the ET
# day: the list in force at the day's start (the last write before it) and every write in
# the day (ca_ft_trial.py appends the whole list to list_history.jsonl at each write); a
# market that left the list falls back to its family. Its end is the live list's "stop"
# (the lister's --until). IMM_REVIEW_CA_TRIAL=0 leaves the row out.
CA_TRIAL_LIST = "ca_cheap_trial.json"       # in STATUS_DIR (incentive_mm CA_TRIAL_FILE)
CA_TRIAL_STORE = "ca_trial_report.json"     # in STATUS_DIR (send_cheap_report.py --trial's store)
# ...and THE LONGSHOT TRIAL (Jack 2026-12-14: "Yes, build it"; incentive_mm LS_TRIAL_FILE,
# `ca_ft_trial.py --trial ls`): its own row the same way. IMM_REVIEW_LS_TRIAL=0 leaves it out.
LS_TRIAL_LIST = "longshot_trial.json"       # in STATUS_DIR (incentive_mm LS_TRIAL_FILE)
TRIAL_FILES = {"ca": (CA_TRIAL_LIST, "ca-ft-trial"), "ls": (LS_TRIAL_LIST, "ls-trial")}


def trial_book(key: str = "ca") -> dict:
    """A trial's list over time ("ca" the foot traffic trial, "ls" the longshot
    trial): {"writes": [(ts, {markets})] in order (its list_history.jsonl),
    "launch" (the first write), "until" (the live list's "stop"), "now" (the
    markets it lists now), "series" (every series it ever listed)}. Empty when
    it never ran."""
    memo = _BOOK_MEMO.get(f"{key}_trial")
    if memo is not None:
        return memo
    lst, sub = TRIAL_FILES[key]
    writes = []
    for r in _iter_jsonl(os.path.join(RUN_LOGS, sub, "list_history.jsonl")):
        ts = _ts_of(r.get("at"))
        mk = r.get("markets")
        if ts is not None and isinstance(mk, dict):
            writes.append((ts, set(mk)))
    writes.sort(key=lambda x: x[0])
    cur = _load_json(os.path.join(STATUS_DIR, lst), {}) or {}
    cur = cur if isinstance(cur, dict) else {}
    now_mk = set(cur.get("markets") or {}) if isinstance(cur.get("markets"), dict) else set()
    ever = set(now_mk)
    for _ts, mk in writes:
        ever |= mk
    out = {"writes": writes, "launch": writes[0][0] if writes else None, "until": _ts_of(cur.get("stop")),
           "now": now_mk, "series": {series_of(t) for t in ever}}
    _BOOK_MEMO[f"{key}_trial"] = out
    return out


def trial_markets(day: date, tb: Optional[dict] = None) -> set:
    """The markets the trial's list held at any time in the ET day."""
    tb = trial_book() if tb is None else tb
    s, e = et_bounds(day)
    start: set = set()
    seen: set = set()
    for ts, mk in tb.get("writes") or []:
        if ts <= s:
            start = mk
        elif ts < e:
            seen |= mk
        else:
            break
    return start | seen


DARK_LIST_MIN_S = 1800.0       # a trial's list held for less of the ET day than this listed nothing


def trial_listed(day: date, tb: dict) -> Tuple[float, Optional[float]]:
    """(seconds of the ET day the trial's list held a market, when it last emptied: at or
    before the day's end with nothing listed after, else None)."""
    s, e = et_bounds(day)
    held, prev, mk, emptied = 0.0, s, set(), None
    for ts, m in tb.get("writes") or []:
        if ts >= e:
            break
        if mk and ts > s:
            held += ts - max(prev, s)
        if mk and not m:
            emptied = ts
        elif m:
            emptied = None
        prev, mk = max(ts, s), m
    if mk:
        held += e - max(prev, s)
    return held, emptied


def dark_why(r: dict, sp: dict, day: date, mrows: Dict[str, dict], specs: List[dict]) -> Optional[str]:
    """Why a live strategy has no market in the day's table, when its own list says so
    (R-261223-10, R-261224-03: both trials read dark every morning from 12/21 to 12/25, and none
    was a fault), else None: a real dark book, which book_flags raises. A trial whose lister
    listed nothing, or a strategy whose own tickers earned under an earlier row's name."""
    if r.get("key") in ("ca-trial", "ls-trial"):
        tb = trial_book(r["key"][:2])
        held, emptied = trial_listed(day, tb)
        if tb.get("writes") and held < DARK_LIST_MIN_S:
            return ("its lister listed nothing" + (f" from {et_str(emptied, '%m/%d %H:%M')} ET" if emptied else "")
                    + " (its own rules), so there was nothing to rest")
    names = {x["key"]: x.get("label") or x["key"] for x in specs}
    by: Dict[str, int] = defaultdict(int)
    rew = 0.0
    for t in sp.get("markets") or ():
        v = mrows.get(t)
        k = book_of(t, specs) if v else None
        if k is not None and k != r.get("key") and _f(v.get("rew")) > 0:
            by[names.get(k, k)] += 1
            rew += _f(v.get("rew"))
    if not by:
        return None
    return ("claimed by " + ", ".join(f"{n} ({c} market{'s' if c != 1 else ''})" for n, c in
                                      sorted(by.items(), key=lambda x: -x[1]))
            + f": its listed tickers earned {usd(rew)} MODELLED under that row")


def _until_words(u: float) -> str:
    """'Dec 31 ET (01-01 05:00Z)': the last ET day before an end, and the end in UTC."""
    last = datetime.fromtimestamp(u - 1, ET)
    return f"{last:%b} {last.day} ET ({datetime.fromtimestamp(u, timezone.utc):%m-%d %H:%M}Z)"


def graduate_series() -> Dict[str, float]:
    """{series: since} the open scan graduated (graduate_auto_series.json)."""
    g = _load_json(os.path.join(STATUS_DIR, "graduate_auto_series.json"), {}) or {}
    out = {}
    for s, v in ((g.get("series") or {}) if isinstance(g, dict) else {}).items():
        t = _ts_of((v or {}).get("since")) if isinstance(v, dict) else None
        if t is None and isinstance(v, dict) and v.get("since"):
            t = _ts_of(str(v["since"])[:10] + "T00:00:00Z")
        out[s] = t if t is not None else 0.0
    return out


def scan_markets(day: date) -> set:
    """The open-scan tier's markets on the ET day: tickers the selection
    snapshot shows selected with is_scan true (a byte search, then a parse of
    only the matching lines)."""
    s, e = et_bounds(day)
    out = set()
    pat = b'"is_scan": true'
    for u in utc_dates(day):
        p = imm_logfiles.resolve(os.path.join(STATUS_DIR, f"selection_snapshot_{u}.jsonl"))
        try:
            fh = imm_logfiles.open_bin(p)
        except OSError:
            continue
        with fh:
            for line in fh:
                if pat not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                ts = _ts_of(r.get("ts"))
                if r.get("decision") == "selected" and ts is not None and s <= ts < e and r.get("ticker"):
                    out.add(r["ticker"])
    return out


def _stop_files(day: date) -> set:
    """The switch files present for the day: the review's config snapshot of
    that day (config_manifest.jsonl) when there is one, else now."""
    files = None
    for r in _iter_jsonl(os.path.join(REVIEW_DIR, "config_manifest.jsonl")):
        if r.get("day") == day.isoformat():
            files = set((r.get("files") or {}).keys())
    if files is None:
        try:
            files = set(os.listdir(STATUS_DIR))
        except OSError:
            files = set()
    return {n for n in files if n.endswith("_stop.txt") or n == "astest_stop.txt"}


def book_specs(day: date, status: bool = False) -> List[dict]:
    """The strategies of the ET day in partition order, each with the series /
    events / markets that are its own that day. With `status`, also each
    one's live / stopped / ended / off and what its config says."""
    s, e = et_bounds(day)
    cfgs = day_configs(day)
    last = cfgs[-1] if cfgs else {}

    def union(key):
        out = set()
        for c in cfgs:
            out.update(_cfg_items(c.get(key)))
        return out

    def on(key, default=True):
        vals = [c.get(key) for c in cfgs if key in c]
        return any(_cfg_bool(v, default) for v in vals) if vals else default

    stops = _stop_files(day) if status else set()
    as_on = on("code:ASTEST_ENABLE")
    specs: List[dict] = []
    for fam, key, label in BOOK_AS:
        if fam == "GAS":
            series = {f"KXAAAGASD{x}" for x in union("code:ASTEST_GAS_STATES")}
            enabled, stop_file = as_on, "astest_stop.txt"
        elif fam == "PICK":
            picks = (_load_json(os.path.join(STATUS_DIR, "astest_picks.json"), {}) or {}).get("picks") or []
            series = {str(p.get("series") or series_of(str(p.get("event") or ""))) for p in picks
                      if isinstance(p, dict)} - {""}
            enabled, stop_file = as_on and on("code:ASTEST_PICK_ENABLE"), "astest_pick_stop.txt"
        else:
            series = union(f"code:ASTEST_{fam}_SERIES")
            enabled, stop_file = as_on and on(f"code:ASTEST_{fam}_ENABLE"), f"astest_{fam.lower()}_stop.txt"
        until = None
        if fam == "MLB":
            us = [x for x in (_cfg_ts(c.get("code:ASTEST_MLB_UNTIL")) for c in cfgs) if x is not None]
            until = max(us) if us else None
            if until is not None and until <= s:
                series = set()            # past its end: no member (positions fall to their family)
        skey = "code:ASTEST_GAS_STATES" if fam == "GAS" else f"code:ASTEST_{fam}_SERIES"
        sp = {"key": key, "kind": "pilot", "label": label, "series": series if enabled else set(),
              "events": set(), "markets": set(), "until": until,
              "launch": _first_cfg_ts(skey, lambda c, k=skey: bool(_cfg_items(c.get(k)))) if fam != "PICK" else None}
        if status:
            win = _cfg_tuple(last.get(f"code:ASTEST_{fam}_WINDOW_ET"))
            mult = _cfg_num(last.get(f"code:ASTEST_{fam}_SIZE_MULT"))
            bits = []
            if len(win) == 2:
                bits.append(f"{win[0]}-{win[1]} ET only")
            if mult and mult != 1:
                bits.append(f"x{mult:g}")
            if until is not None:
                bits.append("to " + datetime.fromtimestamp(until, timezone.utc).strftime("%b %d %H:%MZ").replace(" 0", " "))
            bits.append(f"{len(series)} series" if fam != "PICK" else f"{len(series)} picked series")
            sp["how"] = ", ".join(bits)
            sp["status"] = ("off" if not enabled else "ended" if until is not None and until <= s
                            else "off" if not series else "stopped" if stop_file in stops else "live")
            sp["stop_file"] = stop_file
        specs.append(sp)
    # the core CPI pilot (CPI_PILOT_*): its series and events until its end
    until = max([x for x in (_cfg_ts(c.get("code:CPI_PILOT_UNTIL")) for c in cfgs) if x is not None], default=None)
    cpi_on = until is None or until > s
    cpi_s, cpi_e = union("code:CPI_PILOT_FAMILIES"), union("code:CPI_PILOT_EVENTS")
    sp = {"key": "cpi-pilot", "kind": "pilot", "label": "Core CPI pilot",
          "series": cpi_s if cpi_on else set(), "events": cpi_e if cpi_on else set(), "markets": set(),
          "until": until if until is not None and until < 4.0e9 else None,
          "launch": _first_cfg_ts("cpi", lambda c: bool(_cfg_items(c.get("code:CPI_PILOT_FAMILIES"))))}
    if status:
        win = _cfg_tuple(last.get("code:CPI_PILOT_BLACKOUT_ET"))
        sp["how"] = (f"{', '.join(sorted(cpi_s)) or 'no series'}"
                     + (f" and {len(cpi_e)} events" if cpi_e else "")
                     + (f", out {win[0]}-{win[1]} ET on release days" if len(win) == 2 else "")
                     + (f", to {datetime.fromtimestamp(until, timezone.utc):%Y-%m-%d}"
                        if until is not None and until < 4.0e9 else ""))
        sp["status"] = "off" if not (cpi_s or cpi_e) else ("live" if cpi_on else "ended")
    specs.append(sp)
    # the named events (NAMED_EVENTS): each event to its stop
    named: Dict[str, dict] = {}
    if on("code:NAMED_EVENTS_ENABLE"):
        for c in cfgs:
            named.update(_named_events(c.get("code:NAMED_EVENTS")))
    evs = {k for k, v in named.items() if v.get("until") is None or v["until"] > s}
    sp = {"key": "named", "kind": "overlay", "label": "Named events", "series": set(), "events": evs,
          "markets": set(), "launch": _first_cfg_ts("named", lambda c: bool(_named_events(c.get("code:NAMED_EVENTS"))))}
    if status:
        sp["how"] = ", ".join(f"{k} x{(v.get('mult') or 1):g}" for k, v in sorted(named.items()) if k in evs) or "none"
        sp["status"] = "live" if evs else "off"
    specs.append(sp)
    # the cheap-side book: the report's own markets for the day, else the file's dates
    by_day, spans, launch, _days = cheap_book()
    mk = by_day.get(day.isoformat())
    if mk is None:
        mk = {t for t, sp_ in spans.items() if _covers(sp_, day)}
    sp = {"key": "cheap", "kind": "book", "label": "Cheap-side books", "series": set(), "events": set(),
          "markets": set(mk), "launch": launch}
    if status:
        live_now = {t for t, sp_ in spans.items() if _covers(sp_, day)}
        sp["how"] = f"{len(live_now)} markets in cheap_side_books.json"
        sp["status"] = "live" if live_now else "off"
    specs.append(sp)
    # the foot traffic longshot trial: the markets its list held in the day (trial_book);
    # after the cheap-side book, as the bot (a cheap-side entry wins a ticker on both)
    if os.environ.get("IMM_REVIEW_CA_TRIAL", "1") != "0":
        tb = trial_book()
        sp = {"key": "ca-trial", "kind": "trial", "label": "Foot traffic trial", "series": set(),
              "events": set(), "markets": trial_markets(day, tb), "launch": tb.get("launch"),
              "until": tb.get("until"), "own_series": set(tb.get("series") or ())}
        if status:
            u = tb.get("until")
            sp["how"] = ("one 1-2c longshot rung a market on Carbon Arc foot traffic markets the bot sits out, "
                         f"{len(tb.get('now') or ())} listed now" + (f", to {_until_words(u)}" if u else ""))
            sp["status"] = ("ended" if u is not None and u <= s else
                            "live" if (tb.get("now") or sp["markets"]) else "off")
        specs.append(sp)
    # ...and the longshot trial, after it (the bot loads its list last)
    if os.environ.get("IMM_REVIEW_LS_TRIAL", "1") != "0":
        tb = trial_book("ls")
        sp = {"key": "ls-trial", "kind": "trial", "label": "Longshot trial", "series": set(),
              "events": set(), "markets": trial_markets(day, tb), "launch": tb.get("launch"),
              "until": tb.get("until"), "own_series": set(tb.get("series") or ())}
        if status:
            u = tb.get("until")
            sp["how"] = ("one 1-2c longshot rung a market on administration departures (00-07 ET), festival "
                         "headliners (00-07 ET) and Carbon Arc markets other than foot traffic (all day) the "
                         f"bot sits out, decided markets skipped, {len(tb.get('now') or ())} "
                         "listed now" + (f", to {_until_words(u)}" if u else ""))
            sp["status"] = ("ended" if u is not None and u <= s else
                            "live" if (tb.get("now") or sp["markets"]) else "off")
        specs.append(sp)
    # the wave lists: each registry wave, then the post-vote list's own entries
    # A listed market is its wave's from the wave's go-live (or its own
    # earliest stamp, if earlier) to its last period's stop: a relight
    # rewrites an entry's "added" and period_start, so its own stamps keep
    # only the newest period (11/29: the 2028 primaries' 977 markets read as
    # starting 11/27, and 11/11-11/24 fell to the Elections family).
    reg = wave_registry()
    ents = wave_entries()
    by_wave: Dict[str, set] = defaultdict(set)
    for t, (wk, span) in ents.items():
        g = (reg.get(wk.split(":", 1)[1]) or {}).get("go_live")
        if g is not None:
            span = (min(g, span[0]) if span[0] is not None else g, span[1])
        if _covers(span, day):
            by_wave[wk].add(t)
    first_in: Dict[str, float] = {}
    for t, (wk, span) in ents.items():
        if span[0] is not None:
            first_in[wk] = min(first_in.get(wk, span[0]), span[0])
    for wk in [f"wave:{n}" for n in sorted(reg, key=lambda n: (reg[n].get("go_live") or 0))] + [WAVE_UNTAGGED]:
        name = wk.split(":", 1)[1]
        r = reg.get(name) or {}
        sp = {"key": wk, "kind": "wave", "series": set(), "events": set(), "markets": by_wave.get(wk, set()),
              "label": (f"Wave: {WAVE_LABELS[name]}" if name in WAVE_LABELS else
                        "Post-vote list (11/04 election wave)" if wk == WAVE_UNTAGGED else f"Wave {name}"),
              "launch": r.get("go_live") or first_in.get(wk)}
        if status:
            sp["how"] = (f"{name}, {len(sp['markets'])} listed markets in force"
                         + (f"; series {', '.join(r['series'][:3])}{' ...' if len(r.get('series') or []) > 3 else ''}"
                            if r.get("series") else ""))
            sp["status"] = ("live" if (r.get("enabled", wk == WAVE_UNTAGGED) and sp["markets"]) else
                            "off" if not r.get("enabled", wk == WAVE_UNTAGGED) else "between periods")
        specs.append(sp)
    for wk in sorted(set(by_wave) - {x["key"] for x in specs}):     # a tag the registry does not name
        specs.append({"key": wk, "kind": "wave", "label": f"Wave {wk.split(':', 1)[1]} (not in waves.json)",
                      "series": set(), "events": set(), "markets": by_wave[wk],
                      **({"how": f"{len(by_wave[wk])} listed markets", "status": "live"} if status else {})})
    # the open-scan tier: its own markets, read only when the config had it on
    # and only for the last BOOK_SCAN_DAYS days (each read is a pass over the
    # day's ~180 MB selection snapshot); older days' scan markets fall to
    # their family. Then the series it graduated.
    scan_on = any((_cfg_num(c.get(k)) or 0) > 0 for c in cfgs
                  for k in ("code:SCAN_TOP_N", "code:SCAN_DAILY_OPENINGS"))
    ref = _BOOK_MEMO.get("review_day") or prior_et_day()
    recent = 0 <= (ref - day).days < BOOK_SCAN_DAYS
    sp = {"key": "scan", "kind": "overlay", "label": "Open-scan tier", "series": set(), "events": set(),
          "markets": scan_markets(day) if scan_on and recent else set()}
    if status:
        sp["how"] = ("on (SCAN_TOP_N / SCAN_DAILY_OPENINGS); its markets read for the last "
                     f"{BOOK_SCAN_DAYS} days only" if scan_on else "off (SCAN_TOP_N and SCAN_DAILY_OPENINGS 0)")
        sp["status"] = "live" if scan_on else "off"
    specs.append(sp)
    grads = graduate_series()
    gs = {x for x, t in grads.items() if t < e}
    sp = {"key": "graduates", "kind": "overlay", "label": "Open-scan graduates", "series": gs, "events": set(),
          "markets": set(), "launch": min(grads.values()) if grads else None}
    if status:
        sp["how"] = f"{len(gs)} series the open scan enrolled (graduate_auto_series.json)"
        sp["status"] = "live" if gs and on("code:GRADUATE_AUTO") else ("off" if not gs else "frozen")
    specs.append(sp)
    return specs


def book_of(t: str, specs: List[dict]) -> Optional[str]:
    """The first strategy in `specs` that claims the market, else None (its family)."""
    s = series_of(t)
    ev = None
    for sp in specs:
        if t in sp["markets"] or s in sp["series"]:
            return sp["key"]
        if sp["events"]:
            ev = ev if ev is not None else event_of(t)
            if ev in sp["events"]:
                return sp["key"]
    return None


_BOOK_SUMS = ("rew", "pnl", "fills", "cts", "rest", "cr", "cs")
# A 0.1c mark move is $0.001 a contract held (R-261130-07): the cheap-side book holds a
# six-figure count of contracts near 1c, so one tick on its biggest event read as a
# strategy's losing day and a since-live LOSING flag. Held: each market's larger of its
# day-start and day-end position. A net at or under a tick on what is held is WITHIN A
# TICK, never LOSING.
TICK_USD = 0.001


def _held(v: dict) -> float:
    return max(abs(_f(v.get("pos0"))), abs(_f(v.get("pos1"))))


def _tick(held) -> float:
    return round(_f(held) * TICK_USD, 3)


def _within_tick(net, held) -> bool:
    t = _tick(held)
    return t > 0 and abs(_f(net)) <= t


def _tick_str(held) -> str:
    """'$166.94 on 166,940 held': one 0.1c tick and the contracts it moves."""
    return f"{usd(_tick(held), False)} on {_f(held):,.0f} held" if _tick(held) > 0 else "none held"


def _book_add(acc: dict, v: dict) -> None:
    for k in _BOOK_SUMS:
        acc[k] = acc.get(k, 0.0) + _f(v.get(k))
    acc["held"] = acc.get("held", 0.0) + _held(v)
    acc["markets"] = acc.get("markets", 0) + 1
    if _f(v.get("rew")) > 0:
        acc["markets_rew"] = acc.get("markets_rew", 0) + 1
    if _f(v.get("fills")) > 0:
        acc["markets_filled"] = acc.get("markets_filled", 0) + 1


def _book_round(a: Optional[dict]) -> dict:
    a = a or {}
    out = {k: round(_f(a.get(k)), 2) for k in ("rew", "pnl", "fills", "cts", "rest", "cr", "cs")}
    out["net"] = round(_f(a.get("rew")) + _f(a.get("pnl")), 2)
    out["new_fills"] = round(_f(a.get("pnl")) - _f(a.get("cr")) - _f(a.get("cs")), 2)
    for k in ("markets", "markets_rew", "markets_filled"):
        out[k] = int(a.get(k, 0))
    out["held"] = round(_f(a.get("held")))           # a day's rows only (_sum_days does not carry it)
    out["tick"] = _tick(a.get("held"))
    return out


def partition_day(iso: str) -> Optional[Tuple[Dict[str, dict], Dict[str, dict], Dict[str, int]]]:
    """One archived ET day split: ({strategy: sums}, {family: sums of the
    rest}, {strategy: markets a later strategy also claimed}). None without
    an archive. Memoised per run."""
    memo = _BOOK_MEMO.setdefault("days", {})
    key = (ARCHIVE_DIR, iso)
    if key in memo:
        return memo[key]
    blob = load_archive(iso)
    if not blob:
        memo[key] = None
        return None
    specs = book_specs(date.fromisoformat(iso))
    books: Dict[str, dict] = {}
    fams: Dict[str, dict] = {}
    also: Dict[str, int] = defaultdict(int)
    for t, v in market_rows(blob):
        k = book_of(t, specs)
        if k is None:
            _book_add(fams.setdefault(_fam_key(t), {}), v)
            continue
        _book_add(books.setdefault(k, {}), v)
        i = next(n for n, sp in enumerate(specs) if sp["key"] == k)
        if book_of(t, specs[i + 1:]) is not None:
            also[k] += 1
    memo[key] = (books, fams, dict(also))
    return memo[key]


def _sum_days(days: List[str], pick) -> dict:
    acc: dict = {}
    n = 0
    for iso in days:
        p = partition_day(iso)
        if not p:
            continue
        a = pick(p)
        if a:
            for k in _BOOK_SUMS + ("markets",):
                acc[k] = acc.get(k, 0.0) + _f(a.get(k))
            n += 1
    out = _book_round(acc)
    out["days"] = n
    return out


def time_of_day(day: date, rows: Dict[str, dict]) -> dict:
    """The whole bot by ET block (TOD_BLOCKS): rewards and resting $ from the
    hourly moat (MODELLED; its hours sum to the day archive's rew), the size
    multiple in force (resting-weighted), and the day's own fills marked to
    the market's mark at the day's end, else its settlement or its last fill
    (MEASURED). The carried positions (cr + cs) are not hourly: a line of their
    own. Whatever the fills do not explain (fees, a market opened and settled
    in the day) is the "not placed by hour" remainder."""
    import imm_quoted_windows as qw
    ensure_hourly(day)             # the day's hourly moat (memoised: the exits and moat sections reuse it)
    s, e = et_bounds(day)
    blocks = [{"block": b, "lo": lo, "hi": hi, "rew": 0.0, "rest_h": 0.0, "mult_rest_h": 0.0, "fills": 0,
               "cts": 0.0, "trading": 0.0} for b, lo, hi in TOD_BLOCKS]

    def blk(h):
        return next(x for x in blocks if x["lo"] <= h < x["hi"])

    have_hours = False
    try:
        with open(hourly_path(day.isoformat()), encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                h = int(_f(r.get("hour"), -1))
                if not 0 <= h < 24:
                    continue
                have_hours = True
                b = blk(h)
                b["rew"] += _f(r.get("rew"))
                rh = _f(r.get("rest_h"))
                b["rest_h"] += rh
                b["mult_rest_h"] += rh * (_f(r.get("hour_mult")) or 1.0)
    except OSError:
        pass
    settle = qw.load_settlements(STATUS_DIR, s, e)
    fills = qw.load_fills(STATUS_DIR, s, e)
    last_px: Dict[str, float] = {}
    for f in fills:
        last_px[f["t"]] = f["px"]
    for f in fills:
        v = rows.get(f["t"]) or {}
        end = settle.get(f["t"])
        if end is None:
            end = _cfg_num(v.get("mk1"))
        if end is None:
            end = last_px.get(f["t"], f["px"])
        d = 1.0 if f["side"] == "bid" else -1.0
        b = blk(datetime.fromtimestamp(f["ts"], ET).hour)
        b["fills"] += 1
        b["cts"] += f["n"]
        b["trading"] += d * f["n"] * (end - f["px"]) / 100.0
    carry = sum(_f(v.get("cr")) + _f(v.get("cs")) for v in rows.values())
    new_fills = sum(_f(v.get("pnl")) - _f(v.get("cr")) - _f(v.get("cs")) for v in rows.values())
    out = []
    for b in blocks:
        hrs = b["hi"] - b["lo"]
        out.append({"block": b["block"], "rew": round(b["rew"], 2), "trading": round(b["trading"], 2),
                    "net": round(b["rew"] + b["trading"], 2), "fills": b["fills"], "cts": round(b["cts"]),
                    "rest_avg": round(b["rest_h"] / hrs, 0) if hrs else None,
                    "size": round(b["mult_rest_h"] / b["rest_h"], 2) if b["rest_h"] > 0 else None})
    placed = sum(b["trading"] for b in blocks)
    return {"blocks": out, "have_hours": have_hours, "carry": round(carry, 2),
            "unplaced": round(new_fills - placed, 2),
            "rew_hours": round(sum(b["rew"] for b in blocks), 2),
            "rew_archive": round(sum(_f(v.get("rew")) for v in rows.values()), 2),
            "fills": len(fills)}


# THE NIGHTS ROW, SPLIT (Jack 2026-12-08: "Yes, build it"). The nights row
# is the family's whole ET day marked at midnight, and the 12/07 review called
# it "the night" (-$27.55) while the night's own 07:15 email read +$34.70 for
# the same 6 fills and the same $42.11 of rewards: the window's fills moved
# -$48.20 after 07:15 (KXHORMUZMAX-26DEC13-DEC07 sold at 17c, 49c by
# midnight) and earlier nights' positions -$14.05. It also said "no member
# hit its -$15 bar" on the email's marks while KXHORMUZMAX read -$37 on the
# row's. nights_split says which part is which, from the same archive rows
# and the same end-of-day marks as time_of_day, next to the night's own email
# (its record, mlb_nights/nights.jsonl), and holds every member's night
# against the bar on those same marks.
NIGHTS_BAR = -15.0                 # a member's own bar: end it on any night worse than this (P vs NP)
NIGHTS_WINDOW = ("00:00", "07:00")


def nights_record(iso: str) -> Optional[dict]:
    """The first record the nights email wrote for the night of `iso` (what
    the email that went out said), else None."""
    try:
        with open(os.path.join(STATUS_DIR, "mlb_nights", "nights.jsonl"), encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("night") == iso:
                    return r
    except OSError:
        pass
    return None


def nights_window(day: date) -> Tuple[float, float, Tuple[str, str]]:
    """The family's quote window on `day` (code:ASTEST_MLB_WINDOW_ET in the
    day's newest run that logged one), as (start_ts, end_ts, (HH:MM, HH:MM))."""
    win = next((w for w in (_cfg_tuple(c.get("code:ASTEST_MLB_WINDOW_ET")) for c in reversed(day_configs(day)))
                if len(w) == 2), NIGHTS_WINDOW)
    base = datetime.combine(day, dtime(0), tzinfo=ET)

    def at(hm: str) -> float:
        h, m = (int(x) for x in hm.split(":"))
        return (base + timedelta(hours=h, minutes=m)).timestamp()

    return at(win[0]), at(win[1]), win


def nights_split(day: date, rows: Dict[str, dict], specs: List[dict]) -> dict:
    """The nights row's day in parts: rewards, the window's fills and the
    day's other fills on its markets (each marked like time_of_day: the
    settlement, else the market's end-of-day mark, else its last fill), the
    positions carried in (cr + cs), and what the fills do not explain; the
    night's own email beside it; each member's night (its day's rewards plus
    its window fills, at these marks) against NIGHTS_BAR."""
    import imm_quoted_windows as qw
    s, e = et_bounds(day)
    ws, we, win = nights_window(day)
    mine = {t: v for t, v in rows.items() if book_of(t, specs) == "nights"}
    settle = qw.load_settlements(STATUS_DIR, s, e)
    fills = [f for f in qw.load_fills(STATUS_DIR, s, e) if f["t"] in mine]
    last_px: Dict[str, float] = {}
    for f in fills:
        last_px[f["t"]] = f["px"]
    per: Dict[str, dict] = defaultdict(lambda: {"rew": 0.0, "pnl": 0.0, "carry": 0.0, "night": 0.0,
                                                "day": 0.0, "n_night": 0, "n_day": 0})
    for t, v in mine.items():
        p = per[series_of(t)]
        p["rew"] += _f(v.get("rew"))
        p["pnl"] += _f(v.get("pnl"))
        p["carry"] += _f(v.get("cr")) + _f(v.get("cs"))
    for f in fills:
        v = mine[f["t"]]
        end = settle.get(f["t"])
        if end is None:
            end = _cfg_num(v.get("mk1"))
        if end is None:
            end = last_px.get(f["t"], f["px"])
        x = (1.0 if f["side"] == "bid" else -1.0) * f["n"] * (end - f["px"]) / 100.0
        p = per[series_of(f["t"])]
        if ws <= f["ts"] < we:
            p["night"] += x
            p["n_night"] += 1
        else:
            p["day"] += x
            p["n_day"] += 1
    tot = {k: sum(p[k] for p in per.values()) for k in ("rew", "pnl", "carry", "night", "day", "n_night", "n_day")}
    rec = nights_record(day.isoformat())
    email = ({"at": rec.get("at"), "rew": round(_f(rec.get("rew")), 2), "pnl": round(_f(rec.get("pnl")), 2),
              "net": round(_f(rec.get("net")), 2), "fills": len(rec.get("fills") or [])} if rec else None)
    members = []
    for sname, p in per.items():
        night_net = p["rew"] + p["night"]
        if abs(night_net) < 0.005 and abs(p["carry"]) < 0.005 and abs(p["day"]) < 0.005:
            continue
        members.append({"series": sname, "rew": round(p["rew"], 2), "night_fills": round(p["night"], 2),
                        "n_night": p["n_night"], "night_net": round(night_net, 2), "day_fills": round(p["day"], 2),
                        "carry": round(p["carry"], 2), "day_net": round(p["rew"] + p["pnl"], 2)})
    members.sort(key=lambda m: m["night_net"])
    return {"window": f"{win[0]}-{win[1]}", "rew": round(tot["rew"], 2), "night_fills": round(tot["night"], 2),
            "n_night": tot["n_night"], "day_fills": round(tot["day"], 2), "n_day": tot["n_day"],
            "carry": round(tot["carry"], 2),
            "unplaced": round(tot["pnl"] - tot["carry"] - tot["night"] - tot["day"], 2),
            "net": round(tot["rew"] + tot["pnl"], 2), "email": email,
            "moved_after": round(tot["night"] - email["pnl"], 2) if email else None,
            "rew_outside": round(tot["rew"] - email["rew"], 2) if email else None,
            "bar": NIGHTS_BAR, "members": members,
            "past_bar": [m for m in members if m["night_net"] < NIGHTS_BAR],
            "carry_past_bar": sorted((m for m in members if m["carry"] < NIGHTS_BAR), key=lambda m: m["carry"])}


def nights_split_text(sp: dict) -> str:
    """The split in one paragraph (evidence 1b and the email's text part)."""
    if sp.get("error"):
        return f"Nights pilot, the day split: FAILED ({sp['error']})."
    em = sp.get("email")
    parts = [f"Nights pilot, the day split: this row is the ET DAY marked at midnight, not the night. Net "
             f"{usd(sp.get('net'))} = rewards {usd(sp.get('rew'))} + the {sp.get('window')} ET window's "
             f"{sp.get('n_night', 0)} fill{'s' if sp.get('n_night') != 1 else ''} at midnight marks "
             f"{usd(sp.get('night_fills'))} + {sp.get('n_day', 0)} fill{'s' if sp.get('n_day') != 1 else ''} "
             f"outside the window {usd(sp.get('day_fills'))} + earlier nights' positions re-marked "
             f"{usd(sp.get('carry'))}"
             + (f" + not placed by fill (fees, closed-out marks) {usd(sp.get('unplaced'))}"
                if abs(_f(sp.get("unplaced"))) >= 0.01 else "") + "."]
    if em:
        at = _ts_any(em.get("at"))
        parts.append(f"The night's own email ({et_str(at, '%H:%M') if at else '?'} ET) said {usd(em.get('net'))} "
                     f"(rewards {usd(em.get('rew'))}, trading {usd(em.get('pnl'))} at its marks); the window's fills "
                     f"moved {usd(sp.get('moved_after'))} after it"
                     + (f", and {usd(sp.get('rew_outside'))} of the day's rewards came outside the window"
                        if abs(_f(sp.get("rew_outside"))) >= 0.01 else "") + ".")
    else:
        parts.append("The night's own email left no record (mlb_nights/nights.jsonl), so the window's result "
                     "as it read at 07:15 is not split out.")
    bar = usd(sp.get("bar"))
    pb = sp.get("past_bar") or []
    parts.append(f"Night bar ({bar}: a member's day rewards plus that night's fills, at these midnight marks): "
                 + (", ".join(f"**{m['series']} {usd(m['night_net'])} PAST**" for m in pb) if pb else
                    "no member past it") + ".")
    cb = sp.get("carry_past_bar") or []
    if cb:
        parts.append(f"Earlier nights' positions that lost more than {usd(-_f(sp.get('bar')), False)} on the day "
                     f"(carry, not this night): " + ", ".join(f"{m['series']} {usd(m['carry'])}" for m in cb) + ".")
    return " ".join(parts)


def _ts_any(v) -> Optional[float]:
    """An ISO time or epoch seconds as epoch seconds, else None."""
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        pass
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return None


def unmapped_book_keys(day: date) -> List[dict]:
    """Strategy-shaped config keys (BOOK_KEY_RX) in the day's bot runs that
    BOOK_KEYS_KNOWN does not map: a strategy the table may not name."""
    out, seen = [], set()
    for c in day_configs(day):
        for k, v in c.items():
            if not BOOK_KEY_RX.match(k):
                continue
            name = k.split(":", 1)[1]
            if name in BOOK_KEYS_KNOWN or name in seen:
                continue
            seen.add(name)
            out.append({"key": name, "value": str(v)[:120]})
    return out


def past_end(series: Iterable[str], until: float, at: float) -> dict:
    """A strategy's series against its end, from Kalshi's own program list
    (imm_program_life over reward_programs.json; nothing modelled): how many have
    a program paying past the end or posted to start later, the latest end now
    on record, and their last 90 days (programs, the median share of days paid,
    the listed $/day averaged)."""
    ser = sorted(x for x in set(series) if x)
    if not ser:
        return {"series": 0}
    lives, meta = program_lives(ser, at)
    if meta.get("error"):
        return {"series": len(ser), "error": meta["error"]}
    past, ends, progs, avg, shares = [], [], 0, 0.0, []
    for x in ser:
        lf = lives.get(x) or {}
        now = lf.get("now") or {}
        if _f(now.get("ends_last")) > until or lf.get("next_start"):
            past.append(x)
        if now.get("ends_last"):
            ends.append(_f(now.get("ends_last")))
        h = lf.get("history") or {}
        if h:
            progs += int(h.get("programs") or 0)
            avg += _f(h.get("avg_day"))
            shares.append(_f(h.get("share_paid")))
    shares.sort()
    return {"series": len(ser), "past": len(past), "past_sample": past[:5],
            "last_end": max(ends) if ends else None, "programs_90d": progs, "avg_day": round(avg, 2),
            "share_paid_median": shares[len(shares) // 2] if shares else None}


def past_end_words(pe: dict, until: float) -> str:
    """One line on whether a strategy's programs outlive its end."""
    if not pe:
        return "its programs past the end: not read"
    if pe.get("error"):
        return f"its programs past the end: unread ({pe['error']})"
    if not pe.get("series"):
        return "its programs past the end: no series to read"
    sm = pe.get("share_paid_median")
    return (f"{pe.get('past', 0)} of its {pe['series']} series have a program paying past "
            f"{_until_words(until)} or posted to start later"
            + (f" (e.g. {', '.join(pe.get('past_sample') or [])})" if pe.get("past_sample") else "")
            + (f"; the latest end on record {et_str(pe['last_end'])} ET" if pe.get("last_end") else "")
            + f"; over 90 days they ran {pe.get('programs_90d', 0)} programs"
            + (f", paid on a median {sm:.0%} of days" if sm is not None else "")
            + f", ${_f(pe.get('avg_day')):,.2f}/day listed on average (Kalshi's list, not our share)")


def sec_books(day: date) -> dict:
    """Every strategy the bot ran or held on the day, then every family for the
    rest: the day, 7 days and since launch (families: 30 days), each from the
    same day-archive rows the scorecard sums. Rewards MODELLED (the bot's
    estimator), trading MEASURED (marked to the last trade)."""
    iso = day.isoformat()
    _BOOK_MEMO.pop("days", None)              # a fresh run reads today's files
    _BOOK_MEMO["review_day"] = day
    part = partition_day(iso)
    if not part:
        return {"error": f"no day archive for {iso}"}
    books, fams, also = part
    specs = book_specs(day, status=True)
    days = [d for d in archive_days() if d <= iso]
    d7 = days[-7:]
    d30 = days[-BOOK_FAMILY_DAYS:]
    rows = []
    for sp in specs:
        k = sp["key"]
        today = books.get(k)
        wk = _sum_days(d7, lambda p, k=k: p[0].get(k))
        active = bool(today) or wk["days"] > 0
        if sp.get("status") not in ("live", "between periods", "frozen") and not active:
            rows.append({"key": k, "label": sp["label"], "kind": sp["kind"], "status": sp.get("status"),
                         "how": sp.get("how"), "until": sp.get("until"), "quiet": True})
            continue
        # since launch: from its launch (or the first archive day it holds a market), up to BOOK_SINCE_MAX_DAYS
        lo = sp.get("launch")
        lo_iso = (datetime.fromtimestamp(lo, ET).date().isoformat() if lo else None)
        window = days[-BOOK_SINCE_MAX_DAYS:]
        span = [d for d in window if lo_iso is None or d >= lo_iso]
        first = next((d for d in span if (partition_day(d) or ({}, {}, {}))[0].get(k)), None)
        since = _sum_days([d for d in span if first and d >= first], lambda p, k=k: p[0].get(k))
        # cut by the window rather than begun at its launch: active on the window's first day,
        # with a launch before it (or none known) while the archive reaches further back
        capped = (first is not None and len(days) > BOOK_SINCE_MAX_DAYS and first == window[0]
                  and (lo_iso is None or lo_iso < window[0]))
        rows.append({"key": k, "label": sp["label"], "kind": sp["kind"], "status": sp.get("status"),
                     "how": sp.get("how"), "until": sp.get("until"), "day": _book_round(today), "d7": wk,
                     "since": since,
                     "since_from": first, "also_later": also.get(k, 0), "capped": capped})
        if sp["kind"] in TEST_KINDS:         # what a running test covers (section 1c)
            rows[-1]["series"] = sorted(
                {str(x) for key_ in ("series", "own_series") for x in sp.get(key_) or ()}
                | {series_of(str(x)) for key_ in ("events", "markets") for x in sp.get(key_) or ()})
    # a strategy that ends within BOOK_ENDING_DAYS: whether its programs pay past the end
    s_day, e_day = et_bounds(day)
    spk = {sp["key"]: sp for sp in specs}
    for r in rows:
        u = r.get("until")
        if u is None or not s_day < u <= e_day + BOOK_ENDING_DAYS * 86400:
            continue
        sp = spk.get(r["key"]) or {}
        ser = set(sp.get("series") or ()) | set(sp.get("own_series") or ()) | {
            series_of(t) for t in sp.get("markets") or ()}
        try:
            r["after_end"] = past_end(ser, u, e_day)
        except Exception as ex:              # noqa: BLE001 -- a report line, never the section
            r["after_end"] = {"error": f"{type(ex).__name__}: {ex}"}
    frows = []
    names = set(fams)
    for d in d30:
        p = partition_day(d)
        if p:
            names |= set(p[1])
    for f in names:
        frows.append({"family": f, "day": _book_round(fams.get(f)),
                      "d7": _sum_days(d7, lambda p, f=f: p[1].get(f)),
                      "d30": _sum_days(d30, lambda p, f=f: p[1].get(f))})
    frows.sort(key=lambda r: (-abs(r["day"]["net"]), -abs(r["d7"]["net"])))
    tot = defaultdict(float)
    for part_ in (books, fams):
        for a in part_.values():
            for k in ("rew", "pnl"):
                tot[k] += _f(a.get(k))
    blob = load_archive(iso)
    dt = day_totals(blob) if blob else {}
    tie = {"rew": round(tot["rew"], 2), "pnl": round(tot["pnl"], 2), "net": round(tot["rew"] + tot["pnl"], 2),
           "day_rew": round(_f(dt.get("rew")), 2), "day_pnl": round(_f(dt.get("pnl")), 2),
           "day_net": round(_f(dt.get("net")), 2)}
    tie["diff"] = round(tie["net"] - tie["day_net"], 2)
    tie["ok"] = abs(tot["rew"] - _f(dt.get("rew"))) < 0.05 and abs(tot["pnl"] - _f(dt.get("pnl"))) < 0.05
    mrows = {t: v for t, v in market_rows(blob)} if blob else {}
    try:
        tod = time_of_day(day, mrows)
    except Exception as ex:                  # noqa: BLE001 -- a report line, never the section
        tod = {"error": f"{type(ex).__name__}: {ex}"}
    _by_day, _spans, _launch, cdays = cheap_book()
    crow = cdays.get(iso) if isinstance(cdays.get(iso), dict) else None
    cheap_check = ({"rewards": round(_f(crow.get("rewards")), 2), "fill_cost": round(_f(crow.get("fill_cost")), 2),
                    "markets": crow.get("markets")} if crow else None)
    tdays = (_load_json(os.path.join(STATUS_DIR, CA_TRIAL_STORE), {}) or {}).get("days")
    trow = tdays.get(iso) if isinstance(tdays, dict) and isinstance(tdays.get(iso), dict) else None
    trial_check = ({"rewards": round(_f(trow.get("rewards")), 2), "fill_cost": round(_f(trow.get("fill_cost")), 2),
                    "markets": trow.get("markets")} if trow else None)
    live = [r for r in rows if not r.get("quiet")]
    # the nights row in parts, beside the night's own email (Jack 2026-12-08)
    for r in live:
        if r.get("key") == "nights" and (r.get("day") or {}).get("markets"):
            try:
                r["split"] = nights_split(day, mrows, specs)
            except Exception as ex:          # noqa: BLE001 -- a report line, never the section
                r["split"] = {"error": f"{type(ex).__name__}: {ex}"}
    dark = []
    for r in live:
        if r.get("status") != "live" or (r.get("day") or {}).get("markets"):
            continue
        try:
            r["dark_why"] = dark_why(r, spk.get(r["key"]) or {}, day, mrows, specs)
        except Exception as ex:              # noqa: BLE001 -- the flag stands, with the reason unread
            r["dark_err"] = f"{type(ex).__name__}: {ex}"
        if not r.get("dark_why"):
            dark.append(r["key"])
    return {"day": iso, "strategies": live, "quiet": [r for r in rows if r.get("quiet")], "families": frows,
            "tie": tie, "time_of_day": tod, "cheap_report": cheap_check, "trial_report": trial_check, "dark": dark,
            "unmapped": unmapped_book_keys(day), "windows": {"d7_from": d7[0] if d7 else None,
                                                             "d30_from": d30[0] if d30 else None},
            "basis": {"rew": "MODELLED (bot estimator, pre-floor)", "pnl": "MEASURED (MTM at last trade)"}}


def book_flags(day: date, ev: dict) -> List[dict]:
    """Section 0's rules on section 1b: the partition does not tie to the
    day's total (P1, data); a strategy-shaped config key the table does not
    map (P2, review: a strategy the email may not name); a live strategy that
    rested nothing all day (P2, ops)."""
    bk = ev.get("books") or {}
    if not bk or bk.get("error"):
        return []
    out = []
    tie = bk.get("tie") or {}
    if tie and not tie.get("ok"):
        out.append(_flag("book:tie-out", "data", "P1",
                         f"The strategy table does not sum to the day: {usd(tie.get('net'))} against the day's "
                         f"{usd(tie.get('day_net'))}",
                         "Section 1b splits the same day-archive rows the scorecard sums, so a gap means a row was "
                         "dropped or counted twice: a bug in imm_review.py (sec_books / partition_day).",
                         [f"rewards {usd(tie.get('rew'))} vs {usd(tie.get('day_rew'))}; trading "
                          f"{usd(tie.get('pnl'))} vs {usd(tie.get('day_pnl'))}"]))
    for u in bk.get("unmapped") or []:
        out.append(_flag(f"book:unmapped-{_slug(u['key'])}", "review", "P2",
                         f"Config key {u['key']} looks like a strategy of its own, and the strategy table does not "
                         f"map it",
                         "Section 1b names every strategy it knows (BOOK_KEYS_KNOWN in imm_review.py); a key shaped "
                         "like an AS family switch, a pilot's key, an end date or a quote window that it does not "
                         "know may be a strategy the email folds into its family unseen. Map it there: to a "
                         "strategy row, or to why it is not one.", [f"{u['key']} = {u.get('value')}"]))
    # a strategy ending within BOOK_ENDING_DAYS (Jack 2026-12-14: the foot traffic trial ran +$142
    # in four days and its 12/16 end reached no review): extend it, change it or let it end
    s_day, e_day = et_bounds(day)
    for r in (bk.get("strategies") or []) + (bk.get("quiet") or []):
        u = r.get("until")
        if u is None or r.get("status") == "off" or not s_day < u <= e_day + BOOK_ENDING_DAYS * 86400:
            continue
        left = (u - e_day) / 86400.0
        si, w = r.get("since") or {}, r.get("d7") or {}
        rec = (f"since {r['since_from']}: net {usd(si.get('net'))} = rewards {usd(si.get('rew'))} MODELLED and "
               f"trading {usd(si.get('pnl'))} MEASURED over {si.get('days', 0)} days; last 7 days "
               f"{usd(w.get('net'))} ({w.get('days', 0)}d)" if r.get("since_from") else
               "no record yet (no market of it in the day archive)")
        out.append(_flag(f"book:ending-{_slug(r['key'])}-{datetime.fromtimestamp(u, timezone.utc):%Y%m%d}",
                         "strategy", "P2",
                         f"{r['label']} ends {_until_words(u)}"
                         + (f", {left:.1f} days after the review day" if left > 0 else ", inside the review day")
                         + ": extend it, change it or let it end",
                         "A test that ends within 3 days is a decision for Jack before it ends, never after (Jack "
                         "2026-12-14, after the foot traffic trial's 12/16 end reached no review): give its record, "
                         "say whether its programs pay past the end, and make one call with its reason (extend "
                         "and to when, change what and why, or let it end), as a finding with a plan when it "
                         "changes anything. Its tasks, list and tests carry the end too: name them in the plan.",
                         [rec, past_end_words(r.get("after_end") or {}, u),
                          f"{r['label']}: {r.get('how') or ''}"]))
    labels = {r["key"]: r for r in bk.get("strategies") or []}
    for k in bk.get("dark") or []:
        r = labels.get(k) or {}
        out.append(_flag(f"book:dark-{_slug(k)}", "ops", "P2",
                         f"{r.get('label') or k} is live by its config but rested nothing all day",
                         "No market of it has a row in the day archive (a row needs only an order resting at "
                         "some point). Say why: its window, its floor or admission rules, a stop, or a fault.",
                         [f"{r.get('label') or k}: {r.get('how') or ''}"]
                         + ([f"its own list went unread ({r['dark_err']})"] if r.get("dark_err") else [])))
    return out


def _ev_books(ev: dict, a) -> None:
    bk = ev.get("books")
    if bk is None:
        return
    a("\n## 1b. Every strategy (the whole bot: its strategies, then the families)")
    if bk.get("error"):
        a(f"FAILED: {bk['error']} -- a finding of kind review.")
        return
    tie = bk.get("tie") or {}
    a("Every market of the day goes to the first strategy below that claims it that day (the bot's own records: "
      "the config each bot run logged, the wave lists, the cheap-side book, the graduates file), the rest to its "
      f"family. Rewards MODELLED, trading MEASURED (marked to the last trade). The rows sum to rewards "
      f"{usd(tie.get('rew'))} and trading {usd(tie.get('pnl'))}, net {usd(tie.get('net'))}: "
      + ("the day's total exactly." if tie.get("ok") else
         f"**NOT the day's {usd(tie.get('day_net'))}** (a P1 flag in section 0)."))
    a("A pilot is judged against its own stop rule; a wave or a family against its 7 days and its history. A "
      "series that joins a strategy counts as the strategy's for the whole day it joins.")
    a("")
    a("0.1c tick: a 0.1c mark move on the contracts the strategy held on the day (each market's larger of its "
      "start and end position), $0.001 a contract; **WITHIN A TICK**: the day's net is no bigger than that, so "
      "it says nothing either way (R-261130-07).")
    a("")
    a("| Strategy | Status | How it runs | Markets | Rewards | Trading | Net | 0.1c tick | 7 days | Since launch |")
    a("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for r in bk.get("strategies") or []:
        d, w, s = r.get("day") or {}, r.get("d7") or {}, r.get("since") or {}
        since = (f"{usd(s.get('net'))} since {r['since_from'][5:]}" if r.get("since_from") else "n/a")
        if r.get("capped"):
            since += f" (the last {BOOK_SINCE_MAX_DAYS} days)"
        tick = _tick_str(d.get("held")) + (" **WITHIN A TICK**" if _within_tick(d.get("net"), d.get("held")) else "")
        a(f"| {r['label']} | {r.get('status') or '?'} | {_cell(r.get('how') or '', 70)} | {d.get('markets', 0)} | "
          f"{usd(d.get('rew'))} | {usd(d.get('pnl'))} | **{usd(d.get('net'))}** | {tick} | {usd(w.get('net'))} "
          f"({w.get('days', 0)}d) | {since} |")
    nm = [r for r in bk.get("strategies") or [] if r.get("dark_why")]
    if nm:
        a("\nLive with no market of its own on the day, and why (no flag): "
          + "; ".join(f"{r['label']}: {r['dark_why']}" for r in nm) + ".")
    ch = next((r for r in bk.get("strategies") or [] if r.get("key") == "cheap" and r.get("day")), None)
    if ch:
        d = ch["day"]
        carry = _f(d.get("cr")) + _f(d.get("cs"))
        a(f"\n{ch['label']}, the day split: net {usd(d.get('net'))} = rewards {usd(d.get('rew'))} and new fills "
          f"{usd(d.get('new_fills'))}, against carry {usd(carry)} (the inventory held into the day, re-marked "
          f"{usd(d.get('cr'))} and settled {usd(d.get('cs'))}); {_f(d.get('held')):,.0f} contracts held, so one "
          f"0.1c tick is {usd(d.get('tick'), False)}"
          + (": **WITHIN A TICK**." if _within_tick(d.get("net"), d.get("held")) else "."))
    nt = next((r for r in bk.get("strategies") or [] if r.get("key") == "nights" and r.get("split")), None)
    if nt:
        a("\n" + nights_split_text(nt["split"]))
    q = bk.get("quiet") or []
    if q:
        a("\nNot running and holding nothing in 7 days: "
          + "; ".join(f"{r['label']} ({r.get('status')})" for r in q) + ".")
    a("")
    a(f"| Family (everything no strategy claims) | Markets | Rewards | Trading | Net | 7 days | "
      f"{BOOK_FAMILY_DAYS} days |")
    a("|---|---:|---:|---:|---:|---:|---:|")
    for f in bk.get("families") or []:
        d, w, m = f.get("day") or {}, f.get("d7") or {}, f.get("d30") or {}
        a(f"| {f['family']} | {d.get('markets', 0)} | {usd(d.get('rew'))} | {usd(d.get('pnl'))} | "
          f"**{usd(d.get('net'))}** | {usd(w.get('net'))} | {usd(m.get('net'))} |")
    td = bk.get("time_of_day") or {}
    a("\n### By time of day (the whole bot)")
    if td.get("error"):
        a(f"FAILED: {td['error']}")
    else:
        a("Rewards MODELLED, from the hourly moat (its hours sum to "
          f"{usd(td.get('rew_hours'))} against the archive's {usd(td.get('rew_archive'))}"
          + ("" if td.get("have_hours") else "; NO hourly file for the day, so rewards read 0 here") + "). "
          "Trading MEASURED: the day's own fills, each marked to its market's mark at the day's end (else its "
          "settlement in the day, else its last fill). Size is the resting-weighted size multiple in force.")
        a("")
        a("| ET hours | Rewards | Trading (the day's fills) | Net | Fills / contracts | Resting $ (avg) | Size |")
        a("|---|---:|---:|---:|---:|---:|---:|")
        for b in td.get("blocks") or []:
            a(f"| {b['block']} | {usd(b['rew'])} | {usd(b['trading'])} | **{usd(b['net'])}** | {b['fills']} / "
              f"{b['cts']:,} | {usd0(b.get('rest_avg'), False)} | "
              f"{'x' + format(b['size'], '.2f') if b.get('size') else 'n/a'} |")
        a(f"| Carried positions (the day's start inventory, re-marked or settled) | | {usd(td.get('carry'))} "
          f"| | | | |")
        a(f"| Not placed by hour (fees, and the end mark of a market closed out in the day) | | "
          f"{usd(td.get('unplaced'))} | | | | |")
    cr = bk.get("cheap_report")
    if cr:
        row = next((r for r in bk.get("strategies") or [] if r["key"] == "cheap"), None)
        rd = (row or {}).get("day") or {}
        a(f"\nCross-check: the cheap-side report's own day reads rewards {usd(cr.get('rewards'))} over "
          f"{cr.get('markets')} markets, fill cost {usd(cr.get('fill_cost'), False)}"
          + (f"; the row above holds {usd(rd.get('rew'))} over {rd.get('markets', 0)} markets with a row (the "
             "archive counts all of a market's quoting, the report the book's own orders)." if row else "."))
    tr = bk.get("trial_report")
    if tr:
        row = next((r for r in bk.get("strategies") or [] if r["key"] == "ca-trial"), None)
        rd = (row or {}).get("day") or {}
        a(f"\nCross-check: the foot traffic trial's own email reads rewards {usd(tr.get('rewards'))} over "
          f"{tr.get('markets')} markets, fill cost {usd(tr.get('fill_cost'), False)}"
          + (f"; the row above holds {usd(rd.get('rew'))} over {rd.get('markets', 0)} markets with a row." if row
             else "."))
    s_day, e_day = et_bounds(date.fromisoformat(bk["day"])) if bk.get("day") else (0.0, 0.0)
    for r in (bk.get("strategies") or []) + (bk.get("quiet") or []):
        u = r.get("until")
        if u is not None and r.get("status") != "off" and s_day < u <= e_day + BOOK_ENDING_DAYS * 86400:
            a(f"\n**{r['label']} ends {_until_words(u)}** (a flag in section 0): "
              + past_end_words(r.get("after_end") or {}, u) + ".")
    um = bk.get("unmapped") or []
    a("\nStrategy-shaped config keys the table does not map: "
      + ("none." if not um else "; ".join(f"`{u['key']}` = {u.get('value')}" for u in um)
         + " (each a flag in section 0)."))


# ---------------------------------------------------------------------------
# 1c. Running tests: improve, extend or end, and what to test next
# ---------------------------------------------------------------------------
# Jack 2026-12-14: "is the bot coming up with new ideas to test? and suggestions on
# improving the existing test? it should". The review offered 20 farming ideas from 11/27
# to 12/11 (most of them night-family members) and none on 12/12-12/13, and no lever ever
# looked at the tests already running: the nights pilot stepped x4 -> x6 on 12/06 and its
# margin fell from +$28.73/day to +$6.73/day with no suggestion; the foot traffic trial ran
# +$142 in four days and nothing proposed extending it, or trying its mechanism elsewhere.
# This section gives each running test (1b's pilots, trials and books) its record in one
# row, its end and its stop rule, and the pools the bot sat out on price in the day (the
# trial's mechanism, a 1-2c rung, fits there): the facts behind findings.json "tests", the
# review's one call a test a day, and "tests_next", the new test it offers or why none.
# IMM_REVIEW_TESTS=0 turns the section off.
TEST_KINDS = ("pilot", "trial", "book")
TEST_STOP_RULES = {
    "nights": "the family's $100/day loss halt; a member ends on any night worse than -$15",
    "ca-trial": "no trial rung rests once its markets hold $300 at cost (IMM_CA_TRIAL_STOP_USD)",
    "ls-trial": "no rung of its rests once its markets hold $300 at cost (IMM_LS_TRIAL_STOP_USD)",
    "cheap": "the $100 stop: a side holding $100 stops and unwinds at breakeven or better",
    "cpi-pilot": "out on release days in its blackout window"}
SAT_OUT_TOP = 12                  # the sat-out-on-price series listed
# The live A/Bs with a preregistered read (kind "ab": the toxic-fill pause and
# halving, Jack 2026-12-15 "Yes, build it") come from their own scorer
# (imm_tox_ab_report.review_rows), as does the precipitation pull's split test
# (imm_precip_pull_report), not from section 1b's books, each row with its
# record and stop rule. Until its read day an A/B runs as written: the review's
# call on it is keep or end (tests_checks), never a change mid-run.
# Each row names the series it covers ("series"), or says it runs on the whole book
# ("book_wide", the two toxic-fill tests): the portfolio digest makes no size call on a
# line a dated test is running on (Jack 2026-12-28: "Build all").
AB_KIND = "ab"


def sat_out_on_price(day: date) -> dict:
    """What the bot sat out on price in the ET day while a program paid: the
    selection snapshot's extreme_mid rows (the mid outside the bot's 5-90c
    band), each market at its latest such row of the day whose program had not
    ended, by series: markets, the listed pool $/day (the program's own $/day,
    not our share), how many sit long (mid 50c+, a NO rung is the cheap side),
    how many already rest a cheap-side or trial rung, and what a rung would pay
    (R-261221-07): the median mid of the cheap side, and how many have their
    cheap-side bid at 2c or under (that mid less half the row's spread)."""
    s, e = et_bounds(day)
    last: Dict[str, dict] = {}
    pat = b'"extreme_mid"'
    files = 0
    for u in utc_dates(day):
        p = imm_logfiles.resolve(os.path.join(STATUS_DIR, f"selection_snapshot_{u}.jsonl"))
        try:
            fh = imm_logfiles.open_bin(p)
        except OSError:
            continue
        files += 1
        with fh:
            for line in fh:
                if pat not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                t = r.get("ticker")
                ts = _ts_of(r.get("ts"))
                if r.get("decision") != "extreme_mid" or not t or ts is None or not s <= ts < e:
                    continue
                pe = _ts_of(r.get("program_end"))
                if (pe is not None and pe <= ts) or _f(r.get("dollars_per_day")) <= 0:
                    continue
                if t not in last or ts >= last[t]["_ts"]:
                    last[t] = {"_ts": ts, "series": r.get("series") or series_of(t),
                               "pool": _f(r.get("dollars_per_day")), "mid": _f(r.get("mid_cents"), 50.0),
                               "spread": _f(r.get("spread_cents"))}
    if not files:
        return {"error": "no selection snapshot for the day"}
    books = _load_json(os.path.join(STATUS_DIR, "cheap_side_books.json"), {}) or {}
    covered = (set((books.get("markets") or {}) if isinstance(books, dict) else {})
               | set(trial_book().get("now") or ()) | set(trial_book("ls").get("now") or ()))
    by: Dict[str, dict] = {}
    for t, r in last.items():
        b = by.setdefault(r["series"], {"series": r["series"], "family": family_of(r["series"])[0], "markets": 0,
                                        "pool": 0.0, "long": 0, "covered": 0, "pool_covered": 0.0,
                                        "n_touch_1_2c": 0, "_mids": []})
        cheap = min(r["mid"], 100.0 - r["mid"])
        b["_mids"].append(cheap)
        b["n_touch_1_2c"] += 1 if 0 < cheap - r["spread"] / 2.0 <= 2.0 else 0
        b["markets"] += 1
        b["pool"] += r["pool"]
        b["long"] += 1 if r["mid"] >= 50 else 0
        if t in covered:
            b["covered"] += 1
            b["pool_covered"] += r["pool"]
    rows = sorted(by.values(), key=lambda b: -(b["pool"] - b["pool_covered"]))
    for b in rows:
        b["pool"], b["pool_covered"] = round(b["pool"], 2), round(b["pool_covered"], 2)
        b["median_mid_cheap_side"] = round(statistics.median(b.pop("_mids")), 2)
    tot = sum(b["pool"] for b in rows)
    cov = sum(b["pool_covered"] for b in rows)
    return {"markets": len(last), "n_series": len(rows), "pool": round(tot, 2), "pool_covered": round(cov, 2),
            "covered": sum(b["covered"] for b in rows), "series": rows[:SAT_OUT_TOP]}


def sec_tests(day: date, ev: dict) -> dict:
    """1c: each running test's record, end and stop rule (from section 1b), and
    what the bot sat out on price (sat_out_on_price)."""
    bk = ev.get("books") or {}
    if bk.get("error"):
        return {"error": f"section 1b failed: {bk['error']}"}
    s_day, e_day = et_bounds(day)
    rows = []
    for r in bk.get("strategies") or []:
        if r.get("kind") not in TEST_KINDS:
            continue
        si, w, d = r.get("since") or {}, r.get("d7") or {}, r.get("day") or {}
        nd, n7 = int(si.get("days") or 0), int(w.get("days") or 0)
        u = r.get("until")
        rows.append({"key": r["key"], "label": r["label"], "kind": r["kind"], "status": r.get("status"),
                     "how": r.get("how"), "until": u,
                     "days_left": round((u - e_day) / 86400.0, 1) if u is not None and u > s_day else None,
                     "since_from": r.get("since_from"),
                     "day": {k: d.get(k) for k in ("net", "rew", "pnl", "markets")},
                     "d7": {k: w.get(k) for k in ("net", "rew", "pnl", "days")},
                     "since": {k: si.get(k) for k in ("net", "rew", "pnl", "days")},
                     "per_day_7": round(_f(w.get("net")) / n7, 2) if n7 else None,
                     "per_day_before": (round((_f(si.get("net")) - _f(w.get("net"))) / (nd - n7), 2)
                                        if nd > n7 and n7 else None),
                     "stop_rule": TEST_STOP_RULES.get(r["key"], ""), "series": r.get("series")})
    ab_error = None
    try:
        import imm_tox_ab_report
        rows.extend(imm_tox_ab_report.review_rows(STATUS_DIR, day))
    except Exception as ex:                  # noqa: BLE001 -- a report line, never the section
        ab_error = f"{type(ex).__name__}: {ex}"
    pull_error = None
    try:
        import imm_precip_pull_report
        rows.extend(imm_precip_pull_report.review_rows(STATUS_DIR, day))
    except Exception as ex:                  # noqa: BLE001 -- a report line, never the section
        pull_error = f"{type(ex).__name__}: {ex}"
    night_error = None
    try:
        import imm_sports_night_report
        rows.extend(imm_sports_night_report.review_rows(STATUS_DIR, day))
    except Exception as ex:                  # noqa: BLE001 -- a report line, never the section
        night_error = f"{type(ex).__name__}: {ex}"
    try:
        sat = sat_out_on_price(day)
    except Exception as ex:                  # noqa: BLE001 -- a report line, never the section
        sat = {"error": f"{type(ex).__name__}: {ex}"}
    out = {"tests": rows, "sat_out": sat}
    if ab_error:
        out["ab_error"] = ab_error
    if pull_error:
        out["pull_error"] = pull_error
    if night_error:
        out["night_error"] = night_error
    return out


def _ev_tests(ev: dict, a) -> None:
    te = ev.get("tests")
    if te is None:
        return
    a("\n## 1c. Running tests: improve, extend or end, and what to test next")
    if te.get("error"):
        a(f"FAILED: {te['error']} -- a finding of kind review.")
        return
    a("Jack 2026-12-14: \"is the bot coming up with new ideas to test? and suggestions on improving the existing "
      "test? it should\". Every test below gets ONE call in findings.json `tests` (keep / extend / widen / narrow / "
      "size-up / size-down / change / end, with the suggestion and its numbers); a call that changes anything is "
      "also an idea with a plan, its fingerprint in the call. And `tests_next` names the new test offered today "
      "(an idea's fingerprint) or says, lever by lever, why none. Rewards MODELLED, trading MEASURED.")
    a("")
    a("| Test | Status | Ends | Since launch | Per day: last 7 / before | Today | Stop rule |")
    a("|---|---|---|---:|---:|---:|---|")
    for r in te.get("tests") or []:
        si, d = r.get("since") or {}, r.get("day") or {}
        ends = (_until_words(r["until"]) + (f", {r['days_left']:.1f}d left" if r.get("days_left") is not None else "")
                if r.get("until") else "no end")
        since = (f"{usd(si.get('net'))} over {si.get('days', 0)}d since {r['since_from'][5:]} (rewards "
                 f"{usd(si.get('rew'))}, trading {usd(si.get('pnl'))})" if r.get("since_from") else "n/a")
        if r.get("record"):
            since = _cell(r["record"], 260)
        pd = (f"{usd(r.get('per_day_7'))} / {usd(r.get('per_day_before')) if r.get('per_day_before') is not None else 'n/a'}"
              if r.get("per_day_7") is not None else "n/a")
        a(f"| {r['label']} | {r.get('status') or '?'} | {ends} | {since} | {pd} | {usd(d.get('net'))} | "
          f"{_cell(r.get('stop_rule') or '', 70)} |")
    if not te.get("tests"):
        a("| none running | | | | | | |")
    if te.get("ab_error"):
        a(f"\nThe toxic-fill A/B rows FAILED: {te['ab_error']} -- a finding of kind review.")
    if te.get("pull_error"):
        a(f"\nThe precipitation pull test's row FAILED: {te['pull_error']} -- a finding of kind review.")
    if te.get("night_error"):
        a(f"\nThe sports ladders' overnight row FAILED: {te['night_error']} -- a finding of kind review.")
    so = te.get("sat_out") or {}
    a("\n### Sat out on price while a program paid (where a 1-2c rung could be the next test)")
    if so.get("error"):
        a(f"FAILED: {so['error']}")
        return
    a(f"The selection snapshot's extreme_mid rows (the mid outside the bot's 5-90c band): {so.get('markets', 0)} "
      f"markets in {so.get('n_series', 0)} series on {usd(so.get('pool'), False)}/day of listed pool (each "
      f"program's own $/day, an upper bound: not our share), {so.get('covered', 0)} of them already resting a "
      f"cheap-side or trial rung ({usd(so.get('pool_covered'), False)}/day). The foot traffic trial's own record "
      "(its row above) is the measured realisation to scale these by; a series a live feed settles, a one-person "
      "decision or a near-term resolution needs the farming checks of step 5b first. The cheap side's mid is what a "
      "rung there would cost: size it on that, not on the pool.")
    a("")
    a("| Series | Family | Markets | Pool $/day listed | Long (a NO rung) | Cheap side, median mid | "
      "Cheap bid at 1-2c | With a rung |")
    a("|---|---|---:|---:|---:|---:|---:|---:|")
    for b in so.get("series") or []:
        a(f"| {b['series']} | {b['family']} | {b['markets']} | {usd(b['pool'], False)} | {b['long']} | "
          f"{b['median_mid_cheap_side']:g}c | {b['n_touch_1_2c']} | "
          f"{b['covered']} ({usd(b['pool_covered'], False)}) |")


# ---------------------------------------------------------------------------
# 2. Attribution + 3. adverse selection (from the day archive)
# ---------------------------------------------------------------------------

def _agg(rows: Iterable[Tuple[str, dict]], key_fn) -> Dict[str, dict]:
    acc: Dict[str, dict] = defaultdict(lambda: defaultdict(float))
    for t, v in rows:
        a = acc[key_fn(t)]
        for k in SUM_KEYS:
            a[k] += _f(v.get(k))
        a["n"] += 1
    out = {}
    for k, a in acc.items():
        a = dict(a)
        a["net"] = a.get("rew", 0.0) + a.get("pnl", 0.0)
        out[k] = a
    return out


def _fam_key(t: str) -> str:
    return family_of(series_of(t))[0]


def _round_row(a: dict, keys=("rew", "pnl", "net", "fills", "cts", "rest")) -> dict:
    out = {k: round(_f(a.get(k)), 2) for k in keys}
    out["mk30_c"] = cpc(a.get("mk"), a.get("mk_cts"))
    out["fe_c"] = cpc(a.get("fe"), a.get("fe_cts"))
    out["m5_c"] = cpc(a.get("m5"), a.get("m5_cts"))
    out["m4_c"] = cpc(a.get("m4"), a.get("m4_cts"))
    out["mt_c"] = cpc(a.get("mt"), a.get("mt_cts"))
    return out


# Fills by OUR book side (R-261130-06). The pack showed losses by family, series and
# market, and fill edge and mark-outs by family, never our bid against our ask, so a
# one-sided leak (11/30: a Vercel series that lost only on its bids) took a hand script
# over weeks of fills each time. Under the persistent losers (section 2, 30 days) and the
# flagged events (section 2b, 7 days): each side's fills valued to date, the mid band
# (fills at 25-75c) apart. one_sided: one side carries SIDE_ONE_SIDED of the loss on
# SIDE_ONE_SIDED_CTS+ contracts of its own. IMM_REVIEW_SIDE_SPLIT=0 turns it off.
SIDE_SERIES_DAYS = 30
SIDE_EVENT_DAYS = 7
SIDE_ONE_SIDED = 0.8
SIDE_ONE_SIDED_CTS = 300.0
SIDE_MID = (25.0, 75.0)          # the mid band, by fill price in cents


def side_split_on() -> bool:
    return os.environ.get("IMM_REVIEW_SIDE_SPLIT", "1") != "0"


def _markets_meta() -> dict:
    global _META
    if _META is None:
        _META = _load_json(os.path.join(CACHE_DIR, "markets_meta.json"), {}) or {}
    return _META


def fills_by_side(keys: Iterable[str], by: str, day: date, days: int, now: Optional[float] = None) -> dict:
    """Our fills on `keys` (series when by is "series", else events) over the
    `days` ET days to `day`, split by OUR book side -- bid: we bought YES, ask:
    we sold it -- each valued to date: the settlement, else the bot's newest
    held mark, else the market record's value (imm_quoted_windows.now_values,
    the dashboard's order), d * (value - price) * contracts. Taker and pad
    fills are left out as the mark-outs leave them out, and counted apart; a
    fill with no value now is counted apart too. MEASURED.
    {"days", "from", "to", "keys": {key: {"bid": side, "ask": side, "apart",
    "unvalued_cts", "loss_share", "one_sided"}}}; a key with no fill is absent."""
    import imm_quoted_windows as qw
    want = set(keys or ())
    lo = day - timedelta(days=days - 1)
    out: dict = {"days": days, "from": lo.isoformat(), "to": day.isoformat(), "keys": {}}
    if not want:
        return out
    now = time.time() if now is None else float(now)
    t0, t1 = et_bounds(lo)[0], et_bounds(day)[1]

    def key(t: str) -> str:
        return series_of(t) if by == "series" else event_of(t)

    fills = [f for f in qw.load_fills(STATUS_DIR, t0, t1) if key(f["t"]) in want]
    if not fills:
        return out
    held, _at = qw.latest_held_marks(STATUS_DIR, now)
    vals = qw.now_values({f["t"] for f in fills}, qw.load_settlements(STATUS_DIR, t0, max(t1, now)), held,
                         _markets_meta())

    def side() -> dict:
        return {"fills": 0, "cts": 0.0, "usd": 0.0, "mid_cts": 0.0, "mid_usd": 0.0}

    acc: Dict[str, dict] = {}
    for f in fills:
        x = acc.setdefault(key(f["t"]), {"bid": side(), "ask": side(), "apart": {"fills": 0, "cts": 0.0},
                                         "unvalued_cts": 0.0})
        if f["taker"] or f["pad"]:
            x["apart"]["fills"] += 1
            x["apart"]["cts"] += f["n"]
            continue
        v = vals.get(f["t"])
        if v is None:
            x["unvalued_cts"] += f["n"]
            continue
        d = 1.0 if f["side"] == "bid" else -1.0
        mt = d * (v[0] - f["px"]) * f["n"] / 100.0
        s = x[f["side"]]
        s["fills"] += 1
        s["cts"] += f["n"]
        s["usd"] += mt
        if SIDE_MID[0] <= f["px"] <= SIDE_MID[1]:
            s["mid_cts"] += f["n"]
            s["mid_usd"] += mt
    for x in acc.values():
        for sd in ("bid", "ask"):
            s = x[sd]
            s["c"] = cpc(s["usd"], s["cts"])
            for k in ("cts", "mid_cts"):
                s[k] = round(s[k], 1)
            for k in ("usd", "mid_usd"):
                s[k] = round(s[k], 2)
        x["apart"]["cts"] = round(x["apart"]["cts"], 1)
        x["unvalued_cts"] = round(x["unvalued_cts"], 1)
        loss = {sd: max(0.0, -x[sd]["usd"]) for sd in ("bid", "ask")}
        tot = loss["bid"] + loss["ask"]
        top = max(("bid", "ask"), key=lambda sd: loss[sd])
        x["loss_share"] = round(loss[top] / tot, 3) if tot > 0 else None
        x["one_sided"] = (top if tot > 0 and loss[top] / tot >= SIDE_ONE_SIDED
                          and x[top]["cts"] >= SIDE_ONE_SIDED_CTS else None)
    out["keys"] = acc
    return out


def _side_text(k: str, x: Optional[dict]) -> str:
    """One key's line under a table: each side's contracts, $ to date, c a
    contract and its mid band; what was left apart; ONE-SIDED in bold."""
    if not x:
        return f"- {k}: no fills in the window"

    def one(lab: str, s: dict) -> str:
        if not s.get("cts"):
            return f"{lab} none"
        return (f"{lab} {s['cts']:,.0f} ct {usd(s['usd'])} ({_c(s.get('c'))}; mid band {s['mid_cts']:,.0f} ct "
                f"{usd(s['mid_usd'])})")

    ap = x.get("apart") or {}
    extra = []
    if ap.get("fills"):
        extra.append(f"{ap['fills']} taker/pad fill(s), {ap['cts']:,.0f} ct, left out")
    if x.get("unvalued_cts"):
        extra.append(f"{x['unvalued_cts']:,.0f} ct with no value now, left out")
    sd = x.get("one_sided")
    return (f"- {k}: " + one("bids", x["bid"]) + "; " + one("asks", x["ask"])
            + ("; " + "; ".join(extra) if extra else "")
            + (f". **ONE-SIDED: the {sd}s carry {_f(x.get('loss_share')) * 100:.0f}% of the loss**" if sd else "")
            + ".")


def sec_attribution(day: date) -> dict:
    iso = day.isoformat()
    days = [d for d in archive_days() if d <= iso]
    blob = load_archive(iso)
    if not blob:
        return {"error": f"no day archive for {iso}"}
    d_rows = list(market_rows(blob))
    win7 = days[-7:]
    win30 = days[-30:]
    rows7: List[Tuple[str, dict]] = []
    rows30: List[Tuple[str, dict]] = []
    for x in win30:
        b = blob if x == iso else load_archive(x)
        if not b:
            continue
        rr = list(market_rows(b))
        rows30.extend(rr)
        if x in win7:
            rows7.extend(rr)
    fam_d, fam7, fam30 = _agg(d_rows, _fam_key), _agg(rows7, _fam_key), _agg(rows30, _fam_key)
    fams = sorted(set(fam_d) | set(fam7) | set(fam30),
                  key=lambda f: _f((fam30.get(f) or {}).get("net")))
    families = []
    for f in fams:
        a, b, c = fam_d.get(f) or {}, fam7.get(f) or {}, fam30.get(f) or {}
        families.append({"family": f, "day": _round_row(a), "d7": _round_row(b),
                         "d30": _round_row(c)})
    ev_d = _agg(d_rows, event_of)
    held_ev: Dict[str, float] = defaultdict(float)      # the contracts a 0.1c tick moves (R-261130-07)
    for t, v in d_rows:
        held_ev[event_of(t)] += _held(v)
    ser7, ser30 = _agg(rows7, series_of), _agg(rows30, series_of)
    worst_ev = sorted(ev_d.items(), key=lambda kv: kv[1]["net"])[:12]
    best_ev = sorted(ev_d.items(), key=lambda kv: -kv[1]["net"])[:8]
    worst_mk = sorted(d_rows, key=lambda tv: _f(tv[1].get("pnl")))[:12]
    losers = []
    for s, a in ser30.items():
        b = ser7.get(s) or {}
        if a["net"] < -25 and _f(b.get("net")) < 0:
            losers.append((s, a, b))
    losers.sort(key=lambda x: x[1]["net"])
    winners = sorted(((s, a) for s, a in ser30.items() if a["net"] > 0),
                     key=lambda x: -x[1]["net"])[:10]
    out = {
        "families": families,
        "worst_events": [{"event": e, **_round_row(a), "held": round(held_ev[e]), "tick": _tick(held_ev[e]),
                          "within_tick": _within_tick(a["net"], held_ev[e])} for e, a in worst_ev],
        "best_events": [{"event": e, **_round_row(a)} for e, a in best_ev],
        "worst_markets": [{"ticker": t, "pnl": round(_f(v.get("pnl")), 2),
                           "carry_remark": round(_f(v.get("cr")), 2),
                           "carry_settled": round(_f(v.get("cs")), 2),
                           "new_fills": round(_f(v.get("pnl")) - _f(v.get("cr")) - _f(v.get("cs")), 2),
                           "rew": round(_f(v.get("rew")), 2), "fills": _f(v.get("fills")),
                           "cts": round(_f(v.get("cts"))), "mt_c": cpc(v.get("mt"), v.get("mt_cts")),
                           "pos1": v.get("pos1"), "settled": v.get("settled")}
                          for t, v in worst_mk if _f(v.get("pnl")) < 0],
        "persistent_losers": [{"series": s, "family": family_of(s)[0], "net30": round(a["net"], 2),
                               "rew30": round(a.get("rew", 0), 2), "pnl30": round(a.get("pnl", 0), 2),
                               "net7": round(_f(b.get("net")), 2),
                               "mt_c30": cpc(a.get("mt"), a.get("mt_cts"))}
                              for s, a, b in losers[:15]],
        "top_series_30d": [{"series": s, "family": family_of(s)[0], "net30": round(a["net"], 2),
                            "rew30": round(a.get("rew", 0), 2), "pnl30": round(a.get("pnl", 0), 2)}
                           for s, a in winners],
        "windows": {"d7_from": win7[0] if win7 else None, "d30_from": win30[0] if win30 else None},
    }
    # the persistent losers' fills by our own book side (R-261130-06)
    if side_split_on() and out["persistent_losers"]:
        try:
            ss = fills_by_side([r["series"] for r in out["persistent_losers"]], "series", day, SIDE_SERIES_DAYS)
            out["side_split"] = {k: ss[k] for k in ("days", "from", "to")}
            for r in out["persistent_losers"]:
                r["sides"] = ss["keys"].get(r["series"])
        except Exception as e:  # noqa: BLE001 -- a line of its own, never the section
            out["side_split"] = {"error": f"{type(e).__name__}: {e}"}
    return out


EXIT_TOP = 25          # the exit book's rows in the pack, the largest losses first


def sec_exits(day: date) -> dict:
    """The exit book (R-261125-07): every market the bot still holds whose
    series had no paying pool on the day -- its position, average cost, mark,
    the contracts the day's fills closed, and the days to flat at that rate --
    so the pack says whether an exit is working. MEASURED: the bot's newest
    position snapshot (marks sink) and the day's fills; "no paying pool" is the
    hourly moat's pool at 0 in every hour the series appears, or the series
    absent from it (nothing rests: riding to settlement). 11/27: two House
    races shed exactly 175 contracts each, at a loss, and nothing said whether
    the exit was working."""
    ensure_hourly(day)             # the day's hourly moat (memoised: the moat section reuses it)
    return exit_book(day)


def exit_book(day: date, top: Optional[int] = EXIT_TOP) -> dict:
    """sec_exits' book from the hourly moat already on disk: read-only (no
    ensure_hourly, which writes the moat), so imm_exit_value (R-261214-09) reads
    the same book outside collect. `top` None keeps every row."""
    import imm_quoted_windows as qw
    snap, snap_at = qw.latest_snapshot(STATUS_DIR, time.time())
    paid, seen = set(), set()
    p = hourly_path(day.isoformat())
    try:
        with open(p, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                s = r.get("series") or ""
                seen.add(s)
                if _f(r.get("pool")) > 0:
                    paid.add(s)
        have_hours = True
    except OSError:
        have_hours = False
    if not have_hours:
        return {"note": f"no hourly moat for {day.isoformat()} yet, so no paying-pool test", "rows": []}
    pos_of = {t: _f(r.get("pos")) for t, r in snap.items()}
    t0, t1 = et_bounds(day)
    closed: Dict[str, float] = defaultdict(float)
    for f in qw.load_fills(STATUS_DIR, t0, t1):
        pos = pos_of.get(f["t"], 0.0)
        if (pos < 0 and f["side"] == "bid") or (pos > 0 and f["side"] == "ask"):
            closed[f["t"]] += f["n"]                    # a fill on the reducing side
    rows = []
    for t, r in snap.items():
        pos = _f(r.get("pos"))
        s = r.get("series") or series_of(t)
        if not pos or s in paid:
            continue
        avg, mark = qw._fn(r.get("avg_cents")), qw._fn(r.get("mark_cents"))
        c = closed.get(t, 0.0)
        rows.append({"ticker": t, "series": s, "family": family_of(s)[0], "pos": pos, "avg_c": avg,
                     "event": r.get("event_ticker") or event_of(t),
                     "mark_c": mark, "last_c": qw._fn(r.get("last_cents")),
                     "unrealized": round((mark - avg) * pos / 100.0, 2) if avg is not None and mark is not None else None,
                     "closed_day": round(c, 1), "days_to_flat": round(abs(pos) / c, 1) if c > 0 else None,
                     "managed": s in seen})
    rows.sort(key=lambda x: (_f(x["unrealized"]), -abs(x["pos"])))
    fam: Dict[str, dict] = {}
    for x in rows:
        a = fam.setdefault(x["family"], {"markets": 0, "contracts": 0.0, "unrealized": 0.0, "closed_day": 0.0,
                                         "riding": 0})
        a["markets"] += 1
        a["contracts"] += abs(x["pos"])
        a["unrealized"] += _f(x["unrealized"])
        a["closed_day"] += x["closed_day"]
        a["riding"] += 0 if x["closed_day"] else 1
    for a in fam.values():
        a["contracts"], a["unrealized"], a["closed_day"] = (round(a["contracts"]), round(a["unrealized"], 2),
                                                            round(a["closed_day"], 1))
    return {"snapshot_at": et_str(snap_at) if snap_at else None, "snapshot_ts": snap_at, "markets": len(rows),
            "contracts": round(sum(abs(x["pos"]) for x in rows)),
            "unrealized": round(sum(_f(x["unrealized"]) for x in rows), 2),
            "closed_day": round(sum(x["closed_day"] for x in rows), 1),
            "riding": sum(1 for x in rows if not x["closed_day"]),
            "by_family": dict(sorted(fam.items(), key=lambda kv: kv[1]["unrealized"])),
            "rows": rows if top is None else rows[:top]}


def sec_exit_value(day: date) -> dict:
    """2c. The exit book priced (imm_exit_value, R-261214-09): for every exit-book
    market, the cash a close frees (bid x contracts, less the taker fee and the
    collateral Kalshi released early that the close takes back) against what it
    gives up at the mark, and a CLOSE / HOLD / NOTHING TO FREE call ranked by cash
    per dollar given up. Writes daily_review/<day>/exit_value.json (every line);
    the pack keeps the totals and the top CLOSE lines. Read-only on the bot."""
    import imm_exit_value
    ensure_hourly(day)             # the exit book's paying-pool test (memoised: the exits section built it)
    return imm_exit_value.review_block(imm_exit_value.run(day, sys.modules[__name__]))


def _ev_exit_value(ev: dict, a) -> None:
    # 2c the exit book's collateral against its residual upside (R-261214-09)
    import imm_exit_value
    imm_exit_value.render(ev.get("exit_value"), a)


# ---------------------------------------------------------------------------
# 2d. Losers with a new program ahead (2026-12-26; standing approval S1, Jack 2026-12-15)
# ---------------------------------------------------------------------------
# Monthly rain lost through December and its January programs (279 markets, 40 cities) were on
# Kalshi's list the day before they began, but nothing here set the two side by side: a session
# found it by hand that morning. Each BATCH is the markets of one family whose programs start and
# end on the same ET days (a family's cities are a series each, so no one series shows the loss),
# read against what those series earned over the last LOSERS_AHEAD_DAYS days. A batch is listed
# when it, or one series in it, netted LOSERS_AHEAD_NET or worse. IMM_REVIEW_LOSERS_AHEAD=0
# turns it off.
LOSERS_AHEAD_DAYS = 35            # the record read: a monthly program and its last days
LOSERS_AHEAD_NEXT = 8.0           # programs starting within this many days of the day's end
LOSERS_AHEAD_NET = -100.0         # rewards plus trading over the record, $
LOSERS_AHEAD_SHOW = 12


def sec_losers_ahead(day: date) -> dict:
    """2d. Reward programs about to start on series that lately lost money: {"batches": [{family,
    start, end, series, markets, pool, rew, pnl, new_fills, net, fills, cts, worst}], ...}, the
    worst first. Rewards MODELLED, trading MEASURED at the last trade, the pool Kalshi's."""
    import imm_program_life as pl
    e_day = et_bounds(day)[1]
    ahead: Dict[Tuple[str, str, str], dict] = {}

    def on_record(t: str, rec: dict) -> None:
        for a, b, usd_ in program_periods(rec):
            if e_day <= a < e_day + LOSERS_AHEAD_NEXT * 86400.0:
                s = series_of(t)
                k = (family_of(s)[0], pl.et(a)[:5], pl.et(b)[:5])
                x = ahead.setdefault(k, {"at": a, "pool": 0.0, "markets": set(), "series": set()})
                x["at"] = min(x["at"], a)
                x["pool"] += usd_
                x["markets"].add(t)
                x["series"].add(s)
    try:
        stream_programs(programs_path(), on_record)
    except (OSError, ValueError) as e:
        return {"error": f"reward_programs.json unreadable: {type(e).__name__}: {e}"}
    rec: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    n = 0
    for i in range(LOSERS_AHEAD_DAYS):
        blob = load_archive((day - timedelta(days=i)).isoformat())
        if not blob:
            continue
        n += 1
        for t, v in market_rows(blob):
            r = rec[series_of(t)]
            for k in ("rew", "pnl", "cr", "cs", "fills", "cts"):
                r[k] += _f(v.get(k))
    net = lambda s: rec[s]["rew"] + rec[s]["pnl"] if s in rec else 0.0
    rows = []
    for (fam, a, b), x in ahead.items():
        tot = {k: sum(rec[s][k] for s in x["series"] if s in rec) for k in ("rew", "pnl", "cr", "cs", "fills", "cts")}
        worst = sorted(((s, net(s)) for s in x["series"] if net(s) < 0), key=lambda w: w[1])[:3]
        if tot["rew"] + tot["pnl"] > LOSERS_AHEAD_NET and not (worst and worst[0][1] <= LOSERS_AHEAD_NET):
            continue
        rows.append({"family": fam, "start": a, "end": b, "in_h": round((x["at"] - e_day) / 3600.0, 1),
                     "series": len(x["series"]), "markets": len(x["markets"]), "pool": round(x["pool"]),
                     "rew": round(tot["rew"], 2), "pnl": round(tot["pnl"], 2),
                     "new_fills": round(tot["pnl"] - tot["cr"] - tot["cs"], 2),
                     "net": round(tot["rew"] + tot["pnl"], 2), "fills": int(tot["fills"]), "cts": round(tot["cts"]),
                     "worst": [[s, round(v, 2)] for s, v in worst]})
    rows.sort(key=lambda r: r["net"])
    return {"batches": rows, "ahead": len(ahead), "days": n}


def _ev_losers_ahead(ev: dict, a) -> None:
    la = ev.get("losers_ahead")
    a("## 2d. Losers with a new program ahead")
    if la is None:
        a("Not collected (IMM_REVIEW_LOSERS_AHEAD=0).")
        return
    if la.get("error"):
        a(f"Failed: {la['error']}")
        return
    a(f"Kalshi's programs that start within {LOSERS_AHEAD_NEXT:g} days of the day's end, one batch a family x start x "
      f"end day, against their series' last {la.get('days')} days: rewards MODELLED, trading MEASURED at the last "
      f"trade, the pool Kalshi's. Listed: a batch, or a series in it, at {usd(LOSERS_AHEAD_NET)} or worse.")
    rows = la.get("batches") or []
    if not rows:
        a(f"None of the {la.get('ahead')} batches ahead.")
        return
    a("| family | program (ET) | starts in | series | markets | pool | net | rewards | trading | new fills | fills | "
      "contracts | worst series |")
    a("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for r in rows[:LOSERS_AHEAD_SHOW]:
        a(f"| {r['family']} | {r['start']} to {r['end']} | {r['in_h']:g} h | {r['series']} | {r['markets']} | "
          f"${r['pool']:,.0f} | {usd(r['net'])} | {usd(r['rew'])} | {usd(r['pnl'])} | {usd(r['new_fills'])} | "
          f"{r['fills']} | {r['cts']:,} | " + ", ".join(f"{s} {usd(v)}" for s, v in r["worst"]) + " |")
    if len(rows) > LOSERS_AHEAD_SHOW:
        a(f"... and {len(rows) - LOSERS_AHEAD_SHOW} more.")


# ---------------------------------------------------------------------------
# 2b. Concentration: one-way books building per event (R-261128-06)
# ---------------------------------------------------------------------------
# On 11/28 monthly rain at x15 sold 12,508 of its 13,147 contracts one way and
# four city events passed 1,000 net short (LA -1,611); nothing in the pack
# showed a book building inside a program that still paid, because the exit
# book reads only ended programs. The launcher's per-event net cap is 1,000
# (IMM_MAX_EVENT), and a family's size multiplier scales it (x15 -> 15,000), so
# an event past 1,000 is one only a multiplier allowed. IMM_REVIEW_CONCENTRATION=0
# turns it off.
CONC_EVENT_BASE = 1000.0          # the launcher's IMM_MAX_EVENT, before any family multiplier
CONC_ONE_WAY = 0.8                # the day's fills on one side ...
CONC_MIN_CTS = 500.0              # ... on at least this many contracts
CONC_SHOW = 15
# R-261129-05: monthly rain built a large book one way on the last day its pool paid, and
# no section said the program was ending. Each flagged event now shows its program's
# days left (the latest period end among its markets in Kalshi's program list, from the
# end of the review day) and how many of its markets' programs had ended by then; a
# flagged event whose program ends within CONC_END_DAYS of the day's end, or ended in
# the day, is BUILDING INTO A PROGRAM END: its inventory outlives the pool that paid for it.
# A rolling program (CONC_ROLLING+ periods back to back) is listed only a period or two
# ahead and renews (12/06: all three such rows were daily or weekly rolls listed 2 days
# out), so it counts only once its list ends inside the day: by the list's write, 8 hours
# later, a renewal would be listed.
CONC_END_DAYS = 2.0
CONC_END_FLAG = "BUILDING INTO A PROGRAM END"
CONC_ROLLING = 3                  # this many periods back to back: a rolling program that may renew
CONC_ROLL_GAP_S = 3600.0          # a gap up to this long still counts as back to back


def event_program(day_end: float, markets: Optional[Dict[str, list]]) -> dict:
    """An event's program as of `day_end`, from its markets' periods
    (program_events): days left to the latest period end (negative once it
    ended), the markets with a program and those whose last period ended by
    then, and the run of back-to-back periods that ends the market lasting
    longest ("rolling" from CONC_ROLLING of them)."""
    ends = {t: max(b for _a, b in ps) for t, ps in (markets or {}).items() if ps}
    if not ends:
        return {"markets": 0}
    last = max(ends, key=lambda t: (ends[t], t))
    end = ends[last]
    ps = sorted(markets[last])
    run = 1
    for (_a0, b0), (a1, _b1) in zip(reversed(ps[:-1]), reversed(ps[1:])):
        if abs(a1 - b0) > CONC_ROLL_GAP_S:
            break
        run += 1
    return {"markets": len(ends), "ended": sum(1 for b in ends.values() if b <= day_end),
            "end": end, "end_et": et_str(end), "days_left": round((end - day_end) / 86400.0, 2),
            "rolling": run if run >= CONC_ROLLING else None}


def sec_concentration(day: date) -> dict:
    """Per event, from the bot's newest position snapshot (marks sink) and the
    day's fills: net YES contracts, gross, collateral at cost, unrealized at
    the mark, the day's bought / sold contracts and their one-way share, and
    whether its series paid on the day (the hourly moat). Flagged: net past
    CONC_EVENT_BASE, or one-way CONC_ONE_WAY+ on CONC_MIN_CTS+ contracts.
    MEASURED (positions, fills, marks at the last trade)."""
    import imm_quoted_windows as qw
    ensure_hourly(day)
    snap, snap_at = qw.latest_snapshot(STATUS_DIR, time.time())
    paid = set()
    try:
        with open(hourly_path(day.isoformat()), encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                if _f(r.get("pool")) > 0:
                    paid.add(r.get("series") or "")
    except OSError:
        pass
    ev: Dict[str, dict] = {}

    def slot(e: str, s: str) -> dict:
        return ev.setdefault(e, {"event": e, "series": s, "net": 0.0, "gross": 0.0, "cost": 0.0,
                                 "unrealized": 0.0, "unmarked": 0, "strikes": 0, "bought": 0.0, "sold": 0.0})

    for t, r in snap.items():
        pos = _f(r.get("pos"))
        if not pos:
            continue
        s = r.get("series") or series_of(t)
        x = slot(event_of(t), s)
        avg, mark = qw._fn(r.get("avg_cents")), qw._fn(r.get("mark_cents"))
        x["net"] += pos
        x["gross"] += abs(pos)
        x["strikes"] += 1
        if avg is not None:
            x["cost"] += (pos * avg if pos > 0 else -pos * (100.0 - avg)) / 100.0
            if mark is not None:
                x["unrealized"] += (mark - avg) * pos / 100.0
            else:
                x["unmarked"] += 1
    t0, t1 = et_bounds(day)
    for f in qw.load_fills(STATUS_DIR, t0, t1):
        x = slot(event_of(f["t"]), series_of(f["t"]))
        if f["side"] == "bid":
            x["bought"] += f["n"]
        else:
            x["sold"] += f["n"]
    rows = []
    for x in ev.values():
        traded = x["bought"] + x["sold"]
        x["one_way"] = round(max(x["bought"], x["sold"]) / traded, 3) if traded else None
        x["way"] = ("sold" if x["sold"] > x["bought"] else "bought") if traded else ""
        x["paying"] = x["series"] in paid
        x["family"] = family_of(x["series"])[0]
        why = []
        if abs(x["net"]) > CONC_EVENT_BASE:
            why.append(f"past {CONC_EVENT_BASE:,.0f} net")
        if traded >= CONC_MIN_CTS and (x["one_way"] or 0) >= CONC_ONE_WAY:
            why.append(f"{x['one_way']:.0%} {x['way']}")
        x["flag"] = why
        for k in ("net", "gross", "bought", "sold"):
            x[k] = round(x[k], 1)
        x["cost"], x["unrealized"] = round(x["cost"], 2), round(x["unrealized"], 2)
        if x["net"] or traded:
            rows.append(x)
    flagged = [x for x in rows if x["flag"]]
    # each flagged event's program: days left from the day's end, markets ended (R-261129-05)
    prog_err = None
    if flagged:
        try:
            pe = program_events({x["event"] for x in flagged}, {x["series"] for x in flagged})
        except Exception as e:  # noqa: BLE001 -- the columns read n/a, never the section
            pe = {"error": f"{type(e).__name__}: {e}"}
        prog_err = pe.get("error")
        day_end = et_bounds(day)[1]
        for x in flagged:
            p = {"error": prog_err} if prog_err else event_program(day_end, (pe.get("events") or {}).get(x["event"]))
            x["program"] = p
            dl = p.get("days_left")
            x["end_flag"] = dl is not None and -1.0 < dl <= (0.0 if p.get("rolling") else CONC_END_DAYS)
            if x["end_flag"]:
                x["flag"].insert(0, CONC_END_FLAG)
    # a build into a program's end first (never cut by CONC_SHOW), then a one-way build
    # inside a paying program, then by money at cost
    flagged.sort(key=lambda x: (not x.get("end_flag"), not x["paying"], not any("%" in w for w in x["flag"]),
                                -x["cost"]))
    # the shown events' fills by our own book side over a week (R-261130-06)
    side = None
    if side_split_on() and flagged:
        try:
            ss = fills_by_side([x["event"] for x in flagged[:CONC_SHOW]], "event", day, SIDE_EVENT_DAYS)
            side = {k: ss[k] for k in ("days", "from", "to")}
            for x in flagged[:CONC_SHOW]:
                x["sides"] = ss["keys"].get(x["event"])
        except Exception as e:  # noqa: BLE001 -- a line of its own, never the section
            side = {"error": f"{type(e).__name__}: {e}"}
    fam: Dict[str, dict] = {}
    for x in flagged:
        a = fam.setdefault(x["family"], {"events": 0, "net": 0.0, "cost": 0.0, "unrealized": 0.0})
        a["events"] += 1
        a["net"] += x["net"]
        a["cost"] += x["cost"]
        a["unrealized"] += x["unrealized"]
    for a in fam.values():
        a["net"], a["cost"], a["unrealized"] = round(a["net"]), round(a["cost"], 2), round(a["unrealized"], 2)
    return {"snapshot_at": et_str(snap_at) if snap_at else None, "events": len(rows),
            "past_base": sum(1 for x in rows if abs(x["net"]) > CONC_EVENT_BASE),
            "past_base_paying": sum(1 for x in rows if abs(x["net"]) > CONC_EVENT_BASE and x["paying"]),
            "one_way": sum(1 for x in rows if any("%" in w for w in x["flag"])),
            "flagged": len(flagged), "by_family": dict(sorted(fam.items(), key=lambda kv: kv[1]["unrealized"])),
            "into_end": sum(1 for x in flagged if x.get("end_flag")), "programs_error": prog_err,
            "side_split": side, "rows": flagged[:CONC_SHOW]}


def _ev_concentration(ev: dict, a) -> None:
    cc = ev.get("concentration")
    if cc is None:
        return
    a("\n## 2b. Concentration (per event: net position, cost and one-way flow; R-261128-06)")
    if cc.get("error"):
        a(f"FAILED: {cc['error']}")
        return
    a(f"Positions as of {cc.get('snapshot_at')} ET [M]; fills of the day [M]; marks at the last trade [M]. "
      f"{cc.get('events')} events held or traded; {cc.get('past_base')} past {CONC_EVENT_BASE:,.0f} net "
      f"({cc.get('past_base_paying')} in a program that paid on the day; the launcher's per-event cap, so only a "
      f"family multiplier or a wave list's own cap lets an event past it); {cc.get('one_way')} with {CONC_ONE_WAY:.0%}+ of {CONC_MIN_CTS:,.0f}+ "
      "contracts on one side. A paying event past the base or one-way is a book building while it still earns: "
      "say whether that size is chosen (Jack) or came along with a size knob.")
    rows = cc.get("rows") or []
    if not rows:
        a("- none flagged")
        return
    a(f"Program left: from the end of the review day to the latest period end among the event's markets in "
      f"Kalshi's program list (reward_programs.json) [M]; rolling: {CONC_ROLLING}+ periods back to back, listed a "
      f"period or two ahead as it renews. Ended: its markets whose program had ended by then. **{CONC_END_FLAG}** "
      f"({cc.get('into_end', 0)} today): a flagged event whose program ends within {CONC_END_DAYS:g} days of the "
      "day's end or ended in it (a rolling one: whose list ends inside the day, so it did not renew), so the "
      "inventory outlives the pool that paid for it (R-261129-05): say what holds it after the program and what it "
      "costs to carry or unwind."
      + (f" The program list did not read ({cc['programs_error']}): the two columns read n/a."
         if cc.get("programs_error") else ""))
    fam = cc.get("by_family") or {}
    if fam:
        a("By family: " + "; ".join(f"{k} {v['events']} events, net {v['net']:+,} ct, {usd0(v['cost'], False)} at "
                                     f"cost, {usd(v['unrealized'])} unrealized" for k, v in fam.items()))
    a("| Event | Pays | Program left | Ended | Net | Gross | Strikes | At cost | Unrealized | Day bought / sold | Flag |")
    a("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|")
    for x in rows:
        left, ended = _conc_program_cells(x.get("program"))
        a(f"| {x['event']} | {'yes' if x['paying'] else 'no'} | {left} | {ended} | {x['net']:+,.0f} | "
          f"{x['gross']:,.0f} | {x['strikes']} | {usd0(x['cost'], False)} | {usd(x['unrealized'])} | "
          f"{x['bought']:,.0f} / {x['sold']:,.0f} | {', '.join(x['flag'])} |")
    _ev_side_split(cc.get("side_split"), [(x["event"], x.get("sides")) for x in rows], a)


def _conc_program_cells(p: Optional[dict]) -> Tuple[str, str]:
    """Section 2b's Program left and Ended cells (event_program)."""
    if not p or p.get("error"):
        return "n/a", "n/a"
    if not p.get("markets"):
        return "no program", "-"
    dl = _f(p.get("days_left"))
    left = (f"{dl:.1f} d" if dl >= 0 else f"ended {p.get('end_et')}") + (
        f" (rolling x{p['rolling']})" if p.get("rolling") else "")
    return left, f"{p.get('ended', 0)} of {p['markets']}"


def sec_adverse(day: date) -> dict:
    s, e = et_bounds(day)
    kinds: Counter = Counter()
    by_event: Counter = Counter()
    for u in utc_dates(day):
        for r in _iter_jsonl(os.path.join(STATUS_DIR, f"toxic_halts_{u}.jsonl")):
            ts = _ts_of(r.get("ts"))
            if ts is None or not (s <= ts < e):
                continue
            kinds[r.get("kind") or "?"] += 1
            if r.get("kind") == "pickoff":
                by_event[r.get("event") or event_of(r.get("ticker") or "")] += 1
    sweeps: Counter = Counter()
    for u in utc_dates(day):
        for r in _iter_jsonl(os.path.join(STATUS_DIR, f"ws_sweep_{u}.jsonl")):
            ts = _ts_of(r.get("ts"))
            if ts is not None and s <= ts < e:
                sweeps[str(r.get("mode") or r.get("kind") or "trip")] += 1
    return {"toxic": dict(kinds), "pickoff_events": by_event.most_common(10),
            "sweeps": dict(sweeps)}


# ---------------------------------------------------------------------------
# 3d. Loss cases (Jack 2026-12-29)
# ---------------------------------------------------------------------------
# Jack 2026-12-29: "each large loss or consistent pattern of losses should be
# picked up and investigated on daily review email, with a proposed suggestion
# if needed. exactly like what you did here". "Here": from 12/27 cheap
# state-primary names made round trips (a block bought, our bid walked up 0.1c
# at a time behind tiny bids, the block sold to it, our close sold lower), a
# different state each time. Step 4 ranks the day's losers by NET (rewards +
# trading) by event and by series: each state is its own event, and the series
# nets well over zero on its rewards, so two reviews passed them and it took
# Jack's own question to find them. This section finds them by rule, on TRADING
# alone, market by market:
#   - a market whose fills of the day are marked LOSS_CASE_USD or worse to date,
#     a held market at the OUTSIDE book's middle and not at the last trade (in a
#     thin market the last trade is our own fill: a bought block reads as no
#     loss, which is the other reason the reviews passed these);
#   - a market whose round trips closed in the day (a position opened and closed
#     again inside LOSS_RT_HOURS, at our own fill prices) net LOSS_RT_USD or worse;
#   - a series with such cases in LOSS_PATTERN_MIN+ markets, or on that many
#     days, of the last LOSS_PATTERN_DAYS, one of them on the day (a pattern);
#   - a series whose fills lost on LOSS_DRIP_DAYS+ of those days, the day among
#     them, and LOSS_DRIP_USD in sum (a pattern with no one market standing out).
# Each of the largest gets its trace: our own best order price beside the
# outside book, half-hour by half-hour, over the day before its fills, and the
# bot log's guard lines on the market -- what the 12/29 hand pass took an hour
# to pull. Section 0 flags each case (a pattern takes its markets' cases with
# it), so each gets a finding: the investigation and a proposed fix, or one line
# on why it is the ordinary cost (skill step 4). MEASURED; read-only.
# IMM_REVIEW_LOSS_CASES=0 turns it off.

LOSS_CASE_USD = 25.0          # a market's fills of the day marked this far against us to date: a case
LOSS_RT_USD = 10.0            # a market's round trips closed in the day netting this or worse: a case
LOSS_RT_HOURS = 24.0          # a round trip opens and closes inside this
LOSS_PATTERN_DAYS = 7         # the day and the 6 before it
LOSS_PATTERN_MIN = 3          # cases in this many markets, or on this many days, of the window ...
LOSS_PATTERN_USD = 50.0       # ... whose markets' fills over the window come to this or worse: a pattern
LOSS_DRIP_DAYS = 5            # a series' fills marked under zero on this many days of the window ...
LOSS_DRIP_USD = 75.0          # ... and this far under in sum: a pattern of its own
LOSS_FLAGS_MAX = 6            # the day's largest lone cases flagged one by one; the rest are listed
LOSS_TRACE_MAX = 8            # cases whose order path and log lines the section reads
LOSS_TRACE_HOURS = 24.0       # how far before a case's first fill its trace starts
LOSS_TRACE_STEP = 1800.0      # one line of the trace
LOSS_LOG_LINES = 14           # the bot log's guard lines kept for one market
LOSS_LOG_WORDS = (b"join wait", b"add clamp", b"own-level cap", b"off-usual", b"lone-ref", b"close clamp",
                  b"bid ceiling", b"nominee floor", b"sweep", b"tape trigger", b"bait", b"pick-off", b"unwind")


def loss_fill_rows(t0: float, t1: float) -> List[dict]:
    """The bot's fill rows in [t0, t1), once each (Kalshi's fill id), in the
    sink's own order: the position chain a round trip is read from."""
    out, seen = [], set()
    d = datetime.fromtimestamp(t0, timezone.utc).date()
    end = datetime.fromtimestamp(t1 - 1, timezone.utc).date()
    while d <= end:
        for r in _iter_jsonl(os.path.join(STATUS_DIR, f"fills_{d.isoformat()}.jsonl")):
            ts, t = _f(r.get("ts")), r.get("ticker")
            if not t or not (t0 <= ts < t1):
                continue
            fid = r.get("fill_id") or f"{t}:{ts}:{r.get('count')}"
            if fid in seen:
                continue
            seen.add(fid)
            out.append(r)
        d += timedelta(days=1)
    return out


def _loss_num(v) -> Optional[float]:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _loss_side(r: dict) -> str:
    side = r.get("our_book_side")
    if side not in ("bid", "ask"):
        sa = (r.get("side"), r.get("action"))
        side = "bid" if sa in (("yes", "buy"), ("no", "sell")) else "ask"
    return side


def loss_round_trips(rows: List[dict], t0: float, hours: float = LOSS_RT_HOURS) -> Dict[str, List[dict]]:
    """{ticker: [leg]}: each closing fill matched, newest lot first, against the
    lots that opened its position at or after t0 and no more than `hours` before
    it, at our own fill prices (pvd_waves.roundtrip_legs, the wave watch's own
    reading: a lot held from before the window is an unwind, not a round trip)."""
    import pvd_waves
    out = {}
    for t, legs in pvd_waves.roundtrip_legs(rows, t0).items():
        keep = [g for g in legs if g["closed"] - g["opened"] <= hours * 3600.0]
        if keep:
            out[t] = keep
    return out


def loss_traces(wanted: Dict[str, Tuple[float, float]]) -> Dict[str, dict]:
    """{ticker: {"path": [...], "log": [...]}} for each ticker in `wanted`
    ({ticker: (first fill ts, last fill ts)}). The path is our own best order
    price (pads out) and the outside book the bot saw, one line a
    LOSS_TRACE_STEP from LOSS_TRACE_HOURS before the first fill to an hour
    after the last, from the orders sink's place rows (a byte search first: the
    sink runs hundreds of MB a day). The log lines are the bot's own guard
    lines naming the market over the same hours: LOSS_LOG_LINES of them, the
    newest before the first fill and then the first after it."""
    out: Dict[str, dict] = {t: {"path": [], "log": []} for t in wanted}
    if not wanted:
        return out
    span = {t: (a - LOSS_TRACE_HOURS * 3600.0, b + 3600.0) for t, (a, b) in wanted.items()}
    lo, hi = min(a for a, _ in span.values()), max(b for _, b in span.values())
    want_b = {t.encode(): t for t in wanted}
    cells: Dict[str, Dict[int, dict]] = {t: {} for t in wanted}
    d, end = datetime.fromtimestamp(lo, timezone.utc).date(), datetime.fromtimestamp(hi, timezone.utc).date()
    while d <= end:
        try:
            fh = imm_logfiles.open_bin(imm_logfiles.resolve(os.path.join(STATUS_DIR, f"orders_{d.isoformat()}.jsonl")))
        except OSError:
            d += timedelta(days=1)
            continue
        with fh:
            for line in fh:
                if b'"kind": "place"' not in line:
                    continue
                m = _SNAP_TICKER.search(line)
                if not m or m.group(1) not in want_b:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("is_pad") or r.get("quote_is_pad"):
                    continue
                t, ts = want_b[m.group(1)], _ts_of(r.get("ts"))
                if ts is None or not (span[t][0] <= ts < span[t][1]):
                    continue
                px = r.get("yes_price_exact")
                px = _f(r.get("price_cents")) if px is None else _f(px)
                c = cells[t].setdefault(int(ts // LOSS_TRACE_STEP), {"bid": None, "ask": None, "xb": None, "xa": None})
                if r.get("book_side") == "bid":
                    c["bid"] = px if c["bid"] is None else max(c["bid"], px)
                elif r.get("book_side") == "ask":
                    c["ask"] = px if c["ask"] is None else min(c["ask"], px)
                if r.get("ext_bid") is not None:
                    c["xb"] = _f(r.get("ext_bid"))
                if r.get("ext_ask") is not None:
                    c["xa"] = _f(r.get("ext_ask"))
        d += timedelta(days=1)
    for t, by in cells.items():
        prev = None
        for k in sorted(by):
            c = by[k]
            cur = (c["bid"], c["ask"], c["xb"], c["xa"])
            if cur != prev:                     # a line only where something moved
                out[t]["path"].append({"ts": k * LOSS_TRACE_STEP, "bid": c["bid"], "ask": c["ask"],
                                       "ext_bid": c["xb"], "ext_ask": c["xa"]})
            prev = cur
    days = set()
    x = lo
    while x < hi + 86400:
        days.add(datetime.fromtimestamp(x, ET).date())
        x += 86400
    seen_files = set()
    for dd in sorted(days):
        for p in _bot_log_files(dd):
            if p in seen_files:
                continue
            seen_files.add(p)
            try:
                fh = imm_logfiles.open_bin(imm_logfiles.resolve(p))
            except OSError:
                continue
            with fh:
                for line in fh:
                    if b"KX" not in line or not any(w in line for w in LOSS_LOG_WORDS):
                        continue
                    for tb, t in want_b.items():
                        if tb in line:
                            s = line.decode("utf-8", "replace").strip()
                            ts = _ts_of(s[:20].replace(" ", "T")) if len(s) > 20 else None
                            if ts is None or span[t][0] <= ts < span[t][1]:
                                out[t]["log"].append((ts, _EMAIL.sub("<account>", s)[:260]))
                            break
    for t in out:           # what led to the first fill matters most: the newest lines before it, then the first after
        before = [s for ts, s in out[t]["log"] if ts is None or ts <= wanted[t][0]]
        after = [s for ts, s in out[t]["log"] if ts is not None and ts > wanted[t][0]]
        nb = LOSS_LOG_LINES - min(len(after), LOSS_LOG_LINES // 3)
        out[t]["log"] = before[-nb:] + after[:LOSS_LOG_LINES - len(before[-nb:])]
    return out


def sec_loss_cases(day: date, now: Optional[float] = None) -> dict:
    """Section 3d (Jack 2026-12-29): the day's loss cases, market by market, on
    trading alone, and the series where they repeat (the header comment above
    has the rules). $ to date = the settlement; else, for a market still held,
    the outside book's middle (the bot's halt mark: our own orders out); else
    the market record. A round trip is at our own fill prices. MEASURED;
    read-only."""
    import imm_quoted_windows as qw
    now = time.time() if now is None else float(now)
    lo = day - timedelta(days=LOSS_PATTERN_DAYS - 1)
    t0, t1 = et_bounds(lo)[0], et_bounds(day)[1]
    d0 = et_bounds(day)[0]
    rows = loss_fill_rows(t0 - LOSS_RT_HOURS * 3600.0, t1)       # a trip closed on the first day opened before it
    out: dict = {"day": day.isoformat(), "days": LOSS_PATTERN_DAYS, "from": lo.isoformat(),
                 "bars": {"case": LOSS_CASE_USD, "rt": LOSS_RT_USD, "rt_hours": LOSS_RT_HOURS,
                          "pattern_min": LOSS_PATTERN_MIN, "pattern_usd": LOSS_PATTERN_USD,
                          "drip_days": LOSS_DRIP_DAYS, "drip_usd": LOSS_DRIP_USD},
                 "fills": sum(1 for r in rows if _f(r.get("ts")) >= t0), "cases": [], "earlier": [],
                 "patterns": [], "traces": {}, "unvalued": 0}
    if not out["fills"]:
        return out
    tickers = {r["ticker"] for r in rows}
    snap, _at = qw.latest_snapshot(STATUS_DIR, now)
    last = {t: v for t, v in ((t, _loss_num(r.get("last_cents"))) for t, r in snap.items()) if v is not None}
    held = {t: v for t, v in ((t, _loss_num(r.get("mark_cents")) if _loss_num(r.get("last_cents")) is None
                                 else _loss_num(r.get("last_cents"))) for t, r in snap.items()) if v is not None}
    vals = qw.now_values(tickers, qw.load_settlements(STATUS_DIR, t0, max(t1, now)), held, _markets_meta())
    # A market we still hold is valued at the OUTSIDE book (the bot's halt mark: other people's
    # two-sided middle, our own orders out), not at the last trade. In a thin market the last
    # trade is our own fill, so at the last trade a bought block shows no loss at all until
    # someone else trades: KXDPRESPRIMARY-28KY-JPRI, 12/28, a block bought at 4.2c, last trade
    # 4.2c and outside middle 2.5c the morning after.
    for t in tickers:
        ob = _loss_num((snap.get(t) or {}).get("halt_mark_cents"))
        if ob is not None and (vals.get(t) or (None, ""))[1] != "settled":
            vals[t] = (ob, "outside book")
    et_day = lambda ts: datetime.fromtimestamp(ts, ET).date().isoformat()     # noqa: E731
    md: Dict[Tuple[str, str], dict] = {}             # (ticker, ET day) -> that market-day
    for r in rows:
        ts = _f(r.get("ts"))
        if ts < t0:
            continue
        t, side, px, n = r["ticker"], _loss_side(r), _f(r.get("yes_price_cents")), _f(r.get("count"))
        m = md.setdefault((t, et_day(ts)), {"mark": 0.0, "valued": True, "bought": 0.0, "sold": 0.0, "fills": [],
                                             "rt": 0.0, "legs": []})
        v = vals.get(t)
        if v is None:
            m["valued"] = False
            out["unvalued"] += 1
        else:
            m["mark"] += (1.0 if side == "bid" else -1.0) * (v[0] - px) * n / 100.0
        m["bought" if side == "bid" else "sold"] += n
        m["fills"].append({"ts": ts, "side": side, "px": px, "n": n, "taker": bool(r.get("is_taker")),
                           "pad": bool(r.get("is_pad")), "age_s": _loss_num(r.get("order_age_secs")),
                           "pos_before": _loss_num(r.get("pos_before")), "pos_after": _loss_num(r.get("pos_after")),
                           "ext_bid": _loss_num(r.get("ext_bid")), "ext_ask": _loss_num(r.get("ext_ask"))})
    for t, legs in loss_round_trips(rows, t0 - LOSS_RT_HOURS * 3600.0).items():
        for g in legs:
            if g["closed"] < t0:
                continue
            m = md.setdefault((t, et_day(g["closed"])), {"mark": 0.0, "valued": True, "bought": 0.0, "sold": 0.0,
                                                         "fills": [], "rt": 0.0, "legs": []})
            m["rt"] += g["usd"]
            m["legs"].append(g)
    cases_by_series: Dict[str, List[dict]] = defaultdict(list)
    ser_day: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))     # series -> ET day -> $ to date
    mk_usd: Dict[str, float] = defaultdict(float)                # a market's fills over the window, $ to date
    for (t, iso), m in md.items():
        s = series_of(t)
        # a market with no value to date (flat again, no record) counts by its round trips alone
        got = m["mark"] if t in vals else m["rt"]
        ser_day[s][iso] += got
        mk_usd[t] += got
        kind = "round trip" if m["rt"] <= -LOSS_RT_USD else ("marked" if m["mark"] <= -LOSS_CASE_USD else None)
        if not kind:
            continue
        v = vals.get(t)
        fl = sorted(m["fills"], key=lambda f: f["ts"])
        cases_by_series[s].append({
            "ticker": t, "series": s, "event": event_of(t), "family": family_of(s)[0], "day": iso, "kind": kind,
            "usd": round(m["rt"] if kind == "round trip" else m["mark"], 2), "mark_usd": round(m["mark"], 2),
            "rt_usd": round(m["rt"], 2), "valued": m["valued"], "bought": round(m["bought"], 1),
            "sold": round(m["sold"], 1), "n_fills": len(fl),
            "value": None if v is None else round(v[0], 2), "value_src": None if v is None else v[1],
            "last": last.get(t),
            "first_ts": fl[0]["ts"] if fl else min(g["opened"] for g in m["legs"]),
            "last_ts": fl[-1]["ts"] if fl else max(g["closed"] for g in m["legs"]),
            "fills": sorted(fl, key=lambda f: -f["n"])[:10],
            "legs": sorted(m["legs"], key=lambda g: g["usd"])[:5], "pattern": None})
    today = day.isoformat()
    for s, cs in sorted(cases_by_series.items()):
        days_, mkts = {c["day"] for c in cs}, {c["ticker"] for c in cs}
        usd_ = round(sum(mk_usd[t] for t in mkts), 2)
        if (any(c["day"] == today for c in cs) and usd_ <= -LOSS_PATTERN_USD
                and (len(mkts) >= LOSS_PATTERN_MIN or len(days_) >= LOSS_PATTERN_MIN)):
            for c in cs:
                c["pattern"] = s
            out["patterns"].append({
                "series": s, "family": family_of(s)[0], "kind": "cases", "markets": len(mkts), "days": len(days_),
                "usd": usd_, "day_cases": sum(1 for c in cs if c["day"] == today),
                "round_trips": sum(1 for c in cs if c["kind"] == "round trip"),
                "by_day": [[d_, round(sum(c["usd"] for c in cs if c["day"] == d_), 2)] for d_ in sorted(days_)],
                "cases": [{"ticker": c["ticker"], "day": c["day"], "kind": c["kind"], "usd": c["usd"]}
                          for c in sorted(cs, key=lambda c: c["usd"])[:12]]})
    have = {p["series"] for p in out["patterns"]}
    for s, by in sorted(ser_day.items()):
        neg = sorted(d_ for d_, x in by.items() if x < 0)
        tot = round(sum(by.values()), 2)
        if s in have or len(neg) < LOSS_DRIP_DAYS or today not in neg or tot > -LOSS_DRIP_USD:
            continue
        out["patterns"].append({"series": s, "family": family_of(s)[0], "kind": "drip", "markets":
                                len({t for (t, _), _m in md.items() if series_of(t) == s}), "days": len(neg),
                                "usd": tot, "day_cases": sum(1 for c in cases_by_series.get(s, []) if c["day"] == today),
                                "round_trips": 0, "by_day": [[d_, round(x, 2)] for d_, x in sorted(by.items())],
                                "cases": []})
    out["patterns"].sort(key=lambda p: p["usd"])
    every = [c for cs in cases_by_series.values() for c in cs]
    out["cases"] = sorted((c for c in every if c["day"] == today), key=lambda c: c["usd"])
    out["earlier"] = [{"ticker": c["ticker"], "series": c["series"], "day": c["day"], "kind": c["kind"],
                       "usd": c["usd"], "pattern": c["pattern"]}
                      for c in sorted((c for c in every if c["day"] != today), key=lambda c: c["usd"])[:40]]
    # the traces: the day's largest lone cases, and each pattern's two largest of the day
    want: Dict[str, Tuple[float, float]] = {}
    per_pat: Counter = Counter()
    for c in out["cases"]:
        if len(want) >= LOSS_TRACE_MAX:
            break
        if c["pattern"]:
            if per_pat[c["pattern"]] >= 2:
                continue
            per_pat[c["pattern"]] += 1
        first = min([c["first_ts"]] + [g["opened"] for g in c["legs"]])
        want[c["ticker"]] = (first, c["last_ts"])
    try:
        out["traces"] = loss_traces(want)
    except Exception as e:      # noqa: BLE001 -- the cases stand without their traces
        out["traces_error"] = f"{type(e).__name__}: {e}"
    return out


def loss_case_flags(day: date, ev: dict) -> List[dict]:
    """Section 0's rules on section 3d: every loss pattern, and the day's
    LOSS_FLAGS_MAX largest cases outside one, each under its own fingerprint.
    A pattern's fingerprint is its series alone, so the same pattern on a later
    day is the same ledger item while that item is open."""
    lc = ev.get("loss_cases") or {}
    if not lc or lc.get("error"):
        return []
    out = []
    for p in lc.get("patterns") or []:
        if p.get("kind") == "drip":
            title = (f"Loss pattern: {p['series']} ({p.get('family')}) fills marked under zero on {p['days']} of the "
                     f"last {lc.get('days')} days, {usd(p['usd'])} to date")
        else:
            title = (f"Loss pattern: {p['series']} ({p.get('family')}) loss cases in {p['markets']} markets on "
                     f"{p['days']} of the last {lc.get('days')} days, {usd(p['usd'])} to date"
                     + (f", {p['round_trips']} of them round trips" if p.get("round_trips") else ""))
        out.append(_flag(f"loss-pattern:{_slug(p['series'])}", "loss", "P1" if p["usd"] <= -200 else "P2", title,
                         "Investigate it as step 4 says (the tape, our own order path, the guard that should have "
                         "held, the cost, the alternatives replayed) and propose the fix, or say in one line why it "
                         "is the ordinary cost of the market. Section 3d has the cases, the fills and the traces.",
                         [f"{c['day']} {c['ticker']}: {c['kind']} {usd(c['usd'])}" for c in p.get("cases") or []]
                         or [f"{d_}: {usd(x)}" for d_, x in p.get("by_day") or []]))
    lone = [c for c in lc.get("cases") or [] if not c.get("pattern")]
    for c in lone[:LOSS_FLAGS_MAX]:
        what = (f"round trips netted {usd(c['usd'])}" if c["kind"] == "round trip"
                else f"the day's fills are marked {usd(c['usd'])} to date")
        out.append(_flag(f"loss:{_slug(c['ticker'])}:{c['day']}", "loss", "P1" if c["usd"] <= -200 else "P2",
                         f"Loss case: {c['ticker']} ({c.get('family')}) {what}",
                         "Investigate it as step 4 says and propose the fix, or say in one line why it is the "
                         "ordinary cost of the market. Section 3d has its fills and its trace.",
                         [f"bought {_fmt(c['bought'], 0)}, sold {_fmt(c['sold'], 0)} in {c['n_fills']} fills; "
                          f"value now {c['value']}c ({c['value_src']})"]))
    return out


def _ev_loss_cases(ev: dict, a) -> None:
    lc = ev.get("loss_cases")
    a("\n## 3d. Loss cases to investigate (trading alone, market by market) [MEASURED]")
    if not lc:
        a("- not collected (IMM_REVIEW_LOSS_CASES=0 turns it off)")
        return
    if lc.get("error"):
        a(f"- ERROR: {lc['error']}")
        return
    b = lc.get("bars") or {}
    a(f"A case = a market whose fills of the day are marked {usd(-_f(b.get('case')))} or worse to date (a market "
      f"still held at the outside book's middle, our own orders out, NOT at the last trade: in a thin market the "
      f"last trade is our own fill, and the scorecard's P&L does not show the loss yet), or whose "
      f"round trips closed in the day (opened and closed inside {_fmt(_f(b.get('rt_hours')), 0)} h, at our own fill "
      f"prices) net {usd(-_f(b.get('rt')))} or worse. A pattern = a series with cases in "
      f"{b.get('pattern_min')}+ markets or on {b.get('pattern_min')}+ days of the {lc.get('days')} ET days "
      f"{lc.get('from')} to {lc.get('day')}, one on the day, whose markets' fills come to "
      f"{usd(-_f(b.get('pattern_usd')))} or worse; or a series marked under zero on {b.get('drip_days')}+ of those "
      f"days and {usd(-_f(b.get('drip_usd')))} in sum. Rewards are NOT netted here: a series that pays for its "
      f"losses is still read. Every pattern, and the day's largest cases outside one, is a section 0 flag.")
    if not lc.get("fills"):
        a("- no fills in the window")
        return
    cases, pats = lc.get("cases") or [], lc.get("patterns") or []
    if not cases and not pats:
        a(f"- none: no market of the day at either bar, and no pattern ({lc.get('fills')} fills read)")
    for p in pats:
        if p.get("kind") == "drip":
            a(f"- **PATTERN {p['series']}** ({p.get('family')}): marked under zero on {p['days']} of "
              f"{lc.get('days')} days, {usd(p['usd'])} to date over {p['markets']} markets. By day: "
              + ", ".join(f"{d_[5:]} {usd(x)}" for d_, x in p.get("by_day") or []))
        else:
            a(f"- **PATTERN {p['series']}** ({p.get('family')}): cases in {p['markets']} markets on {p['days']} "
              f"days, {usd(p['usd'])} to date on those markets' fills, {p.get('round_trips')} round trips, "
              f"{p.get('day_cases')} on the day. By day: "
              + ", ".join(f"{d_[5:]} {usd(x)}" for d_, x in p.get("by_day") or []))
            for c in p.get("cases") or []:
                a(f"  - {c['day'][5:]} {c['ticker']}: {c['kind']} {usd(c['usd'])}")
    tr = lc.get("traces") or {}
    for c in cases:
        a(f"- **{c['ticker']}** ({c.get('family')}{', pattern ' + c['pattern'] if c.get('pattern') else ''}): "
          f"{c['kind']} {usd(c['usd'])} -- the day's fills {usd(c['mark_usd'])} to date"
          + ("" if c.get("valued") else " (some unvalued)")
          + f", round trips {usd(c['rt_usd'])}; bought {_fmt(c['bought'], 0)}, sold {_fmt(c['sold'], 0)} in "
          f"{c['n_fills']} fills; value now {c['value']}c ({c['value_src']}"
          + (f"; last trade {c['last']}c" if c.get("last") is not None and c.get("value_src") == "outside book"
             else "") + ")")
        for g in c.get("legs") or []:
            a(f"  - round trip ({g['dir']}): {_fmt(g['contracts'], 0)} opened {et_str(g['opened'])} at "
              f"{g['open_c']}c, closed {et_str(g['closed'])} at {g['close_c']}c: {usd(g['usd'])}")
        for f in sorted(c.get("fills") or [], key=lambda f: f["ts"]):
            age = "" if f.get("age_s") is None else f", order {_fmt(_f(f['age_s']) / 60.0, 0)} min old"
            pos = ("" if f.get("pos_before") is None else
                   f", position {_fmt(_f(f['pos_before']), 0)} -> {_fmt(_f(f.get('pos_after')), 0)}")
            book = ("" if f.get("ext_bid") is None and f.get("ext_ask") is None else
                    f", outside book {f.get('ext_bid')} / {f.get('ext_ask')}")
            a(f"  - fill {et_str(f['ts'])} ET: our {f['side']} {f['px']}c x {_fmt(f['n'], 0)}"
              + (" (taker)" if f.get("taker") else "") + (" (pad)" if f.get("pad") else "") + age + pos + book)
        t = tr.get(c["ticker"])
        if t and t.get("path"):
            a(f"  - our best order price | the outside book, where either moved (orders sink, pads out), from "
              f"{_fmt(LOSS_TRACE_HOURS, 0)} h before the first fill:")
            a("    " + "; ".join(
                f"{et_str(x['ts'], '%d %H:%M')} bid {x['bid']} ask {x['ask']} | {x['ext_bid']} / {x['ext_ask']}"
                for x in t["path"][-60:]))
        if t and t.get("log"):
            a("  - the bot log's guard lines on it:")
            for s in t["log"]:
                a(f"    - `{s}`")
    if lc.get("traces_error"):
        a(f"- the traces failed to read: {lc['traces_error']} (a finding of kind review)")
    er = lc.get("earlier") or []
    if er:
        a(f"- Earlier in the window ({len(er)} shown, largest first): "
          + "; ".join(f"{c['day'][5:]} {c['ticker']} {c['kind']} {usd(c['usd'])}" for c in er[:20]))
    if lc.get("unvalued"):
        a(f"- {lc['unvalued']} fills had no value to date (no settlement, mark or market record): left out of the "
          f"marks, counted in the round trips.")


# ---------------------------------------------------------------------------
# 3b. Fills before the decision (review R-261207-10, Jack 2026-12-08)
# ---------------------------------------------------------------------------
# Section 3 reads adverse selection by family over 30 days and section 2 by day;
# neither reads a market's own clock, so a pick-off in the hours before a market
# decides took a hand pass over the fills sink (12/07: the AI request ladders the
# evening before their measured day, and the KXTRUMPVH run).

EVE_HOURS = 24.0              # a fill this close to its market's clock is an eve fill
EVE_DAYS = 8                  # the day and the 7 before it
EVE_FLAG_C = -5.0             # a family's eve fills marked this far against us (c a contract) ...
EVE_FLAG_CTS = 50.0           # ... on at least this many contracts: flagged (the day's or the window's)
EVE_BUCKETS = ((0.0, 2.0), (2.0, 6.0), (6.0, 12.0), (12.0, 24.0))     # hours to the clock
_SNAP_TICKER = re.compile(rb'"ticker": "([^"]+)"')
_SNAP_CUTOFF = re.compile(rb'"cutoff": "([^"]+)"')


def snapshot_cutoffs(tickers: Iterable[str], days: Iterable[date]) -> Dict[str, float]:
    """{ticker: cutoff ts}: the newest cutoff the bot's selection snapshot recorded
    for each of `tickers` on the UTC days of the ET `days` (a byte search, then two
    regexes on the matching lines, no full parse: ~0.4 s for a 128 MB day). A null
    cutoff is no clock."""
    want = {t.encode() for t in tickers}
    out: Dict[str, float] = {}
    if not want:
        return out
    for u in sorted({u for d in days for u in utc_dates(d)}):
        try:
            fh = imm_logfiles.open_bin(imm_logfiles.resolve(os.path.join(STATUS_DIR, f"selection_snapshot_{u}.jsonl")))
        except OSError:
            continue
        with fh:
            for line in fh:
                if b'"cutoff": "' not in line:
                    continue
                m = _SNAP_TICKER.search(line)
                if not m or m.group(1) not in want:
                    continue
                c = _SNAP_CUTOFF.search(line)
                ts = _ts_of(c.group(1).decode("ascii", "replace")) if c else None
                if ts is not None:
                    out[m.group(1).decode("ascii", "replace")] = ts
    return out


def measured_day_clock(ticker: str) -> Optional[float]:
    """The Vercel families' own clock where the snapshot records none: 00:00Z of
    the UTC day the event measures (vercel_fair.measured_day; the bot cuts each
    market IMM_VERCEL_CUTOFF_BEFORE_D_MIN before it). None for any other series."""
    try:
        import vercel_fair
        d = vercel_fair.measured_day(event_of(ticker))
    except Exception:
        return None
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() if d else None


def sec_eve_fills(day: date, now: Optional[float] = None) -> dict:
    """Section 3b (R-261207-10): every fill of the day and the EVE_DAYS - 1 days
    before it, timed against its own market's clock -- the cutoff the bot's
    selection snapshot records, else (the Vercel families) 00:00Z of the measured
    day -- and the maker fills inside EVE_HOURS of it ("eve fills"), by family:
    contracts, $ to date (the settlement, else the bot's held mark, else the
    market record: the dashboard's to-date mark), the 5-min and 4-h mark-outs
    (the dashboard's per-fill marks), the hours to the clock and the ET hours.
    A family whose eve fills, the day's or the window's, mark at EVE_FLAG_C
    a contract or worse on EVE_FLAG_CTS+ valued contracts is flagged. Taker
    and pad fills, fills after their clock and fills with none are counted
    apart. MEASURED; read-only (IMM_REVIEW_EVEFILLS=0 turns it off)."""
    import imm_quoted_windows as qw
    now = time.time() if now is None else float(now)
    lo = day - timedelta(days=EVE_DAYS - 1)
    t0, t1 = et_bounds(lo)[0], et_bounds(day)[1]
    d0, d1 = et_bounds(day)
    fills = qw.load_fills(STATUS_DIR, t0, t1)
    out: dict = {"days": EVE_DAYS, "from": lo.isoformat(), "to": day.isoformat(), "hours": EVE_HOURS,
                 "flag_c": EVE_FLAG_C, "flag_cts": EVE_FLAG_CTS, "buckets": [list(b) for b in EVE_BUCKETS],
                 "fills": len(fills), "families": [], "flagged": [], "total": {}, "apart": {}, "clocks": {}}
    if not fills:
        return out
    tickers = {f["t"] for f in fills}
    clock = snapshot_cutoffs(tickers, [lo - timedelta(days=1)] + [lo + timedelta(days=i) for i in range(EVE_DAYS)])
    src = Counter({"snapshot": len(clock)})
    for t in tickers - set(clock):
        c = measured_day_clock(t)
        if c is not None:
            clock[t] = c
            src["measured day"] += 1
    held, _at = qw.latest_held_marks(STATUS_DIR, now)
    vals = qw.now_values(tickers, qw.load_settlements(STATUS_DIR, t0, max(t1, now)), held, _markets_meta())
    mkh = _load_json(os.path.join(CACHE_DIR, "markouts_h.json"), {}) or {}

    def acc() -> dict:
        return {"fills": 0, "cts": 0.0, "usd": 0.0, "val_cts": 0.0, "m5": 0.0, "m5_cts": 0.0, "m4": 0.0,
                "m4_cts": 0.0, "day_fills": 0, "day_cts": 0.0, "day_usd": 0.0, "day_val_cts": 0.0,
                "h": [0.0] * len(EVE_BUCKETS), "et": Counter(), "ev": {}}

    fams: Dict[str, dict] = {}
    tot = acc()
    apart = {k: {"fills": 0, "cts": 0.0, "fam": Counter()} for k in ("taker_pad", "after", "no_clock")}
    outside = 0
    for f in fills:
        fam = family_of(f["s"])[0]
        c = clock.get(f["t"])
        if c is None:
            ap = apart["no_clock"]
        else:
            h = (c - f["ts"]) / 3600.0
            if h >= EVE_HOURS:
                outside += 1
                continue
            ap = apart["after"] if h < 0 else (apart["taker_pad"] if f["taker"] or f["pad"] else None)
        if ap is not None:
            ap["fills"] += 1
            ap["cts"] += f["n"]
            ap["fam"][fam] += f["n"]
            continue
        d = 1.0 if f["side"] == "bid" else -1.0
        v = vals.get(f["t"])
        usd_ = d * (v[0] - f["px"]) * f["n"] / 100.0 if v is not None else None
        today = d0 <= f["ts"] < d1
        mk = mkh.get(f["id"]) or {}
        for x in (tot, fams.setdefault(fam, acc())):
            x["fills"] += 1
            x["cts"] += f["n"]
            if usd_ is not None:
                x["usd"] += usd_
                x["val_cts"] += f["n"]
            for hk in ("m5", "m4"):
                if mk.get(hk):
                    x[hk] += d * (_f(mk[hk][0]) - f["px"]) * f["n"] / 100.0
                    x[hk + "_cts"] += f["n"]
            if today:
                x["day_fills"] += 1
                x["day_cts"] += f["n"]
                if usd_ is not None:
                    x["day_usd"] += usd_
                    x["day_val_cts"] += f["n"]
            x["h"][next(i for i, (a, b) in enumerate(EVE_BUCKETS) if a <= h < b or i == len(EVE_BUCKETS) - 1)] += f["n"]
            x["et"][datetime.fromtimestamp(f["ts"], ET).hour] += f["n"]
            e = x["ev"].setdefault(f["ev"], {"event": f["ev"], "cts": 0.0, "usd": 0.0, "val_cts": 0.0,
                                             "h_min": h, "h_max": h, "day": None})
            e["cts"] += f["n"]
            if usd_ is not None:
                e["usd"] += usd_
                e["val_cts"] += f["n"]
            e["h_min"], e["h_max"] = min(e["h_min"], h), max(e["h_max"], h)
            e["day"] = datetime.fromtimestamp(f["ts"], ET).date().isoformat()

    def row(name: str, x: dict) -> dict:
        r = {"family": name, "fills": x["fills"], "cts": round(x["cts"], 1), "usd": round(x["usd"], 2),
             "val_cts": round(x["val_cts"], 1), "c": cpc(x["usd"], x["val_cts"]),
             "m5_c": cpc(x["m5"], x["m5_cts"]), "m4_c": cpc(x["m4"], x["m4_cts"]),
             "day_fills": x["day_fills"], "day_cts": round(x["day_cts"], 1), "day_usd": round(x["day_usd"], 2),
             "day_c": cpc(x["day_usd"], x["day_val_cts"]), "hours": [round(v, 1) for v in x["h"]],
             "et_hours": [[hr, round(n, 1)] for hr, n in x["et"].most_common(3)]}
        flag = [w for w, (c_, n_) in (("day", (r["day_c"], x["day_val_cts"])), ("window", (r["c"], x["val_cts"])))
                if c_ is not None and c_ <= EVE_FLAG_C and n_ >= EVE_FLAG_CTS]
        r["flag"] = "+".join(flag) or None
        r["events"] = [dict(e, usd=round(e["usd"], 2), cts=round(e["cts"], 1), c=cpc(e["usd"], e["val_cts"]),
                            h_min=round(e["h_min"], 1), h_max=round(e["h_max"], 1))
                       for e in sorted(x["ev"].values(), key=lambda e: e["usd"])[:3]]
        return r

    rows = sorted((row(k, x) for k, x in fams.items()), key=lambda r: (r["flag"] is None, r["usd"]))
    out.update(families=rows[:15], families_n=len(rows), flagged=[r["family"] for r in rows if r["flag"]],
               total=row("all", tot), outside=outside, clocks=dict(src), tickers=len(tickers),
               apart={k: {"fills": v["fills"], "cts": round(v["cts"], 1),
                          "top": [[f_, round(n, 1)] for f_, n in v["fam"].most_common(3)]}
                      for k, v in apart.items()})
    return out


def sec_monitors(day: date) -> dict:
    iso = day.isoformat()
    out = []
    for label, fname, keys in MONITORS:
        blob = _load_json(os.path.join(STATUS_DIR, fname))
        if not isinstance(blob, dict):
            out.append({"monitor": label, "status": "missing"})
            continue
        days = blob.get("days") if isinstance(blob.get("days"), dict) else blob
        ks = sorted(k for k in days if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(k)) and k <= iso)
        if not ks:
            out.append({"monitor": label, "status": "no day <= " + iso})
            continue
        k = ks[-1]
        rec = days[k] if isinstance(days[k], dict) else {}
        flat = {}
        for kk, vv in rec.items():
            if (not keys or kk in keys) and isinstance(vv, (int, float, str)) and not isinstance(vv, bool):
                flat[kk] = round(vv, 2) if isinstance(vv, float) else vv
        if not keys and isinstance(rec.get("m"), dict):  # risk controls: the metrics row
            flat = {kk: (round(vv, 3) if isinstance(vv, float) else vv)
                    for kk, vv in list(rec["m"].items())[:14]}
        out.append({"monitor": label, "day": k, "lag_days": (day - date.fromisoformat(k)).days,
                    "fields": flat})
    return {"monitors": out}


# ---------------------------------------------------------------------------
# 4. Counterfactual: paying markets we did not quote
# ---------------------------------------------------------------------------

def reason_class(reason: str) -> str:
    first = (reason or "").split(",")[0].strip().lower()
    for cls, keys in REASON_CLASSES:
        if any(k in first for k in keys):
            return cls
    return "other"


def family_tax_fn(pri: Optional[dict] = None) -> Callable[[str], Tuple[str, Optional[float]]]:
    """series -> (family, tax): the share of its rewards the series' family gave back
    in trading over 30 days (moat/priors.json, shrunk toward the book; the book's own
    for a family with no prior), clamped to [-0.5, 1.5]. The counterfactual nets a
    missed market by it, and the ideas scan a day block (R-261202-05)."""
    if pri is None:
        pri = _load_json(os.path.join(MOAT_DIR, "priors.json"), {}) or {}
    book_tax = (pri.get("book") or {}).get("tax")
    fams = pri.get("families") or {}

    def fn(series: str) -> Tuple[str, Optional[float]]:
        fam = family_of(series)[0]
        t = ((fams.get(fam) or {}).get("prior") or {}).get("tax")
        t = book_tax if t is None else t
        return fam, (None if t is None else min(max(float(t), -0.5), 1.5))
    return fn


def realisation_factor() -> Tuple[float, str]:
    cal = _load_json(os.path.join(REVIEW_DIR, "counterfactual_calibration.json"), {}) or {}
    if _f(cal.get("n")) >= 15 and _f(cal.get("factor")) > 0:
        return float(cal["factor"]), f"measured on {int(cal['n'])} of our own predictions"
    return DEFAULT_REALISATION, "default 0.72 (admission realised 0.71-0.74x of a single reading)"


UNMEASURED_CLASSES = (
    ("blocked on purpose", "nothing (Jack's blocks)"),
    ("not enrolled: estimated", "imm_unquoted (the not-enrolled scan), per series"),
    ("not enrolled: unscored", "nothing"),
    ("allowed: estimated by the bot", "the bot's selection snapshot, every hourly refresh"),
    ("allowed: not in the bot's snapshot", "nothing"),
)
_UNMEASURED_OPEN = ("blocked on purpose", "not enrolled: unscored", "allowed: not in the bot's snapshot")


def unmeasured_class(r: dict, unq_series: Dict[str, dict], bot_events: Dict[str, dict]) -> str:
    cls = reason_class(r.get("reason") or "")
    if cls == "deliberate":
        return "blocked on purpose"
    if cls == "not enrolled":
        u = unq_series.get(r.get("series") or series_of(r.get("event") or ""))
        return "not enrolled: estimated" if u and _f(u.get("scored")) > 0 else "not enrolled: unscored"
    return ("allowed: estimated by the bot" if r.get("event") in bot_events
            else "allowed: not in the bot's snapshot")


def unmeasured_pool(rows: List[dict], urows: List[dict], latest: Dict[str, tuple],
                    gap_scan_unest) -> dict:
    """THE BLIND SPOT, MEASURED (review R-261124-21, Jack 2026-11-25: "Yes, all
    four"). The gap scan reads ~210 books an hour, so its "unestimated pool"
    (api_gaps ctx unest_pool) counts every event it did not read, though most of
    them are estimated elsewhere: the not-enrolled scan (api_unquoted) scores each
    series outside the allowlist, and the bot estimates every allowed candidate
    on each hourly refresh (selection snapshot). Only what none of the three
    reads is unmeasured -- and most of that is blocked on purpose."""
    unq_series = {u.get("series"): u for u in urows if u.get("series")}
    bot_events: Dict[str, dict] = {}
    for _t, (_ts, dec, est, ev) in latest.items():
        if not ev or dec == "selected":
            continue
        b = bot_events.setdefault(ev, {"est": 0.0, "under_1": 0.0, "n": 0})
        b["est"] += est
        b["n"] += 1
        if est < 1.0:
            b["under_1"] += est
    acc = {name: {"events": 0, "pool": 0.0, "est": 0.0, "est_x3": 0.0, "under_1": 0.0, "by": by}
           for name, by in UNMEASURED_CLASSES}
    seen_series = set()
    for r in rows:
        if _f(r.get("n_est")):
            continue
        name = unmeasured_class(r, unq_series, bot_events)
        a = acc[name]
        a["events"] += 1
        a["pool"] += _f(r.get("pool"))
        if name == "not enrolled: estimated":
            ser = r.get("series") or series_of(r.get("event") or "")
            if ser not in seen_series:               # x1/x3 are per series: count each once
                seen_series.add(ser)
                a["est"] += _f(unq_series[ser].get("x1"))
                a["est_x3"] += _f(unq_series[ser].get("x3"))
        elif name == "allowed: estimated by the bot":
            b = bot_events[r["event"]]
            a["est"] += b["est"]
            a["under_1"] += b["under_1"]
    classes = {}
    for name, a in acc.items():
        if not a["events"]:
            continue
        c = {"events": a["events"], "pool": round(a["pool"], 2), "by": a["by"]}
        if name == "not enrolled: estimated":
            c.update({"est_x1": round(a["est"], 2), "est_x3": round(a["est_x3"], 2)})
        elif name == "allowed: estimated by the bot":
            c.update({"est": round(a["est"], 2), "est_under_1_per_mkt": round(a["under_1"], 2)})
        classes[name] = c
    open_pool = sum(acc[k]["pool"] for k in _UNMEASURED_OPEN)
    return {"gap_scan_unest_pool": round(_f(gap_scan_unest), 2),
            "classes": classes,
            "unmeasured_pool": round(open_pool, 2),
            "unmeasured_not_blocked": round(open_pool - acc["blocked on purpose"]["pool"], 2),
            "basis": ("pool: Kalshi program $/day of events the gap scan left unread (MEASURED); estimates "
                      "MODELLED: not-enrolled x1/x3 $/day per series, the bot's est $/day per allowed market "
                      "at its last read of the day (est_under_1_per_mkt: the part from markets under $1/day "
                      "each, which a one-day period never pays)")}


def sec_counterfactual(day: date) -> dict:
    iso = day.isoformat()
    out: dict = {"basis": "MODELLED: one-reading estimates, full-day coverage, no competitor response"}
    fac, fac_note = realisation_factor()
    out["realisation"] = {"factor": fac, "note": fac_note}
    latest: Dict[str, tuple] = {}
    sel = selection_day(day, latest)
    rows: List[dict] = []
    urows: List[dict] = []
    # THE MOAT AT WORK: a missed market is worth its modelled reward x the
    # realisation factor x (1 - its family's trading tax), the tax being the
    # share of rewards that family's fills gave back over 30 days (priors.json,
    # shrunk toward the book; the book's own for a family never quoted).
    pri = _load_json(os.path.join(MOAT_DIR, "priors.json"), {}) or {}
    book_tax = ((pri.get("book") or {}).get("tax"))
    fam_tax = family_tax_fn(pri)

    def tax_of(r):
        return fam_tax(r.get("series") or series_of(r.get("event") or ""))

    gaps = _load_pickle(os.path.join(CACHE_DIR, "api_gaps.pkl")) or {}
    val = gaps.get("val") if isinstance(gaps, dict) else None
    if isinstance(val, dict):
        rows = [r for r in val.get("rows") or [] if isinstance(r, dict)]
        out["gaps_as_of"] = gaps.get("at")
        out["universe"] = {k: (val.get("ctx") or {}).get(k) for k in (
            "programs", "pool_total", "quoted", "quoted_events", "event_cap", "unquoted_rows",
            "books_read", "books_batched", "book_calls", "batch_error", "est_missed_total",
            "unest_pool", "updated_at")}
        by_cls = defaultdict(lambda: {"rows": 0, "pool": 0.0, "est": 0.0})
        for r in rows:
            c = by_cls[reason_class(r.get("reason") or "")]
            c["rows"] += 1
            c["pool"] += _f(r.get("pool"))
            c["est"] += _f(r.get("est"))
        out["by_class"] = {k: {"rows": v["rows"], "pool": round(v["pool"], 2),
                               "est": round(v["est"], 2), "est_adj": round(v["est"] * fac, 2)}
                           for k, v in sorted(by_cls.items(), key=lambda kv: -kv[1]["pool"])}

        def slim(r):
            fam, tax = tax_of(r)
            adj = _f(r.get("est")) * fac
            return {"event": r.get("event"), "series": r.get("series"), "title": (r.get("title") or "")[:70],
                    "reason": r.get("reason"), "class": reason_class(r.get("reason") or ""),
                    "pool": round(_f(r.get("pool")), 2), "est": round(_f(r.get("est")), 2),
                    "est_adj": round(adj, 2), "family": fam, "tax": tax,
                    "est_net": round(adj * (1.0 - tax), 2) if tax is not None else round(adj, 2),
                    "yld": r.get("yld"), "n": r.get("n"), "n_est": r.get("n_est"), "end": r.get("end")}
        est_rows = sorted((slim(r) for r in rows if _f(r.get("est")) > 0), key=lambda x: -x["est_net"])
        out["top_estimated"] = est_rows[:20]
        out["net_basis"] = (f"est x {fac} realisation x (1 - the family's 30-day trading tax; "
                            f"book {book_tax})" if book_tax is not None else "no priors yet")
        unest = sorted((r for r in rows if not _f(r.get("n_est"))), key=lambda r: -_f(r.get("pool")))
        out["top_unestimated_pool"] = [slim(r) for r in unest[:12]]
        log_predictions(day, est_rows[:40], fac)
    else:
        out["gaps_error"] = "dashboard cache api_gaps.pkl missing or unreadable"
    unq = _load_pickle(os.path.join(CACHE_DIR, "api_unquoted.pkl")) or {}
    uval = unq.get("val") if isinstance(unq, dict) else None
    if isinstance(uval, dict):
        urows = [r for r in uval.get("rows") or [] if isinstance(r, dict)]
        out["not_enrolled_as_of"] = unq.get("at")
        out["not_enrolled_calls"] = (uval.get("ctx") or {}).get("calls")
        try:
            out["blocked_scored"] = blocked_scored(uval)
        except Exception as ex:                  # a report section, never a crash
            out["blocked_scored"] = {"error": f"{type(ex).__name__}: {ex}"}
    # each miss priced over its programs' life, and the not-enrolled list ranked so (12/05)
    try:
        out["program_life"] = attach_program_life(out, rows, urows if isinstance(uval, dict) else None)
    except Exception as ex:                      # a report line, never a crash
        out["program_life"] = {"error": f"{type(ex).__name__}: {ex}", "ranked_by": "x1"}
        if isinstance(uval, dict):
            out["not_enrolled_top"] = [_not_enrolled_row(r, None, 0.0) for r in
                                       sorted(urows, key=lambda r: -_f(r.get("x1")))[:NOT_ENROLLED_TOP_AVG]]
    if rows:
        um = unmeasured_pool(rows, urows, latest, (out.get("universe") or {}).get("unest_pool"))
        out["unmeasured"] = um
        unq_series = {u.get("series"): u for u in urows if u.get("series")}
        bot_events = {ev for _t, (_ts, dec, _est, ev) in latest.items() if ev and dec != "selected"}
        for x in out.get("top_unestimated_pool") or []:
            x["measured_by"] = unmeasured_class(x, unq_series, dict.fromkeys(bot_events))
    try:
        out["whole_day"] = whole_day_misses(day, {r.get("event") for r in rows}, fac, tax_of)
    except Exception as ex:                      # a report section, never a crash
        out["whole_day"] = {"scans": 0, "error": f"{type(ex).__name__}: {ex}"}
    cg = _load_json(os.path.join(STATUS_DIR, "config_gaps.json"), {}) or {}
    gaps_now = cg.get("gaps") or {}
    out["config_gaps"] = [{"event": k, "series": v.get("series"), "since": v.get("since"),
                           "msg": (v.get("msg") or "")[:160]}
                          for k, v in list(gaps_now.items())[:25] if isinstance(v, dict)]
    out["selection"] = sel
    out["calibration"] = calibrate_predictions(day)
    try:
        out["stops"] = attach_stops(out)
    except Exception as ex:                      # a report line, never a crash
        out["stops"] = {"error": f"{type(ex).__name__}: {ex}"}
    return out


def attach_stops(cf: dict) -> dict:
    """THE BOT'S OWN STOPS beside every miss the pack shows (12/03; the 12/02 review,
    Jack: "Also fix the review"). That review offered the two DDR5 spot-price
    monthlies -- the day's largest miss -- as a program "nobody decided": it searched
    git log, which names no DDR5 commit. The bot had rejected them on 9/02 in a code
    note, keeps KXDDR5 on its scan exclusion list, and their source is a live feed
    by the bot's own rule. Each row of the top lists now carries `stop`: the bot's
    block, its exclusion list, the live source the not-enrolled scan found, Jack's
    dated word from git, and the bot's comment notes on the series (imm_ideas.
    stop_facts, the ideas scan's own check), or None when nothing stopped it."""
    import imm_ideas
    lists = [cf.get("top_estimated") or [], cf.get("top_unestimated_pool") or [],
             cf.get("not_enrolled_top") or [], (cf.get("whole_day") or {}).get("top") or []]
    # A series can be blocked in one row and admitted in the next (review R-261209-05:
    # KXCPI-27JAN under Jack's CPI stop, KXCPI-27MAY quoted off the far-CPI fair), and
    # stop_facts reads the scan's verdict before the block pattern: so each row takes the
    # stop of its own kind of verdict -- blocked (stop_facts' own test) or not.
    kind = lambda r: r.startswith("frozen") or "blocklisted" in r
    reasons: Dict[Tuple[str, bool], str] = {}
    for lst in lists:
        for x in lst:
            s = x.get("series") or series_of(x.get("event") or "")
            r = str(x.get("reason") or "")
            if s and (s, kind(r)) not in reasons:
                reasons[(s, kind(r))] = r
    if not reasons:
        return {"series": 0, "stopped": 0}
    live = imm_ideas.cached_live_sources(CACHE_DIR)
    facts: Dict[Tuple[str, bool], dict] = {}
    errors: List[str] = []
    for k in (True, False):
        part = {s: r for (s, b), r in reasons.items() if b is k}
        if part:
            f, info = imm_ideas.stop_facts(part, live)
            facts.update({(s, k): v for s, v in f.items()})
            errors += info.get("errors") or []
    for lst in lists:
        for x in lst:
            s = x.get("series") or series_of(x.get("event") or "")
            x["stop"] = (facts.get((s, kind(str(x.get("reason") or "")))) or {}).get("line")
    return {"series": len({s for s, _b in reasons}),
            "stopped": len({s for (s, _b), v in facts.items() if v.get("line")}),
            "errors": list(dict.fromkeys(errors))}


# ---- program life (12/05) ------------------------------------------------------------
NOT_ENROLLED_TOP_AVG = 12    # the not-enrolled list: the top by x1 over the next 90 days (x1_90d) ...
NOT_ENROLLED_TOP_NOW = 5     # ... plus the top by today's x1, so a short boost shows beside its 90 days


def program_lives(series: Iterable[str], now_ts: float) -> Tuple[Dict[str, dict], dict]:
    """imm_program_life over STATUS_DIR's reward_programs.json: ({series: life},
    meta). meta has the file's write time, or the error when it is missing or
    unreadable; then the lives are {} -- unknown, which no caller reads as "no
    program"."""
    import imm_program_life as pl
    path = os.path.join(STATUS_DIR, pl.FILE_NAME)
    meta: dict = {"as_of": now_ts}
    try:
        meta["file_at"] = os.path.getmtime(path)
    except OSError:
        meta["error"] = f"{pl.FILE_NAME} missing"
        return {}, meta
    lives, err = pl.life_for(series, path, now_ts)
    if err:
        meta["error"] = err
    return lives, meta


def scan_programs(gap_rows: Optional[List[dict]] = None, unq_rows: Optional[List[dict]] = None) -> Dict[str, dict]:
    """{series: {"pool", "end", "title"}} from the dashboard's hourly scans, for
    imm_program_life.with_scan: the not-enrolled scan's row (its pool $/day, its
    last quotable end, Kalshi's series title), else the gap scan's events of the
    series, pools summed and ends maxed. Rows not given are read from the cache."""
    def rows_of(name):
        d = _load_pickle(os.path.join(CACHE_DIR, name)) or {}
        val = d.get("val") if isinstance(d, dict) else None
        return [r for r in (val.get("rows") or []) if isinstance(r, dict)] if isinstance(val, dict) else []

    gap_rows = rows_of("api_gaps.pkl") if gap_rows is None else gap_rows
    unq_rows = rows_of("api_unquoted.pkl") if unq_rows is None else unq_rows
    out: Dict[str, dict] = {}
    for r in gap_rows:
        if not r.get("series"):
            continue
        x = out.setdefault(r["series"], {"pool": 0.0, "end": None, "title": ""})
        x["pool"] += _f(r.get("pool"))
        e = _ts_of(r.get("end"))
        if e is not None and (x["end"] is None or e > x["end"]):
            x["end"] = e
    for r in unq_rows:
        if r.get("series"):
            out[r["series"]] = {"pool": _f(r.get("pool")), "end": _ts_of(r.get("end")),
                                "title": str(r.get("title") or "")}
    return out


def _not_enrolled_row(r: dict, life: Optional[dict], now_ts: float) -> dict:
    """A not-enrolled scan row as the pack keeps it, with its program life when known."""
    x = {"series": r.get("series"), "title": (r.get("title") or "")[:60], "fam": r.get("fam"),
         "pool": r.get("pool"), "x1": r.get("x1"), "x3": r.get("x3"), "call": r.get("call"),
         "why": (r.get("why") or "")[:90], "tape_c": r.get("tape_c"), "end": _ts_of(r.get("end")),
         "frequency": r.get("frequency")}
    if life is not None:
        import imm_program_life as pl            # here: the fallback without a life needs no import
        x.update(pl.value(r.get("x1"), r.get("pool"), life, now_ts))
        x["life"] = life
        x["life_txt"] = pl.text(life, now_ts, r.get("x1"), r.get("pool"))
        x["life_flags"] = pl.reasons(life, now_ts)
    return x


BLOCKED_BIG_POOL = 300.0     # the feed audit's own bar (imm_feed_audit.NEW_FAMILY_MIN_DPD)
BLOCKED_TOP = 8


def blocked_scored(uval: dict, now_ts: Optional[float] = None) -> Optional[dict]:
    """The paying series the bot blocks on purpose, as the not-enrolled scan scored
    them (imm_unquoted's THE BLOCKED SERIES; R-261220-16, open as R-261201-08 since
    12/01): the totals, and a row for each pool the overrides ACTION email would
    name (BLOCKED_BIG_POOL $/day), each one its own numbers would ADD, and the top
    BLOCKED_TOP by x1 over the next 90 days. None when the scan scored none."""
    rows = [r for r in uval.get("blocked") or [] if isinstance(r, dict) and r.get("series")]
    ctx = (uval.get("ctx") or {}).get("blocked") or {}
    if not rows:
        return {"error": ctx["error"]} if ctx.get("error") else None
    import imm_unquoted as iu
    now_ts = time.time() if now_ts is None else now_ts
    rows = [dict(r) for r in rows]
    iu.price_90d(rows, STATUS_DIR, now_ts)
    worth = lambda r: -_f(r.get("x1_90d") if r.get("x1_90d") is not None else r.get("x1"))
    top = {r["series"] for r in sorted(rows, key=worth)[:BLOCKED_TOP]}
    keep = [r for r in rows if r["series"] in top or _f(r.get("pool")) >= BLOCKED_BIG_POOL
            or str(r.get("open_call") or "").startswith("ADD")]
    return {"series": len(rows), "pool": round(sum(_f(r.get("pool")) for r in rows), 2),
            "x1": round(sum(_f(r.get("x1")) for r in rows), 2), "calls": ctx.get("calls"),
            "rows": [{k: r.get(k) for k in ("series", "fam", "pool", "x1", "x1_90d", "x3", "why",
                                            "open_call", "open_why", "tape_txt", "x1_max")}
                     | {"title": (r.get("title") or "")[:60]} for r in sorted(keep, key=worth)]}


def attach_program_life(cf: dict, gap_rows: List[dict], urows: Optional[List[dict]],
                        now_ts: Optional[float] = None) -> dict:
    """THE MISSES PRICED OVER THEIR PROGRAMS' LIFE (12/05; Jack: "Do this task here",
    on "Review: price enrolment ideas over the program's life"). The 12/04 review
    asked a yes for KXUSISMSERV at "+$18/day" off a $206/day pool that was a $300
    listing boost ending 12/06 05:00Z, the series' 2nd program since 10/05; the
    12/01 review offered South Africa's trade balance as "Saudi" off a $183/day
    program ending that same night, its 2nd since 9/30. The scans price today's
    pool only. Now:
      - not_enrolled_top (built here; urows None = the scan is missing, no list):
        each row carries Kalshi's series title, what pays it now and until when
        (ET and UTC), its programs over the last 90 days (imm_program_life, from
        reward_programs.json and the hourly scans), and the scan's x1 carried
        over that life: x1 times the life's own ratio of what is left (x1_left,
        $), of the series' average (x1_avg) and of the next 90 days' pool (x1_90d:
        what pays now until it ends, then the average) to what pays now, all
        MODELLED. It ranks by x1_90d, plus the top by today's x1 so a boost shows
        beside its 90 days;
      - top_estimated / top_unestimated_pool: the series' history beside each
        event's own end.
    No readable file: the list ranks by today's x1 as before, and the meta says
    why. Returns the meta, for cf["program_life"]."""
    import imm_program_life as pl
    now_ts = time.time() if now_ts is None else now_ts
    gap_lists = [cf.get("top_estimated") or [], cf.get("top_unestimated_pool") or []]
    want = [r.get("series") for r in urows or []] + [x.get("series") for lst in gap_lists for x in lst]
    want = [s for s in dict.fromkeys(want) if s]
    lives, meta = program_lives(want, now_ts)
    if lives:
        scan = scan_programs(gap_rows, urows or [])
        for s in want:
            sc = scan.get(s) or {}
            lives[s] = pl.with_scan(lives.get(s), sc.get("pool"), sc.get("end"), now_ts)
        for lst in gap_lists:
            for x in lst:
                hist = pl.history_short(lives.get(x.get("series")))
                x["series_programs"] = hist or "none on record"
    if urows is None:
        return meta
    rows = [_not_enrolled_row(r, lives.get(r.get("series")) if lives else None, now_ts) for r in urows]
    by_now = sorted(rows, key=lambda x: -_f(x.get("x1")))
    if not lives:
        cf["not_enrolled_top"] = by_now[:NOT_ENROLLED_TOP_AVG]
        meta["ranked_by"] = "x1"
        return meta
    rank = lambda x: (-_f(x.get("x1_90d")), -_f(x.get("x1")))
    top_fwd = sorted(rows, key=rank)[:NOT_ENROLLED_TOP_AVG]
    in_fwd = {id(x) for x in top_fwd}
    top = top_fwd + [x for x in by_now[:NOT_ENROLLED_TOP_NOW] if id(x) not in in_fwd]
    for x in top:
        x["listed_for"] = "x1 90d" if id(x) in in_fwd else "x1 now"
    cf["not_enrolled_top"] = sorted(top, key=rank)
    meta.update({"ranked_by": "x1_90d", "series": len(rows),
                 "flagged": sum(1 for x in rows if x.get("life_flags"))})
    return meta


WHOLE_DAY_GAP_CAP_S = 2 * 3600       # a scan stands for at most 2h after it


def gap_scans_of_day(day: date) -> List[Tuple[float, dict]]:
    """[(ts, scan)] of the ET day from STATUS_DIR/gap_scans_<UTC date>.jsonl (one line
    per gap scan, imm_quote_gaps.archive_scan), oldest first."""
    s, e = et_bounds(day)
    scans = []
    for u in utc_dates(day):
        for r in _iter_jsonl(os.path.join(STATUS_DIR, f"gap_scans_{u}.jsonl")):
            ts = _ts_of(r.get("ts"))
            if ts is not None and s <= ts < e and isinstance(r.get("rows"), list):
                scans.append((ts, r))
    scans.sort(key=lambda x: x[0])
    return scans


def whole_day_misses(day: date, morning_events: set, fac: float, tax_of) -> dict:
    """THE WHOLE DAY (review R-261124-24, Jack 2026-11-25: "Push and archive"): the
    morning gap scan only knows what is unquoted at 04:30, so a pool that lived and
    ended during the day was never counted. Every hourly scan is archived; each
    stands for the time to the next one (capped at 2h; the first also for the gap
    since midnight), so an event's modelled $ over the day = sum of its est $/day x
    the share of the day each scan covers. MODELLED: one reading per scan, x1."""
    scans = gap_scans_of_day(day)
    if not scans:
        return {"scans": 0, "note": "no gap_scans file for the day (the archive starts 2026-11-25)"}
    s, e = et_bounds(day)
    covers = []
    for i, (ts, _r) in enumerate(scans):
        nxt = scans[i + 1][0] if i + 1 < len(scans) else e
        c = max(0.0, min(nxt, ts + WHOLE_DAY_GAP_CAP_S) - ts)
        if i == 0 and ts - s <= WHOLE_DAY_GAP_CAP_S:
            c += ts - s
        covers.append(c)
    ev: Dict[str, dict] = {}
    for (ts, r), c in zip(scans, covers):
        w = c / 86400.0
        for x in r["rows"]:
            if not isinstance(x, dict) or not x.get("event"):
                continue
            a = ev.setdefault(x["event"], {"series": x.get("series"), "pool_days": 0.0, "est_days": 0.0,
                                           "unread_pool_days": 0.0, "hours": 0.0})
            a["pool_days"] += _f(x.get("pool")) * w
            a["hours"] += c / 3600.0
            if x.get("est") is not None:
                a["est_days"] += _f(x.get("est")) * w
            else:
                a["unread_pool_days"] += _f(x.get("pool")) * w
            a["reason"] = x.get("reason") or ""
    by_cls = defaultdict(lambda: {"events": 0, "pool_days": 0.0, "est_days": 0.0, "unread_pool_days": 0.0})
    for a in ev.values():
        b = by_cls[reason_class(a["reason"])]
        b["events"] += 1
        for k in ("pool_days", "est_days", "unread_pool_days"):
            b[k] += a[k]

    def slim_day(name, a):
        fam, tax = tax_of({"series": a["series"], "event": name})
        adj = a["est_days"] * fac
        return {"event": name, "series": a["series"], "reason": a["reason"], "class": reason_class(a["reason"]),
                "hours": round(a["hours"], 1), "pool_days": round(a["pool_days"], 2),
                "est_days": round(a["est_days"], 2), "est_adj": round(adj, 2), "family": fam, "tax": tax,
                "est_net": round(adj * (1.0 - tax), 2) if tax is not None else round(adj, 2),
                "in_morning_scan": name in morning_events}
    tops = sorted((slim_day(k, a) for k, a in ev.items() if a["est_days"] > 0), key=lambda x: -x["est_net"])
    ended = [x for x in tops if not x["in_morning_scan"]]
    iso = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"scans": len(scans), "first": iso(scans[0][0]), "last": iso(scans[-1][0]),
            "covered_hours": round(sum(covers) / 3600.0, 1),
            "by_class": {k: {"events": v["events"], "pool_days": round(v["pool_days"], 2),
                             "est_days": round(v["est_days"], 2), "est_adj": round(v["est_days"] * fac, 2),
                             "unread_pool_days": round(v["unread_pool_days"], 2)}
                         for k, v in sorted(by_cls.items(), key=lambda kv: -kv[1]["est_days"])},
            "top": tops[:20],
            "ended_before_review": {"events": len(ended), "est_days": round(sum(x["est_days"] for x in ended), 2),
                                    "est_net": round(sum(x["est_net"] for x in ended), 2), "top": ended[:10]},
            "unread_pool_days": round(sum(a["unread_pool_days"] for a in ev.values()), 2),
            "basis": (f"MODELLED: each scan's est $/day x the share of the day it covers (to the next scan, "
                      f"<= 2h); net = x {fac} realisation x (1 - family trading tax); x1 size")}


def log_predictions(day: date, rows: List[dict], fac: float) -> None:
    path = os.path.join(REVIEW_DIR, "counterfactual.jsonl")
    iso = day.isoformat()
    seen = set()
    for r in _iter_jsonl(path):
        if r.get("day") == iso:
            seen.add(r.get("event"))
    os.makedirs(REVIEW_DIR, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        for r in rows:
            ev = r.get("event")
            if not ev or ev in seen:
                continue
            fh.write(json.dumps({"day": iso, "event": ev, "series": r.get("series"),
                                 "reason": r.get("reason"), "est": round(_f(r.get("est")), 3),
                                 "pool": round(_f(r.get("pool")), 2), "fac": fac}) + "\n")


def calibrate_predictions(day: date) -> dict:
    """Score past predictions against events the bot later quoted: realised modelled
    reward per quoted day / predicted est. Writes the factor the next run uses."""
    preds = [r for r in _iter_jsonl(os.path.join(REVIEW_DIR, "counterfactual.jsonl"))
             if r.get("day") and r["day"] <= (day - timedelta(days=2)).isoformat()]
    if not preds:
        return {"n": 0, "note": "no predictions old enough yet"}
    days = [d for d in archive_days() if d <= day.isoformat()]
    want = defaultdict(list)
    for p in preds:
        want[p["event"]].append(p)
    realised = defaultdict(lambda: defaultdict(float))     # event -> day -> rew
    for d in days[-30:]:
        b = load_archive(d)
        if not b:
            continue
        for t, v in market_rows(b):
            ev = event_of(t)
            if ev in want and _f(v.get("rew")) > 0:
                realised[ev][d] += _f(v.get("rew"))
    ratios = []
    for ev, plist in want.items():
        p = plist[0]
        later = {d: x for d, x in realised.get(ev, {}).items() if d > p["day"]}
        if len(later) >= 1 and _f(p.get("est")) > 0:
            ratios.append(sum(later.values()) / len(later) / _f(p["est"]))
    out = {"n_predictions": len(want), "n": len(ratios)}
    if ratios:
        ratios.sort()
        med = ratios[len(ratios) // 2]
        out.update({"median_ratio": round(med, 3),
                    "factor": round(max(0.05, min(med, 2.0)), 3)})
        _write_json(os.path.join(REVIEW_DIR, "counterfactual_calibration.json"),
                    {"factor": out["factor"], "n": len(ratios), "at": time.time()})
    return out


_WAVE_RE = re.compile(r"\(wave (w[0-9A-Za-z_-]+)\)")


def pvd_wave_events() -> Dict[str, dict]:
    """{event: {"stop": latest stop ts, "waves": {names}}} from the wave lists the bot
    reads (STATUS_DIR/post_vote_dead_books.json, as of this run). A wave entry
    forces its whole EVENT past the payout floor and the hopeless exit
    (incentive_mm.py, "a wave entry forces its EVENT"); "stop" also counts the
    period that just ended (prev_period), so a miss that closed it still shows."""
    d = _load_json(os.path.join(STATUS_DIR, "post_vote_dead_books.json"), {}) or {}
    out: Dict[str, dict] = {}
    for _t, v in ((d.get("markets") or {}) if isinstance(d, dict) else {}).items():
        if not isinstance(v, dict) or not v.get("event"):
            continue
        stops = [_ts_of(v.get("stop"))]
        pp = v.get("prev_period")
        if isinstance(pp, dict):
            stops.append(_ts_of(pp.get("stop")))
        stops = [x for x in stops if x is not None]
        e = out.setdefault(v["event"], {"stop": None, "waves": set()})
        if stops:
            e["stop"] = max(stops + ([e["stop"]] if e["stop"] is not None else []))
        for x in v.values():
            if isinstance(x, str):
                e["waves"].update(_WAVE_RE.findall(x))
    return out


SIZE_NEEDED_BUCKETS = ((2.0, "<=2x"), (3.0, "2-3x"), (5.0, "3-5x"), (float("inf"), ">5x"))


def selection_day(day: date, latest: Optional[dict] = None) -> dict:
    """Allowed candidates the bot cut, from the hourly selection snapshots: the
    average modelled $/day by decision, and floor misses (periods that ended in
    the day with accrual under the $1 floor). With `latest`, also fills it with
    each ticker's last row of the day: {ticker: (ts, decision, est $/day, event)}.

    FLOOR MISSES, COST AND CAUSE (review R-261124-23, Jack 2026-11-25: "Yes, all
    four"): a miss is "quoted to the end" when its last read before the period
    end still had it selected, else "dropped" (the floor logic stood it down and
    the accrual was left over); "wave-forced" when a wave list held its event
    through the period end. Each class carries the trading P&L, fills and $
    resting of its markets over the 7 ET days to the day (day archive: MEASURED
    at last-trade marks) and, for the quoted ones, the size multiple each needed
    to reach $1 (1 / banked: MODELLED, linear in size)."""
    s, e = et_bounds(day)
    snaps = set()
    by_dec = defaultdict(lambda: {"est": 0.0, "tickers": set()})
    top = defaultdict(float)
    last_row: Dict[str, dict] = {}
    for u in utc_dates(day):
        for r in _iter_jsonl(os.path.join(STATUS_DIR, f"selection_snapshot_{u}.jsonl")):
            ts = _ts_of(r.get("ts"))
            if ts is None or not (s <= ts < e):
                continue
            snaps.add(int(ts // 60))
            dec = r.get("decision") or "?"
            est = _f(r.get("est_dollars_per_day"))
            b = by_dec[dec]
            b["est"] += est
            b["tickers"].add(r.get("ticker"))
            ev = r.get("event_ticker") or event_of(r.get("ticker") or "")
            if dec != "selected" and est > 0:
                top[(ev, dec)] += est
            if latest is not None and r.get("ticker"):
                prev = latest.get(r["ticker"])
                if prev is None or ts >= prev[0]:
                    latest[r["ticker"]] = (ts, dec, est, ev)
            pe = _ts_of(r.get("program_end"))
            if pe is not None and s <= pe < e + 3600:
                last_row[r.get("ticker")] = r
    n = max(len(snaps), 1)
    decisions = {k: {"tickers": len(v["tickers"]), "avg_est_day": round(v["est"] / n, 2)}
                 for k, v in sorted(by_dec.items(), key=lambda kv: -kv[1]["est"])}
    under, near, by_day = [], [], 0
    for t, r in last_row.items():
        if payout_floor.is_new(r.get("period_start"), r.get("program_end")):
            by_day += 1                          # paid by the Reward Day at $0.01: no $1 to miss
            continue
        banked = _f(r.get("accrued_lifetime")) - _f(r.get("period_base"))
        if 0.0 < banked < 0.9:
            under.append((t, round(banked, 3)))
        elif 0.9 <= banked < 1.0:
            near.append((t, round(banked, 3)))
    under.sort(key=lambda x: -x[1])
    by_series = Counter(series_of(t) for t, _ in under)
    fm = {"periods_ending": len(last_row), "paid_by_day": by_day,
          "under_090": len(under),
          "under_090_modelled": round(sum(b for _, b in under), 2),
          "near_090_100": len(near),
          "near_modelled": round(sum(b for _, b in near), 2),
          "by_series": by_series.most_common(8), "top": under[:8]}
    try:
        fm.update(_floor_miss_cost(day, under, last_row))
    except Exception as ex:                      # a report line, never a crash
        fm["cost_error"] = f"{type(ex).__name__}: {ex}"
    return {"snapshots": len(snaps), "decisions": decisions,
            "top_cut": [{"event": ev, "decision": dec, "avg_est_day": round(v / n, 2)}
                        for (ev, dec), v in sorted(top.items(), key=lambda kv: -kv[1])[:15]],
            "floor_misses": fm}


def _floor_miss_cost(day: date, under: List[Tuple[str, float]], last_row: Dict[str, dict]) -> dict:
    """The cause and cost of the under-$0.90 misses (see selection_day)."""
    waves = pvd_wave_events()
    cls_of: Dict[str, str] = {}
    split = {k: {"n": 0, "modelled": 0.0, "series": Counter()} for k in ("quoted_to_end", "dropped")}
    forced = {"n": 0, "modelled": 0.0, "waves": Counter()}
    size_needed = {lab: 0 for _x, lab in SIZE_NEEDED_BUCKETS}
    for t, banked in under:
        r = last_row.get(t) or {}
        k = "quoted_to_end" if r.get("decision") == "selected" else "dropped"
        cls_of[t] = k
        c = split[k]
        c["n"] += 1
        c["modelled"] += banked
        c["series"][series_of(t)] += 1
        ev = r.get("event_ticker") or event_of(t)
        pe = _ts_of(r.get("program_end"))
        w = waves.get(ev)
        if w and w["stop"] is not None and pe is not None and w["stop"] >= pe - 300:
            forced["n"] += 1
            forced["modelled"] += banked
            forced["waves"].update(sorted(w["waves"]) or ["(unnamed wave)"])
        if k == "quoted_to_end" and banked > 0:
            need = 1.0 / banked
            for lim, lab in SIZE_NEEDED_BUCKETS:
                if need <= lim:
                    size_needed[lab] += 1
                    break
    cost = {k: {"pnl": 0.0, "fills": 0, "rest_sum": 0.0, "days": 0} for k in split}
    end = day.isoformat()
    start = (day - timedelta(days=6)).isoformat()
    for d in [x for x in archive_days() if start <= x <= end]:
        b = load_archive(d)
        if not b:
            continue
        for t, v in market_rows(b):
            k = cls_of.get(t)
            if k is None:
                continue
            cc = cost[k]
            cc["pnl"] += _f(v.get("pnl"))
            cc["fills"] += int(_f(v.get("fills")))
            cc["rest_sum"] += _f(v.get("rest"))
            cc["days"] += 1
    return {
        "split": {k: {"n": v["n"], "modelled": round(v["modelled"], 2),
                      "by_series": v["series"].most_common(6)} for k, v in split.items()},
        "wave_forced": {"n": forced["n"], "modelled": round(forced["modelled"], 2),
                        "by_wave": forced["waves"].most_common(6),
                        "basis": "wave lists as of this run (post_vote_dead_books.json)"},
        "size_needed": size_needed,
        "cost_7d": {k: {"pnl": round(v["pnl"], 2), "fills": v["fills"],
                        "rest_avg": round(v["rest_sum"] / v["days"], 2) if v["days"] else 0.0}
                    for k, v in cost.items()},
        "cost_basis": (f"trading P&L at last-trade marks, fills and average $ resting per market-day, "
                       f"{start} to {end} ET (day archive, MEASURED); size needed = 1 / banked (MODELLED)")}


# ---------------------------------------------------------------------------
# 5. Coverage and uptime
# ---------------------------------------------------------------------------

def _zstamp(ts: float) -> bytes:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ").encode("ascii")


def _fb(b: bytes) -> float:
    try:
        x = float(b)
    except ValueError:
        return 0.0
    return x if math.isfinite(x) else 0.0


# One pass over an ET day's cycle logs feeds the coverage section (the
# distinct cycle timestamps), the moat's pool share and the hourly moat (the
# rewards and resting per series and ET hour; section 10). The 11/26 04:30 run
# spent 1,050 of its collect's 1,181 s in the old text-mode share scan (it
# decoded and split all 34 columns of every row, at BelowNormal priority beside
# the bot), with the launcher's limit at 1,500 s. Now: bytes, timestamps
# compared as text, rows outside the day skipped before any split, the split
# stopped at the last column needed, and the read stopped an hour past the day.
# Cached per file: a file last written more than 10 min past the day's stop
# already holds all of the day (the bot only appends), so it keys as complete
# and the live UTC file growing between the moat and coverage sections does
# not force a second read; a file still inside the window keys by size and
# mtime, and a .gz (a re-run for an old day) is another path.
#
# The hourly accrual is the dashboard's (imm_dashboard.parse_cycle_file, which
# reproduces imm_reward_recon): each cycle earns est_frac x pool_per_day over
# the gap since the previous cycle OF THE SAME FILE, capped at CYCLE_MAX_DT, in
# the hour of its own timestamp, and a file's first cycle earns nothing -- so
# an ET day's hours sum to the day archive's rew. Resting is what the book
# costs if it all fills (imm_dashboard._row_resting_cents) over the same gap.
_CYCLE_PASS: Dict[tuple, dict] = {}
CYCLE_MAX_DT = 900.0                # imm_dashboard.MAX_DT, the reward estimator's cycle-gap cap
PAD_BID_C, PAD_ASK_C = 1.0, 99.0    # incentive_mm PAD_BID_CENTS / PAD_ASK_CENTS (imm_dashboard)
_REST_COLS = (b"own_bid_ct", b"own_ask_ct", b"own_bid_top", b"own_ask_top", b"own_pad_bid_ct",
              b"own_pad_ask_ct")


def _fbn(b: bytes) -> Optional[float]:
    """A float, or None for an empty or bad field (imm_dashboard's _f(v, None))."""
    try:
        x = float(b)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def _cycle_pass(day: date) -> dict:
    s, e = et_bounds(day)
    stop_ts = e + 3600
    paths = [imm_logfiles.resolve(os.path.join(STATUS_DIR, f"cycle_log_{u}.csv")) for u in utc_dates(day)]
    ident, present = [], []
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            ident.append((p, None))
            continue
        present.append(p)
        ident.append((p, "complete") if st.st_mtime > stop_ts + 600 else (p, st.st_size, st.st_mtime_ns))
    key = (day.isoformat(), tuple(ident))
    if key in _CYCLE_PASS:
        return _CYCLE_PASS[key]
    lo, hi, stop = _zstamp(s), _zstamp(e), _zstamp(stop_ts)
    times = set()
    num: Dict[str, float] = defaultdict(float)
    den: Dict[str, float] = defaultdict(float)
    cycles: Dict[str, set] = defaultdict(set)
    fam_of: Dict[bytes, str] = {}
    # (series, ET hour) -> [est_frac x pool x s, pool x s, resting $ x s,
    #                       size multiple x resting $ x s, market-seconds with something resting]
    hourly: Dict[Tuple[bytes, int], List[float]] = {}
    for path in present:
        try:
            fh = imm_logfiles.open_bin(path)
        except OSError:
            continue
        idx, need, need_core, rix, hix = None, 0, 0, None, None
        last_head, last_in = b"", False
        prev_t = cur_t = None       # the accrual's gaps start over in each file (the dashboard's rule)
        dt, hour = 0.0, 0
        with fh:
            for line in fh:
                if line.startswith(b"ts,"):
                    cols = line.rstrip(b"\r\n").split(b",")
                    try:
                        idx = (cols.index(b"ticker"), cols.index(b"est_frac"), cols.index(b"pool_per_day"))
                    except ValueError:
                        idx = None
                        continue
                    rix = tuple(cols.index(c) for c in _REST_COLS) if all(c in cols for c in _REST_COLS) else None
                    hix = cols.index(b"hour_mult") if b"hour_mult" in cols else None
                    need_core = max(idx)
                    need = max(idx + (rix or ()) + ((hix,) if hix is not None else ()))
                    continue
                head = line[:20]
                if head != last_head:
                    if not head[:2].isdigit():
                        continue
                    last_head = head
                    try:
                        t = datetime.strptime(head.decode("ascii"), "%Y-%m-%dT%H:%M:%SZ").replace(
                            tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        last_in = False
                        continue
                    prev_t, cur_t = cur_t, t
                    dt = min(t - prev_t, CYCLE_MAX_DT) if prev_t is not None else 0.0
                    last_in = lo <= head < hi
                    if last_in:
                        times.add(t)
                        hour = datetime.fromtimestamp(t, ET).hour
                    elif head >= stop:
                        break       # rows are written in cycle order: the rest is a later day
                if not last_in or idx is None:
                    continue
                parts = line.split(b",", need + 1)
                if len(parts) <= need_core:
                    continue
                pool = _fb(parts[idx[2]])
                ser = parts[idx[0]].split(b"-", 1)[0]
                frac = 0.0
                if pool > 0:
                    frac = _fb(parts[idx[1]])
                    fam = fam_of.get(ser)
                    if fam is None:
                        fam = fam_of[ser] = family_of(ser.decode("ascii", "replace"))[0]
                    num[fam] += frac * pool
                    den[fam] += pool
                    cycles[fam].add(head)
                if dt <= 0:
                    continue
                rc = 0.0
                if rix is not None and len(parts) > need:
                    bct, act = _fbn(parts[rix[0]]), _fbn(parts[rix[1]])
                    if bct is not None and act is not None and (bct > 0 or act > 0):
                        pb, pa = _fb(parts[rix[4]]), _fb(parts[rix[5]])
                        btop, atop = _fbn(parts[rix[2]]), _fbn(parts[rix[3]])
                        rc = (pb * PAD_BID_C + pa * (100.0 - PAD_ASK_C)
                              + (max(bct - pb, 0.0) * btop if btop is not None else 0.0)
                              + (max(act - pa, 0.0) * (100.0 - atop) if atop is not None else 0.0))
                if pool <= 0 and rc <= 0:
                    continue
                a = hourly.get((ser, hour))
                if a is None:
                    a = hourly[(ser, hour)] = [0.0, 0.0, 0.0, 0.0, 0.0]
                if pool > 0:
                    a[0] += frac * pool * dt
                    a[1] += pool * dt
                if rc > 0:
                    r = rc * dt / 100.0
                    a[2] += r
                    a[3] += (_fb(parts[hix]) if hix is not None and len(parts) > hix else 1.0) * r
                    a[4] += dt
    out = {"times": sorted(times),
           "share": {f: {"share": round(num[f] / den[f], 5), "pool_cov": round(den[f] / max(1, len(cycles[f])), 2)}
                     for f in den if den[f] > 0},
           "files": len(present),
           "hourly": {(ser.decode("ascii", "replace"), h): a for (ser, h), a in hourly.items()}}
    if len(_CYCLE_PASS) > 16:
        _CYCLE_PASS.clear()
    _CYCLE_PASS[key] = out
    return out


def cycle_times(day: date) -> List[float]:
    return list(_cycle_pass(day)["times"])


def sec_coverage(day: date) -> dict:
    s, e = et_bounds(day)
    ts = cycle_times(day)
    out: dict = {"cycles": len(ts)}
    if len(ts) > 1:
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        gs = sorted(gaps)
        out.update({"gap_p50_s": round(gs[len(gs) // 2], 1),
                    "gap_p95_s": round(gs[int(len(gs) * 0.95)], 1),
                    "gap_max_s": round(gs[-1], 1),
                    "gap_max_at": et_str(ts[gaps.index(gs[-1])]),
                    "dark_minutes": round(sum(g - 600 for g in gaps if g > 600) / 60.0, 1),
                    "head_gap_min": round((ts[0] - s) / 60.0, 1),
                    "tail_gap_min": round((e - ts[-1]) / 60.0, 1)})
    enters: Counter = Counter()
    for u in utc_dates(day):
        for r in _iter_jsonl(os.path.join(STATUS_DIR, f"guard_skips_{u}.jsonl")):
            if r.get("kind") != "enter":
                continue
            t = _ts_of(r.get("ts"))
            if t is not None and s <= t < e:
                enters[r.get("guard") or "?"] += 1
    out["guard_enters"] = enters.most_common(12)
    return out


# ---------------------------------------------------------------------------
# 6. System health
# ---------------------------------------------------------------------------

# A parenthesised, comma-separated list of 1-5 character upper-case codes: the
# toxic-halt alert's market suffixes, which minted a fresh signature per event --
# "(DSM, ORD)", "(TN, TN)", "(N, N)" once digits fold -- so one alert class read
# NEW or Gone nearly every day (R-261125-05). Folded to "(...)", after the digits.
_FP_CODE_LIST = re.compile(r"\(\s*[A-Z][A-Z0-9]{0,4}(?:\s*,\s*[A-Z][A-Z0-9]{0,4})+\s*\)")
_FP_SUBS = (
    (re.compile(r"https?://\S+"), "<URL>"),
    (re.compile(r"'[A-Za-z]:\\[^']*'"), "<PATH>"),
    (re.compile(r"[A-Za-z]:\\[^\s'\"]+"), "<PATH>"),
    (re.compile(r"\b[A-Z][A-Z0-9]{1,}(?:-[A-Z0-9.]+)+\b"), "<T>"),
    (re.compile(r"\bKX[A-Z0-9]{2,}\b"), "<S>"),
    (re.compile(r"\b[0-9a-f]{8}\b"), "<ID>"),
    (re.compile(r"\d+(?:\.\d+)?"), "N"),
    (re.compile(r"(?:<T>|<S>)(?:\s*,\s*(?:<T>|<S>|N))+"), "<T>"),     # a list of any length
    (_FP_CODE_LIST, "(...)"),
    (re.compile(r"\s+"), " "),
)


# ORDER IDS (R-261203-06): a Kalshi order id is a UUID (8-4-4-4-12 hex). The rules above
# took only its first 8 hex and folded its digits, so each cancel that failed in an
# exchange flap kept a signature of its own: 2,074 "cancel failed" lines over 997 ids on
# 12/03 (3,283 on 11/19) filled the NEW list with one sentence. The id is masked first;
# the HTTP reason after it stays, so a 503 and a 500 are still two signatures.
_FP_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
# ...and the same id as the old template stored it ("<ID>-N-NfN-acN-cfNcNdNdN"): folded
# when the history is loaded (fold_signature_keys), so the stored keys collapse too
_FP_FOLDED_ID = re.compile(r"<ID>(?:-[0-9a-fN]+){4}(?![\w<])")


# WEATHER STATIONS (R-261215-08): the snow and precipitation readers name the station they
# failed on ("blend KBOS failed", "readings BOS failed"), one signature a station: 63 of
# 12/15's NEW lines were a handful of sentences. An audit of the 695 stored signatures
# found no other token with more than five variants once these and NBE's read <STN>.
_FP_STATION = re.compile(r"\b(blend|climate report|readings|NBE) (?!NB[A-Z]\b)[A-Z]{3,4}\b")


def _mask_ids(text: str) -> str:
    """`text` with every order id (a UUID) read as <ID>."""
    return _FP_UUID.sub("<ID>", text)


def fingerprint(msg: str) -> str:
    s = _mask_ids(msg)
    for rx, rep in _FP_SUBS:
        s = rx.sub(rep, s)
    return _FP_STATION.sub(r"\1 <STN>", s).strip()[:180]


# A NEW signature's line, for grouping its variants in section 6 (R-261203-06): an
# id-like run the masks above did not catch (8+ hex letters mixed with folded digits)
# reads <V>, so a new class of id still shows as one line with its count.
_SIG_HEXRUN = re.compile(r"(?<![\w<>])(?=[0-9a-fN]*N)(?=[0-9a-fN]*[a-f])[0-9a-fN]{8,}(?![\w<>])")


def sig_template(fp: str) -> str:
    return _SIG_HEXRUN.sub("<V>", _FP_FOLDED_ID.sub("<ID>", fp or ""))


def _bot_log_files(day: date) -> List[str]:
    s, _e = et_bounds(day)
    out = []
    for p in glob.glob(os.path.join(STATUS_DIR, "incentive-mm-*.log")):
        m = re.search(r"incentive-mm-(\d{4}-\d{2}-\d{2})\.log$", p)
        if not m:
            continue
        d = date.fromisoformat(m.group(1))
        if d > day + timedelta(days=1) or d < day - timedelta(days=7):
            continue
        try:
            if os.path.getmtime(p) < s:
                continue
        except OSError:
            continue
        out.append(p)
    return sorted(out)


def scan_bot_logs(days: List[date]) -> Dict[str, dict]:
    """One pass over the bot log files covering `days`: per ET day, Counter of
    fingerprints by severity, examples, starts/exits and traceback heads."""
    days = sorted(set(days))
    bounds = {d.isoformat(): et_bounds(d) for d in days}
    res = {iso: {"fp": Counter(), "sev": {}, "ex": {}, "span": {}, "starts": 0, "start_ts": [],
                 "exits": Counter(), "incident": []}
           for iso in bounds}
    files = sorted(set(p for d in days for p in _bot_log_files(d)))
    lo = min(b[0] for b in bounds.values())
    hi = max(b[1] for b in bounds.values())

    def bucket(ts):
        for iso, (a, b) in bounds.items():
            if a <= ts < b:
                return res[iso]
        return None

    for p in files:
        cur_ts = None
        tb_open = False
        try:
            fh = open(p, "rb")
        except OSError:
            continue
        with fh:
            for raw in fh:
                m = LOG_TS.match(raw)
                if m:
                    try:
                        cur_ts = datetime.strptime(m.group(1).decode() + " " + ":".join(
                            g.decode() for g in m.groups()[1:]), "%Y-%m-%d %H:%M:%S") \
                            .replace(tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        pass
                    tb_open = False
                if cur_ts is None or not (lo <= cur_ts < hi):
                    continue
                if raw.startswith(b"Traceback"):
                    tb_open = True
                    continue
                if tb_open and not m:
                    if raw[:1] in (b" ", b"\t"):
                        continue
                    tb_open = False
                    msg = raw.decode("utf-8", "replace").strip()
                    r = bucket(cur_ts)
                    if r is not None:
                        fp = "TRACEBACK " + fingerprint(msg)
                        r["fp"][fp] += 1
                        r["sev"][fp] = "TB"
                        r["ex"].setdefault(fp, msg[:300])
                        _sig_span(r, fp, cur_ts)
                    continue
                if not m:
                    continue
                body = raw[m.end():]
                sev = None
                if b" !! " in raw[:60] or body.lstrip().startswith(b"!!") or b"] !! " in body:
                    sev = "!!"
                elif b"ALERT [" in body:
                    sev = "ALERT"
                elif b"] ! " in body or body.startswith(b"! ") or b" ! " in body[:40]:
                    sev = "!"
                r = bucket(cur_ts)
                if r is None:
                    continue
                if b"kalshi account: key" in body:
                    r["starts"] += 1
                    r["start_ts"].append(cur_ts)
                # the lines the incident flags read (section 0): switch flips, the
                # HALT file, the wave list's size; capped, the HALT line repeats
                if len(r["incident"]) < INCIDENT_LINES_MAX and any(k in body for k in INCIDENT_MARKERS):
                    r["incident"].append((cur_ts, body.decode("utf-8", "replace").strip()[:300]))
                if b"clean exit" in body:
                    r["exits"]["clean exit (code change)"] += 1
                elif b"hard-exiting" in body:
                    r["exits"]["watchdog hard exit"] += 1
                elif b"=== done ===" in body:
                    r["exits"]["done"] += 1
                if sev is None:
                    continue
                msg = body.decode("utf-8", "replace").strip()
                if sev == "ALERT":
                    mm = re.search(r"ALERT \[([^\]]+)\]", msg)
                    fp = "ALERT [" + (mm.group(1) if mm else "?") + "] " + fingerprint(
                        msg[mm.end():] if mm else msg)[:80]
                else:
                    fp = fingerprint(msg)
                r["fp"][fp] += 1
                r["sev"][fp] = sev
                r["ex"].setdefault(fp, msg[:300])
                _sig_span(r, fp, cur_ts)
    return res


# WHEN IN THE DAY A SIGNATURE FIRED (R-261226-04's follow-up, Jack 2026-12-28: "Do 2-11").
# The lists gave a count for the ET day and nothing else. On 12/27 the resort snow fair's
# error read x41 and the review raised it as still firing after the fix of that morning; all
# 41 lines were before 06:50 ET, when the bot restarted onto the fix, and none came in the 17
# hours after. Each listed signature now carries its first and last time, how long the day ran
# on without it, and the bot starts since its last line. IMM_REVIEW_SIG_SPANS=0 drops it.
SIG_QUIET_H = 3.0           # say "none in the day's last N h" from this many hours


def _sig_span(r: dict, fp: str, ts: float) -> None:
    s = r["span"].setdefault(fp, [ts, ts])
    s[0], s[1] = min(s[0], ts), max(s[1], ts)


def signature_spans(day: date, r: dict, fps, now: Optional[float] = None) -> Dict[str, dict]:
    """{fp: {"first", "last", "quiet_h", "starts_after"}} for the day's signatures in `fps`:
    quiet_h runs from its last line to the day's end, or to now on a day still running."""
    if os.environ.get("IMM_REVIEW_SIG_SPANS", "1").strip() == "0":
        return {}
    end = min(et_bounds(day)[1], time.time() if now is None else now)
    out = {}
    for fp in fps:
        s = (r.get("span") or {}).get(fp)
        if s:
            out[fp] = {"first": s[0], "last": s[1], "quiet_h": round(max(0.0, end - s[1]) / 3600.0, 1),
                       "starts_after": sum(1 for t in r.get("start_ts") or [] if s[1] < t <= end)}
    return out


def _sig_when(lg: dict, fp: str) -> str:
    """' -- 00:05-06:50 ET; none in the day's last 17.2 h (5 bot starts since)' for a listed signature."""
    s = (lg.get("spans") or {}).get(fp)
    if not s:
        return ""
    hm = lambda t: datetime.fromtimestamp(t, ET).strftime("%H:%M")      # noqa: E731
    span = hm(s["first"]) if hm(s["first"]) == hm(s["last"]) else f"{hm(s['first'])}-{hm(s['last'])}"
    quiet = ""
    if _f(s.get("quiet_h")) >= SIG_QUIET_H:
        n = int(s.get("starts_after") or 0)
        quiet = (f"; none in the day's last {s['quiet_h']:g} h"
                 + (f" ({n} bot start{'' if n == 1 else 's'} since: check git log for a fix before raising it)" if n
                    else " (no bot start since)"))
    return f" -- {span} ET{quiet}"


def fold_signature_keys(db: dict) -> dict:
    """The stored history re-keyed by today's template, merging what now shares
    a key (per-day counts summed, first/last widened), so a template change
    does not mint one NEW and several Gone signatures for one class. Only the
    rules a stored key can still meet are re-run: the rest already did."""
    out: dict = {}
    for fp, rec in db.items():
        k = _FP_FOLDED_ID.sub("<ID>", _FP_CODE_LIST.sub("(...)", fp))      # R-261125-05, R-261203-06
        k = _FP_STATION.sub(r"\1 <STN>", k)                                # R-261215-08
        cur = out.get(k)
        if cur is None:
            out[k] = rec
            continue
        days = dict(cur.get("days") or {})
        for d, n in (rec.get("days") or {}).items():
            days[d] = int(days.get(d, 0)) + int(n)
        cur["days"] = days
        firsts = [x for x in (cur.get("first"), rec.get("first")) if x]
        lasts = [x for x in (cur.get("last"), rec.get("last")) if x]
        cur["first"] = min(firsts) if firsts else None
        cur["last"] = max(lasts) if lasts else None
        cur.setdefault("sev", rec.get("sev"))
        # the newer record's example wins (R-261208-06): its day, else its last day seen
        if rec.get("example") and (not cur.get("example") or _example_day(rec) > _example_day(cur)):
            cur["example"] = rec["example"]
            cur["example_day"] = _example_day(rec) or None
    return out


def _example_day(rec: dict) -> str:
    """The ET day a signature's stored example is from. Records stored before 12/09 have no
    example_day: their example is the first line ever seen, so it reads as their first day."""
    return rec.get("example_day") or rec.get("first") or ""


def update_signatures(scanned: Dict[str, dict]) -> dict:
    path = os.path.join(REVIEW_DIR, "error_signatures.json")
    db = fold_signature_keys(_load_json(path, {}) or {})
    for iso, r in scanned.items():
        for fp, n in r["fp"].items():
            rec = db.setdefault(fp, {"days": {}, "first": iso, "sev": r["sev"].get(fp),
                                     "example": r["ex"].get(fp), "example_day": iso})
            # the example is the newest day's line (R-261208-06, Jack 2026-12-09): kept from the
            # first day ever seen, a NEW signature's example was a month old on 12/08 and named a
            # series none of the day's 1,471 lines were on
            ex = r["ex"].get(fp)
            if ex and iso >= _example_day(rec):
                rec["example"], rec["example_day"] = ex, iso
            rec["days"][iso] = int(n)
            rec["first"] = min(rec.get("first") or iso, iso)
            rec["last"] = max(rec.get("last") or iso, iso)
    horizon = (date.today() - timedelta(days=90)).isoformat()
    for fp in list(db):
        db[fp]["days"] = {d: n for d, n in db[fp]["days"].items() if d >= horizon}
        if not db[fp]["days"]:
            del db[fp]
    _write_json(path, db)
    return db


SIG_NEW_GROUPS_SHOW = 10      # NEW lines shown in section 6, each with its variants counted


def classify_signatures(db: dict, day: date) -> dict:
    iso = day.isoformat()
    lo = (day - timedelta(days=14)).isoformat()
    new, spikes, top, gone = [], [], [], []
    for fp, rec in db.items():
        days = rec.get("days") or {}
        n = days.get(iso, 0)
        prior = [c for d, c in days.items() if lo <= d < iso]
        if n:
            top.append((fp, n, rec.get("sev")))
            if not prior:
                new.append({"fp": fp, "n": n, "sev": rec.get("sev"), "example": rec.get("example")})
            else:
                med = statistics.median(prior)
                if n >= max(5, 3 * med):
                    spikes.append({"fp": fp, "n": n, "median_14d": med, "sev": rec.get("sev")})
        elif prior and len(prior) >= 5 and max(days) < iso:
            gone.append({"fp": fp, "last": max(days), "days_seen_14d": len(prior)})
    sev_rank = {"TB": 0, "!!": 1, "ALERT": 2, "!": 3}
    top.sort(key=lambda x: (sev_rank.get(x[2], 9), -x[1]))
    new.sort(key=lambda x: (sev_rank.get(x["sev"], 9), -x["n"]))
    # every NEW signature grouped by its line (R-261203-06), before the list's cap: one row a
    # line, its most frequent variant shown, the rest counted
    groups: Dict[str, dict] = {}
    for x in new:
        g = groups.setdefault(sig_template(x["fp"]), {"template": sig_template(x["fp"]), "top": x,
                                                      "variants": 0, "n": 0})
        g["variants"] += 1
        g["n"] += x["n"]
    new_groups = sorted(groups.values(), key=lambda g: (sev_rank.get(g["top"]["sev"], 9), -g["n"]))
    return {"new": new[:25], "new_groups": new_groups[:SIG_NEW_GROUPS_SHOW],
            "new_groups_n": len(new_groups), "spikes": spikes[:15], "top": top[:30], "gone": gone[:15]}


def sec_system(day: date, bootstrap_days: int = 14, reruns: Optional[dict] = None) -> dict:
    """`reruns`: commit_test_pass's result when collect already ran it; None = run it here."""
    out: dict = {}
    iso = day.isoformat()
    sig_db = _load_json(os.path.join(REVIEW_DIR, "error_signatures.json"), {}) or {}
    have = {d for rec in sig_db.values() for d in (rec.get("days") or {})}
    # the day itself, plus any of the prior days the history lacks (all 14 on
    # the first run; a day the job missed afterwards)
    want = [day] + [day - timedelta(days=i) for i in range(1, bootstrap_days + 1)
                    if (day - timedelta(days=i)).isoformat() not in have]
    if len(want) > 1:
        out["signatures_backfilled_days"] = len(want) - 1
    scanned = scan_bot_logs(want)
    db = update_signatures(scanned)
    r = scanned[iso]
    sev_tot = Counter()
    for fp, n in r["fp"].items():
        sev_tot[r["sev"].get(fp)] += n
    out["log"] = {"files": [os.path.basename(p) for p in _bot_log_files(day)],
                  "by_severity": dict(sev_tot), "starts": r["starts"], "exits": dict(r["exits"]),
                  **classify_signatures(db, day)}
    lg = out["log"]
    listed = ([x[0] for x in lg["top"]] + [x["fp"] for x in lg["new"] + lg["spikes"]]
              + [g["top"]["fp"] for g in lg["new_groups"]])
    lg["spans"] = signature_spans(day, r, dict.fromkeys(listed))
    out["runs"] = config_runs(day)
    out["tasks"] = scheduled_tasks()
    out["task_logs"] = task_log_errors(day)
    out["health_alert"] = health_alert(day, r.get("start_ts") or [])
    out["sync"] = sync_status(day)
    out["git"] = git_state(task_scripts=(out["tasks"] or {}).get("scripts"))
    # the switch / HALT / wave-list lines and the bot's starts, for the flags (section 0)
    out["incidents_raw"] = {"lines": r.get("incident") or [], "starts": r.get("start_ts") or []}
    out["machine"] = machine_state(day)
    out["retention"] = retention_status()
    try:            # the runway needs both: what the folder writes and what retention gives back
        m = out["machine"]
        m.update(disk_runway(m, out["retention"], disk_history(m)))
    except Exception as e:      # never fail the system section over it
        out["machine"]["runway_error"] = f"{type(e).__name__}: {e}"
    try:            # the last clock-shift test sweep, one line beside retention's (R-261206-12)
        out["clock_sweep"] = clock_sweep_status()
    except Exception as e:      # never fail the system section over it
        out["clock_sweep"] = {"present": False, "error": f"{type(e).__name__}: {e}"}
    out.update(commit_test_pass(day) if reruns is None else reruns)
    try:
        out["remote_control"] = remote_control_status()
    except Exception as e:      # never fail the system section over it
        out["remote_control"] = {"present": False, "error": f"{type(e).__name__}: {e}"}
    return out


def retention_status(now: float = None) -> dict:
    """imm_log_retention's last run (R-261124-03) from retention/last_run.json,
    plus lifetime totals from its manifest. {"present": False} before the
    first run."""
    rdir = os.path.join(STATUS_DIR, "retention")
    lr = _load_json(os.path.join(rdir, "last_run.json"), None)
    if not isinstance(lr, dict):
        return {"present": False}
    now = time.time() if now is None else now
    ts = _ts_of(lr.get("ts"))
    out = {"present": True, "age_h": round((now - ts) / 3600.0, 1) if ts else None}
    for k in ("ts", "mode", "reason", "stopped", "cutoff_days", "candidates", "candidates_gb", "next_run",
              "next_run_gb", "compressed", "removed_plain", "plain_held", "in_gb", "freed_gb", "remaining",
              "remaining_gb", "held", "held_gb", "held_reasons", "skipped", "disk_free_gb"):
        out[k] = lr.get(k)
    out["failed"] = lr.get("failed") or []
    out["conflicts"] = lr.get("conflicts") or []
    files = restored = 0
    freed = fleet_freed = 0
    # what a .gz keeps, from the IMM's own files only: the runway model applies it to this
    # folder's day files, and the crypto fleet's logs (kind fleet_log, since 2026-11-30)
    # compress far better (gzip keeps 7-10% of them against ~15%)
    gz_in = gz_out = 0
    try:
        with open(os.path.join(rdir, "manifest.jsonl"), encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                act = r.get("action")
                fleet = r.get("kind") == "fleet_log"
                if act == "compressed":
                    files += 1
                    f = (r.get("size") or 0) - (r.get("gz_size") or 0)
                    freed += f
                    if fleet:
                        fleet_freed += f
                    else:
                        gz_in += r.get("size") or 0
                        gz_out += r.get("gz_size") or 0
                elif act == "removed_plain":
                    files += 1
                    freed += r.get("size") or 0
                    if fleet:
                        fleet_freed += r.get("size") or 0
                elif act == "restored":
                    restored += 1
    except OSError:
        pass
    out.update(lifetime_files=files, lifetime_freed_gb=round(freed / 1e9, 1), lifetime_restored=restored,
               lifetime_gz_ratio=round(gz_out / gz_in, 4) if gz_in > 0 else None,
               lifetime_fleet_freed_gb=round(fleet_freed / 1e9, 1))
    for k in ("fleet_candidates", "fleet_candidates_gb", "fleet_freed_gb", "fleet_idle_days"):
        out[k] = lr.get(k)
    return out


_SETLIKE = re.compile(r"^\s*(?:frozenset\(|set\(|tuple\()?\s*[\[{(](.*)[\]})]\s*\)?\s*$", re.S)
_QUOTED = re.compile(r"'([^']*)'|\"([^\"]*)\"")


def _set_items(v) -> Optional[List[str]]:
    """The items of a logged set/list/tuple repr ("frozenset({'B', 'A'})"),
    sorted, or None when the value is not one. Sets print in hash order, which
    changes from run to run, so raw reprs differ when nothing changed."""
    s = str(v) if v is not None else ""
    m = _SETLIKE.match(s)
    if not m or ("'" not in s and '"' not in s):
        return None
    return sorted(a or b for a, b in _QUOTED.findall(m.group(1)))


def config_runs(day: date) -> dict:
    s, e = et_bounds(day)
    rows = []
    for u in sorted(set(utc_dates(day) + [(day - timedelta(days=1)).isoformat()])):
        rows.extend(_iter_jsonl(os.path.join(STATUS_DIR, f"config_history_{u}.jsonl")))
    rows = sorted((r for r in rows if _ts_of(r.get("ts")) is not None), key=lambda r: _ts_of(r["ts"]))
    before = [r for r in rows if _ts_of(r["ts"]) < s]
    inside = [r for r in rows if s <= _ts_of(r["ts"]) < e]
    prev = before[-1] if before else None
    runs, changes = [], []
    for r in inside:
        runs.append({"at": et_str(_ts_of(r["ts"])), "run_id": r.get("run_id"),
                     "git_sha": r.get("git_sha"), "mode": r.get("mode")})
        if prev:
            a, b = prev.get("config") or {}, r.get("config") or {}
            for k in sorted(set(a) | set(b)):
                if k in ("IMM_HEARTBEAT_URL",) or a.get(k) == b.get(k):
                    continue
                ia, ib = _set_items(a.get(k)), _set_items(b.get(k))
                if ia is not None and ib is not None:
                    if ia == ib:
                        continue                  # same set, printed in another order
                    add, rem = sorted(set(ib) - set(ia)), sorted(set(ia) - set(ib))
                    old = ("-" + ",".join(rem))[:80] if rem else ""
                    new = ("+" + ",".join(add))[:80] if add else ""
                else:
                    old, new = str(a.get(k))[:80], str(b.get(k))[:80]
                changes.append({"at": et_str(_ts_of(r["ts"])), "key": k, "old": old, "new": new})
        prev = r
    return {"runs": runs, "env_changes": changes[:40]}


def _ps_json(script: str, timeout: int = 120):
    code, out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                     timeout=timeout)
    if code != 0:
        raise RuntimeError(out.strip()[-300:])
    txt = out.strip()
    if not txt:
        return []
    obj = json.loads(txt[txt.find("["):] if txt.lstrip().startswith("[") or "[" in txt[:3] else txt)
    return obj if isinstance(obj, list) else [obj]


TASKS_PS = (r"$ErrorActionPreference='SilentlyContinue'; "
            r"Get-ScheduledTask | Where-Object { $_.TaskName -like 'KL*' } | ForEach-Object { "
            r"$i = $_ | Get-ScheduledTaskInfo; [pscustomobject]@{ n=$_.TaskName; s=[string]$_.State; "
            r"l= if ($i.LastRunTime) { $i.LastRunTime.ToString('s') } else { '' }; "
            r"r=$i.LastTaskResult; x= if ($i.NextRunTime) { $i.NextRunTime.ToString('s') } else { '' }; "
            r"m=$i.NumberOfMissedRuns; "
            r"a=(($_.Actions | ForEach-Object { [string]$_.Execute + ' ' + [string]$_.Arguments }) -join ' ;; ') } } "
            r"| ConvertTo-Json -Compress")

# Where a failing task says why (R-261126-04). The 11/27 review filed the
# Remote Control check as a P3 "chronic 0x1": its own log said the claude
# login had been dead since 11/10, so the box had been unreachable from Jack's
# phone for 17 days. A task whose action redirects to a log (cmd /c ... >> "x.log")
# names it itself; these name theirs here (relative to run-logs; * = the newest).
TASK_LOG_HINTS = {
    "KL remote-control check": "remote-control/check-*.log",
    "KL remote-control": "remote-control/20??-??-??.log",      # the host, by launch date
}
_TASK_REDIRECT = re.compile(r'>>?\s*"?([A-Za-z]:\\[^"<>|]+?\.(?:log|txt))"?(?=\s|$|")')
_TASK_WHY = re.compile(r"FAILED|Traceback|[Ee]rror|DEAD|exited with|timed out|MISSING|refused|denied|"
                       r"[Nn]ot found|Exception|\bnot starting\b|past [A-Z_]+UNTIL")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _task_log(name: str, action: str) -> Optional[str]:
    m = _TASK_REDIRECT.search(action or "")
    if m:
        return m.group(1)
    hint = TASK_LOG_HINTS.get(name)
    if hint:
        files = glob.glob(os.path.join(RUN_LOGS, *hint.split("/")))
        if files:
            return max(files, key=lambda p: os.path.getmtime(p))
    return None


def _task_why(path: Optional[str]) -> Optional[str]:
    """The last line of a task's own log that says what went wrong (else its
    last line), from the log's last 64 KB; email addresses masked."""
    if not path:
        return None
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - 65536))
            lines = [x.strip() for x in fh.read().decode("utf-8", "replace").splitlines() if x.strip()]
    except OSError:
        return None
    if not lines:
        return None
    pick = next((x for x in reversed(lines) if _TASK_WHY.search(x)), lines[-1])
    return _EMAIL.sub("<email>", pick)[:240]


# Jack 2026-10-12: "i do want to use remote control when i dont have access to
# PC. ensure that im never in a position where i cant access". The hourly check
# (remote_control_check.ps1) logs the claude login's state. From 11/10 it said
# DEAD every hour, while the review's evidence showed only "KL remote-control
# check 0x1 (chronic)".
RC_DEAD_P1_HOURS = 6.0
_RC_LINE = re.compile(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})Z? (.*)")


def remote_control_status(max_days: int = 90, now: Optional[datetime] = None) -> dict:
    """The Remote Control host's claude login, from the hourly check's own logs
    (run-logs/remote-control/check-YYYY-MM-DD.log): the latest verdict, and
    since when it has held. The logs' stamps are LOCAL (ET) time despite their
    Z: PowerShell's {0:u} of Get-Date. A dead login means the box cannot be
    reached from Jack's phone, and only he can fix it, by running
    `claude auth login` on the PC."""
    files = sorted(glob.glob(os.path.join(RUN_LOGS, "remote-control", "check-*.log")))[-max_days:]
    if not files:
        return {"present": False}
    state = since = last_at = host = why = last_ok = None
    known = False                       # the current state's start is inside the window
    for f in files:
        try:
            fh = open(f, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                m = _RC_LINE.match(line.strip())
                if not m:
                    continue
                at, msg = m.groups()
                last_at = at
                if msg.startswith("login ok"):
                    if state != "ok":
                        since, known = at, state is not None
                    state, last_ok = "ok", at
                elif msg.startswith("login DEAD"):
                    if state != "dead":
                        since, known = at, state is not None
                    state, why = "dead", _EMAIL.sub("<email>", msg)[:200]
                elif msg.startswith("host up"):
                    host = "up"
                elif "no host process" in msg or "starting it" in msg or "restarting the task" in msg:
                    host = "down"
                elif "is Disabled" in msg:
                    host = "disabled"
    out = {"present": True, "login": state or "unknown", "since": since, "since_known": known,
           "last_check": last_at, "last_ok": last_ok, "host": host, "why": why if state == "dead" else None}
    if since:
        now = now or datetime.now(ET)
        try:
            age = now - datetime.strptime(since, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ET)
            out["hours"] = round(age.total_seconds() / 3600.0, 1)
        except ValueError:
            pass
    out["p1"] = state == "dead" and _f(out.get("hours")) >= RC_DEAD_P1_HOURS
    return out


def scheduled_tasks(today: Optional[str] = None) -> dict:
    try:
        tasks = _ps_json(TASKS_PS)
    except Exception as e:
        return {"error": f"task query failed: {e}"}
    today = today or datetime.now(ET).date().isoformat()
    prev = _load_json(os.path.join(REVIEW_DIR, "task_state.json"), {}) or {}
    failing, disabled, running = [], [], []
    now_state = {}
    for t in tasks:
        name, state, code = t.get("n"), t.get("s"), int(_f(t.get("r")))
        now_state[name] = {"s": state, "r": code, "l": t.get("l")}
        if state == "Disabled":
            disabled.append(name)
            continue
        if state == "Running":
            running.append(name)
            continue
        if code not in OK_TASK_CODES:
            p = prev.get(name) or {}
            chronic = bool(p) and int(_f(p.get("r"))) == code
            # the day first seen failing with this code, tracked from 11/27; a
            # streak already running then has no known start (None), not a wrong one
            since = (p.get("since") if chronic else today)
            now_state[name]["since"] = since
            log_path = _task_log(name, t.get("a") or "")
            failing.append({"task": name, "result": code, "hex": hex(code & 0xFFFFFFFF),
                            "last_run": t.get("l"), "chronic": chronic, "since": since,
                            "log": os.path.basename(log_path) if log_path else None,
                            "why": _task_why(log_path)})
    _write_json(os.path.join(REVIEW_DIR, "task_state.json"), now_state)
    imm = [n for n in now_state if re.search(r"imm|incentive|portfolio|sync|sms|remote|pvd|cheap", n, re.I)]
    out = {"count": len(tasks), "failing": failing, "disabled": sorted(disabled),
           "running": len(running), "imm_related": len(imm)}
    try:
        out["scripts"] = task_scripts([t for t in tasks if t.get("s") != "Disabled"])
    except Exception as e:      # noqa: BLE001 -- the task results above still stand
        out["scripts_error"] = f"{type(e).__name__}: {e}"
    return out


# The scripts the scheduled tasks run, so the uncommitted-code check can name
# the untracked ones (11/30: "KL imm dashboard serve" ran imm_dashboard_serve.py
# and "KL pvd relight-lift w1111-elec2028" pvd_relight_lift.py, neither in git;
# the check only looked for untracked modules that changed files import).
_TASK_SCRIPT_RX = re.compile(r'([A-Za-z]:\\[^"<>|*?\r\n]+?\.(?:py|ps1|cmd|bat))(?=["\s]|$)', re.I)
_WRAPPED_PY_RX = re.compile(r"(?<![\w.-])([A-Za-z0-9_][A-Za-z0-9_.-]*\.py)\b")    # "$Repo\x.py" counts


def task_scripts(tasks: List[dict], repo: Optional[str] = None) -> List[dict]:
    """Each repo script a task runs: named in its action (an absolute path in
    the repo), or one level down, a .py named by a .ps1 / .cmd / .bat wrapper
    of the repo. [{"task", "script" (repo-relative, /), "via" (the wrapper or
    None)}], one row per task and script."""
    repo = repo or LIVE_REPO
    root = os.path.normcase(os.path.normpath(repo))
    out, seen = [], set()

    def add(task, rel, via):
        if (task, rel) not in seen:
            seen.add((task, rel))
            out.append({"task": task, "script": rel, "via": via})
    for t in tasks or []:
        name = t.get("n") or "?"
        for m in _TASK_SCRIPT_RX.finditer(t.get("a") or ""):
            p = os.path.normpath(m.group(1))
            if not os.path.normcase(p).startswith(root + os.sep):
                continue
            rel = os.path.relpath(p, repo).replace(os.sep, "/")
            add(name, rel, None)
            if rel.lower().endswith((".ps1", ".cmd", ".bat")):
                try:
                    with open(p, encoding="utf-8", errors="replace") as fh:
                        txt = fh.read(400_000)
                except OSError:
                    continue
                for py in sorted(set(_WRAPPED_PY_RX.findall(txt))):
                    if os.path.isfile(os.path.join(repo, py)):
                        add(name, py, rel)
    return out


_DATE_IN_LINE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def task_log_errors(day: date) -> List[dict]:
    keep = {day.isoformat(), (day + timedelta(days=1)).isoformat()}
    out = []
    for label, rel in TASK_LOGS:
        path = os.path.join(RUN_LOGS, *rel.split("/"))
        try:
            size = os.path.getsize(path)
            with open(path, "rb") as fh:
                fh.seek(max(0, size - 400_000))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        cur = None
        hits: Counter = Counter()
        first = {}
        for line in text.splitlines():
            m = _DATE_IN_LINE.search(line[:30])
            if m:
                cur = m.group(1)
            if cur not in keep or not TASK_LOG_ERR.search(line):
                continue
            fp = fingerprint(_DATE_IN_LINE.sub("", line, count=1))[:140]
            hits[fp] += 1
            first.setdefault(fp, line.strip()[:240])
        if hits:
            out.append({"task": label, "log": rel,
                        "lines": [{"n": n, "line": first[fp]} for fp, n in hits.most_common(5)]})
    return out


def health_alert(day: date, starts: Optional[List[float]] = None) -> dict:
    """DOWN / recovered lines in the day; a DOWN within 10 min of a bot process
    start (a deploy restart) is counted apart, since the bot was only relaunching."""
    s, e = et_bounds(day)
    starts = starts or []
    path = os.path.join(STATUS_DIR, "health-alert.log")
    downs, recov, at_restart = [], 0, 0
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            fh.seek(max(0, size - 3_000_000))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return {"error": "health-alert.log unreadable"}
    for line in text.splitlines():
        if "[IMM-HEALTH]" not in line or ("DOWN" not in line and "recovered" not in line):
            continue
        m = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})Z", line)
        if not m:
            continue
        ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
        if not (s <= ts < e):
            continue
        if "recovered" in line:
            recov += 1
        else:
            if any(-600 <= st - ts <= 600 for st in starts):
                at_restart += 1
            downs.append(et_str(ts) + " " + re.sub(r"[^\x20-\x7e]+", "-", line[m.end():]).strip()[:120])
    return {"down_lines": len(downs), "within_10min_of_restart": at_restart, "recovered": recov,
            "bot_starts": len(starts), "examples": downs[:8]}


def sync_status(day: date) -> dict:
    path = os.path.join(RUN_LOGS, "sync-kl-main.log")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = [l.rstrip("\n").lstrip("\ufeff") for l in fh]
    except OSError:
        return {"error": "sync-kl-main.log unreadable"}
    runs = {}
    for l in lines:
        m = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) (.*)", l)
        if not m:
            continue
        st = runs.setdefault(m.group(1), {"fail": False, "msg": ""})
        if m.group(2).startswith("!"):
            st["fail"] = True
            st["msg"] = st["msg"] or m.group(2)[:160]
    keys = sorted(runs)
    last_ok = next((k for k in reversed(keys) if not runs[k]["fail"]), None)
    streak = 0
    for k in reversed(keys):
        if runs[k]["fail"]:
            streak += 1
        else:
            break
    d0 = day.isoformat()
    in_day = [k for k in keys if k.startswith(d0)]
    return {"last_run": keys[-1] if keys else None, "last_success": last_ok,
            "failure_streak": streak, "last_failure_msg": runs[keys[-1]]["msg"] if streak else "",
            "runs_in_day": len(in_day), "fails_in_day": sum(1 for k in in_day if runs[k]["fail"])}


# Uncommitted code the box runs (Jack 2026-11-29: "these should be flagged,
# fix the root issue of why they werent flagged"). The 11/28 pack listed 37
# modified files, ~1,050 lines, and raised 3: the rule hid any edit under 24h
# old as "a session at work". But incentive_mm.py redeploys itself on every
# save, so a dirty copy IS the running bot: code no commit holds, which the
# change registry (it reads commits) cannot measure, a revert cannot undo, and
# the ff-only sync or another session's checkout can lose. Age decides who
# commits it, never whether it is reported.
BOT_ENTRY = ("incentive_mm.py", "run_incentive_mm.ps1")
CODE_EXT = (".py", ".ps1", ".cmd", ".bat", ".js")
_CODE_IMPORT_RX = re.compile(r"^[ \t]*(?:from[ \t]+([A-Za-z_]\w*)[\w.]*[ \t]+import\b|import[ \t]+([A-Za-z_]\w*))"
                        r"|import_module\(\s*['\"]([A-Za-z_]\w*)", re.M)
UNCOMMITTED_BOT_P1_H = 6.0       # the running bot's code differs from git this long: P1


def _local_imports(path: str) -> set:
    """Top-level module names a Python file imports (statements and
    importlib.import_module strings); empty when unreadable."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            txt = fh.read()
    except OSError:
        return set()
    return {next(g for g in m if g) for m in _CODE_IMPORT_RX.findall(txt)}


def uncommitted_code(dirty: List[Tuple[str, str, Optional[float]]], untracked: List[str],
                     numstat: Dict[str, Tuple[int, int]], hunks: Optional[Dict[str, dict]] = None,
                     task_scripts: Optional[List[dict]] = None) -> dict:
    """Every modified code file in the live tree, whatever its age: "bot" (the
    bot's source, its launcher, or a local module the bot imports), "code"
    (any other script a task runs) or "test"; with its age and +/- lines. Plus
    the untracked modules that this code imports, with their untracked tests:
    a commit of the changed files alone would not run. Plus the untracked
    scripts the scheduled tasks run (`task_scripts`, from scheduled_tasks).

    A file's age comes from its hunks when `hunks` has it (hunk_ages):
    `oldest_h` is how long its oldest uncommitted change has run, `age_h`
    the time since its newest. Without them, the file's mtime -- which a
    commit landed past the dirty tree rewrites: on 11/30 it called
    incentive_mm.py's 11/26-11/29 changes 6 hours old."""
    try:
        bmods = set(bot_modules())      # transitive, as the change registry reads them
    except Exception:                   # noqa: BLE001 -- the entry files still count
        bmods = set()
    bot = set(BOT_ENTRY) | bmods
    rows = []
    for st, p, age in dirty:
        if not p.endswith(CODE_EXT) or " -> " in p:
            continue
        base = os.path.basename(p)
        kind = "bot" if p in bot else ("test" if base.startswith("test_") else "code")
        add, dele = numstat.get(p, (0, 0))
        h = (hunks or {}).get(p) or {}
        newest, oldest = h.get("newest_h", age), h.get("oldest_h", age)
        rows.append({"path": p, "status": st, "kind": kind, "age_h": None if newest is None else round(newest, 1),
                     "oldest_h": None if oldest is None else round(oldest, 1), "hunks": h.get("hunks"),
                     "add": add, "del": dele})
    order = {"bot": 0, "code": 1, "test": 2}
    rows.sort(key=lambda r: (order[r["kind"]], -(r["add"] + r["del"])))
    unt = set(untracked)
    mods = {os.path.splitext(p)[0]: p for p in untracked if p.endswith(".py") and "/" not in p}
    users: Dict[str, List[str]] = defaultdict(list)
    if mods:
        for m, p in mods.items():
            if p in bmods:
                users[m].append("incentive_mm.py")
        for r in rows:
            if r["path"].endswith(".py") and r["path"] != "incentive_mm.py":
                for m in _local_imports(os.path.join(LIVE_REPO, r["path"])) & set(mods):
                    users[m].append(r["path"])
    imported = [{"path": mods[m], "by_bot": "incentive_mm.py" in v, "imported_by": len(v),
                 "examples": sorted(v)[:3], "tests": [t for t in (f"test_{m}.py",) if t in unt]}
                for m, v in sorted(users.items())]
    scripts: Dict[str, dict] = {}
    for s in task_scripts or []:
        if s.get("script") in unt:
            e = scripts.setdefault(s["script"], {"path": s["script"], "tasks": [], "via": s.get("via")})
            if s.get("task") not in e["tasks"]:
                e["tasks"].append(s.get("task"))
    bot_rows = [r for r in rows if r["kind"] == "bot"]
    return {"files": rows[:60], "n": len(rows), "lines": sum(r["add"] + r["del"] for r in rows),
            "by_kind": dict(Counter(r["kind"] for r in rows)), "bot": bot_rows,
            "bot_oldest_h": max((r["oldest_h"] for r in bot_rows if r["oldest_h"] is not None), default=None),
            "untracked_imported": imported,
            "untracked_task_scripts": [scripts[k] for k in sorted(scripts)]}


# Hunk ages (11/30). A file's mtime is the wrong clock for uncommitted code: a
# commit landed past the dirty tree (git apply --cached, then git apply)
# rewrites the file, so its mtime is the landing's, not the edit's. Each
# collect fingerprints the uncommitted hunks of `git diff -U0` -- their
# removed and added lines, not their line numbers, so a hunk keeps its
# fingerprint when an edit above it shifts it -- and keeps the first time it
# saw each in REVIEW_DIR/uncommitted_hunks.json.
HUNKS_STATE = "uncommitted_hunks.json"
_HUNK_MIN_CHARS = 20        # a backup dates a hunk only with this much text: a blank line matches anywhere


def diff_hunks(diff_text: str) -> Dict[str, List[Tuple[str, List[str], List[str]]]]:
    """path -> [(fingerprint, removed lines, added lines)] for each hunk of a
    unified diff, at any context (context lines are left out)."""
    out: Dict[str, List[Tuple[str, List[str], List[str]]]] = defaultdict(list)
    path: Optional[str] = None
    cur: Optional[Tuple[List[str], List[str]]] = None

    def close():
        if path and cur is not None and (cur[0] or cur[1]):
            key = path + "\x00" + "\n".join(cur[0]) + "\x00" + "\n".join(cur[1])
            out[path].append((hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:16], cur[0], cur[1]))
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            close()
            path, cur = None, None
        elif cur is None:                   # a file's header, before its first hunk
            if line.startswith("+++ "):
                p = line[4:].strip().strip('"')
                path = p[2:] if p.startswith("b/") else (None if p == "/dev/null" else p)
            elif line.startswith("@@") and path:
                cur = ([], [])
        elif line.startswith("@@"):
            close()
            cur = ([], [])
        elif line.startswith("-"):
            cur[0].append(line[1:].rstrip())
        elif line.startswith("+"):
            cur[1].append(line[1:].rstrip())
    close()
    return dict(out)


def hunk_backups(base: Optional[str] = None) -> List[Tuple[float, Dict[str, Tuple[str, str]]]]:
    """The diffs saved under REVIEW_DIR/uncommitted_backups (*.diff, *.patch;
    the 11/25 and 11/28 commit passes wrote them), oldest first, each as (its
    mtime, path -> (removed text, added text)): a hunk one of them already
    held was live at least since then."""
    base = base or os.path.join(REVIEW_DIR, "uncommitted_backups")
    out = []
    for p in glob.glob(os.path.join(base, "**", "*"), recursive=True):
        if not p.endswith((".diff", ".patch")) or not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
            mt = os.path.getmtime(p)
        except OSError:
            continue
        idx = {path: ("\n" + "\n".join(l for h in hs for l in h[1]) + "\n",
                      "\n" + "\n".join(l for h in hs for l in h[2]) + "\n")
               for path, hs in diff_hunks(txt).items()}
        out.append((mt, idx))
    out.sort(key=lambda x: x[0])
    return out


def hunk_ages(hunks: Dict[str, List[Tuple[str, List[str], List[str]]]], state: Dict[str, dict], now: float,
              mtimes: Dict[str, float], backups: Iterable[Tuple[float, Dict[str, Tuple[str, str]]]] = ()
              ) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    """(per file {oldest_h, newest_h, hunks}, the state to save). A hunk keeps
    the first time a collect saw it (`state`: fingerprint -> {path,
    first_seen}). One seen for the first time is dated by the oldest backup
    that already held it, else by its file's mtime: the latest it can have
    been made, so a first sighting never makes code look older than it is.
    The saved state holds only today's hunks: a committed or reverted one
    drops out."""
    backups = list(backups)
    per: Dict[str, dict] = {}
    new_state: Dict[str, dict] = {}
    for path, hs in hunks.items():
        firsts = []
        for fp, rem, add in hs:
            old = (state.get(fp) or {}).get("first_seen")
            if old is not None:
                first = _f(old)
            else:
                first = mtimes.get(path, now)
                blk = add if add else rem
                if sum(len(x.strip()) for x in blk) >= _HUNK_MIN_CHARS:
                    text = "\n" + "\n".join(blk) + "\n"
                    for mt, idx in backups:                 # oldest first
                        pair = idx.get(path)
                        if pair and text in (pair[1] if add else pair[0]):
                            first = min(first, mt)
                            break
            first = min(first, now)
            new_state[fp] = {"path": path, "first_seen": round(first, 1)}
            firsts.append(first)
        if firsts:
            per[path] = {"oldest_h": round((now - min(firsts)) / 3600.0, 1),
                         "newest_h": round((now - max(firsts)) / 3600.0, 1), "hunks": len(firsts)}
    return per, new_state


def _age_note(p: str, a: Optional[float], hunks: Dict[str, dict]) -> str:
    h = hunks.get(p)
    if h:
        if h["hunks"] == 1 or abs(h["oldest_h"] - h["newest_h"]) < 1:
            return f"changed {h['newest_h']:.0f}h ago"
        return f"oldest change {h['oldest_h']:.0f}h, newest {h['newest_h']:.0f}h, {h['hunks']} hunks"
    return f"{'?' if a is None else f'{a:.0f}h'} old by mtime"


def git_state(task_scripts: Optional[List[dict]] = None) -> dict:
    out: dict = {}
    code, br = _git("rev-parse", "--abbrev-ref", "HEAD")
    out["branch"] = br.strip() if code == 0 else None
    code, head = _git("rev-parse", "--short", "HEAD")
    out["head"] = head.strip() if code == 0 else None
    code, ab = _git("rev-list", "--left-right", "--count", "HEAD...origin/main")
    if code == 0 and ab.split():
        a, b = ab.split()[:2]
        out["ahead"], out["behind"] = int(a), int(b)
    code, unp = _git("log", "--format=%h %ad %s", "--date=format:%m-%d %H:%M", "origin/main..HEAD")
    out["unpushed"] = [l[:110] for l in unp.splitlines() if l.strip()][:20] if code == 0 else []
    code, st = _git("status", "--porcelain=v1")
    dirty, untracked = [], []
    if code == 0:
        for l in st.splitlines():
            if not l.strip():
                continue
            path = l[3:].strip().strip('"')
            if l.startswith("??"):
                if not path.startswith(("run-logs/", "__pycache__")) and not path.endswith(".pyc"):
                    untracked.append(path)
            else:
                try:
                    age_h = (time.time() - os.path.getmtime(os.path.join(LIVE_REPO, path))) / 3600.0
                except OSError:
                    age_h = None
                dirty.append((l[:2].strip(), path, age_h))
    # each code file's age from its hunks, not its mtime (hunk_ages above)
    hunks: Dict[str, dict] = {}
    code, d0 = _git("diff", "-U0", "--no-color", "--no-ext-diff")
    if code == 0:
        try:
            hk = {p: v for p, v in diff_hunks(d0).items() if p.endswith(CODE_EXT)}
            mt = {}
            for p in hk:
                try:
                    mt[p] = os.path.getmtime(os.path.join(LIVE_REPO, p))
                except OSError:
                    pass
            spath = os.path.join(REVIEW_DIR, HUNKS_STATE)
            prev = _load_json(spath, {}) or {}
            hunks, new_state = hunk_ages(hk, prev.get("hunks") or {}, time.time(), mt, hunk_backups())
            _write_json(spath, {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "hunks": new_state})
        except Exception as e:          # noqa: BLE001 -- the mtime ages still stand
            out["hunks_error"] = f"{type(e).__name__}: {e}"
    # an edit hours old is most likely a session at work (leave the COMMIT to
    # them); one untouched for a day is a forgotten commit the sync can clobber.
    # Either way it is REPORTED: uncommitted_code below, a collector flag.
    out["dirty_tracked"] = [f"{s} {p} ({_age_note(p, a, hunks)})" for s, p, a in dirty[:40]]
    out["dirty_stale_24h"] = [f"{s} {p}" for s, p, a in dirty
                              if (hunks[p]["newest_h"] if p in hunks else a) is not None
                              and (hunks[p]["newest_h"] if p in hunks else a) >= 24]
    out["dirty_count"] = len(dirty)
    out["untracked_count"] = len(untracked)
    numstat: Dict[str, Tuple[int, int]] = {}
    code, ns = _git("diff", "--numstat")
    if code == 0:
        for l in ns.splitlines():
            parts = l.split("\t")
            if len(parts) == 3:
                numstat[parts[2].strip()] = (int(parts[0]) if parts[0].isdigit() else 0,
                                             int(parts[1]) if parts[1].isdigit() else 0)
    out["uncommitted_code"] = uncommitted_code(dirty, untracked, numstat, hunks=hunks, task_scripts=task_scripts)
    code, wt = _git("worktree", "list", "--porcelain")
    paths = [l[9:].strip() for l in wt.splitlines() if l.startswith("worktree ")] if code == 0 else []
    out["worktrees"] = len(paths)
    out["worktrees_missing"] = sum(1 for p in paths if not os.path.isdir(p))
    return out


_ILR = None


def _retention_day(name: str) -> Optional[str]:
    """The day in a top-level file's name when imm_log_retention compresses
    that file (an ALLOW sink, still plain, or a bot log), else None."""
    global _ILR
    if _ILR is None:
        try:
            import imm_log_retention
            _ILR = imm_log_retention
        except Exception:                   # noqa: BLE001 -- no runway model then
            _ILR = False
    if not _ILR:
        return None
    m = _ILR._DAY_RX.match(name)
    if m and _ILR.ALLOW.get(m.group(1)) == m.group(3):
        return m.group(2)
    b = _ILR._BOT_RX.match(name)
    return b.group(1) if b else None


def machine_state(day: date) -> dict:
    out: dict = {}
    try:
        du = shutil.disk_usage(STATUS_DIR)
        out["disk_free_gb"] = round(du.free / 1e9, 1)
        out["disk_total_gb"] = round(du.total / 1e9, 1)
    except OSError:
        pass
    total = 0
    per_day = defaultdict(int)
    plain_by_day = defaultdict(int)     # what retention will compress, by the day in the name (disk_runway)
    recent = {(day - timedelta(days=i)).isoformat() for i in range(7)}
    tmp_files = []
    for root, _dirs, files in os.walk(STATUS_DIR):
        if os.path.normpath(root).startswith(os.path.normpath(REVIEW_DIR)):
            continue
        top = os.path.normpath(root) == os.path.normpath(STATUS_DIR)
        for n in files:
            p = os.path.join(root, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            total += st.st_size
            m = re.search(r"(\d{4}-\d{2}-\d{2})", n)
            if m and m.group(1) in recent:
                per_day[m.group(1)] += st.st_size
            if top:
                rd = _retention_day(n)
                if rd:
                    plain_by_day[rd] += st.st_size
            if n.endswith(".tmp") and root == STATUS_DIR or n.endswith(".html.tmp"):
                if time.time() - st.st_mtime > 900:
                    tmp_files.append(n)
    out["status_dir_gb"] = round(total / 1e9, 1)
    growth = sorted(per_day.values())
    if growth:
        med = growth[len(growth) // 2]
        # GROSS: what the folder writes a day, before retention gives any back.
        # Free space over this was the runway until 11/30 ("53 days"); now
        # disk_runway models it, and this stays as its input
        out["growth_gb_day"] = round(med / 1e9, 2)
        if med > 0 and "disk_free_gb" in out:
            out["days_to_full_gross"] = round(out["disk_free_gb"] / (med / 1e9), 0)
    comp = sorted(plain_by_day.get(d, 0) for d in recent)
    out["compressible_gb_day"] = round(comp[len(comp) // 2] / 1e9, 3) if comp else 0.0
    out["compressible_gb_by_day"] = {d: round(v / 1e9, 3) for d, v in sorted(plain_by_day.items())}
    out["stale_tmp"] = tmp_files[:10]
    tok = os.path.join(os.path.expanduser("~"), ".claude", "imm-research-token.txt")
    try:
        out["token_age_days"] = round((time.time() - os.path.getmtime(tok)) / 86400.0, 0)
    except OSError:
        out["token_age_days"] = None
    summ = _load_json(os.path.join(DASH_DIR, "imm_dashboard_summary.json"), {}) or {}
    if summ.get("generated"):
        out["dashboard_age_min"] = round((time.time() - _f(summ["generated"])) / 60.0, 0)
    st = _load_json(os.path.join(STATUS_DIR, "status_incentive_mm.json"), {}) or {}
    if st.get("updated_at"):
        out["status_age_min"] = round((time.time() - (_ts_of(st["updated_at"]) or 0)) / 60.0, 1)
    mem = ((st.get("power") or {}).get("memory") if isinstance(st.get("power"), dict) else None)
    if mem:
        out["memory"] = mem
    return out


# The disk runway (11/30). Until then the machine line divided free space by
# what run-logs/incentive-mm WRITES a day (the median size of the files dated
# in the last 7 days) and called it "53 days to full", P1. It left out two
# things. What retention gives back each night: about 85% of the day that
# passes its 35-day cutoff, 1.1-1.4 GB a night as late-October days aged out.
# And the rest of the disk: from 11/24 to 11/29 C: outside the folder grew
# ~4 GB, with single days moving -6 to +4 GB. Disk free measured each morning
# (evidence.json): 110.9 108.7 111.5 123.8 128.3 129.2 GB.
RUNWAY_HISTORY_DAYS = 8
RUNWAY_HORIZON_DAYS = 365


def disk_history(machine: dict, now: Optional[float] = None,
                 days: int = RUNWAY_HISTORY_DAYS) -> List[Tuple[float, float, float, float]]:
    """(ts, disk free, disk total, run-logs/incentive-mm) in GB at each
    collect of the last `days` days -- every evidence.json's "generated" and
    system.machine, wherever its day folder -- plus this collect's `machine`,
    oldest first."""
    now = time.time() if now is None else now
    keys = ("disk_free_gb", "disk_total_gb", "status_dir_gb")
    pts: Dict[int, Tuple[float, float, float, float]] = {}
    try:
        names = sorted(n for n in os.listdir(REVIEW_DIR) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", n))
    except OSError:
        names = []
    for n in names[-(days + 3):]:
        ev = _load_json(os.path.join(REVIEW_DIR, n, "evidence.json"), None)
        if not isinstance(ev, dict):
            continue
        m = (ev.get("system") or {}).get("machine") or {}
        ts = _f(ev.get("generated"))
        if ts and 0 <= now - ts <= days * 86400 and all(m.get(k) is not None for k in keys):
            pts[int(ts)] = (ts, _f(m["disk_free_gb"]), _f(m["disk_total_gb"]), _f(m["status_dir_gb"]))
    if all(machine.get(k) is not None for k in keys):
        pts[int(now)] = (now, _f(machine["disk_free_gb"]), _f(machine["disk_total_gb"]),
                         _f(machine["status_dir_gb"]))
    return [pts[k] for k in sorted(pts)]


def _slope_per_day(pts: List[Tuple[float, float]]) -> Optional[float]:
    """Least-squares slope per day of (epoch seconds, value) points; None
    with fewer than 3 points or under 2 days between the first and last."""
    if len(pts) < 3:
        return None
    xs = [p[0] / 86400.0 for p in pts]
    ys = [p[1] for p in pts]
    if max(xs) - min(xs) < 2.0:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx


def disk_runway(machine: dict, retention: dict, history: List[Tuple[float, float, float, float]],
                today_utc: Optional[date] = None) -> dict:
    """Days until the disk is full, MODELLED forward one night at a time. Night
    k's retention run takes the files dated up to today + k - cutoff - 1 (its
    rule: older than `cutoff_days` by name). So each day:
      the folder nets   the gross writes (machine growth_gb_day, today's rate)
                        - (1 - the gz ratio) x the plain bytes of the day its
                        run takes: on disk now for the next `cutoff` nights,
                        then the recent compressible median; night 1 also
                        takes any backlog already past the cutoff
      the rest of C:    the least-squares slope of total - free - folder over
                        the history, counted only when it grows
    Returns the fields the machine line shows; days_to_full None means more
    than a year. Writes are held at today's rate: a wave that doubles them
    shortens this, and the next morning's collect says so."""
    free, gross = machine.get("disk_free_gb"), machine.get("growth_gb_day")
    if free is None or gross is None:
        return {}
    today_utc = today_utc or datetime.now(timezone.utc).date()
    retention = retention or {}
    cutoff = int(_f(retention.get("cutoff_days")) or 35)
    ratio = _f(retention.get("lifetime_gz_ratio"), 0.15)
    if not 0.0 < ratio < 1.0:
        ratio = 0.15
    plain = {}
    for d, v in (machine.get("compressible_gb_by_day") or {}).items():
        try:
            plain[date.fromisoformat(d)] = _f(v)
        except ValueError:
            continue
    comp = _f(machine.get("compressible_gb_day"))
    other = _slope_per_day([(ts, tot - fr - dr) for ts, fr, tot, dr in history])
    left = _f(free)
    nets: List[float] = []
    days = None
    for k in range(1, RUNWAY_HORIZON_DAYS + 1):
        last = today_utc + timedelta(days=k - cutoff - 1)       # the newest day night k's run takes
        if k == 1:
            aging = sum(v for d, v in plain.items() if d <= last)
        elif last <= today_utc:
            aging = plain.get(last, 0.0)
        else:
            aging = comp
        net = _f(gross) - (1.0 - ratio) * aging
        nets.append(net)
        left -= net + max(other or 0.0, 0.0)
        if left <= 0:
            days = k
            break
    span = (history[-1][0] - history[0][0]) / 86400.0 if len(history) > 1 else 0.0
    return {"days_to_full": days, "runway_basis": "modelled", "cutoff_days": cutoff, "gz_ratio": round(ratio, 3),
            "folder_net_gb_day_7d": round(sum(nets[:7]) / len(nets[:7]), 2),
            "folder_net_gb_day_steady": round(_f(gross) - (1.0 - ratio) * comp, 2),
            "other_gb_day": None if other is None else round(other, 2),
            "other_points": len(history), "other_span_days": round(span, 1)}


def _runway_text(m: dict) -> str:
    """The machine line's runway clause."""
    if m.get("runway_error"):
        return (f"runway model FAILED ({m['runway_error']}); the folder writes {m.get('growth_gb_day')} GB/day "
                f"gross, before retention")
    if m.get("folder_net_gb_day_7d") is None:
        return (f"run-logs/incentive-mm writes {m.get('growth_gb_day')} GB/day gross (no runway model: "
                f"~{m.get('days_to_full_gross')} days at that rate, with nothing given back)")
    days = m.get("days_to_full")
    head = "over a year to full" if days is None else f"~{days:.0f} days to full"
    other = m.get("other_gb_day")
    rest = (f"the rest of C: {other:+.2f} GB/day over {m.get('other_points')} collects in "
            f"{m.get('other_span_days')} days (least squares, noisy; counted only when it grows)"
            if other is not None else
            f"the rest of C: not known yet ({m.get('other_points', 0)} collects; it needs 3 over 2+ days)")
    return (f"{head} (MODELLED: run-logs/incentive-mm writes {m.get('growth_gb_day')} GB/day; retention gives "
            f"back {1 - _f(m.get('gz_ratio'), 0.15):.0%} of each day once it is {m.get('cutoff_days')} days old, so "
            f"the folder nets {m['folder_net_gb_day_7d']:+.2f} GB/day over the next week and "
            f"{m['folder_net_gb_day_steady']:+.2f} once today's volumes reach the cutoff; {rest})")


# ---------------------------------------------------------------------------
# 7. Data health
# ---------------------------------------------------------------------------

SINK_NOISE_FLOOR_BYTES = 500_000      # usual day under 0.5 MB: event-driven, size is not health
_SINK_FILE = re.compile(r"([a-z][a-z0-9_]*?)_(\d{4}-\d{2}-\d{2})(?:_[A-Za-z0-9.]+)?\.(?:jsonl|csv)$")

# Sinks the bot writes only when an event happens, each with the bot-log line it
# writes beside every such row: (literal to find, regex the line must match,
# what the event is). R-261126-06: ws_cand was called MISSING for 11/26, a day
# with no candidate-breaker trip in the log; it wrote 7 rows for 11/27's 7 trips.
# A missing file is a broken sink only when the bot logged events it never
# wrote, so a day without the file is "quiet" when the log has none. The
# startup banners ("candidate breaker (2026-11-15): on -- ...") don't count.
EVENT_SINK_MARKERS = {
    "ws_cand": (b"candidate breaker (", re.compile(rb"candidate breaker \((?:on|dry)\): "),
                "candidate-breaker trips"),
    "ws_group": (b"group breaker (", re.compile(rb"group breaker \((?:on|dry)\): "),
                 "group-breaker trips"),
    "ws_sweep": (b"sweep breaker (", re.compile(rb"sweep breaker \((?:on|dry|control|exempt)\): "),
                 "sweep-breaker trips"),
    # the fair hold pull (an episode sink: one row a pull, each logged as "fair hold pull: <u>
    # (<why>) -> ..."). 12/07 read it MISSING on a day with no fair hold (the review's data note)
    "fair_hold": (b"fair hold pull: ", re.compile(rb"\bfair hold pull: \S"), "fair-hold pulls"),
    # a rung re-priced past its siblings' bound (R-261223-08): "twin check <T> bid: 46c -> 44c -- ...";
    # not the start banner, "<T>: clear", nor the exempt cheap rung's line, which write no row
    "twin_check": (b"twin check", re.compile(rb"\btwin check(?: \(\w+\))? \S+ (?:bid|ask): \S+ -> "),
                   "twin-check re-prices"),
    # written once a run, at its start (R-261213-10, R-261224-01): a UTC day with no start has no file
    "config_history": (b"=== incentive_mm_v", re.compile(rb"=== incentive_mm_v\S+ run="), "bot starts"),
}
# Sinks a start writes a full set of, on top of the day's changes (R-261213-10): on a UTC day with no
# start they read LOW with every row written. The status stands; the row says so.
START_SIZED_SINKS = ("floor_state", "selection_events")

# ACTIVITY SINKS (R-261127-04): sinks whose size follows the day's activity, not
# their health. On 11/27 three read as broken and all three were quiet:
# ca_shadow wrote no file because no Carbon Arc market was managed all day,
# heightened fell 99% because 15,896 of 11/26's 16,111 rows were one rain
# event's resting orders (its trips, the thing it exists for, read 6), and
# ws_stale's bytes follow how long orders rest. When the byte rule calls one of
# these LOW or MISSING, its own activity decides instead: "quiet", with the
# count, when there was nothing to write (or it wrote what there was); the
# flag stays when the activity says it should have written and did not.
ACTIVITY_SINKS = {
    "ca_shadow": "Carbon Arc markets selected",     # the selection snapshot's 'selected' rows
    "heightened": "trips",                          # its own ev == 'trip' rows
    "ws_stale": "rows",                             # its own rows
    "ws_tape": "rows",
}
_TRIP_ROW = re.compile(rb'"ev":\s*"trip"')
_SELECTED_ROW = re.compile(rb'"decision":\s*"selected"')


def _sink_day_paths(sink: str, u: str) -> List[str]:
    out = []
    try:
        names = os.listdir(STATUS_DIR)
    except OSError:
        return out
    for n in names:
        m = _SINK_FILE.match(n)
        if m and m.group(1) == sink and m.group(2) == u:
            out.append(os.path.join(STATUS_DIR, n))
    return out


def _count_lines(paths: List[str], rx=None) -> int:
    n = 0
    for p in paths:
        try:
            with imm_logfiles.open_bin(imm_logfiles.resolve(p)) as fh:
                for line in fh:
                    if line.strip() and (rx is None or rx.search(line)):
                        n += 1
        except OSError:
            continue
    return n


def ca_selected_count(u: str) -> int:
    """Distinct Carbon Arc tickers the bot selected on UTC day `u` (its selection
    snapshot; the dashboard's family names). Only 'selected' rows are parsed."""
    seen = set()
    try:
        fh = imm_logfiles.open_bin(imm_logfiles.resolve(os.path.join(STATUS_DIR, f"selection_snapshot_{u}.jsonl")))
    except OSError:
        return 0
    with fh:
        for line in fh:
            if not _SELECTED_ROW.search(line):
                continue
            try:
                t = str(json.loads(line).get("ticker") or "")
            except ValueError:
                continue
            if t and t not in seen and str(family_of(t.split("-")[0])[0] or "").startswith("Carbon Arc"):
                seen.add(t)
    return len(seen)


def activity_sink_status(sink: str, u: str, status: str, note: Optional[str]) -> Tuple[str, Optional[str], Optional[int]]:
    """(status, note, activity count) for an ACTIVITY_SINKS sink the byte rule
    called LOW or MISSING."""
    what = ACTIVITY_SINKS[sink]
    if sink == "ca_shadow":
        n = ca_selected_count(u)
        if n == 0:
            return "quiet", "no Carbon Arc market was selected that day, so the shadow had nothing to write", 0
        if status == "MISSING":
            return status, f"{n} Carbon Arc markets were selected that day, but no shadow rows written", n
        return "quiet", f"{n} {what}; its size follows them", n
    paths = _sink_day_paths(sink, u)
    if not paths:
        return status, note, None              # no file at all: the byte rule's MISSING stands
    if sink == "heightened":
        n = _count_lines(paths, _TRIP_ROW)
        if n == 0:
            return "LOW", "no trips recorded on a day its file was written", 0
        return "quiet", f"{n} trips recorded (what it is for); its bytes follow the orders resting in them", n
    n = _count_lines(paths)
    if n == 0:
        return status, f"its file holds no rows", 0
    return "quiet", f"{n} rows; activity-driven, so its bytes are not its health", n


_LOG_CHUNK = 1 << 24


def event_log_counts(u: str, sinks: Iterable[str]) -> Dict[str, int]:
    """For each sink in EVENT_SINK_MARKERS, the bot-log lines on UTC day `u` of
    the event it writes a row for. Reads every launch log that can hold the day
    (launched up to 7 days before, written since its start) in 16 MB chunks,
    finding the literal first: the day's logs run 100-200 MB."""
    want = {s: EVENT_SINK_MARKERS[s] for s in sinks if s in EVENT_SINK_MARKERS}
    out = {s: 0 for s in want}
    if not want:
        return out
    d = date.fromisoformat(u)
    lo = datetime.combine(d, dtime(0, 0), tzinfo=timezone.utc).timestamp()
    prefix = u.encode() + b" "
    for p in sorted(glob.glob(os.path.join(STATUS_DIR, "incentive-mm-*.log"))):
        m = re.search(r"incentive-mm-(\d{4}-\d{2}-\d{2})\.log$", p)
        if not m:
            continue
        fd = date.fromisoformat(m.group(1))
        try:
            if fd > d or fd < d - timedelta(days=7) or os.path.getmtime(p) < lo:
                continue
            fh = open(p, "rb")
        except OSError:
            continue
        with fh:
            tail = b""
            while True:
                chunk = fh.read(_LOG_CHUNK)
                if not chunk:
                    body, tail = tail, b""
                else:
                    buf = tail + chunk
                    cut = buf.rfind(b"\n") + 1
                    body, tail = buf[:cut], buf[cut:]
                for s, (lit, rx, _what) in want.items():
                    i = body.find(lit)
                    while i >= 0:
                        ls = body.rfind(b"\n", 0, i) + 1
                        le = body.find(b"\n", i)
                        le = len(body) if le < 0 else le
                        line = body[ls:le]
                        if line.startswith(prefix) and rx.search(line):
                            out[s] += 1
                        i = body.find(lit, le)
                if not chunk:
                    break
    return out


def sink_sizes(u: str) -> Dict[str, int]:
    out = defaultdict(int)
    for n in os.listdir(STATUS_DIR):
        m = _SINK_FILE.match(n)
        if m and m.group(2) == u:
            try:
                out[m.group(1)] += os.path.getsize(os.path.join(STATUS_DIR, n))
            except OSError:
                pass
    bd = os.path.join(STATUS_DIR, "book_depth")
    try:
        for n in os.listdir(bd):
            if n.startswith(f"book_depth_{u}"):
                out["book_depth"] += os.path.getsize(os.path.join(bd, n))
    except OSError:
        pass
    return dict(out)


def sec_data(day: date) -> dict:
    u = day.isoformat()
    hist = {}
    for i in range(0, 15):
        d = (day - timedelta(days=i)).isoformat()
        hist[d] = sink_sizes(d)
    rows, alerts = [], []
    prefixes = set(SINKS)
    for d in hist.values():
        prefixes |= set(d)
    # an event-only sink missing on a day it usually writes: did the bot log the
    # events it writes rows for? (one pass over the day's logs, only when needed)
    ev_check = [p for p in prefixes if p in EVENT_SINK_MARKERS and not hist[u].get(p)
                and sum(1 for d in hist if d != u and hist[d].get(p, 0) > 0) >= 10]
    # (a start-sized sink's note needs the day's starts too)
    if (any(0 < hist[u].get(p, 0) for p in START_SIZED_SINKS) and not hist[u].get("config_history")
            and "config_history" not in ev_check):
        ev_check.append("config_history")
    try:
        ev_counts = event_log_counts(u, ev_check) if ev_check else {}
    except Exception:       # a failed log read leaves the plain rule (MISSING) standing
        ev_counts = {}
    no_start = ev_counts.get("config_history") == 0
    for p in sorted(prefixes):
        cur = hist[u].get(p, 0)
        prior = [hist[d].get(p, 0) for d in hist if d != u]
        present = [x for x in prior if x > 0]
        med = statistics.median(present) if present else 0
        ratio = round(cur / med, 2) if med else None
        status, note = "ok", None
        if cur == 0 and len(present) >= 10:
            status = "MISSING"
            if p in ev_counts:
                what = EVENT_SINK_MARKERS[p][2]
                if ev_counts[p] == 0:
                    status, note = "quiet", f"no {what} in the bot log that day, so nothing to write"
                else:
                    note = f"{ev_counts[p]} {what} in the bot log that day, but no rows written"
        elif (ratio is not None and len(present) >= 5 and med >= SINK_NOISE_FLOOR_BYTES
              and (ratio < 0.3 or ratio > 3.0)):
            # (a sink whose usual day is under the noise floor is event-driven --
            # twin_check, ws_group, alone_front: its size swings with the day's
            # events, so LOW/HIGH there is noise; the first run flagged three)
            status = "LOW" if ratio < 0.3 else "HIGH"
            if status == "LOW" and p in START_SIZED_SINKS and no_start:
                note = "no bot start that day; each start writes its full set again, so a day without one is small"
        elif cur == 0 and not present:
            continue
        activity = None
        if p in ACTIVITY_SINKS and status in ("LOW", "MISSING"):
            try:
                status, note, activity = activity_sink_status(p, u, status, note)
            except Exception as e:  # noqa: BLE001 -- the byte rule's verdict stands, said so
                note = f"activity check failed ({type(e).__name__}: {e}); the byte rule's verdict stands"
        row = {"sink": p, "mb": round(cur / 1e6, 1), "median_mb": round(med / 1e6, 1),
               "ratio": ratio, "days_present_14": len(present), "status": status}
        if note:
            row["note"] = note
        if p in ev_counts:
            row["events_logged"] = ev_counts[p]
        if activity is not None:
            row["activity"] = activity
        rows.append(row)
        if status not in ("ok", "quiet"):
            alerts.append(p + " " + status)
    doc = ""
    try:
        with open(os.path.join(LIVE_REPO, "IMM_LOGGING.md"), encoding="utf-8", errors="replace") as fh:
            doc = fh.read()
    except OSError:
        pass
    # every sink the 15 days wrote, not only the review day's (one that wrote no
    # file that day was never checked: five were missed, R-261124-16), named as a
    # stream of its own (`name_*`, `name.`, `name/`), not anywhere in the text
    # (back_of_line and risk_dry passed on a mention under retention)
    seen = set().union(*hist.values())
    undocumented = sorted(p for p in seen if doc and p not in ("incentive", "imm_review")
                          and not any(f"`{p}{c}" in doc for c in ("_", ".", "/")))
    return {"utc_day": u, "sinks": rows, "alerts": alerts, "undocumented": undocumented}


# ---------------------------------------------------------------------------
# 8. Changes: commits, env, reloadable config files
# ---------------------------------------------------------------------------

# The reloadable inputs a person or a session sets (lists, dates, overrides,
# switch files, gates) -- not model outputs (*_fair.json), state or reports,
# which change all day and would bury the real changes.
CONFIG_INCLUDE = re.compile(
    r"(^HALT|^UNWIND|_stop\.(txt|json)$|dates_extra|_series\.json$|^cheap_side_books\.json$|"
    r"^env_overrides\.txt$|^event_start_overrides|verdicts|_gate\.json$|"
    r"^payout_floor_switch\.json$|^release_calendar_found\.json$|^astest_picks\.json$|^post_vote_dead_books\.json$|"
    r"freeze|frozen|blocklist|allow)", re.I)
CONFIG_SKIP = re.compile(r"^daily_series\.json$|\.tmp$")
CONFIG_MAX_BYTES = 16_000_000


def config_candidates() -> List[str]:
    out = []
    for n in sorted(os.listdir(STATUS_DIR)):
        p = os.path.join(STATUS_DIR, n)
        if (not os.path.isfile(p) or not CONFIG_INCLUDE.search(n) or CONFIG_SKIP.search(n)
                or re.search(r"\d{4}-\d{2}-\d{2}", n)):
            continue
        try:
            if os.path.getsize(p) > CONFIG_MAX_BYTES:
                continue
        except OSError:
            continue
        out.append(n)
    return out


def _json_diff(a, b) -> str:
    if isinstance(a, dict) and isinstance(b, dict):
        add = sorted(set(b) - set(a))
        rem = sorted(set(a) - set(b))
        chg = sorted(k for k in set(a) & set(b) if a[k] != b[k])
        parts = []
        if add:
            parts.append(f"+{len(add)} keys ({', '.join(map(str, add[:6]))})")
        if rem:
            parts.append(f"-{len(rem)} keys ({', '.join(map(str, rem[:6]))})")
        if chg:
            parts.append(f"~{len(chg)} changed ({', '.join(map(str, chg[:6]))})")
        return "; ".join(parts) or "reordered"
    if isinstance(a, list) and isinstance(b, list):
        sa = {json.dumps(x, sort_keys=True) for x in a}
        sb = {json.dumps(x, sort_keys=True) for x in b}
        add, rem = sb - sa, sa - sb
        ex = [x[:60] for x in list(add)[:3]]
        return f"+{len(add)} / -{len(rem)} items" + (f" (e.g. {', '.join(ex)})" if ex else "")
    return "value changed"


def snapshot_config(day: date) -> dict:
    store = os.path.join(REVIEW_DIR, "config_store")
    os.makedirs(store, exist_ok=True)
    man_path = os.path.join(REVIEW_DIR, "config_manifest.jsonl")
    prev = None
    for r in _iter_jsonl(man_path):
        if r.get("day") < day.isoformat():
            prev = r
    files = {}
    for n in config_candidates():
        p = os.path.join(STATUS_DIR, n)
        try:
            with open(p, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        h = hashlib.sha1(data).hexdigest()
        files[n] = h
        dst = os.path.join(store, h + ".gz")
        if not os.path.exists(dst):
            with gzip.open(dst, "wb") as fh:
                fh.write(data)
    with open(man_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"day": day.isoformat(), "at": time.time(), "files": files}) + "\n")
    out = {"tracked_files": len(files), "changes": []}
    if not prev:
        out["note"] = "first snapshot: nothing to compare yet"
        return out
    pf = prev.get("files") or {}
    for n in sorted(set(pf) | set(files)):
        a, b = pf.get(n), files.get(n)
        if a == b:
            continue
        if a is None:
            out["changes"].append({"file": n, "change": "added"})
        elif b is None:
            out["changes"].append({"file": n, "change": "removed"})
        else:
            desc = "changed"
            try:
                with gzip.open(os.path.join(store, a + ".gz"), "rt", encoding="utf-8") as fa, \
                        gzip.open(os.path.join(store, b + ".gz"), "rt", encoding="utf-8") as fb:
                    desc = _json_diff(json.load(fa), json.load(fb))
            except Exception:
                pass
            out["changes"].append({"file": n, "change": desc})
    out["compared_with"] = prev.get("day")
    return out


def commits_in(day: date, ref: str) -> List[dict]:
    s, e = et_bounds(day)
    since = datetime.fromtimestamp(s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = datetime.fromtimestamp(e, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    code, out = _git("log", ref, f"--since={since}", f"--until={until}",
                     "--format=%x1e%h%x1f%ct%x1f%s%x1f%b%x1d", "--name-only")
    if code != 0:
        return []
    return parse_git_log(out)


def parse_git_log(out: str) -> List[dict]:
    """Records of `--format=%x1e%h%x1f%ct%x1f%s%x1f%b%x1d --name-only`: the body
    may span lines, so it ends at \\x1d and the file names follow it."""
    res = []
    for chunk in out.split("\x1e"):
        if not chunk.strip():
            continue
        head, _, files = chunk.partition("\x1d")
        parts = head.split("\x1f")
        if len(parts) < 3:
            continue
        body = parts[3] if len(parts) > 3 else ""
        names = [l.strip() for l in files.splitlines() if l.strip()]
        ids = subject_ids(parts[2])
        res.append({"sha": parts[0].strip(), "at": et_str(_f(parts[1])), "subject": parts[2][:160],
                    # only the SUBJECT ships an item (apply mode writes "(review R-...)"
                    # there). A body that mentions one is context: d4d28c2 (11/26) opens
                    # "On the daily review's R-261125-01 ..." and shipped something else
                    "ids": ids, "mentions": sorted(set(LEDGER_ID.findall(body)) - set(ids)),
                    "bot": "incentive_mm.py" in names, "files": len(names),
                    # what section 11 matches against open items (a shared series or file)
                    "names": names[:40], "body": body.strip()[:400]})
    return res


_ID_TAIL = re.compile(r"\b(R-\d{6})-\d{2}((?:\s*(?:,|and|&)\s*-\d{2}\b)+)")


def subject_ids(subject: str) -> List[str]:
    """Ledger ids a commit subject names, with the shorthand "R-261124-05, -06"."""
    ids = set(LEDGER_ID.findall(subject or ""))
    for m in _ID_TAIL.finditer(subject or ""):
        for n in re.findall(r"-(\d{2})\b", m.group(2)):
            ids.add(f"{m.group(1)}-{n}")
    return sorted(ids)


def sec_changes_commits(day: date) -> List[dict]:
    """The day's commits on the box's branch and on origin/main, oldest first."""
    seen, commits = set(), []
    for ref in ("HEAD", "origin/main"):
        for c in commits_in(day, ref):
            if c["sha"] not in seen:
                seen.add(c["sha"])
                commits.append(c)
    commits.sort(key=lambda c: c["at"])
    return commits


def sec_changes(day: date) -> dict:
    commits = sec_changes_commits(day)
    return {"commits": commits[:60], "n_commits": len(commits),
            "n_bot": sum(1 for c in commits if c["bot"]),
            "config_files": snapshot_config(day)}


# ---------------------------------------------------------------------------
# 8b. What the rules did on their own (P4)
# ---------------------------------------------------------------------------

RULES_LIST_MAX = 12          # markets named per wave; the rest are counted


def _in_day_rows(path: str, s: float, e: float) -> List[dict]:
    """The JSON lines of `path` whose "at" falls in [s, e)."""
    out = []
    for r in _iter_jsonl(path):
        t = _ts_of(r.get("at")) if isinstance(r, dict) else None
        if t is not None and s <= t < e:
            out.append(r)
    return out


def sec_rules(day: date) -> dict:
    """What the bot's rules did on their own in the ET day, reported rather than asked (P4;
    Jack 2026-12-03, "build P2, 4, 6": the wave pacer "reports what it did instead of
    asking"): every registry wave's pace-offs (pace_off.jsonl in the wave's dir, which
    pvd_wave_tune --pace-off appends) and every family size step (size_steps.json's history,
    which imm_size_steps.py keeps; it runs after collect, so a morning's step shows in the
    next morning's pack), with the ceilings in force (size_ceilings.json)."""
    s, e = et_bounds(day)
    reg = _load_json(os.path.join(RUN_LOGS, "pvd-scan", "waves.json"), {}) or {}
    reg = reg.get("waves") if isinstance(reg, dict) else None
    waves, n_off = [], 0
    for name, w in sorted(reg.items() if isinstance(reg, dict) else []):
        if not isinstance(w, dict) or not w.get("dir"):
            continue
        rows = _in_day_rows(os.path.join(RUN_LOGS, str(w["dir"]), "pace_off.jsonl"), s, e)
        if not rows:
            continue
        rows.sort(key=lambda r: (_f(r.get("proj")), str(r.get("ticker"))))
        n_off += len(rows)
        waves.append({"wave": name, "n": len(rows), "under": rows[0].get("under"),
                      "markets": [{"ticker": r.get("ticker"), "proj": r.get("proj"), "reads": r.get("reads"),
                                   "hours_in": r.get("hours_in"), "at": r.get("at")}
                                  for r in rows[:RULES_LIST_MAX]]})
    waves.sort(key=lambda w: (-w["n"], w["wave"]))
    steps_p = os.environ.get("IMM_SIZE_STEPS_FILE") or os.path.join(STATUS_DIR, "size_steps.json")
    ceil_p = os.environ.get("IMM_SIZE_CEILINGS_FILE") or os.path.join(STATUS_DIR, "size_ceilings.json")
    st = _load_json(steps_p, {}) or {}
    fams = st.get("families") if isinstance(st, dict) and isinstance(st.get("families"), dict) else {}
    moves, stepped = [], []
    for k, f in sorted(fams.items()):
        if not isinstance(f, dict):
            continue
        for h in f.get("history") or []:
            t = _ts_of(h.get("at")) if isinstance(h, dict) else None
            if t is not None and s <= t < e:
                moves.append({"key": k, "from": h.get("from"), "to": h.get("to"), "dir": h.get("dir"),
                              "why": h.get("why"), "reg": h.get("key"), "at": h.get("at")})
        stepped.append({"key": k, "mult": f.get("mult"), "hold": f.get("hold")})
    moves.sort(key=lambda m: (_ts_of(m.get("at")) or 0.0, m["key"]))
    ce = _load_json(ceil_p, {}) or {}
    ce = ce.get("ceilings") if isinstance(ce, dict) and isinstance(ce.get("ceilings"), dict) else {}
    ceilings = [{"key": k, "size": v.get("size"), "event": v.get("event")}
                for k, v in sorted(ce.items()) if isinstance(v, dict)]
    return {"pace_offs": {"n": n_off, "waves": waves},
            "size_steps": {"moves": moves, "families": stepped, "ceilings": ceilings},
            "basis": "the rules' own records: each registry wave's pace_off.jsonl, size_steps.json, "
                     "size_ceilings.json"}


# ---------------------------------------------------------------------------
# Ledger (append-only findings memory)
# ---------------------------------------------------------------------------

def ledger_path() -> str:
    return os.path.join(REVIEW_DIR, "ledger.jsonl")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ledger_append(ev: dict) -> None:
    os.makedirs(REVIEW_DIR, exist_ok=True)
    ev = dict(ev)
    ev.setdefault("ts", _now_iso())
    with open(ledger_path(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, sort_keys=True, default=str) + "\n")


def ledger_state() -> Dict[str, dict]:
    items: Dict[str, dict] = {}
    for ev in _iter_jsonl(ledger_path()):
        op, iid = ev.get("op"), ev.get("id")
        if not iid:
            continue
        if op == "create":
            it = {k: v for k, v in ev.items() if k not in ("op",)}
            it.setdefault("status", "open")
            it.setdefault("seen_days", [ev.get("day")])
            it.setdefault("decisions", [])
            it.setdefault("evals", [])
            items[iid] = it
            continue
        it = items.get(iid)
        if it is None:
            continue
        if op == "seen":
            d = ev.get("day")
            if d and d not in it["seen_days"]:
                it["seen_days"].append(d)
            it["last_seen"] = d
            for k in ("severity", "title", "summary", "impact", "evidence", "ask", "plan", "metric", "email",
                      "recheck_on", "decide_by", "decide_why", "compound", "self_apply", "idea", "northstar",
                      "workstream", "milestone", "lasts", "same_as"):
                if ev.get(k):
                    it[k] = ev[k]
            if ev.get("status"):
                it["status"] = ev["status"]
        elif op == "decide":
            it["decisions"].append({k: ev.get(k) for k in ("ts", "status", "by", "note")})
            it["status"] = ev.get("status") or it["status"]
        elif op == "ship":
            it["ship"] = {"ref": ev.get("ref"), "at": ev.get("at") or ev.get("ts"),
                          "by": ev.get("by"), "note": ev.get("note")}
            if it["status"] not in TERMINAL:
                it["status"] = "shipped"
        elif op == "eval":
            it["evals"].append({k: ev.get(k) for k in ("ts", "day", "verdict", "before", "after",
                                                       "delta_usd_day", "note")})
            v = ev.get("verdict")
            if v in ("verified", "failed", "inconclusive"):
                it["status"] = v
        elif op == "close":
            it["status"] = ev.get("status") or "closed"
            it["closed"] = {"ts": ev.get("ts"), "note": ev.get("note")}
        elif op == "update":
            for k, v in (ev.get("fields") or {}).items():
                it[k] = v
    return items


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60]


def next_id(day: date, items: Dict[str, dict]) -> str:
    pre = "R-" + day.strftime("%y%m%d") + "-"
    n = sum(1 for k in items if k.startswith(pre))
    return f"{pre}{n + 1:02d}"


def _iso_day(v) -> Optional[str]:
    try:
        return date.fromisoformat(str(v).strip()[:10]).isoformat() if v else None
    except ValueError:
        return None


SELF_APPLY = ("watch", "lesson", "playbook")
DECIDE_WHY_MAX = 80      # what happens on an item's decide_by day, in the email's list


def _clean_finding(f: dict) -> dict:
    kind = f.get("kind") if f.get("kind") in KINDS else "review"
    sev = str(f.get("severity") or "P3").upper()
    if sev not in ("P0", "P1", "P2", "P3"):
        sev = "P3"
    fp = _slug(f.get("fingerprint") or (kind + "-" + (f.get("title") or "untitled")))
    imp = f.get("impact") if isinstance(f.get("impact"), dict) else {}
    em = f.get("email") if isinstance(f.get("email"), dict) else {}
    ev = f.get("evidence") if isinstance(f.get("evidence"), list) else (
        [str(f["evidence"])] if f.get("evidence") else [])
    return {"kind": kind, "severity": sev, "fingerprint": fp,
            "title": str(f.get("title") or fp)[:160], "summary": str(f.get("summary") or "")[:1500],
            "evidence": [str(x)[:300] for x in ev[:10]],
            "impact": {"usd_day": _f(imp.get("usd_day")) if imp.get("usd_day") is not None else None,
                       "basis": imp.get("basis") or "n/a", "confidence": imp.get("confidence") or "low"},
            "decision_needed": bool(f.get("decision_needed")),
            # the last day that money is there, and the item whose money this repeats (goal_gap)
            "lasts": _iso_day(imp.get("lasts")), "same_as": str(imp.get("same_as") or "").strip()[:80] or None,
            "ask": str(f.get("ask") or "")[:300],
            "plan": f.get("plan") if isinstance(f.get("plan"), dict) else (
                {"change": str(f["plan"])} if f.get("plan") else {}),
            "metric": f.get("metric") if isinstance(f.get("metric"), dict) else {},
            "email": {k: str(em.get(k))[:260] for k in ("headline", "why", "fix", "value") if em.get(k)},
            # a promise to look again ("re-measured 12/02") gets a date the ledger
            # enforces: ledger_due lists the item on that day, shipped or not
            "recheck_on": _iso_day(f.get("recheck_on") or (
                f["metric"].get("recheck_on") if isinstance(f.get("metric"), dict) else None)),
            # the day Jack's answer stops being worth anything, and what happens then (the email's
            # "Waiting on you" list sorts on it): never the same thing as recheck_on
            "decide_by": _iso_day(f.get("decide_by")),
            "decide_why": str(f.get("decide_why") or "").strip()[:DECIDE_WHY_MAX] or None,
            "compound": bool(f.get("compound")),
            "idea": bool(f.get("idea")),
            # a north-star step (section 0b): the workstream and milestone of moat/northstar.json it moves
            "northstar": bool(f.get("northstar")),
            "workstream": _slug(str(f.get("workstream") or ""))[:40] or None,
            "milestone": str(f.get("milestone") or "").strip()[:40] or None,
            "self_apply": f.get("self_apply") if f.get("self_apply") in SELF_APPLY else None,
            "ledger_id": f.get("ledger_id")}


def _clean_compound(c: dict) -> dict:
    """findings.json "compound": the day's answer to "what else should this
    review be doing to compound and improve itself?" (Jack 2026-11-26). Each
    becomes a ledger item of kind review. One the review applies itself (a
    watch, a lesson, a playbook rule) is open; anything else waits on Jack."""
    c = dict(c)
    c["kind"] = "review"
    c["compound"] = True
    fp = str(c.get("fingerprint") or "")
    if not fp:
        c["fingerprint"] = "review-" + str(c.get("title") or "untitled")
    if not c.get("summary") and c.get("gap"):
        c["summary"] = str(c["gap"])
    if not c.get("plan") and c.get("change"):
        c["plan"] = {"change": str(c["change"])}
    if "decision_needed" not in c:
        c["decision_needed"] = bool(c.get("needs_jack", c.get("self_apply") not in SELF_APPLY))
    return c


def _clean_idea(c: dict) -> dict:
    """findings.json "ideas": the day's farming ideas from the data (Jack
    2026-11-27: "IMM review should investigate and bring trading ideas like
    the 'mlb overnight' one based on looking at the data"). Each becomes a
    ledger item of kind idea that waits on Jack's yes (a pilot is a change)."""
    c = dict(c)
    c["kind"] = "idea"
    c["idea"] = True
    if not str(c.get("fingerprint") or ""):
        c["fingerprint"] = "idea-" + str(c.get("title") or "untitled")
    if "decision_needed" not in c:
        c["decision_needed"] = True
    return c


def _clean_northstar(c: dict) -> dict:
    """findings.json "northstar": the day's steps toward the north star (Jack
    2026-12-06: "work step-by-step to do it ... there should be daily
    progress"). Each becomes a ledger item of kind northstar, tied to a
    workstream (and a milestone) of moat/northstar.json. It waits on Jack's
    yes like any plan (decision_needed defaults to true), but never takes one
    of the 3 decision cards: the north-star block at the top lists them."""
    c = dict(c)
    c["kind"] = "northstar"
    c["northstar"] = True
    if not str(c.get("fingerprint") or ""):
        c["fingerprint"] = "northstar-" + str(c.get("title") or "untitled")
    if "decision_needed" not in c:
        c["decision_needed"] = True
    return c


def waiting_todos(findings: dict, day: date) -> List[dict]:
    """findings.json "waiting": the things only Jack can do that no ledger item
    holds (a login, money, a token), [{"todo", "how", "why", "decide_by"}]."""
    out, rows = [], (findings or {}).get("waiting")
    for w in rows if isinstance(rows, list) else []:
        if not isinstance(w, dict) or w.get("id") or not str(w.get("todo") or "").strip():
            continue
        by = _iso_day(w.get("decide_by"))
        out.append({"todo": str(w["todo"]).strip()[:120], "how": str(w.get("how") or "").strip()[:160],
                    "decide_by": by if by and by >= day.isoformat() else None,
                    "decide_why": str(w.get("why") or "").strip()[:DECIDE_WHY_MAX]})
    return out


def waiting_ingest(day: date, rows, items: Dict[str, dict], first_time) -> dict:
    """findings.json "waiting" (Jack 2026-12-28: "one 'waiting on you' list at
    the top, sorted by deadline, then dollars"): the decide-by day of an item
    that has been waiting, [{"id", "decide_by", "why"}]. A null decide_by takes
    a day off that turned out wrong. The to-dos in the same list stay in
    findings.json; the email reads them there."""
    out: dict = {"dated": [], "rejected": []}
    for w in rows if isinstance(rows, list) else []:
        if not isinstance(w, dict) or not (w.get("id") or str(w.get("todo") or "").strip()):
            out["rejected"].append(f"{str(w)[:60]}: needs an id or a todo")
            continue
        iid, raw = w.get("id"), w.get("decide_by")
        by = _iso_day(raw)
        bad = ("no such item" if iid and iid not in items
               else f"{items[iid].get('status')}, so it no longer waits" if iid and items[iid].get("status") in TERMINAL
               else "decide_by missing (null takes the day off)" if iid and "decide_by" not in w
               else f"decide_by {raw} is not a day" if raw and not by
               else f"decide_by {by} is before the review's day" if by and by < day.isoformat() else "")
        if bad:
            out["rejected"].append(f"{iid or str(w['todo'])[:60]}: {bad}")
            continue
        if iid and first_time("waiting", w):
            ledger_append({"op": "update", "id": iid, "note": "waiting", "fields": {
                "decide_by": by, "decide_why": (str(w.get("why") or "").strip()[:DECIDE_WHY_MAX] or None) if by else None}})
            out["dated"].append(iid)
    return out


def ledger_ingest(day: date, path: Optional[str] = None) -> dict:
    iso = day.isoformat()
    path = path or os.path.join(REVIEW_DIR, iso, "findings.json")
    data = _load_json(path)
    if not isinstance(data, dict):
        raise SystemExit(f"findings file missing or not a JSON object: {path}")
    items = ledger_state()
    # ONE ROW PER FINGERPRINT PER DAY (R-261219-11). A finding resolves to the open item that
    # carries its fingerprint. A terminal item still takes it when this day's own run is what
    # ended it or already used it: the file closes it, the file evaluates it (a "verified"
    # verdict is terminal), or an earlier ingest of this day already recorded the sighting on it
    # (a hand close or Jack's rejection in between included). On 12/19 a second ingest, after
    # its own first pass had verified R-261216-07, opened R-261219-10 with the same fingerprint
    # and the same body. A closed fingerprint seen on a LATER day still opens a new item, as
    # before: a problem that comes back is a new finding, never a line on a closed row.
    closing = {c.get("id") for c in data.get("closures") or [] if isinstance(c, dict)}
    judged = {e.get("id") for e in data.get("evaluations") or [] if isinstance(e, dict)}
    live: Dict[str, str] = {}
    same_day: Dict[str, str] = {}
    for iid, it in sorted(items.items()):
        if it.get("status") not in TERMINAL:
            live[it.get("fingerprint")] = iid
        elif iid in closing or iid in judged or iso in (it.get("seen_days") or []):
            same_day.setdefault(it.get("fingerprint"), iid)      # the first row: a duplicate is the later one
    by_fp = {**same_day, **live}
    ids, created, seen = {}, [], []
    raws = [r for r in data.get("findings") or [] if isinstance(r, dict)]
    raws += [_clean_compound(c) for c in data.get("compound") or [] if isinstance(c, dict)]
    raws += [_clean_idea(c) for c in data.get("ideas") or [] if isinstance(c, dict)]
    raws += [_clean_northstar(c) for c in data.get("northstar") or [] if isinstance(c, dict)]
    optional = ("recheck_on", "decide_by", "decide_why", "compound", "self_apply", "idea", "northstar",
                "workstream", "milestone", "lasts", "same_as")
    past = []
    for raw in raws:
        f = _clean_finding(raw)
        if f["decide_by"] and f["decide_by"] < iso:
            past.append(f"{f['fingerprint']}: decide_by {f['decide_by']} is before the review's day")
            f["decide_by"] = None
        if not f["decide_by"]:
            f["decide_why"] = None
        iid = f["ledger_id"] if f["ledger_id"] in items else by_fp.get(f["fingerprint"])
        body = {k: f[k] for k in ("kind", "severity", "fingerprint", "title", "summary",
                                  "evidence", "impact", "ask", "plan", "metric", "email") + optional
                if f[k] not in (None, False) or k not in optional}
        if iid:
            it = items[iid]
            if iso not in (it.get("seen_days") or []):
                ev = {"op": "seen", "id": iid, "day": iso, **body}
                if f["decision_needed"] and it.get("status") == "open":
                    ev["status"] = "proposed"
                ledger_append(ev)
                it.setdefault("seen_days", []).append(iso)
            seen.append(iid)
        else:
            iid = next_id(day, items)
            ev = {"op": "create", "id": iid, "day": iso, "first_seen": iso, "last_seen": iso,
                  "status": "proposed" if f["decision_needed"] else "open", **body}
            ledger_append(ev)
            items[iid] = dict(ev, seen_days=[iso], decisions=[], evals=[])
            by_fp[f["fingerprint"]] = iid
            created.append(iid)
        ids[f["fingerprint"]] = iid
    # a second ingest of the same day (a run that fixed a rejected watch and
    # ingested again, or the launcher's catch-up) must not append the same
    # evaluation, closure, lesson or playbook line twice
    prev = _load_json(os.path.join(REVIEW_DIR, iso, "ingested.json"), {}) or {}
    done = {k: set(v) for k, v in (prev.get("done") or {}).items() if isinstance(v, list)}

    def first_time(kind: str, obj) -> bool:
        h = hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]
        s = done.setdefault(kind, set())
        if h in s:
            return False
        s.add(h)
        return True

    evals = 0
    for e in data.get("evaluations") or []:
        if isinstance(e, dict) and e.get("id") in items and first_time("evals", e):
            ledger_append({"op": "eval", "id": e["id"], "day": iso,
                           "verdict": e.get("verdict") if e.get("verdict") in (
                               "verified", "failed", "inconclusive") else "inconclusive",
                           "before": e.get("before"), "after": e.get("after"),
                           "delta_usd_day": e.get("delta_usd_day"), "note": str(e.get("note") or "")[:600]})
            evals += 1
    closes = 0
    for c in data.get("closures") or []:
        if isinstance(c, dict) and c.get("id") in items and first_time("closes", c):
            st = c.get("status") if c.get("status") in TERMINAL else "closed"
            ledger_append({"op": "close", "id": c["id"], "status": st,
                           "note": str(c.get("note") or "")[:600]})
            closes += 1
    # the review's own read-only checks (findings.json "watches" / "retire_watches")
    wres = watches_ingest(day, data.get("watches") or [], data.get("retire_watches") or [])
    # the change registry: scopes for what went live, skips, readout verdicts
    cres = registry_ingest(day, data.get("changes") or [], first_time)
    # the north star's milestones moved (or added) in moat/northstar.json (section 0b)
    nres = northstar_ingest(day, data.get("northstar_milestones") or [], first_time)
    # the incident registry: losses tagged by their mechanism, for the tax read both ways (section 0b)
    ires = incidents_ingest(day, data.get("incidents") or [], first_time)
    # the decide-by days of items that have been waiting (the email's "Waiting on you" list)
    dres = waiting_ingest(day, data.get("waiting") or [], items, first_time)
    dres["rejected"] = past + dres["rejected"]
    # what the open proposals are worth toward 2x, and where the day looked for more (section 0b)
    gres = goal_ingest(day, data.get("goal"), items, first_time)
    lessons = [str(x).strip() for x in data.get("lessons") or [] if str(x).strip()]
    lessons = [l for l in lessons[:5] if first_time("lessons", l)]
    if lessons:
        with open(os.path.join(REVIEW_DIR, "lessons.md"), "a", encoding="utf-8") as fh:
            for l in lessons:
                fh.write(f"- {iso}: {l[:400]}\n")
    # PROCESS MOAT: a verified fix becomes a reusable rule the next runs apply
    # to other families and new waves (moat/playbook.md, one line per rule)
    rules = [p for p in data.get("playbook") or [] if isinstance(p, dict) and str(p.get("rule") or "").strip()]
    rules = [p for p in rules[:5] if first_time("playbook", p)]
    pw = prev.get("watches") or {}
    _write_json(os.path.join(REVIEW_DIR, iso, "ids.json"), {**(_load_json(os.path.join(REVIEW_DIR, iso, "ids.json"), {})
                                                               if prev else {}), **ids})
    _write_json(os.path.join(REVIEW_DIR, iso, "ingested.json"),
                {"at": _now_iso(), "created": list(dict.fromkeys((prev.get("created") or []) + created)),
                 "seen": seen, "evals": int(_f(prev.get("evals"))) + evals,
                 "closes": int(_f(prev.get("closes"))) + closes,
                 "watches": {k: list(dict.fromkeys((pw.get(k) or []) + wres[k])) if k != "rejected" else wres[k]
                             for k in ("added", "updated", "retired", "rejected")},
                 "changes": {k: (list(dict.fromkeys(((prev.get("changes") or {}).get(k) or []) + cres[k]))
                                 if k != "rejected" else cres[k])
                             for k in ("scoped", "judged", "skipped", "rejected")},
                 "northstar": {k: (list(dict.fromkeys(((prev.get("northstar") or {}).get(k) or []) + nres[k]))
                                   if k != "rejected" else nres[k])
                               for k in ("updated", "added", "rejected")},
                 "incidents": {k: (list(dict.fromkeys(((prev.get("incidents") or {}).get(k) or []) + ires[k]))
                                   if k != "rejected" else ires[k])
                               for k in ("added", "updated", "rejected")},
                 "waiting": {"dated": list(dict.fromkeys(((prev.get("waiting") or {}).get("dated") or [])
                                                         + dres["dated"])), "rejected": dres["rejected"]},
                 "goal": {k: (list(dict.fromkeys(((prev.get("goal") or {}).get(k) or []) + gres[k]))
                              if k != "rejected" else gres[k]) for k in ("noted", "looked", "rejected")},
                 "done": {k: sorted(v) for k, v in done.items()}})
    if rules:
        os.makedirs(MOAT_DIR, exist_ok=True)
        path = os.path.join(MOAT_DIR, "playbook.md")
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as fh:
            if new:
                fh.write("# IMM playbook: rules that verified (appended by imm_review.py ledger ingest)\n\n")
            for p in rules[:5]:
                fh.write(f"- {iso} [{str(p.get('evidence') or '')[:40]}] "
                         f"{str(p.get('applies_to') or 'all')[:80]}: {str(p['rule']).strip()[:400]}\n")
    return {"created": created, "seen": seen, "evals": evals, "closes": closes, "ids": ids,
            "watches": wres, "changes": cres, "northstar": nres, "incidents": ires, "waiting": dres, "goal": gres}


def ledger_due(day: date) -> List[dict]:
    """Items to measure today: shipped ones past their eval_after_days, and any
    open item whose recheck_on date has come (a promise to look again, shipped
    or not: 11/25's "re-measured 12/02" had no mechanism until 11/26)."""
    out = []
    for iid, it in ledger_state().items():
        last_eval = max((e.get("day") or "" for e in it.get("evals") or []), default="")
        rc = it.get("recheck_on")
        if rc and it.get("status") not in TERMINAL and it.get("status") != "shipped" \
                and rc <= day.isoformat() and last_eval < rc:
            # the same keys as a shipped row: 11/27's first recheck row had no
            # "shipped" and took the whole evidence pack down (R-261127-05)
            out.append({"id": iid, "title": it.get("title"), "why": "recheck", "due": rc, "shipped": None,
                        "status": it.get("status"), "metric": it.get("metric")})
            continue
        if it.get("status") != "shipped" or not it.get("ship"):
            continue
        at = _ts_of(it["ship"].get("at"))
        if at is None:
            continue
        wait = _f((it.get("metric") or {}).get("eval_after_days"), 7)
        due_day = datetime.fromtimestamp(at, ET).date() + timedelta(days=int(wait))
        if due_day <= day and last_eval < due_day.isoformat():
            out.append({"id": iid, "title": it.get("title"), "why": "shipped", "shipped": et_str(at),
                        "due": due_day.isoformat(), "status": it.get("status"), "metric": it.get("metric")})
    return out


def ledger_stats() -> dict:
    items = ledger_state()
    by_status = Counter(it.get("status") for it in items.values())
    by_kind = Counter(it.get("kind") for it in items.values())
    verified = [it for it in items.values() if it.get("status") == "verified"]
    gain = sum(_f((it.get("evals") or [{}])[-1].get("delta_usd_day")) for it in verified)
    decided = [it for it in items.values() if it.get("decisions")]
    approved = sum(1 for it in decided if any(d.get("status") == "approved" for d in it["decisions"]))
    rejected = sum(1 for it in decided if any(d.get("status") == "rejected" for d in it["decisions"]))
    fps = [iid for iid, it in items.items() if _is_false_positive(it)]
    judged = by_status.get("verified", 0) + by_status.get("failed", 0)
    return {"items": len(items), "by_status": dict(by_status), "by_kind": dict(by_kind),
            "verified_delta_usd_day": round(gain, 2), "decided": len(decided), "approved": approved,
            "rejected": rejected, "failed": by_status.get("failed", 0),
            "verified": by_status.get("verified", 0),
            "precision": round(by_status.get("verified", 0) / judged, 3) if judged else None,
            "false_positives": len(fps), "false_positive_ids": sorted(fps),
            "compound": sum(1 for it in items.values() if it.get("compound"))}


_FP_NOTE = re.compile(r"false[ -]positive|was wrong|misread|not a (?:bug|defect)", re.I)


def _is_false_positive(it: dict) -> bool:
    """Closed as false-positive, or (before that status existed, 11/26) closed
    with a note that says so (R-261124-01)."""
    if it.get("status") == "false-positive":
        return True
    note = str((it.get("closed") or {}).get("note") or "")
    return it.get("status") in TERMINAL and bool(_FP_NOTE.search(note))


AWAITING_SHOW = 60       # the items waiting on Jack that section 9 lists (21 on 2026-12-28)


def sec_ledger(day: date, commits: List[dict]) -> dict:
    items = ledger_state()
    shipped_now = []
    for c in commits:
        for iid in c.get("ids") or []:
            it = items.get(iid)
            if it and it.get("status") in ("open", "proposed", "approved", "deferred"):
                ledger_append({"op": "ship", "id": iid, "ref": c["sha"], "by": "git",
                               "note": "commit subject names the id: " + c["subject"][:100]})
                shipped_now.append(iid)
    items = ledger_state()
    open_items = [it for it in items.values() if it.get("status") not in TERMINAL]
    awaiting = [{"id": it["id"], "title": it.get("title"), "since": it.get("first_seen"),
                 "severity": it.get("severity"), "decide_by": it.get("decide_by"),
                 "decide_why": it.get("decide_why")}
                for it in open_items if it.get("status") == "proposed"]
    awaiting.sort(key=lambda x: (x["severity"] or "P9", x["since"] or ""))
    # all of them: the email lists every one, and the review dates the ones that have a deadline
    return {"open": len(open_items), "awaiting_decision": awaiting[:AWAITING_SHOW],
            "awaiting_n": len(awaiting),
            "due": ledger_due(day), "shipped_detected": shipped_now, "stats": ledger_stats(),
            "open_list": [{"id": it["id"], "status": it.get("status"), "kind": it.get("kind"),
                           "severity": it.get("severity"), "title": it.get("title"),
                           "fingerprint": it.get("fingerprint"),
                           "seen": len(it.get("seen_days") or [])}
                          for it in sorted(open_items, key=lambda x: (x.get("severity") or "P9",
                                                                     x.get("id")))][:60]}


# ---------------------------------------------------------------------------
# The moat: what compounds (Jack 2026-11-25: "the skill's daily iterative
# process should lead to compounding and building a moat on data, analysis,
# and process that allows it to continually get better even as the markets
# get more competitive")
#
# DATA      moat/family_daily.csv   one row per (ET day, family), kept forever:
#                                   rewards, trading, net, fills, contracts, $ resting,
#                                   mark-outs, markets, and our SHARE of the reward pool
#                                   from the cycle log -- the competition signal no one
#                                   else has for our book
# ANALYSIS  moat/priors.json        per family over 30 days, shrunk toward the book:
#                                   rewards and net per $1k resting, the trading tax,
#                                   mark-out, share. The counterfactual nets its
#                                   missed-market estimates with each family's tax.
#           edge watch              last 7 vs the prior 21 days per family: where other
#                                   makers are eating the edge, where it is growing
#           review calibration      the review's predicted $/day vs what verified, by kind
# PROCESS   moat/playbook.md        verified fixes as reusable rules (ingest appends
#                                   findings.json "playbook"); the skill applies them
# ---------------------------------------------------------------------------

MOAT_PRIOR_DAYS = 30
MOAT_PRIOR_SHRINK = 5.0      # days of the book's own average blended into each family's prior
MOAT_SHARE_BACKFILL = 7      # first run only: the cycle-log share for this many prior days
EDGE_RECENT, EDGE_BASE = 7, 21
FAMILY_DAILY_COLS = ["day", "family", "rew", "pnl", "net", "fills", "cts", "rest",
                     "fe", "fe_cts", "m5", "m5_cts", "mk", "mk_cts", "m4", "m4_cts",
                     "mt", "mt_cts", "markets", "markets_rew", "share", "pool_cov", "pnl_new", "pnl_carry"]
# pnl = pnl_new + pnl_carry (R-261208-08, Jack 2026-12-09: "do 1/3/4/5"): the day's new fills
# marked to the day's end, against the start-of-day position re-marked or settled (the
# archive's cr + cs: the split sections 1b and 12 use). A watch on net cannot tell a quoting
# loss from dead inventory re-marking: Politics on 12/08 held 59 markets with no pool.
FAMILY_SPLIT_BACKFILL_DAYS = 60   # rows older than this keep a blank split


def family_rows_for(iso: str) -> Dict[str, dict]:
    """{family: sums} for one archived ET day."""
    blob = load_archive(iso)
    if not blob:
        return {}
    fams: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for t, v in market_rows(blob):
        a = fams[_fam_key(t)]
        for k in ("rew", "pnl", "fills", "cts", "rest", "mk", "mk_cts", "cr", "cs") + FX_KEYS:
            a[k] += _f(v.get(k))
        a["markets"] += 1
        if _f(v.get("rew")) > 0:
            a["markets_rew"] += 1
    out = {}
    for f, a in fams.items():
        a = dict(a)
        a["net"] = a.get("rew", 0.0) + a.get("pnl", 0.0)
        a["pnl_carry"] = a.get("cr", 0.0) + a.get("cs", 0.0)
        a["pnl_new"] = a.get("pnl", 0.0) - a["pnl_carry"]
        out[f] = a
    return out


def backfill_family_split(rows: Dict[Tuple[str, str], dict], archived: List[str], day: date) -> int:
    """Fill pnl_new / pnl_carry on the stored rows of the last FAMILY_SPLIT_BACKFILL_DAYS that
    have none (R-261208-08), from the day archives. A row is filled only when the archive's
    family sums to the row's own pnl (to the cent), so pnl_new + pnl_carry = pnl always holds;
    a row whose family has since been regrouped stays blank and a watch skips it."""
    lo = (day - timedelta(days=FAMILY_SPLIT_BACKFILL_DAYS)).isoformat()
    have = set(archived)
    todo = sorted({d for (d, _f0), r in rows.items()
                   if lo <= d and d in have and r.get("pnl_new") in (None, "")})
    n = 0
    for d in todo:
        fr = family_rows_for(d)
        for (rd, f), r in rows.items():
            if rd != d or r.get("pnl_new") not in (None, ""):
                continue
            a = fr.get(f)
            if a is None or abs(_f(a.get("pnl")) - _f(r.get("pnl"))) > 0.01:
                continue
            r["pnl_new"], r["pnl_carry"] = round(_f(a["pnl_new"]), 4), round(_f(a["pnl_carry"]), 4)
            n += 1
    return n


def cycle_share(day: date) -> Dict[str, dict]:
    """{family: {"share", "pool_cov"}} for an ET day from the cycle log: our
    pool-weighted fraction of the reward pool (sum est_frac x pool / sum pool over
    every managed market-cycle) and the average pool $/day under management. A
    share falling at a steady size is other makers crowding in. The scan is
    shared with the coverage section (_cycle_pass)."""
    return {f: dict(v) for f, v in _cycle_pass(day)["share"].items()}


# THE HOURLY MOAT (Jack 2026-11-27: "IMM review should investigate and bring
# trading ideas like the 'mlb overnight' one based on looking at the data"):
# per series and ET hour of every ET day, from the same cycle-log pass, the
# modelled rewards, the pool under management, resting $-hours, the
# market-hours with something resting and the size multiple in force. One
# file a day (moat/hourly/D.csv), rewritten only by a re-run of its own day,
# kept forever; per series, not per family, because a family's definition can
# change and a series' hours cannot. The hours of a day sum to the day
# archive's rew (11/26: $1,631.5444 against $1,631.5430). Resting runs ~12%
# over the archive's "rest": the archive drops a market with no rewards, P&L
# or fills that day, the hours keep what it rested (a close on a market with
# no program). imm_quoted_windows.py reads the last HOURLY_DAYS days.
HOURLY_COLS = ["series", "hour", "rew", "pool", "rest_h", "mkt_h", "hour_mult"]
HOURLY_DAYS = 28             # imm_quoted_windows.WINDOW_DAYS
HOURLY_BACKFILL_PER_RUN = int(os.environ.get("IMM_REVIEW_HOURLY_BACKFILL", "3"))   # ~45 s a day


def hourly_path(iso: str) -> str:
    return os.path.join(MOAT_DIR, "hourly", iso + ".csv")


def hourly_rows(day: date) -> List[dict]:
    """The ET day's (series, ET hour) rows: rew and pool in $, rest_h in
    resting $-hours, mkt_h in market-hours with something resting, hour_mult
    the resting-weighted size multiple."""
    rows = []
    for (ser, h), a in sorted(_cycle_pass(day).get("hourly", {}).items()):
        rows.append({"series": ser, "hour": h, "rew": round(a[0] / 86400.0, 6),
                     "pool": round(a[1] / 86400.0, 4), "rest_h": round(a[2] / 3600.0, 4),
                     "mkt_h": round(a[4] / 3600.0, 4),
                     "hour_mult": round(a[3] / a[2], 3) if a[2] > 0 else ""})
    return rows


def save_hourly(day: date) -> Optional[int]:
    """Write moat/hourly/D.csv; None (nothing written) while the day's logs
    are still being written or when the day has no cycle log."""
    if time.time() < et_bounds(day)[1] + 3600 + 600:
        return None
    p = _cycle_pass(day)
    if not p.get("files"):
        return None
    rows = hourly_rows(day)
    _write_rows(hourly_path(day.isoformat()), rows, HOURLY_COLS)
    return len(rows)


def ensure_hourly(day: date, days: int = HOURLY_DAYS, budget: Optional[int] = None) -> dict:
    """The review day's hourly file (its pass is the one the share and the
    coverage sections share), then up to `budget` days of the window before
    it that have none, newest first: each costs a cycle-log pass (~45 s a
    day), so a first run fills the window over a few mornings, or
    `python imm_review.py hourly --day D` fills it at once."""
    budget = HOURLY_BACKFILL_PER_RUN if budget is None else budget
    memo = (day.isoformat(), days, MOAT_DIR)
    if memo in _HOURLY_RUNS and budget <= _HOURLY_RUNS[memo][0]:
        return _HOURLY_RUNS[memo][1]
    t0 = time.time()
    written, missing, empty = [], [], []
    spent = 0
    for i in range(days):
        d = day - timedelta(days=i)
        iso = d.isoformat()
        if i > 0:
            if os.path.exists(hourly_path(iso)):
                continue
            if spent >= budget:
                missing.append(iso)
                continue
            spent += 1
        n = save_hourly(d)
        (written if n is not None else empty).append(iso)
    have = sum(1 for i in range(days) if os.path.exists(hourly_path((day - timedelta(days=i)).isoformat())))
    out = {"days": days, "have": have, "written": written, "missing": missing, "no_log": empty,
           "secs": round(time.time() - t0, 1)}
    _HOURLY_RUNS[memo] = (budget, out)
    return out


def _read_rows(path: str) -> List[dict]:
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except OSError:
        return []


def _write_rows(path: str, rows: List[dict], cols: List[str]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
    os.replace(tmp, path)


def _window_stats(rows: List[dict]) -> dict:
    """Ratios over a set of family-day rows: per $1k resting (rest is a day's
    average $ resting, so sum(rest)/1000 is $1k-days), the trading tax, mark-out."""
    S = defaultdict(float)
    shares = []
    for r in rows:
        for k in ("rew", "pnl", "rest", "mt", "mt_cts", "fills"):
            S[k] += _f(r.get(k))
        if r.get("share") not in (None, ""):
            shares.append(_f(r["share"]))
    kd = S["rest"] / 1000.0
    return {"days": len(rows),
            "rew_per_1k": round(S["rew"] / kd, 4) if kd > 0 else None,
            "net_per_1k": round((S["rew"] + S["pnl"]) / kd, 4) if kd > 0 else None,
            "tax": round(-S["pnl"] / S["rew"], 4) if S["rew"] > 0 else None,
            "mt_c": cpc(S["mt"], S["mt_cts"]),
            "share": round(sum(shares) / len(shares), 5) if shares else None,
            "share_days": len(shares),
            "rew": round(S["rew"], 2), "net": round(S["rew"] + S["pnl"], 2)}


def compute_priors(rows: List[dict], day: date) -> dict:
    """Per family over the last MOAT_PRIOR_DAYS, each ratio blended with the
    book's own value: (n * family + m * book) / (n + m), m = MOAT_PRIOR_SHRINK.
    A family with a few days leans on the book; one with a month stands alone."""
    iso = day.isoformat()
    lo = (day - timedelta(days=MOAT_PRIOR_DAYS - 1)).isoformat()
    sel = [r for r in rows if lo <= r["day"] <= iso and _f(r.get("rest")) > 0]
    book = _window_stats(sel)
    by_f: Dict[str, List[dict]] = defaultdict(list)
    for r in sel:
        by_f[r["family"]].append(r)
    fams = {}
    m = MOAT_PRIOR_SHRINK
    for f, rs in by_f.items():
        st = _window_stats(rs)
        n = st["days"]
        blended = {}
        for k in ("rew_per_1k", "net_per_1k", "tax", "mt_c"):
            fv, bv = st.get(k), book.get(k)
            if fv is None:
                blended[k] = bv
            elif bv is None:
                blended[k] = fv
            else:
                blended[k] = round((n * fv + m * bv) / (n + m), 4)
        fams[f] = {"raw": st, "prior": blended, "days": n}
    return {"as_of": iso, "window_days": MOAT_PRIOR_DAYS, "shrink_days": m, "book": book, "families": fams}


def edge_watch(rows: List[dict], day: date) -> List[dict]:
    """Families whose edge moved: the last EDGE_RECENT days against the EDGE_BASE
    before them -- rewards per $1k resting (falls when other makers crowd the
    books we sit in), our pool share when the cycle log gave it, net per $1k."""
    iso = day.isoformat()
    r_lo = (day - timedelta(days=EDGE_RECENT - 1)).isoformat()
    b_lo = (day - timedelta(days=EDGE_RECENT + EDGE_BASE - 1)).isoformat()
    by_f: Dict[str, Tuple[List[dict], List[dict]]] = defaultdict(lambda: ([], []))
    for r in rows:
        if _f(r.get("rest")) <= 0:
            continue
        if r_lo <= r["day"] <= iso:
            by_f[r["family"]][0].append(r)
        elif b_lo <= r["day"] < r_lo:
            by_f[r["family"]][1].append(r)
    out = []
    for f, (rec, base) in by_f.items():
        if len(rec) < 4 or len(base) < 10:
            continue
        a, b = _window_stats(rec), _window_stats(base)

        def ratio(k):
            x, y = a.get(k), b.get(k)
            return round(x / y, 3) if x is not None and y not in (None, 0) and y > 0 else None
        rr = ratio("rew_per_1k")
        # share leads only when both windows have it on enough days (the cycle
        # log share starts with the review: one base day would be noise)
        sr = ratio("share") if a.get("share_days", 0) >= 4 and b.get("share_days", 0) >= 4 else None
        lead = sr if sr is not None else rr
        if lead is None:
            continue
        verdict = "eroding" if lead <= 0.75 else "strengthening" if lead >= 1.33 else "steady"
        out.append({"family": f, "verdict": verdict, "rew_per_1k_ratio": rr, "share_ratio": sr,
                    "recent": a, "base": b, "lead": lead})
    out.sort(key=lambda x: -abs(math.log(max(x["lead"], 1e-6))))
    return out


def review_calibration() -> dict:
    """The review's own record: for findings that were verified or failed with a
    measured $/day, the realised / predicted ratio by kind."""
    by_kind: Dict[str, List[float]] = defaultdict(list)
    for it in ledger_state().values():
        if it.get("status") not in ("verified", "failed"):
            continue
        pred = _f((it.get("impact") or {}).get("usd_day"))
        ev = (it.get("evals") or [{}])[-1]
        if pred > 0 and ev.get("delta_usd_day") is not None:
            by_kind[it.get("kind") or "?"].append(_f(ev["delta_usd_day"]) / pred)
    return {k: {"n": len(v), "median_ratio": round(sorted(v)[len(v) // 2], 3)} for k, v in by_kind.items()}


def sec_moat(day: date) -> dict:
    os.makedirs(MOAT_DIR, exist_ok=True)
    path = os.path.join(MOAT_DIR, "family_daily.csv")
    rows = {(r["day"], r["family"]): r for r in _read_rows(path)}
    have_days = {d for d, _ in rows}
    iso = day.isoformat()
    totals = all_day_totals()
    archived = [d for d in archive_days() if d <= iso and (totals.get(d) or {}).get("ok", True)]
    todo = [d for d in archived if d not in have_days or d == iso]
    share_days = {iso} if have_days else set(archived[-(MOAT_SHARE_BACKFILL + 1):])
    added = 0
    for d in todo:
        fr = family_rows_for(d)
        sh = cycle_share(date.fromisoformat(d)) if d in share_days else {}
        for f, a in fr.items():
            old = rows.get((d, f)) or {}
            row = {"day": d, "family": f, "markets": int(a.get("markets", 0)),
                   "markets_rew": int(a.get("markets_rew", 0))}
            for k in ("rew", "pnl", "net", "fills", "cts", "rest", "mk", "mk_cts", "pnl_new",
                      "pnl_carry") + FX_KEYS:
                row[k] = round(_f(a.get(k)), 4)
            s = sh.get(f) or {}
            row["share"] = s.get("share", old.get("share") or None)
            row["pool_cov"] = s.get("pool_cov", old.get("pool_cov") or None)
            rows[(d, f)] = row
            added += 1
    split_filled = backfill_family_split(rows, archived, day)
    ordered = [rows[k] for k in sorted(rows)]
    _write_rows(path, ordered, FAMILY_DAILY_COLS)
    priors = compute_priors(ordered, day)
    _write_json(os.path.join(MOAT_DIR, "priors.json"), priors)
    edge = edge_watch(ordered, day)
    # the hourly moat: the review day's hours (this pass is shared) and a few
    # missing days of the quoted-windows scan's window
    hourly = ensure_hourly(day)
    playbook = os.path.join(MOAT_DIR, "playbook.md")
    try:
        with open(playbook, encoding="utf-8") as fh:
            n_rules = sum(1 for l in fh if l.startswith("- "))
    except OSError:
        n_rules = 0
    days = sorted({r["day"] for r in ordered})
    try:
        hourly_files = sorted(n for n in os.listdir(os.path.join(MOAT_DIR, "hourly")) if n.endswith(".csv"))
    except OSError:
        hourly_files = []
    assets = {
        "family_days": len(ordered), "days": len(days), "first_day": days[0] if days else None,
        "share_days": len({r["day"] for r in ordered if r.get("share") not in (None, "")}),
        "hourly_days": len(hourly_files), "hourly_first": hourly_files[0][:10] if hourly_files else None,
        "predictions": sum(1 for _ in _iter_jsonl(os.path.join(REVIEW_DIR, "counterfactual.jsonl"))),
        "findings": len(ledger_state()), "playbook_rules": n_rules,
        "signatures": len(_load_json(os.path.join(REVIEW_DIR, "error_signatures.json"), {}) or {}),
        "config_versions": sum(1 for _ in _iter_jsonl(os.path.join(REVIEW_DIR, "config_manifest.jsonl"))),
    }
    today = [r for r in ordered if r["day"] == iso]
    return {"assets": assets, "rows_added": added, "split_filled": split_filled,
            "edge": [e for e in edge if e["verdict"] != "steady"][:10],
            "edge_steady": sum(1 for e in edge if e["verdict"] == "steady"),
            "priors_book": priors["book"],
            # every family, best net first: a cut drops the worst, the ones a
            # reader needs (R-261125-04: 12 of 15 printed, the 3 losers cut)
            "priors_top": sorted(({"family": f, **v["prior"], "days": v["days"]}
                                  for f, v in priors["families"].items()),
                                 key=lambda x: -_f(x.get("net_per_1k"))),
            "share_today": {r["family"]: r.get("share") for r in today if r.get("share") not in (None, "")},
            "review_calibration": review_calibration(),
            "hourly": hourly,
            "backup": backup_status()}


BACKUP_STALE_H = 36                 # the backup runs daily after the email: older than this is late


def backup_status(now: Optional[float] = None) -> dict:
    """The moat's BigQuery backup, from the last imm_review_backup.py run
    (backup_state.json; review R-261124-20): ok / FAILED / off / never run,
    how old, what it added, the copy's row counts, and any refusal."""
    st = _load_json(os.path.join(REVIEW_DIR, "backup_state.json"))
    if not isinstance(st, dict):
        return {"state": "never run"}
    at = _ts_of(st.get("at"))
    age = round(((now or time.time()) - at) / 3600, 1) if at else None
    state = "off" if st.get("off") else ("ok" if st.get("ok") else "FAILED")
    if state == "ok" and age is not None and age > BACKUP_STALE_H:
        state = "stale"
    return {"state": state, "at": et_str(at, "%Y-%m-%d %H:%M") if at else None, "age_h": age,
            "dataset": st.get("dataset"), "added": st.get("added") or {}, "totals": st.get("totals") or {},
            "errors": (st.get("errors") or [])[:5], "refused": (st.get("refused") or [])[:5],
            "secs": st.get("secs")}


# ---------------------------------------------------------------------------
# 11. The review itself: how it compounds. Jack 2026-11-26: "what else should
# this skill be doing daily to compound and improve itself? everyday it should
# ask itself this question and come with opportunities".
#
# The skill answers that question on every run (SKILL.md step 8, findings.json
# "compound"). This section hands it facts instead of a blank page:
#   record    its own score: precision, false positives, Jack's decisions,
#             approved but never applied, verified $/day
#   outside   what landed on the review day that the review did not raise:
#             commits naming no ledger id, memory notes other sessions wrote
#   overlaps  open items someone else acted on (a shared series, file or id)
#   runs      the last runs' cost and friction, from their own tool traces
#   repeated  analysis done by hand in two or more runs: belongs in collect
#   budget    this collect's section times against the launcher's limits
#   backlog   the open compound items, so a run never proposes one twice
#   watches   the read-only checks the review added itself, evaluated now
# ---------------------------------------------------------------------------

SELF_QUESTION = "What else should this review be doing, daily, to compound and improve itself?"
SELF_RUNS = 3                # tool traces read for repeated manual work
WATCH_TYPES = ("log", "sink", "file_age", "json", "family")
WATCH_MAX_NEW = 5            # per run
WATCH_MAX_ACTIVE = 60
WATCH_SINK_MAX_BYTES = 250 * 1024 * 1024
WATCH_STALE_DAYS = 30        # never fired in this long: the weekly pass proposes retiring it
FAMILY_METRICS = ("net", "rew", "pnl", "fills", "cts", "rest", "markets", "tax", "share",
                  "pnl_new", "pnl_carry", "net_new")
# pnl_new / pnl_carry: the family's trading split into the day's new fills and its carry
# (R-261208-08); net_new = rewards + new fills, the quoting result without old inventory
# re-marking. A day with no split stored (older rows) is skipped, not read as 0.
FAMILY_SPLIT_METRICS = ("pnl_new", "pnl_carry", "net_new")
_GENERIC_FILES = {"incentive_mm.py", "test_incentive_mm.py", "imm_review.py", "send_imm_review.py",
                  "test_imm_review.py", "run_incentive_mm.ps1"}
_TOKEN_RX = re.compile(r"\bKX[A-Z0-9]{2,}\b|\b[A-Za-z][A-Za-z0-9_]*\.(?:py|ps1)\b")
_SRC_NAMES = tuple(sorted(set(SINKS) | {"gap_scans", "day_archive", "family_daily", "priors", "program_history",
                                        "evidence", "ledger", "markets_meta", "imm_dashboard_summary",
                                        "status_incentive_mm", "claude_stream", "watch_results"},
                          key=len, reverse=True))
_SRC_RX = re.compile(r"(?<![A-Za-z0-9])(" + "|".join(re.escape(n) for n in _SRC_NAMES)
                     + r")(?=[_.\-/\\$*{\s'\"]|$)|(incentive-mm-(?:\d|\*|\$))")
# the runbook's own tools, repeated by design
_INTENDED = ("imm_review ledger", "imm_review measure", "imm_review collect", "imm_review put",
             "git log", "git show", "git diff", "ls", "wc", "head", "tail", "cat", "echo")


def launcher_limits() -> dict:
    """The launcher's time limits, read from the script beside this file."""
    out = {"collect_min": 25.0, "claude_min": 100.0}
    try:
        with open(os.path.join(HERE, "run_imm_daily_review.ps1"), encoding="utf-8", errors="replace") as fh:
            txt = fh.read()
    except OSError:
        return out
    for k, var in (("collect_min", "CollectTimeoutMin"), ("claude_min", "ClaudeTimeoutMin")):
        m = re.search(r"\$" + var + r"\s*=\s*(\d+(?:\.\d+)?)", txt)
        if m:
            out[k] = float(m.group(1))
    return out


def _one_line(s, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[:n - 3] + "..."


def _sources(cmd: str) -> List[str]:
    out = set()
    for a, b in _SRC_RX.findall(cmd or ""):
        out.add("bot log" if b else a)
    return sorted(out)


def cmd_kind(cmd: str) -> str:
    """A Bash command reduced to what it was for: 'python snippet on fills+marks',
    'grep on orders', 'imm_review measure', 'assembling an output file'."""
    c = re.sub(r"^(?:\s*cd\s+\S+\s*(?:&&|;)\s*)+", "", (cmd or "").strip())
    words = c.split("\n", 1)[0].split()
    if not words:
        return "?"
    src = "+".join(_sources(c)[:4])
    on = f" on {src}" if src else ""
    w0 = words[0]
    if re.match(r"^[A-Za-z_]+=", w0) and re.search(r"cat\s*>>?|:\s*>", c):
        return "assembling an output file in chunks"
    if w0 in ("python", "python3", "py", "python.exe"):
        rest = [w for w in words[1:] if not w.startswith("-I")]
        if rest and rest[0].endswith(".py"):
            script = os.path.basename(rest[0])[:-3]
            sub = rest[1] if len(rest) > 1 and not rest[1].startswith(("-", "<", "|", ">")) else ""
            return f"{script} {sub}".strip()
        return "python snippet" + on
    if w0 == "git":
        return "git " + (words[1] if len(words) > 1 else "")
    if w0 in ("for", "while", "if"):
        return "shell loop" + on
    return w0 + on


def run_trace(day_iso: str) -> Optional[dict]:
    """What one unattended run did, from its stream-json tool trace and run.log."""
    d = os.path.join(REVIEW_DIR, day_iso)
    path = os.path.join(d, "claude_stream.jsonl")
    if not os.path.exists(path):
        return None
    tools: Counter = Counter()
    kinds: Counter = Counter()
    errors: List[dict] = []
    calls: Dict[str, str] = {}
    denials = 0
    result: dict = {}
    for r in _iter_jsonl(path):
        t = r.get("type")
        if t == "assistant":
            for b in (r.get("message") or {}).get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                name = b.get("name") or "?"
                tools[name] += 1
                inp = b.get("input") or {}
                if name == "Bash":
                    cmd = str(inp.get("command") or "")
                    kinds[cmd_kind(cmd)] += 1
                    calls[b.get("id") or ""] = cmd
                else:
                    calls[b.get("id") or ""] = f"{name} {inp.get('file_path') or inp.get('pattern') or ''}"
        elif t == "user":
            for b in (r.get("message") or {}).get("content") or []:
                if not (isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error")):
                    continue
                txt = b.get("content")
                if isinstance(txt, list):
                    txt = " ".join(str(x.get("text") or "") for x in txt if isinstance(x, dict))
                txt = str(txt or "")
                if "Permission to use" in txt or "has been denied" in txt:
                    denials += 1
                errors.append({"cmd": _one_line(calls.get(b.get("tool_use_id") or "", "?"), 140),
                               "error": _one_line(txt, 200)})
        elif t == "result":
            result = r
    usage = result.get("usage") or {}
    out = {"day": day_iso, "turns": result.get("num_turns"),
           "minutes": round(_f(result.get("duration_ms")) / 60000.0, 1) if result.get("duration_ms") else None,
           "cost_usd": round(_f(result.get("total_cost_usd")), 2) if result.get("total_cost_usd") is not None else None,
           "output_tokens": usage.get("output_tokens"), "is_error": result.get("is_error"),
           "tools": dict(tools.most_common()), "bash": sum(kinds.values()),
           "kinds": dict(kinds.most_common()), "errors": errors[:8], "n_errors": len(errors),
           "denials": denials,
           "output_calls": kinds.get("assembling an output file in chunks", 0) + kinds.get("imm_review put", 0)}
    try:
        with open(os.path.join(d, "run.log"), encoding="utf-8-sig", errors="replace") as fh:
            log = fh.read()
        m = re.search(r"collect exit=(\S+) timedout=(\S+): evidence for \S+ in ([\d.]+)s", log)
        if m:
            out["collect_secs"] = _f(m.group(3))
            out["collect_timedout"] = m.group(2) == "True"
        m = re.search(r"=== done in (\d+) min, exit=(\d+)", log)
        if m:
            out["total_min"], out["exit"] = int(m.group(1)), int(m.group(2))
        out["fallback"] = "analysis did not run" in log      # the fallback email's subject
        out["tripwire"] = "TRIPWIRE" in log
    except OSError:
        pass
    return out


def repeated_manual(traces: List[dict]) -> List[dict]:
    """Command kinds done by hand in 2+ of the traced runs (3+ calls in all),
    the runbook's own tools aside: analysis the collector should do instead."""
    per: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
    for tr in traces:
        for k, n in (tr.get("kinds") or {}).items():
            per[k].append((tr["day"], int(n)))
    out = []
    for k, lst in per.items():
        if k.startswith(_INTENDED) or k == "?":
            continue
        tot = sum(n for _, n in lst)
        if len(lst) >= 2 and tot >= 3:
            out.append({"kind": k, "runs": len(lst), "calls": tot, "days": [d for d, _ in lst]})
    out.sort(key=lambda x: (-x["calls"], x["kind"]))
    return out[:12]


def _frontmatter(path: str) -> dict:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(4000)
    except OSError:
        return {}
    out = {}
    if head.startswith("---"):
        for line in head.split("\n")[1:40]:
            if line.strip() == "---":
                break
            m = re.match(r"^(name|description):\s*(.*)$", line)
            if m:
                out[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return out


def memory_notes(day: date) -> List[dict]:
    """Project memory notes written or updated from the start of the ET day to
    this run (at most 6 h past the day): what other sessions found, fixed or
    decided with Jack. A note touched again after that drops out of the list."""
    s, e = et_bounds(day)
    e = min(time.time(), e + 6 * 3600)
    out = []
    try:
        names = os.listdir(MEMORY_DIR)
    except OSError:
        return out
    for n in names:
        if not n.endswith(".md") or n == "MEMORY.md":
            continue
        p = os.path.join(MEMORY_DIR, n)
        try:
            m = os.path.getmtime(p)
        except OSError:
            continue
        if s <= m < e:
            fm = _frontmatter(p)
            out.append({"file": n, "name": fm.get("name") or n[:-3], "at": et_str(m),
                        "description": _one_line(fm.get("description"), 240)})
    out.sort(key=lambda x: x["at"])
    return out[:25]


# merges and the nightly high-temp digest are bookkeeping, never a miss
_NOT_A_CHANGE = re.compile(r"^(?:Merge |High-temp digest for )")


def _item_tokens(it: dict) -> set:
    text = " ".join(str(it.get(k) or "") for k in ("title", "summary", "fingerprint")) + " " + \
        json.dumps(it.get("plan") or {}) + " " + " ".join(str(x) for x in it.get("evidence") or [])
    return {t for t in _TOKEN_RX.findall(text) if t not in _GENERIC_FILES}


def overlaps(items: Dict[str, dict], commits: List[dict], notes: List[dict]) -> List[dict]:
    """Open items that a commit or a memory note of the day touched: the same
    series or file, or the note names the id. Someone else acting on a finding
    either confirms it, supersedes it or diagnoses it differently."""
    out = []
    srcs = []
    for c in commits:
        if _NOT_A_CHANGE.match(c.get("subject") or ""):
            continue
        toks = set(_TOKEN_RX.findall(c.get("subject", "") + " " + c.get("body", ""))) | \
            {os.path.basename(n) for n in c.get("names") or []}
        srcs.append((f"commit {c['sha']}", c.get("subject", ""), toks - _GENERIC_FILES,
                     set(c.get("mentions") or []), set(c.get("ids") or [])))
    for n in notes:
        text = f"{n.get('name')} {n.get('description')}"
        srcs.append((f"memory {n['file']}", n.get("description", ""), set(_TOKEN_RX.findall(text)) - _GENERIC_FILES,
                     set(LEDGER_ID.findall(text)), set()))
    for iid, it in sorted(items.items()):
        if it.get("status") in TERMINAL:
            continue
        mine = _item_tokens(it)
        hits = []
        for label, text, toks, ids, shipped_by in srcs:
            if iid in shipped_by:
                continue        # the commit that shipped it: the ledger already knows
            if iid in ids and it.get("status") == "shipped" and label.startswith("memory"):
                continue        # a note recording its own ship
            hit = sorted(mine & toks)
            if iid in ids or hit:
                hits.append({"id": iid, "title": _one_line(it.get("title"), 100), "by": label,
                             "what": _one_line(text, 160),
                             "match": "names the id" if iid in ids else ", ".join(hit[:4])})
        # an item that names the id outranks a shared series; 3 leads an item at most
        hits.sort(key=lambda h: h["match"] != "names the id")
        out += hits[:3]
    out.sort(key=lambda h: h["match"] != "names the id")
    return out[:20]


def self_record(day: date) -> dict:
    items = ledger_state()
    st = ledger_stats()
    approved = []
    lags = []
    for iid, it in items.items():
        decs = it.get("decisions") or []
        if decs and it.get("first_seen"):
            t0 = _ts_of(decs[0].get("ts"))
            if t0:
                lags.append((datetime.fromtimestamp(t0, ET).date() - date.fromisoformat(it["first_seen"])).days)
        if it.get("status") == "approved":
            at = _ts_of(decs[-1].get("ts")) if decs else None
            approved.append({"id": iid, "title": _one_line(it.get("title"), 100),
                             "days": (day - datetime.fromtimestamp(at, ET).date()).days if at else None})
    proposed = [(day - date.fromisoformat(it["first_seen"])).days for it in items.values()
                if it.get("status") == "proposed" and it.get("first_seen")]
    by_kind: Dict[str, Counter] = defaultdict(Counter)
    for it in items.values():
        k = it.get("kind") or "?"
        by_kind[k]["raised"] += 1
        if any(d.get("status") == "approved" for d in it.get("decisions") or []):
            by_kind[k]["approved"] += 1
        if any(d.get("status") == "rejected" for d in it.get("decisions") or []):
            by_kind[k]["rejected"] += 1
        if it.get("status") in ("verified", "failed"):
            by_kind[k][it["status"]] += 1
        if _is_false_positive(it):
            by_kind[k]["false_positive"] += 1
    return {"stats": st, "approved_unapplied": approved,
            "proposed": len(proposed), "oldest_proposed_days": max(proposed) if proposed else None,
            "decision_lag_days": sorted(lags)[len(lags) // 2] if lags else None,
            "by_kind": {k: dict(v) for k, v in sorted(by_kind.items())}}


def self_budget(ev: dict, traces: List[dict]) -> dict:
    lim = launcher_limits()
    secs = {k: v.get("_secs") for k, v in ev.items() if isinstance(v, dict) and v.get("_secs") is not None}
    elapsed = time.time() - _f(ev.get("generated"), time.time())
    prev = [{"day": t["day"], "collect_secs": t.get("collect_secs"), "claude_min": t.get("minutes"),
             "total_min": t.get("total_min")} for t in traces]
    return {"collect_limit_s": lim["collect_min"] * 60, "claude_limit_min": lim["claude_min"],
            "collect_so_far_s": round(elapsed, 1),
            "collect_pct": round(elapsed / (lim["collect_min"] * 60), 3) if lim["collect_min"] else None,
            "slowest": sorted(secs.items(), key=lambda kv: -_f(kv[1]))[:5], "previous": prev}


# --- watches: the review's own read-only checks (findings.json "watches") ---

def watches_path() -> str:
    return os.path.join(REVIEW_DIR, "watches.json")


def load_watches() -> List[dict]:
    d = _load_json(watches_path(), {}) or {}
    return [w for w in (d.get("watches") or []) if isinstance(w, dict) and w.get("id")]


def _save_watches(ws: List[dict]) -> None:
    _write_json(watches_path(), {"updated": _now_iso(), "watches": ws})


def _safe_path(rel) -> Optional[str]:
    """A watch reads only under run-logs: a relative path that stays inside."""
    rel = str(rel or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or ".." in rel.split("/"):
        return None
    root = os.path.normpath(RUN_LOGS)
    full = os.path.normpath(os.path.join(root, rel))
    return full if full.startswith(root + os.sep) else None


def _num_or_none(v) -> Optional[float]:
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def clean_watch(w: dict) -> Tuple[Optional[dict], str]:
    t = w.get("type")
    if t not in WATCH_TYPES:
        return None, f"type must be one of {', '.join(WATCH_TYPES)}"
    title = _one_line(w.get("title"), 160)
    if not title:
        return None, "needs a title: what it guards against"
    lo, hi = _num_or_none(w.get("min")), _num_or_none(w.get("max"))
    if t == "file_age":
        hi = _num_or_none(w.get("max_hours", w.get("max")))
    if lo is None and hi is None:
        return None, "needs min and/or max (file_age: max_hours)"
    sev = str(w.get("severity") or "P2").upper()
    out = {"type": t, "title": title, "why": _one_line(w.get("why"), 200),
           "severity": sev if sev in ("P0", "P1", "P2", "P3") else "P2",
           "min": lo, "max": hi, "expires": _iso_day(w.get("expires"))}
    if t == "log":
        c = str(w.get("contains") or "")
        if not 3 <= len(c) <= 200:
            return None, "log: 'contains' must be a literal of 3-200 characters (it prefilters every line)"
        out["contains"] = c
        if w.get("regex"):
            rx = str(w["regex"])[:200]
            try:
                re.compile(rx)
            except re.error as e:
                return None, f"log: bad regex: {e}"
            out["regex"] = rx
    elif t == "sink":
        name = str(w.get("sink") or "")
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", name):
            return None, "sink: a sink name like fills, toxic_halts (files <sink>_<UTC date>.jsonl)"
        out["sink"] = name
        if w.get("contains"):
            out["contains"] = str(w["contains"])[:200]
        if w.get("field"):
            out["field"] = str(w["field"])[:60]
            out["equals"] = None if w.get("equals") is None else str(w.get("equals"))[:120]
    elif t in ("file_age", "json"):
        if not _safe_path(w.get("path")):
            return None, f"{t}: 'path' must be relative to run-logs, e.g. incentive-mm/status_incentive_mm.json"
        out["path"] = str(w["path"]).replace("\\", "/")
        if t == "json":
            key = str(w.get("key") or "")
            if not re.fullmatch(r"[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+){0,6}", key):
                return None, "json: 'key' is a dotted path, e.g. reward.paid_today"
            out["key"] = key
    elif t == "family":
        fam, metric = str(w.get("family") or "").strip(), str(w.get("metric") or "")
        if not fam or metric not in FAMILY_METRICS:
            return None, f"family: needs 'family' and a metric in {', '.join(FAMILY_METRICS)}"
        out.update({"family": fam[:80], "metric": metric,
                    "days": int(min(30, max(1, _f(w.get("days"), 1))))})
    return out, ""


def _watch_spec(w: dict) -> str:
    return json.dumps({k: w.get(k) for k in sorted(w) if k in (
        "type", "contains", "regex", "sink", "field", "equals", "path", "key", "family", "metric", "days",
        "min", "max")}, sort_keys=True)


def watches_ingest(day: date, adds: list, retires: list) -> dict:
    """Add, update or retire the review's own watches. They only read run-logs,
    so the review may add them unattended; they never touch the bot."""
    ws = load_watches()
    by_id = {w["id"]: w for w in ws}
    active = [w for w in ws if not w.get("retired")]
    pre = "W-" + day.strftime("%y%m%d") + "-"
    added, updated, retired, rejected = [], [], [], []
    for raw in (adds or [])[:20]:
        if not isinstance(raw, dict):
            continue
        cw, err = clean_watch(raw)
        if cw is None:
            rejected.append({"title": _one_line(raw.get("title"), 80), "why": err})
            continue
        spec = _watch_spec(cw)
        if raw.get("id") in by_id:
            by_id[raw["id"]].update(cw, spec=spec, updated=day.isoformat())
            by_id[raw["id"]].pop("retired", None)
            updated.append(raw["id"])
            continue
        dup = next((w for w in active if w.get("spec") == spec), None)
        if dup:
            dup.update({"title": cw["title"], "why": cw["why"] or dup.get("why"), "updated": day.isoformat()})
            updated.append(dup["id"])
            continue
        if len(added) >= WATCH_MAX_NEW or len(active) >= WATCH_MAX_ACTIVE:
            rejected.append({"title": cw["title"][:80], "why": f"limit: {WATCH_MAX_NEW} new a run, "
                                                             f"{WATCH_MAX_ACTIVE} active"})
            continue
        n = sum(1 for k in by_id if k.startswith(pre)) + 1
        w = dict(cw, id=f"{pre}{n:02d}", added=day.isoformat(), spec=spec)
        ws.append(w)
        active.append(w)
        by_id[w["id"]] = w
        added.append(w["id"])
    for r in retires or []:
        rid = r.get("id") if isinstance(r, dict) else r
        if rid in by_id and not by_id[rid].get("retired"):
            by_id[rid]["retired"] = day.isoformat()
            by_id[rid]["retire_note"] = _one_line(r.get("note") if isinstance(r, dict) else "", 200)
            retired.append(rid)
    if added or updated or retired:
        _save_watches(ws)
    return {"added": added, "updated": updated, "retired": retired, "rejected": rejected}


def _log_watch_counts(day: date, ws: List[dict]) -> Dict[str, int]:
    s, e = et_bounds(day)
    needles = [(w["id"], w["contains"].encode("utf-8"), re.compile(w["regex"].encode("utf-8")) if w.get("regex") else None)
               for w in ws]
    counts = {w["id"]: 0 for w in ws}
    for p in _bot_log_files(day):
        try:
            fh = open(p, "rb")
        except OSError:
            continue
        with fh:
            for raw in fh:
                hits = [(wid, rx) for wid, nd, rx in needles if nd in raw]
                if not hits:
                    continue
                m = LOG_TS.match(raw)
                if not m:
                    continue
                try:
                    ts = datetime.strptime(m.group(1).decode() + " " + ":".join(g.decode() for g in m.groups()[1:]),
                                           "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
                except ValueError:
                    continue
                if not (s <= ts < e):
                    continue
                for wid, rx in hits:
                    if rx is None or rx.search(raw):
                        counts[wid] += 1
    return counts


def _sink_watch_count(day: date, w: dict) -> float:
    s, e = et_bounds(day)
    nd = (w.get("contains") or "").encode("utf-8")
    n = 0
    found = False
    for u in utc_dates(day):
        p = imm_logfiles.resolve(os.path.join(STATUS_DIR, f"{w['sink']}_{u}.jsonl"))
        try:
            size = os.path.getsize(p)
        except OSError:
            continue
        found = True
        if size > WATCH_SINK_MAX_BYTES:
            raise ValueError(f"{os.path.basename(p)} is {size / 1e6:.0f} MB: too big for a watch "
                             "(propose a collector check instead)")
        with imm_logfiles.open_bin(p) as fh:
            for raw in fh:
                if nd and nd not in raw:
                    continue
                try:
                    r = json.loads(raw)
                except ValueError:
                    continue
                ts = _ts_of(r.get("ts") if isinstance(r, dict) else None)
                if ts is None or not (s <= ts < e):
                    continue
                if w.get("field") and str(r.get(w["field"])) != str(w.get("equals")):
                    continue
                n += 1
    if not found:
        raise ValueError(f"no {w['sink']}_<UTC date>.jsonl file for the day")
    return float(n)


def _family_value(day: date, w: dict) -> Optional[float]:
    lo = (day - timedelta(days=w.get("days", 1) - 1)).isoformat()
    rows = [r for r in _read_rows(os.path.join(MOAT_DIR, "family_daily.csv"))
            if lo <= r.get("day", "") <= day.isoformat() and r.get("family") == w["family"]]
    if not rows:
        return None
    m = w["metric"]
    if m in FAMILY_SPLIT_METRICS:
        rows = [r for r in rows if r.get("pnl_new") not in (None, "")]
        if not rows:
            return None
        if m == "net_new":
            return sum(_f(r.get("rew")) + _f(r.get("pnl_new")) for r in rows)
        return sum(_f(r.get(m)) for r in rows)
    if m == "tax":
        rew = sum(_f(r.get("rew")) for r in rows)
        return -sum(_f(r.get("pnl")) for r in rows) / rew if rew > 0 else None
    if m == "share":
        xs = [_f(r["share"]) for r in rows if r.get("share") not in (None, "")]
        return sum(xs) / len(xs) if xs else None
    return sum(_f(r.get(m)) for r in rows)


def _json_value(w: dict) -> Optional[float]:
    obj = _load_json(_safe_path(w["path"]))
    for k in w["key"].split("."):
        if isinstance(obj, dict):
            obj = obj.get(k)
        elif isinstance(obj, list) and k.isdigit() and int(k) < len(obj):
            obj = obj[int(k)]
        else:
            return None
    if isinstance(obj, bool):
        return float(obj)
    return _num_or_none(obj)


def eval_watches(day: date, record: bool = True) -> dict:
    """Evaluate every active watch for the ET day. FIRING = outside its bounds
    (or its input is missing). Results append to watch_results.jsonl, the
    history the weekly pass reads (never fired in 30 days -> retire)."""
    if os.environ.get("IMM_REVIEW_WATCHES", "1") == "0":
        return {"off": True, "results": [], "firing": [], "errors": []}
    iso = day.isoformat()
    all_ws = load_watches()
    ws = [w for w in all_ws if not w.get("retired") and not (w.get("expires") and w["expires"] < iso)]
    results = []
    logw = [w for w in ws if w.get("type") == "log"]
    counts: Dict[str, int] = {}
    log_err = None
    if logw:
        try:
            counts = _log_watch_counts(day, logw)
        except Exception as e:   # pragma: no cover - a log read failure is reported, never fatal
            log_err = f"{type(e).__name__}: {e}"
    for w in ws:
        res = {"id": w["id"], "title": w.get("title"), "type": w.get("type"), "min": w.get("min"),
               "max": w.get("max"), "severity": w.get("severity"), "why": w.get("why"), "added": w.get("added")}
        try:
            t = w.get("type")
            if t == "log":
                if log_err:
                    raise ValueError(log_err)
                val = float(counts.get(w["id"], 0))
            elif t == "sink":
                val = _sink_watch_count(day, w)
            elif t == "file_age":
                p = _safe_path(w.get("path"))
                val = (time.time() - os.path.getmtime(p)) / 3600.0 if p and os.path.exists(p) else None
            elif t == "json":
                val = _json_value(w)
            elif t == "family":
                val = _family_value(day, w)
            else:
                raise ValueError(f"unknown type {t}")
            ok = val is not None and (w.get("min") is None or val >= w["min"]) and \
                (w.get("max") is None or val <= w["max"])
            res.update({"value": None if val is None else round(val, 4), "state": "ok" if ok else "FIRING"})
            if val is None:
                res["note"] = "input missing"
        except Exception as e:
            res.update({"value": None, "state": "error", "error": _one_line(f"{type(e).__name__}: {e}", 200)})
        results.append(res)
    hist_path = os.path.join(REVIEW_DIR, "watch_results.jsonl")
    if record and results:
        os.makedirs(REVIEW_DIR, exist_ok=True)
        with open(hist_path, "a", encoding="utf-8") as fh:
            for r in results:
                fh.write(json.dumps({"day": iso, "id": r["id"], "state": r["state"], "value": r.get("value")}) + "\n")
    last: Dict[Tuple[str, str], str] = {}
    for r in _iter_jsonl(hist_path):
        if r.get("day") and r.get("id"):
            last[(r["day"], r["id"])] = r.get("state") or ""
    fires: Counter = Counter()
    evals: Counter = Counter()
    for (d, wid), stt in last.items():
        evals[wid] += 1
        if stt == "FIRING":
            fires[wid] += 1
    stale = [w["id"] for w in ws if fires[w["id"]] == 0 and w.get("added")
             and (day - date.fromisoformat(w["added"])).days >= WATCH_STALE_DAYS]
    return {"active": len(ws), "retired": sum(1 for w in all_ws if w.get("retired")),
            "results": results, "firing": [r for r in results if r["state"] == "FIRING"],
            "errors": [r for r in results if r["state"] == "error"],
            "fires": {k: fires[k] for k in sorted(fires)}, "evals": {k: evals[k] for k in sorted(evals)},
            "stale": stale}


def sec_self(day: date, ev: dict) -> dict:
    iso = day.isoformat()
    items = ledger_state()
    commits = ((ev.get("changes") or {}).get("commits")) or []
    if not commits and "changes" not in ev:
        commits = sec_changes(day).get("commits") or []
    notes = memory_notes(day)
    # the runs before this one: D's own run has not happened yet when collect runs
    traces = []
    for back in range(0, SELF_RUNS + 4):
        tr = run_trace((day - timedelta(days=back)).isoformat())
        if tr:
            traces.append(tr)
        if len(traces) >= SELF_RUNS:
            break
    backlog = []
    for iid, it in sorted(items.items()):
        if it.get("status") in TERMINAL or not (it.get("compound") or it.get("kind") == "review"):
            continue
        backlog.append({"id": iid, "status": it.get("status"), "title": _one_line(it.get("title"), 110),
                        "compound": bool(it.get("compound")), "self_apply": it.get("self_apply"),
                        "age": (day - date.fromisoformat(it["first_seen"])).days if it.get("first_seen") else None,
                        "seen": len(it.get("seen_days") or [])})
    return {"question": SELF_QUESTION, "record": self_record(day),
            "outside": {"commits": [{k: c.get(k) for k in ("sha", "at", "subject", "bot", "mentions")}
                                    for c in commits if not c.get("ids")
                                    and not _NOT_A_CHANGE.match(c.get("subject") or "")][:20],
                        "memory": notes},
            "overlaps": overlaps(items, commits, notes),
            "rechecks": [d for d in ledger_due(day) if d.get("why") == "recheck"],
            "runs": [{k: v for k, v in t.items() if k != "kinds"} for t in traces],
            "repeated": repeated_manual(traces),
            "budget": self_budget(ev, traces),
            "backlog": backlog[:30],
            "watches": eval_watches(day)}


# ---------------------------------------------------------------------------
# 12. The change registry: every IMM change, measured at 7 days. Jack
# 2026-11-26: "Yes, build it" (the registry, so every IMM commit gets measured
# at 7 days, not only the review's own: 11 of the 12 bot commits since 11/25
# came from outside the review, and nothing measured whether they worked).
#
# REGISTER  every commit on main or origin/main that changes what the bot
#           does: the bot file, its launcher, a repo module the bot or an
#           input writer imports, a writer of a file the bot reads
#           (INPUT_FILES); and every IMM_* env change a bot run started with
#           (config_history). The scope (series, events, waves, families it
#           should move) is guessed from what the commit names; the review
#           corrects it the next morning (findings.json "changes").
# LIVE      a bot or launcher commit: the first bot run that started on a HEAD
#           containing it (config_history git_sha). A run started on
#           uncommitted edits of the bot file (source_mtime after its HEAD
#           reached main) counts for the next bot commit made within 6 hours:
#           the apply-then-commit path (d4d28c2 ran from 15:57Z, committed
#           17:25Z). A module or writer commit is live when main has it (the
#           reflog); an env change, at the run that started with it.
# READOUT   the 7 full ET days after the live day against the 7 before, for
#           the scope, from the dashboard's day archive: net, rewards
#           (MODELLED), trading (MEASURED at the last trade), fills, $ resting;
#           program supply on the same series; the rest of the book over the
#           same days; other changes on overlapping series in either window as
#           confounds. Statistics a trading desk would accept (Jack 11/26:
#           "remember you're building the next jane street of prediction
#           markets"): an exact permutation p (every 7/7 split of the 14 days),
#           Benjamini-Hochberg across the readouts read out together (199 tests
#           at p < 0.05 give ~10 hits by chance), and the smallest move the
#           test could see (80% power). The provisional call (better / worse:
#           p <= 0.05, surviving FDR q 0.10, |delta| >= max($5, 15%)) is still a
#           before/after, not causal; "no clear change" on a test that cannot
#           see the expected move is "can't tell", and a holdout settles it.
# VERDICT   the skill judges each readout (worked / hurt / no-effect /
#           inconclusive / extend); a change that hurt becomes a revert
#           finding; extend reads it again at 14 days.
#
# File: daily_review/changes.jsonl, append-only ops register / live / scope /
# readout / verdict / skip, folded by registry_state().
# ---------------------------------------------------------------------------

REGISTRY_DAYS = 7                    # the readout horizon (Jack: "measured at 7 days")
REGISTRY_EXTEND_DAYS = 14            # a readout the review extends comes again at 14 days
REGISTRY_BACKFILL_DAYS = 30          # the first run registers this much history
REGISTRY_LOOKBACK_DAYS = 21          # later runs re-read this much (a branch merged late)
REGISTRY_DIRTY_SPAN_S = 6 * 3600     # a run on uncommitted bot edits: the next bot commit within this
REGISTRY_MIN_USD = 5.0               # a move under $5/day is no clear change, whatever its p
REGISTRY_MIN_FRAC = 0.15             # ... or under 15% of the before level
REGISTRY_P = 0.05                    # two-sided permutation p for a call
REGISTRY_FDR_Q = 0.10                # Benjamini-Hochberg across one collect's readouts
REGISTRY_PERM_EXACT = 20000          # enumerate every split up to this many (7/7 days: 3,432)
REGISTRY_PERM_SAMPLES = 20000        # else this many seeded random relabellings
REGISTRY_MDE_Z = 2.8                 # 1.96 + 0.84: the move seen 80% of the time at p 0.05
REGISTRY_EARLY_USD = 20.0            # early warning: down $20+/day at t <= -2.5 after 2+ days
REGISTRY_EARLY_T = 2.5
REGISTRY_SHOW = 15                   # readouts listed in the evidence per run (all are recorded)
BOT_FILE = "incentive_mm.py"
LAUNCHER_FILES = ("run_incentive_mm.ps1", "restart_imm.ps1")
# writers of files the bot reads that it does not import (post_vote_dead_books.json
# and the wave fairs, cheap_side_books.json, release_calendar_found.json, the
# upcoming list the weather writers read, the family verdicts and auto-series
# lists, the award / election date rows, the earnings cutoff overrides) and the
# repo data file it reads. Their own imports are not followed: pvd_scan pulls in
# the quote-gap and email modules, which change no input.
INPUT_FILES = ("pvd_scan.py", "pvd_waves.py", "pvd_wave_pace.py", "pvd_wave_tune.py", "pvd_marginal.py",
               "wave_fair.py", "cheap_scan.py", "imm_release_calendar.py", "imm_upcoming.py",
               "imm_family_watch.py", "imm_rows.py", "imm_earnings_overrides.py", "release_calendar.json")
# Modules the bot never imports but obeys through a file they write (R-261215-07): what may be
# quoted (the info-risk verdicts), the trials' lists, tonight's picks, the size steps, Vercel's
# weights, the Saturday size. bot_modules' import walk cannot see them, so b8f3c70 and e81da59
# (the roll-call-count hold, 12/15) changed what the bot quotes and never registered.
WRITER_FILES = ("imm_info_risk.py", "ca_ft_trial.py", "imm_astest_picks.py", "imm_quote_trials.py",
                "imm_size_steps.py", "vercel_blend_fit.py", "imm_saturday_tracker.py")
# imported by the bot, but a change there is display or the review itself; a
# family-rule change in imm_dashboard is registered by hand (`changes add SHA`)
NOT_BOT_FILES = ("imm_dashboard.py", "imm_review.py", "send_imm_review.py")
# OTHER BOTS' FILES (R-261201-11; Jack 2026-12-08: "yes build all five"). The crypto
# fleet's own modules reach the bot's import list only through crypto_event_fair's
# price helpers, so a commit to them alone registered as an IMM input and was read
# against the IMM's Crypto family: on 12/01 34a220d, a74c290 and 1195c59 read LOSING
# -$71.75 since live on a day that family took no fill. A commit whose bot files are
# all other bots' -- these four modules, the weather bots' and the portfolio digest's
# -- is registered skipped, "not the IMM". The wave tooling and crypto_event_fair.py
# (the IMM's own crypto fair) stay the IMM's. IMM_REVIEW_BOT_FILTER=0 turns it off.
OTHER_BOT_FILES = {"crypto_touch_mm.py": "the crypto fleet", "crypto_risk.py": "the crypto fleet",
                   "crypto_updown_mm.py": "the crypto fleet", "crypto_annual_mm.py": "the crypto fleet"}
OTHER_BOT_PREFIXES = (("high_temp_", "the weather bots"), ("low_temp_", "the weather bots"),
                      ("lowtemp_", "the weather bots"), ("kxhigh_", "the weather bots"),
                      ("weather_pnl", "the weather bots"), ("send_portfolio_digest", "the portfolio digest"))
CHANGE_VERDICTS = ("worked", "hurt", "no-effect", "inconclusive", "extend")
CHANGE_METRICS = ("net", "rew", "pnl", "fills", "cts", "rest", "keep", "keep:sweep-other")
# THE KEPT SIDES' OWN READOUT (Jack 2026-12-13: "1, 2, 4", item 1). A change to what
# the breakers leave up is judged on the kept orders' own outcome, read every day by
# imm_keep_report (evidence section 3c): the old pull had them dark, so the effect is
# that outcome against zero. A before/after of the book could not see it (the book's
# day swings ~100x the change). `keep` = every kept side; `keep:sweep-other` = the
# sweep breaker's kept sides on other markets (BREAKER_KEEP_SWEEP_EVENT).
KEEP_METRICS = ("keep", "keep:sweep-other")
_MONEY = ("net", "rew", "pnl")
_AGG_KEYS = ("rew", "pnl", "fills", "cts", "rest", "mt", "mt_cts", "m5", "m5_cts",   # append only: readers
             "cr", "cs")                                                            # index 0-4

# SINCE IT WENT LIVE (R-261126-07; Jack 2026-11-27: "fix these"): the readouts
# above wait 7 full days, and the early warnings need 2 days after the live
# day. Neither ever looks at the live day itself. On 11/26 Goodreads lost -$236
# on the afternoon four changes went live, and it was found by hand. Every
# change live in the last SINCE_LIVE_DAYS ET days is read from its live day: its
# scope's whole ET days since, against the scope's usual day (the SINCE_LIVE_BASE
# days before). IMM_REVIEW_SINCE_LIVE=0 turns it off.
SINCE_LIVE_DAYS = 3
SINCE_LIVE_BASE = 7
SINCE_LIVE_FLAG_USD = 50.0           # flag: net since live a $50+ loss AND $50+ under the usual
SINCE_LIVE_FLAG_MT_C = -10.0         # ... or a to-date mark-out of -10c a contract or worse
SINCE_LIVE_MIN_CTS = 20.0            # ... on at least this many contracts
SINCE_LIVE_SHOW = 15
_KX_RX = re.compile(r"\bKX[A-Z0-9]{2,}\b")
_WAVE_NAME_RX = re.compile(r"\bw\d{4}-[a-z0-9][a-z0-9-]*[a-z0-9]\b")
_IMPORT_RX = re.compile(r"^[ \t]*(?:from[ \t]+([A-Za-z_]\w*)[ \t.]|import[ \t]+([A-Za-z_][\w \t,.]*))", re.M)
_ENV_SECRET = re.compile(r"URL|KEY|TOKEN|SECRET|PASS|EMAIL|PHONE", re.I)
# words too generic to name a family on their own in a commit subject
_SCOPE_STOP = {"other", "general", "data", "company", "state", "international", "health", "candidates",
               "turnout", "food", "county", "earnings", "econ", "commodities", "energy", "awards", "trump",
               "the", "and", "new", "all", "space", "media", "prints"}
# words subjects use for a family that its rules do not spell (case-sensitive)
_SCOPE_WORDS = {"RT": {"series": ["KXRT"]}}


def bot_modules() -> set:
    """Repo modules the bot imports, transitively (`import X` or `from X import`
    naming an X.py in the repo), less NOT_BOT_FILES: the fair modules and the
    client libraries. A change there changes what the bot does at its next start. A
    module that reaches the bot through a file it writes is not here: WRITER_FILES."""
    global _BOT_MODULES
    if _BOT_MODULES is not None:
        return _BOT_MODULES
    seen: set = set()
    todo = [BOT_FILE]
    while todo and len(seen) < 500:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        try:
            with open(os.path.join(LIVE_REPO, f), encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        for m in _IMPORT_RX.finditer(txt):
            names = [m.group(1)] if m.group(1) else [p.strip().split()[0].split(".")[0]
                                                     for p in m.group(2).split(",") if p.strip()]
            for n in names:
                fn = n + ".py"
                if fn not in seen and fn not in NOT_BOT_FILES and os.path.isfile(os.path.join(LIVE_REPO, fn)):
                    todo.append(fn)
    _BOT_MODULES = seen - {BOT_FILE} - set(INPUT_FILES)
    return _BOT_MODULES


def change_kind(files: Iterable[str]) -> Optional[str]:
    """bot / launcher / input for a commit touching those files, else None."""
    names = {str(f).replace("\\", "/") for f in files}
    if BOT_FILE in names:
        return "bot"
    if names & set(LAUNCHER_FILES):
        return "launcher"
    mods = bot_modules()
    if any(n in mods or n in INPUT_FILES or n in WRITER_FILES for n in names):
        return "input"
    return None


def other_bot_of(name: str) -> Optional[str]:
    """The other bot a repo file belongs to (OTHER_BOT_FILES / OTHER_BOT_PREFIXES), else None."""
    n = str(name).replace("\\", "/")
    if n in OTHER_BOT_FILES:
        return OTHER_BOT_FILES[n]
    return next((who for p, who in OTHER_BOT_PREFIXES if n.startswith(p)), None)


def not_the_imm(files: Iterable[str]) -> Optional[str]:
    """Why a bot change is another bot's (R-261201-11), else None: every file that
    makes it a change (change_kind's) is another bot's. A commit with any IMM file
    in it -- the bot, its launcher, an input writer, a module only the IMM uses, a
    shared one -- stays the IMM's."""
    names = [str(f).replace("\\", "/") for f in files]
    mods = bot_modules()
    counted = [n for n in names if n == BOT_FILE or n in LAUNCHER_FILES or n in mods or n in INPUT_FILES
               or n in WRITER_FILES]
    if not counted:
        return None
    owners: Dict[str, List[str]] = {}
    for n in counted:
        who = other_bot_of(n)
        if who is None:
            return None
        owners.setdefault(who, []).append(n)
    return "not the IMM: " + "; ".join(f"{who}'{'' if who.endswith('s') else 's'} {', '.join(fs)}"
                                       for who, fs in owners.items())


def _family_aliases(series: Iterable[str]) -> Dict[str, Tuple[str, str]]:
    """{alias: ("families" | "groups", name)} for the families and groups the
    dashboard rules give `series`: each name, and its first word or two when
    distinctive ("Vercel shares" -> "vercel"; "Carbon Arc consumer" -> "carbon arc").
    A family wins an alias it shares with one of its groups."""
    pool: Dict[str, set] = {"families": set(), "groups": set()}
    for s in series:
        f, g = family_of(s)
        for kind, n in (("families", f), ("groups", g)):
            if n and n != s and not re.fullmatch(r"KX[A-Z0-9]+", n):
                pool[kind].add(n)
    out: Dict[str, Tuple[str, str]] = {}
    for kind in ("groups", "families"):
        for n in sorted(pool[kind]):
            words = re.findall(r"[A-Za-z][A-Za-z0-9]*", n)
            cands = {n.lower()}
            if len(words) >= 2:
                if len(words[0]) >= 4:
                    cands.add(words[0].lower())
                cands.add((words[0] + " " + words[1]).lower())
            for c in cands:
                if c in _SCOPE_STOP or len(c) < 3:
                    continue
                if kind == "families" or c not in out:
                    out[c] = (kind, n)
    return out


def _named_families(text: str, aliases: Dict[str, Tuple[str, str]]) -> Dict[str, List[str]]:
    """Families and groups `text` names: the longest alias wins where two overlap
    ("sports ladders" is the group, not the Sports family)."""
    low = (text or "").lower()
    hits = []
    for al, (kind, name) in aliases.items():
        for m in re.finditer(r"(?<![a-z0-9])" + re.escape(al) + r"(?![a-z0-9])", low):
            hits.append((m.start(), m.end(), kind, name))
    hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    taken: List[Tuple[int, int]] = []
    out: Dict[str, set] = {"families": set(), "groups": set()}
    for s, e, kind, name in hits:
        if any(s < te and ts < e for ts, te in taken):
            continue
        taken.append((s, e))
        out[kind].add(name)
    return {k: sorted(v) for k, v in out.items() if v}


def infer_scope(subject: str, body: str = "", aliases: Optional[Dict[str, Tuple[str, str]]] = None) -> dict:
    """What a commit should move, from what it names: series in the subject,
    families and groups the subject names, wave names; series named only in the
    body when the subject names nothing; else the whole book."""
    subj, body = subject or "", body or ""
    sc: dict = {}
    basis = []
    st = list(dict.fromkeys(_KX_RX.findall(subj)))
    if st:
        sc["series"] = st[:12]
        basis.append("series in the subject")
    # a family only when the subject names no series: "Carbon Arc TikTok Shop
    # series (KXHAUSTTS ...)" is those series, not all 149 Carbon Arc ones
    named = {} if st else _named_families(subj, aliases or {})
    if named:
        sc.update(named)
        basis.append("family in the subject")
    for word, extra in _SCOPE_WORDS.items():
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])", subj):
            for k, v in extra.items():
                sc[k] = sorted(set(sc.get(k) or []) | set(v))
            basis.append(f"'{word}' in the subject")
    waves = sorted(set(_WAVE_NAME_RX.findall(subj + " " + body)))
    if waves:
        sc["waves"] = waves[:6]
        basis.append("wave named")
    if not sc:
        bt = list(dict.fromkeys(_KX_RX.findall(body)))
        if bt:
            sc["series"] = bt[:12]
            basis.append("series in the body")
    if not sc:
        return {"book": True, "basis": "names no series, wave or family"}
    sc["basis"] = "; ".join(basis)
    return sc


def clean_scope(sc) -> Tuple[Optional[dict], str]:
    """A scope from findings.json or the CLI, or (None, why)."""
    if not isinstance(sc, dict):
        return None, "scope must be an object"
    if sc.get("book"):
        return {"book": True, "basis": str(sc.get("basis") or "the whole book")[:200]}, ""
    out: dict = {}
    for k in ("series", "events", "waves", "families", "groups"):
        v = sc.get(k) or []
        if isinstance(v, str):
            v = [x for x in re.split(r"[,\s]+", v) if x] if k in ("series", "events", "waves") else [v]
        v = [str(x).strip() for x in v if str(x).strip()][:40]
        if v:
            out[k] = v
    if sc.get("pattern"):
        try:
            re.compile(str(sc["pattern"]))
        except re.error as e:
            return None, f"bad pattern: {e}"
        out["pattern"] = str(sc["pattern"])[:200]
    if not out:
        return None, "the scope names nothing (book: true for the whole book)"
    out["basis"] = str(sc.get("basis") or "set by the review")[:200]
    return out, ""


def scope_label(sc: Optional[dict]) -> str:
    if not sc or sc.get("book"):
        return "whole book"
    parts = []
    for k, n in (("series", 4), ("events", 3), ("waves", 3), ("groups", 3), ("families", 3)):
        v = sc.get(k) or []
        if v:
            parts.append(", ".join(v[:n]) + (f" +{len(v) - n}" if len(v) > n else ""))
    if sc.get("pattern"):
        parts.append("/" + sc["pattern"] + "/")
    return "; ".join(parts) or "whole book"


def scope_key(sc: Optional[dict]) -> str:
    if not sc or sc.get("book"):
        return "book"
    return json.dumps({k: (sorted(sc[k]) if isinstance(sc[k], list) else sc[k])
                       for k in ("series", "events", "waves", "families", "groups", "pattern") if sc.get(k)},
                      sort_keys=True)


def registry_path() -> str:
    return os.path.join(REVIEW_DIR, "changes.jsonl")


def registry_append(ev: dict) -> None:
    ev = dict(ev)
    ev.setdefault("at", _now_iso())
    os.makedirs(REVIEW_DIR, exist_ok=True)
    with open(registry_path(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(ev, sort_keys=True, default=str) + "\n")


def registry_state() -> Dict[str, dict]:
    """{key: entry} folded from changes.jsonl. A key is the commit's short sha
    or env:<NAME>@<run_id>."""
    st: Dict[str, dict] = {}
    for ev in _iter_jsonl(registry_path()):
        op = ev.get("op")
        keys = ev.get("keys") if isinstance(ev.get("keys"), list) else [ev.get("key")]
        if op == "register":
            k = ev.get("key")
            if k and k not in st:
                st[k] = {**{x: ev.get(x) for x in ("key", "full", "kind", "ct", "subject", "files", "ids",
                                                    "body", "registered", "run_id")},
                         "scope": ev.get("scope") or {"book": True}, "scope_by": "auto",
                         "readouts": {}, "verdicts": []}
            continue
        for k in keys:
            it = st.get(k)
            if it is None:
                continue
            if op == "live":
                it["live_at"] = _f(ev.get("live_at")) or None
                it["live_basis"] = ev.get("basis")
            elif op == "scope":
                if isinstance(ev.get("scope"), dict):
                    it["scope"] = ev["scope"]
                it["scope_by"] = ev.get("by") or "review"
                for x in ("metric", "expect"):
                    if ev.get(x):
                        it[x] = ev[x]
                if usd_day(ev.get("expect_usd_day")) is not None:     # section 14's gate (R-261205-10)
                    it["expect_usd_day"] = usd_day(ev["expect_usd_day"])
                if ev.get("expect"):          # when it was written: before the readout = pre-registered
                    it["expect_day"] = ev.get("day") or str(ev.get("at") or "")[:10]
            elif op == "readout":
                it["readouts"][str(ev.get("horizon"))] = {"day": ev.get("day"), "group": ev.get("group"),
                                                          "result": ev.get("result") or {}}
            elif op == "verdict":
                it["verdicts"].append({x: ev.get(x) for x in ("day", "verdict", "note", "finding", "by")})
                it["verdict"] = ev.get("verdict")
                if ev.get("verdict") == "extend":
                    it["horizon"] = REGISTRY_EXTEND_DAYS
            elif op == "skip":
                it["skipped"] = str(ev.get("note") or "skipped")
                if ev.get("other_bot"):         # R-261201-11: another bot's commit, skipped on registering
                    it["other_bot"] = True
            elif op == "unskip":
                it.pop("skipped", None)
                it.pop("other_bot", None)
    return st


def resolve_key(st: Dict[str, dict], k) -> Optional[str]:
    """A registry key from a key, a full sha or a 4+ character prefix of either."""
    k = str(k or "").strip()
    if not k:
        return None
    if k in st:
        return k
    if len(k) < 4:
        return None
    c = [key for key, it in st.items() if key.startswith(k) or (it.get("full") or "").startswith(k)]
    return c[0] if len(c) == 1 else None


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def registry_commits(since_ts: float) -> List[dict]:
    """Non-merge commits on main and origin/main since `since_ts`: full sha,
    commit time, subject, body, files."""
    code, out = _git("log", "main", "origin/main", "--no-merges", f"--since={_utc_iso(since_ts)}",
                     "--format=%x1e%H%x1f%ct%x1f%s%x1f%b%x1d", "--name-only", timeout=120)
    if code != 0:
        return []
    res = []
    for chunk in out.split("\x1e"):
        if not chunk.strip():
            continue
        head, _, files = chunk.partition("\x1d")
        parts = head.split("\x1f")
        if len(parts) < 3 or not re.fullmatch(r"[0-9a-f]{40}", parts[0].strip()):
            continue
        res.append({"full": parts[0].strip(), "ct": int(_f(parts[1])), "subject": parts[2].strip(),
                    "body": (parts[3] if len(parts) > 3 else "").strip(),
                    "files": [l.strip() for l in files.splitlines() if l.strip()]})
    return res


def registry_dag(since_ts: float) -> Tuple[List[str], Dict[str, List[str]]]:
    """Commits reachable from main or origin/main since `since_ts` (3 days of
    slack), children before parents, and each one's parents."""
    code, out = _git("rev-list", "--topo-order", "--parents", f"--since={_utc_iso(since_ts - 3 * 86400)}",
                     "main", "origin/main", timeout=120)
    order: List[str] = []
    parents: Dict[str, List[str]] = {}
    if code == 0:
        for line in out.splitlines():
            p = line.split()
            if p and re.fullmatch(r"[0-9a-f]{40}", p[0]):
                order.append(p[0])
                parents[p[0]] = p[1:]
    return order, parents


def registry_reflog() -> List[Tuple[int, str]]:
    """(unix time, sha) of every move of main on this box, oldest first."""
    code, out = _git("reflog", "show", "--date=unix", "--format=%H%x1f%gd", "main", timeout=60)
    res = []
    if code == 0:
        for line in out.splitlines():
            h, _, gd = line.partition("\x1f")
            m = re.search(r"@\{(\d{9,})\}", gd)
            if m and re.fullmatch(r"[0-9a-f]{40}", h.strip()):
                res.append((int(m.group(1)), h.strip()))
    res.sort()
    return res


def bot_runs(since_ts: float) -> List[dict]:
    """Every bot run since `since_ts` (config_history): start, run id, the HEAD
    it started on, its source file's mtime and its config, oldest first."""
    d0 = datetime.fromtimestamp(since_ts, timezone.utc).date() - timedelta(days=1)
    rows = []
    for p in glob.glob(os.path.join(STATUS_DIR, "config_history_*.jsonl")):
        m = re.search(r"config_history_(\d{4}-\d{2}-\d{2})\.jsonl$", p)
        if not m or date.fromisoformat(m.group(1)) < d0:
            continue
        for r in _iter_jsonl(p):
            ts = _ts_of(r.get("ts"))
            if ts is None:
                continue
            src = r.get("source_mtime")
            rows.append({"ts": ts, "run_id": str(r.get("run_id") or ""), "sha": str(r.get("git_sha") or ""),
                         "src": float(src) if isinstance(src, (int, float)) else None,
                         "config": r.get("config") if isinstance(r.get("config"), dict) else {}})
    rows.sort(key=lambda r: r["ts"])
    return rows


def resolve_live(order: List[str], parents: Dict[str, List[str]], reflog: List[Tuple[int, str]],
                 runs: List[dict], commits: List[dict]) -> Dict[str, Tuple[float, str]]:
    """{full sha: (live ts, basis)} for `commits` (full, kind, ct). Bot and
    launcher commits: the first run whose HEAD has them, or an earlier run that
    started on the uncommitted edits they became. Others: when main got them."""
    idx = {h: i for i, h in enumerate(order)}
    reach: Dict[str, int] = {}
    for h in reversed(order):                 # parents first: --topo-order lists children first
        b = 1 << idx[h]
        for p in parents.get(h) or ():
            b |= reach.get(p, 0)
        reach[h] = b
    by_short: Dict[str, List[str]] = defaultdict(list)
    for h in order:
        by_short[h[:7]].append(h)

    def full(s: str) -> Optional[str]:
        if s in reach:
            return s
        c = [h for h in by_short.get(s[:7], []) if h.startswith(s)] if len(s) >= 7 else []
        return c[0] if len(c) == 1 else None

    def members(mask: int):
        while mask:
            low = mask & -mask
            yield order[low.bit_length() - 1]
            mask ^= low

    arrival: Dict[str, float] = {}
    seen = 0
    for ts, h in reflog:
        b = reach.get(h)
        if b is None:
            continue
        for c in members(b & ~seen):
            arrival[c] = float(ts)
        seen |= b
    first_run: Dict[str, dict] = {}
    seen = 0
    for r in runs:
        h = full(r.get("sha") or "")
        if h is None:
            continue
        for c in members(reach[h] & ~seen):
            first_run[c] = r
        seen |= reach[h]
    bot_by_ct = sorted((int(_f(c.get("ct"))), c["full"]) for c in commits if c.get("kind") == "bot")
    dirty: Dict[str, dict] = {}
    for r in runs:
        h = full(r.get("sha") or "")
        if h is None or r.get("src") is None or arrival.get(h) is None or r["src"] <= arrival[h] + 5:
            continue
        # the bot file changed after its HEAD reached main: the run is on edits a
        # later commit records -- the next bot commit made within 6 hours
        for ct, c in bot_by_ct:
            if ct < r["src"] - 5:
                continue
            if ct - r["src"] > REGISTRY_DIRTY_SPAN_S:
                break
            if c not in idx or (reach[h] >> idx[c]) & 1:
                continue
            if c not in dirty or r["ts"] < dirty[c]["ts"]:
                dirty[c] = r
            break
    out: Dict[str, Tuple[float, str]] = {}
    for c in commits:
        f, kind = c["full"], c.get("kind")
        if kind in ("bot", "launcher"):
            fr, dr = first_run.get(f), dirty.get(f)
            if dr is not None and (fr is None or dr["ts"] < fr["ts"]):
                out[f] = (dr["ts"], f"bot run {dr['run_id']} {et_str(dr['ts'])} ET started on these edits "
                                    f"before they were committed ({et_str(_f(c.get('ct')))})")
            elif fr is not None:
                out[f] = (fr["ts"], f"first bot run on it: {fr['run_id']} {et_str(fr['ts'])} ET")
        elif arrival.get(f) is not None:
            out[f] = (arrival[f], f"reached main {et_str(arrival[f])} ET")
    return out


def env_changes(runs: List[dict]) -> List[dict]:
    """IMM_* env values that changed from one bot run to the next (a launcher
    edit or env_overrides.txt, applied at a task restart). Sets printed in
    another order are not changes; names that look like secrets are skipped."""
    out = []
    for prev, r in zip(runs, runs[1:]):
        a, b = prev.get("config") or {}, r.get("config") or {}
        if not a or not b:
            continue
        for k in sorted(set(a) | set(b)):
            if not k.startswith("IMM_") or _ENV_SECRET.search(k) or a.get(k) == b.get(k):
                continue
            ia, ib = _set_items(a.get(k)), _set_items(b.get(k))
            if ia is not None and ib is not None:
                if ia == ib:
                    continue
                add, rem = sorted(set(ib) - set(ia)), sorted(set(ia) - set(ib))
                desc = " ".join(x for x in (("+" + ",".join(add)) if add else "",
                                            ("-" + ",".join(rem)) if rem else "") if x)
                words = add + rem
            else:
                desc = f"{str(a.get(k))[:80]} -> {str(b.get(k))[:80]}"
                words = [str(a.get(k) or ""), str(b.get(k) or "")]
            out.append({"key": f"env:{k}@{r['run_id']}", "name": k, "change": desc[:240], "ts": r["ts"],
                        "run_id": r["run_id"], "tokens": sorted(set(_KX_RX.findall(" ".join(words))))[:12]})
    return out


def _day_agg(iso: str) -> Optional[Dict[Tuple[str, str], List[float]]]:
    """{(series, event): [rew, pnl, fills, cts, rest, mt, mt_cts, markets]} for an
    archived ET day, cached for the process."""
    if iso in _REG_DAYS:
        return _REG_DAYS[iso]
    blob = load_archive(iso)
    agg: Optional[dict] = None
    if blob:
        agg = {}
        for t, v in market_rows(blob):
            k = (series_of(t), event_of(t))
            a = agg.get(k)
            if a is None:
                a = agg[k] = [0.0] * (len(_AGG_KEYS) + 1)
            for i, f in enumerate(_AGG_KEYS):
                a[i] += _f(v.get(f))
            a[-1] += 1
    _REG_DAYS[iso] = agg
    return agg


def _supply_days(days: Iterable[str]) -> Dict[str, Dict[str, float]]:
    """{day: {series: program reward pool}} from program_history.jsonl, one pass
    for every day not yet cached. Each day's read basis goes in _SUPPLY_BASIS."""
    days = sorted(set(days))
    want = [d for d in days if d not in _SUPPLY_CACHE]
    if want:
        got: Dict[str, Dict[str, float]] = {d: {} for d in want}
        for r in _iter_jsonl(os.path.join(STATUS_DIR, "program_history.jsonl")):
            d = r.get("date")
            if d in got:
                s = r.get("series") or ""
                got[d][s] = got[d].get(s, 0.0) + _f(r.get("total_reward_raw"))
                _SUPPLY_BASIS[d] = "complete" if r.get("read") == "complete" else "capped"
        _SUPPLY_CACHE.update(got)
    return {d: _SUPPLY_CACHE.get(d) or {} for d in days}


def _supply_basis_note(days: Iterable[str]) -> Optional[str]:
    """Why supply is not compared, when `days` mix program_history's two reads.
    refresh_programs read each status's program list for at most 200 pages
    until 12/05, so no program started before ~09/26 was counted; its rows from
    a complete read say "read": "complete", and most series' totals step up
    the first day they do (12/05: 147 of 624 series with an active market by
    1.5x or more). A ratio across that day is the read changing, not supply."""
    days = list(days)
    if len({_SUPPLY_BASIS.get(d) for d in days} - {None}) < 2:
        return None
    first = min(d for d in days if _SUPPLY_BASIS.get(d) == "complete")
    return (f"supply not compared: program_history counts every program Kalshi lists from {first} "
            f"(before, only those started after ~09/26), so its totals step up there")


def scope_matcher(sc: Optional[dict], universe: set, wave_events: Optional[dict] = None):
    """match(series, event) -> bool for a scope. A series token is exact when the
    archive knows that series, else a prefix (KXRAIN covers KXRAINNYCM)."""
    if not sc or sc.get("book"):
        return lambda s, e: True
    toks = [t for t in sc.get("series") or [] if t]
    exact = {t for t in toks if t in universe}
    pre = tuple(t for t in toks if t not in universe)
    fams = {x.lower() for x in sc.get("families") or []}
    grps = {x.lower() for x in sc.get("groups") or []}
    evs = set(sc.get("events") or [])
    if sc.get("waves"):
        we = wave_events if wave_events is not None else pvd_wave_events()
        for w in sc["waves"]:
            evs |= {e for e, v in we.items() if w in (v.get("waves") or ())}
    pat = None
    if sc.get("pattern"):
        try:
            pat = re.compile(sc["pattern"])
        except re.error:
            pat = None
    memo: Dict[Tuple[str, str], bool] = {}

    def m(s: str, e: str) -> bool:
        k = (s, e)
        if k in memo:
            return memo[k]
        hit = s in exact or (bool(pre) and s.startswith(pre)) or (bool(e) and e in evs)
        if not hit and (fams or grps):
            f, g = family_of(s)
            hit = (f or "").lower() in fams or (g or "").lower() in grps
        if not hit and pat is not None:
            hit = bool(pat.search(e or "") or pat.search(s))
        memo[k] = hit
        return hit
    return m


def _scope_rows(match, days: List[str]) -> Tuple[List[dict], set]:
    rows, hit = [], set()
    for iso in days:
        agg = _day_agg(iso)
        if agg is None:
            continue
        a = [0.0] * (len(_AGG_KEYS) + 1)
        bn = br = 0.0
        for (s, e), v in agg.items():
            bn += v[0] + v[1]
            br += v[4]
            if match(s, e):
                for i in range(len(a)):
                    a[i] += v[i]
                hit.add(s)
        r = dict(zip(_AGG_KEYS, a))
        r.update(day=iso, markets=a[-1], net=a[0] + a[1], book_net=bn, book_rest=br)
        rows.append(r)
    return rows, hit


def _mean(vals: List[float]) -> Optional[float]:
    return round(sum(vals) / len(vals), 2) if vals else None


def _welch_t(a: List[float], b: List[float]) -> Optional[float]:
    """(mean b - mean a) / its standard error, sample variances."""
    if len(a) < 2 or len(b) < 2:
        return None
    se = math.sqrt(statistics.variance(a) / len(a) + statistics.variance(b) / len(b))
    if se <= 1e-9:
        return None
    return round((sum(b) / len(b) - sum(a) / len(a)) / se, 2)


def perm_p(a: List[float], b: List[float]) -> Optional[float]:
    """Two-sided p that mean(b) - mean(a) is as far from 0 as observed when the
    days are relabelled at random: exact over every split up to
    REGISTRY_PERM_EXACT of them (7 days a side: 3,432), else seeded samples. No
    normality assumption, which 7 daily P&L values a side cannot support."""
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return None
    pool = [float(x) for x in a] + [float(x) for x in b]
    tot = sum(pool)
    obs = abs(sum(b) / nb - sum(a) / na)
    if obs <= 1e-9:
        return 1.0
    tol = obs * 1e-9 + 1e-12

    def far(sb: float) -> bool:
        return abs(sb / nb - (tot - sb) / na) >= obs - tol

    if math.comb(na + nb, nb) <= REGISTRY_PERM_EXACT:
        hits = n = 0
        for comb in itertools.combinations(pool, nb):
            n += 1
            hits += far(sum(comb))
        return round(hits / n, 5)
    rng = random.Random(7)
    hits = sum(far(sum(rng.sample(pool, nb))) for _ in range(REGISTRY_PERM_SAMPLES))
    return round((hits + 1) / (REGISTRY_PERM_SAMPLES + 1), 5)


def bh_qvalues(ps: List[Optional[float]]) -> List[Optional[float]]:
    """Benjamini-Hochberg adjusted p (q) for each p; None stays None. A call
    survives at q <= REGISTRY_FDR_Q: across a batch, at most ~10% of the calls
    that survive are expected to be noise."""
    idx = [i for i, p in enumerate(ps) if p is not None]
    m = len(idx)
    out: List[Optional[float]] = [None] * len(ps)
    running = 1.0
    for rank, i in reversed(list(enumerate(sorted(idx, key=lambda i: ps[i]), 1))):
        running = min(running, ps[i] * m / rank)
        out[i] = round(min(1.0, running), 5)
    return out


def mde(a: List[float], b: List[float]) -> Optional[float]:
    """The smallest move in the mean this test sees 80% of the time at p 0.05
    (2.8 standard errors, sample variances; one side may be all zeros)."""
    if len(a) < 2 or len(b) < 2:
        return None
    se = math.sqrt(statistics.variance(a) / len(a) + statistics.variance(b) / len(b))
    return round(REGISTRY_MDE_Z * se, 2)


def change_call(r: dict) -> str:
    """The provisional call on a readout (before/after, not causal). better /
    worse need the move to be big, p <= REGISTRY_P, and to survive the batch's
    false-discovery control (fdr_ok, set by sec_registry; a lone readout has it)."""
    if r.get("book"):
        return "book-wide"
    if r.get("metric") in KEEP_METRICS:
        # the kept sides against zero (keep_readout): new money by construction
        a = r.get("after") or {}
        if not r.get("after_days"):
            return "no data"
        if abs(_f(a.get("net"))) < 0.5 and _f(a.get("cts")) < 1:
            return "no activity"
        dv, p = (r.get("delta") or {}).get("net"), r.get("p")
        if dv is not None and abs(dv) >= REGISTRY_MIN_USD and p is not None and p <= REGISTRY_P \
                and r.get("fdr_ok", True):
            return "new, better" if dv > 0 else "new, worse"
        return "new, no clear change"
    if not r.get("before_days") or not r.get("after_days"):
        return "no data"
    b, d = r.get("before") or {}, r.get("delta") or {}

    def active(x: dict) -> bool:
        return abs(_f(x.get("net"))) >= 1 or _f(x.get("fills")) >= 1 or _f(x.get("rest")) >= 100

    if not active(b) and not active(r.get("after") or {}):
        return "no activity"
    m = r.get("metric") or "net"
    dv, p = d.get(m), r.get("p")
    new = not active(b)
    if dv is not None:
        floor = REGISTRY_MIN_USD if m in _MONEY else 1.0
        big = abs(dv) >= max(floor, REGISTRY_MIN_FRAC * abs(_f(b.get(m))))
        if big and p is not None and p <= REGISTRY_P and r.get("fdr_ok", True):
            word = ("better" if dv > 0 else "worse") if m in _MONEY else ("up" if dv > 0 else "down")
            return ("new, " + word) if new else word
    return "new, no clear change" if new else "no clear change"


def keep_readout(sc: dict, split: date, horizon: int, day: date, metric: str) -> dict:
    """A keep metric's readout (KEEP_METRICS): the kept sides' own day net (rewards MODELLED
    + trading MEASURED at 4 h marks) on the ET days split+1..split+horizon from
    imm_keep_report's day files, against zero (the old pull's outcome); p = an exact
    sign-flip test over the days, mde = what those days can tell from zero."""
    import imm_keep_report as kr
    after = [split + timedelta(days=i) for i in range(1, horizon + 1) if split + timedelta(days=i) <= day]
    vals = kr.daily_values(STATUS_DIR, after, metric)
    ra = [dict(v, day=iso) for iso, v in vals.items() if v is not None]
    keys = ("net", "rew", "pnl", "fills", "cts", "rest", "markets")
    aft = {k: (_mean([_f(r.get(k)) for r in ra]) if ra else None) for k in keys}
    net = [_f(r["net"]) for r in ra]
    t_net = kr.t1(net)
    out: dict = {"split": split.isoformat(), "horizon": horizon, "metric": metric,
                 "scope": kr.METRICS.get(metric, metric), "scope_key": scope_key(sc), "book": False,
                 "basis": "the kept sides' own outcome against zero (imm_keep_report)",
                 "before_days": 0, "after_days": len(ra), "complete": len(ra) >= horizon,
                 "not_final": [r["day"] for r in ra if not r.get("final")],
                 "missing": [iso for iso, v in vals.items() if v is None],
                 "series_hit": 0, "series_sample": [],
                 "before": dict({k: 0.0 for k in keys}, **{metric: 0.0}),
                 "after": dict(aft, **{metric: aft["net"]})}
    out["delta"] = {k: (round(aft[k], 2) if aft[k] is not None else None) for k in keys}
    out["delta"][metric] = out["delta"]["net"]
    out["t"] = {"net": t_net, metric: t_net}
    out["p"] = kr.sign_flip_p(net)
    out["mde"] = kr.mde1(net)
    out["net_sd"] = {"before": None, "after": round(statistics.pstdev(net), 2) if len(net) > 1 else None}
    out["outside"] = {"before": None, "after": None, "delta": None, "t": None}
    out["supply_ratio"] = None
    out["net_per_1k"] = {"before": None, "after": None}
    out["daily"] = {"before": [], "after": [[r["day"][5:], round(_f(r["net"]), 2)] for r in ra]}
    out["call"] = change_call(out)
    return out


def change_readout(sc: Optional[dict], split: date, horizon: int, day: date, metric: str = "net",
                   universe: Optional[set] = None, wave_events: Optional[dict] = None) -> dict:
    """The scope's ET days split+1..split+horizon (to `day`) against
    split-horizon..split-1. Rewards MODELLED, trading MEASURED at the last trade."""
    sc = sc or {"book": True}
    if metric in KEEP_METRICS:
        return keep_readout(sc, split, horizon, day, metric)
    before = [(split - timedelta(days=i)).isoformat() for i in range(horizon, 0, -1)]
    after = [(split + timedelta(days=i)).isoformat() for i in range(1, horizon + 1)
             if split + timedelta(days=i) <= day]
    if universe is None:
        universe = {s for iso in before + after for s, _e in (_day_agg(iso) or {})}
    match = scope_matcher(sc, universe, wave_events)
    rb, hb = _scope_rows(match, before)
    ra, ha = _scope_rows(match, after)
    hits = hb | ha
    sup = _supply_days([r["day"] for r in rb + ra])
    for r in rb + ra:
        d = sup.get(r["day"]) or {}
        r["supply"] = sum(x for s, x in d.items() if s in hits or match(s, "")) if d else None
    keys = ("net", "rew", "pnl", "fills", "cts", "rest", "markets")
    out: dict = {"split": split.isoformat(), "horizon": horizon, "metric": metric,
                 "scope": scope_label(sc), "scope_key": scope_key(sc), "book": bool(sc.get("book")),
                 "before_days": len(rb), "after_days": len(ra), "complete": len(ra) >= horizon,
                 "series_hit": len(hits), "series_sample": sorted(hits)[:8],
                 "before": {k: _mean([r[k] for r in rb]) for k in keys},
                 "after": {k: _mean([r[k] for r in ra]) for k in keys}}
    out["delta"] = {k: (round(out["after"][k] - out["before"][k], 2) if rb and ra else None) for k in keys}
    out["t"] = {k: _welch_t([r[k] for r in rb], [r[k] for r in ra]) for k in keys if k != "markets"}
    m = metric if metric in keys else "net"
    out["p"] = perm_p([r[m] for r in rb], [r[m] for r in ra])
    out["mde"] = mde([r[m] for r in rb], [r[m] for r in ra])
    out["net_sd"] = {"before": round(statistics.pstdev([r["net"] for r in rb]), 2) if len(rb) > 1 else None,
                     "after": round(statistics.pstdev([r["net"] for r in ra]), 2) if len(ra) > 1 else None}
    ob = [r["book_net"] - r["net"] for r in rb]
    oa = [r["book_net"] - r["net"] for r in ra]
    out["outside"] = {"before": _mean(ob), "after": _mean(oa),
                      "delta": round(_mean(oa) - _mean(ob), 2) if ob and oa else None, "t": _welch_t(ob, oa)}
    sb = [r["supply"] for r in rb if r.get("supply") is not None]
    sa = [r["supply"] for r in ra if r.get("supply") is not None]
    out["supply_ratio"] = round(_mean(sa) / _mean(sb), 2) if sb and sa and _f(_mean(sb)) > 0 else None
    note = _supply_basis_note(r["day"] for r in rb + ra if r.get("supply") is not None)
    if note:
        out["supply_ratio"] = None
        out["supply_note"] = note

    def per1k(rows):
        rest = sum(r["rest"] for r in rows)
        return round(sum(r["net"] for r in rows) / rest * 1000, 2) if rest > 0 else None

    out["net_per_1k"] = {"before": per1k(rb), "after": per1k(ra)}
    out["daily"] = {"before": [[r["day"][5:], round(r["net"], 2)] for r in rb],
                    "after": [[r["day"][5:], round(r["net"], 2)] for r in ra]}
    out["call"] = change_call(out)
    return out


def _split_day(it: dict) -> Optional[date]:
    return datetime.fromtimestamp(it["live_at"], ET).date() if it.get("live_at") else None


def _at_risk(pos: float, mark_c: float) -> float:
    """$ a position can still lose from its mark: a long YES down to 0, a short
    YES (pos < 0) up to 100."""
    return abs(pos) * ((mark_c if pos > 0 else 100.0 - mark_c) / 100.0)


def _snapshot_avgs() -> Dict[str, float]:
    """{ticker: average cost in cents} from the bot's newest position snapshot
    (the marks sink); {} when there is none."""
    try:
        import imm_quoted_windows as qw
        snap, _at = qw.latest_snapshot(STATUS_DIR, time.time())
    except Exception:              # noqa: BLE001 -- a missing cost renders as n/a
        return {}
    out = {}
    for t, r in snap.items():
        try:
            a = r.get("avg_cents")
            if a is not None:
                out[t] = float(a)
        except (TypeError, ValueError):
            continue
    return out


def _pre_live(sp: date, live_at: float, match, memo: dict) -> Optional[dict]:
    """The live day's hours before the change (R-261216-13: 4620ce3 read LOSING on 12/16 for two
    fills 95 minutes before it went live): the scope's fills from the ET day's start to live_at,
    each against its market's end-of-day mark (else its settlement), and the hours' rewards, the
    day's by its series' hourly file ("rew_share" None when that is missing: the rewards then
    stay whole). The carry has no mark at live_at, so it stays whole. None = the day has no archive."""
    m = memo.get(sp)
    if m is None:
        import imm_quoted_windows as qw
        blob = load_archive(sp.isoformat())
        s0, e0 = et_bounds(sp)
        hours: Dict[str, List[float]] = {}
        try:
            with open(hourly_path(sp.isoformat()), encoding="utf-8", newline="") as fh:
                for r in csv.DictReader(fh):
                    h = int(_f(r.get("hour")))
                    if 0 <= h < 24:
                        hours.setdefault(r.get("series") or "", [0.0] * 24)[h] += _f(r.get("rew"))
        except OSError:
            pass
        m = memo[sp] = {"marks": {t: v.get("mk1") for t, v in market_rows(blob)} if blob else None,
                        "fills": qw.load_fills(STATUS_DIR, s0, e0) if blob else [],
                        "settled": qw.load_settlements(STATUS_DIR, s0, e0) if blob else {}, "hours": hours}
    if m["marks"] is None:
        return None
    out = {"fills": 0, "cts": 0.0, "usd": 0.0, "val_cts": 0.0, "rew_share": None}
    for f in m["fills"]:
        if f["ts"] >= live_at or not match(series_of(f["t"]), event_of(f["t"])):
            continue
        out["fills"] += 1
        out["cts"] += f["n"]
        v = m["marks"].get(f["t"])
        v = m["settled"].get(f["t"]) if v is None else v
        if v is not None:
            out["usd"] += (1.0 if f["side"] == "bid" else -1.0) * (_f(v) - f["px"]) * f["n"] / 100.0
            out["val_cts"] += f["n"]
    at = datetime.fromtimestamp(live_at, ET)
    part = at.minute / 60.0 + at.second / 3600.0
    tot = pre = 0.0
    for s, hs in m["hours"].items():
        if match(s, ""):
            tot += sum(hs)
            pre += sum(hs[:at.hour]) + hs[at.hour] * part
    if tot > 0:
        out["rew_share"] = pre / tot
    return out


def since_live(day: date, st: Dict[str, dict], live: Dict[str, dict], universe: set,
               wave_events: Optional[dict] = None) -> dict:
    """Every change live in the last SINCE_LIVE_DAYS ET days (to `day`), read
    from its live time: the live day's fills and rewards before it are a row's
    "pre", not its figures (_pre_live; R-261216-13, IMM_REVIEW_SINCE_LIVE_SPLIT=0
    keeps the whole live day), while the carry stays whole. Read against the scope's
    usual day: the mean of the SINCE_LIVE_BASE days before. Changes live the
    same ET day on the same scope share a row, whatever their metric (the day
    archive cannot tell them apart). Whole-book changes are counted, not read.
    Flagged "losing" when the scope's rewards plus its new fills (its trading
    less the carry: what it held into each day re-marked or settled, R-261202-06)
    lost SINCE_LIVE_FLAG_USD+ since live AND did that much worse than its usual
    on the same basis: a big family's daily swing alone does not flag, nor old
    inventory re-marking ("inventory", not a flag, names it). Flagged "picked
    off" on a to-date mark-out of SINCE_LIVE_FLAG_MT_C or worse whose new fills
    lost more than the rewards paid. Rewards MODELLED, trading MEASURED at the
    last trade. An early look for step 7, not a test: no p. Read-only."""
    lo = day - timedelta(days=SINCE_LIVE_DAYS - 1)
    groups: Dict[str, dict] = {}
    for k, it in live.items():
        sp = _split_day(it)
        if not sp or not (lo <= sp <= day):
            continue
        sc = it.get("scope") or {"book": True}
        g = groups.setdefault(f"{sp.isoformat()}|{scope_key(sc)}",
                              {"split": sp, "scope": sc, "metric": it.get("metric") or "net", "keys": []})
        g["keys"].append(k)
    rows, n_book, end_rows = [], 0, None
    split_on = os.environ.get("IMM_REVIEW_SINCE_LIVE_SPLIT", "1").strip() != "0"
    pre_memo: dict = {}
    for gk, g in sorted(groups.items()):
        g["keys"].sort(key=lambda k: _f(st[k].get("live_at")))
        sc = g["scope"]
        if sc.get("book"):
            n_book += len(g["keys"])
            continue
        sp = g["split"]
        base = [(sp - timedelta(days=i)).isoformat() for i in range(SINCE_LIVE_BASE, 0, -1)]
        since = [(sp + timedelta(days=i)).isoformat() for i in range((day - sp).days + 1)]
        match = scope_matcher(sc, universe, wave_events)
        rb, _hb = _scope_rows(match, base)
        ra, ha = _scope_rows(match, since)
        if not ra:
            continue
        n = len(ra)
        usual = (sum(r["net"] for r in rb) / len(rb)) if rb else 0.0
        usual_out = (sum(r["book_net"] - r["net"] for r in rb) / len(rb)) if rb else 0.0
        live_at = min(st[k]["live_at"] for k in g["keys"])
        s0, e0 = et_bounds(sp)
        live_share = max(0.0, min(1.0, (e0 - live_at) / max(1.0, e0 - s0)))
        pre = _pre_live(sp, live_at, match, pre_memo) if split_on and ra[0]["day"] == sp.isoformat() else None
        n_eff = float(n)            # the usual days it is read against: the live day by its share
        if pre:
            pre["rew"] = ra[0]["rew"] * pre["rew_share"] if pre["rew_share"] is not None else None
            if pre["rew"] is not None:
                n_eff = n - 1 + live_share
        # THE CHANGE'S OWN P&L (R-261202-06): 11 of 11 rows flagged on 12/03-12/04 were old
        # inventory re-marking (2c419dd: a release pause flagged LOSING on one 73-lot long
        # bought before it). The trading splits into the fills since live and the carry: the
        # positions held into each day re-marked (cr) or settled (cs). LOSING reads rewards
        # plus the new fills, against the scope's usual day on the same basis.
        rew, pnl = sum(r["rew"] for r in ra), sum(r["pnl"] for r in ra)
        cr, cs = sum(r["cr"] for r in ra), sum(r["cs"] for r in ra)
        if pre:
            rew, pnl = rew - _f(pre["rew"]), pnl - pre["usd"]
        net = rew + pnl
        new_fills = pnl - cr - cs
        net_new = rew + new_fills
        usual_new = (sum(r["net"] - r["cr"] - r["cs"] for r in rb) / len(rb)) if rb else 0.0
        out_net = sum(r["book_net"] - r["net"] for r in ra)
        mt, mt_cts = sum(r["mt"] for r in ra), sum(r["mt_cts"] for r in ra)
        m5, m5_cts = sum(r["m5"] for r in ra), sum(r["m5_cts"] for r in ra)
        if pre and pre["val_cts"]:
            mt, mt_cts = mt - pre["usd"], max(0.0, mt_cts - pre["val_cts"])
        mt_c = cpc(mt, mt_cts)
        big = None
        if end_rows is None:        # the last day's positions, read once
            blob = load_archive(day.isoformat())
            end_rows = list(market_rows(blob)) if blob else []
            # the day archive holds no cost: the bot's newest position snapshot does
            # (R-261128-05: "@ 3c ($195 at risk)" read as bought at 3c, for a long
            # bought at 11c that had lost $520)
            avg_of = _snapshot_avgs()
        held = 0.0                  # the contracts a 0.1c tick moves (R-261130-07)
        for t, v in end_rows:
            if not match(series_of(t), event_of(t)):
                continue
            held += _held(v)
            pos, mk = v.get("pos1"), v.get("mk1")
            if pos in (None, 0) or mk is None:
                continue
            risk = _at_risk(_f(pos), _f(mk))
            if big is None or risk > big["at_risk"]:
                avg = avg_of.get(t)
                big = {"ticker": t, "pos": _f(pos), "mark_c": _f(mk), "at_risk": round(risk, 2),
                       "avg_c": avg, "unrealized": (round((_f(mk) - avg) * _f(pos) / 100.0, 2)
                                                    if avg is not None else None)}
        flags = []
        excess = net - usual * n_eff
        excess_new = net_new - usual_new * n_eff
        within = _within_tick(net_new, held)     # a mark tick on what it holds: never LOSING
        if net_new <= -SINCE_LIVE_FLAG_USD and excess_new <= -SINCE_LIVE_FLAG_USD and not within:
            flags.append("losing")
        # PICKED OFF: the fills since live marked against, AND (R-261202-06) their trading lost
        # more than the rewards paid (b319d8b+d02ddd7 read -10.1c on 125 contracts while +$44 net)
        if (mt_c is not None and mt_c <= SINCE_LIVE_FLAG_MT_C and mt_cts >= SINCE_LIVE_MIN_CTS
                and -new_fills > rew):
            flags.append("picked off")
        # what the whole-net test would have called LOSING, when the carry and not the new
        # fills made the loss: not a flag; its largest position is the row's exit question
        inventory = bool("losing" not in flags and cr + cs < 0 and net <= -SINCE_LIVE_FLAG_USD
                         and excess <= -SINCE_LIVE_FLAG_USD and not _within_tick(net, held))
        rows.append({
            "keys": g["keys"], "live": et_str(live_at), "split": sp.isoformat(),
            "live_share": round(live_share, 2),
            "pre": ({"fills": pre["fills"], "cts": round(pre["cts"], 1), "new_fills": round(pre["usd"], 2),
                     "rew": None if pre["rew"] is None else round(pre["rew"], 2)} if pre else None),
            "scope": scope_label(sc), "metric": g["metric"], "days": n, "new": not any(r["markets"] for r in rb),
            "net": round(net, 2), "rew": round(rew, 2),
            "pnl": round(pnl, 2), "usual_day": round(usual, 2),
            "new_fills": round(new_fills, 2), "carry_remark": round(cr, 2), "carry_settled": round(cs, 2),
            "net_new": round(net_new, 2), "usual_new_day": round(usual_new, 2),
            "vs_usual_new": round(excess_new, 2), "inventory": inventory,
            "vs_usual": round(excess, 2), "outside_vs_usual": round(out_net - usual_out * n, 2),
            "fills": max(0, int(sum(r["fills"] for r in ra)) - (pre["fills"] if pre else 0)),
            "cts": round(max(0.0, sum(r["cts"] for r in ra) - (pre["cts"] if pre else 0.0)), 1),
            "m5_c": cpc(m5, m5_cts), "mt_c": mt_c, "mt_cts": round(mt_cts, 1),
            "rest_day": round(sum(r["rest"] for r in ra) / n, 0), "markets": int(max(r["markets"] for r in ra)),
            "series_hit": len(ha), "largest": big, "flags": flags,
            "held": round(held), "tick": _tick(held), "within_tick": within,
            "subjects": [(st[k].get("subject") or "")[:120] for k in g["keys"]][:4],
            "ids": sorted({i for k in g["keys"] for i in st[k].get("ids") or []})})
    rows.sort(key=lambda r: (not r["flags"], not r["inventory"], r["vs_usual"]))
    return {"rows": rows[:SINCE_LIVE_SHOW], "n": len(rows), "flagged": sum(1 for r in rows if r["flags"]),
            "inventory": sum(1 for r in rows if r["inventory"]),
            "book_wide": n_book, "days": SINCE_LIVE_DAYS, "from": lo.isoformat()}


def _horizon(it: dict) -> int:
    return int(_f(it.get("horizon")) or REGISTRY_DAYS)


def registry_groups(st: Dict[str, dict], keys: Iterable[str]) -> Dict[str, dict]:
    """Changes that went live the same ET day with the same scope, horizon and
    metric share one readout: a day archive cannot tell them apart."""
    groups: Dict[str, dict] = {}
    for k in keys:
        it = st[k]
        sp, h, m = _split_day(it), _horizon(it), it.get("metric") or "net"
        sc = it.get("scope") or {"book": True}
        gk = f"{sp.isoformat()}|{h}|{m}|{scope_key(sc)}"
        g = groups.setdefault(gk, {"group": gk, "split": sp, "horizon": h, "metric": m, "scope": sc, "keys": []})
        g["keys"].append(k)
    return groups


def _registry_due(it: dict, day: date) -> bool:
    """Past its horizon with no readout for it -- or one taken on this same day
    (a re-collect recomputes), or under a scope or metric changed since."""
    sp = _split_day(it)
    if sp is None or it.get("skipped"):
        return False
    h = _horizon(it)
    if day < sp + timedelta(days=h):
        return False
    rd = (it.get("readouts") or {}).get(str(h))
    if rd is None or rd.get("day") == day.isoformat():
        return True
    res = rd.get("result") or {}
    return (res.get("scope_key") != scope_key(it.get("scope"))
            or (res.get("metric") or "net") != (it.get("metric") or "net"))


def registry_sync(day: date, now: Optional[float] = None) -> dict:
    """Register new IMM changes and resolve when pending ones went live."""
    now = now or time.time()
    st = registry_state()
    first = not st
    since = now - (REGISTRY_BACKFILL_DAYS if first else REGISTRY_LOOKBACK_DAYS) * 86400
    commits = registry_commits(since)
    have = {it.get("full") for it in st.values() if it.get("full")}
    reg = []
    for c in commits:
        if c["full"] in have or _NOT_A_CHANGE.match(c["subject"]):
            continue
        c["kind"] = change_kind(c["files"])
        if c["kind"]:
            reg.append(c)
    aliases = _family_aliases(_recent_series(day)) if reg else {}
    used = set(st)
    new, other = [], []
    bot_filter = os.environ.get("IMM_REVIEW_BOT_FILTER", "1") != "0"
    for c in sorted(reg, key=lambda c: c["ct"]):
        key = c["full"][:7] if c["full"][:7] not in used else c["full"][:10]
        used.add(key)
        registry_append({"op": "register", "key": key, "full": c["full"], "kind": c["kind"], "ct": c["ct"],
                         "subject": c["subject"][:200], "body": c["body"][:600], "files": c["files"][:40],
                         "ids": subject_ids(c["subject"]), "scope": infer_scope(c["subject"], c["body"], aliases),
                         "registered": day.isoformat()})
        new.append(key)
        # another bot's commit (R-261201-11): registered, then skipped -- no readout, no since-live row
        why = not_the_imm(c["files"]) if bot_filter else None
        if why:
            registry_append({"op": "skip", "key": key, "by": "registry", "other_bot": True, "note": why[:300]})
            other.append(key)
    st = registry_state()
    runs = bot_runs(since)
    pending = [it for it in st.values() if it.get("full") and not it.get("live_at") and not it.get("skipped")]
    resolved = 0
    if pending:
        order, parents = registry_dag(since)
        live = resolve_live(order, parents, registry_reflog(), runs,
                            [{"full": it["full"], "kind": it.get("kind"), "ct": it.get("ct")}
                             for it in st.values() if it.get("full")])
        for it in pending:
            got = live.get(it["full"])
            if got:
                registry_append({"op": "live", "key": it["key"], "live_at": round(got[0], 1), "basis": got[1]})
                resolved += 1
    n_env = 0
    st = registry_state()
    # a launcher commit that went live in the same run is the change; its env
    # lines are recorded, not measured twice
    launch_at = {round(_f(it.get("live_at")), 1): k for k, it in st.items()
                 if it.get("kind") == "launcher" and it.get("live_at")}
    for e in env_changes(runs):
        if e["key"] in st:
            continue
        sc = ({"series": e["tokens"], "basis": "series in the env value"} if e["tokens"]
              else {"book": True, "basis": "an env knob"})
        registry_append({"op": "register", "key": e["key"], "kind": "env", "ct": int(e["ts"]),
                         "subject": f"env {e['name']}: {e['change']}"[:200], "files": [], "ids": [],
                         "scope": sc, "registered": day.isoformat(), "run_id": e["run_id"]})
        registry_append({"op": "live", "key": e["key"], "live_at": round(e["ts"], 1),
                         "basis": f"bot run {e['run_id']} started with it {et_str(e['ts'])} ET"})
        lk = launch_at.get(round(e["ts"], 1))
        if lk:
            registry_append({"op": "skip", "key": e["key"], "by": "registry",
                             "note": f"measured with launcher commit {lk} (the same bot run)"})
        new.append(e["key"])
        n_env += 1
    return {"first": first, "registered": new, "env": n_env, "resolved": resolved, "other_bots": other,
            "commits_read": len(commits), "runs_read": len(runs), "since": et_str(since, "%Y-%m-%d")}


def _recent_series(day: date, days: int = 30) -> List[str]:
    out: set = set()
    for i in range(days):
        out.update(s for s, _e in (_day_agg((day - timedelta(days=i)).isoformat()) or {}))
    return sorted(out)


_CALLED = ("better", "worse", "up", "down")

# A SIZE STEP is judged on its own readout, never inside its cluster (Jack 2026-12-14). A
# cluster's call comes from its lead, the strongest call; a size step inside it asks another
# question: did more size on the same markets pay? The 12/13 review judged the nights x4 -> x6
# step (2b6511a) inside the night family's opening (ebda2e2 and its env line, the Bond add)
# and called the cluster "worked" on the new members' rewards. The step's own readout was
# -$20.56/day net (rewards +$1.76 against the +$15-25 it expected, trading -$22.31; t -1.6):
# no clear change, read as a success. A size step: an env key with SIZE or _MULT in its name,
# or a commit whose subject, body or expectation names a *SIZE_MULT knob, a KNOB_MULT= value or
# an "xA to xB" step. Section 0 flags one that is SAME MONEY as another, or reads below zero.
SIZE_STEP_RX = re.compile(r"\b[A-Z0-9_]*SIZE_MULT\b|\b[A-Z0-9_]+_MULT\s*=|\bx\d+(?:\.\d+)?\s*(?:->|to)\s*x\d+(?:\.\d+)?\b")


def is_size_step(it: dict) -> bool:
    """A registry change that steps a size multiple (SIZE_STEP_RX)."""
    key = str(it.get("key") or "")
    if key.startswith("env:"):
        name = key[4:].split("@", 1)[0].upper()
        if "SIZE" in name or name.endswith("_MULT") or "_MULT_" in name:
            return True
    text = " ".join(str(it.get(k) or "") for k in ("subject", "body", "expect"))
    return bool(SIZE_STEP_RX.search(text))


def size_step_rows(readouts: List[dict]) -> List[dict]:
    """The size steps read out today that need their own verdict: SAME MONEY as
    another readout (judged inside a cluster), or below zero on their own."""
    out = []
    for r in readouts:
        if not r.get("size_step"):
            continue
        m = r.get("metric") or "net"
        d = r.get("delta") or {}
        if not (r.get("same_money_as") or _f(d.get("net", d.get(m))) < 0):
            continue
        out.append({"keys": r.get("keys") or [], "split": str(r.get("split") or ""), "scope": r.get("scope"),
                    "call": r.get("call"), "net": d.get("net"), "rew": d.get("rew"), "pnl": d.get("pnl"),
                    "t": (r.get("t") or {}).get("net"), "p": r.get("p"), "mde": r.get("mde"),
                    "expect_usd_day": r.get("expect_usd_day"), "same_money_as": r.get("same_money_as") or [],
                    "horizon": r.get("horizon"), "subject": ((r.get("subjects") or [""])[0])})
    return out


def registry_flags(day: date, ev: dict) -> List[dict]:
    """Section 0's rule on section 12: a size step read out today that needs its
    own verdict (size_step_rows) -- P2, strategy."""
    rg = ev.get("registry") or {}
    out = []
    for x in rg.get("size_steps") or []:
        k = (x.get("keys") or ["?"])[0]
        exp = x.get("expect_usd_day")
        out.append(_flag(f"registry:size-step-{_slug(k)}-{x.get('horizon') or 7}", "strategy", "P2",
                         f"Size step {k} reads {usd(x.get('net'))}/day net on its own readout "
                         f"(rewards {usd(x.get('rew'))}, trading {usd(x.get('pnl'))}): judge it on its own",
                         "A size step gets its own verdict from its own readout, never its cluster's (Jack "
                         "2026-12-14): did more size on the same markets pay? The 12/13 review called the nights "
                         "x6 step 'worked' inside the night family's opening while its own readout read "
                         "-$20.56/day. Give it its own `changes` entry; a step that did not pay is a size-down "
                         "or hold finding, never a reason for the next step up.",
                         [f"{', '.join(x.get('keys') or [])} live {x.get('split')}: {_cell(x.get('subject'), 90)}",
                          f"own readout: net {usd(x.get('net'))}/day (t {_fmt(x.get('t'))}; p {_fmt(x.get('p'), 3)}; "
                          f"can see +/-{usd(x.get('mde'), False)}), call {x.get('call')}"
                          + (f"; expected {usd(exp)}/day when it went live" if exp is not None else ""),
                          ("SAME MONEY as " + ", ".join(x["same_money_as"]) + ": the cluster's call is its lead's, "
                           "not this step's") if x.get("same_money_as") else "the lead of its own readout"]))
    return out


def registry_clusters(readouts: List[dict]) -> None:
    """Readouts that measure the same money -- live the same ET day on
    overlapping series, so their windows are the same days -- form one cluster
    that counts once (the 11/26 headless run: the two weekend-rain readouts were
    the same -$63/day, one TRUMPSAY launch counted as +$24 and +$20). The lead is
    the strongest called member (lowest q), else the widest scope: a narrow
    change that moved stays visible inside a wider one that didn't. Sets
    `cluster` (the lead's group) on each, `same_money_as` (the lead's keys) on
    the others. Whole-book readouts overlap everything and get no call: never
    merged. Different days are never merged (no chains across the week)."""
    idx = [i for i, r in enumerate(readouts) if r.get("_fp")]
    parent = {i: i for i in idx}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a_, i in enumerate(idx):
        for j in idx[a_ + 1:]:
            ri, rj = readouts[i], readouts[j]
            if ri["split"] == rj["split"] and ri["_fp"] & rj["_fp"]:
                parent[find(i)] = find(j)
    members: Dict[int, List[int]] = defaultdict(list)
    for i in idx:
        members[find(i)].append(i)
    for ms in members.values():
        called = [i for i in ms if str(readouts[i].get("call") or "").endswith(_CALLED)]
        if called:
            lead = min(called, key=lambda i: (_f(readouts[i].get("q"), 1.0),
                                              -abs(_f((readouts[i].get("delta") or {}).get(
                                                  readouts[i].get("metric") or "net")))))
        else:
            lead = max(ms, key=lambda i: (len(readouts[i]["_fp"]), -_f(readouts[i].get("p"), 1.0)))
        for i in ms:
            readouts[i]["cluster"] = readouts[lead]["group"]
            if i != lead:
                readouts[i]["same_money_as"] = readouts[lead]["keys"]


def registry_board(st: Dict[str, dict]) -> dict:
    """The registry's running score: one vote per readout group, and in the
    calls and the dollar sums one per cluster (overlapping readouts of the
    same money count once, at the widest scope)."""
    kinds = Counter(it.get("kind") for it in st.values())
    seen: set = set()
    calls: Counter = Counter()
    better = worse = 0.0
    merged = 0
    for it in st.values():
        for h, rd in (it.get("readouts") or {}).items():
            gk = (rd.get("group"), h)
            if gk in seen:
                continue
            seen.add(gk)
            res = rd.get("result") or {}
            if res.get("same_money_as"):
                merged += 1
                continue
            c = res.get("call") or "?"
            calls[c] += 1
            dv = _f((res.get("delta") or {}).get(res.get("metric") or "net"))
            if c.endswith("better"):
                better += dv
            elif c.endswith("worse"):
                worse += dv
    return {"changes": len(st), "kinds": dict(kinds),
            "live": sum(1 for it in st.values() if it.get("live_at")),
            "not_live": sum(1 for it in st.values() if not it.get("live_at") and not it.get("skipped")),
            "skipped": sum(1 for it in st.values() if it.get("skipped")),
            "read_out": len(seen), "merged": merged, "calls": dict(calls),
            "verdicts": dict(Counter(it["verdict"] for it in st.values() if it.get("verdict"))),
            "better_usd_day": round(better, 2), "worse_usd_day": round(worse, 2)}


def sec_registry(day: date, now: Optional[float] = None) -> dict:
    iso = day.isoformat()
    s, e = et_bounds(day)
    now = now or time.time()
    sync = registry_sync(day, now)
    st = registry_state()
    live = {k: it for k, it in st.items() if it.get("live_at") and not it.get("skipped")}
    due, window = [], []
    for k, it in live.items():
        sp = _split_day(it)
        if sp is None or sp > day:
            continue
        if _registry_due(it, day):
            due.append(k)
        elif sp < day < sp + timedelta(days=_horizon(it)):
            window.append(k)
    lo = day - timedelta(days=2 * REGISTRY_EXTEND_DAYS + 2)
    need = {(lo + timedelta(days=i)).isoformat() for i in range((day - lo).days + 1)}
    for k in due + window:
        sp, h = _split_day(live[k]), _horizon(live[k])
        need |= {(sp + timedelta(days=i)).isoformat() for i in range(-h, h + 1) if sp + timedelta(days=i) <= day}
    _supply_days(need)                  # one pass over program_history for every readout
    uk: set = set()
    for d in sorted(need):
        uk |= set(_day_agg(d) or {})
    universe = {x for x, _e in uk}
    we = pvd_wave_events() if any((it.get("scope") or {}).get("waves") for it in live.values()) else {}
    fps: Dict[str, Optional[frozenset]] = {}

    def footprint(sc: dict) -> Optional[frozenset]:
        sk = scope_key(sc)
        if sk not in fps:
            if sk == "book":
                fps[sk] = None
            else:
                m = scope_matcher(sc, universe, we)
                fps[sk] = frozenset(x for x, ev in uk if m(x, ev))
        return fps[sk]

    # every change that can overlap a window read today, back to the oldest
    # due readout's before window (the first run reads out 30 days at once)
    near_lo = min([lo] + [_split_day(live[k]) - timedelta(days=_horizon(live[k])) for k in due])
    near = [k for k, it in live.items() if near_lo <= _split_day(it) <= day]

    def confounds(g: dict) -> Tuple[List[dict], int]:
        sp, h = g["split"], g["horizon"]
        mine = footprint(g["scope"])
        out, n_book = [], 0
        for k in near:
            if k in g["keys"]:
                continue
            it = live[k]
            sk = _split_day(it)
            if not (sp - timedelta(days=h) <= sk <= sp + timedelta(days=h)):
                continue
            other = footprint(it.get("scope") or {})
            if other is None or mine is None:
                n_book += 1          # a whole-book change on either side: counted, not listed
                continue
            if mine & other:
                out.append({"key": k, "split": sk.isoformat(), "subject": (it.get("subject") or "")[:90],
                            "side": "before" if sk < sp else ("same day" if sk == sp else "after")})
        out.sort(key=lambda x: x["split"])
        return out[:12], n_book

    readouts = []
    for gk, g in registry_groups(st, due).items():
        r = change_readout(g["scope"], g["split"], g["horizon"], day, g["metric"], universe, we)
        cf, nb = confounds(g)
        later = [c for c in cf if c["side"] == "after"]
        exp_days = [st[k].get("expect_day") for k in g["keys"] if st[k].get("expect")]
        r["_fp"] = footprint(g["scope"])
        exps = [_f(st[k].get("expect_usd_day")) for k in g["keys"]
                if isinstance(st[k].get("expect_usd_day"), (int, float))]
        r.update(size_step=any(is_size_step(st[k]) for k in g["keys"]),
                 expect_usd_day=max(exps, key=abs) if exps else None)
        r.update(keys=g["keys"], group=gk, confounds=cf, book_changes_in_windows=nb,
                 clean_days=((date.fromisoformat(later[0]["split"]) - g["split"]).days - 1) if later else g["horizon"],
                 ids=sorted({i for k in g["keys"] for i in st[k].get("ids") or []}),
                 kinds=sorted({st[k].get("kind") or "?" for k in g["keys"]}),
                 expect="; ".join(dict.fromkeys(st[k]["expect"] for k in g["keys"] if st[k].get("expect"))),
                 # pre-registered: the expectation was written before this readout's day
                 expect_pre=bool(exp_days) and all(d_ and d_ < iso for d_ in exp_days),
                 scope_by=sorted({st[k].get("scope_by") or "auto" for k in g["keys"]}),
                 scope_basis="; ".join(sorted({str((st[k].get("scope") or {}).get("basis") or "")
                                               for k in g["keys"]} - {""})),
                 live=et_str(min(st[k]["live_at"] for k in g["keys"])))
        readouts.append(r)
    # false-discovery control across everything read out together: a call must
    # survive Benjamini-Hochberg at q 0.10 (11/25's back-fill: 164 testable
    # readouts, 23 called at |t| >= 2, where chance alone gives ~8 at p < 0.05)
    qs = bh_qvalues([r.get("p") if r["call"] not in ("book-wide", "no data", "no activity") else None
                     for r in readouts])
    for r, q in zip(readouts, qs):
        r["q"], r["fdr_ok"], r["fdr_m"] = q, q is not None and q <= REGISTRY_FDR_Q, sum(x is not None for x in qs)
        r["call"] = change_call(r)
    registry_clusters(readouts)
    for r in readouts:
        r.pop("_fp", None)
        registry_append({"op": "readout", "keys": r["keys"], "group": r["group"], "horizon": r["horizon"],
                         "day": iso, "result": r})
        r["subjects"] = [st[k].get("subject") or "" for k in r["keys"]][:6]
    size_steps = size_step_rows(readouts)
    rank = {"worse": 0, "new, worse": 0, "better": 1, "new, better": 1, "down": 2, "up": 2}
    # called first (worse, then better); then the most suggestive by p, a big
    # delta at p 0.9 being noise; whole-book last
    readouts.sort(key=lambda r: (rank.get(r["call"], 3 if r["call"] != "book-wide" else 4),
                                 r["p"] if r.get("p") is not None else 2.0,
                                 -abs(_f((r.get("delta") or {}).get(r["metric"])))))
    warns = []
    for gk, g in registry_groups(st, window).items():
        if g["scope"].get("book") or g["metric"] not in _MONEY or (day - g["split"]).days < 2:
            continue
        r = change_readout(g["scope"], g["split"], g["horizon"], day, g["metric"], universe, we)
        dv, t = _f(r["delta"].get(g["metric"])), r["t"].get(g["metric"])
        if r["after_days"] >= 2 and t is not None and t <= -REGISTRY_EARLY_T and \
                dv <= -max(REGISTRY_EARLY_USD, 0.25 * abs(_f(r["before"].get(g["metric"])))):
            warns.append({"keys": g["keys"], "subject": st[g["keys"][0]].get("subject"), "split": g["split"].isoformat(),
                          "scope": r["scope"], "metric": g["metric"], "after_days": r["after_days"],
                          "before": r["before"].get(g["metric"]), "after": r["after"].get(g["metric"]),
                          "delta": dv, "t": t, "supply_ratio": r.get("supply_ratio"),
                          "outside_delta": (r.get("outside") or {}).get("delta")})
    warns.sort(key=lambda w: w["delta"])
    sl: dict = {}
    if os.environ.get("IMM_REVIEW_SINCE_LIVE", "1") != "0":
        try:
            sl = since_live(day, st, live, universe, we)
        except Exception as e_:      # never cost the registry section its readouts
            sl = {"error": f"{type(e_).__name__}: {e_}"}
    went_all = sorted((it for it in st.values() if it.get("live_at") and s <= it["live_at"] < e),
                      key=lambda it: it["live_at"])
    # another bot's commits (R-261201-11) are listed apart: nothing in them to scope or judge
    went = [it for it in went_all if not it.get("other_bot")]
    went_other = [{"key": it["key"], "at": et_str(it["live_at"]), "subject": it.get("subject"),
                   "why": it.get("skipped")} for it in went_all if it.get("other_bot")]
    went_rows = [{"key": it["key"], "at": et_str(it["live_at"]), "kind": it.get("kind"),
                  "scope": scope_label(it.get("scope")), "scope_by": it.get("scope_by"),
                  "basis": (it.get("scope") or {}).get("basis"), "subject": it.get("subject"),
                  "ids": it.get("ids") or [], "skipped": it.get("skipped"), "live_basis": it.get("live_basis")}
                 for it in went]
    cutoff = now - 7 * 86400
    pend = sorted((it for it in st.values() if it.get("full") and not it.get("live_at") and not it.get("skipped")),
                  key=lambda it: -_f(it.get("ct")))
    nxt: Counter = Counter()
    for k in window:
        nxt[(_split_day(live[k]) + timedelta(days=_horizon(live[k]))).isoformat()] += 1
    return {"sync": sync, "board": registry_board(registry_state()),
            "went_live": went_rows[:40], "n_went_live": len(went_rows), "went_live_other": went_other[:20],
            "readouts": readouts[:REGISTRY_SHOW], "n_readouts": len(readouts), "size_steps": size_steps,
            # one call per cluster: a readout of the same money as another is listed, not counted
            "readout_calls": dict(Counter(r["call"] for r in readouts if not r.get("same_money_as"))),
            "n_merged": sum(1 for r in readouts if r.get("same_money_as")),
            "warnings": warns[:10], "in_window": len(window), "since_live": sl,
            "next_due": sorted(nxt.items())[:3],
            "not_live": [{"key": it["key"], "at": et_str(_f(it.get("ct"))), "kind": it.get("kind"),
                          "subject": it.get("subject")} for it in pend if _f(it.get("ct")) >= cutoff][:15],
            "not_live_old": sum(1 for it in pend if _f(it.get("ct")) < cutoff)}


def registry_ingest(day: date, items: list, first_time=None) -> dict:
    """findings.json "changes": the review scopes what went live, skips what
    cannot move P&L, and judges readouts."""
    st = registry_state()
    iso = day.isoformat()
    res: Dict[str, list] = {"scoped": [], "judged": [], "skipped": [], "rejected": []}
    for c in items[:100] if isinstance(items, list) else []:
        if not isinstance(c, dict):
            continue
        raw = c.get("keys") or c.get("shas") or c.get("key") or c.get("sha")
        raw = raw if isinstance(raw, list) else ([raw] if raw else [])
        keys = [resolve_key(st, x) for x in raw]
        if not keys or None in keys:
            res["rejected"].append({"keys": [str(x) for x in raw[:6]],
                                    "why": "unknown change key (use the Key column of evidence section 12)"})
            continue
        if first_time is not None and not first_time("changes", c):
            continue
        note = str(c.get("note") or "")[:400]
        if c.get("skip"):
            why = c["skip"] if isinstance(c["skip"], str) else (note or "skipped")
            for k in keys:
                registry_append({"op": "skip", "key": k, "note": str(why)[:300], "by": "review", "day": iso})
            res["skipped"] += keys
            continue
        sc = None
        if c.get("scope") is not None:
            sc, why = clean_scope(c["scope"])
            if sc is None:
                res["rejected"].append({"keys": keys, "why": why})
                continue
        met = c.get("metric")
        if met is not None and met not in CHANGE_METRICS:
            res["rejected"].append({"keys": keys, "why": "metric must be one of " + ", ".join(CHANGE_METRICS)})
            continue
        v = c.get("verdict")
        if v is not None and v not in CHANGE_VERDICTS:
            res["rejected"].append({"keys": keys, "why": "verdict must be one of " + ", ".join(CHANGE_VERDICTS)})
            continue
        eu = usd_day(c.get("expect_usd_day"))
        if c.get("expect_usd_day") is not None and eu is None:
            res["rejected"].append({"keys": keys, "why": "expect_usd_day must be a number ($/day)"})
            continue
        if sc is not None or met or c.get("expect") or eu is not None:
            for k in keys:
                registry_append(dict({"op": "scope", "key": k, "scope": sc or st[k].get("scope"), "metric": met,
                                      "expect": str(c.get("expect") or "")[:300] or None},
                                     **({"expect_usd_day": eu} if eu is not None else {}), by="review", day=iso))
            res["scoped"] += keys
        if v is not None:
            for k in keys:
                registry_append({"op": "verdict", "key": k, "verdict": v, "note": note,
                                 "finding": c.get("finding"), "by": "review", "day": iso})
            res["judged"] += keys
    return res


def registry_add(sha: str, day: date, note: str = "") -> Optional[str]:
    """Register a commit the rules missed (an imm_dashboard family rule, say)."""
    code, out = _git("log", "-1", "--format=%x1e%H%x1f%ct%x1f%s%x1f%b%x1d", "--name-only", sha)
    if code != 0:
        return None
    st = registry_state()
    for chunk in out.split("\x1e"):
        head, _, files = chunk.partition("\x1d")
        parts = head.split("\x1f")
        if len(parts) < 3 or not re.fullmatch(r"[0-9a-f]{40}", parts[0].strip()):
            continue
        full = parts[0].strip()
        if any(it.get("full") == full for it in st.values()):
            return next(k for k, it in st.items() if it.get("full") == full)
        names = [l.strip() for l in files.splitlines() if l.strip()]
        key = full[:7] if full[:7] not in st else full[:10]
        registry_append({"op": "register", "key": key, "full": full, "kind": change_kind(names) or "manual",
                         "ct": int(_f(parts[1])), "subject": parts[2].strip()[:200],
                         "body": (parts[3] if len(parts) > 3 else "").strip()[:600], "files": names[:40],
                         "ids": subject_ids(parts[2]), "registered": day.isoformat(), "note": note[:300],
                         "scope": infer_scope(parts[2], parts[3] if len(parts) > 3 else "",
                                              _family_aliases(_recent_series(day)))})
        return key
    return None


# ---------------------------------------------------------------------------
# Before/after measurement for loop closure
# ---------------------------------------------------------------------------

def _supply(day_iso: str, series_rx) -> float:
    tot = 0.0
    for r in _iter_jsonl(os.path.join(STATUS_DIR, "program_history.jsonl")):
        if r.get("date") == day_iso:
            _SUPPLY_BASIS[day_iso] = "complete" if r.get("read") == "complete" else "capped"
            if series_rx(r.get("series") or ""):
                tot += _f(r.get("total_reward_raw"))
    return tot


MEASURE_SPLIT_DAY = ("auto", "after", "out")


SERIES_SUMS = ("rew", "pnl", "cr", "cs", "rest", "fills", "cts")


def series_days(pattern: str, days: int = 7, end: Optional[date] = None,
                split: Optional[str] = None) -> dict:
    """`imm_review.py series` (R-261202-06): one row an ET day for the markets whose
    series matches `pattern` (a regex), from the day archive read through its own
    field index: rewards (MODELLED), the trading (MEASURED at the last trade) split into
    new fills, carry re-marked and carry settled, $ resting, fills and contracts. Four
    runs in a row wrote this as a python snippet by hand. With `split` (YYYY-MM-DD), the
    days before it and from it on are summed too. Read-only."""
    rx = re.compile(pattern)
    end = end or prior_et_day()
    rows = []
    for i in range(max(1, int(days)) - 1, -1, -1):
        d = (end - timedelta(days=i)).isoformat()
        blob = load_archive(d)
        if not blob:
            rows.append({"day": d, "missing": True})
            continue
        r = {"day": d, "markets": 0, **{k: 0.0 for k in SERIES_SUMS}}
        for t, v in market_rows(blob):
            if rx.search(series_of(t)):
                r["markets"] += 1
                for k in SERIES_SUMS:
                    r[k] += _f(v.get(k))
        r["new_fills"] = r["pnl"] - r["cr"] - r["cs"]
        r["net"] = r["rew"] + r["pnl"]
        rows.append({k: round(x, 2) if isinstance(x, float) else x for k, x in r.items()})
    out = {"pattern": pattern, "days": rows}
    if split:
        sp = date.fromisoformat(split).isoformat()
        for name, sel in (("before", [r for r in rows if r["day"] < sp and not r.get("missing")]),
                          ("after", [r for r in rows if r["day"] >= sp and not r.get("missing")])):
            tot = {k: round(sum(r[k] for r in sel), 2) for k in SERIES_SUMS + ("new_fills", "net")}
            out[name] = dict(tot, n_days=len(sel), net_day=round(tot["net"] / len(sel), 2) if sel else None)
    return out


def series_text(res: dict) -> str:
    """series_days as a table: one line a day, then the before / after sums."""
    L = [f"series ~ /{res['pattern']}/: rewards MODELLED, trading MEASURED at the last trade "
         "(new fills + carry re-marked + carry settled)",
         f"{'ET day':<10} {'rewards':>10} {'trading':>10} {'new fills':>10} {'carry re-m':>10} "
         f"{'carry sett':>10} {'net':>10} {'$ resting':>11} {'fills':>6} {'contracts':>10} {'mkts':>5}"]

    def line(label, r):
        return (f"{label:<10} {r['rew']:>10,.2f} {r['pnl']:>10,.2f} {r['new_fills']:>10,.2f} {r['cr']:>10,.2f} "
                f"{r['cs']:>10,.2f} {r['net']:>10,.2f} {r['rest']:>11,.0f} {r['fills']:>6,.0f} {r['cts']:>10,.0f}")
    for r in res["days"]:
        L.append(f"{r['day']:<10} (no day archive)" if r.get("missing") else line(r["day"], r) + f" {r['markets']:>5}")
    for name in ("before", "after"):
        if name in res:
            s = res[name]
            per = "n/a" if s["net_day"] is None else f"{s['net_day']:,.2f}"
            L.append(line(name, s) + f"  ({s['n_days']} days, net/day {per})")
    return "\n".join(L)


# WHAT THE EVENTS FLAGGED "BUILDING INTO A PROGRAM END" WENT ON TO DO (R-261228-07; standing
# approval S1). Section 2b flagged about 60 events from 12/07 to 12/28 and nobody had the class's
# rate, so no rule could be weighed against the rewards it gives up. `measure-flag program-end`
# reads the packs' own flags and the day archive. An event counts once, from its first flagged day
# F, to the last archived day:
#   F's new fills       what a rule against adding on F could have avoided at once
#   the build's carry   the later days' carry on the part of the position built on F: each
#                       market's carry times (|end of F| - |start of F|) / |end of F|, the split a
#                       MODEL (the archive does not keep which contracts were sold later)
#   rewards on F        the most such a rule gives up (it would stop one side, not both)
# A flag is read at the end of the day, so a rule could act on it only by seeing the build come:
# this prices the best case. It writes nothing but moat/program_end_builds.jsonl, one row an
# event, which also keeps the events of packs that are gone.
PROGRAM_END_SINCE = "2026-12-07"          # the first pack with the flag
PROGRAM_END_FILE = "program_end_builds.jsonl"


def program_end_flags(since: str, to: str) -> Tuple[Dict[str, dict], Dict[str, int]]:
    """({event: its flagged days, and the first day's row}, {pack day: flagged events its table
    left out}) from the evidence packs of `since` to `to`."""
    out: Dict[str, dict] = {}
    cut: Dict[str, int] = {}
    d = date.fromisoformat(since)
    while d.isoformat() <= to:
        iso, d = d.isoformat(), d + timedelta(days=1)
        conc = (_load_json(os.path.join(REVIEW_DIR, iso, "evidence.json"), None) or {}).get("concentration") or {}
        rows = [r for r in conc.get("rows") or [] if r.get("end_flag") or CONC_END_FLAG in (r.get("flag") or [])]
        if (conc.get("into_end") or 0) > len(rows):
            cut[iso] = conc["into_end"] - len(rows)
        for r in rows:
            e = out.setdefault(r["event"], {"event": r["event"], "family": r.get("family"), "way": r.get("way") or "",
                                            "net_cts": r.get("net"), "end_et": (r.get("program") or {}).get("end_et"),
                                            "flag_days": []})
            e["flag_days"].append(iso)
    return out, cut


def program_end_builds(since: str = PROGRAM_END_SINCE, to: Optional[str] = None) -> dict:
    """{"since", "to", "rows": one an event (the comment above), "cut"}."""
    days = [x for x in archive_days() if since <= x and (to is None or x <= to)]
    if not days:
        return {"since": since, "to": to, "rows": [], "cut": {}}
    evs, cut = program_end_flags(since, days[-1])
    try:
        with open(os.path.join(MOAT_DIR, PROGRAM_END_FILE), encoding="utf-8") as fh:
            for r in (json.loads(x) for x in fh if x.strip()):
                if r["event"] not in evs and since <= r["flag_days"][0] <= days[-1]:
                    evs[r["event"]] = {k: r.get(k) for k in ("event", "family", "way", "net_cts", "end_et",
                                                             "flag_days")}
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        pass
    for e in evs.values():
        e.update({k: 0.0 for k in ("rew_first", "fills_first", "carry_first", "rew_later", "fills_later",
                                   "carry_later", "build_carry")}, archived=False)
    built: Dict[str, float] = {}               # {market: the share of its position built on its event's F}
    for iso in days:
        for t, v in market_rows(load_archive(iso) or {}):
            e = evs.get(event_of(t))
            if e is None or iso < e["flag_days"][0]:
                continue
            carry = _f(v.get("cr")) + _f(v.get("cs"))
            fills = _f(v.get("pnl")) - carry
            if iso == e["flag_days"][0]:
                e["archived"] = True
                p0, p1 = _f(v.get("pos0")), _f(v.get("pos1"))
                own = abs(p0) if p0 * p1 > 0 else 0.0
                built[t] = max(0.0, 1.0 - own / abs(p1)) if p1 else 0.0
                e["rew_first"] += _f(v.get("rew"))
                e["fills_first"] += fills
                e["carry_first"] += carry
            else:
                e["rew_later"] += _f(v.get("rew"))
                e["fills_later"] += fills
                e["carry_later"] += carry
                e["build_carry"] += carry * built.get(t, 0.0)
    rows = []
    for e in evs.values():
        e["build"] = e["fills_first"] + e["build_carry"]
        e["trading"] = e["fills_first"] + e["carry_first"] + e["fills_later"] + e["carry_later"]
        e["net"] = e["rew_first"] + e["rew_later"] + e["trading"]
        rows.append({k: round(x, 2) if isinstance(x, float) else x for k, x in e.items()})
    return {"since": since, "to": days[-1], "cut": cut, "rows": sorted(rows, key=lambda r: (r["build"], r["event"]))}


def save_program_end_builds(res: dict) -> None:
    os.makedirs(MOAT_DIR, exist_ok=True)
    path = os.path.join(MOAT_DIR, PROGRAM_END_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        for r in sorted(res["rows"], key=lambda r: (r["flag_days"][0], r["event"])):
            fh.write(json.dumps({**r, "to": res["to"]}) + "\n")
    os.replace(path + ".tmp", path)


def program_end_text(res: dict, show: int = 8) -> str:
    rows = [r for r in res["rows"] if r["archived"]]
    if not rows:
        return f"No event flagged {CONC_END_FLAG} from {res['since']} on."
    s = {k: sum(r[k] for r in rows) for k in ("rew_first", "fills_first", "carry_first", "rew_later", "fills_later",
                                              "carry_later", "build_carry", "build", "trading", "net")}
    lost = [r for r in rows if r["build"] < 0]
    L = [f"{CONC_END_FLAG}: {len(rows)} events flagged {res['since']} to {res['to']}, each once, from its first flagged "
         f"day to {res['to']}. Rewards MODELLED, trading MEASURED at the last trade.",
         f"  All of it: net {usd(s['net'])} = rewards {usd(s['rew_first'] + s['rew_later'])}, trading {usd(s['trading'])}. "
         f"An event's median net {usd(statistics.median(r['net'] for r in rows))}.",
         f"  Trading: new fills on the first day {usd(s['fills_first'])}, later new fills {usd(s['fills_later'])}, carry "
         f"{usd(s['carry_first'] + s['carry_later'])}.",
         f"  The first day's build: {usd(s['build'])} = its new fills {usd(s['fills_first'])} + its later carry "
         f"{usd(s['build_carry'])} (the split is modelled); median {usd(statistics.median(r['build'] for r in rows))}, "
         f"{len(lost)} of {len(rows)} lost.",
         f"  A rule against adding on that day gives up at most {usd(s['rew_first'], signed=False)} of rewards: "
         f"{usd(-s['build'] - s['rew_first'])} for the class, in the best case."]
    big = max(rows, key=lambda r: abs(r["build"]))
    L.append(f"  Without its largest event ({big['event']}, {usd(big['build'])}) the build is "
             f"{usd(s['build'] - big['build'])} and the rule {usd(-s['build'] + big['build'] - s['rew_first'] + big['rew_first'])}.")
    if res["cut"]:
        L.append(f"  Not in it: {sum(res['cut'].values())} flags the packs' tables cut off ("
                 + ", ".join(f"{d[5:]} {n}" for d, n in sorted(res["cut"].items())) + ").")
    gone = len(res["rows"]) - len(rows)
    if gone:
        L.append(f"  {gone} flagged event(s) have no archive row on that day and are left out.")
    L.append(f"  {'event':<34} {'first':<6} {'ends':<12} {'build':>10} {'rewards':>9} {'net':>10}")
    for r in rows[:show] + (["..."] if len(rows) > 2 * show else []) + rows[max(show, len(rows) - show):]:
        L.append("  ..." if r == "..." else
                 f"  {r['event'][:34]:<34} {r['flag_days'][0][5:]:<6} {str(r['end_et'] or '?'):<12} "
                 f"{usd(r['build']):>10} {usd(r['rew_first'], signed=False):>9} {usd(r['net']):>10}")
    return "\n".join(L)


def measure(pattern: Optional[str], family: Optional[str], split: str,
            before: int = 7, after: int = 7, split_day_mode: str = "auto") -> dict:
    """Before/after on the day archive for a selector, split at `split`.

    The split day (R-261126-05). A plain date is ambiguous: the change may have
    gone live mid-day. So by default that day is held out of both windows. It
    is always shown on its own under "split_day", so it is never invisible
    (on 11/27, measure printed "after: days 0" for the day Goodreads lost
    -$236). The split day counts as AFTER when:
      - the split is an explicit 00:00 ET;
      - the scope has no market in an archived before window (it began that
        day, so nothing from before the change is mixed in);
      - or split_day_mode is "after".
    "out" always holds it out. A window whose days hold no market of the
    scope says so: its zeros mean no exposure, not a measured zero.

    A bare time (2026-11-26T15:19) is ET, like every time the review writes.
    Before 11/27 it was read as UTC, five hours early; a Z or an offset is
    still honoured."""
    if split_day_mode not in MEASURE_SPLIT_DAY:
        raise SystemExit("bad --split-day (auto, after or out)")
    timed = "T" in split
    try:
        if timed:
            d0 = datetime.fromisoformat(split[:-1] + "+00:00" if split.endswith("Z") else split)
            if d0.tzinfo is None:
                d0 = d0.replace(tzinfo=ET)
        else:
            d0 = datetime.combine(date.fromisoformat(split), dtime(0, 0), tzinfo=ET)
    except ValueError:
        raise SystemExit("bad --split")
    sdt = d0.astimezone(ET)
    split_day = sdt.date()
    at_midnight = timed and (sdt.hour, sdt.minute, sdt.second) == (0, 0, 0)
    rx = re.compile(pattern) if pattern else None

    def match(t: str) -> bool:
        if rx is not None:
            return bool(rx.search(t))
        return family_of(series_of(t))[0].lower() == (family or "").lower()

    def ser_match(s: str) -> bool:
        if rx is not None:
            return bool(rx.search(s))
        return family_of(s)[0].lower() == (family or "").lower()

    days = archive_days()
    sd_iso = split_day.isoformat()
    pre = [d for d in days if split_day - timedelta(days=before) <= date.fromisoformat(d) < split_day]
    hist = os.path.exists(os.path.join(STATUS_DIR, "program_history.jsonl"))

    def per_day(ds):
        out = []
        for d in ds:
            b = load_archive(d)
            if not b:
                continue
            # every key present on an idle day too: summ() reads fills / rest / mt
            # directly (the 11/26 headless run's finding: measure died on an idle-day scope)
            a = defaultdict(float, {k: 0.0 for k in SUM_KEYS})
            tick = set()
            for t, v in market_rows(b):
                if match(t):
                    tick.add(t)
                    for k in SUM_KEYS:
                        a[k] += _f(v.get(k))
            a["net"] = a["rew"] + a["pnl"]
            a["supply"] = _supply(d, ser_match) if hist else 0.0
            a["tickers"] = tick
            out.append((d, dict(a)))
        return out

    a = per_day(pre)
    sd_rows = per_day([sd_iso]) if sd_iso in days else []
    if split_day_mode == "after" or at_midnight:
        counted, why = "after", ("the split is 00:00 ET" if at_midnight else "--split-day after")
    elif split_day_mode == "out":
        counted, why = "out", "--split-day out"
    elif a and not any(r["tickers"] for _, r in a):
        counted, why = "after", ("the scope has no market in the before window, so nothing from before "
                                 "the change is mixed into its first day")
    else:
        counted, why = "out", ("a date split may be mid-day, so the day mixes before and after; pass "
                               "--split-day after, or the live time as --split DATE THH:MM (ET)")
    if counted == "after":
        post = [d for d in days if split_day <= date.fromisoformat(d) < split_day + timedelta(days=after)]
    else:
        post = [d for d in days if split_day < date.fromisoformat(d) <= split_day + timedelta(days=after)]
    b = per_day(post)

    def summ(rows):
        if not rows:
            return {"days": 0, "note": "no archived ET day in this window"
                    + (f" (the archive ends {days[-1]})" if days else "")}
        n = len(rows)
        net = [r["net"] for _, r in rows]
        sup = sum(r.get("supply", 0.0) for _, r in rows)
        rew = sum(r["rew"] for _, r in rows)
        mk = set().union(*(r["tickers"] for _, r in rows))
        out_ = {"days": n, "markets": len(mk), "rew_day": round(rew / n, 2),
                "pnl_day": round(sum(r["pnl"] for _, r in rows) / n, 2),
                "net_day": round(sum(net) / n, 2), "net_sd": round(statistics.pstdev(net), 2) if n > 1 else None,
                "fills_day": round(sum(r["fills"] for _, r in rows) / n, 1),
                "rest_day": round(sum(r["rest"] for _, r in rows) / n, 0),
                "mt_c": cpc(sum(r.get("mt", 0) for _, r in rows), sum(r.get("mt_cts", 0) for _, r in rows)),
                "rew_per_supply": round(rew / sup * 1e6, 4) if sup > 0 else None}
        if not mk:
            out_["note"] = "no market of the scope in these days: its zeros are no exposure, not a measured zero"
        return out_

    sa, sb = summ(a), summ(b)
    supply_note = _supply_basis_note(d for d, _r in a + b) if hist else None
    if supply_note:
        for s in (sa, sb):
            if "rew_per_supply" in s:
                s["rew_per_supply"] = None
    sd = {"day": sd_iso, "counted": counted, "why": why}
    sd.update(summ(sd_rows) if sd_rows else {"days": 0, "note": "the split day is not archived (yet)"})
    out = {"selector": pattern or ("family=" + str(family)), "split": split, "split_day": sd,
           "before": sa, "after": sb, "basis": "before/after, not causal; rew MODELLED, pnl MEASURED"}
    if supply_note:
        out["supply_note"] = supply_note
    if sa.get("days") and sb.get("days"):
        out["delta_net_day"] = round(sb["net_day"] - sa["net_day"], 2)
        if not sa.get("markets"):
            out["delta_note"] = "the scope had no market before: the delta is the scope's own net"
        va = [r["net"] for _, r in a]
        vb = [r["net"] for _, r in b]
        if len(va) > 1 and len(vb) > 1:
            se = math.sqrt(statistics.pvariance(va) / len(va) + statistics.pvariance(vb) / len(vb))
            out["t_stat"] = round(out["delta_net_day"] / se, 2) if se > 0 else None
    out["daily"] = {"before": [(d, round(r["net"], 2)) for d, r in a],
                    "split_day": [(d, round(r["net"], 2)) for d, r in sd_rows],
                    "after": [(d, round(r["net"], 2)) for d, r in b]}
    return out


# ---------------------------------------------------------------------------
# collect + evidence.md
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 0. Flags: what the collector finds by rule, which the review must raise
# ---------------------------------------------------------------------------
# Jack 2026-11-29: "these should be flagged, fix the root issue of why they
# werent flagged". The 11/28 review left out two things its own pack held: a
# test that deleted the live wave list and the UNWIND_ONLY_WAVES switch at
# 02:08Z (only a memory note and a config-diff line in section 11 showed it),
# and 37 files of uncommitted live code (3 raised, by the 24h rule). The root:
# what reached Jack was wholly the model's choice, and nothing in the pack
# called either one an incident. Now the collector detects them by rule,
# section 0 lists them first with the fingerprint to file each under, and the
# email shows every flag in its own card with whether the review raised it, so
# an omission shows on Jack's phone instead of passing in silence.
# IMM_REVIEW_FLAGS=0 turns it off.
INCIDENT_MARKERS = (b"UNWIND ONLY", b"HALT file present", b"post-vote dead books: ")
INCIDENT_LINES_MAX = 4000
_SWITCH_RX = re.compile(r"\b((?:WAVES )?UNWIND ONLY(?: EXCEPT THE WAVES)?) (ON|OFF)\b")
_PVD_COUNT_RX = re.compile(r"post-vote dead books: (\d+) market\(s\) in (\d+) event")
START_GRACE_SECS = 600            # a switch logs ON on a bot start: not a flip
LIST_DROP_FRAC = 0.5              # the wave list fell to under half of what it was ...
LIST_DROP_MIN = 200               # ... from at least this many markets
LIST_BACK_FRAC = 0.9              # and was back once it held 90% of that again
FLIP_P1_SECS = 6 * 3600           # a switch off and back on inside this: an accident until shown otherwise
FIXTURE_SINKS = ("marks", "selection_snapshot", "fills", "orders")
_FIXTURE_TICKER = re.compile(rb"KX[A-Z0-9]+-99(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2}[A-Z0-9.-]*")
FIXTURE_FINDS_MAX = 200000        # "-99" finds read per file before giving up
INCIDENT_WORDS = re.compile(r"\b(incident|deleted|wiped|outage|restor(?:e|ed|ing)|clobber\w*|corrupt\w*|"
                            r"by mistake|accident\w*|lost the)\b", re.I)


def _flag(fp: str, kind: str, sev: str, title: str, detail: str, evidence: List[str]) -> dict:
    return {"fingerprint": fp, "kind": kind, "severity": sev, "title": title, "detail": detail,
            "evidence": evidence[:6]}


def switch_flags(day: date, lines: List[Tuple[float, str]], starts: List[float]) -> List[dict]:
    """Every switch-file transition the bot logged on the day. An ON within
    START_GRACE_SECS of a bot start is the start reading a file that was
    already there, not a flip. An OFF and back ON inside FLIP_P1_SECS is P1."""
    ev: Dict[str, List[Tuple[float, str]]] = defaultdict(list)
    for ts, msg in lines:
        m = _SWITCH_RX.search(msg)
        if not m:
            continue
        name, state = m.group(1), m.group(2)
        if state == "ON" and any(0 <= ts - s <= START_GRACE_SECS for s in starts):
            continue
        ev[name].append((ts, state))
    out = []
    for name, seq in sorted(ev.items()):
        seq.sort()
        steps = ", ".join(f"{s} {et_str(t, '%H:%M')}" for t, s in seq[:8])
        flip = None
        for (t0, s0), (t1, s1) in zip(seq, seq[1:]):
            if s0 != s1 and t1 - t0 <= FLIP_P1_SECS:
                flip = (t0, s0, t1, s1)
                break
        if flip:
            mins = (flip[2] - flip[0]) / 60.0
            title = (f"The {name} switch went {flip[1]} at {et_str(flip[0], '%H:%M')} ET and back {flip[3]} "
                     f"{mins:.0f} min later")
            sev = "P1"
        else:
            title = f"The {name} switch changed on the day: {steps} ET"
            sev = "P2"
        out.append(_flag(f"incident:switch-{_slug(name)}-{day.isoformat()}", "incident", sev, title,
                         "A switch file the bot reads every cycle changed state. Say who changed it and why; a "
                         "flip nobody chose (a test, a script, a sweep of run-logs) is an incident: what quoted "
                         "while it was off, and what stops it happening again.",
                         [f"bot log: {name} {s} at {et_str(t)} ET" for t, s in seq]))
    return out


def list_flags(day: date, lines: List[Tuple[float, str]]) -> List[dict]:
    """The wave list (post_vote_dead_books.json) falling to under half its size
    in one reload, from LIST_DROP_MIN+ markets: on 11/29 02:08Z a test deleted
    it and the bot went from 7,804 listed markets to 24."""
    pts = []
    for ts, msg in lines:
        m = _PVD_COUNT_RX.search(msg)
        if m:
            pts.append((ts, int(m.group(1))))
    pts.sort()
    out = []
    i = 1
    while i < len(pts):
        (t0, n0), (t1, n1) = pts[i - 1], pts[i]
        if n0 >= LIST_DROP_MIN and n1 < LIST_DROP_FRAC * n0:
            low, back = n1, None
            j = i
            while j < len(pts):
                low = min(low, pts[j][1])
                if pts[j][1] >= LIST_BACK_FRAC * n0:
                    back = pts[j]
                    break
                j += 1
            if back:
                tail = (f"back to {back[1]:,} at {et_str(back[0], '%H:%M')} ET "
                        f"({(back[0] - t1) / 60:.0f} min later)")
            else:
                tail = f"still {pts[-1][1]:,} at its last reload of the day"
            out.append(_flag(f"incident:wave-list-collapse-{day.isoformat()}", "incident",
                             "P1" if back else "P2",
                             f"The wave list fell from {n0:,} to {n1:,} markets at {et_str(t1, '%H:%M')} ET; {tail}",
                             "The bot quotes only what the wave list holds, so a collapse takes those markets dark "
                             "(and a restore that misses entries leaves them dark). A wave ending on purpose is "
                             "fine: say which. Otherwise find what wrote the file, and what stops it.",
                             [f"bot log {et_str(t0)} ET: {n0:,} markets listed", f"bot log {et_str(t1)} ET: {n1:,}",
                              f"lowest {low:,}"]))
            i = j + 1 if back else len(pts)
            continue
        i += 1
    return out[:3]


def halt_flags(day: date, lines: List[Tuple[float, str]]) -> List[dict]:
    """The HALT file present on any cycle: the bot cancelled everything and sat idle."""
    ts = [t for t, msg in lines if "HALT file present" in msg]
    if not ts:
        return []
    return [_flag(f"incident:halt-file-{day.isoformat()}", "incident", "P1",
                  f"The HALT file stopped the bot from {et_str(min(ts), '%H:%M')} to {et_str(max(ts), '%H:%M')} ET "
                  f"({len(ts)} cycles)",
                  "Every order was cancelled and nothing quoted while it was there. Say who created it and why.",
                  [f"bot log: 'HALT file present' x{len(ts)}"])]


def fixture_rows(day: date) -> Dict[str, Dict[str, int]]:
    """{sink file: {fixture ticker: rows}}: test-fixture tickers (a 99 year,
    KXGOOD-99DEC31-A) in the day's live sinks. Only a test writes them; one in
    a live sink means a test ran against the live run-logs (11/29 02:08Z)."""
    import mmap
    out: Dict[str, Dict[str, int]] = {}
    for u in utc_dates(day):
        for sink in FIXTURE_SINKS:
            p = os.path.join(STATUS_DIR, f"{sink}_{u}.jsonl")
            try:
                if os.path.getsize(p) == 0:
                    continue
                fh = open(p, "rb")
            except OSError:
                continue
            found: Counter = Counter()
            with fh:
                try:
                    mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
                except (OSError, ValueError):
                    continue
                with mm:
                    i, n = mm.find(b"-99"), 0
                    while i != -1 and n < FIXTURE_FINDS_MAX:
                        n += 1
                        a = mm.rfind(b'"', max(0, i - 40), i)
                        b = mm.find(b'"', i, i + 60)
                        if a != -1 and b != -1:
                            tok = mm[a + 1:b]
                            if _FIXTURE_TICKER.fullmatch(tok):
                                found[tok.decode("ascii", "replace")] += 1
                        i = mm.find(b"-99", i + 3)
            if found:
                out[os.path.basename(p)] = dict(found.most_common(5))
    return out


def fixture_flags(day: date, hits: Dict[str, Dict[str, int]]) -> List[dict]:
    if not hits:
        return []
    n = sum(sum(v.values()) for v in hits.values())
    tick = sorted({t for v in hits.values() for t in v})
    return [_flag(f"incident:test-rows-in-live-sinks-{day.isoformat()}", "incident", "P1",
                  f"A test wrote into the live sinks: {n:,} rows of fixture tickers ({', '.join(tick[:3])})",
                  "Fixture tickers (a 99 year) come only from a test module, so a test ran against the live "
                  "run-logs: check the live switch files, the wave list and imm_state.json for what else it "
                  "wrote or deleted (11/29 02:08Z: all three). Tests run only as python -m unittest, which "
                  "installs the sandbox.",
                  [f"{f}: " + ", ".join(f"{t} x{c}" for t, c in v.items()) for f, v in sorted(hits.items())])]


def memory_incident_flags(day: date, notes: List[dict]) -> List[dict]:
    """A memory note another session wrote on the day that describes an
    incident (deleted, wiped, restored, outage ...): the 11/28 pack listed the
    02:08Z note and the review never raised it."""
    out = []
    for n in notes:
        text = f"{n.get('name') or ''} {n.get('description') or ''}"
        m = INCIDENT_WORDS.search(text)
        if not m:
            continue
        out.append(_flag(f"incident:note-{_slug(n.get('name') or n.get('file') or '')}", "incident", "P2",
                         f"A session recorded an incident: {_one_line(n.get('description'), 150)}",
                         f"Memory note {n.get('file')} ({n.get('at')} ET) says \"{m.group(0)}\". Raise what "
                         "happened, what it cost, whether it is fully restored and whether its root fix is "
                         "committed; or close this as not an incident, saying why.",
                         [f"memory note {n.get('file')} at {n.get('at')} ET"]))
    return out[:4]


def code_flags(git: dict) -> List[dict]:
    """Uncommitted code the box runs: one flag, the files listed. P1 when the
    running bot's own files have differed from git for UNCOMMITTED_BOT_P1_H+."""
    uc = (git or {}).get("uncommitted_code") or {}
    if not uc.get("n") and not uc.get("untracked_imported") and not uc.get("untracked_task_scripts"):
        return []
    bot = uc.get("bot") or []
    oldest = uc.get("bot_oldest_h")
    sev = "P1" if bot and oldest is not None and oldest >= UNCOMMITTED_BOT_P1_H else "P2"
    kinds = uc.get("by_kind") or {}
    parts = [f"{kinds.get(k, 0)} {lab}" for k, lab in (("bot", "in the bot"), ("code", "other scripts"),
                                                       ("test", "tests")) if kinds.get(k)]
    heads = []
    if uc.get("n"):
        heads.append(f"{uc.get('n', 0)} code files are uncommitted ({', '.join(parts)}; {uc.get('lines', 0):,} lines)")
    if uc.get("untracked_imported"):
        heads.append(f"{len(uc['untracked_imported'])} untracked module(s) they import")
    if uc.get("untracked_task_scripts"):
        heads.append(f"{len(uc['untracked_task_scripts'])} untracked script(s) scheduled tasks run")
    title = ", ".join(heads)

    def _age(r):
        o, n = r.get("oldest_h", r.get("age_h")), r.get("age_h")
        if o is not None and n is not None and o - n >= 1:
            return f"uncommitted for {o:.0f}h (newest change {n:.0f}h ago)"
        return f"last changed {n}h ago"
    ev = [f"{r['path']} +{r['add']}/-{r['del']}, {_age(r)}" for r in bot]
    ev += [f"untracked {x['path']}, imported by {x['imported_by']} changed file(s)"
           + (f"; its test {', '.join(x['tests'])} is untracked too" if x.get("tests") else "")
           for x in uc.get("untracked_imported") or []][:2]
    ev += [f"untracked {s['path']}, run by task {s['tasks'][0]}" + (f" (via {s['via']})" if s.get("via") else "")
           for s in uc.get("untracked_task_scripts") or []][:3]
    return [_flag("ops:uncommitted-live-code", "ops", sev, title,
                  "incentive_mm.py redeploys on every save, so a dirty copy IS the running bot: code no commit "
                  "holds, which the change registry cannot measure and no revert can undo, and which the sync or "
                  "another session's checkout can lose. Name each file's owner (the session or memory note), "
                  "and plan the commit: a file whose NEWEST change is under 24h old goes back to the session at "
                  "work, an older one is committed after its tests pass. Judge age by the hunks (section 6), "
                  "never the file date: a commit landed past the dirty tree rewrites the file. Include the "
                  "untracked modules, their tests and the scripts tasks run. Never sweep it into an unrelated "
                  "commit.", ev)]


# ---------------------------------------------------------------------------
# 6b. The limits audit (imm_limits_audit.py; task "KL imm limits-audit", every 5 min)
# ---------------------------------------------------------------------------

LIMITS_AUDIT_TASK = "KL imm limits-audit"
LIMITS_AUDIT_EVERY_MIN = 5.0
LIMITS_AUDIT_STALE_MIN = 15.0     # no run for this long when the pack is built: stopped (P1)
LIMITS_AUDIT_GAP_MIN = 15.0       # a gap this long inside the day: that long with no check (P2)
LIMITS_AUDIT_FAILED_P2 = 3        # failed runs on the day that make a P2 flag
LIMITS_AUDIT_BLIND_RUNS = 6       # failed runs in a row now that count as stopped (its blind alert's bar)
LIMITS_AUDIT_KEEP_DAYS = 60       # its prune's default keep (imm_limits_audit.KEEP_DAYS)
LIMITS_AUDIT_PRUNE_LATE_DAYS = 2  # running, but no prune for this many UTC days: the prune stopped (P2)


def _la_err_kind(err) -> str:
    """'read: TimeoutError: run deadline ...' -> 'read: TimeoutError'; 'read truncated: ...' -> 'read truncated'."""
    parts = str(err or "?").split(":")
    return f"{parts[0].strip()}: {parts[1].strip()}" if len(parts) > 2 else parts[0].strip()


# The audit's own run record (R-261206-03): limits_audit/runs_<UTC day>.jsonl, a "start" row
# ({"ev", "at", "pid", "avail_mb"}) as each run starts and an "end" row ({"ev", "at", "pid",
# "secs", "exit", "avail_mb"}) as it ends. 12/06's 41-minute gap could not name its cause: the
# day file holds only the runs that got as far as a row. Each gap now says what the record
# holds for the run before it and inside it. A run's start row comes before its audit row's ts
# (taken once it is under way), so a start up to LIMITS_AUDIT_RUN_SLACK_S after the gap's first
# row is that row's run, and one that close to the gap's end is the run that ended it.
LIMITS_AUDIT_RUN_SLACK_S = 60.0
LIMITS_AUDIT_RUN_BACK_S = 3600.0     # how far back the run before a gap is looked for
LIMITS_AUDIT_RUN_LIST = 8            # pids listed for the runs inside a gap


def _la_runs_day(d: str, u: str, cache: dict) -> Optional[List[dict]]:
    """One UTC day's run record: its start and end rows, each with its time ("_at") and pid
    ("_pid"); None when the day has no file. A line that does not parse, is not a row, or
    lacks its event, time or pid is skipped. Read-only; memoised in `cache`."""
    if u in cache:
        return cache[u]
    p = os.path.join(d, f"runs_{u}.jsonl")
    rows: Optional[List[dict]] = None
    if os.path.exists(imm_logfiles.resolve(p)):
        rows = []
        for r in _iter_jsonl(p):
            if not isinstance(r, dict) or r.get("ev") not in ("start", "end") or r.get("pid") in (None, ""):
                continue
            at = _ts_of(r.get("at"))
            if at is not None:
                rows.append(dict(r, _at=at, _pid=str(r["pid"])))
    cache[u] = rows
    return rows


def _la_int(v) -> Optional[int]:
    try:
        return None if v is None or isinstance(v, bool) else int(round(float(v)))
    except (TypeError, ValueError):
        return None


def market_usd_caps(at: float) -> Tuple[float, Dict[str, float]]:
    """(the $ cap a market, {series: its own}) of the bot start in force at `at`; (0, {}) with no
    config on file."""
    cfg = {}
    for ts, c in config_timeline():
        if ts > at:
            break
        cfg = c
    by = cfg.get("code:MARKET_USD_CAP_SERIES")
    if isinstance(by, str):
        try:
            by = ast.literal_eval(by)
        except (ValueError, SyntaxError):
            by = None
    return _f(cfg.get("code:MARKET_USD_CAP")), {k: _f(v) for k, v in by.items()} if isinstance(by, dict) else {}


_LA_LOT = re.compile(r"(\d+(?:\.\d+)?)@(\d+(?:\.\d+)?)c")


def breach_class(f: dict, caps: Tuple[float, Dict[str, float]]) -> dict:
    """What kind of breach a finding is (R-261217-13: ruling a day's took five hand calls):
    {"cls", "usd", "cap_usd"}. "duplicate lot": two resting lots of one size on the side (the
    12/17 rule: an order placed again before its first left the book). "unit mismatch": a cap
    counted in contracts whose dollars sit under the market's $ cap. "overage" otherwise. usd is
    the resting lots' cost, a bid at its price and an ask at 100 less it; the class is a reading
    aid, not a ruling."""
    ask = str(f.get("side") or "").startswith("ask")
    lots = [(_f(n), _f(p)) for n, p in _LA_LOT.findall(str(f.get("detail") or ""))]
    px = [_f(p) for p in f.get("prices") or []]
    if sum(n for n, _p in lots) < 0.99 * _f(f.get("resting")) and px:      # the detail names only some
        rest = [(_f(f.get("resting")), sum(px) / len(px))]
    else:
        rest = lots
    usd_ = sum(n * ((100.0 - p) if ask else p) / 100.0 for n, p in rest)
    cap = 0.0                                           # (a cheap book or a stop has its own rule)
    if f.get("rule") == "position_cap":
        cap = _f(f.get("cap_usd")) or caps[1].get(series_of(str(f.get("ticker") or "")), caps[0])
    cls = "overage"
    if len(lots) > len({n for n, _p in lots}):
        cls = "duplicate lot"
    elif cap > 0 and f.get("basis") != "usd" and _f(f.get("resting")) > 0:
        if usd_ * max(1.0, _f(f.get("post")) / _f(f.get("resting"))) <= cap:      # what it holds, at the same price
            cls = "unit mismatch"
    return {"cls": cls, "usd": round(usd_, 2), "cap_usd": cap or None}


def limits_audit_gap_record(d: str, frm: float, to: float, cache: Optional[dict] = None) -> dict:
    """What the run record says about one gap: {"record": False, "missing": [days]} when none of
    the gap's UTC days has a file; else "before", the last run started by the gap's first row
    (its start, pid, free RAM, and its end, secs and exit, or end None: it never finished), and
    the runs started inside the gap, split into "unfinished" and "finished" (a finished one
    there wrote no audit row in the gap: a start-up slower than the slack, or an exit with no
    row). A start inside LIMITS_AUDIT_RUN_SLACK_S of the gap's end is the run that ended it."""
    cache = {} if cache is None else cache

    def days(lo: float, hi: float) -> List[str]:
        a_ = datetime.fromtimestamp(lo, timezone.utc).date()
        b_ = datetime.fromtimestamp(hi, timezone.utc).date()
        return [(a_ + timedelta(days=i)).isoformat() for i in range((b_ - a_).days + 1)]

    gap_days = days(frm, to)
    read = days(frm - LIMITS_AUDIT_RUN_BACK_S, to + LIMITS_AUDIT_RUN_BACK_S)   # ends land after the gap
    rows = {u: _la_runs_day(d, u, cache) for u in read}
    missing = [u for u in gap_days if rows.get(u) is None]
    if len(missing) == len(gap_days):
        return {"record": False, "missing": missing}
    starts: List[dict] = []
    ends: Dict[str, List[float]] = defaultdict(list)
    end_rows: Dict[Tuple[str, float], dict] = {}
    for rs in rows.values():
        for r in rs or []:
            if r["ev"] == "start":
                starts.append(r)
            else:
                ends[r["_pid"]].append(r["_at"])
                end_rows[(r["_pid"], r["_at"])] = r
    starts.sort(key=lambda r: r["_at"])
    by_pid: Dict[str, List[float]] = defaultdict(list)
    for r in starts:
        by_pid[r["_pid"]].append(r["_at"])

    def run(r: dict) -> dict:
        """A start with its end: the first end of its pid at or after it, before that pid's next start."""
        nxt = next((t for t in by_pid[r["_pid"]] if t > r["_at"]), None)
        e_at = min((t for t in ends.get(r["_pid"], []) if t >= r["_at"] - 1 and (nxt is None or t < nxt)),
                   default=None)
        e = end_rows.get((r["_pid"], e_at)) if e_at is not None else None
        secs = None if e is None else _f(e.get("secs"), e_at - r["_at"])     # its own wall time, else the rows'
        return {"at": r["_at"], "pid": r.get("pid"), "avail_mb": _la_int(r.get("avail_mb")),
                "end": e_at, "secs": None if secs is None else round(secs, 1),
                "exit": _la_int(e.get("exit")) if e is not None else None,
                "end_avail_mb": _la_int(e.get("avail_mb")) if e is not None else None}

    prior = [r for r in starts if frm - LIMITS_AUDIT_RUN_BACK_S <= r["_at"] <= frm + LIMITS_AUDIT_RUN_SLACK_S]
    inside = [run(r) for r in starts if frm + LIMITS_AUDIT_RUN_SLACK_S < r["_at"] < to - LIMITS_AUDIT_RUN_SLACK_S]
    return {"record": True, "missing": missing, "before": run(prior[-1]) if prior else None,
            "unfinished": [x for x in inside if x["end"] is None],
            "finished": [x for x in inside if x["end"] is not None]}


def _la_mb(vals: List[Optional[int]]) -> str:
    v = sorted(x for x in vals if x is not None)
    if not v:
        return "free RAM not recorded"
    return f"free RAM at start {v[0]:,} MB" if v[0] == v[-1] else f"free RAM at start {v[0]:,}-{v[-1]:,} MB"


def _la_secs(s) -> str:
    s = _f(s)
    return f"{s:,.0f} s" + (f" ({s / 60.0:.1f} min)" if s >= 120 else "")


def _la_gap_record_text(rec: Optional[dict]) -> str:
    """One gap's run record as one line: the run before it, then what started inside it."""
    if not rec:
        return "run record not read"
    if rec.get("error"):
        return f"run record not read ({rec['error']})"
    if not rec.get("record"):
        return ("no run record (" + ", ".join(f"limits_audit/runs_{u}.jsonl" for u in rec.get("missing") or [])
                + " not on file)")
    b = rec.get("before")
    if b is None:
        parts = ["no run on record before it"]
    else:
        mb = f", {b['avail_mb']:,} MB free" if b.get("avail_mb") is not None else ""
        head = f"the run before it (started {et_str(b['at'], '%H:%M:%S')} ET, pid {b.get('pid')}{mb})"
        if b.get("end") is None:
            parts = [f"{head} never finished"]
        else:
            parts = [f"{head} ran {_la_secs(b.get('secs'))}, exit "
                     + ("n/a" if b.get("exit") is None else str(b["exit"]))]
    un, fin = rec.get("unfinished") or [], rec.get("finished") or []
    if not un and not fin:
        parts.append("the task started no run")
    if un:
        pids = ", ".join(str(x.get("pid")) for x in un[:LIMITS_AUDIT_RUN_LIST]) + (" ..." if len(un) > LIMITS_AUDIT_RUN_LIST else "")
        parts.append(f"{len(un)} run(s) started, never finished (pids {pids}; {_la_mb([x.get('avail_mb') for x in un])})")
    if fin:
        parts.append(f"{len(fin)} run(s) started and finished with no audit row in the gap ("
                     + "; ".join(f"{et_str(x['at'], '%H:%M:%S')} ET, {_la_secs(x.get('secs'))}, exit "
                                 + ("n/a" if x.get("exit") is None else str(x["exit"]))
                                 for x in fin[:LIMITS_AUDIT_RUN_LIST]) + ")")
    if rec.get("missing"):
        parts.append("no run record for " + ", ".join(rec["missing"]))
    return "; ".join(parts)


def sec_limits_audit(day: date, now: Optional[float] = None) -> dict:
    """6b. The independent limits audit (imm_limits_audit.py: outside the bot, read-only, every
    5 min; Jack 2026-12-06): its runs on the ET day, the breaches it saw and confirmed (each
    confirmed one was emailed then), its failed runs and gaps, and whether it is still running
    when the pack is built -- the one failure it cannot report itself."""
    now = time.time() if now is None else float(now)
    d = os.path.join(STATUS_DIR, "limits_audit")
    files = sorted(glob.glob(os.path.join(d, "audit_*.jsonl")))
    state = _load_json(os.path.join(d, "state.json"), None)
    if not files and not isinstance(state, dict):
        return {"live": False}
    since = None                      # its first row ever: the go-live
    for r in (_iter_jsonl(files[0]) if files else ()):
        since = _ts_of(r.get("ts"))
        break
    s, e = et_bounds(day)
    rows = []
    for u in utc_dates(day):
        for r in _iter_jsonl(os.path.join(d, f"audit_{u}.jsonl")):
            ts = _ts_of(r.get("ts"))
            if ts is not None and s <= ts < e:
                rows.append((ts, r))
    rows.sort(key=lambda x: x[0])
    start = max(s, since) if since is not None else s
    end = min(e, now)
    out: dict = {"live": True, "since": since, "from": start, "to": end, "runs": len(rows),
                 "expected": int((end - start) // (LIMITS_AUDIT_EVERY_MIN * 60)) if end > start else 0}
    ok = [(ts, r) for ts, r in rows if r.get("ok")]
    bad = [(ts, r) for ts, r in rows if not r.get("ok")]
    out["ok"], out["failed"] = len(ok), len(bad)
    out["failed_kinds"] = dict(Counter(_la_err_kind(r.get("err")) for _, r in bad).most_common(6))
    # gaps: the window's start to the first run, run to run, the last run to the window's end
    pts = [start] + [ts for ts, _ in rows] + [end] if end > start else []
    steps = [(a_, b_) for a_, b_ in zip(pts, pts[1:]) if b_ > a_]
    out["gaps"] = [{"from": round(a_), "to": round(b_), "min": round((b_ - a_) / 60.0, 1)}
                   for a_, b_ in steps if b_ - a_ > LIMITS_AUDIT_GAP_MIN * 60][:20]
    out["longest_gap_min"] = round(max((b_ - a_ for a_, b_ in steps), default=0.0) / 60.0, 1)
    # each gap's run record (R-261206-03): the run before it, and what started inside it
    runs_cache: dict = {}
    for g in out["gaps"]:
        try:
            g["record"] = limits_audit_gap_record(d, g["from"], g["to"], runs_cache)
        except Exception as e_:  # noqa: BLE001 -- the gap's own line, never the section
            g["record"] = {"error": f"{type(e_).__name__}: {e_}"}
    # breaches: every row that checked (a truncated read checked part of the book: its
    # findings are real); by_rule counts breach-runs (one breach on 10 runs counts 10)
    keys: Dict[str, dict] = {}
    by_rule: Counter = Counter()
    try:
        caps = market_usd_caps(e)
    except Exception:  # noqa: BLE001 -- the $ cap is a column, never the section
        caps = (0.0, {})
    for ts, r in rows:
        for f in r.get("findings") or []:
            k = f.get("key")
            if not k:
                continue
            v = keys.setdefault(k, {"key": k, "first": ts, "runs": 0, "detail": _one_line(f.get("detail"), 160)})
            v["last"], v["runs"] = ts, v["runs"] + 1
            if f.get("resting") is not None:                      # R-261217-13, its last reading
                v.update(breach_class(f, caps), resting=_f(f.get("resting")), prices=f.get("prices") or [],
                         pos=f.get("pos"))
            if "bot_size" in f:      # R-261211-07: the size the bot placed under, the list's write
                v["bot"] = {"cap": f.get("cap"), "bot_size": f.get("bot_size"),
                            "from": f.get("bot_size_from"), "written": f.get("written")}
        for rule, n in (r.get("by_rule") or {}).items():
            by_rule[rule] += int(_f(n))
    out["breach_runs"] = sum(1 for _, r in rows if int(_f(r.get("breaches"))))
    out["breach_keys"] = len(keys)
    out["by_rule"] = dict(by_rule.most_common())
    out["breaches"] = sorted(keys.values(), key=lambda v: (-v["runs"], v["key"]))[:15]
    cls: Dict[str, dict] = {}
    for v in keys.values():
        if v.get("cls"):
            x = cls.setdefault(v["cls"], {"n": 0, "usd": 0.0})
            x["n"], x["usd"] = x["n"] + 1, round(x["usd"] + v["usd"], 2)
    out["classes"] = cls
    # confirmed: once per breach; a failed email un-confirms it, so the next run confirms it
    # again and resends: its email exits are listed in order
    conf: Dict[str, dict] = {}
    for ts, r in rows:
        for k in r.get("new_confirmed") or []:
            c = conf.setdefault(k, {"key": k, "at": ts, "alert_rcs": [],
                                    **{x: (keys.get(k) or {}).get(x) for x in
                                       ("detail", "cls", "usd", "cap_usd", "resting", "prices", "pos", "bot")}})
            if "alert_rc" in r:
                c["alert_rcs"].append(r.get("alert_rc"))
    out["confirmed"] = sorted(conf.values(), key=lambda v: (v["at"], v["key"]))[:20]
    out["confirmed_n"] = len(conf)
    out["blind_alerts"] = [{"at": ts, "rc": r.get("blind_alert_rc"), "err": _one_line(r.get("err"), 160)}
                           for ts, r in rows if "blind_alert_rc" in r][:10]
    last = ok[-1][1] if ok else (rows[-1][1] if rows else {})
    out["warn_count"] = last.get("warn_count")
    out["warn_peak"] = max((int(_f(r.get("warn_count"))) for _, r in ok), default=0)
    out["warns"] = [{"ticker": w.get("ticker"), "side": w.get("side"), "rule": w.get("rule"),
                     "detail": _one_line(w.get("detail"), 120)} for w in (last.get("warns") or [])[:8]]
    out["unwind_full"] = last.get("unwind_full")
    # retention: the audit's own once-a-UTC-day prune (Jack 2026-12-06: "Yes, add the 60-day
    # retention prune"): what is on file, its last run, and what it deleted in the day
    sizes = []
    for f in files:
        try:
            sizes.append(os.path.getsize(f))
        except OSError:
            pass
    days_on_file = sorted(os.path.basename(f)[6:16] for f in files)
    pl = _load_json(os.path.join(d, "prune_last.json"), None)
    out["retention"] = {
        "files": len(files), "mb": round(sum(sizes) / 1e6, 2),
        "oldest_day": days_on_file[0] if days_on_file else None,
        "last": pl if isinstance(pl, dict) else None,
        "pruned_in_day": [{k: x.get(k) for k in ("file", "action", "rows", "bytes", "confirmed_n", "err")}
                          for x in _iter_jsonl(os.path.join(d, "pruned.jsonl"))
                          if s <= (_ts_of(x.get("at")) or 0.0) < e][:20]}
    # now: state.json, which every run rewrites (a crash too, through main()'s net)
    st = state if isinstance(state, dict) else {}
    lr, lo = _ts_of(st.get("last_run")), _ts_of(st.get("last_ok"))
    out["last_run"] = lr
    out["last_run_ago_min"] = None if lr is None else round((now - lr) / 60.0, 1)
    out["last_ok_ago_min"] = None if lo is None else round((now - lo) / 60.0, 1)
    out["fail_streak_now"] = int(_f(st.get("fail_streak")))
    op = st.get("open") if isinstance(st.get("open"), dict) else {}
    # a record in its confirm grace (R-261209-03: 'missed' runs) was not seen on the last run
    op = {k: v for k, v in op.items() if not (isinstance(v, dict) and v.get("missed"))}
    out["open_now"] = len(op)
    out["open_confirmed_now"] = sorted(
        ({"key": k, "detail": _one_line(v.get("detail"), 160), "since": _ts_of(v.get("first_seen")),
          "alerted": v.get("alerted_at") is not None}
         for k, v in op.items() if isinstance(v, dict) and v.get("confirmed_at")), key=lambda v: v["key"])[:15]
    out["now"] = now
    return out


def limits_audit_flags(day: date, la: dict, tasks: dict) -> List[dict]:
    """Section 6b's flags. The audit emails its own confirmed breaches and its own blind
    spells, but it cannot say that it stopped: that is the P1 here. `tasks` is the system
    section's task read; only when it worked is the task's own state (task_state.json, which
    that read just wrote) trusted."""
    if not la or la.get("error") or not la.get("live"):
        return []
    out: List[dict] = []
    why: List[str] = []
    ts_state = (_load_json(os.path.join(REVIEW_DIR, "task_state.json"), {}) or {}) \
        if tasks and not tasks.get("error") else {}
    if ts_state:
        t = ts_state.get(LIMITS_AUDIT_TASK)
        if t is None:
            why.append(f'the task "{LIMITS_AUDIT_TASK}" is missing')
        elif t.get("s") == "Disabled":
            why.append(f'the task "{LIMITS_AUDIT_TASK}" is disabled')
    ago = la.get("last_run_ago_min")
    if ago is None or ago > LIMITS_AUDIT_STALE_MIN:
        why.append("no run is recorded" if ago is None else f"its last run was {ago:.0f} min before this pack")
    elif int(_f(la.get("fail_streak_now"))) >= LIMITS_AUDIT_BLIND_RUNS:
        why.append(f"its last {int(_f(la.get('fail_streak_now')))} runs all failed")
    if why:
        out.append(_flag("ops:limits-audit-stopped", "ops", "P1",
                         "The limits audit is not checking the IMM's limits: " + "; ".join(why),
                         "imm_limits_audit.py (task \"KL imm limits-audit\", every 5 min) is the only check outside "
                         "the bot that its resting orders and positions stay inside the wave list, the cheap-side "
                         "list, the switch files and the hand stops; while it is down nothing alerts on a breach. "
                         "Find why (the task's last result, run-logs\\incentive-mm\\limits-audit-task.log, "
                         "`python imm_limits_audit.py status`) and get it running again.",
                         [f"state.json: last run {et_str(la.get('last_run'))} ET, failures in a row "
                          f"{la.get('fail_streak_now')}"] + [f"Task Scheduler: {w}" for w in why if w.startswith("the task")]))
    conf = la.get("confirmed") or []
    if conf:
        n = int(_f(la.get("confirmed_n"))) or len(conf)
        rules = sorted({str(x["key"]).split("|")[0] for x in conf})
        out.append(_flag(f"incident:limits-breach-{day.isoformat()}", "incident", "P1",
                         f"The limits audit confirmed {n} breach(es) on the day ({', '.join(rules)})",
                         "Each was seen on two runs 2+ minutes apart and emailed then. For each one: did the bot rest "
                         "past a limit (a bot bug: what rested, for how long, what it cost) or did the audit misread "
                         "a rule (fix the audit and its drift snippets in test_imm_limits_audit.py, never the bot to "
                         "suit the audit)?",
                         [f"{x['key']} confirmed {et_str(x['at'])} ET, email exit "
                          f"{'/'.join(str(c) for c in x.get('alert_rcs') or []) or 'none (no --alert)'}: "
                          f"{x.get('detail') or ''}" for x in conf]))
    rt = la.get("retention") or {}
    pl = rt.get("last") or {}
    keep = int(_f(pl.get("keep_days"), LIMITS_AUDIT_KEEP_DAYS)) if pl else LIMITS_AUDIT_KEEP_DAYS
    today = datetime.fromtimestamp(_f(la.get("now"), time.time()), timezone.utc).date()
    rwhy: List[str] = []
    if pl.get("errors"):
        rwhy.append(f"its last prune ({pl.get('day')}) could not delete {len(pl['errors'])} file(s)")
    running = la.get("last_run_ago_min") is not None and la["last_run_ago_min"] <= LIMITS_AUDIT_STALE_MIN
    try:
        late = (today - date.fromisoformat(str(pl.get("day")))).days if pl else None
    except ValueError:
        late = None
    if running and (late is None or late >= LIMITS_AUDIT_PRUNE_LATE_DAYS):
        rwhy.append("it runs but its prune has not" + (f" since {pl.get('day')}" if pl.get("day") else " run at all"))
    try:
        age = (today - date.fromisoformat(str(rt.get("oldest_day")))).days if rt.get("oldest_day") else None
    except ValueError:
        age = None
    if keep > 0 and age is not None and age > keep + 3:
        rwhy.append(f"its oldest day file is {age} days old, past the {keep}-day keep")
    if rwhy:
        out.append(_flag("ops:limits-audit-retention", "ops", "P2",
                         f"The limits audit's {keep}-day prune is not working: " + "; ".join(rwhy),
                         "imm_limits_audit.py deletes its own day files past the keep once a UTC day, after a run, "
                         "recording each in limits_audit/pruned.jsonl first (Jack 2026-12-06). Stopped, its folder "
                         "grows without bound (~0.3 MB a day, up to ~26 MB a day in a breach storm). Find why: "
                         "limits_audit/prune_last.json's errors, run-logs\\incentive-mm\\limits-audit-task.log, "
                         "`python imm_limits_audit.py prune --dry-run`.",
                         [f"prune_last.json: {json.dumps({k: pl.get(k) for k in ('day', 'keep_days', 'deleted', 'errors', 'oldest_kept')}, default=str)[:300]}",
                          f"on file: {rt.get('files')} day files, {rt.get('mb')} MB, oldest {rt.get('oldest_day')}"]))
    gaps = la.get("gaps") or []
    if gaps:
        tot = sum(_f(g.get("min")) for g in gaps)
        out.append(_flag(f"ops:limits-audit-gaps-{day.isoformat()}", "ops", "P2",
                         f"The limits audit did not run for {tot:.0f} min of the day ({len(gaps)} gap(s) over "
                         f"{LIMITS_AUDIT_GAP_MIN:.0f} min; the longest {la.get('longest_gap_min')} min)",
                         "No run means no check. Say why each gap happened (the box asleep or rebooting, a run held "
                         "past its slot, a crash that wrote nothing) and whether it can happen again; each gap's "
                         "run record (limits_audit/runs_<UTC day>.jsonl) says what started and how it ended.",
                         [f"{et_str(g['from'])} -> {et_str(g['to'])} ET ({g['min']} min)"
                          + (f": {_la_gap_record_text(g['record'])}" if "record" in g else "") for g in gaps]))
    if int(_f(la.get("failed"))) >= LIMITS_AUDIT_FAILED_P2 or la.get("blind_alerts"):
        nb = len(la.get("blind_alerts") or [])
        out.append(_flag(f"ops:limits-audit-failed-runs-{day.isoformat()}", "ops", "P2",
                         f"The limits audit failed {la.get('failed')} of its {la.get('runs')} runs on the day"
                         + (f" and sent {nb} blind alert(s)" if nb else ""),
                         "A failed run checks nothing. Say what failed (a Kalshi read, the 150 s deadline, a "
                         "truncated read, the check itself, a crash) and fix the cause if it is ours.",
                         [f"{k} x{n}" for k, n in (la.get("failed_kinds") or {}).items()]))
    return out


# ---------------------------------------------------------------------------
# 6e. The risk daemon (risk_daemon.py; task "KL risk-daemon", every 5 min). North star R2
# (Jack 2026-12-09: "build it"; then the key, "approve" for the task; then "Yes" to this
# readout). WARNINGS ONLY (Jack 2026-12-11: "risk daemon shouldnt cancel everything
# automatically. just warnings"): a limit at its WARN line is a WARN email, a confirmed TRIP a
# TRIP email; it never cancels or halts, so no trip holds anything. Its emails go out from
# 2026-12-11 (Jack: "Yes, build now"; mode "warn" on its lines); before that, in shadow, it only
# logged them. Every read is a line in run-logs/risk/shadow_<ET day>.jsonl, with "email": what
# it sent, failed or had off. The review keeps that record, raises each TRIP for a verdict (a
# real risk the bot let through, or a daemon misread), and raises what the daemon cannot report
# itself: that it stopped, read blind, or could not send.
# ---------------------------------------------------------------------------

RISK_DAEMON_TASK = "KL risk-daemon"
RISK_DAEMON_EVERY_MIN = 5.0
RISK_DAEMON_STALE_MIN = 15.0      # no read for this long when the pack is built: stopped (P1)
RISK_DAEMON_GAP_MIN = 15.0        # a gap this long inside the day: that long unguarded (P2)
RISK_DAEMON_BLIND_READS = 3       # reads on the day with a failed read or a blind / keyless limit (P2)
RISK_DAEMON_EMAIL_FAILS = 1       # failed email sends on the day (P2: a warning that did not arrive)
_RD_ORDER = ("1_account_drop", "2_resting_ratio", "3_fill_burst_5m", "4_dead_bot", "5_name_bids",
             "6_event_resting", "7_group_stress", "8_venue")
_RD_NAMES = {"1_account_drop": "1. Account drop since the 5am-CT roll", "2_resting_ratio": "2. Resting / account",
             "3_fill_burst_5m": "3. Maker fills in 5 min", "4_dead_bot": "4. Dead bot (heartbeat age)",
             "5_name_bids": "5. YES bids per name", "6_event_resting": "6. Resting per event",
             "7_group_stress": "7. Group stress", "8_venue": "8. Venue"}


def _rd_dir() -> str:
    return os.path.join(RUN_LOGS, "risk")


def _rd_fmt(name: str, v) -> str:
    """A limit's value as Jack reads it: limit 1 is the DROP (negative = the account is up)."""
    if v is None:
        return "n/a"
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return str(v)
    if name.startswith("1_"):
        return f"down ${v:,.0f}" if v > 0 else f"up ${-v:,.0f}"
    if name.startswith("2_"):
        return f"{v:.1f}x"
    if name.startswith("4_"):
        return f"{v:.0f} s"
    return f"${v:,.0f}"


def _rd_warn_what(s: str) -> str:
    """"WARN email (first today): KXA, KXB" or "WARN email (rain:2026-12)" -> its keys."""
    m = re.match(r"^WARN email (?:\(first today\): )?\(?(.*?)\)?$", str(s or ""))
    return m.group(1) if m else str(s or "")

_RD_LADDER_VIEW = "the raised-cap ladder series"


def _rd_views(name: str, m: dict) -> List[tuple]:
    """One limit's reads judged against its own lines: [(view, warn, trip, value, key, usd)].
    Limit 6: the general line on every other event (top_general) and a view per key with its own
    lines (by_key: KXFRENCHPRES-27), and one for the raised-cap ladder series' worst event
    (by_series / top_by_series, from 2026-12-20). Limit 7: x_cap against warn_x_cap / trip_x_cap. A line
    without those fields (an older line) is read as value against warn / trip."""
    if name.startswith("6_") and ("top_general" in m or m.get("by_key")):
        tg = m.get("top_general") or []
        g = tg[0] if tg and isinstance(tg[0], (list, tuple)) and len(tg[0]) > 1 else None
        out = [(name, m.get("warn"), m.get("trip"), _f(g[1]) if g else 0.0, g[0] if g else None, None)]
        tb = {str(k): _f(v) for k, v in (x for x in (m.get("top_by_key") or [])
                                          if isinstance(x, (list, tuple)) and len(x) > 1)}
        for k, lines in (m.get("by_key") or {}).items():
            if isinstance(lines, (list, tuple)) and len(lines) > 1:
                out.append((f"{name}:{k}", _f(lines[0]), _f(lines[1]), tb.get(str(k), 0.0), k, None))
        # the raised-cap ladder series' own line (risk_daemon by_series, 4663802): their worst event
        bs = m.get("by_series") if isinstance(m.get("by_series"), dict) else {}
        lines = next((x for x in (bs.get("lines") or []) if isinstance(x, (list, tuple)) and len(x) > 1), None)
        if lines:
            ts_ = next((x for x in (m.get("top_by_series") or [])
                        if isinstance(x, (list, tuple)) and len(x) > 1), None)
            out.append((f"{name}:{_RD_LADDER_VIEW}", _f(lines[0]), _f(lines[1]),
                        _f(ts_[1]) if ts_ else 0.0, ts_[0] if ts_ else None, None))
        return out
    if name.startswith("7_") and "x_cap" in m:
        return [(name, m.get("warn_x_cap"), m.get("trip_x_cap"), m.get("x_cap"), m.get("key"), m.get("value"))]
    return [(name, m.get("warn"), m.get("trip"), m.get("value"), m.get("key"), None)]


def sec_risk_daemon(day: date, now: Optional[float] = None) -> dict:
    """6e. The risk daemon's day: its reads, each limit's worst read against its lines, the WARN
    and TRIP emails it sent (from 12/11; in shadow, would have sent), what its sends did, and
    whether it is still reading on its own key when the pack is built."""
    now = time.time() if now is None else float(now)
    d = _rd_dir()
    files = sorted(glob.glob(os.path.join(d, "shadow_*.jsonl")))
    if not files:
        return {"live": False}
    # the shadow week's start: its first read on its own key (a keyless dry run before the key
    # arrived is not the record); with no keyed read yet, its first read
    since = first = None
    for f_ in files:
        for r in _iter_jsonl(f_):
            first = first if first is not None else (_f(r.get("t")) or None)
            if r.get("key") == "ok":
                since = _f(r.get("t")) or None
                break
        if since is not None:
            break
    since = since if since is not None else first
    s, e = et_bounds(day)
    start = max(s, since) if since is not None else s
    rows = [r for r in _iter_jsonl(os.path.join(d, f"shadow_{day.isoformat()}.jsonl"))
            if start <= _f(r.get("t")) < e]
    rows.sort(key=lambda r: _f(r.get("t")))
    end = min(e, now)
    out: dict = {"live": True, "since": since, "from": start, "to": end, "reads": len(rows),
                 "expected": int(math.ceil((end - start) / (RISK_DAEMON_EVERY_MIN * 60))) if end > start else 0,
                 "mode": sorted({str(r.get("mode")) for r in rows})}
    errs = [r for r in rows if r.get("error")]
    out["failed"] = len(errs)
    out["failed_kinds"] = dict(Counter(str(r.get("error")).split(":")[0] for r in errs).most_common(5))
    out["key_reads"] = dict(Counter(str(r.get("key")) for r in rows))
    pts = [start] + [_f(r.get("t")) for r in rows] + [end] if end > start else []
    steps = [(a_, b_) for a_, b_ in zip(pts, pts[1:]) if b_ > a_]
    out["gaps"] = [{"from": round(a_), "to": round(b_), "min": round((b_ - a_) / 60.0, 1)}
                   for a_, b_ in steps if b_ - a_ > RISK_DAEMON_GAP_MIN * 60][:20]
    out["longest_gap_min"] = round(max((b_ - a_ for a_, b_ in steps), default=0.0) / 60.0, 1)
    # each limit: its states over the day, and its worst read against ITS OWN lines. Limit 6 has
    # a line per key (KXFRENCHPRES-27's own) beside the general one: a row each. Limit 7's lines
    # are multiples of each group's cap: judged on x_cap, with the $ loss beside it.
    lim: Dict[str, dict] = {}
    blind_reads = 0
    for r in rows:
        t = _f(r.get("t"))
        if any(str((m or {}).get("state")) in ("blind", "no_key") for m in (r.get("limits") or {}).values()):
            blind_reads += 1
        for name, m in (r.get("limits") or {}).items():
            m = m or {}
            for view, warn, trip, v, key, usd in _rd_views(name, m):
                x = lim.setdefault(view, {"name": view, "limit": name, "warn": warn, "trip": trip,
                                          "states": Counter(), "max": None, "max_key": None, "max_at": None,
                                          "max_usd": None, "warn_keys": set()})
                if view == name:
                    st = str(m.get("state"))
                    x["states"][st] += 1
                    if st in ("warn", "trip_pending", "trip"):
                        over = [o[0] for o in (m.get("over") or []) if isinstance(o, (list, tuple)) and o]
                        x["warn_keys"].update(over or ([m["key"]] if m.get("key") else []))
                if isinstance(v, (int, float)) and not isinstance(v, bool) and (x["max"] is None or v > x["max"]):
                    x["max"], x["max_key"], x["max_at"], x["max_usd"] = float(v), key, t, usd
    order = {n: i for i, n in enumerate(_RD_ORDER)}
    out["limits"] = [{**{k: x[k] for k in ("name", "limit", "warn", "trip", "max_key", "max_at", "max_usd")},
                      "max": None if x["max"] is None else round(x["max"], 4), "states": dict(x["states"]),
                      "over_keys": sorted(str(k) for k in x["warn_keys"])[:8],
                      "of_trip": (round(x["max"] / x["trip"], 3) if x["max"] is not None and x.get("trip")
                                  and isinstance(x["trip"], (int, float)) else None)}
                     for x in sorted(lim.values(), key=lambda x: (order.get(x["limit"], 99), x["name"] != x["limit"],
                                                                  x["name"]))]
    out["blind_reads"] = blind_reads
    # the emails it would have sent: TRIP (each a verdict), WARN (listed), alerts
    acts: Dict[str, dict] = {}
    warn_mails: List[dict] = []
    other: List[dict] = []
    for r in rows:
        t = _f(r.get("t"))
        for w in r.get("would") or []:
            w = str(w)
            if w.startswith("RISK DAEMON BLIND"):
                other.append({"at": t, "what": w})
                continue
            name, _, txt = w.partition(": ")
            if txt.startswith("WARN email"):
                warn_mails.append({"at": t, "limit": name, "what": txt})
            elif txt.startswith(("HELD since", "auto-released")):
                continue                                   # the 12/09-12/11 hold build's lines: none was ever logged
            elif txt.startswith("alert"):
                other.append({"at": t, "what": w})
            else:
                a_ = acts.setdefault(w, {"limit": name, "what": txt, "first": t, "last": t, "reads": 0})
                a_["last"], a_["reads"] = t, a_["reads"] + 1
    out["actions"] = sorted(acts.values(), key=lambda v: (v["first"], v["what"]))[:15]
    out["actions_n"] = len(acts)
    out["warn_emails"] = warn_mails[:15]
    out["other"] = other[:10]
    # the emails (mode "warn", from 12/11): sent, failed, off
    live = [r for r in rows if r.get("mode") == "warn"]
    out["live_from"] = _f(live[0].get("t")) if live else None
    em = {"sent": 0, "sent_items": 0, "failed": 0, "off": 0, "why": Counter(), "off_why": Counter(),
          "subjects": []}
    for r in rows:
        e_ = r.get("email")
        if not isinstance(e_, dict):
            continue
        if e_.get("off"):
            em["off"] += 1
            em["off_why"][str(e_["off"])] += 1
        elif e_.get("sent") is True:
            em["sent"] += 1
            em["sent_items"] += int(_f(e_.get("items")))
            if len(em["subjects"]) < 10:
                em["subjects"].append({"at": _f(r.get("t")), "subject": str(e_.get("subject") or "")[:160]})
        elif e_.get("sent") is False:
            em["failed"] += 1
            em["why"][str(e_.get("why") or "?")[:80]] += 1
    out["emails"] = {**{k: em[k] for k in ("sent", "sent_items", "failed", "off", "subjects")},
                     "why": dict(em["why"].most_common(3)), "off_why": dict(em["off_why"])}
    out["rss_max_mb"] = max((_f(r.get("rss_mb")) for r in rows), default=None) if rows else None
    out["read_s_max"] = max((_f(r.get("read_s")) for r in rows), default=None) if rows else None
    # now: the newest read on file (the shadow file of the ET day it ran in)
    last = None
    for r in _iter_jsonl(files[-1]):
        last = r
    lt = _f((last or {}).get("t")) or None
    out["last_read"] = lt
    out["last_read_ago_min"] = None if lt is None else round((now - lt) / 60.0, 1)
    out["key_now"] = (last or {}).get("key")
    out["blind_now"] = sorted(n for n, m in ((last or {}).get("limits") or {}).items()
                              if str((m or {}).get("state")) in ("blind", "no_key"))
    out["error_now"] = (last or {}).get("error")
    out["now"] = now
    return out


def risk_daemon_flags(day: date, rd: dict, tasks: dict) -> List[dict]:
    """Section 6e's flags: it stopped (P1), it would have sent a TRIP email (P1: a verdict per trip),
    it read blind (P2). Its warns are only listed: a warn line sits over the bot's own, by design."""
    if not rd or rd.get("error") or not rd.get("live"):
        return []
    out: List[dict] = []
    why: List[str] = []
    ts_state = (_load_json(os.path.join(REVIEW_DIR, "task_state.json"), {}) or {}) \
        if tasks and not tasks.get("error") else {}
    if ts_state:
        t = ts_state.get(RISK_DAEMON_TASK)
        if t is None:
            why.append(f'the task "{RISK_DAEMON_TASK}" is missing')
        elif t.get("s") == "Disabled":
            why.append(f'the task "{RISK_DAEMON_TASK}" is disabled')
    ago = rd.get("last_read_ago_min")
    if ago is None or ago > RISK_DAEMON_STALE_MIN:
        why.append("no read is recorded" if ago is None else f"its last read was {ago:.0f} min before this pack")
    if why:
        out.append(_flag("ops:risk-daemon-stopped", "ops", "P1",
                         "The risk daemon is not reading: " + "; ".join(why),
                         "risk_daemon.py (task \"KL risk-daemon\", every 5 min) is the guard outside the bot (it "
                         "warns only, by email); a stopped daemon sends no warning. Find why (Task Scheduler's last result; a crash leaves no line, so run "
                         "`python risk_daemon.py --once` by hand) and get it reading again "
                         "(`register_risk_daemon.ps1` re-registers it).",
                         [f"last read {et_str(rd.get('last_read'))} ET, key {rd.get('key_now')}"]))
    acts = rd.get("actions") or []
    if acts:
        lims = sorted({str(x.get("limit")) for x in acts})
        n_ = rd.get("actions_n") or len(acts)
        if rd.get("live_from") is not None:
            title = f"The risk daemon sent {n_} TRIP warning email(s) on the day ({', '.join(lims)})"
            lead = "It never cancels or halts: warnings only (Jack 12/11). For each TRIP decide:"
        else:
            title = f"In shadow, the risk daemon would have sent {n_} TRIP warning(s) on the day ({', '.join(lims)})"
            lead = "Nothing was sent (shadow), and it never cancels or halts: warnings only (Jack 12/11). For " \
                   "each TRIP decide:"
        out.append(_flag(f"incident:risk-daemon-would-act-{day.isoformat()}", "incident", "P1", title,
                         lead + " a real risk the bot's own controls let through (what, how big, what the "
                         "bot did about it), or a daemon misread (fix risk_daemon.py and test_risk_daemon.py, never "
                         "the bot to suit it). A misread TRIP would be a false alarm in Jack's inbox.",
                         [f"{x['limit']}: {x['what']} (first {et_str(x['first'])} ET, {x['reads']} read(s))"
                          for x in acts]))
    bwhy: List[str] = []
    kr = rd.get("key_reads") or {}
    nokey = sum(n for k, n in kr.items() if k != "ok")
    if nokey:
        bwhy.append(f"{nokey} read(s) without its own key ({', '.join(f'{k} x{n}' for k, n in kr.items() if k != 'ok')})")
    if int(_f(rd.get("failed"))) >= RISK_DAEMON_BLIND_READS:
        bwhy.append(f"{rd.get('failed')} failed read(s)")
    if int(_f(rd.get("blind_reads"))) >= RISK_DAEMON_BLIND_READS and not nokey:
        bwhy.append(f"{rd.get('blind_reads')} read(s) with a blind limit")
    gaps = rd.get("gaps") or []
    if gaps:
        bwhy.append(f"{sum(_f(g.get('min')) for g in gaps):.0f} min in {len(gaps)} gap(s) over "
                    f"{RISK_DAEMON_GAP_MIN:.0f} min")
    em = rd.get("emails") or {}
    if int(_f(em.get("failed"))) >= RISK_DAEMON_EMAIL_FAILS:
        out.append(_flag(f"ops:risk-daemon-email-failed-{day.isoformat()}", "ops", "P2",
                         f"The risk daemon could not send its warning email on {em.get('failed')} read(s)",
                         "A failed send keeps its items and retries them with the next read for 6 h, so a warning "
                         "may have come late or not at all. Its sender is send_alert_email.py on ALERT_EMAIL_FROM / "
                         "ALERT_EMAIL_PASSWORD (user env vars). Say why and fix the cause if ours.",
                         [f"{k} x{n}" for k, n in (em.get("why") or {}).items()]))
    if bwhy:
        out.append(_flag(f"ops:risk-daemon-blind-{day.isoformat()}", "ops", "P2",
                         "The risk daemon read blind or not at all for part of the day: " + "; ".join(bwhy),
                         "A blind limit never trips, so the shadow record has a hole there. Without its key, limits "
                         "1, 2 and 8 read nothing: the key file is C:\\Users\\jackd\\Downloads\\daemon_kalshi.txt "
                         "(RISK_DAEMON_A_KALSHI_* user env vars). Say why each happened and fix the cause if ours.",
                         [f"failed: {k} x{n}" for k, n in (rd.get("failed_kinds") or {}).items()]
                         + [f"gap {et_str(g['from'])} -> {et_str(g['to'])} ET ({g['min']} min)" for g in gaps]))
    return out


# ---------------------------------------------------------------------------
# 6f. The payout-floor watch (payout_floor_watch.py; task "KL payout-floor watch", daily).
# Kalshi told Jack its liquidity payout minimum goes from $1.00 a market-period to $0.01,
# date unknown (Jack 2026-12-10: "keep an eye on it and make sure my systems and strategy
# adjust correspondingly"). The watch emails once on a sign of it; this section keeps it in
# front of the review every day until the switch plan (MOAT_DIR/payout_floor_switch.md) has run
# and the watch is retired, and raises what the watch cannot report itself: that it stopped,
# or reads blind.
# ---------------------------------------------------------------------------
PAYOUT_FLOOR_TASK = "KL payout-floor watch"
PAYOUT_FLOOR_STALE_H = 50.0       # it runs daily: no run for this long when the pack is built = stopped
PAYOUT_FLOOR_PLAN = "run-logs/incentive-mm/daily_review/moat/payout_floor_switch.md"


def sec_payout_floor(day: date, now: Optional[float] = None) -> dict:
    """The watch's status file (payout_floor_status.json in the IMM run-logs) and its age."""
    path = os.path.join(STATUS_DIR, "payout_floor_status.json")
    st = _load_json(path, None)
    if not isinstance(st, dict):
        return {"live": False}
    now = time.time() if now is None else now
    try:
        upd = datetime.strptime(str(st.get("updated")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age_h: Optional[float] = round((now - upd.timestamp()) / 3600, 1)
    except ValueError:
        age_h = None
    return {"live": True, "status": st.get("status"), "since": st.get("since"), "updated": st.get("updated"),
            "age_h": age_h, "ledger_through": st.get("ledger_through"), "ledger_stale": st.get("ledger_stale"),
            "findings": list(st.get("findings") or [])[:8], "blind_checks": list(st.get("blind_checks") or []),
            "last_errors": dict(st.get("last_errors") or {}), "plan": st.get("plan") or PAYOUT_FLOOR_PLAN}


def payout_floor_flags(day: date, pf: dict, tasks: dict) -> List[dict]:
    """Section 6f's flags: the minimum moved, or Kalshi has started to show it (P1, every day
    until the switch plan has run and the watch is retired); the watch stopped or reads blind
    (P2). A retired watch raises nothing, and so does one that has never written its status (as
    6e: a task that fails every run is section 6's failing task)."""
    if not pf or pf.get("error") or not pf.get("live") or pf.get("status") == "retired":
        return []
    out: List[dict] = []
    plan = pf.get("plan") or PAYOUT_FLOOR_PLAN
    if pf.get("status") in ("signal", "confirmed"):
        conf = pf["status"] == "confirmed"
        out.append(_flag(
            f"strategy:payout-floor-{pf['status']}", "strategy", "P1",
            ("Kalshi now pays liquidity credits under $1.00: run the payout-floor switch plan" if conf else
             "Kalshi has started to show the $0.01 payout minimum: set the switch's date"),
            (f"Every rule built on the $1.00 cliff still holds it, so the bot screens out and evicts markets "
             f"that now pay, and the floor boosts size up for a cliff that is gone. {plan} lists each one, "
             "what it becomes, and the decisions that are Jack's (the entry bar, the boosts, the wave "
             "targets): put those in the decision cards, with the plan's study on the latest data. "
             if conf else
             f"Read the finding (the changelog entry, the spec field, the program key) for the date and the "
             f"rule's wording: does it apply by period end, from which period? Then set the switch in {plan} "
             "and bring Jack its decisions before the date. ")
            + "When the plan has run: `python payout_floor_watch.py --retire` (the task stays: it goes on "
              "reading the rewards program's CFTC filings).",
            [f"{f.get('check')}: {f.get('title')} (first {f.get('first_seen')})" for f in pf.get("findings") or []]))
    why: List[str] = []
    ts_state = (_load_json(os.path.join(REVIEW_DIR, "task_state.json"), {}) or {}) \
        if tasks and not tasks.get("error") else {}
    if ts_state:
        t = ts_state.get(PAYOUT_FLOOR_TASK)
        if t is None:
            why.append(f'the task "{PAYOUT_FLOOR_TASK}" is missing')
        elif t.get("s") == "Disabled":
            why.append(f'the task "{PAYOUT_FLOOR_TASK}" is disabled')
    if pf.get("age_h") is None or pf["age_h"] > PAYOUT_FLOOR_STALE_H:
        why.append("its last run is unknown" if pf.get("age_h") is None
                   else f"its last run was {pf['age_h']:.0f} h before this pack")
    if pf.get("blind_checks"):
        why.append("blind check(s): " + ", ".join(pf["blind_checks"]))
    if why:
        out.append(_flag("ops:payout-floor-watch", "ops", "P2",
                         "The payout-floor watch is not watching: " + "; ".join(why),
                         "It is the only thing that notices Kalshi's payout minimum moving from $1.00 to $0.01. "
                         "Find why (the task's log is run-logs\\incentive-mm\\payout-floor-task.log; run "
                         "`python payout_floor_watch.py --dry` by hand) and get it running again "
                         "(`register_payout_floor_watch.ps1` re-registers it).",
                         [f"{k}: {v}" for k, v in (pf.get("last_errors") or {}).items()]))
    return out


# ---------------------------------------------------------------------------
# 6c. The day's email (Jack 2026-12-06: "daily review should also comb through
# emails of the day and flag any that still need actioning"). Read-only: the
# headers, Gmail labels and flags of the mail dated in the ET day and after it, up
# to the pack, in the account the box's alerts go to (ALERT_EMAIL_FROM: Jack's own
# inbox, since the box mails itself). It never fetches a body, never marks a
# message read (a read-only select and BODY.PEEK) and never sends. The address is
# never written: the account's own mail is "self", a text gateway is "phone", any
# other sender is a display name and a domain; newsletters and promotions are
# counts only. The box's alerts are judged by the state behind them where one is
# kept (a login, a shard's cash, the release calendar), else by whether they keep
# firing; mail from outside by its kind, and by whether it is still in the inbox
# unanswered (archiving is how Jack clears mail).
# PERSONAL MAIL IS LEFT OUT (Jack 2026-12-13, of the review's "Two emails: an AXS
# email verification and one personal email from Saturday are still unanswered.":
# "remove anything in the review about personal emails").
# Mail from outside counts only where it is the system's own: GitHub (the repo's
# workflows and alerts), Kalshi (the trading account), cron-job.org (the outside
# monitor that dispatches the KXHIGH logger) and texts from Jack's phone (the sms
# inbox). Everything else from outside -- a person, a sign-in or a verify
# code, a receipt or a bill, an invitation, a newsletter -- is "personal": never
# counted, listed or flagged. The box's own alerts are unchanged.
# ---------------------------------------------------------------------------
EMAIL_HOST, EMAIL_PORT, EMAIL_TIMEOUT_S = "imap.gmail.com", 993, 30
EMAIL_DEADLINE_S = 180                   # the whole read; past it the section fails and collect goes on
EMAIL_FOLDER = '"[Gmail]/All Mail"'      # every label but Spam and Trash
EMAIL_MAX_MSGS = 3000                    # read at most this many (12/05: 91 in the day)
EMAIL_CHUNK = 100                        # UIDs per FETCH
EMAIL_HDRS = "FROM TO CC SUBJECT LIST-ID LIST-UNSUBSCRIBE PRECEDENCE AUTO-SUBMITTED X-GITHUB-REASON"
EMAIL_QUIET_MULT = 1.5       # a repeating alert unseen for 1.5x its usual gap (and 2h+) has gone quiet
EMAIL_QUIET_MIN_H = 2.0
EMAIL_GH_REPEAT = 2          # a workflow that failed this often in the day, or again after it, is flagged
EMAIL_FLAGS_MAX = 12         # this section's flags in section 0; any more are listed in 6c
EMAIL_SHOW = 25              # rows per table
EMAIL_CATS = ("promotions", "social", "updates", "forums")
EMAIL_PHONE_DOMAINS = ("tmomail.net", "vtext.com", "vzwpix.com", "txt.att.net", "mms.att.net",
                       "messaging.sprintpcs.com", "msg.fi.google.com")
# The box's own alerts, by subject. who: "you" = only Jack can act (a login, money, a token);
# "fix" = something broken; "decide" = a call waiting on him; "fyi" = a report; "review" =
# this review's own email (its decisions live in the ledger). sev None = listed, never flagged.
# probe = the state behind the alert, read when the pack is built. fp = a fingerprint the
# ledger already files the issue under, so the flag lands on that finding.
EMAIL_BOX_KINDS = (
    {"kind": "remote-control-login", "rx": r"^remote-control DOWN\b", "who": "you", "sev": "P1",
     "do": "run `claude auth login` on the box: only you can", "probe": "remote_control",
     "fp": "ops-remote-control-claude-login-dead"},          # R-261127-01
    {"kind": "shard-cash",
     "rx": r"^Kalshi (?:shard (\d+)|an unknown shard)\b.*\b(?:out of cash|low on cash|refused for cash)",
     "who": "you", "sev": "P2", "probe": "shard_cash", "per_sub": "unknown",
     "do": "fund the shard (the alert carries the transfer command) or lower its floor: only you move money"},
    # the bot's own health alert (imm_health_alert.py): "IMM DOWN: <why>" when it goes down and
    # "IMM recovered" when it is back, the mirror's with "[mirror <x>] " in front (R-261207-05: the
    # mirror's first start read "no rule here knows this alert yet" on 12/07, the primary's
    # "IMM DOWN: task Ready" on 12/06). One group an instance, DOWN and recovered together; its
    # state is the alert's own (imm_health_alert_state.json in that instance's status dir), so
    # an outage the recovered mail closed reads cleared and one still down reads open.
    {"kind": "imm-health", "rx": r"^(?:\[mirror ([a-z])\] )?IMM (?:DOWN\b|recovered\b)", "who": "fix",
     "sev": "P2", "probe": "imm_health", "per_sub": "a",
     "do": "the bot is down: check its task and log (the watchdog restarts a launcher left Ready within "
           "~15 min)"},
    {"kind": "research-login", "rx": r"^IMM-WATCH (?:research DOWN|renew the research token)", "who": "you",
     "sev": "P2", "do": "renew the research login (`claude setup-token`): only you can"},
    {"kind": "release-calendar", "rx": r"^IMM-WATCH release calendar: \d+ report", "who": "fix", "sev": "P2",
     "do": "give the report its next release date, or stop the alert repeating", "probe": "release_cal",
     "fp": "ops-release-calendar-feeds-without-dates"},     # R-261124-18
    {"kind": "watch-pass-failed", "rx": r"^IMM-WATCH .*\bpass FAILED\b", "who": "fix", "sev": "P2",
     "do": "fix the family watch pass (run-logs\\incentive-mm\\family-watch.log)"},
    {"kind": "overrides-action", "rx": r"^IMM overrides ACTION\b", "who": "decide", "sev": "P2",
     "do": "act on its lines (each run's are in overrides_last_runs.json)", "probe": "overrides"},
    {"kind": "reward-ledger-stale", "rx": r"^IMM reward ledger \d+d stale\b", "who": "fix", "sev": "P2",
     "do": "find why the reward-credit ledger stopped updating"},
    {"kind": "wave-your-call", "rx": r"^market-wave(?: \w+)?: .*\bYOUR CALL\b", "who": "decide", "sev": "P2",
     "do": "a wave is held for your call: say \"run <SERIES>\" in a session, or leave it"},
    # the wave alert's pick-off pass (wave_alert.py, "market-wave pick-off: PICK-OFF: N wave mkt
    # ..."): a record of the fills that went against us on wave markets and the markets the bot
    # stood down by itself. It read "no rule here knows this alert yet" on every firing since
    # 12/10 only because "stood down" holds the word DOWN (R-261210-06). Its subject never asks
    # for a call: turning a market off stays Jack's word, said in the mail's body.
    {"kind": "wave-pick-off", "rx": r"^market-wave pick-off: ", "who": "fyi", "sev": None,
     "do": "the wave alert's record of pick-offs and the markets it stood down: the bot acted by itself"},
    # the 24/7 wave check could not run (wave_alert.py, "market-wave: WAVE check ERROR: <why>").
    # Inside Kalshi's Thursday 03:00-05:00 ET closure it is the closure (R-261223-05).
    {"kind": "wave-check-error", "rx": r"^market-wave: WAVE check ERROR\b", "who": "fix", "sev": "P3",
     "do": "the wave check could not run: read why in its subject (a Kalshi 503 inside the Thursday "
           "03:00-05:00 ET closure clears by itself)"},
    {"kind": "family-watch-call",
     "rx": r"^IMM watch: .*\|.*(?:(?<!DON'T )\bQUOTE(?: WITH CARE)? \d|FIX, THEN QUOTE \d|YOUR CALL \d)",
     "who": "decide", "sev": "P3", "do": "the family watch called QUOTE / FIX / YOUR CALL: enrol, fix or decline"},
    {"kind": "model-coverage", "rx": r"^IMM-WATCH model coverage:", "who": "fyi", "sev": None,
     "do": "new markets with no fair sit dark (section 4 prices the miss)"},
    {"kind": "review", "rx": r"^IMM review\b", "who": "review", "sev": None,
     "do": "this review: its decisions are in the ledger"},
    # the bot's alert subjects say what happened after "IMM <category> alert" since 2026-12-09
    # ("IMM shutdown alert: restart, 4,555 resting orders handed to the relaunch"), so these
    # match its first words: one group a kind, as when the subject was the bare kind
    {"kind": "bot-shutdown", "rx": r"^IMM shutdown alert\b", "who": "fyi", "sev": None,
     "do": "a bot stop: every deploy restarts it (section 6 counts the starts)"},
    {"kind": "bot-alert", "rx": r"^IMM(?:-[A-Z]+)? ([a-z_]+) alert\b", "who": "fyi", "sev": None,
     "per_sub": "?", "do": "one of the bot's own alerts: its subject says what happened"},
)
_EMAIL_ACT_RX = re.compile(r"\b(?:FAILED|DOWN|ERROR|stale|ACTION|needs? (?:you|your)|renew|expired|refused|"
                           r"out of cash|YOUR CALL)\b", re.I)
_EMAIL_NOREPLY_RX = re.compile(r"^(?:no-?reply|do-?not-?reply|donotreply|notifications?|notify|alerts?|"
                               r"mailer(?:-daemon)?|bounces?|news(?:letter)?|info|updates?|support|service|"
                               r"accounts?|security|calendar-notification|receipts?|billing|marketing|hello|team)\b",
                               re.I)
_EMAIL_GH_FAIL_RX = re.compile(r"^\[(?P<repo>[^\]]+)\] Run (?P<what>failed|cancelled|timed out): (?P<wf>.+?) - "
                               r"(?P<branch>\S+) \((?P<sha>[0-9a-f]{7,40})\)", re.I)
_EMAIL_SEC_BAD_RX = re.compile(r"\b(?:suspicious|unusual|unrecogni[sz]ed|blocked|locked|suspended|compromised|"
                               r"unauthori[sz]ed|failed (?:sign|log)|was this you|someone (?:has|tried))\b", re.I)
_EMAIL_SEC_RX = re.compile(r"\b(?:sign(?:ed)?[- ]?in|log(?:ged)?[- ]?in(?:to)?|login|new device|password|passcode|"
                           r"verification code|security (?:alert|code|notice)|2-step|two-factor|"
                           r"successfully accessed)\b", re.I)
_EMAIL_MONEY_RX = re.compile(r"\b(?:payment|invoice|bill|billing|statement|receipt|renew(?:al|s)?|subscriptions?|"
                             r"subscribe|price (?:increase|change)|refund|charged?|deposit|withdrawal|tax|1099|w-?9)\b",
                             re.I)
_EMAIL_MONEY_HARD_RX = re.compile(r"\b(?:failed|declined|past due|overdue|unpaid|insufficient|returned|"
                                  r"suspended|on hold)\b", re.I)
_EMAIL_MONEY_SOFT_RX = re.compile(r"\b(?:expir\w*|price (?:increase|change)|cancel\w*|action (?:required|needed))\b",
                                  re.I)
_EMAIL_ACTION_RX = re.compile(r"\b(?:action (?:required|needed)|please (?:confirm|review|sign|complete|update|"
                              r"verify|respond|reply)|confirm your|verify your|reply (?:needed|requested)|deadline|"
                              r"due (?:today|tomorrow|by|on)|overdue|final notice|expir(?:es|ing|ed)|"
                              r"will be (?:closed|suspended|deleted|cancel\w*)|tax document)\b", re.I)
_IMAP_UID_RX = re.compile(rb"\bUID (\d+)")
_IMAP_THR_RX = re.compile(rb"\bX-GM-THRID (\d+)")
_IMAP_DATE_RX = re.compile(rb'\bINTERNALDATE "([^"]+)"')
_IMAP_MON = {m: i + 1 for i, m in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep",
                                               "Oct", "Nov", "Dec"))}


def _imap_list(meta: bytes, key: bytes) -> List[str]:
    """The parenthesized list after `key` in a FETCH response (X-GM-LABELS, FLAGS): its
    atoms and quoted strings, a quoted one's backslash escapes undone."""
    i = meta.find(key + b" (")
    if i < 0:
        return []
    i += len(key) + 2
    out: List[str] = []
    n = len(meta)
    while i < n:
        c = meta[i:i + 1]
        if c == b")":
            break
        if c == b" ":
            i += 1
        elif c == b'"':
            j, buf = i + 1, bytearray()
            while j < n and meta[j:j + 1] != b'"':
                if meta[j:j + 1] == b"\\" and j + 1 < n:
                    j += 1
                buf += meta[j:j + 1]
                j += 1
            out.append(buf.decode("utf-8", "replace"))
            i = j + 1
        else:
            j = i
            while j < n and meta[j:j + 1] not in (b" ", b")"):
                j += 1
            out.append(meta[i:j].decode("utf-8", "replace"))
            i = j
    return out


def _imap_date(meta: bytes) -> Optional[float]:
    """INTERNALDATE ("05-Dec-2026 23:45:01 +0000": when Gmail received it) as epoch seconds."""
    m = _IMAP_DATE_RX.search(meta)
    if not m:
        return None
    try:
        d, mon, rest = m.group(1).decode("ascii", "replace").strip().split("-", 2)
        y, hms, tz = rest.split()
        hh, mi, ss = (int(x) for x in hms.split(":"))
        off = (-1 if tz.startswith("-") else 1) * (int(tz[1:3]) * 3600 + int(tz[3:5]) * 60)
        return datetime(int(y), _IMAP_MON[mon], int(d), hh, mi, ss,
                        tzinfo=timezone(timedelta(seconds=off))).timestamp()
    except (ValueError, KeyError, IndexError):
        return None


def _mail_hdr(msg, name: str) -> str:
    v = msg.get(name)
    if not v:
        return ""
    try:
        return str(email.header.make_header(email.header.decode_header(str(v))))
    except Exception:                   # noqa: BLE001 -- a malformed header is kept as it came
        return str(v)


def _mail_row(meta: bytes, raw: bytes, me: str, cats: Dict[str, set]) -> Optional[dict]:
    """One message as the section keeps it. The account's address never leaves this function."""
    m = _IMAP_UID_RX.search(meta)
    if not m:
        return None
    uid = m.group(1)
    msg = email.message_from_bytes(raw or b"")
    labels = set(_imap_list(meta, b"X-GM-LABELS"))
    flags = set(_imap_list(meta, b"FLAGS"))

    def dom_of(addr: str) -> str:
        return addr.rsplit("@", 1)[-1] if "@" in addr else ""

    fr = [(n, a.lower()) for n, a in email.utils.getaddresses([_mail_hdr(msg, "From")]) if a]
    name, addr = fr[0] if fr else ("", "")
    to = [a.lower() for _, a in email.utils.getaddresses([_mail_hdr(msg, "To"), _mail_hdr(msg, "Cc")]) if a]
    is_self, dom = addr == me, dom_of(addr)
    phone = dom in EMAIL_PHONE_DOMAINS
    prec = _mail_hdr(msg, "Precedence").strip().lower()
    auto = _mail_hdr(msg, "Auto-Submitted").strip().lower()
    t = _IMAP_THR_RX.search(meta)
    return {"uid": uid.decode(), "thr": t.group(1).decode() if t else "", "ts": _imap_date(meta),
            "self": is_self, "from_dom": "self" if is_self else ("phone" if phone else dom),
            "from_name": "" if (is_self or phone) else _one_line(name, 40),
            "noreply": bool(_EMAIL_NOREPLY_RX.match(addr.split("@", 1)[0])) if addr else True,
            "to_self": any(a == me for a in to),
            "to_phone": any(dom_of(a) in EMAIL_PHONE_DOMAINS for a in to),
            "to_other": any(a != me and dom_of(a) not in EMAIL_PHONE_DOMAINS for a in to),
            "subject": _one_line(_mail_hdr(msg, "Subject"), 200),
            "inbox": "\\Inbox" in labels, "sent": "\\Sent" in labels, "starred": "\\Starred" in labels,
            "seen": "\\Seen" in flags, "cat": next((c for c in EMAIL_CATS if uid in cats.get(c, ())), ""),
            "list": bool(msg.get("List-Id") or msg.get("List-Unsubscribe")),
            "bulk": prec in ("bulk", "list", "junk"), "auto": bool(auto) and auto != "no",
            "gh": _one_line(_mail_hdr(msg, "X-GitHub-Reason"), 40)}


def _imap_rows(M, uids: List[bytes], me: str, cats: Dict[str, set]) -> List[dict]:
    out: List[dict] = []
    what = f"(X-GM-THRID X-GM-LABELS FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS ({EMAIL_HDRS})])"
    for i in range(0, len(uids), EMAIL_CHUNK):
        typ, data = M.uid("FETCH", b",".join(uids[i:i + EMAIL_CHUNK]).decode(), what)
        if typ != "OK":
            raise RuntimeError(f"FETCH refused ({typ})")
        items = list(data or [])
        for k, part in enumerate(items):
            if not (isinstance(part, tuple) and len(part) >= 2):
                continue
            meta = part[0]
            nxt = items[k + 1] if k + 1 < len(items) else b""
            if isinstance(nxt, bytes) and nxt.strip() not in (b"", b")"):
                meta = meta + b" " + nxt          # attributes Gmail put after the header literal
            r = _mail_row(meta, part[1], me, cats)
            if r:
                out.append(r)
    return out


def imap_fetch(s: float, e: float, now: float) -> dict:
    """Read-only: every message in All Mail received since s (the ET day and what came after
    it, up to the pack) as header rows, and the account's own sent mail since s (to see
    replies). The address is never returned. Tests never reach this (imm_test_sandbox refuses
    the IMAP connection, and test_imm_review's Base replaces it)."""
    import imaplib
    import sms_alert                 # setting(): the env, else HKCU\Environment
    user, pw = sms_alert.setting("ALERT_EMAIL_FROM"), sms_alert.setting("ALERT_EMAIL_PASSWORD")
    if not user or not pw:
        raise RuntimeError("ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD are not set: the inbox was not read")
    me = user.strip().lower()
    M = imaplib.IMAP4_SSL(EMAIL_HOST, EMAIL_PORT, timeout=EMAIL_TIMEOUT_S)
    try:
        M.login(user, pw)
        typ, _ = M.select(EMAIL_FOLDER, readonly=True)          # read-only: nothing is marked read
        if typ != "OK":
            raise RuntimeError(f"{EMAIL_FOLDER} could not be opened read-only ({typ})")

        def search(q: str) -> List[bytes]:
            typ, data = M.uid("SEARCH", "X-GM-RAW", '"' + q + '"')
            if typ != "OK":
                raise RuntimeError(f"search refused ({typ}): {q}")
            return (data[0] or b"").split() if data else []

        since = f"after:{int(s)}"
        uids = search(since)
        cats = {c: set(search(f"category:{c} {since}")) for c in EMAIL_CATS}
        sent_uids = search(f"in:sent {since}")
        rows = _imap_rows(M, uids[-EMAIL_MAX_MSGS:], me, cats)
        sent = [r for r in _imap_rows(M, sent_uids[-EMAIL_MAX_MSGS:], me, {}) if r["self"]]
        return {"rows": rows, "sent": sent, "capped": len(uids) > EMAIL_MAX_MSGS}
    finally:
        try:
            M.logout()
        except Exception:                 # noqa: BLE001 -- the read is done, or already failed
            pass


def _email_probe(probe: str, sub, s: float, ev: Optional[dict]) -> Tuple[str, str]:
    """("open" | "closed" | "waiting" | "", what it shows): the state behind one of the box's
    alerts, read when the pack is built. "waiting": open, but nobody can act until someone
    else does (a release date its publisher has not posted)."""
    try:
        if probe == "remote_control":
            rc = ((ev or {}).get("system") or {}).get("remote_control") or remote_control_status()
            if rc.get("login") == "dead":
                return "open", (f"the Remote Control login is DEAD, {rc.get('hours', '?')}h now "
                                f"(since {rc.get('since')} ET)")
            if rc.get("login") == "ok":
                return "closed", f"the Remote Control login is ok again (since {rc.get('since')} ET)"
            return "", "no Remote Control verdict in its check logs"
        if probe == "shard_cash":
            st = _load_json(os.path.join(STATUS_DIR, "imm_health_alert_state.json"), None)
            if not isinstance(st, dict) or not isinstance(st.get("shard_cash"), dict):
                return "", "no shard-cash state in imm_health_alert_state.json"
            k = "?" if sub is None else str(sub)
            al = (st["shard_cash"].get("alerts") or {}).get(k)
            if al:
                return "open", (f"the health alert still holds shard {k} open, since "
                                f"{str((al or {}).get('since') or '?')[:16].replace('T', ' ')}Z")
            # (a shard Jack retired closes its alert too: IMM_SHARD_CASH_RETIRED, 12/06)
            return "closed", (f"the health alert holds nothing open for shard {k}: it is back over "
                              f"its floor, or retired")
        if probe == "imm_health":
            # the instance's own health-alert state: the primary's in STATUS_DIR, a mirror's
            # in its own dir beside it (incentive_mm: run-logs\incentive-mm-<x>)
            inst = str(sub or "a")
            d = STATUS_DIR if inst == "a" else STATUS_DIR.rstrip("\\/") + f"-{inst}"
            who = "the bot" if inst == "a" else f"mirror {inst}"
            st = _load_json(os.path.join(d, "imm_health_alert_state.json"), None)
            if not isinstance(st, dict) or not isinstance(st.get("ok"), bool):
                return "", f"no up/down state in {who}'s imm_health_alert_state.json"
            since = str(st.get("since") or "?")[:16].replace("T", " ")
            if st["ok"]:
                return "closed", f"its health alert reads {who} up again (since {since}Z)"
            return "open", (f"its health alert still reads {who} DOWN, since {since}Z: "
                            f"{_one_line(str(st.get('headline') or '?'), 80)}")
        if probe == "release_cal":
            st = _load_json(os.path.join(STATUS_DIR, "family_watch_state.json"), None)
            rc = st.get("release_cal") if isinstance(st, dict) else None
            if not isinstance(rc, dict):
                return "", "no release-calendar state in family_watch_state.json"
            # reports only ("new:" series notices are sent once and remembered for good), and
            # not the closed ones the watch keeps against a flap (R-261124-18, 12/06)
            items = {str(k)[4:]: v for k, v in (rc.get("items") or {}).items()
                     if str(k).startswith("src:") and not (isinstance(v, dict) and v.get("closed"))}
            if items:
                names = sorted(items)
                listed = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
                wait = [n for n in names if isinstance(items[n], dict) and items[n].get("waiting")]
                if len(wait) == len(names):
                    return "waiting", (f"{len(names)} report(s) with no upcoming date, each waiting on its "
                                       f"publisher (checked, none posted): {listed}; the alert re-sends monthly")
                return "open", (f"{len(names)} report(s) still have no upcoming date: {listed}"
                                + (f" ({len(wait)} of them waiting on a publisher)" if wait else ""))
            return "closed", "every report has an upcoming date now"
        if probe == "overrides":
            # each run's action lines are what was NEW in that run, so a quiet run later clears
            # nothing: this only shows what the day's runs asked for
            runs = _load_json(os.path.join(STATUS_DIR, "overrides_last_runs.json"), None)
            asks = []
            for r in runs if isinstance(runs, list) else []:
                ts = _ts_of((r or {}).get("ts")) if isinstance(r, dict) else None
                act = [str(x).strip() for x in (r.get("action_lines") or [])] if isinstance(r, dict) else []
                act = [x for x in act if x]
                if ts is not None and ts >= s and act:
                    asks.append(f"{et_str(ts, '%H:%M')} {_one_line(act[0], 110)} ({len(act)} lines)")
            return "", ("the day's runs asked: " + "; ".join(asks[:3])) if asks else ""
    except Exception as e:              # noqa: BLE001 -- a state that cannot be read leaves the alert open
        return "", f"its state could not be read: {type(e).__name__}: {e}"[:200]
    return "", ""


# THE SERIES AN ALERT NAMES, PRICED (R-261221-06). "1 new paying family not enrolled:
# KXUSDBRLH $306/day" was a flag every morning with nothing beside it to answer it with,
# though the hourly scans had priced the series. Each series a flagged alert names (in its
# subjects, or in the overrides runs' own lines) gets one line: the not-enrolled scan's
# value and call, else the blocked series' score, else what the enrolled-but-unquoted scan
# says it misses, else that no scan prices it.
MAIL_PRICE_MAX = 5                   # series priced under one flag, in the order it names them
_MAIL_SERIES_RX = re.compile(r"\bKX[A-Z0-9]{2,}\b")


def _overrides_asked(s: float, now: float) -> List[str]:
    """The overrides runs' action lines since `s`, for the series they name."""
    runs = _load_json(os.path.join(STATUS_DIR, "overrides_last_runs.json"), None)
    out: List[str] = []
    for r in runs if isinstance(runs, list) else []:
        ts = _ts_of(r.get("ts")) if isinstance(r, dict) else None
        if ts is not None and s <= ts <= now:
            out += [str(x) for x in r.get("action_lines") or []]
    return out


def price_mail_series(names: List[str], now_ts: float) -> Dict[str, str]:
    """{series: one line on what it is worth to us}, from the hourly scans' cache (MODELLED)."""
    if not names:
        return {}

    def val_of(name):
        d = _load_pickle(os.path.join(CACHE_DIR, name)) or {}
        v = d.get("val") if isinstance(d, dict) else None
        return v if isinstance(v, dict) else {}

    def rows_of(v, k):
        return [r for r in v.get(k) or [] if isinstance(r, dict) and r.get("series")]
    unq, gaps = val_of("api_unquoted.pkl"), val_of("api_gaps.pkl")
    scan = {r["series"]: r for r in rows_of(unq, "rows")}
    blocked = {r["series"]: r for r in rows_of(unq, "blocked")}
    lives, _ = program_lives([n for n in names if n in scan], now_ts)
    if lives:
        import imm_program_life as pl
        sc = scan_programs([], [scan[n] for n in names if n in scan])
        lives = {n: pl.with_scan(lives.get(n), (sc.get(n) or {}).get("pool"), (sc.get(n) or {}).get("end"), now_ts)
                 for n in names if n in scan}
    out = {}
    for n in names:
        if n in scan:
            x = _not_enrolled_row(scan[n], lives.get(n) if lives else None, now_ts)
            out[n] = (f"{n}: not enrolled, the scan calls {x.get('call') or '?'}: {usd(x.get('x1'), False)}/day to us now"
                      + (f", {usd(x['x1_90d'], False)}/day over the next 90 days" if x.get("x1_90d") is not None else "")
                      + f", on a {usd(x.get('pool'), False)}/day pool" + (f" ({x['why']})" if x.get("why") else ""))
        elif n in blocked:
            x = blocked[n]
            out[n] = (f"{n}: blocked on purpose, {usd(x.get('x1'), False)}/day to us if opened, on a "
                      f"{usd(x.get('pool'), False)}/day pool; its numbers say {x.get('open_call') or '?'}"
                      + (f" ({_one_line(x['open_why'], 90)})" if x.get("open_why") else ""))
        else:
            g = [r for r in rows_of(gaps, "rows") if r["series"] == n]
            if g:
                why = Counter(str(r.get("reason") or "?") for r in g).most_common(1)[0][0]
                out[n] = (f"{n}: enrolled, {len(g)} event(s) unquoted, {usd(sum(_f(r.get('est')) for r in g), False)}/day "
                          f"to us if quoted, on a {usd(sum(_f(r.get('pool')) for r in g), False)}/day pool "
                          f"({_one_line(why, 90)})")
            else:
                out[n] = f"{n}: no hourly scan prices it (quoted now, or nothing pays it)"
    return out


def _price_needs(needs: List[dict], box: List[dict], s: float, now: float) -> None:
    """Add "priced" to each flagged box alert that names a series."""
    named: Dict[str, List[str]] = {}
    for b in box:
        txt = list(b.get("names") or [])
        if b["kind"] == "overrides-action":
            txt += [m for x in _overrides_asked(s, now) for m in _MAIL_SERIES_RX.findall(x)]
        named[b["fp"]] = list(dict.fromkeys(txt))
    todo = {x["fp"]: named.get(x["fp"]) or [] for x in needs if x["src"] == "box"}
    lines = price_mail_series(list(dict.fromkeys(n for v in todo.values() for n in v[:MAIL_PRICE_MAX])), now)
    for x in needs:
        names = todo.get(x["fp"]) or []
        if names:
            x["priced"] = [lines[n] for n in names[:MAIL_PRICE_MAX]]
            if len(names) > MAIL_PRICE_MAX:
                x["priced"].append(f"and {len(names) - MAIL_PRICE_MAX} more: {', '.join(names[MAIL_PRICE_MAX:][:20])}")
            x["evidence"] = list(x["evidence"]) + ["MODELLED, " + p for p in x["priced"]]


def _box_entry(subject: str) -> Tuple[Optional[dict], Optional[str]]:
    for ent in EMAIL_BOX_KINDS:
        m = re.search(ent["rx"], subject, re.I)
        if m:
            return ent, next((g for g in m.groups() if g), None)
    return None, None


def _norm_subject(s: str) -> str:
    """An alert's subject with its numbers taken out, so its repeats group together."""
    s = re.sub(r"\d[\d,.:/-]*%?", "#", s or "")
    return re.sub(r"\s+", " ", s).strip()[:90]


def _span(ts: List[float]) -> str:
    """The ET times a group of mails came in. A span that crosses an ET day carries both
    dates (R-261208-05): "00:03-00:09" for 12-08 00:03 to 12-09 00:09 read as six minutes."""
    if not ts:
        return "?"
    lo, hi = min(ts), max(ts)
    if et_str(lo, "%Y-%m-%d") != et_str(hi, "%Y-%m-%d"):
        return f"{et_str(lo, '%m-%d %H:%M')} to {et_str(hi, '%m-%d %H:%M')}"
    a, b = et_str(lo, "%H:%M"), et_str(hi, "%H:%M")
    return a if a == b else f"{a}-{b}"


def _sent_txt(b: dict) -> str:
    """A group's count, and how many different subjects it holds when that is more than one:
    a group is one KIND of alert, so nine sends can be nine different counts (R-261208-05)."""
    n = b["n"] + b["n_after"]
    out = f"{b['n']}" + (f" (+{b['n_after']} after)" if b["n_after"] else "")
    d = int(b.get("distinct") or 1)
    if d > 1:
        out += (", each a different subject" if d >= n else f", {d} different subjects")
    return out


_EMAIL_WHO = {"you": "you only", "fix": "a fix (any session)", "decide": "your call", "check": "read it"}


def _box_alerts(rows: List[dict], s: float, e: float, now: float, ev: Optional[dict]) -> List[dict]:
    """The box's own alerts (from the account to itself, with a subject), grouped by kind."""
    groups: Dict[str, dict] = {}
    for r in sorted(rows, key=lambda x: x["ts"]):
        if not (r["self"] and r["to_self"] and r["subject"]):
            continue
        ent, sub = _box_entry(r["subject"])
        if ent:
            # one group per shard / bot instance; "per_sub" names the one an alert leaves unnamed
            key = ent["kind"] + ("" if not ent.get("per_sub") else f"-{sub if sub is not None else ent['per_sub']}")
        else:
            key = "~" + _norm_subject(r["subject"])
        g = groups.setdefault(key, {"key": key, "ent": ent, "sub": sub, "ts": [], "n": 0, "n_after": 0,
                                    "inbox": 0, "unread": 0, "subject": r["subject"], "subjects": set()})
        g["ts"].append(r["ts"])
        g["subjects"].add(r["subject"])
        g["n_after" if r["ts"] >= e else "n"] += 1
        g["inbox"] += bool(r["inbox"])
        g["unread"] += not r["seen"]
        g["subject"] = r["subject"]                      # the latest
    out = []
    for g in groups.values():
        ent = g.pop("ent") or {}
        ts = g.pop("ts")
        subs = g.pop("subjects")
        g["distinct"] = len(subs)
        g["names"] = list(dict.fromkeys(_MAIL_SERIES_RX.findall(g["subject"] + " " + " ".join(sorted(subs)))))
        if ent:
            who, sev, do, probe = ent["who"], ent.get("sev"), ent.get("do", ""), ent.get("probe")
        elif _EMAIL_ACT_RX.search(g["subject"]):
            who, sev, do, probe = "check", "P3", "read it: no rule here knows this alert yet", None
        else:
            who, sev, do, probe = "fyi", None, "", None
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        gap = statistics.median(gaps) if gaps else None
        quiet = bool(gap) and (now - ts[-1]) > max(EMAIL_QUIET_MULT * gap, EMAIL_QUIET_MIN_H * 3600)
        st, note = _email_probe(probe, g["sub"], s, ev) if probe else ("", "")
        if sev is None:
            status, open_ = "report", False
        elif st == "open":
            status, open_ = "open: " + note, True
        elif st == "closed":
            status, open_ = "cleared: " + note, False
        elif st == "waiting":
            status, open_ = "waiting: " + note, False
        elif who == "decide":
            status, open_ = "asked; nothing records an answer" + (f" ({note})" if note else ""), True
        elif g["n_after"]:
            status, open_ = f"still firing: sent again at {et_str(ts[-1], '%H:%M')} ET, after the day", True
        elif quiet:
            status, open_ = (f"went quiet: last sent {et_str(ts[-1], '%H:%M')} ET, its usual gap "
                             f"{gap / 3600.0:.1f}h"), False
        else:
            status, open_ = ("sent once" if len(ts) == 1 else
                             f"not due again yet (usual gap {(gap or 0) / 3600.0:.1f}h)"), True
            if note:
                status += f"; {note}"
        title = ent.get("kind") if ent else g["key"][1:]
        fp = ent.get("fp") or (f"email:{g['key']}" if ent else "email:alert-" + _slug(g["key"][1:])[:50])
        out.append(dict(g, kind=title, who=who, sev=sev, do=do, open=open_, status=status, fp=fp,
                        first=ts[0], last=ts[-1], gap_h=None if gap is None else round(gap / 3600.0, 2)))
    order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    out.sort(key=lambda x: (not x["open"], order.get(x["sev"] or "", 9), -(x["n"] + x["n_after"])))
    return out


def _ext_class(r: dict) -> Tuple[str, str, Optional[str]]:
    """(group, what it is, severity if it is still waiting) of one message from outside."""
    subj, dom = r["subject"], r["from_dom"]
    if dom == "phone":
        return "text-in", "texts from your phone (the sms inbox answers them)", None
    if dom == "github.com" or dom.endswith(".github.com"):
        if _EMAIL_GH_FAIL_RX.match(subj):
            return "gh-fail", "a GitHub workflow run failed", "P2"
        if r.get("gh") == "security_alert" or re.search(r"\bsecurity\b|vulnerab|dependabot", subj, re.I):
            return "github", "a GitHub security alert", "P2"
        if r.get("gh") in ("review_requested", "mention", "team_mention", "assign"):
            return "github", "GitHub asks for you", "P3"
        return "github-fyi", "GitHub", None
    if dom == "kalshi.com" or dom.endswith(".kalshi.com"):
        if re.match(r"(?:Bought|Sold)\b", subj):
            return "kalshi-trade", "Kalshi trade confirmations", None
        if _EMAIL_SEC_BAD_RX.search(subj) or _EMAIL_MONEY_HARD_RX.search(subj) or _EMAIL_ACTION_RX.search(subj):
            return "kalshi", "a Kalshi notice that asks for something", "P2"
        return "kalshi-fyi", "Kalshi notices", None
    if dom == "cron-job.org" or dom.endswith(".cron-job.org"):
        # the outside monitor of the box's dispatched jobs (R-261210-05: until 12/13 its
        # "Cronjob failed: KXHIGH orderbook logger dispatch" read as a payment problem)
        if re.match(r"Cronjob failed\b", subj, re.I):
            return "monitor", "the outside monitor (cron-job.org) says a job failed", "P2"
        return "monitor-fyi", "the outside monitor (cron-job.org)", None
    # PERSONAL MAIL IS LEFT OUT (Jack 2026-12-13): anything else from outside is never read
    return "personal", "personal mail (left out of the review)", None


def _ext_mail(rows: List[dict], sent: List[dict], s: float, e: float) -> Tuple[List[dict], dict, List[dict]]:
    """Mail from outside: (items that may still need action, FYI counts, workflow failures)."""
    replies: Dict[str, List[float]] = defaultdict(list)      # thread -> when you wrote to someone in it
    for r in sent:
        if r["self"] and r["to_other"] and r.get("ts") is not None:
            replies[r["thr"]].append(r["ts"])
    threads: Dict[str, dict] = {}
    fyi: Dict[str, Counter] = defaultdict(Counter)
    fails: Dict[Tuple[str, str], dict] = {}
    for r in sorted(rows, key=lambda x: x["ts"]):
        if r["self"]:
            continue
        grp, what, sev = _ext_class(r)
        if grp == "personal":
            continue                                   # never counted, listed or flagged
        who = r["from_name"] or r["from_dom"] or "?"
        if grp == "gh-fail":
            m = _EMAIL_GH_FAIL_RX.match(r["subject"])
            f = fails.setdefault((m.group("wf"), m.group("branch")),
                                 {"wf": m.group("wf"), "branch": m.group("branch"), "repo": m.group("repo"),
                                  "runs": [], "n": 0, "n_after": 0})
            f["runs"].append(f"{et_str(r['ts'], '%m-%d %H:%M')} {m.group('what').lower()} ({m.group('sha')[:7]})")
            f["n_after" if r["ts"] >= e else "n"] += 1
            continue
        if sev is None:
            if r["ts"] < e:
                fyi[grp][r["from_name"] or r["from_dom"] or "?"] += 1
            continue
        t = threads.setdefault(r["thr"] or r["uid"], {"thr": r["thr"] or r["uid"], "group": grp, "what": what,
                                                    "sev": sev, "from": who, "subject": r["subject"],
                                                    "ts": [], "inbox": False, "seen": True})
        t["ts"].append(r["ts"])
        t["inbox"] = t["inbox"] or r["inbox"]
        t["seen"] = t["seen"] and r["seen"]
    items = []
    for t in threads.values():
        if min(t["ts"]) >= e:
            continue                                   # tomorrow's mail is tomorrow's review
        replied = any(x > min(t["ts"]) for x in replies.get(t["thr"], []))
        t["replied"] = replied
        t["open"] = t["inbox"] and not replied
        t["state"] = ("answered" if replied else
                      ("unread in the inbox" if not t["seen"] else "read, still in the inbox") if t["inbox"]
                      else "archived")
        items.append(t)
    order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    items.sort(key=lambda x: (not x["open"], order.get(x["sev"], 9), min(x["ts"])))
    return items, {k: dict(v) for k, v in fyi.items()}, list(fails.values())


def _with_deadline(fn, secs: float, *a):
    """fn(*a) on a daemon thread: its result, its exception, or TimeoutError after `secs`
    (the socket timeout bounds each read, not a server that trickles; the thread is left behind)."""
    out: dict = {}

    def run():
        try:
            out["v"] = fn(*a)
        except BaseException as x:      # noqa: BLE001 -- handed back to the caller
            out["e"] = x
    t = threading.Thread(target=run, name="imm-review-email", daemon=True)
    t.start()
    t.join(secs)
    if t.is_alive():
        raise TimeoutError(f"the inbox read took over {secs:g} s and was given up")
    if "e" in out:
        raise out["e"]
    return out.get("v")


def sec_email(day: date, ev: Optional[dict] = None, fetch=None, now: Optional[float] = None) -> dict:
    s, e = et_bounds(day)
    now = time.time() if now is None else now
    try:
        got = _with_deadline(fetch or imap_fetch, EMAIL_DEADLINE_S, s, e, now) or {}
    except Exception as x:              # noqa: BLE001 -- reported without the account's address
        raise RuntimeError(_EMAIL.sub("<account>", f"{type(x).__name__}: {x}")[:300]) from None
    rows = [r for r in got.get("rows") or [] if r.get("ts") is not None and s <= r["ts"] <= now]
    day_rows = [r for r in rows if r["ts"] < e]
    box = _box_alerts(rows, s, e, now, ev)
    ext, fyi, fails = _ext_mail(rows, got.get("sent") or [], s, e)
    needs: List[dict] = []
    for b in box:
        if not (b["open"] and b["sev"]):
            continue
        sent_txt = _sent_txt(b)
        what = b["subject"] if b.get("distinct", 1) <= 1 else f"{b['subject']} (the latest)"
        needs.append({"fp": b["fp"], "sev": b["sev"], "src": "box", "what": what, "sent": sent_txt,
                      "when": _span([b["first"], b["last"]]), "status": b["status"],
                      "who": _EMAIL_WHO.get(b["who"], b["who"]), "do": b["do"],
                      "title": f"Email: the box's \"{_one_line(b['subject'], 80)}\" still needs action",
                      "detail": (f"The box sent this kind {sent_txt} time(s), {_span([b['first'], b['last']])} ET; "
                                 f"{b['status']}. Who acts: {_EMAIL_WHO.get(b['who'], b['who'])}. "
                                 f"To do: {b['do']}."),
                      "evidence": [f"in the inbox {b['inbox']}, unread {b['unread']} of {b['n'] + b['n_after']}"]})
    try:
        _price_needs(needs, box, s, now)
    except Exception as x:              # noqa: BLE001 -- a price beside a flag, never the flag itself
        for n in needs:
            n["priced"] = [f"the series it names could not be priced: {_one_line(f'{type(x).__name__}: {x}', 120)}"]
    for f in fails:
        if f["n"] + f["n_after"] < 1:
            continue
        main = f["branch"] in ("main", "master")
        if not (f["n_after"] or f["n"] >= EMAIL_GH_REPEAT):
            continue
        needs.append({"fp": "email:gh-failing-" + _slug(f["wf"])[:40], "sev": "P2" if main else "P3",
                      "src": "github", "what": f"GitHub workflow \"{f['wf']}\" failing on {f['branch']}",
                      "sent": f"{f['n']}" + (f" (+{f['n_after']} after)" if f["n_after"] else ""),
                      "when": ", ".join(x.split(" ")[1] for x in f["runs"][:4]),
                      "status": f"failed {f['n'] + f['n_after']}x; GitHub mails failures only, so a later "
                                "success would not show here",
                      "who": "a fix (any session)",
                      "do": f"read the run (`gh run list --workflow \"{f['wf']}\" -L 5`), then fix or disable it",
                      "title": f"Email: GitHub workflow \"{f['wf']}\" failed {f['n'] + f['n_after']}x on {f['branch']}",
                      "detail": (f"{f['repo']}: " + "; ".join(f["runs"][:6]) + ". GitHub emails only failures: "
                                 "check its latest run before calling it fixed."),
                      "evidence": f["runs"][:6]})
    for t in ext:
        if not t["open"]:
            continue
        needs.append({"fp": f"email:thr-{t['thr']}", "sev": t["sev"], "src": "mail",
                      "what": f"{t['from']}: {t['subject']}", "sent": str(len(t["ts"])),
                      "when": _span(t["ts"]), "status": f"{t['what']}; {t['state']}, no reply from you",
                      "who": "you", "do": "answer it, act on it, or archive it",
                      "title": f"Email from {_one_line(t['from'], 40)}: {_one_line(t['subject'], 90)}",
                      "detail": (f"{t['what'].capitalize()}, received {_span(t['ts'])} ET; {t['state']}, "
                                 "with no reply from you. Archive it once it is handled."),
                      "evidence": []})
    order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    needs.sort(key=lambda x: (order.get(x["sev"], 9), {"box": 0, "github": 1, "mail": 2}[x["src"]]))
    box_day = [r for r in day_rows if r["self"] and r["to_self"] and r["subject"]]
    # PERSONAL MAIL IS LEFT OUT: the counts are the box's alerts and the system's mail only
    ext_day = [r for r in day_rows if not r["self"] and _ext_class(r)[0] != "personal"]
    mine = box_day + ext_day
    return {"now": now, "window": [s, e], "capped": bool(got.get("capped")),
            "read": {"day": len(day_rows), "after": len(rows) - len(day_rows), "sent": len(got.get("sent") or [])},
            "inbox": sum(1 for r in mine if r["inbox"]), "unread": sum(1 for r in mine if not r["seen"]),
            "box_n": len(box_day), "ext_n": len(ext_day),
            "box_out_unread": sum(1 for r in box_day if not r["inbox"] and not r["seen"]),
            "texts_out": sum(1 for r in day_rows if r["self"] and r["to_phone"] and not r["to_other"]
                             and not r["to_self"]),
            "texts_in": sum(1 for r in day_rows if r["from_dom"] == "phone"),
            "box": box, "ext": ext, "fyi": fyi, "gh_fails": fails, "needs": needs}


def email_flags(day: date, em: Optional[dict]) -> List[dict]:
    """Section 6c's flags: each email that still needs action, under a fingerprint that stays
    the same while it stays open; a pass that could not read the inbox is a flag of its own."""
    if em is None:
        return []
    if em.get("error"):
        return [_flag("ops:email-pass-failed", "ops", "P2", "The day's email could not be read",
                      f"Section 6c read nothing ({_one_line(em['error'], 200)}), so no email that still needs "
                      "action is flagged today. Find why (the account's app password, IMAP, Gmail).",
                      [_one_line(em.get("trace"), 300)] if em.get("trace") else [])]
    needs = em.get("needs") or []
    out = [_flag(x["fp"], "ops", x["sev"], x["title"], x["detail"], list(x.get("evidence") or []))
           for x in needs[:EMAIL_FLAGS_MAX]]
    if len(needs) > EMAIL_FLAGS_MAX and out:
        out[-1]["evidence"] = (out[-1]["evidence"] + [f"and {len(needs) - EMAIL_FLAGS_MAX} more in section 6c"])[:6]
    return out


# The weekly clock-shift test sweep (clock_sweep/sweep.py, 2026-12-06).
# It runs every test module by name with the box's clock moved +7, +14 and +35 days,
# and writes moat/clock_sweep.json. These are section 0 flags:
# - a date bomb it confirmed: a test that passes today and fails once the date moves;
# - tests red on main today, from a plain run;
# - a sweep that stopped or went stale.
# With no report there is no flag: the weekly task waits on Jack's yes.
# IMM_REVIEW_CLOCK_SWEEP=0 turns it off.
CLOCK_SWEEP_FILE = "clock_sweep.json"
CLOCK_SWEEP_LOG = "clock_sweep_log.jsonl"     # one row a sweep, written by the sweep beside its report
CLOCK_SWEEP_STALE_DAYS = 9          # weekly, plus two days' slack
CLOCK_BOMB_P1_DAYS = 7              # a bomb that trips within this many days (or has tripped) is P1
_CLOCK_SWEEP_HOW = ("Run it by hand with `python -m clock_sweep.sweep run` (task \"KL clock-sweep\", "
                    "Sundays 22:00 ET, register_clock_sweep.ps1); its last report: "
                    "`python -m clock_sweep.sweep show`")


def _utc_ts(v) -> Optional[float]:
    try:
        return datetime.strptime(str(v), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def clock_sweep_status(now: Optional[float] = None) -> dict:
    """Section 6's one line on the last clock-shift sweep (R-261206-12): when it
    finished, its shifts, the modules it ran, its failures and its bombs, as
    counts. {"present": False} with no report on file. The flags stay with
    clock_sweep_flags (section 0); this only says what the sweep last saw."""
    rep = _load_json(os.path.join(MOAT_DIR, CLOCK_SWEEP_FILE), None)
    if not isinstance(rep, dict) or not rep.get("run_id"):
        return {"present": False}
    now = time.time() if now is None else now
    ended = _utc_ts(rep.get("ended_at"))
    age = (now - ended) / 86400.0 if ended else None

    def n(k: str) -> int:
        v = rep.get(k)
        return len(v) if isinstance(v, (list, dict)) else 0

    err = str(rep.get("error") or "").strip().splitlines()
    return {"present": True, "run_id": str(rep.get("run_id")), "status": rep.get("status"),
            "why": rep.get("stop_reason") or (_one_line(err[-1], 160) if err else None),
            "ended": ended, "age_days": None if age is None else round(age, 1),
            "stale": age is None or age > CLOCK_SWEEP_STALE_DAYS,
            "shifts": [_f(s) for s in rep.get("shifts") or [] if s is not None],
            "modules_done": rep.get("modules_done"), "modules_total": rep.get("modules_total"),
            "bombs": n("bombs"), "red_today": n("red_today"), "unconfirmed": n("unconfirmed"),
            "incomplete": n("incomplete"), "harness_only": n("harness_only"),
            "sha": str(rep.get("sha") or "")[:10], "secs": rep.get("secs"),
            "flags_off": os.environ.get("IMM_REVIEW_CLOCK_SWEEP", "1").strip() == "0"}


# RE-RUN WHAT THE SWEEP CALLED RED (R-261214-05; Jack 2026-12-20: "do 1, 2, 7, 10").
# The sweep is weekly (Sundays 22:00 ET), so its report is up to 7 days old when a morning
# reads it. A bomb pinned on Monday stayed a P1 "is red now" flag until the next Sunday: on
# 12/15-12/19 four such flags were raised five mornings running, each green by hand.
# So collect runs the modules behind the report's TRIPPED bombs and its red-today tests again,
# the way the sweep's own plain run does: a --shared clone of main outside the live tree
# (its own work folder, never the sweep's), imm_test_sandbox.install() moved above each
# module's first KL import, then `python -m unittest <module>` for one module by name at a
# time, below normal priority, 300 s each. Never bare discovery, never the live tree.
# (The plan said 120 s. MEASURED 12/20 on the live report's three modules, in a fresh clone
# with no bytecode cache and 750-840 MB of RAM free: 101 s, 100 s and 55 s on one pass, and
# two of them past 120 s on another, where the 12/14 sweep had run them in 1-29 s. So 300.)
# - rc 0: the test is green at main today. Its flag is dropped and section 6 says so.
# - any other rc, a timeout, or a module not re-run (the cap, the budget, free RAM under the
#   sweep's floor, the clone failing): the flag stays and says what the re-run saw.
# A bomb whose trip date is still ahead is not re-run: it passes today by definition.
# IMM_REVIEW_BOMB_RERUN=0 turns the re-run off (every flag as the report has it).
BOMB_RERUN_TIMEOUT_S = 300.0        # one module's run; its process tree is killed past this
BOMB_RERUN_MAX_MODULES = 6
BOMB_RERUN_BUDGET_S = 420.0         # no module starts past this: the worst case (420 + 300 s and the clone's
#                                     ~30 s) still fits the launcher's 35-minute collect, which took 907 s on 12/19
_TEST_MODULE = re.compile(r"^test_\w+$")


def bomb_rerun_targets(rep: Optional[dict], now: Optional[float] = None) -> List[str]:
    """The test modules behind the report's tripped bombs and its red-today tests, by name."""
    if not isinstance(rep, dict) or not rep.get("run_id"):
        return []
    now = time.time() if now is None else now
    mods = set()
    for b in rep.get("bombs") or []:
        by = _utc_ts(b.get("trips_by"))
        if by is not None and by <= now:
            mods.add(str(b.get("module") or str(b.get("test") or "").split(".")[0]))
    for x in rep.get("red_today") or []:
        mods.add(str(x.get("test") or "").split(".")[0])
    return sorted(m for m in mods if _TEST_MODULE.match(m))


def _bomb_rerun_work() -> str:
    return os.environ.get("IMM_REVIEW_BOMB_RERUN_WORK") or os.path.join(
        os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "KL-clock-sweep-rerun")


# A re-run's tests see the environment a plain terminal gives them (R-261227-04; standing
# approval S1). The review's launcher exports its Claude sign-in for the analysis and the
# collector inherits it: on 12/28 test_imm_family_watch read red on main only here, because it
# asserts that variable is absent, and a real red would have looked the same.
RERUN_ENV_DROP = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")

# HOW LONG EACH TEST MODULE TAKES (R-261228-04; standing approval S1). On 12/28 the pack said
# test_imm_dashboard "rc timeout": the budget had 65 s left for it, and by hand it passed its 150
# tests in 115 s. So every green re-run leaves its wall time here, {module: {"secs", "at", "sha"}},
# and a re-run under a budget reads them: a module that needs more than the time left waits for
# another day, and one the budget cut off reads BUDGET CUT. One stopped at RERUN_HANG_X its last
# good time or later stays a timeout: the budget is not what stopped it.
TEST_TIMES_FILE = "test_times.json"
BUDGET_CUT = "BUDGET CUT"
RERUN_HANG_X = 1.5


def test_times() -> Dict[str, float]:
    """{test module: the wall seconds of its last green re-run}."""
    d = _load_json(os.path.join(MOAT_DIR, TEST_TIMES_FILE), None)
    return {m: float(x["secs"]) for m, x in (d if isinstance(d, dict) else {}).items()
            if isinstance(x, dict) and isinstance(x.get("secs"), (int, float))}


def _save_test_times(out: dict) -> None:
    """The green modules of one re-run into test_times.json; a failed write costs only the times."""
    new = {m: {"secs": x["secs"], "at": out.get("at"), "sha": out.get("sha")}
           for m, x in out["modules"].items() if x.get("rc") == 0 and x.get("secs") is not None}
    if not new:
        return
    path = os.path.join(MOAT_DIR, TEST_TIMES_FILE)
    old = _load_json(path, None)
    try:
        os.makedirs(MOAT_DIR, exist_ok=True)
        _write_json(path, {**(old if isinstance(old, dict) else {}), **new})
    except OSError:
        pass


def _bomb_rerun_run(day: date, modules: List[str], cap: int = BOMB_RERUN_MAX_MODULES,
                    budget_s: float = BOMB_RERUN_BUDGET_S, all_in: bool = False) -> dict:
    """The real re-run. Tests replace this: it clones the repo and starts test processes.
    With `all_in` the budget holds the whole re-run, the clone and the last module included:
    a module gets only the time left, and one known to need more is left for another day."""
    from clock_sweep import sweep
    t0 = time.time()
    known = test_times()
    out: Dict[str, Any] = {"at": _now_iso(), "sha": None, "modules": {}, "not_run": {}, "error": None}
    mb = sweep.avail_mb()
    if mb < sweep.RAM_FLOOR_MB:
        out["not_run"] = {m: f"{mb:.0f} MB of RAM free, under the sweep's {sweep.RAM_FLOOR_MB} MB floor" for m in modules}
        return out
    logs = os.path.join(REVIEW_DIR, day.isoformat(), "bomb_rerun")
    cfg = sweep.Config(repo=LIVE_REPO, rev="main", work_root=_bomb_rerun_work(), timeout=BOMB_RERUN_TIMEOUT_S)
    copy = None
    held = {k: os.environ.pop(k) for k in RERUN_ENV_DROP if k in os.environ}    # the runs copy os.environ
    try:
        copy, sha, _ = sweep.prepare_copy(cfg.repo, cfg.rev, cfg.work_root,
                                          datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), lambda _s: None)
        out["sha"] = sha[:10]
        sweep.sandbox_first(copy)
        for i, m in enumerate(modules):
            if i >= cap:
                out["not_run"][m] = f"past the cap of {cap} modules a morning"
            elif time.time() - t0 > budget_s - (10.0 if all_in else 0.0):
                out["not_run"][m] = f"past the re-run's {budget_s:.0f} s budget"
            elif not os.path.isfile(os.path.join(copy, m + ".py")):
                out["not_run"][m] = "no such test module at main"
            else:
                need = known.get(m)
                if all_in:
                    cfg.timeout = min(BOMB_RERUN_TIMEOUT_S, budget_s - (time.time() - t0))
                    if need is not None and need > cfg.timeout:
                        out["not_run"][m] = (f"needs about {need:.0f} s, {cfg.timeout:.0f} s left of the re-run's "
                                             f"{budget_s:.0f} s budget")
                        continue
                r = sweep.run_unittest(copy, [m], None, os.path.join(logs, m + ".log"), cfg)
                x = {"rc": r.get("rc"), "ran": r.get("ran"), "secs": r.get("secs"),
                     "failed": sorted(r.get("failed") or {})[:20]}
                if all_in and x["rc"] == "timeout" and (need is None or cfg.timeout < need * RERUN_HANG_X):
                    x.update(rc=BUDGET_CUT, given_secs=round(cfg.timeout, 1), known_secs=need)
                out["modules"][m] = x
    except Exception as x:              # noqa: BLE001 -- a failed re-run leaves every flag as the report has it
        out["error"] = f"{type(x).__name__}: {x}"[:300]
        for m in modules:
            if m not in out["modules"]:
                out["not_run"].setdefault(m, "the re-run failed before it")
    finally:
        os.environ.update(held)
        if copy:
            try:
                sweep.rmtree(copy)
            except OSError:
                pass
    _save_test_times(out)
    out["secs"] = round(time.time() - t0, 1)
    return out


def clock_sweep_rerun(day: date, rep: Optional[dict] = None, now: Optional[float] = None) -> dict:
    """What a re-run of the sweep's red modules saw this morning (system.clock_sweep_rerun):
    {"at", "sha", "modules": {module: {"rc", "ran", "secs", "failed"}}, "not_run": {module: why},
    "error", "secs"}; {"off": True} with the switch off; {} when the report names nothing red now."""
    if os.environ.get("IMM_REVIEW_BOMB_RERUN", "1").strip() == "0":
        return {"off": True}
    if os.environ.get("IMM_REVIEW_CLOCK_SWEEP", "1").strip() == "0":
        return {}
    if rep is None:
        rep = _load_json(os.path.join(MOAT_DIR, CLOCK_SWEEP_FILE), None)
    mods = bomb_rerun_targets(rep, now)
    return _bomb_rerun_run(day, mods) if mods else {}


# RUN THE TESTS OF WHAT THE DAY'S COMMITS TOUCHED (R-261220-11; standing approval S1).
# test_imm_shape_join went red on main on 12/16 with 8ff90b1 and no review saw it until 12/21:
# only the weekly sweep runs a module's tests. So collect also runs, the same way (a clone of
# main outside the live tree, one module by name at a time), the test module that pairs with
# each file the day's commits changed: foo.py -> test_foo.py, and a changed test module itself.
# As many as fit TOUCHED_BUDGET_S in all, the clone included (R-261223-11: a flat cap of 3 ran 3
# of the 15 modules a 29-commit day touched), in order of risk: the modules the weekly sweep left
# red, then those a bot commit of the day touched, then the rest, each group quickest first by its
# last green re-run (test_times.json, R-261228-04), the ones never timed after them, smallest first.
# IMM_REVIEW_TOUCHED_TESTS_SECS sets the budget; 0 = the old cap, the 3 smallest.
# test_incentive_mm is left out (its run is far past the budget, and every bot landing runs it),
# and so is a module the re-run above already ran. A module that fails is a section 0 flag
# under its own name, so a red that stays red keeps one fingerprint; a timeout or a module not
# run is only said in section 6 (one refused for memory is flagged: commit_test_pass below). IMM_REVIEW_RERUN_TOUCHED=0 turns it off.
TOUCHED_MAX_MODULES = 3
TOUCHED_BUDGET_S = 300.0
TOUCHED_NO_CAP = 200
TOUCHED_SKIP = frozenset({"test_incentive_mm"})


def touched_test_modules(commits: List[dict], done: Tuple[str, ...] = (),
                         red: Optional[Iterable[str]] = None) -> List[str]:
    """The test modules on disk that pair with the files these commits changed, smallest first;
    with `red` (the sweep's red modules) by risk: those, then a bot commit's, then the rest,
    each group quickest first (test_times), the never timed last."""
    mods, bot = set(), set()
    for c in commits or []:
        mine = set()
        for name in c.get("names") or []:
            if name.endswith(".py") and "/" not in name:
                stem = name[:-3]
                mine.add(stem if stem.startswith("test_") else "test_" + stem)
        mods |= mine
        if red is not None and change_kind(c.get("names") or []):
            bot |= mine
    rank = {m: 0 if m in set(red or ()) else 1 if m in bot else 2 for m in mods}
    secs = test_times() if red is not None else {}
    sized = []
    for m in mods:
        if m in TOUCHED_SKIP or m in done or not _TEST_MODULE.match(m):
            continue
        try:
            sized.append((rank[m] if red is not None else 0, secs.get(m, float("inf")),
                          os.path.getsize(os.path.join(LIVE_REPO, m + ".py")), m))
        except OSError:
            continue                    # no such test module
    return [m for _rank, _secs, _size, m in sorted(sized)]


def _touched_budget() -> float:
    """IMM_REVIEW_TOUCHED_TESTS_SECS, the touched tests' time in all (unreadable = the default)."""
    try:
        return max(0.0, float(os.environ.get("IMM_REVIEW_TOUCHED_TESTS_SECS", TOUCHED_BUDGET_S)))
    except ValueError:
        return TOUCHED_BUDGET_S


def _sweep_red_modules() -> set:
    """Test modules the last clock sweep left with a bomb (tripped or ahead) or red that day."""
    rep = _load_json(os.path.join(MOAT_DIR, CLOCK_SWEEP_FILE), None)
    if not isinstance(rep, dict):
        return set()
    return ({str(b.get("module") or str(b.get("test") or "").split(".")[0]) for b in rep.get("bombs") or []}
            | {str(x.get("test") or "").split(".")[0] for x in rep.get("red_today") or []})


def touched_rerun(day: date, done: Tuple[str, ...] = ()) -> dict:
    """What the tests of the day's changed files did at main this morning (system.touched_rerun):
    the shape of clock_sweep_rerun; {"off": True} with the switch off; {} with nothing to run."""
    if os.environ.get("IMM_REVIEW_RERUN_TOUCHED", "1").strip() == "0":
        return {"off": True}
    secs = _touched_budget()
    mods = touched_test_modules(sec_changes_commits(day), done, _sweep_red_modules() if secs else None)
    cap = TOUCHED_NO_CAP if secs else TOUCHED_MAX_MODULES
    return _bomb_rerun_run(day, mods, cap, secs or TOUCHED_BUDGET_S, True) if mods else {}


def commit_test_pass(day: date) -> dict:
    """system.clock_sweep_rerun and system.touched_rerun; neither ever raises."""
    out: dict = {}
    try:            # what the sweep called red, run again at main this morning (R-261214-05)
        out["clock_sweep_rerun"] = clock_sweep_rerun(day)
    except Exception as e:      # the flags stay as the report has them
        out["clock_sweep_rerun"] = {"error": f"{type(e).__name__}: {e}", "modules": {}, "not_run": {}}
    try:            # and the tests of the files the day's commits changed (R-261220-11)
        out["touched_rerun"] = touched_rerun(day, tuple((out["clock_sweep_rerun"].get("modules") or {})))
    except Exception as e:
        out["touched_rerun"] = {"error": f"{type(e).__name__}: {e}", "modules": {}, "not_run": {}}
    return out


# THE TESTS RUN WHILE THE BOX STILL HAS THE MEMORY (R-261226-10; Jack 2026-12-27: "Do 1-5"). On
# 12/26 none of the day's 42 modules ran: 566 MB free, under the sweep's 600 MB floor, by the time
# the system section came round. So collect runs them before its heavy sections, tries once more at
# the end the ones refused for memory, and a refusal that stands is a section 0 flag.
# IMM_REVIEW_COMMIT_TESTS_FIRST=0 = inside the system section again, no second try.
RAM_REFUSED = "MB of RAM free"


def _commit_tests_first() -> bool:
    return os.environ.get("IMM_REVIEW_COMMIT_TESTS_FIRST", "1").strip() != "0"


def ram_refused(rr: Optional[dict]) -> List[str]:
    """The modules a re-run left out for want of memory, in the order it would have run them."""
    return [m for m, why in ((rr or {}).get("not_run") or {}).items() if RAM_REFUSED in str(why)]


def retry_ram_refused(day: date, sy: dict) -> None:
    """One more try, in place, at the modules both passes left out for want of memory."""
    secs = _touched_budget()
    touched_args = (TOUCHED_NO_CAP if secs else TOUCHED_MAX_MODULES, secs or TOUCHED_BUDGET_S, True)
    for key, args in (("clock_sweep_rerun", ()), ("touched_rerun", touched_args)):
        old = sy.get(key)
        mods = ram_refused(old)
        if key == "touched_rerun":      # one the sweep's own retry just ran is not run twice
            ran = (sy.get("clock_sweep_rerun") or {}).get("modules") or {}
            for m in [m for m in mods if m in ran]:
                mods.remove(m)
                old["not_run"].pop(m)
        if not mods:
            continue
        try:
            new = _bomb_rerun_run(day, mods, *args)
        except Exception as e:      # the first pass's refusal stands
            old["retry_error"] = f"{type(e).__name__}: {e}"[:300]
            continue
        kept = {m: why for m, why in old["not_run"].items() if m not in mods}
        sy[key] = dict(new, modules={**(old.get("modules") or {}), **(new.get("modules") or {})},
                       not_run={**kept, **(new.get("not_run") or {})}, retried=len(mods))


def touched_not_run_flags(day: date, rr: Optional[dict]) -> List[dict]:
    """A section 0 flag when the day's tests did not run for want of memory: silence is not green."""
    mods = ram_refused(rr)
    if not mods:
        return []
    ran = len((rr or {}).get("modules") or {})
    return [_flag(f"ops:commit-tests-not-run-{day.isoformat()}", "ops", "P2",
                  f"{len(mods)} of {ran + len(mods)} test modules of the day's commits did not run: too little memory",
                  "Nothing says whether main is green for these files. Run them by name, one at a time, when the box "
                  "has the memory; look at what held it.",
                  [f"{str((rr or {}).get('at') or '?')[:16]} UTC: {rr['not_run'][mods[0]]}"
                   + (" (after a second try)" if (rr or {}).get("retried") else ""),
                   _one_line(", ".join(mods), 400)])]


def touched_flags(rr: Optional[dict]) -> List[dict]:
    """A section 0 flag for each module of the day's changed files that fails at main."""
    out = []
    for m, x in sorted(((rr or {}).get("modules") or {}).items()):
        failed = x.get("failed") or []
        if x.get("rc") == 0 or not (failed or isinstance(x.get("rc"), int)):
            continue                    # green, or no result (a timeout): section 6 says which
        out.append(_flag(f"tests:red-on-main-{_slug(m)}", "bug", "P2",
                         f"{m} fails on main after the day's commits ({len(failed) or 'no named'} test(s))",
                         "A plain run at today's date fails it, so it blocks any commit gated on its exit code, and "
                         "what it guards may be broken in the live code. Run it once more by name first (one test "
                         "can fail by chance), then fix it or name the commit that broke it.",
                         [f"{str((rr or {}).get('at') or '?')[:16]} UTC on main {(rr or {}).get('sha') or '?'}: "
                          f"rc {x.get('rc')}, {x.get('ran')} tests"] + [_one_line(str(f), 200) for f in failed[:5]]))
    return out


def _touched_line(rr: Optional[dict]) -> str:
    """Section 6's line on the tests of the day's changed files (touched_rerun)."""
    if not isinstance(rr, dict) or not rr:
        return ""
    head = "Tests of the files the day's commits changed (R-261220-11, each module by name at main, today's date): "
    if rr.get("off"):
        return head + "OFF (IMM_REVIEW_RERUN_TOUCHED=0)."
    mods, skipped = rr.get("modules") or {}, rr.get("not_run") or {}
    cut = [m for m, x in mods.items() if x.get("rc") == BUDGET_CUT]

    def one(m: str, x: dict) -> str:
        if m not in cut:
            return f"{m} rc {x.get('rc')} ({x.get('ran')} tests, {_f(x.get('secs')):.0f} s)"
        need = x.get("known_secs")
        return (f"{m} {BUDGET_CUT} after {_f(x.get('given_secs')):.0f} s, no result ("
                + (f"its last green run took {need:.0f} s" if need is not None else "never timed") + ")")

    parts = [one(m, x) for m, x in sorted(mods.items())]
    parts += [f"{m} NOT RUN ({why})" for m, why in sorted(skipped.items())]
    tally = (f"ran {len(mods) - len(cut)} of {len(mods) + len(skipped)} touched modules, {len(cut)} cut by the budget, "
             f"{len(skipped)} never reached. " if mods or skipped else "")
    return (head + tally + (f"At {str(rr.get('at') or '?')[:16]} UTC on {rr.get('sha') or '?'}: " if mods else "")
            + ("; ".join(parts) or "nothing ran")
            + (f"; the run failed ({rr['error']})" if rr.get("error") else "") + ".")


def _rerun_of(rerun: Optional[dict], tid: str) -> Tuple[Optional[bool], str]:
    """(green?, what the re-run saw) for one test id: True = its module ran rc 0, False = it did
    not, None = no re-run of it (no line)."""
    if not isinstance(rerun, dict) or rerun.get("off"):
        return None, ""
    mod = tid.split(".")[0]
    at, sha = str(rerun.get("at") or "?")[:16], rerun.get("sha") or "?"
    m = (rerun.get("modules") or {}).get(mod)
    if isinstance(m, dict):
        if m.get("rc") == 0:
            return True, f"green on a re-run at {at} UTC (main {sha}): {mod} rc 0, {m.get('ran')} tests"
        failed = m.get("failed") or []
        mine = any(f == tid or tid.startswith(f + ".") for f in failed)
        return False, (f"re-run at {at} UTC (main {sha}): {mod} rc {m.get('rc')}, "
                       + ("this test failed again" if mine else
                          f"this test is not among its {len(failed)} failure(s)" if failed else
                          "no test result (a timeout or a crash)"))
    why = (rerun.get("not_run") or {}).get(mod)
    return (False, f"not re-run this morning: {why}") if why else (None, "")


# WHICH BOMBS ARE NEW (R-261227-08, asked for since R-261220-12; standing approval S1). The flag
# said the sweep saw a test fail twice, never whether the list had changed. On 12/21 five new
# bombs were the day-old fix of three that left in the same run and the pack printed six either
# way; on 12/28 two new ones took three calls to tell from stale flags. The sweep keeps one row a
# run beside its report, so each flag now says whether its test is new in this sweep or since
# which sweep it has been listed, which tests left the list, and which commits on main since the
# swept sha touch the test's files. A row with under half the report's modules is a run by hand
# on a few modules: it is no list to compare with.
def bomb_history(rep: dict, rows: Optional[List[dict]] = None) -> dict:
    """{"prev": the run id of the sweep before the report's, or None, "since": {test: (the run id
    it has been listed since, sweeps running)}, "left": [tests the sweep before listed and this
    one does not]}. Complete sweeps only, read from the sweep's own log."""
    out: Dict[str, Any] = {"prev": None, "since": {}, "left": []}
    if rows is None:
        try:
            rows = list(_iter_jsonl(os.path.join(MOAT_DIR, CLOCK_SWEEP_LOG)))
        except OSError:
            rows = []
    me, total = str(rep.get("run_id") or ""), _f(rep.get("modules_total"))
    if not me or rep.get("status") != "complete":
        return out
    before = sorted((r for r in rows if isinstance(r, dict) and r.get("status") == "complete"
                     and str(r.get("run_id") or "") < me and isinstance(r.get("bombs"), list)
                     and _f(r.get("modules_total")) >= total / 2.0), key=lambda r: str(r["run_id"]))
    if not before or total < _f(before[-1].get("modules_total")) / 2.0:     # the report itself is a run by hand
        return out
    out["prev"] = str(before[-1]["run_id"])
    mine = [str(x.get("test") or "") for x in rep.get("bombs") or [] if isinstance(x, dict)]
    for tid in mine:
        since, n = me, 1
        for r in reversed(before):
            if tid not in r["bombs"]:
                break
            since, n = str(r["run_id"]), n + 1
        out["since"][tid] = (since, n)
    out["left"] = sorted(t for t in before[-1]["bombs"] if t not in mine)
    return out


def _sweep_day(run_id: str) -> str:
    """20261228T030001Z -> 12-28."""
    return f"{run_id[4:6]}-{run_id[6:8]}" if len(run_id) >= 8 and run_id[:8].isdigit() else run_id


def _bomb_commits(sha: str, module: str) -> Optional[List[str]]:
    """main's commits after the swept sha that touch the test module or the module it tests,
    newest first, at most 3; None when git cannot say (no such sha here)."""
    files = [module + ".py"] + ([module[5:] + ".py"] if module.startswith("test_") else [])
    rc, text = _git("log", "-3", "--format=%h %s", f"{sha}..main", "--", *files)
    if rc != 0:
        return None
    return [_one_line(x, 110) for x in text.splitlines() if x.strip()]


def _bomb_history_lines(b: dict, hist: dict, sha: str, first: bool) -> List[str]:
    tid, out = str(b.get("test") or "?"), []
    since = (hist.get("since") or {}).get(tid)
    if since and hist.get("prev"):
        out.append(f"NEW in this sweep: the sweep of {_sweep_day(hist['prev'])} did not list it" if since[1] == 1
                   else f"listed since the sweep of {_sweep_day(since[0])}, {since[1]} sweeps running")
    if first and hist.get("left"):
        left = hist["left"]
        out.append(f"left the list since the sweep of {_sweep_day(hist['prev'])}: " + ", ".join(left[:4])
                   + (f" and {len(left) - 4} more" if len(left) > 4 else ""))
    if _f(b.get("last_pass_shift")) == 0 and 0 < _f(b.get("first_fail_shift")) <= 1:
        out.append("it fails from the first day of any shift, so no calendar date is behind it: check first for a "
                   "test that sets the shifted clock beside the box's own (git, a process's start, PowerShell), "
                   "as on 12/20, 12/26 and 12/28, before pinning anything")
    mod = str(b.get("module") or tid.split(".")[0])
    commits = _bomb_commits(sha, mod) if sha else None
    if commits:
        out.append(f"on main since the swept sha, touching {mod}: " + "; ".join(commits))
    elif commits is not None:
        out.append(f"no commit on main since the swept sha touches {mod}.py or the module it tests")
    return out


def clock_sweep_flags(day: date, rep: Optional[dict] = None, now: Optional[float] = None,
                      rerun: Optional[dict] = None) -> List[dict]:
    """Section 0 flags from the last clock-shift sweep's report (moat/clock_sweep.json). `rerun`
    (clock_sweep_rerun, this morning) drops the flag of a tripped bomb or a red-today test
    whose module is green at main now, and says what it saw on the ones that stay."""
    if os.environ.get("IMM_REVIEW_CLOCK_SWEEP", "1").strip() == "0":
        return []
    if rep is None:
        rep = _load_json(os.path.join(MOAT_DIR, CLOCK_SWEEP_FILE), None)
    if not isinstance(rep, dict) or not rep.get("run_id"):
        return []
    now = time.time() if now is None else now
    run = str(rep.get("run_id"))[:8]
    sha = str(rep.get("sha") or "")[:10]
    out: List[dict] = []
    ended = _utc_ts(rep.get("ended_at"))
    age = (now - ended) / 86400.0 if ended else None
    if age is None or age > CLOCK_SWEEP_STALE_DAYS:
        out.append(_flag("ops:clock-sweep-stale", "ops", "P2",
                         "The weekly clock-shift test sweep has not finished in "
                         + (f"{age:.0f} days" if age is not None else "any readable run"),
                         "It runs every test module by name with the box's clock moved +7, +14 and +35 days, so a "
                         "date bomb shows a week or more before it goes red. Check the task (is it registered? "
                         "its last result) and run-logs\\clock-sweep\\sweep-task.log. " + _CLOCK_SWEEP_HOW + ".",
                         [f"last report: run {rep.get('run_id')} ended {rep.get('ended_at')} ({rep.get('status')})"]))
    elif rep.get("status") != "complete":
        err = str(rep.get("error") or "").strip().splitlines()
        why = rep.get("stop_reason") or (_one_line(err[-1], 160) if err else "no reason recorded")
        out.append(_flag(f"ops:clock-sweep-{_slug(str(rep.get('status')))}-{run}", "ops", "P2",
                         f"The clock-shift test sweep of {run} {rep.get('status')}: {why}",
                         f"{rep.get('modules_done', 0)} of {rep.get('modules_total', 0)} test modules ran. A stop "
                         "between runs is the STOP file (run-logs\\clock-sweep\\STOP), free RAM under the floor for "
                         "30 min, or another test_incentive_mm run for an hour; a failure's error is in the report. "
                         + _CLOCK_SWEEP_HOW + ".",
                         [rep.get("summary") or ""]))
    hist, first = bomb_history(rep), True
    for b in rep.get("bombs") or []:
        tid = str(b.get("test") or "?")
        by = _utc_ts(b.get("trips_by"))
        days = (by - now) / 86400.0 if by is not None else None
        sev = "P1" if days is None or days <= CLOCK_BOMB_P1_DAYS else "P2"
        when = f"between {str(b.get('trips_after') or '?')[:16]} and {str(b.get('trips_by') or '?')[:16]} UTC"
        green, saw = _rerun_of(rerun, tid) if days is not None and days <= 0 else (None, "")
        if green:
            continue                    # pinned or fixed since the sweep: section 6 names it
        title = f"Date bomb: {tid} " + (f"is red now (it tripped {when})" if days is not None and days <= 0
                                        else f"goes red {when}")
        fails = ", ".join(f"+{_f(s):g}d" for s in (b.get("fails_at") or [b.get("first_fail_shift")]))
        out.append(_flag(f"tests:clock-bomb-{_slug(tid)[:40]}-{hashlib.sha1(tid.encode()).hexdigest()[:6]}",
                         "bug", sev, title,
                         f"It passes at today's date and fails once the box's clock moves past a date its test or "
                         f"code holds; the clock-shift sweep saw it fail twice (run {rep.get('run_id')} at {sha}). "
                         "If the code is right, pin the test's clock (test_incentive_mm's pin_imm_clock); if it "
                         "breaks as time passes, fix the code. Re-check: `python -m clock_sweep.sweep bisect "
                         f"{tid} {_f(b.get('last_pass_shift')):g} {_f(b.get('first_fail_shift'), 35.0):g}`.",
                         [x for x in (_one_line(b.get("detail") or "", 200),
                                      f"passes at +{_f(b.get('last_pass_shift')):g}d; fails at {fails}", saw) if x]
                         + _bomb_history_lines(b, hist, str(rep.get("sha") or ""), first)))
        first = False
    red_all = rep.get("red_today") or []
    seen_red = [(x, *_rerun_of(rerun, str(x.get("test") or ""))) for x in red_all]
    red = [x for x, green, _saw in seen_red if not green]
    red_saw = list(dict.fromkeys(saw for _x, green, saw in seen_red if saw and not green))
    if red:
        out.append(_flag(f"tests:red-on-main-{run}", "bug", "P2",
                         f"{len(red)} test(s) fail on main at today's date (the clock-shift sweep's plain runs, {run})",
                         "A plain run (no harness, today's date) fails these, so they block any commit gated on "
                         "their module's exit code. Each needs an owner: fix it, or name the commit that broke it."
                         + (f" {len(red_all) - len(red)} more the sweep called red are green on this morning's "
                            "re-run and are left out." if len(red_all) > len(red) else ""),
                         red_saw[:2] + [_one_line(f"{x.get('test')}: {x.get('detail') or ''}", 200) for x in red]))
    return out


def sec_flags(day: date, ev: dict) -> dict:
    sy = ev.get("system") or {}
    raw = sy.get("incidents_raw") or {}
    lines = [tuple(x) for x in raw.get("lines") or []]
    starts = raw.get("starts") or []
    flags: List[dict] = []
    flags += halt_flags(day, lines)
    flags += switch_flags(day, lines, starts)
    flags += list_flags(day, lines)
    hits = fixture_rows(day)
    flags += fixture_flags(day, hits)
    flags += memory_incident_flags(day, memory_notes(day))
    flags += code_flags(sy.get("git") or {})
    flags += book_flags(day, ev)           # section 1b: the tie-out, unmapped strategy keys, dark strategies
    flags += registry_flags(day, ev)       # section 12: a size step judged inside a cluster, or below zero
    flags += loss_case_flags(day, ev)      # section 3d: every loss pattern and the day's largest lone cases
    flags += limits_audit_flags(day, ev.get("limits_audit") or {}, sy.get("tasks") or {})   # 6b
    flags += risk_daemon_flags(day, ev.get("risk_daemon") or {}, sy.get("tasks") or {})     # 6e
    flags += payout_floor_flags(day, ev.get("payout_floor") or {}, sy.get("tasks") or {})   # 6f
    try:                                             # 6c: each email that still needs action
        flags += email_flags(day, ev.get("email"))
    except Exception as x:              # noqa: BLE001 -- one bad pass never costs section 0 its other flags
        flags.append(_flag("ops:email-pass-failed", "ops", "P2", "The day's email flags failed to build",
                           _EMAIL.sub("<account>", f"{type(x).__name__}: {x}")[:300], []))
    try:                                             # the weekly clock-shift test sweep
        flags += clock_sweep_flags(day, rerun=sy.get("clock_sweep_rerun"))
    except Exception as x:              # noqa: BLE001
        flags.append(_flag("ops:clock-sweep-read-failed", "ops", "P2",
                           "The clock-shift sweep's report could not be read",
                           f"{type(x).__name__}: {x}"[:300], []))
    flags += touched_flags(sy.get("touched_rerun"))      # the tests of the day's changed files
    flags += touched_not_run_flags(day, sy.get("touched_rerun"))
    order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    flags.sort(key=lambda f: (order.get(f["severity"], 9), f["kind"] != "incident"))
    return {"flags": flags, "fixture_hits": hits, "incident_lines": len(lines),
            "uncommitted": (sy.get("git") or {}).get("uncommitted_code") or {}}


def _ev_flags(ev: dict, a) -> None:
    fl = ev.get("flags")
    if fl is None:
        return
    a("\n## 0. Flags the review must raise (found by rule, not by judgment)")
    if fl.get("error"):
        a(f"FAILED: {fl['error']} -- a finding of kind review.")
        return
    flags = fl.get("flags") or []
    if not flags:
        a("None: no switch flip, HALT file, wave-list collapse, test rows in the live sinks, incident note, "
          "uncommitted code or clock-shift sweep finding.")
        return
    a("Every flag below gets a finding in findings.json under EXACTLY its fingerprint (an FYI, a decision, or a "
      "closure saying why it is not one). The email lists every flag and marks the ones the review did not raise.")
    for f in flags:
        a(f"- **{f['severity']} {f['title']}** (fingerprint `{f['fingerprint']}`). {f['detail']}")
        for e in f.get("evidence") or []:
            a(f"  - {e}")
    uc = fl.get("uncommitted") or {}
    if uc.get("files"):
        a("")
        a("| Uncommitted file | Kind | +/- | Last saved |")
        a("|---|---|---:|---:|")
        for r in uc["files"][:40]:
            age = "?" if r.get("age_h") is None else f"{r['age_h']:.0f}h ago"
            a(f"| {r['path']} | {r['kind']} | +{r['add']}/-{r['del']} | {age} |")
        if uc.get("n", 0) > 40:
            a(f"| and {uc['n'] - 40} more | | | |")


def _la_bot_cell(bt: Optional[dict]) -> str:
    """R-261211-07 (Jack 2026-12-13: "Make the limits audit print the bot's own size
    (R-261211-07): yes"): a size breach's "bot's size": the size its list gave when the bot
    placed the side's orders, and the list's last write (imm_limits_audit.bot_size_of)."""
    if not bt:
        return ""

    def n(x) -> str:
        return "?" if x is None else f"{_f(x):,.0f}"
    wts = _ts_of(bt.get("written"))
    at = f"{et_str(wts, '%H:%M')} ET" if wts is not None else ""
    frm = bt.get("from")
    if frm == "before the write":
        return f"{n(bt.get('bot_size'))} before the list's {at} write (now {n(bt.get('cap'))})"
    if frm == "unknown":
        return f"? (list written {at}, nothing before it on file)"
    return f"{n(bt.get('bot_size'))}, the list now" + (f" (written {at})" if at else "")


def _la_usd_cell(b: dict) -> str:
    if b.get("usd") is None:
        return ""
    return usd0(b["usd"], False) + (f" ({usd0(b['cap_usd'], False)})" if b.get("cap_usd") else "")


def _ev_limits_audit(ev: dict, a) -> None:
    # 6b. the independent limits audit (sec_limits_audit; its flags are in section 0)
    la = ev.get("limits_audit")
    if la is None:
        return
    a("\n## 6b. Limits audit (imm_limits_audit.py: read-only, outside the bot, every 5 min)")
    if la.get("error"):
        a(f"- ERROR: {la['error']}")
        return
    if not la.get("live"):
        a("Not live: no rows or state in run-logs/incentive-mm/limits_audit.")
        return
    a("It emails a breach it sees on two runs 2+ min apart, and 6 failed runs in a row, when they happen. "
      "This is the record, and the one thing it cannot email: that it stopped (flag ops:limits-audit-stopped). "
      "Task exits: 0 clean, 1 a confirmed breach open, 3 a failed run, so section 6 lists it as failing while "
      "either holds.")
    since, s = la.get("since"), la.get("from")
    if s is None or la.get("to") is None or la["to"] <= s:
        a(f"Not running in the day: it went live {et_str(since)} ET.")
    else:
        live = " (its go-live)" if since is not None and abs(since - s) < 1 else ""
        a(f"Runs in the day: {la.get('runs')} of ~{la.get('expected')} expected (every "
          f"{LIMITS_AUDIT_EVERY_MIN:.0f} min from {et_str(s)} ET{live} to {et_str(la['to'])} ET); "
          f"ok {la.get('ok')}, failed {la.get('failed')}"
          + (" (" + "; ".join(f"{k} x{n}" for k, n in (la.get("failed_kinds") or {}).items()) + ")"
             if la.get("failed_kinds") else "")
          + f"; longest gap {la.get('longest_gap_min')} min.")
        for g in la.get("gaps") or []:
            a(f"- gap {et_str(g['from'])} -> {et_str(g['to'])} ET: {g['min']} min with no run")
            if "record" in g:      # the audit's run record (R-261206-03)
                a(f"  - run record: {_la_gap_record_text(g['record'])}")
    br = la.get("by_rule") or {}
    a(f"Breaches: {la.get('breach_keys') or 0} distinct on {la.get('breach_runs') or 0} runs"
      + (" (breach-runs by rule: " + ", ".join(f"{k} {v}" for k, v in br.items()) + ")" if br else "")
      + f"; confirmed and emailed: {la.get('confirmed_n') or 0}.")
    if la.get("breaches"):
        a("")
        a("| Breach (rule / ticker / side) | Runs | First ET | Last ET | $ resting (market $ cap) | Class | "
          "Bot's size (list write) | Detail |")
        a("|---|---:|---:|---:|---:|---|---|---|")
        for b in la["breaches"]:
            a(f"| {_cell(b['key'].replace('|', ' / '), 90)} | {b['runs']} | {et_str(b['first'])} | "
              f"{et_str(b.get('last'))} | {_la_usd_cell(b)} | {b.get('cls') or ''} | "
              f"{_cell(_la_bot_cell(b.get('bot')), 70)} | {_cell(b.get('detail'), 140)} |")
        if (la.get("breach_keys") or 0) > len(la["breaches"]):
            a(f"| and {la['breach_keys'] - len(la['breaches'])} more | | | | | | | |")
        if la.get("classes"):
            a("By class, every breach of the day (a reading aid, not a ruling; R-261217-13): "
              + "; ".join(f"{k} {v['n']} ({usd0(v['usd'], False)} resting)" for k, v in
                          sorted(la["classes"].items(), key=lambda x: -x[1]["n"]))
              + ". Unit mismatch: over a cap counted in contracts, under the market's $ cap. Duplicate lot: two "
                "resting lots of one size on the side. Overage: neither.")
    for c in la.get("confirmed") or []:
        rcs = "/".join(str(x) for x in c.get("alert_rcs") or []) or "none (no --alert)"
        cls = (f" [{c['cls']}; {_la_usd_cell(c)}" + (f"; bot's size {_la_bot_cell(c['bot'])}" if c.get("bot") else "")
               + f"; held {_f(c.get('pos')):g}]" if c.get("cls") else "")
        a(f"- CONFIRMED {c['key']} at {et_str(c['at'])} ET (email exit {rcs}){cls}: {_cell(c.get('detail'), 160)}")
    for b in la.get("blind_alerts") or []:
        a(f"- BLIND ALERT at {et_str(b['at'])} ET (email exit {b.get('rc')}): {_cell(b.get('err'), 160)}")
    if la.get("warn_count") is not None or la.get("warn_peak"):
        a(f"Warnings (not breaches: a position over a cut cap with only closes resting, and the like): "
          f"{la.get('warn_count')} at the day's last clean run, peak {la.get('warn_peak')}.")
        for w in la.get("warns") or []:
            a(f"- {w.get('ticker')} [{w.get('side')}] {w.get('rule')}: {_cell(w.get('detail'), 120)}")
    uf = la.get("unwind_full") or {}
    if uf:
        a("Wave unwind at full size, as the running bot has it: "
          + (f"under {_f(uf.get('c')):g}c" if _f(uf.get("c")) > 0 else "off") + f" ({uf.get('how')}).")
    rt = la.get("retention") or {}
    if rt:
        pl = rt.get("last") or {}
        if not pl:
            how = "no prune recorded yet"
        elif not pl.get("keep_days"):
            how = f"pruning OFF (keep everything; set {pl.get('day')})"
        else:
            how = (f"kept {pl['keep_days']} days, pruned once a UTC day; last prune {pl.get('day')}: deleted "
                   f"{len(pl.get('deleted') or [])} file(s), {int(_f(pl.get('bytes'))):,} bytes"
                   + (f", {len(pl['errors'])} FAILED" if pl.get("errors") else ""))
        a(f"Retention: {rt.get('files')} day files on file ({rt.get('mb')} MB), oldest {rt.get('oldest_day')}; {how}.")
        for x in rt.get("pruned_in_day") or []:
            if x.get("action") == "delete":
                a(f"- pruned {x.get('file')}: {x.get('rows')} rows, {x.get('confirmed_n')} breach(es) confirmed "
                  f"that day, {int(_f(x.get('bytes'))):,} bytes (its summary stays in limits_audit/pruned.jsonl)")
            else:
                a(f"- prune {x.get('action')} {x.get('file')}: {_cell(x.get('err'), 160)}")
    oc = la.get("open_confirmed_now") or []
    a(f"Now ({et_str(la.get('now'))} ET, when this pack was built): last run "
      + (f"{la['last_run_ago_min']:.0f} min ago ({et_str(la.get('last_run'))} ET)"
         if la.get("last_run_ago_min") is not None else "never recorded")
      + (f", last clean run {la['last_ok_ago_min']:.0f} min ago" if la.get("last_ok_ago_min") is not None else "")
      + f"; failed runs in a row {la.get('fail_streak_now')}; open breaches {la.get('open_now')}, "
      + f"{len(oc)} of them confirmed" + (":" if oc else "."))
    for x in oc:
        a(f"- OPEN {x['key']} since {et_str(x.get('since'))} ET"
          + ("" if x.get("alerted") else " (NOT emailed yet)") + f": {_cell(x.get('detail'), 160)}")


_EMAIL_FYI_NAMES = (("kalshi-trade", "Kalshi trade confirmations"), ("kalshi-fyi", "Kalshi notices"),
                    ("github-fyi", "GitHub"), ("monitor-fyi", "the outside monitor (cron-job.org)"),
                    ("text-in", "texts from your phone (the sms inbox answers them)"))


def _ev_email(ev: dict, a) -> None:
    # 6c. the day's email (sec_email; its flags are in section 0)
    em = ev.get("email")
    if em is None:
        return
    a("\n## 6c. Email: what still needs action (the day's inbox)")
    if em.get("error"):
        a(f"FAILED: {em['error']}. The inbox was not read, so nothing in it is flagged today "
          "(flag ops:email-pass-failed).")
        return
    rd = em.get("read") or {}
    a(f"Read {rd.get('day', 0)} messages received in the day and {rd.get('after', 0)} since, up to "
      f"{et_str(em.get('now'))} ET, in the account the box's alerts go to (your inbox): read-only, headers only, "
      "nothing marked read." + (f" CAPPED at {EMAIL_MAX_MSGS} messages." if em.get("capped") else ""))
    a(f"In the day: {em.get('box_n', 0)} alerts from the box ({em.get('box_out_unread', 0)} of them out of the "
      f"inbox unread), {em.get('ext_n', 0)} from GitHub, Kalshi and cron-job.org, "
      f"{em.get('texts_out', 0)} texts to your phone, {em.get('texts_in', 0)} from it; of those "
      f"{em.get('inbox', 0)} still in the inbox, {em.get('unread', 0)} unread. The box's alerts "
      "are judged by the state behind them where it is kept, else by whether they keep firing; the system's "
      "mail from outside by its kind, and by whether it is still in the inbox unanswered (archived counts as handled). "
      "Personal mail is left out (Jack 2026-12-13).")
    needs = em.get("needs") or []
    if needs:
        a("")
        a("**Still needs action** (each is a section 0 flag under its fingerprint):")
        a("| Sev | What | Sent | ET | Still open? | Who acts | To do |")
        a("|---|---|---:|---|---|---|---|")
        for x in needs[:EMAIL_SHOW]:
            a(f"| {x['sev']} | {_cell(x['what'], 90)} | {x['sent']} | {x['when']} | {_cell(x['status'], 160)} | "
              f"{x['who']} | {_cell(x['do'], 120)} |")
        if len(needs) > EMAIL_SHOW:
            a(f"| | and {len(needs) - EMAIL_SHOW} more | | | | | |")
        for x in needs[:EMAIL_SHOW]:
            if x.get("priced"):
                a(f"\nWhat {x['fp']} names is worth (MODELLED, the hourly scans):")
                for p in x["priced"]:
                    a(f"- {_cell(p, 260)}")
    else:
        a("")
        a("**Nothing in the day's email still needs action.**")
    rest = [b for b in em.get("box") or [] if not (b["open"] and b["sev"])]
    if rest:
        a("")
        a("The box's other alerts (cleared, waiting on a publisher, gone quiet, or reports):")
        a("| Alert | Sent | ET | Status |")
        a("|---|---:|---|---|")
        for b in rest[:EMAIL_SHOW]:
            a(f"| {_cell(b['subject'], 90)} | {_sent_txt(b)}"
              + f" | {_span([b['first'], b['last']])} | {_cell(b['status'], 120)} |")
        if len(rest) > EMAIL_SHOW:
            a(f"| and {len(rest) - EMAIL_SHOW} more kinds | | | |")
    done = [t for t in em.get("ext") or [] if not t["open"]]
    if done:
        a("")
        a("From GitHub, Kalshi and cron-job.org, handled (archived or answered): " + "; ".join(
            f"{_cell(t['from'], 30)}: {_cell(t['subject'], 70)} ({t['state']})" for t in done[:10])
          + (f"; and {len(done) - 10} more" if len(done) > 10 else ""))
    fyi = em.get("fyi") or {}
    lines = []
    for k, name in _EMAIL_FYI_NAMES:
        c = fyi.get(k) or {}
        if c:
            top = ", ".join(f"{_cell(n, 30)} {v}" for n, v in sorted(c.items(), key=lambda x: (-x[1], x[0]))[:5])
            lines.append(f"- {name}: {sum(c.values())} ({top}" + (", ..." if len(c) > 5 else "") + ")")
    if lines:
        a("")
        a("From GitHub, Kalshi, cron-job.org and your phone, FYI only:")
        for ln in lines:
            a(ln)


# ---------------------------------------------------------------------------
# 6d. The cheap-side books: far-dated series for Jack's OK (Jack 2026-12-06)
# ---------------------------------------------------------------------------
# Jack 2026-12-06: "bring 'cheap book suggestions for you to approve' into the
# daily review email so its centralized". The daily check (task KL cheap-report,
# 08:30 ET: cheap_scan.py --discover) writes run-logs/cheap-scan/discover.json:
# the series outside the cheap-side list where a 1-2c rung would pay, each with
# a headless Claude's timing call. This section reads it, as the cheap-side
# email did until 12/06, beside series.json (Jack's approvals and rejections):
# - a series he approved or rejected since the check is dropped, and counted;
# - a series is NEW until one review email has shown it: after a real send,
#   send_imm_review marks the shown series emailed in series.json
#   (mark_cheap_emailed, cheap_scan.mark_emailed's write), so the next check
#   carries the mark;
# - the timing check's sudden / soon calls are left out of the list, named
#   once, in the email that first has them (cheap_scan.discover_split).
# Importing cheap_scan imports the bot, so its timing labels are mirrored here;
# a test in test_send_cheap_report.py holds them equal. The email shows the
# series in their own block under the decisions, never as one of the 3 cards;
# approving stays Jack's call ("approve <series> for the cheap-side books").
# The check runs at 08:30 ET, so the 04:30 review reads it ~20 hours later.
# IMM_REVIEW_CHEAP=0 turns the section off.

CHEAP_TIMING_LABELS = ("scheduled", "slow", "sudden", "soon")     # = cheap_scan.TIMING_LABELS
CHEAP_TIMING_PASS = ("scheduled", "slow")                        # = cheap_scan.TIMING_PASS
CHEAP_STALE_HOURS = 26.0         # the check runs once a day; older than this, it missed a run
CHEAP_WAITING_SHOW = 10          # the waiting series listed (the biggest $/day first)
CHEAP_KEEP = ("series", "title", "category", "first_seen", "n_list", "yours", "bot_more", "usd_day", "risk",
              "proj", "horizon_min", "horizon_max", "program_end", "early", "timing", "timing_why", "timing_err")
CHEAP_TOP_KEEP = ("ticker", "sub", "side", "px", "size", "share", "usd_day")


def cheap_dir() -> str:
    return os.path.join(RUN_LOGS, "cheap-scan")


def sec_cheap_approvals(day: date) -> dict:
    """6d. The far-dated series waiting for Jack's OK for the cheap-side books:
    the daily check's discover.json, split as cheap_scan.discover_split splits
    it, with NEW and decided read from series.json now. `mark` is what a real
    send marks emailed. A missing discover.json is `missing`, not an error."""
    d = cheap_dir()
    path = os.path.join(d, "discover.json")
    now = time.time()
    out: dict = {"path": path, "now": now}
    try:
        with open(path, encoding="utf-8") as fh:
            disc = json.load(fh)
    except FileNotFoundError:
        out["missing"] = True
        return out
    if not isinstance(disc, dict):
        raise ValueError("discover.json is not a JSON object")
    st = _load_json(os.path.join(d, "series.json"), None)
    st_ok = isinstance(st, dict)
    if not st_ok:
        out["series_unreadable"] = True    # NEW falls back to the check's own flag
        st = {}

    def part(k) -> dict:
        v = st.get(k)
        return v if isinstance(v, dict) else {}

    approved, rejected, seen = part("approved"), part("rejected"), part("seen")
    try:
        at = datetime.fromisoformat(str(disc.get("at")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        at = None
    out.update(at=at, age_h=round((now - at) / 3600.0, 1) if at is not None else None,
               books=int(_f(disc.get("books"))), watching=len(disc.get("watching") or []),
               bar=_f(disc.get("bar"), 1.1), max_usd=_f(disc.get("max_usd"), 100.0),
               timing_cost=_f(disc.get("timing_cost_usd")))
    out["stale"] = at is None or out["age_h"] > CHEAP_STALE_HOURS
    new, waiting, out_new, out_seen, decided = [], [], [], [], []
    for c in disc.get("candidates") or []:
        if not isinstance(c, dict) or not c.get("series"):
            continue
        s = str(c["series"])
        if s in approved or s in rejected:
            decided.append(s)
            continue
        e = seen.get(s)
        is_new = not (e.get("emailed") if isinstance(e, dict) else None) if st_ok else bool(c.get("new"))
        row = {k: c.get(k) for k in CHEAP_KEEP}
        row["top"] = [{k: m.get(k) for k in CHEAP_TOP_KEEP} for m in (c.get("top") or [])[:3] if isinstance(m, dict)]
        if c.get("timing") in CHEAP_TIMING_LABELS and c["timing"] not in CHEAP_TIMING_PASS:
            if is_new:
                out_new.append(row)        # named once; an emailed left-out is not shown again
            else:
                out_seen.append(s)
        elif is_new:
            new.append(row)
        else:
            waiting.append(row)
    for L in (new, waiting, out_new):
        L.sort(key=lambda r: -_f(r.get("usd_day")))
    out.update(new=new, waiting=waiting[:CHEAP_WAITING_SHOW], n_waiting=len(waiting), out_new=out_new,
               out_seen=sorted(out_seen), decided=sorted(decided), mark=[r["series"] for r in new + out_new])
    return out


def mark_cheap_emailed(series, day: str) -> str:
    """After a real send of the review email: the series it showed NEW are NEW
    no more (cheap_scan.mark_emailed's write: importing cheap_scan imports the
    bot). An unreadable series.json is left as it is. Returns a log line."""
    series = [s for s in series or [] if s]
    if not series:
        return "cheap-side series: none new to mark"
    path = os.path.join(cheap_dir(), "series.json")
    try:
        with open(path, encoding="utf-8") as fh:
            st = json.load(fh)
    except FileNotFoundError:
        st = {}
    except (OSError, ValueError) as e:
        return f"! cheap-side series NOT marked emailed: {path} unreadable ({e!r}); nothing written over it"
    if not isinstance(st, dict):
        return f"! cheap-side series NOT marked emailed: {path} is not a JSON object; nothing written over it"
    for k in ("approved", "rejected", "seen"):
        if not isinstance(st.get(k), dict):
            st[k] = {}
    for s in series:
        e = st["seen"].setdefault(s, {"first_seen": day})
        if isinstance(e, dict):
            e.setdefault("emailed", day)
    _write_json(path, st)
    return f"cheap-side series marked emailed {day}: {', '.join(series)}"


def _cheap_horizon(c: dict) -> str:
    lo, hi = str(c.get("horizon_min") or "")[:10], str(c.get("horizon_max") or "")[:10]
    return lo + (f" to {hi}" if hi and hi != lo else "")


def _ev_risk_daemon(ev: dict, a) -> None:
    # 6e. the risk daemon's day (sec_risk_daemon; its flags are in section 0)
    rd = ev.get("risk_daemon")
    if rd is None:
        return
    live = rd.get("live_from") is not None
    a("\n## 6e. Risk daemon (risk_daemon.py, task \"KL risk-daemon\": "
      + ("WARNING EMAILS" if live else "SHADOW") + ", every 5 min)")
    if rd.get("error"):
        a(f"- ERROR: {rd['error']}")
        return
    if not rd.get("live"):
        a("Not live: no shadow lines in run-logs/risk.")
        return
    if live:
        em = rd.get("emails") or {}
        a("The north star's guard outside the bot (R2). Warnings only (Jack 12/11): it never cancels or halts. "
          "It emails its WARN, TRIP, venue alert and BLIND warnings to the alert inbox (live from "
          f"{et_str(rd['live_from'])} ET; before that, in shadow, it only logged them). A trip needs two reads "
          f"30+ s apart. Lines since {et_str(rd.get('since'))} ET.")
        a(f"Emails in the day: {em.get('sent', 0)} sent ({em.get('sent_items', 0)} item(s)), "
          f"{em.get('failed', 0)} failed"
          + (" (" + "; ".join(f"{k} x{n}" for k, n in (em.get("why") or {}).items()) + ")" if em.get("why") else "")
          + f", {em.get('off', 0)} off"
          + (" (" + "; ".join(f"{k} x{n}" for k, n in (em.get("off_why") or {}).items()) + ")"
             if em.get("off_why") else "") + ".")
        for x in em.get("subjects") or []:
            a(f"- sent {et_str(x['at'], '%H:%M')} ET: {_cell(x['subject'], 140)}")
    else:
        a("The north star's guard outside the bot (R2). Warnings only (Jack 12/11): it never cancels or halts. "
          "In shadow it sends nothing: it logs the WARN and TRIP emails it would send. A trip needs two reads "
          f"30+ s apart. Shadow lines since {et_str(rd.get('since'))} ET.")
    s = rd.get("from")
    if s is None or rd.get("to") is None or rd["to"] <= s:
        a("Not reading in the day.")
    else:
        kr = rd.get("key_reads") or {}
        a(f"Reads in the day: {rd.get('reads')} of ~{rd.get('expected')} expected ({et_str(s)} -> "
          f"{et_str(rd['to'])} ET); on its own key {kr.get('ok', 0)}"
          + ("" if set(kr) <= {"ok"} else " (" + ", ".join(f"{k} {n}" for k, n in kr.items() if k != "ok") + ")")
          + f"; failed {rd.get('failed')}"
          + (" (" + "; ".join(f"{k} x{n}" for k, n in (rd.get("failed_kinds") or {}).items()) + ")"
             if rd.get("failed_kinds") else "")
          + f"; longest gap {rd.get('longest_gap_min')} min; peak RAM {rd.get('rss_max_mb')} MB.")
        for g in rd.get("gaps") or []:
            a(f"- gap {et_str(g['from'])} -> {et_str(g['to'])} ET: {g['min']} min with no read")
    if rd.get("limits"):
        a("")
        a("| Limit | Warn | Trip | Day's worst read (key, ET) | Reads ok / warn / trip |")
        a("|---|---:|---:|---|---:|")
        for x in rd["limits"]:
            n, lm, st = x["name"], x.get("limit") or x["name"], x.get("states") or {}
            xc = lm.startswith("7_") and x.get("max_usd") is not None
            fmt = (lambda v: f"{v:.2f}x cap") if xc else (lambda v, _n=lm: _rd_fmt(_n, v))
            worst = fmt(x["max"]) if x.get("max") is not None else "n/a"
            bits = ([f"${_f(x['max_usd']):,.0f} loss"] if xc else []) \
                + ([_cell(x["max_key"], 40)] if x.get("max_key")
                   and (n == lm or n.endswith(":" + _RD_LADDER_VIEW)) else []) \
                + ([et_str(x["max_at"], "%H:%M")] if x.get("max_at") else [])
            if bits:
                worst += " (" + ", ".join(bits) + ")"
            label = _RD_NAMES.get(lm, lm) + (f": {n.split(':', 1)[1]} (its own lines)" if n != lm else
                                             (": every other event" if lm.startswith("6_") and any(
                                                 y.get("limit") == lm and y["name"] != lm for y in rd["limits"])
                                              else ""))
            other = {k: v for k, v in st.items() if k not in ("ok", "warn", "trip_pending", "trip")}
            states = (f"{st.get('ok', 0)} / {st.get('warn', 0)} / {st.get('trip_pending', 0) + st.get('trip', 0)}"
                      + "".join(f", {k} {v}" for k, v in other.items())) if n == lm else "(above)"
            a(f"| {label} | {fmt(x['warn']) if x.get('warn') is not None else '-'} | "
              f"{fmt(x['trip']) if x.get('trip') is not None else 'alert'} | {worst} | {states} |")
        a("")
    acts = rd.get("actions") or []
    if acts:
        a(f"**TRIP emails {'sent' if live else 'it would have sent'} ({rd.get('actions_n')}):** each one is flag "
          "incident:risk-daemon-would-act for a verdict.")
        for x in acts:
            a(f"- {x['limit']}: {_cell(x['what'], 160)} (first {et_str(x['first'])} ET, {x['reads']} read(s))")
    else:
        a("**TRIP emails:** none (no limit crossed its trip line on two reads).")
    wm = rd.get("warn_emails") or []
    if wm:
        a(f"WARN emails {'sent' if live else 'it would have sent'}: {len(wm)} ("
          + "; ".join(f"{x['limit']} {et_str(x['at'], '%H:%M')}: "
                      f"{_cell(_rd_warn_what(x['what']), 60)}"
                      for x in wm[:6]) + ")")
    for x in rd.get("other") or []:
        a(f"- {et_str(x['at'])} ET: {_cell(x['what'], 160)}")
    a(f"Now ({et_str(rd.get('now'))} ET, when this pack was built): last read "
      + (f"{rd['last_read_ago_min']:.0f} min ago" if rd.get("last_read_ago_min") is not None else "never recorded")
      + f", key {rd.get('key_now')}"
      + (f", blind or keyless: {', '.join(rd['blind_now'])}" if rd.get("blind_now") else "")
      + (f", last read FAILED: {_cell(rd.get('error_now'), 120)}" if rd.get("error_now") else "") + ".")


def _ev_payout_floor(ev: dict, a) -> None:
    # 6f. the payout-floor watch (sec_payout_floor; its flags are in section 0)
    pf = ev.get("payout_floor")
    if pf is None:
        return
    a("\n## 6f. Payout-floor watch (payout_floor_watch.py, task \"KL payout-floor watch\", daily)")
    if pf.get("error"):
        a(f"- ERROR: {pf['error']}")
        return
    if not pf.get("live"):
        a("Not live: no payout_floor_status.json in the IMM run-logs.")
        return
    a("Kalshi's liquidity payout minimum is $1.00 a market-period until the switch; Kalshi told Jack it "
      f"becomes $0.01, date unknown. Status **{pf.get('status')}**"
      + (f" since {pf['since']}" if pf.get("since") else "")
      + f"; last run {pf.get('updated')}" + (f" ({pf['age_h']:g} h before this pack)" if pf.get("age_h") is not None
                                             else "")
      + f"; rewards ledger through {pf.get('ledger_through') or 'n/a'}"
      + (" (stale: the credits check reads no newer credit)" if pf.get("ledger_stale") else "")
      + f". The switch plan: {pf.get('plan') or PAYOUT_FLOOR_PLAN}.")
    for f in pf.get("findings") or []:
        a(f"- {f.get('check')}: {_cell(f.get('title'), 160)} (first {f.get('first_seen')})")
    if pf.get("blind_checks"):
        a("- blind: " + "; ".join(f"{c} ({_cell((pf.get('last_errors') or {}).get(c), 100)})"
                                  for c in pf["blind_checks"]))


def _ev_cheap(ev: dict, a) -> None:
    # 6d. the cheap-side books' series for Jack's OK (sec_cheap_approvals)
    ca = ev.get("cheap")
    if ca is None:
        return
    a("\n## 6d. Cheap-side books: far-dated series for Jack's OK (cheap_scan.py --discover, daily 08:30 ET)")
    if ca.get("error"):
        a(f"- ERROR: {ca['error']}")
        return
    if ca.get("missing"):
        a("The daily check has not run: run-logs/cheap-scan/discover.json is missing (task KL cheap-report).")
        return
    new, waiting, out_new = ca.get("new") or [], ca.get("waiting") or [], ca.get("out_new") or []
    a(f"Checked {et_str(ca.get('at'), '%m-%d %H:%M')} ET, {ca.get('age_h')}h before this pack"
      + (" -- STALE: the daily check missed a run" if ca.get("stale") else "")
      + f": {ca.get('books', 0):,} far books outside the list's {ca.get('watching', 0)} series. "
      f"{len(new)} new, {ca.get('n_waiting', 0)} waiting, {len(out_new)} new left out by the timing check"
      + (f"; {len(ca['decided'])} approved or rejected since the check ({', '.join(ca['decided'])})"
         if ca.get("decided") else "") + "."
      + (" series.json unreadable: NEW is the check's own flag." if ca.get("series_unreadable") else ""))
    a("The email shows them in their own block under the decisions: never make one of them a decision card. "
      "Approving is Jack's call (\"approve <series> for the cheap-side books\"; cheap_scan.py --approve).")
    for c in new:
        a(f"- NEW {c['series']} -- {_cell(c.get('title'), 90)} [{c.get('category') or '?'}]: {c.get('n_list')} "
          f"market(s) pay ${_f(c.get('usd_day')):.2f}/day modelled, ${_f(c.get('proj')):.2f} by the program end "
          f"{str(c.get('program_end') or '')[:10]}, ${_f(c.get('risk')):,.0f} if every rung fills; Kalshi dates it "
          f"{_cheap_horizon(c)}; timing check "
          + (f"{str(c['timing']).upper()} ({_cell(c.get('timing_why'), 100)})" if c.get("timing")
             else f"NOT CHECKED ({_cell(c.get('timing_err') or 'no call', 80)})"))
    for c in waiting:
        a(f"- waiting since {str(c.get('first_seen') or '')[:10]}: {c['series']} -- {_cell(c.get('title'), 60)}: "
          f"{c.get('n_list')} pay ${_f(c.get('usd_day')):.2f}/day")
    if ca.get("n_waiting", 0) > len(waiting):
        a(f"- and {ca['n_waiting'] - len(waiting)} more waiting (run-logs/cheap-scan/discover.json)")
    for c in out_new:
        a(f"- left out ({c.get('timing')}: {_cell(c.get('timing_why'), 100)}): {c['series']} -- "
          f"{_cell(c.get('title'), 60)}, ${_f(c.get('usd_day')):.2f}/day")


# ---------------------------------------------------------------------------
# 0b. The north star (Jack 2026-12-06)
# ---------------------------------------------------------------------------
# Jack 2026-12-06: "i want to build the next great trading firm, 100x'ing my
# current profit with robust risk controls and a bulletproof system to support
# it ... map out and understand what that will entail to go from my current
# PnL and system to get to that. and work step-by-step to do it ... there
# should be daily progress and the daily review should be the place that you
# holistically review the gap between now and the ideal and suggest
# improvements."
#
# This section measures the whole firm, not the IMM alone:
# - every account and engine as the portfolio digest records them at 07:00 ET
#   (balance_history.csv: Kalshi's own valuation of the positions, the perps,
#   the numbered subaccounts; deposits and withdrawals netted);
# - the plan in moat/northstar.json: the baseline, the target (100x, the
#   direction), the working milestone (milestone_multiple, 2x first), and each
#   workstream's ideal and milestones. It stays private like everything under
#   run-logs, because the repo is public;
# - the steps taken: ledger items of kind northstar, and milestone moves in
#   moat/northstar_log.jsonl.
# It judges nothing. The skill reads it, judges the gap by workstream and sets
# the day's steps (step 2b). IMM_REVIEW_NORTHSTAR=0 turns it off.

NORTHSTAR_TARGET = 100.0                  # the direction, with no deadline: "100x is aspirational"
# The working target (Jack 2026-12-06: "100x is aspirational, and it's ok to take
# time ... can start with trying to 2x as a first milestone"). The pace is read
# against it; moat/northstar.json's milestone_multiple names the next one.
NORTHSTAR_MILESTONE = 2.0
NORTHSTAR_MILESTONE_MONTHS = (6, 12, 24)  # the growth the milestone needs, over these horizons
NORTHSTAR_BASELINE_DAY = "2026-12-06"     # the day Jack set it; moat/northstar.json may restate the baseline
# Every run-rate is read over whole weeks. Kalshi pays most rewards in one batch
# that lands before the Sunday 07:00 ET row, so a 30-day window holds 4 or 5 of
# them and its rate swings by a sixth on the count alone; 7 x n days always
# holds n. The multiple compares the baseline and today over the same window.
NORTHSTAR_WINDOW = 56                     # the multiple's window, unless the plan's baseline names its own
NORTHSTAR_PACE_DAYS = 28                  # the pace: the last 4 weeks against the 4 before them
NORTHSTAR_RATES = (7, 28, 56, 91)         # the run-rates the section shows, in days
NORTHSTAR_STALL_DAYS = 2                  # this many days without a step forward is said plainly
NORTHSTAR_MS_STATUSES = ("todo", "in_progress", "done", "blocked", "dropped")
_FIRM_COLS = ("cash", "positions_value", "cash_plus_own_marks", "equity", "kalshi_positions_value",
              "perps_equity", "unpaid_rewards_est", "subs_equity", "deposited", "withdrawn")


# THE CAPITAL MAP (north star C2, R-261227-09; Jack 2026-12-28: "Do 2-11"). The capital line
# said what the account is worth and nothing about where it sits. The map splits every account
# position in the portfolio digest's 07:00 ET snapshot (pf_snapshot_<day>.json: each market's
# position and cost, valued at Kalshi's last trade as the digest values it, so the rows sum to
# the digest's own positions value) by engine, and the IMM's by whether Kalshi's program list
# pays the market at that hour:
#   - the IMM's book = the markets in the bot's own position snapshot (the marks sink) nearest
#     after 07:00; the rest go by the digest's rule (crypto assets, weather prefixes, other);
#   - "pays now" = a period of the market's record in reward_programs.json covers 07:00;
#     "a program ahead" = none does and one starts later; else nothing now or ahead.
# Read-only: three files already on the box, no Kalshi read. IMM_REVIEW_CAPITAL_MAP=0 drops it.
CAPITAL_MAP_FAMILIES = 6        # the families holding the most capital no program pays, named
CAPITAL_MAP_ROWS = (("imm_pays", "IMM: a program pays the market now"),
                    ("imm_ahead", "IMM: none now, a program ahead on Kalshi's list"),
                    ("imm_none", "IMM: no program now or ahead"),
                    ("crypto", "Crypto fleet"), ("weather", "Weather bots"),
                    ("other", "Other (in no bot's book)"))


def capital_map(d_iso: str) -> dict:
    """Where the account's capital sits on the digest's 07:00 ET row of `d_iso` (above)."""
    if os.environ.get("IMM_REVIEW_CAPITAL_MAP", "1").strip() == "0":
        return {"off": True}
    pf = _load_json(os.path.join(os.path.dirname(BALANCE_CSV), f"pf_snapshot_{d_iso}.json"))
    if not isinstance(pf, dict) or not isinstance(pf.get("tickers"), dict):
        return {"error": f"pf_snapshot_{d_iso}.json has no positions by market"}
    asof = _ts_of(pf.get("created_utc"))
    if asof is None:
        return {"error": f"pf_snapshot_{d_iso}.json has no time"}
    held: Dict[str, dict] = {}
    for rows in pf["tickers"].values():
        for t, r in (rows or {}).items() if isinstance(rows, dict) else ():
            if isinstance(r, dict) and _f(r.get("pos")):
                held[t] = r
    import imm_quoted_windows as qw
    snap, snap_at = qw.latest_snapshot(STATUS_DIR, asof)
    imm_book = {t for t, r in (snap or {}).items() if _f((r or {}).get("pos"))}
    pays, ahead = set(), set()

    def on(t: str, rec: dict) -> None:
        if t not in held:
            return
        for per in rec.get("periods") or []:
            a, b = (_ts_of(per[0]), _ts_of(per[1])) if isinstance(per, (list, tuple)) and len(per) >= 2 else (None, None)
            if a is None or b is None:
                continue
            if a <= asof < b:
                pays.add(t)
            elif a > asof:
                ahead.add(t)
    try:
        n_prog, _bad = stream_programs(programs_path(), on)
    except (OSError, ValueError) as e:
        return {"error": f"reward_programs.json unreadable: {type(e).__name__}: {e}"}
    groups = {k: {"key": k, "label": lab, "markets": 0, "contracts": 0.0, "cost": 0.0, "value": 0.0}
              for k, lab in CAPITAL_MAP_ROWS}
    fam: Dict[str, dict] = {}
    unmarked = 0
    for t, r in held.items():
        pos, cost = _f(r.get("pos")), _f(r.get("cost"))
        px = r.get("last") if r.get("last") is not None else r.get("mark")
        if px is None:
            unmarked += 1
            value = cost
        else:
            value = pos * _f(px) if pos > 0 else -pos * (1.0 - _f(px))
        s = series_of(t)
        if t in imm_book:
            k = "imm_pays" if t in pays else "imm_ahead" if t in ahead else "imm_none"
        else:
            k = pc_engine(s).lower()
        g = groups[k]
        g["markets"] += 1
        g["contracts"] += abs(pos)
        g["cost"] += cost
        g["value"] += value
        if k in ("imm_ahead", "imm_none"):
            f = fam.setdefault(family_of(s)[0], {"markets": 0, "cost": 0.0, "value": 0.0})
            f["markets"] += 1
            f["cost"] += cost
            f["value"] += value
    for g in groups.values():
        g["contracts"], g["cost"], g["value"] = round(g["contracts"]), round(g["cost"], 2), round(g["value"], 2)
    total = round(sum(g["value"] for g in groups.values()), 2)
    pv = pf.get("positions_value")
    idle = [{"family": k, "markets": v["markets"], "cost": round(v["cost"], 2), "value": round(v["value"], 2)}
            for k, v in sorted(fam.items(), key=lambda kv: -kv[1]["value"])]
    return {"d": d_iso, "asof": asof, "bot_snapshot": snap_at, "imm_book": len(imm_book), "programs": n_prog,
            "rows": [groups[k] for k, _lab in CAPITAL_MAP_ROWS], "value": total,
            "positions_value": None if pv is None else round(_f(pv), 2),
            "gap": None if pv is None else round(total - _f(pv), 2), "unmarked": unmarked,
            "cash": pf.get("cash"), "released": pf.get("collateral_returned"),
            "account_value": pf.get("account_value"), "idle_families": idle[:CAPITAL_MAP_FAMILIES],
            "idle_families_n": len(idle)}


def _capital_map_lines(cm: Optional[dict], a) -> None:
    if not isinstance(cm, dict) or cm.get("off"):
        return
    if cm.get("error"):
        a(f"- **Where the capital sits:** not read ({cm['error']}).")
        return
    tot = _f(cm.get("value"))
    snap = cm.get("bot_snapshot")
    a(f"- **Where the capital sits [M]** (north star C2): every account position on the digest's "
      f"{et_str(cm.get('asof'))} ET snapshot, valued at Kalshi's last trade as the digest values it. The IMM's "
      "book is the bot's own position snapshot "
      + (f"of {et_str(snap)} ET" if snap else "(NOT READ: every position falls to the other rows)")
      + f" ({cm.get('imm_book', 0):,} markets held); \"pays\" is a period on Kalshi's program list covering the "
        "snapshot's hour. Cost is the cash paid for the position.")
    a("")
    a("| Where | Markets | Contracts | Cost | Value | Share of positions |")
    a("|---|---:|---:|---:|---:|---:|")
    for g in cm.get("rows") or []:
        if not g.get("markets"):
            continue
        a(f"| {g['label']} | {g['markets']:,} | {g['contracts']:,} | {_usd(g['cost'], False)} | "
          f"{_usd(g['value'], False)} | {(g['value'] / tot * 100 if tot else 0):.1f}% |")
    a(f"| **All positions** | {sum(g['markets'] for g in cm.get('rows') or []):,} | "
      f"{sum(g['contracts'] for g in cm.get('rows') or []):,} | "
      f"{_usd(sum(g['cost'] for g in cm.get('rows') or []), False)} | {_usd(tot, False)} | 100.0% |")
    a("")
    gap, pv = cm.get("gap"), cm.get("positions_value")
    tie = ("the digest gave no positions value to tie to" if pv is None else
           f"ties to the digest's positions value {_usd(pv, False)}" + ("" if abs(_f(gap)) < 1.0 else
                                                                         f" with a gap of {_usd(gap)}: a data finding"))
    cash, rel = cm.get("cash"), cm.get("released")
    a(f"  {tie}"
      + (f"; {cm['unmarked']} market(s) had no last trade or mark and are valued at cost" if cm.get("unmarked") else "")
      + (f". Cash {_usd(cash, False)}" if cash is not None else "")
      + (f", of which {_usd(rel, False)} is collateral Kalshi released early and takes back" if rel is not None else "")
      + (f"; Kalshi's own valuation of the account, net of it, is {_usd(cm.get('account_value'), False)}"
         if cm.get("account_value") is not None else "") + ".")
    idle = cm.get("idle_families") or []
    if idle:
        rows = {g["key"]: g for g in cm.get("rows") or []}
        no_pay = _f(rows.get("imm_ahead", {}).get("value")) + _f(rows.get("imm_none", {}).get("value"))
        more = cm.get("idle_families_n", 0) - len(idle)
        a(f"  The IMM's {_usd(no_pay, False)} that no program pays now ({(no_pay / tot * 100 if tot else 0):.1f}% of "
          "positions), by family: "
          + "; ".join(f"{x['family']} {_usd(x['value'], False)} in {x['markets']:,} markets (cost {_usd(x['cost'], False)})"
                      for x in idle)
          + (f"; and {more} more" if more > 0 else "")
          + ". Section 2 (the exit book) and 2c (what closing it frees) judge them.")


def northstar_path() -> str:
    return os.path.join(MOAT_DIR, "northstar.json")


def northstar_log_path() -> str:
    return os.path.join(MOAT_DIR, "northstar_log.jsonl")


def _num_or_none(v) -> Optional[float]:
    if v is None or str(v).strip() == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def firm_rows(upto: Optional[str] = None) -> List[dict]:
    """The portfolio digest's 07:00 ET rows dated <= upto, one a day (the last
    one written wins). Each carries its account value and profit on the digest's
    own definitions:
    - account value = send_portfolio_digest.history_account_value: cash +
      Kalshi's valuation of the positions + the perps + the numbered
      subaccounts. Kalshi's valuation nets the collateral it released early,
      which is already in the cash. A row from before Kalshi's column falls
      back to `cash_plus_own_marks` (`equity` in a file written before 12/11,
      north star C1): cash + our marks, so it counts the released collateral
      twice and is never the profit. The digest now also writes the row's
      `account_value` (the same sum) and `released_collateral`;
    - profit = profit_series' realized line: account value - every dollar
      deposited + every dollar withdrawn, on rows that record both totals
      (from 2026-10-05);
    - est = profit + the unpaid-rewards estimate (MODELLED)."""
    try:
        with open(BALANCE_CSV, encoding="utf-8", newline="") as fh:
            raw = list(csv.DictReader(fh))
    except OSError:
        return []
    by_day: Dict[str, dict] = {}
    for r in raw:
        iso = _iso_day(r.get("date"))
        if not iso or (upto and iso > upto):
            continue
        v = {k: _num_or_none(r.get(k)) for k in _FIRM_COLS}
        gross = v["cash_plus_own_marks"] if v["cash_plus_own_marks"] is not None else v["equity"]
        if v["cash"] is not None and v["kalshi_positions_value"] is not None:
            av = v["cash"] + v["kalshi_positions_value"]
        elif gross is not None:
            av = gross
        else:
            continue
        av += (v["perps_equity"] or 0.0) + (v["subs_equity"] or 0.0)
        profit = (av - v["deposited"] + v["withdrawn"]
                  if v["deposited"] is not None and v["withdrawn"] is not None else None)
        est = (profit + v["unpaid_rewards_est"]
               if profit is not None and v["unpaid_rewards_est"] is not None else None)
        by_day[iso] = {"d": iso, "av": round(av, 2), "cash": v["cash"], "deposited": v["deposited"],
                       "withdrawn": v["withdrawn"], "unpaid": v["unpaid_rewards_est"],
                       "profit": None if profit is None else round(profit, 2),
                       "est": None if est is None else round(est, 2)}
    return [by_day[k] for k in sorted(by_day)]


def firm_daily(rows: List[dict], key: str = "profit") -> List[Tuple[str, float]]:
    """[(day, change of `key` since the morning before)] over consecutive days
    whose rows both carry it: the profit made from 07:00 ET the day before to
    07:00 ET `day`, deposits and withdrawals netted."""
    out = []
    for x, y in zip(rows, rows[1:]):
        if x.get(key) is None or y.get(key) is None:
            continue
        if (date.fromisoformat(y["d"]) - date.fromisoformat(x["d"])).days != 1:
            continue
        out.append((y["d"], round(y[key] - x[key], 2)))
    return out


def firm_rate(rows: List[dict], key: str, days: int, end: Optional[str] = None) -> Optional[dict]:
    """$/day of `key` over the `days` days to the last row dated <= `end` (default
    the last row): (value at the end - value `days` earlier) / days. Without a row
    `days` back it reads from the first row inside the window, over the days that
    spans ("full": false)."""
    have = [r for r in rows if r.get(key) is not None and (end is None or r["d"] <= end)]
    if len(have) < 2:
        return None
    last = have[-1]
    t_end = date.fromisoformat(last["d"])
    start = (t_end - timedelta(days=days)).isoformat()
    first = next((r for r in have if r["d"] >= start), None)
    if first is None or first is last:
        return None
    span = (t_end - date.fromisoformat(first["d"])).days
    return {"usd_day": round((last[key] - first[key]) / span, 2), "days": span, "from": first["d"],
            "to": last["d"], "full": span == days}


def _ns_window(plan: Optional[dict]) -> int:
    """The days the multiple is read on: the plan's baseline window_days (7 to
    364), else NORTHSTAR_WINDOW."""
    bl = (plan or {}).get("baseline")
    try:
        n = int(bl.get("window_days") or 0) if isinstance(bl, dict) else 0
    except (TypeError, ValueError):
        n = 0
    return n if 7 <= n <= 364 else NORTHSTAR_WINDOW


def _ns_span(n) -> str:
    """56 -> "8 weeks", 7 -> "1 week", 30 -> "30 days"."""
    n = int(n or 0)
    if n and n % 7 == 0:
        return f"{n // 7} week" + ("s" if n != 7 else "")
    return f"{n} days"


def _northstar_plan() -> Tuple[Optional[dict], Optional[str]]:
    p = northstar_path()
    if not os.path.exists(p):
        return None, None
    plan = _load_json(p)
    if not isinstance(plan, dict):
        return None, "moat/northstar.json is not a JSON object"
    return plan, None


def _northstar_progress(day: date, plan: Optional[dict]) -> dict:
    """The steps (ledger items of kind northstar) and milestone moves up to `day`:
    counts, what moved forward in the last 1 / 7 / 30 days, the days since
    anything did, and the steps the run before set. A step moves forward when it
    ships or verifies; a milestone when it goes in progress or done."""
    iso = day.isoformat()
    items = {iid: it for iid, it in ledger_state().items() if it.get("kind") == "northstar"}
    fwd: List[Tuple[str, str]] = []                      # (ET day, what moved)
    for iid, it in items.items():
        at = _ts_of((it.get("ship") or {}).get("at"))
        if at is not None:
            fwd.append((datetime.fromtimestamp(at, ET).date().isoformat(), f"{iid} shipped"))
        for e in it.get("evals") or []:
            if e.get("verdict") == "verified" and e.get("day"):
                fwd.append((str(e["day"])[:10], f"{iid} verified"))
        ct = _ts_of((it.get("closed") or {}).get("ts"))
        if it.get("status") == "fixed-elsewhere" and ct is not None:
            fwd.append((datetime.fromtimestamp(ct, ET).date().isoformat(), f"{iid} done elsewhere"))
    for x in _iter_jsonl(northstar_log_path()):
        if x.get("to") in ("in_progress", "done") and x.get("milestone") and x.get("day"):
            fwd.append((str(x["day"])[:10], f"{x.get('workstream')}/{x['milestone']} {x['to']}"))
    fwd = sorted(f for f in fwd if f[0] <= iso)
    last = fwd[-1][0] if fwd else None
    since = (day - date.fromisoformat(last)).days if last else None
    created = _iso_day((plan or {}).get("created"))
    age = (day - date.fromisoformat(created)).days if created else None
    stalled = (since is not None and since >= NORTHSTAR_STALL_DAYS) or (
        since is None and age is not None and age >= NORTHSTAR_STALL_DAYS)

    def within(n: int) -> List[str]:
        lo = (day - timedelta(days=n - 1)).isoformat()
        return [w for d, w in fwd if d >= lo]

    prev = (day - timedelta(days=1)).isoformat()
    open_ = sorted(({"id": iid, "title": it.get("title"), "status": it.get("status"),
                     "workstream": it.get("workstream"), "milestone": it.get("milestone"),
                     "first_seen": it.get("first_seen")}
                    for iid, it in items.items() if it.get("status") not in TERMINAL),
                   key=lambda x: (x["first_seen"] or "", x["id"]))
    yday = sorted(({"id": iid, "title": it.get("title"), "status": it.get("status"),
                    "workstream": it.get("workstream")}
                   for iid, it in items.items() if it.get("first_seen") == prev), key=lambda x: x["id"])
    return {"n": len(items), "by_status": dict(Counter(it.get("status") for it in items.values())),
            "n_open": len(open_), "open": open_[:30], "last_forward": last, "days_since": since,
            "stalled": stalled, "plan_age_days": age, "moved_1d": within(1), "moved_7d": within(7),
            "n_moved_30d": len(within(30)), "set_yesterday": yday}


def _ns_milestone(plan: Optional[dict], target: float) -> float:
    """The working milestone: the plan's milestone_multiple (above 1, at most the
    target), else NORTHSTAR_MILESTONE."""
    ms = _f((plan or {}).get("milestone_multiple"), 0.0)
    return ms if 1.0 < ms <= target else min(NORTHSTAR_MILESTONE, target)


def sec_northstar(day: date, ev: dict) -> dict:
    """0b. The north star: the firm's profit run-rate against the first milestone
    (2x the baseline) and the aspirational 100x, its risk and capital, the
    system's health today, the plan's workstreams and the steps taken. It
    measures only; the skill judges the gap (step 2b)."""
    iso = day.isoformat()
    plan, plan_err = _northstar_plan()
    target = _f((plan or {}).get("target_multiple"), NORTHSTAR_TARGET) or NORTHSTAR_TARGET
    ms = _ns_milestone(plan, target)
    win = _ns_window(plan)
    out: dict = {"csv": BALANCE_CSV, "target_multiple": target, "milestone_multiple": ms, "window_days": win,
                 "basis": "MEASURED: the portfolio digest's 07:00 ET rows; the account on Kalshi's valuation; "
                          "profit = account - deposits + withdrawals. est adds the unpaid-rewards estimate "
                          "(MODELLED)"}
    if plan_err:
        out["plan_error"] = plan_err
    rows = firm_rows(iso)
    firm: dict = {"rows": len(rows)}
    out["firm"] = firm
    if rows:
        last = rows[-1]
        firm.update({"as_of": last["d"], "stale_days": (day - date.fromisoformat(last["d"])).days,
                     "account_value": last["av"], "cash": last["cash"], "deposited": last["deposited"],
                     "withdrawn": last["withdrawn"], "profit": last["profit"], "est": last["est"],
                     "unpaid": last["unpaid"]})
        if last["deposited"] is not None and last["withdrawn"] is not None:
            firm["net_invested"] = round(last["deposited"] - last["withdrawn"], 2)
        rec = [r for r in rows if r["profit"] is not None]
        firm["recorded_from"] = rec[0]["d"] if rec else None
        daily = firm_daily(rows, "profit")
        firm["daily"] = daily[-14:]
        rates: dict = {}
        for n in sorted(set(NORTHSTAR_RATES) | {win}):
            rates[f"{n}d"] = firm_rate(rows, "profit", n)
            rates[f"{n}d_est"] = firm_rate(rows, "est", n)
        firm["rates"] = rates
        vals = [v for _, v in daily]
        firm["risk_all"] = dict(window_stats(vals), **{"from": daily[0][0] if daily else None})
        firm["risk_window"] = dict(window_stats(vals[-win:]), days=win)
        if rec:
            peak = max(rec, key=lambda r: r["profit"])
            firm["peak"] = {"d": peak["d"], "profit": peak["profit"]}
            firm["drawdown_now"] = round(rec[-1]["profit"] - peak["profit"], 2)
        rw = rates.get(f"{win}d") or {}
        if rw and last["av"]:
            firm["return_on_account_yr"] = round(rw["usd_day"] * 365 / last["av"], 3)
        # the collateral Kalshi released early: cash it takes back when the positions change or settle
        snap = _load_json(os.path.join(os.path.dirname(BALANCE_CSV), f"pf_snapshot_{last['d']}.json"))
        if isinstance(snap, dict) and snap.get("collateral_returned") is not None:
            firm["collateral_returned"] = round(_f(snap.get("collateral_returned")), 2)
        try:                # where it sits (C2); never fail the section over it
            firm["capital_map"] = capital_map(last["d"])
        except Exception as e:      # noqa: BLE001
            firm["capital_map"] = {"error": f"{type(e).__name__}: {e}"}
        bl = (plan or {}).get("baseline")
        if isinstance(bl, dict) and bl.get("usd_day") is not None:
            base = {"usd_day": _f(bl.get("usd_day")), "day": bl.get("day"), "basis": bl.get("basis") or "profit",
                    "window_days": bl.get("window_days"), "source": "moat/northstar.json"}
        else:
            b = firm_rate(rows, "profit", win, end=NORTHSTAR_BASELINE_DAY)
            base = ({"usd_day": b["usd_day"], "day": b["to"], "basis": "profit", "window_days": b["days"],
                     "source": f"provisional: the {_ns_span(win)} to the baseline day, until moat/northstar.json "
                               "records it"} if b else {})
        out["baseline"] = base
        now = rw.get("usd_day") if rw else None
        if base.get("usd_day") and base["usd_day"] > 0 and now is not None:
            mult = now / base["usd_day"]
            out["multiple"] = round(mult, 3)
            out["target_usd_day"] = round(base["usd_day"] * target, 2)
            out["log_progress"] = round(math.log(mult) / math.log(target), 3) if mult > 0 and target > 1 else None
            out["milestone"] = {"multiple": ms, "usd_day": round(base["usd_day"] * ms, 2), "reached": mult >= ms,
                                "log_progress": round(math.log(mult) / math.log(ms), 3) if mult > 0 and ms > 1 else None}
        # the pace: the last 4 weeks against the 4 before them, beside the growth every
        # 4 weeks that the milestone needs, over 6, 12 and 24 months from the multiple now
        rp = rates.get(f"{NORTHSTAR_PACE_DAYS}d") or {}
        if rp:
            prior_end = (date.fromisoformat(rp["to"]) - timedelta(days=NORTHSTAR_PACE_DAYS)).isoformat()
            pp = firm_rate(rows, "profit", NORTHSTAR_PACE_DAYS, end=prior_end)
            pace: dict = {"days": NORTHSTAR_PACE_DAYS, "prior": pp}
            if pp and pp["usd_day"] > 0 and rp["usd_day"] > 0:
                pace["growth"] = round(rp["usd_day"] / pp["usd_day"], 3)
            m = out.get("multiple")
            if m and 0 < m < ms:
                pace["needs"] = {str(mo): round((ms / m) ** (NORTHSTAR_PACE_DAYS / (365.0 * mo / 12.0)), 3)
                                 for mo in NORTHSTAR_MILESTONE_MONTHS}
            out["pace"] = pace
    # the IMM's own 30 days (section 1), beside the firm's
    w30 = (ev.get("scorecard") or {}).get("30d") or {}
    if w30.get("n"):
        imm = {"net_day_30d": w30.get("mean"), "rew_day_30d": w30.get("rew_mean"),
               "pnl_day_30d": w30.get("pnl_mean"), "max_dd_30d": w30.get("max_dd"), "worst_30d": w30.get("worst"),
               "tax_30d": w30.get("tax"), "sharpe_30d": w30.get("sharpe")}
        # like with like: the firm over the scorecard's own 30 days
        f30 = (firm_rate(rows, "profit", 30) or {}).get("usd_day") if rows else None
        if f30 and f30 > 0 and w30.get("mean") is not None:
            imm["share_of_firm_30d"] = round(_f(w30["mean"]) / f30, 3)
        out["imm"] = imm
    # our share of Kalshi's whole reward pool over whole weeks, and the day's row in
    # moat/pool_share.csv (R-261206-16); IMM_REVIEW_POOL_SHARE=0 turns it off
    if os.environ.get("IMM_REVIEW_POOL_SHARE", "1") != "0":
        out["pool"] = _section("pool_share", pool_share, day)
    # the IMM's trading tax two ways: as measured, and without the losses tagged as
    # incidents (moat/incidents.json); IMM_REVIEW_TAX_SPLIT=0 turns it off
    if os.environ.get("IMM_REVIEW_TAX_SPLIT", "1") != "0":
        out["tax"] = _section("tax_split", tax_split, day)
        # whether each ruled incident's rule held since; IMM_REVIEW_RULES_SINCE=0 turns it off
        if os.environ.get("IMM_REVIEW_RULES_SINCE", "1") != "0":
            out["rules"] = _section("rules_since", rules_since, day)
    # trading cents a contract filled by engine, family and Kalshi category, and the day's
    # rows in moat/per_contract.csv (R-261207-14); IMM_REVIEW_PERCONTRACT=0 turns it off
    if os.environ.get("IMM_REVIEW_PERCONTRACT", "1") != "0":
        out["per_contract"] = _section("per_contract", per_contract, day)
    # the system today: what the flags, the failed sections, the scheduled tasks and git say
    fl = (ev.get("flags") or {}).get("flags") or []
    sy = ev.get("system") or {}
    g_ = sy.get("git") or {}
    tk = sy.get("tasks") or {}
    out["system"] = {"flags": dict(Counter(str(x.get("severity")) for x in fl)),
                     "failed_sections": sorted(k for k, v in ev.items() if isinstance(v, dict) and v.get("error")),
                     "unpushed": g_.get("ahead"), "behind": g_.get("behind"), "dirty": g_.get("dirty_count"),
                     "untracked": g_.get("untracked_count"),
                     "tasks_failing": [x.get("task") for x in tk.get("failing") or []][:20],
                     "tasks_chronic": sum(1 for x in tk.get("failing") or [] if x.get("chronic"))}
    if plan:
        wss = []
        for w in plan.get("workstreams") or []:
            if not isinstance(w, dict):
                continue
            ms = [x for x in w.get("milestones") or [] if isinstance(x, dict)]
            open_ms = [x for x in ms if x.get("status") not in ("done", "dropped")]
            nxt = open_ms[0] if open_ms else None
            wss.append({"id": w.get("id"), "name": w.get("name") or w.get("id"), "ideal": w.get("ideal"),
                        "now": w.get("now"), "now_on": w.get("now_on"), "metric": w.get("metric"),
                        "done": sum(1 for x in ms if x.get("status") == "done"), "total": len(ms),
                        "in_progress": [x.get("id") for x in ms if x.get("status") == "in_progress"],
                        "blocked": [x.get("id") for x in ms if x.get("status") == "blocked"],
                        "next": {k: nxt.get(k) for k in ("id", "title", "status", "due", "needs")} if nxt else None,
                        "overdue": [x.get("id") for x in open_ms
                                    if _iso_day(x.get("due")) and _iso_day(x.get("due")) < iso]})
        out["plan"] = {"created": plan.get("created"), "updated": plan.get("updated"), "workstreams": wss,
                       "principles": [str(p)[:200] for p in plan.get("principles") or []][:8]}
    out["steps"] = _northstar_progress(day, plan)
    # the gap in dollars and what the open proposals would close; IMM_REVIEW_GOAL_GAP=0 turns it off
    if goal_on():
        out["goal"] = _section("goal_gap", goal_gap, day, out)
        out["looks"] = goal_looks(day)
    return out


# THE GOAL IN DOLLARS (Jack 2026-12-28: "Daily review should continue to offer suggestions to push
# towards the 2x goal", "Need to look for bigger opportunities to reach the goal", then "Do 1 and 3").
# No line of the email said how many dollars a day the firm is short of the milestone, or what the
# open proposals add up to; adding them by hand counted one family's size step twice (filed as an
# idea and as a step) and a holiday fix whose money ends with the holidays. So section 0b and the
# email say the gap, what the open proposals would close if each earned its forecast, and what past
# ones earned of theirs. Findings.json "goal" answers for the day: one step with a dollar figure or
# why there is none, and where the review looked for something bigger. Where it looked is kept in
# moat/opportunities.jsonl, so a dropped idea is not offered twice.
GOAL_RECORD_MIN = 8                       # past proposals measured before their record is quoted
GOAL_LOOKS_SHOWN = 25                     # the last opportunities looked at, in the evidence
GOAL_LOOK_CALLS = ("offer", "watch", "drop")


def goal_on() -> bool:
    return os.environ.get("IMM_REVIEW_GOAL_GAP", "1") != "0"


def goal_looks_path() -> str:
    return os.path.join(MOAT_DIR, "opportunities.jsonl")


def goal_looks(day: date) -> List[dict]:
    """The bigger opportunities looked at up to `day`, newest first, one row each (its last call)."""
    last: Dict[str, dict] = {}
    for x in _iter_jsonl(goal_looks_path()):
        if x.get("what") and str(x.get("day") or "") <= day.isoformat():
            last.pop(_slug(x["what"]), None)
            last[_slug(x["what"])] = x
    return list(last.values())[::-1][:GOAL_LOOKS_SHOWN]


def goal_record(ledger: Dict[str, dict]) -> dict:
    """What measured proposals earned of what they promised, in dollars: every item verified or
    failed with a forecast above $0 and a measured $/day. {} under GOAL_RECORD_MIN of them."""
    got = []
    for it in ledger.values():
        ev = (it.get("evals") or [{}])[-1]
        promised = _f((it.get("impact") or {}).get("usd_day"))
        if it.get("status") in ("verified", "failed") and promised > 0 and ev.get("delta_usd_day") is not None:
            got.append((promised, _f(ev["delta_usd_day"])))
    if len(got) < GOAL_RECORD_MIN:
        return {}
    promised, earned = sum(x[0] for x in got), sum(x[1] for x in got)
    return {"n": len(got), "promised": round(promised, 2), "earned": round(earned, 2),
            "ratio": round(earned / promised, 3)}


def goal_gap(day: date, ns: dict, ledger: Optional[Dict[str, dict]] = None) -> dict:
    """The dollars a day between the firm's run-rate and the working milestone, and what the open
    proposals (waiting on Jack, or approved and not built) would close if each earned its forecast.
    Only money that lasts counts toward the gap: an item with a `lasts` day is told apart, and gone
    once the day has passed. The same money counts once: an item that names another in `same_as`, or
    whose figure repeats an earlier item's to the cent (whole-dollar figures repeat by chance).
    {} when the firm has no run-rate or no milestone in dollars."""
    ns = ns or {}
    win = int(_f(ns.get("window_days"), NORTHSTAR_WINDOW))
    rate = (((ns.get("firm") or {}).get("rates") or {}).get(f"{win}d") or {}).get("usd_day")
    target = (ns.get("milestone") or {}).get("usd_day")
    if rate is None or not target:
        return {}
    gap = round(max(0.0, _f(target) - _f(rate)), 2)
    ledger = ledger_state() if ledger is None else ledger
    iso = day.isoformat()
    open_ = {iid: it for iid, it in sorted(ledger.items())
             if it.get("status") in ("proposed", "approved") and (it.get("first_seen") or "") <= iso}
    by_fp = {it.get("fingerprint"): iid for iid, it in open_.items()}
    rows, cents, none = [], {}, 0
    for iid, it in open_.items():
        imp = it.get("impact") if isinstance(it.get("impact"), dict) else {}
        usd = _f(imp.get("usd_day"))
        if usd <= 0:
            none += 1
            continue
        lasts = _iso_day(it.get("lasts"))
        if lasts and lasts <= iso:                      # the email is read the morning after
            continue
        same = str(it.get("same_as") or "")
        same = same if same in open_ else by_fp.get(_slug(same)) if same else None
        c = round(usd * 100)
        if not same and c % 100:
            same = cents.setdefault(c, iid)
        rows.append({"id": iid, "title": it.get("title"), "status": it.get("status"), "kind": it.get("kind"),
                     "usd_day": round(usd, 2), "basis": imp.get("basis") or "modelled", "lasts": lasts,
                     "same_as": same if same != iid else None})
    counted: set = set()
    for r in sorted(rows, key=lambda r: bool(r["same_as"])):   # a twin counts when the item it repeats does not
        if r["same_as"] not in counted:
            r["same_as"] = None
            counted.add(r["id"])
    rows.sort(key=lambda r: (-r["usd_day"], r["id"]))
    lasting = [r for r in rows if not r["same_as"] and not r["lasts"]]
    ending = [r for r in rows if not r["same_as"] and r["lasts"]]
    usd = round(sum(r["usd_day"] for r in lasting), 2)
    rec = goal_record(ledger)
    return {"multiple": ns.get("milestone_multiple"), "rate": round(_f(rate), 2), "target": round(_f(target), 2),
            "gap": gap, "rows": rows, "n": len(lasting), "usd_day": usd,
            "measured": round(sum(r["usd_day"] for r in lasting if r["basis"] == "measured"), 2),
            "approved": sum(1 for r in lasting if r["status"] == "approved"),
            "share": round(usd / gap, 3) if gap > 0 else None, "left": round(max(0.0, gap - usd), 2),
            "ending": {"n": len(ending), "usd_day": round(sum(r["usd_day"] for r in ending), 2),
                       "last": max(r["lasts"] for r in ending)} if ending else {},
            "no_dollars": none, "record": rec,
            "expected": round(max(0.0, usd * rec["ratio"]), 2) if rec else None}


def goal_today(obj: dict, ids: Optional[dict] = None) -> dict:
    """The day's own answer (findings.json "goal"): {"step", "why_none", "looked", "bad"}. The step is
    the one `goal.step` names, or else the largest `northstar` entry with a dollar figure; it has to
    be a northstar step, an idea or a finding of today that asks for a yes and is worth more than $0
    a day. `bad` = the step named is none of those."""
    obj = obj if isinstance(obj, dict) else {}
    g = obj.get("goal") if isinstance(obj.get("goal"), dict) else {}
    can: Dict[str, dict] = {}
    for sec, clean in (("northstar", _clean_northstar), ("ideas", _clean_idea), ("findings", dict)):
        for f in obj.get(sec) or []:
            if not isinstance(f, dict):
                continue
            c = _clean_finding(clean(f))
            if c["decision_needed"] and _f(c["impact"]["usd_day"]) > 0:
                can.setdefault(c["fingerprint"], {
                    "fp": c["fingerprint"], "id": (ids or {}).get(c["fingerprint"]) or "", "section": sec,
                    "title": c["email"].get("headline") or c["title"], "usd_day": c["impact"]["usd_day"],
                    "basis": c["impact"]["basis"]})
    named = _slug(str(g.get("step") or ""))
    step = can.get(named)
    if step is None:
        step = max((c for c in can.values() if c["section"] == "northstar"), key=lambda c: c["usd_day"], default=None)
    looked = []
    for x in g.get("looked") if isinstance(g.get("looked"), list) else []:
        if isinstance(x, dict) and str(x.get("what") or "").strip():
            looked.append({"what": str(x["what"]).strip()[:120], "call": str(x.get("call") or "").lower(),
                           "why": str(x.get("why") or "").strip()[:300],
                           "usd_day": _f(x["usd_day"]) if x.get("usd_day") is not None else None})
    return {"step": step, "why_none": str(g.get("why_none") or "").strip()[:400], "looked": looked,
            "bad": bool(named and named not in can)}


def goal_checks(day: date, obj: dict) -> List[dict]:
    """findings.json "goal" against the rule Jack approved on 2026-12-28: every day one step with a
    dollar figure or why there is none, and where the review looked for something bigger. Nothing to
    check with the section off, without a gap, or once the milestone is reached."""
    ev = _load_json(os.path.join(REVIEW_DIR, day.isoformat(), "evidence.json"), {}) or {}
    ns = ev.get("northstar") if isinstance(ev, dict) else None
    if not goal_on() or not _f(((ns or {}).get("goal") or {}).get("gap")):
        return []
    t, out = goal_today(obj), []
    if t["bad"]:
        out.append({"id": "goal:step", "msg": "goal.step names nothing filed today that asks for a yes and has an "
                    "impact.usd_day above 0: name the fingerprint of a northstar step, an idea or a finding that does"})
    elif not t["step"] and not t["why_none"]:
        out.append({"id": "goal:step", "msg": "no step today has a dollar figure: file one (impact.usd_day above 0 "
                    "with its basis) and name it in goal.step, or say why there is none in goal.why_none"})
    calls = "/".join(GOAL_LOOK_CALLS)
    if not t["looked"]:
        out.append({"id": "goal:looked", "msg": "goal.looked is empty: name at least one bigger opportunity looked at "
                    f"today, {{\"what\", \"call\": {calls}, \"why\", \"usd_day\"}}"})
    for x in t["looked"]:
        if x["call"] not in GOAL_LOOK_CALLS or not x["why"]:
            out.append({"id": f"goal:{_slug(x['what'])}", "msg": f"goal.looked \"{x['what']}\" needs a call ({calls}) "
                        "and a why with its numbers"})
    return out


def goal_ingest(day: date, goal, items: Dict[str, dict], first_time) -> dict:
    """findings.json "goal", kept: `notes` ([{"id", "lasts", "same_as"}]) put on open items the day
    their money ends or the item whose money they repeat (null takes either off), and `looked` goes
    to moat/opportunities.jsonl once."""
    out: dict = {"noted": [], "looked": [], "rejected": []}
    if not isinstance(goal, dict):
        return out
    for n in goal.get("notes") if isinstance(goal.get("notes"), list) else []:
        n = n if isinstance(n, dict) else {"id": str(n)}
        iid, twin = n.get("id"), n.get("same_as")
        it = items.get(iid) or {}
        bad = ("no such item" if not it else f"{it.get('status')}, so it is not open" if it.get("status") in TERMINAL
               else "needs lasts or same_as" if not {"lasts", "same_as"} & set(n)
               else f"lasts {n['lasts']} is not a day" if n.get("lasts") and not _iso_day(n["lasts"])
               else f"same_as {twin} is no other item" if twin and (twin == iid or twin not in items) else "")
        if bad:
            out["rejected"].append(f"{iid}: {bad}")
            continue
        if first_time("goal", n):
            ledger_append({"op": "update", "id": iid, "note": "goal", "fields": {
                k: (_iso_day(n[k]) if k == "lasts" else n[k]) or None for k in ("lasts", "same_as") if k in n}})
            out["noted"].append(iid)
    new = [x for x in goal_today({"goal": goal})["looked"] if x["call"] in GOAL_LOOK_CALLS and first_time("looked", x)]
    if new:
        os.makedirs(MOAT_DIR, exist_ok=True)
        with open(goal_looks_path(), "a", encoding="utf-8") as fh:
            for x in new:
                fh.write(json.dumps({"day": day.isoformat(), **x}) + "\n")
        out["looked"] = [x["what"] for x in new]
    return out


def _ev_goal(ns: dict, a) -> None:
    """Section 0b's gap in dollars, the open proposals against it, and what was looked at before."""
    g = ns.get("goal")
    if g is None:
        return
    if g.get("error"):
        a(f"- **The gap in dollars:** FAILED: {g['error']}: a finding of kind review.")
        return
    if g.get("gap") is None:
        a("- **The gap in dollars:** not read (no run-rate, or no baseline).")
        return
    msm = _f(g.get("multiple"), NORTHSTAR_MILESTONE)
    a(f"- **The gap in dollars:** {_usd(g['gap'], False)}/day to {msm:g}x ({_usd(g['target'], False)} needed, "
      f"{_usd(g['rate'], False)} now [M]). The {g['n']} open proposals whose money lasts add to "
      f"**{_usd(g['usd_day'], False)}/day** at their own forecasts ({_usd(g['measured'], False)} of it measured, the "
      "rest modelled)" + (f", {g['share'] * 100:.0f}% of the gap; {_usd(g['left'], False)}/day has no proposal"
                          if g.get("share") is not None else "")
      + f". {g['no_dollars']} more open ones state no gain in dollars.")
    e, rec = g.get("ending") or {}, g.get("record") or {}
    if e:
        a(f"  - Left out: {e['n']} worth {_usd(e['usd_day'], False)}/day whose money ends by {e['last']}.")
    if rec:
        a(f"  - The {rec['n']} past proposals measured earned {rec['ratio'] * 100:.0f}% of their forecasts "
          f"({_usd(rec['earned'], False)} of {_usd(rec['promised'], False)}/day): at that rate these would add "
          f"{_usd(g['expected'], False)}/day.")
    if g["rows"]:
        a("")
        a("| Open proposal | $/day | Basis | Status | Counted |")
        a("|---|---:|---|---|---|")
        for r in g["rows"]:
            cnt = (f"no: the same money as {r['same_as']}" if r["same_as"]
                   else f"apart: ends {r['lasts']}" if r["lasts"] else "yes")
            a(f"| {r['id']} {_cell(r['title'], 80)} | {r['usd_day']:.2f} | {r['basis']} | {r['status']} | {cnt} |")
        a("")
    a("- **Today's answer** goes in findings.json `goal` (step 2b): one step with a dollar figure or why there is "
      "none, where you looked for something bigger, and a note on any row above whose money ends or repeats another's.")
    lk = ns.get("looks") or []
    if lk:
        a("- **Looked at before** (moat/opportunities.jsonl; offer a dropped one again only on new facts):")
        for x in lk:
            u = f", {_usd(x['usd_day'], False)}/day" if x.get("usd_day") else ""
            a(f"  - {x.get('day')} {x.get('call')}: {x.get('what')}{u}. {x.get('why')}")


FAM_LONG_DAYS = 28                  # the family lines' longer window: whole weeks to the file's newest day
FAM_WEEK_OVER = 0.9                 # a week is "over" when its trading loss took this share of its rewards or more ...
FAM_WEEK_MIN_USD = 25.0             # ... and came to this many dollars (a $4 loss on $0 of rewards is noise)
FAM_SERIES_WORST = 10               # inside a family: its worst series by the short window's trading, ...
FAM_SERIES_WORST_LONG = 5           # ... its worst by the long window's, ...
FAM_SERIES_BEST = 3                 # ... and its best by the short window's; the rest are summed
FAM_BY_EVENT_UNDER = 4              # a family of fewer series than this is cut by event (Rotten Tomatoes is one series)


def family_brief(day: date, days: int = EDGE_RECENT, long_days: int = FAM_LONG_DAYS) -> dict:
    """For the dashboard's scoreboard (Jack 2026-12-28: "1-5", to "where the
    tax comes from" and "pool share by family"): moat/family_daily.csv over the
    `days` ET days to `day`, by family -- trading (its new fills and its carry
    apart, None where a row has no split), rewards, net and the tax, largest
    trading loss first -- with the book's totals, and the edge watch's own
    verdicts (edge_watch: the last EDGE_RECENT days against the EDGE_BASE
    before). The window ends on the file's newest day when the review has not
    written `day` yet ("to" says which). {} with no row at or before `day`.
    Rewards are MODELLED, trading MEASURED at the day's marks; share is ours
    of the reward pool, from the cycle log.

    Beside it the `long_days` to the same day (Jack 2026-12-28: "Yes", to "28
    days beside 7 in the tax table, plus a count of weeks over 90%": one week
    named two families as losing more than they earned, and over four weeks
    both kept a real net): each family's
    rew_long / pnl_long / net_long / tax_long, its whole weeks counted back
    from that day ("weeks", oldest first), and how many of them lost
    FAM_WEEK_OVER of their rewards or more and FAM_WEEK_MIN_USD or more
    ("weeks_over", of "weeks_read" with a row). A family with rows only in the
    longer window is listed with zeros in the shorter one."""
    rows = _read_rows(os.path.join(MOAT_DIR, "family_daily.csv"))
    have = sorted({r["day"] for r in rows if r.get("day") and r["day"] <= day.isoformat()})
    if not have:
        return {}
    end = date.fromisoformat(have[-1])
    lo = (end - timedelta(days=days - 1)).isoformat()
    long_days = max(days, long_days)
    lo_long = (end - timedelta(days=long_days - 1)).isoformat()
    n_wk = long_days // 7
    S: Dict[str, dict] = {}
    read, read_long = set(), set()
    for r in rows:
        d = r.get("day", "")
        if not lo_long <= d <= end.isoformat():
            continue
        read_long.add(d)
        a = S.setdefault(r["family"], {"rew": 0.0, "pnl": 0.0, "pnl_new": 0.0, "pnl_carry": 0.0, "days": 0, "split": True,
                                       "rew_long": 0.0, "pnl_long": 0.0, "days_long": 0,
                                       "wk": [[0.0, 0.0, 0] for _ in range(n_wk)]})
        a["rew_long"] += _f(r.get("rew"))
        a["pnl_long"] += _f(r.get("pnl"))
        a["days_long"] += 1
        k = (end - date.fromisoformat(d)).days // 7                     # 0 = the newest week
        if k < n_wk:
            a["wk"][k][0] += _f(r.get("rew"))
            a["wk"][k][1] += _f(r.get("pnl"))
            a["wk"][k][2] += 1
        if d < lo:
            continue
        read.add(d)
        a["days"] += 1
        a["rew"] += _f(r.get("rew"))
        a["pnl"] += _f(r.get("pnl"))
        if r.get("pnl_new") in (None, "") or r.get("pnl_carry") in (None, ""):
            a["split"] = False
        else:
            a["pnl_new"] += _f(r["pnl_new"])
            a["pnl_carry"] += _f(r["pnl_carry"])
    def over(rw: float, pn: float) -> bool:
        return pn <= -FAM_WEEK_MIN_USD and -pn >= FAM_WEEK_OVER * rw

    fams = []
    for f, a in S.items():
        weeks = [{"to": (end - timedelta(days=7 * k)).isoformat(), "days": w[2], "rew": round(w[0], 2),
                  "pnl": round(w[1], 2), "tax": round(-w[1] / w[0], 4) if w[0] > 0 else None, "over": over(w[0], w[1])}
                 for k, w in reversed(list(enumerate(a["wk"])))]
        fams.append({"family": f, "days": a["days"], "rew": round(a["rew"], 2), "pnl": round(a["pnl"], 2),
                     "pnl_new": round(a["pnl_new"], 2) if a["split"] and a["days"] else None,
                     "pnl_carry": round(a["pnl_carry"], 2) if a["split"] and a["days"] else None,
                     "net": round(a["rew"] + a["pnl"], 2),
                     "tax": round(-a["pnl"] / a["rew"], 4) if a["rew"] > 0 else None,
                     "days_long": a["days_long"], "rew_long": round(a["rew_long"], 2),
                     "pnl_long": round(a["pnl_long"], 2), "net_long": round(a["rew_long"] + a["pnl_long"], 2),
                     "tax_long": round(-a["pnl_long"] / a["rew_long"], 4) if a["rew_long"] > 0 else None,
                     "weeks": weeks, "weeks_over": sum(1 for w in weeks if w["over"]),
                     "weeks_read": sum(1 for w in weeks if w["days"])})
    fams.sort(key=lambda x: (x["pnl"], x["family"]))
    rew, pnl = sum(a["rew"] for a in S.values()), sum(a["pnl"] for a in S.values())
    rew_l, pnl_l = sum(a["rew_long"] for a in S.values()), sum(a["pnl_long"] for a in S.values())
    edge = []
    for e in edge_watch(rows, end):
        a, b = e["recent"], e["base"]
        edge.append({"family": e["family"], "verdict": e["verdict"], "lead": e["lead"],
                     "share_ratio": e["share_ratio"], "rew_per_1k_ratio": e["rew_per_1k_ratio"],
                     "share": a.get("share"), "share_base": b.get("share"),
                     "rew_per_1k": a.get("rew_per_1k"), "rew_per_1k_base": b.get("rew_per_1k"), "rew": a.get("rew")})
    return {"to": end.isoformat(), "from": lo, "days": days, "days_read": len(read),
            "book": {"rew": round(rew, 2), "pnl": round(pnl, 2), "net": round(rew + pnl, 2),
                     "tax": round(-pnl / rew, 4) if rew > 0 else None},
            "long_days": long_days, "long_from": lo_long, "long_days_read": len(read_long), "weeks": n_wk,
            "week_over": FAM_WEEK_OVER, "week_min_usd": FAM_WEEK_MIN_USD,
            "book_long": {"rew": round(rew_l, 2), "pnl": round(pnl_l, 2), "net": round(rew_l + pnl_l, 2),
                          "tax": round(-pnl_l / rew_l, 4) if rew_l > 0 else None},
            "fams": fams, "edge": edge, "edge_days": [EDGE_RECENT, EDGE_BASE]}


def family_series(day: date, days: int = EDGE_RECENT, long_days: int = FAM_LONG_DAYS) -> dict:
    """What is inside each family's line (Jack 2026-12-28: "Yes", to "tap a
    family to see its series": the table said what a family lost and not
    where). The day archives over the `long_days` ET days to `day`, summed by
    family (the family file's own grouping) and series: trading with its new
    fills and its carry (cr + cs) apart, rewards, net, the tax and contracts
    over the last `days`, and trading, rewards, net and the tax over all of
    them. A family of fewer than FAM_BY_EVENT_UNDER series is cut by event
    ("by" says which). Kept per family: its FAM_SERIES_WORST worst by the
    short window's trading, its FAM_SERIES_WORST_LONG worst by the long one's
    and its FAM_SERIES_BEST best; the rest are summed in "other", and "sum" is
    all of them, so the rows tie to the family's line. Days whose archive is
    missing or not ok are left out and named. Rewards MODELLED, trading
    MEASURED at the day's marks."""
    long_days = max(days, long_days)
    lo = (day - timedelta(days=days - 1)).isoformat()
    keys = ("pnl", "carry", "rew", "cts", "pnl_long", "rew_long")
    S: Dict[str, Dict[str, Dict[str, Dict[str, float]]]] = {}
    read, missing = [], []
    for i in range(long_days):
        iso = (day - timedelta(days=long_days - 1 - i)).isoformat()
        blob = load_archive(iso)
        if blob is None or not blob.get("ok", True):
            missing.append(iso)
            continue
        read.append(iso)
        for t, v in market_rows(blob):
            fam = S.setdefault(_fam_key(t), {"series": {}, "event": {}})
            for by, name in (("series", series_of(t)), ("event", event_of(t))):
                a = fam[by].setdefault(name, dict.fromkeys(keys, 0.0))
                a["pnl_long"] += _f(v.get("pnl"))
                a["rew_long"] += _f(v.get("rew"))
                if iso >= lo:
                    a["pnl"] += _f(v.get("pnl"))
                    a["carry"] += _f(v.get("cr")) + _f(v.get("cs"))
                    a["rew"] += _f(v.get("rew"))
                    a["cts"] += _f(v.get("cts"))

    def tax(pn: float, rw: float) -> Optional[float]:
        return round(-pn / rw, 4) if rw > 0 else None

    def line(name: str, a: dict) -> dict:
        return {"name": name, "pnl": round(a["pnl"], 2), "pnl_new": round(a["pnl"] - a["carry"], 2),
                "pnl_carry": round(a["carry"], 2), "rew": round(a["rew"], 2), "net": round(a["rew"] + a["pnl"], 2),
                "tax": tax(a["pnl"], a["rew"]), "cts": round(a["cts"]),
                "pnl_long": round(a["pnl_long"], 2), "rew_long": round(a["rew_long"], 2),
                "net_long": round(a["rew_long"] + a["pnl_long"], 2), "tax_long": tax(a["pnl_long"], a["rew_long"])}

    fams = {}
    for f, g in S.items():
        by = "event" if len(g["series"]) < FAM_BY_EVENT_UNDER else "series"
        rows = [line(n, a) for n, a in g[by].items()]
        live = [r for r in rows if any(abs(r[k]) >= 0.005 for k in ("pnl", "rew", "pnl_long", "rew_long"))]
        short = sorted(live, key=lambda r: (r["pnl"], r["name"]))
        keep = {r["name"] for r in short[:FAM_SERIES_WORST]}
        keep |= {r["name"] for r in sorted(live, key=lambda r: (r["pnl_long"], r["name"]))[:FAM_SERIES_WORST_LONG]}
        keep |= {r["name"] for r in short[::-1][:FAM_SERIES_BEST] if r["pnl"] > 0}
        rest = [r for r in live if r["name"] not in keep]
        tot = {k: round(sum(a[k] for a in g[by].values()), 2) for k in ("pnl", "rew", "pnl_long", "rew_long")}
        fams[f] = {"by": by, "n": len(live), "rows": [r for r in short if r["name"] in keep],
                   "other": {"n": len(rest), **{k: round(sum(r[k] for r in rest), 2)
                                                for k in ("pnl", "rew", "pnl_long", "rew_long")}},
                   "sum": dict(tot, net=round(tot["rew"] + tot["pnl"], 2), tax=tax(tot["pnl"], tot["rew"]),
                               net_long=round(tot["rew_long"] + tot["pnl_long"], 2),
                               tax_long=tax(tot["pnl_long"], tot["rew_long"]))}
    return {"to": day.isoformat(), "from": lo, "days": days, "long_days": long_days,
            "days_read": sum(1 for d in read if d >= lo), "long_days_read": len(read), "missing": missing, "fams": fams}


def firm_brief(day: date, risk_days: int = 30) -> dict:
    """The dashboard scoreboard's two firm lines (imm_dash_cards; Jack
    2026-12-28: "Build all", to "progress to 2x" and "risk line"), on
    sec_northstar's own rows and rules so the page and the review cannot
    disagree: the profit run-rate over the plan's window against the baseline
    and the working milestone, and the risk: the drawdown from the peak now and,
    over the last `risk_days` mornings, the worst day, the deepest drawdown and
    the days green. MEASURED (the portfolio digest's 07:00 ET rows; profit =
    account - deposits + withdrawals). {} without rows."""
    plan, _err = _northstar_plan()
    target = _f((plan or {}).get("target_multiple"), NORTHSTAR_TARGET) or NORTHSTAR_TARGET
    ms = _ns_milestone(plan, target)
    win = _ns_window(plan)
    rows = firm_rows(day.isoformat())
    if not rows:
        return {}
    last = rows[-1]
    out: dict = {"as_of": last["d"], "window_days": win, "account_value": last["av"]}
    rw = firm_rate(rows, "profit", win) or {}
    bl = (plan or {}).get("baseline")
    if isinstance(bl, dict) and bl.get("usd_day") is not None:
        base, src = _f(bl.get("usd_day")), "plan"
    else:
        b = firm_rate(rows, "profit", win, end=NORTHSTAR_BASELINE_DAY)
        base, src = (b["usd_day"] if b else None), "provisional"
    if rw:
        out["rate"] = {k: rw[k] for k in ("usd_day", "days", "from", "to", "full")}
    if base and base > 0:
        out["baseline"] = {"usd_day": round(base, 2), "source": src}
        out["milestone"] = {"multiple": ms, "usd_day": round(base * ms, 2)}
        if rw:
            out["multiple"] = round(rw["usd_day"] / base, 3)
            out["milestone"]["reached"] = out["multiple"] >= ms
    daily = firm_daily(rows, "profit")
    vals = [v for _, v in daily][-risk_days:]
    if vals:
        st = window_stats(vals)
        worst_day = min(daily[-risk_days:], key=lambda x: x[1])[0]
        out["risk"] = {"days": st["n"], "worst": st["worst"], "worst_day": worst_day, "max_dd": st["max_dd"],
                       "green": st["green"], "mean": st["mean"]}
    rec = [r for r in rows if r["profit"] is not None]
    if rec:
        peak = max(rec, key=lambda r: r["profit"])
        out["peak"] = {"d": peak["d"]}
        out["drawdown_now"] = round(rec[-1]["profit"] - peak["profit"], 2)
    return out


def northstar_ingest(day: date, entries: list, first_time) -> dict:
    """findings.json "northstar_milestones": milestones moved or added in
    moat/northstar.json. An entry names its "workstream" and "milestone" and sets
    any of "status" (todo, in_progress, done, blocked, dropped), "due" and
    "note"; a new milestone also has a "title". An entry with no "milestone"
    restates the workstream's "now". Each change goes once to
    moat/northstar_log.jsonl; a bad entry is rejected with the reason."""
    res: dict = {"updated": [], "added": [], "rejected": []}
    entries = [e for e in entries or [] if isinstance(e, dict)][:20]
    if not entries:
        return res
    plan, err = _northstar_plan()
    if plan is None or not isinstance(plan.get("workstreams"), list):
        res["rejected"] = [{"entry": e, "why": err or "no moat/northstar.json plan to update"} for e in entries]
        return res
    iso = day.isoformat()
    ws_by = {str(w.get("id")): w for w in plan["workstreams"] if isinstance(w, dict) and w.get("id")}
    log: List[dict] = []
    for e in entries:
        wid = str(e.get("workstream") or "")
        w = ws_by.get(wid)
        st = e.get("status")
        mid = str(e.get("milestone") or "").strip()[:40]
        if w is None:
            res["rejected"].append({"entry": e, "why": f"unknown workstream {wid!r}: one of {sorted(ws_by)}"})
            continue
        if st is not None and st not in NORTHSTAR_MS_STATUSES:
            res["rejected"].append({"entry": e, "why": f"status must be one of {', '.join(NORTHSTAR_MS_STATUSES)}"})
            continue
        if not mid and not e.get("now"):
            res["rejected"].append({"entry": e, "why": "names no milestone and no now"})
            continue
        ms = w.setdefault("milestones", [])
        m = next((x for x in ms if isinstance(x, dict) and str(x.get("id")) == mid), None) if mid else None
        if mid and m is None and not e.get("title"):
            res["rejected"].append({"entry": e, "why": f"no milestone {mid!r} in {wid}: a new one needs a title"})
            continue
        if not first_time("northstar_ms", e):
            continue
        note = str(e.get("note") or "")[:300]
        if not mid:
            old = w.get("now")
            w["now"], w["now_on"] = str(e["now"])[:300], iso
            log.append({"day": iso, "workstream": wid, "field": "now", "from": old, "to": w["now"], "note": note})
            res["updated"].append(wid)
            continue
        if m is None:
            m = {"id": mid, "title": str(e["title"])[:200], "status": st or "todo", "added": iso}
            ms.append(m)
            old = None
            res["added"].append(f"{wid}/{mid}")
        else:
            old = m.get("status")
            if e.get("title"):
                m["title"] = str(e["title"])[:200]
            if st:
                m["status"] = st
            res["updated"].append(f"{wid}/{mid}")
        if m.get("status") == "done" and old != "done":
            m["done_on"] = iso
        if _iso_day(e.get("due")):
            m["due"] = _iso_day(e.get("due"))
        if note:
            m["note"] = note
        m["updated"] = iso
        log.append({"day": iso, "workstream": wid, "milestone": mid, "from": old, "to": m.get("status"),
                    "note": note})
    if log:
        plan["updated"] = iso
        _write_json(northstar_path(), plan)
        with open(northstar_log_path(), "a", encoding="utf-8") as fh:
            for x in log:
                fh.write(json.dumps(x, sort_keys=True, default=str) + "\n")
    return res


# ---------------------------------------------------------------------------
# The trading tax, two ways (section 0b): as measured, and without the losses
# the review tagged as incidents
# ---------------------------------------------------------------------------
# A study of four weeks of trading (2026-12-07) found much of the loss in a
# few one-off incidents, each with a mechanism of its own (a wave's inventory
# re-marked, a public vote's final round, a one-way burst at a size knob, one
# order far through the mid) and by then a rule against it. Read as one number,
# the tax mixes those with the steady cost of making markets: a fixed incident
# reads as the tax improving, a new mechanism as drift. The registry
# (moat/incidents.json, private) names each incident by its scope; section 0b
# reads the tax both ways, the incident rate, and the losses no incident covers
# yet, for the review to judge (skill step 4). IMM_REVIEW_TAX_SPLIT=0 turns it off.
# AN INCIDENT'S INVENTORY OUTLIVES ITS FILLS (R-261222-07). INC-261128-01's scope ends on
# 11/29 with its fills, and its strikes re-marked for weeks after: about -$41/day of a ruled
# incident read as the run-rate of making markets, and named itself an untagged loss with no
# fill that day. A scope's `carry_to` (an ET day, on or after `to`) carries its markets'
# re-marks and settlements (cr + cs) to the incident up to that day. What they trade new
# after `to` stays ordinary, so a rule that did not hold still shows. The tax without the
# incidents keeps its meaning; without their carry too is a third figure.
# IMM_REVIEW_INCIDENT_CARRY=0 reads the tax as before.
# A RULED INCIDENT'S RULE IS MEASURED (R-261221-11). "Ruled" only says a rule went live;
# rules_since reads the incident's selectors from the day after on, new fills only: held,
# recurred or untested, with its numbers. IMM_REVIEW_RULES_SINCE=0 turns it off.

TAX_SPLIT_DAYS = 28                 # 4 whole weeks to the review day
TAX_CANDIDATE_USD = 250.0           # an untagged series-day that lost at least this much ...
TAX_CANDIDATE_REW_X = 1.0           # ... and more than this many times its own rewards that day
TAX_CANDIDATES_SHOWN = 10
RULES_SINCE_DAYS = 60               # a rule is read over at most this many days to the review day
RULES_SINCE_REF_DAYS = 14           # an incident with no first day: its last this many
RULES_SINCE_MIN_CTS = 1000.0        # a rule that met fewer contracts since is untested
RULES_SINCE_RECUR_USD = 250.0       # a day since whose new fills lost this much, and half ...
RULES_SINCE_RECUR_X = 0.5           # ... of the incident's worst day, is the loss come back
INCIDENT_STATUSES = ("open", "ruled", "dropped")
INCIDENT_TAGGING = ("open", "ruled")       # "dropped": judged ordinary after all; kept for the record
# THE NEXT TEST (R-261227-10; Jack 2026-12-28: "Do 2-11"). An untested rule said nothing about
# when it could be tested: on 12/27 five of twelve were untested and no line said what would
# change that. A ruled incident may carry:
#   next_test       the ET day its flow is next expected;
#   next_test_what  one line: what brings the flow back, and how sure the day is;
#   test_scope      the selectors of the markets that test the rule, when the incident's own
#                   are finished (one settled event, a yearly award): the since-window reads
#                   these, the incident's own days and its tax tagging are untouched.
# An untested rule on or past its day is DUE, a finding; before it, waiting; with none, undated.
# IMM_REVIEW_INCIDENT_NEXT_TEST=0 reads none of the three.
def _next_test_on() -> bool:
    return os.environ.get("IMM_REVIEW_INCIDENT_NEXT_TEST", "1").strip() != "0"


_SCOPE_LISTS = ("series", "events", "prefixes")
_SCOPE_KEYS = _SCOPE_LISTS + ("series_re", "from", "to", "carry_to")


def incidents_path() -> str:
    return os.path.join(MOAT_DIR, "incidents.json")


def incidents_log_path() -> str:
    return os.path.join(MOAT_DIR, "incidents_log.jsonl")


def _et_day_arg(v) -> Optional[str]:
    """An ET day written as YYYY-MM-DD, else None (a timestamp is not a day)."""
    return _iso_day(v) if isinstance(v, str) and len(v.strip()) == 10 else None


def _incident_scope(e: dict) -> Tuple[dict, Optional[str]]:
    """(the scope keys an incident or a findings.json entry gives, an error or
    None). The keys come from its "scope" object, or the same keys at its top
    level: series, events and prefixes (lists; a market is in scope when its
    series is listed, its ticker is a listed event's or starts with a listed
    prefix), series_re (a regex searched in the series: anchor it), from and to
    (ET days, inclusive; null for no bound), and carry_to (the ET day its
    inventory's re-marks still count to; null for none). Only the keys given
    come back."""
    src = dict(e["scope"]) if isinstance(e.get("scope"), dict) else {}
    src.update({k: e[k] for k in _SCOPE_KEYS if k in e})
    out: dict = {}
    for k in _SCOPE_LISTS:
        if k in src:
            v = src[k]
            v = [v] if isinstance(v, str) else v if isinstance(v, list) else []
            out[k] = sorted({str(x).strip().upper() for x in v if str(x).strip()})[:200]
    if "series_re" in src:
        rx = str(src.get("series_re") or "").strip()[:200]
        if rx:
            try:
                re.compile(rx)
            except re.error as err:
                return out, f"series_re {rx!r} is not a regex: {err}"
        out["series_re"] = rx or None
    for k in ("from", "to", "carry_to"):
        if k in src:
            raw = src[k]
            if raw in (None, ""):
                out[k] = None
            elif _et_day_arg(raw):
                out[k] = _et_day_arg(raw)
            else:
                return out, f"{k} {raw!r} is not an ET day (YYYY-MM-DD)"
    return out, None


def _scope_problem(sc: dict) -> Optional[str]:
    if not any(sc.get(k) for k in _SCOPE_LISTS + ("series_re",)):
        return "its scope selects nothing: give series, series_re, events or prefixes"
    if sc.get("from") and sc.get("to") and sc["from"] > sc["to"]:
        return f"from {sc['from']} is after to {sc['to']}"
    if sc.get("carry_to") and not sc.get("to"):
        return "carry_to needs a to: it carries the inventory held after the scope's last day"
    if sc.get("carry_to") and sc["carry_to"] < sc["to"]:
        return f"carry_to {sc['carry_to']} is before to {sc['to']}"
    return None


def _scope_test(sc: dict):
    """A test (ET day, ticker) -> bool for a scope, or None when it selects no market."""
    series = frozenset(sc.get("series") or ())
    events = frozenset(sc.get("events") or ())
    ev_pre = tuple(x + "-" for x in events)
    prefixes = tuple(sc.get("prefixes") or ())
    rx = re.compile(sc["series_re"]) if sc.get("series_re") else None
    if not (series or events or prefixes or rx):
        return None
    lo, hi = sc.get("from"), sc.get("to")

    def test(iso: str, t: str) -> bool:
        if (lo and iso < lo) or (hi and iso > hi):
            return False
        s = series_of(t)
        return (s in series or (rx is not None and rx.search(s) is not None) or t in events
                or t.startswith(ev_pre) or t.startswith(prefixes))
    return test


def _carry_test(sc: dict):
    """The scope test of the days after `to` whose carry is still the incident's, or None."""
    if (os.environ.get("IMM_REVIEW_INCIDENT_CARRY", "1").strip() == "0" or not sc.get("carry_to")
            or not sc.get("to") or sc["carry_to"] <= sc["to"]):
        return None
    after = (date.fromisoformat(sc["to"]) + timedelta(days=1)).isoformat()
    return _scope_test(dict(sc, **{"from": after, "to": sc["carry_to"]}))


def _incident_registry() -> Tuple[Optional[dict], Optional[str]]:
    """(moat/incidents.json, an error); (None, None) while there is none."""
    p = incidents_path()
    if not os.path.exists(p):
        return None, None
    reg = _load_json(p)
    if not isinstance(reg, dict) or not isinstance(reg.get("incidents"), list):
        return None, 'moat/incidents.json is not a registry ({"version": 1, "incidents": [...]})'
    return reg, None


def _tagging_incidents(reg: Optional[dict]) -> Tuple[List[Tuple[dict, Any, dict]], List[str]]:
    """[(incident, its scope test, its scope)] for the incidents that tag losses
    (open or ruled), in registry order, and why any other can't."""
    out, errs = [], []
    for x in (reg or {}).get("incidents") or []:
        if not isinstance(x, dict):
            continue
        st = x.get("status") or "open"
        if st not in INCIDENT_STATUSES:
            errs.append(f"{x.get('id')}: status {st!r} is not one of {', '.join(INCIDENT_STATUSES)}")
            continue
        if st not in INCIDENT_TAGGING:
            continue
        sc, err = _incident_scope({"scope": x.get("scope") or {}})
        test = None if err else _scope_test(sc)
        if test is None:
            errs.append(f"{x.get('id')}: {err or 'its scope selects no market'}")
            continue
        out.append((x, test, sc))
    return out, errs


def tax_split(day: date, days: int = TAX_SPLIT_DAYS) -> dict:
    """The trading tax over the `days` ET days to `day`, two ways: as measured
    (-trading / rewards), and without the market-days inside a tagged incident
    (rewards kept whole: the incidents' markets earned them). Also each
    incident's trading in the window, the count ruled and open, and the
    untagged candidates: series-days outside every incident that lost
    TAX_CANDIDATE_USD or more and over TAX_CANDIDATE_REW_X times their own
    rewards, each split into new fills and carry (cr + cs). The review day's
    candidates always show (up to TAX_CANDIDATES_SHOWN), then the window's
    largest before it. One in a ruled incident's selectors after its rule
    went live, whose new fills lost at least half of it, is marked "recurs":
    the rule did not hold (a loss that is mostly carry is the old inventory
    moving). A market-day counts in the first incident whose
    scope holds it; past every scope, its carry alone counts in the first
    whose carry_to reaches it (carry_usd, tax_ex_carry), and leaves the
    candidates. Days whose archive is missing or not ok are left out, as in
    the scorecard's windows."""
    lo = day - timedelta(days=days - 1)
    reg, reg_err = _incident_registry()
    incs, errs = _tagging_incidents(reg)
    if reg_err:
        errs.insert(0, reg_err)
    rew = pnl = 0.0
    carries = [(x, ct) for x, _, sc in incs for ct in [_carry_test(sc)] if ct is not None]
    per: Dict[str, dict] = {}
    held: Dict[str, float] = defaultdict(float)          # incident -> its inventory's carry after its scope
    # (day, series) -> [trading, rewards, markets that traded, carry: cr + cs, held from before the day]
    sd: Dict[Tuple[str, str], list] = defaultdict(lambda: [0.0, 0.0, 0, 0.0])
    read, missing, not_ok = [], [], []
    for i in range(days):
        iso = (lo + timedelta(days=i)).isoformat()
        blob = load_archive(iso)
        if blob is None:
            missing.append(iso)
            continue
        if not blob.get("ok", True):
            not_ok.append(iso)
            continue
        read.append(iso)
        for t, v in market_rows(blob):
            r, p = _f(v.get("rew")), _f(v.get("pnl"))
            rew += r
            pnl += p
            hit = next((x for x, test, _ in incs if test(iso, t)), None)
            if hit is not None:
                a = per.setdefault(str(hit.get("id")), {"usd": 0.0, "rew": 0.0, "days": set()})
                a["usd"] += p
                a["rew"] += r
                if p:
                    a["days"].add(iso)
            else:
                c = _f(v.get("cr")) + _f(v.get("cs"))
                own = next((x for x, ct in carries if ct(iso, t)), None) if c else None
                if own is not None:
                    held[str(own.get("id"))] += c
                    p, c = p - c, 0.0
                a = sd[(iso, series_of(t))]
                a[0] += p
                a[1] += r
                a[2] += 1 if p else 0
                a[3] += c
    n = len(read)
    out: dict = {"days": days, "from": lo.isoformat(), "to": day.isoformat(), "days_read": n,
                 "missing": missing, "not_ok": not_ok,
                 "basis": "rewards MODELLED (the bot's estimator, before the payout floor); trading MEASURED, "
                          "marked at the last trade (the day archive); $/day over the days read",
                 "registry": {"exists": reg is not None or bool(reg_err),
                              "n": len((reg or {}).get("incidents") or []),
                              "tagging": len(incs), "errors": errs[:10]}}
    if not n:
        return out
    by_id = {str(x.get("id")): x for x, _, _ in incs}
    rows = []
    for iid in list(per) + [i for i in held if i not in per]:
        a = per.get(iid) or {"usd": 0.0, "rew": 0.0, "days": set()}
        if abs(a["usd"]) < 1.0 and abs(held.get(iid, 0.0)) < 1.0:
            continue
        x = by_id.get(iid) or {}
        ds = sorted(a["days"])
        rows.append({"id": iid, "title": x.get("title"), "status": x.get("status") or "open", "rule": x.get("rule"),
                     "rule_live": x.get("rule_live"), "usd": round(a["usd"], 2), "rew": round(a["rew"], 2),
                     "days": len(ds), "first": ds[0] if ds else None, "last": ds[-1] if ds else None})
        if iid in held:
            rows[-1]["carry_usd"] = round(held[iid], 2)
    rows.sort(key=lambda r: (r["usd"], r["id"]))
    tagged = sum(a["usd"] for a in per.values())
    ruled = sum(a["usd"] for iid, a in per.items() if (by_id.get(iid) or {}).get("status") == "ruled")

    def tax(p: float) -> Optional[float]:
        return round(-p / rew, 3) if rew > 0 else None

    out.update({"rew_day": round(rew / n, 2), "pnl_day": round(pnl / n, 2), "tax": tax(pnl),
                "incident_usd": round(tagged, 2), "incident_usd_day": round(tagged / n, 2),
                "pnl_ex_day": round((pnl - tagged) / n, 2), "tax_ex": tax(pnl - tagged),
                "tax_ex_ruled": tax(pnl - ruled)})
    if held:
        carried = sum(held.values())
        out.update({"carry_usd": round(carried, 2), "carry_usd_day": round(carried / n, 2),
                    "tax_ex_carry": tax(pnl - tagged - carried)})
    cost = [r for r in rows if abs(r["usd"]) >= 1.0]            # not one with only its inventory left in the window
    out["incidents"] = {"n": len(cost), "n_ruled": sum(1 for r in cost if r["status"] == "ruled"),
                        "n_open": sum(1 for r in cost if r["status"] == "open"),
                        "usd": round(sum(r["usd"] for r in rows), 2),
                        "usd_ruled": round(sum(r["usd"] for r in rows if r["status"] == "ruled"), 2),
                        "usd_open": round(sum(r["usd"] for r in rows if r["status"] == "open"), 2),
                        "rows": rows[:20]}
    # each with its split: new fills (a quoting question) and carry (a sizing or exit question)
    cands = [{"day": d, "series": s, "usd": round(a[0], 2), "rew": round(a[1], 2), "markets": a[2],
              "new": round(a[0] - a[3], 2), "carry": round(a[3], 2)}
             for (d, s), a in sd.items() if a[0] <= -TAX_CANDIDATE_USD and -a[0] > TAX_CANDIDATE_REW_X * a[1]]
    cands.sort(key=lambda c: (c["usd"], c["day"], c["series"]))
    # a ruled incident's selectors, without its days: a loss there after the rule went live recurs
    undated = []
    for x, _, sc in incs:
        since = _et_day_arg(x.get("rule_live")) or (
            (date.fromisoformat(sc["to"]) + timedelta(days=1)).isoformat() if sc.get("to") else None)
        if (x.get("status") or "open") == "ruled" and since:
            undated.append((str(x.get("id")), since, _scope_test(dict(sc, **{"from": None, "to": None}))))
    # the review day's always show; then the window's largest before it, judged on their own day
    today = day.isoformat()
    shown = ([c for c in cands if c["day"] == today][:TAX_CANDIDATES_SHOWN]
             + [c for c in cands if c["day"] != today][:TAX_CANDIDATES_SHOWN])
    for c in shown:
        c["today"] = c["day"] == today
        c["family"] = family_of(c["series"])[0]
        c["recurs"] = next((iid for iid, since, test in undated
                            if c["day"] >= since and c["new"] <= c["usd"] / 2 and test(c["day"], c["series"])), None)
    out["candidates"] = shown
    out["n_candidates"] = len(cands)
    out["n_today"] = sum(1 for c in cands if c["day"] == today)
    out["candidates_usd"] = round(sum(c["usd"] for c in cands), 2)
    return out


def rules_since(day: date) -> dict:
    """Did each ruled incident's rule hold? Its selectors, without their days, from
    the day after both the rule went live and its scope ended (a rule goes live
    mid-day, so that day is in neither side) to `day`, over at most
    RULES_SINCE_DAYS. Only new fills are read: a rule stops fills, and the
    inventory they left re-marks for weeks. The verdict:
      recurred  a day's new fills lost RULES_SINCE_RECUR_USD or more, and
                RULES_SINCE_RECUR_X of the incident's own worst day;
      untested  none did, on under RULES_SINCE_MIN_CTS contracts or with no
                rewards (the markets ended, or only their inventory trades);
      held      none did, on more.
    Held is about that loss, not the series: its own cents a contract say the rest."""
    reg, _ = _incident_registry()
    incs, _ = _tagging_incidents(reg)
    end = day.isoformat()
    nt_on = _next_test_on()
    todo = []
    for x, _, sc in incs:
        live = _et_day_arg(x.get("rule_live"))
        if x.get("status") != "ruled" or not live:
            continue
        to = sc.get("to") or (date.fromisoformat(live) - timedelta(days=1)).isoformat()
        lo = sc.get("from") or (date.fromisoformat(to) - timedelta(days=RULES_SINCE_REF_DAYS - 1)).isoformat()
        after = (date.fromisoformat(max(live, to)) + timedelta(days=1)).isoformat()
        after = max(after, (day - timedelta(days=RULES_SINCE_DAYS - 1)).isoformat())
        own = _scope_test(dict(sc, **{"from": None, "to": None}))
        tsc = x.get("test_scope") if nt_on and isinstance(x.get("test_scope"), dict) else None
        wide = _scope_test({k: tsc.get(k) for k in _SCOPE_LISTS + ("series_re",)}) if tsc else None
        todo.append((x, own, lo, to, after,
                     {k: {"new": 0.0, "cts": 0.0, "rew": 0.0, "days": 0, "worst": 0.0, "worst_day": None}
                      for k in ("then", "since")}, wide))
    for iso in [d for d in archive_days() if d <= end]:
        # the incident's own days read its own markets; the days since read the test scope when it has one
        want = [((q[1], q[5]["then"]) if q[2] <= iso <= q[3] else (q[6] or q[1], q[5]["since"])) for q in todo
                if q[2] <= iso <= q[3] or iso >= q[4]]
        blob = load_archive(iso) if want else None
        if not blob or not blob.get("ok", True):
            continue
        rows = [(t, _f(v.get("pnl")) - _f(v.get("cr")) - _f(v.get("cs")), _f(v.get("cts")), _f(v.get("rew")))
                for t, v in market_rows(blob)]
        for test, a in want:
            mine = [r for r in rows if test(iso, r[0])]
            new = sum(r[1] for r in mine)
            a["days"] += 1
            a["new"] += new
            a["cts"] += sum(r[2] for r in mine)
            a["rew"] += sum(r[3] for r in mine)
            if new < a["worst"]:
                a["worst"], a["worst_day"] = new, iso
    out = []
    for x, _, _, _, after, w, wide in todo:
        then, since = w["then"], w["since"]
        bar = max(RULES_SINCE_RECUR_USD, -RULES_SINCE_RECUR_X * then["worst"])
        verdict = ("recurred" if -since["worst"] >= bar else
                   "untested" if since["cts"] < RULES_SINCE_MIN_CTS or since["rew"] < 1.0 else "held")
        nt: dict = {}
        if nt_on:
            nd = _et_day_arg(x.get("next_test"))
            nt = {"next_test": nd, "next_test_what": str(x.get("next_test_what") or "").strip()[:200] or None,
                  "test_scope": bool(wide),
                  "test": None if verdict != "untested" else "undated" if not nd else "due" if nd <= end else "waiting"}
        out.append({"id": x.get("id"), "title": x.get("title"), "rule_live": x.get("rule_live"), "from": after,
                    "verdict": verdict, **nt,
                    **{k: dict(a, new=round(a["new"], 2), cts=round(a["cts"]), rew=round(a["rew"], 2),
                               worst=round(a["worst"], 2),
                               c=round(100 * a["new"] / a["cts"], 1) if a["cts"] else None)
                       for k, a in w.items()}})
    return {"to": end, "n": len(out), "rows": out}


def _next_incident_id(iso: str, have) -> str:
    pre = f"INC-{iso[2:4]}{iso[5:7]}{iso[8:10]}-"
    n = 1
    while f"{pre}{n:02d}" in have:
        n += 1
    return f"{pre}{n:02d}"


def incidents_ingest(day: date, entries: list, first_time) -> dict:
    """findings.json "incidents": tag a loss as an incident, or update one, in
    moat/incidents.json. A new incident has a "title" and a scope (series,
    series_re, events or prefixes; from and to), and may have an "id", a
    "mechanism", a "status" (open, ruled, dropped; open by default), the "rule"
    and the day it went live ("rule_live"), and a "source". An update names an
    existing "id" and sets any of those, or scope keys (each replaces that key):
    "to" ends the scope, the day before the rule went live. A ruled incident
    names its rule. Each change goes once to moat/incidents_log.jsonl; a bad
    entry is rejected with the reason."""
    res: dict = {"added": [], "updated": [], "rejected": []}
    entries = [e for e in entries or [] if isinstance(e, dict)][:20]
    if not entries:
        return res
    reg, err = _incident_registry()
    if err:                            # never overwrite a registry this can't read
        res["rejected"] = [{"entry": e, "why": err} for e in entries]
        return res
    reg = reg if reg is not None else {"version": 1, "incidents": []}
    iso = day.isoformat()
    incs = reg["incidents"]
    by_id = {str(x.get("id")): x for x in incs if isinstance(x, dict) and x.get("id")}
    log: List[dict] = []
    for e in entries:
        iid = str(e.get("id") or "").strip()[:60]
        st = e.get("status")
        cur = by_id.get(iid) if iid else None
        sc, why = _incident_scope(e)
        new_sc = dict((cur or {}).get("scope") or {}, **sc)
        rule = str(e.get("rule") or "").strip() or (cur or {}).get("rule")
        if why is None and st is not None and st not in INCIDENT_STATUSES:
            why = f"status must be one of {', '.join(INCIDENT_STATUSES)}"
        if why is None and e.get("rule_live") not in (None, "") and not _et_day_arg(e.get("rule_live")):
            why = f"rule_live {e.get('rule_live')!r} is not an ET day (YYYY-MM-DD)"
        if why is None and e.get("next_test") not in (None, "") and not _et_day_arg(e.get("next_test")):
            why = f"next_test {e.get('next_test')!r} is not an ET day (YYYY-MM-DD)"
        tsc = None
        if why is None and e.get("test_scope") is not None:
            if not isinstance(e["test_scope"], dict):
                why = "test_scope is an object of selectors (series, series_re, events, prefixes)"
            else:
                tsc, why = _incident_scope({"scope": e["test_scope"]})
                tsc = {k: v for k, v in tsc.items() if k in _SCOPE_LISTS + ("series_re",) and v}
                if why is None and not tsc:
                    why = "test_scope selects nothing: give series, series_re, events or prefixes"
        if why is None and iid and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", iid):
            why = f"id {iid!r}: letters, digits, '-', '_' and '.' only"
        if why is None and cur is None and not str(e.get("title") or "").strip():
            why = f"no incident {iid!r}: a new one needs a title and a scope" if iid else "a new incident needs a title"
        if why is None:
            why = _scope_problem(new_sc)
        if why is None and (st or (cur or {}).get("status")) == "ruled" and not rule:
            why = "a ruled incident names its rule"
        if why:
            res["rejected"].append({"entry": e, "why": why})
            continue
        if not first_time("incidents", e):
            continue
        fields = {k: str(e[k]).strip()[:n] for k, n in (("title", 200), ("mechanism", 600), ("rule", 300),
                                                         ("source", 200)) if str(e.get(k) or "").strip()}
        if st:
            fields["status"] = st
        if e.get("rule_live"):
            fields["rule_live"] = _et_day_arg(e.get("rule_live"))
        if e.get("next_test"):
            fields["next_test"] = _et_day_arg(e.get("next_test"))
        if str(e.get("next_test_what") or "").strip():
            fields["next_test_what"] = str(e["next_test_what"]).strip()[:200]
        if tsc:
            fields["test_scope"] = tsc
        note = str(e.get("note") or "")[:300]
        if cur is None:
            iid = iid or _next_incident_id(new_sc.get("from") or iso, by_id)
            inc = dict({"id": iid, "status": "open", "added": iso, "source": f"daily review {iso}"}, **fields,
                       scope=new_sc)
            incs.append(inc)
            by_id[iid] = inc
            res["added"].append(iid)
            log.append({"day": iso, "id": iid, "op": "add", "from": None,
                        "to": json.loads(json.dumps(inc, default=str)), "note": note})
            continue
        changed = {k: v for k, v in dict(fields, scope=new_sc).items() if cur.get(k) != v}
        if not changed:
            continue
        old = {k: cur.get(k) for k in changed}
        cur.update(changed)
        cur["updated"] = iso
        res["updated"].append(iid)
        log.append({"day": iso, "id": iid, "op": "update", "from": old, "to": changed, "note": note})
    if log:
        reg["updated"] = iso
        reg.setdefault("version", 1)
        _write_json(incidents_path(), reg)
        with open(incidents_log_path(), "a", encoding="utf-8") as fh:
            for x in log:
                fh.write(json.dumps(x, sort_keys=True, default=str) + "\n")
    return res


# ---------------------------------------------------------------------------
# 0b. Our share of Kalshi's whole reward pool (R-261206-16, Jack 2026-12-07).
# The 2x plan rests on two numbers: the trading tax (tax_split, above) and our
# share of the pool, which nothing read daily (the 12/06 pool_v2 rebuild read
# it once). Both halves are MEASURED:
#   - the pool: every program in reward_programs.json (imm_reward_recon's
#     complete daily read of Kalshi's list), each period's full reward spread
#     over the UTC days it overlaps in proportion to the overlap -- pool_v2's
#     method, with no 1-hour clamp: a period under an hour counts in full. A
#     period's reward is its period_rewards entry, else the program's reward,
#     in units of 1e-4 $; a program with no periods is not counted;
#   - our credits: reward_credits.csv's liquidity rows by ET credit date, read
#     as credit_ledger reads them (Kalshi's credit list, pulled every morning);
#   - over whole weeks: the 4 weeks to the review day or to the last credit on
#     file, whichever is earlier (so each holds 4 Sunday batches), and the same
#     4 weeks one window back. Credits trail their periods by about a day.
# The collect appends the review day's row to moat/pool_share.csv once; the
# file is append-only and never rewritten. The program list's pass (~10 s over
# ~90 MB, streamed) is memoised per process and cached on disk by the file's
# size and mtime. IMM_REVIEW_POOL_SHARE=0 turns it off.
# ---------------------------------------------------------------------------
POOL_SHARE_DAYS = 28
POOL_SHARE_COLS = ["day", "pool_usd", "credited_usd", "share", "source"]
POOL_METHOD = 1                      # the disk cache's key: bump it when the pool's method changes
POOL_CHUNK = 4 << 20                 # the streamed read's chunk, in characters
_PROG_REC = re.compile(r'"([^"\\]+)"\s*:\s*\{([^{}]*)\}')
_PROG_TS = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?(?:Z|[+-]00:?00)?$")


def pool_share_path() -> str:
    return os.path.join(MOAT_DIR, "pool_share.csv")


def programs_path() -> str:
    return os.path.join(STATUS_DIR, "reward_programs.json")


def _prog_epoch(v) -> Optional[float]:
    """A period bound -> epoch seconds; a fast path for the file's own UTC form."""
    if isinstance(v, str):
        m = _PROG_TS.match(v)
        if m:
            y, mo, d, h, mi, se, fr = m.groups()
            return float(calendar.timegm((int(y), int(mo), int(d), int(h), int(mi), int(se)))) + (
                float(fr) if fr else 0.0)
    return _ts_of(v)


def _file_sig(path: str) -> Optional[str]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return f"{st.st_size}:{st.st_mtime_ns}"


def stream_programs(path: str, on_record) -> Tuple[int, int]:
    """Each record of reward_programs.json, streamed. The file is {"TICKER":
    {...}, ...} (~90 MB) and a record holds no nested object, so a regex over
    4 MB chunks finds each one whole and json.loads reads it alone: peak memory
    is a chunk, not the file. Calls on_record(ticker, record); returns (records
    read, records that did not parse). Raises ValueError when 4 chunks pass
    with no record (the format changed): the buffer never grows past that."""
    n = bad = 0
    buf = ""
    with open(path, encoding="utf-8", errors="replace") as fh:
        while True:
            ch = fh.read(POOL_CHUNK)
            if not ch:
                break
            buf += ch
            last = 0
            for m in _PROG_REC.finditer(buf):
                last = m.end()
                try:
                    rec = json.loads("{" + m.group(2) + "}")
                except ValueError:
                    bad += 1
                    continue
                n += 1
                on_record(m.group(1), rec)
            buf = buf[last:]
            if len(buf) > 4 * POOL_CHUNK:
                raise ValueError(f"{os.path.basename(path)}: no program record in {len(buf):,} characters "
                                 "(its format changed?)")
    return n, bad


def program_periods(rec: dict) -> Iterable[Tuple[float, float, float]]:
    """(start, end, reward $) for each period of a program with a reward and a
    positive length, as pool_v2 reads them: the period's period_rewards entry,
    else the program's reward, in units of 1e-4 $."""
    pers = rec.get("periods")
    if not isinstance(pers, list):
        return
    prs = rec.get("period_rewards")
    prs = prs if isinstance(prs, list) else None
    for i, p in enumerate(pers):
        r = prs[i] if prs and i < len(prs) else rec.get("reward")
        if r is None or not isinstance(p, (list, tuple)) or len(p) < 2:
            continue
        try:
            usd_ = float(r) / 1e4
        except (TypeError, ValueError):
            continue
        a_, b_ = _prog_epoch(p[0]), _prog_epoch(p[1])
        if a_ is None or b_ is None or not math.isfinite(usd_) or b_ <= a_:
            continue
        yield a_, b_, usd_


def _read_programs(path: str, pool: bool = True, events: Optional[set] = None,
                   series: Optional[set] = None) -> dict:
    """One streamed pass over reward_programs.json (stream_programs): the pool
    by UTC day when `pool`, and, for the events in `events` (their markets
    found by series prefix, then event_of), each market's periods:
    {"events": {event: {ticker: [(start, end), ...]}}}. {"error": ...} when
    the file cannot be read."""
    t0 = time.time()
    full: Dict[int, float] = defaultdict(float)
    nper = [0]
    want = set(events or ())
    pre = set(series or ()) | {e.split("-", 1)[0] for e in want}
    found: Dict[str, Dict[str, list]] = {}

    def on(t: str, rec: dict) -> None:
        ps = None
        if pool:
            ps = list(program_periods(rec))
            for a_, b_, usd_ in ps:
                nper[0] += 1
                ln = b_ - a_
                k = int(a_ // 86400)
                while k * 86400 < b_:
                    ov = min((k + 1) * 86400, b_) - max(k * 86400, a_)
                    if ov > 0:
                        full[k] += usd_ * ov / ln
                    k += 1
        if pre and t.split("-", 1)[0] in pre:
            e = event_of(t)
            if e in want:
                if ps is None:
                    ps = list(program_periods(rec))
                found.setdefault(e, {})[t] = [(a_, b_) for a_, b_, _u in ps]

    try:
        n, bad = stream_programs(path, on)
    except (OSError, ValueError) as e:
        return {"error": f"reward_programs.json unreadable: {type(e).__name__}: {e}"}
    if not n:
        return {"error": "reward_programs.json: no program record read"}
    out = {"records": n, "bad": bad, "secs": round(time.time() - t0, 1), "events": found,
           "at": os.path.getmtime(path) if os.path.exists(path) else None}
    if pool:
        out["periods"] = nper[0]
        out["days"] = {datetime.fromtimestamp(k * 86400, timezone.utc).date().isoformat(): round(v, 4)
                       for k, v in sorted(full.items())}
    return out


def _pool_had(path: str, sig: str) -> Optional[dict]:
    """The pool of this very file, from the process memo or the disk cache."""
    key = (path, sig)
    if key in _POOL_MEMO:
        return _POOL_MEMO[key]
    c = _load_json(os.path.join(REVIEW_DIR, "pool_cache.json"), None)
    if isinstance(c, dict) and c.get("sig") == sig and c.get("method") == POOL_METHOD \
            and isinstance(c.get("days"), dict):
        _POOL_MEMO[key] = dict(c, cached=True)
        return _POOL_MEMO[key]
    return None


def _pool_keep(path: str, sig: str, res: dict) -> dict:
    out = {"sig": sig, "method": POOL_METHOD, "records": res["records"], "periods": res.get("periods"),
           "bad": res["bad"], "at": res.get("at"), "secs": res["secs"], "days": res["days"]}
    try:
        _write_json(os.path.join(REVIEW_DIR, "pool_cache.json"), out)
    except OSError:
        pass
    _POOL_MEMO[(path, sig)] = dict(out, cached=False)
    return _POOL_MEMO[(path, sig)]


def programs_pass() -> dict:
    """Kalshi's whole reward pool by UTC day, from every program in
    reward_programs.json: {"days": {iso: $}, "records", "periods", "bad", "at"
    (the file's write time), "secs", "cached"}; {"error": ...} when the file is
    missing or unreadable. Memoised per process; cached on disk
    (REVIEW_DIR/pool_cache.json) by the file's size and mtime."""
    path = programs_path()
    sig = _file_sig(path)
    if sig is None:
        return {"error": "reward_programs.json is missing"}
    had = _pool_had(path, sig)
    if had is not None:
        return had
    res = _read_programs(path, pool=True)
    return res if res.get("error") else _pool_keep(path, sig, res)


def program_events(events: set, series: Optional[set] = None) -> dict:
    """Each wanted event's markets' program periods ({"events": {event:
    {ticker: [(start, end), ...]}}, "at": the file's write time}), read in the
    pass that also fills the pool's memo and cache when they are cold, so a
    collect reads the ~90 MB once (section 2b first, then 0b)."""
    path = programs_path()
    sig = _file_sig(path)
    if sig is None:
        return {"error": "reward_programs.json is missing"}
    had = _pool_had(path, sig)
    res = _read_programs(path, pool=had is None, events=events, series=series)
    if res.get("error"):
        return res
    if had is None:
        _pool_keep(path, sig, res)
    return {"events": res["events"], "at": res.get("at"), "records": res["records"], "secs": res["secs"]}


def credit_days() -> dict:
    """reward_credits.csv's liquidity credits by ET credit date, read as
    credit_ledger reads them: {"days": {iso: $}, "first", "through"} (the
    first and last credit date on file, any kind), or {"error": ...}."""
    path = os.path.join(STATUS_DIR, "reward_credits.csv")
    by_day: Dict[str, float] = defaultdict(float)
    first = last = None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for r in csv.DictReader(fh):
                cd = (r.get("credit_date") or "")[:10]
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cd):
                    continue
                first = cd if first is None or cd < first else first
                last = cd if last is None or cd > last else last
                if (r.get("kind") or "").lower().startswith("liq"):
                    by_day[cd] += _f(r.get("amount"))
    except OSError:
        return {"error": "reward_credits.csv unreadable"}
    return {"days": dict(by_day), "first": first, "through": last}


def _pool_window(pool: Dict[str, float], cred: Dict[str, float], end: date, days: int,
                 first: Optional[str]) -> dict:
    isos = [(end - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
    p = sum(_f(pool.get(d)) for d in isos)
    c = sum(_f(cred.get(d)) for d in isos)
    w = {"from": isos[0], "to": isos[-1], "pool_usd": round(p / days, 2), "credited_usd": round(c / days, 2),
         "share": round(c / p, 6) if p > 0 else None,
         "pool_gaps": sum(1 for d in isos if _f(pool.get(d)) <= 0)}
    if first and isos[0] < first:
        w["credits_partial"] = True          # the window starts before the first credit on file
    return w


def pool_share(day: date, days: int = POOL_SHARE_DAYS, record: bool = True) -> dict:
    """Section 0b's pool-share line: Kalshi's whole reward pool in $/day, our
    credited $/day and our share over the `days` (whole weeks) to the review day
    or the last credit on file, whichever is earlier ("now"), and the same one
    window back ("prior"). With record, appends the review day's row to
    moat/pool_share.csv (pool_share_append)."""
    out: dict = {"days": days,
                 "basis": "MEASURED: Kalshi's program list (reward_programs.json; each period's reward spread "
                          "over the UTC days it covers) and Kalshi's credits to us (reward_credits.csv, "
                          "liquidity, by ET credit date)"}
    cr = credit_days()
    if cr.get("error"):
        out["error"] = cr["error"]
    elif not cr.get("through"):
        out["error"] = "reward_credits.csv holds no credit"
    else:
        through = date.fromisoformat(cr["through"])
        end = min(day, through)
        out.update({"credits_from": cr.get("first"), "credits_through": cr["through"],
                    "credits_age_days": (day - through).days, "end": end.isoformat()})
        pp = programs_pass()
        if pp.get("error"):
            out["error"] = pp["error"]
        else:
            out["programs"] = {k: pp.get(k) for k in ("records", "periods", "bad", "at", "secs", "cached")}
            out["now"] = _pool_window(pp["days"], cr["days"], end, days, cr.get("first"))
            out["prior"] = _pool_window(pp["days"], cr["days"], end - timedelta(days=days), days, cr.get("first"))
    if record:
        try:
            out["recorded"] = pool_share_append(day, out)
        except OSError as e:
            out["recorded"] = f"failed: {type(e).__name__}: {e}"
    return out


def pool_share_append(day: date, ps: dict) -> str:
    """The review day's row in moat/pool_share.csv: appended once, never
    rewritten. A day that has a row with a share keeps it ("kept"); a day whose
    only row has none (a failed read) gets one when a re-run reads it, and a
    failed re-run adds nothing. Returns "appended" or "kept"."""
    path = pool_share_path()
    iso = day.isoformat()
    now = ps.get("now") or {}
    share = now.get("share")
    exists = os.path.exists(path) and os.path.getsize(path) > 0
    mine = [r for r in _read_rows(path) if r.get("day") == iso] if exists else []
    if any((r.get("share") or "").strip() for r in mine) or (mine and share is None):
        return "kept"
    if ps.get("error"):
        src = f"not read: {ps['error']}"
    else:
        at = (ps.get("programs") or {}).get("at")
        src = (f"{now.get('from')}..{now.get('to')}; credits through {ps.get('credits_through')}; "
               f"programs {et_str(at, '%Y-%m-%d %H:%M')} ET")
    row = {"day": iso, "pool_usd": now.get("pool_usd"), "credited_usd": now.get("credited_usd"),
           "share": share, "source": src.replace(",", ";")}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lead = ""
    if exists:                       # a row cut short by a crash: start ours on a line of its own
        with open(path, "rb") as fh:
            fh.seek(-1, os.SEEK_END)
            lead = "" if fh.read(1) in (b"\n", b"\r") else "\r\n"
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(lead)
        w = csv.DictWriter(fh, fieldnames=POOL_SHARE_COLS)
        if not exists:
            w.writeheader()
        w.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in POOL_SHARE_COLS})
    return "appended"


# ---------------------------------------------------------------------------
# 0b. Per contract filled, by engine, family and Kalshi category (R-261207-14)
# ---------------------------------------------------------------------------
# Jack 2026-12-08: "yes build all five". The edge workstream's first measurement: the
# trading result per contract filled, never the rewards. The IMM's rows come from its
# own fills sink, marked at 5 minutes and 4 hours (the dashboard's mark-out cache, as
# section 3b reads it) and to date (the settlement, else the bot's held mark, else the
# market record: imm_quoted_windows.now_values). The crypto fleet's, the weather bots'
# and the account's other fills come from the account itself, read-only, as the 07:00 ET
# portfolio digest reads them (GET /portfolio/fills, each fill's side from Kalshi's book_side,
# never its side / action labels: _acct_row): each whole ET day is read once and
# kept under moat/per_contract/, and each market is marked at its settlement or Kalshi's
# last trade (GET /markets?tickers=; a settled value is kept in settled.json and never
# read again). An account fill whose id is in the IMM's sink is the IMM's (12/07: all
# 151 of the sink's fills matched). The 5 min and 4 h marks are the IMM's only.
# IMM_REVIEW_PERCONTRACT=0 turns it off; IMM_REVIEW_PERCONTRACT_ACCOUNT=0 keeps the
# IMM's rows and reads nothing from Kalshi.
PER_CONTRACT_WINDOWS = (7, 30)
PC_ENGINES = ("IMM", "Crypto", "Weather", "Other")       # the 07:00 ET digest's bots
PC_CRYPTO_ASSETS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "HYPE", "ZEC")   # send_portfolio_digest's
PC_WEATHER_PREFIXES = ("KXHIGH", "KXLOWT", "KXTEMP")                             # its WEATHER_PREFIXES
PC_PAGES = 100           # 200 fills a page: a day past 20,000 fills is not kept (read again next run)
PC_MARKET_READS = 400    # /markets reads a run, 50 tickers each; past it the rest stay unmarked
PC_ROWS = 30             # the IMM's rows in the table; the CSV keeps every row
# The cheap and costly lines (Jack 2026-12-10: "my strategy is to profitably farm incentive
# rewards, not to win on trades standalone"): the scoreboard reads what farming costs a
# contract filled, at both ends of the IMM's busiest categories. Until 12/10 it named only
# the cheap end, as "closest to the flip" into a trading business of its own (the plan's
# dropped flow engine, edge/E2-E7).
PC_BUSY = 6              # the IMM's 6 busiest categories over the long window...
PC_FLIP = 3              # ...the 3 of them cheapest a contract (nearest zero or past it), and the 3 costliest
PER_CONTRACT_COLS = ["day", "window", "from", "engine", "family", "category", "fills", "contracts",
                     "m5_cts", "c_m5", "m4_cts", "c_m4", "val_cts", "c_to_date", "usd_to_date",
                     "fee_cts", "c_fee", "marked_at"]


def per_contract_dir() -> str:
    return os.path.join(MOAT_DIR, "per_contract")


def per_contract_path() -> str:
    return os.path.join(MOAT_DIR, "per_contract.csv")


def _pc_num(v) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def pc_engine(series: str) -> str:
    """The engine of an account fill that is not the IMM's, by the 07:00 ET
    digest's rule (send_portfolio_digest.bot_of_event)."""
    if any(series.startswith("KX" + a) for a in PC_CRYPTO_ASSETS):
        return "Crypto"
    if series.startswith(PC_WEATHER_PREFIXES):
        return "Weather"
    return "Other"


def _kalshi_get(path: str, params: dict) -> Any:
    """One read-only GET through kalshi_reads (signed first, paced): the
    scoreboard's account reads, the review's only signed ones."""
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get
    return kalshi_get(path, params)


PC_SIDE_FROM = "book_side"   # a kept row's side came from Kalshi's book_side (rows from before 12/08's fix lack it)


def _acct_row(f: dict) -> Optional[dict]:
    """A /portfolio/fills record as the scoreboard keeps it: our book side (bid:
    long YES), the YES price in cents, contracts, Kalshi's fee in dollars.

    The side is Kalshi's `book_side`, as the 07:00 ET digest reads it
    (send_portfolio_digest.replay_day), never the side / action labels. This raw
    feed labels every ask fill ("no", "sell", book_side "ask"); the bot's own fills
    sink labels the same fill ("no", "buy"), so the bot's table (("no", "sell") =
    bid) read every sell here as a buy. 12/08 (Jack: "how is crypto positive cents
    per contract if ovrall its been down"): nearly every crypto, weather and other
    sell had read as a buy, so their rows came out with the wrong sign. (The bot's
    client rewrites the labels in get_fills, _normalize_fill; this feed is raw.) None
    without a book_side (_acct_read_day refuses such a day rather than guess)."""
    t = f.get("ticker") or f.get("market_ticker")
    ts = _pc_num(f.get("ts"))
    if ts is None:
        ts = _ts_of(f.get("created_time"))
    n = _pc_num(f.get("count_fp"))
    n = _pc_num(f.get("count")) if n is None else n
    px = _pc_num(f.get("yes_price_dollars"))
    px = _pc_num(f.get("yes_price")) if px is None else px * 100.0
    side = f.get("book_side")
    if not t or ts is None or not n or px is None or side not in ("bid", "ask"):
        return None
    return {"id": f.get("fill_id") or f.get("trade_id"), "oid": f.get("order_id"), "ts": ts, "t": t,
            "side": side, "side_from": PC_SIDE_FROM, "px": round(px, 4), "n": n,
            "taker": bool(f.get("is_taker")), "fee": _pc_num(f.get("fee_cost"))}


def _acct_read_day(d: date, get) -> List[dict]:
    """Every account fill on ET day d, every page; raises on a failed page or
    past PC_PAGES pages."""
    s, e = et_bounds(d)
    raw, cursor = [], None
    for _ in range(PC_PAGES):
        p = {"min_ts": int(s), "max_ts": int(e), "limit": 200}
        if cursor:
            p["cursor"] = cursor
        js = get("/portfolio/fills", p) or {}
        raw += js.get("fills") or []
        cursor = js.get("cursor") or None
        if not cursor:
            break
    else:
        raise RuntimeError(f"over {PC_PAGES} pages")
    nobs = sum(1 for f in raw if f.get("book_side") not in ("bid", "ask"))
    if nobs:
        # never guess a side from the labels (_acct_row): the day stays unread, and says why
        raise RuntimeError(f"{nobs} fill(s) without Kalshi's book_side")
    out, seen = [], set()
    for f in raw:
        r = _acct_row(f)
        if r is None or not (s <= r["ts"] < e) or (r["id"] and r["id"] in seen):
            continue
        seen.add(r["id"])
        out.append(r)
    return out


def acct_fills(days: List[date], get=None, now: Optional[float] = None) -> dict:
    """The account's fills on each ET day given: from moat/per_contract/ when
    kept, else read once (read-only) and kept, whole days only. After a failed
    read the run tries no more days (the next run picks them up).
    {"days": {iso: [rows]}, "read": [iso], "on_file": n, "failed": {iso: why},
    "not_over": [iso], "stale": [iso]}. A kept day whose rows did not take their
    side from Kalshi's book_side (kept before 12/08's fix) is read again."""
    get = get or _kalshi_get
    now = time.time() if now is None else float(now)
    today = datetime.fromtimestamp(now, ET).date()
    base = per_contract_dir()
    res: dict = {"days": {}, "read": [], "on_file": 0, "failed": {}, "not_over": [], "stale": []}
    for d in days:
        iso = d.isoformat()
        path = os.path.join(base, f"acct_fills_{iso}.jsonl")
        if os.path.exists(path):
            kept = list(_iter_jsonl(path))
            if all(r.get("side_from") == PC_SIDE_FROM for r in kept):
                res["days"][iso] = kept
                res["on_file"] += 1
                continue
            res["stale"].append(iso)
        if d >= today:
            res["not_over"].append(iso)
            continue
        if res["failed"]:
            res["failed"][iso] = "not tried after an earlier day's read failed"
            continue
        try:
            rows = _acct_read_day(d, get)
        except Exception as e:
            res["failed"][iso] = f"{type(e).__name__}: {e}"[:200]
            continue
        _write_text(path, "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
        res["days"][iso] = rows
        res["read"].append(iso)
    return res


def _market_value(m: dict) -> Tuple[Optional[float], str]:
    """(YES value in cents, "settled" | "last") of a /markets record: its result
    or settlement value once settled, else Kalshi's last trade."""
    res = str(m.get("result") or "").lower()
    if res in ("yes", "no"):
        return (100.0 if res == "yes" else 0.0), "settled"
    sv = _pc_num(m.get("settlement_value_dollars"))
    if sv is not None and str(m.get("status") or "").lower() in ("settled", "finalized"):
        return sv * 100.0, "settled"
    lp = _pc_num(m.get("last_price_dollars"))
    if lp is not None and lp > 0:
        return lp * 100.0, "last"
    return None, ""


def acct_marks(tickers: Iterable[str], get=None) -> Tuple[Dict[str, Tuple[float, str]], dict]:
    """{ticker: (YES value in cents, "settled" | "last")}: a settled value from
    moat/per_contract/settled.json, else one /markets read per 50 tickers (at
    most PC_MARKET_READS; two failed reads in a row end the reads)."""
    get = get or _kalshi_get
    path = os.path.join(per_contract_dir(), "settled.json")
    settled = _load_json(path, {}) or {}
    settled = settled if isinstance(settled, dict) else {}
    want = sorted(set(tickers))
    out = {t: (float(settled[t]), "settled") for t in want if _pc_num(settled.get(t)) is not None}
    need = [t for t in want if t not in out]
    info: dict = {"kept": len(out), "asked": len(need), "reads": 0, "unread": 0, "settled_new": 0}
    fails = 0
    for i in range(0, len(need), 50):
        chunk = need[i:i + 50]
        if info["reads"] >= PC_MARKET_READS or fails >= 2:
            info["unread"] += len(need) - i
            info.setdefault("error", f"stopped after {PC_MARKET_READS} reads")
            break
        info["reads"] += 1
        try:
            js = get("/markets", {"tickers": ",".join(chunk), "limit": len(chunk)}) or {}
        except Exception as e:
            fails += 1
            info["unread"] += len(chunk)
            info["error"] = f"{type(e).__name__}: {e}"[:200]
            continue
        fails = 0
        mine = set(chunk)
        for m in js.get("markets") or []:
            t = m.get("ticker")
            v, src = _market_value(m) if t in mine else (None, "")
            if v is None:
                continue
            out[t] = (round(v, 4), src)
            if src == "settled":
                settled[t] = round(v, 4)
                info["settled_new"] += 1
    if info["settled_new"]:
        _write_json(path, settled)
    return out, info


def _series_categories(series: Iterable[str]) -> Dict[str, str]:
    """series -> Kalshi's category: the dashboard's series cache
    (series_meta.json), else the bot's scan_series_meta (imm_state.json)."""
    want = set(series)
    sm = ((_load_json(os.path.join(CACHE_DIR, "series_meta.json"), {}) or {}).get("series") or {})
    out = {s: str(((sm.get(s) or {}) if isinstance(sm.get(s), dict) else {}).get("c") or "") for s in want}
    miss = [s for s, c in out.items() if not c]
    if miss:
        meta = ((_load_json(os.path.join(STATUS_DIR, "imm_state.json"), {}) or {}).get("scan_series_meta") or {})
        for s in miss:
            r = meta.get(s)
            if isinstance(r, dict) and r.get("category"):
                out[s] = str(r["category"])
    return {s: c for s, c in out.items() if c}


def per_contract(day: date, now: Optional[float] = None, get=None, record: bool = True) -> dict:
    """Section 0b's per-contract scoreboard: every fill over the longest
    window to the review day, by engine, family and Kalshi category, in cents a
    contract d x (mark - price), d = +1 for a bid, -1 for an ask; rows for each
    window in PER_CONTRACT_WINDOWS, with each engine's total ("*", "*") and the
    engine's categories ("*", category). With record, the day's rows replace any
    earlier ones in moat/per_contract.csv."""
    import imm_quoted_windows as qw
    now = time.time() if now is None else float(now)
    wl = max(PER_CONTRACT_WINDOWS)
    lo = day - timedelta(days=wl - 1)
    t0, t1 = et_bounds(lo)[0], et_bounds(day)[1]
    out: dict = {"from": lo.isoformat(), "to": day.isoformat(), "windows_days": list(PER_CONTRACT_WINDOWS),
                 "marked_at": now,
                 "basis": "MEASURED: trading only, before fees; the IMM from its fills sink (5 min and 4 h from the "
                          "dashboard's mark-out cache, to date at the settlement, the bot's held mark or the market "
                          "record), the account's other fills from Kalshi (to date at the settlement or the last trade)"}
    fills = qw.load_fills(STATUS_DIR, t0, t1)
    held, _at = qw.latest_held_marks(STATUS_DIR, now)
    vals = qw.now_values({f["t"] for f in fills}, qw.load_settlements(STATUS_DIR, t0, max(t1, now)), held,
                         _markets_meta())
    mkh = _load_json(os.path.join(CACHE_DIR, "markouts_h.json"), {}) or {}
    recs: List[dict] = []
    for f in fills:
        mk = mkh.get(f["id"]) or {}
        v = vals.get(f["t"])
        recs.append({"e": "IMM", "id": f["id"], "s": f["s"], "ts": f["ts"], "d": 1.0 if f["side"] == "bid" else -1.0,
                     "px": f["px"], "n": f["n"], "v": v[0] if v else None,
                     "m5": _pc_num(mk["m5"][0]) if mk.get("m5") else None,
                     "m4": _pc_num(mk["m4"][0]) if mk.get("m4") else None, "fee": None})
    if os.environ.get("IMM_REVIEW_PERCONTRACT_ACCOUNT", "1") != "0":
        acct = acct_fills([lo + timedelta(days=i) for i in range(wl)], get=get, now=now)
        imm_ids = {f["id"] for f in fills}
        fee_of: Dict[str, Optional[float]] = {}
        others: List[dict] = []
        for rows in acct["days"].values():
            for r in rows:
                if r.get("id") in imm_ids:
                    fee_of[r["id"]] = _pc_num(r.get("fee"))
                else:
                    others.append(r)
        # the IMM's sink fills on the days the account covers that the account lacks: a
        # count over zero means the sink and the account disagree (a finding of kind data)
        have = set(acct["days"])
        lacking = sum(1 for f in fills if f["id"] not in fee_of and et_str(f["ts"], "%Y-%m-%d") in have)
        marks, minfo = acct_marks({r["t"] for r in others}, get=get) if others else ({}, {"asked": 0})
        for r in others:
            s = series_of(r["t"])
            v = marks.get(r["t"])
            recs.append({"e": pc_engine(s), "id": r.get("id"), "s": s, "ts": _f(r.get("ts")),
                         "d": 1.0 if r.get("side") == "bid" else -1.0, "px": _f(r.get("px")), "n": _f(r.get("n")),
                         "v": v[0] if v else None, "m5": None, "m4": None, "fee": _pc_num(r.get("fee"))})
        for x in recs:
            if x["e"] == "IMM":
                x["fee"] = fee_of.get(x["id"])
        out["account"] = {"days": wl, "on_file": acct["on_file"], "read": acct["read"], "failed": acct["failed"],
                          "not_over": acct["not_over"], "stale": acct["stale"], "days_covered": len(acct["days"]),
                          "imm_matched": len(fee_of), "imm_lacking": lacking, "others": len(others),
                          "marks": minfo,
                          "unmarked_cts": round(sum(_f(r.get("n")) for r in others if r["t"] not in marks), 1)}
    else:
        out["account"] = {"off": True}
    cats = _series_categories({x["s"] for x in recs})

    def acc() -> dict:
        return {"fills": 0, "cts": 0.0, "m5": 0.0, "m5_cts": 0.0, "m4": 0.0, "m4_cts": 0.0, "usd": 0.0,
                "val_cts": 0.0, "fee": 0.0, "fee_cts": 0.0}

    windows: Dict[str, List[dict]] = {}
    for w in PER_CONTRACT_WINDOWS:
        ws = et_bounds(day - timedelta(days=w - 1))[0]
        groups: Dict[Tuple[str, str, str], dict] = defaultdict(acc)
        for x in recs:
            if x["ts"] < ws:
                continue
            fam, cat = family_of(x["s"])[0], cats.get(x["s"]) or "?"
            for key in ((x["e"], fam, cat), (x["e"], "*", "*"), (x["e"], "*", cat)):
                g = groups[key]
                g["fills"] += 1
                g["cts"] += x["n"]
                if x["v"] is not None:
                    g["usd"] += x["d"] * (x["v"] - x["px"]) * x["n"] / 100.0
                    g["val_cts"] += x["n"]
                for k in ("m5", "m4"):
                    if x[k] is not None:
                        g[k] += x["d"] * (x[k] - x["px"]) * x["n"] / 100.0
                        g[k + "_cts"] += x["n"]
                if x["fee"] is not None:
                    g["fee"] += x["fee"]
                    g["fee_cts"] += x["n"]
        rows = []
        for (e, fam, cat), g in groups.items():
            rows.append({"engine": e, "family": fam, "category": cat, "fills": g["fills"],
                         "contracts": round(g["cts"], 1), "m5_cts": round(g["m5_cts"], 1), "c_m5": cpc(g["m5"], g["m5_cts"]),
                         "m4_cts": round(g["m4_cts"], 1), "c_m4": cpc(g["m4"], g["m4_cts"]),
                         "val_cts": round(g["val_cts"], 1), "c_to_date": cpc(g["usd"], g["val_cts"]),
                         "usd_to_date": round(g["usd"], 2), "fee_cts": round(g["fee_cts"], 1),
                         "c_fee": cpc(g["fee"], g["fee_cts"])})
        rows.sort(key=lambda r: (PC_ENGINES.index(r["engine"]) if r["engine"] in PC_ENGINES else 9,
                                 r["family"] != "*", r["category"] != "*", -r["contracts"], r["family"], r["category"]))
        windows[str(w)] = rows
    out["windows"] = windows
    imm_cats = [r for r in windows[str(wl)] if r["engine"] == "IMM" and r["family"] == "*" and r["category"] != "*"]
    busy = sorted(imm_cats, key=lambda r: -r["contracts"])[:PC_BUSY]
    short = {r["category"]: r for r in windows[str(min(PER_CONTRACT_WINDOWS))]
             if r["engine"] == "IMM" and r["family"] == "*" and r["category"] != "*"}
    marked = sorted((r for r in busy if r["c_to_date"] is not None), key=lambda r: -r["c_to_date"])

    def line(rows: List[dict]) -> List[dict]:
        return [{"category": r["category"], "contracts": r["contracts"], "c_to_date": r["c_to_date"],
                 "c_short": (short.get(r["category"]) or {}).get("c_to_date")} for r in rows]

    out["cheapest"] = line(marked[:PC_FLIP])
    out["costliest"] = line(list(reversed(marked))[:PC_FLIP])
    out["busy"] = [r["category"] for r in busy]
    if record:
        try:
            out["recorded"] = per_contract_record(day, out)
        except OSError as e:
            out["recorded"] = f"failed: {type(e).__name__}: {e}"
    return out


def per_contract_record(day: date, pc: dict) -> str:
    """The review day's rows in moat/per_contract.csv, a row per window, engine,
    family and category: they replace the day's earlier rows (a re-run marks
    again to date) and leave every other day's. Returns "N rows"."""
    path = per_contract_path()
    iso = day.isoformat()
    keep = [r for r in _read_rows(path) if r.get("day") != iso]
    at = et_str(pc.get("marked_at"), "%Y-%m-%d %H:%M")
    new = []
    for w, rows in (pc.get("windows") or {}).items():
        frm = (day - timedelta(days=int(w) - 1)).isoformat()
        new += [dict(r, day=iso, window=w, marked_at=at, **{"from": frm}) for r in rows]
    _write_rows(path, sorted(keep + new, key=lambda r: str(r.get("day") or "")), PER_CONTRACT_COLS)
    return f"{len(new)} rows"


def _usd(v, signed: bool = True) -> str:
    """Whole dollars: +$415, -$461; $875 unsigned; n/a for None."""
    if v is None:
        return "n/a"
    x = _f(v)
    s = f"${abs(x):,.0f}"
    if signed:
        return ("+" if x > 0 else "-" if x < 0 else "") + s
    return ("-" if x < 0 else "") + s


def _ev_rules_since(rs: Optional[dict], a) -> None:
    if not rs:
        return
    head = "  - **Did each incident's rule hold?**"
    if rs.get("error"):
        a(f"{head} FAILED ({rs['error']}): a finding of kind review.")
        return
    rows = rs.get("rows") or []
    if not rows:
        return
    by = {v: [r for r in rows if r.get("verdict") == v] for v in ("recurred", "held", "untested")}

    def c(w: dict) -> str:
        return "n/a" if w.get("c") is None else f"{_f(w['c']):+.1f}c"

    def one(r: dict) -> str:
        s, t = r.get("since") or {}, r.get("then") or {}
        return (f"{r['id']} {_cell(r.get('title'), 50)} {c(s)} a contract on {_f(s.get('cts')):,.0f} in {s.get('days')} "
                f"days ({c(t)} in the incident)"
                + (f", worst day {_usd(s.get('worst'))} on {s['worst_day']}" if s.get("worst_day") else "")
                + (", read on its test scope" if r.get("test_scope") else ""))

    def wait(r: dict) -> str:
        if r.get("test") != "waiting":
            return str(r["id"])
        return (f"{r['id']} (waiting to {r['next_test']}" + (f": {r['next_test_what']}" if r.get("next_test_what") else "")
                + ")")

    def due(r: dict) -> str:
        s = r.get("since") or {}
        return (f"{r['id']} {_cell(r.get('title'), 50)}, due {r['next_test']}"
                + (f" ({r['next_test_what']})" if r.get("next_test_what") else "")
                + f": {_f(s.get('cts')):,.0f} contracts and {_usd(s.get('rew'), False)} of rewards since its rule"
                + (", on its test scope" if r.get("test_scope") else ""))

    dues = [r for r in by["untested"] if r.get("test") == "due"]
    rest = [r for r in by["untested"] if r.get("test") != "due"]
    undated = [r for r in rest if r.get("test") == "undated"]

    a(f"{head} Its markets' new fills from the day after its rule to {rs.get('to')} [M]: "
      + ", ".join(f"{len(by[v])} {v}" for v in by) + f", of {len(rows)}."
      + (" **RECURRED:** " + "; ".join(one(r) for r in by["recurred"]) + ". A finding, unless a later rule answers it."
         if by["recurred"] else "")
      + (" Held: " + "; ".join(one(r) for r in by["held"]) + "." if by["held"] else "")
      + (" **DUE, still untested:** " + "; ".join(due(r) for r in dues) + ". A finding each: read that flow by "
         "hand, then set its next date, or a test_scope when its own markets are finished." if dues else "")
      + (f" Untested (under {RULES_SINCE_MIN_CTS:,.0f} contracts since, or no rewards): "
         + ", ".join(wait(r) for r in rest) + "." if rest else "")
      + (f" {len(undated)} of them with no next-test date: set one (findings.json incidents: next_test, "
         "next_test_what)." if undated else ""))


def _ev_tax_split(tx: Optional[dict], a) -> None:
    """Section 0b's tax lines (tax_split): the tax both ways, the incidents in
    the window, and the untagged losses for the review to judge (step 4)."""
    if not tx:
        return
    head = "- **The IMM's trading tax, two ways"
    if tx.get("error"):
        a(f"{head}:** FAILED ({tx['error']}): a finding of kind review.")
        return
    n = int(tx.get("days_read") or 0)
    if not n:
        a(f"{head}:** no day archive to read in the {tx.get('days')} days to {tx.get('to')}: a finding of kind data.")
        return

    def tx_(v) -> str:
        return "n/a" if v is None else f"{_f(v):.2f}"

    gaps = len(tx.get("missing") or []) + len(tx.get("not_ok") or [])
    inc = tx.get("incidents") or {}
    reg = tx.get("registry") or {}
    line = (f"{head}** ({_ns_span(n)}, {tx.get('from')} to {tx.get('to')}"
            + (f"; {gaps} of the {tx.get('days')} days unread" if gaps else "")
            + f"): **{tx_(tx.get('tax'))}** as measured (trading {_usd(tx.get('pnl_day'))}/day [M] against "
            f"rewards {_usd(tx.get('rew_day'), False)}/day [MOD])")
    if not reg.get("exists"):
        a(line + ". No incident registry yet (moat/incidents.json): tag the first in findings.json `incidents` "
                 "(skill step 4).")
    else:
        no = int(inc.get("n_open") or 0)
        a(line + f"; **{tx_(tx.get('tax_ex'))}** without the {inc.get('n', 0)} tagged incidents, which cost "
          f"{_usd(tx.get('incident_usd'))} in the window ({_usd(tx.get('incident_usd_day'))}/day): "
          f"{inc.get('n_ruled', 0)} ruled, {no} open"
          + (f" with no rule yet ({tx_(tx.get('tax_ex_ruled'))} without only the ruled ones)" if no else "")
          + (f"; **{tx_(tx.get('tax_ex_carry'))}** without their inventory's re-marks after those days either "
             f"({_usd(tx.get('carry_usd'))}, {_usd(tx.get('carry_usd_day'))}/day)" if "tax_ex_carry" in tx else "")
          + ".")
    rows = inc.get("rows") or []
    if rows:
        a("  - Incidents in the window: " + "; ".join(
            f"{r['id']} {_cell(r.get('title'), 70)} [{r.get('status')}"
            + (f" {r['rule_live']}: {_cell(r.get('rule'), 80)}" if r.get("status") == "ruled" and r.get("rule_live")
               else "") + f"] {_usd(r.get('usd'))}"
            + (f" (its inventory after: {_usd(r['carry_usd'])})" if "carry_usd" in r else "") for r in rows[:8])
          + (f"; and {len(rows) - 8} more" if len(rows) > 8 else "") + ".")
    if reg.get("errors"):
        a("  - **The incident registry:** " + "; ".join(str(x) for x in reg["errors"][:5])
          + ": a finding of kind review.")
    cs = tx.get("candidates") or []
    bar = (f"a series-day at {_usd(-TAX_CANDIDATE_USD)} or worse that lost over {TAX_CANDIDATE_REW_X:g}x its own "
           "rewards, in no incident")

    def cand(c: dict, with_day: bool) -> str:
        return ((f"{c['day']} " if with_day else "") + f"{c['series']} {_usd(c.get('usd'))} (rewards "
                f"{_usd(c.get('rew'), False)}; new fills {_usd(c.get('new'))}, carry {_usd(c.get('carry'))})"
                + (f" **recurs after {c['recurs']}'s rule**" if c.get("recurs") else ""))

    if cs:
        before = [c for c in cs if not c.get("today")]
        a(f"  - **Untagged losses to judge** ({tx.get('n_candidates')} in the window, "
          f"{_usd(tx.get('candidates_usd'))} in all; {bar}). On {tx.get('to')}: "
          + ("; ".join(cand(c, False) for c in cs if c.get("today")) or "none") + "."
          + (" The window's largest before it: " + "; ".join(cand(c, True) for c in before) + "." if before else "")
          + " Judge the review day's: tag each with a mechanism of its own as an incident (findings.json "
            "`incidents`), or say why it is the ordinary cost of the market. One marked recurs lost mostly in new "
            "fills, in a ruled incident's selectors, after its rule went live: the rule did not hold, a finding.")
    elif reg.get("exists"):
        a(f"  - No untagged loss to judge ({bar}).")


def _ev_pool_share(ps: Optional[dict], a) -> None:
    """Section 0b's pool-share line (pool_share): the pool, our credits, our
    share, and the share one window earlier."""
    if not ps:
        return
    head = "- **Our share of Kalshi's reward pool"
    if ps.get("error"):
        a(f"{head}:** not read ({ps['error']}): a finding of kind data.")
        return
    now, pr = ps.get("now") or {}, ps.get("prior") or {}

    def pct(v) -> str:
        return "n/a" if v is None else f"{_f(v) * 100:.2f}%"

    span = _ns_span(ps.get("days") or POOL_SHARE_DAYS)
    age = int(_f(ps.get("credits_age_days")))
    notes = []
    if age > 0:
        notes.append(f"the weeks end at the last credit on file, {ps.get('credits_through')}, {age} day"
                     + ("s" if age != 1 else "") + " before the review day")
        # no prompt to paste a statement (Jack 2026-12-18: "dont bring up rewards statement
        # paste and repo visibility anymore"): the age is stated, never asked about
    for lab, w in (("current", now), ("earlier", pr)):
        if w.get("pool_gaps"):
            notes.append(f"the program list pays nothing on {w['pool_gaps']} of the {lab} window's days")
        if w.get("credits_partial"):
            notes.append(f"the credits on file start {ps.get('credits_from')}, inside the {lab} window "
                         "(its share reads low)")
    a(f"{head} [M]** ({span}, {now.get('from')} to {now.get('to')}): Kalshi's whole pool "
      f"{_usd(now.get('pool_usd'), False)}/day, our credits {_usd(now.get('credited_usd'), False)}/day, "
      f"share **{pct(now.get('share'))}**; {span} earlier ({pr.get('from')} to {pr.get('to')}) "
      f"{pct(pr.get('share'))} of {_usd(pr.get('pool_usd'), False)}/day"
      + ("; " + "; ".join(notes) if notes else "") + ". A row a day in moat/pool_share.csv.")


def _pc_usd(v) -> str:
    """Dollars to date: cents under $100 (+$0.50), whole dollars past it."""
    if v is None:
        return "n/a"
    x = _f(v)
    sign = "+" if x > 0 else "-" if x < 0 else ""
    return sign + (f"${abs(x):,.2f}" if abs(x) < 100 else f"${abs(x):,.0f}")


def _ev_per_contract(pc: Optional[dict], a) -> None:
    """Section 0b's per-contract scoreboard (per_contract): each engine's cents a
    contract, what farming costs a contract in the IMM's busiest categories (the
    cheapest and the costliest), and the rows."""
    if not pc:
        return
    head = "- **Per contract filled, by engine, family and Kalshi category"
    if pc.get("error"):
        a(f"{head}:** FAILED ({pc['error']}): a finding of kind review.")
        return
    ws = pc.get("windows") or {}
    wl, wsh = max(PER_CONTRACT_WINDOWS), min(PER_CONTRACT_WINDOWS)
    L, S = ws.get(str(wl)) or [], ws.get(str(wsh)) or []

    def tot(rows: List[dict]) -> Dict[str, dict]:
        return {r["engine"]: r for r in rows if r["family"] == "*" and r["category"] == "*"}

    tl, tsh = tot(L), tot(S)
    parts = []
    for e in PC_ENGINES:
        t = tl.get(e)
        if not t:
            continue
        s = tsh.get(e) or {}
        txt = f"{e} {_f(t['contracts']):,.0f} contracts **{_c(t['c_to_date'])}** to date"
        if e == "IMM":
            txt += f" (5 min {_c(t['c_m5'])}, 4 h {_c(t['c_m4'])})"
        txt += f", {_pc_usd(t['usd_to_date'])}; {wsh} days {_c(s.get('c_to_date'))} on {_f(s.get('contracts')):,.0f}"
        if t.get("c_fee") is not None:
            txt += f"; Kalshi's fees {_f(t['c_fee']):.2f}c a contract on the {_f(t['fee_cts']):,.0f} read"
        parts.append(txt)
    a(f"{head} [M]** (trading only, before fees; {wl} days, {pc.get('from')} to {pc.get('to')}, marked "
      f"{et_str(pc.get('marked_at'), '%m-%d %H:%M')} ET): " + ("; ".join(parts) or "no fill in the window") + ".")
    ac = pc.get("account") or {}
    if ac.get("off"):
        a("  - The account's other fills: not read (IMM_REVIEW_PERCONTRACT_ACCOUNT=0); the IMM's rows only.")
    elif ac:
        bits = [f"{ac.get('days_covered')} of the {ac.get('days')} days on file ({len(ac.get('read') or [])} read "
                "this run)"]
        fd = sorted(ac.get("failed") or {})
        if fd:
            bits.append(f"**{len(fd)} not read** ({fd[0]}" + (f" to {fd[-1]}" if len(fd) > 1 else "")
                        + f": {ac['failed'][fd[0]]}); the next run tries them again")
        if ac.get("not_over"):
            bits.append(f"{', '.join(ac['not_over'])} not over yet, so not read")
        bits.append(f"{ac.get('imm_matched')} of the account's fills were the IMM's by fill id")
        if ac.get("imm_lacking"):
            bits.append(f"**{ac['imm_lacking']} of the IMM's sink fills on those days are not among the account's**: "
                        "a finding of kind data")
        mk = ac.get("marks") or {}
        if ac.get("unmarked_cts"):
            bits.append(f"{_f(ac['unmarked_cts']):,.0f} contracts with no mark"
                        + (f" ({mk['error']})" if mk.get("error") else ""))
        a("  - The account's other fills [M] (read-only, as the 07:00 ET digest reads them; to date at the "
          "settlement or Kalshi's last trade; no 5 min or 4 h marks): " + "; ".join(bits) + ".")
    def cat(x: dict) -> str:
        return (f"{x['category']} {_c(x['c_to_date'])} on {_f(x['contracts']):,.0f} contracts ({wsh} days "
                f"{_c(x.get('c_short'))})" + (" **trading made money**" if _f(x["c_to_date"]) > 0 else ""))

    nb = len(pc.get("busy") or [])
    cheap = pc.get("cheapest") or pc.get("flip") or []       # "flip": the packs before 12/10
    if cheap:
        a(f"  - **Cheapest to farm** (of the IMM's {nb} busiest categories over {wl} days, the {len(cheap)} that cost "
          f"least a contract to date): " + "; ".join(cat(x) for x in cheap) + ".")
    dear = pc.get("costliest") or []
    if dear:
        a(f"  - **Costliest to farm** (the {len(dear)} that cost most a contract to date; judge each against the "
          f"rewards it earns, the tax, before calling it a problem): " + "; ".join(cat(x) for x in dear) + ".")
    imm = sorted((r for r in L if r["engine"] == "IMM" and r["family"] != "*"), key=lambda r: -r["contracts"])
    rest = [r for r in L if r["engine"] != "IMM" and r["family"] != "*"]
    shown = imm[:PC_ROWS] + rest
    if shown:
        sm = {(r["engine"], r["family"], r["category"]): r for r in S}
        a("")
        a(f"| engine | family | category | contracts {wl}d | 5 min | 4 h | to date | $ to date | contracts {wsh}d "
          f"| to date {wsh}d |")
        a("|---|---|---|---:|---:|---:|---:|---:|---:|---:|")
        for r in shown:
            s = sm.get((r["engine"], r["family"], r["category"])) or {}
            im = r["engine"] == "IMM"
            a(f"| {r['engine']} | {_cell(r['family'], 30)} | {_cell(r['category'], 30)} | {_f(r['contracts']):,.0f} | "
              f"{_c(r['c_m5']) if im else '-'} | {_c(r['c_m4']) if im else '-'} | {_c(r['c_to_date'])} | "
              f"{_pc_usd(r['usd_to_date'])} | {_f(s.get('contracts')):,.0f} | {_c(s.get('c_to_date'))} |")
        a("")
        if len(imm) > PC_ROWS:
            a(f"{len(imm) - PC_ROWS} more IMM rows in moat/per_contract.csv.")
    rec = str(pc.get("recorded") or "")
    if rec.startswith("failed"):
        a(f"**moat/per_contract.csv not written** ({rec}): a finding of kind review.")


def _ev_northstar(ev: dict, a) -> None:
    ns = ev.get("northstar")
    if ns is None:
        return
    msm = _f(ns.get("milestone_multiple"), NORTHSTAR_MILESTONE)
    a(f"\n## 0b. The north star: {msm:g}x the firm's profit first, 100x in time, with robust risk and a "
      "bulletproof system")
    a("Jack 2026-12-06: \"i want to build the next great trading firm, 100x'ing my current profit with robust risk "
      "controls and a bulletproof system to support it ... the daily review should be the place that you "
      "holistically review the gap between now and the ideal and suggest improvements.\" Then: \"100x is "
      "aspirational, and it's ok to take time. just something for you to always keep in the back of your mind. "
      "can start with trying to 2x as a first milestone.\" Judge the gap by workstream and set the day's steps "
      "toward the milestone, preferring steps that also raise the ceiling (skill step 2b). The firm is every "
      "account and engine as the portfolio digest records them at 07:00 ET, on Kalshi's own valuation, deposits "
      "and withdrawals netted [M].")
    if ns.get("error"):
        a(f"FAILED: {ns['error']} -- a finding of kind review.")
        return
    f = ns.get("firm") or {}
    if not f.get("rows"):
        a(f"**No firm history to read** ({ns.get('csv')}): a finding of kind data.")
    else:
        stale = f.get("stale_days") or 0
        a(f"As of the {f.get('as_of')} 07:00 ET row"
          + (f" (**{stale} days old**: the digest's rows stopped, a finding of kind data)" if stale > 1 else "") + ".")
        r = f.get("rates") or {}

        def rt(k: str) -> str:
            x = r.get(k)
            if not x:
                return "n/a"
            return f"{_usd(x['usd_day'])}/day" + ("" if x.get("full") else f" (only {x['days']} days)")

        win = int(_f(ns.get("window_days"), NORTHSTAR_WINDOW))
        a("- **Profit run-rate [M]:** " + "; ".join(f"{_ns_span(n)} {rt(f'{n}d')}"
                                                     for n in [win] + [n for n in NORTHSTAR_RATES if n != win])
          + f". With the unpaid-rewards estimate [MOD]: {_ns_span(win)} {rt(f'{win}d_est')}, 1 week "
          f"{rt('7d_est')}. Whole weeks only: most rewards land in one Sunday batch.")
        base = ns.get("baseline") or {}
        if base.get("usd_day") is not None:
            mult = ns.get("multiple")
            mtxt = "n/a" if mult is None else f"{mult:.2f}x"
            lp = ns.get("log_progress")
            ltxt = "n/a" if lp is None else f"{lp * 100:.0f}%"
            mi = ns.get("milestone") or {}
            mlp = mi.get("log_progress")
            mltxt = "n/a" if mlp is None else f"{max(0.0, min(1.0, mlp)) * 100:.0f}%"
            a(f"- **The milestone, {msm:g}x:** the baseline is {_usd(base['usd_day'], False)}/day "
              f"({base.get('window_days')} days to {base.get('day')}; {base.get('source')}). Now **{mtxt}** of it, "
              f"over the {_ns_span(win)} to {f.get('as_of')}. {msm:g}x is {_usd(mi.get('usd_day'), False)}/day; "
              f"on a log scale the firm is {mltxt} of the way"
              + (". **Reached**: the next milestone is Jack's call (milestone_multiple in moat/northstar.json; "
                 "the plan's stages), a decision for the email." if mi.get("reached") else "."))
            a(f"- **The north star, {_f(ns.get('target_multiple')):.0f}x** (aspirational, no deadline): "
              f"{_usd(ns.get('target_usd_day'), False)}/day; on a log scale the firm is {ltxt} of the way.")
        pace = ns.get("pace") or {}
        p = pace.get("prior") or {}
        nd = pace.get("needs") or {}
        span = _ns_span(pace.get("days") or NORTHSTAR_PACE_DAYS)
        hz = [str(mo) for mo in NORTHSTAR_MILESTONE_MONTHS if str(mo) in nd]
        need = (f"; {msm:g}x in " + " / ".join(hz) + " months needs " + " / ".join(f"{nd[k]:.2f}x" for k in hz)
                + f" every {span}, sustained") if hz else ""
        if pace.get("growth") is not None:
            a(f"- **Pace [M]:** the last {span} ran {pace['growth']:.2f}x the {span} before them "
              f"({_usd(p.get('usd_day'))}/day to {p.get('to')}){need}.")
        elif p or need:
            a(f"- **Pace [M]:** the {span} to {p.get('to')} ran {_usd(p.get('usd_day'))}/day{need}.")
        _ev_goal(ns, a)
        a(f"- **Account profit to date, the digest's Total profit [M]:** {_usd(f.get('profit'))} (account {_usd(f.get('account_value'), False)} - "
          f"deposits {_usd(f.get('deposited'), False)} + withdrawals {_usd(f.get('withdrawn'), False)}); "
          f"{_usd(f.get('est'))} with the {_usd(f.get('unpaid'), False)} of rewards not yet paid [MOD].")
        ra = f.get("risk_all") or {}
        rw = f.get("risk_window") or {}
        if ra.get("n"):
            dd = f.get("drawdown_now")
            pk = f.get("peak") or {}
            ddtxt = "at a new peak" if not dd else f"{_usd(dd)} below the {pk.get('d')} peak"
            a(f"- **Risk [M], {ra['n']} days from {ra.get('from')}:** Sharpe {_fmt(ra.get('sharpe'))}, Sortino "
              f"{_fmt(ra.get('sortino'))}, worst day {_usd(ra.get('worst'))}, max drawdown {_usd(ra.get('max_dd'))}, "
              f"{ra.get('green')} of {ra['n']} days green; now {ddtxt}. Last {_ns_span(rw.get('days') or win)}: "
              f"Sharpe {_fmt(rw.get('sharpe'))}, worst day {_usd(rw.get('worst'))}, max drawdown "
              f"{_usd(rw.get('max_dd'))}.")
        roa = f.get("return_on_account_yr")
        coll = f.get("collateral_returned")
        cash = f.get("cash")
        a(f"- **Capital [M]:** account {_usd(f.get('account_value'), False)}, net invested "
          f"{_usd(f.get('net_invested'), False)}"
          + (f"; the run-rate over {_ns_span(win)} is {roa * 100:.0f}% a year on the account" if roa is not None else "")
          + (f"; cash {_usd(cash, False)} counts {_usd(coll, False)} of collateral Kalshi released early and takes "
             f"back as the positions change or settle (net of it {_usd(_f(cash) - _f(coll), False)})"
             if coll is not None and cash is not None else "") + ".")
        _capital_map_lines(f.get("capital_map"), a)
        daily = f.get("daily") or []
        if daily:
            a("- **Day by day [M]** (07:00 to 07:00 ET): " + ", ".join(f"{d[5:]} {_usd(v)}" for d, v in daily[-10:]))
    im = ns.get("imm") or {}
    if im:
        sh = im.get("share_of_firm_30d")
        a(f"- **The IMM, 30 days:** net {_usd(im.get('net_day_30d'))}/day (rewards {_usd(im.get('rew_day_30d'))} "
          f"[MOD] + trading {_usd(im.get('pnl_day_30d'))} [M]), max drawdown {_usd(im.get('max_dd_30d'))}"
          + (f"; about {sh * 100:.0f}% of the firm's 30-day profit (the bases differ: its rewards are the bot's "
             "model, the firm's are paid)" if sh is not None else "") + ".")
    _ev_pool_share(ns.get("pool"), a)
    _ev_tax_split(ns.get("tax"), a)
    _ev_rules_since(ns.get("rules"), a)
    sy = ns.get("system") or {}
    if sy:
        fl = sy.get("flags") or {}
        fs = sy.get("failed_sections") or []
        git = (f"; the live tree {sy.get('unpushed')} commits ahead of origin/main, {sy.get('dirty')} tracked files "
               f"modified, {sy.get('untracked')} untracked" if sy.get("unpushed") is not None else
               "; git state not read (section 6)")
        a("- **The system today:** flags " + (", ".join(f"{k} {fl[k]}" for k in sorted(fl)) or "none")
          + f"; sections failed {len(fs)}" + (f" ({', '.join(fs)})" if fs else "")
          + f"; scheduled tasks failing {len(sy.get('tasks_failing') or [])} ({sy.get('tasks_chronic') or 0} chronic)"
          + git + ".")
    if ns.get("plan_error"):
        a(f"- **The plan:** {ns['plan_error']}: a finding of kind review.")
    pl = ns.get("plan")
    if not pl:
        a("- **No plan yet** (moat/northstar.json is missing): write the gap map before setting steps.")
    else:
        a("")
        a(f"Workstreams (moat/northstar.json, updated {pl.get('updated') or pl.get('created')}):")
        a("")
        a("| Workstream | Now | Ideal | Done | Next (due) |")
        a("|---|---|---|---:|---|")
        for w in pl.get("workstreams") or []:
            nx = w.get("next") or {}
            nxt = ((f"{nx.get('id')} {_cell(nx.get('title'), 70)} [{nx.get('status')}]"
                    + (f" due {nx['due']}" if nx.get("due") else "")) if nx else "all done")
            if w.get("overdue"):
                nxt += f" **overdue: {', '.join(str(x) for x in w['overdue'])}**"
            a(f"| {_cell(w.get('name'), 30)} | {_cell(w.get('now'), 90)} | {_cell(w.get('ideal'), 90)} | "
              f"{w.get('done')}/{w.get('total')} | {nxt} |")
        for p_ in pl.get("principles") or []:
            a(f"- Principle: {p_}")
    _ev_per_contract(ns.get("per_contract"), a)
    st = ns.get("steps") or {}
    if st:
        a("")
        bs = st.get("by_status") or {}
        a(f"Steps (ledger kind northstar): {st.get('n', 0)} in all, {st.get('n_open', 0)} open"
          + (" (" + ", ".join(f"{k} {bs[k]}" for k in sorted(bs, key=str)) + ")" if bs else "")
          + f". Moved forward on the day: {', '.join(st.get('moved_1d') or []) or 'nothing'}; in 7 days "
          f"{len(st.get('moved_7d') or [])}; in 30 days {st.get('n_moved_30d', 0)}.")
        if st.get("stalled"):
            ds = st.get("days_since")
            n = ds if ds is not None else st.get("plan_age_days")
            a(f"**No step forward for {n} days.** Say so plainly at the top of the north-star section, and why.")
        elif st.get("last_forward"):
            a(f"Last step forward: {st['last_forward']} ({st.get('days_since')} days before the review day).")
        for x in st.get("set_yesterday") or []:
            a(f"- Set the day before: {x['id']} [{x.get('status')}] {_cell(x.get('title'), 90)}")
        for x in (st.get("open") or [])[:12]:
            a(f"- Open: {x['id']} [{x.get('status')}] {x.get('workstream') or '?'}: {_cell(x.get('title'), 90)}")


def collect(day: date, bootstrap_days: int = 14, only: Optional[List[str]] = None) -> dict:
    t0 = time.time()
    os.makedirs(os.path.join(REVIEW_DIR, day.isoformat()), exist_ok=True)
    ev: dict = {"day": day.isoformat(), "generated": time.time(), "version": VERSION,
                "window_et": [et_str(et_bounds(day)[0], "%Y-%m-%d %H:%M"),
                              et_str(et_bounds(day)[1], "%Y-%m-%d %H:%M")]}

    def want(name):
        return not only or name in only

    if want("scorecard"):
        ev["scorecard"] = _section("scorecard", sec_scorecard, day)
    if want("attribution"):
        ev["attribution"] = _section("attribution", sec_attribution, day)
    if want("adverse"):
        ev["adverse"] = _section("adverse", sec_adverse, day)
    # the tests of the day's commits, for section 6: before the heavy sections, while there is memory
    reruns = commit_test_pass(day) if want("system") and _commit_tests_first() else None
    # 3b. the fills in the last 24 h before each market's own clock (R-261207-10);
    # IMM_REVIEW_EVEFILLS=0 turns it off
    if want("eve_fills") and os.environ.get("IMM_REVIEW_EVEFILLS", "1") != "0":
        ev["eve_fills"] = _section("eve_fills", sec_eve_fills, day)
    # 3c. the breakers' kept sides read directly (imm_keep_report; Jack 2026-12-13: "1, 2, 4");
    # before the registry, whose keep metrics read its days; IMM_REVIEW_KEEP=0 turns it off
    if want("keep") and os.environ.get("IMM_REVIEW_KEEP", "1") != "0":
        ev["keep"] = _section("keep", sec_keep, day)
    # 3d. the day's loss cases, market by market, and the series where they repeat (Jack 2026-12-29:
    # "each large loss or consistent pattern of losses should be picked up and investigated");
    # section 0 flags each; IMM_REVIEW_LOSS_CASES=0 turns it off
    if want("loss_cases") and os.environ.get("IMM_REVIEW_LOSS_CASES", "1") != "0":
        ev["loss_cases"] = _section("loss_cases", sec_loss_cases, day)
    if want("monitors"):
        ev["monitors"] = _section("monitors", sec_monitors, day)
    if want("exits"):         # the exit book (R-261125-07)
        ev["exits"] = _section("exits", sec_exits, day)
    # every event's net, cost and one-way flow, paying or not (R-261128-06)
    if want("concentration") and os.environ.get("IMM_REVIEW_CONCENTRATION", "1") != "0":
        ev["concentration"] = _section("concentration", sec_concentration, day)
    # 1b. the whole day by the bot's own strategies, then by family (Jack 2026-11-29: "it
    # should ideally capture the entire IMM bot"); after the exit book, whose call builds the day's
    # hourly moat (its time is not this section's); IMM_REVIEW_BOOKS=0 turns it off
    if want("books") and os.environ.get("IMM_REVIEW_BOOKS", "1") != "0":
        ev["books"] = _section("books", sec_books, day)
    # 1c. every running test and what to test next (Jack 2026-12-14: "is the bot coming up with new
    # ideas to test? and suggestions on improving the existing test? it should"); after 1b, which it reads
    if want("tests") and os.environ.get("IMM_REVIEW_TESTS", "1") != "0":
        ev["tests"] = _section("tests", sec_tests, day, ev)
    if want("moat"):          # before the counterfactual: it nets estimates with the priors
        ev["moat"] = _section("moat", sec_moat, day)
    # 2c. the exit book priced: what closing each held market whose program ended frees against what
    # it gives up (imm_exit_value, R-261214-09; Jack 2026-12-15: "yes"); after the moat, whose priors
    # give the book's net per $1k; read-only, places nothing; IMM_REVIEW_EXIT_VALUE=0 turns it off
    if want("exit_value") and os.environ.get("IMM_REVIEW_EXIT_VALUE", "1") != "0":
        ev["exit_value"] = _section("exit_value", sec_exit_value, day)
    # 2d. the programs about to start on series that lately lost money; IMM_REVIEW_LOSERS_AHEAD=0 off
    if want("losers_ahead") and os.environ.get("IMM_REVIEW_LOSERS_AHEAD", "1") != "0":
        ev["losers_ahead"] = _section("losers_ahead", sec_losers_ahead, day)
    if want("counterfactual"):
        ev["counterfactual"] = _section("counterfactual", sec_counterfactual, day)
    if want("coverage"):
        ev["coverage"] = _section("coverage", sec_coverage, day)
    # 5b. how fast new programs get quoted (imm_capture; Jack 2026-12-10, of the farming
    # levers: "focus on 1 and 3"); IMM_REVIEW_CAPTURE=0 turns it off
    if want("capture") and os.environ.get("IMM_REVIEW_CAPTURE", "1") != "0":
        ev["capture"] = _section("capture", sec_capture, day)
    if want("system"):
        ev["system"] = _section("system", sec_system, day, bootstrap_days=bootstrap_days, reruns=reruns)
    # 6b. the independent limits audit, every 5 min (Jack 2026-12-06: "Yes, add it"): its day
    # and whether it is still running now; IMM_REVIEW_LIMITS_AUDIT=0 turns it off
    if want("limits_audit") and os.environ.get("IMM_REVIEW_LIMITS_AUDIT", "1") != "0":
        ev["limits_audit"] = _section("limits_audit", sec_limits_audit, day)
    # 6c. the day's email (Jack 2026-12-06: "daily review should also comb through emails of the
    # day and flag any that still need actioning"): read-only, headers only; after the system
    # section, whose Remote Control read it reuses; IMM_REVIEW_EMAIL=0 turns it off
    if want("email") and os.environ.get("IMM_REVIEW_EMAIL", "1") != "0":
        ev["email"] = _section("email", sec_email, day, ev)
    # 6d. the cheap-side books' far-dated series for Jack's OK (Jack 2026-12-06: "bring 'cheap book
    # suggestions for you to approve' into the daily review email so its centralized");
    # IMM_REVIEW_CHEAP=0 turns it off
    if want("cheap") and os.environ.get("IMM_REVIEW_CHEAP", "1") != "0":
        ev["cheap"] = _section("cheap", sec_cheap_approvals, day)
    # 6e. the risk daemon's shadow day (north star R2; Jack 2026-12-09: "Yes" to this readout);
    # IMM_REVIEW_RISK_DAEMON=0 turns it off
    if want("risk_daemon") and os.environ.get("IMM_REVIEW_RISK_DAEMON", "1") != "0":
        ev["risk_daemon"] = _section("risk_daemon", sec_risk_daemon, day)
    # 6f. the payout-floor watch (Jack 2026-12-10: Kalshi's $1.00 payout minimum goes to $0.01);
    # IMM_REVIEW_PAYOUT_FLOOR=0 turns it off
    if want("payout_floor") and os.environ.get("IMM_REVIEW_PAYOUT_FLOOR", "1") != "0":
        ev["payout_floor"] = _section("payout_floor", sec_payout_floor, day)
    if want("data"):
        ev["data"] = _section("data", sec_data, day)
    if want("changes"):
        ev["changes"] = _section("changes", sec_changes, day)
    # 8b. what the rules did on their own: the wave pace-offs and the family size steps (P4,
    # 2026-12-04: "reports what it did instead of asking"); IMM_REVIEW_RULES=0 turns it off
    if want("rules") and os.environ.get("IMM_REVIEW_RULES", "1") != "0":
        ev["rules"] = _section("rules", sec_rules, day)
    commits = (ev.get("changes") or {}).get("commits") or []
    ev["ledger"] = _section("ledger", sec_ledger, day, commits)
    # every IMM change, measured at 7 days (Jack 2026-11-26); IMM_REVIEW_REGISTRY=0 turns it off
    if want("registry") and os.environ.get("IMM_REVIEW_REGISTRY", "1") != "0":
        ev["registry"] = _section("registry", sec_registry, day)
    # every fair model scored against the market (imm_fair_scorecard.py, Jack
    # 2026-11-26); IMM_REVIEW_MODELS=0 turns it off
    if want("models") and os.environ.get("IMM_REVIEW_MODELS", "1") != "0":
        ev["models"] = _section("models", sec_models, day)
    # where the next dollar of size goes, from the family economics (moat, written
    # above) and the registry's measured margin (imm_allocation.py, Jack
    # 2026-11-26); IMM_REVIEW_ALLOCATION=0 turns it off
    if want("allocation") and os.environ.get("IMM_REVIEW_ALLOCATION", "1") != "0":
        ev["allocation"] = _section("allocation", sec_allocation, day)
    # trading ideas from the data (imm_ideas.py, Jack 2026-11-27: "IMM review
    # should investigate and bring trading ideas like the 'mlb overnight' one");
    # IMM_REVIEW_IDEAS=0 turns it off
    if want("ideas") and os.environ.get("IMM_REVIEW_IDEAS", "1") != "0":
        ev["ideas"] = _section("ideas", sec_ideas, day)
    if reruns is not None:      # the modules refused for memory, once more now the sections are built
        retry_ram_refused(day, reruns)
        ev["system"].update(reruns)
    # 0. the flags the review must raise, found by rule (Jack 2026-11-29); after
    # the system section, whose bot-log pass and git state they read
    if want("flags") and os.environ.get("IMM_REVIEW_FLAGS", "1") != "0":
        ev["flags"] = _section("flags", sec_flags, day, ev)
    # 0b. the north star (Jack 2026-12-06): the whole firm against its milestone (2x first), the
    # plan's workstreams and the steps taken; after the flags and the system section, whose
    # counts it reads; IMM_REVIEW_NORTHSTAR=0 turns it off
    if want("northstar") and os.environ.get("IMM_REVIEW_NORTHSTAR", "1") != "0":
        ev["northstar"] = _section("northstar", sec_northstar, day, ev)
    # 1d. the next 7 days (Jack 2026-12-28): settlements with the dollars at risk, program ends, dated
    # tests and re-checks; after 1c and 0b, whose dates it reads; IMM_REVIEW_NEXT7=0 turns it off
    if want("next7") and os.environ.get("IMM_REVIEW_NEXT7", "1") != "0":
        ev["next7"] = _section("next7", sec_next7, day, ev)
    if want("self"):          # last: it reads the other sections' times and the ledger
        ev["self"] = _section("self", sec_self, day, ev)
    ev["secs"] = round(time.time() - t0, 1)
    ev["errors"] = {k: v.get("error") for k, v in ev.items() if isinstance(v, dict) and v.get("error")}
    if want("scorecard"):
        append_scorecard(day, ev.get("scorecard") or {})
    d = os.path.join(REVIEW_DIR, day.isoformat())
    # Render before writing anything. A section that raises is reported in the
    # pack and in evidence.json, and both files are replaced whole (11/27: a
    # KeyError in section 9 left evidence.md at 0 bytes, R-261127-05). If even
    # the head fails, a stub says so -- under the launcher's 8 KB floor, so it
    # alerts and sends the fallback -- and collect still exits 1.
    stub = None
    sections: list = []
    try:
        text, failed = render_evidence_parts(ev, sections)
    except Exception:                   # noqa: BLE001 -- reported in the stub and the exit code
        text, failed = None, []
        stub = (f"# IMM evidence pack: ET day {day.isoformat()}\n\n**The pack failed to render.** evidence.json "
                f"beside this file is whole: read it there.\n\n```\n{traceback.format_exc()}```\n")
        ev.setdefault("errors", {})["render"] = "the whole pack failed to render"
    if failed:
        ev["render_failed"] = failed
        ev.setdefault("errors", {})["render"] = "; ".join(
            f"{x['section']}: {x['error']}" for x in failed)[:500]
    _write_json(os.path.join(d, "evidence.json"), ev)
    _write_text(os.path.join(d, "evidence.md"), text if text is not None else stub)
    if text is None:
        raise RuntimeError("the evidence pack failed to render: a stub and a whole evidence.json were written")
    if len(sections) == 2:              # after the whole pack: a fault here costs only the sections
        try:
            write_evidence_sections(d, sections[0], sections[1], day.isoformat())
        except Exception as e:          # noqa: BLE001 -- the pack stands; said on the console
            print(f"! the pack's sections were not written ({type(e).__name__}: {e}): read evidence.md")
    return ev


def append_scorecard(day: date, sc: dict) -> None:
    d = sc.get("day_totals") or {}
    if not d:
        return
    path = os.path.join(REVIEW_DIR, "scorecard.csv")
    cols = ["day", "rew", "pnl", "net", "real", "du", "fills", "cts", "rest", "mk", "mk_cts", "mt",
            "mt_cts", "markets", "markets_rew", "inv_cts", "sharpe30", "maxdd30", "tax30"]
    row = {k: d.get(k) for k in cols}
    row["day"] = day.isoformat()
    w30 = sc.get("30d") or {}
    row.update({"sharpe30": w30.get("sharpe"), "maxdd30": w30.get("max_dd"), "tax30": w30.get("tax")})
    rows = []
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(fh) if r.get("day") != row["day"]]
    rows.append({k: ("" if row.get(k) is None else row[k]) for k in cols})
    rows.sort(key=lambda r: r["day"])
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in cols})


def _fmt(v, nd=2) -> str:
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:,.{nd}f}"
    return str(v)


def _c(v) -> str:
    return "n/a" if v is None else f"{v:+.1f}c"


def _ev_head(ev: dict, a) -> None:
    day = ev["day"]
    a(f"# IMM evidence pack: ET day {day}")
    a(f"Window {ev['window_et'][0]} -> {ev['window_et'][1]} ET. Built {et_str(ev['generated'], '%Y-%m-%d %H:%M')} "
      f"ET in {ev.get('secs')}s by imm_review.py v{ev.get('version')}. Tags: [M] measured, [MOD] modelled.")
    if ev.get("errors"):
        a("")
        a("**Sections that failed (treat as data-health findings):** " + "; ".join(
            f"{k}: {v}" for k, v in ev["errors"].items()))


def _ev_scorecard(ev: dict, a) -> None:
    # 1 scorecard
    sc = ev.get("scorecard") or {}
    a("\n## 1. Scorecard")
    dt = sc.get("day_totals") or {}
    if dt:
        w7, w30, wi = sc.get("7d") or {}, sc.get("30d") or {}, sc.get("inception") or {}
        a("| | Day | 7d avg | 30d avg | Inception avg |")
        a("|---|---:|---:|---:|---:|")
        a(f"| Rewards [MOD] | {usd(dt.get('rew'))} | {usd(w7.get('rew_mean'))} | {usd(w30.get('rew_mean'))} | {usd(wi.get('rew_mean'))} |")
        a(f"| Trading MTM [M] | {usd(dt.get('pnl'))} | {usd(w7.get('pnl_mean'))} | {usd(w30.get('pnl_mean'))} | {usd(wi.get('pnl_mean'))} |")
        a(f"| Net | {usd(dt.get('net'))} | {usd(w7.get('mean'))} | {usd(w30.get('mean'))} | {usd(wi.get('mean'))} |")
        a(f"| Avg $ resting | {usd0(dt.get('rest'), False)} | {usd0(w7.get('rest_mean'), False)} | {usd0(w30.get('rest_mean'), False)} | {usd0(wi.get('rest_mean'), False)} |")
        a(f"| Fills / contracts | {int(_f(dt.get('fills')))} / {_f(dt.get('cts')):,.0f} | | | |")
        a(f"| Markets with rewards / filled | {dt.get('markets_rew')} / {dt.get('markets_filled')} of {dt.get('markets')} | | | |")
        a("")
        for lab, w in (("7d", w7), ("30d", w30), ("Inception", wi)):
            if w.get("n"):
                a(f"- {lab} ({w.get('n')} days from {w.get('from')}): Sharpe {_fmt(w.get('sharpe'))}, "
                  f"Sortino {_fmt(w.get('sortino'))}, max drawdown {usd(w.get('max_dd'))}, worst day {usd(w.get('worst'))}, "
                  f"green {w.get('green')}/{w.get('n')}, trading/rewards tax {_fmt(w.get('tax'), 3)}, "
                  f"net per $1k resting/day {_fmt(w.get('net_per_1k_rest'), 3)}")
        if w30.get("worst_day"):
            a(f"- 30d worst day: {w30['worst_day']}")
    else:
        a("- No day-archive row for this day (dashboard not archived yet?).")
    chk = sc.get("dash_check")
    if chk:
        ok = abs(_f(chk["diff_rew"])) < 1 and abs(_f(chk["diff_pnl"])) < 1
        a(f"- Dashboard check: summary rew {chk['dash_rew']} / pnl {chk['dash_pnl']} vs archive "
          f"{chk['archive_rew']} / {chk['archive_pnl']} -> {'OK' if ok else 'MISMATCH'}")
    if sc.get("recent"):
        a("\nLast 14 days (net = rewards + trading):")
        a("| Day | Rewards | Trading | Net | Fills | Contracts | $ resting |")
        a("|---|---:|---:|---:|---:|---:|---:|")
        for r in sc["recent"]:
            a(f"| {r['d']} | {usd(r['rew'])} | {usd(r['pnl'])} | {usd(r['net'])} | {r['fills']} | {r['cts']:,} | {usd0(r['rest'], False)} |")
    now = sc.get("now") or {}
    if now:
        a(f"\nNow (status {now.get('updated_at')}): {now.get('markets_line')}; inventory "
          f"{_f(now.get('inventory_contracts')):,.0f} contracts; unrealized {usd(now.get('unrealized_mtm'))} [M]; "
          f"errors_today {now.get('errors_today')}; alerts_today {now.get('alerts_today')}; "
          f"halted_until {now.get('halted_until')}")
    if sc.get("today_so_far"):
        t = sc["today_so_far"]
        a(f"Today so far ({t.get('as_of')}): rewards {usd(t.get('rew'))}, trading {usd(t.get('pnl'))}, fills {t.get('fills')}")
    cal = sc.get("calibration") or {}
    cr = sc.get("credits") or {}
    if cal or cr:
        fam = ", ".join(f"{k} {v}" for k, v in (cal.get("by_family") or {}).items())
        a(f"Credits [M]: ledger through {cr.get('through')} ({cr.get('age_days')} days old); last 7 credited days "
          f"{usd(cr.get('last7_credited'), False)}. Paid/est {cal.get('realization_factor')} (by family: {fam}).")
    rc = cal.get("recent") or {}
    if rc.get("ratio"):
        less, more = paid_gaps(rc)

        def names(rows):
            return ", ".join(f"{k} {usd(p, False)} / {usd(e, False)}" for k, p, e in rows[:PAID_GAP_ROWS]) + (
                f" and {len(rows) - PAID_GAP_ROWS} more" if len(rows) > PAID_GAP_ROWS else "")
        a(f"Paid [M] against estimated (MODELLED), the credits of {rc['from']} to {rc['to']} beside the periods they paid: "
          f"{usd(rc['paid'], False)} / {usd(rc['est'], False)} = {rc['ratio']:.3f}. "
          f"Estimate ran high: {names(less) or 'no series'}. Paid more than estimated: {names(more) or 'no series'} "
          f"(a credit is the account's: hand quotes and other bots on the same event are in it). "
          f"Events: `events_paid_less` / `events_paid_more` in reward_calibration.json.")


def _ev_attribution(ev: dict, a) -> None:
    # 2 attribution
    at = ev.get("attribution") or {}
    a("\n## 2. Attribution")
    if at.get("error"):
        a(f"- ERROR: {at['error']}")
    else:
        a("| Family | Day rew | Day trading | Day net | 7d net | 30d net | 30d fills | 30d mark-out to date | 30d 4h |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for f in at.get("families") or []:
            d, s7, s30 = f["day"], f["d7"], f["d30"]
            a(f"| {f['family']} | {usd(d['rew'])} | {usd(d['pnl'])} | {usd(d['net'])} | {usd(s7['net'])} | "
              f"{usd(s30['net'])} | {int(s30['fills'])} | {_c(s30.get('mt_c'))} | {_c(s30.get('m4_c'))} |")
        a("\nWorst events (day; the 0.1c tick is a 0.1c mark move on what the event held, and a net no bigger "
          "than it is WITHIN A TICK, R-261130-07):")
        for r in at.get("worst_events") or []:
            tick = f"; 0.1c tick {_tick_str(r.get('held'))}" if r.get("tick") else ""
            a(f"- {r['event']}: net {usd(r['net'])} (rew {usd(r['rew'])}, trading {usd(r['pnl'])}, "
              f"{int(r['fills'])} fills / {r['cts']:,.0f} cts, mark-out to date {_c(r.get('mt_c'))}{tick})"
              + (": **WITHIN A TICK**" if r.get("within_tick") else ""))
        a("\nBest events (day):")
        for r in at.get("best_events") or []:
            a(f"- {r['event']}: net {usd(r['net'])} (rew {usd(r['rew'])}, trading {usd(r['pnl'])})")
        if at.get("worst_markets"):
            a("\nWorst markets by trading (day):")
            for r in at["worst_markets"]:
                a(f"- {r['ticker']}: trading {usd(r['pnl'])} (new fills {usd(r['new_fills'])}, carry re-marked "
                  f"{usd(r['carry_remark'])}, carry settled {usd(r['carry_settled'])}), rew {usd(r['rew'])}, "
                  f"{r['cts']:,} cts, mark-out {_c(r.get('mt_c'))}, end pos {r.get('pos1')}, settled {r.get('settled')}")
        if at.get("persistent_losers"):
            a("\nPersistent losers (series net < -$25 over 30d AND < 0 over 7d):")
            for r in at["persistent_losers"]:
                a(f"- {r['series']} ({r['family']}): 30d {usd(r['net30'])} (rew {usd(r['rew30'])}, trading "
                  f"{usd(r['pnl30'])}), 7d {usd(r['net7'])}, mark-out {_c(r.get('mt_c30'))}")
            _ev_side_split(at.get("side_split"), [(r["series"], r.get("sides")) for r in at["persistent_losers"]], a)
        if at.get("top_series_30d"):
            a("\nTop series 30d: " + ", ".join(f"{r['series']} {usd0(r['net30'])}" for r in at["top_series_30d"]))
    ex = ev.get("exits") or {}
    if ex.get("error"):
        a(f"\nThe exit book: ERROR {ex['error']}")
    elif ex.get("note"):
        a(f"\nThe exit book: {ex['note']}")
    elif ex:
        # R-261125-07: whether exits from programs that ended are working
        a(f"\n**The exit book** (R-261125-07; MEASURED: the bot's position snapshot at {ex.get('snapshot_at')} "
          f"ET and the day's fills): {ex.get('markets')} held markets whose series had no paying pool on the "
          f"day, {_f(ex.get('contracts')):,.0f} contracts, {usd(ex.get('unrealized'))} unrealized at the bot's "
          f"marks. The day's fills closed {_f(ex.get('closed_day')):,.0f} contracts; {ex.get('riding')} closed "
          "nothing. Days to flat is the position over the day's closing pace.")
        if ex.get("by_family"):
            a("| Family | Markets | Contracts | Unrealized | Closed in the day | Closed nothing |")
            a("|---|---:|---:|---:|---:|---:|")
            for f, v in ex["by_family"].items():
                a(f"| {f} | {v['markets']} | {_f(v['contracts']):,.0f} | {usd(v['unrealized'])} | "
                  f"{_f(v['closed_day']):,.0f} | {v['riding']} |")
        if ex.get("rows"):
            a("Largest losses first:")
            a("| Market | Position | Avg cost | Mark | Unrealized | Closed in the day | Days to flat |")
            a("|---|---:|---:|---:|---:|---:|---:|")
            for x in ex["rows"]:
                flat = (f"{x['days_to_flat']:g}" if x.get("days_to_flat") is not None
                        else ("none closed" if x.get("managed") else "riding (no orders)"))
                a(f"| {x['ticker']} | {_f(x['pos']):+,.0f} | {_cents(x.get('avg_c'))} | {_cents(x.get('mark_c'))} | "
                  f"{usd(x.get('unrealized'))} | {_f(x.get('closed_day')):,.0f} | {flat} |")


def _ev_side_split(ss: Optional[dict], rows: List[Tuple[str, Optional[dict]]], a) -> None:
    """The side-split lines under a table (fills_by_side): nothing when it is off."""
    if not ss:
        return
    if ss.get("error"):
        a(f"Fills by our book side: FAILED ({ss['error']}).")
        return
    a(f"Fills by our book side, {ss.get('from')} to {ss.get('to')} ({_ns_span(ss.get('days'))}) [M] (R-261130-06): "
      "bids bought YES, asks sold it; each fill valued to date (the settlement, else the bot's newest mark, else "
      f"the market's value); the mid band is fills at {SIDE_MID[0]:g}-{SIDE_MID[1]:g}c; taker and pad fills left "
      f"out as the mark-outs leave them. ONE-SIDED: one side carries {SIDE_ONE_SIDED:.0%}+ of the loss on "
      f"{SIDE_ONE_SIDED_CTS:,.0f}+ contracts, a leak to name by its side.")
    for k, x in rows:
        a(_side_text(k, x))


def _cents(v) -> str:
    return "n/a" if v is None else f"{_f(v):.1f}c"


def _ev_adverse(ev: dict, a) -> None:
    # 3 adverse
    at = ev.get("attribution") or {}   # its table reads section 2's families
    ad = ev.get("adverse") or {}
    a("\n## 3. Adverse selection")
    if at.get("families"):
        a("| Family (30d) | fill edge | 5m | 30m | 4h | to date | contracts |")
        a("|---|---:|---:|---:|---:|---:|---:|")
        for f in at["families"]:
            s30 = f["d30"]
            if _f(s30.get("cts")) <= 0:
                continue
            a(f"| {f['family']} | {_c(s30.get('fe_c'))} | {_c(s30.get('m5_c'))} | {_c(s30.get('mk30_c'))} | "
              f"{_c(s30.get('m4_c'))} | {_c(s30.get('mt_c'))} | {_f(s30.get('cts')):,.0f} |")
    a(f"\nToxic-halt sink (day): {ad.get('toxic')}; most picked-off events: {ad.get('pickoff_events')}; "
      f"sweep trips: {ad.get('sweeps')}")
    mon = (ev.get("monitors") or {}).get("monitors") or []
    if mon:
        a("\nMonitors (latest stored day; they run 06:45-08:30, so usually the day before):")
        for m in mon:
            a(f"- {m['monitor']}: {m.get('day', m.get('status'))} "
              f"{json.dumps(m.get('fields') or {}, sort_keys=True)[:300]}")


def _ev_eve_fills(ev: dict, a) -> None:
    # 3b the fills before each market's own decision (R-261207-10)
    ef = ev.get("eve_fills")
    a("\n## 3b. Fills before the decision (the last 24 h before each market's own clock) [MEASURED]")
    if not ef:
        a("- not collected (IMM_REVIEW_EVEFILLS=0 turns it off)")
        return
    if ef.get("error"):
        a(f"- ERROR: {ef['error']}")
        return
    if not ef.get("fills"):
        a(f"- no fills in the {ef.get('days')} ET days {ef.get('from')} to {ef.get('to')}")
        return
    t, ap, ck = ef.get("total") or {}, ef.get("apart") or {}, ef.get("clocks") or {}
    hrs = " / ".join(f"{_fmt(_f(lo), 0)}-{_fmt(_f(hi), 0)}" for lo, hi in ef.get("buckets") or [])
    a(f"Every fill of the {ef['days']} ET days {ef['from']} to {ef['to']} ({ef['fills']:,} fills on "
      f"{ef.get('tickers', 0):,} markets), timed against its market's own clock: the cutoff the bot's selection "
      f"snapshot records ({ck.get('snapshot', 0):,} markets), else the Vercel families' measured day 00:00Z "
      f"({ck.get('measured day', 0):,}). Eve fills = maker fills inside {_fmt(_f(ef.get('hours')), 0)} h of it: "
      f"{t.get('fills', 0):,} fills, {_f(t.get('cts')):,.0f} contracts, {usd(t.get('usd'))} to date "
      f"({_c(t.get('c'))} a contract); the day {t.get('day_fills', 0):,} fills, {_f(t.get('day_cts')):,.0f} "
      f"contracts, {usd(t.get('day_usd'))} ({_c(t.get('day_c'))}). To date = the settlement, else the bot's held "
      "mark, else the market record (the dashboard's to-date mark); the 5-min and 4-h mark-outs are the "
      f"dashboard's per-fill marks. FLAG: a family whose eve fills, the day's or the window's, mark at "
      f"{_c(ef.get('flag_c'))} a contract or worse on {_f(ef.get('flag_cts')):,.0f}+ contracts.")
    rows = ef.get("families") or []
    if rows:
        a(f"| Family | Day: contracts, $ to date (c/ct) | {ef['days']} days: fills, contracts, $ to date (c/ct) | "
          f"5 min / 4 h (c/ct) | Contracts by hours to the clock ({hrs}) | ET hours (most contracts) | Flag |")
        a("|---|---:|---:|---:|---:|---|---|")
        for r in rows:
            day_cell = (f"{_f(r.get('day_cts')):,.0f}, {usd(r.get('day_usd'))} ({_c(r.get('day_c'))})"
                        if r.get("day_cts") else "none")
            a(f"| {r['family']} | {day_cell} | {r['fills']:,}, {_f(r['cts']):,.0f}, {usd(r['usd'])} "
              f"({_c(r.get('c'))}) | {_c(r.get('m5_c'))} / {_c(r.get('m4_c'))} | "
              + " / ".join(f"{_f(x):,.0f}" for x in r.get("hours") or []) + " | "
              + ", ".join(f"{int(hr):02d}h {_f(n):,.0f}" for hr, n in r.get("et_hours") or [])
              + f" | {('**' + r['flag'].upper() + '**') if r.get('flag') else ''} |")
        if (ef.get("families_n") or 0) > len(rows):
            a(f"- and {ef['families_n'] - len(rows)} more families with eve fills")
    for r in rows:
        if not r.get("flag"):
            continue
        a(f"- FLAG {r['family']} ({r['flag'].replace('+', ' and ')}): "
          + "; ".join(f"{e['event']} {_f(e['cts']):,.0f} ct {usd(e['usd'])} ({_c(e.get('c'))}), "
                      f"{_fmt(_f(e.get('h_min')), 1)}-{_fmt(_f(e.get('h_max')), 1)} h before its clock, last fill "
                      f"{e.get('day')}" for e in r.get("events") or [])
          + ". Read the fills against the book before calling it a pick-off: news the cutoff missed, a sweep, "
            "or carry into the decision.")
    def part(k: str, label: str) -> str:
        x = ap.get(k) or {}
        if not x.get("fills"):
            return ""
        top = ", ".join(f"{f_} {_f(n):,.0f}" for f_, n in x.get("top") or [])
        return f"{x['fills']:,} {label} ({_f(x.get('cts')):,.0f} ct; most: {top})"
    rest = [p for p in (part("taker_pad", "taker or pad fills inside the window"),
                        part("after", "fills after their market's clock"),
                        part("no_clock", "fills on markets with no clock")) if p]
    if rest:
        a("Counted apart: " + "; ".join(rest) + ".")


def _stop_txt(x: dict) -> str:
    """A miss's stop facts (attach_stops), as the line's tail."""
    return f" -- STOPPED BY THE BOT OR JACK: {x['stop']}" if x.get("stop") else ""


def _ends_txt(x: dict, as_of: float) -> str:
    """A gap row's end (the earliest of the bot's cutoff, the close and the program
    end over its markets) and its series' program history (attach_program_life)."""
    import imm_program_life as pl
    e = _ts_of(x.get("end"))
    parts = []
    if e is not None:
        parts.append(f"ends {pl.both(e)}, {pl.dur(e - as_of)} left" if e > as_of else f"ended {pl.et(e)}")
    if x.get("series_programs"):
        parts.append(f"series' programs {x['series_programs']}")
    return f" [{'; '.join(parts)}]" if parts else ""


def _ev_counterfactual(ev: dict, a) -> None:
    # 4 counterfactual
    cf = ev.get("counterfactual") or {}
    a("\n## 4. Counterfactual: paying markets we did not quote [MOD]")
    st = cf.get("stops") or {}
    if st.get("series") or st.get("error"):
        err = st.get("error") or "; ".join(st.get("errors") or [])
        a(f"Stops (12/03): of the {st.get('series') or 0} series in the lists below, {st.get('stopped') or 0} carry "
          "a stop -- the bot's block, its scan exclusion list, a live settlement source by its rule, Jack's dated "
          "word in git, its code notes -- shown as STOPPED on the line: a re-open question, never 'nobody decided'"
          + (f". Lookup errors: {err}" if err else "") + ".")
    if cf.get("error") or cf.get("gaps_error"):
        a(f"- ERROR: {cf.get('error') or cf.get('gaps_error')}")
    u = cf.get("universe") or {}
    if u:
        a(f"Universe (dashboard cache {et_str(cf.get('gaps_as_of'))}): {u.get('programs')} programs, pool "
          f"{usd0(u.get('pool_total'), False)}/day; quoted {u.get('quoted')} mkts in {u.get('quoted_events')} events "
          f"(cap {u.get('event_cap')}); {u.get('unquoted_rows')} unquoted rows; {u.get('books_read')} books read "
          f"({u.get('books_batched') or 0} in {u.get('book_calls') or 0} batch calls"
          f"{'; batch error: ' + str(u.get('batch_error')) if u.get('batch_error') else ''}); "
          f"the gap scan left {usd0(u.get('unest_pool'), False)}/day unread (its own count, most of it estimated "
          f"elsewhere: see the classes below); estimated missed total {usd(u.get('est_missed_total'), False)}/day.")
    um = cf.get("unmeasured") or {}
    if um.get("classes"):
        a(f"\nUnmeasured pool by class (R-261124-21): of {usd0(um.get('gap_scan_unest_pool'), False)}/day the gap scan "
          f"left unread, {usd0(um.get('unmeasured_pool'), False)}/day is read by nothing, "
          f"{usd0(um.get('unmeasured_not_blocked'), False)}/day of it NOT blocked on purpose. {um.get('basis')}.")
        a("| Class | Events | Pool $/day | Estimate $/day | Estimated by |")
        a("|---|---:|---:|---:|---|")
        for k, v in um["classes"].items():
            if "est_x1" in v:
                est = f"x1 {usd(v['est_x1'], False)}, x3 {usd(v['est_x3'], False)}"
            elif "est" in v:
                est = f"{usd(v['est'], False)} ({usd(v['est_under_1_per_mkt'], False)} from mkts under $1/day)"
            else:
                est = "none"
            a(f"| {k} | {v['events']} | {usd0(v['pool'], False)} | {est} | {v['by']} |")
    wd = cf.get("whole_day") or {}
    if wd.get("scans"):
        eb = wd.get("ended_before_review") or {}
        a(f"\nTHE WHOLE ET DAY from every hourly gap scan (R-261124-24): {wd['scans']} scans "
          f"{et_str(_ts_of(wd.get('first')))} to {et_str(_ts_of(wd.get('last')))} ET, {wd.get('covered_hours')}h covered. "
          f"{eb.get('events')} estimated events ENDED BEFORE THIS REVIEW (not in the morning scan): "
          f"{usd(eb.get('est_days'), False)} modelled over the day, net {usd(eb.get('est_net'), False)}. "
          f"Pool nothing read: {usd0(wd.get('unread_pool_days'), False)} pool-days. {wd.get('basis')}.")
        a("| Reason class | Events | Pool-days | Modelled $ over the day | Adj $ | Unread pool-days |")
        a("|---|---:|---:|---:|---:|---:|")
        for k, v in (wd.get("by_class") or {}).items():
            a(f"| {k} | {v['events']} | {usd0(v['pool_days'], False)} | {usd(v['est_days'], False)} | "
              f"{usd(v['est_adj'], False)} | {usd0(v['unread_pool_days'], False)} |")
        if wd.get("top"):
            a("Top misses over the whole day, ranked by NET:")
            for x in wd["top"][:12]:
                a(f"- {x['event']} [{x['class']}: {x['reason']}] {x['hours']}h unquoted, {usd(x['est_days'], False)} "
                  f"modelled over the day -> net {usd(x['est_net'], False)} ({x.get('family')}, tax {x.get('tax')})"
                  f"{'' if x.get('in_morning_scan') else ' -- ENDED BEFORE THE REVIEW'}{_stop_txt(x)}")
    elif wd.get("note") or wd.get("error"):
        a(f"\nWhole-day gap scans: {wd.get('note') or 'ERROR ' + str(wd.get('error'))}")
    r = cf.get("realisation") or {}
    a(f"Estimates shown raw and x{r.get('factor')} ({r.get('note')}).")
    if cf.get("by_class"):
        a("| Reason class | Rows | Pool $/day | Est $/day | Adj $/day |")
        a("|---|---:|---:|---:|---:|")
        for k, v in cf["by_class"].items():
            a(f"| {k} | {v['rows']} | {usd0(v['pool'], False)} | {usd(v['est'], False)} | {usd(v['est_adj'], False)} |")
    pm = cf.get("program_life") or {}
    as_of = _f(pm.get("as_of")) or time.time()
    if pm:
        age = (f"written {(as_of - _f(pm['file_at'])) / 3600.0:.0f}h before this pack" if pm.get("file_at")
               else "")
        a("\nProgram life (12/05): every miss below shows when it stops (ET and UTC: the earliest of the bot's "
          "cutoff, the close and the program end) and its series' programs over the last 90 days -- how many, the "
          "share of days one paid, the listed pool averaged over the days (reward_programs.json"
          + (f", {age}" if age else "") + ", plus the hourly scans for what listed since). A $/day off a program "
          "that ends tomorrow, or a series that pays a few days a quarter, is not a $/day to enrol on [MODELLED]"
          + (f". UNKNOWN this run: {pm['error']}" if pm.get("error") else "") + ".")
    if cf.get("top_estimated"):
        a(f"\nTop estimated misses, ranked by NET ({cf.get('net_basis')}):")
        for x in cf["top_estimated"]:
            a(f"- {x['event']} [{x['class']}: {x['reason']}] pool {usd0(x['pool'], False)}/day, est "
              f"{usd(x['est'], False)} -> adj {usd(x['est_adj'], False)} -> net {usd(x.get('est_net'), False)} "
              f"({x.get('family')}, tax {x.get('tax')}), {x['n_est']}/{x['n']} mkts read - {x['title']}"
              f"{_ends_txt(x, as_of)}{_stop_txt(x)}")
    if cf.get("top_unestimated_pool"):
        a("\nBiggest pools the gap scan left unread (with who measures them instead):")
        for x in cf["top_unestimated_pool"]:
            a(f"- {x['event']} [{x['class']}: {x['reason']}; {x.get('measured_by') or '?'}] pool "
              f"{usd0(x['pool'], False)}/day, {x['n']} mkts - {x['title']}{_ends_txt(x, as_of)}{_stop_txt(x)}")
    if cf.get("not_enrolled_top"):
        if pm.get("ranked_by") == "x1_90d":
            a(f"\nNot-enrolled series (imm_unquoted calls {cf.get('not_enrolled_calls')}), ranked by x1 over the NEXT "
              f"90 DAYS (12/05): 'x1 now' is the scan's $/day for us at x1 on today's pool; 'x1 90d' is x1 now times "
              f"the series' listed pool over the next 90 days -- what pays now until it ends, then its average over "
              f"its days since its first program, 30 to 90 -- over what pays it now, both from its program: line "
              f"(which prints the ratio; 'x1 avg' takes the average alone). All MODELLED. "
              f"Step 5's $5/day bar is on x1 90d. The top {NOT_ENROLLED_TOP_AVG} by x1 90d, plus the top "
              f"{NOT_ENROLLED_TOP_NOW} by x1 now; {pm.get('flagged')} of the {pm.get('series')} series scanned are "
              f"SHORT-LIVED (nothing pays now; what pays ends within 48h and nothing says it re-lists -- new, or "
              f"paid on under half its days; or today's pool is a short boost: the next 90 days come to under half "
              f"of it):")
        else:
            a(f"\nNot-enrolled series (imm_unquoted calls {cf.get('not_enrolled_calls')}), ranked by x1 on TODAY's "
              f"pool -- each series' program life is unknown this run ({pm.get('error') or 'not read'}), so no x1 "
              f"here is a $/day to enrol on:")
        for x in cf["not_enrolled_top"]:
            title = f' "{x["title"]}"' if x.get("title") else ""
            avg = (f"avg {usd(x['x1_avg'], False)}" if x.get("x1_avg") is not None
                   else "no history to average")          # a program only the hourly scan has seen
            fwd = f", x1 90d {usd(x['x1_90d'], False)}/day ({avg})" if x.get("x1_90d") is not None else ""
            why_in = " [listed for x1 now]" if x.get("listed_for") == "x1 now" else ""
            a(f"- {x['series']}{title} ({x.get('fam')}): pool {usd0(x.get('pool'), False)}/day, x1 now {x.get('x1')} "
              f"x3 {x.get('x3')} $/day{fwd}, call {x.get('call')} - {x.get('why')}{why_in}{_stop_txt(x)}")
            if x.get("life_txt"):
                a(f"  - program: {x['life_txt']}")
            elif x.get("end"):
                a(f"  - program:{_ends_txt({'end': x['end']}, as_of)} (its history is unknown)")
            if x.get("life_flags"):
                a(f"  - SHORT-LIVED: {'; '.join(x['life_flags'])}")
    bl = cf.get("blocked_scored") or {}
    if bl.get("error"):
        a(f"\nBlocked series: not scored this run ({bl['error']})")
    elif bl.get("rows"):
        a(f"\nBlocked on purpose, scored too (R-261220-16): {bl['series']} paying series, pool "
          f"{usd0(bl['pool'], False)}/day, worth at most {usd(bl['x1'], False)}/day to us at x1 in all (MODELLED). Were they "
          f"open, the calls would be {bl.get('calls')}. They stay blocked: a re-open is Jack's call, naming the stop. "
          f"Listed: pools of {usd0(BLOCKED_BIG_POOL, False)}/day and up, any ADD, and the top {BLOCKED_TOP} by x1 90d:")
        for x in bl["rows"]:
            fwd = f", x1 90d {usd(x['x1_90d'], False)}/day" if x.get("x1_90d") is not None else ""
            cap = "at most " if x.get("x1_max") else ""
            worth = f"x1 now {cap}{usd(x['x1'], False)}/day{fwd}" if x.get("x1") is not None else "x1 not read"
            a(f"- {x['series']} \"{x.get('title') or ''}\" ({x.get('fam')}): pool {usd0(x.get('pool'), False)}/day, "
              f"{worth}; {x.get('why')}; if open: {x.get('open_call') or 'not read yet'} - {x.get('open_why')}")
    if cf.get("config_gaps"):
        a("\nConfig gaps (standing down, fail closed):")
        for x in cf["config_gaps"]:
            a(f"- {x['event']} since {x['since']}: {x['msg']}")
    sel = cf.get("selection") or {}
    if sel.get("decisions"):
        a(f"\nAllowed candidates by decision ({sel.get('snapshots')} hourly snapshots; avg modelled $/day):")
        a("; ".join(f"{k} {v['tickers']} mkts / {usd(v['avg_est_day'], False)}" for k, v in list(sel["decisions"].items())[:14]))
        if sel.get("top_cut"):
            a("Top cut candidates: " + "; ".join(f"{x['event']} ({x['decision']}) {usd(x['avg_est_day'], False)}"
                                                 for x in sel["top_cut"][:10]))
        fm = sel.get("floor_misses") or {}
        if payout_floor.current():
            a(f"{payout_floor.describe()[0].upper() + payout_floor.describe()[1:]}. {fm.get('paid_by_day')} of the "
              f"market-periods below are under it and count no miss.")
        a(f"Floor misses: of {fm.get('periods_ending')} market-periods ending in the day, {fm.get('under_090')} closed "
          f"under $0.90 of modelled accrual ({usd(fm.get('under_090_modelled'), False)} earned nothing) and "
          f"{fm.get('near_090_100')} at $0.90-1.00 ({usd(fm.get('near_modelled'), False)}; paid/est ~1.1 may still clear). "
          f"By series {fm.get('by_series')}; top {fm.get('top')}")
        sp = fm.get("split") or {}
        if sp:
            q, dr = sp.get("quoted_to_end") or {}, sp.get("dropped") or {}
            wf = fm.get("wave_forced") or {}
            c7 = fm.get("cost_7d") or {}
            cq, cd = c7.get("quoted_to_end") or {}, c7.get("dropped") or {}
            a(f"Floor misses by cause (R-261124-23): {q.get('n')} QUOTED TO THE END ({usd(q.get('modelled'), False)}; "
              f"{q.get('by_series')}) vs {dr.get('n')} DROPPED by the floor logic, accrual left over "
              f"({usd(dr.get('modelled'), False)}; {dr.get('by_series')}). Wave-forced (a wave list held the event "
              f"through the period end): {wf.get('n')} ({usd(wf.get('modelled'), False)}), by wave {wf.get('by_wave')}.")
            a(f"Floor-miss COST, 7 ET days to the day: quoted-to-the-end markets trading {usd(cq.get('pnl'))} on "
              f"{cq.get('fills')} fills, ~{usd0(cq.get('rest_avg'), False)} resting per market-day; dropped markets "
              f"trading {usd(cd.get('pnl'))} on {cd.get('fills')} fills. Size each quoted miss needed to reach $1: "
              f"{fm.get('size_needed')}. ({fm.get('cost_basis')})")
        elif fm.get("cost_error"):
            a(f"Floor-miss cost: ERROR {fm['cost_error']}")
    cal = cf.get("calibration") or {}
    a(f"Prediction calibration: {cal}")


def _ev_coverage(ev: dict, a) -> None:
    # 5 coverage
    cv = ev.get("coverage") or {}
    a("\n## 5. Coverage and uptime")
    a(f"- Cycles {cv.get('cycles')}; gap p50 {cv.get('gap_p50_s')}s p95 {cv.get('gap_p95_s')}s max {cv.get('gap_max_s')}s "
      f"at {cv.get('gap_max_at')}; dark minutes (gaps > 10 min) {cv.get('dark_minutes')}; head/tail gaps "
      f"{cv.get('head_gap_min')}/{cv.get('tail_gap_min')} min")
    a(f"- Guard enters: {cv.get('guard_enters')}")


def sec_capture(day: date) -> dict:
    """5b. Program capture speed: every program period that started in the 28 ET days
    to the review day against the first hour we earned on its market (imm_capture,
    read one entry at a time; the lag's cost is MODELLED)."""
    import imm_capture
    return imm_capture.run(day, STATUS_DIR, _fam_key)


def sec_keep(day: date) -> dict:
    """3c. The breakers' kept sides (BREAKER_KEEP_SIDE): every live sweep or tape trip
    that left a side up, its real fills on those orders (MEASURED, marked 5 min / 4 h /
    to date) and their modelled rewards, by slice and family; the review day fresh, the
    six before from imm_keep_report's day files (the registry's keep metrics read them)."""
    import imm_keep_report
    return imm_keep_report.run(day, STATUS_DIR, _fam_key)


def _ev_keep(ev: dict, a) -> None:
    # 3c the breakers' kept sides (the change registry judges keep-metric changes on them)
    import imm_keep_report
    imm_keep_report.render(ev.get("keep") or {}, a)


def _ev_capture(ev: dict, a) -> None:
    # 5b program capture speed (the skill's farming lever 5; the plan's imm/I6)
    import imm_capture
    imm_capture.render(ev.get("capture") or {}, a)


def _ev_system(ev: dict, a) -> None:
    # 6 system
    sy = ev.get("system") or {}
    a("\n## 6. System health")
    if sy.get("error"):
        a(f"- ERROR: {sy['error']}")
    lg = sy.get("log") or {}
    if lg:
        a(f"Bot log files {lg.get('files')}: by severity {lg.get('by_severity')}; process starts {lg.get('starts')}; exits {lg.get('exits')}")
        if sy.get("signatures_backfilled_days"):
            a(f"(signature history back-filled for {sy['signatures_backfilled_days']} prior days)")
        if lg.get("new_groups"):
            # one row a line (R-261203-06): on 12/03 one 7-minute exchange flap printed 25 NEW
            # signatures, all the same sentence over different order ids
            ng = lg["new_groups"]
            a(f"NEW signatures (not seen in the prior 14 days): {lg.get('new_groups_n', len(ng))} line(s)")
            for g in ng:
                x = g["top"]
                more = (f" -- and {g['variants'] - 1} more variant(s) of the same line, x{g['n']:,} in all"
                        if g["variants"] > 1 else "")
                a(f"- [{x['sev']}] x{x['n']}: {x['fp']}{more}{_sig_when(lg, x['fp'])}\n  e.g. {x.get('example')}")
            if lg.get("new_groups_n", 0) > len(ng):
                a(f"- and {lg['new_groups_n'] - len(ng)} more NEW line(s)")
        elif lg.get("new"):
            a("NEW signatures (not seen in the prior 14 days):")
            for x in lg["new"]:
                a(f"- [{x['sev']}] x{x['n']}: {x['fp']}{_sig_when(lg, x['fp'])}\n  e.g. {x.get('example')}")
        if lg.get("spikes"):
            a("SPIKES (>= 3x the 14-day median):")
            for x in lg["spikes"]:
                a(f"- [{x['sev']}] x{x['n']} (median {x['median_14d']}): {x['fp']}{_sig_when(lg, x['fp'])}")
        if lg.get("top"):
            a("Top signatures (severity first):")
            for fp, n, sev in lg["top"][:20]:
                a(f"- [{sev}] x{n}: {fp}{_sig_when(lg, fp)}")
        if lg.get("gone"):
            a("Gone (seen most days before, absent now): " + "; ".join(f"{x['fp'][:80]} (last {x['last']})" for x in lg["gone"][:8]))
    rn = sy.get("runs") or {}
    if rn:
        a(f"Runs started in the day: {len(rn.get('runs') or [])} " + "; ".join(
            f"{x['at']} {x['run_id']} {x['git_sha']}" for x in (rn.get("runs") or [])[:12]))
        if rn.get("env_changes"):
            a("Env changes between runs: " + "; ".join(f"{x['at']} {x['key']}: {x['old']} -> {x['new']}"
                                                       for x in rn["env_changes"][:15]))
    tk = sy.get("tasks") or {}
    if tk:
        if tk.get("error"):
            a(f"Scheduled tasks: {tk['error']}")
        else:
            a(f"Scheduled tasks: {tk.get('count')} KL tasks, {tk.get('running')} running; failing: " + (
                "; ".join(f"{x['task']} {x['hex']} (last {x['last_run']}"
                          + ((", chronic, failing since " + x["since"] if x.get("since")
                              else ", chronic, start unknown (before 11/27's tracking)") if x["chronic"] else "")
                          + ")" for x in tk.get("failing") or []) or "none"))
            for x in tk.get("failing") or []:
                if x.get("why"):
                    a(f"- {x['task']} says why ({x.get('log')}): {_cell(x['why'], 240)}")
            a(f"Disabled: {', '.join(tk.get('disabled') or []) or 'none'}")
    rc = sy.get("remote_control") or {}
    if rc.get("present"):
        span = (f"since {rc['since']} ET" if rc.get("since_known") else f"at least since {rc.get('since')} ET") + (
            f" ({_f(rc.get('hours')) / 24:.1f} days)" if rc.get("hours") is not None else "")
        if rc.get("login") == "dead":
            a(f"**Remote Control (Jack's way in from his phone): the claude login is DEAD {span}**; host process "
              f"{rc.get('host') or '?'}; last check {rc.get('last_check')} ET: {_cell(rc.get('why'), 200)}. The box "
              "cannot be reached from his phone. Only Jack can fix it: `claude auth login` in a terminal on the PC "
              f"(P1 once over {RC_DEAD_P1_HOURS:.0f} h; Jack 10/12: \"ensure that im never in a position where i "
              "cant access\").")
        else:
            a(f"Remote Control: login {rc.get('login')} {span}; host process {rc.get('host') or '?'}; "
              f"last check {rc.get('last_check')} ET.")
    elif rc.get("error"):
        a(f"Remote Control: status unreadable ({rc['error']})")
    if sy.get("task_logs"):
        a("Task-log error lines (dated the day or this morning):")
        for t in sy["task_logs"]:
            for ln in t["lines"]:
                a(f"- {t['task']}: x{ln['n']} {ln['line']}")
    ha = sy.get("health_alert") or {}
    a(f"Health alert: {ha.get('down_lines')} DOWN lines ({ha.get('within_10min_of_restart')} within 10 min of one of "
      f"the bot's {ha.get('bot_starts')} process starts), {ha.get('recovered')} recovered; {ha.get('examples')}")
    sn = sy.get("sync") or {}
    a(f"Repo sync: last run {sn.get('last_run')}, last success {sn.get('last_success')}, failure streak "
      f"{sn.get('failure_streak')} {sn.get('last_failure_msg') or ''}; in day {sn.get('fails_in_day')}/{sn.get('runs_in_day')} failed")
    g = sy.get("git") or {}
    if g:
        a(f"Git (live tree): {g.get('branch')} @ {g.get('head')}, ahead {g.get('ahead')} / behind {g.get('behind')} "
          f"origin/main; {g.get('dirty_count')} tracked files modified but uncommitted; {g.get('untracked_count')} untracked "
          f"outside run-logs; {g.get('worktrees')} worktrees ({g.get('worktrees_missing')} with missing dirs)")
        if g.get("unpushed"):
            a("Unpushed commits: " + "; ".join(g["unpushed"][:10]))
        if g.get("dirty_tracked"):
            a("Uncommitted (ages from the hunks, first seen by a collect: a landing rewrites the file, so its "
              "mtime is not the edit's): " + ", ".join(g["dirty_tracked"][:25]))
        if g.get("hunks_error"):
            a(f"Hunk ages FAILED ({g['hunks_error']}): the ages above are mtimes -- a finding of kind review.")
        if g.get("dirty_stale_24h"):
            a(f"No new change for 24h+ (forgotten commits, not a session at work): {', '.join(g['dirty_stale_24h'])}")
        uc = g.get("uncommitted_code") or {}
        for s in uc.get("untracked_task_scripts") or []:
            a(f"Untracked script a scheduled task runs: {s['path']} (task {', '.join(s['tasks'][:3])}"
              + (f", via {s['via']}" if s.get("via") else "") + ")")
        for x in uc.get("untracked_imported") or []:
            if x.get("tests"):
                a(f"Untracked test of an untracked module: {', '.join(x['tests'])} (for {x['path']})")
    m = sy.get("machine") or {}
    if m:
        a(f"Machine: disk free {m.get('disk_free_gb')} of {m.get('disk_total_gb')} GB, {_runway_text(m)}; "
          f"run-logs/incentive-mm {m.get('status_dir_gb')} GB; "
          f"stale .tmp {m.get('stale_tmp')}; research token {m.get('token_age_days')} days old (1-year life); "
          f"dashboard {m.get('dashboard_age_min')} min old; status {m.get('status_age_min')} min old; memory {m.get('memory')}")
    rt = sy.get("retention") or {}
    if rt.get("present"):
        why = f" ({rt['reason']})" if rt.get("reason") else ""
        stale = " STALE: no run in 30 h" if (rt.get("age_h") or 0) > 30 else ""
        if rt.get("mode") == "apply":
            what = (f"{rt.get('compressed')} files compressed ({rt.get('in_gb')} GB in), {rt.get('freed_gb')} GB "
                    f"freed; {rt.get('remaining')} files ({rt.get('remaining_gb')} GB) past the cutoff still plain"
                    + (f"; stopped at {rt['stopped']}" if rt.get("stopped") else ""))
        elif rt.get("mode") == "dry-run":
            what = (f"would compress {rt.get('candidates')} files ({rt.get('candidates_gb')} GB); an --apply run "
                    f"takes {rt.get('next_run')} ({rt.get('next_run_gb')} GB)")
        else:
            what = "nothing done"
        if rt.get("fleet_candidates") is not None:      # the crypto fleet's logs (2026-11-30)
            what += (f" (of those, the crypto fleet's logs idle {rt.get('fleet_idle_days')}+ days: "
                     f"{rt.get('fleet_candidates')} files, {rt.get('fleet_candidates_gb')} GB"
                     + (f", {rt['fleet_freed_gb']} GB freed" if rt.get("fleet_freed_gb") else "") + ")")
        a(f"Log retention (imm_log_retention, R-261124-03): last run {rt.get('ts')} ({rt.get('age_h')} h ago){stale}, "
          f"mode {rt.get('mode')}{why}: {what}; {rt.get('held')} old files held {rt.get('held_reasons') or {}}; "
          f"skipped {rt.get('skipped') or {}}; failed {len(rt['failed'])}, conflicts {len(rt['conflicts'])}; "
          f"lifetime {rt.get('lifetime_files')} files, {rt.get('lifetime_freed_gb')} GB freed"
          + (f" ({rt['lifetime_fleet_freed_gb']} GB of it crypto fleet logs)" if rt.get("lifetime_fleet_freed_gb") else "")
          + f", {rt.get('lifetime_restored')} restored")
        bad = rt["failed"] + rt["conflicts"]
        if bad:
            a("Log retention FAILURES (the original is kept; read run-logs/incentive-mm/retention/run.log): "
              + "; ".join(f"{x.get('file')}: {x.get('reason')}" for x in bad[:10]))
    elif "retention" in sy:
        a("Log retention: no run yet (Task Scheduler 'KL imm log-retention', 02:40 ET)")
    if "clock_sweep" in sy:
        a(_clock_sweep_line(sy.get("clock_sweep") or {}))
    rr = _clock_sweep_rerun_line(sy.get("clock_sweep_rerun"))
    if rr:
        a(rr)
    tr = _touched_line(sy.get("touched_rerun"))
    if tr:
        a(tr)


def _clock_sweep_rerun_line(rr: Optional[dict]) -> str:
    """Section 6's line on this morning's re-run of the sweep's red modules (clock_sweep_rerun)."""
    if not isinstance(rr, dict) or not rr:
        return ""
    head = "Re-run of what the sweep called red (R-261214-05, each module by name at main, plain, today's date): "
    if rr.get("off"):
        return head + "OFF (IMM_REVIEW_BOMB_RERUN=0); section 0 shows the report's flags as they are."
    mods, skipped = rr.get("modules") or {}, rr.get("not_run") or {}
    parts = [f"{m} rc {x.get('rc')} ({x.get('ran')} tests, {_f(x.get('secs')):.0f} s)" for m, x in sorted(mods.items())]
    parts += [f"{m} NOT RE-RUN ({why})" for m, why in sorted(skipped.items())]
    green = sorted(m for m, x in mods.items() if x.get("rc") == 0)
    line = head + (f"at {str(rr.get('at') or '?')[:16]} UTC on {rr.get('sha') or '?'}: " if mods else "") + (
        "; ".join(parts) or "nothing ran")
    if rr.get("error"):
        line += f"; the re-run failed ({rr['error']})"
    if green:
        line += (f". GREEN NOW, their section 0 flags dropped: {', '.join(green)}"
                 + (". The others keep their flags." if len(green) < len(mods) + len(skipped) else ""))
    elif mods or skipped:
        line += ". None is green: every flag stays."
    return line + ("" if line.endswith(".") else ".")


def _clock_sweep_line(cs: dict) -> str:
    """Section 6's clock-sweep line (clock_sweep_status): what the last sweep
    saw, in counts; section 0 carries its flags."""
    head = "Clock-shift test sweep (clock_sweep/sweep.py, R-261206-12): "
    if cs.get("error"):
        return head + f"report unreadable ({cs['error']})"
    if not cs.get("present"):
        return head + ("no sweep result on file (daily_review/moat/clock_sweep.json; task \"KL clock-sweep\", "
                       "Sundays 22:00 ET)")
    age = cs.get("age_days")
    when = (f"finished {et_str(cs.get('ended'))} ET ({age:.1f} days before this pack)" if age is not None
            else "no finish time on file")
    shifts = ", ".join(f"+{s:g}d" for s in cs.get("shifts") or [])
    st = cs.get("status") or "?"
    line = (head + f"last run {cs.get('run_id')} {when}, {st}"
            + (f" ({cs['why']})" if st != "complete" and cs.get("why") else "")
            + (f" at {cs['sha']}" if cs.get("sha") else "")
            + f": {cs.get('modules_done')} of {cs.get('modules_total')} modules "
            + (f"at {shifts}; " if shifts else "(no shift recorded); ") +
            f"{cs.get('bombs', 0)} date bomb(s), {cs.get('red_today', 0)} red today, "
            f"{cs.get('unconfirmed', 0)} unconfirmed, {cs.get('incomplete', 0)} incomplete, "
            f"{cs.get('harness_only', 0)} harness-only")
    if cs.get("stale"):
        line += f"; **STALE**: past the {CLOCK_SWEEP_STALE_DAYS}-day bar"
    if cs.get("flags_off"):
        line += ". Its section 0 flags are OFF (IMM_REVIEW_CLOCK_SWEEP=0)."
    elif cs.get("stale") or st != "complete" or cs.get("bombs") or cs.get("red_today"):
        line += ". Section 0 flags it."
    else:
        line += "."
    return line


def _ev_data(ev: dict, a) -> None:
    # 7 data
    dh = ev.get("data") or {}
    a("\n## 7. Data health (sizes of the UTC day's sink files)")
    if dh.get("sinks"):
        a("| Sink | MB | 14d median MB | ratio | days present | status |")
        a("|---|---:|---:|---:|---:|---|")
        for x in dh["sinks"]:
            st_ = x['status'] + (f" ({x['note']})" if x.get("note") else "")
            a(f"| {x['sink']} | {x['mb']} | {x['median_mb']} | {x['ratio']} | {x['days_present_14']} | {st_} |")
        a("An event-only sink (" + ", ".join(sorted(EVENT_SINK_MARKERS)) + ") is checked against the bot log: "
          "a day without its file is 'quiet' when the log has none of its events, MISSING when it has some.")
    if dh.get("undocumented"):
        a(f"Sinks on disk not mentioned in IMM_LOGGING.md: {', '.join(dh['undocumented'])}")


def _ev_changes(ev: dict, a) -> None:
    # 8 changes
    ch = ev.get("changes") or {}
    a("\n## 8. Changes")
    a(f"{ch.get('n_commits')} commits in the day ({ch.get('n_bot')} touch incentive_mm.py):")
    for c in ch.get("commits") or []:
        a(f"- {c['at']} {c['sha']}{' [bot]' if c['bot'] else ''}{' ' + ','.join(c['ids']) if c['ids'] else ''}: {c['subject']}")
    cfg = ch.get("config_files") or {}
    a(f"Reloadable config files tracked: {cfg.get('tracked_files')} (vs {cfg.get('compared_with') or cfg.get('note')}): "
      + ("; ".join(f"{x['file']} {x['change']}" for x in cfg.get("changes") or []) or "no changes"))


def _ev_rules(ev: dict, a) -> None:
    # 8b what the rules did on their own (P4)
    ru = ev.get("rules")
    if ru is None:
        return
    a("\n## 8b. What the rules did on their own (reported, not asked)")
    if ru.get("error"):
        a(f"FAILED: {ru['error']} -- a finding of kind review.")
        return
    a("Rules acting as built (P4, Jack 2026-12-03: the wave pacer \"reports what it did instead of asking\"): "
      "report them; a decision card only where one acted where it should not have.")
    po = ru.get("pace_offs") or {}
    ws = po.get("waves") or []
    a("Wave pace-offs (every wave's main group since P4: a market pacing under its wave's $ -- default $0.75 -- "
      "on 2 reads 10+ min apart, 19+ h into its period, rests nothing until its next period): "
      + (f"{po['n']} market(s) on {len(ws)} wave(s)." if po.get("n") else "none in the day."))
    for w in ws:
        ms = w.get("markets") or []
        more = int(_f(w.get("n"))) - len(ms)
        a(f"- {w['wave']}: {w['n']} off under ${_f(w.get('under')):.2f}: "
          + ", ".join(f"{m.get('ticker')} ${_f(m.get('proj')):.2f} ({_f(m.get('hours_in')):.0f} h in)" for m in ms)
          + (f", and {more} more" if more > 0 else ""))
    ss = ru.get("size_steps") or {}
    ce, mv, fams = ss.get("ceilings") or [], ss.get("moves") or [], ss.get("families") or []
    if not ce and not fams:
        a("Size steps: no family has a ceiling (size_ceilings.json in the bot's status dir), so nothing steps.")
        return
    a("Size steps (imm_size_steps.py: x1.5 toward a family's \"size\" ceiling while the last step's 7-day "
      f"readout is positive; back x1/1.5 and held when it is not): {len(mv)} move(s) in the day.")
    for m in mv:
        a(f"- {m.get('at')} {m.get('key')}: x{_f(m.get('from')):g} -> x{_f(m.get('to')):g} "
          f"({m.get('dir')}: {m.get('why')}) [{m.get('reg')}]")
    now_ = "; ".join(f"{f['key']} x{_f(f.get('mult')) or 1:g}" + (f" HELD since {f['hold']}" if f.get("hold") else "")
                     for f in fams)
    cl = "; ".join(f"{c['key']}" + (f" size x{_f(c.get('size')):g}" if c.get("size") is not None else "")
                   + (f" event {_f(c.get('event')):,.0f}" if c.get("event") is not None else "") for c in ce)
    a(f"Now: {now_ or 'no family stepped'}. Ceilings: {cl or 'none'} (an event ceiling not set here is the "
      "bot's IMM_EVENT_ROOM_CEILING).")


def _ev_ledger(ev: dict, a) -> None:
    # 9 ledger
    lg2 = ev.get("ledger") or {}
    a("\n## 9. Ledger")
    a(f"Open items {lg2.get('open')}; stats {lg2.get('stats')}")
    if lg2.get("shipped_detected"):
        a(f"Marked shipped from commit subjects: {lg2['shipped_detected']}")
    if lg2.get("due"):
        a("DUE for re-measurement, or a promised recheck:")
        for x in lg2["due"]:
            when = (f"shipped {x.get('shipped')}, due {x.get('due')}" if x.get("why") == "shipped"
                    else f"recheck due {x.get('due')}, status {x.get('status')}")
            a(f"- {x.get('id')} {x.get('title')} ({when}): metric {json.dumps(x.get('metric'))[:300]}")
    if lg2.get("awaiting_decision"):
        aw = lg2["awaiting_decision"]
        a(f"Awaiting Jack's decision ({lg2.get('awaiting_n') or len(aw)}; a \"no deadline\" that has a real one: "
          "date it in findings.json \"waiting\"): "
          + "; ".join(f"{x['id']} {x['severity']} {x['title']} (since {x['since']}, "
                      + (f"decide by {x['decide_by']}" + (f": {x['decide_why']}" if x.get("decide_why") else "")
                         if x.get("decide_by") else "no deadline") + ")" for x in aw))
    if lg2.get("open_list"):
        a("Open: " + "; ".join(f"{x['id']} [{x['status']}/{x['severity']}/{x['kind']}] {x['title']} (fp {x['fingerprint']}, seen {x['seen']}d)"
                               for x in lg2["open_list"]))


def _ev_moat(ev: dict, a) -> None:
    # 10 moat
    mo = ev.get("moat") or {}
    a("\n## 10. The moat (what compounds)")
    if mo.get("error"):
        a(f"- ERROR: {mo['error']}")
    else:
        s = mo.get("assets") or {}
        a(f"Assets: {s.get('family_days')} family-days over {s.get('days')} days since {s.get('first_day')} "
          f"({s.get('share_days')} days with pool share); {s.get('predictions')} logged predictions; "
          f"{s.get('findings')} findings; {s.get('playbook_rules')} playbook rules; {s.get('signatures')} log "
          f"signatures; {s.get('config_versions')} config snapshots; {s.get('hourly_days')} days of hourly "
          f"rewards and resting per series (moat/hourly/, since {s.get('hourly_first')}).")
        hr = mo.get("hourly") or {}
        if hr.get("missing") or hr.get("no_log"):
            a(f"Hourly moat: {hr.get('have')} of the last {hr.get('days')} days kept"
              + (f"; {len(hr['missing'])} still to fill ({HOURLY_BACKFILL_PER_RUN} a run, or `python imm_review.py "
                 f"hourly --day {ev.get('day')}`)" if hr.get("missing") else "")
              + (f"; no complete cycle log for {', '.join(hr['no_log'])}" if hr.get("no_log") else "") + ".")
        b = mo.get("priors_book") or {}
        a(f"Book, last 30 days: rewards {usd(b.get('rew_per_1k'), False)} and net {usd(b.get('net_per_1k'))} per $1k "
          f"resting/day; trading tax {_fmt(b.get('tax'), 3)}; mark-out to date {_c(b.get('mt_c'))}.")
        if mo.get("edge"):
            a(f"Edge watch (last {EDGE_RECENT} days vs the {EDGE_BASE} before; {mo.get('edge_steady')} families steady):")
            a("| Family | Verdict | Share now / before | Rewards per $1k now / before | Net per $1k now / before |")
            a("|---|---|---:|---:|---:|")
            for e in mo["edge"]:
                r, bb = e["recent"], e["base"]
                a(f"| {e['family']} | {e['verdict']} | {_fmt(r.get('share'), 4)} / {_fmt(bb.get('share'), 4)} | "
                  f"{_fmt(r.get('rew_per_1k'))} / {_fmt(bb.get('rew_per_1k'))} | "
                  f"{_fmt(r.get('net_per_1k'))} / {_fmt(bb.get('net_per_1k'))} |")
        if mo.get("priors_top"):
            a(f"Family priors (30 days, shrunk to the book), all {len(mo['priors_top'])} families, best net per "
              "$1k resting first:")
            for p in mo["priors_top"]:
                a(f"- {p['family']}: net {_fmt(p.get('net_per_1k'))} / rew {_fmt(p.get('rew_per_1k'))} per $1k, "
                  f"tax {_fmt(p.get('tax'), 2)}, {p['days']}d")
        if mo.get("review_calibration"):
            a(f"The review's own calibration (realised / predicted $/day, by kind): {mo['review_calibration']}")
        bk = mo.get("backup") or {}
        if bk:
            tot = bk.get("totals") or {}
            ad = bk.get("added") or {}
            a(f"**Backup** (BigQuery {bk.get('dataset') or 'imm_review'}, imm_review_backup.py, R-261124-20): "
              f"{bk.get('state')}" + (f" at {bk['at']} ET ({bk.get('age_h')}h ago)" if bk.get("at") else "")
              + (f"; added {sum((ad.get('lines') or {}).values())} log lines, {ad.get('files')} file versions, "
                 f"{ad.get('days_changed')} changed day files" if ad else "")
              + (f"; the copy holds {tot.get('files')} file versions, {tot.get('day_archive')} days, "
                 f"{tot.get('ledger_lines')} ledger and {tot.get('changes_lines')} registry lines" if tot else "")
              + ".")
            for x in (bk.get("errors") or []) + (bk.get("refused") or []):
                a(f"- backup problem: {x}")
            if bk.get("state") in ("FAILED", "stale"):
                a("- A failed or late backup leaves the moat on one unbacked disk: raise it as P1 (kind ops).")


# ---------------------------------------------------------------------------
# 1d. The next 7 days (imm_next7.py; Jack 2026-12-28)
# ---------------------------------------------------------------------------
# What settles in the bot's book with the dollars at risk, the reward programs that end and the
# dated tests and re-checks, for the 7 ET days after the review day. The email prints the block as
# it is (send_imm_review.render_next7); the portfolio digest takes the programs and the dates from it.
NEXT7_READS = 120              # at most this many /markets reads of 50 tickers (the book took 45 on 12/28)


def next7_dates_path() -> str:
    return os.path.join(MOAT_DIR, "market_dates.json")


def _next7_records(tickers: Iterable[str], get=None) -> Tuple[Dict[str, dict], dict]:
    """({ticker: imm_next7.market_record}, how the read went): one /markets read per 50
    tickers, two failed in a row end the reads. A market not read keeps the last run's
    record: Kalshi's Thursday closure, 03:00-05:00 ET, covers the 04:30 collect."""
    import imm_next7
    get = get or _kalshi_get
    want = sorted(set(tickers))
    out: Dict[str, dict] = {}
    info: dict = {"reads": 0}
    fails = 0
    for i in range(0, len(want), 50):
        if fails >= 2 or info["reads"] >= NEXT7_READS:
            break
        chunk = want[i:i + 50]
        info["reads"] += 1
        try:
            js = get("/markets", {"tickers": ",".join(chunk), "limit": len(chunk)}) or {}
        except Exception as e:                 # noqa: BLE001 -- a read, reported in the block
            fails += 1
            info["error"] = f"{type(e).__name__}: {e}"[:200]
            continue
        fails = 0
        mine = set(chunk)
        out.update({m["ticker"]: imm_next7.market_record(m) for m in js.get("markets") or []
                    if m.get("ticker") in mine})
    kept = {}
    if len(out) < len(want):
        old = _load_json(next7_dates_path(), {}) or {}
        kept = {t: old[t] for t in want if t not in out and isinstance(old.get(t), dict)}
    info["kept"] = len(kept)
    if out:
        _write_json(next7_dates_path(), {**kept, **out})
    return {**kept, **out}, info


def _next7_programs(day: date) -> dict:
    """When Kalshi's program list stops, and by the ET day of its last listed program what
    the markets that earned on the review day earned then (MODELLED)."""
    import imm_next7
    e_day = et_bounds(day)[1]
    blob = load_archive(day.isoformat())
    earned = {t: _f(v.get("rew")) for t, v in market_rows(blob) if _f(v.get("rew")) > 0} if blob else {}
    last, listed = 0.0, 0
    periods: Dict[str, list] = {}

    def on_record(t: str, rec: dict) -> None:
        nonlocal last, listed
        ps = [(a, b) for a, b, _usd_ in program_periods(rec)]
        end = max((b for _a, b in ps), default=0.0)
        if end > e_day:
            listed += 1
            last = max(last, end)
        if ps and t in earned:
            periods.setdefault(t, []).extend(ps)
    try:
        at = os.path.getmtime(programs_path())
        stream_programs(programs_path(), on_record)
    except (OSError, ValueError) as e:
        return {"error": f"reward_programs.json unreadable: {type(e).__name__}: {e}"}
    days: Dict[str, dict] = {}
    for t, ps in periods.items():
        p = event_program(e_day, {t: ps})
        if p["end"] <= e_day:
            continue
        d = days.setdefault(imm_next7.et_day(p["end"]), {"markets": 0, "usd": 0.0, "rolling": 0.0,
                                                         "fam": defaultdict(float)})
        d["markets"] += 1
        d["usd"] += earned[t]
        d["rolling"] += earned[t] if p["rolling"] else 0.0
        d["fam"][family_of(series_of(t))[0]] += earned[t]
    return {"at": at, "on": day.isoformat(), "listed": listed, "last_end": imm_next7.et_day(last) if listed else None,
            "earned": round(sum(earned.values()), 2), "earned_markets": len(earned),
            "days": [{"day": k, "markets": d["markets"], "usd": round(d["usd"], 2), "rolling": round(d["rolling"], 2),
                      "families": [[f, round(v, 2)] for f, v in sorted(d["fam"].items(), key=lambda x: -x[1])[:3]]}
                     for k, d in sorted(days.items())]}


def _next7_dates(ev: dict, lo: str, hi: str) -> List[dict]:
    """The dated tests (section 1c), incident rules' next tests (section 0b) and open
    re-checks (the ledger) in the window."""
    import imm_next7
    rows = [{"day": imm_next7.et_day(t["until"]), "kind": "test", "id": t.get("key"), "what": t.get("label")}
            for t in (ev.get("tests") or {}).get("tests") or [] if t.get("until")]
    rows += [{"day": _iso_day(r.get("next_test")), "kind": "rule", "id": r.get("id"),
              "what": r.get("next_test_what") or r.get("title")}
             for r in ((ev.get("northstar") or {}).get("rules") or {}).get("rows") or [] if r.get("next_test")]
    rows += [{"day": _iso_day(it.get("recheck_on")), "kind": "recheck", "id": iid, "what": it.get("title")}
             for iid, it in ledger_state().items() if it.get("recheck_on") and it.get("status") not in TERMINAL]
    return imm_next7.dates_in([{**r, "what": imm_next7.plain(r["what"])} for r in rows], lo, hi)


def sec_next7(day: date, ev: dict, now: Optional[float] = None, get=None) -> dict:
    """1d: {"from", "to", "settle": imm_next7.settlements of the bot's newest position
    snapshot, "programs", "dates"}; a part that fails says so and leaves the others."""
    import imm_next7
    import imm_quoted_windows as qw
    now = time.time() if now is None else now
    lo, hi = imm_next7.window((day + timedelta(days=1)).isoformat())

    def settle() -> dict:
        snap, at = qw.latest_snapshot(STATUS_DIR, now)
        if not snap:
            raise ValueError("no position snapshot in the last 2 days")
        pos = {}
        for t, r in snap.items():
            n, avg = _f(r.get("pos")), _f(r.get("avg_cents"))
            px = qw._fn(r.get("last_cents"))
            px = qw._fn(r.get("mark_cents")) if px is None else px
            if n:
                pos[t] = {"pos": n, "px": None if px is None else px / 100.0,
                          "paid": abs(n) * (avg if n > 0 else 100.0 - avg) / 100.0}
        recs, info = _next7_records(pos, get=get)
        titles = _load_json(os.path.join(CACHE_DIR, "event_titles.json"), {}) or {}
        # the split by correlated group (R-261228-08): the risk daemon's copy of the bot's map, which
        # test_risk_daemon holds to the bot's own, and the caps the bot writes every 5 minutes
        import risk_daemon
        s = imm_next7.settlements(pos, recs, now, lo, lambda e: imm_next7.group_name(family_of(series_of(e))),
                                  lambda e, m: imm_next7.plain(titles.get(e) or m or e), corr=risk_daemon.corr_groups)
        status = _load_json(os.path.join(STATUS_DIR, "corr_groups.json"), None)
        imm_next7.add_caps(s, status if isinstance(status, dict) else {})
        return {**s, "at": at, "kept": info["kept"], "reads": info["reads"], "read_error": info.get("error"),
                **({} if isinstance(status, dict) else {"caps_error": "no corr_groups.json"})}

    out: dict = {"from": lo, "to": hi}
    for key, fn in (("settle", settle), ("programs", lambda: _next7_programs(day)),
                    ("dates", lambda: _next7_dates(ev, lo, hi))):
        try:
            out[key] = fn()
        except Exception as e:                 # noqa: BLE001 -- a part of the block, reported in it
            err = f"{type(e).__name__}: {e}"[:200]
            out.update({"dates": [], "dates_error": err} if key == "dates" else {key: {"error": err}})
    return out


def _ev_next7(ev: dict, a) -> None:
    n7 = ev.get("next7")
    if n7 is None:
        return
    import imm_next7
    a("\n## 1d. The next 7 days: what settles, which programs end, which tests and re-checks come due")
    if n7.get("error"):
        a(f"FAILED: {n7['error']} -- a finding of kind review.")
        return
    a("Jack 2026-12-28, of: \"add a 'next 7 days' block. Cover settlements with dollars at risk, test read dates and "
      "program end dates\": \"Build all\". The email prints this block as it is, so don't repeat it in review.md; "
      "raise a finding only for something here that needs a decision before its day. The bot's own book at the last "
      "trade [M]; the at-risk rule and its limits are in imm_next7.py's module doc.")
    a("```")
    for x in imm_next7.text(n7):
        a(x)
    a("```")
    s = n7.get("settle") or {}
    if s.get("read_error"):
        a(f"Market dates: {s.get('reads')} reads, the last error {s['read_error']}; {s.get('kept')} kept from the "
          "last run.")


# The pack's sections in order. render_evidence_parts runs each on its own,
# so a section that raises leaves a FAILED TO RENDER line under its name and
# the rest of the pack renders (11/27: one missing key in section 9 left
# evidence.md at 0 bytes and collect exited 1, R-261127-05).
EV_SECTIONS = (
    ("0. Flags", _ev_flags),
    ("0b. North star", _ev_northstar),
    ("1. Scorecard", _ev_scorecard),
    ("1b. Every strategy", _ev_books),
    ("1c. Running tests", _ev_tests),
    ("1d. The next 7 days", _ev_next7),
    ("2. Attribution", _ev_attribution),
    ("2b. Concentration", _ev_concentration),
    ("2c. Exit book priced", _ev_exit_value),
    ("2d. Losers with a program ahead", _ev_losers_ahead),
    ("3. Adverse selection", _ev_adverse),
    ("3b. Fills before the decision", _ev_eve_fills),
    ("3c. Kept sides of the breakers", _ev_keep),
    ("3d. Loss cases to investigate", _ev_loss_cases),
    ("4. Counterfactual", _ev_counterfactual),
    ("5. Coverage and uptime", _ev_coverage),
    ("5b. Program capture speed", _ev_capture),
    ("6. System health", _ev_system),
    ("6b. Limits audit", _ev_limits_audit),
    ("6c. Email", _ev_email),
    ("6d. Cheap-side approvals", _ev_cheap),
    ("6e. Risk daemon (warnings)", _ev_risk_daemon),
    ("6f. Payout-floor watch", _ev_payout_floor),
    ("7. Data health", _ev_data),
    ("8. Changes", _ev_changes),
    ("8b. What the rules did", _ev_rules),
    ("9. Ledger", _ev_ledger),
    ("10. The moat", _ev_moat),
    ("11. The review itself", lambda ev, a: render_self(ev.get("self") or {}, a)),
    ("12. Change registry", lambda ev, a: render_registry(ev.get("registry") or {}, a)),
    ("13. Model scorecard", lambda ev, a: render_models(ev.get("models") or {}, a)),
    ("14. Capital allocation", lambda ev, a: render_allocation(ev.get("allocation") or {}, a)),
    ("15. Farming ideas", lambda ev, a: render_ideas(ev.get("ideas") or {}, a)),
)


def _render_error_line(e: BaseException) -> Optional[int]:
    """The innermost line of this file in the exception's traceback."""
    me = os.path.basename(__file__)
    for fr in reversed(traceback.extract_tb(e.__traceback__)):
        if os.path.basename(fr.filename) == me:
            return fr.lineno
    return None


def section_key(name: str) -> str:
    """An EV_SECTIONS name's key: '6e. Risk daemon (shadow)' -> '6e'."""
    return name.split(".", 1)[0].strip().lower()


def render_evidence_sections(ev: dict) -> Tuple[List[str], List[Tuple[str, List[str]]], List[dict]]:
    """(the head's lines, [(section name, its lines)] in pack order, the sections
    that failed to render). The head must render (it names the day); every
    section after it is guarded, and a failure leaves its partial lines and a
    FAILED TO RENDER line."""
    head: List[str] = []
    _ev_head(ev, head.append)
    parts: List[Tuple[str, List[str]]] = []
    failed: List[dict] = []
    for name, fn in EV_SECTIONS:
        L: List[str] = []
        a = L.append
        try:
            fn(ev, a)
        except Exception as e:          # noqa: BLE001 -- any section bug, reported in the pack
            line = _render_error_line(e)
            err = f"{type(e).__name__}: {e}"[:300]
            failed.append({"section": name, "error": err, "line": line})
            a(f"\n**Section {name} FAILED TO RENDER** ({err}; imm_review.py line {line}). Its data is whole in "
              "evidence.json: read it there, and raise the bug as a finding of kind review.")
        parts.append((name, L))
    return head, parts, failed


def render_evidence_parts(ev: dict, sections_out: Optional[list] = None) -> Tuple[str, List[dict]]:
    """The pack, and the sections that failed to render: the head, a summary
    of the failed sections under it, then every section (render_evidence_sections).
    `sections_out`, when given, receives (head lines, parts) -- the same render
    collect writes to DIR/sections/ (R-261209-08)."""
    head, parts, failed = render_evidence_sections(ev)
    L: List[str] = list(head)
    if failed:
        L.append("\n**Sections that failed to render (their data is in evidence.json; each one is a finding "
                 "of kind review):** " + "; ".join(f"{x['section']}: {x['error']} (line {x['line']})"
                                                  for x in failed))
    for _name, lines in parts:
        L.extend(lines)
    L.append("")
    if sections_out is not None:
        sections_out[:] = [head, parts]
    return "\n".join(L), failed


# THE PACK IN SECTIONS (R-261209-08, Jack 2026-12-10: "do 4"). The 12/09 pack ran 327 KB, past
# what one read returns, so every run paged it by hand and one lost a turn to the limit. collect
# writes the whole pack first, as ever (a section fault still cannot blank it, R-261127-05), then
# each section on its own to DIR/sections/<key>.md (head.md for the head) from the same render,
# with DIR/sections/index.md listing them by size; `python imm_review.py evidence --day D [KEY ...]`
# prints the index, or the sections asked for in pack order (a key is the section's number, 6e,
# or words of its name, "risk daemon"), rendered again from evidence.json.
SECTIONS_DIR = "sections"


def section_index_lines(day_text: str, rows: List[Tuple[str, str, int, int]]) -> List[str]:
    """The index: one line a section, key, name, lines and characters."""
    out = [f"# Evidence pack sections: {day_text}", "",
           "Read each with the Read tool (DIR/sections/<key>.md), or `python imm_review.py evidence --day D KEY ...`.",
           "", "| key | section | lines | chars |", "|---|---|---|---|"]
    out += [f"| {k} | {n} | {nl:,} | {nc:,} |" for k, n, nl, nc in rows]
    return out + [""]


def write_evidence_sections(d: str, head: List[str], parts: List[Tuple[str, List[str]]],
                            day_text: str) -> List[Tuple[str, str, int, int]]:
    """DIR/sections/: head.md, <key>.md a section, index.md. Files of an older
    run that this render does not write are removed (the folder is the pack's
    own output). Returns the index rows."""
    sd = os.path.join(d, SECTIONS_DIR)
    os.makedirs(sd, exist_ok=True)
    rows: List[Tuple[str, str, int, int]] = []
    keep = {"index.md"}
    for key, name, lines in [("head", "Head", head)] + [(section_key(n), n, ls) for n, ls in parts]:
        text = "\n".join(lines).strip("\n") + "\n"
        _write_text(os.path.join(sd, f"{key}.md"), text)
        keep.add(f"{key}.md")
        rows.append((key, name, text.count("\n"), len(text)))
    for f in os.listdir(sd):
        if f.endswith(".md") and f not in keep:
            try:
                os.remove(os.path.join(sd, f))
            except OSError:
                pass
    _write_text(os.path.join(sd, "index.md"), "\n".join(section_index_lines(day_text, rows)))
    return rows


def pick_sections(keys: List[str]) -> Tuple[List[str], List[str]]:
    """(the EV_SECTIONS names the keys ask for, in pack order, 'head' first when
    asked; the keys that match nothing). A key matches a section's number
    exactly or, failing that, any section whose name contains it (any case)."""
    names = [n for n, _fn in EV_SECTIONS]
    want, unknown = set(), []
    for k in keys:
        kl = k.strip().lower()
        if not kl:
            continue
        if kl == "head":
            want.add("head")
            continue
        hit = [n for n in names if section_key(n) == kl] or [n for n in names if kl in n.lower()]
        if hit:
            want.update(hit)
        else:
            unknown.append(k)
    return (["head"] if "head" in want else []) + [n for n in names if n in want], unknown


def evidence_text(ev: dict, keys: List[str]) -> Tuple[str, List[str]]:
    """The sections asked for, in pack order (render_evidence_sections), or the
    index when none is asked; and the keys that match nothing."""
    head, parts, _failed = render_evidence_sections(ev)
    day_text = str(ev.get("day") or "")
    if not keys:
        rows = [("head", "Head", len(head), len("\n".join(head)))]
        rows += [(section_key(n), n, len(ls), len("\n".join(ls))) for n, ls in parts]
        return "\n".join(section_index_lines(day_text, rows)), []
    names, unknown = pick_sections(keys)
    out: List[str] = []
    if "head" in names:
        out += head
    for n, ls in parts:
        if n in names:
            out += ls
    return "\n".join(out).strip("\n") + "\n", unknown


def render_evidence(ev: dict) -> str:
    return render_evidence_parts(ev)[0]


IDEA_KEEP = ("block", "series", "title", "fam", "source", "why_not_quoted", "call", "call_why", "prize",
             "windows_left", "hours_left", "per_market_day", "window_accrual", "trading", "net", "net_total",
             "contracts_day", "fills_day", "markout", "events", "settled_events", "thin", "jumps", "p", "q",
             "confident", "zero_code", "period_end", "tape_at", "own", "veto", "pool", "x3", "x3_bar", "n", "bar",
             "stop", "stopped",
             # R-261202-05 / R-261201-12 (2026-12-08)
             "family", "tax", "net_kept", "net_kept_total", "kept_basis", "rewards_why", "not_enrolled_call",
             "news_in_window", "moved_by_ratio",
             # THE NIGHTS FIXES (2026-12-09): a night block priced at the family's size
             "size",
             # R-261223-01: a night block's markets that reach the payout floor
             "clear_floor", "clear_of", "period_days", "under_floor",
             "pickoffs_3d", "m5_7d", "m5_7d_cts", "pickoff_hours", "pickoffs_all_day")


def sec_ideas(day: date) -> dict:
    """15. Farming ideas from the data (named for the farm since 2026-12-10): imm_ideas.run -- the paying pools the
    bot skips, each ET block floor-checked on its hours left before the
    program ends, scored on the public tape kept in moat/ideas/tape/ against
    Jack's permissive bar, BH across every block tested, vetoed by our own
    losing record, a live feed, or pick-offs in our own book (R-261129-06:
    the toxic-halts sink's 3 ET days, our fills' 7-day 5-minute mark-out,
    both in every row's record column). It writes DIR/ideas.json; this keeps what
    the skill reads, plus the open ideas in the ledger (never offer one
    twice)."""
    import imm_ideas
    # the quoted-windows scan reads the hourly moat: the review day's file and a
    # few missing days (the moat section did the same when it ran: a no-op then)
    hourly = ensure_hourly(day)
    # the review's own dirs and grouping, so a configured run (the tests) stays inside them
    res = imm_ideas.run(day, status_dir=STATUS_DIR, cache_dir=CACHE_DIR, review_dir=REVIEW_DIR,
                        family_fn=family_of, tax_fn=family_tax_fn())
    slim = lambda xs: [{k: sc.get(k) for k in IDEA_KEEP} for sc in xs or []]
    open_ideas = []
    try:
        for iid, it in sorted(ledger_state().items()):
            if it.get("kind") == "idea" and it.get("status") not in TERMINAL:
                open_ideas.append({"id": iid, "status": it.get("status"), "title": it.get("title"),
                                   "first_seen": it.get("first_seen")})
    except Exception:  # noqa: BLE001 -- the ledger section reports a bad ledger itself
        pass
    out = {"ideas": slim(res.get("ideas")), "vetoed": slim(res.get("vetoed")), "enroll": slim(res.get("enroll")),
           "near": slim(res.get("near")), "untested": res.get("untested") or [], "reads": res.get("reads") or {},
           "stops": res.get("stops") or {}, "pickoffs": res.get("pickoffs") or {},
           "series_scored": res.get("series_scored"), "blocks_tested": res.get("blocks_tested"),
           "quiet_moved": res.get("quiet_moved"), "tax_cut": res.get("tax_cut"),
           "with_p": res.get("with_p"), "inputs": res.get("inputs") or {}, "bar": res.get("bar") or {},
           "lines": imm_ideas.summary_lines(res), "open_ideas": open_ideas,
           "quoted": res.get("quoted") or {}, "hourly": hourly,
           "night_members": res.get("night_members") or {}}
    try:
        out["program_life"] = attach_idea_life(out)
    except Exception as ex:                      # a report column, never a crash
        out["program_life"] = {"error": f"{type(ex).__name__}: {ex}"}
    return out


def attach_idea_life(idx: dict, now_ts: Optional[float] = None) -> dict:
    """Section 15's rows with their series' program life (12/05; see
    attach_program_life): "life", a cell -- when what pays the series now ends
    (ET and UTC) and its last 90 days of programs, MODELLED, led by SHORT-LIVED
    when imm_program_life.reasons finds one -- and Kalshi's series title from the
    not-enrolled scan where the row has none. A block's windows already stop at
    the program's end; this says whether the series comes back. Returns the meta."""
    import imm_program_life as pl
    now_ts = time.time() if now_ts is None else now_ts
    lists = [idx.get(k) or [] for k in ("ideas", "vetoed", "enroll", "near")]
    want = [s for s in dict.fromkeys(sc.get("series") for lst in lists for sc in lst) if s]
    if not want:
        return {"as_of": now_ts, "series": 0}
    lives, meta = program_lives(want, now_ts)
    scan = scan_programs()
    for lst in lists:
        for sc in lst:
            sn = scan.get(sc.get("series")) or {}
            if not sc.get("title") and sn.get("title"):
                sc["title"] = sn["title"]
            if lives:
                life = pl.with_scan(lives.get(sc.get("series")), sc.get("pool") or sn.get("pool"),
                                    sc.get("period_end") or sn.get("end"), now_ts)
                sc["life_flags"] = pl.reasons(life, now_ts)
                sc["life"] = ("SHORT-LIVED: " if sc["life_flags"] else "") + pl.short(life, now_ts)
    meta["series"] = len(want)
    return meta


def render_ideas(idx: dict, a) -> None:
    a("\n## 15. Farming ideas (imm_ideas.py; the skill's step 5b)")
    if idx.get("error"):
        a(f"FAILED: {idx['error']}")
        return
    if not idx:
        a("(not collected: IMM_REVIEW_IDEAS=0)")
        return
    b = idx.get("bar") or {}
    a("Jack 11/27: \"bring trading ideas like the 'mlb overnight' one based on looking at the data\". The pools "
      f"the bot skips, each ET block ({', '.join(b.get('blocks') or [])}) scored on the public tape. Rewards "
      f"MODELLED and floor-checked (the average bar market must reach ${_f(b.get('bar_usd')):.2f} in the block's "
      f"hours left before the program ends: an upper bound, the bot's floor check decides per market); trading "
      f"MODELLED from the tape's makers at the worst of +24h / end / settled less {_f(b.get('bot_worse_c')):g}c, "
      f"at {_f(b.get('fill_share')):g}x the modelled share; quiet = 15c+ jumps <= {_f(b.get('quiet_abs')):g} per "
      + (f"1k market-hours AND no more than the rest of the day's, or <= {_f(b.get('quiet_rel')):g}x the rest's "
         f"(R-261201-12; 'x' is the window's rate over the rest's, {_f(b.get('news_ratio'), 2):g}x+ = the news "
         "lands in it)"
         if b.get("quiet_rule") == "and" else
         f"1k market-hours or <= {_f(b.get('quiet_rel')):g}x the rest of the day"
         + (" (the old OR: IMM_IDEAS_JUMP_RATIO=0)" if b.get("quiet_rule") == "or" else ""))
      + f"; >= {int(_f(b.get('min_contracts')))} window contracts; q = BH across every block tested. "
      + ("A DAY block ranks, and passes the rewards check, on 'kept': the worse of rewards x (1 - its family's "
         "measured 30-day trading tax, MEASURED) and the tape's net (R-261202-05); a night block keeps the tape's "
         "net." if b.get("tax_net") else "Blocks rank on the tape's net (no family tax netting)."))
    for ln in idx.get("lines") or []:
        a(ln)
    st = idx.get("stops") or {}
    if st.get("stopped") or st.get("errors") or st.get("commits"):     # the lookups ran (something was scored)
        a(f"Stops (R-261127-06): {st.get('stopped')} of the series scored are blocked in the bot or carry a dated "
          f"stop of Jack's (from {st.get('patterns')} default block patterns, {st.get('commits')} commit subjects"
          + (f" and the bot's {st.get('hand_cuts')} hand-cut names (_CUT_* lists, inline blocklist entries, with "
             "Jack's quote in the comment above)" if st.get("hand_cuts") is not None else "")
          + (f"; lookups failed: {'; '.join(st.get('errors') or [])}" if st.get("errors") else "")
          + "). A stopped block is a re-open question: name the stop and its date in the ask.")

    pm = idx.get("program_life") or {}
    if pm.get("series"):
        a("Program (12/05): when what pays each series now ends (ET and UTC), its programs over the last 90 days "
          "and its listed pool over the next 90 (what pays now, then its average), from reward_programs.json plus "
          "the hourly scans, MODELLED; SHORT-LIVED = nothing pays it now, what pays ends within 48h and nothing says "
          "it re-lists, or today's pool is a short boost (the next 90 days under half of it). Windows left already "
          "stop at the program's end; "
          "this says whether the series comes back" + (f". UNKNOWN this run: {pm['error']}" if pm.get("error")
                                                         else "") + ".")
    import imm_ideas

    def tbl(title, xs, last):
        if not xs:
            return
        a(f"\n{title}:")
        a(f"| series | title | block ET | kept/window | net/window (tape) | windows left | rewards | trading | "
          f"family (tax) | worst c/ct | settled c/ct | events | jumps in/rest (x) | q | scan call | stopped | "
          f"program (MODELLED) | {last} |")
        a("|---|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---|---:|---|---|---|---|")
        for sc in xs:
            mk = sc.get("markout") or {}
            j = sc.get("jumps") or {}
            own = sc.get("own") or {}
            tail = sc.get("veto") or "" if last == "veto" else (
                f"{own.get('days')}d, net {_f(own.get('net')):+.2f}" if own else "never quoted")
            po = imm_ideas.pickoff_text(sc)       # R-261129-06: its 3-day pick-offs and 7-day 5-minute mark-out
            if po:
                tail = f"{tail}; {po}" if tail else po
            if last != "veto" and sc.get("veto"):
                tail = f"{tail}; VETOED: {sc['veto']}"
            miss = imm_ideas.miss_text(sc).lstrip("; ")
            if miss and last != "veto":
                tail = f"{tail}; {miss}"
            flo = imm_ideas.floor_text(sc)        # R-261223-01: how many of a night block's markets get paid
            if flo:
                tail = ("UNDER THE FLOOR: " if sc.get("under_floor") else "") + flo + (f"; {tail}" if tail else "")
            ratio = j.get("ratio")
            jx = f"{j.get('in')}/{j.get('rest')}" + (f" ({ratio:g}x)" if ratio is not None else "")
            kept = sc.get("net_kept")
            kept_txt = "" if kept is None else f"{_f(kept):+.2f}" + (" (tax)" if sc.get("kept_basis") == "tax" else "")
            tx = sc.get("tax")
            night = sc.get("block") == imm_ideas.NIGHT_BLOCK
            fam = _cell(sc.get("family") or sc.get("fam") or "", 30) + (
                " (tax n/a: a night keeps the tape's net)" if night else ("" if tx is None else f" ({tx})"))
            sz = sc.get("size") or {}
            blk = f"{sc.get('block')}" + (f" {imm_ideas.size_text(sz)}" if sz.get("mult") else "")
            a(f"| {sc.get('series')} | {_cell(sc.get('title') or '', 50)} | {blk} | {kept_txt} | "
              f"{_f(sc.get('net')):+.2f} | {sc.get('windows_left')} | "
              f"{_f(sc.get('prize')):.2f} | {_f(sc.get('trading')):+.2f} | {fam} | "
              f"{mk.get('worst')} | {mk.get('settled')} | "
              f"{sc.get('events')}{' THIN' if sc.get('thin') else ''} | {jx} | "
              f"{sc.get('q')} | {_cell(sc.get('not_enrolled_call') or '', 90)} | {_cell(sc.get('stop') or '', 160)} | "
              f"{_cell(sc.get('life') or 'unknown', 140)} | {_cell(tail, 220)} |")

    if b.get("night_size"):
        sm = b.get("size_model") or {}
        a(f"Night blocks are priced at the family's size, x{_f(b.get('night_size')):g} (THE NIGHTS FIXES, 12/09): "
          f"the pool's x3 rewards x (size/3)^{sm.get('rewards')} and our fills x (size/3)^{sm.get('fills')}, "
          "MODELLED (the 12/06 size study); the floor check takes the same rewards. A night pass stays a night idea "
          "whatever the all-day call (the scan call column says ADD where it would also enrol all day)"
          + ("" if b.get("night_keep", True) else " -- OFF this run (IMM_IDEAS_NIGHT_KEEP=0)") + ".")
    nec = b.get("night_event_cap")
    if nec:
        a(f"...and under the family's event cap (12/21): an event's markets share {_f(nec.get('family')):,.0f} "
          f"contracts (a member's own cap where the run config names one), over {_f(nec.get('side')):g} a side at "
          f"x1, so an event with many QUOTED markets (its listed markets x the share the prize counts over the "
          f"bar) is priced at the size that leaves it -- rewards x (capped / family "
          f"size)^{_f(nec.get('elasticity')):g}, MODELLED. {int(_f(nec.get('capped')))} series cut this run"
          + (f"; market counts unreadable ({nec.get('error')}): nothing cut" if nec.get("error") else "")
          + ". The block column says which.")
    nrl = b.get("night_realisation")
    if nrl:
        nrt = imm_ideas.realisation_text(nrl)
        a("...and at what joined series went on to earn (THE NIGHT REALISATION, 12/21): " + nrt[0].lower() + nrt[1:]
          + (f" ({int(_f(nrl.get('nights')))} series-nights, the joins since {(nrl.get('window') or ['?'])[0]})"
             if nrl.get("n") else "")
          + (". The rewards column is after the factor, "
             + ("and so is the floor check (R-261223-01; IMM_IDEAS_NIGHT_FLOOR_AFTER_FACTOR=0 puts it before)"
                if (b.get("night_floor") or {}).get("after_factor") else "the floor check before it")
             + ". One factor is blunt: when it "
             "was built it ran lower on recent joins and on large prizes, so read a night prize as still likelier "
             "over than under. Day blocks are not scaled: nothing joined on a day block to measure"
             if nrl.get("factor") else "") + ".")
    tbl("Passing, not vetoed", idx.get("ideas"), "our own record")
    tbl("Vetoed (they pass the bar, but)", idx.get("vetoed"), "veto")
    tbl("The scan says ADD all day: enrolment (step 5), not a window", idx.get("enroll"), "our own record")
    tbl("Near misses (one of the four checks)", idx.get("near"), "our own record")
    render_night_members(idx.get("night_members") or {}, a)
    if idx.get("untested"):
        a("Not on the tape yet (the read budget ran out): " + ", ".join(
            f"{u.get('series')} ({u.get('best_block')}, ${_f(u.get('total')):.0f} over the period)"
            for u in idx["untested"]))
    if idx.get("open_ideas"):            # all of them: ideas have no cap since 2026-11-30
        a("Open ideas in the ledger (never offer one twice): " + "; ".join(
            f"{x['id']} {x['status']}: {x['title']}" for x in idx["open_ideas"]))
    render_quoted(idx.get("quoted") or {}, a)


def render_night_members(nm: dict, a) -> None:
    """The nights members' size check (imm_ideas.member_sizes; THE NIGHTS FIXES, 12/09)."""
    if not nm:
        return
    import imm_ideas
    a("\nNights members' size (THE NIGHTS FIXES, 12/09; the skill's step 5b): every member on its own nights")
    if nm.get("error"):
        a(f"FAILED: {nm['error']}")
        return
    for ln in imm_ideas.member_lines(nm)[:1]:
        a(ln)
    if not nm.get("rows"):
        return
    cap_note = nm.get("cap_note") or ""
    cap_note = cap_note[:1].upper() + cap_note[1:]
    a(f"Rewards MODELLED by hour, fills MEASURED and marked to date; each night re-priced to today's x{_f(nm.get('size')):g} "
      f"(MODELLED). The step x{_f(nm.get('size')):g} -> x{_f(nm.get('step')):g} adds rewards x {nm.get('rewards_x')} - 1 "
      f"and trading x {nm.get('fills_x')} - 1. THIN under {nm.get('min_nights')} nights; LOSING = its own nights net "
      f"below zero; SIZE UP = the step adds ${_f(nm.get('min_gain')):.2f}+ a night; else HOLD. The family's step is "
      f"one knob (IMM_ASTEST_MLB_SIZE_MULT): offered when it adds ${_f(nm.get('family_min_gain')):.2f}+ a night at "
      f"p <= 0.10. Only a member a program pays now (or within a day) is priced: NO PROGRAM = never quoted, "
      f"so a step adds nothing there (reward_programs.json). {cap_note}.")
    a("| series | call | program | nights (at today's size) | first | last | rewards/night | trading/night | "
      "net/night | tax | the step/night | fills | unmarked |")
    a("|---|---|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for r in nm["rows"]:
        a(f"| {r['series']} | {r['call']} | {_cell(r.get('program') or 'unknown', 40)} | "
          f"{r['nights']} ({r['nights_at_size']}) | {r.get('first') or ''} | "
          f"{r.get('last') or ''} | {_na(r.get('rew_night'))} | {_na(r.get('trading_night'))} | "
          f"{_na(r.get('net_night'))} | {_na(r.get('tax'))} | {_na(r.get('gain_night'))} | {r.get('fills')} | "
          f"{r.get('unmarked')} |")


def _na(v) -> str:
    return "n/a" if v is None else str(v)


def _qw_hours(r: dict, block: str) -> str:
    """The cell's own hours, net by ET hour (whole dollars), to pick the window."""
    h0, h1 = (int(x) for x in block.split("-"))
    hs = {x["h"]: x["net"] for x in r.get("hours") or []}
    return " ".join(f"{h:02d}:{_f(hs.get(h)):+.0f}" for h in range(h0, h1) if h in hs)


def render_quoted(qw: dict, a) -> None:
    """Section 15's second half: the quoted windows (imm_quoted_windows.py)."""
    a("\n### Quoted windows (imm_quoted_windows.py: the groups the bot already quotes, block by block)")
    if qw.get("error"):
        a(f"FAILED: {qw['error']}")
        return
    if qw.get("off"):
        a("(off: IMM_IDEAS_QUOTED=0)")
        return
    if not qw:
        a("(not run)")
        return
    b = qw.get("bar") or {}
    a(f"Per (family, group) and ET block over the last {b.get('window_days')} ET days: rewards MODELLED (the hourly "
      "moat, the cycle-log accrual), trading MEASURED at the last trade (every fill of ours in the block marked to "
      "date: the settlement, else the bot's own mark while held, else the market's value now). Only the hours with "
      "a paying pool count: at a $0 pool the bot is closing inventory (unwinds, or what rests after a program "
      "ended), so that resting and those fills are left out of the tests and listed apart, and a group is quoted "
      "now only when it rested on a paying pool in the last 2 days. Two sign-flip tests "
      "on the daily figures, one BH across both for every cell tested: q, the daily net against zero; q_rel, the "
      "block's net per $1k-day resting against the group's other hours. mde = the smallest daily effect the first "
      f"can see (80% power). No call before {b.get('min_days')} days, or {b.get('min_events')} events when the "
      f"trading decides it, or under ${_f(b.get('min_prize_day')):g} a day. STAND DOWN: the block loses and clears "
      f"either test at q <= {b.get('q_max')}. LEAN IN: it beats the group's other hours at q_rel <= {b.get('q_max')}, "
      f"net per $1k-day >= {b.get('lean_ratio')}x theirs, fills per $ resting <= {b.get('quiet_ratio')}x theirs, 4h "
      f"mark-out within {b.get('lean_markout_c')}c. LOSERS: down ${_f(b.get('loser_usd')):.0f}+ and "
      f"${_f(b.get('loser_day')):g}+ a day but within the noise: questions, not calls. Pick-off = the 4h mark-out, "
      "carry = after it.")
    import imm_quoted_windows
    for ln in (imm_quoted_windows.summary_lines(qw) if qw.get("window") else []):
        a(ln)
    inp = qw.get("inputs") or {}
    if inp:
        src = inp.get("by_source") or {}
        a(f"Inputs: {inp.get('fills')} fills, {inp.get('contracts')} contracts valued {_fmt(inp.get('valued_share'), 3)} "
          f"({', '.join(f'{k} {v:,.0f}' for k, v in src.items())}); the bot's position snapshot at "
          f"{inp.get('held_snapshot_at')}; market values a median {inp.get('market_value_age_h_p50')}h old; "
          f"{inp.get('groups')} groups.")

    def tbl(title, xs, tail):
        if not xs:
            return
        a(f"\n{title}:")
        a("| group (family) | block ET | days | net | /day | mde | rewards | trading | c/ct to date | 4h c/ct | "
          "pick-off / carry | weekday / weekend | events | x size | q / q_rel | " + tail + " |")
        a("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---:|---:|---:|---|")
        for r in xs:
            wk = r.get("weekday") or {}
            last = (r.get("prize_basis") or "") if tail == "worth" else (r.get("why_not") or "")
            if tail == "worth" and r.get("prize_day") is not None:
                last = f"{_f(r['prize_day']):+.2f}/day. " + last
            a(f"| {r.get('group')} ({r.get('family')}) | {r.get('block')} | {r.get('days')} | {_f(r.get('net')):+.2f} | "
              f"{_f(r.get('net_day')):+.2f} | {r.get('mde_day')} | {_f(r.get('rew')):.2f} | {_f(r.get('trading')):+.2f} | "
              f"{_na(r.get('mt_c'))} | {_na(r.get('m4_c'))} | {_f(r.get('pick')):+.2f} / {_f(r.get('carry')):+.2f} | "
              f"{_f(wk.get('net')):+.2f} ({wk.get('days')}d) / {_f(wk.get('weekend_net')):+.2f} ({wk.get('weekend_days')}d) | "
              f"{r.get('events')}{' ONE EVENT' if r.get('one_event') else ''} | {_na(r.get('hour_mult'))} | "
              f"{_na(r.get('q'))} / {_na(r.get('q_rel'))} | "
              f"{last} |")
        for r in xs:
            hrs = _qw_hours(r, r.get("block") or "0-24")
            if hrs:
                a(f"- {r.get('group')} {r.get('block')}: net by hour {hrs}; series {', '.join(r.get('series') or [])}"
                  + (f" (+{r['n_series'] - len(r['series'])} more)" if _f(r.get("n_series")) > len(r.get("series") or []) else "")
                  + (f"; left out at a $0 pool: {r.get('unpaid_fills')} fills, trading {_f(r.get('unpaid_trading')):+.2f}"
                     if r.get("unpaid_fills") else ""))

    tbl("STAND DOWN: the block's fills lose more than it earns", qw.get("stand_down"), "worth")
    tbl("LEAN IN: a quiet block that earns well per $ resting", qw.get("lean_in"), "worth")
    tbl("LOSERS within the noise: questions for the review, not calls", qw.get("losers"), "why not")
    tbl("Near (q <= 0.30, or a check stops it)", qw.get("near"), "why not")
    if not (qw.get("stand_down") or qw.get("lean_in") or qw.get("losers") or qw.get("near")):
        tbl("Largest tested cells", (qw.get("top") or [])[:6], "why not")
    tie = qw.get("tie_out") or {}
    if tie.get("days") and not tie.get("ok"):
        w = tie.get("worst") or {}
        a(f"TIE-OUT MISMATCH vs the day archive (a data finding): worst {w.get('day')}: rewards {w.get('rew')} vs "
          f"{w.get('rew_archive')}, 4h mark-outs {w.get('m4')} vs {w.get('m4_archive')}, fills {w.get('fills')} vs "
          f"{w.get('fills_archive')}.")


def sec_models(day: date) -> dict:
    import imm_fair_scorecard  # here, not at the top: it imports this module
    return imm_fair_scorecard.sec_models(day)


def sec_allocation(day: date) -> dict:
    import imm_allocation  # here, not at the top: it imports this module
    return imm_allocation.sec_allocation(day)


def _q_str(q: Optional[dict]) -> str:
    """A bootstrap's p50 [p10, p90] in $/day."""
    if not q:
        return "n/a"
    return f"{usd(q.get('p50'))} [{usd(q.get('p10'))}, {usd(q.get('p90'))}]"


def render_allocation(al: dict, a) -> None:
    a("\n## 14. Capital allocation (where the next dollar of size goes)")
    if not al:
        a("- not collected (IMM_REVIEW_ALLOCATION=0 turns it off)")
        return
    if al.get("error"):
        a(f"- ERROR: {al['error']}")
        return
    w, b, tr = al.get("window") or {}, al.get("book") or {}, al.get("track") or {}
    ru, stp = al.get("rules") or {}, al.get("steps") or {}
    a(f"FAMILY ECONOMICS: the {w.get('days')} ET days {w.get('from')} to {w.get('to')} (moat/family_daily.csv); "
      "rewards MODELLED (the dashboard's estimate), trading MEASURED at the last trade. Book: "
      f"{usd(b.get('rest'), False)} resting a day, net {usd(b.get('net'))} a day, "
      f"{_fmt(b.get('net_per_1k'))} net per $1k resting a day. An average overstates what the next dollar "
      "earns, so:")
    a(f"THE MARGIN, MEASURED: the change registry's readouts in which a scope's resting $ moved "
      f"{ru.get('move_min')}x or more with the programs' supply within {ru.get('supply_band')}; the "
      "proportional prediction from the 7 days before against the 7 days after (before/after, not causal).")
    for name, label in (("adds", "Adds"), ("cuts", "Cuts")):
        d = tr.get(name) or {}
        if not d.get("n"):
            a(f"- {label}: no readout yet")
            continue
        a(f"- {label}: {d['n']} readouts, resting {usd(d.get('d_rest'))} a day. In dollars, rewards predicted "
          f"{usd(d.get('pred_rew'))}, measured {usd(d.get('meas_rew'))} a day; trading predicted "
          f"{usd(d.get('pred_pnl'))}, measured {usd(d.get('meas_pnl'))}. Marginal net per $1k "
          f"{_fmt(d.get('marginal_per_1k'))} (their average before: {_fmt(d.get('average_per_1k'))}). "
          + (f"Each readout one vote, the book's ratio: rewards x{_fmt(d.get('pool_rew'))}, trading "
             f"x{_fmt(d.get('pool_pnl'))}. By family, its readouts' own ratio, then the calibration used "
             "(the own ratio shrunk toward the other families' by 5 readouts):"
             if d.get("calibrated") else "Too few to calibrate: the proportional model stands in."))
        if d.get("calibrated"):
            for f in (d.get("by_family") or [])[:6]:
                a(f"  - {f['family']}: {f['n']} readouts ({usd(f.get('d_rest'))} resting), rewards "
                  f"{usd(f.get('pred_rew'))} predicted vs {usd(f.get('meas_rew'))} measured; own x"
                  f"{_fmt(f.get('own_rew'))} rewards / x{_fmt(f.get('own_pnl'))} trading -> used x"
                  f"{_fmt(f.get('c_rew'))} / x{_fmt(f.get('c_pnl'))}")
        for m in (d.get("moves") or [])[:3]:
            a(f"  - {m.get('split')} x{_fmt(m.get('k'))} ({_fmt(m.get('rest_b'), 0)} -> {_fmt(m.get('rest_a'), 0)} "
              f"resting): rewards {_fmt(m.get('rew_b'), 0)} -> {_fmt(m.get('rew_a'), 0)}, trading "
              f"{_fmt(m.get('pnl_b'), 0)} -> {_fmt(m.get('pnl_a'), 0)} a day; "
              + "; ".join(s for s in (m.get("subjects") or []) if s))
    a(f"THE MODEL (MODELLED): a step on one family, cut x{_fmt(stp.get('cut'))} or add x{_fmt(stp.get('add'))}: "
      "rewards by the bot's share model (rew x k / (k s + 1 - s), s our pool share), trading in proportion, each "
      "times the family's own calibration for that direction; days and readouts resampled together. Net $/day "
      "change, p50 [p10, p90]:")
    rows = al.get("families") or []
    if rows:
        nl = ru.get("live_days") or 3
        a(f"| Family | Resting share | Resting $/day, last {nl} days | Fills, last {nl} days | "
          "Net per $1k (p10 to p90) | t | Pool share | Trading c/ct | "
          "Cut: net $/day | Add: net $/day | Add calibration (rewards / trading) | Changed in 7 days |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for r in rows:
            nq = r.get("net_per_1k_q") or {}
            ca = ((r.get("cal") or {}).get("add")) or (None, None)
            rec = "; ".join(f"{c['day'][5:]} {c['key']}" for c in (r.get("recent") or [])[:2])
            a(f"| {r['family']} | {_fmt((r.get('rest_share') or 0) * 100, 1)}% | "
              f"{usd0(r.get('rest3'), False) if r.get('rest3') is not None else 'n/a'} | "
              f"{_fmt(r.get('fills3'), 0)} | {_fmt(r.get('net_per_1k'))} "
              f"({_fmt(nq.get('p10'))} to {_fmt(nq.get('p90'))}) | {_fmt(r.get('t'))} | {_fmt(r.get('share'), 3)} | "
              f"{_fmt(r.get('trade_c'))} | {_q_str(r.get('cut'))} | {_q_str(r.get('add'))} | "
              f"x{_fmt(ca[0])} / x{_fmt(ca[1])} | {rec} |")
    props = al.get("proposals") or []
    a(f"PROPOSALS (p10 gain above zero, p50 at least {usd(ru.get('min_gain'))}/day, {ru.get('min_days')}+ days of "
      f"data, no registered change in the last {ru.get('recent_days')} days"
      + (", or an add whose family's changes each have an expected move on file under its p10" if ru.get("holdout")
         else "")
      + (f"; and a live book: the window's last {ru.get('live_days')} days rest at least "
         f"{_fmt(_f(ru.get('live_rest_frac')) * 100, 0)}% of its average and took a fill" if ru.get("live_guard")
         else "") + "):")
    if not props:
        a("- none clears the bar today")
    for p in props:
        a(f"- {p['kind'].upper()} {p['family']} x{_fmt(p['k'])} ({usd(p.get('capital'))} resting a day): "
          f"net {usd(p['p50'])}/day [{usd(p['p10'])}, {usd(p['p90'])}], P(gain) {_fmt(p.get('p_gain'), 2)}; "
          f"net per $1k now {_fmt(p.get('net_per_1k'))}, t {_fmt(p.get('t'))}."
          + (" Beside the family's changes in the last 7 days, each expected to move it less than this add's p10: "
             + "; ".join(f"{c.get('key')} ({c.get('day')}, {usd(c.get('expect_usd_day'), False)}/day expected)"
                         for c in p["beside"]) if p.get("beside") else ""))
    hos = al.get("holdouts") or []
    if hos:
        a(f"ADD HOLDOUTS (R-261205-10: an add that clears the bar on a family a registered change touched in the "
          f"last {ru.get('recent_days')} days, with no expected move on file under its p10 for each). Half the "
          "family's series take the step and half stay as they are; both halves carry the changes, so the "
          "difference in net per $1k resting between them is the step's alone (MODELLED below; the holdout "
          "measures it):")
        for h in hos:
            fam = h["family"]
            a(f"- HOLDOUT {fam} x{_fmt(h['k'])} on half its series for {h.get('read_days')} days: a series steps "
              f"when sha256(\"{h.get('salt')}:{fam}:<series>\")'s first byte is odd (imm_allocation.holdout_arm; "
              f"the bot's size split test hashes the same way with IMM_SIZE_TEST_SALT=\"{h.get('salt')}:{fam}\", "
              "but it is book-wide today, so running this needs a family filter). Metric: net per $1k resting a "
              "day, the step half minus the hold half. The whole step models net "
              f"{usd(h['p50'])}/day [{usd(h['p10'])}, {usd(h['p90'])}], P(gain) {_fmt(h.get('p_gain'), 2)}; the step "
              f"half rests about {usd(h.get('arm_capital'))} more a day. Both halves carry "
              f"{len(h.get('carries') or [])} change(s) ({', '.join((h.get('carries') or [])[:6])}"
              + (" ..." if len(h.get("carries") or []) > 6 else "")
              + f"); {len(h.get('unknown') or [])} with no expected move on file under the p10.")
    ex = al.get("experiment")
    if ex:
        a(f"ADD EXPERIMENT (no add clears the bar; the best-measured family): {ex['family']} x{_fmt(ex['k'])} "
          f"({usd(ex.get('capital'))} resting a day). Net per $1k {_fmt(ex.get('net_per_1k'))} (p10 "
          f"{_fmt(ex.get('net_per_1k_p10'))}), t {_fmt(ex.get('t'))}. Modelled: {usd(ex.get('proportional'))}/day "
          f"if the next dollar earned the average, {usd(ex.get('calibrated'))}/day at the adds' measured "
          "calibration. Only as a pre-registered experiment with a stop rule.")
    for c in al.get("waits") or []:
        lv = c.get("live")
        if lv:          # R-261203-07: the family's live book is gone
            nd = lv.get("days") or ru.get("live_days")
            fl = "fills unknown" if lv.get("fills3") is None else f"{lv['fills3']:,} fills"
            book = (f"its live book is {usd0(lv.get('rest3'), False)}/day over the last {nd} days against a "
                    f"{usd0(lv.get('rest30'), False)}/day {w.get('days')}-day average and {fl}")
            gs, more = lv.get("groups") or [], (lv.get("groups_n") or 0) - len(lv.get("groups") or [])
            a(f"- WAITS: {c['kind']} {c['family']} would clear the bar ({usd(c['p50'])}/day), but {book}: "
              + ("nothing to resize." if lv.get("low") else
                 "the window it was priced on traded and these days did not; read why before resizing.")
              + (" Its groups resting in those days ($/day): "
                 + ", ".join(f"{g} {usd0(x, False)}" for g, x in gs) + (f" and {more} more" if more > 0 else "") + "."
                 if gs else " None of its groups rested anything in those days."))
            continue
        r0 = (c.get("recent") or [{}])[0]
        a(f"- WAITS: {c['kind']} {c['family']} would clear the bar ({usd(c['p50'])}/day), but "
          f"{r0.get('key')} ({r0.get('day')}: {r0.get('subject')}) changed it: read that change out first.")


def render_models(md: dict, a) -> None:
    a("\n## 13. Model scorecard (every fair model against the market)")
    if not md:
        a("- not collected (IMM_REVIEW_MODELS=0 turns it off)")
        return
    if md.get("error"):
        a(f"- ERROR: {md['error']}")
        return
    h = md.get("health") or {}
    a("imm_fair_marks.py logs every model's fair beside the market every 15 min (task KL imm fair-marks); "
      f"imm_fair_scorecard.py scores them. Snapshotter: {h.get('state')}"
      + (f", last run {h.get('last_run')} ET ({h.get('age_min')} min ago)" if h.get("last_run") else "")
      + f"; {h.get('markets')} markets with a fair, {h.get('books')} with a cycle-log book"
      + (f"; errors: {'; '.join(h['errors'])}" if h.get("errors") else "") + ".")
    if h.get("state") in ("stale", "never run"):
        a("- The snapshotter is not running: no model history accrues. Raise it as P1 (kind ops).")
    a(f"SETTLEMENT (the {md.get('window_days')} days to the day; MEASURED): Brier score of the model's fair "
      "and of the market's mid at the same moment before the close (lower is better); skill = Brier(market) "
      "- Brier(model), positive when the model knew more; the 90% interval resamples EVENTS. 'Disagree' = "
      "the markets where model and mid were 5c+ apart, where following the model is a trade. An event counts "
      "once all its strikes have settled; 'held' = strikes of an event still open, where only YES settles early. "
      "CONVERGENCE "
      "(the day): the mid's move against the model's gap at the start (slope; share toward the model). "
      "FILLS (the day): our fills scored by the model then, in cents from our side; 'against' = contracts "
      f"at -3c or worse. Scored today: {md.get('scored_today')} settled markets.")
    rows = md.get("families") or []
    if not rows:
        a("- no model data yet")
        return
    a("| Family | Markets | Settled (events) | Brier model / market | Skill (90% CI) | Disagree n: skill | "
      "Verdict | Converge n: slope, toward | Fills (cts): edge, against |")
    a("|---|---:|---:|---:|---:|---:|---|---:|---:|")
    for r in rows:
        ci = ("" if r.get("skill_lo") is None else f" ({_fmt(r['skill_lo'], 4)} to {_fmt(r['skill_hi'], 4)})")
        a(f"| {r['family']} | {r.get('markets') if r.get('markets') is not None else ''} | "
          f"{r['settled']} ({r['events']}){', ' + str(r['held']) + ' held' if r.get('held') else ''} | "
          f"{_fmt(r.get('brier_model'), 4)} / {_fmt(r.get('brier_market'), 4)} | "
          f"{_fmt(r.get('skill'), 4)}{ci} | {r['disagree_n']}: {_fmt(r.get('disagree_skill'), 4)} | {r['verdict']} | "
          f"{r['conv_n']}: {_fmt(r.get('conv_slope'), 2)}, {_fmt(r.get('conv_toward'), 2)} | "
          f"{r['fills']} ({_fmt(r.get('fill_cts'), 0)}): {_fmt(r.get('fill_edge_c'), 2)}c, "
          f"{_fmt(r.get('against_share'), 2)} |")
    bad = [r for r in rows if (r.get("against_share") or 0) >= 0.2 and r.get("fills", 0) >= 5]
    for r in bad:
        a(f"- {r['family']}: {r['against_share']:.0%} of today's filled contracts were 3c+ against its own model; "
          "worst: " + ", ".join(f"{w['ticker']} ({w['cents_x_contracts']:+.0f} c x ct)" for w in r.get("worst_fills") or []))


def render_self(se: dict, a) -> None:
    a("\n## 11. The review itself (how it compounds)")
    if not se:
        a("- not collected")
        return
    if se.get("error"):
        a(f"- ERROR: {se['error']}")
        return
    a(f'The question every run answers (Jack 11/26), in findings.json "compound": "{se.get("question")}"')
    rec = se.get("record") or {}
    st = rec.get("stats") or {}
    prec = st.get("precision")
    a(f"**Record:** {st.get('items')} findings; {st.get('approved')} approved, {st.get('rejected')} rejected; "
      f"{st.get('verified')} verified ({usd(st.get('verified_delta_usd_day'))}/day measured), {st.get('failed')} failed"
      f"{'' if prec is None else f', precision {prec:.0%}'}; {st.get('false_positives')} false positive(s) "
      f"{st.get('false_positive_ids') or ''}; {rec.get('proposed')} waiting on Jack"
      f"{'' if rec.get('oldest_proposed_days') is None else ', oldest ' + str(rec['oldest_proposed_days']) + 'd'}"
      f"{'' if rec.get('decision_lag_days') is None else '; median ' + str(rec['decision_lag_days']) + 'd to a decision'}.")
    if rec.get("approved_unapplied"):
        a("Approved but not applied: " + "; ".join(f"{x['id']} {x['title']} ({x['days']}d)" for x in rec["approved_unapplied"]))
    if rec.get("by_kind"):
        a("By kind: " + "; ".join(f"{k} " + ", ".join(f"{n} {s}" for s, n in v.items()) for k, v in rec["by_kind"].items()))
    b = se.get("budget") or {}
    if b:
        pct = b.get("collect_pct")
        a(f"**Budget:** this collect {b.get('collect_so_far_s')} s of the launcher's {b.get('collect_limit_s'):.0f} s"
          f"{'' if pct is None else f' ({pct:.0%})'}; slowest sections: "
          + ", ".join(f"{k} {v} s" for k, v in b.get("slowest") or []) + ".")
        for p in b.get("previous") or []:
            a(f"- run for {p['day']}: collect {p.get('collect_secs')} s, analysis {p.get('claude_min')} min "
              f"of {b.get('claude_limit_min'):.0f}, whole run {p.get('total_min')} min")
    runs = se.get("runs") or []
    if runs:
        a("**The last runs** (from their own tool traces):")
        a("| Day | Minutes | Turns | Reported cost | Bash | Errors | Denied | Writing outputs | Exit |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for r in runs:
            cost = "n/a" if r.get("cost_usd") is None else f"${r['cost_usd']:.2f}"
            a(f"| {r['day']} | {_fmt(r.get('minutes'))} | {_fmt(r.get('turns'))} | {cost} | {r.get('bash')} | "
              f"{r.get('n_errors')} | {r.get('denials')} | {r.get('output_calls')} | {_fmt(r.get('exit'))} |")
        errs = runs[0].get("errors") or []
        if errs:
            a(f"Errors in the {runs[0]['day']} run:")
            for x in errs[:6]:
                a(f"- `{x['cmd']}` -> {x['error']}")
    rep = se.get("repeated") or []
    if rep:
        a("**Done by hand in 2+ runs** (each one is work the collector could do):")
        for x in rep:
            a(f"- {x['kind']}: {x['calls']} calls in {x['runs']} runs ({', '.join(x['days'])})")
    out = se.get("outside") or {}
    if out.get("commits"):
        a(f"**Landed on the day without a ledger id** ({len(out['commits'])}; did the review see any of it first?):")
        for c in out["commits"]:
            men = f" (mentions {', '.join(c['mentions'])})" if c.get("mentions") else ""
            a(f"- {c['at']} {c['sha']}{' [bot]' if c.get('bot') else ''}: {c['subject']}{men}")
    if out.get("memory"):
        a(f"**Memory notes other sessions wrote** ({len(out['memory'])}):")
        for n in out["memory"]:
            a(f"- {n['at']} {n['name']}: {n['description']}")
    if se.get("overlaps"):
        a("**Open items someone else acted on:**")
        for o in se["overlaps"]:
            a(f"- {o['id']} ({o['title']}) <- {o['by']} [{o['match']}]: {o['what']}")
    if se.get("rechecks"):
        a("**Promised rechecks due:** " + "; ".join(f"{r['id']} {r['title']} (due {r['due']})" for r in se["rechecks"]))
    bl = se.get("backlog") or []
    if bl:
        a(f"**Self-improvement backlog** ({len(bl)} open, kind review):")
        for x in bl:
            tag = " [compound]" if x.get("compound") else ""
            a(f"- {x['id']} [{x['status']}]{tag} {x['title']} ({x.get('age')}d, seen {x.get('seen')}d)")
    w = se.get("watches") or {}
    if w.get("off"):
        a("**Watches:** off (IMM_REVIEW_WATCHES=0).")
    elif w:
        a(f"**Watches** (the review's own read-only checks): {w.get('active')} active, {len(w.get('firing') or [])} "
          f"firing, {len(w.get('errors') or [])} errors, {w.get('retired')} retired.")
        for r in (w.get("firing") or []) + (w.get("errors") or []):
            bound = " ".join(x for x in (f"min {r['min']}" if r.get("min") is not None else "",
                                         f"max {r['max']}" if r.get("max") is not None else "") if x)
            a(f"- {r['state']} {r['id']} [{r.get('severity')}] {r.get('title')}: value {r.get('value')} ({bound})"
              f"{' ' + r['error'] if r.get('error') else ''}{' (' + r['note'] + ')' if r.get('note') else ''}"
              f"{'; why: ' + r['why'] if r.get('why') else ''}")
        if w.get("stale"):
            a(f"Never fired in {WATCH_STALE_DAYS}+ days (retire?): {', '.join(w['stale'])}")


def _cell(s, n: int = 100) -> str:
    return _one_line(str(s or "").replace("|", "/"), n)


def _pos_str(big: Optional[dict]) -> str:
    """The position as cost, mark, unrealized and still at risk -- never a bare
    '@ mark', which reads as the price paid (R-261128-05)."""
    if not big:
        return "none"
    pos = _f(big.get("pos"))
    side = f"long {pos:,.0f}" if pos > 0 else f"short {abs(pos):,.0f}"
    avg = big.get("avg_c")
    cost = ((f"bought at {avg:.1f}c" if pos > 0 else f"sold at {avg:.1f}c") if avg is not None
            else "cost n/a")
    unr = f", {usd(big['unrealized'])} unrealized" if big.get("unrealized") is not None else ""
    return (f"{big['ticker']} {side} YES {cost}, mark {_f(big.get('mark_c')):.0f}c{unr}; "
            f"{usd(big.get('at_risk'), False)} still at risk")


def render_since_live(sl: dict, a) -> None:
    if not sl:
        return
    if sl.get("error"):
        a(f"**Since it went live:** ERROR {sl['error']}")
        return
    a(f"**Since it went live** ({sl.get('n')} changes live since {sl.get('from')}, read from their live day; "
      f"{sl.get('flagged')} flagged; {sl.get('inventory') or 0} losing on inventory; "
      f"{sl.get('book_wide')} whole-book changes not read). Each row is the scope's fills and rewards from the "
      "moment it went live (the live day's earlier hours are under the table, never in the row or its flag; the "
      "carry, the 5m mark-out and the $ resting are whole days; R-261216-13), "
      f"against its usual day (the {SINCE_LIVE_BASE} days before). The trading splits into the new fills (since "
      "live) and the carry: what the scope held into each day, re-marked or settled (R-261202-06). LOSING: its "
      f"rewards plus new fills lost {usd0(SINCE_LIVE_FLAG_USD, False)}+ since live and did that much worse than "
      f"usual on the same basis. PICKED OFF: a to-date mark-out of {SINCE_LIVE_FLAG_MT_C:.0f}c or worse on "
      f"{SINCE_LIVE_MIN_CTS:.0f}+ contracts whose new fills lost more than the rewards paid. INVENTORY (not a "
      "flag): a loss the carry made, not the change; its largest position is the exit question. The tick beside "
      "the net is a 0.1c mark move on the contracts the scope held on the review day; a net no bigger than it is "
      "WITHIN A TICK and never LOSING (R-261130-07). 'Outside' is the "
      "rest of the book: when it fell as much, the day fell, not the change. An early look, not a test: judge "
      "each flagged row today (step 7), and file the revert when the mechanism is clear.")
    rows = sl.get("rows") or []
    if not rows:
        a("- none")
        return
    a("| Keys | Live (ET) | Scope | Days | Net since | Rewards / new fills / carry | Usual/day | vs usual | "
      "Outside vs usual | Fills / cts | Mark-out 5m / to date | $ resting/day | Largest position | Flag |")
    a("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|")
    for r in rows:
        share = "" if r.get("live_share") in (None, 1.0) else f" (last {r['live_share']:.0%} of the day)"
        tick = f" (0.1c tick {_tick_str(r.get('held'))})" if r.get("tick") else ""
        flag = ", ".join(r["flags"]).upper()
        if r.get("inventory"):
            flag = (flag + ", " if flag else "") + "INVENTORY (carry)"
        elif r.get("within_tick"):
            flag = (flag + ", " if flag else "") + "WITHIN A TICK"
        split = (f"{usd(r['rew'])} / {usd(r.get('new_fills'))} / "
                 f"{usd(_f(r.get('carry_remark')) + _f(r.get('carry_settled')))}" if "new_fills" in r else "n/a")
        a(f"| {', '.join(r['keys'])[:60]} | {r['live']}{share} | {_cell(r['scope'], 50)}{' (new)' if r.get('new') else ''} | "
          f"{r['days']} | {usd(r['net'])}{tick} | {split} | {usd(r['usual_day'])} | {usd(r['vs_usual'])} | "
          f"{usd(r['outside_vs_usual'])} | {r['fills']} / {r['cts']:,.0f} | {_c(r.get('m5_c'))} / {_c(r.get('mt_c'))} | "
          f"{usd0(r['rest_day'], False)} | {_cell(_pos_str(r.get('largest')), 70)} | "
          f"{flag or 'ok'} |")
    for r in rows:
        if r["flags"] or r.get("inventory"):
            carry = (f" (new fills {usd(r.get('new_fills'))}; carry re-marked {usd(r.get('carry_remark'))}, "
                     f"settled {usd(r.get('carry_settled'))})" if "new_fills" in r else "")
            what = "" if r["flags"] else "INVENTORY, the carry and not the change: "
            a(f"- {what}{', '.join(r['keys'])}: {' / '.join(_cell(s, 100) for s in r.get('subjects') or [])}"
              f"{' (ledger ' + ', '.join(r['ids']) + ')' if r.get('ids') else ''}; rewards {usd(r['rew'])}, trading "
              f"{usd(r['pnl'])} since live{carry}")
    for r in rows:
        p = r.get("pre") or {}
        if p.get("fills"):
            a(f"- {', '.join(r['keys'])[:60]}, the hours before it on its live day (not in its row): {p['fills']} "
              f"fills, {p['cts']:,.0f} contracts, {usd(p['new_fills'])} at the day's end, rewards "
              + (f"{usd(p['rew'])}" if p.get("rew") is not None else "unread (no hourly file, so the row holds the "
                 "whole day's)"))


def render_registry(rg: dict, a) -> None:
    a(f"\n## 12. Change registry (every IMM change, measured at {REGISTRY_DAYS} days)")
    if not rg:
        a("- not collected (IMM_REVIEW_REGISTRY=0 turns it off)")
        return
    if rg.get("error"):
        a(f"- ERROR: {rg['error']}")
        return
    a(f"Every commit that changes what the bot does, and every IMM_* env change a bot run started with, is "
      f"read out {REGISTRY_DAYS} full ET days after the day it went live against the {REGISTRY_DAYS} before, "
      "on the series it names (Jack 11/26). Before/after, not causal: rewards MODELLED, trading MEASURED "
      "at the last trade; 'outside' is the rest of the book over the same days; supply x is the program "
      "pool on the scope's series, after / before. p is an exact permutation p (every split of the days); "
      f"q is Benjamini-Hochberg across today's readouts, and a call needs p <= {REGISTRY_P} and q <= "
      f"{REGISTRY_FDR_Q}; 'can see' is the smallest move this test detects 80% of the time. A 'no clear "
      "change' whose expected move is under 'can see' is can't-tell, not no-effect.")
    b = rg.get("board") or {}
    sy = rg.get("sync") or {}
    kinds = ", ".join(f"{n} {k}" for k, n in sorted((b.get("kinds") or {}).items(), key=lambda x: -x[1]))
    calls = ", ".join(f"{n} {c}" for c, n in sorted((b.get("calls") or {}).items(), key=lambda x: -x[1])) or "none yet"
    verd = ", ".join(f"{n} {v}" for v, n in sorted((b.get("verdicts") or {}).items(), key=lambda x: -x[1])) or "none yet"
    a(f"**Registry:** {b.get('changes')} changes ({kinds}); {b.get('live')} live, {b.get('not_live')} not live, "
      f"{b.get('skipped')} skipped. {b.get('read_out')} readouts so far, {b.get('merged') or 0} of them the same "
      f"money as another (live within a day on overlapping series), counted once: {calls}. The review's "
      f"verdicts: {verd}. Calls of better add up to {usd(b.get('better_usd_day'))}/day, worse to "
      f"{usd(b.get('worse_usd_day'))}/day (before/after deltas, one per cluster).")
    if sy.get("first"):
        a(f"**First run:** registered {len(sy.get('registered') or [])} changes since {sy.get('since')}; every "
          f"one past its {REGISTRY_DAYS} days is read out today, so only the {REGISTRY_SHOW} biggest are listed.")
    elif sy.get("registered"):
        a(f"Registered since the last run: {len(sy['registered'])} ({sy.get('env')} env"
          + (f"; {len(sy['other_bots'])} of them other bots' commits, skipped" if sy.get("other_bots") else "")
          + ").")
    wl = rg.get("went_live") or []
    a(f"**Went live on the day** ({rg.get('n_went_live')}). Scope each one whose guess is wrong, and skip what "
      "cannot move P&L, in findings.json `changes` (SKILL.md step 7):")
    if wl:
        a("| Key | Live (ET) | Kind | Scope (from) | Subject |")
        a("|---|---|---|---|---|")
        for w in wl:
            by = w.get("basis") if w.get("scope_by") == "auto" else f"set by {w.get('scope_by')}"
            skip = f" SKIPPED: {w['skipped']}" if w.get("skipped") else ""
            a(f"| {w['key']} | {w['at']} | {w['kind']} | {_cell(w['scope'], 60)} ({_cell(by, 50)}) | "
              f"{_cell(w['subject'], 120)}{_cell(skip, 80)} |")
    else:
        a("- none")
    wo = rg.get("went_live_other") or []
    if wo:
        a(f"Other bots' commits live on the day, registered skipped (R-261201-11; nothing to scope or judge): "
          + "; ".join(f"{w['key']} {w['at']} ({_cell(str(w.get('why') or '').removeprefix('not the IMM: '), 80)})"
                      for w in wo) + ".")
    ro = rg.get("readouts") or []
    rc = ", ".join(f"{n} {c}" for c, n in sorted((rg.get("readout_calls") or {}).items(), key=lambda x: -x[1]))
    if rg.get("n_merged"):
        rc += f"; {rg['n_merged']} more are the same money as one of these"
    a(f"**Read out today** ({rg.get('n_readouts')}{'' if not rc else ': ' + rc}"
      f"{'' if len(ro) == rg.get('n_readouts') else f'; the {len(ro)} biggest listed'}). Judge each in "
      "findings.json `changes` (worked / hurt / no-effect / inconclusive / extend):")
    if ro:
        a("| Keys | Live | Scope | Net/day before -> after | Delta (t; p; q) | Can see | Rewards / Trading delta | "
          "Outside delta | Supply x | Call | Overlapping changes |")
        a("|---|---|---|---:|---:|---:|---:|---:|---:|---|---|")
        for r in ro:
            bb, aa, d, t = r.get("before") or {}, r.get("after") or {}, r.get("delta") or {}, r.get("t") or {}
            m = r.get("metric") or "net"
            md = "" if m == "net" else f" ({m}: {_fmt(bb.get(m))} -> {_fmt(aa.get(m))}, t {_fmt(t.get(m))})"
            ov = len(r.get("confounds") or [])
            ovs = (f"{ov} on its series" if ov else "none on its series") + (
                f" + {r.get('book_changes_in_windows')} whole-book" if r.get("book_changes_in_windows") else "")
            a(f"| {', '.join(r.get('keys') or [])[:60]} | {r.get('split')} | {_cell(r.get('scope'), 50)} | "
              f"{usd(bb.get('net'))} -> {usd(aa.get('net'))} | {usd(d.get('net'))} "
              f"({_fmt(t.get('net'))}; {_fmt(r.get('p'), 3)}; {_fmt(r.get('q'), 3)}) | "
              f"{'' if r.get('mde') is None else ('+/-' + usd(r['mde'], False))} | "
              f"{usd(d.get('rew'))} / {usd(d.get('pnl'))} | {usd((r.get('outside') or {}).get('delta'))} | "
              f"{_fmt(r.get('supply_ratio'))} | {r.get('call')}{md} | {ovs} |")
        a("Details:")
        for r in ro:
            subj = " / ".join(_cell(s, 110) for s in (r.get("subjects") or [])[:3])
            more = len(r.get("keys") or []) - 3
            a(f"- {', '.join(r.get('keys') or [])} ({'/'.join(r.get('kinds') or [])}; live {r.get('live')} ET; "
              f"scope by {'/'.join(r.get('scope_by') or [])}"
              f"{' from ' + _cell(r['scope_basis'], 60) if r.get('scope_basis') else ''}; {r.get('series_hit')} series, e.g. "
              f"{', '.join(r.get('series_sample') or [])[:80]}): {subj}{f' (+{more} more)' if more > 0 else ''}")
            extra = []
            if r.get("same_money_as"):
                extra.append("SAME MONEY as " + ", ".join(r["same_money_as"])
                             + (" (counted there for the totals; a SIZE STEP: its verdict is its own, from this "
                                "row)" if r.get("size_step") else " (counted there; judge them together)"))
            elif r.get("size_step"):
                extra.append("SIZE STEP: judge it on this row's own numbers")
            if r.get("ids"):
                extra.append("ledger " + ", ".join(r["ids"]))
            if r.get("expect"):
                extra.append(("pre-registered: " if r.get("expect_pre") else "expected (written at the readout, "
                              "not pre-registered): ") + _cell(r["expect"], 160))
            if r.get("confounds"):
                extra.append("overlapping: " + "; ".join(f"{c['key']} {c['side']} {c['split'][5:]} "
                                                        f"{_cell(c['subject'], 60)}" for c in r["confounds"][:5]))
            if r.get("clean_days") is not None and r["clean_days"] < r.get("horizon", REGISTRY_DAYS):
                extra.append(f"{r['clean_days']} clean days before the next overlapping change")
            n1k = r.get("net_per_1k") or {}
            extra.append(f"net per $1k resting {_fmt(n1k.get('before'))} -> {_fmt(n1k.get('after'))}; "
                         f"$ resting {usd0((r.get('before') or {}).get('rest'), False)} -> "
                         f"{usd0((r.get('after') or {}).get('rest'), False)}; fills "
                         f"{_fmt((r.get('before') or {}).get('fills'), 1)} -> {_fmt((r.get('after') or {}).get('fills'), 1)}"
                         f"; daily net after: {', '.join(f'{x[0]} {x[1]:+.0f}' for x in (r.get('daily') or {}).get('after') or [])}")
            a("  " + "; ".join(extra))
    else:
        a("- none due")
    if rg.get("warnings"):
        a("**Early warnings** (in their window and down hard already; look now, don't wait for day 7):")
        for w in rg["warnings"]:
            a(f"- {', '.join(w['keys'])} live {w['split']} ({_cell(w['scope'], 50)}): {w['metric']} "
              f"{usd(w['before'])} -> {usd(w['after'])}/day over {w['after_days']} days (t {_fmt(w['t'])}); "
              f"supply x {_fmt(w.get('supply_ratio'))}; outside {usd(w.get('outside_delta'))}: {_cell(w['subject'], 100)}")
    render_since_live(rg.get("since_live") or {}, a)
    nd = ", ".join(f"{d} ({n})" for d, n in rg.get("next_due") or [])
    a(f"In their window: {rg.get('in_window')} changes; next readouts: {nd or 'none scheduled'}.")
    nl = rg.get("not_live") or []
    if nl:
        a(f"**Committed, not live yet** (no bot run or main has them; {rg.get('not_live_old')} older ones never went live): "
          + "; ".join(f"{x['key']} {x['at']} {_cell(x['subject'], 70)}" for x in nl))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _day_arg(s: Optional[str]) -> date:
    return date.fromisoformat(s) if s else prior_et_day()


PUT_NAMES = ("findings.json", "review.md")


def put(day: date, name: str, content: str) -> str:
    """The unattended run's only way to write: one of PUT_NAMES into DIR.
    findings.json must parse as a JSON object; it is stored pretty-printed."""
    if name not in PUT_NAMES:
        raise SystemExit(f"put: only {', '.join(PUT_NAMES)}")
    if not content.strip():
        raise SystemExit("put: empty content")
    # CRLF in, text-mode write out = CR CR LF on Windows, which reads back as a
    # blank line after every line and breaks every table (the 11/26 test run)
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    path = os.path.join(REVIEW_DIR, day.isoformat(), name)
    if name.endswith(".json"):
        try:
            obj = json.loads(content)
        except ValueError as e:
            raise SystemExit(f"put: findings.json is not valid JSON: {e}")
        if not isinstance(obj, dict):
            raise SystemExit("put: findings.json must be a JSON object")
        _write_json(path, obj)
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content.rstrip() + "\n")
    return path


# ---------------------------------------------------------------------------
# Plan checks (11/30). Two of the three plans the 11/29 email put to Jack were
# wrong against the code -- 4 of the 8 he approved on 11/28 had been too:
#   - "add RAIN_MONTHLY_SIZE_MULT=2 to env_overrides.txt": the launcher takes
#     only IMM_<NAME>_SIZE_MULT=<number> lines, so it would have been skipped
#     without a word; and the family's floor boost (IMM_RAIN_MONTHLY_FLOOR_
#     BOOST_MAX, x30) lifts every strike under the $1 floor back up, so x2
#     alone would not have held;
#   - "compress book_depth, orders and the selection sinks at 3 days; every
#     reader goes through imm_logfiles": book_depth is gzipped when written,
#     and eight scripts open orders_ / selection_ files by their plain names.
# `put findings.json` prints what these find; the email shows any left on a
# decision card. A plan answers a check it has weighed in plan.checks_ok:
# {check id: why it does not apply}.
# ---------------------------------------------------------------------------
PLAN_FIELDS = ("change", "files", "tests", "kill_switch", "revert", "rollout")
_ASSIGN_RX = re.compile(r"(?<![A-Za-z0-9_$:])([A-Z][A-Z0-9_]{2,})=([^\s,;)`'\"&|]*)")
_ENV_OVERRIDE_NAME = re.compile(r"^IMM_[A-Z0-9_]+_SIZE_MULT$")     # run_incentive_mm.ps1's filter on the file
_PLAIN_NUM = re.compile(r"^[0-9]+(\.[0-9]+)?$")
_ENV_NAME_RX = re.compile(r"[\"'](IMM_[A-Z0-9_]+)[\"']")
_ENV_DEFAULT_RX = re.compile(r"_env_(?:float|int)\(\s*[\"'](IMM_[A-Z0-9_]+)[\"']\s*,\s*(-?[0-9.]+)")
_SINK_WORDS = re.compile(r"compress|gzip|\.gz\b|retention|cutoff", re.I)
_SINK_FILE_RX = re.compile(r"^([a-z][a-z_]*?)_\d{4}-\d{2}-\d{2}")
_READER_SKIP = ("incentive_mm.py", "imm_log_retention.py", "imm_logfiles.py")
_GZ_AWARE = re.compile(r"imm_logfiles\.|(?<![\w.])(?:open_text|resolve|day_files)\(")


def _bot_knobs() -> Tuple[set, Dict[str, float]]:
    """The IMM_* names the bot, its modules and its launcher read, and their
    numeric defaults (`_env_float` / `_env_int`)."""
    paths = [BOT_FILE if os.path.isabs(BOT_FILE) else os.path.join(LIVE_REPO, BOT_FILE),
             os.path.join(LIVE_REPO, "run_incentive_mm.ps1")]
    try:
        paths += [os.path.join(LIVE_REPO, m) for m in sorted(bot_modules())]
    except Exception:                       # noqa: BLE001 -- the bot file still counts
        pass
    names: set = set()
    defaults: Dict[str, float] = {}
    for p in dict.fromkeys(paths):
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        names |= set(_ENV_NAME_RX.findall(txt))
        for k, v in _ENV_DEFAULT_RX.findall(txt):
            try:
                defaults.setdefault(k, float(v))
            except ValueError:
                pass
    return names, defaults


def env_checks(text: str, knobs: Optional[set] = None, defaults: Optional[Dict[str, float]] = None
               ) -> List[dict]:
    """Env lines in a plan, against the code: [{"id", "msg"}].
    env-prefix:X    `X=v` where the bot reads IMM_X (X= sets nothing);
    env-overrides:X a line env_overrides.txt would skip (only IMM_*_SIZE_MULT=<number>);
    boost:B         a size cut on a family whose floor boost B can lift it back."""
    if knobs is None or defaults is None:
        knobs, defaults = _bot_knobs()
    out: List[dict] = []
    seen: set = set()

    def add(cid, msg):
        if cid not in seen:
            seen.add(cid)
            out.append({"id": cid, "msg": msg})
    for name, val in _ASSIGN_RX.findall(text):
        full = name
        if not name.startswith("IMM_") and "IMM_" + name in knobs:
            add(f"env-prefix:{name}", f"`{name}={val}` sets nothing: the bot reads IMM_{name}, and "
                f"env_overrides.txt takes only IMM_<NAME>_SIZE_MULT=<number> lines")
            full = "IMM_" + name
        m = re.match(r"^IMM_(.+)_SIZE_MULT$", full)
        if m and _PLAIN_NUM.match(val or ""):
            v, cur = float(val), defaults.get(full)
            if cur is not None and v >= cur:
                continue                    # a size-up: a boost cannot undo it
            for b in sorted(k for k in knobs if k.startswith(f"IMM_{m.group(1)}_") and "BOOST" in k
                            and k.endswith("_MAX")):
                bd = defaults.get(b)
                if b[4:] in text or (bd is not None and bd <= v):
                    continue                # the plan names it, or it cannot reach past x{v}
                add(f"boost:{b}", f"{b}" + (f" (default x{bd:g})" if bd is not None else "")
                    + f" lifts markets under the $1 floor back up past x{v:g}, so the size alone does not "
                    f"hold: set {b} at or under x{v:g} too, or say why not")
    # one clause at a time: "add A=2 to env_overrides.txt, and set B=2 in the launcher" names B for the launcher
    for clause in re.split(r"(?<=[.;,])\s+|\s+(?:and|or|then|plus)\s+|\n", text):
        if "env_overrides" not in clause:
            continue
        for name, val in _ASSIGN_RX.findall(clause):
            if f"env-prefix:{name}" in seen:
                continue
            full = name if name.startswith("IMM_") or "IMM_" + name not in knobs else "IMM_" + name
            if not (_ENV_OVERRIDE_NAME.match(full) and _PLAIN_NUM.match(val or "")):
                add(f"env-overrides:{full}", f"env_overrides.txt skips `{name}={val}`: the launcher takes only "
                    f"IMM_<NAME>_SIZE_MULT=<number> lines from it; set {full} in run_incentive_mm.ps1's ProbeEnv")
    return out


def _sink_files() -> Dict[str, List[str]]:
    """sink prefix -> its day files: STATUS_DIR's top level, and a folder of
    the sink's own name (book_depth/book_depth_<day>_<run>.jsonl.gz)."""
    out: Dict[str, List[str]] = defaultdict(list)
    try:
        names = os.listdir(STATUS_DIR)
    except OSError:
        return out
    for n in names:
        p = os.path.join(STATUS_DIR, n)
        m = _SINK_FILE_RX.match(n)
        if m:
            out[m.group(1)].append(n)
        elif os.path.isdir(p) and re.fullmatch(r"[a-z][a-z_]*", n):
            try:
                kids = os.listdir(p)
            except OSError:
                continue
            for c in kids:
                mc = _SINK_FILE_RX.match(c)
                if mc and mc.group(1) == n:
                    out[n].append(c)
    return out


_TOP_DEF_RX = re.compile(r"^def (\w+)\(.*?(?=^def |^class |\Z)", re.S | re.M)


def plain_readers(sink: str) -> List[str]:
    """The repo's scripts (not tests, the bot or retention itself) that open
    `<sink>_<day>.jsonl|csv` by its plain name and not through imm_logfiles:
    an f-string, a glob or a (prefix, ext) pair with no gz-aware call within 3
    lines. A gz-aware call is imm_logfiles', or one of the file's own
    top-level functions that calls imm_logfiles (imm_review's _iter_jsonl).
    Whether a reader looks back past a new cutoff is for the plan to say: one
    that reads only today's file loses nothing."""
    pats = [re.compile(re.escape(sink) + r"_\{[^}\n]*\}\.(?:jsonl|csv)\b"),
            re.compile(r"[\"']" + re.escape(sink) + r"_\*\.(?:jsonl|csv)[\"']"),
            re.compile(r"[\"']" + re.escape(sink) + r"[\"']\s*,\s*[\"']\.(?:jsonl|csv)[\"']")]
    out = []
    try:
        names = sorted(os.listdir(LIVE_REPO))
    except OSError:
        return out
    for n in names:
        if not n.endswith(".py") or n.startswith("test_") or n in _READER_SKIP:
            continue
        try:
            with open(os.path.join(LIVE_REPO, n), encoding="utf-8", errors="replace") as fh:
                txt = fh.read()
        except OSError:
            continue
        if not any(p.search(txt) for p in pats):
            continue
        aware_rx = None
        if "imm_logfiles" in txt:
            wrappers = sorted({m.group(1) for m in _TOP_DEF_RX.finditer(txt) if "imm_logfiles" in m.group(0)})
            aware_rx = re.compile(r"imm_logfiles\.|(?<![\w.])(?:" + "|".join(
                ["open_text", "resolve", "day_files"] + [re.escape(w) for w in wrappers]) + r")\(")
        lines = txt.splitlines()
        for i, l in enumerate(lines):
            if any(p.search(l) for p in pats):
                win = "\n".join(lines[max(0, i - 3):i + 4])
                if not (aware_rx and aware_rx.search(win)):
                    out.append(n)
                    break
    return out


def sink_checks(text: str, cache: Optional[dict] = None) -> List[dict]:
    """A plan that compresses, gzips or moves a retention cutoff, against the
    sinks it names: [{"id", "msg"}].
    sink-gz:S   S is gzipped when written: compressing it frees nothing;
    readers:S   scripts open S's day files by their plain names."""
    if not _SINK_WORDS.search(text):
        return []
    cache = {} if cache is None else cache
    if "sinks" not in cache:
        cache["sinks"] = _sink_files()
    out = []
    for s in sorted(cache["sinks"]):
        if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(s) + r"(?![A-Za-z0-9])", text):
            continue
        files = cache["sinks"][s]
        if files and all(n.endswith(".gz") for n in files):
            out.append({"id": f"sink-gz:{s}", "msg": f"{s} is gzipped when it is written ({len(files)} of "
                        f"{len(files)} files are .gz): compressing it frees nothing"})
            continue
        key = "readers:" + s
        if key not in cache:
            cache[key] = plain_readers(s)
        rd = cache[key]
        if rd:
            out.append({"id": f"readers:{s}", "msg": f"{len(rd)} script(s) open {s} day files by their plain "
                        f"names, not through imm_logfiles ({', '.join(rd[:5])}{', ...' if len(rd) > 5 else ''}): "
                        "any that looks back past the new cutoff loses those days; say which do, or route them "
                        "through imm_logfiles first"})
    return out


# Target checks (12/03; the 12/02 review, Jack: "Also fix the review"). Two of that
# email's three decision cards were wrong about what they targeted:
#   - "enrol KXDDR5MS and KXDDR5EMS ... nobody decided": the bot rejected both on 9/02
#     in a code note, keeps KXDDR5 on its scan exclusion list, and their settlement
#     source (Ornn) is a live feed by its rule;
#   - "take KX30YMORTW out of the named-events table from the Dec 10 weekly": the table
#     named only KX30YMORTW-26DEC03, which stopped at 16:59Z that day, and the series
#     stays pattern-blocked, so no later weekly quotes: there was nothing to change.
# stopped:S      a plan that enrols, allows or re-opens S, which the bot or Jack stopped
#                (imm_ideas.stop_facts: its block pattern, exclusion list, a live source,
#                Jack's dated word in git, its code notes);
# named-event:S  a plan on the NAMED_EVENTS table for S whose rows are missing, or all
#                stop within NAMED_EVENT_SOON_H hours;
# program-ends:S (12/05; the 12/04 review asked a yes for KXUSISMSERV at "+$18/day" off a
#                $300 listing boost ending 12/06 05:00Z, its 2nd program since 10/05) a
#                plan that puts S in (adds, enrols, re-opens, unblocks) when nothing pays S
#                now, everything paying it ends within imm_program_life.SOON_H hours and
#                nothing says it re-lists (new, or paid on under RECUR_SHARE of its days),
#                today's pool is a short boost (the next 90 days' pool, what pays now then
#                the series' average, under BOOST_RATIO of today's), or no program of it is
#                on record (reward_programs.json plus the hourly scans; no file, no check).
# info-risk-held:S (12/10; Jack: "its ok for overnight/cheap books to suggest this, but dont
#                suggest this for main IMM strategy") a plan that puts S in the main strategy
#                (adds, enrols, re-opens, unblocks) when the bot's info-risk gate holds S: one
#                person decides or announces it. The 12/08 review offered KXTRUMPMEETM (a "who"
#                market Trump decides) as "the only clean enrolment on the board"; a name in
#                extra_allow_series.json is a hand list, which the gate never overrides. A
#                nights-family or cheap-book plan is not checked (_NIGHT_OR_CHEAP). The holds are
#                read from STATUS_DIR's info_risk_verdicts.json less Jack's keeps
#                (info_risk_keep.json, IMM_INFO_RISK_KEEP); no verdict file, no check.
_TICKER_RX = re.compile(r"(?<![A-Za-z0-9_])(KX[A-Z0-9]{2,})(?![a-z0-9_])")
_ENROL_WORDS = re.compile(r"extra_allow|allow ?list|enrol|re-?open|unblock|start quoting|quote it\b", re.I)
# program-ends: only a plan that puts a series in ("Remove KXA from extra_allow_series.json" is not one)
_ADD_WORDS = re.compile(r"\badd(s|ed|ing)?\b|(?<!un)(?<!un-)enrol|re-?open|unblock|start quoting|quote it\b", re.I)
_NAMED_WORDS = re.compile(r"NAMED_EVENTS|named[- ]events?\b", re.I)
_NIGHT_OR_CHEAP = re.compile(r"ASTEST_MLB|\bnights?\b|\bovernight\b|00-07|\bcheap\b", re.I)
_NAMED_ROW_RX = re.compile(r'"(KX[A-Z0-9][A-Z0-9.\-]*)"\s*:\s*\(\s*([0-9.]+)\s*,\s*datetime\(\s*(\d{4})\s*,\s*(\d{1,2})'
                           r'\s*,\s*(\d{1,2})(?:\s*,\s*(\d{1,2}))?(?:\s*,\s*(\d{1,2}))?')
NAMED_EVENT_SOON_H = 24.0


def named_event_rows(src: str) -> Dict[str, List[Tuple[str, float, datetime]]]:
    """series -> [(event, multiple, stop UTC)] from the bot's NAMED_EVENTS literal, read as text."""
    m = re.search(r"^NAMED_EVENTS\s*:[^=]*=\s*\{(.*?)^\}", src, re.M | re.S)
    out: Dict[str, List[Tuple[str, float, datetime]]] = defaultdict(list)
    if not m:
        return out
    for ev, mult, y, mo, d, h, mi in _NAMED_ROW_RX.findall(m.group(1)):
        try:
            stop = datetime(int(y), int(mo), int(d), int(h or 0), int(mi or 0), tzinfo=timezone.utc)
        except ValueError:
            continue
        out[ev.split("-")[0]].append((ev, float(mult), stop))
    return out


def target_checks(text: str, cache: Optional[dict] = None, now: Optional[datetime] = None) -> List[dict]:
    """A plan's targets against the bot (see above): [{"id", "msg"}]."""
    enrol, named = bool(_ENROL_WORDS.search(text)), bool(_NAMED_WORDS.search(text))
    if not (enrol or named):
        return []
    series = list(dict.fromkeys(_TICKER_RX.findall(text)))
    if not series:
        return []
    import imm_ideas
    cache = {} if cache is None else cache
    now = now or datetime.now(timezone.utc)
    out: List[dict] = []
    if enrol:
        if "live" not in cache:
            cache["live"] = imm_ideas.cached_live_sources(CACHE_DIR)
        todo = [s for s in series if ("stop", s) not in cache]
        if todo:
            facts, _info = imm_ideas.stop_facts({s: "" for s in todo}, cache["live"])
            for s in todo:
                fs = facts.get(s) or {}
                cache[("stop", s)] = fs.get("line") or (
                    f"the bot's block pattern {fs['pattern']} takes it" if fs.get("pattern") else None)
        for s in series:
            line = cache.get(("stop", s))
            if line:
                out.append({"id": f"stopped:{s}", "msg": f"{s} was stopped -- {line}. The plan would re-open it: "
                            "say what changed since (and quote the stop), or drop it"})
        if _ADD_WORDS.search(text) and not _NIGHT_OR_CHEAP.search(text):
            if "info_held" not in cache:
                cache["info_held"] = info_risk_holds()
            for s in series:
                v = cache["info_held"].get(s)
                if v:
                    kind = str(v.get("kind") or "held")
                    why = str(v.get("why") or "")
                    out.append({"id": f"info-risk-held:{s}", "msg": (
                        f"{s} is held by the info-risk screen ({kind}{': ' + why if why else ''}): one person "
                        "decides or announces it. Jack 2026-12-10: don't suggest it for the main IMM strategy "
                        "(a nights or cheap-book idea may). Drop it, or make it a nights / cheap-book idea")})
        if _ADD_WORDS.search(text):          # not a plan that takes a series out
            try:
                out += program_end_checks(series, cache, now)
            except Exception as ex:          # noqa: BLE001 -- its own line; the other checks stand
                out.append({"id": "program-ends:error", "msg": f"the program-ends check failed ({type(ex).__name__}: "
                            f"{ex}): price the plan over the program's life by hand"})
    if named:
        if "named" not in cache:
            src, _err = imm_ideas._bot_src(BOT_FILE if os.path.isabs(BOT_FILE) else os.path.join(LIVE_REPO, BOT_FILE))
            cache["named"] = named_event_rows(src)
            pats, _perr = imm_ideas.bot_block_patterns()
            cache["pats"] = pats
        rows_by = cache["named"]
        for s in series:
            rows = rows_by.get(s) or []
            pat = next((p for p in cache.get("pats") or [] if _fullmatch(p, s)), None)
            blocked = (f"; the series stays blocked by the bot's pattern {pat}, so no other event of it quotes"
                       if pat else "")
            if not rows:
                if re.search(r"\badd(s|ing)?\b", text, re.I):
                    continue                    # a plan that adds a row: none yet is the point
                named_list = ", ".join(sorted(e for v in rows_by.values() for e, _m, _st in v)[:6])
                out.append({"id": f"named-event:{s}", "msg": f"{s} has no row in the bot's NAMED_EVENTS table "
                            f"(it names {named_list or 'nothing'}): there is no row to change{blocked}"})
                continue
            if all((st - now).total_seconds() <= NAMED_EVENT_SOON_H * 3600 for _e, _m, st in rows):
                desc = ", ".join(f"{e} (x{m:g}) stops {st.strftime('%m-%d %H:%MZ')}" for e, m, st in rows)
                out.append({"id": f"named-event:{s}", "msg": f"{s}'s named row{'s' if len(rows) > 1 else ''} "
                            f"{desc}, within {NAMED_EVENT_SOON_H:g} h: after that the table quotes nothing of "
                            f"{s}{blocked}. Check what the plan would still change"})
    return out


def info_risk_holds() -> Dict[str, dict]:
    """{series: verdict} the bot's info-risk gate holds: "hold" in STATUS_DIR's
    info_risk_verdicts.json, less Jack's keeps (info_risk_keep.json and
    IMM_INFO_RISK_KEEP). A file that is missing or will not read holds nothing."""
    import imm_info_risk
    verdicts = imm_info_risk.load_verdicts(os.path.join(STATUS_DIR, imm_info_risk.VERDICTS_FILE))
    keeps = set(imm_info_risk.load_keeps(os.path.join(STATUS_DIR, "info_risk_keep.json")))
    keeps |= {s.strip() for s in os.environ.get("IMM_INFO_RISK_KEEP", "").split(",") if s.strip()}
    return {s: v for s, v in verdicts.items() if str(v.get("verdict") or "") == "hold" and s not in keeps}


def program_end_checks(series: List[str], cache: dict, now: datetime) -> List[dict]:
    """program-ends:S for an enrolment plan's series (see above). The lives load
    once a plan's new series (the file runs ~34 MB); a missing or unreadable
    file checks nothing, as unknown is not "no program"."""
    import imm_program_life as pl
    now_ts = now.timestamp()
    todo = [s for s in series if ("life", s) not in cache]
    if todo:
        lives, meta = program_lives(todo, now_ts)
        if meta.get("error"):
            lives = {}
        elif "scan" not in cache:
            cache["scan"] = scan_programs()
        for s in todo:
            sc = (cache.get("scan") or {}).get(s) or {}
            cache[("life", s)] = pl.with_scan(lives[s], sc.get("pool"), sc.get("end"), now_ts) if s in lives else None
    out = []
    for s in series:
        life = cache.get(("life", s))
        if life is None:
            continue
        msg = pl.check(s, life, now_ts, title=((cache.get("scan") or {}).get(s) or {}).get("title") or "")
        if msg:
            out.append({"id": f"program-ends:{s}", "msg": msg})
    return out


def _fullmatch(pattern: str, s: str) -> bool:
    try:
        return re.fullmatch(pattern, s) is not None
    except re.error:
        return False


def _plan_text(f: dict) -> str:
    p = f.get("plan") if isinstance(f.get("plan"), dict) else {}
    parts = []
    for k in PLAN_FIELDS:
        v = p.get(k)
        if isinstance(v, (list, tuple)):
            parts.append(" ".join(str(x) for x in v))
        elif v:
            parts.append(str(v))
    e = f.get("email") if isinstance(f.get("email"), dict) else {}
    parts += [str(v) for v in (e.get("fix"), f.get("ask")) if v]
    return "\n".join(parts)


def plan_checks(obj: dict) -> List[dict]:
    """Every plan in a findings.json object (findings, ideas, compound,
    northstar) against the code: [{"fingerprint", "section", "id", "msg"}],
    less the ids a plan answers in plan.checks_ok."""
    knobs, defaults = _bot_knobs()
    cache: dict = {}
    out = []
    for sec in ("findings", "ideas", "compound", "northstar"):
        for f in (obj or {}).get(sec) or []:
            if not isinstance(f, dict) or not isinstance(f.get("plan"), dict):
                continue
            ok = f["plan"].get("checks_ok") or f.get("checks_ok") or {}
            ok_ids = set(ok) if isinstance(ok, (dict, list, tuple)) else set()
            text = _plan_text(f)
            for c in env_checks(text, knobs, defaults) + sink_checks(text, cache) + target_checks(text, cache):
                if c["id"] not in ok_ids:
                    out.append({"fingerprint": _slug(f.get("fingerprint") or ""), "section": sec, **c})
    return out


TEST_CALLS = ("keep", "extend", "widen", "narrow", "size-up", "size-down", "change", "end")


def tests_checks(day: date, obj: dict) -> List[dict]:
    """findings.json "tests" against evidence section 1c (Jack 2026-12-14: "is the bot coming
    up with new ideas to test? and suggestions on improving the existing test? it should"):
    every running test has one call from TEST_CALLS with a reason, and "tests_next" names the
    new test offered today (an idea's fingerprint in "ideas") or why none. No section 1c in
    the day's evidence: nothing to check."""
    ev = _load_json(os.path.join(REVIEW_DIR, day.isoformat(), "evidence.json"), {}) or {}
    te = ev.get("tests") if isinstance(ev, dict) else None
    if not isinstance(te, dict) or te.get("error"):
        return []
    calls = {}
    for c in (obj or {}).get("tests") or []:
        if isinstance(c, dict) and c.get("key"):
            calls[str(c["key"])] = c
    out = []
    for r in te.get("tests") or []:
        c = calls.get(r["key"])
        if c is None:
            out.append({"id": f"tests:{r['key']}", "msg": f"{r['label']} has no call in findings.json tests: one of "
                        f"{', '.join(TEST_CALLS)}, with the suggestion and its numbers"})
        elif str(c.get("call") or "").lower() not in TEST_CALLS or not str(c.get("why") or "").strip():
            out.append({"id": f"tests:{r['key']}", "msg": f"{r['label']}'s call needs one of {', '.join(TEST_CALLS)} "
                        "and a why"})
        elif r.get("kind") == AB_KIND and r.get("status") == "RUNNING" \
                and str(c.get("call")).lower() not in ("keep", "end"):
            out.append({"id": f"tests:{r['key']}", "msg": f"{r['label']} is a preregistered A/B before its read "
                        "day: it runs as written, so the call is keep, or end with the stop rule it crossed"})
        elif str(c.get("call")).lower() not in ("keep", "end") and not c.get("idea"):
            out.append({"id": f"tests:{r['key']}", "msg": f"{r['label']}'s call '{c.get('call')}' changes it: file "
                        "the change as an idea with a plan and put its fingerprint in the call's idea"})
    nxt = (obj or {}).get("tests_next")
    ideas = {_slug(str(i.get("fingerprint") or "")) for i in (obj or {}).get("ideas") or [] if isinstance(i, dict)}
    if not (isinstance(nxt, dict) and (nxt.get("why_none") or _slug(str(nxt.get("idea") or "")) in ideas - {""})):
        out.append({"id": "tests:next", "msg": "tests_next needs the new test offered today ({\"idea\": <an idea's "
                    "fingerprint in ideas>}) or {\"why_none\": lever by lever}"})
    return out


def plan_check_lines(day: date, name: str) -> List[str]:
    """What `put` prints after writing `name`, and `plancheck` for the day:
    one line a check. findings.json's are also kept in DIR/plan_checks.json,
    which the sender reads back."""
    d = os.path.join(REVIEW_DIR, day.isoformat())
    lines = []
    if name == "findings.json":
        obj = _load_json(os.path.join(d, "findings.json"), {}) or {}
        checks = plan_checks(obj)
        _write_json(os.path.join(d, "plan_checks.json"), {"checks": checks})
        lines = [f"PLAN CHECK {c['fingerprint']} [{c['id']}]: {c['msg']}" for c in checks]
        lines += [f"TESTS CHECK [{c['id']}]: {c['msg']}" for c in tests_checks(day, obj)]
        lines += [f"GOAL CHECK [{c['id']}]: {c['msg']}" for c in goal_checks(day, obj)]
    elif name == "review.md":
        try:
            with open(os.path.join(d, "review.md"), encoding="utf-8") as fh:
                txt = fh.read()
        except OSError:
            txt = ""
        lines = [f"PLAN CHECK review.md [{c['id']}]: {c['msg']}" for c in env_checks(txt)]
    if lines:
        lines.append(f"{len(lines)} plan check(s) to answer: fix the plan and put it again, or give the check id "
                     "and why it does not apply in that plan's checks_ok")
    return lines


def _print_item(it: dict) -> None:
    print(json.dumps(it, indent=1, sort_keys=True, default=str))


def _changes_cli(a, ap) -> int:
    day = _day_arg(a.day)
    if a.action == "sync":
        print(json.dumps(registry_sync(day), indent=1))
        return 0
    if a.action == "add":
        if not a.key:
            ap.error("changes add needs a commit sha")
        k = registry_add(a.key, day, a.note)
        if not k:
            print(f"no commit {a.key}")
            return 1
        res = registry_sync(day)
        print(f"registered {k}; {res['resolved']} resolved live")
        return 0
    st = registry_state()
    if a.action == "list":
        horizon = time.time() - 14 * 86400
        rows = sorted(st.values(), key=lambda it: -_f(it.get("live_at") or it.get("ct")))
        for it in rows:
            if not a.all and _f(it.get("live_at") or it.get("ct")) < horizon:
                continue
            rd = (it.get("readouts") or {}).get(str(_horizon(it))) or {}
            call = (rd.get("result") or {}).get("call")
            state = ("skipped" if it.get("skipped") else it.get("verdict") or call
                     or ("live" if it.get("live_at") else "not live"))
            when = et_str(it["live_at"]) if it.get("live_at") else "not live"
            print(f"{it['key']} [{it.get('kind')}/{state}] {when} | {scope_label(it.get('scope'))} | "
                  f"{_one_line(it.get('subject'), 100)}")
        return 0
    k = resolve_key(st, a.key)
    if not k:
        print(f"no change {a.key}")
        return 1
    it = st[k]
    if a.action == "show":
        _print_item(it)
        return 0
    if a.action == "readout":
        sp = _split_day(it)
        if sp is None:
            print(f"{k} is not live yet")
            return 1
        print(json.dumps(change_readout(it.get("scope"), sp, _horizon(it), day, it.get("metric") or "net"),
                         indent=1, default=str))
        return 0
    if a.action == "skip":
        registry_append({"op": "skip", "key": k, "note": a.note or "skipped by hand", "by": a.by,
                         "day": day.isoformat()})
    elif a.action == "verdict":
        if a.verdict not in CHANGE_VERDICTS:
            ap.error("verdict takes " + "|".join(CHANGE_VERDICTS))
        registry_append({"op": "verdict", "key": k, "verdict": a.verdict, "note": a.note, "by": a.by,
                         "day": day.isoformat()})
    elif a.action == "scope":
        raw = {"book": a.book, "series": a.series, "families": [a.family] if a.family else None,
               "groups": [a.group] if a.group else None, "events": a.event, "waves": a.wave,
               "pattern": a.pattern, "basis": a.note or f"set by {a.by}"}
        sc = None
        if any(raw[x] for x in ("book", "series", "families", "groups", "events", "waves", "pattern")):
            sc, why = clean_scope(raw)
            if sc is None:
                ap.error(why)
        eu = usd_day(a.expect_usd_day)
        if a.expect_usd_day is not None and eu is None:
            ap.error("--expect-usd-day must be a finite number ($/day)")
        if sc is None and not a.metric and not a.expect and eu is None:
            ap.error("changes scope needs a scope flag, --metric, --expect or --expect-usd-day")
        registry_append(dict({"op": "scope", "key": k, "scope": sc or it.get("scope"), "metric": a.metric,
                              "expect": a.expect}, **({"expect_usd_day": eu} if eu is not None else {}),
                             by=a.by, day=day.isoformat()))
    print(f"{a.action}: {k}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--day")
    c.add_argument("--bootstrap-days", type=int, default=14)
    c.add_argument("--only", help="comma list of sections (debug)")
    l = sub.add_parser("ledger")
    l.add_argument("action", choices=("list", "show", "due", "stats", "ingest", "decide", "ship", "close",
                                      "recheck"))
    l.add_argument("id", nargs="?")
    l.add_argument("status", nargs="?")
    l.add_argument("--day")
    l.add_argument("--file")
    l.add_argument("--note", default="")
    l.add_argument("--by", default="jack")
    l.add_argument("--ref")
    l.add_argument("--on", help="recheck: the day to look again (YYYY-MM-DD)")
    l.add_argument("--status", dest="status_opt", help="same as the positional status")
    l.add_argument("--all", action="store_true")
    w = sub.add_parser("watch", help="the review's own read-only checks (daily_review/watches.json)")
    w.add_argument("action", choices=("list", "eval", "retire"))
    w.add_argument("id", nargs="?")
    w.add_argument("--day")
    w.add_argument("--note", default="")
    w.add_argument("--all", action="store_true")
    ch = sub.add_parser("changes", help="the change registry (daily_review/changes.jsonl)")
    ch.add_argument("action", choices=("list", "show", "sync", "readout", "add", "scope", "verdict", "skip"))
    ch.add_argument("key", nargs="?")
    ch.add_argument("verdict", nargs="?")
    ch.add_argument("--day")
    ch.add_argument("--note", default="")
    ch.add_argument("--all", action="store_true")
    ch.add_argument("--by", default="jack")
    for f in ("series", "family", "group", "event", "wave", "pattern", "expect"):
        ch.add_argument("--" + f)
    ch.add_argument("--book", action="store_true")
    ch.add_argument("--metric", choices=CHANGE_METRICS)
    ch.add_argument("--expect-usd-day", type=float, help="the change's expected move, net $/day (section 14)")
    pp = sub.add_parser("put", help="write findings.json or review.md from stdin into the day's folder; "
                                    "prints the plan checks on what it wrote")
    pp.add_argument("name", choices=PUT_NAMES)
    pp.add_argument("--day")
    ep = sub.add_parser("evidence", help="the day's evidence pack by section: the index (no KEY), or the "
                                         "sections asked for in pack order (KEY = a number like 6e, or words "
                                         "of a section's name, or head)")
    ep.add_argument("keys", nargs="*")
    ep.add_argument("--day")
    pc = sub.add_parser("plancheck", help="check the day's plans against the code (env lines, floor boosts, "
                                          "sinks and their readers); apply mode runs it before acting")
    pc.add_argument("--day")
    hp = sub.add_parser("hourly", help="fill moat/hourly/ (rewards and resting per series and ET hour) for "
                                       "the day and the days before it (one cycle-log pass, ~45 s, a day)")
    hp.add_argument("--day")
    hp.add_argument("--days", type=int, default=HOURLY_DAYS)
    se = sub.add_parser("series", help="one row an ET day for the series matching --pattern: rewards, trading "
                                       "split into new fills / carry re-marked / carry settled, resting, fills")
    se.add_argument("--pattern", required=True, help="a regex on the ticker's series, e.g. ^KXRT$")
    se.add_argument("--days", type=int, default=7)
    se.add_argument("--day", help="the last ET day (default: yesterday)")
    se.add_argument("--split", help="YYYY-MM-DD: sum the days before it and from it on")
    se.add_argument("--json", action="store_true")
    m = sub.add_parser("measure")
    m.add_argument("--pattern")
    m.add_argument("--family")
    m.add_argument("--split", required=True)
    m.add_argument("--before", type=int, default=7)
    m.add_argument("--after", type=int, default=7)
    m.add_argument("--split-day", choices=MEASURE_SPLIT_DAY, default="auto",
                   help="where the split day counts: auto (after for a scope new that day or an explicit "
                        "00:00, else held out of both windows), after, out; it is always shown on its own")
    mf = sub.add_parser("measure-flag", help="what a flagged class went on to do. program-end: the events section 2b "
                                             "flagged building into a program end, against the rewards a rule gives up")
    mf.add_argument("flag", choices=("program-end",))
    mf.add_argument("--since", default=PROGRAM_END_SINCE, help="the first pack day (YYYY-MM-DD)")
    mf.add_argument("--to", help="the last archived day to count (YYYY-MM-DD); such a read is not kept")
    mf.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.cmd == "collect":
        payout_floor.load(STATUS_DIR)
        day = _day_arg(a.day)
        ev = collect(day, bootstrap_days=a.bootstrap_days,
                     only=[x.strip() for x in a.only.split(",")] if a.only else None)
        d = os.path.join(REVIEW_DIR, day.isoformat())
        print(f"evidence for {day} in {ev['secs']}s -> {os.path.join(d, 'evidence.md')}")
        if ev.get("errors"):
            print("section errors: " + json.dumps(ev["errors"]))
        return 0
    if a.cmd == "put":
        data = sys.stdin.buffer.read().decode("utf-8", "replace")
        day = _day_arg(a.day)
        print("wrote " + put(day, a.name, data))
        try:
            for line in plan_check_lines(day, a.name):
                print(line)
        except Exception as e:      # noqa: BLE001 -- the write stands; say the checks did not run
            print(f"PLAN CHECKS FAILED ({type(e).__name__}: {e}): check the plans by hand")
        return 0
    if a.cmd == "evidence":
        day = _day_arg(a.day)
        p = os.path.join(REVIEW_DIR, day.isoformat(), "evidence.json")
        try:
            with open(p, encoding="utf-8") as f:
                ev = json.load(f)
        except (OSError, ValueError) as e:
            print(f"no evidence pack for {day} ({type(e).__name__}: {e}): run collect --day {day}")
            return 2
        text, unknown = evidence_text(ev, a.keys)
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.flush()
        if unknown:
            print(f"\nno section matches {', '.join(unknown)}: `evidence --day {day}` lists them")
            return 2
        return 0
    if a.cmd == "plancheck":
        day = _day_arg(a.day)
        lines = plan_check_lines(day, "findings.json") + plan_check_lines(day, "review.md")
        print("\n".join(lines) if lines else "no plan checks fired")
        return 0
    if a.cmd == "hourly":
        print(json.dumps(ensure_hourly(_day_arg(a.day), days=a.days, budget=a.days)))
        return 0
    if a.cmd == "series":
        res = series_days(a.pattern, a.days, _day_arg(a.day), a.split)
        print(json.dumps(res, indent=1) if a.json else series_text(res))
        return 0
    if a.cmd == "measure":
        if not a.pattern and not a.family:
            ap.error("measure needs --pattern or --family")
        print(json.dumps(measure(a.pattern, a.family, a.split, a.before, a.after, a.split_day), indent=1))
        return 0
    if a.cmd == "measure-flag":
        res = program_end_builds(a.since, a.to)
        if a.to is None and a.since == PROGRAM_END_SINCE and res["rows"]:
            save_program_end_builds(res)
        print(json.dumps(res, indent=1) if a.json else program_end_text(res))
        return 0
    if a.cmd == "watch":
        if a.action == "list":
            for x in load_watches():
                if x.get("retired") and not a.all:
                    continue
                print(f"{x['id']} [{x.get('type')}/{x.get('severity')}{'/retired ' + x['retired'] if x.get('retired') else ''}] "
                      f"{x.get('title')} (added {x.get('added')}; {_watch_spec(x)})")
            return 0
        if a.action == "eval":       # prints only; the daily collect records the history
            print(json.dumps(eval_watches(_day_arg(a.day), record=False), indent=1, default=str))
            return 0
        if not a.id:
            ap.error("watch retire needs an id")
        res = watches_ingest(_day_arg(a.day), [], [{"id": a.id, "note": a.note}])
        print(json.dumps(res))
        return 0 if res["retired"] else 1
    if a.cmd == "changes":
        return _changes_cli(a, ap)
    # ledger
    if a.action == "list":
        for iid, it in sorted(ledger_state().items()):
            if not a.all and it.get("status") in TERMINAL:
                continue
            print(f"{iid} [{it.get('status')}/{it.get('severity')}/{it.get('kind')}] {it.get('title')} "
                  f"(seen {len(it.get('seen_days') or [])}d, fp {it.get('fingerprint')})")
        return 0
    if a.action == "show":
        it = ledger_state().get(a.id or "")
        if not it:
            print(f"no item {a.id}")
            return 1
        _print_item(it)
        return 0
    if a.action == "due":
        print(json.dumps(ledger_due(_day_arg(a.day)), indent=1))
        return 0
    if a.action == "stats":
        print(json.dumps(ledger_stats(), indent=1))
        return 0
    if a.action == "ingest":
        res = ledger_ingest(_day_arg(a.day), a.file)
        print(json.dumps({k: v for k, v in res.items() if k != "ids"}, indent=1))
        print("ids: " + json.dumps(res["ids"]))
        return 0
    items = ledger_state()
    if not a.id or a.id not in items:
        print(f"no item {a.id}")
        return 1
    a.status = a.status_opt or a.status
    if a.action == "decide":
        if a.status not in ("approved", "rejected", "deferred"):
            ap.error("decide takes approved|rejected|deferred")
        ledger_append({"op": "decide", "id": a.id, "status": a.status, "by": a.by, "note": a.note})
    elif a.action == "ship":
        if not a.ref:
            ap.error("ship needs --ref <commit>")
        ledger_append({"op": "ship", "id": a.id, "ref": a.ref, "by": a.by, "note": a.note,
                       "at": _now_iso()})
    elif a.action == "close":
        st = a.status if a.status in TERMINAL else "closed"
        ledger_append({"op": "close", "id": a.id, "status": st, "note": a.note})
    elif a.action == "recheck":
        on = _iso_day(a.on)
        if not on:
            ap.error("recheck needs --on YYYY-MM-DD")
        ledger_append({"op": "update", "id": a.id, "fields": {"recheck_on": on}, "note": a.note})
    _print_item(ledger_state()[a.id])
    return 0


if __name__ == "__main__":
    sys.exit(main())
