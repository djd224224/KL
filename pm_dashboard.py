#!/usr/bin/env python3
"""pm_dashboard.py -- the Polymarket US bot's command center page, the same shape as the Kalshi
one (Jack 2026-12-29: "Build an IMM dashboard for Polymarket that's the same as the kalshi and
have it on Tailscale too").

    python pm_dashboard.py [--mode live|paper] [--out PATH] [--log PATH]

Task "KL polymarket dashboard" runs it every 5 minutes. It writes
run-logs/polymarket-imm/fair-test/dashboard/pm_dashboard.html, and imm_dashboard_serve.py puts
that on the tailnet at /pm_dashboard.html. It reads the bot's own files and nothing else: no
exchange, no keys, no orders.

Where each number comes from:
- modelled rewards and trading P&L: the bot's `pnl` rows (every 5 minutes, and as a day ends),
  by market. Trading P&L is marked to market and includes the exchange's rebates.
- what a position is worth, as on the Kalshi page (Jack 2027-01-02: "Make the P&L calc consistent
  with kalshi"): Polymarket's last trade in that market, with the same P&L at the bot's own marks
  (the middle of the book) beside it. The last trades are in the same rows since 2027-01-02; before
  that in last_trades.json, which polymarket_last_trades.py filled from Polymarket's own trade tape.
  A market whose last trade is not known at one end of a window stays at our mark at both, so that
  the change of basis is in no P&L. The bot's own loss stop goes by its marks.
- realized, and the bridge: our positions as the `fills` and `settled` rows build them. Realized is
  against the average cost. Carry is what the window began with, from its price then to its price
  at the end, or as it left, or what it settled at; new fills are the rest.
- paid rewards: earnings.json, what Polymarket's own list says it paid, by day and family.
- mark-outs: a fill against the middle of the others' book 5 and 30 minutes later, from the
  `cycle` rows (one per market every 5 minutes).
- the book, fairs, limits, stops: status.json, written after every pass.
- unquoted, new and upcoming markets: fair/board.json, from polymarket_board.py's pass over the
  reward list every half hour.

The look, the charts and the tables ARE the Kalshi page's: they are cut out of
imm_dashboard_template.html at each build, so a fix there shows here too. If a marker they are
cut at is gone the build stops and the last page stays up.
"""
import argparse
import bisect
import glob
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterator, List, Optional, Tuple
from zoneinfo import ZoneInfo

import polymarket_board as pb
import polymarket_fair as pf
from replace_retry import replace_retry

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "run-logs", "polymarket-imm", "fair-test")
PAGE = os.path.join("dashboard", "pm_dashboard.html")
TEMPLATE = os.path.join(HERE, "pm_dashboard_template.html")
KALSHI = os.path.join(HERE, "imm_dashboard_template.html")
ET = ZoneInfo("America/New_York")
MARKOUT_DAYS = 30           # older fills keep their mark-out to now only
FILLS_SHOWN = 400
CURVE_POINTS = 300
MARK_LATE_S = 600.0         # a mark this much past its horizon is not that horizon's
FAMILIES = {"ski": "Ski snowfall", "elections": "Elections", "states": "State winners", "macro": "Economy",
            "weather": "Daily weather", "crypto": "Coins", "yields": "Treasury yields", "homes": "Home prices",
            "ships": "Ship traffic", "shows": "Films and shows", "politicians": "Politicians",
            "companies": "Companies and AI", "sports": "Season-long sport", "auto": "New events", "figures": "Published figures",
            "other": "Other"}


# ------------------------------------------------------------------ reading

def epoch(iso) -> Optional[float]:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def rows_of(path: str, has: str = "") -> Iterator[dict]:
    """The file's JSON rows; `has` skips lines without it before parsing them."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if has in line:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue                 # cut short by a crash, or being written
                    if isinstance(r, dict):
                        yield r
    except OSError:
        return


def files(run: str, name: str) -> List[Tuple[str, str]]:
    """[(ET day, path)] of a kind of row, oldest first."""
    out = []
    for p in glob.glob(os.path.join(run, f"{name}_*.jsonl")):
        out.append((os.path.basename(p)[len(name) + 1:-6], p))
    return sorted(r for r in out if len(r[0]) == 10)


def tail_row(path: str) -> dict:
    last: dict = {}
    for r in rows_of(path):
        last = r
    return last


def day_start(day: str) -> float:
    return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=ET).timestamp()


def next_day(day: str, n: int = 1) -> str:
    return (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=n)).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ the parts

def read_pnl(run: str, book: Optional["Book"] = None) -> Dict[str, List[dict]]:
    """ET day -> its rows in order. The row written as a day ends sits in the next day's file.
    Only a day's last row keeps its markets: the rest would be some 20 MB a day. With a `book`
    a row that has last trades gets `gap`: what we hold at them, less at our marks."""
    out: Dict[str, List[dict]] = {}
    last: Dict[str, dict] = {}
    for _, path in files(run, "pnl"):
        for r in rows_of(path):
            t, day = epoch(r.get("ts")), r.get("day")
            if t and day:
                r["t"] = t
                if book and t >= book.t:
                    r["gap"] = book.to(t).gap(r.get("markets") or {})
                out.setdefault(day, []).append(r)
                was = last.get(day)
                if was is None or t >= was["t"]:
                    last[day] = r
                else:
                    was = r
                if was:
                    was.pop("markets", None)
    for rows in out.values():
        rows.sort(key=lambda r: r["t"])
    return dict(sorted(out.items()))


def read_days(run: str, st: dict, pnl: Dict[str, List[dict]], paid: Dict[str, Dict[str, float]]) -> List[dict]:
    """One row per ET day, today last. The bot's own `daily` row is the day's word once it is
    closed; a day the bot was down through midnight has its last `pnl` row."""
    closed = {}
    for _, path in files(run, "daily"):
        for r in rows_of(path):
            if r.get("day"):
                closed[r["day"]] = r
    now = st.get("today") or {}
    if now.get("day"):
        closed.setdefault(now["day"], now)
    out = []
    for d in sorted(set(closed) | set(pnl)):
        r = closed.get(d) or {}
        last = pnl[d][-1] if d in pnl else {}
        rew, by = r.get("est_rewards", last.get("rewards")), r.get("rewards_by_family") or {}
        out.append({"d": d, "rew": rew or 0.0, "pnl": r.get("trading_pnl", last.get("pnl")),
                    "paid": round(sum(paid[d].values()), 2) if d in paid else None,
                    "fills": r.get("fills", last.get("fills")) or 0, "up": r.get("up_share"),
                    "halted": bool(r.get("halted")), "fam": {f: [v, (r.get("pnl_by_family") or {}).get(f)] for f, v in by.items()},
                    "live": d == now.get("day")})
    return out


def read_fills(run: str, marks: Dict[str, float], now: float) -> List[dict]:
    """Every fill with what it was worth later, per contract on our side, in $."""
    fills = []
    for _, path in files(run, "fills"):
        for r in rows_of(path):
            t = epoch(r.get("ts"))
            if t and r.get("slug") and r.get("qty"):
                fills.append({"t": t, "slug": r["slug"], "side": r.get("side"), "qty": r["qty"], "px": r.get("price"),
                              "fair": r.get("fair"), "rebate": r.get("rebate")})
    fills.sort(key=lambda r: r["t"])
    want = {f["slug"] for f in fills if now - f["t"] < MARKOUT_DAYS * 86400}
    mids = read_mids(run, want, now)
    for f in fills:
        sign = 1.0 if f["side"] == "bid" else -1.0
        for name, secs in (("m5", 300.0), ("m30", 1800.0)):
            m = mark_at(mids.get(f["slug"]), f["t"] + secs)
            f[name] = None if m is None else round(sign * (m - f["px"]), 4)
        m = marks.get(f["slug"])
        f["now"] = None if m is None else round(sign * (m - f["px"]), 4)
        f["edge"] = None if f["fair"] is None else round(sign * (f["fair"] - f["px"]), 4)
    return fills


def read_settled(run: str) -> List[dict]:
    """What our positions in resolved markets were paid, oldest first."""
    out = [{"t": epoch(r.get("ts")), "slug": r.get("slug"), "yes": r.get("yes")} for _, path in files(run, "settled") for r in rows_of(path)]
    return sorted((r for r in out if r["t"] and r["slug"] and r["yes"] is not None), key=lambda r: r["t"])


class Book:
    """Our positions, their average cost and what they realized, from the fills and what settled."""

    def __init__(self, fills: List[dict], settled: List[dict]):
        self.events = sorted([(f["t"], 0, f) for f in fills] + [(r["t"], 1, r) for r in settled], key=lambda e: e[:2])
        self.i, self.t = 0, 0.0
        self.pos, self.avg, self.cash, self.real = ({} for _ in range(4))      # contracts (short negative) and $, by market

    def to(self, t: float) -> "Book":
        """Every event up to `t`."""
        while self.i < len(self.events) and self.events[self.i][0] <= t:
            _, paid, e = self.events[self.i]
            self.i += 1
            s, px = e["slug"], e["yes"] if paid else e["px"]
            n, rebate = self.pos.get(s, 0.0), 0.0 if paid else e["rebate"] or 0.0
            qty = -n if paid else e["qty"] if e["side"] == "bid" else -e["qty"]
            cost, shut = self.avg.get(s, px), min(abs(qty), abs(n)) if qty * n < 0 else 0.0
            self.real[s] = self.real.get(s, 0.0) + (shut if n > 0 else -shut) * (px - cost) + rebate
            if abs(qty) - shut > 1e-9:
                self.avg[s] = (cost * (abs(n) - shut) + px * (abs(qty) - shut)) / (abs(n) + abs(qty) - 2 * shut)
            self.cash[s] = self.cash.get(s, 0.0) - qty * px + rebate
            self.pos[s] = n + qty
        self.t = t
        return self

    def gap(self, markets: Dict[str, list]) -> Optional[float]:
        """What we hold at the last trades of a `pnl` row less at its marks; None for a row without them."""
        known, out = False, 0.0
        for s, v in markets.items():
            known = known or len(v) > 3
            n = self.pos.get(s, 0.0)
            if len(v) > 3 and v[3] is not None and abs(n) > 1e-6:
                out += n * (v[3] - (self.avg[s] if v[2] is None else v[2]))
        return out if known else None


def books(pnl: Dict[str, List[dict]], fills: List[dict], settled: List[dict], lasts: Dict[str, Dict[str, float]]) -> Dict[str, Dict[str, list]]:
    """ET day -> what we held at its last row: slug -> [contracts (short negative), our mark, the last trade].
    Rows from before 2027-01-02 have no mark: it follows from the P&L, which is cash + contracts x mark."""
    ours, out = Book(fills, settled), {}
    for day, rows in pnl.items():
        ours.to(rows[-1]["t"])
        book = out[day] = {}
        for s, v in (rows[-1].get("markets") or {}).items():
            n = ours.pos.get(s, 0.0)
            if abs(n) > 1e-6:
                mark = v[2] if len(v) > 2 and v[2] is not None else round(min(max((v[1] - ours.cash[s]) / n, 0.0), 1.0), 4)
                last = v[3] if len(v) > 3 and v[3] is not None else (lasts.get(day) or {}).get(s)
                book[s] = [n, mark, last]
    return out


def realized(pnl: Dict[str, List[dict]], fills: List[dict], settled: List[dict]) -> Dict[str, Dict[str, float]]:
    """ET day -> slug -> what it realized from the first order to the day's last row, rebates included."""
    ours = Book(fills, settled)
    return {day: dict(ours.to(rows[-1]["t"]).real) for day, rows in pnl.items()}


def at_last_trade(out: Dict[str, dict], pnl: Dict[str, List[dict]], held: Dict[str, Dict[str, list]], real: Dict[str, Dict[str, float]],
                  days: List[str], fills: List[dict], settled: List[dict]) -> Dict[str, dict]:
    """window_markets' rows, from our marks to the last trades: `pnl` moves and `gap` is what brings it
    back to the marks. With them `real` (realized), `cr` / `cs` (what the window's opening positions made
    by their price / by settling), and `wait` on a market left at our marks: a last trade is not known."""
    inside, before = [d for d in days if d in pnl], [d for d in pnl if d < (days[0] if days else "")]
    if not inside:
        return out
    first, last = held[before[-1]] if before else {}, held[inside[-1]]
    real0, real1 = real[before[-1]] if before else {}, real[inside[-1]]
    t0, t1 = pnl[before[-1]][-1]["t"] if before else 0.0, pnl[inside[-1]][-1]["t"]
    paid = {r["slug"]: r["yes"] for r in reversed(settled) if t0 < r["t"] <= t1}
    left = {f["slug"]: f["px"] for f in fills if t0 < f["t"] <= t1}          # what a position we no longer hold went at
    for s in set(first) | set(last) | set(out):
        r = out.setdefault(s, {"rew": 0.0, "pnl": 0.0, "fills": 0, "cts": 0.0, "usd": 0.0})
        a, b = first.get(s), last.get(s)
        wait = any(e is not None and e[2] is None for e in (a, b))
        over = 0.0 if wait else sum(sign * e[0] * (e[2] - e[1]) for sign, e in ((1, b), (-1, a)) if e)
        put = {"gap": -over, "real": real1.get(s, 0.0) - real0.get(s, 0.0), "wait": int(wait)}
        if a:
            at = 1 if wait else 2
            if s in paid:
                put["cs"] = a[0] * (paid[s] - a[at])
            else:
                put["cr"] = a[0] * ((b[at] if b else left.get(s, a[at])) - a[at])
        r["pnl"] = round(r["pnl"] + over, 4)
        r.update({k: round(v, 4) for k, v in put.items() if abs(v) > 5e-5})
    return out


def read_mids(run: str, slugs: set, now: float) -> Dict[str, Tuple[List[float], List[float]]]:
    out: Dict[str, Tuple[List[float], List[float]]] = {}
    oldest = datetime.fromtimestamp(now - MARKOUT_DAYS * 86400, ET).strftime("%Y-%m-%d")
    for day, path in files(run, "cycle") if slugs else []:
        if day < oldest:
            continue
        for r in rows_of(path):
            if r.get("slug") in slugs and r.get("bb") is not None and r.get("ba") is not None:
                t = epoch(r.get("ts"))
                if t:
                    ts, ms = out.setdefault(r["slug"], ([], []))
                    ts.append(t)
                    ms.append((r["bb"] + r["ba"]) / 2)
    return out


def mark_at(series: Optional[Tuple[List[float], List[float]]], t: float) -> Optional[float]:
    """The first mark at or after t, if it is not too late to be that horizon's."""
    if not series:
        return None
    i = bisect.bisect_left(series[0], t)
    return series[1][i] if i < len(series[0]) and series[0][i] - t <= MARK_LATE_S else None


def window_markets(pnl: Dict[str, List[dict]], days: List[str], fills: List[dict], start: float,
                   end: float) -> Dict[str, dict]:
    """slug -> {rew, pnl, fills, cts, usd} over the window's days."""
    out: Dict[str, dict] = {}

    def row(slug: str) -> dict:
        return out.setdefault(slug, {"rew": 0.0, "pnl": 0.0, "fills": 0, "cts": 0.0, "usd": 0.0})
    before = [d for d in pnl if d < (days[0] if days else "")]
    base = (pnl[before[-1]][-1].get("markets") or {}) if before else {}
    inside = [d for d in days if d in pnl]
    for d in inside:
        for slug, v in (pnl[d][-1].get("markets") or {}).items():
            if v[0]:
                row(slug)["rew"] += v[0]
    if inside:
        last = pnl[inside[-1]][-1].get("markets") or {}
        for slug in set(last) | set(base):
            d = (last.get(slug) or [0, 0])[1] - (base.get(slug) or [0, 0])[1]
            if abs(d) > 5e-5:
                row(slug)["pnl"] = d
    for f in fills:
        if start <= f["t"] < end:
            r = row(f["slug"])
            r["fills"] += 1
            r["cts"] += f["qty"]
            r["usd"] += f["qty"] * (f["px"] if f["side"] == "bid" else 1 - f["px"])
    return {s: {k: round(v, 4) for k, v in r.items()} for s, r in out.items()}


def curve(pnl: Dict[str, List[dict]], days: List[str], total: float) -> List[list]:
    """[[t, modelled rewards, trading P&L]] cumulative through the window, at the last trades, up to the
    window's own `total`. Rows without them follow our marks between the ones that have them."""
    pts, rew0, pnl0 = [], 0.0, 0.0
    for d in days:
        rows = pnl.get(d) or []
        for r in rows:
            pts.append([round(r["t"]), round(rew0 + (r.get("rewards") or 0.0), 4), pnl0 + (r.get("pnl") or 0.0), r.get("gap")])
        if rows:
            rew0, pnl0 = pts[-1][1], pts[-1][2]
    if not pts:
        return []
    start, end = round(day_start(next(d for d in days if d in pnl))), pts[-1][3]
    over = total - pts[-1][2]                    # a market left at our marks counts nothing in it, at either end
    known = [(start, 0.0)] + [(p[0], p[3] - end + over) for p in pts[:-1] if p[3] is not None and end is not None] + [(pts[-1][0], over)]
    ts = [t for t, _ in known]

    def add(t: float) -> float:
        i = bisect.bisect_right(ts, t)
        if i in (0, len(ts)):
            return known[max(i - 1, 0)][1]
        (ta, a), (tb, b) = known[i - 1], known[i]
        return a + (b - a) * (t - ta) / (tb - ta)
    pts = [[t, rew, round(p + add(t), 4)] for t, rew, p, _ in pts]
    step = max(1, len(pts) // CURVE_POINTS)
    out = pts[::step]
    if out[-1] != pts[-1]:
        out.append(pts[-1])
    return [[start, 0.0, 0.0]] + out


def windows(today: str, first: str, now: float) -> Dict[str, dict]:
    def span(a: str, b: str) -> List[str]:
        n = round((day_start(b) - day_start(a)) / 86400)
        return [next_day(a, i) for i in range(n + 1)]
    yday, week = next_day(today, -1), next_day(today, -6)
    named = lambda d: datetime.strptime(d, "%Y-%m-%d").strftime("%b ") + str(int(d[8:]))      # noqa: E731
    return {
        "today": {"label": "Today", "desc": f"{named(today)}, midnight ET to now", "days": [today],
                  "start": day_start(today), "end": now},
        "yday": {"label": "Yesterday", "desc": f"{named(yday)}, the ET day", "days": [yday],
                 "start": day_start(yday), "end": day_start(today)},
        "7d": {"label": "7 days", "desc": f"{named(max(week, first))} to now", "days": span(max(week, first), today),
               "start": day_start(max(week, first)), "end": now},
        "all": {"label": "Since start", "desc": f"since {named(first)}", "days": span(first, today),
                "start": day_start(first), "end": now}}


def hold_rows(run: str, today: str) -> List[dict]:
    """The stops that started today and yesterday, newest first."""
    out = []
    for day, path in files(run, "risk")[-2:]:
        if day >= next_day(today, -1):
            for r in rows_of(path):
                t = epoch(r.get("ts"))
                if t:
                    out.append({"t": t, **{k: v for k, v in r.items() if k != "ts"}})
    return out[::-1][:200]


def last_pass(st: dict) -> Optional[float]:
    """When the bot last finished a pass; its status is written after a failed one too."""
    return st["last_pass"] if "last_pass" in st else epoch(st.get("updated_at"))


def health(run: str, st: dict, now: float, today: str) -> dict:
    orders: Counter = Counter()
    for r in rows_of(os.path.join(run, f"orders_{today}.jsonl")):
        orders[r.get("op") or "?"] += 1
    errors, last = 0, ""
    try:
        with open(os.path.join(run, f"bot_{today}.log"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if "cycle error" in line or "failed" in line:
                    errors, last = errors + 1, line.strip()[:160]
    except OSError:
        pass
    watch = pf.read_json(os.path.join(run, "watch.json"))
    fresh = {n: epoch_file(os.path.join(run, n if "." in n else f"{n}_{today}.jsonl"))
             for n in ("status.json", "pnl", "cycle", "selection", "fills", "orders", "earnings.json", "watch.json", "fair/board.json")}
    return {"at": last_pass(st), "closed": bool(st.get("closed")), "started": epoch(st.get("started")), "cycles": st.get("cycles"),
            "orders": dict(orders), "errors": errors, "last_error": last, "trouble": st.get("trouble") or {},
            "watch_at": watch.get("at"), "watch_on": watch.get("told") or [], "files": fresh}


def epoch_file(path: str) -> Optional[float]:
    try:
        return round(os.path.getmtime(path))
    except OSError:
        return None


# ------------------------------------------------------------------ the page

def build(run: str, now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    pf.load_pairs(os.path.join(run, "fair"))         # the events the bot added by itself, for family and event
    st = pf.read_json(os.path.join(run, "status.json"))
    today = datetime.fromtimestamp(now, ET).strftime("%Y-%m-%d")
    paid = {d: v for d, v in (pf.read_json(os.path.join(run, "earnings.json")).get("days") or {}).items()}
    held = st.get("positions") or {}
    marks = {s: p["mark"] for s, p in held.items() if p.get("mark") is not None}
    for m in st.get("markets") or []:
        if m.get("bid") is not None and m.get("ask") is not None:
            marks.setdefault(m["slug"], (m["bid"] + m["ask"]) / 2)
    fills, settled = read_fills(run, marks, now), read_settled(run)
    pnl = read_pnl(run, Book(fills, settled))
    days = read_days(run, st, pnl, paid)
    last_from = next((r["t"] for rows in pnl.values() for r in rows if r.get("gap") is not None), None)
    at_close, real = books(pnl, fills, settled, pf.read_json(os.path.join(run, "last_trades.json"))), realized(pnl, fills, settled)
    for d in days:
        if d["d"] in pnl:
            if pnl[d["d"]][-1].get("markets"):   # added up by market as in the windows: the bot's own total is from some seconds earlier
                rows = at_last_trade(window_markets(pnl, [d["d"]], [], 0.0, 0.0), pnl, at_close, real, [d["d"]], fills, settled).values()
                d.update({k: round(sum(r.get(k, 0) for r in rows), 4) for k in ("pnl", "gap", "real", "wait")})
            close, ends = pnl[d["d"]][-1], at_close[d["d"]].values()
            if close.get("gap") is None and all(last is not None for _, _, last in ends):
                close["gap"] = sum(n * (last - mark) for n, mark, last in ends)
    for s, v in (at_close[max(at_close)] if at_close else {}).items():
        if s in held:
            held[s]["last"] = v[2]
    sel = files(run, "selection")
    picked = tail_row(sel[-1][1]) if sel else {}
    first = min([d["d"] for d in days] + [today])
    wins = windows(today, first, now)
    for w in wins.values():
        w["markets"] = window_markets(pnl, w["days"], fills, w["start"], w["end"])
        at_last_trade(w["markets"], pnl, at_close, real, w["days"], fills, settled)
        w["curve"] = curve(pnl, w["days"], sum(r["pnl"] for r in w["markets"].values()))
    info = pf.read_json(os.path.join(run, "markets.json"))
    labels = {m["slug"]: m.get("label") for m in st.get("markets") or []}
    labels.update({s: p.get("title") for s, p in held.items() if p.get("title")})
    slugs = set(labels) | set(held) | {f["slug"] for f in fills} | {r["slug"] for r in picked.get("skipped") or []}
    for w in wins.values():
        slugs |= set(w["markets"])
    names = {}
    for s in sorted(slugs):
        row = info.get(s) or []
        names[s] = [labels.get(s) or " | ".join(x for x in row[2:4] if x) or s, pf.family(s), pf.event_of(s)]
    keep = ("mode", "day_pnl", "halted_until", "est_rate_day", "est_rewards_today", "est_rewards_total", "equity", "unwind",
            "night", "holds", "hold_counts", "market_halts", "account", "limits", "use", "unwind_only", "halt_file", "fairs",
            "markets", "orders", "positions")
    return {"generated": round(now), "today": today, "first": first, "last_from": last_from, "names": names, "families": FAMILIES,
            "windows": wins, "days": days, "paid_by_family": paid, "fills": fills[::-1][:FILLS_SHOWN], "nfills": len(fills),
            "bot": {k: st.get(k) for k in keep}, "holds_log": hold_rows(run, today),
            "ranked": {**{k: picked.get(k) for k in ("universe", "books", "scored", "budget", "skipped")},
                       "at": epoch(picked.get("ts")), "chosen": len(picked.get("chosen") or [])},
            "board": pb.page(os.path.join(run, "fair"), st, picked, now),
            "health": health(run, st, now, today)}


def cut(text: str, start: str, end: str) -> str:
    """The Kalshi template from one marker up to the next."""
    a = text.find(start)
    b = text.find(end, a + 1)
    if a < 0 or b < 0:
        raise ValueError(f"imm_dashboard_template.html has no {(start if a < 0 else end)!r}: nothing written")
    return text[a:b]


def render(model: dict) -> str:
    with open(TEMPLATE, encoding="utf-8") as f:
        page = f.read()
    with open(KALSHI, encoding="utf-8") as f:
        kalshi = f.read()
    blob = json.dumps(model, separators=(",", ":"), default=str).replace("</", "<\\/").replace("<!--", "<\\!--")
    for mark, text in (
            ("/*__CSS__*/", cut(kalshi, "<style>", "</style>")[len("<style>"):]),
            ("/*__UTILITIES__*/", cut(kalshi, "/* ======================= utilities", "/* ======================= state")),
            ("/*__CHARTS__*/", cut(kalshi, "/* ======================= charts", "\nfunction mktCell")),
            ("/*__BRIDGE__*/", cut(kalshi, "/* the window's P&L as a bridge", "\n/* maker-fill mark-outs")),
            ("/*__DATA__*/null", blob)):               # last: nothing in the data is ever replaced
        if page.count(mark) != 1:
            raise ValueError(f"pm_dashboard_template.html must have {mark} once")
        page = page.replace(mark, text)
    return page


def write(page: str, out: str) -> None:
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(page)
    replace_retry(tmp, out)


def live_strip(root: str = ROOT, now: Optional[float] = None) -> dict:
    """What the page shows between builds, for imm_dashboard_serve.py: the page's build and a
    few fields of the bot's status."""
    now = time.time() if now is None else now
    run = pick(root, None)
    st = pf.read_json(os.path.join(run, "status.json"))
    use, limits = st.get("use") or {}, st.get("limits") or {}
    return {"now": round(now), "built": epoch_file(os.path.join(root, PAGE)), "at": last_pass(st),
            "closed": bool(st.get("closed")), "mode": st.get("mode"), "quoted": len({o["slug"] for o in st.get("orders") or []}),
            "of": len(st.get("markets") or []), "orders": len(st.get("orders") or []),
            "est": st.get("est_rate_day"), "rew": st.get("est_rewards_today"), "pnl": st.get("day_pnl"),
            "used": use.get("budget"), "budget": limits.get("budget"), "halted": st.get("halted_until") or 0,
            "halt_file": bool(st.get("halt_file")), "unwind_only": bool(st.get("unwind_only")),
            "holds": len(st.get("holds") or [])}


def pick(root: str, mode: Optional[str]) -> str:
    """The run's folder: live once it has a status, else paper."""
    if mode is None:
        mode = "live" if os.path.exists(os.path.join(root, "live", "status.json")) else "paper"
    return os.path.join(root, mode)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mode", choices=("live", "paper"))
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--out")
    ap.add_argument("--log", help="append the output here (the task runs without a window)")
    args = ap.parse_args(argv)
    if args.log:
        os.makedirs(os.path.dirname(os.path.abspath(args.log)), exist_ok=True)
        big = os.path.exists(args.log) and os.path.getsize(args.log) > 1_000_000
        sys.stdout = sys.stderr = open(args.log, "w" if big else "a", encoding="utf-8")
    t0 = time.time()
    page = render(build(pick(args.root, args.mode)))
    write(page, args.out or os.path.join(args.root, PAGE))
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} page written: {len(page) / 1e6:.2f} MB in {time.time() - t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
