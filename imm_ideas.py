#!/usr/bin/env python3
"""Trading ideas from the data, for the IMM daily review (deterministic,
read-only on the bot; nothing here imports incentive_mm).

Jack 2026-11-27: "IMM review should investigate and bring trading ideas like
the 'mlb overnight' one based on looking at the data".

The MLB nights pilot (d032033, 11/26) is the pattern: a paying pool the bot
skips on purpose (news moves it), whose public tape shows the news landing
outside one window of the day, quoted in that window only, at x3, under tight
stops. Night 1 made +$16.58 (rewards modelled, trading measured). This module
looks for the same move every day and scores each candidate honestly:

  POOL     paying series the bot does not quote: the dashboard's unquoted
           scan (api_unquoted.pkl: x1 / x3 $/day, the markets clearing the
           $1.10 bar all day, the program end) and the gap scan's
           blocklisted rows (api_gaps.pkl: x1 only; x3 taken as 2.5x, the
           scan's usual ratio). The night family's members are quoted
           already (the bot's run config): left out.
  FLOOR    Kalshi pays a market's period only once it accrues $1 (the bar is
           $1.10). A window counts only the hours of it left before the
           program ends, and only for markets that reach the bar in them --
           the 11/27 lesson: the night test checked the floor for all-day
           quoting, overstated 17 series about 4x, and the bot itself sat 9
           of them out. Per-market rates are not kept, so the average bar
           market stands for them (x3 / x3_bar a day). On the 17 night series
           of 11/27 that matched the bot's own decision 16 times; skew can
           still fool it either way, and the bot's floor check decides at
           quote time.
  TAPE     Kalshi's public trades and hourly candles over TAPE_DAYS: every
           trade's maker marked at +1h / +24h / settlement (else the last
           mid), and a jump clock (15c+ moves between hourly mids) by ET hour
           -- tape_open.py's method (report_tools/night_tape_2026-11-27). A
           few series a run within READ_BUDGET reads, the best prize first,
           kept in daily_review/moat/ideas/tape/<series>.json for
           TAPE_MAX_AGE_DAYS: the tape library grows every day.
  THE BAR  Jack 2026-11-27, "be more permissive when evaluating. ok for night
           makers to still lose as long as rewards are better, books are
           quiet". Per ET block (BLOCKS):
             rewards  floor-checked rewards >= MIN_REWARD a window, and the
                      net > 0 with the trading at the WORSE of the +24h and
                      settlement marks less the bot's BOT_WORSE_C handicap, at
                      FILL_SHARE of its modelled share of the fills (the 11/26
                      bot-vs-tape measurement); a DAY block's net is also the
                      worse of that and rewards x (1 - its family's measured
                      trading tax), and it ranks on it (R-261202-05, 12/08);
             quiet    the window's 15c+ jumps <= QUIET_ABS per 1,000
                      market-hours and no more than the rest of the day's, or
                      <= QUIET_REL of the rest's (R-261201-12, 12/08: before,
                      either bound alone);
             live     a window left before the program ends;
             data     >= MIN_CONTRACTS window contracts in the tape.
           The trading uses the WORST of the +24h mark, the end mark and the
           settled markets' own settlement mark: an open market's end mark is
           its latest mid, which misses what the settlement brings.
  STATS    p = the bootstrap share (resampling events) of nets <= 0; q =
           Benjamini-Hochberg over every block tested in the run. Fewer than
           3 events: no p (THIN), offered only as a pilot to learn.
  VETOES   a pass is not offered when we quoted the series OWN_VETO_DAYS+
           days and it lost (the day archive: MEASURED beats the model), or
           when the unquoted scan passes it because a live feed settles it
           (the feed's watchers price it first; the tape's average maker
           does not show that). A 00-07 ET block reads NIGHT evidence only
           (Jack 2026-12-06): its veto is our own record inside those hours
           (own_block_history: modelled rewards by hour, fills marked to
           date) over OWN_VETO_DAYS+ nights; the all-day record rides along
           as "own_all_day" and the live-feed call is not read. The scan's ADD calls go to "enroll" (all day,
           the review's missed-markets step), not to a window. Since 12/07
           (R-261129-06) also any block of a series the bot is being picked
           off on in our own book: a pick-off row in the toxic-halts sink in
           the last 3 ET days, or our fills' 5-minute mark-out over 7 ET days
           at -5c or worse (own_pickoffs; a night block counts its own hours
           only; IMM_IDEAS_PICKOFF_VETO=0 turns it off).
  STOPS    every block says what stopped its series, if anything (R-261127-06:
           on 11/27 six of ten passes were CPI, stopped by Jack on 11/11):
           blocked or frozen in the bot (the gap scan's verdict), the bot's
           default block pattern that takes the name (incentive_mm.py read as
           text), and the newest commit that names it -- else that pattern's
           word -- quoting Jack with a stop word. A stopped block is still
           offered, after the clean ones: a re-open question, never news.
           Since 12/03 also the bot's scan exclusion list, the live-source
           keyword its settlement source names, and the bot's own comment
           notes on the series (bot_rejections: DDR5's 9/02 rejection lived
           only in a code note, so the 12/02 review offered it as undecided).
A pass in the 00-07 ET block needs no code: the series joins the night family
(IMM_ASTEST_MLB_SERIES in run_incentive_mm.ps1), and a blocked or stopped one
too: the bot's NIGHT_OPEN (2026-12-06) lets a live member stand outside its day
blocks, so a stop line is information for Jack's call, not a bar. Another block needs a new
quote-window family in incentive_mm.py.
THE NIGHTS FIXES (Jack 2026-12-09: "Yes, build them"). The 12/08 review offered no nights
idea and the scan has never sized a member:
  * a night pass stays a night idea whatever the all-day call: three night passes on series
    the scan calls ADD all day were routed to "enroll" and never shown (KXISRAELCONFDATE
    +$7.22 a night). The all-day ADD rides along (IMM_IDEAS_NIGHT_KEEP=0: the old routing);
  * a night window is priced at the family's own size (the bot's run config, x6 since 12/06),
    not the pool's x3: rewards x (size/3)^0.55, our fills x (size/3)^0.73 (MODELLED: the
    12/06 size study's rewards elasticity and the 11/08 randomized test's fills x1.66 a
    doubling); the floor check takes the same rewards (IMM_IDEAS_NIGHT_SIZE=0: x3), since
    R-261223-01 after the realisation factor (THE NIGHT FLOOR AFTER THE FACTOR, below);
  * the members are sized on their own nights ("night_members", member_sizes);
  * the stop column reads the bot's hand cuts (hand_cuts: each _CUT_* list and the
    blocklist's inline entries, with Jack's quote in the comment above): the gas monthly
    minimum read "no dated decision" under his 11/16 "turn off gas and diesel markets".
EVERY 00-07 block scored, pass or fail, is also kept whole in ideas.json
"night_blocks" (with "night_pool": the pool behind it), for the nights
pilot's morning email, which shows each series considered and not added
(2026-11-30).

THE SECOND GENERATOR, imm_quoted_windows.py, looks the other way: the groups
the bot already quotes, block by block over 28 days, its own fills marked to
date against the hours' modelled rewards -- a STAND DOWN where the fills lose
more than the block earns (the RCP weekly's mornings, found by hand on
11/26), a LEAN IN where a quiet block earns well per $ resting. Its result is
ideas.json "quoted"; IMM_IDEAS_QUOTED=0 turns it off.

  python imm_ideas.py --day 2026-11-27            # writes daily_review/D/ideas.json
  python imm_ideas.py --day 2026-11-27 --no-tape  # score from the kept tapes only
"""
from __future__ import annotations

import argparse
import bisect
import glob
import json
import math
import os
import pickle
import random
import re
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import payout_floor

ET = ZoneInfo("America/New_York")
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")
CACHE_DIR = os.path.join(STATUS_DIR, "dashboard", "cache")
REVIEW_DIR = os.path.join(STATUS_DIR, "daily_review")
TAPE_DIR = os.path.join(REVIEW_DIR, "moat", "ideas", "tape")

BLOCKS = (("00-07", 0, 7), ("07-12", 7, 12), ("12-17", 12, 17), ("17-24", 17, 24))
NIGHT_BLOCK = "00-07"          # the night family's window: a pass here needs no code
BAR_USD = 1.10                 # the payout bar the scans use ($1 floor + margin)


def scan_bar(now_ts: float) -> float:
    """What the average bar market must accrue for a block to count: BAR_USD while Kalshi pays a
    period only from $1.00, and Kalshi's own minimum ($0.01) once a period that starts now is
    under the new rule (payout_floor.py, dormant until `payout_floor.py set`; Jack 2026-12-30:
    "Idea scan doesn't need to judge on 1.1"). The scan prices windows from now on, so the rule
    of a period starting now is the one its ideas would be quoted under."""
    return payout_floor.floor_of(now_ts, old=BAR_USD, at=now_ts)
X3_FROM_X1 = 2.5               # blocklisted gap rows carry x1 only; the scan's x3/x1 runs 2.3-2.7
FILL_SHARE = 0.3               # bot_vs_tape 11/26: ~0.3x its modelled reward share of the fills
BOT_WORSE_C = 2.0              # ... and ~2c a contract worse than the tape's average maker
MIN_REWARD = 2.0               # $ a window, floor-checked
MIN_CONTRACTS = 500            # window contracts in the tape
QUIET_ABS = 1.0                # 15c+ jumps per 1,000 market-hours, and no more than the rest of the day's ...
QUIET_REL = 0.5                # ... or this share of the rest of the day's
# R-261201-12 (Jack 2026-12-08: "yes build all five"): the absolute bound alone let a window
# 7x noisier than the rest of its day pass (KXPERFORMROLE007 17-24 ET on 12/01: 0.52 jumps per
# 1k market-hours inside, 0.07 outside). A block is quiet with at most QUIET_ABS AND no more
# than the rest of the day's, or with at most QUIET_REL of the rest's; with no jump outside
# (or no hours outside) only a window with none is. A window at NEWS_RATIO x the rest or more
# is named "the news lands in this window". IMM_IDEAS_JUMP_RATIO=0 restores the old OR (at
# most QUIET_ABS, or at most QUIET_REL of the rest).
NEWS_RATIO = 2.0
Q_MAX = 0.10                   # an idea at q above this is a pilot to learn, said so
UNKNOWN_END_DAYS = 7           # a program with no end date: the next week's windows
TAPE_DAYS = 45
TAPE_MIN_VOL = 100             # lifetime contracts for a market to be read
TAPE_MAX_MARKETS = 60          # the most-traded markets of a series, to bound the reads
TAPE_MAX_AGE_DAYS = 14
READ_BUDGET = int(os.environ.get("IMM_IDEAS_READ_BUDGET", "600"))
BOOT_N = 2000
# every passing block is an idea: no cap (Jack 2026-11-30: "yes the review email should allow
# unlimited ideas"; it was 10 here, and the review wrote 2 a day of them)
MAX_IDEAS = None
MAX_NEAR = 6
# THE NIGHTS FIXES (Jack 2026-12-09, above). The size model (MODELLED): rewards rise with size
# at REWARD_ELASTICITY (the 12/06 size study: the 11/08 randomized size test 0.56, the 11/27
# wave bid raise 0.55, RT Saturdays 0.55) and our fills at FILL_ELASTICITY (the 11/08 test:
# x1.66 a doubling). SCAN_SIZE is the pool's x3 figure.
SCAN_SIZE = 3.0
REWARD_ELASTICITY = 0.55
FILL_ELASTICITY = math.log2(1.66)
MEMBER_MIN_NIGHTS = 5          # a member's own nights before its step is called
MEMBER_MIN_GAIN = 0.50         # $ a night a member's step adds before it is a SIZE UP
FAMILY_MIN_GAIN = 5.0          # $ a night the family's step adds before it is offered
MEMBER_LOOKBACK_DAYS = 28      # the members' nights read (normalised to today's size)
MEMBER_STEP = 4.0 / 3.0        # the step priced: x6 -> x8 (advised 12/06); IMM_IDEAS_NIGHT_STEP sets the size

# tape rows (tape_open.py's): the key, then 14 sums
KEY_COLS = ("series", "event", "et_hour", "wk", "hb", "pc", "st")
VAL_COLS = ("ct", "n_trades", "c0", "p0", "c1", "p1", "c9", "p9", "c24", "p24", "c7", "p7", "ce", "pe")
JCOLS = ("series", "event", "et_hour", "n_pairs", "n_jump15", "abs_jump15", "n_jump30")


def _load_pickle(path: str):
    try:
        with open(path, "rb") as fh:
            return pickle.load(fh)
    except Exception:  # noqa: BLE001 -- a missing or half-written cache is just absent
        return None


def _f(v, d: float = 0.0) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return d
    return x if math.isfinite(x) else d


def ts_of(s) -> Optional[float]:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    s = str(s).replace("Z", "+00:00")
    if "." in s:                                   # Kalshi's nanosecond stamps
        head, rest = s.split(".", 1)
        digits = ""
        for ch in rest:
            if not ch.isdigit():
                break
            digits += ch
        s = head + "." + digits[:6].ljust(6, "0") + rest[len(digits):]
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


# ---- the pool ------------------------------------------------------------

def run_config(status_dir: Optional[str] = None) -> Optional[dict]:
    """The bot's latest run config: the last row of the newest config_history file in
    `status_dir` (None when there is none)."""
    status_dir = status_dir or STATUS_DIR
    try:
        names = sorted(n for n in os.listdir(status_dir)
                       if n.startswith("config_history_") and n.endswith(".jsonl"))
    except OSError:
        return None
    for n in reversed(names[-3:]):
        try:
            with open(os.path.join(status_dir, n), encoding="utf-8", errors="replace") as fh:
                lines = fh.read().splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                c = json.loads(line).get("config") or {}
            except (ValueError, AttributeError):
                continue
            return c if isinstance(c, dict) else {}
    return None


def night_members(status_dir: Optional[str] = None) -> set:
    """The night family's members in the bot's latest run config (they are
    quoted already): code:ASTEST_MLB_SERIES, a frozenset repr, while
    code:ASTEST_MLB_ENABLE is True."""
    c = run_config(status_dir) or {}
    v = c.get("code:ASTEST_MLB_SERIES")
    if v is None or str(c.get("code:ASTEST_MLB_ENABLE")) != "True":
        return set()
    s = str(v)
    return set(re.findall(r"'([^']+)'", s)) if "'" in s else {x.strip() for x in s.split(",") if x.strip()}


def night_size(status_dir: Optional[str] = None) -> Optional[float]:
    """The size a night window is priced at (THE NIGHTS FIXES): IMM_IDEAS_NIGHT_SIZE when set
    (0 = the pool's x3, the old pricing), else the family's own size in the bot's run config
    (code:ASTEST_MLB_SIZE_MULT while the family is on); None = x3."""
    v = (os.environ.get("IMM_IDEAS_NIGHT_SIZE") or "").strip()
    if v:
        try:
            x = float(v)
            return x if x > 0 else None
        except ValueError:
            pass
    c = run_config(status_dir) or {}
    if str(c.get("code:ASTEST_MLB_ENABLE")) != "True":
        return None
    x = _f(c.get("code:ASTEST_MLB_SIZE_MULT"))
    return x if x > 0 else None


def size_scales(to: float, frm: float = SCAN_SIZE) -> Tuple[float, float]:
    """(rewards, fills) multipliers from size `frm` to `to` (MODELLED: REWARD_ELASTICITY,
    FILL_ELASTICITY)."""
    k = to / frm if frm else 1.0
    return k ** REWARD_ELASTICITY, k ** FILL_ELASTICITY


# THE EVENT CAP ON A NIGHT WINDOW (Jack 2026-12-21: "Yes fix"). A night block was priced at the
# family's size on every market, but the bot shares the family's EVENT cap among an event's
# quoted markets (incentive_mm: event_cap_contracts(ev) / the markets left), so an event with
# many markets rests far under that size. KXTRUMPPARDON's first night (12/21 00-07 ET): one
# event, 23 programmed markets, 21 quoted, each resting 42 a side (900 / 21) where x6 is 120.
# The scan had said 28.78 a window (the 12/20 run; x3 67.39/day x 2^0.55 x 7/24); the night
# earned 2.49 [MODELLED, the hourly cache]. So a night block is now priced at what the cap
# leaves: each event's QUOTED markets share the cap -- the member's own in the run config's
# code:ASTEST_EVENT_CAP_SERIES, else the family's code:ASTEST_MLB_EVENT_CAP -- over the
# ladder's side at x1 (code:LEVELS summed); the size is the market-weighted mean of
# min(family size, cap / quoted markets / side). Quoted, not listed: the bot splits the cap
# among the markets it quotes, and it quotes only those over the payout floor. That same
# night KXNCAAFCOACHOUT (35 markets a program paid, one event) quoted 6 and rested the full
# 120 a side, as eight more members did on 2 to 11 quoted markets; KXADBEEPS, 8 quoted, rested
# 112 (orders sink, medians, MEASURED). So an event's count is
# its markets a program pays now (else its next ones, reward_programs.json) x the share of
# the series' markets the scan's own prize counts (the row's x3_bar over its n: the markets
# over the bar at x3; all of them where the row has no bar count). Pardon: 23 of 23, so 23.
# The floor check stays at the family's size: the bot drops a market under the floor and the
# event's other markets take its share of the cap, so with rewards moving in proportion to
# size the event's total is the same on fewer, larger quotes (on that night 2 to 8 of the
# pardon market's 23 sat out a cycle and the rest rested up to 66).
# Its rewards are the family-size rewards x
# (capped / family) ^ CAP_ELASTICITY, and its fills (capped / 3) ^ FILL_ELASTICITY.
# CAP_ELASTICITY is 1.0 [MODELLED]: on 12/21 the bot's own share estimate on those markets
# (selection snapshot est_frac, same tickers) read x0.28-0.29 in the window of what it read
# beside it at the size it would rest uncapped, for x0.19-0.36 of the collateral -- a share
# that moves with the size, as a small order in a deep book does (median 14,000 contracts a
# market there). 0.55, the size study's, would have priced that night 15.54; 1.0 prices it
# 9.39. The cap is x3.1 of that night's x11.6 gap, not all of it: the scan's own x3 share
# (14.6% of the pool at 60 a side) stood at roughly 2-3x the bot's estimate at a like size
# (not fixed here: a calibration of its own), and markets that fell under the payout floor
# in the night took the rest. Unreadable counts or no cap in the run config: the family's
# size as before, and the bar says why.
# IMM_IDEAS_NIGHT_EVENT_CAP=0: off.
CAP_ELASTICITY = 1.0
_LEVEL_RX = re.compile(r"\(\s*-?[\d.]+\s*,\s*([\d.]+)\s*\)")
_OWN_CAP_RX = re.compile(r"'([A-Z0-9]+)':\s*([\d.]+)")


def cap_elasticity() -> float:
    """CAP_ELASTICITY, or IMM_IDEAS_CAP_ELASTICITY when it is a number over 0."""
    v = (os.environ.get("IMM_IDEAS_CAP_ELASTICITY") or "").strip()
    try:
        x = float(v) if v else 0.0
    except ValueError:
        x = 0.0
    return x if x > 0 else CAP_ELASTICITY


def night_caps(status_dir: Optional[str] = None) -> Optional[dict]:
    """{"family": the nights family's event cap, "own": {series: its own}, "side": the ladder's
    contracts a side at x1} from the bot's run config; None when the switch is off, the family
    is, or the config carries no cap or no ladder (then nothing is capped)."""
    if os.environ.get("IMM_IDEAS_NIGHT_EVENT_CAP", "1") == "0":
        return None
    c = run_config(status_dir) or {}
    if str(c.get("code:ASTEST_MLB_ENABLE")) != "True":
        return None
    fam = _f(c.get("code:ASTEST_MLB_EVENT_CAP"))
    side = sum(_f(x) for x in _LEVEL_RX.findall(str(c.get("code:LEVELS") or "")))
    if fam <= 0 or side <= 0:
        return None
    own = {s: _f(v) for s, v in _OWN_CAP_RX.findall(str(c.get("code:ASTEST_EVENT_CAP_SERIES") or ""))
           if _f(v) > 0}
    return {"family": fam, "own": own, "side": side}


def night_programs(series, status_dir: str) -> Tuple[Dict[str, list], Optional[str]]:
    """({series: [(market, record)]}, error) from reward_programs.json: read once a run (the
    file is large) for the event cap's market counts and the floor's periods."""
    import imm_program_life as pl
    path = os.path.join(status_dir, pl.FILE_NAME)
    if not os.path.exists(path):
        return {}, f"{pl.FILE_NAME} missing"
    recs, err = pl.load(sorted(series), path)
    return ({}, err) if err else (recs, None)


def night_event_markets(series, status_dir: str, now_ts: float, progs: Optional[tuple] = None
                        ) -> Tuple[Dict[str, Dict[str, int]], Optional[str]]:
    """({series: {event: markets a program pays now}}, error) from reward_programs.json
    (`progs`: night_programs' read); a series nothing pays now counts its next programs'
    markets. On an error ({}, why)."""
    import imm_program_life as pl
    recs, err = progs if progs is not None else night_programs(series, status_dir)
    if err:
        return {}, err
    out: Dict[str, Dict[str, int]] = {}
    for s, rs in recs.items():
        live, ahead = defaultdict(set), defaultdict(set)
        for t, ev, a, b, _usd in pl.periods_of(rs):
            if a <= now_ts < b:
                live[ev].add(t)
            elif a > now_ts:
                ahead[ev].add(t)
        pick = live or ahead
        if pick:
            out[s] = {ev: len(ts) for ev, ts in pick.items()}
    return out, None


def quoted_share(row: dict) -> float:
    """The share of a pool row's markets its prize counts as quoted: x3_bar (the markets over
    the bar at x3) over n; 1.0 where the row has no bar count or no n."""
    n, bar = _f(row.get("n")), row.get("x3_bar")
    if bar is None or n <= 0:
        return 1.0
    return max(0.0, min(1.0, _f(bar) / n))


def capped_night(series: str, size: Optional[float], caps: Optional[dict],
                 counts: Optional[Dict[str, int]], share: float = 1.0) -> Optional[dict]:
    """What the event cap leaves of a night at the family's `size` for `series`, each event
    quoting `share` (quoted_share) of the markets in `counts`: {"mult": the market-weighted
    size, "event_cap", "markets": its largest event's quoted markets, "listed": that event's
    markets, "events"}; None when no event of it is cut (or nothing is known)."""
    if not size or not caps or not counts or share <= 0:
        return None
    cap = caps["own"].get(series) or caps["family"]
    q = {ev: n * share for ev, n in counts.items() if n > 0}
    q_all = sum(q.values())
    if q_all <= 0:
        return None
    eff = sum(n * min(size, cap / n / caps["side"]) for n in q.values()) / q_all
    if eff >= size * 0.999:
        return None
    big = max(q, key=q.get)
    return {"mult": round(eff, 3), "event_cap": cap, "markets": int(round(q[big])), "listed": counts[big],
            "events": len(q)}


def night_scales(size: float, capped: Optional[dict] = None) -> Tuple[float, float]:
    """(rewards, fills) multipliers from the pool's x3 to a night at the family's `size`, cut
    to `capped` (capped_night) where the event cap binds (MODELLED)."""
    rs, fs = size_scales(size)
    if capped and 0 < capped["mult"] < size:
        rs *= (capped["mult"] / size) ** cap_elasticity()
        fs = size_scales(capped["mult"])[1]
    return rs, fs


def size_text(sz: Optional[dict]) -> str:
    """"at x6", or "at x1.957 (x6 under the 900-contract event cap over 23 quoted markets)"."""
    if not sz or not sz.get("mult"):
        return ""
    t = f"at x{_f(sz['mult']):g}"
    if sz.get("event_cap"):
        t += (f" (x{_f(sz.get('family')):g} under the {_f(sz['event_cap']):,.0f}-contract event cap over "
              f"{sz.get('event_markets')} quoted markets)")
    return t


def at_size(row: dict, block: tuple, size: Optional[float], capped: Optional[dict] = None,
            real: Optional[float] = None, after: Optional[bool] = None) -> dict:
    """The pool row as the block would be quoted: a night block at the family's size (its x3
    rewards scaled), under the event cap where it binds (`capped`), its rewards at `real` of
    that (THE NIGHT REALISATION's factor; None or 1 = as the scan says), the floor check
    `after` it (None: floor_after_factor()); any other block as the scan prices it."""
    if block[0] != NIGHT_BLOCK:
        return row
    real = real if real and real > 0 and real != 1.0 else None
    sized = bool(size) and (size != SCAN_SIZE or bool(capped))
    if not sized and not real:
        return row
    x3 = _f(row.get("x3")) * (night_scales(size, capped)[0] if sized else 1.0)
    out = dict(row, x3=x3)
    if capped and sized:
        # the floor check stays at the family's size: the bot drops a market under the floor
        # and the event's others take its share of the cap, up to that size (window_prize)
        out["x3_floor"] = _f(row.get("x3")) * size_scales(size)[0]
    if real:
        # ...and takes the realisation factor too (R-261223-01; before it with the switch off)
        out.setdefault("x3_floor", x3)
        out["x3_raw"] = x3
        out["x3"] = x3 * real
        if floor_after_factor() if after is None else after:
            out["floor_real"] = real
    return out


# THE NIGHT FLOOR AFTER THE FACTOR (R-261223-01, standing approval S1, Jack 2026-12-15). Kalshi
# pays a market's period only once it accrues the floor ($1), and the check ran on the scan's
# figure BEFORE the realisation factor (x0.2 or so, below): KXLOCALLAW passed on it, then its
# 7 markets accrued 1.945 in all over 4 nights (MODELLED), one of them over $1. So:
#   * the average bar market's accrual takes the factor before it meets BAR_USD;
#   * each night block counts its markets that reach the floor (payout_floor.py) in their own
#     CURRENT period from reward_programs.json ("clear_floor" of "clear_of"; "period_days", the
#     period's length): the average bar market's rate after the factor, moved by the market's
#     own pool, over the night hours left in that period. Rewards already accrued are not
#     counted, as in the check above: the pool is what the bot does not quote;
#   * a block with under FLOOR_MIN_SHARE of its markets reaching the floor (none counted: one
#     that fails the check) is UNDER THE FLOOR ("under_floor") and sorts after the clean ones,
#     like a stopped one. It is still scored and shown: a series stays a candidate on its
#     prize before.
# prize_raw keeps the old order's verdict (the scan's figure where IT clears), or the measure
# below would lose every block this stops and chase its own output.
# IMM_IDEAS_NIGHT_FLOOR_AFTER_FACTOR=0: the old order, no count and no label.
FLOOR_MIN_SHARE = 0.5


def floor_after_factor() -> bool:
    return os.environ.get("IMM_IDEAS_NIGHT_FLOOR_AFTER_FACTOR", "1") != "0"


def night_periods(recs: Dict[str, list], now_ts: float) -> Dict[str, List[Tuple[float, float, float]]]:
    """{series: [(start, end, pool $/day)]}, one per market a program pays now: its current
    period (the better paid where two overlap); a series nothing pays now, its markets' next."""
    import imm_program_life as pl
    out: Dict[str, List[Tuple[float, float, float]]] = {}
    for s, rs in recs.items():
        live, ahead = {}, {}
        for t, _ev, a, b, usd in pl.periods_of(rs):
            if a <= now_ts < b:
                if t not in live or usd > live[t][2]:
                    live[t] = (a, b, usd)
            elif a > now_ts and (t not in ahead or a < ahead[t][0]):
                ahead[t] = (a, b, usd)
        if live or ahead:
            out[s] = list((live or ahead).values())
    return out


def markets_over_floor(per: float, row: dict, block: tuple, now_ts: float,
                       periods: Optional[List[Tuple[float, float, float]]]) -> dict:
    """{"clear_floor": the block's markets that reach the payout floor in their own current
    period at `per` $/day for the average one, "clear_of": the markets its prize counts (the
    x3_bar best paid of `periods`; n with no bar count), "period_days": their median period};
    all None where the periods are not known."""
    m = int(_f(row.get("n") if row.get("x3_bar") is None else row.get("x3_bar")))
    ps = sorted(periods or [], key=lambda p: -p[2])[:m]
    if not ps:
        return {"clear_floor": None, "clear_of": None, "period_days": None}
    mean = sum(p[2] for p in ps) / len(ps)
    k = sum(1 for a, b, usd in ps
            if per * (usd / mean if mean > 0 else 1.0) * windows_left(block, max(now_ts, a), b)[1] / 24.0
            >= payout_floor.floor_of(a, at=b))
    days = sorted((b - a) / 86400.0 for a, b, _usd in ps)
    return {"clear_floor": k, "clear_of": len(ps), "period_days": round(days[len(days) // 2], 1)}


def floor_text(sc: dict) -> str:
    """"3 of 7 markets reach the payout floor in the 14-day period"; "" where not counted."""
    if sc.get("clear_of") is None:
        return ""
    return (f"{sc['clear_floor']} of {sc['clear_of']} markets reach the payout floor in the "
            f"{_f(sc.get('period_days')):g}-day period")


_SIZE_RX = re.compile(r'"code:ASTEST_MLB_SIZE_MULT":\s*"([^"]*)"')
_TS_RX = re.compile(r'"ts":\s*"([^"]+)"')


def night_size_history(status_dir: str, since_day: Optional[date] = None) -> List[Tuple[float, float]]:
    """[(ts, size)] each time the family's size changed in the run config history (oldest
    first), from the files dated `since_day` on (a week before it, for the size in force).
    The two fields are read by pattern: the rows are large and many."""
    try:
        names = sorted(n for n in os.listdir(status_dir)
                       if n.startswith("config_history_") and n.endswith(".jsonl"))
    except OSError:
        return []
    if since_day is not None:
        lo = (since_day - timedelta(days=7)).isoformat()
        names = [n for n in names if n[len("config_history_"):-len(".jsonl")] >= lo]
    out: List[Tuple[float, float]] = []
    prev = None
    for n in names:
        try:
            with open(os.path.join(status_dir, n), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = _SIZE_RX.search(line)
                    t = _TS_RX.search(line)
                    if not m or not t:
                        continue
                    x, when = _f(m.group(1)), ts_of(t.group(1))
                    if x > 0 and when is not None and x != prev:
                        out.append((when, x))
                        prev = x
        except OSError:
            continue
    return out


def size_at(hist: List[Tuple[float, float]], ts: float) -> Optional[float]:
    """The family's size in force at `ts` (the first known before any change)."""
    if not hist:
        return None
    x = hist[0][1]
    for t, v in hist:
        if t > ts:
            break
        x = v
    return x


# THE NIGHT REALISATION (Jack 2026-12-21: "Yes, calibrate the scan's share estimate"). A night
# block's rewards are the scan's x3 share scaled to the family's size, and the series that
# joined the family on that figure went on to earn far less than it said.
# MEASURED 12/21 on the 24 series that joined between 11/28 and 12/20 with a night block
# archived before the join, on their first nights inside the program the block priced (67
# series-nights; rewards MODELLED on both sides, the scan's against the bot's own hourly
# accrual): the blocks said 658 and the nights earned 150 (x0.23); the middle series earned
# x0.19 of its block (middle half x0.04-0.37; the median's 90% range over series x0.08-0.33).
# The pardon market's block said 28.78 a window and its first night earned 2.49. Where the
# archive kept the bar count (14 series) the gap had two parts of about the same weight: the
# markets that earned were about x0.65 of the markets the scan counted over the bar, and a
# market that earned made about x0.46 of the scan's figure for it. WHY is not measured. One
# candidate, read in the bot's code and not tested: the scan's x3 is the bot's floor
# projection, a mean over its hour-size schedule, so it may be the share of a larger ladder
# than x3, while a nights member rests the family's size alone.
# The fills did not shrink with the rewards: about 1.06x the contracts the blocks said, on
# 30 fills in 8 of the series (thin and lumpy), so the factor is not put on the fills.
# One factor is a blunt fit, and it is said here plainly: it fell through the month (x0.33
# on the first 12 joins, x0.07 on the last 12) and runs lower on larger prizes (rank
# correlation -0.48 with the block's figure). Fitted on the first 12 it prices the last 12
# at 43 where the blocks said 132 and the nights earned 14.5: closer by half the distance on
# a log scale, and still over. Per series the mean miss falls from 8.78 a night to 1.58
# (2.08 with each series priced off the others). So a calibrated night prize is still
# likelier over than under, most on a large prize.
# Six of the 24 had more than 7 markets earning in one event, where the family's event cap
# binds (above); the median without them is the same x0.19, so the factor is not that cap
# counted a second time.
# So the REWARDS of a night block are multiplied by the measured factor, since R-261223-01
# before the floor check (THE NIGHT FLOOR AFTER THE FACTOR, above; every block measured had
# cleared it on the scan's figure, so the factor holds some of the floor's own misses), and
# its fills and trading stay as the tape prices them. The factor is re-measured
# every run from the review's own archives: each day's ideas.json night blocks (a block's
# prize_raw, the figure before this factor, so the measure never chases itself), the run
# config history (who joined the family when, and at what size) and the hourly rewards. A
# series counts once, at its first join in the last NIGHT_REAL_DAYS days, on the newest block
# archived before that join (at most NIGHT_REAL_PRED_AGE_DAYS old): sum(earned) over sum(said)
# on its first NIGHT_REAL_NIGHTS nights that end inside the program the block priced, a night
# that earned nothing counted as 0, the block's figure moved to each night's own family size.
# The factor is the median over the series; with fewer than NIGHT_REAL_MIN_SERIES nothing is
# scaled and the bar says why. Held inside NIGHT_REAL_BOUNDS: it never raises a prize.
# IMM_IDEAS_NIGHT_REALISATION=0: off; a number over 0: that factor (at most 1).
NIGHT_REAL_DAYS = 45
NIGHT_REAL_NIGHTS = 5
NIGHT_REAL_MIN_SERIES = 8
NIGHT_REAL_PRED_AGE_DAYS = 7.0
NIGHT_REAL_BOUNDS = (0.05, 1.0)
_MEMBERS_RX = re.compile(r'"code:ASTEST_MLB_SERIES":\s*"([^"]*)"')
_ENABLE_RX = re.compile(r'"code:ASTEST_MLB_ENABLE":\s*"?(\w+)')


def night_member_history(status_dir: str, since_day: Optional[date] = None) -> List[Tuple[float, frozenset]]:
    """[(ts, members)] each time the nights family's members changed in the run config
    history (oldest first; no family or the family off = no members), from the files dated a
    week before `since_day` on. Read by pattern, as night_size_history: the rows are large."""
    try:
        names = sorted(n for n in os.listdir(status_dir)
                       if n.startswith("config_history_") and n.endswith(".jsonl"))
    except OSError:
        return []
    if since_day is not None:
        lo = (since_day - timedelta(days=7)).isoformat()
        names = [n for n in names if n[len("config_history_"):-len(".jsonl")] >= lo]
    out: List[Tuple[float, frozenset]] = []
    prev = None
    for n in names:
        try:
            with open(os.path.join(status_dir, n), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    t = _TS_RX.search(line)
                    when = ts_of(t.group(1)) if t else None
                    if when is None:
                        continue
                    m, on = _MEMBERS_RX.search(line), _ENABLE_RX.search(line)
                    mem = (frozenset(re.findall(r"'([A-Z0-9]+)'", m.group(1)))
                           if m and on and on.group(1).lower() == "true" else frozenset())
                    if mem != prev:
                        out.append((when, mem))
                        prev = mem
        except OSError:
            continue
    return out


def night_joins(hist: List[Tuple[float, frozenset]]) -> Dict[str, Tuple[float, Optional[float]]]:
    """{series: (joined ts, left ts or None)} for each series' FIRST join in the history: it
    is in a row's members and not in the row before (a member of the first row has no join
    in view). A later leave-and-rejoin is not counted again."""
    out: Dict[str, List[Optional[float]]] = {}
    prev = None
    for when, mem in hist:
        if prev is not None:
            for s in mem - prev:
                out.setdefault(s, [when, None])
            for s in prev - mem:
                if s in out and out[s][1] is None:
                    out[s][1] = when
        prev = mem
    return {s: (v[0], v[1]) for s, v in out.items()}


def _night_bounds(d: date) -> Tuple[float, float]:
    """[00:00, 07:00) ET of `d`, the night block's hours."""
    night = next(b for b in BLOCKS if b[0] == NIGHT_BLOCK)
    return _block_bounds(d, night[1], night[2])


def archived_night_blocks(review_dir: str, first: date, last: date) -> Dict[str, List[Tuple[float, str, dict]]]:
    """{series: [(generated ts, review day, the block)]}, oldest first, from each archived
    daily_review/<day>/ideas.json of `first`..`last`: its night blocks, and any 00-07 block on
    its other lists (the first archives kept no night table). A day that will not read is
    skipped."""
    out: Dict[str, List[Tuple[float, str, dict]]] = defaultdict(list)
    d = first
    while d <= last:
        day = d.isoformat()
        d += timedelta(days=1)
        try:
            with open(os.path.join(review_dir, day, "ideas.json"), encoding="utf-8") as fh:
                a = json.load(fh)
        except (OSError, ValueError):
            continue
        gen = ts_of(a.get("generated")) if isinstance(a, dict) else None
        if gen is None:
            continue
        seen = set()
        for key in ("night_blocks", "ideas", "near", "vetoed"):
            for r in a.get(key) or []:
                if not isinstance(r, dict) or not r.get("series") or r["series"] in seen:
                    continue
                if key != "night_blocks" and r.get("block") != NIGHT_BLOCK:
                    continue
                seen.add(r["series"])
                out[r["series"]].append((gen, day, r))
    return out


def _said_basis(rec: dict) -> Tuple[float, float]:
    """(the rewards a window the block said before any realisation factor, the family size it
    was priced at): prize_raw where the archive has it; the size the family's own where the
    block was priced there, else the pool's x3."""
    said = _f(rec.get("prize_raw")) if rec.get("prize_raw") is not None else _f(rec.get("prize"))
    sz = rec.get("size") or {}
    return said, (_f(sz.get("family")) or _f(sz.get("mult")) or SCAN_SIZE)


def night_real_picks(day: date, status_dir: str, review_dir: str) -> Tuple[Optional[dict], Optional[dict]]:
    """(picks, None), or (None, the result as it stands) when the measure is off, set by hand
    or has nothing to read. picks = {"first", "joins": night_joins inside the window,
    "picked": {series: (generated ts, review day, the newest night block before its join)}}:
    the series night_realisation then reads the nights of."""
    v = (os.environ.get("IMM_IDEAS_NIGHT_REALISATION") or "").strip()
    if v:
        try:
            x = float(v)
        except ValueError:
            x = None
        if x is not None and x <= 0:
            return None, {"factor": None, "why": "off (IMM_IDEAS_NIGHT_REALISATION=0)", "n": 0, "rows": []}
        if x is not None:
            return None, {"factor": round(min(x, NIGHT_REAL_BOUNDS[1]), 4), "n": 0, "rows": [],
                          "why": f"set by hand (IMM_IDEAS_NIGHT_REALISATION={v})"}
    first = day - timedelta(days=NIGHT_REAL_DAYS)
    lo_ts = _night_bounds(first)[0]
    joins = {s: j for s, j in night_joins(night_member_history(status_dir, first)).items() if j[0] >= lo_ts}
    if not joins:
        return None, {"factor": None, "why": "no series joined the nights family in the window", "n": 0,
                      "rows": []}
    blocks = archived_night_blocks(review_dir, first - timedelta(days=int(NIGHT_REAL_PRED_AGE_DAYS) + 1), day)
    picked = {}
    for s, (jt, _left) in joins.items():
        pre = [(g, dd, r) for g, dd, r in blocks.get(s, [])
               if g < jt and jt - g <= NIGHT_REAL_PRED_AGE_DAYS * 86400 and _said_basis(r)[0] > 0]
        if pre:
            picked[s] = pre[-1]
    if not picked:
        return None, {"factor": None, "n": 0, "rows": [],
                      "why": "no joined series has a night block archived before its join"}
    return {"first": first, "joins": joins, "picked": picked}, None


def night_realisation(day: date, status_dir: str, review_dir: str, own: Optional[Dict[str, dict]] = None,
                      picks: Optional[dict] = None) -> dict:
    """What a night block's rewards went on to earn (THE NIGHT REALISATION, above):
    {"factor" (None = nothing scaled), "why", "measured" (the median, unbounded), "n", "q1",
    "q3", "sum_ratio", "nights", "window", "rows": [{"series", "pred_day", "joined", "nights",
    "said", "earned", "ratio"}]}. `picks` is night_real_picks' and `own` is
    own_block_history(..., by_day=True) on its picked series, when the caller has them (one
    read of the hourly rewards a run). MODELLED on both sides: the scan's rewards against the
    bot's hourly accrual."""
    if picks is None:
        picks, early = night_real_picks(day, status_dir, review_dir)
        if picks is None:
            return early
    first, joins, picked = picks["first"], picks["joins"], picks["picked"]
    if own is None:
        night = next(b for b in BLOCKS if b[0] == NIGHT_BLOCK)
        own = own_block_history(set(picked), night, status_dir, by_day=True)
    sizes = night_size_history(status_dir, first)
    rows = []
    for s, (_gen, pday, rec) in sorted(picked.items()):
        jt, left = joins[s]
        said, basis = _said_basis(rec)
        end = ts_of(rec.get("period_end"))
        by_day = (own.get(s) or {}).get("by_day") or {}
        d = datetime.fromtimestamp(jt, ET).date()
        tot_said = tot_earned = 0.0
        n = 0
        while d <= day and n < NIGHT_REAL_NIGHTS:
            ws, we = _night_bounds(d)
            key = d.isoformat()
            d += timedelta(days=1)
            if ws < jt:
                continue                                # the join landed inside or after this night
            if (left is not None and we > left) or (end is not None and we > end):
                break                                   # it left the family, or the priced program ended
            m = size_at(sizes, (ws + we) / 2.0) or basis
            tot_said += said * size_scales(m, basis)[0]
            tot_earned += _f((by_day.get(key) or [0.0])[0])
            n += 1
        if n and tot_said > 0:
            rows.append({"series": s, "pred_day": pday,
                         "joined": datetime.fromtimestamp(jt, timezone.utc).isoformat(), "nights": n,
                         "said": round(tot_said / n, 2), "earned": round(tot_earned / n, 2),
                         "ratio": round(tot_earned / tot_said, 4)})
    out = {"n": len(rows), "rows": rows, "nights": sum(r["nights"] for r in rows),
           "window": [first.isoformat(), day.isoformat()], "min_series": NIGHT_REAL_MIN_SERIES,
           "bounds": list(NIGHT_REAL_BOUNDS), "factor": None}
    if not rows:
        out["why"] = "no joined series has a full night inside the program its block priced"
        return out
    rs = sorted(r["ratio"] for r in rows)
    med = (rs[len(rs) // 2] if len(rs) % 2 else (rs[len(rs) // 2 - 1] + rs[len(rs) // 2]) / 2.0)
    out.update({"measured": round(med, 4), "q1": round(rs[int(0.25 * (len(rs) - 1))], 4),
                "q3": round(rs[int(round(0.75 * (len(rs) - 1)))], 4),
                "sum_ratio": round(sum(r["earned"] * r["nights"] for r in rows)
                                   / sum(r["said"] * r["nights"] for r in rows), 4)})
    if len(rows) < NIGHT_REAL_MIN_SERIES:
        out["why"] = (f"only {len(rows)} joined series to measure on (needs {NIGHT_REAL_MIN_SERIES}): "
                      "nothing scaled")
        return out
    out["factor"] = round(min(max(med, NIGHT_REAL_BOUNDS[0]), NIGHT_REAL_BOUNDS[1]), 4)
    out["why"] = (f"the median of {len(rows)} series that joined the family: their first nights earned "
                  f"x{med:.2f} of what their night block said (middle half x{out['q1']:.2f}-{out['q3']:.2f}; "
                  f"together x{out['sum_ratio']:.2f})")
    return out


def realisation_text(real: Optional[dict]) -> str:
    """The night realisation in a line (the summary, the review's note)."""
    if not real:
        return ""
    if not real.get("factor"):
        return f"Night rewards are not scaled to what joined series earned: {real.get('why') or 'not measured'}"
    return (f"Night rewards are x{real['factor']:g} of the scan's figure [MODELLED]: {real.get('why')}. "
            "Fills and trading are not scaled")


def pool_rows() -> Tuple[Dict[str, dict], dict]:
    """({series: row}, {cache: age in hours}) for the series the bot does not
    quote, from the dashboard's scans (MODELLED)."""
    out: Dict[str, dict] = {}
    ages = {}
    g = _load_pickle(os.path.join(CACHE_DIR, "api_gaps.pkl")) or {}
    ages["gaps"] = round((time.time() - _f(g.get("at"))) / 3600.0, 1) if g.get("at") else None
    agg: Dict[str, dict] = {}
    for r in ((g.get("val") or {}).get("rows") or []):
        if not isinstance(r, dict) or "blocklisted" not in str(r.get("reason") or ""):
            continue
        s = r.get("series")
        if not s:
            continue
        a = agg.setdefault(s, {"pool": 0.0, "x1": 0.0, "n": 0, "end": None, "reason": str(r.get("reason") or "")})
        a["pool"] += _f(r.get("pool"))
        a["x1"] += _f(r.get("est"))
        a["n"] += int(_f(r.get("n")))
        if isinstance(r.get("end"), (int, float)):
            a["end"] = max(a["end"] or 0.0, float(r["end"]))
    for s, a in agg.items():
        out[s] = dict(a, x3=X3_FROM_X1 * a["x1"], x3_bar=None, source="gap scan, blocklisted",
                      call="", why="", title="", fam="")
    u = _load_pickle(os.path.join(CACHE_DIR, "api_unquoted.pkl")) or {}
    ages["unquoted"] = round((time.time() - _f(u.get("at"))) / 3600.0, 1) if u.get("at") else None
    for r in ((u.get("val") or {}).get("rows") or []):
        if not isinstance(r, dict) or not r.get("series"):
            continue
        x1 = _f(r.get("x1"))
        out[r["series"]] = {
            "pool": _f(r.get("pool")), "x1": x1,
            "x3": _f(r.get("x3")) if r.get("x3") is not None else X3_FROM_X1 * x1,
            "x3_bar": r.get("x3_bar"), "n": int(_f(r.get("n"))),
            "end": float(r["end"]) if isinstance(r.get("end"), (int, float)) else None,
            "source": "unquoted scan", "reason": str(r.get("reason") or ""),
            "call": str(r.get("call") or ""), "why": str(r.get("why") or ""),
            "title": str(r.get("title") or ""), "fam": str(r.get("fam") or "")}
    return out, ages


# ---- the floor -------------------------------------------------------------

def _block_bounds(day: date, h0: int, h1: int) -> Tuple[float, float]:
    """[start, end) epoch of an ET block on `day` (24 = the next local midnight)."""
    ws = datetime(day.year, day.month, day.day, h0, tzinfo=ET).timestamp()
    if h1 == 24:
        nd = day + timedelta(days=1)
        we = datetime(nd.year, nd.month, nd.day, tzinfo=ET).timestamp()
    else:
        we = datetime(day.year, day.month, day.day, h1, tzinfo=ET).timestamp()
    return ws, we


def windows_left(block: tuple, now_ts: float, end_ts: Optional[float]) -> Tuple[int, float, Optional[float]]:
    """(windows, hours, the next one's start) of an ET block in [now, the
    program end); an unknown end looks UNKNOWN_END_DAYS ahead."""
    _name, h0, h1 = block
    stop = end_ts if end_ts is not None else now_ts + UNKNOWN_END_DAYS * 86400
    n, hours, first = 0, 0.0, None
    d = datetime.fromtimestamp(now_ts, ET).date()
    for i in range(400):
        ws, we = _block_bounds(d + timedelta(days=i), h0, h1)
        if ws >= stop:
            break
        lo, hi = max(ws, now_ts), min(we, stop)
        if hi > lo:
            n += 1
            hours += (hi - lo) / 3600.0
            first = lo if first is None else first
    return n, hours, first


def window_prize(row: dict, block: tuple, now_ts: float,
                 periods: Optional[List[Tuple[float, float, float]]] = None) -> dict:
    """The block's floor-checked reward a window (MODELLED). The average bar
    market's accrual in the block's hours left before the program ends must
    reach scan_bar(now); then a window pays x3 x (block hours / 24). A night block
    also counts its markets over the payout floor in their `periods`
    (night_periods)."""
    name, h0, h1 = block
    n_left, hours_left, first = windows_left(block, now_ts, row.get("end"))
    x3, bar_n, n = _f(row.get("x3")), row.get("x3_bar"), int(_f(row.get("n")))
    # (a night block under the event cap is floor-checked at the family's size, at_size's
    # x3_floor: the cap cuts the prize, and the markets the bot keeps take the room)
    x3f = _f(row.get("x3_floor")) if row.get("x3_floor") is not None else x3
    per = x3f / bar_n if bar_n else (x3f / n if n else 0.0)
    bar = scan_bar(now_ts)
    said = per * hours_left / 24.0 >= bar and bar_n != 0          # on the scan's own figure
    # (R-261223-01: the floor is checked on what the factor leaves, at_size's floor_real)
    per *= _f(row.get("floor_real"), 1.0)
    acc = per * hours_left / 24.0
    clears = acc >= bar and bar_n != 0
    prize = x3 * (h1 - h0) / 24.0 if clears else 0.0
    out = {"windows_left": n_left, "hours_left": round(hours_left, 1), "next": first,
           "per_market_day": round(per, 3), "window_accrual": round(acc, 3), "clears": clears,
           "prize": round(prize, 2), "total": round(prize * n_left, 2)}
    if row.get("x3_raw") is not None:
        # a night block under the realisation factor: the scan's own figure rides along
        # (the archive's, so the next measure reads what was said before the factor)
        out["prize_raw"] = round(_f(row.get("x3_raw")) * (h1 - h0) / 24.0 if said else 0.0, 2)
    if name == NIGHT_BLOCK and floor_after_factor():
        out.update(markets_over_floor(per, row, block, now_ts, periods))
        out["under_floor"] = (out["clear_floor"] < FLOOR_MIN_SHARE * out["clear_of"] if out["clear_of"]
                              else not clears)
    return out


# ---- the tape ----------------------------------------------------------------

def _bid_ask(c: dict) -> Optional[Tuple[float, float]]:
    try:
        b = float((c.get("yes_bid") or {}).get("close_dollars") or 0) * 100
        a = float((c.get("yes_ask") or {}).get("close_dollars") or 0) * 100
    except (TypeError, ValueError):
        return None
    if a <= 0 or a < b or a - b > 50:
        return None
    return b, a


def _mid_at(cp, th: float) -> Optional[float]:
    ends, mids = cp[0], cp[1]
    if not ends:
        return None
    i = bisect.bisect_left(ends, th)
    if i < len(ends) and ends[i] - th <= 7200:
        return mids[i]
    return mids[i - 1] if i > 0 else None


def _mid_before(cp, t: float) -> Optional[float]:
    i = bisect.bisect_right(cp[0], t)
    return cp[1][i - 1] if i > 0 else None


def _next_9am(t: float) -> float:
    d = datetime.fromtimestamp(t, ET)
    nine = d.replace(hour=9, minute=0, second=0, microsecond=0)
    return (nine + timedelta(days=1) if nine <= d else nine).timestamp()


def fetch_tape(series: str, now_ts: float, get: Optional[Callable] = None,
               get_all: Optional[Callable] = None, days: float = TAPE_DAYS) -> dict:
    """One series' tape: its markets closing after now - days with
    TAPE_MIN_VOL lifetime contracts (the TAPE_MAX_MARKETS most traded),
    their trades over the window and hourly candles; every trade's maker
    marked at its mid before the trade, +1h, the next 9am, +24h, +7d and the
    end (the settlement, else the last mid), and the jump clock. Returns
    {"series", "at", "days", "meta", "rows", "jrows"}."""
    if get is None or get_all is None:
        from kalshi_reads import kalshi_get, kalshi_get_all
        get, get_all = get or kalshi_get, get_all or kalshi_get_all
    t0 = time.time()
    lo = now_ts - days * 86400
    ms = get_all("/markets", {"series_ticker": series, "limit": 1000, "min_close_ts": int(lo)},
                 items_key="markets", max_pages=20)
    vol = lambda m: _f(m.get("volume_fp") or m.get("volume"))
    ms = sorted((m for m in ms if vol(m) >= TAPE_MIN_VOL), key=vol, reverse=True)[:TAPE_MAX_MARKETS]
    meta = {"markets": len(ms), "settled": sum(1 for m in ms if m.get("result") in ("yes", "no")),
            "trades": 0, "contracts": 0.0, "no_candles": 0, "errors": 0}
    agg: Dict[tuple, List[float]] = defaultdict(lambda: [0.0] * 14)
    jagg: Dict[tuple, List[float]] = defaultdict(lambda: [0.0] * 4)
    tr_by = {}
    for m in ms:
        try:
            trs = get_all("/markets/trades", {"ticker": m["ticker"], "limit": 1000, "min_ts": int(lo)},
                          items_key="trades", max_pages=400, pace=0.0)
        except Exception:  # noqa: BLE001
            meta["errors"] += 1
            continue
        if trs:
            tr_by[m["ticker"]] = trs
    live = [m for m in ms if m["ticker"] in tr_by]

    def span(m):
        o = max(ts_of(m.get("open_time")) or lo, lo) - 3600
        c = min((ts_of(m.get("close_time")) or now_ts) + 8 * 86400, now_ts)
        return o, max(c, o + 3600)

    def candles(tickers, start, end):
        js = get("/markets/candlesticks", {"market_tickers": ",".join(tickers), "start_ts": int(start),
                                           "end_ts": int(end), "period_interval": 60}) or {}
        out = {}
        for mk in js.get("markets") or []:
            pts = sorted((int(c["end_period_ts"]), (ba[0] + ba[1]) / 2.0, ba[1] - ba[0])
                         for c in mk.get("candlesticks") or [] for ba in [_bid_ask(c)] if ba is not None)
            out[mk.get("market_ticker")] = ([p[0] for p in pts], [p[1] for p in pts], [p[2] for p in pts])
        return out

    pts: Dict[str, tuple] = {}
    i = 0
    while i < len(live):                       # batches under ~3,600 candles (a 400 above ~4,000)
        o, c = span(live[i])
        cap = max(1, min(10, int(3600 // max(1.0, (c - o) / 3600.0))))
        chunk = [live[i]]
        while i + len(chunk) < len(live) and len(chunk) < cap:
            o2, c2 = span(live[i + len(chunk)])
            if (max(c, c2) - min(o, o2)) / 3600.0 * (len(chunk) + 1) > 3600:
                break
            o, c = min(o, o2), max(c, c2)
            chunk.append(live[i + len(chunk)])
        try:
            pts.update(candles([m["ticker"] for m in chunk], o, c))
        except Exception:  # noqa: BLE001
            for m in chunk:                    # one by one
                try:
                    pts.update(candles([m["ticker"]], *span(m)))
                except Exception:  # noqa: BLE001
                    meta["errors"] += 1
        i += len(chunk)
    for m in live:
        tk, ev = m["ticker"], m.get("event_ticker") or ""
        res = m.get("result")
        settle = 100.0 if res == "yes" else (0.0 if res == "no" else None)
        close = ts_of(m.get("close_time")) or (now_ts + 365 * 86400)
        cp = pts.get(tk) or ([], [], [])
        if not cp[0]:
            meta["no_candles"] += 1
        ends, mids, sprs = cp
        for k in range(1, len(ends)):
            if ends[k] < lo or ends[k] - ends[k - 1] > 7200:
                continue
            j = jagg[(series, ev, datetime.fromtimestamp(ends[k] - 1, ET).hour)]
            j[0] += 1
            if sprs[k] <= 20 and sprs[k - 1] <= 20:
                dm = abs(mids[k] - mids[k - 1])
                if dm >= 15:
                    j[1] += 1
                    j[2] += dm
                if dm >= 30:
                    j[3] += 1
        end_mark = settle if settle is not None else (mids[-1] if mids else None)
        pre_close = _mid_before(cp, close) if ends else None

        def mark(th):
            if th > now_ts:
                return None
            if th >= close:
                return settle if settle is not None else pre_close
            return _mid_at(cp, th)

        for tr in tr_by[tk]:
            t = ts_of(tr.get("created_time"))
            if t is None or t > close or t < lo:
                continue
            yp = _f(tr.get("yes_price_dollars")) * 100.0
            n = _f(tr.get("count_fp") or tr.get("count"))
            if n <= 0:
                continue
            s = 1.0 if tr.get("taker_side") == "no" else -1.0   # the maker is long YES when the taker bought NO
            d = datetime.fromtimestamp(t, ET)
            hb = (close - t) / 3600.0
            key = (series, ev, d.hour, "we" if d.weekday() >= 5 else "wd",
                   "0-6" if hb < 6 else ("6-24" if hb < 24 else "24+"),
                   "m" if 5 <= yp <= 95 else "t", "s" if settle is not None else "o")
            a = agg[key]
            a[0] += n
            a[1] += 1
            for idx, mk in ((2, _mid_before(cp, t)), (4, mark(t + 3600)), (6, mark(_next_9am(t))),
                            (8, mark(t + 86400)), (10, mark(t + 7 * 86400)), (12, end_mark)):
                if mk is not None:
                    a[idx] += n
                    a[idx + 1] += s * (mk - yp) * n
            meta["trades"] += 1
            meta["contracts"] += n
    meta["secs"] = round(time.time() - t0, 1)
    return {"series": series, "at": now_ts, "days": days, "meta": meta,
            "rows": [list(k) + [round(v, 4) for v in vals] for k, vals in agg.items()],
            "jrows": [list(k) + [round(v, 4) for v in vals] for k, vals in jagg.items()]}


def _tape_path(series: str) -> str:
    return os.path.join(TAPE_DIR, f"{series}.json")


def load_tape(series: str) -> Optional[dict]:
    try:
        with open(_tape_path(series), encoding="utf-8") as fh:
            t = json.load(fh)
        return t if isinstance(t, dict) and t.get("rows") is not None else None
    except (OSError, ValueError):
        return None


def save_tape(tape: dict) -> None:
    os.makedirs(TAPE_DIR, exist_ok=True)
    p = _tape_path(tape["series"])
    with open(p + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(tape, fh)
    os.replace(p + ".tmp", p)


# ---- scoring a block -----------------------------------------------------------

def block_stats(rows: List[list], hours: set) -> dict:
    """Contract-weighted maker mark-outs (c/ct, + = good for the maker) of the
    trades in `hours` (ET), per event too (the bootstrap's unit). "settled"
    is the end mark of settled markets alone: an open market's end mark is
    its latest mid, which misses what the settlement brings (11/27: the
    YouTube monthly read about -1c to its last mids against the -9c its
    settled markets gave makers on 11/25). Each per-event entry carries its
    settled sums at [14], [15]."""
    per_ev: Dict[str, List[float]] = defaultdict(lambda: [0.0] * 16)
    for r in rows:
        if int(r[2]) in hours:
            v = per_ev[r[1]]
            for i in range(14):
                v[i] += _f(r[7 + i])
            if r[6] == "s":
                v[14] += _f(r[19])
                v[15] += _f(r[20])
    tot = [sum(v[i] for v in per_ev.values()) for i in range(16)]
    mk = {name: (tot[ip] / tot[ic] if tot[ic] else None)
          for name, ic, ip in (("edge", 2, 3), ("1h", 4, 5), ("9am", 6, 7), ("24h", 8, 9), ("end", 12, 13),
                               ("settled", 14, 15))}
    return {"ct": tot[0], "events": sum(1 for v in per_ev.values() if v[0] > 0), "mk": mk,
            "settled_events": sum(1 for v in per_ev.values() if v[14] > 0),
            "per_ev": [v for v in per_ev.values() if v[0] > 0]}


def jump_rates(jrows: List[list], hours: set) -> Tuple[Optional[float], Optional[float]]:
    """15c+ jumps per 1,000 market-hours inside `hours` and outside them."""
    a, b = [0.0, 0.0], [0.0, 0.0]
    for r in jrows:
        x = a if int(r[2]) in hours else b
        x[0] += _f(r[3])
        x[1] += _f(r[4])
    rate = lambda x: 1000.0 * x[1] / x[0] if x[0] else None
    return rate(a), rate(b)


def quiet_test(jr_in: Optional[float], jr_out: Optional[float], ratio_rule: Optional[bool] = None) -> bool:
    """The quiet check on a window's 15c+ jump rate and the rest of the day's
    (R-261201-12, above); ratio_rule None reads IMM_IDEAS_JUMP_RATIO."""
    if jr_in is None:
        return False
    if ratio_rule is None:
        ratio_rule = os.environ.get("IMM_IDEAS_JUMP_RATIO", "1") != "0"
    if not ratio_rule:
        return jr_in <= QUIET_ABS or (jr_out not in (None, 0) and jr_in <= QUIET_REL * jr_out)
    rest = jr_out or 0.0
    return (jr_in <= QUIET_ABS and jr_in <= rest) or (rest > 0 and jr_in <= QUIET_REL * rest)


def jump_ratio(jr_in: Optional[float], jr_out: Optional[float]) -> Optional[float]:
    """The window's 15c+ jump rate over the rest of the day's; None with no jump outside."""
    if jr_in is None or not jr_out:
        return None
    return jr_in / jr_out


def _worst(*pairs: float) -> Optional[float]:
    """The worst (lowest) of the contract-weighted marks given as (c, p) pairs."""
    xs = [pairs[i + 1] / pairs[i] for i in range(0, len(pairs), 2) if pairs[i]]
    return min(xs) if xs else None


def score_block(row: dict, tape: dict, block: tuple, now_ts: float, rng: random.Random,
                size: Optional[float] = None, capped: Optional[dict] = None,
                real: Optional[float] = None,
                periods: Optional[List[Tuple[float, float, float]]] = None) -> dict:
    """One series x block against the bar; a night block at the family's `size` (THE NIGHTS
    FIXES: its rewards, floor check and our fills scaled from the pool's x3), cut to `capped`
    (capped_night) where the family's event cap binds, its rewards at `real` of that (THE
    NIGHT REALISATION; its fills are not scaled by it), its markets counted over the payout
    floor in their own `periods` (THE NIGHT FLOOR AFTER THE FACTOR)."""
    name, h0, h1 = block
    hours = set(range(h0, h1))
    capped = capped if (name == NIGHT_BLOCK and size) else None
    sized = size if (name == NIGHT_BLOCK and size and (size != SCAN_SIZE or capped)) else None
    rs, fs = night_scales(sized, capped) if sized else (1.0, 1.0)
    real = real if (name == NIGHT_BLOCK and real and real > 0 and real != 1.0) else None
    pz = window_prize(at_size(row, block, sized, capped, real), block, now_ts, periods)
    st = block_stats(tape.get("rows") or [], hours)
    jr_in, jr_out = jump_rates(tape.get("jrows") or [], hours)
    days = _f(tape.get("days"), TAPE_DAYS) or TAPE_DAYS
    pool, x3 = _f(row.get("pool")), _f(row.get("x3"))
    share = x3 / pool if pool else 0.0                   # the bot's modelled share of the pool at x3
    ct_day = st["ct"] / days
    marks = [m for m in (st["mk"]["24h"], st["mk"]["end"], st["mk"]["settled"]) if m is not None]
    worst = min(marks) if marks else None
    fills_day = FILL_SHARE * share * ct_day * fs
    trading = fills_day * ((worst if worst is not None else 0.0) - BOT_WORSE_C) / 100.0
    net = pz["prize"] + trading
    p, ci = None, None
    evs = st["per_ev"]
    if len(evs) >= 3 and worst is not None:
        nets, wv = [], []
        for _ in range(BOOT_N):
            smp = [rng.choice(evs) for _ in evs]
            w = _worst(sum(v[8] for v in smp), sum(v[9] for v in smp), sum(v[12] for v in smp),
                       sum(v[13] for v in smp), sum(v[14] for v in smp), sum(v[15] for v in smp))
            if w is None:
                continue
            wv.append(w)
            nets.append(pz["prize"] + fills_day * (w - BOT_WORSE_C) / 100.0)
        if nets:
            p = sum(1 for x in nets if x <= 0) / len(nets)
            wv.sort()
            ci = [round(wv[int(0.05 * len(wv))], 2), round(wv[min(len(wv) - 1, int(0.95 * len(wv)))], 2)]
    quiet = quiet_test(jr_in, jr_out)
    ratio = jump_ratio(jr_in, jr_out)
    bar = {"rewards": pz["prize"] >= MIN_REWARD and net > 0, "quiet": bool(quiet),
           "live": pz["windows_left"] >= 1, "data": st["ct"] >= MIN_CONTRACTS}
    return {"block": name, "zero_code": name == NIGHT_BLOCK, **pz, "realisation": real,
            "size": (None if not sized else
                     {"mult": sized, "rewards_x": round(rs, 3), "fills_x": round(fs, 3)} if not capped else
                     {"mult": capped["mult"], "rewards_x": round(rs, 3), "fills_x": round(fs, 3),
                      "family": sized, "event_cap": capped["event_cap"], "event_markets": capped["markets"],
                      "event_listed": capped.get("listed"), "events": capped["events"]}),
            "trading": round(trading, 2), "net": round(net, 2), "net_total": round(net * pz["windows_left"], 2),
            "contracts_day": round(ct_day, 1), "fills_day": round(fills_day, 1),
            "markout": {"edge": _r(st["mk"]["edge"]), "1h": _r(st["mk"]["1h"]), "24h": _r(st["mk"]["24h"]),
                        "end": _r(st["mk"]["end"]), "settled": _r(st["mk"]["settled"]),
                        "worst": _r(worst), "ci90": ci},
            "events": st["events"], "settled_events": st["settled_events"], "thin": st["events"] < 3,
            "jumps": {"in": _r(jr_in), "rest": _r(jr_out), "ratio": _r(ratio)},
            # the window the news lands in (R-261201-12), and what the old OR called it
            "news_in_window": ratio is not None and ratio >= NEWS_RATIO,
            "quiet_or": quiet_test(jr_in, jr_out, ratio_rule=False),
            "p": None if p is None else round(p, 4), "bar": bar, "passes": all(bar.values())}


# NET AFTER THE FAMILY'S TAX (R-261202-05; Jack 2026-12-08: "yes build all five", DAYTIME
# windows only: a night block is judged on its own night record and the pilot's). The scan
# ranked on the tape's net, so on 12/02 twelve of its 23 clean passes were Politics & approval
# blocks, a family whose fills give back 1.25 of its rewards. A day block's figure is now the
# WORSE of its rewards x (1 - its family's measured 30-day trading tax: the review's
# moat/priors.json, the counterfactual's netting) and the tape's net (rewards + the tape's
# trading): the tax already is that family's fills' give-back, so adding the tape's trading on
# top of it would count trading twice. Day blocks rank on it, and one whose figure is not above
# 0 fails the rewards check; the tape's net stays beside it. IMM_IDEAS_TAX_NET=0 ranks on the
# tape's net alone.

def net_kept(sc: dict, tax: Optional[float], on: bool = True) -> None:
    """A scored block's net_kept / net_kept_total / kept_basis (R-261202-05, above);
    a day block whose figure is not above 0 fails the rewards check."""
    sc["net_kept"], sc["net_kept_total"], sc["kept_basis"] = sc["net"], sc["net_total"], "tape"
    sc["rewards_tape"] = sc["bar"]["rewards"]
    if sc["block"] == NIGHT_BLOCK:
        sc["kept_basis"] = "tape (a night block)"
        return
    if not on or tax is None:
        sc["kept_basis"] = "tape (IMM_IDEAS_TAX_NET=0)" if not on else "tape (no tax)"
        return
    kept = sc["prize"] * (1.0 - tax)
    if kept < sc["net"]:
        sc["net_kept"] = round(kept, 2)
        sc["net_kept_total"] = round(kept * sc["windows_left"], 2)
        sc["kept_basis"] = "tax"
    if sc["bar"]["rewards"] and sc["net_kept"] <= 0:
        sc["bar"]["rewards"] = False
        sc["passes"] = False
        sc["rewards_why"] = (f"its family ({sc.get('family') or '?'}) gives back {tax:.2f} of its rewards in "
                             f"trading: rewards x (1 - tax) {kept:+.2f} a window")


def _r(x, n: int = 2):
    return None if x is None else round(x, n)


def bh(ps: List[Optional[float]]) -> List[Optional[float]]:
    """Benjamini-Hochberg q-values (None stays None)."""
    idx = sorted((i for i, p in enumerate(ps) if p is not None), key=lambda i: ps[i])
    m = len(idx)
    q: List[Optional[float]] = [None] * len(ps)
    run = 1.0
    for rank in range(m, 0, -1):
        i = idx[rank - 1]
        run = min(run, ps[i] * m / rank)
        q[i] = round(run, 4)
    return q


# ---- our own record, and the vetoes ------------------------------------------------

OWN_VETO_DAYS = 3              # quoted at least this many days and lost: vetoed


def own_history(series: set) -> Dict[str, dict]:
    """Our own record on each series from the dashboard's day archive (every
    ET day since 7/12): the days we quoted it (rewards or fills), modelled
    rewards, trading marked at the last trade -- carry included, so a
    position held after the quoting stopped still counts -- and the net."""
    adir = os.path.join(CACHE_DIR, "day_archive")
    out: Dict[str, dict] = {}
    try:
        names = sorted(n for n in os.listdir(adir) if n.endswith(".json"))
    except OSError:
        return out
    for n in names:
        try:
            with open(os.path.join(adir, n), encoding="utf-8") as fh:
                b = json.load(fh)
            f = list(b.get("f") or [])
            ir, ip, ifl = f.index("rew"), f.index("pnl"), f.index("fills")
        except (OSError, ValueError, AttributeError):
            continue
        hit: Dict[str, List[float]] = {}
        for t, row in (b.get("m") or {}).items():
            s = t.split("-")[0]
            if s in series and isinstance(row, list) and len(row) > max(ir, ip, ifl):
                h = hit.setdefault(s, [0.0, 0.0, 0.0])
                h[0] += _f(row[ir])
                h[1] += _f(row[ip])
                h[2] += _f(row[ifl])
        for s, (rew, pnl, fl) in hit.items():
            o = out.setdefault(s, {"days": 0, "first": None, "last": None, "rew": 0.0, "pnl": 0.0, "fills": 0})
            if rew > 0 or fl > 0:
                o["days"] += 1
                o["first"] = o["first"] or n[:10]
                o["last"] = n[:10]
            o["rew"] += rew
            o["pnl"] += pnl
            o["fills"] += int(fl)
    for o in out.values():
        o["net"] = round(o["rew"] + o["pnl"], 2)
        o["rew"], o["pnl"] = round(o["rew"], 2), round(o["pnl"], 2)
    return out


def veto(row: dict, own: Optional[dict]) -> Optional[str]:
    """Why a passing block must not be offered, or None:
      - we quoted the series OWN_VETO_DAYS+ days and it lost (MEASURED beats
        the tape's model);
      - the unquoted scan passes it because a live feed settles it: whoever
        watches the feed prices the market first, which the tape's average
        maker does not show."""
    if own and own.get("days", 0) >= OWN_VETO_DAYS and own.get("net", 0.0) < 0:
        return (f"we quoted it {own['days']} days ({own['first']} to {own['last']}): net {own['net']:+.2f} "
                f"(rewards {own['rew']:+.2f} modelled, trading {own['pnl']:+.2f} at last trade)")
    if row.get("call") == "PASS" and str(row.get("why") or "").startswith("a live feed"):
        return f"the unquoted scan passes it: {row['why']}"
    return None


# ---- our own record inside a block's hours (2026-12-06) ------------------------------
#
# Jack 2026-12-06: "evaluate markets only based on their night time behaviors, be open to
# all markets even if they're normally blocked given nighttime is different". A night
# block's veto reads our own record INSIDE its hours alone, never the all-day one (the
# all-day record stays on the row as "own_all_day", for reading):
#   rewards  our modelled accrual in those hours (reward_est_hourly_cache.json in the
#            status dir: market -> UTC hour -> $, imm_reward_recon's), before any floor;
#   trading  our fills in those hours (fills_*.jsonl, from 2026-09-06; every fill the
#            logger kept is the bot's own), each marked to its market's newest day-archive
#            end mark (mk1: the settlement once settled); a market with no mark is left
#            out of the P&L and counted as "unmarked".
# A night is a day: an ET date with rewards or fills inside the hours. The live-feed
# veto rests on the all-day scan's call, so a night block does not take it; the live
# source still shows in its stop line. Every block is information on Jack's call: the
# bot's NIGHT_OPEN admits a family member whatever its day blocks.


def _archive_marks(tickers: set) -> Dict[str, float]:
    """ticker -> its newest end mark in cents (the day archive's mk1)."""
    adir = os.path.join(CACHE_DIR, "day_archive")
    out: Dict[str, float] = {}
    try:
        names = sorted((n for n in os.listdir(adir) if n.endswith(".json")), reverse=True)
    except OSError:
        return out
    left = set(tickers)
    for n in names:
        if not left:
            break
        try:
            with open(os.path.join(adir, n), encoding="utf-8") as fh:
                b = json.load(fh)
            f = list(b.get("f") or [])
            im = f.index("mk1")
        except (OSError, ValueError, AttributeError):
            continue
        for t, row in (b.get("m") or {}).items():
            if t in left and isinstance(row, list) and len(row) > im and row[im] is not None:
                out[t] = _f(row[im])
                left.discard(t)
    return out


def own_block_history(series: set, block: Tuple[str, int, int], status_dir: str,
                      by_day: bool = False) -> Dict[str, dict]:
    """Our own record on each series inside the block's ET hours only (see above):
    {"days" (nights), "first", "last", "rew", "pnl", "net", "fills", "contracts",
    "unmarked", "hours"}; a series we never quoted in those hours is left out.
    by_day adds "by_day": {ET date: [rew, pnl, fills, unmarked]} (member_sizes)."""
    _name, h0, h1 = block
    hours = f"{h0:02d}-{h1:02d} ET"

    def inside(ts: float) -> Optional[str]:
        et = datetime.fromtimestamp(ts, timezone.utc).astimezone(ET)
        return et.date().isoformat() if h0 <= et.hour < h1 else None

    rew: Dict[Tuple[str, int], float] = {}
    try:
        with open(os.path.join(status_dir, "reward_est_hourly_cache.json"), encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    for v in (cache.values() if isinstance(cache, dict) else ()):
        for t, hrs in ((v or {}).get("markets") or {}).items() if isinstance(v, dict) else ():
            if t.split("-")[0] in series and isinstance(hrs, dict):
                for h, x in hrs.items():
                    try:
                        rew[(t, int(h))] = _f(x)
                    except (TypeError, ValueError):
                        continue
    out: Dict[str, dict] = {}
    days: Dict[str, set] = defaultdict(set)

    def slot(s: str) -> dict:
        return out.setdefault(s, {"days": 0, "first": None, "last": None, "rew": 0.0, "pnl": 0.0,
                                  "fills": 0, "contracts": 0.0, "unmarked": 0, "hours": hours})

    def day_of(o: dict, d: str) -> list:
        return o.setdefault("by_day", {}).setdefault(d, [0.0, 0.0, 0, 0])
    for (t, h), x in rew.items():
        d = inside(h * 3600 + 1800)
        if d is not None and x > 0:
            s = t.split("-")[0]
            slot(s)["rew"] += x
            days[s].add(d)
            if by_day:
                day_of(out[s], d)[0] += x
    fills = []
    for path in sorted(glob.glob(os.path.join(status_dir, "fills_*.jsonl"))):
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    t = str(r.get("ticker") or "")
                    s = str(r.get("series") or t.split("-")[0])
                    if s not in series or "pos_after" not in r:
                        continue
                    d = inside(_f(r.get("ts")))
                    if d is not None:
                        fills.append((s, t, d, _f(r.get("pos_after")) - _f(r.get("pos_before")),
                                      _f(r.get("yes_price_cents"))))
        except OSError:
            continue
    marks = _archive_marks({f[1] for f in fills})
    for s, t, d, dq, px in fills:
        o = slot(s)
        o["fills"] += 1
        o["contracts"] += abs(dq)
        days[s].add(d)
        bd = day_of(o, d) if by_day else None
        if bd is not None:
            bd[2] += 1
        if t in marks:
            o["pnl"] += dq * (marks[t] - px) / 100.0
            if bd is not None:
                bd[1] += dq * (marks[t] - px) / 100.0
        else:
            o["unmarked"] += 1
            if bd is not None:
                bd[3] += 1
    for s, o in out.items():
        ds = sorted(days[s])
        o["days"] = len(ds)
        o["first"], o["last"] = (ds[0], ds[-1]) if ds else (None, None)
        o["rew"], o["pnl"] = round(o["rew"], 2), round(o["pnl"], 2)
        o["net"] = round(o["rew"] + o["pnl"], 2)
        o["contracts"] = round(o["contracts"], 2)
    return out


def veto_block(own: Optional[dict]) -> Optional[str]:
    """A night block's veto: we quoted the series OWN_VETO_DAYS+ nights inside the block's
    hours and it lost there (rewards modelled, fills marked). The day's record and the
    live-feed call are not read (Jack 2026-12-06: night evidence only)."""
    if own and own.get("days", 0) >= OWN_VETO_DAYS and own.get("net", 0.0) < 0:
        return (f"we quoted it {own['days']} nights {own.get('hours', '')} ({own['first']} to {own['last']}): "
                f"net {own['net']:+.2f} (rewards {own['rew']:+.2f} modelled, trading {own['pnl']:+.2f} on "
                f"{own['fills']} fills marked to date)")
    return None


# ---- picked off in our own book (R-261129-06) ----------------------------------------
#
# 11/29: the scan's two best passes were KXOPENSOURCESHARE 07-12 and 12-17 ET, on a 64-day
# record of our own that was in profit, while the bot was being picked off on it that same
# day (the event most picked off in the toxic-halts sink; its 5-minute mark-out that day far
# past -5c a contract), and Jack stopped it that afternoon (fb547b9). A 64-day average hides
# a pick-off run that is on now. So every scored series carries two numbers from our own
# book (R-261129-06, approved by Jack 2026-12-07):
#   pickoffs_3d  the bot's pick-off rows (toxic_halts_<utc>.jsonl, "kind": "pickoff": a
#                fill of ours that its mark ran 5c+ against inside the bot's 5-minute
#                confirm) whose fill falls in the PICKOFF_DAYS ET days before today or
#                today so far. An exempt series' rows count: the exemption spares it the
#                halt, not the pick-off;
#   m5_7d        our fills' 5-minute mark-out, c a contract (+ = good for us), over the
#                M5_DAYS ET days before today and today so far: every maker fill in
#                fills_<utc>.jsonl (imm_quoted_windows.load_fills) at the dashboard's own
#                5-minute mark (markouts_h.json, taken from the marks sink's position
#                snapshots: the m5 of the day archive and of the review's since-live table,
#                not derived again). Pads and takers are left out, as the dashboard leaves
#                them; None with no marked fill.
# A block whose series has pickoffs_3d > 0 or m5_7d <= M5_VETO_C is vetoed, "picked off in
# our own book", ahead of any other veto it has. A 00-07 ET block counts both inside its own
# hours only (Jack 2026-12-06: night evidence only); the all-day numbers ride along as
# "pickoffs_all_day", for reading. Each sink is read once a run, through imm_logfiles (a .gz
# day counts). A failed read vetoes nothing on what it could not read, and says so: the run's
# "pickoffs" errors, and None in the rows. IMM_IDEAS_PICKOFF_VETO=0 turns the veto off; the
# numbers are still read and shown.

PICKOFF_DAYS = 3               # ET days of the bot's pick-off rows before today (and today so far)
M5_DAYS = 7                    # ET days of our fills' 5-minute mark-out before today (and today so far)
M5_VETO_C = -5.0               # c a contract at 5 minutes: this or worse is picked off
PICKOFF_REASON = "picked off in our own book"
PICKOFF_ALL_DAY = "all day"


def _et_midnight_before(now_ts: float, days: int) -> float:
    """ET midnight `days` days before now's ET date."""
    d = datetime.fromtimestamp(now_ts, ET).date() - timedelta(days=days)
    return datetime(d.year, d.month, d.day, tzinfo=ET).timestamp()


def _jsonl_rows(path: str):
    """The dict rows of a jsonl day file, plain or .gz (imm_logfiles)."""
    import imm_logfiles
    with imm_logfiles.open_text(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def own_pickoffs(series: set, now_ts: float, status_dir: str, cache_dir: str) -> Tuple[Dict[str, dict], dict]:
    """Our own book on each series (see above), every sink read once for all of them:
    ({series: {scope: {"pickoffs_3d", "m5_7d", "m5_cts", "fills"}}}, what was read), the
    scopes "all day" and NIGHT_BLOCK (its hours only). A series with nothing in either
    window is left out: pickoff_numbers() fills it in."""
    import imm_logfiles
    import imm_quoted_windows
    t0 = time.time()
    since3, since7 = _et_midnight_before(now_ts, PICKOFF_DAYS), _et_midnight_before(now_ts, M5_DAYS)
    _nb, nh0, nh1 = next(b for b in BLOCKS if b[0] == NIGHT_BLOCK)
    meta = {"since_3d": datetime.fromtimestamp(since3, ET).isoformat(),
            "since_7d": datetime.fromtimestamp(since7, ET).isoformat(),
            "toxic_files": 0, "pickoffs": 0, "fills": 0, "marked": 0, "errors": [],
            "ok_3d": True, "ok_7d": True}
    acc: Dict[str, Dict[str, list]] = {}           # series -> scope -> [pick-offs, m5 $, m5 cts, fills]

    def slots(s: str, t: float):
        a = acc.setdefault(s, {})
        yield a.setdefault(PICKOFF_ALL_DAY, [0, 0.0, 0.0, 0])
        if nh0 <= datetime.fromtimestamp(t, ET).hour < nh1:
            yield a.setdefault(NIGHT_BLOCK, [0, 0.0, 0.0, 0])

    # the pick-offs: every toxic_halts day file from since3's UTC day to now's
    u0 = datetime.fromtimestamp(since3, timezone.utc).date().isoformat()
    u1 = datetime.fromtimestamp(now_ts, timezone.utc).date().isoformat()
    for _d, p in imm_logfiles.day_files(status_dir, "toxic_halts", "jsonl", u0, u1):
        meta["toxic_files"] += 1
        try:
            for r in _jsonl_rows(p):
                if r.get("kind") != "pickoff":
                    continue
                t = _f(r.get("fill_ts")) or _f(r.get("ts"))
                s = str(r.get("ticker") or r.get("event") or "").split("-")[0]
                if s in series and since3 <= t <= now_ts:
                    meta["pickoffs"] += 1
                    for a in slots(s, t):
                        a[0] += 1
        except Exception as e:  # noqa: BLE001 -- a bad day file: said so, the rest still counts
            meta["ok_3d"] = False
            meta["errors"].append(f"{os.path.basename(p)}: {type(e).__name__}: {str(e)[:120]}")
    # the 5-minute mark-out: our maker fills at the dashboard's own 5-minute marks
    try:
        with open(os.path.join(cache_dir, "markouts_h.json"), encoding="utf-8") as fh:
            mkh = json.load(fh)
        if not isinstance(mkh, dict):
            raise ValueError(f"a {type(mkh).__name__}, not a dict")
    except (OSError, ValueError) as e:
        mkh = None
        meta["ok_7d"] = False
        meta["errors"].append(f"markouts_h.json (the dashboard's 5-minute marks): {type(e).__name__}: "
                              f"{str(e)[:120]}")
    if mkh is not None:
        try:
            fills = imm_quoted_windows.load_fills(status_dir, since7, now_ts)
        except Exception as e:  # noqa: BLE001
            fills = []
            meta["ok_7d"] = False
            meta["errors"].append(f"fills: {type(e).__name__}: {str(e)[:120]}")
        for f in fills:
            if f["s"] not in series or f["pad"] or f["taker"]:
                continue
            meta["fills"] += 1
            mo = (mkh.get(f["id"]) or {}).get("m5")
            mark = _f(mo[0], None) if isinstance(mo, (list, tuple)) and mo else None
            if mark is not None:
                meta["marked"] += 1
            for a in slots(f["s"], f["ts"]):
                a[3] += 1
                if mark is not None:
                    a[1] += (1.0 if f["side"] == "bid" else -1.0) * (mark - f["px"]) * f["n"] / 100.0
                    a[2] += f["n"]
    out: Dict[str, dict] = {}
    for s, by in acc.items():
        out[s] = {k: {"pickoffs_3d": a[0] if (a[0] or meta["ok_3d"]) else None,
                      "m5_7d": round(a[1] / a[2] * 100.0, 2) if a[2] > 0 else None,
                      "m5_cts": round(a[2], 1) if meta["ok_7d"] else None, "fills": a[3]}
                  for k, a in by.items()}
    meta["secs"] = round(time.time() - t0, 2)
    return out, meta


def pickoff_numbers(po: Dict[str, dict], meta: dict, series: str, scope: str) -> dict:
    """A series' own-book numbers in one scope ("all day" or NIGHT_BLOCK): 0 pick-offs
    and no mark-out when it has none, None for what a failed read could not see."""
    got = (po.get(series) or {}).get(scope)
    if got is not None:
        return dict(got)
    return {"pickoffs_3d": 0 if meta.get("ok_3d", True) else None, "m5_7d": None,
            "m5_cts": 0.0 if meta.get("ok_7d", True) else None, "fills": 0}


def pickoff_veto(sc: dict) -> Optional[str]:
    """The block's pick-off veto (R-261129-06), or None: its series picked off in our own
    book -- pickoffs_3d > 0 or m5_7d <= M5_VETO_C -- in the block's scope."""
    n, m5 = sc.get("pickoffs_3d"), sc.get("m5_7d")
    why = []
    if n:
        why.append(f"{n} pick-off{'' if n == 1 else 's'} in {PICKOFF_DAYS} ET days and today (toxic-halts sink)")
    if m5 is not None and m5 <= M5_VETO_C:
        why.append(f"5-minute mark-out {m5:+.2f}c a contract on {_f(sc.get('m5_7d_cts')):,.0f} contracts "
                   f"over {M5_DAYS} ET days and today")
    if not why:
        return None
    hours = sc.get("pickoff_hours")
    return PICKOFF_REASON + (f" {hours}" if hours and hours != PICKOFF_ALL_DAY else "") + ": " + ", ".join(why)


def _pickoff_words(n, m5, cts) -> str:
    pk = "n/a (read failed)" if n is None else str(n)
    if m5 is not None:
        mk = f"{m5:+.2f}c on {_f(cts):,.0f} cts"
    else:
        mk = "n/a (read failed)" if cts is None else "n/a (no marked fill)"
    return f"pick-offs 3d {pk}, m5 7d {mk}"


def pickoff_text(sc: dict) -> str:
    """The block's own-book numbers in a few words (the PASS line, the review's record
    column); "" for a row scored before they existed."""
    hours = sc.get("pickoff_hours")
    if not hours:
        return ""
    txt = _pickoff_words(sc.get("pickoffs_3d"), sc.get("m5_7d"), sc.get("m5_7d_cts"))
    if hours == PICKOFF_ALL_DAY:
        return txt
    a = sc.get("pickoffs_all_day") or {}
    return f"{hours}: {txt}; all day: " + _pickoff_words(a.get("pickoffs_3d"), a.get("m5_7d"), a.get("m5_cts"))


# ---- stops: the bot's own block, and Jack's dated word --------------------------
#
# 11/27 (R-261127-06): six of the ten blocks that passed were CPI markets, which
# Jack stopped on 11/11 (4a2d4eb, "stop quoting CPI"); the scan showed their old
# record as if they were live. A stop can be re-opened, so a stopped block is
# still offered, but every block says what stopped it and when, and the clean
# ones come first. The facts, each one certain or left out:
#   blocked   the gap scan's verdict (blocklisted / frozen), which comes from
#             the bot's own rules (imm_quote_gaps runs them);
#   pattern   the bot's default series block pattern that takes the name, read
#             from incentive_mm.py as text (_series_block_default is cut out and
#             parsed, never imported); the bot has other block rules too
#             (prefixes, company KPIs, Carbon Arc families), so no pattern does
#             not mean not blocked;
#   decision  the newest commit subject that names the series -- else its
#             block pattern's word -- and quotes Jack with a stop word inside
#             his quote ("(Jack 2026-11-11: "stop quoting CPI")"): a test fix
#             that says "ended", or a re-open that says "block", is not one.
#
# EVERY QUOTE OF JACK'S, NOT ONLY THE FIRST (12/06, Jack: "Yes, fix it"). Until
# 12/06 only the quote right after "Jack DATE:" was read, and a subject often
# gives his words in a run: "why is X quoting", then "Yes, take it off". So the
# review offered KXEIACRUDEW as an add (2d23c19: "Build a fair, then list",
# "dont quote, realtime pickoff risk?"), and KXONIONACT, KXNERIVISITS,
# KXNEXTSPEAKER and four of the ten 12/02 one-off cuts had no dated decision. A
# run goes on through a short joiner (", ", ", then ", "; ", " -> ", " / ",
# " and ", " + ", and "; 2026-11-24: " for a later day). A string after ", on ",
# ", to ", ", answering ", ", after " or " -- " is what he answered (a card,
# Claude's question, his own earlier message) or the commit's own text: not read.
# The first quote of a run speaks for every series the subject names, as before.
# A later one names the market it means, or -- naming no ticker, since it often
# answers for one part of a change ("Build a fair, then list" was KXINXEVENT's)
# -- counts only where the commit's own words name the series itself (not one
# of its events) in a clause that takes it out ("KXEIACRUDEW out of the graduate
# family"; "named events -- KX30YMORTW-26DEC03 ... out two days before their end"
# is an event's exit, not the series').

BOT_SRC = os.environ.get("IMM_IDEAS_BOT_SRC",
                         os.path.join(os.path.dirname(os.path.abspath(__file__)), "incentive_mm.py"))
REPO_DIR = os.path.dirname(os.path.abspath(__file__))
STOP_LOOKBACK_DAYS = 180
_JACK_QUOTE = re.compile(r'Jack (\d{4}-\d{2}-\d{2}):\s*"([^"]+)"')
_JACK_MORE = re.compile(r'\s*(?:,\s*then|;\s*then|,|;|->|/|\+|\band\b|\bthen\b)\s*'
                        r'(?:(\d{4}-\d{2}-\d{2}):\s*)?"([^"]+)"')
_STOP_WORDS = re.compile(
    r"\b(stop|stops|stopped|stopping|don'?t quote|do not quote|not quote|no longer|block|blocks|blocked|"
    r"blocklist|turn \w+ off|turn off|off|pause|paused|pull|pulled|kill|halt|halted|ended|retire|retired|"
    r"remove|removed|unwind|exit|decline|declined)\b", re.IGNORECASE)     # "Decline KXACTBLUETOP", 12/27
_TICKER = re.compile(r"(?<![A-Z0-9])KX[A-Z0-9]{2,}")
_OUT_WORDS = re.compile(                            # the commit's own words for taking a series out
    r"\b(?:block\w*|cut|out|drop\w*|dark|stop\w*|off|pause\w*|pull\w*|kill\w*|halt\w*|ended|retire\w*|"
    r"remov\w*|exclud\w*|unwind\w*|exit\w*|no new orders)\b", re.IGNORECASE)


def jack_quotes(subj: str) -> List[Tuple[str, str, int]]:
    """Jack's quotes in a commit subject: (date said, words, k), k = 0 for the
    quote right after "Jack DATE:" and 1, 2, ... for each that follows it in
    the same run."""
    out: List[Tuple[str, str, int]] = []
    for m in _JACK_QUOTE.finditer(subj):
        said, k, pos = m.group(1), 0, m.end()
        out.append((said, m.group(2), 0))
        while True:
            n = _JACK_MORE.match(subj, pos)
            if not n:
                break
            k += 1
            said = n.group(1) or said
            out.append((said, n.group(2), k))
            pos = n.end()
    return out


def _clauses(subj: str) -> List[str]:
    """The subject cut at every ";" outside quotes and parentheses."""
    out: List[str] = []
    cur: List[str] = []
    depth, inq = 0, False
    for ch in subj:
        if ch == '"':
            inq = not inq
        elif not inq and ch == "(":
            depth += 1
        elif not inq and ch == ")":
            depth = max(0, depth - 1)
        elif ch == ";" and not inq and depth == 0:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur))
    return out


def _says_out(subj: str, own: Callable[[str], bool]) -> bool:
    """The commit's own words -- every quoted string taken out -- name the
    series (`own`) in a clause that takes it out."""
    for c in _clauses(subj):
        words = re.sub(r'"[^"]*"', '""', c)
        if own(words) and _OUT_WORDS.search(words):
            return True
    return False


# A STOP JACK RE-OPENED IS NO STOP (12/10). KXCPICOREYOY read "Jack stopped it" -- 4a2d4eb,
# 11/11: "stop quoting CPI" -- in the gap scan's stop column, the not-enrolled page's DON'T
# QUOTE and the plan checks for the two weeks after he re-opened it: beca42d, 11/28, his
# "do 3,4,5" on a commit whose own words are "IMM_CPI_PILOT_UNTIL=2099-... re-opens
# KXCPICOREYOY". The reader took his newest stop and never looked at what came after it.
# Now a stop stands only while no LATER commit carries his re-open of the same series, read
# as narrowly as the stop is:
#   - a commit after the newest stop of the series (by either route: its name, or its
#     block's word), quoting Jack on the stop's date or later;
#   - that quote is no stop itself and names no market but the series. "un-block",
#     "un-stop", "un-pause" and "un-halt" are no stop words, for the stop either (_UN_STOP:
#     "un-block KXFOO" read as his stop of it);
#   - and EITHER his own words re-open it -- an in-word (_IN_JACK: re-open, back in / on,
#     unblock, un-stop, unpause, resume, relight, quote ... again, start quoting) beside the
#     series' own name, or, naming no ticker, beside its block's word ("quote CPI again")
#     -- OR his word approves a commit whose own words (quotes taken out) put an in-word
#     beside the series' own name ("re-opens KXCPICOREYOY"). The commit's own words are
#     read for the name only, never the block's word: "core CPI re-opens" is not headline
#     CPI's. Nor are its "relight" / "relit" / "resume" read: a wave relights when Kalshi
#     lists it again, and a guard resumes; neither is his word.
# "Beside" is within three words in one clause (_clauses), with no negation or out-word
# between and no negation just before: "does not re-open KXFOO" and "KXFOO stays out, back
# in March" are not re-opens. An event of the series ("KXFOO-26DEC back on") is not the
# series. stop_facts then reads no decision and, beside a block the bot still applies (a
# pilot's blackout), says who re-opened it after which stop; a hand cut in the bot's code
# still speaks (it is live code). IMM_IDEAS_REOPEN=0: the newest stop alone, and every stop
# word, as before.
_IN_JACK = re.compile(
    r"\b(?:re-?open\w*|back (?:in|on)|un-?block\w*|un-?stop\w*|un-?paus\w*|resum\w*|re-?enabl\w*|"
    r"re-?admit\w*|re-?light\w*|re-?lit|start\w* quoting|quot\w*(?:\W+[\w$.-]+){0,3}?\W+again|"
    r"open to quoting)\b", re.IGNORECASE)
_IN_OWN = re.compile(
    r"\b(?:re-?open\w*|back (?:in|on)|un-?block\w*|un-?stop\w*|un-?paus\w*|re-?enabl\w*|re-?admit\w*|"
    r"start\w* quoting|quot\w*(?:\W+[\w$.-]+){0,3}?\W+again)\b", re.IGNORECASE)
_NEG = re.compile(r"\b(?:not|never|no|nor|cannot|without|\w+n't|dont|doesnt|didnt|wont|cant|isnt|arent|"
                  r"wasnt|shouldnt|wouldnt|couldnt)\b", re.IGNORECASE)
_GAP_WORD = re.compile(r"[\w$.'/-]+")
BESIDE_WORDS = 3


def _beside(text: str, name: Callable[[str], object], in_rx: "re.Pattern") -> Optional[str]:
    """The words where an in-word (`in_rx`) stands beside the name (`name`: a
    finditer) in `text`: at most BESIDE_WORDS words apart (or overlapping), with
    no negation or out-word between and no negation in the few words before.
    None when there is no such place."""
    names = list(name(text))
    if not names:
        return None
    for im in in_rx.finditer(text):
        for nm in names:
            a, b = (im, nm) if im.start() <= nm.start() else (nm, im)
            gap = text[a.end():b.start()] if a.end() < b.start() else ""
            if len(_GAP_WORD.findall(gap)) > BESIDE_WORDS or _NEG.search(gap) or _OUT_WORDS.search(gap):
                continue
            lead = " ".join(_GAP_WORD.findall(text[:a.start()])[-3:])
            if _NEG.search(lead):
                continue
            return text[a.start():max(a.end(), b.end())].strip()
    return None


_UN_STOP = re.compile(r"\bun-(?:block|stop|paus|halt)\w*", re.IGNORECASE)


def _reopen_on() -> bool:
    return os.environ.get("IMM_IDEAS_REOPEN", "1") != "0"


def _is_stop_quote(q: str) -> bool:
    """A quote with a stop word, not counting the one inside a hyphenated re-open
    word ("un-block KXFOO" holds "block"; "unblock" never matched). With
    IMM_IDEAS_REOPEN=0 any stop word, as before."""
    return bool(_STOP_WORDS.search(_UN_STOP.sub(" ", q) if _reopen_on() else q))


def _first_stop(subj: str, hit: Callable[[str], object], own: Callable[[str], bool]) -> Optional[Tuple[str, str]]:
    """(date said, words) of the first quote of Jack's in the subject that stops the
    series (stop_decision's rule), or None."""
    if not hit(subj):
        return None
    for said, q, k in jack_quotes(subj):
        if not _is_stop_quote(q):
            continue
        if k == 0 or hit(q) or (not _TICKER.search(q) and _says_out(subj, own)):
            return said, q
    return None


def _reopen_in(subj: str, series: str, keyword: Optional[str], itself: "re.Pattern") -> Optional[dict]:
    """Jack's re-open of the series in one commit subject (see above), or None:
    {"said", "quote", "how", "words", "by_word"} -- words = the commit's own words
    that re-open it when his quote approves them; by_word = his words name only
    the block's word. `itself` matches the series' own name (not an event of it)."""
    if not itself.search(subj) and not (keyword and keyword in subj):
        return None
    own_words = None
    for said, q, _k in jack_quotes(subj):
        if _is_stop_quote(q):
            continue
        if itself.search(q):
            if _beside(q, itself.finditer, _IN_JACK):
                return {"said": said, "quote": q[:160], "how": "his words name it", "words": None,
                        "by_word": False}
        elif keyword and not _TICKER.search(q):
            if _beside(q, re.compile(re.escape(keyword)).finditer, _IN_JACK):
                return {"said": said, "quote": q[:160], "how": f"his words name its block's word {keyword}",
                        "words": None, "by_word": True}
        if _TICKER.search(itself.sub(" ", q)):
            continue                                   # his word is about another market
        if own_words is None:
            own_words = ""
            for c in _clauses(subj):
                w = _beside(re.sub(r'"[^"]*"', '""', c), itself.finditer, _IN_OWN)
                if w:
                    own_words = w
                    break
        if own_words:
            return {"said": said, "quote": q[:160], "how": "the commit re-opens it on his word",
                    "words": own_words[:160], "by_word": False}
    return None


def bot_block_patterns(path: Optional[str] = None) -> Tuple[List[str], Optional[str]]:
    """The bot's default series block patterns (the default of
    IMM_BLOCK_SERIES_PATTERNS: every string in _series_block_default, both
    branches, split on commas; its docstring and anything that is not a regex
    left out). ([], why) when the file or the function is not there."""
    import ast
    path = path or BOT_SRC
    try:
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        m = re.search(r"^def _series_block_default\(.*?(?=^\S)", src, re.M | re.S)
        if not m:
            return [], "no _series_block_default in the bot's source"
        fn = ast.parse(m.group(0)).body[0]
    except (OSError, SyntaxError, ValueError, IndexError) as e:
        return [], f"{type(e).__name__}: {str(e)[:120]}"
    body = fn.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
        body = body[1:]                                 # the docstring
    consts = sorted(((n.lineno, n.col_offset, n.value) for st in body for n in ast.walk(st)
                     if isinstance(n, ast.Constant) and isinstance(n.value, str)), key=lambda c: c[:2])
    out: List[str] = []
    for _, _, v in consts:                              # in source order
        for p in v.split(","):
            p = p.strip()
            try:
                if p and p not in out:
                    re.compile(p)
                    out.append(p)
            except re.error:
                continue
    return out, None


def git_subjects(repo: Optional[str] = None, days: int = STOP_LOOKBACK_DAYS) -> Tuple[List[Tuple[str, str, str]], Optional[str]]:
    """(sha, date, subject) newest first over the last `days`, from one git log."""
    import subprocess
    try:
        r = subprocess.run(["git", "-C", repo or REPO_DIR, "log", f"--since={days} days ago",
                            "--format=%h%x09%ad%x09%s", "--date=short"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        return [], f"{type(e).__name__}: {str(e)[:120]}"
    if r.returncode != 0:
        return [], f"git log exit {r.returncode}: {(r.stderr or '').strip()[:120]}"
    rows = [tuple(ln.split("\t", 2)) for ln in r.stdout.splitlines() if ln.count("\t") >= 2]
    return rows, None


def _stop_keyword(pattern: Optional[str], series: str) -> Optional[str]:
    """The longest capital run (3+) of a block pattern found in the series
    name: "(?!.*PARTYCOMBO$).*CPI.*" -> "CPI" for KXCPIYOY."""
    if not pattern:
        return None
    runs = sorted(set(re.findall(r"[A-Z0-9]{3,}", pattern)), key=len, reverse=True)
    return next((r for r in runs if r in series), None)


def stop_record(series: str, keyword: Optional[str], commits: List[Tuple[str, str, str]]
                ) -> Tuple[Optional[dict], Optional[dict]]:
    """(stop, re-open). stop: the newest commit subject that names the series
    (else carries its block pattern's word) and quotes Jack with a stop word in
    the quote: the first quote of a run, or a later one that names the series,
    or a later one that names no ticker where the commit's own words take the
    series out. re-open: the newest later commit that carries his re-open of
    it (_reopen_in), which supersedes the stop; None when none does, or with
    IMM_IDEAS_REOPEN=0. `commits` newest first (git_subjects)."""
    tok = re.compile(rf"(?<![A-Z0-9]){re.escape(series)}(?![A-Z0-9])")
    itself = re.compile(rf"(?<![A-Z0-9]){re.escape(series)}(?![A-Z0-9-])")   # the series, not an event of it
    tries = [("names it", tok.search, itself.search)]
    if keyword:
        tries.append((f"its block's word {keyword}", lambda s: keyword in s, lambda s: keyword in s))
    stop = None
    for how, hit, own in tries:
        for sha, d, subj in commits:
            h = _first_stop(subj, hit, own)
            if h:
                stop = {"sha": sha, "date": d, "said": h[0], "quote": h[1][:160], "how": how}
                break
        if stop:
            break
    if stop is None or not _reopen_on():
        return stop, None
    # Oldest first: each stop stands (by its route) until a later re-open dated on or after
    # it lifts it. A re-open in his words of the name, or the commit's of the name, lifts
    # both routes; one in his words of the block's word lifts only a stop by that word.
    standing: Dict[str, str] = {}
    reopen = None
    for sha, d, subj in reversed(commits):
        hs = [(how, _first_stop(subj, hit, own)) for how, hit, own in tries]
        if any(h for _how, h in hs):
            standing.update({how: h[0] for how, h in hs if h})
            continue                                    # a stop's own commit re-opens nothing
        if not standing:
            continue
        r = _reopen_in(subj, series, keyword, itself)
        if not r:
            continue
        lifts = [how for how, *_x in tries if not r["by_word"] or how != tries[0][0]]
        if any(how in standing for how in lifts) and \
                all(r["said"] >= standing[how] for how in lifts if how in standing):
            for how in lifts:
                standing.pop(how, None)
            reopen = dict(r, sha=sha, date=d)
    return stop, (None if standing else reopen)


def stop_decision(series: str, keyword: Optional[str], commits: List[Tuple[str, str, str]]) -> Optional[dict]:
    """Jack's dated stop of the series that stands (stop_record): None when there
    is none, or a later commit re-opened it."""
    stop, reopen = stop_record(series, keyword, commits)
    return None if reopen else stop


def _env_default_list(src: str, name: str) -> List[str]:
    """The default string of the os.environ.get() that the module-level
    `NAME = ...` statement of the bot reads, split on commas ([] if not found).
    Read as text and parsed with ast, never imported."""
    import ast
    m = re.search(rf"^{re.escape(name)}\s*=.*?(?=^\S)", src, re.M | re.S)
    if not m:
        return []
    try:
        tree = ast.parse(m.group(0))
    except SyntaxError:
        return []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "get" and len(n.args) >= 2 \
                and isinstance(n.args[1], ast.Constant) and isinstance(n.args[1].value, str):
            return [p.strip() for p in n.args[1].value.split(",") if p.strip()]
    return []


def _bot_src(path: Optional[str] = None) -> Tuple[str, Optional[str]]:
    try:
        with open(path or BOT_SRC, encoding="utf-8", errors="replace") as fh:
            return fh.read(), None
    except OSError as e:
        return "", f"{type(e).__name__}: {str(e)[:120]}"


def code_notes(lines: List[str], tokens: List[str], limit: int = 2) -> List[Tuple[int, str]]:
    """Comment lines of the bot that name one of `tokens` (the series first, then
    its exclusion prefix): (line number, the note with the comment lines either
    side of it, cut to about 260 characters round the name)."""
    out: List[Tuple[int, str]] = []
    seen: set = set()
    for tok in [t for t in tokens if t]:
        rx = re.compile(rf"(?<![A-Z0-9]){re.escape(tok)}")
        for i, l in enumerate(lines):
            s = l.strip()
            if i in seen or not s.startswith("#") or not rx.search(s):
                continue
            seen.add(i)
            run = [s]
            if i > 0 and lines[i - 1].strip().startswith("#"):
                run.insert(0, lines[i - 1].strip())
            if i + 1 < len(lines) and lines[i + 1].strip().startswith("#"):
                run.append(lines[i + 1].strip())
            txt = " ".join(x.lstrip("#").strip() for x in run)
            k = rx.search(txt)
            a = max(0, (k.start() if k else 0) - 90)
            out.append((i + 1, ("..." if a else "") + txt[a:a + 320].strip()))
            if len(out) >= limit:
                return out
    return out


# THE BOT'S OTHER STOPS (12/03; the 12/02 review, Jack: "Also fix the review"). The
# review offered the two DDR5 spot-price monthlies as "a $1,356/day program nobody
# decided on": git log named no DDR5 commit. But the bot had rejected them on 9/02 in
# a code note -- "KXDDR5EMS/MS (Ornn daily prints -> knowable monthly drift, busy book,
# the GPU-class capacity call)" -- keeps KXDDR5 on its scan exclusion list, and their
# settlement source (ornnai.com) is a live-source keyword (Jack 2026-09-24, "dont quote
# markets that are easily adversely selected against because there is live data
# flowing visibly"). With the open-scan tier off (IMM_SCAN_TOP_N=0) the gap scan read
# them as plain "not in allowlist". These read the bot's text, as the bot runs it:
#   excluded  the SCAN_EXCLUDE_PREFIXES default prefix that takes the series;
#   live      its settlement source by the bot's live-source rule: the not-enrolled
#             scan's verdict (imm_unquoted.live_source, cached), passed in `live`;
#   notes     the bot's comment lines naming the series or that prefix.
def bot_rejections(series: List[str], live: Optional[Dict[str, str]] = None,
                   path: Optional[str] = None) -> Tuple[Dict[str, dict], Optional[str]]:
    """{series: {"excluded", "live", "notes"}} and an error, if the source is unreadable."""
    src, err = _bot_src(path)
    excl = _env_default_list(src, "SCAN_EXCLUDE_PREFIXES") if src else []
    lines = src.splitlines()
    out: Dict[str, dict] = {}
    for s in series:
        if not s:
            continue
        pre = max((p for p in excl if s.startswith(p)), key=len, default=None)
        out[s] = {"excluded": pre, "live": (live or {}).get(s) or None,
                  "notes": code_notes(lines, [s] + ([pre] if pre and pre != s else []))}
    return out, err


# THE BOT'S HAND CUTS (THE NIGHTS FIXES, 12/09). The 12/08 night scan read the gas monthly
# minimum as "blocked in the bot; no dated decision in 180 days of git log", under Jack's
# 11/16 "turn off gas and diesel markets from IMM": that commit names no series, and the cut
# is a prefix list (_CUT_FUEL_PREFIXES) with his words in the comment above it. Every hand cut
# of the bot is written that way: a module-level _CUT_* list of names (a *_PREFIXES list cuts
# by prefix, any other the exact series) or an inline + ["..."] entry of the blocklist
# (SERIES_BLOCKLIST_PREFIXES: a name ending in a dash is that series, else a prefix), with the
# comment block above it quoting Jack. A comment inside a list speaks for the names after it
# (the McDonald's pair in _CUT_FOOD_SERIES, 12/04). Read as text, never imported. The quote is
# the first with a stop word, else the first; its date is the quote's, else the comment's.
# The Carbon Arc family block (CA_FAMILY_BLOCK, Jack 2026-11-08: "turn off POS + Apps") cuts by
# category, not by name: its default categories map back to the bot's own ticker-suffix map
# (_CA_SUFFIX_CATEGORY, the bot's fallback when a series has no read), the sector arrays left
# out as the bot leaves them. A suffix cut names only a series the gap scan already calls
# blocked (hand_cut_for(..., blocked=True)): the suffix alone does not prove Carbon Arc settles it.
_CUT_STMT = re.compile(r"^(_CUT_[A-Z0-9_]+)\s*=")
_JACK_ANY = re.compile(r'Jack(?: (\d{4}-\d{2}-\d{2}))?[^":()]{0,40}:\s*"([^"]+)"')
_THEN_Q = re.compile(r'\s*,?\s*(?:and then|then|and)\s+"([^"]+)"')
_A_DATE = re.compile(r"\b(20\d\d-\d\d-\d\d)\b")
_NAME_LIT = re.compile(r'"([A-Z0-9][A-Z0-9_-]*)"')


def _cut_quote(cmt: str) -> dict:
    """{"said", "quote"} from a comment's text (None, None when it quotes nobody)."""
    best = None
    for m in _JACK_ANY.finditer(cmt):
        d = m.group(1)
        if not d:
            before = _A_DATE.findall(cmt[:m.start()])
            anyd = _A_DATE.search(cmt)
            d = before[-1] if before else (anyd.group(1) if anyd else None)
        said = [m.group(2)]
        k = m.end()
        while True:                      # 'Jack: "why is X quoting", then "Yes, take it off"'
            t = _THEN_Q.match(cmt, k)
            if not t:
                break
            said.append(t.group(1))
            k = t.end()
        for q in said:
            if _STOP_WORDS.search(q):
                return {"said": d, "quote": q}
        best = best or {"said": d, "quote": said[0]}
    if best:
        return best
    d = _A_DATE.search(cmt)
    return {"said": d.group(1) if d else None, "quote": None}


def _comment_above(lines: List[str], i: int, skip: List[Tuple[int, int]]) -> Tuple[int, str]:
    """(1-based first line, text) of the comment block right above line index i, stepping
    over blank lines and the hand-cut statements in `skip` (index ranges) that sit between
    (three cuts of 10/03 share one comment)."""
    j = i - 1
    moved = True
    while moved and j >= 0:
        moved = False
        if not lines[j].strip():
            j, moved = j - 1, True
            continue
        for a, b in skip:
            if a <= j <= b:
                j, moved = a - 1, True
                break
    out = []
    while j >= 0 and lines[j].strip().startswith("#"):
        out.append(lines[j].strip().lstrip("#").strip())
        j -= 1
    out.reverse()
    return j + 2, " ".join(out)


def _stmt_end(lines: List[str], i: int) -> int:
    """The index of the line where the statement starting at i closes its brackets."""
    depth = 0
    for j in range(i, min(len(lines), i + 400)):
        code = lines[j].split("#", 1)[0]
        depth += code.count("(") + code.count("[") - code.count(")") - code.count("]")
        if depth <= 0:
            return j
    return i


def hand_cuts(src: str) -> List[dict]:
    """The bot's hand cuts (above): [{"name", "line", "prefix", "entry", "said", "quote",
    "comment_line"}], one per name."""
    lines = src.splitlines()
    stmts = []
    for i, ln in enumerate(lines):
        m = _CUT_STMT.match(ln)
        if m:
            stmts.append((m.group(1), i, _stmt_end(lines, i)))
    ranges = [(a, b) for _n, a, b in stmts]
    out: List[dict] = []
    for name, a, b in stmts:
        first, cmt = _comment_above(lines, a, ranges)
        outer = dict(_cut_quote(cmt), comment_line=first)
        cur = outer
        inner: List[str] = []
        for k in range(a, b + 1):
            ln = lines[k]
            if k > a and ln.strip().startswith("#"):
                inner.append(ln.strip().lstrip("#").strip())
                continue
            if inner:
                q = _cut_quote(" ".join(inner))
                cur = dict(q, comment_line=k - len(inner) + 1) if q.get("quote") else outer
                inner = []
            for e in _NAME_LIT.findall(ln.split("#", 1)[0]):
                out.append(dict(cur, name=name, line=a + 1, prefix=name.endswith("_PREFIXES"), entry=e))
    # the Carbon Arc family block, by the bot's suffix map
    sfx = re.search(r"^_CA_SUFFIX_CATEGORY\s*=\s*\((.*?)\)\s*$", src, re.M | re.S)
    blk = next((i for i, ln in enumerate(lines) if ln.startswith("_CA_FAMILY_BLOCK_RAW")), None)
    if sfx and blk is not None:
        m = re.search(r'"IMM_CA_FAMILY_BLOCK",\s*"([^"]*)"', lines[blk])
        cats = {c.strip().lower() for c in (m.group(1) if m else "").split(",") if c.strip()}
        first, cmt = _comment_above(lines, blk, [])
        q = _cut_quote(cmt)
        for suf, cat in re.findall(r'\(\s*"([A-Z]+)"\s*,\s*"([^"]+)"\s*\)', sfx.group(1)):
            if cat in cats and not suf.endswith("ARRAY") and q.get("quote"):
                out.append(dict(q, comment_line=first, name=f"CA_FAMILY_BLOCK ({cat})", line=blk + 1,
                                prefix=False, suffix=True, entry=suf))
    # the blocklist's inline entries, each under its own comment
    m0 = next((i for i, ln in enumerate(lines) if ln.startswith("SERIES_BLOCKLIST_PREFIXES")), None)
    if m0 is not None:
        for k in range(m0, _stmt_end(lines, m0) + 1):
            m = re.match(r'^\s*\+\s*\[((?:\s*"[A-Z0-9][A-Z0-9_-]*"\s*,?)+)\]', lines[k])
            if not m:
                continue
            first, cmt = _comment_above(lines, k, [])
            q = _cut_quote(cmt)
            if not q.get("quote"):
                continue                     # an entry with no word of Jack's is not his cut
            for e in _NAME_LIT.findall(m.group(1)):
                out.append(dict(q, comment_line=first, name="SERIES_BLOCKLIST_PREFIXES", line=k + 1,
                                prefix=not e.endswith("-"), entry=e.rstrip("-")))
    return out


def bot_hand_cuts(path: Optional[str] = None) -> Tuple[List[dict], Optional[str]]:
    src, err = _bot_src(path)
    return (hand_cuts(src) if src else []), err


def _cut_takes(c: dict, series: str, blocked: bool) -> bool:
    if c.get("suffix"):
        return blocked and series.endswith(c["entry"]) and not series.endswith("ARRAY")
    return series.startswith(c["entry"]) if c["prefix"] else series == c["entry"]


def hand_cut_for(series: str, cuts: List[dict], blocked: bool = False) -> Optional[dict]:
    """The newest hand cut that takes the series (prefix, exact, or -- for a series the gap
    scan calls blocked -- a family block's suffix), or None."""
    hits = [c for c in cuts if _cut_takes(c, series, blocked)]
    if not hits:
        return None
    return max(hits, key=lambda c: (c.get("said") or "", bool(c.get("quote"))))


UNQUOTED_TAPE_CACHE = "unquoted_tape.json"         # imm_unquoted.TAPE_CACHE_NAME, in CACHE_DIR


def cached_live_sources(cache_dir: Optional[str] = None) -> Dict[str, str]:
    """series -> the live settlement source the not-enrolled scan found by the
    bot's own rule (imm_unquoted.series_meta's "live", cached in the dashboard's
    unquoted_tape.json); series it never read are absent. No Kalshi reads."""
    try:
        with open(os.path.join(cache_dir or CACHE_DIR, UNQUOTED_TAPE_CACHE), encoding="utf-8") as fh:
            meta = (json.load(fh) or {}).get("meta") or {}
    except (OSError, ValueError, AttributeError):
        return {}
    return {s: str(v.get("live")) for s, v in meta.items() if isinstance(v, dict) and v.get("live")}


def stop_facts(reasons: Dict[str, str], live: Optional[Dict[str, str]] = None
               ) -> Tuple[Dict[str, dict], dict]:
    """{series: {"blocked", "pattern", "decision", "excluded", "live", "notes",
    "line"}} for the series given (series -> why_not_quoted), and what the
    lookups read. "line" is None for a clean series. `live`: series -> the live
    settlement source the bot's rule found (imm_unquoted's cache), if known."""
    pats, perr = bot_block_patterns()
    commits, gerr = git_subjects()
    rej, rerr = bot_rejections(list(reasons), live)
    cuts, cerr = bot_hand_cuts()
    comp = []
    for p in pats:
        try:
            comp.append((p, re.compile(p)))
        except re.error:
            continue
    # THE VERDICT BEFORE THE PATTERN (review R-261209-05): a block pattern speaks for a
    # series only when the gap scan found it blocked, or when no verdict is given (the
    # not-enrolled scan and the plan checks ask with ""). The bot admits some markets of
    # a pattern-blocked series past the pattern -- a far KXCPI / KXECONSTATCPI market
    # while cpi_far_fair.json prices it, a CPI pilot or wind-down event -- and then the
    # scan's verdict is the real one (under payout floor, a screen, "far CPI: no fair"):
    # the pattern and its word ("CPI" -> Jack 11/11 "stop quoting CPI") must not mark
    # it STOPPED. A commit that names the series itself still speaks (stop_decision).
    # IMM_GAPS_FAR_CPI=0 (imm_quote_gaps' switch): the pattern alone, as before.
    verdict_first = os.environ.get("IMM_GAPS_FAR_CPI", "1") != "0"
    facts: Dict[str, dict] = {}
    for s, why in reasons.items():
        w = str(why or "")
        blocked = "frozen" if w.startswith("frozen") else ("blocked" if "blocklisted" in w else None)
        pat = next((p for p, rx in comp if rx.fullmatch(s)), None)
        if verdict_first and w and not blocked:
            pat = None                   # the bot let it past its pattern: the pattern stopped nothing
        rj = rej.get(s) or {}
        excl, lv, notes = rj.get("excluded"), rj.get("live"), rj.get("notes") or []
        stop, reopen = stop_record(s, _stop_keyword(pat, s) or excl, commits)
        dec = None if reopen else stop                  # a stop he re-opened is no decision
        cut = hand_cut_for(s, cuts, blocked=bool(blocked))
        if cut and cut.get("quote") and (dec is None or (cut.get("said") or "") > (dec.get("said") or "")):
            dec = {"sha": f"incentive_mm.py:{cut['comment_line']}", "date": cut.get("said"), "said": cut.get("said"),
                   "quote": cut["quote"][:160], "how": f"the bot's hand cut {cut['name']}"}
        parts = []
        if blocked:
            parts.append(("frozen in the bot" if blocked == "frozen" else "blocked in the bot")
                         + (f" (pattern {pat})" if pat else ""))
        if cut:
            how = "prefix " if cut["prefix"] else ("suffix " if cut.get("suffix") else "")
            parts.append(f"cut by hand in the bot ({cut['name']} {how}{cut['entry']}, incentive_mm.py:{cut['line']})")
        if excl:
            parts.append(f"on the bot's scan exclusion list ({excl})")
        if lv:
            parts.append(f"settles on a live source ({lv}): the bot's live-source rule (Jack 2026-09-24)")
        if dec:
            parts.append(f"Jack {dec['said']}: \"{dec['quote']}\" ({dec['sha']}, {dec['date']})")
        elif reopen and parts:                          # something else still holds it: say he re-opened it
            parts.append(reopen_words(reopen, stop))
        elif blocked or excl or cut:
            parts.append(f"no dated decision in {STOP_LOOKBACK_DAYS} days of git log")
        if notes and parts:
            parts.append("bot note " + " | ".join(f"incentive_mm.py:{n}: {t}" for n, t in notes))
        facts[s] = {"blocked": blocked, "pattern": pat, "decision": dec, "excluded": excl, "live": lv,
                    "notes": notes, "cut": cut and {k: cut.get(k) for k in ("name", "entry", "prefix", "line",
                                                                          "said", "quote")},
                    "reopened": reopen and dict(reopen, stop=stop),
                    "line": "; ".join(parts) or None}
    return facts, {"patterns": len(pats), "commits": len(commits), "hand_cuts": len(cuts),
                   "errors": list(dict.fromkeys(e for e in (perr, gerr, rerr, cerr) if e)),
                   "stopped": sum(1 for f in facts.values() if f["line"]),
                   "reopened": sum(1 for f in facts.values() if f["reopened"])}


def reopen_words(reopen: dict, stop: Optional[dict]) -> str:
    """'Jack DATE re-opened it: "his words" (sha, date[: "the commit's words"]), after his
    DATE stop (sha)' -- one line for a stop he re-opened."""
    own = f': "{reopen["words"]}"' if reopen.get("words") else ""
    after = f", after his {stop['said']} stop ({stop['sha']})" if stop else ""
    return f"Jack {reopen['said']} re-opened it: \"{reopen['quote']}\" ({reopen['sha']}, {reopen['date']}{own}){after}"


# ---- the run ---------------------------------------------------------------------

def _reads_used() -> int:
    try:
        from kalshi_reads import STATS
        return int(STATS.get("signed", 0)) + int(STATS.get("public", 0))
    except Exception:  # noqa: BLE001
        return 0


NIGHT_ROW_KEYS = ("series", "title", "fam", "why_not_quoted", "call", "call_why", "passes", "bar", "veto",
                  "stop", "enroll_instead", "prize", "trading", "net", "net_total", "windows_left", "period_end",
                  "p", "q", "thin", "events", "jumps", "contracts_day", "fills_day", "own", "own_all_day", "n",
                  "pool", "x3", "pickoffs_3d", "m5_7d", "m5_7d_cts", "pickoff_hours", "pickoffs_all_day", "size",
                  "prize_raw", "realisation", "x3_bar",
                  # R-261223-01: the markets over the payout floor, of how many, the period's length
                  "clear_floor", "clear_of", "period_days", "under_floor")


# THE MEMBERS' SIZE (THE NIGHTS FIXES). Nothing sized the members: they are out of the pool
# scan, and the quoted-windows lean-in pairs a block with the group's other hours (a night-only
# member has none). So each run reads every member's own nights over MEMBER_LOOKBACK_DAYS
# (own_block_history: rewards MODELLED by hour, fills MEASURED, marked to date), normalises each
# night to today's size (a night at x3 or x4 scaled by size_scales, MODELLED), and prices the
# next step (MEMBER_STEP, x6 -> x8): what it adds a night = rewards x (k^0.55 - 1) + trading x
# (k^0.73 - 1), k = step / size. A member is THIN under MEMBER_MIN_NIGHTS nights, LOSING when
# its own nights net below zero, SIZE UP when the step adds MEMBER_MIN_GAIN+ a night, else
# HOLD. The family's step (one knob, IMM_ASTEST_MLB_SIZE_MULT) is SIZE UP when the members'
# gains sum to FAMILY_MIN_GAIN+ a night with p <= Q_MAX (nights resampled within each member).
# The bot's night total-size cap (NIGHT_TOTAL_SIZE_MULT_CAP, x6.67) trims only the deep-book
# multiplier, never the family's own size: it does not bind the step, and is reported as such.
# ONLY A PAID MEMBER COUNTS (12/09, the live check of the first build): a member no program pays
# is never quoted (no selection rows, no orders), so a step adds nothing there; the first build's
# family SIZE UP (+$9.29 a night) came mostly from KXMLBNEXTTEAM, KXALBUMSTREAMS and KXGTA6UNITS,
# whose programs ended 12/03-12/06. Each member's programs are read from reward_programs.json
# (imm_program_life, by key): one paying now, or starting within PROGRAM_SOON_H, is priced; one
# with neither is NO PROGRAM and left out of the family's step. The file unreadable = unknown:
# every member is priced, and the lines say so.
PROGRAM_SOON_H = 24.0

def member_programs(members: set, status_dir: str, now_ts: float
                    ) -> Tuple[Dict[str, Optional[str]], Optional[str]]:
    """({series: "pays now ..." / "next ..." / None (no program now)}, error) from
    reward_programs.json; on an error ({}, why): unknown, never "no program"."""
    import imm_program_life as pl
    path = os.path.join(status_dir, pl.FILE_NAME)
    if not os.path.exists(path):
        return {}, f"{pl.FILE_NAME} missing"
    lives, err = pl.life_for(sorted(members), path, now_ts)
    if err:
        return {}, err
    out: Dict[str, Optional[str]] = {}
    for s in members:
        life = lives.get(s) or {}
        now, nxt = life.get("now"), life.get("next_start")
        if now:
            out[s] = f"pays now, to {pl.et(now.get('ends_last'))}"
        elif nxt and nxt - now_ts <= PROGRAM_SOON_H * 3600:
            out[s] = f"next from {pl.et(nxt)}"
        else:
            out[s] = None
    return out, None


def member_sizes(members: set, size: Optional[float], status_dir: str, day: date,
                 own: Optional[Dict[str, dict]] = None, rng: Optional[random.Random] = None,
                 now_ts: Optional[float] = None, programs: Optional[Tuple[dict, Optional[str]]] = None) -> dict:
    """The nights members' size check (above): {"size", "step", "rows", "family"}; `own` is
    own_block_history(..., by_day=True) on the members when the caller has it; `programs` is
    member_programs(...) when the caller has it (tests)."""
    if not members:
        return {"size": size, "rows": [], "family": None, "why": "no nights family in the run config"}
    if not size:
        return {"size": None, "rows": [], "family": None, "why": "no family size in the run config"}
    v = (os.environ.get("IMM_IDEAS_NIGHT_STEP") or "").strip()
    step = _f(v) if v else 0.0
    step = step if step > size else round(size * MEMBER_STEP, 2)
    rs, fs = size_scales(step, size)
    first = (day - timedelta(days=MEMBER_LOOKBACK_DAYS - 1)).isoformat()
    last = day.isoformat()
    hist = night_size_history(status_dir, day - timedelta(days=MEMBER_LOOKBACK_DAYS))
    if own is None:
        night = next(b for b in BLOCKS if b[0] == NIGHT_BLOCK)
        own = own_block_history(set(members), night, status_dir, by_day=True)
    rng = rng or random.Random(11)
    now_ts = time.time() if now_ts is None else now_ts
    progs, perr = programs if programs is not None else member_programs(set(members), status_dir, now_ts)
    rows, per = [], {}
    for s in sorted(members):
        nights = {d: v for d, v in ((own.get(s) or {}).get("by_day") or {}).items() if first <= d <= last}
        gains, rew, trd, at_now, fills, unmarked = [], 0.0, 0.0, 0, 0, 0
        for d, (rw, pn, nf, nu) in sorted(nights.items()):
            mid = datetime.fromisoformat(d).replace(hour=3, minute=30, tzinfo=ET).timestamp()
            m = size_at(hist, mid) or size
            at_now += m == size
            r_s, f_s = size_scales(size, m)                 # that night at today's size
            r1, t1 = rw * r_s, pn * f_s
            rew, trd = rew + r1, trd + t1
            gains.append(r1 * (rs - 1.0) + t1 * (fs - 1.0))
            fills, unmarked = fills + nf, unmarked + nu
        n = len(gains)
        row = {"series": s, "nights": n, "nights_at_size": at_now,
               "first": min(nights) if nights else None, "last": max(nights) if nights else None,
               "rew_night": round(rew / n, 2) if n else None, "trading_night": round(trd / n, 2) if n else None,
               "net_night": round((rew + trd) / n, 2) if n else None,
               "tax": round(-trd / rew, 2) if rew > 0 else None,
               "gain_night": round(sum(gains) / n, 2) if n else None, "fills": fills, "unmarked": unmarked,
               "program": None if perr else (progs.get(s) or "none now")}
        if not perr and not progs.get(s):
            row["call"] = "NO PROGRAM"
        elif n < MEMBER_MIN_NIGHTS:
            row["call"] = "THIN"
        elif row["net_night"] < 0:
            row["call"] = "LOSING"
        elif row["gain_night"] >= MEMBER_MIN_GAIN:
            row["call"] = "SIZE UP"
        else:
            row["call"] = "HOLD"
        rows.append(row)
        if n >= MEMBER_MIN_NIGHTS and row["call"] != "NO PROGRAM":
            per[s] = gains
    rows.sort(key=lambda r: (r["call"] == "NO PROGRAM", r["call"] == "THIN", -(r["gain_night"] or 0.0)))
    fam = None
    if per:
        total = sum(sum(g) / len(g) for g in per.values())
        boots = []
        for _ in range(BOOT_N):
            boots.append(sum(sum(rng.choice(g) for _k in g) / len(g) for g in per.values()))
        p = sum(1 for b in boots if b <= 0) / len(boots)
        call = "SIZE UP" if total >= FAMILY_MIN_GAIN and p <= Q_MAX else "HOLD"
        fam = {"gain_night": round(total, 2), "p": round(p, 4), "members": len(per),
               "thin": sum(1 for r in rows if r["call"] == "THIN"),
               "no_program": sum(1 for r in rows if r["call"] == "NO PROGRAM"),
               "losing": [r["series"] for r in rows if r["call"] == "LOSING"],
               "gain_without_losing": round(sum(sum(g) / len(g) for s, g in per.items()
                                                if s not in {r["series"] for r in rows if r["call"] == "LOSING"}), 2),
               "call": call}
    cfg = run_config(status_dir) or {}
    cap = _f(cfg.get("code:NIGHT_TOTAL_SIZE_MULT_CAP")) or None
    loss = _f(cfg.get("code:ASTEST_MLB_DAILY_LOSS")) or None
    note = []
    if cap:
        note.append(f"the night total-size cap (x{cap:.2f}) trims only the deep-book multiplier, never the "
                    "family's own size: it does not bind the step")
    note.append("the per-market and per-event position caps scale with the size (50 and 150 a size)")
    if loss:
        note.append(f"the family's daily loss stop (${loss:.0f}) does not")
    return {"size": size, "step": step, "rewards_x": round(rs, 3), "fills_x": round(fs, 3),
            "window": [first, last], "min_nights": MEMBER_MIN_NIGHTS, "min_gain": MEMBER_MIN_GAIN,
            "family_min_gain": FAMILY_MIN_GAIN, "rows": rows, "family": fam,
            "programs": {"error": perr} if perr else
            {"paid": sum(1 for r in rows if r["call"] != "NO PROGRAM"),
             "none": sum(1 for r in rows if r["call"] == "NO PROGRAM")},
            "cap": cap and round(cap, 2), "daily_loss": loss, "cap_note": "; ".join(note)}


def member_lines(nm: Optional[dict]) -> List[str]:
    """The members' size check in a few lines (summary_lines, the evidence pack)."""
    if not nm:
        return []
    if not nm.get("rows"):
        return [f"Nights members' size: not read ({nm.get('why') or 'no members'})"] if nm.get("why") else []
    fam = nm.get("family")
    head = (f"Nights members' size (x{nm['size']:g} -> x{nm['step']:g}, rewards x{nm['rewards_x']} / fills "
            f"x{nm['fills_x']}, MODELLED; their own nights {nm['window'][0]} to {nm['window'][1]}): ")
    pg = nm.get("programs") or {}
    if fam:
        head += (f"{fam['call']}: the step adds {fam['gain_night']:+.2f} a night over {fam['members']} paid members with "
                 f"{nm['min_nights']}+ nights (p {fam['p']}; {fam['thin']} thin; {fam.get('no_program', 0)} with no program"
                 + (f"; losing {', '.join(fam['losing'])}, without them {fam['gain_without_losing']:+.2f}"
                    if fam["losing"] else "") + ")")
    else:
        head += f"THIN: no paid member has {nm['min_nights']}+ nights"
    if pg.get("error"):
        head += f". Programs UNKNOWN ({pg['error']}): every member priced, paid or not"
    elif pg:
        head += f". {pg.get('paid')} of {len(nm['rows'])} members paid now or within {PROGRAM_SOON_H:g} h"
    out = [head]
    for r in nm["rows"]:
        if r["call"] in ("SIZE UP", "LOSING"):
            out.append(f"  {r['call']} {r['series']}: {r['nights']} nights ({r['nights_at_size']} at x{nm['size']:g}), "
                       f"net {r['net_night']:+.2f}/night (rewards {r['rew_night']:.2f}, trading "
                       f"{r['trading_night']:+.2f}), the step {r['gain_night']:+.2f}/night")
    return out


def night_row(sc: dict, offered: bool) -> dict:
    """One scored 00-07 block, kept whole for the nights email: what it would
    have made a night (rewards MODELLED, floor-checked; trading the tape's
    makers' marks at our fill share), every test of the bar, and what stopped
    it -- plus whether it is on the scan's list of ideas (every pass that is
    not vetoed or an all-day enrolment, since 2026-11-30). Whether the review
    then offered it is the ledger's to say (the nights email reads it)."""
    out = {k: sc.get(k) for k in NIGHT_ROW_KEYS}
    out["offered"] = bool(offered)
    return out


def run(day: date, budget: Optional[int] = None, now: Optional[datetime] = None, tape: bool = True,
        fetch: Optional[Callable] = None, members: Optional[set] = None, write: bool = True,
        status_dir: Optional[str] = None, cache_dir: Optional[str] = None,
        review_dir: Optional[str] = None, family_fn: Optional[Callable] = None,
        tax_fn: Optional[Callable] = None) -> dict:
    """Score the pool, refresh the best prizes' tapes within the read budget,
    run the quoted-windows scan, and write daily_review/D/ideas.json. The
    dirs default to this module's; the review passes its own (so its tests
    stay inside their temp dirs), its family_of and its family_tax_fn
    (`tax_fn(series) -> (family, tax)`, R-261202-05: without one a block keeps
    the tape's net). `fetch(series, now_ts)` replaces fetch_tape (tests); it
    may return (tape, reads)."""
    global CACHE_DIR, REVIEW_DIR, TAPE_DIR
    saved = (CACHE_DIR, REVIEW_DIR, TAPE_DIR)
    if cache_dir:
        CACHE_DIR = cache_dir
    if review_dir:
        REVIEW_DIR = review_dir
        TAPE_DIR = os.path.join(review_dir, "moat", "ideas", "tape")
    try:
        if members is None:
            members = night_members(status_dir)
        return _run(day, budget, now, tape, fetch, members, write, status_dir or STATUS_DIR, family_fn, tax_fn)
    finally:
        CACHE_DIR, REVIEW_DIR, TAPE_DIR = saved


def _members_or_error(members: set, size: Optional[float], status_dir: str, day: date,
                      own: Dict[str, dict], now_ts: Optional[float] = None) -> dict:
    """member_sizes, a failure reported, never raised (the pool's ideas stand on their own)."""
    try:
        return member_sizes(members, size, status_dir, day, own=own, now_ts=now_ts)
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {str(e)[:300]}", "rows": []}


def quoted_windows(day: date, now: datetime, status_dir: str, family_fn: Optional[Callable]) -> dict:
    """imm_quoted_windows.scan on this run's dirs; a failure is reported, never
    raised (the pool's ideas stand on their own)."""
    if os.environ.get("IMM_IDEAS_QUOTED", "1") == "0":
        return {"off": True}
    try:
        import imm_quoted_windows
        return imm_quoted_windows.scan(day, now=now, status_dir=status_dir, cache_dir=CACHE_DIR,
                                       review_dir=REVIEW_DIR, family_fn=family_fn)
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {str(e)[:300]}"}


# NEVER OFFERED, nights included (Jack 2026-12-26 on KXMETAEARN, which this scan's
# night block had put forward on 12/20: "don't quote this shape again"): WHEN a
# company reports or files. The bot blocks it at every hour (incentive_mm
# earnings_date_series), so an idea here could only waste his yes. Its name rule and
# its info-risk class are repeated here because this module never imports the bot
# (test_imm_ideas holds the two equal).
NEVER_OFFER_NAME = r"KX[A-Z]{1,5}(?:EARN|10QK?)"
NEVER_OFFER_SERIES = frozenset(("KXNVDADELAY",))
NEVER_OFFER_KIND = "a company's earnings date"


def never_offer(series, status_dir: Optional[str] = None) -> set:
    """The series among `series` whose shape is never quoted: by name, or by the
    info-risk verdict's class (no verdict file: by name alone)."""
    try:
        with open(os.path.join(status_dir or STATUS_DIR, "info_risk_verdicts.json"), encoding="utf-8") as fh:
            ver = json.load(fh).get("series") or {}
        by_kind = {s for s, v in ver.items() if isinstance(v, dict) and v.get("kind") == NEVER_OFFER_KIND}
    except (OSError, ValueError, AttributeError):
        by_kind = set()
    return {s for s in series if s in by_kind or s in NEVER_OFFER_SERIES or re.fullmatch(NEVER_OFFER_NAME, s)}


def _run(day: date, budget: Optional[int], now: Optional[datetime], tape: bool,
         fetch: Optional[Callable], members: set, write: bool, status_dir: Optional[str] = None,
         family_fn: Optional[Callable] = None, tax_fn: Optional[Callable] = None) -> dict:
    now = now or datetime.now(timezone.utc)
    now_ts = now.timestamp()
    budget = READ_BUDGET if budget is None else budget
    rng = random.Random(7)
    rows, ages = pool_rows()
    never = never_offer(rows, status_dir)
    for s in list(rows):
        if s in members or s in never:
            del rows[s]
    nsize = night_size(status_dir)                     # THE NIGHTS FIXES: a night at the family's size
    # ...under the family's event cap where an event's markets share it (2026-12-21)
    ncaps = night_caps(status_dir) if nsize else None
    floor_on = floor_after_factor()                    # R-261223-01: ...its floor after the factor
    payout_floor.load(status_dir or STATUS_DIR)        # the check's bar reads the switch too (scan_bar)
    progs = night_programs(set(rows), status_dir or STATUS_DIR) if ncaps or floor_on else ({}, None)
    pers = night_periods(progs[0], now_ts) if floor_on else {}
    ev_n, ev_err = (night_event_markets(set(rows), status_dir or STATUS_DIR, now_ts, progs) if ncaps
                    else ({}, None))
    ncap = {s: c for s, c in ((s, capped_night(s, nsize, ncaps, ev_n.get(s), quoted_share(r)))
                              for s, r in rows.items()) if c}
    night_keep = os.environ.get("IMM_IDEAS_NIGHT_KEEP", "1") != "0"
    # ...at what joined series' night blocks went on to earn (THE NIGHT REALISATION). One read
    # of the hourly rewards (the cache is large) serves the measure, the scored night blocks
    # and the members' size check: every series with a prize before the factor (it never
    # raises one, so every series scored is among them), the members and the measured joins.
    night_def = next(b for b in BLOCKS if b[0] == NIGHT_BLOCK)
    with_prize = {s for s, r in rows.items()
                  if max(window_prize(at_size(r, b, nsize, ncap.get(s)), b, now_ts)["prize"] for b in BLOCKS)
                  >= MIN_REWARD}
    try:
        picks, nreal = night_real_picks(day, status_dir or STATUS_DIR, REVIEW_DIR)
    except Exception as e:  # noqa: BLE001  (the scan stands without it: nothing scaled)
        picks, nreal = None, {"factor": None, "why": f"FAILED: {type(e).__name__}: {str(e)[:200]}", "n": 0,
                              "rows": []}
    own_night = own_block_history(with_prize | set(members) | set((picks or {}).get("picked") or ()),
                                  night_def, status_dir or STATUS_DIR, by_day=True)
    if picks is not None:
        try:
            nreal = night_realisation(day, status_dir or STATUS_DIR, REVIEW_DIR, own=own_night, picks=picks)
        except Exception as e:  # noqa: BLE001
            nreal = {"factor": None, "why": f"FAILED: {type(e).__name__}: {str(e)[:200]}", "n": 0, "rows": []}
    real = nreal.get("factor")
    # the best floor-checked prize of each series, before any tape: (block, prize)
    best = {s: max(((b[0], window_prize(at_size(r, b, nsize, ncap.get(s), real), b, now_ts)) for b in BLOCKS),
                   key=lambda z: z[1]["total"])
            for s, r in rows.items()}
    # (a series whose night only the factor puts under the floor is scored and shown as such: a
    # candidate on the old order's prize, its tape read after the others')
    cand = sorted((s for s, r in rows.items() if best[s][1]["prize"] >= MIN_REWARD or
                   window_prize(at_size(r, night_def, nsize, ncap.get(s), real, after=False), night_def,
                                now_ts)["prize"] >= MIN_REWARD), key=lambda s: -best[s][1]["total"])
    reads = {"budget": budget, "used": 0, "refreshed": [], "failed": {}}
    start = _reads_used()
    fetch = fetch or fetch_tape
    tapes: Dict[str, dict] = {}
    for s in cand:
        t = load_tape(s)
        fresh = t is not None and now_ts - _f(t.get("at")) < TAPE_MAX_AGE_DAYS * 86400
        if not fresh and tape and reads["used"] < budget:
            try:
                got = fetch(s, now_ts)
                n_reads = None
                if isinstance(got, tuple):
                    got, n_reads = got
                t = got
                save_tape(t)
                reads["refreshed"].append(s)
            except Exception as e:  # noqa: BLE001
                reads["failed"][s] = f"{type(e).__name__}: {str(e)[:120]}"
                n_reads = None
            reads["used"] = (reads["used"] + n_reads) if n_reads is not None else (_reads_used() - start)
        if t is not None:
            tapes[s] = t
    scored = []
    for s in cand:
        if s not in tapes:
            continue
        for b in BLOCKS:
            sc = score_block(rows[s], tapes[s], b, now_ts, rng, size=nsize, capped=ncap.get(s), real=real,
                             periods=pers.get(s))
            sc.update({"series": s, "title": rows[s]["title"], "fam": rows[s]["fam"], "source": rows[s]["source"],
                       "why_not_quoted": rows[s]["reason"], "call": rows[s]["call"], "call_why": rows[s]["why"],
                       "pool": round(_f(rows[s]["pool"]), 2), "x3": round(_f(rows[s]["x3"]), 2),
                       "x3_bar": rows[s]["x3_bar"], "n": rows[s]["n"],
                       "period_end": (datetime.fromtimestamp(rows[s]["end"], timezone.utc).isoformat()
                                      if rows[s].get("end") else None),
                       "tape_at": datetime.fromtimestamp(_f(tapes[s].get("at")), timezone.utc).isoformat(),
                       "tape_markets": (tapes[s].get("meta") or {}).get("markets")})
            scored.append(sc)
    for sc, q in zip(scored, bh([sc["p"] for sc in scored])):
        sc["q"] = q
        sc["confident"] = q is not None and q <= Q_MAX
    own = own_history({sc["series"] for sc in scored})
    # a night block is judged on our own record in its hours alone (Jack 2026-12-06)
    # (own_night: read once above, for the realisation measure too)
    strip = lambda o: None if o is None else {k: v for k, v in o.items() if k != "by_day"}
    # picked off in our own book (R-261129-06): every scored series, each sink read once a run
    po_on = os.environ.get("IMM_IDEAS_PICKOFF_VETO", "1") != "0"
    po, po_meta = (own_pickoffs({sc["series"] for sc in scored}, now_ts, status_dir or STATUS_DIR, CACHE_DIR)
                   if scored else ({}, {}))
    po_meta.update(on=po_on, vetoed=0, series_vetoed=0)
    night_hours = f"{night_def[1]:02d}-{night_def[2]:02d} ET"
    po_hit = set()
    for sc in scored:
        night = sc["block"] == NIGHT_BLOCK
        if night:
            sc["own"] = strip(own_night.get(sc["series"]))
            sc["own_all_day"] = own.get(sc["series"])
            sc["veto"] = veto_block(sc["own"])
        else:
            sc["own"] = own.get(sc["series"])
            sc["veto"] = veto(rows[sc["series"]], sc["own"])
        mine = pickoff_numbers(po, po_meta, sc["series"], NIGHT_BLOCK if night else PICKOFF_ALL_DAY)
        sc.update(pickoffs_3d=mine["pickoffs_3d"], m5_7d=mine["m5_7d"], m5_7d_cts=mine["m5_cts"],
                  pickoff_hours=night_hours if night else PICKOFF_ALL_DAY,
                  pickoffs_all_day=pickoff_numbers(po, po_meta, sc["series"], PICKOFF_ALL_DAY) if night else None)
        why = pickoff_veto(sc) if po_on else None
        if why:                                   # ahead of any other veto the block has
            sc["veto"] = why + (f"; {sc['veto']}" if sc["veto"] else "")
            po_meta["vetoed"] += 1
            po_hit.add(sc["series"])
        # an all-day ADD goes to enrolment; a night pass stays a night idea (THE NIGHTS FIXES)
        sc["enroll_instead"] = sc["call"] in ("ADD", "ADD WITH CARE") and not (night and night_keep)
    po_meta["series_vetoed"] = len(po_hit)
    # what stopped each series, if anything (R-261127-06): only when there is a
    # block to show, so a run with nothing scored reads no git and no bot source
    facts, stops = (stop_facts({sc["series"]: sc["why_not_quoted"] for sc in scored}, cached_live_sources())
                    if scored
                    else ({}, {"patterns": 0, "commits": 0, "errors": [], "stopped": 0}))
    for sc in scored:
        f = facts.get(sc["series"]) or {}
        sc["stop"] = f.get("line")
        sc["stopped"] = {k: f.get(k) for k in ("blocked", "pattern", "decision")} if f.get("line") else None
    # R-261202-05: each block's family and its measured trading tax; a day block ranks (and
    # passes the rewards check) on the worse of rewards x (1 - tax) and the tape's net
    tax_on = os.environ.get("IMM_IDEAS_TAX_NET", "1") != "0"
    for sc in scored:
        fam, tax = None, None
        if tax_fn is not None:
            try:
                fam, tax = tax_fn(sc["series"])
            except Exception:  # noqa: BLE001 -- no tax: the block keeps the tape's net, said so
                fam, tax = None, None
        sc["family"], sc["tax"] = fam, (None if tax is None else round(float(tax), 3))
        sc["not_enrolled_call"] = (f"{sc['call']}: {sc['call_why']}" if sc.get("call") else "")[:160]
        net_kept(sc, sc["tax"], tax_on)
    # the clean blocks first, then the stopped ones (a re-open question each) and the nights
    # under the payout floor (R-261223-01)
    held = lambda sc: bool(sc.get("stop") or sc.get("under_floor"))
    by_total = lambda sc: (held(sc), -sc["net_kept_total"], -sc["net_kept"])
    passing = [sc for sc in scored if sc["passes"]]
    ideas = sorted((sc for sc in passing if not sc["veto"] and not sc["enroll_instead"]), key=by_total)
    if MAX_IDEAS is not None:
        ideas = ideas[:MAX_IDEAS]
    vetoed = sorted((sc for sc in passing if sc["veto"]), key=by_total)[:MAX_NEAR]
    enroll = sorted((sc for sc in passing if sc["enroll_instead"] and not sc["veto"]), key=by_total)[:MAX_NEAR]
    near = sorted((sc for sc in scored if not sc["passes"] and not sc["veto"] and sum(sc["bar"].values()) == 3
                   and sc["prize"] > 0), key=lambda sc: -sc["net_kept_total"])[:MAX_NEAR]
    # R-261201-12: every block the old OR called quiet that is noisier inside its window than
    # outside, and passes the rest of the bar on the tape, is shown in the near misses with its
    # ratio -- past the cap and vetoed or not -- so the moves can be checked
    moved = [sc for sc in scored if sc.get("quiet_or") and not sc["bar"]["quiet"] and sc["bar"]["live"]
             and sc["bar"]["data"] and sc.get("rewards_tape") and sc["prize"] > 0]
    for sc in moved:
        sc["moved_by_ratio"] = True
    shown = {id(sc) for sc in near}
    near += sorted((sc for sc in moved if id(sc) not in shown), key=lambda sc: -sc["net_kept_total"])
    untested = [{"series": s, "best_block": best[s][0], "prize": best[s][1]["prize"],
                 "total": best[s][1]["total"]} for s in cand
                if s not in tapes and best[s][1]["prize"] >= MIN_REWARD][:10]
    # EVERY night block, whatever it scored, for the nights pilot's morning email (Jack
    # 2026-11-30: "Nights pilot email should also share any events that were considered but not
    # added, why they werent added, and their performance if they had been added"). The lists
    # above keep only the top of each; this is the whole 00-07 ET table, and the pool behind it.
    offered = {sc["series"] for sc in ideas if sc["block"] == NIGHT_BLOCK}
    night_blocks = sorted((night_row(sc, sc["series"] in offered) for sc in scored if sc["block"] == NIGHT_BLOCK),
                          key=lambda r: (not r["passes"], held(r), bool(r["veto"]), -r["net"]))
    night = next(b for b in BLOCKS if b[0] == NIGHT_BLOCK)
    night_prize = {s: window_prize(at_size(r, night, nsize, ncap.get(s), real), night, now_ts)["prize"]
                   for s, r in rows.items()}
    night_pool = {"pool_series": len(rows),
                  "night_prize_ok": sum(1 for v in night_prize.values() if v >= MIN_REWARD),
                  "tested": len(night_blocks),
                  "untested": sorted((s for s in cand if s not in tapes and night_prize[s] >= MIN_REWARD),
                                     key=lambda s: -night_prize[s])[:20]}
    out = {"day": day.isoformat(), "generated": now.isoformat(), "inputs": {"cache_age_h": ages,
           "pool_series": len(rows), "night_family": sorted(members), "with_prize": len(cand)},
           "reads": reads, "stops": stops, "pickoffs": po_meta, "series_scored": len(tapes),
           "blocks_tested": len(scored),
           "with_p": sum(1 for sc in scored if sc["p"] is not None),
           "ideas": ideas, "vetoed": vetoed, "enroll": enroll, "near": near, "untested": untested,
           "night_blocks": night_blocks, "night_pool": night_pool,
           "night_members": _members_or_error(members, nsize, status_dir or STATUS_DIR, day, own_night, now_ts),
           "quiet_moved": len(moved),
           "tax_cut": sum(1 for sc in scored if sc.get("rewards_why")),
           "bar": {"bar_usd": scan_bar(now_ts), "fill_share": FILL_SHARE, "bot_worse_c": BOT_WORSE_C,
                   "min_reward": MIN_REWARD, "min_contracts": MIN_CONTRACTS, "quiet_abs": QUIET_ABS,
                   "quiet_rel": QUIET_REL, "news_ratio": NEWS_RATIO,
                   "quiet_rule": "and" if os.environ.get("IMM_IDEAS_JUMP_RATIO", "1") != "0" else "or",
                   "tax_net": bool(tax_on and tax_fn is not None),
                   "night_size": nsize, "night_keep": night_keep,
                   "night_event_cap": (None if not ncaps else
                                       dict(ncaps, capped=len(ncap), elasticity=cap_elasticity(), error=ev_err)),
                   "night_realisation": nreal,
                   "night_floor": {"after_factor": floor_on, "min_share": FLOOR_MIN_SHARE,
                                   "error": progs[1] if floor_on else None},
                   "size_model": {"rewards": REWARD_ELASTICITY, "fills": round(FILL_ELASTICITY, 3)},
                   "q_max": Q_MAX, "tape_days": TAPE_DAYS, "blocks": [b[0] for b in BLOCKS]}}
    # the second generator: windows on the groups the bot already quotes
    out["quoted"] = quoted_windows(day, now, status_dir or STATUS_DIR, family_fn)
    if write:
        d = os.path.join(REVIEW_DIR, day.isoformat())
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "ideas.json.tmp"), "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=1)
        os.replace(os.path.join(d, "ideas.json.tmp"), os.path.join(d, "ideas.json"))
    return out


def pickoffs_line(po: Optional[dict]) -> Optional[str]:
    """The run's own-book reads in one line (R-261129-06); None when nothing was scored."""
    if not po or "since_3d" not in po:
        return None
    s3, s7 = (str(po[k])[5:16].replace("T", " ") for k in ("since_3d", "since_7d"))
    line = (f"Picked off in our own book (R-261129-06): {po.get('vetoed', 0)} blocks of "
            f"{po.get('series_vetoed', 0)} series vetoed (pick-offs 3d > 0, or m5 7d <= {M5_VETO_C:g}c); read "
            f"{po.get('pickoffs')} pick-offs on the series scored in {po.get('toxic_files')} toxic-halts files since "
            f"{s3} ET, and {po.get('fills')} maker fills since {s7} ET ({po.get('marked')} marked at 5 minutes), "
            f"in {po.get('secs')}s")
    if not po.get("on", True):
        line += "; the veto is OFF (IMM_IDEAS_PICKOFF_VETO=0): the numbers are shown, nothing is vetoed on them"
    if po.get("errors"):
        line += "; reads FAILED, nothing vetoed on what they missed: " + "; ".join(po["errors"])
    return line


def kept_text(sc: dict) -> str:
    """'; kept +1.20 (Politics & approval, tax 1.18)' for a day block the family's tax
    nets (R-261202-05); '' when it keeps the tape's net."""
    if sc.get("kept_basis") != "tax":
        return ""
    return f"; kept {_f(sc.get('net_kept')):+.2f}/window after its family's tax ({sc.get('family')}, tax {sc.get('tax')})"


def miss_text(sc: dict) -> str:
    """Why a near miss misses: the jump ratio (R-261201-12) and the family's tax (R-261202-05)."""
    out = ""
    j = sc.get("jumps") or {}
    if not (sc.get("bar") or {}).get("quiet", True):
        r = j.get("ratio")
        out += (f"; jumps {j.get('in')} in / {j.get('rest')} rest per 1k market-hours"
                + (f" ({r:g}x)" if r is not None else ""))
        if sc.get("news_in_window"):
            out += ": the news lands in this window"
        if sc.get("moved_by_ratio"):
            out += " (quiet under the old OR)"
    if sc.get("rewards_why"):
        out += f"; {sc['rewards_why']}"
    return out


def floor_lines(res: dict) -> List[str]:
    """The night blocks the scan's own figure put over the floor and the factor does not
    (R-261223-01), after a count of them all; none with the switch off or no night scored."""
    nf = (res.get("bar") or {}).get("night_floor") or {}
    rows = res.get("night_blocks") or []
    if not nf.get("after_factor") or not rows:
        return []
    said = lambda r: _f(r["prize"] if r.get("prize_raw") is None else r["prize_raw"])
    under = [r for r in rows if r.get("under_floor")]
    out = [f"Night floor after the factor (R-261223-01): {len(under)} of {len(rows)} night blocks are UNDER THE "
           f"FLOOR, {sum(1 for r in under if said(r) > 0)} of them over it on the scan's own figure"
           + (f"; the markets' periods are unknown ({nf['error']}): none counted" if nf.get("error") else "")]
    for r in rows:
        if said(r) <= 0 or not (r.get("under_floor") or _f(r["prize"]) <= 0):
            continue
        # (most of its markets reach the $1, and the check's bar is over it: said, not labelled)
        out.append(f"  {'UNDER THE FLOOR' if r.get('under_floor') else 'under the bar'} {r['series']} {NIGHT_BLOCK} ET: "
                   + (floor_text(r) or "markets not counted")
                   + ("" if r.get("under_floor") else f", the average one under the check's ${_f((res.get('bar') or {}).get('bar_usd'), BAR_USD):.2f}")
                   + f"; rewards {_f(r['prize']):.2f} a window, the scan's figure {said(r):.2f}")
    return out


def summary_lines(res: dict) -> List[str]:
    """The run in a few plain lines (the CLI's and the evidence pack's)."""
    rd = res.get("reads") or {}
    L = [f"{res.get('series_scored', 0)} series scored from the tape ({len(rd.get('refreshed') or [])} refreshed, "
         f"{rd.get('used', 0)} of {rd.get('budget', 0)} reads), {res.get('blocks_tested', 0)} blocks tested, "
         f"{len(res.get('ideas') or [])} pass the bar"]
    pl = pickoffs_line(res.get("pickoffs"))
    if pl:
        L.append(pl)
    rl = realisation_text((res.get("bar") or {}).get("night_realisation"))
    if rl:
        L.append(rl)
    L.extend(floor_lines(res))
    for sc in res.get("ideas") or []:
        po = pickoff_text(sc)
        L.append(f"  PASS {sc['series']} {sc['block']} ET: net {sc['net']:+.2f}/window x {sc['windows_left']} left "
                 + (f"{size_text(sc['size'])} " if sc.get("size") else "")
                 + (f"[all day: {sc['call']}] " if sc["block"] == NIGHT_BLOCK and sc.get("call") in ("ADD", "ADD WITH CARE")
                    else "")
                 +
                 f"(rewards {sc['prize']:.2f} floor-checked"
                 + (f", x{_f(sc.get('realisation')):g} of the scan's {_f(sc['prize_raw']):.2f}"
                    if sc.get("prize_raw") is not None else "")
                 + f", trading {sc['trading']:+.2f})"
                 + ("; UNDER THE FLOOR" if sc.get("under_floor") else "")
                 + (f"; {floor_text(sc)}" if floor_text(sc) else "")
                 + kept_text(sc) + f"; worst mark-out "
                 f"{sc['markout']['worst']}c on {sc['events']} events{' THIN' if sc['thin'] else ''}; q {sc['q']}"
                 + (f"; our own book: {po}" if po else "")
                 + (f"; STOPPED: {sc['stop']}" if sc.get("stop") else ""))
    for sc in res.get("vetoed") or []:
        L.append(f"  VETOED {sc['series']} {sc['block']} ET (net {sc['net']:+.2f}/window): {sc['veto']}"
                 + (f"; STOPPED: {sc['stop']}" if sc.get("stop") else ""))
    for sc in res.get("enroll") or []:
        L.append(f"  ENROLL {sc['series']}: the unquoted scan says {sc['call']} all day ({sc['call_why'][:80]})")
    nm = res.get("night_members") or {}
    if nm.get("error"):
        L.append(f"nights members' size FAILED: {nm['error']}")
    else:
        L.extend(member_lines(nm))
    for sc in res.get("near") or []:
        miss = "/".join(k for k, v in sc["bar"].items() if not v)
        L.append(f"  near {sc['series']} {sc['block']} ET: misses {miss}; net {sc['net']:+.2f}/window"
                 + kept_text(sc) + miss_text(sc)
                 + (f"; vetoed: {sc['veto']}" if sc.get("veto") else ""))
    if res.get("quiet_moved"):
        L.append(f"Quiet needs both bounds (R-261201-12): {res['quiet_moved']} blocks the old OR called quiet are "
                 "noisier inside their window than outside, each in the near misses with its ratio")
    if res.get("tax_cut"):
        L.append(f"Net after the family's tax (R-261202-05): {res['tax_cut']} day blocks fail the rewards check on "
                 "rewards x (1 - tax)")
    qw = res.get("quoted") or {}
    if qw.get("error"):
        L.append(f"quoted windows FAILED: {qw['error']}")
    elif qw and not qw.get("off"):
        import imm_quoted_windows
        L.extend(imm_quoted_windows.summary_lines(qw))
    return L


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Trading ideas from the data for the IMM daily review.")
    ap.add_argument("--day", help="the review day (default: yesterday in ET)")
    ap.add_argument("--no-tape", action="store_true", help="score from the kept tapes only (no reads)")
    ap.add_argument("--budget", type=int, default=None, help=f"read budget (default {READ_BUDGET})")
    a = ap.parse_args(argv)
    day = date.fromisoformat(a.day) if a.day else datetime.now(ET).date() - timedelta(days=1)
    tax_fn = None
    try:                                  # the review's own family tax (R-261202-05), as its collect passes it
        import imm_review
        tax_fn = imm_review.family_tax_fn()
    except Exception as e:  # noqa: BLE001
        print(f"family tax not read ({type(e).__name__}): day blocks keep the tape's net")
    res = run(day, budget=a.budget, tape=not a.no_tape, tax_fn=tax_fn)
    print("\n".join(summary_lines(res)).encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
