"""The IMM breakers' KEPT SIDES, read directly (Jack 2026-12-13: "1, 2, 4";
item 1: "measure it directly").

Since 2026-12-12 (BREAKER_KEEP_SIDE, 9049cfe) a live sweep-breaker or
tape-trigger trip leaves the side the flow did not hit up where that pays.
Since 2026-12-13 (BREAKER_KEEP_SWEEP_EVENT) the sweep breaker keeps every
market's other side in an event Kalshi does not mark mutually exclusive.
What a kept side adds is the kept side's own outcome: the old pull had it
dark, earning nothing and filling nothing, from the trip to the hold's end
plus the measured return (147 s after a sweep hold, 104 s after a tape
hold). So this reads, for every live trip that kept orders up:
  fills   = our REAL fills on the kept order ids in that window, MEASURED;
            marked at the market's mid in the bot's cycle log 5 min and 4 h
            after each fill, and at the last cycle row read ("to date")
  rewards = the replay's model on the bot's own cycle row before the trip:
            the market's pool x our share x the kept side's part of our
            score, while the hit side still qualifies without us; MODELLED
  takes   = rows that pulled an order a live hold had kept (keep_taken, a
            burst inside a tape pause, a sweep trip inside a tape hold)
Windows of one market's one side that overlap across trips count once; a
take ends its window's rewards. The judged net is rewards + trading marked
4 h after each fill (the replay's basis, pre-registered at +15.5 to +20.8
a day); to date is shown beside it.

The whole book's 7-day before/after cannot see this: the book's day net
swings by about a hundred times the change's size, so a before/after on it
reads noise. The change registry reads the kept-side changes from these days
instead (metric `keep`, and `keep:sweep-other` for the sweep breaker's other
markets).

Every day's result is kept in <status dir>/keep_report/<ET day>.json; a day
is final once its 4 h marks are all in. Read-only on the bot.
  python imm_keep_report.py [--day YYYY-MM-DD] [--days 7] [--json]"""
import argparse
import calendar
import collections
import json
import math
import os
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # noqa: BLE001 -- no tz database: EST, never wrong by more than the hour
    ET = timezone(timedelta(hours=-5))

DELAY = {"sweep": 147.0, "tape": 104.0}   # the old pull's measured return after the hold (12/12)
PRE_SECS = 900.0                          # the cycle row before a trip: at most this old
M5, M4H = 300.0, 4 * 3600.0
CACHE = "keep_report"
MAX_COMPUTE = 2                           # days computed in one run (each ~1 min of cycle log)
METRICS = {"keep": "the breakers' kept sides (imm_keep_report)",
           "keep:sweep-other": "the sweep breaker's kept sides on other markets (imm_keep_report)"}
SUM_KEYS = ("windows", "kept_h", "filled", "ct", "p5", "p4", "pnow", "rew")


def et_bounds(day: date) -> Tuple[float, float]:
    """The ET day as [start, end) epoch seconds."""
    s = datetime(day.year, day.month, day.day, tzinfo=ET)
    e = s + timedelta(days=1)
    return s.timestamp(), datetime(e.year, e.month, e.day, tzinfo=ET).timestamp()


def utc_days(t0: float, t1: float) -> List[str]:
    """The UTC dates (YYYY-MM-DD) from t0 to t1."""
    d = datetime.fromtimestamp(t0, timezone.utc).date()
    end = datetime.fromtimestamp(t1, timezone.utc).date()
    out = []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _jsonl(path: str) -> Iterable[dict]:
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for ln in f:
            try:
                yield json.loads(ln)
            except ValueError:
                continue


def slice_of(kind: str, hit_market: bool, shape: str) -> str:
    return f"{kind} / {'hit market' if hit_market else 'other markets'} / {shape}"


def in_metric(metric: str, sl: str) -> bool:
    """Is the slice `sl` part of the registry metric `metric`?"""
    if metric == "keep:sweep-other":
        return sl.startswith("sweep / other markets")
    return True


def _excl(status_dir: str) -> Dict[str, Optional[bool]]:
    try:
        with open(os.path.join(status_dir, "event_exclusive.json"), encoding="utf-8") as f:
            ev = (json.load(f) or {}).get("events") or {}
        return {k: bool(v.get("x")) for k, v in ev.items() if isinstance(v, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def _shape(ex: Dict[str, Optional[bool]], ev: str) -> str:
    v = ex.get(ev)
    return "unread" if v is None else ("exclusive" if v else "not exclusive")


def read_rows(status_dir: str, t0: float, t1: float) -> Tuple[List[tuple], List[tuple]]:
    """(live trips that kept orders, every row that pulled orders) with ts in
    [t0, t1), from ws_sweep / ws_tape: (ts, kind, row)."""
    trips, pulls = [], []
    for kind in ("sweep", "tape"):
        for d in utc_days(t0, t1):
            for r in _jsonl(os.path.join(status_dir, f"ws_{kind}_{d}.jsonl")):
                ts = r.get("ts") or 0.0
                if not (t0 <= ts < t1):
                    continue
                if r.get("pull"):
                    pulls.append((ts, kind, r))
                if r.get("ev") != "trip" or r.get("mode") != "on" or not r.get("kept"):
                    continue
                if kind == "tape" and r.get("ab") not in (None, "pause"):
                    continue
                trips.append((ts, kind, r))
    trips.sort(key=lambda x: x[0])
    pulls.sort(key=lambda x: x[0])
    return trips, pulls


def _parse_ts(s: str, cache: Dict[str, float]) -> Optional[float]:
    s = s[:19]
    ts = cache.get(s)
    if ts is None:
        try:
            ts = float(calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%S")))
        except ValueError:
            return None
        cache[s] = ts
    return ts


COLS = ("ext_bid", "ext_ask", "yes_depth", "no_depth", "target", "est_frac", "pool_per_day",
        "own_bid_ct", "own_ask_ct")


def cycle_pass(status_dir: str, days: List[str], pre: Dict[str, list],
               mids: Dict[str, list]) -> Tuple[Dict[str, float], float]:
    """One pass over the cycle logs of `days`: the latest row at most PRE_SECS
    before each window's trip (`pre`: ticker -> windows, sets w["pre"]), the
    first mid at or after each mark's time (`mids`: ticker -> [target, fill,
    key]), and every market's last mid. ({ticker: last mid}, last row's ts)."""
    tick = set(pre) | set(mids)
    latest: Dict[str, float] = {}
    last_ts = 0.0
    if not tick:
        return latest, last_ts
    tcache: Dict[str, float] = {}
    for d in days:
        p = os.path.join(status_dir, f"cycle_log_{d}.csv")
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as fh:
            hdr = fh.readline().rstrip("\n").split(",")
            ix = {c: i for i, c in enumerate(hdr)}
            if any(c not in ix for c in COLS):
                continue
            idx = {c: ix[c] for c in COLS}
            for ln in fh:
                a = ln.split(",", 2)
                if len(a) < 3 or a[1] not in tick:
                    continue
                ts = _parse_ts(a[0], tcache)
                if ts is None:
                    continue
                row = ln.rstrip("\n").split(",")
                if len(row) < len(hdr):
                    continue

                def g(c):
                    try:
                        return float(row[idx[c]])
                    except ValueError:
                        return None
                t = a[1]
                last_ts = max(last_ts, ts)
                for w in pre.get(t, ()):
                    if w["ts"] - PRE_SECS <= ts <= w["ts"]:
                        w["pre"] = {c: g(c) for c in COLS}
                b, k = g("ext_bid"), g("ext_ask")
                if b is not None and k is not None and k > 0:
                    mid = (b + k) / 2.0
                    latest[t] = mid
                    for x in mids.get(t, ()):
                        if x[1].get(x[2]) is None and ts >= x[0]:
                            x[1][x[2]] = mid
    return latest, last_ts


def reward(w: dict) -> float:
    """The kept side's modelled reward over its window (the replay's model)."""
    p = w.get("pre")
    if not p:
        return 0.0
    z = lambda c: p.get(c) or 0.0  # noqa: E731
    ydep, ndep, tgt = z("yes_depth"), z("no_depth"), z("target")
    ob, oa = z("own_bid_ct"), z("own_ask_ct")
    s_y = min(1.0, ob / ydep) if ydep > 0 else 0.0
    s_n = min(1.0, oa / ndep) if ndep > 0 else 0.0
    s_k = s_y if w["side"] == "bid" else s_n
    hit_left = (ydep - ob) if w["hit"] == "bid" else (ndep - oa)
    if s_y + s_n <= 0 or tgt <= 0 or hit_left < tgt:
        return 0.0
    return z("pool_per_day") * z("est_frac") * (s_k / (s_y + s_n)) * \
        max(0.0, w["rew_end"] - w["start"]) / 86400.0


def _pnl(f: dict, mark: Optional[float]) -> float:
    if mark is None:
        return 0.0
    px, ct = float(f.get("our_price_cents") or 0.0), float(f.get("count") or 0.0)
    return ((mark - px) if f.get("our_book_side") == "bid" else (px - mark)) * ct / 100.0


def _blank() -> dict:
    return {k: 0.0 for k in SUM_KEYS}


def _add(a: dict, w: dict) -> None:
    a["windows"] += 1
    a["kept_h"] += (w["end"] - w["start"]) / 3600.0
    a["filled"] += bool(w["fills"])
    a["ct"] += w["ct"]
    for k in ("p5", "p4", "pnow", "rew"):
        a[k] += w[k]


def _done(a: dict) -> dict:
    out = {k: round(v, 2) for k, v in a.items()}
    out["net"] = round(a["rew"] + a["p4"], 2)
    out["net_now"] = round(a["rew"] + a["pnow"], 2)
    return out


def day_report(day: date, status_dir: str, fam_of: Callable[[str], str],
               now: Optional[float] = None) -> dict:
    """The kept sides of the ET day `day` (see the module doc)."""
    now = time.time() if now is None else now
    t0, t1 = et_bounds(day)
    ex = _excl(status_dir)
    # an hour before the day too: a hold that ran over midnight can be taken
    # after it, and its window is the earlier day's
    trips, pulls = read_rows(status_dir, t0 - 3600.0, t1)
    kept_by_oid: Dict[str, Tuple[float, float]] = {}       # oid -> (trip ts, hold end)
    for ts, kind, r in trips:
        hold = float(r.get("hold_s") or (600.0 if kind == "sweep" else 60.0))
        for x in r["kept"]:
            kept_by_oid[x[1]] = (ts, ts + hold)
    # takes: a later row that pulled an order a live hold kept
    taken_at: Dict[str, float] = {}
    takes = 0
    for ts, _kind, r in pulls:
        if not (t0 <= ts < t1):
            continue
        hit = [x[1] for x in r["pull"] if x[1] in kept_by_oid
               and kept_by_oid[x[1]][0] < ts <= kept_by_oid[x[1]][1] + 1.0]
        if hit or r.get("took_hit"):
            takes += 1
        for o in hit:
            taken_at.setdefault(o, ts)
    wins: List[dict] = []
    last_end: Dict[Tuple[str, str], float] = {}
    trips_n = collections.Counter()
    kept_orders = 0
    for ts, kind, r in trips:
        if not (t0 <= ts < t1):
            continue
        trips_n[kind] += 1
        kept_orders += len(r["kept"])
        hold = float(r.get("hold_s") or (600.0 if kind == "sweep" else 60.0))
        end = ts + hold + DELAY[kind]
        ev = r.get("event") or ""
        hit = r.get("side") if kind == "sweep" else r.get("hits")
        by = collections.defaultdict(list)
        for x in r["kept"]:
            by[(x[0], x[2])].append(x[1])
        for (t, side), oids in by.items():
            start = max(ts, last_end.get((t, side), 0.0))
            if start >= end:
                continue
            last_end[(t, side)] = end
            tk = [taken_at[o] for o in oids if start <= taken_at.get(o, -1.0) <= end]
            wins.append({"ts": ts, "start": start, "end": end, "rew_end": min(tk) if tk else end,
                         "kind": kind, "event": ev, "t": t, "side": side, "hit": hit,
                         "oids": set(oids), "slice": slice_of(kind, t == r.get("ticker"), _shape(ex, ev)),
                         "fills": []})
    # our fills on kept orders, in their window
    by_oid: Dict[str, List[dict]] = collections.defaultdict(list)
    for w in wins:
        for o in w["oids"]:
            by_oid[o].append(w)
    hi = max([w["end"] for w in wins] + [t1])
    for d in utc_days(t0, hi):
        for f in _jsonl(os.path.join(status_dir, f"fills_{d}.jsonl")):
            for w in by_oid.get(f.get("order_id"), ()):
                if w["start"] <= (f.get("ts") or 0) <= w["end"]:
                    w["fills"].append(f)
                    break
    pre: Dict[str, list] = collections.defaultdict(list)
    mids: Dict[str, list] = collections.defaultdict(list)
    for w in wins:
        pre[w["t"]].append(w)
        for f in w["fills"]:
            for k, dt in (("m5", M5), ("m4h", M4H)):
                mids[f["ticker"]].append([float(f["ts"]) + dt, f, k])
    latest, last_ts = cycle_pass(status_dir, utc_days(t0 - PRE_SECS, hi + M4H), pre, mids)
    tot, sl, fam = _blank(), collections.defaultdict(_blank), collections.defaultdict(_blank)
    evt = collections.defaultdict(_blank)
    no_row = 0
    for w in wins:
        no_row += "pre" not in w
        w["ct"] = sum(float(f.get("count") or 0.0) for f in w["fills"])
        w["p5"] = sum(_pnl(f, f.get("m5")) for f in w["fills"])
        w["p4"] = sum(_pnl(f, f["m4h"] if f.get("m4h") is not None else latest.get(f["ticker"]))
                      for f in w["fills"])
        w["pnow"] = sum(_pnl(f, latest.get(f["ticker"])) for f in w["fills"])
        w["rew"] = reward(w)
        for a in (tot, sl[w["slice"]], fam[fam_of(w["t"])], evt[w["event"]]):
            _add(a, w)
    # final once every window's fills have their 4 h mark in the cycle log
    final = now >= max([t1] + [w["end"] for w in wins]) + M4H + 1800.0
    by_metric = {m: _done(_sum(v for k, v in sl.items() if in_metric(m, k))) for m in METRICS}
    evs = sorted(((k, _done(v)) for k, v in evt.items()), key=lambda kv: kv[1]["net"])
    return {"day": day.isoformat(), "final": bool(final), "computed_at": round(now),
            "marks_to": round(last_ts), "trips": dict(trips_n), "kept_orders": kept_orders,
            "takes": takes, "taken_orders": len([o for o, ts in taken_at.items() if t0 <= ts < t1]),
            "no_row": no_row, "total": _done(tot),
            "slices": {k: _done(v) for k, v in sorted(sl.items())},
            "families": {k: _done(v) for k, v in sorted(fam.items(), key=lambda kv: kv[1]["rew"] + kv[1]["p4"])},
            "metrics": by_metric,
            "events_worst": [[k, v] for k, v in evs[:5] if v["net"] < 0],
            "events_best": [[k, v] for k, v in evs[::-1][:5] if v["net"] > 0]}


def _sum(rows: Iterable[dict]) -> dict:
    a = _blank()
    for r in rows:
        for k in SUM_KEYS:
            a[k] += r.get(k) or 0.0
    return a


def cache_path(status_dir: str, day: date) -> str:
    return os.path.join(status_dir, CACHE, f"{day.isoformat()}.json")


def load_day(status_dir: str, day: date) -> Optional[dict]:
    try:
        with open(cache_path(status_dir, day), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("day") == day.isoformat() else None
    except (OSError, ValueError):
        return None


def save_day(status_dir: str, d: dict) -> None:
    p = cache_path(status_dir, date.fromisoformat(d["day"]))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=0, sort_keys=True)
    os.replace(tmp, p)


def _has_keeps(status_dir: str, day: date) -> bool:
    """Any live trip row with kept orders in the files that hold the ET day?"""
    t0, t1 = et_bounds(day)
    for kind in ("sweep", "tape"):
        for d in utc_days(t0, t1):
            p = os.path.join(status_dir, f"ws_{kind}_{d}.jsonl")
            if not os.path.exists(p):
                continue
            with open(p, encoding="utf-8") as f:
                for ln in f:
                    if '"kept": [[' not in ln:
                        continue
                    try:
                        if t0 <= float(json.loads(ln).get("ts") or 0.0) < t1:
                            return True
                    except (ValueError, TypeError, AttributeError):
                        continue
    return False


def days_of(status_dir: str, days: List[date], fam_of: Callable[[str], str],
            budget: int = MAX_COMPUTE, force: Optional[date] = None) -> Dict[str, Optional[dict]]:
    """Each day's report: a final one from the cache; otherwise computed
    (`force` always, the rest up to `budget`, newest first) and cached. A day
    with no kept orders is an empty report without a read; a day left over
    the budget is its cached one, or None."""
    out: Dict[str, Optional[dict]] = {}
    for d in sorted(days, reverse=True):
        c = load_day(status_dir, d)
        if c is not None and c.get("final") and d != force:
            out[d.isoformat()] = c
            continue
        if d != force and _has_keeps(status_dir, d):
            if budget <= 0:
                out[d.isoformat()] = c
                continue
            budget -= 1
        r = day_report(d, status_dir, fam_of)
        save_day(status_dir, r)
        out[d.isoformat()] = r
    return out


def daily_values(status_dir: str, days: List[date], metric: str) -> Dict[str, Optional[dict]]:
    """For the change registry: each day's {net, rew, pnl, fills, cts} of
    `metric`'s slices, from the cache only (None: not read yet)."""
    out: Dict[str, Optional[dict]] = {}
    for d in days:
        c = load_day(status_dir, d)
        m = ((c or {}).get("metrics") or {}).get(metric)
        out[d.isoformat()] = None if m is None else {
            "net": m["net"], "rew": m["rew"], "pnl": m["p4"], "fills": m["filled"], "cts": m["ct"],
            "rest": 0.0, "markets": m["windows"], "final": bool(c.get("final"))}
    return out


def sign_flip_p(xs: List[float]) -> Optional[float]:
    """Two-sided exact sign-flip p that the days' mean is 0 (n <= 16), else
    a normal approximation."""
    n = len(xs)
    if n < 2:
        return None
    obs = abs(sum(xs))
    if n <= 16:
        hit = 0
        for m in range(1 << n):
            s = sum(-x if (m >> i) & 1 else x for i, x in enumerate(xs))
            hit += abs(s) >= obs - 1e-9
        return round(hit / float(1 << n), 4)
    sd = statistics.pstdev(xs)
    if sd <= 0:
        return 0.0 if obs > 0 else 1.0
    z = (obs / n) / (sd / math.sqrt(n))
    return round(math.erfc(z / math.sqrt(2)), 4)


def mde1(xs: List[float]) -> Optional[float]:
    """The smallest mean a/day these days can tell from 0 (80% power, 5%)."""
    if len(xs) < 2:
        return None
    sd = statistics.stdev(xs)
    return round(2.8 * sd / math.sqrt(len(xs)), 2) if sd > 0 else None


def t1(xs: List[float]) -> Optional[float]:
    if len(xs) < 2:
        return None
    sd = statistics.stdev(xs)
    return None if sd <= 0 else round(statistics.mean(xs) / (sd / math.sqrt(len(xs))), 2)


def run(day: date, status_dir: str, fam_of: Callable[[str], str], days: int = 7) -> dict:
    """The review's section 3c: the review day computed fresh, and the days
    before it to `days` from the cache (up to MAX_COMPUTE computed)."""
    want = [day - timedelta(days=i) for i in range(days)]
    got = days_of(status_dir, want, fam_of, force=day)
    rows = [got[d.isoformat()] for d in sorted(want) if got.get(d.isoformat())]
    live = [r for r in rows if r.get("kept_orders")]
    trail = {}
    for m in METRICS:
        xs = [r["metrics"][m]["net"] for r in live]
        trail[m] = {"days": len(xs), "sum": round(sum(xs), 2),
                    "mean": round(statistics.mean(xs), 2) if xs else None,
                    "t": t1(xs), "p": sign_flip_p(xs), "mde": mde1(xs)}
    return {"day": got.get(day.isoformat()), "rows": rows, "trail": trail,
            "missing": [d.isoformat() for d in sorted(want) if not got.get(d.isoformat())]}


def _u(x) -> str:
    try:
        return f"{float(x):+,.2f}"
    except (TypeError, ValueError):
        return "n/a"


def render(d: dict, a: Callable[[str], None]) -> None:
    a("\n## 3c. Kept sides of the breakers")
    a("What the breakers' kept sides earned and lost: since 12/12 a live sweep or tape trip leaves the side the "
      "flow did not hit up where it pays (BREAKER_KEEP_SIDE; the sweep keeps every market's other side in an "
      "event not exclusive since 12/13, BREAKER_KEEP_SWEEP_EVENT). The old pull had those orders dark, so their "
      "own outcome is the change's value. Fills MEASURED, marked at the cycle log's mid; rewards MODELLED. "
      "Net = rewards + trading marked 4 h after each fill (the replay's basis; it expected +15.5 to +20.8 a day). "
      "The registry reads the kept-side changes from these days (metric keep / keep:sweep-other).")
    r = d.get("day") or {}
    if not r:
        a("- No report for the review day.")
        return
    if not r.get("kept_orders"):
        a(f"- {r.get('day')}: no live trip kept an order up.")
    else:
        tt = r.get("total") or {}
        tr = r.get("trips") or {}
        a(f"- {r['day']}{'' if r.get('final') else ' (4 h marks not all in yet)'}: "
          f"{tr.get('sweep', 0)} sweep and {tr.get('tape', 0)} tape trips kept {r['kept_orders']} orders up; "
          f"{r.get('takes', 0)} later trips took a kept side ({r.get('taken_orders', 0)} orders pulled). "
          f"Net {_u(tt.get('net'))} = rewards {_u(tt.get('rew'))} + trading {_u(tt.get('p4'))} at 4 h "
          f"(at 5 min {_u(tt.get('p5'))}; to date {_u(tt.get('pnow'))}); fills {tt.get('ct', 0):,.0f} contracts "
          f"in {tt.get('filled', 0):.0f} of {tt.get('windows', 0):.0f} windows. Cycle rows missing for "
          f"{r.get('no_row', 0)} windows (no reward counted).")
        a("| Slice | Windows | Kept h | Filled | Contracts | 5 min | 4 h | To date | Rewards | Net (4 h) |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for k, v in (r.get("slices") or {}).items():
            a(f"| {k} | {v['windows']:.0f} | {v['kept_h']:.1f} | {v['filled']:.0f} | {v['ct']:,.0f} | "
              f"{_u(v['p5'])} | {_u(v['p4'])} | {_u(v['pnow'])} | {_u(v['rew'])} | {_u(v['net'])} |")
        fams = [(k, v) for k, v in (r.get("families") or {}).items() if v["ct"] or abs(v["net"]) >= 0.5]
        if fams:
            a("- By family (net at 4 h; fills): " + "; ".join(
                f"{k} {_u(v['net'])} ({v['ct']:,.0f} ct)" for k, v in fams[:6]) +
              (" ... " + "; ".join(f"{k} {_u(v['net'])}" for k, v in fams[-3:]) if len(fams) > 9 else ""))
        for lab, key in (("Worst events", "events_worst"), ("Best events", "events_best")):
            if r.get(key):
                a(f"- {lab}: " + "; ".join(f"{k} {_u(v['net'])} (rewards {_u(v['rew'])}, {v['ct']:,.0f} ct)"
                                           for k, v in r[key]))
    rows = d.get("rows") or []
    if rows:
        a("| ET day | Trips kept | Takes | Contracts | Rewards | Trading 4 h | Net | Sweep other markets | Final |")
        a("|---|---:|---:|---:|---:|---:|---:|---:|---|")
        for x in rows:
            tt = x.get("total") or {}
            so = (x.get("metrics") or {}).get("keep:sweep-other") or {}
            a(f"| {x['day']} | {sum((x.get('trips') or {}).values())} | {x.get('takes', 0)} | "
              f"{tt.get('ct', 0):,.0f} | {_u(tt.get('rew'))} | {_u(tt.get('p4'))} | {_u(tt.get('net'))} | "
              f"{_u(so.get('net'))} | {'yes' if x.get('final') else 'no'} |")
    for m, lab in (("keep", "all kept sides"), ("keep:sweep-other", "the sweep's other markets")):
        t = (d.get("trail") or {}).get(m) or {}
        if t.get("days"):
            a(f"- {lab}, the days above with keeps: {t['days']} days, {_u(t['sum'])} in all, {_u(t['mean'])} a day "
              f"(t {t.get('t')}; sign-flip p {t.get('p')}; can tell from 0 only past +/-{t.get('mde')} a day).")
    if d.get("missing"):
        a(f"- Not read yet (the run computes {MAX_COMPUTE} days at most): {', '.join(d['missing'])}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--day", help="ET day (default: yesterday)")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import imm_review as rv
    day = date.fromisoformat(a.day) if a.day else datetime.now(ET).date() - timedelta(days=1)
    d = run(day, rv.STATUS_DIR, rv._fam_key, a.days)
    if a.json:
        print(json.dumps(d, indent=1, default=str))
    else:
        render(d, print)
    return 0


if __name__ == "__main__":
    sys.exit(main())
