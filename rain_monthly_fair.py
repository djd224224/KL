#!/usr/bin/env python3
"""Monthly rain fair values for incentive_mm's monthly rain gate.

KXRAIN<CITY>M-<YYMON>-<K> ("If the total precipitation at CLIORD in Chicago
in Oct 2026 is strictly greater than 3 inches, then the market resolves to
Yes") settles on the station's NWS climate report (CLI) month total. Jack
2026-10-01: "quote these monthly rain markets, with an algorithm like how you
quote the dailies KXRAINCHIM-26OCT, KXRAINAUSM-26OCT". The dailies' algorithm:
a fair value from the NWS forecast decides WHETHER the bot joins the touch,
never WHERE (it stands aside when the touch fights the fair by more than the
tolerance), and the bot never quotes the day the rain is measured. The
monthly version, on rain_monthly.py's calibrated model:
  - fair = P(month-to-date + rest of month > K): the month-to-date from the
    CLI, IEM daily obs and today's running total
    (rain_monthly.effective_mtd); the rest by Monte Carlo over 28-46 years
    of the station's history with the NWS gridpoint forecast injected over
    its horizon (rain_monthly.simulate_remaining) -- Brier skill 62% over
    43,080 walk-forward predictions on the climatology backbone; since
    2026-11-28 the GFS / ECMWF runs price the days past the NWS horizon
    and the NWS days' history share (rain_monthly MODEL GUIDANCE);
  - the station is read from each event's own rules ("at CLIORD"), never a
    fixed map: October's KXRAINCHIM settles at O'Hare (CLIORD), not the
    Midway rain_monthly.py was verified on in July;
  - a monthly is measured on every day of its month, so "never the rain
    day" becomes: the event stands aside while it rains at the station (the
    latest observation, younger than OBS_MAX_AGE_MIN, shows precipitation
    in the last hour or a precipitation weather code) and for DRY_MIN after
    the last wet observation; and it stops for good at 22:00 ET the day
    before the month's last day (the cutoff, set in incentive_mm);
  - rungs within BOUNDARY_IN of the month-to-date stand aside (obs vs CLI
    rounding), and every rung of an event whose last CLI is older than
    rain_monthly.STALE_CLI_HOURS.
Writes RAIN_MONTHLY_FILE: per market p and its event; per event the
month-to-date, CLI date, station, wet state, last wet observation and
staleness. The gate in incentive_mm fails CLOSED on all of it.

PERIOD TOTALS (Jack 2026-10-04: "quote KXRAINNAPAM and similar families
based on rain feed"). KXRAINNAPAM-01NOV26-31MAR27-T20 ("If the total
precipitation at KAPC in Napa in ... is strictly greater than 20 inches")
sums The Weather Company's daily values at the station over the period in
the ticker (DDMONYY-DDMONYY, both days inclusive -- the rules' own "from
November 1, 2026 through March 31, 2027" must agree, else the event has no
station and stands aside). Napa lists months and the November-March season;
KXRAINNYCW the week. Same fair, P(to date + rest > K), with three changes:
  - no CLI at these stations: the to-date is IEM's daily summaries for the
    period's past days (ACIS fills a day IEM lacks) plus today's running
    total; more than PERIOD_MAX_MISSING_DAYS unread days, or an unread day
    the station was last seen wet on, is stale (fail closed);
  - the rest is drawn from WHOLE calendar-aligned windows of the station's
    history (a wet November says something about the season), the NWS
    forecast injected over its horizon as above, and the historical part
    smoothed by a log-normal kernel (PERIOD_KERNEL_SIGMA): 28 Napa seasons
    never saw 30 inches, which is not a 0% chance. Leave-one-out over those
    seasons, strikes 10-35: Brier 0.1123 raw, 0.1115 at sigma 0.15;
  - rain matters only inside the period: before it starts the event reads
    dry (no observation needed) and no rung is a boundary rung (the to-date
    is zero, nothing measured), so the season quotes through October's
    storms, and stands aside in them from November 1.
Station codes come from the rules: "at CLIORD", "at KAPC", "at NYC in",
"(KBOS; ...", "(KONT) in", or a named place (STATION_ALIASES).

Standalone:  python rain_monthly_fair.py [--out path] [--period-series S,..]
"""

import argparse
import calendar
import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import random
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

import pytz
import requests

import rain_monthly as rm


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


STATUS_DIR = os.environ.get(
    "IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")
KALSHI_MARKETS_URL = os.environ.get(
    "IMM_RAIN_MONTHLY_MARKETS_URL",
    "https://api.elections.kalshi.com/trade-api/v2/markets")
ALL_SERIES = ("KXRAINAUSM,KXRAINCHIM,KXRAINCLLM,KXRAINCMHM,KXRAINDALM,KXRAINDENM,"
              "KXRAINHOUM,KXRAINLAXM,KXRAINLEXM,KXRAINMIAM,KXRAINMKEM,KXRAINNYCM,"
              "KXRAINPVDM,KXRAINSEAM,KXRAINSFOM,KXRAINSTPM,"
              # the six Kalshi listed for November (2026-10-26)
              "KXRAINATLM,KXRAINBOSM,KXRAINDCM,KXRAININDM,KXRAINMINM,KXRAINNOLAM")
SERIES = tuple(s.strip() for s in os.environ.get(
    "IMM_RAIN_MONTHLY_SERIES", ALL_SERIES).split(",") if s.strip())
# period-total series priced on every write; incentive_mm adds any other
# KXRAIN period series its programs feed shows (write_fair_file's
# period_series)
PERIOD_SERIES = tuple(s.strip() for s in os.environ.get(
    "IMM_RAIN_PERIOD_SERIES", "KXRAINNAPAM,KXRAINNYCW").split(",") if s.strip())
PERIOD_KERNEL_SIGMA = _env_float("IMM_RAIN_PERIOD_KERNEL_SIGMA", 0.15)
PERIOD_MAX_MISSING_DAYS = int(_env_float("IMM_RAIN_PERIOD_MAX_MISSING_DAYS", 1))
PERIOD_MAX_DAYS = 400
N_SAMPLES = int(_env_float("IMM_RAIN_MONTHLY_SAMPLES", rm.N_SAMPLES))
OBS_MAX_AGE_MIN = _env_float("IMM_RAIN_MONTHLY_OBS_MAX_AGE_MIN", 90)
BOUNDARY_IN = _env_float("IMM_RAIN_MONTHLY_BOUNDARY_IN", rm.BOUNDARY_IN)
EVENTS_TTL_SECS = 3600
HTTP_TIMEOUT = 30
# A MONTH THAT HAS NOT STARTED READS DRY (Jack 2026-11-26: "they should have 1k
# on each side when they go live. make sure ALL the rain month cities would be
# picked up"). The December programs run 11/27 06:01Z - 11/29 05:00Z, all of
# it before December 1, but a monthly event read the station's weather from
# the day it was listed: at 17:35Z 11/26 eleven of the 34 December cities (ATL
# CMH DC EWR IND LEX PHIL PIT SEA STL TTN) read "raining at the station" on
# Thanksgiving rain that cannot count toward December, so the gate stood them
# aside. A monthly event before its month's first day (the station's own
# date) now reads dry with no observation and no remembered wet one, as a
# period event before its first day already does (2026-10-04) and as the snow
# months do. From the 1st the station's weather counts again.
# IMM_RAIN_MONTHLY_BEFORE_DRY=0 reads the weather before the month again.
MONTHLY_BEFORE_DRY = os.environ.get("IMM_RAIN_MONTHLY_BEFORE_DRY", "1") == "1"

# A MONTH THAT HAS NOT STARTED HAS NO TO-DATE READS (Jack 2026-11-27: "fix the
# 4 cities with no fair"). At the 12:37Z 11/27 write, IEM's daily read for
# December (api/1/daily.json?...&month=12) answered 502 for CLL, CMH, DFW and
# DEN, so the four cities' December events had no fair and their 28 strikes
# stood aside until the 12:53Z write. Before the month's first day (the
# station's date) its to-date is 0 by definition -- effective_mtd built 0 from
# empty reads -- so the CLI, IEM daily and currents reads are skipped, as
# period_to_date does before a period. The model's history and forecast are
# still read. IMM_RAIN_MONTHLY_BEFORE_NO_READ=0 reads them again.
MONTHLY_BEFORE_NO_READ = os.environ.get("IMM_RAIN_MONTHLY_BEFORE_NO_READ", "1") == "1"

# A FAILED READ KEEPS THE LAST FAIR (2026-11-27, the same 502s). An event whose
# fair fails this write keeps the previous file's markets as they were, their
# fetched_at unchanged, for up to CARRY_MAX_MIN after that fetch -- the IMM's
# own staleness line (RAIN_MONTHLY_TTL_MIN, 30) -- so the gate keeps quoting
# through a one-write outage and still fails closed on a longer one, as it
# already did when a whole refresh failed ("A failed refresh keeps the old
# file"). The event stays in `missing`; its state says how many markets it
# carried and keeps the last stale-report flag. The fresh observation still
# decides wet / dry. IMM_RAIN_MONTHLY_CARRY_MAX_MIN=0 drops them at once.
CARRY_MAX_MIN = _env_float("IMM_RAIN_MONTHLY_CARRY_MAX_MIN", 30.0)

# A RESTART NEVER DROPS A SERIES (2026-11-27). The IMM's refresher passes the
# cities beyond the named list (monthly_series) from its programs feed, which
# is empty until the restarted bot's first universe refresh -- and the
# writer's first pass runs before that. At the 13:58Z 11/27 restart the event
# cache was past its hour, so that pass re-read Kalshi for the named series
# alone and wrote 44 of 72 events: the 14 auto-enrolled cities (ABQ DTW EWR LV
# OKC PHIL PHX PIT SATX SGF STL TPA TTN WPB) stood aside "no monthly rain fair"
# from 14:01 to 14:11Z. Every series the last file carried (events_series) is
# now read along with the ones passed; one with no open events adds nothing.
# IMM_RAIN_MONTHLY_SERIES_CARRY=0 reads only what is passed.
SERIES_CARRY = os.environ.get("IMM_RAIN_MONTHLY_SERIES_CARRY", "1") == "1"


def month_not_started(spec: dict, year: int, month: int, now: datetime) -> bool:
    """Is `now`, at the station's own date, before the 1st of (year, month)?"""
    try:
        return now.astimezone(pytz.timezone(spec["tz"])).date() < date(year, month, 1)
    except Exception:
        return False


def carried_markets(old: dict, event: str, now_ts: float) -> Dict[str, dict]:
    """The previous file's markets of `event` still inside CARRY_MAX_MIN of
    their fetch (A FAILED READ KEEPS THE LAST FAIR), as they were."""
    if CARRY_MAX_MIN <= 0:
        return {}
    out: Dict[str, dict] = {}
    for t, m in (old.get("markets") or {}).items():
        if not isinstance(m, dict) or m.get("event") != event:
            continue
        try:
            fetched = datetime.fromisoformat(str(m["fetched_at"])).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        if now_ts - fetched <= CARRY_MAX_MIN * 60:
            out[t] = dict(m)
    return out

# CLI code (the rules' "at CLIxxx") -> station spec in rain_monthly.STATIONS'
# shape. Seeded from rain_monthly's verified stations, plus O'Hare (CLIORD,
# KXRAINCHIM from Oct 2026). A code missing here leaves its event without a
# fair -- stood aside, never guessed.
CLI_STATIONS: Dict[str, dict] = {
    v["iem"]: {k: v[k] for k in ("icao", "iem", "net", "name", "lat", "lon", "tz")}
    for v in rm.STATIONS.values()}
CLI_STATIONS["ORD"] = {"icao": "KORD", "iem": "ORD", "net": "IL_ASOS",
                       "name": "Chicago O'Hare", "lat": 41.995, "lon": -87.934,
                       "tz": "US/Central"}
# the cities added 2026-10-01 (Jack: "yes add all the cities"): every code
# the October rules name, checked live that day on all three feeds -- IEM
# currents ({state}_ASOS), IEM's CLI (K + code, a full September) and ACIS
# (K + code) -- coordinates from ACIS, zones from IEM's local-vs-UTC stamps
for _code, _net, _name, _lat, _lon, _tz in (
        ("CLL", "TX_ASOS", "College Station Easterwood", 30.588, -96.364, "US/Central"),
        ("CMH", "OH_ASOS", "Columbus John Glenn", 39.991, -82.881, "US/Eastern"),
        ("LAX", "CA_ASOS", "Los Angeles Intl", 33.938, -118.387, "US/Pacific"),
        ("LEX", "KY_ASOS", "Lexington Bluegrass", 38.041, -84.606, "US/Eastern"),
        ("MKE", "WI_ASOS", "Milwaukee Mitchell", 42.947, -87.897, "US/Central"),
        ("PVD", "RI_ASOS", "Providence T.F. Green", 41.722, -71.433, "US/Eastern"),
        ("SFO", "CA_ASOS", "San Francisco Intl", 37.619, -122.375, "US/Pacific")):
    CLI_STATIONS[_code] = {"icao": f"K{_code}", "iem": _code, "net": _net,
                           "name": _name, "lat": _lat, "lon": _lon, "tz": _tz}
# the six cities Kalshi listed for November (2026-10-26: Atlanta, Boston,
# Washington DC, Indianapolis, Minneapolis, New Orleans), the codes their
# November rules name, checked live that day the same way -- IEM currents
# ({state}_ASOS; DCA files under VA_ASOS), IEM's CLI (K + code, all of
# September-October) and ACIS (pcpn records from 1928-1946) -- coordinates
# from ACIS
for _code, _net, _name, _lat, _lon, _tz in (
        ("ATL", "GA_ASOS", "Atlanta Hartsfield-Jackson", 33.62972, -84.44224, "US/Eastern"),
        ("BOS", "MA_ASOS", "Boston Logan", 42.36057, -71.00975, "US/Eastern"),
        ("DCA", "VA_ASOS", "Washington Reagan National", 38.84721, -77.03454, "US/Eastern"),
        ("IND", "IN_ASOS", "Indianapolis Intl", 39.72515, -86.2816, "US/Eastern"),
        ("MSP", "MN_ASOS", "Minneapolis-St. Paul Intl", 44.88523, -93.23133, "US/Central"),
        ("MSY", "LA_ASOS", "New Orleans Armstrong", 29.99755, -90.27772, "US/Central")):
    CLI_STATIONS[_code] = {"icao": f"K{_code}", "iem": _code, "net": _net,
                           "name": _name, "lat": _lat, "lon": _lon, "tz": _tz}
# the period-total stations (2026-10-04), checked live that day on IEM
# currents + daily ({state}_ASOS) and ACIS (record from 1998-05-22 for Napa,
# 28 full November-March seasons); coordinates from ACIS
CLI_STATIONS["APC"] = {"icao": "KAPC", "iem": "APC", "net": "CA_ASOS",
                       "name": "Napa County Airport", "lat": 38.2075,
                       "lon": -122.2804, "tz": "US/Pacific"}
# Ontario, California (2026-10-21, the model-coverage gap on KXRAINONT's
# one-day "Will it rain in Ontario, California on Feb 27, 2027?"), checked
# live that day on IEM currents + daily (CA_ASOS), ACIS (record from
# 1998-05-25, 28 Feb 27ths) and the NWS grid (SGX); coordinates from ACIS
CLI_STATIONS["ONT"] = {"icao": "KONT", "iem": "ONT", "net": "CA_ASOS",
                       "name": "Ontario Intl", "lat": 34.0531,
                       "lon": -117.5769, "tz": "US/Pacific"}
# rules that name the place rather than a CLI product ("at Central Park, New
# York City" on KXRAINNYCM)
STATION_ALIASES = {"Central Park": "NYC"}

# METAR present-weather tokens that mean precipitation at or near the station
_WET_RE = re.compile(r"(RA|DZ|SN|SG|PL|GR|GS|UP|TS|SH)")
_CLI_RE = re.compile(r"\bat\s+CLI([A-Z]{3})\b")
# the period rules' station: "(KBOS; BOS on the TWC daily dashboard)",
# "Ontario International Airport (KONT) in Ontario", "at KAPC in Napa", "at
# NYC in New York City"
_ICAO_PAREN_RE = re.compile(r"\(K([A-Z]{3})[;)]")
_ICAO_RE = re.compile(r"\bat\s+K([A-Z]{3})\b")
_CODE_RE = re.compile(r"\bat\s+([A-Z]{3})\s+in\b")
_PERIOD_SEG_RE = re.compile(r"(\d{2})([A-Z]{3})(\d{2})")
_RULES_PERIOD_RE = re.compile(
    r"\bfrom\s+([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})\s+through\s+"
    r"([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})")
_MONTH_NAMES = {n: i for i, n in enumerate(calendar.month_name) if n}


def _log(msg: str) -> None:
    # ASCII only: the IMM task console is cp1252
    print(f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} "
          f"[rain-monthly-fair] {msg}", flush=True)


def station_code(rules: str) -> Optional[str]:
    """The settlement station's code from a market's rules text: "at
    CLIxxx", "(Kxxx;" or "(Kxxx)", "at Kxxx", "at XXX in", else a named
    place in STATION_ALIASES."""
    for rx in (_CLI_RE, _ICAO_PAREN_RE, _ICAO_RE, _CODE_RE):
        m = rx.search(rules or "")
        if m:
            return m.group(1)
    for place, code in STATION_ALIASES.items():
        if re.search(rf"\bat\s+{re.escape(place)}\b", rules or ""):
            return code
    return None


# AUTO-MAPPED STATIONS (Jack 2026-10-26: "Enroll and prevent this issue in
# the future", after six November cities sat dark for want of hand rows). A
# code an open event's rules name that has no CLI_STATIONS row is resolved
# and checked the way the hand rows were (10/01, 10/26): the NWS station
# record (K + code: name, time zone, and the state from its county zone --
# KDCA's is VAC013, so VA_ASOS), then IEM currents ({state}_ASOS, an
# observation within AUTO_OBS_MAX_AGE_HOURS), IEM's CLI (K + code, a report
# within AUTO_CLI_MAX_AGE_DAYS) and ACIS (a precipitation record of
# AUTO_MIN_RECORD_YEARS or more, still current; coordinates from ACIS like
# the hand rows). A pass is kept in the file's "auto_stations"; a failure goes
# to "unmapped" with what failed and is tried again after AUTO_RETRY_SECS --
# its events get no fair meanwhile (the gate stands them aside), never a
# guessed station. The hand rows always win.
AUTO_OBS_MAX_AGE_HOURS = 6
AUTO_CLI_MAX_AGE_DAYS = 10
AUTO_MIN_RECORD_YEARS = 20
AUTO_RETRY_SECS = 6 * 3600
AUTO_STATIONS: Dict[str, dict] = {}       # code -> row, the file's, each write
_ZONE_RE = re.compile(r"([A-Z]{2})[CZ]\d{3}")


def station_spec(code: Optional[str]) -> Optional[dict]:
    """The station row for a code: the hand rows, then the auto-mapped."""
    if not code:
        return None
    return CLI_STATIONS.get(code) or AUTO_STATIONS.get(code)


def resolve_station(code: str, now: datetime, get: Callable = rm.http_json) -> dict:
    """An auto row for the station `code` names, or RuntimeError saying which
    check failed (see AUTO-MAPPED STATIONS)."""
    sid = f"K{code}"
    props = (get(f"https://api.weather.gov/stations/{sid}", tries=2)
             .get("properties") or {})
    tz = str(props.get("timeZone") or "")
    try:
        pytz.timezone(tz)
    except pytz.UnknownTimeZoneError:
        raise RuntimeError(f"{sid}: NWS gives no usable time zone ({tz!r})")
    zone = str(props.get("county") or props.get("forecast") or "").rstrip("/").rsplit("/", 1)[-1]
    m = _ZONE_RE.fullmatch(zone)
    if not m:
        raise RuntimeError(f"{sid}: no state in the NWS zone {zone!r}")
    net = f"{m.group(1)}_ASOS"
    row = (get(f"https://mesonet.agron.iastate.edu/api/1/currents.json"
               f"?station={code}&network={net}", tries=2).get("data") or [{}])[0]
    try:
        ob = datetime.fromisoformat(str(row.get("utc_valid") or "").replace("Z", "+00:00"))
    except ValueError:
        ob = None
    if ob is None or (now - ob).total_seconds() > AUTO_OBS_MAX_AGE_HOURS * 3600:
        raise RuntimeError(f"{code}: no IEM observation on {net} within "
                           f"{AUTO_OBS_MAX_AGE_HOURS}h ({row.get('utc_valid')!r})")
    cli = get(f"https://mesonet.agron.iastate.edu/json/cli.py?station={sid}"
              f"&year={now.year}", tries=2).get("results") or []
    days = sorted(str(r.get("valid") or "") for r in cli if r.get("valid"))
    if not days or days[-1] < (now - timedelta(days=AUTO_CLI_MAX_AGE_DAYS)).date().isoformat():
        raise RuntimeError(f"{sid}: no IEM CLI report within {AUTO_CLI_MAX_AGE_DAYS} days "
                           f"(last {days[-1] if days else None})")
    meta = (get(f"https://data.rcc-acis.org/StnMeta?sids={sid}&meta=name,ll,valid_daterange"
                f"&elems=pcpn", tries=2).get("meta") or [{}])[0]
    rng = ((meta.get("valid_daterange") or [[]])[0] or [None, None])
    try:
        first, last = date.fromisoformat(rng[0]), date.fromisoformat(rng[1])
    except (TypeError, ValueError, IndexError):
        raise RuntimeError(f"{sid}: no ACIS precipitation record ({rng!r})")
    if (now.date() - first).days < AUTO_MIN_RECORD_YEARS * 365 or \
            (now.date() - last).days > AUTO_CLI_MAX_AGE_DAYS:
        raise RuntimeError(f"{sid}: ACIS precipitation record {first}..{last} is too short "
                           f"or not current")
    lon, lat = (meta.get("ll") or [None, None])[:2]
    if lat is None or lon is None:
        raise RuntimeError(f"{sid}: ACIS gives no coordinates")
    return {"icao": sid, "iem": code, "net": net,
            "name": str(meta.get("name") or props.get("name") or sid),
            "lat": round(float(lat), 5), "lon": round(float(lon), 5), "tz": tz,
            "auto": True, "checked_at": now.isoformat(),
            "record": [first.isoformat(), last.isoformat()]}


def parse_period(event: str) -> Optional[Tuple[date, date]]:
    """KXRAINNAPAM-01NOV26-31MAR27 -> (2026-11-01, 2027-03-31): the event's
    two day segments, DDMONYY, both days inclusive. None for any other
    shape (the monthlies' 26OCT, a one-date ticker, a period that runs
    backwards or past PERIOD_MAX_DAYS)."""
    parts = event.split("-")
    if len(parts) < 3:
        return None
    days = []
    for seg in parts[1:3]:
        m = _PERIOD_SEG_RE.fullmatch(seg)
        month = rm.MONTHS.get(m.group(2)) if m else None
        if month is None:
            return None
        try:
            days.append(date(2000 + int(m.group(3)), month, int(m.group(1))))
        except ValueError:
            return None
    if not days[0] <= days[1] or (days[1] - days[0]).days > PERIOD_MAX_DAYS:
        return None
    return days[0], days[1]


def rules_period(text: str) -> Optional[Tuple[date, date]]:
    """The period a market's rules name ("from November 1, 2026 through
    March 31, 2027"), or None when they name none."""
    m = _RULES_PERIOD_RE.search(text or "")
    if not m:
        return None
    try:
        return (date(int(m.group(3)), _MONTH_NAMES[m.group(1)], int(m.group(2))),
                date(int(m.group(6)), _MONTH_NAMES[m.group(4)], int(m.group(5))))
    except (KeyError, ValueError):
        return None


def _signed_or_public(get_json: Optional[Callable], params: dict) -> dict:
    if get_json is not None:
        try:
            js = get_json("/markets", dict(params))
            if isinstance(js, dict):
                return js
        except Exception:
            pass
    for attempt in range(3):
        r = requests.get(KALSHI_MARKETS_URL, params=params, timeout=HTTP_TIMEOUT)
        if (r.status_code == 429 or r.status_code >= 500) and attempt < 2:
            time.sleep(3 * (attempt + 1) ** 2)
            continue
        r.raise_for_status()
        return r.json() or {}
    return {}


def all_series(period_series: Iterable[str] = (),
               monthly_series: Iterable[str] = ()) -> Tuple[str, ...]:
    """The monthly SERIES and any extra monthly series (a city the bot's
    programs feed shows that is not on the list yet), then PERIOD_SERIES and
    any extra period series, each once."""
    out: List[str] = []
    for s in (tuple(SERIES) + tuple(monthly_series or ()) + tuple(PERIOD_SERIES)
              + tuple(period_series or ())):
        if s and s not in out:
            out.append(s)
    return tuple(out)


def fetch_events(get_json: Optional[Callable] = None,
                 period_series: Iterable[str] = (),
                 monthly_series: Iterable[str] = ()) -> Dict[str, dict]:
    """Open rain-total events: event -> {"series", "code", "strikes":
    {ticker: K}}, plus "start"/"end" (ISO days) on a period event. The code
    comes from the rules; an event whose markets disagree on it, or whose
    rules name another period than its ticker, gets no code (stood aside)."""
    out: Dict[str, dict] = {}
    for s in all_series(period_series, monthly_series):
        js = _signed_or_public(get_json, {"series_ticker": s, "status": "open", "limit": 200})
        for m in js.get("markets") or []:
            ev = str(m.get("event_ticker") or "")
            t = str(m.get("ticker") or "")
            try:
                k = float(m.get("floor_strike"))
            except (TypeError, ValueError):
                continue
            if not ev or not t or str(m.get("strike_type") or "greater") != "greater":
                continue
            code = station_code(f"{m.get('rules_primary') or ''}")
            per = parse_period(ev)
            if per is not None:
                named = rules_period(f"{m.get('rules_secondary') or ''}")
                if named is not None and named != per:
                    code = None
            e = out.setdefault(ev, {"series": s, "code": code, "strikes": {}})
            if per is not None:
                e["start"], e["end"] = per[0].isoformat(), per[1].isoformat()
            if e["code"] != code:
                e["code"] = None
            e["strikes"][t] = k
    return out


def obs_state(spec: dict, now: datetime) -> dict:
    """The station's latest observation: {"wet": True/False/None, "obs_time",
    "phour", "wx"}. None = no observation younger than OBS_MAX_AGE_MIN."""
    try:
        data = rm.http_json(f"https://mesonet.agron.iastate.edu/api/1/currents.json"
                            f"?station={spec['iem']}&network={spec['net']}", tries=2)
        row = (data.get("data") or [{}])[0]
    except RuntimeError:
        return {"wet": None, "obs_time": None, "phour": None, "wx": None}
    t_s = str(row.get("utc_valid") or "")
    try:
        t = datetime.fromisoformat(t_s.replace("Z", "+00:00"))
    except ValueError:
        t = None
    phour = rm.parse_precip(row.get("phour"))
    wx = str(row.get("wxcodes") or "")
    if t is None or (now - t).total_seconds() > OBS_MAX_AGE_MIN * 60:
        return {"wet": None, "obs_time": t_s or None, "phour": phour, "wx": wx}
    wet = bool((phour or 0.0) > 0.0 or _WET_RE.search(wx))
    return {"wet": wet, "obs_time": t.isoformat(), "phour": phour, "wx": wx}


def period_history(key: str, now: datetime,
                   elem: str = "pcpn") -> Dict[str, Optional[float]]:
    """ACIS daily precipitation at the station from rm.HIST_YEARS back
    through yesterday: {YYYY-MM-DD: inches, None = missing}. One cached
    read a day per station. `elem` "snow" reads snowfall (the snow gate),
    and a station's "acis" id replaces its ICAO where the airport's own
    record is short (Denver's threaded DENthr)."""
    st = rm.STATIONS[key]
    last = (now - timedelta(days=1)).date()
    data = rm.cached_get_json(
        f"acis_period_{key}" if elem == "pcpn" else f"acis_{elem}_{key}", 86400,
        lambda: rm.http_json("https://data.rcc-acis.org/StnData", post_body={
            "sid": st.get("acis") or st["icao"],
            "sdate": f"{last.year - rm.HIST_YEARS}-01-01",
            "edate": last.isoformat(), "elems": [{"name": elem}]}))
    return {str(d): rm.parse_precip(v) for d, v in data.get("data") or []}


def period_segments(hist: Dict[str, Optional[float]],
                    days: List[date]) -> List[List[float]]:
    """The historical windows calendar-aligned with `days`, one per past
    year: the same month-days `back` years earlier (a target Feb 29 reads
    that year's Feb 28; a past Feb 29 the target lacks is not in it). A
    window reaching outside the record, or with more than max(1, 2%) of its
    days missing, is dropped; a missing day it keeps reads 0."""
    if not days:
        return [[]]
    years = sorted({int(k[:4]) for k in hist})
    if not years:
        return []
    segs = []
    for back in range(1, days[-1].year - years[0] + 1):
        vals: List[float] = []
        missing = 0
        for d in days:
            try:
                hd = date(d.year - back, d.month, d.day)
            except ValueError:
                hd = date(d.year - back, d.month, 28)
            k = hd.isoformat()
            if k not in hist:
                break
            v = hist[k]
            if v is None:
                missing += 1
                v = 0.0
            vals.append(v)
        if len(vals) == len(days) and missing <= max(1, len(days) // 50):
            segs.append(vals)
    return segs


def period_to_date(key: str, start: date, end: date, now: datetime,
                   last_wet_at: Optional[str] = None,
                   hist: Optional[Dict[str, Optional[float]]] = None) -> dict:
    """Precipitation already in the period: IEM's daily summaries for its
    past days (`hist`, the ACIS record, fills a day IEM lacks), plus today's
    running total while today is in it. Stale when more than
    PERIOD_MAX_MISSING_DAYS past days stay unread, or when the day of the
    station's last wet observation is unread (or is today, with no running
    total) -- rain known to have fallen that the total cannot count. An
    unread day after it saw no wet observation."""
    tz = pytz.timezone(rm.STATIONS[key]["tz"])
    today = now.astimezone(tz).date()
    out = {"obs": 0.0, "through": None, "stale": False, "missing": [],
           "pday": None, "notes": [], "in_period": start <= today <= end}
    if today < start:
        out["notes"].append("period not started")
        return out
    wet_day = None
    if last_wet_at:
        try:
            wet_day = datetime.fromisoformat(
                str(last_wet_at).replace("Z", "+00:00")).astimezone(tz).date()
        except ValueError:
            wet_day = today          # unreadable: assume it rained today
    last_past = min(end, today - timedelta(days=1))
    daily: Dict[str, float] = {}
    y, m = start.year, start.month
    while last_past >= start and (y, m) <= (last_past.year, last_past.month):
        daily.update(rm.fetch_iem_daily(key, y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    obs = 0.0
    d = start
    while d <= last_past:
        v = daily.get(d.isoformat())
        if v is None and hist is not None:
            v = hist.get(d.isoformat())
        if v is None:
            out["missing"].append(d.isoformat())
        else:
            obs += v
        d += timedelta(days=1)
    if last_past >= start:
        out["through"] = last_past.isoformat()
    if out["missing"]:
        out["notes"].append(f"{len(out['missing'])} past day(s) unread, counted 0")
        if len(out["missing"]) > PERIOD_MAX_MISSING_DAYS or (
                wet_day is not None and wet_day.isoformat() in out["missing"]):
            out["stale"] = True
    if out["in_period"]:
        pday, _t = rm.fetch_pday(key)
        out["pday"] = pday
        if pday is not None:
            obs += pday
        elif wet_day is not None and wet_day >= today:
            out["stale"] = True
            out["notes"].append("wet today but no running total")
    out["obs"] = round(obs, 3)
    return out


def simulate_period(key: str, start: date, end: date, now: datetime,
                    n_samples: int = N_SAMPLES,
                    rng: Optional[random.Random] = None,
                    hist: Optional[Dict[str, Optional[float]]] = None,
                    element: str = "quantitativePrecipitation",
                    kernel_sigma: Optional[float] = None,
                    hist_scale: float = 1.0,
                    extra_fc: Optional[Dict[str, dict]] = None) -> dict:
    """Monte Carlo of the rest of the period (inches): today's remaining
    hours on the forecast while today is in it; every later day of the
    period from one whole historical window, each forecast-horizon day
    replaced w.p. rm.FORECAST_WEIGHT by a forecast draw (the shared regime
    multiplier correlates them), and the window's historical part scaled by
    a mean-one log-normal kernel (PERIOD_KERNEL_SIGMA). The snow gate
    passes its snowfall history, element "snowfallAmount" and its own
    kernel; the resort snow gate a `hist_scale` too, which lifts a proxy
    station's history to the resort's level (the forecast, read at the
    resort itself, is not scaled). `extra_fc` ({local ISO day: a
    fetch_forecast_days row}, the snow gate's NBM days) fills the days after
    today the NWS grid does not reach, drawn as the grid's days are."""
    rng = rng or random.Random()
    tz = pytz.timezone(rm.STATIONS[key]["tz"])
    today = now.astimezone(tz).date()
    if today > end:
        raise ValueError("period is over")
    first = max(start, today + timedelta(days=1))
    days = [first + timedelta(days=i) for i in range((end - first).days + 1)]
    hist = hist if hist is not None else period_history(key, now)
    segs = period_segments(hist, days)
    if not segs:
        raise ValueError("no history window covers the period")
    fc = rm.fetch_forecast_days(key, now, element=element)

    def fc_for(day_iso: str) -> Optional[dict]:
        f = fc.get(day_iso)
        return f if f and f.get("complete") else None

    fc_today = fc_for(today.isoformat()) if start <= today <= end else None
    day_fc = [fc_for(d.isoformat()) for d in days]
    extra = 0
    for i, d in enumerate(days):
        f = (extra_fc or {}).get(d.isoformat())
        if day_fc[i] is None and f and f.get("complete"):
            day_fc[i] = f
            extra += 1
    fc_idx = [i for i, f in enumerate(day_fc) if f is not None]
    in_fc = set(fc_idx)
    if hist_scale != 1.0:
        segs = [[v * hist_scale for v in s] for s in segs]
    base = [sum(v for i, v in enumerate(s) if i not in in_fc) for s in segs]
    sig = PERIOD_KERNEL_SIGMA if kernel_sigma is None else kernel_sigma
    # rm._draw_day's chance and scale, taken once a day instead of once a draw:
    # the same draws in the same order, 40% less CPU inside the bot
    fc_draw = []
    for i in fc_idx:
        pop = min(max(day_fc[i]["pop"], 0.0), 0.99)
        mean_wet = max(day_fc[i]["qpf_in"], 0.002) / max(pop, 0.05)
        fc_draw.append((i, pop, mean_wet / rm.GAMMA_SHAPE))
    rand, gamma, weight, shape = rng.random, rng.gammavariate, rm.FORECAST_WEIGHT, rm.GAMMA_SHAPE
    totals = []
    for _ in range(n_samples):
        regime = math.exp(rng.gauss(0.0, rm.REGIME_SIGMA))
        total = rm._draw_day(fc_today, regime, rng) if fc_today is not None else 0.0
        j = rng.randrange(len(segs))
        past = base[j]
        for i, pop, scale in fc_draw:
            if rand() < weight:
                if rand() < pop:
                    total += gamma(shape, scale) * regime
            else:
                past += segs[j][i]
        if sig > 0 and past > 0:
            past *= math.exp(rng.gauss(-0.5 * sig * sig, sig))
        totals.append(total + past)
    totals.sort()
    return {"totals": totals, "n_segments": len(segs) if days else 0,
            "horizon_days": len(fc_idx), "fc_today": fc_today, "extra_days": extra}


def period_fair(event: str, info: dict, now: datetime,
                n_samples: int = N_SAMPLES,
                rng: Optional[random.Random] = None) -> Optional[dict]:
    """event_fair for a period event (info carries "start"/"end"); None
    when the station is unknown or the period is over."""
    spec = station_spec(info.get("code"))
    try:
        start = date.fromisoformat(str(info["start"]))
        end = date.fromisoformat(str(info["end"]))
    except (KeyError, ValueError):
        return None
    if spec is None or not info.get("strikes"):
        return None
    today = now.astimezone(pytz.timezone(spec["tz"])).date()
    if today > end:
        return None
    key = f"TWC{info['code']}"
    rm.STATIONS[key] = dict(spec, series=info.get("series", ""))
    hist = period_history(key, now)
    td = period_to_date(key, start, end, now, info.get("last_wet_at"), hist=hist)
    sim = simulate_period(key, start, end, now, n_samples=n_samples,
                          rng=rng or random.Random(), hist=hist)
    strikes = info["strikes"]
    p = rm.price_rungs(td["obs"], sim["totals"], sorted(set(strikes.values())))
    # before its first day the to-date is zero by definition -- nothing
    # measured, nothing to round -- so no rung is a boundary rung (else a T0
    # strike, KXRAINONT's one-day "Will it rain" of 2026-10-21, sits dark
    # until the day it is measured)
    boundary = [] if today < start else sorted(
        t for t, k in strikes.items() if abs(td["obs"] - k) < BOUNDARY_IN)
    return {"p": {t: round(p[k], 4) for t, k in strikes.items()},
            "boundary": boundary,
            "mtd": td["obs"], "cli_mtd": None, "cli_date": td["through"],
            "stale_cli": td["stale"], "pday": td["pday"], "notes": td["notes"],
            "horizon_days": sim["horizon_days"], "n_segments": sim["n_segments"],
            "in_period": td["in_period"], "missing_days": td["missing"]}


def event_fair(event: str, info: dict, now: datetime,
               n_samples: int = N_SAMPLES,
               rng: Optional[random.Random] = None) -> Optional[dict]:
    """Per-market fair for one event and its month-to-date state; None when
    the station or the month is unknown (the gate then stands aside). A
    period event (info "start"/"end") goes to period_fair."""
    if info.get("start"):
        return period_fair(event, info, now, n_samples=n_samples, rng=rng)
    code = info.get("code")
    spec = station_spec(code)
    ym = rm.parse_event_month(event)
    if spec is None or ym is None or not info.get("strikes"):
        return None
    key = f"CLI{code}"
    rm.STATIONS[key] = dict(spec, series=info.get("series", ""))
    year, month = ym
    if MONTHLY_BEFORE_NO_READ and month_not_started(spec, year, month, now):
        # A MONTH THAT HAS NOT STARTED HAS NO TO-DATE READS
        mtd = {"mtd": 0.0, "cli_mtd": None, "cli_date": None, "stale": False,
               "pday": None, "notes": ["month not started: to-date 0, no reads"]}
    else:
        mtd = rm.effective_mtd(key, year, month, now)
    if mtd.get("mtd") is None:
        return None
    sim = rm.simulate_remaining(key, year, month, now, n_samples=n_samples,
                                rng=rng or random.Random())
    strikes = info["strikes"]
    p = rm.price_rungs(float(mtd["mtd"]), sim["totals"], sorted(set(strikes.values())))
    return {"p": {t: round(p[k], 4) for t, k in strikes.items()},
            "boundary": sorted(t for t, k in strikes.items()
                               if abs(float(mtd["mtd"]) - k) < BOUNDARY_IN),
            "mtd": mtd["mtd"], "cli_mtd": mtd.get("cli_mtd"),
            "cli_date": mtd.get("cli_date"), "stale_cli": bool(mtd.get("stale")),
            "pday": mtd.get("pday"), "notes": mtd.get("notes") or [],
            "horizon_days": sim.get("horizon_days"),
            "n_segments": sim.get("n_segments"),
            # MODEL GUIDANCE (2026-11-28): days past the NWS horizon a model run priced
            "model_days": sim.get("model_days", 0), "models": sim.get("models") or [],
            "model_scale": sim.get("model_scale")}


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write_fair_file(path: str, now: Optional[datetime] = None,
                    get_json: Optional[Callable] = None,
                    events: Optional[Dict[str, dict]] = None,
                    fair_fn: Callable = event_fair,
                    obs_fn: Callable = obs_state,
                    period_series: Iterable[str] = (),
                    monthly_series: Iterable[str] = (),
                    resolve_fn: Callable = resolve_station) -> Tuple[int, int]:
    """Build and atomically write the fair file. Returns (events with a
    fair, events without one). Kalshi's open events are re-read hourly, and
    at once when `period_series` or `monthly_series` names a series the
    cached read lacks; a failed read reuses the previous file's. A station
    no row maps is auto-mapped (resolve_fn, see AUTO-MAPPED STATIONS). The
    last wet observation per event survives across writes (the DRY_MIN
    cool-down). A period event before its first day reads dry without an
    observation."""
    now = now or datetime.now(timezone.utc)
    ts = now.timestamp()
    old = _read_json(path)
    ev_cache = old.get("events") or {}
    events_at = old.get("events_at")
    want = all_series(period_series, monthly_series)
    have = old.get("events_series")
    # A RESTART NEVER DROPS A SERIES (see SERIES_CARRY): the last file's
    # series are read with this write's
    if SERIES_CARRY and have:
        carry = tuple(s for s in have if s not in want)
        if carry:
            monthly_series = tuple(monthly_series or ()) + carry
            want = all_series(period_series, monthly_series)
    if events is None:
        # a file from before the period families (no events_series) is
        # re-read at once
        if ev_cache and ts - float(events_at or 0) < EVENTS_TTL_SECS \
                and have is not None and set(want) <= set(have):
            events = ev_cache
            want = tuple(have)
        else:
            try:
                events = fetch_events(get_json, period_series, monthly_series)
                events_at = ts
            except Exception as e:
                if not ev_cache:
                    raise
                _log(f"! Kalshi event read failed ({type(e).__name__}); "
                     f"reusing {len(ev_cache)} cached")
                events = ev_cache
                want = tuple(have) if have is not None else want
    # the auto-mapped stations: the file's, plus any code an open event names
    # that no row maps (a failure is retried after AUTO_RETRY_SECS)
    AUTO_STATIONS.clear()
    AUTO_STATIONS.update({c: v for c, v in (old.get("auto_stations") or {}).items()
                          if isinstance(v, dict)})
    unmapped: Dict[str, dict] = dict(old.get("unmapped") or {})
    for code in sorted({str(i.get("code")) for i in events.values() if i.get("code")}):
        if station_spec(code) is not None:
            unmapped.pop(code, None)
            continue
        if ts - float((unmapped.get(code) or {}).get("at") or 0) < AUTO_RETRY_SECS:
            continue
        try:
            AUTO_STATIONS[code] = resolve_fn(code, now)
            unmapped.pop(code, None)
            _log(f"station {code} auto-mapped: {AUTO_STATIONS[code]['name']} "
                 f"({AUTO_STATIONS[code]['net']}, {AUTO_STATIONS[code]['tz']})")
        except Exception as e:
            unmapped[code] = {"at": ts, "why": f"{type(e).__name__}: {str(e)[:160]}"}
            _log(f"! station {code} unmapped, its events stand aside: "
                 f"{unmapped[code]['why']}")
    old_ev = old.get("event_state") or {}
    markets: Dict[str, dict] = {}
    state: Dict[str, dict] = {}
    missing: List[str] = []
    for ev, info in sorted(events.items()):
        spec = station_spec(info.get("code"))
        st = {"code": info.get("code"), "fetched_at": now.isoformat(),
              "last_wet_at": (old_ev.get(ev) or {}).get("last_wet_at")}
        before = False
        if info.get("start"):
            st.update(start=info["start"], end=info.get("end"))
            if spec is not None:
                before = (now.astimezone(pytz.timezone(spec["tz"])).date().isoformat()
                          < str(info["start"]))
        elif spec is not None and MONTHLY_BEFORE_DRY:
            # A MONTH THAT HAS NOT STARTED READS DRY (see MONTHLY_BEFORE_DRY)
            ym = rm.parse_event_month(ev)
            try:
                before = ym is not None and (now.astimezone(pytz.timezone(spec["tz"])).date()
                                             < date(ym[0], ym[1], 1))
            except Exception:                    # never costs the write: read the weather
                before = False
            if before:
                st["last_wet_at"] = None         # rain before the month is not its rain
        if before:
            # rain before the period counts for nothing: no stand-aside
            st.update(wet=False, obs_time=None, phour=None, wx=None)
        elif spec is not None:
            ob = obs_fn(spec, now)
            st.update(wet=ob["wet"], obs_time=ob["obs_time"], phour=ob["phour"],
                      wx=ob["wx"])
            if ob["wet"]:
                st["last_wet_at"] = ob["obs_time"]
        try:
            f = fair_fn(ev, dict(info, last_wet_at=st["last_wet_at"]), now) \
                if spec is not None else None
        except Exception as e:
            _log(f"! {ev}: {type(e).__name__}: {str(e)[:120]}")
            f = None
        if f is None:
            missing.append(ev)
            st["error"] = "no station" if spec is None else "no fair"
            # A FAILED READ KEEPS THE LAST FAIR (see CARRY_MAX_MIN)
            kept = carried_markets(old, ev, ts) if spec is not None else {}
            if kept:
                markets.update(kept)
                st["carried"] = len(kept)
                prev = old_ev.get(ev) or {}
                for k in ("stale_cli", "stale_why", "mtd"):
                    if k in prev:
                        st[k] = prev[k]
            state[ev] = st
            continue
        st.update({k: f[k] for k in ("mtd", "cli_mtd", "cli_date", "stale_cli",
                                     "pday", "notes", "horizon_days", "n_segments")})
        st.update({k: f[k] for k in ("in_period", "missing_days", "model_days", "models", "model_scale") if k in f})
        state[ev] = st
        for t, p in f["p"].items():
            markets[t] = {"event": ev, "p": p, "boundary": t in f["boundary"],
                          "fetched_at": now.isoformat()}
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"generated_at": now.isoformat(), "markets": markets,
                   "event_state": state, "missing": missing, "events": events,
                   "events_at": events_at, "events_series": list(want),
                   "auto_stations": dict(AUTO_STATIONS), "unmapped": unmapped,
                   "model": {"samples": N_SAMPLES, "obs_max_age_min": OBS_MAX_AGE_MIN,
                             "boundary_in": BOUNDARY_IN,
                             "forecast_weight": rm.FORECAST_WEIGHT,
                             "forecast_alone": rm.FORECAST_ALONE,
                             "stale_cli_hours": rm.STALE_CLI_HOURS,
                             "period_kernel_sigma": PERIOD_KERNEL_SIGMA,
                             "period_max_missing_days": PERIOD_MAX_MISSING_DAYS,
                             "model_guide": rm.MODEL_GUIDE,
                             "model_guide_models": list(rm.MODEL_GUIDE_MODELS),
                             "model_guide_weights": rm.MODEL_GUIDE_WEIGHTS,
                             "model_guide_scale": rm.MODEL_GUIDE_SCALE,
                             "model_guide_sigma": rm.MODEL_GUIDE_SIGMA,
                             "model_guide_max_hours": rm.MODEL_GUIDE_MAX_HOURS,
                             "model_guide_station_scale": rm.MODEL_GUIDE_STATION_SCALE,
                             "model_guide_in_nws": rm.MODEL_GUIDE_IN_NWS}},
                  fh, indent=1, sort_keys=True)
    replace_retry(tmp, path)
    return len(events) - len(missing), len(missing)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(STATUS_DIR, "rain_monthly_fair.json"))
    ap.add_argument("--period-series", default="",
                    help="extra period-total series, comma separated")
    ap.add_argument("--monthly-series", default="",
                    help="extra monthly series, comma separated")
    args = ap.parse_args(argv)
    ok, miss = write_fair_file(args.out, period_series=[
        s.strip() for s in args.period_series.split(",") if s.strip()], monthly_series=[
        s.strip() for s in args.monthly_series.split(",") if s.strip()])
    _log(f"{ok} events with a fair, {miss} without -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
