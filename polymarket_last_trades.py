#!/usr/bin/env python3
"""polymarket_last_trades.py -- what the markets we held last traded at as each ET day closed, for
pm_dashboard.py's second P&L figure, where the bot's own `pnl` rows do not say. They do since
2027-01-02; this is for the days before, and for a day whose rows lack one.

    python polymarket_last_trades.py [--run DIR] [--no-books]

It reads Polymarket's public trade tape (one file of some 700 MB per trade day, which runs from
17:00 ET the day before to 17:00 ET and is posted about 18:35 ET), a piece at a time and keeping
only our markets. Where the tape of a day's last hours is not out yet, it asks the public book when
the market last traded: a trade from before the day closed is that day's last. What is still not
known stays out, the page says so, and a later run adds it. Nothing known is read again.

No key and no orders. Writes last_trades.json in the run's folder: {day: {market: price}}.
"""
import argparse
import os
import sys
import time
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

import requests

import pm_dashboard as pd
import polymarket_fair as pf
from polymarket_us_client import PolymarketUSClient, PolymarketUSError

TAPE = "https://www.polymarketexchange.com/files/time-and-sales/{}-time-and-sales.csv"
OUT = "last_trades.json"
ROLL_S = 7 * 3600            # a trade day begins at 17:00 ET the day before
BOOK_GAP_S = 2.0             # the live bot shares this address's request limit
Need = Dict[str, Tuple[float, List[str]]]


def wanted(run: str, known: Dict[str, Dict[str, float]]) -> Tuple[Need, Optional[str]]:
    """({closed day: (when its last row was written, the markets held then with no last trade)},
    the trade day of the first fill)."""
    pnl, fills = pd.read_pnl(run), pd.read_fills(run, {}, time.time())
    held = pd.books(pnl, fills, pd.read_settled(run), known)
    days = list(pnl)[:-1]                        # the last one is still going on
    need = {d: (pnl[d][-1]["t"], sorted(s for s, v in held[d].items() if v[2] is None)) for d in days}
    return ({d: v for d, v in need.items() if v[1]},
            datetime.fromtimestamp(fills[0]["t"] + ROLL_S, pd.ET).strftime("%Y-%m-%d") if fills else None)


def tape_lines(day: str) -> Optional[Iterable[bytes]]:
    """The day's tape, or None when it is not posted."""
    r = requests.get(TAPE.format(day.replace("-", "")), stream=True, timeout=60)
    if r.status_code == 404:
        r.close()
        return None
    r.raise_for_status()
    return r.iter_lines(chunk_size=1 << 20)


def from_tape(need: Need, first: str, lines=tape_lines) -> Dict[str, Dict[str, float]]:
    """The last trade of each market before each close. Every one of them traded after `first`
    began: we hold it, so we traded it. A close is answered once the tape runs past it."""
    last: Dict[bytes, Tuple[float, float]] = {}
    want = {s.encode() for _, slugs in need.values() for s in slugs}
    left, out = sorted((t, d) for d, (t, _) in need.items()), {}
    day = first
    while left:
        rows = lines(day)
        if rows is None:
            break
        for row in rows:
            part = row.split(b",")
            if len(part) != 4 or part[1] not in want:
                continue
            at = pd.epoch(part[0].decode())
            while left and at > left[0][0]:
                out[left.pop(0)[1]] = dict(last)
            if not left:
                break
            if part[1] not in last or at >= last[part[1]][0]:
                last[part[1]] = (at, float(part[2]))
        day = pd.next_day(day)
    return {d: {s: got[s.encode()][1] for s in need[d][1] if s.encode() in got} for d, got in out.items()}


def from_books(need: Need, client, gap_s: float = BOOK_GAP_S) -> Dict[str, Dict[str, float]]:
    """The same from the public books, for a market that has not traded since the close."""
    out: Dict[str, Dict[str, float]] = {}
    for s in sorted({s for _, slugs in need.values() for s in slugs}):
        try:
            st = client.book(s).get("stats") or {}
            at, px = pd.epoch(st.get("lastTradeSetTime")), float((st.get("lastTradePx") or {}).get("value"))
        except (PolymarketUSError, TypeError, ValueError):
            at = None
        for d, (t, slugs) in need.items():
            if at and at <= t and s in slugs:
                out.setdefault(d, {})[s] = px
        time.sleep(gap_s)
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", default=None, help="the bot's run folder (default: the one the page shows)")
    ap.add_argument("--no-books", action="store_true", help="the tape only")
    args = ap.parse_args(argv)
    run = args.run or pd.pick(pd.ROOT, None)
    path = os.path.join(run, OUT)
    known = pf.read_json(path) or {}
    need, first = wanted(run, known)
    for ask in ("tape", "books"):
        if not need or (ask == "books" and args.no_books):
            break
        got = from_tape(need, first) if ask == "tape" else from_books(need, PolymarketUSClient(signed=False))
        for d, px in got.items():
            known.setdefault(d, {}).update(px)
        pf.write_json(path, known)
        need, _ = wanted(run, known)
    for d in sorted(set(known) | set(need)):
        print(f"{d}: {len(known.get(d) or {})} last trades" + (f", {len(need[d][1])} not known yet" if d in need else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
