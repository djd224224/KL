"""What the Polymarket bot quotes on Polymarket's own price, as Kalshi's bot quotes without a fair
(Jack 2026-12-31: "Why aren't these quoting? Quote based on same philosophy that kalshi would
quote something").

Kalshi's bot does not quote whatever pays. Without a fair a family has to pass two tests:
  1. nobody decides the answer alone, at a time of their choosing;
  2. takers can't see it coming: no live feed prices it, and the bot is out before the day the
     answer comes out.
`family` names the kinds here that pass both and that neither Kalshi's book nor a model of ours
prices; `aside` is their clock. The rest stays out: polymarket_board.OUT says why, kind by kind.

The price is the slow middle (`OwnBook`): the market's own middle, followed over a day. A book
that jumps leaves it behind, and a quote needs the two within BOOK_BAND, so whoever knew first
does not find us at the new price. polymarket_fair also takes it for a ski market whose model
has no number for the moment, and for a vote or a central bank whose Kalshi book is too wide,
one-sided or thin for a fair.

This module's code on 15.4 hours of saved books (12/29-12/31), a short test: ski lost $21 on fills
against $108 of modelled pay, ships $4 against $13, the rest $5 against $6. A middle followed over
2 hours lost twice as much on ski, 6 to 24 hours came out alike, and nothing jumped far enough to
tell one BOOK_BAND from another: 3c is the band Kalshi's price has.
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
PIPS = 10_000            # polymarket_imm.PIPS
BOOK_BAND = 0.03         # a middle further than this from the slow one: nobody quotes it
BOOK_TAU_S = 24 * 3600.0
BOOK_MAX_SPREAD = 0.10   # a wider book has no price to follow
BOOK_MIN_S = 25 * 60.0   # followed this long before the first quote: a new listing is still finding its price
BOOK_MAX_AGE_S = 50 * 60.0         # a ranking reads each of them every half hour
BOOK_KEPT_S = 6 * 3600.0           # not read for this long: it starts again from the price of then
DULL_S = 2 * 3600.0      # a market where a ranking found nothing to rest is read again after this
ELECTION_LAST_DAYS = 6   # an election market leaves this many days before its vote, as on Kalshi
STRAIT_LAST_DAYS = 1     # ships are counted live: out for the last two days, as Jack ruled on Kalshi (2026-11-08)

_FAMILIES = (
    (re.compile(r"^stsc-"), "ships"),
    (re.compile(r"^(rdc|cbpac|rvcus|rvcusd|unmbc)-"), "macro"),
    (re.compile(r"^(enwc|ewc|usgubewc|ussewc|usmayewc|mlaec|paccc)-(?!.*-vp-)"), "elections"),     # one person picks a running mate
    (re.compile(r"^(gfrc|trc)-|^lawec-anyst-vaxmandban-"), "other"),
)
_DATE_RE = re.compile(r"-(\d{4}-\d\d-\d\d)(?:-|$)")
_YEAR_RE = re.compile(r"-(20\d\d)-")
_BANK_RE = re.compile(r"^rdc-([a-z]+)-(?:fomc-)?(\d{4}-\d\d-\d\d)-")
_STRAIT_RE = re.compile(r"^stsc-(bab-el-mandeb|[a-z]+)-")
_ONE_WINNER = ("rdc-", "enwc-", "ewc-", "usgubewc-", "ussewc-", "usmayewc-", "mlaec-", "paccc-", "trc-")


def family(slug: str) -> str:
    """The family of a market of these kinds, or ''."""
    return next((name for rx, name in _FAMILIES if rx.match(slug)), "")


def event_of(slug: str) -> str:
    """The slug without its strike or name; without its date where that is the strike."""
    m = _DATE_RE.search(slug)
    return slug[:m.start()] if m and m.end() == len(slug) else slug.rsplit("-", 1)[0]


def exclusive(slug: str) -> bool:
    """One winner in its event. The others are ladders, of strikes or of dates."""
    return slug.startswith(_ONE_WINNER)


def direction(slug: str) -> int:
    """polymarket_fair.direction: up is more ships, higher rates, a Democrat."""
    last = slug.rsplit("-", 1)[-1]
    if last == "nochng":
        return 0
    down = last == "rep" or last.startswith(("cut", "lte", "eq0")) or slug.startswith("cbpac-cut-") or "-clsd-" in slug
    return -1 if down else 1


def groups(slug: str) -> List[str]:
    """What moves with it across events: every bet on one strait. The rest is in polymarket_fair.groups."""
    m = _STRAIT_RE.match(slug)
    return [f"region:{m[1]}"] if m else []


class OwnBook:
    """The slow middles, and the clock. `saw` takes every book the bot reads of these markets."""

    def __init__(self):
        self.rows: Dict[str, list] = {}          # slug -> [slow middle, first read, last read, whether the last was a price]
        self.dull: Dict[str, float] = {}         # slug -> when a ranking found nothing to rest there
        self.decisions: Dict[str, List[str]] = {}          # central bank -> its decision days, from the reward list

    def learn(self, slugs, today: date) -> None:
        """The decision days in the reward list's own slugs. A day stays known until it is over,
        also when its market has left the list."""
        days = {b: {d for d in ds if d >= today.isoformat()} for b, ds in self.decisions.items()}
        for m in filter(None, map(_BANK_RE.match, slugs)):
            days.setdefault(m[1], set()).add(m[2])
        self.decisions = {b: sorted(ds) for b, ds in days.items() if ds}

    def _deciding(self, bank: str, today: date) -> Optional[str]:
        days = self.decisions.get(bank)
        if not days:
            return "its bank's decision days are not known"
        # Tokyo's day begins the evening before
        near = {today.isoformat(), today.isoformat() if bank == "usfed" else (today + timedelta(days=1)).isoformat()}
        return "its bank decides now" if near & set(days) else None

    def aside(self, slug: str, now: datetime) -> Optional[str]:
        """The clock's reasons not to quote. No weekly closure: Kalshi's books have no part in these."""
        today, kind = now.astimezone(ET).date(), slug.split("-")[0]
        m = _DATE_RE.search(slug)
        try:
            day = date.fromisoformat(m[1]) if m else None
        except ValueError:
            day = None
        year = _YEAR_RE.search(slug)
        if kind == "trc":                        # NASA posts every month: by December the year's rank shows
            return None if year and today < date(int(year[1]), 12, 1) else "its year is all but over"
        if kind == "gfrc":                       # the count of the year before comes out in spring
            return None if year and today < date(int(year[1]) + 1, 4, 1) else "its count is due"
        if kind == "unmbc":
            return "its count is due" if date(today.year, 1, 15) <= today < date(today.year, 3, 1) else None
        if day is None:
            return "no date in its name"
        if kind == "stsc":                       # PortWatch's day is UTC's
            return "ships are counted live, its last two days" \
                if now.astimezone(timezone.utc).date() >= day - timedelta(days=STRAIT_LAST_DAYS) else None
        if today >= day:
            return "its date is today or has passed"
        if kind == "rdc":
            return "its bank decides now" if today >= day - timedelta(days=1) else None
        if kind in ("rvcus", "rvcusd"):
            return self._deciding("usfed", today)
        if kind == "cbpac":
            words = set(slug.replace("-fed-", "-usfed-").split("-"))
            return self._deciding(next((b for b in sorted(self.decisions) if b in words), ""), today)
        if family(slug) == "elections" and (day - today).days <= ELECTION_LAST_DAYS:
            return "its vote is this week"
        return None

    def saw(self, slug: str, bids, offers, now: float) -> None:
        """A book just read, without our own orders: (price in pips, contracts), the best first."""
        good = bool(bids and offers and 0 < offers[0][0] - bids[0][0] <= BOOK_MAX_SPREAD * PIPS + 1e-9)
        row = self.rows.get(slug)
        if not good:
            if row:
                row[3] = False
            return
        mid = (bids[0][0] + offers[0][0]) / 2 / PIPS
        if row is None or now - row[2] > BOOK_KEPT_S:
            self.rows[slug] = [mid, now, now, True]
        elif now >= row[2]:
            row[0] += (1 - math.exp((row[2] - now) / BOOK_TAU_S)) * (mid - row[0])
            row[2], row[3] = now, True

    def price(self, slug: str, now: float, young: bool = False) -> Tuple[Optional[float], float, str]:
        """(the slow middle, when it was last read, '') or (None, 0, why there is none). With
        `young`, also of a market followed too short a time to quote: whether it will pay."""
        row = self.rows.get(slug)
        if row is None or now - row[2] > BOOK_MAX_AGE_S:
            return None, 0.0, "nothing to quote at the last look" if slug in self.dull else "its own price is not read yet"
        if not row[3]:
            return None, 0.0, "one-sided or wide book"
        if row[2] - row[1] < BOOK_MIN_S and not young:
            return None, 0.0, "its own price is followed for too short a time"
        return row[0], row[2], ""

    def due(self, slug: str, now: float) -> Optional[float]:
        """When a ranking should have read it last, the lowest first: always (-1) while it is worth
        following, 0 when never read, None while it is dull."""
        if slug in self.dull:
            return self.dull[slug] if now - self.dull[slug] >= DULL_S else None
        return -1.0 if slug in self.rows else 0.0

    def found(self, slug: str, pays: bool, now: float) -> None:
        """What a ranking found there."""
        if pays:
            self.dull.pop(slug, None)
        else:
            self.dull[slug] = now

    def tidy(self, slugs, now: float) -> None:
        """Forget the markets that left the list, and the books nobody read for BOOK_KEPT_S."""
        self.rows = {s: r for s, r in list(self.rows.items()) if s in slugs and now - r[2] <= BOOK_KEPT_S}
        self.dull = {s: t for s, t in list(self.dull.items()) if s in slugs}

    def dump(self) -> dict:
        return {"rows": {s: list(r) for s, r in list(self.rows.items())}, "dull": dict(self.dull), "decisions": dict(self.decisions)}

    def load(self, was: dict) -> None:
        self.rows = {s: [float(p), float(a), float(b), bool(ok)] for s, (p, a, b, ok) in (was.get("rows") or {}).items()}
        self.dull = {s: float(t) for s, t in (was.get("dull") or {}).items()}
        self.decisions = {str(b): [str(d) for d in ds] for b, ds in (was.get("decisions") or {}).items()}
