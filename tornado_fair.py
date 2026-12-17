#!/usr/bin/env python3
"""Fair values for Kalshi's monthly tornado count markets (KXTORNADO).

Jack 2026-12-17: "quote with fair" (the family-watch alert on KXTORNADO,
"Number of Tornadoes", monthly).

THE CONTRACT (each market's rules): "If the preliminary number of tornadoes in
<Month YYYY> is above K, then the market resolves to Yes", the number "determined
by the 'Storm Reports Legend' ... of the 'Preliminary Report Summary'" -- the
Storm Prediction Center's monthly summary page. The legend's number is the page's
own data file, PAGE_URL (`torn`; `daily` by convective day, 12Z to 12Z, MMDD),
rebuilt once a day at ~14:07Z. Three things about that number, all measured
(2026-12-17, numbers in the commit):
  1. It is SPC's FILTERED count: reports in the same county under 5 miles and 5
     minutes apart are one.
  2. It GROWS for days after a tornado day, as offices issue their surveyed
     reports late: a day of 15 or more has under half its final count on the first
     page that shows it.
  3. Kalshi settles on what a page of about the month's end shows, not on the
     final count: November 2026 settled at 15 and the page later read 18.
So the fair is P(the page reads more than K on the settlement morning).

THE MODEL (simulate): the month's count at settlement = the sum over its
convective days of each day's count AS THE PAGE WILL SHOW IT THEN, drawn from
the history file (tornado_fair_history.json: every convective day's filtered
count as of each daily page after it, and SPC's outlook for it at each lead):
  - a day already on the page: its count now, grown by the ratio a past day of
    the same size at the same age went on to (a day at zero: the past zero days'
    own late reports);
  - the running day and the next seven: a past day with the SAME SPC OUTLOOK
    STATE at the same lead in the same season (Day 1 tornado probability; Day 2-3
    category; Day 4-8 15% / 30% area), counted at the age it will have;
  - days past the outlooks' reach: one past year's own stretch of the calendar,
    whole (so an outbreak's days stay together), shifted up to SHIFT_DAYS;
  - the page Kalshi reads: the one built SETTLE_LAGS days after the 1st, each as
    likely -- an ASSUMPTION on two settlements: October 2026 settled 11/04 on the
    page built that morning (lag 3: 54, the page read 53 until then), November
    2026 settled 12/01 at 15, the page built 11/30 (lag -1: the 12/01 page read
    18). At lag -1 the month's last day is not on the page at all.
tornado_fair_build.py builds the history and scores the model leave-one-year-
out against the same thing without the outlooks, without the growth, and
without both.

HOLDS (nothing is priced; the bot is out -- fail closed):
  - the page was not rebuilt in PAGE_MAX_AGE_H, or an outlook is older than its
    own schedule allows, or anything is unreadable;
  - the morning outlooks: from MORNING_FROM_UTC until today's Day 1, 2, 3 and 4-8
    are all in (they re-price the whole month at once);
  - an ACTIVE DAY: SPC's Day 1 tornado probability is 5% or more, or there is a
    tornado report on the running day (people watching radar know more);
  - AFTER A BIG DAY: a day of BIG_DAY or more reports is under BIG_HOLD_DAYS old
    (its count is still filling in, and surveys are public before the reports);
  - inside CUTOFF_H of the market's close (the month's last day and a bit);
  - ONE STRIKE: the count is over it by PASSED_MARGIN or less (3, or 3% of the
    count): the page can lose reports, which the model cannot price.

Writes OUT (run-logs/incentive-mm/tornado_fair.json) in the rain writers'
format (markets: p / event / fetched_at), every pass of incentive_mm's own
thread "tornado-fair". A failed Kalshi read writes no file (the old one goes
stale at the bot's TTL). Every new page is appended to RECORD_DIR, so the
page's real history can be scored against the rebuilt one.
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import random
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Dict, List, Optional, Sequence, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", os.path.join(HERE, "run-logs", "incentive-mm"))
DEFAULT_OUT = os.path.join(STATUS_DIR, "tornado_fair.json")
HISTORY_FILE = os.environ.get("IMM_TORNADO_HISTORY", os.path.join(HERE, "tornado_fair_history.json"))
RECORD_DIR = os.environ.get("IMM_TORNADO_RECORD_DIR", os.path.join(STATUS_DIR, "tornado_record"))
SERIES = ("KXTORNADO",)
PAGE_URL = "https://www.spc.noaa.gov/climo/summary/{year}/ruf/NAT/NAT_{mon}.json"
LIVE_URL = "https://www.spc.noaa.gov/climo/reports/{ymd}_rpts_filtered_torn.csv"
PTS_LIST = "https://api.weather.gov/products/types/PTS/locations/{loc}"
PTS_ITEM = "https://api.weather.gov/products/{pid}"
USER_AGENT = "KL-IMM-tornado-fair/1.0"
HTTP_TIMEOUT = 30


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return float(default)


# the page
PAGE_HOUR = 14                      # rebuilt ~14:07Z: a day's first page is 14Z the day after
PAGE_MAX_AGE_H = _env_f("IMM_TORNADO_PAGE_MAX_AGE_H", 30.0)
LIVE_GRACE_H = 3.0                  # the running day's report file may not exist yet this long
# the outlooks (NWS API product list locations; the oldest a newest product may be)
PRODUCTS = (("DY1", 9.0), ("DY2", 14.0), ("DY3", 26.0), ("D48", 26.0))
PRODUCT_LOOKBACK_H = 30.0           # Day 1 products this far back cover the running day
MORNING_FROM_UTC = (5, 15)          # the morning hold starts (Day 1 goes out ~05:45-06:00Z)
MORNING_ISSUED_FROM_UTC = (5, 0)    # a product issued after this today is "this morning's"
ACTIVE_LEVEL = 2                    # Day 1 tornado probability 5% or more
# after a big day
BIG_DAY = int(_env_f("IMM_TORNADO_BIG_DAY", 10))
BIG_HOLD_DAYS = int(_env_f("IMM_TORNADO_BIG_HOLD_DAYS", 10))
CUTOFF_H = _env_f("IMM_TORNADO_CUTOFF_H", 26.0)
# a strike the count has passed by this little is not priced: the page can LOSE reports
# (an office withdraws one, SPC's filter merges two), which the history cannot show --
# it is rebuilt from the reports as issued and never falls. A judgment, not a fit: the
# rebuilt count runs 0.2-1.8% over SPC's own over a year (2015-2020).
PASSED_MARGIN = int(_env_f("IMM_TORNADO_PASSED_MARGIN", 3))
PASSED_MARGIN_SHARE = 0.03
# the model
SETTLE_LAGS = (-1, 0, 1, 2, 3)     # the page Kalshi reads: the one built this many days after the 1st
SEASON_STEPS = (45, 75, 120, 400)   # +/- days of the calendar a pool may reach, widened in turn
MIN_POOL = 25
MIN_GROWTH_POOL = 15
SIZE_EDGES = (1, 2, 4, 8, 16, 32)   # growth pools by the day's count now: 1, 2-3, 4-7, ... 32+
LEAD_BANDS = ((1,), (2,), (3,), (4, 5), (6, 7, 8))
SHIFT_DAYS = 21
N_SIMS = int(_env_f("IMM_TORNADO_SIMS", 10000))
SEED = 20261217
MAX_LEAD = 8

_MON = {m.upper(): i for i, m in enumerate(calendar.month_abbr) if m}
_MONTHS = {m: i for i, m in enumerate(calendar.month_name) if m}
# SIBLING SERIES (Jack 2026-12-17: "make sibling precip, snow, and tornado series
# autoquote too"): any series with TORNADO in its name (the bot's feed passes them
# as `extra_series`) is read too. A market in one is priced only when it is THIS
# contract under another name: the same rules sentence, the same ticker shape, and
# -- for a sibling -- rules that name SPC's page (SOURCE_WORDS). A state's count, a
# year's count or an EF-scale count is another contract: it does not parse, is not
# priced, and the bot stays out. IMM_TORNADO_SERIES_RE="" names no sibling.
_SERIES_RE_SPEC = os.environ.get("IMM_TORNADO_SERIES_RE", r"KX[A-Z0-9]*TORNADO[A-Z0-9]*")
SERIES_RE = re.compile(_SERIES_RE_SPEC) if _SERIES_RE_SPEC else None
SOURCE_WORDS = ("storm reports legend", "preliminary report summary")
_TICK_RE = re.compile(r"(KX[A-Z0-9]+)-(\d{2})([A-Z]{3})-(\d+(?:\.\d+)?)")
_RULE_RE = re.compile(r"preliminary number of tornadoes in (?P<mon>[A-Z][a-z]+) (?P<y>\d{4}) "
                      r"is above (?P<k>[\d,]+(?:\.\d+)?)")


def _log(msg: str) -> None:
    print(f"[tornado-fair] {msg}", flush=True)


# ---------------------------------------------------------------- the markets
def parse_market(m: dict) -> Optional[dict]:
    """{ticker, event, year, month, k, close} when the ticker, the rules text and the
    strike fields all say the same "more than K tornadoes in <month>", else None."""
    t = str(m.get("ticker") or "")
    mt = _TICK_RE.fullmatch(t)
    mr = _RULE_RE.search(str(m.get("rules_primary") or ""))
    if not mt or not mr or str(m.get("strike_type") or "") != "greater":
        return None
    if not is_series(mt.group(1)):
        return None
    if mt.group(1) not in SERIES:                # a sibling: its rules must name SPC's page
        src = str(m.get("rules_secondary") or "").lower()
        if not all(w in src for w in SOURCE_WORDS):
            return None
    year, month = 2000 + int(mt.group(2)), _MON.get(mt.group(3))
    try:
        k_rule = float(mr.group("k").replace(",", ""))
        k_tick = float(mt.group(4))
        k_api = float(m.get("floor_strike"))
        close = datetime.fromisoformat(str(m.get("close_time")).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if month is None or _MONTHS.get(mr.group("mon")) != month or int(mr.group("y")) != year:
        return None
    if not (k_rule == k_tick == k_api) or k_rule < 0:
        return None
    return {"ticker": t, "event": str(m.get("event_ticker") or ""), "year": year, "month": month,
            "k": k_rule, "close": close}


def is_series(series: str) -> bool:
    """KXTORNADO, or a sibling by name (SERIES_RE)."""
    s_ = (series or "").upper()
    return s_ in SERIES or bool(SERIES_RE and SERIES_RE.fullmatch(s_))


def list_markets(get_json: Callable, extra_series: Tuple[str, ...] = ()) -> List[dict]:
    out: List[dict] = []
    more = tuple(x for x in dict.fromkeys(str(e).upper() for e in extra_series or ())
                 if x not in SERIES and is_series(x))
    for s in tuple(SERIES) + more:
        cursor = None
        for _ in range(20):
            p = {"series_ticker": s, "status": "open", "limit": 1000}
            if cursor:
                p["cursor"] = cursor
            page = get_json("/markets", p) or {}
            items = page.get("markets") or []
            out += items
            cursor = page.get("cursor")
            if not cursor or not items:
                break
    return out


def foreign_series(markets: List[dict]) -> List[str]:
    """Sibling-named series with open markets none of which reads as this contract
    (the rules sentence): another contract that happens to share the name. The bot
    lets go of these (its other families may know them); a sibling whose markets DO
    read as this contract stays the family's, priced or not."""
    seen: Dict[str, bool] = {}
    for m in markets:
        s_ = str(m.get("ticker") or "").split("-")[0].upper()
        if s_ and s_ not in SERIES:
            seen[s_] = seen.get(s_, False) or bool(
                _RULE_RE.search(str(m.get("rules_primary") or "")))
    return sorted(s_ for s_, ok in seen.items() if not ok)


def month_days(year: int, month: int) -> List[date]:
    return [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)]


def next_month_first(year: int, month: int) -> date:
    return date(year + (month == 12), month % 12 + 1, 1)


# ---------------------------------------------------------------- the history
class History:
    """tornado_fair_history.json: per convective day with a tornado report, the
    filtered count as of each daily page after it (ages 0..A, then the final
    count); SPC's outlook state for every day at leads 1-8. A day not listed had
    no report. Only days up to `mature` (every age real) are drawn from."""

    def __init__(self, js: dict):
        self.A = int(js["A"])
        self.first = date.fromisoformat(js["first"])
        self.mature = date.fromisoformat(js["mature"])
        self.growth_first = date.fromisoformat(js.get("growth_first") or js["first"])
        self.counts: Dict[date, List[int]] = {
            date.fromisoformat(k): [int(x) for x in v] for k, v in js["counts"].items()}
        self.states: Dict[date, List[Optional[int]]] = {
            date.fromisoformat(k): list(v) for k, v in js["states"].items()}
        for v in self.counts.values():
            if len(v) != self.A + 2:
                raise ValueError("history: a day's counts are not A + 2 long")
        if self.mature < self.first:
            raise ValueError("history: empty span")
        self.days = [self.first + timedelta(days=i)
                     for i in range((self.mature - self.first).days + 1)]
        self._doy = {d: d.timetuple().tm_yday for d in self.days}
        self._pools: Dict[tuple, list] = {}

    def count(self, d: date, age: int) -> int:
        c = self.counts.get(d)
        if c is None or age < 0:                 # age < 0: the page was built before the day ended
            return 0
        return c[-1] if age > self.A else c[age]

    def state(self, d: date, lead: int) -> Optional[int]:
        s = self.states.get(d)
        return None if s is None else s[lead - 1]

    def in_season(self, d: date, ref_doy: int, reach: int) -> bool:
        gap = abs(self._doy[d] - ref_doy)
        return min(gap, 365 - gap) <= reach

    # -- pools (lists of past days) ------------------------------------------
    def state_pool(self, lead: int, level: int, ref: date, skip_year: Optional[int]
                   ) -> Tuple[List[date], int]:
        """Past days with outlook `level` at a lead in `lead`'s band, nearest
        season first: (days, the season reach used)."""
        band = next(b for b in LEAD_BANDS if lead in b)
        key = ("s", band, level, skip_year)
        if key not in self._pools:
            self._pools[key] = [(d, n) for d in self.days if d.year != skip_year
                                for n in band if self.state(d, n) == level]
        allp = self._pools[key]
        doy = ref.timetuple().tm_yday
        pool: List[date] = []
        for reach in SEASON_STEPS:
            pool = [d for d, _n in allp if self.in_season(d, doy, reach)]
            if len(pool) >= MIN_POOL:
                return pool, reach
        return pool, SEASON_STEPS[-1]

    def growth_pool(self, age: int, c: int, skip_year: Optional[int]) -> List[date]:
        """Past days whose count at `age` was the size of `c` (c >= 1)."""
        b = max(i for i, e in enumerate(SIZE_EDGES) if c >= e)
        key = ("g", min(age, self.A + 1), skip_year)
        if key not in self._pools:
            by: Dict[int, List[date]] = {i: [] for i in range(len(SIZE_EDGES))}
            for d in self.counts:
                if d.year == skip_year or not self.growth_first <= d <= self.mature:
                    continue
                x = self.count(d, age)
                if x >= 1:
                    by[max(i for i, e in enumerate(SIZE_EDGES) if x >= e)].append(d)
            self._pools[key] = by
        by = self._pools[key]
        pool = list(by[b])
        step = 1
        while len(pool) < MIN_GROWTH_POOL and step < len(SIZE_EDGES):
            for nb in (b - step, b + step):
                if 0 <= nb < len(SIZE_EDGES):
                    pool += by[nb]
            step += 1
        return pool

    def zero_pool(self, age: int, ref: date, skip_year: Optional[int]) -> List[date]:
        """Past days in `ref`'s season still at zero at `age` (late reports only)."""
        doy = ref.timetuple().tm_yday
        return [d for d in self.days
                if d.year != skip_year and d >= self.growth_first
                and self.in_season(d, doy, SEASON_STEPS[0]) and self.count(d, age) == 0]


_hist_cache: dict = {"mtime": None, "hist": None}


def load_history(path: str = HISTORY_FILE) -> History:
    mtime = os.path.getmtime(path)
    if _hist_cache["mtime"] != (path, mtime):
        with open(path, encoding="utf-8") as f:
            _hist_cache["hist"] = History(json.load(f))
        _hist_cache["mtime"] = (path, mtime)
    return _hist_cache["hist"]


# ---------------------------------------------------------------- the model
def simulate(hist: History, days: Sequence[date], page: Dict[date, int], page_date: date,
             live: Dict[date, int], running: date, states: Dict[date, Tuple[int, int]],
             strikes: Sequence[float], lags: Sequence[int] = SETTLE_LAGS,
             n: int = N_SIMS, seed: int = SEED, skip_year: Optional[int] = None,
             use_growth: bool = True, use_outlook: bool = True) -> dict:
    """P(the month's page count on the settlement morning > K) for each K.

    days       the month's convective days
    page       {day: count} for the days on the page (every day before page_date)
    page_date  the page's day: a day D on it has age (page_date - D) - 1
    live       {day: count now} for days begun but not on the page yet
    running    the convective day in progress (12Z to 12Z)
    states     {day: (lead, level)} from SPC's outlooks, the running day on
    `use_growth` / `use_outlook` False are the backtest's alternatives."""
    settle0 = next_month_first(days[0].year, days[0].month)
    rng = random.Random(seed)
    per_lag: List[Tuple[List[list], List[float]]] = []
    info = {"grown_days": 0, "outlook_days": 0, "climo_days": 0, "pools": {}}
    beyond: List[date] = []
    for li, lag in enumerate(lags):
        indep: List[list] = []
        beyond = []
        for d in days:
            age_s = (settle0 - d).days - 1 + lag          # its age on the settlement page
            if age_s < 0:                                 # that page is built before the day ends
                continue
            if d < page_date or (d < running and d in live):
                c = page[d] if d < page_date else live[d]
                age = (page_date - d).days - 1 if d < page_date else 0
                if not use_growth or age_s <= age:
                    indep.append([float(c)])
                elif c <= 0:
                    indep.append([float(hist.count(h, age_s))
                                  for h in hist.zero_pool(age, d, skip_year)] or [0.0])
                else:
                    pool = hist.growth_pool(age, c, skip_year)
                    indep.append([c * hist.count(h, age_s) / float(hist.count(h, age))
                                  for h in pool] or [float(c)])
                    if li == 0:
                        info["grown_days"] += 1
            elif use_outlook and d in states:
                lead, level = states[d]
                pool, reach = hist.state_pool(lead, level, d, skip_year)
                if not pool:
                    raise ValueError(f"no past day with outlook level {level} at lead {lead}")
                floor = float(live.get(d, 0))
                indep.append([max(floor, float(hist.count(h, age_s))) for h in pool])
                if li == 0:
                    info["outlook_days"] += 1
                    info["pools"][d.isoformat()] = {"lead": lead, "level": level,
                                                    "n": len(pool), "season": reach}
            else:
                beyond.append(d)
        blocks: List[float] = []
        if beyond:
            span = (beyond[-1] - beyond[0]).days
            for y in range(hist.first.year, hist.mature.year + 1):
                if y in (skip_year, beyond[0].year):
                    continue
                for s in range(-SHIFT_DAYS, SHIFT_DAYS + 1):
                    try:
                        b0 = beyond[0].replace(year=y) + timedelta(days=s)
                    except ValueError:                     # Feb 29
                        b0 = beyond[0].replace(year=y, day=28) + timedelta(days=s)
                    if b0 < hist.first or b0 + timedelta(days=span) > hist.mature:
                        continue
                    if skip_year is not None and skip_year in (b0.year, (b0 + timedelta(days=span)).year):
                        continue
                    blocks.append(float(sum(
                        hist.count(b0 + (d - beyond[0]),
                                   (settle0 - d).days - 1 + lag) for d in beyond)))
            if not blocks:
                raise ValueError("no past stretch of the calendar to draw from")
        per_lag.append((indep, blocks))
    info["climo_days"] = len(beyond)
    totals: List[int] = []
    for _ in range(n):
        indep, blocks = per_lag[int(rng.random() * len(per_lag))]
        x = blocks[int(rng.random() * len(blocks))] if blocks else 0.0
        for vals in indep:
            x += vals[0] if len(vals) == 1 else vals[int(rng.random() * len(vals))]
        ix = int(x)
        if x - ix > 1e-9 and rng.random() < x - ix:       # a grown count is whole: round by chance
            ix += 1
        totals.append(ix)
    totals.sort()
    floor_now = sum(page.get(d, 0) for d in days if d < page_date) + sum(
        c for d, c in live.items() if d >= page_date and d in set(days))
    out = {"p": {}, "n": n, "mean": round(sum(totals) / float(n), 2), "count_now": floor_now,
           "p10": totals[int(0.10 * n)], "p50": totals[int(0.50 * n)], "p90": totals[int(0.90 * n)],
           **info}
    for k in strikes:
        out["p"][k] = sum(1 for t in totals if t > k) / float(n)
    return out


# ---------------------------------------------------------------- the inputs
def http_get(url: str) -> Tuple[int, dict, bytes]:
    """(status, headers, body); 404 is returned, anything else unreadable raises."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/ld+json, */*"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
            return r.status, dict(r.headers.items()), r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, {}, b""
        raise


def read_page(year: int, month: int, fetch: Callable = http_get) -> dict:
    """{total, daily {day: n}, built}: the month's page data. A month the page has no file
    for yet (404, the 1st before the first rebuild) is an empty page built now."""
    mon = calendar.month_abbr[month].upper()
    status, headers, body = fetch(PAGE_URL.format(year=year, mon=mon))
    if status == 404:
        return {"total": 0, "daily": {}, "built": None}
    js = json.loads(body.decode("utf-8"))
    daily: Dict[date, int] = {}
    for k, v in (js.get("daily") or {}).items():
        if len(k) == 4 and k.isdigit() and int(k[:2]) == month:
            daily[date(year, month, int(k[2:]))] = int(v["torn"])
    total = int(js["torn"])
    if total != sum(daily.values()):
        raise ValueError(f"page total {total} is not the sum of its days {sum(daily.values())}")
    lm = next((v for k, v in headers.items() if k.lower() == "last-modified"), None)
    if not lm:
        raise ValueError("page has no Last-Modified")
    return {"total": total, "daily": daily, "built": parsedate_to_datetime(lm).astimezone(timezone.utc)}


def read_live(day: date, now: datetime, fetch: Callable = http_get) -> int:
    """The filtered tornado reports on file for a convective day not on the page yet."""
    status, _h, body = fetch(LIVE_URL.format(ymd=day.strftime("%y%m%d")))
    if status == 404:
        start = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)
        if (now - start).total_seconds() <= LIVE_GRACE_H * 3600:
            return 0
        raise ValueError(f"no report file for {day}")
    lines = [ln for ln in body.decode("utf-8", "replace").splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("Time,"):
        raise ValueError(f"report file for {day} not understood")
    return len(lines) - 1


_PTS_VALID = re.compile(r"VALID TIME (\d{2})(\d{2})(\d{2})Z - (\d{2})(\d{2})(\d{2})Z")
_PTS_DAY = re.compile(r"OUTLOOK POINTS DAY (\d)")
_PTS_SECTION = re.compile(r"^\.\.\. ([A-Z ]+?) \.\.\.\s*$")
_CAT_LEVEL = {"TSTM": 0, "MRGL": 1, "SLGT": 2, "ENH": 3, "MDT": 4, "HIGH": 4}


def _prob_level(p: float) -> int:
    return 4 if p >= 0.15 else 3 if p >= 0.10 else 2 if p >= 0.05 else 1 if p >= 0.02 else 0


def parse_pts(text: str, issued: datetime) -> Dict[date, Tuple[int, int]]:
    """{convective day: (lead, level)} from one SPC outlook points product.
    Day 1: the tornado probability (0 under 2%, 1 2%, 2 5%, 3 10%, 4 15%+);
    Day 2-3: the category (0 none or thunder, 1 MRGL, 2 SLGT, 3 ENH, 4 MDT/HIGH);
    Day 4-8: the severe area (0 none, 1 15%, 2 30%). Raises when not understood."""
    mv = _PTS_VALID.search(text)
    if not mv:
        raise ValueError("outlook product has no VALID TIME")
    dd, hh, mm = int(mv.group(1)), int(mv.group(2)), int(mv.group(3))
    start = None
    for back in (0, 1, -1):                      # the valid day is in the issue month or next to it
        y, mo = issued.year, issued.month + back
        if mo < 1:
            y, mo = y - 1, 12
        if mo > 12:
            y, mo = y + 1, 1
        try:
            cand = datetime(y, mo, dd, hh, mm, tzinfo=timezone.utc)
        except ValueError:
            continue
        if abs((cand - issued).total_seconds()) <= 9 * 86400 and (
                start is None or abs(cand - issued) < abs(start - issued)):
            start = cand
    if start is None:
        raise ValueError("outlook VALID TIME not near its issue time")
    first_day = (start - timedelta(hours=12)).date()
    sections: Dict[int, Dict[str, List[str]]] = {}
    day_n: Optional[int] = None
    sec: Optional[str] = None
    for raw in text.splitlines():
        line = raw.rstrip()
        md = _PTS_DAY.search(line)
        if md:
            day_n, sec = int(md.group(1)), None
            sections.setdefault(day_n, {})
            continue
        ms = _PTS_SECTION.match(line)
        if ms and day_n is not None:
            sec = ms.group(1).strip()
            sections[day_n].setdefault(sec, [])
            continue
        if line.strip() == "&&":
            sec = None
            continue
        if sec is not None and day_n is not None and line and not line[0].isspace():
            sections[day_n][sec].append(line.split()[0])
    if not sections:
        raise ValueError("outlook product has no DAY section")
    out: Dict[date, Tuple[int, int]] = {}
    base = min(sections)
    for n, secs in sections.items():
        if n == 1:
            labels = secs.get("TORNADO")
            if labels is None:
                raise ValueError("Day 1 product has no TORNADO section")
            probs = []
            for lb in labels:
                try:
                    probs.append(float(lb))
                except ValueError:
                    continue                      # SIGN and the like
            level = _prob_level(max(probs)) if probs else 0
        elif n in (2, 3):
            labels = secs.get("CATEGORICAL")
            if labels is None:
                raise ValueError(f"Day {n} product has no CATEGORICAL section")
            unknown = [lb for lb in labels if lb not in _CAT_LEVEL]
            if unknown:
                raise ValueError(f"Day {n} category {unknown[0]!r} not understood")
            level = max([_CAT_LEVEL[lb] for lb in labels] + [0])
        elif 4 <= n <= MAX_LEAD:
            labels = secs.get("ANY SEVERE")
            if labels is None:
                raise ValueError(f"Day {n} product has no ANY SEVERE section")
            probs = [float(lb) for lb in labels]
            level = 0 if not probs else 2 if max(probs) >= 0.30 else 1 if max(probs) >= 0.15 else 0
        else:
            continue
        out[first_day + timedelta(days=n - base)] = (n, level)
    return out


_pts_cache: Dict[str, Dict[date, Tuple[int, int]]] = {}


def read_outlooks(now: datetime, fetch: Callable = http_get
                  ) -> Tuple[Dict[date, Tuple[int, int]], Dict[str, datetime]]:
    """({day: (lead, level)} -- the shortest lead, then the newest product --,
    {product: its newest issue time}) from SPC's Day 1, 2, 3 and 4-8 products."""
    best: Dict[date, Tuple[int, datetime, int]] = {}
    newest: Dict[str, datetime] = {}
    for loc, _max_age in PRODUCTS:
        status, _h, body = fetch(PTS_LIST.format(loc=loc))
        if status != 200:
            raise ValueError(f"outlook list {loc}: status {status}")
        items = []
        for it in json.loads(body.decode("utf-8")).get("@graph") or []:
            try:
                items.append((datetime.fromisoformat(str(it["issuanceTime"])), str(it["id"])))
            except (KeyError, ValueError):
                continue
        items.sort(reverse=True)
        if not items:
            raise ValueError(f"outlook list {loc} is empty")
        newest[loc] = items[0][0]
        for i, (issued, pid) in enumerate(items):
            if i and (now - issued).total_seconds() > PRODUCT_LOOKBACK_H * 3600:
                break
            if pid not in _pts_cache:
                st, _h2, b2 = fetch(PTS_ITEM.format(pid=pid))
                if st != 200:
                    raise ValueError(f"outlook product {loc} {pid}: status {st}")
                parsed = parse_pts(str(json.loads(b2.decode("utf-8"))["productText"]), issued)
                if len(_pts_cache) > 400:
                    _pts_cache.clear()
                _pts_cache[pid] = parsed
            for day, (lead, level) in _pts_cache[pid].items():
                cur = best.get(day)
                if cur is None or (lead, -issued.timestamp()) < (cur[0], -cur[1].timestamp()):
                    best[day] = (lead, issued, level)
    return {d: (v[0], v[2]) for d, v in best.items()}, newest


# ---------------------------------------------------------------- the holds
def hold_reason(now: datetime, page: dict, live: Dict[date, int], running: date,
                states: Dict[date, Tuple[int, int]], newest: Dict[str, datetime],
                days: Sequence[date]) -> str:
    """'' when the month may be priced, else why not (see HOLDS above)."""
    built = page.get("built")
    if built is not None and (now - built).total_seconds() > PAGE_MAX_AGE_H * 3600:
        return f"SPC's page was last rebuilt {built:%m/%d %H:%MZ}"
    for loc, max_age in PRODUCTS:
        at = newest.get(loc)
        if at is None:
            return f"no {loc} outlook read"
        if (now - at).total_seconds() > max_age * 3600:
            return f"the {loc} outlook is from {at:%m/%d %H:%MZ}"
    today = now.date()
    if (now.hour, now.minute) >= MORNING_FROM_UTC:
        since = datetime(today.year, today.month, today.day, *MORNING_ISSUED_FROM_UTC,
                         tzinfo=timezone.utc)
        late = [loc for loc, _a in PRODUCTS if newest[loc] < since]
        if late:
            return "the morning outlooks are not all in (" + ", ".join(late) + ")"
    for d in (running, running + timedelta(days=1)):
        st = states.get(d)
        if st is not None and st[0] == 1 and st[1] >= ACTIVE_LEVEL and d in days:
            return f"active day {d:%m/%d}: SPC's Day 1 tornado probability is 5% or more"
    if running in days and live.get(running, 0) > 0:
        return f"active day {running:%m/%d}: {live[running]} tornado report(s) so far"
    if running not in states:
        return f"no Day 1 outlook for the running day {running:%m/%d}"
    seen = dict(page.get("daily") or {})
    seen.update(live)
    for d in days:
        if seen.get(d, 0) >= BIG_DAY and (now.date() - d).days <= BIG_HOLD_DAYS:
            return (f"{d:%m/%d} had {seen[d]} tornado reports {(now.date() - d).days} days ago: "
                    f"its count is still filling in ({BIG_HOLD_DAYS} days)")
    return ""


# ---------------------------------------------------------------- the file
def _record_page(page: dict, record_dir: str) -> None:
    """Append each new page (by its rebuild time) to tornado_page_<year>.jsonl."""
    built = page.get("built")
    if built is None or not record_dir:
        return
    path = os.path.join(record_dir, f"tornado_page_{built.year}.jsonl")
    stamp = built.strftime("%Y-%m-%dT%H:%M:%SZ")
    month = min(page["daily"]).strftime("%Y-%m") if page["daily"] else ""
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f.readlines()[-40:]:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if row.get("built") == stamp and row.get("month") == month:
                        return
        os.makedirs(record_dir, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"built": stamp, "month": month, "total": page["total"],
                                "daily": {d.isoformat(): n for d, n in sorted(page["daily"].items())
                                          if n}}) + "\n")
    except OSError as e:
        _log(f"page record not written: {e}")


_sim_cache: Dict[str, tuple] = {}


def passed_margin(count_now: int) -> int:
    """How far over a strike the count must be before the strike is priced as passed."""
    return max(PASSED_MARGIN, int(-(-count_now * PASSED_MARGIN_SHARE // 1)))


def build(markets: List[dict], now: datetime, fetch: Callable = http_get,
          hist: Optional[History] = None, record_dir: str = RECORD_DIR
          ) -> Tuple[Dict[str, dict], Dict[str, dict], str]:
    """(priced markets, per-event notes, why some or none were not priced)."""
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    specs: Dict[str, List[dict]] = {}
    skipped: Dict[str, int] = {}

    def skip(why: str, n: int = 1) -> None:
        skipped[why] = skipped.get(why, 0) + n

    for m in markets:
        spec = parse_market(m)
        if spec is None:
            skip("rules not understood")
        elif (spec["close"] - now).total_seconds() < CUTOFF_H * 3600:
            skip(f"inside {CUTOFF_H:g} h of the close")
        else:
            specs.setdefault(spec["event"], []).append(spec)
    out: Dict[str, dict] = {}
    events: Dict[str, dict] = {}
    if not specs:
        return out, events, "; ".join(f"{k} x{v}" for k, v in sorted(skipped.items()))
    if hist is None:
        hist = load_history()
    running = (now - timedelta(hours=12)).date()
    states, newest = read_outlooks(now, fetch)
    for ev, group in sorted(specs.items()):
        year, month = group[0]["year"], group[0]["month"]
        if any((g["year"], g["month"]) != (year, month) for g in group):
            skip(f"{ev}: its markets name different months", len(group))
            continue
        days = month_days(year, month)
        note: dict = {"month": f"{year}-{month:02d}"}
        events[ev] = note
        try:
            if running < days[0]:                       # the month has not begun: nothing on a page
                page = {"total": 0, "daily": {}, "built": None}
                page_date = days[0]
            else:
                page = read_page(year, month, fetch)
                if page["built"] is None:               # no file yet for a month under way
                    page_date = days[0]
                    if running > days[0] or now.hour >= PAGE_HOUR + 2:
                        raise ValueError("SPC has no page for the month yet")
                else:
                    page_date = (page["built"] - timedelta(hours=12)).date()
                    _record_page(page, record_dir)
            live = {d: read_live(d, now, fetch) for d in days if page_date <= d <= running}
            why = hold_reason(now, page, live, running, states, newest, days)
        except Exception as e:  # noqa: BLE001
            why = f"unreadable ({type(e).__name__}: {str(e)[:100]})"
            note["hold"] = why
            skip(f"{ev}: {why}", len(group))
            continue
        on_page = {d: page["daily"].get(d, 0) for d in days if d < page_date}
        note.update({"page_built": page["built"].strftime("%Y-%m-%dT%H:%M:%SZ") if page["built"] else None,
                     "page_total": page["total"], "live": {d.isoformat(): c for d, c in live.items()},
                     "outlook": {d.isoformat(): list(s) for d, s in sorted(states.items()) if d in days},
                     "hold": why})
        if why:
            skip(f"{ev}: {why}", len(group))
            continue
        try:
            ahead = {d: s for d, s in states.items() if d >= running}
            strikes = sorted({g["k"] for g in group})
            # the draw is seeded, so the same inputs give the same fair: one simulation
            # per change of the page, the live counts, the outlooks or the day
            key = (tuple(sorted(on_page.items())), page_date, tuple(sorted(live.items())),
                   running, tuple(sorted(ahead.items())), tuple(strikes))
            got = _sim_cache.get(ev)
            if got is None or got[0] is not hist or got[1] != key:
                got = (hist, key, simulate(hist, days, on_page, page_date, live, running,
                                           ahead, strikes))
                _sim_cache[ev] = got
            sim = got[2]
        except Exception as e:  # noqa: BLE001
            note["hold"] = f"model failed ({type(e).__name__}: {str(e)[:100]})"
            skip(f"{ev}: {note['hold']}", len(group))
            continue
        note.update({k: sim[k] for k in ("count_now", "mean", "p10", "p50", "p90", "grown_days",
                                         "outlook_days", "climo_days", "pools")})
        margin = passed_margin(sim["count_now"])
        for g in group:
            if 0 < sim["count_now"] - g["k"] <= margin:
                skip(f"{ev}: the count ({sim['count_now']}) is within {margin} over a strike")
                continue
            out[g["ticker"]] = {"p": round(sim["p"][g["k"]], 4), "event": ev, "fetched_at": stamp,
                                "k": g["k"], "count_now": sim["count_now"], "mean": sim["mean"]}
    return out, events, "; ".join(f"{k} x{v}" for k, v in sorted(skipped.items()))


def write_files(out_path: str, get_json: Callable, now: Optional[datetime] = None,
                fetch: Callable = http_get, hist: Optional[History] = None,
                record_dir: Optional[str] = None,
                extra_series: Tuple[str, ...] = ()) -> Tuple[int, int, str]:
    """Build and write OUT; (events priced, markets priced, why some or none were not).
    A failed Kalshi read raises: no new file."""
    now = now or datetime.now(timezone.utc)
    markets = list_markets(get_json, extra_series)
    if record_dir is None:
        record_dir = os.path.join(os.path.dirname(out_path) or ".", "tornado_record")
    priced, events, why = build(markets, now, fetch, hist, record_dir)
    payload = {"generated_at": now.isoformat(),
               "model": {"sims": N_SIMS, "settle_lags": list(SETTLE_LAGS), "big_day": BIG_DAY,
                         "big_hold_days": BIG_HOLD_DAYS, "cutoff_h": CUTOFF_H},
               "listed": len(markets), "why_not": why, "events": events, "markets": priced,
               "foreign_series": foreign_series(markets)}
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    os.replace(tmp, out_path)
    return len({e["event"] for e in priced.values()}), len(priced), why


def _kalshi_get(path: str, params: dict) -> dict:
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get  # noqa: E402
    return kalshi_get(path, params, prefer="signed")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write", help="price every open tornado market into --out")
    w.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    if a.cmd == "write":
        n_ev, n_mk, why = write_files(a.out, _kalshi_get)
        print(f"{n_ev} events, {n_mk} markets priced" + (f"; not priced: {why}" if why else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
