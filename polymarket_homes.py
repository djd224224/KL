"""The check on Polymarket's home-value markets (Jack 2027-01-01: "Do both Zillow and treasury").

Each asks whether a city's Zillow Home Value Index (all homes, middle tier, smoothed, seasonally
adjusted) for one month is over a price, by the file Zillow posts around the 16th of the next. The price
we quote is Polymarket's own, followed slowly (polymarket_own). The Kalshi bot's model of the same index
only keeps it in line: a bid stays at or under that model plus 15c, an ask at or over it less 15c, the
most the Kalshi bot lets its own books differ. It is no fair: over 167 settled Kalshi markets the book
knew more than it did.

The model needs the last posted file. `polymarket_fair.py homes` runs `child` in a process of its own
(home_value_fair.json of the Kalshi bot says when a new file was posted): homes.json out, each city's
next month as the middle and the spread of its logarithm. Nothing is quoted without it, for another month
than it has, within HOLD_S of a new file, or while the Kalshi bot's watch on the files is out of step.

The clock is in polymarket_own.OwnBook.aside: out from the 5th of the month the file is due in. Zillow's
own market report names the same numbers ten days before the file (on the 5th to the 8th in the last six
months of 2026), and the picked-off quotes on Kalshi came after those days.
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime, timezone
from typing import Callable, Dict, NamedTuple, Optional, Tuple

TOLERANCE = 0.15         # how far a quote may sit past the model
HOLD_S = 60 * 60.0       # out this long after a new file
READ_LAG_S = 30 * 60.0   # Zillow posts its files one by one: a reading counts from this long after the last
WATCH_MAX_AGE_S = 30 * 60.0        # the Kalshi bot looks for new files every minute
# Zillow's number for each place, as its files have it
REGIONS = {"chicago": ("Metro", 394463), "philadelphia": ("Metro", 394974), "miami": ("Metro", 394856),
           "sanfrancisco": ("Metro", 395057), "seattle": ("Metro", 395078), "austin": ("Metro", 394355),
           "desmoines": ("Metro", 394531), "palisades": ("Neighborhood", 19810)}
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_RE = re.compile(r"^hpizlw-([a-z]+)zhvi-([a-z]{3})-(\d{4})-(\d\d)-\d\d-gt(\d+(?:pt\d+)?)k$")


class Bet(NamedTuple):
    city: str
    month: Tuple[int, int]         # the month whose value counts
    strike: float                  # dollars


def bet(slug: str) -> Optional[Bet]:
    """'hpizlw-austinzhvi-dec-2027-01-16-gt405k' -> Austin, December 2026, $405,000."""
    m = _RE.match(slug)
    if not m or m[2] not in _MONTHS:
        return None
    month = _MONTHS.index(m[2]) + 1
    return Bet(m[1], (int(m[3]) - (month > int(m[4])), month), float(m[5].replace("pt", ".")) * 1000)


def chance(mu: float, sd: float, strike: float) -> float:
    """P(the value is over the strike), its logarithm being normal."""
    return 0.5 * math.erfc((math.log(strike) - mu) / sd / math.sqrt(2))


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


class Homes:
    """The model's numbers, and the Kalshi bot's watch on Zillow's files."""

    def __init__(self):
        self.made = self.seen = self.posted = 0.0          # our reading, the watch's last look, the last new file
        self.cities: Dict[str, Tuple[Tuple[int, int], float, float]] = {}        # city -> (month, mu, sd)
        self._mtime: Dict[str, float] = {}

    def read(self, root: str, folder: str) -> bool:
        """What is new in homes.json (`root`) and the Kalshi bot's file (`folder`); whether our numbers are."""
        was = self.made
        for path, take in ((os.path.join(root, "homes.json"), self._take_ours),
                           (os.path.join(folder, "home_value_fair.json"), self._take_watch)):
            try:
                mtime = os.path.getmtime(path)
                if mtime != self._mtime.get(path):
                    take(_read(path))
                    self._mtime[path] = mtime
            except (OSError, KeyError, TypeError, ValueError):
                pass                             # none, or half a file: what we had ages out
        return self.made != was

    def _take_ours(self, d: dict) -> None:
        cities = {c: ((int(v["month"][0]), int(v["month"][1])), float(v["mu"]), float(v["sd"])) for c, v in d["cities"].items()}
        self.made, self.cities = datetime.fromisoformat(d["generated_at"]).timestamp(), cities

    def _take_watch(self, d: dict) -> None:
        self.seen, self.posted = float(d["checked_ts"]), float(d["release_ts"])

    def due(self) -> bool:
        """Whether there is a file our numbers do not have yet."""
        return bool(self.posted) and self.made < self.posted + READ_LAG_S

    def out(self, slug: str, now: float) -> str:
        """Why it has no check now, or ''."""
        b = bet(slug)
        mine = self.cities.get(b.city) if b else None
        if now - self.seen > WATCH_MAX_AGE_S:
            return "nobody watches Zillow's files"
        if now - self.posted < HOLD_S:
            return "Zillow has just posted a new file"
        return "" if mine and mine[0] == b.month and not self.due() else "no forecast for its city and month"

    def limits(self, slug: str) -> Tuple[float, float, str]:
        """(highest bid, lowest ask, no Kalshi market) where `out` has nothing to say."""
        b = bet(slug)
        p = chance(*self.cities[b.city][1:], b.strike)
        return p + TOLERANCE, p - TOLERANCE, ""


def child(root: str, read: Optional[Callable] = None, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> str:
    """One reading of Zillow's two files (the neighborhoods' is 106 MB, taken line by line)."""
    import polymarket_fair as pf
    import zillow_home_fair as zf
    files: Dict[str, Dict[int, str]] = {}
    for city, (geo, rid) in REGIONS.items():
        files.setdefault(geo, {})[rid] = city
    began, cities, missing = now(), {}, []
    for geo, rids in files.items():
        rows = (read or zf.read_regions)(zf.file_url(geo, zf.HOME_TYPE_CUT["all homes"]), set(rids))
        for rid, city in rids.items():
            row = rows.get(rid)
            if not row or row["values"][-1] is None:
                missing.append(city)
                continue
            mu, sd = zf.first_print_dist(row["values"], 1, geo)
            y, m = row["months"][-1]
            cities[city] = {"month": [y + m // 12, m % 12 + 1], "mu": round(mu, 6), "sd": round(sd, 6), "last": row["values"][-1]}
    # its time is when the reading began: a file posted while it ran is not in it
    pf.write_json(os.path.join(root, "homes.json"), {"generated_at": began.isoformat(), "cities": cities})
    return f"{len(cities)} cities" + (f", nothing for {', '.join(missing)}" if missing else "")
