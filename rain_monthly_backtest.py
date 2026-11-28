"""Backtest the LIVE monthly rain fair on past station-months (Jack 2026-11-28: "Fix it for the future", after a scratch
backtest that re-implemented the fair read every calendar month as history and overstated the model guidance ~2x).

Every step runs the code that ships: rain_monthly.history_from_acis (the station's history, the target month only,
the live year window), simulate_remaining with its knobs as the environment sets them (RMM_MODEL_GUIDE_*, RMM_*),
model_days_from_hourly (each model to its MODEL_GUIDE_MAX_HOURS) and price_rungs. Only the three fetchers are swapped
for archived data, so a change to the fair is scored by running this file, never by a copy of the model.

  python rain_monthly_backtest.py                       # both seasons, guidance on vs off
  RMM_MODEL_GUIDE_WEIGHTS=8:1.0 python rain_monthly_backtest.py --season warm   # a variant: set its env first

Seasons:
  warm    May-Oct 2026 on Open-Meteo single runs: the 00Z run of the first unknown day (runs exist from 2026-05-01).
  winter  Nov-Mar 2024-25 and 2025-26 on Open-Meteo previous runs: day d at lead L takes precipitation_previous_day
          (L+1), each hour from a run issued a day before the as-of date, so no hour comes from a later run; leads
          0-6 only, later days are history.
As-of: 23:59 local the day before month start + offset (-3, 4, 11, 18). That day is observed, so the missing NWS
archive costs nothing; the NWS draws are absent in both arms, which therefore differ only by the guidance.
Strikes: the station-month's 10/25/50/75/90% history quantiles still undecided at the as-of. Score: Brier, guidance on
vs off on the same seed per case; 95% CI from a month-block bootstrap (weather is shared across stations in a month).
Archived data are cached under --cache (default <RMM_STATE_DIR>/backtest); --offline reads the cache only.
"""
import argparse
import calendar
import collections
import json
import os
import random
import sys
import time
import zlib
from datetime import date, datetime, timedelta, timezone
from datetime import time as dtime
from typing import Dict, List, Optional

import pytz

import rain_monthly as rm
import rain_monthly_fair as rmf

ACIS_URL = "https://data.rcc-acis.org/StnData"
SINGLE_URL = "https://single-runs-api.open-meteo.com/v1/forecast"
PREVIOUS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
SINGLE_FROM = date(2026, 5, 1)
PREV_MAX_K = 7
SEASONS = {
    "warm": {"source": "single", "months": [(2026, m) for m in range(5, 11)]},
    "winter": {"source": "previous", "months": [(2024, 11), (2024, 12), (2025, 1), (2025, 2), (2025, 3),
                                                (2025, 11), (2025, 12), (2026, 1), (2026, 2), (2026, 3)]},
}
OFFSETS = (-3, 4, 11, 18)
QUANTILES = (0.1, 0.25, 0.5, 0.75, 0.9)
HIST_FIRST_YEAR = 1980
MIN_HIST_YEARS = 20


def quantile(xs: List[float], q: float) -> float:
    """Linear-interpolation quantile of sorted xs (numpy's default)."""
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


class Archive:
    """Cached archived inputs; None when a piece is missing and --offline."""

    def __init__(self, cache: str, offline: bool = False, pause: float = 0.15):
        self.cache, self.offline, self.pause = cache, offline, pause
        os.makedirs(cache, exist_ok=True)

    def _get(self, name: str, fetch):
        p = os.path.join(self.cache, name + ".json")
        if os.path.exists(p):
            try:
                with open(p) as f:
                    return json.load(f)
            except ValueError:
                pass
        if self.offline:
            return None
        d = fetch()
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, p)
        time.sleep(self.pause)
        return d

    def acis(self, code: str, icao: str, sdate: str, edate: str, kind: str) -> Optional[dict]:
        return self._get(f"{kind}_{code}_{sdate}_{edate}", lambda: rm.http_json(ACIS_URL, post_body={
            "sid": icao, "sdate": sdate, "edate": edate, "elems": [{"name": "pcpn"}]}))

    def single_run(self, code: str, spec: dict, model: str, run_day: date) -> Optional[dict]:
        url = (f"{SINGLE_URL}?latitude={spec['lat']}&longitude={spec['lon']}&hourly=precipitation&models={model}"
               f"&run={run_day.isoformat()}T00:00&forecast_days=16&precipitation_unit=inch&timezone=GMT")

        def fetch():
            h = rm.http_json(url)["hourly"]
            return {"time": h["time"], "p": h["precipitation"]}
        return self._get(f"run_{code}_{model}_{run_day.isoformat()}", fetch)

    def previous_runs(self, code: str, spec: dict, first: date, last: date) -> Optional[dict]:
        """Hourly precipitation_previous_day1..7 of every MODEL_GUIDE_MODELS model covering [first, last]: a cached
        file over a wider window is reused (the scratch winters were fetched Nov-Mar), else one call for the month."""
        for fn in sorted(os.listdir(self.cache)):
            parts = fn[:-5].split("_") if fn.startswith(f"prev_{code}_") and fn.endswith(".json") else []
            if len(parts) == 4 and parts[2] <= first.isoformat() and parts[3] >= last.isoformat():
                return self._get(fn[:-5], lambda: None)
        var = ",".join(f"precipitation_previous_day{k}" for k in range(1, PREV_MAX_K + 1))
        url = (f"{PREVIOUS_URL}?latitude={spec['lat']}&longitude={spec['lon']}&hourly={var}"
               f"&models={','.join(rm.MODEL_GUIDE_MODELS)}&start_date={first.isoformat()}&end_date={last.isoformat()}"
               f"&precipitation_unit=inch&timezone=GMT")
        return self._get(f"prev_{code}_{first.isoformat()}_{last.isoformat()}", lambda: rm.http_json(url)["hourly"])


def asof_utc(tz_name: str, first_unknown: date) -> datetime:
    """23:59 local on the day before the first unknown day, in UTC."""
    tz = pytz.timezone(tz_name)
    return tz.localize(datetime.combine(first_unknown - timedelta(days=1), dtime(23, 59))).astimezone(timezone.utc)


def day_within_hours(tz_name: str, d: date, series_start: datetime, max_hours: Optional[float]) -> bool:
    """Whether local day d ends within max_hours of series_start (model_days_from_hourly's rule for the live
    forecast series, which starts 00Z of the UTC day)."""
    if max_hours is None:
        return True
    tz = pytz.timezone(tz_name)
    end = tz.localize(datetime.combine(d + timedelta(days=1), dtime(0, 0))).astimezone(timezone.utc)
    return (end - series_start).total_seconds() <= max_hours * 3600


def model_days_single(runs: Dict[str, dict], tz_name: str) -> Dict[str, Dict[str, float]]:
    out = {}
    for m, r in runs.items():
        if r:
            d = rm.model_days_from_hourly(r["time"], r["p"], tz_name, rm.MODEL_GUIDE_MAX_HOURS.get(m))
            if d:
                out[m] = d
    return out


def model_days_previous(hourly: dict, tz_name: str, first_unknown: date, days: List[date],
                        series_start: datetime) -> Dict[str, Dict[str, float]]:
    """Day d (lead L = d - first_unknown) from precipitation_previous_day(L+1); a model's day past its
    MODEL_GUIDE_MAX_HOURS from the live series start is left out, as live."""
    out: Dict[str, Dict[str, float]] = {}
    for m in rm.MODEL_GUIDE_MODELS:
        byk = {}
        for k in range(1, PREV_MAX_K + 1):
            vals = hourly.get(f"precipitation_previous_day{k}_{m}")
            if vals is None and len(rm.MODEL_GUIDE_MODELS) == 1:
                vals = hourly.get(f"precipitation_previous_day{k}")
            byk[k] = rm.model_days_from_hourly(hourly.get("time") or [], vals or [], tz_name) if vals else {}
        got = {}
        for d in days:
            k = (d - first_unknown).days + 1
            if 1 <= k <= PREV_MAX_K and day_within_hours(tz_name, d, series_start, rm.MODEL_GUIDE_MAX_HOURS.get(m)):
                v = byk[k].get(d.isoformat())
                if v is not None:
                    got[d.isoformat()] = v
        if got:
            out[m] = got
    return out


def build_cases(code: str, spec: dict, season: str, arc: Archive) -> List[dict]:
    cfg = SEASONS[season]
    months = cfg["months"]
    tz_name = spec["tz"]
    lo = date(*months[0], 1) - timedelta(days=5)
    hi_y, hi_m = months[-1]
    hi = date(hi_y, hi_m, calendar.monthrange(hi_y, hi_m)[1])
    obs_r = arc.acis(code, spec["icao"], lo.isoformat(), hi.isoformat(), "obs")
    last_hist = max(y for y, _ in months) - 1
    hist_r = arc.acis(code, spec["icao"], f"{HIST_FIRST_YEAR}-01-01", f"{last_hist}-12-31", "hist")
    if not obs_r or not hist_r:
        return []
    obs = {ds: rm.parse_precip(v) for ds, v in obs_r.get("data") or []}
    cases = []
    for (yy, m) in months:
        nd = calendar.monthrange(yy, m)[1]
        days = [date(yy, m, d) for d in range(1, nd + 1)]
        act = [obs.get(d.isoformat()) for d in days]
        if sum(a is None for a in act) > 1:
            continue
        total = sum(a or 0.0 for a in act)
        prev = None
        if cfg["source"] == "previous":
            prev = arc.previous_runs(code, spec, days[0], days[-1])
        for off in OFFSETS:
            t = date(yy, m, 1) + timedelta(days=off)
            now = asof_utc(tz_name, t)
            end_year = now.year - 1
            hist = rm.history_from_acis(hist_r, m, end_year - rm.HIST_YEARS + 1, end_year)
            clim = sorted(sum(x or 0.0 for x in v) for v in hist.values() if sum(x is None for x in v) <= 1)
            if len(clim) < MIN_HIST_YEARS:
                continue
            mtd = sum(a or 0.0 for a, d in zip(act, days) if d < t)
            ks = sorted({round(quantile(clim, q), 2) for q in QUANTILES})
            ks = [k for k in ks if k > 0.05 and k > mtd + 1e-9]
            unk = [d for d in days if d >= t]
            if not ks or not unk:
                continue
            series_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
            if cfg["source"] == "single":
                if t < SINGLE_FROM:
                    continue
                md = model_days_single({mo: arc.single_run(code, spec, mo, t) for mo in rm.MODEL_GUIDE_MODELS}, tz_name)
            else:
                md = model_days_previous(prev, tz_name, t, unk, series_start) if prev else {}
            md = {mo: {di: v for di, v in dd.items() if di >= t.isoformat()} for mo, dd in md.items()}
            md = {mo: dd for mo, dd in md.items() if dd}
            if not md:
                continue                    # no archived run: the arms would be the same fair
            cases.append({"code": code, "season": season, "ym": [yy, m], "offset": off, "now": now.isoformat(),
                          "mtd": round(mtd, 4), "total": round(total, 4), "strikes": ks,
                          "y": [1.0 if total > k else 0.0 for k in ks], "hist": hist, "md": md})
    return cases


def score_case(c: dict, spec: dict, n: int) -> Dict[str, List[float]]:
    """P(total > k) per strike from the live simulate_remaining, guidance off and on, same seed:
    {"off": [...], "on": [...], "model_days": n} (a case's own keys never use these names)."""
    key = f"CLI{c['code']}"
    rm.STATIONS[key] = dict(spec, series="")
    saved = (rm.fetch_history, rm.fetch_forecast_days, rm.fetch_model_days, rm.MODEL_GUIDE)
    rm.fetch_history = lambda city, month: c["hist"]
    rm.fetch_forecast_days = lambda city, now, element="quantitativePrecipitation": {}
    rm.fetch_model_days = lambda city, now: c["md"]
    seed = zlib.crc32(f"{c['code']}|{c['ym']}|{c['offset']}".encode())
    now = datetime.fromisoformat(c["now"])
    out = {}
    try:
        for arm, on in (("off", False), ("on", True)):
            rm.MODEL_GUIDE = on
            sim = rm.simulate_remaining(key, c["ym"][0], c["ym"][1], now, n_samples=n, rng=random.Random(seed))
            p = rm.price_rungs(c["mtd"], sim["totals"], c["strikes"])
            out[arm] = [p[k] for k in c["strikes"]]
            if on:
                out["model_days"] = sim.get("model_days", 0)
    finally:
        rm.fetch_history, rm.fetch_forecast_days, rm.fetch_model_days, rm.MODEL_GUIDE = saved
    return out


def case_row(c: dict, sc: dict) -> dict:
    """A case's fields (not its history and runs) with its scores; a clash would overwrite a field."""
    row = {k: v for k, v in c.items() if k not in ("hist", "md")}
    clash = set(row) & set(sc)
    if clash:
        raise ValueError(f"case and score keys clash: {sorted(clash)}")
    row.update(sc)
    return row


def brier(rows: List[dict], arm: str) -> float:
    num = sum((p - y) ** 2 for r in rows for p, y in zip(r[arm], r["y"]))
    return num / max(1, sum(len(r["y"]) for r in rows))


def report(rows: List[dict], label: str, boot: int = 2000) -> dict:
    if not rows:
        print(f"[{label}] no cases")
        return {}
    b0, b1 = brier(rows, "off"), brier(rows, "on")
    months = sorted({tuple(r["ym"]) for r in rows})
    by_m = {ym: [r for r in rows if tuple(r["ym"]) == ym] for ym in months}
    sse = {ym: (sum((p - y) ** 2 for r in rs for p, y in zip(r["off"], r["y"])),
                sum((p - y) ** 2 for r in rs for p, y in zip(r["on"], r["y"]))) for ym, rs in by_m.items()}
    rng = random.Random(5)
    sk = []
    for _ in range(boot):
        pick = [months[rng.randrange(len(months))] for _ in months]
        o = sum(sse[ym][0] for ym in pick)
        sk.append(1 - sum(sse[ym][1] for ym in pick) / o if o else 0.0)
    sk.sort()
    ci = (sk[int(0.025 * boot)], sk[int(0.975 * boot) - 1])
    nk = sum(len(r["y"]) for r in rows)
    print(f"[{label}] {len(rows)} cases, {len({(r['code'], tuple(r['ym'])) for r in rows})} station-months, "
          f"{len({r['code'] for r in rows})} stations, {nk} strikes")
    print(f"  Brier: guidance off {b0:.4f}, on {b1:.4f}: {100 * (1 - b1 / b0):+.1f}% "
          f"(95% CI {100 * ci[0]:+.1f} .. {100 * ci[1]:+.1f}%, month-block bootstrap over {len(months)} months)")
    print("  by month: " + ", ".join(f"{y}-{m:02d} {100 * (1 - s[1] / s[0]):+.0f}%" for (y, m), s in sse.items() if s[0]))
    for off in OFFSETS:
        rs = [r for r in rows if r["offset"] == off]
        if rs:
            print(f"  as-of month start {off:+3d} d: off {brier(rs, 'off'):.4f} on {brier(rs, 'on'):.4f} "
                  f"({100 * (1 - brier(rs, 'on') / brier(rs, 'off')):+.1f}%)")
    st = collections.defaultdict(list)
    for r in rows:
        st[r["code"]].append(r)
    order = sorted(st, key=lambda c: 1 - brier(st[c], "on") / brier(st[c], "off"))
    print("  by station: " + ", ".join(f"{c} {100 * (1 - brier(st[c], 'on') / brier(st[c], 'off')):+.0f}%" for c in order))
    for arm in ("off", "on"):
        bins = collections.defaultdict(lambda: [0.0, 0.0, 0])
        for r in rows:
            for p, y in zip(r[arm], r["y"]):
                b = bins[min(9, int(p * 10))]
                b[0] += p; b[1] += y; b[2] += 1
        print(f"  reliability {arm:3s}: " + " | ".join(
            f"{10 * k}: p {v[0] / v[2]:.2f} hit {v[1] / v[2]:.2f} n {v[2]}" for k, v in sorted(bins.items())))
    return {"cases": len(rows), "strikes": nk, "brier_off": b0, "brier_on": b1, "skill": 1 - b1 / b0, "ci": ci}


def station_specs(fair_file: str) -> Dict[str, dict]:
    specs = {k: dict(v) for k, v in rmf.CLI_STATIONS.items()}
    try:
        with open(fair_file) as f:
            specs.update(json.load(f).get("auto_stations") or {})
    except (OSError, ValueError):
        pass
    return specs


def monthly_codes(fair_file: str) -> List[str]:
    try:
        with open(fair_file) as f:
            ev = json.load(f).get("events") or {}
    except (OSError, ValueError):
        return []
    return sorted({e["code"] for e in ev.values() if e.get("code") and not e.get("start")})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--season", choices=["warm", "winter", "both"], default="both")
    ap.add_argument("--stations", nargs="*", help="station codes (default: every monthly event's in the fair file)")
    ap.add_argument("--fair-file", default=os.path.join(rmf.STATUS_DIR, "rain_monthly_fair.json"))
    ap.add_argument("--cache", default=os.path.join(rm.STATE_DIR, "backtest"))
    ap.add_argument("--offline", action="store_true", help="cached data only, no network")
    ap.add_argument("--n", type=int, default=2000, help="scenarios per case and arm")
    ap.add_argument("--out", help="write per-case rows and the summary as JSON")
    a = ap.parse_args(argv)
    specs = station_specs(a.fair_file)
    codes = a.stations or monthly_codes(a.fair_file)
    codes = [c for c in codes if c in specs]
    arc = Archive(a.cache, offline=a.offline)
    print(f"live knobs: guide {rm.MODEL_GUIDE_MODELS}, weights {rm.MODEL_GUIDE_WEIGHTS}, sigma {rm.MODEL_GUIDE_SIGMA}, "
          f"scale {rm.MODEL_GUIDE_SCALE}, max hours {rm.MODEL_GUIDE_MAX_HOURS}, station scale "
          f"{rm.MODEL_GUIDE_STATION_SCALE}; {len(codes)} stations; n={a.n}", flush=True)
    out = {"knobs": {"models": list(rm.MODEL_GUIDE_MODELS), "weights": rm.MODEL_GUIDE_WEIGHTS,
                     "sigma": rm.MODEL_GUIDE_SIGMA, "scale": rm.MODEL_GUIDE_SCALE,
                     "max_hours": rm.MODEL_GUIDE_MAX_HOURS, "station_scale": rm.MODEL_GUIDE_STATION_SCALE},
           "seasons": {}}
    for season in (["warm", "winter"] if a.season == "both" else [a.season]):
        rows = []
        for code in codes:
            try:
                cases = build_cases(code, specs[code], season, arc)
            except Exception as e:          # noqa: BLE001 -- one station's archive gap
                print(f"  {code}: {type(e).__name__}: {str(e)[:120]}", flush=True)
                continue
            for c in cases:
                sc = score_case(c, specs[code], a.n)
                rows.append(case_row(c, sc))
        out["seasons"][season] = {"summary": report(rows, season), "rows": rows}
    if a.out:
        with open(a.out, "w") as f:
            json.dump(out, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
