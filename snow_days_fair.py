#!/usr/bin/env python3
"""Snow-day count fair values for incentive_mm's KXSNOWDAYS gate.

Jack 2026-11-14: "KXSNOWDAYS-01DEC26-01APR27, KXRAINTHANKSGIVING-26NOV26 (and
rain/snow markets generally) should have fair value calculations and
auto-quoted when they come online. these come online later today".

THE CONTRACT (SNOWDAYSSCALAR). KXSNOWDAYS-01DEC26-01APR27-<CITY>, one market
per city, is a SCALAR: "Each Yes contract pays according to a Directional
linear payout from $0.00 at 0 qualifying days to $1.00 at 4 days, capped at
$0.00-$1.00 and rounded down once to $0.01 based on the number of days
between December 1, 2026 and April 1, 2027 with at least 0.1 inches of
official daily snowfall in Atlanta (Hartsfield-Jackson Atlanta International
Airport, KATL)". The days are local STANDARD time ("Days run midnight-midnight
in EST (UTC-05:00), fixed standard time; dates are inclusive"), a trace is
zero, NO pays $1 minus YES. The range differs by city (custom_strike's
scalar_floor / scalar_cap: Atlanta 0-4, Boston 11-31); prices tick in tenths
of a cent (deci_cent), which the bot's whole cents fit.

THE FAIR, before the season: the station's CLIMATOLOGY. ACIS daily snowfall
at the station the rules name (its ICAO; the threaded city record "<code>thr"
when the airport's own is short, as snow_monthly_fair does for Denver),
counted over the same window in each of the last HIST_SEASONS seasons (a
season with more than MAX_MISSING_DAYS missing days is dropped, the rest of
its missing days read as no snow). Fewer than MIN_SEASONS complete -> no fair
(the gate stands it aside). Each (station, window, threshold) history is read
once and kept in the file's "hist" for HIST_TTL_DAYS.

THE FAIR = the mean payout over the last FAIR_SEASONS (10) of those seasons
(Jack 2026-11-15: "Yes, last 10"). At the 11/15 program start the 40-season
mean sat a median 11c over the other maker's book mid (Boston +20, New York
+18): snow days have thinned, and the last 10 seasons matched the book
(median +1.6c, mean gap 6.7c). The window is calendar seasons: a dropped one
is not replaced by an older one, and fewer than FAIR_MIN_SEASONS complete of
the last FAIR_SEASONS -> no fair. Each market row keeps the full-history
mean as "p_all" / "seasons_all" for reference.

IN SEASON (Jack 2026-12-02: "Do this task here", the in-season fair for the
weekly programs Kalshi lists mid-season: 12/03-12/10 $4,070 over 22 markets).
From the window's first local day a market is priced as
    N = COUNTED + TODAY at 0 + the FORECAST DAYS + the REST
  - COUNTED: the station's official daily snowfall this season (ACIS, the
    CLI's record, the history's own station id) from the first day through
    yesterday (local standard time). Every one of those days must be read:
    one still missing -> no fair. A day ACIS has not posted is read from the
    NWS daily climate report itself (the market station's CLI, as IEM parses
    it) once a report issued after that day ended has it (the day's own
    afternoon CLI is a partial day): ACIS lags the CLI by hours -- on 12/03
    ACIS still had Dec 2 missing at 12 of 23 stations at 12:24Z, their CLIs
    out 05:53Z-11:50Z -- and each city stood aside from its local midnight
    until ACIS posted. ACIS's own number wins once it posts.
    IMM_SNOW_DAYS_CLI_FILL=0: ACIS only.
  - TODAY (the GUARD_DAYS = 1 guarded day) counts 0 -- and the market is
    priced ONLY while that is safe to assume (THE SNOW GUARD): snow forecast
    or reported today stands it aside (Jack 2026-12-03: "why not count them
    but stand aside if snow is forecast on the current day"). Until 12/03 the
    guard held today AND the next two days at 0, so a storm two days out
    stood the city aside instead of being priced.
  - THE FORECAST DAYS (Jack 2026-12-03: "can you not look out further than 3
    days for real forecast?"): the next FORECAST_DAYS (10) local days, each
    at its chance of counting from the National Blend EXTENDED run (NBE,
    12-hour periods to ~day 11): the newest fresh run that covers the whole
    day. The NBE text now comes twice a day, 00Z and 12Z, its first period
    ending 24 h out (the 2020-26 archive: 01/07/13/19Z, 23 h out), so from the
    00Z run until local midnight only the 12Z run before it covers tomorrow:
    fetch_blend reads that run too. (THE BLEND FROM NOAA, 2026-12-16: the runs
    are NOAA's own 01/07/13/19Z updates, the fit's 13Z among them, each first
    period 17-23 h out; the update 12 h before the newest still covers
    tomorrow.) Over the periods overlapping the day,
    each weighted by its overlap w, q = 1 - prod(1 - w x PoP12 x P(snow |
    precip)) and snow = sum(w x S12) (tenths of an inch; -99 = missing,
    read as 0), then per lead L
        logit P = a_L + b_L logit(c) + g_L logit(q) + h_L log1p(snow / thr)
    -- the 12/03 fair. SINCE 2026-12-15 (FORECAST ALONE, below FORECAST_COEF):
    q = 1 - prod(1 - w x psn), psn the plain chance of snow (PSN PLAIN), and
        logit P = a_L + g_L logit(q) + h_L log1p(snow / thr)
    with no climatology term. The 12/03 notes follow.
    with L the fit's lead for the day off ITS run (run_lead: the fit read the
    13Z run on day D, so day D+L began 24L - 13 - utc_off hours after it; a
    00Z run reads a day as a lead later than its 12h-fresher age, the
    cautious side) and c the station's share of qualifying days within +-15 days of the
    date over the REST seasons (FORECAST_COEF, fit on the IEM archive of NBE
    runs, 2020-21 .. 2025-26, 23 stations, 123,457 station-day-leads, the
    run at 11:00 local less 2 h; scratchpad nbe_cal/). Scored one winter
    held out at a time, the Brier skill over that climatology runs 46% at
    day 1, 42 / 38 / 31 / 24 / 19 / 13 / 9 / 6% to 3% at day 10; reliable to
    ~70%, a little high above it (0.85 called -> 0.75 seen, days 1-3). The
    days are counted as independent (a Poisson-binomial), fully covered
    days only; no fresh NBE run -> no fair (fails closed). On every
    decision day Dec 1 - Feb 28 of those winters the next 10 days' error ran
    8.5c RMSE against 10.4c for the guarded zeros + climatology (storms
    coming: 9.2c against 13.8c, which ran 7c low), the whole fair 22.9c
    against 23.7c. IMM_SNOW_DAYS_FORECAST_DAYS=0 with
    IMM_SNOW_DAYS_GUARD_DAYS=3 is the 12/02 fair.
  - REST: the remaining days' count in each of the last FAIR_SEASONS seasons
    (each season's qualifying days kept by offset in the history, "qdays").
THE SNOW GUARD (any one trips it, and the market goes to "missing": the gate
stands it aside and its orders come down):
  - the National Blend over [now, the end of the last guarded day]: the short
    range (NBS, 6-hour periods) and beyond its reach the extended (NBE, 12-hour
    periods); a period whose chance of snow (psn: PSN PLAIN) reaches GUARD_P
    (5%) or that forecasts any snowfall. No run, a run older than its
    *_MAX_AGE_H, or periods that do not cover the span -> tripped.
  - today's observations at the station (the IEM's ASOS archive, routine and
    special reports since local midnight): snow, sleet or ice in the present
    weather (SN/SG/PL/GS/UP), or precipitation at SNOW_TEMP_F (35F) or below
    -- today may already count. No report in the last OBS_MAX_AGE_MIN -> tripped.
WHAT IT KNOWS (the scratchpad backtest, 293 city-seasons 2012-13 .. 2024-25,
the 23 cities' stations, thresholds and ranges; counted + the 10 seasons'
rest, no forecast): RMSE 31.7c at Dec 1 (the pre-season fair), 29.2c Dec 15,
28.2c Jan 1, 22.3c Feb 1, 9.7c Mar 1, 5.3c Mar 15; mean error +6.3c falling to
+0.4c. On the live DEC books (12/02 20:40Z, today + 2 days guarded) the fair
sat a median -1.5c from the book mid, 19 of 23 within the gate's 10c band
(Portland +21c: an El Nino winter the climatology does not know).
IMM_SNOW_DAYS_IN_SEASON=0 restores the pre-season-only file (no in-season
rows: "the season started").

AUTO-ENROLL (Jack 2026-10-31's "make sure new markets with 'RAIN', 'TEMP', etc
are always considered for auto-quoting"). Every DISCOVER_SECS Kalshi's weather
category is listed and each SNOW-named series no other snow family claims
(KX<CITY>SNOWM monthlies, KX<RESORT>SNOW resorts, Big Sky) is read on its open
markets: one whose markets parse as this contract (parse_market) joins
("series" in the file, which enrolls it in the bot), at least half of them: a
market that does not read is left out alone ("skipped" in the joined row, no
fair, so the bot's gate stands it aside), never the whole series with it (Jack
2026-12-19, "fix the root issue for next time": one new city had taken the 32
others of the precipitation counts dark). One that does not waits
RETRY_SECS ("rejected", with why), one with no open market yet only until
the next pass (2026-11-26: Kalshi creates a series before its markets open;
rain_wknd_fair's LISTED BEFORE IT OPENS).

Writes SNOW_DAYS_FILE for incentive_mm in the weather loaders' shape: markets
{ticker: {p, event, fetched_at, ...}}, missing {ticker: why}.

Standalone:  python snow_days_fair.py [--out path]
"""

import argparse
import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import requests

import nbm_text

STATUS_DIR = os.environ.get(
    "IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")
SNOW_DAYS_FILE = os.path.join(STATUS_DIR, "snow_days_fair.json")
SERIES = tuple(s.strip() for s in os.environ.get(
    "IMM_SNOW_DAYS_SERIES", "KXSNOWDAYS").split(",") if s.strip())
AUTO_ENABLE = os.environ.get("IMM_SNOW_DAYS_AUTO", "1") == "1"
KALSHI_API = os.environ.get("IMM_SNOW_DAYS_KALSHI_URL",
                            "https://api.elections.kalshi.com/trade-api/v2")
ACIS_URL = "https://data.rcc-acis.org/StnData"
SERIES_CATEGORY = "Climate and Weather"
HIST_SEASONS = int(os.environ.get("IMM_SNOW_DAYS_SEASONS", "40"))
MIN_SEASONS = 25
FAIR_SEASONS = int(os.environ.get("IMM_SNOW_DAYS_FAIR_SEASONS", "10"))
FAIR_MIN_SEASONS = int(os.environ.get("IMM_SNOW_DAYS_FAIR_MIN", "8"))
MAX_MISSING_DAYS = 3
HIST_TTL_DAYS = 7.0
HIST_RETRY_SECS = 6 * 3600
MAX_HIST_READS = 40          # new ACIS reads a pass
EVENTS_TTL_SECS = 3600
DISCOVER_SECS = 3600
RETRY_SECS = 6 * 3600
NO_OPEN_MARKET = "no open market"     # read again at every pass, not after RETRY_SECS
# IN SEASON (THE SNOW GUARD)
IN_SEASON = os.environ.get("IMM_SNOW_DAYS_IN_SEASON", "1") == "1"
# today only since 2026-12-03 (was today + 2: "stand aside if snow is
# forecast on the current day"); the days after are FORECAST DAYS
GUARD_DAYS = max(1, int(os.environ.get("IMM_SNOW_DAYS_GUARD_DAYS", "1")))
# the next local days priced off the Blend extended run (0 = none: the rest
# starts after the guarded days)
FORECAST_DAYS = max(0, int(os.environ.get("IMM_SNOW_DAYS_FORECAST_DAYS", "10")))
# logit P(day counts) = a + b logit(climatology) + g logit(q) + h log1p(snow / thr),
# per lead (local days ahead); fit 2026-12-03 on the IEM NBE archive 2020-26
FORECAST_COEF: Dict[int, Tuple[float, float, float, float]] = {
    1: (-0.8341, 0.3315, 0.5492, 1.4048), 2: (-0.8256, 0.4038, 0.4947, 1.3528),
    3: (-0.7359, 0.3829, 0.5329, 1.1024), 4: (-0.8292, 0.3410, 0.5209, 0.9694),
    5: (-0.9900, 0.3250, 0.4705, 0.9306), 6: (-1.0213, 0.3560, 0.4135, 0.9367),
    7: (-1.0513, 0.4238, 0.3216, 0.9008), 8: (-0.9922, 0.4629, 0.2803, 0.7834),
    9: (-1.0822, 0.4564, 0.2408, 0.6918), 10: (-0.9391, 0.4903, 0.2184, 0.4840)}
# FORECAST ALONE (Jack 2026-12-15: "for weather markets, use forecast when its
# available (11 days), instead of any blending", then "Yes, switch them"): a
# forecast day is priced off the Blend alone, no climatology term,
#     logit P = a_L + g_L logit(q) + h_L log1p(snow / thr)
# with q = 1 - prod(1 - w x psn) -- psn read as the plain chance of snow (PSN
# PLAIN below). Refit 2026-12-15 on the NBE 13Z runs (IEM archive) at the 23
# stations, Dec 1 - Apr 1 of 2023-24 .. 2025-26 (the winters since NBM v4.1:
# before it psn was P(snow | precipitation), and FORECAST_COEF above was fit on
# 2020-26, both meanings), 84,320 station-day-leads, base rate 5.8%. Brier,
# leave-one-winter-out, this model / FORECAST_COEF as shipped / the climatology:
#   day 1 0.0302 / 0.0305 / 0.0530   day 2 0.0326 / 0.0330   day 3 0.0344 / 0.0344
#   day 4 0.0374 / 0.0381            day 5 0.0396 / 0.0414   day 6 0.0426 / 0.0441
#   day 7 0.0455 / 0.0463            day 8 0.0472 / 0.0481   day 9 0.0488 / 0.0497
#   day 10 0.0505 / 0.0512 / 0.0530 (skill over the climatology 43% at day 1 to
# 5% at day 10); mean p 0.058-0.059 against 0.058 seen at every lead.
# IMM_SNOW_DAYS_CLIM_INPUT=1 brings back FORECAST_COEF and its q (PoP x psn).
CLIM_INPUT = os.environ.get("IMM_SNOW_DAYS_CLIM_INPUT", "0") == "1"
FORECAST_COEF_ALONE: Dict[int, Tuple[float, float, float]] = {
    1: (-1.8025, 0.6211, 1.5114), 2: (-1.2823, 0.6855, 1.0271), 3: (-1.2718, 0.7193, 0.7806),
    4: (-1.1350, 0.7835, 0.6294), 5: (-1.1205, 0.8154, 0.6421), 6: (-1.0537, 0.7938, 0.6008),
    7: (-1.1740, 0.7159, 0.6323), 8: (-1.0982, 0.7279, 0.5626), 9: (-1.1724, 0.6714, 0.5453),
    10: (-1.1339, 0.6515, 0.5058)}
# PSN PLAIN (2026-12-15, found refitting FORECAST ALONE). Since NBM v4.1 (early
# 2023) the Blend's psn is the plain chance of snow, at most the PoP (the IEM
# archive: psn > PoP + 5 on 0-2% of periods since Feb 2023, on 12-56% of winter
# periods before; the live NBS and NBE rows on 12/15: 7 of 276 and 13 of 966).
# Read as P(snow | precipitation), PoP x psn counted the PoP twice: on 12/15
# the guard read Nashville clear while the NBS gave 17% snow from 21Z. A
# period's risk is now psn itself (a missing psn: the PoP, read as snow), for
# THE SNOW GUARD and the forecast days. IMM_SNOW_DAYS_PSN_PLAIN=0: the guard
# reads PoP x psn again.
PSN_PLAIN = os.environ.get("IMM_SNOW_DAYS_PSN_PLAIN", "1") != "0"
FORECAST_SNOW_SCALE = 0.1    # the Blend's S12: tenths of an inch
CLIM_HALF_WINDOW = 15        # the climatology's +- days around the date
P_EPS = 0.002                # the logits' clip
GUARD_P = float(os.environ.get("IMM_SNOW_DAYS_GUARD_P", "0.05"))
SNOW_TEMP_F = 35.0
NBS_MAX_AGE_H = 8.0          # the short-range blend runs hourly
NBE_MAX_AGE_H = 30.0         # the extended: the IEM's twice a day (00Z, 12Z); NOAA's four (nbm_text)
NBE_PRIOR_H = 12             # fetch_blend also reads the extended run this much older
FORECAST_TTL_SECS = 1800     # a station's blend runs are read again after this
OBS_MAX_AGE_MIN = 90         # the newest ASOS report at the station
SEASON_TTL_SECS = 3600       # a station's season read, once complete through yesterday
# a day ACIS has not posted, from the NWS daily climate report (2026-12-03)
CLI_FILL = os.environ.get("IMM_SNOW_DAYS_CLI_FILL", "1") == "1"
CLI_TTL_SECS = 1800          # a station's climate reports, read again while a day is short
IEM_ASOS_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
IEM_MOS_URL = "https://mesonet.agron.iastate.edu/api/1/mos.json"
IEM_CLI_URL = "https://mesonet.agron.iastate.edu/json/cli.py"
IEM_GAP_SECS = 1.0
_iem_last = [0.0]
# present-weather tokens of falling snow, sleet or ice and unknown precipitation
# (snow_monthly_fair's SNOWING rule)
_SNOW_WX_RE = re.compile(r"(SN|SG|PL|GS|UP)")
HTTP_TIMEOUT = 30
USER_AGENT = "KL-IMM-snow-days-fair/1.0"
# the other snow families' names (theirs, not this one's)
_OTHER_SNOW_RE = re.compile(r"KX[A-Z]{2,6}SNOWM|KX[A-Z]{2,20}SNOW|KXTSNOWFALL[A-Z]*")

_PAY_RE = re.compile(r"from \$(\d+(?:\.\d+)?) at (\d+(?:\.\d+)?) qualifying days? to "
                     r"\$(\d+(?:\.\d+)?) at (\d+(?:\.\d+)?) days?")
_PERIOD_RE = re.compile(
    r"number of days between ([A-Z][a-z]+ \d{1,2}, \d{4}) and ([A-Z][a-z]+ \d{1,2}, \d{4}) "
    r"with at least (\d+(?:\.\d+)?) inch(?:es)? of official daily snowfall in ([^(]+?) "
    r"\(([^()]*)\)")
_ICAO_RE = re.compile(r"\b(K[A-Z]{3})\b")
_TZ_RE = re.compile(r"midnight\W+midnight in [A-Z]{2,4} \(UTC([+-])(\d{2}):(\d{2})\)")


def _log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z [snow-days] {msg}",
          flush=True)


def _day(s: str) -> Optional[date]:
    try:
        return datetime.strptime(s, "%B %d, %Y").date()
    except ValueError:
        return None


def parse_market(m: dict) -> Tuple[Optional[dict], str]:
    """(spec, '') for a snow-day scalar market, else (None, why). spec:
    {floor, cap, y0, y1, start, end (ISO), thr (inches), station (ICAO),
    city, utc_off (hours, local standard time = UTC + utc_off)}."""
    t = str(m.get("ticker") or "")
    rules = str(m.get("rules_primary") or "")
    sec = str(m.get("rules_secondary") or "")
    pay, per = _PAY_RE.search(rules), _PERIOD_RE.search(rules)
    if not pay or not per:
        return None, f"{t}: not a 'linear payout ... days with at least ... snowfall' scalar"
    y0, n0, y1, n1 = (float(x) for x in pay.groups())
    cs = m.get("custom_strike") or {}
    try:
        floor, cap = float(cs.get("scalar_floor")), float(cs.get("scalar_cap"))
    except (TypeError, ValueError):
        floor, cap = n0, n1
    if (floor, cap) != (n0, n1) or not cap > floor or not 0 <= min(y0, y1) <= max(y0, y1) <= 1:
        return None, f"{t}: payout range {n0:g}-{n1:g} vs custom strike {floor:g}-{cap:g}"
    start, end = _day(per.group(1)), _day(per.group(2))
    if start is None or end is None or not start < end or (end - start).days > 200:
        return None, f"{t}: window {per.group(1)} .. {per.group(2)}"
    st = _ICAO_RE.findall(per.group(5))
    if not st:
        return None, f"{t}: no K-station in '({per.group(5)})'"
    tz = _TZ_RE.search(sec)
    off = None
    if tz:
        off = (1 if tz.group(1) == "+" else -1) * (int(tz.group(2)) + int(tz.group(3)) / 60.0)
    if off is None:
        return None, f"{t}: no 'Days run midnight-midnight in XST (UTC-hh:mm)' in its rules"
    return {"floor": floor, "cap": cap, "y0": y0, "y1": y1, "start": start.isoformat(),
            "end": end.isoformat(), "thr": float(per.group(3)), "station": st[-1],
            "city": per.group(4).strip(), "utc_off": off}, ""


def payout(spec: dict, n: float) -> float:
    """The YES payout at `n` qualifying days: linear between the range's ends,
    capped, rounded DOWN to the cent once (the rules)."""
    x = min(max((n - spec["floor"]) / (spec["cap"] - spec["floor"]), 0.0), 1.0)
    y = spec["y0"] + (spec["y1"] - spec["y0"]) * x
    return math.floor(y * 100.0 + 1e-9) / 100.0


def parse_snow(v) -> Optional[float]:
    """An ACIS daily snowfall -> inches: 'T' 0.0, 'M' / 'S' / an accumulated
    'A' total / anything unreadable None (missing)."""
    s = str(v if v is not None else "").strip()
    if s in ("T", "t"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return None


def season_counts(daily: Dict[str, Optional[float]], start: date, end: date, thr: float,
                  seasons: int = HIST_SEASONS) -> List[Tuple[int, int]]:
    """[(season's first year, qualifying days)] over the same window in each
    of the `seasons` seasons before the target, newest first; a season with
    more than MAX_MISSING_DAYS missing (or out of the record) is dropped."""
    out = []

    def shift(d: date, back: int) -> date:
        try:
            return d.replace(year=d.year - back)
        except ValueError:                       # Feb 29 in a common year
            return date(d.year - back, 2, 28)
    for back in range(1, seasons + 1):
        s0, e0 = shift(start, back), shift(end, back)
        miss = n = 0
        for k in range((e0 - s0).days + 1):
            v = daily.get((s0 + timedelta(days=k)).isoformat())
            if v is None:
                miss += 1
            elif v >= thr - 1e-9:
                n += 1
        if miss <= MAX_MISSING_DAYS:
            out.append((s0.year, n))
    return out


def fetch_history(sid: str, start: date, end: date) -> Dict[str, Optional[float]]:
    """ACIS daily snowfall at `sid` over the HIST_SEASONS seasons' windows."""
    s = date(start.year - HIST_SEASONS - 1, 1, 1)
    e = min(end.replace(year=end.year - 1) + timedelta(days=1),
            datetime.now(timezone.utc).date() - timedelta(days=1))
    r = requests.post(ACIS_URL, json={"sid": sid, "sdate": s.isoformat(),
                                      "edate": e.isoformat(), "elems": [{"name": "snow"}]},
                      timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    js = r.json()
    if js.get("error"):
        raise RuntimeError(f"ACIS {sid}: {str(js['error'])[:120]}")
    return {str(d): parse_snow(v) for d, v in js.get("data") or []}


# a station whose own snowfall record is short and has no threaded record of
# its own name -> the nearest long one: Houston Hobby (KHOU) reports snowfall
# on ~20 of the last 40 winters, and ACIS has no HOUthr; "Houston Area"
# (IAHthr, Bush Intercontinental, ~20 miles north) is complete
PROXY_SIDS = {"KHOU": "IAHthr"}


def season_qdays(daily: Dict[str, Optional[float]], start: date, end: date, thr: float,
                 seasons: int = HIST_SEASONS) -> Dict[str, List[int]]:
    """{season's first year: [offsets from the window's first day of its
    qualifying days]} for the complete seasons season_counts keeps (IN
    SEASON's rest of the window)."""
    keep = {y for y, _n in season_counts(daily, start, end, thr, seasons)}
    out: Dict[str, List[int]] = {}
    for back in range(1, seasons + 1):
        try:
            s0 = start.replace(year=start.year - back)
        except ValueError:
            s0 = date(start.year - back, 2, 28)
        if s0.year not in keep:
            continue
        n = (end - start).days + 1
        out[str(s0.year)] = [k for k in range(n)
                             if (daily.get((s0 + timedelta(days=k)).isoformat()) or 0.0)
                             >= thr - 1e-9]
    return out


def station_seasons(icao: str, start: date, end: date, thr: float,
                    fetch: Callable = fetch_history
                    ) -> Tuple[str, List[Tuple[int, int]], Dict[str, List[int]]]:
    """(the ACIS id used, season counts, season qualifying days): the
    airport's own record, else the threaded city record (<code>thr) when that
    has more complete seasons."""
    best: Tuple[str, List[Tuple[int, int]], Dict[str, List[int]]] = (icao, [], {})
    errs = []
    for sid in (icao, PROXY_SIDS.get(icao) or icao[1:] + "thr"):
        try:
            daily = fetch(sid, start, end)
            got = season_counts(daily, start, end, thr)
        except Exception as ex:
            errs.append(f"{sid}: {type(ex).__name__}: {str(ex)[:80]}")
            continue
        if len(got) > len(best[1]):
            best = (sid, got, season_qdays(daily, start, end, thr))
        if len(got) >= HIST_SEASONS - MAX_MISSING_DAYS:
            break
    if len(best[1]) < MIN_SEASONS:
        raise RuntimeError(f"{icao}: {len(best[1])} complete seasons (need {MIN_SEASONS})"
                           + (f"; {'; '.join(errs)}" if errs else ""))
    return best


def fair_from_counts(spec: dict, counts: List[Tuple[int, int]]) -> dict:
    """{'p', 'seasons', 'n_med', 'n_p10', 'n_p90', 'mean_n'} from the season
    counts: the mean payout."""
    ns = sorted(n for _y, n in counts)
    pays = [payout(spec, n) for _y, n in counts]

    def q(f):
        return ns[min(len(ns) - 1, max(0, int(round(f * (len(ns) - 1)))))]
    return {"p": round(min(max(sum(pays) / len(pays), 0.0), 1.0), 4), "seasons": len(ns),
            "n_med": q(0.5), "n_p10": q(0.1), "n_p90": q(0.9),
            "mean_n": round(sum(ns) / len(ns), 2)}


def recent_counts(counts: List[Tuple[int, int]], start: date,
                  seasons: int = FAIR_SEASONS) -> List[Tuple[int, int]]:
    """The counts of the last `seasons` calendar seasons before the window
    starting `start` (a dropped season is not replaced by an older one)."""
    return [(y, n) for y, n in counts if start.year - seasons <= y < start.year]


def _get(get_json: Optional[Callable], path: str, params: dict) -> dict:
    if get_json is not None:
        try:
            js = get_json(path, dict(params))
            if isinstance(js, dict):
                return js
        except Exception:
            pass
    for attempt in range(3):
        r = requests.get(KALSHI_API + path, params=params, timeout=HTTP_TIMEOUT,
                         headers={"User-Agent": USER_AGENT})
        if (r.status_code == 429 or r.status_code >= 500) and attempt < 2:
            time.sleep(3 * (attempt + 1) ** 2)
            continue
        r.raise_for_status()
        return r.json() or {}
    return {}


def _open_markets(get_json: Optional[Callable], series: str) -> List[dict]:
    out, cursor = [], None
    for _ in range(10):
        p = {"series_ticker": series, "status": "open", "limit": 200}
        if cursor:
            p["cursor"] = cursor
        js = _get(get_json, "/markets", p)
        out += js.get("markets") or []
        cursor = js.get("cursor")
        if not cursor:
            break
    return out


def classify(markets: List[dict]) -> Tuple[Optional[dict], str]:
    """({'sample'}, '') when the open markets are the snow-day scalar, plus
    'skipped': {ticker: why} for the ones that do not read; (None, the first
    why) when more than half of them do not."""
    if not markets:
        return None, NO_OPEN_MARKET
    sample, skipped = "", {}
    for m in markets:
        t = str(m.get("ticker") or "")
        spec, why = parse_market(m)
        if spec is None:
            skipped[t] = why
        else:
            sample = sample or t
    if not sample or 2 * len(skipped) > len(markets):
        return None, next(iter(skipped.values()))
    return dict({"sample": sample}, **({"skipped": skipped} if skipped else {})), ""


def discover(old: dict, now_ts: float, get_json: Optional[Callable] = None
             ) -> Tuple[Dict[str, dict], Dict[str, dict], float]:
    """(joined {series: {sample, at}}, rejected {series: {at, why}}, listed
    at): the file's until DISCOVER_SECS has passed, then the weather category
    re-listed and each unclaimed SNOW series re-read once its verdict is
    RETRY_SECS old (AUTO-ENROLL), one with no open market at every pass."""
    found = dict(old.get("series") or {})
    rejected = dict(old.get("rejected") or {})
    at = float(old.get("discovered_at") or 0.0)
    if not AUTO_ENABLE:
        return {}, rejected, at
    if now_ts - at < DISCOVER_SECS:
        return found, rejected, at
    js = _get(get_json, "/series", {"category": SERIES_CATEGORY})
    names = sorted({str(s.get("ticker") or "") for s in js.get("series") or []})
    out: Dict[str, dict] = {}
    for s in names:
        if "SNOW" not in s or s in SERIES or _OTHER_SNOW_RE.fullmatch(s):
            continue
        last = found.get(s) or rejected.get(s) or {}
        if last and last.get("why") != NO_OPEN_MARKET \
                and now_ts - float(last.get("at") or 0.0) < RETRY_SECS:
            if s in found:
                out[s] = found[s]
            continue
        try:
            got, why = classify(_open_markets(get_json, s))
        except Exception:
            if s in found:
                out[s] = found[s]
            continue
        if got is None:
            rejected[s] = {"at": now_ts, "why": why}
            out.pop(s, None)
            continue
        rejected.pop(s, None)
        out[s] = dict(got, at=now_ts)
        if s not in found:
            _log(f"series {s} joins the family: e.g. {got['sample']}"
                 + (f"; {len(got['skipped'])} market(s) it cannot read stand aside"
                    if got.get("skipped") else ""))
    return out, rejected, now_ts


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def season_started(spec: dict, now: datetime) -> bool:
    """Has the window's first local (standard-time) day begun?"""
    s = date.fromisoformat(spec["start"])
    first = datetime(s.year, s.month, s.day, tzinfo=timezone.utc) - timedelta(hours=spec["utc_off"])
    return now >= first


# ---------------------------------------------------------------------------
# IN SEASON

def local_day(spec: dict, now: datetime) -> date:
    """The rules' local standard-time day at `now`."""
    return (now + timedelta(hours=spec["utc_off"])).date()


def local_midnight_utc(spec: dict, d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc) - timedelta(hours=spec["utc_off"])


def _iem_get(url: str, params, http=requests):
    for attempt in range(3):
        wait = _iem_last[0] + IEM_GAP_SECS - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            r = http.get(url, params=params, timeout=HTTP_TIMEOUT,
                         headers={"User-Agent": USER_AGENT})
        finally:
            _iem_last[0] = time.monotonic()
        if (r.status_code == 429 or r.status_code >= 500) and attempt < 2:
            time.sleep(5 * (attempt + 1) ** 2)
            continue
        r.raise_for_status()
        return r
    raise RuntimeError(f"IEM {url}: no reply")


def fetch_season(sid: str, start: date, end: date) -> Dict[str, Optional[float]]:
    """ACIS daily snowfall at `sid` from `start` through `end` (this season)."""
    r = requests.post(ACIS_URL, json={"sid": sid, "sdate": start.isoformat(),
                                      "edate": end.isoformat(), "elems": [{"name": "snow"}]},
                      timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    js = r.json()
    if js.get("error"):
        raise RuntimeError(f"ACIS {sid}: {str(js['error'])[:120]}")
    return {str(d): parse_snow(v) for d, v in js.get("data") or []}


def fetch_cli(icao: str, years: List[int], http=requests
              ) -> Dict[str, Tuple[Optional[float], str]]:
    """{day: (snowfall, issued)} of the station's NWS daily climate reports
    (CLI) in `years`, as IEM parses them: the newest report of each day
    ('T' 0.0, 'M' None) and when it was issued (UTC ISO, from the product
    id; '' when unreadable)."""
    out: Dict[str, Tuple[Optional[float], str]] = {}
    for y in sorted(set(years)):
        r = _iem_get(IEM_CLI_URL, {"station": icao, "year": y}, http)
        for x in (r.json() or {}).get("results") or []:
            day = str(x.get("valid") or "")[:10]
            try:
                issued = datetime.strptime(str(x.get("product") or "")[:12], "%Y%m%d%H%M"
                                           ).replace(tzinfo=timezone.utc).isoformat()
            except ValueError:
                issued = ""
            if day:
                out[day] = (parse_snow(x.get("snow")), issued)
    return out


def cli_final(spec: dict, day: str, entry) -> bool:
    """Whether a climate report (snowfall, issued) settles local `day`: a
    snowfall read, issued after the day ended (local standard midnight; the
    day's own afternoon CLI is a partial day)."""
    if not entry or entry[0] is None or not entry[1]:
        return False
    try:
        issued = datetime.fromisoformat(str(entry[1]))
    except ValueError:
        return False
    return issued >= local_midnight_utc(spec, date.fromisoformat(day) + timedelta(days=1))


def cli_fill(spec: dict, daily: Dict[str, Optional[float]], cli: Dict[str, list]
             ) -> Tuple[Dict[str, Optional[float]], List[str]]:
    """(the season's days with each one ACIS has not posted taken from its
    climate report when that settles it, the days so filled)."""
    merged, filled = dict(daily), []
    for day, entry in sorted((cli or {}).items()):
        if merged.get(day) is None and cli_final(spec, day, entry):
            merged[day] = float(entry[0])
            filled.append(day)
    return merged, filled


def _f(v) -> Optional[float]:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _blend_runs(rows: List[dict], pop_key: str, snow_key: str, hours: int,
                plain: Optional[bool] = None
                ) -> List[Tuple[datetime, List[Tuple[datetime, datetime, float, float]]]]:
    """[(runtime, [(start, end, risk, snowfall)])], newest first, of the runs
    in IEM mos.json rows: each period with a PoP, `hours` long, risk = psn,
    the plain chance of snow (PSN PLAIN; `plain` defaults to PSN_PLAIN), or
    with plain False PoP x psn as before 2026-12-15; a missing psn reads as
    snow (risk = the PoP)."""
    plain = PSN_PLAIN if plain is None else plain
    runs: Dict[str, List[dict]] = {}
    for r in rows or []:
        rt = str(r.get("runtime_utc") or r.get("runtime") or "")[:16]
        if rt:
            runs.setdefault(rt, []).append(r)
    got = []
    for key in sorted(runs, reverse=True):
        runtime = datetime.fromisoformat(key.replace(" ", "T")).replace(tzinfo=timezone.utc)
        out = []
        for r in runs[key]:
            pop = _f(r.get(pop_key))
            if pop is None:
                continue
            ft = str(r.get("ftime_utc") or r.get("ftime") or "")[:16]
            try:
                t1 = datetime.fromisoformat(ft.replace(" ", "T")).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            psn = _f(r.get("psn"))
            if psn is None:
                risk = pop / 100.0
            elif plain:
                risk = min(psn, 100.0) / 100.0
            else:
                risk = (pop / 100.0) * (psn / 100.0)
            out.append((t1 - timedelta(hours=hours), t1, risk, _f(r.get(snow_key)) or 0.0))
        got.append((runtime, sorted(out)))
    return got


def _blend_periods(rows: List[dict], pop_key: str, snow_key: str, hours: int
                   ) -> Tuple[Optional[datetime], List[Tuple[datetime, datetime, float, float]]]:
    """(runtime, periods) of the newest run in the rows (_blend_runs)."""
    runs = _blend_runs(rows, pop_key, snow_key, hours)
    return runs[0] if runs else (None, [])


def fetch_nbe_noaa(icaos, now: Optional[datetime] = None, cycle: Optional[datetime] = None):
    """THE BLEND FROM NOAA (nbm_text): (cycle, {station: IEM-shaped rows},
    how) of `cycle`, else of the newest update cycle NOAA has posted."""
    return nbm_text.station_rows(icaos, now, cycle=cycle)


def fetch_blend(icao: str, http=requests, noaa: Optional[Callable] = None) -> dict:
    """{'nbs': rows, 'nbe': rows} of the station's National Blend text runs:
    the newest of each, and the extended run NBE_PRIOR_H before the newest
    (from the 00Z run until local midnight only that 12Z run covers tomorrow;
    THE FORECAST DAYS). A failed read of that one is left out (a day no run
    covers ends the forecast days). THE BLEND FROM NOAA (Jack 2026-12-16:
    "yes build it", nbm_text): the extended runs are NOAA's newest update
    cycle (01/07/13/19Z: the IEM keeps only the 00Z / 12Z copies of the 19Z
    / 07Z content, ~5 hours late) and the one NBE_PRIOR_H before it, read
    from the IEM as before when NOAA fails or does not give the station."""
    out = {}
    r = _iem_get(IEM_MOS_URL, {"station": icao, "model": "NBS"}, http)
    out["nbs"] = (r.json() or {}).get("data") or []
    if nbm_text.ENABLE:
        fn = noaa or fetch_nbe_noaa
        try:
            cyc, got, _how = fn([icao])
            if cyc is not None and got.get(icao):
                nbe = list(got[icao])
                if FORECAST_DAYS > 0:
                    prior = cyc - timedelta(hours=NBE_PRIOR_H)
                    try:
                        _c, gp, _h = fn([icao], cycle=prior)
                        nbe += gp.get(icao) or []
                    except Exception as ex:
                        _log(f"! blend {icao} NBE {prior:%m-%d %H}Z from NOAA failed "
                             f"({type(ex).__name__}: {str(ex)[:80]})")
                out["nbe"] = nbe
                return out
        except Exception as ex:
            _log(f"! blend {icao} NBE from NOAA failed ({type(ex).__name__}: "
                 f"{str(ex)[:80]}); the IEM's")
    r = _iem_get(IEM_MOS_URL, {"station": icao, "model": "NBE"}, http)
    out["nbe"] = (r.json() or {}).get("data") or []
    newest, _ = _blend_periods(out["nbe"], "p12", "s12", 12)
    if newest is not None and FORECAST_DAYS > 0:
        prior = newest - timedelta(hours=NBE_PRIOR_H)
        try:
            r = _iem_get(IEM_MOS_URL, {"station": icao, "model": "NBE",
                                       "runtime": prior.strftime("%Y-%m-%dT%H:%MZ")}, http)
            out["nbe"] = out["nbe"] + [row for row in (r.json() or {}).get("data") or []
                                       if str(row.get("runtime_utc") or "")[:16]
                                       == prior.strftime("%Y-%m-%dT%H:%M")]
        except Exception as ex:
            _log(f"! blend {icao} NBE {prior:%m-%d %H}Z failed ({type(ex).__name__}: "
                 f"{str(ex)[:80]})")
    return out


def forecast_guard(blend: dict, now: datetime, until: datetime) -> Optional[str]:
    """None when the blend sees no snow from `now` to `until`, else why
    (THE SNOW GUARD). The short range first, the extended past its reach.
    Fails CLOSED."""
    cover = now
    tripped = None
    for model, pop_key, snow_key, hours, max_age in (
            ("nbs", "p06", "s06", 6, NBS_MAX_AGE_H), ("nbe", "p12", "s12", 12, NBE_MAX_AGE_H)):
        runtime, periods = _blend_periods(blend.get(model) or [], pop_key, snow_key, hours)
        if runtime is None or (now - runtime).total_seconds() > max_age * 3600:
            continue
        for a, b, risk, snow in periods:
            if b <= cover or a >= until:
                continue
            if a > cover + timedelta(minutes=1):
                break                     # a hole: the next model may fill it
            if risk >= GUARD_P or snow > 0.0:
                tripped = (f"snow possible {a:%m-%d %H}Z-{b:%H}Z ({model.upper()} "
                           f"{risk:.0%}" + (f", {snow:g} in" if snow > 0 else "") + ")")
                return tripped
            cover = max(cover, b)
            if cover >= until:
                return None
    return (f"the blend does not reach {until:%m-%d %H}Z (covered to {cover:%m-%d %H}Z)"
            if cover < until else None)


def fetch_asos(iems: List[str], since: datetime, now: datetime, http=requests) -> Dict[str, list]:
    """{iem: [(utc time, wxcodes, p01i, tmpf)]}: the ASOS routine and special
    reports at the stations from `since` (UTC) through now, one IEM read."""
    e = now + timedelta(days=1)
    params = [("station", i) for i in iems] + [
        ("data", "wxcodes"), ("data", "p01i"), ("data", "tmpf"),
        ("year1", since.year), ("month1", since.month), ("day1", since.day),
        ("year2", e.year), ("month2", e.month), ("day2", e.day), ("tz", "Etc/UTC"),
        ("format", "onlycomma"), ("latlon", "no"), ("missing", "M"), ("trace", "T"),
        ("direct", "no"), ("report_type", "3"), ("report_type", "4")]
    text = _iem_get(IEM_ASOS_URL, params, http).text
    if not text.startswith("station,valid"):
        raise RuntimeError(f"IEM ASOS: unexpected reply {text[:80]!r}")
    out: Dict[str, list] = {}
    for line in text.splitlines()[1:]:
        p = line.split(",")
        if len(p) < 5:
            continue
        try:
            t = datetime.strptime(p[1], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if t < since:
            continue
        out.setdefault(p[0], []).append((t, "" if p[2] == "M" else p[2],
                                         0.0 if p[3] == "T" else _f(p[3]), _f(p[4])))
    return out


def obs_guard(rows: List[tuple], now: datetime) -> Optional[str]:
    """None when today's reports at the station show no snow, else why
    (THE SNOW GUARD). No report in the last OBS_MAX_AGE_MIN -> tripped."""
    if not rows or (now - max(t for t, *_r in rows)).total_seconds() > OBS_MAX_AGE_MIN * 60:
        return f"no ASOS report at the station in {OBS_MAX_AGE_MIN} min"
    for t, wx, p01, tf in sorted(rows):
        if _SNOW_WX_RE.search(wx or ""):
            return f"{wx} reported at {t:%H:%M}Z today"
        if (p01 or 0.0) > 0.0 and tf is not None and tf <= SNOW_TEMP_F:
            return f"precipitation at {tf:g}F at {t:%H:%M}Z today"
    return None


def _logit(p: float) -> float:
    p = min(max(p, P_EPS), 1.0 - P_EPS)
    return math.log(p / (1.0 - p))


def clim_rate(prior: List[List[int]], k: int, n_days: int) -> float:
    """The share of qualifying days within CLIM_HALF_WINDOW of window offset
    `k` over the `prior` seasons' qualifying offsets (half a day of prior)."""
    lo, hi = max(0, k - CLIM_HALF_WINDOW), min(n_days - 1, k + CLIM_HALF_WINDOW)
    hit = sum(1 for q in prior for o in q if lo <= o <= hi)
    return (hit + 0.5) / (len(prior) * (hi - lo + 1) + 1.0)


def day_chance(lead: int, c: float, q: float, snow_in: float, thr: float) -> float:
    """P(local day `lead` days ahead counts) from the Blend's q / snowfall
    alone (FORECAST_COEF_ALONE; `c` unused), or with CLIM_INPUT from its
    climatology `c` too (FORECAST_COEF)."""
    if not CLIM_INPUT:
        a, g, h = FORECAST_COEF_ALONE[lead]
        z = a + g * _logit(q) + h * math.log1p(max(0.0, snow_in) / thr)
        return 1.0 / (1.0 + math.exp(-z))
    a, b, g, h = FORECAST_COEF[lead]
    z = a + b * _logit(c) + g * _logit(q) + h * math.log1p(max(0.0, snow_in) / thr)
    return 1.0 / (1.0 + math.exp(-z))


def forecast_days(blend: Optional[dict], spec: dict, prior: List[List[int]], now: datetime,
                  first: date, n: int) -> Tuple[Optional[List[Tuple[date, float, float, float]]],
                                                Optional[datetime], str]:
    """([(day, P, q, snow inches)] for up to `n` local days from `first`, the
    NBE run, '') or (None, None, why). Days the run covers fully, in a row;
    none covered or no fresh run -> None (fails CLOSED)."""
    if n <= 0:
        return [], None, ""
    every = _blend_runs((blend or {}).get("nbe") or [], "p12", "s12", 12, plain=not CLIM_INPUT)
    runs = [(rt, per) for rt, per in every
            if (now - rt).total_seconds() <= NBE_MAX_AGE_H * 3600]
    if not runs:
        return None, None, ("no fresh extended Blend run" + (
            f" (newest {every[0][0]:%m-%d %H}Z)" if every else ""))
    start = date.fromisoformat(spec["start"])
    n_days = (date.fromisoformat(spec["end"]) - start).days + 1
    out, used = [], []
    for i in range(n):
        day = first + timedelta(days=i)
        if (day - start).days >= n_days:
            break
        a = local_midnight_utc(spec, day)
        b = a + timedelta(days=1)
        got = None
        for runtime, periods in runs:            # the newest run that covers the day
            cover, prod, snow = 0.0, 1.0, 0.0
            for pa, pb, risk, s12 in periods:
                ov = (min(b, pb) - max(a, pa)).total_seconds() / 3600.0
                if ov <= 0:
                    continue
                w = ov / 12.0
                cover += ov
                prod *= 1.0 - w * risk
                snow += w * max(0.0, s12) * FORECAST_SNOW_SCALE
            if cover >= 23.9:
                got = (runtime, 1.0 - prod, snow)
                break
        if got is None:
            break
        runtime, q, snow = got
        lead = run_lead(spec, runtime, day)
        if lead not in (FORECAST_COEF if CLIM_INPUT else FORECAST_COEF_ALONE):
            break
        p = day_chance(lead, clim_rate(prior, (day - start).days, n_days), q, snow, spec["thr"])
        out.append((day, p, q, snow))
        used.append(runtime)
    if not out:
        return None, None, (f"the extended Blend run {runs[0][0]:%m-%d %H}Z covers no day "
                            f"from {first}")
    return out, max(used), ""


def run_lead(spec: dict, runtime: datetime, day: date) -> int:
    """The fit's lead for local `day` priced off the run at `runtime`: the fit
    read the 13Z run on day D, so day D+L began 24L - 13 - utc_off hours after
    it; L = (hours from the run to the day + 13 + utc_off) / 24, rounded half
    up (a 00Z run's day reads x.54: the lead after, the cautious side)."""
    h = (local_midnight_utc(spec, day) - runtime).total_seconds() / 3600.0
    return int(math.floor((h + 13.0 + spec["utc_off"]) / 24.0 + 0.5))


def poisson_binomial(ps: List[float]) -> List[float]:
    """P(K = k) for K the count of independent days with chances `ps`."""
    dist = [1.0]
    for p in ps:
        nd = [0.0] * (len(dist) + 1)
        for k, v in enumerate(dist):
            nd[k] += v * (1.0 - p)
            nd[k + 1] += v * p
        dist = nd
    return dist


def fair_from_mixture(spec: dict, counted: int, dist: List[float], rests: List[int]) -> dict:
    """fair_from_counts' fields over N = counted + K + rest_s, K ~ `dist`,
    each season's rest equally likely: the mean payout and N's quantiles."""
    w = 1.0 / len(rests)
    mass: Dict[int, float] = {}
    for r in rests:
        for k, pk in enumerate(dist):
            mass[counted + k + r] = mass.get(counted + k + r, 0.0) + w * pk
    ns = sorted(mass)

    def q(f):
        acc = 0.0
        for n_ in ns:
            acc += mass[n_]
            if acc >= f - 1e-12:
                return n_
        return ns[-1]
    p = sum(m * payout(spec, n_) for n_, m in mass.items())
    return {"p": round(min(max(p, 0.0), 1.0), 4), "seasons": len(rests),
            "n_med": q(0.5), "n_p10": q(0.1), "n_p90": q(0.9),
            "mean_n": round(sum(n_ * m for n_, m in mass.items()), 2)}


def in_season_row(spec: dict, qdays: Dict[str, List[int]], season: Dict[str, Optional[float]],
                  now: datetime, guard_why: Optional[str],
                  blend: Optional[dict] = None) -> Tuple[Optional[dict], str]:
    """(the in-season fair row, '') or (None, why): COUNTED + the GUARDED days
    at 0 + the FORECAST DAYS off `blend`'s extended run + each recent
    season's REST (IN SEASON)."""
    start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    today = local_day(spec, now)
    if today > end:
        return None, "the window is over"
    last = min(today - timedelta(days=1), end)
    counted, unread = 0, []
    for k in range((last - start).days + 1):
        d = start + timedelta(days=k)
        v = season.get(d.isoformat())
        if v is None:
            unread.append(d)
        elif v >= spec["thr"] - 1e-9:
            counted += 1
    if unread:
        return None, (f"no official snowfall yet for {unread[-1].isoformat()}"
                      + (f" and {len(unread) - 1} more" if len(unread) > 1 else ""))
    if guard_why:
        return None, f"snow guard: {guard_why}"
    rc = [(int(y), q) for y, q in qdays.items() if start.year - FAIR_SEASONS <= int(y) < start.year]
    if len(rc) < FAIR_MIN_SEASONS:
        return None, (f"{len(rc)} of the last {FAIR_SEASONS} seasons complete "
                      f"(need {FAIR_MIN_SEASONS})")
    first_fc = today + timedelta(days=GUARD_DAYS)
    n_fc = min(FORECAST_DAYS, max(0, (end - first_fc).days + 1))
    fc, run, why = forecast_days(blend, spec, [q for _y, q in rc], now, first_fc, n_fc)
    if fc is None:
        return None, why
    rest_from = (first_fc - start).days + len(fc)
    guarded = [today.isoformat(), min(today + timedelta(days=GUARD_DAYS - 1), end).isoformat()]
    if not fc:
        counts = [(y, counted + sum(1 for o in q if o >= rest_from)) for y, q in rc]
        f = fair_from_counts(spec, counts)
        extra = {}
    else:
        f = fair_from_mixture(spec, counted, poisson_binomial([p for _d, p, _q, _s in fc]),
                              [sum(1 for o in q if o >= rest_from) for _y, q in rc])
        extra = {"forecast": [[d.isoformat(), round(p, 4)] for d, p, _q, _s in fc],
                 "forecast_days": round(sum(p for _d, p, _q, _s in fc), 3),
                 "forecast_run": run.isoformat()}
    return dict(f, phase="in", counted=counted, through=last.isoformat(), guarded=guarded,
                rest_from=(start + timedelta(days=rest_from)).isoformat(), **extra), ""


def write_fair_file(path: str = SNOW_DAYS_FILE, now: Optional[datetime] = None,
                    get_json: Optional[Callable] = None,
                    markets_in: Optional[Dict[str, List[dict]]] = None,
                    fetch: Callable = fetch_history, observe: Callable = fetch_season,
                    blend: Callable = fetch_blend, asos: Callable = fetch_asos,
                    cli: Callable = fetch_cli) -> Tuple[int, int]:
    """Build and atomically write the snow-day fair file; returns (markets
    with a fair, open markets without one). Kalshi's open markets are re-read
    every EVENTS_TTL_SECS (`markets_in`: {series: [market]} for tests); a
    failed read reuses the file's. IN SEASON's readers (`observe` the
    season's official snowfall, `blend` the National Blend runs, `asos`
    today's reports, `cli` the climate reports) are injectable for tests."""
    now = now or datetime.now(timezone.utc)
    ts = now.timestamp()
    old = _read_json(path)
    joined, rejected, disc_at = dict(old.get("series") or {}), dict(old.get("rejected") or {}), \
        float(old.get("discovered_at") or 0.0)
    specs: Dict[str, dict] = {k: v for k, v in (old.get("specs") or {}).items()
                              if isinstance(v, dict)}
    specs_at = float(old.get("specs_at") or 0.0)
    missing: Dict[str, str] = {}
    if markets_in is None:
        try:
            joined, rejected, disc_at = discover(old, ts, get_json)
        except Exception as ex:
            _log(f"weather category read failed ({type(ex).__name__}: {str(ex)[:120]}); "
                 f"the file's series stand")
        if ts - specs_at >= EVENTS_TTL_SECS or not specs or disc_at == ts:
            try:
                markets_in = {s: _open_markets(get_json, s)
                              for s in sorted(set(SERIES) | set(joined))}
            except Exception as ex:
                _log(f"markets read failed ({type(ex).__name__}: {str(ex)[:120]}); "
                     f"the file's markets stand")
    if markets_in is not None:
        specs = {}
        for s, ms in markets_in.items():
            for m in ms:
                t = str(m.get("ticker") or "")
                spec, why = parse_market(m)
                if spec is None:
                    missing[t] = why
                    continue
                specs[t] = dict(spec, event=str(m.get("event_ticker") or ""), series=s)
        specs_at = ts
    hist: Dict[str, dict] = {k: v for k, v in (old.get("hist") or {}).items()
                             if isinstance(v, dict)
                             and ts - float(v.get("at") or 0) < HIST_TTL_DAYS * 86400}
    stamp = now.isoformat()
    out: Dict[str, dict] = {}
    reads = 0
    started = {t for t, spec in specs.items() if season_started(spec, now)}
    season_obs: Dict[str, dict] = {k: v for k, v in (old.get("season_obs") or {}).items()
                                   if isinstance(v, dict)}
    blends: Dict[str, dict] = {k: v for k, v in (old.get("blend") or {}).items()
                               if isinstance(v, dict)}
    guards: Dict[str, Optional[str]] = {}
    if IN_SEASON and started:
        guards = _in_season_guards({t: specs[t] for t in started}, now, ts, blends, blend, asos)
    for t, spec in sorted(specs.items()):
        if t in started and not IN_SEASON:
            missing[t] = "the season started (IMM_SNOW_DAYS_IN_SEASON=0: stands aside)"
            continue
        key = f"{spec['station']}|{spec['start']}|{spec['end']}|{spec['thr']:g}"
        h = hist.get(key) or {}
        if t in started and h.get("counts") is not None and h.get("qdays") is None:
            h = {}                         # an old history entry: read it again for its days
        if h.get("counts") is None and not (
                h.get("why") and ts - float(h.get("at") or 0) < HIST_RETRY_SECS) \
                and reads < MAX_HIST_READS:
            reads += 1
            try:
                sid, counts, qd = station_seasons(spec["station"],
                                                  date.fromisoformat(spec["start"]),
                                                  date.fromisoformat(spec["end"]), spec["thr"],
                                                  fetch=fetch)
                h = hist[key] = {"sid": sid, "counts": counts, "qdays": qd, "at": ts}
                ns = sorted(n for _y, n in counts)
                _log(f"history {key}: {sid}, {len(counts)} seasons, median "
                     f"{ns[len(ns) // 2]} days")
            except Exception as ex:
                h = hist[key] = {"at": ts, "why": f"{type(ex).__name__}: {str(ex)[:160]}"}
                _log(f"! history {key} failed: {h['why']}")
        if h.get("counts") is None:
            missing[t] = "no history" + (f" ({h['why']})" if h.get("why") else "")
            continue
        if t in started:
            row, why = _in_season_market(spec, h, now, ts, season_obs, observe,
                                         guards.get(t), blends.get(spec["station"]), cli)
            if row is None:
                missing[t] = why
                continue
            out[t] = dict(row, event=spec["event"], fetched_at=stamp, station=spec["station"],
                          sid=h.get("sid"), floor=spec["floor"], cap=spec["cap"],
                          window=[spec["start"], spec["end"]], thr=spec["thr"])
            continue
        allc = [tuple(c) for c in h["counts"]]
        rc = recent_counts(allc, date.fromisoformat(spec["start"]))
        if len(rc) < FAIR_MIN_SEASONS:
            missing[t] = (f"{len(rc)} of the last {FAIR_SEASONS} seasons complete "
                          f"(need {FAIR_MIN_SEASONS})")
            continue
        f = fair_from_counts(spec, rc)
        out[t] = dict(f, event=spec["event"], fetched_at=stamp, station=spec["station"],
                      sid=h.get("sid"), floor=spec["floor"], cap=spec["cap"],
                      window=[spec["start"], spec["end"]], thr=spec["thr"],
                      p_all=fair_from_counts(spec, allc)["p"], seasons_all=len(allc))
    payload = {"generated_at": stamp, "markets": out, "missing": missing,
               "series": joined, "rejected": rejected, "discovered_at": disc_at,
               "specs": specs, "specs_at": specs_at, "hist": hist,
               "season_obs": season_obs, "blend": blends,
               "model": {"nbe_noaa": nbm_text.ENABLE,
                         "nbe_noaa_hours": list(nbm_text.UPDATE_HOURS),
                         "hist_seasons": HIST_SEASONS, "min_seasons": MIN_SEASONS,
                         "fair_seasons": FAIR_SEASONS, "fair_min_seasons": FAIR_MIN_SEASONS,
                         "max_missing_days": MAX_MISSING_DAYS, "in_season": IN_SEASON,
                         "guard_days": GUARD_DAYS, "guard_p": GUARD_P,
                         "forecast_days": FORECAST_DAYS, "cli_fill": CLI_FILL,
                         "clim_input": CLIM_INPUT, "psn_plain": PSN_PLAIN}}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fo:
        json.dump(payload, fo, indent=1)
    replace_retry(tmp, path)
    return len(out), len(missing)


def _in_season_guards(specs: Dict[str, dict], now: datetime, ts: float,
                      blends: Dict[str, dict], blend: Callable, asos: Callable
                      ) -> Dict[str, Optional[str]]:
    """{ticker: why the snow guard trips, or None} for the in-season markets:
    each station's blend runs (read again after FORECAST_TTL_SECS; a failed
    read keeps the last) and today's ASOS reports (one read for every
    station; a failed read trips them all)."""
    stations = sorted({sp["station"] for sp in specs.values()})
    for icao in stations:
        b = blends.get(icao) or {}
        if ts - float(b.get("at") or 0.0) < FORECAST_TTL_SECS:
            continue
        try:
            got = blend(icao)
            blends[icao] = {"at": ts, "nbs": got.get("nbs") or [], "nbe": got.get("nbe") or []}
        except Exception as ex:
            _log(f"! blend {icao} failed ({type(ex).__name__}: {str(ex)[:100]})")
    since = min(local_midnight_utc(sp, local_day(sp, now)) for sp in specs.values())
    try:
        reports = asos([icao[1:] for icao in stations], since, now)
        asos_why = None
    except Exception as ex:
        reports, asos_why = {}, f"ASOS read failed ({type(ex).__name__})"
    out: Dict[str, Optional[str]] = {}
    for t, sp in specs.items():
        until = local_midnight_utc(sp, local_day(sp, now) + timedelta(days=GUARD_DAYS))
        b = blends.get(sp["station"])
        why = forecast_guard(b, now, until) if b else "no National Blend run read"
        if why is None:
            if asos_why:
                why = asos_why
            else:
                mid = local_midnight_utc(sp, local_day(sp, now))
                why = obs_guard([r for r in reports.get(sp["station"][1:], []) if r[0] >= mid],
                                now)
        out[t] = why
    return out


def _in_season_market(spec: dict, h: dict, now: datetime, ts: float,
                      season_obs: Dict[str, dict], observe: Callable,
                      guard_why: Optional[str], blend: Optional[dict] = None,
                      cli: Optional[Callable] = None) -> Tuple[Optional[dict], str]:
    """The in-season row of one market: its station's season read (kept
    SEASON_TTL_SECS once complete through yesterday, else read at every
    pass), each day ACIS has not posted from the market station's climate
    report (read again after CLI_TTL_SECS while one is short; kept under
    'cli|<station>'), then in_season_row."""
    sid = h.get("sid") or spec["station"]
    start = date.fromisoformat(spec["start"])
    yesterday = min(local_day(spec, now) - timedelta(days=1), date.fromisoformat(spec["end"]))
    key = f"{sid}|{spec['start']}"
    so = season_obs.get(key) or {}
    daily = so.get("daily") or {}
    done = yesterday < start or daily.get(yesterday.isoformat()) is not None
    if not (done and ts - float(so.get("at") or 0.0) < SEASON_TTL_SECS):
        try:
            daily = observe(sid, start, max(yesterday, start))
            season_obs[key] = {"at": ts, "daily": daily}
        except Exception as ex:
            if not daily:
                return None, f"no season read ({type(ex).__name__}: {str(ex)[:80]})"
    filled: List[str] = []
    unread = [(start + timedelta(days=k)).isoformat() for k in range((yesterday - start).days + 1)]
    unread = [d for d in unread if daily.get(d) is None]
    if CLI_FILL and cli is not None and unread:
        ckey = f"cli|{spec['station']}"
        c = season_obs.get(ckey) or {}
        got = {d: e for d, e in (c.get("days") or {}).items() if d in unread}
        if any(not cli_final(spec, d, got.get(d)) for d in unread) \
                and ts - float(c.get("at") or 0.0) >= CLI_TTL_SECS:
            try:
                rows = cli(spec["station"], sorted({int(d[:4]) for d in unread}))
                got.update({d: list(rows[d]) for d in unread if d in rows})
            except Exception as ex:
                _log(f"! climate report {spec['station']} failed ({type(ex).__name__}: "
                     f"{str(ex)[:80]})")
            season_obs[ckey] = {"at": ts, "days": got}
        daily, filled = cli_fill(spec, daily, got)
    row, why = in_season_row(spec, h.get("qdays") or {}, daily, now, guard_why, blend)
    if row is not None and filled:
        row = dict(row, cli_days=filled)
    return row, why


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=SNOW_DAYS_FILE)
    a = ap.parse_args(argv)
    ok, miss = write_fair_file(a.out)
    print(f"{ok} markets priced, {miss} without a fair -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
