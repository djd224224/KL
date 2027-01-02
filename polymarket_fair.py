"""Fair values for polymarket_imm.py's fair test (`--fair-test`, POLYMARKET_IMM.md).

The October 2026 pilot quoted with no opinion of its own: it joined whatever touch it
found and lost on the fills. Here a market is quoted where something outside Polymarket is
watching it, or where Kalshi's bot quotes without a fair too:

  ski   season-to-date snowfall by resort and date. resort_snow_fair.py's model: its LEVEL is
        Polymarket's own middle at the first dry read, followed over about a day; what moves
        it from there is gauge reports and the forecast. So it catches weather, not a book
        that was wrong all along. Too slow for the quote loop: a child process writes it,
        `polymarket_fair.py ski`.
  twin  the same question listed on Kalshi: the middle of Kalshi's book, while that book is
        tight and has size on both sides (a day's temperature: a wide one's too, `kalshi_mid`).
        Read on a thread: the order books of what the bot
        quotes at every pass, the rest from Kalshi's market list every TWIN_S. Kalshi's stream
        never prices anything: a move there only brings the next pass forward
        (polymarket_feed.KalshiStream). Which markets are the same is written by hand below for the
        events of 2026-12-28; for every later one polymarket_match.py finds it, in a child
        process (`polymarket_fair.py match`), and `use_pairs` takes its answer in. Where Kalshi
        cuts a day's temperature at other degrees, the fair is read off a line through the books
        of its whole event (`_curve_fair`). Season-long sport: polymarket_sports.py. Coins on
        Friday at 5 PM: always 1c or more from Kalshi's middle, and out for the last 12 hours.
  noaa  daily weather Kalshi lists no same bet on: Des Moines's high, the day's strongest gust, and
        whether a day brings 0.1 inch of snow. polymarket_noaa.py's models of NOAA's hourly
        forecast, in a child process, `polymarket_fair.py noaa`.
  yield Treasury yields: does one reach a level in a month or a year, and where is it on a Friday.
        polymarket_yields.py's formula on the live yield the Kalshi bot writes down.
  book  Polymarket's own middle, followed slowly: for the kinds of polymarket_own.py, for a ski
        market the model has no number for, for season-long sport Kalshi lacks, and between
        Kalshi's prices where its book on a vote, a central bank, an award or a season gives no
        fair (`FairBook._own_fair`). Home values: within 15c of polymarket_homes.py's model, whose
        numbers a child process makes, `polymarket_fair.py homes`.

Kalshi's books for six of the ski resorts are too wide for a fair, but we never bid more
than Kalshi sells the same snow for, nor ask less than it buys it for (`snow_limits`). A
day's snow gets no bid over Kalshi's ask on a trace of it (`snow_day_limits`), and a month's
yields are held to Kalshi's ladder the same way (`polymarket_yields.ladder_limits`).

No fair, no quote. A fair also goes away on a clock: `standing_aside` (a data release from
midnight ET of its day, a ski date's last days, an election's last week, a weather day that
has begun, a coin's last hours, a yield's last day, Kalshi's weekly closure; polymarket_own
has its own clock), a game of the league being on (polymarket_sports.Games), snow falling now, data
coming out or a yield at the strike (polymarket_yields.Yields), a Kalshi price that just jumped, a
stop (polymarket_risk.Stops), or a source that stopped refreshing (`max_age`).

The bot asks one question, FairBook.get(slug); FairBook.why(slug) says what is missing.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta, timezone
from statistics import NormalDist
from typing import Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import polymarket_homes as ph
import polymarket_match as mm
import polymarket_own as po
import polymarket_sports as ps
import polymarket_yields as py
from kalshi_ws import rest_book_levels
from replace_retry import replace_retry

ET = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))

SKI_BAND = 0.04          # a book's middle further than this from the fair: nobody quotes it
TWIN_BAND = 0.03
STATE_SLACK = 0.01       # a state winner's quote may sit this far past its fair (0 = never past it)
COIN_SLACK = -0.01       # ... and a coin's stays this far inside it: the coin moves between two reads
COIN_LAST_H = 12.0       # coins are out this long before 5 PM ET of their Friday: a strike then swings on the minute
COIN_ENDS = True         # a coin strike Kalshi does not list is priced off the strikes beside it (`_beside_fair`); FairBook sets it from `ends_off_file`
SKI_S = 20 * 60.0        # the ski child starts this often ...
SKI_KILL_S = 25 * 60.0   # ... and is stopped when it runs this long
SKI_MAX_AGE_S = 50 * 60.0
SKI_DRY_MIN = 60.0       # minutes without snow or rain before a resort comes back
SKI_LAST_DAYS = 3        # days before its date a resort leaves: one storm then decides it
SKI_HOLDS = ("no reading", "no weather report", "snow or rain now", "snow or rain in the last hour",
             "unreadable weather time")          # nobody quotes a resort then, at no price
SKI_RPS = 4              # the child's share of Polymarket's per-address request limit
TWIN_S = 60.0
QUOTED_WAIT_S = 2.0      # a pass waits this long at most for its own read of the markets it quotes
EACH_PASS_OFF = "each_pass_off.txt"      # while this file is in the fair folder, they wait for TWIN_S as well
STREAM_OFF = "kalshi_stream_off.txt"     # ... and this one stops Kalshi's stream from calling a pass early
LIST_LATE_S = 30.0       # Kalshi's market list is up to this far behind its order books
TWIN_MAX_AGE_S = 5 * 60.0
COIN_MAX_AGE_S = 2 * 60.0          # a coin does not wait that long for a Kalshi read that fails
TWIN_MAX_SPREAD = 0.03   # Kalshi's book has to be this tight ...
TWIN_MIN_SIZE = 10.0     # ... with this many contracts on each touch
TEMP_MAX_SPREAD = 0.20   # a day's temperature goes by the middle of a book this wide too (`kalshi_mid`)
LATELY_S = 30 * 60.0     # a ranking still goes by a fair that went missing this long ago at most ...
CLOSURE_S = 135 * 60.0   # ... and, around Kalshi's weekly closure, by one from before it
JUMP = 0.03              # a Kalshi middle that moved this far, and half its book's width, from one read to the next ...
JUMP_S = 80.0            # ... or within this long, however many reads that is ...
JUMP_PAUSE_S = 300.0     # ... leaves its event without a fair this long: news is still landing
WEATHER_H = 7.0          # daily weather is priced from this long before its day: it pays for the last six
CURVE_MAX_SPREAD = 0.05  # every book of a Kalshi event has to be this tight for a line through them:
CURVE_SUM = 0.10         # ... from 6 cents on it was worse than Kalshi's own prices (11/01-12/29)
CURVE_SD = 2.6           # degrees; how fast the line runs out beyond Kalshi's outermost strikes
NOAA_BAND = 0.04
NOAA_S = 20 * 60.0       # the noaa child starts this often; NOAA runs its model every hour
NOAA_KILL_S = 10 * 60.0
NOAA_MAX_AGE_S = 50 * 60.0
LIMIT_S = 5 * 60.0       # Kalshi's snowfall and yield books are read this often ...
LIMIT_MAX_AGE_S = 15 * 60.0        # ... and hold our quotes back this long
HOMES_S = 3600.0         # the homes child starts this often at most, and only when Zillow has posted a new file
HOMES_KILL_S = 20 * 60.0
MATCH_S = 2 * 3600.0     # new events are looked for this often ...
MATCH_NEW_S = 30 * 60.0  # ... and at the earliest this long after the last start, when a market is new
MATCH_KILL_S = 30 * 60.0
MATCH_RPS = 2
BOARD_KILL_S = 20 * 60.0
BOARD_RPS = 2            # polymarket_board.py: what the bot does not quote, for the page
BOARD_OFF = "board_off.txt"    # while this file is in the fair folder, that is not read
TICKERS_A_READ = 100     # Kalshi markets in one read, for the pairs


@dataclass(frozen=True)
class Fair:
    p: float             # P(YES), dollars
    band: float          # how far the book's middle may sit from p
    source: str          # "ski" | "twin" | "noaa" | "yield" | "book"
    event: str           # the resort-date, or Kalshi's event
    ts: float            # when the source read it
    slack: float = 0.0   # how far past p a side may sit: a bid above it, an ask below it (< 0: it stays that far away)
    ticker: str = ""     # Kalshi's market ("" = none; all of its event's, comma by comma, with `mids`)
    max_bid: Optional[float] = None    # Kalshi sells the same thing here: never bid more
    min_ask: Optional[float] = None    # Kalshi buys it here: never ask less
    mids: tuple = ()     # the middles of `ticker`'s books, when p is off the line through them
    width: float = 0.0   # Kalshi's ask less its bid, the widest of several

    def edge(self, side: str) -> float:
        """The furthest this side may sit, dollars."""
        if side == "bid":
            return min(self.p + self.slack, 1.0 if self.max_bid is None else self.max_bid)
        return max(self.p - self.slack, 0.0 if self.min_ask is None else self.min_ask)

    @property
    def one_way(self) -> str:
        """The only side ("bid" | "ask") that may rest where Kalshi's book sets a limit one way and
        no middle (`_end_fair`: a coin strike past the end of its ladder, as a rule); "" everywhere
        else. Such a market's book needs no other side, and its middle may be anywhere."""
        if self.source != "twin":
            return ""
        return "bid" if self.min_ask is not None and self.min_ask >= 1.0 else \
            "ask" if self.max_bid is not None and self.max_bid <= 0.0 else ""


# ---------------------------------------------------------------------------
# What a slug is (pure)
# ---------------------------------------------------------------------------

_SKI_RE = re.compile(r"^skistc-(.+)-(\d{4}-\d\d-\d\d)-(\d+)in$")
_DATE_RE = re.compile(r"-(\d{4}-\d\d-\d\d)(?:-|$)")
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

# Polymarket's slug -> Kalshi's event, matched there by the person's name
_BY_NAME = (
    (re.compile(r"^enwc-uspres-nom-dem-2028-"), "KXPRESNOMD-28"),
    (re.compile(r"^enwc-uspres-nom-rep-2028-"), "KXPRESNOMR-28"),
    (re.compile(r"^ewc-usp-2028-11-07-"), "KXPRESPERSON-28"),
    (re.compile(r"^ewc-pres-fra-2027-04-11-"), "KXFRENCHPRES-27"),
    (re.compile(r"^pvwc-uspp-sc-2028-\d\d-\d\d-dem-"), "KXDPRESPRIMARY-28SC"),
    (re.compile(r"^pvwc-uspp-sc-2028-\d\d-\d\d-rep-"), "KXRPRESPRIMARY-28SC"),
    (re.compile(r"^pvwc-uspp-ia-2028-\d\d-\d\d-rep-"), "KXRPRESPRIMARY-28IA"),
    (re.compile(r"^pvwc-uspp-nv-2028-\d\d-\d\d-dem-"), "KXDPRESPRIMARY-28NV"),
)
_PARTY_RE = re.compile(r"^ewc-usp-party-2028-11-07-(dem|rep)$")
_STATE_RE = re.compile(r"^pvwc-usp-([a-z]{2})-2028-11-07-(dem|rep)$")
_BY_SERIES = ("KXPRESSTATE",)      # one read for the whole series: 50 events of two markets
_FOMC_RE = re.compile(r"^rdc-usfed-fomc-(\d{4})-(\d\d)-\d\d-(cut25|cut50|hike25|hike50|nochng)$")
_FOMC_SUFFIX = {"cut25": "C25", "cut50": "C26", "hike25": "H25", "hike50": "H26", "nochng": "H0"}
_CPI_RE = re.compile(r"^cpic-(uscpi|uscpicore)-([a-z]{3})-(mom|yoy)-(\d{4})-(\d\d)-\d\d-gt(.+)pct$")
_CPI_SERIES = {("uscpi", "mom"): "KXCPI", ("uscpi", "yoy"): "KXCPIYOY",
               ("uscpicore", "mom"): "KXCPICORE", ("uscpicore", "yoy"): "KXCPICOREYOY"}
_GDP_RE = re.compile(r"^gdpc-us-saa-q[1-4]-(\d{4})-(\d\d)-(\d\d)-gt(.+)$")
_US_DATA_RE = re.compile(r"^(rdc-usfed|cpic-us|gdpc-us|nfpc-us|urc-us)")      # with those found by polymarket_match.py
# Daily temperature: city and high/low -> Kalshi's series, and the hours its standard time is behind
# UTC. Kalshi's number was the NWS daily report's, which Polymarket pays on, on 528 of 528 city-days
# (11/01-12/30).
_TEMP_RE = re.compile(r"^tc-temp-([a-z]+)-(\d{4}-\d\d-\d\d)-(?:gte(\d+))?(?:lt(\d+))?f$")
_TEMPS = {"nychigh": ("KXHIGHNY", 5), "phlhigh": ("KXHIGHPHIL", 5), "atlhigh": ("KXHIGHTATL", 5),
          "miahigh": ("KXHIGHMIA", 5), "mdwhigh": ("KXHIGHCHI", 6), "aushigh": ("KXHIGHAUS", 6),
          "laxhigh": ("KXHIGHLAX", 8), "seahigh": ("KXHIGHTSEA", 8), "sfohigh": ("KXHIGHTSFO", 8),
          "nyclow": ("KXLOWTNYC", 5), "mdwlow": ("KXLOWTCHI", 6), "auslow": ("KXLOWTAUS", 6)}
# Daily rain: station -> Kalshi's city, at the same station; 0.01 inch or more on both, and the same
# answer on 345 of 345 city-days. Polymarket starts every city's day at midnight Eastern.
_RAIN_RE = re.compile(r"^raincli-rain-daily-(\d{4}-\d\d-\d\d)-([a-z]+)$")
_RAINS = {"kdjt": "WPB", "klax": "LAX", "ksea": "SEA", "kaus": "AUS", "kdfw": "DAL", "ksfo": "SFO",
          "kmia": "MIA", "khou": "HOU"}
# Daily weather Kalshi lists no same bet on: the airport, and the hours its standard time is behind UTC.
_NOAA_TEMPS = {"dsmhigh": ("KDSM", 6)}
_GUST_RE = re.compile(r"^windcli-wind-daily-([a-z]{4})-(\d{4}-\d\d-\d\d)-(?:lte(\d+)|gte(\d+)|(\d+)to(\d+))$")
_GUSTS = {"klga": 5, "kmdw": 6, "ksea": 8}
_SNOW_DAY_RE = re.compile(r"^snowcli-snow-daily-(\d{4}-\d\d-\d\d)-([a-z]{4})$")     # 0.1 inch or more
_SNOW_DAYS = ("kbtv", "kbuf", "kcle", "kdca", "kdtw", "kmke", "kmsp", "knyc", "kord", "kphl", "kpit", "kslc", "ksyr")
# A coin's price on Friday at 5 PM ET: both sites pay on the average of the same index's last 60 seconds (rules
# read 2026-12-31). Kalshi's series, and how far under a round strike it writes its own. Left out: Ether,
# whose strikes Kalshi has elsewhere, XRP's ranges, which it cuts narrower, and what it lists nothing for.
_COIN_RE = re.compile(r"^cpc(?:sol|xrp)?-(btc|sol|xrp)-(above|range)-wk-(\d{4}-\d\d-\d\d)-(?:(above|below)-)?(\d+)(?:p(\d+))?$")
_COINS = {("btc", "above"): ("KXBTCD", 0.0101), ("btc", "range"): ("KXBTC", 0.0101), ("sol", "above"): ("KXSOLD", 0.00011),
          ("sol", "range"): ("KXSOLE", 0.0101), ("xrp", "above"): ("KXXRPD", 0.00011)}
_JOBS_RE = re.compile(r"^nfpc-usnfp-sa-([a-z]+)-(\d{4})-(\d\d)-\d\d-gt(neg)?(\d+)(k?)$")


@dataclass(frozen=True)
class Twin:
    event: str           # Kalshi's event ticker, or with "noaa" the start its slugs share
    how: str             # "name" | "strike" | "ticker" | "bucket" | "coin" | "noaa" (nothing on Kalshi)
    key: object          # None (use the title) | the strike | the market's ticker suffix | (from, to) degrees
                         # | (above or range, its price, how far off Kalshi writes it), None past the last
                         # strike | what polymarket_noaa.chance takes


def _num(text: str) -> Optional[float]:
    """'0pt1' -> 0.1, 'neg0pt1' -> -0.1."""
    neg = text.startswith("neg")
    try:
        v = float((text[3:] if neg else text).replace("pt", "."))
    except ValueError:
        return None
    return -v if neg else v


def _ref_month(mon: str, year: str, month: str) -> Optional[str]:
    """The data month's 'YYMON', from its name and the release's year and month:
    December's number comes out in January of the next year."""
    m3 = mon[:3].upper()
    if m3 not in _MONTHS:
        return None
    y = int(year) - (1 if _MONTHS.index(m3) + 1 > int(month) else 0)
    return f"{y % 100:02d}{m3}"


_PAIRS: Dict[str, dict] = {}       # slug -> polymarket_match's pair; swapped whole, never changed
_SIBLINGS: Dict[str, str] = {}     # slug -> question of the same events' markets without one


def use_pairs(pairs: Dict[str, dict], others: Dict[str, str]) -> None:
    """Take polymarket_match's markets in, beside the rules below. A rule written by hand wins."""
    global _PAIRS, _SIBLINGS
    _PAIRS, _SIBLINGS = {s: p for s, p in pairs.items() if not _ruled(s)}, dict(others)


def load_pairs(root: str) -> dict:
    """The file of the fair folder `root`, taken in; {} and nothing changed when it can't be read."""
    obj = read_json(os.path.join(root, "pairs.json"))
    if obj:
        use_pairs(obj.get("pairs") or {}, obj.get("others") or {})
    return obj


def siblings() -> Dict[str, str]:
    """Markets that get no fair but share an event's reward pool with some that do: they
    have to be counted when it is split."""
    return _SIBLINGS


def twin_of(slug: str) -> Optional[Twin]:
    """What prices this market: the Kalshi market asking the same question, or NOAA; or None."""
    p = _PAIRS.get(slug)
    return Twin(p["event"], "ticker", p["ticker"][len(p["event"]) + 1:]) if p else _by_hand(slug)


def weather(slug: str) -> Optional[Tuple[Twin, datetime]]:
    """A daily temperature, rain, wind or snow market: what prices it, and when its day starts.
    Every market of such an event answers, a rain city Kalshi lacks too: it still takes its part
    of the pool."""
    m, series = _TEMP_RE.match(slug), ""
    if m and (m[3] or m[4]):
        day, low, high = m[2], *(int(x) if x else None for x in (m[3], m[4]))
        if m[1] in _TEMPS:
            (series, behind), how, key = _TEMPS[m[1]], "bucket", (low, high)
        elif m[1] in _NOAA_TEMPS:
            station, behind = _NOAA_TEMPS[m[1]]
            how, key = "noaa", (station, "high", low, high if low is not None else high - 1)
        else:
            return None
    elif m := _RAIN_RE.match(slug):
        series, behind, day, how, key = "KXRAIN", 5, m[1], "ticker", _RAINS.get(m[2], m[2].upper())
    elif (m := _GUST_RE.match(slug)) and m[1] in _GUSTS:
        low, high = (int(x) if x else None for x in (m[4] or m[5], m[3] or m[6]))
        behind, day, how, key = _GUSTS[m[1]], m[2], "noaa", (m[1].upper(), "gust", low, high)
    elif (m := _SNOW_DAY_RE.match(slug)) and m[2] in _SNOW_DAYS:       # midnight Eastern in every city, like rain
        behind, day, how, key = 5, m[1], "noaa", (m[2].upper(), "snow", None, None)
    else:
        return None
    try:
        start = datetime.fromisoformat(day).replace(tzinfo=timezone.utc) + timedelta(hours=behind)
    except ValueError:
        return None
    event = f"{series}-{start:%y%b%d}".upper() if series else slug if key[1] == "snow" else slug.rsplit("-", 1)[0]
    return Twin(event, how, key), start


def weather_paying(slugs, now: datetime) -> frozenset:
    """The starts of the days whose weather pays now."""
    starts = {w[1] for w in map(weather, slugs) if w}
    return frozenset(t for t in starts if timedelta(0) < t - now <= timedelta(hours=6))


def _coin(slug: str) -> Optional[Twin]:
    """A coin's price on Friday at 5 PM ET. Every market of such a ladder answers, those Kalshi
    lacks too (the two ends, the strikes far out): each takes its part of the pool."""
    m = _COIN_RE.match(slug)
    if not m or (m[1], m[2]) not in _COINS:
        return None
    (series, off), (y, mon, d) = _COINS[m[1], m[2]], m[3].split("-")
    return Twin(f"{series}-{y[2:]}{_MONTHS[int(mon) - 1]}{d}17", "coin",
                None if m[4] else (m[2], float(f"{m[5]}.{m[6] or 0}"), off))


def _by_hand(slug: str) -> Optional[Twin]:
    """Checked by hand on 2026-12-28: same source, same release or office, strictly 'above'
    on both sides. 2028 states on 12-29: Polymarket pays the statewide vote, Kalshi the most
    electoral votes in the state, Maine's and Nebraska's districts included."""
    if slug in po.BY_WORD:                       # Kalshi's event has no such market: Polymarket's own price
        return None
    for rx, event in _BY_NAME:
        if rx.match(slug):
            return Twin(event, "name", None)
    m = _PARTY_RE.match(slug)
    if m:
        return Twin("KXPRESPARTY-2028", "ticker", "D" if m[1] == "dem" else "R")
    m = _STATE_RE.match(slug)
    if m:
        return Twin(f"KXPRESSTATE-{m[1].upper()}-28", "ticker", "D" if m[2] == "dem" else "R")
    m = _FOMC_RE.match(slug)
    if m:
        return Twin(f"KXFEDDECISION-{m[1][2:]}{_MONTHS[int(m[2]) - 1]}", "ticker", _FOMC_SUFFIX[m[3]])
    m = _CPI_RE.match(slug)
    if m:
        ref, x = _ref_month(m[2], m[4], m[5]), _num(m[6])
        return Twin(f"{_CPI_SERIES[m[1], m[3]]}-{ref}", "strike", x) if ref and x is not None else None
    m = _GDP_RE.match(slug)
    if m:
        x = _num(m[4])
        ev = f"KXGDP-{m[1][2:]}{_MONTHS[int(m[2]) - 1]}{m[3]}"
        return Twin(ev, "strike", x) if x is not None else None
    m = _JOBS_RE.match(slug)
    if m:
        ref = _ref_month(m[1], m[2], m[3])
        x = float(m[5]) * (1000.0 if m[6] else 1.0) * (-1.0 if m[4] else 1.0)
        return Twin(f"KXPAYROLLS-{ref}", "strike", x) if ref else None
    b = ps.bet(slug)
    if b:
        return Twin(b.kalshi, b.how, b.key)
    w = weather(slug)
    return w[0] if w else _coin(slug)


def _ruled(slug: str) -> bool:
    """A kind with a rule of its own, which polymarket_match leaves alone."""
    return bool(_SKI_RE.match(slug) or py.bet(slug) or ph.bet(slug) or _by_hand(slug) or slug in po.BY_WORD or slug in po.NAMED)


def covers(slug: str) -> Optional[str]:
    """Which source could price this market: 'ski', 'twin', 'noaa', 'yield', 'book' (Polymarket's own
    price is all there is) or None."""
    if _SKI_RE.match(slug):
        return "ski"
    if py.bet(slug):
        return "yield"
    tw = twin_of(slug)
    if tw is None:
        return "book" if (slug not in _SIBLINGS or slug in po.NAMED) and po.family(slug) else None
    return "noaa" if tw.how == "noaa" else "twin"


def _own(slug: str) -> str:
    """polymarket_own.family of a market nothing outside prices. An event Kalshi has too is priced
    there: what it lacks of it stays without a price."""
    return po.family(slug) if covers(slug) == "book" else ""


def family(slug: str) -> str:
    if _SKI_RE.match(slug):
        return "ski"
    if slug in _PAIRS:
        return "auto"
    if po.figure(slug):                          # Canada's GDP is no U.S. release, and rests no buffer
        return "figures"
    if re.match(r"^(rdc|cpic|gdpc|nfpc)-", slug):
        return "macro"
    if _STATE_RE.match(slug):
        return "states"
    if weather(slug):
        return "weather"
    if ps.bet(slug):
        return "sports"
    if _coin(slug):
        return "crypto"
    if py.bet(slug):
        return "yields"
    return "elections" if twin_of(slug) else _own(slug) or "other"


def election(slug: str) -> bool:
    """A vote: a rule of ours above, or a pair whose Kalshi event is in its Elections category."""
    kind = family(slug)
    return kind in ("states", "elections") or (kind == "auto" and _PAIRS[slug].get("cat") == "Elections")


def _follows_twin(slug: str) -> bool:
    """The markets Kalshi lists too that Kalshi's bot would also quote without a fair: votes,
    central banks, awards and season-long sport. A running mate too since 2027-01-01 (Jack, of the
    ones whose Kalshi book is thin or one-sided: "Ok if no usable kalshi price, use polymarkets
    book, as long as there are the same risk controls that kalshi says"): like the rest it is
    then on Polymarket's own price inside Kalshi's bid and ask (`_stands_in`), never without a
    Kalshi market; FairBook's `vp_off_file` puts them back."""
    return slug.startswith(("rdc-", "tac-")) or election(slug) or bool(ps.bet(slug))


def size_kind(slug: str) -> str:
    """Which of Config.sizes a market rests: a vote, an award, snow, a coin, or U.S. data (jobs, CPI,
    GDP and the Fed; not the other central banks). '' = the size of everything else."""
    if election(slug):
        return "election"
    if slug.startswith("tac-"):                  # Oscars, Globes, Critics Choice, Grammys: winners, nominees
        return "awards"
    return family(slug) if family(slug) in ("ski", "crypto") else "us_data" if _US_DATA_RE.match(slug) else ""


def size_name(slug: str) -> str:
    """A finer name than `size_kind` for Config.sizes alone (the price band goes by `size_kind`): an
    election polymarket_match paired with Kalshi's (governors, Senate, mayors, abroad), a central
    bank that is not the Fed, season-long sport. '' = no size of its own."""
    if ps.bet(slug):
        return "sports"
    if slug.startswith("rdc-"):
        return "" if _US_DATA_RE.match(slug) else "central_bank"
    return "election_other" if slug in _PAIRS and _PAIRS[slug].get("cat") == "Elections" and family(slug) == "auto" else ""


def event_of(slug: str) -> str:
    """The event a market belongs to: the resort-date, or Kalshi's event. Kalshi has a day's
    rain in one event, but each city's is its own: rain in one is no news of another. So is an
    NHL player's season."""
    m = _SKI_RE.match(slug)
    if m:
        return f"skistc-{m[1]}-{m[2]}"
    tw = twin_of(slug)
    if _RAIN_RE.match(slug):
        return f"{tw.event}-{tw.key}"
    if b := ps.bet(slug):
        return b.event
    if py.bet(slug):
        return py.event_of(slug)
    return tw.event if tw else po.event_of(slug) if _own(slug) else slug


def exclusive(slug: str) -> bool:
    """One winner in its event (people, parties, Fed moves). The others are ladders: every
    strike goes up together."""
    if slug in _PAIRS:
        return _PAIRS[slug]["me"]
    tw = twin_of(slug)
    if tw and tw.how == "coin":
        return "-range-wk-" in slug
    return tw.how != "strike" and not ps.bet(slug) if tw else bool(_own(slug)) and po.exclusive(slug)


def direction(slug: str) -> int:
    """Which way YES leans in the bet its group shares: Democratic +1 / Republican -1, a
    hike +1 / a cut -1 / no change 0, any strike or name +1."""
    if slug in _PAIRS:
        return _PAIRS[slug]["dir"]
    if _PARTY_RE.match(slug) or _STATE_RE.match(slug):
        return 1 if slug.endswith("-dem") else -1
    m = _FOMC_RE.match(slug)
    if m:
        return {"c": -1, "h": 1, "n": 0}[m[3][0]]
    if py.bet(slug):
        return py.direction(slug)
    return po.direction(slug) if _own(slug) else 1


def norm_name(name: str) -> str:
    """'Donald J. Trump Jr.' and 'Donald Trump Jr' are one name, 'Donald Trump' another."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", re.sub(r"[.'`]", "", s))
    return " ".join(t for i, t in enumerate(s.split()) if i == 0 or len(t) > 1)


_REGION = {**dict.fromkeys(("killington", "loon", "mount-snow", "okemo", "stowe", "stratton",
                            "sugarbush"), "east"),
           **dict.fromkeys(("heavenly", "northstar", "palisades-tahoe"), "tahoe"),
           # daily snowfall at their gauges, Dec-Mar 2010-26: 0.19-0.36 between Utah and
           # Colorado, against 0.46-0.71 inside Colorado and 0.79 inside Utah
           **dict.fromkeys(("deer-valley", "park-city", "snowbird"), "utah"),
           **dict.fromkeys(("beaver-creek", "breckenridge", "steamboat", "vail"), "colorado")}


COINS_TOGETHER = False     # one limit over every coin of a week, as before 2027-01-01: FairBook sets it from `coins_off_file`


def _coins_together(on: bool) -> bool:
    global COINS_TOGETHER
    COINS_TOGETHER = bool(on)
    return COINS_TOGETHER


def groups(slug: str, title: str = "") -> List[str]:
    """The bets this market shares with others, as 'kind:which' (Config.group_caps limits
    the dollars in each): one storm, one resort, one person, one data release, one
    evening's forecasts, one coin's week, all Treasury yields, one national
    swing between the parties."""
    m = _SKI_RE.match(slug)
    if m:
        return [f"resort:{m[1]}", f"region:{_REGION.get(m[1], 'other')}"]
    if slug in _PAIRS:
        return list(_PAIRS[slug]["bets"])
    fam = family(slug)
    if fam == "macro":
        d = _DATE_RE.search(slug)
        return [f"release:{d[1] if d else slug}"]
    if fam == "weather":
        return [f"weather:{_DATE_RE.search(slug)[1]}"]
    if fam == "crypto":                  # each coin by itself since 2027-01-01 (Jack, of the week's limit: "on each crypto coin")
        m = _COIN_RE.match(slug)
        return [f"coin:{m[3]}" if COINS_TOGETHER else f"coin:{m[1]}:{m[3]}"]
    if fam == "yields":
        return ["release:yields"]
    if fam == "states" or _PARTY_RE.match(slug):
        return ["party:2028"]            # both sides of it: Democratic up is Republican down
    if fam == "sports":                  # a player's goals and points; the end of the lockout
        return [f"person:{norm_name(title) or slug}" if ps.bet(slug).league == "NHL" else "release:mlb-2027"]
    if fam == "politicians" or (fam == "elections" and not (_own(slug) and slug.endswith(("-dem", "-rep")))):      # a party is no person
        return [f"person:{norm_name(title) or slug}"]
    return po.groups(slug)


CLOSED, JUMPED, STALE = "Kalshi's weekly closure", "Kalshi's price just jumped", "twin source is stale"
ONE_SIDED, WIDE, THIN = "Kalshi: one-sided book", "Kalshi: wide book", "Kalshi: thin book"
NO_MATCH = "no match in "


def kalshi_closed(now: datetime) -> bool:
    """Kalshi's weekly maintenance, Thursdays 03:00-05:00 ET, with a margin: its books stand
    still while the world does not."""
    t = now.astimezone(ET)
    return t.weekday() == 3 and (2, 55) <= (t.hour, t.minute) < (5, 10)


def standing_aside(slug: str, now: datetime) -> Optional[str]:
    """The clock's reasons not to quote."""
    today = now.astimezone(ET).date()
    m = _SKI_RE.match(slug)
    if m:
        left = (date.fromisoformat(m[2]) - today).days
        return f"{max(left, 0)} days to its date" if left < SKI_LAST_DAYS else None
    p = _PAIRS.get(slug)
    if p:
        return p.get("off") or mm.dark_now(p["dark"], today) or (CLOSED if kalshi_closed(now) else None)
    if b := ps.bet(slug):
        return ps.past(b, today) or (CLOSED if kalshi_closed(now) else None)
    if b := py.bet(slug):                        # no weekly closure: Kalshi's books are not its fair
        return py.aside(b, now)
    if _coin(slug):
        end = datetime.fromisoformat(_DATE_RE.search(slug)[1] + "T17:00").replace(tzinfo=ET)
        return f"its last {COIN_LAST_H:.0f} hours" if end - now <= timedelta(hours=COIN_LAST_H) else CLOSED if kalshi_closed(now) else None
    w = weather(slug)
    if w and now >= w[1]:
        return "its day has begun"
    if w and w[1] - now > timedelta(hours=WEATHER_H):
        return "pays only in the six hours before its day"
    d = _DATE_RE.search(slug) if not w else None
    if d and today >= date.fromisoformat(d[1]):
        return "its release or vote is today" if today.isoformat() == d[1] else "its date has passed"
    if d and family(slug) != "macro" and (date.fromisoformat(d[1]) - today).days <= po.ELECTION_LAST_DAYS:
        return "its vote is this week"
    return CLOSED if kalshi_closed(now) else None


# ---------------------------------------------------------------------------
# Twins: Kalshi's book for the same question
# ---------------------------------------------------------------------------

def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _quote(m: dict) -> Tuple[float, float]:
    """A Kalshi market's bid and ask; 0 and 1 where there is none."""
    return _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars")) or 1.0


def kalshi_mid(m: dict, wide: bool = False) -> Tuple[Optional[float], str]:
    """(the middle of a Kalshi market's book, '') or (None, why it can't be used).
    `wide`: a day's temperature. At every width up to TEMP_MAX_SPREAD the middle of its evening
    book missed by less than the Kalshi weather bot's model did (May to November) and than NOAA's
    blend (November and December, lows too), and no mix with either was reliably better. A range
    nobody bids for, offered at a few cents, came true less than 1 time in 150."""
    if m.get("status") != "active":
        return None, f"Kalshi: {m.get('status')}"
    bid, ask = _quote(m)
    both = 0 < bid and ask < 1
    if bid >= ask or not (both or (wide and ask - bid <= TWIN_MAX_SPREAD + 1e-9)):
        return None, ONE_SIDED
    if ask - bid > (TEMP_MAX_SPREAD if wide else TWIN_MAX_SPREAD) + 1e-9:
        return None, WIDE
    sizes = [_f(m.get(f"yes_{side}_size_fp")) for side, px in (("bid", bid), ("ask", ask)) if 0 < px < 1]
    if min(sizes) < TWIN_MIN_SIZE:
        return None, THIN
    return (bid + ask) / 2, ""


def touch(yes: Dict[float, float], no: Dict[float, float], least: float = 0.0) -> dict:
    """The best prices of a Kalshi order book (its YES and NO bids, {price: contracts}), as the
    market list has them; of the levels with at least `least` contracts."""
    y, n = (max((p for p, q in side.items() if q >= least), default=0.0) for side in (yes, no))
    return {"yes_bid_dollars": y, "yes_ask_dollars": round(1 - n, 4) if n else 0.0,
            "yes_bid_size_fp": yes.get(y, 0.0), "yes_ask_size_fp": no.get(n, 0.0)}


def _bucket(m: dict) -> Optional[tuple]:
    """A Kalshi temperature market in the words of Polymarket's slugs (from, to), whole degrees:
    "above 49" is from 50, "below 42" is to 42, and "42 to 43" has both its numbers in it on both."""
    low, high = m.get("floor_strike"), m.get("cap_strike")
    return {"between": (low, high), "greater": (None if low is None else low + 1, None),
            "less": (None, high)}.get(m.get("strike_type"))


def _between(m: dict) -> tuple:
    """(Kalshi's ask, its bid, its ticker) of a market whose book is no fair, None for a side without one."""
    bid, ask = _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars"))
    return ask if 0 < ask < 1 else None, bid if 0 < bid < 1 else None, m.get("ticker") or ""


def _same_coin(key: Optional[tuple], title: str, m: dict) -> bool:
    """Kalshi writes "$50,000 or above" as above 49,999.99. A range is the same when both its ends
    are; the upper one stands in Polymarket's title alone ("$50,000 to $50,499.99")."""
    kind, x, off = key or ("", 0.0, 0.0)
    low, high = m.get("floor_strike"), m.get("cap_strike")
    if kind == "above":
        return m.get("strike_type") == "greater" and low is not None and 0 < x - _f(low) <= off
    return kind == "range" and m.get("strike_type") == "between" and None not in (low, high) \
        and abs(_f(low) - x) < 1e-6 and abs(_f(high) - _f(title.rsplit("$", 1)[-1].replace(",", ""))) <= off


def _coin_ends(on: bool) -> bool:
    global COIN_ENDS
    COIN_ENDS = bool(on)
    return COIN_ENDS


def _coin_way(slug: str, m: dict, title: str = "") -> str:
    """The one side a coin strike may rest going by a Kalshi market `m` that is not the same
    strike. "bid" where ours is the likelier of the two ("$28,000 or above" against Kalshi's lowest,
    above $36,499.99): it is worth at least what Kalshi's bidders pay for the less likely one. "ask"
    where ours is a part of Kalshi's (a higher "or above"; a range, or one of Polymarket's two ends,
    inside the "below" or the "above" that ends Kalshi's ranges): worth at most Kalshi's ask. "" =
    the same strike, or `m` says nothing of it. Without the `title` a range is taken to end where
    Kalshi's ranges do (`twin_fairs` chose `m` with it)."""
    c = _COIN_RE.match(slug)
    if not c or (c[1], c[2]) not in _COINS:
        return ""
    x, off = float(f"{c[5]}.{c[6] or 0}"), _COINS[c[1], c[2]][1]
    kind, low, high = m.get("strike_type"), m.get("floor_strike"), m.get("cap_strike")
    if c[2] == "above":
        if kind != "greater" or low is None:
            return ""
        return "bid" if x <= _f(low) + 1e-9 else "ask" if x - _f(low) > off + 1e-9 else ""
    if kind == "less" and high is not None and c[4] != "above":
        top = x if c[4] or not title else _f(title.rsplit("$", 1)[-1].replace(",", ""))
        return "ask" if x < _f(high) and x <= top <= _f(high) + 1e-9 else ""
    if kind == "greater" and low is not None and c[4] != "below":
        return "ask" if x > _f(low) + 1e-9 else ""
    return ""


def _coin_beside(slug: str, title: str, markets: List[dict]) -> List[dict]:
    """Kalshi's markets nearest a coin strike it does not list: the one at the end of its ladder for
    a strike past it, the likelier and the less likely one for a strike between two; [] = none."""
    x = float(".".join(g or "0" for g in _COIN_RE.match(slug).group(5, 6)))
    at = lambda m: abs(_f(m.get("cap_strike") if m.get("floor_strike") is None else m.get("floor_strike")) - x)
    near: Dict[str, dict] = {}
    for m in markets:
        way = _coin_way(slug, m, title)
        if way and (way not in near or at(m) < at(near[way])):
            near[way] = m
    return [near[way] for way in ("ask", "bid") if way in near]


def _beside_fair(slug: str, event: str, ms: List[dict], now_ts: float) -> Tuple[Optional[Fair], str]:
    """The fair of a coin strike Kalshi does not list, off the strikes beside it (`_coin_beside`).
    Past the end of Kalshi's ladder: the limit that end sets it (`_end_fair`). Between two strikes
    whose books are fairs: on the straight line between their middles, like any other coin. Where
    only one of the two has a price on the side that limits ours, that limit alone."""
    by = {way: m for m in ms if (way := _coin_way(slug, m))}
    if len(by) == 2 and None not in (p := [kalshi_mid(by[way])[0] for way in ("ask", "bid")]):
        x = float(".".join(g or "0" for g in _COIN_RE.match(slug).group(5, 6)))
        x0, x1 = (_f(by[way].get("floor_strike")) for way in ("ask", "bid"))
        quotes = [_quote(by[way]) for way in ("ask", "bid")]
        return Fair(p[0] + (p[1] - p[0]) * (x - x0) / (x1 - x0), TWIN_BAND, "twin", event, now_ts, COIN_SLACK,
                    ",".join(by[way].get("ticker") or "" for way in ("ask", "bid")), mids=tuple(p),
                    width=round(max(ask - bid for bid, ask in quotes), 4)), ""
    ends = [(fair, why) for way, m in by.items() for fair, why in [_end_fair(event, m, now_ts, way)]]
    got = [fair for fair, _ in ends if fair]
    if len(got) == 1:
        return got[0], ""
    return None, "Kalshi: no tight book beside its strike" if got else ends[0][1] if ends else NO_MATCH + event


def _end_fair(event: str, m: dict, now_ts: float, way: str) -> Tuple[Optional[Fair], str]:
    """The limit Kalshi's market `m` sets a coin strike past the end of its ladder (`_coin_way`):
    `m`'s bid from below, or its ask from above, with TWIN_MIN_SIZE contracts there. A limit one
    way and no middle: only that side rests (`Fair.one_way`), COIN_SLACK inside it."""
    if m.get("status") != "active":
        return None, f"Kalshi: {m.get('status')}"
    bid, ask = _quote(m)
    px, size = (bid, m.get("yes_bid_size_fp")) if way == "bid" else (ask, m.get("yes_ask_size_fp"))
    if not 0 < px < 1 or _f(size) < TWIN_MIN_SIZE:
        return None, f"Kalshi: no {'bid' if way == 'bid' else 'offer'} at the end of its ladder"
    return Fair(px, TWIN_BAND, "twin", event, now_ts, COIN_SLACK, m.get("ticker") or "",
                max_bid=None if way == "bid" else 0.0, min_ask=1.0 if way == "bid" else None,
                width=round(ask - bid, 4) if 0 < bid < ask < 1 else 0.0), ""


def find_twin(twin: Twin, title: str, markets: List[dict]) -> Optional[dict]:
    """The one market in Kalshi's event that matches; two matches are no match."""
    if twin.how == "ticker":
        hits = [m for m in markets if m.get("ticker") == f"{twin.event}-{twin.key}"]
    elif twin.how == "strike":
        hits = [m for m in markets if m.get("strike_type") == "greater" and m.get("floor_strike") is not None
                and abs(_f(m["floor_strike"]) - float(twin.key)) < 1e-6]
    elif twin.how == "bucket":
        hits = [m for m in markets if _bucket(m) == twin.key]
    elif twin.how == "coin":
        hits = [m for m in markets if _same_coin(twin.key, title, m)]
    else:
        want = norm_name(title)
        hits = [m for m in markets if want and norm_name(m.get("yes_sub_title") or "") == want]
    return hits[0] if len(hits) == 1 else None


def _twin_fair(slug: str, event: str, m: dict, now_ts: float, wide: bool = False) -> Tuple[Optional[Fair], str]:
    """(the fair Kalshi's market `m` gives, '') or (None, why it gives none)."""
    p, reason = kalshi_mid(m, wide and bool(_TEMP_RE.match(slug)))
    if p is None:
        return None, reason
    bid, ask = _quote(m)
    return Fair(p, TWIN_BAND, "twin", event, now_ts, {"states": STATE_SLACK, "crypto": COIN_SLACK}.get(family(slug), 0.0),
                m.get("ticker") or "", width=round(ask - bid, 4)), ""


def _curve_fair(slug: str, event: str, markets: List[dict], now_ts: float, wide: bool = False) -> Tuple[Optional[Fair], str]:
    """The fair of degrees Kalshi's event cuts elsewhere. The chance of "up to a degree" is known
    at Kalshi's strikes, the sum of the middles below; between two of them it is a straight line
    in normal scores, and beyond the last a normal tail. Twelve touches are seldom all 10 deep, so
    `markets` come with those of the levels that are. `wide`: off books to TEMP_MAX_SPREAD too;
    there the line missed by a third less than NOAA's blend did at the same degrees."""
    rows = sorted(((b, m) for m in markets if (b := _bucket(m))), key=lambda x: (x[0][0] is not None, x[0][0] or 0))
    tops = [b[1] - (i == 0) for i, (b, _) in enumerate(rows[:-1]) if b[1] is not None]
    if len(tops) < 2 or len(rows) != len(markets) or [b[0] for b, _ in rows] != [None] + [t + 1 for t in tops] \
            or rows[-1][0][1] is not None:
        return None, f"no match in {event}"      # not a whole event, each degree in it once
    mids, width = [], 0.0
    for _, m in rows:
        bid, ask = _quote(m)
        if m.get("status") != "active":
            return None, f"Kalshi: {m.get('status')}"
        if ask - bid > (TEMP_MAX_SPREAD if wide else CURVE_MAX_SPREAD) + 1e-9:
            return None, "Kalshi: wide book in its event"
        mids.append((bid + ask) / 2)
        width = max(width, ask - bid)
    if abs(sum(mids) - 1) > CURVE_SUM + 1e-9:
        return None, "Kalshi: its event does not add up"
    n, points, below = NormalDist(), [], 0.0
    for top, mid in zip(tops, mids):
        below += mid / sum(mids)
        if 0.01 < below < 0.99:
            points.append((top + 0.5, n.inv_cdf(below)))
    if len(points) < 2:                          # where the day ends up is known, how it spreads inside is not
        return None, "Kalshi: one range is all but certain"

    def up_to(x: float) -> float:
        i = next((i for i, p in enumerate(points) if x <= p[0]), len(points))
        if i in (0, len(points)):
            x0, z0 = points[0 if i == 0 else -1]
            return n.cdf(z0 + (x - x0) / CURVE_SD)
        (x0, z0), (x1, z1) = points[i - 1], points[i]
        return n.cdf(z0 + (z1 - z0) * (x - x0) / (x1 - x0))
    low, high = twin_of(slug).key                # "42 to 43" has 43 in it, "below 42" does not have 42
    p = (1.0 if high is None else up_to(high + 0.5 - (low is None))) - (0.0 if low is None else up_to(low - 0.5))
    return Fair(p, TWIN_BAND, "twin", event, now_ts, ticker=",".join(m["ticker"] for _, m in rows), mids=tuple(mids),
                width=round(width, 4)), ""


def known_fairs(tickers: Dict[str, str], now_ts: float, get: Callable[[str, dict], dict], deeper: bool = True,
                near: Optional[Dict[str, tuple]] = None, wide: bool = True) -> Tuple[Dict[str, Fair], Dict[str, str]]:
    """twin_fairs for markets whose Kalshi ticker is known (slug -> ticker), at the prices of
    their order books. The market list only says which are open: its prices were old in 4 to 5 of
    10 answers on busy markets, by 6 to 8 seconds as a rule and up to 24; the order books were
    Kalshi's stream in 1,739 of 1,740 (12/30). A failed read or a ticker missing from either
    leaves the slug in neither. A temperature is priced, like the line, from the best levels with
    TWIN_MIN_SIZE contracts (`deeper`): 48,841 evening books whose touch held less scored 0.986 of
    a calibrated price's expected miss that way, those with a full touch 0.962 (5/08-12/30).
    `wide`: it may be a wide book's (`kalshi_mid`). `near` is filled with `_between` of the single books that give no fair."""
    names, rows, books = sorted({t for some in tickers.values() for t in some.split(",")}), {}, {}
    for i in range(0, len(names), TICKERS_A_READ):
        some = names[i:i + TICKERS_A_READ]
        try:
            markets = get("/markets", {"tickers": ",".join(some), "limit": 1000}).get("markets") or []
            books.update((b.get("ticker"), rest_book_levels(b))
                         for b in get("/markets/orderbooks", {"tickers": some}).get("orderbooks") or [])
        except Exception:
            continue
        rows.update({m["ticker"]: m for m in markets if m.get("ticker") in books})
    fairs: Dict[str, Fair] = {}
    why: Dict[str, str] = {}
    for slug, some in tickers.items():
        legs = some.split(",")
        if all(t in rows for t in legs):
            least = TWIN_MIN_SIZE if len(legs) > 1 or (deeper and _TEMP_RE.match(slug)) else 0.0
            ms = [{**rows[t], **touch(*books[t], least)} for t in legs]
            beside = bool(_coin(slug)) and all(_coin_way(slug, m) for m in ms)      # Kalshi's strikes beside ours, not ours
            fair, reason = ((_beside_fair(slug, event_of(slug), ms, now_ts) if COIN_ENDS else (None, NO_MATCH + event_of(slug)))
                            if beside else _curve_fair(slug, event_of(slug), ms, now_ts, wide) if len(ms) > 1
                            else _twin_fair(slug, event_of(slug), ms[0], now_ts, wide))
            if fair:
                fairs[slug] = fair
            else:
                why[slug] = reason
                if near is not None and reason in (ONE_SIDED, WIDE, THIN):
                    near[slug] = _between(ms[0])
    return fairs, why


def twin_fairs(titles: Dict[str, str], now_ts: float, get: Callable[[str, dict], dict], deeper: bool = True,
               near: Optional[Dict[str, tuple]] = None, wide: bool = True) -> Tuple[Dict[str, Fair], Dict[str, str]]:
    """(slug -> Fair, slug -> why there is none), one read per Kalshi event, per series in
    _BY_SERIES, or per TICKERS_A_READ of the pairs (1,000 markets in 120 events), and the order
    books of the events that need a line and of temperatures whose touch is no fair. A slug whose read
    failed is in neither, so its last fair lives on until it is too old."""
    reads: Dict[Tuple[str, str], List[Tuple[str, Twin]]] = {}
    twins = {slug: twin_of(slug) for slug in titles}
    paired = [(slug, tw) for slug, tw in sorted(twins.items()) if tw and slug in _PAIRS]
    for i in range(0, len(paired), TICKERS_A_READ):
        some = paired[i:i + TICKERS_A_READ]
        reads["tickers", ",".join(sorted({f"{tw.event}-{tw.key}" for _, tw in some}))] = some
    for slug, tw in twins.items():
        if tw and slug not in _PAIRS:
            series = tw.event.split("-")[0]
            key = ("series_ticker", series) if series in _BY_SERIES else ("event_ticker", tw.event)
            reads.setdefault(key, []).append((slug, tw))
    fairs: Dict[str, Fair] = {}
    why: Dict[str, str] = {}
    in_books: Dict[str, str] = {}               # the list, which has the touch alone, does not price these
    for (by, name), members in sorted(reads.items()):
        try:
            markets = get("/markets", {by: name, "limit": 1000}).get("markets") or []
        except Exception:                       # that read's fairs age out
            continue
        for slug, tw in members:
            m = find_twin(tw, titles[slug], markets)
            if m is None and tw.how == "bucket" and len(markets) > 1:
                in_books[slug] = ",".join(sorted(x["ticker"] for x in markets))
                continue
            beside = _coin_beside(slug, titles[slug], markets) if m is None and tw.how == "coin" and COIN_ENDS else []
            fair, reason = _beside_fair(slug, event_of(slug), beside, now_ts) if beside \
                else _twin_fair(slug, event_of(slug), m, now_ts) if m else (None, NO_MATCH + tw.event)
            if fair:
                fairs[slug] = fair
            elif _TEMP_RE.match(slug) and ((deeper and reason == THIN) or (wide and reason in (ONE_SIDED, WIDE))):
                in_books[slug] = m["ticker"]
            else:
                why[slug] = reason
                if near is not None and reason in (ONE_SIDED, WIDE, THIN):
                    near[slug] = _between(m)
    more, no = known_fairs(in_books, now_ts, get, deeper, wide=wide) if in_books else ({}, {})
    return {**fairs, **more}, {**why, **no}


# ---------------------------------------------------------------------------
# Kalshi's resort snowfall books: too wide for a fair, still a limit
# ---------------------------------------------------------------------------

# The resorts both sites list for the same season date (rules read 2026-12-29). Kalshi pays
# above K, Polymarket at K or more.
_SNOW_SERIES = {"beaver-creek": "KXBEAVERSNOW", "stowe": "KXSTOWESNOW", "park-city": "KXPARKCSNOW",
                "northstar": "KXNORTHSTARSNOW", "killington": "KXKILLINGTONSNOW", "stratton": "KXSTRATTONSNOW"}
_SNOW_EVENT_RE = re.compile(r"^KX\w+SNOW-(\d\d)([A-Z]{3})(\d\d)$")      # DDMONYY


def _snow_date(event: str) -> Optional[date]:
    m = _SNOW_EVENT_RE.match(event)
    if not m or m[2] not in _MONTHS:
        return None
    try:
        return date(2000 + int(m[3]), _MONTHS.index(m[2]) + 1, int(m[1]))
    except ValueError:
        return None


def snow_limits(slugs, get: Callable[[str, dict], dict]) -> Dict[str, Tuple[Optional[float], Optional[float]]]:
    """slug -> (highest bid, lowest ask) that Kalshi's own quotes allow. More snow is never
    likelier than less, so a bid stays at or under the ask of every Kalshi strike at or below
    ours, and an ask at or over the bid of every strike at or above it. Dates may be a day
    apart (Kalshi's April 1 is Polymarket's March 31)."""
    want: Dict[str, List[Tuple[str, date, float]]] = {}
    for slug in slugs:
        m = _SKI_RE.match(slug)
        if m and m[1] in _SNOW_SERIES:
            want.setdefault(_SNOW_SERIES[m[1]], []).append((slug, date.fromisoformat(m[2]), float(m[3])))
    out: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for series, members in sorted(want.items()):
        try:
            markets = get("/markets", {"series_ticker": series, "limit": 1000}).get("markets") or []
        except Exception:                       # that resort's limits age out
            continue
        books = []
        for m in markets:
            day = _snow_date(m.get("event_ticker") or (m.get("ticker") or "").rsplit("-", 1)[0])
            if m.get("status") == "active" and m.get("strike_type") == "greater" and day \
                    and m.get("floor_strike") is not None:
                bid, ask = _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars"))
                books.append((day, _f(m["floor_strike"]),
                              bid if bid > 0 and _f(m.get("yes_bid_size_fp")) >= TWIN_MIN_SIZE else None,
                              ask if 0 < ask < 1 and _f(m.get("yes_ask_size_fp")) >= TWIN_MIN_SIZE else None))
        for slug, day, x in members:
            near = [b for b in books if abs((b[0] - day).days) <= 1]
            asks = [b[3] for b in near if b[1] <= x and b[3] is not None]
            bids = [b[2] for b in near if b[1] >= x and b[2] is not None]
            if near:
                out[slug] = (min(asks, default=None), max(bids, default=None))
    return out


def snow_day_limits(slugs, get: Callable[[str, dict], dict]) -> Dict[str, Tuple[Optional[float], None]]:
    """slug -> (highest bid, None) for a day's snow. Kalshi pays on a trace at the same airport,
    so 0.1 inch is worth no more than what it sells that for. It has no market for Burlington,
    Buffalo and Syracuse."""
    want: Dict[str, List[Tuple[str, str]]] = {}
    for slug in slugs:
        m = _SNOW_DAY_RE.match(slug)
        if m:
            event = f"KXSNOW-{date.fromisoformat(m[1]):%y%b%d}".upper()
            want.setdefault(event, []).append((slug, f"{event}-{m[2][1:].upper()}"))
    out: Dict[str, Tuple[Optional[float], None]] = {}
    for event, members in sorted(want.items()):
        try:
            markets = get("/markets", {"event_ticker": event, "limit": 1000}).get("markets") or []
        except Exception:                       # that day's limits age out
            continue
        rows = {m.get("ticker"): m for m in markets if m.get("status") == "active"}
        for slug, ticker in members:
            m = rows.get(ticker, {})
            if 0 < _f(m.get("yes_ask_dollars")) < 1 and _f(m.get("yes_ask_size_fp")) >= TWIN_MIN_SIZE:
                out[slug] = (_f(m["yes_ask_dollars"]), None)
    return out


# ---------------------------------------------------------------------------
# Ski: the child process
# ---------------------------------------------------------------------------

def ski_events(books: Dict[str, Tuple[Optional[float], Optional[float]]], now: datetime) -> Dict[str, dict]:
    """resort_snow_fair.write_fair_file's `events` for Polymarket's strikes. A market pays
    at 'at least X inches', read to a tenth, so the strike sits just under X."""
    out: Dict[str, dict] = {}
    for slug, (bid, ask) in books.items():
        m = _SKI_RE.match(slug)
        if not m or standing_aside(slug, now):
            continue
        end = date.fromisoformat(m[2])
        season = end.year if end.month >= 10 else end.year - 1
        ev = out.setdefault(f"skistc-{m[1]}-{m[2]}", {
            "series": "PM", "code": "PM" + m[1].upper().replace("-", ""), "place": m[1].replace("-", " "),
            "start": f"{season}-10-01", "end": m[2], "strikes": {}, "books": {}})
        ev["strikes"][slug] = int(m[3]) - 0.05
        if bid is not None and ask is not None:
            ev["books"][slug] = [round(bid * 100), round(ask * 100)]
    return out


def ski_out(st: Optional[dict], now: datetime) -> Optional[str]:
    """Why a resort-date the model priced is still not quoted, or None."""
    if not st:
        return "no reading"
    if st.get("wet") is None:
        return "no weather report"
    if st["wet"]:
        return "snow or rain now"
    if st.get("last_wet_at"):
        try:
            last = datetime.fromisoformat(str(st["last_wet_at"]).replace("Z", "+00:00"))
            last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
        except ValueError:
            return "unreadable weather time"
        if (now - last).total_seconds() < SKI_DRY_MIN * 60:
            return "snow or rain in the last hour"
    if st.get("error"):                          # after the weather: these two leave it to its own price
        return str(st.get("why") or st["error"])
    if st.get("stale_cli"):
        return "gauge report is late"
    return None


def ski_slim(full: dict, now: datetime) -> dict:
    """What the bot reads: a fair per quotable market, a reason per resort-date without one."""
    state = full.get("event_state") or {}
    out = {ev: why for ev, why in ((ev, ski_out(st, now)) for ev, st in state.items()) if why}
    return {"generated_at": now.isoformat(),
            "markets": {s: {"p": m["p"], "event": m["event"]} for s, m in (full.get("markets") or {}).items()
                        if m.get("event") not in out},
            "out": out}


def write_json(path: str, obj, small: bool = False) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, sort_keys=True, **({"separators": (",", ":")} if small else {"indent": 1}))
    replace_retry(tmp, path)


def read_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def ski_child(root: str, client=None, write_fair=None) -> Tuple[int, int]:
    """One pass: read the books of ski_in.json's markets, run the model, write ski.json.
    The bot's own resting size comes off the books, or the fair would lean on our quotes."""
    now = datetime.now(timezone.utc)
    job = read_json(os.path.join(root, "ski_in.json"))
    if client is None:
        from polymarket_us_client import PolymarketUSClient
        client = PolymarketUSClient()
    if write_fair is None:
        from resort_snow_fair import write_fair_file as write_fair
    from polymarket_us_client import PolymarketUSError
    import polymarket_imm as pm
    books: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    for slug in job.get("slugs") or []:
        if standing_aside(slug, now):
            continue
        try:
            bids, offers = pm.parse_book(client.book(slug))
        except PolymarketUSError as e:
            if e.status == 503:                  # maintenance: keep the last file, it ages out
                raise
            books[slug] = (None, None)
            continue
        own = (job.get("own") or {}).get(slug) or {}
        bids = pm.subtract_own(bids, {int(k): v for k, v in (own.get("bid") or {}).items()})
        offers = pm.subtract_own(offers, {int(k): v for k, v in (own.get("ask") or {}).items()})
        books[slug] = (bids[0][0] / pm.PIPS if bids else None, offers[0][0] / pm.PIPS if offers else None)
    full_path = os.path.join(root, "ski_full.json")
    result = write_fair(full_path, events=ski_events(books, now))
    done = datetime.now(timezone.utc)
    write_json(os.path.join(root, "ski.json"), ski_slim(read_json(full_path), done))
    return result


# ---------------------------------------------------------------------------
# What the bot holds
# ---------------------------------------------------------------------------

class FairBook:
    """Every fair the bot may use. `set_markets` says which markets matter (slug -> title);
    `tick` keeps both sources fresh without blocking; `get` / `why` answer for one market."""

    def __init__(self, root: str, log: Callable[[str], None] = print,
                 kalshi: Optional[Callable[[str, dict], dict]] = None, spawn: Callable = subprocess.Popen,
                 stops=None, off_file: str = "", weather_off_file: str = "", models_off_file: str = "",
                 deeper_off_file: str = "", book_off_file: str = "", kalshi_off_file: str = "",
                 awards_off_file: str = "", calm_off_file: str = "", wide_off_file: str = "", crypto_off_file: str = "",
                 yields_off_file: str = "", homes_off_file: str = "", vp_off_file: str = "",
                 figures_off_file: str = "", coins_off_file: str = "", ends_off_file: str = ""):
        self.root = root
        self.off_file = off_file       # while this file is there, new events are neither looked for nor quoted
        self.weather_off_file = weather_off_file       # ... and this one: no daily weather
        self.models_off_file = models_off_file         # ... and this one: of that, only the bets Kalshi has too
        self.deeper_off_file = deeper_off_file         # ... and this one: of those, only where Kalshi's touch is full
        self.book_off_file = book_off_file             # ... and this one: nothing on Polymarket's own price
        self.kalshi_off_file = kalshi_off_file         # ... and this one: no kind that is in only because Kalshi's bot quotes it
        self.awards_off_file = awards_off_file         # ... and this one: an award only where Kalshi's book is a fair
        self.calm_off_file = calm_off_file             # ... and this one: a price that stood still is not taken as it is
        self.wide_off_file = wide_off_file             # ... and this one: no temperature off a wide Kalshi book
        self.crypto_off_file = crypto_off_file         # ... and this one: no coins
        self.yields_off_file = yields_off_file         # ... and this one: no Treasury yields
        self.homes_off_file = homes_off_file           # ... and this one: no home values
        self.vp_off_file = vp_off_file                 # ... and this one: a running mate only where Kalshi's book is a fair
        self.figures_off_file = figures_off_file       # ... and this one: no published figure on Polymarket's own price
        self.coins_off_file = coins_off_file           # ... and this one: every coin of a week under one limit again
        self.ends_off_file = ends_off_file             # ... and this one: no coin strike past the end of Kalshi's ladder
        self.log = log
        self.stops = stops       # polymarket_risk.Stops: hand stops and Kalshi's published pauses
        os.makedirs(root, exist_ok=True)
        self._kalshi = kalshi
        self._spawn = spawn
        self.titles: Dict[str, str] = {}
        self._twin: Dict[str, Fair] = {}
        self._twin_why: Dict[str, str] = {}
        self._near: Dict[str, tuple] = {}                     # slug -> (when, `_between`) where Kalshi's book is no fair
        self.own = po.OwnBook()  # Polymarket's own prices
        self.yields = py.Yields()
        self.homes = ph.Homes()  # the check on home values
        self._homes_proc = None
        self._homes_started = 0.0
        self.games = ps.Games(log=log)
        self._playing: Dict[str, Optional[str]] = {}          # league -> why it was out at the last tick
        self._unread: set = set()                             # the leagues that were out at the last full read of Kalshi
        self._had: Dict[str, Fair] = {}                       # slug -> its last twin fair, for `lately`
        self._twin_at = 0.0
        self._twin_thread: Optional[threading.Thread] = None        # reads everything
        self._quoted_thread: Optional[threading.Thread] = None      # reads what we quote
        self._reading = threading.Lock()                      # one read of everything at a time
        self._taking = threading.Lock()                       # one answer at a time
        self._read_at: Dict[str, float] = {}                  # slug -> the last read of its order book at a pass
        self._ticker: Dict[str, str] = {}                     # slug -> Kalshi's market, from the last full read
        self._quoted_at = 0.0    # the last read at a pass, and how many passes went on without theirs
        self._late = 0
        self._mids: Dict[str, List[Tuple[float, float, float]]] = {}      # slug -> Kalshi's last middles, when, and its book's width
        self._jump: Dict[str, float] = {}                     # Kalshi event -> without a fair until
        self._limits: Dict[str, Tuple[float, tuple]] = {}     # slug -> (when, (highest bid, lowest ask))
        self._limits_at = 0.0
        self._ski: Dict[str, Fair] = {}
        self._ski_out: Dict[str, str] = {}
        self._ski_mtime = 0.0
        self.changes = 0         # goes up when the set of markets with a fair may have changed: the bot re-ranks on it
        self._ski_proc = None
        self._ski_started = 0.0
        self._noaa: Dict[str, Fair] = {}
        self._noaa_out: Dict[str, str] = {}
        self._noaa_mtime = 0.0
        self._noaa_proc = None
        self._noaa_started = 0.0
        self._offered: List[str] = []         # reward markets no rule covers, for the matcher
        self._looked = frozenset()            # those it has looked at, and when
        self._matched_at = 0.0
        self.stream = None       # polymarket_feed.KalshiStream; only the bot's live loop opens it
        self._pairs_mtime = 0.0
        self._match_proc = None
        self._match_started = 0.0
        self._board_in: Optional[dict] = None       # the last reading of the reward list, for the board
        self._board_proc = None
        self._board_started = 0.0
        self.new_off = bool(off_file) and os.path.exists(off_file)
        self.weather_off = bool(weather_off_file) and os.path.exists(weather_off_file)
        self.models_off = bool(models_off_file) and os.path.exists(models_off_file)
        self.deeper_off = bool(deeper_off_file) and os.path.exists(deeper_off_file)
        self.book_off = bool(book_off_file) and os.path.exists(book_off_file)
        self.kalshi_off = bool(kalshi_off_file) and os.path.exists(kalshi_off_file)
        self.awards_off = bool(awards_off_file) and os.path.exists(awards_off_file)
        self.vp_off = bool(vp_off_file) and os.path.exists(vp_off_file)
        self.calm_off = bool(calm_off_file) and os.path.exists(calm_off_file)
        self.wide_off = bool(wide_off_file) and os.path.exists(wide_off_file)
        self.crypto_off = bool(crypto_off_file) and os.path.exists(crypto_off_file)
        self.yields_off = bool(yields_off_file) and os.path.exists(yields_off_file)
        self.homes_off = bool(homes_off_file) and os.path.exists(homes_off_file)
        self.figures_off = bool(figures_off_file) and os.path.exists(figures_off_file)
        self.coins_off = _coins_together(bool(coins_off_file) and os.path.exists(coins_off_file))
        self.ends_off = not _coin_ends(not (ends_off_file and os.path.exists(ends_off_file)))
        self._load_kalshi_files()
        self.load_pairs()

    # ------------------------------------------------------------- refresh

    def set_markets(self, titles: Dict[str, str], questions: Optional[Dict[str, str]] = None) -> None:
        self.titles = dict(titles)
        self.own.learn(titles, datetime.now(ET).date(), questions)
        self.own.tidy(titles, time.time())

    def offer(self, slugs) -> None:
        """Reward markets without a hand-written rule: what the next match pass looks at."""
        self._offered = sorted(s for s in slugs if not _ruled(s))

    def board(self, rows: List[dict], sports: int) -> None:
        """The reward list as just read, its rows outside sport: what the next board pass looks at."""
        self._board_in = {"at": time.time(), "rows": rows, "sports": sports}

    def _get(self) -> Callable[[str, dict], dict]:
        if self._kalshi is None:
            from kalshi_reads import kalshi_get     # imported late: it builds the signed client
            return kalshi_get
        return self._kalshi

    def _to_read(self, slugs) -> List[str]:
        at = datetime.now(timezone.utc)
        return [s for s in slugs if covers(s) == "twin"
                and not (s in _PAIRS and (self.new_off or standing_aside(s, at)))
                and not (weather(s) and (self.weather_off or standing_aside(s, at)))
                and not (_coin(s) and (self.crypto_off or standing_aside(s, at)))
                and not (ps.bet(s) and self._aside(s, "twin", at))]

    def refresh_twins(self) -> None:
        """One pass over Kalshi's books."""
        with self._reading:
            now, titles, near = time.time(), self.titles, {}
            leagues = self._leagues()
            out = {x for x in leagues if self.games.out(x, now)}
            fairs, why = twin_fairs({s: titles[s] for s in self._to_read(titles)}, now, self._get(), not self.deeper_off, near,
                                    not self.wide_off)
            self._ticker.update({s: t for s, t in [*((s, f.ticker) for s, f in fairs.items()), *((s, x[2]) for s, x in near.items())] if t})
            self._take(fairs, why, now, near, full=True)
            self.changes += bool(self._unread & leagues - out)        # a league is back and has prices: rank again
            self._unread = out
            self._twin_at = time.time()

    def refresh_quoted(self, slugs) -> None:
        """The markets we quote alone, a list and their order books."""
        now, near = time.time(), {}
        fairs, why = known_fairs({s: self._ticker[s] for s in slugs if s in self._ticker}, now, self._get(), not self.deeper_off, near,
                                 not self.wide_off)
        self._take(fairs, why, now, near)
        if fairs or why:
            self._quoted_at = now

    def _take(self, fairs: Dict[str, Fair], why: Dict[str, str], now: float, near: Dict[str, tuple],
              full: bool = False) -> None:
        """What a read that began at `now` says. The read of everything is of Kalshi's list,
        which is late: it says nothing about a market whose order book a pass has just read."""
        with self._taking:
            if full:
                newer = {s for s, at in self._read_at.items() if at > now - LIST_LATE_S}
                fairs, why = ({s: x for s, x in d.items() if s not in newer} for d in (fairs, why))
                rest = {s: w for s, w in self._twin_why.items() if s in newer}
            else:
                self._read_at.update(dict.fromkeys({*fairs, *why}, now))
                rest = {s: w for s, w in self._twin_why.items() if s not in fairs}
            self._price(fairs, why, now)
            self._near = {**{s: x for s, x in self._near.items() if s in rest and s not in why},
                          **{s: (now, x) for s, x in near.items() if s in why}}
            self._twin_why = {**rest, **why}

    def _price(self, fairs: Dict[str, Fair], why: Dict[str, str], now: float) -> None:
        """A read's fairs in, those it has a reason against out. Reads come 5 to 80 seconds
        apart, so a middle is held against every one of the last JUMP_S, not the last alone. One
        that never left a wide book's bid and ask is no news."""
        for slug, f in fairs.items():
            old = self._mids.get(slug, [])
            old = [x for x in old[:-1] if now - x[1] <= JUMP_S] + [x for x in old[-1:] if now - x[1] <= TWIN_MAX_AGE_S]
            p = max((x[0] for x in old if abs(f.p - x[0]) >= max(JUMP, x[2] / 2, f.width / 2) - 1e-9),
                    key=lambda x: abs(f.p - x), default=None)
            if p is not None:
                self._jump[f.event] = now + JUMP_PAUSE_S
                self.log(f"JUMP {slug if f.mids else f.ticker or slug}: Kalshi's middle {p:.3f} -> {f.p:.3f}; "
                         f"{f.event} has no fair for {JUMP_PAUSE_S / 60:.0f} min")
                old = []                         # one move, one pause
            self._mids[slug] = old + [(f.p, now, f.width)]
        self._twin = {**{s: f for s, f in self._twin.items() if s not in why}, **fairs}
        self._had = {**{s: f for s, f in self._had.items() if now - f.ts <= LATELY_S + CLOSURE_S}, **fairs}

    def refresh_limits(self) -> None:
        """Kalshi's snowfall and yield books, for the quotes they hold back."""
        now = self._limits_at = time.time()
        at = datetime.fromtimestamp(now, timezone.utc)
        rows = snow_limits([s for s in self.titles if covers(s) == "ski"], self._get())
        if not (self.weather_off or self.models_off):
            rows.update(snow_day_limits([s for s in self.titles if _SNOW_DAY_RE.match(s) and not standing_aside(s, at)], self._get()))
        if not self.yields_off:
            rows.update(py.ladder_limits([s for s in self.titles if py.bet(s) and not standing_aside(s, at)], self._get(), TWIN_MIN_SIZE))
        self._limits = {**self._limits, **{s: (now, r) for s, r in rows.items()}}

    def refresh(self) -> None:
        """Kalshi's side: the twins, and the limits its other books set when they are due."""
        for what, due, read in (("twin", True, self.refresh_twins),
                                ("limit", time.time() - self._limits_at >= LIMIT_S, self.refresh_limits)):
            try:
                if due:
                    read()
            except Exception as e:               # the fairs and limits age out on their own
                self.log(f"{what} refresh failed: {e!r}")

    def _each_pass(self) -> bool:
        return not os.path.exists(os.path.join(self.root, EACH_PASS_OFF))

    def _tick_twins(self, now: float, quoted) -> None:
        """Kalshi's books, on two threads: what we quote, which this pass waits for, and
        everything when TWIN_S is up. Neither starts again while its last read is still out."""
        if kalshi_closed(datetime.now(timezone.utc)):
            return
        some = self._to_read(quoted) if self._each_pass() else []

        def read_quoted():
            try:
                self.refresh_quoted(some)
            except Exception as e:               # the last fairs live on until they are too old
                self.log(f"twin read at a pass failed: {e!r}")
        if some and not (self._quoted_thread and self._quoted_thread.is_alive()):
            self._quoted_thread = threading.Thread(target=read_quoted, name="pm-quoted", daemon=True)
            self._quoted_thread.start()
            self._quoted_thread.join(QUOTED_WAIT_S)
            self._late += self._quoted_thread.is_alive()
        if now - self._twin_at >= TWIN_S and not (self._twin_thread and self._twin_thread.is_alive()):
            self._twin_at = now                  # a read that hangs or fails waits its turn too
            if any(covers(s) for s in self.titles):
                self._twin_thread = threading.Thread(target=self.refresh, name="pm-twins", daemon=True)
                self._twin_thread.start()

    def _watch_stream(self, quoted) -> None:
        """Tell Kalshi's stream what this pass quotes on, so that it knows what a move is."""
        on = self._each_pass() and not os.path.exists(os.path.join(self.root, STREAM_OFF)) \
            and not kalshi_closed(datetime.now(timezone.utc))
        twins = [s for s in quoted if on and covers(s) == "twin"]
        fairs = [f for f in map(self.get, twins) if f and f.source == "twin" and f.ticker and not f.one_way]     # a limit is no middle
        self.stream.watch([t for s in twins for t in self._ticker.get(s, "").split(",") if t],
                          {t: p for f in fairs for t, p in zip(f.ticker.split(","), f.mids or (f.p,))})

    def _leagues(self) -> set:
        """The leagues whose games keep markets of ours out."""
        return {b.league for b in map(ps.bet, self.titles) if b and b.league} if not self.kalshi_off else set()

    def _tick_games(self, now: float) -> None:
        """Their scoreboards."""
        leagues = self._leagues()
        self.games.tick(leagues, now)
        out = {x: self.games.out(x, now) for x in leagues}
        for x in sorted(leagues):
            if out[x] != self._playing.get(x):
                self.log(f"{x}: {out[x] or 'no game on'}")
        self._playing = out

    def tick(self, own: Callable[[], Dict[str, dict]] = dict, quoted=()) -> None:
        """Start whatever is due. `own` returns our resting orders by market for the ski child;
        `quoted` are the markets this pass is about to quote."""
        now = time.time()
        self._tick_games(now)
        self._tick_twins(now, quoted)
        if self.stream:
            self._watch_stream(quoted)
        for name, path, what in (("new_off", self.off_file, "new events are"),
                                 ("weather_off", self.weather_off_file, "daily weather is"),
                                 ("models_off", self.models_off_file, "our models of daily weather are"),
                                 ("deeper_off", self.deeper_off_file, "temperatures behind a thin Kalshi price are"),
                                 ("book_off", self.book_off_file, "markets on Polymarket's own price are"),
                                 ("kalshi_off", self.kalshi_off_file, "kinds quoted because Kalshi's bot does are"),
                                 ("awards_off", self.awards_off_file, "awards on Polymarket's own price are"),
                                 ("vp_off", self.vp_off_file, "running mates on Polymarket's own price are"),
                                 ("calm_off", self.calm_off_file, "taking a price that has stood still is"),
                                 ("wide_off", self.wide_off_file, "temperatures off a wide Kalshi book are"),
                                 ("crypto_off", self.crypto_off_file, "coins are"),
                                 ("yields_off", self.yields_off_file, "Treasury yields are"),
                                 ("homes_off", self.homes_off_file, "home values are"),
                                 ("figures_off", self.figures_off_file, "published figures on Polymarket's own price are"),
                                 ("coins_off", self.coins_off_file, "a limit for each coin by itself is"),
                                 ("ends_off", self.ends_off_file, "coin strikes past the end of Kalshi's ladder are")):
            off = bool(path) and os.path.exists(path)
            if off != getattr(self, name):
                setattr(self, name, off)
                self.changes += 1
                self.log(f"{what} switched {'off' if off else 'on'}")
        _coins_together(self.coins_off)
        _coin_ends(not self.ends_off)
        self._load_kalshi_files()
        self.load_pairs()
        self._tick_match(now)
        self._tick_board(now, quoted)
        self.load_noaa()
        self._tick_noaa(now)
        self._tick_homes(now)
        self.load_ski()
        if self._ski_proc is not None:
            code = self._ski_proc.poll()
            if code is None:
                if now - self._ski_started > SKI_KILL_S:
                    self.log(f"ski pass ran past {SKI_KILL_S / 60:.0f} min: stopped")
                    self._ski_proc.kill()
                return
            if code:
                self.log(f"ski pass failed (exit {code}); see ski.log")
            self._ski_proc = None
        slugs = sorted(s for s in self.titles if covers(s) == "ski")
        if slugs and now - self._ski_started >= SKI_S:
            self._ski_started = now
            self._start_ski(slugs, own())

    def _start_ski(self, slugs: List[str], own: Dict[str, dict]) -> None:
        write_json(os.path.join(self.root, "ski_in.json"), {"slugs": slugs, "own": own})
        self._ski_proc = self._child("ski", SKI_RPS, RMM_STATE_DIR=os.path.join(self.root, "ski-cache"))

    def _child(self, what: str, rps: int, **env):
        """`polymarket_fair.py <what>`, slowly and quietly, its output in <what>.log."""
        path = os.path.join(self.root, what + ".log")
        try:
            if os.path.exists(path) and os.path.getsize(path) > 2_000_000:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as out:
                return self._spawn(
                    [sys.executable, os.path.join(HERE, "polymarket_fair.py"), what, "--dir", self.root],
                    stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=HERE,
                    # its own caches and status folder, never the Kalshi bot's
                    env=dict(os.environ, POLYMARKET_US_MAX_RPS=str(rps), PYTHONIOENCODING="utf-8",
                             IMM_STATUS_DIR=self.root, **env),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
        except OSError as e:
            self.log(f"{what} pass did not start: {e!r}")
            return None

    def _tick_match(self, now: float) -> None:
        """The pass that looks for new events: started, watched, stopped when it hangs."""
        if self._match_proc is not None:
            code = self._match_proc.poll()
            if code is None:
                if now - self._match_started > MATCH_KILL_S:
                    self.log(f"match pass ran past {MATCH_KILL_S / 60:.0f} min: stopped")
                    self._match_proc.kill()
                return
            if code:
                self.log(f"match pass failed (exit {code}); see match.log")
            self._match_proc = None
        if self.new_off or not self._offered or self._ski_proc is not None or self._board_proc is not None \
                or now - self._match_started < MATCH_NEW_S or kalshi_closed(datetime.now(timezone.utc)):
            return
        if now - self._matched_at >= MATCH_S or not self._looked.issuperset(self._offered):
            self._match_started = now
            write_json(os.path.join(self.root, "match_in.json"), {"slugs": self._offered})
            self._match_proc = self._child("match", MATCH_RPS)

    def _tick_board(self, now: float, quoted) -> None:
        """The page's pass over what we do not quote, once per reading of the reward list."""
        if self._board_proc is not None:
            code = self._board_proc.poll()
            if code is None:
                if now - self._board_started > BOARD_KILL_S:
                    self.log(f"board pass ran past {BOARD_KILL_S / 60:.0f} min: stopped")
                    self._board_proc.kill()
                return
            if code:
                self.log(f"board pass failed (exit {code}); see board.log")
            self._board_proc = None
        if self._board_in is None or self._ski_proc is not None or self._match_proc is not None \
                or os.path.exists(os.path.join(self.root, BOARD_OFF)):
            return
        job, self._board_in, self._board_started = self._board_in, None, now
        why = {s: w for s in self.titles if covers(s) and (w := self.why(s))}
        try:
            write_json(os.path.join(self.root, "board_in.json"), {**job, "quoted": sorted(quoted), "why": why}, small=True)
            self._board_proc = self._child("board", BOARD_RPS)
        except OSError as e:                     # it is for the page only: the quotes go on
            self.log(f"board pass not started: {e}")

    def _tick_noaa(self, now: float) -> None:
        """The pass over NOAA's forecast, in the hours it prices something. It takes seconds, so it
        waits for no other child."""
        if self._noaa_proc is not None:
            code = self._noaa_proc.poll()
            if code is None:
                if now - self._noaa_started > NOAA_KILL_S:
                    self.log(f"noaa pass ran past {NOAA_KILL_S / 60:.0f} min: stopped")
                    self._noaa_proc.kill()
                return
            if code:
                self.log(f"noaa pass failed (exit {code}); see noaa.log")
            self._noaa_proc = None
        if self.weather_off or self.models_off or now - self._noaa_started < NOAA_S:
            return
        at = datetime.now(timezone.utc)
        slugs = sorted(s for s in self.titles if covers(s) == "noaa" and not standing_aside(s, at))
        if slugs:
            self._noaa_started = now
            write_json(os.path.join(self.root, "noaa_in.json"), {"slugs": slugs})
            self._noaa_proc = self._child("noaa", 1)

    def _tick_homes(self, now: float) -> None:
        """The reading of Zillow's files, once after each new one."""
        if self._homes_proc is not None:
            code = self._homes_proc.poll()
            if code is None:
                if now - self._homes_started > HOMES_KILL_S:
                    self.log(f"homes pass ran past {HOMES_KILL_S / 60:.0f} min: stopped")
                    self._homes_proc.kill()
                return
            if code:
                self.log(f"homes pass failed (exit {code}); see homes.log")
            self._homes_proc = None
        if self.homes_off or not self.homes.due() or now - self._homes_started < HOMES_S:
            return
        at = datetime.fromtimestamp(now, timezone.utc)
        if any(ph.bet(s) and not self.own.aside(s, at) for s in self.titles):
            self._homes_started = now
            self._homes_proc = self._child("homes", 1)

    def _load_kalshi_files(self) -> None:
        """What the Kalshi bot has written down since the last look: reviews, yields, Zillow's files."""
        folder = mm.kalshi_dir()
        self.own.read_reviews(os.path.join(folder, "rt_fair.json"))
        self.yields.read(folder)
        self.changes += self.homes.read(self.root, folder)

    def load_pairs(self) -> None:
        """The matcher's last answer, when it is new."""
        path = os.path.join(self.root, "pairs.json")
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return
        if mtime == self._pairs_mtime:
            return
        before = _PAIRS
        obj = load_pairs(self.root)
        if not obj:
            return                               # half a file: the next tick reads it again
        self._pairs_mtime, self._looked = mtime, frozenset(obj.get("looked") or ())
        try:
            self._matched_at = datetime.fromisoformat(obj["generated_at"]).timestamp()
        except (KeyError, TypeError, ValueError):
            self._matched_at = 0.0
        for what, now_, was in (("NEW EVENT", _PAIRS, before), ("EVENT OUT", before, _PAIRS)):
            rows: Dict[str, List[str]] = {}
            for s, p in now_.items():
                if not p.get("off") and (s not in was or was[s].get("off")):
                    rows.setdefault(p["event"], []).append(s)
            for event, slugs in sorted(rows.items()):
                why = (_PAIRS.get(slugs[0]) or {}).get("off")
                self.log(f"{what} {now_[slugs[0]]['question']}: {len(slugs)} markets on {event}" + (f": {why}" if why else ""))
        if before != _PAIRS:
            self.changes += 1

    def _said(self, source: str, band: float, last: float) -> Optional[Tuple[Dict[str, Fair], Dict[str, str], float]]:
        """(fairs, reasons for the events without, the file's time) of a child's last pass; None
        when that is the one we have."""
        path = os.path.join(self.root, source + ".json")
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        if mtime == last:
            return None
        obj = read_json(path)
        try:
            ts = datetime.fromisoformat(obj["generated_at"]).timestamp()
            fairs = {s: Fair(float(m["p"]), band, source, m["event"], ts) for s, m in obj["markets"].items()}
        except (KeyError, TypeError, ValueError, AttributeError):
            return None                          # half a file: the next tick reads it again
        return fairs, dict(obj.get("out") or {}), mtime

    def load_ski(self) -> None:
        said = self._said("ski", SKI_BAND, self._ski_mtime)
        if said:
            self._ski, self._ski_out, self._ski_mtime = said
            self.changes += 1

    def load_noaa(self) -> None:
        said = self._said("noaa", NOAA_BAND, self._noaa_mtime)
        if said:
            was = {s: f.p for s, f in self._noaa.items()}
            self._noaa, self._noaa_out, self._noaa_mtime = said
            self.changes += was != {s: f.p for s, f in self._noaa.items()}       # most passes find no newer forecast

    def dump(self) -> dict:
        """What the next run needs to price the same markets at its first pass."""
        return {"titles": self.titles, "ticker": dict(self._ticker), "jump": dict(self._jump),
                "twin": {s: asdict(f) for s, f in dict(self._twin).items()}, "mids": dict(self._mids),
                "limits": dict(self._limits), "own": self.own.dump(), "games": self.games.dump(),
                "had": {s: asdict(f) for s, f in dict(self._had).items() if s not in self._twin}}

    def load(self, was: dict) -> None:
        """The last run's `dump`. Its times came with it, so everything ages as it would have."""
        twin, had = ({s: Fair(**{**f, "mids": tuple(f.get("mids") or ())}) for s, f in was.get(k, {}).items()} for k in ("twin", "had"))
        mids = {s: [(float(p), float(t), float(w[0]) if w else 0.0) for p, t, *w in rows] for s, rows in was["mids"].items()}
        limits = {s: (float(t), tuple(row)) for s, (t, row) in was["limits"].items()}
        own = po.OwnBook()
        own.load(was.get("own") or {})
        self.own = own
        self.games.load(was.get("games") or {})
        self.set_markets(was["titles"])
        self._ticker, self._jump = dict(was["ticker"]), dict(was["jump"])
        self._twin, self._mids, self._limits, self._had = twin, mids, limits, {**twin, **had}

    def stop(self) -> None:
        if self.stream:
            self.stream.stop()
        for proc in (self._ski_proc, self._match_proc, self._board_proc, self._noaa_proc, self._homes_proc):
            if proc is not None and proc.poll() is None:
                proc.kill()

    # --------------------------------------------------------------- answer

    def _aside(self, slug: str, source: Optional[str], now: datetime) -> Optional[str]:
        """Why nothing may price this market now, whatever its source says."""
        if source is None:
            return "no source"
        if self.new_off and slug in _PAIRS:
            return "new events are switched off"
        if self.weather_off and weather(slug):
            return "daily weather is switched off"
        if self.crypto_off and _coin(slug):
            return "coins are switched off"
        if self.yields_off and source == "yield":
            return "Treasury yields are switched off"
        if self.homes_off and ph.bet(slug):
            return "home values are switched off"
        if self.figures_off and source == "book" and po.figure(slug):
            return "published figures are switched off"
        sport = ps.bet(slug)
        if self.kalshi_off and (sport or (source == "book" and po.as_kalshi(slug))):
            return "kinds quoted because Kalshi's bot does are switched off"
        if sport:
            return standing_aside(slug, now) or self.games.out(sport.league, now.timestamp())
        return self.own.aside(slug, now) if source == "book" else standing_aside(slug, now)

    def aside(self, slug: str) -> Optional[str]:
        """`_aside` now: a look at its book says nothing about whether it will pay."""
        return self._aside(slug, covers(slug), datetime.now(timezone.utc))

    def _outside(self, slug: str, source: str, now: datetime, steady: bool = False) -> Tuple[Optional[Fair], str]:
        """What the model or Kalshi's book says."""
        if source == "book":
            return None, self.homes.out(slug, now.timestamp()) if ph.bet(slug) else ""
        if source == "yield":
            p, ts, why = self.yields.price(slug, now, steady)
            return Fair(p, py.YIELD_BAND, "yield", event_of(slug), ts) if p is not None else None, why
        fair = {"ski": self._ski, "noaa": self._noaa}.get(source, self._twin).get(slug)
        if self.models_off and (source == "noaa" or (fair and fair.mids and not _coin(slug))):
            return None, "our models of daily weather are switched off"
        if fair is None:
            if source == "twin":
                return None, self._twin_why.get(slug, "Kalshi not read yet")
            return None, (self._ski_out if source == "ski" else self._noaa_out).get(event_of(slug), "no model value")
        twin_age = COIN_MAX_AGE_S if _coin(slug) else TWIN_MAX_AGE_S
        if now.timestamp() - fair.ts > {"ski": SKI_MAX_AGE_S, "noaa": NOAA_MAX_AGE_S}.get(source, twin_age):
            return None, f"{source} source is stale"
        return fair, ""

    def _stands_in(self, slug: str, source: str, reason: str, now: datetime) -> Optional[tuple]:
        """Whether Polymarket's own price may serve where `_outside` has none, for `reason`: the
        limits Kalshi sets it and Kalshi's ticker (`_between`), or None. A Kalshi book that was a
        fair within LATELY_S may have gone wide on news; a running mate is one person's choice.
        A sport bet Kalshi's event lacks has no limits. A home value has those of its model."""
        at = now.timestamp()
        if source == "book":
            return None if reason else self.homes.limits(slug) if ph.bet(slug) else (None, None, "")
        if source == "ski":
            why = self._ski_out.get(event_of(slug))
            return (None, None, "") if why and why not in SKI_HOLDS and at - self._ski_mtime <= SKI_MAX_AGE_S else None
        if ps.bet(slug) and reason.startswith(NO_MATCH):
            return None, None, ""
        if source != "twin" or reason not in (ONE_SIDED, WIDE, THIN) or not _follows_twin(slug):
            return None
        if (self.awards_off and slug.startswith("tac-")) or (self.vp_off and "-vp-" in slug):
            return None
        had, (read, near) = self._had.get(slug), self._near.get(slug, (0.0, None))
        return None if at - read > TWIN_MAX_AGE_S or (had and at - had.ts <= LATELY_S) else near

    def _own_fair(self, slug: str, source: str, reason: str, now: datetime, young: bool) -> Tuple[Optional[Fair], str]:
        """Polymarket's own price where nothing outside has one, inside Kalshi's bid and ask."""
        near = self._stands_in(slug, source, reason, now)
        if near is None:
            return None, reason
        if self.book_off:
            return None, reason or "markets on Polymarket's own price are switched off"
        p, ts, why = self.own.price(slug, now.timestamp(), young)
        if p is None:
            return None, reason or why
        max_bid = 0.0 if po.asks_only(slug) else near[0]
        return Fair(p, po.BOOK_BAND, "book", event_of(slug), ts, ticker=near[2], max_bid=max_bid, min_ask=near[1]), ""

    def _look(self, slug: str, now: Optional[datetime] = None, young: bool = False,
              steady: bool = False) -> Tuple[Optional[Fair], str]:
        now = now or datetime.now(timezone.utc)
        source = covers(slug)
        aside = self._aside(slug, source, now)
        if aside:
            return None, aside
        fair, reason = self._outside(slug, source, now, steady)
        if fair is None:
            fair, reason = self._own_fair(slug, source, reason, now, young)
        if fair is None:
            return None, reason
        if self._jump.get(fair.event, 0.0) > now.timestamp():
            return None, JUMPED
        stopped = self.stops.why(slug, fair.ticker, now.timestamp()) if self.stops else ""
        if stopped:
            return None, stopped
        ts, limits = self._limits.get(slug, (0.0, ()))
        if limits and now.timestamp() - ts <= LIMIT_MAX_AGE_S:
            fair = replace(fair, max_bid=limits[0], min_ask=limits[1])
        return fair, ""

    def get(self, slug: str, now: Optional[datetime] = None) -> Optional[Fair]:
        return self._look(slug, now)[0]

    def follows(self, slug: str, now: Optional[datetime] = None) -> bool:
        """Whether it is Polymarket's own price that would price it now, or within the hour: a
        ranking then reads its book."""
        now, source = now or datetime.now(timezone.utc), covers(slug)
        if self.book_off or (self._aside(slug, source, now) and (source != "book" or self._aside(slug, source, now + po.FOLLOW_AHEAD))):
            return False
        fair, reason = self._outside(slug, source, now)
        return fair is None and self._stands_in(slug, source, reason, now) is not None

    def saw(self, slug: str, bids, offers, now: float) -> None:
        """A book just read, without our orders, for `own`; also of a market the model or Kalshi
        prices now, so that its own price is ready when they stop."""
        source = covers(slug)
        if source in ("ski", "book") or (source == "twin" and _follows_twin(slug)):
            self.own.saw(slug, bids, offers, now, self.settles(slug))

    def settles(self, slug: str) -> bool:
        """Whether Polymarket's own price is taken as it is once it has stood still. Ski has a
        model, and following its book faster lost."""
        return not self.calm_off and covers(slug) != "ski"

    def lately(self, slug: str, now: Optional[datetime] = None, young: bool = False) -> Optional[Fair]:
        """What a ranking goes by, whose picks stand for half an hour: the fair or, where only
        Kalshi's book has none for the moment, the last one; a yield's without the holds that are
        over in minutes. A quote takes `get`. `young`: also Polymarket's own price where it is
        followed too short a time to quote."""
        now = now or datetime.now(timezone.utc)
        fair, why = self._look(slug, now, young, steady=True)
        old = self._had.get(slug)
        if fair or not old or why not in (CLOSED, JUMPED, STALE, self._twin_why.get(slug)):
            return fair
        closure = kalshi_closed(now) or kalshi_closed(now - timedelta(seconds=LATELY_S))
        return old if now.timestamp() - old.ts <= LATELY_S + closure * CLOSURE_S else None

    def why(self, slug: str, now: Optional[datetime] = None) -> str:
        return self._look(slug, now)[1]

    def summary(self) -> dict:
        """Counts for status.json: markets with a fair by source, and the reasons for the rest."""
        have: Counter = Counter()
        why: Counter = Counter()
        now = datetime.now(timezone.utc)
        for slug in self.titles:
            fair, reason = self._look(slug, now)
            if fair:
                have[fair.source] += 1
            else:
                why[f"{covers(slug)}: {reason}"] += 1
        on = {p["event"] for p in _PAIRS.values() if not p.get("off")}
        return {"with_fair": dict(have), "without": dict(why.most_common(12)),
                "each_pass": {"on": self._each_pass(), "read_at": self._quoted_at or None, "late": self._late},
                "new_events": {"events": len(on), "markets": sum(s in self.titles for s in _PAIRS),
                               "off": self.new_off, "looked_at": self._matched_at or None}}


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("what", choices=("ski", "match", "board", "noaa", "homes"))
    ap.add_argument("--dir", required=True, help="the bot's fair folder (ski_in.json in, ski.json out; match_in.json in, "
                                                 "pairs.json out; board_in.json in, board.json out; noaa_in.json in, noaa.json out; "
                                                 "homes.json out)")
    args = ap.parse_args(argv)
    t0 = time.time()
    if args.what == "match":
        said = mm.child(args.dir)
    elif args.what == "board":
        import polymarket_board as pb
        said = pb.child(args.dir)
    elif args.what == "noaa":
        import polymarket_noaa as pn
        said = pn.child(args.dir)
    elif args.what == "homes":
        said = ph.child(args.dir)
    else:
        said = "{} resort-dates with a fair, {} without".format(*ski_child(args.dir))
    print(f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {args.what}: {said}, "
          f"{time.time() - t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
