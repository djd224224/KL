#!/usr/bin/env python3
"""Readout of the weather bot's rain-day sizing (Jack 2026-12-02: "Scale up
to 1.25x on rainy day forecasts in cities, scale down to 0.75x on dry
forecast days in cities and report results in 2 weeks"; 69f28cf, live from
the 2026-12-02 morning run).

Written before any result came in, so the readout cannot be fitted to them:

0. On fills before the PINNED cutoff, in every window. The day-of cutoffs
   were pinned to UTC from the 2026-12-03 run (48c3940; Jack 2026-12-02:
   "pin the cutoffs to UTC now"): 14:05 UTC East + Louisville, 15:05 UTC the
   rest. Before that, from 11/01, they sat an hour later (09:05 / 10:05
   CST), and that hour lost -6.5c a contract in November. So a morning
   order's fill at or after its city's pinned cutoff is left out everywhere
   -- the 14 days before, Dec 02 (still on the old cutoffs) and the
   June-November rates below -- and the report counts what it left out.
   Set 12/02, before any fill from the window had settled.
1. P&L of the bot's own day-of fills by the order's rain flag (is_wet: the
   run's NWS short forecast mentions rain), valued at settlement as the
   weather P&L email values them (high_temp_digest_pnl.build()): contracts,
   P&L, cents a contract, how often the bands hit vs the break-even, with a
   day-bootstrap 90% range on cents a contract.
2. Against the June-November 2026 rates on the same basis (the bot's own
   fills replayed 12/01, those before the pinned cutoff): rain +13.3c a
   contract, dry +2.4c. On all fills -- the rates the change was made on --
   they were rain +12.0c, dry +1.2c; the hour left out held 2,018 rain and
   5,610 dry contracts.
3. Did the size change happen: contracts ordered per market and run, rain
   and dry, in the window vs the 14 market days before it (1.25x / 0.75x
   expected), and the wx_size_mult the orders logged.
4. Did the extra size fill: fill rate (filled / ordered contracts), rain and
   dry, window vs before. Reported, not alarmed on: with no change at all the
   rain-day fill rate went 11.8% (Nov 4-17) -> 3.1% (Nov 18 - Dec 1).
5. The change's P&L, MODELLED: actual minus the same fills at the old size
   (rain P&L / 1.25 + dry P&L / 0.75), on the assumption the 12/01 replay
   supports (fills shrink in proportion when orders shrink). A model, not a
   measurement.

Decision rule, also fixed now: two weeks cannot confirm a 10c edge (the day
bootstrap shows how wide it is). Calibrated on the 170 rolling 14-day
windows of Jun 1 - Nov 30 2026 (old sizing), fills before the pinned
cutoff: rain-day fills earned a median +13.0c, lost money in 10% of
windows (10th percentile 0.0c), and the worst window was the last one, Nov
17-30, at -29.4c; dry-day fills: median +4.6c, losing 18%, 10th percentile
-3.0c. (On all fills: rain median +11.5c, 10th percentile -0.3c, worst
-23.3c; dry losing 24%, 10th percentile -4.4c.) The readout says WATCH when
rain-day or dry-day fills land under that 10th percentile (a 1-in-10
window under the old regime); otherwise keep it running and read again at
6 weeks.

    python kxhigh_rain_size_readout.py --start 2026-12-02 --end 2026-12-15          # print
    python kxhigh_rain_size_readout.py --start 2026-12-02 --end 2026-12-15 --email  # and email it

Revert without a deploy: repo variables KXHIGH_WET_SIZE_MULT and
KXHIGH_DRY_SIZE_MULT both 1.0.
"""
import argparse
import datetime as dt
import random
import sys
from collections import defaultdict
from typing import Dict, List, Optional

import high_temp_digest_pnl as hp

try:
    from zoneinfo import ZoneInfo
    CT = ZoneInfo("America/Chicago")
except Exception:  # pragma: no cover
    import pytz
    CT = pytz.timezone("America/Chicago")

# c/ct, the bot's own fills Jun 1 - Nov 30 2026 before the pinned cutoff
# (all fills: rain +12.0, dry +1.2 -- the rates the change was made on)
PRIOR = {"wet": 13.3, "dry": 2.4}
PRIOR_ALL_FILLS = {"wet": 12.0, "dry": 1.2}
# 10th percentile of the 170 rolling 14-day windows, same basis (all fills: -0.3 / -4.4)
WINDOW_P10 = {"wet": 0.0, "dry": -3.0}

# The day-of cutoffs pinned to UTC (48c3940): 14:05 UTC for these cities
# (09:05 CDT / 08:05 CST), 15:05 UTC for the rest. City codes as in
# high_temp_digest_pnl.parse_ticker().
EAST_CUT9 = {"NY", "PHIL", "MIA", "TATL", "TDC", "TBOS", "TEWR", "TTTN", "TSDF"}


def pinned_cutoff_utc(ticker: str, day: dt.date) -> Optional[dt.datetime]:
    try:
        abv = hp.parse_ticker(ticker)[0]
    except (ValueError, IndexError):
        return None
    h = 14 if abv in EAST_CUT9 else 15
    return dt.datetime(day.year, day.month, day.day, h, 5, tzinfo=dt.timezone.utc)


def after_pinned_cutoff(f: dict, order: Optional[dict], day: dt.date) -> bool:
    """A morning order's fill at or after its city's pinned cutoff (the hour
    the local-clock cutoff added from 11/01 to 12/02). Unknown times count as
    before."""
    if not order or order.get("run_slot") != "morning":
        return False
    ts = f.get("fill_ts")
    if not isinstance(ts, dt.datetime):
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    cut = pinned_cutoff_utc(f["market_ticker"], day)
    return cut is not None and ts >= cut
WET_MULT, DRY_MULT = 1.25, 0.75
B = 4000


# ------------------------------------------------------------- pure parts

def fill_rows(days, fills, built, imm_ids, orders) -> List[dict]:
    """The bot's day-of fills on settled markets (an order from a morning or
    west_late run), valued as build() values them, with the order's rain flag
    and whether it came after the pinned cutoff ("late"; left out of the
    readout, counted)."""
    out = []
    for d in days:
        s = built.get(d)
        if not s:
            continue
        payout = {m["ticker"]: m["yes_payout"] for m in s["markets"]
                  if m["owner"] == "bot" and m["status"] == "settled" and m["yes_payout"] is not None}
        seen = set()
        for f in fills.get(d, []):
            if f["fill_id"] in seen:
                continue
            seen.add(f["fill_id"])
            t = f["market_ticker"]
            o = orders.get(str(f.get("client_order_id") or ""))
            if hp.owner_of(f, imm_ids.get(d, set())) != "bot" or t not in payout or not o:
                continue
            if o.get("run_slot") not in ("morning", "west_late") or o.get("is_wet") is None:
                continue
            n = float(f["filled_count"])
            pnl, cost = hp.fill_value(f["side"], f.get("action", "buy"), n, float(f["raw_yes_price_dollars"]),
                                      float(f["raw_no_price_dollars"]), float(f.get("fee_cost_dollars") or 0),
                                      payout[t])
            side_lost = payout[t] if f["side"] == "no" else 1 - payout[t]
            out.append({"day": d, "wet": bool(o["is_wet"]), "n": n, "cost": cost, "pnl": pnl,
                        "lost": float(side_lost), "late": after_pinned_cutoff(f, o, d)})
    return out


def summary(rows: List[dict], days: List[dt.date], seed: int = 5) -> Optional[dict]:
    if not rows:
        return None
    n = sum(r["n"] for r in rows)
    pnl = sum(r["pnl"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    by = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        by[r["day"]][0] += r["pnl"]
        by[r["day"]][1] += r["n"]
    vals = [by.get(d, [0.0, 0.0]) for d in days]
    rnd = random.Random(seed)
    sims = []
    for _ in range(B):
        pick = [rnd.choice(vals) for _ in days]
        cn = sum(v[1] for v in pick)
        if cn:
            sims.append(sum(v[0] for v in pick) / cn * 100)
    sims.sort()
    return {"contracts": n, "pnl": pnl, "cpc": pnl / n * 100, "hit": sum(r["n"] * r["lost"] for r in rows) / n,
            "breakeven": 1 - cost / n, "days": len(by),
            "lo": sims[int(0.05 * len(sims))] if sims else None, "hi": sims[int(0.95 * len(sims))] if sims else None}


def order_stats(orders: List[dict], filled: Dict[str, float], days: List[dt.date]) -> Dict[bool, dict]:
    """Ordered contracts per market-run and fill rate, by rain flag."""
    want = set(days)
    runs = defaultdict(float)
    tot = {True: [0.0, 0.0, set()], False: [0.0, 0.0, set()]}
    mults = {True: defaultdict(int), False: defaultdict(int)}
    for o in orders:
        if o.get("run_slot") not in ("morning", "west_late") or o.get("is_wet") is None:
            continue
        d = ticker_day(o["market_ticker"])
        if d not in want:
            continue
        w = bool(o["is_wet"])
        c = float(o.get("contracts") or 0)
        runs[(w, o["market_ticker"], str(o.get("run_id") or o.get("created_at")))] += c
        tot[w][0] += c
        tot[w][1] += filled.get(o["client_order_id"], 0.0)
        tot[w][2].add((o["market_ticker"], str(o.get("run_id") or o.get("created_at"))))
        m = o.get("wx_size_mult")
        mults[w]["none" if m is None else f"{float(m):g}"] += 1
    out = {}
    for w in (True, False):
        k = len(tot[w][2])
        out[w] = {"ordered": tot[w][0], "filled": tot[w][1], "market_runs": k,
                  "per_run": tot[w][0] / k if k else None,
                  "fill_rate": tot[w][1] / tot[w][0] if tot[w][0] else None, "mults": dict(mults[w])}
    return out


def modelled_change(wet: Optional[dict], dry: Optional[dict]) -> Optional[float]:
    """actual - the same fills at the old size (P&L / mult)."""
    if not wet and not dry:
        return None
    a = (wet or {"pnl": 0.0})["pnl"]
    b = (dry or {"pnl": 0.0})["pnl"]
    return (a - a / WET_MULT) + (b - b / DRY_MULT)


def flags(wet: Optional[dict], dry: Optional[dict]) -> List[str]:
    out = []
    for s, key, name in ((wet, "wet", "rain"), (dry, "dry", "dry")):
        if s and s["cpc"] < WINDOW_P10[key]:
            out.append(f"WATCH: {name}-day fills earned {s['cpc']:+.1f}c a contract, under the {WINDOW_P10[key]:+.1f}c "
                       f"10th percentile of Jun-Nov 14-day windows at the old sizing (fills before the pinned cutoff).")
    return out


def ticker_day(t: str) -> Optional[dt.date]:
    try:
        code = t.split("-")[1]
        return dt.date(2000 + int(code[:2]), hp.MONTHS.index(code[2:5]) + 1, int(code[5:7]))
    except (IndexError, ValueError):
        return None


def render(start, end, after_sum, before_sum, a_ord, b_ord, change, flg, late=None) -> str:
    def line(name, s):
        if not s:
            return f"  {name}: no settled day-of fills"
        return (f"  {name}: {hp.money(s['pnl'], sign=True)} on {s['contracts']:,.0f} contracts = {s['cpc']:+.1f}c a "
                f"contract (90% day-bootstrap {s['lo']:+.1f} to {s['hi']:+.1f}c), {s['days']} days; "
                f"bands hit {s['hit'] * 100:.0f}% vs {s['breakeven'] * 100:.0f}% break-even")

    out = [f"RAIN-DAY SIZING READOUT, market days {start:%b %d} - {end:%b %d} (rain x{WET_MULT:g}, dry x{DRY_MULT:g})",
           "", "P&L of the bot's day-of fills, valued at settlement:",
           line("rain days", after_sum[True]), line("dry days", after_sum[False]),
           f"  (June-November rates, fills before the pinned cutoff: rain +{PRIOR['wet']:.1f}c, dry +{PRIOR['dry']:.1f}c; "
           f"on all fills, the rates the change was made on: +{PRIOR_ALL_FILLS['wet']:.1f}c / "
           f"+{PRIOR_ALL_FILLS['dry']:.1f}c)",
           "", f"Same 14 market days before ({start - dt.timedelta(days=14):%b %d} - {start - dt.timedelta(days=1):%b %d}), "
           "old sizing:", line("rain days", before_sum[True]), line("dry days", before_sum[False]),
           "", "Did the size change happen (contracts ordered per market and run; fill rate = filled / ordered):"]
    for w, name, mult in ((True, "rain", WET_MULT), (False, "dry", DRY_MULT)):
        a, b = a_ord[w], b_ord[w]
        ratio = (a["per_run"] / b["per_run"]) if a["per_run"] and b["per_run"] else None
        out.append(f"  {name}: {b['per_run'] or 0:.0f} -> {a['per_run'] or 0:.0f} per market-run"
                   + (f" ({ratio:.2f}x; expected {mult:g}x)" if ratio else "")
                   + f"; fill rate {(b['fill_rate'] or 0) * 100:.1f}% -> {(a['fill_rate'] or 0) * 100:.1f}%"
                   + f"; logged wx_size_mult {a['mults']}")
    if change is not None:
        out += ["", f"The change's P&L (MODELLED: actual minus the same fills at the old size): "
                    f"{hp.money(change, sign=True)}"]
    if late:
        out += ["", "Left out, every window: morning fills at or after the pinned cutoff (14:05 UTC East + "
                    "Louisville, 15:05 UTC the rest; the bot's cutoff from the 12/03 run, 48c3940) -- "
                    + "; ".join(f"{k}: {hp.money(v['pnl'], sign=True)} on {v['n']:,.0f} contracts"
                                for k, v in late.items())]
    out += [""] + (flg or ["Nothing under the 1-in-10 line: keep it running and read again at 6 weeks."])
    out += ["Two weeks cannot confirm the rain-day edge; the 90% ranges above say how wide it still is."]
    out += ["", "Revert without a deploy: repo variables KXHIGH_WET_SIZE_MULT and KXHIGH_DRY_SIZE_MULT both 1.0."]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------- I/O

def fetch_orders(start: dt.date, end: dt.date) -> List[dict]:
    import send_weather_pnl_email as W
    return W.bq_range(f"""
        SELECT * FROM `{hp.PROJECT}.{hp.DATASET}.KXHIGH_orders`
        WHERE created_at BETWEEN DATETIME(DATE_SUB(@s, INTERVAL 2 DAY)) AND DATETIME(DATE_ADD(@e, INTERVAL 1 DAY))
        QUALIFY ROW_NUMBER() OVER (PARTITION BY client_order_id ORDER BY created_at DESC) = 1""", start, end)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Readout of the weather bot's rain-day sizing.")
    ap.add_argument("--start", required=True, help="first market day with the new sizing (2026-12-02)")
    ap.add_argument("--end", required=True, help="last market day to read")
    ap.add_argument("--email", action="store_true", help="also email it (the weather P&L email's settings)")
    a = ap.parse_args(argv)
    import send_weather_pnl_email as W
    start, end = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    after_days = [end - dt.timedelta(days=i) for i in range((end - start).days + 1)]
    before_days = [start - dt.timedelta(days=i) for i in range(1, len(after_days) + 1)]
    all_days = after_days + before_days
    fills, setts, acts, meta = W.fetch(all_days)
    built = W.build_all(all_days, fills, setts, acts, meta)
    imm = {d: hp.load_imm_fill_ids(d)[0] for d in all_days}
    orders_l = fetch_orders(min(all_days), max(all_days))
    orders = {o["client_order_id"]: o for o in orders_l}
    filled = defaultdict(float)
    for d in all_days:
        for f in fills.get(d, []):
            coid = str(f.get("client_order_id") or "")
            if after_pinned_cutoff(f, orders.get(coid), d):
                continue
            filled[coid] += float(f["filled_count"])
    res, late = {}, {}
    for name, ds in (("after", after_days), ("before", before_days)):
        rows = fill_rows(ds, fills, built, imm, orders)
        lt = [r for r in rows if r["late"]]
        if lt:
            late[name] = {"n": sum(r["n"] for r in lt), "pnl": sum(r["pnl"] for r in lt)}
        rows = [r for r in rows if not r["late"]]
        res[name] = {w: summary([r for r in rows if r["wet"] == w], sorted(ds)) for w in (True, False)}
    a_ord = order_stats(orders_l, filled, after_days)
    b_ord = order_stats(orders_l, filled, before_days)
    change = modelled_change(res["after"][True], res["after"][False])
    text = render(start, end, res["after"], res["before"], a_ord, b_ord, change,
                  flags(res["after"][True], res["after"][False]), late)
    print(text)
    if a.email:
        subject = f"Weather rain-day sizing: {start:%b %d} - {end:%b %d} readout"
        if not W.send(subject, "<pre style='font-size:13px'>" + text.replace("&", "&amp;").replace("<", "&lt;")
                      + "</pre>", text):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
