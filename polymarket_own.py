"""What the Polymarket bot quotes on Polymarket's own price, as Kalshi's bot quotes without a fair
(Jack 2026-12-31: "Why aren't these quoting? Quote based on same philosophy that kalshi would
quote something").

Kalshi's bot does not quote whatever pays. Without a fair a family has to pass two tests:
  1. nobody decides the answer alone, at a time of their choosing;
  2. takers can't see it coming: no live feed prices it, and the bot is out before the day the
     answer comes out.
`family` names the kinds here that pass both and that neither Kalshi's book nor a model of ours
prices; `aside` is their clock. The rest stays out: polymarket_board.OUT says why, kind by kind.

A kind that fails a test there is quoted all the same where Jack has let Kalshi's bot quote it, and
so it is here (Jack 2026-12-31: "Quote families if it's quoted on kalshi eg rotten tomatoes"):
`_KALSHI` names those kinds, each with Kalshi's series and that bot's hours for it.

Home values (Jack 2027-01-01: "Do both Zillow and treasury") are quoted there with a check, the Kalshi
bot's model, and so they are here (polymarket_homes.py): out from the 5th of the month their file is due
in, for Zillow's own report may name the numbers from then on.

The price is the slow middle (`OwnBook`): the market's own middle, followed over a day. A book
that jumps leaves it behind, and a quote needs the two within BOOK_BAND, so whoever knew first
does not find us at the new price. polymarket_fair also takes it for a ski market whose model
has no number for the moment, and for a vote, a central bank or an award whose Kalshi book is too
wide, one-sided or thin for a fair.

A price that left that band and has then stood still for BOOK_STILL_S is the price (Jack
2026-12-31: "I Want to more fully quote State winners, central banks, awards, ship traffic,
crypto"): ships move 10 to 20 cents in a burst when their count comes in and then hold for hours,
and the slow middle kept us out for a day after each. Not on ski, where it lost.

This module's code on 15.4 hours of saved books (12/29-12/31), a short test: ski lost $21 on fills
against $108 of modelled pay, ships $4 against $13, the rest $5 against $6. A middle followed over
2 hours lost twice as much on ski, 6 to 24 hours came out alike, and nothing jumped far enough to
tell one BOOK_BAND from another: 3c is the band Kalshi's price has.

What standing still adds, on 26 hours of saved books (12/30-12/31), modelled pay less the loss on
fills: after 2 hours ships +$2.4, the rest without ski +$3.0, ski -$2.1; after 1 hour ships the same
and ski -$4.6; after 3 to 6 hours ships +$0.8 to +$1.0. Three or four fills a kind: thin.
"""
from __future__ import annotations

import json
import math
import os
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
BOOK_STILL = 0.01        # a middle that stays this close to where it was ...
BOOK_STILL_S = 2 * 3600.0          # ... for this long has settled there
DULL_S = 2 * 3600.0      # a market where a ranking found nothing to rest is read again after this
ELECTION_LAST_DAYS = 6   # an election market leaves this many days before its vote, as on Kalshi
HOMES_LAST_DAY = 5       # home values: out from this day of the month their file is due in
STRAIT_LAST_DAYS = 1     # ships are counted live: out for the last two days, as Jack ruled on Kalshi (2026-11-08)
NIGHT_END_H = 7          # Kalshi's nights pilot: from midnight ET until then ...
NIGHTS_UNTIL = date(2027, 2, 1)    # ... and until this day. IMM_ASTEST_MLB_UNTIL in the Kalshi launcher: move both
FOLLOW_AHEAD = timedelta(hours=1)  # a night market is followed from this long before its hours
FILM_LAST_DAYS = 7       # Kalshi's bot leaves a film this many days before its score is read
FILM_READ_S = FILM_HOLD_S = 30 * 60.0        # its gate: how old a review count may be; out after new reviews
FILM_MIN_REVIEWS = 10    # fewer than this, and not none: the score still jumps with each one

_FAMILIES = (
    (re.compile(r"^stsc-"), "ships"),
    (re.compile(r"^(rdc|cbpac|rvcus|rvcusd|unmbc)-"), "macro"),
    (re.compile(r"^(enwc|ewc|usgubewc|ussewc|usmayewc|mlaec|paccc)-(?!.*-vp-)"), "elections"),     # one person picks a running mate
    (re.compile(r"^(gfrc|trc)-|^lawec-anyst-vaxmandban-"), "other"),
    (re.compile(r"^hpizlw-[a-z]+zhvi-"), "homes"),
)
# (kind, family, the series Kalshi's bot quotes, only in its nights)
_KALSHI = (
    (re.compile(r"^rotc-"), "shows", "KXRT", False),
    (re.compile(r"^sbhscd-biggame-(firstsong|setlist)-"), "shows", "KXFIRSTSUPERBOWLSONG, KXSBSETLISTS", False),
    (re.compile(r"^cranc-"), "politicians", "KXPRESRUN", False),
    (re.compile(r"^fcrcjb-nextbondgirl-"), "shows", "KXPERFORMROLE007", True),
    # Trump's cabinet and staff; not a CEO, a judge or a police chief
    (re.compile(r"^apdc-(trumpadmin-|petehegseth-|kashpatel-|[a-z]+-sec[a-z]+-)"), "politicians", "KXTRUMPADMINLEAVE", True),
    (re.compile(r"^aimc-openai-gpt-"), "companies", "KXGPT", True),
    # a quarter's or a year's earnings and revenue; not guidance, capex, launches or a private company's books
    (re.compile(r"^kpic-(?!ant-|oai-)[a-z]+-((q\d|fy\d\d)(eps|rev|dcrev)|gta6units)-"), "companies",
     "KXAVGOEPS, KXAVGOREV, KXNVDADCREV, KXGTA6UNITS", True),
)
# Markets of an event Kalshi prices too, which Kalshi itself does not list, quoted on their own price
# on Jack's word: slug -> the day the answer is due (their names carry none). Out ELECTION_LAST_DAYS before.
# - Whether the candidate the DSA endorses is the 2028 Democratic nominee (Jack 2027-01-01: "Add DSA
#   endorsed candidate"), an event of one market with a pool of its own. An organisation decides whom it
#   endorses, which fails the first test above. Its convention is due in August 2027, the day not set on
#   2027-01-01; its committee may endorse before that, on no schedule (press, September 2026).
#   Polymarket's rules count any endorsement the national DSA announces by 31 May 2028, its first or
#   not, so the market lives on after the convention: it stays out from then until a new day is written.
BY_WORD = {"enwc-uspres-nom-dem-2028-dsa-dsaend": date(2027, 8, 1)}
# One market, of no kind above, quoted on its own price on Jack's word, whatever polymarket_match
# makes of its event: slug -> the day its answer is due (their names carry none that is). Out
# ELECTION_LAST_DAYS before, as a vote.
# - Whether the federal government shuts down by 2027-03-20 (Jack 2027-01-01: "Quote government
#   shutdown at 50"): one market with a pool of its own, and no market on Kalshi that is the same.
#   Congress and the President decide it, by votes, on a deadline: the stopgap signed 2026-12-12
#   (H.R. 1520) funds the government through Friday 2027-03-19 (press and NACo, read 2027-01-01),
#   and a lapse would begin on the 20th. Neither date in its name is that day, nor is the end the
#   exchange gives it (2027-01-15, left from when it asked about 2026-12-31). A new stopgap moves
#   the day: write it here.
NAMED = {"gsc-usfedgvmt-by-2026-12-31-2027-03-20": date(2027, 3, 19)}
# Figures a government agency publishes, and one outbreak it confirms, that Kalshi has no market
# for: on their own price at the plain size (Jack 2027-01-01, of "the two bird-flu markets and the
# government-statistics markets at 50 a side": "Yes"). Nobody decides them. (kinds, its clock):
# - "release": one number, published on the day in its name (eggs with the CPI, Canada's monthly
#   GDP, Japan's unemployment). Out from the day before: Tokyo's morning is the evening before, ET.
# - "period": it counts what happens up to a day (the day in its name, else the end of its fiscal
#   or calendar year). Out from that day: one report is left, and it settles it. Until then the
#   reports in between (a month's customs receipts, a week's measles count, a day's debt, a flock
#   confirmed) land on no clock this bot keeps: the slow middle, the jump rule and the sweep
#   holds are what stand between such a number and our quote. The exception is a figure one of the
#   U.S. releases moves (`_MOVED_BY`): that release's markets are on the reward list with their day
#   in the name (`_PRINTS`), and the figure is out on that day, and while no coming day is known.
# A kind is named here by its agency's figure, not by its first word alone: `gdpc-us-saa-` and
# `urc-usunemp-sa-<month>-` are Kalshi's too and stay priced there.
_FIGURES = (
    (re.compile(r"^(eggpc-useggs|gdpc-cagdp|urc-jpunemp)-"), "release"),
    (re.compile(r"^(aidcus-hpai|tpdoc-usdebt|snapc-ussnap|dccc-measles-us|cusdc-ustariff|rncpc-usrentcpi|rxcpc-usrxcpi|"
                r"gbapc-usbeef|unrtc-usunemp|hucmc-uscompl|gdpc-us-ann)-"), "period"),
)
_FISCAL_RE = re.compile(r"-fy(20\d\d)(?:-|$)")
_PRINTS = ((re.compile(r"^(cpic-us|eggpc-useggs)"), "CPI"), (re.compile(r"^(nfpc-us|urc-usunemp)"), "jobs report"),
           (re.compile(r"^gdpc-us-saa-"), "GDP"))
_MOVED_BY = {"rncpc": "CPI", "rxcpc": "CPI", "gbapc": "CPI", "unrtc": "jobs report", "gdpc": "GDP"}      # by a figure's first word
# Never quoted, at any hour: one person settles it, when they choose (Jack 2027-01-01: "Don't quote
# single person markets eg "newsom will announce a presidential run""). Who announces a run, who leaves
# a job, the song a performer opens with. They keep their family, names and limits for what is held.
ONE_PERSON = re.compile(r"^(cranc|apdc)-|^sbhscd-biggame-(firstsong|setlist)-")
# who runs in 2028: "quote the No side" (Jack 2026-10-11, of KXPRESRUN-28), until ONE_PERSON took them out
_ASKS_ONLY = re.compile(r"^cranc-uspres28-\d\d-\d\d-20\d\d-")
_WHO_RE = re.compile(r"^(.+?) Announce(?:s a Presidential Run|d Out)\b")
_ALIAS = {"AOC": "Alexandria Ocasio-Cortez"}
_SCORE = " Rotten Tomatoes Score?"
_DATE_RE = re.compile(r"-(\d{4}-\d\d-\d\d)(?:-|$)")
_US_DATE_RE = re.compile(r"-(\d\d)-(\d\d)-(20\d\d)(?:-|$)")
_YEAR_RE = re.compile(r"-(20\d\d)-")
_BANK_RE = re.compile(r"^rdc-([a-z]+)-(?:fomc-)?(\d{4}-\d\d-\d\d)-")
_STRAIT_RE = re.compile(r"^stsc-(bab-el-mandeb|[a-z]+)-")
_ONE_WINNER = ("rdc-", "enwc-", "ewc-", "usgubewc-", "ussewc-", "usmayewc-", "mlaec-", "paccc-", "trc-",
               "sbhscd-biggame-firstsong-", "fcrcjb-", "urc-jpunemp-")      # Japan's rate: above, below or the same


def family(slug: str) -> str:
    """The family of a market of these kinds, or ''."""
    if slug in NAMED or figure(slug):
        return "other" if slug in NAMED else "figures"
    return next((row[1] for row in _FAMILIES + _KALSHI if row[0].match(slug)), "")


def figure(slug: str) -> Optional[str]:
    """How the clock of a published figure runs ('release' or 'period'), or None: not one of `_FIGURES`."""
    return next((how for rx, how in _FIGURES if rx.match(slug)), None)


def as_kalshi(slug: str) -> Optional[Tuple[str, bool]]:
    """(series, nights only) of a market quoted because Kalshi's bot quotes its kind."""
    return next(((series, nights) for rx, _, series, nights in _KALSHI if rx.match(slug)), None)


def asks_only(slug: str) -> bool:
    return bool(_ASKS_ONLY.match(slug))


def day_of(slug: str) -> Optional[date]:
    """The day in a slug: '-2027-01-11', '-12-31-2027-', the end of the year in 'apdc-trumpadmin-2026-';
    the day written for it in BY_WORD."""
    if slug in BY_WORD or slug in NAMED:
        return BY_WORD.get(slug) or NAMED[slug]
    iso, us, year = _DATE_RE.search(slug), _US_DATE_RE.search(slug), _YEAR_RE.search(slug)
    try:
        if iso:
            return date.fromisoformat(iso[1])
        if us:
            return date(int(us[3]), int(us[1]), int(us[2]))
    except ValueError:
        return None
    if figure(slug) == "period":                 # a fiscal year ends with September
        fy = _FISCAL_RE.search(slug)
        return date(int(fy[1]), 9, 30) if fy else date(int(year[1]), 12, 31) if year else None
    return date(int(year[1]), 12, 31) if year and slug.startswith("apdc-") else None


def title_of(slug: str, question: str, title: str) -> str:
    """The market's name; where that is a date and the question names a politician, the politician."""
    m = _WHO_RE.match(question or "") if family(slug) == "politicians" else None
    return _ALIAS.get(m[1], m[1]) if m else title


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
    if last == "nochng" or (figure(slug) and last.startswith("eq")):         # the same as last month is neither
        return 0
    down = last == "rep" or last.startswith(("cut", "lte", "eq0")) or slug.startswith("cbpac-cut-") or "-clsd-" in slug \
        or bool(figure(slug) and re.match(r"lt\d", last))
    return -1 if down else 1


def groups(slug: str) -> List[str]:
    """What moves with it across events: every bet on one strait, on one company's report or on one
    month of Zillow's. The rest is in polymarket_fair.groups."""
    m = _STRAIT_RE.match(slug)
    if figure(slug):                             # one figure's strikes, and the two deadlines of one outbreak
        return [f"release:{event_of(slug)}"]
    if slug.startswith("hpizlw-"):
        return [f"release:zillow-{day_of(slug)}"]
    if slug.startswith("kpic-"):
        return [f"release:{slug.split('-')[1]}-{day_of(slug)}"]
    return [f"region:{m[1]}"] if m else []


def _epoch(iso) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else 0.0


class OwnBook:
    """The slow middles, and the clock. `saw` takes every book the bot reads of these markets."""

    def __init__(self):
        # slug -> [slow middle, first read, last read, whether the last was a price, (the middle it stands at, since when)]
        self.rows: Dict[str, list] = {}
        self.dull: Dict[str, float] = {}         # slug -> when a ranking found nothing to rest there
        self.decisions: Dict[str, List[str]] = {}          # central bank -> its decision days, from the reward list
        self.prints: Dict[str, List[str]] = {}             # U.S. release ('CPI') -> its coming days, from the same list
        self.film: Dict[str, str] = {}           # slug -> the film it is about, as its question spells it
        self.reviews: Dict[str, Tuple[float, int, float]] = {}       # film -> (when counted, reviews, when new ones last landed)
        self._reviews_mtime = 0.0

    def learn(self, slugs, today: date, questions: Optional[Dict[str, str]] = None) -> None:
        """The decision days in the reward list's own slugs, and the films in its questions. A day
        stays known until it is over, also when its market has left the list."""
        said = {s: q[:-len(_SCORE)].strip() for s, q in (questions or {}).items() if s.startswith("rotc-") and q.endswith(_SCORE)}
        self.film = {s: f for s, f in {**self.film, **said}.items() if s in slugs}
        days = {b: {d for d in ds if d >= today.isoformat()} for b, ds in self.decisions.items()}
        for m in filter(None, map(_BANK_RE.match, slugs)):
            days.setdefault(m[1], set()).add(m[2])
        self.decisions = {b: sorted(ds) for b, ds in days.items() if ds}
        out = {p: {d for d in ds if d >= today.isoformat()} for p, ds in self.prints.items()}
        for slug in slugs:
            which, d = next((name for rx, name in _PRINTS if rx.match(slug)), None), _DATE_RE.search(slug)
            if which and d and d[1] >= today.isoformat():
                out.setdefault(which, set()).add(d[1])
        self.prints = {p: sorted(ds) for p, ds in out.items() if ds}

    def read_reviews(self, path: str) -> None:
        """The review counts the Kalshi bot's own gate goes by (rt_fair.json), where they are new."""
        try:
            mtime = os.path.getmtime(path)
            if mtime == self._reviews_mtime:
                return
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            self.reviews = {d["open_events"][e]["title"]: (_epoch(r["read_at"]), int(r["n"]), _epoch(r.get("jump_at")))
                            for e, r in d["films"].items() if e in d["open_events"]}
            self._reviews_mtime = mtime
        except (OSError, KeyError, TypeError, ValueError, AttributeError):
            pass                                 # none, or half a file: the next pass reads it again

    def _film_out(self, slug: str, now: float) -> Optional[str]:
        """Kalshi's gate: out while a film has its first few reviews, and for half an hour after a
        wave of them. A film nobody has counted lately is quoted, there and here."""
        read, n, landed = self.reviews.get(self.film.get(slug, ""), (0.0, 0, 0.0))
        if now - read > FILM_READ_S:
            return None
        if 0 <= now - landed < FILM_HOLD_S:
            return "new reviews just landed"
        return f"only its first {n} reviews are in" if 0 < n < FILM_MIN_REVIEWS else None

    def _deciding(self, bank: str, today: date) -> Optional[str]:
        days = self.decisions.get(bank)
        if not days:
            return "its bank's decision days are not known"
        # Tokyo's day begins the evening before
        near = {today.isoformat(), today.isoformat() if bank == "usfed" else (today + timedelta(days=1)).isoformat()}
        return "its bank decides now" if near & set(days) else None

    def aside(self, slug: str, now: datetime) -> Optional[str]:
        """The clock's reasons not to quote. No weekly closure: Kalshi's books have no part in these."""
        here, kind = now.astimezone(ET), slug.split("-")[0]
        today, day, year = here.date(), day_of(slug), _YEAR_RE.search(slug)
        if ONE_PERSON.match(slug):
            return "one person settles it"
        if kind == "trc":                        # NASA posts every month: by December the year's rank shows
            return None if year and today < date(int(year[1]), 12, 1) else "its year is all but over"
        if kind == "gfrc":                       # the count of the year before comes out in spring
            return None if year and today < date(int(year[1]) + 1, 4, 1) else "its count is due"
        if kind == "unmbc":
            return "its count is due" if date(today.year, 1, 15) <= today < date(today.year, 3, 1) else None
        if day is None:
            return "no date in its name"
        if figure(slug) == "release":
            return "its figure is published within a day" if today >= day - timedelta(days=1) else None
        if figure(slug):
            moved = _MOVED_BY.get(kind)
            if today >= day:
                return "what it counts has ended: one report settles it"
            if moved and not self.prints.get(moved):
                return f"the day of the next U.S. {moved} is not known"
            return f"the U.S. {moved} is out today" if moved and today.isoformat() in self.prints[moved] else None
        if kind == "stsc":                       # PortWatch's day is UTC's
            return "ships are counted live, its last two days" \
                if now.astimezone(timezone.utc).date() >= day - timedelta(days=STRAIT_LAST_DAYS) else None
        if kind == "hpizlw":
            return "Zillow's own report may name it from now on" \
                if today >= day.replace(day=min(day.day, HOMES_LAST_DAY)) else None
        if today >= day:
            return "its date is today or has passed"
        if slug in BY_WORD or slug in NAMED:
            return "its answer is due this week" if (day - today).days <= ELECTION_LAST_DAYS else None
        if kind == "rotc":
            return "its score is read within a week" if (day - today).days <= FILM_LAST_DAYS else self._film_out(slug, now.timestamp())
        if (as_kalshi(slug) or ("", False))[1]:
            if today >= NIGHTS_UNTIL:
                return "Kalshi's bot quoted these in its nights pilot, which is over"
            return None if here.hour < NIGHT_END_H else "quoted from midnight to 7am ET, as on Kalshi"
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

    def saw(self, slug: str, bids, offers, now: float, settles: bool = False) -> None:
        """A book just read, without our own orders: (price in pips, contracts), the best first.
        With `settles`, a middle out of the band that has stood still long enough is taken as it is."""
        good = bool(bids and offers and 0 < offers[0][0] - bids[0][0] <= BOOK_MAX_SPREAD * PIPS + 1e-9)
        row = self.rows.get(slug)
        if not good:
            if row:
                row[3], row[4] = False, None
            return
        mid = (bids[0][0] + offers[0][0]) / 2 / PIPS
        if row is None or now - row[2] > BOOK_KEPT_S:
            self.rows[slug] = [mid, now, now, True, (mid, now)]
        elif now >= row[2]:
            stood = row[4]
            if not stood or abs(mid - stood[0]) > BOOK_STILL + 1e-9 or now - row[2] > BOOK_MAX_AGE_S:
                stood = row[4] = (mid, now)
            row[0] += (1 - math.exp((row[2] - now) / BOOK_TAU_S)) * (mid - row[0])
            if settles and abs(mid - row[0]) > BOOK_BAND and now - stood[1] >= BOOK_STILL_S:
                row[0] = mid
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

    def due(self, slug: str, now: float, dull_s: float = DULL_S) -> Optional[float]:
        """When a ranking should have read it last, the lowest first: always (-1) while it is worth
        following, 0 when never read, None while it is dull (for `dull_s` after a look found nothing)."""
        if slug in self.dull:
            return self.dull[slug] if now - self.dull[slug] >= dull_s else None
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
        return {"rows": {s: list(r) for s, r in list(self.rows.items())}, "dull": dict(self.dull), "decisions": dict(self.decisions),
                "film": dict(self.film), "prints": dict(self.prints)}

    def load(self, was: dict) -> None:
        self.rows = {s: [float(r[0]), float(r[1]), float(r[2]), bool(r[3]), tuple(map(float, r[4])) if len(r) > 4 and r[4] else None]
                     for s, r in (was.get("rows") or {}).items()}
        self.dull = {s: float(t) for s, t in (was.get("dull") or {}).items()}
        self.decisions = {str(b): [str(d) for d in ds] for b, ds in (was.get("decisions") or {}).items()}
        self.film = {str(s): str(f) for s, f in (was.get("film") or {}).items()}
        self.prints = {str(p): [str(d) for d in ds] for p, ds in (was.get("prints") or {}).items()}
