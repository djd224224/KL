#!/usr/bin/env python3
"""The toxic-fill live A/Bs' score (incentive_mm TOX_PAUSE / TOX_HALVE, Jack
2026-12-15: "Yes, build it", on the test plan of the 12/14-15 toxic-fill
study). The rule it applies is PREREGISTRATION_TOX_AB.md, written before the
switch-on.

ENDED 2027-01-01 (Jack: "End the toxic fill pause AB and Book-move halving AB
test and turn both on 100%"), before either read day: no verdict. Every unit is
treated since, with no controls, so nothing after ENDED can be scored: a score
stops there, and the review and the digest show neither test any more.

Two tests, each unit drawn on its own (a hash), the bot's lines in
tox_ab_<UTC date>.jsonl:

  pause  a window on a side after our maker fill (3 families). PAUSE: that side
         dark from fill + 60 s to fill + 61 min. CONTROL: logged only.
  halve  an episode on a side whose mid moved (5 min: >0.5c toward, 2c+ away).
         HALVE: its non-pad size x0.5 until 5 min after the move. CONTROL: logged.

Per unit:
  fills    the mark-outs of our maker, non-pad fills on the unit's market and
           side (+ = the fills made money) at 5 min, 30 min and 4 h: the bot's
           marks log, the first mark 5-15 min / 30-45 min / 4h-4h15 after the
           fill, as the study measured them. A pause unit counts its fills from
           fill + 60 s to POST_S after its window (spans may overlap the next
           window's: the first fill after a window opens the next one); an
           episode counts its fills from its start to its close.
  forgone  treated units only, the bot's model of the reward given up x
           REWARD_X: the market's est $/day (logged at the open) / 2 (one side)
           x the time dark (the bot's own pull and close times), or, for a
           halving, x (1 - 0.5^0.55) x the time cut.
  value    fills - forgone

effect = (mean value treated - mean value control) x units a day: what treating
every unit would add a day. 90% CI: a bootstrap over UTC days. The 4 h view is
primary, 30 min secondary. Verdicts, per test:

  STOP          any day: the treated units trail the controls by STOP_USD at
                4 h; or (7+ days) the reward the treated units gave up, measured
                by the bot's live share estimate against the controls, is more
                than REWARD_X x the model with its CI's lower end too; or (day
                HARM_DAYS+) the 4 h effect's CI lies below $0
  RUNNING       before MIN_DAYS (pause 28, halve 42)
  GO            the 4 h effect > 0, its CI's lower end > 0, and 30 min >= 0
  NO-GO         the 4 h effect <= 0
  INCONCLUSIVE  otherwise (Jack's call: run on, or drop it)
  ENDED         scored through the day Jack ended both (ENDED): no verdict

Also read: without the top TOP_EVENTS events each way, the held units apart,
the contracts filled (treated / control), the 30 minutes after a pause, the
arm shares and the draws recomputed from the lines.

Days are scored one at a time and cached (tox_ab_day_cache.json in the
folder) once FINAL_AFTER_S past their end, so the morning card and the review
each read only the newest day's logs. Read-only otherwise: no Kalshi call,
nothing in the bot touched. Writes tox_ab_report_<ET date>.md (+ .json).

  python imm_tox_ab_report.py [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--dir DIR]
"""
import argparse
import collections
import hashlib
import json
import os
import random
import sys
from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone

import imm_logfiles

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:                                  # pragma: no cover
    ET = timezone(timedelta(hours=-5))

DEFAULT_DIR = r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm"
START = date(2026, 12, 15)          # built that day: nothing before it
ENDED = date(2027, 1, 1)            # the last UTC day with a coin flip (both on for every unit since)
TESTS = ("pause", "halve")
TREAT = {"pause": "pause", "halve": "halve"}
LABEL = {"pause": "Toxic-fill pause A/B", "halve": "Book-move halving A/B"}
KEY = {"pause": "tox-pause", "halve": "tox-halve"}
HZ = (("5m", 300.0, 600.0), ("30m", 1800.0, 900.0), ("4h", 14400.0, 900.0))
HN = tuple(h for h, _s, _l in HZ)
POST_S = 1800.0                     # a pause unit's fills run 30 min past its window
REWARD_X = 1.25                     # the forgone reward at 1.25x the model
REWARD_ELASTICITY = 0.55            # reward ~ size^0.55 (the 12/06 size test)
HALVE_FACTOR = 0.5
STOP_USD = 150.0
MIN_DAYS = {"pause": 28, "halve": 42}
MAX_DAYS = {"pause": 28, "halve": 56}     # the halving may run on to 56 (Jack's call)
HARM_DAYS = 21
REWARD_CHECK_DAYS = 7
HALVE_MAX_S = 6 * 3600.0            # an episode with no close and no later boot ends here
FINAL_AFTER_S = 10.5 * 3600.0       # a day is final this long after it ends (closes, 4 h marks)
BOOT_N = 2000
SEED = 20261215
TOP_EVENTS = 5
CACHE_NAME = "tox_ab_day_cache.json"
CACHE_V = 1
PARAMS = {"post_s": POST_S, "reward_x": REWARD_X, "elasticity": REWARD_ELASTICITY,
          "factor": HALVE_FACTOR, "hz": [list(x) for x in HZ], "halve_max_s": HALVE_MAX_S}
_SIDE = {("yes", "buy"): "bid", ("no", "sell"): "bid", ("yes", "sell"): "ask", ("no", "buy"): "ask"}


def _days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def _day(ts) -> date:
    return datetime.fromtimestamp(float(ts), timezone.utc).date()


def _f(x, default=0.0) -> float:
    try:
        return float(x) if x is not None else default
    except (TypeError, ValueError):
        return default


def draw_of(hkey: str, salt: str) -> float:
    """incentive_mm.tox_ab_draw's u, recomputed for the audit."""
    h = hashlib.sha256(f"{hkey}|{salt}".encode("utf-8")).hexdigest()
    return int(h[:13], 16) / float(16 ** 13)


def _jsonl(path):
    p = imm_logfiles.resolve(path)
    if not os.path.exists(p):
        return
    with imm_logfiles.open_text(p) as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def sink_days(d: str):
    """The UTC days with a tox_ab file."""
    return [date.fromisoformat(day) for day, _p in imm_logfiles.day_files(d, "tox_ab", "jsonl")]


# ---- one day's units ------------------------------------------------------

def units_of(lines, day: date) -> dict:
    """{test: [unit]} for the units that opened on UTC `day`, from the lines of
    that day and the next: each unit the open line, its close line (if any)
    and its span end. A pause unit's extensions move its window's end; an
    episode with no close ends at the first boot line after it began (the bot
    restarted: the episode ended there), else HALVE_MAX_S after it began."""
    boots = sorted(_f(r.get("ts")) for r in lines if r.get("ab") == "boot")
    got = {"pause": {}, "halve": {}}
    for r in lines:
        ab, ev, k = r.get("ab"), r.get("ev"), r.get("hkey")
        if ab not in got or not k:
            continue
        if ev == "open":
            got[ab][k] = {"open": r, "close": None, "until": _f(r.get("until"))}
        elif k in got[ab]:
            u = got[ab][k]
            if ev == "extend":
                u["until"] = max(u["until"], _f(r.get("until")))
            elif ev == "close" and u["close"] is None:
                u["close"] = r
    out = {"pause": [], "halve": []}
    for test in TESTS:
        for k, u in got[test].items():
            o, c = u["open"], u["close"]
            t0 = _f(o.get("fill_ts") if test == "pause" else o.get("ts"))
            if _day(t0) != day:
                continue
            u.update(key=k, t0=t0, ticker=o.get("ticker"), side=o.get("side"),
                     arm=o.get("arm"), mode=o.get("mode"))
            if test == "pause":
                a = _f(o.get("window_at"), t0 + 60.0)
                end = u["until"]
                if c is not None and c.get("reason") == "off":
                    end = min(end, _f(c.get("ts"), end))
                u.update(a=a, end=end)
            else:
                if c is not None:
                    end = _f(c.get("ts"))
                else:
                    later = [b for b in boots if b > t0]
                    end = later[0] if later else t0 + HALVE_MAX_S
                u.update(a=t0, end=min(end, t0 + HALVE_MAX_S))
            out[test].append(u)
    # A pause unit's span runs POST_S past its window, NOT cut at the side's
    # next window: the first fill after a window always opens the next one, so
    # a cut would leave every "30 min after" empty by construction. Spans may
    # overlap; the next unit's arm is drawn on its own, so the overlap adds
    # noise to each unit's read, not bias (the bootstrap over days carries it).
    for u in out["pause"]:
        u["span_end"] = u["end"] + POST_S
    for u in out["halve"]:
        u["span_end"] = u["end"]
    return out


def load_fills(d: str, days) -> dict:
    """(ticker, side) -> [(ts, fill_id, our price c, contracts)]: our maker,
    non-pad fills, once per fill_id, by ts."""
    by = collections.defaultdict(list)
    seen = set()
    for day in days:
        for r in _jsonl(os.path.join(d, f"fills_{day.isoformat()}.jsonl")):
            fid, t = r.get("fill_id"), r.get("ticker")
            if r.get("is_taker") or r.get("is_pad") or not t or not fid or fid in seen:
                continue
            seen.add(fid)
            side = r.get("our_book_side") or _SIDE.get((r.get("side"), r.get("action")))
            px = r.get("our_price_cents")
            px = r.get("yes_price_cents") if px is None else px
            if side not in ("bid", "ask") or px is None:
                continue
            by[(t, side)].append((_f(r.get("ts")), str(fid), float(px), _f(r.get("count"))))
    for v in by.values():
        v.sort()
    return by


def markouts(d: str, fills: dict, days) -> dict:
    """{fill_id: [5m, 30m, 4h]}: each fill's mark-out in $ (+ = ours), None
    where the marks log has no mark in the horizon's window. One streaming
    pass over the marks logs of `days`; a line is parsed only when its market
    has a horizon due."""
    info, need = {}, collections.defaultdict(list)
    for (t, side), rows in fills.items():
        for ts, fid, px, n in rows:
            info[fid] = (1.0 if side == "bid" else -1.0, px, n)
            for hi, (_h, secs, lag) in enumerate(HZ):
                need[t.encode("utf-8")].append([ts + secs, lag, fid, hi, False])
    out = {fid: [None, None, None] for fid in info}
    if not need:
        return out
    for L in need.values():
        L.sort(key=lambda x: x[0])
    ptr = {k: 0 for k in need}
    tsc = {}
    kt, km = b'"ticker": "', b'"mark_cents": '
    for day in days:
        p = imm_logfiles.resolve(os.path.join(d, f"marks_{day.isoformat()}.jsonl"))
        if not os.path.exists(p):
            continue
        with imm_logfiles.open_bin(p) as fh:
            for line in fh:
                i = line.find(kt)
                if i < 0:
                    continue
                j = line.find(b'"', i + len(kt))
                L = need.get(line[i + len(kt):j])
                if L is None:
                    continue
                t = line[i + len(kt):j]
                k0 = ptr[t]
                if k0 >= len(L):
                    continue
                if not line.startswith(b'{"ts": "'):
                    continue
                e = line.find(b'"', 8)
                tss = line[8:e]
                ts = tsc.get(tss)
                if ts is None:
                    try:
                        ts = datetime.fromisoformat(tss.decode("ascii")).timestamp()
                    except ValueError:
                        continue
                    if len(tsc) > 100000:
                        tsc.clear()
                    tsc[tss] = ts
                if L[k0][0] > ts:
                    continue
                mark = None
                m = line.find(km)
                if m >= 0:
                    s = m + len(km)
                    q = s
                    while q < len(line) and line[q:q + 1] not in (b",", b"}"):
                        q += 1
                    try:
                        mark = float(line[s:q])
                    except ValueError:
                        mark = None
                k = k0
                while k < len(L) and L[k][0] <= ts:
                    tg = L[k]
                    if not tg[4]:
                        if ts > tg[0] + tg[1]:
                            tg[4] = True                    # no mark in its window
                        elif mark is not None:
                            sgn, px, n = info[tg[2]]
                            out[tg[2]][tg[3]] = sgn * (mark - px) * n / 100.0
                            tg[4] = True
                    k += 1
                while ptr[t] < len(L) and L[ptr[t]][4]:
                    ptr[t] += 1
    return out


def _arm() -> dict:
    return {"n": 0, "v": [0.0, 0.0, 0.0], "unm": [0, 0, 0], "fills": 0, "ct": 0.0,
            "forgone": 0.0, "model": 0.0, "rate": 0.0, "rate_n": 0, "held": 0,
            "nh": 0, "vh": [0.0, 0.0, 0.0], "post": [0.0, 0.0, 0.0], "post_fills": 0,
            "time_s": 0.0, "est_missing": 0, "no_close": 0}


def _blank() -> dict:
    return {"T": _arm(), "C": _arm(), "events": {}, "fams": {}, "other": 0,
            "bad_draws": 0, "treated_draws": 0, "draws": 0, "frac": None}


def day_agg(d: str, day: date) -> dict:
    """{test: the day's aggregate}: per arm (T treated, C control) the units,
    their value sums at each horizon, the fills, the forgone reward and its
    model, the measured reward, the held units, the post-window fills; per
    event and family the units and 4 h value; the draw checks."""
    two = [day, day + timedelta(days=1)]
    lines = []
    for x in two:
        lines.extend(_jsonl(os.path.join(d, f"tox_ab_{x.isoformat()}.jsonl")))
    units = units_of(lines, day)
    out = {t: _blank() for t in TESTS}
    if not units["pause"] and not units["halve"]:
        return out
    fills = load_fills(d, two)
    keys = {(u["ticker"], u["side"]) for t in TESTS for u in units[t]}
    hit, picked = {}, collections.defaultdict(list)
    for test in TESTS:
        for u in units[test]:
            rows = fills.get((u["ticker"], u["side"])) or []
            lo = bisect_left(rows, (u["a"],))
            hi = bisect_left(rows, (u["span_end"],))
            u["fills"] = rows[lo:hi]
            # the 30 min after (a halving's restore: read only, not in its value)
            u["after"] = [] if test == "pause" else \
                rows[hi:bisect_left(rows, (u["end"] + POST_S,))]
            for r in u["fills"] + u["after"]:
                hit[r[1]] = r
    for k in keys:
        for r in fills.get(k) or []:
            if r[1] in hit:
                picked[k].append(r)
    marks = markouts(d, picked, two)
    eff_frac = 1.0 - HALVE_FACTOR ** REWARD_ELASTICITY
    for test in TESTS:
        ag = out[test]
        for u in units[test]:
            o, c = u["open"], u["close"]
            if u["mode"] != "ab" or u["arm"] not in (TREAT[test], "control"):
                ag["other"] += 1
                continue
            ag["draws"] += 1
            ag["frac"] = o.get("frac", ag["frac"])
            arm = "T" if u["arm"] == TREAT[test] else "C"
            ag["treated_draws"] += arm == "T"
            if o.get("u") is not None and o.get("salt"):
                uu = draw_of(u["key"], o["salt"])
                if abs(uu - _f(o["u"])) > 1e-6 or (uu < _f(o.get("frac"), 0.5)) != (arm == "T"):
                    ag["bad_draws"] += 1
            a = ag[arm]
            a["n"] += 1
            val = [0.0, 0.0, 0.0]
            post = [0.0, 0.0, 0.0]
            for ts, fid, _px, n in u["fills"]:
                a["fills"] += 1
                a["ct"] += n
                m = marks.get(fid) or [None, None, None]
                is_post = test == "pause" and ts >= u["end"]
                if is_post:
                    a["post_fills"] += 1
                for hi in range(3):
                    if m[hi] is None:
                        a["unm"][hi] += 1
                        continue
                    val[hi] += m[hi]
                    if is_post:
                        post[hi] += m[hi]
            for _ts, fid, _px, _n in u["after"]:
                a["post_fills"] += 1
                m = marks.get(fid) or [None, None, None]
                for hi in range(3):
                    if m[hi] is not None:
                        post[hi] += m[hi]
            est = o.get("est_day")
            if est is None:
                a["est_missing"] += 1
            est = _f(est)
            model = 0.0
            if test == "pause":
                # dark from the bot's pull (else the window's start) to the
                # cycle that let the side back (its close line), else the end
                stop = (max(_f(c.get("ts")), u["end"])
                        if c is not None and c.get("reason") != "off" else u["end"])
                start = _f(c.get("pull_ts"), u["a"]) if c is not None else u["a"]
                t_s = max(0.0, stop - start) if arm == "T" else 0.0
                model = est / 2.0 * t_s / 86400.0
            else:
                cut_at = None if c is None else c.get("cut_at")
                t_s = max(0.0, u["end"] - _f(cut_at)) if (arm == "T" and cut_at is not None) else 0.0
                model = est / 2.0 * eff_frac * t_s / 86400.0
            a["time_s"] += t_s
            a["model"] += model
            forgone = model * REWARD_X
            a["forgone"] += forgone
            for hi in range(3):
                val[hi] -= forgone
                a["v"][hi] += val[hi]
                a["post"][hi] += post[hi]
            if c is None:
                a["no_close"] += 1
            else:
                a["rate"] += _f(c.get("rate_usd"))
                a["rate_n"] += 1
            if o.get("held"):
                a["held"] += 1
            else:
                a["nh"] += 1
                for hi in range(3):
                    a["vh"][hi] += val[hi]
            for name, key in (("events", o.get("event") or "?"), ("fams", o.get("family") or "?")):
                e = ag[name].setdefault(key, {"T": [0, 0.0], "C": [0, 0.0]})
                e[arm][0] += 1
                e[arm][1] += val[2]
    return out


# ---- the cache ------------------------------------------------------------

def _cache_load(d: str) -> dict:
    try:
        with open(os.path.join(d, CACHE_NAME), encoding="utf-8") as f:
            c = json.load(f)
        if c.get("v") == CACHE_V and c.get("params") == json.loads(json.dumps(PARAMS)):
            return c.get("days") or {}
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def _cache_save(d: str, days: dict) -> None:
    path = os.path.join(d, CACHE_NAME)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": CACHE_V, "params": PARAMS, "days": days}, f)
        os.replace(tmp, path)
    except OSError:
        pass


def day_aggs(d: str, days, now_ts: float = None) -> dict:
    """{iso day: day_agg}, from the cache where the day is final (and caching
    the newly final ones)."""
    now_ts = datetime.now(timezone.utc).timestamp() if now_ts is None else now_ts
    cache = _cache_load(d)
    out, dirty = {}, False
    for day in days:
        iso = day.isoformat()
        if iso in cache:
            out[iso] = cache[iso]
            continue
        ag = day_agg(d, day)
        out[iso] = ag
        end = datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() + 86400.0
        if now_ts >= end + FINAL_AFTER_S:
            cache[iso] = ag
            dirty = True
    if dirty:
        _cache_save(d, cache)
    return out


# ---- the score ------------------------------------------------------------

def _sum_arm(arms) -> dict:
    s = _arm()
    for a in arms:
        for k, v in a.items():
            if isinstance(v, list):
                s[k] = [x + y for x, y in zip(s[k], v)]
            else:
                s[k] += v
    return s


def _mean(a: dict, hi: int, key: str = "v", n: str = "n"):
    return a[key][hi] / a[n] if a[n] else None


def effect_of(aggs, n_days: int, key: str = "v", n: str = "n"):
    """$/day if every unit were treated, per horizon: (mean treated - mean
    control) x units a day; None without both arms."""
    T = _sum_arm(a["T"] for a in aggs)
    C = _sum_arm(a["C"] for a in aggs)
    if not T[n] or not C[n] or n_days <= 0:
        return None
    per_day = (T[n] + C[n]) / float(n_days)
    return {h: (_mean(T, i, key, n) - _mean(C, i, key, n)) * per_day for i, h in enumerate(HN)}


def shortfall_of(aggs):
    """$ the treated units lead (+) or trail (-) the controls at 4 h: (mean
    treated - mean control) x the treated units. The stop rule's number."""
    T = _sum_arm(a["T"] for a in aggs)
    C = _sum_arm(a["C"] for a in aggs)
    if not T["n"] or not C["n"]:
        return None
    return (T["v"][2] / T["n"] - C["v"][2] / C["n"]) * T["n"]


def reward_ratio(aggs):
    """The reward a treated unit gave up, measured (the market's modelled
    rate, our live resting share x its pool, over the unit: mean control -
    mean treated), over the bot's model of it (unscaled); None without both."""
    T = _sum_arm(a["T"] for a in aggs)
    C = _sum_arm(a["C"] for a in aggs)
    if not T["rate_n"] or not C["rate_n"] or not T["n"]:
        return None
    model = T["model"] / T["n"]
    if model <= 0:
        return None
    return (C["rate"] / C["rate_n"] - T["rate"] / T["rate_n"]) / model


def boot(aggs, fn, n=BOOT_N, seed=SEED):
    """90% CI of fn(sample, n_days), the days resampled with replacement (a
    day with no units counts too): {h: (lo, hi)} for a dict fn, else (lo, hi)."""
    if not aggs:
        return None
    rng = random.Random(seed)
    got = collections.defaultdict(list)
    k = len(aggs)
    for _ in range(n):
        smp = [aggs[rng.randrange(k)] for _i in range(k)]
        r = fn(smp, k)
        if r is None:
            continue
        if isinstance(r, dict):
            for h, v in r.items():
                got[h].append(v)
        else:
            got[None].append(r)

    def ci(b):
        b = sorted(b)
        return (b[int(0.05 * len(b))], b[int(0.95 * len(b)) - 1]) if b else (None, None)
    if None in got:
        return ci(got[None])
    return {h: ci(v) for h, v in got.items()} or None


def concentration(aggs, n_days: int, top: int = TOP_EVENTS):
    """The 4 h effect without the `top` events that add most to it and the
    `top` that take most from it (the study's concentration check)."""
    ev = collections.defaultdict(lambda: {"T": [0, 0.0], "C": [0, 0.0]})
    for a in aggs:
        for e, x in a["events"].items():
            for arm in ("T", "C"):
                ev[e][arm][0] += x[arm][0]
                ev[e][arm][1] += x[arm][1]
    nT = sum(x["T"][0] for x in ev.values())
    nC = sum(x["C"][0] for x in ev.values())
    if not nT or not nC:
        return None
    contrib = sorted(ev, key=lambda e: ev[e]["T"][1] / nT - ev[e]["C"][1] / nC)
    drop = set(contrib[:top]) | set(contrib[-top:])
    kT = [x for e, x in ev.items() if e not in drop]
    nT2 = sum(x["T"][0] for x in kT)
    nC2 = sum(x["C"][0] for x in kT)
    if not nT2 or not nC2:
        return None
    vT = sum(x["T"][1] for x in kT)
    vC = sum(x["C"][1] for x in kT)
    return {"effect_4h": (vT / nT2 - vC / nC2) * (nT2 + nC2) / float(n_days),
            "dropped": sorted(drop), "events": len(ev)}


def verdict_of(test: str, eff, ci, short, ratio_ci, n_days: int) -> str:
    if short is not None and short < -STOP_USD:
        return "STOP"
    if n_days >= REWARD_CHECK_DAYS and ratio_ci and ratio_ci[0] is not None \
            and ratio_ci[0] > REWARD_X:
        return "STOP"
    if n_days >= HARM_DAYS and ci and ci["4h"][1] is not None and ci["4h"][1] < 0:
        return "STOP"
    if n_days < MIN_DAYS[test]:
        return "RUNNING"
    if eff is None or not ci or ci["4h"][0] is None:
        return "INCONCLUSIVE"
    if eff["4h"] > 0 and ci["4h"][0] > 0 and eff["30m"] >= 0:
        return "GO"
    if eff["4h"] <= 0:
        return "NO-GO"
    return "INCONCLUSIVE"


WHAT = {"STOP": "a stop line is crossed: switching the test off is Jack's call "
                "(tox_{t}_off.txt, no restart)",
        "RUNNING": "keep it running",
        "GO": "treating pays: treating every unit (IMM_TOX_{T}=on) is Jack's call",
        "NO-GO": "treating does not pay: off is Jack's call (tox_{t}_off.txt)",
        "INCONCLUSIVE": "no clear answer: run on, or drop it (Jack's call)",
        "ENDED": "Jack ended it 2027-01-01, before its read day; every unit is treated since "
                 "(off: tox_{t}_off.txt), so this is the last score and it is not a verdict"}


def score(test: str, aggs_by_day: dict, until: date) -> dict:
    """One test's score from its day aggregates (UTC iso day -> {test: agg}),
    from its first day with a unit through `until`."""
    first = None
    for iso in sorted(aggs_by_day):
        a = aggs_by_day[iso][test]
        if a["T"]["n"] or a["C"]["n"] or a["other"]:
            first = date.fromisoformat(iso)
            break
    ctx = {"test": test, "label": LABEL[test], "key": KEY[test], "first": first, "until": until,
           "n_days": 0, "verdict": "RUNNING", "eff": None, "ci": None, "short": None,
           "ratio": None, "ratio_ci": None, "conc": None, "daily": [], "T": _arm(), "C": _arm(),
           "eff_nh": None, "fams": {}, "other": 0, "bad_draws": 0, "frac": None,
           "treated_draws": 0, "draws": 0, "min_days": MIN_DAYS[test], "max_days": MAX_DAYS[test]}
    if first is None:
        return ctx
    days = list(_days(first, until))
    aggs = [aggs_by_day.get(x.isoformat(), {}).get(test) or _blank() for x in days]
    n = len(days)
    eff = effect_of(aggs, n)
    ci = boot(aggs, effect_of)
    short = shortfall_of(aggs)
    ratio = reward_ratio(aggs)
    ratio_ci = boot(aggs, lambda s, _k: reward_ratio(s))
    fams = {}
    for a in aggs:
        for fam, x in a["fams"].items():
            f = fams.setdefault(fam, {"T": [0, 0.0], "C": [0, 0.0]})
            for arm in ("T", "C"):
                f[arm][0] += x[arm][0]
                f[arm][1] += x[arm][1]
    daily, pT, pC = [], [], []
    for x, a in zip(days, aggs):
        pT.append(a["T"])
        pC.append(a["C"])
        T, C, ST, SC = a["T"], a["C"], _sum_arm(pT), _sum_arm(pC)
        row = {"day": x.isoformat(), "T": T["n"], "C": C["n"]}
        for i, h in enumerate(HN):
            diff = (T["v"][i] / T["n"] - C["v"][i] / C["n"]) if T["n"] and C["n"] else None
            row[f"impact_{h}"] = None if diff is None else diff * T["n"]
            row[f"so_far_{h}"] = ((ST["v"][i] / ST["n"] - SC["v"][i] / SC["n"]) * ST["n"]
                                  if ST["n"] and SC["n"] else None)
        daily.append(row)
    ctx.update(n_days=n, eff=eff, ci=ci, short=short, ratio=ratio, ratio_ci=ratio_ci,
               conc=concentration(aggs, n), daily=daily,
               T=_sum_arm(a["T"] for a in aggs), C=_sum_arm(a["C"] for a in aggs),
               eff_nh=effect_of(aggs, n, key="vh", n="nh"), fams=fams,
               other=sum(a["other"] for a in aggs), bad_draws=sum(a["bad_draws"] for a in aggs),
               treated_draws=sum(a["treated_draws"] for a in aggs),
               draws=sum(a["draws"] for a in aggs),
               frac=next((a["frac"] for a in aggs if a["frac"] is not None), None))
    ctx["verdict"] = "ENDED" if until >= ENDED else verdict_of(test, eff, ci, short, ratio_ci, n)
    return ctx


def build(d: str, since: date = START, until: date = None, now_ts: float = None) -> dict:
    """Both tests scored from the logs in `d`, UTC days since..until
    (until defaults to yesterday, and never runs past ENDED):
    {"pause": score, "halve": score}."""
    if until is None:
        until = datetime.now(timezone.utc).date() - timedelta(days=1)
    until = min(until, ENDED)
    have = [x for x in sink_days(d) if since <= x <= until]
    if not have:
        return {t: score(t, {}, until) for t in TESTS}
    aggs = day_aggs(d, list(_days(min(have), until)), now_ts)
    return {t: score(t, aggs, until) for t in TESTS}


def shows(d: str, until: date, quiet_days: int = 7) -> bool:
    """A tox_ab file in the `quiet_days` through `until` (cheap: names only)."""
    return any(until - timedelta(days=quiet_days) < x <= until + timedelta(days=1)
               for x in sink_days(d))


# ---- words ----------------------------------------------------------------

def usd(x, sign: bool = True) -> str:
    if x is None:
        return "n/a"
    return f"${x:+,.2f}" if sign else f"${x:,.2f}"


def record_of(s: dict) -> str:
    """One line for a test's state (the review's 1c row, the email)."""
    if s["first"] is None:
        return "no units yet"
    eff, ci = s["eff"], s["ci"]
    w = (f"day {s['n_days']} of {s['min_days']}; {s['T']['n']:,} treated / {s['C']['n']:,} control units")
    if eff is not None and ci:
        w += (f"; treating all would add {usd(eff['4h'])}/day at 4 h (90% CI "
              f"{usd(ci['4h'][0])} to {usd(ci['4h'][1])}), {usd(eff['30m'])}/day at 30 min")
    if s["short"] is not None:
        w += f"; treated vs control so far {usd(s['short'])} at 4 h (stop at -${STOP_USD:,.0f})"
    if s["ratio"] is not None:
        w += f"; reward given up {s['ratio']:.2f}x the model (stop above {REWARD_X:g}x)"
    return w


def review_rows(d: str, day: date) -> list:
    """Evidence section 1c rows (imm_review.sec_tests) for the tests with a
    unit, scored through `day`; [] with no tox_ab file at all, and from the day
    both ended (ENDED): a rule that runs on every unit is no running test."""
    if day >= ENDED or not sink_days(d):
        return []
    sc = build(d, START, day)
    rows = []
    for t in TESTS:
        s = sc[t]
        if s["first"] is None:
            continue
        ends = s["first"] + timedelta(days=s["min_days"])
        end_ts = datetime(ends.year, ends.month, ends.day, tzinfo=timezone.utc).timestamp()
        y = s["daily"][-1] if s["daily"] else {}
        rows.append({
            "key": s["key"], "label": s["label"], "kind": "ab", "status": s["verdict"], "book_wide": True,
            "how": "live A/B, a coin flip per unit (PREREGISTRATION_TOX_AB.md)",
            "until": end_ts, "days_left": round(s["min_days"] - s["n_days"], 1),
            "since_from": s["first"].isoformat(),
            "day": {"net": y.get("impact_4h"), "rew": None, "pnl": None, "markets": None},
            "d7": {}, "since": {"net": s["short"], "rew": -s["T"]["forgone"],
                                "pnl": None, "days": s["n_days"]},
            "per_day_7": None, "per_day_before": None,
            "stop_rule": (f"STOP: treated trail control by ${STOP_USD:,.0f} at 4 h, or reward given "
                          f"up > {REWARD_X:g}x model (7+ days, CI), or the 4 h CI below $0 from day "
                          f"{HARM_DAYS}; read at day {s['min_days']}, no early GO"),
            "record": record_of(s), "verdict": s["verdict"]})
    return rows


def lines_of(s: dict) -> list:
    """The report's block for one test."""
    L = [f"## {s['label']}", ""]
    if s["first"] is None:
        return L + ["No units yet.", ""]
    t = s["test"]
    L.append(f"**Verdict: {s['verdict']}** -- {WHAT[s['verdict']].format(t=t, T=t.upper())}.")
    L.append("")
    L.append(record_of(s) + ".")
    L.append("")
    T, C = s["T"], s["C"]
    L += ["| arm | units | fills | contracts | unmarked 5m/30m/4h | mean 5m | mean 30m | mean 4h | "
          "forgone | held |", "|---|---:|---:|---:|---|---:|---:|---:|---:|---:|"]
    for name, a in (("treated", T), ("control", C)):
        if not a["n"]:
            L.append(f"| {name} | 0 | | | | | | | | |")
            continue
        L.append(f"| {name} | {a['n']:,} | {a['fills']:,} | {a['ct']:,.0f} | "
                 f"{'/'.join(str(x) for x in a['unm'])} | "
                 + " | ".join(usd(_mean(a, i), True) for i in range(3))
                 + f" | {usd(a['forgone'], False)} | {a['held']:,} |")
    L.append("")
    if s["eff"] is not None and s["ci"]:
        L.append("Effect a day if every unit were treated: " + "; ".join(
            f"{h} {usd(s['eff'][h])} (CI {usd(s['ci'][h][0])} to {usd(s['ci'][h][1])})" for h in HN) + ".")
    if s["eff_nh"] is not None:
        L.append(f"Units not held by another rule at the open: {usd(s['eff_nh']['4h'])}/day at 4 h.")
    if s["conc"] is not None:
        L.append(f"Without the top {TOP_EVENTS} events each way ({len(s['conc']['dropped'])} of "
                 f"{s['conc']['events']}): {usd(s['conc']['effect_4h'])}/day at 4 h.")
    if T["n"] and C["n"]:
        rt = (T["ct"] / T["n"]) / (C["ct"] / C["n"]) if C["ct"] else None
        L.append(f"Contracts filled a unit: treated {T['ct'] / T['n']:,.2f}, control "
                 f"{C['ct'] / C['n']:,.2f}" + (f" (x{rt:.2f})" if rt is not None else "") + ".")
        after = "a window (in the value)" if t == "pause" else \
            "an episode (the restore; NOT in the value)"
        L.append(f"The 30 min after {after}: treated {usd(T['post'][2] / T['n'])}, control "
                 f"{usd(C['post'][2] / C['n'])} a unit at 4 h ({T['post_fills']:,} / "
                 f"{C['post_fills']:,} fills).")
    if s["ratio"] is not None:
        rc = s["ratio_ci"] or (None, None)
        L.append(f"Reward given up (the bot's live share estimate, treated vs control) "
                 f"{s['ratio']:.2f}x the model (CI {rc[0] if rc[0] is None else round(rc[0], 2)} to "
                 f"{rc[1] if rc[1] is None else round(rc[1], 2)}); the score charges {REWARD_X:g}x.")
    frac = s["frac"]
    L.append(f"Checks: {s['treated_draws']:,} of {s['draws']:,} units drew treated"
             + (f" (expected {float(frac):.0%})" if frac is not None else "")
             + f"; {s['bad_draws']} draw(s) do not recompute from the lines; {s['other']} unit(s) "
             f"outside the A/B (mode on); {T['no_close'] + C['no_close']} with no close line; "
             f"{T['est_missing'] + C['est_missing']} with no reward estimate.")
    L += ["", "| day | treated | control | treated vs control 4h | so far 4h |",
          "|---|---:|---:|---:|---:|"]
    for r in s["daily"]:
        L.append(f"| {r['day']} | {r['T']} | {r['C']} | {usd(r['impact_4h'])} | {usd(r['so_far_4h'])} |")
    if s["fams"]:
        L += ["", "| family | treated | control | mean treated 4h | mean control 4h |",
              "|---|---:|---:|---:|---:|"]
        for fam, x in sorted(s["fams"].items(), key=lambda kv: -(kv[1]["T"][0] + kv[1]["C"][0])):
            L.append(f"| {fam} | {x['T'][0]:,} | {x['C'][0]:,} | "
                     + (usd(x["T"][1] / x["T"][0]) if x["T"][0] else "") + " | "
                     + (usd(x["C"][1] / x["C"][0]) if x["C"][0] else "") + " |")
    L.append("")
    return L


def to_json(s: dict) -> dict:
    keep = ("test", "label", "key", "n_days", "verdict", "eff", "ci", "short", "ratio",
            "ratio_ci", "conc", "daily", "eff_nh", "other", "bad_draws", "treated_draws",
            "draws", "frac", "min_days", "max_days")
    out = {k: s[k] for k in keep}
    out["first"] = s["first"].isoformat() if s["first"] else None
    out["until"] = s["until"].isoformat()
    out["T"], out["C"] = s["T"], s["C"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default=DEFAULT_DIR)
    ap.add_argument("--since", default=START.isoformat())
    ap.add_argument("--until", default=None, help="UTC day (default yesterday)")
    a = ap.parse_args(argv)
    until = date.fromisoformat(a.until) if a.until else None
    sc = build(a.dir, date.fromisoformat(a.since), until)
    any_s = next(iter(sc.values()))
    L = [f"# Toxic-fill live A/Bs through {any_s['until']} (UTC days)", ""]
    for t in TESTS:
        L += lines_of(sc[t])
    L.append(f"Method: mark-outs from the bot's marks log (first mark 5-15 min / 30-45 min / "
             f"4h-4h15 after a fill; no order-log fallback, so a fill with none is 'unmarked'); "
             f"forgone = est $/day / 2 x dark (pause) or x (1 - {HALVE_FACTOR:g}^{REWARD_ELASTICITY:g}) "
             f"x cut time (halving), x {REWARD_X:g}; a pause unit's fills from its pull time to "
             f"{POST_S / 60:.0f} min past its window. Rule: PREREGISTRATION_TOX_AB.md.")
    stamp = datetime.now(ET).strftime("%Y-%m-%d")
    path = os.path.join(a.dir, f"tox_ab_report_{stamp}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.join(a.dir, f"tox_ab_report_{stamp}.json"), "w", encoding="utf-8") as f:
        json.dump({t: to_json(sc[t]) for t in TESTS}, f, indent=1, default=str)
    print(path)
    for t in TESTS:
        print(f"{t}: {sc[t]['verdict']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
