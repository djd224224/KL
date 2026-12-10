#!/usr/bin/env python3
"""Fair values for Kalshi's U.S. Drought Monitor markets (every KXDROUGHT* series).

Jack 2026-12-10: "autoquote KXDROUGHTURBAN family. possible to build fair or
no?", then "and KXDROUGHTMIDWEST, KXDROUGHTKS, and all upcoming drought markets".

THE CONTRACT (rulebook DROUGHTLEVEL; each market's rules): the highest USDM
category anywhere in an area over the Tuesday-Monday reporting weeks that fall
wholly inside the window, on the first-released weekly maps (Thursday 08:30 ET,
valid the Tuesday before). Y = NONE (every eligible week below D0), D0 .. D4.
Three market shapes, all read from the rules text (fails closed otherwise):
  "... anywhere in <area> during <window> is exactly Dk"    P(Y == Dk)
  "... maps for <window> show all of <area> below D0"       P(Y == NONE)
  "If any part of <area> reaches Dk or worse during ..."    P(Y >= Dk)
An area is a state (USDM state statistics, by FIPS) or a "USDM urban area"
(urban-area statistics, by Census code: URBAN_AREAS; the API's own name for the
code must equal the rules'). A market whose area, window or shape is not
understood, or whose rules' window disagrees with its ticker's, is not priced.

THE DATA: usdmdataservices.unl.edu (public), weekly since 2000-01-04: the
percent of the area in D0-D4, D1-D4, ... (statisticsType 1). A map's category
= the highest Dk with any area. Cached per area under CACHE_DIR; only the
newest weeks are re-read, and only while a map that should be out is missing.

THE MODEL: analog years. For a window starting on s, priced off the newest map
(date L, category X), each past year y whose window is complete is an analog:
its outcome Y_y, and X_y = the category on its map at the same lead (s_y -
(s - L)). Weight w_y = exp(-LAM(lead) * |X_y - X|); P(Y = k) = (sum of w_y over
the years with Y_y = k + PRIOR / 6) / (sum of w_y + PRIOR).
Backtest (2026-12-10; `backtest`, leave-one-year-out over 14 areas -- the 10
states and 3 urban areas Kalshi lists plus Texas -- 13-week windows starting
on every month's 1st, leads 1-40 weeks; numbers in the commit): today's
category says a lot about a window a few weeks out and nearly nothing at 6+
months, where the fair is the area's own 26-year history. LAM is fitted by
lead (LAM_BY_LEAD).

SCOPE AND HOLDS: a market is priced only
  - while its window starts CUTOFF_DAYS or more after now (inside that the
    weekly maps start deciding it: no fair, the bot is out), and
  - while the newest map that should be out is in the cache: from HOLD_BEFORE_MIN
    before each Thursday 08:30 ET release until the API has that week's map,
    nothing is priced (the bot cancels: a fair needs the new map).
Writes OUT (run-logs/incentive-mm/drought_fair.json) in the rain writers'
format (markets: p / event / fetched_at), every pass of incentive_mm's own
thread "drought-fair" (DROUGHT_REFRESH_SECS). A failed Kalshi read writes no
file (the old one goes stale at the bot's TTL: fail closed).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", os.path.join(HERE, "run-logs", "incentive-mm"))
DEFAULT_OUT = os.path.join(STATUS_DIR, "drought_fair.json")
CACHE_DIR = os.environ.get("IMM_DROUGHT_CACHE_DIR", os.path.join(STATUS_DIR, "drought_usdm"))
API = ("https://usdmdataservices.unl.edu/api/{kind}Statistics/"
       "GetDroughtSeverityStatisticsByAreaPercent?aoi={aoi}&startdate={s}&enddate={e}"
       "&statisticsType=1")
SERIES_RE = re.compile(r"KXDROUGHT[A-Z0-9]*")
CATEGORY = "Climate and Weather"
ET = ZoneInfo("America/New_York")
CATS = ("NONE", "D0", "D1", "D2", "D3", "D4")
FIRST_MAP = date(2000, 1, 4)
CUTOFF_DAYS = float(os.environ.get("IMM_DROUGHT_CUTOFF_DAYS", "14"))
HOLD_BEFORE_MIN = float(os.environ.get("IMM_DROUGHT_HOLD_BEFORE_MIN", "30"))
PRIOR = 2.0
MIN_YEARS = 15
# (lead in days at most, LAM): fitted by `backtest` 2026-12-10
LAM_BY_LEAD: Tuple[Tuple[int, float], ...] = ((31, 2.0), (94, 1.0), (213, 0.5), (10 ** 6, 0.25))
HTTP_TIMEOUT = 60
USER_AGENT = "KL-IMM-drought-fair/1.0"
_MON = {m: i + 1 for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}

STATES = {  # name: (FIPS, abbreviation)
    "Alabama": ("01", "AL"), "Alaska": ("02", "AK"), "Arizona": ("04", "AZ"), "Arkansas": ("05", "AR"),
    "California": ("06", "CA"), "Colorado": ("08", "CO"), "Connecticut": ("09", "CT"),
    "Delaware": ("10", "DE"), "District of Columbia": ("11", "DC"), "Florida": ("12", "FL"),
    "Georgia": ("13", "GA"), "Hawaii": ("15", "HI"), "Idaho": ("16", "ID"), "Illinois": ("17", "IL"),
    "Indiana": ("18", "IN"), "Iowa": ("19", "IA"), "Kansas": ("20", "KS"), "Kentucky": ("21", "KY"),
    "Louisiana": ("22", "LA"), "Maine": ("23", "ME"), "Maryland": ("24", "MD"),
    "Massachusetts": ("25", "MA"), "Michigan": ("26", "MI"), "Minnesota": ("27", "MN"),
    "Mississippi": ("28", "MS"), "Missouri": ("29", "MO"), "Montana": ("30", "MT"),
    "Nebraska": ("31", "NE"), "Nevada": ("32", "NV"), "New Hampshire": ("33", "NH"),
    "New Jersey": ("34", "NJ"), "New Mexico": ("35", "NM"), "New York": ("36", "NY"),
    "North Carolina": ("37", "NC"), "North Dakota": ("38", "ND"), "Ohio": ("39", "OH"),
    "Oklahoma": ("40", "OK"), "Oregon": ("41", "OR"), "Pennsylvania": ("42", "PA"),
    "Rhode Island": ("44", "RI"), "South Carolina": ("45", "SC"), "South Dakota": ("46", "SD"),
    "Tennessee": ("47", "TN"), "Texas": ("48", "TX"), "Utah": ("49", "UT"), "Vermont": ("50", "VT"),
    "Virginia": ("51", "VA"), "Washington": ("53", "WA"), "West Virginia": ("54", "WV"),
    "Wisconsin": ("55", "WI"), "Wyoming": ("56", "WY"), "Puerto Rico": ("72", "PR"),
}
# Census 2020 urban-area codes; a city not here is not priced (add it: the
# writer checks the API's name for the code against the rules' name)
URBAN_AREAS = {"Austin, TX": "04384", "San Antonio, TX": "78580", "Oklahoma City, OK": "65080"}

_WIN = r"(?P<s>[A-Z][a-z]{2,8}\.? \d{1,2}) to (?P<e>[A-Z][a-z]{2,8}\.? \d{1,2}), (?P<y>\d{4})"
_AREA = r"(?:the USDM urban area for )?(?P<area>.+?)"
_RULE_RES = (
    ("exact", re.compile(r"highest U\.S\. Drought Monitor category anywhere in " + _AREA
                         + r" during " + _WIN + r" is exactly (?P<k>D[0-4])\b")),
    ("none", re.compile(r"maps for " + _WIN + r" show all of " + _AREA + r" below D0\b")),
    ("atleast", re.compile(r"any part of " + _AREA + r" reaches (?P<k>D[0-4]) or worse during "
                           + _WIN)),
)
_SEG_RE = re.compile(r"(\d{2})([A-Z]{3})(\d{2})")


def _log(msg: str) -> None:
    print(f"[drought-fair] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- the contract
def _day(text: str, year: int) -> Optional[date]:
    mon, d = text.replace(".", "").split()
    m = _MON.get(mon[:3].lower())
    try:
        return date(year, m, int(d)) if m else None
    except ValueError:
        return None


def parse_market(m: dict) -> Optional[dict]:
    """{kind, k, area, urban, s, e} from a market's rules, or None. kind: exact
    (P(Y == k)), atleast (P(Y >= k)); NONE is exact with k = 0. The window must
    match the ticker's DDMONYY-DDMONYY segments."""
    rules = re.sub(r"\s+", " ", str(m.get("rules_primary") or ""))
    for kind, rx in _RULE_RES:
        hit = rx.search(rules)
        if not hit:
            continue
        y = int(hit.group("y"))
        e = _day(hit.group("e"), y)
        s = _day(hit.group("s"), y)
        if s is None or e is None:
            return None
        if s > e:                       # a window across New Year: the year is its end's
            s = _day(hit.group("s"), y - 1)
        area = hit.group("area").strip().rstrip(",")
        k = 0 if kind == "none" else CATS.index(hit.group("k"))
        segs = str(m.get("ticker") or "").split("-")[1:3]
        got = []
        for seg in segs:
            sm = _SEG_RE.fullmatch(seg)
            if not sm or sm.group(2).lower() not in _MON:
                return None
            try:
                got.append(date(2000 + int(sm.group(3)), _MON[sm.group(2).lower()], int(sm.group(1))))
            except ValueError:
                return None
        if got != [s, e]:
            return None
        urban = "USDM urban area for" in rules
        return {"kind": "atleast" if kind == "atleast" else "exact", "k": k, "area": area,
                "urban": urban, "s": s, "e": e}
    return None


def area_key(area: str, urban: bool) -> Optional[Tuple[str, str, str]]:
    """(API kind, aoi, the API's name for it) or None."""
    if urban:
        code = URBAN_AREAS.get(area)
        return ("UrbanArea", code, area) if code else None
    st = STATES.get(area)
    return ("State", st[0], st[1]) if st else None


# ---------------------------------------------------------------- the data
def map_category(row: dict) -> int:
    """0 = NONE .. 5 = D4: the highest Dk with any area on a map."""
    k = 0
    for i, c in enumerate(("d0", "d1", "d2", "d3", "d4")):
        try:
            if float(row.get(c) or 0) > 0:
                k = i + 1
        except (TypeError, ValueError):
            pass
    return k


def weekly(rows: List[dict]) -> Dict[date, int]:
    out: Dict[date, int] = {}
    for r in rows:
        try:
            out[date.fromisoformat(str(r["mapDate"])[:10])] = map_category(r)
        except (KeyError, ValueError):
            continue
    return out


def window_max(maps: Dict[date, int], s: date, e: date) -> Optional[int]:
    """Y: the highest category over the weeks (map date = the Tuesday that
    starts it) wholly inside [s, e]; None if the window has no complete data."""
    want = []
    d = s + timedelta(days=(1 - s.weekday()) % 7)        # the first Tuesday on or after s
    while d + timedelta(days=6) <= e:
        want.append(d)
        d += timedelta(days=7)
    if not want or any(w not in maps for w in want):     # a missing week = no outcome
        return None
    return max(maps[w] for w in want)


def map_on(maps: Dict[date, int], d: date) -> Optional[int]:
    """The category on the newest map dated on or before d (within 2 weeks)."""
    for back in range(15):
        x = maps.get(d - timedelta(days=back))
        if x is not None:
            return x
    return None


def lam_for(lead_days: int) -> float:
    for top, lam in LAM_BY_LEAD:
        if lead_days <= top:
            return lam
    return LAM_BY_LEAD[-1][1]


def analog_dist(maps: Dict[date, int], s: date, e: date, latest: date, lam: float,
                prior: float, years: List[int],
                ycache: Optional[Dict[Tuple[date, date], Optional[int]]] = None
                ) -> Tuple[Optional[List[float]], int]:
    """P(Y = NONE..D4) for the window [s, e] priced off the map of `latest`,
    over the analog `years` (each one's window at the same calendar dates and
    its map at the same lead), and the number of analogs used. None without
    a map on `latest`."""
    lead = (s - latest).days
    x_now = maps.get(latest)
    if x_now is None:
        return None, 0
    span = e - s
    counts = [prior / 6.0] * 6
    used = 0
    for y in years:
        try:
            sy = date(y, s.month, s.day)
        except ValueError:                  # Feb 29
            continue
        ey = sy + span
        if ycache is not None and (sy, ey) in ycache:
            yv = ycache[(sy, ey)]
        else:
            yv = window_max(maps, sy, ey)
            if ycache is not None:
                ycache[(sy, ey)] = yv
        xv = map_on(maps, sy - timedelta(days=lead))
        if yv is None or xv is None:
            continue
        counts[yv] += math.exp(-lam * abs(xv - x_now))
        used += 1
    t = sum(counts)
    return [c / t for c in counts], used


def outcome_dist(maps: Dict[date, int], s: date, e: date, latest: date
                 ) -> Tuple[Optional[List[float]], dict]:
    """P(Y = NONE..D4) for a live window: every past year whose window ended by
    `latest` is an analog, LAM by the lead."""
    lead = (s - latest).days
    lam = lam_for(lead)
    span = e - s
    years = [y for y in range(FIRST_MAP.year, latest.year + 1)
             if date(y, s.month, min(s.day, 28)) + span <= latest]
    dist, used = analog_dist(maps, s, e, latest, lam, PRIOR, years)
    x_now = maps.get(latest)
    return dist, {"lead_days": lead, "x_now": None if x_now is None else CATS[x_now],
                  "lam": lam, "n_years": used}


def p_market(dist: List[float], kind: str, k: int) -> float:
    return dist[k] if kind == "exact" else sum(dist[k:])


# ---------------------------------------------------------------- fetch + cache
def fetch_usdm(kind: str, aoi: str, start: date, end: date) -> List[dict]:
    url = API.format(kind=kind, aoi=aoi, s=f"{start.month}/{start.day}/{start.year}",
                     e=f"{end.month}/{end.day}/{end.year}")
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as r:
        rows = json.load(r)
    if not isinstance(rows, list):
        raise ValueError("USDM: not a list")
    return rows


def expected_map(now: datetime) -> date:
    """The newest map that should be out at `now`: this week's Tuesday from
    HOLD_BEFORE_MIN before its Thursday 08:30 ET release on, else the week before."""
    et = now.astimezone(ET)
    tue = et.date() - timedelta(days=(et.date().weekday() - 1) % 7)
    release = datetime.combine(tue + timedelta(days=2), dtime(8, 30), ET)
    return tue if et >= release - timedelta(minutes=HOLD_BEFORE_MIN) else tue - timedelta(days=7)


def area_maps(key: Tuple[str, str, str], now: datetime, fetch: Callable = fetch_usdm,
              cache_dir: str = CACHE_DIR) -> Tuple[Dict[date, int], str]:
    """The area's weekly categories (cache + the newest weeks when one is due)
    and a note. Raises when the API's name for the code is not the rules'."""
    kind, aoi, name = key
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, f"{kind}_{aoi}.json")
    try:
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, ValueError):
        rows = []
    have = weekly(rows)
    want = expected_map(now)
    note = "cache"
    if not have:
        rows = fetch(kind, aoi, FIRST_MAP, now.date())
        note = "full read"
    elif max(have) < want:
        new = fetch(kind, aoi, max(have) - timedelta(days=21), now.date())
        byd = {str(r.get("mapDate"))[:10]: r for r in rows}
        byd.update({str(r.get("mapDate"))[:10]: r for r in new})
        rows = [byd[k] for k in sorted(byd)]
        note = f"read {len(new)} recent"
    names = {str(r.get("urbanArea") if kind == "UrbanArea" else r.get("stateAbbreviation")) for r in rows[-4:]}
    if rows and names != {name}:
        raise ValueError(f"USDM {kind} {aoi} is {sorted(names)}, not {name}")
    if note != "cache":
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rows, f)
        os.replace(tmp, path)
    return weekly(rows), note


# ---------------------------------------------------------------- the file
def list_markets(get_json: Callable) -> List[dict]:
    """Every open market of every drought series (Kalshi's weather category)."""
    js = get_json("/series", {"category": CATEGORY}) or {}
    series = sorted({s.get("ticker") for s in js.get("series") or []
                     if SERIES_RE.fullmatch(str(s.get("ticker") or ""))})
    if not series:
        raise RuntimeError("no drought series listed")
    out: List[dict] = []
    for s in series:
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


def build(markets: List[dict], now: datetime, fetch: Callable = fetch_usdm,
          cache_dir: str = CACHE_DIR) -> Tuple[Dict[str, dict], Dict[str, dict], str]:
    """(priced markets, per-area notes, why none / a hold)."""
    want = expected_map(now)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    out: Dict[str, dict] = {}
    areas: Dict[str, dict] = {}
    cache: Dict[Tuple[str, str, str], Tuple[Optional[Dict[date, int]], str]] = {}
    skipped: Dict[str, int] = {}
    for m in markets:
        t = str(m.get("ticker") or "")
        spec = parse_market(m)
        if spec is None:
            skipped["rules not understood"] = skipped.get("rules not understood", 0) + 1
            continue
        key = area_key(spec["area"], spec["urban"])
        if key is None:
            skipped[f"no area code for {spec['area']}"] = skipped.get(f"no area code for {spec['area']}", 0) + 1
            continue
        if (spec["s"] - now.date()).days < CUTOFF_DAYS:
            skipped["window starts inside the cutoff"] = skipped.get("window starts inside the cutoff", 0) + 1
            continue
        if key not in cache:
            try:
                cache[key] = area_maps(key, now, fetch, cache_dir)
            except Exception as e:  # noqa: BLE001
                cache[key] = (None, f"{type(e).__name__}: {str(e)[:100]}")
        maps, note = cache[key]
        areas[spec["area"]] = {"note": note, "latest": max(maps).isoformat() if maps else None}
        if not maps:
            skipped[f"{spec['area']}: {note}"] = skipped.get(f"{spec['area']}: {note}", 0) + 1
            continue
        latest = max(maps)
        if latest < want:
            skipped[f"{spec['area']}: map {want} not in yet"] = skipped.get(f"{spec['area']}: map {want} not in yet", 0) + 1
            continue
        dist, info = outcome_dist(maps, spec["s"], spec["e"], latest)
        if dist is None or info["n_years"] < MIN_YEARS:
            skipped[f"{spec['area']}: under {MIN_YEARS} analog years"] = skipped.get(
                f"{spec['area']}: under {MIN_YEARS} analog years", 0) + 1
            continue
        p = p_market(dist, spec["kind"], spec["k"])
        out[t] = {"p": round(p, 4), "event": str(m.get("event_ticker") or ""), "fetched_at": stamp,
                  "area": spec["area"], "kind": spec["kind"], "k": CATS[spec["k"]],
                  "window": [spec["s"].isoformat(), spec["e"].isoformat()], "map": latest.isoformat(),
                  **info}
    why = "; ".join(f"{k} x{v}" for k, v in sorted(skipped.items()))
    return out, areas, why


def write_files(out_path: str, get_json: Callable, now: Optional[datetime] = None,
                fetch: Callable = fetch_usdm, cache_dir: str = CACHE_DIR) -> Tuple[int, int, str]:
    """Build and write OUT; (events priced, markets priced, why some or none
    were not). A failed Kalshi read raises: no new file."""
    now = now or datetime.now(timezone.utc)
    markets = list_markets(get_json)
    priced, areas, why = build(markets, now, fetch, cache_dir)
    payload = {"generated_at": now.isoformat(), "expected_map": expected_map(now).isoformat(),
               "model": {"prior": PRIOR, "lam_by_lead": LAM_BY_LEAD, "cutoff_days": CUTOFF_DAYS,
                         "hold_before_min": HOLD_BEFORE_MIN},
               "listed": len(markets), "why_not": why, "areas": areas, "markets": priced}
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    os.replace(tmp, out_path)
    return len({e["event"] for e in priced.values()}), len(priced), why


# ---------------------------------------------------------------- the backtest
def backtest(area_rows: Dict[str, List[dict]], lams: List[float], priors: List[float],
             lead_buckets: List[Tuple[int, int]], window_weeks: int = 13) -> List[dict]:
    """Leave-one-year-out scores of analog_dist -- the 6-way log loss and the
    Brier of P(Y >= D2) and P(Y >= D3) -- pooled over the areas, a window
    (window_weeks long) starting on every month's 1st of 2001-2025, and every
    other lead (weeks) in each bucket; the analogs are every OTHER year, before
    or after. One row per (bucket, lam, prior)."""
    rows = []
    areas = {a: weekly(r) for a, r in area_rows.items()}
    ycaches: Dict[str, dict] = {a: {} for a in areas}
    for lo, hi in lead_buckets:
        for lam in lams:
            for prior in priors:
                ll = b2 = b3 = 0.0
                n = 0
                for area, maps in areas.items():
                    yc = ycaches[area]
                    dates = sorted(maps)
                    top = dates[-1].year
                    for y in range(2001, 2026):
                        for mon in range(1, 13):
                            s = date(y, mon, 1)
                            e = s + timedelta(days=7 * window_weeks + 6)
                            if (s, e) not in yc:
                                yc[(s, e)] = window_max(maps, s, e)
                            yv = yc[(s, e)]
                            if yv is None:
                                continue
                            others = [x for x in range(FIRST_MAP.year, top + 1) if x != y]
                            for lead_w in range(lo, hi + 1, 2):
                                latest = s - timedelta(days=7 * lead_w)
                                latest = latest - timedelta(days=(latest.weekday() - 1) % 7)
                                dist, used = analog_dist(maps, s, e, latest, lam, prior, others, yc)
                                if dist is None or used < MIN_YEARS:
                                    continue
                                ll -= math.log(max(dist[yv], 1e-12))
                                b2 += (sum(dist[3:]) - (yv >= 3)) ** 2
                                b3 += (sum(dist[4:]) - (yv >= 4)) ** 2
                                n += 1
                rows.append({"leads_w": [lo, hi], "lam": lam, "prior": prior, "n": n,
                             "logloss": round(ll / n, 4) if n else None,
                             "brier_d2": round(b2 / n, 4) if n else None,
                             "brier_d3": round(b3 / n, 4) if n else None})
    return rows


def _kalshi_get(path: str, params: dict) -> dict:
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get  # noqa: E402
    return kalshi_get(path, params, prefer="signed")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("write", help="price every open drought market into --out")
    w.add_argument("--out", default=DEFAULT_OUT)
    w.add_argument("--cache-dir", default=CACHE_DIR)
    b = sub.add_parser("backtest", help="leave-one-year-out scores from cached area files")
    b.add_argument("--cache-dir", default=CACHE_DIR)
    b.add_argument("--lams", default="0,0.25,0.5,1,2")
    b.add_argument("--priors", default="1")
    b.add_argument("--buckets", default="1-4,5-8,9-13,14-20,21-30,31-40")
    a = ap.parse_args(argv)
    if a.cmd == "write":
        n_ev, n_mk, why = write_files(a.out, _kalshi_get, cache_dir=a.cache_dir)
        print(f"{n_ev} events, {n_mk} markets priced" + (f"; not priced: {why}" if why else ""))
        return 0
    rows = {}
    for fn in sorted(os.listdir(a.cache_dir)):
        if fn.endswith(".json"):
            with open(os.path.join(a.cache_dir, fn), encoding="utf-8") as f:
                rows[fn[:-5]] = json.load(f)
    buckets = [tuple(int(x) for x in b_.split("-")) for b_ in a.buckets.split(",")]
    for r in backtest(rows, [float(x) for x in a.lams.split(",")],
                      [float(x) for x in a.priors.split(",")], buckets):
        print(json.dumps(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
