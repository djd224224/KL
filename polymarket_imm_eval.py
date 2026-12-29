"""Score a polymarket_imm run: estimated rewards vs fills marked to outcome.

  python polymarket_imm_eval.py run-logs/polymarket-imm/pregame-wide/paper
  python polymarket_imm_eval.py run-logs/polymarket-imm/live --since 2026-10-04T23:15
  python polymarket_imm_eval.py --fair-test --live   the live test's days against its pass bar
  python polymarket_imm_eval.py --fair-test          the same for the paper run of 2026-12-28/29

Rewards integrate each cycle row's est_day over the time to that market's next
row, with gaps capped at 3x the run's median cycle so a restart isn't credited.
Fills are marked at settlement when the market has resolved (the YES side's
price is the payout), else at the current dust-free mid, plus the maker rebate.
Paper fills follow our place in the queue (polymarket_imm.paper_fill); runs before
2026-12-28 filled in full whenever a trade reached our price.
Grouped by program: the main slice's programId from the selection log.

--fair-test reads the bot's own daily rows and prints PASS, FAIL or RUNNING. The bar is
fixed before the run, in fair-test/test.json ("pass"); its dollars are not in this repo.
A live day counts what Polymarket paid once that is listed, and the model until then: how much
of the model gets paid is the thing live can show and paper cannot.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import polymarket_imm as pm
from polymarket_fair import read_json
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


def yes_value(client: PolymarketUSClient, slug: str) -> Tuple[Optional[float], str]:
    """(YES value in dollars, 'settled'|'mid'|'none')."""
    try:
        paid = pm.resolved_yes(client.market(slug))
        if paid is not None:
            return paid, "settled"
        bids, offers = pm.parse_book(client.book(slug))
        mark = pm.real_mark(bids, offers, 10.0)
        return (mark / pm.PIPS, "mid") if mark is not None else (None, "none")
    except (PolymarketUSError, TypeError, ValueError):
        return None, "none"


# ---------------------------------------------------------------------------
# The fair test's pass check
# ---------------------------------------------------------------------------

BAR = {"days": 7,              # full ET days needed
       "min_up": 0.85,         # a full day: up and allowed to quote for this much of it
       "min_rewards": 0.0,     # $ a full day, modelled: test.json sets it
       "max_loss_share": 0.5,  # trading loss over modelled rewards, every day counted
       "min_fills": 50,        # fewer says nothing about trading loss
       "min_paid": 0.5}        # live: what Polymarket paid over what the model said


def fair_verdict(days: List[dict], bar: dict, paid: Optional[Dict[str, float]] = None) -> Tuple[str, List[str]]:
    """PASS / FAIL / RUNNING and why, from the bot's `daily` rows. A day cut short is not
    one of the full days, but its loss still counts: a crash can't hide a bad day.
    `paid` ({day: $}) makes it a live run."""
    bar = {**BAR, **bar}
    full = [d for d in days if (d.get("up_share") or 0) >= bar["min_up"]]
    credited = [d for d in days if d["day"] in (paid or {})]
    got = sum(paid[d["day"]] for d in credited)
    model = sum(d.get("est_rewards") or 0.0 for d in credited)
    rewards = got + sum(d.get("est_rewards") or 0.0 for d in days if d not in credited)
    pnl = sum(d.get("trading_pnl") or 0.0 for d in days)
    fills = sum(d.get("fills") or 0 for d in days)
    avg = sum(d.get("est_rewards") or 0.0 for d in full) / len(full) if full else 0.0
    halted = [d["day"] for d in days if d.get("halted")]
    need = [(len(full) >= bar["days"], f"full days {len(full)} of {bar['days']} ({len(days)} in all)"),
            (fills >= bar["min_fills"], f"{'paper ' if paid is None else ''}fills {fills} of {bar['min_fills']}")]
    tests = [(avg >= bar["min_rewards"],
              f"modelled rewards ${avg:.2f} a full day, bar ${bar['min_rewards']:.2f}"),
             (-pnl <= bar["max_loss_share"] * rewards,
              f"trading P&L {pnl:+.2f} against ${rewards:.2f} of "
              f"{'modelled rewards' if not credited else 'rewards, paid where listed'}, "
              f"bar: lose at most {bar['max_loss_share']:.0%} of them"),
             (not halted, "loss stop " + (f"hit on {', '.join(halted)}" if halted else "not hit"))]
    if paid is not None:
        need.append((len(credited) >= bar["days"], f"days Polymarket has paid {len(credited)} of {bar['days']}"))
        if model > 0:
            tests.append((got >= bar["min_paid"] * model, f"paid ${got:.2f} where the model said ${model:.2f}: "
                          f"{got / model:.0%}, bar {bar['min_paid']:.0%}"))
    lines = [("ok     " if ok else "short  ") + text for ok, text in need]
    if not full:
        tests[0] = (True, f"no full day yet to hold against the bar, ${bar['min_rewards']:.2f} a day")
    lines += [("ok     " if ok else "MISS   ") + text for ok, text in tests]
    if halted:
        return "FAIL", lines
    if not all(ok for ok, _ in need):
        return "RUNNING", lines
    return ("PASS" if all(ok for ok, _ in tests) else "FAIL"), lines


def fair_test_report(cfg: pm.Config, live: bool = False, now: Optional[datetime] = None) -> str:
    test = pm.test_json(cfg)
    run_dir = os.path.join(cfg.status_root, cfg.name, "live" if live else "paper")
    since = test.get("scored_from") or ""        # ET day: a rule changed mid-run restarts the count
    days = {r["day"]: r for r in rows(run_dir, "daily", None) if r.get("day") and r["day"] >= since}
    paid = {d: sum(f.values()) for d, f in (read_json(os.path.join(run_dir, "earnings.json")).get("days")
                                            or {}).items()} if live else None
    verdict, lines = fair_verdict([days[d] for d in sorted(days)], test.get("pass") or {}, paid)
    out = [f"Polymarket US fair test, {'live' if live else 'paper'}: {verdict}"] + ["  " + x for x in lines]
    if not test.get("pass"):
        out.append("  no pass bar in test.json: its dollar bar reads as $0")
    if days:
        out.append(f"\n  {'day':10} {'up':>5} {'modelled':>8} {'paid':>8} {'trading':>8} {'fills':>5}  modelled by family")
    for d, r in sorted(days.items()):
        fams = ", ".join(f"{k} {v:.2f}" for k, v in (r.get("rewards_by_family") or {}).items())
        out.append(f"  {d} {r.get('up_share') or 0:>5.0%} {r.get('est_rewards') or 0:>8.2f} "
                   f"{format((paid or {}).get(d, 0.0), '.2f') if d in (paid or {}) else '-':>8} "
                   f"{r.get('trading_pnl') or 0:>+8.2f} {r.get('fills') or 0:>5}  {fams}"
                   + ("  LOSS STOP" if r.get("halted") else ""))
    st = read_json(os.path.join(run_dir, "status.json"))
    seen = pm.parse_ts(st.get("updated_at"))
    if seen is None:
        out.append("  no status yet: the bot has not run")
    else:
        t = st.get("today") or {}
        out.append(f"  today so far: up {t.get('up_share') or 0:.0%}, modelled rewards {t.get('est_rewards') or 0:.2f}, "
                   f"trading {t.get('trading_pnl') or 0:+.2f}, {t.get('fills') or 0} fills, "
                   f"{len(st.get('markets') or [])} markets, fairs {(st.get('fairs') or {}).get('with_fair')}")
        age = ((now or datetime.now(timezone.utc)) - seen).total_seconds() / 60
        if age > 15:
            out.append(f"  NOT RUNNING: the last status is {age:.0f} minutes old")
        for key, n in sorted((st.get("trouble") or {}).items()):
            out.append(f"  since the last start: {key} {n}")
    if not live:
        out.append("  Rewards are modelled. Paper can't show rivals reacting to our size, and "
                   "October's credits came in well under the model.")
    return "\n".join(out)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", nargs="?")
    ap.add_argument("--since", help="ISO UTC start (default: everything in the dir)")
    ap.add_argument("--fair-test", action="store_true", help="the fair test against its pass bar")
    ap.add_argument("--live", action="store_true", help="with --fair-test: the live run's days")
    args = ap.parse_args(argv)
    if args.fair_test:
        print(fair_test_report(pm.Config.fair_test(), args.live))
        return 0
    if not args.run_dir:
        ap.error("run_dir or --fair-test")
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
          "settlement where resolved, else current mid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
