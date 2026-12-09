#!/usr/bin/env python3
"""
crypto_event_fair.py -- the fair value of Kalshi's crypto "price after
economic events" strikes (KXBTCEVENT, KXETHEVENT, KXSOLEVENT, KXHYPEEVENT:
"Will Bitcoin be above $78000 on Dec 9 at 3:30pm ET?"), for the IMM's crypto
event gate (Jack 2026-11-13: "you can quote both sides on these, built around
fair value").

THE CONTRACT. Each strike settles on the simple average of the CF Benchmarks
real-time index (BRTI, ETHUSD_RTI, ...) over the 60 seconds immediately
before the event's observation time (= the market's close_time). It is a
TERMINAL contract -- no early close, nothing about touching the strike before
-- so it is priced like crypto_annual_mm's KX<ASSET>Y rungs, never like the
touch markets (KXBTCHITBY, KXSOLABOVEBY: early_close_condition set; those
stay NO side only). terminal_shape() refuses anything else.

THE MODEL is the crypto fleet's: driftless GBM (Black-Scholes N(d2), r=0,
crypto_updown_mm.terminal_prob's convention), spot from Kraken with the
Coinbase fallback and jump cross-check (crypto_touch_mm.fetch_live_price, the
fleet's shared 10 s cache), and the monthly fleet's daily sigma: the 0.6 EWMA
/ 0.4 90-day blend over Kraken daily candles, variance-shrunk 25% toward its
own long-run median (crypto_touch_mm.shrunk_daily_vol, CMM_VOL_SHRINK_W), the
in-progress UTC day dropped.

THE BAND. Each market carries p (the model at spot and sigma) and [p_lo,
p_hi], the extremes over spot x (1 +- spot_band) and sigma x vol_lo / vol_hi:
the spot band covers the spot moving while a quote rests (the IMM requotes a
market every ~1.5-2.5 min), the vol factors the realized-vol model's own
error and the event day's extra variance. The gate bids at most p_lo - tol
and asks at least p_hi + tol. Since 2026-11-14 (Jack: "Yes, narrow it")
+-0.5% and x0.9 / x1.11 with a 2c tol, from +-1%, x0.8 / x1.25 and 3c: the
wider band sat behind other makers' walls on 119 of the 544 strikes.

JUMP HOLD. An asset whose spot moved more than jump_pct (1.5% since
2026-12-04, Jack: "raise the jump threshold to 1.5% and go dark for 3min"; was
1%) inside jump_window_s (from any sample in the window to now) holds every one
of its markets for jump_hold_s (3 min since 2026-12-04; 5 min from 2026-11-14,
10 before): the gate stands them aside, as a release hold does. Every spot read
still more than jump_pct off the window's high or low re-arms it, so one quick
1.5% move holds up to ~5 min while the old price is in the window, then
jump_hold_s.

Dry read (no orders):  python crypto_event_fair.py KXBTCEVENT,KXETHEVENT
"""

import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import re
import time
from collections import deque
from datetime import datetime, timezone
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple

import crypto_touch_mm as ctm

ASSET_PAIRS: Dict[str, Tuple[str, str]] = dict(ctm._PAIRS)   # asset -> (kraken, coinbase)
# The coins the crypto open family quotes outside the fleet's eight (CRYPTO OPEN FAIR only; the
# *EVENT ladders stay on ASSET_PAIRS). Kraken + Coinbase prices and 721 Kraken daily closes
# each, all read live 2026-12-09 (STRK $0.0434, NEAR $2.76, SHIB $0.0000033, ...).
OPEN_PAIRS: Dict[str, Tuple[str, str]] = {
    "STRK": ("STRKUSD", "STRK-USD"), "NEAR": ("NEARUSD", "NEAR-USD"), "SHIB": ("SHIBUSD", "SHIB-USD"),
    "BCH": ("BCHUSD", "BCH-USD"), "AVAX": ("AVAXUSD", "AVAX-USD"), "DOT": ("DOTUSD", "DOT-USD"),
    "LINK": ("LINKUSD", "LINK-USD"), "LTC": ("LTCUSD", "LTC-USD"), "ADA": ("ADAUSD", "ADA-USD"),
    "SUI": ("SUIUSD", "SUI-USD"), "XLM": ("XLMUSD", "XLM-USD"), "TON": ("TONUSD", "TON-USD"),
}
FEED_PAIRS: Dict[str, Tuple[str, str]] = {**OPEN_PAIRS, **ASSET_PAIRS}
# series prefixes that spell the coin out (KXSHIBA, KXRIPPLE...)
OPEN_SERIES_ALIASES: Dict[str, str] = {"BITCOIN": "BTC", "ETHEREUM": "ETH", "SOLANA": "SOL",
                                       "RIPPLE": "XRP", "DOGECOIN": "DOGE", "SHIBA": "SHIB"}
# what a coin's rules call it (case-sensitive substrings: "BRTI", "Ether-Dollar", "NEARUSD_RTI")
COIN_WORDS: Dict[str, Tuple[str, ...]] = {
    "BTC": ("Bitcoin", "BRTI", "BTC"), "ETH": ("Ether", "ERTI", "ETH"), "SOL": ("Solana", "SOL"),
    "XRP": ("Ripple", "XRP"), "ZEC": ("Zcash", "ZEC"), "HYPE": ("Hyperliquid", "HYPE"),
    "DOGE": ("Dogecoin", "DOGE"), "BNB": ("BNB",), "STRK": ("Starknet", "STRK"), "NEAR": ("NEAR",),
    "SHIB": ("Shiba", "SHIB"), "BCH": ("Bitcoin Cash", "BCH"), "AVAX": ("Avalanche", "AVAX"),
    "DOT": ("Polkadot", "DOT"), "LINK": ("Chainlink", "LINK"), "LTC": ("Litecoin", "LTC"),
    "ADA": ("Cardano", "ADA"), "SUI": ("Sui", "SUI"), "XLM": ("Stellar", "XLM"),
    "TON": ("Toncoin", "TON"),
}
# a crypto market about something other than the coin's USD price: no spot fair prices it
_NOT_PRICE_RE = re.compile(
    r"difficult|valuation|\bFDV\b|market cap|dominance|highest return|\breturns?\b|\bratio\b|"
    r"wallet|halv|hash ?rate|transaction fee|\bvolume\b|\bETFs?\b|inflow|outflow|"
    r"circulating supply|airdrop|launch|flippening|\bTVL\b", re.I)


def open_asset(series: str) -> Optional[str]:
    """The coin a crypto open family series rides: the longest coin (or alias) its ticker starts
    with after KX, among the coins with a feed (FEED_PAIRS); None for any other."""
    s = (series or "").upper()
    best, best_len = None, 0
    for key, coin in [(a, a) for a in FEED_PAIRS] + list(OPEN_SERIES_ALIASES.items()):
        if s.startswith("KX" + key) and len(key) > best_len:
            best, best_len = coin, len(key)
    return best


def price_rules_err(market: dict, asset: Optional[str]) -> Optional[str]:
    """Why a market's rules are not its coin's USD price (None when they are): a market on
    something else (difficulty, a valuation, a wallet, a halving, returns), or rules that never
    name the coin (its rules or Kalshi's early-close text: "... if Bitcoin crosses ...")."""
    rules = " ".join(str(market.get(k) or "") for k in
                     ("rules_primary", "rules_secondary", "early_close_condition"))
    m = _NOT_PRICE_RE.search(market.get("rules_primary") or "")
    if m:
        return f"not a coin price market ({m.group(0)!r} in its rules)"
    if asset and not any(w in rules for w in COIN_WORDS.get(asset, (asset,))):
        return f"rules do not name {asset}"
    return None
SERIES_RE = re.compile(r"^KX([A-Z0-9]+?)EVENT$")

META_REFRESH_SECS = 600          # Kalshi market lists
VOL_REFRESH_SECS = 3600          # daily candles -> sigma
VOL_SHRINK_W = ctm.VOL_SHRINK_W  # the monthly fleet's 0.25
SPOT_BAND = 0.005               # narrowed 2026-11-14 (Jack: "Yes, narrow it"); was 1%
VOL_LO = 0.9                    # ... was x0.8
VOL_HI = 1.11                   # ... was x1.25
JUMP_PCT = 0.015       # 1.5% (Jack 2026-12-04: "raise the jump threshold to 1.5%"); was 1%
JUMP_WINDOW_SECS = 300
JUMP_HOLD_SECS = 180   # 3 min (Jack 2026-12-04: "go dark for 3min"); 300 from 2026-11-14, 600 before


def series_asset(series: str) -> Optional[str]:
    """KXBTCEVENT -> BTC: the asset of a KX<ASSET>EVENT series the fleet can
    price (its Kraken / Coinbase pair is known), else None."""
    m = SERIES_RE.match(series or "")
    if not m or m.group(1) not in ASSET_PAIRS:
        return None
    return m.group(1)


def _f(market: dict, key: str) -> Optional[float]:
    try:
        v = float(market[key])
    except (KeyError, TypeError, ValueError):
        return None
    return v if v > 0 else None


def terminal_shape(market: dict) -> Tuple[Optional[str], Optional[float], Optional[float]]:
    """(kind, lo, hi) for a terminal strike -- kind 'greater' (lo), 'less'
    (hi) or 'between' (lo, hi) -- else (None, None, None): an early close
    condition (a touch market), an unknown strike type, or rules that do not
    name a simple average of a CF Benchmarks index immediately before the
    observation."""
    if market.get("early_close_condition"):
        return None, None, None
    rules = (market.get("rules_primary") or "") + " " + (market.get("rules_secondary") or "")
    # "CF Benchmarks' Bitcoin Real-Time Index (BRTI)", "... CME CF Ether-Dollar
    # Real Time Index (ETHUSD_RTI)", "... CF Hyperliquid-Dollar Spot Rate
    # (HYPEUSD_RTI)": the wording varies by asset, the shape does not
    if not re.search(r"simple average of CF Benchmarks", rules, re.I) \
            or not re.search(r"immediately before", rules, re.I):
        return None, None, None
    st = market.get("strike_type")
    if st == "greater":
        k = _f(market, "floor_strike")
        return ("greater", k, None) if k else (None, None, None)
    if st == "less":
        k = _f(market, "cap_strike")
        return ("less", None, k) if k else (None, None, None)
    if st == "between":
        lo, hi = _f(market, "floor_strike"), _f(market, "cap_strike")
        return ("between", lo, hi) if lo and hi and hi > lo else (None, None, None)
    return None, None, None


def terminal_prob(spot: float, strike: float, sigma_daily: float, t_days: float) -> float:
    """P(S_T >= strike), driftless in price (crypto_updown_mm.terminal_prob)."""
    if spot <= 0 or strike <= 0:
        raise ValueError(f"bad spot/strike: {spot}/{strike}")
    if t_days <= 0 or sigma_daily <= 0:
        return 1.0 if spot >= strike else 0.0
    s = sigma_daily * math.sqrt(t_days)
    d2 = (math.log(spot / strike) - 0.5 * s * s) / s
    return min(max(0.5 * (1.0 + math.erf(d2 / math.sqrt(2.0))), 0.0), 1.0)


def shape_prob(kind: str, lo: Optional[float], hi: Optional[float], spot: float,
               sigma: float, t_days: float) -> float:
    if kind == "greater":
        return terminal_prob(spot, lo, sigma, t_days)
    if kind == "less":
        return 1.0 - terminal_prob(spot, hi, sigma, t_days)
    return max(0.0, terminal_prob(spot, lo, sigma, t_days)
               - terminal_prob(spot, hi, sigma, t_days))


def price_band(kind: str, lo: Optional[float], hi: Optional[float], spot: float,
               sigma: float, t_days: float, spot_band: float = SPOT_BAND,
               vol_lo: float = VOL_LO, vol_hi: float = VOL_HI
               ) -> Tuple[float, float, float]:
    """(p, p_lo, p_hi): the model, and its extremes over spot x (1 +-
    spot_band) and sigma x {vol_lo, 1, vol_hi}. A 'between' bucket peaks
    inside the grid, so the grid includes the middle points."""
    p = shape_prob(kind, lo, hi, spot, sigma, t_days)
    ps = [shape_prob(kind, lo, hi, spot * (1.0 + ds), sigma * vm, t_days)
          for ds in (-spot_band, 0.0, spot_band) for vm in (vol_lo, 1.0, vol_hi)]
    return p, min(ps), max(ps)


def _close_ts(market: dict) -> Optional[float]:
    s = market.get("close_time") or market.get("expected_expiration_time")
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# CRYPTO OPEN FAIR (Jack 2026-12-09: "all crypto should have fair"): the open family's
# other shapes -- everything the IMM quotes in Kalshi's Crypto category besides the *EVENT
# ladders -- priced on the same spot, the same shrunk sigma and the same driftless GBM.
#   TOUCH   "Will Bitcoin be below $40,000 by Jun 30, 2027?" (KXBTCPRICE), "... exceed
#           $100,000 before Jan 1, 2028?" (KXBTCHITBY, KXBTCHIT60K, KXETHABOVE*BY,
#           KXSOLABOVEBY, KXBTC2026200): an early close condition and a greater / less strike.
#           YES if the coin crosses the strike at any minute from issuance to the deadline:
#           the crypto touch fleet's one-touch probability (crypto_touch_mm.touch_prob).
#   RACE    "Will BTC hit $45,000 before $50,000 by Dec 31, 2027?" (KXBTC45VS50,
#           KXBTC25VS100, ...): YES if the FIRST threshold named is reached first, NO if the
#           other is or neither is by the deadline (the rules say so; a race whose rules do
#           not is not priced). race_prob: the two-barrier first-passage probability with a
#           deadline (an eigenfunction series, exact for the model).
#   TERMINAL a 60-second CF Benchmarks average at one time, no early close (KXSOL26500):
#           shape_prob at its close, as the *EVENT strikes.
# Anything else (FDV, airdrops, all-time highs, 15-minute up/downs, a coin with no Kraken
# feed) has no fair: the bot's gate stands it aside.
# ---------------------------------------------------------------------------

_RACE_RE = re.compile(r"reaches\s+\$([\d,]+(?:\.\d+)?)\s+before\s+reaching\s+\$([\d,]+(?:\.\d+)?)", re.I)
_RACE_NEITHER_NO_RE = re.compile(r"neither threshold is reached by the deadline,\s*the market resolves to No", re.I)
_TERMINAL_OPEN_RE = re.compile(r"(?:simple )?average of .{0,40}CF Benchmarks", re.I)
# a touch Kalshi sets no early-close flag on (KXDOGEMAX1: "an average ... in any sixty second
# period starting November 21, 2024, and ending Jun 1, 2027"). Reading a terminal market as a
# touch only raises its fair (P(touch) >= P(end there)): the safe side for a YES seller.
_TOUCH_WORDS_RE = re.compile(r"in any sixty[- ]second period|at least once|at any (?:point|time)"
                             r"|\bever (?:above|below)", re.I)
_ABOVE_RE = re.compile(r"\babove\b|\bat least\b|or (?:higher|more)|\bexceeds?\b", re.I)
_BELOW_RE = re.compile(r"\bbelow\b|or (?:lower|less)|\bless than\b|\bunder\b", re.I)


def _open_strikes(market: dict) -> Tuple[str, Optional[float], Optional[float]]:
    """(strike type, floor, cap) of a /markets row, reading a "custom" strike's
    custom_strike {floor_strike, cap_strike} (KXDOGE / KXSHIBA daily) and folding >= / <=
    into greater / less (the model is continuous)."""
    st = str(market.get("strike_type") or "").strip().lower()
    lo, hi = _f(market, "floor_strike"), _f(market, "cap_strike")
    if st == "custom":
        cs = market.get("custom_strike") if isinstance(market.get("custom_strike"), dict) else {}
        try:
            lo = float(cs.get("floor_strike")) if str(cs.get("floor_strike") or "").strip() else None
            hi = float(cs.get("cap_strike")) if str(cs.get("cap_strike") or "").strip() else None
        except (TypeError, ValueError):
            return "custom", None, None
        lo = lo if lo and lo > 0 else None
        hi = hi if hi and hi > 0 else None
        st = "between" if lo and hi else "greater" if lo else "less" if hi else "custom"
    st = {"greater_or_equal": "greater", "less_or_equal": "less"}.get(st, st)
    return st, lo, hi


def _ts_of(s) -> Optional[float]:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _money(s: str) -> Optional[float]:
    try:
        v = float(str(s).replace(",", ""))
    except ValueError:
        return None
    return v if math.isfinite(v) and v > 0 else None


def open_shape(market: dict, asset: Optional[str] = None) -> dict:
    """The shape of a crypto open family market, for open_price_band:
    {"kind": "touch_max" | "touch_min", "lo" | "hi": strike, "deadline_ts"},
    {"kind": "race", "lo", "hi", "yes_low": the lower threshold is YES's, "deadline_ts"},
    {"kind": "greater" | "less" | "between", "lo", "hi", "deadline_ts"} (terminal), or
    {"err": why} -- a shape it does not price. The deadline is the earlier of Kalshi's
    close_time and expected_expiration_time (KXSOLABOVEBY closes at 10:00 ET after its
    midnight deadline, KXBTCPRICE expires a month after its own); a terminal strike's is its
    close_time (the minute it settles on)."""
    rules = (market.get("rules_primary") or "") + " " + (market.get("rules_secondary") or "")
    bad = price_rules_err(market, asset)
    if bad:
        return {"err": bad}
    close_ts = _ts_of(market.get("close_time"))
    exp_ts = _ts_of(market.get("expected_expiration_time"))
    ends = [x for x in (close_ts, exp_ts) if x is not None]
    deadline = min(ends) if ends else None
    st = str(market.get("strike_type") or "").strip().lower()
    early = bool(market.get("early_close_condition"))
    m = _RACE_RE.search(rules)
    if m:
        first, second = _money(m.group(1)), _money(m.group(2))
        if first is None or second is None or first == second:
            return {"err": "race thresholds unread"}
        if not _RACE_NEITHER_NO_RE.search(rules):
            return {"err": "race: what neither-by-the-deadline resolves to is unread"}
        if deadline is None:
            return {"err": "no deadline"}
        return {"kind": "race", "lo": min(first, second), "hi": max(first, second),
                "yes_low": first < second, "deadline_ts": deadline}
    st_o, lo_o, hi_o = _open_strikes(market)
    if not early and st_o in ("greater", "less") and _TOUCH_WORDS_RE.search(rules) \
            and terminal_shape(market)[0] is None:
        k = lo_o if st_o == "greater" else hi_o
        if not k:
            return {"err": "touch strike unread"}
        if deadline is None:
            return {"err": "no deadline"}
        return {"kind": "touch_max" if st_o == "greater" else "touch_min",
                "lo": k if st_o == "greater" else None, "hi": k if st_o == "less" else None,
                "deadline_ts": deadline}
    if early:
        if st in ("greater", "greater_or_equal"):
            k = _f(market, "floor_strike")
            if not k:
                return {"err": "touch strike unread"}
            kind, lo, hi = "touch_max", k, None
        elif st in ("less", "less_or_equal"):
            k = _f(market, "cap_strike")
            if not k:
                return {"err": "touch strike unread"}
            kind, lo, hi = "touch_min", None, k
        else:
            return {"err": f"early-close market with strike type {st or 'none'}"}
        if deadline is None:
            return {"err": "no deadline"}
        return {"kind": kind, "lo": lo, "hi": hi, "deadline_ts": deadline}
    kind, lo, hi = terminal_shape(market)
    if kind is None and _TERMINAL_OPEN_RE.search(rules):
        prim = market.get("rules_primary") or ""
        if st_o == "greater" and lo_o and _ABOVE_RE.search(prim):
            kind, lo, hi = "greater", lo_o, None
        elif st_o == "less" and hi_o and _BELOW_RE.search(prim):
            kind, lo, hi = "less", None, hi_o
        elif st_o == "between" and lo_o and hi_o and hi_o > lo_o:
            kind, lo, hi = "between", lo_o, hi_o
    if kind is not None:
        ct = close_ts if close_ts is not None else exp_ts
        if ct is None:
            return {"err": "no close time"}
        return {"kind": kind, "lo": lo, "hi": hi, "deadline_ts": ct}
    return {"err": "shape not modelled (no touch, race or index-average strike)"}


def _first_exit_low(y: float, width: float, c: float, sigma: float, t: float) -> float:
    """P(a Brownian motion with drift c * sigma^2 and variance sigma^2 a day, started y above
    0 on [0, width], leaves through 0 within t days). The steady state minus the eigenfunction
    series of the transient (heat equation after removing the drift); exact for the model."""
    if y <= 0.0:
        return 1.0
    if y >= width:
        return 0.0
    k = 2.0 * c
    den = 1.0 - math.exp(-k * width)
    u_inf = (math.exp(-k * y) - math.exp(-k * width)) / den
    if t <= 0.0 or sigma <= 0.0:
        return 0.0
    s2 = sigma * sigma
    # terms past exp(-40) are dropped: n up to width/pi * sqrt(80 / (sigma^2 t))
    n_max = int(min(20000.0, width / math.pi * math.sqrt(80.0 / (s2 * t)) + 2.0))
    e_kw = math.exp(-k * width)
    e_pc, e_mc = math.exp(c * width), math.exp(-c * width)
    tot = 0.0
    for n in range(1, n_max + 1):
        w = n * math.pi / width
        sgn = -1.0 if n % 2 else 1.0
        i_m = w * (1.0 - sgn * e_mc) / (c * c + w * w)        # I(-c)
        i_p = w * (1.0 - sgn * e_pc) / (c * c + w * w)        # I(+c)
        b = (2.0 / width) * (i_m - e_kw * i_p) / den
        tot += b * math.sin(w * y) * math.exp(-0.5 * s2 * w * w * t)
    u = u_inf - math.exp(-c * y - 0.5 * s2 * c * c * t) * tot
    return min(max(u, 0.0), 1.0)


def race_prob(spot: float, lo: float, hi: float, sigma_daily: float, t_days: float,
              yes_low: bool = True) -> float:
    """P(the coin reaches `lo` before `hi`, within t_days) under driftless GBM (log drift
    -sigma^2/2, crypto_touch_mm.touch_prob's convention) -- or `hi` before `lo` when
    yes_low is False. A spot at or past a threshold has reached it."""
    if spot <= 0 or lo <= 0 or hi <= lo:
        raise ValueError(f"bad race: spot {spot}, thresholds {lo}/{hi}")
    if spot <= lo:
        return 1.0 if yes_low else 0.0
    if spot >= hi:
        return 0.0 if yes_low else 1.0
    width = math.log(hi / lo)
    if yes_low:
        return _first_exit_low(math.log(spot / lo), width, -0.5, sigma_daily, t_days)
    # the upper threshold first: reflect (y -> width - y flips the drift's sign)
    return _first_exit_low(math.log(hi / spot), width, 0.5, sigma_daily, t_days)


def open_prob(shape: dict, spot: float, sigma: float, t_days: float) -> float:
    kind = shape.get("kind")
    if kind == "touch_max":
        return ctm.touch_prob(spot, float(shape["lo"]), sigma, t_days, "max")
    if kind == "touch_min":
        return ctm.touch_prob(spot, float(shape["hi"]), sigma, t_days, "min")
    if kind == "race":
        return race_prob(spot, float(shape["lo"]), float(shape["hi"]), sigma, t_days,
                         bool(shape.get("yes_low", True)))
    if kind in ("greater", "less", "between"):
        return shape_prob(kind, shape.get("lo"), shape.get("hi"), spot, sigma, t_days)
    raise ValueError(f"no fair for shape {kind!r}")


OPEN_SIGMAS = ("shrunk", "raw", "max")


def open_sigma(kind: str, shrunk: Optional[float], raw: Optional[float]) -> Optional[float]:
    """The sigma an open family market prices on: the fleet's shrunk sigma, its raw (unshrunk)
    blend, or the higher of the two ("max": the family sells YES, so the higher is the safe
    side -- in a trend the shrink toward the long-run median under-prices every touch)."""
    vals = [v for v in (shrunk, raw) if v is not None and v > 0]
    if kind == "raw" and raw:
        return raw
    if kind == "max" and vals:
        return max(vals)
    return shrunk if shrunk else (raw if kind != "shrunk" else None)


def open_price_band(shape: dict, spot: float, sigma: float, t_days: float,
                    spot_band: float = SPOT_BAND, vol_lo: float = VOL_LO,
                    vol_hi: float = VOL_HI) -> Tuple[float, float, float]:
    """(p, p_lo, p_hi) for an open family shape: the model, and its extremes over spot x
    (1 +- spot_band) and sigma x {vol_lo, 1, vol_hi} (price_band's grid)."""
    p = open_prob(shape, spot, sigma, t_days)
    ps = [open_prob(shape, spot * (1.0 + ds), sigma * vm, t_days)
          for ds in (-spot_band, 0.0, spot_band) for vm in (vol_lo, 1.0, vol_hi)]
    return p, min(ps), max(ps)


class CryptoEventWatch:
    """The refresher's state: market lists every META_REFRESH_SECS, each
    asset's sigma every VOL_REFRESH_SECS, spots every refresh(); `snap` is
    what the gate reads.

    snap = {"checked_ts", "assets": {asset: {spot, spot_ts, sigma, ...,
    hold_until, err}}, "markets": {ticker: {asset, kind, lo, hi, close_ts,
    t_days, p, p_lo, p_hi, spot, sigma, spot_ts, hold_until} or {err}},
    "errors": [...], "model": {...}}"""

    def __init__(self, get_json: Optional[Callable[[str, dict], dict]],
                 series: Callable[[], Iterable[str]],
                 spot_band: float = SPOT_BAND, vol_lo: float = VOL_LO,
                 vol_hi: float = VOL_HI, jump_pct: float = JUMP_PCT,
                 jump_window_s: float = JUMP_WINDOW_SECS,
                 jump_hold_s: float = JUMP_HOLD_SECS,
                 fetch_price: Optional[Callable[[str, Optional[float]], float]] = None,
                 fetch_closes: Optional[Callable[[str, float], List[float]]] = None,
                 spot_assets: Optional[Callable[[], Iterable[str]]] = None,
                 open_markets: Optional[Callable[[], Dict[str, dict]]] = None,
                 open_sigma_kind: str = "max"):
        self.get_json = get_json
        self.series_fn = series
        # SPOT-ONLY ASSETS (2026-12-09): coins whose spot the IMM's crypto TOUCH near-spot
        # holdout reads with no *EVENT series of their own -- the spot and its jump hold, no
        # sigma, no markets priced
        self.spot_assets_fn = spot_assets
        # CRYPTO OPEN FAIR (2026-12-09): the open family's markets the IMM quotes, {ticker:
        # open_shape(...) + {"asset"}} -- priced each refresh on their coin's spot and sigma
        self.open_markets_fn = open_markets
        self.open_sigma_kind = open_sigma_kind if open_sigma_kind in OPEN_SIGMAS else "max"
        self.spot_band, self.vol_lo, self.vol_hi = spot_band, vol_lo, vol_hi
        self.jump_pct, self.jump_window_s, self.jump_hold_s = jump_pct, jump_window_s, jump_hold_s
        self._fetch_price = fetch_price or self._kraken_price
        self._fetch_closes = fetch_closes or self._kraken_closes
        self.meta_at = 0.0
        self.markets: List[dict] = []
        self.vol: Dict[str, dict] = {}           # asset -> {sigma, raw, med, ts}
        self.spot: Dict[str, dict] = {}          # asset -> {spot, ts}
        self.hist: Dict[str, Deque[Tuple[float, float]]] = {}
        self.hold_until: Dict[str, float] = {}
        self.snap: Optional[dict] = None

    # --- feeds (the fleet's) ---------------------------------------------
    @staticmethod
    def _cfg(asset: str):
        kr, cb = FEED_PAIRS[asset]
        return ctm.MarketConfig(f"{asset}-EVENT", asset, f"KX{asset}EVENT", "max", kr, cb)

    def _kraken_price(self, asset: str, prev: Optional[float]) -> float:
        return ctm.fetch_live_price(self._cfg(asset), prev)

    def _kraken_closes(self, asset: str, now_ts: float) -> List[float]:
        candles = ctm.fetch_ohlc(self._cfg(asset), 1440)
        closes = [c for _ts, c, _h, _l in candles]
        day0 = int(now_ts // 86400 * 86400)
        if candles and candles[-1][0] >= day0:
            closes = closes[:-1]                 # the in-progress UTC day
        return closes

    # --- refresh ------------------------------------------------------------
    def _list_markets(self) -> List[dict]:
        out: List[dict] = []
        for s in sorted({x for x in self.series_fn() if series_asset(x)}):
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

    def _refresh_vol(self, asset: str, now_ts: float) -> None:
        v = self.vol.get(asset)
        if v and now_ts - v["ts"] < VOL_REFRESH_SECS:
            return
        closes = self._fetch_closes(asset, now_ts)
        sigma, raw, med = ctm.shrunk_daily_vol(closes, VOL_SHRINK_W)
        if not (0.001 <= sigma <= 0.5):
            raise ValueError(f"{asset} daily vol {sigma:.4f} outside sanity range")
        self.vol[asset] = {"sigma": sigma, "raw": raw, "med": med, "ts": now_ts,
                           "n": len(closes)}

    def _refresh_spot(self, asset: str, now_ts: float) -> None:
        prev = (self.spot.get(asset) or {}).get("spot")
        px = float(self._fetch_price(asset, prev))
        if px <= 0:
            raise ValueError(f"{asset} bad spot {px}")
        self.spot[asset] = {"spot": px, "ts": now_ts}
        h = self.hist.setdefault(asset, deque())
        h.append((now_ts, px))
        while h and now_ts - h[0][0] > self.jump_window_s:
            h.popleft()
        lo = min(x for _t, x in h)
        hi = max(x for _t, x in h)
        if lo > 0 and (px / lo - 1.0 > self.jump_pct or 1.0 - px / hi > self.jump_pct):
            self.hold_until[asset] = now_ts + self.jump_hold_s

    def refresh(self, now_ts: Optional[float] = None) -> dict:
        now_ts = time.time() if now_ts is None else now_ts
        errors: List[str] = []
        if now_ts - self.meta_at >= META_REFRESH_SECS or not self.markets:
            try:
                self.markets = self._list_markets()
                self.meta_at = now_ts
            except Exception as e:                       # keep the last list
                errors.append(f"markets: {type(e).__name__}: {str(e)[:100]}")
        assets = sorted({a for a in (series_asset(str(m.get("event_ticker") or m.get("ticker") or "").split("-")[0])
                                     for m in self.markets) if a})
        opens: Dict[str, dict] = {}
        if self.open_markets_fn is not None:
            try:
                opens = {str(t): dict(v) for t, v in (self.open_markets_fn() or {}).items()
                         if isinstance(v, dict)}
            except Exception as e:                       # the open gate fails closed: no entry
                errors.append(f"open markets: {type(e).__name__}: {str(e)[:80]}")
        open_assets = sorted({str(v.get("asset")) for v in opens.values()
                              if v.get("asset") in FEED_PAIRS and not v.get("err")} - set(assets))
        assets = sorted(set(assets) | set(open_assets))
        spot_only: List[str] = []
        if self.spot_assets_fn is not None:
            try:
                spot_only = sorted({str(a) for a in self.spot_assets_fn() or ()
                                    if str(a) in FEED_PAIRS} - set(assets))
            except Exception as e:                       # the touch holdout fails closed on no spot
                errors.append(f"spot assets: {type(e).__name__}: {str(e)[:80]}")
        a_err: Dict[str, str] = {}
        for a in spot_only:
            try:
                self._refresh_spot(a, now_ts)
            except Exception as e:                       # the spot ages; the gate's TTL fails closed
                errors.append(f"{a} spot: {type(e).__name__}: {str(e)[:80]}")
                if a not in self.spot:
                    a_err[a] = f"spot: {type(e).__name__}: {str(e)[:100]}"
        for a in assets:
            try:
                self._refresh_vol(a, now_ts)
            except Exception as e:
                if a not in self.vol:
                    a_err[a] = f"vol: {type(e).__name__}: {str(e)[:100]}"
                errors.append(f"{a} vol: {type(e).__name__}: {str(e)[:80]}")
            try:
                self._refresh_spot(a, now_ts)
            except Exception as e:                       # the spot ages; the gate's TTL fails closed
                errors.append(f"{a} spot: {type(e).__name__}: {str(e)[:80]}")
                if a not in self.spot:
                    a_err.setdefault(a, f"spot: {type(e).__name__}: {str(e)[:100]}")
        mk: Dict[str, dict] = {}
        for m in self.markets:
            t = str(m.get("ticker") or "")
            a = series_asset(t.split("-")[0])
            if not t or not a:
                continue
            if a in a_err:
                mk[t] = {"asset": a, "err": a_err[a]}
                continue
            kind, lo, hi = terminal_shape(m)
            if kind is None:
                mk[t] = {"asset": a, "err": "not a terminal index-average strike"}
                continue
            ct = _close_ts(m)
            if ct is None:
                mk[t] = {"asset": a, "err": "no close time"}
                continue
            sp, vo = self.spot[a], self.vol[a]
            t_days = max(0.0, (ct - sp["ts"]) / 86400.0)
            try:
                p, p_lo, p_hi = price_band(kind, lo, hi, sp["spot"], vo["sigma"], t_days,
                                           self.spot_band, self.vol_lo, self.vol_hi)
            except Exception as e:
                mk[t] = {"asset": a, "err": f"price: {type(e).__name__}: {str(e)[:80]}"}
                continue
            mk[t] = {"asset": a, "kind": kind, "lo": lo, "hi": hi, "close_ts": ct,
                     "t_days": round(t_days, 4), "p": round(p, 5),
                     "p_lo": round(p_lo, 5), "p_hi": round(p_hi, 5),
                     "spot": sp["spot"], "spot_ts": sp["ts"], "sigma": round(vo["sigma"], 6),
                     "hold_until": self.hold_until.get(a)}
        for t, sh in opens.items():
            a = sh.get("asset")
            if sh.get("err"):
                mk[t] = {"asset": a, "family": "open", "err": str(sh["err"])[:160]}
                continue
            if a not in FEED_PAIRS:
                mk[t] = {"asset": a, "family": "open", "err": f"no spot feed for {a or 'its coin'}"}
                continue
            if a in a_err or a not in self.spot or a not in self.vol:
                mk[t] = {"asset": a, "family": "open",
                         "err": a_err.get(a) or f"{a} spot / sigma unread"}
                continue
            sp, vo = self.spot[a], self.vol[a]
            dl = sh.get("deadline_ts")
            sg = open_sigma(self.open_sigma_kind, vo.get("sigma"), vo.get("raw"))
            try:
                t_days = max(0.0, (float(dl) - sp["ts"]) / 86400.0)
                p, p_lo, p_hi = open_price_band(sh, sp["spot"], sg, t_days,
                                                self.spot_band, self.vol_lo, self.vol_hi)
            except Exception as e:
                mk[t] = {"asset": a, "family": "open",
                         "err": f"price: {type(e).__name__}: {str(e)[:80]}"}
                continue
            mk[t] = {"asset": a, "family": "open", "kind": sh.get("kind"), "lo": sh.get("lo"),
                     "hi": sh.get("hi"), "yes_low": sh.get("yes_low"), "close_ts": dl,
                     "t_days": round(t_days, 4), "p": round(p, 5),
                     "p_lo": round(p_lo, 5), "p_hi": round(p_hi, 5),
                     "spot": sp["spot"], "spot_ts": sp["ts"], "sigma": round(sg, 6),
                     "sigma_kind": self.open_sigma_kind, "hold_until": self.hold_until.get(a)}
        self.snap = {
            "checked_ts": now_ts,
            "assets": {a: {"spot": (self.spot.get(a) or {}).get("spot"),
                           "spot_ts": (self.spot.get(a) or {}).get("ts"),
                           "sigma": (self.vol.get(a) or {}).get("sigma"),
                           "sigma_raw": (self.vol.get(a) or {}).get("raw"),
                           "sigma_med": (self.vol.get(a) or {}).get("med"),
                           "vol_ts": (self.vol.get(a) or {}).get("ts"),
                           "hold_until": self.hold_until.get(a),
                           "err": a_err.get(a)} for a in sorted(set(assets) | set(spot_only))},
            "markets": mk,
            "errors": errors,
            "model": {"spot_band": self.spot_band, "vol_lo": self.vol_lo,
                      "vol_hi": self.vol_hi, "vol_shrink_w": VOL_SHRINK_W,
                      "jump_pct": self.jump_pct, "jump_window_s": self.jump_window_s,
                      "jump_hold_s": self.jump_hold_s},
        }
        return self.snap


def write_status(path: str, snap: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=1, sort_keys=True, default=str)
    replace_retry(tmp, path)


if __name__ == "__main__":                               # a dry read, no orders
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from kalshi_reads import kalshi_get
    ser = (sys.argv[1] if len(sys.argv) > 1 else
           "KXBTCEVENT,KXETHEVENT,KXSOLEVENT,KXHYPEEVENT").split(",")
    w = CryptoEventWatch(lambda p, q: kalshi_get(p, q), lambda: ser)
    snap = w.refresh()
    for a, v in snap["assets"].items():
        print(a, v)
    for t, e in sorted(snap["markets"].items()):
        if "p" in e:
            print(f"{t:42s} p {100 * e['p']:5.1f}  band {100 * e['p_lo']:5.1f}-{100 * e['p_hi']:5.1f}  t {e['t_days']:.2f}d")
        else:
            print(t, e)
    print(snap["errors"])
