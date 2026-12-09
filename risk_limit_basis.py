"""risk_limit_basis.py -- the measured basis for the risk daemon's limits 5, 6 and 7.

R-261208-11 (Jack 2026-12-09: "do 1/3/4/5"). The R1 memo
(run-logs/incentive-mm/daily_review/moat/northstar/risk_daemon.md, section 4)
proposed limit 5 at the IMM's own $100k name cap and limits 6 and 7 off one
day's reading. A backstop set at three times the worst day it should catch
never fires (12/08: AOC rested $33.8k of bids across 50 states and lost
$1,136). This measures what the book actually held over 30 days, so each
limit can be picked off a distribution.

Read-only. Nothing here places, cancels or writes outside its one output file.

    python risk_limit_basis.py [--days 30] [--end YYYY-MM-DD] [--step 300] [--out PATH] [--json]

WHAT IT MEASURES (account A, the IMM's own orders and positions)
  Resting $ (limits 5 and 6, and limit 7's resting side), every --step seconds:
    The book is rebuilt from the bot's order sink (orders_<UTC day>.jsonl:
    place / amend / cancel / gone / reject) and its fills sink (fills_<UTC
    day>.jsonl, by order_id). An order's cost is count x price for a bid and
    count x (100 - price) for an ask (the NO side's cost). An order leaves at
    its own expiration_ts (the bot places with a 30-minute expiry), so the
    first 30 minutes before the window are read to warm the book up and no
    order from before the window is missed.
    name      YES bids on a person's state-primary markets, summed across states
              and series by the bot's own parser (incentive_mm.cand_key_of: the
              name code of SERIES-<yy><state>-<NAME>). Limit 5's measure.
    name@ser  the same per (series, name): the key the bot's $100k cap uses.
    event     every resting order of an event, both sides. Limit 6's measure.
    group     resting cost that ADDS to a correlated group's exposure in one
              direction (incentive_mm.corr_groups: a bid on a member whose YES
              rides with the group's factor adds "up", an ask adds "down").
  Held stress (limit 7's measure), at each ET day's start and end:
    the bot's own group stress (incentive_mm.corr_group_stress: each member
    moved by the group's shock from its mark) on the day archive's positions
    (pos0 / pos1) at its marks (mk0 / mk1). The loss is the worse direction.
    The bot's caps are on this measure (party $5k, person $7.5k, rain and snow
    $1k, precip $2k), so the memo's "2x the bot's cap" reads against it.

  For each measure it reports the distribution, over the window's snapshots,
  of the LARGEST key (a limit trips when any one key passes it): the 50th,
  90th, 99th and 99.9th percentiles and the maximum, plus the 10 largest
  key-days and each key's share of the time spent above a few lines.

  MEASURED: the bot's own sinks. Cost is the order's price, so a ladder's deep
  rungs count at their own price. An order whose fill never reached the fills
  sink stays at its count until it leaves (an upper bound on that order).

Output: run-logs/incentive-mm/daily_review/moat/northstar/risk_limit_basis.json
(and a text summary on stdout). The run-logs tree is private and untracked.
"""
import argparse
import heapq
import json
import math
import os
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, Iterable, Iterator, List, Optional, Tuple

import imm_logfiles as lf

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS = os.path.join(HERE, "run-logs", "incentive-mm")
OUT = os.path.join(STATUS, "daily_review", "moat", "northstar", "risk_limit_basis.json")
EXPIRY_S = 1800.0            # the bot's order expiry: the warm-up before the window
MEASURES = ("name", "name@ser", "event", "group")
PCTS = (50, 90, 99, 99.9)
TOP = 10


def ts_of(v) -> Optional[float]:
    """An event's time: epoch seconds, or an ISO string with an offset."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def order_cost(side: str, price_c: float, count: float) -> float:
    """$ an order puts at risk: a bid pays its price, an ask the NO side's."""
    p = min(100.0, max(0.0, float(price_c)))
    return max(0.0, float(count)) * (p if side == "bid" else 100.0 - p) / 100.0


def _bot():
    """incentive_mm's parsers (imported once: it prints its loaders' lines to stdout and reads
    the run-logs it needs; it writes nothing)."""
    import incentive_mm as imm
    return imm


def default_keys(imm=None) -> Callable[[str, str, str], Dict[str, Tuple[str, ...]]]:
    """{measure: keys} of one order, from the bot's own parsers."""
    imm = imm or _bot()
    cache: Dict[Tuple[str, str, str], Dict[str, Tuple[str, ...]]] = {}

    def keys(ticker: str, event: str, side: str) -> Dict[str, Tuple[str, ...]]:
        k = (ticker, event, side)
        got = cache.get(k)
        if got is not None:
            return got
        out: Dict[str, Tuple[str, ...]] = {"event": (event or ticker.rsplit("-", 1)[0],)}
        ck = imm.cand_key_of(ticker)
        if ck and side == "bid":
            out["name"] = (ck[1],)
            out["name@ser"] = (f"{ck[0]}:{ck[1]}",)
        gs = []
        for g, sgn in imm.corr_groups(ticker):
            d = sgn if side == "bid" else -sgn
            gs.append(f"{g}:{'up' if d > 0 else 'down'}")
        if gs:
            out["group"] = tuple(gs)
        cache[k] = out
        return out
    return keys


class Book:
    """The resting book rebuilt from order events, with running $ sums per measure and key."""

    def __init__(self, keys: Callable[[str, str, str], Dict[str, Tuple[str, ...]]]):
        self.keys = keys
        self.orders: Dict[str, list] = {}          # oid -> [ticker, event, side, price, count, exp, keymap]
        self.sums: Dict[str, Dict[str, float]] = {m: defaultdict(float) for m in MEASURES}
        self.heap: List[Tuple[float, str]] = []
        self.unknown_amends = 0
        self.fills_matched = 0

    def _add(self, o: list, sign: float) -> None:
        c = order_cost(o[2], o[3], o[4]) * sign
        for m, ks in o[6].items():
            s = self.sums[m]
            for k in ks:
                v = s[k] + c
                if abs(v) < 1e-6:
                    del s[k]
                else:
                    s[k] = v

    def place(self, oid: str, ticker: str, event: str, side: str, price: float, count: float,
              exp: float) -> None:
        if oid in self.orders:
            self.remove(oid)
        if side not in ("bid", "ask") or count <= 0 or price is None:
            return
        o = [ticker, event, side, float(price), float(count), float(exp), self.keys(ticker, event, side)]
        self.orders[oid] = o
        self._add(o, 1.0)
        heapq.heappush(self.heap, (o[5], oid))

    def amend(self, oid: str, price: float, count: float) -> None:
        o = self.orders.get(oid)
        if o is None:
            self.unknown_amends += 1
            return
        self._add(o, -1.0)
        if price is not None:
            o[3] = float(price)
        if count is not None:
            o[4] = max(0.0, float(count))
        if o[4] <= 0:
            del self.orders[oid]
            return
        self._add(o, 1.0)

    def fill(self, oid: str, n: float) -> None:
        o = self.orders.get(oid)
        if o is None:
            return
        self.fills_matched += 1
        self._add(o, -1.0)
        o[4] -= float(n)
        if o[4] <= 1e-9:
            del self.orders[oid]
            return
        self._add(o, 1.0)

    def remove(self, oid: str) -> None:
        o = self.orders.pop(oid, None)
        if o is not None:
            self._add(o, -1.0)

    def expire(self, t: float) -> None:
        h = self.heap
        while h and h[0][0] <= t:
            exp, oid = heapq.heappop(h)
            o = self.orders.get(oid)
            if o is not None and o[5] == exp:
                self.remove(oid)


def _iter_orders(paths: List[str], t0: float, t1: float) -> Iterator[Tuple[float, int, dict]]:
    """(ts, 0, event) for order events in [t0, t1), in file order. A line before t0 is
    skipped on its ts prefix, without a parse."""
    lo = datetime.fromtimestamp(t0, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    for p in paths:
        with lf.open_text(p, errors="replace") as fh:
            for line in fh:
                if line.startswith('{"ts": "') and line[8:27] < lo:
                    continue
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                t = ts_of(o.get("ts"))
                if t is None or t < t0:
                    continue
                if t >= t1:
                    continue
                yield t, 0, o


def _iter_fills(paths: List[str], t0: float, t1: float) -> Iterator[Tuple[float, int, dict]]:
    rows = []
    for p in paths:
        with lf.open_text(p, errors="replace") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                t = ts_of(o.get("ts"))
                if t is not None and t0 <= t < t1 and o.get("order_id"):
                    rows.append((t, 1, o))
    rows.sort(key=lambda x: x[0])
    return iter(rows)


def _pct(xs: List[float], q: float) -> float:
    if not xs:
        return 0.0
    k = (len(xs) - 1) * q / 100.0
    f, c = math.floor(k), math.ceil(k)
    return xs[f] if f == c else xs[f] + (xs[c] - xs[f]) * (k - f)


def replay(order_events: Iterable[Tuple[float, int, dict]], fill_events: Iterable[Tuple[float, int, dict]],
           t_start: float, t_end: float, step: float, keys, et=None) -> dict:
    """Run the book over the events and snapshot it every `step` seconds in [t_start, t_end)."""
    book = Book(keys)
    snaps: Dict[str, List[Tuple[float, str, float]]] = {m: [] for m in MEASURES}
    daymax: Dict[str, Dict[Tuple[str, str], float]] = {m: {} for m in MEASURES}
    n_snap = 0
    nxt = t_start
    kinds: Dict[str, int] = defaultdict(int)

    def snap(t: float) -> None:
        nonlocal n_snap
        book.expire(t)
        n_snap += 1
        day = (datetime.fromtimestamp(t, et) if et else datetime.fromtimestamp(t, timezone.utc)).date().isoformat()
        for m in MEASURES:
            s = book.sums[m]
            if s:
                k, v = max(s.items(), key=lambda kv: kv[1])
            else:
                k, v = "", 0.0
            snaps[m].append((t, k, round(v, 2)))
            dm = daymax[m]
            for kk, vv in s.items():
                if vv > dm.get((day, kk), 0.0):
                    dm[(day, kk)] = vv

    for t, src, o in heapq.merge(order_events, fill_events, key=lambda x: (x[0], x[1])):
        while nxt <= t and nxt < t_end:
            snap(nxt)
            nxt += step
        if t >= t_end:
            break
        book.expire(t)
        if src == 1:
            book.fill(o["order_id"], float(o.get("count") or 0))
            kinds["fill"] += 1
            continue
        k = o.get("kind")
        kinds[k or "?"] += 1
        oid = o.get("order_id")
        if not oid:
            continue
        if k == "place":
            px = o.get("yes_price_exact")
            px = float(px) if px not in (None, "") else o.get("price_cents")
            exp = ts_of(o.get("expiration_ts")) or (t + EXPIRY_S)
            book.place(oid, o.get("ticker") or "", o.get("event_ticker") or "", o.get("book_side") or "",
                       px, float(o.get("count") or 0), exp)
        elif k == "amend":
            book.amend(oid, o.get("price_cents"), o.get("count"))
        elif k in ("cancel", "gone", "reject"):
            book.remove(oid)
    while nxt < t_end:
        snap(nxt)
        nxt += step
    out = {"snapshots": n_snap, "step_s": step, "events": dict(kinds),
           "unknown_amends": book.unknown_amends, "fills_matched": book.fills_matched, "measures": {}}
    for m in MEASURES:
        vals = sorted(v for _t, _k, v in snaps[m])
        peak = max(snaps[m], key=lambda x: x[2]) if snaps[m] else (0, "", 0.0)
        top = sorted(daymax[m].items(), key=lambda kv: -kv[1])[:TOP]
        lines = {}
        for line in (1000, 5000, 10000, 25000, 50000, 100000, 150000, 200000):
            lines[str(line)] = round(sum(1 for v in vals if v >= line) / len(vals), 5) if vals else 0.0
        out["measures"][m] = {
            "largest_key": {f"p{q:g}": round(_pct(vals, q), 2) for q in PCTS},
            "max": round(peak[2], 2), "max_key": peak[1],
            "max_at": datetime.fromtimestamp(peak[0], timezone.utc).strftime("%Y-%m-%dT%H:%MZ") if peak[0] else None,
            "share_of_time_at_or_above": lines,
            "top_key_days": [{"day": d, "key": k, "usd": round(v, 2)} for (d, k), v in top],
        }
    return out


def held_stress(days: List[str], load_rows, imm=None) -> dict:
    """Limit 7's measure: the bot's own group stress on each ET day's start and end positions
    (the day archive's pos0/mk0 and pos1/mk1). The loss is the worse direction, as a positive $."""
    imm = imm or _bot()
    per: List[Tuple[str, str, str, float]] = []       # (day, when, group, loss)
    for d in days:
        rows = load_rows(d)
        if not rows:
            continue
        for when, pk, mk in (("start", "pos0", "mk0"), ("end", "pos1", "mk1")):
            pos = {t: float(v.get(pk) or 0) for t, v in rows.items() if v.get(pk)}
            marks = {t: float(v.get(mk) if v.get(mk) is not None else 50.0) for t, v in rows.items()}
            st = imm.corr_group_stress(pos, lambda t: marks.get(t, 50.0))
            for g, s in st.items():
                loss = -min(s["up"], s["down"], 0.0)
                per.append((d, when, g, round(loss, 2)))
    by_day: Dict[Tuple[str, str], float] = {}
    for d, _w, g, loss in per:
        if loss > by_day.get((d, g), 0.0):
            by_day[(d, g)] = loss
    largest: Dict[Tuple[str, str], float] = {}
    for d, w, g, loss in per:
        if loss > largest.get((d, w), 0.0):
            largest[(d, w)] = loss
    vals = sorted(largest.values())
    kinds: Dict[str, List[float]] = defaultdict(list)
    for (d, g), loss in by_day.items():
        kinds[g.split(":", 1)[0]].append(loss)
    return {
        "reads": len(largest),
        "largest_group_loss": {f"p{q:g}": round(_pct(vals, q), 2) for q in PCTS} | {"max": round(vals[-1], 2) if vals else 0.0},
        "by_kind": {k: {"group_days": len(v), "p99": round(_pct(sorted(v), 99), 2), "max": round(max(v), 2),
                        "cap": float(imm.CORR_KINDS.get(k, (0, 0))[1])} for k, v in sorted(kinds.items())},
        "top_group_days": [{"day": d, "group": g, "loss": v, "cap": imm.corr_cap(g)}
                           for (d, g), v in sorted(by_day.items(), key=lambda kv: -kv[1])[:TOP]],
    }


def _archive_rows(day: str) -> Dict[str, dict]:
    import imm_review as rv
    blob = rv.load_archive(day)
    return {t: v for t, v in rv.market_rows(blob)} if blob else {}


def run(days: int, end: date, step: float, out_path: Optional[str]) -> dict:
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")
    start = end - timedelta(days=days - 1)
    t_start = datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp()
    t_end = datetime(end.year, end.month, end.day, tzinfo=timezone.utc).timestamp() + 86400.0
    first = (start - timedelta(days=1)).isoformat()
    opaths = [p for _d, p in lf.day_files(STATUS, "orders", "jsonl", first, end.isoformat())]
    fpaths = [p for _d, p in lf.day_files(STATUS, "fills", "jsonl", first, end.isoformat())]
    have = {d for d, _p in lf.day_files(STATUS, "orders", "jsonl", start.isoformat(), end.isoformat())}
    want = {(start + timedelta(days=i)).isoformat() for i in range(days)}
    imm = _bot()
    keys = default_keys(imm)
    t_warm = t_start - EXPIRY_S
    res = replay(_iter_orders(opaths, t_warm, t_end), _iter_fills(fpaths, t_warm, t_end),
                 t_start, t_end, step, keys, et)
    et_days = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    res["held_stress"] = held_stress(et_days, _archive_rows, imm)
    res.update({"generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "window_utc": [start.isoformat(), end.isoformat()], "days": days,
                "order_days_missing": sorted(want - have),
                "caps": {"name_bid_cap_usd": imm.NAME_BID_CAP_USD,
                         "corr_kinds": {k: list(v) for k, v in imm.CORR_KINDS.items()}},
                "source": "orders_<UTC day>.jsonl + fills_<UTC day>.jsonl (resting); day archives (held stress)"})
    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        tmp = out_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=1)
        os.replace(tmp, out_path)
    return res


def summary(res: dict) -> str:
    lab = {"name": "Resting YES bids per name (limit 5)", "name@ser": "... per (series, name): the bot's $100k cap key",
           "event": "Resting $ per event (limit 6)", "group": "Resting $ adding to one group direction"}
    out = [f"risk_limit_basis: UTC {res['window_utc'][0]}..{res['window_utc'][1]}, {res['snapshots']} snapshots "
           f"every {res['step_s']:.0f} s; order days missing {res.get('order_days_missing') or 'none'}"]
    for m in MEASURES:
        x = res["measures"][m]
        p = x["largest_key"]
        out.append(f"{lab[m]}: largest key p50 ${p['p50']:,.0f}, p90 ${p['p90']:,.0f}, p99 ${p['p99']:,.0f}, "
                   f"p99.9 ${p['p99.9']:,.0f}, max ${x['max']:,.0f} ({x['max_key']} at {x['max_at']})")
        for r in x["top_key_days"][:5]:
            out.append(f"    {r['day']} {r['key']}: ${r['usd']:,.0f}")
    h = res.get("held_stress") or {}
    if h:
        p = h["largest_group_loss"]
        out.append(f"Held group stress (limit 7, the bot's measure): largest group p50 ${p['p50']:,.0f}, "
                   f"p99 ${p['p99']:,.0f}, max ${p['max']:,.0f} over {h['reads']} day starts/ends")
        for k, v in h["by_kind"].items():
            out.append(f"    {k}: {v['group_days']} group-days, p99 ${v['p99']:,.0f}, max ${v['max']:,.0f} (bot cap ${v['cap']:,.0f})")
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--end", help="the last UTC day (default: yesterday, UTC)")
    ap.add_argument("--step", type=float, default=300.0)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    end = date.fromisoformat(a.end) if a.end else (datetime.now(timezone.utc).date() - timedelta(days=1))
    res = run(a.days, end, a.step, a.out)
    print(json.dumps(res, indent=1) if a.json else summary(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
