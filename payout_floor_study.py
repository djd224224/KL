#!/usr/bin/env python3
"""payout_floor_study.py -- what Kalshi's payout minimum moving from $1.00 to $0.01 is worth
to the IMM, on the latest data (Jack 2026-12-10: "make sure my systems and strategy adjust
correspondingly"; the switch plan, payout_floor_watch.PLAN, re-runs this before each of
its decisions).

The quick read (no flag; read-only, writes nothing). Both numbers are MODELLED (the bot's
own reward estimate) and before trading costs:

  floored away  the accrual the $1.00 floor threw away on markets the bot DID quote:
                reward_calibration.json's settled events since the estimator's cutover,
                est minus est_floor per series (imm_reward_recon floors each market's
                accrual per program period). Under a $0.01 floor those periods pay.
  held out      the markets the bot's selection held out as "payout_floor" at its last
                full universe refresh (selection_snapshot_<UTC day>.jsonl): their count,
                est $/day and projected total. Under a $0.01 floor most would pass the
                exchange's line; the bot's own entry bar (MIN_EST_TOTAL) decides the rest.

--cost (Jack 2026-12-10: "yes measure it. want to understand what new opportunities this
now opens up"): the cost side and the opportunity, netted. Reward is the bot's MODEL (the
recon's hourly accrual, split by program period the recon's way); fills are MEASURED (the
bot's own fills, valued to date the review's way: the settlement, else the bot's held
mark, else the market record). Maker fills pay no fee and the taker fees on file are a few
dollars, so the fills are the cost.

  windfall     accrual on quoted market-periods that ended under $1.00: Kalshi pays these
               from the switch on with no change of ours (their fills are paid either way)
  cost         fills per quoted market-day by the period's accrual band, by family and by
               half of the window; the worst periods; and whether a series' or family's
               first-half rate predicts its second half (if it does not, a pick list
               drawn from fill history is noise)
  opportunity  the markets the bot held out as payout_floor over the last --snap-days of
               full refreshes, by family / series / event, netted at each family's
               under-$1.10 fill rate (whole window and its recent half), and the entry bar
               replayed at $0.01 ... $1.10 projected per period

--cost writes two files to --out-dir (run-logs/incentive-mm/daily_review/moat by default,
which git ignores): payout_floor_cost_<UTC date>.json and its per-market-period CSV. It
never writes anything the bot reads. It is heavy (~1 min, ~250 MB) and lowers its own
priority.

  python payout_floor_study.py [--top 15] [--json]
  python payout_floor_study.py --cost [--snap-days 7] [--from ISO] [--to ISO] [--out-dir DIR] [--top 15] [--json]
"""
from __future__ import annotations

import argparse
import bisect
import csv
import glob
import json
import os
import pickle
import re
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple

KL = os.path.dirname(os.path.abspath(__file__))
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", os.path.join(KL, "run-logs", "incentive-mm"))
MIN_REFRESH_ROWS = 1000         # a refresh with fewer rows is a partial pass: skip it


def _f(x) -> float:
    try:
        return float(x or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _ts(s: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def floored_away(calib: dict, top: int = 15) -> dict:
    pa = calib.get("post_amendment") or {}
    series = pa.get("series") or {}
    est = sum(_f(v.get("est")) for v in series.values())
    flo = sum(_f(v.get("est_floor")) for v in series.values())
    start, end = _ts(f"{pa.get('cutover')}:00+00:00"), _ts(calib.get("settled_cutoff"))
    days = (end - start).total_seconds() / 86400 if start and end and end > start else None
    rows = sorted(((round(_f(v.get("est")) - _f(v.get("est_floor")), 2), k, int(v.get("n") or 0))
                   for k, v in series.items()), reverse=True)
    return {"from": pa.get("cutover"), "to": calib.get("settled_cutoff"), "days": round(days, 1) if days else None,
            "events": pa.get("events"), "est": round(est, 2), "est_floor": round(flo, 2),
            "floored_away": round(est - flo, 2), "share": round((est - flo) / est, 4) if est else None,
            "per_day": round((est - flo) / days, 2) if days else None,
            "realization_factor": pa.get("realization_factor"),
            "top": [{"series": k, "floored_away": g, "events": n} for g, k, n in rows[:top] if g > 0]}


def last_refresh(path: str) -> List[dict]:
    """The rows of the file's last full universe refresh (one ts, MIN_REFRESH_ROWS+ rows)."""
    by_ts: Dict[str, List[dict]] = defaultdict(list)
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("ts"):
                by_ts[r["ts"]].append(r)
    for ts in sorted(by_ts, reverse=True):
        if len(by_ts[ts]) >= MIN_REFRESH_ROWS:
            return by_ts[ts]
    return []


def held_out(rows: List[dict], top: int = 15) -> dict:
    pf = [r for r in rows if r.get("decision") == "payout_floor"]
    by = defaultdict(lambda: [0, 0.0, 0.0])
    for r in pf:
        b = by[r.get("series") or "?"]
        b[0] += 1
        b[1] += _f(r.get("est_dollars_per_day"))
        b[2] += _f(r.get("projected_total"))
    bands = Counter("under $0.10" if _f(r.get("projected_total")) < 0.10 else
                    "$0.10-0.50" if _f(r.get("projected_total")) < 0.50 else
                    "$0.50-1.10" if _f(r.get("projected_total")) < 1.10 else "$1.10+" for r in pf)
    return {"ts": rows[0]["ts"] if rows else None, "decisions": dict(Counter(r.get("decision") for r in rows)),
            "markets": len(pf), "est_per_day": round(sum(v[1] for v in by.values()), 2),
            "projected_total": round(sum(v[2] for v in by.values()), 2), "projected_bands": dict(bands),
            "top": [{"series": k, "markets": v[0], "est_per_day": round(v[1], 2), "projected_total": round(v[2], 2)}
                    for k, v in sorted(by.items(), key=lambda kv: -kv[1][1])[:top]]}


def study(status_dir: str = None, top: int = 15) -> dict:
    d = status_dir or STATUS_DIR
    out: dict = {}
    try:
        with open(os.path.join(d, "reward_calibration.json"), encoding="utf-8") as f:
            out["floored_away"] = floored_away(json.load(f), top)
    except (OSError, ValueError) as e:
        out["floored_away"] = {"error": f"{type(e).__name__}: {e}"}
    snaps = sorted(glob.glob(os.path.join(d, "selection_snapshot_*.jsonl")))
    rows: List[dict] = []
    for p in reversed(snaps[-2:]):          # today's file, else yesterday's
        rows = last_refresh(p)
        if rows:
            break
    out["held_out"] = held_out(rows, top) if rows else {"error": "no full refresh in the last two snapshots"}
    return out


def render(s: dict) -> str:
    L = ["Payout minimum $1.00 -> $0.01: what it is worth (MODELLED, before trading costs)", ""]
    fa = s.get("floored_away") or {}
    if fa.get("error"):
        L.append(f"floored away: ERROR {fa['error']}")
    else:
        L.append(f"Floored away on quoted markets, settled {fa['from']} -> {fa['to']} ({fa['days']} days, "
                 f"{fa['events']} events): ${fa['floored_away']:,.2f} of ${fa['est']:,.2f} modelled "
                 f"({(fa['share'] or 0):.1%}) = ${fa['per_day'] or 0:,.2f}/day; realization factor "
                 f"{fa.get('realization_factor')}")
        L += [f"  {t['series']:<24} ${t['floored_away']:>9,.2f}  ({t['events']} events)" for t in fa["top"]]
    ho = s.get("held_out") or {}
    L.append("")
    if ho.get("error"):
        L.append(f"held out: ERROR {ho['error']}")
    else:
        L.append(f"Held out as payout_floor at the {ho['ts']} refresh: {ho['markets']} markets, "
                 f"est ${ho['est_per_day']:,.2f}/day, projected ${ho['projected_total']:,.2f} over their windows; "
                 f"projected bands {ho['projected_bands']}")
        L += [f"  {t['series']:<24} {t['markets']:>4} mkts  ${t['est_per_day']:>7,.2f}/day  "
              f"${t['projected_total']:>8,.2f} proj" for t in ho["top"]]
    L += ["", "The cost side (the fills on sub-$1 market-periods) and the netted opportunity: --cost.",
          "Not measured anywhere: how other makers' size changes once every cent pays."]
    return "\n".join(L)


# ---- --cost: the cost side and the netted opportunity ---------------------------------------
SUB_BAR = 1.10                  # the bot's entry bar (MIN_EST_TOTAL_DOLLARS): "sub-$1.10" periods
OLD_MIN = 1.00                  # Kalshi's minimum until the switch
COST_BANDS = ((0.10, "<0.10"), (0.25, "0.10-0.25"), (0.50, "0.25-0.50"), (0.90, "0.50-0.90"),
              (1.10, "0.90-1.10"), (2.0, "1.10-2"), (5.0, "2-5"), (float("inf"), "5+"))
PROJ_BARS = (0.01, 0.10, 0.25, 0.50, 1.10)
MIN_QD_PERSIST = 10.0           # quoted market-days a key needs in EACH half for the persistence test
# Live hand sessions run through the bot (the market-live-trade skill): hand trading, not
# passive quoting, so their periods stay out of the cost side and are reported apart.
# (event, first UTC day, day after the last)
HAND_SESSIONS = (("KXSENATESEATSD-27", "2026-11-03", "2026-11-07"),)     # 11/03 election night
HOURLY_KEY = re.compile(r'"(cycle_log_\d{4}-\d{2}-\d{2}\.csv(?:\.gz)?)":\{')
SNAP_TS = re.compile(r'^\{"ts": "([^"]+)"')
SNAP_KEEP = ("ticker", "series", "event_ticker", "decision", "est_dollars_per_day", "floor_dollars_per_day",
             "projected_total")


def cost_band(acc: float) -> str:
    """The accrual band of one market-period (its modelled reward in $)."""
    if acc <= 0:
        return "0"
    for hi, name in COST_BANDS:
        if acc < hi:
            return name
    return COST_BANDS[-1][1]


def split_hours(bounds: List[Tuple[float, float]], hours: Dict) -> Tuple[Dict[int, List[float]], float]:
    """One market's modelled accrual by program period: ({period index: [accrual $, hours]},
    accrual outside every period). bounds: sorted [(start, end)] epoch seconds; hours:
    {UTC hour index: est $}. An hour across two periods is split by overlap, the recon's
    split_by_period."""
    starts = [a for a, _b in bounds]
    out: Dict[int, List[float]] = {}
    outside = 0.0
    for h, v in hours.items():
        h0 = int(h) * 3600.0
        h1 = h0 + 3600.0
        ovs = []
        j = bisect.bisect_right(starts, h1) - 1
        while j >= 0:
            a, b = bounds[j]
            if b <= h0:
                break
            ov = min(h1, b) - max(h0, a)
            if ov > 0:
                ovs.append((j, ov))
            j -= 1
        cov = sum(o for _j, o in ovs)
        if cov <= 0:
            outside += _f(v)
            continue
        for j, ov in ovs:
            r = out.setdefault(j, [0.0, 0.0])
            r[0] += _f(v) * ov / cov
            r[1] += ov / 3600.0
    return out, outside


def period_index(bounds: Optional[List[Tuple[float, float]]], starts: List[float], ts: float) -> Optional[int]:
    """The index of the period that holds ts; -1 between periods; None with no program record."""
    if not bounds:
        return None
    j = bisect.bisect_right(starts, ts) - 1
    return j if j >= 0 and bounds[j][0] <= ts < bounds[j][1] else -1


def fill_pnl(fill: dict, value_cents: float) -> float:
    """A fill's value to date in $: our book side (a bid buys YES, an ask sells it) times
    (value - price) times lots."""
    d = 1.0 if fill.get("side") == "bid" else -1.0
    return d * (_f(value_cents) - _f(fill.get("px"))) * _f(fill.get("n")) / 100.0


def hand_session(ticker: str, start: float, end: float, sessions=HAND_SESSIONS) -> bool:
    for ev, d0, d1 in sessions:
        if ticker == ev or ticker.startswith(ev + "-"):
            a, b = _ts(d0 + "T00:00:00+00:00"), _ts(d1 + "T00:00:00+00:00")
            if a and b and start < b.timestamp() and end > a.timestamp():
                return True
    return False


def _iter_hourly(text: str):
    dec = json.JSONDecoder()
    for m in HOURLY_KEY.finditer(text):
        ent, _e = dec.raw_decode(text, m.end() - 1)
        yield m.group(1), ent


def _first_fills_day(status_dir: str) -> Optional[float]:
    for p in sorted(glob.glob(os.path.join(status_dir, "fills_*.jsonl"))):
        d = _ts(os.path.basename(p)[6:16] + "T00:00:00+00:00")
        if d:
            return d.timestamp()
    return None


def _say(log, *a) -> None:
    if log:
        log(*a)


def measure_periods(status_dir: str, family_fn: Callable[[str], str], wave_series=frozenset(),
                    t0: Optional[float] = None, cut: Optional[float] = None, log=None) -> Tuple[List[dict], List[dict], dict]:
    """Every whole market-period inside [t0, cut] the bot quoted: its modelled accrual and
    quoted hours, and the bot's fills in it valued to date. (rows, hand-session rows, info).
    t0 defaults to the fills sink's first day; cut to the hourly cache's last hour."""
    import imm_quoted_windows as qw     # lazy: the quick read needs neither
    import imm_reward_recon as rr
    now = time.time()
    t0 = t0 if t0 is not None else _first_fills_day(status_dir)
    if t0 is None:
        raise RuntimeError(f"no fills_<day>.jsonl in {status_dir}")
    fills = qw.load_fills(status_dir, t0, now)
    fill_tickers = {f["t"] for f in fills}
    _say(log, f"fills since {datetime.fromtimestamp(t0, timezone.utc):%Y-%m-%d}: {len(fills):,} "
              f"on {len(fill_tickers):,} markets")

    with open(os.path.join(status_dir, "reward_est_hourly_cache.json"), encoding="utf-8") as fh:
        text = fh.read()
    t0_h = int(t0 // 3600) - 48
    tickers, max_h = set(), 0
    for _k, ent in _iter_hourly(text):
        for t, hs in (ent.get("markets") or {}).items():
            if hs:
                mh = max(int(h) for h in hs)
                max_h = max(max_h, mh)
                if mh >= t0_h:
                    tickers.add(t)
    cut = cut if cut is not None else (max_h + 1) * 3600.0
    _say(log, f"hourly cache: {len(tickers):,} markets with accrual since t0 - 2 days; last hour "
              f"{datetime.fromtimestamp(max_h * 3600, timezone.utc):%Y-%m-%d %H}:00Z")

    want = tickers | fill_tickers
    with open(os.path.join(status_dir, "reward_programs.json"), encoding="utf-8") as fh:
        ptext = fh.read()
    dec = json.JSONDecoder()
    periods: Dict[str, List[Tuple[float, float]]] = {}
    for m in rr._CACHE_MARKET_KEY.finditer(ptext):
        t = m.group(1)
        if t in want and t not in periods:
            try:
                rec, _e = dec.raw_decode(ptext, m.end() - 1)
            except ValueError:
                continue
            pb = rr._period_bounds(rec) if isinstance(rec, dict) else None
            if pb:
                periods[t] = sorted(pb)
    del ptext
    starts = {t: [a for a, _b in ps] for t, ps in periods.items()}
    _say(log, f"program periods for {len(periods):,} of {len(want):,} markets")

    ACC, HRS, FIL, CTS, PNL, UNV = range(6)
    mp: Dict[Tuple[str, int], List[float]] = {}
    outside = noprog = 0.0
    for _k, ent in _iter_hourly(text):
        for t, hs in (ent.get("markets") or {}).items():
            if t not in tickers:
                continue
            ps = periods.get(t)
            if not ps:
                noprog += sum(_f(v) for v in hs.values())
                continue
            got, out_ = split_hours(ps, hs)
            outside += out_
            for j, (a, h) in got.items():
                r = mp.setdefault((t, j), [0.0] * 6)
                r[ACC] += a
                r[HRS] += h
    del text

    settle = qw.load_settlements(status_dir, t0, now)
    held, held_at = qw.latest_held_marks(status_dir, now)
    try:
        with open(os.path.join(status_dir, "dashboard", "cache", "markets_meta.json"), encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        meta = {}
    vals = qw.now_values(fill_tickers, settle, held, meta)
    apart: Dict[str, Dict[str, float]] = {}
    for f in fills:
        t = f["t"]
        v = vals.get(t)
        j = period_index(periods.get(t), starts.get(t, []), _f(f.get("ts")))
        if j is None or j < 0:
            x = apart.setdefault("no program record" if j is None else "outside its periods",
                                 {"fills": 0, "cts": 0.0, "pnl": 0.0, "unval_cts": 0.0})
            x["fills"] += 1
            x["cts"] += _f(f.get("n"))
            if v:
                x["pnl"] += fill_pnl(f, v[0])
            else:
                x["unval_cts"] += _f(f.get("n"))
            continue
        r = mp.setdefault((t, j), [0.0] * 6)
        r[FIL] += 1
        r[CTS] += _f(f.get("n"))
        if v:
            r[PNL] += fill_pnl(f, v[0])
        else:
            r[UNV] += _f(f.get("n"))

    fam_cache: Dict[str, str] = {}
    rows: List[dict] = []
    hand: List[dict] = []
    for (t, j), x in mp.items():
        a, b = periods[t][j]
        if a < t0 or b > cut:
            continue
        s = t.split("-")[0]
        if s not in fam_cache:
            try:
                fam_cache[s] = family_fn(s)
            except Exception:  # noqa: BLE001 -- a family read never stops the study
                fam_cache[s] = s
        row = {"t": t, "s": s, "fam": fam_cache[s], "wave": s in wave_series, "start": a, "end": b,
               "acc": x[ACC], "hrs": x[HRS], "fills": int(x[FIL]), "cts": x[CTS], "pnl": x[PNL],
               "unval_cts": x[UNV]}
        (hand if hand_session(t, a, b) else rows).append(row)
    info = {"from": datetime.fromtimestamp(t0, timezone.utc).isoformat(),
            "to": datetime.fromtimestamp(cut, timezone.utc).isoformat(),
            "t0": t0, "cut": cut, "days": round((cut - t0) / 86400.0, 1),
            "fills": len(fills), "fill_markets": len(fill_tickers), "accrual_markets": len(tickers),
            "value_sources": dict(Counter(v[1] for v in vals.values())),
            "unvalued_markets": len(fill_tickers) - len(vals), "held_marks_at": held_at,
            "accrual_outside_periods": round(outside, 2), "accrual_no_program": round(noprog, 2),
            "fills_apart": {k: {kk: round(vv, 2) for kk, vv in v.items()} for k, v in apart.items()},
            "hand_session_periods": len(hand), "hand_session_pnl": round(sum(r["pnl"] for r in hand), 2)}
    _say(log, f"market-periods inside the window: {len(rows):,} (+{len(hand)} hand-session periods apart)")
    return rows, hand, info


def _agg(rs: Iterable[dict]) -> dict:
    n = wf = 0
    acc = pnl = hrs = 0.0
    for r in rs:
        n += 1
        wf += 1 if r["fills"] else 0
        acc += r["acc"]
        pnl += r["pnl"]
        hrs += r["hrs"]
    qd = hrs / 24.0
    return {"n": n, "with_fills": wf, "acc": round(acc, 2), "pnl": round(pnl, 2), "net": round(acc + pnl, 2),
            "qd": round(qd, 1), "rew_qd": round(acc / qd, 3) if qd else None,
            "fill_qd": round(pnl / qd, 3) if qd else None, "tax": round(-pnl / acc, 2) if acc else None}


def _ranks(v: List[float]) -> List[float]:
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2.0
        i = j + 1
    return r


def spearman(xs: List[float], ys: List[float]) -> Optional[float]:
    if len(xs) < 3:
        return None
    a, b = _ranks(xs), _ranks(ys)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
    return round(num / den, 2) if den else None


def persistence(rows: List[dict], mid: float, key: str, min_qd: float = MIN_QD_PERSIST) -> dict:
    """Does a key's (series' / family's) sub-$1.10 rate in the first half predict its second
    half? Keys with min_qd quoted market-days in each half."""
    by = defaultdict(lambda: [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]])        # key -> half -> [acc, pnl, qd]
    for r in rows:
        if r["acc"] >= SUB_BAR:
            continue
        x = by[r[key]][0 if r["start"] < mid else 1]
        x[0] += r["acc"]
        x[1] += r["pnl"]
        x[2] += r["hrs"] / 24.0
    keep = {k: v for k, v in by.items() if v[0][2] >= min_qd and v[1][2] >= min_qd}
    ks = sorted(keep)
    fill1 = [keep[k][0][1] / keep[k][0][2] for k in ks]
    fill2 = [keep[k][1][1] / keep[k][1][2] for k in ks]
    net1 = [(keep[k][0][0] + keep[k][0][1]) / keep[k][0][2] for k in ks]
    net2 = [(keep[k][1][0] + keep[k][1][1]) / keep[k][1][2] for k in ks]

    def side(pos: bool) -> dict:
        idx = [i for i in range(len(ks)) if (net1[i] > 0) == pos]
        usd = sum(keep[ks[i]][1][0] + keep[ks[i]][1][1] for i in idx)
        qd = sum(keep[ks[i]][1][2] for i in idx)
        return {"n": len(idx), "second_net": round(usd, 2), "second_qd": round(qd, 1),
                "second_net_qd": round(usd / qd, 3) if qd else None,
                "second_positive": sum(1 for i in idx if net2[i] > 0)}

    return {"key": key, "n": len(ks), "rank_corr_fill_qd": spearman(fill1, fill2),
            "rank_corr_net_qd": spearman(net1, net2), "first_half_positive": side(True),
            "first_half_negative": side(False)}


def summarize_cost(rows: List[dict], t0: float, cut: float, top: int = 15) -> dict:
    days = (cut - t0) / 86400.0
    mid = t0 + (cut - t0) / 2.0
    out: dict = {"days": round(days, 1), "mid": datetime.fromtimestamp(mid, timezone.utc).isoformat()}
    by_band = defaultdict(list)
    for r in rows:
        by_band[cost_band(r["acc"])].append(r)
    out["bands"] = [{"band": b, **_agg(by_band[b])} for b in ["0"] + [n for _h, n in COST_BANDS] if by_band.get(b)]
    sub = [r for r in rows if r["acc"] < SUB_BAR]
    out["sub"] = _agg(sub)
    out["sub"]["per_day"] = round(out["sub"]["net"] / days, 2) if days else None
    filled = sorted(r["pnl"] for r in sub if r["fills"])
    out["sub"]["no_fill_share"] = round(1 - len(filled) / len(sub), 3) if sub else None
    out["sub"]["with_fills_median_pnl"] = round(filled[len(filled) // 2], 2) if filled else None
    out["sub"]["with_fills_negative_share"] = round(sum(1 for p in filled if p < 0) / len(filled), 3) if filled else None
    worst = sorted(sub, key=lambda r: r["pnl"])[:25]
    wp = sum(r["pnl"] for r in worst)
    out["worst"] = {"n": len(worst), "pnl": round(wp, 2),
                    "share_of_fill_loss": round(wp / out["sub"]["pnl"], 3) if out["sub"]["pnl"] < 0 else None,
                    "net_without": round(out["sub"]["net"] - wp - sum(r["acc"] for r in worst), 2),
                    "single_fill": sum(1 for r in worst if r["fills"] == 1),
                    "rows": [{"t": r["t"], "fam": r["fam"],
                              "day": datetime.fromtimestamp(r["start"], timezone.utc).strftime("%Y-%m-%d"),
                              "acc": round(r["acc"], 2), "fills": r["fills"], "cts": round(r["cts"], 1),
                              "pnl": round(r["pnl"], 2)} for r in worst[:top]]}
    wind = [r for r in rows if 0 < r["acc"] < OLD_MIN]
    wf = defaultdict(float)
    ws = defaultdict(float)
    for r in wind:
        wf[r["fam"]] += r["acc"]
        ws[r["s"]] += r["acc"]
    out["windfall"] = {"periods": len(wind), "acc": round(sum(r["acc"] for r in wind), 2),
                       "per_day": round(sum(r["acc"] for r in wind) / days, 2) if days else None,
                       "their_fills": round(sum(r["pnl"] for r in wind), 2),
                       "wave_per_day": round(sum(r["acc"] for r in wind if r["wave"]) / days, 2) if days else None,
                       "by_family_per_day": {k: round(v / days, 2) for k, v in sorted(wf.items(), key=lambda kv: -kv[1])},
                       "by_series_per_day": {k: round(v / days, 2)
                                             for k, v in sorted(ws.items(), key=lambda kv: -kv[1])[:top]}}
    halves = {}
    for name, rs, d in (("first", [r for r in rows if r["start"] < mid], (mid - t0) / 86400.0),
                        ("second", [r for r in rows if r["start"] >= mid], (cut - mid) / 86400.0)):
        s = _agg(r for r in rs if r["acc"] < SUB_BAR)
        w = [r for r in rs if r["acc"] < SUB_BAR]
        wst = sorted(w, key=lambda r: r["pnl"])[:25]
        halves[name] = {"days": round(d, 1), "all": _agg(rs), "sub": s,
                        "sub_per_day": round(s["net"] / d, 2) if d else None,
                        "sub_net_without_worst25": round(s["net"] - sum(r["acc"] + r["pnl"] for r in wst), 2),
                        "windfall_per_day": round(sum(r["acc"] for r in rs if 0 < r["acc"] < OLD_MIN) / d, 2) if d else None}
    out["halves"] = halves
    fams = defaultdict(lambda: {"all": [], "sub": [], "sub_first": [], "sub_second": []})
    for r in rows:
        f = fams[r["fam"]]
        f["all"].append(r)
        if r["acc"] < SUB_BAR:
            f["sub"].append(r)
            f["sub_first" if r["start"] < mid else "sub_second"].append(r)
    out["families"] = {k: {kk: _agg(vv) for kk, vv in v.items()} for k, v in fams.items()}
    out["persistence"] = [persistence(rows, mid, "s"), persistence(rows, mid, "fam")]
    out["wave_vs_bot"] = {f"{'wave' if w else 'bot'}|{lab}": _agg(r for r in rows if r["wave"] == w and test(r["acc"]))
                          for w in (True, False)
                          for lab, test in (("under_0.90", lambda a: a < 0.90), ("0.90-1.10", lambda a: 0.90 <= a < SUB_BAR),
                                            ("1.10+", lambda a: a >= SUB_BAR))}
    return out


def family_rates(summary: dict, which: str = "sub") -> Dict[str, float]:
    """{family: fills $ per quoted market-day} from summarize_cost's family table."""
    return {k: v[which]["fill_qd"] for k, v in (summary.get("families") or {}).items()
            if v.get(which) and v[which].get("fill_qd") is not None}


def held_out_pool(paths: List[str], family_fn: Callable[[str], str], min_rows: Optional[int] = None,
                  log=None) -> dict:
    """The markets the bot held out as payout_floor (and as hopeless) over the full refreshes
    in these selection_snapshot files, averaged per refresh."""
    min_rows = MIN_REFRESH_ROWS if min_rows is None else min_rows
    fam_cache: Dict[str, str] = {}

    def fam(s: str) -> str:
        if s not in fam_cache:
            try:
                fam_cache[s] = family_fn(s)
            except Exception:  # noqa: BLE001
                fam_cache[s] = s
        return fam_cache[s]

    def new() -> dict:
        return {"nref": 0, "tot": [], "sched": [], "cnt": [], "tickers": set(), "events": set(), "per_mkt": [],
                "fam": defaultdict(lambda: [0.0, 0.0, 0, set(), set()]),
                "ser": defaultdict(lambda: [0.0, 0.0, 0, set(), set()]),
                "evs": defaultdict(lambda: [0.0, 0, set(), ""]),
                "bars": defaultdict(lambda: {b: [0.0, 0] for b in PROJ_BARS}), "first": None, "last": None}

    P = {"payout_floor": new(), "hopeless": new()}
    for path in paths:
        counts: Counter = Counter()
        keep = defaultdict(list)
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                m = SNAP_TS.match(line)
                if not m:
                    continue
                ts = m.group(1)
                counts[ts] += 1
                if '"decision": "payout_floor"' in line or '"decision": "hopeless"' in line:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    keep[ts].append({k: r.get(k) for k in SNAP_KEEP})
        full = sorted(ts for ts, n in counts.items() if n >= min_rows)
        for ts in full:
            for kind, X in P.items():
                rs = [r for r in keep.get(ts, []) if r.get("decision") == kind]
                X["nref"] += 1
                X["first"] = X["first"] or ts
                X["last"] = ts
                X["tot"].append(sum(_f(r.get("est_dollars_per_day")) for r in rs))
                X["sched"].append(sum(_f(r.get("floor_dollars_per_day")) for r in rs))
                X["cnt"].append(len(rs))
                for r in rs:
                    s = r.get("series") or str(r.get("ticker") or "?").split("-")[0]
                    e = r.get("event_ticker") or "?"
                    fm = fam(s)
                    d = _f(r.get("est_dollars_per_day"))
                    for agg_, k in ((X["fam"], fm), (X["ser"], s)):
                        x = agg_[k]
                        x[0] += d
                        x[1] += _f(r.get("floor_dollars_per_day"))
                        x[2] += 1
                        x[3].add(r.get("ticker"))
                        x[4].add(e)
                    ev = X["evs"][e]
                    ev[0] += d
                    ev[1] += 1
                    ev[2].add(r.get("ticker"))
                    ev[3] = fm
                    X["tickers"].add(r.get("ticker"))
                    X["events"].add(e)
                    X["per_mkt"].append(d)
                    pt = _f(r.get("projected_total"))
                    for b in PROJ_BARS:
                        if pt >= b:
                            bb = X["bars"][fm][b]
                            bb[0] += d
                            bb[1] += 1
        _say(log, f"{os.path.basename(path)}: {len(full)} full refreshes")

    def done(X: dict, top: int = 60) -> dict:
        n = X["nref"]

        def avg(x):
            return round(x / n, 2) if n else None

        pm = sorted(X["per_mkt"])
        return {"refreshes": n, "first": X["first"], "last": X["last"],
                "avg_markets": round(sum(X["cnt"]) / n, 1) if n else None,
                "avg_usd_per_day_x1": avg(sum(X["tot"])), "avg_usd_per_day_schedule": avg(sum(X["sched"])),
                "min_usd_per_day": round(min(X["tot"]), 2) if X["tot"] else None,
                "max_usd_per_day": round(max(X["tot"]), 2) if X["tot"] else None,
                "distinct_markets": len(X["tickers"]), "distinct_events": len(X["events"]),
                "median_market_usd_per_day": round(pm[len(pm) // 2], 3) if pm else None,
                "by_family": sorted(({"family": k, "avg_usd_per_day": avg(v[0]), "avg_sched": avg(v[1]),
                                      "avg_markets": round(v[2] / n, 1), "distinct_markets": len(v[3]),
                                      "distinct_events": len(v[4])} for k, v in X["fam"].items()),
                                    key=lambda x: -(x["avg_usd_per_day"] or 0)),
                "by_series": sorted(({"series": k, "family": fam(k), "avg_usd_per_day": avg(v[0]),
                                      "avg_sched": avg(v[1]), "avg_markets": round(v[2] / n, 1),
                                      "distinct_markets": len(v[3]), "distinct_events": len(v[4])}
                                     for k, v in X["ser"].items()), key=lambda x: -(x["avg_usd_per_day"] or 0))[:top],
                "by_event": sorted(({"event": k, "family": v[3], "avg_usd_per_day": avg(v[0]),
                                     "avg_markets": round(v[1] / n, 1), "distinct_markets": len(v[2])}
                                    for k, v in X["evs"].items()), key=lambda x: -(x["avg_usd_per_day"] or 0))[:40],
                "bars_by_family": {f: {str(b): [round(v[b][0], 4), v[b][1]] for b in PROJ_BARS}
                                   for f, v in X["bars"].items()}}

    return {kind: done(X) for kind, X in P.items()}


def net_pool(by_family: List[dict], rates: Dict[str, float]) -> dict:
    """The held-out pool's $/day less its fills, each family at its rate ($ per quoted
    market-day, from the bot's own sub-$1.10 periods)."""
    reward = sum(_f(p.get("avg_usd_per_day")) for p in by_family)
    cost = sum(_f(rates.get(p["family"])) * _f(p.get("avg_markets")) for p in by_family)
    unrated = sum(_f(p.get("avg_usd_per_day")) for p in by_family if rates.get(p["family"]) is None)
    return {"reward": round(reward, 2), "fills": round(cost, 2), "net": round(reward + cost, 2),
            "reward_without_a_rate": round(unrated, 2),
            "by_family": sorted(({"family": p["family"], "reward": _f(p.get("avg_usd_per_day")),
                                  "markets": _f(p.get("avg_markets")),
                                  "net": round(_f(p.get("avg_usd_per_day"))
                                               + _f(rates.get(p["family"])) * _f(p.get("avg_markets")), 2)}
                                 for p in by_family), key=lambda x: -x["net"])}


def bar_replay(pool: dict, rates: Dict[str, float]) -> List[dict]:
    """The entry bar replayed on the held-out pool: at each projected-$ bar, the markets
    that would enter, their $/day and their fills at the family rates (per refresh)."""
    n = pool.get("refreshes") or 0
    out = []
    for b in PROJ_BARS:
        rew = mk = cost = 0.0
        for f, v in (pool.get("bars_by_family") or {}).items():
            e, c = v.get(str(b), [0.0, 0])
            rew += e
            mk += c
            cost += _f(rates.get(f)) * c
        out.append({"bar": b, "markets": round(mk / n, 1) if n else None, "reward": round(rew / n, 2) if n else None,
                    "fills": round(cost / n, 2) if n else None, "net": round((rew + cost) / n, 2) if n else None})
    return out


def unquoted_bar_blocked(cache_dir: str) -> dict:
    """The unenrolled series the dashboard finds blocked by the payout bar even at x3."""
    try:
        with open(os.path.join(cache_dir, "api_unquoted.pkl"), "rb") as fh:
            uq = pickle.load(fh)
        rows = (uq.get("val") or {}).get("rows") or []
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}
    blocked = [r for r in rows if (r.get("x3_bar") or 0) == 0 and (r.get("quotable") or 0) > 0]
    return {"at": uq.get("at"), "series": len(blocked), "x1": round(sum(_f(r.get("x1")) for r in blocked), 2),
            "x3": round(sum(_f(r.get("x3")) for r in blocked), 2),
            "top": [{"series": r.get("series"), "x1": r.get("x1"), "x3": r.get("x3"), "call": r.get("call")}
                    for r in sorted(blocked, key=lambda r: -_f(r.get("x3")))[:10]]}


def pace_offs(runlogs: str) -> dict:
    """The waves' pace-offs (strikes paced off under the floor), from every pace_off.jsonl."""
    po = []
    base = os.path.normpath(runlogs).count(os.sep)
    for root, dirs, files in os.walk(runlogs):
        if os.path.normpath(root).count(os.sep) - base >= 1:
            dirs[:] = []                    # the watch folders sit right under run-logs
        if "pace_off.jsonl" in files:
            with open(os.path.join(root, "pace_off.jsonl"), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        po.append(json.loads(line))
                    except ValueError:
                        pass
    pp = defaultdict(lambda: [0, 0.0])
    for r in po:
        k = (str(r.get("wave")), str(r.get("period")))
        pp[k][0] += 1
        pp[k][1] += _f(r.get("proj"))
    return {"n": len(po), "markets": len({r.get("ticker") for r in po}),
            "by_period": [{"wave": k[0], "period": k[1], "markets": v[0], "proj_usd": round(v[1], 2)}
                          for k, v in sorted(pp.items(), key=lambda kv: kv[0][1])]}


def run_cost(status_dir: str = None, out_dir: str = None, snap_days: int = 7, top: int = 15,
             log=print, t0: Optional[float] = None, cut: Optional[float] = None) -> dict:
    d = status_dir or STATUS_DIR
    out_dir = out_dir or os.path.join(d, "daily_review", "moat")
    import imm_quoted_windows as qw
    cache_dir = os.path.join(d, "dashboard", "cache")
    fam2 = qw.default_family_fn(cache_dir)

    def family(s: str) -> str:
        return fam2(s)[0]

    runlogs = os.path.dirname(os.path.normpath(d))
    try:
        with open(os.path.join(runlogs, "pvd-scan", "waves.json"), encoding="utf-8") as fh:
            waves = (json.load(fh) or {}).get("waves") or {}
        wave_series = frozenset(s for e in waves.values() for s in (e.get("series") or []))
    except (OSError, ValueError, AttributeError):
        wave_series = frozenset()
    rows, hand, info = measure_periods(d, family, wave_series, t0=t0, cut=cut, log=log)
    res = {"run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "window": info}
    res["cost"] = summarize_cost(rows, info["t0"], info["cut"], top)
    snaps = sorted(glob.glob(os.path.join(d, "selection_snapshot_*.jsonl")))[-snap_days:]
    pools = held_out_pool(snaps, family, log=log)
    res["held_out"] = pools["payout_floor"]
    res["hopeless"] = {k: v for k, v in pools["hopeless"].items() if not k.startswith("by_") and k != "bars_by_family"}
    rates = {"whole window": family_rates(res["cost"], "sub"), "recent half": family_rates(res["cost"], "sub_second"),
             "first half": family_rates(res["cost"], "sub_first"), "all periods": family_rates(res["cost"], "all")}
    res["netted"] = {k: net_pool(res["held_out"]["by_family"], r) for k, r in rates.items()}
    res["bars"] = {k: bar_replay(res["held_out"], rates[k]) for k in ("whole window", "recent half")}
    res["unquoted"] = unquoted_bar_blocked(cache_dir)
    res["pace_offs"] = pace_offs(runlogs)
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.join(out_dir, f"payout_floor_cost_{datetime.now(timezone.utc):%Y-%m-%d}")
    cols = ["t", "s", "fam", "wave", "start", "end", "acc", "hrs", "fills", "cts", "pnl", "unval_cts"]
    with open(stem + "_periods.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols + ["hand_session"])
        for r, h in [(r, 0) for r in rows] + [(r, 1) for r in hand]:
            w.writerow([round(r[c], 5) if isinstance(r[c], float) else r[c] for c in cols] + [h])
    with open(stem + ".json", "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1, default=str)
    res["files"] = [stem + ".json", stem + "_periods.csv"]
    return res


def _money(x) -> str:
    return "n/a" if x is None else f"${x:,.2f}"


def render_cost(res: dict) -> str:
    w, c, ho = res["window"], res["cost"], res["held_out"]
    L = [f"Payout minimum $1.00 -> $0.01: the cost side and what opens up "
         f"(reward MODELLED, fills MEASURED to date), {w['from'][:10]} -> {w['to'][:16]}Z, {w['days']} days", ""]
    wf = c["windfall"]
    L.append(f"WINDFALL (paid from the switch, no change of ours): {_money(wf['per_day'])}/day on "
             f"{wf['periods']:,} quoted market-periods that ended under $1.00 (waves {_money(wf['wave_per_day'])}/day); "
             f"by half: {_money(c['halves']['first']['windfall_per_day'])} then "
             f"{_money(c['halves']['second']['windfall_per_day'])}/day")
    L.append("  by family /day: " + ", ".join(f"{k} {v:.2f}" for k, v in list(wf["by_family_per_day"].items())[:8]))
    L += ["", "COST by period accrual band (net = reward + fills, as if Kalshi paid every one):",
          f"  {'band':<10}{'n':>7}{'w/fill':>8}{'reward':>11}{'fills':>11}{'net':>11}{'fill/qd':>9}{'tax':>7}"]
    for b in c["bands"]:
        L.append(f"  {b['band']:<10}{b['n']:>7,}{b['with_fills'] / b['n']:>8.0%}{b['acc']:>11,.0f}{b['pnl']:>11,.0f}"
                 f"{b['net']:>11,.0f}{(b['fill_qd'] or 0):>9.3f}{(b['tax'] if b['tax'] is not None else 0):>7.2f}")
    s = c["sub"]
    L.append(f"  under $1.10: net {_money(s['net'])} ({_money(s['per_day'])}/day); {s['no_fill_share']:.0%} had no fill; "
             f"with fills median {_money(s['with_fills_median_pnl'])}")
    wo = c["worst"]
    L.append(f"  worst 25: {_money(wo['pnl'])} ({(wo['share_of_fill_loss'] or 0):.0%} of the fill loss, "
             f"{wo['single_fill']} single fills); net without them {_money(wo['net_without'])}")
    for h in ("first", "second"):
        x = c["halves"][h]
        L.append(f"  {h} half ({x['days']} d): under $1.10 net {_money(x['sub']['net'])} ({_money(x['sub_per_day'])}/day), "
                 f"fill/qd {x['sub']['fill_qd']}; without its worst 25 {_money(x['sub_net_without_worst25'])}")
    for p in c["persistence"]:
        L.append(f"  persistence by {p['key']}: {p['n']} keys, rank corr fill/qd {p['rank_corr_fill_qd']}, "
                 f"net/qd {p['rank_corr_net_qd']} (first-half positive -> second half "
                 f"{p['first_half_positive']['second_net_qd']}/qd; negative -> {p['first_half_negative']['second_net_qd']}/qd)")
    L += ["", f"OPPORTUNITY: held out as payout_floor over {ho['refreshes']} full refreshes "
              f"({str(ho['first'])[:16]} -> {str(ho['last'])[:16]}): {ho['avg_markets']} markets at a time, "
              f"{_money(ho['avg_usd_per_day_x1'])}/day at x1 ({_money(ho['avg_usd_per_day_schedule'])} on the size "
              f"schedule), range {_money(ho['min_usd_per_day'])}-{_money(ho['max_usd_per_day'])}; "
              f"{ho['distinct_markets']:,} markets in {ho['distinct_events']:,} events; median market "
              f"{_money(ho['median_market_usd_per_day'])}/day"]
    for k, v in res["netted"].items():
        L.append(f"  netted at the {k:<12} family rates: fills {_money(v['fills'])}/day -> net {_money(v['net'])}/day")
    L.append("  by family (reward, net at the whole-window / recent-half rates):")
    recent = {x["family"]: x["net"] for x in res["netted"]["recent half"]["by_family"]}
    for x in res["netted"]["whole window"]["by_family"][:14]:
        L.append(f"    {x['family'][:26]:<26} {x['reward']:>7.2f} {x['net']:>8.2f} {recent.get(x['family'], 0):>8.2f}")
    L.append("  entry bar replayed (projected $ per period >= bar): markets, reward, net at whole / recent rates")
    for a, b in zip(res["bars"]["whole window"], res["bars"]["recent half"]):
        L.append(f"    >= ${a['bar']:<5} {a['markets']:>6} mkts {_money(a['reward']):>9} {_money(a['net']):>9} {_money(b['net']):>9}")
    L.append("  top series: " + ", ".join(f"{x['series']} {x['avg_usd_per_day']:.2f}" for x in ho["by_series"][:12]))
    uq, po = res["unquoted"], res["pace_offs"]
    if not uq.get("error"):
        L.append(f"  unenrolled series blocked by the bar even at x3: {uq['series']} (${uq['x1']:.2f}/day x1, ${uq['x3']:.2f} x3)")
    L.append(f"  wave pace-offs on file: {po['n']} rows, {po['markets']} markets")
    L += ["", "Fill rates are per quoted market-day on the bot's own sub-$1.10 periods; the pool is at x1 all day.",
          "A pick list drawn from fill history is only as good as the persistence line above."]
    if res.get("files"):
        L.append("wrote: " + "; ".join(res["files"]))
    return "\n".join(L)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--cost", action="store_true", help="measure the cost side and net the opportunity (heavy)")
    ap.add_argument("--snap-days", type=int, default=7)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--from", dest="t0", default=None, help="window start, ISO UTC (default: the fills sink's first day)")
    ap.add_argument("--to", dest="cut", default=None, help="window end, ISO UTC (default: the hourly cache's last hour)")
    a = ap.parse_args(argv)

    def when(x):
        d = _ts(x) if x else None
        if x and d is None:
            ap.error(f"not an ISO time: {x}")
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp() if d else None

    if a.cost:
        try:                                    # heavy: never crowd the bot (the box is short of RAM and CPU)
            import psutil
            psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        except Exception:  # noqa: BLE001 -- not Windows, or no psutil: run as is
            pass
        res = run_cost(out_dir=a.out_dir, snap_days=a.snap_days, top=a.top, t0=when(a.t0), cut=when(a.cut),
                       log=None if a.json else (lambda *x: print(time.strftime("%H:%M:%S"), *x, flush=True)))
        print(json.dumps(res, indent=1, default=str) if a.json else render_cost(res))
        return 0
    s = study(top=a.top)
    print(json.dumps(s, indent=1) if a.json else render(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
