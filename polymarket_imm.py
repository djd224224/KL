"""Polymarket US incentive market maker -- incentive_mm.py's strategy on Polymarket US.

Polymarket US's Liquidity Incentive Program pays rent on resting orders. Every
second a random snapshot scores each order discountFactor^(ticks from that side's
best price) x size, walking out from the best price one whole level at a time
until targetSize contracts; levels past the one that reaches targetSize score
zero, and a side whose book never reaches targetSize pays nobody. Each side that
qualifies normalises to 1.0 per snapshot. A program with maxSpread pays a second
only when both sides reach targetSize with their size-adjusted prices (where each
walk lands) within maxSpread of their midpoint; otherwise the second is forfeited.
That is Kalshi's pre-2026-07-30 rule (git show 0ab89b8^:incentive_mm.py,
_side_share), so the IMM playbook carries over: join the touch, never lead, quote
only inside the walk, small size, breadth over depth, stand down before
catalysts (INCENTIVE_MM_STRATEGY.md).

Pools (polymarket.us/rewards): rewardPool is per time period and SHARED across
the program's markets for an event -- "never summed per market". This bot splits
it evenly over the event's markets in the program; that's conservative when some
of them don't qualify. Periods (docs.polymarket.us/incentives/liquidity.md):
  early        listing until 6h before the event        (opt-in)
  day_of       6h before until the event starts         (opt-in)
  live         event start until settlement -- in-game books are the pick-off
               regime the IMM stays out of              (opt-in, don't)
  daily_event  per-day pool on events with no fixed start (futures, politics),
               midnight to midnight ET                  (default)

Modes:
  python polymarket_imm.py               paper (default): live reads, simulated
                                         orders + fills, estimated reward accrual
  python polymarket_imm.py --scan        rank the reward markets once and exit
  python polymarket_imm.py --once        one cycle, then exit
  python polymarket_imm.py --preflight   validate the orders --live would send
                                         via /v1/order/preview (nothing placed)
  python polymarket_imm.py --live        REAL orders
  python polymarket_imm.py --cancel-all  cancel every open order this bot placed
  python polymarket_imm.py --earnings 7  rewards credited over the last N days
  python polymarket_imm.py --fair-test   the paper test of 2026-12-28: quote only
                                         markets polymarket_fair.py has a value for
                                         (add --scan for one ranking pass)

Config is PMIMM_* env vars (Config.from_env). Logs go to
run-logs/polymarket-imm/{paper,live}/ (the fair test's to .../fair-test/). A HALT
file in that directory cancels everything and idles the bot until it's removed. The fair
test also reads NO_STREAM there (at its start: books over REST), UNWIND_ONLY (it only closes what it holds) and market_stop.json one
level up (markets stopped by hand); its other controls are in polymarket_risk.py.

A restart of the live fair test leaves its orders resting (Jack 2026-12-30: "Restarts should leave
orders up to maximize quote time, like on kalshi"). restart_polymarket.ps1 writes RESTART in the
same directory; the bot ends after its next pass, and the next one takes the orders over and quotes
the same markets from its first pass (resume.json). A bot that was killed leaves them too. They are
cancelled instead after a HALT file or a loss stop, or while cancel_on_restart.txt lies one level up.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
import random
import re
import sys
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Tuple
from zoneinfo import ZoneInfo

import imm_single_instance
import polymarket_board as pb
import polymarket_fair as pf
import polymarket_feed
import polymarket_live as pl
import polymarket_match as mm
import polymarket_risk as pr
import polymarket_us_client
from polymarket_us_client import PolymarketUSClient, PolymarketUSError

PIPS = 10000             # prices are ints in 1/10,000 of a dollar (tick 0.01 = 100)
ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
# fees.md: a maker with under $10M a month gets no rebate since 2026-10-19 (0.0125 * C * p * (1-p)
# a fill before). A live fill carries what the exchange really paid.
MAKER_REBATE_THETA = 0.0
MARK_WIDE = 1000              # pips (10c): a book wider than this has no middle worth marking at
PENDING_GRACE_S = 5.0         # a fresh order may not show in /orders/open yet
# The fair test, live and paper
UNREAD_MAX = 3                # passes a market's orders rest without a readable book
NO_LIMIT = 10 ** 6             # max_markets / max_per_event with no limit
RANK_FILL = 0.98              # a ranking fills this much of a limit: prices move before the next one
SKIPPED_KEPT = 40             # markets a full limit kept out, written with each ranking
FOLLOW_BOOKS = 200            # markets on Polymarket's own price a ranking reads beside those worth following
# ... live only
GAP_S = 600.0                 # the exchange's position may differ from our fills this long
GAP_HALT_S = 4 * 3600.0
REJECT_PAUSE_S = 120.0        # a refused order's side rests this long
REJECTS_MAX = 10              # this many refused in a row ...
REJECTS_PAUSE_S = 300.0       # ... and nothing is placed for this long
CLOCK_S = 1.0                 # how far our clock and the exchange's may be apart
GONE_KEEP_S = 120.0           # a book older than this is not read any more (REST's cache: 30 s)
STREAM_LATE_S = 10.0          # the stream is 0.1 s behind; this long without a change we know of = ask REST about it
REST_OLD_S = 40.0             # a change REST does not show by now is not in any book (its cache: 30 s)
EARLY_S = 5.0                 # passes start at least this far apart, whatever the stream shows
WAKE_MOVE = 0.02              # what ends the wait for the next pass: the middle moved this much,
WAKE_QTY = 20.0               # this many contracts traded, or a fill of ours
LOOKUPS = 50                  # vanished orders looked up per pass: one fill can take the cash behind many
PLACES = 60                   # orders placed per pass at most: one that places 400 looks at nothing for a minute
PLACES_TOGETHER = 400         # ... where they go out, and the old ones come back, 20 a request: 40 requests, 3 seconds
NEW_KEPT = 6                  # one place in this many is kept for a new price: the others may renew an old order
RENEW_FROM = 0.6              # an order is renewed between this share of its time and all of it: not all at once
ORDER_DONE = ("FILLED", "CANCELED", "CANCELLED", "REJECTED", "EXPIRED", "REPLACED")
ID_KEEP_S = 2 * 86400.0       # our order ids are kept this long (an order lives 15 minutes)
STUCK_S = 600.0               # no new pass for this long: the process ends and the task starts it again
NIGHT_OFF = "night_off.txt"   # this file in the test's folder: the day's sizes at every hour
LEAN_OFF = "party_lean_off.txt"         # ... and this one: both ways count together against the parties' limit
EDGE_OFF = "better_side_off.txt"        # ... and this one: no quote where the book and the fair disagree
BUFFER_OFF = "buffer_off.txt"           # ... and this one: no buffers, and those that rest are cancelled
RENEW_OFF = "renew_all_off.txt"         # ... and this one: every order due is cancelled in the pass that finds it, as before 2027-01-01
BAND_OFF = "election_band_off.txt"      # ... and this one: a vote is quoted only with its middle from 5c to 95c, as before 2027-01-01
BATCH_OFF = "batch_off.txt"             # ... and this one: every order is sent in a request of its own, as before 2027-01-01
UP_OFF = "size_up_off.txt"              # ... and this one: no vote rests more than its day's size because Kalshi's bot quotes it too
UP_STATES_OFF = "states_up_off.txt"     # ... and this one: a state winner rests more only by that rule, as before 2027-01-01 15:00 ET
CANCEL_OFF = "cancel_batch_off.txt"     # ... and this one: a cancel is a request of its own and a pass renews 50, as before 2027-01-01 16:00 ET
SIZES_OFF = "named_sizes_off.txt"       # ... and this one: no size by pf.size_name, only by kind, as before 2027-01-01 16:00 ET
UP_STAYS = 1.15               # a vote that rests more keeps doing so while Polymarket pays this much of what Kalshi does
PRIORITY_OFF = "priority_off.txt"       # ... and this one, read when the bot starts: it keeps the priority its task gave it
RESTART = "RESTART"           # this file: end after the pass, leave the orders to the next run
CANCEL_ON_RESTART = "cancel_on_restart.txt"      # this one: a restart cancels them, as before 2026-12-30
RELIST_S = 120.0              # an ended daily program: how often the list is asked whether it is back ...
RELIST_MAX_S = 2 * 3600.0     # ... and for how long; the half-hourly read of the whole list goes on
BOOKS_S = 5.0                 # a resumed run waits this long at most for the stream's first books
# Buffers (Jack 2027-01-01: "add buffer only when necessary and when payoff justifies it and when the
# top of the book is 9c or more from 1/99"): contracts at 1c or 99c that bring a side to its target size
WALL = PIPS // 100            # where a bid buffer rests; an ask buffer as far under $1
BUFFER_ROOM = 9 * WALL        # our order at the top is at least this far from it
BUFFER_MIN = 500.0            # contracts; no other order of ours is as big, which is how one is told apart
BUFFER_PAD = 1.1              # rests this much more than is missing: other orders come and go
BUFFER_EDGE = 3.0             # what it adds to the pay, against the chance of losing its whole cost
BUFFER_STAYS = 1.5            # a market without one has to pay this much better to take the place of one that rests
# kind -> the chance a day that a side 9c or more away trades at 1c (99c) 15 minutes later, on
# Polymarket's own trades, 2026-12-12 to 12-31, rounded up. Kinds that are not here get no buffer:
# daily weather (15%) and coins jump there, and the others had too few days to tell
BUFFER_CHANCE = {"ski": 0.012, "ships": 0.018, "macro": 0.014, "elections": 0.013, "companies": 0.013,
                 "states": 0.005, "politicians": 0.006, "shows": 0.019, "sports": 0.005}

Level = Tuple[int, float]     # (price in pips, contracts)


LOG_DIR: Optional[str] = None  # set when the bot runs as a task: pythonw has no console


def log(msg: str) -> None:
    line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')}Z [PMIMM] {msg}"
    print(line, flush=True)
    if LOG_DIR:
        try:
            with open(os.path.join(LOG_DIR, f"bot_{datetime.now(ET):%Y-%m-%d}.log"), "a",
                      encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


_NANOS_RE = re.compile(r"(\.\d{6})\d+")


def remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def parse_ts(s: Optional[str]) -> Optional[datetime]:
    """ISO timestamps, including the API's nanosecond ones."""
    if not s:
        return None
    try:
        return datetime.fromisoformat(_NANOS_RE.sub(r"\1", s.replace("Z", "+00:00")))
    except ValueError:
        return None


FLOW_SIGN = {"ACTIVITY_TYPE_ACCOUNT_DEPOSIT": 1.0, "ACTIVITY_TYPE_ACCOUNT_ADVANCED_DEPOSIT": 1.0,
             "ACTIVITY_TYPE_ACCOUNT_WITHDRAWAL": -1.0, "ACTIVITY_TYPE_REFERRAL_BONUS": 1.0}


def net_flows(activities: List[dict], since: datetime) -> float:
    """Money moved in (+) or out (-) since `since`. Pending deposits count --
    they're already in currentBalance ("available soon") -- rejected ones don't."""
    total = 0.0
    for a in activities:
        ch = a.get("accountBalanceChange") or {}
        status = ch.get("status") or ""
        ts = parse_ts(ch.get("createTime"))
        if "REJECT" in status or "CANCEL" in status or "FAIL" in status or ts is None or ts < since:
            continue
        try:
            total += FLOW_SIGN.get(a.get("type"), 0.0) * float((ch.get("amount") or {}).get("value"))
        except (TypeError, ValueError):
            continue
    return total


def to_pips(value) -> Optional[int]:
    try:
        return int(round(float(value) * PIPS))
    except (TypeError, ValueError):
        return None


def price_str(pips: int) -> str:
    return f"{pips / PIPS:.4f}"


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def _parse_levels(spec: str) -> Tuple[Tuple[int, float], ...]:
    """'0:50,1:25' -> ((0, 50.0), (1, 25.0)): ticks behind the touch : contracts."""
    out = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        ticks, size = part.split(":")
        out.append((int(ticks), float(size)))
    return tuple(sorted(out))


@dataclass
class Config:
    # Daily pools only by default. Game-day periods (early, day_of) are opt-in:
    # pre-game is when lineup/injury news lands, and the first paper run (10/4)
    # got swept three times on one ITF match's bid within 35 minutes.
    periods: Tuple[str, ...] = ("daily_event", "daily")
    levels: Tuple[Tuple[int, float], ...] = ((0, 50.0),)
    max_markets: int = 10
    # One market per cluster: complementary markets of one event (preflight 10/4
    # picked both tec-mlb-nlds-sd-mil-...-w-sd and -w-mil) stack the same bet.
    max_per_event: int = 1
    # Per-program cap (0 = none): keeps one cheap program (table tennis, ITF)
    # from filling every slot when testing breadth across sports.
    max_per_program: int = 0
    budget: float = 200.0          # $ reserved across resting orders + inventory
    pos_cap: float = 100.0         # |net contracts| per market
    min_period_income: float = 1.50  # expected $ per market per period (payout floor is $1)
    mid_band: Tuple[float, float] = (0.05, 0.95)
    bands: Dict[str, Tuple[float, float]] = field(default_factory=dict)   # the same by pf.size_kind; not there = mid_band
    min_join: float = 10.0         # contracts an external level needs before we join it
    max_join_ticks: int = 3        # skip a side whose first real level is further behind the touch
    standdown_min: float = 15.0    # stop quoting a game this long before it starts
    poll_s: float = 10.0
    universe_s: float = 900.0
    candidate_books: int = 300     # books read per universe refresh
    follow_books: Optional[int] = None         # ... of markets on Polymarket's own price not yet worth following: FOLLOW_BOOKS
    dull_s: float = pf.po.DULL_S   # one where a ranking found nothing to rest is read again after this
    order_ttl_s: float = 900.0     # exchange-side expiry (GTD) so a dead bot's quotes die
    fill_cooldown_s: float = 300.0
    toxic_move: float = 0.05       # mark moving this far against a fill ...
    toxic_window_s: float = 300.0  # ... within this long halts the market
    toxic_halt_s: float = 4 * 3600.0   # 30 min let a held, picked-off market straight back in
    # Book-sanity guards (live 10/4, dipcc-usiran-nucl-2027-03-31): the touch
    # jumped 0.93 -> 0.62 -> 0.75 -> 0.87 in four minutes on bait orders that
    # appeared and vanished, while the market last traded at 0.30 and its
    # Dec-2026 sibling sat at 0.19. Joining that touch is buying a lure.
    breaker_move: float = 0.10     # mid range within breaker_window_s that halts the market
    breaker_window_s: float = 600.0
    breaker_halt_s: float = 1800.0
    anchor_max: float = 0.15       # stand down while mid is this far from the last trade
    # Drift accumulation (STRATEGY.md section 5, A_bleed): one side filling this
    # much net within the window while the mark moves against it stops that side
    # (live 10/5: BTC-100k bids filled 50/50/25 into a 0.16 -> 0.14 slide).
    accum_max: float = 75.0
    accum_window_s: float = 3600.0
    accum_halt_s: float = 3600.0
    daily_loss: float = 50.0       # equity drop from the ET-day anchor that halts the day; 0 = no such stop
    max_errors: int = 4            # consecutive failed cycles before cancel-all
    paper_cash: float = 1000.0
    include_programs: str = ""     # regex on programId; empty = all
    exclude_programs: str = ""
    categories: Tuple[str, ...] = ()   # e.g. ("POL",); empty = all
    # Sports futures in daily pools reprice with every game, and the bot can't
    # see the schedule: live 10/4 it got picked off on an MLB series market
    # (bid 0.38, mark 0.315 21s later) while that series' game was in play.
    # The fair test does see it for the ones in polymarket_sports.py: those are in.
    daily_exclude_categories: Tuple[str, ...] = ("SPR",)
    status_root: str = os.path.join(HERE, "run-logs", "polymarket-imm")
    # The fair test (2026-12-28). The defaults are the October bot's behavior.
    name: str = ""                 # a run of its own: status_root/<name>/{paper,live}
    fair_gate: bool = False        # quote only what polymarket_fair.py can price
    day_of_programs: str = ""      # regex on programId: its day_of pools are quoted too, whatever `periods` says
    sizes: Dict[str, float] = field(default_factory=dict)   # contracts a side by pf.size_kind; not there = `levels`
    night_hours: Tuple[int, int] = (0, 0)   # ET, from and to: when a market may rest and hold more than that ...
    night_times: Tuple[int, int] = (1, 1)   # ... up to this many times it; on a Saturday the second
    night_budget: float = 0.0      # `budget` in those hours, when it is larger
    edge_max: float = 0.0          # a middle past the fair's band by now, up to this far from it: the better side only
    fair_max_back: int = 1         # ticks behind the touch a side may go to stay on its side of the fair
    buffer: float = 0.0            # $ all buffers together may cost; 0 = none
    group_caps: Dict[str, float] = field(default_factory=dict)   # $ per shared bet (pf.groups), by kind or for one: "region:colorado"
    rest_share: float = 1.0        # what a resting dollar counts against group_caps; a held one counts in full
    book_threads: int = 1          # book reads in flight while quoting
    row_s: float = 0.0             # one cycle row per market at most this often (0 = every cycle)
    keep_state: bool = False       # positions, accruals and the day's totals survive a restart
    family_loss: float = 0.0       # $ a family may lose in an ET day before it is out until midnight
    up: int = 1                    # times its size a vote rests where Kalshi's bot quotes it too and this pays more (`_raise`)
    up_states: bool = False        # ... and every state winner, whoever quotes it and whatever it pays

    @classmethod
    def from_env(cls) -> "Config":
        e = os.environ.get
        c = cls()
        if e("PMIMM_PERIODS"):
            c.periods = tuple(p.strip() for p in e("PMIMM_PERIODS").split(",") if p.strip())
        if e("PMIMM_LEVELS"):
            c.levels = _parse_levels(e("PMIMM_LEVELS"))
        for name, attr, conv in (
                ("PMIMM_MAX_MARKETS", "max_markets", int),
                ("PMIMM_MAX_PER_EVENT", "max_per_event", int),
                ("PMIMM_MAX_PER_PROGRAM", "max_per_program", int),
                ("PMIMM_BUDGET", "budget", float),
                ("PMIMM_POS_CAP", "pos_cap", float),
                ("PMIMM_MIN_PERIOD_INCOME", "min_period_income", float),
                ("PMIMM_MIN_JOIN", "min_join", float),
                ("PMIMM_STANDDOWN_MIN", "standdown_min", float),
                ("PMIMM_POLL_S", "poll_s", float),
                ("PMIMM_UNIVERSE_S", "universe_s", float),
                ("PMIMM_CANDIDATE_BOOKS", "candidate_books", int),
                ("PMIMM_ORDER_TTL_S", "order_ttl_s", float),
                ("PMIMM_FILL_COOLDOWN_S", "fill_cooldown_s", float),
                ("PMIMM_TOXIC_MOVE", "toxic_move", float),
                ("PMIMM_TOXIC_HALT_S", "toxic_halt_s", float),
                ("PMIMM_BREAKER_MOVE", "breaker_move", float),
                ("PMIMM_BREAKER_HALT_S", "breaker_halt_s", float),
                ("PMIMM_ANCHOR_MAX", "anchor_max", float),
                ("PMIMM_ACCUM_MAX", "accum_max", float),
                ("PMIMM_DAILY_LOSS", "daily_loss", float),
                ("PMIMM_PAPER_CASH", "paper_cash", float),
                ("PMIMM_INCLUDE_PROGRAMS", "include_programs", str),
                ("PMIMM_EXCLUDE_PROGRAMS", "exclude_programs", str),
                ("PMIMM_STATUS_DIR", "status_root", str)):
            if e(name):
                setattr(c, attr, conv(e(name)))
        if e("PMIMM_MID_BAND"):
            lo, hi = e("PMIMM_MID_BAND").split(",")
            c.mid_band = (float(lo), float(hi))
        if e("PMIMM_CATEGORIES"):
            c.categories = tuple(x.strip().upper() for x in e("PMIMM_CATEGORIES").split(",")
                                 if x.strip())
        if e("PMIMM_DAILY_EXCLUDE_CATEGORIES") is not None:     # "" re-admits sports futures
            c.daily_exclude_categories = tuple(
                x.strip().upper() for x in e("PMIMM_DAILY_EXCLUDE_CATEGORIES").split(",") if x.strip())
        return c

    @classmethod
    def fair_test(cls) -> "Config":
        """The fair test's profile: small size, wide breadth, fair values only. Its dollars
        (budget, night_budget, paper_cash, daily_loss, family_loss, group_caps, rest_share, buffer) and
        its pass bar are in test.json, next to its logs: this repo is public. Without the file,
        October's budget applies."""
        c = cls.from_env()
        c.name, c.fair_gate, c.keep_state = "fair-test", True, True
        c.levels, c.pos_cap = ((0, 50.0),), 100.0
        # Jack 2026-12-30: elections, then "Yes" to ski and U.S. data, then "Raise awards to 100
        # too"; pos_cap stays, so one full fill ends that side
        # 2026-12-31, "Crypto can have a fair value bot simjlar to the kalshi crypto bot": 100 is the
        # size three weeks of Polymarket's own trades were replayed at
        c.sizes = {"election": 100.0, "ski": 100.0, "us_data": 100.0, "awards": 100.0, "crypto": 100.0}
        # Jack 2027-01-01: "Raise other elections to 150 a side. Central banks to 100, season long
        # sports to 100." (pf.size_name: these hold on Polymarket's own price too, `levels_own`)
        c.sizes.update({"election_other": 150.0, "central_bank": 100.0, "sports": 100.0})
        # Jack 2027-01-01: "bots price band should be extended for elections, just like kalshi", whose
        # election waves quote from 1c to 99c. 50 of the 65 markets in the 2028 pools traded under 5c
        # the same day, of the running mates priced under 1c: "Ok to be under 1c". Both sites quote
        # them in tenths of a cent, and a book still needs both its sides
        c.bands = {"election": (0.0, 1.0)}
        # Jack 2027-01-01: "Raise to 500 a side only elections markets that I quote on kalshi but
        # Polymarket has better ROI"
        c.up = 5
        c.up_states = True         # Jack 2027-01-01: "raise state winners to 500"
        # Jack 2026-12-30: "Apply the kalshi overnight size up too": the launcher's
        # IMM_HOUR_SIZE_MULT_NEXT and incentive_mm.SAT_QUIET_HOUR_MULT
        c.night_hours, c.night_times = (0, 9), (3, 4)
        # Jack 2026-12-30: "Quote daily weather too". It pays until its day starts, and no game is
        # among them: no stand-down before that
        c.day_of_programs, c.standdown_min = "^weather_daily_", 0.0
        # Jack 2027-01-01: "Remove market limit" (it was 900, 600 and 300 before). The dollars do
        # the limiting, and polymarket_feed carries any number of books
        c.max_markets = c.max_per_event = NO_LIMIT
        # Jack 2026-12-31: "when price disagrees in general, still quote the more advantageous side"
        c.edge_max = 0.10
        # Jack 2027-01-01: "remove 10c a day min" (it was 0.10: the $1 floor is on a day's TOTAL).
        # A market whose quotes would earn nothing is still left out
        c.min_period_income = 0.0
        # Jack 2027-01-01, of what a ranking left unread: "fix". It reads every market that has a
        # price of ours or is on Polymarket's own, at every ranking (they were 1,000 with an outside
        # price, 200 not yet followed, and one with nothing to rest only after two hours)
        c.candidate_books = c.follow_books = NO_LIMIT
        c.dull_s = 0.0
        c.poll_s, c.universe_s, c.row_s, c.book_threads = 20.0, 1800.0, 300.0, 8
        for k, v in test_json(c).items():
            if k in ("budget", "night_budget", "paper_cash", "daily_loss", "family_loss", "rest_share", "buffer"):
                setattr(c, k, float(v))
            elif k == "group_caps":
                c.group_caps = {str(g): float(x) for g, x in v.items()}
        return c

    def band_for(self, slug: str) -> Tuple[float, float]:
        """Where a market's middle must be for it to be quoted."""
        return self.bands.get(pf.size_kind(slug), self.mid_band) if self.bands else self.mid_band

    def _named(self, slug: str) -> Optional[float]:
        name = pf.size_name(slug) if self.sizes else ""
        if not name or name not in self.sizes or os.path.exists(os.path.join(self.status_root, self.name, SIZES_OFF)):
            return None
        return self.sizes[name]

    def levels_for(self, slug: str) -> Tuple[Tuple[int, float], ...]:
        size = self._named(slug) or (self.sizes.get(pf.size_kind(slug)) if self.sizes else None)
        return ((0, size),) if size else self.levels

    def levels_own(self, slug: str) -> Tuple[Tuple[int, float], ...]:
        """On Polymarket's own price: the plain size, but for a kind Jack sized by name."""
        size = self._named(slug)
        return ((0, size),) if size else self.levels

    def night(self, now: Optional[datetime] = None) -> int:
        """How many times its size a market may rest at this hour."""
        et = (now or datetime.now(timezone.utc)).astimezone(ET)
        if not self.night_hours[0] <= et.hour < self.night_hours[1] or \
                os.path.exists(os.path.join(self.status_root, self.name, NIGHT_OFF)):
            return 1
        return self.night_times[et.weekday() == 5]

    def budget_at(self, night: int) -> float:
        return max(self.budget, self.night_budget) if night > 1 else self.budget


def cap_of(caps: Dict[str, float], group: str) -> Optional[float]:
    """A shared bet's limit: its own if it has one, else that of what it is part of, its kind's last."""
    while group not in caps and ":" in group:
        group = group.rsplit(":", 1)[0]
    return caps.get(group)


def test_json(cfg: Config) -> dict:
    return pf.read_json(os.path.join(cfg.status_root, cfg.name, "test.json"))


# ---------------------------------------------------------------------------
# Books and the program's scoring rule (pure)
# ---------------------------------------------------------------------------

def parse_levels(raw) -> List[Level]:
    by_px: Dict[int, float] = {}
    for lv in raw or []:
        p = to_pips((lv.get("px") or {}).get("value"))
        try:
            q = float(lv.get("qty"))
        except (TypeError, ValueError):
            continue
        if p is not None and q > 0:
            by_px[p] = by_px.get(p, 0.0) + q
    return list(by_px.items())


def parse_book(md: dict) -> Tuple[List[Level], List[Level]]:
    """(bids best-first = descending, offers best-first = ascending), YES prices."""
    bids = sorted(parse_levels(md.get("bids")), key=lambda lv: -lv[0])
    offers = sorted(parse_levels(md.get("offers")), key=lambda lv: lv[0])
    return bids, offers


def book_stats(md: dict) -> Tuple[Optional[float], Optional[int]]:
    """(cumulative shares traded, last trade price in pips) for paper fills."""
    st = md.get("stats") or {}
    try:
        shares = float(st.get("sharesTraded"))
    except (TypeError, ValueError):
        shares = None
    return shares, to_pips((st.get("lastTradePx") or {}).get("value"))


@dataclass
class Tape:
    """What the paper fills need from one read, to compare with the next."""
    ts: float
    shares: Optional[float]      # cumulative contracts traded ...
    notional: Optional[float]    # ... and the dollars they traded for
    last_px: Optional[int]
    bid: Optional[int]
    ask: Optional[int]
    traded_at: Optional[str] = None      # when it last traded, as the exchange writes it


def traded_since(prev: Optional[Tape], cur: Tape) -> float:
    """Contracts traded between two reads. Every day at 5:30 PM ET Polymarket restates every
    market's count upwards: no trade, so the time of its last trade stands still. It was read as a
    burst everywhere at once, 149 stops in three minutes on 12/31."""
    if prev is None or None in (prev.shares, cur.shares) or (cur.traded_at and cur.traded_at == prev.traded_at):
        return 0.0
    return cur.shares - prev.shares


def book_time(md: dict) -> Optional[float]:
    """When the exchange last changed this book."""
    at = parse_ts(md.get("transactTime"))
    return at.timestamp() if at else None


def read_tape(md: dict, bids: List[Level], offers: List[Level], ts: float) -> Tape:
    shares, last_px = book_stats(md)
    try:
        notional = float(((md.get("stats") or {}).get("notionalTraded") or {}).get("value"))
    except (TypeError, ValueError):
        notional = None
    return Tape(ts, shares, notional, last_px, bids[0][0] if bids else None, offers[0][0] if offers else None,
                (md.get("stats") or {}).get("lastTradeSetTime"))


def book_mark(bids: List[Level], offers: List[Level]) -> Optional[int]:
    """Mid when two-sided, else the one touch there is, else None."""
    if bids and offers:
        return (bids[0][0] + offers[0][0]) // 2
    if bids or offers:
        return (bids or offers)[0][0]
    return None


def merge_own(levels: List[Level], own: Dict[int, float], descending: bool) -> List[Level]:
    by_px = dict(levels)
    for px, q in own.items():
        by_px[px] = by_px.get(px, 0.0) + q
    return sorted(by_px.items(), key=lambda lv: -lv[0] if descending else lv[0])


def subtract_own(levels: List[Level], own: Dict[int, float]) -> List[Level]:
    """The external book: a live read includes our own resting size -- unless
    the order is newer than the read. A level holding less than our size can't
    contain our order yet, so all of it is someone else's (live 10/4: three
    seconds after joining 42 contracts at 0.73 with 50, the read showed just
    the 42; subtracting 50 erased the level and the bot jumped to 0.46)."""
    out = []
    for px, q in levels:
        mine = own.get(px, 0.0)
        rest = q if q + 1e-9 < mine else q - mine
        if rest > 1e-9:
            out.append((px, rest))
    return out


@dataclass
class SideScore:
    total: float                 # everyone's discounted score inside the walk
    ours: float                  # our discounted score inside the walk
    qualifies: bool              # the walk reached targetSize
    sa_price: Optional[int]      # size-adjusted price: the level where the walk lands


def side_score(levels_best_first: List[Level], own: Dict[int, float], target: float,
               df: float, tick: int) -> SideScore:
    """One side of the book under the program rule. levels include our own size.
    The walk takes whole levels until cumulative raw size reaches target; the
    level that crosses target scores in full, deeper levels score nothing."""
    if not levels_best_first or target <= 0 or tick <= 0:
        return SideScore(0.0, 0.0, False, None)
    best = levels_best_first[0][0]
    total = ours = acc = 0.0
    for px, q in levels_best_first:
        w = df ** int(round(abs(best - px) / tick))
        total += w * q
        ours += w * min(own.get(px, 0.0), q)
        acc += q
        if acc >= target - 1e-9:
            return SideScore(total, ours, True, px)
    return SideScore(total, ours, False, None)


def second_pays(bid: SideScore, ask: SideScore,
                max_spread: Optional[int]) -> Tuple[bool, bool]:
    """Which sides pay this second. Without maxSpread each qualifying side pays
    on its own; with it, both sides must qualify and the size-adjusted prices
    must sit within maxSpread of their midpoint (gap <= 2 * maxSpread)."""
    if max_spread is None:
        return bid.qualifies, ask.qualifies
    if not (bid.qualifies and ask.qualifies):
        return False, False
    ok = (ask.sa_price - bid.sa_price) <= 2 * max_spread
    return ok, ok


@dataclass
class ShareEst:
    bid: float          # our fraction of the bid side's normalised 1.0
    ask: float
    bid_pays: bool
    ask_pays: bool
    bid_depth: float    # external contracts on the side
    ask_depth: float

    @property
    def mean(self) -> float:
        """Our fraction of the market's slice of the pool, valuing each side at
        half -- the period-average pattern when both sides qualify, which
        doesn't over-credit one-sided seconds (STRATEGY.md section 1)."""
        return ((self.bid if self.bid_pays else 0.0)
                + (self.ask if self.ask_pays else 0.0)) / 2.0


def estimate_share(ext_bids: List[Level], ext_offers: List[Level],
                   own_bids: Dict[int, float], own_asks: Dict[int, float],
                   target: float, df: float, tick: int,
                   max_spread: Optional[int]) -> ShareEst:
    b = side_score(merge_own(ext_bids, own_bids, True), own_bids, target, df, tick)
    a = side_score(merge_own(ext_offers, own_asks, False), own_asks, target, df, tick)
    bp, ap = second_pays(b, a, max_spread)
    return ShareEst(b.ours / b.total if bp and b.total > 0 else 0.0,
                    a.ours / a.total if ap and a.total > 0 else 0.0,
                    bp, ap, sum(q for _, q in ext_bids), sum(q for _, q in ext_offers))


def real_mark(bids: List[Level], offers: List[Level], min_join: float) -> Optional[int]:
    """Mid of the best levels with real size behind them. Dust can't move it:
    live 10/4 a 1-contract bid at 0.80 over real bids at 0.29 made the raw mid
    0.805 in a market whose fair was ~0.30."""
    rb, ra = join_price(bids, min_join), join_price(offers, min_join)
    if rb is not None and ra is not None:
        return (rb + ra) // 2
    return book_mark(bids, offers)


def steady_mark(bids: List[Level], offers: List[Level], min_join: float, last: Optional[int]) -> Optional[int]:
    """real_mark, for a book that may lose a side for a while. Without real size on both sides
    MARK_WIDE or closer, the last mark stays, moved only as far as what is still bid or asked
    says: a lone offer at 0.99 is no price, a lone offer at 0.05 is. None with no last one:
    the position is carried at cost."""
    rb, ra = join_price(bids, min_join), join_price(offers, min_join)
    if rb is not None and ra is not None and ra - rb <= MARK_WIDE:
        return (rb + ra) // 2
    if last is None or (rb is None and ra is None):
        return None
    if ra is not None:
        last = min(last, ra)
    return last if rb is None else max(last, rb)


def off_anchor(mark: Optional[int], last_px: Optional[int], anchor_max: float) -> bool:
    """Mid too far from where the market last traded: an unanchored book."""
    return mark is not None and last_px is not None and abs(mark - last_px) > anchor_max * PIPS


def mid_range(hist: List[Tuple[float, int]], now: float, window_s: float) -> int:
    """Trim hist to the window (in place) and return max - min of its mids."""
    while hist and hist[0][0] < now - window_s:
        hist.pop(0)
    return (max(m for _, m in hist) - min(m for _, m in hist)) if hist else 0


def accumulating_side(hist: List[Tuple[float, float, int]], now: float, side: str, qty: float,
                      px: int, mark: Optional[int], accum_max: float,
                      window_s: float) -> Optional[str]:
    """Record a fill (signed qty: bids +) and return the side to stop when net
    fills inside the window reach accum_max and the mark sits on the wrong side
    of where that run of fills started; else None."""
    hist.append((now, qty if side == "bid" else -qty, px))
    hist[:] = [h for h in hist if now - h[0] <= window_s]
    net = sum(q for _, q, _ in hist)
    if abs(net) < accum_max or mark is None:
        return None
    acc = "bid" if net > 0 else "ask"
    first_px = next(p for _, q, p in hist if (q > 0) == (net > 0))
    against = mark < first_px if acc == "bid" else mark > first_px
    return acc if against else None


def walk_end(levels_best_first: List[Level], target: float) -> Optional[int]:
    """Deepest scored price on a side, or None when the book never reaches target."""
    acc = 0.0
    for px, q in levels_best_first:
        acc += q
        if acc >= target - 1e-9:
            return px
    return None


# ---------------------------------------------------------------------------
# Programs -> candidate markets (pure)
# ---------------------------------------------------------------------------

_DATE_RE = re.compile(r"^(.*?-\d{4}-\d{2}-\d{2})(?:-|$)")


def event_key(slug: str) -> str:
    """The pool-sharing group within a program: the slug through its date
    ('asc-nfl-ari-nyg-2026-10-04-neg-3pt5' -> 'asc-nfl-ari-nyg-2026-10-04'),
    else the slug minus its last token ('nphc-scotus-ailcan' -> 'nphc-scotus')."""
    m = _DATE_RE.match(slug)
    if m:
        return m.group(1)
    return slug.rsplit("-", 1)[0] if "-" in slug else slug


_DATES_RE = re.compile(r"-(\d{4}-\d{2}-\d{2}|\d{2}-\d{2}-\d{4}).*$")


def cluster_key(slug: str) -> str:
    """One bet, for the per-event cap: the slug before its first date, so
    'aimc-anthropic-claude-6-2027-03-31' and '...-2027-06-30' (same release, two
    deadlines) or every line of one game land in the same cluster. Crypto slugs
    write dates MM-DD-YYYY (live 10/5: cpc-btc-100k-10-31-2026 and -12-31-2026
    were both quoted and filled as separate bets on one underlying)."""
    return _DATES_RE.sub("", slug) or slug


def period_window(period: str, tp: dict, event_start: Optional[datetime],
                  now: datetime) -> Optional[Tuple[datetime, datetime, float]]:
    """(start, end, seconds the pool is spread over) for the period around now."""
    six = timedelta(hours=6)
    if period in ("daily_event", "daily"):
        d0 = now.astimezone(ET).replace(hour=0, minute=0, second=0, microsecond=0)
        d1 = (d0 + timedelta(days=1, hours=3)).replace(hour=0)  # next ET midnight, DST-safe
        s, e = d0.astimezone(timezone.utc), d1.astimezone(timezone.utc)
        return s, e, (e - s).total_seconds()
    if event_start is None:
        return None
    if period == "day_of":
        return event_start - six, event_start, six.total_seconds()
    if period == "early":
        start = parse_ts(tp.get("start")) or event_start - timedelta(days=7)
        end = event_start - six
        return (start, end, (end - start).total_seconds()) if end > start else None
    if period == "live":
        end = parse_ts(tp.get("end")) or event_start + timedelta(hours=3)
        return event_start, end, max((end - event_start).total_seconds(), 1800.0)
    return None


@dataclass
class Slice:
    """One program period's claim on a market."""
    program_id: str
    period: str
    pool: float
    group_n: int                  # markets sharing the pool for this event
    rate_s: float                 # $/s of pool this market's slice pays (all traders)
    target: float
    df: float
    max_spread: Optional[int]     # pips
    stop: Optional[datetime]      # stop quoting at (period end / standdown)
    end: Optional[datetime] = None        # a daily program's last moment: it pays nothing after it


@dataclass
class Candidate:
    slug: str
    event: str
    category: str
    event_start: Optional[datetime]
    slices: List[Slice] = field(default_factory=list)

    @property
    def rate_s(self) -> float:
        return sum(s.rate_s for s in self.slices)

    @property
    def pay_s(self) -> float:
        """How much of a day it pays: a day_of pool's six hours, else all of it."""
        return 21600.0 if all(s.period == "day_of" for s in self.slices) else 86400.0

    @property
    def stop(self) -> Optional[datetime]:
        stops = [s.stop for s in self.slices if s.stop]
        return min(stops) if stops else None


def daily_periods(prog: dict, now: datetime) -> Tuple[int, int]:
    """(daily programs the list shows for this market, those of them that still pay)."""
    ends = [parse_ts(tp.get("end")) for tp in prog.get("timePeriods") or []
            if tp.get("period") in ("daily_event", "daily") and tp.get("status") == "active"
            and tp.get("programType") == "liquidityProgram"]
    return len(ends), sum(e is None or now < e for e in ends)


def build_universe(programs: List[dict], cfg: Config, now: datetime,
                   group: Callable[[str], str] = event_key) -> Dict[str, Candidate]:
    inc = re.compile(cfg.include_programs) if cfg.include_programs else None
    exc = re.compile(cfg.exclude_programs) if cfg.exclude_programs else None
    day_of = re.compile(cfg.day_of_programs) if cfg.day_of_programs else None
    entries = []
    for prog in programs:
        if prog.get("instrumentState", "INSTRUMENT_STATE_OPEN") != "INSTRUMENT_STATE_OPEN":
            continue
        slug = prog.get("marketSlug")
        cat = (prog.get("category") or "").upper()
        if not slug or (cfg.categories and cat not in cfg.categories):
            continue
        ev_start = parse_ts(prog.get("eventStartTime"))
        for tp in prog.get("timePeriods") or []:
            period = tp.get("period") or ""
            pid = tp.get("programId") or ""
            if (tp.get("programType") != "liquidityProgram" or tp.get("status") != "active"
                    or not (period in cfg.periods or (day_of and period == "day_of" and day_of.search(pid)))
                    or (period in ("daily_event", "daily") and cat in cfg.daily_exclude_categories
                        and not (cfg.fair_gate and pf.covers(slug)))
                    or (inc and not inc.search(pid)) or (exc and exc.search(pid))):
                continue
            win = period_window(period, tp, ev_start, now)
            if win is None or not (win[0] <= now < win[1]) or win[2] <= 0:
                continue
            entries.append((slug, cat, ev_start, pid, period, tp, win))
    group_n = Counter((pid, period, group(slug))
                      for slug, _, _, pid, period, _, _ in entries)
    cands: Dict[str, Candidate] = {}
    for slug, cat, ev_start, pid, period, tp, (_, w_end, w_len) in entries:
        n = group_n[(pid, period, group(slug))]
        pool = float(tp.get("rewardPool") or 0.0)
        daily = period in ("daily_event", "daily")
        stop = None if daily else w_end
        end = parse_ts(tp.get("end")) if daily else None
        if end is not None and now >= end:       # the feed lists it a while longer
            continue
        if ev_start and period in ("early", "day_of"):
            stop = min(stop, ev_start - timedelta(minutes=cfg.standdown_min))
        if stop is not None and now >= stop:
            continue
        ms = tp.get("maxSpread")
        c = cands.get(slug)
        if c is None:
            c = cands[slug] = Candidate(slug, group(slug), cat, ev_start)
        c.slices.append(Slice(pid, period, pool, n, pool / w_len / n,
                              float(tp.get("targetSize") or 0), float(tp.get("discountFactor") or 0.5),
                              to_pips(ms) if ms is not None else None, stop, end))
    return cands


# ---------------------------------------------------------------------------
# Quotes, orders, fills (pure)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Quote:
    side: str      # "bid" (buy YES) | "ask" (sell YES / buy NO)
    price: int     # YES price, pips
    size: float


def is_buffer(side: str, price: int, size: float) -> bool:
    return size >= BUFFER_MIN and price == (WALL if side == "bid" else PIPS - WALL)


def buffer_for(top: Quote, missing: float) -> Optional[Quote]:
    """The buffer that brings the side of `top`, our order there, to its target size, or None
    where that order is too near 1c or 99c."""
    wall = WALL if top.side == "bid" else PIPS - WALL
    if abs(top.price - wall) < BUFFER_ROOM:
        return None
    return Quote(top.side, wall, max(BUFFER_MIN, 100.0 * math.ceil(missing * BUFFER_PAD / 100)))


def quantize(size: float, min_qty: float) -> float:
    if min_qty <= 0:
        return size
    steps = int(size / min_qty + 1e-9)
    return round(steps * min_qty, 6)


def side_room(side: str, pos: float, cap: float) -> Tuple[float, float]:
    """(contracts this side may still add, size multiplier). The side a fill
    pushes further from flat halves at cap/2 and stops at cap."""
    exposure = pos if side == "bid" else -pos
    return max(0.0, cap - exposure), (0.5 if exposure >= cap / 2 else 1.0)


def join_price(ext: List[Level], min_join: float) -> Optional[int]:
    """The best external level with real size behind it. Dust at the touch
    doesn't count: following a 0.21-contract order in and out flipped one
    market's quotes every cycle (live 10/4), and joining dust alone is leading
    in all but name."""
    for px, q in ext:
        if q >= min_join - 1e-9:
            return px
    return None


def fair_side(side: str, px: int, tick: int, fair: float, max_back: int) -> Optional[int]:
    """`px`, or up to max_back ticks behind it, where a bid is not above the fair and an
    ask not below it; None when that is further back."""
    over = (px - fair * PIPS) if side == "bid" else (fair * PIPS - px)
    back = max(0, math.ceil(over / tick - 1e-9))
    if back > max_back:
        return None
    return px - back * tick if side == "bid" else px + back * tick


def build_quotes(ext_bids: List[Level], ext_offers: List[Level], tick: int, min_qty: float,
                 levels: Tuple[Tuple[int, float], ...], target: float, pos: float,
                 cfg: Config, halted_sides: frozenset = frozenset(),
                 fair: Optional[pf.Fair] = None, half_sides: frozenset = frozenset(),
                 times: int = 1, edge_max: float = 0.0, short: Optional[list] = None,
                 band: Optional[Tuple[float, float]] = None) -> List[Quote]:
    """Join the external touch (never improve it, never cross), only on rungs
    inside the qualification walk, only on sides that can reach target. With
    cfg.fair_gate, only around a fair the book agrees with, neither side past
    what the fair allows it (Fair.edge); where they disagree, by up to edge_max, only the side
    that trades at the better price: asks over the fair, bids under it. Further apart one of the
    two is likelier wrong than cheap, and Polymarket's own slow price is no second opinion. It is
    a bet one way, so it keeps the day's size overnight.
    half_sides rest half size. `times` is the overnight step, on the sizes and on the position cap.
    `short` is given the sides left out only because they hold too few contracts: (our orders, how
    many are missing with them). `band` is where the middle must be; None = cfg.mid_band.
    A fair that is a limit one way (`Fair.one_way`: a coin strike past the end of Kalshi's ladder,
    Jack 2027-01-02: "theze should quote") rests that side alone: at 97c the book of a near-certain
    strike has bids and no offer to lead, and its middle is by its nature outside any band."""
    way = fair.one_way if cfg.fair_gate and fair is not None else ""
    if (not ext_bids and way != "ask") or (not ext_offers and way != "bid"):
        return []                      # one-sided book: quoting it would be leading
    bb, ba = ext_bids[0][0] if ext_bids else 0, ext_offers[0][0] if ext_offers else PIPS
    if bb >= ba:
        return []
    mid = (bb + ba) / 2 / PIPS
    lo, hi = (0.0, 1.0) if way else band or cfg.mid_band
    if not (lo <= mid <= hi):
        return []
    if way:
        halted_sides = halted_sides | {"ask" if way == "bid" else "bid"}
    elif cfg.fair_gate:
        if fair is None:
            return []
        off = mid - fair.p
        if abs(off) > fair.band + 1e-9:
            if fair.source == "book" or abs(off) > edge_max + 1e-9:
                return []
            halted_sides, times = halted_sides | {"bid" if off > 0 else "ask"}, 1
    out: List[Quote] = []
    for side, ext, opp in (("bid", ext_bids, ba), ("ask", ext_offers, bb)):
        if side in halted_sides:
            continue
        # a size above the cap brings its cap along: one full fill still ends that side (150 a side, 2027-01-01)
        room, mult = side_room(side, pos, max(cfg.pos_cap, max((s for _, s in levels), default=0.0)) * times)
        mult *= times
        # the long-shot side's worst case is the far boundary: half size (STRATEGY.md 4.4)
        if (side == "ask" and mid <= 0.20) or (side == "bid" and mid >= 0.80):
            mult *= 0.5
        if side in half_sides:
            mult *= 0.5
        end = walk_end(ext, target)
        best = join_price(ext, cfg.min_join)
        # live 10/4: only dust above 0.01 put a NATO bid at 0.01, 30 ticks under
        # the touch -- scores ~0 and only ties up budget
        if best is None or abs(ext[0][0] - best) > cfg.max_join_ticks * tick:
            continue
        if cfg.fair_gate:
            best = fair_side(side, best, tick, fair.edge(side), cfg.fair_max_back)
            if best is None:
                continue
        side_q: List[Quote] = []
        for ticks_back, size in levels:
            px = best - ticks_back * tick if side == "bid" else best + ticks_back * tick
            if px < tick or px > PIPS - tick:
                continue
            if (side == "bid" and px >= opp) or (side == "ask" and px <= opp):
                continue
            if end is not None and ((side == "bid" and px < end) or (side == "ask" and px > end)):
                continue               # outside the walk: full risk, zero rent
            sz = quantize(min(size * mult, room - sum(q.size for q in side_q)), min_qty)
            if sz < max(min_qty, 1e-9):
                break
            side_q.append(Quote(side, px, sz))
        # a side that can't reach target even with us pays nobody (STRATEGY.md 4.3)
        missing = target - sum(q for _, q in ext) - sum(q.size for q in side_q)
        if missing <= 0:
            out.extend(side_q)
        elif side_q and short is not None:
            short.append((side_q, missing))
    return out


def reserve_dollars(quotes: List[Quote]) -> float:
    """Collateral the exchange reserves per instrument: only the riskier side of
    a two-sided quote. Also the worst case of one side swept to its boundary."""
    bid = sum(q.price * q.size for q in quotes if q.side == "bid") / PIPS
    ask = sum((PIPS - q.price) * q.size for q in quotes if q.side == "ask") / PIPS
    return max(bid, ask)


def buffer_dollars(quotes: List[Quote]) -> float:
    """What the buffers among them cost if they fill: 1c a contract, on either side."""
    return sum(q.size for q in quotes if is_buffer(q.side, q.price, q.size)) * WALL / PIPS


def added_by_side(quotes: List[Quote], pos: float) -> Tuple[float, float]:
    """What the bids, and what the asks, put at risk beyond closing `pos`."""
    out = []
    for side, closing in (("bid", max(0.0, -pos)), ("ask", max(0.0, pos))):
        cost = 0.0
        for q in sorted(quotes, key=lambda q: -q.price if side == "bid" else q.price):      # the best price fills first
            if q.side == side:
                new = max(0.0, q.size - closing)
                closing = max(0.0, closing - q.size)
                cost += new * (q.price if side == "bid" else PIPS - q.price) / PIPS
        out.append(cost)
    return out[0], out[1]


def added_dollars(quotes: List[Quote], pos: float) -> float:
    """What the quotes put at risk beyond closing `pos`: the riskier side."""
    return max(added_by_side(quotes, pos))


class Stake(NamedTuple):
    """The $ a market can lose: on what it holds, and on what its bids or its asks would add."""
    held: float = 0.0
    bids: float = 0.0
    asks: float = 0.0
    long: bool = True          # what it holds is YES
    part: float = 1.0          # the part of its dollars the shared bets count (`PolymarketIMM._raise`)

    @property
    def resting(self) -> float:
        return max(self.bids, self.asks)

    @property
    def usd(self) -> float:
        return self.held + self.resting


def closing_only(quotes: List[Quote], pos: float) -> List[Quote]:
    """The part of the quotes that works `pos` off."""
    side, left, out = ("ask" if pos > 0 else "bid"), abs(pos), []
    for q in quotes:
        if q.side == side and left > 1e-9 and not is_buffer(q.side, q.price, q.size):
            out.append(Quote(side, q.price, min(q.size, left)))
            left -= q.size
    return out


@dataclass
class LiveOrder:
    order_id: str
    slug: str
    side: str
    price: int
    remaining: float
    placed_ts: float
    ahead: float = 0.0     # paper: contracts that trade before ours does
    life: float = 1.0      # the share of its time after which it is renewed


def renew_first(orders: Iterable[LiveOrder], now_ts: float, ttl_s: float, poll_s: float, room: int) -> set:
    """The ids of the `room` orders nearest their end, among those due to be renewed. A pass places
    so many orders (PLACES) and used to cancel every order that was due: after one slow pass
    hundreds were due at once, all were cancelled, 60 were placed, and the cancels made the next
    pass slow too. Live 2027-01-01 12:21-12:35Z: two thirds of the resting orders were gone."""
    due = sorted((o for o in orders if not stays_up(o, now_ts, ttl_s, poll_s)), key=lambda o: o.placed_ts)
    return {o.order_id for o in due[:max(0, room)]}


def diff_orders(desired: List[Quote], live: List[LiveOrder], now_ts: float,
                ttl_s: float, poll_s: float, renew: Optional[set] = None) -> Tuple[List[LiveOrder], List[Quote]]:
    """(cancel, place). Keep a resting order at a wanted price unless it's
    larger than wanted (inventory skew shrank it) or about to expire. With `renew`, only the
    orders it names are replaced for their age: another one stays up, at its wanted price,
    until a pass has room to place its successor."""
    want = {(q.side, q.price): q for q in desired}
    kept = set()
    cancel = []
    for o in live:
        k = (o.side, o.price)
        q = want.get(k)
        if (q is not None and k not in kept and o.remaining > 0
                and o.remaining <= q.size * 1.05
                and (stays_up(o, now_ts, ttl_s, poll_s) or (renew is not None and o.order_id not in renew))):
            kept.add(k)
        else:
            cancel.append(o)
    return cancel, [q for k, q in want.items() if k not in kept]


def stays_up(o: LiveOrder, now_ts: float, ttl_s: float, poll_s: float) -> bool:
    """Not about to run out."""
    return now_ts - o.placed_ts < o.life * (ttl_s - 3 * poll_s)


def diff_buffers(desired: List[Quote], live: List[LiveOrder], now_ts: float,
                 ttl_s: float, poll_s: float, renew: Optional[set] = None) -> Tuple[List[LiveOrder], List[Quote]]:
    """(cancel, place). A buffer is an order like any other, there to be traded with (the exchange's
    rule 7.2(e) forbids orders meant to be cancelled before they fill): the price coming near it does
    not pull it. One that is no longer wanted runs out within its 15 minutes, and one that is too
    small or about to run out is replaced."""
    cancel: List[LiveOrder] = []
    place: List[Quote] = []
    for q in desired:
        mine = [o for o in live if o.side == q.side]
        fresh = [o for o in mine if stays_up(o, now_ts, ttl_s, poll_s) or (renew is not None and o.order_id not in renew)]
        if sum(o.remaining for o in fresh) * BUFFER_PAD < q.size:
            cancel += mine
            place.append(q)
    return cancel, place


def ahead_of(side: str, px: int, ext_bids: List[Level], ext_offers: List[Level]) -> float:
    """External contracts at `px` or better: what trades before an order that joins there."""
    if side == "bid":
        return sum(q for p, q in ext_bids if p >= px)
    return sum(q for p, q in ext_offers if p <= px)


TAPE_GAP_S = 900.0      # reads further apart than this say nothing about our place in line


def paper_fill(o: LiveOrder, ext_bids: List[Level], ext_offers: List[Level],
               prev: Optional[Tape], cur: Tape) -> float:
    """Contracts of a resting paper order that filled since the last read (updates o.ahead).

    All of it when the other side now offers our price, or when anything traded through
    it. Otherwise the volume that hit our side first eats the size that was there before
    us. The tape has no side, only contracts and dollars: an average trade price at the
    old bid means every trade was a sell, at the old ask a buy, in between a mix."""
    bb = ext_bids[0][0] if ext_bids else None
    ba = ext_offers[0][0] if ext_offers else None
    bid = o.side == "bid"
    if (bid and ba is not None and ba <= o.price) or (not bid and bb is not None and bb >= o.price):
        return o.remaining
    now_ahead = ahead_of(o.side, o.price, ext_bids, ext_offers)
    flow, traded = 0.0, traded_since(prev, cur)
    if traded > 0 and cur.ts - prev.ts <= TAPE_GAP_S:
        avg = None                              # average trade price, pips
        if None not in (prev.notional, cur.notional):
            avg = (cur.notional - prev.notional) / traded * PIPS
            avg = avg if 0 < avg < PIPS else None
        prints = [p for p in (avg, cur.last_px) if p is not None]
        if any(p < o.price - 0.5 if bid else p > o.price + 0.5 for p in prints):
            return o.remaining
        if avg is not None and None not in (prev.bid, prev.ask) and prev.ask > prev.bid:
            hit = (prev.ask - avg) if bid else (avg - prev.bid)
            flow = traded * min(max(hit / (prev.ask - prev.bid), 0.0), 1.0)
        elif cur.last_px == o.price:
            flow = traded
    fill = min(max(0.0, flow - o.ahead), o.remaining)
    o.ahead = min(max(0.0, o.ahead - flow), now_ahead)
    return fill


@dataclass
class Position:
    pos: float = 0.0       # YES contracts, short negative
    avg: float = 0.0       # average entry, pips
    realized: float = 0.0  # $ incl. maker rebates

    def apply_fill(self, side: str, qty: float, px: int, rebate: Optional[float] = None) -> None:
        """`rebate` = what the exchange paid (+) or took (-) on it, when we know."""
        signed = qty if side == "bid" else -qty
        p = px / PIPS
        self.realized += MAKER_REBATE_THETA * qty * p * (1 - p) if rebate is None else rebate
        if self.pos == 0 or (self.pos > 0) == (signed > 0):
            new = self.pos + signed
            self.avg = (self.avg * abs(self.pos) + px * abs(signed)) / abs(new)
            self.pos = new
            return
        close = min(abs(signed), abs(self.pos))
        per = (px - self.avg) if self.pos > 0 else (self.avg - px)
        self.realized += per * close / PIPS
        self.pos += signed
        if abs(self.pos) < 1e-9:
            self.pos, self.avg = 0.0, 0.0
        elif abs(signed) > close:
            self.avg = float(px)      # flipped through flat

    def mtm(self, mark: int) -> float:
        return self.pos * (mark - self.avg) / PIPS

    def settle(self, yes: float) -> None:
        self.realized += self.mtm(yes * PIPS)
        self.pos, self.avg = 0.0, 0.0


def resolved_yes(m: dict) -> Optional[float]:
    """What YES paid on a resolved market, else None."""
    if m.get("status") == "MARKET_STATUS_RESOLVED":
        for side in m.get("marketSides") or []:
            if side.get("long"):
                try:
                    return float(side.get("price"))
                except (TypeError, ValueError):
                    return None
    return None


def position_risk(pos: float, mark: int) -> float:
    """$ a position can still lose: a long down to 0, a short up to 1."""
    return pos * mark / PIPS if pos > 0 else -pos * (PIPS - mark) / PIPS


def read_journal(path: str) -> Dict[str, Tuple[Optional[str], float]]:
    """order id -> (market, when) for every order the bot placed."""
    rows = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    rows[r["order_id"]] = (r.get("slug"), float(r.get("ts") or 0.0))
                except (ValueError, KeyError, TypeError):
                    pass                         # a line cut short by a crash
    except FileNotFoundError:
        pass
    return rows


def order_intent(side: str, net_pos: float, qty: float) -> str:
    """Bids buy YES (or sell NO we hold); asks buy NO (or sell YES we hold).
    price.value is always the YES price."""
    if side == "bid":
        return "ORDER_INTENT_SELL_SHORT" if net_pos <= -qty else "ORDER_INTENT_BUY_LONG"
    return "ORDER_INTENT_SELL_LONG" if net_pos >= qty else "ORDER_INTENT_BUY_SHORT"


def side_of_order(o: dict) -> Optional[str]:
    intent = o.get("intent") or ""
    if intent in ("ORDER_INTENT_BUY_LONG", "ORDER_INTENT_SELL_SHORT"):
        return "bid"
    if intent in ("ORDER_INTENT_SELL_LONG", "ORDER_INTENT_BUY_SHORT"):
        return "ask"
    side = (o.get("side") or "").upper()
    return "bid" if "BUY" in side else "ask" if "SELL" in side else None


# ---------------------------------------------------------------------------
# The bot
# ---------------------------------------------------------------------------

@dataclass
class MarketInfo:
    tick: int
    min_qty: float
    question: str = ""     # markets with one question share a pool (October's credits)
    title: str = ""        # the person, on a who-wins market


@dataclass
class Selected:
    cand: Candidate
    info: MarketInfo
    est_rate_s: float = 0.0
    reserve: float = 0.0
    reduce_only: bool = False      # held, but over a limit: only the side that closes it
    times: int = 1                 # its size overnight, in day sizes: what the limits had room for
    buffer: bool = False           # the ranking gave it room for a buffer
    up: int = 1                    # its size at every hour, in day sizes: Kalshi's bot quotes it too and this pays more, or a state winner


class PolymarketIMM:
    def __init__(self, cfg: Config, live: bool, client: Optional[PolymarketUSClient] = None,
                 fairs: Optional[pf.FairBook] = None):
        self.cfg = cfg
        self.live = live
        # the live fair test keeps its own ledger from its own trades (polymarket_live.py);
        # October's live bot takes its inventory and P&L from the account
        self.booked = live and cfg.fair_gate
        self.client = client or PolymarketUSClient()
        self.dir = os.path.join(cfg.status_root, cfg.name, "live" if live else "paper")
        os.makedirs(self.dir, exist_ok=True)
        self.journal_path = os.path.join(self.dir, "order_journal.jsonl")
        self.halts_path = os.path.join(self.dir, "halts.json")
        self.universe: Dict[str, Candidate] = {}
        self.universe_ts = 0.0
        self._refresher: Optional[threading.Thread] = None
        self._pending = None
        self.selected: Dict[str, Selected] = {}
        self.info_cache: Dict[str, MarketInfo] = {}
        self.orders: Dict[str, LiveOrder] = {}          # ours, resting (sim in paper)
        self.positions: Dict[str, Position] = {}
        self.last_pos: Dict[str, float] = {}
        self.tapes: Dict[str, Tape] = {}
        self._paper_n = 0
        self.marks: Dict[str, int] = {}
        self.lasts: Dict[str, int] = {}                 # where each market last traded, for the dashboard
        self.cooldown: Dict[Tuple[str, str], float] = {}
        self.market_halt: Dict[str, float] = self._load_halts()
        self.recent_fills: Dict[str, List[Tuple[float, str, int]]] = {}
        self.mid_hist: Dict[str, List[Tuple[float, int]]] = {}
        self.fill_hist: Dict[str, List[Tuple[float, float, int]]] = {}
        self.off_anchor: set = set()
        self.est_rates: Dict[str, float] = {}
        self.accrued = 0.0
        self.accrued_day = 0.0
        self.day = self._et_day()
        self.equity_anchor: Optional[float] = None
        self.anchor_ts: Optional[datetime] = None
        self.flows = 0.0               # deposits - withdrawals since the anchor
        self._flows_ts = 0.0
        self.equity: Optional[float] = None
        self.halted_until = 0.0
        self.tif = "gtd"
        self.errors = 0
        self.pass_ts: Optional[float] = None    # when a pass last finished; status.json is written after a failed one too
        self.closed = False                     # the exchange answered 503 to the last one
        self.cycles = 0
        self.last_cycle_ts = time.time()
        self.started = datetime.now(timezone.utc)
        self.fairs = fairs or (pf.FairBook(
            os.path.join(self.dir, "fair"), log,
            stops=pr.Stops(os.path.join(cfg.status_root, cfg.name, "market_stop.json")),
            off_file=os.path.join(cfg.status_root, cfg.name, "new_events_off.txt"),
            weather_off_file=os.path.join(cfg.status_root, cfg.name, "weather_off.txt"),
            models_off_file=os.path.join(cfg.status_root, cfg.name, "weather_models_off.txt"),
            deeper_off_file=os.path.join(cfg.status_root, cfg.name, "weather_deeper_off.txt"),
            wide_off_file=os.path.join(cfg.status_root, cfg.name, "weather_wide_off.txt"),
            crypto_off_file=os.path.join(cfg.status_root, cfg.name, "crypto_off.txt"),
            yields_off_file=os.path.join(cfg.status_root, cfg.name, "treasury_off.txt"),
            homes_off_file=os.path.join(cfg.status_root, cfg.name, "zillow_off.txt"),
            figures_off_file=os.path.join(cfg.status_root, cfg.name, "figures_off.txt"),
            coins_off_file=os.path.join(cfg.status_root, cfg.name, "coin_each_off.txt"),
            ends_off_file=os.path.join(cfg.status_root, cfg.name, "coin_ends_off.txt"),
            book_off_file=os.path.join(cfg.status_root, cfg.name, "book_fairs_off.txt"),
            kalshi_off_file=os.path.join(cfg.status_root, cfg.name, "kalshi_kinds_off.txt"),
            awards_off_file=os.path.join(cfg.status_root, cfg.name, "awards_own_off.txt"),
            vp_off_file=os.path.join(cfg.status_root, cfg.name, "vp_own_off.txt"),
            calm_off_file=os.path.join(cfg.status_root, cfg.name, "calm_off.txt")) if cfg.fair_gate else None)
        self._ranked_on: tuple = (0, 1, frozenset())       # what `maybe_refresh` compares, at the current picks
        self._programs: List[dict] = []
        self._programs_ts = 0.0
        # daily programs that ended and may be listed again (`drop_ended`)
        self._awaited: Dict[str, int] = {}         # market -> the daily programs it had
        self._ended: Dict[str, Selected] = {}       # our picks among them, as we quoted them
        self._await_until = 0.0
        self._asked_ts = 0.0
        self._listed: Optional[Dict[str, Optional[Candidate]]] = None      # the worker's answer, for the loop
        self._row: Dict[str, List[float]] = {}     # market -> [row start, $ accrued, seconds]
        self._held_ts = 0.0
        self._state_ts = 0.0
        # the ET day so far, for the daily row
        self.up_s = 0.0                # seconds the loop ran and was allowed to quote
        self.day_fills = 0
        self.day_halted = False        # the daily loss stop fired
        self.fam_accrued: Dict[str, float] = {}
        self.fam_open: Dict[str, float] = {}       # each family's P&L at the day's start
        self.slug_accrued: Dict[str, float] = {}
        self.buffer_accrued = 0.0          # the part of the day's that only the buffers made possible
        self.buffers_on = cfg.buffer > 0
        self.wide_band = not os.path.exists(os.path.join(cfg.status_root, cfg.name, BAND_OFF))   # a kind's own band (Config.bands) applies
        self._renew_log_ts = 0.0
        self._pnl_ts = 0.0
        self.fair_seen: Dict[str, float] = {}      # source -> sum of markets with a fair, per sample
        self.fair_samples = 0
        # the fair test's risk controls
        self.risk = pr.RiskBook(self._title, log, sink=self._sink) if cfg.fair_gate else None
        self._holds_n = 0
        self.half: Dict[str, frozenset] = {}       # market -> sides at half size
        self.tops: Dict[str, tuple] = {}           # market -> the others' book at the last read
        self.new_fills: Dict[str, list] = {}       # market -> fills since its last read
        self.unread: Dict[str, int] = {}           # market -> failed book reads in a row
        self.night = 1                             # the overnight step of this pass
        self.use: Dict[str, Stake] = {}            # market -> what it can lose ...
        self.group_use: Counter = Counter()        # ... and per limit
        self.lean = True                           # the parties' limit holds each way on its own (`_bets`)
        self.edge_max = cfg.edge_max               # 0 while the better side is switched off
        # the live fair test's own books
        self._ledger: Dict[str, Position] = {}
        self.trades: Optional[pl.TradeTape] = None
        self.recon: Optional[pl.Reconciler] = None
        self.base_pos: Optional[Dict[str, float]] = None     # contracts on the account that are not ours
        self.gap_since: Dict[str, float] = {}
        self.my_ids: Dict[str, float] = {}         # our order ids -> when placed
        self.lost: List[tuple] = []                # creates without an answer: (slug, side, price, qty, ts)
        self.trouble: Counter = Counter()          # refused, vanished, ... today
        self._refused = 0                          # orders refused in a row
        self._place_off = 0.0
        self._queue: List[Tuple[str, Quote]] = []  # orders of this pass that go out together (`place_many`)
        self._cancels: List[LiveOrder] = []        # ... and the ones they replace, cancelled together first (`cancel_many`)
        self._slow = False                         # the exchange asked for fewer requests in this pass: it renews nothing more
        self._ids_ts = 0.0
        self._paid_ts = 0.0
        self._account_ts = 0.0
        self.account: dict = {}
        # Polymarket's stream (polymarket_feed.py): only run() opens it
        self.feed: Optional[polymarket_feed.PolymarketFeed] = None
        self.gone: List[Tuple[LiveOrder, float]] = []      # cancelled a moment ago, and when: an older book still has them
        self.changed: Dict[str, float] = {}        # market -> the last change of its book we know of
        self.seen: Dict[str, tuple] = {}           # market -> its middle and tape at the last pass
        self.early: Counter = Counter()            # why passes came early
        self.kept = 0                              # orders taken over from the run before
        self.handed_over = False                   # ours stay for the next one
        self._resumed = False                      # its picks are ours until the first ranking
        self._priced = False                       # a ranking of this run has read every fair
        if cfg.keep_state:
            self._load_state()
        if self.booked:
            self.my_ids = self._journal_recent()
            self.trades = self.trades or pl.TradeTape(time.time() - CLOCK_S, parse_ts)

    @property
    def ledger(self) -> Dict[str, Position]:
        """What this bot holds. `positions` is the account's net in a live run."""
        return self._ledger if self.booked else self.positions

    def _title(self, slug: str) -> str:
        info = self.info_cache.get(slug)
        return pf.po.title_of(slug, info.question, info.title) if info else ""

    # ------------------------------------------------------------- logging

    @staticmethod
    def _et_day() -> str:
        return datetime.now(ET).strftime("%Y-%m-%d")

    def _sink(self, name: str, row: dict) -> None:
        try:
            row = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **row}
            path = os.path.join(self.dir, f"{name}_{self._et_day()}.jsonl")
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, default=str) + "\n")
        except OSError:
            pass

    def _journal(self, row: dict) -> None:
        try:
            with open(self.journal_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        except OSError:
            pass

    def _load_halts(self) -> Dict[str, float]:
        """Market halts survive restarts (live 10/4: a restart would have put the
        bot straight back into the market that had just picked it off)."""
        try:
            with open(self.halts_path, "r", encoding="utf-8") as f:
                now = time.time()
                return {s: float(t) for s, t in json.load(f).items() if float(t) > now}
        except (OSError, ValueError, AttributeError):
            return {}

    def halt_market(self, slug: str, secs: float, reason: str) -> None:
        now = time.time()
        self.market_halt[slug] = max(self.market_halt.get(slug, 0), now + secs)
        self.cancel_market(slug, reason, buffers=False)
        try:
            tmp = self.halts_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({s: t for s, t in self.market_halt.items() if t > now}, f, indent=1)
            os.replace(tmp, self.halts_path)
        except OSError:
            pass

    def journal_ids(self) -> set:
        return set(read_journal(self.journal_path))

    def _journal_recent(self) -> Dict[str, float]:
        """Our order ids of the last two days; the journal is cut back to them."""
        rows = read_journal(self.journal_path)
        keep = {i: r for i, r in rows.items() if time.time() - r[1] < ID_KEEP_S}
        try:
            if len(keep) < len(rows):
                with open(self.journal_path + ".tmp", "w", encoding="utf-8") as f:
                    f.writelines(json.dumps({"order_id": i, "slug": s, "ts": t}) + "\n" for i, (s, t) in keep.items())
                os.replace(self.journal_path + ".tmp", self.journal_path)
        except OSError as e:                     # it is only longer than it has to be
            log(f"order journal not cut back: {e!r}")
        return {i: t for i, (_, t) in keep.items()}

    # ------------------------------------------------- state across restarts

    DAY_FIELDS = ("day", "accrued", "accrued_day", "up_s", "day_fills", "day_halted", "fam_accrued",
                  "fam_open", "fair_seen", "fair_samples", "slug_accrued", "buffer_accrued")

    def _keep_state(self) -> None:
        if self.cfg.keep_state and time.time() - self._state_ts >= 60:
            self._save_state()

    def _save_state(self) -> None:
        held = {s: p for s, p in list(self.ledger.items()) if p.pos or p.realized}
        state = {k: getattr(self, k) for k in self.DAY_FIELDS}
        state.update(equity=self.equity, equity_anchor=self.equity_anchor)
        if self.risk:
            state["risk"] = self.risk.dump()
        if self.booked:
            state.update(trades_from=self.trades.since, trades_seen=list(self.trades.seen), base_pos=self.base_pos)
        if self.booked or not self.live:         # October's live inventory comes from the exchange
            state["positions"] = {s: [p.pos, p.avg, p.realized] for s, p in held.items()}
            state["marks"] = {s: self.marks[s] for s in held if s in self.marks}
            state["lasts"] = {s: self.lasts[s] for s in held if s in self.lasts}
        try:
            pf.write_json(os.path.join(self.dir, "state.json"), state)
            self._state_ts = time.time()
            if self.booked:
                pf.write_json(os.path.join(self.dir, "resume.json"), self._resume_row())
        except OSError as e:
            log(f"state not saved: {e!r}")

    HISTORY = ("recent_fills", "mid_hist", "fill_hist")

    def _resume_row(self) -> dict:
        """What the next run needs to go on with the same quotes at its first pass, where a
        ranking would take it about 100 seconds. state.json has what must not be lost."""
        picks, left = (json.loads(json.dumps([asdict(sel) for sel in d.values()], default=lambda d: d.isoformat()))
                       for d in (self.selected, self._ended))
        return {"ts": time.time(), "picks": picks, "left": left, "awaited": [self._awaited, self._await_until],
                "cooldown": [[*key, until] for key, until in self.cooldown.items()], "lost": self.lost,
                "fairs": self.fairs.dump(), **{k: getattr(self, k) for k in self.HISTORY}}

    @staticmethod
    def _picks(rows: List[dict]) -> Dict[str, Selected]:
        picks = {}
        for p in rows:
            c = p["cand"]
            slices = [Slice(**{**x, "stop": parse_ts(x["stop"]), "end": parse_ts(x.get("end"))}) for x in c["slices"]]
            cand = Candidate(**{**c, "event_start": parse_ts(c["event_start"]), "slices": slices})
            picks[cand.slug] = Selected(**{**p, "cand": cand, "info": MarketInfo(**p["info"])})
        return picks

    def _resume(self) -> bool:
        """The last run's quotes, when its orders can still rest."""
        row = pf.read_json(os.path.join(self.dir, "resume.json"))
        if not row.get("picks") or time.time() - row.get("ts", 0) > self.cfg.order_ttl_s:
            return False
        try:
            picks, left = self._picks(row["picks"]), self._picks(row.get("left") or [])
            awaited, until = row.get("awaited") or ({}, 0.0)
            cooldown = {(slug, side): until for slug, side, until in row["cooldown"]}
            history = [{s: [tuple(x) for x in rows] for s, rows in row[k].items()} for k in self.HISTORY]
            lost = [tuple(x) for x in row["lost"]]
            self.fairs.load(row["fairs"])
        except (KeyError, TypeError, ValueError, AttributeError) as e:      # another version wrote it: rank first
            log(f"resume.json not used: {e!r}")
            return False
        self.cooldown, self.lost = cooldown, lost
        self._ended, self._awaited, self._await_until = left, dict(awaited), until
        for k, h in zip(self.HISTORY, history):
            setattr(self, k, h)
        self.selected, self.universe = picks, {s: sel.cand for s, sel in picks.items()}
        self._resumed = True
        return True

    def _may_keep(self) -> bool:
        """Whether our orders may rest while no bot runs. They expire on their own within order_ttl_s."""
        return self.booked and self.halted_until <= time.time() and not any(os.path.exists(p) for p in (
            os.path.join(self.cfg.status_root, "HALT"), os.path.join(self.dir, "HALT"),
            os.path.join(self.cfg.status_root, self.cfg.name, CANCEL_ON_RESTART)))

    def _load_state(self) -> None:
        path = os.path.join(self.dir, "state.json")
        state = pf.read_json(path)
        if self.booked and not state and os.path.exists(path):
            # starting blank would book none of what we hold and call it Jack's
            raise RuntimeError(f"{path} does not read: not starting without our positions")
        for k in self.DAY_FIELDS:
            if k in state:
                setattr(self, k, state[k])
        if self.day != self._et_day():           # midnight passed while down: that day still gets its row
            self.equity_anchor = state.get("equity_anchor")
        elif self.day_halted and self.cfg.daily_loss > 0:       # a restart does not end the day's loss stop; taking the stop away does
            self.halted_until = pr.day_end(time.time())
        if self.booked or not self.live:
            self.ledger.update({s: Position(*v) for s, v in (state.get("positions") or {}).items()})
            self.marks = {s: int(m) for s, m in (state.get("marks") or {}).items()}
            self.lasts = {s: int(m) for s, m in (state.get("lasts") or {}).items()}
        if self.risk:
            self.risk = pr.RiskBook(self._title, log, state.get("risk"), self._sink)
        if self.booked and state.get("trades_from"):
            self.trades = pl.TradeTape(float(state["trades_from"]), parse_ts, state.get("trades_seen"))
            self.base_pos = state.get("base_pos")
        for slug, row in pf.read_json(os.path.join(self.dir, "markets.json")).items():
            self.info_cache[slug] = MarketInfo(*row)

    def family_pnl(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for slug, p in list(self.ledger.items()):
            fam = pf.family(slug)
            out[fam] = out.get(fam, 0.0) + p.realized + p.mtm(self.marks.get(slug, int(p.avg)))
        return out

    # ------------------------------------------------------------ universe

    def read_programs(self) -> List[dict]:
        """The reward programs. The fair test keeps only the markets it could price and those
        the matcher may find a price for: the full list is 50,000 rows (100+ MB), so it is
        filtered page by page and re-read every universe_s, not at every ranking. It returns
        the ones with a price source, and the markets that split a pool with them."""
        if not self.cfg.fair_gate:
            return self.client.incentives()
        if not self._programs or time.time() - self._programs_ts >= self.cfg.universe_s:
            board, sports = [], 0

            def keep(p: dict) -> bool:
                nonlocal sports
                if pb.listed(p):
                    board.append(p)
                ours = bool(pf.covers(p.get("marketSlug") or ""))
                sports += (p.get("category") or "").upper() == "SPR" and p.get("instrumentState") not in pb.GONE and not ours
                return ours or mm.wanted(p)
            self._programs = self.client.incentives(keep=keep)
            self._programs_ts = time.time()
            self.fairs.board(board, sports)
            self.fairs.offer(p["marketSlug"] for p in self._programs if mm.wanted(p))
        return self._sharing()

    def _sharing(self) -> List[dict]:
        beside = pf.siblings()
        return [p for p in self._programs if p["marketSlug"] in beside or pf.covers(p["marketSlug"])]

    def learn_markets(self, slugs: List[str]) -> bool:
        """Read the question and title of every market not seen before, before any pool is
        split: a question known for half its markets would split its pool wrongly. True when
        the fairs have not priced some of these yet."""
        new = [s for s in slugs if s not in self.info_cache]
        if new:
            def one(slug: str) -> None:
                try:
                    self.market_info(slug)
                except PolymarketUSError as e:
                    log(f"skip {slug}: {e.status}")
            with ThreadPoolExecutor(max_workers=8) as ex:
                list(ex.map(one, new))
            pf.write_json(os.path.join(self.dir, "markets.json"),
                           {s: [i.tick, i.min_qty, i.question, i.title] for s, i in list(self.info_cache.items())})
        known = {s: self.info_cache[s] for s in slugs if s in self.info_cache}
        fresh = not known.keys() <= self.fairs.titles.keys()
        self.fairs.set_markets({s: i.title for s, i in known.items()}, {s: i.question for s, i in known.items()})
        return fresh

    def pool_key(self, slug: str) -> str:
        """The markets that split a pool: those with one question; in sport that is the player."""
        if pf.family(slug) == "sports":
            return event_key(slug)
        info = self.info_cache.get(slug)
        return (info.question if info else "") or pf.siblings().get(slug) or event_key(slug)

    def market_info(self, slug: str) -> Optional[MarketInfo]:
        info = self.info_cache.get(slug)
        if info is None:
            m = self.client.market(slug)
            tick = to_pips(m.get("orderPriceMinTickSize"))
            if not tick:
                return None
            info = MarketInfo(tick, float(m.get("minimumTradeQty") or 1.0),
                              m.get("question") or "", m.get("title") or "")
            self.info_cache[slug] = info
        return info

    def rest_book(self, slug: str) -> dict:
        md = self.client.book(slug)
        self.changed[slug] = max(self.changed.get(slug, 0.0), book_time(md) or 0.0)
        return md

    def read_book(self, slug: str) -> dict:
        """The stream's book; REST's, up to 30 seconds old, when the stream has none or lacks
        a change we know of: an order of ours, or one REST has shown. A new connection takes every
        market's book away for a while, so only a book REST has and the stream lacks is worth one,
        and never on a connection that is young itself: 1/01 each new one after a restart was given
        up again at once, a minute apart. 53 of the 78 alarms so far were over a lone cancel of ours."""
        md = self.feed.book(slug) if self.feed else None
        if md is None:
            return self.rest_book(slug)
        at, known = book_time(md), self.changed.get(slug, 0.0)
        if at is None or at >= known - CLOCK_S or time.time() - known < STREAM_LATE_S:
            return md
        rest = self.rest_book(slug)
        shown = book_time(rest) or 0.0
        if shown > at + CLOCK_S and time.time() - shown >= STREAM_LATE_S:
            stream = self.feed.lane(slug)
            if stream.down_since is None:
                self.changed.pop(slug, None)     # one new connection for it, not one a pass
                log(f"the stream lacks a change of {slug} from {time.time() - shown:.0f} s ago: connecting again")
                stream.again()
        elif time.time() - known >= REST_OLD_S:
            self.changed[slug] = shown
        return rest if shown > at else md

    def others(self, slug: str, md: dict) -> Tuple[List[Level], List[Level]]:
        """The book without our orders, as they stood when it was made. Against today's orders
        an old book makes the others too small after a place and too big after a cancel, and the
        bot cancelled and placed again for nothing (12/29)."""
        bids, offers = parse_book(md)
        if not self.live:
            return bids, offers
        at = book_time(md)
        return subtract_own(bids, self._own(slug, "bid", at)), subtract_own(offers, self._own(slug, "ask", at))

    def fetch_books(self, slugs: List[str]) -> Dict[str, Tuple[MarketInfo, dict]]:
        """slug -> (info, book) for many markets at once; the client's pacer
        keeps the total under the rate limit, threads just hide the latency."""
        def one(slug: str):
            try:
                info = self.market_info(slug)
                if info is None:
                    return slug, None
                md = self.rest_book(slug)        # what we quote is also checked against the stream here
                return slug, (info, self.read_book(slug) if self.feed and slug in self.selected else md)
            except PolymarketUSError as e:
                log(f"skip {slug}: {e.status}")
                return slug, None
        with ThreadPoolExecutor(max_workers=8) as ex:
            return {slug: r for slug, r in ex.map(one, slugs) if r is not None}

    def evaluate(self, cand: Candidate, info: MarketInfo, md: dict, at: Optional[float] = None,
                 times: int = 1, ranking: bool = False, settled: bool = False,
                 buffer: float = 0.0, rests: Optional[Dict[str, Tuple[float, bool]]] = None
                 ) -> Tuple[List[Quote], float, ShareEst]:
        """Quotes we'd rest (at the time `at`, at `times` the day's size), our expected $/s, and
        the share estimate. A `ranking` goes by the last fair where it is missing for the moment.
        On Polymarket's own price, and on a Treasury yield, a market rests the plain size, day and
        night; but a state winner raised by cfg.up_states rests that size there too (Jack 2027-01-01:
        "raise state winners to 500", of all of them). `settled` = as if its own price were already where the book stands. `buffer` = the $ all
        buffers here may cost; `rests` = by side what rests of them now, and whether it stays for a
        while yet: where it is enough, the side is quoted as long as it stays, for its money is spent
        either way."""
        bids, offers = self.others(cand.slug, md)
        main = max(cand.slices, key=lambda s: s.rate_s)
        pos = self.ledger.get(cand.slug, Position()).pos
        fair, levels = None, self.cfg.levels_for(cand.slug)
        short: List[Tuple[List[Quote], float]] = []
        if self.cfg.fair_gate:
            fair = self.fairs.lately(cand.slug, young=True) if ranking else self.fairs.get(cand.slug)
            if fair and fair.source in ("book", "yield"):
                if not (self.cfg.up_states and times >= self.cfg.up > 1 and pf.family(cand.slug) == "states"):
                    levels, times = self.cfg.levels_own(cand.slug), 1
                if settled and fair.source == "book" and bids and offers:
                    fair = replace(fair, p=book_mark(bids, offers) / PIPS)
        quotes = build_quotes(bids, offers, info.tick, info.min_qty, levels,
                              main.target, pos, self.cfg, self._halted_sides(cand.slug, at),
                              fair, self.half.get(cand.slug, frozenset()), times, self.edge_max, short,
                              self.cfg.band_for(cand.slug) if self.wide_band else None)

        def worth(quotes: List[Quote]) -> Tuple[float, ShareEst]:
            qb = {q.price: q.size for q in quotes if q.side == "bid"}
            qa = {q.price: q.size for q in quotes if q.side == "ask"}
            rate = 0.0
            est = estimate_share(bids, offers, qb, qa, main.target, main.df, info.tick, main.max_spread)
            for s in cand.slices:
                e = est if s is main else estimate_share(bids, offers, qb, qa, s.target, s.df,
                                                         info.tick, s.max_spread)
                rate += s.rate_s * e.mean
            return rate, est

        rate, est = worth(quotes)
        rests = rests or {}
        chance = BUFFER_CHANCE.get(pf.family(cand.slug)) if short and (buffer > 0 or rests) and main.max_spread is None else None
        spent = sum(size for size, _ in rests.values()) * WALL / PIPS
        for side_q, missing in short if chance else ():
            wall = buffer_for(side_q[0], missing)
            if wall is None:
                continue
            size, stays = rests.get(wall.side, (0.0, False))
            if stays and size * BUFFER_PAD >= wall.size:
                quotes = quotes + side_q + [replace(wall, size=size)]
                rate, est = worth(quotes)
                continue
            cost, spent_2 = buffer_dollars([wall]), spent + (wall.size - size) * WALL / PIPS
            if spent_2 > buffer + 1e-9:
                continue
            more = quotes + side_q + [wall]
            rate_2, est_2 = worth(more)
            if (rate_2 - rate) * cand.pay_s >= BUFFER_EDGE * chance * cost:
                quotes, rate, est, spent = more, rate_2, est_2, spent_2
        return quotes, rate, est

    def _pick_buffers(self, pool: Dict[str, Candidate], books: Dict[str, Tuple[MarketInfo, dict]],
                      at: Optional[float]) -> set:
        """The markets that may have a buffer until the next ranking: the most pay for its cost
        first, up to cfg.buffer together. One that rests keeps its place against a little more."""
        if not self.buffers_on:
            return set()
        rows, there = [], {o.slug for o in list(self.orders.values()) if is_buffer(o.side, o.price, o.remaining)}
        for slug, (info, md) in books.items():
            if md.get("state") in (None, "MARKET_STATE_OPEN"):
                quotes, rate, _ = self.evaluate(pool[slug], info, md, at, ranking=True, buffer=self.cfg.buffer)
                cost = buffer_dollars(quotes)
                if cost:
                    plain = self.evaluate(pool[slug], info, md, at, ranking=True)[1]
                    stays = BUFFER_STAYS if slug in there else 1.0
                    rows.append(((rate - plain) * pool[slug].pay_s / cost * stays, slug, cost))
        picked, left = set(), self.cfg.buffer
        for _, slug, cost in sorted(rows, reverse=True):
            if cost <= left:
                picked.add(slug)
                left -= cost
        return picked

    def _buffer_room(self, slug: str) -> float:
        """The $ all buffers here may cost now: what the other markets' leave of the whole."""
        if not (self.buffers_on and self.selected[slug].buffer):
            return 0.0
        return self.cfg.buffer - buffer_dollars([Quote(o.side, o.price, o.remaining)
                                                 for o in self.orders.values() if o.slug != slug])

    def _buffers_there(self, slug: str, now: float) -> Dict[str, Tuple[float, bool]]:
        """By side: the contracts of our buffers that rest here, and whether they stay for a while yet."""
        out: Dict[str, Tuple[float, bool]] = {}
        for o in self.orders.values() if self.buffers_on else ():
            if o.slug == slug and is_buffer(o.side, o.price, o.remaining):
                size, stays = out.get(o.side, (0.0, True))
                out[o.side] = size + o.remaining, stays and stays_up(o, now, self.cfg.order_ttl_s, self.cfg.poll_s)
        return out

    def _to_follow(self, cands: List[Candidate]) -> Dict[str, Candidate]:
        """Of the markets on Polymarket's own price, whose books this ranking reads: all worth
        following, then FOLLOW_BOOKS of those never read (the best paid first) and those whose
        last look is the longest ago."""
        now, most = time.time(), FOLLOW_BOOKS if self.cfg.follow_books is None else self.cfg.follow_books
        due = [(at, -c.rate_s, c.slug, c) for c in cands for at in [self.fairs.own.due(c.slug, now, self.cfg.dull_s)] if at is not None]
        live = [d for d in due if d[0] < 0]
        return {d[2]: d[3] for d in live + heapq.nsmallest(most, (d for d in due if d[0] >= 0), key=lambda d: d[:3])}

    def compute_selection(self, now: datetime) -> Tuple[Dict[str, Candidate], Dict[str, Selected], dict]:
        """Programs -> books -> ranked picks. Reads the bot's state but writes
        none of it, so it can run on the refresh thread while the loop quotes."""
        t0 = time.time()
        programs, follow = self.read_programs(), {}
        if self.cfg.fair_gate:
            if self.learn_markets(sorted({p["marketSlug"] for p in programs if pf.covers(p["marketSlug"])})) or not self._priced:
                self.fairs.refresh()             # a ranking needs the new markets' Kalshi prices now
                self._priced = True
            universe = {s: c for s, c in build_universe(programs, self.cfg, now, self.pool_key).items() if pf.covers(s)}
            fairs = {s: self.fairs.lately(s) for s in universe}
            ranked = [c for s, c in universe.items() if fairs[s] and fairs[s].source != "book"]
            follow = self._to_follow([c for s, c in universe.items()
                                      if (fairs[s].source == "book" if fairs[s] else self.fairs.follows(s))])
        else:
            universe = build_universe(programs, self.cfg, now)
            ranked = list(universe.values())
        ranked.sort(key=lambda c: -c.rate_s)
        keep = set(self.selected)
        held = {s for s, p in list(self.ledger.items()) if abs(p.pos) > 1e-9}
        # a hold that ends well before the next ranking does not cost a market its place
        at = time.time() + self.cfg.universe_s / 2 if self.risk else None
        pool = {**{c.slug: c for c in ranked[:self.cfg.candidate_books]}, **follow}
        pool.update({s: universe[s] for s in keep | held if s in universe})
        books = self.fetch_books(list(pool))
        scored, buffers = [], self._pick_buffers(pool, books, at)
        for slug, (info, md) in books.items():
            cand = pool[slug]
            if md.get("state") not in (None, "MARKET_STATE_OPEN"):
                continue
            if self.cfg.fair_gate:
                self.fairs.saw(slug, *self.others(slug, md), time.time())
            b_, o_ = parse_book(md)
            last_ = book_stats(md)[1]
            if self._off_anchor(real_mark(b_, o_, self.cfg.min_join), book_mark(b_, o_), last_) or \
                    self.market_halt.get(slug, 0) > time.time():
                continue
            quotes, rate, est = self.evaluate(cand, info, md, at, ranking=True,
                                              buffer=self.cfg.buffer if slug in buffers else 0.0)
            horizon = 86400.0 if cand.stop is None else (cand.stop - now).total_seconds()
            of_day = min(horizon, 86400.0)
            pays = bool(quotes) and rate > 0 and rate * of_day >= self.cfg.min_period_income
            if slug in follow and not self.fairs.aside(slug):       # a night market is followed before its hours
                worth = pays
                if not pays and self.fairs.settles(slug):       # it has to be read to see its price stand still
                    there = self.evaluate(cand, info, md, at, ranking=True, settled=True)
                    worth = bool(there[0]) and there[1] > 0 and there[1] * of_day >= self.cfg.min_period_income
                self.fairs.own.found(slug, worth, time.time())
            if not quotes or not (pays or slug in held):
                continue
            if self.cfg.fair_gate and not self.fairs.lately(slug):
                continue                         # its own price is followed for too short a time
            stake = Stake(0.0, *added_by_side(quotes, self._pos(slug)))
            reserve = stake.resting if self.risk else reserve_dollars(quotes)
            # inventory first, so the reducing side keeps working it off (paper 10/4:
            # a capped long got deselected and just sat); then IMM-style stickiness
            bonus = 100.0 if slug in held else 1.15 if slug in keep else 1.0
            scored.append((rate * 86400 / max(reserve, 1.0) * bonus, cand, info, rate, reserve, stake))
        scored.sort(key=lambda r: -r[0])
        night = self.cfg.night(now)
        budget = self.budget_dollars(night)
        fill = RANK_FILL if self.risk else 1.0
        chosen: Dict[str, Selected] = {}
        stakes: Dict[str, Stake] = {}
        per_cluster: Counter = Counter()
        per_program: Counter = Counter()
        risk = {s: position_risk(p.pos, self.marks.get(s, int(p.avg) or PIPS // 2))
                for s, p in list(self.ledger.items())}
        used = sum(risk.values())
        per_group: Counter = Counter()
        for s, r in risk.items():
            per_group.update({g: usd for g, (usd, _) in self._bets(s, Stake(r, long=self._pos(s) > 0, part=self._part(s))).items()})
        skipped = []                      # what a limit kept out, best first: the dashboard's opportunities
        for roi, cand, info, rate, reserve, stake in scored:
            if len(chosen) >= self.cfg.max_markets:
                break
            cluster = cluster_key(cand.slug)
            program = max(cand.slices, key=lambda s: s.rate_s).program_id
            adds = {g: self._counted(*usd) for g, usd in self._bets(cand.slug, stake).items() if usd[1]}
            full = [g for g, usd in adds.items() if per_group[g] + usd > fill * cap_of(self.cfg.group_caps, g)]
            if full or per_cluster[cluster] >= self.cfg.max_per_event or used + reserve > fill * budget or \
                    (self.cfg.max_per_program and per_program[program] >= self.cfg.max_per_program):
                if self.risk and cand.slug in held:      # no room to add, but it is still worked off
                    chosen[cand.slug] = Selected(cand, info, rate, 0.0, reduce_only=True)      # and no buffer
                elif self.risk and len(skipped) < SKIPPED_KEPT:
                    skipped.append({"slug": cand.slug, "est_day": round(rate * cand.pay_s, 2), "reserve": round(reserve, 2),
                                    "why": full[0] if full else "budget" if used + reserve > fill * budget else "event"})
                continue
            per_group.update(adds)
            chosen[cand.slug] = Selected(cand, info, rate, reserve, buffer=cand.slug in buffers)
            stakes[cand.slug] = stake
            per_cluster[cluster] += 1
            per_program[program] += 1
            used += reserve
        room = self._raise(chosen, stakes, books, at, fill * budget - used, per_group)
        if night > 1:
            self._size_up(chosen, stakes, books, night, at, room, per_group, fill)
        summary = {
            "universe": len(universe), "books": len(books), "scored": len(scored),
            "budget": round(budget, 2), "secs": round(time.time() - t0, 1),
            "chosen": [{"slug": s.cand.slug, "programs": [x.program_id for x in s.cand.slices],
                        "est_day": round(s.est_rate_s * s.cand.pay_s, 2), "reserve": round(s.reserve, 2),
                        **({"times": s.times} if s.times > 1 else {}), **({"up": s.up} if s.up > 1 else {})}
                       for s in chosen.values()], **({"skipped": skipped} if self.risk else {})}
        return universe, chosen, summary

    def _size_up(self, chosen: Dict[str, Selected], stakes: Dict[str, Stake], books: dict, night: int,
                 at: Optional[float], room: float, per_group: Counter, fill: float) -> None:
        """Overnight: a second, third ... day's size where the limits have room for it, the best
        next dollar first. Every pick already has its first: no market pays for another's third.
        A bigger order has to fit the shared bets' limits when it fills whole. Not for weather:
        its hours are the evening's, also where they run past midnight here. Nor for coins, which
        trade all night."""
        def step(sel: Selected) -> Optional[tuple]:
            times, slug = sel.times + 1, sel.cand.slug
            if times > night or sel.reduce_only or pf.family(slug) in ("weather", "crypto"):
                return None
            quotes, rate, _ = self.evaluate(sel.cand, sel.info, books[slug][1], at, times, ranking=True,
                                            buffer=self.cfg.buffer if sel.buffer else 0.0)
            stake, more = Stake(0.0, *added_by_side(quotes, self._pos(slug))), rate - sel.est_rate_s
            return (-more / max(stake.resting - sel.reserve, 1.0), slug, times, rate, stake) if more > 0 else None

        steps = [s for s in map(step, chosen.values()) if s]
        heapq.heapify(steps)
        while steps:
            _, slug, times, rate, stake = heapq.heappop(steps)
            sel, more = chosen[slug], stake.resting - chosen[slug].reserve
            was, new = self._bets(slug, stakes[slug]), self._bets(slug, stake)
            if more > room or any(usd and per_group[g] + usd - self._counted(*was[g]) > fill * cap_of(self.cfg.group_caps, g)
                                  for g, (_, usd) in new.items()):
                continue
            room -= more
            per_group.update({g: self._counted(*usd) - self._counted(*was[g]) for g, usd in new.items()})
            sel.times, sel.est_rate_s, sel.reserve, stakes[slug] = times, rate, stake.resting, stake
            after = step(sel)
            if after:
                heapq.heappush(steps, after)

    def _raise(self, chosen: Dict[str, Selected], stakes: Dict[str, Stake], books: dict, at: Optional[float],
               room: float, per_group: Counter) -> float:
        """At every hour: cfg.up times its size for a vote Kalshi's bot quotes too, where the
        bigger quote earns more here for every $1,000 resting than Kalshi's bot earns in that
        vote (Jack 2027-01-01: "Raise to 500 a side only elections markets that I quote on kalshi
        but Polymarket has better ROI"). Both are estimates (`pr.kalshi_pay`). The 2028 nominee and
        winner count as quoted there while no program pays them (`pr.KALSHI_NO_PROGRAM`). Only off Kalshi's own
        book: a vote on Polymarket's price rests the plain size. Its position limit grows with
        it, and the shared bets (person, event, party) count its dollars at one part in cfg.up: they
        fill at the same number of orders as before, each cfg.up times the money. The limit on all
        resting dollars counts them whole, the best paid first; returns what is left of `room`.

        With cfg.up_states every state winner is raised too, without either test and on whichever
        price it is quoted (Jack 2027-01-01: "raise state winners to 500"); UP_STATES_OFF leaves
        them to the rule above."""
        here = os.path.join(self.cfg.status_root, self.cfg.name)
        if self.cfg.up <= 1 or not self.risk or os.path.exists(os.path.join(here, UP_OFF)):
            return room
        states = self.cfg.up_states and not os.path.exists(os.path.join(here, UP_STATES_OFF))
        quoted, per_1k = pr.kalshi_pay(datetime.now(ET).date())
        rows = []
        for slug, sel in chosen.items() if quoted or states else ():
            fair = self.fairs.lately(slug) if pf.election(slug) and not sel.reduce_only else None
            if not fair:
                continue
            state, theirs = states and pf.family(slug) == "states", None
            if not state:
                if not quoted or fair.source != "twin" or not fair.ticker:
                    continue
                event = fair.ticker.rsplit("-", 1)[0]
                named = event in pr.KALSHI_NO_PROGRAM        # quoted there whenever it pays: it counts (Jack)
                if fair.ticker not in quoted and not named:
                    continue
                theirs = per_1k.get(event, 0.0 if named else None)
            quotes, rate, _ = self.evaluate(sel.cand, sel.info, books[slug][1], at, self.cfg.up, ranking=True,
                                            buffer=self.cfg.buffer if sel.buffer else 0.0)
            rests = sum(q.size * (q.price if q.side == "bid" else PIPS - q.price) for q in quotes) / PIPS
            if rests <= 0 or (not state and (theirs is None or rate <= sel.est_rate_s)):
                continue
            ours = 1000.0 * rate * sel.cand.pay_s / rests
            was = self.selected.get(slug)
            if state or ours * (UP_STAYS if was and was.up > 1 else 1.0) > theirs:
                rows.append((-ours, slug, rate, Stake(0.0, *added_by_side(quotes, self._pos(slug)), part=1.0 / self.cfg.up)))
        for _, slug, rate, stake in sorted(rows):
            sel, more = chosen[slug], stake.resting - chosen[slug].reserve
            if more > room:
                continue
            room -= more
            was, new = self._bets(slug, stakes[slug]), self._bets(slug, stake)
            per_group.update({g: self._counted(*usd) - self._counted(*was[g]) for g, usd in new.items()})
            sel.up = sel.times = self.cfg.up
            sel.est_rate_s, sel.reserve, stakes[slug] = rate, stake.resting, stake
        return room

    def _part(self, slug: str) -> float:
        """The part of a market's dollars its shared bets count: all, or one in cfg.up (`_raise`)."""
        sel = self.selected.get(slug)
        return 1.0 / sel.up if sel else 1.0

    def _groups(self, slug: str) -> List[str]:
        """The capped bets this market is part of: its event, and the bets events share."""
        if not self.cfg.group_caps or not self.risk:
            return []
        return [g for g in self.risk.keys(slug)[1:] if cap_of(self.cfg.group_caps, g) is not None]

    def _off_anchor(self, mark: Optional[int], raw: Optional[int], last_px: Optional[int]) -> bool:
        """The last trade is October's only outside opinion; a fair is a better one."""
        return not self.cfg.fair_gate and (off_anchor(mark, last_px, self.cfg.anchor_max)
                                           or off_anchor(raw, last_px, self.cfg.anchor_max))

    def apply_selection(self, universe: Dict[str, Candidate], chosen: Dict[str, Selected],
                        summary: dict) -> None:
        self.universe = universe
        dropped = [s for s in self.selected if s not in chosen]
        self.selected = chosen
        for slug in dropped:
            self.cancel_market(slug, "deselected")
        self._sink("selection", summary)
        log(f"universe {summary['universe']} in-window markets, {summary['books']} books, "
            f"{summary['scored']} viable, selected {len(chosen)} "
            f"(est ${sum(s.est_rate_s * s.cand.pay_s for s in chosen.values()):.2f}/day, "
            f"budget ${summary['budget']:.0f}) in {summary['secs']:.0f}s")

    def maybe_refresh(self, now_dt: datetime) -> None:
        """Re-rank every universe_s. The first pass runs inline (nothing to
        quote yet); later ones run on a thread and swap in when done, so the
        ~1 minute of reads never freezes requoting."""
        if self._pending is not None:
            pending, self._pending = self._pending, None
            self.apply_selection(*pending)
        if self._listed is not None:
            listed, self._listed = self._listed, None
            self.take_back(listed)
        if self._resumed:                        # first the quotes that are out, then the ranking
            self._resumed = False
            return
        now = time.time()
        # a new ski pass or new events re-rank at once: they change which markets have a fair;
        # so do the hours in which more may rest, and those of a day's weather, when they start and end
        changes = (self.fairs.changes if self.fairs else 0, self.cfg.night(now_dt),
                   pf.weather_paying(self.fairs.titles, now_dt) if self.fairs else frozenset())
        if self._refresher is not None and self._refresher.is_alive():
            return
        if now - self.universe_ts < self.cfg.universe_s and changes == self._ranked_on:
            self.ask_again(now)
            return
        self._ranked_on = changes
        if not self.universe:
            self.apply_selection(*self.compute_selection(now_dt))
            self.universe_ts = now
            return
        self.universe_ts = now

        def work():
            try:
                self._pending = self.compute_selection(now_dt)
            except Exception as e:      # retry in a minute, keep quoting the old picks
                log(f"universe refresh failed: {e!r}")
                self.universe_ts = time.time() - self.cfg.universe_s + 60
        self._refresher = threading.Thread(target=work, name="pmimm-refresh", daemon=True)
        self._refresher.start()

    def drop_ended(self, now_dt: datetime) -> None:
        """Out of what stopped paying: most daily programs ended together on 2026-12-31 at 7 PM ET,
        the other makers left, and we stayed until the next half-hourly read. The same programs
        were listed again 16 to 54 minutes later, so from here on the list is asked for these
        markets alone, every RELIST_S (`ask_again`), and our quotes return as they were."""
        gone = {slug: c for slug, c in self.universe.items()
                if any(s.end is not None and now_dt >= s.end for s in c.slices)}
        if not gone:
            return
        now, ours = time.time(), 0
        for p in self._programs:                 # with the markets that split a pool with ours
            had, pays = daily_periods(p, now_dt)
            if pays < had:
                self._awaited[p["marketSlug"]] = had
        for slug, cand in gone.items():
            self._awaited.setdefault(slug, sum(s.period in ("daily_event", "daily") for s in cand.slices))
            cand.slices = [s for s in cand.slices if s.end is None or now_dt < s.end]
            if not cand.slices:
                del self.universe[slug]
                if slug in self.selected:
                    self.cancel_market(slug, "its reward program ended")
                    self._ended[slug] = self.selected.pop(slug)
                    ours += 1
        self._await_until, self._asked_ts = now + RELIST_MAX_S, now
        log(f"reward programs ended in {len(self._awaited)} markets, {ours} of ours left: "
            f"asking every {RELIST_S / 60:.0f} min whether they are listed again")

    def ask_again(self, now: float) -> None:
        """Whether the programs that ended are back: seconds, where the whole list takes two
        minutes. In the ranking's place, so never beside one."""
        if not self._awaited or now - self._asked_ts < RELIST_S:
            return
        if now >= self._await_until:
            log(f"{len(self._awaited)} ended reward programs not listed again in {RELIST_MAX_S / 3600:.0f} h: "
                "left to the half-hourly read")
            self._awaited, self._ended = {}, {}
            return
        self._asked_ts = now

        def work():
            try:
                self._listed = self.listed_again(dict(self._awaited))
            except Exception as e:      # asked again in RELIST_S
                log(f"ended reward programs not read: {e!r}")
        self._refresher = threading.Thread(target=work, name="pmimm-relist", daemon=True)
        self._refresher.start()

    def listed_again(self, awaited: Dict[str, int]) -> Dict[str, Optional[Candidate]]:
        """Of the markets whose program ended, those that are paid again. None = not one to quote."""
        now = datetime.now(timezone.utc)
        rows = {p["marketSlug"]: p for p in self.client.incentives(symbols=sorted(awaited))
                if daily_periods(p, now)[1] >= awaited.get(p.get("marketSlug"), 1 << 30)}
        if not rows:
            return {}
        known = {p["marketSlug"]: p for p in self._programs}
        self._programs = list({**known, **rows}.values())
        cands = build_universe(self._sharing(), self.cfg, now, self.pool_key) if self.cfg.fair_gate else             build_universe(self._programs, self.cfg, now)
        return {s: cands.get(s) if not self.cfg.fair_gate or pf.covers(s) else None for s in rows}

    def take_back(self, listed: Dict[str, Optional[Candidate]]) -> None:
        """Our quotes return to the markets that are paid again; then a ranking, for the others.
        What a ranking has seen since keeps that ranking's answer."""
        ours = new = 0
        for slug, cand in listed.items():
            self._awaited.pop(slug, None)
            sel = self._ended.pop(slug, None)
            if cand is None:
                continue
            if slug in self.selected:            # another program paid on
                self.selected[slug].cand = cand
            elif slug not in self.universe and sel:
                sel.cand, self.selected[slug] = cand, sel
                ours += 1
            new += slug not in self.universe
            self.universe[slug] = cand
        if listed:
            log(f"{len(listed)} ended reward programs are listed again, {ours} of ours: {len(self._awaited)} to go")
        if new:
            self.universe_ts = 0.0

    def budget_dollars(self, night: int = 1) -> float:
        if not self.live or self.booked:         # resting orders use no cash up: trim() watches what is left
            return self.cfg.budget_at(night)
        try:
            bp = sum(float(b.get("buyingPower") or 0) for b in self.client.balances()
                     if b.get("currency", "USD") == "USD")
        except PolymarketUSError:
            bp = 0.0
        resting = sum(reserve_dollars([Quote(o.side, o.price, o.remaining)])
                      for o in list(self.orders.values()))
        return min(self.cfg.budget, bp + resting)

    # ------------------------------------------------- the fair test's limits, every pass

    def _stake(self, slug: str, quotes: List[Quote]) -> Stake:
        pos = self._pos(slug)
        return Stake(self._held_risk(slug), *added_by_side(quotes, pos), pos > 0, self._part(slug))

    def _bets(self, slug: str, stake: Stake) -> Dict[str, Tuple[float, float]]:
        """Limit -> ($ held, $ resting) of this market under it. The parties are two bets, as
        Kalshi's bot counts them by direction: what loses when Republicans gain ("party:2028:dem")
        and what loses when Democrats do, each up to the parties' whole limit. A bid on a Democrat
        and an ask on a Republican are the first, and what one holds never offsets the other."""
        out: Dict[str, Tuple[float, float]] = {}
        held, bids, asks = (x * stake.part for x in (stake.held, stake.bids, stake.asks))
        for g in self._groups(slug):
            if not (self.lean and g.startswith("party:")):
                out[g] = (held, max(bids, asks))
                continue
            up = pf.direction(slug) > 0
            for dem, name in ((True, ":dem"), (False, ":rep")):
                out[g + name] = (held if (stake.long == up) == dem else 0.0, bids if up == dem else asks)
        return out

    def _counted(self, held: float, resting: float) -> float:
        """What a market counts against the bets it shares (Jack 2026-12-29: "Like kalshi, can't
        I rest more size than the money i have"): most resting orders never fill."""
        return held + self.cfg.rest_share * resting

    def measure(self) -> Tuple[Dict[str, Stake], Counter]:
        """What each market can lose, and what counts against each limit."""
        self.lean, edge = (not os.path.exists(os.path.join(self.cfg.status_root, self.cfg.name, f)) for f in (LEAN_OFF, EDGE_OFF))
        self.edge_max = self.cfg.edge_max if edge else 0.0
        self.buffers_on = self.cfg.buffer > 0 and not os.path.exists(os.path.join(self.cfg.status_root, self.cfg.name, BUFFER_OFF))
        self.wide_band = not os.path.exists(os.path.join(self.cfg.status_root, self.cfg.name, BAND_OFF))
        resting: Dict[str, List[Quote]] = {}
        for o in list(self.orders.values()):
            resting.setdefault(o.slug, []).append(Quote(o.side, o.price, o.remaining))
        use = {slug: self._stake(slug, resting.get(slug, [])) for slug in set(resting) | set(self.ledger)}
        total: Counter = Counter({"budget": sum(stake.usd for stake in use.values())})
        for slug, stake in use.items():
            total.update({g: self._counted(*usd) for g, usd in self._bets(slug, stake).items()})
        return use, total

    def _pos(self, slug: str) -> float:
        p = self.ledger.get(slug)
        return p.pos if p else 0.0

    def _held_risk(self, slug: str) -> float:
        p = self.ledger.get(slug)
        return position_risk(p.pos, self.marks.get(slug, int(p.avg) or PIPS // 2)) if p and p.pos else 0.0

    def _more(self, slug: str, now: Stake, whole: bool = False) -> Dict[str, float]:
        """What each limit would count on top of now, were `now` this market's stake."""
        was = self.use.get(slug, Stake())
        had = self._bets(slug, was)
        return {"budget": now.usd - was.usd, **{g: (sum(usd) if whole else self._counted(*usd)) - self._counted(*had[g])
                                                for g, usd in self._bets(slug, now).items()}}

    def _fits(self, slug: str, quotes: List[Quote], whole: bool = False) -> bool:
        """Whether the limits have room for the quotes (`whole`: also once they fill whole).
        The free cash has to cover each market's on their own: the exchange refuses what it
        does not, and after a fill cancels it. A bet they add nothing to does not hold them back."""
        now, cash = self._stake(slug, quotes), self.account.get("buying_power")
        caps, bets = {**self.cfg.group_caps, "budget": self.cfg.budget_at(self.night)}, self._bets(slug, now)
        return (cash is None or now.resting <= cash) and all(
            self.group_use[g] + usd <= cap_of(caps, g) + 1e-6
            for g, usd in self._more(slug, now, whole).items() if g == "budget" or bets[g][1])

    def trim(self, slug: str, sel: Selected, quotes: List[Quote], unwind: bool) -> List[Quote]:
        """The quotes the limits leave room for: all of them, or only what closes a position."""
        now = self._stake(slug, quotes)
        if unwind or sel.reduce_only or not self._fits(slug, quotes):
            quotes = [q for q in closing_only(quotes, self._pos(slug)) if q.size >= sel.info.min_qty]
            now = now._replace(bids=0.0, asks=0.0)
        self.group_use.update(self._more(slug, now))
        self.use[slug] = now
        return quotes

    def watch_tape(self, slug: str, tape: Tape, ext_b: List[Level], ext_o: List[Level]) -> None:
        """Kalshi's burst and bait rules, on what traded since the last read."""
        prev, top = self.tapes.get(slug), self.tops.get(slug)
        traded, fills = traded_since(prev, tape), self.new_fills.pop(slug, [])
        for side in {f[0] for f in fills} if top else ():
            mine = [f for f in fills if f[0] == side]
            left = 0.0 if any(f[3] for f in mine) else 1.0
            if pr.baited(sum(f[2] for f in mine), left, ahead_of(side, mine[-1][1], *top), traded, self.cfg.min_join):
                self.risk.on_bait(slug, side, tape.ts)
        self.risk.on_tape(slug, traded, tape.ts)
        self.tops[slug] = (ext_b, ext_o)

    def watch_risk(self) -> None:
        """Once a pass: the person we are too short on, the family that lost its day."""
        now = time.time()
        people: Dict[str, float] = {}
        for slug, p in list(self.ledger.items()):
            for g in self.risk.groups(slug) if p.pos else ():
                if g.startswith("person:"):
                    people[g] = people.get(g, 0.0) + math.copysign(self._held_risk(slug) * self._part(slug), -p.pos)
        self.risk.on_people(people, self.cfg.group_caps.get("person"), now)
        if self.cfg.family_loss:
            for fam, pnl in self.family_pnl().items():
                if pnl - self.fam_open.get(fam, 0.0) <= -self.cfg.family_loss:
                    self.risk.on_family_loss(fam, now)
        self.risk.tidy(now)

    def look(self, slug: str, md: dict) -> str:
        """On the stream's thread: what the next pass should not wait for. Kalshi's bot acts
        between passes too."""
        if slug not in self.selected or slug not in self.seen:
            return ""
        (was, tape), mid = self.seen[slug], book_mark(*self.others(slug, md))
        if None not in (was, mid) and abs(mid - was) >= WAKE_MOVE * PIPS:
            return "jump"
        return "burst" if traded_since(tape, read_tape(md, [], [], 0.0)) >= WAKE_QTY else ""

    def cancel_held(self) -> None:
        """Cancel at once what a new hold covers, not when each market's turn comes."""
        n = sum(self.risk.counts.values())
        if n == self._holds_n:
            return
        self._holds_n = n
        hit = [o for o in list(self.orders.values())
               if not is_buffer(o.side, o.price, o.remaining) and o.side in self._halted_sides(o.slug)]
        if not hit:
            return
        if self.live:
            at = time.time()
            try:
                self.client.cancel_orders([(o.order_id, o.slug) for o in hit])
            except PolymarketUSError as e:       # each market's own pass cancels them
                log(f"batch cancel failed ({e.status})")
                return
            self._left(hit, at)
        for o in hit:
            self.orders.pop(o.order_id, None)
            self._sink("orders", {"op": "cancel", "id": o.order_id, "slug": o.slug, "side": o.side,
                                  "price": o.price / PIPS, "reason": "hold"})

    # --------------------------------------------------------------- state

    def _own(self, slug: str, side: str, at: Optional[float] = None) -> Dict[int, float]:
        """Our resting size by price: now, or in a book made at `at`."""
        rows = list(self.orders.values())       # snapshot: the refresh thread reads this too
        if at is not None:
            rows = [o for o in rows if o.placed_ts <= at + CLOCK_S] + [
                o for o, gone in self.gone if o.placed_ts <= at + CLOCK_S < gone]
        out: Dict[int, float] = {}
        for o in rows:
            if o.slug == slug and o.side == side:
                out[o.price] = out.get(o.price, 0.0) + o.remaining
        return out

    def _left(self, orders: List[LiveOrder], at: float) -> None:
        """Cancelled by a request made at `at`."""
        self.gone = [g for g in self.gone if at - g[1] < GONE_KEEP_S] + [(o, at) for o in orders]
        self.changed.update((o.slug, at) for o in orders)

    def _halted_sides(self, slug: str, at: Optional[float] = None) -> frozenset:
        now = at or time.time()
        if self.market_halt.get(slug, 0) > now:
            return frozenset(("bid", "ask"))
        out = {s for s in ("bid", "ask") if self.cooldown.get((slug, s), 0) > now}
        return frozenset(out.union(self.risk.blocked(slug, now)) if self.risk else out)

    def on_fill(self, slug: str, side: str, qty: float, px: int, source: str, swept: bool = False) -> None:
        self.book_fill(slug, side, qty, px, source)
        self.protect(slug, side, qty, px, swept)

    def book_fill(self, slug: str, side: str, qty: float, px: int, source: str,
                  rebate: Optional[float] = None, **more) -> None:
        self.day_fills += 1
        self._state_ts = 0.0           # save at the end of this cycle
        self._account_ts = 0.0         # and read what cash it left
        if self.booked or not self.live:
            self.ledger.setdefault(slug, Position()).apply_fill(side, qty, px, rebate)
        if rebate is not None:
            more["rebate"] = rebate
        fair = self.fairs.lately(slug) if self.fairs else None         # a trade is what makes a Kalshi book thin
        if fair:
            more.update(fair=round(fair.p, 4), fair_from=fair.source)
        self._sink("fills", {"slug": slug, "side": side, "qty": qty, "price": px / PIPS,
                             "source": source, **more})
        log(f"FILL {slug} {side} {qty:g} @ {px / PIPS:.4f} ({source})")

    def protect(self, slug: str, side: str, qty: float, px: int, swept: bool) -> None:
        """What a fill stops: that side of this market for a while, and what the risk
        controls add. `swept` = it took all that was left of our order."""
        now = time.time()
        self.cooldown[(slug, side)] = now + self.cfg.fill_cooldown_s
        self.recent_fills.setdefault(slug, []).append((now, side, px))
        acc = accumulating_side(self.fill_hist.setdefault(slug, []), now, side, qty, px,
                                self.marks.get(slug), self.cfg.accum_max, self.cfg.accum_window_s)
        if acc:
            self.cooldown[(slug, acc)] = now + self.cfg.accum_halt_s
            self._sink("toxic_halts", {"slug": slug, "kind": "accumulation", "side": acc,
                                       "net": sum(q for _, q, _ in self.fill_hist[slug])})
            log(f"DRIFT {slug}: {acc} side accumulated against the mark -> {acc}s off "
                f"{self.cfg.accum_halt_s / 60:.0f} min")
        if self.risk:
            self.new_fills.setdefault(slug, []).append((side, px, qty, swept))
            self.risk.on_fill(slug, side, qty, px, swept, now)

    def check_toxic(self, slug: str, mark: int) -> None:
        now = time.time()
        fills = [f for f in self.recent_fills.get(slug, []) if now - f[0] <= self.cfg.toxic_window_s]
        self.recent_fills[slug] = fills
        move = int(self.cfg.toxic_move * PIPS)
        for ts, side, px in fills:
            if (side == "bid" and mark <= px - move) or (side == "ask" and mark >= px + move):
                self.recent_fills[slug] = []
                self.halt_market(slug, self.cfg.toxic_halt_s, "toxic")
                self._sink("toxic_halts", {"slug": slug, "side": side, "fill_px": px / PIPS,
                                           "mark": mark / PIPS})
                log(f"TOXIC {slug}: {side} fill @ {px / PIPS:.4f}, mark {mark / PIPS:.4f} "
                    f"-> halted {self.cfg.toxic_halt_s / 60:.0f} min")
                if self.risk:
                    self.risk.on_toxic(slug, now)
                return

    def sync_account(self) -> None:
        """Live: positions are the truth for inventory; a change in net position
        between cycles is a fill on the side it moved."""
        raw = self.client.positions()
        net = {}
        for slug, p in raw.items():
            try:
                net[slug] = float(p.get("netPositionDecimal") or p.get("netPosition") or 0)
            except (TypeError, ValueError):
                continue
        for slug in set(net) | set(self.last_pos):
            prev, cur = self.last_pos.get(slug, 0.0), net.get(slug, 0.0)
            if abs(cur - prev) > 1e-9 and self.cycles > 0:
                side = "bid" if cur > prev else "ask"
                own = self._own(slug, side)
                px = max(own) if side == "bid" and own else min(own) if own else self.marks.get(slug, 0)
                self.on_fill(slug, side, abs(cur - prev), px, "position")
        self.last_pos = net
        for slug, q in net.items():
            p = self.positions.setdefault(slug, Position())
            p.pos = q
            # avgPx is an Amount, and for a short it's the NO price (live 10/4:
            # sold 25 YES at 0.15 -> avgPx 0.85); Position.avg is a YES price
            avg = to_pips((raw[slug].get("avgPx") or {}).get("value"))
            if avg:
                p.avg = float(PIPS - avg if q < 0 else avg)
        for slug in list(self.positions):
            if slug not in net:
                del self.positions[slug]
        # resting orders: exchange list (ours only) + very fresh local ones
        open_ids = set()
        for o in self.client.open_orders():
            oid = o.get("id")
            if oid not in self.orders:
                continue
            open_ids.add(oid)
            try:
                self.orders[oid].remaining = float(o.get("leavesQuantity") or 0)
            except (TypeError, ValueError):
                pass
        now = time.time()
        for oid in list(self.orders):
            if oid not in open_ids and now - self.orders[oid].placed_ts > PENDING_GRACE_S:
                del self.orders[oid]

    def sync_booked(self) -> None:
        """The live fair test's sync_account: our fills from our own trades. The net position
        is read too, because a change in it can come first: it pulls the quotes at once, and
        a difference that stays stops the market."""
        now = time.time()
        raw = self.client.positions()
        resting = self.client.open_orders()
        trades = self.trades.read(self.client)
        self.positions.clear()
        for slug, p in raw.items():
            q = pl.number(p.get("netPositionDecimal") or p.get("netPosition"))
            if q:
                self.positions[slug] = Position(q)          # the account's net: decides the order intents
        net = {s: p.pos for s, p in self.positions.items() if pf.covers(s)}
        if self.base_pos is None:
            self.base_pos = dict(net)                       # held before the first order of ours
            self._save_state()                              # a kill before the next save would lose that line
        if self.recon is None:
            self.recon = pl.Reconciler({s: self.base_pos.get(s, 0.0) + self._pos(s)
                                        for s in set(self.base_pos) | set(self.ledger)})
        listed = set()
        for o in resting:
            if o.get("id") in self.orders or (self._mine(o) and self._adopt(o)):
                listed.add(o["id"])
                left = pl.number(o.get("leavesQuantity"))
                if left is not None:
                    self.orders[o["id"]].remaining = left
        for t in trades:
            fills = pl.fills_of(t, self._mine, side_of_order)
            for f in fills:
                px = to_pips(f.px)
                fresh = self.recon.trade(f.slug, f.signed)
                self.book_fill(f.slug, f.side, f.qty, px, "trade", f.rebate, order_id=f.order_id,
                               trade_id=f.trade_id, traded_at=f.at, taker=f.taker)
                gone = f.left == 0 or f.order_id not in listed
                if gone:
                    self.orders.pop(f.order_id, None)
                if abs(fresh) > 1e-9:
                    self.protect(f.slug, f.side, abs(fresh), px, gone)
            self.trades.done(t, bool(fills), now)
        for slug in set(net) | set(self.recon.net):
            moved = self.recon.position(slug, net.get(slug, 0.0))
            side = "bid" if moved > 0 else "ask"
            mine = [o for o in self.orders.values() if (o.slug, o.side) == (slug, side)]
            if abs(moved) > 1e-9 and (mine or slug in self.selected):
                log(f"MOVED {slug}: {moved:+g} with no trade row yet")
                px = mine[0].price if mine else self.marks.get(slug, PIPS // 2)
                self.protect(slug, side, abs(moved), px, not any(o.order_id in listed for o in mine))
        looked = 0
        for oid, o in list(self.orders.items()):
            if oid in listed or now - o.placed_ts <= PENDING_GRACE_S:
                continue
            if now - o.placed_ts > self.cfg.order_ttl_s + 60:     # its own expiry took it
                del self.orders[oid]
            elif looked < LOOKUPS:
                looked += 1
                self._vanished(o)
        for slug in set(net) | set(self.ledger) | set(self.base_pos):
            self._check_gap(slug, net.get(slug, 0.0), now)
        if now - self._ids_ts > 3600:
            self._ids_ts = now
            self.my_ids = {i: t for i, t in self.my_ids.items() if now - t < ID_KEEP_S}
        self.cancel_held()

    def _keep_id(self, oid: str, slug: str) -> None:
        self.my_ids[oid] = time.time()
        self._journal({"order_id": oid, "slug": slug, "ts": self.my_ids[oid]})

    def _mine(self, o: dict) -> bool:
        """Ours by id, or the order a create without an answer turned out to have placed.
        Anything else on the account is Jack's."""
        if o.get("id") in self.my_ids:
            return True
        self.lost = [r for r in self.lost if time.time() - r[4] <= self.cfg.order_ttl_s + 60]    # expired by now
        made = parse_ts(o.get("createTime") or o.get("insertTime"))
        what = (o.get("marketSlug"), side_of_order(o), to_pips(pl.number(o.get("price"))), pl.number(o.get("quantity")))
        for row in self.lost if made else ():
            if row[:4] == what and made.timestamp() >= row[4] - 5.0:
                self.lost.remove(row)
                self._keep_id(o["id"], what[0])
                log(f"found the order of a create without an answer: {what[0]} {what[1]}")
                return True
        return False

    def _adopt(self, o: dict) -> bool:
        """An order of ours the exchange still has and we did not: the last run's, or a cancel
        that did not take."""
        side, px, made = side_of_order(o), to_pips(pl.number(o.get("price"))), parse_ts(o.get("createTime"))
        if side is None or px is None:
            return False
        if not self.cycles or (made and made < self.started):    # the exchange's clock can be ahead of ours
            self.kept += 1
        else:
            self.trouble["strays"] += 1
        self.orders[o["id"]] = LiveOrder(o["id"], o.get("marketSlug") or "", side, px,
                                         pl.number(o.get("leavesQuantity")) or 0.0,
                                         made.timestamp() if made else time.time(),
                                         life=random.uniform(RENEW_FROM, 1.0))
        return True

    def _vanished(self, o: LiveOrder) -> None:
        """An order the open list does not have: filled, refused after a 200, or left out by
        mistake. It counts as resting until the exchange says it is done, or its expiry passes:
        placing another beside it would double the size outside every limit."""
        try:
            state = self.client.order(o.order_id).get("state") or "?"
        except PolymarketUSError as e:
            if e.status == 503:
                raise
            state = f"unread ({e.status})"
        self.trouble["vanished"] += 1
        if state.replace("ORDER_STATE_", "") not in ORDER_DONE:
            return
        self.orders.pop(o.order_id, None)
        if state.endswith("FILLED"):             # its trade row is on the way: that side waits for it
            key = (o.slug, o.side)
            self.cooldown[key] = max(self.cooldown.get(key, 0.0), time.time() + REJECT_PAUSE_S)
            return
        self._sink("orders", {"op": "vanished", "id": o.order_id, "slug": o.slug, "side": o.side,
                              "price": o.price / PIPS, "state": state})
        if "REJECT" in state:
            self._refuse(o.slug, o.side, state)

    def _refuse(self, slug: str, side: str, why: str) -> None:
        """An order the exchange did not take: that side rests, and many in a row stop all placing."""
        now = time.time()
        self.trouble["refused"] += 1
        self.cooldown[(slug, side)] = max(self.cooldown.get((slug, side), 0.0), now + REJECT_PAUSE_S)
        self._refused += 1
        if self._refused >= REJECTS_MAX:
            self._refused, self._place_off = 0, now + REJECTS_PAUSE_S
            self.trouble["placing stopped"] += 1
            log(f"{REJECTS_MAX} orders refused in a row ({why[:120]}): nothing placed for {REJECTS_PAUSE_S / 60:.0f} min")
            self._sink("risk", {"event": "orders_refused", "why": why[:300]})

    def _check_gap(self, slug: str, net: float, now: float) -> None:
        """The account's net against our fills. One that stays is a resolved market, a trade
        by hand, or a fill we never saw: only the first is not worth stopping for."""
        gap = net - self.base_pos.get(slug, 0.0) - self._pos(slug)
        if abs(gap) < 1e-6:
            self.gap_since.pop(slug, None)
            self.recon.settle(slug)
            return
        if now - self.gap_since.setdefault(slug, now) < GAP_S:
            return
        try:
            yes = resolved_yes(self.client.market(slug))
        except PolymarketUSError:
            return                               # next pass asks again
        if yes is not None:
            self._settle(slug, yes)
        else:
            self.trouble["position gaps"] += 1
            self.halt_market(slug, GAP_HALT_S, "position gap")
            self._sink("risk", {"event": "position_gap", "slug": slug, "account": net, "ours": self._pos(slug), "gap": gap})
            log(f"POSITION GAP {slug}: the account has {net:+g}, our fills say "
                f"{net - gap:+g} -> market halted {GAP_HALT_S / 3600:.0f} h")
        self.base_pos[slug] = net - self._pos(slug)
        self.gap_since.pop(slug, None)
        self.recon.settle(slug)

    def read_slow(self) -> None:
        """The live fair test's slow reads: the account's cash, and what was paid."""
        now = time.time()
        try:
            if now - self._account_ts >= 300:
                self._account_ts = now
                rows = self.client.balances()
                self.account = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **{
                    k: round(sum(float(b.get(f) or 0) for b in rows), 2)
                    for k, f in (("balance", "currentBalance"), ("buying_power", "buyingPower"),
                                 ("margin", "marginRequirement"))}}
            if now - self._paid_ts >= 3600:
                self._paid_ts = now
                start = datetime.fromtimestamp(self.trades.since, ET).date()
                days: Dict[str, Dict[str, float]] = {}
                for r in self.client.incentive_earnings(start.isoformat(), datetime.now(ET).date().isoformat()):
                    slug = r.get("marketSlug") or ""
                    if pf.covers(slug):
                        day = days.setdefault(str(r.get("date"))[:10], {})
                        fam = pf.family(slug)
                        day[fam] = round(day.get(fam, 0.0) + float(r.get("reward") or 0), 4)
                pf.write_json(os.path.join(self.dir, "earnings.json"),
                              {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "days": days})
        except (PolymarketUSError, OSError, TypeError, ValueError) as e:
            log(f"slow read failed: {e!r}")

    def update_equity(self) -> None:
        if self.booked:                          # P&L since the first live order
            self.equity = sum(p.realized + p.mtm(self.marks.get(s, int(p.avg))) for s, p in self.ledger.items())
        elif self.live:
            try:
                bals = self.client.balances()
            except PolymarketUSError:
                return
            # currentBalance still holds the margin posted against shorts (live
            # 10/4: a 25-lot short at 0.15 left currentBalance = buyingPower +
            # $25 marginRequirement). Shorts are valued below as long NO, so
            # leaving the margin in counted ~$25 twice.
            cash = sum(float(b.get("currentBalance") or 0) - float(b.get("marginRequirement") or 0)
                       for b in bals)
            value = 0.0
            for slug, p in list(self.positions.items()):
                if slug not in self.selected:       # quoted markets get marked in the loop
                    try:
                        mark = real_mark(*parse_book(self.client.book(slug)), self.cfg.min_join)
                        if mark is not None:
                            self.marks[slug] = mark
                    except PolymarketUSError:
                        pass
                # no mark at all: carry at cost rather than 0 (a fake loss would trip the halt)
                mark = self.marks.get(slug, int(p.avg) or PIPS // 2)
                value += p.pos * mark / PIPS if p.pos > 0 else -p.pos * (PIPS - mark) / PIPS
            self.equity = cash + value
        else:
            self.equity = self.cfg.paper_cash + sum(
                p.realized + p.mtm(self.marks.get(s, int(p.avg))) for s, p in self.positions.items())
        day = self._et_day()
        if day != self.day or self.equity_anchor is None:
            if day != self.day:
                if self.risk:
                    self.pnl_row()               # where the day ended, before it is cleared
                self._sink("daily", self.day_row())
                self.accrued_day, self.up_s, self.day_fills, self.day_halted = 0.0, 0.0, 0, False
                self.fam_accrued, self.fam_open = {}, self.family_pnl()
                self.slug_accrued, self.buffer_accrued = {}, 0.0
                self.fair_seen, self.fair_samples = {}, 0
                self.trouble.clear()
                self.halted_until = 0.0          # a new day only: a restart comes past here too
            self.day, self.equity_anchor = day, self.day_anchor(day, self.equity)
            self._flows_ts = 0.0
        # deposits/withdrawals since the anchor move equity without being P&L
        # (live 10/4: a deposit read as a gain and blinded the halt)
        if self.live and not self.booked and self.anchor_ts is not None and time.time() - self._flows_ts > 60:
            try:
                self.flows = net_flows(self.client.balance_changes(), self.anchor_ts)
                self._flows_ts = time.time()
            except PolymarketUSError:
                pass

    def pnl_row(self) -> None:
        """The dashboard's row: the day so far, and by market [modelled rewards today, trading
        P&L since the first order], then for what we ever held [.., our mark, its last trade]."""
        self._pnl_ts = time.time()
        rows = {s: [round(v, 4), 0.0] for s, v in self.slug_accrued.items()}
        for s, p in list(self.ledger.items()):
            row = rows.setdefault(s, [0.0, 0.0])
            row[1] = round(p.realized + p.mtm(self.marks.get(s, int(p.avg))), 4)
            row += [None if m is None else m / PIPS for m in (self.marks.get(s), self.lasts.get(s))]
        pnl = self.day_pnl()
        self._sink("pnl", {"day": self.day, "rewards": round(self.accrued_day, 4),
                           "pnl": None if pnl is None else round(pnl, 4), "fills": self.day_fills,
                           "markets": rows})

    def day_row(self) -> dict:
        """The ET day in one line; polymarket_imm_eval.py --fair-test scores these."""
        d0 = datetime.strptime(self.day, "%Y-%m-%d").replace(tzinfo=ET)
        d1 = (d0 + timedelta(days=1, hours=3)).replace(hour=0)
        secs = d1.timestamp() - d0.timestamp()   # 23 or 25 hours twice a year
        pnl = self.day_pnl()
        row = {"day": self.day, "est_rewards": round(self.accrued_day, 4), "equity_close": self.equity,
               "trading_pnl": None if pnl is None else round(pnl, 4), "fills": self.day_fills,
               "up_share": round(self.up_s / secs, 4), "halted": self.day_halted,
               "rewards_by_family": {f: round(v, 4) for f, v in sorted(self.fam_accrued.items())}}
        if self.cfg.buffer:
            row["buffer_rewards"] = round(self.buffer_accrued, 4)
        if self.booked or not self.live:
            row["pnl_by_family"] = {f: round(v - self.fam_open.get(f, 0.0), 4)
                                    for f, v in sorted(self.family_pnl().items())}
        if self.fair_samples:
            row["markets_with_fair"] = {k: round(v / self.fair_samples, 1)
                                        for k, v in sorted(self.fair_seen.items())}
        return row

    def _mark(self, slug: str, bids: List[Level], offers: List[Level]) -> Optional[int]:
        if not self.cfg.fair_gate:
            return real_mark(bids, offers, self.cfg.min_join)
        p = self.ledger.get(slug)
        return steady_mark(bids, offers, self.cfg.min_join, self.marks.get(slug, int(p.avg) if p and p.pos else None))

    def mark_held(self, every: bool = False) -> None:
        """Our own ledger: mark what we hold but no longer quote (`every`: all of it), and book
        it when it resolves. October's paper runs did neither, so old positions kept their last mark."""
        if (self.live and not self.booked) or time.time() - self._held_ts < 300:
            return
        self._held_ts = time.time()
        for slug, p in list(self.ledger.items()):
            if not p.pos or (slug in self.selected and not self.halted_until and not every):
                continue                         # the quote loop marks these
            try:
                md = self.client.book(slug)
                last_px = book_stats(md)[1]
                if last_px is not None:
                    self.lasts[slug] = last_px
                mark = self._mark(slug, *parse_book(md))
                if mark is not None and md.get("state") in (None, "MARKET_STATE_OPEN"):
                    self.marks[slug] = mark
                    continue
                yes = resolved_yes(self.client.market(slug))
            except PolymarketUSError as e:
                if e.status == 503:
                    raise
                continue                         # next pass tries again
            if yes is not None:
                self._settle(slug, yes)

    def _settle(self, slug: str, yes: float) -> None:
        p = self.ledger.get(slug)
        if not p or not p.pos:
            return
        qty = p.pos
        p.settle(yes)
        self._state_ts = 0.0
        self._sink("settled", {"slug": slug, "pos": qty, "yes": yes, "realized": round(p.realized, 4)})
        log(f"SETTLED {slug}: YES paid {yes:.2f} on {qty:+g}")

    def day_pnl(self) -> Optional[float]:
        if self.equity is None or self.equity_anchor is None:
            return None
        return self.equity - self.equity_anchor - self.flows

    def day_anchor(self, day: str, equity: Optional[float]) -> Optional[float]:
        """The ET day's opening equity and when it was taken, kept on disk: a
        restart used to re-anchor the daily-loss halt at whatever equity it
        found (live 10/4: four restarts in an hour would each have forgiven the
        losses before them)."""
        path = os.path.join(self.dir, "day_anchor.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("day") == day:
                self.anchor_ts = parse_ts(saved.get("ts"))
                return float(saved["anchor"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        self.anchor_ts = datetime.now(timezone.utc)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"day": day, "anchor": equity, "ts": self.anchor_ts.isoformat()}, f)
        except OSError:
            pass
        return equity

    # -------------------------------------------------------------- orders

    def order_body(self, slug: str, q: Quote) -> dict:
        pos = self.positions.get(slug, Position()).pos
        qty = int(q.size) if float(q.size).is_integer() else q.size
        body = {"marketSlug": slug, "type": "ORDER_TYPE_LIMIT",
                "intent": order_intent(q.side, pos, q.size),
                "price": {"value": price_str(q.price), "currency": "USD"}, "quantity": qty,
                "participateDontInitiate": True,
                "manualOrderIndicator": "MANUAL_ORDER_INDICATOR_AUTOMATIC"}
        if self.tif == "gtd":
            expiry = datetime.now(timezone.utc) + timedelta(seconds=self.cfg.order_ttl_s)
            body["tif"] = "TIME_IN_FORCE_GOOD_TILL_DATE"
            body["goodTillTime"] = expiry.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            body["tif"] = "TIME_IN_FORCE_GOOD_TILL_CANCEL"
        return body

    def place(self, slug: str, q: Quote, ahead: float = 0.0) -> None:
        now = time.time()
        if not self.live:
            self._paper_n += 1
            oid = f"paper-{int(now * 1000)}-{self._paper_n}"
            self.orders[oid] = LiveOrder(oid, slug, q.side, q.price, q.size, now, ahead)
            self._sink("orders", {"op": "place", "id": oid, "slug": slug, "side": q.side,
                                  "price": q.price / PIPS, "qty": q.size})
            return
        if now < self._place_off:
            return
        body = self.order_body(slug, q)
        try:
            resp = self.client.create_order(body)
        except PolymarketUSError as e:
            low = e.body.lower()
            # the live fair test never falls back: the expiry is what clears a dead bot's orders
            if not self.booked and self.tif == "gtd" and e.status == 400 and ("goodtill" in low or "tif" in low
                                                         or "time_in_force" in low):
                log(f"GTD refused ({e.body[:160]}); falling back to good-till-cancel")
                self.tif = "gtc"
                return self.place(slug, q)
            self._sink("orders", {"op": "reject", "slug": slug, "side": q.side,
                                  "price": q.price / PIPS, "qty": q.size, "status": e.status,
                                  "body": e.body[:300]})
            log(f"reject {slug} {q.side} {q.size:g}@{q.price / PIPS:.4f}: {e.status} {e.body[:160]}")
            if self.booked:
                self._refuse(slug, q.side, f"{e.status} {e.body}")
                if e.status == 0 or e.status >= 500:       # it may have been placed all the same
                    self.lost.append((slug, q.side, q.price, float(q.size), now))
            return
        oid = resp.get("id")
        if not oid:
            if self.booked:
                self.lost.append((slug, q.side, q.price, float(q.size), now))
            return
        self._refused = 0
        self.orders[oid] = LiveOrder(oid, slug, q.side, q.price, q.size, now,
                                     life=random.uniform(RENEW_FROM, 1.0) if self.booked else 1.0)
        self.changed[slug] = now
        self._keep_id(oid, slug)
        self._sink("orders", {"op": "place", "id": oid, "slug": slug, "side": q.side,
                              "price": q.price / PIPS, "qty": q.size, "tif": body["tif"],
                              "intent": body["intent"], "executions": resp.get("executions")})

    def cancel_many(self) -> set:
        """Sends the cancels a pass has queued, up to the exchange's number in one request, before
        the orders that replace them (Jack 2027-01-01: "Renewal fix"). At one cancel a request a
        pass renewed 50 orders; with 1,600 resting on a 15-minute life that kept up only while a
        pass took under 22 seconds, and on 2027-01-01 20:10-20:20Z, when two new stream
        connections made passes of 60 to 100 seconds, 336 ran out unrenewed. The exchange's answer
        does not say which orders it cancelled (an id it does not know it passes over), so each
        one sent counts as gone, as a single cancel answered 404 did. A request refused whole
        says nothing about which order was wrong: each goes again on its own, as the orders of
        `place_many` do. One that fails for the exchange's own reasons (no answer, 5xx, 429)
        leaves its orders resting; returns their (slug, side), which get no successor in this pass.

        The number a pass may renew (PLACES_TOGETHER less one place in NEW_KEPT, 334) is sized on
        that day: 1,600 orders, due after 672 seconds on average, are 143 a minute, and passes
        ran up to 100 seconds, so 240 are wanted. Once the exchange asks for fewer requests the
        pass renews nothing more (`_slow`): a cancel that got through has no successor until the
        next one."""
        cancels, self._cancels = self._cancels, []
        stuck = set()
        for i in range(0, len(cancels), polymarket_us_client.CREATE_BATCH):
            rows, at = cancels[i:i + polymarket_us_client.CREATE_BATCH], time.time()
            if self.live:
                try:
                    self.client.cancel_orders([(o.order_id, o.slug) for o in rows])
                except PolymarketUSError as e:
                    if e.status == 503:
                        raise
                    if e.status not in (0, 429) and e.status < 500:      # one of them is wrong: each on its own
                        log(f"{len(rows)} cancels sent together were refused ({e.status} {e.body[:120]}): one by one")
                        for o in rows:
                            try:
                                self.cancel(o, "requote")
                            except PolymarketUSError as e1:
                                if e1.status == 503:
                                    raise
                                stuck.add((o.slug, o.side))
                                self.trouble["cancels refused"] += 1
                                log(f"cancel failed {o.slug} {o.side}: {e1.status} {e1.body[:120]}")
                        continue
                    stuck.update((o.slug, o.side) for o in rows)      # still there: the next pass knows
                    self._slow = self._slow or e.status == 429
                    self.trouble["cancels refused"] += len(rows)
                    log(f"{len(rows)} cancels sent together failed: {e.status} {e.body[:120]}")
                    continue
                self._left(rows, at)
            for o in rows:
                self.orders.pop(o.order_id, None)
                self._sink("orders", {"op": "cancel", "id": o.order_id, "slug": o.slug, "side": o.side,
                                      "price": o.price / PIPS, "reason": "requote", "with": len(rows)})
        return stuck

    def place_many(self) -> None:
        """Sends the orders a pass has queued, up to the exchange's number in one request (Jack
        2027-01-01, of "placing orders in batches of 20": "do it"). Its answer is one id an order,
        in the order sent; what the exchange makes of each comes later, as after a single
        create, and an order it then refuses is found the same way (`_vanished`). A request
        refused whole says nothing about which order was wrong: each goes again on its own. One
        that may have arrived without an answer leaves every order in it to be looked for.
        The cancels queued with them go first (`cancel_many`)."""
        stuck = self.cancel_many()
        queue, self._queue = [(slug, q) for slug, q in self._queue if (slug, q.side) not in stuck], []
        if queue and time.time() < self._place_off:
            return
        for i in range(0, len(queue), polymarket_us_client.CREATE_BATCH):
            rows = queue[i:i + polymarket_us_client.CREATE_BATCH]
            if len(rows) == 1:
                self.place(*rows[0])
                continue
            bodies, now = [self.order_body(slug, q) for slug, q in rows], time.time()
            try:
                ids = self.client.create_orders(bodies)
            except PolymarketUSError as e:
                if e.status == 429:              # not taken: the next pass places them
                    self._slow = True
                    log(f"{len(rows)} orders not placed: the exchange asks for fewer requests")
                elif e.status == 0 or e.status >= 500:       # they may have been placed all the same
                    log(f"no answer to {len(rows)} orders sent together: {e.status} {e.body[:160]}")
                    self._refuse(rows[0][0], rows[0][1].side, f"{e.status} {e.body}")
                    for slug, q in rows:
                        self.cooldown[(slug, q.side)] = max(self.cooldown.get((slug, q.side), 0.0), now + REJECT_PAUSE_S)
                        self.lost.append((slug, q.side, q.price, float(q.size), now))
                else:
                    log(f"{len(rows)} orders sent together were refused ({e.status} {e.body[:160]}): one by one")
                    for slug, q in rows:
                        self.place(slug, q)
                continue
            ids = list(ids) + [None] * (len(rows) - len(ids))
            for (slug, q), body, oid in zip(rows, bodies, ids):
                if not oid:
                    self.lost.append((slug, q.side, q.price, float(q.size), now))
                    continue
                self._refused = 0
                self.orders[oid] = LiveOrder(oid, slug, q.side, q.price, q.size, now, life=random.uniform(RENEW_FROM, 1.0))
                self.changed[slug] = now
                self._keep_id(oid, slug)
                self._sink("orders", {"op": "place", "id": oid, "slug": slug, "side": q.side, "price": q.price / PIPS,
                                      "qty": q.size, "tif": body["tif"], "intent": body["intent"], "with": len(rows)})

    def cancel(self, o: LiveOrder, reason: str) -> None:
        if self.live:
            at = time.time()
            try:
                self.client.cancel_order(o.order_id, o.slug)
                self._left([o], at)
            except PolymarketUSError as e:
                if e.status not in (404, 409):
                    raise
        self.orders.pop(o.order_id, None)
        self._sink("orders", {"op": "cancel", "id": o.order_id, "slug": o.slug, "side": o.side,
                              "price": o.price / PIPS, "reason": reason})

    def cancel_market(self, slug: str, reason: str, buffers: bool = True) -> None:
        for o in [o for o in self.orders.values() if o.slug == slug
                  and (buffers or not is_buffer(o.side, o.price, o.remaining))]:
            try:
                self.cancel(o, reason)
            except PolymarketUSError as e:
                log(f"cancel failed {o.order_id}: {e}")

    def cancel_everything(self, reason: str) -> None:
        if self.live:
            pairs = [(o.order_id, o.slug) for o in self.orders.values()]
            if pairs:
                try:
                    self.client.cancel_orders(pairs)
                except PolymarketUSError as e:
                    log(f"batch cancel failed ({e.status}); cancelling one by one")
                    for oid, slug in pairs:
                        try:
                            self.client.cancel_order(oid, slug)
                        except PolymarketUSError:
                            pass
        if self.orders:
            self._sink("orders", {"op": "cancel_all", "n": len(self.orders), "reason": reason})
            log(f"cancelled {len(self.orders)} orders ({reason})")
            self._left(list(self.orders.values()), time.time())
        self.orders.clear()
        if self.booked:
            self._verify_cancelled()

    def _verify_cancelled(self) -> None:
        """The batch cancel answers the same for an order it does not know, so look."""
        left: List[tuple] = []
        for attempt in range(3):
            if attempt:
                time.sleep(1.0)
            try:
                left = [(o["id"], o.get("marketSlug")) for o in self.client.open_orders() if self._mine(o)]
                if not left:
                    return
                self.client.cancel_orders(left)
            except PolymarketUSError as e:
                log(f"cancel check failed ({e.status})")
        log(f"{len(left)} orders may still rest; they expire within {self.cfg.order_ttl_s / 60:.0f} min")

    def cancel_stale_from_journal(self) -> int:
        """Startup/--cancel-all: cancel any open order whose id we journaled."""
        mine = self.my_ids if self.booked else self.journal_ids()
        stale = [(o["id"], o.get("marketSlug")) for o in self.client.open_orders()
                 if o.get("id") in mine]
        if stale:
            self.client.cancel_orders(stale)
        return len(stale)

    # --------------------------------------------------------------- cycle

    def read_books(self, slugs: List[str]) -> Iterator[Tuple[str, Optional[dict]]]:
        """(slug, book) in order, None for a failed read. One at a time by default and from the
        stream; with book_threads the next ones are already on their way while a market is quoted."""
        def one(slug: str):
            try:
                return slug, self.read_book(slug)
            except PolymarketUSError as e:
                if e.status == 503 and self.cfg.book_threads > 1:
                    raise                        # maintenance: run() clears the orders once
                log(f"book {slug}: {e.status}")
                return slug, None
        if self.cfg.book_threads <= 1 or (self.feed and self.feed.alive()):
            yield from map(one, slugs)
            return
        ex = ThreadPoolExecutor(max_workers=self.cfg.book_threads)
        try:
            yield from ex.map(one, slugs)
        finally:
            ex.shutdown(wait=True, cancel_futures=True)

    def _cycle_row(self, slug: str, rate: float, dt: float, now: float) -> Optional[float]:
        """The $/s to log for this market now, or None: with row_s, one row per row_s with
        the average since the last one."""
        if not self.cfg.row_s:
            return rate
        row = self._row.setdefault(slug, [now, 0.0, 0.0])
        row[1] += rate * dt
        row[2] += dt
        if now - row[0] < self.cfg.row_s:
            return None
        self._row[slug] = [now, 0.0, 0.0]
        return row[1] / row[2] if row[2] else rate

    def cycle(self) -> None:
        now_dt = datetime.now(timezone.utc)
        now = time.time()
        dt = min(now - self.last_cycle_ts, 3 * self.cfg.poll_s)
        self.last_cycle_ts = now
        if os.path.exists(os.path.join(self.cfg.status_root, "HALT")) or \
                os.path.exists(os.path.join(self.dir, "HALT")):
            if self.orders:
                self.cancel_everything("HALT file")
            if self.booked:                      # still book the last fills and mark what is held
                self.sync_booked()
                self.mark_held(every=True)
                self.update_equity()
                self._keep_state()
            return
        if self.booked:
            self.sync_booked()
            self.read_slow()
        elif self.live:
            self.sync_account()
        if self.fairs:
            self.fairs.tick(self._own_all if self.live else dict, list(self.selected))
        self.maybe_refresh(now_dt)
        if self.feed:
            self.feed.set_markets(self.selected)
        self.mark_held()
        self.update_equity()
        pnl = self.day_pnl()
        if self.cfg.daily_loss > 0 and pnl is not None and pnl <= -self.cfg.daily_loss and not self.halted_until:
            nxt = (datetime.now(ET) + timedelta(days=1)).replace(hour=0, minute=0, second=0)
            self.halted_until = nxt.timestamp()
            self.day_halted = True
            log(f"DAILY LOSS HALT: day P&L {pnl:.2f} (equity {self.equity:.2f}, anchor "
                f"{self.equity_anchor:.2f}, deposits {self.flows:+.2f})")
            self._sink("risk", {"event": "daily_loss_halt", "equity": self.equity,
                                "anchor": self.equity_anchor, "flows": self.flows, "pnl": pnl})
            self._state_ts = 0.0                 # on disk now: a restart must find it
        if self.halted_until and now < self.halted_until:
            if self.orders:
                self.cancel_everything("daily loss halt")
            self._keep_state()
            return
        unwind = os.path.exists(os.path.join(self.dir, "UNWIND_ONLY"))
        self.night = self.cfg.night(now_dt)
        if self.risk:
            self.watch_risk()
            self.cancel_held()
            self.use, self.group_use = self.measure()
        placed, self._queue, self._cancels, self._slow = 0, [], [], False
        together = self.booked and self.tif == "gtd" and not os.path.exists(os.path.join(self.cfg.status_root, self.cfg.name, BATCH_OFF))
        swift = together and not os.path.exists(os.path.join(self.cfg.status_root, self.cfg.name, CANCEL_OFF))
        most = PLACES_TOGETHER if swift else PLACES
        renew = None                             # which old orders this pass may replace: None = all of them
        if self.booked and not os.path.exists(os.path.join(self.cfg.status_root, self.cfg.name, RENEW_OFF)):
            renew = renew_first(self.orders.values(), now, self.cfg.order_ttl_s, self.cfg.poll_s, most - most // NEW_KEPT)
            wait = sum(not stays_up(o, now, self.cfg.order_ttl_s, self.cfg.poll_s) for o in self.orders.values()) - len(renew)
            if wait > 0 and now - self._renew_log_ts >= 60:
                self._renew_log_ts = now
                log(f"{wait} orders due for renewal stay up for a later pass: this one renews {len(renew)}")
        for slug, sel in list(self.selected.items()):
            stop = sel.cand.stop
            if stop is not None and now_dt >= stop:
                self.cancel_market(slug, "period over / standdown")
                del self.selected[slug]
        self.drop_ended(now_dt)
        for slug, md in self.read_books(list(self.selected)):
            if md is None:
                self.unread[slug] = self.unread.get(slug, 0) + 1
                if self.risk and self.unread[slug] > UNREAD_MAX:
                    self.cancel_market(slug, "book unreadable")
                continue
            self.unread.pop(slug, None)
            sel = self.selected[slug]
            if md.get("state") not in (None, "MARKET_STATE_OPEN"):
                self.cancel_market(slug, f"state {md.get('state')}")
                continue
            last_px = book_stats(md)[1]
            if last_px is not None:
                self.lasts[slug] = last_px
            ext_b, ext_o = self.others(slug, md)
            if self.cfg.fair_gate:
                self.fairs.saw(slug, ext_b, ext_o, now)
            # two marks: real (dust ignored) values positions and checks the anchor;
            # raw (plain touch) feeds the swing breaker -- on a hollow book the real
            # mark leaps whenever dust near the touch comes and goes (live 10/4:
            # NATO real bids flipped between 0.30 and 0.01, a fake 14.5c swing)
            mark = self._mark(slug, ext_b, ext_o)
            raw = book_mark(ext_b, ext_o)
            if mark is not None:
                self.marks[slug] = mark
            tape = read_tape(md, ext_b, ext_o, time.time())
            self.seen[slug] = (raw, tape)
            if not self.live:
                for o in [o for o in self.orders.values() if o.slug == slug]:
                    qty = quantize(paper_fill(o, ext_b, ext_o, self.tapes.get(slug), tape), sel.info.min_qty)
                    if qty > 0:
                        o.remaining = round(o.remaining - qty, 6)
                        swept = o.remaining < max(sel.info.min_qty, 1e-9)
                        if swept:
                            self.orders.pop(o.order_id, None)
                        self.on_fill(slug, o.side, qty, o.price, "paper", swept)
            if self.risk:
                self.watch_tape(slug, tape, ext_b, ext_o)
            self.tapes[slug] = tape
            if slug in self.marks:
                self.check_toxic(slug, self.marks[slug])
            if raw is not None and self.market_halt.get(slug, 0) <= now:
                hist = self.mid_hist.setdefault(slug, [])
                hist.append((now, raw))
                swing = mid_range(hist, now, self.cfg.breaker_window_s)
                if swing >= self.cfg.breaker_move * PIPS:
                    hist.clear()
                    self.halt_market(slug, self.cfg.breaker_halt_s, "breaker")
                    self._sink("toxic_halts", {"slug": slug, "kind": "breaker",
                                               "swing": swing / PIPS, "mark": raw / PIPS})
                    log(f"BREAKER {slug}: mid swung {swing / PIPS:.3f} in "
                        f"{self.cfg.breaker_window_s / 60:.0f} min -> halted "
                        f"{self.cfg.breaker_halt_s / 60:.0f} min")
            if self._off_anchor(mark, raw, last_px):
                if slug not in self.off_anchor:
                    self.off_anchor.add(slug)
                    self._sink("guards", {"slug": slug, "guard": "off_anchor", "mark": mark / PIPS,
                                          "raw": raw / PIPS, "last_trade": last_px / PIPS})
                    log(f"stand down {slug}: mid {mark / PIPS:.3f} (raw {raw / PIPS:.3f}) vs "
                        f"last trade {last_px / PIPS:.3f}")
                self.cancel_market(slug, "off anchor")
                continue
            self.off_anchor.discard(slug)
            if self.risk:
                self.half[slug] = self.risk.halved(slug, self.mid_hist.get(slug, []), now)
                self.cancel_held()
            times = max(sel.up, min(sel.times, self.night))
            buffer, rests = self._buffer_room(slug), self._buffers_there(slug, now)
            quotes, rate, est = self.evaluate(sel.cand, sel.info, md, times=times, buffer=buffer, rests=rests)
            if times > 1 and not self._fits(slug, quotes, whole=True):       # the day's size may still fit
                quotes, rate, est = self.evaluate(sel.cand, sel.info, md, buffer=buffer, rests=rests)
            if buffer_dollars(quotes) and not self._fits(slug, quotes):       # or what needs no buffer
                quotes, rate, est = self.evaluate(sel.cand, sel.info, md, times=times)
            if self.risk:
                quotes = self.trim(slug, sel, quotes, unwind)
            live = [o for o in self.orders.values() if o.slug == slug]
            walls = [o for o in live if is_buffer(o.side, o.price, o.remaining)]
            wanted = [q for q in quotes if is_buffer(q.side, q.price, q.size)]

            def diff(renew):
                cancel, place = diff_orders([q for q in quotes if q not in wanted], [o for o in live if o not in walls],
                                            now, self.cfg.order_ttl_s, self.cfg.poll_s, renew)
                if not self.buffers_on:
                    cancel += walls
                elif wanted:                     # first: an order on a side that is short earns nothing
                    old, new = diff_buffers(wanted, walls, now, self.cfg.order_ttl_s, self.cfg.poll_s, renew)
                    cancel, place = cancel + old, new + place
                return cancel, place
            cancel, place = diff(renew)
            if self._slow:
                placed = max(placed, most)
            if renew and placed + len(place) > most:         # no room to place them all: what is only old stays up
                cancel, place = diff(set())
            stuck = set()
            for o in cancel:
                if swift:                        # with the others of this pass, before what replaces them
                    self._cancels.append(o)
                    continue
                try:
                    self.cancel(o, "requote")
                except PolymarketUSError as e:
                    if not self.booked or e.status == 503:
                        raise
                    stuck.add(o.side)            # still there, or just filled: the next pass knows
                    self.trouble["cancels refused"] += 1
                    log(f"cancel failed {slug} {o.side}: {e.status} {e.body[:120]}")
            for q in place:
                if q.side not in stuck and (placed < most or not self.booked):      # the rest at the next pass
                    placed += 1
                    if together:
                        self._queue.append((slug, q))
                    else:
                        self.place(slug, q, ahead_of(q.side, q.price, ext_b, ext_o))
            if max(len(self._queue), len(self._cancels)) >= polymarket_us_client.CREATE_BATCH:
                self.place_many()
            # what is still queued goes out within this pass: it counts as resting, as an order just sent did
            leaving = {o.order_id for o in self._cancels}
            resting = [o for o in self.orders.values() if o.slug == slug and o.order_id not in leaving] + [
                LiveOrder("", slug, q.side, q.price, q.size, now) for s, q in self._queue if s == slug]
            if resting:
                # accrue on what's actually resting, re-estimated against this book
                rb = {o.price: o.remaining for o in resting if o.side == "bid"}
                ra = {o.price: o.remaining for o in resting if o.side == "ask"}
                rate = sum(s.rate_s * estimate_share(ext_b, ext_o, rb, ra, s.target, s.df,
                                                     sel.info.tick, s.max_spread).mean
                           for s in sel.cand.slices)
                self.accrued += rate * dt
                self.accrued_day += rate * dt
                fam = pf.family(slug)
                self.fam_accrued[fam] = self.fam_accrued.get(fam, 0.0) + rate * dt
                self.slug_accrued[slug] = self.slug_accrued.get(slug, 0.0) + rate * dt
                with_wall = {o.side for o in resting if is_buffer(o.side, o.price, o.remaining)}
                if with_wall:                    # without it that side would pay nothing
                    self.buffer_accrued += dt * (rate - sum(
                        s.rate_s * estimate_share(ext_b, ext_o, {} if "bid" in with_wall else rb, {} if "ask" in with_wall else ra,
                                                  s.target, s.df, sel.info.tick, s.max_spread).mean for s in sel.cand.slices))
            else:
                rate = 0.0
            self.est_rates[slug] = rate
            rate = self._cycle_row(slug, rate, dt, now)
            if rate is None:
                continue
            self._sink("cycle", {
                "slug": slug, "bb": ext_b[0][0] / PIPS if ext_b else None,
                "ba": ext_o[0][0] / PIPS if ext_o else None,
                "bid_depth": round(est.bid_depth, 2), "ask_depth": round(est.ask_depth, 2),
                "share_bid": round(est.bid, 5), "share_ask": round(est.ask, 5),
                "pays": [est.bid_pays, est.ask_pays], "resting": len(resting),
                "est_day": round(rate * 86400, 3),       # the pace now: polymarket_imm_eval.py adds it up
                "pos": self._pos(slug)})
        self.place_many()
        for slug in {o.slug for o in self.orders.values()} - set(self.selected):
            self.cancel_market(slug, "not selected")
        self.up_s += dt                # a pass cut short (maintenance) never gets here
        self.cycles += 1
        if self.cycles == 1 and self.kept:
            log(f"took over {self.kept} orders of the last run")
        if self.cycles % 6 == 1:
            log(f"cycle {self.cycles}: {len(self.selected)} mkts, {len(self.orders)} orders, "
                f"est ${self._est_day():.2f}/day, accrued ${self.accrued:.4f}, "
                f"equity {self.equity if self.equity is None else round(self.equity, 2)}")
        if self.cfg.keep_state and time.time() - self._state_ts >= 60:
            if self.fairs:
                self.fair_samples += 1
                for k, v in self.fairs.summary()["with_fair"].items():
                    self.fair_seen[k] = self.fair_seen.get(k, 0) + v
            self._keep_state()

    def _own_all(self) -> Dict[str, Dict[str, Dict[int, float]]]:
        """Our resting size by market, side and price, for the ski pass."""
        return {s: {side: self._own(s, side) for side in ("bid", "ask")}
                for s in {o.slug for o in list(self.orders.values())}}

    def _est_day(self) -> float:
        """What a day of the quotes resting now would pay, dollars."""
        return sum(self.est_rates.get(s, 0.0) * sel.cand.pay_s for s, sel in self.selected.items())

    def write_status(self) -> None:
        status = {
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "mode": "live" if self.live else "paper", "started": self.started.isoformat(),
            "cycles": self.cycles, "equity": self.equity, "equity_anchor": self.equity_anchor,
            "flows_since_anchor": self.flows, "day_pnl": self.day_pnl(),
            "halted_until": self.halted_until or None, "tif": self.tif,
            "last_pass": self.pass_ts, "closed": self.closed,       # updated_at moves when a pass fails too
            "est_rewards_total": round(self.accrued, 4), "est_rewards_today": round(self.accrued_day, 4),
            "est_rate_day": round(self._est_day(), 3),
            "markets": [{"slug": s, "programs": [x.program_id for x in sel.cand.slices],
                         "est_day": round(self.est_rates.get(s, 0) * sel.cand.pay_s, 3),
                         "stop": sel.cand.stop.isoformat() if sel.cand.stop else None}
                        for s, sel in self.selected.items()],
            "orders": [{"id": o.order_id, "slug": o.slug, "side": o.side,
                        "price": o.price / PIPS, "qty": o.remaining} for o in self.orders.values()],
            "positions": {s: {"pos": p.pos, "avg": round(p.avg / PIPS, 4),
                              "realized": round(p.realized, 4)}
                          for s, p in self.ledger.items() if p.pos or p.realized},
        }
        if self.fairs:
            status.update(today=self.day_row(), fairs=self.fairs.summary())
        if self.risk:
            now = time.time()
            if self.day and now - self._pnl_ts >= (self.cfg.row_s or 0):
                self.pnl_row()
            status.update(self._risk_status(now))
            for m in status["markets"]:
                m.update(self._market_status(m["slug"], now))
            for s, row in status["positions"].items():
                row["mark"] = self.marks[s] / PIPS if s in self.marks else None
                row["title"] = self._label(s)
        try:
            tmp = os.path.join(self.dir, "status.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(status, f, indent=1, default=str)
            os.replace(tmp, os.path.join(self.dir, "status.json"))
        except OSError:
            pass

    def _label(self, slug: str) -> str:
        info = self.info_cache.get(slug)
        return " | ".join(x for x in (info.question, info.title) if x) if info else ""

    def _risk_status(self, now: float) -> dict:
        """What the controls hold back, for the watch and the dashboard."""
        return {"holds": [h for h in self.risk.holds if h["until"] > now],
                "hold_counts": self.risk.counts, "unwind": self.risk.unwind,
                "market_halts": {s: t for s, t in self.market_halt.items() if t > now},
                "trouble": dict(self.trouble), "account": self.account, "programs_awaited": len(self._awaited),
                "stream": self._stream_status(), "early": dict(self.early), "kept": self.kept,
                "night": self.night, "buffers": self._buffer_status(),
                "limits": {"budget": self.cfg.budget_at(self.night), "daily_loss": self.cfg.daily_loss,
                           "family_loss": self.cfg.family_loss, "group_caps": self.cfg.group_caps,
                           "rest_share": self.cfg.rest_share},
                "use": {g: round(v, 2) for g, v in self.group_use.items() if v > 0.005},
                "unwind_only": os.path.exists(os.path.join(self.dir, "UNWIND_ONLY")),
                "halt_file": any(os.path.exists(os.path.join(d, "HALT")) for d in (self.cfg.status_root, self.dir))}

    def _buffer_status(self) -> Optional[dict]:
        rows = [o for o in self.orders.values() if is_buffer(o.side, o.price, o.remaining)]
        return {"on": self.buffers_on, "usd": round(buffer_dollars([Quote(o.side, o.price, o.remaining) for o in rows]), 2),
                "max_usd": self.cfg.buffer, "sides": len(rows), "markets": sorted({o.slug for o in rows}),
                "picked": sum(sel.buffer for sel in self.selected.values()),
                "est_today": round(self.buffer_accrued, 4)} if self.cfg.buffer else None

    def _stream_status(self) -> Optional[dict]:
        kalshi = self.fairs.stream
        return self.feed and {**self.feed.status(), **({"kalshi": kalshi.status()} if kalshi else {})}

    def _market_status(self, slug: str, now: float) -> dict:
        fair = self.fairs.get(slug)
        bids, offers = self.tops.get(slug) or ([], [])
        return {"family": pf.family(slug), "label": self._label(slug), "pos": self._pos(slug),
                "fair": round(fair.p, 4) if fair else None, "source": fair.source if fair else "",
                "bid": bids[0][0] / PIPS if bids else None, "ask": offers[0][0] / PIPS if offers else None,
                "half": sorted(self.half.get(slug, ())), "reduce_only": self.selected[slug].reduce_only,
                "times": max(self.selected[slug].up, min(self.selected[slug].times, self.night)), "up": self.selected[slug].up,
                "blocked": self.risk.blocked(slug, now), "usd": round(self.use.get(slug, Stake()).usd, 2)}

    def _watchdog(self) -> None:
        """A pass that hangs leaves the quotes unwatched: end the process, the task starts it
        again and the orders expire on their own."""
        while True:
            time.sleep(30)
            if time.time() - self.last_cycle_ts > STUCK_S:
                log(f"no pass for {STUCK_S / 60:.0f} min: ending the process")
                os._exit(3)

    def _wait(self, due: float, start: float) -> None:
        """Until the next pass is due, or the stream shows what should not wait. With nothing
        resting there is nothing to protect."""
        if self.feed and self.orders:
            time.sleep(max(0.0, min(due, start + EARLY_S) - time.time()))
            if self.feed.woke.wait(max(0.0, due - time.time())):
                self.early[self.feed.why] += 1
                return
        time.sleep(max(0.0, due - time.time()))

    def run(self, once: bool = False) -> None:
        log(f"start: {'LIVE' if self.live else 'paper'}, levels {self.cfg.levels}, "
            f"by kind {self.cfg.sizes or 'the same'}, "
            f"{'no market limit' if self.cfg.max_markets >= NO_LIMIT else f'max {self.cfg.max_markets} mkts'}, "
            f"budget ${self.cfg.budget:.0f}, "
            f"periods {','.join(self.cfg.periods)}")
        ask = os.path.join(self.dir, RESTART)
        if self.live and not once and self._may_keep():
            log(f"the last run's orders stay; {len(self.selected)} markets as it quoted them" if self._resume()
                else "the last run's orders stay; ranking first")
        elif self.live:
            n = self.cancel_stale_from_journal()
            if n:
                log(f"cancelled {n} orders left by an earlier run")
        if self.booked and not once:
            remove(ask)                       # it was for the run before
            threading.Thread(target=self._watchdog, name="pmimm-watchdog", daemon=True).start()
            if not os.path.exists(os.path.join(self.dir, "NO_STREAM")):
                self._open_streams()
        try:
            while True:
                t0 = time.time()
                self.closed = False
                if self.feed:
                    self.feed.woke.clear()
                try:
                    self.cycle()
                    self.errors, self.pass_ts = 0, time.time()
                except PolymarketUSError as e:
                    if e.status == 503:
                        self.closed = True
                        # Thursday 6-8am ET maintenance: the exchange cancels every order
                        log("503 (maintenance?) -- clearing local orders, retrying in 60s")
                        self.orders.clear()
                        time.sleep(60)
                    else:
                        self.errors += 1
                        log(f"cycle error {self.errors}: {e}")
                except Exception:
                    self.errors += 1
                    log(f"cycle error {self.errors}: {traceback.format_exc(limit=3)}")
                if self.errors >= self.cfg.max_errors:
                    log("fail-safe: cancelling everything after repeated errors")
                    self.cancel_everything("failsafe")
                    self.errors = 0
                self.write_status()
                if once:
                    break
                if self.booked and not self.errors and os.path.exists(ask):
                    log("asked to restart")
                    self.handed_over = True
                    break
                self._wait(t0 + self.cfg.poll_s, t0)
        except KeyboardInterrupt:
            log("interrupted")
        finally:
            if self.handed_over and self._may_keep():
                log(f"{len(self.orders)} orders stay for the next run")
            else:
                self.cancel_everything("shutdown")
            self.write_status()
            if self.feed:
                self.feed.stop()
            if self.fairs:
                self.fairs.stop()
            if self.cfg.keep_state:
                self._save_state()
            if self.handed_over:                 # last: whoever asked waits for this
                remove(ask)

    def _open_streams(self) -> None:
        self.feed = polymarket_feed.PolymarketFeed(self.client.sign_headers, self.look, log)
        self.feed.set_markets(self.selected)
        self.feed.start()
        try:
            self.fairs.stream = polymarket_feed.KalshiStream(self.feed.nudge, log)
            self.fairs.stream.start()
        except Exception as e:                   # the bot reads Kalshi at every pass all the same
            self.fairs.stream = None
            log(f"no stream from Kalshi: {e!r}")
        end = time.time() + BOOKS_S              # REST's can be from before our last orders
        while self.selected and time.time() < end and len(self.feed.books) < len(self.selected):
            time.sleep(0.1)


# ---------------------------------------------------------------------------
# One-shot commands
# ---------------------------------------------------------------------------

def scan(cfg: Config, top: int = 25) -> None:
    bot = PolymarketIMM(cfg, live=False)
    now = datetime.now(timezone.utc)
    t0 = time.time()
    if cfg.fair_gate:
        return fair_scan(bot, now, top)
    programs = bot.client.incentives()
    universe = build_universe(programs, cfg, now)
    ranked = sorted(universe.values(), key=lambda c: -c.rate_s)[:cfg.candidate_books]
    print(f"{len(programs)} markets with active programs; {len(universe)} in-window for "
          f"periods {','.join(cfg.periods)}; reading {len(ranked)} books "
          f"(levels {cfg.levels})...", flush=True)
    rows = []
    books = bot.fetch_books([c.slug for c in ranked])
    for cand in ranked:
        if cand.slug not in books:
            continue
        info, md = books[cand.slug]
        quotes, rate, est = bot.evaluate(cand, info, md)
        bids, offers = parse_book(md)
        rows.append((rate, cand, quotes, est, reserve_dollars(quotes), bids, offers))
    rows.sort(key=lambda r: -r[0])
    print(f"done in {time.time() - t0:.0f}s\n")
    hdr = (f"{'market':42} {'program':26} {'period':8} {'n':>3} {'mkt$/d':>7} {'bid':>6} "
           f"{'ask':>6} {'shB%':>6} {'shA%':>6} {'est$/d':>7} {'hrs':>5} {'est$':>6} {'resv$':>6}")
    print(hdr)
    print("-" * len(hdr))
    for rate, cand, quotes, est, reserve, bids, offers in rows[:top]:
        main = max(cand.slices, key=lambda s: s.rate_s)
        hrs = 24.0 if cand.stop is None else max(0.0, (cand.stop - now).total_seconds() / 3600)
        print(f"{cand.slug[:42]:42} {main.program_id[:26]:26} {main.period[:8]:8} "
              f"{main.group_n:>3} {cand.rate_s * 86400:>7.1f} "
              f"{(bids[0][0] / PIPS if bids else 0):>6.3f} {(offers[0][0] / PIPS if offers else 0):>6.3f} "
              f"{est.bid * 100:>6.2f} {est.ask * 100:>6.2f} {rate * 86400:>7.2f} {hrs:>5.1f} "
              f"{rate * hrs * 3600:>6.2f} {reserve:>6.0f}")
    viable = [r for r in rows if r[2]]
    print(f"\n{len(viable)} quotable. mkt$/d = the market's slice of its pool at a daily "
          f"rate (all traders); est$/d = our slice at that rate; est$ = ours over the hours "
          f"left in the window (24 for daily pools). Before adverse selection.")
    best = viable[:10]
    print(f"top {len(best)}: est ${sum(r[0] for r in best) * 86400:.2f}/day rate on "
          f"${sum(r[4] for r in best):.0f} reserved")


def fair_scan(bot: PolymarketIMM, now: datetime, top: int) -> None:
    """--fair-test --scan: what the test would quote now, on the newest ski and noaa passes on disk."""
    bot.fairs.load_ski()
    bot.fairs.load_noaa()
    universe, chosen, summary = bot.compute_selection(now)
    print(f"{summary['universe']} markets in the covered families, fairs {bot.fairs.summary()}")
    print(f"{summary['books']} books, {summary['scored']} viable, {len(chosen)} chosen "
          f"in {summary['secs']:.0f}s\n")
    by_fam: Dict[str, List[float]] = {}
    for sel in chosen.values():
        row = by_fam.setdefault(pf.family(sel.cand.slug), [0, 0.0, 0.0])
        row[0] += 1
        row[1] += sel.est_rate_s * sel.cand.pay_s
        row[2] += sel.reserve
    for sel in sorted(chosen.values(), key=lambda x: -x.est_rate_s)[:top]:
        fair = bot.fairs.get(sel.cand.slug)
        print(f"{sel.cand.slug[:52]:52} pool/{sel.cand.slices[0].group_n:<3} fair "
              f"{fair.p if fair else float('nan'):.3f}  est ${sel.est_rate_s * sel.cand.pay_s:6.2f}/day  ${sel.reserve:5.0f}")
    for fam, (n, est, reserve) in sorted(by_fam.items()):
        print(f"{fam:10} {n:3} markets  est ${est:7.2f}/day  ${reserve:6.0f} reserved")
    print("Modelled, before trading losses, at today's books.")


def preflight(cfg: Config) -> int:
    """Everything --live does up to the order POST, then /v1/order/preview
    instead: proves the bodies (intents, GTD format, post-only, sizes) validate
    against the real exchange without inserting anything."""
    if cfg.fair_gate:                    # same folder and same orders as the bot itself
        root = os.path.join(cfg.status_root, cfg.name, "live")
        os.makedirs(root, exist_ok=True)
        lock, holder = imm_single_instance.acquire(root, "pmfair", str(os.getpid()), wait=0.0)
        if lock is None:
            print(f"the live bot is running ({holder}): stop it first")
            return 2
        try:
            return _preflight(cfg)
        finally:
            lock.release()
    return _preflight(cfg)


def _preflight(cfg: Config) -> int:
    bot = PolymarketIMM(cfg, live=True)
    if cfg.fair_gate:
        bot.fairs.load_ski()
        bot.fairs.load_noaa()
    bals = bot.client.balances()
    bp = sum(float(b.get("buyingPower") or 0) for b in bals)
    print(f"buying power ${bp:.2f}; budget ${min(cfg.budget, bp):.2f} "
          f"(PMIMM_BUDGET {cfg.budget:.0f}); periods {','.join(cfg.periods)}")
    bot.sync_booked() if bot.booked else bot.sync_account()
    stale = [o for o in bot.client.open_orders() if o.get("id") in bot.journal_ids()]
    print(f"positions {len(bot.positions)}; open orders from earlier runs {len(stale)}")
    universe, chosen, summary = bot.compute_selection(datetime.now(timezone.utc))
    print(f"universe {summary['universe']}, {summary['books']} books, {summary['scored']} viable, "
          f"{len(chosen)} chosen (est ${sum(s.est_rate_s * s.cand.pay_s for s in chosen.values()):.2f}/day "
          f"before adverse selection)\n")
    ok = bad = 0
    reserve = 0.0
    for slug, sel in chosen.items():
        md = bot.client.book(slug)
        quotes, rate, est = bot.evaluate(sel.cand, sel.info, md)
        reserve += reserve_dollars(quotes)
        for q in quotes:
            body = bot.order_body(slug, q)
            try:
                o = bot.client.preview_order(body).get("order") or {}
                ok += 1
                print(f"  OK   {slug[:40]:40} {q.side} {q.size:g} @ {q.price / PIPS:.4f}  "
                      f"{body['intent'].replace('ORDER_INTENT_', '')}  -> side={o.get('side')} "
                      f"px={(o.get('price') or {}).get('value')} tif={o.get('tif')} "
                      f"gtt={o.get('goodTillTime')} state={o.get('state')}")
            except PolymarketUSError as e:
                bad += 1
                print(f"  FAIL {slug[:40]:40} {q.side} {q.size:g} @ {q.price / PIPS:.4f}  "
                      f"{e.status}: {e.body[:200]}")
    print(f"\n{ok} orders validate, {bad} fail; ${reserve:.2f} would be reserved. Nothing was placed.")
    return 0 if bad == 0 else 1


def earnings(days: int) -> None:
    c = PolymarketUSClient()
    end = datetime.now(ET).date()
    start = end - timedelta(days=days)
    rows = c.incentive_earnings(start.isoformat(), end.isoformat())
    total = 0.0
    for r in sorted(rows, key=lambda r: (r.get("date", ""), r.get("marketSlug", ""))):
        amt = float(r.get("reward") or 0)
        total += amt
        print(f"{r.get('date')}  {r.get('status', ''):8} {amt:>9.2f}  {r.get('programType', '')}  "
              f"{r.get('marketSlug', '')}")
    print(f"total {total:.2f} over {len(rows)} rows ({start} .. {end})")


# with the ski pass's 4, under the exchange's limit per address (25/s); a pass over
# poll_s times this many books come from REST while the stream is down (300; more make that pass longer).
# 20 was live for three minutes on 2027-01-01 (Jack, of "raising its pace from 15 to 20 requests a
# second": "do it"): the first ranking's book reads drew a 429 on three passes in a row, 18:08:09 to
# 18:08:49Z, one short of max_errors, which cancels every order. 15 had drawn none all that day
FAIR_TEST_RPS = 15


def normal_priority() -> str:
    """Raises this process to normal where its task started it below: CPU class, memory and
    I/O priority (Task Scheduler gives below normal, 2 of 5, and low). Never lowers one, never
    raises an error. Says what it changed, '' for nothing. The Kalshi bot does the same
    (incentive_mm._normal_priority). Live 2027-01-01: with tests and restarts running on the box a
    pass took 29 to 137 seconds against 12 to 16, and orders ran out before they were renewed."""
    if sys.platform != "win32":
        return ""
    did = []
    try:
        import ctypes
        from ctypes import wintypes
        H = wintypes.HANDLE
        k32, nt = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
        k32.GetCurrentProcess.restype = H
        k32.GetPriorityClass.argtypes = [H]
        k32.GetPriorityClass.restype = wintypes.DWORD
        k32.SetPriorityClass.argtypes = [H, wintypes.DWORD]
        k32.SetPriorityClass.restype = wintypes.BOOL
        for f in (k32.GetProcessInformation, k32.SetProcessInformation):
            f.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
            f.restype = wintypes.BOOL
        nt.NtQueryInformationProcess.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p]
        nt.NtQueryInformationProcess.restype = ctypes.c_long
        nt.NtSetInformationProcess.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG]
        nt.NtSetInformationProcess.restype = ctypes.c_long
        me = k32.GetCurrentProcess()
        pc = int(k32.GetPriorityClass(me))
        if pc in (0x40, 0x4000) and k32.SetPriorityClass(me, 0x20):      # idle, below normal -> normal
            did.append(f"CPU {'idle' if pc == 0x40 else 'below normal'} -> normal")
        v = wintypes.ULONG(0)
        if k32.GetProcessInformation(me, 0, ctypes.byref(v), 4) and v.value < 5:      # ProcessMemoryPriority, 5 = normal
            was, v = int(v.value), wintypes.ULONG(5)
            if k32.SetProcessInformation(me, 0, ctypes.byref(v), 4):
                did.append(f"memory {was} -> 5")
        v = wintypes.ULONG(9)
        if nt.NtQueryInformationProcess(me, 33, ctypes.byref(v), 4, None) == 0 and v.value < 2:   # ProcessIoPriority, 2 = normal
            was, v = int(v.value), wintypes.ULONG(2)
            if nt.NtSetInformationProcess(me, 33, ctypes.byref(v), 4) == 0:
                did.append(f"I/O {was} -> 2")
    except Exception:
        pass
    return ", ".join(did)


def run_fair_test(cfg: Config, live: bool, once: bool) -> int:
    """The long run behind --fair-test: one process at a time, its log in its own folder."""
    global LOG_DIR
    if live and test_json(cfg).get("live") is not True:
        print("Paper only: real orders need Jack's go and \"live\": true in fair-test/test.json.")
        return 2
    root = os.path.join(cfg.status_root, cfg.name, "live" if live else "paper")
    os.makedirs(root, exist_ok=True)
    lock, holder = imm_single_instance.acquire(root, "pmfair", str(os.getpid()), wait=0.0)
    if lock is None:
        print(f"already running: {holder}")
        return 0
    LOG_DIR = root
    if live and not once and not os.path.exists(os.path.join(cfg.status_root, cfg.name, PRIORITY_OFF)):
        raised = normal_priority()
        if raised:
            log(f"priority raised to normal: {raised}")
    bot = None
    try:
        bot = PolymarketIMM(cfg, live=live)
        bot.run(once=once)
        return 0
    except Exception:
        log(f"stopped: {traceback.format_exc()}")   # the task starts it again
        return 1
    finally:
        lock.release()
        if bot and bot.handed_over:
            os._exit(0)                          # a ranking still out would hold the process a minute


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--live", action="store_true", help="place REAL orders")
    ap.add_argument("--once", action="store_true", help="run one cycle and exit")
    ap.add_argument("--scan", action="store_true", help="rank reward markets once and exit")
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--cancel-all", action="store_true",
                    help="cancel every open order this bot journaled (live)")
    ap.add_argument("--earnings", type=int, metavar="DAYS", help="credited rewards, last N days")
    ap.add_argument("--preflight", action="store_true",
                    help="validate the orders --live would place (/v1/order/preview), place nothing")
    ap.add_argument("--budget", type=float, help="$ to reserve (overrides PMIMM_BUDGET)")
    ap.add_argument("--max-markets", type=int, help="overrides PMIMM_MAX_MARKETS")
    ap.add_argument("--periods", help="e.g. daily_event,daily,day_of (overrides PMIMM_PERIODS)")
    ap.add_argument("--fair-test", action="store_true",
                    help="quote only markets with a fair value (POLYMARKET_IMM.md)")
    args = ap.parse_args(argv)
    cfg = Config.fair_test() if args.fair_test else Config.from_env()
    if args.budget is not None:
        cfg.budget = args.budget
    if args.max_markets is not None:
        cfg.max_markets = args.max_markets
    if args.periods:
        cfg.periods = tuple(p.strip() for p in args.periods.split(",") if p.strip())
    if args.fair_test:
        polymarket_us_client.MIN_REQUEST_GAP_S = 1.0 / FAIR_TEST_RPS
    if args.preflight:
        return preflight(cfg)
    if args.scan:
        scan(cfg, args.top)
        return 0
    if args.earnings is not None:
        earnings(args.earnings)
        return 0
    if args.cancel_all:
        bot = PolymarketIMM(cfg, live=True)
        print(f"cancelled {bot.cancel_stale_from_journal()} journaled open orders")
        return 0
    if args.fair_test:
        return run_fair_test(cfg, args.live, args.once)
    PolymarketIMM(cfg, live=args.live).run(once=args.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
