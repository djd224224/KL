"""risk_daemon.py -- the independent risk daemon: WARNINGS ONLY, by email (north star, risk workstream).

WHY. Every hard limit today lives inside the process it limits: a wedged, crashed or wrong
bot has nothing outside it to watch it, and Kalshi's 30-minute order expiry is the only
control that works with the bot gone. R1 (the private memo run-logs/incentive-mm/
daily_review/moat/northstar/risk_daemon.md) designed a separate program on hard account
limits, so that one bug cannot break both the bot and its guard. Jack picked all 8
account-A limits as proposed on 2026-12-09 and approved this build ("build it").

WARNINGS ONLY (Jack 2026-12-11: "risk daemon shouldnt cancel everything automatically. just
warnings"). The memo had given a confirmed trip cancel and HALT authority. It has none, now
or later: a limit at its WARN line is a WARN email, a confirmed TRIP is a TRIP email, limit 8
is an alert, and the daemon never cancels, never writes a HALT file and never places, amends
or sizes anything. The code holds no order call at all (test_risk_daemon checks the source
for one, and that no limit's action names a cancel or a HALT).

THE EMAILS (Jack 2026-12-11: "Yes, build now", ahead of the shadow week's end). Every read logs
its "would" items and EMAILS them, one email per read with something new, to the alert inbox
(send_alert_email.py, run as a subprocess with ALERT_EMAIL_TO = ALERT_EMAIL_FROM, as the limits
audit sends; no address is in the code), with an alert_html page. What mails:
    WARN   a limit, or one key of it (a name, an event, a group), newly over its WARN line: a
           fresh crossing, at most once per ET day per key. A key that stays over does not mail
           again day after day (the rain December group, over since 11/28); it mails again after
           a read back under. A blind read changes nothing.
    TRIP   a confirmed trip: once per ET day per limit and key, while it lasts.
    alert  limit 8, the venue: trading off or 3 failed reads in 2 min OUTSIDE Kalshi's published
           hours (GET /exchange/schedule, read every 6 h, the bot's published_closure copied):
           the Thursday 03:00-05:00 ET closure reads "closed", never an alert. At most every 6 h.
    BLIND  3 reads in a row with a blind limit (or failed): at most every 6 h.
A failed send keeps its items in the state's outbox and retries them with the next read (for
6 h). OFF SWITCH: a file run-logs/risk/DISABLE, or RISK_DAEMON_EMAIL=0 (process or user env):
the items are logged as "email": {"off": ...} and dropped. Each line carries "email": what it
sent (subject, items), failed (why, queued) or off. Under the test sandbox the sender refuses.

    python risk_daemon.py --once     one read: one shadow line, a summary on stdout
    python risk_daemon.py            a read every --interval s (300), forever; a limit at
                                     its TRIP line is re-read --confirm s (60) later
    options: --imm-dir DIR --risk-dir DIR --interval S --confirm S --quiet

OUTPUT. run-logs/risk/shadow_<ET day>.jsonl (the name kept from the shadow week): one JSON line per read, with each limit's
value, its state and the action it would take:
    ok            under the WARN line
    warn          at or over WARN ("would": a WARN email on a fresh crossing, once per ET day)
    trip_pending  at or over TRIP once: a trip needs two consecutive reads >= 30 s apart
    trip          confirmed ("would": a TRIP email, the first time that ET day per key)
    closed        limit 8 inside Kalshi's published closure (no alert)
    alert         limit 8's state (alert only)
    blind         its data was missing, stale or unread: it never trips on missing data;
                  3 reads in a row with a blind limit -> "would": RISK DAEMON BLIND email
    no_key        a Kalshi-only measure (1, 2, 8) without the daemon's own key
A trip no longer HOLDS to the 5am-CT roll (the 12/09 ack, "auto-release", kept a cancel in
force; with no cancel there is nothing to hold): a key still over its trip line later that ET
day reads "TRIP email sent today" on its limit and adds nothing to "would".
State (the book, the sink offsets, the confirmations): run-logs/risk/state_a.json. The
daemon writes nothing else.

THE LIMITS (LIMITS below; the memo's section 4, all 8 PICKED by Jack 2026-12-09; WARN / TRIP lines,
each a warning email since Jack's 12/11 rule):
  1 account drop since the 5am-CT roll (Kalshi cash + Kalshi position value against its
    value at the roll, net of deposits and withdrawals)        -$2,000 / -$3,000
  2 resting order cost / (cash + Kalshi position value)        16x / 20x
  3 maker fill cost in any 5 minutes                          $10k / $30k
  4 the IMM's heartbeat older than 10 min with IMM orders resting      10 min (TRIP only)
  5 resting YES bids per name, past flat (below)              $155k / $175k
  6 resting $ per event                                       $75k / $100k
      KXFRENCHPRES-27 (at market by design)                   $200k / $250k
      the raised-cap ladder series (LADDER_CAP_SERIES, below) $200k / $250k
  7 the bot's own group stress (corr_group_stress)            1.5x / 2x its cap
  8 venue: exchange status trading off, or 3 failed reads in 2 min    alert

LIMIT 6, THE LADDER SERIES' OWN LINE (review R-261219-01; Jack 2026-12-20: "do 1, 2, 7, 10").
The general line ($75k / $100k) was measured on 30 days in which no event but the French
presidency rested past $69.2k. Jack's cap raises of 12/18-12/19 (442dbf5, 426f274, e81e183,
62ec026, 6d762e0) let a strike of 15 after-events ladder series rest up to $6,000 (FX), $5,000
(Treasury) or $3,000 (crypto, S&P), and up to $8,000 while it paces $0.80 to under $1 a period.
An FX event lists 21 strikes, so the bot's own caps allow $126k an event and $168k with every
strike at $8,000. On 12/19 the general line read over its trip on 217 of 291 reads (214 of
them confirmed trips), all of them FX events at $110k-$118k resting as Jack set them (the same
stale basis limit 2 had on 12/18); the shipped lines read ok on all 291. The 15 series (the bot's MARKET_USD_CAP_SERIES; a test holds this list
to the bot's, so a series whose cap is raised later cannot be missed) are judged at $200k /
$250k, the French presidency's lines: above anything their caps allow ($168k), so a read over
them is something the caps did not put there. Every other event keeps $75k / $100k. Still a
warning email, never an order. RISK_DAEMON_LADDER_LINES=0 puts the 15 series back on the
general line.

LIMIT 5, NET OF SHORTS (review R-261212-14; Jack 2026-12-13: "yes"). Limit 5 counts a name's
YES bids the way the bot's own name bid cap counts them since 26e3e32 (live 12/05): in a
market where the account is short YES, the bids up to the short buy the position back and
are left out, best price first; only bids past flat count. Until then the daemon counted
every bid, so on its first live day (12/12) it sent two TRIP emails on ABES and MKEL with
the worst read $134,261 against the $125,000 line, while the bot's cap held its $100,000.
The positions are Kalshi's (the daemon's own read), else the bot's own (imm_state.json
own_pos); with neither, the gross count stands. The gross figure stays in the line's src
block (imm_sink_gross, kalshi_account_gross), and src.positions says which positions
netted it. The lines moved from $100k / $125k to $155k / $175k on 12/23 (Jack: "Do all"): the
bot's cap is $150k a name since 12/22 (IMM_NAME_BID_CAP_USD), so the old trip sat inside what
the cap allows; a warning now means a name is past the cap.

SOURCES.
  The IMM's own sinks (no key needed): orders_<UTC day>.jsonl and fills_<UTC day>.jsonl in
    run-logs/incentive-mm. The resting book is rebuilt from them as risk_limit_basis.py
    (fa283c6) rebuilds it -- the same Book, copied here, its parity tested -- but kept
    INCREMENTALLY: each read tails the sinks from the offsets it saved (the orders sink is
    ~450 MB a day, ~1.6 MB per 5 minutes). A cold start (no state, or a gap over
    COLD_GAP_S) reads only the last EXPIRY_S + 5 min, found by a binary search on the
    lines' ts prefix: an order leaves at its own expiration_ts (the bot places with a
    30-minute expiry). Limits 3-6 read the book and the fills sink; limit 4 also reads the
    bot's heartbeat (status_incentive_mm.json's updated_at, as imm_health_alert reads it).
  The bot's state files, read as data, never as code: corr_groups.json (the bot's own group
    stress: limit 7's measure while the file is fresh, as the limit's lines were measured
    on it), imm_state.json (own_pos / own_avg: the held book for the daemon's own copy of
    corr_group_stress, which stands in when that file is stale or missing and is logged
    beside it in every line as a live parity check; account_value_day_start, limit 1's
    anchor on a late first read). Marks for the copy follow the bot's chain: the last
    external mid the sinks carried (the bot's prev_mid), else the bot's cost, else 50.
  Kalshi, through kalshi_reads.py only, on the daemon's OWN key (account A's key "daemon", 12/09):
    two environment variable NAMES, KEY_ID_ENV and KEY_PATH_ENV below, read from the
    process env then HKCU. Never a value in this file. Unset, half set, the file missing,
    or a key id that is a bot's -> no Kalshi read at all (kalshi_reads is not even
    imported), and limits 1, 2 and 8 read "no_key". With the key: balance, deposits and
    withdrawals, every resting order on the account, fills since 15 minutes, positions
    and the exchange status; limits 3, 5 and 6 then take the larger of the sink's and
    Kalshi's reading, and limit 4 counts the IMM's orders on Kalshi.

INDEPENDENCE. It imports no bot module: not incentive_mm, not imm_* helpers, not the crypto
bots. The four parsers the memo uses -- cand_key_of, corr_groups, corr_group_stress and
corr_cap -- are copied below and test_risk_daemon compares them with the bot's on the
same tickers. The one KL import is kalshi_reads, lazily, and only with the daemon's key.

ACCOUNT B (the second account; Jack 2027-01-01: "Build both", two-account reporting). The IMM is
moving there, and A's old positions stay until they settle, so each limit is judged on A as
before, on B, and on the two added up, and the WORST is its value ("of": a / b / both; "b": B's
own read). Adding B can only make a limit read higher, never lower: B's cash does not dilute A's
resting ratio, and a gain or a short on one account does not hide the other's loss or bids.
    1  the larger of A's drop, B's and the sum (a transfer between them nets to nothing)
    2  the worse of the two accounts' own ratios
    3  the two accounts' maker fills in one window
    4  each bot's own heartbeat and orders (B's key is "b")
    5, 6  the two books added up, per name and per event, against the same lines
    7  the group stress of the two bots' books added up, where B holds anything in the group
    8  A's reads (one exchange)
No line was added or moved for B: its own numbers are still PROPOSED (memo section 5). Without
its key B is read from its bot's files: 3 to 7 count it, and 1 and 2 say "no_key" beside it. A B
that cannot be read never costs A's read; it counts toward the BLIND email. Its key:
RISK_DAEMON_B_KALSHI_API_KEY_ID / RISK_DAEMON_B_KALSHI_PRIVATE_KEY_PATH, used for reads only, like
A's. B is read once run-logs/incentive-mm-b has an imm_state.json; off = RISK_DAEMON_B=0 (process
or user env). Its state: run-logs/risk/state_b.json. THE TASK: "KL risk-daemon", register_risk_daemon.ps1 (Jack's yes 12/09): at
logon + a 15-minute watchdog, pythonw --quiet. NOT IN THIS BUILD: the outside heartbeat ping.
The 04:30 review reads the log (section 6e). The daemon's files: the line file, its state and
email_last.html (the last email's page), all in run-logs/risk.

RAM. Light by design (the box is RAM-tight): the book is ~3-5k orders, a read parses ~2 MB of
sink, imm_state.json is sliced for its two position members instead of parsed whole. Each
line logs the process's working set when psutil is importable (the memo's cap: 150 MB).
"""
import argparse
import heapq
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
RUN_LOGS = os.path.join(HERE, "run-logs")
IMM_DIR = os.path.join(RUN_LOGS, "incentive-mm")
RISK_DIR = os.path.join(RUN_LOGS, "risk")
ET = ZoneInfo("America/New_York")
CT = ZoneInfo("America/Chicago")
ACCOUNT = "a"
MODE = "warn"                            # emails its warnings (12/11); "shadow" before
# Jack 2026-12-11: "risk daemon shouldnt cancel everything automatically. just warnings"
AUTHORITY = "warnings only (Jack 2026-12-11): emails WARN / TRIP / alert / BLIND to the alert inbox; " \
            "never cancels, never HALTs, no order call"
TRIP_EMAIL = "TRIP email"
# THE EMAILS (Jack 2026-12-11, "Yes, build now")
EMAIL_OFF_ENV = "RISK_DAEMON_EMAIL"      # "0" = no emails; so does the file run-logs/risk/DISABLE
SEND_SCRIPT = "send_alert_email.py"      # SUBJECT BODY [HTML_FILE]; ALERT_EMAIL_FROM / _PASSWORD
EMAIL_HTML_FILE = "email_last.html"      # the last email's page, beside the state
SEND_TIMEOUT_S = 60.0
OUTBOX_MAX = 40                          # unsent items kept for the next read's retry
OUTBOX_KEEP_S = 6 * 3600.0               # ... for at most this long
REPEAT_ALERT_S = 6 * 3600.0              # a venue alert or a BLIND email at most this often
SCHEDULE_PATH = "/exchange/schedule"     # Kalshi's published hours (limit 8's closure)
SCHEDULE_TTL_S = 6 * 3600.0
SCHEDULE_RETRY_S = 900.0
CLOSURE_GRACE_S = 600.0                  # trading off this soon after a published closure ends

# the daemon's own Kalshi key on account A: env var NAMES only (memo section 9, ask 1)
KEY_ID_ENV = "RISK_DAEMON_A_KALSHI_API_KEY_ID"
KEY_PATH_ENV = "RISK_DAEMON_A_KALSHI_PRIVATE_KEY_PATH"
# ACCOUNT B (docstring): its bot's folder is A's plus "-b"; its own key for the daemon
ACCOUNT_B = "b"
B_OFF_ENV = "RISK_DAEMON_B"              # "0" = the daemon as it was with one account
KEY_ENVS = {ACCOUNT: (KEY_ID_ENV, KEY_PATH_ENV),
            ACCOUNT_B: ("RISK_DAEMON_B_KALSHI_API_KEY_ID", "RISK_DAEMON_B_KALSHI_PRIVATE_KEY_PATH")}
# a key id equal to one of these (or to imm_state.json's account_key_id) is a bot's key:
# the daemon refuses it, so revoking a bot key never blinds the guard
BOT_KEY_ID_ENVS = ("IMM_KALSHI_API_KEY_ID", "IMM_B_KALSHI_API_KEY_ID", "KALSHI_API_KEY_ID")
IMM_CLIENT_PREFIX = "imm-"               # incentive_mm.CLIENT_ORDER_PREFIX + "-"

# ---------------------------------------------------------------------------------------
# THE LIMITS: the memo's section 4, account A, all 8 PICKED by Jack 2026-12-09 as proposed
# ---------------------------------------------------------------------------------------
# THE RAISED-CAP LADDER SERIES (limit 6, docstring): the after-events ladders whose strikes Jack
# let rest past the general market $ cap. The same 15 as the bot's MARKET_USD_CAP_SERIES
# (incentive_mm.py); test_risk_daemon holds the two lists together.
LADDER_CAP_SERIES = (
    "KXEURUSDEVENT", "KXGBPUSDEVENT", "KXUSDJPYEVENT", "KXAUDUSDEVENT", "KXUSDCADEVENT", "KXUSDMXNEVENT",
    "KX2YRRATEEVENT", "KX5YRRATEEVENT", "KX10YRRATEEVENT", "KX30YRRATEEVENT",
    "KXBTCEVENT", "KXETHEVENT", "KXSOLEVENT", "KXHYPEEVENT", "KXINXEVENT")
LADDER_LINES = os.environ.get("RISK_DAEMON_LADDER_LINES", "1").strip().lower() not in ("0", "off", "false", "no")


def _series_of_key(key: str) -> str:
    """An event key's series: "KXEURUSDEVENT-27JAN270930" -> "KXEURUSDEVENT"."""
    return str(key or "").split("-")[0].upper()


def lines_for(L: dict, key: str) -> Tuple[float, float]:
    """The (warn, trip) one key of a keyed limit is judged at: its own (by_key), else its
    series' (by_series), else the limit's general lines."""
    own = (L.get("by_key") or {}).get(key) or (L.get("by_series") or {}).get(_series_of_key(key))
    if own:
        return own[0], own[1]
    return L["warn"], L["trip"]

LIMITS: Dict[str, Dict[str, Any]] = {
    "1_account_drop": {
        "measure": "$ lost since the 5am-CT roll: Kalshi cash + position value against its "
                   "value at the roll, net of deposits and withdrawals",
        "warn": 2000.0, "trip": 3000.0, "action": TRIP_EMAIL, "needs_key": True,
        "basis": "1.5x the IMM's own $2,000 line; its measure reached 88% at worst in 47 days"},
    "2_resting_ratio": {
        "measure": "resting order cost on the account / (cash + Kalshi position value)",
        # RE-PICKED 28x / 34x (review R-261218-01; Jack 2026-12-19: "Do 1,2"). The 16x / 20x
        # of 12/11 were set on a $1.2-1.4m book. Jack's cap raises of 12/18-12/19 (442dbf5,
        # 426f274, e81e183, 62ec026, 6d762e0) put $2.9-3.6m resting on a $146k account: the
        # limit tripped on 29 of 300 reads on 12/18 and on all 267 on 12/19 (21.4x-24.9x). The
        # review's own 24x / 30x would still have warned on 81 of those 267. Warnings only,
        # as before: no cancel, no halt (Jack 12/11).
        "warn": 28.0, "trip": 34.0, "action": TRIP_EMAIL, "needs_key": True,
        "basis": "21.4x-24.9x on 12/19 after the 12/18-12/19 cap raises (9.4x on 12/07, 14.3x on 12/05)"},
    "3_fill_burst_5m": {
        "measure": "maker fill cost in any 5 minutes", "window_s": 300.0,
        "warn": 10000.0, "trip": 30000.0, "action": TRIP_EMAIL, "needs_key": False,
        "basis": "30 days of the IMM's fills sink: largest 5-min burst $24,925 (11/25), "
                 "p99.9 $7,331"},
    "4_dead_bot": {
        "measure": "seconds since the IMM's heartbeat, while IMM orders rest",
        "warn": None, "trip": 600.0, "action": TRIP_EMAIL,
        "needs_key": False,
        "basis": "the bot's orders rest unattended until Kalshi's 30-min expiry: the email says so in ~10 min"},
    "5_name_bids": {
        "measure": "resting YES bid cost per name (cand_key_of)",
        "warn": 155000.0, "trip": 175000.0, "action": TRIP_EMAIL,
        "needs_key": False,
        "basis": "30 days: largest name p99 $83.7k, max $101.0k (the bot's cap then $100k); "
                 "the cap is $150k since 12/22, so warn and trip sit just past it"},
    "6_event_resting": {
        "measure": "resting cost per event, both sides",
        "warn": 75000.0, "trip": 100000.0,
        "by_key": {"KXFRENCHPRES-27": [200000.0, 250000.0]},
        # THE LADDER SERIES' OWN LINE (docstring): an event of these series is judged here
        "by_series": ({s: [200000.0, 250000.0] for s in LADDER_CAP_SERIES}
                      if LADDER_LINES else {}),
        "action": TRIP_EMAIL, "needs_key": False,
        "basis": "30 days to 12/09: every event but KXFRENCHPRES-27 max $69.2k; KXFRENCHPRES-27 "
                 "p90 $167k, max $190k. The 15 raised-cap ladder series: 21 strikes at $8,000 = "
                 "$168k an event at most (12/19: FX events $110k-$118k)"},
    "7_group_stress": {
        "measure": "the bot's own group stress (corr_group_stress): the held book's loss "
                   "when the group's factor moves its shock, the worse direction",
        "warn_x_cap": 1.5, "trip_x_cap": 2.0, "action": TRIP_EMAIL,
        "needs_key": False,
        "basis": "since the caps went live 11/29: 0 trips, warns on rain December only"},
    "8_venue": {
        "measure": "exchange status says trading is off, or 3 failed Kalshi reads in 2 min",
        "failed_reads": 3, "failed_window_s": 120.0, "action": "alert email",
        "needs_key": True,
        "basis": "nothing goes through a dead venue; the 30-min expiry is the control"},
}
CONFIRM_MIN_GAP_S = 30.0          # two consecutive breaching reads at least this far apart
# THE BALANCE LAG (Jack 2026-12-11, of the 15:49 ET "down $2,072" WARN: "what are these emails?").
# Limits 1 and 2 read Kalshi's balance, where a fill moves the cash at once and the position
# value only later: at 15:49:51 cash fell $3,785 (a buy) while the position value had not moved,
# so the account read $3,867 low for ONE read (the next, 15:54:51, had it back). So these two
# confirm a WARN, like a TRIP, on two reads at least BALANCE_CONFIRM_GAP_S apart (the next
# 5-min read; a pending trip re-reads every CONFIRM_REREAD_S until then).
BALANCE_LAG_LIMITS = ("1_account_drop", "2_resting_ratio")
BALANCE_CONFIRM_GAP_S = 240.0
CONFIRM_REREAD_S = 60.0           # the loop re-reads this soon after a first TRIP read
INTERVAL_S = 300.0
BLIND_ALERT_READS = 3             # reads in a row with a blind limit -> RISK DAEMON BLIND
EXPIRY_S = 1800.0                 # the IMM's order expiry (IMM_ORDER_TTL_SECS)
COLD_WINDOW_S = EXPIRY_S + 300.0  # a cold start reads this much of the orders sink
COLD_GAP_S = EXPIRY_S + 300.0     # a saved offset older than this -> cold start
FILLS_KEEP_S = 900.0              # fills kept for the 5-minute window
BURST_LOOKBACK_S = 600.0          # windows ending in the last 10 min (the sink writes late)
HEARTBEAT_FILE = "status_incentive_mm.json"
BOT_CORR_FILE = "corr_groups.json"
BOT_CORR_FRESH_S = 900.0          # the bot writes it every 300 s
STATE_FILE = "state_a.json"
STATE_FILE_B = "state_b.json"
SEEK_SLACK = 256 * 1024
MARK_KEEP_S = 3 * 86400.0

# ---------------------------------------------------------------------------------------
# THE BOT'S PARSERS, COPIED (incentive_mm, 2026-12-09; test_risk_daemon.ParserParityTests
# compares each with the bot's on the same tickers). No import of the bot: a bot-side edit
# cannot break the guard, and a drift shows up in that test and in each line's "parity".
# ---------------------------------------------------------------------------------------
# kind -> (shock cents, cap dollars): the bot's code defaults (it reads IMM_CORR_<KIND>_*
# overrides from its env; corr_groups.json reports what it runs with, and a difference is
# logged as cap drift in each line). Limit 7's lines are 1.5x / 2x these caps.
CORR_KINDS: Dict[str, Tuple[float, float]] = {
    "rain": (20.0, 1000.0), "snow": (20.0, 1000.0), "precip": (20.0, 2000.0),
    "party": (20.0, 5000.0), "person": (100.0, 7500.0), "home": (20.0, 1000.0),
    # und: one underlying's strike ladder (2026-12-12); its shock is 2 DAILY SIGMAS priced off
    # the bot's live fairs, which the daemon does not read -- its own stand-in stress moves
    # each member CORR_UND_FALLBACK_C cents (the bot's no-read fallback); the bot's fresh
    # corr_groups.json carries the real one
    "und": (2.0, 5000.0)}
CORR_GROUP_CAPS: Dict[str, float] = {}
CORR_UND_FALLBACK_C = 20.0
# the bot's FX_EVENT_SERIES default and its crypto *EVENT pattern (_CRYPTO_ASSETS); the four
# Treasury yield ladders (2Y / 5Y / 10Y / 30Y) since 2026-12-18: the bot put them in its list on
# 12/17 (w1217-yields) and this copy missed them, so a held yield strike had no und:<NAME> group
# here while the bot's corr_groups.json was stale. test_risk_daemon now compares the two lists
# whole, not only on its sample tickers.
FX_EVENT_SERIES = frozenset((
    "KXGOLDEVENT,KXSILVEREVENT,KXCOPPEREVENT,KXUSDJPYEVENT,KXEURUSDEVENT,KXAUDUSDEVENT,"
    "KXUSDMXNEVENT,KXUSDCADEVENT,KXGBPUSDEVENT,KXINXEVENT,KX2YRRATEEVENT,KX5YRRATEEVENT,KX10YRRATEEVENT,"
    "KX30YRRATEEVENT,KXUSDARSCCL,KXUSDBRLH").split(","))
_CRYPTO_EVENT_RE = re.compile(r"^KX(SOL|ETH|BTC|XRP|ZEC|HYPE|DOGE|BNB)EVENT$")
_CORR_PARTY_RACE = frozenset({"KXHOUSERACE", "KXPRESSTATE", "KXSENATERACE", "KXGOVRACE"})
_CORR_PARTY_CONTROL = frozenset({"CONTROLH", "CONTROLS", "KXPRESPARTY"})
_CORR_SEATS_AT_LEAST = {"KXSENATESEATSD": 1, "KXSENATESEATSR": -1,
                        "KXHOUSESEATSD": 1, "KXHOUSESEATSR": -1}
_CORR_SEATS_ABOVE_BELOW = {"KXDSENATESEATS": 1, "KXRSENATESEATS": -1,
                           "KXDHOUSESEATS": 1, "KXRHOUSESEATS": -1}
_CORR_PARTY_COMBO_RE = re.compile(r"KX[A-Z]+PARTYCOMBO")
_CORR_PERSON = frozenset({"KXDPRESPRIMARY", "KXRPRESPRIMARY", "KXDPRESDELEGATE",
                          "KXRPRESDELEGATE", "KXPRESNOMD", "KXPRESNOMR", "KXPRESPERSON",
                          "KXPRESSTATEPERSON"})
_CORR_SNOW_DAY_NAMED = frozenset({"KXSNOWNYE", "KXSNOWCHRISTMAS", "KXSNOWTHANKSGIVING"})
_CORR_PRECIP_DAYS = frozenset({"KXPRECIPDAYSWEEKDAYS"})
_CORR_PARTY_SEG = {"D": 1, "DEM": 1, "R": -1, "REP": -1}
_CORR_MONTHS = {m: i for i, m in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}
_CORR_YYMON_RE = re.compile(r"(\d{2})([A-Z]{3})")
_CORR_DDMONYY_RE = re.compile(r"(\d{2})([A-Z]{3})(\d{2})")
_CORR_YYMMDD_RE = re.compile(r"(\d{2})(\d{2})(\d{2})")
_CORR_YY_RE = re.compile(r"(\d{2})")
CORR_RAIN_DAY_SPAN_DAYS = 7
# The bot's weather-family predicates, as data. precip_days_series and snow_days_series add
# the series their fair writers auto-enrolled (the "series" keys of precip_days_fair.json
# and snow_days_fair.json, which the bot loads the same way); snow_monthly_series is the
# bot's named ten plus its KX<CITY>SNOWM pattern. Two predicates are not needed:
# rain_daily_intl_series only names per-city dailies, whose day segment corr_wx_on_days
# already drops, and snow_day_series only names day series, dropped the same way.
PRECIP_DAYS_SERIES = frozenset({"KXPRECIPDAYSWEEKDAYS"})
SNOW_DAYS_SERIES = frozenset({"KXSNOWDAYS"})
SNOW_MONTHLY_SERIES = frozenset((
    "KXBOSSNOWM,KXCHISNOWM,KXDCSNOWM,KXDENSNOWM,KXDETSNOWM,KXMKESNOWM,"
    "KXMSPSNOWM,KXNYCSNOWM,KXPHILSNOWM,KXPITSNOWM").split(","))
SNOW_MONTHLY_SERIES_RE = re.compile(r"KX[A-Z]{2,6}SNOWM")
# the bot's hand-named Zillow series (incentive_mm._DEFAULT_HOME_SERIES; the launcher sets
# no IMM_HOME_SERIES) and the ones its refresher confirmed (home_value_fair.json
# "auto_series", load_wx_series): the home group (2026-12-12)
HOME_SERIES = frozenset((
    "KXSEAHOME,KXVENICEHOME,KXAUSHOME,KXCHIHOME,KXDALHOME,KXHOBHOME,KXJCHOME,"
    "KXLAHOME,KXMIAHOME,KXNYCHOME,KXPALISADESHOME,KXPALOHOME,KXPHLHOME,KXPHXHOME,"
    "KXSANTAMONICAHOME,KXSDHOME").split(","))
_WX: Dict[str, Any] = {"precip_auto": frozenset(), "snow_days_auto": frozenset(),
                       "home_auto": frozenset(), "mtimes": {}}


def corr_home_series(series: str) -> bool:
    return series in HOME_SERIES or series in _WX["home_auto"]


def precip_days_series(series: str) -> bool:
    return series in PRECIP_DAYS_SERIES or series in _WX["precip_auto"]


def snow_days_series(series: str) -> bool:
    return series in SNOW_DAYS_SERIES or series in _WX["snow_days_auto"]


def snow_monthly_series(series: str) -> bool:
    return series in SNOW_MONTHLY_SERIES or bool(SNOW_MONTHLY_SERIES_RE.fullmatch(series))


def _corr_wx_month(seg: str) -> Optional[str]:
    m = _CORR_YYMON_RE.fullmatch(seg)
    if m and m.group(2) in _CORR_MONTHS:
        return f"20{m.group(1)}-{_CORR_MONTHS[m.group(2)]:02d}"
    m = _CORR_DDMONYY_RE.fullmatch(seg)
    if m and m.group(2) in _CORR_MONTHS:
        return f"20{m.group(3)}-{_CORR_MONTHS[m.group(2)]:02d}"
    m = _CORR_YYMMDD_RE.fullmatch(seg)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"20{m.group(1)}-{m.group(2)}"
    return None


def _corr_ddmonyy(seg: str) -> Optional[date]:
    m = _CORR_DDMONYY_RE.fullmatch(seg)
    if not (m and m.group(2) in _CORR_MONTHS):
        return None
    try:
        return date(2000 + int(m.group(3)), _CORR_MONTHS[m.group(2)], int(m.group(1)))
    except ValueError:
        return None


def corr_wx_on_days(p: List[str]) -> bool:
    seg = p[1] if len(p) > 1 else ""
    if _CORR_YYMMDD_RE.fullmatch(seg):
        return True
    m = _CORR_DDMONYY_RE.fullmatch(seg)
    if not (m and m.group(2) in _CORR_MONTHS):
        return False
    if len(p) > 2 and _CORR_DDMONYY_RE.fullmatch(p[2]):
        a, b = _corr_ddmonyy(seg), _corr_ddmonyy(p[2])
        return a is not None and b is not None and 0 <= (b - a).days <= CORR_RAIN_DAY_SPAN_DAYS
    return True


def corr_groups(ticker: str) -> Tuple[Tuple[str, int], ...]:
    """The correlated-exposure groups a market belongs to, each with the sign of its YES
    against the group's factor (incentive_mm.corr_groups, copied)."""
    p = (ticker or "").split("-")
    s = p[0]
    if len(p) < 2:
        return ()
    if s in _CORR_PARTY_RACE:
        if len(p) == 4 and p[2].isdigit() and len(p[2]) == 2 and p[3] in _CORR_PARTY_SEG:
            return ((f"party:20{p[2]}", _CORR_PARTY_SEG[p[3]]),)
        return ()
    if s in _CORR_PARTY_CONTROL:
        if len(p) == 3 and p[1].isdigit() and len(p[1]) == 4 and p[2] in _CORR_PARTY_SEG:
            return ((f"party:{p[1]}", _CORR_PARTY_SEG[p[2]]),)
        return ()
    if s in _CORR_SEATS_AT_LEAST:
        if len(p) == 3 and p[1].isdigit() and len(p[1]) == 2 and p[2].isdigit():
            return ((f"party:{2000 + int(p[1]) - 1}", _CORR_SEATS_AT_LEAST[s]),)
        return ()
    if s in _CORR_SEATS_ABOVE_BELOW:
        if len(p) == 3 and p[1].isdigit() and len(p[1]) == 2 and p[2][:1] in ("A", "B") \
                and p[2][1:].isdigit():
            return ((f"party:{2000 + int(p[1]) - 1}",
                     _CORR_SEATS_ABOVE_BELOW[s] * (1 if p[2][0] == "A" else -1)),)
        return ()
    if _CORR_PARTY_COMBO_RE.fullmatch(s):
        m = _CORR_YY_RE.match(p[1])
        if len(p) >= 3 and m and p[2] in _CORR_PARTY_SEG:
            y = 2000 + int(m.group(1))
            y = y - (y % 4) if y % 4 else y - 4
            return ((f"party:{y}", _CORR_PARTY_SEG[p[2]]),)
        return ()
    if s in _CORR_PERSON:
        if len(p) == 4:                  # KXPRESSTATEPERSON-WI-28-JOSS
            if len(p[1]) == 2 and p[1].isalpha() and len(p[2]) == 2 and p[2].isdigit() \
                    and p[3].isalnum():
                return ((f"person:20{p[2]}:{p[3]}", 1),)
            return ()
        m = _CORR_YY_RE.match(p[1])
        if len(p) == 3 and m and p[2].isalnum():
            return ((f"person:20{m.group(1)}:{p[2]}", 1),)
        return ()
    if s in _CORR_PRECIP_DAYS or precip_days_series(s):
        mo = _corr_wx_month(p[1])
        return ((f"precip:{mo}", 1),) if mo else ()
    if s.startswith("KXRAIN"):
        if corr_wx_on_days(p):
            return ()
        mo = _corr_wx_month(p[1])
        return ((f"rain:{mo}", 1),) if mo else ()
    if s in _CORR_SNOW_DAY_NAMED or snow_monthly_series(s):
        if snow_days_series(s):
            return ()
        if corr_wx_on_days(p):
            return ()
        mo = _corr_wx_month(p[1])
        return ((f"snow:{mo}", 1),) if mo else ()
    if s in FX_EVENT_SERIES or _CRYPTO_EVENT_RE.match(s):
        if len(p) == 3 and re.match(r"T.|\d+P\d+$", p[2]):      # KXUSDBRLH's strikes read 5P6477
            return ((f"und:{s[2:-5] if s.endswith('EVENT') else s[2:]}", 1),)
        return ()
    if "HOME" in s:
        if not corr_home_series(s):
            return ()
        seg = p[2] if len(p) > 2 else ""
        if seg.startswith("GT") and seg[2:3].isdigit():
            return (("home:zillow", 1),)
        if seg.startswith("LT") and seg[2:3].isdigit():
            return (("home:zillow", -1),)
        return ()
    return ()


def corr_kind(key: str) -> str:
    return key.split(":", 1)[0]


def _corr_kind_on(key: str) -> bool:
    s, c = CORR_KINDS.get(corr_kind(key), (0.0, 0.0))
    return s > 0 and c > 0


def corr_shock_c(key: str) -> float:
    return CORR_KINDS.get(corr_kind(key), (0.0, 0.0))[0]


def corr_cap(key: str) -> float:
    """A group's cap in dollars (incentive_mm.corr_cap, copied); <= 0 = none."""
    if key in CORR_GROUP_CAPS:
        return CORR_GROUP_CAPS[key]
    return CORR_KINDS.get(corr_kind(key), (0.0, 0.0))[1]


def corr_move_c(sign: int, direction: int, mark_c: float, shock_c: float) -> float:
    m = min(100.0, max(0.0, float(mark_c)))
    room = (100.0 - m) if sign * direction > 0 else m
    return max(0.0, min(float(shock_c), room))


def corr_group_stress(pos: Dict[str, float], mark) -> Dict[str, dict]:
    """{group: {"up": $, "down": $, "net": contracts, "n": markets}} for a YES position book
    (incentive_mm.corr_group_stress, copied)."""
    out: Dict[str, dict] = {}
    for t, q in pos.items():
        if abs(q) < 1.0:
            continue
        gs = corr_groups(t)
        if not gs:
            continue
        mk = mark(t)
        for key, s in gs:
            if not _corr_kind_on(key):
                continue
            shock = CORR_UND_FALLBACK_C if corr_kind(key) == "und" else corr_shock_c(key)
            g = out.setdefault(key, {"up": 0.0, "down": 0.0, "net": 0.0, "n": 0})
            g["up"] += q * s * corr_move_c(s, 1, mk, shock) / 100.0
            g["down"] -= q * s * corr_move_c(s, -1, mk, shock) / 100.0
            g["net"] += q * s
            g["n"] += 1
    return out


def corr_dir_label(key: str, direction: int) -> str:
    k = corr_kind(key)
    if k == "rain":
        return "wetter" if direction > 0 else "drier"
    if k == "snow":
        return "snowier" if direction > 0 else "less snow"
    if k == "precip":
        return "more rainy weekdays" if direction > 0 else "fewer rainy weekdays"
    if k == "party":
        return "toward D" if direction > 0 else "toward R"
    if k == "person":
        code = key.rsplit(":", 1)[-1]
        return f"{code} rises" if direction > 0 else f"{code} fades"
    if k == "und":
        name = key.split(":", 1)[-1]
        return f"{name} up" if direction > 0 else f"{name} down"
    if k == "home":
        return "home values up" if direction > 0 else "home values down"
    return "up" if direction > 0 else "down"


_CAND_STATE_CODES = frozenset((
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS "
    "MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV "
    "WI WY DC PR GU VI AS MP DA").split())
_CAND_EVENT_RE = re.compile(r"^\d*([A-Z]{2})$")


def cand_key_of(ticker: str) -> Optional[Tuple[str, str]]:
    """(series, name code) of a candidate market of a per-state series
    (incentive_mm.cand_key_of, copied): SERIES-<digits><state>-<NAME> or
    SERIES-<state>-<yy>-<NAME>."""
    parts = str(ticker or "").split("-")
    if len(parts) == 4 and len(parts[1]) == 2 and len(parts[2]) == 2 and parts[2].isdigit():
        parts = [parts[0], parts[1], parts[3]]      # SERIES-<state>-<yy>-<NAME>
    if len(parts) != 3:
        return None
    s, ev, name = parts
    m = _CAND_EVENT_RE.match(ev)
    if m is None or m.group(1) not in _CAND_STATE_CODES:
        return None
    if len(name) < 3 or not name.isalpha() or name == "YES":
        return None
    return s, name


def load_wx_series(imm_dir: str) -> bool:
    """Refresh the auto-enrolled precip / snow-day series from their fair files (by mtime).
    True when a set changed (the key cache must then be cleared)."""
    changed = False
    for fname, slot in (("precip_days_fair.json", "precip_auto"),
                        ("snow_days_fair.json", "snow_days_auto")):
        p = os.path.join(imm_dir, fname)
        try:
            mt = os.path.getmtime(p)
        except OSError:
            continue
        if _WX["mtimes"].get(fname) == mt:
            continue
        try:
            with open(p, encoding="utf-8") as fh:
                got = (json.load(fh) or {}).get("series") or {}
        except (OSError, ValueError, AttributeError):
            continue
        if not isinstance(got, dict):
            continue
        _WX["mtimes"][fname] = mt
        new = frozenset(str(s) for s in got)
        if new != _WX[slot]:
            _WX[slot] = new
            changed = True
    # the Zillow series the bot's refresher confirmed (a list under "auto_series")
    p = os.path.join(imm_dir, "home_value_fair.json")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        mt = None
    if mt is not None and _WX["mtimes"].get("home_value_fair.json") != mt:
        try:
            with open(p, encoding="utf-8") as fh:
                got = (json.load(fh) or {}).get("auto_series") or []
        except (OSError, ValueError, AttributeError):
            got = None
        if isinstance(got, list):
            _WX["mtimes"]["home_value_fair.json"] = mt
            new = frozenset(str(s) for s in got if isinstance(s, str))
            if new != _WX["home_auto"]:
                _WX["home_auto"] = new
                changed = True
    return changed


# ---------------------------------------------------------------------------------------
# THE BOOK: risk_limit_basis.Book (fa283c6), copied, plus state save / load
# (test_risk_daemon.BookParityTests runs both on the same events)
# ---------------------------------------------------------------------------------------
MEASURES = ("name", "name@ser", "event", "group")


def ts_of(v) -> Optional[float]:
    """An event's time: epoch seconds, or an ISO string with an offset."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def order_cost(side: str, price_c: float, count: float) -> float:
    """$ an order puts at risk: a bid pays its price, an ask the NO side's."""
    p = min(100.0, max(0.0, float(price_c)))
    return max(0.0, float(count)) * (p if side == "bid" else 100.0 - p) / 100.0


def make_keys() -> Callable[[str, str, str], Dict[str, Tuple[str, ...]]]:
    """{measure: keys} of one order (risk_limit_basis.default_keys, on the copied parsers)."""
    cache: Dict[Tuple[str, str, str], Dict[str, Tuple[str, ...]]] = {}

    def keys(ticker: str, event: str, side: str) -> Dict[str, Tuple[str, ...]]:
        k = (ticker, event, side)
        got = cache.get(k)
        if got is not None:
            return got
        out: Dict[str, Tuple[str, ...]] = {"event": (event or ticker.rsplit("-", 1)[0],)}
        ck = cand_key_of(ticker)
        if ck and side == "bid":
            out["name"] = (ck[1],)
            out["name@ser"] = (f"{ck[0]}:{ck[1]}",)
        gs = []
        for g, sgn in corr_groups(ticker):
            d = sgn if side == "bid" else -sgn
            gs.append(f"{g}:{'up' if d > 0 else 'down'}")
        if gs:
            out["group"] = tuple(gs)
        if len(cache) > 50000:
            cache.clear()
        cache[k] = out
        return out
    keys.cache = cache  # type: ignore[attr-defined]
    return keys


class Book:
    """The resting book rebuilt from order events, with running $ sums per measure and key."""

    def __init__(self, keys: Callable[[str, str, str], Dict[str, Tuple[str, ...]]]):
        self.keys = keys
        self.orders: Dict[str, list] = {}          # oid -> [ticker, event, side, price, count, exp, keymap]
        self.sums: Dict[str, Dict[str, float]] = {m: defaultdict(float) for m in MEASURES}
        self.heap: List[Tuple[float, str]] = []
        self.unknown_amends = 0
        self.fills_matched = 0

    def _add(self, o: list, sign: float) -> None:
        c = order_cost(o[2], o[3], o[4]) * sign
        for m, ks in o[6].items():
            s = self.sums[m]
            for k in ks:
                v = s[k] + c
                if abs(v) < 1e-6:
                    del s[k]
                else:
                    s[k] = v

    def place(self, oid: str, ticker: str, event: str, side: str, price: float, count: float,
              exp: float) -> None:
        if oid in self.orders:
            self.remove(oid)
        if side not in ("bid", "ask") or count <= 0 or price is None:
            return
        o = [ticker, event, side, float(price), float(count), float(exp), self.keys(ticker, event, side)]
        self.orders[oid] = o
        self._add(o, 1.0)
        heapq.heappush(self.heap, (o[5], oid))

    def amend(self, oid: str, price: float, count: float) -> None:
        o = self.orders.get(oid)
        if o is None:
            self.unknown_amends += 1
            return
        self._add(o, -1.0)
        if price is not None:
            o[3] = float(price)
        if count is not None:
            o[4] = max(0.0, float(count))
        if o[4] <= 0:
            del self.orders[oid]
            return
        self._add(o, 1.0)

    def fill(self, oid: str, n: float) -> None:
        o = self.orders.get(oid)
        if o is None:
            return
        self.fills_matched += 1
        self._add(o, -1.0)
        o[4] -= float(n)
        if o[4] <= 1e-9:
            del self.orders[oid]
            return
        self._add(o, 1.0)

    def remove(self, oid: str) -> None:
        o = self.orders.pop(oid, None)
        if o is not None:
            self._add(o, -1.0)

    def expire(self, t: float) -> None:
        h = self.heap
        while h and h[0][0] <= t:
            exp, oid = heapq.heappop(h)
            o = self.orders.get(oid)
            if o is not None and o[5] == exp:
                self.remove(oid)

    # -- the daemon's additions --
    def totals(self) -> Dict[str, float]:
        bid = sum(order_cost(o[2], o[3], o[4]) for o in self.orders.values() if o[2] == "bid")
        ask = sum(order_cost(o[2], o[3], o[4]) for o in self.orders.values() if o[2] == "ask")
        return {"orders": len(self.orders), "bid_usd": round(bid, 2), "ask_usd": round(ask, 2),
                "resting_usd": round(bid + ask, 2)}

    def to_state(self) -> Dict[str, list]:
        return {oid: o[:6] for oid, o in self.orders.items()}

    @classmethod
    def from_state(cls, rows: Dict[str, list], keys) -> "Book":
        b = cls(keys)
        for oid, r in (rows or {}).items():
            try:
                b.place(oid, r[0], r[1], r[2], r[3], r[4], r[5])
            except (IndexError, TypeError, ValueError):
                continue
        return b


def apply_rows(book: Book, order_rows: List[Tuple[float, dict]], fill_rows: List[Tuple[float, dict]],
               marks: Dict[str, list], kinds: Dict[str, int]) -> None:
    """Run the book over one read's new sink rows, merged by time (risk_limit_basis.replay's
    per-event step), and keep each ticker's last external mid for limit 7's marks."""
    fills = sorted(fill_rows, key=lambda x: x[0])
    for t, src, o in heapq.merge(((t, 0, o) for t, o in order_rows), ((t, 1, o) for t, o in fills),
                                 key=lambda x: (x[0], x[1])):
        book.expire(t)
        _note_mark(marks, o, t)
        if src == 1:
            book.fill(o.get("order_id") or "", float(o.get("count") or 0))
            kinds["fill"] += 1
            continue
        k = o.get("kind")
        kinds[k or "?"] += 1
        oid = o.get("order_id")
        if not oid:
            continue
        if k == "place":
            px = o.get("yes_price_exact")
            px = float(px) if px not in (None, "") else o.get("price_cents")
            exp = ts_of(o.get("expiration_ts")) or (t + EXPIRY_S)
            book.place(oid, o.get("ticker") or "", o.get("event_ticker") or "", o.get("book_side") or "",
                       px, float(o.get("count") or 0), exp)
        elif k == "amend":
            book.amend(oid, o.get("price_cents"), o.get("count"))
        elif k in ("cancel", "gone", "reject"):
            book.remove(oid)


def _note_mark(marks: Dict[str, list], o: dict, t: float) -> None:
    tk = o.get("ticker")
    b, a = o.get("ext_bid"), o.get("ext_ask")
    if not tk or not isinstance(b, (int, float)) or not isinstance(a, (int, float)):
        return
    if 0 <= b <= 100 and 0 <= a <= 100:      # the bot's prev_mid: (ext_bid + ext_ask) / 2
        prev = marks.get(tk)
        if prev is None or t >= prev[1]:
            marks[tk] = [round((b + a) / 2.0, 2), t]


# ---------------------------------------------------------------------------------------
# THE SINKS: tailed from a saved offset; a cold start seeks to the window by ts
# ---------------------------------------------------------------------------------------
def _utc_day(t: float) -> date:
    return datetime.fromtimestamp(t, timezone.utc).date()


def _iso_prefix(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


class SinkTail:
    """One of the IMM's day sinks (<kind>_<UTC day>.jsonl), read forward from a saved
    (day, offset). Only complete lines are consumed; a partial last line waits."""

    def __init__(self, imm_dir: str, kind: str, cold_window_s: float, iso_ts: bool):
        self.imm_dir, self.kind = imm_dir, kind
        self.cold_window_s, self.iso_ts = cold_window_s, iso_ts

    def path(self, day: date) -> str:
        return os.path.join(self.imm_dir, f"{self.kind}_{day.isoformat()}.jsonl")

    def _seek(self, p: str, lo_iso: str) -> int:
        """A byte offset at or before the first line whose ts prefix is >= lo_iso."""
        size = os.path.getsize(p)
        lo, hi = 0, size
        with open(p, "rb") as fh:
            while hi - lo > SEEK_SLACK:
                mid = (lo + hi) // 2
                fh.seek(mid)
                fh.readline()
                line = fh.readline()
                pre = line[8:27].decode("ascii", "replace") if line.startswith(b'{"ts": "') else None
                if pre is None or pre >= lo_iso:
                    hi = mid
                else:
                    lo = mid
        return max(0, lo - SEEK_SLACK)

    def _read_from(self, p: str, off: int, t0: Optional[float], info: dict) -> Tuple[List[Tuple[float, dict]], int]:
        rows: List[Tuple[float, dict]] = []
        lo_iso = _iso_prefix(t0) if (t0 is not None and self.iso_ts) else None
        with open(p, "rb") as fh:
            fh.seek(off)
            if off > 0 and t0 is not None:        # a seek lands mid-line: resync
                off += len(fh.readline())
            while True:
                line = fh.readline()
                if not line or not line.endswith(b"\n"):
                    break                          # a partial last line: the next read takes it
                off += len(line)
                info["bytes"] += len(line)
                if lo_iso and line.startswith(b'{"ts": "') and line[8:27].decode("ascii", "replace") < lo_iso:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    info["bad"] += 1
                    continue
                t = ts_of(o.get("ts")) if isinstance(o, dict) else None
                if t is None or (t0 is not None and t < t0):
                    continue
                rows.append((t, o))
        return rows, off

    def read(self, st: Optional[dict], now: float) -> Tuple[List[Tuple[float, dict]], dict, dict]:
        """(new rows as (ts, row), the new tail state, info)."""
        today = _utc_day(now)
        info: Dict[str, Any] = {"cold": False, "bytes": 0, "bad": 0, "missing": []}
        d0: Optional[date] = None
        off0 = 0
        if st and st.get("day") and now - float(st.get("at") or 0.0) <= COLD_GAP_S:
            try:
                d0 = date.fromisoformat(str(st["day"]))
                off0 = int(st.get("offset") or 0)
            except (TypeError, ValueError):
                d0 = None
            if d0 is not None and (d0 > today or d0 < today - timedelta(days=1)):
                d0 = None
            if d0 is not None:
                p0 = self.path(d0)
                if os.path.exists(p0) and os.path.getsize(p0) < off0:
                    d0 = None                       # replaced or truncated: start over
        rows: List[Tuple[float, dict]] = []
        end = 0
        if d0 is None:
            info["cold"] = True
            t0 = now - self.cold_window_s
            d = _utc_day(t0)
            first = True
            while d <= today:
                p = self.path(d)
                end = 0
                if os.path.exists(p):
                    off = self._seek(p, _iso_prefix(t0)) if (first and self.iso_ts) else 0
                    got, end = self._read_from(p, off, t0, info)
                    rows += got
                else:
                    info["missing"].append(os.path.basename(p))
                first = False
                d += timedelta(days=1)
        else:
            d = d0
            while d <= today:
                p = self.path(d)
                end = 0
                if os.path.exists(p):
                    got, end = self._read_from(p, off0 if d == d0 else 0, None, info)
                    rows += got
                elif d == d0 or d == today:
                    info["missing"].append(os.path.basename(p))
                d += timedelta(days=1)
        return rows, {"day": today.isoformat(), "offset": end, "at": now}, info


# ---------------------------------------------------------------------------------------
# THE BOT'S FILES, READ AS DATA
# ---------------------------------------------------------------------------------------
def json_members(path: str, names, tries: int = 3, gap: float = 0.5, sleep=time.sleep) -> Dict[str, Any]:
    """Top-level members of a JSON object file, decoded one by one from their first
    occurrence (imm_state.json is ~8 MB; two members of it are all limit 7 needs). Retries a
    read that lands inside the writer's os.replace (Windows PermissionError)."""
    err: Optional[BaseException] = None
    text = None
    for i in range(tries):
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            break
        except PermissionError as e:
            err = e
            if i < tries - 1:
                sleep(gap)
    if text is None:
        raise err if err else OSError(path)
    dec = json.JSONDecoder()
    out: Dict[str, Any] = {}
    for n in names:
        tag = json.dumps(n) + ":"
        i = text.find(tag)
        if i < 0:
            continue
        j = i + len(tag)
        while j < len(text) and text[j] in " \t\r\n":
            j += 1
        out[n], _ = dec.raw_decode(text, j)
    return out


def _typed(d: Dict[str, Any], types: Dict[str, Any]) -> Dict[str, Any]:
    """Only the members of the expected type: a member found by name could in principle be
    a nested key's (json_members takes the first occurrence); a wrong type is dropped."""
    return {k: v for k, v in d.items() if k in types and isinstance(v, types[k]) and not isinstance(v, bool)}


def read_heartbeat(imm_dir: str, now: float, tries: int = 3, gap: float = 0.5, sleep=time.sleep) -> dict:
    """The IMM's heartbeat: status_incentive_mm.json's updated_at (the bot rewrites it every
    ~11 s with os.replace, so a failed read is retried, as imm_health_alert does)."""
    p = os.path.join(imm_dir, HEARTBEAT_FILE)
    err: Optional[BaseException] = None
    for i in range(tries):
        try:
            with open(p, encoding="utf-8") as fh:
                st = json.load(fh)
            hb = datetime.strptime(st.get("updated_at", ""), "%Y-%m-%dT%H:%M:%SZ") \
                .replace(tzinfo=timezone.utc).timestamp()
            return {"age_s": round(now - hb, 1), "updated_at": st.get("updated_at"),
                    "bot_mode": st.get("mode"), "halted_until": st.get("halted_until")}
        except Exception as e:  # noqa: BLE001 -- any failure is a failed read
            err = e
            if i < tries - 1:
                sleep(gap)
    return {"error": f"{type(err).__name__}: {err}"[:160]}


def read_bot_corr(imm_dir: str, now: float) -> dict:
    """The bot's own group stress (corr_groups.json): {group: loss $} in the worse
    direction, with the file's age and the caps it runs with."""
    p = os.path.join(imm_dir, BOT_CORR_FILE)
    try:
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError) as e:
        return {"error": f"{type(e).__name__}: {e}"[:160]}
    gen = ts_of(d.get("generated_at"))
    age = None if gen is None else round(now - gen, 1)
    groups: Dict[str, dict] = {}
    for k, g in (d.get("groups") or {}).items():
        try:
            up, down = float(g.get("pnl_up") or 0.0), float(g.get("pnl_down") or 0.0)
        except (TypeError, ValueError, AttributeError):
            continue
        groups[k] = {"loss": round(max(0.0, -min(up, down, 0.0)), 2), "dir": 1 if up < down else -1,
                     "cap": g.get("cap")}
    return {"age_s": age, "fresh": age is not None and age <= BOT_CORR_FRESH_S, "groups": groups,
            "kinds": d.get("kinds") or {}, "group_caps": d.get("group_caps") or {},
            "mode": d.get("mode")}


# ---------------------------------------------------------------------------------------
# KALSHI: the daemon's own key, through kalshi_reads only
# ---------------------------------------------------------------------------------------
Getter = Callable[[str, Dict[str, Any]], Any]


def user_env(name: str) -> Optional[str]:
    """HKCU\\Environment\\<name> as a new process would see it (imm_account.user_env,
    copied); None off Windows, when unset, or on any registry error."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, kind = winreg.QueryValueEx(key, name)
        if not isinstance(value, str):
            return None
        if kind == winreg.REG_EXPAND_SZ:
            value = winreg.ExpandEnvironmentStrings(value)
        return value
    except OSError:
        return None


def key_config(environ=None, read_user: Optional[Callable[[str], Optional[str]]] = None,
               bot_key_ids: Tuple[str, ...] = (), account: str = ACCOUNT) -> Dict[str, Any]:
    """The daemon's own key on `account`: {"status": none | half | no_file | not_dedicated | ok,
    ...}. Only "ok" reads Kalshi. The key id is returned for make_getter, never logged."""
    id_env, path_env = KEY_ENVS[account]
    env = os.environ if environ is None else environ
    read_user = user_env if read_user is None else read_user
    found: Dict[str, str] = {}
    for name in (id_env, path_env):
        v = (env.get(name) or "").strip() or (read_user(name) or "").strip()
        if v:
            found[name] = v
    if not found:
        return {"status": "none", "detail": f"{id_env} and {path_env} are unset"}
    if len(found) == 1:
        miss = path_env if id_env in found else id_env
        return {"status": "half", "detail": f"{miss} is unset: set both or neither"}
    kid, path = found[id_env], found[path_env]
    bots = set(b for b in bot_key_ids if b)
    for name in BOT_KEY_ID_ENVS:
        v = (env.get(name) or "").strip() or (read_user(name) or "").strip()
        if v:
            bots.add(v)
    if kid in bots:
        return {"status": "not_dedicated", "detail": "the key id is a bot's: the daemon needs its own"}
    if not os.path.isfile(path):
        return {"status": "no_file", "detail": f"{path_env} names no file"}
    return {"status": "ok", "detail": "the daemon's own key", "key_id": kid, "path": path}


def make_getter(cfg: Dict[str, Any]) -> Optional[Getter]:
    """kalshi_reads' signed GET on the daemon's key, or None without one. kalshi_reads
    resolves its key once, at import, from IMM_KALSHI_API_KEY_ID / _PRIVATE_KEY_PATH (in
    THIS process's env only); the import is checked to have taken the daemon's, and refused
    otherwise, so the daemon never signs as a bot."""
    if cfg.get("status") != "ok":
        return None
    if "kalshi_reads" in sys.modules:
        raise RuntimeError("kalshi_reads was imported before the daemon set its key")
    os.environ.pop("IMM_INSTANCE", None)
    os.environ["IMM_KALSHI_API_KEY_ID"] = cfg["key_id"]
    os.environ["IMM_KALSHI_PRIVATE_KEY_PATH"] = cfg["path"]
    import kalshi_reads
    acct = kalshi_reads.IMM_ACCOUNT
    if kalshi_reads.KEY_ID != cfg["key_id"] or \
            os.path.normcase(acct.key_path or "") != os.path.normcase(cfg["path"]):
        raise RuntimeError("kalshi_reads did not take the daemon's key; refusing to read")

    def get(path: str, params: Dict[str, Any]) -> Any:
        return kalshi_reads.kalshi_get(path, dict(params or {}), prefer="signed")
    return get


def make_getter_b(cfg: Dict[str, Any]) -> Optional[Getter]:
    """ACCOUNT B's getter: a second copy of kalshi_reads (it takes one account, at import) on
    the daemon's key for B, or None without one. The process env is put back as it was, and
    the copy is refused unless it took B's key."""
    if cfg.get("status") != "ok":
        return None
    here = os.path.dirname(os.path.abspath(__file__))
    want = {"IMM_KALSHI_API_KEY_ID": cfg["key_id"], "IMM_KALSHI_PRIVATE_KEY_PATH": cfg["path"]}
    was = {n: os.environ.get(n) for n in (*want, "IMM_INSTANCE")}
    try:
        os.environ.pop("IMM_INSTANCE", None)
        os.environ.update(want)
        spec = importlib.util.spec_from_file_location("kalshi_reads_risk_b", os.path.join(here, "kalshi_reads.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        for n, v in was.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v
    if mod.KEY_ID != cfg["key_id"] or \
            os.path.normcase(mod.IMM_ACCOUNT.key_path or "") != os.path.normcase(cfg["path"]):
        raise RuntimeError("the second reader did not take the daemon's key on B; refusing to read")

    def get(path: str, params: Dict[str, Any]) -> Any:
        return mod.kalshi_get(path, dict(params or {}), prefer="signed")
    return get


def _num(d: Optional[Dict[str, Any]], t: str) -> float:
    """d[t] as a number, 0 when it is missing or is not one."""
    v = _fnum((d or {}).get(t))
    return 0.0 if v is None else v


def _fnum(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def account_value(bal: dict) -> Tuple[Optional[float], Optional[float]]:
    """(cash $, Kalshi position value $) from one /portfolio/balance read
    (incentive_mm.account_value_dollars' fields); the value is None when missing."""
    cash = _fnum(bal.get("balance_dollars"))
    if cash is None and _fnum(bal.get("balance")) is not None:
        cash = _fnum(bal.get("balance")) / 100.0
    if bal.get("portfolio_value_dollars") is not None:
        pv = _fnum(bal.get("portfolio_value_dollars"))
    elif bal.get("portfolio_value") is not None:
        pv = _fnum(bal.get("portfolio_value"))
        pv = None if pv is None else pv / 100.0
    else:
        pv = None
    return cash, pv


def parse_k_order(o: dict) -> Optional[dict]:
    """A Kalshi resting order as {ticker, event, side, yes_c, n, coid} (imm_limits_audit.
    parse_order's fields). The side comes from book_side only: the raw V2 labels read an
    ask as ("no", "sell"), so side / action cannot be trusted (memory, 12/04 and 12/08)."""
    side = o.get("book_side")
    if side not in ("bid", "ask"):
        return None
    yes_c: Optional[float] = None
    for key in ("price_dollars", "yes_price_dollars"):
        if o.get(key) is not None:
            v = _fnum(o.get(key))
            yes_c = None if v is None else v * 100.0
            break
    if yes_c is None and o.get("yes_price") is not None:
        yes_c = _fnum(o.get("yes_price"))
    if yes_c is None and o.get("no_price_dollars") is not None:
        v = _fnum(o.get("no_price_dollars"))
        yes_c = None if v is None else 100.0 - v * 100.0
    if yes_c is None and o.get("no_price") is not None:
        v = _fnum(o.get("no_price"))
        yes_c = None if v is None else 100.0 - v
    if yes_c is None:
        return None
    n = 0.0
    for key in ("remaining_count", "remaining_count_fp", "count"):
        v = _fnum(o.get(key))
        if v is not None:
            n = v
            break
    t = str(o.get("ticker") or "")
    if not t:
        return None
    return {"ticker": t, "event": str(o.get("event_ticker") or ""), "side": side,
            "yes_c": yes_c, "n": n, "coid": str(o.get("client_order_id") or ""),
            "id": str(o.get("order_id") or "")}


def parse_k_fill(f: dict) -> Optional[Tuple[float, float, str, bool]]:
    """(ts, cost $, id, is_taker) of a Kalshi fill: book_side bid pays count x YES, ask
    count x (1 - YES) (memory: trust book_side, never side / action)."""
    side = f.get("book_side")
    if side not in ("bid", "ask"):
        return None
    yes = _fnum(f.get("yes_price_dollars"))
    if yes is None and _fnum(f.get("yes_price")) is not None:
        yes = _fnum(f.get("yes_price")) / 100.0
    n = None
    for key in ("count", "count_fp"):
        n = _fnum(f.get(key))
        if n is not None:
            break
    t = ts_of(f.get("created_time")) or ts_of(f.get("ts"))
    if yes is None or n is None or t is None:
        return None
    cost = n * (yes if side == "bid" else 1.0 - yes)
    return t, cost, str(f.get("fill_id") or f.get("trade_id") or ""), bool(f.get("is_taker"))


# send_portfolio_digest's transfer statuses that are not money in or out
TRANSFER_LEFT_OUT = frozenset(("returned", "reversed", "refunded", "charged_back", "chargeback",
                               "voided", "void", "failed", "cancelled", "canceled", "rejected",
                               "declined", "expired", "pending"))


def _pages(get: Getter, path: str, params: Dict[str, Any], items_key: str, pages: int
           ) -> Tuple[List[dict], bool]:
    out: List[dict] = []
    cursor = None
    for i in range(pages):
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        js = get(path, p) or {}
        items = js.get(items_key)
        if items is None:
            items = next((v for v in js.values() if isinstance(v, list)), [])
        out += items
        cursor = js.get("cursor") or js.get("next_cursor")
        if not cursor or not items:
            return out, False
    return out, True


def read_kalshi(get: Getter, now: float, clock=time.monotonic) -> Dict[str, Any]:
    """Every Kalshi read of one loop; each part {"ok": ...} or {"error": ...}, timed."""
    out: Dict[str, Any] = {"errors": [], "latency_ms": {}}

    def part(name: str, fn):
        t = clock()
        try:
            out[name] = {"ok": fn()}
        except Exception as e:  # noqa: BLE001 -- a failed read is data, never a crash
            out[name] = {"error": f"{type(e).__name__}: {e}"[:200]}
            out["errors"].append(name)
        out["latency_ms"][name] = round((clock() - t) * 1000.0, 1)

    part("balance", lambda: get("/portfolio/balance", {}) or {})

    def transfers():
        rows: List[Tuple[float, float]] = []
        for path, sign in (("/portfolio/deposits", 1.0), ("/portfolio/withdrawals", -1.0)):
            items, _tr = _pages(get, path, {"limit": 200}, "", 20)
            for it in items:
                if str(it.get("status") or "").lower() in TRANSFER_LEFT_OUT:
                    continue
                amt = _fnum(it.get("amount_cents"))
                ts = _fnum(it.get("finalized_ts")) or _fnum(it.get("created_ts"))
                if amt is not None and ts is not None:
                    rows.append((ts, sign * amt / 100.0))
        return rows
    part("transfers", transfers)

    def orders():
        items, tr = _pages(get, "/portfolio/orders", {"status": "resting", "limit": 1000}, "orders", 40)
        parsed, bad = [], 0
        for o in items:
            if o.get("status") not in (None, "resting"):
                continue
            po = parse_k_order(o)
            if po is None:
                bad += 1
            elif po["n"] > 1e-9:
                parsed.append(po)
        return {"orders": parsed, "unparsed": bad, "truncated": tr}
    part("orders", orders)

    def fills():
        items, tr = _pages(get, "/portfolio/fills", {"min_ts": int(now - FILLS_KEEP_S), "limit": 1000},
                           "fills", 10)
        parsed, bad = [], 0
        for f in items:
            pf = parse_k_fill(f)
            if pf is None:
                bad += 1
            else:
                parsed.append(pf)
        return {"fills": parsed, "unparsed": bad, "truncated": tr}
    part("fills", fills)

    def positions():
        items, tr = _pages(get, "/portfolio/positions", {"limit": 1000, "settlement_status": "unsettled"},
                           "market_positions", 10)
        pos: Dict[str, float] = {}
        for r in items:
            v = _fnum(r.get("position"))
            if v is None:
                v = _fnum(r.get("position_fp"))
            if r.get("ticker") and v is not None and abs(v) > 1e-9:
                pos[str(r["ticker"])] = v
        return {"pos": pos, "truncated": tr}
    part("positions", positions)
    part("exchange", lambda: get("/exchange/status", {}) or {})
    return out


# ---------------------------------------------------------------------------------------
# THE MEASURES
# ---------------------------------------------------------------------------------------
def level_of(value: Optional[float], warn: Optional[float], trip: Optional[float]) -> str:
    if value is None:
        return "blind"
    if trip is not None and value >= trip:
        return "trip"
    if warn is not None and value >= warn:
        return "warn"
    return "ok"


_WEEKDAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _iso_epoch(s) -> float:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()


def published_closure(schedule, ts: float) -> Optional[Tuple[float, float]]:
    """incentive_mm.published_closure, copied (zoneinfo for pytz; test_risk_daemon compares the
    two): the closure of Kalshi's published schedule (GET /exchange/schedule) covering `ts`:
    (start, end) epoch seconds of a maintenance window, or of a gap in that day's standard hours
    (ET clock; a close at or before its open, "00:00", is midnight). None when the schedule has
    the exchange open at `ts`. Raises ValueError when the schedule cannot be read."""
    try:
        sch = (schedule or {}).get("schedule") or schedule or {}
        for w in sch.get("maintenance_windows") or []:
            a, b = _iso_epoch(w["start_datetime"]), _iso_epoch(w["end_datetime"])
            if a <= ts < b:
                return a, b
        hours = [h for h in sch.get("standard_hours") or []
                 if _iso_epoch(h["start_time"]) <= ts < _iso_epoch(h["end_time"])]
        if not hours:
            raise ValueError("no standard hours cover this time")

        def sessions(d) -> List[Tuple[float, float]]:
            out = []
            base = datetime(d.year, d.month, d.day)
            for sess in hours[0].get(_WEEKDAY_NAMES[d.weekday()]) or []:
                oh, om = str(sess["open_time"]).split(":")[:2]
                ch, cm = str(sess["close_time"]).split(":")[:2]
                o, c = int(oh) * 60 + int(om), int(ch) * 60 + int(cm)
                if c <= o:
                    c += 24 * 60
                out.append(((base + timedelta(minutes=o)).replace(tzinfo=ET).timestamp(),
                            (base + timedelta(minutes=c)).replace(tzinfo=ET).timestamp()))
            return out

        day = datetime.fromtimestamp(ts, ET).date()
        today = sessions(day)
        if any(a <= ts < b for a, b in today):
            return None
        start = max([b for _a, b in today if b <= ts],
                    default=datetime(day.year, day.month, day.day, tzinfo=ET).timestamp())
        for k in range(8):
            nxt = sorted(a for a, _b in (today if k == 0 else sessions(day + timedelta(days=k))) if a > ts)
            if nxt:
                return start, nxt[0]
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as e:
        raise ValueError(f"schedule unreadable: {e}") from None
    raise ValueError("schedule unreadable: no open session within a week")


def roll_of(now: float) -> Tuple[str, float]:
    """(the 5am-CT trading day's id, its start as epoch): the bot's daily roll."""
    ct = datetime.fromtimestamp(now, CT)
    day = (ct - timedelta(hours=5)).date()
    start = datetime(day.year, day.month, day.day, 5, 0, tzinfo=CT).timestamp()
    return day.isoformat(), start


def burst(fills: List[list], now: float, window: float, lookback: float) -> Tuple[float, Optional[float]]:
    """The largest maker fill cost in any `window` seconds ending at a fill in the last
    `lookback` seconds: ($, the window's end)."""
    fs = sorted((float(f[0]), float(f[1])) for f in fills)
    best, at = 0.0, None
    j, run = 0, 0.0
    for i, (t, c) in enumerate(fs):
        run += c
        while fs[j][0] <= t - window:
            run -= fs[j][1]
            j += 1
        if t >= now - lookback and run > best + 1e-9:
            best, at = run, t
    return round(best, 2), at


def name_bids_past_flat(orders: Iterable[Tuple[str, str, Any, Any]],
                        pos: Dict[str, float]) -> Dict[str, float]:
    """LIMIT 5, NET OF SHORTS (above): {name: $ of its resting YES bids past flat}. `orders`:
    (ticker, side, YES cents, count); `pos`: ticker -> YES contracts (negative = short). A
    market's bids are left out up to its short, best price first (incentive_mm
    name_bid_cap_quotes' free_of, 26e3e32); the rest cost as order_cost."""
    by_t: Dict[str, List[Tuple[float, float]]] = defaultdict(list)
    for t, side, px, n in orders:
        try:
            p, c = float(px), float(n)
        except (TypeError, ValueError):
            continue
        if side == "bid" and c > 0 and cand_key_of(t):
            by_t[t].append((p, c))
    out: Dict[str, float] = defaultdict(float)
    for t, bids in by_t.items():
        try:
            free = max(0.0, -float(pos.get(t) or 0.0))
        except (TypeError, ValueError):
            free = 0.0
        name = cand_key_of(t)[1]
        for p, c in sorted(bids, key=lambda b: -b[0]):
            f = min(c, free)
            free -= f
            if c - f > 1e-9:
                out[name] += order_cost("bid", p, c - f)
    return {k: v for k, v in out.items() if v > 1e-6}


def _top(d: Dict[str, float], n: int = 3) -> List[list]:
    return [[k, round(v, 2)] for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:n]]


# ---------------------------------------------------------------------------------------
# THE DAEMON
# ---------------------------------------------------------------------------------------
class Daemon:
    """One account's shadow guard: its state, its sinks, its reads."""

    def __init__(self, imm_dir: str = IMM_DIR, risk_dir: str = RISK_DIR,
                 getter: Optional[Getter] = None, key_status: str = "none",
                 clock: Callable[[], float] = time.time, sleep=time.sleep,
                 sender: Optional[Callable[[str, str, Optional[str]], Tuple[int, str]]] = None,
                 other: Optional["Daemon"] = None, account: str = ACCOUNT):
        self.imm_dir, self.risk_dir = imm_dir, risk_dir
        self.account, self.other = account, other            # ACCOUNT B: read beside A's
        self.get, self.key_status = getter, key_status
        self.clock, self.sleep = clock, sleep
        self.sender = sender or (lambda subj, body, html: send_email(subj, body, html, self.risk_dir))
        self.keys = make_keys()
        if other is not None:
            other.share_keys(self.keys)
        self.state = self._load_state()
        self.book = Book.from_state(self.state.get("book") or {}, self.keys)
        self.orders_tail = SinkTail(imm_dir, "orders", COLD_WINDOW_S, iso_ts=True)
        self.fills_tail = SinkTail(imm_dir, "fills", COLD_WINDOW_S, iso_ts=False)

    def share_keys(self, keys) -> None:
        """ACCOUNT B's book on A's key map, so the two books add up key by key."""
        self.keys = keys
        self.book = Book.from_state(self.book.to_state(), keys)

    # -- state --
    def _state_path(self) -> str:
        return os.path.join(self.risk_dir, STATE_FILE if self.account == ACCOUNT else STATE_FILE_B)

    def _load_state(self) -> dict:
        try:
            with open(self._state_path(), encoding="utf-8") as fh:
                st = json.load(fh)
            if isinstance(st, dict) and st.get("version") == 1:
                return st
        except (OSError, ValueError):
            pass
        return {"version": 1}

    def save_state(self) -> None:
        self.state["book"] = self.book.to_state()
        os.makedirs(self.risk_dir, exist_ok=True)
        p = self._state_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, separators=(",", ":"))
        os.replace(tmp, p)
        if self.other is not None:
            self.other.save_state()

    def write_line(self, line: dict) -> str:
        os.makedirs(self.risk_dir, exist_ok=True)
        day = datetime.fromtimestamp(line["t"], ET).date().isoformat()
        p = os.path.join(self.risk_dir, f"shadow_{day}.jsonl")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, separators=(",", ":")) + "\n")
        return p

    # -- the read --
    def gather(self, now: float) -> Dict[str, Any]:
        """Steps 1-3 of a read, one account's: its sinks, its bot's files, its Kalshi reads."""
        st = self.state
        # 1. the sinks
        sink_err = None
        kinds: Dict[str, int] = defaultdict(int)
        marks = st.setdefault("marks", {})
        o_info: Dict[str, Any] = {}
        f_info: Dict[str, Any] = {}
        new_fills: List[Tuple[float, dict]] = []
        try:
            o_rows, o_st, o_info = self.orders_tail.read(st.get("orders_tail"), now)
            new_fills, f_st, f_info = self.fills_tail.read(st.get("fills_tail"), now)
            if o_info["cold"]:
                self.book = Book(self.keys)     # the window re-read rebuilds it whole
            if f_info["cold"]:
                st["sink_fills"] = []
            apply_rows(self.book, o_rows, new_fills, marks, kinds)
            st["orders_tail"], st["fills_tail"] = o_st, f_st
            if o_rows:
                st["last_order_ts"] = max(t for t, _o in o_rows)
        except OSError as e:
            sink_err = f"{type(e).__name__}: {e}"[:200]
        self.book.expire(now)
        seen = {f[2] for f in st.get("sink_fills") or []}
        sink_fills = [f for f in st.get("sink_fills") or [] if f[0] >= now - FILLS_KEEP_S]
        for t, f in new_fills:
            if f.get("is_taker") or t < now - FILLS_KEEP_S:
                continue
            fid = str(f.get("fill_id") or "")
            if fid and fid in seen:
                continue
            yes = _fnum(f.get("yes_price_cents"))
            n = _fnum(f.get("count"))
            side = f.get("our_book_side")
            if yes is None or n is None or side not in ("bid", "ask"):
                continue
            sink_fills.append([t, round(n * (yes if side == "bid" else 100.0 - yes) / 100.0, 4), fid])
            seen.add(fid)
        st["sink_fills"] = sink_fills
        for tk in [k for k, v in marks.items() if v[1] < now - MARK_KEEP_S]:
            del marks[tk]
        # 2. the bot's files
        hb = read_heartbeat(self.imm_dir, now, sleep=self.sleep)
        bot_corr = read_bot_corr(self.imm_dir, now)
        try:
            imm_st = json_members(os.path.join(self.imm_dir, "imm_state.json"),
                                  ("own_pos", "own_avg", "account_value_day_start", "halt_day_key"),
                                  sleep=self.sleep)
            imm_st = _typed(imm_st, {"own_pos": dict, "own_avg": dict, "account_value_day_start": (int, float),
                                     "halt_day_key": str})
        except (OSError, ValueError) as e:
            imm_st = {"error": f"{type(e).__name__}: {e}"[:160]}
        # 3. Kalshi
        k = read_kalshi(self.get, now) if self.get else None
        if self.get and self.account == ACCOUNT:
            self._read_schedule(now)
        fails = [t for t in st.get("kalshi_fail_ts") or [] if t >= now - 600]
        if k:
            fails += [now] * len(k["errors"])
        st["kalshi_fail_ts"] = fails
        return {"sink_err": sink_err, "o_info": o_info, "f_info": f_info, "kinds": kinds, "marks": marks,
                "hb": hb, "bot_corr": bot_corr, "imm_st": imm_st, "k": k}

    def _gather_other(self, now: float) -> Optional[Dict[str, Any]]:
        """ACCOUNT B's gather, or {"error": why}; None with no B. It never costs A's read."""
        if self.other is None:
            return None
        try:
            return self.other.gather(now)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {e}"[:200]}

    def read(self) -> dict:
        t_start = time.monotonic()
        now = self.clock()
        if load_wx_series(self.imm_dir):
            self.keys.cache.clear()  # type: ignore[attr-defined]
            self.book = Book.from_state(self.book.to_state(), self.keys)
            if self.other is not None:
                self.other.share_keys(self.keys)
        st = self.state
        g = self.gather(now)
        sink_err, o_info, f_info, kinds = g["sink_err"], g["o_info"], g["f_info"], g["kinds"]
        marks, hb, bot_corr, imm_st, k = g["marks"], g["hb"], g["bot_corr"], g["imm_st"], g["k"]
        o = self._gather_other(now)
        # 4. the limits
        lim: Dict[str, dict] = {}
        lim["1_account_drop"] = self._m1(k, now, imm_st)
        lim["2_resting_ratio"] = self._m2(k)
        lim["3_fill_burst_5m"] = self._m3(k, now, sink_err)
        lim["4_dead_bot"] = self._m4(k, hb, sink_err)
        lim["5_name_bids"] = self._keyed("5_name_bids", "name", k, sink_err,
                                         net_of=self._positions_for_net(k, imm_st))
        lim["6_event_resting"] = self._keyed("6_event_resting", "event", k, sink_err)
        lim["7_group_stress"] = self._m7(k, imm_st, bot_corr, marks)
        lim["8_venue"] = self._m8(k, now)
        b_line = None
        if o is not None:
            try:
                b_line = self._both(lim, g, o, now)
            except Exception as e:  # noqa: BLE001 -- A's limits stand as read
                b_line = {"error": f"{type(e).__name__}: {e}"[:200], "blind": True}
        would = self._confirm(lim, now, b_blind=bool(b_line and b_line.get("blind")))
        rss = _rss_mb()
        bt = self.book.totals()
        line = {
            "t": round(now, 3), "ts": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "et": datetime.fromtimestamp(now, ET).strftime("%Y-%m-%d %H:%M:%S"),
            "mode": MODE, "authority": AUTHORITY,
            "account": ACCOUNT, "key": self.key_status,
            "disable_file": os.path.exists(os.path.join(self.risk_dir, "DISABLE")),
            "limits": lim, "would": would,
            "book": {**bt, "unknown_amends": self.book.unknown_amends,
                     "sink_lag_s": (round(now - st["last_order_ts"], 1) if st.get("last_order_ts") else None),
                     "orders_cold": bool(o_info.get("cold")), "orders_bytes": o_info.get("bytes"),
                     "fills_cold": bool(f_info.get("cold")), "events": dict(kinds),
                     "missing": (o_info.get("missing") or []) + (f_info.get("missing") or []),
                     "bad_lines": (o_info.get("bad") or 0) + (f_info.get("bad") or 0),
                     "error": sink_err},
            "heartbeat": hb,
            "kalshi": None if k is None else {"errors": k["errors"], "latency_ms": k["latency_ms"]},
            "read_s": round(time.monotonic() - t_start, 3), "rss_mb": rss,
        }
        if b_line is not None:
            line["b"] = b_line
        return line

    # -- ACCOUNT B: each limit on A, on B and on the two added up; the worst is its value --
    def _both(self, lim: Dict[str, dict], g: dict, o: dict, now: float) -> dict:
        """Raise `lim` (A's, as read) to the worst of A, B and both, in place, and return the
        line's "b". Nothing here lowers a value, clears a state or drops a key of A's."""
        b = self.other
        if "error" in o:
            return {"key": b.key_status, "error": o["error"], "blind": True}
        ok, oimm, oerr = o["k"], o["imm_st"], o["sink_err"]
        k_orders = (ok or {}).get("orders") or {}
        ob = Book(self.keys)                     # B's orders: Kalshi's whole list, else its sink
        if "ok" in k_orders and not k_orders["ok"]["truncated"]:
            for i, x in enumerate(k_orders["ok"]["orders"]):
                ob.place(x["id"] or f"k{i}", x["ticker"], x["event"], x["side"], x["yes_c"], x["n"], math.inf)
            osrc = "kalshi_account"
        else:
            osrc = "imm_sink"
            for oid, x in b.book.orders.items():
                ob.place(oid, *x[:5], math.inf)
        opos = oimm.get("own_pos") if isinstance(oimm.get("own_pos"), dict) else {}
        out: Dict[str, Any] = {"key": b.key_status, "book": {**ob.totals(), "src": osrc, "error": oerr},
                               "heartbeat": o["hb"], "positions": len(opos),
                               "kalshi": None if ok is None else {"errors": ok["errors"]}}
        blind: List[str] = []
        L = LIMITS
        # 1: the larger of A's drop, B's and the two together
        m, x = lim["1_account_drop"], b._m1(ok, now, oimm)
        m["b"] = {kk: x.get(kk) for kk in ("state", "value", "account_usd", "why") if x.get(kk) is not None}
        if x["state"] == "blind":
            blind.append("1")
        elif x["value"] is not None and m.get("value") is not None:
            reads = {"a": m["value"], "b": x["value"], "both": round(m["value"] + x["value"], 2)}
            m["reads"] = reads
            m["of"] = max(reads, key=lambda r: reads[r])
            m["value"] = reads[m["of"]]
            m["state"] = level_of(m["value"], m["warn"], m["trip"])
        # 2: the worse of the two accounts' own ratios (B's cash never dilutes A's)
        m, x = lim["2_resting_ratio"], b._m2(ok)
        m["b"] = {kk: x.get(kk) for kk in ("state", "value", "resting_usd", "account_usd", "why")
                  if x.get(kk) is not None}
        if x["state"] == "blind":
            blind.append("2")
        elif x["value"] is not None and m.get("value") is not None:
            m["of"] = "b" if x["value"] > m["value"] else "a"
            if m["of"] == "b":
                m.update({kk: x[kk] for kk in ("value", "state", "resting_usd", "account_usd", "orders")})
        # 3: both accounts' fills in one window
        m, x = lim["3_fill_burst_5m"], b._m3(ok, now, oerr)
        m["b"] = {"state": x["state"], "value": x["value"]}
        if x["state"] == "blind":
            blind.append("3")
        elif m.get("value") is not None:
            vals = [m["value"], x["value"]]
            for name in ("sink_fills", "kalshi_fills"):
                mine = self.state.get(name) or []
                theirs = b.state.get(name) or b.state.get("sink_fills") or []
                vals.append(burst(mine + theirs, now, L["3_fill_burst_5m"]["window_s"], BURST_LOOKBACK_S)[0])
            m["of"] = "both" if max(vals) > m["value"] else "a"
            m["value"] = max(vals)
            m["state"] = level_of(m["value"], m["warn"], m["trip"])
        # 4: each bot's own heartbeat; A's key stays "*"
        m, x = lim["4_dead_bot"], b._m4(ok, o["hb"], oerr)
        m["b"] = {kk: x.get(kk) for kk in ("state", "value", "orders_resting", "why") if x.get(kk) is not None}
        if x["state"] == "blind" and ob.orders:
            blind.append("4")
        if x["state"] == "trip":
            m["_trip_keys"] = (["*"] if m["state"] == "trip" else []) + ["b"]
            m["_warn_keys"] = []
            m["state"] = "trip"
        # 5 and 6: the two books added up, per name and per event
        if oerr is not None and osrc == "imm_sink":
            blind.append("5, 6")
        else:
            pos_a, _src = self._positions_for_net(g["k"], g["imm_st"])
            pos_b, _src = self._positions_for_net(ok, oimm)
            pos = None
            if pos_a is not None or pos_b is not None:
                pos = {t: _num(pos_a, t) + _num(pos_b, t) for t in {**(pos_a or {}), **(pos_b or {})}}
            for name, measure, net in (("5_name_bids", "name", True), ("6_event_resting", "event", False)):
                self._raise_keyed(name, lim[name], measure, ob, g, pos if net else None, pos_b if net else None)
        # 7: the two bots' books added up, where B holds anything in the group
        if not isinstance(oimm.get("own_pos"), dict):
            blind.append("7")
        elif opos:
            self._raise_groups(lim["7_group_stress"], g, o, opos)
        if blind:
            out.update({"blind": True, "why": "limit(s) " + ", ".join(blind) + " could not be read on account B"})
        return out

    def _a_books(self, g: dict) -> List["Book"]:
        """A's resting book as limits 5 and 6 read it: the sink's, and Kalshi's whole list."""
        out = [self.book] if g["sink_err"] is None else []
        od = (g["k"] or {}).get("orders") or {}
        if "ok" in od and not od["ok"]["truncated"]:
            kb = Book(self.keys)
            for i, x in enumerate(od["ok"]["orders"]):
                kb.place(x["id"] or f"k{i}", x["ticker"], x["event"], x["side"], x["yes_c"], x["n"], math.inf)
            out.append(kb)
        return out

    def _raise_keyed(self, name: str, m: dict, measure: str, ob: "Book", g: dict,
                     pos: Optional[Dict[str, float]], pos_b: Optional[Dict[str, float]]) -> None:
        """Limit 5 or 6 with B's orders added: each key at the most it reads on A alone, on B
        alone or on the two together (a short on one account never nets away the other's bids)."""
        def sums(books: List["Book"], p) -> Dict[str, float]:
            if measure == "name" and p is not None:
                return name_bids_past_flat([(x[0], x[2], x[3], x[4]) for bk in books
                                            for x in bk.orders.values()], p)
            tot: Dict[str, float] = defaultdict(float)
            for bk in books:
                for kk, v in bk.sums[measure].items():
                    tot[kk] += v
            return dict(tot)
        b_only = sums([ob], pos_b)
        m["b"] = {"top": _top(b_only, 3)}
        if m.get("state") == "blind" or not ob.orders:
            return
        vals = dict(b_only)
        for bk in self._a_books(g):
            for kk, v in sums([bk, ob], pos).items():
                vals[kk] = max(vals.get(kk, 0.0), v)
        L = LIMITS[name]
        over = {r[0]: (r[1], r[2]) for r in m.get("over") or []}
        trips, warns = set(m.get("_trip_keys") or []), set(m.get("_warn_keys") or [])
        raised = []
        for kk in b_only:                        # only a key B adds to can have risen
            v = round(vals[kk], 2)
            if v <= over.get(kk, (0.0, ""))[0]:
                continue
            lv = level_of(v, *lines_for(L, kk))
            if lv == "trip":
                trips.add(kk)
                warns.discard(kk)
            elif lv == "warn" and kk not in trips:
                warns.add(kk)
            if lv != "ok":
                over[kk] = (v, lv)
            if v > float(m.get("value") or 0.0):
                m["value"], m["key"] = v, kk
            raised.append([kk, v, round(b_only[kk], 2)])
        m["both"] = sorted(raised, key=lambda r: -r[1])[:3]      # [key, both accounts' $, B's $]
        m["over"] = [[kk, v, lv] for kk, (v, lv) in sorted(over.items(), key=lambda x: -x[1][0])[:10]]
        m["_trip_keys"], m["_warn_keys"] = sorted(trips), sorted(warns)
        m["state"] = "trip" if trips else ("warn" if warns else m["state"])

    def _raise_groups(self, m: dict, g: dict, o: dict, opos: Dict[str, float]) -> None:
        """Limit 7 with B's bot's book added (never its hand positions), at the daemon's marks."""
        pos_a, _src = self._positions_for_net(g["k"], g["imm_st"])
        avg = {**(o["imm_st"].get("own_avg") or {}), **(g["imm_st"].get("own_avg") or {})}
        marks = {**o["marks"], **g["marks"]}

        def mark(t: str) -> float:
            if t in marks:
                return float(marks[t][0])
            a = _fnum(avg.get(t))
            return 50.0 if a is None else a
        only = {t: _num(opos, t) for t in opos if _num(opos, t)}
        both = {t: _num(pos_a, t) + _num(opos, t) for t in {**(pos_a or {}), **only}}
        sb, s2 = corr_group_stress(only, mark), corr_group_stress(both, mark)
        m["b"] = {"groups": len(sb)}
        if m.get("state") == "blind":
            return
        L = LIMITS["7_group_stress"]
        was = {r["group"]: r["loss"] for r in m.get("top") or []}
        trips, warns = set(m.get("_trip_keys") or []), set(m.get("_warn_keys") or [])
        rows = []
        for grp in sb:                           # only a group B holds something in
            cap = corr_cap(grp)
            if cap <= 0:
                continue
            x = max((sb[grp], s2.get(grp) or sb[grp]), key=lambda q: -min(q["up"], q["down"], 0.0))
            v = max(0.0, -min(x["up"], x["down"], 0.0))
            d = corr_dir_label(grp, 1 if x["up"] < x["down"] else -1)
            rows.append([grp, round(v, 2), round(v / cap, 3)])
            if v <= float(was.get(grp) or 0.0):
                continue
            lv = level_of(v, L["warn_x_cap"] * cap, L["trip_x_cap"] * cap)
            if lv == "trip":
                trips.add(grp)
                warns.discard(grp)
            elif lv == "warn" and grp not in trips:
                warns.add(grp)
            if lv != "ok":
                m.setdefault("_dirs", {})[grp] = d
            if v / cap > float(m.get("x_cap") or 0.0):
                m.update({"value": round(v, 2), "key": grp, "cap": cap, "x_cap": round(v / cap, 3), "of": "both"})
        m["both"] = sorted(rows, key=lambda r: -r[2])[:3]        # [group, both accounts' loss, x its cap]
        m["_trip_keys"], m["_warn_keys"] = sorted(trips), sorted(warns)
        m["state"] = "trip" if trips else ("warn" if warns else m["state"])

    # -- limit 1 --
    def _m1(self, k, now, imm_st) -> dict:
        L = LIMITS["1_account_drop"]
        out = {"warn": L["warn"], "trip": L["trip"], "value": None}
        if k is None:
            return {**out, "state": "no_key"}
        bal = k.get("balance") or {}
        if "ok" not in bal:
            return {**out, "state": "blind", "why": "balance unread"}
        cash, pv = account_value(bal["ok"])
        if cash is None or pv is None:
            return {**out, "state": "blind", "why": "balance lacks cash or position value"}
        v = cash + pv
        roll, roll_ts = roll_of(now)
        acct = self.state.get("account") or {}
        if acct.get("roll") != roll:
            late = now - roll_ts > 900.0
            base, src, bts = v, "daemon", now
            anchor = _fnum(imm_st.get("account_value_day_start")) if isinstance(imm_st, dict) else None
            if late and anchor and imm_st.get("halt_day_key") == roll:
                base, src, bts = anchor, "imm_anchor (the bot's own, at its first check after the roll)", roll_ts
            acct = {"roll": roll, "baseline": round(base, 2), "baseline_ts": bts, "src": src, "late": late}
            self.state["account"] = acct
        tr = k.get("transfers") or {}
        if "ok" not in tr:
            return {**out, "state": "blind", "why": "deposits / withdrawals unread", "value_usd": round(v, 2)}
        net = sum(a for ts, a in tr["ok"] if float(acct["baseline_ts"]) < ts <= now)
        drop = round(float(acct["baseline"]) - (v - net), 2)
        return {**out, "value": drop, "state": level_of(drop, L["warn"], L["trip"]),
                "account_usd": round(v, 2), "cash_usd": round(cash, 2), "positions_usd": round(pv, 2),
                "baseline_usd": acct["baseline"], "baseline_src": acct["src"], "baseline_late": acct["late"],
                "transfers_since_usd": round(net, 2), "roll": roll}

    # -- limit 2 --
    def _m2(self, k) -> dict:
        L = LIMITS["2_resting_ratio"]
        out = {"warn": L["warn"], "trip": L["trip"], "value": None,
               "imm_sink_resting_usd": self.book.totals()["resting_usd"]}
        if k is None:
            return {**out, "state": "no_key"}
        bal, od = k.get("balance") or {}, k.get("orders") or {}
        if "ok" not in bal or "ok" not in od:
            return {**out, "state": "blind", "why": "balance or orders unread"}
        cash, pv = account_value(bal["ok"])
        if cash is None or pv is None or cash + pv <= 0:
            return {**out, "state": "blind", "why": "no account value"}
        if od["ok"]["truncated"]:
            return {**out, "state": "blind", "why": "orders read truncated"}
        rest = sum(order_cost(o["side"], o["yes_c"], o["n"]) for o in od["ok"]["orders"])
        x = round(rest / (cash + pv), 3)
        return {**out, "value": x, "state": level_of(x, L["warn"], L["trip"]),
                "resting_usd": round(rest, 2), "account_usd": round(cash + pv, 2),
                "orders": len(od["ok"]["orders"]), "unparsed": od["ok"]["unparsed"]}

    # -- limit 3 --
    def _m3(self, k, now, sink_err) -> dict:
        L = LIMITS["3_fill_burst_5m"]
        out: Dict[str, Any] = {"warn": L["warn"], "trip": L["trip"], "value": None, "src": {}}
        vals = []
        if sink_err is None:
            v, at = burst(self.state.get("sink_fills") or [], now, L["window_s"], BURST_LOOKBACK_S)
            out["src"]["imm_sink"] = v
            vals.append(v)
            if at:
                out["imm_sink_end"] = datetime.fromtimestamp(at, timezone.utc).strftime("%H:%M:%SZ")
        if k is not None:
            fd = k.get("fills") or {}
            if "ok" in fd and not fd["ok"]["truncated"]:
                seen = {f[2] for f in self.state.get("kalshi_fills") or []}
                kf = [f for f in self.state.get("kalshi_fills") or [] if f[0] >= now - FILLS_KEEP_S]
                for t, c, fid, taker in fd["ok"]["fills"]:
                    if taker or t < now - FILLS_KEEP_S or (fid and fid in seen):
                        continue
                    kf.append([t, round(c, 4), fid])
                    seen.add(fid)
                self.state["kalshi_fills"] = kf
                v, _at = burst(kf, now, L["window_s"], BURST_LOOKBACK_S)
                out["src"]["kalshi_account"] = v
                vals.append(v)
            else:
                out["kalshi_error"] = "fills unread or truncated"
        if not vals:
            return {**out, "state": "blind", "why": sink_err or "no source"}
        v = max(vals)
        return {**out, "value": v, "state": level_of(v, L["warn"], L["trip"])}

    # -- limit 4 --
    def _m4(self, k, hb, sink_err) -> dict:
        L = LIMITS["4_dead_bot"]
        out: Dict[str, Any] = {"warn": None, "trip": L["trip"], "value": None}
        n_sink = None if sink_err else len(self.book.orders)
        n_k = None
        if k is not None and "ok" in (k.get("orders") or {}):
            n_k = sum(1 for o in k["orders"]["ok"]["orders"] if o["coid"].startswith(IMM_CLIENT_PREFIX))
        resting = n_k if n_k is not None else n_sink
        out.update({"orders_resting": resting, "orders_src": "kalshi" if n_k is not None else "imm_sink",
                    "restart_in_progress": os.path.exists(os.path.join(self.imm_dir, "restart_in_progress.json"))})
        if "age_s" not in hb or resting is None:
            return {**out, "state": "blind", "why": hb.get("error") or sink_err}
        age = float(hb["age_s"])
        out["value"] = age
        state = "trip" if (age > L["trip"] and resting > 0) else "ok"
        return {**out, "state": state}

    # -- limits 5 and 6 --
    @staticmethod
    def _positions_for_net(k, imm_st) -> Tuple[Optional[Dict[str, float]], str]:
        """LIMIT 5, NET OF SHORTS: (the positions that net it, their source): Kalshi's, else
        the bot's own (imm_state own_pos), else (None, "none: gross")."""
        if k is not None and "ok" in (k.get("positions") or {}) and not k["positions"]["ok"]["truncated"]:
            return k["positions"]["ok"]["pos"], "kalshi_account"
        if isinstance(imm_st, dict) and isinstance(imm_st.get("own_pos"), dict):
            return imm_st["own_pos"], "imm_state"
        return None, "none: gross"

    def _keyed(self, name: str, measure: str, k, sink_err,
               net_of: Optional[Tuple[Optional[Dict[str, float]], str]] = None) -> dict:
        L = LIMITS[name]
        out: Dict[str, Any] = {"warn": L["warn"], "trip": L["trip"], "value": None, "key": None}
        if L.get("by_key"):
            out["by_key"] = L["by_key"]
        if L.get("by_series"):
            lines = sorted({tuple(v) for v in L["by_series"].values()})
            out["by_series"] = {"series": sorted(L["by_series"]), "lines": [list(x) for x in lines]}
        vals: Dict[str, float] = {}
        src: Dict[str, Any] = {}
        pos = net_of[0] if net_of else None
        if net_of:
            src["positions"] = net_of[1]
        if sink_err is None:
            s = dict(self.book.sums[measure])
            if pos is not None:              # LIMIT 5, NET OF SHORTS: the gross stays in src
                src["imm_sink_gross"] = _top(s, 1)
                s = name_bids_past_flat(((o[0], o[2], o[3], o[4]) for o in self.book.orders.values()), pos)
            vals.update(s)
            src["imm_sink"] = _top(s, 1)
        if k is not None and "ok" in (k.get("orders") or {}) and not k["orders"]["ok"]["truncated"]:
            kb = Book(self.keys)
            for i, o in enumerate(k["orders"]["ok"]["orders"]):
                kb.place(o["id"] or f"k{i}", o["ticker"], o["event"], o["side"], o["yes_c"], o["n"], math.inf)
            ks = dict(kb.sums[measure])
            if pos is not None:
                src["kalshi_account_gross"] = _top(ks, 1)
                ks = name_bids_past_flat(((o[0], o[2], o[3], o[4]) for o in kb.orders.values()), pos)
            src["kalshi_account"] = _top(ks, 1)
            for kk, v in ks.items():
                vals[kk] = max(vals.get(kk, 0.0), v)
        out["src"] = src
        if not src:
            return {**out, "state": "blind", "why": sink_err or "no source"}
        keyed: Dict[str, Tuple[float, str]] = {}
        for kk, v in vals.items():
            w, t = lines_for(L, kk)
            lv = level_of(v, w, t)
            if lv != "ok":
                keyed[kk] = (v, lv)
        out["over"] = [[kk, round(v, 2), lv] for kk, (v, lv) in sorted(keyed.items(), key=lambda kv: -kv[1][0])[:10]]
        if vals:
            top = max(vals.items(), key=lambda kv: kv[1])
            out["value"], out["key"] = round(top[1], 2), top[0]
        if L.get("by_key") or L.get("by_series"):
            by_key, by_series = L.get("by_key") or {}, L.get("by_series") or {}
            ladder = {kk: v for kk, v in vals.items() if kk not in by_key and _series_of_key(kk) in by_series}
            others = {kk: v for kk, v in vals.items() if kk not in by_key and kk not in ladder}
            out["top_general"] = _top(others, 3)
            out["top_by_key"] = [[kk, round(vals.get(kk, 0.0), 2)] for kk in by_key]
            if by_series:
                out["top_by_series"] = _top(ladder, 3)
        else:
            out["top"] = _top(vals, 3)
        lvls = [lv for _v, lv in keyed.values()]
        out["state"] = "trip" if "trip" in lvls else ("warn" if "warn" in lvls else "ok")
        out["_trip_keys"] = sorted(kk for kk, (_v, lv) in keyed.items() if lv == "trip")
        out["_warn_keys"] = sorted(kk for kk, (_v, lv) in keyed.items() if lv == "warn")
        return out

    # -- limit 7 --
    def _m7(self, k, imm_st, bot_corr, marks) -> dict:
        L = LIMITS["7_group_stress"]
        out: Dict[str, Any] = {"warn_x_cap": L["warn_x_cap"], "trip_x_cap": L["trip_x_cap"],
                               "value": None, "key": None}
        pos, pos_src = None, None
        if k is not None and "ok" in (k.get("positions") or {}) and not k["positions"]["ok"]["truncated"]:
            pos, pos_src = k["positions"]["ok"]["pos"], "kalshi_account"
        elif isinstance(imm_st, dict) and isinstance(imm_st.get("own_pos"), dict):
            pos, pos_src = imm_st["own_pos"], "imm_state"
        avg = imm_st.get("own_avg") if isinstance(imm_st, dict) and isinstance(imm_st.get("own_avg"), dict) else {}
        own: Dict[str, dict] = {}
        unmarked = 0
        if pos is not None:
            def mark(t: str) -> float:
                nonlocal unmarked
                m = marks.get(t)
                if m is not None:
                    return float(m[0])
                a = _fnum(avg.get(t))
                if a is not None:
                    return a
                unmarked += 1
                return 50.0
            for g, s in corr_group_stress({t: float(q) for t, q in pos.items() if _fnum(q) is not None},
                                          mark).items():
                up, down = s["up"], s["down"]
                own[g] = {"loss": max(0.0, -min(up, down, 0.0)), "dir": 1 if up < down else -1, "n": s["n"]}
        bot = bot_corr.get("groups") if bot_corr.get("fresh") else None
        # The measure is the bot's own stress (the lines were measured on it, at its marks):
        # its corr_groups.json while fresh; the daemon's copy on the held book when the file
        # is stale or missing (a dead or wedged bot). Both are logged: "own" vs "bot".
        use = "bot_file" if bot is not None else ("own" if pos is not None else None)
        out["src"] = {"used": use, "own_positions": pos_src,
                      "own_unmarked": unmarked if pos is not None else None,
                      "bot_file_age_s": bot_corr.get("age_s")}
        if use is None:
            return {**out, "state": "blind", "why": "no fresh corr_groups.json and no positions"}
        basis = bot if bot is not None else own
        rows = []
        for g in basis:
            cap = corr_cap(g)
            if cap <= 0:
                continue
            v = float(basis[g].get("loss") or 0.0)
            d = basis[g].get("dir", 1)
            lv = level_of(v, L["warn_x_cap"] * cap, L["trip_x_cap"] * cap)
            o = round(own[g]["loss"], 2) if g in own else None
            b = round(bot[g]["loss"], 2) if bot is not None and g in bot else None
            rows.append((v / cap, g, v, cap, lv, o, b, d))
        rows.sort(reverse=True)
        if rows:
            r = rows[0]
            out.update({"value": round(r[2], 2), "key": r[1], "cap": r[3], "x_cap": round(r[0], 3)})
        out["top"] = [{"group": g, "loss": round(v, 2), "cap": cap, "x_cap": round(x, 3), "state": lv,
                       "own": o, "bot": b, "dir": corr_dir_label(g, d)}
                      for x, g, v, cap, lv, o, b, d in rows[:5]]
        if bot is not None and pos is not None:
            both = [(g, own[g]["loss"], bot[g]["loss"]) for g in set(own) & set(bot)]
            far = sorted(((g, round(o, 2), round(b, 2)) for g, o, b in both
                          if abs(o - b) > max(25.0, 0.10 * max(o, b))), key=lambda x: -abs(x[1] - x[2]))
            out["parity"] = {"groups": len(both), "within_10pct_or_25usd": len(both) - len(far),
                             "far": [list(x) for x in far[:5]],
                             "own_only": sorted(set(own) - set(bot))[:10],
                             "bot_only": sorted(set(bot) - set(own))[:10]}
        caps_now = {kk: (v.get("shock_c"), v.get("cap")) for kk, v in (bot_corr.get("kinds") or {}).items()}
        drift = {kk: v for kk, v in caps_now.items() if tuple(CORR_KINDS.get(kk, (None, None))) != tuple(v)}
        if drift or bot_corr.get("group_caps"):
            out["cap_drift"] = {"bot_kinds": drift, "bot_group_caps": bot_corr.get("group_caps")}
        lvls = [r[4] for r in rows]
        out["state"] = "trip" if "trip" in lvls else ("warn" if "warn" in lvls else "ok")
        out["_trip_keys"] = sorted(r[1] for r in rows if r[4] == "trip")
        out["_warn_keys"] = sorted(r[1] for r in rows if r[4] == "warn")
        out["_dirs"] = {r[1]: corr_dir_label(r[1], r[7]) for r in rows if r[4] != "ok"}
        return out

    # -- limit 8 --
    # -- Kalshi's published hours (limit 8) --
    def _read_schedule(self, now: float) -> None:
        """GET /exchange/schedule every SCHEDULE_TTL_S (a failure retried after SCHEDULE_RETRY_S);
        the last good one stays in the state."""
        sc = self.state.get("schedule") or {}
        if now - float(sc.get("at") or 0) < SCHEDULE_TTL_S or now - float(sc.get("tried") or 0) < SCHEDULE_RETRY_S:
            return
        sc["tried"] = now
        try:
            js = self.get(SCHEDULE_PATH, {}) or {}
            published_closure(js, now)                    # raises if it cannot be read
            sc.update({"at": now, "js": js, "error": None})
        except Exception as e:  # noqa: BLE001 -- the schedule refines limit 8, never fails a read
            sc["error"] = f"{type(e).__name__}: {e}"[:160]
        self.state["schedule"] = sc

    def _closure(self, now: float) -> Optional[Tuple[float, float]]:
        """The published closure covering now, or one that ended under CLOSURE_GRACE_S ago."""
        js = (self.state.get("schedule") or {}).get("js")
        if not js:
            return None
        try:
            c = published_closure(js, now)
            if c is None:
                c = published_closure(js, now - CLOSURE_GRACE_S)
                if c is not None and now >= c[1] + CLOSURE_GRACE_S:
                    c = None
            return c
        except ValueError:
            return None

    def _m8(self, k, now) -> dict:
        L = LIMITS["8_venue"]
        out: Dict[str, Any] = {"value": None}
        if k is None:
            return {**out, "state": "no_key"}
        recent = [t for t in self.state.get("kalshi_fail_ts") or [] if t >= now - L["failed_window_s"]]
        ex = k.get("exchange") or {}
        trading = None
        if "ok" in ex and isinstance(ex["ok"], dict) and "trading_active" in ex["ok"]:
            trading = bool(ex["ok"].get("trading_active")) and ex["ok"].get("exchange_active") is not False
        out.update({"trading_active": trading, "failed_reads_2m": len(recent)})
        off = trading is False or len(recent) >= L["failed_reads"]
        cl = self._closure(now) if off else None
        if cl is not None:
            what = "trading off" if trading is False else f"{len(recent)} failed reads in 2 min"
            return {**out, "value": f"closed: {what} in Kalshi's published closure to "
                                    f"{datetime.fromtimestamp(cl[1], ET).strftime('%a %H:%M')} ET",
                    "state": "closed", "closure": [round(cl[0]), round(cl[1])]}
        if trading is False:
            return {**out, "value": "trading off", "state": "alert"}
        if len(recent) >= L["failed_reads"]:
            return {**out, "value": f"{len(recent)} failed reads in 2 min", "state": "alert"}
        if trading is None:
            return {**out, "state": "blind", "why": "exchange status unread"}
        return {**out, "value": "trading", "state": "ok"}

    # -- the two-read confirmation, the WARN and TRIP emails --
    def _confirm(self, lim: Dict[str, dict], now: float, b_blind: bool = False) -> List[str]:
        st = self.state.setdefault("limits", {})
        self.state.pop("held", None)          # the 12/09-12/11 holds: no cancel, nothing to hold
        et_day = datetime.fromtimestamp(now, ET).date().isoformat()
        would: List[str] = []
        any_blind = b_blind                   # ACCOUNT B unread counts as a blind read
        for name, m in lim.items():
            ls = st.setdefault(name, {})
            trip_keys = m.pop("_trip_keys", None)
            warn_keys = m.pop("_warn_keys", None)
            dirs = m.pop("_dirs", {})
            if trip_keys is None:
                trip_keys = ["*"] if m.get("state") == "trip" else []
                warn_keys = ["*"] if m.get("state") == "warn" else []
            if m.get("state") == "blind":
                any_blind = True
            # two consecutive breaching reads at least CONFIRM_MIN_GAP_S apart (limits 1 and 2:
            # BALANCE_CONFIRM_GAP_S, the balance lag)
            lag = name in BALANCE_LAG_LIMITS
            gap = BALANCE_CONFIRM_GAP_S if lag else CONFIRM_MIN_GAP_S
            prev = ls.get("trip_seen") or {}
            seen, confirmed, pending = {}, [], []
            for kk in trip_keys:
                first = prev.get(kk)
                if first is not None and now - float(first) >= gap:
                    confirmed.append(kk)
                    seen[kk] = first
                else:
                    pending.append(kk)
                    seen[kk] = first if first is not None else now
            ls["trip_seen"] = seen
            if trip_keys:
                m["state"] = "trip" if confirmed else "trip_pending"
            m["would"] = None
            if confirmed:
                # a TRIP email, once per ET day per limit and key; a key still over its line
                # later that day reads "sent today" and adds nothing
                tripped = ls.setdefault("tripped", {})
                acts = [self._action(name, kk, m, dirs.get(kk)) for kk in confirmed]
                m["would"] = [a if tripped.get(kk) != et_day else f"{TRIP_EMAIL} sent today: {kk}"
                              for kk, a in zip(confirmed, acts)]
                m["tripped_since"] = {kk: datetime.fromtimestamp(float(seen[kk]), timezone.utc)
                                      .strftime("%H:%M:%SZ") for kk in confirmed}
                for kk, a in zip(confirmed, acts):
                    if tripped.get(kk) != et_day:
                        tripped[kk] = et_day
                        would.append(f"{name}: {a}")
                for kk in [kk for kk, d_ in tripped.items() if d_ != et_day]:
                    del tripped[kk]
            elif pending:
                m["would"] = f"re-read to confirm (a trip needs 2 consecutive reads >= {gap:.0f} s apart)"
            # a WARN email on a FRESH crossing (the key was not over on the last read), at most
            # once per ET day per key: a key that stays over mails once, not every day. The
            # first read on this rule counts what already mailed today as over.
            # Limits 1 and 2 count a key as over once two reads >= gap apart saw it (the balance
            # lag): "pend" holds the first read of a key not yet confirmed.
            warned = ls.setdefault("warned", {})
            prev_over = set(ls["over"]) if "over" in ls else {kk for kk, d_ in warned.items() if d_ == et_day}
            pend = ls.get("pend") or {}
            if m.get("state") in ("blind", "no_key"):
                over_now = set(prev_over)                 # a blind read changes nothing
            else:
                raw_over = set(warn_keys or []) | set(trip_keys or [])
                over_now, new_pend = set(), {}
                for kk in raw_over:
                    if not lag or kk in prev_over or (kk in pend and now - float(pend[kk]) >= gap):
                        over_now.add(kk)
                    else:
                        new_pend[kk] = pend.get(kk, now)
                pend = new_pend
            if pend:
                ls["pend"] = pend
            else:
                ls.pop("pend", None)
            ls["over"] = sorted(over_now)
            fresh = [kk for kk in (warn_keys or []) if kk in over_now and kk not in prev_over
                     and warned.get(kk) != et_day]
            if lag and pend and not confirmed and not fresh and set(pend) & set(warn_keys or []):
                m["would"] = (m["would"] + "; " if isinstance(m["would"], str) else "") + \
                    f"re-read to confirm the WARN (the balance lag: 2 reads >= {gap:.0f} s apart)"
            for kk in fresh:
                warned[kk] = et_day
            if fresh and not confirmed:
                m["would"] = (m["would"] + "; " if isinstance(m["would"], str) else "") + \
                    "WARN email (first today): " + ", ".join(fresh)
                would.append(f"{name}: WARN email ({', '.join(fresh)})")
            for kk in [kk for kk, d in warned.items() if d != et_day]:
                del warned[kk]
            if m.get("state") == "alert":
                if ls.get("last") != "alert" and now - float(ls.get("alert_at") or 0) >= REPEAT_ALERT_S:
                    ls["alert_at"] = now
                    m["would"] = "alert (venue)"
                    would.append(f"{name}: alert ({m.get('value')})")
            ls["last"] = m.get("state")
        streak = int(self.state.get("blind_streak") or 0)
        streak = streak + 1 if any_blind else 0
        self.state["blind_streak"] = streak
        if streak == BLIND_ALERT_READS and self.blind_due(now):
            would.append("RISK DAEMON BLIND email (3 reads in a row with a blind limit)")
        return would

    def blind_due(self, now: float) -> bool:
        """A BLIND email at most every REPEAT_ALERT_S (a flapping read mails once)."""
        if now - float(self.state.get("blind_mail_at") or 0) < REPEAT_ALERT_S:
            return False
        self.state["blind_mail_at"] = now
        return True

    # -- the emails --
    def mail(self, line: dict) -> Optional[dict]:
        """Email this read's new items, with any the last failed send left in the outbox. One
        email per read; nothing new and nothing queued -> None."""
        now = float(line.get("t") or self.clock())
        box = [x for x in self.state.get("outbox") or [] if now - float(x.get("at") or 0) <= OUTBOX_KEEP_S]
        expired = len(self.state.get("outbox") or []) - len(box)
        todo = box + email_items(line)
        if not todo:
            self.state["outbox"] = []
            return {"expired": expired} if expired else None
        off = email_off(self.risk_dir)
        if off:
            self.state["outbox"] = []
            return {"off": off, "items": len(todo)}
        subject, body, html = render_email(todo, line)
        try:
            rc, msg = self.sender(subject, body, html)
        except Exception as e:  # noqa: BLE001 -- a failed send is queued, never a crash
            rc, msg = 1, f"{type(e).__name__}: {e}"
        out: Dict[str, Any] = {"subject": subject, "items": len(todo), "retried": len(box)}
        if expired:
            out["expired"] = expired
        if rc == 0:
            self.state["outbox"] = []
            out["sent"] = True
        else:
            self.state["outbox"] = todo[-OUTBOX_MAX:]
            out.update({"sent": False, "rc": rc, "why": str(msg)[:200], "queued": len(self.state["outbox"])})
        return out

    def _action(self, name: str, key: str, m: dict, d: Optional[str]) -> str:
        """The TRIP email's subject: what crossed which line. A warning, never an order."""
        if name == "4_dead_bot" and key == ACCOUNT_B:
            m = m.get("b") or {}
            return (f"{TRIP_EMAIL}: ACCOUNT B's IMM heartbeat is {float(m.get('value') or 0) / 60.0:.1f} min "
                    f"old with {m.get('orders_resting')} of its orders resting")
        if name == "4_dead_bot":
            return (f"{TRIP_EMAIL}: the IMM's heartbeat is {float(m.get('value') or 0) / 60.0:.1f} min old "
                    f"with {m.get('orders_resting')} of its orders (client_order_id {IMM_CLIENT_PREFIX}) resting")
        if name == "5_name_bids":
            return f"{TRIP_EMAIL}: name {key}'s YES bids over the trip line"
        if name == "6_event_resting":
            return f"{TRIP_EMAIL}: event {key}'s resting orders over the trip line"
        if name == "7_group_stress":
            return f"{TRIP_EMAIL}: group {key} over 2x its cap (the side that loses if {d or 'it moves'})"
        return f"{TRIP_EMAIL} (read {m.get('value')})"


# ---------------------------------------------------------------------------------------
# THE EMAILS: items from a line, the text and page, the sender
# ---------------------------------------------------------------------------------------
_LABELS = {"1_account_drop": "1. Account drop since the 5am-CT roll", "2_resting_ratio": "2. Resting / account",
           "3_fill_burst_5m": "3. Maker fills in 5 min", "4_dead_bot": "4. Dead bot (heartbeat age)",
           "5_name_bids": "5. YES bids per name", "6_event_resting": "6. Resting per event",
           "7_group_stress": "7. Group stress", "8_venue": "8. Venue"}
_KIND_RANK = {"TRIP": 0, "ALERT": 1, "BLIND": 2, "WARN": 3}


def _usd(v) -> str:
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return "n/a"


_OF = {"b": " (account B)", "both": " (accounts A and B together)"}


def read_str(name: str, m: dict) -> str:
    """A limit's read as Jack reads it, naming the account when it is not A's alone."""
    b = m.get("b") or {}
    if name.startswith("4_") and b.get("state") == "trip":
        out = (f"account B's heartbeat {float(b.get('value') or 0) / 60.0:.1f} min old, "
               f"{b.get('orders_resting')} IMM orders resting")
        a_old = isinstance(m.get("value"), (int, float)) and m["value"] > LIMITS["4_dead_bot"]["trip"] \
            and (m.get("orders_resting") or 0) > 0
        return out + ("; account A's " + _read_str(name, m) if a_old else "")
    both = [r for r in m.get("both") or [] if r[0] == m.get("key")]
    tail = _OF.get(m.get("of"), "")
    if name.startswith(("5_", "6_")) and both:
        tail = f" (accounts A and B together; {_usd(both[0][2])} of {both[0][0]} is B's)"
    return _read_str(name, m) + tail


def _read_str(name: str, m: dict) -> str:
    v = m.get("value")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return "n/a" if v is None else str(v)
    if name.startswith("1_"):
        return f"down {_usd(v)}" if v > 0 else f"up {_usd(-v)}"     # the label says since when
    if name.startswith("2_"):
        return f"{v:.2f}x: {_usd(m.get('resting_usd'))} resting on a {_usd(m.get('account_usd'))} account"
    if name.startswith("3_"):
        return f"{_usd(v)} of maker fills in 5 min"
    if name.startswith("4_"):
        return f"heartbeat {v / 60.0:.1f} min old, {m.get('orders_resting')} IMM orders resting"
    if name.startswith("7_"):
        try:
            xc = f"{float(m.get('x_cap')):.2f}x"
        except (TypeError, ValueError):
            xc = "?x"
        return f"{xc} its {_usd(m.get('cap'))} cap ({m.get('key')}: a {_usd(v)} loss on its shock)"
    over = [o for o in m.get("over") or [] if isinstance(o, (list, tuple)) and len(o) > 1]
    if over:
        return "; ".join(f"{o[0]} {_usd(o[1])}" for o in over[:4]) + (f" (+{len(over) - 4})" if len(over) > 4 else "")
    return f"{_usd(v)} ({m.get('key')})"


def lines_str(name: str) -> str:
    L = LIMITS.get(name) or {}
    if name.startswith("7_"):
        return f"warn {L.get('warn_x_cap')}x / trip {L.get('trip_x_cap')}x its cap"
    if name.startswith("8_"):
        return "alert"

    def f(x):
        if x is None:
            return "-"
        if name.startswith("2_"):
            return f"{x:g}x"
        if name.startswith("4_"):
            return f"{x / 60.0:.0f} min"
        return _usd(x)
    out = f"warn {f(L.get('warn'))} / trip {f(L.get('trip'))}"
    for kk, (w, t) in (L.get("by_key") or {}).items():
        out += f"; {kk}: {f(w)} / {f(t)}"
    groups: Dict[Tuple[float, float], int] = {}
    for _s, (w, t) in (L.get("by_series") or {}).items():
        groups[(w, t)] = groups.get((w, t), 0) + 1
    for (w, t), n in groups.items():
        out += f"; the {n} raised-cap ladder series: {f(w)} / {f(t)}"
    return out


def email_items(line: dict) -> List[dict]:
    """The line's "would" items as email rows: kind, limit, what, the read, the lines."""
    t = float(line.get("t") or 0)
    lim = line.get("limits") or {}
    out: List[dict] = []
    for w in line.get("would") or []:
        w = str(w)
        if w.startswith("RISK DAEMON BLIND"):
            err, b = line.get("error"), line.get("b") or {}
            why = f"account B: {b.get('error') or b.get('why')}" if b.get("blind") else "a limit read blind"
            out.append({"at": t, "kind": "BLIND", "limit": "-", "what": w,
                        "read": f"the read failed: {err}" if err else why,
                        "lines": "3 reads in a row"})
            continue
        name, _, txt = w.partition(": ")
        kind = ("TRIP" if txt.startswith(TRIP_EMAIL) else "WARN" if txt.startswith("WARN email")
                else "ALERT" if txt.startswith("alert") else "NOTE")
        m = lim.get(name) or {}
        out.append({"at": t, "kind": kind, "limit": name, "what": txt, "read": read_str(name, m),
                    "lines": lines_str(name)})
    return out


def render_email(items: List[dict], line: dict) -> Tuple[str, str, Optional[str]]:
    """(subject, text body, HTML page or None). The page is alert_html's; a page that fails to
    build leaves the text alone."""
    items = sorted(items, key=lambda x: (_KIND_RANK.get(x.get("kind"), 9), float(x.get("at") or 0)))
    top = items[0]
    lab = _LABELS.get(top.get("limit"), top.get("limit"))
    subject = f"RISK DAEMON {top.get('kind')}: {lab}: {top.get('read')}"[:150]
    if len(items) > 1:
        subject += f" (+{len(items) - 1} more)"
    et = line.get("et") or ""
    body = [f"The risk daemon (warnings only: it never cancels or halts anything; Jack 2026-12-11), "
            f"read {et} ET:", ""]
    for x in items:
        when = datetime.fromtimestamp(float(x.get("at") or 0), ET).strftime("%H:%M") if x.get("at") else "?"
        body.append(f"- {x.get('kind')} {_LABELS.get(x.get('limit'), x.get('limit'))} ({when} ET): "
                    f"{x.get('read')}. Lines: {x.get('lines')}. {x.get('what')}")
    body += ["", "Nothing was cancelled or changed. What to check: the bot's dashboard and its own halts; "
             "the 04:30 review (section 6e) has the day.",
             "WARN mails on a fresh crossing (once a day per key at most); TRIP once a day per key while it lasts.",
             "Stop these emails: create run-logs/risk/DISABLE, or set RISK_DAEMON_EMAIL=0.",
             "Every read: run-logs/risk/shadow_<ET day>.jsonl."]
    html = None
    try:
        import alert_html as A
        tone = {"TRIP": "bad", "ALERT": "bad", "BLIND": "amber", "WARN": "amber"}.get(top.get("kind"), "ink")
        rows = [[A.pill(x.get("kind") or "", {"TRIP": "bad", "ALERT": "bad"}.get(x.get("kind"), "amber")),
                 A.esc(_LABELS.get(x.get("limit"), x.get("limit"))), A.esc(x.get("read")),
                 A.esc(x.get("lines")), A.small(A.esc(x.get("what")))] for x in items]
        html = A.page(
            A.headline(A.esc(f"Risk daemon {top.get('kind')}: {lab}"), tone,
                       A.esc(f"read {et} ET; warnings only, nothing was cancelled or changed")),
            A.table(["", "Limit", "Read", "Lines", "Detail"], rows),
            A.note("WARN mails on a fresh crossing (once a day per key at most); TRIP once a day per key "
                   "while it lasts. Stop these emails: create " + A.code("run-logs/risk/DISABLE") + " or set "
                   + A.code("RISK_DAEMON_EMAIL=0") + ". Every read: " + A.code("run-logs/risk/shadow_<ET day>.jsonl")
                   + "; the 04:30 review's section 6e has the day."))
    except Exception:  # noqa: BLE001 -- the text goes out whatever the page did
        html = None
    return subject, "\n".join(body), html


def email_off(risk_dir: str) -> Optional[str]:
    """Why the emails are off (the DISABLE file, RISK_DAEMON_EMAIL=0 in the process or the user
    env), or None."""
    if os.path.exists(os.path.join(risk_dir, "DISABLE")):
        return "run-logs/risk/DISABLE"
    v = os.environ.get(EMAIL_OFF_ENV)
    if v is None:
        v = user_env(EMAIL_OFF_ENV)
    if str(v or "").strip() == "0":
        return f"{EMAIL_OFF_ENV}=0"
    return None


def _python() -> str:
    """python.exe beside pythonw.exe (the task runs pythonw, which has no console)."""
    exe = sys.executable or "python"
    if os.path.basename(exe).lower() == "pythonw.exe":
        alt = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(alt):
            return alt
    return exe


def send_email(subject: str, body: str, html: Optional[str], risk_dir: str = RISK_DIR) -> Tuple[int, str]:
    """send_alert_email.py as a subprocess, to the sending Gmail's own inbox (ALERT_EMAIL_TO =
    ALERT_EMAIL_FROM, as the limits audit sends): (exit code, its output). The credentials come
    from the process env, else the user env; never logged. Refused under the test sandbox."""
    sb = sys.modules.get("imm_test_sandbox")
    if sb is not None and getattr(sb, "installed", lambda: False)():
        return 3, "refused: the test sandbox is up (no test sends email)"
    frm = os.environ.get("ALERT_EMAIL_FROM") or user_env("ALERT_EMAIL_FROM") or ""
    pw = os.environ.get("ALERT_EMAIL_PASSWORD") or user_env("ALERT_EMAIL_PASSWORD") or ""
    if not frm or not pw:
        return 2, "ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD not set"
    args = [_python(), os.path.join(HERE, SEND_SCRIPT), subject, body]
    if html:
        path = os.path.join(risk_dir, EMAIL_HTML_FILE)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(html)
        args.append(path)
    env = dict(os.environ, ALERT_EMAIL_FROM=frm, ALERT_EMAIL_PASSWORD=pw, ALERT_EMAIL_TO=frm)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        p = subprocess.run(args, capture_output=True, text=True, env=env, timeout=SEND_TIMEOUT_S,
                           creationflags=flags, cwd=HERE)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {SEND_TIMEOUT_S:.0f} s"
    except OSError as e:
        return 1, f"{type(e).__name__}: {e}"[:200]
    return p.returncode, (p.stdout or p.stderr or "").strip()[:200]


def _rss_mb() -> Optional[float]:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 1048576.0, 1)
    except Exception:  # noqa: BLE001 -- optional
        return None


def summary(line: dict) -> str:
    """The --once printout."""
    out = [f"risk_daemon {line['mode']} read {line['et']} ET (key: {line['key']}; "
           f"read {line['read_s']}s; rss {line.get('rss_mb')} MB)"]
    b = line["book"]
    out.append(f"  IMM sink book: {b['orders']} orders, ${b['resting_usd']:,.0f} resting "
               f"(bids ${b['bid_usd']:,.0f}, asks ${b['ask_usd']:,.0f}); sink lag {b['sink_lag_s']} s; "
               f"cold start {b['orders_cold']} ({b['orders_bytes']} bytes read)")
    for name, m in line["limits"].items():
        v = m.get("value")
        vs = f"{v:,.2f}" if isinstance(v, float) else str(v)
        extra = ""
        if m.get("key"):
            extra = f" ({m['key']})"
        if name == "4_dead_bot":
            extra = f" s since heartbeat, {m.get('orders_resting')} IMM orders resting"
        if name == "7_group_stress" and m.get("x_cap") is not None:
            extra = f" ({m['key']}: {m['x_cap']:.2f}x its ${m['cap']:,.0f} cap)"
        out.append(f"  {name:<16} {m.get('state'):<13} {vs}{extra}"
                   + (f"  -> would: {m['would']}" if m.get("would") else ""))
    out.append("  would: " + ("; ".join(line["would"]) if line["would"] else "nothing"))
    b_ = line.get("b")
    if b_:
        bk = b_.get("book") or {}
        out.append(f"  account B (key: {b_.get('key')}): " + (
            f"UNREAD: {b_['error']}" if b_.get("error") else
            f"{bk.get('orders')} orders, ${float(bk.get('resting_usd') or 0):,.0f} resting ({bk.get('src')}); "
            f"{b_.get('positions')} bot positions; heartbeat {(b_.get('heartbeat') or {}).get('age_s')} s old"
            + (f"; BLIND: {b_.get('why')}" if b_.get("blind") else "")))
    if line.get("email"):
        out.append(f"  email: {line['email']}")
    return "\n".join(out)


def _bot_key_ids(imm_dir: str) -> Tuple[str, ...]:
    try:
        kid = json_members(os.path.join(imm_dir, "imm_state.json"), ("account_key_id",)).get("account_key_id")
    except (OSError, ValueError):
        kid = None
    return (str(kid),) if kid else ()


def b_dir_of(imm_dir: str) -> Optional[str]:
    """ACCOUNT B's bot folder beside A's, once its bot has saved a state there; None without
    one, or with RISK_DAEMON_B=0."""
    v = os.environ.get(B_OFF_ENV)
    v = user_env(B_OFF_ENV) if v is None else v
    if str(v or "").strip().lower() in ("0", "off", "false", "no"):
        return None
    d = os.path.normpath(imm_dir) + "-b"
    return d if os.path.isfile(os.path.join(d, "imm_state.json")) else None


def build(imm_dir: str, risk_dir: str) -> Daemon:
    cfg = key_config(bot_key_ids=_bot_key_ids(imm_dir))
    getter = make_getter(cfg) if cfg["status"] == "ok" else None
    other = None
    b_dir = b_dir_of(imm_dir)
    if b_dir:
        status, get_b = "none", None
        try:
            cb = key_config(bot_key_ids=_bot_key_ids(imm_dir) + _bot_key_ids(b_dir), account=ACCOUNT_B)
            status = cb["status"]
            get_b = make_getter_b(cb)
        except Exception as e:  # noqa: BLE001 -- B's key never stops A's daemon
            status = f"refused: {type(e).__name__}: {e}"[:160]
        other = Daemon(b_dir, risk_dir, getter=get_b, key_status=status, account=ACCOUNT_B)
    return Daemon(imm_dir, risk_dir, getter=getter, key_status=cfg["status"], other=other)


def run_once(d: Daemon) -> dict:
    try:
        line = d.read()
    except Exception as e:  # noqa: BLE001 -- the loop must outlive any one read
        now = d.clock()
        line = {"t": round(now, 3), "ts": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "et": datetime.fromtimestamp(now, ET).strftime("%Y-%m-%d %H:%M:%S"), "mode": MODE,
                "account": ACCOUNT, "key": d.key_status, "error": f"{type(e).__name__}: {e}"[:300],
                "limits": {}, "would": []}
        d.state["blind_streak"] = int(d.state.get("blind_streak") or 0) + 1
        if d.state["blind_streak"] == BLIND_ALERT_READS and d.blind_due(now):
            line["would"] = ["RISK DAEMON BLIND email (3 reads in a row failed)"]
    try:
        line["email"] = d.mail(line)
    except Exception as e:  # noqa: BLE001 -- the line is written whatever the email did
        line["email"] = {"sent": False, "why": f"{type(e).__name__}: {e}"[:200]}
    d.write_line(line)
    d.save_state()
    return line


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="one read, then exit")
    ap.add_argument("--imm-dir", default=IMM_DIR)
    ap.add_argument("--risk-dir", default=RISK_DIR)
    ap.add_argument("--interval", type=float, default=INTERVAL_S)
    ap.add_argument("--confirm", type=float, default=CONFIRM_REREAD_S)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    d = build(a.imm_dir, a.risk_dir)
    while True:
        t0 = time.monotonic()
        line = run_once(d)
        if not a.quiet:
            print(summary(line) if line.get("limits") else json.dumps(line), flush=True)
        if a.once:
            return 0
        pending = any(m.get("state") == "trip_pending" for m in (line.get("limits") or {}).values())
        wait = (a.confirm if pending else a.interval) - (time.monotonic() - t0)
        time.sleep(max(1.0, wait))


if __name__ == "__main__":
    sys.exit(main())
