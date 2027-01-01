#!/usr/bin/env python3
"""Seed THE OWN-LEVEL CAP's history from the bot's own order log.

The cap (incentive_mm.py, NATNOM_LEVEL_MODE; Jack 2026-12-29) holds a
state-primary bid near its own usual multiple of the name's national price.
The bot samples that as it quotes, so a first run would know nothing for
three hours and would then take whatever the books show that day as usual,
a walked-up bid included. This writes the history the bot would have taken
over the last day, so the cap stands on a real day from its first cycle.

What it reads (read-only; the only calls out are Kalshi market-data reads):
  * orders_<utc day>.jsonl (the bot's order sink): our real rungs on the
    paired state series (NATNOM_EVENTS), pads left out. An order rests from
    its place row to its cancel / gone row, a price amend, or its expiry.
  * fills_<utc day>.jsonl: where we were short YES (a short's bid buys the
    position back and is no level, as in the bot).
  * Kalshi market data: each state market's name, and the national nominee
    markets' hourly YES bid and ask.

    python natnom_level_seed.py            # dry: what it would write
    python natnom_level_seed.py --write    # write natnom_level.json

--write refuses when the file is already there: the bot owns it from its
first save, and writes its own copy every five minutes.
"""

import argparse
import bisect
import glob
import gzip
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER_LIFE_S = 1800.0        # an order with no expiry on its row: the bot's re-place cycle


def in_force(rows: List[tuple], side: str, times: List[float]) -> List[Optional[float]]:
    """Our best real price on `side` ("bid" / "ask") at each of `times`
    (ascending): the highest bid, the lowest ask, None when nothing rested.
    `rows`: (unix secs, "place" / "end", side, YES cents, order id, expiry
    unix secs or None). An order rests from its place to its first end, its
    expiry, or ORDER_LIFE_S after the place when its row has none."""
    ends: Dict[str, float] = {}
    for ts, kind, _s, _px, oid, _ex in rows:
        if kind == "end" and oid and oid not in ends:
            ends[oid] = ts
    out: List[Optional[float]] = [None] * len(times)
    for ts, kind, s, px, oid, ex in rows:
        if kind != "place" or s != side or not px or px <= 0:
            continue
        end = min(ends.get(oid, float("inf")), ex if ex else ts + ORDER_LIFE_S)
        for i in range(bisect.bisect_left(times, ts), bisect.bisect_right(times, end)):
            cur = out[i]
            if cur is None or (px > cur if side == "bid" else px < cur):
                out[i] = px
    return out


def short_at(fills: List[Tuple[float, float]], times: List[float]) -> List[bool]:
    """Were we short YES (position <= -1) at each of `times`? `fills`: (unix
    secs, the position after it), ascending. Before the first fill: flat."""
    ts = [f[0] for f in fills]
    out = []
    for t in times:
        i = bisect.bisect_right(ts, t) - 1
        out.append(i >= 0 and fills[i][1] <= -1)
    return out


def ref_at(candles: List[tuple], times: List[float], side: str) -> List[Optional[float]]:
    """The national reference at each of `times` from hourly candles ((end
    unix secs, YES bid c or None, YES ask c or None), ascending): the newest
    candle ended at or before the time, never one after it. The bid's
    reference is the national ask (its bid when it has no ask), the ask's is
    the national bid, as THE OWN-LEVEL CAP reads them."""
    ends = [c[0] for c in candles]
    out: List[Optional[float]] = []
    for t in times:
        i = bisect.bisect_right(ends, t) - 1
        v: Optional[float] = None
        if i >= 0:
            _e, b, a = candles[i]
            v = (a if a is not None else b) if side == "bid" else b
        out.append(v if v is not None and 0.0 < v < 100.0 else None)
    return out


def build_hist(imm, rows: List[tuple], fills: List[Tuple[float, float]],
               candles: List[tuple], times: List[float]) -> Dict[str, list]:
    """One market's {"bid": [...], "ask": [...]} as the bot would have
    sampled it at `times`, through the bot's own natnom_level_sample."""
    out: Dict[str, list] = {}
    shorts = short_at(fills, times)
    for side in ("bid", "ask"):
        if side == "ask" and not imm.NATNOM_LEVEL_ASK:
            continue
        px = in_force(rows, side, times)
        ref = ref_at(candles, times, side)
        h: list = []
        for i, t in enumerate(times):
            if px[i] is None or ref[i] is None or (side == "bid" and shorts[i]):
                continue
            h = imm.natnom_level_sample(h, t, px[i] / ref[i])
        if h:
            out[side] = h
    return out


def read_orders(status_dir: str, series: List[str], start: float, now: float
                ) -> Dict[str, List[tuple]]:
    """Our real rungs' rows per ticker from the order sinks of the UTC days
    `start`..`now`, streamed (the files run to hundreds of MB)."""
    out: Dict[str, List[tuple]] = {}
    keys = tuple(f'"{s}-' for s in series)
    d = datetime.fromtimestamp(start - ORDER_LIFE_S, timezone.utc).date()
    last = datetime.fromtimestamp(now, timezone.utc).date()
    while d <= last:
        base = os.path.join(status_dir, f"orders_{d.isoformat()}.jsonl")
        path = base if os.path.exists(base) else base + ".gz"
        d += timedelta(days=1)
        if not os.path.exists(path):
            continue
        op = gzip.open if path.endswith(".gz") else open
        with op(path, "rt", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not any(k in line for k in keys):
                    continue
                try:
                    r = json.loads(line)
                    kind = r.get("kind")
                    if kind == "amend":
                        if r.get("is_pad") or r.get("price_cents") == r.get("prev_price_cents"):
                            continue
                        kind = "end"          # the amend row carries no exact price
                    elif kind in ("cancel", "gone"):
                        kind = "end"
                    elif kind != "place" or r.get("is_pad") or r.get("quote_is_pad"):
                        continue
                    px = r.get("yes_price_exact")
                    if px is None:
                        px = r.get("price_cents")
                    ts = datetime.fromisoformat(r["ts"]).timestamp()
                    ex = r.get("expiration_ts")
                    out.setdefault(r["ticker"], []).append(
                        (ts, kind, r.get("book_side"), float(px or 0), r.get("order_id"),
                         float(ex) if ex else None))
                except (ValueError, KeyError, TypeError):
                    continue
    for rows in out.values():
        rows.sort(key=lambda x: x[0])
    return out


def read_fills(status_dir: str, series: List[str], now: float, days: int = 60
               ) -> Dict[str, List[Tuple[float, float]]]:
    """(unix secs, position after) per ticker from the fill sinks of the last
    `days` days."""
    out: Dict[str, List[Tuple[float, float]]] = {}
    keys = tuple(f'"{s}-' for s in series)
    cut = (datetime.fromtimestamp(now, timezone.utc) - timedelta(days=days)).date().isoformat()
    for path in sorted(glob.glob(os.path.join(status_dir, "fills_*.jsonl"))):
        if os.path.basename(path)[6:16] < cut:
            continue
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not any(k in line for k in keys):
                    continue
                try:
                    r = json.loads(line)
                    out.setdefault(r["ticker"], []).append((float(r["ts"]), float(r["pos_after"])))
                except (ValueError, KeyError, TypeError):
                    continue
    for f in out.values():
        f.sort()
    return out


def read_kalshi(imm, start: float, now: float) -> Tuple[Dict[str, str], Dict[str, List[tuple]]]:
    """({state ticker: its name's national ticker}, {national ticker: hourly
    candles}) from Kalshi's public market data."""
    import kalshi_reads

    def cents(d, k):
        v = (d or {}).get(k)
        return None if v in (None, "") else round(float(v) * 100.0, 2)

    nat_of: Dict[str, str] = {}
    candles: Dict[str, List[tuple]] = {}
    for series, nat_ev in sorted(imm.NATNOM_EVENTS.items()):
        js = kalshi_reads.kalshi_get(f"/events/{nat_ev}", {"with_nested_markets": "true"},
                                     prefer="public") or {}
        by_name = {imm.natnom_key(m.get("yes_sub_title")): str(m.get("ticker") or "")
                   for m in ((js.get("event") or {}).get("markets") or js.get("markets") or [])}
        events = kalshi_reads.kalshi_get_all(
            "/events", {"series_ticker": series, "with_nested_markets": "true",
                        "status": "open", "limit": 200}, items_key="events") or []
        for e in events:
            for m in e.get("markets") or []:
                n = by_name.get(imm.natnom_key(m.get("yes_sub_title")))
                if n:
                    nat_of[str(m.get("ticker"))] = n
        for n in sorted(set(by_name.values()) & set(nat_of.values())):
            js = kalshi_reads.kalshi_get(
                f"/series/{n.split('-')[0]}/markets/{n}/candlesticks",
                {"start_ts": int(start - 7200), "end_ts": int(now), "period_interval": 60},
                prefer="public") or {}
            candles[n] = sorted(
                (float(c["end_period_ts"]), cents(c.get("yes_bid"), "close_dollars"),
                 cents(c.get("yes_ask"), "close_dollars"))
                for c in js.get("candlesticks") or [])
    return nat_of, candles


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--write", action="store_true", help="write natnom_level.json (default: dry)")
    ap.add_argument("--hours", type=float, default=None,
                    help="how far back to sample (default: the cap's window)")
    a = ap.parse_args(argv)
    sys.path.insert(0, HERE)
    import imm_launcher_env
    imm_launcher_env.apply_launcher_env()
    import incentive_mm as imm

    now = time.time()
    hours = float(a.hours or imm.NATNOM_LEVEL_HOURS)
    step = imm.NATNOM_LEVEL_SAMPLE_S
    n = int(hours * 3600.0 / step)
    times = [now - 60.0 - step * (n - 1 - i) for i in range(n)]
    path = imm.natnom_level_path()
    series = sorted(imm.NATNOM_EVENTS)
    print(f"own-level cap seed: {series}, {n} samples every {step / 60:g} min back to "
          f"{datetime.fromtimestamp(times[0], timezone.utc):%m/%d %H:%MZ}; file {path}")
    if a.write and os.path.exists(path):
        print("  the file is already there (the bot owns it): nothing written")
        return 2
    orders = read_orders(imm.STATUS_DIR, series, times[0], now)
    fills = read_fills(imm.STATUS_DIR, series, now)
    nat_of, candles = read_kalshi(imm, times[0], now)
    hist: Dict[str, Dict[str, list]] = {}
    no_nat = 0
    for t, rows in sorted(orders.items()):
        nat = nat_of.get(t)
        if not nat or not candles.get(nat):
            no_nat += 1
            continue
        h = build_hist(imm, rows, fills.get(t) or [], candles[nat], times)
        if h:
            hist[t] = h
    min_n = imm.natnom_level_min_n()
    lv = {s: sum(1 for h in hist.values() if len(h.get(s) or []) >= min_n) for s in ("bid", "ask")}
    over = []
    for t, h in hist.items():
        r = imm.natnom_level_ratio(h.get("bid"), now)
        if r is None:
            continue
        ref = ref_at(candles[nat_of[t]], [now], "bid")[0]
        px = in_force(orders[t], "bid", [now - 60.0])[0]
        if ref is None or px is None:
            continue
        bound = imm.natnom_level_bid_bound(r[0] * ref, ref)[0]     # never under the national price
        if px > bound + 1e-9:
            over.append((px - bound, t, px, bound))
    print(f"  markets with our orders {len(orders)}, without a national price {no_nat}; "
          f"with a history {len(hist)}; sides with a level: bid {lv['bid']}, ask {lv['ask']}")
    print(f"  bids resting over their bound now: {len(over)}")
    for d, t, px, bound in sorted(over, reverse=True)[:12]:
        print(f"    {t}: {px:g}c, bound {bound:.2f}c")
    if not a.write:
        print("  dry: nothing written (--write to write it)")
        return 0
    payload = imm.natnom_level_payload(hist, now)
    with open(path + ".seed.tmp", "w", encoding="utf-8") as f:
        json.dump({"updated": datetime.now(timezone.utc).isoformat(), "sample_s": step,
                   "seeded": {"at": round(now), "hours": hours, "from": "orders sink"},
                   "hist": payload}, f, separators=(",", ":"))
    if os.path.exists(path):           # the bot's first save landed meanwhile: its file stands
        os.remove(path + ".seed.tmp")
        print("  the bot wrote the file meanwhile: nothing written")
        return 2
    os.replace(path + ".seed.tmp", path)
    print(f"  wrote {len(payload)} market(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
