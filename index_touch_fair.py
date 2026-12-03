r"""index_touch_fair.py -- live touch fairs for the S&P 500 / Nasdaq-100 monthly high / low
markets (Jack 2026-12-02: "build fairs for KXINXMAXMON-26DEC31, KXNASDAQ100MINMON-26DEC31,
and these families (can be similar to crypto bot) and autoquote them going forward. there
should be a nasdaq high/low and s&p high/low for now").

THE CONTRACTS. "How high will the S&P 500 get in December?" -- KXINXMAXMON-26DEC31-770000
is YES "if the S&P 500 value is above 7700.00 at any point after issuance and before 4:00 PM
ET on December 31, 2026" (strike_type greater, floor_strike); the MIN series are "below"
(strike_type less, cap_strike). Four families, one event a month each:
    KXINXMAXMON / KXINXMINMON              S&P 500       trade.xyz xyz:SP500 perp
    KXNASDAQ100MAXMON / KXNASDAQ100MINMON  Nasdaq-100    trade.xyz xyz:XYZ100 perp
An open market has not been touched since it was issued (a touched one resolves YES), so its
fair is the probability the index reaches the strike before the deadline.

THE SOURCE. Hyperliquid's trade.xyz index perps, one metaAndAssetCtxs call for both (~$360M
and ~$380M a day on 12/02): the same feed the KXINXEVENT fair runs on (fx_event_fair). The
perp trades 24/7 and tracks the index with a small basis (-0.15%..+0.06% at the 16:00 ET
close, 11/13-11/18); the index itself only prints 09:30-16:00 ET on exchange days.

THE MODEL (the crypto touch bot's, crypto_touch_mm.touch_prob, adapted to an index that
only prints in regular hours). Daily vol: Cboe's VIX (S&P) / VXN (Nasdaq-100) close (VOL_SRC
"implied", the default since 12/02) or the perp's weekday 16:00 ET closes (0.6 x EWMA(0.94) +
0.4 x the 90-day sd of 1h candles) -- times its calibrated multiplier. That variance splits into
the overnight gap (the measured share of 16:00 -> 09:00 ET moves, clamped 0.2-0.6) and the
session. A Monte Carlo over the remaining sessions draws each gap and each session's close;
within a session the touch is the Brownian bridge's (exp(-2ab/v)), so a session is monitored
continuously and a gap only at the open it lands on. Fixed draws (seeded per session count),
so the fair is a smooth function of the perp. A price drift of DRIFT_ANNUAL a year.

CALIBRATED 2026-12-02 (Jack: "Calibrate on index data") on the S&P 500, 1991-01 .. 2026-11:
every close, strikes 0.5-10% either way, touched by a later close before the month's last
(172,180 strike-days in 431 months; Cboe SPX closes + VIX; scratchpad idx_calib*.py). Brier,
lower better, month-block bootstrap 95% CI against the 12/02 first version (0.1203):
    realized, shrunk 0.25 to the long-run sd (first version)       0.1203
    realized, no shrink, x0.9, +6%/yr drift   (VOL_SRC realized)  0.1172  -0.0029 [-0.0043, -0.0017]
    VIX x0.75, +6%/yr drift                   (VOL_SRC implied)   0.1147  -0.0055 [-0.0069, -0.0040]
    shrinking toward a 3- or 10-year sd                           0.123-0.132 (worse)
Both new settings win in every era (1991-2007, 2008-2019, 2020-2026) and at every horizon
(1-5, 6-12, 13-23 closes). Left over after it (measured): crash tails on the MIN side run
~2x the model in its lowest bin (1.7-1.8% predicted, 3.1-3.9% realized) -- what the tail ask
floor (TAIL_ASK_MULT) is for; far MAX tails run under it (14.8% predicted, 9.7-12.9%
realized). The intraday part (bridge + gap share) checked on the perps' hourly candles,
May-Nov 2026: realized intraday / close-only touches 1.19-1.32x, the model 1.19-1.22x. The
Nasdaq-100 takes the S&P's multipliers (no long NDX high/low history here; VXN from 2009).

THE GATE INPUTS per strike (incentive_mm.index_touch_gate decides; this module only prices):
    p         the fair at the perp now
    p_lo/hi   the fair over the perp +-SHOCK_SD sigmas of a SHOCK_MIN-minute move -- what
              a quote resting through one slow bot cycle can be worth. The move is MEASURED
              by time of day (tod_block: the perp's mean 15-minute range in that block over
              the last ~52 days, as a sd): on 10/12-12/01 the S&P's 15-min range ran 0.42%
              in the 09:30 slot and ~0.10% overnight, so one flat sigma was too narrow at
              the open and ~3x too wide at night.
    bid_max   floor(100 p_lo - EDGE_C)  (for a "min" strike p_lo is the fair at the HIGHER
              perp; always the lower of the two)
    ask_min   ceil(100 p_hi + EDGE_C), and on a tail (100 p < TAIL_FAIR_C) at least
              TAIL_ASK_MULT x the fair: an index crash tail the lognormal under-prices is
              never sold at 2-3c (the crypto fleet's tails lost $840 Jul-Sep at 1-10c)
    why       a reason to stand aside even with a fair: the perp within NEAR_PCT of the
              strike (or through it); the perp's regular-hours high / low since the market
              opened within TOUCH_TOL of it (Kalshi may not have closed a touched strike
              yet; candles of the last TOUCH_LOOKBACK_H only); a close earlier than its
              event's deadline (Kalshi closes a touched strike early); decided (p > DECIDED_P)
The gate adds the read's age, the jump hold (the perp moved > JUMP_SD daily sigmas inside
JUMP_WINDOW_SECS: JUMP_HOLD_SECS out) and the release windows (release_window).

Every number above is a model or a judgment, not a measurement, unless it says measured.
"""
from __future__ import annotations

import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import statistics
import time
import urllib.request
from collections import deque
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

import numpy as np

ET = ZoneInfo("America/New_York")
HL_URL = "https://api.hyperliquid.xyz/info"

# series -> (index key, direction)
SERIES: Dict[str, Tuple[str, str]] = {
    "KXINXMAXMON": ("SP500", "max"), "KXINXMINMON": ("SP500", "min"),
    "KXNASDAQ100MAXMON": ("NDX", "max"), "KXNASDAQ100MINMON": ("NDX", "min"),
}
COINS: Dict[str, str] = {"SP500": "xyz:SP500", "NDX": "xyz:XYZ100"}
INDEX_NAME = {"SP500": "S&P 500", "NDX": "Nasdaq-100"}


def _envf(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


META_REFRESH_SECS = 600          # Kalshi market lists
VOL_REFRESH_SECS = 1800          # 1h candles -> sigma, overnight share
EXTREME_REFRESH_SECS = 120       # 15m candles -> regular-hours high / low since each open
N_PATHS = int(_envf("IMM_INDEX_TOUCH_PATHS", 2000))   # x2 antithetic
EWMA_LAMBDA = 0.94
VOL_BLEND_EWMA = 0.6
VOL_WINDOW = 90
# no shrink toward the long-run sd since the 12/02 calibration (0.25 was the crypto bot's;
# on the S&P it was worse than none, and a 3-10 year long run worse still)
VOL_SHRINK_W = _envf("IMM_INDEX_TOUCH_VOL_SHRINK_W", 1.0)
# THE VOL SOURCE: "implied" (Cboe's VIX / VXN daily close x IMPLIED_K, the better calibration;
# Jack 2026-12-02: "Yes, switch to VIX/VXN", told first that Cboe's site terms limit its data
# to personal non-commercial use and say it is not for trading) or "realized" (the perp's own
# closes x VOL_K). With no implied read, or one older than IMPLIED_MAX_AGE_D days, the fair
# prices on realized; a failed read is retried every IMPLIED_RETRY_SECS (not every refresh,
# so a Cboe outage cannot stall the refresher) and shows in the snapshot's errors.
VOL_SRC = os.environ.get("IMM_INDEX_TOUCH_VOL_SRC", "implied").strip().lower()
VOL_K = _envf("IMM_INDEX_TOUCH_VOL_K", 0.9)
IMPLIED_K = _envf("IMM_INDEX_TOUCH_IMPLIED_K", 0.75)
IMPLIED_URLS = {"SP500": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv",
                "NDX": "https://cdn.cboe.com/api/global/us_indices/daily_prices/VXN_History.csv"}
IMPLIED_REFRESH_SECS = 6 * 3600
IMPLIED_MAX_AGE_D = 4
IMPLIED_RETRY_SECS = 600
# the price drift a year (the calibration's best: +6%; 0 = driftless in price)
DRIFT_ANNUAL = _envf("IMM_INDEX_TOUCH_DRIFT", 0.06)
ON_SHARE_MIN, ON_SHARE_MAX = 0.2, 0.6
# direction multipliers on sigma (1.0 = none); the drift takes the up / down asymmetry
VOL_MULT = {"max": _envf("IMM_INDEX_TOUCH_VOL_MULT_MAX", 1.0),
            "min": _envf("IMM_INDEX_TOUCH_VOL_MULT_MIN", 1.0)}
# a block's 15-minute sd is its mean 15m range / 1.596 (E[range] of a Brownian move =
# sqrt(8/pi) sd); fewer candles than this in a block = the flat-sigma band
PROFILE_MIN_CANDLES = 10
SHOCK_SD = _envf("IMM_INDEX_TOUCH_SHOCK_SD", 2.0)
SHOCK_MIN = _envf("IMM_INDEX_TOUCH_SHOCK_MIN", 3.0)
EDGE_C = _envf("IMM_INDEX_TOUCH_EDGE_C", 1.0)
NEAR_PCT = _envf("IMM_INDEX_TOUCH_NEAR_PCT", 0.30)
TOUCH_TOL_PCT = _envf("IMM_INDEX_TOUCH_TOUCH_TOL_PCT", 0.25)
# only session candles this recent count for "possibly touched": Kalshi moves a touched
# strike's close to the next morning (12/02: KXINXMAXMON-26DEC31-740000, touched 12/01, set
# to close 15:00Z) -- a strike still open on its normal close a day on was not touched
TOUCH_LOOKBACK_H = _envf("IMM_INDEX_TOUCH_LOOKBACK_H", 30.0)
# a strike closing this long before its event's last close is closing early (touched)
EARLY_CLOSE_SECS = 3600
DECIDED_P = 0.97
TAIL_FAIR_C = _envf("IMM_INDEX_TOUCH_TAIL_FAIR_C", 15.0)
TAIL_ASK_MULT = _envf("IMM_INDEX_TOUCH_TAIL_ASK_MULT", 2.0)
JUMP_SD = _envf("IMM_INDEX_TOUCH_JUMP_SD", 0.35)
JUMP_WINDOW_SECS = 300
JUMP_HOLD_SECS = 300
MIN_CLOSES = 40                  # weekday closes needed for a sigma
SESSION_H = 6.5

# NYSE full closures and 13:00 ET early closes. 2026 from the exchange calendar; 2027 by the
# NYSE observance rules (CHECK against nyse.com when it posts them). A day past the list is a
# plain weekday.
NYSE_HOLIDAYS = frozenset(date.fromisoformat(d) for d in (
    "2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 "
    "2026-09-07 2026-11-26 2026-12-25 "
    "2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 "
    "2027-09-06 2027-11-25 2027-12-24").split())
NYSE_EARLY_CLOSES = frozenset(date.fromisoformat(d) for d in (
    "2026-11-27 2026-12-24 2027-11-26").split())
LIST_THROUGH = date(2027, 12, 31)
# FOMC statement days (14:00 ET); 2026 from the Fed's calendar. Add 2027 when it is final.
FOMC_DAYS = frozenset(date.fromisoformat(d) for d in (
    "2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 "
    "2026-12-09").split())
# weekday stand-aside windows, ET (start, end). Measured 10/12-12/01 on the perps' 15m
# candles (Jack 12/02: "why stand out when ..."): the 09:30 slot is the day's largest (S&P
# mean 15-min range 0.42%, over 0.39% on 14 of 37 days; Nasdaq-100 0.75%, 30 of 37) and the
# index's first prints realize the night's gap; the 08:30 slot is a scheduled jump (S&P
# 0.22%, NDX 0.33% -- 2x the night around it, 9 of 37 NDX days over 0.39%) the bot's 20 s
# read + cycle cannot outrun. The 10:00 window (09:55-10:05) is gone: its slot showed no bump
# over the open's decay (0.32% vs 0.34% before and 0.29% after); the time-of-day band covers
# it. FOMC: one statement in the sample, kept on judgment.
RELEASE_WINDOWS = ((dtime(8, 25), dtime(8, 40)), (dtime(9, 25), dtime(9, 40)))
FOMC_WINDOW = (dtime(13, 55), dtime(15, 0))


# ---------------------------------------------------------------------------
# calendar
# ---------------------------------------------------------------------------

def trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in NYSE_HOLIDAYS


def session_bounds(d: date) -> Tuple[datetime, datetime]:
    """(open, close) of an exchange day, UTC."""
    o = datetime.combine(d, dtime(9, 30), ET)
    c = datetime.combine(d, dtime(13, 0) if d in NYSE_EARLY_CLOSES else dtime(16, 0), ET)
    return o.astimezone(timezone.utc), c.astimezone(timezone.utc)


def in_session(t: datetime) -> bool:
    d = t.astimezone(ET).date()
    if not trading_day(d):
        return False
    o, c = session_bounds(d)
    return o <= t < c


def sessions(now: datetime, deadline: datetime) -> List[Tuple[float, float, bool]]:
    """The regular sessions between now and the deadline, as (gap_frac, session_hours,
    gapped): gap_frac the part of the overnight gap before it still to come (1 a whole gap,
    0 when the session is already running), session_hours the part of it still to come
    (clipped at the deadline)."""
    out: List[Tuple[float, float, bool]] = []
    if deadline <= now:
        return out
    d = now.astimezone(ET).date()
    prev_close: Optional[datetime] = None
    # the close before now, for the first gap's fraction
    back = d
    for _ in range(10):
        if trading_day(back):
            o, c = session_bounds(back)
            if c <= now:
                prev_close = c
                break
        back -= timedelta(days=1)
    first = True
    for _ in range(400):
        if trading_day(d):
            o, c = session_bounds(d)
            if o >= deadline:
                break
            if c > now:
                start, end = max(o, now), min(c, deadline)
                if end > start:
                    if o > now:
                        if first and prev_close is not None and o > prev_close:
                            frac = (o - now).total_seconds() / (o - prev_close).total_seconds()
                        else:
                            frac = 1.0
                        out.append((min(1.0, max(0.0, frac)), (end - start).total_seconds() / 3600.0, True))
                    else:
                        out.append((0.0, (end - start).total_seconds() / 3600.0, False))
                    first = False
        d += timedelta(days=1)
        if datetime.combine(d, dtime(0, 0), ET).astimezone(timezone.utc) > deadline:
            break
    return out


def release_window(t: datetime) -> Optional[str]:
    """The stand-aside window `t` falls in, or None: weekday data / open windows on exchange
    days, the FOMC statement window on FOMC days."""
    e = t.astimezone(ET)
    if not trading_day(e.date()):
        return None
    tt = e.time()
    for a, b in RELEASE_WINDOWS:
        if a <= tt < b:
            return f"release window {a:%H:%M}-{b:%H:%M} ET"
    if e.date() in FOMC_DAYS and FOMC_WINDOW[0] <= tt < FOMC_WINDOW[1]:
        return f"FOMC window {FOMC_WINDOW[0]:%H:%M}-{FOMC_WINDOW[1]:%H:%M} ET"
    return None


def tod_block(t: datetime) -> str:
    """The time-of-day block the band's move is measured in (ET): exchange days split at the
    data print, the open hour, the session, its last half hour and the evening; any other day
    (weekend, holiday) is one block -- the perp trades on, the index does not."""
    e = t.astimezone(ET)
    if not trading_day(e.date()):
        return "closed"
    hm = e.hour * 60 + e.minute
    for upto, name in ((4 * 60, "overnight"), (8 * 60 + 25, "pre"), (8 * 60 + 45, "data"),
                       (9 * 60 + 30, "pre"), (10 * 60 + 30, "open"), (15 * 60 + 30, "mid"),
                       (16 * 60, "close"), (20 * 60, "post")):
        if hm < upto:
            return name
    return "overnight"


def tod_profile(rows: List[dict]) -> Dict[str, dict]:
    """{block: {sd15, n}} from 15m candles: each block's mean 15-minute range / 1.596 (the
    Brownian E[range] = sqrt(8/pi) sd) -- MEASURED, the last ~52 days."""
    acc: Dict[str, List[float]] = {}
    for r in rows:
        try:
            o, h, lo = float(r["o"]), float(r["h"]), float(r["l"])
        except (KeyError, TypeError, ValueError):
            continue
        if o <= 0 or h < lo:
            continue
        b = tod_block(datetime.fromtimestamp(int(r["t"]) / 1000.0, timezone.utc))
        acc.setdefault(b, []).append((h - lo) / o)
    return {b: {"sd15": (sum(v) / len(v)) / math.sqrt(8.0 / math.pi), "n": len(v)}
            for b, v in acc.items() if len(v) >= PROFILE_MIN_CANDLES}


# ---------------------------------------------------------------------------
# vol
# ---------------------------------------------------------------------------

def ewma_vol(rets: List[float], lam: float = EWMA_LAMBDA) -> float:
    var = rets[0] ** 2
    for r in rets[1:]:
        var = lam * var + (1 - lam) * r * r
    return math.sqrt(var)


def vol_from_hourly(rows: List[dict], w: float = VOL_SHRINK_W) -> dict:
    """{sigma, raw, long_run, on_share, n, last_close_day} from Hyperliquid 1h candles:
    weekday closes at the 15:00-16:00 ET candle, opens at the 09:00 ET candle."""
    closes: Dict[date, float] = {}
    opens: Dict[date, float] = {}
    for r in rows:
        t = datetime.fromtimestamp(int(r["t"]) / 1000.0, timezone.utc).astimezone(ET)
        if not trading_day(t.date()):
            continue
        if t.hour == 15:
            closes[t.date()] = float(r["c"])
        elif t.hour == 9:
            opens[t.date()] = float(r["o"])
    days = sorted(closes)
    rets = [math.log(closes[days[i]] / closes[days[i - 1]]) for i in range(1, len(days))
            if closes[days[i - 1]] > 0 and closes[days[i]] > 0]
    if len(rets) < MIN_CLOSES:
        raise ValueError(f"only {len(rets)} weekday closes")
    tail = rets[-VOL_WINDOW:]
    m = sum(tail) / len(tail)
    simple = math.sqrt(sum((x - m) ** 2 for x in tail) / (len(tail) - 1))
    raw = VOL_BLEND_EWMA * ewma_vol(rets) + (1 - VOL_BLEND_EWMA) * simple
    lr = statistics.pstdev(rets)
    w = min(1.0, max(0.0, w))
    sigma = math.sqrt(w * raw * raw + (1 - w) * lr * lr)
    on, rth = [], []
    for i in range(1, len(days)):
        d, p = days[i], days[i - 1]
        if d in opens and opens[d] > 0:
            on.append(math.log(opens[d] / closes[p]))
            rth.append(math.log(closes[d] / opens[d]))
    if len(on) >= MIN_CLOSES:
        v_on = sum(x * x for x in on) / len(on)
        v_rth = sum(x * x for x in rth) / len(rth)
        share = v_on / (v_on + v_rth) if v_on + v_rth > 0 else 0.3
    else:
        share = 0.3
    return {"sigma": sigma, "raw": raw, "long_run": lr, "ewma": ewma_vol(rets), "sd90": simple,
            "on_share": min(ON_SHARE_MAX, max(ON_SHARE_MIN, share)), "on_share_measured": share,
            "n": len(rets), "last_close_day": days[-1].isoformat()}


# ---------------------------------------------------------------------------
# touch probability
# ---------------------------------------------------------------------------

_DRAWS: Dict[Tuple[int, int], np.ndarray] = {}


def _draws(n_sessions: int, n_paths: int) -> np.ndarray:
    """Standard normals (2 per session: the gap, the session), antithetic, fixed per
    session count -- the fair moves smoothly with the perp and the clock."""
    key = (n_sessions, n_paths)
    z = _DRAWS.get(key)
    if z is None:
        rng = np.random.default_rng(20261202 + n_sessions)
        half = rng.standard_normal((n_paths, max(1, n_sessions), 2))
        z = np.concatenate([half, -half], axis=0)
        if len(_DRAWS) > 64:
            _DRAWS.clear()
        _DRAWS[key] = z
    return z


def touch_probs(spot: float, strikes: Iterable[float], direction: str, sigma: float,
                on_share: float, sess: List[Tuple[float, float, bool]],
                n_paths: int = N_PATHS, drift_d: float = 0.0) -> List[float]:
    """P(the index reaches each strike in the remaining sessions) from `spot`. A strike
    already reached (at or through the spot) is 1. drift_d: the PRICE drift a trading day
    (0 = driftless in price), laid on each gap / session in its share of the day's variance."""
    ks = [float(k) for k in strikes]
    if not ks:
        return []
    sgn = 1.0 if direction == "max" else -1.0
    # work in "distance to the barrier" space: x = sgn * log(S); barrier b = sgn * log(K)
    x0 = sgn * math.log(spot)
    bs = np.array([sgn * math.log(k) for k in ks])
    out = np.zeros(len(ks))
    done = bs <= x0
    out[done] = 1.0
    if not sess or sigma <= 0:
        return [float(v) for v in out]
    z = _draws(len(sess), n_paths)
    var_d = sigma * sigma
    n = z.shape[0]
    x = np.full(n, x0)
    opens = np.empty((n, len(sess)))
    closes = np.empty((n, len(sess)))
    v_sess = np.empty(len(sess))
    for i, (gap_frac, hours, gapped) in enumerate(sess):
        fg = on_share * gap_frac if gapped else 0.0
        fs = (1.0 - on_share) * min(hours, SESSION_H) / SESSION_H
        vg, vs = var_d * fg, var_d * fs
        # log drift = price drift - v/2 (sign-flipped with the coordinates)
        o = x + sgn * (drift_d * fg - 0.5 * vg) + math.sqrt(vg) * z[:, i, 0] if vg > 0 else x.copy()
        c = o + sgn * (drift_d * fs - 0.5 * vs) + math.sqrt(vs) * z[:, i, 1] if vs > 0 else o.copy()
        opens[:, i], closes[:, i], v_sess[i] = o, c, max(vs, 1e-18)
        x = c
    for j, b in enumerate(bs):
        if done[j]:
            continue
        a = b - opens
        c = b - closes
        hit = (a <= 0) | (c <= 0)
        p_day = np.where(hit, 1.0, np.exp(-2.0 * np.clip(a, 0, None) * np.clip(c, 0, None) / v_sess))
        surv = np.prod(1.0 - p_day, axis=1)
        out[j] = 1.0 - float(surv.mean())
    return [float(min(1.0, max(0.0, v))) for v in out]


def shock_frac(sigma: float, sd15: Optional[float] = None) -> float:
    """SHOCK_SD sigmas of a SHOCK_MIN-minute move, as a fraction of the index: from the time
    of day's measured 15-minute sd when there is one, else the daily sigma spread flat over
    the session."""
    if sd15 and sd15 > 0:
        return SHOCK_SD * sd15 * math.sqrt(SHOCK_MIN / 15.0)
    return SHOCK_SD * sigma * math.sqrt(SHOCK_MIN / (SESSION_H * 60.0))


def parse_cboe_close(text: str) -> Tuple[date, float]:
    """(date, close) of the last row of a Cboe daily index history CSV (DATE,OPEN,HIGH,LOW,
    CLOSE with MM/DD/YYYY dates)."""
    rows = [r for r in text.strip().splitlines() if r and r[0].isdigit()]
    if not rows:
        raise ValueError("no data rows")
    f = rows[-1].split(",")
    d = datetime.strptime(f[0], "%m/%d/%Y").date()
    v = float(f[-1])
    if not (3.0 <= v <= 200.0):
        raise ValueError(f"implausible close {v}")
    return d, v


def limits(p: float, p_lo: float, p_hi: float) -> Tuple[int, int]:
    """(bid_max, ask_min) in YES cents: a bid at most the band's low less the edge, an ask at
    least its high plus the edge, and on a tail at least TAIL_ASK_MULT x the fair."""
    bid_max = int(math.floor(100.0 * p_lo - EDGE_C + 1e-9))
    ask_min = int(math.ceil(100.0 * p_hi + EDGE_C - 1e-9))
    if 100.0 * p < TAIL_FAIR_C:
        ask_min = max(ask_min, int(math.ceil(TAIL_ASK_MULT * 100.0 * p - 1e-9)))
    return max(0, min(99, bid_max)), max(1, min(100, ask_min))


# ---------------------------------------------------------------------------
# feeds
# ---------------------------------------------------------------------------

def _post(body: dict, timeout: float = 10.0):
    req = urllib.request.Request(HL_URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": "index_touch_fair"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _get_text(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "index_touch_fair"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def fetch_mids(post: Callable = None) -> Dict[str, float]:
    """{index key: perp mid} from one metaAndAssetCtxs call."""
    post = post or _post
    meta, ctx = post({"type": "metaAndAssetCtxs", "dex": "xyz"})
    mids = {u["name"]: float(c.get("midPx") or c.get("markPx") or 0)
            for u, c in zip(meta["universe"], ctx)}
    return {k: mids[c] for k, c in COINS.items() if mids.get(c, 0) > 0}


def fetch_candles(coin: str, interval: str, days: float, post: Callable = None,
                  now_ts: Optional[float] = None) -> List[dict]:
    post = post or _post
    now_ms = int((now_ts or time.time()) * 1000)
    return post({"type": "candleSnapshot", "req": {"coin": coin, "interval": interval,
                                                  "startTime": now_ms - int(days * 86400000),
                                                  "endTime": now_ms}}, timeout=20.0) or []


def session_extremes(rows: List[dict]) -> List[Tuple[float, float, float]]:
    """[(candle start ts, high, low)] of the 15m candles inside a regular session."""
    out = []
    for r in rows:
        t0 = int(r["t"]) / 1000.0
        t = datetime.fromtimestamp(t0, timezone.utc)
        e = t.astimezone(ET)
        if not trading_day(e.date()):
            continue
        o, c = session_bounds(e.date())
        if o <= t < c:
            out.append((t0, float(r["h"]), float(r["l"])))
    return out


def _strike(m: dict, direction: str) -> Optional[float]:
    k = m.get("floor_strike") if direction == "max" else m.get("cap_strike")
    try:
        return float(k) if k is not None else None
    except (TypeError, ValueError):
        return None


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

class IndexTouchWatch:
    """Market lists every META_REFRESH_SECS, sigma every VOL_REFRESH_SECS, the regular-hours
    extremes every EXTREME_REFRESH_SECS, the perps every refresh(); `snap` is what the gate
    reads:
      {"checked_ts", "index": {key: {spot, spot_ts, sigma, on_share, hold_until, err, ...}},
       "markets": {ticker: {series, index, dir, strike, p, p_lo, p_hi, bid_max, ask_min,
                            spot, spot_ts, close_ts, why} or {series, err}},
       "errors", "model"}"""

    def __init__(self, get_json: Optional[Callable[[str, dict], dict]],
                 series: Callable[[], Iterable[str]] = lambda: SERIES,
                 post: Optional[Callable] = None,
                 get_text: Optional[Callable[[str], str]] = None):
        self.get_json = get_json
        self.series_fn = series
        self.post = post or _post
        self.get_text = get_text or _get_text
        self.meta_at = 0.0
        self.vol_at = 0.0
        self.ext_at = 0.0
        self.implied_at = 0.0
        self.markets: List[dict] = []
        self.vol: Dict[str, dict] = {}
        self.vol_err: Dict[str, str] = {}
        self.implied: Dict[str, dict] = {}        # key -> {date, close}
        self.implied_err: Dict[str, str] = {}
        self.profile: Dict[str, Dict[str, dict]] = {}
        self.ext: Dict[str, List[Tuple[float, float, float]]] = {}
        self.mid: Dict[str, dict] = {}
        self.hist: Dict[str, Deque[Tuple[float, float]]] = {}
        self.hold_until: Dict[str, float] = {}
        self.snap: Optional[dict] = None

    def _series(self) -> List[str]:
        return sorted({s for s in self.series_fn() if s in SERIES})

    def _list_markets(self) -> List[dict]:
        get = self.get_json
        if get is None:
            from kalshi_reads import kalshi_get
            get = kalshi_get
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

    def _jump(self, k: str, now_ts: float, px: float) -> None:
        h = self.hist.setdefault(k, deque())
        h.append((now_ts, px))
        while h and now_ts - h[0][0] > JUMP_WINDOW_SECS:
            h.popleft()
        sig = (self.vol.get(k) or {}).get("sigma")
        if not sig:
            return
        lo, hi = min(x for _t, x in h), max(x for _t, x in h)
        thr = JUMP_SD * sig
        if lo > 0 and (px / lo - 1.0 > thr or 1.0 - px / hi > thr):
            self.hold_until[k] = now_ts + JUMP_HOLD_SECS

    def _sigma_used(self, k: str, v: dict, now: datetime) -> Tuple[float, str]:
        """(daily sigma the model prices on, its source): VIX / VXN x IMPLIED_K with VOL_SRC
        "implied" and a read no older than IMPLIED_MAX_AGE_D days, else the realized sigma
        x VOL_K."""
        if VOL_SRC == "implied":
            im = self.implied.get(k)
            if im:
                age = (now.astimezone(ET).date() - date.fromisoformat(im["date"])).days
                if age <= IMPLIED_MAX_AGE_D:
                    return (IMPLIED_K * im["close"] / 100.0 / math.sqrt(252.0),
                            f"implied {'VIX' if k == 'SP500' else 'VXN'} {im['close']:.2f} "
                            f"({im['date']}) x{IMPLIED_K:g}")
        return VOL_K * float(v["sigma"]), f"realized x{VOL_K:g}"

    def refresh(self, now_ts: Optional[float] = None) -> dict:
        now_ts = time.time() if now_ts is None else now_ts
        now = datetime.fromtimestamp(now_ts, timezone.utc)
        errors: List[str] = []
        if now_ts - self.meta_at >= META_REFRESH_SECS or not self.markets:
            try:
                self.markets = self._list_markets()
                self.meta_at = now_ts
            except Exception as e:  # noqa: BLE001 -- keep the last list
                errors.append(f"markets: {type(e).__name__}: {str(e)[:100]}")
        keys = sorted({SERIES[s][0] for s in self._series()})
        if now_ts - self.vol_at >= VOL_REFRESH_SECS or any(k not in self.vol for k in keys):
            for k in keys:
                try:
                    self.vol[k] = vol_from_hourly(fetch_candles(COINS[k], "1h", 220, self.post, now_ts))
                    self.vol_err.pop(k, None)
                except Exception as e:  # noqa: BLE001 -- keep the last sigma
                    self.vol_err[k] = f"vol: {type(e).__name__}: {str(e)[:100]}"
            self.vol_at = now_ts
        if now_ts - self.ext_at >= EXTREME_REFRESH_SECS or any(k not in self.ext for k in keys):
            for k in keys:
                try:
                    rows15 = fetch_candles(COINS[k], "15m", 52, self.post, now_ts)
                    self.ext[k] = session_extremes(rows15)
                    self.profile[k] = tod_profile(rows15)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{k} extremes: {type(e).__name__}: {str(e)[:80]}")
            self.ext_at = now_ts
        if VOL_SRC == "implied" and (now_ts - self.implied_at >= IMPLIED_REFRESH_SECS
                                     or (any(k not in self.implied for k in keys)
                                         and now_ts - self.implied_at >= IMPLIED_RETRY_SECS)):
            for k in keys:
                try:
                    d_, v_ = parse_cboe_close(self.get_text(IMPLIED_URLS[k]))
                    self.implied[k] = {"date": d_.isoformat(), "close": v_}
                    self.implied_err.pop(k, None)
                except Exception as e:  # noqa: BLE001 -- keep the last read; it ages out
                    self.implied_err[k] = f"implied: {type(e).__name__}: {str(e)[:80]}"
            self.implied_at = now_ts
        if VOL_SRC == "implied":
            errors.extend(self.implied_err[k] for k in keys if k in self.implied_err)
        try:
            mids = fetch_mids(self.post)
        except Exception as e:  # noqa: BLE001 -- the reads age; the gate's TTL fails closed
            mids = {}
            errors.append(f"perps: {type(e).__name__}: {str(e)[:100]}")
        for k, px in mids.items():
            self.mid[k] = {"mid": px, "ts": now_ts}
            self._jump(k, now_ts, px)
        idx: Dict[str, dict] = {}
        for k in keys:
            md, v = self.mid.get(k), self.vol.get(k)
            err = None
            if not md:
                err = "no perp price read yet"
            elif not v:
                err = self.vol_err.get(k) or "no sigma yet"
            idx[k] = {"coin": COINS[k], "spot": (md or {}).get("mid"), "spot_ts": (md or {}).get("ts"),
                      "hold_until": self.hold_until.get(k), "err": err,
                      **({key: (round(val, 6) if isinstance(val, float) else val)
                          for key, val in v.items()} if v else {})}
            if v:
                su, src = self._sigma_used(k, v, now)
                blk = tod_block(now)
                prof = (self.profile.get(k) or {}).get(blk) or {}
                idx[k].update(sigma_used=round(su, 6), vol_src=src, block=blk,
                              sd15=round(prof["sd15"], 6) if prof else None)
        mk: Dict[str, dict] = {}
        by_event: Dict[Tuple[str, str], List[dict]] = {}
        for m in self.markets:
            t = str(m.get("ticker") or "")
            s = t.split("-")[0]
            if s not in SERIES:
                continue
            by_event.setdefault((s, str(m.get("event_ticker") or t.rsplit("-", 1)[0])), []).append(m)
        for (s, ev), ms in sorted(by_event.items()):
            k, d = SERIES[s]
            ix = idx.get(k) or {}
            if ix.get("err"):
                for m in ms:
                    mk[m["ticker"]] = {"series": s, "err": ix["err"]}
                continue
            spot, sig = float(ix["spot"]), float(ix["sigma_used"]) * VOL_MULT.get(d, 1.0)
            drift_d = DRIFT_ANNUAL / 252.0
            rows = []
            for m in ms:
                kk = _strike(m, d)
                ct = _ts(m.get("close_time"))
                want = "greater" if d == "max" else "less"
                if kk is None or ct is None or (m.get("strike_type") and m.get("strike_type") != want):
                    mk[m["ticker"]] = {"series": s, "err": f"not a '{want}' strike with a close time"}
                    continue
                rows.append((m, kk, ct))
            by_close: Dict[float, List[Tuple[dict, float, float]]] = {}
            for r in rows:
                by_close.setdefault(r[2], []).append(r)
            shock = shock_frac(sig, ix.get("sd15"))
            ev_close = max((r[2] for r in rows), default=None)
            for ct, grp in by_close.items():
                sess = sessions(now, datetime.fromtimestamp(ct, timezone.utc))
                strikes = [g[1] for g in grp]
                try:
                    p0 = touch_probs(spot, strikes, d, sig, ix["on_share"], sess, drift_d=drift_d)
                    pu = touch_probs(spot * math.exp(shock), strikes, d, sig, ix["on_share"], sess,
                                     drift_d=drift_d)
                    pd = touch_probs(spot * math.exp(-shock), strikes, d, sig, ix["on_share"], sess,
                                     drift_d=drift_d)
                except Exception as e:  # noqa: BLE001
                    for m, _k, _c in grp:
                        mk[m["ticker"]] = {"series": s, "err": f"price: {type(e).__name__}: {str(e)[:80]}"}
                    continue
                ext = self.ext.get(k) or []
                for (m, kk, _c), p, a, b in zip(grp, p0, pu, pd):
                    lo, hi = min(a, b), max(a, b)
                    bmax, amin = limits(p, lo, hi)
                    dist = (kk / spot - 1.0) * (1 if d == "max" else -1)     # >0 = not reached
                    why = None
                    if ev_close is not None and _c < ev_close - EARLY_CLOSE_SECS:
                        why = (f"closes early, {datetime.fromtimestamp(_c, timezone.utc):%m/%d %H:%MZ}"
                               f" (touched?)")
                    elif dist <= NEAR_PCT / 100.0:
                        why = (f"perp {spot:,.2f} within {NEAR_PCT:g}% of the strike"
                               if dist > 0 else f"perp {spot:,.2f} through the strike")
                    else:
                        since = max(_ts(m.get("open_time")) or 0.0, now_ts - TOUCH_LOOKBACK_H * 3600.0)
                        seen = [(h if d == "max" else l) for t0, h, l in ext if t0 + 900 > since]
                        if seen:
                            x = max(seen) if d == "max" else min(seen)
                            if (d == "max" and x >= kk * (1 - TOUCH_TOL_PCT / 100.0)) or \
                                    (d == "min" and x <= kk * (1 + TOUCH_TOL_PCT / 100.0)):
                                why = (f"perp's session {'high' if d == 'max' else 'low'} {x:,.2f} since "
                                       f"it opened came within {TOUCH_TOL_PCT:g}% (possibly touched)")
                    if why is None and p > DECIDED_P:
                        why = f"decided (fair {100 * p:.1f}c)"
                    mk[m["ticker"]] = {
                        "series": s, "index": k, "dir": d, "strike": kk, "close_ts": ct,
                        "p": round(p, 5), "p_lo": round(lo, 5), "p_hi": round(hi, 5),
                        "bid_max": bmax, "ask_min": amin, "spot": spot, "spot_ts": ix["spot_ts"],
                        "dist_pct": round(100 * dist, 3), "sessions": len(sess), "why": why}
        self.snap = {
            "checked_ts": now_ts, "index": idx, "markets": mk, "errors": errors,
            "model": {"n_paths": 2 * N_PATHS, "vol_shrink_w": VOL_SHRINK_W, "vol_mult": VOL_MULT,
                      "vol_src": VOL_SRC, "vol_k": VOL_K, "implied_k": IMPLIED_K,
                      "drift_annual": DRIFT_ANNUAL, "release_windows": [
                          f"{a:%H:%M}-{b:%H:%M}" for a, b in RELEASE_WINDOWS],
                      "shock_sd": SHOCK_SD, "shock_min": SHOCK_MIN, "edge_c": EDGE_C,
                      "near_pct": NEAR_PCT, "touch_tol_pct": TOUCH_TOL_PCT, "decided_p": DECIDED_P,
                      "touch_lookback_h": TOUCH_LOOKBACK_H,
                      "tail_fair_c": TAIL_FAIR_C, "tail_ask_mult": TAIL_ASK_MULT,
                      "jump_sd": JUMP_SD, "jump_window_s": JUMP_WINDOW_SECS,
                      "jump_hold_s": JUMP_HOLD_SECS},
        }
        return self.snap


def write_status(path: str, snap: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1, sort_keys=True, default=str)
    replace_retry(tmp, path)


if __name__ == "__main__":                               # a dry read, no orders
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    from kalshi_reads import kalshi_get
    ser_ = sys.argv[1].split(",") if len(sys.argv) > 1 else list(SERIES)
    t0 = time.time()
    w = IndexTouchWatch(lambda p, q: kalshi_get(p, q), lambda: ser_)
    snap = w.refresh()
    print(f"refresh {time.time() - t0:.1f}s; errors {snap['errors']}")
    for k, v in snap["index"].items():
        print(k, {kk: v.get(kk) for kk in ("spot", "sigma", "raw", "long_run", "on_share",
                                           "on_share_measured", "n", "err")})
    t1 = time.time()
    w.refresh()
    print(f"second refresh {time.time() - t1:.2f}s")
    for t, e in sorted(snap["markets"].items()):
        if "p" in e:
            print(f"{t:36s} p {100 * e['p']:5.1f} [{100 * e['p_lo']:5.1f},{100 * e['p_hi']:5.1f}] "
                  f"limits {e['bid_max']:>2}/{e['ask_min']:<3} dist {e['dist_pct']:6.2f}%  "
                  f"{e['why'] or ''}")
        else:
            print(t, e)
