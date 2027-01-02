#!/usr/bin/env python3
r"""imm_dashboard.py -- the IMM command center: one self-contained HTML page
that answers "how did the book do, what is driving it, where is the risk and
what is left on the table", with every number drillable down to the market.

Jack 2026-09-28: "build a daily command-center type dashboard for IMM showing
how much modeled earnings in the day, trading P&L change in the day, net
impact, positions with the largest moves, quoting across different event
families and events, new events launched, flagging promising new events that
launched and aren't quoted, markets halted etc. ... help me understand
performance at an eye's glance, opportunities and risk, and also let me go
deep to triage exactly what's driving the performance."

WHAT EACH HEADLINE NUMBER IS (the page repeats these next to the numbers):

  Modeled rewards   the bot's own reward estimator integrated over the window:
                    est_frac x pool_per_day over each gap between consecutive
                    full cycles in cycle_log_*.csv, gaps capped at 900 s --
                    exactly imm_reward_recon._scan_cycle_log, bucketed by UTC
                    hour. A MODEL, before Kalshi's $1-per-market-per-period
                    floor; credits land 1-2 days after a period ends and are
                    shown separately from reward_credits.csv (the ledger).
  Trading P&L       MARK-TO-MARKET on the bot's own book: realized in the
                    window (the realized_*.jsonl deltas: closing fills and
                    settlements booked at 0/100 -- scalar at its settlement
                    value and void at cost since 2026-09-29) plus the change
                    in unrealized (sum of pos x (mark - avg) over the
                    marks_*.jsonl 5-minute snapshots at the window's two
                    edges), plus the exits the bot does not book itself
                    (build_exits): scalar settlements it logged as
                    "manual_offset" before 2026-09-29 and positions that leave
                    its book with no record, valued at Kalshi's settlement price;
                    only an exit Kalshi has not settled is a transfer out at
                    its last mark. A lot the bot dropped on a bad read and
                    booked back is a transfer out and the same one back in,
                    both at the mark it left at (TAKE_BACK_DAYS). Open
                    positions are valued at Kalshi's last trade; the same
                    P&L at the middle of the book is shown beside it
                    (mid_gap). Audited 2026-09-29 against a replay of
                    Kalshi's own fills and settlement results: equal to the
                    cent on 9/16, 9/22, 9/27, 9/28, 9/29 and the 7-day window.
  Net               modeled rewards + trading P&L.

The DRIVERS view splits trading P&L exactly into the window's own fills and
the inventory carried in (re-marked, or settled by Kalshi); marks out maker
fills at the fill (edge vs the arrival book's mid), 5m, 30m, 4h and to date;
and nets each event's worst case to settlement across its strikes or
exclusive names (IMM_DASHBOARD.md, "Drivers").

Days are ET calendar days (midnight to midnight). The bot's own halt/carry
counters roll at 5am CT; the page shows those beside the daily-loss meter.

SOURCES (all read-only): run-logs/incentive-mm/ -- imm_state.json,
status_incentive_mm.json, cycle_log_*.csv, marks_*, realized_*, fills_*,
settlements_*, guard_skips_*, toxic_halts_*, selection_snapshot_* (the
latest hourly block), reward_credits.csv, reward_calibration.json,
config_history_* (with `git log` for the deploys' subjects). With the API on
(default), also Kalshi's incentive-program feed (new events), the 7:20
quote-gaps estimator (imm_quote_gaps.classify_and_estimate: what unquoted
events would earn), cached for API_TTL minutes, imm_unquoted.score_all (the unquoted series scored for
adding, with the weekly email's calls; UNQUOTED_TTL_MIN), and market /
event records (strike structure, value now;
cached, a bounded number of reads per build). Every
Kalshi read goes through the same code the morning emails use; nothing here
places, amends or cancels anything, and nothing writes outside DASH_DIR.

PERFORMANCE: completed UTC-day sink files are parsed once and cached
(DASH_DIR/cache, keyed on size:mtime); the live day's files are re-parsed each
run. A cold start parses every file in the history window (a few minutes);
a warm run takes seconds plus any API refresh.

USAGE:
  python imm_dashboard.py              # build DASH_DIR/imm_dashboard.html
  python imm_dashboard.py --open       # ... and open it in the browser
  python imm_dashboard.py --no-api     # local sinks only, no Kalshi reads
  python imm_dashboard.py --api-refresh  # ignore the API cache TTL
  python imm_dashboard.py --backfill-archive  # once: save the days before the history (since inception)
  python imm_dashboard.py --fill-day-mid      # once: the mid-price gap of the days before the history
Output lines are ASCII (the IMM task consoles are cp1252).
"""

import argparse
import bisect
import csv
import glob
import hashlib
import html as _html
import io
import json
import math
import os
import pickle
import re
import statistics
import subprocess
import sys
import threading
import time
import traceback
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

# Day files older than 35 days are gzip-compressed in place by
# imm_log_retention.py (R-261124-03): day_files lists both forms and the
# readers below open either, so a backfill still sees the old days.
import imm_logfiles

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
    CT = ZoneInfo("America/Chicago")
except Exception:                               # pragma: no cover
    ET = timezone(timedelta(hours=-4))
    CT = timezone(timedelta(hours=-5))

try:        # a title with a non-cp1252 glyph must never kill a scheduled run
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:                               # pragma: no cover
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get(
    "IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")
DASH_DIR = os.environ.get("IMM_DASH_DIR", os.path.join(STATUS_DIR, "dashboard"))
CACHE_DIR = os.path.join(DASH_DIR, "cache")
OUT_HTML = os.path.join(DASH_DIR, "imm_dashboard.html")
TEMPLATE_PATH = os.path.join(HERE, "imm_dashboard_template.html")
LAUNCHER_PATH = os.path.join(HERE, "run_incentive_mm.ps1")

MAX_DT = 900.0            # cycle-gap cap: the reward estimator's convention
HISTORY_DAYS = int(os.environ.get("IMM_DASH_HISTORY_DAYS", "30"))
DETAIL_DAYS = 8           # per-market hourly detail kept this far back
# SINCE INCEPTION (Jack 2026-11-23: "also add a since inception"; 11/24: "yes
# do it overnight"): every full ET day's per-market rows (daily_markets) go to
# the day archive -- rewritten while the history still holds the day, then
# left alone -- and the "all" window is the archived days before the 30-day
# window plus the 30-day window. The days older than the history were filled
# once by --backfill-archive, BACKFILL_CHUNK_DAYS of logs at a time.
DAY_ARCHIVE_DIR = os.environ.get("IMM_DASH_DAY_ARCHIVE") or None   # None: CACHE_DIR/day_archive
DAY_FILES_LAST = None     # the backfill reads the sinks only through this UTC day
INC_CACHE = "inception_sum.pkl"
# {iso: [size, mtime_ns, sha1 of the content]} of each day file archive_days
# last wrote or read back, in CACHE_DIR: an unchanged day is confirmed from
# the file's size and time, not by reading it again (~1 s a build)
ARCHIVE_INDEX = "day_archive_index.json"
# the sums kept per market over the archived days ("rest_s" = resting $ x seconds)
INC_SUM = ("rew", "pnl", "real", "du", "xfer", "fills", "cts", "usd", "mk", "mk_n", "mk_cts",
           "rest_s", "fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts", "mt", "mt_cts")
# a market only the archive still holds goes on the page compact, in this order
INC_ROW = ("rew", "pnl", "real", "du", "fills", "cts", "usd", "mk", "mk_n", "mk_cts", "rest",
           "fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts", "mt", "mt_cts", "xfer", "settled")
BACKFILL_CHUNK_DAYS = int(os.environ.get("IMM_DASH_BACKFILL_CHUNK_DAYS", "5"))
BACKFILL_MIN_COMMIT_GB = 4.0   # wait (then stop) while the machine has less commit left
API_TTL_MIN = float(os.environ.get("IMM_DASH_API_TTL_MIN", "60"))
PROGRAMS_TTL_MIN = float(os.environ.get("IMM_DASH_PROGRAMS_TTL_MIN", "30"))
# The whole account on the Health tab (Jack 2026-10-29: "also show a small
# view of total account value, and net from crypto, weather, and other
# (similar to the daily portfolio digest email)"): a live read each build
# (account_now, ~55 Kalshi reads), beside the days the 7am email keeps
ACCOUNT_TTL_MIN = float(os.environ.get("IMM_DASH_ACCOUNT_TTL_MIN", "8"))
DAY_BY_BOT_FILE = os.path.join("..", "portfolio-digest", "day_by_bot.json")  # under STATUS_DIR
# The Cash section's chart (imm_cash; Jack 2026-11-14: "a time series
# chart view of cash balance and how it's changing throughout the day"): the
# 7am email's snapshots live here, the live readings in DASH_DIR
PF_SNAPSHOT_DIR = os.environ.get("IMM_DASH_PF_DIR", r"C:\Users\jackd\Documents\KL\portfolio_daily")
ACCOUNT_EMAIL_DAYS = 7
HEARTBEAT_STALE_MIN = 30
MARKOUT_SECS = 1800       # fill mark-out horizon (the toxic backtest's 30m)
MARKOUT_MAX_LAG = 900     # the mark used must land within 15 min of it
# every snapshot horizon a fill is marked out at: (key, seconds after the fill,
# how late the first snapshot at/after it may land). "mk" is the 30-minute one
# the page has always shown; the 5-minute snapshots make "m5" a 5-10 min read.
# Edge at the fill (vs the book's mid one cycle before it) and "to date" (vs
# the market's value now, or its settlement) bracket them.
MARKOUT_HORIZONS = (("m5", 300, 300), ("mk", MARKOUT_SECS, MARKOUT_MAX_LAG),
                    ("m4", 4 * 3600, 900))
MARKOUT_FINAL_AFTER = 36 * 3600   # a query older than this with no mark never gets one
EDGE_MAX_SPREAD = 50              # an arrival book this wide has no mid (incentive_mm MARK_WIDE_SPREAD_CENTS)
MARKET_NOW_TTL = 1800             # re-read an unsettled market's touch every 30 min
MARKET_READ_BUDGET = 1500         # tickers per build for market records (50 per call)
EVENT_READ_BUDGET = 60            # GET /events/{e} per build (exclusivity of word/name events)
# Kalshi's series records for family_of (series_meta): one GET /series lists
# every series (~15k in ~3 s); re-read daily, or hourly while a series on the
# page is missing from the cache (a new launch)
SERIES_META_TTL_H = float(os.environ.get("IMM_DASH_SERIES_META_TTL_H", "24"))
SERIES_META_MISS_H = 1.0
FAMILY_CURVE_STEP = 3600          # per-family sparklines: hourly points
NUMERIC_STRIKES = frozenset(("greater", "greater_or_equal", "less", "less_or_equal", "between"))
PROMISING_EST = float(os.environ.get("IMM_DASH_PROMISING_EST", "3.0"))
PROMISING_LEFT = float(os.environ.get("IMM_DASH_PROMISING_LEFT", "500"))
# PROMISING UNQUOTED SERIES (Jack 2026-11-01: "also in the command center
# dashboard, make sure the 'promising' unquoted markets section is built out
# and would include any promising ones"): every "not in allowlist" series of
# the gap list, scored by imm_unquoted -- the weekly email's scorer and calls
# -- every UNQUOTED_TTL_MIN, with at most UNQUOTED_MAX_BOOKS book reads and
# UNQUOTED_TAPE_SERIES new tapes a pass (the weekly email reads the rest;
# both keep the tapes in CACHE_DIR).
UNQUOTED_TTL_MIN = float(os.environ.get("IMM_DASH_UNQUOTED_TTL_MIN", "180"))
# The "worth adding" alert's bar (Jack 2026-12-28: "Build all", to "it fires
# at $1/day; the review's bar for an enrolment is $5/day over 90 days"). The
# Opportunities table keeps every promising series; the alert names only those
# whose x1 over the next 90 days' listed pool (imm_unquoted.price_90d, the
# review's own figure, MODELLED) clears this. 0 = the old rule (every
# promising series). IMM_DASH_UNQUOTED_90D=0 skips the 90-day read (Kalshi's
# 90 MB program list, once per scan): a series with no 90-day figure stays
# in the alert at today's figure, marked "90 days not read".
UNQUOTED_ALERT_90D = float(os.environ.get("IMM_DASH_UNQUOTED_ALERT_90D", "5.0"))
UNQUOTED_90D = os.environ.get("IMM_DASH_UNQUOTED_90D", "1").strip() != "0"
# "At this hour" on the Net card: this many ET days before today, each read
# from its own midnight to the same time of day (Jack 2026-12-28: "Build
# all", to "compare with the 7-day median at this hour; one day is noise").
SAME_TIME_DAYS = 7
SAME_TIME_SNAP_S = 1800.0             # a day counts when a 5-minute snapshot is this near both its ends
# the Events section (Jack 2026-11-14: "add a section of running events quoted
# chronologically by recency, and upcoming events that expect to be quoted"):
# a run of quoting survives this many idle hours (the Thursday pause is 2)
RUN_GAP_HOURS = int(os.environ.get("IMM_DASH_RUN_GAP_HOURS", "3"))
# imm_upcoming's assessment (the morning email's "Upcoming programs"), re-read
UPCOMING_TTL_MIN = float(os.environ.get("IMM_DASH_UPCOMING_TTL_MIN", "30"))
# (11/01: the series whose call can turn on the estimate needed 234 of the
# 977 quotable books; the owned / live / insider ones read last, if at all)
UNQUOTED_MAX_BOOKS = int(os.environ.get("IMM_DASH_UNQUOTED_MAX_BOOKS", "300"))
UNQUOTED_TAPE_SERIES = int(os.environ.get("IMM_DASH_UNQUOTED_TAPE_SERIES", "4"))
TITLE_BUDGET = int(os.environ.get("IMM_DASH_TITLE_BUDGET", "80"))
PAD_BID, PAD_ASK = 1, 99  # incentive_mm PAD_BID_CENTS / PAD_ASK_CENTS
CACHE_VERSION = 5
# Positions are valued at Kalshi's last trade (the marks rows' last_cents)
# from this instant on (Jack 2026-11-09: "if kalshi uses last-traded then
# conform to last-traded"). Rows before it are valued at the bot's mark even
# when they carry last_cents: the 10/29 deploy (dfef40f, reverted 79ee763
# the same night) wrote them 02:18-02:31Z 10/30 only.
LAST_TRADE_FROM = datetime(2026, 11, 9, tzinfo=timezone.utc).timestamp()
DAY_CURVE_STEP = 900              # per-day intraday curves at 15-minute steps
# the Movers section's own short windows (Jack 2026-10-16: "in 'Movers' section
# ... i should be able to select in last 15min, last 30min, last hour, last 3
# hours, last day"): (key, minutes, label). Each runs between two 5-minute
# position snapshots -- from the one nearest its length before the newest, to
# the newest -- with the rewards of the cycles in between; "last day" is the
# 24h window. Per-cycle rewards and every snapshot are kept FINE_SPAN back.
SHORT_WINDOWS = (("m15", 15, "Last 15 min"), ("m30", 30, "Last 30 min"),
                 ("h1", 60, "Last hour"), ("h3", 180, "Last 3 hours"))
FINE_SPAN = 3.5 * 3600
SHORT_SNAP_STALE = 900            # no snapshot this recent: the windows end now, P&L n/a
# per-market day arrays on the page: D.days[day].m[ticker] = [...] in this order.
# "cr" / "cs" split trading P&L: the start-of-day position re-marked (cr) or
# settled (cs); the rest is the day's own fills. "fx" is 0 for a market with
# no maker fills, else [edge $, edge cts, m5 $, m5 cts, m4 $, m4 cts, to-date $,
# to-date cts] -- the multi-horizon mark-outs (the 30-minute one is mk).
DAY_FIELDS = ("rew", "pnl", "real", "du", "xfer", "fills", "cts", "usd", "mk", "mk_n",
              "mk_cts", "rest", "pos0", "pos1", "mk0", "mk1", "settled", "cr", "cs", "fx")
FX_KEYS = ("fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts", "mt", "mt_cts")
VANISH_REAPPEAR_SECS = 6 * 3600   # a position back within this long was only a blip
EXIT_RESULTS_TTL = 3600           # re-ask Kalshi about an unsettled exit hourly
# A LOT THE BOT BOOKED BACK (Jack 2027-01-01: "Do 2"). A bad positions read can
# drop a lot from the bot's book (a "manual_offset" row), and the bot books it
# back once Kalshi shows it never left (incentive_mm._take_back, 876c0c1). The
# drop is an exit at its last mark; with no entry for the return, all the lot
# had lost (or made) since it was bought read as a loss (or a gain) of the day
# it came back: -$141.78 on one market on 2027-01-01. The return is booked as
# the drop's mirror, so only what the price did in between is left
# (Builder.build_exits). Off: IMM_DASH_RETURNS=0.
TAKE_BACK_DAYS = 8                # the bot's POS_TAKEBACK_DAYS (7) and a day
TAKE_BACK_CHUNK = 8_000_000       # bytes of the bot's log read at a time
TAKE_BACK_KEY = b"own-book take-back: "
TAKE_BACK_RX = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)Z \[[^\]]*\] own-book take-back: (\S+) own .*?; "
                          r"the ([+-][\d.]+) @ ([\d.]+)c dropped ")
LOT_TOL = 0.02                    # contracts: the log prints a lot to 0.01
# THE MIDDLE BESIDE THE LAST TRADE (Jack 2027-01-01: "Do 2"). A position is
# valued at Kalshi's last trade, as Kalshi values the account; one small trade
# in a thin market moves that by hundreds of dollars with the book unmoved. The
# day's P&L is shown at the bot's own marks too (the middle of the book, or the
# last trade kept inside a one-sided or very wide one). Off: IMM_DASH_MID=0.
# A completed marks file cached before those totals were kept is read once
# more for them (mid_rows), the newest first, this many a build.
MID_FILES_PER_BUILD = 1
# {iso ET day: $ to add to that day's trading P&L to have it at the middle}, in
# CACHE_DIR. "Since inception" adds the days before the 30-day window up from it
# (Jack 2027-01-01: "Yes", to giving that window the mid-price figure the others
# have): each build saves the days it knows, and --fill-day-mid worked out once
# the ones already older than the history.
DAY_MID = "day_mid.json"

# Guards that mean "something went wrong / risk stood us down" rather than a
# structural reason (band, cutoff, qualify). Names from IMM_LOGGING.md.
RISK_GUARDS = frozenset((
    "event_fill_tripwire", "scan_fill_tripwire", "fill_burst", "blind",
    "event_depth_trip", "event_depth_hold", "one_sided_breaker",
    "scan_mid_tripwire", "move_breaker", "crossed", "breaker_cooldown",
    "toxic_halt"))

# Morning lineup: (label, marker prefix or None, task log, scheduled ET time,
# scheduled task or None); marker and log are relative to STATUS_DIR. The IMM
# digest ships inside the 7:00 portfolio email since 2026-10-02, so its row
# watches that email.
#
# A JOB WHOSE TASK IS DISABLED IS NOT LATE (Jack 2026-12-28: "Do all", to
# "remove the false alerts"). Three rows read "did not send today" in red every
# day: the new-programs and opportunistic emails (tasks disabled, last sent
# 11/27) and the quotes-and-overrides email (disabled, last sent 10/11). A row
# that names its task now reads the task's state (task_states: one schtasks
# call a build): Disabled = the row says so with its last send, and no alert.
# A state that cannot be read changes nothing: the row alerts as before.
# IMM_DASH_TASK_STATES=0 skips the read. The toxic-halts email was retired on
# 2026-12-28 (R-261227-06): its task still runs, builds its store and writes
# the day marker this row reads, so the row is the run's.
#
# 2026-12-28 (Jack: "Build all", to "the 04:30 daily review and the 07:50
# rewards pull are not rows"): both join. A marker with {prev} or {day} in it
# is a path of its own (the review's is daily_review/<the day reviewed>/
# sent.marker, the day reviewed being yesterday's), as is such a log.
LINEUP = (
    ("Daily review email", os.path.join("daily_review", "{prev}", "sent"),
     os.path.join("daily_review", "{prev}", "run.log"), "06:45", "KL imm daily-review"),
    ("Earnings overrides", None, "overrides_last_runs.json", "06:45", "KL imm earnings-overrides"),
    ("New programs email", "imm_new_programs_sent", "new-programs-task.log", "06:45", "KL imm new-programs"),
    ("Portfolio + IMM digest", os.path.join("..", "portfolio-digest", "digest_sent"),
     os.path.join("..", "portfolio-digest", "digest-task.log"), "07:00", None),
    ("Toxic-halts run (its email retired 12/28)", "imm_toxic_halts_sent", "toxic-halts-task.log", "07:15",
     "KL imm toxic-halts"),
    ("Quotes & overrides", "imm_quote_gaps_sent", "quote-gaps-task.log", "07:20", "KL imm quote-gaps"),
    ("Opportunistic email", "opportunistic_imm_sent", "opportunistic-task.log", "07:25", "KL imm opportunistic"),
    ("Rewards pull from Kalshi", None, "reward-recon-task.log", "07:50", "KL imm program-history"),
)
_DAY_RE = re.compile(r"\d{4}-\d\d-\d\d")
TASK_STATES_ON = os.environ.get("IMM_DASH_TASK_STATES", "1").strip() != "0"


def task_states(run=None) -> dict:
    """{task name: its Task Scheduler state ("Ready", "Running", "Disabled")}
    from one `schtasks /query`; {} when off or when it cannot be read."""
    if not TASK_STATES_ON:
        return {}
    try:
        r = (run or subprocess.run)(["schtasks", "/query", "/fo", "csv", "/nh"], capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=30)
        rows = list(csv.reader(io.StringIO(r.stdout or "")))
    except (OSError, ValueError, csv.Error, subprocess.SubprocessError) as e:
        log(f"! task states not read ({type(e).__name__}): the lineup alerts as before")
        return {}
    return {row[0].lstrip("\\"): row[2].strip() for row in rows if len(row) >= 3 and row[0].startswith("\\")}


def lineup_rows(now: float, states: dict = None) -> list:
    """The Health table's job lineup: one row a LINEUP job, {"label", "at",
    "ok" (today's marker is there; None for a job with no marker), "ever",
    "off" (its task is disabled), "last" (its newest send, when off),
    "log_mtime", "note" (the last error line of its log, when not sent)}."""
    states = task_states() if states is None else states
    day = datetime.fromtimestamp(now, ET).date()
    today, prev = day.isoformat(), (day - timedelta(days=1)).isoformat()
    lineup = []
    for label, marker, logname, at, task in LINEUP:
        row = {"label": label, "at": at, "ok": None, "note": ""}
        if task and states.get(task) == "Disabled":
            row["off"] = True               # nothing was due: no "did not send today"
        if marker:
            own = "{" in marker             # a path of its own, not <marker>_<day>.marker
            one = marker.format(day=today, prev=prev) + ".marker" if own else f"{marker}_{today}.marker"
            every = marker.format(day="*", prev="*") + ".marker" if own else f"{marker}_*.marker"
            row["ok"] = os.path.exists(os.path.join(STATUS_DIR, one))
            # a job that has never sent (just registered) is not a failure
            sent = glob.glob(os.path.join(STATUS_DIR, every))
            row["ever"] = bool(sent)
            days = [m[-1] for m in (_DAY_RE.findall(p[len(STATUS_DIR):]) for p in sent) if m]
            if row.get("off") and days:
                row["last"] = max(days)
        logname = logname.format(day=today, prev=prev)
        logp = os.path.join(STATUS_DIR, logname)
        try:
            row["log_mtime"] = os.path.getmtime(logp)
            if logname.endswith(".log"):
                with open(logp, "rb") as f:
                    f.seek(max(0, os.path.getsize(logp) - 4000))
                    tail = f.read().decode("utf-8", "replace")
                errs = [ln for ln in tail.splitlines() if re.search(
                    r"Error|Traceback|Exception", ln)]
                if errs and not row["ok"] and not row.get("off"):
                    row["note"] = errs[-1].strip()[:160]
        except OSError:
            row["log_mtime"] = None
        lineup.append(row)
    return lineup


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} [DASH] {msg}",
          flush=True)


def price_launches_90d(groups_by_window: dict, now: float) -> int:
    """Each promising new launch's "g_est_90d": its estimate over the next 90
    days' listed pool, as imm_unquoted.price_90d prices an unquoted series
    (MODELLED). Jack 2026-12-28: "1-5", to "the new-launches alert still fires
    on today's $/day": a launch is often a listing boost, and the alert's bar
    (UNQUOTED_ALERT_90D) is the review's for an enrolment. A launch the read
    fails on keeps g_est_90d None and stays in the alert at today's figure.
    Returns how many were priced. IMM_DASH_UNQUOTED_90D=0 skips it."""
    prom = {}
    for groups in (groups_by_window or {}).values():
        for g in groups:
            if g.get("flag") == "promising":
                prom.setdefault(g["ser"], []).append(g)
    if not prom or not UNQUOTED_90D:
        return 0
    shims = [{"series": ser, "pool": max(g.get("pool") or 0.0 for g in gs), "end": max(g.get("end") or 0.0 for g in gs),
              "x1": max(g.get("g_est") or 0.0 for g in gs)} for ser, gs in prom.items()]
    try:
        import imm_unquoted as iu
        iu.price_90d(shims, STATUS_DIR, now)
    except Exception as e:  # noqa: BLE001 -- the alert keeps today's figure
        log(f"new launches not priced over 90 days ({type(e).__name__}: {e})")
        return 0
    n = 0
    for s in shims:
        v = s.get("x1_90d")
        n += v is not None
        for g in prom[s["series"]]:
            g["g_est_90d"] = v
    return n


def payout_floor_now(now: float) -> dict:
    """{"usd": the least a period that starts now must reach to be paid, "from":
    when the $0.01 rule takes effect (epoch) or None, "text"} from the bot's own
    switch file (payout_floor.py; set only on Kalshi's notice), so the page's
    wording about "the $1 floor" follows the rule in force (Jack 2026-12-28:
    "Build all"). The $1.00 rule when the switch cannot be read."""
    try:
        import payout_floor as pf
        pf.load(STATUS_DIR)
        at = datetime.fromtimestamp(now, timezone.utc)
        sw = pf.current()
        return {"usd": pf.floor_of(at, at=at), "from": sw.effective.timestamp() if sw else None,
                "text": pf.describe()}
    except Exception as e:                      # noqa: BLE001
        log(f"payout floor not read ({type(e).__name__}: {e})")
        return {"usd": 1.0, "from": None, "text": ""}


def entry_bar_labels(rows) -> dict:
    """{ticker: label} for the rows the bot held at `payout_floor`, naming the bar each
    one faced (Jack 2027-01-01: "why payout floor still? I thought that ended"). Since
    Kalshi's minimum went to $0.01 those are the bot's OWN bars for a new market: a rate
    a day, or, for the fixed half of the events compared with it, the old bar a period.
    Read off the scoring rows themselves, so the page says what the bot did: a row of that
    half is on the day bar once its own `floor_bar` is the rate x its days left (the test
    over, or ended early: Jack 2027-01-01, "set the test half to .1 too")."""
    day, period, old = {}, {}, {}
    until = rate_now = None
    try:
        import payout_floor as pf
        pf.load(STATUS_DIR)
        sw = pf.current()
        until = sw.effective + timedelta(days=sw.split_days) if sw and sw.split_days > 0 else None
        rate_now = sw.bar if sw else None
    except Exception as e:                      # noqa: BLE001
        log(f"payout floor not read ({type(e).__name__}: {e})")
    for r in rows:
        if r.get("decision") != "payout_floor":
            continue
        t, half, bar, q = r.get("ticker") or "", r.get("payout_bar_half"), _f(r.get("floor_bar")), _f(r.get("qdays"))
        if half is None:
            old[t] = bar
        elif half == "new" or (rate_now is not None and abs(bar - max(rate_now * q, 0.01)) < 0.005):
            day[t] = bar / q if q > 0 else 0.0
        else:
            period[t] = bar
    out = {t: "below Kalshi's $1 payout minimum" for t in old}
    if day:                     # one rate for all: a short period's own is rounding noise
        rate = Counter(round(v, 2) for v in day.values()).most_common(1)[0][0]
        out.update({t: f"below our ${rate:.2f} a day bar" for t in day})
    tail = f" (test half, to {until:%b} {until.day})" if until is not None else ""
    out.update({t: f"below our old ${v:.2f} a period bar{tail}" for t, v in period.items()})
    return out


def _f(v, default=0.0) -> float:
    try:
        if v is None or v == "":
            return default
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def event_of(ticker: str) -> str:
    """incentive_mm's rule (IncentiveMarketMaker._event_of)."""
    return ticker.rsplit("-", 1)[0]


def series_of(ticker: str) -> str:
    return ticker.split("-", 1)[0]


def iso_ts(s) -> float:
    """ISO-8601 (with offset or Z) -> epoch seconds; 0.0 on junk."""
    if isinstance(s, (int, float)):
        return float(s)
    if not s:
        return 0.0
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


# The bot rewrites imm_state.json and its status file every ~11 s (tmp ->
# os.replace). On Windows a read that holds the file makes that swap fail:
# its "! state save failed: [WinError 5] Access is denied" lines land at this
# task's :x5:56 starts. A read landing inside the swap fails here instead, and
# would build the page from an empty state. Jack 2026-10-22: "1" = read the
# bytes and close BEFORE the parse (the file is held for the read alone, not
# a 4 MB json parse), and retry a locked file before falling back.
LOAD_TRIES = 5
LOAD_RETRY_SECS = 0.2

# The page's own tmp -> os.replace swap fails on Windows ([WinError 5]) while
# any reader holds imm_dashboard.html: a browser on the file:// page,
# imm_pocket.py, the tailnet server imm_dashboard_serve.py (Jack 2026-11-28:
# "set up the Tailscale route"). Each holds it for well under a second, so the
# swap retries before the build is lost.
SWAP_TRIES = 10
SWAP_RETRY_SECS = 0.3


def replace_retry(tmp: str, dst: str, tries: int = SWAP_TRIES, wait: float = SWAP_RETRY_SECS) -> int:
    """os.replace(tmp, dst), retried while a reader holds dst; returns the
    number of retries it took (0 = first try)."""
    for attempt in range(tries):
        try:
            os.replace(tmp, dst)
            return attempt
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait)
    return tries


def load_json(path: str, default=None):
    for attempt in range(LOAD_TRIES):
        try:
            with open(path, "rb") as f:
                raw = f.read()
            return json.loads(raw.decode("utf-8"))
        except PermissionError as e:
            if attempt < LOAD_TRIES - 1:
                time.sleep(LOAD_RETRY_SECS)
                continue
            log(f"! {os.path.basename(path)} still locked after {LOAD_TRIES} reads "
                f"({e}); using the default")
        except (OSError, ValueError):
            pass
        break
    return {} if default is None else default


def fx_array(v: dict):
    """A day row's multi-horizon mark-out block in FX_KEYS order, or 0 for a
    market with no maker fill that day (keeps the page small)."""
    if not (v.get("fe_cts") or v.get("m5_cts") or v.get("m4_cts") or v.get("mt_cts")):
        return 0
    return [round(v.get(k, 0.0), 1 if k.endswith("_cts") else 3) for k in FX_KEYS]


# ----------------------------------------------------------------------------
# Families: imm_families.py since 2026-12-28 (family_of and every list and
# helper it reads). The bot loads that file for its family side leans and
# restarts when a module it loaded changes, so while the rules lived here every
# edit of this page builder restarted the live bot. Every name comes back
# below: dash.family_of, dash.series_meta ... read as before. The rules look
# up STATUS_DIR / CACHE_DIR / _imm_mod / load_json in THIS module while it is
# loaded (FAMILY_HOST), so a test that points them elsewhere still rules.
# ----------------------------------------------------------------------------
FAMILY_HOST = True
_imm_mod = None      # set by _import_imm() when incentive_mm is importable
from imm_families import (  # noqa: E402,F401
    ELECTION_EXTRA_FILE, SERIES_META_CACHE, _AGRI_RE, _AWARDS_PREFIX, _CARBON_ARC_SUFFIX,
    _CATEGORY_FAMILY, _COLLECTIBLES, _COMPANY_TAGS, _CO_RE, _C_AWARDS, _C_COMMODITY, _C_COMPANY,
    _C_CRYPTO, _C_ECON, _C_ENERGY, _C_HEALTH, _C_POLITICS, _C_SHIPPING, _C_SPORTS, _C_TECH,
    _C_TRAVEL, _C_WEATHER, _ECON_TAG_GROUPS, _ELECTION_EXACT, _ELECTION_EXCLUDE, _ELECTION_PATTERNS,
    _EXIT_POLL_RE, _FOOD, _FOOD_PREFIX, _HEALTH_WORDS, _KPI, _METAL_TAGS, _POLICY_EXACT,
    _POLITICS_PREFIX, _POLITICS_WORDS, _SPORTS_LADDER_RE, _SPORTS_PREFIX, _STATE_LEGISLATURES,
    _TREASURY_PREFIX, _TREASURY_RE, _VERCEL_RE, _ai_group, _category_place, _election_extra_memo,
    _election_group, _file_memo, _series_meta_memo, election_excluded, election_extra_series,
    election_series, family_of, series_meta,)


# ----------------------------------------------------------------------------
# Fills through the day (Jack 2026-10-03: "add a section that shows me a
# timeseries of fills throughout the day, and any relevant info so i can
# understand the shape of fills throughout the day")
# ----------------------------------------------------------------------------

# The size multipliers come from the bot's CURRENT schedule. The 0-9 ET x2
# quiet window it describes started 2026-09-12 (3-7am x2 before), so earlier
# days carry no multiplier rather than a wrong one.
FILL_DAY_MULT_FROM = datetime(2026, 9, 12).date()


def long_dated_hour_mults(imm, et_day) -> list:
    """The size multiplier a long-dated market carried in each ET hour of
    `et_day` (a date): the global quiet window, else the evening window, times
    the Saturday multiplier -- incentive_mm._hour_window_mult x
    saturday_size_mult for a series no per-series window, daily class or
    exclusion touches. 24 floats."""
    g = imm.global_hour_mults(et_day) or {}
    ev = imm.evening_hour_mults(et_day) or {}
    sat = 1.0
    if et_day.weekday() == 5 and imm.SAT_SIZE_MULT > 0 and imm.SAT_SIZE_MULT != 1.0:
        sat = imm.gated_sat_mult(et_day) or imm.SAT_SIZE_MULT
    return [round((g[h] if h in g else ev.get(h, 1.0)) * sat, 2) for h in range(24)]


# Each series' size now, for the portfolio email's DOUBLE DOWN (Jack
# 2026-10-29: "i had already 1.5x'ed these. is the daily email saying i should
# double down again?"): its ladder a side times the family multiplier the bot
# applies (incentive_mm.applied_mention_mult: family, mention and the size
# test), over the default ladder -- KXRT reads 3. The hour, evening and
# Saturday multipliers are left out: they move by the clock, not by a resize.
# A family member (a KXHIGH city, a card-spend series, an election) takes its
# parent's size only once cloned, as the bot's refresh does, so each series
# is cloned first; the temperature families' members come from their fair
# files. The clones' "family override inherited" lines are the bot's to log,
# not the page's: ~300 a build every 10 minutes cut the 2 MB task log to a
# few hours, so the bot's log is muted while they run.
def series_sizes(imm, series) -> dict:
    """{series: [size multiplier now, the size test's part of it]} off the
    bot's own functions, or {} when the bot did not import."""
    if imm is None:
        return {}
    for load in ("load_lowt_fair", "load_hight_fair"):
        try:
            getattr(imm, load, lambda: None)()
        except Exception:
            pass
    clone = getattr(imm, "ensure_family_override", lambda s: None)
    base = float(sum(s for _t, s in imm.LEVELS)) or 1.0
    out = {}
    bot_log = getattr(imm, "log", None)
    if bot_log is not None:
        imm.log = lambda *a, **k: None
    try:
        for s in sorted(series):
            try:
                clone(s)
                out[s] = [round(imm.series_side_max(s) * imm.applied_mention_mult(s) / base, 3),
                          round(imm.size_test_mult(s), 3)]
            except Exception:                   # one series must not cost the rest
                continue
    finally:
        if bot_log is not None:
            imm.log = bot_log
    return out


def event_runs(rest, rs, ev_of, now: float, gap_h: int = RUN_GAP_HOURS) -> dict:
    """The Events section's run starts (Jack 2026-11-14: "add a section of
    running events quoted chronologically by recency").

    rest: {ticker: {utc_hour: resting $-seconds}}; rs: {ticker: {utc_hour:
    the hour's first resting cycle}} (parse_cycle_file); ev_of: ticker ->
    event. Per event with anything resting: {"since": epoch, "exact": bool,
    "first": epoch, "older": bool}.
      since  the start of its newest run: the newest stretch of hours with
             something resting, gaps under gap_h idle hours bridged. The
             first resting cycle of the run's first hour when the cycle log's
             parse kept it (rs); else estimated from that hour's resting
             $-seconds against the next full hour's (exact False), or the
             hour's start.
      first  its first resting hour in the history read (same rule);
             older = it was resting in the history's first hour already."""
    ev_rest = defaultdict(lambda: defaultdict(float))
    ev_rs = defaultdict(dict)
    h_hist = None
    for t, hs in rest.items():
        e = ev_of(t)
        d = ev_rest[e]
        for h, v in hs.items():
            if v > 0:
                d[h] += v
                h_hist = h if h_hist is None or h < h_hist else h_hist
        for h, v in (rs.get(t) or {}).items():
            r = ev_rs[e]
            if h not in r or v < r[h]:
                r[h] = v
    h_now = int(now // 3600)

    def start_of(e, h0):
        hs, r = ev_rest[e], ev_rs.get(e) or {}
        if h0 in r:
            return float(r[h0]), True
        nxt = hs.get(h0 + 1)
        if nxt and h0 + 1 < h_now:
            frac = min(1.0, hs[h0] / nxt)
            return (h0 + 1) * 3600.0 - frac * 3600.0, False
        return h0 * 3600.0, False

    out = {}
    for e, hs in ev_rest.items():
        hours = sorted(hs)
        if not hours:
            continue
        i = len(hours) - 1
        while i > 0 and hours[i] - hours[i - 1] - 1 < gap_h:
            i -= 1
        since, exact = start_of(e, hours[i])
        first, _x = start_of(e, hours[0])
        out[e] = {"since": since, "exact": exact, "first": first,
                  "older": hours[0] == h_hist}
    return out


def fill_day_payload(rest, fam_of, h0: int, h1: int, now: float, mult_of=None) -> dict:
    """Hourly context for the "Fills through the day" section.

    rest: {ticker: {utc_hour: resting $-seconds}} (parse_cycle_file's
    `rest`); fam_of: ticker -> family; [h0, h1): the UTC hours to cover;
    mult_of: ET date -> 24 multipliers (long_dated_hour_mults), or None.
    Returns {"h0": h0, "rest": {family: [average $ resting in each hour]},
    "mult": {"YYYY-MM-DD": [24 multipliers]}}. The hour still running is
    averaged over its elapsed seconds."""
    n = max(0, h1 - h0)
    out = defaultdict(lambda: [0.0] * n)
    for t, hs in rest.items():
        fam = None
        for h, v in hs.items():
            if h0 <= h < h1 and v:
                if fam is None:
                    fam = fam_of(t)
                out[fam][h - h0] += v
    for arr in out.values():
        for i in range(n):
            span = min(3600.0, max(1.0, now - (h0 + i) * 3600.0))
            arr[i] = round(arr[i] / span, 1)
    mult = {}
    if mult_of is not None and n:
        d = max(datetime.fromtimestamp(h0 * 3600, ET).date(), FILL_DAY_MULT_FROM)
        d1 = datetime.fromtimestamp((h1 - 1) * 3600, ET).date()
        while d <= d1:
            try:
                mult[d.isoformat()] = mult_of(d)
            except Exception:
                pass
            d += timedelta(days=1)
    return {"h0": h0, "rest": dict(out), "mult": mult}


# ----------------------------------------------------------------------------
# Time windows (ET calendar days, hour-aligned)
# ----------------------------------------------------------------------------

def et_midnight(d) -> float:
    """Epoch of 00:00 ET on date `d` (a datetime.date)."""
    return datetime(d.year, d.month, d.day, tzinfo=ET).timestamp()


def build_windows(now: float) -> dict:
    today = datetime.fromtimestamp(now, ET).date()
    t0 = et_midnight(today)
    y0 = et_midnight(today - timedelta(days=1))
    w0 = et_midnight(today - timedelta(days=6))
    # 30 ET days through today, the drivers' "Last 30 days" span (Jack
    # 2026-11-23: "add a L30D view to the top toggle options")
    m0d = today - timedelta(days=29)
    m0 = et_midnight(m0d)
    h24 = (int(now // 3600) - 24) * 3600.0
    roll = bot_roll_start(now)
    return {
        "today": {"label": "Today", "start": t0, "end": now,
                  "desc": f"since 00:00 ET {today:%a %b} {today.day}"},
        "yesterday": {"label": "Yesterday", "start": y0, "end": t0,
                      "desc": "full ET day " + (today - timedelta(days=1)).strftime("%a %b ")
                      + str((today - timedelta(days=1)).day)},
        "24h": {"label": "Last 24h", "start": h24, "end": now,
                "desc": "since " + datetime.fromtimestamp(h24, ET).strftime("%a %I:%M %p ET").replace(" 0", " ")},
        "7d": {"label": "7 days", "start": w0, "end": now,
               "desc": f"since 00:00 ET {(today - timedelta(days=6)):%a %b} {(today - timedelta(days=6)).day}"},
        "30d": {"label": "30 days", "start": m0, "end": now,
                "desc": f"since 00:00 ET {m0d:%a %b} {m0d.day}"},
        "roll": {"label": "Bot day", "start": roll, "end": now, "hidden": True,
                 "desc": "since the bot's 5am CT roll"},
    }


def bot_roll_start(now: float) -> float:
    """Start of the bot's current 5am-CT roll day (incentive_mm._halt_day_key)."""
    ct = datetime.fromtimestamp(now, CT)
    start = ct.replace(hour=5, minute=0, second=0, microsecond=0)
    if ct < start:
        start -= timedelta(days=1)
        start = start.replace(hour=5)
    return start.timestamp()


# ----------------------------------------------------------------------------
# Pure helpers for the drivers view: the mark rule, worst cases, the change
# log and the paid-vs-modeled roll-up (each tested on its own)
# ----------------------------------------------------------------------------

# ----------------------------------------------------------------------------
# The day archive and the since-inception sums
# ----------------------------------------------------------------------------

def day_archive_dir() -> str:
    return DAY_ARCHIVE_DIR or os.path.join(CACHE_DIR, "day_archive")


def _iso_date(iso: str):
    return datetime.strptime(iso, "%Y-%m-%d").date()


def full_day(iso: str, d: dict) -> bool:
    """A daily_markets day that ran from 00:00 ET to the next 00:00 ET (not
    today, not a day the history only half covers)."""
    dd = _iso_date(iso)
    return (abs(_f(d.get("s")) - et_midnight(dd)) < 1
            and abs(_f(d.get("e")) - et_midnight(dd + timedelta(days=1))) < 1)


def archive_days(days: dict, only=None) -> list:
    """Save each full ET day of `days` (daily_markets) to the day archive as
    <iso>.json {"s", "e", "ok", "f": DAY_FIELDS, "fx": FX_KEYS, "m"}. A day is
    rewritten when its rows changed (a later build knows more: a settlement,
    an exit's result, a market's value now). `only`: the days the caller may
    write (the backfill: the missing ones). Returns the days written."""
    root = day_archive_dir()
    idx_path = os.path.join(CACHE_DIR, ARCHIVE_INDEX)
    idx = load_json(idx_path, {})
    idx = idx if isinstance(idx, dict) else {}
    idx0 = dict(idx)
    out = []
    for iso in sorted(days):
        d = days[iso]
        if (only is not None and iso not in only) or not full_day(iso, d):
            continue
        blob = json.dumps({"v": 1, "s": d["s"], "e": d["e"], "ok": bool(d.get("ok")),
                           "f": list(DAY_FIELDS), "fx": list(FX_KEYS), "m": d["m"]},
                          separators=(",", ":"), sort_keys=True, default=str)
        digest = hashlib.sha1(blob.encode("utf-8")).hexdigest()
        path = os.path.join(root, iso + ".json")
        try:
            st = os.stat(path)
        except OSError:
            st = None
        if st is not None and idx.get(iso) == [st.st_size, st.st_mtime_ns, digest]:
            continue                  # the file the index read back, and the same content
        try:
            with open(path, encoding="utf-8") as fh:
                if fh.read() == blob:
                    if st is not None:
                        idx[iso] = [st.st_size, st.st_mtime_ns, digest]
                    continue
        except OSError:
            pass
        os.makedirs(root, exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            fh.write(blob)
        os.replace(path + ".tmp", path)
        st = os.stat(path)
        idx[iso] = [st.st_size, st.st_mtime_ns, digest]
        out.append(iso)
    if idx != idx0:
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(idx_path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(idx, fh, separators=(",", ":"), sort_keys=True)
            os.replace(idx_path + ".tmp", idx_path)
        except OSError as e:
            log(f"! day archive index not saved ({e!r})")
    return out


def archived_days() -> set:
    try:
        return {n[:10] for n in os.listdir(day_archive_dir())
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.json", n)}
    except OSError:
        return set()


def _inc_add_day(sums: dict, blob: dict) -> tuple:
    """Add one archived day's rows into `sums` {ticker: [INC_SUM..., settled]};
    returns the day's (rewards, trading P&L)."""
    f = blob.get("f") or list(DAY_FIELDS)
    fxk = blob.get("fx") or list(FX_KEYS)
    span = max(_f(blob.get("e")) - _f(blob.get("s")), 1.0)
    ix = {k: i for i, k in enumerate(INC_SUM)}
    n = len(INC_SUM)
    rew = pnl = 0.0
    for t, row in (blob.get("m") or {}).items():
        v = dict(zip(f, row))
        a = sums.get(t)
        if a is None:
            a = sums[t] = [0.0] * n + [0]
        for k in ("rew", "pnl", "real", "du", "xfer", "fills", "cts", "usd", "mk", "mk_n", "mk_cts"):
            a[ix[k]] += _f(v.get(k))
        a[ix["rest_s"]] += _f(v.get("rest")) * span
        fx = v.get("fx")
        if isinstance(fx, list):
            for k, x in zip(fxk, fx):
                if k in ix:
                    a[ix[k]] += _f(x)
        if v.get("settled"):
            a[n] = v["settled"]
        rew += _f(v.get("rew"))
        pnl += _f(v.get("pnl"))
    return rew, pnl


def inception_base(before_iso: str):
    """The archived full ET days before `before_iso` (the 30-day window's
    first day), summed: ({ticker: [INC_SUM..., settled]}, {iso: [rewards,
    trading P&L, ok, start, end]}), or None when none is archived. Cached in
    CACHE_DIR/inception_sum.pkl keyed by each day file's size and mtime: days
    added after the cached ones are added on, any other change re-sums."""
    root = day_archive_dir()
    keys = []
    for iso in sorted(archived_days()):
        if iso >= before_iso:
            continue
        try:
            st = os.stat(os.path.join(root, iso + ".json"))
        except OSError:
            continue
        keys.append([iso, st.st_size, st.st_mtime_ns])
    if not keys:
        return None
    cpath = os.path.join(CACHE_DIR, INC_CACHE)
    cached = None
    try:
        with open(cpath, "rb") as fh:
            cached = pickle.load(fh)
    except Exception:
        cached = None
    ck = cached.get("k") if isinstance(cached, dict) and cached.get("v") == 1 else None
    if ck and ck == keys[:len(ck)]:
        sums, dtot, todo = cached["m"], cached["d"], keys[len(ck):]
    else:
        sums, dtot, todo = {}, {}, keys
    done = keys[:len(keys) - len(todo)]
    for key in todo:
        blob = load_json(os.path.join(root, key[0] + ".json"), None)
        if not isinstance(blob, dict) or "m" not in blob:
            log(f"! day archive {key[0]} unreadable; left out of since inception")
            continue
        r, p = _inc_add_day(sums, blob)
        dtot[key[0]] = [round(r, 4), round(p, 4), bool(blob.get("ok")), _f(blob.get("s")), _f(blob.get("e"))]
        done.append(key)
    if todo:
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(cpath + ".tmp", "wb") as fh:
                pickle.dump({"v": 1, "k": done, "m": sums, "d": dtot}, fh, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(cpath + ".tmp", cpath)
        except OSError as e:
            log(f"! inception cache write failed ({e!r})")
    return (sums, dtot) if dtot else None


def first_mid_day() -> str:
    """The first ET day a position could be valued at anything but the bot's
    own mark (LAST_TRADE_FROM): before it the two figures are the same."""
    return datetime.fromtimestamp(LAST_TRADE_FROM, ET).date().isoformat()


def load_day_mid() -> dict:
    d = load_json(os.path.join(CACHE_DIR, DAY_MID), {})
    return d if isinstance(d, dict) else {}


def save_day_mid(new: dict) -> dict:
    """Add `new` {iso: $} to the saved days; returns them all."""
    have = load_day_mid()
    if any(have.get(iso) != g for iso, g in new.items()):
        have.update(new)
        path = os.path.join(CACHE_DIR, DAY_MID)
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(have, fh, separators=(",", ":"), sort_keys=True)
            os.replace(path + ".tmp", path)
        except OSError as e:
            log(f"! the days' mid-price gaps not saved ({e!r})")
    return have


def _num(x, dp):
    """A rounded number, as an int when whole (shorter on the page). A
    finite float skips _f (the since-inception table makes ~460k of these)."""
    v = round(x if type(x) is float and x - x == 0.0 else _f(x), dp)
    i = int(v)
    return i if v == i else v


def backfill_plan(cycle_days, archived, today, keep: int = None, chunk: int = None) -> list:
    """[[iso, ...]]: runs of at most `chunk` consecutive ET days to backfill --
    each day both UTC cycle logs it spans are on disk for (UTC day d holds
    00:00-20:00 ET of d, d+1 the rest), not archived, and older than the
    history the 10-minute build archives itself (the `keep` days before
    today), so the two never write the same day."""
    keep = HISTORY_DAYS if keep is None else keep
    chunk = BACKFILL_CHUNK_DAYS if chunk is None else chunk
    cyc = set(cycle_days)
    last = today - timedelta(days=keep)
    want = []
    for iso in sorted(cyc):
        d = _iso_date(iso)
        if d >= last or iso in archived or (d + timedelta(days=1)).isoformat() not in cyc:
            continue
        want.append(d)
    out, run = [], []
    for d in want:
        if run and ((d - run[-1]).days != 1 or len(run) >= chunk):
            out.append([x.isoformat() for x in run])
            run = []
        run.append(d)
    if run:
        out.append([x.isoformat() for x in run])
    return out


def _commit_left_gb():
    """The machine's commit left (RAM + page file) in GB, or None off Windows."""
    try:
        import ctypes

        class _MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = _MS()
        m.dwLength = ctypes.sizeof(_MS)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return None
        return m.ullAvailPageFile / 2 ** 30
    except Exception:
        return None


def _below_normal() -> None:
    """This process at below-normal priority: the bots come first."""
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except Exception:
        pass


def backfill_archive(chunk_days: int = None, scratch: str = None) -> int:
    """Fill the day archive once for the days older than the history (Jack
    2026-11-24: "yes do it overnight"): a Builder per run of `chunk_days` ET
    days, its sinks capped at the run's last day (DAY_FILES_LAST) and its
    caches in `scratch` (seeded with copies of the live exit results and
    market records, so exits resolve as on the page) -- never the live
    caches. Writes only days missing from the archive; a day already there
    is left alone. Below-normal priority; waits for memory between runs.
    Returns the days written, or -1 when it stopped for memory."""
    global HISTORY_DAYS, DAY_FILES_LAST, CACHE_DIR, DAY_ARCHIVE_DIR
    import gc
    import shutil
    _below_normal()
    saved = (HISTORY_DAYS, DAY_FILES_LAST, CACHE_DIR, DAY_ARCHIVE_DIR)
    live_archive = day_archive_dir()
    scratch = scratch or os.path.join(DASH_DIR, "backfill_cache")
    os.makedirs(scratch, exist_ok=True)
    for name in ("exit_results.json", "markets_meta.json", "events_meta.json", SERIES_META_CACHE):
        src = os.path.join(CACHE_DIR, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(scratch, name))
    written = 0
    try:
        DAY_ARCHIVE_DIR, CACHE_DIR = live_archive, scratch
        today = datetime.now(ET).date()
        DAY_FILES_LAST = None
        cyc = [d for d, _p in day_files("cycle_log", "csv", "0000-00-00")]
        have = archived_days()
        plan = backfill_plan(cyc, have, today, keep=saved[0], chunk=chunk_days)
        log(f"backfill: {sum(len(c) for c in plan)} ET days in {len(plan)} runs"
            + (f" ({plan[0][0]} to {plan[-1][-1]})" if plan else ""))
        for run in plan:
            for _ in range(30):            # up to 30 min for memory
                left = _commit_left_gb()
                if left is None or left >= BACKFILL_MIN_COMMIT_GB:
                    break
                log(f"backfill: {left:.1f} GB commit left, waiting")
                time.sleep(60)
            else:
                log("backfill: stopped, memory stayed short; run it again to go on")
                return -1
            t0 = time.time()
            d0, d1 = _iso_date(run[0]), _iso_date(run[-1])
            HISTORY_DAYS = (d1 - d0).days + 2
            DAY_FILES_LAST = (d1 + timedelta(days=1)).isoformat()
            # six hours past the run's last midnight: the day-end snapshot and
            # the fills' 4-hour mark-outs are on disk by then
            b = Builder(et_midnight(d1 + timedelta(days=1)) + 6 * 3600, api=False, api_force=False)
            b.load()
            b.build_exits()
            b.fetch_market_meta()
            b.build_now_values()
            days = b.daily_markets(detail=False)
            wrote = archive_days(days, only=set(run) - have)
            written += len(wrote)
            log(f"backfill: {run[0]} to {run[-1]}: wrote {len(wrote)} days "
                f"({sum(len(days[d]['m']) for d in wrote)} market-days, "
                f"{sum(1 for d in wrote if days[d].get('ok'))} with trading P&L) in {time.time() - t0:.0f}s")
            del b, days
            gc.collect()
    finally:
        HISTORY_DAYS, DAY_FILES_LAST, CACHE_DIR, DAY_ARCHIVE_DIR = saved
    log(f"backfill: done, {written} days written")
    return written


def fill_day_mid(only=None) -> dict:
    """Work out once the mid-price gap (Builder.mid_gap) of the archived days
    that left the history before it was kept: every one since first_mid_day()
    that day_mid.json lacks and the 30-day window no longer holds. Reads their
    marks files one snapshot after the other (mid_scan), never a whole file,
    and the exits through Builder.build_exits. A day whose transfers differ
    from the ones its archived P&L holds is named and left out. Returns
    {iso: $} of the days saved. `only`: work out these days instead and save
    nothing (a check against days the page has)."""
    _below_normal()
    first30 = (datetime.now(ET).date() - timedelta(days=HISTORY_DAYS - 1)).isoformat()
    have = load_day_mid()
    want = sorted(only if only is not None else
                  (d for d in archived_days() if first_mid_day() <= d < first30 and d not in have))
    runs = []
    for d in map(_iso_date, want):
        if runs and (d - runs[-1][-1]).days == 1:
            runs[-1].append(d)
        else:
            runs.append([d])
    log(f"mid-price gaps: {len(want)} day(s) to work out" + (f", {want[0]} to {want[-1]}" if want else ""))
    done = {}
    for run in runs:
        t0 = time.time()
        until = et_midnight(run[-1] + timedelta(days=1)) + VANISH_REAPPEAR_SECS + 3600
        last = datetime.fromtimestamp(until, timezone.utc).date().isoformat()
        b = Builder(until, api=False, api_force=False)
        b.first_day = run[0].isoformat()
        b._cycle_sorted = []
        b.fills = [f for f in load_fills(b.first_day) if f["ts"] <= until]
        b.settlements = [s_ for s_ in load_settlements(b.first_day) if s_["ts"] <= until]
        scan = mid_scan([p for d, p in day_files("marks", "jsonl", b.first_day) if d <= last], until)
        b.gone, b.came, b.switch, b.mid_diff = scan["gone"], scan["came"], scan["switch"], scan["dmid"]
        b.build_exits()
        stamps = sorted(b.mid_diff)
        new = {}
        for d in run:
            edge = []
            for t in (et_midnight(d), et_midnight(d + timedelta(days=1))):
                i = bisect.bisect_left(stamps, t)
                edge.append(stamps[i] if i < len(stamps) and stamps[i] < t + 6 * 3600 else None)
            gap = b.mid_gap(*edge) if None not in edge else None
            if gap is None:
                log(f"! {d}: no mid-price gap (a snapshot or a mark is not on file)")
                continue
            xfer = sum(e["amount"] for e in b.exits_in(*edge) if not e["realized"])
            blob = load_json(os.path.join(day_archive_dir(), f"{d}.json"), {})
            i = (blob.get("f") or list(DAY_FIELDS)).index("xfer")
            held = sum(_f(row[i]) for row in (blob.get("m") or {}).values())
            if abs(xfer - held) > 0.05:
                log(f"! {d}: transfers ${xfer:.2f} here, ${held:.2f} in the day archive; left out")
                continue
            new[d.isoformat()] = gap
            log(f"{d}: {gap:+.2f}")
        if only is None:
            save_day_mid(new)
        done.update(new)
        log(f"mid-price gaps: {run[0]} to {run[-1]}, {len(new)} of {len(run)} day(s) in "
            f"{time.time() - t0:.0f}s")
    return done


def touch_mark_cents(bid, ask, last, wide=50):
    """incentive_mm.touch_mark_cents: the YES mark of a touch (None = an EMPTY
    side) and the last trade. Two-sided: the mid, or the last trade clamped
    inside the touch when the book is `wide`c or wider. One-sided: the last
    trade clamped to the live side. Nothing live: the last trade."""
    if bid is not None and ask is not None:
        if last is not None and wide and ask - bid >= wide:
            return float(min(max(last, bid), ask))
        return (bid + ask) / 2.0
    if last is None:
        return None
    if bid is not None:
        return float(max(last, bid))
    if ask is not None:
        return float(min(last, ask))
    return float(last)


def _live_dollars(m, base):
    """A side's raw dollar price when it is a real level (strictly inside
    (0, 1)), else None: Kalshi shows an empty bid as $0 and an empty ask as $1."""
    try:
        v = m.get(base + "_dollars")
        x = float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        x = None
    return x if x is not None and 0.0 < x < 1.0 else None


def market_value_cents(m, wide=50):
    """(YES value in cents or None, final) for a Kalshi market record: its
    settlement once Kalshi has one (yes 100, no 0, scalar at its exact
    settlement_value; a void has no value), else the bot's mark rule on the
    touch (bid floored, ask ceiled) and the last trade."""
    res = str(m.get("result") or "").lower()
    if res in ("yes", "no"):
        return (100.0 if res == "yes" else 0.0), True
    if res == "scalar":
        try:
            return round(float(m.get("settlement_value_dollars")) * 100.0, 4), True
        except (TypeError, ValueError):
            return None, True
    if res == "void":
        return None, True
    b, a = _live_dollars(m, "yes_bid"), _live_dollars(m, "yes_ask")
    bid = math.floor(b * 100.0 + 1e-9) if b is not None else None
    ask = math.ceil(a * 100.0 - 1e-9) if a is not None else None
    lv = _f(m.get("last_price_dollars"), 0.0)
    last = math.floor(lv * 100.0 + 1e-9) if lv > 0 else None
    return touch_mark_cents(bid, ask, last, wide), False


def strike_pays(st: str, lo, hi, v: float) -> bool:
    """Does a numeric-strike market settle YES at outcome value v?"""
    if st == "greater":
        return v > lo
    if st == "greater_or_equal":
        return v >= lo
    if st == "less":
        return v < hi
    if st == "less_or_equal":
        return v <= hi
    if st == "between":
        return lo <= v <= hi
    return False


def _strike_usable(s) -> bool:
    st, lo, hi = s[0], s[1], s[2]
    if st in ("greater", "greater_or_equal"):
        return lo is not None
    if st in ("less", "less_or_equal"):
        return hi is not None
    if st == "between":
        return lo is not None and hi is not None
    return False


def market_worst(pos: float, mark) -> float:
    """One market's worst P&L from its mark to settlement (<= 0): a long
    loses its mark, a short loses 100 - mark."""
    if mark is None or abs(pos) < 1e-9:
        return 0.0
    return -pos * mark / 100.0 if pos > 0 else pos * (100.0 - mark) / 100.0


def event_worst_case(holdings, struct, me=None, n_event=None):
    """Worst P&L from the current marks to settlement for one event's
    positions: (worst, gross, method), both <= 0.

    `holdings` [(ticker, pos, mark_cents)], pos > 0 long YES (the caller
    marks a position with no mark at its cost). `struct` {ticker: (strike
    type, floor, cap, market type)} from Kalshi. gross adds every market's
    own worst case, with no netting. worst nets markets that cannot all lose
    at once:
      strikes      every market prices the same number (greater / less /
                   between strikes): each outcome region is a scenario
      exclusive    Kalshi marks the event mutually exclusive (one name wins):
                   each held market winning alone, plus none of them unless
                   the book holds every market of the event
      independent  not exclusive (mention words): worst = gross
      unknown      no structure read yet: worst = gross (conservative)
    A scalar market (fractional settlement) is never netted."""
    gross = 0.0
    live = []
    for t, pos, mk in holdings:
        w = market_worst(pos, mk)
        if mk is None or abs(pos) < 1e-9:
            continue
        gross += w
        live.append((t, pos, mk, w))
    if not live:
        return 0.0, 0.0, "flat"
    binaries, scalars = [], 0.0
    for t, pos, mk, w in live:
        s = struct.get(t)
        if s is not None and len(s) > 3 and s[3] == "scalar":
            scalars += w
        else:
            binaries.append((t, pos, mk, s))
    g = round(gross, 4)
    if not binaries:
        return g, g, "independent"
    if any(s is None for _t, _p, _m, s in binaries):
        return g, g, "unknown"

    def pnl(paid):
        return sum(pos * ((100.0 if t in paid else 0.0) - mk) / 100.0
                   for t, pos, mk, _s in binaries)

    if all(s[0] in NUMERIC_STRIKES and _strike_usable(s) for _t, _p, _m, s in binaries):
        vals = sorted({x for _t, _p, _m, s in binaries for x in (s[1], s[2]) if x is not None})
        pts = [vals[0] - 1.0, vals[-1] + 1.0]
        for x in vals:
            eps = 1e-6 * max(1.0, abs(x))
            pts += [x - eps, x, x + eps]
        worst = min(pnl({t for t, _p, _m, s in binaries if strike_pays(s[0], s[1], s[2], v)})
                    for v in pts)
        return round(min(worst, 0.0) + scalars, 4), g, "strikes"
    if me:
        names = [t for t, _p, _m, _s in binaries]
        scen = [pnl({t}) for t in names]
        if not (n_event and len(names) >= n_event):
            scen.append(pnl(set()))
        return round(min(min(scen), 0.0) + scalars, 4), g, "exclusive"
    if me is False:
        return g, g, "independent"
    return g, g, "unknown"


# which family a code / config change is about, by name: a commit subject or
# an IMM_* knob mentioning these words. Crude on purpose and labelled as such
# on the page ("matched by name"); every change is listed there regardless.
_CHANGE_FAMILY_WORDS = (
    ("Gas & diesel", ("GAS", "DIESEL", "AAA")),
    ("Carbon Arc consumer", ("CARBON ARC", "CARBONARC", "IMM_CA_", "CARBON_ARC")),
    ("Weather & quakes", ("RAIN", "QUAKE", "USGS", "HOURLY TEMP", "KXTEMP", "WEATHER", "HURRICANE")),
    ("Econ & rates", ("TREASURY", "CPI", "MORTGAGE", "_MORT", " MORT", "RATES", "FOMC", "YIELD",
                      "KXUST", "PAYROLL", "INFLATION")),
    ("Sports & awards", ("SPORTS", "LADDER", "ESCALATOR", "NFL", "MLB", "NBA", "NHL", "AWARD",
                         "VENUE", "OSCAR", "GRAMMY", "TABLE TENNIS")),
    ("TRUMP mentions", ("TRUMPMENTION", "TRUMP MENTION", "MENTION GATE", "DEPTH_GATE", "DEPTH GATE")),
    ("Earnings mentions", ("EARNINGS",)),
    ("Politics & approval", ("APPROVE", "APPROVAL", "APRPOTUS", "POLITIC")),
    ("Elections", ("ELECTION",)),
    ("AI & tech", ("VERCEL", "OPENROUTER", "TOKENUSE", "LM ARENA", "GPU", "DATACENTER", "B200")),
    ("Rotten Tomatoes", ("KXRT", "ROTTEN")),
    ("Company KPIs", ("KPI", "FOOD PRICE", "CHIPBURRITO", "SPICE")),
    ("Commodities & shipping", ("CRUDE", "SHIPPING", "STRAIT", "FREIGHT", "SPRLVL")),
    ("Crypto", ("KXBTC", "KXETH", "KXINXVSBTC")),
)


def change_families(text: str):
    """Families a change's subject / knob names mention (sorted)."""
    u = (text or "").upper()
    return sorted({fam for fam, words in _CHANGE_FAMILY_WORDS if any(w in u for w in words)})


def imm_subjects(subjects):
    """The commit subjects ("<sha> <subject>") that are about the IMM: the
    repo's "imm ..." prefix, or a merge naming it. A deploy carries every
    commit since the last one; the crypto fleets' or other bots' commits in
    it change nothing the IMM trades, so they must not tag an IMM family."""
    out = []
    for s in subjects or []:
        text = s.split(" ", 1)[1] if " " in s else s
        low = text.lower()
        if low.startswith("imm") or " imm" in low or "incentive" in low:
            out.append(s)
    return out


def parse_changes(rows):
    """[{ts, sha, prev, keys, nkeys, vals}]: one entry per bot run whose code
    (git_sha) or IMM_* launcher config differs from the run before it, from
    config_history rows in any order. A restart onto the same code and config
    is not a change."""
    out, prev = [], None
    for r in sorted(rows, key=lambda x: iso_ts(x.get("ts"))):
        cfg = {k: str(v) for k, v in (r.get("config") or {}).items() if str(k).startswith("IMM_")}
        sha = str(r.get("git_sha") or "")
        ts = iso_ts(r.get("ts"))
        if prev is not None and ts:
            pcfg, psha = prev
            keys = sorted(k for k in set(cfg) | set(pcfg) if cfg.get(k) != pcfg.get(k))
            if keys or (sha and psha and sha != psha):
                out.append({"ts": ts, "sha": sha, "prev": psha, "keys": keys[:12], "nkeys": len(keys),
                            "vals": {k: [(pcfg.get(k) or "")[:60], (cfg.get(k) or "")[:60]]
                                     for k in keys[:6]}})
        prev = (cfg, sha)
    return out


def rollup_realization(calib, fam_of):
    """Kalshi-paid vs modeled per dashboard family, from imm_reward_recon's
    calibration (settled events only, so periods match): the post-amendment
    series on the RAW estimate when the calibration carries them
    (credited / est: the $1 floor and model error together), else every
    settled series on the FLOORED estimate (credited / est_floor).
    -> {"basis", "generated_at", "fams": {fam: [credited, est, events]}, "all"}."""
    calib = calib or {}
    pa = (calib.get("post_amendment") or {}).get("series")
    basis, src = ("raw", pa) if pa else ("floored", calib.get("series") or {})
    fams = defaultdict(lambda: [0.0, 0.0, 0])
    for ser, v in src.items():
        if not isinstance(v, dict):
            continue
        est = _f(v.get("est")) if basis == "raw" else _f(v.get("est_floor"))
        a = fams[fam_of(ser)]
        a[0] += _f(v.get("credited"))
        a[1] += est
        a[2] += int(_f(v.get("n")))
    tot = [sum(a[0] for a in fams.values()), sum(a[1] for a in fams.values()),
           sum(a[2] for a in fams.values())]
    return {"basis": basis, "generated_at": calib.get("generated_at"),
            "fams": {k: [round(a[0], 2), round(a[1], 2), a[2]] for k, a in sorted(fams.items())},
            "all": [round(tot[0], 2), round(tot[1], 2), tot[2]]}


# ----------------------------------------------------------------------------
# Cache
# ----------------------------------------------------------------------------

class FileCache:
    """Per-file parse results for COMPLETED day files, keyed on size:mtime.
    The live (current UTC day) file is never cached: it grows every cycle."""

    def __init__(self, name: str):
        self.path = os.path.join(CACHE_DIR, f"{name}.pkl")
        self.data = {}
        self.dirty = False
        try:
            with open(self.path, "rb") as f:
                blob = pickle.load(f)
            if blob.get("v") == CACHE_VERSION:
                self.data = blob.get("files") or {}
        except Exception:
            self.data = {}

    @staticmethod
    def sig(path: str) -> str:
        st = os.stat(path)
        return f"{st.st_size}:{int(st.st_mtime)}"

    def get(self, path: str):
        e = self.data.get(os.path.basename(path))
        if e and e.get("sig") == self.sig(path):
            return e["val"]
        return None

    def put(self, path: str, val) -> None:
        self.data[os.path.basename(path)] = {"sig": self.sig(path), "val": val}
        self.dirty = True

    def prune(self, keep_names) -> None:
        for k in list(self.data):
            if k not in keep_names:
                del self.data[k]
                self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump({"v": CACHE_VERSION, "files": self.data}, f,
                        protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, self.path)


LIVE_CKPT_VERSION = 1
LIVE_SIG_BYTES = 65536


def _offset_sig(path: str, offset: int):
    """(head, before) sha1 digests of `path`: its first 64 KB and the 64 KB
    before `offset` (both stop at the offset). A live checkpoint is resumed
    only when both still match, so a file replaced, truncated or rewritten
    is parsed again from the start."""
    with open(path, "rb") as f:
        head = f.read(min(LIVE_SIG_BYTES, offset))
        start = max(0, offset - LIVE_SIG_BYTES)
        f.seek(start)
        before = f.read(offset - start)
    return hashlib.sha1(head).hexdigest(), hashlib.sha1(before).hexdigest()


class LiveCheckpoints:
    """Where the parse of a day file that is still growing stopped: the
    parser's state and the byte offset it had read to, per file. The next
    build reads only what the bot wrote since (Jack 2026-12-12: "make the
    build faster so it doesn't take 20 min"). Today's cycle log grows to
    650-750 MB and its marks file to ~135 MB; the builds re-read them whole
    every 10 minutes, which took a median 56 s + 37 s and up to 370 s + 193 s
    with the box short of RAM. FileCache still keeps the completed days."""

    def __init__(self, name: str):
        self.path = os.path.join(CACHE_DIR, f"{name}.pkl")
        self.data = {}
        self.dirty = False
        self.resumed = {}               # {file name: the offset a get() resumed at}
        try:
            with open(self.path, "rb") as f:
                blob = pickle.load(f)
            if blob.get("v") == LIVE_CKPT_VERSION:
                self.data = blob.get("files") or {}
        except Exception:
            self.data = {}

    def get(self, path: str, max_ts=None):
        """(state, offset) saved for `path`, or None when there is none, the
        file is not the one it was read from, grown, or the state holds rows
        past max_ts (it was read to a later time, or to the end)."""
        e = self.data.get(os.path.basename(path))
        if not e:
            return None
        saved = e.get("max_ts")
        if max_ts is not None and (saved is None or saved > max_ts):
            return None
        try:
            off = e["offset"]
            if os.path.getsize(path) < off or _offset_sig(path, off) != e["sig"]:
                return None
        except (OSError, KeyError):
            return None
        try:
            state = pickle.loads(e["blob"])
        except Exception:
            return None
        self.resumed[os.path.basename(path)] = off
        return state, off

    def put(self, path: str, state, offset: int, max_ts=None) -> None:
        """Saves a copy of `state` as it is now (pickled here: the parse's
        output shares objects with it, and the build goes on using those)."""
        self.data[os.path.basename(path)] = {
            "offset": offset, "sig": _offset_sig(path, offset), "max_ts": max_ts,
            "blob": pickle.dumps(state, protocol=pickle.HIGHEST_PROTOCOL)}
        self.dirty = True

    def drop(self, path: str) -> None:
        if self.data.pop(os.path.basename(path), None) is not None:
            self.dirty = True

    def prune(self, keep_names) -> None:
        for k in list(self.data):
            if k not in keep_names:
                del self.data[k]
                self.dirty = True

    def save(self) -> None:
        if not self.dirty:
            return
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "wb") as f:
            pickle.dump({"v": LIVE_CKPT_VERSION, "files": self.data}, f,
                        protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, self.path)


class _Lines:
    """A plain day file's lines from byte `offset`, decoded, with the offsets
    of the line last handed out: `start` (where it begins) and `end` (where
    the next one does). whole: stop before a last line the writer has not
    finished (no newline yet), so a checkpoint never holds half a row."""

    def __init__(self, path: str, offset: int, whole: bool):
        self.path, self.offset, self.whole = path, offset, whole
        self.start = self.end = offset

    def __iter__(self):
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            pos = self.offset
            for raw in f:
                if self.whole and not raw.endswith(b"\n"):
                    break
                self.start, pos = pos, pos + len(raw)
                self.end = pos
                yield raw.decode("utf-8", "replace")


def day_files(prefix: str, ext: str, first_day: str):
    """[(utc_day, path)] for STATUS_DIR/<prefix>_<YYYY-MM-DD>.<ext>, or its
    .gz once imm_log_retention compressed it, sorted, from `first_day` on."""
    return imm_logfiles.day_files(STATUS_DIR, prefix, ext, first_day, DAY_FILES_LAST)


def _utc_day_start(day: str) -> float:
    return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()


def file_complete(day: str, path: str, now: float) -> bool:
    """A UTC-day file is final once its day is over and it has sat still for
    10 minutes (the bot flushes the last cycle a little after midnight)."""
    end = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() + 86400
    try:
        return now > end + 600 and now - os.stat(path).st_mtime > 600
    except OSError:
        return False


def iter_jsonl(path: str):
    try:
        with imm_logfiles.open_text(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


# ----------------------------------------------------------------------------
# cycle_log: hourly reward accrual, resting-dollar time, cycle timing, and the
# live file's last full cycle (the current quoting state)
# ----------------------------------------------------------------------------

def _row_resting_cents(row) -> float:
    """What our resting book costs if it all fills, in cents: a YES bid at p
    costs p, a YES ask at p (a NO bid) costs 100-p, pads at 1c / 99c. The
    rewards report's quote_dollars.row_cents 'exact' measure."""
    if len(row) < 19:
        return 0.0
    bct, act = _f(row[13], None), _f(row[14], None)
    if bct is None or act is None:
        return 0.0
    btop, atop = _f(row[15], None), _f(row[16], None)
    pb, pa = _f(row[17]), _f(row[18])
    return (pb * PAD_BID + pa * (100 - PAD_ASK)
            + (max(bct - pb, 0.0) * btop if btop is not None else 0.0)
            + (max(act - pa, 0.0) * (100.0 - atop) if atop is not None else 0.0))


_CYCLE_FIELDS = ("ts", "ticker", "ext_bid", "ext_ask", "yes_depth", "no_depth", "target",
                 "est_frac", "qual_sides", "acct_pos", "own_pos", "pool_per_day", "quoted",
                 "own_bid_ct", "own_ask_ct", "own_bid_top", "own_ask_top", "own_pad_bid_ct",
                 "own_pad_ask_ct", "want_bid_ct", "want_ask_ct", "want_pad_ct", "hour_mult",
                 "rung_lo", "room_buy", "room_sell", "vol24h", "discount", "is_scan",
                 "is_sticky", "reduce_only", "fast", "run_id", "config_hash")


class _CycleScan:
    """parse_cycle_file's running state: the accruals of every cycle closed
    so far, the cycle being read (`batch`, not yet credited: its gap is
    known only once the next one starts) and the one before it. It pickles,
    so a growing file is read on from where the last build stopped.

    The per-cycle accrual is kept as a list of cycles in file order and
    turned into `fine` per call: a build's fine_from is later than the last
    one's, and building the dict from the cycles at or after it gives the
    tickers the order a whole-file parse gives them (the Movers' sums
    iterate it)."""

    def __init__(self, keep_last: bool, max_dt: float, fine_from):
        self.keep_last, self.max_dt = keep_last, max_dt
        self.fine_floor = fine_from        # None: no per-cycle accrual kept
        self.hourly, self.rest, self.rs = {}, {}, {}
        self.fine_cycles = []              # [(cycle epoch, [(ticker, est $)])]
        self.cycles, self.runs = [], {}
        self.prev_ts = self.cur_ts = self.cur_str = None
        self.batch, self.prev_batch = [], []

    @classmethod
    def from_state(cls, state: dict):
        """A scan from the plain dict a checkpoint holds (vars(scan): a dict,
        not the class, so the scheduled run, as __main__, and an import read
        the same checkpoint)."""
        scan = cls.__new__(cls)
        scan.__dict__.update(state)
        return scan

    def fits(self, keep_last: bool, max_dt: float, fine_from) -> bool:
        """Can this state go on for a parse with these settings?"""
        if self.max_dt != max_dt or (keep_last and not self.keep_last):
            return False
        if fine_from is None:
            return True
        return self.fine_floor is not None and self.fine_floor <= fine_from

    def flush(self, ts, rows, dt, hourly, rest, rs, fine_cycles):
        hour = int(ts // 3600)
        fc = [] if self.fine_floor is not None and ts >= self.fine_floor else None
        for tkr, frac, pool, rc, _row in rows:
            v = frac * pool * dt / 86400.0
            if v:
                d = hourly.get(tkr)
                if d is None:
                    hourly[tkr] = d = {}
                d[hour] = d.get(hour, 0.0) + v
                if fc is not None:
                    fc.append((tkr, v))
            if rc:
                d = rest.get(tkr)
                if d is None:
                    rest[tkr] = d = {}
                d[hour] = d.get(hour, 0.0) + rc / 100.0 * dt
                d = rs.get(tkr)
                if d is None:
                    rs[tkr] = d = {}
                d.setdefault(hour, int(ts))
        if fc:
            fine_cycles.append((ts, fc))

    def feed(self, rows, max_str) -> bool:
        """Reads csv rows until the end or the first row stamped after
        max_str. True if it stopped at such a row (left unread)."""
        keep_last = self.keep_last
        for row in rows:
            if len(row) < 13 or row[0] == "ts":
                continue
            if max_str and row[0] > max_str:
                return True
            s = row[0]
            if s != self.cur_str:
                try:
                    ts = datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=timezone.utc).timestamp()
                except ValueError:
                    continue
                cur_ts = self.cur_ts
                if cur_ts is not None and ts != cur_ts:
                    if self.prev_ts is not None:
                        dt = min(cur_ts - self.prev_ts, self.max_dt)
                        if dt > 0:
                            self.flush(cur_ts, self.batch, dt, self.hourly, self.rest, self.rs,
                                       self.fine_cycles)
                    self.prev_ts = cur_ts
                    self.prev_batch = self.batch
                    self.batch = []
                    self.cycles.append(ts)
                elif cur_ts is None:
                    self.cycles.append(ts)
                self.cur_ts, self.cur_str = ts, s
            try:
                frac, pool = float(row[7]), float(row[11])
            except (ValueError, IndexError):
                continue
            rc = _row_resting_cents(row)
            self.batch.append((row[1], frac, pool, rc, row if keep_last else None))
            if len(row) >= 33:
                rid = row[32]
                r = self.runs.get(rid)
                if r is None:
                    self.runs[rid] = [self.cur_ts, self.cur_ts, 0]
                else:
                    r[1] = self.cur_ts
        return False

    def result(self, keep_last: bool, fine_from) -> dict:
        """parse_cycle_file's output for the rows read so far: the cycle being
        read is credited as if the file ended here, on copies, so the state
        can go on reading."""
        hourly, rest, rs, fine_cycles = self.hourly, self.rest, self.rs, self.fine_cycles
        batch, prev_ts, cur_ts = self.batch, self.prev_ts, self.cur_ts
        if batch and prev_ts is not None:
            dt = min(cur_ts - prev_ts, self.max_dt)
            if dt > 0:
                hourly, rest, rs = dict(hourly), dict(rest), dict(rs)
                for tkr in {r[0] for r in batch}:
                    for dd in (hourly, rest, rs):
                        if tkr in dd:
                            dd[tkr] = dict(dd[tkr])
                fine_cycles = list(fine_cycles)
                self.flush(cur_ts, batch, dt, hourly, rest, rs, fine_cycles)
        fine = {}
        if fine_from is not None:
            for ts, fc in fine_cycles:
                if ts < fine_from:
                    continue
                key = int(ts)
                for tkr, v in fc:
                    d = fine.get(tkr)
                    if d is None:
                        fine[tkr] = d = {}
                    d[key] = d.get(key, 0.0) + v
        last = {}
        if keep_last:
            # the newest batch may still be half-written: fall back to the one
            # before it when it is clearly short
            prev_batch = self.prev_batch
            use = batch if (not prev_batch or len(batch) >= 0.9 * len(prev_batch)) else prev_batch
            use_ts = cur_ts if use is batch else prev_ts
            for tkr, frac, pool, rc, row in use:
                if row is None:
                    continue
                d = {k: (row[i] if i < len(row) else "") for i, k in enumerate(_CYCLE_FIELDS)}
                d["_ts"] = use_ts
                d["_resting_usd"] = rc / 100.0
                last[tkr] = d
        return {"hourly": {t: dict(h) for t, h in hourly.items()},
                "rest": {t: dict(h) for t, h in rest.items()},
                "cycles": list(self.cycles), "runs": {k: list(v) for k, v in self.runs.items()},
                "last": last, "fine": fine, "rs": {t: dict(h) for t, h in rs.items()}}

    def trim(self, fine_from) -> None:
        """Drops the per-cycle accrual before fine_from (no later build asks
        for it: fine_from only moves on)."""
        if fine_from is not None and self.fine_floor is not None and fine_from > self.fine_floor:
            self.fine_cycles = [c for c in self.fine_cycles if c[0] >= fine_from]
            self.fine_floor = fine_from


def parse_cycle_file(path: str, keep_last: bool = False, max_dt: float = MAX_DT,
                     max_ts: float = None, fine_from: float = None, live=None,
                     whole: bool = False) -> dict:
    """One cycle_log day file ->
         hourly  {ticker: {utc_hour: est $}}       reward accrual
         rest    {ticker: {utc_hour: $-seconds}}   resting-dollar time
         cycles  [cycle epoch, ...]
         runs    {run_id: [first_ts, last_ts, n_cycles]}
         last    {ticker: row dict} of the last FULL cycle (keep_last only)
         fine    {ticker: {cycle epoch: est $}}    the same accrual per cycle,
                 for the cycles at or after fine_from (the Movers' short windows)
         rs      {ticker: {utc_hour: epoch}}       the hour's first cycle with
                 something resting (the Events section's run starts; files
                 cached before 2026-11-14 lack it)
    The accrual reproduces imm_reward_recon._scan_cycle_log: each cycle is
    credited with est_frac x pool_per_day over the gap since the previous
    cycle, capped at max_dt, and lands in the UTC hour of its own timestamp.

    live (a LiveCheckpoints): read a plain file on from the state the last
    call saved for it, when it fits, and save the state reached for the next
    call. Only whole lines are read then (`whole`, set for a file that is
    still growing): a row the bot is half-way through writing waits for the
    next build. Without `live` the file is read whole, as always."""
    # rows the bot writes while this build runs are after the build's "now":
    # leave them for the next build, or windows ending "now" disagree
    max_str = (datetime.fromtimestamp(max_ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
               if max_ts else None)
    resumable = live is not None and not imm_logfiles.is_gz(path)
    scan, offset = None, 0
    if resumable:
        e = live.get(path, max_ts)
        if e is not None:
            try:
                scan, offset = _CycleScan.from_state(e[0]), e[1]
                if not scan.fits(keep_last, max_dt, fine_from):
                    scan = None
            except Exception:
                scan = None
    if scan is None:
        scan, offset = _CycleScan(keep_last, max_dt, fine_from), 0
    if not resumable:
        try:
            f = imm_logfiles.open_text(path, newline="", encoding="utf-8", errors="replace")
        except OSError:
            return {"hourly": {}, "rest": {}, "cycles": [], "runs": {}, "last": {}, "fine": {},
                    "rs": {}}
        with f:
            scan.feed(csv.reader(f), max_str)
        return scan.result(keep_last, fine_from)
    lines = _Lines(path, offset, whole)
    it = iter(lines)
    rdr = csv.reader(it)
    one_line_rows = True

    def rows():
        # a checkpoint needs each row to be one line (a quoted field with a
        # newline in it would put the offsets out): say so, then go on
        nonlocal one_line_rows
        n = rdr.line_num
        for row in rdr:
            if rdr.line_num != n + 1:
                one_line_rows = False
            n = rdr.line_num
            yield row
    try:
        stopped = scan.feed(rows(), max_str)
    except OSError:
        return {"hourly": {}, "rest": {}, "cycles": [], "runs": {}, "last": {}, "fine": {},
                "rs": {}}
    except csv.Error:
        # a line the byte-wise reader splits otherwise than the text one
        # (a lone carriage return): read the file whole, as always
        live.drop(path)
        return parse_cycle_file(path, keep_last, max_dt, max_ts, fine_from)
    finally:
        it.close()
    out = scan.result(keep_last, fine_from)
    if one_line_rows:
        scan.trim(fine_from)
        # stopped at a row after max_str: it is read again next time
        live.put(path, vars(scan), lines.start if stopped else lines.end, max_ts)
    else:
        live.drop(path)
    return out


# ----------------------------------------------------------------------------
# The Modeled-rewards card's projected full day: the bot's current book
# carried to midnight ET
# ----------------------------------------------------------------------------

PROJ_MAX_CYCLE_AGE_S = 900.0     # no cycle this recent: the bot is not quoting


def share_at(frac: float, k: float) -> float:
    """Our share of a pool at k times our resting size, the rest of the book
    unchanged: k f / (1 + (k - 1) f). On 2026-10-02 it put the 10:00 ET size
    drop (x2 -> x1) at $751/day against the $788/day the bot then logged;
    halving said $733."""
    if frac <= 0 or k == 1.0:
        return frac
    return k * frac / (1.0 + (k - 1.0) * frac)


def project_rest_of_day(rows, now: float, mult_at=None, end: float = None) -> float:
    """Modeled rewards from `now` to 00:00 ET tomorrow if the book holds
    (Jack 2026-10-02: "show the projected full-day total on the card, not
    run-rate"). Every market of the bot's last cycle earns its pool at its
    current share, re-scaled each ET hour to the size the bot quotes then
    (share_at, k = mult_at(series, epoch) / its multiplier now), until its
    stop (cutoff or program end). A `fixed` market (open-scan: the bot never
    gives it an hour window), mult_at None, or a market whose multiplier now
    the schedule does not reproduce (other runtime state of the bot) keeps
    its current size all day.
      rows: [(ticker, est_frac, pool $/day, hour_mult now, stop epoch or None,
              fixed)]"""
    if end is None:
        end = et_midnight(datetime.fromtimestamp(now, ET).date() + timedelta(days=1))
    slots, t = [], now
    while t < end:
        nxt = min((math.floor(t / 3600.0) + 1) * 3600.0, end)
        slots.append((t, nxt))
        t = nxt
    cache = {}

    def mult(ser, ts):
        key = (ser, int(ts // 3600))
        if key not in cache:
            cache[key] = _f(mult_at(ser, ts), 1.0)
        return cache[key]

    total = 0.0
    for tkr, frac, pool, hm, stop, fixed in rows:
        if frac <= 0 or pool <= 0:
            continue
        ser = series_of(tkr)
        scaled = (not fixed and mult_at is not None and hm > 0
                  and abs(mult(ser, now) - hm) < 1e-9)
        for a, b in slots:
            if stop is not None:
                if a >= stop:
                    break
                b = min(b, stop)
            k = mult(ser, (a + b) / 2.0) / hm if scaled else 1.0
            total += pool * share_at(frac, k) * (b - a) / 86400.0
    return total


# ----------------------------------------------------------------------------
# marks: 5-minute snapshots of every open own-book position
# ----------------------------------------------------------------------------

def _marks_rows(r, max_ts, snaps, mids, on_last) -> bool:
    """One marks row into the snapshot dicts. False if it is stamped after
    max_ts (left out)."""
    ts = iso_ts(r.get("ts"))
    t = r.get("ticker")
    if not ts or not t:
        return True
    if max_ts and ts > max_ts:
        return False
    pos = _f(r.get("pos"))
    if abs(pos) <= 1e-9:
        return True
    mk = r.get("mark_cents")
    mk = float(mk) if mk is not None else None
    val = mk
    if "last_cents" in r and ts >= LAST_TRADE_FROM:
        on_last.add(ts)
        if r["last_cents"] is not None:
            val = float(r["last_cents"])
    snaps[ts][t] = (pos, _f(r.get("avg_cents")), val)
    mids[ts][t] = mk
    return True


def mid_on() -> bool:
    return os.environ.get("IMM_DASH_MID", "1").strip() != "0"


def _mid_less_val(book, mids) -> float:
    """$ the positions of one snapshot are worth at the bot's own marks, less
    their worth as valued (the last trade). One with no price counts at cost."""
    d = 0.0
    for t, (pos, avg, val) in book.items():
        mk = mids.get(t)
        if mk != val:
            d += pos * ((mk if mk is not None else avg) - (val if val is not None else avg)) / 100.0
    return round(d, 4)


def _mid_or_cost(mids, t, avg):
    mk = mids.get(t)
    return avg if mk is None else mk


def mid_rows(path: str, gone) -> dict:
    """{"dmid", "gone"} as parse_marks_file returns them, for a completed file
    cached without them: one pass that holds a dozen snapshots at a time (a
    whole read takes over a gigabyte). `gone`: the file's cached rows."""
    want = {(g[0], g[4]) for g in gone}
    snaps, mids, on_last = defaultdict(dict), defaultdict(dict), set()
    dmid, left = defaultdict(float), {}

    def close(ts):
        book, mk = snaps.pop(ts), mids.pop(ts)
        on_last.discard(ts)
        dmid[ts] += _mid_less_val(book, mk)
        for t in book:
            if (t, ts) in want:
                left[(t, ts)] = _mid_or_cost(mk, t, book[t][1])
    for r in iter_jsonl(path):
        _marks_rows(r, None, snaps, mids, on_last)
        if len(snaps) > 12:
            close(min(snaps))
    for ts in sorted(snaps):
        close(ts)
    return {"dmid": sorted(dmid.items()),
            "gone": [tuple(g[:6]) + (left.get((g[0], g[4])),) for g in gone]}


def _rebase(book, mids) -> dict:
    """One snapshot's change of basis, {ticker: ($, cents)} (parse_marks_file)."""
    out = {}
    for t, (pos, avg, val) in book.items():
        mk = mids.get(t)
        if val == mk:
            continue
        u_val = pos * (val - avg) / 100.0 if val is not None else 0.0
        u_mk = pos * (mk - avg) / 100.0 if mk is not None else 0.0
        out[t] = (round(u_val - u_mk, 4), (val - mk) if None not in (val, mk) else None)
    return out


def mid_scan(paths, until: float) -> dict:
    """What Builder.mid_gap and Builder.build_exits need of consecutive marks
    files, as _load_marks gathers it, in one pass that holds a dozen snapshots
    at a time and stops after `until`: {"dmid": {ts: $}, "gone", "came",
    "switch"}."""
    snaps, mids, on_last = defaultdict(dict), defaultdict(dict), set()
    out = {"dmid": {}, "gone": [], "came": [], "switch": None}
    prev = None                      # (ts, book, mids, valued at the last trade?)

    def close(ts):
        nonlocal prev
        cur = (ts, snaps.pop(ts), mids.pop(ts), ts in on_last)
        on_last.discard(ts)
        out["dmid"][ts] = _mid_less_val(cur[1], cur[2])
        if prev is not None:
            a, pa, ma, was = prev
            for t, (p, avg, mk) in pa.items():
                if t not in cur[1]:
                    out["gone"].append((t, p, avg, mk, a, ts, _mid_or_cost(ma, t, avg)))
            for t, (p, avg, _mk) in cur[1].items():
                if t not in pa:
                    out["came"].append((t, ts, p, avg))
            if out["switch"] is None and cur[3] and not was:
                out["switch"] = (ts, _rebase(cur[1], cur[2]))
        prev = cur
    for path in paths:
        t0, more = time.time(), True
        for r in iter_jsonl(path):
            more = _marks_rows(r, until, snaps, mids, on_last)
            if not more:
                break
            if len(snaps) > 12:
                close(min(snaps))
        log(f"read {os.path.basename(path)} for its mid-price totals in {time.time() - t0:.0f}s")
        if not more:
            break
    for ts in sorted(snaps):
        close(ts)
    return out


def _read_marks_live(path: str, max_ts, live, whole: bool):
    """parse_marks_file's rows for a plain file, read on from the state the
    last call saved in `live` (a LiveCheckpoints): (snaps, mids, on_last).
    The state saved is every row up to the first one stamped after max_ts;
    a later row that is not (the file is in time order, so there is none
    in practice) is read too, and then nothing is saved: the next call reads
    the file whole."""
    e = live.get(path, max_ts)
    if e is not None:
        (snaps, mids, on_last), offset = e
    else:
        snaps, mids, on_last, offset = defaultdict(dict), defaultdict(dict), set(), 0
    lines = _Lines(path, offset, whole)
    stop = None                  # the offset of the first row after max_ts
    late_rows = False
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if stop is None:
            if not _marks_rows(r, max_ts, snaps, mids, on_last):
                stop = lines.start
        elif _marks_rows(r, max_ts, snaps, mids, on_last):
            late_rows = True
    if late_rows:
        live.drop(path)
    else:
        live.put(path, (snaps, mids, on_last), lines.end if stop is None else stop, max_ts)
    return snaps, mids, on_last


def parse_marks_file(path: str, keep_hours: bool, queries=None, max_ts: float = None,
                     fine_from: float = None, live=None, whole: bool = False):
    """One marks day file ->
         totals  [(snap_ts, unrealized $, n_positions, gross $ at risk)]
         hours   {utc_hour: (snap_ts, {ticker: (pos, avg_c, mark_c)})} -- the FIRST
                 snapshot at or after each hour boundary (keep_hours only)
         last    (snap_ts, {ticker: (pos, avg, mark)}) -- the newest snapshot
         first   the oldest snapshot, same shape (the file-boundary diff)
         gone    [(ticker, pos, avg, mark, last_seen_ts, first_missing_ts,
                 the bot's own mark or the cost)]
         came    [(ticker, first_seen_ts, pos, avg)] between consecutive snapshots
         edges   {et_midnight_ts: (snap_ts, book)} -- first snapshot of each ET day
         fine    [(snap_ts, book)] every snapshot at or after fine_from, oldest
                 first (the Movers' short windows)
         switch  (snap_ts, rebase) of the first snapshot valued at the last
                 trade that follows one valued at the mark, else None
         lastkey (first snapshot valued at the last trade?, newest one?,
                 the first snapshot's rebase)
         last_mids {ticker: the bot's own mark} of the newest snapshot
         dmid    [(snap_ts, $ at the bot's own marks less $ as valued)]
    A position is valued at Kalshi's last trade when its row carries one
    (last_cents, at or after LAST_TRADE_FROM), as the portfolio email and
    Kalshi's own portfolio_value value it, else at
    the bot's own mark (mark_cents: the external mid, or the last trade
    clamped inside a wide or one-sided book): "mark" in a book is that value.
    A rebase is {ticker: ($ value at the last trade less $ at the mark,
    cents of last trade less mark or None)}: what the change of basis alone
    moves, kept out of every P&L that spans it (Builder.rebase_in).
    `queries` {key: (ticker, target_ts[, max_lag])} is answered in place with
    the bot's own mark of the first snapshot at or after target_ts (within
    max_lag, default MARKOUT_MAX_LAG): the fill mark-outs, which measure the
    book moving against a fill and stay on the mark. They are resolved while
    the rows are in memory.

    live (a LiveCheckpoints): read a plain file's rows on from where the last
    call stopped (_read_marks_live); everything below runs on all of them,
    as for a whole read. whole: a last line with no newline yet waits."""
    if live is not None and not imm_logfiles.is_gz(path):
        snaps, mids, on_last = _read_marks_live(path, max_ts, live, whole)
    else:
        snaps = defaultdict(dict)
        mids = defaultdict(dict)        # the bot's own marks, for the mark-outs
        on_last = set()                 # snapshots whose rows carry last_cents
        for r in iter_jsonl(path):
            _marks_rows(r, max_ts, snaps, mids, on_last)
    order = sorted(snaps)

    def rebase(ts):
        return _rebase(snaps[ts], mids[ts])
    switch = next(((b, rebase(b)) for a, b in zip(order, order[1:])
                   if b in on_last and a not in on_last), None)
    lastkey = ((order[0] in on_last, order[-1] in on_last,
                rebase(order[0]) if order[0] in on_last else {}) if order else None)
    totals, hours = [], {}
    for ts in order:
        book = snaps[ts]
        u = gross = 0.0
        for pos, avg, mk in book.values():
            if mk is not None:
                u += pos * (mk - avg) / 100.0
            gross += (pos * avg if pos > 0 else -pos * (100.0 - avg)) / 100.0
        totals.append((ts, round(u, 4), len(book), round(gross, 2)))
        h = int(ts // 3600)
        if keep_hours and h not in hours:
            hours[h] = (ts, book)
    last = (order[-1], snaps[order[-1]]) if order else (0.0, {})
    first = (order[0], snaps[order[0]]) if order else (0.0, {})
    # the first snapshot after each ET midnight in the file: the day edges every
    # past day's P&L is measured between (kept for the whole history, unlike
    # the hourly detail)
    edges = {}
    for a, b in zip(order, order[1:]):
        da = datetime.fromtimestamp(a, ET).date()
        db = datetime.fromtimestamp(b, ET).date()
        if db > da:
            edges[et_midnight(db)] = (b, snaps[b])
    # positions leaving / entering the book between consecutive snapshots:
    # the raw material for spotting a position that left with no record
    gone, came = [], []
    for a, b in zip(order, order[1:]):
        pa, pb = snaps[a], snaps[b]
        for t, (p, avg, mk) in pa.items():
            if t not in pb:
                gone.append((t, p, avg, mk, a, b, _mid_or_cost(mids[a], t, avg)))
        for t, (p, avg, _mk) in pb.items():
            if t not in pa:
                came.append((t, b, p, avg))
    if queries:
        # per ticker: sorted [(ts, mark)] only for tickers queried
        want = defaultdict(list)
        for key, q in queries.items():
            want[q[0]].append((q[1], q[2] if len(q) > 2 else MARKOUT_MAX_LAG, key))
        for t, lst in want.items():
            series = [(ts, mids[ts][t]) for ts in order if mids[ts].get(t) is not None]
            if not series:
                continue
            stamps = [s[0] for s in series]
            for target, lag, key in lst:
                i = bisect.bisect_left(stamps, target)
                if i < len(series) and series[i][0] - target <= lag:
                    queries[key] = ("ok", series[i][1], series[i][0])
    fine = ([(ts, snaps[ts]) for ts in order if ts >= fine_from]
            if fine_from is not None else [])
    return {"totals": totals, "hours": hours if keep_hours else {}, "last": last,
            "first": first, "gone": gone, "came": came, "edges": edges, "fine": fine,
            "switch": switch, "lastkey": lastkey,
            "last_mids": dict(mids[order[-1]]) if order else {},
            "dmid": [(ts, _mid_less_val(snaps[ts], mids[ts])) for ts in order]}


# ----------------------------------------------------------------------------
# Loaders for the small sinks
# ----------------------------------------------------------------------------

# One booking the realized log holds twice (Jack 2026-12-18: "Yes", to "Should I fix
# the dashboard so it drops a second bot's duplicate settlement bookings and rebuild
# 12/17?"). On 2026-12-17 two bots ran on the account (runs d3be0d67 and 3cf29701) and
# each booked the same settlements at 13:44-13:47Z: 37 rows, $1,768.04, on 35 markets.
# The day read trading +$2,573 where +$805 happened, and the excess, having no carry
# behind it, showed as "New fills" +$1,267. A row repeats an earlier one when another
# RUN wrote the same market, the same delta, the same position after and the same
# running total within REALIZED_DUP_SECS: the same total after the same delta means
# both started from the same state and booked the same event. One run never repeats a
# row (its total moves on). Over 2026-09-06..12-18 (17,883 rows) this drops those 37
# rows and nothing else; the pairs were 5 to 14 minutes apart. Off:
# IMM_DASH_REALIZED_DEDUPE=0.
REALIZED_DUP_SECS = 1800.0


def realized_dedupe_on() -> bool:
    return os.environ.get("IMM_DASH_REALIZED_DEDUPE", "1").strip() != "0"


def load_realized(first_day: str, dropped=None):
    """[(ts, ticker, event, delta $)], without a booking a second run repeated (above).
    `dropped`: a list that receives each row left out, as (ts, ticker, delta $, run)."""
    recs = []
    for _d, p in day_files("realized", "jsonl", first_day):
        for r in iter_jsonl(p):
            ts = iso_ts(r.get("ts"))
            t = r.get("ticker")
            if ts and t:
                key = None
                run = r.get("run_id")
                d = _f(r.get("realized_delta_dollars"))
                if (run and abs(d) > 1e-9 and r.get("pos_after") is not None
                        and r.get("realized_total_dollars") is not None):
                    key = (t, round(d, 6), round(_f(r.get("pos_after")), 6),
                           round(_f(r.get("realized_total_dollars")), 6))
                recs.append((ts, t, r.get("event_ticker") or event_of(t), d, key, run))
    recs.sort(key=lambda x: x[:4])
    dedupe = realized_dedupe_on()
    out, first, n, usd = [], {}, 0, 0.0
    for ts, t, ev, d, key, run in recs:
        if dedupe and key is not None:
            prev = first.get(key)
            if prev is not None and prev[1] != run and ts - prev[0] <= REALIZED_DUP_SECS:
                n += 1
                usd += d
                if dropped is not None:
                    dropped.append((ts, t, d, run))
                continue
            first[key] = (ts, run)
        out.append((ts, t, ev, d))
    if n:
        log(f"realized: {n} row(s), ${usd:,.2f}, booked a second time by another run "
            f"within {REALIZED_DUP_SECS / 60:.0f} min -- left out (IMM_DASH_REALIZED_DEDUPE=0 keeps them)")
    return out


def load_fills(first_day: str):
    out, seen = [], set()
    for _d, p in day_files("fills", "jsonl", first_day):
        for r in iter_jsonl(p):
            ts = _f(r.get("ts"))
            t = r.get("ticker")
            if not ts or not t:
                continue
            side = r.get("our_book_side")
            if side not in ("bid", "ask"):
                sa = (r.get("side"), r.get("action"))
                side = "bid" if sa in (("yes", "buy"), ("no", "sell")) else "ask"
            px = _f(r.get("yes_price_cents"))
            cnt = _f(r.get("count"))
            fid = r.get("fill_id") or f"{t}:{ts}:{cnt}"
            # the sink writes a fill twice now and then around the UTC file
            # roll (14 of 8,236 rows 9/6-9/29); Kalshi's fill id is unique
            if fid in seen:
                continue
            seen.add(fid)
            # the external book the bot read the cycle before the fill (the
            # context the order was priced on): its mid is the edge's
            # reference. Only a live two-sided book has one (99% of maker
            # fills), and -- the bot's own mark rule -- not a book 50c+ wide
            # (KXSPRLVL 37 x 88 on 10/1 put a 91c sale "28c over mid")
            xb, xa = _f(r.get("ext_bid"), None), _f(r.get("ext_ask"), None)
            mid = ((xb + xa) / 2.0 if (xb is not None and xa is not None and 0 < xb < xa < 100
                                        and xa - xb < EDGE_MAX_SPREAD) else None)
            out.append({
                "id": fid, "ts": ts, "t": t,
                "ev": r.get("event_ticker") or event_of(t), "side": side, "px": px,
                "n": cnt, "taker": bool(r.get("is_taker")), "pad": bool(r.get("is_pad")),
                "scan": bool(r.get("is_scan")),
                "pos0": _f(r.get("pos_before")), "pos1": _f(r.get("pos_after")),
                "bid": r.get("ext_bid"), "ask": r.get("ext_ask"), "mid": mid,
                "age": r.get("order_age_secs"),
                # when the bot BOOKED it (fills are polled ~1s into a cycle);
                # a snapshot stamped at that cycle's start already holds it
                "cyc": _f(r.get("cycle_ts"), None),
            })
    out.sort(key=lambda x: x["ts"])
    return out


def load_settlements(first_day: str):
    out = []
    for _d, p in day_files("settlements", "jsonl", first_day):
        for r in iter_jsonl(p):
            ts = iso_ts(r.get("ts"))
            t = r.get("ticker")
            if ts and t:
                out.append({"ts": ts, "t": t, "ev": r.get("event_ticker") or event_of(t),
                            "result": r.get("result"), "px": r.get("settle_price_cents"),
                            "pos": _f(r.get("own_pos_at_settle")),
                            "avg": _f(r.get("own_avg_cents")),
                            "real": _f(r.get("market_realized_dollars"))})
    out.sort(key=lambda x: x["ts"])
    return out


def returns_on() -> bool:
    return os.environ.get("IMM_DASH_RETURNS", "1").strip() != "0"


def read_take_backs(path: str, offset: int = 0):
    """([{"ts", "t", "pos", "avg"}] of each dropped lot the bot's log books
    back after byte `offset`, the offset read to: the end of the last whole
    line)."""
    rows = []
    with open(path, "rb") as f:
        if offset > os.fstat(f.fileno()).st_size:
            offset = 0                    # another file under the same name
        while True:
            f.seek(offset)
            buf = f.read(TAKE_BACK_CHUNK)
            end = buf.rfind(b"\n") + 1
            if not end:
                return rows, offset
            i = buf.find(TAKE_BACK_KEY, 0, end)
            while i >= 0:
                b = buf.find(b"\n", i)
                m = TAKE_BACK_RX.match(buf[buf.rfind(b"\n", 0, i) + 1:b].decode("utf-8", "replace"))
                if m:                     # not the lines that say a lot was NOT taken back
                    rows.append({"ts": datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S")
                                 .replace(tzinfo=timezone.utc).timestamp(),
                                 "t": m[2], "pos": float(m[3]), "avg": float(m[4])})
                i = buf.find(TAKE_BACK_KEY, b, end)
            offset += end


def pair_take_backs(settlements, rows) -> None:
    """Each booked-back lot to the newest drop of it before that time: the
    drop's settlement row gets "back", the lot's row."""
    drops = [s_ for s_ in settlements if s_["result"] == "manual_offset"]
    for s_ in drops:
        s_.pop("back", None)
    for r in sorted(rows, key=lambda r: r["ts"]):
        for s_ in reversed(drops):
            if (s_["t"] == r["t"] and s_["ts"] < r["ts"] and "back" not in s_
                    and abs(s_["pos"] - r["pos"]) <= LOT_TOL):
                s_["back"] = r
                break


def load_toxic(first_day: str):
    out = []
    for _d, p in day_files("toxic_halts", "jsonl", first_day):
        for r in iter_jsonl(p):
            r["ts"] = _f(r.get("ts"))
            out.append(r)
    out.sort(key=lambda x: x["ts"])
    return out


def load_guards(now: float):
    """Current guard holds from guard_skips_*.jsonl, replayed within the NEWEST
    run only (a restart re-emits `enter` for every held ticker, and cannot
    emit `clear` for one it no longer manages). Returns (holds, counts_today,
    run_id) with holds {ticker: {guard, since, inputs, bid, ask}}."""
    files = day_files("guard_skips", "jsonl",
                      datetime.fromtimestamp(now - 2 * 86400, timezone.utc).strftime("%Y-%m-%d"))
    rows = []
    for _d, p in files[-2:]:
        rows.extend(iter_jsonl(p))
    if not rows:
        return {}, {}, None
    run = rows[-1].get("run_id")
    holds = {}
    entered = Counter()
    today0 = et_midnight(datetime.fromtimestamp(now, ET).date())
    for r in rows:
        ts = iso_ts(r.get("ts"))
        kind = r.get("kind")
        if kind == "enter" and ts >= today0 and r.get("prev") is None:
            entered[r.get("guard")] += 1
        if r.get("run_id") != run:
            continue
        t = r.get("ticker")
        if kind in ("enter", "snapshot") and t:
            prev = holds.get(t)
            since = prev["since"] if prev and prev["guard"] == r.get("guard") else ts
            holds[t] = {"guard": r.get("guard"), "since": since, "inputs": r.get("inputs") or {},
                        "bid": r.get("ext_bid"), "ask": r.get("ext_ask")}
        elif kind == "clear" and t:
            holds.pop(t, None)
    return holds, dict(entered), run


def read_last_snapshot(prefix: str = "selection_snapshot"):
    """Rows of the newest hourly selection_snapshot block (all candidates the
    bot scored, with decision + modelled yield). Reads the file tail only."""
    files = day_files(prefix, "jsonl", "2000-01-01")
    for _d, path in reversed(files[-2:]):
        try:
            size = imm_logfiles.orig_size(path)
        except OSError:
            continue
        span = 8 << 20
        while True:
            start = max(0, size - span)
            with imm_logfiles.open_bin(path) as f:
                f.seek(start)
                blob = f.read()
            lines = blob.split(b"\n")
            if start > 0:
                lines = lines[1:]
            rows = []
            for ln in lines:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rows.append(json.loads(ln))
                except ValueError:
                    continue
            if not rows:
                break
            last_ts = rows[-1].get("ts")
            block = [r for r in rows if r.get("ts") == last_ts]
            covered = start == 0 or rows[0].get("ts") != last_ts
            if covered or span >= size:
                return block, iso_ts(last_ts)
            span *= 2
    return [], 0.0


def load_credits():
    """(rows [(credit_date, event, amount)], calibration dict)."""
    rows = []
    try:
        with open(os.path.join(STATUS_DIR, "reward_credits.csv"), newline="",
                  encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.append((r.get("credit_date") or "", r.get("event_ticker") or "",
                             _f(r.get("amount"))))
    except (OSError, ValueError, KeyError):
        rows = []
    return rows, load_json(os.path.join(STATUS_DIR, "reward_calibration.json"))


def launcher_env() -> dict:
    """The env the live launcher hands the bot, the names it sets: read by
    imm_launcher_env ($ProbeEnv, the cmd line's IMM_POLL_SECS and, since
    2026-11-30, env_overrides.txt's size overrides; a name it unsets is left
    out). LAUNCHER_PATH first, then the live box's own launcher."""
    import imm_launcher_env
    for path in (LAUNCHER_PATH, r"C:\Users\jackd\Documents\KL\run_incentive_mm.ps1"):
        env = imm_launcher_env.launcher_env(path, os.path.join(STATUS_DIR, "env_overrides.txt"))
        if env:
            return imm_launcher_env.set_values(env)
    return {}


# ----------------------------------------------------------------------------
# API sections (cached): programs feed, quote-gaps estimator, upcoming programs
# ----------------------------------------------------------------------------

def _kalshi_markets(tickers):
    """{ticker: market record} via kalshi_reads (signed, paced)."""
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get
    out = {}
    for i in range(0, len(tickers), 50):
        js = kalshi_get("/markets", {"tickers": ",".join(tickers[i:i + 50]), "limit": 50})
        for m in js.get("markets") or []:
            out[m.get("ticker")] = m
    return out


def _kalshi_event(ev):
    """{"mutually_exclusive", "markets"} for one Kalshi event (signed GET
    /events/{ev} with its markets), or None when Kalshi has no such event."""
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get
    try:
        js = kalshi_get(f"/events/{ev}", {"with_nested_markets": "true"})
    except Exception as e:
        if getattr(e, "status", None) == 404:
            return None
        raise
    e = js.get("event") or {}
    if not e:
        return None
    return {"mutually_exclusive": e.get("mutually_exclusive"),
            "markets": e.get("markets") or js.get("markets") or []}


def _kalshi_series_list():
    """Every Kalshi series record (GET /series: ~15k in one ~19 MB response)."""
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get
    return (kalshi_get("/series", {}) or {}).get("series") or []


def _import_imm():
    """(imm_quote_gaps, incentive_mm) with the launcher env mirrored first, or
    (None, None). imm_quote_gaps must be imported BEFORE incentive_mm."""
    global _imm_mod
    try:
        sys.path.insert(0, HERE)
        import imm_quote_gaps as gaps   # noqa: E402  (mirrors $ProbeEnv)
        import incentive_mm as imm      # noqa: E402
        _imm_mod = imm
        return gaps, imm
    except Exception as e:
        log(f"! incentive_mm import failed ({e!r}); API sections off")
        return None, None


def _api_cache_path(name: str) -> str:
    return os.path.join(CACHE_DIR, f"api_{name}.pkl")


def _api_due(name: str, ttl_min: float, force: bool) -> bool:
    """True when _api_cached(name, ttl_min, force, ...) would refresh now:
    forced, no cache, or the cached read older than its TTL."""
    if force:
        return True
    try:
        with open(_api_cache_path(name), "rb") as f:
            old = pickle.load(f)
        return not (time.time() - old["at"] < ttl_min * 60)
    except Exception:
        return True


def _api_cached(name: str, ttl_min: float, force: bool, fn, later=None):
    """(value, fetched_at, error). Serves the cache inside its TTL; on a
    failed refresh serves the stale value with the error attached.

    later (a list): past the TTL, serve the stale value and add (name, fn)
    to the list instead of refreshing here; the build refreshes them after
    the page is written (Builder.refresh_later), so the next build has
    them. These refreshes took 7-190 s (unquoted 424 s) inside the build
    (Jack 2026-12-12: "make the build faster so it doesn't take 20 min").
    With no cache yet, or force, it refreshes here as before."""
    path = _api_cache_path(name)
    old = None
    try:
        with open(path, "rb") as f:
            old = pickle.load(f)
    except Exception:
        old = None
    if old and not force and time.time() - old["at"] < ttl_min * 60:
        return old["val"], old["at"], None
    if old and not force and later is not None:
        later.append((name, fn))
        return old["val"], old["at"], None
    try:
        t0 = time.time()
        val = fn()
        log(f"api {name}: refreshed in {time.time() - t0:.1f}s")
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path + ".tmp", "wb") as f:
            pickle.dump({"at": time.time(), "val": val}, f)
        os.replace(path + ".tmp", path)
        return val, time.time(), None
    except Exception as e:
        log(f"! api {name} failed: {e!r}")
        if old:
            return old["val"], old["at"], repr(e)
        return None, 0.0, repr(e)


EVENT_STARTS_CACHE = "event_starts.pkl"
_http_session = None


def _http_get_json(url: str):
    """EventStartResolver's GET on one kept-alive session. The bot's default
    is a bare requests.get: a new TLS context per call, which loads the CA
    bundle each time (~0.44 s here) -- 55 of the 62 s a programs refresh took
    once ~98 NFL ladder / escalator events needed ESPN kickoffs (2026-10-02).
    The bot's own headers (Nasdaq 403s a minimal UA), timeout and errors."""
    global _http_session
    if _http_session is None:
        import requests
        _http_session = requests.Session()
        _http_session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/124.0 Safari/537.36",
            "Accept": "application/json"})
    r = _http_session.get(url, timeout=10)
    r.raise_for_status()
    return r.json()


def event_start_resolver(imm):
    """incentive_mm.EventStartResolver on the shared session, with the answers
    of earlier builds: a fresh resolver per refresh re-asked ESPN for every
    sports event every 30 minutes. Entries keep the resolver's own expiry (6 h
    found, 30 min not found), and hand-set overrides are still read before
    the cache (resolve() checks them first)."""
    res = imm.EventStartResolver(http_get_json=_http_get_json)
    try:
        with open(os.path.join(CACHE_DIR, EVENT_STARTS_CACHE), "rb") as f:
            kept = pickle.load(f)
        now = time.time()
        res.cache.update({k: v for k, v in kept.items() if v[0] > now})
    except Exception:
        pass                              # no cache yet, or unreadable: ask again
    return res


def save_event_starts(res) -> None:
    now = time.time()
    keep = {k: v for k, v in res.cache.items() if v[0] > now}
    path = os.path.join(CACHE_DIR, EVENT_STARTS_CACHE)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path + ".tmp", "wb") as f:
            pickle.dump(keep, f)
        os.replace(path + ".tmp", path)
    except OSError as e:
        log(f"! event-start cache not saved: {e!r}")


def fetch_programs(gaps, imm, now_utc):
    """{event: rec} of every active liquidity program, rolled up per event
    (send_imm_new_programs.roll_up_events), with pool/day, window, target."""
    import send_imm_new_programs as snp
    client = imm.build_client()
    rows = snp.fetch_programs_raw(client)
    events, _skipped = snp.roll_up_events(rows, now_utc)
    try:
        imm.reload_hot_files(now_utc)   # every file the bot hot-loads, by its own list
    except Exception as e:              # noqa: BLE001
        log(f"! reload_hot_files failed ({e!r:.80}); the allowlist may read narrow")
    resolver = event_start_resolver(imm)
    state = load_json(os.path.join(STATUS_DIR, "imm_state.json"))
    quoted = set(state.get("selected_tickers") or [])
    # Kalshi's own event title, fetched once per event (GET /events/{ticker}),
    # biggest pools first, TITLE_BUDGET per refresh; kept across refreshes
    titles_path = os.path.join(CACHE_DIR, "event_titles.json")
    titles = load_json(titles_path, {})
    # events the page will show as new launches go first
    reg = load_json(os.path.join(DASH_DIR, "programs_seen.json"), {})
    recent_cut = now_utc.timestamp() - 7 * 86400
    todo = sorted((ev for ev in events if ev not in titles),
                  key=lambda ev: (reg.get(ev, now_utc.timestamp()) < recent_cut,
                                  -events[ev]["pool_total"]))
    # a cold cache fetches the new launches in one go; steady state is a handful
    todo = todo[:TITLE_BUDGET * (4 if len(titles) < 200 else 1)]
    for ev in todo:
        try:
            titles[ev] = gaps.event_title(client, ev, "")
        except Exception:
            titles[ev] = ""
    if todo:
        live = set(events)
        titles = {k: v for k, v in titles.items() if k in live}
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(titles_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(titles, f)
            os.replace(titles_path + ".tmp", titles_path)
        except OSError:
            pass
    out = {}
    # a far CPI event with no fair right now is the bot's far market, not Jack's CPI stop
    # (send_imm_new_programs.far_cpi_cell, 12/10): read as "blocked", the new-launch flags
    # took it for a standing decision (_deliberate)
    far_cpi = snp.far_cpi_reader(client, resolver, now_utc)
    for ev, rec in events.items():
        try:
            bot = snp.bot_status(rec, quoted, resolver, now_utc, far_cpi=far_cpi)
        except Exception as e:
            bot = f"? ({type(e).__name__})"
        try:
            what = gaps.describe_event(ev, titles.get(ev, ""))
        except Exception:
            what = titles.get(ev, "")
        out[ev] = {
            "event": ev, "series": rec["series"], "n": len(rec["tickers"]),
            "n_live": len(rec["live_tickers"]), "pool_day": round(rec["pool_day"], 2),
            "pool_total": round(rec["pool_total"], 2), "start": rec["start"].timestamp(),
            "end": rec["end"].timestamp(), "target": rec["target"], "bot": bot,
            "what": what, "tickers": sorted(rec["tickers"]),
        }
    save_event_starts(resolver)
    return out


def fetch_gaps(gaps, imm, now_utc, extra=None):
    """The 7:20 email's classify_and_estimate: every unquoted paying market,
    why it is not quoted, and what the bot's ladder would earn (bounded
    book reads), rolled up per event. `extra` {event: [tickers]} names
    newly launched events to estimate as well -- the email's detail budget
    goes to allowlisted markets first, so a new series outside the allowlist
    usually comes back with no estimate at all."""
    client = imm.build_client()
    bot = imm.IncentiveMarketMaker(client, live=False)
    rows, ctx = gaps.classify_and_estimate(client, bot, now_utc)
    extra_est = estimate_events(gaps, imm, bot, client, extra or {}, now_utc,
                                skip={d["event"] for d in rows if d.get("est") is not None})
    out = []
    for d in rows:
        end = d.get("end")
        out.append({"event": d["event"], "series": d["series"], "n": d["n"],
                    "n_est": d["n_est"], "pool": round(d["pool"], 2),
                    "est": (round(d["est"], 2) if d.get("est") is not None else None),
                    "yld": d.get("yld"), "partial": bool(d.get("partial")),
                    "end": end.timestamp() if end is not None else None,
                    "reason": d.get("reason") or "", "title": d.get("fallback_title") or ""})
    ctx = {k: v for k, v in ctx.items() if isinstance(v, (int, float, str, bool))}
    return {"rows": out, "ctx": ctx, "extra": extra_est}


EXTRA_PER_EVENT = int(os.environ.get("IMM_DASH_EXTRA_PER_EVENT", "3"))
EXTRA_MAX_BOOKS = int(os.environ.get("IMM_DASH_EXTRA_MAX_BOOKS", "120"))


def estimate_events(gaps, imm, bot, client, extra, now_utc, skip=frozenset()):
    """{event: {est, yld, n_est, n_tried}}: the bot's own estimator on the
    biggest-pool markets (EXTRA_PER_EVENT) of each named event, the same
    build_meta + _estimate_candidate_yield path the 7:20 email uses, bounded
    at EXTRA_MAX_BOOKS book reads. A modelled figure: it assumes the bot's
    standard ladder, full coverage, and no competitor response."""
    if not extra:
        return {}
    programs = bot.fetch_programs() or {}
    ranked = []
    for ev, tickers in extra.items():
        if ev in skip:
            continue
        tks = [t for t in tickers if t in programs and programs[t].get("dollars_per_day", 0) > 0]
        tks.sort(key=lambda t: -programs[t]["dollars_per_day"])
        if tks:
            ranked.append((-sum(programs[t]["dollars_per_day"] for t in tks), ev, tks))
    ranked.sort()                      # the biggest pools get the book budget first
    want = {ev: tks[:EXTRA_PER_EVENT] for _p, ev, tks in ranked}
    details = gaps.bulk_market_details(client, [t for v in want.values() for t in v])
    out, books = {}, 0
    for ev, tks in want.items():
        est = exp = 0.0
        n_est = 0
        for t in tks:
            if books >= EXTRA_MAX_BOOKS:
                break
            m = details.get(t)
            if not m or m.get("status") not in ("active", "open"):
                continue
            try:
                imm.ensure_family_override(imm.series_of(t))
                meta = gaps.build_meta(bot, t, programs[t], m, now_utc)
                books += 1
                if bot._estimate_candidate_yield(meta, []):
                    est += float(meta.est_dollars_per_day or 0.0)
                    x = float(getattr(meta, "est_exposure_dollars", 0.0) or 0.0) or \
                        float(getattr(meta, "est_collateral_dollars", 0.0) or 0.0)
                    exp += x
                    n_est += 1
            except Exception as e:           # one bad market must not cost the rest
                log(f"! extra estimate failed for {t}: {e!r}")
        if n_est:
            out[ev] = {"est": round(est, 2), "yld": (est / exp if exp > 0 else None),
                       "n_est": n_est, "n_tried": len(tks)}
    log(f"extra estimates: {len(out)} of {len(want)} new events, {books} book reads")
    return out


def fetch_unquoted(gaps, imm, now_utc, rows):
    """imm_unquoted.score_all on the gap list's "not in allowlist" series --
    the weekly email's estimates, tapes and calls -- bounded for a 10-minute
    build (UNQUOTED_MAX_BOOKS, UNQUOTED_TAPE_SERIES). Each row gains its
    dashboard family and its tape in cents a contract."""
    import imm_unquoted as iu
    if not rows:
        raise RuntimeError("no gap list to score yet")
    res = iu.score_all(rows, now_utc, imm=imm, gaps_mod=gaps, max_books=UNQUOTED_MAX_BOOKS,
                       cache_path=os.path.join(CACHE_DIR, iu.TAPE_CACHE_NAME),
                       tape_budget=UNQUOTED_TAPE_SERIES,
                       blocked=True)        # their own list: the overrides email and the review read it
    for r in res["rows"] + (res.get("blocked") or []):
        r["fam"] = family_of(r["series"], r.get("category") or "")[0]
        r["tape_c"] = iu.tape_cents(r.get("tape"))
        r["tape_txt"] = iu.tape_text(r.get("tape"))
        r["promising"] = iu.promising(r)
    prom = [r for r in res["rows"] if r.get("promising")]
    if UNQUOTED_90D and prom:
        t0 = time.time()
        iu.price_90d(prom, STATUS_DIR, t0)      # its own failure leaves "x1_90d" None
        log(f"unquoted: {sum(1 for r in prom if r.get('x1_90d') is not None)} of {len(prom)} promising series "
            f"priced over 90 days in {time.time() - t0:.1f}s")
    return res


def fetch_upcoming(gaps, imm, now_utc, active):
    """The Events section's upcoming half: imm_upcoming's assessment (the
    7am new-programs email's "Upcoming programs"), one row per series, the
    datetimes as epochs. active = every market paying now (its next period
    is a renewal, not listed)."""
    import imm_upcoming as iu
    client = imm.build_client()
    up = iu.build(client, set(active), now_utc)
    rows = []
    for e in up["rows"]:
        rows.append({
            "series": e["series"], "label": e["label"], "events": e["events"][:40],
            "n_ev": len(e["events"]), "n": e["n"], "n_yes": e["n_yes"],
            "n_maybe": e["n_maybe"], "n_no": e["n_no"], "kind": e["kind"],
            "why_maybe": e["why_maybe"], "why_no": e["why_no"], "quote": iu.quote_cell(e),
            "pool": round(e["pool"], 2), "pool_day": round(e["pool_day"], 2),
            "start": e["start"].timestamp(), "end": e["end"].timestamp(),
            "est": round(e["est_total"], 2),
            "est_day": None if e["est_day"] is None else round(e["est_day"], 2),
            "est_src": e["est_src"]})
    try:
        what = upcoming_what(client, gaps, rows)
    except Exception as e:
        log(f"! upcoming titles failed ({e!r:.80})")
        what = {}
    for r in rows:
        r["what"] = what.get(r["series"], "")
    return {"rows": rows, "renewals": list(up["renewals"]), "n_new": up["n_new_markets"],
            "n_events": up["n_events"], "books": up["books"],
            "horizon_days": up["horizon_days"]}


def _what_key(r: dict) -> str:
    """The title a Starting soon row reads: its one event's, or for a series
    with several events the series' own (an event title names one of them)."""
    return r["events"][0] if r.get("n_ev", len(r["events"])) == 1 else "series:" + r["series"]


def upcoming_what(client, gaps, rows: list) -> dict:
    """{series: one clause saying what it is} for the Starting soon rows (Jack
    2026-11-23: "make it more clear what each event is"): Kalshi's event
    title (GET /events/{ticker}) for a one-event series, the series title (GET
    /series/{ticker}) for one with several, through describe_event as the
    quoting-now table words its events. Kalshi's title comes first: the
    family wording names the kind, not the city or the dates
    (KXRAINSNYC-25NOV26-29NOV26 read "Whether it rains in a city that day");
    a one-event series whose event read is empty (a ticker with no dash,
    KXSLOVENIAZIURS) reads its series title. Kept in
    cache/upcoming_titles.json across refreshes; the quotable rows first,
    TITLE_BUDGET reads a refresh; a failed read is retried on the next
    refresh."""
    path = os.path.join(CACHE_DIR, "upcoming_titles.json")
    cache = load_json(path, {})
    keys = {r["series"]: _what_key(r) for r in rows}
    series_of_key = {k: s for s, k in keys.items()}

    def series_title(s):
        return str(((client.get(f"/series/{s}") or {}).get("series") or {})
                   .get("title") or "").strip()
    order = sorted(rows, key=lambda r: (r["kind"] == "no", r["start"]))
    todo = [k for k in dict.fromkeys(keys[r["series"]] for r in order) if not cache.get(k)]
    todo = todo[:TITLE_BUDGET]
    for k in todo:
        title = ""
        try:
            title = series_title(k[7:]) if k.startswith("series:") else                 gaps.event_title(client, k, "")
        except Exception:
            title = ""
        if not title and not k.startswith("series:"):
            try:
                title = series_title(series_of_key[k])
            except Exception:
                title = ""
        cache[k] = title
    kept = {k: v for k, v in cache.items() if k in set(keys.values())}
    if todo or len(kept) < len(cache):
        cache = kept
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(cache, f)
            os.replace(path + ".tmp", path)
        except OSError:
            pass
    out = {}
    for s, k in keys.items():
        title = cache.get(k, "")
        if title:
            out[s] = title if len(title) <= 90 else title[:87] + "..."
            continue
        base = k[7:] if k.startswith("series:") else k
        try:
            d = gaps.describe_event(base, "")
        except Exception:
            d = ""
        # no title and no family wording: the ticker line says it
        out[s] = "" if d == base.split("-")[0] else d
    return out


def account_now(D: dict, now: float, pre=None) -> dict:
    """The whole account now, read the way the 7am portfolio email reads it
    (send_portfolio_digest.build_portfolio -> day_split -> account_summary):
    the account value, total profit, and the day by bot since the newest 7am
    snapshot -- this morning's, or yesterday's before the email has run. D
    is this build's model: the IMM's own book (imm_book_events). No
    unpaid-rewards scan. The digest's log lines stay out of the task log;
    its "!" lines come back as "warn".

    pre: an AccountRead started with the build. Its Kalshi read (and its
    time, `now`) stands in for build_portfolio here; it raises what that
    read raised."""
    import contextlib
    import send_portfolio_digest as spd
    if pre is not None:
        now = pre.now
    now_utc = datetime.fromtimestamp(now, timezone.utc)
    today = now_utc.astimezone(ET).date()
    buf = io.StringIO()
    if pre is not None:
        pf, text = pre.result()
        buf.write(text)
        log(f"account read ran beside the build: {pre.took:.1f}s, the page waited "
            f"{pre.waited:.1f}s for it")
    with contextlib.redirect_stdout(buf):
        if pre is None:
            pf = spd.build_portfolio(now_utc, prior_before=(today + timedelta(days=1)).isoformat(),
                                     with_unpaid=False)
        out = spd.account_summary(pf, spd.day_split(
            pf, spd.imm_book_events(D, today.isoformat(), pf.get("ev_map"))))
    warn = [m for m in (ln.split("Z ", 1)[-1] for ln in buf.getvalue().splitlines())
            if m.startswith("!")]
    if warn:
        out["warn"] = warn[:5]
    try:            # the cash chart's part never costs the account card
        out["cash"] = cash_extras(pf, now)
    except Exception as e:
        log(f"! cash chart: the account read's cash part failed ({e!r})")
    return out


class _ThreadStdout:
    """sys.stdout while an AccountRead runs: its thread's writes go to the
    read's own buffer, every other thread's to the stream it stands in for
    (the task log). A None stream (pythonw with no --log) drops them, as
    print does."""

    def __init__(self, base, buf):
        self.base, self.buf, self.ident = base, buf, None

    def write(self, s):
        if threading.get_ident() == self.ident:
            return self.buf.write(s)
        return self.base.write(s) if self.base is not None else len(s)

    def flush(self):
        if threading.get_ident() != self.ident and self.base is not None:
            self.base.flush()

    def __getattr__(self, k):
        return getattr(self.base, k)


class AccountRead:
    """The account read's Kalshi part -- send_portfolio_digest.build_portfolio,
    ~12 s a build, most of it the client's 100 ms pacing between calls -- on
    a thread from the start of the build, so it runs while the sinks load
    and the page is assembled instead of after them (Jack 2026-12-13: "Yes"
    to running the account read alongside the assembly). account_now
    finishes it with the page model. The read's log lines go to its own
    buffer, as the read's redirect_stdout did when it ran alone; the build's
    lines reach the task log as before."""

    def __init__(self, now: float):
        import send_portfolio_digest as spd      # on this thread: the read only calls it
        self.spd, self.now = spd, now
        self.pf = self.err = None
        self.took = self.waited = 0.0
        self.buf = io.StringIO()
        self.out = _ThreadStdout(sys.stdout, self.buf)
        self.thread = threading.Thread(target=self._run, name="account-read", daemon=True)
        sys.stdout = self.out
        self.thread.start()

    def _run(self):
        self.out.ident = threading.get_ident()
        t0 = time.time()
        try:
            now_utc = datetime.fromtimestamp(self.now, timezone.utc)
            today = now_utc.astimezone(ET).date()
            self.pf = self.spd.build_portfolio(
                now_utc, prior_before=(today + timedelta(days=1)).isoformat(), with_unpaid=False)
        except BaseException as e:      # noqa: BLE001  raised where the page takes it
            self.err = e
        finally:
            self.took = time.time() - t0

    def result(self):
        """(pf, the read's log text) once the read is done; raises what it raised."""
        t0 = time.time()
        self.thread.join()
        self.waited = time.time() - t0
        self.release()
        if self.err is not None:
            raise self.err
        return self.pf, self.buf.getvalue()

    def release(self):
        """The task log's stream back on sys.stdout, unless something else
        has replaced it since. Safe to call more than once."""
        if sys.stdout is self.out:
            sys.stdout = self.out.base


def cash_extras(pf: dict, now: float) -> dict:
    """What the cash chart takes from one live account read (Builder._account
    pops it before D.acct): the reading, the replayed moves since the prior
    snapshot (send_portfolio_digest.replay_day's flows) and the transfer
    records."""
    import imm_cash
    prior = pf.get("prior") or {}
    flows = pf.get("cash_flows")
    return {"read": imm_cash.live_read(pf, now),
            "a0": imm_cash.snapshot_read(prior) if prior.get("created_utc") else None,
            "flows": (None if flows is None else
                      [[float(a), tk, k, round(v, 4), fid] for a, tk, k, v, fid in flows]),
            "until": now,
            "transfers": pf.get("transfers"),
            "moves": (pf.get("subs") or {}).get("moves"),
            "positions": pf.get("open_positions"),
            "exposure": pf.get("event_exposure")}


# ----------------------------------------------------------------------------
# Account B (Jack 2027-01-01: "Build both": "Two-account reporting")
# ----------------------------------------------------------------------------
# The IMM is moving from account A to account B. This page stays account A's; B
# gets one compact section in the Health tab: its bot's own files, and three
# reads of its account with its own key. They run on a thread beside the build
# and are waited for at most B_WAIT_SECS, so B can neither fail nor hold A's
# page. With IMM_REPORT_B=0, or before B's bot has saved a state, the page is the
# one it was: no "acct_b" in the data and nothing where B_MARK stands.
B_MARK = "    <!--__ACCOUNT_B__-->\n"     # its place in the template
B_WAIT_SECS = 5.0
B_STALE_SECS = 600                   # no status for this long = not running (it writes one a cycle)
B_LOG_TAIL = 512 * 1024              # of the bot's log: over half an hour; the caps line comes every 10 minutes
B_CAPS_LINE = "caps over both accounts"


def b_dir():
    """The folder B's bot writes beside A's, or None with one account to report."""
    try:
        import imm_two_accounts as two
        return two.sibling_dir(STATUS_DIR) if "b" in two.accounts(a_dir=STATUS_DIR) else None
    except Exception as e:      # noqa: BLE001
        log(f"! account B left off the page: {e!r}")
        return None


def b_account(client) -> dict:
    """B's account now, three GETs: {"cash", "positions" (Kalshi's valuation, $),
    "held" {ticker: contracts}, "orders" [orders, contracts, $ at their limits,
    the largest, how many are not the bot's]}."""
    def pages(path, key, **params):
        out, cursor = [], None
        for _ in range(20):
            r = client.get(path, params=dict(params, limit=1000, **({"cursor": cursor} if cursor else {})))
            out += r.get(key) or []
            cursor = r.get("cursor")
            if not cursor:
                return out
        raise RuntimeError(f"{path}: over 20 pages")

    bal = client.get("/portfolio/balance")
    held = {r["ticker"]: _f(r.get("position_fp")) for r in
            pages("/portfolio/positions", "market_positions", count_filter="position")}
    n = ct = usd = big = hand = 0
    for o in pages("/portfolio/orders", "orders", status="resting"):
        q = _f(o.get("remaining_count_fp"))
        px = _f(o.get("yes_price_dollars"))
        n, ct, big = n + 1, ct + q, max(big, q)
        usd += q * (px if o.get("book_side") == "bid" else 1.0 - px)
        hand += not str(o.get("client_order_id") or "").startswith("imm-")
    return {"cash": _f(bal.get("balance_dollars")), "positions": _f(bal.get("portfolio_value")) / 100.0,
            "held": {t: q for t, q in held.items() if abs(q) > 1e-9},
            "orders": [n, round(ct, 2), round(usd, 2), big, hand]}


class BRead:
    """b_account on a thread of its own, started before the rest of the build:
    reads_as() sets IMM_INSTANCE for a moment while it loads, so nothing else may
    be importing the bot then."""

    def __init__(self):
        import imm_two_accounts as two
        self.client = two.reads_as("b").signed_client()
        self.val = self.err = None
        self.thread = threading.Thread(target=self._run, name="account-b-read", daemon=True)
        self.thread.start()

    def _run(self):
        try:
            self.val = b_account(self.client)
        except BaseException as e:      # noqa: BLE001  raised where the page takes it
            self.err = e

    def result(self):
        self.thread.join(B_WAIT_SECS)
        if self.err is not None:
            raise self.err
        if self.val is None:
            raise TimeoutError(f"still reading after the build and {B_WAIT_SECS:.0f}s more")
        return self.val


def b_fills(folder: str, since: float):
    """[fills, contracts] of B's bot since `since`, from its fills sink."""
    seen, ct = set(), 0.0
    for day in sorted({datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")
                       for t in (since, since + 43200, since + 86400)}):
        try:
            with open(os.path.join(folder, f"fills_{day}.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:            # the line being written
                        continue
                    if _f(r.get("ts")) >= since and r.get("fill_id") not in seen:
                        seen.add(r.get("fill_id"))
                        ct += _f(r.get("count"))
        except FileNotFoundError:
            continue
    return [len(seen), round(ct, 2)]


def b_caps_line(folder: str):
    """The bot's newest "caps over both accounts" line, without its name; None
    when the end of its newest log has none."""
    logs = sorted(glob.glob(os.path.join(folder, "incentive-mm-*.log")))
    if not logs:
        return None
    with open(logs[-1], "rb") as f:
        f.seek(max(0, os.path.getsize(logs[-1]) - B_LOG_TAIL))
        lines = f.read().decode("utf-8", "replace").splitlines()
    hit = next((ln for ln in reversed(lines) if B_CAPS_LINE in ln), None)
    return None if hit is None else re.sub(r"\[IMM[^\]]*\] ", "", hit)[:400]


def account_b_html(b: dict) -> str:
    """The Account B section, drawn here rather than by the page's script: an
    open page takes a new build by reloading."""
    e = _html.escape

    def usd(v, signed=False, dp=2):
        return "n/a" if v is None else f"{'-' if v < 0 else '+' if signed else ''}${abs(v):,.{dp}f}"

    def at(ts):
        return "never" if not ts else f"{datetime.fromtimestamp(ts, ET):%b %d %H:%M} ET"

    def card(k, v, s, c=""):
        return (f'<div class="card stat"><div class="k">{e(k)}</div><div class="v {c}">{e(v)}</div>'
                f'<div class="s">{e(s)}</div></div>')

    def sign(v):
        return "up" if (v or 0) > 0.005 else "down" if (v or 0) < -0.005 else ""

    bot, k = b.get("bot") or {}, b.get("kalshi")
    cards = [card("Bot", bot.get("state") or "unknown",
                  f"{bot.get('mode') or '?'}, last cycle {at(bot.get('cycle'))}",
                  "" if bot.get("state") == "running" else "down")]
    if k:
        n_hand = len(k["held"]) - k["bot_held"]
        n, ct, rest, big, hand = k["orders"]
        cards += [
            card("Account value", usd(k["cash"] + k["positions"], dp=0), "cash + positions at Kalshi's valuation"),
            card("Cash", usd(k["cash"], dp=0), f"open positions {usd(k['positions'])}"),
            card("Positions", f"{len(k['held']):,}", f"{k['bot_held']:,} the bot's, {n_hand:,} by hand"),
            card("Orders resting", f"{n:,}", f"{usd(rest)}, {ct:,.0f} contracts, largest {big:,.0f}"
                 + (f"; {hand:,} not the bot's" if hand else ""))]
    n, ct = bot.get("fills") or (None, None)
    cards += [
        card("Fills, bot's day", "n/a" if n is None else f"{n:,}", "" if n is None else f"{ct:,.0f} contracts"),
        card("P&L, bot's day", usd(bot.get("pnl"), True),
             f"realized {usd(bot.get('realized'), True)}; open positions {usd(bot.get('unrealized'), True)}",
             sign(bot.get("pnl"))),
        card("Est. rewards, bot's day", usd(bot.get("rew")), bot.get("line") or "nothing quoted")]
    note = (f"read {at(b.get('at'))}" if k else "account not read") + "; the bot's day starts 5am CT"
    if b.get("err"):
        note += f"; account read failed: {b['err'][:160]}"
    return (f'    <div class="sub-h" id="acctB">Account B<span class="note">{e(note)}</span></div>\n'
            f'    <div class="statgrid">{"".join(cards)}</div>\n'
            + (f'    <p class="explain">{e(b["caps"])}</p>\n' if b.get("caps") else ""))


# ----------------------------------------------------------------------------
# The model
# ----------------------------------------------------------------------------

class Builder:
    def __init__(self, now: float, api: bool, api_force: bool):
        self.now = now
        self.api = api
        self.api_force = api_force
        self.windows = build_windows(now)
        self.first_day = (datetime.fromtimestamp(now, timezone.utc).date()
                          - timedelta(days=HISTORY_DAYS)).isoformat()
        self.detail_from = now - DETAIL_DAYS * 86400
        self.warnings = []
        self.timing = {}
        self.exits = []
        self.take_backs, self.take_back_logs = [], {}      # lots the bot booked back (_load_take_backs)
        self.market_lookup = None     # tests inject {ticker: market} lookups
        self.event_lookup = None      # ... and an event -> {mutually_exclusive, markets} one
        self.series_list = None       # ... and Kalshi's series records (() -> [record])
        self.mrec, self.evmeta = {}, {}
        self.now_values = {}
        self.markouts_h = {}
        self.env = {}
        self.fine, self.fine_snaps = {}, []
        self.cash_live = None         # the account read's cash extras (cash_extras)
        self.progs = None             # the programs feed, once _opportunities read it
        self.upcoming_fn = None       # tests inject () -> fetch_upcoming's payload
        self.api_later = []           # [(name, fn)]: stale API reads to refresh after the page
        self._fam_memo = None         # (inputs, {series: (family, group)}): Builder.fam
        self.acct_read = None         # the AccountRead this build started, if any
        self.b_dir = None             # B's bot folder, with two accounts to report (b_dir)
        self.b_read = None            # its BRead, or why it did not start

    def _t(self, name, t0):
        self.timing[name] = round(time.time() - t0, 2)

    def fam(self, series: str):
        """family_of(series), remembered for this build: ~17k markets share a
        few thousand series, and the page asked family_of ~41k times a build
        (Jack 2026-12-13: "make the page assembly faster too"). The memo
        starts over whenever one of family_of's inputs is a new object --
        Kalshi's series records (a mid-build refresh re-reads them), the
        bot's Elections-category file, the bot module -- so it answers
        exactly what family_of would answer now."""
        key = (series_meta(), election_extra_series(), _imm_mod)
        m = getattr(self, "_fam_memo", None)
        if m is None or any(a is not b for a, b in zip(m[0], key)):
            m = self._fam_memo = (key, {})
        v = m[1].get(series)
        if v is None:
            v = m[1][series] = family_of(series)
        return v

    def refresh_later(self) -> None:
        """The API reads this build served stale (_api_cached's `later`),
        refreshed now that the page is out: the next build serves them."""
        for name, fn in self.api_later:
            _api_cached(name, 0, True, fn)
        self.api_later = []

    # ---- raw loads --------------------------------------------------------
    def load(self):
        t0 = time.time()
        self.state = load_json(os.path.join(STATUS_DIR, "imm_state.json"))
        self.status = load_json(os.path.join(STATUS_DIR, "status_incentive_mm.json"))
        self._t("state", t0)

        t0 = time.time()
        cache = FileCache("cycle")
        self.hourly = defaultdict(lambda: defaultdict(float))
        self.rest = defaultdict(lambda: defaultdict(float))
        self.rs = defaultdict(dict)       # {ticker: {utc_hour: first resting cycle}}
        self.fine = defaultdict(dict)    # {ticker: {cycle epoch: est $}} since fine_from
        fine_from = self.now - FINE_SPAN
        self.cycles, self.runs = [], {}
        self.last_cycle = {}
        files = day_files("cycle_log", "csv", self.first_day)
        live_path = files[-1][1] if files else None
        live = LiveCheckpoints("cycle_live")
        growing = set()
        for day, path in files:
            complete = file_complete(day, path, self.now)
            # a file the short windows reach into keeps its per-cycle tail (in
            # the cache too, until the windows have moved past it)
            want_fine = _utc_day_start(day) + 86400 > fine_from
            val = cache.get(path) if complete else None
            if val is not None and want_fine and "fine" not in val:
                val = None            # cached before the per-cycle tail was kept: re-parse
            if val is None:
                # a growing file is read on from where the last build stopped;
                # a just-completed one too, once, before it goes to the cache
                val = parse_cycle_file(path, keep_last=(path == live_path),
                                       max_ts=None if complete else self.now,
                                       fine_from=fine_from if want_fine else None,
                                       live=live, whole=not complete)
                if complete:
                    val = dict(val, last={})
                    cache.put(path, val)
                    live.drop(path)
                else:
                    growing.add(os.path.basename(path))
                off = live.resumed.get(os.path.basename(path))
                log(f"parsed {os.path.basename(path)}"
                    f" ({os.path.getsize(path) / 1e6:.0f} MB){'' if complete else ' [live]'}"
                    + (f" from {off / 1e6:.0f} MB" if off else ""))
            elif not want_fine and val.get("fine"):
                cache.put(path, dict(val, fine={}))
            if want_fine:
                for t, cs in (val.get("fine") or {}).items():
                    d = self.fine[t]
                    for c, v in cs.items():
                        if c >= fine_from:
                            d[c] = d.get(c, 0.0) + v
            for t, hs in val["hourly"].items():
                d = self.hourly[t]
                for h, v in hs.items():
                    d[h] += v
            for t, hs in val["rest"].items():
                d = self.rest[t]
                for h, v in hs.items():
                    d[h] += v
            for t, hs in (val.get("rs") or {}).items():
                d = self.rs[t]
                for h, v in hs.items():
                    if h not in d or v < d[h]:
                        d[h] = v
            self.cycles.extend(val["cycles"])
            for rid, r in val["runs"].items():
                cur = self.runs.get(rid)
                self.runs[rid] = list(r) if cur is None else [min(cur[0], r[0]), max(cur[1], r[1]), 0]
            if path == live_path:
                self.last_cycle = val.get("last") or {}
        cache.prune({os.path.basename(p) for _d, p in files})
        cache.save()
        live.prune(growing)
        live.save()
        self._t("cycle_log", t0)

        t0 = time.time()
        self.fills = load_fills(self.first_day)
        self.realized = load_realized(self.first_day)
        self.settlements = load_settlements(self.first_day)
        self._load_take_backs()
        self._retime_realized()
        self.toxic = load_toxic(datetime.fromtimestamp(self.now - 3 * 86400, timezone.utc)
                                .strftime("%Y-%m-%d"))
        self._t("small_sinks", t0)

        t0 = time.time()
        self._load_marks()
        self._t("marks", t0)

        t0 = time.time()
        self.guard_holds, self.guard_entered, self.guard_run = load_guards(self.now)
        self.snapshot, self.snapshot_ts = read_last_snapshot()
        self.credit_rows, self.calib = load_credits()
        self.env = launcher_env()
        self._t("misc", t0)

    def _load_take_backs(self):
        """self.take_backs: every dropped lot the bot booked back
        (read_take_backs), from CACHE_DIR/take_backs.json and, while a drop
        the bot could still book back stands without its return, from what its
        logs have added since the last build; each goes to its drop
        (pair_take_backs)."""
        self.take_backs, self.take_back_logs = [], {}
        if not returns_on():
            return
        c = load_json(os.path.join(CACHE_DIR, "take_backs.json"), {})
        first = _utc_day_start(self.first_day)
        self.take_backs = [r for r in c.get("rows") or [] if r["ts"] >= first]
        self.take_back_logs = dict(c.get("logs") or {})
        pair_take_backs(self.settlements, self.take_backs)
        waiting = [s_["ts"] for s_ in self.settlements
                   if s_["result"] == "manual_offset" and "back" not in s_
                   and s_["ts"] >= self.now - TAKE_BACK_DAYS * 86400]
        if not waiting:
            return
        have = {(r["ts"], r["t"]) for r in self.take_backs}
        logs = {}
        for p in sorted(glob.glob(os.path.join(STATUS_DIR, "incentive-mm-*.log"))):
            name = os.path.basename(p)
            try:
                if os.stat(p).st_mtime < min(waiting):
                    continue
                rows, logs[name] = read_take_backs(p, int(self.take_back_logs.get(name) or 0))
            except OSError as e:
                log(f"! {name}: booked-back lots not read ({e!r})")
                logs[name] = self.take_back_logs.get(name) or 0
                continue
            new = [r for r in rows if (r["ts"], r["t"]) not in have]
            self.take_backs += new
            if new:
                log(f"{name}: {len(new)} dropped lot(s) the bot booked back")
        self.take_back_logs = logs
        pair_take_backs(self.settlements, self.take_backs)
        self._save_take_backs()

    def _save_take_backs(self):
        path = os.path.join(CACHE_DIR, "take_backs.json")
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump({"logs": self.take_back_logs, "rows": self.take_backs}, fh)
            os.replace(path + ".tmp", path)
        except OSError as e:
            log(f"! booked-back lots not saved ({e!r})")

    def _load_marks(self):
        cache = FileCache("marks")
        # {fill id: {horizon key: [mark, snapshot ts] or None (no mark in time)}};
        # the 30-minute marks of the single-horizon cache carry over unchanged
        mk_cache_path = os.path.join(CACHE_DIR, "markouts_h.json")
        if os.path.exists(mk_cache_path):
            mk_cache = load_json(mk_cache_path, {})
        else:
            old = load_json(os.path.join(CACHE_DIR, "markouts.json"), {})
            mk_cache = {k: {"mk": v} for k, v in old.items()}
        # mark-out queries for fills that do not have one yet and are due
        queries = {}
        for f in self.fills:
            if f["pad"] or f["taker"]:
                continue
            have = mk_cache.get(f["id"]) or {}
            for hk, secs, lag in MARKOUT_HORIZONS:
                if hk in have:
                    continue
                target = f["ts"] + secs
                if target <= self.now - 60:
                    queries[f["id"] + "|" + hk] = (f["t"], target, lag)

        def store(key, v):
            fid, _, hk = key.rpartition("|")
            mk_cache.setdefault(fid, {})[hk] = v
        self.snap_totals = []            # [(ts, U, n, gross)]
        self.hour_snaps = {}             # {utc_hour: (ts, book)}
        self.last_snap = (0.0, {})
        self.fine_snaps = []             # [(ts, book)] every snapshot since fine_from
        fine_from = self.now - FINE_SPAN
        self.gone, self.came = [], []    # position exits / entries between snapshots
        # the first snapshot valued at Kalshi's last trade (parse_marks_file):
        # (ts, rebase), and the newest snapshot's own marks (the mark-outs)
        self.switch, self.last_mids = None, {}
        self.mid_diff = {}               # {ts: $ at the bot's own marks less $ as valued}
        prev_on_last = None              # the previous file's newest snapshot was?
        prev_last = prev_mids = None
        files = day_files("marks", "jsonl", self.first_day)
        live_path = files[-1][1] if files else None
        keep_names = set()
        live = LiveCheckpoints("marks_live")
        growing = set()
        # completed files cached before the totals at the bot's own marks were
        # kept (mid_rows): the newest of them, MID_FILES_PER_BUILD a build
        owed = [path for _d, path in reversed(files)
                if "dmid" not in (cache.get(path) or {"dmid": 0})] if mid_on() else []
        fill_mid = set(owed[:MID_FILES_PER_BUILD])
        for day, path in files:
            keep_names.add(os.path.basename(path))
            dt_day = _utc_day_start(day)
            keep_hours = dt_day + 86400 >= self.detail_from
            want_fine = dt_day + 86400 > fine_from
            complete = file_complete(day, path, self.now)
            val = cache.get(path) if complete else None
            if val is not None and keep_hours and not val.get("hours") and val.get("totals"):
                val = None            # cached without detail: re-parse
            if val is not None and want_fine and "fine" not in val:
                val = None            # cached before every recent snapshot was kept: re-parse
            # queries whose target falls in (or before the end of) this file
            end = dt_day + 86400 + MARKOUT_MAX_LAG
            q = {k: v for k, v in queries.items() if dt_day - 86400 <= v[1] <= end}
            if val is not None and any(v[1] < dt_day + 86400 for v in q.values()):
                val = None            # a completed file still owes mark-outs (a new horizon)
            if val is None:
                # a growing file's rows are read on from where the last build
                # stopped (a just-completed one too, once)
                val = parse_marks_file(path, keep_hours=True, queries=q,
                                       max_ts=None if complete else self.now,
                                       fine_from=fine_from if want_fine else None,
                                       live=live, whole=not complete)
                if complete:
                    live.drop(path)
                else:
                    growing.add(os.path.basename(path))
                for k, v in q.items():
                    if isinstance(v, tuple) and v and v[0] == "ok":
                        store(k, [round(v[1], 3), round(v[2], 1)])
                        queries.pop(k, None)
                # a query whose window ends before this file's newest snapshot
                # has seen every snapshot that could answer it (this file and
                # the day before, both read in this build): no mark, final now.
                # It waited for the next day's file to complete, or 36 h: a fill
                # in the last minutes before 00:00 UTC whose market then left
                # the book re-read the day before's whole marks file (137 MB,
                # 20-100 s) in every build for a day (2026-12-12)
                newest = (val.get("last") or (0.0, {}))[0]
                for k, v in q.items():
                    if k in queries and not (v and v[0] == "ok") and v[1] + v[2] < newest:
                        store(k, None)
                        queries.pop(k, None)
                if complete:
                    # every query this completed file was the last chance for is final
                    for k, v in list(queries.items()):
                        if v[1] < dt_day + 86400 - v[2]:
                            store(k, None)
                            queries.pop(k, None)
                    stored = val if keep_hours else dict(val, hours={})
                    cache.put(path, stored)
                off = live.resumed.get(os.path.basename(path))
                log(f"parsed {os.path.basename(path)}{'' if complete else ' [live]'}"
                    + (f" from {off / 1e6:.0f} MB" if off else "")
                    + (f" ({len(q)} mark-out queries)" if q else ""))
            else:
                trim = {}
                if path in fill_mid:
                    t1 = time.time()
                    trim.update(mid_rows(path, val.get("gone") or []))
                    val = dict(val, **trim)
                    log(f"read {os.path.basename(path)} for its totals at the middle of the book in "
                        f"{time.time() - t1:.0f}s ({len(owed) - len(fill_mid)} file(s) left)")
                if not keep_hours and val.get("hours"):
                    trim["hours"] = {}
                if not want_fine and val.get("fine"):
                    trim["fine"] = []
                if trim:
                    cache.put(path, dict(val, **trim))
            if want_fine:
                self.fine_snaps.extend(s for s in val.get("fine") or () if s[0] >= fine_from)
            self.snap_totals.extend(val["totals"])
            self.mid_diff.update(val.get("dmid") or ())
            if keep_hours:
                self.hour_snaps.update(val["hours"])
            for m_ts, snap in (val.get("edges") or {}).items():
                self.hour_snaps.setdefault(int(m_ts // 3600), snap)
            self.gone.extend(val.get("gone") or [])
            self.came.extend(val.get("came") or [])
            first = val.get("first") or (0.0, {})
            if prev_last and prev_last[0] and first[0]:
                pa, pb = prev_last[1], first[1]
                for t, (p_, a_, mk_) in pa.items():
                    if t not in pb:
                        self.gone.append((t, p_, a_, mk_, prev_last[0], first[0],
                                          None if prev_mids is None else _mid_or_cost(prev_mids, t, a_)))
                for t, (p_, a_, _mk) in pb.items():
                    if t not in pa:
                        self.came.append((t, first[0], p_, a_))
            lk = val.get("lastkey")      # absent from files cached before 10/30
            if self.switch is None:
                if val.get("switch"):
                    self.switch = val["switch"]
                elif lk and lk[0] and prev_on_last is False:
                    self.switch = (first[0], lk[2])     # the change fell between two files
            if lk:
                prev_on_last = lk[1]
            elif val["last"][0]:
                prev_on_last = False
            if val["last"][0]:
                prev_last, prev_mids = val["last"], val.get("last_mids")
            if path == live_path or val["last"][0] > self.last_snap[0]:
                if val["last"][0] >= self.last_snap[0]:
                    self.last_snap = val["last"]
                    self.last_mids = val.get("last_mids") or {
                        t: v[2] for t, v in val["last"][1].items()}
        cache.prune(keep_names)
        cache.save()
        live.prune(growing)
        live.save()
        # a query no file answered (the bot was down for its whole day) is
        # final once it is well past
        for k, v in list(queries.items()):
            if v[1] + v[2] < self.now - MARKOUT_FINAL_AFTER:
                store(k, None)
        # keep the mark-out cache bounded to the fills still on the books
        live_ids = {f["id"] for f in self.fills}
        mk_cache = {k: v for k, v in mk_cache.items() if k in live_ids}
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(mk_cache_path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(mk_cache, fh)
            os.replace(mk_cache_path + ".tmp", mk_cache_path)
        except OSError:
            pass
        self.markouts_h = mk_cache
        # the 30-minute mark-outs as before: absent = pending, None = no mark
        self.markouts = {k: v["mk"] for k, v in mk_cache.items() if "mk" in v}
        self.snap_totals.sort()
        self.fine_snaps.sort(key=lambda s: s[0])


    # ---- when a realized row really happened ------------------------------------
    FILL_BOOK_LAG = 5.0      # fills are polled within ~1s of a cycle's start

    def _cycle_start(self, t: float):
        """Start of the full cycle in which time `t` fell (cycle_log stamps,
        whole seconds), or None outside the logged cycles."""
        cyc = self._cycle_sorted
        i = bisect.bisect_right(cyc, t) - 1
        if i < 0 or t - cyc[i] > 120:
            return None
        return cyc[i]

    def _retime_realized(self):
        """Re-stamp each realized row with the moment its P&L entered the
        book rather than when the bot next saved state. The bot writes a
        realized row at its next save (37s after the booking on median, 2+
        min at the 90th percentile), but the 5-minute position snapshot is
        stamped at its cycle's START and written after that cycle booked its
        fills and settlements -- so a snapshot can already show a fill whose
        realized row comes minutes later, and a window ending at that
        snapshot would hold the position change without the realized P&L
        (9/30: KXAAAGASM-26OCT31-4.10 read -$5.80 for a true -$12.80).
        A fill-driven row moves to its booking time less FILL_BOOK_LAG (a
        fast-lane booking stays after the previous full cycle's snapshot); a
        settlement-driven row, booked mid-cycle, moves to just before its
        cycle's start, as does the row of a dropped lot booked back onto a
        position the bot had traded since (_load_take_backs)."""
        self._cycle_sorted = sorted(set(self.cycles))
        fills_b = defaultdict(list)
        for f in self.fills:
            fills_b[f["t"]].append(f["cyc"] if f.get("cyc") else f["ts"])
        setl_b = defaultdict(list)
        for s_ in self.settlements:
            setl_b[s_["t"]].append(s_["ts"])
        for r in self.take_backs:
            setl_b[r["t"]].append(r["ts"])
        for d in (fills_b, setl_b):
            for v in d.values():
                v.sort()

        def latest(lst, x):
            i = bisect.bisect_right(lst, x) - 1
            return lst[i] if i >= 0 else None
        out = []
        for ts, t, ev, d in self.realized:
            fb = latest(fills_b.get(t, []), ts + 1.0)
            sb = latest(setl_b.get(t, []), ts + 1.0)
            eff = ts
            if sb is not None and (fb is None or sb >= fb) and ts - sb < 900:
                c0 = self._cycle_start(sb)
                eff = (c0 - 0.5) if c0 is not None else sb
            elif fb is not None and ts - fb < 900:
                eff = fb - self.FILL_BOOK_LAG
            out.append((min(eff, ts), t, ev, d))
        out.sort()
        self.realized = out

    # ---- position exits the realized log does not book ------------------------
    def build_exits(self):
        """Every position that left the bot's book without the realized log
        booking its value, valued the way the account actually experienced it.

        Two sources. (1) settlement rows with result "manual_offset": the bot
        writes these when the account no longer holds a market that Kalshi
        has not settled yes/no -- which on 9/6-9/29 was, 34 times of 34, a
        SCALAR settlement (NFL fantasy-point ladders and escalators settle at
        a fractional value), not a manual trade. Since 2026-09-29 the bot
        books scalar / void itself and writes "manual_offset" only for a
        market Kalshi has not settled. (2) "vanished" positions: in
        one 5-minute snapshot and gone from every snapshot for the next
        VANISH_REAPPEAR_SECS with no settlement row within an hour and no
        closing fill (4 on 9/6-9/29: settled while the bot restarted, then
        zeroed by its startup reconcile -- e.g. two at the 9/26 14:47Z
        restart; that path settles them too since 2026-09-29). Each exit is
        resolved against Kalshi's market record: a
        market Kalshi has settled (yes / no / scalar at settlement_value; a
        void refunds cost) is booked as realized at that price; anything else
        is a transfer out at the last mark (no P&L from the last mark on).
        Without the API the transfer rule applies and the exit is flagged.

        A lot that came back (TAKE_BACK_DAYS above) is never resolved: it is a
        transfer out at its last mark and, when it returned, the same transfer
        the other way ("return": the lot with its sign turned, same average
        and mark), so the two cancel and what is left is the price's move in
        between. The return is the bot's own line for the lot; without one,
        the same lot at the same average in the ticker's next snapshot, with
        no fill of it since. Both entries carry "back", the return's time."""
        fills_by = defaultdict(list)
        for f in self.fills:
            fills_by[f["t"]].append(f)
        setl_by = defaultdict(list)
        for s_ in self.settlements:
            setl_by[s_["t"]].append(s_)
        came_by = defaultdict(list)
        for c in sorted(self.came, key=lambda c: c[1]):
            came_by[c[0]].append(c)
        gone_by = defaultdict(list)
        for g in self.gone:
            gone_by[g[0]].append(g)
        exits = []
        # (1) offset rows
        for s_ in self.settlements:
            if s_["result"] != "manual_offset":
                continue
            g = [x for x in gone_by.get(s_["t"], []) if x[4] <= s_["ts"] + 60 and x[5] >= s_["ts"] - 3600]
            back = s_.get("back")
            if g:
                g = max(g, key=lambda x: x[4])
                pos, avg, mk = g[1], g[2], g[3]
            else:
                pos, avg, mk = s_["pos"], s_["avg"], None
                if back:             # traded in the cycle that dropped it: no such row
                    mk = back["lot"][2] if "lot" in back else self._mark_before(s_["t"], s_["ts"], pos)
            mk = mk if mk is not None else avg
            mid = (g[6] if len(g) > 6 else None) if g else mk
            c0 = self._cycle_start(s_["ts"])
            e = {"ts": (c0 - 0.5) if c0 is not None else s_["ts"], "t": s_["t"],
                 "pos": pos, "avg": avg, "mark": mk, "mid": mid, "kind": "offset"}
            if back:
                e["back"] = self._back_ts(back)
                if back.get("lot") != [pos, avg, mk, mid]:
                    back["lot"] = [pos, avg, mk, mid]
                    self._save_take_backs()
            exits.append(e)
        # (2) vanished positions
        for g in self.gone:
            t, pos, avg, mk, last_ts, gone_ts = g[:6]
            if any(last_ts - 3600 <= x["ts"] <= gone_ts + VANISH_REAPPEAR_SECS for x in setl_by.get(t, [])):
                continue                                  # a settlement / offset row covers it
            before = [f for f in fills_by.get(t, []) if f["ts"] <= gone_ts + 60]
            if before and abs(before[-1]["pos1"]) < 0.05:
                continue                                  # closed by a fill
            if any(gone_ts <= c[1] <= gone_ts + VANISH_REAPPEAR_SECS for c in came_by.get(t, [])):
                continue                                  # a blip: back within hours
            exits.append({"ts": gone_ts - 0.001, "t": t, "pos": pos, "avg": avg,
                          "mark": mk if mk is not None else avg, "kind": "vanish",
                          "mid": g[6] if len(g) > 6 else None})
        # the returns
        if returns_on():
            for e in exits:
                if "back" in e:
                    continue
                c = next((c for c in came_by.get(e["t"], []) if c[1] > e["ts"]), None)
                if (c and len(c) > 3 and abs(c[2] - e["pos"]) <= LOT_TOL and abs(c[3] - e["avg"]) <= 0.01
                        and not any(e["ts"] <= f["ts"] < c[1] for f in fills_by.get(e["t"], []))):
                    e["back"] = c[1] - 0.5
        exits += [dict(e, ts=e["back"], pos=-e["pos"], kind="return") for e in exits if "back" in e]
        # a return whose drop is older than the files read
        known = {id(s_.get("back")) for s_ in self.settlements}
        for r in self.take_backs:
            if "lot" in r and id(r) not in known:
                pos, avg, mk, mid = r["lot"]
                exits.append({"ts": self._back_ts(r), "t": r["t"], "pos": -pos, "avg": avg, "mark": mk,
                              "mid": mid, "kind": "return", "back": self._back_ts(r)})
        self.exits = sorted(exits, key=lambda e: e["ts"])
        self._resolve_exits()

    def _back_ts(self, r) -> float:
        """A booked-back lot's time: just before the snapshot of its cycle."""
        c1 = self._cycle_start(r["ts"])
        return (c1 - 0.5) if c1 is not None else r["ts"]

    def _mark_before(self, t: str, ts: float, pos: float):
        """The mark of the newest kept snapshot before `ts` that holds `pos`
        of `t`, or None."""
        kept = [s for s in [*self.hour_snaps.values(), *self.fine_snaps] if s[0] < ts]
        for _ts, book in sorted(kept, key=lambda s: -s[0]):
            r = book.get(t)
            if r and abs(r[0] - pos) <= LOT_TOL:
                return r[2]
        return None

    def _resolve_exits(self):
        """Kalshi's market record for each exit (result, settlement value and
        time), cached in DASH_DIR/cache/exit_results.json -- final results
        forever, unsettled ones re-read hourly. Then value each exit."""
        path = os.path.join(CACHE_DIR, "exit_results.json")
        cache = load_json(path, {})
        want = sorted({e["t"] for e in self.exits if "back" not in e
                       and (e["t"] not in cache or (not cache[e["t"]].get("final")
                                                    and self.now - cache[e["t"]].get("at", 0) > EXIT_RESULTS_TTL))})
        if want and self.api:
            try:
                got = (self.market_lookup or _kalshi_markets)(want)
                for t in want:
                    m = got.get(t)
                    if m is None:
                        continue
                    res = str(m.get("result") or "").lower()
                    val = m.get("settlement_value_dollars")
                    cache[t] = {"result": res, "status": m.get("status"),
                                "value": (float(val) * 100.0 if val not in (None, "") else None),
                                "settled_ts": iso_ts(m.get("settlement_ts")) or None,
                                "final": res in ("yes", "no", "scalar", "void"), "at": self.now}
                os.makedirs(CACHE_DIR, exist_ok=True)
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(cache, f)
                os.replace(path + ".tmp", path)
            except Exception as e:
                log(f"! exit results read failed ({e!r}); unresolved exits count as transfers")
        n_set = n_xfer = n_unres = 0
        for e in self.exits:
            if "back" in e:                              # the account never lost it
                e["amount"] = e["pos"] * (e["mark"] - e["avg"]) / 100.0
                e["realized"] = False
                e["label"] = ("back on the book" if e["kind"] == "return" else
                              f"off the book until {datetime.fromtimestamp(e['back'], ET):%b %d %H:%M} ET")
                continue
            c = cache.get(e["t"])
            px = None
            if c and c.get("final"):
                r = c["result"]
                if r == "yes":
                    px = 100.0
                elif r == "no":
                    px = 0.0
                elif r == "scalar" and c.get("value") is not None:
                    px = c["value"]
                elif r == "void":
                    px = e["avg"]                        # a void refunds the cost
            if px is not None:
                e["settle_px"] = px
                e["amount"] = e["pos"] * (px - e["avg"]) / 100.0
                e["realized"] = True
                e["label"] = ("settled " + (c["result"].upper() if c["result"] in ("yes", "no")
                                            else f"{c['result']} {px:.1f}c"))
                n_set += 1
            else:
                e["amount"] = e["pos"] * (e["mark"] - e["avg"]) / 100.0
                e["realized"] = False
                e["label"] = ("manual offset" if e["kind"] == "offset" else "left the book")
                if not c:
                    e["label"] += " (result unknown)"
                    n_unres += 1
                n_xfer += 1
        if self.exits:
            n_back = sum(1 for e in self.exits if e["kind"] == "return")
            log(f"exits: {len(self.exits) - n_back} ({sum(1 for e in self.exits if e['kind'] == 'vanish')} vanished), "
                f"{n_set} valued at Kalshi's settlement, {n_xfer} as transfers at the last mark"
                + (f", {n_unres} unresolved" if n_unres else "")
                + (f", {n_back} back on the book since" if n_back else ""))

    def exits_in(self, a: float, b: float):
        return [e for e in self.exits if a <= e["ts"] < b]

    # ---- Kalshi's market records: strike structure and value now ----------------
    def _wide_mark(self) -> int:
        try:
            return int(_f(self.env.get("IMM_MARK_WIDE_SPREAD"), 50))
        except (TypeError, ValueError, AttributeError):
            return 50

    def fetch_market_meta(self):
        """self.mrec {ticker: rec} and self.evmeta {kalshi event: {me, n}}.

        rec = {ev, st, lo, hi, mt} (Kalshi's event ticker, strike type, floor
        and cap strikes, market type: static, kept forever) + {v, fin, at}
        (YES value now in cents by the bot's mark rule, or the settlement once
        final; re-read every MARKET_NOW_TTL until final). Cached in
        DASH_DIR/cache/markets_meta.json; at most MARKET_READ_BUDGET tickers
        are read per build, the current book first, then markets traded in
        the history, then markets held at past ET midnights. The event flag
        (mutually exclusive, number of markets) is read only for events whose
        markets carry no numeric strike, EVENT_READ_BUDGET per build."""
        path = os.path.join(CACHE_DIR, "markets_meta.json")
        epath = os.path.join(CACHE_DIR, "events_meta.json")
        rec = load_json(path, {})
        evm = load_json(epath, {})
        self.mrec, self.evmeta = rec, evm
        if not self.api:
            return
        held = set(self.last_snap[1])
        traded, last_fill = [], {}
        for f in reversed(self.fills):
            if f["t"] not in last_fill:
                last_fill[f["t"]] = f["ts"]
                traded.append(f["t"])
        past = sorted({t for _h, (_ts, book) in self.hour_snaps.items() for t in book} - held)
        settled = {s["t"] for s in self.settlements if s["result"] in ("yes", "no", "scalar", "void")}

        def stale(t):
            r = rec.get(t)
            if r is None:
                return True
            if r.get("fin"):
                return False
            # a market traded today moves the to-date mark-outs; an older one
            # only needs its value now and then
            ttl = MARKET_NOW_TTL if self.now - last_fill.get(t, 0) < 86400 else 6 * MARKET_NOW_TTL
            return self.now - _f(r.get("at")) > ttl
        want, wset = [], set()
        for group, need in ((sorted(held), lambda t: t not in rec or "st" not in rec[t]),
                            (traded, lambda t: t not in held and t not in settled and stale(t)),
                            (past, lambda t: t not in rec)):
            for t in group:
                if t not in wset and need(t):
                    wset.add(t)
                    want.append(t)
        want = want[:MARKET_READ_BUDGET]
        wide = self._wide_mark()
        changed = False
        if want:
            try:
                got = (self.market_lookup or _kalshi_markets)(want)
                for t in want:
                    m = got.get(t)
                    if m is None:
                        rec[t] = dict(rec.get(t) or {}, at=self.now, miss=1)
                        continue
                    v, fin = market_value_cents(m, wide)
                    rec[t] = {"ev": m.get("event_ticker") or event_of(t), "st": m.get("strike_type"),
                              "lo": m.get("floor_strike"), "hi": m.get("cap_strike"),
                              "mt": m.get("market_type") or "binary", "v": v, "fin": fin,
                              "at": self.now}
                changed = True
                log(f"market records: read {len(want)} (cache {len(rec)})")
            except Exception as e:
                log(f"! market records read failed ({e!r}); worst cases and to-date marks use the cache")
        # word / name events: is exactly one market paid?
        need_ev = {}
        for t in held | {t for _h, (_ts, b) in self.hour_snaps.items() for t in b}:
            r = rec.get(t)
            if not r or "st" not in r:
                continue
            if r.get("st") in NUMERIC_STRIKES and (r.get("lo") is not None or r.get("hi") is not None):
                continue
            ev = r.get("ev")
            if ev and ev not in evm:
                need_ev[ev] = need_ev.get(ev, 0) + (2 if t in held else 1)
        todo = sorted(need_ev, key=lambda e: -need_ev[e])[:EVENT_READ_BUDGET]
        if todo:
            n_ok = 0
            for ev in todo:
                try:
                    js = (self.event_lookup or _kalshi_event)(ev)
                except Exception as e:
                    log(f"! event read {ev} failed ({e!r})")
                    continue
                if not js:
                    evm[ev] = {"me": None, "n": None, "at": self.now}
                    continue
                evm[ev] = {"me": bool(js.get("mutually_exclusive")),
                           "n": len(js.get("markets") or []) or None, "at": self.now}
                n_ok += 1
            changed = True
            log(f"event records: read {n_ok} of {len(todo)}")
        if changed:
            try:
                os.makedirs(CACHE_DIR, exist_ok=True)
                for p_, obj in ((path, rec), (epath, evm)):
                    with open(p_ + ".tmp", "w", encoding="utf-8") as f:
                        json.dump(obj, f)
                    os.replace(p_ + ".tmp", p_)
            except OSError:
                pass

    def refresh_series_meta(self, series) -> None:
        """Kalshi's category, tags and settlement sources for every series
        (series_meta, which family_of reads) from one GET /series, cached in
        CACHE_DIR/series_meta.json. Re-read every SERIES_META_TTL_H, or after
        SERIES_META_MISS_H while one of `series` is missing from it (a new
        launch); a series Kalshi does not list stays "absent" until the next
        daily read, and a series Kalshi drops keeps its last record."""
        if not self.api:
            return
        path = os.path.join(CACHE_DIR, SERIES_META_CACHE)
        cur = load_json(path, {})
        have = cur.get("series") or {}
        absent = set(cur.get("absent") or [])
        age_h = (self.now - _f(cur.get("at"))) / 3600.0
        missing = sorted(s for s in series if s and s not in have and s not in absent)
        if age_h < SERIES_META_TTL_H and not (missing and age_h >= SERIES_META_MISS_H):
            return
        t0 = time.time()
        try:
            rows = (self.series_list or _kalshi_series_list)()
        except Exception as e:
            log(f"! series records read failed ({e!r}); families keep the cached categories")
            return
        out = {}
        for so in rows or []:
            t = (so or {}).get("ticker")
            if t:
                srcs = [str((x or {}).get("name") or "") for x in (so.get("settlement_sources") or [])
                        if isinstance(x, dict)]
                out[t] = {"c": so.get("category") or "", "t": list(so.get("tags") or []),
                          "s": sorted({x for x in srcs if x})[:4]}
        if not out:
            log("! series records: Kalshi listed none; families keep the cached categories")
            return
        for t, v in have.items():
            out.setdefault(t, v)
        absent_now = sorted(s for s in set(series) | (absent if age_h < SERIES_META_TTL_H else set())
                            if s and s not in out)
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"at": self.now, "absent": absent_now, "series": out}, f,
                          separators=(",", ":"))
            os.replace(path + ".tmp", path)
        except OSError as e:
            log(f"! series records not saved ({e!r})")
            return
        series_meta(force=True)
        log(f"series records: {len(out)} in {time.time() - t0:.1f}s "
            f"({len(missing)} were missing, {len(absent_now)} not listed by Kalshi)")

    def struct_of(self, t: str):
        """(strike type, floor, cap, market type) or None (not read yet)."""
        r = (getattr(self, "mrec", None) or {}).get(t)
        if not r or "st" not in r:
            return None
        return (r.get("st"), _f(r.get("lo"), None), _f(r.get("hi"), None), r.get("mt") or "binary")

    def _struct_cover(self, held):
        """How much of the current book the worst case could net: positions
        whose strike structure has been read, of all held."""
        return {"held": len(held), "known": sum(1 for t, _p, _m in held if self.struct_of(t) is not None)}

    def build_now_values(self):
        """self.now_values {ticker: (YES value cents, source)} for every
        market with a maker fill: what the fill's position is worth today --
        Kalshi's settlement when it has settled (the bot's settlement rows, the
        exits resolved against Kalshi, the market record), else the bot's own
        mark while it holds the market, else the external mid it quotes
        against, else the market record's touch (the bot's mark rule)."""
        out = {}
        for s_ in self.settlements:
            if s_["result"] in ("yes", "no"):
                out[s_["t"]] = (100.0 if s_["result"] == "yes" else 0.0, "settled")
            elif s_["result"] == "scalar" and s_["px"] is not None:
                out[s_["t"]] = (float(s_["px"]), "settled")
        for e in self.exits:
            if e.get("realized") and e.get("settle_px") is not None and e["t"] not in out:
                out[e["t"]] = (float(e["settle_px"]), "settled")
        rec = getattr(self, "mrec", None) or {}
        traded = {f["t"] for f in self.fills}
        book = self.last_snap[1]
        # a mark-out stays on the bot's own mark: the book's value is the
        # last trade since LAST_TRADE_FROM
        mids = getattr(self, "last_mids", None) or {}
        for t in traded:
            if t in out:
                continue
            r = rec.get(t) or {}
            if r.get("fin") and r.get("v") is not None:
                out[t] = (float(r["v"]), "settled")
                continue
            b = book.get(t)
            mk = mids.get(t, b[2]) if b else None
            if mk is not None:
                out[t] = (float(mk), "held")
                continue
            c = self.last_cycle.get(t)
            if c:
                xb, xa = _f(c.get("ext_bid"), None), _f(c.get("ext_ask"), None)
                if xb is not None and xa is not None and 0 < xb < xa < 100:
                    out[t] = ((xb + xa) / 2.0, "quoted")
                    continue
            if r.get("v") is not None:
                out[t] = (float(r["v"]), "market")
        self.now_values = out

    # ---- snapshot helpers -------------------------------------------------
    def snap_at(self, t: float):
        """(ts, book) of the first snapshot at or after t -- or the newest
        snapshot when t is past it. The hourly index holds the first snapshot
        of each UTC hour, so an hour-aligned t is exact; when the bot was down
        at t the next snapshot within 6 hours stands in, else the last one
        before t (the window edge is then approximate and flagged)."""
        if self.last_snap[0] and t >= self.last_snap[0]:
            return self.last_snap
        h = int(t // 3600)
        for hh in range(h, h + 7):
            s = self.hour_snaps.get(hh)
            if s and s[0] >= t:
                return s
        for hh in range(h - 1, h - 25, -1):
            s = self.hour_snaps.get(hh)
            if s:
                self.warnings.append(
                    "no position snapshot within 6h after "
                    + datetime.fromtimestamp(t, ET).strftime("%b %d %I:%M %p ET")
                    + " (bot down?) -- that window edge uses an earlier snapshot")
                return s
        return None

    @staticmethod
    def book_u(book) -> dict:
        return {t: (pos * (mk - avg) / 100.0 if mk is not None else 0.0)
                for t, (pos, avg, mk) in book.items()}

    def rebase_in(self, e0: float, e1: float) -> dict:
        """The switch's rebase {ticker: ($, cents)} when a P&L from snapshot
        e0 to snapshot e1 spans the first snapshot valued at Kalshi's last
        trade (e0 before it, e1 at or after it), else {}. Added to the start
        value, it keeps the change of basis out of that P&L: the part before
        the switch is measured at the bot's marks, the part after at the
        last trades."""
        sw = getattr(self, "switch", None)
        return sw[1] if sw and e0 < sw[0] <= e1 else {}

    def mid_gap(self, e0: float, e1: float):
        """$ to add to the trading P&L from snapshot e0 to snapshot e1 to have
        it at the bot's own marks (the middle of the book) rather than at
        Kalshi's last trade; None when a mark it needs is not on file."""
        d0, d1 = self.mid_diff.get(e0), self.mid_diff.get(e1)
        if d0 is None or d1 is None or not mid_on():
            return None
        gap = d1 - d0 + sum(r for r, _g in self.rebase_in(e0, e1).values())
        for e in self.exits_in(e0, e1):
            if e["realized"]:
                continue                     # out at Kalshi's settlement either way
            if e["mid"] is None:
                return None
            gap += e["pos"] * (e["mid"] - e["mark"]) / 100.0
        return round(gap, 2)

    def mid_windows(self, wins: dict, days: dict, inc_days=None) -> dict:
        """{window: {"mid_gap", "mid_wait"}} for the page. "Since inception"
        is the archived days' own gaps plus the 30-day window's, as its P&L is
        their P&L plus that window's. mid_wait: the days a window's figure
        still waits for (0 once it is there, and with IMM_DASH_MID=0)."""
        known = {iso: d["mid_gap"] for iso, d in days.items()
                 if d.get("mid_gap") is not None and full_day(iso, d)}
        saved = save_day_mid(known) if known else load_day_mid()
        out = {}
        for k, (_mk, (e0, e1, ok)) in wins.items():
            if k == "all":
                continue
            gap = self.mid_gap(e0, e1) if ok else None
            wait = (sum(1 for d in days.values() if d["ok"] and d.get("mid_gap") is None
                        and d["e0"] < e1 and d["e1"] > e0)
                    if ok and gap is None and mid_on() else 0)
            out[k] = {"mid_gap": gap, "mid_wait": wait}
        if "all" in wins:
            w30, on = out["30d"], mid_on() and wins["all"][1][2]
            need = [iso for iso, d in (inc_days or {}).items() if d[2] and iso >= first_mid_day()]
            lack = [iso for iso in need if iso not in saved]
            out["all"] = {"mid_gap": (round(sum(saved[iso] for iso in need) + w30["mid_gap"], 2)
                                      if on and not lack and w30["mid_gap"] is not None else None),
                          "mid_wait": len(lack) + w30["mid_wait"] if on else 0}
        return out

    def total_u_at(self, t: float):
        """(snap_ts, total unrealized) of the first snapshot at/after t."""
        if not self.snap_totals:
            return None
        lo, hi = 0, len(self.snap_totals)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.snap_totals[mid][0] < t:
                lo = mid + 1
            else:
                hi = mid
        if lo >= len(self.snap_totals):
            lo = len(self.snap_totals) - 1
        return self.snap_totals[lo][0], self.snap_totals[lo][1]

    # ---- per-window market aggregation -------------------------------------
    def _last_held_mark(self, t: str, e0: float, e1: float):
        """The mark of the last snapshot that held `t` before it left the
        book inside [e0, e1) (its cost when that snapshot had no mark), or
        None when it did not leave in the window."""
        idx = getattr(self, "_gone_by", None)
        if idx is None:
            idx = defaultdict(list)
            for g in self.gone:
                idx[g[0]].append(g)
            for v in idx.values():
                v.sort(key=lambda g: g[4])
            self._gone_by = idx
        best = None
        for g in idx.get(t, ()):
            if e0 <= g[4] < e1 and g[5] <= e1:
                best = g
        if best is None:
            return None
        return best[3] if best[3] is not None else best[2]

    def window_markets(self, w0: float, w1: float, sums=None, snaps=None) -> dict:
        """{ticker: metrics} for one window. `sums` = ({ticker: rewards},
        {ticker: resting $-seconds}) precomputed for the window (the per-day
        pass buckets every market-hour once instead of once per day).
        `snaps` = the (start, end) position snapshots, each (ts, book) or
        None, when the caller picked them (the short windows); else snap_at.

        Trading P&L is split three ways (the parts add up to "pnl" exactly):
          cr  the position held at the window's start, re-marked from its
              start mark to its end mark (or to the last mark before it left
              the book) -- inventory carried in
          cs  the same start position, from its start mark to Kalshi's
              settlement, for a market that settled in the window
          (new fills = pnl - cr - cs: the window's own fills, marked to the
              window's end or to the settlement)
        Every maker fill (not a pad, not a taker) is also marked out against
        its arrival book (fe: edge vs the external mid the cycle before the
        fill) and at each horizon: m5, mk (30 min), m4 (4 h), mt (to date:
        the market's value now, or its settlement)."""
        h0, h1 = int(w0 // 3600), int(math.ceil(w1 / 3600.0))
        m = defaultdict(lambda: {"rew": 0.0, "rest_s": 0.0, "real": 0.0, "u0": 0.0,
                                 "u1": 0.0, "xfer": 0.0, "fills": 0, "cts": 0.0,
                                 "usd": 0.0, "mk": 0.0, "mk_n": 0, "mk_cts": 0.0,
                                 "buy": 0.0, "sell": 0.0, "settled": None,
                                 "fe": 0.0, "fe_cts": 0.0, "m5": 0.0, "m5_cts": 0.0,
                                 "m4": 0.0, "m4_cts": 0.0, "mt": 0.0, "mt_cts": 0.0})
        if sums is not None:
            for t, v in sums[0].items():
                m[t]["rew"] += v
            for t, v in sums[1].items():
                m[t]["rest_s"] += v
        else:
            for t, hs in self.hourly.items():
                s_ = 0.0
                for h, v in hs.items():
                    if h0 <= h < h1:
                        s_ += v
                if s_:
                    m[t]["rew"] += s_
            for t, hs in self.rest.items():
                s_ = 0.0
                for h, v in hs.items():
                    if h0 <= h < h1:
                        s_ += v
                if s_:
                    m[t]["rest_s"] += s_
        if snaps is not None:
            s0, s1 = snaps
        else:
            s0 = self.snap_at(w0)
            s1 = self.snap_at(w1)
        e0 = s0[0] if s0 else w0
        e1 = s1[0] if s1 else w1
        pnl_ok = s0 is not None and s1 is not None
        if s0:
            for t, u in self.book_u(s0[1]).items():
                m[t]["u0"] = u
                m[t]["pos0"] = s0[1][t][0]
                m[t]["mk0"] = s0[1][t][2]
                m[t]["avg0"] = s0[1][t][1]
        if s1:
            for t, u in self.book_u(s1[1]).items():
                m[t]["u1"] = u
                p, a, mk = s1[1][t]
                m[t]["pos1"], m[t]["avg1"], m[t]["mk1"] = p, a, mk
        for t, (r, g) in self.rebase_in(e0, e1).items():
            m[t]["u0"] += r
            if g is not None and m[t].get("mk0") is not None:
                m[t]["mk0"] += g
        for ts, t, _ev, d in self.realized:
            if e0 <= ts < e1:
                m[t]["real"] += d
        for s in self.settlements:
            if not (e0 <= s["ts"] < e1):
                continue
            if s["result"] in ("yes", "no"):
                m[s["t"]]["settled"] = f"settled {str(s['result']).upper()}"
                m[s["t"]]["_sv"] = 100.0 if s["result"] == "yes" else 0.0
            elif s["result"] in ("scalar", "void") and s["px"] is not None:
                # booked by the bot itself since 2026-09-29 (its realized
                # delta is already in "real"); labelled as build_exits labels
                # the older offset rows it resolves
                m[s["t"]]["settled"] = f"settled {s['result']} {float(s['px']):.1f}c"
                m[s["t"]]["_sv"] = float(s["px"])
        for e in self.exits_in(e0, e1):
            mm = m[e["t"]]
            if e["realized"]:
                mm["real"] += e["amount"]            # a settlement the bot did not book
                mm["_sv"] = e["settle_px"]
            else:
                mm["xfer"] += e["amount"]            # out at its last mark
                mm["_xm"] = e["mark"] if e["kind"] != "return" else None
            if "back" not in e:
                mm["settled"] = e["label"]
        mkh = getattr(self, "markouts_h", None) or {}
        nowv = getattr(self, "now_values", None) or {}
        for f in self.fills:
            if not (w0 <= f["ts"] < w1):
                continue
            mm = m[f["t"]]
            mm["fills"] += 1
            mm["cts"] += f["n"]
            cost = f["px"] if f["side"] == "bid" else 100.0 - f["px"]
            mm["usd"] += f["n"] * cost / 100.0
            if f["side"] == "bid":
                mm["buy"] += f["n"]
            else:
                mm["sell"] += f["n"]
            d = 1.0 if f["side"] == "bid" else -1.0
            mo = self.markouts.get(f["id"])
            if mo:
                mm["mk"] += d * (mo[0] - f["px"]) * f["n"] / 100.0
                mm["mk_n"] += 1
                mm["mk_cts"] += f["n"]
            if f["pad"] or f["taker"]:
                continue
            if f.get("mid") is not None:
                mm["fe"] += d * (f["mid"] - f["px"]) * f["n"] / 100.0
                mm["fe_cts"] += f["n"]
            h = mkh.get(f["id"]) or {}
            for hk in ("m5", "m4"):
                mo = h.get(hk)
                if mo:
                    mm[hk] += d * (mo[0] - f["px"]) * f["n"] / 100.0
                    mm[hk + "_cts"] += f["n"]
            nv = nowv.get(f["t"])
            if nv is not None:
                mm["mt"] += d * (nv[0] - f["px"]) * f["n"] / 100.0
                mm["mt_cts"] += f["n"]
        out = {}
        span = max(w1 - w0, 1.0)
        for t, v in m.items():
            v["pnl"] = v["real"] + v["u1"] - v["u0"] + v["xfer"]
            v["net"] = v["rew"] + v["pnl"]
            v["rest_avg"] = v["rest_s"] / span
            # the start position's share of the P&L: carried in, re-marked to
            # the window's end (or to its last mark before leaving the book),
            # or settled by Kalshi; the rest is the window's own fills
            v["cr"] = v["cs"] = 0.0
            p0 = v.get("pos0", 0.0)
            if abs(p0) > 1e-9:
                m0 = v["mk0"] if v.get("mk0") is not None else v.get("avg0", 0.0)
                if v.get("_sv") is not None:
                    v["cs"] = p0 * (v["_sv"] - m0) / 100.0
                else:
                    if "pos1" in v:
                        end = v["mk1"] if v.get("mk1") is not None else v.get("avg1", m0)
                    elif v.get("_xm") is not None:
                        end = v["_xm"]
                    else:
                        end = self._last_held_mark(t, e0, e1)
                        end = m0 if end is None else end
                    v["cr"] = p0 * (end - m0) / 100.0
            if (abs(v["rew"]) < 1e-4 and abs(v["pnl"]) < 1e-4 and not v["fills"]
                    and abs(v.get("pos1", 0.0)) < 1e-9 and abs(v.get("pos0", 0.0)) < 1e-9
                    and v["rest_s"] <= 0 and not v["settled"]):
                continue
            out[t] = v
        return out, (e0, e1, pnl_ok)

    def short_windows(self):
        """The Movers' short windows: ({key: window}, {key: (markets, edges)}).
        Each ends at the newest position snapshot and starts at the snapshot
        nearest its length before that, so its P&L is exact between two
        snapshots. Its rewards are the cycles in between: a cycle's accrual
        covers the gap before it, and the cycle log stamps a snapshot's own
        cycle at the snapshot's whole second -- so the cycles stamped after
        the start snapshot, up to and including the end one. With no snapshot
        in the last SHORT_SNAP_STALE seconds the bot is not running: the
        windows end now and their P&L is n/a."""
        snaps = self.fine_snaps
        stamps = [s[0] for s in snaps]
        last = snaps[-1] if snaps and self.now - snaps[-1][0] <= SHORT_SNAP_STALE else None
        end = last[0] if last else self.now

        def clock(ts):
            return datetime.fromtimestamp(ts, ET).strftime("%I:%M %p").lstrip("0")
        plan = []
        for key, mins, label in SHORT_WINDOWS:
            target = end - mins * 60
            s0 = None
            if last:
                i = bisect.bisect_left(stamps, target)
                near = [j for j in (i - 1, i) if 0 <= j < len(snaps) and stamps[j] < end]
                if near:
                    s0 = snaps[min(near, key=lambda j: abs(stamps[j] - target))]
            plan.append((key, mins, label, s0[0] if s0 else target, s0))
        # every window's rewards in one pass over the per-cycle accrual,
        # earliest start first
        sums = {p[0]: defaultdict(float) for p in plan}
        starts = sorted(((p[3], p[0]) for p in plan))
        for t, cs in self.fine.items():
            for c, v in cs.items():
                if c > end:
                    continue
                for start, key in starts:
                    if c <= start:
                        break
                    sums[key][t] += v
        meta, wins = {}, {}
        for key, mins, label, start, s0 in plan:
            mk, edges = self.window_markets(start, end, sums=(sums[key], {}), snaps=(s0, last))
            desc = f"{clock(start)} to {clock(end)} ET"
            if not snaps:
                desc += f"; no position snapshot in the last {FINE_SPAN / 3600:g} h"
            elif not last:
                desc += "; no position snapshot since " + clock(stamps[-1]) + " ET"
            elif not s0:
                desc += "; no position snapshot near its start"
            meta[key] = {"label": label, "start": start, "end": end, "desc": desc,
                         "mins": mins, "hidden": True}
            wins[key] = (mk, edges)
        return meta, wins

    def hour_sums(self, spans=(), days=()):
        """Rewards and resting $-seconds per ticker summed over each window in
        `spans` [(w0, w1)] and each ET day in `days` [(iso, start, end)],
        in ONE pass over the market-hours (~3.7M of them in 30 days). The
        six windows and the day history walked them all again each (Jack
        2026-12-13: "make the page assembly faster too").

        Returns ([({ticker: rewards}, {ticker: resting $-seconds})] per
        span, {iso: (rewards, resting)}) -- exactly what window_markets'
        own loop sums for a span (the hours [w0 // 3600, ceil(w1 / 3600)),
        a ticker only when its sum is not 0) and what daily_markets summed
        for a day (every ticker with an hour in it; an hour two days reach
        belongs to the later one). Each sum adds the same values in the same
        order as those loops, so every float is the same, and each dict lists
        its tickers in hourly / rest order."""
        n = len(spans)
        hix = defaultdict(list)
        for i, (w0, w1) in enumerate(spans):
            for h in range(int(w0 // 3600), int(math.ceil(w1 / 3600.0))):
                hix[h].append(i)
        hour_day = {}
        for k, (_iso, a, b) in enumerate(days):
            for h in range(int(a // 3600), int(math.ceil(b / 3600.0))):
                hour_day[h] = n + k
        for h, k in hour_day.items():
            hix[h].append(k)
        hix = {h: tuple(v) for h, v in hix.items()}
        out = [({}, {}) for _ in range(n + len(days))]
        for j, src in enumerate((self.hourly, self.rest)):
            for t, hs in src.items():
                acc = {}
                for h, v in hs.items():
                    ix = hix.get(h)
                    if ix is not None:
                        for i in ix:
                            acc[i] = acc.get(i, 0.0) + v
                for i, s_ in acc.items():
                    if s_ or i >= n:
                        out[i][j][t] = s_
        return out[:n], {iso: out[n + k] for k, (iso, _a, _b) in enumerate(days)}

    def day_list(self):
        """[(iso day, start, end)] for every ET day the cycle history covers
        in full, oldest first; today ends at `now`."""
        today = datetime.fromtimestamp(self.now, ET).date()
        first_cycle = min(self.cycles) if self.cycles else self.now
        out = []
        for i in range(HISTORY_DAYS, -1, -1):
            d = today - timedelta(days=i)
            a = et_midnight(d)
            b = min(et_midnight(d + timedelta(days=1)), self.now)
            if a < first_cycle - 3600 or b <= a:
                continue
            out.append((d.isoformat(), a, b))
        return out

    def daily_markets(self, detail: bool = True, day_sums=None):
        """{iso day: {"s", "e", "ok", "m": {ticker: [DAY_FIELDS...]}, "c": curve}}
        -- every history day computed exactly as a window, so a past day on
        the page reads the same as "Yesterday" did on the day after.
        detail=False (the backfill): the rows alone, no curve or end-of-day book.
        day_sums: hour_sums' per-day sums for day_list's days, when the
        caller summed them with its windows."""
        days = self.day_list()
        if day_sums is None:
            day_sums = self.hour_sums(days=days)[1]
        out = {}
        for iso, a, b in days:
            mk, (e0, e1, ok) = self.window_markets(a, b, sums=day_sums[iso])
            span = max(b - a, 1.0)
            rows = {}
            for t, v in mk.items():
                if not (abs(v["rew"]) >= 0.0005 or abs(v["pnl"]) >= 0.0005 or v["fills"] or v["settled"]):
                    continue
                rows[t] = [round(v["rew"], 4), round(v["pnl"], 4), round(v["real"], 4),
                           round(v["u1"] - v["u0"], 4), round(v["xfer"], 4), v["fills"],
                           round(v["cts"], 1), round(v["usd"], 2), round(v["mk"], 3), v["mk_n"],
                           round(v["mk_cts"], 1), round(v["rest_s"] / span, 2),
                           (round(v["pos0"], 2) if "pos0" in v else None),
                           (round(v["pos1"], 2) if "pos1" in v else None),
                           v.get("mk0"), v.get("mk1"), v["settled"] or 0,
                           round(v["cr"], 4), round(v["cs"], 4), fx_array(v)]
            out[iso] = {"s": a, "e": b, "ok": bool(ok), "e0": e0, "e1": e1, "m": rows,
                        "mid_gap": self.mid_gap(e0, e1) if ok else None}
            if not detail:
                continue
            out[iso]["c"] = (self.curve(a, b, DAY_CURVE_STEP) if ok else
                             [[p[0], p[1], None] for p in self.curve_rewards_only(a, b, DAY_CURVE_STEP)])
            if ok:
                # the book as the day ended: worst case per event at the end
                # marks, and how many markets rested quotes that day
                held = [(t, v["pos1"], v["mk1"] if v.get("mk1") is not None else v.get("avg1"))
                        for t, v in mk.items() if abs(v.get("pos1", 0.0)) > 1e-9]
                out[iso]["wc"] = self.worst_by_event(held)
                out[iso]["nq"] = sum(1 for v in mk.values() if v["rest_s"] > 0)
        return out

    def inception_window(self, days, mk30):
        """Since inception (Jack 2026-11-23: "also add a since inception"):
        saves this build's full days to the day archive, then sums the
        archived days before the 30-day window with that window's markets
        `mk30`. Returns (window meta, {ticker: metrics with window_markets'
        keys}, {iso: day totals}), or None while nothing older than the
        30-day window is archived. Trading P&L runs from the first day the
        position log covers (9/6); before it the days carry rewards only.
        cr / cs (the start position's share) are 0: the window starts flat."""
        try:
            archive_days(days)
        except OSError as e:
            log(f"! day archive write failed ({e!r})")
        w30 = self.windows["30d"]
        first30 = datetime.fromtimestamp(w30["start"], ET).date().isoformat()
        # the history's own full days before the 30-day window come from
        # memory: their files are still rewritten build to build, and the
        # cached sums keep only the days that no longer change
        hist = sorted(iso for iso, d in days.items() if iso < first30 and full_day(iso, d))
        base = inception_base(hist[0] if hist else first30)
        sums, dtot = base if base else ({}, {})
        for iso in hist:
            d = days[iso]
            r, p = _inc_add_day(sums, {"s": d["s"], "e": d["e"], "f": list(DAY_FIELDS),
                                       "fx": list(FX_KEYS), "m": d["m"]})
            dtot[iso] = [round(r, 4), round(p, 4), bool(d.get("ok")), _f(d["s"]), _f(d["e"])]
        if not dtot:
            return None
        # no button until the saved days reach the first cycle log (the
        # backfill has run); a day missing in between is named in the desc
        logs = sorted(d for d, _p in day_files("cycle_log", "csv", "0000-00-00"))
        first = min(dtot)
        if logs and first > (_iso_date(logs[0]) + timedelta(days=1)).isoformat():
            return None
        missing = (_iso_date(first30) - _iso_date(first)).days - len(dtot)
        start = min(d[3] for d in dtot.values())
        span = max(self.now - start, 1.0)
        ix = {k: i for i, k in enumerate(INC_SUM)}
        n = len(INC_SUM)
        out = {}
        for t in set(sums) | set(mk30):
            v = {"rew": 0.0, "pnl": 0.0, "real": 0.0, "u0": 0.0, "u1": 0.0, "xfer": 0.0,
                 "fills": 0, "cts": 0.0, "usd": 0.0, "mk": 0.0, "mk_n": 0, "mk_cts": 0.0,
                 "rest_s": 0.0, "settled": None, "cr": 0.0, "cs": 0.0}
            for k in FX_KEYS:
                v[k] = 0.0
            a = sums.get(t)
            if a is not None:
                for k in ("rew", "pnl", "real", "xfer", "cts", "usd", "mk", "mk_cts", "rest_s") + FX_KEYS:
                    v[k] += a[ix[k]]
                v["u1"] += a[ix["du"]]
                v["fills"] += int(round(a[ix["fills"]]))
                v["mk_n"] += int(round(a[ix["mk_n"]]))
                v["settled"] = a[n] or None
            w = mk30.get(t)
            if w is not None:
                for k in ("rew", "pnl", "real", "xfer", "cts", "usd", "mk", "mk_cts", "rest_s") + FX_KEYS:
                    v[k] += w[k]
                v["u1"] += w["u1"] - w["u0"]
                v["fills"] += w["fills"]
                v["mk_n"] += w["mk_n"]
                v["settled"] = w["settled"] or v["settled"]
                for k in ("pos1", "avg1", "mk1"):
                    if k in w:
                        v[k] = w[k]
            v["net"] = v["rew"] + v["pnl"]
            v["rest_avg"] = v["rest_s"] / span
            out[t] = v
        d0 = datetime.fromtimestamp(start, ET).date()
        oks = sorted(iso for iso, d in dtot.items() if d[2]) or sorted(
            iso for iso, d in days.items() if d.get("ok"))
        desc = f"since 00:00 ET {d0:%a %b} {d0.day}"
        if oks and oks[0] > d0.isoformat():
            dk = _iso_date(oks[0])
            desc += f"; trading P&L from {dk:%a %b} {dk.day}, when the position log starts"
        if missing > 0:
            desc += f"; {missing} day{'s' if missing > 1 else ''} not saved"
        meta = {"label": "Since inception", "start": start, "end": self.now, "desc": desc,
                "days": len(dtot)}
        return meta, out, dtot

    @staticmethod
    def inception_compact(old: dict) -> dict:
        """The markets only the day archive holds, for the page:
        {"f": INC_ROW, "m": {ticker: [values in INC_ROW order, trailing zeros
        dropped]}, "fam": {series: [family, group]}} -- the template turns each
        into a market with the "all" window alone."""
        rows, fams = {}, {}
        for t, v in old.items():
            if not (abs(v["rew"]) >= 0.0005 or abs(v["pnl"]) >= 0.0005 or v["fills"] or v["settled"]):
                continue
            vals = [_num(v["rew"], 3), _num(v["pnl"], 3), _num(v["real"], 3), _num(v["u1"] - v["u0"], 3),
                    v["fills"], _num(v["cts"], 1), _num(v["usd"], 2), _num(v["mk"], 3), v["mk_n"],
                    _num(v["mk_cts"], 1), _num(v["rest_avg"], 2)]
            vals += [_num(v[k], 1 if k.endswith("_cts") else 3) for k in FX_KEYS]
            vals += [_num(v["xfer"], 3), v["settled"] or 0]
            while vals and not vals[-1]:
                vals.pop()
            rows[t] = vals
            ser = series_of(t)
            if ser not in fams:
                fams[ser] = list(family_of(ser))
        return {"f": list(INC_ROW), "m": rows, "fam": fams}

    @staticmethod
    def inception_curve(dtot: dict, c30: list) -> list:
        """[[ts, cum rewards, cum trading P&L]]: a point at the end of each
        archived day, then the 30-day window's own curve on top of them."""
        pts, r, p = [], 0.0, 0.0
        for iso in sorted(dtot):
            d = dtot[iso]
            if not pts:
                pts.append([round(d[3]), 0.0, 0.0])
            r += d[0]
            p += d[1]
            pts.append([round(d[4]), round(r, 2), round(p, 2)])
        for q in c30:
            pts.append([q[0], round(_f(q[1]) + r, 2), round(_f(q[2]) + p, 2)])
        return pts

    def worst_by_event(self, held):
        """{dashboard event: [worst, gross, method]} for positions
        [(ticker, pos, mark)] -- event_worst_case per Kalshi event, summed
        into the page's event (event_of) when the two ever differ."""
        groups = defaultdict(list)
        for t, pos, mk in held:
            r = (getattr(self, "mrec", None) or {}).get(t) or {}
            groups[(event_of(t), r.get("ev") or event_of(t))].append((t, pos, mk))
        out = {}
        # the history days hold many events unchanged from one day's end to
        # the next: an event's answer is remembered, keyed by its exact
        # holdings, while the market records and event flags it reads are
        # the same objects (fetch_market_meta sets them once a build)
        mrec, evmeta = getattr(self, "mrec", None), getattr(self, "evmeta", None)
        m = getattr(self, "_wc_memo", None)
        if m is None or m[0] is not mrec or m[1] is not evmeta:
            m = self._wc_memo = (mrec, evmeta, {})
        memo = m[2]
        for (ev, kev), hold in groups.items():
            key = (kev, tuple(hold))
            res = memo.get(key)
            if res is None:
                struct = {t: self.struct_of(t) for t, _p, _m in hold}
                meta = (getattr(self, "evmeta", None) or {}).get(kev) or {}
                res = memo[key] = event_worst_case(hold, {t: s for t, s in struct.items() if s},
                                                   meta.get("me"), meta.get("n"))
            w, g, how = res
            o = out.setdefault(ev, [0.0, 0.0, how])
            o[0] = round(o[0] + w, 2)
            o[1] = round(o[1] + g, 2)
            if o[2] != how:
                o[2] = "mixed"
        return out

    def curve_rewards_only(self, w0: float, w1: float, step: float):
        """[[ts, cum modeled rewards]] for a day the position log does not cover."""
        rew_h = self.rew_by_hour()
        pts, t = [], w0
        h0 = int(w0 // 3600)
        while True:
            tt = min(t, w1)
            h_end = int(tt // 3600)
            r = sum(rew_h.get(h, 0.0) for h in range(h0, h_end))
            pts.append([round(tt), round(r, 2)])
            if tt >= w1:
                break
            t += step
        return pts

    def _last_u_before(self, t: str, ts: float) -> float:
        best = None
        for h in range(int(ts // 3600), int(ts // 3600) - 30, -1):
            s = self.hour_snaps.get(h)
            if s and s[0] <= ts and t in s[1]:
                best = s
                break
        if not best:
            return 0.0
        pos, avg, mk = best[1][t]
        return pos * (mk - avg) / 100.0 if mk is not None else 0.0

    # ---- curves --------------------------------------------------------------
    def rew_by_hour(self):
        if getattr(self, "_rew_h", None) is None:
            rh = defaultdict(float)
            for hs in self.hourly.values():
                for h, v in hs.items():
                    rh[h] += v
            self._rew_h = rh
        return self._rew_h

    def same_time(self, days: int = SAME_TIME_DAYS) -> list:
        """[{"d", "rew", "pnl"}], newest first: for each of the `days` ET days
        before today that the position log covers, modeled rewards and trading
        P&L from that day's midnight to the same time of day as now (curve's
        own rule, so yesterday's row is the Yesterday curve's point). A day with
        no snapshot within SAME_TIME_SNAP_S of either end is left out."""
        today = datetime.fromtimestamp(self.now, ET).date()
        off = self.now - et_midnight(today)
        out = []
        for i in range(1, days + 1):
            d = today - timedelta(days=i)
            w0 = et_midnight(d)
            w1 = min(w0 + off, et_midnight(d + timedelta(days=1)))
            if w1 <= w0:
                continue
            # total_u_at takes the nearest snapshot it has: a day the position log does not
            # reach (or a long stop at either end) would read as a flat $0, so it is left out
            ends = [self.total_u_at(w) for w in (w0, w1)]
            if any(e is None or abs(e[0] - w) > SAME_TIME_SNAP_S for e, w in zip(ends, (w0, w1))):
                continue
            pts = self.curve(w0, w1, w1 - w0)
            if len(pts) >= 2:
                out.append({"d": d.isoformat(), "rew": pts[-1][1], "pnl": pts[-1][2]})
        return out

    def curve(self, w0: float, w1: float, step: float):
        """[[ts, cum modeled rewards, cum trading P&L]] every `step` seconds
        from w0 to w1. P&L at each point uses the first 5-minute snapshot at
        or after it (same rule as the window totals, so the last point equals
        the window's trading P&L); rewards interpolate linearly inside the
        hour the point falls in."""
        if not self.snap_totals:
            return []
        rew_h = self.rew_by_hour()
        base = self.total_u_at(w0)
        if base is None:
            return []
        e0, u0 = base
        sw = getattr(self, "switch", None)
        r_sw = sum(r for r, _g in sw[1].values()) if sw and e0 < sw[0] else 0.0
        events = [(ts, d) for ts, _t, _e, d in self.realized if ts >= e0]
        events += [(e["ts"], e["amount"]) for e in self.exits if e["ts"] >= e0]
        events.sort()
        h0 = int(w0 // 3600)
        pts, ei, cum_real = [], 0, 0.0
        rew_full, h_done = 0.0, h0
        t = w0
        while True:
            tt = min(t, w1)
            if tt >= self.snap_totals[-1][0]:
                et, ut = self.snap_totals[-1][0], self.snap_totals[-1][1]
            else:
                et, ut = self.total_u_at(tt)
            while ei < len(events) and events[ei][0] < et:
                cum_real += events[ei][1]
                ei += 1
            h_end = int(tt // 3600)
            while h_done < h_end:
                rew_full += rew_h.get(h_done, 0.0)
                h_done += 1
            rew = rew_full
            if tt > h_end * 3600:
                hour_len = max(1.0, min(self.now, (h_end + 1) * 3600.0) - h_end * 3600.0)
                rew += rew_h.get(h_end, 0.0) * min(1.0, (tt - h_end * 3600.0) / hour_len)
            pts.append([round(tt), round(rew, 2),
                        round(cum_real + ut - u0 - (r_sw if r_sw and et >= sw[0] else 0.0), 2)])
            if tt >= w1:
                break
            t += step
        return pts

    def family_curves(self, w0: float, w1: float, fam_of, step: float = FAMILY_CURVE_STEP):
        """{"x": [ts], "f": {family: {"r": [cum rewards], "p": [cum trading]}}}
        every `step` through the window, for the per-family sparklines.

        A point takes the first 5-minute snapshot of its hour (the hourly
        index), the realized P&L and exits booked before that snapshot, and
        the rewards of the hours before it; the first and last points use the
        window's own edge snapshots, so each family's last point equals its
        window total. None when the hourly snapshot detail (the last
        DETAIL_DAYS) does not cover the window."""
        if w0 < self.detail_from:
            return None
        s0, s1 = self.snap_at(w0), self.snap_at(w1)
        if not s0 or not s1:
            return None
        xs, books = [w0], [s0]
        t = (int(w0 // step) + 1) * step
        while t < w1 - 60:
            s = self.hour_snaps.get(int(t // 3600))
            xs.append(t)
            books.append(s if (s and t <= s[0] <= t + 3600) else None)
            t += step
        xs.append(w1)
        books.append(s1)
        fam_cache = {}

        def fam(tk):
            f = fam_cache.get(tk)
            if f is None:
                f = fam_cache[tk] = fam_of(tk)
            return f

        rew_h = getattr(self, "_rew_fam_h", None)
        if rew_h is None:
            rew_h = defaultdict(lambda: defaultdict(float))
            for tk, hs in self.hourly.items():
                ff = fam(tk)
                for h, v in hs.items():
                    rew_h[ff][h] += v
            self._rew_fam_h = rew_h
        events = [(ts, fam(tk), d) for ts, tk, _e, d in self.realized if ts >= s0[0]]
        events += [(e["ts"], fam(e["t"]), e["amount"]) for e in self.exits if e["ts"] >= s0[0]]
        events.sort()
        u0 = defaultdict(float)
        for tk, u in self.book_u(s0[1]).items():
            u0[fam(tk)] += u
        sw = getattr(self, "switch", None)
        r_fam = defaultdict(float)       # the switch's rebase per family (rebase_in)
        if sw and s0[0] < sw[0]:
            for tk, (r, _g) in sw[1].items():
                r_fam[fam(tk)] += r
        last_edge = s0[0]
        out = defaultdict(lambda: {"r": [], "p": []})
        cum, ei, last_u = defaultdict(float), 0, dict(u0)
        h0, h_last = int(w0 // 3600), int(math.ceil(w1 / 3600.0))
        fams = set(rew_h) | set(u0) | {f for _ts, f, _d in events}
        hv = {f_: sorted((h, v) for h, v in (rew_h.get(f_) or {}).items() if h0 <= h < h_last)
              for f_ in fams}
        racc, rptr = defaultdict(float), defaultdict(int)
        for k, (x, snap) in enumerate(zip(xs, books)):
            edge = snap[0] if snap else None
            if snap is not None:
                uk = defaultdict(float)
                for tk, u in self.book_u(snap[1]).items():
                    uk[fam(tk)] += u
                last_u = uk
                last_edge = snap[0]
            past_switch = bool(r_fam) and last_edge >= sw[0]
            stop = edge if edge is not None else x
            while ei < len(events) and events[ei][0] < stop:
                cum[events[ei][1]] += events[ei][2]
                ei += 1
            h_end = h_last if k == len(xs) - 1 else int(x // 3600)
            for f_ in fams:
                lst = hv[f_]
                while rptr[f_] < len(lst) and lst[rptr[f_]][0] < h_end:
                    racc[f_] += lst[rptr[f_]][1]
                    rptr[f_] += 1
                out[f_]["r"].append(round(racc[f_], 2))
                out[f_]["p"].append(round(cum[f_] + last_u.get(f_, 0.0) - u0.get(f_, 0.0)
                                          - (r_fam.get(f_, 0.0) if past_switch else 0.0), 2))
        keep = {f_: v for f_, v in out.items() if any(v["r"]) or any(v["p"])}
        return {"x": [round(x) for x in xs], "f": keep}

    def load_changes(self, since: float):
        """Code deploys and launcher-config changes since `since` (parse_changes
        over config_history_*.jsonl), each with the commits it brought (git log
        prev..sha, cached) and the families its subject / knobs name."""
        rows = []
        first = datetime.fromtimestamp(since - 3 * 86400, timezone.utc).strftime("%Y-%m-%d")
        for _d, p in day_files("config_history", "jsonl", first):
            rows.extend(iter_jsonl(p))
        ch = [c for c in parse_changes(rows) if c["ts"] >= since]
        subj = self._commit_subjects({(c["prev"], c["sha"]) for c in ch
                                      if c["sha"] and c["sha"] != c["prev"]})
        for c in ch:
            c["subj"] = (subj.get(f"{c['prev']}..{c['sha']}") or []) if c["sha"] != c["prev"] else []
            c["fams"] = change_families(" ".join(imm_subjects(c["subj"]) + c["keys"]))
        return ch

    def _commit_subjects(self, pairs):
        """{"prev..sha": ["<sha> <subject>", ...]} via `git log`, cached in
        DASH_DIR/cache/commit_subjects.json (a range git cannot resolve is not
        cached, so it is retried after the next fetch)."""
        path = os.path.join(CACHE_DIR, "commit_subjects.json")
        cache = load_json(path, {})
        changed = False
        for prev, sha in sorted(pairs):
            key = f"{prev}..{sha}"
            if key in cache:
                continue
            rng = [key] if prev else ["-1", sha]
            try:
                res = subprocess.run(["git", "-C", HERE, "log", "--format=%h %s", "-n", "12"] + rng,
                                     capture_output=True, text=True, timeout=15,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except Exception:
                continue
            if res.returncode != 0:
                continue
            cache[key] = [ln.strip()[:140] for ln in res.stdout.splitlines() if ln.strip()][:8]
            changed = True
        if changed:
            try:
                os.makedirs(CACHE_DIR, exist_ok=True)
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(cache, f)
                os.replace(path + ".tmp", path)
            except OSError:
                pass
        return cache

    # ---- daily history --------------------------------------------------------
    def daily_history(self):
        today = datetime.fromtimestamp(self.now, ET).date()
        first_marks = self.snap_totals[0][0] if self.snap_totals else self.now
        first_cycle = min(self.cycles) if self.cycles else self.now
        rew_h = self.rew_by_hour()
        credited = {}
        by_date = (self.calib or {}).get("credited_by_date_imm") or {}
        if by_date:
            credited = {k: _f(v) for k, v in by_date.items()}
        else:
            for d, _e, a in self.credit_rows:
                credited[d] = credited.get(d, 0.0) + a
        # credits beyond the calibration snapshot come straight from the ledger
        cal_max = max(credited) if credited else ""
        for d, _e, a in self.credit_rows:
            if d > cal_max:
                credited[d] = credited.get(d, 0.0) + a
        ledger_max = max((d for d, _e, _a in self.credit_rows), default="")
        out = []
        for i in range(HISTORY_DAYS, -1, -1):
            d = today - timedelta(days=i)
            a, b = et_midnight(d), et_midnight(d + timedelta(days=1))
            b = min(b, self.now)
            if b <= first_cycle or a < first_cycle - 3600:
                continue          # the cycle history does not cover the whole day
            ha, hb = int(a // 3600), int(math.ceil(b / 3600.0))
            rew = sum(v for h, v in rew_h.items() if ha <= h < hb)
            row = {"d": d.isoformat(), "rew": round(rew, 2),
                   "cred": (round(credited.get(d.isoformat(), 0.0), 2)
                            if ledger_max and d.isoformat() <= ledger_max else None)}
            if self.snap_totals and a >= first_marks - 3600:
                u0 = self.total_u_at(a)
                u1 = (self.total_u_at(b) if b < self.snap_totals[-1][0]
                      else (self.snap_totals[-1][0], self.snap_totals[-1][1]))
                if u0 and u1 and u1[0] >= u0[0]:
                    real = sum(dd for ts, _t, _e, dd in self.realized if u0[0] <= ts < u1[0])
                    ex = self.exits_in(u0[0], u1[0])
                    real += sum(e["amount"] for e in ex if e["realized"])
                    xf = sum(e["amount"] for e in ex if not e["realized"])
                    pnl = real + xf + u1[1] - u0[1] - sum(
                        r for r, _g in self.rebase_in(u0[0], u1[0]).values())
                    row["pnl"] = round(pnl, 2)
                    row["real"] = round(real, 2)
                    row["net"] = round(rew + pnl, 2)     # from the unrounded parts
                    gap = self.mid_gap(u0[0], u1[0])
                    if gap is not None:
                        row["pnl_mid"] = round(pnl + gap, 2)
                        row["net_mid"] = round(rew + pnl + gap, 2)
            day_fills = [f for f in self.fills if a <= f["ts"] < b]
            row["fills"] = len(day_fills)
            row["cts"] = round(sum(f["n"] for f in day_fills), 1)
            out.append(row)
        return out, ledger_max

    # ---- assemble ---------------------------------------------------------------
    def build(self):
        """The page model. An API build whose account read is due starts it
        first, on its own thread (AccountRead), and _account takes it."""
        self.b_dir = b_dir()
        self.b_read = self._start_b_read()       # before any other thread (BRead)
        self.acct_read = self._start_account_read()
        try:
            return self._build()
        finally:
            if self.acct_read is not None:
                self.acct_read.release()

    def _start_b_read(self):
        """A BRead when this build will read account B, else None."""
        if not (self.b_dir and self.api and _api_due("account_b", ACCOUNT_TTL_MIN, self.api_force)):
            return None
        t0 = time.time()
        try:
            return BRead()
        except Exception as e:      # noqa: BLE001  _account_b says why
            return e
        finally:
            self._t("account_b_start", t0)

    def _start_account_read(self):
        """An AccountRead when this build will read the account (an API build
        whose cached read is past ACCOUNT_TTL_MIN, or forced), else None.
        IMM_DASH_ACCOUNT_AHEAD=0: the read runs after the page model, alone."""
        if not self.api or os.environ.get("IMM_DASH_ACCOUNT_AHEAD", "1") == "0":
            return None
        if not _api_due("account", ACCOUNT_TTL_MIN, self.api_force):
            return None
        try:
            return AccountRead(time.time())
        except Exception as e:      # noqa: BLE001
            log(f"! account read: not started beside the build ({e!r}); it runs after the page model")
            return None

    def _build(self):
        self.load()
        t0 = time.time()
        self.build_exits()
        st, stat = self.state, self.status
        selected = set(st.get("selected_tickers") or [])
        scan_members = set(st.get("scan_members") or [])
        own_pos = {t: _f(v) for t, v in (st.get("own_pos") or {}).items() if abs(_f(v)) > 1e-9}
        own_avg = {t: _f(v) for t, v in (st.get("own_avg") or {}).items()}
        accrued = {t: _f(v) for t, v in (st.get("accrued_est") or {}).items()}

        # credits per event
        cred_ev, cred_ev7 = defaultdict(float), defaultdict(float)
        d7 = (datetime.fromtimestamp(self.now, ET).date() - timedelta(days=7)).isoformat()
        for d, ev, a in self.credit_rows:
            cred_ev[ev] += a
            if d >= d7:
                cred_ev7[ev] += a

        # Kalshi's market records (strike structure, value now): the worst
        # cases and the to-date mark-outs need them before any window is cut
        t1 = time.time()
        self.fetch_market_meta()
        self.build_now_values()
        self._t("market_meta", t1)

        # per window: the windows' and the history days' sums in one pass
        wins = {}
        market_union = set()
        day_spans = self.day_list()
        win_sums, day_sums = self.hour_sums(
            [(w["start"], w["end"]) for w in self.windows.values()], day_spans)
        for (key, w), sums in zip(self.windows.items(), win_sums):
            mk, edges = self.window_markets(w["start"], w["end"], sums=sums)
            wins[key] = (mk, edges)
            market_union |= set(mk)
        # the Movers' short windows: only what moved or earned goes on the page
        t1 = time.time()
        short_meta, short_wins = self.short_windows()
        for key, (mk, edges) in short_wins.items():
            mk = {t: v for t, v in mk.items()
                  if abs(v["pnl"]) >= 0.005 or abs(v["rew"]) >= 0.005 or v["fills"] or v["settled"]}
            wins[key] = (mk, edges)
            market_union |= set(mk)
        self._t("short_windows", t1)
        # current quoting state
        cur = {}
        for t, r in self.last_cycle.items():
            bct, act = _f(r.get("own_bid_ct")), _f(r.get("own_ask_ct"))
            pb, pa = _f(r.get("own_pad_bid_ct")), _f(r.get("own_pad_ask_ct"))
            real_b, real_a = max(bct - pb, 0.0), max(act - pa, 0.0)
            sides = (1 if real_b > 0 else 0) + (1 if real_a > 0 else 0)
            cur[t] = {
                "q": sides, "bid_ct": round(real_b, 1), "ask_ct": round(real_a, 1),
                "bid_top": _f(r.get("own_bid_top"), None), "ask_top": _f(r.get("own_ask_top"), None),
                "xb": _f(r.get("ext_bid"), None), "xa": _f(r.get("ext_ask"), None),
                "est_day": round(_f(r.get("est_frac")) * _f(r.get("pool_per_day")), 4),
                "pool_day": round(_f(r.get("pool_per_day")), 2),
                "usd": round(_f(r.get("_resting_usd")), 2),
                "scan": r.get("is_scan") == "1", "ro": r.get("reduce_only") == "1",
                "hm": _f(r.get("hour_mult"), 1.0),
            }
        cycle_ts = max((r.get("_ts") or 0) for r in self.last_cycle.values()) if self.last_cycle else 0

        # toxic + other halts
        halts = self._halts(selected, cur)
        market_union |= set(cur) | set(own_pos) | set(self.guard_holds) | set(halts["by_market"])
        # every history day, drillable on the page
        days = self.daily_markets(day_sums=day_sums)
        for dd in days.values():
            market_union |= set(dd["m"])
        # since inception: the archived days before the 30-day window plus
        # that window; a market only the archive still holds goes on the
        # page compact (inc), with no other window
        t1 = time.time()
        inc = self.inception_window(days, wins["30d"][0])
        inc_meta = inc_page = inc_days = None
        if inc:
            inc_meta, inc_mk, inc_days = inc
            wins["all"] = ({t: v for t, v in inc_mk.items() if t in market_union},
                           (inc_meta["start"], wins["30d"][1][1], wins["30d"][1][2]))
            inc_page = self.inception_compact({t: v for t, v in inc_mk.items() if t not in market_union})
        self._t("inception", t1)

        # snapshot candidates (why not quoted)
        snap_by_t = {}
        for r in self.snapshot:
            t = r.get("ticker")
            if t:
                snap_by_t[t] = r

        # families: the bot's own election family (imported here, before any
        # market is filed, not first by the API sections below) and Kalshi's
        # series records, which family_of reads itself
        if self.api:
            _import_imm()
        self.refresh_series_meta({series_of(t) for t in market_union})
        markets = {}
        for t in market_union:
            ser = series_of(t)
            fam, grp = self.fam(ser)
            rec = {"t": t, "ev": event_of(t), "ser": ser, "fam": fam, "grp": grp,
                   "sel": t in selected, "scanm": t in scan_members,
                   "pos": round(own_pos.get(t, 0.0), 2), "avg": round(own_avg.get(t, 0.0), 2),
                   "acc": round(accrued.get(t, 0.0), 3), "w": {}}
            lm = self.last_snap[1].get(t)
            if lm:
                rec["mark"] = lm[2]
                rec["u"] = round(lm[0] * (lm[2] - lm[1]) / 100.0, 2) if lm[2] is not None else 0.0
                rec["risk"] = round((lm[0] * lm[1] if lm[0] > 0 else -lm[0] * (100 - lm[1])) / 100.0, 2)
            if t in cur:
                rec["cur"] = cur[t]
            g = self.guard_holds.get(t)
            if g:
                rec["guard"] = g["guard"]
                rec["guard_since"] = g["since"]
            h = halts["by_market"].get(t)
            if h:
                rec["halt"] = h
            sr = snap_by_t.get(t)
            if sr:
                rec["dec"] = sr.get("decision")
                rec["cutoff"] = iso_ts(sr.get("cutoff")) or None
                rec["pend"] = iso_ts(sr.get("program_end")) or None
                if sr.get("decision") == "selected" and sr.get("banked") is not None:
                    # this program period's modeled accrual, and whether the
                    # bot projects it to clear Kalshi's $1 per-market floor
                    rec["fl"] = [round(_f(sr.get("banked")), 3), 1 if sr.get("reaches_min") else 0,
                                 round(_f(sr.get("projected_total")), 3)]
            for key, (mk, _e) in wins.items():
                if key == "roll":
                    continue
                v = mk.get(t)
                if not v:
                    continue
                o = {"rew": round(v["rew"], 4), "pnl": round(v["pnl"], 4),
                     "net": round(v["net"], 4), "real": round(v["real"], 4),
                     "du": round(v["u1"] - v["u0"], 4)}
                if v["fills"]:
                    o.update(fills=v["fills"], cts=round(v["cts"], 1), usd=round(v["usd"], 2))
                    if "buy" in v:           # since inception keeps no side split
                        o.update(buy=round(v["buy"], 1), sell=round(v["sell"], 1))
                    if v["mk_n"]:
                        o.update(mk=round(v["mk"], 3), mk_n=v["mk_n"], mk_cts=round(v["mk_cts"], 1))
                    for k in FX_KEYS:
                        if v[k]:
                            o[k] = round(v[k], 1 if k.endswith("_cts") else 3)
                if abs(v["cr"]) > 1e-6:
                    o["cr"] = round(v["cr"], 4)
                if abs(v["cs"]) > 1e-6:
                    o["cs"] = round(v["cs"], 4)
                if v["rest_avg"] > 0.005:
                    o["rest"] = round(v["rest_avg"], 2)
                if "mk0" in v:
                    o["mk0"] = v["mk0"]
                    o["pos0"] = round(v.get("pos0", 0.0), 2)
                if "mk1" in v:
                    o["mk1"] = v["mk1"]
                if "pos1" in v:
                    o["pos1"] = round(v["pos1"], 2)
                if v["settled"]:
                    o["settled"] = v["settled"]
                if abs(v["xfer"]) > 1e-6:
                    o["xfer"] = round(v["xfer"], 3)
                rec["w"][key] = o
            markets[t] = rec

        # events
        events = {}
        for t, rec in markets.items():
            ev = rec["ev"]
            e = events.get(ev)
            if e is None:
                e = events[ev] = {"ev": ev, "fam": rec["fam"], "grp": rec["grp"], "ser": rec["ser"],
                                  "mkts": [], "cred": round(cred_ev.get(ev, 0.0), 2),
                                  "cred7": round(cred_ev7.get(ev, 0.0), 2)}
            e["mkts"].append(t)

        # forward risk at the current marks: each market's own worst case and
        # each event's, netted across strikes / exclusive names
        book = self.last_snap[1]
        held = [(t, p, mk if mk is not None else a) for t, (p, a, mk) in book.items()]
        for t, p, mk in held:
            if t in markets:
                markets[t]["wc"] = round(market_worst(p, mk), 2)
        for ev, v in self.worst_by_event(held).items():
            if ev in events:
                events[ev]["wc"] = v

        # per-family intraday curves (the drivers sparklines), the code and
        # config changes that land on them, and paid-vs-modeled by family
        t1 = time.time()

        def fam_of_t(tk):
            r = markets.get(tk)
            return r["fam"] if r else self.fam(series_of(tk))[0]
        fcurves = {k: self.family_curves(w["start"], w["end"], fam_of_t)
                   for k, w in self.windows.items() if k in ("today", "yesterday", "24h", "7d")}
        for dd in days.values():
            if dd.get("ok"):
                fc = self.family_curves(dd["s"], dd["e"], fam_of_t)
                if fc:
                    dd["fc"] = fc
        changes = self.load_changes(min(self.windows["7d"]["start"], self.detail_from))
        realize = rollup_realization(self.calib, lambda s: self.fam(s)[0])
        self._t("drivers", t1)

        per_market_paths = self._market_paths(markets, wins)

        # families summary is computed client-side from markets (all windows)
        hist, ledger_max = self.daily_history()

        # curves
        curves = {}
        for key, w in self.windows.items():
            if key == "roll":
                continue
            span = w["end"] - w["start"]
            step = 300.0 if span <= 26 * 3600 else 3600.0
            curves[key] = self.curve(w["start"], w["end"], step)
        if inc_meta:
            curves["all"] = self.inception_curve(inc_days, curves.get("30d") or [])
        try:
            same_time = self.same_time()
        except Exception as e:                  # noqa: BLE001 -- a comparison line, never the page
            log(f"same time of day on earlier days not read ({type(e).__name__}: {e})")
            same_time = []

        # fills for the fills table, newest first, as far back as the day history
        fills_from = min([d["s"] for d in days.values()] + [self.windows["7d"]["start"]])
        fills_out = []
        for f in reversed(self.fills):
            if f["ts"] < fills_from:
                break
            mo = self.markouts.get(f["id"])
            fr = {"ts": round(f["ts"]), "t": f["t"], "side": f["side"], "px": round(f["px"], 2),
                  "n": round(f["n"], 2), "pad": f["pad"], "taker": f["taker"],
                  "pos1": round(f["pos1"], 1)}
            d = 1.0 if f["side"] == "bid" else -1.0
            if mo:
                fr["mk"] = round(d * (mo[0] - f["px"]) * f["n"] / 100.0, 3)
                fr["mkc"] = round(d * (mo[0] - f["px"]), 2)
            elif f["id"] in self.markouts:
                fr["mk_na"] = 1
            elif f["ts"] + MARKOUT_SECS > self.now:
                fr["mk_pending"] = 1
            if not (f["pad"] or f["taker"]):
                # cents per contract, signed for our side: the edge at the fill
                # (vs the arrival book's mid) and the other horizons
                if f.get("mid") is not None:
                    fr["ec"] = round(d * (f["mid"] - f["px"]), 2)
                h = self.markouts_h.get(f["id"]) or {}
                for hk in ("m5", "m4"):
                    if h.get(hk):
                        fr[hk + "c"] = round(d * (h[hk][0] - f["px"]), 2)
                nv = self.now_values.get(f["t"])
                if nv is not None:
                    fr["mtc"] = round(d * (nv[0] - f["px"]), 2)
                    if nv[1] == "settled":
                        fr["mts"] = 1
            fills_out.append(fr)

        health = self._health(cycle_ts)
        opp = self._opportunities(selected, cur) if self.api else {"off": True}
        t1 = time.time()
        evq = self._evq(cur, markets)
        self._t("evq", t1)
        proj = self.projection(snap_by_t, cycle_ts)     # after the API import: the size schedule
        # fills through the day: resting $ per family per hour + the size schedule
        fday = fill_day_payload(
            self.rest, lambda tk: self.fam(series_of(tk))[0],
            int((self.now - HISTORY_DAYS * 86400) // 3600), int(self.now // 3600) + 1,
            self.now,
            mult_of=(lambda d: long_dated_hour_mults(_imm_mod, d)) if _imm_mod is not None else None)
        self._t("assemble", t0)

        roll = wins["roll"]
        roll_rew = sum(v["rew"] for v in roll[0].values())
        roll_pnl = sum(v["pnl"] for v in roll[0].values()) if roll[1][2] else None

        mid_w = self.mid_windows(wins, days, inc_days)
        model = {
            "generated": self.now,
            "generated_et": datetime.fromtimestamp(self.now, ET).strftime("%a %b %d, %I:%M %p ET").replace(" 0", " "),
            "windows": {k: dict(w, pnl_na=not wins[k][1][2], **mid_w[k])
                        for k, w in (list(self.windows.items()) + list(short_meta.items())
                                     + ([("all", inc_meta)] if inc_meta else []))},
            "inc": inc_page,
            "edges": {k: list(v[1][:2]) for k, v in wins.items()},
            "decisions": self._decision_mix(),
            "markets": markets, "events": events, "paths": per_market_paths,
            "curves": curves, "history": hist, "ledger_max": ledger_max,
            "same_time": same_time, "floor": payout_floor_now(self.now),
            "days": days, "day_fields": list(DAY_FIELDS), "fx_keys": list(FX_KEYS),
            "fcurves": fcurves, "changes": changes, "realize": realize, "proj": proj,
            "struct_cover": self._struct_cover(held),
            "sizes": series_sizes(_imm_mod, {m["ser"] for m in markets.values()}),
            "fills": fills_out, "fday": fday, "halts": halts, "health": health, "opp": opp,
            "evq": evq,
            "exits": [{"ts": round(e["ts"]), "t": e["t"], "pos": round(e["pos"], 2),
                       "avg": round(e["avg"], 2), "mark": round(e["mark"], 2),
                       "kind": e["kind"], "label": e["label"], "amount": round(e["amount"], 2),
                       "realized": e["realized"], "px": e.get("settle_px")}
                      for e in self.exits if e["ts"] >= self.windows["7d"]["start"]],
            "bot": {
                "reward_est_today": _f(st.get("reward_est_today")),
                "reward_paid_today": _f(st.get("reward_paid_today")),
                "pnl_today": _f(st.get("pnl_today_carry")),
                # the status file's own figure at this build: the live strip adds the
                # bot's change since to the page's ET-day trading P&L
                "status_pnl": (_f(stat.get("pnl_today")) if stat.get("pnl_today") is not None else None),
                "status_at": iso_ts(stat.get("updated_at")),
                "day_key": st.get("halt_day_key"),
                "roll_rew_ours": round(roll_rew, 2),
                "roll_pnl_ours": (round(roll_pnl, 2) if roll_pnl is not None else None),
                "unrealized_mtm": _f(stat.get("unrealized_mtm")),
                "loss_limit": _f(self.env.get("IMM_DAILY_LOSS_LIMIT"), 1200.0),
                "scan_loss_limit": _f(self.env.get("IMM_SCAN_DAILY_LOSS_LIMIT"), 200.0),
                "scan_pnl": _f(st.get("scan_pnl_carry")),
                # the bot's own verdict (roll-day keyed); scan_halt_day keeps
                # the last trip's day forever, so its mere presence is no halt
                "scan_halted": bool(stat.get("scan_halted_today")),
                "halted_until": _f(st.get("halted_until")),
                "markets_line": stat.get("markets_line", ""),
                "selected": len(selected), "scan_slots": stat.get("scan_slots"),
                "reward_history": st.get("reward_history") or {},
                "reward_paid_history": st.get("reward_paid_history") or {},
                "inventory_contracts": _f(stat.get("inventory_contracts")),
                "max_events": _f(self.env.get("IMM_MAX_MARKETS"), 0) or None,
                "budget": _f(self.env.get("IMM_COLLATERAL_BUDGET"), 0) or None,
            },
            "config": {k: v for k, v in sorted(self.env.items())},
            "credits": {"ledger_max": ledger_max,
                        "lifetime_imm": _f((self.calib or {}).get("credited_imm_attributable")),
                        "est_lifetime": _f(st.get("reward_est_lifetime"))},
            "snapshot_ts": self.snapshot_ts,
            "timing": self.timing, "warnings": self.warnings,
        }
        t0 = time.time()
        model["acct"] = self._account(model)
        self._t("account", t0)
        t0 = time.time()
        model["cash"] = self._cash(model)
        self._t("cash", t0)
        t0 = time.time()
        model["dark"], model["dark_err"] = self._dark()
        self._t("dark", t0)
        if self.b_dir:
            t0 = time.time()
            try:
                model["acct_b"] = self._account_b()
            except Exception as e:      # noqa: BLE001  never A's page
                log(f"! account B: {e!r}")
                model["acct_b"] = {"err": f"{type(e).__name__}: {e}"}
            self._t("account_b", t0)
        # positions are valued at Kalshi's last trade from this snapshot on
        # (parse_marks_file), at the bot's own marks before it
        model["last_from"] = round(self.switch[0]) if self.switch else None
        return model

    def _dark(self):
        """(D.dark, error): the DARK MARKETS section (P3 of the hand-intervention
        study, 2026-12-03: "every dark market says why"). Every market the bot
        screened at its last refresh that rested nothing for 30+ minutes, by
        the reason that binds, with the bot's estimate of its $/day and the fix:
        imm_why.dark_list, the same chain `python imm_why.py TICKER` prints for
        one market. The reasons that need a decision come first; each keeps its
        DARK_PER_GROUP biggest markets. (None, why) when it cannot be built."""
        try:
            if _import_imm()[1] is None:
                return None, "incentive_mm did not import"
            import imm_why
            d = imm_why.dark_list(datetime.fromtimestamp(self.now, timezone.utc))
        except Exception as e:                       # noqa: BLE001
            self.warnings.append(f"dark markets: {e!r:.160}")
            return None, f"{type(e).__name__}: {str(e)[:120]}"
        for g in d.get("by_reason") or []:
            g["markets"] = g["markets"][:DARK_PER_GROUP]
        return d, None

    def _evq(self, cur, markets):
        """D.evq, the Events section (Jack 2026-11-14: "add a section of
        running events quoted chronologically by recency, and upcoming events
        that expect to be quoted"). "live": every event resting a quote now
        (the last cycle, pads aside), newest run first (event_runs); "up":
        fetch_upcoming's rows that expect to quote (yes / maybe), soonest
        first, plus the biggest "no" ones, re-read every UPCOMING_TTL_MIN in
        an API build."""
        runs = event_runs(self.rest, self.rs, event_of, self.now)
        progs = self.progs or {}
        by_ev = defaultdict(list)
        for t, c in cur.items():
            if c["q"] > 0:
                by_ev[event_of(t)].append(t)
        live = []
        for ev, ts in by_ev.items():
            r = runs.get(ev) or {}
            p = progs.get(ev) or {}
            m0 = markets.get(ts[0]) or {}
            live.append({
                "ev": ev, "fam": m0.get("fam") or self.fam(series_of(ts[0]))[0],
                "grp": m0.get("grp"), "what": p.get("what") or "",
                "since": round(r["since"]) if r else None, "ex": 1 if r.get("exact") else 0,
                "first": round(r["first"]) if r else None, "older": 1 if r.get("older") else 0,
                "nq": len(ts), "n": p.get("n") or len(ts),
                "two": sum(1 for t in ts if cur[t]["q"] == 2),
                "usd": round(sum(cur[t]["usd"] for t in ts), 2),
                "est": round(sum(cur[t]["est_day"] for t in ts), 2),
                "pool": round(p["pool_day"], 2) if p.get("pool_day") is not None
                else round(sum(cur[t]["pool_day"] for t in ts), 2),
                "end": round(p["end"]) if p.get("end") else None,
            })
        live.sort(key=lambda x: -(x["since"] or 0))
        out = {"live": live, "hist_days": HISTORY_DAYS, "gap_h": RUN_GAP_HOURS, "up": None,
               "up_at": None, "up_err": None, "up_off": not self.api}
        if self.upcoming_fn is not None:
            up, out["up_at"], out["up_err"] = self.upcoming_fn(), self.now, None
        elif self.api and progs:
            gaps, imm = _import_imm()
            if gaps is None:
                return out
            now_utc = datetime.fromtimestamp(self.now, timezone.utc)
            active = {t for rec in progs.values() for t in rec.get("tickers") or []}
            up, out["up_at"], out["up_err"] = _api_cached(
                "upcoming", UPCOMING_TTL_MIN, self.api_force,
                lambda: fetch_upcoming(gaps, imm, now_utc, active), later=self.api_later)
        else:
            return out
        if up:
            rows = [r for r in up["rows"] if r["end"] > self.now]
            for r in rows:
                r["fam"], r["grp"] = self.fam(r["series"])
            keep = [r for r in rows if r["kind"] in ("yes", "maybe")]
            no = [r for r in rows if r["kind"] == "no"]
            no.sort(key=lambda r: -r["est"])
            out["up"] = dict({k: v for k, v in up.items() if k != "rows"},
                             rows=sorted(keep, key=lambda r: r["start"]),
                             no=sorted(no[:60], key=lambda r: r["start"]), n_no=len(no),
                             no_pool=round(sum(r["pool"] for r in no), 2))
        return out

    def _account(self, model):
        """D.acct, the Health tab's account card: "live" = account_now
        (cached ACCOUNT_TTL_MIN; a failed read serves the last one with "err";
        "off" in a --no-api build), "at" its read time, and "email" = the
        last ACCOUNT_EMAIL_DAYS mornings' days as the 7am email kept them,
        oldest first."""
        store = load_json(os.path.join(STATUS_DIR, DAY_BY_BOT_FILE), {}) or {}
        out = {"live": None, "at": None, "err": None, "off": not self.api,
               "email": [dict(v, date=d) for d, v in sorted(store.items())[-ACCOUNT_EMAIL_DAYS:]]}
        if not self.api:
            return out
        pre = getattr(self, "acct_read", None)
        val, at, err = _api_cached("account", ACCOUNT_TTL_MIN, self.api_force,
                                   lambda: account_now(model, time.time(), pre=pre))
        if pre is not None:
            pre.release()            # a read the cache made needless: the log's stream back
        if isinstance(val, dict) and "cash" in val:
            val = dict(val)
            self.cash_live = val.pop("cash")
        out.update(live=val, at=at or None, err=err)
        return out

    def _account_b(self):
        """D.acct_b, the Health tab's Account B section: "bot" from its own
        files, "kalshi" = b_account (cached ACCOUNT_TTL_MIN; a failed read
        serves the last one with "err"), "caps" its newest line on the caps
        over both accounts."""
        d = self.b_dir
        st = load_json(os.path.join(d, "imm_state.json"), {}) or {}
        stat = load_json(os.path.join(d, "status_incentive_mm.json"), {}) or {}
        cycle = iso_ts(stat.get("updated_at"))
        halt = os.path.exists(os.path.join(d, "HALT")) or _f(stat.get("halted_until")) > self.now
        since = bot_roll_start(self.now)
        fresh = cycle is not None and cycle >= since      # its day's figures are this day's
        out = {"bot": {"state": ("not running" if not cycle or self.now - cycle > B_STALE_SECS else
                                 "halted" if halt else "running"),
                       "mode": stat.get("mode"), "cycle": cycle, "line": stat.get("markets_line"),
                       "fills": b_fills(d, since),
                       "pnl": _f(stat.get("pnl_today")) if fresh else None,
                       "realized": _f(stat.get("realized_today")) if fresh else None,
                       "unrealized": _f(stat.get("unrealized_mtm")) if fresh else None,
                       "rew": _f(stat.get("reward_est_today")) if fresh else None},
               "kalshi": None, "at": None, "err": None, "caps": b_caps_line(d)}
        if not self.api:
            out["err"] = "a --no-api build"
            return out

        def read():
            if not isinstance(self.b_read, BRead):
                raise self.b_read or RuntimeError("not read in this build")
            return self.b_read.result()

        val, at, out["err"] = _api_cached("account_b", ACCOUNT_TTL_MIN, self.api_force, read)
        if val:
            own = st.get("own_pos") or {}
            out.update(at=at, kalshi=dict(val, bot_held=sum(1 for t in val["held"] if abs(_f(own.get(t))) > 1e-9)))
        return out

    def _cash(self, model):
        """D.cash, the Cash section's chart (imm_cash.build): the 7am
        snapshots and the live readings, the completed days' replayed moves
        (cached per day; up to imm_cash.MAX_SEG_PER_BUILD new ones a build,
        API builds only) and this read's moves since the newest snapshot.
        None when it fails (the chart says so)."""
        import imm_cash
        try:
            live = self.cash_live
            if live and live.get("read"):
                imm_cash.record_sample(DASH_DIR, live["read"], self.now)
            samples = imm_cash.load_samples(DASH_DIR)
            days = model.get("days") or {}
            start = min((d["s"] for d in days.values()), default=self.now - HISTORY_DAYS * 86400)
            first = (datetime.fromtimestamp(start, ET).date() - timedelta(days=1)).isoformat()
            snaps = sorted(m.group(1) for m in (
                re.search(r"pf_snapshot_(\d{4}-\d{2}-\d{2})\.json$", p)
                for p in glob.glob(os.path.join(PF_SNAPSHOT_DIR, "pf_snapshot_*.json"))) if m)
            snaps = [d for d in snaps if d >= first]
            segs, todo = [], []
            for d0, d1 in zip(snaps, snaps[1:]):
                seg = imm_cash.load_seg(CACHE_DIR, d0, d1)
                if seg:
                    segs.append(seg)
                else:
                    todo.append((d0, d1))
            if todo and self.api:
                pairs = []
                for d0, d1 in todo[-imm_cash.MAX_SEG_PER_BUILD:]:
                    S0 = load_json(os.path.join(PF_SNAPSHOT_DIR, f"pf_snapshot_{d0}.json"))
                    S1 = load_json(os.path.join(PF_SNAPSHOT_DIR, f"pf_snapshot_{d1}.json"))
                    if S0 and S1 and S0.get("created_utc") and S1.get("created_utc"):
                        pairs.append((S0, S1))
                import contextlib
                import io
                import send_portfolio_digest as spd
                buf = io.StringIO()
                try:
                    with contextlib.redirect_stdout(buf):
                        segs += imm_cash.compute_segs(spd, spd.build_client(), pairs, CACHE_DIR)
                finally:
                    for ln in buf.getvalue().splitlines():
                        if "cash:" in ln or "! " in ln:
                            log(ln.split("Z ", 1)[-1])
            segs.sort(key=lambda g: g["d0"])
            live_span = None
            if live and live.get("a0") and live.get("flows") is not None:
                live_span = {"a0": live["a0"], "flows": live["flows"], "until": live["until"]}
            markets = model.get("markets") or {}
            imm_fids = {f["id"] for f in self.fills}
            imm_tks = ({f["t"] for f in self.fills} | {t for _ts, t, _e, _d in self.realized}
                       | {e["t"] for e in self.exits} | set(self.last_snap[1]))

            def fam(tk):
                r = markets.get(tk)
                return r["fam"] if r else self.fam(series_of(tk))[0]

            def src_of(tk, kind, fid):
                if (tk in imm_tks) if kind == "settle" else (fid in imm_fids):
                    return fam(tk), "imm"
                return imm_cash.bot_src(series_of(tk)), "bot"

            out = imm_cash.build(segs, live_span, samples, (live or {}).get("transfers"),
                                 (live or {}).get("moves"), src_of, start, self.now)
            # where the cash is tied up now: the IMM's book by family, the
            # rest by bot (Jack 2026-11-14: "in case i need to emergency
            # unwind it")
            if live and live.get("positions") is not None:
                book = {t for t, v in self.last_snap[1].items() if abs(_f(v[0])) > 1e-9}

                def src_now(tk):
                    return (fam(tk), "imm") if tk in book else (imm_cash.bot_src(series_of(tk)), "bot")

                out["tied"] = imm_cash.tied(live["positions"], live.get("exposure") or {}, src_now,
                                            load_json(os.path.join(CACHE_DIR, "event_titles.json"), {}) or {},
                                            live["until"])
            return out
        except Exception as e:
            log(f"! cash chart: {e!r}")
            self.warnings.append(f"cash chart: {e!r}")
            return None

    def _decision_mix(self):
        """{family: {decision: [markets, modelled $/day]}} over the newest
        hourly selection snapshot -- every candidate the bot scored; one held at
        `payout_floor` is under the bar it faced (entry_bar_labels)."""
        out = defaultdict(lambda: defaultdict(lambda: [0, 0.0]))
        bars = entry_bar_labels(self.snapshot)
        for r in self.snapshot:
            s_ = r.get("series") or series_of(r.get("ticker") or "")
            fam, _g = self.fam(s_)
            d = bars.get(r.get("ticker") or "") or str(r.get("decision") or "?")
            cell = out[fam][d]
            cell[0] += 1
            cell[1] += _f(r.get("est_dollars_per_day"))
        return {f: {d: [c[0], round(c[1], 2)] for d, c in v.items()} for f, v in out.items()}

    # ---- halts --------------------------------------------------------------
    def _halts(self, selected, cur):
        st = self.state
        now = self.now
        by_market = {}
        side_rows, event_rows = [], []
        for k, until in (st.get("toxic_halt_until") or {}).items():
            until = _f(until)
            if until <= now:
                continue
            t, _, side = k.partition("|")
            side_rows.append({"t": t, "side": side, "until": until})
            by_market.setdefault(t, []).append(f"toxic {side} until "
                                               + datetime.fromtimestamp(until, ET).strftime("%I:%M %p").lstrip("0"))
        for ev, until in (st.get("toxic_event_halt_until") or {}).items():
            until = _f(until)
            if until <= now:
                continue
            event_rows.append({"ev": ev, "until": until})
            for t in set(selected) | set(cur):          # a quoted member is in both
                if event_of(t) == ev:
                    by_market.setdefault(t, []).append("toxic event halt")
        strikes = []
        for k, lst in (st.get("toxic_picks") or {}).items():
            lst = [x for x in lst if now - _f(x) <= 86400]
            if lst:
                t, _, side = k.partition("|")
                strikes.append({"t": t, "side": side, "n": len(lst), "last": max(_f(x) for x in lst)})
        pending = len(st.get("toxic_pending") or [])
        # the sink: today's pick-offs / halts
        t0 = self.windows["today"]["start"]
        y0 = self.windows["yesterday"]["start"]
        sink = []
        for r in self.toxic:
            if r["ts"] < y0:
                continue
            row = {k: r.get(k) for k in ("kind", "ts", "ticker", "event", "side", "fill_px",
                                          "fill_ts", "mark", "until", "pickoffs",
                                          "markets_halted", "est_per_day", "markets_picked")}
            sink.append(row)
        # mention-gate halts (event_depth_halt / event_live_halt)
        depth = []
        # only events the bot still manages: a mention-gate hold on an event
        # whose call is over stands nothing down any more
        live_events = {event_of(t) for t in set(selected) | set(cur) | set(self.guard_holds)}
        for kind, key in (("depth", "event_depth_halt"), ("live", "event_live_halt")):
            for ev, ts in (st.get(key) or {}).items():
                if ev in live_events:
                    depth.append({"ev": ev, "kind": kind, "ts": _f(ts),
                                  "strikes": (st.get("event_fill_strikes") or {}).get(ev)})
        guards = []
        for t, g in self.guard_holds.items():
            guards.append({"t": t, "guard": g["guard"], "since": g["since"],
                           "risk": g["guard"] in RISK_GUARDS,
                           "bid": g.get("bid"), "ask": g.get("ask"),
                           "inputs": {k: v for k, v in (g.get("inputs") or {}).items()
                                      if isinstance(v, (int, float, str, bool))}})
            by_market.setdefault(t, []).append("guard: " + str(g["guard"]))
        manual = os.path.exists(os.path.join(STATUS_DIR, "HALT"))
        return {"side": side_rows, "event": event_rows, "strikes": strikes,
                "pending": pending, "sink": sink, "depth": depth, "guards": guards,
                "guard_entered_today": self.guard_entered, "manual_halt_file": manual,
                "by_market": by_market,
                "hopeless_barred": len(st.get("scan_hopeless_barred") or {}),
                "toxic_sink_present": bool(self.toxic)}

    # ---- per-market hourly paths ---------------------------------------------
    def _market_paths(self, markets, wins):
        """Hourly marks, position and cumulative P&L / rewards over the 7-day
        window for the markets that matter most (top 120 per window by |P&L|
        or |net|, plus the 60 biggest open positions by $ at risk), for the
        detail drawer. Compact: {"hours": [...], "m": {ticker: {p, r, k, q}}}."""
        pick = set()
        for key in ("today", "yesterday", "24h", "7d"):
            mk = wins[key][0]
            ranked = sorted(mk, key=lambda t: -max(abs(mk[t]["pnl"]), abs(mk[t]["net"])))
            pick |= set(ranked[:120])
        book = self.last_snap[1]
        risk = sorted(book, key=lambda t: -abs(book[t][0] * (book[t][1] if book[t][0] > 0
                                                              else 100 - book[t][1])))
        pick |= set(risk[:60])
        hours = sorted(h for h in self.hour_snaps if h * 3600 >= self.windows["7d"]["start"] - 3600)
        paths = {"hours": hours, "m": {}}
        if not hours:
            return paths
        real_by_t = defaultdict(list)
        for ts, t, _e, d in self.realized:
            if t in pick and ts >= self.windows["7d"]["start"] - 3600:
                real_by_t[t].append((ts, d))
        for e in self.exits:
            if e["t"] in pick and e["ts"] >= self.windows["7d"]["start"] - 3600:
                real_by_t[e["t"]].append((e["ts"], e["amount"]))
        for t in real_by_t:
            real_by_t[t].sort()
        # the switch's rebase (rebase_in) for paths that start before it
        sw = getattr(self, "switch", None)
        rb = sw[1] if sw and self.hour_snaps[hours[0]][0] < sw[0] else {}
        for t in pick:
            P, R, K, Q = [], [], [], []
            cum_real = 0.0
            ri = 0
            rl = real_by_t.get(t, [])
            hs = self.hourly.get(t, {})
            cum_rew = 0.0
            r_t = (rb.get(t) or (0.0, None))[0]
            for h in hours:
                ts, hb = self.hour_snaps[h]
                while ri < len(rl) and rl[ri][0] < ts:
                    cum_real += rl[ri][1]
                    ri += 1
                v = hb.get(t)
                u = v[0] * (v[2] - v[1]) / 100.0 if (v and v[2] is not None) else 0.0
                if r_t and ts >= sw[0]:
                    u -= r_t
                cum_rew += hs.get(h - 1, 0.0)
                P.append(round(cum_real + u, 2))
                R.append(round(cum_rew, 2))
                K.append(round(v[2], 1) if v and v[2] is not None else None)
                Q.append(round(v[0]) if v else 0)
            paths["m"][t] = {"p": P, "r": R, "k": K, "q": Q}
        return paths

    # ---- health ----------------------------------------------------------------
    def _health(self, cycle_ts):
        st, stat = self.state, self.status
        now = self.now
        upd = iso_ts(stat.get("updated_at"))
        recent = sorted(c for c in self.cycles if c >= now - 3600)
        gaps = [b - a for a, b in zip(recent, recent[1:]) if b > a]
        period = statistics.median(gaps) if gaps else None
        max_gap = max(gaps) if gaps else None
        t0 = self.windows["today"]["start"]
        runs_today = sorted(((rid, r[0], r[1]) for rid, r in self.runs.items()
                             if r[1] >= t0), key=lambda x: x[1])
        sinks = {}
        for name, ext in (("cycle_log", "csv"), ("marks", "jsonl"), ("fills", "jsonl"),
                          ("orders", "jsonl"), ("selection_events", "jsonl"),
                          ("guard_skips", "jsonl"), ("realized", "jsonl"),
                          ("toxic_halts", "jsonl"), ("book_depth", None)):
            try:
                if ext is None:
                    fs = glob.glob(os.path.join(STATUS_DIR, "book_depth", "*.jsonl.gz"))
                else:
                    fs = glob.glob(os.path.join(STATUS_DIR, f"{name}_*.{ext}"))
                sinks[name] = max(os.path.getmtime(p) for p in fs) if fs else None
            except (OSError, ValueError):
                sinks[name] = None
        lineup = lineup_rows(now)
        ledger_max = max((d for d, _e, _a in self.credit_rows), default="")
        return {
            "updated_at": upd, "age_min": round((now - upd) / 60.0, 1) if upd else None,
            "stale": (now - upd) / 60.0 > HEARTBEAT_STALE_MIN if upd else True,
            "mode": stat.get("mode"), "cycle_ts": cycle_ts,
            "cycle_period": round(period, 1) if period else None,
            "max_gap": round(max_gap, 1) if max_gap else None,
            "runs_today": [{"run": r, "start": a, "end": b} for r, a, b in runs_today],
            "errors_today": stat.get("errors_today"), "fills_today_proc": stat.get("fills_today"),
            "sinks": sinks, "lineup": lineup, "ledger_max": ledger_max,
            "snapshot_ts": self.snapshot_ts, "guard_run": self.guard_run,
            "marks_last": self.last_snap[0], "halt_file": os.path.exists(os.path.join(STATUS_DIR, "HALT")),
        }

    # ---- projected full day ----------------------------------------------------
    def projection(self, snap_by_t, cycle_ts) -> dict:
        """The Modeled-rewards card's projection (project_rest_of_day) from
        the bot's last full cycle: {"rest": $ still to come today, "rate":
        $/day at this cycle's size, "markets", "stopping": markets that stop
        before midnight, "sched": the bot's size schedule applied} or
        {"na": why}. The schedule is incentive_mm.hour_size_mult, loaded with
        the launcher env by the API sections; without it every market keeps
        its current size."""
        if not self.last_cycle:
            return {"na": "no quoting cycle logged"}
        if self.now - cycle_ts > PROJ_MAX_CYCLE_AGE_S:
            return {"na": "bot not cycling since "
                    + datetime.fromtimestamp(cycle_ts, ET).strftime("%H:%M ET")}
        imm = _imm_mod if hasattr(_imm_mod, "hour_size_mult") else None
        mult_at = None if imm is None else (
            lambda ser, ts: imm.hour_size_mult(ser, datetime.fromtimestamp(ts, timezone.utc)))
        if imm is not None and hasattr(imm, "load_daily_series_file"):
            try:                        # the bot's structural dailies take no hour window
                imm.load_daily_series_file()
            except Exception:
                pass
        # open-scan members take no hour window unless IMM_SCAN_HOUR_MULT, and
        # which series are open-scan is the bot's runtime state: the cycle
        # row's is_scan says it per market
        scan_follows = bool(getattr(imm, "SCAN_HOUR_MULT", False))
        end = et_midnight(datetime.fromtimestamp(self.now, ET).date() + timedelta(days=1))
        rows, rate, stopping = [], 0.0, 0
        for t, r in self.last_cycle.items():
            frac, pool = _f(r.get("est_frac")), _f(r.get("pool_per_day"))
            sr = snap_by_t.get(t) or {}
            stops = [x for x in (iso_ts(sr.get("cutoff")), iso_ts(sr.get("program_end"))) if x > 0]
            stop = min(stops) if stops else None
            if frac > 0 and stop is not None and stop < end:
                stopping += 1
            rate += frac * pool
            rows.append((t, frac, pool, _f(r.get("hour_mult"), 1.0), stop,
                         r.get("is_scan") == "1" and not scan_follows))
        try:
            rest = project_rest_of_day(rows, self.now, mult_at, end)
        except Exception as e:                  # a schedule error must not cost the page
            log(f"! projection with the size schedule failed ({e!r}); current size kept")
            rest, mult_at = project_rest_of_day(rows, self.now, None, end), None
        return {"rest": round(rest, 2), "rate": round(rate, 2),
                "markets": sum(1 for row in rows if row[1] > 0),
                "stopping": stopping, "sched": mult_at is not None}

    # ---- opportunities (API) -----------------------------------------------------
    def _opportunities(self, selected, cur):
        gaps, imm = _import_imm()
        if gaps is None:
            return {"error": "incentive_mm import failed"}
        now_utc = datetime.fromtimestamp(self.now, timezone.utc)
        progs, p_at, p_err = _api_cached("programs", PROGRAMS_TTL_MIN, self.api_force,
                                         lambda: fetch_programs(gaps, imm, now_utc),
                                         later=self.api_later)
        self.progs = progs                  # the Events section's titles and windows
        if progs:                           # a new launch's series files by its category too
            self.refresh_series_meta({r["series"] for r in progs.values()})
        reg_path = os.path.join(DASH_DIR, "programs_seen.json")
        reg = load_json(reg_path, {})
        if not reg:
            seen0 = load_json(os.path.join(STATUS_DIR, "imm_new_programs_seen.json"))
            for ev, v in (seen0.get("events") or {}).items():
                fs = iso_ts((v or {}).get("first_seen"))
                if fs:
                    reg[ev] = fs

        def _extra():
            """Events of NEW series launched in the last 72h that nothing
            quotes: estimate them (a routine re-listing is not news)."""
            first = {}
            for ev_, fs in reg.items():
                first[series_of(ev_)] = min(first.get(series_of(ev_), fs), fs)
            out_ = {}
            cut = self.now - 72 * 3600
            for ev, rec in (progs or {}).items():
                launched = reg.get(ev, rec["start"])
                if launched < cut or rec["end"] <= self.now + 2 * 3600:
                    continue
                if first.get(rec["series"], launched) < cut - 3600:
                    continue
                if any(t in selected or t in cur for t in rec["tickers"]):
                    continue
                if str(rec.get("bot") or "").startswith("blocked"):
                    continue
                out_[ev] = rec["tickers"]
            return out_
        gap, g_at, g_err = _api_cached("gaps", API_TTL_MIN, self.api_force,
                                       lambda: fetch_gaps(gaps, imm, now_utc, _extra()),
                                       later=self.api_later)
        # the pick-off windows table was taken off the page (Jack 2026-11-23:
        # "remove 'Pick-off windows' from daily email digest and dashboard")
        unq, u_at, u_err = _api_cached(
            "unquoted", UNQUOTED_TTL_MIN, self.api_force,
            lambda: fetch_unquoted(gaps, imm, now_utc, (gap or {}).get("rows") or []),
            later=self.api_later)
        out = {"programs_at": p_at, "gaps_at": g_at, "unquoted_at": u_at,
               "errors": {k: v for k, v in (("programs", p_err), ("gaps", g_err),
                                            ("unquoted", u_err)) if v}}
        # the shared calls, so a new launch the weekly email would pass is not
        # flagged promising beside it
        calls = {r["series"]: {"call": r["call"], "why": r["why"], "ok": bool(r.get("promising"))}
                 for r in (unq or {}).get("rows") or []}
        if unq:
            out["unquoted"] = {"rows": unq["rows"], "ctx": unq.get("ctx") or {},
                               "enrolled": unq.get("enrolled") or []}
        # first-seen registry (seeded above from the new-programs email's seen-file)
        gap_by_ev = {r["event"]: r for r in (gap or {}).get("rows", [])} if gap else {}
        for ev, x in ((gap or {}).get("extra") or {}).items():
            g0 = dict(gap_by_ev.get(ev) or {"event": ev, "reason": "", "n": x["n_tried"],
                                              "partial": True})
            g0.update(est=x["est"], yld=x["yld"], n_est=x["n_est"],
                      partial=x["n_est"] < len((progs or {}).get(ev, {}).get("tickers") or []))
            gap_by_ev[ev] = g0
        new_rows = []
        if progs:
            changed = False
            for ev, rec in progs.items():
                if ev not in reg:
                    reg[ev] = min(self.now, rec["start"])
                    changed = True
            if changed:
                try:
                    os.makedirs(DASH_DIR, exist_ok=True)
                    with open(reg_path + ".tmp", "w", encoding="utf-8") as f:
                        json.dump(reg, f)
                    os.replace(reg_path + ".tmp", reg_path)
                except OSError:
                    pass
            horizon = self.now - 7 * 86400
            series_first = {}
            for ev, fs in reg.items():
                ser = series_of(ev)
                series_first[ser] = min(series_first.get(ser, fs), fs)
            seen = load_json(os.path.join(STATUS_DIR, "imm_new_programs_seen.json"))
            for ser, v in (seen.get("series") or {}).items():
                fs = iso_ts((v or {}).get("first_seen"))
                if fs:
                    series_first[ser] = min(series_first.get(ser, fs), fs)
            for ev, rec in progs.items():
                # an event the morning email saw first carries the email's run
                # time; its program start is the earlier, truer launch
                launched = min(reg.get(ev, rec["start"]), rec["start"])
                if launched < horizon or rec["end"] <= self.now:
                    continue
                q_cur = sum(1 for t in rec["tickers"] if t in cur and cur[t]["q"] > 0)
                q_sel = sum(1 for t in rec["tickers"] if t in selected)
                est_day = sum(cur[t]["est_day"] for t in rec["tickers"] if t in cur)
                g = gap_by_ev.get(ev)
                fam, grp = self.fam(rec["series"])
                row = {"ev": ev, "ser": rec["series"], "fam": fam, "grp": grp,
                       "what": rec["what"], "n": rec["n"], "pool": rec["pool_day"],
                       "pool_total": rec["pool_total"], "start": rec["start"], "end": rec["end"],
                       "launched": launched, "bot": rec["bot"], "q": q_cur, "sel": q_sel,
                       "est_now": round(est_day, 2),
                       "series_first": series_first.get(rec["series"], launched)}
                if g:
                    row.update(g_est=g["est"], g_yld=g["yld"], g_reason=g["reason"],
                               g_n=g["n"], g_nest=g["n_est"], g_partial=g["partial"])
                new_rows.append(row)
            new_rows.sort(key=lambda r: -r["launched"])
            out["feed"] = {"events": len(progs), "pool_day": round(sum(r["pool_day"] for r in progs.values()), 2),
                           "markets": sum(r["n"] for r in progs.values())}
        out["new_groups"] = {str(h): new_event_groups(new_rows, self.now - h * 3600, self.now,
                                                      calls)
                             for h in (24, 72, 168)}
        price_launches_90d(out["new_groups"], self.now)
        out["params"] = {"promising_est": PROMISING_EST, "promising_left": PROMISING_LEFT,
                         "unquoted_alert_90d": UNQUOTED_ALERT_90D}
        if gap:
            out["gaps"] = sorted(gap["rows"], key=lambda d: (
                -(d["yld"] if d.get("yld") is not None else -1),
                -(d["est"] if d["est"] is not None else -1), -d["pool"]))[:60]
            out["gaps_ctx"] = gap.get("ctx") or {}
        return out


# ----------------------------------------------------------------------------
# New events: grouped by series, flagged
# ----------------------------------------------------------------------------

_DELIBERATE = ("blocklisted", "frozen", "excluded family")


def _deliberate(row: dict) -> bool:
    """Off by a standing decision (launcher blocklist / freeze / an open-scan
    family exclusion), not by anything the bot's economics could change."""
    reason = str(row.get("g_reason") or "")
    bot = str(row.get("bot") or "")
    return reason.startswith(_DELIBERATE) or "excluded family" in reason \
        or bot.startswith("blocked")


def new_event_groups(rows, cut: float, now: float, calls=None):
    """Events launched since `cut`, one group per series, flagged.

    A group is ROUTINE when its series already had events before `cut`
    (daily rain, state gas, weekly YouTube...): Kalshi re-listing a family the
    bot already handles is not news. `left` is the money still in the
    programs, pool $/day x days remaining -- a 15-minute program at $480/day
    has $5 in it, so ranking by $/day would bury real launches under noise.

    Flags (only for NEW series -- not routine re-listings -- where nothing is
    quoted or selected, not off by a standing decision, with 2h+ left):
      promising        the bot's estimator says its ladder would earn
                       >= PROMISING_EST $/day there (or half that at >= 2%/day
                       ROI), and >= $3 over the time left in the programs
      unestimated pool no estimate yet (the estimator's book budget did not
                       reach it) but >= PROMISING_LEFT dollars left.
    `calls` {series: {"call", "why", "ok"}} are imm_unquoted's (the weekly
    email's): a group carries its series' call, and one the scorer would not
    add ("ok" false: PASS / DON'T QUOTE) is not flagged at all."""
    groups = {}
    for r in rows:
        if r["launched"] < cut or r["end"] <= now:
            continue
        g = groups.get(r["ser"])
        if g is None:
            g = groups[r["ser"]] = {
                "ser": r["ser"], "fam": r["fam"], "grp": r["grp"], "what": r.get("what") or "",
                "routine": r.get("series_first", r["launched"]) < cut - 3600,
                "n_ev": 0, "n": 0, "pool": 0.0, "left": 0.0, "launched": r["launched"],
                "last_launch": r["launched"], "end": r["end"], "remain_h": 0.0, "q": 0, "sel": 0,
                "est_now": 0.0, "g_est": None, "g_n_est": 0, "g_yld": None,
                "reasons": Counter(), "deliberate": True, "events": []}
        remain_d = max(0.0, r["end"] - now) / 86400.0
        left = r["pool"] * remain_d
        g["n_ev"] += 1
        g["n"] += r["n"]
        g["pool"] += r["pool"]
        g["left"] += left
        g["launched"] = min(g["launched"], r["launched"])
        g["last_launch"] = max(g["last_launch"], r["launched"])
        g["end"] = max(g["end"], r["end"])
        g["remain_h"] = max(g["remain_h"], remain_d * 24.0)
        g["q"] += r["q"]
        g["sel"] += r["sel"]
        g["est_now"] += r.get("est_now") or 0.0
        if r.get("g_est") is not None:
            g["g_est"] = (g["g_est"] or 0.0) + r["g_est"]
            g["g_n_est"] += 1
        if r.get("g_yld") is not None:
            g["g_yld"] = max(g["g_yld"] or 0.0, r["g_yld"])
        g["reasons"][str(r.get("g_reason") or r.get("bot") or "")] += 1
        g["deliberate"] = g["deliberate"] and _deliberate(r)
        g["events"].append(dict(r, left=round(left, 2)))
    out = []
    for g in groups.values():
        flag = ""
        unquoted = g["q"] == 0 and g["sel"] == 0
        # a routine re-listing (tomorrow's KXTRUMPAPPROVE, the next state-gas
        # day) is picked up by the bot's own refresh: never flag it
        if unquoted and not g["deliberate"] and not g["routine"] and g["remain_h"] >= 2.0:
            est = g["g_est"]
            if est is not None and (est >= PROMISING_EST
                                    or (est >= PROMISING_EST / 2 and (g["g_yld"] or 0.0) >= 0.02)) \
                    and est * g["remain_h"] / 24.0 >= 3.0:
                flag = "promising"
            elif est is None and g["left"] >= PROMISING_LEFT:
                flag = "unestimated pool"
        c = (calls or {}).get(g["ser"])
        if c:
            g["call"], g["why"] = c["call"], c["why"]
            if not c["ok"]:
                flag = ""
        g["flag"] = flag
        g["reason"] = g.pop("reasons").most_common(1)[0][0] if g["n_ev"] else ""
        g["events"].sort(key=lambda e: -e["left"])
        g["events"] = g["events"][:40]
        for k in ("pool", "left", "est_now"):
            g[k] = round(g[k], 2)
        if g["g_est"] is not None:
            g["g_est"] = round(g["g_est"], 2)
        out.append(g)
    out.sort(key=lambda g: (g["flag"] != "promising", g["routine"], -g["left"]))
    return out


# ----------------------------------------------------------------------------
# Render
# ----------------------------------------------------------------------------

SUMMARY_NAME = "imm_dashboard_summary.json"
DARK_PER_GROUP = 25        # markets kept per reason in D.dark (the page lists the biggest)
SUMMARY_WINDOWS = ("today", "yesterday", "24h", "7d")
SUMMARY_EVENT_WINDOWS = ("yesterday", "7d")


def summary_of(model: dict) -> dict:
    """The morning email's slice of the page (send_imm_digest reads it, so the
    email shows the page's own numbers -- Jack 2026-10-02: "yesterday RAW
    will equal the dashboard's total trading P&L"). Every figure is a card's
    own sum over the per-market rows, as the page adds them up (aggregate()):
      windows  each window's modeled rewards / trading P&L / realized / change
               in marks, plus each event's [rewards, P&L] for yesterday and
               the 7 days; pnl_na = the position log does not cover it
      days     each ET day as its day card shows it (click the day on the
               page); pnl None where "ok" is false, live = the day was still
               running at this build
    pnl_mid is the trading P&L with positions at the middle of the book
    instead of Kalshi's last trade (Builder.mid_gap); None when not on file."""
    def at_mid(pnl, w):
        return None if w.get("mid_gap") is None else round(pnl + w["mid_gap"], 2)
    wins = {}
    for key in SUMMARY_WINDOWS:
        w = (model.get("windows") or {}).get(key)
        if not w:
            continue
        tot = dict.fromkeys(("rew", "pnl", "real", "du", "fills", "cts"), 0.0)
        evs = defaultdict(lambda: [0.0, 0.0])
        for rec in (model.get("markets") or {}).values():
            o = (rec.get("w") or {}).get(key)
            if not o:
                continue
            for k in tot:
                tot[k] += _f(o.get(k))
            if key in SUMMARY_EVENT_WINDOWS:
                e = evs[rec["ev"]]
                e[0] += _f(o.get("rew"))
                e[1] += _f(o.get("pnl"))
        out = {"start": w.get("start"), "end": w.get("end"), "desc": w.get("desc"),
               "pnl_na": bool(w.get("pnl_na")), **{k: round(v, 2) for k, v in tot.items()},
               "pnl_mid": at_mid(tot["pnl"], w)}
        if key in SUMMARY_EVENT_WINDOWS:
            out["e"] = {ev: [round(a, 4), round(b, 4)] for ev, (a, b) in sorted(evs.items())}
        wins[key] = out
    f = model.get("day_fields") or list(DAY_FIELDS)
    ix = {k: f.index(k) for k in ("rew", "pnl", "fills", "cts")}
    gen = _f(model.get("generated"))
    days = []
    for iso in sorted(model.get("days") or {}):
        dd = model["days"][iso]
        tot = dict.fromkeys(ix, 0.0)
        for row in (dd.get("m") or {}).values():
            for k, i in ix.items():
                tot[k] += _f(row[i])
        ok = bool(dd.get("ok"))
        days.append({"d": iso, "ok": ok, "live": _f(dd.get("e")) >= gen - 1,
                     "rew": round(tot["rew"], 2), "pnl": round(tot["pnl"], 2) if ok else None,
                     "pnl_mid": at_mid(tot["pnl"], dd) if ok else None,
                     "fills": int(tot["fills"]), "cts": round(tot["cts"], 1)})
    return {"generated": model.get("generated"), "generated_et": model.get("generated_et"),
            "windows": wins, "days": days}


def write_summary(model: dict, path: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(summary_of(model), fh, separators=(",", ":"))
    os.replace(tmp, path)


def render(model: dict) -> str:
    with open(TEMPLATE_PATH, encoding="utf-8") as f:
        tpl = f.read()
    blob = json.dumps(model, separators=(",", ":"), default=str)
    # a JSON string inside <script> must not be able to close the tag
    blob = blob.replace("</", "<\\/").replace("<!--", "<\\!--")
    b = model.get("acct_b")
    try:
        part = account_b_html(b) if b else ""
    except Exception as e:      # noqa: BLE001  never A's page
        log(f"! account B's section not drawn: {e!r}")
        part = ('    <div class="sub-h" id="acctB">Account B<span class="note">this section could not be '
                'drawn; the build log says why</span></div>\n')
    return tpl.replace(B_MARK, part).replace("/*__IMM_DATA__*/null", blob)


LOG_MAX_BYTES = 2_000_000


def _redirect_to_log(path: str) -> None:
    """stdout/stderr -> `path` (append, UTF-8), trimmed to its last half once
    it passes LOG_MAX_BYTES so a 10-minute cadence cannot grow it forever."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX_BYTES:
            with open(path, "rb") as f:
                f.seek(-LOG_MAX_BYTES // 2, os.SEEK_END)
                tail = f.read()
            with open(path, "wb") as f:
                f.write(tail[tail.find(b"\n") + 1:])
        fh = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
        sys.stdout = sys.stderr = fh
    except OSError:
        pass


# THE FAST CORES (Jack 2026-12-13: "make the page assembly faster too"). The
# box's i7-1355U has 2 fast cores and 8 efficient ones. The task starts the
# build hidden at below-normal priority, and Windows keeps such a process on
# the efficient cores (EcoQoS). Same data, same code, 12/14: the assembly took
# 22.8 / 18.1 s there against 9.9 / 7.5 s on the fast cores, the whole build
# 36.5 / 29.9 s against 14.7 / 13.6 s. The bot opted out on 10/11
# (incentive_mm._no_power_throttling). The build opts out too. It keeps its
# below-normal priority, so the bot still wins any core they share. Off from
# the next build: a file FAST_CORES_OFF in the dashboard folder, or
# IMM_DASH_FAST_CORES=0.
FAST_CORES_OFF = "FAST_CORES_OFF"


def fast_cores() -> str:
    """Opt this process out of Windows' power throttling
    (ProcessPowerThrottling: EXECUTION_SPEED controlled and off), so the
    build runs on the fast cores. Returns what it did, for the log. Never
    raises."""
    if sys.platform != "win32":
        return "left to the OS (not Windows)"
    if os.environ.get("IMM_DASH_FAST_CORES", "1") == "0":
        return "left to Windows (IMM_DASH_FAST_CORES=0)"
    if os.path.exists(os.path.join(DASH_DIR, FAST_CORES_OFF)):
        return f"left to Windows (the {FAST_CORES_OFF} file)"
    try:
        import ctypes
        from ctypes import wintypes

        class _PPTS(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG),
                        ("StateMask", wintypes.ULONG)]
        # a private kernel32 handle with typed arguments: the pseudo-handle -1
        # overflows ctypes' default int (as in the bot)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                              ctypes.c_void_p, wintypes.DWORD]
        k32.SetProcessInformation.restype = wintypes.BOOL
        st = _PPTS(1, 0x1, 0x0)       # CURRENT_VERSION, EXECUTION_SPEED, not throttled
        if k32.SetProcessInformation(k32.GetCurrentProcess(), 4,      # ProcessPowerThrottling
                                     ctypes.byref(st), ctypes.sizeof(st)):
            return "fast cores (power throttling off)"
        return f"left to Windows (SetProcessInformation error {ctypes.get_last_error()})"
    except Exception as e:      # noqa: BLE001
        return f"left to Windows ({e!r})"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-api", action="store_true", help="local sinks only")
    ap.add_argument("--api-refresh", action="store_true", help="ignore the API cache TTL")
    ap.add_argument("--open", action="store_true", help="open the page when done")
    ap.add_argument("--out", default=OUT_HTML)
    ap.add_argument("--json", default=None, help="also dump the model JSON here")
    ap.add_argument("--backfill-archive", action="store_true",
                    help="once: save every day older than the history to the day archive (since inception), then exit")
    ap.add_argument("--fill-day-mid", action="store_true",
                    help="once: work out the mid-price gap of the days older than the history (since inception), then exit")
    ap.add_argument("--log", default=None,
                    help="append output here (the scheduled task runs under pythonw, which has no console)")
    args = ap.parse_args(argv)
    if args.log:
        _redirect_to_log(args.log)
    t0 = time.time()
    os.makedirs(DASH_DIR, exist_ok=True)
    if args.backfill_archive:
        try:
            n = backfill_archive()
        except Exception:
            log("! backfill failed:\n" + traceback.format_exc())
            return 1
        log(f"backfill took {time.time() - t0:.0f}s")
        return 0 if n >= 0 else 1
    if args.fill_day_mid:
        try:
            fill_day_mid()
        except Exception:
            log("! mid-price gaps failed:\n" + traceback.format_exc())
            return 1
        return 0
    log(f"cores: {fast_cores()}")
    b = Builder(time.time(), api=not args.no_api, api_force=args.api_refresh)
    try:
        model = b.build()
    except Exception:
        log("! build failed:\n" + traceback.format_exc())
        return 1
    model["timing"]["total"] = round(time.time() - t0, 2)
    page = render(model)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(page)
    retries = replace_retry(tmp, args.out)
    if retries:
        log(f"page swap took {retries} retries (a reader held the page)")
    try:                                      # the morning email reads this
        write_summary(model, os.path.join(os.path.dirname(os.path.abspath(args.out)), SUMMARY_NAME))
    except Exception as e:
        log(f"! summary write failed: {e!r}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(model, f, default=str)
    log(f"wrote {args.out} ({len(page) / 1e6:.1f} MB) in {time.time() - t0:.1f}s "
        f"timing={json.dumps(model['timing'])}")
    if args.open:
        try:
            os.startfile(args.out)       # type: ignore[attr-defined]
        except Exception as e:
            log(f"! open failed: {e!r}")
    if b.api_later:
        t1 = time.time()
        names = ", ".join(n for n, _fn in b.api_later)
        del page, model             # the box is short of RAM
        try:
            b.refresh_later()
        except Exception:
            log("! refresh after the page failed:\n" + traceback.format_exc())
        log(f"refreshed {names} after the page in {time.time() - t1:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
