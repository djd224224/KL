#!/usr/bin/env python3
"""Builds and scores tornado_fair.py's history (tornado_fair_history.json).

Not run by the bot. By hand, a step at a time (each reads / fills --cache):
  pull-lsr       the IEM's tornado local storm reports WITH THEIR ISSUE TIMES
                 (the year CSV names each day's offices; the geojson for that
                 day and those offices carries each report's product id)
  pull-outlooks  the IEM's archive of SPC's Day 1-8 outlooks, a quarter a file
                 (attributes only; the zips are not kept)
  pull-spc       SPC's own preliminary files by year (the check's truth)
  check          the rebuilt filtered daily counts against SPC's
  asof           the rebuilt page count of a month as of a time (a settlement)
  growth         how a day's count fills in by its age, by year
  build          the history file
  backtest       leave-one-year-out: the model against the same thing without
                 the outlooks, without the growth, and without both

SPC's filter, rebuilt (SPC FAQ: storm reports "in the same county and state,
under 5 miles and 5 minutes apart" are one, the most recently issued kept):
filtered_count. The page a day first appears on is 14Z the day after; its count
"at age a" is what that filter leaves of the reports ISSUED by 14Z on day
+ 1 + a. One IEM request at a time, with a pause: the live bot reads the IEM from
the same address.
"""
from __future__ import annotations

import argparse
import csv
import glob
import io
import json
import math
import os
import struct
import sys
import time
import zipfile
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

import tornado_fair as tf

UA = {"User-Agent": tf.USER_AGENT}
LSR_CSV = "https://mesonet.agron.iastate.edu/cgi-bin/request/gis/lsr.py"
LSR_GEO = "https://mesonet.agron.iastate.edu/geojson/lsr.geojson"
OUTLOOKS = "https://mesonet.agron.iastate.edu/cgi-bin/request/gis/outlooks.py"
SPC_YEAR = "https://www.spc.noaa.gov/climo/summary/{year}/ruf/NAT/NAT_{year}.json"
A = 40                              # ages kept
CAT_LEVEL = {"": 0, "TSTM": 0, "MRGL": 1, "SLGT": 2, "ENH": 3, "MDT": 4, "HIGH": 4}
D48_LEVEL = {"0.15": 1, "0.30": 2}


# ---------------------------------------------------------------- pulls
def _get(url: str, params: dict, tries: int = 4, timeout: int = 600):
    import requests
    for a in range(tries):
        try:
            r = requests.get(url, params=params, headers=UA, timeout=timeout)
            if r.status_code == 200:
                return r
            print("status", r.status_code, url, params, flush=True)
        except Exception as e:  # noqa: BLE001
            print("error", type(e).__name__, str(e)[:100], flush=True)
        time.sleep(20 * (a + 1))
    return None


def pull_lsr(cache: str, years: List[int]) -> None:
    out = os.path.join(cache, "lsr")
    os.makedirs(out, exist_ok=True)
    this_year = datetime.now(timezone.utc).year
    for year in years:
        path = os.path.join(out, f"csv_{year}.csv")
        if os.path.exists(path) and os.path.getsize(path) > 200 and year < this_year:
            text = open(path, encoding="utf-8", errors="replace").read()
        else:
            r = _get(LSR_CSV, {"sts": f"{year}-01-01T00:00Z", "ets": f"{year + 1}-01-02T00:00Z",
                               "type": "TORNADO", "fmt": "csv"})
            if r is None:
                continue
            text = r.text
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            time.sleep(1.0)
        offices: Dict[date, set] = defaultdict(set)
        for row in csv.DictReader(io.StringIO(text)):
            try:
                v = datetime.strptime(row["VALID"], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
            except (ValueError, KeyError):
                continue
            if row.get("TYPECODE") == "T":
                offices[(v - timedelta(hours=12)).date()].add(row["WFO"])
        todo = sorted(d for d in offices if d.year == year)
        print(year, "tornado days", len(todo), flush=True)
        for d in todo:
            p = os.path.join(out, f"tor_{d.strftime('%Y%m%d')}.json")
            # a recent day's late reports are still coming: read it again
            if os.path.exists(p) and (date.today() - d).days > A + 5:
                continue
            sts = datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc)
            r = _get(LSR_GEO, {"sts": sts.strftime("%Y-%m-%dT%H:%MZ"),
                               "ets": (sts + timedelta(days=1)).strftime("%Y-%m-%dT%H:%MZ"),
                               "wfos": ",".join(sorted(offices[d]))})
            if r is None:
                continue
            try:
                feats = r.json().get("features") or []
            except ValueError:
                print("bad json", d, flush=True)
                continue
            with open(p, "w", encoding="utf-8") as f:
                json.dump([x["properties"] for x in feats if x["properties"].get("type") == "T"], f)
            time.sleep(0.4)


def _dbf_rows(b: bytes) -> List[dict]:
    nrec, hlen, rlen = struct.unpack("<IHH", b[4:12])
    fields, off = [], 32
    while b[off] != 0x0D:
        fields.append((b[off:off + 11].split(b"\0")[0].decode(), b[off + 16]))
        off += 32
    rows = []
    for i in range(nrec):
        r = b[hlen + i * rlen: hlen + (i + 1) * rlen]
        p, d = 1, {}
        for name, ln in fields:
            d[name] = r[p:p + ln].decode("latin-1").strip()
            p += ln
        rows.append(d)
    return rows


def pull_outlooks(cache: str, years: List[int]) -> None:
    out = os.path.join(cache, "iem")
    os.makedirs(out, exist_ok=True)
    today = date.today()
    for year in years:
        for q in range(4):
            m1 = 1 + 3 * q
            if date(year, m1, 1) > today:
                continue
            path = os.path.join(out, f"otlk_{year}_{q}.json")
            end = date(year + (q == 3), (m1 + 3 - 1) % 12 + 1, 1)
            if os.path.exists(path) and end <= today:
                continue                                  # a finished quarter, already kept
            r = _get(OUTLOOKS, {"d": "1,2,3,4,5,6,7,8", "type": "C", "geom": "geom_layers",
                                "sts": f"{year}-{m1:02d}-01T00:00Z",
                                "ets": f"{end.isoformat()}T00:00Z"}, timeout=900)
            if r is None or r.content[:2] != b"PK":
                print(year, q, "no zip", flush=True)
                continue
            z = zipfile.ZipFile(io.BytesIO(r.content))
            rows = _dbf_rows(z.read([n for n in z.namelist() if n.endswith(".dbf")][0]))
            keep = [{k: row.get(k, "") for k in ("ISSUE", "PRODISS", "DAY", "THRESHOLD", "CATEGORY")}
                    for row in rows]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(keep, f)
            print(year, q, len(r.content), len(keep), flush=True)
            time.sleep(2.0)


def pull_spc(cache: str, years: List[int]) -> None:
    for year in years:
        path = os.path.join(cache, f"ruf_{year}.json")
        if os.path.exists(path) and year < date.today().year:
            continue
        r = _get(SPC_YEAR.format(year=year), {}, timeout=60)
        if r is not None:
            with open(path, "w", encoding="utf-8") as f:
                f.write(r.text)
        time.sleep(1.0)


# ---------------------------------------------------------------- the rebuilt page
def _miles(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    lat0 = math.radians((a[0] + b[0]) / 2.0)
    return math.hypot((a[1] - b[1]) * math.cos(lat0) * 69.17, (a[0] - b[0]) * 69.05)


def load_day(cache: str, d: date) -> Optional[list]:
    """[(event time, issue time, county, state, lat, lon)] for one convective day."""
    path = os.path.join(cache, "lsr", f"tor_{d.strftime('%Y%m%d')}.json")
    if not os.path.exists(path):
        return None
    out = []
    with open(path, encoding="utf-8") as f:
        rows = json.load(f)
    for p in rows:
        try:
            out.append((datetime.fromisoformat(p["valid"].replace("Z", "+00:00")),
                        datetime.strptime(p["product_id"][:12], "%Y%m%d%H%M").replace(tzinfo=timezone.utc),
                        (p.get("county") or "").strip().upper(),
                        (p.get("st") or p.get("state") or "").strip().upper(),
                        float(p["lat"]), float(p["lon"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def filtered_count(rows: list, cutoff: Optional[datetime] = None, miles: float = 5.0,
                   minutes: float = 5.0, same_county: bool = True) -> int:
    """Reports left after SPC's pair filter among the rows issued by `cutoff`."""
    kept: list = []
    for r in sorted((r for r in rows if cutoff is None or r[1] <= cutoff), key=lambda r: r[1]):
        dup = None
        for i, k in enumerate(kept):
            if same_county and (k[2], k[3]) != (r[2], r[3]):
                continue
            if abs((k[0] - r[0]).total_seconds()) < minutes * 60 \
                    and _miles((k[4], k[5]), (r[4], r[5])) < miles:
                dup = i
                break
        if dup is None:
            kept.append(r)
        else:
            kept[dup] = r                                # the most recently issued stays
    return len(kept)


def all_days(cache: str) -> List[date]:
    return sorted(datetime.strptime(os.path.basename(p)[4:12], "%Y%m%d").date()
                  for p in glob.glob(os.path.join(cache, "lsr", "tor_*.json")))


def page_time(d: date, age: int) -> datetime:
    """When the page that shows day `d` at `age` is built."""
    return datetime(d.year, d.month, d.day, tf.PAGE_HOUR, tzinfo=timezone.utc) + timedelta(days=1 + age)


def counts_by_age(rows: list, d: date) -> List[int]:
    out = [filtered_count(rows, page_time(d, a)) for a in range(A + 1)]
    out.append(filtered_count(rows))
    return out


def spc_daily(cache: str, year: int) -> Dict[date, int]:
    path = os.path.join(cache, f"ruf_{year}.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        daily = json.load(f)["daily"]
    out = {}
    for k, v in daily.items():
        try:
            out[date(year, int(k[:2]), int(k[2:]))] = int(v["torn"])
        except ValueError:
            continue
    return out


def outlook_states(cache: str) -> Dict[date, List[Optional[int]]]:
    """{day: [level at lead 1..8]} (None where the archive has no outlook): the
    FIRST product for the day at each lead (the overnight one)."""
    best: Dict[Tuple[date, int], Tuple[str, int]] = {}
    for path in sorted(glob.glob(os.path.join(cache, "iem", "otlk_*.json"))):
        with open(path, encoding="utf-8") as f:
            rows = json.load(f)
        grp: Dict[tuple, list] = defaultdict(list)
        for r in rows:
            try:
                iss = datetime.strptime(r["ISSUE"], "%Y%m%d%H%M")
                n = int(r["DAY"])
            except (KeyError, ValueError):
                continue
            grp[((iss - timedelta(hours=12)).date(), n, r["PRODISS"])].append(r)
        for (vday, n, prodiss), rs in grp.items():
            if n == 1:
                probs = []
                for r in rs:
                    if r["CATEGORY"] == "TORNADO":
                        try:
                            probs.append(float(r["THRESHOLD"]))
                        except ValueError:
                            continue
                lv = tf._prob_level(max(probs)) if probs else 0
            elif n in (2, 3):
                lv = max([CAT_LEVEL.get(r["THRESHOLD"], 0) for r in rs
                          if r["CATEGORY"] == "CATEGORICAL"] + [0])
            else:
                lv = max([D48_LEVEL.get(r["THRESHOLD"], 0) for r in rs
                          if r["CATEGORY"] == "ANY SEVERE"] + [0])
            cur = best.get((vday, n))
            if cur is None or prodiss < cur[0]:
                best[(vday, n)] = (prodiss, lv)
    out: Dict[date, List[Optional[int]]] = defaultdict(lambda: [None] * tf.MAX_LEAD)
    for (vday, n), (_p, lv) in best.items():
        if 1 <= n <= tf.MAX_LEAD:
            out[vday][n - 1] = lv
    return out


def build_history(cache: str, growth_first: Optional[str]) -> dict:
    days = all_days(cache)
    counts = {}
    newest = None
    for d in days:
        rows = load_day(cache, d)
        if not rows:
            continue
        newest = max([newest] + [r[1] for r in rows]) if newest else max(r[1] for r in rows)
        c = counts_by_age(rows, d)
        if max(c) > 0:
            counts[d.isoformat()] = c
    states = outlook_states(cache)
    first = min(min(days), min(states)) if states else min(days)
    first = max(min(days).replace(month=1, day=1), min(states) if states else first)
    mature = newest.date() - timedelta(days=A + 2)
    return {"built": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "A": A,
            "first": first.isoformat(), "mature": mature.isoformat(),
            "growth_first": growth_first or first.isoformat(),
            "reports_through": newest.strftime("%Y-%m-%dT%H:%MZ"),
            "counts": {k: v for k, v in counts.items() if k >= first.isoformat()},
            "states": {d.isoformat(): v for d, v in sorted(states.items()) if d >= first}}


def write_history(js: dict, path: str) -> None:
    """One day a line, so a rebuild's diff is readable."""
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("{\n")
        for k in ("built", "A", "first", "mature", "growth_first", "reports_through"):
            f.write(f' "{k}": {json.dumps(js[k])},\n')
        for name in ("counts", "states"):
            f.write(f' "{name}": {{\n')
            items = sorted(js[name].items())
            for i, (k, v) in enumerate(items):
                f.write(f'  "{k}": {json.dumps(v, separators=(",", ":"))}'
                        + ("," if i < len(items) - 1 else "") + "\n")
            f.write(" }" + ("," if name == "counts" else "") + "\n")
        f.write("}\n")


# ---------------------------------------------------------------- the backtest
STRIKES = (5, 10, 15, 20, 25, 35, 50, 75, 100, 125, 150, 175, 200, 225, 250, 275, 300, 350, 400, 500)
VARIANTS = (("full", True, True), ("no outlook", True, False),
            ("no growth", False, True), ("neither", False, False))


def backtest(hist: tf.History, years: List[int], snap_days: List[int], n: int,
             hold: bool = False) -> List[dict]:
    """One row per (year, month, snapshot day, strike): each variant's P and the
    outcome at each settle lag. A snapshot is 15Z on the day: the page built at 14Z
    is in, the running day has just begun, the morning outlooks are out. `hold`
    drops the snapshots tornado_fair would not price (a big day still filling in,
    an active Day 1)."""
    rows = []
    for y in years:
        for mo in range(1, 13):
            days = tf.month_days(y, mo)
            settle0 = tf.next_month_first(y, mo)
            if settle0 + timedelta(days=max(tf.SETTLE_LAGS)) > hist.mature or days[0] < hist.first:
                continue
            truth = {lag: sum(hist.count(d, (settle0 - d).days - 1 + lag) for d in days)
                     for lag in tf.SETTLE_LAGS}
            for dd in snap_days:
                if dd > len(days):
                    continue
                today = date(y, mo, dd)
                page = {d: hist.count(d, (today - d).days - 1) for d in days if d < today}
                states = {}
                for j in range(tf.MAX_LEAD):
                    d = today + timedelta(days=j)
                    lv = hist.state(d, j + 1)
                    if lv is not None:
                        states[d] = (j + 1, lv)
                held = (states.get(today, (1, 0))[1] >= tf.ACTIVE_LEVEL
                        or any(c >= tf.BIG_DAY and (today - d).days <= tf.BIG_HOLD_DAYS
                               for d, c in page.items()))
                if hold and held:
                    continue
                now_count = sum(page.values())
                ks = [k for k in STRIKES if k >= now_count]
                res = {}
                for name, g, o in VARIANTS:
                    res[name] = tf.simulate(hist, days, page, today, {today: 0}, today, states, ks,
                                            n=n, seed=y * 10000 + mo * 100 + dd, skip_year=y,
                                            use_growth=g, use_outlook=o)
                for k in ks:
                    rows.append({"y": y, "m": mo, "d": dd, "k": k, "now": now_count, "held": held,
                                 "p": {name: res[name]["p"][k] for name, _g, _o in VARIANTS},
                                 "mean": {name: res[name]["mean"] for name, _g, _o in VARIANTS},
                                 "yes": {lag: int(truth[lag] > k) for lag in tf.SETTLE_LAGS},
                                 "truth": truth[0]})
    return rows


def score(rows: List[dict]) -> dict:
    """Brier by variant over every row and over the contested ones (the 'neither'
    variant between 5% and 95%), and the full model's reliability."""
    out: dict = {"rows": len(rows)}
    for label, pick in (("all", lambda r: True),
                        ("contested", lambda r: 0.05 <= r["p"]["neither"] <= 0.95)):
        sel = [r for r in rows if pick(r)]
        out[label] = {"n": len(sel)}
        for name, _g, _o in VARIANTS:
            b = [sum((r["p"][name] - y) ** 2 for y in r["yes"].values()) / len(r["yes"]) for r in sel]
            out[label][name] = round(sum(b) / max(1, len(b)), 5)
    rel = []
    for lo, hi in ((0, .05), (.05, .15), (.15, .3), (.3, .5), (.5, .7), (.7, .85), (.85, .95), (.95, 1.01)):
        sel = [r for r in rows if lo <= r["p"]["full"] < hi]
        if sel:
            rel.append({"p": f"{lo:.2f}-{min(hi, 1):.2f}", "n": len(sel),
                        "mean_p": round(sum(r["p"]["full"] for r in sel) / len(sel), 3),
                        "yes": round(sum(sum(r["yes"].values()) / len(r["yes"]) for r in sel) / len(sel), 3)})
    out["reliability_full"] = rel
    return out


def _years(text: str) -> List[int]:
    a, _, b = text.partition("-")
    return list(range(int(a), int(b or a) + 1))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("pull-lsr", "pull-outlooks", "pull-spc", "check", "asof",
                                    "growth", "build", "backtest"))
    ap.add_argument("--cache", default=os.path.join(tf.STATUS_DIR, "tornado_build"))
    ap.add_argument("--years", default="2015-2026")
    ap.add_argument("--out", default=tf.HISTORY_FILE)
    ap.add_argument("--history", default=tf.HISTORY_FILE)
    ap.add_argument("--growth-first", default=None, help="growth pools use days from here on")
    ap.add_argument("--month", help="asof: YYYY-MM")
    ap.add_argument("--at", help="asof: YYYY-MM-DDTHH:MMZ")
    ap.add_argument("--snap-days", default="1,6,11,16,21,26")
    ap.add_argument("--sims", type=int, default=1500)
    ap.add_argument("--hold", action="store_true")
    ap.add_argument("--rows", help="backtest: also write every row here")
    a = ap.parse_args(argv)
    years = _years(a.years)
    if a.cmd == "pull-lsr":
        pull_lsr(a.cache, years)
    elif a.cmd == "pull-outlooks":
        pull_outlooks(a.cache, years)
    elif a.cmd == "pull-spc":
        pull_spc(a.cache, years)
    elif a.cmd == "check":
        for y in years:
            spc = spc_daily(a.cache, y)
            tot_e = tot_s = absd = n = exact = 0
            for d in (x for x in all_days(a.cache) if x.year == y and x in spc):
                e = filtered_count(load_day(a.cache, d) or [])
                tot_e, tot_s, absd, n, exact = tot_e + e, tot_s + spc[d], absd + abs(e - spc[d]), n + 1, exact + (e == spc[d])
            if n:
                print(json.dumps({"year": y, "days": n, "rebuilt": tot_e, "spc": tot_s,
                                  "ratio": round(tot_e / max(1, tot_s), 3),
                                  "mean_abs_diff": round(absd / n, 2), "exact_days": exact}))
    elif a.cmd == "asof":
        y, mo = (int(x) for x in a.month.split("-"))
        at = datetime.strptime(a.at, "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc)
        daily = {}
        for d in tf.month_days(y, mo):
            rows = load_day(a.cache, d)
            if rows:
                c = filtered_count(rows, at)
                if c:
                    daily[d.isoformat()] = c
        print(json.dumps({"month": a.month, "at": a.at, "total": sum(daily.values()), "daily": daily}))
    elif a.cmd == "growth":
        by: Dict[tuple, list] = defaultdict(list)
        for d in all_days(a.cache):
            rows = load_day(a.cache, d)
            if not rows or (date.today() - d).days < A + 5:
                continue
            c = counts_by_age(rows, d)
            if c[-1] >= 1:
                size = "1-4" if c[-1] < 5 else "5-14" if c[-1] < 15 else "15+"
                by[(d.year, size)].append(c)
        for (y, size), cs in sorted(by.items()):
            tot = float(sum(c[-1] for c in cs))
            print(json.dumps({"year": y, "final": size, "days": len(cs), "share_by_age": {
                age: round(sum(c[age] for c in cs) / tot, 3) for age in (0, 1, 2, 3, 5, 7, 10, 14, 21, 30)}}))
    elif a.cmd == "build":
        js = build_history(a.cache, a.growth_first)
        write_history(js, a.out)
        print(json.dumps({k: js[k] for k in ("first", "mature", "growth_first", "reports_through")}),
              "tornado days", len(js["counts"]), "outlook days", len(js["states"]))
    elif a.cmd == "backtest":
        hist = tf.load_history(a.history)
        rows = backtest(hist, years, [int(x) for x in a.snap_days.split(",")], a.sims, a.hold)
        if a.rows:
            with open(a.rows, "w", encoding="utf-8") as f:
                json.dump(rows, f)
        print(json.dumps(score(rows), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
