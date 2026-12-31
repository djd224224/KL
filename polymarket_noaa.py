"""Fairs for the daily weather Kalshi lists no same bet on, from NOAA's National Blend of Models:

  high  Des Moines's highest temperature of the day
  gust  the day's strongest gust at LaGuardia, Midway and Seattle-Tacoma, whole mph (Kalshi's wind
        markets ask for the highest sustained wind of a week)
  snow  0.1 inch or more in the day at 13 airports (Kalshi pays on a trace as well)

The blend's station text (NBS) comes out every hour, 40 to 80 minutes after its run: 30 MB, of which one
station is 3 kB and is read by byte range. Three small models turn a station's numbers into P(YES), each
against the airport's daily climate report, which is what Polymarket pays on. How they did on days they
had not seen stands over their constants.

`polymarket_fair.py noaa` runs `child` in a process of its own: noaa_in.json in, noaa.json out.
"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import polymarket_fair as pf

URL = "https://noaa-nbm-grib2-pds.s3.amazonaws.com/blend.{0:%Y%m%d}/{0:%H}/text/blend_nbstx.t{0:%H}z"
USER_AGENT = "KL-PMIMM-noaa/1.0"
RUNS_BACK = 6            # an older run than this many hours is no source
WINDOW = 56_000          # bytes in one read: the neighbours' blocks, 3 kB each, say where a station stands
SORTED = 0.87            # the stations stand in alphabetical order in this first part of the file
TIMEOUT_S = 30

Row = List[Tuple[int, int]]              # (hours after the run, value)
_HEAD = re.compile(rb"^ (\S+)\s+NBM\s+(?:\S+\s+)?NBS GUIDANCE\s+(\d+)/\s*(\d+)/(\d{4})\s+(\d\d)00 UTC", re.M)


# ---------------------------------------------------------------------------
# The text
# ---------------------------------------------------------------------------

def parse(block: bytes) -> Tuple[str, datetime, Dict[str, Row]]:
    """(station, run, {row's name: its numbers}). 24 columns of three characters; what a row has no
    number for is blank, or below -90."""
    m = _HEAD.match(block)
    month, day, year, hour = (int(x) for x in m.groups()[1:])
    lines = [ln for ln in block.decode("ascii", "replace").splitlines()[1:] if ln.strip()]
    rows: Dict[str, Row] = {}
    ahead: List[Optional[int]] = []
    for ln in lines:
        vals = [int(v) if v.lstrip("-").isdigit() else None for v in (ln[5 + 3 * i:8 + 3 * i].strip() for i in range(24))]
        name = ln[1:4].strip()
        if name == "FHR":
            ahead = vals
        elif ahead:
            rows[name] = [(h, v) for h, v in zip(ahead, vals) if h is not None and v is not None and v > -90]
    return m[1].decode(), datetime(year, month, day, hour, tzinfo=timezone.utc), rows


def _range(http, run: datetime, first: int, n: int) -> Optional[Tuple[bytes, int]]:
    """(the bytes, the size of the file), None when that run is not posted."""
    r = http.get(URL.format(run), timeout=TIMEOUT_S,
                 headers={"Range": f"bytes={first}-{first + n - 1}", "User-Agent": USER_AGENT})
    if r.status_code in (403, 404):
        return None
    if r.status_code != 206:
        raise OSError(f"NOAA answered {r.status_code}")
    return r.content, int(r.headers["Content-Range"].rsplit("/", 1)[1])


def newest_run(http, now: datetime) -> Optional[Tuple[datetime, int]]:
    """(the last run that is posted, the size of its file)."""
    top = now.replace(minute=0, second=0, microsecond=0)
    for back in range(RUNS_BACK + 1):
        got = _range(http, top - timedelta(hours=back), 0, 20)
        if got:
            return top - timedelta(hours=back), got[1]
    return None


def find_block(http, run: datetime, size: int, station: str, near: Optional[int] = None) -> Optional[Tuple[bytes, int]]:
    """(a station's part of the file, where it starts): first around `near`, its last place, then by halves."""
    lo, hi, middle, sid = 0, int(size * SORTED), near, station.encode()
    for _ in range(24):
        first = max(0, ((lo + hi) // 2 if middle is None else middle) - WINDOW // 2)
        data, _size = _range(http, run, first, WINDOW) or (b"", 0)
        heads, middle = list(_HEAD.finditer(data)), None
        for m, after in zip(heads, heads[1:]):
            if m[1] == sid:
                return data[m.start():after.start()], first + m.start()
        if not heads:
            return None
        if heads[-1][1] == sid:                  # it runs past this read
            middle = first + heads[-1].start()
        elif sid < heads[0][1]:
            hi = first
        elif sid > heads[-1][1]:
            lo = first + heads[-1].start()
        else:
            return None                          # its place is here and it is not
    return None


# ---------------------------------------------------------------------------
# The models. h0 = hours from the run to the start of the day.
# ---------------------------------------------------------------------------

MPH = 1.15078            # in a knot


def at(row: Row, h: float) -> float:
    """A three-hourly row at one hour: between its neighbours, or its first or last number."""
    lo, hi = [x for x in row if x[0] <= h], [x for x in row if x[0] >= h]
    if not (lo and hi):
        return (lo or hi)[-1 if lo else 0][1]
    (a, x), (b, y) = lo[-1], hi[0]
    return x if a == b else x + (y - x) * (h - a) / (b - a)


def _t6(x: float) -> float:
    """Student's t with 6 degrees of freedom, cumulative."""
    u = x / math.sqrt(6 + x * x)
    return 0.5 + u * (15 / 16) * (1 - u * u * 2 / 3 + u ** 4 / 5)


def _logistic(x: float) -> float:
    return 1 / (1 + math.exp(-max(-60.0, min(60.0, x))))


def high_x(rows: Dict[str, Row], h0: float) -> Tuple[float, ...]:
    """(the day's high, its spread, the temperature when the day starts, when it ends)."""
    peak = h0 + 18                               # the column at 00Z holds the high of the daylight before it
    return dict(rows["TXN"])[peak], dict(rows["XND"])[peak], at(rows["TMP"], h0), at(rows["TMP"], h0 + 24)


def high_cdf(c, x, t: float) -> float:
    """P(high <= t): the day counts from midnight, so its two ends can be warmer than its afternoon."""
    ba, sa, ka, bb, sb, bc, sc = c
    peak, spread, first, last = x
    return _t6((t + 0.5 - peak - ba) / math.hypot(sa, ka * spread)) \
        * _t6((t + 0.5 - first - bb) / (abs(sb) + 0.3)) * _t6((t + 0.5 - last - bc) / (abs(sc) + 0.3))


def gust_x(rows: Dict[str, Row], h0: float) -> Tuple[float, ...]:
    """(the strongest of the day's three-hourly gusts, their mean, their mean spread), mph."""
    gst = [v for h, v in rows["GST"] if h0 < h < h0 + 24]
    gsd = [v for h, v in rows["GSD"] if h0 < h < h0 + 24]
    return (max(gst + [at(rows["GST"], h0), at(rows["GST"], h0 + 24)]) * MPH, sum(gst) / len(gst) * MPH,
            sum(gsd) / len(gsd) * MPH)


def gust_cdf(c, x, t: float) -> float:
    """P(gust <= t). z = the misses of the fit, in units of the spread it gives."""
    b, s, z = c
    top, mean, sd = x
    mu = b[0] + b[1] * top + b[2] * mean + b[3] * sd + b[4] * max(0.0, 20 - top)
    spread = max(1.5, s[0] + s[1] * top + s[2] * sd)
    return sum(_logistic(((t + 0.5 - mu) / spread - q) / 0.15) for q in z) / len(z)


def snow_x(rows: Dict[str, Row], h0: float) -> List[float]:
    """The day's four six-hour windows: the chance that it snows, the largest of the four, inches,
    water that falls as snow, and how warm the wet hours are."""
    six = {k: dict(rows[k]) for k in ("P06", "Q06", "S06")}
    ends = [h for h in six["P06"] if h0 + 1 < h <= h0 + 25]
    dry, best, inches, water, warm, weight = 1.0, 0.0, 0.0, 0.0, 0.0, 0.0
    for h in ends:
        snow = [v for k, v in rows["PSN"] if h - 6 < k <= h] or [0]
        temp = [v for k, v in rows["TMP"] if h - 6 < k <= h]
        p = six["P06"][h] / 100 * max(snow) / 100
        dry, best = dry * (1 - p), max(best, p)
        inches += max(0, six["S06"].get(h, 0))
        water += max(0, six["Q06"].get(h, 0)) * sum(snow) / len(snow) / 100
        warm += (six["P06"][h] + 1) * sum(temp) / len(temp)
        weight += six["P06"][h] + 1
    logit = lambda p: math.log(min(max(p, 0.005), 0.995) / (1 - min(max(p, 0.005), 0.995)))      # noqa: E731
    return [1.0, logit(1 - dry), logit(best), math.log1p(inches), min(inches, 1.0), math.log1p(water),
            max(0.0, warm / weight - 33) / 5]


def snow_p(c, x) -> float:
    return _logistic(sum(a * b for a, b in zip(c, x)))


# Fitted on the runs of 19Z the day before, 2024-01 to 2026-12 (snow October to April). Fitted on the days
# before 2025-10 alone and scored on the cold months since, Brier x 10,000 a market, less is better:
#                               19Z    22Z    02Z   the airport's usual for the season
#   snow (2,155 airport-days)   365    359    346    830
#   gust (808)                  964    964    957   1351
#   high (270)                 1350   1336   1317   2092
# Des Moines is the weakest: on Kalshi's cities a model like it scored 1206 and Kalshi's books 944, and the
# 231 ranges it gave under 5% came true 9% of the time (the fit on every day, below, is wider).
# Snow's floor is 6%, a cold day with no snow in the forecast: 4.4% of 735 such days had 0.1 inch, up to 12% by
# the lakes and none of 160 in New York, Washington and Philadelphia.
SNOW = (1.032, 1.228, -0.519, 0.509, 0.173, -0.463, -1.269)
GUST = {"KLGA": ((10.048, 0.661, 0.304, 0.308, 0.105), (1.341, 0.03, 0.454),
             (-2.34, -1.81, -1.5, -1.22, -1.07, -0.96, -0.83, -0.7, -0.55, -0.42, -0.27, -0.16,
              -0.06, 0.08, 0.2, 0.32, 0.46, 0.61, 0.82, 0.97, 1.25, 1.53, 1.88, 3)),
        "KMDW": ((5.571, 0.814, 0.034, 1.652, 0.198), (0.044, -0.06, 1.339),
             (-2.24, -1.72, -1.46, -1.25, -1.1, -0.93, -0.8, -0.68, -0.57, -0.46, -0.34, -0.24,
              -0.15, -0.01, 0.1, 0.24, 0.36, 0.47, 0.61, 0.88, 1.15, 1.48, 1.96, 3.62)),
        "KSEA": ((2.321, 0.783, 0.263, 1.66, 0.24), (0.37, 0.091, 0.415),
             (-2.25, -1.76, -1.49, -1.28, -1.1, -0.96, -0.81, -0.7, -0.58, -0.44, -0.3, -0.18,
              -0.06, 0.1, 0.24, 0.35, 0.5, 0.66, 0.83, 1.05, 1.31, 1.67, 2.06, 3.04))}
HIGH = {"KDSM": (0.158, 1.719, 0.676, -1.703, 2.473, -5.072, 0)}


def chance(key: tuple, rows: Dict[str, Row], h0: float) -> float:
    """P(YES) of a market. key = (station, "high" | "gust" | "snow", from, to), both ends
    counted, None = open."""
    station, what, low, high = key
    if what == "snow":
        return snow_p(SNOW, snow_x(rows, h0))
    c, x, cdf = (HIGH[station], high_x(rows, h0), high_cdf) if what == "high" else (GUST[station], gust_x(rows, h0), gust_cdf)
    return (1.0 if high is None else cdf(c, x, high)) - (0.0 if low is None else cdf(c, x, low - 1))


# ---------------------------------------------------------------------------
# The child process
# ---------------------------------------------------------------------------

def child(root: str, http=None, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> str:
    """One pass: the newest run's block for every station that is asked for, and P(YES) of its markets."""
    if http is None:
        import requests
        http = requests.Session()
    want: Dict[str, List[str]] = {}
    for slug in pf.read_json(os.path.join(root, "noaa_in.json")).get("slugs") or []:
        w = pf.weather(slug)
        if w and w[0].how == "noaa" and not pf.standing_aside(slug, now()):
            want.setdefault(w[0].key[0], []).append(slug)
    markets: Dict[str, dict] = {}
    out: Dict[str, str] = {}
    places = pf.read_json(os.path.join(root, "noaa_places.json"))
    newest = newest_run(http, now()) if want else None
    for station, slugs in sorted(want.items()):
        got = newest and find_block(http, *newest, station, places.get(station))
        if got:
            places[station] = got[1]
            _, run, rows = parse(got[0])
        for slug in slugs:
            tw, start = pf.weather(slug)
            try:
                if not got:
                    raise LookupError("no forecast for that airport" if newest else "NOAA has posted no new forecast")
                markets[slug] = {"p": round(chance(tw.key, rows, (start - run).total_seconds() / 3600), 4), "event": tw.event}
            except (LookupError, ZeroDivisionError) as e:        # a row or a column is missing
                out[tw.event] = str(e) if type(e) is LookupError else "the forecast lacks a number"
    pf.write_json(os.path.join(root, "noaa_places.json"), places)
    pf.write_json(os.path.join(root, "noaa.json"), {"generated_at": now().isoformat(), "markets": markets, "out": out,
                                                    "run": newest[0].isoformat() if newest else None})
    return f"{len(markets)} markets with a fair, {len(out)} events without, run {newest[0]:%m-%d %H}Z" if newest else "no run"
