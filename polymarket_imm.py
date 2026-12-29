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
file in that directory cancels everything and idles the bot until it's removed.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Iterator, List, Optional, Tuple
from zoneinfo import ZoneInfo

import imm_single_instance
import polymarket_fair as pf
import polymarket_us_client
from polymarket_us_client import PolymarketUSClient, PolymarketUSError

PIPS = 10000             # prices are ints in 1/10,000 of a dollar (tick 0.01 = 100)
ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
MAKER_REBATE_THETA = 0.0125   # fees.md: maker rebate = 0.0125 * C * p * (1-p), paid per fill
PENDING_GRACE_S = 5.0         # a fresh order may not show in /orders/open yet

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
    min_join: float = 10.0         # contracts an external level needs before we join it
    max_join_ticks: int = 3        # skip a side whose first real level is further behind the touch
    standdown_min: float = 15.0    # stop quoting a game this long before it starts
    poll_s: float = 10.0
    universe_s: float = 900.0
    candidate_books: int = 300     # books read per universe refresh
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
    daily_loss: float = 50.0       # equity drop from the ET-day anchor that halts the day
    max_errors: int = 4            # consecutive failed cycles before cancel-all
    paper_cash: float = 1000.0
    include_programs: str = ""     # regex on programId; empty = all
    exclude_programs: str = ""
    categories: Tuple[str, ...] = ()   # e.g. ("POL",); empty = all
    # Sports futures in daily pools reprice with every game, and the bot can't
    # see the schedule: live 10/4 it got picked off on an MLB series market
    # (bid 0.38, mark 0.315 21s later) while that series' game was in play.
    daily_exclude_categories: Tuple[str, ...] = ("SPR",)
    status_root: str = os.path.join(HERE, "run-logs", "polymarket-imm")
    # The fair test (2026-12-28). The defaults are the October bot's behavior.
    name: str = ""                 # a run of its own: status_root/<name>/{paper,live}
    fair_gate: bool = False        # quote only what polymarket_fair.py can price
    fair_max_back: int = 1         # ticks behind the touch a side may go to stay on its side of the fair
    group_caps: Dict[str, float] = field(default_factory=dict)   # $ per shared bet, by kind (pf.groups)
    book_threads: int = 1          # book reads in flight while quoting
    row_s: float = 0.0             # one cycle row per market at most this often (0 = every cycle)
    keep_state: bool = False       # positions, accruals and the day's totals survive a restart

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
        (budget, paper_cash, daily_loss, group_caps) and its pass bar are in test.json, next
        to its logs: this repo is public. Without the file, October's budget applies."""
        c = cls.from_env()
        c.name, c.fair_gate, c.keep_state = "fair-test", True, True
        c.levels, c.pos_cap = ((0, 50.0),), 100.0
        c.max_markets, c.max_per_event = 200, 12     # group_caps do the per-bet limiting
        c.candidate_books, c.min_period_income = 600, 0.10    # the $1 floor is on a day's TOTAL
        c.poll_s, c.universe_s, c.row_s, c.book_threads = 20.0, 1800.0, 300.0, 8
        for k, v in test_json(c).items():
            if k in ("budget", "paper_cash", "daily_loss"):
                setattr(c, k, float(v))
            elif k == "group_caps":
                c.group_caps = {str(g): float(x) for g, x in v.items()}
        return c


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


def read_tape(md: dict, bids: List[Level], offers: List[Level], ts: float) -> Tape:
    shares, last_px = book_stats(md)
    try:
        notional = float(((md.get("stats") or {}).get("notionalTraded") or {}).get("value"))
    except (TypeError, ValueError):
        notional = None
    return Tape(ts, shares, notional, last_px, bids[0][0] if bids else None, offers[0][0] if offers else None)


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
    def stop(self) -> Optional[datetime]:
        stops = [s.stop for s in self.slices if s.stop]
        return min(stops) if stops else None


def build_universe(programs: List[dict], cfg: Config, now: datetime,
                   group: Callable[[str], str] = event_key) -> Dict[str, Candidate]:
    inc = re.compile(cfg.include_programs) if cfg.include_programs else None
    exc = re.compile(cfg.exclude_programs) if cfg.exclude_programs else None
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
                    or period not in cfg.periods
                    or (period in ("daily_event", "daily") and cat in cfg.daily_exclude_categories)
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
        stop = None if period in ("daily_event", "daily") else w_end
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
                              to_pips(ms) if ms is not None else None, stop))
    return cands


# ---------------------------------------------------------------------------
# Quotes, orders, fills (pure)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Quote:
    side: str      # "bid" (buy YES) | "ask" (sell YES / buy NO)
    price: int     # YES price, pips
    size: float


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
                 fair: Optional[pf.Fair] = None) -> List[Quote]:
    """Join the external touch (never improve it, never cross), only on rungs
    inside the qualification walk, only on sides that can reach target. With
    cfg.fair_gate, only around a fair the book agrees with, each side on its
    own side of it or at most fair.slack past it."""
    if not ext_bids or not ext_offers:
        return []                      # one-sided book: quoting it would be leading
    bb, ba = ext_bids[0][0], ext_offers[0][0]
    if bb >= ba:
        return []
    mid = (bb + ba) / 2 / PIPS
    if not (cfg.mid_band[0] <= mid <= cfg.mid_band[1]):
        return []
    if cfg.fair_gate and (fair is None or abs(mid - fair.p) > fair.band + 1e-9):
        return []
    out: List[Quote] = []
    for side, ext, opp in (("bid", ext_bids, ba), ("ask", ext_offers, bb)):
        if side in halted_sides:
            continue
        room, mult = side_room(side, pos, cfg.pos_cap)
        # the long-shot side's worst case is the far boundary: half size (STRATEGY.md 4.4)
        if (side == "ask" and mid <= 0.20) or (side == "bid" and mid >= 0.80):
            mult *= 0.5
        end = walk_end(ext, target)
        best = join_price(ext, cfg.min_join)
        # live 10/4: only dust above 0.01 put a NATO bid at 0.01, 30 ticks under
        # the touch -- scores ~0 and only ties up budget
        if best is None or abs(ext[0][0] - best) > cfg.max_join_ticks * tick:
            continue
        if cfg.fair_gate:
            edge = fair.p + (fair.slack if side == "bid" else -fair.slack)
            best = fair_side(side, best, tick, edge, cfg.fair_max_back)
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
        if sum(q for _, q in ext) + sum(q.size for q in side_q) >= target:
            out.extend(side_q)
    return out


def reserve_dollars(quotes: List[Quote]) -> float:
    """Collateral the exchange reserves per instrument: only the riskier side of
    a two-sided quote. Also the worst case of one side swept to its boundary."""
    bid = sum(q.price * q.size for q in quotes if q.side == "bid") / PIPS
    ask = sum((PIPS - q.price) * q.size for q in quotes if q.side == "ask") / PIPS
    return max(bid, ask)


@dataclass
class LiveOrder:
    order_id: str
    slug: str
    side: str
    price: int
    remaining: float
    placed_ts: float
    ahead: float = 0.0     # paper: contracts that trade before ours does


def diff_orders(desired: List[Quote], live: List[LiveOrder], now_ts: float,
                ttl_s: float, poll_s: float) -> Tuple[List[LiveOrder], List[Quote]]:
    """(cancel, place). Keep a resting order at a wanted price unless it's
    larger than wanted (inventory skew shrank it) or about to expire."""
    want = {(q.side, q.price): q for q in desired}
    kept = set()
    cancel = []
    for o in live:
        k = (o.side, o.price)
        q = want.get(k)
        if (q is not None and k not in kept and o.remaining > 0
                and o.remaining <= q.size * 1.05
                and now_ts - o.placed_ts < ttl_s - 3 * poll_s):
            kept.add(k)
        else:
            cancel.append(o)
    return cancel, [q for k, q in want.items() if k not in kept]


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
    flow = 0.0
    if prev is not None and cur.ts - prev.ts <= TAPE_GAP_S and None not in (prev.shares, cur.shares) \
            and cur.shares > prev.shares:
        traded = cur.shares - prev.shares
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

    def apply_fill(self, side: str, qty: float, px: int) -> None:
        signed = qty if side == "bid" else -qty
        p = px / PIPS
        self.realized += MAKER_REBATE_THETA * qty * p * (1 - p)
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


class PolymarketIMM:
    def __init__(self, cfg: Config, live: bool, client: Optional[PolymarketUSClient] = None,
                 fairs: Optional[pf.FairBook] = None):
        self.cfg = cfg
        self.live = live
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
        self.cycles = 0
        self.last_cycle_ts = time.time()
        self.started = datetime.now(timezone.utc)
        self.fairs = fairs or (pf.FairBook(os.path.join(self.dir, "fair"), log) if cfg.fair_gate else None)
        self._ranked_ski = 0           # the ski pass the current picks were ranked on
        self._programs: List[dict] = []
        self._programs_ts = 0.0
        self._row: Dict[str, List[float]] = {}     # market -> [row start, $ accrued, seconds]
        self._held_ts = 0.0
        self._state_ts = 0.0
        # the ET day so far, for the daily row
        self.up_s = 0.0                # seconds the loop ran and was allowed to quote
        self.day_fills = 0
        self.day_halted = False        # the daily loss stop fired
        self.fam_accrued: Dict[str, float] = {}
        self.fam_open: Dict[str, float] = {}       # paper: each family's P&L at the day's start
        self.fair_seen: Dict[str, float] = {}      # source -> sum of markets with a fair, per sample
        self.fair_samples = 0
        if cfg.keep_state:
            self._load_state()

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
        self.cancel_market(slug, reason)
        try:
            tmp = self.halts_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({s: t for s, t in self.market_halt.items() if t > now}, f, indent=1)
            os.replace(tmp, self.halts_path)
        except OSError:
            pass

    def journal_ids(self) -> set:
        ids = set()
        try:
            with open(self.journal_path, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        ids.add(json.loads(line)["order_id"])
                    except (ValueError, KeyError):
                        pass
        except FileNotFoundError:
            pass
        return ids

    # ------------------------------------------------- state across restarts

    DAY_FIELDS = ("day", "accrued", "accrued_day", "up_s", "day_fills", "day_halted", "fam_accrued",
                  "fam_open", "fair_seen", "fair_samples")

    def _save_state(self) -> None:
        held = {s: p for s, p in list(self.positions.items()) if p.pos or p.realized}
        state = {k: getattr(self, k) for k in self.DAY_FIELDS}
        state.update(equity=self.equity, equity_anchor=self.equity_anchor)
        if not self.live:                        # live inventory comes from the exchange
            state["positions"] = {s: [p.pos, p.avg, p.realized] for s, p in held.items()}
            state["marks"] = {s: self.marks[s] for s in held if s in self.marks}
        try:
            pf.write_json(os.path.join(self.dir, "state.json"), state)
            self._state_ts = time.time()
        except OSError as e:
            log(f"state not saved: {e!r}")

    def _load_state(self) -> None:
        state = pf.read_json(os.path.join(self.dir, "state.json"))
        for k in self.DAY_FIELDS:
            if k in state:
                setattr(self, k, state[k])
        if self.day != self._et_day():           # midnight passed while down: that day still gets its row
            self.equity_anchor = state.get("equity_anchor")
        if not self.live:
            self.positions = {s: Position(*v) for s, v in (state.get("positions") or {}).items()}
            self.marks = {s: int(m) for s, m in (state.get("marks") or {}).items()}
        for slug, row in pf.read_json(os.path.join(self.dir, "markets.json")).items():
            self.info_cache[slug] = MarketInfo(*row)

    def family_pnl(self) -> Dict[str, float]:
        out: Dict[str, float] = {}
        for slug, p in list(self.positions.items()):
            fam = pf.family(slug)
            out[fam] = out.get(fam, 0.0) + p.realized + p.mtm(self.marks.get(slug, int(p.avg)))
        return out

    # ------------------------------------------------------------ universe

    def read_programs(self) -> List[dict]:
        """The reward programs. The fair test keeps only the markets it could price: the
        full list is 50,000 rows (100+ MB), so it is filtered page by page and re-read
        every universe_s, not at every ranking."""
        if not self.cfg.fair_gate:
            return self.client.incentives()
        if not self._programs or time.time() - self._programs_ts >= self.cfg.universe_s:
            self._programs = self.client.incentives(keep=lambda p: pf.covers(p.get("marketSlug") or ""))
            self._programs_ts = time.time()
        return self._programs

    def learn_markets(self, slugs: List[str]) -> None:
        """Read the question and title of every market not seen before, before any pool is
        split: a question known for half its markets would split its pool wrongly."""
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
        self.fairs.set_markets({s: self.info_cache[s].title for s in slugs if s in self.info_cache})

    def pool_key(self, slug: str) -> str:
        info = self.info_cache.get(slug)
        return (info.question if info else "") or event_key(slug)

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

    def fetch_books(self, slugs: List[str]) -> Dict[str, Tuple[MarketInfo, dict]]:
        """slug -> (info, book) for many markets at once; the client's pacer
        keeps the total under the rate limit, threads just hide the latency."""
        def one(slug: str):
            try:
                info = self.market_info(slug)
                if info is None:
                    return slug, None
                return slug, (info, self.client.book(slug))
            except PolymarketUSError as e:
                log(f"skip {slug}: {e.status}")
                return slug, None
        with ThreadPoolExecutor(max_workers=8) as ex:
            return {slug: r for slug, r in ex.map(one, slugs) if r is not None}

    def evaluate(self, cand: Candidate, info: MarketInfo, md: dict) -> Tuple[List[Quote], float, ShareEst]:
        """Quotes we'd rest, our expected $/s, and the share estimate."""
        bids, offers = parse_book(md)
        own_b = self._own(cand.slug, "bid")
        own_a = self._own(cand.slug, "ask")
        if self.live:
            bids, offers = subtract_own(bids, own_b), subtract_own(offers, own_a)
        main = max(cand.slices, key=lambda s: s.rate_s)
        pos = self.positions.get(cand.slug, Position()).pos
        quotes = build_quotes(bids, offers, info.tick, info.min_qty, self.cfg.levels,
                              main.target, pos, self.cfg, self._halted_sides(cand.slug),
                              self.fairs.get(cand.slug) if self.cfg.fair_gate else None)
        qb = {q.price: q.size for q in quotes if q.side == "bid"}
        qa = {q.price: q.size for q in quotes if q.side == "ask"}
        rate = 0.0
        est = estimate_share(bids, offers, qb, qa, main.target, main.df, info.tick, main.max_spread)
        for s in cand.slices:
            e = est if s is main else estimate_share(bids, offers, qb, qa, s.target, s.df,
                                                     info.tick, s.max_spread)
            rate += s.rate_s * e.mean
        return quotes, rate, est

    def compute_selection(self, now: datetime) -> Tuple[Dict[str, Candidate], Dict[str, Selected], dict]:
        """Programs -> books -> ranked picks. Reads the bot's state but writes
        none of it, so it can run on the refresh thread while the loop quotes."""
        t0 = time.time()
        programs = self.read_programs()
        if self.cfg.fair_gate:
            self.learn_markets(sorted({p["marketSlug"] for p in programs}))
            if not self.universe:
                self.fairs.refresh_twins()       # the first ranking needs them now
            universe = build_universe(programs, self.cfg, now, self.pool_key)
            ranked = [c for c in universe.values() if self.fairs.get(c.slug)]
        else:
            universe = build_universe(programs, self.cfg, now)
            ranked = list(universe.values())
        ranked.sort(key=lambda c: -c.rate_s)
        keep = set(self.selected)
        held = {s for s, p in list(self.positions.items()) if abs(p.pos) > 1e-9}
        pool = {c.slug: c for c in ranked[:self.cfg.candidate_books]}
        pool.update({s: universe[s] for s in keep | held if s in universe})
        books = self.fetch_books(list(pool))
        scored = []
        for slug, (info, md) in books.items():
            cand = pool[slug]
            if md.get("state") not in (None, "MARKET_STATE_OPEN"):
                continue
            b_, o_ = parse_book(md)
            last_ = book_stats(md)[1]
            if self._off_anchor(real_mark(b_, o_, self.cfg.min_join), book_mark(b_, o_), last_) or \
                    self.market_halt.get(slug, 0) > time.time():
                continue
            quotes, rate, est = self.evaluate(cand, info, md)
            if not quotes:
                continue
            reserve = reserve_dollars(quotes)
            horizon = 86400.0 if cand.stop is None else (cand.stop - now).total_seconds()
            if rate * min(horizon, 86400.0) < self.cfg.min_period_income and slug not in held:
                continue
            # inventory first, so the reducing side keeps working it off (paper 10/4:
            # a capped long got deselected and just sat); then IMM-style stickiness
            bonus = 100.0 if slug in held else 1.15 if slug in keep else 1.0
            scored.append((rate * 86400 / max(reserve, 1.0) * bonus, cand, info, rate, reserve))
        scored.sort(key=lambda r: -r[0])
        budget = self.budget_dollars()
        chosen: Dict[str, Selected] = {}
        per_cluster: Counter = Counter()
        per_program: Counter = Counter()
        risk = {s: position_risk(p.pos, self.marks.get(s, int(p.avg) or PIPS // 2))
                for s, p in list(self.positions.items())}
        used = sum(risk.values())
        per_group: Counter = Counter()
        for s, r in risk.items():
            per_group.update(dict.fromkeys(self._groups(s), r))
        for roi, cand, info, rate, reserve in scored:
            if len(chosen) >= self.cfg.max_markets:
                break
            cluster = cluster_key(cand.slug)
            program = max(cand.slices, key=lambda s: s.rate_s).program_id
            shared = self._groups(cand.slug)
            if per_cluster[cluster] >= self.cfg.max_per_event or used + reserve > budget or \
                    (self.cfg.max_per_program and per_program[program] >= self.cfg.max_per_program) or \
                    any(per_group[g] + reserve > self.cfg.group_caps[g.split(":")[0]] for g in shared):
                continue
            per_group.update(dict.fromkeys(shared, reserve))
            chosen[cand.slug] = Selected(cand, info, rate, reserve)
            per_cluster[cluster] += 1
            per_program[program] += 1
            used += reserve
        summary = {
            "universe": len(universe), "books": len(books), "scored": len(scored),
            "budget": round(budget, 2), "secs": round(time.time() - t0, 1),
            "chosen": [{"slug": s.cand.slug, "programs": [x.program_id for x in s.cand.slices],
                        "est_day": round(s.est_rate_s * 86400, 2), "reserve": round(s.reserve, 2)}
                       for s in chosen.values()]}
        return universe, chosen, summary

    def _groups(self, slug: str) -> List[str]:
        """The capped bets this market is part of."""
        if not self.cfg.group_caps:
            return []
        info = self.info_cache.get(slug)
        return [g for g in pf.groups(slug, info.title if info else "")
                if g.split(":")[0] in self.cfg.group_caps]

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
            f"(est ${sum(s.est_rate_s for s in chosen.values()) * 86400:.2f}/day, "
            f"budget ${summary['budget']:.0f}) in {summary['secs']:.0f}s")

    def maybe_refresh(self, now_dt: datetime) -> None:
        """Re-rank every universe_s. The first pass runs inline (nothing to
        quote yet); later ones run on a thread and swap in when done, so the
        ~1 minute of reads never freezes requoting."""
        if self._pending is not None:
            pending, self._pending = self._pending, None
            self.apply_selection(*pending)
        now = time.time()
        # a new ski pass re-ranks at once: it changes which markets have a fair
        ski = self.fairs.ski_passes if self.fairs else 0
        if (now - self.universe_ts < self.cfg.universe_s and ski == self._ranked_ski) or \
                (self._refresher is not None and self._refresher.is_alive()):
            return
        self._ranked_ski = ski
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

    def budget_dollars(self) -> float:
        if not self.live:
            return self.cfg.budget
        try:
            bp = sum(float(b.get("buyingPower") or 0) for b in self.client.balances()
                     if b.get("currency", "USD") == "USD")
        except PolymarketUSError:
            bp = 0.0
        resting = sum(reserve_dollars([Quote(o.side, o.price, o.remaining)])
                      for o in list(self.orders.values()))
        return min(self.cfg.budget, bp + resting)

    # --------------------------------------------------------------- state

    def _own(self, slug: str, side: str) -> Dict[int, float]:
        out: Dict[int, float] = {}
        for o in list(self.orders.values()):    # snapshot: the refresh thread reads this too
            if o.slug == slug and o.side == side:
                out[o.price] = out.get(o.price, 0.0) + o.remaining
        return out

    def _halted_sides(self, slug: str) -> frozenset:
        now = time.time()
        if self.market_halt.get(slug, 0) > now:
            return frozenset(("bid", "ask"))
        return frozenset(s for s in ("bid", "ask") if self.cooldown.get((slug, s), 0) > now)

    def on_fill(self, slug: str, side: str, qty: float, px: int, source: str) -> None:
        now = time.time()
        self.day_fills += 1
        self._state_ts = 0.0           # save at the end of this cycle
        if not self.live:
            self.positions.setdefault(slug, Position()).apply_fill(side, qty, px)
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
        self._sink("fills", {"slug": slug, "side": side, "qty": qty, "price": px / PIPS,
                             "source": source})
        log(f"FILL {slug} {side} {qty:g} @ {px / PIPS:.4f} ({source})")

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

    def update_equity(self) -> None:
        if self.live:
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
                self._sink("daily", self.day_row())
                self.accrued_day, self.up_s, self.day_fills, self.day_halted = 0.0, 0.0, 0, False
                self.fam_accrued, self.fam_open = {}, self.family_pnl()
                self.fair_seen, self.fair_samples = {}, 0
            self.day, self.equity_anchor = day, self.day_anchor(day, self.equity)
            self.halted_until = 0.0
            self._flows_ts = 0.0
        # deposits/withdrawals since the anchor move equity without being P&L
        # (live 10/4: a deposit read as a gain and blinded the halt)
        if self.live and self.anchor_ts is not None and time.time() - self._flows_ts > 60:
            try:
                self.flows = net_flows(self.client.balance_changes(), self.anchor_ts)
                self._flows_ts = time.time()
            except PolymarketUSError:
                pass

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
        if not self.live:
            row["pnl_by_family"] = {f: round(v - self.fam_open.get(f, 0.0), 4)
                                    for f, v in sorted(self.family_pnl().items())}
        if self.fair_samples:
            row["markets_with_fair"] = {k: round(v / self.fair_samples, 1)
                                        for k, v in sorted(self.fair_seen.items())}
        return row

    def mark_held(self) -> None:
        """Paper: mark what we hold but no longer quote, and book it when it resolves.
        October's paper runs did neither, so old positions kept their last mark."""
        if self.live or time.time() - self._held_ts < 300:
            return
        self._held_ts = time.time()
        for slug, p in list(self.positions.items()):
            if not p.pos or (slug in self.selected and not self.halted_until):
                continue                         # the quote loop marks these
            try:
                md = self.client.book(slug)
                mark = real_mark(*parse_book(md), self.cfg.min_join)
                if mark is not None and md.get("state") in (None, "MARKET_STATE_OPEN"):
                    self.marks[slug] = mark
                    continue
                yes = resolved_yes(self.client.market(slug))
            except PolymarketUSError as e:
                if e.status == 503:
                    raise
                continue                         # next pass tries again
            if yes is not None:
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
        body = self.order_body(slug, q)
        try:
            resp = self.client.create_order(body)
        except PolymarketUSError as e:
            low = e.body.lower()
            if self.tif == "gtd" and e.status == 400 and ("goodtill" in low or "tif" in low
                                                         or "time_in_force" in low):
                log(f"GTD refused ({e.body[:160]}); falling back to good-till-cancel")
                self.tif = "gtc"
                return self.place(slug, q)
            self._sink("orders", {"op": "reject", "slug": slug, "side": q.side,
                                  "price": q.price / PIPS, "qty": q.size, "status": e.status,
                                  "body": e.body[:300]})
            log(f"reject {slug} {q.side} {q.size:g}@{q.price / PIPS:.4f}: {e.status} {e.body[:160]}")
            return
        oid = resp.get("id")
        if not oid:
            return
        self.orders[oid] = LiveOrder(oid, slug, q.side, q.price, q.size, now)
        self._journal({"order_id": oid, "slug": slug, "ts": now})
        self._sink("orders", {"op": "place", "id": oid, "slug": slug, "side": q.side,
                              "price": q.price / PIPS, "qty": q.size, "tif": body["tif"],
                              "intent": body["intent"], "executions": resp.get("executions")})

    def cancel(self, o: LiveOrder, reason: str) -> None:
        if self.live:
            try:
                self.client.cancel_order(o.order_id, o.slug)
            except PolymarketUSError as e:
                if e.status not in (404, 409):
                    raise
        self.orders.pop(o.order_id, None)
        self._sink("orders", {"op": "cancel", "id": o.order_id, "slug": o.slug, "side": o.side,
                              "price": o.price / PIPS, "reason": reason})

    def cancel_market(self, slug: str, reason: str) -> None:
        for o in [o for o in self.orders.values() if o.slug == slug]:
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
        self.orders.clear()

    def cancel_stale_from_journal(self) -> int:
        """Startup/--cancel-all: cancel any open order whose id we journaled."""
        mine = self.journal_ids()
        stale = [(o["id"], o.get("marketSlug")) for o in self.client.open_orders()
                 if o.get("id") in mine]
        if stale:
            self.client.cancel_orders(stale)
        return len(stale)

    # --------------------------------------------------------------- cycle

    def read_books(self, slugs: List[str]) -> Iterator[Tuple[str, Optional[dict]]]:
        """(slug, book) in order, None for a failed read. One at a time by default; with
        book_threads the next ones are already on their way while a market is quoted."""
        def one(slug: str):
            try:
                return slug, self.client.book(slug)
            except PolymarketUSError as e:
                if e.status == 503 and self.cfg.book_threads > 1:
                    raise                        # maintenance: run() clears the orders once
                log(f"book {slug}: {e.status}")
                return slug, None
        if self.cfg.book_threads <= 1:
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
            return
        if self.live:
            self.sync_account()
        if self.fairs:
            self.fairs.tick(self._own_all if self.live else dict)
        self.maybe_refresh(now_dt)
        self.mark_held()
        self.update_equity()
        pnl = self.day_pnl()
        if pnl is not None and pnl <= -self.cfg.daily_loss and not self.halted_until:
            nxt = (datetime.now(ET) + timedelta(days=1)).replace(hour=0, minute=0, second=0)
            self.halted_until = nxt.timestamp()
            self.day_halted = True
            log(f"DAILY LOSS HALT: day P&L {pnl:.2f} (equity {self.equity:.2f}, anchor "
                f"{self.equity_anchor:.2f}, deposits {self.flows:+.2f})")
            self._sink("risk", {"event": "daily_loss_halt", "equity": self.equity,
                                "anchor": self.equity_anchor, "flows": self.flows, "pnl": pnl})
        if self.halted_until and now < self.halted_until:
            if self.orders:
                self.cancel_everything("daily loss halt")
            return
        est_total = 0.0
        for slug, sel in list(self.selected.items()):
            stop = sel.cand.stop
            if stop is not None and now_dt >= stop:
                self.cancel_market(slug, "period over / standdown")
                del self.selected[slug]
        for slug, md in self.read_books(list(self.selected)):
            if md is None:
                continue
            sel = self.selected[slug]
            if md.get("state") not in (None, "MARKET_STATE_OPEN"):
                self.cancel_market(slug, f"state {md.get('state')}")
                continue
            bids, offers = parse_book(md)
            last_px = book_stats(md)[1]
            ext_b = subtract_own(bids, self._own(slug, "bid")) if self.live else bids
            ext_o = subtract_own(offers, self._own(slug, "ask")) if self.live else offers
            # two marks: real (dust ignored) values positions and checks the anchor;
            # raw (plain touch) feeds the swing breaker -- on a hollow book the real
            # mark leaps whenever dust near the touch comes and goes (live 10/4:
            # NATO real bids flipped between 0.30 and 0.01, a fake 14.5c swing)
            mark = real_mark(ext_b, ext_o, self.cfg.min_join)
            raw = book_mark(ext_b, ext_o)
            if mark is not None:
                self.marks[slug] = mark
            if not self.live:
                tape = read_tape(md, ext_b, ext_o, time.time())
                for o in [o for o in self.orders.values() if o.slug == slug]:
                    qty = quantize(paper_fill(o, ext_b, ext_o, self.tapes.get(slug), tape), sel.info.min_qty)
                    if qty > 0:
                        o.remaining = round(o.remaining - qty, 6)
                        if o.remaining < max(sel.info.min_qty, 1e-9):
                            self.orders.pop(o.order_id, None)
                        self.on_fill(slug, o.side, qty, o.price, "paper")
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
            quotes, rate, est = self.evaluate(sel.cand, sel.info, md)
            live = [o for o in self.orders.values() if o.slug == slug]
            cancel, place = diff_orders(quotes, live, now, self.cfg.order_ttl_s, self.cfg.poll_s)
            for o in cancel:
                self.cancel(o, "requote")
            for q in place:
                self.place(slug, q, ahead_of(q.side, q.price, ext_b, ext_o))
            resting = [o for o in self.orders.values() if o.slug == slug]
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
                est_total += rate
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
                "est_day": round(rate * 86400, 3),
                "pos": self.positions.get(slug, Position()).pos})
        for slug in {o.slug for o in self.orders.values()} - set(self.selected):
            self.cancel_market(slug, "not selected")
        self.up_s += dt                # a pass cut short (maintenance) never gets here
        self.cycles += 1
        if self.cycles % 6 == 1:
            log(f"cycle {self.cycles}: {len(self.selected)} mkts, {len(self.orders)} orders, "
                f"est ${est_total * 86400:.2f}/day, accrued ${self.accrued:.4f}, "
                f"equity {self.equity if self.equity is None else round(self.equity, 2)}")
        if self.cfg.keep_state and time.time() - self._state_ts >= 60:
            if self.fairs:
                self.fair_samples += 1
                for k, v in self.fairs.summary()["with_fair"].items():
                    self.fair_seen[k] = self.fair_seen.get(k, 0) + v
            self._save_state()

    def _own_all(self) -> Dict[str, Dict[str, Dict[int, float]]]:
        """Our resting size by market, side and price, for the ski pass."""
        return {s: {side: self._own(s, side) for side in ("bid", "ask")}
                for s in {o.slug for o in list(self.orders.values())}}

    def write_status(self) -> None:
        status = {
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "mode": "live" if self.live else "paper", "started": self.started.isoformat(),
            "cycles": self.cycles, "equity": self.equity, "equity_anchor": self.equity_anchor,
            "flows_since_anchor": self.flows, "day_pnl": self.day_pnl(),
            "halted_until": self.halted_until or None, "tif": self.tif,
            "est_rewards_total": round(self.accrued, 4), "est_rewards_today": round(self.accrued_day, 4),
            "est_rate_day": round(sum(self.est_rates.get(s, 0) for s in self.selected) * 86400, 3),
            "markets": [{"slug": s, "programs": [x.program_id for x in sel.cand.slices],
                         "est_day": round(self.est_rates.get(s, 0) * 86400, 3),
                         "stop": sel.cand.stop.isoformat() if sel.cand.stop else None}
                        for s, sel in self.selected.items()],
            "orders": [{"id": o.order_id, "slug": o.slug, "side": o.side,
                        "price": o.price / PIPS, "qty": o.remaining} for o in self.orders.values()],
            "positions": {s: {"pos": p.pos, "avg": round(p.avg / PIPS, 4),
                              "realized": round(p.realized, 4)}
                          for s, p in self.positions.items() if p.pos or p.realized},
        }
        if self.fairs:
            status.update(today=self.day_row(), fairs=self.fairs.summary())
        try:
            tmp = os.path.join(self.dir, "status.json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(status, f, indent=1, default=str)
            os.replace(tmp, os.path.join(self.dir, "status.json"))
        except OSError:
            pass

    def run(self, once: bool = False) -> None:
        log(f"start: {'LIVE' if self.live else 'paper'}, levels {self.cfg.levels}, "
            f"max {self.cfg.max_markets} mkts, budget ${self.cfg.budget:.0f}, "
            f"periods {','.join(self.cfg.periods)}")
        if self.live:
            n = self.cancel_stale_from_journal()
            if n:
                log(f"cancelled {n} orders left by an earlier run")
        try:
            while True:
                t0 = time.time()
                try:
                    self.cycle()
                    self.errors = 0
                except PolymarketUSError as e:
                    if e.status == 503:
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
                time.sleep(max(0.0, self.cfg.poll_s - (time.time() - t0)))
        except KeyboardInterrupt:
            log("interrupted")
        finally:
            self.cancel_everything("shutdown")
            self.write_status()
            if self.fairs:
                self.fairs.stop()
            if self.cfg.keep_state:
                self._save_state()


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
    """--fair-test --scan: what the test would quote now, on the newest ski pass on disk."""
    bot.fairs.load_ski()
    universe, chosen, summary = bot.compute_selection(now)
    print(f"{summary['universe']} markets in the covered families, fairs {bot.fairs.summary()}")
    print(f"{summary['books']} books, {summary['scored']} viable, {len(chosen)} chosen "
          f"in {summary['secs']:.0f}s\n")
    by_fam: Dict[str, List[float]] = {}
    for sel in chosen.values():
        row = by_fam.setdefault(pf.family(sel.cand.slug), [0, 0.0, 0.0])
        row[0] += 1
        row[1] += sel.est_rate_s * 86400
        row[2] += sel.reserve
    for sel in sorted(chosen.values(), key=lambda x: -x.est_rate_s)[:top]:
        fair = bot.fairs.get(sel.cand.slug)
        print(f"{sel.cand.slug[:52]:52} pool/{sel.cand.slices[0].group_n:<3} fair "
              f"{fair.p if fair else float('nan'):.3f}  est ${sel.est_rate_s * 86400:6.2f}/day  ${sel.reserve:5.0f}")
    for fam, (n, est, reserve) in sorted(by_fam.items()):
        print(f"{fam:10} {n:3} markets  est ${est:7.2f}/day  ${reserve:6.0f} reserved")
    print("Modelled, before trading losses, at today's books.")


def preflight(cfg: Config) -> int:
    """Everything --live does up to the order POST, then /v1/order/preview
    instead: proves the bodies (intents, GTD format, post-only, sizes) validate
    against the real exchange without inserting anything."""
    bot = PolymarketIMM(cfg, live=True)
    bals = bot.client.balances()
    bp = sum(float(b.get("buyingPower") or 0) for b in bals)
    print(f"buying power ${bp:.2f}; budget ${min(cfg.budget, bp):.2f} "
          f"(PMIMM_BUDGET {cfg.budget:.0f}); periods {','.join(cfg.periods)}")
    bot.sync_account()
    stale = [o for o in bot.client.open_orders() if o.get("id") in bot.journal_ids()]
    print(f"positions {len(bot.positions)}; open orders from earlier runs {len(stale)}")
    universe, chosen, summary = bot.compute_selection(datetime.now(timezone.utc))
    print(f"universe {summary['universe']}, {summary['books']} books, {summary['scored']} viable, "
          f"{len(chosen)} chosen (est ${sum(s.est_rate_s for s in chosen.values()) * 86400:.2f}/day "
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


# with the ski pass's 4, under the exchange's limit per address; a pass over
# max_markets books has to fit in poll_s (200 in 20 s)
FAIR_TEST_RPS = 10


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
    try:
        PolymarketIMM(cfg, live=live).run(once=once)
        return 0
    except Exception:
        log(f"stopped: {traceback.format_exc()}")   # the task starts it again
        return 1
    finally:
        lock.release()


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
