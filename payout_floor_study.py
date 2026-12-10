#!/usr/bin/env python3
"""payout_floor_study.py -- what Kalshi's payout minimum moving from $1.00 to $0.01 is worth
to the IMM, on the latest data (Jack 2026-12-10: "make sure my systems and strategy adjust
correspondingly"; the switch plan, payout_floor_watch.PLAN, re-runs this before each of
its decisions). Read-only: it writes nothing.

Two numbers, both MODELLED (the bot's own reward estimate) and before trading costs:

  floored away  the accrual the $1.00 floor threw away on markets the bot DID quote:
                reward_calibration.json's settled events since the estimator's cutover,
                est minus est_floor per series (imm_reward_recon floors each market's
                accrual per program period). Under a $0.01 floor those periods pay.
  held out      the markets the bot's selection held out as "payout_floor" at its last
                full universe refresh (selection_snapshot_<UTC day>.jsonl): their count,
                est $/day and projected total. Under a $0.01 floor most would pass the
                exchange's line; the bot's own entry bar (MIN_EST_TOTAL) decides the rest.

What it does not measure: the trading P&L of the market-periods that finished under $1
(the cost side of quoting them), the wave strikes the pacers turn off under $0.75, or
how other makers change their size once every cent pays.

  python payout_floor_study.py [--top 15] [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from typing import Dict, List, Optional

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
    L += ["", "Not measured here: the trading P&L of sub-$1 market-periods (the cost side), the wave pace-offs,",
          "and how other makers' size changes once every cent pays."]
    return "\n".join(L)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    s = study(top=a.top)
    print(json.dumps(s, indent=1) if a.json else render(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
