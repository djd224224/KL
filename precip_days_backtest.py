#!/usr/bin/env python3
"""Score precip_days_fair's OWN functions on archived data (Jack 2026-11-29:
"Build it, be rigorous so we don't underperform like monthly rain markets").

CLIMATOLOGY (default). Every past season T is replayed as the contract: the
window moved to T (season_bounds), its weekdays counted from T's own hourly
readings (the cache precip_days_fair.season_states writes), the payout from
the contract's range. At each as-of date -- the window's first day (before the
season), then the 1st of each month -- the fair is market_fair's: the weekdays
of T counted so far + the rest of the window from the CLIM_SEASONS seasons
BEFORE T (rest_counts), no forecast layer. Scored against T's payout:
squared error (the expectation's proper score; RMSE in cents), the absolute
error, the bias, and the count's error, per CLIM_SEASONS variant, against two
baselines (50c, and every season before T).

FORECAST CALIBRATION (--calibrate). Archived NBE runs (run-logs/precip-days/
nbe, one file a station and run) give each weekday a raw probability
(window_p_raw over its 9-5 window); the outcome is the weekday's state from
the hourly readings. A logistic recalibration a + b * logit(P_raw) is fit per
lead bucket, with a two-fold time split (runs before / after FOLD_SPLIT) for
out-of-sample Brier against the raw probability and the station's
climatological rate for that month. A bucket enters FORECAST_RECAL only where
the recalibration beats the climatology out of sample in both folds.

RESULTS 2026-11-29 (targets 2017-2025, every season from 2012 before each,
the 33 cities; `--targets 2017-2025 --variants 5,99`):
    as-of           Dec 1  Jan 1  Feb 1  Mar 1  Apr 1  May 1
    flat 50c        28.8c  28.8c  28.8c  28.8c  28.8c  28.8c
    all seasons     28.8c  27.2c  24.3c  21.2c  17.6c  12.3c   (with THE PRIOR)
    last 5 seasons  28.4c  27.0c  24.6c  21.8c  18.2c  12.6c
  without THE PRIOR all seasons ran 29.7c / 27.7c on Dec 1 / Jan 1. Bias by
  target season (Dec 1, fair - realized): 2017 +8.5c, 2018 -9.0c, 2019 -10.8c,
  2020 +21.1c, 2021 +11.1c, 2022 +0.2c, 2023 -4.1c, 2024 +14.6c, 2025 +27.3c.
  THAT 50c HAD LOOK-AHEAD: this season's ranges are centred on the 2012-2025
  climatology, so scoring them on 2017-2025 lets the benchmark see the target.

THE PRIOR WITHOUT LOOK-AHEAD (--prior, 2026-11-30; Jack: "yes rebuild it").
Each target season is replayed on a range of the city's width centred on the
mean count of the seasons before it ("trail"), and on this season's range
("kalshi", the 11/29 benchmark); model = no prior, ship = THE PRIOR on the
rest's level (k = 1 on trail by construction), old = the 11/29 payout blend:
    as-of           Dec 1  Jan 1  Feb 1  Mar 1  Apr 1  May 1
    trail  50c      29.0c  29.0c  29.0c  29.0c  29.0c  29.1c
    trail  model    28.9c  26.9c  23.6c  20.8c  17.4c  12.0c   (= ship)
    trail  old      29.0c  27.0c  23.6c  20.8c  17.4c  12.0c
    kalshi 50c      28.9c  28.9c  28.9c  28.9c  28.9c  28.9c
    kalshi model    29.7c  27.7c  24.3c  21.2c  17.6c  12.3c
    kalshi ship     28.7c  27.2c  24.3c  21.2c  17.6c  12.3c
    kalshi old      28.8c  27.2c  24.3c  21.2c  17.6c  12.3c
  On Dec 1 the trail model beat the trail 50c in 5 of 9 seasons. The season
  count's RMSE: trailing climatology 4.6 weekdays, this season's middles
  (look-ahead) 4.7, the model 4.6 on Dec 1 -> 1.9 on May 1.
  What the 11/29 blend (w 0.5 on Dec 1) did to the parts that know this
  season: the forecast days moved halfway to the monthly climatology scored
  worse out of sample in 15 of 16 lead x fold cells (e.g. < 24h 0.050 ->
  0.070, < 132h 0.073 -> 0.079; the exception < 168h fold B 0.072 -> 0.071);
  the El Nino tilt at quarter strength 24.5c -> 23.7c against 23.4c at half
  (hourly truth 2015 27.0c vs 26.9c, 2023 20.2c vs 20.4c).

FORECAST CALIBRATION (--calibrate, 2026-11-29: 1,980 archived runs, 7,126
station-weekdays): every lead bucket to 132h beat the monthly climatology out
of sample in both folds (Brier 0.036-0.073 vs 0.068-0.128); the fit is
precip_days_fair.FORECAST_RECAL. 2026-11-30 (Jack: "Yes extend it to 11"),
the same runs read 11 days ahead (CALIB_DAYS_AHEAD; 14,796 station-weekdays):
the three longer buckets beat it too, by less --
    < 168h  0.085 / 0.072  vs 0.111 / 0.080
    < 216h  0.089 / 0.065  vs 0.101 / 0.075
    < 270h  0.097 / 0.065  vs 0.103 / 0.071
and the five shorter rows refit to the same coefficients.

THE EL NINO TILT (--enso; strong El Nino seasons left out one at a time,
before the season): every season since 1980 24.5c -> 23.4c tilted at half
strength (never worse by season), 23.9c at full (worse in 1991 and 2023); on
the hourly truth 2015 27.4 -> 26.9c, 2023 20.5 -> 20.4c at half.

Standalone:  python precip_days_backtest.py [--calibrate | --enso | --prior] [--targets 2017-2025] [--variants 5,99]
"""

import argparse
import glob
import json
import math
import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import precip_days_fair as pdf

NBE_DIR = os.path.join(os.path.dirname(pdf.HIST_DIR), "nbe")
LEAD_BUCKETS = (24.0, 48.0, 72.0, 96.0, 132.0, 168.0, 216.0, 270.0)
CALIB_DAYS_AHEAD = 12      # weekdays 0 .. 11 days past a run: the NBE reaches ~11 days
FOLD_SPLIT = datetime(2026, 2, 1, tzinfo=timezone.utc)


def load_specs(get_json=None) -> Dict[str, dict]:
    """The contract's open markets, parsed (the writer's own read; signed
    through kalshi_reads when it imports: the public route throttles)."""
    if get_json is None:
        try:
            from kalshi_reads import kalshi_get as get_json
        except Exception:
            get_json = None
    out = {}
    for s in pdf.SERIES:
        for m in pdf._open_markets(get_json, s):
            spec, why = pdf.parse_market(m)
            if spec is not None:
                out[m["ticker"]] = spec
    return out


def load_hist(spec: dict) -> Dict[int, Dict[str, Optional[int]]]:
    """Every cached season of the station from FIRST_SEASON, each settled by
    the station's daily history as the live writer settles it
    (resolve_states; station_daily reads ACIS only when its cache is
    missing)."""
    start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
    dh = pdf.station_daily(spec["station"], pdf.season_bounds(start, end, start.year - 1)[1])
    out = {}
    for season in range(pdf.FIRST_SEASON, start.year):
        p = pdf.hist_path(spec["iem"], season, spec["h0"], spec["h1"], start, end)
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                st = json.load(f)["states"]
            out[season] = pdf.resolve_states(st, dh, spec["thr"]) if dh else st
    return out


def as_of_dates(s0: date, s1: date) -> List[date]:
    out = [s0]
    y, m = s0.year, s0.month
    while True:
        m += 1
        if m > 12:
            y, m = y + 1, 1
        d = date(y, m, 1)
        if d > s1:
            return out
        out.append(d)


def season_truth(spec_t: dict, states: Dict[str, Optional[int]]) -> Optional[float]:
    a, b = date.fromisoformat(spec_t["start"]), date.fromisoformat(spec_t["end"])
    q, n, u = pdf.count_window(states, a, b)
    if u > pdf.MAX_UNCERTAIN_DAYS or n == 0:
        return None
    return q + u * (q / max(n - u, 1))


def observed_to(spec_t: dict, states: Dict[str, Optional[int]], asof: date) -> dict:
    a = date.fromisoformat(spec_t["start"])
    if asof <= a:
        return {"counted": 0, "uncertain": 0, "next": pdf.weekdays(a, date.fromisoformat(spec_t["end"]))[0].isoformat()}
    q, n, u = pdf.count_window(states, a, asof - timedelta(days=1))
    nxt = [d for d in pdf.weekdays(asof, date.fromisoformat(spec_t["end"]))]
    return {"counted": q, "uncertain": u, "next": nxt[0].isoformat() if nxt else None,
            "through": (asof - timedelta(days=1)).isoformat()}


def climatology(specs: Dict[str, dict], variants=(3, 5, 8, 10, 99),
                targets=range(2017, 2026), min_all: int = 5) -> dict:
    """K = a variant scores only a target with K complete seasons before it
    (99: every season before it, at least `min_all`)."""
    res: Dict[str, Dict[int, list]] = {}
    for t, spec in sorted(specs.items()):
        hist = load_hist(spec)
        for T in targets:
            if T not in hist:
                continue
            s0, s1 = pdf.season_bounds(date.fromisoformat(spec["start"]),
                                       date.fromisoformat(spec["end"]), T)
            spec_t = dict(spec, start=s0.isoformat(), end=s1.isoformat())
            truth_n = season_truth(spec_t, hist[T])
            if truth_n is None:
                continue
            truth = pdf.payout(spec_t, truth_n)
            prior = {s: v for s, v in hist.items() if s < T}
            for k, asof in enumerate(as_of_dates(s0, s1)):
                obs = observed_to(spec_t, hist[T], asof)
                for K in variants:
                    usable = [s_ for s_ in prior
                              if pdf.count_window(prior[s_], *pdf.season_bounds(
                                  date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"]), s_))[2]
                              <= pdf.MAX_UNCERTAIN_DAYS]
                    if (K == 99 and len(usable) < min_all) or (K != 99 and len(usable) < K):
                        continue
                    row, why = pdf.market_fair(
                        spec_t, prior, obs, None, [],
                        datetime(asof.year, asof.month, asof.day, tzinfo=timezone.utc),
                        seasons=K, require_nbe=False, min_seasons=min(K, min_all))
                    if row is None:
                        continue
                    res.setdefault(f"K{K}", {}).setdefault(k, []).append(
                        (row["p"], truth, row["mean_n"], truth_n, t, T))
                res.setdefault("half", {}).setdefault(k, []).append((0.5, truth, 0, truth_n, t, T))
    return res


def summarize(res: dict, order: Optional[List[str]] = None, scale: float = 100.0,
              unit: str = "c") -> str:
    lines = []
    keys = order or sorted(res, key=lambda s: (s != "half", int(s[1:]) if s != "half" else 0))
    asofs = sorted({k for v in res.values() for k in v})
    width = max(7, max(len(v) for v in keys))
    lines.append(f"{'variant':{width}s}  " + "  ".join(f"asof{k}:RMSE/bias(n)" for k in asofs))
    for v in keys:
        cells = []
        for k in asofs:
            xs = res.get(v, {}).get(k, [])
            if not xs:
                cells.append("        -        ")
                continue
            rmse = math.sqrt(sum((p - y) ** 2 for p, y, *_ in xs) / len(xs)) * scale
            bias = sum(p - y for p, y, *_ in xs) / len(xs) * scale
            cells.append(f"{rmse:5.1f}{unit}/{bias:+5.1f}{unit}({len(xs)})")
        lines.append(f"{v:{width}s}  " + "  ".join(cells))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# THE PRIOR without look-ahead (--prior)
PRIOR_ORDER = ["trail:half", "trail:model", "trail:ship", "trail:old",
               "kalshi:half", "kalshi:model", "kalshi:ship", "kalshi:old"]
COUNT_ORDER = ["n:trail", "n:kalshi", "n:model"]


def prior_scores(specs: Dict[str, dict], targets=range(2017, 2026),
                 min_all: int = 5) -> Tuple[dict, dict]:
    """(payout rows, count rows). Each target season T is replayed on two
    ranges of the city's width:
      trail  -- centred on the mean whole-window count of every season before
                T (what a range-setter knew then: no look-ahead);
      kalshi -- this season's range (centred on 2012-2025, so its middle knows
                T: the 11/29 benchmark).
    On each, at every as-of date: 'model' (market_fair's p_model, no prior),
    'ship' (market_fair's p: THE PRIOR on the rest's level), 'old' (the 11/29
    blend, w x model + (1 - w) x 50c) and 'half' (a flat 50c), against T's
    payout on that range. The count rows score weekdays: the trail centre,
    this season's middle, and the model's mean on the trail range (its
    prior_k is 1 there by construction)."""
    res: Dict[str, Dict[int, list]] = {}
    cnt: Dict[str, Dict[int, list]] = {}
    for t, spec in sorted(specs.items()):
        hist = load_hist(spec)
        width = spec["cap"] - spec["floor"]
        for T in targets:
            if T not in hist:
                continue
            s0, s1 = pdf.season_bounds(date.fromisoformat(spec["start"]),
                                       date.fromisoformat(spec["end"]), T)
            spec_t = dict(spec, start=s0.isoformat(), end=s1.isoformat())
            truth_n = season_truth(spec_t, hist[T])
            if truth_n is None:
                continue
            prior = {s: v for s, v in hist.items() if s < T}
            full = pdf.rest_counts(spec_t, prior, s0, 99)
            if len(full) < min_all:
                continue
            centre = sum(r for _s, r in full) / len(full)
            ranges = (("trail", dict(spec_t, floor=centre - width / 2.0, cap=centre + width / 2.0)),
                      ("kalshi", spec_t))
            for k, asof in enumerate(as_of_dates(s0, s1)):
                obs = observed_to(spec_t, hist[T], asof)
                now = datetime(asof.year, asof.month, asof.day, tzinfo=timezone.utc)
                for lab, sp in ranges:
                    row, why = pdf.market_fair(sp, prior, obs, None, [], now, seasons=99,
                                               require_nbe=False, min_seasons=min_all)
                    if row is None:
                        continue
                    y = pdf.payout(sp, truth_n)
                    w = row["prior_w"]
                    for v, p in (("model", row["p_model"]), ("ship", row["p"]),
                                 ("old", w * row["p_model"] + (1.0 - w) * 0.5), ("half", 0.5)):
                        res.setdefault(f"{lab}:{v}", {}).setdefault(k, []).append((p, y, t, T))
                    if lab == "trail":
                        for v, n in (("n:trail", centre), ("n:kalshi", (spec["floor"] + spec["cap"]) / 2.0),
                                     ("n:model", row["mean_n"])):
                            cnt.setdefault(v, {}).setdefault(k, []).append((n, truth_n, t, T))
    return res, cnt


def by_season(res: dict, a: str, b: str, k: int = 0) -> str:
    """Per target season at as-of `k`: RMSE of `a` and `b` over the cities."""
    seasons = sorted({x[3] for x in res.get(a, {}).get(k, [])})
    out, wins = [], 0
    for T in seasons:
        ra = [(p - y) ** 2 for p, y, _t, s in res[a][k] if s == T]
        rb = [(p - y) ** 2 for p, y, _t, s in res[b][k] if s == T]
        ea, eb = math.sqrt(sum(ra) / len(ra)) * 100, math.sqrt(sum(rb) / len(rb)) * 100
        wins += ea < eb
        out.append(f"{T} {ea:4.1f}/{eb:4.1f}")
    return f"{a} vs {b}, as-of {k}: " + ", ".join(out) + f"  ({a} better in {wins} of {len(seasons)})"


def forecast_halved(samples: List[dict]) -> str:
    """What the 11/29 blend did to the forecast days on Dec 1 (w 0.5): each
    day's recalibrated probability moved halfway to the station's monthly
    climatological rate. Out of sample (the two folds), per shipped bucket."""
    lines = ["lead<h  n      Brier recal / halfway / clim   (fold A test, fold B test)"]
    lo = 0.0
    for hi, _a, _b in pdf.FORECAST_RECAL:
        s = [x for x in samples if lo <= x["lead"] < hi]
        cells = []
        for train, test in ((lambda x: x["run"] < FOLD_SPLIT, lambda x: x["run"] >= FOLD_SPLIT),
                            (lambda x: x["run"] >= FOLD_SPLIT, lambda x: x["run"] < FOLD_SPLIT)):
            tr = [x for x in s if train(x)]
            te = [x for x in s if test(x)]
            a, b = fit_logistic([pdf._logit(x["p_raw"]) for x in tr], [x["y"] for x in tr])
            pr = [1 / (1 + math.exp(-(a + b * pdf._logit(x["p_raw"])))) for x in te]
            ys = [x["y"] for x in te]
            ph = [0.5 * p + 0.5 * x["clim"] for p, x in zip(pr, te)]
            cells.append(f"{brier(pr, ys):.4f}/{brier(ph, ys):.4f}/{brier([x['clim'] for x in te], ys):.4f}")
        lines.append(f"{hi:5.0f}  {len(s):5d}  {cells[0]}  {cells[1]}")
        lo = hi
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# THE EL NINO TILT (--enso)
def enso(specs: Dict[str, dict]) -> str:
    """Leave one strong El Nino season out at a time, before the season, in
    payout space with each city's range: the climatology of every other season
    since DAILY_FIRST_SEASON vs that x enso_factor(exclude the held-out one),
    scored on the held-out season's proxy truth (its wet-weekday count x the
    city's proxy-to-hourly ratio k, fit on 2012-2025); then on the hourly
    truth for the El Nino seasons inside it."""
    by_station = {}
    for spec in specs.values():
        by_station.setdefault(spec["station"], spec)
    se = {"u": 0.0, "e": 0.0, "n": 0}
    per: Dict[int, list] = {}
    hourly: Dict[int, list] = {}
    for icao, spec in sorted(by_station.items()):
        start, end = date.fromisoformat(spec["start"]), date.fromisoformat(spec["end"])
        dl = pdf.station_daily(icao, pdf.season_bounds(start, end, start.year - 1)[1])
        if not dl:
            continue
        prox = {}
        for s_ in range(pdf.DAILY_FIRST_SEASON, start.year):
            a, b = pdf.season_bounds(start, end, s_)
            c = pdf._wet_weekdays(dl, a, b)
            if c is not None:
                prox[s_] = c
        hist = load_hist(spec)
        truth = {}
        for s_, st in hist.items():
            a, b = pdf.season_bounds(start, end, s_)
            tr = season_truth(dict(spec, start=a.isoformat(), end=b.isoformat()), st)
            if tr is not None:
                truth[s_] = tr
        both = [s_ for s_ in truth if s_ in prox]
        if len(both) < 8:
            continue
        k = sum(truth[s_] for s_ in both) / max(sum(prox[s_] for s_ in both), 1e-9)
        for E in pdf.ENSO_SEASONS:
            if E not in prox:
                continue
            t = pdf.enso_factor(spec, dl, start, exclude=(E,))
            if t is None:
                continue
            others = [k * v for s_, v in prox.items() if s_ != E]
            y = pdf.payout(spec, k * prox[E])
            fu = sum(pdf.payout(spec, c) for c in others) / len(others)
            fe = sum(pdf.payout(spec, c * t["factor"]) for c in others) / len(others)
            per.setdefault(E, []).append(((fu - y) ** 2, (fe - y) ** 2))
            if E in truth:
                hc = [truth[s_] for s_ in truth if s_ != E]
                yh = pdf.payout(spec, truth[E])
                hu = sum(pdf.payout(spec, c) for c in hc) / len(hc)
                he = sum(pdf.payout(spec, c * t["factor"]) for c in hc) / len(hc)
                hourly.setdefault(E, []).append(((hu - yh) ** 2, (he - yh) ** 2))
    lines = [f"El Nino seasons left out one at a time (ENSO_SHRINK {pdf.ENSO_SHRINK:g}), "
             f"pre-season RMSE, climatology -> tilted:"]
    tu = te = n = 0.0
    for E in sorted(per):
        xs = per[E]
        u = math.sqrt(sum(a for a, _ in xs) / len(xs)) * 100
        e = math.sqrt(sum(b for _, b in xs) / len(xs)) * 100
        tu += sum(a for a, _ in xs); te += sum(b for _, b in xs); n += len(xs)
        lines.append(f"  {E}: {u:4.1f}c -> {e:4.1f}c  ({len(xs)} cities, proxy truth)")
    lines.append(f"  all: {math.sqrt(tu / n) * 100:4.1f}c -> {math.sqrt(te / n) * 100:4.1f}c  (n={int(n)})")
    for E in sorted(hourly):
        xs = hourly[E]
        lines.append(f"  {E} hourly truth: {math.sqrt(sum(a for a, _ in xs) / len(xs)) * 100:4.1f}c -> "
                     f"{math.sqrt(sum(b for _, b in xs) / len(xs)) * 100:4.1f}c  ({len(xs)} cities)")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# FORECAST CALIBRATION
def calib_samples(specs: Dict[str, dict]) -> List[dict]:
    by_station = {}
    for spec in specs.values():
        by_station.setdefault(spec["station"], spec)
    out = []
    for icao, spec in sorted(by_station.items()):
        hist = load_hist(spec)
        start = date.fromisoformat(spec["start"])
        clim = {}
        for season, st in hist.items():
            if season < start.year - 16 or season >= start.year - 1:
                continue
            for d, v in st.items():
                if v is None:
                    continue
                mo = int(d[5:7])
                a = clim.setdefault(mo, [0, 0])
                a[0] += v
                a[1] += 1
        st25 = hist.get(start.year - 1) or {}
        for p in sorted(glob.glob(os.path.join(NBE_DIR, f"{icao}_*.json"))):
            with open(p, encoding="utf-8") as f:
                js = json.load(f)
            rt, periods = pdf.parse_nbe(js)
            if rt is None:
                continue
            for k in range(0, CALIB_DAYS_AHEAD):
                d = (rt + timedelta(days=k)).date()
                if d.weekday() >= 5:
                    continue
                y = st25.get(d.isoformat())
                if y is None:
                    continue
                ws, we = pdf.window_utc(d, spec["tz"], spec["h0"], spec["h1"])
                lead = (ws - rt).total_seconds() / 3600.0
                if lead < 0 or lead >= LEAD_BUCKETS[-1]:
                    continue
                pr = pdf.window_p_raw(periods, ws, we)
                if pr is None:
                    continue
                c = clim.get(d.month) or [0, 0]
                out.append({"station": icao, "run": rt, "day": d, "lead": lead, "p_raw": pr,
                            "y": int(y), "clim": c[0] / c[1] if c[1] else 0.3})
    return out


def fit_logistic(xs: List[float], ys: List[int]) -> Tuple[float, float]:
    """Max-likelihood (a, b) for y ~ logistic(a + b x), Newton's method."""
    a, b = 0.0, 1.0
    for _ in range(50):
        ga = gb = haa = hab = hbb = 0.0
        for x, y in zip(xs, ys):
            p = 1.0 / (1.0 + math.exp(-(a + b * x)))
            ga += y - p
            gb += (y - p) * x
            w = p * (1 - p)
            haa += w
            hab += w * x
            hbb += w * x * x
        det = haa * hbb - hab * hab
        if abs(det) < 1e-12:
            break
        da = (hbb * ga - hab * gb) / det
        db = (haa * gb - hab * ga) / det
        a, b = a + da, b + db
        if abs(da) + abs(db) < 1e-9:
            break
    return a, b


def brier(ps, ys) -> float:
    return sum((p - y) ** 2 for p, y in zip(ps, ys)) / max(len(ys), 1)


def calibrate(samples: List[dict]) -> Tuple[List[Tuple[float, float, float]], str]:
    lines = ["lead<h  n     base   Brier raw / recal-OOS / clim   (fold A test, fold B test)   a, b (all)   mean p / mean y"]
    table = []
    lo = 0.0
    for hi in LEAD_BUCKETS:
        s = [x for x in samples if lo <= x["lead"] < hi]
        if len(s) < 200:
            lines.append(f"{hi:5.0f}  {len(s):5d}  too few")
            break
        ok = True
        cells = []
        for train, test in ((lambda x: x["run"] < FOLD_SPLIT, lambda x: x["run"] >= FOLD_SPLIT),
                            (lambda x: x["run"] >= FOLD_SPLIT, lambda x: x["run"] < FOLD_SPLIT)):
            tr = [x for x in s if train(x)]
            te = [x for x in s if test(x)]
            a, b = fit_logistic([pdf._logit(x["p_raw"]) for x in tr], [x["y"] for x in tr])
            pr = [1 / (1 + math.exp(-(a + b * pdf._logit(x["p_raw"])))) for x in te]
            ys = [x["y"] for x in te]
            braw, brec, bcl = brier([x["p_raw"] for x in te], ys), brier(pr, ys), brier([x["clim"] for x in te], ys)
            ok = ok and brec < bcl
            cells.append(f"{braw:.3f}/{brec:.3f}/{bcl:.3f}")
        a, b = fit_logistic([pdf._logit(x["p_raw"]) for x in s], [x["y"] for x in s])
        pall = [1 / (1 + math.exp(-(a + b * pdf._logit(x["p_raw"])))) for x in s]
        mp, my = sum(pall) / len(s), sum(x["y"] for x in s) / len(s)
        lines.append(f"{hi:5.0f}  {len(s):5d}  {my:.3f}  {cells[0]}  {cells[1]}   {a:+.3f}, {b:.3f}   "
                     f"{mp:.3f} / {my:.3f}  {'KEEP' if ok else 'DROP (climatology as good)'}")
        if not ok:
            break
        table.append((hi, round(a, 4), round(b, 4)))
        lo = hi
    return table, "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--enso", action="store_true", help="score THE EL NINO TILT")
    ap.add_argument("--prior", action="store_true",
                    help="score THE PRIOR without look-ahead (and what the 11/29 blend did to the forecast and the tilt)")
    ap.add_argument("--targets", default="2017-2025", help="first-last target season")
    ap.add_argument("--variants", default="3,5,8,10,99")
    a = ap.parse_args(argv)
    specs = load_specs()
    print(f"{len(specs)} markets")
    if a.enso:
        print(enso(specs))
        return 0
    if a.prior:
        t0, t1 = (int(x) for x in a.targets.split("-"))
        res, cnt = prior_scores(specs, range(t0, t1 + 1))
        print("PAYOUT (cents) -- trail: ranges centred on the seasons before each target; "
              "kalshi: this season's ranges (their 50c knows the target)")
        print(summarize(res, PRIOR_ORDER))
        print(by_season(res, "trail:model", "trail:half"))
        print(by_season(res, "kalshi:model", "kalshi:half"))
        print("COUNT (weekdays)")
        print(summarize(cnt, COUNT_ORDER, scale=1.0, unit="d"))
        shrink = pdf.ENSO_SHRINK
        try:
            pdf.ENSO_SHRINK = shrink / 2.0
            print(f"THE EL NINO TILT at {pdf.ENSO_SHRINK:g} (what the 11/29 blend left of it on Dec 1):")
            print(enso(specs))
        finally:
            pdf.ENSO_SHRINK = shrink
        print(f"THE EL NINO TILT as shipped ({shrink:g}):")
        print(enso(specs))
        samples = calib_samples(specs)
        print(f"FORECAST DAYS halfway to the climatology (what the 11/29 blend did on Dec 1), "
              f"{len(samples)} station-weekdays:")
        print(forecast_halved(samples))
        return 0
    if a.calibrate:
        samples = calib_samples(specs)
        print(f"{len(samples)} station-weekday forecasts")
        table, txt = calibrate(samples)
        print(txt)
        print("FORECAST_RECAL =", table)
        return 0
    t0, t1 = (int(x) for x in a.targets.split("-"))
    res = climatology(specs, tuple(int(x) for x in a.variants.split(",")), range(t0, t1 + 1))
    print(summarize(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
