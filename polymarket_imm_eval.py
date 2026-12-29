"""Score a polymarket_imm run: estimated rewards vs fills marked to outcome.

  python polymarket_imm_eval.py run-logs/polymarket-imm/pregame-wide/paper
  python polymarket_imm_eval.py run-logs/polymarket-imm/live --since 2026-10-04T23:15

Rewards integrate each cycle row's est_day over the time to that market's next
row, with gaps capped at 3x the run's median cycle so a restart isn't credited.
Fills are marked at settlement when the market has resolved (the YES side's
price is the payout), else at the current dust-free mid, plus the maker rebate.
Paper fills are deliberately pessimistic (polymarket_imm.paper_filled).
Grouped by program: the main slice's programId from the selection log.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional

import polymarket_imm as pm
from polymarket_us_client import PolymarketUSClient, PolymarketUSError


def rows(run_dir: str, name: str, since: Optional[datetime]) -> List[dict]:
    out = []
    for path in sorted(glob.glob(os.path.join(run_dir, f"{name}_*.jsonl"))):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                ts = pm.parse_ts(r.get("ts"))
                if ts is None or (since and ts < since):
                    continue
                r["_ts"] = ts
                out.append(r)
    return out


def yes_value(client: PolymarketUSClient, slug: str) -> (Optional[float], str):
    """(YES value in dollars, 'settled'|'mid'|'none')."""
    try:
        m = client.market(slug)
        if m.get("status") == "MARKET_STATUS_RESOLVED":
            for side in m.get("marketSides") or []:
                if side.get("long"):
                    return float(side.get("price")), "settled"
        bids, offers = pm.parse_book(client.book(slug))
        mark = pm.real_mark(bids, offers, 10.0)
        return (mark / pm.PIPS, "mid") if mark is not None else (None, "none")
    except (PolymarketUSError, TypeError, ValueError):
        return None, "none"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--since", help="ISO UTC start (default: everything in the dir)")
    args = ap.parse_args()
    since = pm.parse_ts(args.since + ("" if args.since.endswith("Z") or "+" in args.since else "Z")) \
        if args.since else None

    program_of: Dict[str, str] = {}
    for r in rows(args.run_dir, "selection", since):
        for ch in r.get("chosen") or []:
            if ch.get("programs"):
                program_of[ch["slug"]] = ch["programs"][0]

    cycles = rows(args.run_dir, "cycle", since)
    by_mkt = defaultdict(list)
    for r in cycles:
        by_mkt[r["slug"]].append(r)
    gaps = [(b["_ts"] - a["_ts"]).total_seconds()
            for rs in by_mkt.values() for a, b in zip(rs, rs[1:])]
    cap = 3 * statistics.median(gaps) if gaps else 60.0
    rewards = defaultdict(float)
    quoted_hours = defaultdict(float)
    for slug, rs in by_mkt.items():
        for a, b in zip(rs, rs[1:]):
            dt = min((b["_ts"] - a["_ts"]).total_seconds(), cap)
            rewards[slug] += (a.get("est_day") or 0.0) / 86400.0 * dt
            if a.get("resting"):
                quoted_hours[slug] += dt / 3600.0

    client = PolymarketUSClient()
    fills = rows(args.run_dir, "fills", since)
    values = {s: yes_value(client, s) for s in {f["slug"] for f in fills}}
    fill_pnl = defaultdict(float)
    fill_n = defaultdict(int)
    settled = defaultdict(int)
    for f in fills:
        val, how = values[f["slug"]]
        if val is None:
            continue
        px, qty = float(f["price"]), float(f["qty"])
        pnl = (val - px) * qty if f["side"] == "bid" else (px - val) * qty
        pnl += pm.MAKER_REBATE_THETA * qty * px * (1 - px)
        fill_pnl[f["slug"]] += pnl
        fill_n[f["slug"]] += 1
        settled[f["slug"]] += how == "settled"

    halts = rows(args.run_dir, "toxic_halts", since)
    guards = rows(args.run_dir, "guards", since)

    prog = defaultdict(lambda: {"mkts": set(), "hours": 0.0, "rew": 0.0, "fills": 0,
                                "settled": 0, "pnl": 0.0, "halts": 0})
    for slug in set(by_mkt) | set(fill_pnl):
        p = prog[program_of.get(slug, "?")]
        p["mkts"].add(slug)
        p["hours"] += quoted_hours[slug]
        p["rew"] += rewards[slug]
        p["fills"] += fill_n[slug]
        p["settled"] += settled[slug]
        p["pnl"] += fill_pnl[slug]
    for h in halts:
        prog[program_of.get(h["slug"], "?")]["halts"] += 1

    span = (max(r["_ts"] for r in cycles) - min(r["_ts"] for r in cycles)).total_seconds() / 3600 \
        if cycles else 0.0
    print(f"{args.run_dir}: {span:.1f}h of cycles, {len(by_mkt)} markets, {len(fills)} fills, "
          f"{len(halts)} halts/breakers, {len(guards)} anchor stand-downs\n")
    hdr = (f"{'program':44} {'mkts':>4} {'q-hrs':>6} {'est rew':>8} {'fills':>5} "
           f"{'settld':>6} {'fill P&L':>8} {'net':>8} {'halts':>5}")
    print(hdr)
    print("-" * len(hdr))
    tot = {"rew": 0.0, "pnl": 0.0, "fills": 0}
    for name, p in sorted(prog.items(), key=lambda kv: -(kv[1]["rew"] + kv[1]["pnl"])):
        net = p["rew"] + p["pnl"]
        tot["rew"] += p["rew"]
        tot["pnl"] += p["pnl"]
        tot["fills"] += p["fills"]
        print(f"{name[:44]:44} {len(p['mkts']):>4} {p['hours']:>6.1f} {p['rew']:>8.2f} "
              f"{p['fills']:>5} {p['settled']:>6} {p['pnl']:>8.2f} {net:>8.2f} {p['halts']:>5}")
    print("-" * len(hdr))
    print(f"{'TOTAL':44} {'':>4} {'':>6} {tot['rew']:>8.2f} {tot['fills']:>5} {'':>6} "
          f"{tot['pnl']:>8.2f} {tot['rew'] + tot['pnl']:>8.2f}")
    print("\nest rew = estimated rewards (unverified until Polymarket pays); fill P&L at "
          "settlement where resolved, else current mid; paper fills are pessimistic.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
