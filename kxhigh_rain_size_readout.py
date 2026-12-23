#!/usr/bin/env python3
"""Readout of the weather bot's rain-day sizing (Jack 2026-12-02: "Scale up
to 1.25x on rainy day forecasts in cities, scale down to 0.75x on dry
forecast days in cities and report results in 2 weeks"; 69f28cf, live from
the 2026-12-02 morning run; dry cut to 0.5x from the 2026-12-23 runs, Jack
2026-12-22: "Also cut dry to .5 while keeping wet at 1.25").

Written before any result came in, so the readout cannot be fitted to them
(what changed on 12/22, after the two-week read, is listed at the end):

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
   and dry, in the window vs as many market days before it (expected: the
   average wx_size_mult the orders logged), and those logged sizes with the
   market day each began.
4. Did the extra size fill: fill rate (filled / ordered contracts), rain and
   dry, window vs before. Reported, not alarmed on: with no change at all the
   rain-day fill rate went 11.8% (Nov 4-17) -> 3.1% (Nov 18 - Dec 1).
5. The change's P&L, MODELLED: actual minus the same fills at the old size
   (each fill's P&L / its order's wx_size_mult), on the assumption the 12/01
   replay supports (fills shrink in proportion when orders shrink). A model,
   not a measurement.

Decision rule, also fixed then: two weeks cannot confirm a 10c edge (the day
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

Changed 2026-12-22 (Jack: "Yes on both", to correcting the six-week read and
giving it an action), knowing the first 20 days (rain +8.4c, dry -4.7c):
- The line is the 10th percentile of windows as long as the one read
  (WINDOW_P10). A longer window averages out more luck, so its line is
  higher: at six weeks (Dec 02 - Jan 12, the 2027-01-13 read) rain +10.2c and
  dry +0.7c, not the two-week 0.0c / -3.0c. They come from the 142 rolling
  42-day windows of the same Jun-Nov fills, rebuilt 12/22; the same rebuild
  puts the 14-day lines at +0.1c / -3.0c.
- Cents a contract count every fill at one size (its contracts and P&L over
  its order's wx_size_mult). Otherwise the days at the smaller dry size would
  count for less than the days before them.
- ACTION (action()): dry losing money over six weeks or more = dry goes to
  0.5x. It was cut to 0.5x at once, so the readout checks that, and a further
  cut is Jack's call. No action has been set for rain.
- Days older than KXHIGH_fills_clean's 60 come from KXHIGH_fills_archive: by
  January the six weeks before Dec 02 are partly out of the 60 days.

    python kxhigh_rain_size_readout.py --start 2026-12-02 --end 2027-01-12          # print
    python kxhigh_rain_size_readout.py --start 2026-12-02 --end 2027-01-12 --email  # and email it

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
# 10th percentile of the rolling windows of each length (market days), same
# basis: 170 windows of 14 days (all fills: -0.3 / -4.4) down to 142 of 42
WINDOW_P10 = {14: {"wet": 0.0, "dry": -3.0}, 21: {"wet": 6.5, "dry": -1.4}, 28: {"wet": 8.8, "dry": -0.7},
              35: {"wet": 9.6, "dry": 0.3}, 42: {"wet": 10.2, "dry": 0.7}}
SIX_WEEKS = 42
DRY_ACTION_MULT = 0.5   # dry losing over six weeks = dry at this size (Jack 2026-12-22)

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


B = 4000


def line_days(n_days: int) -> Optional[int]:
    """The longest window length with a line that fits in n_days."""
    return max((k for k in WINDOW_P10 if k <= n_days), default=None)


def order_mult(o: dict) -> float:
    """The rain-day size the order logged; 1 before the rain-day sizing."""
    m = o.get("wx_size_mult")
    return 1.0 if m is None else float(m)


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
            out.append({"day": d, "wet": bool(o["is_wet"]), "n": n, "cost": cost, "pnl": pnl, "mult": order_mult(o),
                        "lost": float(side_lost), "late": after_pinned_cutoff(f, o, d)})
    return out


def summary(rows: List[dict], days: List[dt.date], seed: int = 5) -> Optional[dict]:
    """Contracts and P&L as traded; the rates (cents a contract, hit,
    break-even) with every fill at one size, over its order's multiplier."""
    if not rows:
        return None
    n = sum(r["n"] / r["mult"] for r in rows)
    pnl = sum(r["pnl"] / r["mult"] for r in rows)
    cost = sum(r["cost"] / r["mult"] for r in rows)
    by = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        by[r["day"]][0] += r["pnl"] / r["mult"]
        by[r["day"]][1] += r["n"] / r["mult"]
    vals = [by.get(d, [0.0, 0.0]) for d in days]
    rnd = random.Random(seed)
    sims = []
    for _ in range(B):
        pick = [rnd.choice(vals) for _ in days]
        cn = sum(v[1] for v in pick)
        if cn:
            sims.append(sum(v[0] for v in pick) / cn * 100)
    sims.sort()
    return {"contracts": sum(r["n"] for r in rows), "pnl": sum(r["pnl"] for r in rows), "cpc": pnl / n * 100,
            "hit": sum(r["n"] / r["mult"] * r["lost"] for r in rows) / n,
            "breakeven": 1 - cost / n, "days": len(by),
            "lo": sims[int(0.05 * len(sims))] if sims else None, "hi": sims[int(0.95 * len(sims))] if sims else None}


def order_stats(orders: List[dict], filled: Dict[str, float], days: List[dt.date]) -> Dict[bool, dict]:
    """Ordered contracts per market-run and fill rate, by rain flag, with the
    sizes the orders logged and the market day each began."""
    want = set(days)
    runs = defaultdict(float)
    tot = {True: [0.0, 0.0, set()], False: [0.0, 0.0, set()]}
    mults = {True: defaultdict(int), False: defaultdict(int)}
    first, run_mult = {True: {}, False: {}}, {True: {}, False: {}}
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
        k = (o["market_ticker"], str(o.get("run_id") or o.get("created_at")))
        tot[w][2].add(k)
        run_mult[w][k] = order_mult(o)
        m = o.get("wx_size_mult")
        m = "none" if m is None else f"{float(m):g}"
        mults[w][m] += 1
        first[w][m] = min(d, first[w].get(m, d))
    out = {}
    for w in (True, False):
        k = len(tot[w][2])
        out[w] = {"ordered": tot[w][0], "filled": tot[w][1], "market_runs": k,
                  "per_run": tot[w][0] / k if k else None,
                  "fill_rate": tot[w][1] / tot[w][0] if tot[w][0] else None, "mults": dict(mults[w]),
                  "first": first[w], "avg_mult": sum(run_mult[w].values()) / k if k else None}
    return out


def modelled_change(rows: List[dict]) -> Optional[float]:
    """actual - the same fills at the old size (P&L / mult)."""
    if not rows:
        return None
    return sum(r["pnl"] - r["pnl"] / r["mult"] for r in rows)


def flags(wet: Optional[dict], dry: Optional[dict], n_days: int) -> List[str]:
    k = line_days(n_days)
    if k is None:
        return [f"No line fits {n_days} market days (the shortest is {min(WINDOW_P10)}): too early to judge."]
    out = []
    for s, key, name in ((wet, "wet", "rain"), (dry, "dry", "dry")):
        if s and s["cpc"] < WINDOW_P10[k][key]:
            out.append(f"WATCH: {name}-day fills earned {s['cpc']:+.1f}c a contract, under the "
                       f"{WINDOW_P10[k][key]:+.1f}c 10th percentile of Jun-Nov {k}-day windows at the old sizing "
                       "(fills before the pinned cutoff).")
    return out


def last_mult(ord_stats: dict) -> Optional[float]:
    """The size that began last in the window."""
    f = {m: d for m, d in ord_stats["first"].items() if m != "none"}
    return float(max(f, key=f.get)) if f else None


def action(wet: Optional[dict], dry: Optional[dict], a_ord: Dict[bool, dict], n_days: int) -> List[str]:
    """What to do at six weeks. The one action set (Jack 2026-12-22): dry
    still losing money over them = dry at 0.5x."""
    if n_days < SIX_WEEKS:
        return []
    out, m = [], last_mult(a_ord[False])
    at = f"dry now trades at x{m:g}" if m is not None else "no dry size was logged"
    if not dry:
        out.append("ACTION: none for dry days, no settled day-of fills.")
    elif dry["cpc"] >= 0:
        out.append(f"ACTION: none for dry days, they did not lose money ({dry['cpc']:+.1f}c a contract); {at}. "
                   "Sizing them back up is Jack's call.")
    elif m is not None and m <= DRY_ACTION_MULT:
        out.append(f"ACTION: dry days lost money ({dry['cpc']:+.1f}c a contract) and the cut to "
                   f"x{DRY_ACTION_MULT:g} is already in ({at}). Cutting further or skipping them is Jack's call.")
    else:
        out.append(f"ACTION: dry days lost money ({dry['cpc']:+.1f}c a contract); {at}: set the repo variable "
                   f"KXHIGH_DRY_SIZE_MULT to {DRY_ACTION_MULT:g} (approved by Jack 2026-12-22).")
    if wet and wet["cpc"] < WINDOW_P10[line_days(n_days)]["wet"]:
        out.append("No action has been set for rain days under their line: Jack's call.")
    return out


def ticker_day(t: str) -> Optional[dt.date]:
    try:
        code = t.split("-")[1]
        return dt.date(2000 + int(code[:2]), hp.MONTHS.index(code[2:5]) + 1, int(code[5:7]))
    except (IndexError, ValueError):
        return None


def sizes(s: dict) -> str:
    """x0.75 from Dec 02, x0.5 from Dec 23"""
    f = sorted((d, m) for m, d in s["first"].items() if m != "none")
    return ", ".join(f"x{m} from {d:%b %d}" for d, m in f) or "none logged"


def render(start, end, after_sum, before_sum, a_ord, b_ord, change, flg, late=None, act=None) -> str:
    n_days = (end - start).days + 1

    def line(name, s):
        if not s:
            return f"  {name}: no settled day-of fills"
        return (f"  {name}: {hp.money(s['pnl'], sign=True)} on {s['contracts']:,.0f} contracts = {s['cpc']:+.1f}c a "
                f"contract (90% day-bootstrap {s['lo']:+.1f} to {s['hi']:+.1f}c), {s['days']} days; "
                f"bands hit {s['hit'] * 100:.0f}% vs {s['breakeven'] * 100:.0f}% break-even")

    out = [f"RAIN-DAY SIZING READOUT, {n_days} market days {start:%b %d} - {end:%b %d}",
           f"Sizes the orders logged: rain {sizes(a_ord[True])}; dry {sizes(a_ord[False])}",
           "", "P&L of the bot's day-of fills, valued at settlement (dollars and contracts as traded; the rates "
           "count every fill at one size):",
           line("rain days", after_sum[True]), line("dry days", after_sum[False]),
           f"  (June-November rates, fills before the pinned cutoff: rain +{PRIOR['wet']:.1f}c, dry +{PRIOR['dry']:.1f}c; "
           f"on all fills, the rates the change was made on: +{PRIOR_ALL_FILLS['wet']:.1f}c / "
           f"+{PRIOR_ALL_FILLS['dry']:.1f}c)",
           "", f"The {n_days} market days before ({start - dt.timedelta(days=n_days):%b %d} - "
           f"{start - dt.timedelta(days=1):%b %d}):", line("rain days", before_sum[True]), line("dry days", before_sum[False]),
           "", "Did the size change happen (contracts ordered per market and run; fill rate = filled / ordered):"]
    for w, name in ((True, "rain"), (False, "dry")):
        a, b = a_ord[w], b_ord[w]
        ratio = (a["per_run"] / b["per_run"]) if a["per_run"] and b["per_run"] else None
        mult = a["avg_mult"] / b["avg_mult"] if ratio else None
        out.append(f"  {name}: {b['per_run'] or 0:.0f} -> {a['per_run'] or 0:.0f} per market-run"
                   + (f" ({ratio:.2f}x; expected {mult:.2f}x)" if ratio else "")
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
    out += [""] + (flg or ["Nothing under the 1-in-10 line: keep it running"
                           + (" and read again at 6 weeks." if n_days < SIX_WEEKS else ".")])
    out += act or []
    out += [f"The 90% ranges above say how much {n_days} market days can settle."]
    out += ["", "Revert without a deploy: repo variables KXHIGH_WET_SIZE_MULT and KXHIGH_DRY_SIZE_MULT both 1.0."]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------- I/O

def fetch_orders(start: dt.date, end: dt.date) -> List[dict]:
    import send_weather_pnl_email as W
    return W.bq_range(f"""
        SELECT * FROM `{hp.PROJECT}.{hp.DATASET}.KXHIGH_orders`
        WHERE created_at BETWEEN DATETIME(DATE_SUB(@s, INTERVAL 2 DAY)) AND DATETIME(DATE_ADD(@e, INTERVAL 1 DAY))
        QUALIFY ROW_NUMBER() OVER (PARTITION BY client_order_id ORDER BY created_at DESC) = 1""", start, end)


def fetch_archived(start: dt.date, end: dt.date) -> List[dict]:
    """KXHIGH_fills_archive's fills as KXHIGH_fills_clean gives them (it keeps
    60 days)."""
    import send_weather_pnl_email as W
    ds = f"`{hp.PROJECT}.{hp.DATASET}"
    return W.bq_range(f"""
        SELECT f.fill_id, COALESCE(NULLIF(f.client_order_id, ''), o.client_order_id) AS client_order_id,
               f.market_ticker, LOWER(f.side) AS side, LOWER(f.action) AS action, f.filled_count,
               f.yes_price / 100.0 AS raw_yes_price_dollars, f.no_price / 100.0 AS raw_no_price_dollars,
               SAFE_CAST(f.fee_cost AS FLOAT64) AS fee_cost_dollars, TIMESTAMP_SECONDS(f.ts) AS fill_ts
        FROM {ds}.KXHIGH_fills_archive` f
        LEFT JOIN (SELECT DISTINCT kalshi_order_id, client_order_id FROM {ds}.KXHIGH_orders`
                   WHERE kalshi_order_id IS NOT NULL) o ON o.kalshi_order_id = f.order_id
        WHERE SAFE.PARSE_DATE('%y%b%d', REGEXP_EXTRACT(f.market_ticker, r'-([0-9]{{2}}[A-Z]{{3}}[0-9]{{2}})-'))
              BETWEEN @s AND @e""", start, end)


def add_archived(days: List[dt.date], fills, rows: List[dict]) -> set:
    """Adds the archived fills `fills` does not have; their tickers."""
    want, have = set(days), {f["fill_id"] for d in days for f in fills.get(d, [])}
    added = set()
    for r in rows:
        d = ticker_day(r["market_ticker"])
        if d in want and r["fill_id"] not in have:
            have.add(r["fill_id"])
            fills[d].append(r)
            added.add(r["market_ticker"])
    return added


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
    old = add_archived(all_days, fills, fetch_archived(min(all_days), max(all_days)))
    if old:
        done = {s["market_ticker"] for d in all_days for s in setts.get(d, [])
                if str(s.get("result") or "").lower() in ("yes", "no")}
        meta.update(W.market_meta(old - done))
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
    res, late, kept = {}, {}, {}
    for name, ds in (("after", after_days), ("before", before_days)):
        rows = fill_rows(ds, fills, built, imm, orders)
        lt = [r for r in rows if r["late"]]
        if lt:
            late[name] = {"n": sum(r["n"] for r in lt), "pnl": sum(r["pnl"] for r in lt)}
        kept[name] = rows = [r for r in rows if not r["late"]]
        res[name] = {w: summary([r for r in rows if r["wet"] == w], sorted(ds)) for w in (True, False)}
    a_ord = order_stats(orders_l, filled, after_days)
    b_ord = order_stats(orders_l, filled, before_days)
    change = modelled_change(kept["after"])
    wet, dry, n_days = res["after"][True], res["after"][False], len(after_days)
    text = render(start, end, res["after"], res["before"], a_ord, b_ord, change,
                  flags(wet, dry, n_days), late, action(wet, dry, a_ord, n_days))
    print(text)
    if a.email:
        subject = f"Weather rain-day sizing: {start:%b %d} - {end:%b %d} readout"
        if not W.send(subject, "<pre style='font-size:13px'>" + text.replace("&", "&amp;").replace("<", "&lt;")
                      + "</pre>", text):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
