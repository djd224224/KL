#!/usr/bin/env python3
"""Fair values for Kalshi's one-day precipitation AMOUNT markets (KXNYEPRECIPNYC).

Jack 2026-12-17: "quote with fair" (the family-watch alert on KXNYEPRECIPNYC,
"Central Park precipitation on NYE").

THE CONTRACT (the market's rules): "If the total precipitation at Central Park
(KNYC) in NYC on December 31, 2026 is strictly greater than 0.25 inches, then the
market resolves to Yes" -- The Weather Company's daily total for the station's
reporting day (weather.com/kalshi, which republishes the NWS climate report: the
rain-day family's source, rain_wknd_fair.py), rain plus the water in snow, sleet
and hail; a trace or a missing value counts as zero; exactly 0.25 is No. The
rain-day family prices "strictly greater than 0 inches" (any rain); this is the
same day on an AMOUNT, which that family's fit does not cover.

THE FAIR, by how far off the day is:
  PAST THE FORECAST'S REACH (the day ends more than FORECAST_REACH_H from now;
    the National Blend's station guidance runs 264 hours, 11 days): the station's
    CLIMATOLOGY -- the share of days over the threshold among the same calendar
    day shifted up to CLIM_HALF_DAYS either way in each of the CLIM_YEARS years
    before it (ACIS daily precipitation at the station, a missing day dropped,
    never read as dry). It is rain_wknd_fair's long-lead layer on an amount, and
    a MEASUREMENT of the past, not a forecast: Central Park, December 24 to
    January 7 of 1996-2025, 70 of 450 days over 0.25 in (15.6%; 14-16% on 50 and
    100 years and on +/- 14 days).
  INSIDE THE FORECAST'S REACH: NOT PRICED. Jack 2026-12-15: "for weather markets,
    use forecast when its available (11 days), instead of any blending" -- and an
    amount needs its own fit on the Blend's rain amounts, which is not built yet.
    Until it is the market leaves the book 11 days out (fail closed).
A market is priced only when its rules, strike fields and ticker all say the
same station, day and threshold, the station is one rain_wknd_fair maps by hand
(STATIONS) and the threshold is above zero.

Writes OUT (run-logs/incentive-mm/precip_amount_fair.json) in the rain writers'
format (markets: p / event / fetched_at), every pass of incentive_mm's own
thread "precip-amount-fair". The climatology is read once per (station, day,
threshold) and kept in the file for CLIM_TTL_DAYS. A failed Kalshi read writes
no file (the old one goes stale at the bot's TTL).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", os.path.join(HERE, "run-logs", "incentive-mm"))
DEFAULT_OUT = os.path.join(STATUS_DIR, "precip_amount_fair.json")
SERIES = tuple(s.strip().upper() for s in os.environ.get(
    "IMM_PRECIP_AMT_SERIES", "KXNYEPRECIPNYC").split(",") if s.strip())
# SIBLING SERIES (Jack 2026-12-17: "make sibling precip, snow, and tornado series
# autoquote too"): any series named like this one (KX<DAY>PRECIP<CITY>; the bot's
# feed passes them as `extra_series`) is read too, and a market in it is priced on
# the same terms -- its rules, strike fields and ticker must all say "total
# precipitation at <station> on <day> is strictly greater than X inches". The
# station is the rules' own ICAO id: a hand row of rain_wknd_fair's, else
# (AUTO_STATIONS) a station of the settlement source's own list (twc_stations),
# read from ACIS under that id. IMM_PRECIP_AMT_SERIES_RE="" names no sibling;
# IMM_PRECIP_AMT_AUTO_STATIONS=0 keeps to the hand rows.
_SERIES_RE_SPEC = os.environ.get("IMM_PRECIP_AMT_SERIES_RE", r"KX[A-Z0-9]+PRECIP[A-Z0-9]+")
SERIES_RE = re.compile(_SERIES_RE_SPEC) if _SERIES_RE_SPEC else None
AUTO_STATIONS = os.environ.get("IMM_PRECIP_AMT_AUTO_STATIONS", "1") == "1"
ACIS_URL = "https://data.rcc-acis.org/StnData"
USER_AGENT = "KL-IMM-precip-fair/1.0"
HTTP_TIMEOUT = 60
FORECAST_REACH_H = 264.0            # the Blend's station guidance: 11 days
CLIM_YEARS = 30
CLIM_HALF_DAYS = 7
CLIM_MIN_DAYS = 150
CLIM_TTL_DAYS = 7.0

_MON = {m: i + 1 for i, m in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"))}
_RULE_RE = re.compile(r"total precipitation at (?P<place>.+?) on (?P<day>[A-Z][a-z]+ \d{1,2}, \d{4})"
                      r"\s+is strictly greater than (?P<x>\d+(?:\.\d+)?) inch(?:es)?\b")
_SEG_RE = re.compile(r"(\d{2})([A-Z]{3})(\d{2})")
_STRIKE_RE = re.compile(r"T(\d+)(?:P(\d+))?")


def _log(msg: str) -> None:
    print(f"[precip-amount-fair] {msg}", flush=True)


def is_series(series: str) -> bool:
    """One of SERIES, or a sibling by name (SERIES_RE)."""
    s_ = (series or "").upper()
    return s_ in SERIES or bool(SERIES_RE and SERIES_RE.fullmatch(s_))


def _stations() -> Dict[str, Tuple[str, int]]:
    """The rules' code -> (station, hours behind UTC in local standard time):
    rain_wknd_fair's hand rows, and under them (AUTO_STATIONS) the stations of the
    settlement source's own list, each under its own ICAO id."""
    import rain_wknd_fair
    out: Dict[str, Tuple[str, int]] = {}
    if AUTO_STATIONS:
        try:
            import twc_stations
            for r in twc_stations.stations():
                lst = twc_stations.lst_hours(r["tz"])
                if lst is not None:
                    icao = r["icao"]
                    out[icao[1:] if icao.startswith("K") else icao] = (icao, lst)
        except Exception as e:                       # the hand rows still stand
            _log(f"! station list: {type(e).__name__}: {str(e)[:100]}")
    out.update(rain_wknd_fair.STATIONS)
    return out


def _station_code(rules: str) -> Optional[str]:
    import rain_wknd_fair
    return rain_wknd_fair.station_code(rules)


def ticker_day(seg: str) -> Optional[date]:
    """'31DEC26' -> date(2026, 12, 31): these tickers write the day first."""
    m = _SEG_RE.fullmatch(seg or "")
    if not m or m.group(2) not in _MON:
        return None
    try:
        return date(2000 + int(m.group(3)), _MON[m.group(2)], int(m.group(1)))
    except ValueError:
        return None


def parse_market(m: dict, stations: Optional[Dict[str, Tuple[str, int]]] = None) -> Optional[dict]:
    """{ticker, event, sid, lst, day, x, end} when the rules, the strike fields and the
    ticker all name the same station's day and threshold (above zero), else None."""
    t = str(m.get("ticker") or "")
    parts = t.split("-")
    rules = str(m.get("rules_primary") or "")
    mr = _RULE_RE.search(rules)
    if len(parts) != 4 or not is_series(parts[0]) or not mr:
        return None
    if str(m.get("strike_type") or "") != "greater":
        return None
    ms = _STRIKE_RE.fullmatch(parts[3])
    try:
        x = float(mr.group("x"))
        x_api = float(m.get("floor_strike"))
        x_tick = float(f"{ms.group(1)}.{ms.group(2) or 0}") if ms else None
        day = datetime.strptime(mr.group("day"), "%B %d, %Y").date()
    except (TypeError, ValueError):
        return None
    if x_tick is None or not (x == x_api == x_tick) or x <= 0:
        return None
    if ticker_day(parts[1]) != day or ticker_day(parts[2]) != day:
        return None
    stations = _stations() if stations is None else stations
    code = _station_code(rules)
    if code is None or code not in stations:
        return None
    sid, lst = stations[code]
    # the reporting day: [00:00, 24:00) local standard time
    start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(hours=lst)
    return {"ticker": t, "event": str(m.get("event_ticker") or ""), "sid": sid, "lst": lst,
            "day": day, "x": x, "end": start + timedelta(hours=24)}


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


def parse_pcpn(v) -> Optional[float]:
    """An ACIS daily value -> inches: 'T' (trace) 0.0; 'M', 'S', an accumulated 'A'
    total, anything else unreadable None (missing)."""
    s = str(v if v is not None else "").strip()
    if s in ("T", "t"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return None


def amount_climatology(daily: Dict[str, Optional[float]], day: date, x: float,
                       years: int = CLIM_YEARS, half: int = CLIM_HALF_DAYS
                       ) -> Optional[Tuple[float, int, int]]:
    """(share of days strictly over `x`, those days, days read) over `day` shifted
    -half..+half in each of the `years` years before it; None under CLIM_MIN_DAYS."""
    over = n = 0
    for back in range(1, years + 1):
        try:
            base = day.replace(year=day.year - back)
        except ValueError:                       # Feb 29 in a common year
            base = date(day.year - back, 2, 28)
        for o in range(-half, half + 1):
            v = daily.get((base + timedelta(days=o)).isoformat())
            if v is None:
                continue
            n += 1
            over += v > x + 1e-9
    return (over / n, over, n) if n >= CLIM_MIN_DAYS else None


def fetch_daily(sid: str, day: date) -> Dict[str, Optional[float]]:
    """ACIS daily precipitation at `sid` over the climatology's years."""
    import requests
    s = date(day.year - CLIM_YEARS - 1, 1, 1)
    e = min(date(day.year - 1, 12, 31) + timedelta(days=CLIM_HALF_DAYS + 1),
            datetime.now(timezone.utc).date() - timedelta(days=1))
    rsp = requests.post(ACIS_URL, json={"sid": sid, "sdate": s.isoformat(), "edate": e.isoformat(),
                                        "elems": [{"name": "pcpn"}]},
                        timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    rsp.raise_for_status()
    js = rsp.json()
    if js.get("error"):
        raise RuntimeError(f"ACIS {sid}: {str(js['error'])[:120]}")
    return {str(d): parse_pcpn(v) for d, v in js.get("data") or []}


def build(markets: List[dict], now: datetime, old_clim: Optional[dict] = None,
          fetch: Callable = fetch_daily, stations: Optional[Dict[str, Tuple[str, int]]] = None
          ) -> Tuple[Dict[str, dict], Dict[str, dict], str]:
    """(priced markets, the climatology kept, why some or none were not priced)."""
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    out: Dict[str, dict] = {}
    clim: Dict[str, dict] = {}
    skipped: Dict[str, int] = {}

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    for m in markets:
        spec = parse_market(m, stations)
        if spec is None:
            skip("rules not understood")
            continue
        left_h = (spec["end"] - now).total_seconds() / 3600.0
        if left_h <= FORECAST_REACH_H:
            skip("inside the forecast's reach (11 days): no amount model yet"
                 if left_h > 0 else "its day is over")
            continue
        key = f"{spec['sid']}|{spec['day'].isoformat()}|{spec['x']:g}"
        row = clim.get(key) or (old_clim or {}).get(key)
        try:
            fresh = row is not None and (now - datetime.fromisoformat(row["at"])).total_seconds() \
                <= CLIM_TTL_DAYS * 86400
        except (KeyError, TypeError, ValueError):
            fresh = False
        if not fresh:
            try:
                got = amount_climatology(fetch(spec["sid"], spec["day"]), spec["day"], spec["x"])
            except Exception as e:  # noqa: BLE001
                skip(f"{spec['sid']}: climatology unread ({type(e).__name__}: {str(e)[:80]})")
                continue
            if got is None:
                skip(f"{spec['sid']}: under {CLIM_MIN_DAYS} days of record")
                continue
            row = {"p": round(got[0], 4), "over": got[1], "n": got[2], "at": now.isoformat()}
        clim[key] = row
        out[spec["ticker"]] = {"p": row["p"], "event": spec["event"], "fetched_at": stamp,
                               "station": spec["sid"], "day": spec["day"].isoformat(),
                               "x": spec["x"], "layer": "climatology", "over": row["over"],
                               "n": row["n"]}
    return out, clim, "; ".join(f"{k} x{v}" for k, v in sorted(skipped.items()))


def write_files(out_path: str, get_json: Callable, now: Optional[datetime] = None,
                fetch: Callable = fetch_daily, stations: Optional[Dict[str, Tuple[str, int]]] = None,
                extra_series: Tuple[str, ...] = ()) -> Tuple[int, int, str]:
    """Build and write OUT; (events priced, markets priced, why some or none were
    not). A failed Kalshi read raises: no new file."""
    now = now or datetime.now(timezone.utc)
    markets = list_markets(get_json, extra_series)
    old: dict = {}
    try:
        with open(out_path, encoding="utf-8") as f:
            old = (json.load(f) or {}).get("clim") or {}
    except (OSError, ValueError):
        old = {}
    priced, clim, why = build(markets, now, old, fetch, stations)
    payload = {"generated_at": now.isoformat(),
               "model": {"forecast_reach_h": FORECAST_REACH_H, "clim_years": CLIM_YEARS,
                         "clim_half_days": CLIM_HALF_DAYS,
                         "series": sorted({str(m.get("ticker") or "").split("-")[0]
                                           for m in markets} | set(SERIES))},
               "listed": len(markets), "why_not": why, "clim": clim, "markets": priced,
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
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    n_ev, n_mk, why = write_files(a.out, _kalshi_get)
    print(f"{n_ev} events, {n_mk} markets priced" + (f"; not priced: {why}" if why else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
