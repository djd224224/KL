r"""hit_fair.py -- live fairs for Kalshi's Pyth "hit" family (Jack 2026-12-14:
"KXWHENWTIHIT-90-14DEC261700, KXGOLDHIT-30DEC272359-3500V3850, KXSILVERHIT-30DEC272359-40V45
autoquote this shaped family, and build fairs, preferably based on the exact source data that
determines the outcome").

THE CONTRACTS (two shapes, listed 12/14, both on Pyth one-minute candle CLOSES; an
intraminute touch does not count):
  RACE   KXGOLDHIT / KXSILVERHIT / KXWTIHIT / KXBRENTHIT: "hits $A before $B" from listing to
         Dec 30, 2027, counting only candles inside the futures' scheduled hours (COMEX GC /
         SI, NYMEX CL, ICE Brent; weekends, daily breaks and halts out). The first close at
         or below the lower price or at or above the higher one decides; neither = No.
  TOUCH  KXWHENGOLDHIT / KXWHENSILVERHIT / KXWHENWTIHIT: "any one-minute close at least $X
         after <listing> and before <deadline>", one market a deadline (Jan 1 .. Jul 1,
         2027), every candle of the 24/7 feed counting.
A new series of either shape joins by name (incentive_mm HIT_FAMILY) once its rules name a
feed below; a market whose rules this module does not read is not priced (fails closed).

THE SOURCE -- THE EXACT FEED, SAMPLED. Pyth's own APIs (Hermes, Benchmarks, Pythnet) answer
401 / 403 without a paid key (checked 12/14). But Kalshi lists 15-minute markets on the SAME
four feeds (KXGOLD15M / KXSILVER15M / KXWTI15M / KXBRENT15M; settlement source URLs
identical to the hit family's), each settling ~20 s after its quarter hour on the Pyth
one-minute close: `expiration_value` is the exact feed at that minute. 9,147 / 8,987 / 9,515
/ 3,792 of them settled 7/31 (Brent 10/21) - 12/14. Between prints the live price is the
print moved by Hyperliquid's trade.xyz perp on the same commodity (xyz:GOLD, xyz:SILVER,
xyz:CL, xyz:BRENTOIL): spot = perp mid now x BASIS, BASIS = the median of Pyth print / perp
close at the print's minute over the last prints. MEASURED on the 15-minute prints, 10/14 -
12/14 (3,165-3,579 pairs a feed): a 15-minute Pyth move less the perp's has a 2.3-3.7 bp sd
(the moves themselves 18-35 bp); Pyth / perp medians 0.99964 gold, 0.99961 silver, 1.00016
WTI, 1.00027 Brent (sd 3-13 bp).

THE MODEL (hit_math.py). log price = a Brownian motion in variance time: the daily vol^2 x
the trading days left (Mon-Fri; the weekend's move rides in Monday's, as the daily vol is
measured close to close), a mean-reverting term structure toward a long-run vol, and a
price drift of DRIFT_ANNUAL[feed] (0 = the martingale). RACE: P(lower first) in closed form,
finite horizon; TOUCH: the one-touch closed form. With no drift a race is (U - S)/(U - L)
whatever the vol, so the races hang on the spot -- the reason for the exact feed.

THE GATE INPUTS (incentive_mm.hit_gate decides; this module prices):
    p          the fair at the spot now
    p_lo/p_hi  the fair over the spot +-SHOCK_SD sigmas of a SHOCK_MIN-minute move (the
               feed's MEASURED 15-minute sd in this ET hour, off the perp's last 30 days of
               15m candles) and, on a touch market, the vol x (1 +- VOL_UNC)
    bid_max    floor(100 p_lo - EDGE_C); ask_min ceil(100 p_hi + EDGE_C), a tail's (fair
               < TAIL_FAIR_C) ask at least TAIL_ASK_MULT x the fair
    why        stand aside: the spot within NEAR_SIGMA daily sigmas of a price, or through
               it; the perp's high / low (x the basis) within TOUCH_TOL_PCT of a price since
               the market opened (TOUCH_LOOKBACK_H, as candles: Kalshi closes a touched
               market); a close earlier than the rules' deadline (touched); decided (fair
               over DECIDED_P); a basis older than BASIS_MAX_AGE_H
The gate adds the read's age, the jump hold (the perp moved > JUMP_SD daily sigmas inside
JUMP_WINDOW_SECS) and the release windows (release_window, MEASURED on the 15-minute prints:
the 08:30 ET data quarter hour is every feed's largest -- gold 25.5 bp mean, p95 108 bp;
silver 43 / 191 -- against 10-19 bp on average).

Every number above is a model or a judgment, not a measurement, unless it says measured.
"""
from __future__ import annotations

import json
import math
import os
import re
import statistics
import time
import urllib.request
from collections import deque
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from hit_math import horizon_var, ncdf, one_touch, one_touch_step, race_first
from replace_retry import replace_retry

ET = ZoneInfo("America/New_York")
HL_URL = "https://api.hyperliquid.xyz/info"


def _envf(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


# feed symbol in the rules -> what prices it. `anchor`: Kalshi's 15-minute series on the same
# Pyth feed (its settled expiration_value = the feed's one-minute close); `coin`: the
# trade.xyz perp; `implied`: Cboe's 30-day implied vol index for the commodity (Brent takes
# the WTI one); `lr`: the long-run daily vol the term structure reverts to (2008-2026 daily
# futures closes, median 1-year realized; scratchpad calib.py).
FEEDS: Dict[str, dict] = {
    "Metal.Index.1OZGOLD/USD": {"key": "GOLD", "anchor": "KXGOLD15M", "coin": "xyz:GOLD",
                                "implied": "GVZ", "name": "gold"},
    "Metal.Index.SILVER/USD": {"key": "SILVER", "anchor": "KXSILVER15M", "coin": "xyz:SILVER",
                               "implied": "VXSLV", "name": "silver"},
    "Commodities.Index.PYTHOIL/USD": {"key": "WTI", "anchor": "KXWTI15M", "coin": "xyz:CL",
                                      "implied": "OVX", "name": "WTI"},
    "Commodities.Index.BRENT/USD": {"key": "BRENT", "anchor": "KXBRENT15M", "coin": "xyz:BRENTOIL",
                                    "implied": "OVX", "name": "Brent"},
}
KEYS: Dict[str, dict] = {v["key"]: dict(v, symbol=k) for k, v in FEEDS.items()}
DEFAULT_SERIES = ("KXGOLDHIT", "KXSILVERHIT", "KXWTIHIT", "KXBRENTHIT",
                  "KXWHENGOLDHIT", "KXWHENSILVERHIT", "KXWHENWTIHIT")
# THE OIL MONTHLIES (Jack 2027-01-01: "ensure upcoming crypto, treasury, commodities, power,
# hurricane markets will quote. build fairs where necessary"): how high / how low WTI and Brent
# get in a calendar month (a touch on any one-minute close strictly past the strike) and where
# Brent closes at one minute of the month's last session (`term`: a point in time, no path).
# KXBRENTMON's rules say "brent crude oil" without the feed's symbol; the series' settlement
# source is Pyth's Commodities.Index.BRENT/USD, and both settled months equal KXBRENT15M's
# print at the same minute to the cent (Nov 30 90.66, Dec 31 90.12), so the feed is named here.
MONTHLY_SERIES = ("KXWTIHIGHM", "KXWTILOWM", "KXBRENTHIGHM", "KXBRENTLOWM", "KXBRENTMON")
SERIES_FEED = {"KXBRENTMON": "Commodities.Index.BRENT/USD"}
# THE INDEX ROLLS, ON KNOWN DAYS. Pyth's two oil indices ARE a futures contract, and change it
# every month: MEASURED on KXBRENT15M / KXWTI15M's prints against Yahoo's contracts (hourly,
# 2026-11-19 to 12-31) the Brent index sat within 1-4c of BZG27 to Dec 4, then held 3% / 23% /
# 43% / 62% / 84% of BZH27 at 13:00 ET on Dec 7 / 8 / 9 / 10 / 11, and has been BZH27 since Dec
# 14; WTI the same days into CLG27. That is 20% at the close of each of the month's 5th to 9th
# business days. So where the index will stand after the roll is the NEXT contract's price, not
# today's print: 2.2% lower for Brent on 2027-01-01 (BZH27 90.26, BZJ27 88.25), 0.5% for WTI.
# The monthlies carry that step (the races and the when-hit ladders do not: a driftless
# continuous future calibrated unbiased over their 10-147 days, DRIFT_ANNUAL above).
#   front: the contract month held before the month's roll, as months past the calendar month
#   ROLL_BD: the business days at whose close each fifth rolls; ROLL_HOLIDAYS: weekdays with no
#   settlement that fall in a month's first nine business days
ROLL = {"WTI": {"root": "CL", "front": 1}, "BRENT": {"root": "BZ", "front": 2}}
ROLL_ENABLE = os.environ.get("IMM_HIT_ROLL", "1") == "1"
ROLL_BD = (5, 6, 7, 8, 9)
ROLL_CLOSE_ET = dtime(14, 30)
ROLL_UNC = _envf("IMM_HIT_ROLL_UNC", 0.20)      # the band takes the step x (1 -+ this) too
ROLL_REFRESH_SECS = 1800
ROLL_RETRY_SECS = 300
ROLL_MAX_AGE_H = _envf("IMM_HIT_ROLL_MAX_AGE_H", 100.0)     # a long weekend
ROLL_MAX_STEP = 0.15                            # a wider contract gap is a broken read
ROLL_HOLIDAYS = frozenset(date.fromisoformat(d) for d in (
    "2027-01-01 2027-04-02 2027-07-05 2027-09-06 2028-01-03").split())
ROLL_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}.NYM?range=1mo&interval=1h"  # range=5d came back empty on 2027-01-01
_MONTH_CODE = "FGHJKMNQUVXZ"
SERIES_RE = re.compile(r"KX[A-Z0-9]*HIT|KX(?:WTI|BRENT)(?:HIGHM|LOWM)|KXBRENTMON")
IMPLIED_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{}_History.csv"

META_REFRESH_SECS = 600
VOL_REFRESH_SECS = 1800
IMPLIED_REFRESH_SECS = 6 * 3600
IMPLIED_RETRY_SECS = 600
IMPLIED_MAX_AGE_D = 4
PROFILE_REFRESH_SECS = 1800
EXTREME_REFRESH_SECS = 120
ANCHOR_RETRY_SECS = 60            # after a quarter hour's print is due and missing
ANCHOR_SETTLE_SECS = 30           # a quarter hour's market settles ~20 s after its close
BASIS_N = int(_envf("IMM_HIT_BASIS_N", 8))           # prints in the basis median
BASIS_MAX_AGE_H = _envf("IMM_HIT_BASIS_MAX_AGE_H", 80.0)   # a weekend's gap and a bit
# THE VOL, CALIBRATED 12/15 (scratchpad calib.py / calib2.py / calib3.py) on 2008-2026 daily
# futures (Yahoo GC=F / SI=F / CL=F / BZ=F, touch = the daily high / low) against Cboe's GVZ /
# VXSLV / OVX: every 5th day a start, horizons 10-147 trading days, prices 3-25% away both
# ways (44-61k cases an asset). One-touch Brier, lower better (realized = 0.6 EWMA + 0.4 the
# 90-day sd):
#                           gold     silver   WTI      Brent
#   realized x1, flat       0.1322   0.1680   0.1702   0.1705
#   implied x1, flat        0.1323   0.1676   0.1687   0.1715
#   implied x0.8, tau 126   0.1304   0.1636   0.1673   0.1675   <- the setting (each asset's
#                                                                  best within 0.0004)
# "tau 126": the variance reverts toward the trailing 3-year daily sd with a 126-trading-day
# time constant (hit_math.horizon_var). Implied beat realized for all four, in both halves of
# the sample. In the zone these markets sit in (up-touches 7-20% away, 10+ days) the setting
# predicted 29.3% / 35.8% / 34.6% for silver / WTI / Brent against 29.8% / 37.3% / 34.8%
# touched; gold 12.7% against 20.7% -- its 2008-2026 climb, which the drift takes (below).
VOL_SRC = os.environ.get("IMM_HIT_VOL_SRC", "implied").strip().lower()
IMPLIED_K = _envf("IMM_HIT_IMPLIED_K", 0.8)
REALIZED_K = _envf("IMM_HIT_REALIZED_K", 0.9)
TAU_DAYS = _envf("IMM_HIT_TAU_DAYS", 126.0)
# the trailing 3-year daily sd of each feed's futures as of 2026-12-14 (Yahoo continuous;
# the calibration's long run). A slow number: re-measure it a quarter on.
LONG_RUN = {"GOLD": _envf("IMM_HIT_LR_GOLD", 0.01415), "SILVER": _envf("IMM_HIT_LR_SILVER", 0.03016),
            "WTI": _envf("IMM_HIT_LR_WTI", 0.0263), "BRENT": _envf("IMM_HIT_LR_BRENT", 0.02546)}
# THE DRIFT, a year in price (0 = the martingale). Gold +4%: the backtest's Brier 0.1304 ->
# 0.1266 (late half 0.1388 -> 0.1314, early half even), and the size of gold's carry on the
# 12/14 futures curve (Feb -> Dec 2027 +4.7% a year). Silver, WTI, Brent 0: a 2-8% drift
# scored no better (silver 0.1636 -> 0.1637-0.1652). The oil curve's backwardation (WTI Jan
# 77.39 -> Jul 73.24 on 12/14) is NOT in the fair: driftless oil calibrated unbiased
# (up-touches 43.7% vs 45.1%, down 47.3% vs 46.3%).
DRIFT_ANNUAL = {k: _envf(f"IMM_HIT_DRIFT_{k}", 0.04 if k == "GOLD" else 0.0) for k in KEYS}
# a touch market's band takes the vol x (1 -+ VOL_UNC) too: the calibration's best multiplier
# ran 0.75-0.9 across assets and eras
VOL_UNC = _envf("IMM_HIT_VOL_UNC", 0.10)
SHOCK_SD = _envf("IMM_HIT_SHOCK_SD", 2.0)
SHOCK_MIN = _envf("IMM_HIT_SHOCK_MIN", 3.0)
EDGE_C = _envf("IMM_HIT_EDGE_C", 1.0)
# NO PAD A YEAR OUT (Jack 2026-11-21: "Anything more than 1 year out doesn't need 2c edge pads,
# since it's not really knowable"; apply it to any new fair gate): a market whose close is over
# FAR_DAYS away rests at the band's own edges (the races to Dec 30, 2027 until Dec 31, 2026);
# the band, the stand-asides and the tail rule stay. 0 = off.
FAR_DAYS = _envf("IMM_HIT_FAR_DAYS", 365.0)
NEAR_SIGMA = _envf("IMM_HIT_NEAR_SIGMA", 0.35)
# a point-in-time market (`term`) has no barrier to cross: the spot sitting on its strike is
# just a coin flip until the last days, when a small move decides it. NEAR_SIGMA stands it
# aside only inside this many trading days of its minute.
TERM_NEAR_DAYS = _envf("IMM_HIT_TERM_NEAR_DAYS", 3.0)
TOUCH_TOL_PCT = _envf("IMM_HIT_TOUCH_TOL_PCT", 0.15)
TOUCH_LOOKBACK_H = _envf("IMM_HIT_TOUCH_LOOKBACK_H", 30.0)
# THE MONTHLIES' WHOLE WINDOW. Kalshi does NOT close a touched monthly early: of December
# 2026's eleven touched WTI / Brent strikes ten stayed open to the month's last minute, 230 to
# 530 h after the touch (MEASURED), worth 100c all that time. TOUCH_LOOKBACK_H alone would
# have priced them as untouched from the next day on. So a monthly touch strike is checked
# against the index's extremes since its window opened: Kalshi's own 15-minute prints, and the
# perp's 15m candle highs / lows scaled by the print at that candle's own close (the perp and
# the index roll on different days). Read whole every WINDOW_REFRESH_SECS; none yet, or one
# older than the recent check reaches back, and the strike is not quoted.
WINDOW_REFRESH_SECS = 3600
WINDOW_RETRY_SECS = 120
EARLY_CLOSE_SECS = 3600
DECIDED_P = 0.97
TAIL_FAIR_C = _envf("IMM_HIT_TAIL_FAIR_C", 15.0)
TAIL_ASK_MULT = _envf("IMM_HIT_TAIL_ASK_MULT", 2.0)
JUMP_SD = _envf("IMM_HIT_JUMP_SD", 0.35)
JUMP_WINDOW_SECS = 300
JUMP_HOLD_SECS = 300
MIN_CLOSES = 40
PROFILE_MIN_N = 20

# US data at 08:30 ET (every feed's largest quarter hour, measured), the EIA petroleum
# report Wednesdays 10:30 ET (oil only), FOMC statements 14:00 ET (2027: the Fed's calendar
# page read 2027-01-01, last updated 2026-12-30; its last meeting is November 16-17).
DATA_WINDOW = (dtime(8, 25), dtime(8, 45))
EIA_WINDOW = (dtime(10, 25), dtime(10, 45))
FOMC_WINDOW = (dtime(13, 55), dtime(14, 45))
FOMC_DAYS = frozenset(date.fromisoformat(d) for d in (
    "2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 "
    "2026-12-09 "
    "2027-01-27 2027-03-17 2027-04-28 2027-06-09 2027-07-28 2027-09-15 2027-10-27 "
    "2027-11-17").split())
OIL_KEYS = frozenset(("WTI", "BRENT"))


# ---------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------

_FEED_RE = re.compile(r"((?:Metal|Commodities)\.Index\.[A-Z0-9]+/USD)")
_RACE_RE = re.compile(r"hits?\s+\$([\d,]+(?:\.\d+)?)\s+before\s+\$([\d,]+(?:\.\d+)?)", re.I)
_TOUCH_RE = re.compile(r"\bis\s+(at least|at or above|at most|at or below)\s+\$([\d,]+(?:\.\d+)?)", re.I)
_UNTIL_RE = re.compile(r"\buntil\s+([A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+\d{4})\s+at\s+(\d{1,2}:\d{2}\s*[AP]M)\s+E[SD]?T",
                       re.I)
_BEFORE_RE = re.compile(r"\bbefore\s+([A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+\d{4})\s+at\s+(\d{1,2}:\d{2}\s*[AP]M)\s+E[SD]?T",
                        re.I)
# the oil monthlies: "is strictly above $82 per Bbl after 12:10 AM ET on Jan 1, 2027 and before
# 12 AM ET on Feb 1, 2027" / "candlestick for brent crude oil on January 29, 2027 at 5:00 PM EST
# is above 69.99 USD/Bbl"
_STRICT_RE = re.compile(r"\bis\s+strictly\s+(above|below)\s+\$([\d,]+(?:\.\d+)?)\s+per\s+Bbl"
                        r"\s+after\s+(\d{1,2}(?::\d{2})?\s*[AP]M)\s+E[SD]?T\s+on\s+([A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+\d{4})"
                        r"\s+and\s+before\s+(\d{1,2}(?::\d{2})?\s*[AP]M)\s+E[SD]?T\s+on\s+([A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+\d{4})",
                        re.I)
_TERM_RE = re.compile(r"close price of the 1-minute candlestick for .{1,40}? on\s+([A-Z][a-z]{2,8}\.?\s+\d{1,2},\s+\d{4})"
                      r"\s+at\s+(\d{1,2}(?::\d{2})?\s*[AP]M)\s+E[SD]?T\s+is\s+(above|below)\s+\$?([\d,]+(?:\.\d+)?)\s+USD/Bbl",
                      re.I)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def _et_time(d: str, t: str) -> Optional[datetime]:
    d = d.replace(".", "")
    t = t.strip()
    if ":" not in t:                                      # "12 AM" -> "12:00 AM"
        t = re.sub(r"^(\d{1,2})", r"\1:00", t)
    for fmt in ("%b %d, %Y %I:%M %p", "%B %d, %Y %I:%M %p"):
        try:
            return datetime.strptime(f"{d} {t.upper().replace(' ', '')[:-2]} {t.upper()[-2:]}",
                                     fmt).replace(tzinfo=ET)
        except ValueError:
            continue
    return None


def parse_market(m: dict) -> dict:
    """{shape, feed, ...} for a hit-family market from its rules, or {"err": why}.
    race:  lo, hi, yes ("lower" | "upper"), deadline
    touch: level, dir ("up" | "down"), deadline, start (the oil monthlies' window)
    term:  level, dir, deadline (the minute it settles on)"""
    rp = str(m.get("rules_primary") or "")
    rs = str(m.get("rules_secondary") or "")
    text = rp + "\n" + rs
    fm = _FEED_RE.search(text)
    feed = fm.group(1) if fm else SERIES_FEED.get(str(m.get("ticker") or "").split("-")[0])
    if not feed:
        return {"err": "no Pyth feed named in the rules"}
    if feed not in FEEDS:
        return {"err": f"feed {feed} is not one this module prices"}
    pm = _TERM_RE.search(rp)
    if pm:
        dl, lvl = _et_time(pm.group(1), pm.group(2)), _num(pm.group(4))
        up = pm.group(3).lower() == "above"
        if dl is None or lvl <= 0:
            return {"err": "settlement minute / level not read"}
        if str(m.get("strike_type") or "").lower() not in ("", "greater" if up else "less"):
            return {"err": f"strike type {m.get('strike_type')} against rules that say {pm.group(3)}"}
        return {"shape": "term", "feed": FEEDS[feed]["key"], "level": lvl,
                "dir": "up" if up else "down", "deadline": dl.timestamp()}
    if "one-minute" not in text.lower():
        return {"err": "rules do not settle on one-minute closes"}
    rm = _RACE_RE.search(rp)
    if rm:
        a, b = _num(rm.group(1)), _num(rm.group(2))
        if a <= 0 or b <= 0 or a == b:
            return {"err": f"race prices {a} / {b}"}
        um = _UNTIL_RE.search(rp)
        dl = _et_time(*um.groups()) if um else None
        if dl is None:
            return {"err": "race deadline not read"}
        # YES = "$A first"; the No side takes "$B first or neither"
        if not re.search(r"If\s+\$" + re.escape(rm.group(1)) + r"\s+is hit first,\s+the market resolves to Yes",
                         rs, re.I):
            return {"err": "race YES side not read"}
        if not re.search(r"neither is hit,?\s+it resolves to No", rs, re.I):
            return {"err": "race 'neither' rule not read"}
        hours = bool(re.search(r"within scheduled .{0,60}?(?:trading hours|hours)", rs, re.I))
        return {"shape": "race", "feed": FEEDS[feed]["key"], "lo": min(a, b), "hi": max(a, b),
                "yes": "lower" if a < b else "upper", "deadline": dl.timestamp(),
                "exchange_hours": hours}
    sm = _STRICT_RE.search(rp)
    if sm:
        lvl = _num(sm.group(2))
        st, dl = _et_time(sm.group(4), sm.group(3)), _et_time(sm.group(6), sm.group(5))
        if st is None or dl is None or dl <= st or lvl <= 0:
            return {"err": "touch window / level not read"}
        if "one-minute closing price" not in rp.lower() or \
                "uses the close of each one-minute candlestick" not in rs.lower():
            return {"err": "touch rules do not settle on candle closes alone"}
        return {"shape": "touch", "feed": FEEDS[feed]["key"], "level": lvl,
                "dir": "up" if sm.group(1).lower() == "above" else "down",
                "deadline": dl.timestamp(), "start": st.timestamp()}
    tm = _TOUCH_RE.search(rp)
    if tm:
        kind, lvl = tm.group(1).lower(), _num(tm.group(2))
        bm = _BEFORE_RE.search(rp)
        dl = _et_time(*bm.groups()) if bm else None
        if dl is None or lvl <= 0:
            return {"err": "touch deadline / level not read"}
        if "intraminute" not in text.lower() and "within a minute does not count" not in text.lower():
            return {"err": "touch rules do not exclude intraminute prices"}
        return {"shape": "touch", "feed": FEEDS[feed]["key"], "level": lvl,
                "dir": "up" if kind in ("at least", "at or above") else "down",
                "deadline": dl.timestamp()}
    return {"err": "neither a race nor a touch shape"}


# ---------------------------------------------------------------------------
# calendar / windows
# ---------------------------------------------------------------------------

def trading_days(now: datetime, end: datetime) -> float:
    """Weekday time between now and end, in days (Saturday and Sunday ET count 0: the
    daily vol is measured close to close, the weekend's move inside Monday's)."""
    if end <= now:
        return 0.0
    a, b = now.astimezone(ET), end.astimezone(ET)
    total = 0.0
    d = a.date()
    while True:
        day0 = datetime.combine(d, dtime(0, 0), ET)
        day1 = day0 + timedelta(days=1)
        if d.weekday() < 5:
            s, e = max(a, day0), min(b, day1)
            if e > s:
                total += (e - s).total_seconds() / 86400.0
        if day1 >= b:
            break
        d += timedelta(days=1)
        if (d - a.date()).days > 3000:
            break
    return total


def release_window(t: datetime, key: str) -> Optional[str]:
    """The stand-aside window `t` falls in for feed `key`, or None."""
    e = t.astimezone(ET)
    if e.weekday() >= 5:
        return None
    tt = e.time()
    if DATA_WINDOW[0] <= tt < DATA_WINDOW[1]:
        return f"US data window {DATA_WINDOW[0]:%H:%M}-{DATA_WINDOW[1]:%H:%M} ET"
    if key in OIL_KEYS and e.weekday() == 2 and EIA_WINDOW[0] <= tt < EIA_WINDOW[1]:
        return f"EIA petroleum report {EIA_WINDOW[0]:%H:%M}-{EIA_WINDOW[1]:%H:%M} ET"
    if e.date() in FOMC_DAYS and FOMC_WINDOW[0] <= tt < FOMC_WINDOW[1]:
        return f"FOMC window {FOMC_WINDOW[0]:%H:%M}-{FOMC_WINDOW[1]:%H:%M} ET"
    return None


def hour_block(t: datetime) -> str:
    e = t.astimezone(ET)
    if e.weekday() == 5 or (e.weekday() == 6 and e.hour < 18) or (e.weekday() == 4 and e.hour >= 17):
        return "weekend"
    return f"h{e.hour:02d}"


def sd15_profile(rows: List[dict]) -> Dict[str, dict]:
    """{block: {sd15, n}} from 15m candles: the sd of the 15-minute close-to-close log moves
    by ET hour (weekend one block) -- MEASURED, the last ~30 days."""
    rows = sorted(rows, key=lambda r: int(r["t"]))
    acc: Dict[str, List[float]] = {}
    for p, r in zip(rows, rows[1:]):
        try:
            if int(r["t"]) - int(p["t"]) != 900000:
                continue
            x = math.log(float(r["c"]) / float(p["c"]))
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        b = hour_block(datetime.fromtimestamp(int(r["t"]) / 1000.0 + 900, timezone.utc))
        acc.setdefault(b, []).append(x * x)
    return {b: {"sd15": math.sqrt(sum(v) / len(v)), "n": len(v)}
            for b, v in acc.items() if len(v) >= PROFILE_MIN_N}


# ---------------------------------------------------------------------------
# the index's roll
# ---------------------------------------------------------------------------

def roll_closes(y: int, mo: int) -> List[datetime]:
    """The instants a fifth of the index rolls in month (y, mo): the closes of ROLL_BD."""
    out, n, d = [], 0, date(y, mo, 1)
    while n < ROLL_BD[-1]:
        if d.weekday() < 5 and d not in ROLL_HOLIDAYS:
            n += 1
            if n in ROLL_BD:
                out.append(datetime.combine(d, ROLL_CLOSE_ET, ET))
        d += timedelta(days=1)
    return out


def roll_contracts(k: str, y: int, mo: int) -> Tuple[str, str]:
    """(the contract the index holds before month (y, mo)'s roll, the one after it)."""
    def sym(ahead: int) -> str:
        i = y * 12 + mo - 1 + ahead
        return f"{ROLL[k]['root']}{_MONTH_CODE[i % 12]}{i // 12 % 100:02d}"
    return sym(ROLL[k]["front"]), sym(ROLL[k]["front"] + 1)


def roll_ahead(k: str, now: datetime, end: datetime) -> Optional[dict]:
    """What is left of the one roll between now and `end`: {cur, next, done (the share already
    in `next`), mid (the middle of the closes still to come)}; None with none ahead. A horizon
    holding more than one roll raises: nothing here prices that."""
    if k not in ROLL or end <= now:
        return None
    e0, e1 = now.astimezone(ET), end.astimezone(ET)
    left, y, mo = [], e0.year, e0.month
    while (y, mo) <= (e1.year, e1.month):
        cl = roll_closes(y, mo)
        todo = [c for c in cl if now < c < end]
        if todo:
            left.append((y, mo, cl, todo))
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    if not left:
        return None
    if len(left) > 1:
        raise ValueError("more than one contract roll before the deadline")
    y, mo, cl, todo = left[0]
    cur, nxt = roll_contracts(k, y, mo)
    mid = todo[0] + (todo[-1] - todo[0]) / 2
    return {"cur": cur, "next": nxt, "done": sum(1 for c in cl if c <= now) / len(cl),
            "to": (sum(1 for c in cl if c < end)) / len(cl), "mid": mid}


def parse_yahoo_closes(text: str) -> Dict[int, float]:
    r = (json.loads(text).get("chart") or {}).get("result") or []
    if not r:
        raise ValueError("no chart")
    cl = r[0]["indicators"]["quote"][0].get("close") or []
    return {int(t): float(c) for t, c in zip(r[0].get("timestamp") or [], cl) if c}


def roll_step(ra: dict, cur_px: float, next_px: float) -> float:
    """log(where the index stands once the closes before the deadline have rolled / where it
    stands now), both contracts unchanged."""
    def ix(w: float) -> float:
        return (1.0 - w) * cur_px + w * next_px
    return math.log(ix(ra["to"]) / ix(ra["done"]))


# ---------------------------------------------------------------------------
# vol
# ---------------------------------------------------------------------------

def ewma_sd(rets: List[float], lam: float = 0.94) -> float:
    v = rets[0] ** 2
    for r in rets[1:]:
        v = lam * v + (1 - lam) * r * r
    return math.sqrt(v)


def realized_from_hourly(rows: List[dict]) -> dict:
    """{sigma, n, last_day}: daily vol from the perp's 1h candles, weekday closes at the
    16:00 ET candle's open (the hour before Pyth's daily close): 0.6 EWMA(0.94) + 0.4 the
    90-day sd."""
    closes: Dict[date, float] = {}
    for r in rows:
        t = datetime.fromtimestamp(int(r["t"]) / 1000.0, timezone.utc).astimezone(ET)
        if t.weekday() < 5 and t.hour == 16:
            closes[t.date()] = float(r["o"])
    days = sorted(closes)
    rets = [math.log(closes[days[i]] / closes[days[i - 1]]) for i in range(1, len(days))
            if closes[days[i]] > 0 and closes[days[i - 1]] > 0]
    if len(rets) < MIN_CLOSES:
        raise ValueError(f"only {len(rets)} weekday closes")
    tail = rets[-90:]
    sd = statistics.stdev(tail)
    return {"sigma": 0.6 * ewma_sd(rets) + 0.4 * sd, "n": len(rets), "last_day": days[-1].isoformat()}


def parse_cboe_close(text: str) -> Tuple[date, float]:
    rows = [r for r in text.strip().splitlines() if r and r[0].isdigit()]
    if not rows:
        raise ValueError("no data rows")
    f = rows[-1].split(",")
    d = datetime.strptime(f[0], "%m/%d/%Y").date()
    v = float(f[-1])
    if not (3.0 <= v <= 300.0):
        raise ValueError(f"implausible close {v}")
    return d, v


# ---------------------------------------------------------------------------
# pricing
# ---------------------------------------------------------------------------

def fair(spec: dict, spot: float, sig_d: float, lr_d: Optional[float], days: float,
         drift_annual: float = 0.0, roll: Optional[Tuple[float, float]] = None) -> float:
    """YES probability of one parsed market at `spot` with `days` trading days left. `roll`
    (touch / term): (the trading days until the index's roll, its log step)."""
    V = horizon_var(sig_d, lr_d, days, TAU_DAYS)
    m = drift_annual * days / 252.0 - V / 2.0
    if spec["shape"] == "race":
        lo, hi = spec["lo"], spec["hi"]
        if spot <= lo:
            p_low = 1.0
        elif spot >= hi:
            p_low = 0.0
        else:
            p_low = race_first(math.log(spot / lo), math.log(hi / spot), V, m)
        if spec["yes"] == "lower":
            return p_low
        if spot <= lo or spot >= hi:
            return 1.0 - p_low
        return race_first(math.log(hi / spot), math.log(spot / lo), V, -m)   # upper first
    lvl = spec["level"]
    if spec["shape"] == "term":
        if V <= 0.0:
            return float((spot > lvl) if spec["dir"] == "up" else (spot < lvl))
        above = ncdf((math.log(spot / lvl) + m + (roll[1] if roll else 0.0)) / math.sqrt(V))
        return above if spec["dir"] == "up" else 1.0 - above
    if roll and roll[1]:
        # the roll as one step at the middle of its days (five fifths, ROLL_BD)
        V1 = min(V, horizon_var(sig_d, lr_d, min(roll[0], days), TAU_DAYS))
        mu = m / V if V > 0 else 0.0
        if spec["dir"] == "up":
            return one_touch_step(math.log(lvl / spot), V1, mu * V1, roll[1], V - V1, mu * (V - V1))
        return one_touch_step(math.log(spot / lvl), V1, -mu * V1, -roll[1], V - V1, -mu * (V - V1))
    if spec["dir"] == "up":
        return one_touch(math.log(lvl / spot), V, m)
    return one_touch(math.log(spot / lvl), V, -m)


def limits(p: float, p_lo: float, p_hi: float, edge_c: Optional[float] = None) -> Tuple[int, int]:
    """(bid_max, ask_min) in YES cents, `edge_c` (default EDGE_C) outside the band."""
    e = EDGE_C if edge_c is None else edge_c
    bid_max = int(math.floor(100.0 * p_lo - e + 1e-9))
    ask_min = int(math.ceil(100.0 * p_hi + e - 1e-9))
    if 100.0 * p < TAIL_FAIR_C:
        ask_min = max(ask_min, int(math.ceil(TAIL_ASK_MULT * 100.0 * p - 1e-9)))
    return max(0, min(99, bid_max)), max(1, min(100, ask_min))


def window_extremes(prints: Dict[float, float], candles: List[Tuple[float, float, float, float]],
                    start: float) -> Optional[Tuple[float, float]]:
    """(high, low) of the index since `start`: its quarter-hour prints {ts: value}, and the
    perp's 15m candles (open ts, high, low, close) each scaled by the print at its close, or
    the nearest print before it (the first one after it, for the window's first candles)."""
    hi = lo = None
    ps = sorted((t, v) for t, v in prints.items() if t > start)
    for _t, v in ps:
        hi, lo = max(hi or v, v), min(lo or v, v)
    ratio = None
    rows = sorted(c for c in candles if c[0] + 900 > start)
    by = {c[0] + 900: c[3] for c in rows}
    for t, v in ps:                                        # the first scale to hand
        if by.get(t):
            ratio = v / by[t]
            break
    if ratio is None:
        return None
    for t0, h, l_, c in rows:
        v = prints.get(t0 + 900)
        if v and c:
            ratio = v / c
        hi, lo = max(hi or h * ratio, h * ratio), min(lo or l_ * ratio, l_ * ratio)
    return hi, lo


def prices_of(spec: dict) -> List[float]:
    return [spec["lo"], spec["hi"]] if spec["shape"] == "race" else [spec["level"]]


# ---------------------------------------------------------------------------
# feeds
# ---------------------------------------------------------------------------

def _post(body: dict, timeout: float = 10.0):
    req = urllib.request.Request(HL_URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "hit_fair"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _get_text(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "hit_fair"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_mids(post: Callable) -> Dict[str, float]:
    """{feed key: perp mid} from one metaAndAssetCtxs call (dex xyz)."""
    meta, ctx = post({"type": "metaAndAssetCtxs", "dex": "xyz"})
    mids = {u["name"]: float(c.get("midPx") or c.get("markPx") or 0) for u, c in zip(meta["universe"], ctx)}
    return {k: mids[v["coin"]] for k, v in KEYS.items() if mids.get(v["coin"], 0) > 0}


def fetch_candles(post: Callable, coin: str, interval: str, start_s: float, end_s: float) -> List[dict]:
    return post({"type": "candleSnapshot", "req": {"coin": coin, "interval": interval,
                                                  "startTime": int(start_s * 1000),
                                                  "endTime": int(end_s * 1000)}}, timeout=20.0) or []


def _ts(s) -> Optional[float]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# the refresher's state
# ---------------------------------------------------------------------------

class HitWatch:
    """Market lists every META_REFRESH_SECS, the Pyth prints each quarter hour (+ the perp
    at their minute -> the basis), vol every VOL_REFRESH_SECS, the perps every refresh();
    `snap` is what the gate reads:
      {"checked_ts", "feeds": {key: {spot, spot_ts, perp, basis, print, print_ts, sigma_d,
                                     vol_src, sd15, block, hold_until, err}},
       "markets": {ticker: {series, feed, shape, p, p_lo, p_hi, bid_max, ask_min, spot,
                            spot_ts, why, ...} or {series, err}}, "errors", "model"}"""

    def __init__(self, get_json: Optional[Callable[[str, dict], dict]],
                 series: Callable[[], Iterable[str]] = lambda: DEFAULT_SERIES,
                 post: Optional[Callable] = None,
                 get_text: Optional[Callable[[str], str]] = None):
        self.get_json = get_json
        self.series_fn = series
        self.post = post or _post
        self.get_text = get_text or _get_text
        self.meta_at = 0.0
        self.vol_at = 0.0
        self.prof_at = 0.0
        self.ext_at = 0.0
        self.implied_at = 0.0
        self.markets: List[dict] = []
        self.listed: List[str] = []
        self.specs: Dict[str, dict] = {}
        self.prints: Dict[str, List[Tuple[float, float, Optional[float]]]] = {}  # (ts, pyth, perp)
        self.anchor_at: Dict[str, float] = {}
        self.anchor_err: Dict[str, str] = {}
        self.vol: Dict[str, dict] = {}
        self.vol_err: Dict[str, str] = {}
        self.implied: Dict[str, dict] = {}
        self.implied_err: Dict[str, str] = {}
        self.profile: Dict[str, Dict[str, dict]] = {}
        self.ext: Dict[str, List[Tuple[float, float, float]]] = {}
        self.mid: Dict[str, dict] = {}
        self.hist: Dict[str, Deque[Tuple[float, float]]] = {}
        self.hold_until: Dict[str, float] = {}
        self.win: Dict[Tuple[str, float], dict] = {}    # (feed, window start) -> {hi, lo, ts}
        self.win_at: Dict[Tuple[str, float], float] = {}
        self.win_err: Dict[Tuple[str, float], str] = {}
        self.contracts: Dict[str, dict] = {}            # "BZH27 BZJ27" -> {cur, next, ts}
        self.contracts_at: Dict[str, float] = {}
        self.contracts_err: Dict[str, str] = {}
        self.snap: Optional[dict] = None

    # -- reads -------------------------------------------------------------
    def _get(self):
        if self.get_json is not None:
            return self.get_json
        from kalshi_reads import kalshi_get
        return kalshi_get

    def _series(self) -> List[str]:
        return sorted({str(s).upper() for s in self.series_fn() if SERIES_RE.fullmatch(str(s).upper())})

    def _list_markets(self) -> List[dict]:
        get = self._get()
        out: List[dict] = []
        for s in self._series():
            cursor = None
            for _ in range(20):
                params = {"series_ticker": s, "status": "open", "limit": 1000}
                if cursor:
                    params["cursor"] = cursor
                body = get("/markets", params) or {}
                out += [m for m in body.get("markets") or [] if isinstance(m, dict)]
                cursor = body.get("cursor")
                if not cursor:
                    break
        return out

    def _read_anchor(self, k: str, now_ts: float) -> None:
        """The newest settled quarter hours of feed k's 15-minute series (exact Pyth closes),
        each with the perp's close at its minute. With none in 6 h and none kept (a restart
        on a weekend or a holiday: on 2027-01-01 gold's last print was 16 h old and every gold
        and silver market read "no settled print"), the last ones inside BASIS_MAX_AGE_H."""
        get = self._get()
        got: Dict[float, float] = {}
        for back_h in (6.0, BASIS_MAX_AGE_H):
            body = get("/markets", {"series_ticker": KEYS[k]["anchor"], "status": "settled",
                                    "min_close_ts": int(now_ts - back_h * 3600),
                                    "limit": 100 if back_h <= 6.0 else 1000}) or {}
            for m in body.get("markets") or []:
                try:
                    v = float(m.get("expiration_value"))
                except (TypeError, ValueError):
                    continue
                t = _ts(m.get("close_time"))
                if t and v > 0:
                    got[t] = v
            if got or self.prints.get(k):
                break
        if not got:
            if not self.prints.get(k):
                raise ValueError(f"no settled 15-minute print in {BASIS_MAX_AGE_H:g} h")
            return
        have = {t: (t, v, pp) for t, v, pp in self.prints.get(k, [])}
        new = sorted(t for t in got if t not in have)[-BASIS_N:]
        if new:
            rows = fetch_candles(self.post, KEYS[k]["coin"], "1m", min(new) - 180, max(new) + 60)
            by = {int(r["t"]) // 1000: float(r["c"]) for r in rows if r.get("c")}
            for t in new:
                have[t] = (t, got[t], by.get(int(t) - 60))      # the minute ENDING at t
        self.prints[k] = sorted(have.values())[-4 * BASIS_N:]

    def _window(self, k: str, start: float, now_ts: float) -> dict:
        """The index's {hi, lo, ts} since `start` (window_extremes), re-read every
        WINDOW_REFRESH_SECS. Raises with none, or one the recent check no longer overlaps."""
        key = (k, start)
        have = self.win.get(key)
        wait = WINDOW_REFRESH_SECS if have and key not in self.win_err else WINDOW_RETRY_SECS
        if now_ts - self.win_at.get(key, 0.0) >= wait:
            self.win_at[key] = now_ts
            try:
                get, prints, cursor = self._get(), {}, None
                for _ in range(8):
                    q = {"series_ticker": KEYS[k]["anchor"], "status": "settled",
                         "min_close_ts": int(start), "limit": 1000}
                    if cursor:
                        q["cursor"] = cursor
                    body = get("/markets", q) or {}
                    for m in body.get("markets") or []:
                        t = _ts(m.get("close_time"))
                        try:
                            v = float(m.get("expiration_value"))
                        except (TypeError, ValueError):
                            continue
                        if t and v > 0:
                            prints[t] = v
                    cursor = body.get("cursor")
                    if not cursor:
                        break
                rows = fetch_candles(self.post, KEYS[k]["coin"], "15m", start - 900, now_ts)
                ex = window_extremes(prints, [(int(r["t"]) / 1000.0, float(r["h"]), float(r["l"]),
                                               float(r["c"])) for r in rows], start)
                if ex is None:
                    raise ValueError("no print and candle share a quarter hour")
                if int(rows[0]["t"]) / 1000.0 > start + 3600:
                    raise ValueError("the perp's candles do not reach the window's start")
                have = self.win[key] = {"hi": ex[0], "lo": ex[1], "ts": now_ts}
                self.win_err.pop(key, None)
            except Exception as e:  # noqa: BLE001 -- keep the last read; it ages out
                self.win_err[key] = f"{k} window: {type(e).__name__}: {str(e)[:80]}"
        if not have:
            raise ValueError(f"the window's high / low not read ({self.win_err.get(key)})")
        if now_ts - have["ts"] > (TOUCH_LOOKBACK_H - 2.0) * 3600:
            raise ValueError("the window's high / low is too old")
        return have

    def basis(self, k: str) -> Optional[Tuple[float, float, float]]:
        """(basis, newest print ts, newest print value): median Pyth / perp of the last
        BASIS_N prints with a perp close, or None."""
        pr = [(t, v, pp) for t, v, pp in self.prints.get(k, []) if pp]
        if not pr:
            return None
        last = pr[-BASIS_N:]
        return statistics.median(v / pp for _t, v, pp in last), pr[-1][0], pr[-1][1]

    def _roll(self, k: str, now: datetime, dl: datetime) -> Optional[dict]:
        """roll_ahead with its step priced off the two contracts' newest shared hourly close
        ({.., step, days, cur_px, next_px}); None with no roll before `dl`. No price, or one
        over ROLL_MAX_AGE_H old, raises: the market is then not quoted (fails closed)."""
        ra = roll_ahead(k, now, dl) if ROLL_ENABLE else None
        if ra is None:
            return None
        pair, now_ts = f"{ra['cur']} {ra['next']}", now.timestamp()
        have = self.contracts.get(pair)
        wait = ROLL_REFRESH_SECS if have and pair not in self.contracts_err else ROLL_RETRY_SECS
        if now_ts - self.contracts_at.get(pair, 0.0) >= wait:
            self.contracts_at[pair] = now_ts
            try:
                a, b = (parse_yahoo_closes(self.get_text(ROLL_URL.format(s)))
                        for s in (ra["cur"], ra["next"]))
                both = sorted(set(a) & set(b))
                if not both:
                    raise ValueError("no shared hour")
                if abs(math.log(b[both[-1]] / a[both[-1]])) > ROLL_MAX_STEP:
                    raise ValueError(f"{a[both[-1]]} and {b[both[-1]]} are too far apart")
                have = self.contracts[pair] = {"cur": a[both[-1]], "next": b[both[-1]], "ts": both[-1]}
                self.contracts_err.pop(pair, None)
            except Exception as e:  # noqa: BLE001 -- keep the last prices; they age out
                self.contracts_err[pair] = f"{pair}: {type(e).__name__}: {str(e)[:80]}"
        if not have:
            raise ValueError(f"no futures prices for the index's roll ({self.contracts_err.get(pair)})")
        if now_ts - have["ts"] > ROLL_MAX_AGE_H * 3600:
            raise ValueError(f"futures prices for the index's roll are {(now_ts - have['ts']) / 3600:.0f} h old")
        return dict(ra, step=roll_step(ra, have["cur"], have["next"]), days=trading_days(now, ra["mid"]),
                    cur_px=have["cur"], next_px=have["next"])

    def _jump(self, k: str, now_ts: float, px: float) -> None:
        h = self.hist.setdefault(k, deque())
        h.append((now_ts, px))
        while h and now_ts - h[0][0] > JUMP_WINDOW_SECS:
            h.popleft()
        sig = self._sigma(k, datetime.fromtimestamp(now_ts, timezone.utc))[0]
        if not sig:
            return
        lo, hi = min(x for _t, x in h), max(x for _t, x in h)
        if lo > 0 and (px / lo - 1.0 > JUMP_SD * sig or 1.0 - px / hi > JUMP_SD * sig):
            self.hold_until[k] = now_ts + JUMP_HOLD_SECS

    def _sigma(self, k: str, now: datetime) -> Tuple[Optional[float], str]:
        """(daily sigma priced on, its source): Cboe's implied x IMPLIED_K (VOL_SRC implied,
        a read no older than IMPLIED_MAX_AGE_D), else the perp's realized x REALIZED_K."""
        if VOL_SRC == "implied":
            im = self.implied.get(KEYS[k]["implied"])
            if im:
                age = (now.astimezone(ET).date() - date.fromisoformat(im["date"])).days
                if age <= IMPLIED_MAX_AGE_D:
                    return (IMPLIED_K * im["close"] / 100.0 / math.sqrt(252.0),
                            f"implied {KEYS[k]['implied']} {im['close']:.2f} ({im['date']}) x{IMPLIED_K:g}")
        v = self.vol.get(k)
        if v:
            return REALIZED_K * float(v["sigma"]), f"realized x{REALIZED_K:g}"
        return None, "no vol"

    # -- the refresh ---------------------------------------------------------
    def refresh(self, now_ts: Optional[float] = None) -> dict:
        now_ts = time.time() if now_ts is None else now_ts
        now = datetime.fromtimestamp(now_ts, timezone.utc)
        errors: List[str] = []
        ser = self._series()
        if now_ts - self.meta_at >= META_REFRESH_SECS or not self.markets or ser != self.listed:
            try:
                self.markets = self._list_markets()
                self.specs = {str(m.get("ticker")): parse_market(m) for m in self.markets}
                self.meta_at = now_ts
                self.listed = ser       # a new series name lists at once
            except Exception as e:  # noqa: BLE001 -- keep the last list
                errors.append(f"markets: {type(e).__name__}: {str(e)[:100]}")
        keys = sorted({s["feed"] for s in self.specs.values() if "feed" in s})
        # the exact prints: due once a quarter hour has settled
        for k in keys:
            last = max((t for t, _v, _p in self.prints.get(k, [])), default=0.0)
            due = (now_ts - last >= 900 + ANCHOR_SETTLE_SECS) and \
                  (now_ts - self.anchor_at.get(k, 0.0) >= ANCHOR_RETRY_SECS)
            if due or not self.prints.get(k):
                if now_ts - self.anchor_at.get(k, 0.0) < ANCHOR_RETRY_SECS and self.prints.get(k):
                    continue
                self.anchor_at[k] = now_ts
                try:
                    self._read_anchor(k, now_ts)
                    self.anchor_err.pop(k, None)
                except Exception as e:  # noqa: BLE001 -- the basis ages out
                    self.anchor_err[k] = f"pyth prints: {type(e).__name__}: {str(e)[:80]}"
        errors.extend(self.anchor_err[k] for k in keys if k in self.anchor_err)
        if now_ts - self.vol_at >= VOL_REFRESH_SECS or any(k not in self.vol for k in keys):
            for k in keys:
                try:
                    self.vol[k] = realized_from_hourly(fetch_candles(
                        self.post, KEYS[k]["coin"], "1h", now_ts - 220 * 86400, now_ts))
                    self.vol_err.pop(k, None)
                except Exception as e:  # noqa: BLE001 -- keep the last sigma
                    self.vol_err[k] = f"vol: {type(e).__name__}: {str(e)[:100]}"
            self.vol_at = now_ts
        if now_ts - self.prof_at >= PROFILE_REFRESH_SECS or any(k not in self.profile for k in keys):
            for k in keys:
                try:
                    rows = fetch_candles(self.post, KEYS[k]["coin"], "15m", now_ts - 30 * 86400, now_ts)
                    self.profile[k] = sd15_profile(rows)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{k} profile: {type(e).__name__}: {str(e)[:80]}")
            self.prof_at = now_ts
        if now_ts - self.ext_at >= EXTREME_REFRESH_SECS or any(k not in self.ext for k in keys):
            for k in keys:
                try:
                    rows = fetch_candles(self.post, KEYS[k]["coin"], "15m",
                                         now_ts - TOUCH_LOOKBACK_H * 3600 - 900, now_ts)
                    self.ext[k] = [(int(r["t"]) / 1000.0, float(r["h"]), float(r["l"])) for r in rows]
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{k} extremes: {type(e).__name__}: {str(e)[:80]}")
            self.ext_at = now_ts
        ivs = sorted({KEYS[k]["implied"] for k in keys})
        if VOL_SRC == "implied" and (now_ts - self.implied_at >= IMPLIED_REFRESH_SECS
                                     or (any(i not in self.implied for i in ivs)
                                         and now_ts - self.implied_at >= IMPLIED_RETRY_SECS)):
            for i in ivs:
                try:
                    d_, v_ = parse_cboe_close(self.get_text(IMPLIED_URL.format(i)))
                    self.implied[i] = {"date": d_.isoformat(), "close": v_}
                    self.implied_err.pop(i, None)
                except Exception as e:  # noqa: BLE001 -- keep the last read; it ages out
                    self.implied_err[i] = f"implied {i}: {type(e).__name__}: {str(e)[:80]}"
            self.implied_at = now_ts
        if VOL_SRC == "implied":
            errors.extend(self.implied_err[i] for i in ivs if i in self.implied_err)
        try:
            mids = fetch_mids(self.post)
        except Exception as e:  # noqa: BLE001 -- the reads age; the gate's TTL fails closed
            mids = {}
            errors.append(f"perps: {type(e).__name__}: {str(e)[:100]}")
        for k, px in mids.items():
            self.mid[k] = {"mid": px, "ts": now_ts}
            self._jump(k, now_ts, px)

        feeds: Dict[str, dict] = {}
        for k in keys:
            md = self.mid.get(k)
            bs = self.basis(k)
            sig, src = self._sigma(k, now)
            blk = hour_block(now)
            prof = (self.profile.get(k) or {}).get(blk)
            err = None
            if not md:
                err = "no perp price read yet"
            elif bs is None:
                err = self.anchor_err.get(k) or "no Pyth print with a perp close yet"
            elif now_ts - bs[1] > BASIS_MAX_AGE_H * 3600:
                err = f"newest Pyth print {(now_ts - bs[1]) / 3600:.0f} h old"
            elif not sig:
                err = self.vol_err.get(k) or "no vol yet"
            spot = md["mid"] * bs[0] if (md and bs) else None
            feeds[k] = {"coin": KEYS[k]["coin"], "anchor": KEYS[k]["anchor"], "perp": (md or {}).get("mid"),
                        "spot_ts": (md or {}).get("ts"), "basis": round(bs[0], 6) if bs else None,
                        "print": bs[2] if bs else None, "print_ts": bs[1] if bs else None,
                        "spot": round(spot, 4) if spot else None, "sigma_d": round(sig, 6) if sig else None,
                        "vol_src": src, "lr_d": LONG_RUN.get(k), "block": blk,
                        "sd15": round(prof["sd15"], 6) if prof else None,
                        "realized_d": round(self.vol[k]["sigma"], 6) if k in self.vol else None,
                        "hold_until": self.hold_until.get(k), "err": err,
                        "drift_annual": DRIFT_ANNUAL.get(k, 0.0)}

        mk: Dict[str, dict] = {}
        for m in self.markets:
            t = str(m.get("ticker") or "")
            s = t.split("-")[0]
            spec = self.specs.get(t) or {"err": "not parsed"}
            if "err" in spec:
                mk[t] = {"series": s, "err": spec["err"]}
                continue
            k = spec["feed"]
            fd = feeds.get(k) or {}
            if fd.get("err"):
                mk[t] = {"series": s, "feed": k, "err": fd["err"]}
                continue
            spot, sig = float(fd["spot"]), float(fd["sigma_d"])
            dl = datetime.fromtimestamp(spec["deadline"], timezone.utc)
            days = trading_days(now, dl)
            drift = DRIFT_ANNUAL.get(k, 0.0)
            sd15 = fd.get("sd15") or sig / math.sqrt(96.0)
            shock = SHOCK_SD * sd15 * math.sqrt(SHOCK_MIN / 15.0)
            lr = LONG_RUN.get(k)
            try:
                started = spec.get("start") and now_ts >= spec["start"] + 900
                win = self._window(k, spec["start"], now_ts) if started else None
                ra = self._roll(k, now, dl) if s in MONTHLY_SERIES else None
                rl = (ra["days"], ra["step"]) if ra else None
                p = fair(spec, spot, sig, lr, days, drift, rl)
                band = [fair(spec, spot * math.exp(shock), sig, lr, days, drift, rl),
                        fair(spec, spot * math.exp(-shock), sig, lr, days, drift, rl)]
                if rl:
                    for f_ in (1.0 - ROLL_UNC, 1.0 + ROLL_UNC):
                        band.append(fair(spec, spot, sig, lr, days, drift, (rl[0], rl[1] * f_)))
                if spec["shape"] in ("touch", "term"):
                    for f_ in (1.0 - VOL_UNC, 1.0 + VOL_UNC):
                        band.append(fair(spec, spot, sig * f_, lr * f_ if lr else None, days, drift, rl))
            except Exception as e:  # noqa: BLE001
                mk[t] = {"series": s, "feed": k, "err": f"price: {type(e).__name__}: {str(e)[:80]}"}
                continue
            lo_, hi_ = min(band + [p]), max(band + [p])
            ct = _ts(m.get("close_time"))
            far = FAR_DAYS > 0 and (ct or spec["deadline"]) - now_ts > FAR_DAYS * 86400.0
            bmax, amin = limits(p, lo_, hi_, 0.0 if far else EDGE_C)
            why = None
            dists = [abs(math.log(spot / x)) for x in prices_of(spec)]
            through = (spec["shape"] == "race" and not (spec["lo"] < spot < spec["hi"])) or \
                      (spec["shape"] == "touch" and ((spec["dir"] == "up" and spot >= spec["level"]) or
                                                     (spec["dir"] == "down" and spot <= spec["level"])))
            term = spec["shape"] == "term"
            if spec.get("start") and now_ts < spec["start"]:
                why = (f"its window opens {datetime.fromtimestamp(spec['start'], timezone.utc):%m/%d %H:%MZ}")
            elif ct is not None and ct < spec["deadline"] - EARLY_CLOSE_SECS:
                why = (f"closes early, {datetime.fromtimestamp(ct, timezone.utc):%m/%d %H:%MZ} "
                       f"(touched?)")
            elif through:
                why = f"{KEYS[k]['name']} {spot:,.2f} through a price"
            elif win and (win["hi"] >= spec["level"] * (1 - TOUCH_TOL_PCT / 100.0) if spec["dir"] == "up"
                          else win["lo"] <= spec["level"] * (1 + TOUCH_TOL_PCT / 100.0)):
                why = (f"{KEYS[k]['name']} reached {win['hi'] if spec['dir'] == 'up' else win['lo']:,.2f} "
                       f"in this window: {spec['level']:,.2f} is touched, or within {TOUCH_TOL_PCT:g}% of it")
            elif min(dists) <= NEAR_SIGMA * sig and not (term and days > TERM_NEAR_DAYS):
                why = (f"{KEYS[k]['name']} {spot:,.2f} within {NEAR_SIGMA:g} daily sigma "
                       f"({100 * NEAR_SIGMA * sig:.2f}%) of a price")
            elif not term:                                # a point in time has no touch to miss
                since = max(_ts(m.get("open_time")) or 0.0, now_ts - TOUCH_LOOKBACK_H * 3600.0)
                seen = [(h, l_) for t0, h, l_ in self.ext.get(k) or [] if t0 + 900 > since]
                if seen:
                    b_ = float(fd["basis"])
                    hh, ll = max(h for h, _l in seen) * b_, min(l_ for _h, l_ in seen) * b_
                    for x in prices_of(spec):
                        if (x >= spot and hh >= x * (1 - TOUCH_TOL_PCT / 100.0)) or \
                                (x <= spot and ll <= x * (1 + TOUCH_TOL_PCT / 100.0)):
                            why = (f"{KEYS[k]['name']} came within {TOUCH_TOL_PCT:g}% of {x:,.2f} "
                                   f"since the market opened (possibly touched)")
                            break
            if why is None and p > DECIDED_P:
                why = f"decided (fair {100 * p:.1f}c)"
            mk[t] = {"series": s, "feed": k, "shape": spec["shape"], "p": round(p, 5),
                     "p_lo": round(lo_, 5), "p_hi": round(hi_, 5), "bid_max": bmax, "ask_min": amin,
                     "spot": round(spot, 4), "spot_ts": fd["spot_ts"], "days": round(days, 3),
                     "dist_pct": round(100 * min(dists), 3), "why": why,
                     **({"lo": spec["lo"], "hi": spec["hi"], "yes": spec["yes"]} if spec["shape"] == "race"
                        else {"level": spec["level"], "dir": spec["dir"]}),
                     "deadline": spec["deadline"], "close_ts": ct, "far": far,
                     **({"roll": f"{ra['cur']} {ra['cur_px']:.2f} -> {ra['next']} {ra['next_px']:.2f}",
                         "roll_step_pct": round(100 * ra["step"], 3),
                         "roll_days": round(ra["days"], 2)} if ra else {})}
        errors.extend(self.contracts_err[p_] for p_ in sorted(self.contracts_err))
        errors.extend(self.win_err[p_] for p_ in sorted(self.win_err))
        self.snap = {
            "checked_ts": now_ts, "feeds": feeds, "markets": mk, "errors": errors,
            "windows": {f"{k_} since {datetime.fromtimestamp(s_, timezone.utc):%Y-%m-%d %H:%MZ}":
                        {"hi": round(v_["hi"], 4), "lo": round(v_["lo"], 4), "ts": v_["ts"]}
                        for (k_, s_), v_ in sorted(self.win.items())},
            "model": {"vol_src": VOL_SRC, "implied_k": IMPLIED_K, "realized_k": REALIZED_K,
                      "tau_days": TAU_DAYS, "long_run_d": LONG_RUN, "drift_annual": DRIFT_ANNUAL,
                      "vol_unc": VOL_UNC, "shock_sd": SHOCK_SD, "shock_min": SHOCK_MIN,
                      "edge_c": EDGE_C, "far_days": FAR_DAYS, "near_sigma": NEAR_SIGMA, "touch_tol_pct": TOUCH_TOL_PCT,
                      "term_near_days": TERM_NEAR_DAYS, "roll": ROLL_ENABLE, "roll_unc": ROLL_UNC,
                      "decided_p": DECIDED_P, "tail_fair_c": TAIL_FAIR_C,
                      "tail_ask_mult": TAIL_ASK_MULT, "jump_sd": JUMP_SD, "basis_n": BASIS_N,
                      "basis_max_age_h": BASIS_MAX_AGE_H},
        }
        return self.snap


def write_status(path: str, snap: dict) -> None:
    """The snapshot in the standard fair-file shape too ({"markets": {t: {"p", "ts"}}} beside
    the rest), so the fair scorecard logs it."""
    out = dict(snap)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, sort_keys=True, default=str)
    replace_retry(tmp, path)


if __name__ == "__main__":                               # a dry read, no orders
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    from kalshi_reads import kalshi_get
    ser_ = sys.argv[1].split(",") if len(sys.argv) > 1 else list(DEFAULT_SERIES)
    t0 = time.time()
    w = HitWatch(lambda p, q: kalshi_get(p, q), lambda: ser_)
    snap = w.refresh()
    print(f"refresh {time.time() - t0:.1f}s; errors {snap['errors']}")
    for k, v in snap["feeds"].items():
        print(k, {kk: v.get(kk) for kk in ("perp", "basis", "print", "print_ts", "spot", "sigma_d",
                                           "vol_src", "realized_d", "sd15", "block", "err")})
    t1 = time.time()
    w.refresh()
    print(f"second refresh {time.time() - t1:.2f}s")
    for t, e in sorted(snap["markets"].items()):
        if "p" in e:
            print(f"{t:44s} p {100 * e['p']:5.1f} [{100 * e['p_lo']:5.1f},{100 * e['p_hi']:5.1f}] "
                  f"limits {e['bid_max']:>2}/{e['ask_min']:<3} dist {e['dist_pct']:6.2f}% "
                  f"days {e['days']:.1f}  {e['why'] or ''}")
        else:
            print(t, e)
