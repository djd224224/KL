#!/usr/bin/env python3
"""Vercel AI Gateway pre-D fair values for incentive_mm's Vercel gate.

Jack 2026-09-27: "build the pre-D Vercel gate". The Kalshi Vercel families
settle on one UTC day D of Vercel's official AI Gateway leaderboard data
(vercel.com/docs/ai-gateway/leaderboards; export /api/ai/leaderboard-export,
CC BY 4.0 (c) 2026 Vercel):
  KXOPENVSPEND / KXMOONVSPEND / KXANTHVSPEND   a lab's share of SPEND on D
  KXGOOGVREQ / KXOPENVREQ / KXDEEPVREQ / KXANTHVREQ   ... of REQUESTS on D
      (1 dp, strictly above the strike; ticker DDMMMYY = D, close 03:59Z D+1;
      all 19 numeric settlements reproduce exactly from dataset=labs,
      modality=all)
  KXOPENSOURCESHARE   the open-weights share of TOKENS on D (ticker YYMMMDD =
      D+1, close 14:00Z D+1; read since 2026-10-22 straight off Vercel's
      weight-class chart, the number the rules name -- see OPEN_SOURCE --
      with the summed token share of the open-weight-only labs, within
      ~1 pp of the chart before Reflection's Beam, as the fallback)
The export shows the RUNNING day D live, and the informed flow trades D off
it (makers lost ~8c/contract during D), so the bot quotes these ONLY BEFORE
D: incentive_mm cuts every market at D 00:00Z - IMM_VERCEL_CUTOFF_BEFORE_D_MIN.

Fair value, with T = today (UTC) and k = D - T >= 1 days ahead. Two anchors:

RUNNING (Jack 2026-10-01: "yes anchor the fair on D-1's running share"). The
export carries T's running share all day, and the complete-day anchor
cannot see it (on the D = 9/30 pre-D tape makers lost $392 on trades the
complete-anchor gate left open, $156 under this one; e.g. 9/28 06:18Z, an
80c bid on KXOPENSOURCESHARE-26OCT01-T69 the stale Sunday anchor called
85c, the Monday running share 3c). From RUN_START_MIN after 00:00Z:
    X_D = R_T(tau) + delta + e_k
R_T(tau) the running share now (tau = minutes since 00:00Z); delta the
running-to-final error of the same series at the same tau (final - running)
on each logged complete day (the KL-data vercel-logger, every 2 min), which
keeps the strong hour-of-day biases (DeepSeek requests read ~9 pp high at
01Z and ~2 pp high at 12Z, Anthropic spend ~5 pp low early) and is widened
x RUN_WIDEN about its mean; e_k the empirical k-day changes below. No usable
running block, or fewer than RUN_MIN_DAYS calibration days for a series ->
no entry for it (the gate fails closed): once R_T is public the D-2 anchor
is never a fallback.

COMPLETE (the 9/27 model; before RUN_START_MIN, while T's block is still
degenerate, or with IMM_VERCEL_RUN_ANCHOR=0):
    X_D = X_L + e_h,  L = T - 1 the latest complete day, h = D - L.

e_h ~ the empirical h-day changes x_d - x_{d-h} over the last HISTORY_DAYS
complete days, widened about their median by LAB_WIDEN for the lab series
(the lab backtest was overconfident: fairs of 80-100% settled YES 67% of
the time) and OPEN_WIDEN for KXOPENSOURCESHARE.
P(YES) = P(round1(X_D) > K) = P(X_D >= g - 0.05), g the first 0.1 step
above K.

WEEKDAY + MEAN REVERSION (Jack 2026-10-05: "fix open-weight shares and
Moonshot"). The 10/05 check-in (KL-data/vercel-logger/analysis-2026-10-05)
found the running fair ~9 pp low on the open-weights share for a weekend D
(a Friday running share priced a Sunday) and ~6 pp low on Moonshot spend
after its 10/01 drop, with Brier vs the book +0.066 and +0.170. Two terms,
each on by series (the other six series are unchanged):
  DOW_SERIES (KXOPENSOURCESHARE; + KXGOOGVREQ / KXDEEPVREQ / KXANTHVREQ
      since 2026-10-11): changes of the series less its weekday
      effect (each day's deviation from its centred 7-day mean over
      SEASON_DAYS, by weekday; open-weights runs ~+4 pp Sat/Sun, -1 to -2.6
      Mon-Thu), re-centred by effect(D) - effect(anchor day).
  MR_SERIES (KXMOONVSPEND): the k-day change regressed on the start day's
      deviation from its trailing MR_TRAIL_DAYS mean (slope clipped to
      [-1, 0]; Moonshot's daily changes mean-revert, ac1 -0.23); the
      residuals are the sample, re-centred by slope x the anchor's deviation.
  SQRT_SERIES (KXMOONVSPEND): changes modelled in sqrt(share), so a share
      near zero moves in proportion to its level (it ran 0.6-20.7% in 90
      days; additive changes from a 15% week put mass below zero at 5%).
Walk-forward backtest on Vercel's export 2026-01..10 (KL-data/vercel-logger/
fairfix-2026-10-05; anchor = the day's final, k = 1..3): Brier of P(X_D >= K)
on a strike grid, Jan-Apr / May-Jul / Aug-Oct --
  open-weights  0.0797 / 0.1015 / 0.1272 -> 0.0816 / 0.0851 / 0.0982 (x1.5)
                wrong "decided" calls 1.5 / 2.3 / 4.0% -> 0.8 / 0.8 / 1.6%
  Moonshot      0.1622 / 0.1028 / 0.1558 -> 0.1610 / 0.0986 / 0.1471
                wrong "decided" calls 11.7 / 6.4 / 5.0% -> 6.3 / 5.6 / 4.5%
OPEN_WIDEN 1.0 -> 1.5 with it: at 1.0 the open-weights 5-95% band missed
16-17% of May-Oct outcomes (8% at 1.5). A log space was tried for Moonshot
and dropped: comparable Brier, but 95th percentiles of 50-88% share.

WEEKDAY RE-FIT (Jack 2026-11-02: "Re-fit weekday term", after the 02NOV26
cohort lost -$318 on a Monday D, -$288 of it on four fair leads the book
priced right). In October the weekly cycle grew on the business-usage series
and the model missed the weekend <-> weekday turn: a Monday D read too low
on OpenAI / Anthropic spend, OpenAI / DeepSeek requests (no weekday term, or
a weak one), and Google requests too high Mon-Wed (its 90-day level-space
term, learned at a 13-18% share, kept a -2.5 pp Saturday dip at ~9%). Two
changes, the cautious variant (Jack 2026-11-02: "ship C3"):
  DOW_SERIES = all eight series (the four 2026-10-11 left out included).
  LOG_SERIES (KXGOOGVREQ, KXANTHVREQ): changes and the weekday effect
      modelled in log(share), so the weekly cycle scales with the level.
Backtest (complete anchors h = 1..4, CRPS of the widened sample vs the
day's value, mean ratio to the old model over the eight series; Brier vs the
book at D-1 00:30Z on the logger's two-sided strikes, 7 lab series):
  Mar-Sep 2026: CRPS x0.997 (worst ANTHVSPEND x1.019) -- no variant did
      much better before October; the cycle is new.
  10/01-11/02:  CRPS x0.923 (worst x1.000); Brier 0.150 -> 0.136 vs the
      book's 0.140 (Mon 0.133 -> 0.097 vs 0.088; Sat/Sun 0.162 -> 0.136 vs
      0.132). 11/02's four lead fills: three no longer lead (fairs 22 / 48 /
      73% vs prices 26c bid / 50c / 68-72c asks); T11P0's 41c bid sits under
      a 47% fair.
  The bolder variant, log space for all six lab series but Moonshot
  (IMM_VERCEL_LOG_SERIES=KXOPENVSPEND,KXANTHVSPEND,KXGOOGVREQ,KXOPENVREQ,
  KXDEEPVREQ,KXANTHVREQ): Mar-Sep x1.014 (worst OPENVSPEND x1.058), October
  x0.868, Brier 0.129 (Mon 0.089, Sat/Sun 0.129). Its tails held, but for
  DeepSeek's low-share spring (99th pct 3.9x the level).
IMM_VERCEL_DOW_SERIES / IMM_VERCEL_LOG_SERIES restore any mix.

Reads: the 100-day history (~2 MB) once per HISTORY_REFRESH_SECS and at
each new UTC day, plus a fresh yesterday + today read (~40 KB) every refresh;
the weight-class chart the same way (~25 KB, then ~1 KB).

Writes VERCEL_FAIR_FILE: per EVENT ticker (D = today+1 .. today+HORIZON_DAYS,
4 since 2026-10-05: programs post ~3.3 days before D) the series, D, the
anchor ("run" / "complete"), its tag (`last`: "<T>@run" or L), h, the anchor
value (`x_l`) and the widened error sample (X_D - x_l).
"""
from __future__ import annotations

import gzip
import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import re
import statistics
import time
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import requests

EXPORT = "https://vercel.com/api/ai/leaderboard-export"
UA = {"User-Agent": "KL-IMM-vercel-gate/1.0"}
LAB_SERIES = {
    "KXOPENVSPEND": ("openai", "spend"), "KXMOONVSPEND": ("moonshotai", "spend"),
    "KXANTHVSPEND": ("anthropic", "spend"), "KXGOOGVREQ": ("google", "requests"),
    "KXOPENVREQ": ("openai", "requests"), "KXDEEPVREQ": ("deepseek", "requests"),
    "KXANTHVREQ": ("anthropic", "requests"),
}
OPEN_SERIES = "KXOPENSOURCESHARE"
# labs that ship only open-weight models (the deep-dive's reconstruction);
# baseten since 2026-10-21, the model-coverage gap: its two gateway models,
# Elephant-1 and Mammoth-1 (released 10/20), are both tagged open-weights in
# the gateway's model list (the DeepSeek / Nemotron models it serves count
# under their own labs); reflection since 2026-10-22: Vercel's chart began
# counting Beam 1.0 (both its gateway models tagged open-weights) between the
# D = 10/18 and 10/20 settlements -- 10/20 settled 68.3 vs this sum's 60.7,
# 66.9 with reflection's 6.1% of tokens; 10/18 settled 62.9 vs 63.4 without it
OPEN_WEIGHT_LABS = ("deepseek", "zai", "moonshotai", "stepfun", "xiaomi", "minimax",
                    "alibaba", "inclusionai", "nvidia", "tencent", "meituan", "arcee-ai",
                    "baseten", "reflection")
ALL_SERIES = tuple(LAB_SERIES) + (OPEN_SERIES,)
# THE FAMILY IS DISCOVERED, NOT LISTED (Jack 2026-11-13: "let the vercel family
# be more generalized than a fixed list, so it automatically picks up stuff
# like this", on KXOSSPEND -- listed 11/13 18:01Z with KXGOOGVSPEND, KXZAIVREQ
# and KXZAIVSPEND, none of them in the eight-series list, so none quoted).
# Kalshi's series list carries each series' settlement source; a Vercel AI
# Gateway leaderboard source names its own spec:
#   .../leaderboards/labs + title "<Lab> Vercel <spend|requests|tokens> share"
#       -> a LAB series: that lab's share of that metric in the lab export;
#   .../leaderboards/models?...group=weights#<anchor> -> an OPEN-WEIGHTS
#       series: the Open Weights share of the weight-class chart's metric
#       (#open-vs-closed = tokens, KXOPENSOURCESHARE; #spend = cost,
#       KXOSSPEND). Its running-to-final deltas are the lab sum of the same
#       metric (spend for cost), as KXOPENSOURCESHARE's are of tokens.
# discover() reads the list, register() adds what it finds to LAB_SERIES /
# OPEN_SPECS / ALL_SERIES (the eight above are the base and always win). A
# discovered series takes the default model: the weekday term (DOW_SERIES,
# unless IMM_VERCEL_DOW_SERIES names a set), level space, no mean reversion.
# Every ticker but KXOPENSOURCESHARE's dates D as DDMMMYY.
OPEN_SPECS: Dict[str, str] = {OPEN_SERIES: "tokens"}
LEGACY_D1_SERIES = frozenset({OPEN_SERIES})       # YYMMMDD = D + 1
CHART_METRICS = ("tokens", "cost", "requests")
# the chart's metric -> the lab export's (the lab-sum fallback + deltas)
LAB_METRIC_OF = {"tokens": "tokens", "cost": "spend", "requests": "requests"}
LEADERBOARD_URL = "vercel.com/ai-gateway/leaderboards"
_LAB_TITLE_RE = re.compile(r"^\s*(.+?)\s+vercel\s+(spend|requests|tokens)\s+share\b",
                           re.IGNORECASE)
_OPEN_ANCHOR_METRIC = {"open-vs-closed": "tokens", "tokens": "tokens",
                       "spend": "cost", "cost": "cost", "requests": "requests"}
_registry = {"version": 0}
# KXOPENSOURCESHARE's own number (Jack 2026-10-22: pasted the meta model-
# coverage gap, "QUOTE WITH CARE -- ... make the fix, or block it until
# then"). The rules settle on "the Open Weights percentage in Vercel AI
# Gateway's Open vs. Closed Token Volume chart", and the leaderboard page
# reads that chart from WEIGHT_CLASS_URL: per UTC day, the running day
# included, the open and closed shares of tokens by each model's weight
# class. The lab sum cannot count a mixed lab (meta's Llama, openai's
# gpt-oss, google's Gemma) and lags a reclassification (Reflection's Beam ran
# it ~9 pp low by 10/21); even with reflection in it read 1.5-1.8 pp under
# the chart on 10/20-22. The chart's 10/20 is 68.34; Kalshi settled 68.3.
# OPEN_SOURCE "chart" (the default) prices the open series off it, history
# and running anchor alike, all or nothing per refresh, with the lab sum as
# the fallback when the chart cannot be read; "labs" restores the lab sum.
# The running-to-final deltas stay the logger's lab sums (the logger keeps
# the lab export only).
WEIGHT_CLASS_URL = "https://vercel.com/api/ai/v5/gateway-model-leaderboard"
OPEN_SOURCE = os.environ.get("IMM_VERCEL_OPEN_SOURCE", "chart")
CHART_KEY = ("(weight-class chart)", "tokens")       # its fetch_table entry
_chart_state: dict = {"source": "labs"}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_set(name: str, default: str) -> frozenset:
    return frozenset(s.strip() for s in os.environ.get(name, default).split(",")
                     if s.strip())


HISTORY_DAYS = int(_env_float("IMM_VERCEL_HISTORY_DAYS", 60))
LAB_WIDEN = _env_float("IMM_VERCEL_LAB_WIDEN", 1.5)
OPEN_WIDEN = _env_float("IMM_VERCEL_OPEN_WIDEN", 1.5)          # 1.0 until 2026-10-05
# D up to today+4 (Jack 2026-10-05: "yes IMM_VERCEL_HORIZON_DAYS=4"; at 3 the
# D = 10/8 programs, posted 10/4 16:02Z, sat without a read until 00:00Z)
HORIZON_DAYS = int(_env_float("IMM_VERCEL_HORIZON_DAYS", 4))
MIN_SAMPLE = 20
# weekday effect / mean reversion / sqrt space, by series (2026-10-05).
# The weekday term also on the Google / DeepSeek / Anthropic REQUESTS series
# since 2026-10-11 (Jack: "yes ship 3"): the 10/05 walk-forward backtest
# (fairfix-2026-10-05/bt_lag0.json, anchors Jun-Oct, widen 1.5) cut their
# CRPS 24.6% / 9.5% / 8.5% with the 90% band's coverage unchanged (98 -> 97%,
# 89 -> 88%, 94 -> 94%). It made the other four series slightly worse (OPENVREQ,
# OPENVSPEND, ANTHVSPEND, MOONVSPEND +0.6 to +1.9%), so they stayed off --
# until 2026-11-02 (the weekday re-fit above): all eight carry it, and the
# Google / Anthropic requests series model it in log space.
DOW_SERIES = _env_set("IMM_VERCEL_DOW_SERIES", ",".join(ALL_SERIES))
# unset = every series, discovered ones included (register adds them)
DOW_ALL = os.environ.get("IMM_VERCEL_DOW_SERIES") is None
SEASON_DAYS = int(_env_float("IMM_VERCEL_SEASON_DAYS", 90))
MR_SERIES = _env_set("IMM_VERCEL_MR_SERIES", "KXMOONVSPEND")
MR_TRAIL_DAYS = int(_env_float("IMM_VERCEL_MR_TRAIL_DAYS", 7))
SQRT_SERIES = _env_set("IMM_VERCEL_SQRT_SERIES", "KXMOONVSPEND")
# a series in both takes sqrt; a share at 0 is read at LOG_FLOOR
LOG_SERIES = _env_set("IMM_VERCEL_LOG_SERIES", "KXGOOGVREQ,KXANTHVREQ")
LOG_FLOOR = 1e-3
HISTORY_REFRESH_SECS = _env_float("IMM_VERCEL_HISTORY_REFRESH_SECS", 6 * 3600)
# THE CHART AT ITS OLD PACE (2026-11-24, with the IMM's 1-minute export reads,
# Jack: "do 1 - 3"): the lab export is read fresh every refresh so the lab
# series' fair keeps up with the running share (VERCEL BIDS UNDER THE FAIR);
# the weight-class chart -- two reads a refresh, no CDN cache -- is re-read
# at most every CHART_REFRESH_SECS (the refresh's old 300 s), its last fresh
# yesterday + today read standing in between. 0 reads it every refresh.
CHART_REFRESH_SECS = _env_float("IMM_VERCEL_CHART_REFRESH_SECS", 300)
# D-1 running anchor (2026-10-01); IMM_VERCEL_RUN_ANCHOR=0 restores the
# complete-day anchor all day
RUN_ANCHOR = os.environ.get("IMM_VERCEL_RUN_ANCHOR", "1") == "1"
RUN_START_MIN = _env_float("IMM_VERCEL_RUN_START_MIN", 60)     # after 00:00Z
RUN_MIN_DAYS = int(_env_float("IMM_VERCEL_RUN_MIN_DAYS", 3))
RUN_CALIB_DAYS = int(_env_float("IMM_VERCEL_RUN_CALIB_DAYS", 14))      # newest used
RUN_CALIB_MAX_AGE = int(_env_float("IMM_VERCEL_RUN_CALIB_MAX_AGE", 30))  # days back
RUN_WIDEN = _env_float("IMM_VERCEL_RUN_WIDEN", 1.5)
RUN_TAU_TOL_MIN = _env_float("IMM_VERCEL_RUN_TAU_TOL_MIN", 10)
# a running block is usable once it carries >= RUN_MIN_ROWS rows and >=
# RUN_MIN_ROWS_FRAC of yesterday's (the first 10-50 min of a day carry <= 20)
RUN_MIN_ROWS = 60
RUN_MIN_ROWS_FRAC = 0.8
# a logged day's settled value: its block in the last pass 02:00-14:00Z of
# the next day (frozen by ~01:10Z; Kalshi reads ~14:00Z; requests / tokens
# are revised again from D+2, which settlement never sees)
FINAL_FROM_MIN, FINAL_TO_MIN = 120, 840
INTRADAY_DIR = os.environ.get(
    "IMM_VERCEL_INTRADAY_DIR", r"C:\Users\jackd\Documents\KL-data\vercel-logger\data")
_MON = {m: i + 1 for i, m in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
_MON_NAMES = {v: k for k, v in _MON.items()}
# lab tickers write 5.5 as T5P5, KXOPENSOURCESHARE as T67.5
_STRIKE_RE = re.compile(r"^T(\d+)(?:[P.](\d+))?$")


def measured_day(event_ticker: str) -> Optional[date]:
    """UTC day D an event measures: lab series DDMMMYY = D,
    KXOPENSOURCESHARE YYMMMDD = D + 1. None when it does not parse."""
    parts = (event_ticker or "").split("-")
    if len(parts) < 2 or len(parts[1]) != 7:
        return None
    seg, series = parts[1], parts[0]
    try:
        if series in LEGACY_D1_SERIES:
            d = date(2000 + int(seg[:2]), _MON[seg[2:5]], int(seg[5:7]))
            return d - timedelta(days=1)
        if series in LAB_SERIES or series in OPEN_SPECS:
            return date(2000 + int(seg[5:7]), _MON[seg[2:5]], int(seg[:2]))
    except (KeyError, ValueError):
        return None
    return None


def event_ticker_for(series: str, d: date) -> str:
    if series in LEGACY_D1_SERIES:
        e = d + timedelta(days=1)
        return f"{series}-{e.year % 100:02d}{_MON_NAMES[e.month]}{e.day:02d}"
    return f"{series}-{d.day:02d}{_MON_NAMES[d.month]}{d.year % 100:02d}"


def strike_of(ticker: str) -> Optional[float]:
    """'KXANTHVREQ-28SEP26-T5P5' -> 5.5, '...-T21' -> 21.0,
    'KXOPENSOURCESHARE-26SEP29-T67.5' -> 67.5."""
    m = _STRIKE_RE.match(ticker.rsplit("-", 1)[-1])
    if not m:
        return None
    return float(f"{m.group(1)}.{m.group(2) or 0}")


def yes_threshold(k: float) -> float:
    """YES iff round1(X) > K (half up)  <=>  X >= g - 0.05, g = the first
    0.1 step above K."""
    g = math.floor(k * 10 + 1e-9) / 10.0 + 0.1
    return g - 0.05


def fetch_labs(now: Optional[datetime] = None, timeout: float = 30,
               days_back: Optional[int] = None) -> Dict[Tuple[str, str], Dict[str, float]]:
    """(lab, metric) -> {date: share_percent} from `days_back` days ago
    (default the longer of HISTORY_DAYS and SEASON_DAYS, +10) through today,
    the RUNNING day. The plain export URL is cached 24 h, so each read uses a
    distinct documented `to` date (the API clamps it to today) for a fresh
    copy: one per MINUTE of the UTC day since 2026-11-24 (one per 5 minutes
    before, when the IMM read every 300 s -- a faster read inside the same
    slot got the cached copy)."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    back = max(HISTORY_DAYS, SEASON_DAYS) + 10 if days_back is None else days_back
    slot = now.hour * 60 + now.minute
    r = requests.get(EXPORT, params={
        "dataset": "labs", "modality": "all",
        "from": (today - timedelta(days=back)).isoformat(),
        "to": (today + timedelta(days=2000 + slot)).isoformat()},
        headers=UA, timeout=timeout)
    r.raise_for_status()
    tab: Dict[Tuple[str, str], Dict[str, float]] = {}
    for x in (r.json() or {}).get("rows") or []:
        if x.get("metric") in ("spend", "requests", "tokens"):
            try:
                tab.setdefault((x["name"], x["metric"]), {})[x["date"]] = float(x["share_percent"])
            except (KeyError, TypeError, ValueError):
                continue
    if not tab:
        raise RuntimeError("Vercel export returned no lab rows")
    return tab


def fetch_weight_class(now: Optional[datetime] = None, timeout: float = 30,
                       days_back: Optional[int] = None,
                       metric: str = "tokens") -> Dict[str, float]:
    """{date: Open Weights % of `metric` (tokens; cost = spend; requests)}
    from Vercel's weight-class chart over fetch_labs' window, today's
    RUNNING day included (served max-age=0, so no cache-busting `to` is
    needed)."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    back = max(HISTORY_DAYS, SEASON_DAYS) + 10 if days_back is None else days_back
    r = requests.get(WEIGHT_CLASS_URL, params={
        "groupBy": "weightClass", "from": (today - timedelta(days=back)).isoformat(),
        "to": today.isoformat()}, headers=UA, timeout=timeout)
    r.raise_for_status()
    body = r.json()
    out: Dict[str, float] = {}
    for x in (body.get("data") if isinstance(body, dict) else body) or []:
        if not isinstance(x, dict) or x.get("metric") != metric:
            continue
        try:
            v = {str(k): float(s) for k, s in x["chef_values"]}
            out[str(x["day"])[:10]] = 100.0 * v["Open Weights"] / (
                v["Open Weights"] + v["Closed Weights"])
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
    if not out:
        raise RuntimeError(f"Vercel weight-class chart returned no {metric} rows")
    return out


# "chart_fresh": metric -> (UTC day, epoch, its last fresh yesterday + today
# read), reused for CHART_REFRESH_SECS; emptied by each history read
_hist: dict = {"day": None, "at": 0.0, "tab": None, "chart": None, "chart_fresh": {}}


def fetch_table(now: Optional[datetime] = None, timeout: float = 30
                ) -> Dict[Tuple[str, str], Dict[str, float]]:
    """The history (re-read at each new UTC day and every
    HISTORY_REFRESH_SECS) with today's block replaced by a fresh
    yesterday + today read; the weight-class chart under CHART_KEY."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    if _hist["tab"] is None or _hist["day"] != today \
            or time.time() - _hist["at"] > HISTORY_REFRESH_SECS:
        tab = fetch_labs(now, timeout)
        _hist.update(tab=tab, day=today, at=time.time(), chart=None, chart_fresh={})
        out = {k: dict(v) for k, v in tab.items()}
    else:
        fresh = fetch_labs(now, timeout, days_back=1)
        t_iso = today.isoformat()
        out = {k: {d: x for d, x in v.items() if d != t_iso} for k, v in _hist["tab"].items()}
        for k, v in fresh.items():
            out.setdefault(k, {}).update(v)
    _add_chart(out, now, timeout)
    return out


def chart_key(metric: str) -> Tuple[str, str]:
    """fetch_table's key of the chart's `metric` (CHART_KEY = tokens)."""
    return (CHART_KEY[0], metric)


def _chart_read(now: datetime, timeout: float, days_back: Optional[int],
                metric: str) -> Dict[str, float]:
    if metric == "tokens":
        return fetch_weight_class(now, timeout, days_back=days_back)
    return fetch_weight_class(now, timeout, days_back=days_back, metric=metric)


def _add_chart(out: dict, now: datetime, timeout: float) -> None:
    """The weight-class chart into `out` under chart_key(metric), for every
    metric an open-weights series reads: its full window once per history
    read, then a fresh yesterday + today over it -- re-read at most every
    CHART_REFRESH_SECS, the last one standing in between. A failed read
    leaves that metric's key out, so its series fall back to the lab sum for
    that refresh (never a chart history beside a lab-sum running day)."""
    if OPEN_SOURCE != "chart":
        _chart_state["source"] = "labs"
        _chart_state["by_metric"] = {}
        return
    if not isinstance(_hist.get("chart"), dict) or not all(
            isinstance(v, dict) for v in _hist["chart"].values()):
        _hist["chart"] = {}
    by_metric = {}
    for metric in sorted(set(OPEN_SPECS.values())):
        try:
            if metric not in _hist["chart"]:
                _hist["chart"][metric] = _chart_read(now, timeout, None, metric)
                chart = dict(_hist["chart"][metric])
            else:
                t_iso = now.date().isoformat()
                if not isinstance(_hist.get("chart_fresh"), dict):
                    _hist["chart_fresh"] = {}
                fresh = _hist["chart_fresh"].get(metric)
                if fresh is None or fresh[0] != t_iso \
                        or time.time() - fresh[1] >= CHART_REFRESH_SECS:
                    fresh = (t_iso, time.time(), _chart_read(now, timeout, 1, metric))
                    _hist["chart_fresh"][metric] = fresh
                chart = {d: v for d, v in _hist["chart"][metric].items() if d != t_iso}
                chart.update(fresh[2])
        except Exception as e:                    # noqa: BLE001 - the lab sum stands in
            by_metric[metric] = f"labs (chart unreadable: {type(e).__name__})"
            continue
        out[chart_key(metric)] = chart
        by_metric[metric] = "chart"
    _chart_state["by_metric"] = by_metric
    _chart_state["source"] = by_metric.get("tokens", "labs")


def lab_key(tab, series: str) -> Optional[Tuple[str, str]]:
    """The export row a lab series reads: its (lab, metric), else the one
    export lab whose name extends or is extended by the series' lab (a
    title's "Mistral" for the export's "mistralai"), else None."""
    lab, met = LAB_SERIES[series]
    if (lab, met) in tab:
        return (lab, met)
    hits = {k for k in tab if isinstance(k, tuple) and len(k) == 2 and k[1] == met
            and k[0] != CHART_KEY[0] and (k[0].startswith(lab) or lab.startswith(k[0]))}
    return hits.pop() if len(hits) == 1 else None


def series_values(tab, series: str, dates: List[str]) -> Dict[str, float]:
    if series in LAB_SERIES:
        v = tab.get(lab_key(tab, series) or LAB_SERIES[series], {})
        return {d: v.get(d, 0.0) for d in dates}
    metric = OPEN_SPECS.get(series, "tokens")
    if open_source_of(tab, dates, metric) == "chart":
        return {d: tab[chart_key(metric)][d] for d in dates}
    lab_met = LAB_METRIC_OF[metric]
    return {d: sum(tab.get((lab, lab_met), {}).get(d, 0.0) for lab in OPEN_WEIGHT_LABS)
            for d in dates}


def series_has_data(tab, series: str) -> bool:
    """A lab series whose export row exists (an open series always has its
    lab sum)."""
    return series not in LAB_SERIES or lab_key(tab, series) is not None


def open_source_of(tab, dates: List[str], metric: str = "tokens") -> str:
    """What series_values reads for an open series of the chart's `metric`
    on `dates`: "chart" when the chart has every one of them, else the lab
    sum and why."""
    chart = tab.get(chart_key(metric))
    if chart:
        miss = sum(1 for d in dates if d not in chart)
        return "chart" if not miss else f"labs (the chart lacks {miss} of the days)"
    src = (_chart_state.get("by_metric") or {}).get(metric) or (
        _chart_state["source"] if metric == "tokens" else "labs")
    return src if src.startswith("labs (") else "labs"


def block_usable(rows: int, ref_rows: int) -> bool:
    """A day's running block is usable: >= RUN_MIN_ROWS rows and >=
    RUN_MIN_ROWS_FRAC of the reference (yesterday's) block."""
    return rows >= max(RUN_MIN_ROWS, RUN_MIN_ROWS_FRAC * ref_rows)


def block_series(block: dict) -> Dict[str, float]:
    """A logger block {"lab|metric": share} -> {series: value}."""
    out = {s: float(block.get(f"{lab}|{met}") or 0.0)
           for s, (lab, met) in LAB_SERIES.items()}
    for s, metric in OPEN_SPECS.items():
        out[s] = sum(float(block.get(f"{lab}|{LAB_METRIC_OF[metric]}") or 0.0)
                     for lab in OPEN_WEIGHT_LABS)
    return out


# ---------------------------------------------------------------------------
# running-to-final calibration from the vercel-logger's export files
# (data/export_YYYY-MM-DD.jsonl[.gz], one per UTC day, a pass every 2 min:
# {"t": iso, "labs": {date: {"lab|metric": share}}} for yesterday + today)

_parsed_files: Dict[tuple, dict] = {}


def _day_file(dir_: str, d: date) -> Optional[str]:
    for ext in (".jsonl", ".jsonl.gz"):    # mid-gzip, the plain file is whole
        p = os.path.join(dir_, f"export_{d.isoformat()}{ext}")
        if os.path.exists(p):
            return p
    return None


def parse_logger_day(path: str, day: date, want_run: bool = True) -> dict:
    """One logger file (the passes during `day`) -> {"run": [(minute of day,
    {series: running value})] over the passes whose `day` block is usable,
    "prev_final": {series: value of day-1} from the last pass between
    FINAL_FROM_MIN and FINAL_TO_MIN, or None}."""
    d_iso, p_iso = day.isoformat(), (day - timedelta(days=1)).isoformat()
    run: List[Tuple[float, Dict[str, float]]] = []
    prev = None
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            # '{"t":"2026-09-29T00:00:23+00:00",...' -> skip unparsed lines
            # outside the final window when the running path is not wanted
            if not want_run and line.startswith('{"t":"'):
                try:
                    m0 = int(line[17:19]) * 60 + int(line[20:22])
                except ValueError:
                    m0 = None
                if m0 is not None and not FINAL_FROM_MIN <= m0 <= FINAL_TO_MIN:
                    continue
            try:
                rec = json.loads(line)
                t = datetime.fromisoformat(str(rec["t"]).replace("Z", "+00:00"))
            except (ValueError, KeyError, TypeError):
                continue
            if t.astimezone(timezone.utc).date() != day:
                continue
            t = t.astimezone(timezone.utc)
            mod = t.hour * 60 + t.minute + t.second / 60.0
            labs = rec.get("labs") or {}
            cur, pb = labs.get(d_iso), labs.get(p_iso)
            if want_run and cur and block_usable(len(cur), len(pb or cur)):
                run.append((mod, block_series(cur)))
            if pb and FINAL_FROM_MIN <= mod <= FINAL_TO_MIN:
                prev = block_series(pb)
    return {"run": run, "prev_final": prev}


def _parsed(path: str, day: date, want_run: bool) -> dict:
    key = (path, want_run, _registry["version"])
    mtime = os.path.getmtime(path)
    hit = _parsed_files.get(key)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    out = parse_logger_day(path, day, want_run)
    _parsed_files[key] = (mtime, out)
    return out


def load_calibration(today: date, dir_: Optional[str] = None) -> Dict[str, dict]:
    """day -> {"final": {series: v}, "run": [(minute, {series: v})]} for the
    newest RUN_CALIB_DAYS complete logged days within RUN_CALIB_MAX_AGE days
    (a day needs its own file and the next day's settled read)."""
    dir_ = dir_ or INTRADAY_DIR
    out: Dict[str, dict] = {}
    if not os.path.isdir(dir_):
        return out
    for back in range(1, RUN_CALIB_MAX_AGE + 1):
        if len(out) >= RUN_CALIB_DAYS:
            break
        j = today - timedelta(days=back)
        nxt = j + timedelta(days=1)
        run_f, fin_f = _day_file(dir_, j), _day_file(dir_, nxt)
        if not run_f or not fin_f:
            continue
        try:
            run = _parsed(run_f, j, True)["run"]
            fin = _parsed(fin_f, nxt, nxt != today)["prev_final"]
        except (OSError, EOFError, ValueError):
            continue        # a file mid-rotation: the next refresh retries
        if run and fin:
            out[j.isoformat()] = {"final": fin, "run": run}
    return out


def delta_samples(calib: Dict[str, dict], series: str, tau: float) -> List[float]:
    """final - running for `series` at the logged pass nearest `tau`
    (minutes since 00:00Z, within RUN_TAU_TOL_MIN), one per calibration day."""
    out = []
    for _day, c in sorted(calib.items()):
        fin = c["final"].get(series)
        best = None
        for m, vals in c["run"]:
            if abs(m - tau) <= RUN_TAU_TOL_MIN and \
                    (best is None or abs(m - tau) < abs(best[0] - tau)):
                best = (m, vals)
        if fin is None or best is None or series not in best[1]:
            continue
        out.append(fin - best[1][series])
    return out


# ---------------------------------------------------------------------------
# the fair

def change_sample(x: Dict[str, float], last: date, h: int) -> List[float]:
    """The empirical h-day changes x_d - x_{d-h}, d over the HISTORY_DAYS
    days ending at `last`."""
    out = []
    for i in range(HISTORY_DAYS):
        de = last - timedelta(days=i)
        ds = de - timedelta(days=h)
        if de.isoformat() in x and ds.isoformat() in x:
            out.append(x[de.isoformat()] - x[ds.isoformat()])
    return out


def _space(series: Optional[str]):
    """(f, finv) of the space a series' changes are modelled in: sqrt(share)
    for SQRT_SERIES, log(share) for LOG_SERIES, the share itself otherwise."""
    if series in SQRT_SERIES:
        return (lambda v: math.sqrt(max(v, 0.0))), (lambda u: max(u, 0.0) ** 2)
    if series in LOG_SERIES:
        return (lambda v: math.log(max(v, LOG_FLOOR))), math.exp
    return (lambda v: v), (lambda u: u)


def _space_name(series: Optional[str]) -> str:
    if series in SQRT_SERIES:
        return "sqrt"
    return "log" if series in LOG_SERIES else "level"


def dow_profile(z: Dict[str, float], last: date) -> Dict[int, float]:
    """Weekday effect {0 = Mon .. 6: shift} of a daily series: each day's
    deviation from its centred 7-day mean over the SEASON_DAYS ending at
    `last` (days whose whole window is in), averaged by weekday, centred to
    mean 0. All zeros unless every weekday has a day."""
    rel: Dict[int, List[float]] = {}
    for i in range(3, SEASON_DAYS - 3):
        d = last - timedelta(days=i)
        win = [z.get((d + timedelta(days=j)).isoformat()) for j in range(-3, 4)]
        if any(v is None for v in win):
            continue
        rel.setdefault(d.weekday(), []).append(win[3] - statistics.fmean(win))
    if len(rel) < 7:
        return {i: 0.0 for i in range(7)}
    m = statistics.fmean(statistics.fmean(v) for v in rel.values())
    return {i: statistics.fmean(v) - m for i, v in rel.items()}


def _trailing(y: Dict[str, float], day: date) -> Optional[float]:
    """Mean of y over the MR_TRAIL_DAYS days before `day`, None with a gap."""
    vals = [y.get((day - timedelta(days=j)).isoformat())
            for j in range(1, MR_TRAIL_DAYS + 1)]
    if any(v is None for v in vals):
        return None
    return statistics.fmean(vals)


def change_model(x: Dict[str, float], last: date, h: int,
                 series: Optional[str] = None) -> Optional[dict]:
    """The h-day changes over the HISTORY_DAYS ending at `last`, in the
    series' model space (_space) less its weekday effect (DOW_SERIES); for
    MR_SERIES the residuals of their regression on the start day's deviation
    from its trailing MR_TRAIL_DAYS mean (slope clipped to [-1, 0]). None
    below MIN_SAMPLE pairs. A plain series gives change_sample's changes."""
    f, finv = _space(series)
    z = {d: f(v) for d, v in x.items()}
    prof = dow_profile(z, last) if series in DOW_SERIES else {i: 0.0 for i in range(7)}
    y = {d: v - prof[date.fromisoformat(d).weekday()] for d, v in z.items()}
    mr = series in MR_SERIES
    ch: List[float] = []
    dev: List[float] = []
    for i in range(HISTORY_DAYS):
        de = last - timedelta(days=i)
        ds = de - timedelta(days=h)
        a, b = y.get(de.isoformat()), y.get(ds.isoformat())
        if a is None or b is None:
            continue
        if mr:
            tr = _trailing(y, ds)
            if tr is None:
                continue
            dev.append(b - tr)
        ch.append(a - b)
    if len(ch) < MIN_SAMPLE:
        return None
    slope = 0.0
    if mr:
        mx, my = statistics.fmean(dev), statistics.fmean(ch)
        vx = sum((u - mx) ** 2 for u in dev)
        if vx > 0:
            slope = sum((u - mx) * (v - my) for u, v in zip(dev, ch)) / vx
        slope = min(0.0, max(-1.0, slope))
        ch = [v - slope * u for u, v in zip(dev, ch)]
    return {"f": f, "finv": finv, "prof": prof, "y": y, "mr": mr,
            "slope": slope, "changes": ch}


def _centre(m: dict, anchor_day: date, y_anchor: float, d: date) -> float:
    """Model-space centre of X_D from the anchor's de-seasonalised value: plus
    D's weekday effect, plus slope x the anchor's deviation from its trailing
    mean (MR series)."""
    c = y_anchor + m["prof"][d.weekday()]
    if m["mr"]:
        tr = _trailing(m["y"], anchor_day)
        if tr is not None:
            c += m["slope"] * (y_anchor - tr)
    return c


def _adj(m: dict, series: Optional[str], anchor_day: date, d: date) -> dict:
    """What the 10/05 terms did to an entry, for the file (series with any)."""
    if series not in DOW_SERIES and not m["mr"] and _space_name(series) == "level":
        return {}
    return {"adj": {"space": _space_name(series),
                    "dow": round(m["prof"][d.weekday()]
                                 - m["prof"][anchor_day.weekday()], 4),
                    "mr_slope": round(m["slope"], 4)}}


def fair_entry(x: Dict[str, float], d: date, last: date, widen: float,
               series: Optional[str] = None) -> Optional[dict]:
    """COMPLETE anchor: X_L and the widened h-day error sample (X_D - X_L)
    for measured day d, with L the latest complete day (h = d - L >= 1)."""
    h = (d - last).days
    if h < 1 or last.isoformat() not in x:
        return None
    m = change_model(x, last, h, series)
    if m is None:
        return None
    ch, finv, x_l = m["changes"], m["finv"], x[last.isoformat()]
    med = statistics.median(ch)
    c = _centre(m, last, m["y"][last.isoformat()], d)
    wide = sorted(round(finv(c + med + widen * (e - med)) - x_l, 4) for e in ch)
    return dict({"x_l": round(x_l, 4), "h": h, "n": len(wide), "errs": wide},
                **_adj(m, series, last, d))


def run_entry(x: Dict[str, float], run_val: float, deltas: List[float], d: date,
              today: date, widen: float, series: Optional[str] = None) -> Optional[dict]:
    """RUNNING anchor: R_T(tau) and the sample X_D - R_T over every pairing of
    delta (widened about its mean by RUN_WIDEN; R_T + delta = the day's
    final) with e_k (k = d - today, widened about its median by `widen`)."""
    k = (d - today).days
    if k < 1 or len(deltas) < RUN_MIN_DAYS:
        return None
    m = change_model(x, today - timedelta(days=1), k, series)
    if m is None:
        return None
    ch, f, finv = m["changes"], m["f"], m["finv"]
    med, mu = statistics.median(ch), statistics.fmean(deltas)
    cw = [med + widen * (e - med) for e in ch]
    dw = [mu + RUN_WIDEN * (v - mu) for v in deltas]
    shift_t = m["prof"][today.weekday()]
    errs = []
    for b in dw:
        c = _centre(m, today, f(run_val + b) - shift_t, d)
        errs.extend(round(finv(c + a) - run_val, 4) for a in cw)
    errs.sort()
    return dict({"x_l": round(run_val, 4), "h": k, "n": len(errs), "errs": errs,
                 "delta_mean": round(mu, 4), "calib_days": len(deltas)},
                **_adj(m, series, today, d))


def p_yes(entry: dict, k: float) -> float:
    """P(round1(X_D) > K) from an entry's anchor + error sample, in [0.01, 0.99]."""
    thr = yes_threshold(k)
    errs = entry["errs"]
    hit = sum(1 for e in errs if entry["x_l"] + e >= thr - 1e-9)
    return min(max(hit / len(errs), 0.01), 0.99)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def spec_of(series_obj: dict) -> Optional[tuple]:
    """A Kalshi series object -> ("lab", lab, metric) / ("open", chart metric)
    when a settlement source is a Vercel AI Gateway leaderboard it can price,
    else None."""
    if not isinstance(series_obj, dict):
        return None
    urls = [str((src or {}).get("url") or "")
            for src in series_obj.get("settlement_sources") or []
            if isinstance(src, dict)]
    urls = [u for u in urls if LEADERBOARD_URL in u.lower()]
    if not urls:
        return None
    url, title = urls[0].lower(), str(series_obj.get("title") or "")
    if "/leaderboards/labs" in url:
        m = _LAB_TITLE_RE.match(title)
        if not m or not _norm(m.group(1)):
            return None
        return ("lab", _norm(m.group(1)), m.group(2).lower())
    if "group=weights" in url or "weights=open" in url:
        metric = _OPEN_ANCHOR_METRIC.get(url.split("#", 1)[1] if "#" in url else "")
        if metric is None:
            t = title.lower()
            metric = ("cost" if "spend" in t else "requests" if "request" in t
                      else "tokens" if "token" in t or "market share" in t else None)
        return ("open", metric) if metric else None
    return None


def discover(get_json, categories=("Science and Technology",)) -> Dict[str, tuple]:
    """{series: spec} over Kalshi's series list in `categories`
    (get_json(path, params) -> the response body); raises on a failed read."""
    out: Dict[str, tuple] = {}
    for cat in categories:
        cursor = None
        for _ in range(50):
            params = {"category": cat}
            if cursor:
                params["cursor"] = cursor
            body = get_json("/series", params) or {}
            for so in body.get("series") or []:
                sp = spec_of(so)
                if sp and so.get("ticker"):
                    out[str(so["ticker"])] = sp
            cursor = body.get("cursor") or body.get("next_cursor")
            if not cursor:
                break
    return out


def register(specs: Dict[str, tuple]) -> List[str]:
    """Add discovered specs to the family (the base eight keep theirs);
    returns the series added."""
    global ALL_SERIES, DOW_SERIES
    new = []
    for s, sp in sorted((specs or {}).items()):
        if s in LAB_SERIES or s in OPEN_SPECS or not sp:
            continue
        if sp[0] == "lab" and len(sp) == 3 and sp[2] in ("spend", "requests", "tokens"):
            LAB_SERIES[s] = (str(sp[1]), str(sp[2]))
        elif sp[0] == "open" and len(sp) == 2 and sp[1] in CHART_METRICS:
            OPEN_SPECS[s] = str(sp[1])
        else:
            continue
        new.append(s)
    if new:
        ALL_SERIES = tuple(LAB_SERIES) + tuple(OPEN_SPECS)
        if DOW_ALL:
            DOW_SERIES = DOW_SERIES | frozenset(new)
        _registry["version"] += 1
    return new


def save_specs(path: str, specs: Dict[str, tuple], at: Optional[datetime] = None) -> None:
    data = {"at": (at or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
            "series": {s: list(sp) for s, sp in sorted(specs.items())}}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    replace_retry(tmp, path)


def load_specs(path: str) -> Dict[str, tuple]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f) or {}
    except (OSError, ValueError):
        return {}
    return {str(s): tuple(sp) for s, sp in (data.get("series") or {}).items()
            if isinstance(sp, list) and sp}


def write_fair_file(path: str, now: Optional[datetime] = None, tab=None,
                    calib: Optional[Dict[str, dict]] = None) -> Tuple[int, int, str]:
    """Write VERCEL_FAIR_FILE; returns (entries written, series without one,
    mode): "run", "complete", "fail:block" (today's running block not usable
    past RUN_START_MIN) or "fail:calib" (no series has RUN_MIN_DAYS
    calibration days). A fail mode writes no entries, so the gate stands
    every market aside once the previous file ages out."""
    now = now or datetime.now(timezone.utc)
    if tab is None:
        tab = fetch_table(now)
    today = now.date()
    last = today - timedelta(days=1)          # latest COMPLETE UTC day
    t_iso, l_iso = today.isoformat(), last.isoformat()
    labs = {k: v for k, v in tab.items() if k != CHART_KEY}     # the export's rows
    dates = sorted({d for v in labs.values() for d in v if d <= l_iso})
    tau = now.hour * 60 + now.minute + now.second / 60.0
    use_run = RUN_ANCHOR and tau >= RUN_START_MIN
    mode = "run" if use_run else "complete"
    n_today = sum(1 for v in labs.values() if t_iso in v)
    n_last = sum(1 for v in labs.values() if l_iso in v)
    deltas: Dict[str, List[float]] = {}
    if use_run:
        if not block_usable(n_today, n_last):
            mode = "fail:block"
        else:
            if calib is None:
                calib = load_calibration(today)
            deltas = {s: delta_samples(calib, s, tau) for s in ALL_SERIES}
            if not any(len(v) >= RUN_MIN_DAYS for v in deltas.values()):
                mode = "fail:calib"
    entries, missing = {}, 0
    want = dates + ([t_iso] if mode == "run" else [])    # one source per series
    for s in ALL_SERIES:
        xv = series_values(tab, s, want)
        x = {d: xv[d] for d in dates}
        if not series_has_data(tab, s):
            missing += 1
            continue
        widen = OPEN_WIDEN if s in OPEN_SPECS else LAB_WIDEN
        run_val = xv[t_iso] if mode == "run" else None
        got = 0
        for k in range(1, HORIZON_DAYS + 1):
            d = today + timedelta(days=k)
            if mode == "run":
                e = run_entry(x, run_val, deltas.get(s, []), d, today, widen, s)
                tag = {"anchor": "run", "last": f"{t_iso}@run", "tau_min": round(tau, 1)}
            elif mode == "complete":
                e = fair_entry(x, d, last, widen, s)
                tag = {"anchor": "complete", "last": l_iso}
            else:
                e = None
            if e is None:
                continue
            entries[event_ticker_for(s, d)] = dict(
                e, **tag, series=s, d=d.isoformat(),
                fetched_at=now.isoformat(timespec="seconds"))
            got += 1
        missing += int(got == 0)
    data = {"at": now.isoformat(timespec="seconds"),
            "model": {"history_days": HISTORY_DAYS, "lab_widen": LAB_WIDEN,
                      "open_widen": OPEN_WIDEN, "horizon_days": HORIZON_DAYS,
                      "open_weight_labs": list(OPEN_WEIGHT_LABS),
                      "run_anchor": RUN_ANCHOR, "run_start_min": RUN_START_MIN,
                      "run_min_days": RUN_MIN_DAYS, "run_widen": RUN_WIDEN,
                      "run_calib_days": RUN_CALIB_DAYS,
                      "run_tau_tol_min": RUN_TAU_TOL_MIN,
                      "dow_series": sorted(DOW_SERIES), "season_days": SEASON_DAYS,
                      "mr_series": sorted(MR_SERIES), "mr_trail_days": MR_TRAIL_DAYS,
                      "sqrt_series": sorted(SQRT_SERIES),
                      "log_series": sorted(LOG_SERIES)},
            "anchor": {"mode": mode, "tau_min": round(tau, 1),
                       "open_source": open_source_of(tab, want),
                       "open_sources": {s: open_source_of(tab, want, m)
                                        for s, m in sorted(OPEN_SPECS.items())},
                       "series": {s: (list(LAB_SERIES[s]) if s in LAB_SERIES
                                      else ["open", OPEN_SPECS[s]])
                                  for s in ALL_SERIES},
                       "rows_today": n_today, "rows_last": n_last,
                       "calib_days": sorted(calib) if calib else [],
                       "delta_n": {s: len(v) for s, v in deltas.items()}},
            "entries": entries}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    replace_retry(tmp, path)
    return len(entries), missing, mode


if __name__ == "__main__":
    import sys
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = args[0] if args else "vercel_fair.json"
    print(write_fair_file(out))
    if "--explain" in sys.argv:
        with open(out, encoding="utf-8") as f:
            data = json.load(f)
        print(json.dumps(data["anchor"]))
        for ev, e in sorted(data["entries"].items()):
            mid = e["x_l"] + statistics.median(e["errs"])
            a = e.get("adj")
            print(f"{ev:28s} {e['anchor']:8s} x {e['x_l']:7.3f} h {e['h']} "
                  f"median X_D {mid:7.3f} n {e['n']}"
                  + (f" delta {e['delta_mean']:+.2f} ({e['calib_days']}d)"
                     if e["anchor"] == "run" else "")
                  + (f" [{a['space']} dow {a['dow']:+.2f} mr {a['mr_slope']:+.2f}]"
                     if a else ""))
