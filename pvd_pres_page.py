#!/usr/bin/env python3
"""Every presidential market on ONE wave page (Jack 2026-12-29: "Combine the presidential market
waves onto 1 dashboard (primaries, states, general election, etc)").

The page of the wave that holds the presidential primaries (HOME_SERIES: w1111-elec2028, :8778)
also shows the presidential markets of every other wave (the state winners by person, the
district / popular-vote / third-party books) and the ones the bot quotes on its normal path
(margins, delegates, debates, who runs), with a table by group on top. imm_pvd_watch.py asks
this module which markets those are; it reads and scores them as it does its own.

A market that is not the page's own shows when it has a program running, earned or filled
since the go-live, or is held; the rest (ended, nothing ever made on it) would only be rows
of zeros.

The other waves keep their pages and histories: their sizing reads those. The home wave's
sizing reads this page by ticker, so more rows change nothing in it.

Off: create run-logs/pvd-scan/pres_page_off.txt and restart the page (its own wave only).

    python pvd_pres_page.py seed        # once, before the first combined read: what the other
                                        # markets had earned by then, into the page's folder
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
HOME_SERIES = "KXDPRESPRIMARY"          # the page whose wave holds this series is the combined one
OFF_FILE = os.path.join(HERE, "run-logs", "pvd-scan", "pres_page_off.txt")
SEED_NAME = "pres_seed.json"            # in the page's own folder
PROGRAM_SECS = 1800.0
NORMAL_KIND = "normal"
NORMAL_SRC = "bot's normal quoting"
OTHER = "Other in this wave"

# (label, series): a series belongs to the first group it matches in full
GROUPS = tuple((label, re.compile(rx)) for label, rx in (
    ("Democratic primaries", r"KXDPRESPRIMARY"),
    ("Republican primaries", r"KXRPRESPRIMARY"),
    ("States: winning party", r"KXPRESSTATE"),
    ("States: winning person", r"KXPRESSTATEPERSON"),
    ("General election", r"(KX)?(EC|POPVOTE)MOV[DR]?|KXPOPVOTE|KXNPVICSTATES|KXTPPRESPCT|KXTHIRDPARTYSTATEWIN"
                         r"|KXDARKHORSEPRES|KXPRES(DISTRICT|PARTY|PERSON|WINNER\w*)"),
    ("Nominations: delegates, debates, who runs",
     r"KX[DR]PRES\w+|KX(DEM|GOP)(DELMAJ|FIRSTWINNOM)|KXV?PRESNOM[DR]|KXPRES(RUN|DEBATE)\w*"
     r"|KX(DARKHORSE|FIRSTENDORSE)NOM[DR]"),
))
# named like the race and not about it: known, so the page does not list them as missing
NOT_THE_RACE = re.compile(r"KXPRES(STOCK|CRYPTO)BAN\w*")
LOOKS_LIKE_IT = re.compile(r"KXV?PRES\w*")

_progs: dict = {"at": 0.0, "markets": {}, "unknown": []}
_fills_seen: dict = {}                  # fills log -> ((size, mtime), {ticker: [last ts, signed contracts]})


def group_of(series: str):
    """The group's label for a series, or None when it is not about the presidential race."""
    return next((label for label, rx in GROUPS if rx.fullmatch(series)), None)


def is_home(wave_series) -> bool:
    return HOME_SERIES in wave_series and not os.path.exists(OFF_FILE)


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def _iso(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def programs(read, now: datetime) -> dict:
    """{ticker: [period start, end, pool $/day]} of the presidential markets with a liquidity
    program running, off Kalshi's /incentive_programs every PROGRAM_SECS (pool = the latest
    period's reward over its length, pvd_scan's rule). A read that fails keeps the last one."""
    if _progs["at"] and time.time() - _progs["at"] < PROGRAM_SECS:
        return _progs["markets"]
    per: dict = {}
    unknown: set = set()
    cursor = None
    try:
        for _ in range(40):
            r = read("/incentive_programs", {"limit": 1000, "status": "active", **({"cursor": cursor} if cursor else {})})
            batch = r.get("incentive_programs") or []
            for p in batch:
                t = p.get("market_ticker") or ""
                s = t.split("-")[0]
                a, b = _ts(p.get("start_date")), _ts(p.get("end_date"))
                if p.get("incentive_type") != "liquidity" or not a or not b or b <= now:
                    continue
                if group_of(s):
                    per.setdefault(t, []).append((a, b, float(p.get("period_reward") or 0) / 10000))
                elif LOOKS_LIKE_IT.fullmatch(s) and not NOT_THE_RACE.fullmatch(s):
                    unknown.add(s)
            cursor = r.get("next_cursor")
            if not cursor or not batch:
                break
    except Exception as e:  # noqa: BLE001 -- the page goes on with the last read
        print(f"presidential programs not read ({type(e).__name__}: {e})"[:200], flush=True)
        return _progs["markets"]
    out = {}
    for t, ps in per.items():
        end = max(b for _a, b, _u in ps)
        cur = [p for p in ps if p[1] == end]
        start = min(a for a, _b, _u in cur)
        days = max((end - start).total_seconds() / 86400.0, 1 / 24)
        out[t] = [_iso(start), _iso(end), round(sum(u for _a, _b, u in cur) / days, 4)]
    _progs.update(at=time.time(), markets=out, unknown=sorted(unknown))
    return out


def left_out() -> list:
    """The series on the last read that look presidential and are in no group (the page names them)."""
    return list(_progs["unknown"])


def traded(log_dir: str, start_ts: float) -> set:
    """The presidential tickers the bot has filled since start_ts, or still holds from before.
    Each daily log is read again only when it has changed."""
    last: dict = {}
    net: dict = {}
    for p in glob.glob(os.path.join(log_dir, "fills_*.jsonl")):
        try:
            st = os.stat(p)
            sig = (st.st_size, st.st_mtime)
            if (_fills_seen.get(p) or (None,))[0] != sig:
                got: dict = {}
                with open(p, encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            r = json.loads(line)
                            t = r["ticker"]
                            if not group_of(t.split("-")[0]):
                                continue
                            n = float(r.get("count") or 0)
                            g = got.setdefault(t, [0.0, 0.0])
                            g[0] = max(g[0], float(r.get("ts") or 0))
                            g[1] += n if r.get("our_book_side") == "bid" else -n
                        except (ValueError, TypeError, KeyError, AttributeError):
                            continue
                _fills_seen[p] = (sig, got)
        except OSError:
            continue
        for t, (ts, n) in _fills_seen[p][1].items():
            last[t] = max(last.get(t, 0.0), ts)
            net[t] = net.get(t, 0.0) + n
    return {t for t in last if last[t] >= start_ts or abs(net[t]) >= 1}


def read_seed(hist_dir: str) -> dict:
    """{ticker: [est $ since the go-live, period or None, est $ banked in it]} (see `seed`)."""
    try:
        with open(os.path.join(hist_dir, SEED_NAME), encoding="utf-8") as fh:
            return json.load(fh).get("est") or {}
    except (OSError, ValueError):
        return {}


def others(listed: dict, own: set, hist: dict, seed: dict, progs: dict, filled: set, now: datetime) -> dict:
    """{ticker: list entry} of the presidential markets that are not on the page's own wave.
    `listed`: the other waves' entries on the dead-book list, taken as they are. The rest are the
    bot's normal path: an entry of their own from the program (hist["progs"] keeps the last one
    seen, so a market stays on its period once that has ended)."""
    known = hist.setdefault("progs", {})
    known.update({t: p for t, p in progs.items() if t not in listed and t not in own})
    cum = hist.get("cum") or {}
    out = {}
    for t, e in listed.items():
        stop = _ts(e.get("stop"))
        if t not in own and ((stop and stop > now and not e.get("stopped_at")) or t in filled
                             or cum.get(t) or (seed.get(t) or [0])[0]):
            out[t] = e
    mine = {t for t in cum if group_of(t.split("-")[0])}
    for t in set(known) | filled | set(seed) | mine:
        if t in own or t in listed:
            continue
        start, end, pool = known.get(t) or (None, None, 0.0)
        ended = end is None or _ts(end) <= now          # a pool that is over pays nothing
        out[t] = {"event": t.rsplit("-", 1)[0], "period_start": start, "stop": end, "pool_day": 0.0 if ended else pool,
                  "kind": NORMAL_KIND, "src": NORMAL_SRC}
    return out


def apply_seed(hist: dict, tickers: set, seed: dict) -> None:
    """The first combined read starts each joined market at what it had earned by then. Sets,
    never adds: a read that failed half way seeds again."""
    cum, pcum = hist.setdefault("cum", {}), hist.setdefault("pcum", {})
    for t in tickers:
        est, period, banked = seed.get(t) or (0.0, None, 0.0)
        cum[t] = est
        pcum[t] = [period, banked]


def group_table(rows: dict) -> list:
    """The page's top table: one line a group, in GROUPS' order."""
    out = {label: None for label, _rx in GROUPS}
    out[OTHER] = None
    for r in rows.values():
        k = group_of(r["series"]) or OTHER
        g = out[k] = out[k] or {"group": k, "markets": 0, "listed": 0, "quoted": 0, "fills": 0, "day_trade": 0.0,
                                "day_est": 0.0, "est": 0.0, "trade": 0.0, "rate": 0.0, "held": 0.0}
        g["markets"] += 1
        g["listed"] += 1 if r["active"] else 0
        g["quoted"] += 1 if r["active"] and r["rest_ct"] else 0
        g["fills"] += r["n_fills"]
        g["held"] += r["pos_cost"]
        for f in ("day_trade", "day_est", "est", "trade", "rate"):
            g[f] += r[f]
    res = [g for g in out.values() if g]
    for g in res:
        g["day_net"], g["net"] = g["day_trade"] + g["day_est"], g["trade"] + g["est"]
        for k, v in g.items():
            g[k] = round(v, 2) if isinstance(v, float) else v
    return res


def shift_series(points: list, rows: list) -> None:
    """The charts' saved points hold the page's own wave only. The joined markets' level goes
    under all of them once, so the lines show no jump the day they joined; what those markets
    did before that day is not in the shape."""
    def tot(f, kind=None):
        return sum(r[f] for r in rows if kind is None or r["kind"] == kind)
    e, t = tot("est"), tot("trade")
    add = [e, t, e + t, tot("est", "dead"), tot("trade", "dead"), tot("est", "live"), tot("trade", "live")]
    for p in points:
        for i, v in enumerate(add[:len(p) - 1]):
            p[i + 1] = round(p[i + 1] + v, 2)


# ---------------------------------------------------------------- the seed

def _banked(days: dict, start: datetime) -> float:
    """What {day: [est $, first ts, last ts, ...]} says was earned from `start` on; the day it
    falls in counts by the share of its cycles' span after it."""
    tot, s = 0.0, start.timestamp()
    for v in days.values():
        a, b = float(v[1]), float(v[2])
        if b > s:
            tot += v[0] * (1.0 if a >= s or b <= a else (b - s) / (b - a))
    return tot


def build_seed(kl: str, home_dir: str, go_live: datetime, progs: dict) -> dict:
    """A wave's market: its own page's history. Any other: the bot's modelled rewards since the
    go-live's UTC day (reward_est_cache.json, one entry a cycle log)."""
    with open(os.path.join(home_dir, "history.json"), encoding="utf-8") as fh:
        own = set(json.load(fh).get("cum") or {})
    est: dict = {}
    waves: dict = {}
    for p in sorted(glob.glob(os.path.join(kl, "run-logs", "pvd-watch-w*", "history.json"))):
        with open(p, encoding="utf-8") as fh:
            h = json.load(fh)
        name = os.path.basename(os.path.dirname(p))
        for t, v in (h.get("cum") or {}).items():
            if v and t not in own and group_of(t.split("-")[0]):
                pk, pv = (h.get("pcum") or {}).get(t) or [None, 0.0]
                est[t] = [round(v, 4), pk, round(pv, 4)]
                waves[name] = round(waves.get(name, 0.0) + v, 2)
    with open(os.path.join(kl, "run-logs", "incentive-mm", "reward_est_cache.json"), encoding="utf-8") as fh:
        cache = json.load(fh)
    by: dict = {}
    for name, day in cache.items():
        d = name[len("cycle_log_"):-len(".csv")]
        if d >= go_live.strftime("%Y-%m-%d"):
            for t, v in (day.get("markets") or {}).items():
                if t not in own and t not in est and group_of(t.split("-")[0]) and v[0]:
                    by.setdefault(t, {})[d] = v
    for t, days in by.items():
        p = progs.get(t)
        est[t] = [round(sum(v[0] for v in days.values()), 4), p[0] if p else None,
                  round(_banked(days, _ts(p[0])), 4) if p else 0.0]
    return {"built": _iso(datetime.now(timezone.utc)), "cache_through": max(cache, default=None),
            "waves": waves, "normal": round(sum(est[t][0] for t in by), 2), "est": est}


def main() -> None:
    import kalshi_reads
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["seed"])
    ap.add_argument("--kl", default=HERE, help="the tree whose run-logs to read")
    ap.add_argument("--dir", default=None, help="the page's folder (default: the home wave's)")
    ap.add_argument("--dry", action="store_true", help="print, write nothing")
    a = ap.parse_args()
    with open(os.path.join(a.kl, "run-logs", "pvd-scan", "waves.json"), encoding="utf-8") as fh:
        name, w = next((n, w) for n, w in json.load(fh)["waves"].items() if HOME_SERIES in (w.get("series") or []))
    d = a.dir or os.path.join(a.kl, "run-logs", f"pvd-watch-{name}")
    s = build_seed(a.kl, d, _ts(w["go_live"]), programs(kalshi_reads.read, datetime.now(timezone.utc)))
    by: dict = {}
    for t, v in s["est"].items():
        g = by.setdefault(group_of(t.split("-")[0]), [0, 0.0, 0.0])
        g[0] += 1
        g[1] += v[0]
        g[2] += v[2]
    print(f"{name}: {len(s['est'])} markets; other waves {s['waves']}; normal path ${s['normal']:,.2f} "
          f"(through {s['cache_through']})")
    for g, (n, e, b) in by.items():
        print(f"  {g}: {n} markets, ${e:,.2f}, ${b:,.2f} of it this period")
    if not a.dry:
        p = os.path.join(d, SEED_NAME)
        with open(p + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(s, fh)
        os.replace(p + ".tmp", p)
        print(f"-> {p}")


if __name__ == "__main__":
    main()
