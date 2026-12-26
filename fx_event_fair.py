#!/usr/bin/env python3
"""
fx_event_fair.py -- the LIVE fair value of Kalshi's FX + metals "after economic events"
strikes (KXGOLDEVENT, KXSILVEREVENT, KXCOPPEREVENT, KXUSDJPYEVENT, KXEURUSDEVENT,
KXAUDUSDEVENT, KXUSDMXNEVENT, KXUSDCADEVENT, KXGBPUSDEVENT: "Will gold be above $3,880 one
minute after the Nov 17 release?"), for the IMM's FX event gate. Jack 2026-11-14: "after-economic
events can quote anytime not just when markets are shut, but need a fair value", then "Yes,
build it" to a 15-second live fair in the bot like the crypto strikes' (crypto_event_fair.py).

THE MODEL is wave_fair.py's (the w1113-fxmetals fair since 11/13), refreshed every 15 s
instead of every 15-min pass: "above K at T" = N(ln(S/K) / sqrt(vol_d^2 x (trading days to T +
the Sunday-open gap) + release_sd^2)) (the release term since 2026-11-28), S = the weekend's Friday 5 PM ET close x (the 24/7 source's price now /
its price at that close). The close and the source's own close come from
run-logs/pvd-scan/wave_fair_closes.json, which wave_fair.py (the wave's pass-7 fair_cmd) fills
once a weekend (Kalshi's weekly metals settlements, Yahoo's last FX bar, each checked within
0.5% of its source). No close kept for the current close = no fair for that series: the gate
stands it aside (fails closed). The 24/7 sources (public, no key): Hyperliquid trade.xyz
perps (gold, silver, copper, JPY, EUR, GBP, and the S&P 500 for KXINXEVENT: one call), Kraken
spot FX (AUD/USD, USD/CAD: one call), Bitso (USD/MXN). Pyth, the settlement source, needs a key
for live prices (401). KXINXEVENT's kept close is re-anchored each wave_fair.py run to the latest
regular-hours ^GSPC bar (see SERIES below); the formula here is the same.

MODES (as wave_fair.py):
  weekend  FX and metals shut (Fri 5 PM - Sun 5 PM ET): time from the close; floor 2c (a bid
           at <= 2c / an ask at >= 98c always passes, as pvd_wave_tune's --fair-file).
  weekday  they trade: time from now, the Sunday gap only across a weekend; no fair within
           CUTOFF_H (12 h) of a strike's measurement (the release it settles one minute after
           outweighs the model's vol-error allowance inside that); floor 0 (no fair = nothing
           rests); and a requote term in the margin (below).
  both     the CUTOFF_H counts open-market hours only, weekend or not (OPEN_HOURS_CUTOFF).
THE MARGIN (c) per strike: the 2c base, every series (Jack 2026-11-14: "tighten to 2c"; copper,
6c until that evening: "make copper and all metals/fx at the 2c margin")
+ 100 x VOL_ERR x phi(z)|z| (how far the fair moves under a 25% vol error, as the tune's), and
on weekdays + 100 x phi(z) x REQUOTE_SD x (the source's move over REQUOTE_MIN / the sigma to
the measurement): a quote rests up to ~3 min between requotes while the market moves. A wave
book (every one of these strikes is a wave book) bids at most fair - margin and asks at least
fair + margin, in whole cents, floors apart: bid_max / ask_min, live every cycle.
JUMP HOLD: a source whose price moved more than JUMP_SD of its series' daily sigma inside
JUMP_WINDOW_SECS (5 min) holds the series JUMP_HOLD_SECS (5 min), as crypto's 1%.
STALE: the gate (incentive_mm.fx_event_gate) stands a series aside once its source's last
good read is FX_EVENT_TTL_SECS (180 s) old.

THE YIELD EVENTS (2026-12-17): KX2YRRATEEVENT / KX30YRRATEEVENT ("2-year Treasury yield above
4.80% at 8:45am ET?") off the bot's live CNBC yields, not a 24/7 proxy: YIELD_SERIES below.

THE PESO'S CCL (2026-12-19): KXUSDARSCCL ("USD/ARS CCL above 1,775 on Dec 30?", BYMA's AL30 / AL30C
close) off ccl_fair.py: its own sources, calendar, contract check and 2c edge; the same snapshot,
gate, holds and --fair-file as the rest.
THE BRAZILIAN REAL (2026-12-26): KXUSDBRLH ("USD/BRL above 5.6977 at 8:30 AM ET on Dec 28?", Pyth's
FX.USD/BRL) off brl_fair.py the same way; its cutoff counts the FX ladders' open-market hours.

Dry read (no orders):  python fx_event_fair.py [KXGOLDEVENT,KXUSDJPYEVENT]
The yield, CCL and BRL waves' fair files:  python fx_event_fair.py --fair-file OUT.json --series KX2YRRATEEVENT,...
"""

import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import time
import urllib.request
from collections import deque
from datetime import datetime, timedelta, timezone
from statistics import NormalDist
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

import brl_fair
import ccl_fair

HERE = os.path.dirname(os.path.abspath(__file__))
ET = ZoneInfo("America/New_York")
CLOSES_FILE = os.environ.get("IMM_FX_EVENT_CLOSES_FILE",
                             os.path.join(HERE, "run-logs", "pvd-scan", "wave_fair_closes.json"))

# wave_fair.py's (keep in step: test_fx_event_fair checks them against it)
# KXINXEVENT (Jack 2026-11-19: "Build a fair, then list"): the S&P 500 "after economic events"
# strikes ("S&P 500 at least 7,300 after Michigan sentiment?", the index at 10:14:59 AM ET),
# priced like the FX ones off Hyperliquid's trade.xyz SP500 perp (24/7, ~$300M a day). Its kept
# "close" is not the Friday close: wave_fair.py re-anchors it to the latest regular-hours
# ^GSPC 5-min bar and the perp's bar at the same minute (SESSION_ANCHOR there), because the
# perp's basis to the index moved -0.15% to +0.06% between the 11/13-11/18 closes. vol_d 1.25%
# = VIX 24.6 on 11/18 (/ sqrt(390) of this model's units a year; 20-day realized 22.3%).
SERIES = ("KXUSDJPYEVENT", "KXEURUSDEVENT", "KXAUDUSDEVENT", "KXUSDMXNEVENT", "KXUSDCADEVENT",
          "KXGBPUSDEVENT", "KXGOLDEVENT", "KXSILVEREVENT", "KXCOPPEREVENT", "KXINXEVENT")
# the vol table as set 11/13-11/19 (what the jump hold keeps, and IMM_FX_VOL=1113 restores)
VOL_D_1113 = {"KXUSDJPYEVENT": .0057, "KXEURUSDEVENT": .0044, "KXAUDUSDEVENT": .0063,
              "KXUSDMXNEVENT": .0076, "KXUSDCADEVENT": .0038, "KXGBPUSDEVENT": .0050,
              "KXGOLDEVENT": .0113, "KXSILVEREVENT": .019, "KXCOPPEREVENT": .0139,
              "KXINXEVENT": .0125}
# THE FX VOL, MEASURED (Jack 2026-11-28: "fix vol on FX", after KXEURUSDEVENT-03DEC260930-T11075
# bought 6,508 @11c at an 11.2c fair while the book's whole ladder priced ~6% a year against the
# fair's ~9%; a seller took 10,457 in one second and the book went to 3x4 with spot flat).
# Measured 11/28 (scratchpad fxvol/, read-only):
#  - THE DIFFUSION: log moves on Yahoo 1h bars over 6 months ran 52-74% of the 11/13 vol (1, 3
#    and 5 open-day windows: 121 / 41 / 26 a pair; pooled 0.59 / 0.59 / 0.67, so the longer
#    horizons most strikes sit at run higher). VOL_D = the 11/13 vol x the LARGEST of a pair's
#    ratios (1 day over 6 months, the last 30 days, 3 days, 5 days): EUR/USD x0.618, GBP x0.603,
#    JPY x0.731, AUD x0.645, CAD x0.741 (rounded), the high side on purpose.
#  - THE RELEASE: every strike settles one minute after a data release, so its move is the
#    diffusion plus the release's own jump. RELEASE_SD adds that jump once, whatever the horizon:
#    sigma = sqrt(VOL_D^2 x trading days + RELEASE_SD^2): 0.348 x the 11/13 vol (0.15% on
#    EUR/USD), fitted on settled events at 12-120 h out against the 1-day diffusion and kept
#    with the higher one above. The 12 h-out moves then score RMS z 1.03; a plain cut to x0.6
#    left them 1.32x its sigma (the tails underpriced where the release is closest).
#  - USD/MXN UNCHANGED: its settled moves ran past even the 11/13 vol (RMS z 1.43-1.90, a trend)
#    and the old vol beat the book there. Gold, silver, copper and the S&P: unchanged, not measured.
# Scored on 365 settled strike-snapshots in 26 events, 24 h and 48 h out: Brier 0.1138 -> 0.1075
# (the book's mid 0.1006); the strikes the old fair put at 3-25c averaged 16.3c -> 10.7c (the
# book 8.3c; 4.1% settled YES), its 75-97c ones 87.7c -> 92.5c (the book 94.3c; 93.7% YES).
# On the 449 live two-sided books of 11/28 the fair sits 3.8c from the mid on average (the old
# vol 3.9c; the 1-day ratios alone 4.4c), and 150 have both sides at the touch inside it (116).
VOL_D = dict(VOL_D_1113, KXUSDJPYEVENT=.0042, KXEURUSDEVENT=.0027, KXAUDUSDEVENT=.0041,
             KXUSDCADEVENT=.0028, KXGBPUSDEVENT=.0030)
RELEASE_SD = {"KXUSDJPYEVENT": .0020, "KXEURUSDEVENT": .0015, "KXAUDUSDEVENT": .0022,
              "KXUSDCADEVENT": .0013, "KXGBPUSDEVENT": .0017}
if os.environ.get("IMM_FX_VOL", "").strip() == "1113":
    VOL_D, RELEASE_SD = dict(VOL_D_1113), {}
PROXY = {"KXGOLDEVENT": ("hl", "xyz:GOLD"), "KXSILVEREVENT": ("hl", "xyz:SILVER"),
         "KXCOPPEREVENT": ("hl", "xyz:COPPER"), "KXUSDJPYEVENT": ("hl", "xyz:JPY"),
         "KXEURUSDEVENT": ("hl", "xyz:EUR"), "KXGBPUSDEVENT": ("hl", "xyz:GBP"),
         "KXAUDUSDEVENT": ("kraken", "AUDUSD"), "KXUSDCADEVENT": ("kraken", "USDCAD"),
         "KXUSDMXNEVENT": ("bitso", "usd_mxn"), "KXINXEVENT": ("hl", "xyz:SP500")}
# "above K" strikes: the FX / metals ones are "greater"; the S&P's are "greater_or_equal" ("at
# least 7,300"), the same probability on a continuous price
ABOVE_STRIKE_TYPES = ("greater", "greater_or_equal")
MARGIN = {s: 2.0 for s in SERIES}        # copper too since 11/14 evening (was 6c)
WEEKEND_GAP_DAYS = 0.5
CUTOFF_H = 12.0
# OPEN-HOURS CUTOFF (Jack 2026-12-09: "pre-event cutoff shouldnt count when markets are shut.
# crypto markets are always live so its different"). The CUTOFF_H window counts only hours the
# market trades -- not the Fri 5 PM - Sun 5 PM ET shut the model's own trading_days skips -- and
# runs in BOTH modes. A strike measured Sunday 19:50 ET (USD/JPY's 13DEC) is out from Friday
# 07:50 ET: 9 h 10 m of Friday trading + 2 h 50 m after the reopen. The calendar 12 h had it out
# only from the Sunday reopen, so the whole window held 2 h 50 m of trading; 4 of 299 events
# had 8-9 shut hours inside their last 12 h. A strike measured inside the shut is out all
# weekend (no trading hour left). The bot's FX NEAR SPOT 24 h counts the same hours
# (incentive_mm.fx_event_hours_left). IMM_FX_CUTOFF_OPEN_HOURS=0 restores calendar hours,
# weekday mode only.
OPEN_HOURS_CUTOFF = os.environ.get("IMM_FX_CUTOFF_OPEN_HOURS", "1").strip() != "0"
WEEKEND_FLOOR, WEEKDAY_FLOOR = 2, 0
# the live fair's own
KRAKEN_KEYS = {"AUDUSD": ("AUDUSD", "ZAUDZUSD"), "USDCAD": ("USDCAD", "ZUSDZCAD")}
META_REFRESH_SECS = 600          # Kalshi market lists
VOL_ERR = 0.25                   # pvd_wave_tune --fair-vol-err
REQUOTE_MIN = 3.0                # how long a quote may rest before the bot requotes it
REQUOTE_SD = 2.0                 # weekday margin: this many sd of the source's move over REQUOTE_MIN
# EDGE (Jack 2026-11-18, on the 11/18 relight: "also 1c of edge is enough", then "0c edge is
# ok"): a strike's margin is EDGE_C alone -- a wave book bids at most the fair and asks at
# least the fair, in whole cents (bid_max = floor(fair - EDGE_C), ask_min = ceil(fair +
# EDGE_C)) -- in place of the 2c base + the 25% vol-error term + the weekday requote term
# (3-9c on that relight). A wave book never leads its book (it joins the walls inside its
# limits), so this lets in the side whose wall sits at or past the fair on our side of it: the
# 96c ask on a 95.4c-fair strike (KXUSDMXNEVENT-16DEC261015-T176000) 1c of edge still kept out.
# A wall that would trade THROUGH the fair (an ask under it, a bid over it) stays out. The jump
# hold, the stale stand-aside and the 12 h cutoff stand. IMM_FX_EVENT_EDGE_C=off restores the
# 11/14 margin; a number sets the edge in cents.
_EDGE_RAW = os.environ.get("IMM_FX_EVENT_EDGE_C", "0").strip().lower()
EDGE_C: Optional[float] = None if _EDGE_RAW in ("off", "none") else float(_EDGE_RAW or 0)
JUMP_SD = 0.35                   # a move > this x the daily sigma inside the window = a jump (BTC 1% ~ 0.36)
# A WIDE BOOK'S MID IS NOT A PRICE (2026-11-14, first live hour): Bitso's weekend USD/MXN book
# flickers -- its spread 0.005% <-> 0.29% as the ask side thins, the mid 0.23% in 3 min -- and
# tripped the jump hold (0.27%) on noise. A read whose spread is wider than MAX_SPREAD is not
# taken; the series keeps its last good price, and a book wide past the gate's TTL stands it aside.
MAX_SPREAD = 0.0012
JUMP_WINDOW_SECS = 300
JUMP_HOLD_SECS = 300

# THE YIELD EVENTS (Jack 2026-12-17: "KX30YRRATEEVENT-13JAN271315, KX2YRRATEEVENT-13JAN270845,
# why isnt it quoting? quote these with a fair. put on similar size to other market-waves"):
# "Will the 2-year Treasury yield be above 4.80% at Jan 13, 2027 8:45am ET?" -- YES iff Pyth's
# security yield (the close of the one-minute candle before the time, 5 dp) is strictly above K.
# Priced off the live 2Y / 30Y CNBC (Tradeweb) yields the bot's Treasury refresher already reads
# every 10 s (treasury_fair.YieldWatch), injected as `yields` -- no 24/7 proxy, no Friday close:
#   p = N((y - K) x 100 / sd),  sd (bp)^2 = sig_d^2 x business days to the time + RELEASE^2 + BASIS^2
# MEASURED 2026-12-17 on Treasury's daily par curve 2023-2026 (990 days; scratchpad, read-only):
#  - sig_d = the trailing 60-day sd of the daily par changes, UNWIDENED (YIELD_VOL_MULT 1.0, not
#    the Treasury gate's x1.25): x sqrt(16 business days) it scored RMS z 0.95 (2Y) / 0.90-0.91
#    (30Y) on the realized 16-day changes, |z| > 1.96 on 4.6-5.9% / 2.5-3.5% of them -- already
#    slightly wide. x1.25 would price the tails ~35% too wide (2Y T440: ~91c vs ~96.5c).
#  - RELEASE: the CPI-day excess sd over 47 CPI days since 2023 (BLS release dates): 2Y 6.1 bp,
#    30Y 3.7 bp (since 6/2024: 3.2 / 2.5); added once, as RELEASE_SD on the FX ladders. The 30Y
#    event is the 13:15 auction on the same CPI day. Every event takes its tenor's CPI term, a
#    13:15 auction or a 10:15 ISM event too (wider there: the safe way).
#  + THE 5Y AND 10Y (Jack 2026-12-17: "make sure the other treasury markets in this family also
#    quote"), measured the same way on 2022-2026's par curve (2Y / 30Y reproduced: 6.0 / 3.75 bp,
#    basis +0.75 / -0.30): release 5Y 6.6 bp, 10Y 4.9 bp; the 60-day sd x sqrt(16) RMS z 0.96 /
#    0.94 (|z| > 1.96 on 4.5% / 2.7%): unwidened as the others; Pyth's settled vs the same day's
#    par -0.21 bp (5Y, 31 events, sd 3.2) / -0.36 bp (10Y, 39, sd 3.0): no offset.
#  - BASIS: CNBC vs Pyth is not measured; Pyth's settled values vs the same day's par close ran
#    +0.75 bp (2Y, 38 events, sd 3.3 incl. the intraday move to 15:30) and -0.3 bp (30Y, 34, sd
#    2.3): no level offset. YIELD_BASIS_BP 1 bp, the Treasury gate's BASIS_SD_BP.
# STAND ASIDE (the strike's err; fails closed): no yield read or no CNBC quote for the tenor, the
# tenor's quote older than treasury_fair.quote_ttl_min (10 min in the NY session), no par-yield
# sigma read yet. HOLD (the series' hold_until, the gate's and the fair hold pull's): inside a
# weekday release window (treasury_fair.RELEASE_WINDOWS_ET: 08:25-08:45, 09:55-10:10 ET) to its
# end, and while the tenor is frozen (>= 3 bp in 10 min: 10 min). The 12 open-market-hour cutoff,
# FX NEAR SPOT (2% of the yield: ~10 bp) and the und:<NAME> group apply as to every series here.
YIELD_SERIES = {"KX2YRRATEEVENT": 2, "KX5YRRATEEVENT": 5, "KX10YRRATEEVENT": 10,
                "KX30YRRATEEVENT": 30}                               # series -> treasury_fair tenor
YIELD_RELEASE_BP = {"KX2YRRATEEVENT": 6.0, "KX5YRRATEEVENT": 6.6, "KX10YRRATEEVENT": 4.9,
                    "KX30YRRATEEVENT": 3.7}
YIELD_VOL_MULT = float(os.environ.get("IMM_YIELD_EVENT_VOL_MULT", "1.0") or 1.0)
YIELD_SIGMA_FLOOR_BP = 3.0
YIELD_BASIS_BP = 1.0
YIELD_MARGIN = 2.0               # the --fair-file base margin, as MARGIN; EDGE_C rules the bot
CCL_SERIES = ccl_fair.SERIES      # USD/ARS CCL at month-end: ccl_fair.CclWatch prices it
BRL_SERIES = brl_fair.SERIES      # USD/BRL at a stated minute: brl_fair.BrlWatch prices it
OWN_EDGE_C = {**{s: ccl_fair.EDGE_C for s in CCL_SERIES},      # the series with a watch of their own
              **{s: brl_fair.EDGE_C for s in BRL_SERIES}}
YIELD_STATUS_FILE = os.environ.get(
    "IMM_TREASURY_STATUS_FILE", os.path.join(HERE, "run-logs", "incentive-mm", "treasury_yield_state.json"))

# THE S&P'S VOL FROM THE LIVE VIX (Jack 2026-12-18: "Build both fixes", to "have the S&P fair read
# the live VIX"). KXINXEVENT priced on a vol typed in on 11/19 (1.25% a day = VIX 24.6 then) while
# the VIX went to 19.5-20.4: its tails were too fat. Now the vol is K x VIX / sqrt(365) (the model
# counts 7/5 x the open weekdays: 365 units a year), the VIX read every 10 min from Yahoo (~15 min
# delayed, extended hours too), else Cboe's daily close; no read under VIX_MAX_AGE_D old = the
# series stands aside (never a stale typed-in number again).
# K = 0.75, the S&P monthly high / low family's K (index_touch_fair.IMPLIED_K), CHECKED here on the
# ladder's own question, "where is the index h sessions on": S&P opens 1-30 sessions after a close,
# 2000-2026 (60,918 moves, 9 strikes each, this model's time units): Brier 0.0833 at 0.75, 0.0875 at
# the raw VIX (1.0), 0.0999 at the fixed 1.25%; the moves' RMS z at 0.75 is 0.98 at 5-15 sessions
# and 1.06 at 20-30 (0.96 / 0.99 since 2023), so it is neither wide nor thin where the strikes sit;
# 1-3 sessions out it is still wide (0.73).
# The und:INX group's 2-sigma shock keeps the LARGER of this and the 1.25% (risk_view), so the
# $5,000 cap never gets looser; the jump hold keeps the 11/13 table (0.44% in 5 min).
# IMM_INX_VOL=fixed restores the 1.25% (env = restart).
SPX_SERIES = "KXINXEVENT"
SPX_VOL_SRC = os.environ.get("IMM_INX_VOL", "vix").strip().lower()
SPX_VIX_K = 0.75
VIX_YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/%5EVIX?interval=5m&range=1d"
VIX_CBOE_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"
VIX_REFRESH_SECS, VIX_RETRY_SECS = 600, 60
VIX_MAX_AGE_D = 4.0              # Friday's 16:15 ET print to a holiday Tuesday's open = 3.7 days
VIX_RANGE = (5.0, 150.0)

# THE WEEKEND YIELD HOLD (Jack 2026-12-18: "Build both fixes", to "pull the Treasury quotes whenever
# the S&P's 24/7 price jumps on a weekend, and keep them off until Sunday's reopen"). While Treasuries
# are shut (Fri 17:00 - Sun 18:00 ET and the SIFMA full closes: treasury_fair.quote_ttl_min None) the
# yield strikes rest on the last CNBC quote, and no 24/7 yield exists to re-price them. The S&P perp
# trades all weekend. While they are shut it HOLDS all four series -- the gate and the fair hold
# pull take every order -- from the moment it
#   * trips its own jump hold (JUMP_SD: 0.44% in 5 min), or
#   * is SHUT_MOVE_PCT (0.6%) or more from where it was when the yields last traded,
# until Treasuries reopen (then the stale-quote rule keeps them out until a tenor trades again).
# With no S&P price under SHUT_PX_TTL_SECS old, or none kept from the close, they stand aside too.
# MEASURED on 28 weekends (perp hourly bars 5/29-12/13 2026 vs the 2Y / 10Y note futures' Sunday
# reopen; bp by approximate duration): 7 reopened 3+ bp away. The 0.6% rule fired on 10 weekends and
# caught 5 of the 7; 0.44% caught the same 5 and fired on 15, 0.8% caught 2; a fast move alone
# (0.44% inside ONE HOUR, wider than the 5-min jump) caught 3 of 7 on 9 weekends -- hence both.
# The hold is kept in the status file ("yield_shut"), so a restart does not lift it. "aside" there =
# [first, last] second of the latest stretch it (or a quote too old, after a reopen) kept the yields
# out: pvd_wave_pace's floor check leaves those cycles out, as it does Kalshi's closures (12/10: a
# 2-hour closure read as downtime turned 59 FX strikes off).
# IMM_YIELD_SHUT_GUARD=0 = off; IMM_YIELD_SHUT_MOVE_PCT sets the 0.6 (env = restart).
YIELD_SHUT_GUARD = os.environ.get("IMM_YIELD_SHUT_GUARD", "1").strip() != "0"
SHUT_MOVE_PCT = float(os.environ.get("IMM_YIELD_SHUT_MOVE_PCT", "0.6") or 0.6)
SHUT_PX_TTL_SECS = 180           # the gate's TTL on the perp itself
SHUT_BLIND_SECS = 60             # a blind stand-aside renews this far ahead at every read
SHUT_REF_FRESH_SECS = 300        # a yield quote this recent = Treasuries are trading now
SHUT_REF_GAP_SECS = 3600         # the kept S&P price must sit this near the last yield quote
SHUT_JOIN_SECS = 600             # stretches out closer than this are one (a restart inside a hold)


def _get(url: str, body: dict = None, timeout: float = 10.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json",
                                                          "User-Agent": "fx_event_fair"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def fetch_mids(get: Callable = None) -> Tuple[Dict[str, float], Dict[str, str]]:
    """({series: the 24/7 source's mid now}, {series: why not}): one Hyperliquid call for the
    six xyz perps, one Kraken ticker for AUD/USD + USD/CAD, one Bitso ticker for USD/MXN."""
    get = get or _get
    out: Dict[str, float] = {}
    err: Dict[str, str] = {}
    by_src: Dict[str, List[str]] = {}
    for s, (src, _sym) in PROXY.items():
        by_src.setdefault(src, []).append(s)
    try:
        meta, ctx = get("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs", "dex": "xyz"})
        mids = {u["name"]: float(c.get("midPx") or c.get("markPx")) for u, c in zip(meta["universe"], ctx)
                if (c.get("midPx") or c.get("markPx"))}
        for s in by_src.get("hl", []):
            if mids.get(PROXY[s][1], 0) > 0:
                out[s] = mids[PROXY[s][1]]
            else:
                err[s] = f"hl:{PROXY[s][1]} not in the list"
    except Exception as e:  # noqa: BLE001
        for s in by_src.get("hl", []):
            err[s] = f"hl: {type(e).__name__}: {str(e)[:80]}"
    try:
        pairs = [PROXY[s][1] for s in by_src.get("kraken", [])]
        res = get("https://api.kraken.com/0/public/Ticker?pair=" + ",".join(pairs))["result"]
        for s in by_src.get("kraken", []):
            pair = PROXY[s][1]
            row = next((res[k] for k in KRAKEN_KEYS.get(pair, (pair,)) if k in res), None)
            if row is None:
                err[s] = f"kraken:{pair} not in the reply"
                continue
            b, a = float(row["b"][0]), float(row["a"][0])
            if not (0 < b <= a):
                err[s] = f"kraken:{pair} bad book {b} / {a}"
                continue
            if (a - b) / ((a + b) / 2) > MAX_SPREAD:
                err[s] = f"kraken:{pair} book {100 * (a - b) / ((a + b) / 2):.2f}% wide"
                continue
            out[s] = (b + a) / 2
    except Exception as e:  # noqa: BLE001
        for s in by_src.get("kraken", []):
            err[s] = f"kraken: {type(e).__name__}: {str(e)[:80]}"
    for s in by_src.get("bitso", []):
        try:
            t = get(f"https://api.bitso.com/v3/ticker/?book={PROXY[s][1]}")["payload"]
            b, a = float(t["bid"]), float(t["ask"])
            if not (0 < b <= a):
                raise ValueError(f"bad book {b} / {a}")
            if (a - b) / ((a + b) / 2) > MAX_SPREAD:
                err[s] = f"bitso:{PROXY[s][1]} book {100 * (a - b) / ((a + b) / 2):.2f}% wide"
                continue
            out[s] = (b + a) / 2
        except Exception as e:  # noqa: BLE001
            err[s] = f"bitso: {type(e).__name__}: {str(e)[:80]}"
    return out, err


def _get_text(url: str, timeout: float = 5.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_vix(now_ts: float, get_text: Callable = None) -> dict:
    """{"v": the VIX, "ts", "src"}: Yahoo's ^VIX (the last print, ~15 min delayed), else Cboe's
    last daily close (16:15 ET). A print out of VIX_RANGE, from the future or over VIX_MAX_AGE_D
    old is refused; ValueError with both reasons when neither serves."""
    get_text = get_text or _get_text

    def ok(v, ts):
        if not (VIX_RANGE[0] <= v <= VIX_RANGE[1]):
            raise ValueError(f"implausible VIX {v}")
        if not (-600 <= now_ts - ts <= VIX_MAX_AGE_D * 86400):
            raise ValueError(f"VIX print {(now_ts - ts) / 86400:.1f} days old")
        return v
    why = []
    try:
        m = json.loads(get_text(VIX_YAHOO_URL))["chart"]["result"][0]["meta"]
        ts = float(m["regularMarketTime"])
        return {"v": ok(float(m["regularMarketPrice"]), ts), "ts": ts, "src": "yahoo"}
    except Exception as e:  # noqa: BLE001
        why.append(f"yahoo: {type(e).__name__}: {str(e)[:60]}")
    try:
        row = [r for r in get_text(VIX_CBOE_URL).strip().splitlines() if r[:1].isdigit()][-1].split(",")
        d = datetime.strptime(row[0], "%m/%d/%Y")
        ts = datetime(d.year, d.month, d.day, 16, 15, tzinfo=ET).timestamp()
        return {"v": ok(float(row[-1]), ts), "ts": ts, "src": "cboe close"}
    except Exception as e:  # noqa: BLE001
        why.append(f"cboe: {type(e).__name__}: {str(e)[:60]}")
    raise ValueError("; ".join(why))


def spx_vol_d(vix: float) -> float:
    """The S&P ladder's vol a model day off a VIX level: SPX_VIX_K x VIX / sqrt(365)."""
    return SPX_VIX_K * float(vix) / 100.0 / math.sqrt(365.0)


def fx_shut_window(now: datetime) -> Tuple[datetime, datetime, bool]:
    """(close, reopen, shut): the latest Friday 5 PM ET close at or before `now`, the Sunday
    5 PM ET reopen after it (UTC), and whether `now` is between them. DST-aware."""
    loc = now.astimezone(ET)
    fri = (loc - timedelta(days=(loc.weekday() - 4) % 7)).date()
    close = datetime(fri.year, fri.month, fri.day, 17, 0, tzinfo=ET)
    if close > loc:
        fri -= timedelta(days=7)
        close = datetime(fri.year, fri.month, fri.day, 17, 0, tzinfo=ET)
    sun = fri + timedelta(days=2)
    c = close.astimezone(timezone.utc)
    r = datetime(sun.year, sun.month, sun.day, 17, 0, tzinfo=ET).astimezone(timezone.utc)
    return c, r, c <= now < r


def _next_reopen(a: datetime) -> datetime:
    _c, r, _s = fx_shut_window(a)
    if r > a:
        return r
    x = a
    for _ in range(8):
        x += timedelta(days=1)
        c2, r2, _s2 = fx_shut_window(x)
        if c2 > a:
            return r2
    raise ValueError("no Friday close within 8 days")


def _shut(x: datetime) -> bool:
    lo = x.astimezone(ET)
    wd, h = lo.weekday(), lo.hour
    return wd == 5 or (wd == 4 and h >= 17) or (wd == 6 and h < 17)


def open_hours(a: datetime, b: datetime) -> float:
    """Hours FX / metals trade from a to b: the calendar hours less every Friday 5 PM - Sunday
    5 PM ET shut inside them (fx_shut_window's, DST-aware: _shut's hours); 0 when b is not after
    a. A week per step, so a strike a month out costs five."""
    if b <= a:
        return 0.0
    s = (b - a).total_seconds()
    c, r, _shut_now = fx_shut_window(a)          # the latest close at or before a
    while c < b:
        s -= max(0.0, (min(r, b) - max(c, a)).total_seconds())
        fri = (c.astimezone(ET) + timedelta(days=7)).date()
        sun = fri + timedelta(days=2)
        c = datetime(fri.year, fri.month, fri.day, 17, 0, tzinfo=ET).astimezone(timezone.utc)
        r = datetime(sun.year, sun.month, sun.day, 17, 0, tzinfo=ET).astimezone(timezone.utc)
    return s / 3600.0


def hours_to_measurement(now: datetime, t: datetime, series: Optional[str] = None) -> float:
    """The hours a pre-event window counts from now to the measurement t: open-market hours
    (OPEN_HOURS_CUTOFF), else calendar hours. A CCL series' are BYMA's, always."""
    if series in CCL_SERIES:
        return ccl_fair.open_hours(now, t)
    if OPEN_HOURS_CUTOFF:
        return open_hours(now, t)
    return (t - now).total_seconds() / 3600.0


def trading_days(t: datetime, t0: datetime, weekday_from: Optional[datetime] = None) -> float:
    """Open-market days from the close t0 (or weekday_from, a moment while FX trades) to t,
    x 7/5, + the Sunday-open gap (from weekday_from: only if a reopen lies before t)."""
    d, x = 0.0, (weekday_from or t0)
    while x < t:
        step = min(t, x.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1))
        if not _shut(x):
            d += (step - x).total_seconds() / 86400
        x = step
    gap = WEEKEND_GAP_DAYS if weekday_from is None or _next_reopen(weekday_from) <= t else 0.0
    return max(d * 7 / 5, 0.02) + gap


def sigma(series: str, t_days: float, vol_d: Optional[float] = None) -> float:
    """The log sd of a strike's move to its measurement: the diffusion over `t_days` (VOL_D, or
    vol_d when given: the S&P's live one) and the release's jump once (RELEASE_SD, 0 where
    unmeasured)."""
    return math.sqrt((vol_d or VOL_D[series]) ** 2 * t_days + RELEASE_SD.get(series, 0.0) ** 2)


def _phi(z: float) -> float:
    return math.exp(-0.5 * z * z) / math.sqrt(2 * math.pi)


def _N(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def strike_fair(series: str, spot: float, strike: float, t_days: float, weekday: bool,
                vol_d: Optional[float] = None) -> Tuple[float, float, int, int]:
    """(p 0-1, margin c, bid_max, ask_min) for one "above strike" market; vol_d: sigma's."""
    sig = sigma(series, t_days, vol_d)
    z = math.log(spot / strike) / sig
    p = _N(z)
    if EDGE_C is not None:
        m = EDGE_C                   # EDGE: 0c of edge is ok (Jack 2026-11-18)
    else:
        m = MARGIN[series] + 100 * VOL_ERR * _phi(z) * abs(z)
        if weekday:
            sig_rq = (vol_d or VOL_D[series]) * math.sqrt(REQUOTE_MIN / 1440 * 7 / 5)
            m += 100 * _phi(z) * REQUOTE_SD * sig_rq / sig
    floor = WEEKDAY_FLOOR if weekday else WEEKEND_FLOOR
    bid_max = max(floor, int(math.floor(100 * p - m + 1e-9)))
    ask_min = min(100 - floor, int(math.ceil(100 * p + m - 1e-9)))
    return p, m, bid_max, ask_min


def risk_view(series: str, spot: float, strike: float, t_days: float, vol_d: Optional[float] = None) -> dict:
    """{"p", "sd", "sig_d"}: the model's YES probability, the log sd to the measurement and
    one day's vol -- what the bot's per-underlying group (incentive_mm CORRELATED EXPOSURE
    GROUPS, und:<NAME>; Jack 2026-12-12: "build A at $3k") prices a held strike's move with.
    Cut strikes carry it too: a position held into the last 12 h still rides the price. The
    gate never reads it (a cut strike keeps its err and stands aside). A live vol_d (the S&P's)
    sets sd; sig_d keeps the larger of it and VOL_D, so the shock never shrinks under the table."""
    sd = sigma(series, t_days, vol_d)
    return {"p": round(_N(math.log(spot / strike) / sd), 6), "sd": round(sd, 6),
            "sig_d": max(VOL_D[series], vol_d or 0.0)}


def _tf():
    import treasury_fair                 # the yield events only: the FX path never needs it
    return treasury_fair


def business_days(now: datetime, t: datetime) -> float:
    """Business days from now to t (treasury_fair.business_day: weekdays less the SIFMA full
    closes), each ET day counted by its share of 24 h when it is one -- the unit the par-curve
    sigma is measured in (one change a business day)."""
    tf = _tf()
    d, x = 0.0, now
    while x < t:
        loc = x.astimezone(ET)
        nd = loc.date() + timedelta(days=1)
        step = min(t, datetime(nd.year, nd.month, nd.day, tzinfo=ET).astimezone(timezone.utc))
        if tf.business_day(loc.date()):
            d += (step - x).total_seconds() / 86400.0
        x = step
    return d


def yield_sigma_bp(series: str, sig_d_bp: float, t_bd: float) -> float:
    """The sd (bp) of a yield strike's move to its time: the diffusion over t_bd business days,
    the release once and the CNBC-vs-Pyth basis (YIELD_RELEASE_BP, YIELD_BASIS_BP)."""
    return math.sqrt(sig_d_bp ** 2 * max(t_bd, 1.0 / 48.0) + YIELD_RELEASE_BP.get(series, 0.0) ** 2
                     + YIELD_BASIS_BP ** 2)


def yield_strike_fair(series: str, y: float, strike: float, sig_d_bp: float, t_bd: float
                      ) -> Tuple[float, float, int, int, float]:
    """(p 0-1, margin c, bid_max, ask_min, sd bp) for one "above K%" yield strike: the yield
    (y, in %) normal with sd yield_sigma_bp; the margin EDGE_C (0c live), else the 11/14 one in
    bp terms (the 2c base + the 25% vol-error term + the requote term); floor 0: no fair, nothing
    rests."""
    sd = yield_sigma_bp(series, sig_d_bp, t_bd)
    z = (y - strike) * 100.0 / sd
    p = _N(z)
    if EDGE_C is not None:
        m = EDGE_C
    else:
        m = (YIELD_MARGIN + 100 * VOL_ERR * _phi(z) * abs(z)
             + 100 * _phi(z) * REQUOTE_SD * sig_d_bp * math.sqrt(REQUOTE_MIN / 1440) / sd)
    bid_max = max(WEEKDAY_FLOOR, int(math.floor(100 * p - m + 1e-9)))
    ask_min = min(100 - WEEKDAY_FLOOR, int(math.ceil(100 * p + m - 1e-9)))
    return p, m, bid_max, ask_min, sd


def release_window_end(now: datetime) -> Optional[datetime]:
    """The end (UTC) of the weekday release window now is inside (treasury_fair.RELEASE_WINDOWS_ET,
    as its _in_windows reads them), else None."""
    tf = _tf()
    et = now.astimezone(ET)
    if et.weekday() >= 5:
        return None
    m = et.hour * 60 + et.minute
    for part in (tf.RELEASE_WINDOWS_ET or "").split(","):
        try:
            a, b = part.strip().split("-")
            lo, hi = int(a[:2]) * 60 + int(a[3:5]), int(b[:2]) * 60 + int(b[3:5])
        except ValueError:
            continue
        if lo <= m < hi:
            return datetime(et.year, et.month, et.day, hi // 60, hi % 60, tzinfo=ET).astimezone(timezone.utc)
    return None


def yield_shut_end(now: datetime) -> Optional[datetime]:
    """When Treasuries trade again (UTC) if they are shut at `now` (treasury_fair.quote_ttl_min
    None: Fri 17:00 - Sun 18:00 ET, SIFMA full closes), else None."""
    tf = _tf()
    if tf.quote_ttl_min(now) is not None:
        return None
    x = now.replace(minute=0, second=0, microsecond=0)
    for _ in range(24 * 10):
        x += timedelta(hours=1)
        if tf.quote_ttl_min(x) is not None:
            return x
    return x


def yields_from_watch(watch) -> Optional[dict]:
    """The bot's live yield read (treasury_fair.YieldWatch, its refresher's) as the yield events
    price it: {"read_at", "quotes": {tenor: {"y", "ts"}}, "freeze_until": {tenor: ts},
    "sigma_bp": {tenor: the raw daily par sd, bp}} -- only a sigma actually read, never the
    defaults; None with no watch."""
    if watch is None:
        return None
    with watch.lock:
        return {"read_at": float(watch.read_at or 0.0),
                "quotes": {t: {"y": float(q["y"]), "ts": float(q["ts"])} for t, q in watch.quotes.items()},
                "freeze_until": {t: float(u or 0.0) for t, u in watch.freeze_until.items()},
                "sigma_bp": {t: 100.0 * float(v) for t, v in watch.sigma.items() if isinstance(t, int)}}


def yields_from_status(path: str = YIELD_STATUS_FILE) -> Optional[dict]:
    """The same read from the bot's treasury_yield_state.json (YieldWatch.status(), written once
    a minute: quotes by symbol, "sigma_raw_bp" since 2026-12-17, the freezes still ahead); None
    when unreadable."""
    tf = _tf()
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh) or {}
    except (OSError, ValueError):
        return None
    sym = {v: k for k, v in tf.TENOR_SYMBOLS.items()}

    def ts(s):
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    try:
        return {"read_at": ts(d["read_at"]) if d.get("read_at") else 0.0,
                "quotes": {sym[s]: {"y": float(q["y"]), "ts": ts(q["ts"])}
                           for s, q in (d.get("quotes") or {}).items() if s in sym},
                "freeze_until": {sym[s]: ts(u) for s, u in (d.get("frozen") or {}).items() if s in sym},
                "sigma_bp": {sym[s]: float(v) for s, v in (d.get("sigma_raw_bp") or {}).items() if s in sym}}
    except (KeyError, TypeError, ValueError):
        return None


def yield_series_entry(s: str, yr: Optional[dict], now_ts: float) -> dict:
    """The snapshot's series entry for a yield series off the yield read yr (yields_from_watch's
    shape): its err stands every strike aside, its hold_until (hold_why) holds the series."""
    tf = _tf()
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    tenor = YIELD_SERIES[s]
    name = tf.TENOR_SYMBOLS.get(tenor, f"{tenor}Y")
    q = ((yr or {}).get("quotes") or {}).get(tenor)
    sig = ((yr or {}).get("sigma_bp") or {}).get(tenor)
    e = None
    if yr is None:
        e = "no Treasury yield read (the bot's CNBC refresher)"
    elif not q:
        e = f"no CNBC quote for {name}"
    elif not sig:
        e = f"no par-yield sigma read for {name} yet"
    else:
        ttl = tf.quote_ttl_min(now)
        if ttl is not None and now_ts - float(q["ts"]) > ttl * 60:
            e = f"{name} last traded {(now_ts - float(q['ts'])) / 60:.0f}m ago"
    hold, why = 0.0, None
    fz = float(((yr or {}).get("freeze_until") or {}).get(tenor) or 0.0)
    if fz > now_ts:
        hold, why = fz, f"{name} moving (>= {tf.MOVE_BP:g} bp in {tf.MOVE_WINDOW_MIN:g} min)"
    rw = release_window_end(now)
    if rw is not None and rw.timestamp() > hold:
        hold, why = rw.timestamp(), f"release window (to {rw.astimezone(ET):%H:%M} ET)"
    read_at = float((yr or {}).get("read_at") or 0.0)
    return {"mid": q["y"] if q else None, "mid_ts": read_at or None, "ref": None, "close": None,
            "spot": float(q["y"]) if (q and not e) else None, "hold_until": hold or None,
            "hold_why": why, "err": e, "kind": "yield", "tenor": name,
            "quote_ts": float(q["ts"]) if q else None,
            "sig_d_bp": round(max(YIELD_SIGMA_FLOOR_BP, float(sig) * YIELD_VOL_MULT), 4) if sig else None}


def _close_dt(market: dict) -> Optional[datetime]:
    s = market.get("close_time") or market.get("expected_expiration_time")
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


class FxEventWatch:
    """The refresher's state: market lists every META_REFRESH_SECS, the kept closes when the
    file changes, the sources' mids every refresh(); `snap` is what the gate reads.

    snap = {"checked_ts", "mode", "close_at", "series": {series: {mid, mid_ts, ref, close,
    spot, hold_until, err} (a yield series also hold_why, kind, tenor, quote_ts, sig_d_bp)},
    "markets": {ticker: {series, strike, close_ts, t_days, p, margin, bid_max, ask_min, spot_ts,
    hold_until, risk} or {series, err[, cut, risk]}}, "errors", "model", "yield_shut"}; the S&P's
    series entry also vol_d, vol_src (THE S&P'S VOL FROM THE LIVE VIX)."""

    def __init__(self, get_json: Optional[Callable[[str, dict], dict]],
                 series: Callable[[], Iterable[str]] = lambda: SERIES,
                 closes_path: str = CLOSES_FILE,
                 fetch: Optional[Callable[[], Tuple[Dict[str, float], Dict[str, str]]]] = None,
                 yields: Optional[Callable[[], Optional[dict]]] = None,
                 vix: Optional[Callable[[float], dict]] = None, state_path: Optional[str] = None,
                 ccl: Optional[ccl_fair.CclWatch] = None, brl: Optional[brl_fair.BrlWatch] = None):
        self.get_json = get_json
        self.series_fn = series
        self.closes_path = closes_path
        self._fetch = fetch or fetch_mids
        self._yields = yields                     # the yield events' read (yields_from_watch's shape)
        self.meta_at = 0.0
        self.markets: List[dict] = []
        self.kept: dict = {}
        self.kept_mtime: Optional[float] = None
        self.mid: Dict[str, dict] = {}            # series -> {mid, ts}
        self.hist: Dict[str, Deque[Tuple[float, float]]] = {}
        self.hold_until: Dict[str, float] = {}
        self.snap: Optional[dict] = None
        self._fetch_vix = vix or fetch_vix
        self.vix: Optional[dict] = None           # {"v", "ts", "src"}
        self.vix_next, self.vix_err = 0.0, "not read yet"
        # THE WEEKEND YIELD HOLD's {"ref", "ref_ts"[, "hold_until", "why"]}, kept over a restart
        self.shut: dict = self._load_shut(state_path)
        self.ccl = ccl or ccl_fair.CclWatch(state=self._load_own(state_path, "ccl"))
        self.brl = brl or brl_fair.BrlWatch(state=self._load_own(state_path, "brl"))

    @staticmethod
    def _load_own(path: Optional[str], key: str) -> dict:
        """The last run's keep() of the CCL's or the real's watch ("ccl" / "brl" in the status file);
        {} with none."""
        try:
            with open(path, encoding="utf-8") as fh:
                return dict((json.load(fh) or {}).get(key) or {})
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    @staticmethod
    def _load_shut(path: Optional[str]) -> dict:
        """The last run's "yield_shut" from the status file; {} when there is none to read."""
        if not path:
            return {}
        try:
            with open(path, encoding="utf-8") as fh:
                d = (json.load(fh) or {}).get("yield_shut") or {}
            out = {k: float(d[k]) for k in ("ref", "ref_ts", "hold_until") if d.get(k) is not None}
            if out.get("hold_until") and d.get("why"):
                out["why"] = str(d["why"])
            if d.get("aside"):
                a, b = d["aside"]
                out["aside"] = [float(a), float(b)]
            return out
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _spx_vol(self, now_ts: float) -> Tuple[Optional[float], str]:
        """(the S&P ladder's vol a model day, its source), or (None, why not): THE S&P'S VOL FROM
        THE LIVE VIX. A failed read keeps the last one to VIX_MAX_AGE_D."""
        if SPX_VOL_SRC == "fixed":
            return VOL_D[SPX_SERIES], f"fixed {100 * VOL_D[SPX_SERIES]:g}%"
        if now_ts >= self.vix_next:
            try:
                self.vix, self.vix_err = self._fetch_vix(now_ts), ""
                self.vix_next = now_ts + VIX_REFRESH_SECS
            except Exception as e:  # noqa: BLE001
                self.vix_err = str(e)[:160] or type(e).__name__
                self.vix_next = now_ts + VIX_RETRY_SECS
        v = self.vix
        if not v or now_ts - float(v["ts"]) > VIX_MAX_AGE_D * 86400:
            return None, f"no live VIX ({self.vix_err or 'the last print is too old'})"
        return spx_vol_d(v["v"]), f"VIX {v['v']:.2f} ({v['src']}) x{SPX_VIX_K:g}"

    def _mark_aside(self, now_ts: float) -> None:
        a, b = self.shut.get("aside") or (now_ts, now_ts)
        self.shut["aside"] = [a if now_ts - b <= SHUT_JOIN_SECS else now_ts, now_ts]

    def _yield_shut(self, ser: Dict[str, dict], yr: Optional[dict], ref_kept, now_ts: float) -> None:
        """THE WEEKEND YIELD HOLD: hold every yield series in `ser` from an S&P move while Treasuries
        are shut until they reopen. While they trade: keep the S&P price of the last moment a yield
        quote was fresh, and lift the hold. ref_kept: the S&P source's price at the index's last
        session bar (wave_fair.py's anchor), for a start with no price of its own kept."""
        g, now = self.shut, datetime.fromtimestamp(now_ts, timezone.utc)
        md = self.mid.get(SPX_SERIES) or {}
        px = float(md["mid"]) if md.get("mid") and now_ts - float(md["ts"]) <= SHUT_PX_TTL_SECS else None
        q_ts = max((float(q["ts"]) for q in ((yr or {}).get("quotes") or {}).values()), default=0.0)
        end = yield_shut_end(now)
        if end is None or now_ts - q_ts <= SHUT_REF_FRESH_SECS:
            if px and now_ts - q_ts <= SHUT_REF_FRESH_SECS:
                g["ref"], g["ref_ts"] = px, now_ts
            if end is None:
                g.pop("hold_until", None)
                g.pop("why", None)
                if now_ts - q_ts > 60 * _tf().quote_ttl_min(now):
                    self._mark_aside(now_ts)         # no tenor has traded since: still out
                return
        hold, why = float(g.get("hold_until") or 0.0), g.get("why")
        if hold <= now_ts:
            own = g.get("ref") and abs(float(g.get("ref_ts") or 0.0) - q_ts) <= SHUT_REF_GAP_SECS
            ref = float(g["ref"]) if own else float(ref_kept or 0.0)
            ref_ts = float(g["ref_ts"]) if own else 0.0
            j = float(self.hold_until.get(SPX_SERIES) or 0.0)
            till = f"Treasuries shut to {end.astimezone(ET):%a %H:%M} ET"
            if px is None or ref <= 0:
                # blind: aside until the next read, nothing latched
                hold = now_ts + SHUT_BLIND_SECS
                why = ("no live S&P price" if px is None else "no S&P price kept from the close") + f", {till}"
            elif j > now_ts and j - JUMP_HOLD_SECS - JUMP_WINDOW_SECS >= ref_ts:
                # its whole 5-min window came after the yields last traded
                hold, why = end.timestamp(), (f"S&P jump hold, {100 * (px / ref - 1):+.2f}% since the yields "
                                              f"last traded; {till}")
            elif abs(px / ref - 1.0) * 100.0 >= SHUT_MOVE_PCT:
                hold, why = end.timestamp(), f"S&P {100 * (px / ref - 1):+.2f}% since the yields last traded; {till}"
            else:
                return
            if hold == end.timestamp():
                g["hold_until"], g["why"] = hold, why
        self._mark_aside(now_ts)
        for s, v in ser.items():
            if s in YIELD_SERIES and float(v.get("hold_until") or 0.0) < hold:
                v["hold_until"], v["hold_why"] = hold, why

    def _series(self) -> List[str]:
        return sorted({s for s in self.series_fn() if s in PROXY or s in YIELD_SERIES or s in OWN_EDGE_C})

    def _list_markets(self) -> List[dict]:
        out: List[dict] = []
        for s in self._series():
            cursor = None
            for _ in range(20):
                params = {"series_ticker": s, "status": "open", "limit": 1000}
                if cursor:
                    params["cursor"] = cursor
                body = self.get_json("/markets", params) if self.get_json else {}
                out += [m for m in (body or {}).get("markets") or [] if isinstance(m, dict)]
                cursor = (body or {}).get("cursor")
                if not cursor:
                    break
        return out

    def _load_kept(self) -> None:
        try:
            mt = os.path.getmtime(self.closes_path)
        except OSError:
            self.kept, self.kept_mtime = {}, None
            return
        if mt != self.kept_mtime:
            try:
                with open(self.closes_path, encoding="utf-8") as fh:
                    k = json.load(fh)
                self.kept, self.kept_mtime = (k if isinstance(k, dict) else {}), mt
            except (OSError, ValueError):
                pass                              # keep the last good read

    def _jump(self, s: str, now_ts: float, px: float) -> None:
        h = self.hist.setdefault(s, deque())
        h.append((now_ts, px))
        while h and now_ts - h[0][0] > JUMP_WINDOW_SECS:
            h.popleft()
        lo, hi = min(x for _t, x in h), max(x for _t, x in h)
        thr = JUMP_SD * VOL_D_1113[s]          # the 11/13 vol: the hold as tuned (2026-11-28)
        if lo > 0 and (px / lo - 1.0 > thr or 1.0 - px / hi > thr):
            self.hold_until[s] = now_ts + JUMP_HOLD_SECS

    def refresh(self, now_ts: Optional[float] = None) -> dict:
        now_ts = time.time() if now_ts is None else now_ts
        now = datetime.fromtimestamp(now_ts, timezone.utc)
        errors: List[str] = []
        if now_ts - self.meta_at >= META_REFRESH_SECS or not self.markets:
            try:
                self.markets = self._list_markets()
                self.meta_at = now_ts
            except Exception as e:                       # keep the last list
                errors.append(f"markets: {type(e).__name__}: {str(e)[:100]}")
        self._load_kept()
        t0, reopen, shut = fx_shut_window(now)
        weekday = not shut
        wk = self.kept.get(t0.strftime("%Y-%m-%dT%H:%MZ")) or {}
        close, refs = wk.get("close") or {}, wk.get("venue_ref") or {}
        mine = self._series()
        try:
            # a yield-only watch (the wave's --fair-file run) reads no 24/7 source
            mids, m_err = self._fetch() if any(s in PROXY for s in mine) else ({}, {})
        except Exception as e:  # noqa: BLE001
            mids, m_err = {}, {s: f"{type(e).__name__}: {str(e)[:80]}" for s in PROXY}
        yr = None
        if any(s in YIELD_SERIES for s in mine):
            try:
                yr = self._yields() if self._yields else None
            except Exception as e:  # noqa: BLE001 -- no read: every yield strike stands aside
                errors.append(f"yields: {type(e).__name__}: {str(e)[:80]}")
        for s, px in mids.items():
            if px > 0:
                self.mid[s] = {"mid": px, "ts": now_ts}
                self._jump(s, now_ts, px)
        for s, why in m_err.items():
            errors.append(f"{s}: {why}")
        ser: Dict[str, dict] = {}
        for s in mine:
            if s in YIELD_SERIES:
                ser[s] = yield_series_entry(s, yr, now_ts)
                continue
            if s in OWN_EDGE_C:
                ccl = s in CCL_SERIES
                try:
                    ser[s] = (self.ccl if ccl else self.brl).entry(now_ts)
                except Exception as e:  # noqa: BLE001 -- its strikes stand aside; the other series go on
                    ser[s] = {"kind": "ccl" if ccl else "brl", "err": f"{type(e).__name__}: {str(e)[:100]}"}
                if ser[s]["err"]:
                    errors.append(f"{s}: {ser[s]['err']}")
                continue
            md = self.mid.get(s)
            c, r = close.get(s), refs.get(s)
            e = None
            if not c:
                e = f"no close kept for the {t0:%m/%d %H:%MZ} close yet (wave_fair.py fills it)"
            elif not r:
                e = "no 24/7 price at the close kept"
            elif not md:
                e = m_err.get(s) or "no 24/7 price read yet"
            ser[s] = {"mid": (md or {}).get("mid"), "mid_ts": (md or {}).get("ts"), "ref": r, "close": c,
                      "spot": (float(c) * md["mid"] / float(r)) if not e else None,
                      "hold_until": self.hold_until.get(s), "err": e}
            if s == SPX_SERIES:
                vd, vsrc = self._spx_vol(now_ts)
                ser[s].update(vol_d=round(vd, 6) if vd else None, vol_src=vsrc)
                if vd is None:
                    errors.append(f"{s}: {vsrc}")
                    ser[s].update(err=e or vsrc, spot=None)
        if YIELD_SHUT_GUARD and any(s in PROXY for s in mine) and any(s in YIELD_SERIES for s in mine):
            self._yield_shut(ser, yr, refs.get(SPX_SERIES), now_ts)
        mk: Dict[str, dict] = {}
        for m in self.markets:
            t = str(m.get("ticker") or "")
            s = t.split("-")[0]
            if s not in ser:
                continue
            if s in OWN_EDGE_C:
                try:
                    if s in CCL_SERIES:
                        mk[t] = self.ccl.strike(m, ser[s], now_ts)
                    else:
                        mk[t] = self.brl.strike(m, ser[s], now_ts,
                                                lambda a, b, s=s: hours_to_measurement(a, b, s))
                except Exception as e:  # noqa: BLE001
                    mk[t] = {"series": s, "err": f"price: {type(e).__name__}: {str(e)[:80]}"}
                continue
            if ser[s]["err"]:
                mk[t] = {"series": s, "err": ser[s]["err"]}
                continue
            k, T = m.get("floor_strike"), _close_dt(m)
            if m.get("strike_type") not in ABOVE_STRIKE_TYPES or m.get("early_close_condition") \
                    or not k or T is None:
                mk[t] = {"series": s, "err": "not an 'above' strike with a close time"}
                continue
            if T <= now:
                mk[t] = {"series": s, "err": "measured"}
                continue
            if (weekday or OPEN_HOURS_CUTOFF) and hours_to_measurement(now, T) < CUTOFF_H:
                mk[t] = {"series": s, "err": f"within {CUTOFF_H:g} h of its measurement"
                         + (" (open-market hours)" if OPEN_HOURS_CUTOFF else ""), "cut": True}
                try:
                    mk[t]["risk"] = self._price(s, ser[s], float(k), T, now, t0, weekday)[-1]
                except Exception:  # noqa: BLE001 -- the risk view is extra; the cut stands
                    pass
                continue
            try:
                td, p, mg, bmax, amin, risk = self._price(s, ser[s], float(k), T, now, t0, weekday)
            except Exception as e:  # noqa: BLE001
                mk[t] = {"series": s, "err": f"price: {type(e).__name__}: {str(e)[:80]}"}
                continue
            mk[t] = {"series": s, "strike": float(k), "close_ts": T.timestamp(), "t_days": round(td, 4),
                     "p": round(p, 5), "margin": round(mg, 2), "bid_max": bmax, "ask_min": amin,
                     "spot": ser[s]["spot"], "spot_ts": ser[s]["mid_ts"],
                     "hold_until": ser[s].get("hold_until"), "risk": risk}
        self.snap = {
            "checked_ts": now_ts, "mode": "weekday" if weekday else "weekend",
            "close_at": t0.strftime("%Y-%m-%dT%H:%MZ"), "reopen": reopen.strftime("%Y-%m-%dT%H:%MZ"),
            "series": ser, "markets": mk, "errors": errors,
            "model": {"edge_c": EDGE_C, "vol_err": VOL_ERR, "requote_min": REQUOTE_MIN, "requote_sd": REQUOTE_SD,
                      "max_spread": MAX_SPREAD, "vol_d": VOL_D, "release_sd": RELEASE_SD,
                      "jump_sd": JUMP_SD, "jump_window_s": JUMP_WINDOW_SECS, "jump_hold_s": JUMP_HOLD_SECS,
                      "cutoff_h": CUTOFF_H, "cutoff_open_hours": OPEN_HOURS_CUTOFF,
                      "floor": WEEKDAY_FLOOR if weekday else WEEKEND_FLOOR,
                      "spx_vol": {"src": SPX_VOL_SRC, "vix_k": SPX_VIX_K, "vix": self.vix},
                      "yield": {"shut_guard": YIELD_SHUT_GUARD, "shut_move_pct": SHUT_MOVE_PCT, "release_bp": YIELD_RELEASE_BP, "vol_mult": YIELD_VOL_MULT,
                                "sigma_floor_bp": YIELD_SIGMA_FLOOR_BP, "basis_bp": YIELD_BASIS_BP,
                                "floor": WEEKDAY_FLOOR}},
            "yield_shut": dict(self.shut), "ccl": self.ccl.keep(), "brl": self.brl.keep(),
        }
        return self.snap

    @staticmethod
    def _price(s: str, se: dict, k: float, T: datetime, now: datetime, t0: datetime, weekday: bool
               ) -> Tuple[float, float, float, int, int, dict]:
        """(t_days, p, margin, bid_max, ask_min, risk view) for one strike of series s (se: its
        series entry): the FX / metals / S&P model off the kept close, or a yield's off the live
        yield (business days from now; risk in bp: {"p", "sd", "sig_d"})."""
        if s in YIELD_SERIES:
            td = business_days(now, T)
            sig = float(se["sig_d_bp"])
            p, mg, bmax, amin, sd = yield_strike_fair(s, float(se["spot"]), k, sig, td)
            return td, p, mg, bmax, amin, {"p": round(p, 6), "sd": round(sd, 4), "sig_d": round(sig, 4)}
        td = trading_days(T, t0, weekday_from=now if weekday else None)
        vd = se.get("vol_d")                     # the S&P's live one; None elsewhere = VOL_D
        p, mg, bmax, amin = strike_fair(s, se["spot"], k, td, weekday, vd)
        return td, p, mg, bmax, amin, risk_view(s, se["spot"], k, td, vd)


def write_status(path: str, snap: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1, sort_keys=True, default=str)
    replace_retry(tmp, path)


BOT_STATUS_FILE = os.environ.get(
    "IMM_FX_EVENT_FAIR_FILE", os.path.join(HERE, "run-logs", "incentive-mm", "fx_event_fair.json"))
FAIR_FILE_VALID_MIN = 20         # wave_fair's weekday life: one missed 15-min pass stands it aside
FAIR_FILE_REFRESH_MIN = 18.0     # how old the file gets: the 15-min pass + its run
FAIR_FILE_STALE_SD = 2.0         # margin_extra = this many sd of the fair's move over that
FAIR_FILE_READ_TTL_SECS = 180    # the bot's FX_EVENT_TTL_SECS: an older yield read writes nothing


def yield_fair_doc(snap: dict, series: Iterable[str], now_ts: float) -> dict:
    """The wave's --fair-file (pvd_wave_tune's format, wave_fair.py's weekday shape) for the yield
    (or CCL / BRL) series off one snapshot: {"fair": {ticker: c}, "margin": {series: c}, "margin_extra":
    {ticker: c}, "floor": 0, "valid_until", ...}. A strike with no fair, a series in its hold or
    on a read over FAIR_FILE_READ_TTL_SECS old gets none: nothing rests (floor 0). margin_extra =
    FAIR_FILE_STALE_SD sd of the fair's move over FAIR_FILE_REFRESH_MIN (the bot's own live limits
    replace these while its read is fresh)."""
    now = datetime.fromtimestamp(now_ts, timezone.utc)
    z = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")      # noqa: E731
    want = set(series)
    fair, extra, failed, held = {}, {}, {}, {}
    for s, v in (snap.get("series") or {}).items():
        if s not in want:
            continue
        if v.get("err"):
            failed[s] = v["err"]
        elif not v.get("mid_ts") or now_ts - float(v["mid_ts"]) > FAIR_FILE_READ_TTL_SECS:
            failed[s] = "source read too old"
        elif float(v.get("hold_until") or 0.0) > now_ts:
            held[s] = v.get("hold_why") or "hold"
    for t, e in (snap.get("markets") or {}).items():
        s = e.get("series")
        if s not in want or s in failed or s in held or e.get("p") is None:
            continue
        r = e.get("risk") or {}
        try:
            sd, sig = float(r["sd"]), float(r["sig_d"])
            if s in OWN_EDGE_C:              # its p is not a plain bell on the spot (carry, fat tails)
                zz = NormalDist().inv_cdf(min(max(float(e["p"]), 1e-6), 1 - 1e-6))
            else:
                zz = (float(e["spot"]) - float(e["strike"])) * 100.0 / sd
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        fair[t] = round(100 * float(e["p"]), 2)
        extra[t] = round(FAIR_FILE_STALE_SD * 100 * _phi(zz) * sig
                         * math.sqrt(FAIR_FILE_REFRESH_MIN / 1440) / sd, 2)
    ser = snap.get("series") or {}
    return {"at": z(now), "mode": "ccl" if want <= set(CCL_SERIES) else "brl" if want <= set(BRL_SERIES) else "yield",
            "spot": {s: ser[s].get("spot") for s in want if s in ser},
            "sig_d_bp": {s: ser[s].get("sig_d_bp") for s in want if s in ser},
            "release_bp": {s: YIELD_RELEASE_BP.get(s) for s in want}, "basis_bp": YIELD_BASIS_BP,
            "failed": failed, "held": held,
            "margin": {s: OWN_EDGE_C.get(s, YIELD_MARGIN) for s in want},
            "margin_extra": extra, "floor": WEEKDAY_FLOOR,
            "cutoff_h": CUTOFF_H, "cutoff_open_hours": OPEN_HOURS_CUTOFF,
            "valid_until": z(now + timedelta(minutes=FAIR_FILE_VALID_MIN)), "fair": fair}


def main_fair_file(out_path: str, series: List[str], get_json: Callable, yields: Callable,
                   now_ts: Optional[float] = None, ccl: Optional[ccl_fair.CclWatch] = None,
                   brl: Optional[brl_fair.BrlWatch] = None) -> int:
    """`--fair-file OUT --series ...` (the yield and CCL waves' fair_cmd): one refresh off the bot's
    yield read (the CCL's own sources), the file written atomically. Nothing written (exit 1) when
    every series failed -- the
    old file runs out at its valid_until, as wave_fair.py's."""
    bad = [s for s in series if s not in YIELD_SERIES and s not in OWN_EDGE_C]
    if bad or not series:
        print("! --fair-file prices the yield, CCL and BRL series only "
              f"({', '.join(sorted([*YIELD_SERIES, *OWN_EDGE_C]))}); "
              f"not {', '.join(bad) or 'none named'}: nothing written")
        return 2
    now_ts = time.time() if now_ts is None else now_ts
    w = FxEventWatch(get_json, lambda: series, yields=yields,
                     ccl=ccl or ccl_fair.CclWatch(state=FxEventWatch._load_own(BOT_STATUS_FILE, "ccl")),
                     brl=brl or brl_fair.BrlWatch(state=FxEventWatch._load_own(BOT_STATUS_FILE, "brl")))
    snap = w.refresh(now_ts)
    doc = yield_fair_doc(snap, series, now_ts)
    if not doc["fair"] and len(doc["failed"]) == len(series):
        print(f"! no fair ({doc['failed']}): {out_path} left as it is (it runs out at its valid_until)")
        return 1
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=0, sort_keys=True)
    replace_retry(tmp, out_path)
    ex = sorted(doc["margin_extra"].values())
    print(f"{doc['mode']}: wrote {len(doc['fair'])} fairs valid to {doc['valid_until']}; "
          + ", ".join(f"{s.replace('KX', '')} {doc['spot'].get(s)}" if s in OWN_EDGE_C else
                      f"{s.replace('KX', '').replace('EVENT', '')} {doc['spot'].get(s)}% "
                      f"sd {doc['sig_d_bp'].get(s)}bp/d" for s in series)
          + (f"; staleness margin median {ex[len(ex) // 2]:.1f}c max {ex[-1]:.1f}c" if ex else "")
          + (f"; HELD (nothing rests): {doc['held']}" if doc["held"] else "")
          + (f"; NO FAIR: {doc['failed']}" if doc["failed"] else "") + f" -> {out_path}")
    return 0


if __name__ == "__main__":                               # a dry read, no orders
    import sys
    sys.path.insert(0, HERE)
    from kalshi_reads import kalshi_get
    argv = sys.argv[1:]
    if "--fair-file" in argv:
        out_ = os.path.abspath(argv[argv.index("--fair-file") + 1])
        ser_ = argv[argv.index("--series") + 1].split(",") if "--series" in argv else []
        sys.exit(main_fair_file(out_, [x.strip().upper() for x in ser_ if x.strip()],
                                lambda p, q: kalshi_get(p, q), yields_from_status))
    ser_ = (argv[0].split(",") if argv else list(SERIES))
    w = FxEventWatch(lambda p, q: kalshi_get(p, q), lambda: ser_, yields=yields_from_status)
    snap = w.refresh()
    print(snap["mode"], "close", snap["close_at"], "errors", snap["errors"])
    for s, v in snap["series"].items():
        print(s, v)
    n_ok = sum(1 for e in snap["markets"].values() if "p" in e)
    print(f"{n_ok}/{len(snap['markets'])} strikes priced")
    for t, e in sorted(snap["markets"].items())[:40]:
        if "p" in e:
            print(f"{t:44s} p {100 * e['p']:5.1f}  +-{e['margin']:4.1f}c  limits {e['bid_max']}/{e['ask_min']}  "
                  f"t {e['t_days']:.2f}d")
        else:
            print(t, e)
