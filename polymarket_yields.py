"""A fair for Polymarket's Treasury yield markets (Jack 2027-01-01: "Do both Zillow and treasury").

Three questions on the 2-, 5-, 10- and 30-year yield of Treasury's own daily curve, which it reads off
the market at 3:30 PM ET of every business day:
  hi   does it reach 5.30% on any day of a month or a year
  lw   does it fall to 4.70% on any day of one
  day  is it at or over 5.00% on that Friday

The yield comes from the Kalshi bot, which reads it live and writes it down once a minute
(treasury_yield_state.json); its own fair for the same bets is a simulation, and needs a library the
Polymarket bot does not load. `chance` is the formula of a random walk that has as many days of moving
left as there are 3:30s to come. The curve is only looked at once a day, so a strike is reached a little
less often than a walk watched all day long would reach it (SHIFT); against a simulated one it is within
3c, and up to 5c low in a month's last three days.

Two weeks of trades in December's 5-, 10- and 30-year markets, each against a 50-contract quote of ours,
held to the end, with this module and the yield every 5 minutes: the 464 it has a fair for lost $75
together. Both sides within 4c of it and only the better side as far as 10c made $452, $101 after a
day; 3c $301, 5c $376, 7c $79. It is few outcomes: three days made all of it. On December's last day,
when nothing is quoted, yields rose 12 to 17 hundredths of a percent and strikes went from a few cents
to 97: what one holds by then rides that.

What takes the fair away is what stops the Kalshi bot's own yield markets: no live yield; 8:25-8:45 and
9:55-10:10 ET, when data comes out; 10 minutes after a fast move; a yield within 2 hundredths of the
strike, or past it; and, while Treasuries are shut, a move of the S&P's all-night price. Out for good
from midnight ET of the last day. Where Kalshi has the same month's ladder we never bid more than it
sells there for, nor ask less than it buys for (`ladder_limits`).
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
YIELD_BAND = 0.04        # a book's middle further than this from the fair: only the better side
MIN_P = 0.03             # decided: as on Kalshi, no quote
SHIFT = 0.5826           # a walk looked at once a day is this many days' moves further from a level
MIN_STEP = 0.02          # the last minutes before 3:30 still move it this much of a day
NEAR_BP = 2.0            # the yield this near a strike (hundredths of a percent): out ...
NEAR_DAYS = 7            # ... for a single day's market only this many days before it
READ_MAX_AGE_S = 180.0   # both files are written about once a minute
LATELY_S = 30 * 60.0     # a ranking still goes by a yield read this long ago
ASIDE_S = 180.0          # the weekend watch is out of step when its file is older

# the days the bond market is shut. treasury_fair.HOLIDAYS, which needs numpy: a test holds them together
HOLIDAYS = frozenset(
    "2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 2026-10-12 2026-11-11 "
    "2026-11-26 2026-12-25 2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 2027-09-06 "
    "2027-10-11 2027-11-11 2027-11-25 2027-12-24".split())

_RE = re.compile(r"^(twoyc-2|fivyc-5|tenyc-10|thryc-30)yr-"
                 r"(?:(hi|lw)-(?:mth-(\d\d)-(\d{4})|yr-(\d{4})-12-31)|day-(\d\d)-(\d\d)-(\d{4}))-(gte|lte|lt)(\d+)pt(\d+)$")
_ENDS = {"hi": ("gte",), "lw": ("lte", "lt"), "day": ("gte",)}


class Bet(NamedTuple):
    tenor: int           # years
    kind: str            # "hi" | "lw" | "day"
    first: date          # the first day that counts ...
    last: date           # ... and the last business day that does
    edge: float          # the yield that decides it: the curve has two decimals


def business_day(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS


def _last_open(d: date) -> date:
    while not business_day(d):
        d -= timedelta(days=1)
    return d


@lru_cache(maxsize=8192)
def bet(slug: str) -> Optional[Bet]:
    """What a slug asks, or None: 'tenyc-10yr-hi-mth-01-2027-gte5pt30', 'twoyc-2yr-day-01-08-2027-gte5pt00'."""
    m = _RE.match(slug)
    if not m:
        return None
    _, way, month, year, whole, mon, day, yy, op, a, b = m.groups()
    kind, strike = way or "day", float(f"{a}.{b}")
    if op not in _ENDS[kind]:
        return None
    try:
        if kind == "day":
            first = last = date(int(yy), int(mon), int(day))
        elif whole:
            first, last = date(int(whole), 1, 1), _last_open(date(int(whole), 12, 31))
        else:
            first = date(int(year), int(month), 1)
            last = _last_open((first + timedelta(days=32)).replace(day=1) - timedelta(days=1))
    except ValueError:
        return None
    return Bet(int(m[1].split("-")[1]), kind, first, last, strike + (0.005 if op == "lte" else -0.005))


def event_of(slug: str) -> str:
    return slug.rsplit("-", 1)[0]


def direction(slug: str) -> int:
    """Up is higher yields."""
    return -1 if bet(slug).kind == "lw" else 1


# ---------------------------------------------------------------------------
# The fair (pure)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=4096)
def _days_after(today: date, last: date) -> int:
    """Business days after today, up to the last one that counts."""
    return sum(business_day(today + timedelta(days=i)) for i in range(1, (last - today).days + 1))


def _next(now: datetime) -> Tuple[date, float]:
    """The next day with a 3:30 still to come, and how much of a day it is away; a whole day where a
    night or a closed day lies between."""
    t = now.astimezone(ET)
    d = t.date()
    left = (t.replace(hour=15, minute=30, second=0, microsecond=0) - t).total_seconds() / 86400
    if business_day(d) and left > 0:
        return d, max(MIN_STEP, left)
    d += timedelta(days=1)
    while not business_day(d):
        d += timedelta(days=1)
    return d, 1.0


def aside(b: Bet, now: datetime) -> Optional[str]:
    """The clock's reasons not to quote."""
    today = now.astimezone(ET).date()
    if today >= b.last:
        return "its last day is today" if today == b.last else "its date has passed"
    return "its month or year has not begun" if b.kind != "day" and _next(now)[0] < b.first else None


def chance(b: Bet, y: float, sigma_bp: float, now: datetime) -> Optional[float]:
    """P(YES) with the yield at `y` percent and a daily move of `sigma_bp` hundredths; None once no
    3:30 is left."""
    day, first = _next(now)
    if day > b.last:
        return None
    far = (b.edge - y) * 100 * (-1 if b.kind == "lw" else 1)           # how far the yield still has to go
    days = _days_after(day, b.last)
    sd = sigma_bp * math.sqrt(first + days)
    if b.kind == "day" or not days:              # one look is left
        return 0.5 * math.erfc(far / sd / math.sqrt(2))
    return 1.0 if far <= 0 else min(1.0, math.erfc((far + SHIFT * sigma_bp) / sd / math.sqrt(2)))


# ---------------------------------------------------------------------------
# What the Kalshi bot knows
# ---------------------------------------------------------------------------

def _epoch(iso) -> float:
    return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()


def shut(now: datetime) -> bool:
    """Treasuries do not trade: Friday 5 PM to Sunday 6 PM ET, and holidays."""
    t = now.astimezone(ET)
    day, hour = t.weekday(), t.hour
    return day == 5 or (day == 4 and hour >= 17) or (day == 6 and hour < 18) or t.date().isoformat() in HOLIDAYS


def _in_windows(now: datetime, spec: str) -> bool:
    """`spec` as the Kalshi bot has it: '08:25-08:45,09:55-10:10', New York, weekdays."""
    t = now.astimezone(ET)
    return t.weekday() < 5 and any(a.strip() <= f"{t:%H:%M}" < b.strip()
                                   for a, b in (part.split("-") for part in spec.split(",") if "-" in part))


class Yields:
    """The live yields and the holds on them, from the Kalshi bot's two files."""
    STATE, WEEKEND = "treasury_yield_state.json", "fx_event_fair.json"

    def __init__(self):
        self.state: dict = {}
        self.weekend: dict = {}
        self._mtime: Dict[str, float] = {}

    def read(self, folder: str) -> None:
        """What is new in them. Half a file, or none: what we had ages out."""
        for name, take in ((self.STATE, self._take_state), (self.WEEKEND, self._take_weekend)):
            path = os.path.join(folder, name)
            try:
                mtime = os.path.getmtime(path)
                if mtime == self._mtime.get(path):
                    continue
                with open(path, encoding="utf-8") as f:
                    take(json.load(f))
                self._mtime[path] = mtime
            except (OSError, KeyError, TypeError, ValueError, AttributeError):
                pass

    def _take_state(self, d: dict) -> None:
        knobs, raw, wide = d["knobs"], d.get("sigma_raw_bp") or {}, d.get("sigma_bp") or {}
        self.state = {
            "read_at": _epoch(d["read_at"]), "windows": str(knobs["RELEASE_WINDOWS_ET"]),
            "ttl": (60 * float(knobs["QUOTE_TTL_SESSION_MIN"]), 60 * float(knobs["QUOTE_TTL_OFF_MIN"])),
            "y": {k: (float(q["y"]), _epoch(q["ts"])) for k, q in d["quotes"].items()},
            # the day's move as measured; before it is read, Kalshi's stand-in without its widening
            "sigma": {k: float(raw.get(k) or wide[k] / float(knobs["SIGMA_WIDEN"])) for k in wide},
            "frozen": {k: _epoch(t) for k, t in (d.get("frozen") or {}).items()},
            "fixed": {k: (date.fromisoformat(v[0]), float(v[1])) for k, v in (d.get("fix_est") or {}).items()}}

    def _take_weekend(self, d: dict) -> None:
        self.weekend = {"at": float(d["checked_ts"]), "spx": "KXINXEVENT" in d["series"],
                        "until": {k.split("Y")[0][2:]: float(v.get("hold_until") or 0.0)
                                  for k, v in d["series"].items() if k.endswith("YRRATEEVENT")}}

    def _held(self, b: Bet, y: float, now: datetime) -> str:
        """The holds that last minutes or a weekend."""
        s, at, name = self.state, now.timestamp(), f"US{b.tenor}Y"
        if at - s["read_at"] > READ_MAX_AGE_S:
            return "no live yield from the Kalshi bot"
        if shut(now):
            w = self.weekend
            if not w or at - w["at"] > ASIDE_S or not w["spx"] or str(b.tenor) not in w["until"]:
                return "Treasuries are shut and nobody watches the S&P"
            if w["until"][str(b.tenor)] > w["at"]:
                return "the S&P moved while Treasuries are shut"
        elif at - s["y"][name][1] > s["ttl"][not (now.astimezone(ET).weekday() < 5 and 8 <= now.astimezone(ET).hour < 17)]:
            return "its yield has not traded lately"
        if _in_windows(now, s["windows"]):
            return "data comes out now"
        if s["frozen"].get(name, 0.0) > at:
            return "its yield is moving fast"
        days = (b.last - now.astimezone(ET).date()).days
        if abs(y - b.edge) * 100 <= NEAR_BP + 1e-9 and (b.kind != "day" or days <= NEAR_DAYS):
            return "its yield is at the strike"
        day, fixed = s["fixed"].get(name, (date.min, 0.0))
        if b.kind != "day" and b.first <= day <= b.last and (fixed - b.edge) * 100 * (-1 if b.kind == "lw" else 1) >= -NEAR_BP - 1e-9:
            return "today's 3:30 yield was at the strike or past it"
        return ""

    def price(self, slug: str, now: datetime, steady: bool = False) -> Tuple[Optional[float], float, str]:
        """(P(YES), when its yield was read, '') or (None, 0, why there is none now). `steady`: for a
        ranking, whose picks stand for half an hour: not held back by what is over in minutes."""
        b, s = bet(slug), self.state
        y, sigma = (s.get("y") or {}).get(f"US{b.tenor}Y"), (s.get("sigma") or {}).get(f"US{b.tenor}Y")
        if not y or not sigma or now.timestamp() - s["read_at"] > LATELY_S:
            return None, 0.0, "no live yield from the Kalshi bot"
        held = "" if steady else self._held(b, y[0], now)
        if held:
            return None, 0.0, held
        p = chance(b, y[0], sigma, now)
        if p is None or not MIN_P <= p <= 1 - MIN_P:
            return None, 0.0, "as good as decided"
        return p, s["read_at"], ""


# ---------------------------------------------------------------------------
# Kalshi's own ladder
# ---------------------------------------------------------------------------

def _dollars(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def ladder_limits(slugs, get: Callable[[str, dict], dict], least: float) -> Dict[str, Tuple[Optional[float], Optional[float]]]:
    """slug -> (highest bid, lowest ask) that Kalshi's quotes on the same month allow. An easier strike is
    never less likely: a bid stays at or under the ask of every Kalshi strike as easy or easier, an ask at
    or over the bid of every one as hard or harder; of the quotes with at least `least` contracts."""
    want: Dict[str, List[Tuple[str, Bet]]] = {}
    for slug in slugs:
        b = bet(slug)
        if b and b.kind != "day" and (b.last.year, b.last.month) == (b.first.year, b.first.month):
            side = "H" if b.kind == "hi" else "L"
            want.setdefault(f"KX{b.tenor}YRDIR{side}M-{b.last:%y%b%d}{side}".upper(), []).append((slug, b))
    out: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for event, members in sorted(want.items()):
        try:
            markets = get("/markets", {"event_ticker": event, "limit": 1000}).get("markets") or []
        except Exception:                       # that month's limits age out
            continue
        up = members[0][1].kind == "hi"
        books = []
        for m in markets:
            strike = m.get("floor_strike" if up else "cap_strike")
            if m.get("status") == "active" and m.get("strike_type") == ("greater" if up else "less") and strike is not None:
                bid, ask = _dollars(m.get("yes_bid_dollars")), _dollars(m.get("yes_ask_dollars"))
                books.append((float(strike) + (0.005 if up else -0.005),
                              bid if bid > 0 and _dollars(m.get("yes_bid_size_fp")) >= least else None,
                              ask if 0 < ask < 1 and _dollars(m.get("yes_ask_size_fp")) >= least else None))
        for slug, b in members if books else ():
            harder = [(edge - b.edge) * (1 if up else -1) for edge, _, _ in books]
            out[slug] = (min((a for h, (_, _, a) in zip(harder, books) if h < 1e-6 and a is not None), default=None),
                         max((x for h, (_, x, _) in zip(harder, books) if h > -1e-6 and x is not None), default=None))
    return out
