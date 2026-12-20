#!/usr/bin/env python3
"""Precipitation-count fair values (weekdays, weekend nights) for incentive_mm's
PRECIP DAYS gate.

Jack 2026-11-29: "Build it, be rigorous so we don't underperform like monthly
rain markets", on KXPRECIPDAYSWEEKDAYS ("Weekdays with precipitation").

THE CONTRACT (PRECIPDAYSSCALAR). KXPRECIPDAYSWEEKDAYS-01DEC26-01JUN27-<CITY>,
one market per city (33), is a SCALAR: "Each Yes contract pays according to a
Directional linear payout from $0.00 at 7 qualifying days to $1.00 at 22 days,
capped at $0.00-$1.00 and rounded down once to $0.01 based on the number of
qualifying weekdays (between December 1, 2026 and June 1, 2027, inclusive). A
date qualifies when the precipitation recorded at the designated station for
West Palm Beach (President Donald J. Trump International Airport, KDJT) from
9 AM to 5 PM local time is above 0.01 inches." Its secondary rules: "add the
station's hourly precipitation readings from 9 AM to 5 PM local time. A total
above 0.01 inches counts as one day. Trace counts as zero." The range differs
by city (custom_strike scalar_floor / scalar_cap: Phoenix 0-9, Seattle 28-50).

THE DAY SET (2026-12-01). The template carries other variants: KXPRECIPNIGHTS-
WEEKENDS ("Weekend evenings with precipitation", the same 33 cities and
stations) counts "qualifying weekend nights (Fridays, Saturdays and Sundays
from December 1, 2026 through June 1, 2027, inclusive)" whose readings "from
5 PM to 10 PM local time" sum above 0.01 in (ranges Phoenix 0-5 .. Portland
14-28). parse_market reads the eligible days from the rules (spec "days",
Mon=0: the day names listed, or none with the noun "weekdays" = Mon-Fri; a
wording it cannot read whole is no market) and the hours from the station
sentence; every count here -- the season so far, the climatology, the
uncertain-day rate, the counted share, the El Nino proxy -- runs over that day
set (the weekday series' Mon-Fri, unchanged), and each day set keeps its own
history cache (hist_path; the weekday series' names unchanged). THE FORECAST
layer is the 9-5 weekday window's only (FORECAST_FIT): FORECAST_RECAL was fit
on it, so any other window has none -- its days fall to the climatology, as a
lead past the table's last row does -- and no NBE run is read for it or needed
(the row's "forecast_off" says why).

AUTO-ENROLL (2026-12-01; snow_days_fair's AUTO-ENROLL). Every DISCOVER_SECS
Kalshi's weather category is listed and each series not in SERIES that may be
this template's (PRECIP in its ticker, or TEMPLATE_TAG in its contract's file
name: PRECIPDAYSSCALAR.pdf) is read on its open markets: one whose markets
parse (parse_market; ONE CITY, NOT THE SERIES below) joins ("series" in the
file) and is priced like the named ones; one that does not waits RETRY_SECS
("rejected", with why), one with no open market yet only until the next pass.
IMM_PRECIP_DAYS_AUTO=0 turns it off (a joined series' markets leave the file at
the next pass).

ONE CITY, NOT THE SERIES (Jack 2026-12-19: "Yes, and fix the root issue for next
time"). Until then one market that did not parse rejected its whole series:
Kalshi added Columbia, SC (KCAE) to KXPRECIPNIGHTSWEEKENDS on 12/18 00:00Z, no
row here named that station, and the other 32 cities went dark with it (their
next program, $7,095 to 12/25, began 12/19 04:11Z unquoted). Now a series joins
while at least half its open markets parse, and each one that does not is named
in the joined row's "skipped" and in the file's "unread" {ticker: why}: the bot
stands that market aside, in book mode too, and quotes the rest.
A NEW CITY'S STATION (AUTO_STATIONS) comes from the settlement dashboard's own
list (twc_stations: every station with its id and time zone) when STATIONS has
no row for it, under its own id at the IEM (KCAE -> CAE). The zone must agree
with the market itself -- trading closes AUTO_CLOSE_MAX_MIN or less before the
last window ends, on that zone's clock -- and the city quotes only while it has
a fair row (else it is "unread" too). The hand rows always win.
IMM_PRECIP_DAYS_AUTO_STATIONS=0 keeps to them.

THE MEASURE. The station's ROUTINE hourly METARs (the Iowa Environmental
Mesonet's ASOS archive, asos.py report_type=3, p01i: the hour's precipitation,
a trace 0), local clock time (daylight time included), one reading for each
clock hour 9 .. 16, the one whose hour ends 30 minutes before its stamp lies in
it (day_sums) -- every station here reports at :51-:54, so the eight readings
09:5x .. 16:5x, which cover 08:5x-16:5x (the weekend nights' 5-10 PM: the five
readings 17:5x .. 21:5x). A weekday qualifies when they sum to
more than THRESHOLD_IN (0.01 in: 0.02 or more in hundredths). A weekday whose
known readings already sum past the threshold qualifies however many are
missing; one under it with more than MAX_MISSING_HOURS missing is UNCERTAIN --
unless the station's official daily total (ACIS, the CLI's record) is at most
the threshold: the window lies inside the climate day, so it cannot hold more
(DAILY RESOLVE). Across the 2012-2026 seasons a station had a median 0-1
uncertain weekdays a season, tails to 11 (CVG; Albert Whitted's median 3).

THE FAIR = the expected payout of
    N = counted so far + the forecast weekdays + the rest of the window
  - COUNTED: the season's weekdays through the last one whose window has
    closed and been read (counted_through).
  - FORECAST: the next weekdays the National Blend reaches, to ~11 days (NBE 12-hour PoPs
    over the 9-5 window, recalibrated by lead: FORECAST_RECAL, fit on archived
    runs against this measure -- precip_days_backtest.py), each its own
    Bernoulli.
  - REST: the station's climatology -- the same calendar window in each of the
    last CLIM_SEASONS complete seasons, its count scaled to this season's
    weekday count; a season with more than MAX_UNCERTAIN_DAYS uncertain
    weekdays in the window is dropped.
The payout is linear between the range's ends, so the fair is close to the
payout of N's mean except near an end; the expectation is taken over the
seasons' rest counts and the forecast days' Poisson-binomial, exactly. In a
strong El Nino season THE EL NINO TILT (below) scales the rest by the
station's El Nino factor at half strength. THE PRIOR (below) is OFF since
2026-11-30 (PRIOR_W0 1); switched on it moves the rest's level toward the
count at the range's middle before the season, fading out by a third of the
window; the counted weekdays, the forecast days and the El
Nino tilt are not blended.

WHAT IT KNOWS (precip_days_backtest.py --prior, the shipped market_fair on
the 2017-2025 seasons, 33 cities, each season's range centred on the seasons
before it): the payout's RMSE is 28.9c on Dec 1 (a flat 50c 29.0c), 26.9c on
Jan 1, 23.6c on Feb 1, 20.8c on Mar 1, 17.4c on Apr 1, 12.0c on May 1. Before
the season it is no better than the range's middle. The error is a YEAR
effect common to the cities (11/29 run, mean error by season -10.8c ..
+27.3c: 2020 and 2025 dry everywhere, 2018-19 wet), which is why the cities
share one correlated-exposure group in the bot.

FAILS CLOSED (no row; the bot's gate stands the market aside): a station with
no time zone on file, fewer than CLIM_MIN_SEASONS complete seasons, a season
read that failed, more than MAX_OPEN_UNCERTAIN weekdays this season still uncertain
after the daily resolve, a current-season read older than OBS_MAX_AGE_MIN, or no
NBE run (or one older than NBE_MAX_AGE_HOURS) once the season is open (a market
with the forecast layer only: THE DAY SET). The bot itself stands each market
aside from 15 minutes before its window opens (h0 - 15 min local: 08:45 for
the weekday series, 16:45 for the weekend nights) on each eligible day until
the writer has counted that day ("next" past it), so no quote rests while the
day's count can still change.

Writes PRECIP_DAYS_FILE for incentive_mm in the weather loaders' shape:
markets {ticker: {p, event, fetched_at, tz, h0, h1, window, days, next,
through, forecast_off, ...}}, missing {ticker: why}, unread {ticker: why} (the
markets the bot stands aside in every mode), series {joined series: {sample,
at, skipped}}, rejected {series: {at, why}}, discovered_at.

Standalone:  python precip_days_fair.py [--out path]
"""

import argparse
import csv
import io
import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import pytz
import requests

import nbm_text

STATUS_DIR = os.environ.get(
    "IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")
PRECIP_DAYS_FILE = os.path.join(STATUS_DIR, "precip_days_fair.json")
HIST_DIR = os.environ.get(
    "IMM_PRECIP_DAYS_HIST_DIR", r"C:\Users\jackd\Documents\KL\run-logs\precip-days\hist")
SERIES = tuple(s.strip() for s in os.environ.get(
    "IMM_PRECIP_DAYS_SERIES", "KXPRECIPDAYSWEEKDAYS").split(",") if s.strip())
# AUTO-ENROLL: the template's other series found on Kalshi's weather category
AUTO_ENABLE = os.environ.get("IMM_PRECIP_DAYS_AUTO", "1") == "1"
SERIES_CATEGORY = "Climate and Weather"
TEMPLATE_TAG = "PRECIPDAYS"          # the contract's file: PRECIPDAYSSCALAR.pdf
DISCOVER_SECS = 3600
RETRY_SECS = 6 * 3600
NO_OPEN_MARKET = "no open market"     # read again at every pass, not after RETRY_SECS
# a rejection by an older classifier is read again at once, not after RETRY_SECS
# (2: ONE CITY, NOT THE SERIES, 2026-12-19)
CLASSIFY_VERSION = 2
AUTO_STATIONS = os.environ.get("IMM_PRECIP_DAYS_AUTO_STATIONS", "1") == "1"
AUTO_CLOSE_MAX_MIN = 45.0             # every market closes 10 minutes before its last window ends
KALSHI_API = os.environ.get("IMM_PRECIP_DAYS_KALSHI_URL",
                            "https://api.elections.kalshi.com/trade-api/v2")
IEM_ASOS_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
IEM_MOS_URL = "https://mesonet.agron.iastate.edu/api/1/mos.json"
USER_AGENT = "KL-IMM-precip-days-fair/1.0"
HTTP_TIMEOUT = 60
IEM_GAP_SECS = 1.0               # between our IEM reads
THRESHOLD_IN = 0.01              # "above 0.01 inches"
MAX_MISSING_HOURS = 0            # a dry-so-far weekday missing any window reading: uncertain
MAX_UNCERTAIN_DAYS = 6           # a past season with more in the window is dropped
MAX_OPEN_UNCERTAIN = 2           # this season's uncertain weekdays so far before no fair
# THE FIRST SEASON. The IEM archive before the 2012 season is not this measure:
# 46-103 uncertain weekdays a season at nearly every station (an hour with no
# precipitation group read as missing), still 2.5-24 after the daily resolve
# (0-1.4 from 2012), a smaller share of 0.10 in+ official days qualifying
# (Indianapolis 0.50 vs 0.64), and Portland 26 qualifying windows on dry
# official days with a mean of 56 against 37 since (checked 2026-11-29 on the
# 2007-2011 seasons). The climatology reads 2012 on.
FIRST_SEASON = 2012              # the first season read (Dec 2012 - Jun 2013)
# every season since FIRST_SEASON (14 for this contract): on the same 131
# city-seasons (2022-2025) the last 5 scored 26.1c / 18.7c / 12.3c on Dec 1 /
# Mar 1 / May 1 against 27.2c / 18.1c / 11.8c for every season, within the
# noise of four years either way; all of them carry the least sampling noise
CLIM_SEASONS = int(os.environ.get("IMM_PRECIP_DAYS_CLIM_SEASONS", "14"))
CLIM_MIN_SEASONS = int(os.environ.get("IMM_PRECIP_DAYS_CLIM_MIN", "10"))
OBS_MAX_AGE_MIN = 120.0
OBS_TTL_SECS = 600               # the current season's read
OBS_REREAD_DAYS = 4              # the incremental read starts this far before the first uncounted weekday
EVENTS_TTL_SECS = 3600
NBE_TTL_SECS = 3600
NBE_MAX_AGE_HOURS = 30.0
# A WHOLE RUN (2026-11-30). IEM loads a run's rows over some minutes after
# ~01:20Z / 13:20Z, and the newest-run read returns whatever rows are in: at
# ~13:30Z on 11/30 the 12Z run read as its last 6 periods (from 12-09) at
# KSPG and KCLE, so no forecast weekday could be priced and those fairs fell
# back to the climatology (St. Petersburg ~3c) for the hour a read is kept.
# Every archived run (1,980, Dec 2025 - Mar 2026) is 21 twelve-hour periods,
# the first ending 23-24h after the run and the last 263-264h. A read whose
# first period ends past NBE_FIRST_MAX_H, whose last ends before
# NBE_MIN_REACH_H, or with a gap between periods is not kept (nbe_partial):
# the cached run stands and the next pass reads again.
NBE_FIRST_MAX_H = 30.0
NBE_MIN_REACH_H = 240.0
FORECAST_MAX_LEAD_H = 270.0      # the NBE days the forecast layer takes (to ~11 days; FORECAST_RECAL's last row)
# the bot stands a market aside from its window's start less 15 minutes (h0 -
# 15 min local) on each eligible day until it is counted: the weekday series'
# 08:45 (documentation; the writer's logic does not use it)
STAND_ASIDE_FROM = (8, 45)
# THE DAY SET: the eligible weekdays (Mon=0)
WEEKDAYS: Tuple[int, ...] = (0, 1, 2, 3, 4)      # Mon-Fri: KXPRECIPDAYSWEEKDAYS's
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# the window FORECAST_RECAL was fit on: (h0, h1, days, threshold in); any other
# has no forecast layer
FORECAST_FIT: Tuple[int, int, Tuple[int, ...], float] = (9, 17, WEEKDAYS, 0.01)

# ICAO -> (IEM ASOS id, IANA zone). The 33 cities' stations, each zone checked
# against the market's close (4:50 PM local on June 1: 20:50Z Eastern, 21:50Z
# Central, 22:50Z Denver, 23:50Z Pacific and Phoenix, which keeps MST). The IEM
# files the renamed Palm Beach airport's whole record under DJT.
STATIONS: Dict[str, Tuple[str, str]] = {
    "KATL": ("ATL", "America/New_York"), "KBOS": ("BOS", "America/New_York"),
    "KBWI": ("BWI", "America/New_York"), "KCLE": ("CLE", "America/New_York"),
    "KCLT": ("CLT", "America/New_York"), "KCVG": ("CVG", "America/New_York"),
    "KDCA": ("DCA", "America/New_York"), "KDJT": ("DJT", "America/New_York"),
    "KDTW": ("DTW", "America/Detroit"), "KEWR": ("EWR", "America/New_York"),
    "KIND": ("IND", "America/Indiana/Indianapolis"),
    "KMCO": ("MCO", "America/New_York"), "KMIA": ("MIA", "America/New_York"),
    "KNYC": ("NYC", "America/New_York"), "KPHL": ("PHL", "America/New_York"),
    "KPIT": ("PIT", "America/New_York"), "KSPG": ("SPG", "America/New_York"),
    "KTPA": ("TPA", "America/New_York"),
    "KAUS": ("AUS", "America/Chicago"), "KBNA": ("BNA", "America/Chicago"),
    "KDFW": ("DFW", "America/Chicago"), "KHOU": ("HOU", "America/Chicago"),
    "KMCI": ("MCI", "America/Chicago"), "KMSP": ("MSP", "America/Chicago"),
    "KMSY": ("MSY", "America/Chicago"), "KORD": ("ORD", "America/Chicago"),
    "KDEN": ("DEN", "America/Denver"), "KPHX": ("PHX", "America/Phoenix"),
    "KLAS": ("LAS", "America/Los_Angeles"), "KLAX": ("LAX", "America/Los_Angeles"),
    "KPDX": ("PDX", "America/Los_Angeles"), "KSAN": ("SAN", "America/Los_Angeles"),
    "KSEA": ("SEA", "America/Los_Angeles"),
}

_PAY_RE = re.compile(r"from \$(\d+(?:\.\d+)?) at (\d+(?:\.\d+)?) qualifying days? to "
                     r"\$(\d+(?:\.\d+)?) at (\d+(?:\.\d+)?) days?")
# "number of qualifying weekdays (between X and Y, inclusive)", "number of
# qualifying weekend nights (Fridays, Saturdays and Sundays from X through Y,
# inclusive)": the noun, then the parenthetical (THE DAY SET)
_PERIOD_RE = re.compile(r"number of qualifying ([A-Za-z][A-Za-z ]*?) \(([^()]*)\)")
_DATES_RE = re.compile(r"(?:^|\s)(?:between|from) ([A-Z][a-z]+ \d{1,2}, \d{4}) (?:and|through|to) "
                       r"([A-Z][a-z]+ \d{1,2}, \d{4}), inclusive$")
_DAY_NAME_RE = re.compile(r"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)s?")
_STATION_RE = re.compile(
    r"precipitation recorded at the designated station for ([^(]+?) \(([^()]*)\) from "
    r"(\d{1,2}) (AM|PM) to (\d{1,2}) (AM|PM) local time is above (\d+(?:\.\d+)?) inch")
_ICAO_RE = re.compile(r"\b(K[A-Z]{3})\b")


def _log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z [precip-days] {msg}", flush=True)


def _day(s: str) -> Optional[date]:
    try:
        return datetime.strptime(s, "%B %d, %Y").date()
    except ValueError:
        return None


def _hour24(h: str, ampm: str) -> int:
    h = int(h) % 12
    return h + (12 if ampm == "PM" else 0)


def parse_day_set(noun: str, names: str) -> Optional[Tuple[int, ...]]:
    """THE DAY SET of "qualifying <noun> (<names> from X through Y,
    inclusive)": the eligible weekdays (Mon=0) -- the day names listed
    ("Fridays, Saturdays and Sundays"), or none with the noun "weekdays"
    (Mon-Fri); None for anything else (a range such as "Mondays through
    Fridays", a word that is not a day, no names with another noun, a weekend
    day under the noun "weekdays")."""
    noun = " ".join(noun.lower().split())
    if not names:
        return WEEKDAYS if noun == "weekdays" else None
    out = set()
    for part in re.split(r"\s*,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+", names.strip()):
        m = _DAY_NAME_RE.fullmatch(part)
        if not m:
            return None
        out.add(DAY_NAMES.index(m.group(1)))
    days = tuple(sorted(out))
    if noun == "weekdays" and not set(days) <= set(WEEKDAYS):
        return None
    return days


def auto_station(icao: str, close_time, start: date, end: date, days: Tuple[int, ...],
                 h1: int) -> Tuple[Optional[Tuple[str, str]], str]:
    """((IEM id, zone), '') for a station STATIONS lacks (A NEW CITY'S STATION):
    the settlement dashboard's row for it, its zone checked on the market's own
    close; else (None, why)."""
    if not AUTO_STATIONS:
        return None, f"station {icao} has no IEM id / time zone on file"
    import twc_stations
    rows = twc_stations.stations()
    if not rows:
        return None, f"station {icao} is not on file and the settlement dashboard's list could not be read"
    row = twc_stations.by_icao(icao, rows)
    if row is None:
        return None, f"station {icao} is not on file nor on the settlement dashboard's list"
    tz = row["tz"]
    try:
        z = pytz.timezone(tz)
        close = datetime.fromisoformat(str(close_time).replace("Z", "+00:00")).astimezone(timezone.utc)
        last = eligible_days(start, end, days)[-1]
    except Exception:
        return None, f"station {icao}: no close time (or zone {tz}) to check its time zone on"
    ends = z.localize(datetime(last.year, last.month, last.day) + timedelta(hours=h1))
    gap = (ends - close).total_seconds() / 60.0
    if not 0.0 <= gap <= AUTO_CLOSE_MAX_MIN:
        return None, (f"station {icao}: the market closes {gap:.0f} min before its last window ends in "
                      f"{tz}, not 0-{AUTO_CLOSE_MAX_MIN:.0f}: the zone does not fit")
    return (icao[1:], tz), ""


def parse_market(m: dict) -> Tuple[Optional[dict], str]:
    """(spec, '') for a precipitation-count scalar market (the weekdays, the
    weekend nights: any day set parse_day_set reads), else (None, why).
    spec: {floor, cap, y0, y1, start, end (ISO), station (ICAO), iem, tz,
    h0, h1 (local window hours), thr, city, days (eligible weekdays, Mon=0,
    sorted)}, plus auto: True on a station the dashboard's list gave
    (auto_station)."""
    t = str(m.get("ticker") or "")
    rules = str(m.get("rules_primary") or "")
    pay, per, st = _PAY_RE.search(rules), _PERIOD_RE.search(rules), _STATION_RE.search(rules)
    if not pay or not per or not st:
        return None, (f"{t}: not a 'linear payout ... qualifying <days> (...) ... from <h> to <h> "
                      f"local time' scalar")
    y0, n0, y1, n1 = (float(x) for x in pay.groups())
    cs = m.get("custom_strike") or {}
    try:
        floor, cap = float(cs.get("scalar_floor")), float(cs.get("scalar_cap"))
    except (TypeError, ValueError):
        floor, cap = n0, n1
    if (floor, cap) != (n0, n1) or not cap > floor or (y0, y1) != (0.0, 1.0):
        return None, f"{t}: payout range {n0:g}-{n1:g} vs custom strike {floor:g}-{cap:g}"
    inner = per.group(2).strip()
    dm = _DATES_RE.search(inner)
    if not dm:
        return None, f"{t}: no '<from|between> <date> <through|and> <date>, inclusive' in '({inner})'"
    names = inner[:dm.start()].strip()
    days = parse_day_set(per.group(1), names)
    if days is None:
        return None, f"{t}: day set '{per.group(1)}' ({names or 'no days named'})"
    start, end = _day(dm.group(1)), _day(dm.group(2))
    if start is None or end is None or not start < end or (end - start).days > 220:
        return None, f"{t}: window {dm.group(1)} .. {dm.group(2)}"
    icao = _ICAO_RE.findall(st.group(2))
    if not icao:
        return None, f"{t}: no K-station in '({st.group(2)})'"
    icao = icao[-1]
    h0, h1 = _hour24(st.group(3), st.group(4)), _hour24(st.group(5), st.group(6))
    if not 0 <= h0 < h1 <= 24:
        return None, f"{t}: window hours {h0}-{h1}"
    known, why = STATIONS.get(icao), ""
    if known is None:
        known, why = auto_station(icao, m.get("close_time"), start, end, days, h1)
        if known is None:
            return None, f"{t}: {why}"
    iem, tz = known
    return {"floor": floor, "cap": cap, "y0": y0, "y1": y1, "start": start.isoformat(),
            "end": end.isoformat(), "station": icao, "iem": iem, "tz": tz,
            "h0": h0, "h1": h1, "thr": float(st.group(7)), "city": st.group(1).strip(),
            "days": list(days), **({} if icao in STATIONS else {"auto": True})}, ""


def payout(spec: dict, n: float) -> float:
    """The YES payout at `n` qualifying weekdays: linear between the range's
    ends, capped, rounded DOWN to the cent once (the rules)."""
    x = min(max((n - spec["floor"]) / (spec["cap"] - spec["floor"]), 0.0), 1.0)
    y = spec["y0"] + (spec["y1"] - spec["y0"]) * x
    return math.floor(y * 100.0 + 1e-9) / 100.0


# ---------------------------------------------------------------------------
# the measure: hourly readings -> weekday states
_iem_last = [0.0]


def _iem_pause() -> None:
    wait = _iem_last[0] + IEM_GAP_SECS - time.monotonic()
    if wait > 0:
        time.sleep(wait)


def fetch_hourly_csv(iem: str, tz: str, d0: date, d1: date, http=requests) -> str:
    """The IEM's routine hourly readings (p01i) at `iem`, local time in `tz`,
    from d0 00:00 through d1 23:59 local: its CSV text."""
    e = d1 + timedelta(days=1)
    params = {"station": iem, "data": "p01i", "year1": d0.year, "month1": d0.month,
              "day1": d0.day, "year2": e.year, "month2": e.month, "day2": e.day,
              "tz": tz, "format": "onlycomma", "latlon": "no", "missing": "M",
              "trace": "T", "direct": "no", "report_type": "3"}
    for attempt in range(4):
        _iem_pause()
        try:
            r = http.get(IEM_ASOS_URL, params=params, timeout=HTTP_TIMEOUT,
                         headers={"User-Agent": USER_AGENT})
        finally:
            _iem_last[0] = time.monotonic()
        if (r.status_code == 429 or r.status_code >= 500) and attempt < 3:
            time.sleep(5 * (attempt + 1) ** 2)
            continue
        r.raise_for_status()
        if not r.text.startswith("station,valid,p01i"):
            raise RuntimeError(f"IEM {iem}: unexpected reply {r.text[:80]!r}")
        return r.text
    raise RuntimeError(f"IEM {iem}: no reply")


def parse_hourly(text: str) -> List[Tuple[datetime, Optional[float]]]:
    """[(local naive time, inches or None)] from fetch_hourly_csv's text; a
    trace reads 0."""
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        try:
            t = datetime.strptime(row["valid"], "%Y-%m-%d %H:%M")
        except (KeyError, ValueError):
            continue
        v = (row.get("p01i") or "").strip()
        if v in ("T", "t"):
            val: Optional[float] = 0.0
        else:
            try:
                val = float(v)
            except ValueError:
                val = None
        out.append((t, val))
    return out


def day_sums(rows: List[Tuple[datetime, Optional[float]]], h0: int, h1: int
             ) -> Dict[date, Tuple[float, int, int]]:
    """{local date: (sum, readings, hours missing)} over the window's clock
    hours h0 .. h1-1, each hour's reading the one that covers it most -- the
    hour a reading's accumulation ends 30 minutes before its stamp lies in
    (09:53 -> 9, 16:53 -> 16, 17:53 out; a top-of-the-hour reporter's 10:00
    -> 9, 17:00 -> 16): the latest when an hour has two (a correction), a
    reading with no value a missing hour."""
    by: Dict[Tuple[date, int], Tuple[datetime, Optional[float]]] = {}
    for t, v in rows:
        mid = t - timedelta(minutes=30)
        if not h0 <= mid.hour < h1:
            continue
        hour = mid.hour
        k = (mid.date(), hour)
        if k not in by or t >= by[k][0]:
            by[k] = (t, v)
    days: Dict[date, List[Optional[float]]] = {}
    for (d, _hr), (_t, v) in by.items():
        days.setdefault(d, []).append(v)
    out = {}
    for d, vals in days.items():
        known = [v for v in vals if v is not None]
        out[d] = (round(sum(known), 4), len(known), (h1 - h0) - len(known))
    return out


def day_state(s: Optional[Tuple[float, int, int]], thr: float = THRESHOLD_IN) -> Optional[int]:
    """1 a qualifying weekday, 0 not, None uncertain (no readings, or dry so
    far with more than MAX_MISSING_HOURS missing)."""
    if s is None:
        return None
    total, _n, missing = s
    if total > thr + 1e-9:
        return 1
    return 0 if missing <= MAX_MISSING_HOURS else None


def eligible_days(d0: date, d1: date, days=WEEKDAYS) -> List[date]:
    """The dates d0..d1 whose weekday (Mon=0) is in `days` (THE DAY SET)."""
    ds = frozenset(days)
    return [d0 + timedelta(days=k) for k in range((d1 - d0).days + 1)
            if (d0 + timedelta(days=k)).weekday() in ds]


def weekdays(d0: date, d1: date) -> List[date]:
    """Mon-Fri d0..d1: the weekday series' eligible days."""
    return eligible_days(d0, d1, WEEKDAYS)


def spec_days(spec: dict) -> Tuple[int, ...]:
    """A market's eligible weekdays (THE DAY SET); a spec cached before the
    day set was parsed (2026-12-01) is the weekday series' Mon-Fri."""
    return tuple(sorted(spec.get("days") or WEEKDAYS))


def season_bounds(start: date, end: date, season: int) -> Tuple[date, date]:
    """The contract's window moved to the season starting in `season`."""
    def mv(d: date) -> date:
        y = season + (d.year - start.year)
        try:
            return d.replace(year=y)
        except ValueError:                    # Feb 29
            return date(y, 2, 28)
    return mv(start), mv(end)


def hist_path(iem: str, season: int, h0: int, h1: int, start: date, end: date,
              days=WEEKDAYS) -> str:
    """A past season's cached states: the weekday series' file names as
    before, any other day set its own ("_d456": Fri-Sun), since a file holds
    the states of its days only."""
    ds = tuple(sorted(days))
    tag = "" if ds == WEEKDAYS else "_d" + "".join(str(d) for d in ds)
    return os.path.join(HIST_DIR, f"{iem}_{season}_{start:%m%d}-{end:%m%d}_{h0:02d}-{h1:02d}{tag}.json")


def season_states(iem: str, tz: str, h0: int, h1: int, start: date, end: date, season: int,
                  fetch: Callable = fetch_hourly_csv, cache: bool = True,
                  days=WEEKDAYS) -> Dict[str, Optional[int]]:
    """{ISO date: state} for every eligible day (`days`) of the window moved
    to `season` (a COMPLETE past season: cached on disk for good)."""
    path = hist_path(iem, season, h0, h1, start, end, days)
    if cache:
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)["states"]
        except (OSError, ValueError, KeyError):
            pass
    s0, s1 = season_bounds(start, end, season)
    sums = day_sums(parse_hourly(fetch(iem, tz, s0, s1)), h0, h1)
    states = {d.isoformat(): day_state(sums.get(d)) for d in eligible_days(s0, s1, days)}
    if cache:
        os.makedirs(HIST_DIR, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"iem": iem, "season": season, "window": [s0.isoformat(), s1.isoformat()],
                       "hours": [h0, h1], "days": sorted(days), "states": states}, f)
        replace_retry(tmp, path)
    return states


def count_window(states: Dict[str, Optional[int]], d0: date, d1: date,
                 days=WEEKDAYS) -> Tuple[int, int, int]:
    """(qualifying, eligible days, uncertain) over the eligible days (`days`)
    d0..d1 in `states`."""
    q = n = u = 0
    for d in eligible_days(d0, d1, days):
        v = states.get(d.isoformat(), None)
        n += 1
        if v is None:
            u += 1
        elif v:
            q += 1
    return q, n, u


# ---------------------------------------------------------------------------
# the rest of the window: climatology
def rest_counts(spec: dict, hist: Dict[int, Dict[str, Optional[int]]], r0: date,
                seasons: Optional[int] = None) -> List[Tuple[int, float]]:
    """[(season, qualifying days)] over the contract's window from `r0` to
    its end, in each of the last `seasons` (CLIM_SEASONS) seasons in `hist`
    (complete past seasons, {season: states}), each scaled to this season's
    eligible-day count (THE DAY SET) over the same span; a season with more
    than MAX_UNCERTAIN_DAYS uncertain days there is dropped (not replaced by
    an older one), its other uncertain days counted at its own rate."""
    seasons = CLIM_SEASONS if seasons is None else seasons
    start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    days = spec_days(spec)
    picked = sorted(hist, reverse=True)[:seasons]
    if r0 > end:
        return [(s, 0.0) for s in picked]
    w_now = len(eligible_days(r0, end, days))
    out = []
    for season in picked:
        off = season - start.year
        a, b = season_bounds(start, end, season)
        try:
            p0 = r0.replace(year=r0.year + off)
        except ValueError:
            p0 = date(r0.year + off, 2, 28)
        q, n, u = count_window(hist[season], max(p0, a), b, days)
        if u > MAX_UNCERTAIN_DAYS or n == 0:
            continue
        rate = q / max(n - u, 1)
        out.append((season, (q + u * rate) * w_now / n))
    return out


# ---------------------------------------------------------------------------
# the next weekdays: the National Blend
# (hi lead hours, a, b): p = logistic(a + b * logit(P_raw)) for a lead under
# hi, fit by precip_days_backtest.py --calibrate on archived NBE runs against
# this measure; a lead past the table's last row has no forecast (the
# climatology takes the day). Fit 2026-11-29 on 1,980 runs (every other day
# Dec 2025 - Mar 2026, 01Z / 13Z, the 33 stations), 7,126 station-weekdays;
# Brier out of sample, two folds (runs before / after Feb 1), recalibrated vs
# the station's monthly climatological rate:
#   lead < 24h  0.050 / 0.048  vs 0.128 / 0.095
#        < 48h  0.054 / 0.036  vs 0.095 / 0.076
#        < 72h  0.053 / 0.050  vs 0.097 / 0.084
#        < 96h  0.066 / 0.040  vs 0.100 / 0.068
#        < 132h 0.073 / 0.061  vs 0.095 / 0.076
# every bucket beating the climatology in both folds (the rule for a row).
# Extended 2026-11-30 (Jack: "Yes extend it to 11"): the same runs read 11
# days ahead (precip_days_backtest CALIB_DAYS_AHEAD), 14,796 station-weekdays;
# the five rows above refit unchanged, and the NBE's days 6-11 beat it too:
#        < 168h 0.085 / 0.072  vs 0.111 / 0.080
#        < 216h 0.089 / 0.065  vs 0.101 / 0.075
#        < 270h 0.097 / 0.065  vs 0.103 / 0.071
# On the 11/30 00Z run (4 forecast weekdays -> 7-8) the fairs moved 0.6c on
# average, at most 1.5c (IND -1.5c, ATL -1.4c, MSP -1.3c), THE PRIOR at half.
FORECAST_RECAL: List[Tuple[float, float, float]] = [
    (24.0, -0.2811, 1.2752), (48.0, -0.7383, 1.2323), (72.0, -0.2195, 1.2407),
    (96.0, -0.6498, 1.1107), (132.0, -0.3422, 1.0782),
    (168.0, -0.0463, 1.1112), (216.0, -0.1486, 1.084), (270.0, -0.1658, 1.0652)]


def forecast_off_why(spec: dict) -> Optional[str]:
    """None when FORECAST_RECAL was fit on this market's window (FORECAST_FIT:
    9-5 local, Mon-Fri, above 0.01 in), else why it has no forecast layer
    (THE DAY SET): its days fall to the climatology."""
    h0, h1, days, thr = FORECAST_FIT
    ds = spec_days(spec)
    if (spec["h0"], spec["h1"], ds) == (h0, h1, days) and abs(float(spec["thr"]) - thr) < 1e-9:
        return None
    return (f"off: uncalibrated window ({spec['h0']:02d}-{spec['h1']:02d} local "
            f"{','.join(DAY_NAMES[d][:3] for d in ds)}, above {float(spec['thr']):g} in; "
            f"FORECAST_RECAL was fit on {h0:02d}-{h1:02d} Mon-Fri, above {thr:g} in)")


def _logit(p: float) -> float:
    p = min(max(p, 1e-3), 1 - 1e-3)
    return math.log(p / (1 - p))


def recalibrate(p_raw: float, lead_h: float,
                table: Optional[List[Tuple[float, float, float]]] = None) -> Optional[float]:
    for hi, a, b in (FORECAST_RECAL if table is None else table):
        if lead_h < hi:
            return 1.0 / (1.0 + math.exp(-(a + b * _logit(p_raw))))
    return None


def window_utc(d: date, tz: str, h0: int, h1: int) -> Tuple[datetime, datetime]:
    """A weekday's [h0, h1) local window in UTC."""
    z = pytz.timezone(tz)
    ws = z.localize(datetime(d.year, d.month, d.day, h0)).astimezone(timezone.utc)
    we = z.localize(datetime(d.year, d.month, d.day, h1 % 24)).astimezone(timezone.utc)
    if h1 == 24:
        we += timedelta(days=1)
    return ws, we


def window_p_raw(periods: List[Tuple[datetime, float]], ws: datetime, we: datetime
                 ) -> Optional[float]:
    """P(>= 0.01 in over [ws, we)) from the NBE's 12-hour PoPs [(ftime, p)]
    (each the 12 hours ending at ftime), each weighted by the share of its 12
    hours the window covers: 1 - prod (1 - p_i) ^ f_i; None unless the
    periods cover the whole window."""
    lp = cov = 0.0
    for ft, p in periods:
        ov = (min(ft, we) - max(ft - timedelta(hours=12), ws)).total_seconds()
        if ov <= 0:
            continue
        cov += ov
        lp += (ov / 43200.0) * math.log(max(1.0 - min(p, 0.999), 1e-6))
    if cov < (we - ws).total_seconds() - 1:
        return None
    return 1.0 - math.exp(lp)


def parse_nbe(payload: dict) -> Tuple[Optional[datetime], List[Tuple[datetime, float]]]:
    """(runtime, [(ftime UTC, p12 0..1)]) of the newest run in an IEM mos.json
    payload ({'data': [...]}) or a cached one ({'runtime', 'rows'})."""
    rows = payload.get("data") if "data" in payload else payload.get("rows")
    runs: Dict[str, List[Tuple[datetime, float]]] = {}
    for r in rows or []:
        ft, p = r.get("ftime"), r.get("p12")
        rt = r.get("runtime") or payload.get("runtime")
        if ft is None or p is None or rt is None:
            continue
        try:
            t = datetime.fromisoformat(str(ft).replace("Z", "")).replace(tzinfo=timezone.utc)
            runs.setdefault(str(rt)[:16], []).append((t, float(p) / 100.0))
        except (TypeError, ValueError):
            continue
    if not runs:
        return None, []
    key = max(runs)
    rt = datetime.fromisoformat(key.replace("T", " ")).replace(tzinfo=timezone.utc)
    return rt, sorted(runs[key])


NBM_IDS = {"KDJT": "KPBI"}      # the NBM station list's name for the renamed airport


def fetch_nbe(icao: str, http=requests) -> Tuple[Optional[datetime], List[Tuple[datetime, float]]]:
    _iem_pause()
    try:
        r = http.get(IEM_MOS_URL, params={"station": NBM_IDS.get(icao, icao), "model": "NBE"},
                     timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    finally:
        _iem_last[0] = time.monotonic()
    r.raise_for_status()
    return parse_nbe(r.json())


def fetch_nbe_noaa(icaos, now: datetime):
    """THE BLEND FROM NOAA (nbm_text): (cycle, {station: IEM-shaped rows},
    how) of the newest update cycle NOAA has posted."""
    return nbm_text.station_rows(icaos, now)


def nbe_partial(runtime: datetime, periods: List[Tuple[datetime, float]]) -> Optional[str]:
    """Why a read run looks partly loaded at IEM (A WHOLE RUN), else None."""
    if not periods:
        return "no periods"
    first = (periods[0][0] - runtime).total_seconds() / 3600.0
    last = (periods[-1][0] - runtime).total_seconds() / 3600.0
    if first > NBE_FIRST_MAX_H:
        return f"its first period ends {first:.0f}h out"
    if last < NBE_MIN_REACH_H:
        return f"its last period ends {last:.0f}h out"
    gap = max(((b[0] - a[0]).total_seconds() / 3600.0 for a, b in zip(periods, periods[1:])),
              default=12.0)
    if gap > 12.0 + 1e-6:
        return f"a {gap:.0f}h gap between periods"
    return None


def forecast_days(spec: dict, first: date, runtime: Optional[datetime],
                  periods: List[Tuple[datetime, float]], now: datetime,
                  table: Optional[List[Tuple[float, float, float]]] = None
                  ) -> List[Tuple[date, float, float]]:
    """[(day, p, lead hours)] for the uncounted eligible days from `first` on
    whose window the run covers within the recalibration's reach (the lead is
    the run to the window's start), in order; it stops at the first day it
    cannot price. A window already open is priced from now on."""
    if runtime is None:
        return []
    end = date.fromisoformat(spec["end"])
    out = []
    for d in eligible_days(first, end, spec_days(spec)):
        ws, we = window_utc(d, spec["tz"], spec["h0"], spec["h1"])
        if we <= now:
            continue
        lead = (ws - runtime).total_seconds() / 3600.0
        pr = window_p_raw(periods, max(ws, now), we)
        p = recalibrate(pr, max(lead, 0.0), table) if pr is not None else None
        if p is None:
            break
        out.append((d, p, lead))
    return out


def poisson_binomial(ps: List[float]) -> List[float]:
    dist = [1.0]
    for p in ps:
        nxt = [0.0] * (len(dist) + 1)
        for k, w in enumerate(dist):
            nxt[k] += w * (1 - p)
            nxt[k + 1] += w * p
        dist = nxt
    return dist


def fair_payout(spec: dict, counted: float, fps: List[float], rest: List[float]) -> dict:
    """{'p', 'mean_n', 'n_p10', 'n_p90'}: the expected payout of counted + the
    forecast days' Poisson-binomial + each season's rest count, equally
    weighted."""
    dist = poisson_binomial(fps)
    vals = []
    tot = 0.0
    for r in rest:
        for k, w in enumerate(dist):
            n = counted + k + r
            tot += w * payout(spec, n) / len(rest)
            vals.append((n, w / len(rest)))
    vals.sort()
    acc, p10, p90 = 0.0, None, None
    for n, w in vals:
        acc += w
        if p10 is None and acc >= 0.1:
            p10 = n
        if p90 is None and acc >= 0.9:
            p90 = n
    mean_n = sum(n * w for n, w in vals)
    return {"p": round(min(max(tot, 0.0), 1.0), 4), "mean_n": round(mean_n, 2),
            "n_p10": round(p10 if p10 is not None else mean_n, 1),
            "n_p90": round(p90 if p90 is not None else mean_n, 1)}


# ---------------------------------------------------------------------------
# this season so far
def observed(spec: dict, rows: List[Tuple[datetime, Optional[float]]], now: datetime) -> dict:
    """observed_from_sums over hourly rows."""
    return observed_from_sums(spec, day_sums(rows, spec["h0"], spec["h1"]),
                              max((t for t, v in rows), default=None))


def observed_from_sums(spec: dict, sums: Dict[date, Tuple[float, int, int]],
                       last: Optional[datetime],
                       daily: Optional[Dict[str, Optional[float]]] = None) -> dict:
    """The season's eligible days (THE DAY SET: weekdays for the weekday
    series) whose window's last reading is in (`last`: the newest reading,
    local naive): {'counted', 'through' (ISO, the last such day),
    'uncertain', 'uncertain_days' (ISO), 'resolved' (uncertain days the
    station's daily total settled), 'next' (ISO, the first eligible day not
    yet counted), 'today_hit' (that day already over the threshold),
    'last_reading'}.
    DAILY RESOLVE: a day dry in the readings it has but missing some is
    NOT a qualifying day when the station's official daily total (`daily`,
    {ISO: inches}, fetch_daily_acis) is at most the threshold -- the window
    lies inside the climate day (local standard time: 9-5 standard, 8-4
    during daylight time; the nights' 5-10 PM 5-10 / 4-9), so the window's
    total cannot exceed the day's. One whose daily is over it, or missing,
    stays uncertain."""
    start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    counted = unc = resolved = 0
    unc_days: List[str] = []
    through = nxt = None
    today_hit = False
    for d in eligible_days(start, end, spec_days(spec)):
        close = datetime(d.year, d.month, d.day, spec["h1"] - 1, 45)   # the window's last reading
        if last is None or last < close:
            s = sums.get(d)
            today_hit = bool(s is not None and s[0] > spec["thr"] + 1e-9)
            nxt = d
            break
        st = day_state(sums.get(d), spec["thr"])
        if st is None and daily is not None:
            v = daily.get(d.isoformat())
            if v is not None and v <= spec["thr"] + 1e-9:
                st = 0
                resolved += 1
        if st is None:
            unc += 1
            unc_days.append(d.isoformat())
        elif st:
            counted += 1
        through = d.isoformat()
    return {"counted": counted, "through": through, "uncertain": unc,
            "uncertain_days": unc_days, "resolved": resolved,
            "next": nxt.isoformat() if nxt else None, "today_hit": today_hit,
            "last_reading": last.isoformat() if last else None}


ACIS_URL = "https://data.rcc-acis.org/StnData"
DAILY_TTL_SECS = 6 * 3600        # an unresolved weekday's daily is read again after this


def parse_pcpn(v) -> Optional[float]:
    """An ACIS daily precipitation -> inches: 'T' 0.0; 'M' / 'S' / an
    accumulated 'A' total / anything unreadable None (missing)."""
    s = str(v if v is not None else "").strip()
    if s in ("T", "t"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return None


def fetch_daily_acis(icao: str, d0: date, d1: date, http=requests) -> Dict[str, Optional[float]]:
    """{ISO date: inches or None} of the station's official daily
    precipitation (ACIS, the CLI's record), d0..d1."""
    r = http.post(ACIS_URL, json={"sid": icao, "sdate": d0.isoformat(), "edate": d1.isoformat(),
                                  "elems": [{"name": "pcpn"}]},
                  timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    js = r.json()
    if js.get("error"):
        raise RuntimeError(f"ACIS {icao}: {str(js['error'])[:120]}")
    return {str(d): parse_pcpn(v) for d, v in js.get("data") or []}


# THE EL NINO TILT (2026-11-29; the parent session's flag, checked here). CPC's
# 12 Nov 2026 discussion: El Nino Advisory, Nino-3.4 +2.5C, El Nino "likely
# through January-March 2027 (remaining greater than a 79% chance)",
# "strong-to-very strong"; ONI (ERSSTv6) ASO 2026 +2.5. The hourly record
# (2012-2025) holds only two strong El Nino seasons, so the tilt is read off
# the stations' official DAILY record from 1980: a weekday "wet" on a daily
# total >= ENSO_PROXY_IN (0.05 in: the proxy whose season counts track the
# hourly 9-5 count best, median r 0.75 over 2012-2025), and the station's
# factor = its mean wet-weekday count over the window LEFT (r0 .. the end)
# in the strong El Nino seasons (ONI NDJ >= 1.4: ENSO_SEASONS) / its mean
# over every season since DAILY_FIRST_SEASON. Strong El Nino Dec-Jun: Las
# Vegas x1.58, Phoenix x1.48, Los Angeles x1.43, San Diego x1.34, Orlando
# x1.25, Tampa x1.19, Austin x1.18, Dallas / West Palm Beach x1.15; the Ohio
# Valley and Great Lakes x0.93. Left out one El Nino season at a time
# (precip_days_backtest.py --enso: payout space, the cities' ranges, before
# the season) the pre-season RMSE went 24.5c -> 23.4c at half strength, never
# worse (1982 29.4 -> 26.7, 1991 23.6 even, 1997 29.5 -> 28.9, 2009 21.9 ->
# 20.3, 2015 23.6 -> 22.7, 2023 16.5 -> 16.1), on the hourly truth 2015 27.4 ->
# 26.9c and 2023 20.5 -> 20.4c; at full strength 23.9c, worse in 1991 and 2023
# (25.4c, 17.8c; hourly 2023 21.8c). So the rest-of-window counts are
# multiplied by 1 + ENSO_SHRINK x (factor - 1), ENSO_SHRINK 0.5, in a season
# named in ENSO_ON_SEASONS only (IMM_PRECIP_DAYS_ENSO_ON= turns it off).
# A station with fewer than ENSO_MIN_EN El Nino seasons on record takes none.
ENSO_PROXY_IN = 0.05
ENSO_SEASONS = (1982, 1991, 1997, 2009, 2015, 2023)
ENSO_ON_SEASONS = tuple(int(x) for x in os.environ.get(
    "IMM_PRECIP_DAYS_ENSO_ON", "2026").split(",") if x.strip())
ENSO_SHRINK = float(os.environ.get("IMM_PRECIP_DAYS_ENSO_SHRINK", "0.5"))
ENSO_MIN_EN = 3
ENSO_MAX_MISSING = 5


def _wet_weekdays(daily: Dict[str, Optional[float]], a: date, b: date,
                  days=WEEKDAYS) -> Optional[float]:
    """Eligible days (`days`, THE DAY SET: weekdays by default) a..b with a
    daily total >= ENSO_PROXY_IN, scaled over the missing ones; None past
    ENSO_MAX_MISSING missing."""
    wk = eligible_days(a, b, days)
    if not wk:
        return 0.0
    vals = [daily.get(d.isoformat()) for d in wk]
    miss = sum(1 for v in vals if v is None)
    if miss > ENSO_MAX_MISSING:
        return None
    return sum(1 for v in vals if v is not None and v >= ENSO_PROXY_IN - 1e-9) * len(wk) / (len(wk) - miss)


def enso_factor(spec: dict, daily: Dict[str, Optional[float]], r0: date,
                exclude: Tuple[int, ...] = ()) -> Optional[dict]:
    """{'factor', 'raw', 'en', 'seasons'}: THE EL NINO TILT for the window left
    from `r0`, every season before the contract's (`exclude`: the backtest's
    held-out season); None without ENSO_MIN_EN El Nino seasons on record."""
    start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    if r0 > end:
        return None
    counts = {}
    for season in range(DAILY_FIRST_SEASON, start.year):
        if season in exclude:
            continue
        a, b = season_bounds(start, end, season)
        off = season - start.year
        try:
            p0 = r0.replace(year=r0.year + off)
        except ValueError:
            p0 = date(r0.year + off, 2, 28)
        c = _wet_weekdays(daily, max(a, p0), b, spec_days(spec))
        if c is not None:
            counts[season] = c
    en = [counts[s_] for s_ in ENSO_SEASONS if s_ in counts]
    if len(en) < ENSO_MIN_EN or not counts:
        return None
    mean_all = sum(counts.values()) / len(counts)
    if mean_all <= 0:
        return None
    raw = (sum(en) / len(en)) / mean_all
    return {"factor": round(1.0 + ENSO_SHRINK * (raw - 1.0), 4), "raw": round(raw, 4),
            "en": len(en), "seasons": len(counts)}


# THE PRIOR (rebuilt 2026-11-30, Jack: "yes rebuild it"): the LEVEL of the
# history part only. The rest of the window's season counts are scaled by
# w + (1 - w) x k: k = the range's middle / the climatology's mean count over
# the whole window (prior_k, clamped to PRIOR_K_BOUNDS), w rising from
# PRIOR_W0 at the start to 1 once PRIOR_FULL_AT of the window's weekdays are
# counted. The counted weekdays, the forecast days and the El Nino tilt are
# not blended.
# Why the level: Kalshi set the ranges on this measure's history -- the
# middles sit within 1.2 weekdays of the 2012-2025 means on average -- but
# not everywhere (Portland 45.5 against 36.9, Seattle 39.0 / 35.8, Detroit
# 24.0 / 21.7; Minneapolis 17.0 / 19.3, New Orleans 17.0 / 19.2), and the
# contract settles on The Weather Company's readings, not the IEM archive
# this climatology is read from. Where the two levels part, the prior splits
# the difference; it knows nothing about this season, so it leaves alone
# what does (the weekdays counted, the forecast, the El Nino tilt).
# The 11/29 version blended the whole payout toward 50c on a backtest whose
# 50c had look-ahead (this season's ranges, centred on 2012-2025, scored on
# 2017-2025: 28.8c against the model's 29.7c on Dec 1). Re-scored without
# it (precip_days_backtest.py --prior: each target season's range centred on
# the seasons before it), the model alone and a flat 50c tie on Dec 1 (28.9c
# / 29.0c, the model better in 5 of 9 seasons) and the model wins from Jan 1
# (26.9c / 29.0c); the 11/29 blend never helped (29.0c on Dec 1, 27.0c on
# Jan 1). Even with the look-ahead, this season's middles predicted the
# 2017-2025 counts no better than the trailing climatology (RMSE 4.7 / 4.6
# weekdays). And the blend cut the parts that know this season: the forecast
# days moved halfway to the climatology scored worse out of sample in 15 of
# 16 lead x fold cells, and the El Nino tilt at the quarter strength it left
# on Dec 1 scored 23.7c against 23.4c at half (proxy truth, 6 seasons).
# PRIOR_W0 is a judgment, not a fit: without look-ahead the range's middle IS
# the climatology (k = 1), so no backtest can weigh it, and on this measure
# the middles carried no extra skill. Its case was the settlement source.
# OFF 2026-11-30 (Jack: "Yes, turn it off"), PRIOR_W0 1 (it was 0.5; the env
# IMM_PRECIP_DAYS_PRIOR_W0=0.5 brings it back), on the check of that case:
# - The contract settles on The Weather Company's routine hourly readings
#   stamped after the window opens and at or before it closes (specials not
#   added; a missing reading 0.00): this file's measure.
# - Weather Underground's (The Weather Company's) KPDX hourly readings matched
#   IEM's hour for hour on 7 of 7 near-threshold weekdays, Dec 2025 - Feb 2026.
# - Kalshi set the ranges from 30 years of hourly records. Portland's 30-61
#   reaches the 2008-2010 seasons (56-64 qualifying weekdays), inflated by
#   0.01-0.02 hourly readings on officially dry days that Weather Underground
#   shows too (2009-12-01: 0.02 at 12:53, the daily total 0.00); since 2012
#   Portland ran 28-49 (mean 36.6). Most other ranges sit on their since-2012
#   minimum and maximum (Austin 7-21, Boston 18-29, San Diego 4-16 exactly).
PRIOR_W0 = float(os.environ.get("IMM_PRECIP_DAYS_PRIOR_W0", "1.0"))
PRIOR_FULL_AT = 0.35
PRIOR_K_BOUNDS = (0.67, 1.5)


def prior_weight(elapsed: float) -> float:
    """The climatology level's own weight against the range's middle with
    `elapsed` of the window's weekdays counted (THE PRIOR)."""
    return min(1.0, PRIOR_W0 + (1.0 - PRIOR_W0) * max(elapsed, 0.0) / PRIOR_FULL_AT)


def prior_k(spec: dict, hist: Dict[int, Dict[str, Optional[int]]],
            seasons: Optional[int] = None) -> Optional[float]:
    """THE PRIOR's target level: the count at the range's middle over the
    climatology's mean count for the whole window (rest_counts from the
    window's first day, no El Nino tilt), clamped to PRIOR_K_BOUNDS; None
    without a usable season."""
    full = rest_counts(spec, hist, date.fromisoformat(spec["start"]), seasons)
    if not full:
        return None
    c = sum(r for _s, r in full) / len(full)
    if c <= 0:
        return None
    lo, hi = PRIOR_K_BOUNDS
    return min(max((spec["floor"] + spec["cap"]) / 2.0 / c, lo), hi)


def market_fair(spec: dict, hist: Dict[int, Dict[str, Optional[int]]], obs: dict,
                runtime: Optional[datetime], periods: List[Tuple[datetime, float]],
                now: datetime, seasons: Optional[int] = None,
                table: Optional[List[Tuple[float, float, float]]] = None,
                require_nbe: bool = True, min_seasons: Optional[int] = None,
                daily_long: Optional[Dict[str, Optional[float]]] = None
                ) -> Tuple[Optional[dict], str]:
    """(row, '') for one market from its station's past seasons (`hist`), this
    season's observation (`obs`, observed_from_sums) and the newest NBE run,
    else (None, why). The forecast weekdays run from the first uncounted one;
    the climatology takes the rest of the window after the last of them, its
    level blended by THE PRIOR (prior_weight, prior_k). `require_nbe`=False
    and `min_seasons` are the backtest's (no archived run for a past season;
    its own history floor). A window FORECAST_RECAL was not fit on
    (forecast_off_why) has no forecast layer and needs no run: the
    climatology takes its days from the first uncounted one (THE DAY SET)."""
    end = date.fromisoformat(spec["end"])
    days = spec_days(spec)
    if obs.get("uncertain", 0) > MAX_OPEN_UNCERTAIN:
        return None, f"{obs['uncertain']} uncertain weekdays so far (missing readings)"
    first = date.fromisoformat(obs["next"]) if obs.get("next") else None
    fc: List[Tuple[date, float, float]] = []
    fc_off = forecast_off_why(spec)
    if first is not None and fc_off is None:
        stale = runtime is None or (now - runtime).total_seconds() > NBE_MAX_AGE_HOURS * 3600
        if stale and require_nbe:
            return None, "no NBE run" if runtime is None else \
                f"NBE run {runtime:%m-%d %H:%MZ} is over {NBE_MAX_AGE_HOURS:g}h old"
        if not stale:
            fc = forecast_days(spec, first, runtime, periods, now, table)
        if obs.get("today_hit") and fc and fc[0][0] == first:
            fc[0] = (fc[0][0], 1.0, fc[0][2])     # already over the threshold mid-window
    if first is None:
        r0 = end + timedelta(days=1)
    elif fc:
        r0 = fc[-1][0] + timedelta(days=1)
    else:
        r0 = first
    rc = rest_counts(spec, hist, r0, seasons)
    # THE EL NINO TILT: a strong El Nino season's rest, from the daily record
    tilt = None
    if daily_long and date.fromisoformat(spec["start"]).year in ENSO_ON_SEASONS:
        tilt = enso_factor(spec, daily_long, r0)
        if tilt is not None:
            rc = [(s_, r * tilt["factor"]) for s_, r in rc]
    need = CLIM_MIN_SEASONS if min_seasons is None else min_seasons
    if len(rc) < need:
        return None, f"{len(rc)} complete seasons of history (need {need})"
    # an uncertain weekday so far counts at the climatology's daily rate
    unc_rate = 0.0
    if obs.get("uncertain"):
        q, n = 0.0, 0
        s0 = date.fromisoformat(spec["start"])
        for season in sorted(hist, reverse=True)[:seasons or CLIM_SEASONS]:
            a, b = season_bounds(s0, end, season)
            qq, nn, uu = count_window(hist[season], a, b, days)
            q, n = q + qq, n + nn - uu
        unc_rate = q / max(n, 1)
    counted = obs.get("counted", 0) + obs.get("uncertain", 0) * unc_rate
    fps = [p for _d, p, _l in fc]
    # THE PRIOR: the rest's level, by the share of the window's weekdays
    # already counted; p_model is the fair without it
    s0 = date.fromisoformat(spec["start"])
    n_all = max(len(eligible_days(s0, end, days)), 1)
    frac = len(eligible_days(s0, date.fromisoformat(obs["through"]), days)) / n_all \
        if obs.get("through") else 0.0
    w = prior_weight(frac)
    k = prior_k(spec, hist, seasons)
    level = w + (1.0 - w) * (k if k is not None else 1.0)
    p_model = fair_payout(spec, counted, fps, [r for _s, r in rc])["p"]
    f = fair_payout(spec, counted, fps, [r * level for _s, r in rc])
    f = dict(f, p_model=p_model, prior_w=round(w, 3),
             prior_k=round(k, 4) if k is not None else None, elapsed=round(frac, 3))
    return dict(f, counted=obs.get("counted", 0), uncertain=obs.get("uncertain", 0),
                resolved=obs.get("resolved", 0),
                through=obs.get("through"), next=obs.get("next"),
                today_hit=bool(obs.get("today_hit")),
                forecast=[[d.isoformat(), round(p, 3), round(l, 1)] for d, p, l in fc],
                forecast_off=fc_off,
                rest_from=r0.isoformat(), clim_seasons=len(rc),
                clim_mean=round(sum(r for _s, r in rc) / len(rc), 2),
                enso_factor=tilt["factor"] if tilt else None,
                enso_raw=tilt["raw"] if tilt else None,
                nbe_run=runtime.isoformat() if runtime and fc_off is None else None), ""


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


def _template_candidate(s: dict) -> bool:
    """A weather series that may be this template's (AUTO-ENROLL): PRECIP in
    its ticker, or TEMPLATE_TAG in its contract's file name."""
    urls = " ".join(str(s.get(k) or "") for k in ("contract_url", "contract_terms_url"))
    return "PRECIP" in str(s.get("ticker") or "") or TEMPLATE_TAG in urls


def classify(markets: List[dict]) -> Tuple[Optional[dict], str]:
    """({'sample'}, '') when the open markets are this scalar template
    (parse_market), plus 'skipped': {ticker: why} for the ones that do not
    read (ONE CITY, NOT THE SERIES); (None, the first why) when more than half
    of them do not."""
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
    re-listed and each candidate not in SERIES (_template_candidate) re-read
    once its verdict is RETRY_SECS old (AUTO-ENROLL), one with no open market
    at every pass, one an older classifier rejected (CLASSIFY_VERSION) at once.
    A series whose read fails keeps its verdict; a listing with no series at
    all raises (the caller keeps the file's)."""
    found = dict(old.get("series") or {})
    rejected = dict(old.get("rejected") or {})
    at = float(old.get("discovered_at") or 0.0)
    if not AUTO_ENABLE:
        return {}, rejected, at

    def outdated(v: dict) -> bool:
        return v.get("why") != NO_OPEN_MARKET and int(v.get("v") or 1) != CLASSIFY_VERSION
    if now_ts - at < DISCOVER_SECS and not any(outdated(v) for v in rejected.values()):
        return found, rejected, at
    js = _get(get_json, "/series", {"category": SERIES_CATEGORY})
    listed = [s for s in js.get("series") or [] if isinstance(s, dict)]
    if not listed:
        raise RuntimeError("the weather category listed no series")
    names = sorted({str(s.get("ticker") or "") for s in listed if _template_candidate(s)})
    rejected = {s: v for s, v in rejected.items() if s in names}     # (a series Kalshi dropped)
    out: Dict[str, dict] = {}
    for s in names:
        if not s or s in SERIES:
            continue
        last = found.get(s) or rejected.get(s) or {}
        if last and last.get("why") != NO_OPEN_MARKET \
                and now_ts - float(last.get("at") or 0.0) < RETRY_SECS \
                and (s in found or not outdated(last)):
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
            rejected[s] = {"at": now_ts, "why": why, "v": CLASSIFY_VERSION}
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


MAX_HIST_READS = 60          # new season reads a pass (each cached for good)
DAILY_HIST_TTL_DAYS = 30.0   # a station's daily history is read again after this
DAILY_FIRST_SEASON = 1980    # the daily history's first season (THE EL NINO TILT reads it all)


def daily_hist_path(icao: str) -> str:
    return os.path.join(HIST_DIR, f"{icao}_daily.json")


def station_daily(icao: str, last_day: date, daily: Callable = None,
                  now_ts: Optional[float] = None) -> Dict[str, Optional[float]]:
    """{ISO: inches} of the station's official daily precipitation from
    DAILY_FIRST_SEASON's December through `last_day` (ACIS, cached
    DAILY_HIST_TTL_DAYS in HIST_DIR); {} when it cannot be read."""
    daily = daily or fetch_daily_acis
    now_ts = time.time() if now_ts is None else now_ts
    path = daily_hist_path(icao)
    try:
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        if now_ts - float(js.get("at") or 0) < DAILY_HIST_TTL_DAYS * 86400 \
                and str(js.get("through") or "") >= last_day.isoformat() \
                and str(js.get("from") or "9999") <= date(DAILY_FIRST_SEASON, 12, 1).isoformat():
            return js["days"]
    except (OSError, ValueError, KeyError):
        pass
    try:
        days = daily(icao, date(DAILY_FIRST_SEASON, 12, 1), last_day)
    except Exception as ex:
        _log(f"! daily history {icao} failed: {type(ex).__name__}: {str(ex)[:120]}")
        return {}
    os.makedirs(HIST_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"icao": icao, "at": now_ts, "from": date(DAILY_FIRST_SEASON, 12, 1).isoformat(),
                   "through": last_day.isoformat(), "days": days}, f)
    replace_retry(tmp, path)
    return days


def resolve_states(states: Dict[str, Optional[int]], daily: Dict[str, Optional[float]],
                   thr: float = THRESHOLD_IN) -> Dict[str, Optional[int]]:
    """DAILY RESOLVE over a past season: an uncertain weekday whose official
    daily total is at most the threshold did not qualify. The IEM's older
    records (seasons before 2012 at nearly every station: 30-114 uncertain
    weekdays a season) read an hour with no precipitation group as missing;
    this settles those days the way observed_from_sums settles this season's."""
    out = dict(states)
    for d, v in states.items():
        if v is None:
            x = daily.get(d)
            if x is not None and x <= thr + 1e-9:
                out[d] = 0
    return out


def station_history(iem: str, tz: str, spec: dict, budget: List[int],
                    fetch: Callable = fetch_hourly_csv,
                    daily_hist: Optional[Dict[str, Optional[float]]] = None
                    ) -> Dict[int, Dict[str, Optional[int]]]:
    """{season: states} for the last CLIM_SEASONS complete seasons before the
    contract's, from the cache, reading at most budget[0] missing ones; each
    season's uncertain weekdays settled by the station's daily history
    (resolve_states) when it is given."""
    start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    days = spec_days(spec)
    out = {}
    for season in range(start.year - 1, max(FIRST_SEASON, start.year - CLIM_SEASONS) - 1, -1):
        path = hist_path(iem, season, spec["h0"], spec["h1"], start, end, days)
        if not os.path.exists(path):
            if budget[0] <= 0:
                continue
            budget[0] -= 1
        try:
            st = season_states(iem, tz, spec["h0"], spec["h1"], start, end, season, fetch=fetch,
                               days=days)
            out[season] = resolve_states(st, daily_hist, spec["thr"]) if daily_hist else st
        except Exception as ex:
            _log(f"! history {iem} {season} failed: {type(ex).__name__}: {str(ex)[:120]}")
    return out


def market_key(spec: dict) -> str:
    """The cache key of a market's station x window x hours (x its day set,
    any but the weekday series': their key unchanged)."""
    k = f"{spec['iem']}|{spec['start']}|{spec['end']}|{spec['h0']}-{spec['h1']}"
    ds = spec_days(spec)
    return k if ds == WEEKDAYS else k + "|d" + "".join(str(d) for d in ds)


def write_fair_file(path: str = PRECIP_DAYS_FILE, now: Optional[datetime] = None,
                    get_json: Optional[Callable] = None,
                    markets_in: Optional[Dict[str, List[dict]]] = None,
                    fetch: Callable = fetch_hourly_csv, nbe: Callable = fetch_nbe,
                    daily: Callable = fetch_daily_acis, noaa: Optional[Callable] = None
                    ) -> Tuple[int, int]:
    """Build and atomically write the fair file; returns (markets with a fair,
    open markets without one). Kalshi's weather category is listed every
    DISCOVER_SECS (AUTO-ENROLL: discover; not with `markets_in`), the named
    and joined series' open markets re-read every EVENTS_TTL_SECS and after
    each listing (`markets_in`: {series: [market]} for tests), this
    season's readings every OBS_TTL_SECS and each station's NBE every
    NBE_TTL_SECS; a failed read reuses the file's (an observation older than
    OBS_MAX_AGE_MIN, a run older than NBE_MAX_AGE_HOURS: no fair), and so
    does a run read before IEM has all of it (nbe_partial), read again the
    next pass. THE BLEND FROM NOAA (2026-12-16, nbm_text): each pass first
    reads the newest update cycle from NOAA (`noaa`, default fetch_nbe_noaa)
    for every station with a forecast layer, its run taking the file's place
    when newer; the IEM is read only for a station NOAA did not give, and
    never replaces a newer run with an older one."""
    now = now or datetime.now(timezone.utc)
    ts = now.timestamp()
    old = _read_json(path)
    specs: Dict[str, dict] = {k: v for k, v in (old.get("specs") or {}).items()
                              if isinstance(v, dict)}
    specs_at = float(old.get("specs_at") or 0.0)
    joined, rejected, disc_at = dict(old.get("series") or {}), dict(old.get("rejected") or {}), \
        float(old.get("discovered_at") or 0.0)
    missing: Dict[str, str] = {}
    # ONE CITY, NOT THE SERIES: the family's open markets this writer cannot
    # read, kept between the hourly reads (a market with a spec is not one)
    unread: Dict[str, str] = {str(t): str(w) for t, w in (old.get("unread") or {}).items()
                              if t not in specs}
    if markets_in is None:
        try:
            joined, rejected, disc_at = discover(old, ts, get_json)
        except Exception as ex:
            _log(f"weather category read failed ({type(ex).__name__}: {str(ex)[:120]}); "
                 f"the file's series stand")
        names = set(SERIES) | set(joined)
        # a series no longer named or joined (IMM_PRECIP_DAYS_AUTO=0) leaves at once
        specs = {t: s_ for t, s_ in specs.items() if s_.get("series") in names}
        unread = {t: w for t, w in unread.items() if t.split("-", 1)[0] in names}
        if ts - specs_at >= EVENTS_TTL_SECS or not specs or disc_at == ts:
            try:
                markets_in = {s: _open_markets(get_json, s) for s in sorted(names)}
            except Exception as ex:
                _log(f"markets read failed ({type(ex).__name__}: {str(ex)[:120]}); "
                     f"the file's markets stand")
    if markets_in is not None:
        was, unread = unread, {}
        specs = {}
        for s, ms in markets_in.items():
            for m in ms:
                t = str(m.get("ticker") or "")
                spec, why = parse_market(m)
                if spec is None:
                    unread[t] = why
                    if was.get(t) != why:
                        _log(f"! {t} stands aside alone: {why}")
                    continue
                specs[t] = dict(spec, event=str(m.get("event_ticker") or ""), series=s)
                if spec.get("auto") and t not in (old.get("specs") or {}):
                    _log(f"{t}: station {spec['station']} ({spec['city']}, {spec['tz']}) "
                         f"from the settlement dashboard's list")
        specs_at = ts
    missing.update(unread)
    obs_cache: Dict[str, dict] = dict(old.get("obs") or {})
    nbe_cache: Dict[str, dict] = dict(old.get("nbe") or {})
    # THE BLEND FROM NOAA (Jack 2026-12-16: "yes build it"): the NBE's PoPs
    # change only at the 01/07/13/19Z cycles and the IEM keeps the 00Z / 12Z
    # copies of the 19Z / 07Z content, ~5 hours late; NOAA's own bulletins
    # come first, the IEM for a station NOAA did not give
    noaa_gave: set = set()
    noaa_old = old.get("nbe_noaa") or {}
    noaa_st = {"cycle": noaa_old.get("cycle"), "at": noaa_old.get("at"),
               "how": noaa_old.get("how"), "stations": noaa_old.get("stations"), "error": None}
    want = sorted({sp["station"] for sp in specs.values() if forecast_off_why(sp) is None})
    if nbm_text.ENABLE and want:
        try:
            cyc, got, how = (noaa or fetch_nbe_noaa)(want, now)
            if cyc is None:
                noaa_st["error"] = how
            else:
                took = 0
                for st, rows in got.items():
                    rt_n, per_n = parse_nbe({"data": rows})
                    if rt_n is None or nbe_partial(rt_n, per_n):
                        continue
                    noaa_gave.add(st)
                    nc = nbe_cache.get(st) or {}
                    crt = datetime.fromisoformat(nc["runtime"]) if nc.get("runtime") else None
                    if crt is None or rt_n > crt:
                        nbe_cache[st] = {"at": ts, "runtime": rt_n.isoformat(), "src": "noaa",
                                         "periods": [[f.isoformat(), p] for f, p in per_n]}
                        took += 1
                if cyc.isoformat() != noaa_st["cycle"]:
                    _log(f"NBE from NOAA: the {cyc:%m-%d %H}Z update for {len(noaa_gave)} of "
                         f"{len(want)} station(s), {took} newer than the file's ({how})")
                noaa_st.update(cycle=cyc.isoformat(), at=now.isoformat(), how=how,
                               stations=len(noaa_gave))
        except Exception as ex:
            noaa_st["error"] = f"{type(ex).__name__}: {str(ex)[:160]}"
        if noaa_st["error"] and noaa_st["error"] != noaa_old.get("error"):
            _log(f"! NBE from NOAA failed ({noaa_st['error']}); the IEM's runs stand in")
    budget = [MAX_HIST_READS]
    hists: Dict[str, Dict[int, Dict[str, Optional[int]]]] = {}
    dailies: Dict[str, Dict[str, Optional[float]]] = {}
    out: Dict[str, dict] = {}
    stamp = now.isoformat()
    for t, spec in sorted(specs.items()):
        key = market_key(spec)
        if key not in hists:
            _s0, _s1 = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
            dh = station_daily(spec["station"], season_bounds(_s0, _s1, _s0.year - 1)[1],
                               daily=daily, now_ts=ts)
            dailies[spec["station"]] = dh
            hists[key] = station_history(spec["iem"], spec["tz"], spec, budget, fetch,
                                         daily_hist=dh)
        start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
        z = pytz.timezone(spec["tz"])
        today_l = now.astimezone(z).date()
        # this season's readings
        if today_l >= start:
            oc = obs_cache.get(key) or {}
            if ts - float(oc.get("at") or 0) >= OBS_TTL_SECS:
                # INCREMENTAL: from OBS_REREAD_DAYS before the first uncounted
                # weekday (late corrections), the whole season once a day
                full = (not oc.get("sums") or not oc.get("next")
                        or ts - float(oc.get("full_at") or 0) >= 86400)
                since = start if full else max(
                    start, date.fromisoformat(oc["next"]) - timedelta(days=OBS_REREAD_DAYS))
                try:
                    rows = parse_hourly(fetch(spec["iem"], spec["tz"], since, min(today_l, end)))
                    new = day_sums(rows, spec["h0"], spec["h1"])
                    merged = {d: v for d, v in (oc.get("sums") or {}).items()
                              if not full and date.fromisoformat(d) < since}
                    merged.update({d.isoformat(): list(v) for d, v in new.items()})
                    last = max((r[0] for r in rows), default=None)
                    if last is None and oc.get("last"):
                        last = datetime.fromisoformat(oc["last"])
                    sums0 = {date.fromisoformat(d): tuple(v) for d, v in merged.items()}
                    oc = obs_cache[key] = {
                        "at": ts, "full_at": ts if full else float(oc.get("full_at") or 0),
                        "last": last.isoformat() if last else None, "sums": merged,
                        "next": observed_from_sums(spec, sums0, last).get("next"),
                        # the dailies read so far ride along (DAILY RESOLVE)
                        "daily": dict(oc.get("daily") or {}),
                        "daily_at": float(oc.get("daily_at") or 0)}
                except Exception as ex:
                    _log(f"! readings {spec['iem']} failed: {type(ex).__name__}: {str(ex)[:120]}")
            if not oc.get("last"):
                missing[t] = "no readings this season"
                continue
            last = datetime.fromisoformat(oc["last"])
            age_min = (now.astimezone(z).replace(tzinfo=None) - last).total_seconds() / 60.0
            if age_min > OBS_MAX_AGE_MIN:
                missing[t] = f"the newest reading is {age_min:.0f}m old"
                continue
            sums = {date.fromisoformat(d): tuple(v) for d, v in (oc.get("sums") or {}).items()}
            # DAILY RESOLVE (observed_from_sums): an uncertain weekday's
            # official daily total, read once (a missing one again after
            # DAILY_TTL_SECS: the CLI posts a day late)
            daily_c: Dict[str, Optional[float]] = dict(oc.get("daily") or {})
            obs = observed_from_sums(spec, sums, last, daily_c)
            need = [d for d in obs["uncertain_days"]
                    if d not in daily_c or (daily_c.get(d) is None and
                                            ts - float(oc.get("daily_at") or 0) >= DAILY_TTL_SECS)]
            if need:
                try:
                    got = daily(spec["station"], date.fromisoformat(min(need)),
                                date.fromisoformat(max(need)))
                    daily_c.update({d: got.get(d) for d in need})
                    oc = obs_cache[key] = dict(oc, daily=daily_c, daily_at=ts)
                    obs = observed_from_sums(spec, sums, last, daily_c)
                except Exception as ex:
                    _log(f"! daily {spec['station']} failed: {type(ex).__name__}: {str(ex)[:120]}")
        else:
            obs = {"counted": 0, "through": None, "uncertain": 0,
                   "next": eligible_days(start, end, spec_days(spec))[0].isoformat(),
                   "today_hit": False, "last_reading": None}
        # the newest NBE run (a market with the forecast layer only: THE DAY SET)
        rt, per = None, []
        if forecast_off_why(spec) is None:
            nc = nbe_cache.get(spec["station"]) or {}
            if spec["station"] not in noaa_gave and ts - float(nc.get("at") or 0) >= NBE_TTL_SECS:
                try:
                    rt, per = nbe(spec["station"])
                    why = nbe_partial(rt, per) if rt is not None else None
                    if why:
                        # A WHOLE RUN: keep the cached run ("at" unchanged, so the
                        # next pass reads again); log each partial run once
                        seen = f"{rt.isoformat()} {len(per)} {why}"
                        if nc.get("partial") != seen:
                            kept = f"the {nc['runtime'][5:16]} run" if nc.get("runtime") else "no run"
                            _log(f"NBE {spec['station']} {rt:%m-%d %H}Z run is partly loaded "
                                 f"({len(per)} periods, {why}): keeping {kept}, reading again next pass")
                        nc = nbe_cache[spec["station"]] = dict(nc, partial=seen)
                    elif rt is not None and nc.get("runtime") \
                            and datetime.fromisoformat(nc["runtime"]) > rt:
                        # the file's run (NOAA's) is newer: kept, read again after the TTL
                        nc = nbe_cache[spec["station"]] = dict(nc, at=ts)
                    elif rt is not None:
                        nc = nbe_cache[spec["station"]] = {
                            "at": ts, "runtime": rt.isoformat(),
                            "periods": [[f.isoformat(), p] for f, p in per]}
                except Exception as ex:
                    _log(f"! NBE {spec['station']} failed: {type(ex).__name__}: {str(ex)[:120]}")
            rt = datetime.fromisoformat(nc["runtime"]) if nc.get("runtime") else None
            per = [(datetime.fromisoformat(f), float(p)) for f, p in nc.get("periods") or []]
        row, why = market_fair(spec, hists[key], obs, rt, per, now,
                               daily_long=dailies.get(spec["station"]))
        if row is None:
            missing[t] = why
            continue
        out[t] = dict(row, event=spec["event"], fetched_at=stamp, station=spec["station"],
                      iem=spec["iem"], tz=spec["tz"], h0=spec["h0"], h1=spec["h1"],
                      floor=spec["floor"], cap=spec["cap"],
                      window=[spec["start"], spec["end"]], thr=spec["thr"],
                      days=list(spec_days(spec)), series=spec.get("series"))
    # (a station nobody has checked by hand quotes only off a fair row)
    unread.update({t: f"{why} (a station from the dashboard's list)" for t, why in missing.items()
                   if (specs.get(t) or {}).get("auto")})
    payload = {"generated_at": stamp, "markets": out, "missing": missing, "unread": unread,
               "series": joined, "rejected": rejected, "discovered_at": disc_at,
               "specs": specs, "specs_at": specs_at, "obs": obs_cache, "nbe": nbe_cache,
               "nbe_noaa": noaa_st,
               "model": {"nbe_noaa": nbm_text.ENABLE,
                         "nbe_noaa_hours": list(nbm_text.UPDATE_HOURS),
                         "clim_seasons": CLIM_SEASONS, "clim_min": CLIM_MIN_SEASONS,
                         "prior_w0": PRIOR_W0, "prior_full_at": PRIOR_FULL_AT,
                         "prior_k_bounds": list(PRIOR_K_BOUNDS),
                         "enso_on": list(ENSO_ON_SEASONS), "enso_shrink": ENSO_SHRINK,
                         "enso_seasons": list(ENSO_SEASONS), "enso_proxy_in": ENSO_PROXY_IN,
                         "threshold_in": THRESHOLD_IN, "max_missing_hours": MAX_MISSING_HOURS,
                         "max_uncertain_days": MAX_UNCERTAIN_DAYS,
                         "max_open_uncertain": MAX_OPEN_UNCERTAIN,
                         "forecast_recal": FORECAST_RECAL,
                         "forecast_fit": [FORECAST_FIT[0], FORECAST_FIT[1],
                                          list(FORECAST_FIT[2]), FORECAST_FIT[3]],
                         "auto": AUTO_ENABLE, "auto_stations": AUTO_STATIONS,
                         "nbe_max_age_h": NBE_MAX_AGE_HOURS,
                         "nbe_first_max_h": NBE_FIRST_MAX_H, "nbe_min_reach_h": NBE_MIN_REACH_H,
                         "obs_max_age_min": OBS_MAX_AGE_MIN}}
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fo:
        json.dump(payload, fo, indent=1)
    replace_retry(tmp, path)
    return len(out), len(missing)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=PRECIP_DAYS_FILE)
    a = ap.parse_args(argv)
    ok, miss = write_fair_file(a.out)
    print(f"{ok} markets priced, {miss} without a fair -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
