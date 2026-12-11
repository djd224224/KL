#!/usr/bin/env python3
"""Program capture speed, for the IMM daily review (evidence section 5b; the
north-star plan's imm/I6; the review's farming lever 5).

Jack 2026-12-10, of the farming levers, "focus on 1 and 3", 3 being: "Measure
how fast you capture new programs: nothing measures how long a new program pays
before the bot quotes it, by family." A reward program pays from its start; every
hour before the bot rests a qualifying order there is rewards nobody pays us.

For every program period that starts in the window (WINDOW_DAYS ET days to the
end of the review day), from two files the bot's own jobs write:
  reward_programs.json          each market's program periods (start, end, reward
                                in 1e-4 $; imm_reward_recon)
  reward_est_hourly_cache.json  our modelled reward per market per UTC hour
                                (imm_reward_recon, from the cycle logs)
the lag is the whole hours from the period's start hour to the first hour we
earned anything on that market inside the period. What the lag cost is MODELLED:
the lag x our average hourly reward over the first EARLY_HOURS hours from the
first hour we earned (zeros included), capped at the period. A period we never
earned on is not a lag: it is coverage or the bot's own choice (the payout
floor, a block, a fair gate), step 5's question; it is counted with its listed
pool, and one started under YOUNG_HOURS before the window's end is left out of
both.

A lag can be a rule, not a leak: a fair gate waiting for its fair, the crypto
near-spot holdout, a wave that lists at its relight pass, a release pause, the
06:45 enroller. Read why before calling it a leak.

ONE START TIME IS A ONE-OFF (12/10). A program batch starts hundreds of markets in
one minute, so one bad start time fills a series' whole cost. The first read put
$77/day on the lag, 58% of it from the 11/13 18:01Z batch: the after-events and
crypto waves' first weekend, their fairs built by hand that night; every batch of
theirs since was quoted in its first hour. So each series and family says how many
start times its cost came from and the share of the largest, and the book line says
the largest start day's share and the cost without it.

Both files are read one top-level entry at a time (iter_top): reward_programs.json
is ~90 MB and the box runs the bot beside the review; a whole json.load of both
would hold about a gigabyte. IMM_REVIEW_CAPTURE=0 turns the section off.

  python imm_capture.py [YYYY-MM-DD]     # print the section for a review day
"""

import json
import os
import statistics
import sys
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Callable, Dict, Iterator, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:                      # pragma: no cover
    ET = timezone(timedelta(hours=-5))

PROGRAMS_FILE = "reward_programs.json"            # in STATUS_DIR
HOURLY_FILE = "reward_est_hourly_cache.json"      # in STATUS_DIR
WINDOW_DAYS = int(os.environ.get("IMM_REVIEW_CAPTURE_DAYS", "28"))
EARLY_HOURS = 24
YOUNG_HOURS = 24
TOP_SERIES = 12
TOP_NEVER = 8


def iter_top(path: str) -> Iterator[Tuple[str, object]]:
    """(key, value) for each entry of a top-level JSON object, decoded one at a
    time: the file's text and one entry in memory, never the whole tree."""
    with open(path, encoding="utf-8") as fh:
        s = fh.read()
    dec = json.JSONDecoder()
    i, n = s.index("{") + 1, len(s)
    while True:
        while i < n and s[i] in " \t\r\n,":
            i += 1
        if i >= n or s[i] == "}":
            return
        key, i = dec.raw_decode(s, i)
        while s[i] in " \t\r\n":
            i += 1
        if s[i] != ":":
            raise ValueError(f"{path}: expected ':' at {i}")
        i += 1
        while s[i] in " \t\r\n":
            i += 1
        val, i = dec.raw_decode(s, i)
        yield key, val


def _ts(x) -> Optional[float]:
    if isinstance(x, (int, float)):
        return float(x)
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def window(day: date, days: int = WINDOW_DAYS) -> Tuple[float, float]:
    """(start, end) epochs: `days` whole ET days ending with the review day."""
    end = datetime.combine(day + timedelta(days=1), dtime(0, 0), tzinfo=ET).timestamp()
    start = datetime.combine(day - timedelta(days=days - 1), dtime(0, 0), tzinfo=ET).timestamp()
    return start, end


def periods_in(path: str, start: float, end: float) -> List[dict]:
    """Every program period of every market that starts in [start, end):
    {"t", "s", "e", "pool" ($ over the period), "first" (the market's first
    period on file)}."""
    out: List[dict] = []
    for t, r in iter_top(path):
        if not isinstance(r, dict):
            continue
        pers = r.get("periods") or [[r.get("start"), r.get("end"), r.get("paid")]]
        prs = r.get("period_rewards") or []
        for i, p in enumerate(pers):
            if not isinstance(p, (list, tuple)) or len(p) < 2:
                continue
            s, e = _ts(p[0]), _ts(p[1])
            if s is None or e is None or e <= s or not (start <= s < end):
                continue
            rew = prs[i] if i < len(prs) else r.get("reward")
            try:
                pool = float(rew or 0) / 1e4
            except (TypeError, ValueError):
                pool = 0.0
            out.append({"t": t, "s": s, "e": e, "pool": pool, "first": i == 0})
    return out


def earned_hours(path: str, markets: set) -> Dict[str, Dict[int, float]]:
    """{market: {UTC hour index (epoch // 3600): our modelled reward $}} for the
    given markets, summed over the cache's day files."""
    out: Dict[str, Dict[int, float]] = defaultdict(dict)
    for _day, v in iter_top(path):
        mk = (v or {}).get("markets") if isinstance(v, dict) else None
        for t, hrs in (mk or {}).items():
            if t not in markets or not isinstance(hrs, dict):
                continue
            o = out[t]
            for h, x in hrs.items():
                try:
                    o[int(h)] = o.get(int(h), 0.0) + float(x)
                except (TypeError, ValueError):
                    continue
    return out


def measure(periods: List[dict], hours: Dict[str, Dict[int, float]], end: float,
            fam_of: Callable[[str], str]) -> List[dict]:
    """Each period with its lag (whole hours; None = never earned in it), what the
    lag cost (MODELLED) and `young` (never earned and started under YOUNG_HOURS
    before `end`)."""
    rows = []
    for p in periods:
        hs = hours.get(p["t"]) or {}
        h0, h_end = int(p["s"] // 3600), int((p["e"] - 1) // 3600)
        paid = [h for h, x in hs.items() if x > 0 and h0 <= h <= h_end]
        r = dict(p, f=fam_of(p["t"]), series=p["t"].split("-")[0], lag=None, cost=0.0, young=False)
        if not paid:
            r["young"] = (end - p["s"]) < YOUNG_HOURS * 3600
        else:
            h1 = min(paid)
            n = max(1, min(EARLY_HOURS, h_end + 1 - h1))
            rate = sum(hs.get(h, 0.0) for h in range(h1, h1 + n)) / n
            r["lag"] = h1 - h0
            r["cost"] = r["lag"] * rate
        rows.append(r)
    return rows


def _q(xs: List[float], q: float) -> Optional[float]:
    if not xs:
        return None
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def _utc(ts: float, fmt: str) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime(fmt)


def _stats(rows: List[dict], days: float) -> dict:
    L = [r["lag"] for r in rows]
    cost = sum(r["cost"] for r in rows)
    # the cost by start time (UTC hour): "starts" of them carried a cost, "top_start" the largest
    by: Dict[int, float] = defaultdict(float)
    for r in rows:
        by[int(r["s"] // 3600)] += r["cost"]
    top = max(by.items(), key=lambda kv: kv[1]) if by else None
    return {"n": len(rows), "same_hour": sum(1 for x in L if x == 0),
            "median_h": statistics.median(L) if L else None, "p90_h": _q(L, 0.9),
            "max_h": max(L) if L else None, "cost": round(cost, 2), "cost_day": round(cost / days, 2),
            "starts": sum(1 for v in by.values() if v > 0),
            "top_start": _utc(top[0] * 3600, "%Y-%m-%d %H:00Z") if top and top[1] > 0 else None,
            "top_share": round(top[1] / cost, 3) if top and cost > 0 else None}


def summarize(rows: List[dict], day: date, days: int = WINDOW_DAYS) -> dict:
    cap = [r for r in rows if r["lag"] is not None]
    never = [r for r in rows if r["lag"] is None and not r["young"]]
    d0 = datetime.combine(day, dtime(0, 0), tzinfo=ET).timestamp()
    out = {"window": {"days": days, "from": (day - timedelta(days=days - 1)).isoformat(), "to": day.isoformat()},
           "periods": len(rows), "young": sum(1 for r in rows if r["young"]),
           "captured": _stats(cap, days),
           "first": _stats([r for r in cap if r["first"]], days),
           "renewal": _stats([r for r in cap if not r["first"]], days),
           "day": _stats([r for r in cap if r["s"] >= d0], 1.0)}
    out["day"]["never"] = sum(1 for r in never if r["s"] >= d0)
    # the largest start day (ET) and the window without it
    byday: Dict[str, float] = defaultdict(float)
    for r in cap:
        byday[datetime.fromtimestamp(r["s"], ET).date().isoformat()] += r["cost"]
    c = out["captured"]
    if byday and c["cost"] > 0:
        d_top, v_top = max(byday.items(), key=lambda kv: kv[1])
        c["top_day"] = d_top
        c["top_day_cost"] = round(v_top, 2)
        c["without_top_day"] = round(max(0.0, sum(r["cost"] for r in cap) - v_top) / days, 2)
    fam: Dict[str, List[dict]] = defaultdict(list)
    ser: Dict[str, List[dict]] = defaultdict(list)
    for r in cap:
        fam[r["f"]].append(r)
        ser[r["series"]].append(r)
    out["families"] = sorted(({"family": f, **_stats(xs, days)} for f, xs in fam.items()),
                             key=lambda x: -x["cost"])
    out["series"] = sorted(({"series": s, "family": xs[0]["f"], **_stats(xs, days)} for s, xs in ser.items()),
                           key=lambda x: -x["cost"])[:TOP_SERIES]
    nf: Dict[str, List[float]] = defaultdict(lambda: [0, 0.0])
    for r in never:
        nf[r["f"]][0] += 1
        nf[r["f"]][1] += r["pool"]
    out["never"] = {"n": len(never), "pool": round(sum(r["pool"] for r in never), 2),
                    "families": [{"family": f, "n": n, "pool": round(p, 2)}
                                 for f, (n, p) in sorted(nf.items(), key=lambda kv: -kv[1][1])[:TOP_NEVER]]}
    return out


def run(day: date, status_dir: str, fam_of: Callable[[str], str], days: int = WINDOW_DAYS) -> dict:
    """The section's data for the review day; {"missing": [...]} without its files."""
    paths = {k: os.path.join(status_dir, f) for k, f in (("programs", PROGRAMS_FILE), ("hourly", HOURLY_FILE))}
    missing = [os.path.basename(p) for p in paths.values() if not os.path.exists(p)]
    if missing:
        return {"missing": missing}
    start, end = window(day, days)
    periods = periods_in(paths["programs"], start, end)
    hours = earned_hours(paths["hourly"], {p["t"] for p in periods})
    return summarize(measure(periods, hours, end, fam_of), day, days)


def _h(x) -> str:
    return "n/a" if x is None else (f"{x:.0f} h" if float(x).is_integer() else f"{x:.1f} h")


def _pct(a, b) -> str:
    return f"{100.0 * a / b:.0f}%" if b else "n/a"


def render(cp: dict, a: Callable[[str], None]) -> None:
    a("\n## 5b. Program capture speed (imm_capture.py; the skill's farming lever 5)")
    if not cp:
        a("- not collected (IMM_REVIEW_CAPTURE=0 turns it off)")
        return
    if cp.get("error"):
        a(f"- ERROR: {cp['error']}")
        return
    if cp.get("missing"):
        a(f"- not measured: {', '.join(cp['missing'])} missing in the status dir")
        return
    w, c = cp.get("window") or {}, cp.get("captured") or {}
    a(f"How long a new program pays before the bot earns on it. Every program period that started in the "
      f"{w.get('days')} ET days {w.get('from')} to {w.get('to')} (reward_programs.json), against the first hour "
      "we earned on that market inside it (reward_est_hourly_cache.json): the lag in whole hours. What a lag "
      f"cost is MODELLED: the lag x our average hourly reward over the first {EARLY_HOURS} hours we earned. A "
      "lag can be a rule (a fair gate, the crypto near-spot holdout, a wave listing at its relight pass, a "
      "release pause, the 06:45 enroller): read why before calling it a leak.")
    if not c.get("n"):
        a(f"- no captured period in the window ({cp.get('periods', 0):,} started)")
        return
    a(f"- {cp.get('periods', 0):,} periods started; we earned on {c['n']:,}: in the start's own hour "
      f"{c['same_hour']:,} ({_pct(c['same_hour'], c['n'])}), median lag {_h(c.get('median_h'))}, p90 "
      f"{_h(c.get('p90_h'))}. The lag cost about ${c['cost']:,.0f} over the window, ${c['cost_day']:,.2f}/day "
      "(MODELLED).")
    if c.get("top_day"):
        a(f"- The largest start day, {c['top_day']} (ET), carried ${c['top_day_cost']:,.0f} of it "
          f"({_pct(c['top_day_cost'], c['cost'])}); without it ${c['without_top_day']:,.2f}/day. A cost from one start "
          "time is a one-off (a wave's launch night, an outage), not a leak: read the start-time columns first.")
    for k, lab in (("first", "A market's first period"), ("renewal", "A renewal")):
        x = cp.get(k) or {}
        if x.get("n"):
            a(f"  - {lab}: {x['n']:,}, same hour {_pct(x['same_hour'], x['n'])}, median {_h(x.get('median_h'))}, "
              f"cost ${x['cost']:,.0f}")
    d = cp.get("day") or {}
    a(f"- The review day: {d.get('n', 0):,} new periods earned on, {d.get('same_hour', 0):,} in the start's hour, "
      f"cost ${d.get('cost', 0):,.2f}; {d.get('never', 0):,} not earned on yet (counted once a day old).")
    fams = cp.get("families") or []
    if fams:
        a("| Family | Periods earned on | Same hour | Median lag | p90 lag | Lag cost (window) | $/day | "
          "Start times with a cost | Largest one's share |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for f in fams:
            a(f"| {f['family']} | {f['n']:,} | {_pct(f['same_hour'], f['n'])} | {_h(f.get('median_h'))} | "
              f"{_h(f.get('p90_h'))} | ${f['cost']:,.0f} | ${f['cost_day']:,.2f} | {f.get('starts', 0)} | "
              + (f"{_pct(f['top_share'], 1)} ({f['top_start']})" if f.get("top_share") is not None else "-") + " |")
    ser = cp.get("series") or []
    if ser:
        a(f"The {len(ser)} series whose lag cost most (MODELLED):")
        for s in ser:
            one = s.get("starts") == 1 or (s.get("top_share") or 0) >= 0.8
            a(f"- {s['series']} ({s['family']}): {s['n']:,} periods, median {_h(s.get('median_h'))}, max "
              f"{_h(s.get('max_h'))}, cost ${s['cost']:,.0f} (${s['cost_day']:,.2f}/day); "
              f"{s.get('starts', 0)} start time(s) with a cost, "
              + (f"{_pct(s['top_share'], 1)} from {s['top_start']}" if s.get("top_share") is not None else "none")
              + (": ONE-OFF" if one else ""))
    nv = cp.get("never") or {}
    if nv.get("n"):
        a(f"- Never earned on: {nv['n']:,} periods, listed pool ${nv['pool']:,.0f} over their periods (the whole "
          "pool, not a share; coverage or the bot's own choice, step 5's question): "
          + "; ".join(f"{x['family']} {x['n']:,} (${x['pool']:,.0f})" for x in nv.get("families") or []))
    if cp.get("young"):
        a(f"- {cp['young']:,} periods under {YOUNG_HOURS} h old and not earned on yet: left out.")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, here)
    import imm_review as rv
    day = date.fromisoformat(argv[0]) if argv else (datetime.now(ET).date() - timedelta(days=1))
    cp = run(day, rv.STATUS_DIR, rv._fam_key)
    lines: List[str] = []
    render(cp, lines.append)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
