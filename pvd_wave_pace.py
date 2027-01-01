#!/usr/bin/env python3
"""PACE / RESIZE / WHYDARK for registry waves (the market-wave skill, 2026-11-14; Jack
"Yes, do them" on the skill update). The 11/13-11/14 short waves asked the same three
questions over and over -- "what % of market wave is pacing below $1 threshold", "size
them up", "of whatever isnt quoting, breakdown why" -- and each answer was a scratch
script in some session's scratchpad. These are the tested versions, run through
pvd_waves.py:

  pvd_waves.py pace NAME [--aim 1.20] [--window-min 60] [--json OUT]
  pvd_waves.py resize NAME [--aim 1.20] [--max-mult 5] [--real 0.65] [--keep-within 0.05]
                           [--apply] [--force]
  pvd_waves.py whydark [NAME|all] [--json OUT]

PACE (read-only). A listed market's projection for the period = what it banked so far
(the wave dashboard's period_est) + its AVERAGE reward rate since its size landed x the
hours left. The average, not one cycle: the bot's per-cycle share swings ~2% <-> 9% on
wide books and reads 0 for a cycle after a fair stand-down (w1113, 11/14 13:45Z), so a
single read overstated the under-$1 count. The rate is weighted by how often the market
actually rests (a cycle with nothing resting counts 0). Rows come from the bot's cycle
log from SETTLE_MIN after its last start; a market resting under LANDED_FRAC of what the
bot wants is "landing" and not judged. A market of the wave's main group still LISTED under
LANDED_FRAC of the size its tune's bank step is about to rest it at (--bank-size x its multiple
x --size-mult, until it has banked --bank-usd) is "banking up" and not judged either: its share
at the small size is no read of the size it will quote (Jack 2026-12-04, "why is it not judging
based on the correct size", then "Yes, fix and lift": the old scan listed 85 crypto strikes at
200 at 05:44Z, x1.25 = 250 a side; the tune's bank step waits 25 min after a re-scale, and the
reads at 05:52Z and 06:04Z judged 43 of them at 250 -- 2x of it the most the check models --
and turned them off, 7 minutes before the tune would have rested them at 1,875; their
neighbours at 1,875 projected $1.50+). Reads within READ_LOW_MIN of a restart run low
(11/14 04:55Z: the crypto wave read 160 strikes at $1+ seven minutes after a restart,
230-286 before): pace says so, and resize refuses without --force.

THE MULTIPLE NEEDED for --aim ($1.20: Jack 2026-11-11 "in general as a rule of thumb when
sizing to hit threshold, aim for $1.2"). Our share s of a side grows with our size x r as
s' = r s / (1 + (r - 1) s) (others' size standing still), and only --real (65%, the
runbook's measured 55-75%) of the gain is counted. That is the crypto wave's model, and
it still OVERPROMISED (11/14 04:55Z: 45 of 108 pinned strikes at $1+ against "enough" for
all): Kalshi scores only the 1,000-contract window from the best price, and other makers
answer with size (FX 05:30-07:00Z: ~5 contracts for each of ours). Every multiple is an
upper bound: re-measure once the sizes have rested.

RESIZE writes the wave's per-market multiples file (run-logs/pvd-scan/size_mult_NAME.json,
read by its tune's --size-mult-file; 0 = off, the sizes kept in "pre_off"):
  * a market under the aim gets the smallest quarter step up to --max-mult (5x: Jack
    2026-11-14 "actually go up to 5x every market, to get them over the $1 threshold")
    whose projection reaches the aim, else --max-mult if that still reaches $1; it never
    lowers a multiple;
  * a market that can't reach $1 even at --max-mult goes to 0 (Jack 2026-11-14: "after
    these increases, stop quoting markets still pacing <$1") -- only when the previous
    resize read, 5-90 min earlier, judged it the same way (two reads: one read just after a
    restart would have stopped 258 strikes on 11/14), and only if it projects under
    $1 - --keep-within (a $0.95-1.00 market is inside the estimate's noise);
  * RESCUE, on a wave whose floor "rescue_mult" is set (`set NAME floor_rescue 5`, or resize
    --rescue-mult X; Jack 2026-12-04 on the crypto strikes under $1 even at the wave's 2x cap:
    "size up the 21 crypto strikes instead of turning them off"): such a market is NOT turned
    off -- it goes at once (one read, like any size-up) to the smallest quarter step up to
    rescue_mult that reaches the aim, else to rescue_mult, and at rescue_mult it stays on as it
    is. Only those markets: every other market keeps the wave's own cap. Never above 5x;
  * an off market stays off (Jack 2026-11-14 13:40Z on the FX offs: "Keep them off");
  * TRIM, on a wave whose floor "trim" is on (`set NAME floor_trim on`; Jack 2026-11-18 on
    the FX relight: "dont overquote if unneeded to hit the target threshold"): a market
    that needs less size for its target comes DOWN to that size. The target: a projection
    of TRIM_TO x the aim ($1.50 on $1.20) and TRIM_MIN_SHARE of the pool (2.25%; Jack
    11/18: "at least 2% share of each book"), modelled with the WHOLE share loss counted
    (others standing still) -- which still OVER-CUT on wall books: on FX 11/19 a 4x cut lost
    ~10x the share (7.7% -> 0.7%), 74 of 186 strikes fell under 2%, and it went off (Jack:
    "Leave it off"). Rebuild it as step-and-measure before turning it on again. Only on two reads at the same
    multiple, only a cut of 1 - TRIM_TRIGGER (20%) or more, never under TRIM_MIN_MULT, and
    never under TRIM_MAX_CUT of the multiple in one step (the next reads measure the new
    size before cutting again). Each trimmed market's earlier multiple waits in
    trim_NAME.json and comes back when its period ends (a relight), when it leaves the list,
    or when the wave's trim goes off; a size-up back to it drops the record. The $1.50 lands
    over the $1.20 that sizes a market up, so the two don't flap. Off by default: the crypto
    wave keeps 1,500 a side (Jack 11/15) and the default tune's --no-drop (11/07: "dont
    drop any size after banking 1.3") stands elsewhere;
  * TIER REACH, on a wave whose floor "tier_to" is set (`set NAME floor_tier 25`; Jack
    2026-11-19, the FX walls having stepped to 16-25c past the 15c tier: "Up to 25c on cheap
    tier multiplier if needed"): the LAST cheap tier's multiple (FX: x5) on a side costing
    past that tier up to tier_to c a contract (never past TIER_REACH_MAX, 25c), for one
    market at a time, ONLY where it is needed -- the multiple goes first (a quarter step
    raises the cheap side too, the cheaper share), and a market gets the reach when its
    multiple can't take it to the aim: at the cap still short of the aim, or under $1 even
    at the cap (instead of going off). A market the check turned off whose side now sits in
    the reach comes back at 1x with it (the 11/19 FX offs: deep in-the-money MXN strikes
    whose asks the fair keeps out and whose bids sat at 20-25c walls), and the next reads
    size it like any other. One reach per market a period: one still under $1 at the cap
    with it goes off on two reads as before and stays off. The reaches live in
    tier_NAME.json (the tune's --tier-file); a relight or leaving the list drops a market's,
    and `floor_tier off` drops them all at the next tune. A blanket 25c tier would have
    put ~$415k more on the FX books (5x the 463 sides at 16-25c, 11/19 12:00Z) while 305 of
    305 judged strikes already projected $1+;
  * without --apply it only prints the plan (and records the read for the two-read rule);
    --apply writes the file, adds --size-mult-file to the wave's tune if it is missing, and
    runs the wave now. Sizing a wave up is Jack's word -- except the $1-floor protocol on a
    short-window live-price wave with a live fair, which he pre-approved 2026-11-14 ("Yes,
    pre-approve"; manual mode only, never above 5x).

WHYDARK (read-only): per listed live market of the wave, two-sided / one-sided / dark on
Kalshi, and for every side not resting the first reason that holds, in this order: on
purpose (wave off, paused, sized 0), closed on Kalshi, held (only the closing side rests),
a breaker / halt hold, the bot's selection decision, a bot guard on the market, the bot
log's per-side lines (crypto stand-aside, lone-ref guard, pvd guard limits), the book past
the side's limit (fair clamp or the capped re-anchor), wanted but queued (placement cap),
sized 0 by the bot, else unexplained. darkcheck answers "is a wave dark"; whydark answers
"why isn't this side quoting".
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os

# A reader (the bot, a wave dashboard) holding the target makes os.replace fail on Windows;
# 40 wave passes lost their list write that way by 11/25 (Jack 2026-11-25: "Yes, add the retry").
from replace_retry import replace_retry  # noqa: E402
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import payout_floor  # noqa: E402  (Kalshi's $0.01 minimum: day_rate)
import pvd_waves as pw

LANDED_FRAC = 0.9          # resting >= this x the bot's wanted size = its size has landed
SETTLE_MIN = 10.0          # cycle rows count from this long after the bot's latest start
READ_LOW_MIN = 15.0        # reads within this long of a restart run low
DASH_STALE_MIN = 12.0      # a dashboard read older than this is stale
MULT_STEP = 0.25
TWO_READ_GAP_MIN = (5.0, 90.0)
COST_BUCKETS = [(2, "1-2c"), (5, "3-5c"), (10, "6-10c"), (20, "11-20c"), (35, "21-35c"), (50, "36-50c"),
                (100, "51c+")]
MULT_BUCKETS = [(1.5, "1.5x or less"), (2.0, "1.5-2x"), (3.0, "2-3x"), (5.0, "3-5x"), (10.0, "5-10x"),
                (float("inf"), "10x+")]
PROJ_BUCKETS = [(1.30, "$1.30+"), (1.00, "$1.00-1.30"), (0.75, "$0.75-1.00"), (0.50, "$0.50-0.75"),
                (0.25, "$0.25-0.50"), (0.0, "under $0.25")]
# TRIM (the module docstring; Jack 2026-11-18: "dont overquote if unneeded to hit the target
# threshold")
TRIM_TO = 1.25             # a trim keeps the projection at 1.25 x the aim ($1.50 on $1.20)
TRIM_MIN_SHARE = 0.0225    # ...and 2.25% of the pool (Jack 11/18: "at least 2% share of each book")
TRIM_TRIGGER = 0.8         # only a cut to 80% of the multiple or less (no churn on noise)
TRIM_MIN_MULT = 0.2        # the smallest multiple a trim leaves (a 5x cheap side at its base)
TRIM_MAX_CUT = 0.25        # one step leaves at least a quarter of the multiple
TRIM_GRID = 0.05           # a trimmed multiple rounds UP to this step
# TIER REACH (the module docstring; Jack 2026-11-19: "Up to 25c on cheap tier multiplier if needed")
TIER_REACH_MAX = 25.0      # no market's reach past 25c a contract (Jack's cap)
# THE EXCHANGE'S CLOSURES ARE NOT A MARKET'S DOWNTIME (2026-12-10, w1113-fxmetals; Jack:
# "KXEURUSDEVENT-16DEC260500 a bunch of markets not quoting"). Kalshi closes every Thursday
# 03:00-05:00 ET -- its published standard hours that day are 00:00-03:00 and 05:00-24:00 --
# and the bot pulls every order for it. The floor check's 60-minute reads at 10:17Z and
# 10:32Z held the closure, read uptime 0.28-0.31 on strikes that had rested every cycle
# before it, carried that over the 66 h left and turned 59 FX strikes off at 10:32Z (65
# over 08:47-11:02Z; 40 of them had projected $1.70-13 on their rows before 08:00Z). A cycle
# row inside a closure of Kalshi's published schedule (GET /exchange/schedule: its
# maintenance windows and the gaps in its standard hours, ET), or within CLOSURE_SETTLE_MIN
# after one ends, is not read: a read judges the open cycles in its window, and one whose
# window was all closure judges nothing (no rows: kept). The settle is the restart's: on
# 12/10 the FX sides the bot wanted rested 94% of the rows at 10:05-10:10Z and 99-100% from
# 10:10Z. The schedule is read at most once per SCHEDULE_TTL_S; with no read ever, the
# weekly Thursday gap (FALLBACK_HOURS).
# THE WEEKEND YIELD HOLD IS NOT A STRIKE'S DOWNTIME either (Jack 2026-12-18: "Build both fixes").
# From Friday's close to Sunday 18:00 ET an S&P move takes every yield strike off at once
# (fx_event_fair THE WEEKEND YIELD HOLD): read as the strikes' own uptime, its first hours would size
# them up, then turn them off, for the days left. The bot's status file says when the rule kept them
# out ("yield_shut"."aside"); those cycles, and CLOSURE_SETTLE_MIN after, are not read.
CLOSURE_SETTLE_MIN = SETTLE_MIN
SCHEDULE_TTL_S = 3600.0
ET = ZoneInfo("America/New_York")
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_ALL_DAY = [{"open_time": "00:00", "close_time": "00:00"}]
FALLBACK_HOURS = dict({d: _ALL_DAY for d in _WEEKDAYS},
                      start_time="2000-01-01T00:00:00Z", end_time="2200-01-01T00:00:00Z",
                      thursday=[{"open_time": "00:00", "close_time": "03:00"},
                                {"open_time": "05:00", "close_time": "00:00"}])
_schedule_cache: dict = {"at": 0.0, "sch": None}

# BOOK RE-CHECK OF AN OFF MARKET (2026-12-10, w1113-fxmetals; Jack: "yes turn them on, fix the
# root issue"). A market the $1 floor turns off (multiple 0, its sizes kept in "pre_off") rests
# nothing, so no cycle row ever judges it again: it stayed dark to its period's end however its
# book moved. On 12/10, 10 of the 28 FX strikes cut overnight on clean reads would have cleared
# $1 on the 13:15Z books at 1,000-1,400 a side (walls had moved), and none could come back.
# Now every resize read also judges each off market of the current period on its LIVE book,
# the way the bot quotes it:
#   * each side at its REFERENCE -- the first price, from the best end, where the program's
#     target / 5 external contracts have built up (the bot's atref ladder: it never rests ahead
#     of that, so no lead and no join of a thin top); a side whose reference is past its limit
#     (the bot's own: on an FX / metals / S&P / yield or crypto event strike its LIVE fair
#     gate, read from its status file -- THE BOT'S LIVE FAIR below; elsewhere pvd_limits, the
#     list's bid_max / ask_min) or outside its price band (pmin / pmax, else
#     PVD_PRICE_MIN-MAX, 3-97c) is out, as the bot's side guard drops it -- never moved to the
#     limit; a strike the bot's live fair stands aside rests nothing;
#   * only a follow-the-book entry (every floor_auto wave): elsewhere the bot's limits follow
#     the last trade, which this does not read;
#   * at the size it comes back at -- the side's kept size, what the tune restores (its x
#     multiple: the size the floor check judged it off at) -- cut, both sides together, to the
#     bot's MARKET $ CAP (MARKET_USD_CAP of adding cost) as the bot cuts its own orders. THE
#     COME-BACK SIZE (Jack 2026-12-18: "Yes", to judging USD/CAD 27JAN's offs at their 1,500
#     instead of 1,000): until then it took the smaller of the program's target and the kept
#     size, the least the bot would rest, so a strike off at x5 was judged at x1-x3.3 and its
#     comeback needed far more share than it would earn back on (00:25Z 12/18: T14325-T14450
#     $0.83-0.97 at 1,000 a side, $1.24-1.72 at 1,500, MODELLED). A soft wave $ cap
#     (--cap-usd) cuts only a market pacing at the bank line or more, so it is left out;
#     FULL-EARN SIZE may rest less, keeping 95%+ of this share;
#   * scored by the bot's own estimate_reward_share (Kalshi's walk) against the program's pool:
#     projected = banked + pool x share x hours left / 24.
# At or over the aim ($1.20, the floor's) on two reads TWO_READ_GAP_MIN apart, it comes back at
# its pre-off multiple (the tune restores its sizes) and is judged as any market from then on.
# At most BOOK_RESTORE_MAX times a market a period (book_NAME.json), so a book that keeps
# flipping stays off after that; never a market or series on the wave's keep_off list, never
# inside an exchange closure, never on a failed book read; at most BOOK_READS_MAX books a read.
# PVD_BOOK_CHECK=0 = off.
BOOK_CHECK = os.environ.get("PVD_BOOK_CHECK", "1").strip() != "0"
BOOK_RESTORE_MAX = 2
BOOK_READS_MAX = 120

# THE BOT'S LIVE FAIR IN THE RE-CHECK (Jack 2026-12-17: "yes fix it", of the six near-money
# KXUSDCADEVENT-27JAN271500 strikes T14325-T14450, off since 17:18-21:33Z and never back). An FX /
# metals / S&P / yield event strike (the bot's FX_EVENT_SERIES) or a crypto event strike rests where
# the bot's own fair gate lets it, live every 15 s in the bot's process -- not at the list's
# bid_max / ask_min, which the tune walks every 15 min to the fair FILE's fair +- its margin (2c +
# the vol-error term + 2 sd of the fair's move between refreshes: +-4-10c on a near-money FX strike,
# where the bot's band is +-0-1c). Judged at the list's limits, a side resting at the book's
# reference -- exactly where the bot rests it -- read "past its limit", so the strike read $0 on
# every read: at 22:50Z 12/17 none of the FX wave's 28 off strikes read $1.20+, and 14 did at the
# bot's live limits (T14400: book 54x59, the list's limits 50/61, the bot's 55/56). Now book_judge
# loads the bot's status file for the series (the bot rewrites it with every read; at most every
# BOT_FAIR_RELOAD_S here, so the gate's 180 s freshness holds through ~120 book reads) into the
# imported bot's gate state and asks that gate: a strike it stands aside (a stale read, a jump or
# release hold, the pre-event cutoff, near spot, no fair, decided) rests nothing; one it passes
# takes the gate's caps (the crypto gate sees the book's touch, for its one-side rule). No status
# file = no read = the gate stands it aside, as the bot without a read rests nothing. A gate state
# the module holds that this did not load (the bot's own) is used as it is.
BOT_FAIR_GATES = (("fx_event_fair.json", "_fx_event_state", "fx_event_series"),
                  ("crypto_event_fair.json", "_crypto_event_state", "crypto_event_series"))
BOT_FAIR_RELOAD_S = 20.0
_bot_fair_reads: dict = {}     # (id(bot module), file) -> (read at, the snap put in its state)


def _bot_fair_path(fn: str) -> str:
    """The bot's status file `fn` (its status dir, beside the live list)."""
    return os.path.join(os.path.dirname(pw.LIST), fn)


def bot_fair_gate(imm_mod, t: str, now_ts: float, ext_bid=None, ext_ask=None) -> "tuple | None":
    """THE BOT'S LIVE FAIR: None when no live fair of the bot prices t's series (the list's
    limits stand), else (why, (bid_max, ask_min)) from the bot's own gate on its latest status
    file -- why non-empty when the gate stands t aside, with limits (0, 100) (nothing passes);
    a side the gate shuts reads 0 / 100 too."""
    s = t.split("-")[0]
    for fn, attr, test in BOT_FAIR_GATES:
        f, st = getattr(imm_mod, test, None), getattr(imm_mod, attr, None)
        if f is None or not isinstance(st, dict) or not f(s):
            continue
        key = (id(imm_mod), fn)
        cur, last = st.get("snap"), _bot_fair_reads.get(key)
        ours = last is not None and cur is last[1]
        if cur is None or (ours and abs(now_ts - last[0]) >= BOT_FAIR_RELOAD_S):
            try:
                with open(_bot_fair_path(fn), encoding="utf-8") as fh:
                    snap = json.load(fh) or None
            except (OSError, ValueError):
                snap = None
            st["snap"] = snap
            _bot_fair_reads[key] = (now_ts, snap)
        if attr == "_crypto_event_state":
            why, _inp, caps = imm_mod.crypto_event_gate(t, now_ts, ext_bid, ext_ask)
        else:
            why, _inp, caps = imm_mod.fx_event_gate(t, now_ts)
        if why or caps is None:
            return (str(why or "no side"), (0, 100))
        return ("", (caps[0] if caps[0] is not None else 0, caps[1] if caps[1] is not None else 100))
    return None


def size_mult_path(name: str) -> str:
    return os.path.join(pw.HERE, "run-logs", "pvd-scan", f"size_mult_{name}.json")


def trim_state_path(name: str) -> str:
    """{ticker: {"from": the multiple before its trims, "to", "at", "stop", "period_start"}}"""
    return os.path.join(pw.HERE, "run-logs", "pvd-scan", f"trim_{name}.json")


def resize_state_path(name: str) -> str:
    return os.path.join(pw.HERE, "run-logs", "pvd-scan", f"resize_state_{name}.json")


def tier_state_path(name: str) -> str:
    """{"to": C, "markets": {ticker: {"at", "why", "sides", "stop", "period_start"}}} -- the
    tune's --tier-file (TIER REACH)"""
    return os.path.join(pw.HERE, "run-logs", "pvd-scan", f"tier_{name}.json")


def book_state_path(name: str) -> str:
    """{ticker: {"n": restores this period, "stop", "period_start", "at": [...], "last": the
    book read that brought it back}} -- BOOK RE-CHECK"""
    return os.path.join(pw.HERE, "run-logs", "pvd-scan", f"book_{name}.json")


def last_tier(tune) -> "tuple | None":
    """(C, X) of the tune's last --cheap-tiers step (the highest C), or None."""
    specs = pw._vals(tune or [], "--cheap-tiers")
    best = None
    for part in (specs[-1] if specs else "").split(","):
        try:
            c, x = (float(v) for v in part.split(":"))
        except ValueError:
            continue
        if best is None or c > best[0]:
            best = (c, x)
    return best


def reach_sides(costs, lo: float, hi: float) -> list:
    """The sides costing past the last tier (lo) and within the reach (hi) c a contract."""
    out = []
    for k, c in sorted((costs or {}).items()):
        try:
            if lo < float(c) <= hi:
                out.append(k)
        except (TypeError, ValueError):
            continue
    return out


def load_reach(name: str) -> dict:
    """{ticker: record} from tier_NAME.json ({} when missing or unreadable)."""
    try:
        with open(tier_state_path(name), encoding="utf-8") as fh:
            d = json.load(fh) or {}
        return {str(k): dict(v) for k, v in (d.get("markets") or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def wave_reach(name: str) -> tuple:
    """reach_of() for a registry wave by name ((0, None) when unreadable)."""
    try:
        w = pw.load()["waves"].get(name) or {}
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0, None
    return reach_of(w)


def reach_of(w: dict) -> tuple:
    """(tier_to, the last tier's C) for a wave's TIER REACH: tier_to is 0 unless its floor
    "tier_to" is set past its last tier and its tune reads the --tier-file; never past
    TIER_REACH_MAX."""
    tune = w.get("tune") or []
    lt = last_tier(tune)
    fl = w.get("floor") if isinstance(w.get("floor"), dict) else {}
    to = min(TIER_REACH_MAX, float(fl.get("tier_to") or 0))
    if not pw._vals(tune, "--tier-file") or lt is None or to <= lt[0]:
        to = 0.0
    return to, (lt[0] if lt else None)


def _ts(s):
    return pw._ts_of(s)


def exchange_schedule(now_ts: float) -> "dict | None":
    """Kalshi's published schedule ({"standard_hours": [...], "maintenance_windows": [...]}),
    read at most once per SCHEDULE_TTL_S in a process; the last good read when a read
    fails, None when none has worked (THE EXCHANGE'S CLOSURES, above)."""
    c = _schedule_cache
    if c["sch"] is not None and now_ts - c["at"] < SCHEDULE_TTL_S:
        return c["sch"]
    try:
        import kalshi_reads
        js = kalshi_reads.read("/exchange/schedule", None, timeout=20)
        sch = (js or {}).get("schedule") or {}
        if isinstance(sch.get("standard_hours"), list) and sch["standard_hours"]:
            c["sch"], c["at"] = sch, now_ts
    except Exception:       # a failed read keeps the last good one (or the fallback)
        pass
    return c["sch"]


def _hm(s) -> tuple:
    h, m = str(s).split(":")[:2]
    return int(h), int(m)


def closure_spans(sch, lo_ts: float, hi_ts: float) -> list:
    """[(start, end)] epoch seconds of the exchange's closures overlapping [lo_ts, hi_ts):
    its maintenance windows and the gaps between its standard-hours sessions (ET; a close
    at or before its open is that time the next day, "00:00" the next midnight). A day no
    standard-hours entry covers, no schedule, or one that doesn't parse: FALLBACK_HOURS."""
    if not (isinstance(sch, dict) and sch.get("standard_hours")):
        sch = {"standard_hours": [FALLBACK_HOURS]}
    first = datetime.fromtimestamp(lo_ts, ET).date() - timedelta(days=1)
    last = datetime.fromtimestamp(hi_ts, ET).date() + timedelta(days=1)

    def at(d, hm=(0, 0)):
        return datetime(d.year, d.month, d.day, hm[0], hm[1], tzinfo=ET).timestamp()
    try:
        opens, d = [], first
        while d <= last:
            nxt = d + timedelta(days=1)
            mid = at(d, (12, 0))
            hours = [h for h in sch["standard_hours"]
                     if (_ts(h.get("start_time")) or 0) <= mid < (_ts(h.get("end_time")) or 0)] or [FALLBACK_HOURS]
            for sess in hours[0].get(_WEEKDAYS[d.weekday()]) or []:
                o, c = _hm(sess["open_time"]), _hm(sess["close_time"])
                opens.append((at(d, o), at(nxt, c) if c <= o else at(d, c)))
            d = nxt
        gaps, cur = [], at(first)
        for a, b in sorted(opens):
            if a > cur:
                gaps.append((cur, a))
            cur = max(cur, b)
        if cur < at(last + timedelta(days=1)):
            gaps.append((cur, at(last + timedelta(days=1))))
        for w in sch.get("maintenance_windows") or []:
            gaps.append((_ts(w["start_datetime"]), _ts(w["end_datetime"])))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        # a schedule that doesn't parse: the fallback's weekly gap (the fallback itself parses)
        return [] if sch["standard_hours"] == [FALLBACK_HOURS] else closure_spans(None, lo_ts, hi_ts)
    return sorted((a, b) for a, b in gaps if a is not None and b is not None and b > lo_ts and a < hi_ts)


def drop_closed_rows(rows: dict, spans) -> dict:
    """The cycle rows outside every closure span and its CLOSURE_SETTLE_MIN after."""
    if not spans:
        return rows
    settle = CLOSURE_SETTLE_MIN * 60

    def open_(r):
        x = _ts(r.get("ts"))
        return x is None or not any(a <= x < b + settle for a, b in spans)
    return {t: [r for r in rr if open_(r)] for t, rr in rows.items()}


def fair_aside_spans() -> dict:
    """{yield series: [(start, end) epoch seconds]} of the latest stretch the weekend yield hold kept
    them out, from the bot's fx_event_fair.json; {} with none on file."""
    try:
        with open(_bot_fair_path("fx_event_fair.json"), encoding="utf-8") as fh:
            a, b = ((json.load(fh) or {}).get("yield_shut") or {})["aside"]
        a, b = float(a), float(b)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}
    import fx_event_fair
    return {s: [(a, b)] for s in fx_event_fair.YIELD_SERIES}


def _ref_px(levels: dict, need: float):
    """The REFERENCE of one side: the first price from the best end (levels {price: contracts}
    on the side's own axis, best = highest) where `need` contracts have built up; None when
    the side never gets there."""
    acc = 0.0
    for px in sorted(levels, reverse=True):
        acc += levels[px]
        if acc >= need:
            return px
    return None


def book_prices(y: dict, n: dict, target: float, lim_b, lim_a, lo: float = 1, hi: float = 99) -> tuple:
    """(bid, ask) in YES cents where the bot would rest an off market's sides on this book
    (BOOK RE-CHECK): each side at its reference (target / 5 external contracts in); None for
    a side with no reference, or whose reference is past its limit (a bid over lim_b, an ask
    under lim_a) or outside lo-hi -- the bot's side guard drops it. y / n: {price: contracts}
    of the YES / NO bids."""
    rb, rn = _ref_px(y, target / 5.0), _ref_px(n, target / 5.0)
    ra = 100 - rn if rn is not None else None
    pb = rb if rb is not None and (lim_b is None or rb <= float(lim_b)) and lo <= rb <= hi else None
    pa = ra if ra is not None and (lim_a is None or ra >= float(lim_a)) and lo <= ra <= hi else None
    return pb, pa


def book_judge(m: dict, ob: dict, prog: dict, imm_mod, now_ts: "float | None" = None) -> dict:
    """One off market on its live book (BOOK RE-CHECK): {"proj", "share", "pool", "bid": [price,
    contracts], "ask": [...], "book": "BIDxASK"[, "fair": "live"[, "aside": why]]} -- `ob` Kalshi's
    orderbook response, `prog` {"target", "df", "pool"}, `imm_mod` the bot (its orderbook_levels /
    estimate_reward_share; its live fair gates: bot_fair_gate)."""
    y0, n0 = imm_mod.orderbook_levels(ob)
    y = {int(p): float(q) for p, q in y0 if float(q) > 0}
    n = {int(p): float(q) for p, q in n0 if float(q) > 0}
    tgt, df, pool = float(prog["target"]), float(prog["df"]), float(prog["pool"])
    ent = m.get("lim_entry") or {}
    nts = datetime.now(timezone.utc).timestamp() if now_ts is None else float(now_ts)
    gate = bot_fair_gate(imm_mod, m["ticker"], nts, float(max(y)) if y else None,
                         float(100 - max(n)) if n else None)
    if gate is None:
        lim_b, lim_a = imm_mod.pvd_limits(ent, None, m["ticker"])     # the bot's own limits
    else:
        aside, (lim_b, lim_a) = gate                                  # THE BOT'S LIVE FAIR
    lo = float(ent.get("pmin", imm_mod.PVD_PRICE_MIN))                 # ...and its band
    hi = float(ent.get("pmax", imm_mod.PVD_PRICE_MAX))
    pb, pa = book_prices(y, n, tgt, lim_b, lim_a, lo, hi)
    sb, sa = (float(x or 0) for x in (m.get("pre_sizes") or [0, 0])[:2])
    nb = sb if pb is not None and sb > 0 else 0.0                      # THE COME-BACK SIZE
    na = sa if pa is not None and sa > 0 else 0.0
    cap_of = getattr(imm_mod, "market_usd_cap_of", None)               # ...the bot's market $ cap, this
    cap = float(cap_of(m["ticker"]) if cap_of else getattr(imm_mod, "MARKET_USD_CAP", 0.0) or 0.0)   # series' own
    add = (nb * (pb or 0.0) + na * (100.0 - pa if pa is not None else 0.0)) / 100.0     # adding $ (YES / NO cost)
    if cap > 0 and add > cap:
        nb, na = (float(int(x * cap / add)) for x in (nb, na))
    own = ([("bid", pb, nb)] if nb > 0 else []) + ([("ask", pa, na)] if na > 0 else [])
    frac = 0.0
    share_fn = getattr(imm_mod, "projected_reward_share", None)
    if own and share_fn is not None and prog.get("step") is not None:
        # (ON EXACT PRICES, Jack 2026-12-30: "Yes") a market priced finer than a cent, its grid read
        # by book_check (price_grids): each rung on the best outside level inside its cent, where the
        # bot first puts it. The levels here are the whole book, as before: an off market is judged
        # as resting nothing of ours, so nothing is netted out.
        frac, _q, _x = share_fn(ob, [[p, q] for p, q in y.items()], [[p, q] for p, q in n.items()], own, (),
                                tgt, df, prog.get("ranges") or (), float(prog["step"]))
    elif own:
        frac, _q = imm_mod.estimate_reward_share([[p, q] for p, q in y.items()], [[p, q] for p, q in n.items()],
                                                 own, tgt, df, own_in_book=False)
    proj = float(m.get("banked") or 0.0) + pool * frac * float(m.get("hrs") or 0.0) / 24.0
    out = {"proj": round(proj, 3), "share": round(frac, 5), "pool": round(pool, 2),
           "bid": [pb, nb], "ask": [pa, na], "limits": [lim_b, lim_a],
           "book": f"{max(y) if y else '-'}x{100 - max(n) if n else '-'}"}
    if gate is not None:
        out["fair"] = "live"
        if aside:
            out["aside"] = aside[:160]
    return out


def _read_book(t: str):
    """Kalshi's orderbook for one market, or None (BOOK RE-CHECK)."""
    import kalshi_reads
    try:
        return kalshi_reads.read(f"/markets/{t}/orderbook", None, timeout=20)
    except Exception:  # noqa: BLE001  (a failed read judges nothing)
        return None


def price_grids(tickers, imm_mod) -> dict:
    """{ticker: (price_ranges, price step in dollars)} from Kalshi's market objects, as the bot reads
    them (its market_price_ranges / market_price_step), for the BOOK RE-CHECK's share on exact prices.
    A read that fails leaves its markets out: they are judged on the cent-merged book, as before."""
    import kalshi_reads
    out, tickers = {}, sorted(set(tickers))
    for i in range(0, len(tickers), 50):
        chunk = tickers[i:i + 50]
        try:
            r = kalshi_reads.read("/markets", {"tickers": ",".join(chunk), "limit": len(chunk)}, timeout=30) or {}
        except Exception:  # noqa: BLE001
            continue
        for mk in r.get("markets") or []:
            if mk.get("ticker"):
                out[mk["ticker"]] = (imm_mod.market_price_ranges(mk), imm_mod.market_price_step(mk))
    return out


def _live_programs(tickers, now_ts: float) -> dict:
    """{ticker: {"target", "df", "pool"}}: each one's running liquidity program, as the bot reads
    Kalshi's /incentive_programs (pool = period_reward / its days; BOOK RE-CHECK)."""
    import kalshi_reads
    want, out, cursor = set(tickers), {}, None
    for _ in range(20):
        p = {"limit": 1000, "status": "active"}
        if cursor:
            p["cursor"] = cursor
        try:
            r = kalshi_reads.read("/incentive_programs", p, timeout=30) or {}
        except Exception:  # noqa: BLE001  (what was read so far stands; the rest judge nothing)
            break
        batch = r.get("incentive_programs") or []
        for x in batch:
            t = x.get("market_ticker")
            if t not in want or x.get("incentive_type") != "liquidity" or x.get("paid_out"):
                continue
            st, en = _ts(x.get("start_date")), _ts(x.get("end_date"))
            if not st or not en or not st <= now_ts < en:
                continue
            days = max((en - st) / 86400.0, 1.0 / 24)
            out[t] = {"target": float(x.get("target_size_fp") or 0) or 1000.0,
                      "df": float(x.get("discount_factor_bps") or 5000) / 10000.0,
                      "pool": float(x.get("period_reward") or 0) / 10000.0 / days}
        cursor = r.get("next_cursor")
        if not cursor or not batch:
            break
    return out


def book_check(res: dict, now: datetime, imm_mod=None, progs=None, books=None) -> dict:
    """BOOK RE-CHECK (the constants): every off market of res in its current period, with its
    sizes kept, gets m["book"] (book_judge's) from its live book. Tests pass imm_mod / progs /
    books ({ticker: orderbook response}). Returns {"cands", "read", "failed", "no_program",
    "skipped", "aside" (read, and stood aside by the bot's live fair)}."""
    out = {"cands": 0, "read": 0, "failed": 0, "no_program": 0, "skipped": None, "aside": 0}
    if not BOOK_CHECK:
        out["skipped"] = "off (PVD_BOOK_CHECK=0)"
        return out
    nts = now.timestamp()
    keep = set(res.get("keep_off") or [])
    cands = [m for m in res.get("markets") or []
             if m.get("status") == "off" and m.get("pre_off") and m.get("pre_sizes")
             and (m.get("lim_entry") or {}).get("follow_book")
             and float(m.get("hrs") or 0) > 0 and m["ticker"] not in keep and m.get("series") not in keep
             and (_ts(m.get("period_start")) or 0) <= nts]
    out["cands"] = len(cands)
    if not cands:
        return out
    settle = CLOSURE_SETTLE_MIN * 60
    if any(a_ <= nts < b_ + settle for a_, b_ in closure_spans(exchange_schedule(nts), nts - settle - 60, nts + 60)):
        out["skipped"] = "the exchange is closed (or reopened under 10 min ago): books not read"
        return out
    if imm_mod is None:
        try:
            import contextlib
            import io
            import imm_launcher_env
            imm_launcher_env.apply_launcher_keys()              # the bot's reward-estimate switch, as it runs
            with contextlib.redirect_stdout(io.StringIO()):     # its start-up log lines: not the pass's
                import incentive_mm as imm_mod                  # noqa: E402  (reads only: its scoring)
        except Exception as ex:  # noqa: BLE001  (no scoring: nothing judged, nothing changed)
            out["skipped"] = f"the bot's scoring failed to load ({type(ex).__name__}: {ex})"
            return out
    cands = sorted(cands, key=lambda m: m["ticker"])[:BOOK_READS_MAX]
    grids = {}
    if progs is None:
        progs = _live_programs([m["ticker"] for m in cands], nts)
        if getattr(imm_mod, "REWARD_EST_EXACT", False):
            grids = price_grids([m["ticker"] for m in cands if m["ticker"] in progs], imm_mod)
    for m in cands:
        pr = progs.get(m["ticker"])
        if not pr:
            out["no_program"] += 1
            continue
        if m["ticker"] in grids:
            pr = dict(pr, ranges=grids[m["ticker"]][0], step=grids[m["ticker"]][1])
        ob = books.get(m["ticker"]) if books is not None else _read_book(m["ticker"])
        if not ob:
            out["failed"] += 1
            continue
        try:
            m["book"] = book_judge(m, ob, pr, imm_mod, nts)
        except Exception:  # noqa: BLE001  (an unreadable book judges nothing)
            out["failed"] += 1
            continue
        out["read"] += 1
        out["aside"] += 1 if m["book"].get("aside") else 0
    return out


def load_book_state(name: str) -> dict:
    """{ticker: record} from book_NAME.json ({} when missing or unreadable)."""
    try:
        with open(book_state_path(name), encoding="utf-8") as fh:
            return {str(k): dict(v) for k, v in (json.load(fh) or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def book_restores(rec: dict, res: dict) -> dict:
    """{ticker: restores so far} for this period's markets (a record of another period -- its
    stop / period_start moved: a relight -- or of a market no longer listed counts nothing)."""
    live = {m["ticker"]: m for m in res.get("markets") or []}
    out = {}
    for t, r in rec.items():
        m = live.get(t)
        if m is not None and m.get("stop") == r.get("stop") and m.get("period_start") == r.get("period_start"):
            out[t] = int(r.get("n") or 0)
    return out


def dash_data(w: dict) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{w['port']}/data", timeout=90) as r:
        d = json.load(r)
    return d.get("data", d)


def cycle_rows(tickers, since_ts: float, now: datetime) -> dict:
    """{ticker: [row]} from the bot's cycle logs (UTC-dated files) at or after since_ts.
    A row = {ts, b, a, wb, wa, rate, pool} (own and wanted contracts a side, the bot's
    est_frac x pool_per_day, pool_per_day)."""
    want = set(tickers)
    out: dict = collections.defaultdict(list)
    days = sorted({datetime.fromtimestamp(since_ts, timezone.utc).date(), now.date()})
    for d in days:
        p = os.path.join(pw.INC, f"cycle_log_{d.isoformat()}.csv")
        if not os.path.exists(p):
            continue
        size = os.path.getsize(p)
        with open(p, "rb") as fh:
            hdr = fh.readline().decode("utf-8", "replace").strip().split(",")
            ix = {k: i for i, k in enumerate(hdr)}
            need = ("ts", "ticker", "est_frac", "pool_per_day", "own_bid_ct", "own_ask_ct", "want_bid_ct",
                    "want_ask_ct")
            if any(k not in ix for k in need):
                continue
            # read back from the end until the chunk starts before since_ts
            n = 32_000_000
            while True:
                start = max(0, size - n)
                fh.seek(start)
                if start:
                    fh.readline()
                first = fh.readline()
                t0 = _ts(first[:25].decode("utf-8", "replace")) if first else None
                if start == 0 or t0 is None or t0 <= since_ts or n >= 512_000_000:
                    break
                n *= 2
            fh.seek(start)
            if start:
                fh.readline()
            data = fh.read().decode("utf-8", "replace").splitlines()
        cut = datetime.fromtimestamp(since_ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        width = len(hdr)
        for ln in data:
            q = ln.split(",")
            if len(q) < width or q[ix["ticker"]] not in want or q[ix["ts"]][:19] < cut:
                continue

            def f(k):
                v = q[ix[k]]
                try:
                    return float(v) if v not in ("", None) else 0.0
                except ValueError:
                    return 0.0
            pool = f("pool_per_day")
            out[q[ix["ticker"]]].append({"ts": q[ix["ts"]][:19], "b": f("own_bid_ct"), "a": f("own_ask_ct"),
                                         "wb": f("want_bid_ct"), "wa": f("want_ask_ct"),
                                         "rate": f("est_frac") * pool, "pool": pool,
                                         "hm": (f("hour_mult") or 1.0) if "hour_mult" in ix else 1.0})
    return out


def held_at_base(r: dict, lst) -> bool:
    """The bot wants less than the list asks for on a side it quotes at all: its first
    hour on a market (the off-usual rule's cold start, under 4 touch samples 15 min
    apart, rests the entry's base size -- not the cheap tiers or the multiple) or its
    off-usual cut. The share it measures is then a fraction of the listed size, so the
    multiple that size would need can't be judged from it (2026-11-18, w1113-fxmetals:
    the 19:33Z and 19:48Z reads judged 99 new FX strikes at the 300 a side the bot
    rested in its first hour, against 1,500 listed -- 5x of the listed size is 7,500 --
    and turned them all off; one it sized up instead went 0.48% -> 2.35% at 1,500).
    `lst` = (bid, ask) contracts the list asks for; the row's hour multiple scales it."""
    if not lst:
        return False
    hm = r.get("hm") or 1.0
    return any(0 < w < LANDED_FRAC * n * hm for w, n in ((r["wb"], lst[0]), (r["wa"], lst[1])))


def judge_rows(rows: list, lst=None) -> dict:
    """The market's measured state from its rows (oldest first): status, the average rate
    (resting-weighted), uptime, share while resting, the latest own / wanted contracts.
    `lst` = (bid, ask) contracts the list asks for: a row where the bot holds a side under
    it is "held" (held_at_base), and only rows after the latest such row count."""
    if not rows:
        return {"status": "no rows"}
    last = rows[-1]
    own_l, want_l = last["b"] + last["a"], last["wb"] + last["wa"]
    # LANDING = resting some, but under LANDED_FRAC of what the bot wants (a size step not
    # rested yet). Resting nothing is not landing: that cycle simply earns 0 (a stand-down,
    # a queued side, a breaker) and lowers the uptime.
    landing = lambda o, wn: wn > 0 and 0 < o < LANDED_FRAC * wn
    if held_at_base(last, lst):
        return {"status": "held", "own": own_l, "want": want_l, "list": sum(lst)}
    if landing(own_l, want_l):
        return {"status": "landing", "own": own_l, "want": want_l}
    i0 = 0
    for i in range(len(rows) - 1, -1, -1):
        if landing(rows[i]["b"] + rows[i]["a"], rows[i]["wb"] + rows[i]["wa"]) or held_at_base(rows[i], lst):
            break
        i0 = i
    use = rows[i0:]
    rest = [r for r in use if r["b"] + r["a"] > 0]
    uptime = len(rest) / len(use)
    rate_eff = sum(r["rate"] for r in rest) / len(use)
    pool = max((r["pool"] for r in use), default=0.0)
    share = (sum(r["rate"] for r in rest) / len(rest) / pool) if rest and pool > 0 else 0.0
    n_rest = max(len(rest), 1)
    return {"status": "judged" if rest else "not resting", "rate": rate_eff, "uptime": uptime, "share": share,
            "pool": pool, "own": own_l, "want": want_l, "rows": len(use),
            # two-sided = both sides rested in most of the rows since it landed
            "two_sided": sum(1 for r in use if r["b"] > 0 and r["a"] > 0) >= 0.5 * len(use),
            # the average size a side rests while the market rests (for the cash a size-up adds)
            "own_b": sum(r["b"] for r in rest) / n_rest, "own_a": sum(r["a"] for r in rest) / n_rest}


def proj_at(r: float, j: dict, banked: float, hrs: float, real: float) -> float:
    """The period projection with our size x r (share model in the module docstring)."""
    s = min(max(j.get("share") or 0.0, 0.0), 0.999)
    s2 = r * s / (1 + (r - 1) * s) if s > 0 else 0.0
    rate = (j.get("pool") or 0.0) * (s + real * (s2 - s)) * (j.get("uptime") or 0.0)
    return banked + rate * hrs / 24


def needed_mult(j: dict, banked: float, hrs: float, m0: float, aim: float, max_mult: float, real: float):
    """(the smallest quarter-step multiple <= max_mult reaching `aim`, or None; the
    projection at max_mult)."""
    m0 = m0 or 1.0
    top = max(max_mult, m0)
    p_top = proj_at(top / m0, j, banked, hrs, real)
    if proj_at(1.0, j, banked, hrs, real) >= aim:
        return round(m0, 2), p_top
    if p_top < aim:
        return None, p_top
    # the projection rises with size: bisect over the quarter steps above m0
    lo = math.floor(m0 / MULT_STEP + 1e-9) + 1          # the first quarter step above m0
    hi = math.floor(top / MULT_STEP + 1e-9)
    if hi < lo:
        return round(top, 2), p_top
    while lo < hi:
        mid = (lo + hi) // 2
        if proj_at(mid * MULT_STEP / m0, j, banked, hrs, real) >= aim:
            hi = mid
        else:
            lo = mid + 1
    x = lo * MULT_STEP
    return (round(x, 2) if proj_at(x / m0, j, banked, hrs, real) >= aim else round(top, 2)), p_top


def share_at(r: float, s: float) -> float:
    """Our share with our size x r, others standing still (the module docstring's model)."""
    s = min(max(s or 0.0, 0.0), 0.999)
    return r * s / (1 + (r - 1) * s) if s > 0 else 0.0


def trim_mult(j: dict, banked: float, hrs: float, m0: float, aim: float):
    """TRIM: the smaller multiple a market over its target needs, or None. The smallest
    TRIM_GRID step from max(TRIM_MIN_MULT, TRIM_MAX_CUT x m0) up to m0 that still keeps
    TRIM_MIN_SHARE of the pool and projects TRIM_TO x the aim -- the whole share loss
    counted (real = 1) -- and only if it is TRIM_TRIGGER x m0 or less."""
    m0 = m0 or 1.0
    s = j.get("share") or 0.0
    if s <= 0 or m0 <= TRIM_MIN_MULT + 1e-9:
        return None
    target = TRIM_TO * aim

    def ok(x: float) -> bool:
        r = x / m0
        return share_at(r, s) >= TRIM_MIN_SHARE and proj_at(r, j, banked, hrs, 1.0) >= target

    k_lo = math.ceil(max(TRIM_MIN_MULT, TRIM_MAX_CUT * m0) / TRIM_GRID - 1e-9)
    k_hi = math.floor(TRIM_TRIGGER * m0 / TRIM_GRID + 1e-9)       # a cut of 20%+ or none
    if k_hi < k_lo or not ok(k_hi * TRIM_GRID):
        return None
    # ok() rises with the multiple: the smallest step that passes
    if ok(k_lo * TRIM_GRID):
        return round(k_lo * TRIM_GRID, 2)
    lo, hi = k_lo, k_hi                 # ok(hi), not ok(lo)
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ok(mid * TRIM_GRID):
            hi = mid
        else:
            lo = mid
    return round(hi * TRIM_GRID, 2)


def _bucket(v: float, buckets) -> str:
    for hi, lab in buckets:
        if v <= hi:
            return lab
    return buckets[-1][1]


def _proj_bucket(p: float) -> str:
    for lo, lab in PROJ_BUCKETS:
        if p >= lo:
            return lab
    return PROJ_BUCKETS[-1][1]


def side_costs(row: dict) -> dict:
    """{side: cents a contract a fill ties up} from the dashboard row (our price, else the touch)."""
    out = {}
    b = row.get("our_bid") if row.get("our_bid") is not None else row.get("bid")
    a = row.get("our_ask") if row.get("our_ask") is not None else row.get("ask")
    try:
        if b is not None and float(b) > 0:
            out["bid"] = float(b)
        if a is not None and 0 < float(a) < 100:
            out["ask"] = 100 - float(a)
    except (TypeError, ValueError):
        pass
    return out


def wave_tickers(name: str, w: dict, L: dict, now: datetime) -> dict:
    mine = set(pw.all_series(w))
    nts = now.timestamp()
    return {t: e for t, e in L.items() if t.split("-")[0] in mine and (_ts(e.get("stop")) or 0) > nts}


def measure(name: str, a, now: "datetime | None" = None, dash=None, rows=None, bot=None, mult=None, L=None,
            closures=None) -> dict:
    """Everything pace and resize need (tests pass dash / rows / bot / mult / L / closures:
    [(start, end)] epoch seconds, else Kalshi's published schedule's)."""
    now = now or datetime.now(timezone.utc)
    nts = now.timestamp()
    reg = pw.load()
    w = reg["waves"].get(name)
    if not w:
        raise SystemExit(f"no wave {name}")
    if L is None:
        with open(pw.LIST, encoding="utf-8") as fh:
            L = json.load(fh).get("markets") or {}
    listed = wave_tickers(name, w, L, now)
    dash = dash if dash is not None else dash_data(w)
    drows = {r["ticker"]: r for r in dash.get("rows") or [] if r.get("ticker") in listed}
    bot = bot if bot is not None else pw.bot_status(now)
    started = bot.get("started") or 0.0
    if mult is None:
        try:
            with open(size_mult_path(name), encoding="utf-8") as fh:
                mult = {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
        except (OSError, ValueError):
            mult = {}
    since = max(nts - a.window_min * 60, started + SETTLE_MIN * 60)
    rows = rows if rows is not None else cycle_rows(listed, since, now)
    # THE EXCHANGE'S CLOSURES (the constants): their cycles, and CLOSURE_SETTLE_MIN after
    # each, are not read
    if closures is None:
        closures = closure_spans(exchange_schedule(nts), since - CLOSURE_SETTLE_MIN * 60, nts)
    closures = [(a_, b_) for a_, b_ in closures if b_ + CLOSURE_SETTLE_MIN * 60 > since and a_ < nts]
    rows = drop_closed_rows(rows, closures)
    if any("RRATEEVENT-" in t for t in rows):
        asides = fair_aside_spans()
        rows = {t: drop_closed_rows({t: rr}, asides.get(t.split("-")[0]))[t] for t, rr in rows.items()}
    # BANKING UP (the module docstring): the x1 size the main group's tune rests a market at
    # until it banks (--bank-size x --size-mult; the market's multiple on top), 0 = no bank step
    tune = w.get("tune") or []
    bk_, smw_, bu_ = pw._vals(tune, "--bank-size"), pw._vals(tune, "--size-mult"), pw._vals(tune, "--bank-usd")
    bank_x1 = float(bk_[-1]) * (float(smw_[-1]) if smw_ else 1.0) if bk_ else 0.0
    bank_usd = float(bu_[-1]) if bu_ else 1.30
    main_series = set(w.get("series") or [])
    # ...never on a pinned market (the tune rests its pin, no bank step), whether or not its entry
    # carries the tune's "pinned" note (KXDPRESPRIMARY-28AZ-MKEL, --pin 200, has none)
    pin_t = {str(v).split(":")[0] for v in pw._vals(tune, "--pin")}
    pin_s = {str(v).split(":")[0] for v in pw._vals(tune, "--pin-series")}
    dash_at = _ts(dash.get("now"))
    res = {"wave": name, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "dash_at": dash.get("now"),
           "dash_age_min": round((nts - dash_at) / 60, 1) if dash_at else None,
           "bot_started": datetime.fromtimestamp(started, timezone.utc).strftime("%H:%M:%SZ") if started else None,
           "since_restart_min": round((nts - started) / 60, 1) if started else None,
           "rows_since": datetime.fromtimestamp(since, timezone.utc).strftime("%H:%M:%SZ"),
           "closures": [[datetime.fromtimestamp(x, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") for x in sp]
                        for sp in closures],
           "aim": a.aim, "max_mult": getattr(a, "max_mult", 5.0), "real": getattr(a, "real", 0.65),
           "listed": len(listed), "markets": [],
           # BOOK RE-CHECK: Jack's "keep them off" (`set NAME keep_off`) is never brought back
           "keep_off": sorted(w.get("keep_off") or [])}
    for t in sorted(listed):
        dr = drows.get(t) or {}
        m0 = mult.get(t, 1.0)
        e = listed[t]
        lst = tuple(float(e.get(k, e.get("size")) or 0) for k in ("bid_size", "ask_size"))
        # only the cycles since the entry's last size change on the list (the tune's
        # "scaled_at" / "unpinned" stamps): earlier ones measured another size -- or none
        # (2026-11-18 20:16:39Z: the 99 FX strikes back from a 0 were judged on the half
        # hour they rested nothing while pinned off, 3 s before the tune brought them back)
        chg = max(str(e.get("scaled_at") or "")[:19], str(e.get("unpinned") or "")[:19])
        j = judge_rows([r for r in rows.get(t) or [] if not chg or r["ts"][:19] >= chg], lst)
        if m0 != 0 and isinstance(e.get("pre_off"), dict):
            # the multiples file lifted its 0, the tune hasn't yet: nothing to judge
            j = {"status": "restoring"}
        banked = float(dr.get("period_est") or 0.0)
        want_x1 = bank_x1 * m0
        if (j["status"] == "judged" and want_x1 > 0 and t.split("-")[0] in main_series and not e.get("pinned")
                and t not in pin_t and t.split("-")[0] not in pin_s
                and e.get("size") is not None and banked < bank_usd
                and 0 < float(e.get("size") or 0) < LANDED_FRAC * want_x1):
            # listed under the size its tune's bank step is about to rest it at: not judged
            j = {"status": "banking up", "own": j.get("own"), "want": j.get("want")}
        hrs = float(dr.get("hrs_left") if dr.get("hrs_left") is not None else
                    max(0.0, ((_ts(listed[t].get("stop")) or nts) - nts) / 3600))
        m = {"ticker": t, "series": t.split("-")[0], "m0": m0, "banked": round(banked, 3), "hrs": round(hrs, 2),
             "status": "off" if m0 == 0 else j["status"], "costs": side_costs(dr),
             "stop": e.get("stop"), "period_start": e.get("period_start")}
        if m0 == 0:
            # its sizes wait in "pre_off" (the tune's): only then can a 0 lifted bring it back
            m["pre_off"] = isinstance(e.get("pre_off"), dict)
            if m["pre_off"]:
                # BOOK RE-CHECK: what it comes back at (its multiple and kept sizes) and where its
                # sides may rest (the bot's pvd_limits on these; the tune keeps them current while
                # it is off)
                po = e["pre_off"]
                m["pre_off_x"] = float(po.get("size_mult") or 1.0)
                m["pre_sizes"] = [float(po.get(k) or po.get("size") or 0) for k in ("bid_size", "ask_size")]
                m["lim_entry"] = {k: e[k] for k in ("follow_book", "bid_max", "ask_min", "cushion", "kind",
                                                    "pmin", "pmax") if e.get(k) is not None}
        if m["status"] == "judged":
            proj = proj_at(1.0, j, banked, hrs, 0.0)
            x, p_max = needed_mult(j, banked, hrs, m0, a.aim, res["max_mult"], res["real"])
            m.update(proj=round(proj, 3), rate=round(j["rate"], 4), share=round(j["share"], 4),
                     uptime=round(j["uptime"], 3), pool=round(j["pool"], 3), two_sided=j["two_sided"],
                     own_b=j["own_b"], own_a=j["own_a"], x_aim=x, proj_max=round(p_max, 3),
                     x_trim=trim_mult(j, banked, hrs, m0, a.aim))
            # the multiple the aim needs with no cap (for the shortfall table)
            xx, _p = needed_mult(j, banked, hrs, m0, a.aim, 1000.0, res["real"])
            m["x_aim_uncapped"] = xx
        elif m["status"] in ("landing",):
            m.update(own=j.get("own"), want=j.get("want"))
        elif m["status"] == "banking up":
            m.update(size=e.get("size"), bank_size=int(round(want_x1)))
        res["markets"].append(m)
    return res


def print_pace(res: dict) -> None:
    ms = res["markets"]
    j = [m for m in ms if m["status"] == "judged"]
    under = [m for m in j if m["proj"] < 1.0]
    low = res.get("since_restart_min") is not None and res["since_restart_min"] < READ_LOW_MIN
    print(f"pace {res['wave']} {res['at']}: dashboard {res['dash_at']} ({res['dash_age_min']} min old); bot started "
          f"{res['bot_started']} ({res['since_restart_min']} min ago); cycle rows since {res['rows_since']}")
    if low:
        print(f"  ! within {READ_LOW_MIN:.0f} min of a restart: reads run low -- judge sizes later")
    for a_, b_ in res.get("closures") or []:
        print(f"  exchange closed {a_[11:16]}-{b_[11:16]}Z in this window: its cycles and the "
              f"{CLOSURE_SETTLE_MIN:.0f} min after are not read")
    if res["dash_age_min"] is not None and res["dash_age_min"] > DASH_STALE_MIN:
        print(f"  ! the dashboard read is {res['dash_age_min']} min old")
    st = collections.Counter(m["status"] for m in ms)
    print(f"  {res['listed']} listed: {st.get('judged', 0)} judged, {st.get('landing', 0)} landing (size not rested "
          f"yet), {st.get('held', 0)} held under the listed size by the bot (its first hour on a market, or its "
          f"off-usual cut: not judged), {st.get('not resting', 0)} not resting, {st.get('no rows', 0)} with no bot "
          f"rows, {st.get('off', 0)} off (multiple 0)"
          + (f", {st['restoring']} back from a 0 the tune hasn't applied yet" if st.get("restoring") else "")
          + (f", {st['banking up']} listed under the size the tune is about to rest them at (not judged)"
             if st.get("banking up") else ""))
    if j:
        tot_rate = sum(m["rate"] for m in j)
        banked = sum(m["banked"] for m in ms)
        paid = sum(m["proj"] for m in j if m["proj"] >= 1.0)
        print(f"  rate (average since landed) ${tot_rate:,.0f}/day; banked so far ${banked:,.0f}; "
              f"{len(j) - len(under)} of {len(j)} judged project $1+ (worth ~${paid:,.0f} by the stop)")
    print("\n  Projected this period (average share since the size landed):")
    pb = collections.Counter(_proj_bucket(m["proj"]) for m in j)
    for _lo, lab in PROJ_BUCKETS:
        print(f"    {lab:12} {pb.get(lab, 0):6}")
    if not under:
        return
    print(f"\n  Under $1: {len(under)} -- the multiple each needs for ${res['aim']:.2f} (model: an UPPER bound)")
    print(f"    {'multiple':14} {'markets':>7} {'one-sided':>9} {'median share':>12} {'+ $ if all filled':>17}")
    groups = collections.defaultdict(list)
    for m in under:
        x = m.get("x_aim_uncapped")
        r = (x / (m["m0"] or 1.0)) if x else None
        lab = "can't (0 share)" if not m.get("share") else (_bucket(r, MULT_BUCKETS) if r else "10x+")
        groups[lab].append((m, r))
    for _hi, lab in MULT_BUCKETS + [(0, "can't (0 share)")]:
        g = groups.get(lab) or []
        if not g:
            continue
        shares = sorted(m["share"] for m, _r in g)
        extra = 0.0
        for m, r in g:
            if r:
                for sd, c in (m.get("costs") or {}).items():
                    q = m.get("own_b" if sd == "bid" else "own_a") or 0
                    extra += (r - 1) * q * c / 100
        print(f"    {lab:14} {len(g):7} {sum(1 for m, _r in g if not m.get('two_sided')):9} "
              f"{shares[len(shares) // 2] * 100:11.1f}% {'$' + format(extra, ',.0f'):>17}")
    print(f"\n  Under $1 by side cost (what one filled contract ties up):")
    cb = collections.Counter()
    for m in under:
        for sd, c in (m.get("costs") or {}).items():
            cb[_bucket(c, COST_BUCKETS)] += 1
    for _hi, lab in COST_BUCKETS:
        if cb.get(lab):
            print(f"    {lab:8} {cb[lab]:6} sides")
    print(f"\n  Under $1 by series:")
    bs = collections.Counter(m["series"] for m in under)
    tot = collections.Counter(m["series"] for m in j)
    for s, n in bs.most_common():
        print(f"    {s:22} {n:5} of {tot[s]} judged")


def cmd_pace(a) -> int:
    res = measure(a.name, a)
    print_pace(res)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
    return 0


def day_rate(m: dict, now: datetime):
    """ONCE KALSHI'S $0.01 MINIMUM COVERS A MARKET'S PERIOD (payout_floor.py's switch, dormant
    until its date is set; Jack 2026-12-30: "Yes", to "stop the steps and top-ups that exist to
    cross $1 and keep sizes where they are. Move the listing bars and pauses to a per-day
    rate"): the $ a day it must earn to stay on ($0.10). There the floor pass changes no
    multiple -- no size-up to the aim or the cap, no rescue, no tier reach, no trim -- and
    turns a market off (two reads, as ever) only when it earns under that rate at the size it
    rests; an off market comes back when its live book earns the rate (BOOK RE-CHECK). None:
    today's rules (no date set, an earlier period, `payout_floor.py set --no-wave-rules`)."""
    t0 = _ts(m.get("period_start"))
    if t0 is None:
        return None
    return payout_floor.wave_rate(datetime.fromtimestamp(t0, timezone.utc), now)


def plan_resize(res: dict, prev: dict, a, now: datetime) -> dict:
    """{"up": {t: x}, "off": [t], "off_next": [t], "down": {t: x}, "down_next": [t], "keep": n,
    "reach": {t: why}, "reach_restore": {t: x}, ...} from measure()'s result and the previous
    resize read (the two-read rule; a trim's two reads must see the same multiple). Trims only
    with `a.trim`; TIER REACH only with `a.reach_to` past `a.reach_lo` (the last tier's C), never
    twice for a market (`a.reach_granted`)."""
    nts = now.timestamp()
    prev_at = _ts(prev.get("at"))
    gap = (nts - prev_at) / 60 if prev_at else None
    prev_ok = gap is not None and TWO_READ_GAP_MIN[0] <= gap <= TWO_READ_GAP_MIN[1]
    prev_off = set(prev.get("off_candidates") or []) if prev_ok else set()
    prev_trim = dict(prev.get("trim_candidates") or {}) if prev_ok else {}
    prev_book = set(prev.get("book_candidates") or []) if prev_ok else set()
    book_n = dict(getattr(a, "book_restored", None) or {})
    trim = bool(getattr(a, "trim", False))
    reach_to = float(getattr(a, "reach_to", 0) or 0)
    reach_lo = getattr(a, "reach_lo", None)
    granted = set(getattr(a, "reach_granted", None) or ())
    reach_on = reach_lo is not None and reach_lo < reach_to <= TIER_REACH_MAX

    def reach(m) -> list:
        """The market's sides the reach would size, when it may get one."""
        if not reach_on or m["ticker"] in granted:
            return []
        return reach_sides(m.get("costs"), reach_lo, reach_to)
    out = {"up": {}, "off": [], "off_next": [], "down": {}, "down_next": [], "keep": 0, "at_max": 0, "borderline": 0,
           "skipped": collections.Counter(), "prev_gap_min": round(gap, 1) if gap is not None else None,
           "candidates": [], "trim_candidates": {}, "reach": {}, "reach_restore": {}, "rescue": {},
           "book_candidates": [], "book_restore": {}, "book_spent": []}
    rescue = min(FLOOR_MAX_MULT, float(getattr(a, "rescue_mult", 0) or 0))
    for m in res["markets"]:
        wr = day_rate(m, now)               # (THE $0.01 MINIMUM: set = its period pays every cent)
        if wr is None and m["status"] == "off" and m.get("pre_off") and reach(m):
            # off for being under $1 at the cap -- with a side now inside the reach: back at
            # 1x with it, sized from there like any other market
            out["reach_restore"][m["ticker"]] = 1.0
            continue
        bk = m.get("book") if m["status"] == "off" and m.get("pre_off") else None
        if isinstance(bk, dict) and bk.get("proj") is not None and (
                bk["proj"] >= a.aim if wr is None
                else float(bk.get("pool") or 0.0) * float(bk.get("share") or 0.0) >= wr):
            # BOOK RE-CHECK (the constants): its live book clears the aim -- back at its pre-off
            # multiple on the second such read, BOOK_RESTORE_MAX times a period at most
            t = m["ticker"]
            if book_n.get(t, 0) >= BOOK_RESTORE_MAX:
                out["book_spent"].append(t)
            else:
                out["book_candidates"].append(t)
                if t in prev_book:
                    out["book_restore"][t] = float(m.get("pre_off_x") or 1.0)
        if m["status"] != "judged":
            out["skipped"][m["status"]] += 1
            continue
        if wr is not None:
            # (THE $0.01 MINIMUM) its multiple stays where it is; off only under the day rate
            if m["rate"] >= wr:
                out["keep"] += 1
            elif a.no_off:
                out["skipped"][f"under ${wr:.2f} a day (--no-off)"] += 1
            else:
                out["candidates"].append(m["ticker"])
                (out["off"] if m["ticker"] in prev_off else out["off_next"]).append(m["ticker"])
            out["skipped"]["in a period under Kalshi's $0.01 minimum: no size-up"] += 1
            continue
        if m["proj"] >= a.aim:
            xt, m0 = m.get("x_trim"), m["m0"] or 1.0
            if trim and xt is not None and xt < m0 - 1e-9:
                out["trim_candidates"][m["ticker"]] = m0
                pm = prev_trim.get(m["ticker"])
                if pm is not None and abs(float(pm) - m0) < 1e-9:
                    out["down"][m["ticker"]] = xt               # over its target on two reads at this size
                else:
                    out["down_next"].append(m["ticker"])
                continue
            out["keep"] += 1
            continue
        x, m0 = m.get("x_aim"), m["m0"] or 1.0
        if x is not None:
            if x > m0 + 1e-9:
                out["up"][m["ticker"]] = x
            else:
                out["keep"] += 1
            continue
        if m["proj_max"] >= 1.0:
            if a.max_mult > m0 + 1e-9:
                out["up"][m["ticker"]] = a.max_mult      # reaches $1, not the aim: as far as the cap goes
            elif reach(m):
                # at the cap, short of the aim: the multiple has nothing left -- the reach
                out["reach"][m["ticker"]] = f"at the {m0:g}x cap, short of the ${a.aim:.2f} aim"
            else:
                out["at_max"] += 1
            continue
        if reach(m):
            # under $1 even at the cap: the reach before an off (the next reads judge it with it)
            out["reach"][m["ticker"]] = f"under $1 even at {a.max_mult:g}x (${m['proj_max']:.2f})"
            continue
        if m["proj"] >= 1.0 - a.keep_within:
            out["borderline"] += 1                      # inside the noise: keeps its banked share
            continue
        if rescue > a.max_mult:
            # RESCUE (the module docstring): under $1 even at the cap -- sized up to what the aim
            # needs (up to rescue_mult), never turned off
            xr, _p = needed_mult({"share": m.get("share"), "pool": m.get("pool"), "uptime": m.get("uptime")},
                                 m["banked"], m["hrs"], m0, a.aim, rescue, getattr(a, "real", 0.65))
            xr = rescue if xr is None else xr
            if xr > m0 + 1e-9:
                out["up"][m["ticker"]] = xr
                out["rescue"][m["ticker"]] = xr
            else:
                out["skipped"][f"under $1 at the {rescue:g}x rescue cap: kept on"] += 1
            continue
        if a.no_off:
            out["skipped"]["can't reach $1 (--no-off)"] += 1
            continue
        out["candidates"].append(m["ticker"])
        (out["off"] if m["ticker"] in prev_off else out["off_next"]).append(m["ticker"])
    return out


def wave_trim_on(name: str) -> bool:
    """The wave's floor "trim" switch (`set NAME floor_trim on|off`); off when unreadable."""
    try:
        w = pw.load()["waves"].get(name) or {}
    except (OSError, ValueError, KeyError, TypeError):
        return False
    fl = w.get("floor") if isinstance(w.get("floor"), dict) else {}
    return bool(fl.get("trim"))


def apply_trims(name: str, res: dict, plan: dict, cur: dict, trim_on: bool) -> tuple:
    """TRIM into `cur` (the multiples, in place): plan["down"]'s lower multiples, each one's
    earlier multiple kept in trim_NAME.json; that multiple comes back when the trim is off,
    when the market's period changed (its stop / period_start: a relight) or it left the
    list; a record a size-up reached is dropped; an off (0) stays off. Returns (trimmed,
    given back)."""
    tp = trim_state_path(name)
    try:
        with open(tp, encoding="utf-8") as fh:
            rec = {str(k): dict(v) for k, v in (json.load(fh) or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        rec = {}
    if not rec and not (trim_on and plan.get("down")):
        return 0, 0
    live = {m["ticker"]: m for m in res.get("markets") or []}
    n_down = n_back = 0
    for t, r in list(rec.items()):
        m, c, f = live.get(t), cur.get(t, 1.0), float(r.get("from") or 1.0)
        if c == 0:
            del rec[t]                                  # off: stays off (its pre_off keeps the sizes)
            continue
        moved = m is None or m.get("stop") != r.get("stop") or m.get("period_start") != r.get("period_start")
        if not trim_on or moved:
            if c < f - 1e-9:
                cur[t] = f
                n_back += 1
            del rec[t]
        elif c >= f - 1e-9:
            del rec[t]                                  # a size-up reached it
    if trim_on:
        for t, x in (plan.get("down") or {}).items():
            c = cur.get(t, 1.0)
            if c == 0 or x >= c - 1e-9:
                continue
            m, r = live.get(t) or {}, rec.get(t)
            rec[t] = {"from": float(r["from"]) if r else c, "to": x, "at": res.get("at"),
                      "stop": m.get("stop"), "period_start": m.get("period_start")}
            cur[t] = x
            n_down += 1
    os.makedirs(os.path.dirname(tp), exist_ok=True)
    with open(tp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=0, sort_keys=True)
    replace_retry(tp + ".tmp", tp)
    return n_down, n_back


def apply_reach(name: str, res: dict, plan: dict, cur: dict, reach_to: float, reach_lo) -> tuple:
    """TIER REACH into tier_NAME.json (the tune's --tier-file) and `cur` (the multiples, in
    place): plan["reach"]'s markets get a record; plan["reach_restore"]'s come back from 0 at
    their multiple with one. A record goes when the reach is off (reach_to 0: every one),
    when its market's period changed (its stop / period_start: a relight) or it left the
    list; one whose market went off again stays, so it isn't brought back twice. The file's
    "to" is the reach the tune applies now. Returns (given, restored, dropped)."""
    tp = tier_state_path(name)
    rec = load_reach(name)
    if not rec and not os.path.exists(tp) and not (reach_to and (plan.get("reach") or plan.get("reach_restore"))):
        return 0, 0, 0
    live = {m["ticker"]: m for m in res.get("markets") or []}
    n_drop = 0
    for t, r in list(rec.items()):
        m = live.get(t)
        moved = m is None or m.get("stop") != r.get("stop") or m.get("period_start") != r.get("period_start")
        if not reach_to or moved:
            del rec[t]
            n_drop += 1
    n_give = n_rest = 0

    def record(t: str, why: str) -> dict:
        m = live.get(t) or {}
        return {"at": res.get("at"), "why": why, "sides": reach_sides(m.get("costs"), reach_lo or 0.0, reach_to),
                "stop": m.get("stop"), "period_start": m.get("period_start")}
    if reach_to:
        for t, why in (plan.get("reach") or {}).items():
            if t in rec or cur.get(t, 1.0) == 0:
                continue
            rec[t] = record(t, why)
            n_give += 1
        for t, x in (plan.get("reach_restore") or {}).items():
            if t in rec or cur.get(t, 1.0) != 0:
                continue
            cur[t] = x
            rec[t] = dict(record(t, "back from off with the reach"), restored=x)
            n_rest += 1
    os.makedirs(os.path.dirname(tp), exist_ok=True)
    with open(tp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump({"to": reach_to, "markets": rec}, fh, indent=0, sort_keys=True)
    replace_retry(tp + ".tmp", tp)
    return n_give, n_rest, n_drop


def apply_book(name: str, res: dict, plan: dict, cur: dict) -> int:
    """BOOK RE-CHECK into `cur` (the multiples, in place): plan["book_restore"]'s markets still at
    0 come back at their pre-off multiple, each counted in book_NAME.json with the book read that
    brought it back (a record of another period, or of a market no longer listed, is dropped).
    Returns how many came back."""
    rec = load_book_state(name)
    live = {m["ticker"]: m for m in res.get("markets") or []}
    keep = book_restores(rec, res)
    rec = {t: r for t, r in rec.items() if t in keep}
    n = 0
    for t, x in (plan.get("book_restore") or {}).items():
        if cur.get(t, 1.0) != 0:
            continue
        m = live.get(t) or {}
        r = rec.get(t) or {"n": 0, "at": []}
        cur[t] = float(x)
        rec[t] = {"n": int(r.get("n") or 0) + 1, "at": list(r.get("at") or []) + [res.get("at")],
                  "stop": m.get("stop"), "period_start": m.get("period_start"), "x": float(x),
                  "last": m.get("book")}
        n += 1
    if n or rec or os.path.exists(book_state_path(name)):
        bp = book_state_path(name)
        os.makedirs(os.path.dirname(bp), exist_ok=True)
        with open(bp + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=0, sort_keys=True)
        replace_retry(bp + ".tmp", bp)
    return n


def cmd_resize(a) -> int:
    now = datetime.now(timezone.utc)
    payout_floor.load()                     # Kalshi's $0.01 minimum, once its date is set
    res = measure(a.name, a, now=now)
    print_pace(res)
    low = res.get("since_restart_min") is not None and res["since_restart_min"] < READ_LOW_MIN
    stale = res["dash_age_min"] is None or res["dash_age_min"] > DASH_STALE_MIN
    sp = resize_state_path(a.name)
    try:
        with open(sp, encoding="utf-8") as fh:
            prev = json.load(fh)
    except (OSError, ValueError):
        prev = {}
    if getattr(a, "trim", None) is None:
        a.trim = wave_trim_on(a.name)
    if getattr(a, "reach_to", None) is None:
        a.reach_to, a.reach_lo = wave_reach(a.name)
    a.reach_granted = set(load_reach(a.name))
    try:
        bsum = book_check(res, now)                          # BOOK RE-CHECK (the constants)
    except Exception as ex:  # noqa: BLE001  (the pass goes on as before it existed)
        print(f"  ! book re-check failed ({type(ex).__name__}: {ex}): off markets stay off this read")
        bsum = {"cands": 0, "read": 0, "failed": 0, "no_program": 0, "skipped": None}
    a.book_restored = book_restores(load_book_state(a.name), res)
    plan = plan_resize(res, prev, a, now)
    print(f"\nresize plan (aim ${a.aim:.2f}, up to {a.max_mult:g}x, {a.real:.0%} of the modelled gain): "
          f"{len(plan['up'])} up, {len(plan['off'])} off now (under $1 at {a.max_mult:g}x on two reads), "
          f"{len(plan['off_next'])} off at the next read if still short, {plan['keep']} keep, "
          f"{plan['borderline']} borderline kept, {plan['at_max']} already at the cap; skipped "
          f"{dict(plan['skipped'])}; previous read {plan['prev_gap_min']} min ago")
    if plan["rescue"]:
        print(f"  rescue (under $1 even at {a.max_mult:g}x: sized up instead of off, up to "
              f"{min(FLOOR_MAX_MULT, float(getattr(a, 'rescue_mult', 0) or 0)):g}x): {len(plan['rescue'])} -- "
              + ", ".join(f"{k:g}x {v}" for k, v in sorted(collections.Counter(
                  round(x, 2) for x in plan["rescue"].values()).items())))
    if a.trim:
        print(f"  trim (${TRIM_TO * a.aim:.2f} and {TRIM_MIN_SHARE:.2%} share, whole loss counted): "
              f"{len(plan['down'])} down now (over it on two reads at the same size), "
              f"{len(plan['down_next'])} down at the next read if still over")
    if a.reach_to:
        print(f"  tier reach to {a.reach_to:g}c (a side past the {a.reach_lo:g}c tier, where the multiple can't "
              f"reach the aim): {len(plan['reach'])} given, {len(plan['reach_restore'])} back from off at 1x; "
              f"{len(a.reach_granted)} held one already")
    if bsum["cands"] or plan["book_spent"] or bsum["skipped"]:
        live_ = {m["ticker"]: m for m in res["markets"]}
        print(f"  book re-check (off markets on their live book: each side at its reference, out past its "
              f"limit; its come-back size a side): {bsum['cands']} off, {bsum['read']} read"
              + (f", {bsum['failed']} failed" if bsum["failed"] else "")
              + (f", {bsum['no_program']} with no program" if bsum["no_program"] else "")
              + (f", {bsum['aside']} stood aside by the bot's live fair" if bsum.get("aside") else "")
              + (f" -- {bsum['skipped']}" if bsum["skipped"] else "")
              + f"; {len(plan['book_candidates'])} at ${a.aim:.2f}+ ({len(plan['book_restore'])} back on now, "
              f"the rest at the next read if still there)"
              + (f"; {len(plan['book_spent'])} clear it but came back {BOOK_RESTORE_MAX}x this period: stay off"
                 if plan["book_spent"] else ""))
        for t in plan["book_candidates"]:
            bk = live_[t]["book"]
            print(f"    {t}: book {bk['book']}, limits {bk['limits'][0]}/{bk['limits'][1]}"
                  + (" (the bot's live fair)" if bk.get("fair") == "live" else "")
                  + "".join(f"{', bid ' if k_ == 'bid' else ' / ask '}"
                            + (f"{bk[k_][0]}c x{bk[k_][1]:g}" if bk[k_][0] is not None else "out")
                            for k_ in ("bid", "ask"))
                  + f" -> {bk['share']:.2%} of "
                  f"${bk['pool']:g}/day, ${bk['proj']:.2f} by the stop"
                  + (f"; back at x{plan['book_restore'][t]:g}" if t in plan["book_restore"] else ""))
    by = collections.Counter(round(x, 2) for x in plan["up"].values())
    if by:
        print("  new multiples: " + ", ".join(f"{k:g}x {v}" for k, v in sorted(by.items())))
    # the read is recorded for the two-read rule even on a dry run (a read is a read)
    if not low or a.force:
        with open(sp + ".tmp", "w", encoding="utf-8") as fh:
            json.dump({"at": res["at"], "off_candidates": plan["candidates"],
                       "trim_candidates": plan["trim_candidates"], "book_candidates": plan["book_candidates"],
                       "applied": bool(a.apply)}, fh, indent=1)
        replace_retry(sp + ".tmp", sp)
    if not a.apply:
        print("dry run: nothing written (--apply writes the multiples file and runs the wave: pre-approved on a "
              "type B wave with a live fair, else Jack's word)")
        return 0
    if (low or stale) and not a.force:
        print(f"NOT APPLIED: {'a restart ' + str(res['since_restart_min']) + ' min ago' if low else ''}"
              f"{' and ' if low and stale else ''}{'a stale dashboard read' if stale else ''} -- reads run low; "
              f"re-run later or pass --force")
        return 1
    mp = size_mult_path(a.name)
    try:
        with open(mp, encoding="utf-8") as fh:
            cur = {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
    except (OSError, ValueError):
        cur = {}
    n_up = n_off = 0
    for t, x in plan["up"].items():
        if cur.get(t, 1.0) != 0 and x > cur.get(t, 1.0) + 1e-9:     # never lowers; an off stays off
            cur[t] = x
            n_up += 1
    for t in plan["off"]:
        if cur.get(t, 1.0) != 0:
            cur[t] = 0
            n_off += 1
    n_down, n_back = apply_trims(a.name, res, plan, cur, bool(a.trim))
    n_reach, n_rest, n_rdrop = apply_reach(a.name, res, plan, cur, float(a.reach_to or 0), a.reach_lo)
    n_book = apply_book(a.name, res, plan, cur)
    os.makedirs(os.path.dirname(mp), exist_ok=True)
    with open(mp + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(cur, fh, indent=0, sort_keys=True)
    replace_retry(mp + ".tmp", mp)
    print(f"WROTE {mp}: {n_up} up, {n_off} off, {n_down} trimmed, {n_back} trim(s) given back "
          f"({sum(1 for v in cur.values() if v > 0)} sized, {sum(1 for v in cur.values() if v == 0)} off in the file)"
          + (f"; tier reach: {n_reach} given, {n_rest} back from off, {n_rdrop} dropped"
             if a.reach_to or n_rdrop else "")
          + (f"; book re-check: {n_book} back on" if n_book else ""))
    if getattr(a, "no_run", False):
        # pass_resize: the 15-min pass holds this wave's lock and tunes it next, so no setarg
        # (it would wait on that lock) and no second run
        print("    (this pass's tune applies them)")
        return 0
    w = pw.load()["waves"][a.name]
    if mp not in pw._vals(w.get("tune") or [], "--size-mult-file"):
        r = subprocess.run([pw.PY, os.path.join(pw.HERE, "pvd_waves.py"), "setarg", a.name, "size-mult-file", mp],
                           cwd=pw.HERE, capture_output=True, text=True)
        print((r.stdout + r.stderr).strip()[:300])
    r = subprocess.run([pw.PY, os.path.join(pw.HERE, "pvd_waves.py"), "run", "--only", a.name, "--write"],
                       cwd=pw.HERE, capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("\n".join(ln for ln in (r.stdout + r.stderr).splitlines() if "WROTE" in ln or "skipped" in ln
                    or "waiting" in ln)[-600:])
    print("the sizes land over the next cycles (amend cap, a +25% step waits for its ~25-min re-placement); "
          "re-run `pace` after they rest")
    return 0


FLOOR_MAX_MULT = 5.0       # never above 5x (Jack 2026-11-14: "go up to 5x every market")


# THE BOT'S OWN LIVE FAIRS (Jack 2026-11-15: "build these to generalize into the market-wave
# skill"): a wave whose fair lives in the bot, not in a fair file -- the crypto wave's
# (crypto_event_fair) -- counts as live while one of these status files lists its series'
# strikes and was written within BOT_FAIR_FRESH_MIN.
BOT_FAIRS = ("crypto_event_fair.json", "fx_event_fair.json")     # in the bot's status dir
BOT_FAIR_FRESH_MIN = 5.0


def _bot_fair_live(w: dict, now: datetime) -> "str | None":
    """None when the bot prices the wave's series live (BOT_FAIRS), else why not."""
    mine = set(pw.all_series(w))
    for fn in BOT_FAIRS:
        try:
            with open(os.path.join(os.path.dirname(pw.LIST), fn), encoding="utf-8") as fh:
                d = json.load(fh) or {}
        except (OSError, ValueError):
            continue
        if not mine & {str(t).split("-")[0] for t in (d.get("markets") or {})}:
            continue
        age = now.timestamp() - float(d.get("checked_ts") or 0.0)
        return None if age <= BOT_FAIR_FRESH_MIN * 60 else f"the bot's {fn} is {age / 60:.0f} min old"
    return "no --fair-file in its tune, and the bot prices none of its series live"


def _fair_live(w: dict, now: datetime) -> "str | None":
    """None when the wave has a live fair -- its --fair-file fresh (its valid_until ahead),
    or with no fair file the bot's own live fair for its series (_bot_fair_live) -- else why
    not."""
    ff = pw._vals(w.get("tune") or [], "--fair-file")
    if not ff:
        return _bot_fair_live(w, now)
    try:
        with open(ff[-1], encoding="utf-8") as fh:
            vu = _ts((json.load(fh) or {}).get("valid_until"))
    except (OSError, ValueError) as e:
        return f"fair file unreadable ({e.__class__.__name__})"
    if vu is None or vu <= now.timestamp():
        return "fair file stale"
    return None


def pass_resize(name: str, w: dict, now: "datetime | None" = None) -> int:
    """THE $1-FLOOR CHECK IN EVERY 15-MIN PASS, for a wave with "floor_auto": true (Jack
    2026-11-14 on w1113-fxmetals: "Yes, every 15 min", to "Run this two-read check
    automatically in the wave's 15-minute pass until the stop?"). = `resize NAME --apply`
    with the defaults, minus its own setarg and wave run: the pass calls this right before
    the wave's tune, which reads the multiples file. Two reads as by hand: a market goes off
    only when the previous read, 5-90 min earlier (the last pass), judged it the same way.
    Skips -- and changes nothing -- unless the wave's tune has --size-mult-file and a fresh
    --fair-file (the floor protocol needs a live fair); cmd_resize itself skips within 15
    min of a bot restart and on a stale dashboard read. Never above 5x; an off stays off.
    With the wave's floor "trim" on, a market over its target comes down to it (TRIM in the
    module docstring); with it off, the trims it made are given back. With its floor
    "tier_to" set (and --tier-file in its tune), a market the multiple can't take to the aim
    gets the last cheap tier out to tier_to c (TIER REACH)."""
    now = now or datetime.now(timezone.utc)
    tune = w.get("tune") or []
    if not pw._vals(tune, "--size-mult-file"):
        print("    skipped: no --size-mult-file in its tune (`set NAME floor_auto on` adds it)")
        return 0
    why = _fair_live(w, now)
    if why:
        print(f"    skipped: {why} (the floor protocol needs a live fair)")
        return 0
    fl = w.get("floor") if isinstance(w.get("floor"), dict) else {}
    reach_to, reach_lo = reach_of(w)
    a = argparse.Namespace(name=name, aim=float(fl.get("aim", 1.20)),
                           max_mult=min(FLOOR_MAX_MULT, float(fl.get("max_mult", FLOOR_MAX_MULT))),
                           real=0.65, window_min=60.0, keep_within=0.05, no_off=False, json=None,
                           apply=True, force=False, no_run=True, trim=bool(fl.get("trim")),
                           rescue_mult=min(FLOOR_MAX_MULT, float(fl.get("rescue_mult") or 0)),
                           reach_to=reach_to, reach_lo=reach_lo)
    return cmd_resize(a)


# ---------------------------------------------------------------------------
# WHYDARK
# ---------------------------------------------------------------------------
LOG_TAIL_BYTES = 12_000_000
LOG_WINDOW_MIN = 30.0
_RX_PVD = re.compile(r"\] pvd guard (\S+): ((?:bid|ask)(?:/(?:bid|ask))?) out \(([^)]*)\)")
_RX_PVD_CLEAR = re.compile(r"\] pvd guard (\S+): clear")
_RX_LONE = re.compile(r"\] lone-ref guard(?: \(([^)]*)\))? (\S+) (bid|ask): (.*)$")
_RX_CRYPTO = re.compile(r"\] crypto-event stand-aside (\S+): (.*)$")
_RX_CRYPTO_RES = re.compile(r"\] crypto-event resume (\S+)")
_RX_FX = re.compile(r"\] fx-event stand-aside (\S+): (.*)$")
_RX_FX_RES = re.compile(r"\] fx-event resume (\S+)")


def log_side_reasons(tickers, now: datetime) -> dict:
    """{(ticker, side): reason} from the newest bot log's last LOG_WINDOW_MIN; a later
    "clear" / "resume" line drops it."""
    want = set(tickers)
    logs = sorted(pw.glob.glob(os.path.join(pw.INC, "incentive-mm-20*.log")), key=os.path.getmtime)
    out: dict = {}
    if not logs:
        return out
    cut = (now - timedelta(minutes=LOG_WINDOW_MIN)).strftime("%Y-%m-%d %H:%M:%S")
    for ln in pw._tail_lines(logs[-1], LOG_TAIL_BYTES):
        if ln[:19] < cut:
            continue
        m = _RX_PVD.search(ln)
        if m and m.group(1) in want:
            for sd in m.group(2).split("/"):
                out[(m.group(1), sd)] = f"wave limits keep it out ({m.group(3)[:80]})"
            continue
        m = _RX_PVD_CLEAR.search(ln)
        if m and m.group(1) in want:
            out.pop((m.group(1), "bid"), None)
            out.pop((m.group(1), "ask"), None)
            continue
        m = _RX_LONE.search(ln)
        if m and m.group(2) in want:
            k = (m.group(2), m.group(3))
            txt = m.group(4)
            if txt.strip() == "clear":
                out.pop(k, None)
            elif "would stand aside" not in txt:
                out[k] = "lone-ref guard: its reference is a lone thin top (stands aside while it lasts)"
            continue
        m = _RX_CRYPTO.search(ln)
        if m and m.group(1) in want:
            for sd in ("bid", "ask"):
                out[(m.group(1), sd)] = f"crypto fair stands it aside ({m.group(2)[:70]})"
            continue
        m = _RX_CRYPTO_RES.search(ln)
        if m and m.group(1) in want:
            out.pop((m.group(1), "bid"), None)
            out.pop((m.group(1), "ask"), None)
            continue
        m = _RX_FX.search(ln)
        if m and m.group(1) in want:
            for sd in ("bid", "ask"):
                out[(m.group(1), sd)] = f"FX fair stands it aside ({m.group(2)[:70]})"
            continue
        m = _RX_FX_RES.search(ln)
        if m and m.group(1) in want:
            out.pop((m.group(1), "bid"), None)
            out.pop((m.group(1), "ask"), None)
    return out


def latest_cycle(tickers, now: datetime) -> dict:
    rows = cycle_rows(tickers, (now - timedelta(minutes=20)).timestamp(), now)
    return {t: r[-1] for t, r in rows.items() if r}


def market_books(tickers) -> dict:
    out: dict = {}
    tickers = list(tickers)
    if not tickers:
        return out
    try:
        sys.path.insert(0, pw.HERE)
        from kalshi_reads import kalshi_get_all
        for i in range(0, len(tickers), 50):
            chunk = tickers[i:i + 50]
            for m in kalshi_get_all("/markets", {"tickers": ",".join(chunk), "limit": len(chunk)},
                                    items_key="markets", max_pages=2):
                if m.get("ticker"):
                    out[m["ticker"]] = m
    except Exception as ex:  # noqa: BLE001
        print(f"! market read failed ({ex}); book reasons skipped", file=sys.stderr)
    return out


def _c(x):
    try:
        return round(float(x) * 100, 2) if x not in (None, "") else None
    except (TypeError, ValueError):
        return None


def under_unwind_line(pos: float, avg, line) -> bool:
    """Is a held market's position known to have cost no more than the bot's wave unwind line
    (incentive_mm.wave_over_unwind_line, WAVE_UNWIND_MIN_USD: $250 since 2027-01-01)? It quotes
    both sides then, so "held" does not explain a dark side. False when either is not known."""
    try:
        avg, line = float(avg), float(line)
    except (TypeError, ValueError):
        return False
    if line <= 0 or not 0.0 < avg < 100.0:
        return False
    return abs(pos) * (avg if pos > 0 else 100.0 - avg) / 100.0 <= line + 1e-9


def unwind_line_usd() -> float:
    """The launcher's IMM_WAVE_UNWIND_MIN_USD, else the bot's default."""
    try:
        return max(0.0, float(pw.launcher_env().get("IMM_WAVE_UNWIND_MIN_USD", "") or 250.0))
    except Exception:  # noqa: BLE001 -- a label's input: the default
        return 250.0


def side_reason(t: str, sd: str, e: dict, ctx: dict) -> "tuple[str, str]":
    """(reason, kind) for side `sd` of listed market `t` not resting. kind: off / closed /
    held / hold / selection / guard / log / limit / queue / sized0 / unexplained."""
    wave_off = ctx.get("wave_off")
    if wave_off:
        return wave_off, "off"
    off = pw.dark_off_reason(e, None, {"waves": {}})
    if off:
        return off, "off"
    if e.get(f"{sd}_size") == 0:
        why = "pinned 0" if str(e.get("pinned", "")).startswith(tuple("0123456789")) else "sized 0"
        return (f"{sd} sized 0 on purpose ({why}: a side cap, the twin block, a 0 multiple or a pin 0; only a "
                f"closing order may rest)"), "off"
    st = (ctx["books"].get(t) or {}).get("status")
    if st and str(st).lower() not in ("active", "open"):
        return f"closed on Kalshi ({st}): nothing to quote", "closed"
    pos = float(ctx["pos"].get(t, 0.0) or 0.0)
    if abs(pos) >= 1:
        adding = (pos > 0 and sd == "bid") or (pos < 0 and sd == "ask")
        if adding and not under_unwind_line(pos, (ctx.get("avg") or {}).get(t), ctx.get("unwind_usd")):
            return f"held {pos:+,.0f}: only the closing side rests (the wave unwind)", "held"
        if not adding:
            return (f"held {pos:+,.0f}: the closing order isn't resting (clamp / no-lead bound, or a 1-4 lot)"), "held"
    hold = pw.hold_for(t, ctx["holds"])
    if hold:
        return f"the bot's {hold[0]} hold (a breaker / halt; re-quotes when it ends)", "hold"
    dec = ctx["sel"].get(t)
    if dec and dec != "selected":
        return pw.SELECTION_WHY.get(dec, f"selection: {dec}"), "selection"
    g = ctx["guards"].get(t)
    if g:
        return pw.GUARD_WHY.get(g, f"the bot's {g} guard"), "guard"
    lr = ctx["log"].get((t, sd))
    if lr:
        return lr, "log"
    mk = ctx["books"].get(t) or {}
    yb, ya = _c(mk.get("yes_bid_dollars")), _c(mk.get("yes_ask_dollars"))
    try:
        bmax, amin = float(e.get("bid_max")), float(e.get("ask_min"))
    except (TypeError, ValueError):
        bmax = amin = None
    note = "the fair clamp" if e.get("fair_clamp") else "the capped re-anchor" if e.get("anchor_capped") \
        else "its limits"
    if sd == "bid" and bmax is not None and yb is not None and yb > bmax:
        return f"the best bid {yb:g}c is above its limit {bmax:g}c ({note}): it would lead the book", "limit"
    if sd == "ask" and amin is not None and ya is not None and 0 < ya < amin:
        return f"the best ask {ya:g}c is below its limit {amin:g}c ({note}): it would lead the book", "limit"
    cy = ctx["cycle"].get(t)
    if cy:
        wantn, own = (cy["wb"], cy["b"]) if sd == "bid" else (cy["wa"], cy["a"])
        if wantn > 0 and own <= 0:
            return "wanted, waiting in the placement queue (the cycle's placement cap)", "queue"
        if wantn <= 0:
            return "the bot sizes it 0 this cycle (full-earn cut, position room, caps or a rung guard)", "sized0"
    if dec == "selected" or dec is None:
        return "selected, nothing on record (just placed / just cancelled?)", "unexplained"
    return "unexplained", "unexplained"


def whydark_scan(names, now: "datetime | None" = None, ctx_over: "dict | None" = None) -> dict:
    now = now or datetime.now(timezone.utc)
    reg = pw.load()
    with open(pw.LIST, encoding="utf-8") as fh:
        L = json.load(fh).get("markets") or {}
    listed: dict = {}
    wave_of: dict = {}
    off_wave: dict = {}
    for n in names:
        w = reg["waves"].get(n)
        if not w:
            raise SystemExit(f"no wave {n}")
        for t, e in wave_tickers(n, w, L, now).items():
            listed[t] = e
            wave_of[t] = n
            if not w.get("enabled", True):
                off_wave[t] = f"its wave {n} is off"
    ctx = dict(ctx_over or {})
    if "resting" not in ctx:
        sys.path.insert(0, pw.HERE)
        from kalshi_reads import kalshi_get_all
        resting: dict = {}
        for o in kalshi_get_all("/portfolio/orders", {"status": "resting", "limit": 1000}, items_key="orders"):
            if o.get("ticker") in listed and float(o.get("remaining_count_fp") or o.get("remaining_count") or 0) >= 1:
                resting.setdefault(o["ticker"], set()).add(pw._order_side(o))
        ctx["resting"] = resting
    missing = [t for t in listed if len(ctx["resting"].get(t) or ()) < 2]
    if "pos" not in ctx or "holds" not in ctx:
        try:
            with open(pw.STATE_FILE, encoding="utf-8") as fh:
                st = json.load(fh) or {}
        except (OSError, ValueError):
            st = {}
        ctx.setdefault("pos", st.get("own_pos") or {})
        ctx.setdefault("avg", st.get("own_avg") or {})
        ctx.setdefault("unwind_usd", unwind_line_usd())
        ctx.setdefault("holds", pw.active_holds(st, now.timestamp()))
    ctx.setdefault("sel", pw.latest_selection(missing, now) if missing else {})
    ctx.setdefault("guards", pw.latest_guard(missing, now) if missing else {})
    ctx.setdefault("log", log_side_reasons(missing, now) if missing else {})
    ctx.setdefault("books", market_books(missing) if missing else {})
    ctx.setdefault("cycle", latest_cycle(missing, now) if missing else {})
    res = {"at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "waves": list(names), "listed": len(listed), "two_sided": 0,
           "one_sided": 0, "dark": 0, "by_reason": {}, "by_kind": {}, "by_series": {}, "rows": []}
    by_reason, by_kind = collections.Counter(), collections.Counter()
    by_series: dict = collections.defaultdict(collections.Counter)
    for t, e in sorted(listed.items()):
        sides = ctx["resting"].get(t) or set()
        res["two_sided" if len(sides) == 2 else "one_sided" if sides else "dark"] += 1
        for sd in ("bid", "ask"):
            if sd in sides:
                continue
            c2 = dict(ctx, wave_off=off_wave.get(t))
            why, kind = side_reason(t, sd, e, c2)
            by_reason[why if kind not in ("limit", "log", "held") else _generic(why, kind)] += 1
            by_kind[kind] += 1
            by_series[t.split("-")[0]][kind] += 1
            res["rows"].append({"ticker": t, "side": sd, "wave": wave_of[t], "reason": why, "kind": kind})
    res["by_reason"] = dict(by_reason.most_common())
    res["by_kind"] = dict(by_kind.most_common())
    res["by_series"] = {s: dict(c.most_common()) for s, c in sorted(by_series.items())}
    return res


def _generic(why: str, kind: str) -> str:
    if kind == "limit":
        return "the book is past the side's limit (" + ("fair clamp" if "fair clamp" in why else
                                                        "capped re-anchor" if "re-anchor" in why else "limits") + ")"
    if kind == "held":
        return why.split(":", 1)[1].strip() if ":" in why else why
    if kind == "log":
        return why.split(" (")[0]
    return why


def cmd_whydark(a) -> int:
    reg = pw.load()
    names = [n for n, w in reg["waves"].items() if w.get("enabled", True)] if a.name in (None, "all") else [a.name]
    res = whydark_scan(names)
    n_sides = sum(res["by_kind"].values())
    print(f"whydark {res['at']} ({', '.join(names)}): {res['listed']} listed live, {res['two_sided']} two-sided, "
          f"{res['one_sided']} one-sided, {res['dark']} dark; {n_sides} sides not resting")
    for why, n in res["by_reason"].items():
        print(f"  {n:6}  {why}")
    print("  by series (kind: sides):")
    for s, c in res["by_series"].items():
        print(f"    {s:22} " + ", ".join(f"{k} {v}" for k, v in c.items()))
    ex = collections.defaultdict(list)
    for r in res["rows"]:
        if len(ex[r["kind"]]) < 2:
            ex[r["kind"]].append(f"{r['ticker']} {r['side']}: {r['reason']}")
    for k, xs in ex.items():
        for x in xs:
            print(f"    e.g. [{k}] {x}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
    return 0
