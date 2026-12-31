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

WHY IT WAITED (R-261212-12, Jack 2026-12-14: "Yes"). The lag alone named no cause, so three
runs of the review wrote no capture idea: the skill asks why a lag waited before calling it a
leak. Two more of the bot's own sinks say what held each late hour:
  selection_events_<UTC day>.jsonl  the selection's decision on a market, written at each ~10-min
                                    refresh when it changes ("gone" = left the candidates); a
                                    restart re-emits every candidate
  guard_skips_<UTC day>.jsonl       a guard holding a selected market (enter / clear; hourly
                                    snapshot; a restart re-enters what it still holds)
Each late period's lag, from its start to its first earned hour, is split by time into what held
it: no selection refresh since the start yet, not a selection candidate, a selection decision
other than selected (payout_floor, extreme_mid, admit_pending, ...; a cutoff with the stop the
bot names for it: its wave list's, Vercel's, Zillow's ...), a guard holding the selected market (vercel_fair, league_live, ...), selected with no guard logged, no refresh for
45 min (the bot down) or no record. The lag's cost is shared out by those times (MODELLED, like
the cost); the family and series lines say what mostly held them. The sinks are read byte-wise
(28 days of selection events run near 2 GB). IMM_REVIEW_CAPTURE_GUARDS=0 turns it off.

EACH FAMILY'S OWN SLOW SERIES (R-261210-13). The series list is cut book-wide, so one launch
night can fill it and a family whose lag recurs over many small start times had no series
named. After it, each family's own series over FAMILY_SERIES_MIN_DAY $/day (at most
FAMILY_SERIES of them) and the rest of the family in one figure, so a family's lines sum to
its row in the table. A family over FAMILY_ALWAYS_DAY $/day whose lag is spread so thin that
no series is over the bar shows its FAMILY_ALWAYS costliest. IMM_CAPTURE_FAMILY_SERIES=0
turns it off.

Both files are read one top-level entry at a time (iter_top): reward_programs.json
is ~90 MB and the box runs the bot beside the review; a whole json.load of both
would hold about a gigabyte. IMM_REVIEW_CAPTURE=0 turns the section off.

  python imm_capture.py [YYYY-MM-DD]     # print the section for a review day
"""

import bisect
import gzip
import json
import os
import statistics
import sys
import time as _time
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
FAMILY_SERIES_ENV = "IMM_CAPTURE_FAMILY_SERIES"
FAMILY_SERIES = 5                    # a family's own series shown, at most (R-261210-13)
FAMILY_SERIES_MIN_DAY = 1.0          # and only those over this lag cost, $/day
FAMILY_ALWAYS_DAY = 2.0              # ...but a family over this shows some whatever they cost
FAMILY_ALWAYS = 3                    # its costliest, this many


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


def _family_series(fam: Dict[str, List[dict]], order: List[str], days: float) -> List[dict]:
    """Each family's own series over FAMILY_SERIES_MIN_DAY $/day by lag cost, at most
    FAMILY_SERIES, and "others" (the rest of its series in one figure): the two sum to the
    family's row. With none over the bar, a family over FAMILY_ALWAYS_DAY shows its
    FAMILY_ALWAYS costliest and any other is left out."""
    out = []
    for f in order:
        by: Dict[str, List[dict]] = defaultdict(list)
        for r in fam[f]:
            by[r["series"]].append(r)
        ser = sorted(({"series": s, "family": f, **_stats(xs, days)} for s, xs in by.items()),
                     key=lambda x: -x["cost"])
        top = [x for x in ser if x["cost_day"] > FAMILY_SERIES_MIN_DAY][:FAMILY_SERIES]
        if not top and sum(x["cost"] for x in ser) / days > FAMILY_ALWAYS_DAY:
            top = [x for x in ser if x["cost"] > 0][:FAMILY_ALWAYS]
        if not top:
            continue
        for x in top:
            x["held_by"] = _top_reason(by.pop(x["series"]))
        rest = [r for xs in by.values() for r in xs]
        cost = sum(r["cost"] for r in rest)
        out.append({"family": f, "series": top,
                    "others": {"series": len(by), "n": len(rest), "cost": round(cost, 2),
                               "cost_day": round(cost / days, 2)}})
    return out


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
    out["families"] = sorted(({"family": f, **_stats(xs, days), "held_by": _top_reason(xs)}
                              for f, xs in fam.items()), key=lambda x: -x["cost"])
    out["series"] = sorted(({"series": s, "family": xs[0]["f"], **_stats(xs, days), "held_by": _top_reason(xs)}
                            for s, xs in ser.items()), key=lambda x: -x["cost"])[:TOP_SERIES]
    # that cut is book-wide: a family of many small recurring lags had no series named (R-261210-13)
    if os.environ.get(FAMILY_SERIES_ENV, "1") != "0":
        fs = _family_series(fam, [x["family"] for x in out["families"]], days)
        if fs:
            out["family_series"] = fs
    hs = held_summary(cap, days)
    if hs:
        out["held"] = hs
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
    rows = measure(periods, hours, end, fam_of)
    scan = None
    if os.environ.get(GUARDS_ENV, "1") != "0":
        try:
            scan = attribute(rows, status_dir)
        except Exception as e:                  # the lag stands without its reasons
            scan = {"error": f"{type(e).__name__}: {e}"}
            for r in rows:
                r.pop("held", None)
    out = summarize(rows, day, days)
    if scan is not None:
        out.setdefault("held", {})["scan"] = scan
    return out


# --- why it waited (R-261212-12) -----------------------------------------------------
GUARDS_ENV = "IMM_REVIEW_CAPTURE_GUARDS"
EVENTS_PREFIX = "selection_events"   # change-driven: a market's selection decision when it changes
GUARD_PREFIX = "guard_skips"         # change-driven: a guard holding a selected market (enter / clear)
SCAN_LEAD_DAYS = 3                   # read this far before the first late period: the state at its start
REFRESH_GAP_S = 45 * 60              # the selection refreshes every ~10 min; no row for 45 min = down
TOP_HELD = 14
HELD_SERIES = 3
UNNAMED = ("selected", "no_data")    # not a named reason (the share the review's metric reads)
# "Not a selection candidate" is three different things, split since R-261229-18 (Jack 2026-12-31:
# "Do 1,2"): on 12/29 it was $10.13/day of lag under one label none of whose causes fitted its
# top series. The bot logs a decision only for a market that reached its screen, so for one that
# never did (absent:never) its own sinks cannot say which gate stopped it: imm_why.py can.
ABSENT_NEVER, ABSENT_RESTART, ABSENT_GONE = "absent:never", "absent:restart", "absent:gone:"
REASON_TEXT = {
    "pass_wait": "no selection refresh since the start yet",
    ABSENT_NEVER: "never a candidate up to then (not enrolled, not allowed, or stopped before the screen)",
    ABSENT_RESTART: "a candidate until a restart whose first refresh did not name it",
    "selected": "selected, no guard logged (quoted and earned nothing, or a gate the guard log does not record)",
    "no_pass": "no selection refresh for 45 min+ (the bot down or restarting)",
    "no_data": "no record (no file for the day, or no row for the market since the read began)",
}
REASON_SHORT = {"pass_wait": "first refresh", ABSENT_NEVER: "never a candidate",
                ABSENT_RESTART: "not named after a restart", "selected": "selected, no guard",
                "no_pass": "no refresh (bot down)", "no_data": "no record"}


def _reason(k: str, short: bool = False) -> str:
    if k.startswith("sel:cutoff:"):
        return f"selection: cutoff ({k[11:]})"
    if k.startswith("sel:"):
        return f"selection: {k[4:]}"
    if k.startswith("guard:"):
        return f"guard: {k[6:]}"
    if k.startswith(ABSENT_GONE):            # its program lapsed, or a gate before the screen closed on it
        d = _reason("sel:" + k[len(ABSENT_GONE):])[len("selection: "):]
        return f"left after {d}" if short else f"left the candidates; the last decision on it was {d}"
    return (REASON_SHORT if short else REASON_TEXT).get(k, k)


def _sink_path(status_dir: str, prefix: str, d: date) -> Optional[str]:
    p = os.path.join(status_dir, f"{prefix}_{d.isoformat()}.jsonl")
    for q in (p, p + ".gz"):
        if os.path.exists(q):
            return q
    return None


def _rows(path: str) -> Iterator[bytes]:
    op = gzip.open if path.endswith(".gz") else open
    with op(path, "rb") as fh:
        for line in fh:
            yield line


def _field(line: bytes, key: bytes, last: bool = False) -> Optional[str]:
    """The string value of `key` (b'"name": "') in a sink row, read without parsing the
    row (28 days of these sinks run to gigabytes): its first occurrence, or its last.
    None when the key is missing or null."""
    i = line.rfind(key) if last else line.find(key)
    if i < 0:
        return None
    i += len(key)
    j = line.find(b'"', i)
    return line[i:j].decode("utf-8", "replace") if j >= i else None


def _clock() -> Callable[[Optional[str]], Optional[float]]:
    """Epoch seconds of a sink ts string; each distinct string parsed once."""
    seen: Dict[str, Optional[float]] = {}

    def f(s: Optional[str]) -> Optional[float]:
        if s is None:
            return None
        if s not in seen:
            seen[s] = _ts(s)
        return seen[s]
    return f


def _days(t0: float, t1: float) -> List[date]:
    d0 = datetime.fromtimestamp(t0, timezone.utc).date()
    d1 = datetime.fromtimestamp(t1, timezone.utc).date()
    return [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]


def _dix(d: date) -> int:
    return (d - date(1970, 1, 1)).days


def read_selection(status_dir: str, need: set, t0: float, t1: float) -> dict:
    """The selection's decision on each market in `need`, from selection_events_<UTC
    day>.jsonl: one row per market whose decision changed at a refresh (~10 min);
    "gone" = it left the candidates (kept as "absent:gone:<its last decision>"). A new
    run_id re-emits every candidate at its first refresh, so a market that refresh does
    not name is no candidate from then ("absent:restart").
    {"refresh": sorted refresh times, "trans": {market: [(ts, decision | "absent:...")]},
     "resets": [restart ts], "days": {UTC day index read}, "files", "runs"}."""
    clock = _clock()
    refresh: set = set()
    trans: Dict[str, List[Tuple[float, str]]] = defaultdict(list)
    cur: Dict[str, str] = {}
    resets: List[float] = []
    days: set = set()
    runs: set = set()
    files = 0
    run = None
    pend: List = []                          # [T, markets the new run has not named yet]

    def settle(now: float) -> None:
        if pend and now > pend[0]:
            T, left = pend
            for t in left:
                if not cur.get(t, "").startswith("absent"):
                    cur[t] = ABSENT_RESTART
                    trans[t].append((T, ABSENT_RESTART))
            pend.clear()

    for d in _days(t0, t1):
        path = _sink_path(status_dir, EVENTS_PREFIX, d)
        if not path:
            continue
        files += 1
        days.add(_dix(d))
        for line in _rows(path):
            ts = clock(_field(line, b'"ts": "'))
            if ts is None:
                continue
            settle(ts)
            rid = _field(line, b'"run_id": "', last=True)
            if rid and rid != run:
                if run is not None:
                    resets.append(ts)
                    pend[:] = [ts, {t for t, v in cur.items() if not v.startswith("absent")}]
                run = rid
                runs.add(rid)
            refresh.add(ts)
            t = _field(line, b'"ticker": "')
            if t not in need:
                continue
            dec = _field(line, b'"decision": "') or "gone"
            if dec == "gone":
                was = cur.get(t) or _field(line, b'"prev": "') or "no row"
                dec = was if was.startswith("absent") else ABSENT_GONE + was
            elif dec == "cutoff":               # which stop: its wave list's, Vercel's, Zillow's ...
                src = _field(line, b'"cutoff_src": "')
                if src:
                    dec = "cutoff:" + (src[5:] if src.startswith("stop:") else src)
            if pend and ts == pend[0]:
                pend[1].discard(t)
            if cur.get(t) != dec:
                cur[t] = dec
                trans[t].append((ts, dec))
    settle(float("inf"))
    return {"refresh": sorted(refresh), "trans": dict(trans), "resets": resets, "days": days,
            "files": files, "runs": len(runs)}


def read_guards(status_dir: str, need: set, t0: float, t1: float) -> dict:
    """Guard intervals [(from, to, guard)] per market in `need`, from guard_skips_<UTC
    day>.jsonl: an enter (or the hourly snapshot) opens one, a clear or another guard's
    enter closes it, and a new run_id closes every open one (the new run re-enters what
    it still holds). {"iv": {market: [...]}, "files"}."""
    clock = _clock()
    open_: Dict[str, Tuple[str, float]] = {}
    out: Dict[str, List[Tuple[float, float, str]]] = defaultdict(list)
    files = 0
    run = None

    def close(t: str, at: float) -> None:
        g, since = open_.pop(t)
        if at > since:
            out[t].append((since, at, g))

    for d in _days(t0, t1):
        path = _sink_path(status_dir, GUARD_PREFIX, d)
        if not path:
            continue
        files += 1
        for line in _rows(path):
            ts = clock(_field(line, b'"ts": "'))
            if ts is None:
                continue
            rid = _field(line, b'"run_id": "', last=True)
            if rid and rid != run:
                if run is not None:
                    for t in list(open_):
                        close(t, ts)
                run = rid
            kind = _field(line, b'"kind": "')
            if kind not in ("enter", "snapshot", "clear"):
                continue
            t = _field(line, b'"ticker": "')
            if t not in need:
                continue
            if kind == "clear":
                if t in open_:
                    close(t, ts)
                continue
            g = _field(line, b'"guard": "')
            if not g:
                continue
            o = open_.get(t)
            if o and o[0] == g:
                continue
            if o:
                close(t, ts)
            open_[t] = (g, ts)
    for t in list(open_):
        close(t, t1)
    return {"iv": dict(out), "files": files}


def _state(m: float, start: float, sel: dict, tts: List[float], tr: List[Tuple[float, str]],
           iv: List[Tuple[float, float, str]]) -> str:
    """What held a market at time m of a period that started at `start`."""
    if int(m // 86400) not in sel["days"]:
        return "no_data"
    R = sel["refresh"]
    k = bisect.bisect_right(R, m) - 1
    if k < 0:
        return "no_data"
    if m - R[k] > REFRESH_GAP_S:
        return "no_pass"
    j = bisect.bisect_right(tts, m) - 1
    dec = tr[j][1] if j >= 0 else None
    if dec is None and sel["resets"] and sel["resets"][0] <= m:
        dec = ABSENT_NEVER                  # a restart since the read began named every candidate
    if R[k] < start and dec != "selected":
        return "pass_wait"
    if dec is None:
        return "no_data"
    if dec.startswith("absent"):
        return dec
    if dec != "selected":
        return "sel:" + dec
    for x, y, g in iv:
        if x <= m < y:
            return "guard:" + g
    return "selected"


def held(r: dict, sel: dict, iv: List[Tuple[float, float, str]]) -> Dict[str, float]:
    """{reason: seconds} over a late period's lag: from its start to its first earned hour."""
    a = r["s"]
    b = (int(a // 3600) + (r.get("lag") or 0)) * 3600.0
    if b <= a:
        return {}
    tr = sel["trans"].get(r["t"]) or []
    tts = [x for x, _d in tr]
    iv = [x for x in iv if x[0] < b and x[1] > a]
    R = sel["refresh"]
    pts = {a, b}
    for p in R[bisect.bisect_left(R, a - REFRESH_GAP_S):bisect.bisect_right(R, b)]:
        for z in (p, p + REFRESH_GAP_S):
            if a < z < b:
                pts.add(z)
    for z in tts[bisect.bisect_right(tts, a):bisect.bisect_left(tts, b)]:
        pts.add(z)
    for z in sel["resets"]:
        if a < z < b:
            pts.add(z)
    for x, y, _g in iv:
        for z in (x, y):
            if a < z < b:
                pts.add(z)
    for z in range(int(a // 86400) + 1, int(b // 86400) + 1):
        if a < z * 86400 < b:
            pts.add(z * 86400.0)
    pts = sorted(pts)
    out: Dict[str, float] = defaultdict(float)
    for x, y in zip(pts, pts[1:]):
        out[_state((x + y) / 2, a, sel, tts, tr, iv)] += y - x
    return dict(out)


def attribute(rows: List[dict], status_dir: str) -> dict:
    """Puts r["held"] on every late row (lag over 0) and returns what was read."""
    late = [r for r in rows if r.get("lag")]
    if not late:
        return {"periods": 0}
    t_run = _time.time()
    need = {r["t"] for r in late}
    a0 = min(r["s"] for r in late) - SCAN_LEAD_DAYS * 86400
    b1 = max((int(r["s"] // 3600) + r["lag"]) * 3600.0 for r in late)
    sel = read_selection(status_dir, need, a0, b1)
    if not sel["files"]:
        return {"periods": len(late), "missing": f"no {EVENTS_PREFIX}_*.jsonl"}
    gd = read_guards(status_dir, need, a0, b1)
    for r in late:
        r["held"] = held(r, sel, gd["iv"].get(r["t"]) or [])
    lo = min(r["s"] for r in late)
    gaps = [d.isoformat() for d in _days(lo, b1) if _dix(d) not in sel["days"]]
    return {"periods": len(late), "events_files": sel["files"], "guard_files": gd["files"],
            "runs": sel["runs"], "resets": len(sel["resets"]), "days_missing": gaps,
            "secs": round(_time.time() - t_run, 1)}


def _held_split(rows: List[dict]) -> Dict[str, float]:
    """{reason: $}: each row's lag cost shared out by the time each reason held it."""
    out: Dict[str, float] = defaultdict(float)
    for r in rows:
        h = r.get("held") or {}
        tot = sum(h.values())
        for k, sec in h.items():
            if tot > 0:
                out[k] += r["cost"] * sec / tot
    return out


def _top_reason(rows: List[dict]) -> Optional[dict]:
    sp = _held_split(rows)
    tot = sum(sp.values())
    if tot <= 0:
        return None
    k, v = max(sp.items(), key=lambda kv: kv[1])
    return {"reason": k, "share": round(v / tot, 3)}


def held_summary(cap: List[dict], days: float) -> Optional[dict]:
    rows = [r for r in cap if r.get("held")]
    if not rows:
        return None
    sp = _held_split(rows)
    total = sum(sp.values())
    by_series: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    mostly: Dict[str, int] = defaultdict(int)
    for r in rows:
        h = r["held"]
        tot = sum(h.values())
        mostly[max(h.items(), key=lambda kv: kv[1])[0]] += 1
        for k, sec in h.items():
            if tot > 0:
                by_series[k][r["series"]] += r["cost"] * sec / tot
    reasons = sorted(({"reason": k, "cost": round(v, 2), "cost_day": round(v / days, 2),
                       "share": round(v / total, 3) if total else None, "periods": mostly.get(k, 0),
                       "series": [{"series": s, "cost_day": round(c / days, 2)}
                                  for s, c in sorted(by_series[k].items(), key=lambda kv: -kv[1])[:HELD_SERIES]]}
                      for k, v in sp.items()), key=lambda x: -x["cost"])
    unnamed = sum(v for k, v in sp.items() if k in UNNAMED)
    absent = sum(v for k, v in sp.items() if k.startswith("absent"))
    return {"absent": {"cost_day": round(absent / days, 2), "share": round(absent / total, 3) if total else None},
            "periods": len(rows), "cost": round(total, 2),
            "named_share": round(1 - unnamed / total, 3) if total else None,
            "reasons": reasons[:TOP_HELD], "more": max(0, len(reasons) - TOP_HELD)}


def _h(x) -> str:
    return "n/a" if x is None else (f"{x:.0f} h" if float(x).is_integer() else f"{x:.1f} h")


def _pct(a, b) -> str:
    return f"{100.0 * a / b:.0f}%" if b else "n/a"


def _held_cell(x: dict) -> str:
    hb = x.get("held_by")
    return f"{_reason(hb['reason'], True)} ({_pct(hb['share'], 1)})" if hb else "-"


def _series_line(s: dict, hb_on: bool) -> str:
    one = s.get("starts") == 1 or (s.get("top_share") or 0) >= 0.8
    return (f"- {s['series']} ({s['family']}): {s['n']:,} periods, median {_h(s.get('median_h'))}, max "
            f"{_h(s.get('max_h'))}, cost ${s['cost']:,.0f} (${s['cost_day']:,.2f}/day); "
            f"{s.get('starts', 0)} start time(s) with a cost, "
            + (f"{_pct(s['top_share'], 1)} from {s['top_start']}" if s.get("top_share") is not None else "none")
            + (": ONE-OFF" if one else "")
            + (f"; held by {_held_cell(s)}" if hb_on and s.get("held_by") else ""))


def _render_held(cp: dict, a: Callable[[str], None]) -> None:
    hd = cp.get("held") or {}
    sc = hd.get("scan") or {}
    if sc.get("error"):
        a(f"- Why it waited: ERROR {sc['error']} (the lag above stands; {GUARDS_ENV}=0 turns this part off)")
        return
    if sc.get("missing"):
        a(f"- Why it waited: not read, {sc['missing']} in the status dir")
        return
    if not hd.get("reasons"):
        return
    a(f"Why it waited (R-261212-12; {GUARDS_ENV}=0 turns it off): each late period's lag, from its start to the "
      "first hour we earned, split by time into what the bot's own sinks say held the market: selection_events "
      "(the selection's decision, written at each ~10-min refresh when it changes; a restart re-emits every "
      "candidate) and guard_skips (a guard holding a selected market). The lag's cost is shared out by those "
      f"times (MODELLED). A named reason covers {_pct(hd.get('named_share') or 0, 1)} of the "
      f"${hd.get('cost', 0):,.0f} (not named: selected with no guard logged, and no record). 'Periods' counts "
      "the periods a reason held longest.")
    a("| Held by | Periods | Lag cost (window) | $/day | Share | Top series ($/day) |")
    a("|---|---:|---:|---:|---:|---|")
    for x in hd["reasons"]:
        a(f"| {_reason(x['reason'])} | {x['periods']:,} | ${x['cost']:,.0f} | ${x['cost_day']:,.2f} | "
          f"{_pct(x['share'] or 0, 1)} | "
          + (", ".join(f"{s['series']} ${s['cost_day']:,.2f}" for s in x.get("series") or []) or "-") + " |")
    if hd.get("more"):
        a(f"- {hd['more']} smaller reasons not shown.")
    ab = hd.get("absent") or {}
    if ab.get("cost_day"):
        a(f"- Not a selection candidate, whichever way: ${ab['cost_day']:,.2f}/day ({_pct(ab['share'] or 0, 1)}). "
          "\"Never\" is an enrolment or a gate before the screen, and no sink of the bot's says which "
          "(`python imm_why.py <TICKER>` does); \"left after\" is a market that was being decided on until its "
          "program lapsed or such a gate closed, so for a renewal it is the gap between two programs; \"a restart\" "
          "is the bot coming back without it.")
    if sc:
        miss = sc.get("days_missing") or []
        a(f"- Read {sc.get('events_files', 0)} selection_events and {sc.get('guard_files', 0)} guard_skips day "
          f"files in {sc.get('secs')} s; {sc.get('resets', 0)} restarts re-emitted the selection"
          + (f"; no selection_events file for {', '.join(miss)}" if miss else "") + ".")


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
    hb_on = bool((cp.get("held") or {}).get("reasons"))
    fams = cp.get("families") or []
    if fams:
        a("| Family | Periods earned on | Same hour | Median lag | p90 lag | Lag cost (window) | $/day | "
          "Start times with a cost | Largest one's share |" + (" Mostly held by |" if hb_on else ""))
        a("|---|---:|---:|---:|---:|---:|---:|---:|---|" + ("---|" if hb_on else ""))
        for f in fams:
            a(f"| {f['family']} | {f['n']:,} | {_pct(f['same_hour'], f['n'])} | {_h(f.get('median_h'))} | "
              f"{_h(f.get('p90_h'))} | ${f['cost']:,.0f} | ${f['cost_day']:,.2f} | {f.get('starts', 0)} | "
              + (f"{_pct(f['top_share'], 1)} ({f['top_start']})" if f.get("top_share") is not None else "-") + " |"
              + (f" {_held_cell(f)} |" if hb_on else ""))
    _render_held(cp, a)
    ser = cp.get("series") or []
    if ser:
        a(f"The {len(ser)} series whose lag cost most (MODELLED):")
        for s in ser:
            a(_series_line(s, hb_on))
    fs = cp.get("family_series") or []
    if fs:
        a(f"Each family's own series over ${FAMILY_SERIES_MIN_DAY:,.0f}/day of lag cost, at most {FAMILY_SERIES} a "
          f"family (a family over ${FAMILY_ALWAYS_DAY:,.0f}/day with none that slow: its {FAMILY_ALWAYS} costliest), "
          f"and the rest of the family in one figure (MODELLED; R-261210-13; {FAMILY_SERIES_ENV}=0 turns "
          "it off):")
        for x in fs:
            for s in x["series"]:
                a(_series_line(s, hb_on))
            o = x["others"]
            if o["series"]:
                a(f"  - {x['family']}, its {o['series']:,} other series: {o['n']:,} periods, cost ${o['cost']:,.0f} "
                  f"(${o['cost_day']:,.2f}/day)")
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
