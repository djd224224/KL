#!/usr/bin/env python3
"""Headline-CPI fair values for far-dated CPI markets (releases 3+ months out).

Jack 2026-12-08, on the KXECONSTATCPI batch the wave check held for him:
"build a CPI fair value and quote far-out CPI markets (3M+) like the
KXECONSTATCPI-27AUG11, KXCPI-27NOV waves that launched recently"; then, of the
first build's wave w1208-cpi: "sorry it shouldnt be using the wave skill. can
quote at normal sizes" -- the bot quotes them in its normal path, off any wave.

Two series, both settled on the BLS FIRST PRINT of the seasonally adjusted
headline CPI-U one-month change, published to one decimal:
  KXCPI-<YYMON>-T<K>            "above K%" for the month YYMON (strike_type
                                greater; settled history: KXCPI / CPI events
                                2021-2026 carry that print as expiration_value)
  KXECONSTATCPI-<YYMONDD>-E<K>  "exactly K%" for the month BEFORE the release
                                day YYMONDD (strike_type between, floor = cap
                                = K; "CPI month-over-month for Jul 2027")
The print P (one decimal) is above K iff the unrounded change X >= K + 0.05,
and equals K iff K - 0.05 <= X < K + 0.05.

MODEL (backtest 2026-12-08 on BLS CUSR0000SA0: target months 2010-01 to
2026-10, information through 3-13 months earlier, 2,102 pooled cases):
    X = MU36 + LOC + SCALE * t(DF)
  MU36: the 36-month geometric-average adjusted change through the latest
    print. The trailing averages all score alike (rmse 0.26-0.29 points at
    every horizon for 12, 24 and 36 months, and for a flat 2%-a-year); the
    36-month one did best past 6 months on 2023+ (0.25-0.26 vs 0.28-0.29).
  LOC 0.016, SCALE 0.215, DF 4.7: the Student-t fit of the pooled errors.
    A normal with the same sd misses the tails (its 1% / 99% are -0.62 /
    +0.67 against the errors' -0.77 / +0.82; the t gives -0.73 / +0.76).
  The horizon barely matters past 3 months (rmse 0.263 at 3, 0.288 at 13),
  so one distribution serves every far event. Residual seasonality by
  calendar month is within +-0.07 and noisy: left out.
On 2026-12-08 (latest print October 2026, MU36 0.257) the market's own
center sat at ~0.25 (KXCPI-27NOV T0.2 48x53, T0.3 28x37), close to this.

SCOPE: an event is priced only while its release (Kalshi's close, 8:29 ET)
is FAR_DAYS (90) or more away -- "3M+". Inside that the incentive_mm cutoff
(close - 90 d) takes it out too.

RELEASE STAND-ASIDE: no far fair from PAUSE_BEFORE_MIN (480) before to
PAUSE_AFTER_MIN (360) after each CPI release -- the IMM's global release
window (Jack 2026-12-03: "8h before / 6h after"). The release instants are
the KXCPI events' closes + 1 minute (8:30 ET), Kalshi's own calendar a year
ahead: the open events, the ones that closed in the last RECENT_DAYS (read by
close time, any status) and every release a past run saw (kept in the file,
"release_months", RELEASE_KEEP_DAYS). After a release a fair also needs a BLS
read that carries the released month (else no fair: the read is retried every
BLS_RETRY_MIN).

THE RELEASE THE MARKET CLOSED ON (2026-12-10, Jack: "Yes, fix all three"). The
release instants were the OPEN events' closes alone, and an event closes at its
release (8:29 ET): from 8:29 ET on 12/10 KXCPI-26NOV was gone from the list, so
the 6 h after the November print stood aside from nothing (the bot quoted far
CPI 25 min after it) and the "the read must carry the released month" check had
no past release to ask about -- at 17:08Z the fair still priced off the October
print, its BLS read (12:07Z) not due again until 00:07Z. The tests had KXCPI-26NOV
"still listed" after its release; Kalshi does not list it (status open).

Writes, every run (incentive_mm's own thread "cpi-far-fair", every
CPI_FAR_REFRESH_SECS = 15 minutes, through write_files):
  --out (incentive_mm's CPI_FAR_FILE, run-logs/incentive-mm/cpi_far_fair.json):
      markets {ticker: {p, event, strike, fetched_at}} -- the fair-file
      loader's shape; the bot admits a far CPI market (its normal path, its
      normal sizes) only while it has an entry here under CPI_FAR_TTL_MIN old.
  --wave (optional, pvd_wave_tune's --fair-file shape; no wave uses it since
      w1208-cpi stopped): {"fair": {ticker: cents}, "margin": {series: c},
      "valid_until", "floor": 0}.

ONE SURFACE (Jack 2026-12-08: "they should all also have awareness of each
other such that neighboring months shouldnt be out of sync. or two markets on
the same month should be internally consistent"). Events are grouped by DATA
MONTH (KXCPI-27JUL and KXECONSTATCPI-27AUG11 are both July 2027): a month is in
or out of scope as one (its release = the earliest close of its events), and
both series of a month are priced off the month's one distribution, so
"exactly K" = "above K-0.1" - "above K" to the rounding. Before anything is
written surface_check must pass -- every fair in 0..1, each month's "above"
ladder non-increasing, each "exactly" bin equal to its ladder difference within
SURFACE_TOL_C, a month's bins summing to at most 1, and the same strike on
neighboring months within NEIGHBOR_MAX_C -- else NO market is priced (the bot
then quotes none of them). Today every month reads the same distribution (the
trend carries no month signal), so neighbors are equal; the check holds the
line for any later model that varies by month. (The yearly fairs read Kalshi's next
month since 2026-12-27, the monthly ones do not: two models, never checked against
each other.) The bot keeps every far CPI
rung, an exit included, at or under floor(fair) / at or over ceil(fair)
(incentive_mm CPI_FAR_CLAMP), so no mix of our own quotes on one month can be
traded against us.
YEAR OVER YEAR: KXCPIYOY (Jack 2026-12-11, of the 11 KXCPIYOY events -- the
12-month change to January ... November 2027 -- the wave check held for him:
"yes quote nov'27"; then, the same evening: "yes quote the whole upcoming family
that is 3M+ out, as part of the CPI far-out family"). Every KXCPIYOY event is
priced as KXCPI is: its data month FAR_DAYS (90) or more from close, and 1-12
months still unprinted (no fair past 12: the error fit stops there). YOY_EVENTS
(IMM_CPI_FAR_YOY_EVENTS, default ALL) can narrow it to named events; "" prices
none. KXCPIYOY-<YYMON>-
T<K> settles on the BLS UNADJUSTED 12-month change for YYMON, published to one
decimal ("more than K%": the print P > K iff the unrounded Y >= K + 0.05, as
KXCPI). With L the latest print and n = YYMON - L months still unprinted (1-12):
    Y = (NSA_L / NSA_B) * GROWTH_n * S - 1 + LOC_n + SCALE_n * t(4),
    GROWTH_n = what the n unprinted months add (KALSHI'S NEXT MONTH, below;
    (1 + MU36)^n until 2026-12-27, and with IMM_CPI_FAR_YOY_BLEND=0),
    B = YYMON - 12 (the base), S = last year's seasonal pattern over L -> YYMON
    = (NSA_B / NSA_L-12) / (SA_B / SA_L-12), 1 at n = 12 (a whole year).
LOC_n / SCALE_n (YOY_ERR) are the Student-t (df 4) fit of this construction's
errors, per n, on every target month 2000-01 to 2026-11 (FRED CPIAUCNS /
CPIAUCSL, 2026-12-11; 319-321 a horizon; MEASURED in-sample: 8-11% of outcomes
under the 10th percentile, 48-52% under the median, 90-92% under the 90th, at
every n). SCALE_12 is 1.43 points: the monthly errors persist (2021-22), so the
naive 12 independent monthly t's (sd 0.98) would be far too sure -- at 12 months
it put 85% on "above 2.2" where the measured fit says 70%. Fit 2000-2017 and
scored 2018-2026 the fit was still too narrow (the surge): its tails are a
measurement of the past, not a bound. On 2026-12-11 (latest print November 2026,
MU36 0.2509) the November 2027 centre is 3.05%; Kalshi's book sat near 2.85%.
A YoY event joins its data month's scope (in or out as one, with KXCPI's month);
its ladder is checked on its own (non-increasing), apart from the month-over-
month ladder, and has no neighbor check (each month's window differs). n outside
1-12 prices nothing. The read below then also carries CUUR0000SA0 (unadjusted).

KALSHI'S NEXT MONTH, THEN HALF THE TREND (the yearly fairs only; Jack 2026-12-27:
"Yes", to "Should I build the CPI fix for the yearly markets?"). On 12/27 the yearly
fairs sat about 28c over Kalshi's books, mostly for one number: KXCPI-26DEC's book
expected -0.07% for the next print, MU36 says +0.25%, and that month is inside every
2027 window. Now
    GROWTH_n = (1 + g1) * (1 + g)^(n-1)
    g  = 0.5 * MU36 + 0.5 * 2.3% a year as a monthly rate    (YOY_ANCHOR_W, YOY_TARGET)
    g1 = the median of Kalshi's KXCPI book for the first unprinted month, L + 1
         (book_median: strikes quoted at most YOY_BOOK_WIDTH wide, their mids, the 50%
         point between two strikes at most 0.2 apart)
and with no such median (no event, no quotes, a book too wide) g stands in for g1. The
month read moves on with each print. LOC_n / SCALE_n are then YOY_BLEND_ERR: the t(4)
fit of the errors with g alone, targets 1985-01 to 2026-11 (499-501 a horizon), used
with g1 too, as tested (the months with a KXCPI book are too few to fit their own).
MEASURED 2026-12-27 on FRED's revised indexes and Kalshi's past prices: the book's
median 14 days before a print missed it by 0.136 points, MU36 by 0.335 (55 months).
Yearly miss (rmse, points) with MU36 / g alone / g1 then g: 2.34 / 1.82 / 1.64 at 12
months, 1.96 / 1.69 / 1.50 at 9, 1.43 / 1.32 / 1.14 at 6, 0.82 / 0.79 / 0.62 at 3 (44
targets at 12 months, overlapping). Brier on the settled KXCPIYOY events 0.249 / 0.156
/ 0.137, Kalshi's own book 0.232 -- 13 events from two stretches, 2023 and 2026: thin.
The monthly fairs (KXCPI, KXECONSTATCPI) keep MU36: there the gain was small.
IMM_CPI_FAR_YOY_BLEND=0 puts MU36 and YOY_ERR back.
NO LOC_n since later that day (Jack 2026-12-27: "Yes", to "Should I drop the
correction?"): the blend's fair adds none, SCALE_n as fitted. LOC_n (+0.02 to +0.11
points, about 4c on a strike) is the fit's small average miss since 1985, and the eras
do not agree on it: Brier 4-12 months out without / with it 0.205 / 0.201 on 1985-1999
targets, 0.218 / 0.218 on 2000-2019 (2012-2019 alone 0.199 / 0.211), 0.265 / 0.247 on
2020-2022, 0.212 / 0.227 since 2023, 0.216 / 0.215 on all (g alone, strikes within 0.6
points of the centre). On 12/27's books it was 4c of the 11c our yearly fairs sat over
Kalshi's. IMM_CPI_FAR_YOY_LOC=1 adds it back; YOY_ERR (the trend alone) keeps its own.

HEADLINE PCE, YEAR OVER YEAR: KXPCEHEADYOY (Jack 2026-12-27: "Yes", to "Should
I build the PCE fair now, so it's ready if Kalshi renews?"). One event so far,
KXPCEHEADYOY-28JAN27: 8 ranges on the 12-month change to December 2027, as BEA
first publishes it (one decimal, the seasonally adjusted PCE price index, later
revisions ignored). The ticker's day is the RELEASE, the data month the month
before, which the rules name too. With X the unrounded change:
    "less" cap K:        X < K - 0.05       ("below 1.0%" = prints 0.9 or less)
    "between" A and B:   A - 0.05 <= X < B + 0.05    (both ends printed values)
    "greater" floor K:   X >= K + 0.05      ("above 4.0%" = prints 4.1 or more)
so a full ladder's ranges meet and sum to 1. The model, L the latest print, T the
data month, n = T - L months still unprinted (1-24):
    g = 0.5 * MU36 + 0.5 * the Fed's 2% target as a monthly rate   (PCE_ANCHOR_W)
    centre = (P_L / P_T-12) * (1 + g)^n - 1      n <= 12
           = (1 + g)^12 - 1                      n > 12 (no printed month inside)
    X = centre + LOC_n + SCALE_n * t(4)          (PCE_ERR)
MU36 is PCE's own 36-month geometric average; no seasonal term (the index is
adjusted). Backtest 2026-12-27 on FRED's PCEPI as it stands today (REVISED data,
not the first prints the market settles on). At 13 months out the half-target
blend beat the trend alone in every period tried: rmse 1.26 vs 1.40 (targets
since 1985), 1.01 vs 1.12 (2000-2020), 0.77 vs 0.85 (2010-2020), 2.33 vs 2.58
(2021-2026), 1.04 vs 1.64 (2023-2026); weights 0.4 to 0.6 score alike. Out of
sample on these 8 ranges since 2000 the Brier score was 0.1100, against 0.1214
for the trend and 0.1223 for a flat 2%. PCE_ERR is the t(4) fit of the blend's
errors per n on targets 2000-01 to 2026-11: 7-10% of outcomes fell under its 10th
percentile, 48-53% under the median, 89-91% under the 90th (in sample). On
2026-12-27 (latest print November 2026) the December 2027 centre is 2.49%; the
trend alone says 2.98%, the Fed's own median projection for 2027 2.4%.
ITS OWN BOX: PCE runs in this file and thread, but no PCE problem reaches the CPI
fairs: its markets, its index (FRED, keyless) and its release dates are read and
checked apart (pce_part), its fairs join `markets` after CPI's surface check, and
any failure prices no PCE and says why (the file's "pce" block). Like CPI:
FAR_DAYS or more before close, and none in the stand-aside window around each PCE
release (KXPCEHEAD's closes + 1 minute) or, since a CPI print moves the PCE
outlook, each CPI release. After a PCE release the read must carry its month.
With no upcoming PCE release listed there is no fair: the next stand-aside would
be unknown (Kalshi listed the last two within 5 hours of the release before).
PCE_EVENTS (IMM_PCE_FAR_EVENTS, default ALL) can name the events to price;
"none" prices none.

The BLS read (one keyless query, CUSR0000SA0 for this year and the four
before; CUUR0000SA0 too, in the same query, for the year over year) is cached in --out and refreshed every BLS_REFRESH_HOURS, or every
BLS_RETRY_MIN once a release has passed without its month in the read
(BLS allows 25 keyless queries a day per address; cpi_fair.py uses ~8).

Standalone:  python cpi_far_fair.py [--out PATH] [--wave PATH]
"""

import argparse
import csv
import io
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

import requests

from replace_retry import replace_retry

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get(
    "IMM_STATUS_DIR", os.path.join(HERE, "run-logs", "incentive-mm"))
DEFAULT_OUT = os.path.join(STATUS_DIR, "cpi_far_fair.json")
BLS_URL = os.environ.get("IMM_CPI_BLS_URL",
                         "https://api.bls.gov/publicAPI/v2/timeseries/data/")
HEADLINE_SA = "CUSR0000SA0"
HEADLINE_NSA = "CUUR0000SA0"         # the unadjusted index: KXCPIYOY settles on its 12-month change
# series -> how a market settles on the change
SERIES = {"KXCPI": "greater", "KXECONSTATCPI": "exact"}
# YEAR OVER YEAR (Jack 2026-12-11: "yes quote nov'27", then "yes quote the whole upcoming
# family that is 3M+ out, as part of the CPI far-out family"; the docstring). "ALL" (the
# default) = every KXCPIYOY event, the far rule deciding; or named events; "" prices none.
YOY_SERIES = "KXCPIYOY"
YOY_EVENTS = tuple(sorted({e.strip().upper() for e in os.environ.get(
    "IMM_CPI_FAR_YOY_EVENTS", "ALL").split(",") if e.strip()}))


def yoy_event_on(event: str) -> bool:
    """A KXCPIYOY event is priced (the far rule then decides): ALL, or named."""
    return "ALL" in YOY_EVENTS or "*" in YOY_EVENTS or event.upper() in YOY_EVENTS
YOY_DF = 4.0
# n months unprinted -> (LOC, SCALE) in points, the t(4) fit 2000-2026 (cpi_far_fair docstring)
YOY_ERR = {1: (0.014, 0.221), 2: (0.028, 0.380), 3: (0.037, 0.494), 4: (0.045, 0.600),
           5: (0.056, 0.707), 6: (0.059, 0.814), 7: (0.052, 0.916), 8: (0.051, 1.019),
           9: (0.046, 1.119), 10: (0.034, 1.218), 11: (0.023, 1.320), 12: (0.023, 1.429)}
# KALSHI'S NEXT MONTH, THEN HALF THE TREND (Jack 2026-12-27; the docstring). "0" = the trend
# for every unprinted month, with YOY_ERR.
YOY_BLEND = os.environ.get("IMM_CPI_FAR_YOY_BLEND", "1") != "0"
# the blend's fair adds YOY_BLEND_ERR's LOC only with "1" (Jack 2026-12-27: "Yes", to "Should I
# drop the correction?"; NO LOC_n in the docstring)
YOY_BLEND_LOC = os.environ.get("IMM_CPI_FAR_YOY_LOC", "0") == "1"
YOY_ANCHOR_W = 0.5                   # the weight on YOY_TARGET; the rest on CPI's own trend
YOY_TARGET = 2.3                     # percent a year
YOY_BOOK_WIDTH = 0.12                # a KXCPI strike quoted wider than this is not read ($)
YOY_BOOK_GAP = 0.21                  # the median lies between strikes no further apart (points)
# n months unprinted -> (LOC, SCALE) in points, the t(4) fit 1985-2026 (the docstring)
YOY_BLEND_ERR = {
    1: (0.023, 0.183), 2: (0.046, 0.305), 3: (0.064, 0.390), 4: (0.081, 0.472),
    5: (0.095, 0.551), 6: (0.103, 0.628), 7: (0.106, 0.702), 8: (0.112, 0.780),
    9: (0.112, 0.858), 10: (0.104, 0.930), 11: (0.094, 1.003), 12: (0.094, 1.085)}
# HEADLINE PCE, YEAR OVER YEAR (Jack 2026-12-27; the docstring). "ALL" (the default) = every
# KXPCEHEADYOY event, the far rule deciding; or named events; "none" prices none.
PCE_SERIES = "KXPCEHEADYOY"
PCE_RELEASE_SERIES = "KXPCEHEAD"     # the monthly change: an event closes at each BEA release
PCE_EVENTS = tuple(sorted({e.strip().upper() for e in os.environ.get(
    "IMM_PCE_FAR_EVENTS", "ALL").split(",") if e.strip()}))
PCE_URL = os.environ.get("IMM_PCE_FRED_URL", "https://fred.stlouisfed.org/graph/fredgraph.csv")
PCE_INDEX = "PCEPI"                  # the PCE price index, seasonally adjusted, monthly
PCE_READ_YEARS = 5
PCE_ANCHOR_W = 0.5                   # the weight on the Fed's target; the rest on PCE's own trend
PCE_TARGET = 2.0                     # percent a year
PCE_DF = 4.0
# n months unprinted -> (LOC, SCALE) in points, the t(4) fit 2000-2026 (the docstring)
PCE_ERR = {1: (0.017, 0.149), 2: (0.036, 0.252), 3: (0.053, 0.328), 4: (0.067, 0.391),
           5: (0.077, 0.458), 6: (0.083, 0.526), 7: (0.087, 0.596), 8: (0.088, 0.667),
           9: (0.087, 0.731), 10: (0.087, 0.794), 11: (0.085, 0.859), 12: (0.083, 0.925),
           13: (0.083, 0.928), 14: (0.084, 0.928), 15: (0.084, 0.926), 16: (0.084, 0.925),
           17: (0.083, 0.921), 18: (0.083, 0.918), 19: (0.083, 0.918), 20: (0.084, 0.919),
           21: (0.086, 0.920), 22: (0.088, 0.923), 23: (0.091, 0.923), 24: (0.094, 0.921)}


def pce_event_on(event: str) -> bool:
    """A KXPCEHEADYOY event is priced (the far rule then decides): ALL, or named."""
    return "ALL" in PCE_EVENTS or "*" in PCE_EVENTS or event.upper() in PCE_EVENTS


TREND_MONTHS = 36
LOC, SCALE, DF = 0.016, 0.215, 4.7
FAR_DAYS = float(os.environ.get("IMM_CPI_FAR_DAYS", "90"))
PAUSE_BEFORE_MIN = float(os.environ.get("IMM_CPI_FAR_PAUSE_BEFORE_MIN", "480"))
PAUSE_AFTER_MIN = float(os.environ.get("IMM_CPI_FAR_PAUSE_AFTER_MIN", "360"))
# The tune's edge a side: 0c, so a bid rests at floor(fair) and an ask at ceil(fair) (the wave
# also runs --fair-vol-err 0). A 3c margin + the default vol error left 230 of the 300 far
# markets with no side on the 12/08 books (the fair sits within ~2c of the mid on most);
# at 0c: 174 two-sided, 75 bid-only, 51 ask-only, 0 dark. (The wave is gone: the bot quotes
# these in its normal path; since 2026-12-09 within 10c of the fair, IMM_CPI_FAR_TOL_CENTS /
# IMM_CPI_FAR_REACH_CENTS.)
MARGIN_C = 0.0
# The tune's floor: 0, so a bid never rests over the fair nor an ask under it. A floor
# of 1 bid 1c on bins priced 0.3c (and asked 99c on rungs priced 99.7c) -- with the
# ladder's bid on the same month, a free option against us (ONE SURFACE above).
FLOOR_C = 0
SURFACE_TOL_C = 0.1             # a bin vs its ladder difference (the 4-decimal rounding is 0.02c)
NEIGHBOR_MAX_C = float(os.environ.get("IMM_CPI_FAR_NEIGHBOR_MAX_C", "3"))
WAVE_VALID_MIN = 45             # the tune file's life (pass 7 rewrites it every 15 min)
RECENT_DAYS = 40.0              # closed KXCPI events read back this far (a month's release and slack)
RELEASE_KEEP_DAYS = 60.0        # past releases kept in the file's "release_months"
# years asked of BLS before this one: three hold only 34 months each January (October 2025
# was never published), under the 37 the trend needs (the fair's read failed 2027-01-01)
BLS_YEARS_BACK = 4
BLS_REFRESH_HOURS = 12.0
BLS_RETRY_MIN = 30.0
ROUND_HALF = 0.05
HTTP_TIMEOUT = 30
USER_AGENT = "KL-IMM-cpi-far-fair/1.0"
_MON = {m: i + 1 for i, m in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
_RULE_MONTH_RE = re.compile(
    r"\bfor\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(20\d\d)\b", re.I)


def _log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z [cpi-far-fair] {msg}",
          flush=True)


def month_add(m: str, k: int) -> str:
    y, mo = map(int, m.split("-"))
    t = y * 12 + mo - 1 + k
    return f"{t // 12}-{t % 12 + 1:02d}"


# ---- the Student-t CDF (no scipy in the bot's imports) ----------------------

def _betacf(a: float, b: float, x: float) -> float:
    """The incomplete beta's continued fraction (modified Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        de = d * c
        h *= de
        if abs(de - 1.0) < 1e-14:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    """The regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
           + a * math.log(x) + b * math.log(1.0 - x))
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1.0 - x) / b


def t_cdf(z: float, df: float) -> float:
    """P(T <= z) for Student's t with df degrees of freedom."""
    tail = 0.5 * _betai(df / 2.0, 0.5, df / (df + z * z))
    return 1.0 - tail if z > 0 else tail


def cdf(x: float, mu: float) -> float:
    """P(X <= x) under the model, X = mu + LOC + SCALE * t(DF)."""
    return t_cdf((x - mu - LOC) / SCALE, DF)


def months_between(a: str, b: str) -> int:
    """b - a in months ('2026-11', '2027-11' -> 12)."""
    ya, ma = map(int, a.split("-"))
    yb, mb = map(int, b.split("-"))
    return (yb * 12 + mb) - (ya * 12 + ma)


def yoy_rate(mu: float) -> float:
    """The monthly growth the yearly fair gives an unprinted month: half the trend, half
    YOY_TARGET a year (the trend alone with YOY_BLEND off)."""
    if not YOY_BLEND:
        return mu
    target = ((1.0 + YOY_TARGET / 100.0) ** (1.0 / 12.0) - 1.0) * 100.0
    return (1.0 - YOY_ANCHOR_W) * mu + YOY_ANCHOR_W * target


def book_median(quotes: Dict[float, Tuple[float, float]]) -> Optional[float]:
    """The one-month change (points) a KXCPI book calls even money: {K: (bid, ask) of "above
    K%", dollars}, "above K" meaning X >= K + 0.05. None when no two neighbouring strikes
    quoted at most YOY_BOOK_WIDTH wide straddle 50%."""
    v = [(k, (b + min(a, 1.0)) / 2.0) for k, (b, a) in sorted(quotes.items())
         if a > 0.0 and a - b <= YOY_BOOK_WIDTH]
    for (k0, p0), (k1, p1) in zip(v, v[1:]):
        if p0 >= 0.5 > p1 and k1 - k0 <= YOY_BOOK_GAP:
            return k0 + ROUND_HALF + (p0 - 0.5) / (p0 - p1) * (k1 - k0)
    return None


def yoy_centre(month: str, sa: Dict[str, float], nsa: Dict[str, float], mu: float,
               last: str, first: Optional[float] = None) -> Tuple[Optional[float], int, str]:
    """(centre of the unadjusted 12-month change to `month`, n months unprinted, why none):
    (NSA_L / NSA_B) * (1 + first) * (1 + mu)^(n-1) * S - 1, the docstring's construction;
    `first` None = mu for the first unprinted month too."""
    n = months_between(last, month)
    if not 1 <= n <= 12:
        return None, n, f"{n} months unprinted (1-12 priced)"
    base, lm12 = month_add(month, -12), month_add(last, -12)
    need = sorted({last, base} | ({lm12} if n < 12 else set()))
    miss = [m for m in need if not nsa.get(m) or (n < 12 and not sa.get(m))]
    if miss:
        return None, n, f"no index for {', '.join(miss)}"
    s = 1.0 if n == 12 else (nsa[base] / nsa[lm12]) / (sa[base] / sa[lm12])
    grow = (1.0 + mu / 100.0) ** n
    if first is not None:
        grow *= (1.0 + first / 100.0) / (1.0 + mu / 100.0)
    return ((nsa[last] / nsa[base]) * grow * s - 1.0) * 100.0, n, ""


def yoy_err(n: int) -> Tuple[float, float]:
    """(LOC, SCALE) of the yearly fair in use, n months unprinted: the blend adds no LOC
    unless YOY_BLEND_LOC."""
    if not YOY_BLEND:
        return YOY_ERR[n]
    loc, scale = YOY_BLEND_ERR[n]
    return (loc if YOY_BLEND_LOC else 0.0), scale


def p_yoy(strike: float, centre: float, n: int) -> float:
    """P(YES) of "more than K%" on the 12-month change: Y >= K + 0.05."""
    loc, scale = yoy_err(n)
    return 1.0 - t_cdf((strike + ROUND_HALF - centre - loc) / scale, YOY_DF)


def p_market(kind: str, strike: float, mu: float) -> float:
    """P(YES): 'greater' K -> X >= K + 0.05; 'exact' K -> K - 0.05 <= X < K + 0.05."""
    if kind == "greater":
        return 1.0 - cdf(strike + ROUND_HALF, mu)
    return cdf(strike + ROUND_HALF, mu) - cdf(strike - ROUND_HALF, mu)


# ---- inputs -----------------------------------------------------------------

def parse_bls(payload: dict, series_id: str = HEADLINE_SA) -> Dict[str, float]:
    """{'YYYY-MM': index} of one series (HEADLINE_SA) from a BLS v2 response."""
    out: Dict[str, float] = {}
    for s in ((payload or {}).get("Results") or {}).get("series") or []:
        if str(s.get("seriesID") or "") != series_id:
            continue
        for row in s.get("data") or []:
            per = str(row.get("period") or "")
            if not per.startswith("M") or per == "M13":
                continue
            try:
                out[f"{int(row['year'])}-{int(per[1:]):02d}"] = float(row["value"])
            except (KeyError, TypeError, ValueError):
                continue
    return out


def fetch_bls(now: datetime) -> Dict[str, float]:
    body = {"seriesid": [HEADLINE_SA],
            "startyear": str(now.year - BLS_YEARS_BACK), "endyear": str(now.year)}
    r = requests.post(BLS_URL, json=body, timeout=HTTP_TIMEOUT,
                      headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    js = r.json() or {}
    if str(js.get("status") or "") != "REQUEST_SUCCEEDED":
        raise RuntimeError(f"BLS: {js.get('status')} {js.get('message')}")
    out = parse_bls(js)
    if len(out) < TREND_MONTHS + 1:
        raise RuntimeError(f"BLS: {HEADLINE_SA} came back with {len(out)} months")
    return out


def fetch_bls_both(now: datetime) -> Tuple[Dict[str, float], Dict[str, float]]:
    """(adjusted, unadjusted) headline indexes in ONE keyless query (the year over year needs
    the unadjusted one); a short adjusted read raises as fetch_bls."""
    body = {"seriesid": [HEADLINE_SA, HEADLINE_NSA],
            "startyear": str(now.year - BLS_YEARS_BACK), "endyear": str(now.year)}
    r = requests.post(BLS_URL, json=body, timeout=HTTP_TIMEOUT,
                      headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    js = r.json() or {}
    if str(js.get("status") or "") != "REQUEST_SUCCEEDED":
        raise RuntimeError(f"BLS: {js.get('status')} {js.get('message')}")
    sa = parse_bls(js)
    if len(sa) < TREND_MONTHS + 1:
        raise RuntimeError(f"BLS: {HEADLINE_SA} came back with {len(sa)} months")
    return sa, parse_bls(js, HEADLINE_NSA)


def trend(sa: Dict[str, float]) -> Tuple[Optional[str], Optional[float]]:
    """(latest month, MU36): the geometric-average change over the last
    TREND_MONTHS (a missing base month borrows the next earlier one, scaled
    -- October 2025 was never published)."""
    if not sa:
        return None, None
    last = max(sa)
    for back in (TREND_MONTHS, TREND_MONTHS + 1, TREND_MONTHS + 2):
        base = month_add(last, -back)
        if sa.get(base):
            return last, ((sa[last] / sa[base]) ** (1.0 / back) - 1.0) * 100.0
    return last, None


def data_month(series: str, event: str, rules: str = "") -> Optional[str]:
    """The CPI month an event settles on: KXCPI-27NOV -> 2027-11;
    KXECONSTATCPI-27AUG11 -> 2027-07 (the month before its release day),
    checked against its rules' "for Jul 2027" when they name one (a
    disagreement prices nothing)."""
    seg = (event.split("-") + [""])[1]
    mon = _MON.get(seg[2:5].upper())
    if mon is None or not seg[:2].isdigit():
        return None
    ym = f"20{seg[:2]}-{mon:02d}"
    if SERIES.get(series) == "exact":
        if len(seg) != 7 or not seg[5:7].isdigit():
            return None
        ym = month_add(ym, -1)
    elif len(seg) != 5:
        return None
    m = _RULE_MONTH_RE.search(rules or "")
    if m:
        ruled = f"{m.group(2)}-{_MON[m.group(1)[:3].upper()]:02d}"
        if ruled != ym:
            return None
    return ym


def fetch_events(get_all: Callable) -> Dict[str, dict]:
    """Open events of SERIES: event -> {series, kind, month, close, strikes
    {ticker: K}}, a KXCPI event also quotes {K: (YES bid, ask), dollars} (book_median).
    get_all(path, params) -> the paged list of markets."""
    out: Dict[str, dict] = {}
    for s, kind in SERIES.items():
        for m in get_all("/markets", {"series_ticker": s, "status": "open"}) or []:
            ev = str(m.get("event_ticker") or "")
            t = str(m.get("ticker") or "")
            st = str(m.get("strike_type") or "")
            try:
                k = float(m.get("floor_strike"))
            except (TypeError, ValueError):
                continue
            if kind == "greater" and st != "greater":
                continue
            if kind == "exact":
                try:
                    if st != "between" or float(m.get("cap_strike")) != k:
                        continue
                except (TypeError, ValueError):
                    continue
            month = data_month(s, ev, str(m.get("rules_primary") or ""))
            if not ev or not t or month is None or not m.get("close_time"):
                continue
            e = out.setdefault(ev, {"series": s, "kind": kind, "month": month,
                                    "close": m.get("close_time"), "strikes": {}})
            e["strikes"][t] = k
            if kind == "greater":
                try:
                    e.setdefault("quotes", {})[k] = (float(m.get("yes_bid_dollars")),
                                                     float(m.get("yes_ask_dollars")))
                except (TypeError, ValueError):
                    pass                          # no quote: the strike is not read
    if YOY_EVENTS:
        # the year over year (yoy_event_on); a failed read leaves them out, never the rest
        try:
            rows = get_all("/markets", {"series_ticker": YOY_SERIES, "status": "open"}) or []
        except Exception as e:  # noqa: BLE001
            _log(f"{YOY_SERIES} not read ({type(e).__name__}: {str(e)[:100]}); no year over year")
            rows = []
        for m in rows:
            ev = str(m.get("event_ticker") or "")
            t = str(m.get("ticker") or "")
            if not yoy_event_on(ev) or str(m.get("strike_type") or "") != "greater":
                continue
            try:
                k = float(m.get("floor_strike"))
            except (TypeError, ValueError):
                continue
            month = data_month(YOY_SERIES, ev, str(m.get("rules_primary") or ""))
            if not t or month is None or not m.get("close_time"):
                continue
            e = out.setdefault(ev, {"series": YOY_SERIES, "kind": "yoy", "month": month,
                                    "close": m.get("close_time"), "strikes": {}})
            e["strikes"][t] = k
    return out


def _ts(s: Optional[str]) -> Optional[float]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def release_times(events: Dict[str, dict], known: Optional[Dict[float, str]] = None) -> List[float]:
    """The CPI release instants: each KXCPI event's close (8:29 ET) + 1 min, and
    the releases in `known` (release instant -> month: the ones whose events
    have closed, release_calendar)."""
    out = set(known or {})
    for e in events.values():
        if e.get("series") == "KXCPI":
            c = _ts(e.get("close"))
            if c is not None:
                out.add(c + 60.0)
    return sorted(out)


def release_months(events: Dict[str, dict]) -> Dict[float, str]:
    """{release instant: CPI month} for the KXCPI events given."""
    out: Dict[float, str] = {}
    for e in events.values():
        c = _ts(e.get("close"))
        if e.get("series") == "KXCPI" and c is not None and e.get("month"):
            out[c + 60.0] = e["month"]
    return out


def fetch_recent_releases(get_all: Callable, now_ts: float) -> Dict[float, str]:
    """{release instant: month} for the KXCPI events that closed in the last
    RECENT_DAYS: markets read by close time (any status -- a released event is
    closed, then finalized)."""
    lo = now_ts - RECENT_DAYS * 86400
    rows = get_all("/markets", {"series_ticker": "KXCPI", "min_close_ts": int(lo),
                                "max_close_ts": int(now_ts)}) or []
    out: Dict[float, str] = {}
    for m in rows:
        c = _ts(m.get("close_time"))
        ev = str(m.get("event_ticker") or "")
        if c is None or not (lo <= c <= now_ts) or not ev:
            continue
        month = data_month("KXCPI", ev, str(m.get("rules_primary") or ""))
        if month:
            out[c + 60.0] = month
    return out


def release_calendar(old: dict, events: Dict[str, dict], get_all: Callable,
                     now_ts: float) -> Dict[float, str]:
    """{release instant: month}: the past releases on file (RELEASE_KEEP_DAYS),
    the KXCPI events that closed in the last RECENT_DAYS, and the open events
    (so a release stays known after its event closes). A failed read of the
    closed ones keeps the file's."""
    known: Dict[float, str] = {}
    for k, v in (old.get("release_months") or {}).items():
        t = _ts(k)
        if t is not None and v and t >= now_ts - RELEASE_KEEP_DAYS * 86400:
            known[t] = str(v)
    try:
        known.update(fetch_recent_releases(get_all, now_ts))
    except Exception as e:  # noqa: BLE001
        _log(f"closed CPI releases not read ({type(e).__name__}: {str(e)[:100]}); "
             f"using the {len(known)} on file")
    known.update(release_months(events))
    return known


def pause_now(now_ts: float, releases: List[float]) -> Optional[float]:
    """The release whose stand-aside window holds now_ts, else None."""
    for r in releases:
        if r - PAUSE_BEFORE_MIN * 60 <= now_ts < r + PAUSE_AFTER_MIN * 60:
            return r
    return None


def month_of_release(events: Dict[str, dict], release_ts: float,
                     known: Optional[Dict[float, str]] = None) -> Optional[str]:
    """The CPI month a release publishes (the KXCPI event that closes then)."""
    for t, m in (known or {}).items():
        if abs(t - release_ts) < 1.0:
            return m
    for e in events.values():
        c = _ts(e.get("close"))
        if e.get("series") == "KXCPI" and c is not None and abs(c + 60.0 - release_ts) < 1.0:
            return e.get("month")
    return None


def month_mu(month: str, mu: float) -> float:
    """The data month's distribution centre: today the trend for every month
    (no month signal beyond it in the 2010-2026 backtest). Both series of a
    month read this one value (ONE SURFACE)."""
    return mu


def next_print(events: Dict[str, dict], last: str) -> Tuple[str, Optional[float]]:
    """(the first unprinted month, the median Kalshi's KXCPI book gives it or None)."""
    m = month_add(last, 1)
    for e in events.values():
        if e.get("series") == "KXCPI" and e.get("month") == m:
            return m, book_median(e.get("quotes") or {})
    return m, None


def surface_check(markets: Dict[str, dict], info: Dict[str, dict]) -> List[str]:
    """ONE SURFACE's checks on what build priced: [] when consistent, else the
    problems (nothing is then published)."""
    bad: List[str] = []
    lad: Dict[str, Dict[float, float]] = {}
    bins: Dict[str, Dict[float, float]] = {}
    yoy: Dict[str, Dict[float, float]] = {}       # the 12-month change: its own ladder per month
    for t, x in markets.items():
        i = info.get(x["event"]) or {}
        p, k, m = x["p"], round(float(x["strike"]), 1), i.get("month")
        if m is None or not 0.0 <= p <= 1.0:
            bad.append(f"{t} fair {p} / month {m}")
            continue
        kind = i.get("kind")
        if kind == "pce":
            continue                              # its own ladder, its own check (pce_check)
        (lad if kind == "greater" else yoy if kind == "yoy" else bins).setdefault(m, {})[k] = p
    tol = SURFACE_TOL_C / 100.0
    for name, surf in (("above", lad), ("yoy above", yoy)):
        for m, L in sorted(surf.items()):
            ks = sorted(L)
            for a, b in zip(ks, ks[1:]):
                if L[b] > L[a] + tol:
                    bad.append(f"{m} {name} {b:g} {L[b]:.4f} > {name} {a:g} {L[a]:.4f}")
    for m, B in sorted(bins.items()):
        if sum(B.values()) > 1.0 + tol:
            bad.append(f"{m} exact bins sum {sum(B.values()):.4f}")
        L = lad.get(m) or {}
        for k, p in sorted(B.items()):
            lo, hi = L.get(round(k - 0.1, 1)), L.get(k)
            if lo is not None and hi is not None and abs(p - (lo - hi)) > tol:
                bad.append(f"{m} exactly {k:g} {p:.4f} vs above {k - 0.1:g} - above {k:g} "
                           f"= {lo - hi:.4f}")
    nmax = NEIGHBOR_MAX_C / 100.0
    for side, surf in (("above", lad), ("exactly", bins)):
        for m in sorted(surf):
            n = month_add(m, 1)
            if n not in surf:
                continue
            for k in sorted(set(surf[m]) & set(surf[n])):
                if abs(surf[m][k] - surf[n][k]) > nmax:
                    bad.append(f"{side} {k:g}: {m} {surf[m][k]:.4f} vs {n} {surf[n][k]:.4f}")
    return bad


def build(now: datetime, sa: Dict[str, float], events: Dict[str, dict],
          known: Optional[Dict[float, str]] = None, nsa: Optional[Dict[str, float]] = None
          ) -> Tuple[Dict[str, dict], Dict[str, dict], str]:
    """(markets, per-event info, why none) for the far events now. A year-over-year event
    needs `nsa` (the unadjusted index): without it, or outside 1-12 months unprinted, it
    is left out (its info says why) and the rest prices as before."""
    stamp = now.isoformat()
    ts = now.timestamp()
    last, mu = trend(sa)
    if mu is None:
        return {}, {}, "no BLS trend"
    rels = release_times(events, known)
    held = pause_now(ts, rels)
    if held is not None:
        return {}, {}, (f"release stand-aside: {PAUSE_BEFORE_MIN / 60:g}h before to "
                        f"{PAUSE_AFTER_MIN / 60:g}h after the "
                        f"{datetime.fromtimestamp(held, timezone.utc):%Y-%m-%d %H:%MZ} release")
    past = [r for r in rels if r <= ts]
    # a release since the read must be in it: the read must carry the month the
    # latest PAST release published (known from the release calendar; with none
    # known the latest print must be within 2 months)
    if past:
        want = month_of_release(events, past[-1], known)
        if want and last < want:
            return {}, {}, f"BLS read ends {last}; the {want} print is out"
    if last < month_add(f"{now.year}-{now.month:02d}", -2):
        return {}, {}, f"BLS read ends {last}: too old"
    markets: Dict[str, dict] = {}
    info: Dict[str, dict] = {}
    first_m, first = next_print(events, last) if YOY_BLEND else (month_add(last, 1), None)
    by_month: Dict[str, List[str]] = {}         # ONE SURFACE: a data month is in or out as one
    for ev, e in events.items():
        if _ts(e.get("close")) is not None and e.get("month"):
            by_month.setdefault(e["month"], []).append(ev)
    for m, evs in sorted(by_month.items()):
        days = (min(_ts(events[ev]["close"]) for ev in evs) - ts) / 86400.0
        if days < FAR_DAYS:
            continue
        mu_m = month_mu(m, mu)
        for ev in sorted(evs):
            e = events[ev]
            if e["kind"] == "yoy":
                g = yoy_rate(mu_m)
                centre, n, no = yoy_centre(m, sa, nsa or {}, g, last, first)
                if centre is None:
                    _log(f"{ev}: no year-over-year fair ({no})")
                    continue
                info[ev] = {"series": e["series"], "kind": "yoy", "month": m,
                            "close": e["close"], "days": round(days, 1), "last_print": last,
                            "mu": round(mu_m, 4), "centre": round(centre, 4), "n": n,
                            "loc": yoy_err(n)[0], "scale": yoy_err(n)[1],
                            "g": round(g, 4), "first_month": first_m,
                            "first": round(g if first is None else first, 4),
                            "first_from": "g" if first is None else "KXCPI book"}
                for t, k in e["strikes"].items():
                    markets[t] = {"p": round(p_yoy(k, centre, n), 4), "event": ev,
                                  "strike": k, "fetched_at": stamp}
                continue
            info[ev] = {"series": e["series"], "kind": e["kind"], "month": m,
                        "close": e["close"], "days": round(days, 1), "last_print": last,
                        "mu": round(mu_m, 4)}
            for t, k in e["strikes"].items():
                markets[t] = {"p": round(p_market(e["kind"], k, mu_m), 4), "event": ev,
                              "strike": k, "fetched_at": stamp}
    bad = surface_check(markets, info)
    if bad:
        return {}, {}, (f"surface check: {len(bad)} problem(s), nothing priced -- "
                        + "; ".join(bad[:4]) + (" ..." if len(bad) > 4 else ""))
    return markets, info, ""


# ---- headline PCE, year over year (the docstring) ---------------------------

def parse_fred(text: str, series_id: str = PCE_INDEX) -> Dict[str, float]:
    """{'YYYY-MM': index} from a FRED graph CSV (a month with no value reads ".")."""
    rows = list(csv.reader(io.StringIO(text or "")))
    if not rows or len(rows[0]) < 2 or rows[0][1].strip() != series_id:
        return {}
    out: Dict[str, float] = {}
    for r in rows[1:]:
        try:
            m, v = datetime.strptime(r[0].strip(), "%Y-%m-%d"), float(r[1])
        except (IndexError, ValueError):
            continue
        if math.isfinite(v) and v > 0:
            out[f"{m.year}-{m.month:02d}"] = v
    return out


def fetch_pce(now: datetime) -> Dict[str, float]:
    """The PCE price index, the last PCE_READ_YEARS years (FRED, keyless)."""
    r = requests.get(PCE_URL, params={"id": PCE_INDEX, "cosd": f"{now.year - PCE_READ_YEARS}-01-01"},
                     timeout=HTTP_TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    out = parse_fred(r.text)
    if len(out) < TREND_MONTHS + 1:
        raise RuntimeError(f"FRED: {PCE_INDEX} came back with {len(out)} months")
    return out


def pce_month(event: str, rules: str = "") -> Tuple[Optional[str], Optional[str]]:
    """(the month before the release day in a PCE ticker, the month its rules name):
    KXPCEHEADYOY-28JAN27, "for December 2027" -> ('2027-12', '2027-12')."""
    seg = (event.split("-") + [""])[1]
    mon = _MON.get(seg[2:5].upper())
    ticked = None
    if mon is not None and len(seg) == 7 and (seg[:2] + seg[5:]).isdigit():
        ticked = month_add(f"20{seg[:2]}-{mon:02d}", -1)
    m = _RULE_MONTH_RE.search(rules or "")
    return ticked, (f"{m.group(2)}-{_MON[m.group(1)[:3].upper()]:02d}" if m else None)


def pce_edges(m: dict) -> Optional[Tuple[Optional[float], Optional[float]]]:
    """(lo, hi) of the unrounded change that settles a PCE market YES, lo <= X < hi, None
    an open end; None for a strike this file cannot read."""
    st = str(m.get("strike_type") or "")
    if st not in ("less", "greater", "between"):
        return None
    try:
        lo = None if st == "less" else round(
            float(m.get("floor_strike")) + (ROUND_HALF if st == "greater" else -ROUND_HALF), 4)
        hi = None if st == "greater" else round(
            float(m.get("cap_strike")) + (-ROUND_HALF if st == "less" else ROUND_HALF), 4)
    except (TypeError, ValueError):
        return None
    return None if lo is not None and hi is not None and hi <= lo else (lo, hi)


def fetch_pce_events(get_all: Callable) -> Dict[str, dict]:
    """Open KXPCEHEADYOY events: event -> {month, close, strikes {ticker: (lo, hi)}}. An
    event whose rules and ticker disagree on the month is left out."""
    out: Dict[str, dict] = {}
    for m in get_all("/markets", {"series_ticker": PCE_SERIES, "status": "open"}) or []:
        ev, t = str(m.get("event_ticker") or ""), str(m.get("ticker") or "")
        ticked, ruled = pce_month(ev, str(m.get("rules_primary") or ""))
        edges = pce_edges(m)
        if (not t or not pce_event_on(ev) or ticked is None or (ruled or ticked) != ticked
                or edges is None or _ts(m.get("close_time")) is None):
            continue
        e = out.setdefault(ev, {"month": ticked, "close": m["close_time"], "strikes": {}})
        e["strikes"][t] = edges
    return out


def pce_calendar(old: dict, get_all: Callable, now_ts: float) -> Dict[float, str]:
    """{PCE release instant: the month it publishes}: the file's (RELEASE_KEEP_DAYS), then
    the KXPCEHEAD events closed in the last RECENT_DAYS, then the open ones -- a month's
    newer date over its older one. A failed read keeps the file's."""
    at: Dict[str, float] = {}
    for k, v in (old.get("release_months") or {}).items():
        t = _ts(k)
        if t is not None and v and t >= now_ts - RELEASE_KEEP_DAYS * 86400:
            at[str(v)] = t
    for q in ({"min_close_ts": int(now_ts - RECENT_DAYS * 86400), "max_close_ts": int(now_ts)},
              {"status": "open"}):
        try:
            rows = get_all("/markets", dict(q, series_ticker=PCE_RELEASE_SERIES)) or []
        except Exception as e:  # noqa: BLE001
            _log(f"{PCE_RELEASE_SERIES} releases not read ({type(e).__name__}: {str(e)[:100]}); "
                 f"using the {len(at)} on file")
            continue
        got: Dict[str, float] = {}
        for m in rows:
            ticked, ruled = pce_month(str(m.get("event_ticker") or ""),
                                      str(m.get("rules_primary") or ""))
            month, c = ruled or ticked, _ts(m.get("close_time"))
            if month and c is not None:
                got[month] = max(got.get(month, 0.0), c + 60.0)
        at.update(got)
    return {t: m for m, t in sorted(at.items())}      # two months on one day: the later


def pce_centre(month: str, idx: Dict[str, float], mu: float, last: str
               ) -> Tuple[Optional[float], int, str]:
    """(centre of the 12-month PCE change to `month`, n months unprinted, why none)."""
    n = months_between(last, month)
    if n not in PCE_ERR:
        return None, n, f"{n} months unprinted ({min(PCE_ERR)}-{max(PCE_ERR)} priced)"
    target = ((1.0 + PCE_TARGET / 100.0) ** (1.0 / 12.0) - 1.0) * 100.0
    g = 1.0 + ((1.0 - PCE_ANCHOR_W) * mu + PCE_ANCHOR_W * target) / 100.0
    if n > 12:
        return (g ** 12 - 1.0) * 100.0, n, ""
    base = month_add(month, -12)
    if not idx.get(base):
        return None, n, f"no index for {base}"
    return (idx[last] / idx[base] * g ** n - 1.0) * 100.0, n, ""


def p_pce(lo: Optional[float], hi: Optional[float], centre: float, n: int) -> float:
    """P(lo <= X < hi) for the 12-month PCE change, None an open end."""
    loc, scale = PCE_ERR[n]
    below_lo = 0.0 if lo is None else t_cdf((lo - centre - loc) / scale, PCE_DF)
    below_hi = 1.0 if hi is None else t_cdf((hi - centre - loc) / scale, PCE_DF)
    return below_hi - below_lo


def pce_check(markets: Dict[str, dict]) -> List[str]:
    """The PCE ladder's own checks, [] when consistent: every fair in 0..1, no two ranges of
    an event overlapping, their sum at most 1 -- and 1 when they cover every outcome."""
    bad: List[str] = []
    evs: Dict[str, List[Tuple[float, float, float]]] = {}
    for t, x in markets.items():
        if not 0.0 <= x["p"] <= 1.0:
            bad.append(f"{t} fair {x['p']}")
        evs.setdefault(x["event"], []).append((-math.inf if x["lo"] is None else x["lo"],
                                               math.inf if x["hi"] is None else x["hi"], x["p"]))
    tol = SURFACE_TOL_C / 100.0
    for ev, rs in sorted(evs.items()):
        rs.sort()
        joins = [b[0] - a[1] for a, b in zip(rs, rs[1:])]
        total = sum(r[2] for r in rs)
        if any(j < -1e-6 for j in joins):
            bad.append(f"{ev} ranges overlap")
        whole = rs[0][0] == -math.inf and rs[-1][1] == math.inf and all(j < 1e-6 for j in joins)
        if total > 1.0 + tol or (whole and total < 1.0 - tol):
            bad.append(f"{ev} ranges sum {total:.4f}")
    return bad


def build_pce(now: datetime, idx: Dict[str, float], events: Dict[str, dict],
              cal: Dict[float, str], cpi_releases: List[float]
              ) -> Tuple[Dict[str, dict], Dict[str, dict], str]:
    """(markets, per-event info, why none) for the far KXPCEHEADYOY events now."""
    ts = now.timestamp()
    if not events:
        return {}, {}, "no open event"
    last, mu = trend(idx)
    if mu is None:
        return {}, {}, "no PCE trend"
    for what, rels in (("CPI", cpi_releases), ("PCE", sorted(cal))):
        held = pause_now(ts, rels)
        if held is not None:
            return {}, {}, (f"release stand-aside: {PAUSE_BEFORE_MIN / 60:g}h before to "
                            f"{PAUSE_AFTER_MIN / 60:g}h after the "
                            f"{datetime.fromtimestamp(held, timezone.utc):%Y-%m-%d %H:%MZ} "
                            f"{what} release")
    if not any(r > ts for r in cal):
        return {}, {}, "no upcoming PCE release listed"
    past = [r for r in cal if r <= ts]
    if past and last < cal[max(past)]:
        return {}, {}, f"PCE read ends {last}; the {cal[max(past)]} print is out"
    if last < month_add(f"{now.year}-{now.month:02d}", -2):
        return {}, {}, f"PCE read ends {last}: too old"
    markets: Dict[str, dict] = {}
    info: Dict[str, dict] = {}
    none: List[str] = []
    for ev, e in sorted(events.items()):
        days = (_ts(e["close"]) - ts) / 86400.0
        if days < FAR_DAYS:
            none.append(f"{ev} {days:.0f} days from close")
            continue
        centre, n, no = pce_centre(e["month"], idx, mu, last)
        if centre is None:
            none.append(f"{ev} {no}")
            continue
        info[ev] = {"series": PCE_SERIES, "kind": "pce", "month": e["month"],
                    "close": e["close"], "days": round(days, 1), "last_print": last,
                    "mu": round(mu, 4), "centre": round(centre, 4), "n": n,
                    "loc": PCE_ERR[n][0], "scale": PCE_ERR[n][1]}
        for t, (lo, hi) in e["strikes"].items():
            markets[t] = {"p": round(p_pce(lo, hi, centre, n), 4), "event": ev,
                          "strike": hi if lo is None else lo, "lo": lo, "hi": hi,
                          "fetched_at": now.isoformat()}
    bad = pce_check(markets)
    if bad:
        return {}, {}, f"ladder check: {len(bad)} problem(s), nothing priced -- " + "; ".join(bad[:4])
    return markets, info, "" if markets else "; ".join(none[:4])


def need_pce(now_ts: float, idx: Dict[str, float], at: float, tried: float,
             cal: Dict[float, str]) -> bool:
    """An index read is due (as need_bls): none yet, BLS_REFRESH_HOURS old, or the latest past
    release's month not in it -- each at most every BLS_RETRY_MIN."""
    if now_ts - tried < BLS_RETRY_MIN * 60:
        return False
    past = [r for r in cal if r <= now_ts]
    return (not idx or now_ts - at >= BLS_REFRESH_HOURS * 3600
            or bool(past and max(idx) < cal[max(past)]))


def pce_part(old: dict, get_all: Callable, now: datetime, cpi_releases: List[float],
             pce_fn: Callable) -> Tuple[Dict[str, dict], Dict[str, dict], dict]:
    """(markets, per-event info, the file's "pce" block): the whole PCE side of a run. `old`
    is the last file's block (its index read and release dates). Never raises: a failure is
    the block's why_none and prices no PCE."""
    ts = now.timestamp()
    out: dict = {}
    try:
        old = {k: old[k] for k in ("index", "at", "try", "release_months") if k in old}
        try:
            idx = {k: float(v) for k, v in (old.get("index") or {}).items()}
            at, tried = float(old.get("at") or 0.0), float(old.get("try") or 0.0)
        except (AttributeError, TypeError, ValueError):      # unreadable: read it afresh
            idx, at, tried = {}, 0.0, 0.0
            old = {k: v for k, v in old.items() if k == "release_months" and isinstance(v, dict)}
        out = dict(old)
        if PCE_EVENTS == ("NONE",) or not PCE_EVENTS:
            return {}, {}, dict(out, why_none="off (IMM_PCE_FAR_EVENTS)")
        events = fetch_pce_events(get_all)
        if not events:
            return {}, {}, dict(out, why_none="no open event")
        cal = pce_calendar(old, get_all, ts)
        out["release_months"] = {datetime.fromtimestamp(r, timezone.utc).isoformat(): m
                                 for r, m in sorted(cal.items())}
        if need_pce(ts, idx, at, tried, cal):
            out["try"] = ts
            try:
                idx = {k: float(v) for k, v in pce_fn(now).items()}
                out.update(index=idx, at=ts)
            except Exception as e:  # noqa: BLE001
                _log(f"PCE read failed ({type(e).__name__}: {str(e)[:100]}); "
                     + ("keeping the one on file" if idx else "no read"))
        markets, info, why = build_pce(now, idx, events, cal, cpi_releases)
        last, mu = trend(idx)
        out.update(why_none=why, last_print=last, mu36=None if mu is None else round(mu, 4))
        return markets, info, out
    except Exception as e:  # noqa: BLE001
        why = f"{type(e).__name__}: {str(e)[:100]}"
        _log(f"no PCE fair this run ({why})")
        return {}, {}, dict(out, why_none=why)


def pce_note(path: str) -> str:
    """One line on the PCE side of the file at `path` (the bot's log)."""
    d = _read_json(path)
    x = d.get("pce") or {}
    evs = {ev: i for ev, i in (d.get("events") or {}).items() if i.get("kind") == "pce"}
    if not evs:
        return f"far PCE: none priced ({x.get('why_none') or 'no read'})"
    n = sum(1 for m in (d.get("markets") or {}).values() if m.get("event") in evs)
    return (f"far PCE: {n} markets priced, last print {x.get('last_print')}: "
            + ", ".join(f"{ev} centre {i['centre']:.2f}%" for ev, i in sorted(evs.items())))


def yoy_note(path: str) -> str:
    """One line on the yearly fairs of the file at `path` (the bot's log): what they give the
    next print, and where it came from."""
    evs = [i for i in (_read_json(path).get("events") or {}).values() if i.get("kind") == "yoy"]
    if not evs:
        return "far CPI year over year: none priced"
    i = evs[0]
    if not YOY_BLEND:
        return f"far CPI year over year: {len(evs)} events on the trend alone, {i['mu']:.2f}% a month"
    src = ("Kalshi's KXCPI book" if i["first_from"] == "KXCPI book"
           else "no readable KXCPI book, so the later months' rate")
    return (f"far CPI year over year: {len(evs)} events, {i['first_month']} {i['first']:.2f}% "
            f"({src}), then {i['g']:.2f}% a month")


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: str, payload: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    replace_retry(tmp, path)


def need_bls(now_ts: float, sa: Dict[str, float], bls_at: float, bls_try: float,
             events: Dict[str, dict], known: Optional[Dict[float, str]] = None,
             nsa: Optional[Dict[str, float]] = None) -> bool:
    """A BLS read is due: none yet, the read is BLS_REFRESH_HOURS old, the latest past
    release's month is not in it, or a year-over-year event wants the unadjusted index and
    the read has none (nsa given and empty) -- each at most every BLS_RETRY_MIN."""
    retry_ok = now_ts - bls_try >= BLS_RETRY_MIN * 60
    if not sa or now_ts - bls_at >= BLS_REFRESH_HOURS * 3600:
        return retry_ok
    if nsa is not None and not nsa and any(e.get("kind") == "yoy" for e in events.values()):
        return retry_ok
    past = [r for r in release_times(events, known) if r <= now_ts]
    if past:
        want = month_of_release(events, past[-1], known)
        if want and max(sa) < want:
            return retry_ok
    return False


def write_files(out_path: str, wave_path: Optional[str], get_all: Callable,
                now: Optional[datetime] = None,
                bls_fn: Callable = fetch_bls_both,
                pce_fn: Callable = fetch_pce) -> Tuple[int, int, str]:
    """Build and write both files; (CPI events priced, CPI markets priced, why none).
    bls_fn(now) returns the adjusted read, or (adjusted, unadjusted) -- fetch_bls_both. The
    PCE side (pce_part, its index read pce_fn(now)) joins the fair file after CPI's own
    checks and changes nothing CPI writes or returns (pce_note reads its line)."""
    now = now or datetime.now(timezone.utc)
    ts = now.timestamp()
    old = _read_json(out_path)
    sa = {k: float(v) for k, v in (old.get("bls") or {}).items()}
    nsa = {k: float(v) for k, v in (old.get("bls_nsa") or {}).items()}
    bls_at = float(old.get("bls_at") or 0.0)
    bls_try = float(old.get("bls_try") or 0.0)
    events = fetch_events(get_all)          # a failed read raises: no new file
    known = release_calendar(old, events, get_all, ts)
    if need_bls(ts, sa, bls_at, bls_try, events, known, nsa):
        bls_try = ts
        try:
            got = bls_fn(now)
            if isinstance(got, tuple):
                sa, nsa = got
            else:
                sa = got
            bls_at = ts
        except Exception as e:  # noqa: BLE001
            _log(f"BLS read failed ({type(e).__name__}: {str(e)[:100]}); "
                 + (f"keeping the {(ts - bls_at) / 3600:.1f}h-old read" if sa else "no read"))
    markets, info, why = build(now, sa, events, known, nsa)
    last, mu = trend(sa)
    p_markets, p_info, pce = pce_part(old.get("pce") or {}, get_all, now,
                                      release_times(events, known), pce_fn)
    payload = {"generated_at": now.isoformat(), "bls_at": bls_at, "bls_try": bls_try,
               "bls": sa, "bls_nsa": nsa, "last_print": last,
               "mu36": None if mu is None else round(mu, 4),
               "model": {"trend_months": TREND_MONTHS, "loc": LOC, "scale": SCALE, "df": DF,
                         "far_days": FAR_DAYS, "pause_before_min": PAUSE_BEFORE_MIN,
                         "pause_after_min": PAUSE_AFTER_MIN, "surface_tol_c": SURFACE_TOL_C,
                         "neighbor_max_c": NEIGHBOR_MAX_C,
                         "yoy_events": list(YOY_EVENTS), "yoy_df": YOY_DF,
                         "yoy_blend": YOY_BLEND, "yoy_blend_loc": YOY_BLEND_LOC,
                         "yoy_anchor_w": YOY_ANCHOR_W,
                         "yoy_target": YOY_TARGET, "yoy_book_width": YOY_BOOK_WIDTH},
               "months": sorted({i["month"] for i in info.values()}),
               "releases": [datetime.fromtimestamp(r, timezone.utc).isoformat()
                            for r in release_times(events, known)],
               "release_months": {datetime.fromtimestamp(r, timezone.utc).isoformat(): m
                                  for r, m in sorted(known.items())},
               "why_none": why, "pce": pce, "events": {**info, **p_info},
               "markets": {**markets, **p_markets}}
    _write_json(out_path, payload)
    if wave_path:
        _write_json(wave_path, {
            "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "valid_until": (now + timedelta(minutes=WAVE_VALID_MIN)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "floor": FLOOR_C,
            "margin": {s: MARGIN_C for s in SERIES},
            "fair": {t: round(m["p"] * 100.0, 2) for t, m in markets.items()},
            "why_none": why, "source": os.path.basename(out_path)})
    return len(info), len(markets), why


def paged(get_json: Callable, max_pages: int = 50) -> Callable:
    """get_all(path, params) over a signed reader get_json(path, params) -> the
    page dict (incentive_mm's fair_reader): every page of "markets" by cursor.
    A failed page (or a reader that never ends) falls back to _get_all_default
    (kalshi_reads: signed, then the public endpoint) for the whole list."""
    def get_all(path: str, params: dict) -> list:
        try:
            out: list = []
            cursor = None
            for _ in range(max_pages):
                p = dict(params, limit=1000)
                if cursor:
                    p["cursor"] = cursor
                js = get_json(path, p) or {}
                items = js.get("markets") or []
                out += items
                cursor = js.get("cursor")
                if not cursor or not items:
                    return out
            raise RuntimeError(f"more than {max_pages} pages")
        except Exception as e:  # noqa: BLE001
            _log(f"signed read of {path} failed ({type(e).__name__}: {str(e)[:100]}); "
                 f"reading through kalshi_reads")
            return _get_all_default(path, params)
    return get_all


def _get_all_default(path: str, params: dict) -> list:
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get_all          # noqa: E402
    return kalshi_get_all(path, dict(params, limit=1000), items_key="markets")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--wave", default="", help="also write pvd_wave_tune's --fair-file here")
    a = ap.parse_args(argv)
    n_ev, n_mk, why = write_files(a.out, a.wave or None, _get_all_default)
    d = _read_json(a.out)
    _log(f"{n_ev} far events priced ({n_mk} markets); latest print {d.get('last_print')}, "
         f"mu36 {d.get('mu36')}" + (f"; none: {why}" if why else ""))
    for ev, e in sorted((d.get("events") or {}).items(), key=lambda kv: kv[1]["close"]):
        ms = [m for m in (d.get("markets") or {}).values() if m["event"] == ev]
        if e.get("kind") == "pce":               # ranges, each by its lower edge
            ps = [("low" if m["lo"] is None else f"{m['lo']:g}", m["p"]) for m in
                  sorted(ms, key=lambda m: -math.inf if m["lo"] is None else m["lo"])]
        else:
            ps = [(f"{k:g}", p) for k, p in sorted((m["strike"], m["p"]) for m in ms)]
        _log(f"  {ev} ({e['month']}, {e['days']:.0f}d): "
             + " ".join(f"{k}:{p * 100:.0f}" for k, p in ps))
    _log(yoy_note(a.out))
    _log(pce_note(a.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
