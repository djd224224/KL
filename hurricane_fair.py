#!/usr/bin/env python3
"""
hurricane_fair.py -- base-rate fairs for Kalshi's 2027 Florida / Texas / Carolinas hurricane
markets, while the season is months away (Jack 2027-01-01: "ensure upcoming crypto, treasury,
commodities, power, hurricane markets will quote. build fairs where necessary").

THE MARKETS. KXHURRLAND<FL|TX|NC|SC>: a hurricane of at least Category c makes landfall in the
state in a calendar year (FL, TX; Florida leaves the Keys out) or in Aug 1 - Sep 30 / Sep 1 -
Oct 31 (NC, SC). KXHURCROSS<FLPN|JAX|ORL|SEFL|SWFL|TPA>: one crosses a zone of Florida
counties in a calendar year. Nothing can happen before the season, so until the bot's own
stop (FAROUT_HURRICANE_UNTIL, May 1) a fair is how often it has happened.

THE RATES (RATES): per cent of YEARS with at least one, counted from NHC's HURDAT2 (the
1851-2025 file of 2026-09-23), since 1900 / since 1950 / since 1995. States: the record's own
landfall fixes, placed by their position on the coast; 1971-1990 left out of the first two,
because the record misses some landfalls there (David 1979 has none). Zones: the hurricane-
strength track, in a straight line between 6-hourly fixes, against hand-drawn county outlines:
an APPROXIMATION of the Census boundaries the rules name, good to a few miles, and it does not
count the few miles of coastal water a county owns.

THE BAND. The three periods do not agree (31 years is a small sample, and the early record
missed storms), so the fair is their mean and the limits are their range: a bid no higher than
the lowest (1c at least), an ask no lower than the highest (MIN_ASK_C at least). No season
forecast is in it: none is out before April.
"""
import re
from typing import Dict, Optional, Tuple

MIN_ASK_C = 3.0
# (series, window) -> {category: (since 1900, since 1950, since 1995)}, per cent of years
YEAR, AUG_SEP, SEP_OCT = "year", "aug-sep", "sep-oct"
RATES: Dict[Tuple[str, str], Dict[int, Tuple[float, float, float]]] = {
    ("KXHURRLANDFL", YEAR): {1: (40.6, 33.9, 35.5), 2: (27.4, 23.2, 25.8), 3: (19.8, 19.6, 25.8)},
    ("KXHURRLANDTX", YEAR): {1: (31.1, 21.4, 25.8), 2: (19.8, 10.7, 9.7), 3: (14.2, 8.9, 6.5)},
    ("KXHURRLANDNC", AUG_SEP): {1: (13.2, 17.9, 22.6), 2: (5.7, 10.7, 12.9), 3: (0.9, 1.8, 3.2)},
    ("KXHURRLANDNC", SEP_OCT): {1: (6.6, 10.7, 12.9), 2: (4.7, 8.9, 9.7), 3: (0.9, 1.8, 3.2)},
    ("KXHURRLANDSC", AUG_SEP): {1: (8.5, 7.1, 6.5), 2: (3.8, 3.6, 0.0), 3: (0.9, 1.8, 0.0)},
    ("KXHURRLANDSC", SEP_OCT): {1: (6.6, 5.4, 6.5), 2: (0.9, 1.8, 0.0), 3: (0.9, 1.8, 0.0)},
    ("KXHURCROSSFLPN", YEAR): {1: (14.3, 11.8, 12.9), 2: (7.1, 6.6, 9.7), 3: (4.8, 5.3, 9.7)},
    ("KXHURCROSSJAX", YEAR): {1: (2.4, 2.6, 0.0), 2: (0.8, 1.3, 0.0), 3: (0.0, 0.0, 0.0)},
    ("KXHURCROSSORL", YEAR): {1: (5.6, 6.6, 9.7), 2: (0.0, 0.0, 0.0), 3: (0.0, 0.0, 0.0)},
    ("KXHURCROSSSEFL", YEAR): {1: (14.3, 6.6, 6.5), 2: (11.9, 5.3, 3.2), 3: (7.1, 2.6, 0.0)},
    ("KXHURCROSSSWFL", YEAR): {1: (12.7, 10.5, 16.1), 2: (8.7, 6.6, 12.9), 3: (4.8, 5.3, 9.7)},
    ("KXHURCROSSTPA", YEAR): {1: (7.1, 3.9, 6.5), 2: (1.6, 1.3, 0.0), 3: (0.8, 0.0, 0.0)},
}
SERIES = frozenset(s for s, _w in RATES)
_TICKER_RE = re.compile(r"(KXHUR[A-Z]+)-(?:(\d\d[A-Z]{3})(\d\d)-)?(\d\d[A-Z]{3})(\d\d)-C([1-5])")
_WINDOWS = {(None, "31DEC"): YEAR, ("01AUG", "30SEP"): AUG_SEP, ("01SEP", "31OCT"): SEP_OCT}


def parse(ticker: str) -> Optional[Tuple[str, str, int]]:
    """(series, window, category) of a market this table prices, else None (fails closed:
    another series, window or category, or two years in one ticker)."""
    m = _TICKER_RE.fullmatch(ticker or "")
    if not m:
        return None
    s, a, ya, b, yb, c = m.groups()
    w = _WINDOWS.get((a, b))
    if w is None or (ya is not None and ya != yb) or int(c) not in RATES.get((s, w), {}):
        return None
    return s, w, int(c)


def band(ticker: str) -> Optional[Tuple[float, float, float]]:
    """(lowest, mean, highest) fair in YES cents, or None."""
    k = parse(ticker)
    if k is None:
        return None
    r = RATES[(k[0], k[1])][k[2]]
    return min(r), sum(r) / len(r), max(max(r), MIN_ASK_C)


if __name__ == "__main__":
    for (s_, w_), cats in sorted(RATES.items()):
        for c_, r_ in cats.items():
            print(f"{s_:16s} {w_:8s} C{c_}+  {r_}  fair {sum(r_) / 3:.1f}c")
