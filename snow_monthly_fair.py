#!/usr/bin/env python3
"""Monthly snowfall fair values for incentive_mm's snow gate.

Jack 2026-10-04: "build the snow feed". KX<CITY>SNOWM-<YYMON>-<K> ("If the
total snowfall in Chicago (O'Hare) in December 2026 is strictly greater than
8 inches, then the market resolves to Yes") settles on The Weather Company's
Kalshi dashboard, Snowfall tab: "Official daily snowfall from the NWS climate
report, for the city's own local calendar day" -- the CLI's daily snowfall at
the city's primary official station, summed over the month (contract
SNOWOVERTIME; checked on weather.com/kalshi 2026-10-04). The rules name the
city only ("in Boston"; "in Chicago (O'Hare)"), so CITY_CODES maps the place
to the dashboard's station: Boston KBOS, Chicago (O'Hare) KORD, Washington
DC KDCA, Denver KDEN, Detroit KDTW, Milwaukee KMKE, Minneapolis KMSP, New
York City KNYC, Philadelphia KPHL, Pittsburgh KPIT (since added: Seattle
KSEA, Trenton KTTN, Charlotte KCLT). An unmapped place, or
rules naming another month than the ticker, is no station: stood aside.

The fair is the monthly rain gate's, P(month to date + rest > K), on snow:
  - TO DATE: the latest CLI's month-to-date snowfall (IEM json/cli.py,
    "snow_month"; trace counts 0, as the dashboard's totals do) and the
    report's issue time from its product id. ASOS measures no snowfall, so
    nothing fills the hours after the report: snow observed at the station
    after it was issued (latest_snow_at, kept across writes) makes the event
    STALE until a later report counts it -- "the snow day", failing closed.
    A CLI older than rain_monthly.STALE_CLI_HOURS is stale too.
  - REST: rain_monthly_fair.simulate_period on the station's ACIS daily
    SNOWFALL (1980 on; Denver's airport record starts 2006, so its history
    is the threaded Denver Area record DENthr), whole calendar-aligned
    windows, the NWS grid's snowfallAmount injected over its horizon, and
    the historical part smoothed by a mean-one log-normal kernel
    (KERNEL_SIGMA 0.25; zeros stay zero). Leave-one-out over 1980-2025
    Decembers at the ten stations, the listed strikes (2,688 predictions):
    Brier 0.1827 raw, 0.1823 at sigma 0.15, 0.1820 at 0.25; a coin is 0.25.
    The days past the NWS grid's (it carries snow 3 to 7 days out, by
    office) come from NOAA's National Blend of Models, about 10 days out
    (nbm_days, 2026-12-28); the history takes only the days neither reaches.
  - SNOWING: while the month is open the event stands aside while it snows
    at the station (the latest observation, younger than OBS_MAX_AGE_MIN:
    SN/SG/PL/GS/UP in the present weather, or precipitation at 35F or
    below) and, in incentive_mm, for SNOW_MONTHLY_DRY_MIN after the last
    such observation. Before its month starts an event reads dry with no
    observation: October snow counts nothing toward December.
  - Strikes within BOUNDARY_IN (0.1", the CLI's precision) of the to-date
    stand aside (preliminary vs final reports).
Writes SNOW_MONTHLY_FILE in rain_monthly_fair's shape (markets: p and event;
event_state: wet, last_wet_at, stale_cli, stale_why, mtd, ...), which the
gate in incentive_mm reads with the rain gate's loader and checks.

Standalone:  python snow_monthly_fair.py [--out path]
"""

import argparse
import calendar
import json
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import random
import re
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import pytz

import nbm_text
import rain_monthly as rm
import rain_monthly_fair as rmf


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


STATUS_DIR = rmf.STATUS_DIR
ALL_SERIES = ("KXBOSSNOWM,KXCHISNOWM,KXDCSNOWM,KXDENSNOWM,KXDETSNOWM,KXMKESNOWM,"
              "KXMSPSNOWM,KXNYCSNOWM,KXPHILSNOWM,KXPITSNOWM")
SERIES = tuple(s.strip() for s in os.environ.get(
    "IMM_SNOW_MONTHLY_SERIES", ALL_SERIES).split(",") if s.strip())
N_SAMPLES = int(_env_float("IMM_SNOW_MONTHLY_SAMPLES", rm.N_SAMPLES))
KERNEL_SIGMA = _env_float("IMM_SNOW_KERNEL_SIGMA", 0.25)
BOUNDARY_IN = _env_float("IMM_SNOW_BOUNDARY_IN", 0.1)
SNOW_TEMP_F = _env_float("IMM_SNOW_TEMP_F", 35.0)
OBS_MAX_AGE_MIN = rmf.OBS_MAX_AGE_MIN
EVENTS_TTL_SECS = rmf.EVENTS_TTL_SECS
# THE BLEND'S DAYS (Jack 2026-12-28: "Yes", to "Add the two-week weather models
# to our monthly snow prices?"). NOAA's National Blend of Models, station
# snowfall in 12-hour windows out to about 10 full local days (the "NBE" text,
# from NOAA itself as the other weather fairs, nbm_text; the IEM's copy when that
# fails), fills the days the NWS grid does not reach; drawn alone, as the grid's
# days are (Jack 2026-12-15: "use forecast when its available (11 days), instead
# of any blending"). Scored with this code on winters 2020-21 to
# 2025-26 (25 stations, four dates a month; the NBM's own first days stand in for
# the grid's, which nobody archives): Brier 3.6% better (0.8 to 6.5); a numpy copy
# has 3.7% there and 10.4% on Nov-Dec 2026.
# 2025-26 trades behind the 10c gate, our fills modelled: $4,225 better (5 to
# 8,796), none of it before the 15th. 7, 9 or every day: no measurable difference.
# The raw ECMWF / GFS runs in its place: 4 to 24% worse.
# A run older than NBM_MAX_AGE_H, a day with a missing window or no read at all
# leaves those days to the history, as before. IMM_SNOW_NBM=0 turns it off.
NBM_ON = os.environ.get("IMM_SNOW_NBM", "1") == "1"
NBM_DAYS = int(_env_float("IMM_SNOW_NBM_DAYS", 11))
NBM_TTL_SECS = _env_float("IMM_SNOW_NBM_TTL_SECS", 3 * 3600)
NBM_RETRY_SECS = _env_float("IMM_SNOW_NBM_RETRY_SECS", 1800)
NBM_MAX_AGE_H = _env_float("IMM_SNOW_NBM_MAX_AGE_H", 36.0)
NBM_LATE_H = 12.0            # NOAA updates every 6 h, posted within 2: past this the IEM is read too

# The dashboard's snowfall stations (2026-10-04), each checked live that day
# on IEM currents ({state}_ASOS), IEM's CLI (K + code) and ACIS. "acis" only
# where the airport's own snowfall record is short.
SNOW_STATIONS: Dict[str, dict] = {}
for _code, _net, _name, _lat, _lon, _tz, _acis in (
        ("BOS", "MA_ASOS", "Boston Logan", 42.3606, -71.0097, "US/Eastern", None),
        ("ORD", "IL_ASOS", "Chicago O'Hare", 41.995, -87.934, "US/Central", None),
        ("MDW", "IL_ASOS", "Chicago Midway", 41.786, -87.752, "US/Central", None),
        ("DCA", "VA_ASOS", "Washington Reagan National", 38.8472, -77.0346,
         "US/Eastern", None),
        ("DEN", "CO_ASOS", "Denver Intl", 39.847, -104.656, "US/Mountain", "DENthr"),
        ("DTW", "MI_ASOS", "Detroit Metro", 42.2124, -83.3534, "US/Eastern", None),
        ("MKE", "WI_ASOS", "Milwaukee Mitchell", 42.947, -87.897, "US/Central", None),
        ("MSP", "MN_ASOS", "Minneapolis-St Paul", 44.8831, -93.2289, "US/Central", None),
        ("NYC", "NY_ASOS", "NY Central Park", 40.779, -73.969, "US/Eastern", None),
        ("PHL", "PA_ASOS", "Philadelphia Intl", 39.8721, -75.2411, "US/Eastern", None),
        ("PIT", "PA_ASOS", "Pittsburgh Intl", 40.4915, -80.2329, "US/Eastern", None),
        # Seattle (Jack 2026-10-06: "why isnt KXSEASNOWM-26DEC [quoting]?"):
        # Sea-Tac, checked live that day -- IEM currents WA_ASOS, the KSEA
        # CLI, ACIS snowfall back to 1980
        ("SEA", "WA_ASOS", "Seattle-Tacoma Intl", 47.4447, -122.3144, "US/Pacific", None),
        # Trenton (Jack 2026-10-19: "Fix" the KXTTNSNOWM-26DEC model gap):
        # Trenton-Mercer, checked live that day -- IEM currents NJ_ASOS, the
        # KTTN CLI (CLITTN, NWS Mount Holly; Dec 2025 = 8.1"), and ACIS
        # snowfall from the threaded Trenton Area record TTNthr: the
        # airport's own starts 1998-03 (every 1980s December missing)
        ("TTN", "NJ_ASOS", "Trenton-Mercer", 40.2768, -74.8159, "US/Eastern", "TTNthr"),
        # Charlotte (Jack 2026-12-17: "fix" the KXCLTSNOWM-26DEC model gap):
        # Charlotte Douglas, the station Kalshi's series page names ("KCLT,
        # NWS climate report CLICLT"), checked live that day -- IEM currents
        # NC_ASOS, the KCLT CLI (CLICLT, NWS Greenville-Spartanburg), and the
        # airport's own ACIS snowfall: 1939 on, no December day missing
        # 1980-2025 (so no threaded record)
        ("CLT", "NC_ASOS", "Charlotte Douglas Intl", 35.2225, -80.9543, "US/Eastern", None)):
    SNOW_STATIONS[_code] = {"icao": f"K{_code}", "iem": _code, "net": _net,
                            "name": _name, "lat": _lat, "lon": _lon, "tz": _tz}
    if _acis:
        SNOW_STATIONS[_code]["acis"] = _acis
# the rules' place -> station (the dashboard's names; a bare "Chicago" is
# two stations, so it maps to none)
CITY_CODES = {"Boston": "BOS", "Chicago (O'Hare)": "ORD", "Chicago (Midway)": "MDW",
              "Washington DC": "DCA", "Washington, DC": "DCA", "Denver": "DEN",
              "Detroit": "DTW", "Milwaukee": "MKE", "Minneapolis": "MSP",
              "New York City": "NYC", "Philadelphia": "PHL", "Pittsburgh": "PIT",
              "Seattle": "SEA", "Trenton": "TTN",
              # Kalshi writes this one with its state ("in Charlotte, NC in
              # December 2026")
              "Charlotte, NC": "CLT", "Charlotte": "CLT"}

_RULES_RE = re.compile(r"\btotal snowfall (?:at|in) (.+?) in ([A-Z][a-z]+) (\d{4})\b")

# AUTO STATIONS (Jack 2026-12-17: "make sibling precip, snow, and tornado series
# autoquote too"). A KX<CITY>SNOWM whose place is not in CITY_CODES used to stand
# aside until someone typed its row (Seattle 10/06, Trenton 10/19, Charlotte 12/17).
# Now the settlement source's own station list (twc_stations: The Weather Company's
# dashboard names each station as the rules do) maps it, and it is priced only when
# EVERY check a hand row got passes; anything short of that stands aside as before:
#   1. the dashboard lists exactly ONE station under the rules' place (a bare
#      "Chicago" or "Houston" is two: none);
#   2. the market's own station sentence, when it has one ("(KTTN; NWS climate
#      report CLITTN)"), names the same station;
#   3. the IEM has it as an online <ST>_ASOS station (the observations and the
#      coordinates the forecast is read at), in the state the rules gave if any;
#   4. an NWS climate report of the last AUTO_CLI_MAX_AGE_DAYS carries a snowfall
#      figure for its day and the month (some airports report none);
#   5. ACIS has AUTO_MIN_SEGMENTS complete past months of its snowfall (the model
#      drops a month missing over 2% of its days), checked at every pricing.
# A resolved station is kept only while the list still names it for the place (the
# list is re-read once a day): a change there drops it and resolves the place again.
# A hand row always wins, and a threaded record ("acis") is still a hand row's.
# What was resolved, and why a place was not, are in the fair file ("auto_stations",
# "auto_unresolved"). IMM_SNOW_AUTO_STATIONS=0 turns it off.
AUTO_STATIONS = os.environ.get("IMM_SNOW_AUTO_STATIONS", "1") == "1"
AUTO_MIN_SEGMENTS = int(_env_float("IMM_SNOW_AUTO_MIN_SEGMENTS", 30))
AUTO_CLI_MAX_AGE_DAYS = _env_float("IMM_SNOW_AUTO_CLI_MAX_AGE_DAYS", 5.0)
AUTO_RETRY_SECS = _env_float("IMM_SNOW_AUTO_RETRY_SECS", 6 * 3600.0)
AUTO_SPECS: Dict[str, dict] = {}                    # code -> a resolved station
AUTO_UNRESOLVED: Dict[str, dict] = {}               # place -> {"why", "at"}
_AUTO_PLACE: Dict[str, str] = {}                    # place -> its resolved code
_EVENT_WHY: Dict[str, str] = {}                     # event -> why its place did not resolve
_NAMED_RE = re.compile(r"\(([A-Z][A-Z0-9]{3});\s*NWS climate report")
_K_RE = re.compile(r"K[A-Z]{3}")
_MONTH_NAMES = {n: i for i, n in enumerate(calendar.month_name) if n}
# present-weather tokens of falling snow, sleet or ice (sleet counts as
# snowfall in the CLI) and the ASOS's unknown precipitation
_SNOW_RE = re.compile(r"(SN|SG|PL|GS|UP)")
_PRODUCT_TS_RE = re.compile(r"^(\d{12})-")


def _log(msg: str) -> None:
    # ASCII only: the IMM task console is cp1252
    print(f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} "
          f"[snow-monthly-fair] {msg}", flush=True)


def rules_place(rules: str, event: str) -> Optional[str]:
    """The rules' place, when the rules' month and year are the ticker's."""
    m = _RULES_RE.search(rules or "")
    ym = rm.parse_event_month(event)
    if not m or ym is None:
        return None
    if (int(m.group(3)), _MONTH_NAMES.get(m.group(2))) != ym:
        return None
    return m.group(1).strip()


def station_code(rules: str, event: str) -> Optional[str]:
    """The station the rules' place names, when the rules' month and year
    are the ticker's (KXCHISNOWM-26DEC -> "in Chicago (O'Hare) in December
    2026" -> ORD). None otherwise."""
    place = rules_place(rules, event)
    return CITY_CODES.get(place) if place else None


def station_spec(code: Optional[str]) -> Optional[dict]:
    """A hand row, else (AUTO_STATIONS) a station the dashboard's list resolved."""
    return SNOW_STATIONS.get(code or "") or (
        AUTO_SPECS.get(code or "") if AUTO_STATIONS else None)


def _iem_station(code: str) -> list:
    return (rm.http_json(f"https://mesonet.agron.iastate.edu/api/1/station/{code}.json",
                         tries=2) or {}).get("data") or []


def _cli_rows(icao: str, year: int) -> list:
    return (rm.http_json(f"https://mesonet.agron.iastate.edu/json/cli.py"
                         f"?station={icao}&year={year}", tries=2) or {}).get("results") or []


def resolve_station(place: str, secondary: str, now: datetime,
                    rows: Optional[List[dict]] = None,
                    iem_fn: Callable = _iem_station,
                    cli_fn: Callable = _cli_rows) -> Tuple[Optional[dict], str]:
    """(station spec, "") for a place the dashboard's list names and every check
    passes, else (None, why). Reads the list, the IEM's station record and its
    latest climate reports; no state is kept here."""
    import twc_stations
    rows = twc_stations.stations() if rows is None else rows
    if not rows:
        return None, "the dashboard's station list could not be read"
    row, st = twc_stations.by_place(place, rows)
    if row is None:
        return None, f"the dashboard lists no one station named '{place}'"
    icao = row["icao"]
    if not _K_RE.fullmatch(icao):
        return None, f"{icao} is outside the lower 48"
    named = _NAMED_RE.search(secondary or "")
    if named and named.group(1) != icao:
        return None, f"the rules name {named.group(1)}, the dashboard's '{place}' is {icao}"
    code = icao[1:]
    if code in SNOW_STATIONS:
        hand_st = str(SNOW_STATIONS[code].get("net") or "").split("_")[0]
        if st and st != hand_st:
            return None, f"'{place}' is in {st}, the dashboard's {icao} is in {hand_st}"
        return dict(SNOW_STATIONS[code], code=code), ""
    try:
        meta = [r for r in iem_fn(code)
                if str(r.get("network") or "") == f"{r.get('state')}_ASOS"]
    except Exception as e:
        return None, f"the IEM's record of {code} could not be read ({type(e).__name__})"
    if len(meta) != 1 or not meta[0].get("online"):
        return None, f"the IEM has no one online ASOS station {code}"
    m = meta[0]
    if st and st != m.get("state"):
        return None, f"'{place}' is in {st}, the dashboard's {icao} is in {m.get('state')}"
    try:
        lat, lon = float(m["latitude"]), float(m["longitude"])
        pytz.timezone(row["tz"])
    except Exception:
        return None, f"{code}: no coordinates or time zone"
    try:
        reports = list(cli_fn(icao, now.year))
        if now.month == 1 and now.day <= AUTO_CLI_MAX_AGE_DAYS + 1:
            reports = list(cli_fn(icao, now.year - 1)) + reports
    except Exception as e:
        return None, f"{icao}'s climate reports could not be read ({type(e).__name__})"
    recent = snowy = 0
    for r in reports:
        try:
            d = datetime.strptime(str(r.get("valid"))[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if not 0 <= (now.date() - d).days <= AUTO_CLI_MAX_AGE_DAYS:
            continue
        recent += 1
        # (an afternoon's preliminary report carries no snowfall: any one of the
        # window's reports with the day's and the month's figure is enough)
        if rm.parse_precip(r.get("snow")) is not None \
                and rm.parse_precip(r.get("snow_month")) is not None:
            snowy += 1
    if not recent:
        return None, f"{icao} has no climate report in the last {AUTO_CLI_MAX_AGE_DAYS:g} days"
    if not snowy:
        return None, f"{icao}'s climate reports carry no snowfall"
    return {"code": code, "icao": icao, "iem": code, "net": f"{m['state']}_ASOS",
            "name": f"{row['name']} ({str(m.get('name') or code).title()})",
            "lat": lat, "lon": lon, "tz": row["tz"], "auto": True,
            "resolved_at": now.isoformat()}, ""


def _still_listed(place: str, icao: str) -> bool:
    """False when the dashboard's list, readable, no longer names `icao` as the one
    station of `place` (an unreadable list changes nothing)."""
    try:
        import twc_stations
        rows = twc_stations.stations()
        if not rows:
            return True
        row, _st = twc_stations.by_place(place, rows)
        return row is not None and row["icao"] == icao
    except Exception:
        return True


def auto_code(place: str, secondary: str, now: Optional[datetime] = None,
              resolve: Optional[Callable] = None) -> Optional[str]:
    """The code of the station AUTO_STATIONS resolved for a rules place: once for a
    place that resolves (kept while the dashboard's list still names that station
    for it), again every AUTO_RETRY_SECS for one that does not."""
    if not AUTO_STATIONS or not place:
        return None
    now = now or datetime.now(timezone.utc)
    if place in _AUTO_PLACE:
        code = _AUTO_PLACE[place]
        spec = AUTO_SPECS.get(code)
        if spec is None or _still_listed(place, str(spec.get("icao") or "")):
            return code
        _log(f"auto station: the dashboard no longer lists {spec.get('icao')} as "
             f"'{place}': resolving it again")
        _AUTO_PLACE.pop(place, None)
        AUTO_SPECS.pop(code, None)
    tried = AUTO_UNRESOLVED.get(place)
    if tried and now.timestamp() - float(tried.get("at") or 0) < AUTO_RETRY_SECS:
        return None
    try:
        spec, why = (resolve or resolve_station)(place, secondary, now)
    except Exception as e:                       # never the writer's problem
        spec, why = None, f"{type(e).__name__}: {str(e)[:80]}"
    if spec is None:
        if not tried or tried.get("why") != why:
            _log(f"auto station: '{place}' stands aside: {why}")
        AUTO_UNRESOLVED[place] = {"why": why, "at": now.timestamp()}
        return None
    code = spec.pop("code")
    AUTO_UNRESOLVED.pop(place, None)
    _AUTO_PLACE[place] = code
    if code not in SNOW_STATIONS and code not in AUTO_SPECS:
        AUTO_SPECS[code] = dict(spec, place=place)
        _log(f"auto station: '{place}' is {spec['icao']} ({spec['name']}, {spec['net']}), "
             f"from the dashboard's station list")
    return code


def fetch_events(get_json: Optional[Callable] = None,
                 series: Optional[Tuple[str, ...]] = None) -> Dict[str, dict]:
    """Open snow-total events: event -> {"series", "code", "strikes":
    {ticker: K}}; markets that disagree on the station leave no code."""
    out: Dict[str, dict] = {}
    for s in series or SERIES:
        js = rmf._signed_or_public(get_json, {"series_ticker": s, "status": "open",
                                              "limit": 200})
        for m in js.get("markets") or []:
            ev = str(m.get("event_ticker") or "")
            t = str(m.get("ticker") or "")
            try:
                k = float(m.get("floor_strike"))
            except (TypeError, ValueError):
                continue
            if not ev or not t or str(m.get("strike_type") or "greater") != "greater":
                continue
            rules = f"{m.get('rules_primary') or ''}"
            code = station_code(rules, ev)
            if code is None:                 # a city beyond the hand table
                place = rules_place(rules, ev) or ""
                code = auto_code(place, f"{m.get('rules_secondary') or ''}")
                why = (AUTO_UNRESOLVED.get(place) or {}).get("why")
                if code is None and why:
                    _EVENT_WHY[ev] = why
                else:
                    _EVENT_WHY.pop(ev, None)
            e = out.setdefault(ev, {"series": s, "code": code, "strikes": {}})
            if e["code"] != code:
                e["code"] = None
            e["strikes"][t] = k
    return out


def _issued(product: str) -> Optional[datetime]:
    """A CLI product id's issue time (UTC): 202610042138-KLOT-CDUS43-CLIORD."""
    m = _PRODUCT_TS_RE.match(product or "")
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def cli_state(spec: dict, year: int, month: int) -> dict:
    """The latest CLI of (year, month): {"mtd", "date", "issued", "day"}
    (mtd None when the month has no report yet)."""
    data = rm.cached_get_json(
        f"snowcli_{spec['icao']}_{year}", 1800,
        lambda: rm.http_json(f"https://mesonet.agron.iastate.edu/json/cli.py"
                             f"?station={spec['icao']}&year={year}"))
    rows = [r for r in (data.get("results") or [])
            if str(r.get("valid", "")).startswith(f"{year}-{month:02d}")]
    if not rows:
        return {"mtd": None, "date": None, "issued": None, "day": None}
    last = rows[-1]
    return {"mtd": rm.parse_precip(last.get("snow_month")), "date": str(last.get("valid")),
            "issued": _issued(str(last.get("product") or "")),
            "day": rm.parse_precip(last.get("snow"))}


def snow_to_date(spec: dict, year: int, month: int, now: datetime,
                 last_snow_at: Optional[str] = None) -> dict:
    """The month's snowfall so far and whether it can be trusted: stale when
    the latest report is older than rm.STALE_CLI_HOURS, when snow was seen at
    the station after it was issued (or since the month began, with no
    report yet), or when the report carries no month total."""
    tz = pytz.timezone(spec["tz"])
    cli = cli_state(spec, year, month)
    out = {"mtd": cli["mtd"], "cli_date": cli["date"], "stale": False, "why": None,
           "cli_issued": cli["issued"].isoformat() if cli["issued"] else None,
           "notes": []}
    seen = None
    if last_snow_at:
        try:
            seen = datetime.fromisoformat(str(last_snow_at).replace("Z", "+00:00"))
        except ValueError:
            seen = now                      # unreadable: assume just now
    month_start = tz.localize(datetime(year, month, 1)).astimezone(timezone.utc)
    if cli["date"] is None:
        out["mtd"] = 0.0
        out["notes"].append("no CLI yet this month")
        if seen is not None and seen >= month_start:
            out.update(stale=True, why="snow this month and no climate report yet")
        return out
    if cli["mtd"] is None:
        out.update(mtd=0.0, stale=True, why="the climate report has no month total")
        return out
    age_h = (now - tz.localize(datetime.strptime(cli["date"], "%Y-%m-%d"))
             .astimezone(timezone.utc)).total_seconds() / 3600.0
    if age_h > rm.STALE_CLI_HOURS:
        out.update(stale=True, why=f"the station's CLI is {age_h:.0f}h old")
    elif seen is not None and seen >= month_start and (
            cli["issued"] is None or seen > cli["issued"]):
        out.update(stale=True, why="snow since the last climate report")
    return out


def obs_state(spec: dict, now: datetime) -> dict:
    """rain_monthly_fair.obs_state's shape, where "wet" means snowing: snow,
    sleet or ice in the present weather, or precipitation at SNOW_TEMP_F or
    colder. None = no observation younger than OBS_MAX_AGE_MIN."""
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
    try:
        cold = float(row.get("tmpf")) <= SNOW_TEMP_F
    except (TypeError, ValueError):
        cold = False
    wet = bool(_SNOW_RE.search(wx) or ((phour or 0.0) > 0.0 and cold))
    return {"wet": wet, "obs_time": t.isoformat(), "phour": phour, "wx": wx}


def _read_nbm(icao: str) -> list:
    rows = (rm.http_json(f"https://mesonet.agron.iastate.edu/api/1/mos.json"
                         f"?station={icao}&model=NBE", tries=1) or {}).get("data") or []
    if not rows:
        raise RuntimeError("no rows")        # never over the last good read
    return [{k: r.get(k) for k in ("runtime_utc", "ftime_utc", "s12", "p12")} for r in rows]


_NBM_HOLD: Dict[str, float] = {}             # icao, or "NOAA" -> no new read before (the IEM throttles)
_NOAA_ROWS: Dict[str, list] = {}             # icao -> its rows at NOAA's last good read


def _run_of(rows: list) -> str:
    return max((str(r.get("runtime_utc") or "") for r in rows), default="")


def _noaa_rows(icao: str, now: datetime) -> list:
    """The station's rows of NOAA's newest update cycle (nbm_text, which keeps
    a cycle once read: every station is asked for at once), or of the last good
    read while a failed one waits NBM_RETRY_SECS; [] when NOAA gave none."""
    if not nbm_text.ENABLE:
        return []
    ts = now.timestamp()
    if ts >= _NBM_HOLD.get("NOAA", 0.0):
        try:
            _cyc, got, _how = nbm_text.station_rows(
                {icao} | {s["icao"] for s in (*SNOW_STATIONS.values(), *AUTO_SPECS.values())}, now)
            _NOAA_ROWS.update(got)
        except Exception as e:                # noqa: BLE001 - the IEM's copy is next
            _NBM_HOLD["NOAA"] = ts + NBM_RETRY_SECS
            _log(f"! NBM read from NOAA failed ({type(e).__name__}: {str(e)[-60:]}); "
                 f"its last run or the IEM's copy stands")
    return _NOAA_ROWS.get(icao) or []


def nbm_rows(icao: str, now: datetime) -> list:
    """The station's latest NBE run: NOAA's, or the IEM's copy when NOAA gives
    none, or one over NBM_LATE_H old and the IEM's is newer."""
    rows = _noaa_rows(icao, now)
    if _run_of(rows) >= (now - timedelta(hours=NBM_LATE_H)).strftime("%Y-%m-%dT%H:%M"):
        return rows
    return max(rows, _iem_rows(icao, now), key=_run_of)


def _iem_rows(icao: str, now: datetime) -> list:
    """The IEM's copy of the station's latest run, read every NBM_TTL_SECS. A
    failed read is tried again after NBM_RETRY_SECS, the last good one standing
    meanwhile (nbm_days drops a run too old)."""
    key, ts = f"snownbm_{icao}", now.timestamp()
    if ts >= _NBM_HOLD.get(icao, 0.0):
        try:
            return rm.cached_get_json(key, NBM_TTL_SECS, lambda: _read_nbm(icao))
        except Exception as e:                # noqa: BLE001 - the fair goes on without it
            _NBM_HOLD[icao] = ts + NBM_RETRY_SECS
            _log(f"! NBM read failed for {icao} ({type(e).__name__}: {str(e)[-60:]}); "
                 f"the last read stands")
    try:
        with open(rm._cache_path(key), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def nbm_days(spec: dict, now: datetime, rows: Optional[list] = None
             ) -> Tuple[Dict[str, dict], Optional[str]]:
    """({local ISO day: a rain_monthly.fetch_forecast_days row}, the run's time)
    for the days after today, up to NBM_DAYS, that the station's latest run
    covers whole: s12 is tenths of an inch over the 12 hours ending at ftime,
    p12 the chance of precipitation in them. A window with a value missing (-99
    in the archive) leaves its day out."""
    rows = nbm_rows(spec["icao"], now) if rows is None else rows
    run = _run_of(rows)
    try:
        t0 = datetime.fromisoformat(run[:19]).replace(tzinfo=timezone.utc)
    except ValueError:
        return {}, None
    if (now - t0).total_seconds() > NBM_MAX_AGE_H * 3600:
        return {}, t0.isoformat()
    tz = pytz.timezone(spec["tz"])
    agg: Dict[str, dict] = {}
    for r in rows:
        try:
            snow, pop = float(r["s12"]) / 10.0, float(r["p12"]) / 100.0
            end = datetime.fromisoformat(str(r["ftime_utc"])[:19]).replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError):
            continue
        if r["runtime_utc"] != run or not 0.0 <= snow <= 60.0 or not 0.0 <= pop <= 1.0:
            continue
        for h in range(12):
            d = agg.setdefault((end - timedelta(hours=h + 0.5)).astimezone(tz).date().isoformat(),
                               {"qpf_in": 0.0, "pop": 0.0, "hours": 0})
            d["qpf_in"] += snow / 12.0
            d["pop"] = max(d["pop"], pop)
            d["hours"] += 1
    today = now.astimezone(tz).date()
    lo, hi = today.isoformat(), (today + timedelta(days=NBM_DAYS)).isoformat()
    out = {d: dict(v, complete=True) for d, v in agg.items()
           if lo < d <= hi and v["hours"] >= 23}          # a DST day has 23 or 25
    for v in out.values():
        if v["qpf_in"] >= 0.01 and v["pop"] < 0.2:        # fetch_forecast_days' floor
            v["pop"] = 0.2
    return out, t0.isoformat()


def event_fair(event: str, info: dict, now: datetime, n_samples: int = N_SAMPLES,
               rng: Optional[random.Random] = None) -> Optional[dict]:
    """Per-market P(month total > K) for one event and its to-date state;
    None when the station or the month is unknown or the month is over."""
    code = info.get("code")
    spec = station_spec(code)
    ym = rm.parse_event_month(event)
    if spec is None or ym is None or not info.get("strikes"):
        return None
    year, month = ym
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    tz = pytz.timezone(spec["tz"])
    today = now.astimezone(tz).date()
    if today > end:
        return None
    key = f"SNOW{code}"
    rm.STATIONS[key] = dict(spec, series=info.get("series", ""))
    if today < start:
        td = {"mtd": 0.0, "cli_date": None, "cli_issued": None, "stale": False,
              "why": None, "notes": ["month not started"]}
    else:
        td = snow_to_date(spec, year, month, now, info.get("last_wet_at"))
    hist = rmf.period_history(key, now, elem="snow")
    nbm, nbm_run = {}, None
    if NBM_ON and (start - today).days <= NBM_DAYS:       # else no day of it is in reach
        nbm, nbm_run = nbm_days(spec, now)
    sim = rmf.simulate_period(key, start, end, now, n_samples=n_samples,
                              rng=rng or random.Random(), hist=hist,
                              element="snowfallAmount", kernel_sigma=KERNEL_SIGMA,
                              extra_fc=nbm)
    if spec.get("auto") and sim["n_segments"] < AUTO_MIN_SEGMENTS:
        raise ValueError(f"auto station {code}: {sim['n_segments']} complete past months "
                         f"of snowfall on record, under {AUTO_MIN_SEGMENTS}")
    strikes = info["strikes"]
    mtd = float(td["mtd"])
    p = rm.price_rungs(mtd, sim["totals"], sorted(set(strikes.values())))
    return {"p": {t: round(p[k], 4) for t, k in strikes.items()},
            "boundary": sorted(t for t, k in strikes.items()
                               if abs(mtd - k) < BOUNDARY_IN),
            "mtd": mtd, "cli_mtd": td["mtd"], "cli_date": td["cli_date"],
            "cli_issued": td["cli_issued"], "stale_cli": td["stale"],
            "stale_why": td["why"], "pday": None, "notes": td["notes"],
            "horizon_days": sim["horizon_days"], "n_segments": sim["n_segments"],
            "nbm_days": sim.get("extra_days"), "nbm_run": nbm_run,
            "in_period": today >= start}


def write_fair_file(path: str, now: Optional[datetime] = None,
                    get_json: Optional[Callable] = None,
                    events: Optional[Dict[str, dict]] = None,
                    fair_fn: Callable = event_fair,
                    obs_fn: Callable = obs_state,
                    extra_series: Tuple[str, ...] = ()) -> Tuple[int, int]:
    """Build and atomically write the snow fair file; returns (events with a
    fair, events without one). Kalshi's open events are re-read hourly, and
    at once when `extra_series` (the bot's feed) names a series the cached
    read lacks; a failed read reuses the previous file's. The last snow
    observation per event survives across writes. An event before its
    month reads dry without an observation."""
    now = now or datetime.now(timezone.utc)
    ts = now.timestamp()
    old = rmf._read_json(path)
    if AUTO_STATIONS:                        # stations resolved before a restart
        for _c, _sp in (old.get("auto_stations") or {}).items():
            if isinstance(_sp, dict) and _c not in SNOW_STATIONS:
                AUTO_SPECS.setdefault(_c, _sp)
                if _sp.get("place"):
                    _AUTO_PLACE.setdefault(str(_sp["place"]), _c)
    ev_cache = old.get("events") or {}
    events_at = old.get("events_at")
    want = tuple(dict.fromkeys(tuple(SERIES) + tuple(extra_series or ())))
    have = old.get("events_series")
    if events is None:
        if ev_cache and ts - float(events_at or 0) < EVENTS_TTL_SECS \
                and have is not None and set(want) <= set(have):
            events = ev_cache
            want = tuple(have)
        else:
            try:
                events = fetch_events(get_json, series=want)
                events_at = ts
            except Exception as e:
                if not ev_cache:
                    raise
                _log(f"! Kalshi event read failed ({type(e).__name__}); "
                     f"reusing {len(ev_cache)} cached")
                events = ev_cache
                want = tuple(have) if have is not None else want
    old_ev = old.get("event_state") or {}
    markets: Dict[str, dict] = {}
    state: Dict[str, dict] = {}
    missing: List[str] = []
    for ev, info in sorted(events.items()):
        spec = station_spec(info.get("code"))
        st = {"code": info.get("code"), "fetched_at": now.isoformat(),
              "last_wet_at": (old_ev.get(ev) or {}).get("last_wet_at")}
        ym = rm.parse_event_month(ev)
        before = bool(spec and ym and now.astimezone(pytz.timezone(spec["tz"])).date()
                      < date(ym[0], ym[1], 1))
        if before:
            # snow before the month counts for nothing: no stand-aside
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
            st["why"] = str(e)[:160]
            f = None
        if f is None:
            missing.append(ev)
            st["error"] = "no station" if spec is None else "no fair"
            if spec is None and _EVENT_WHY.get(ev):
                st["why"] = _EVENT_WHY[ev]       # (the coverage alert reads it)
            state[ev] = st
            continue
        st.update({k: f.get(k) for k in ("mtd", "cli_mtd", "cli_date", "cli_issued",
                                         "stale_cli", "stale_why", "notes",
                                         "horizon_days", "n_segments", "nbm_days",
                                         "nbm_run", "in_period")})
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
                   "auto_stations": AUTO_SPECS if AUTO_STATIONS else {},
                   "auto_unresolved": AUTO_UNRESOLVED if AUTO_STATIONS else {},
                   "model": {"samples": N_SAMPLES, "obs_max_age_min": OBS_MAX_AGE_MIN,
                             "boundary_in": BOUNDARY_IN, "kernel_sigma": KERNEL_SIGMA,
                             "forecast_weight": rm.FORECAST_WEIGHT,
                             "nbm_days_max": NBM_DAYS if NBM_ON else 0,
                             "stale_cli_hours": rm.STALE_CLI_HOURS,
                             "snow_temp_f": SNOW_TEMP_F}},
                  fh, indent=1, sort_keys=True)
    replace_retry(tmp, path)
    return len(events) - len(missing), len(missing)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(STATUS_DIR, "snow_monthly_fair.json"))
    args = ap.parse_args(argv)
    ok, miss = write_fair_file(args.out)
    _log(f"{ok} events with a fair, {miss} without -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
