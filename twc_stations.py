#!/usr/bin/env python3
"""The stations of The Weather Company's Kalshi dashboard (weather.com/kalshi).

Jack 2026-12-17: "make sibling precip, snow, and tornado series autoquote too".

Kalshi's snowfall and precipitation markets settle on that dashboard ("choose the
city and station specified in this market's rules"). Its own station list -- URL,
the list its station picker is filled from -- names each station as the rules do
("Chicago (O'Hare)", "Washington, DC", "Charlotte") with its ICAO id and time
zone: 72 stations on 2026-12-17, and every one of snow_monthly_fair's hand rows
is on it under the name the hand table maps (14 of 14). So a market on a city
nobody has entered by hand can be matched to its station by the settlement
source's own list, instead of failing closed until a row is typed.

This module only reads and matches the list. What a writer does with a match --
and every further check before it prices anything -- is the writer's.
  stations()   the list, read once a day, kept on disk; a failed read uses the
               disk copy up to STALE_MAX_SECS old, else nothing (fail closed)
  by_place()   the ONE station a rules place names, else None
  by_icao()    the station with this id, else None
  lst_hours()  a zone's hours behind UTC in local standard time
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from typing import Callable, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", os.path.join(HERE, "run-logs", "incentive-mm"))
URL = "https://weather.com/kalshi/api/metar?primary=true&listOnly=true"
CACHE = os.path.join(STATUS_DIR, "twc_stations.json")
USER_AGENT = "KL-IMM-wx-fair/1.0"
HTTP_TIMEOUT = 40
TTL_SECS = 86400.0
STALE_MAX_SECS = 30 * 86400.0
MIN_ROWS = 20                       # a shorter list is a broken read, not the list
RETRY_SECS = 900.0                  # after a failed read, the next try

_ICAO_RE = re.compile(r"[A-Z][A-Z0-9]{3}")
_STATE_RE = re.compile(r"^(?P<city>.+?),\s*(?P<st>[A-Z]{2})$")
_mem: Dict[str, Tuple[float, List[dict]]] = {}


def _fetch() -> list:
    sb = sys.modules.get("imm_test_sandbox")
    if sb is not None and sb.installed():        # a test run never reads the network
        raise RuntimeError("no network under the test sandbox")
    req = urllib.request.Request(URL, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
        return (json.loads(r.read().decode("utf-8")) or {}).get("stations") or []


def clean(rows) -> List[dict]:
    """The usable rows: {"icao", "name", "tz"}, one per id; [] under MIN_ROWS."""
    out: Dict[str, dict] = {}
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        icao = str(r.get("icaoId") or r.get("icao") or "").strip().upper()
        name = str(r.get("stationName") or r.get("name") or "").strip()
        tz = str(r.get("timezone") or r.get("tz") or "").strip()
        if _ICAO_RE.fullmatch(icao) and name and tz:
            out[icao] = {"icao": icao, "name": name, "tz": tz}
    return list(out.values()) if len(out) >= MIN_ROWS else []


def stations(now_ts: Optional[float] = None, fetch: Callable[[], list] = _fetch,
             path: Optional[str] = None) -> List[dict]:
    """The dashboard's stations. Never raises: [] when there is no list to trust."""
    path = path or CACHE
    now_ts = time.time() if now_ts is None else now_ts
    got = _mem.get(path)
    if got and now_ts - got[0] < TTL_SECS:
        return got[1]
    disk_ts, disk_rows = 0.0, []
    try:
        with open(path, encoding="utf-8") as f:
            js = json.load(f) or {}
        disk_ts, disk_rows = float(js.get("at") or 0.0), clean(js.get("stations"))
    except (OSError, ValueError, TypeError):
        pass
    if disk_rows and now_ts - disk_ts < TTL_SECS:
        _mem[path] = (disk_ts, disk_rows)
        return disk_rows
    stale = disk_rows if disk_rows and now_ts - disk_ts < STALE_MAX_SECS else []
    failed = _mem.get(path + "#failed")
    if failed and 0 <= now_ts - failed[0] < RETRY_SECS:
        return stale                # (a writer asks per market: one failed read, not one each)
    try:
        rows = clean(fetch())
    except Exception:
        rows = []
    if not rows:
        _mem[path + "#failed"] = (now_ts, [])
    if rows:
        _mem.pop(path + "#failed", None)
        _mem[path] = (now_ts, rows)
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"at": now_ts, "url": URL, "stations": rows}, f, indent=1)
            os.replace(tmp, path)
        except OSError:
            pass
        return rows
    return stale


def norm(place: str) -> str:
    """'Washington, DC' and 'Washington DC' read the same; "Chicago (O'Hare)" keeps
    its airport."""
    return " ".join(re.sub(r"[^a-z0-9() ]", "", (place or "").lower()).split())


def by_place(place: str, rows: List[dict]) -> Tuple[Optional[dict], Optional[str]]:
    """(the one station the place names, the state the place carried and the list's
    name did not) -- (None, None) when no station or more than one answers.

    The whole name first ("Portland, OR" is a station; a bare "Portland" is none,
    and a bare "Chicago" is none: the list has O'Hare and Midway). Only then the
    name without a trailing ", ST" ("Charlotte, NC" -> "Charlotte"), and the caller
    must check that state against the station's own before trusting it
    ("Springfield, IL" would otherwise read as Missouri's Springfield)."""
    want = norm(place)
    if not want:
        return None, None
    hits = [r for r in rows if norm(r["name"]) == want]
    if len(hits) == 1:
        return hits[0], None
    if hits:
        return None, None
    m = _STATE_RE.match((place or "").strip())
    if not m:
        return None, None
    hits = [r for r in rows if norm(r["name"]) == norm(m.group("city"))]
    return (hits[0], m.group("st")) if len(hits) == 1 else (None, None)


def by_icao(icao: str, rows: List[dict]) -> Optional[dict]:
    hits = [r for r in rows if r["icao"] == (icao or "").upper()]
    return hits[0] if len(hits) == 1 else None


def lst_hours(tz: str) -> Optional[int]:
    """'America/New_York' -> 5: whole hours behind UTC in local standard time."""
    try:
        import pytz
        off = pytz.timezone(tz).utcoffset(datetime(2026, 1, 15, 12))
    except Exception:
        return None
    if off is None:
        return None
    hours = -off.total_seconds() / 3600.0
    return int(hours) if hours == int(hours) else None
