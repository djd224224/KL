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
- the same positions at Polymarket's last trade: the same rows since 2027-01-02, and before that
  last_trades.json, which polymarket_last_trades.py filled from Polymarket's own trade tape.
- the bridge: our positions as the `fills` and `settled` rows build them. Carry is what the window
  began with, from its price then to its price at the end or what it settled at; new fills are the rest.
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

def read_pnl(run: str) -> Dict[str, List[dict]]:
    """ET day -> its rows in order. The row written as a day ends sits in the next day's file.
    Only a day's last row keeps its markets: the rest would be some 20 MB a day."""
    out: Dict[str, List[dict]] = {}
    last: Dict[str, dict] = {}
    for _, path in files(run, "pnl"):
        for r in rows_of(path):
            t, day = epoch(r.get("ts")), r.get("day")
            if t and day:
                r["t"] = t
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


def read_fills(run: str, marks: Dict[str, float], now: float, mids: Optional[dict] = None) -> List[dict]:
    """Every fill with what it was worth later, per contract on our side, in $. `mids` takes the
    prices read for it."""
    fills = []
    for _, path in files(run, "fills"):
        for r in rows_of(path):
            t = epoch(r.get("ts"))
            if t and r.get("slug") and r.get("qty"):
                fills.append({"t": t, "slug": r["slug"], "side": r.get("side"), "qty": r["qty"], "px": r.get("price"),
                              "fair": r.get("fair"), "rebate": r.get("rebate")})
    fills.sort(key=lambda r: r["t"])
    want = {f["slug"] for f in fills if now - f["t"] < MARKOUT_DAYS * 86400}
    mids = {} if mids is None else mids
    mids.update(read_mids(run, want, now))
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


def books(pnl: Dict[str, List[dict]], fills: List[dict], settled: List[dict], lasts: Dict[str, Dict[str, float]]) -> Dict[str, Dict[str, list]]:
    """ET day -> what we held at its last row: slug -> [contracts (short negative), our mark, the last trade].
    Rows from before 2027-01-02 have no mark: it follows from the P&L, which is cash + contracts x mark."""
    events = sorted([(f["t"], 0, f) for f in fills] + [(r["t"], 1, r) for r in settled], key=lambda e: e[:2])
    pos: Dict[str, float] = {}
    cash: Dict[str, float] = {}
    out: Dict[str, Dict[str, list]] = {}
    i = 0
    for day, rows in pnl.items():
        while i < len(events) and events[i][0] <= rows[-1]["t"]:
            _, paid, e = events[i]
            s, i = e["slug"], i + 1
            qty = -pos.get(s, 0.0) if paid else e["qty"] if e["side"] == "bid" else -e["qty"]
            cash[s] = cash.get(s, 0.0) - qty * (e["yes"] if paid else e["px"]) + (0.0 if paid else e["rebate"] or 0.0)
            pos[s] = pos.get(s, 0.0) + qty
        book = out[day] = {}
        for s, v in (rows[-1].get("markets") or {}).items():
            n = pos.get(s, 0.0)
            if abs(n) > 1e-6:
                mark = v[2] if len(v) > 2 and v[2] is not None else round(min(max((v[1] - cash[s]) / n, 0.0), 1.0), 4)
                last = v[3] if len(v) > 3 and v[3] is not None else (lasts.get(day) or {}).get(s)
                book[s] = [n, mark, last]
    return out


def gaps(book: Dict[str, list]) -> Dict[str, Optional[float]]:
    """slug -> what the position is worth at the last trade less at our mark; None while that trade is not known."""
    return {s: None if last is None else n * (last - mark) for s, (n, mark, last) in book.items()}


def add_split(out: Dict[str, dict], pnl: Dict[str, List[dict]], held: Dict[str, Dict[str, list]], days: List[str], fills: List[dict],
              settled: List[dict], mids: Dict[str, Tuple[List[float], List[float]]]) -> None:
    """Onto window_markets' rows: `cr` what the window's opening positions made by their price, `cs` by
    settling in it, `gap` what the last trade adds to the P&L (None: not known yet)."""
    inside, before = [d for d in days if d in pnl], [d for d in pnl if d < (days[0] if days else "")]
    if not inside:
        return
    first, last = held[before[-1]] if before else {}, held[inside[-1]]
    t0, t1 = pnl[before[-1]][-1]["t"] if before else 0.0, pnl[inside[-1]][-1]["t"]
    rows = pnl[inside[-1]][-1].get("markets") or {}
    paid = {r["slug"]: r["yes"] for r in reversed(settled) if t0 < r["t"] <= t1}
    traded = {f["slug"]: f["px"] for f in fills if t0 < f["t"] <= t1}

    def end_mark(slug: str, mark: float) -> float:
        """Its price as the window ends, also when we no longer hold it."""
        v = rows.get(slug) or []
        if slug in last:
            return last[slug][1]
        if len(v) > 2 and v[2] is not None:
            return v[2]
        ts, ms = mids.get(slug, ([], []))
        i = bisect.bisect_right(ts, t1) - 1
        return ms[i] if i >= 0 and ts[i] > t0 else traded.get(slug, mark)
    was, now = gaps(first), gaps(last)
    for s in set(first) | set(last):
        r = out.setdefault(s, {"rew": 0.0, "pnl": 0.0, "fills": 0, "cts": 0.0, "usd": 0.0})
        if s in first:
            n, mark = first[s][:2]
            r["cs" if s in paid else "cr"] = round(n * ((paid[s] if s in paid else end_mark(s, mark)) - mark), 4)
        a, b = was.get(s, 0.0), now.get(s, 0.0)
        r["gap"] = None if a is None or b is None else round(b - a, 4)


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


def curve(pnl: Dict[str, List[dict]], days: List[str]) -> List[list]:
    """[[t, modelled rewards, trading P&L]] cumulative through the window."""
    pts, rew0, pnl0 = [], 0.0, 0.0
    for d in days:
        rows = pnl.get(d) or []
        for r in rows:
            pts.append([round(r["t"]), round(rew0 + (r.get("rewards") or 0.0), 4), round(pnl0 + (r.get("pnl") or 0.0), 4)])
        if rows:
            rew0, pnl0 = pts[-1][1], pts[-1][2]
    if not pts:
        return []
    step = max(1, len(pts) // CURVE_POINTS)
    out = pts[::step]
    if out[-1] != pts[-1]:
        out.append(pts[-1])
    return [[round(day_start(next(d for d in days if d in pnl))), 0.0, 0.0]] + out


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
    pnl = read_pnl(run)
    days = read_days(run, st, pnl, paid)
    held = st.get("positions") or {}
    marks = {s: p["mark"] for s, p in held.items() if p.get("mark") is not None}
    for m in st.get("markets") or []:
        if m.get("bid") is not None and m.get("ask") is not None:
            marks.setdefault(m["slug"], (m["bid"] + m["ask"]) / 2)
    mids: dict = {}
    fills, settled = read_fills(run, marks, now, mids), read_settled(run)
    at_close = books(pnl, fills, settled, pf.read_json(os.path.join(run, "last_trades.json")))
    for d in days:
        if d["d"] in pnl:
            one: Dict[str, dict] = {}
            add_split(one, pnl, at_close, [d["d"]], [], [], {})
            far = [r["gap"] for r in one.values()]
            d["gap"] = None if None in far else round(sum(far), 4)
    sel = files(run, "selection")
    picked = tail_row(sel[-1][1]) if sel else {}
    first = min([d["d"] for d in days] + [today])
    wins = windows(today, first, now)
    for w in wins.values():
        w["markets"] = window_markets(pnl, w["days"], fills, w["start"], w["end"])
        add_split(w["markets"], pnl, at_close, w["days"], fills, settled, mids)
        w["curve"] = curve(pnl, w["days"])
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
    return {"generated": round(now), "today": today, "first": first, "names": names, "families": FAMILIES,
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
