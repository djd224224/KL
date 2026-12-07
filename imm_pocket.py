#!/usr/bin/env python3
"""IMM Pocket: the IMM dashboard's top section and families table, small
enough to publish to claude.ai and read on a phone.

Reads the model the 10-minute build embeds in imm_dashboard.html (const D)
and adds it up exactly as the page does (aggregate / addM / derive /
baseline in imm_dashboard_template.html): per window, the hero, the tiles,
the cumulative curve and one row per family; as the dashboard's header box,
the whole account (account()); the dashboard's Cash section, per window
(cash()); and its Dark markets section (dark()). Writes imm_pocket.json and
imm_pocket.html (imm_pocket_template.html with the data embedded) beside the
dashboard.

The page is published to claude.ai as "IMM Pocket"
(https://claude.ai/artifact/4qqWauCV23mEMCUT1g8Lj9). It refreshes on request
only: the imm-pocket skill (~/.claude/skills/imm-pocket) runs this script,
then ArtifactData sets the page's database document pocket/latest from
imm_pocket.json. The page shows whichever build is newer, that one or the
one embedded at publish. imm_pocket_publish.py republishes the page itself
(template changes, or a session without ArtifactData).

    python imm_pocket.py [--dash path\\imm_dashboard.html] [--out dir] [--template path] [--summary]
"""
import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:                               # pragma: no cover
    ET = timezone(timedelta(hours=-4))

HERE = os.path.dirname(os.path.abspath(__file__))
DASH_DIR = os.path.join(HERE, "run-logs", "incentive-mm", "dashboard")
DASH = os.path.join(DASH_DIR, "imm_dashboard.html")
TEMPLATE = os.path.join(HERE, "imm_pocket_template.html")
WINS = ["today", "yesterday", "24h", "7d"]
SUM_KEYS = ["rew", "pnl", "real", "du", "fills", "cts", "usd", "mk", "mk_n", "mk_cts", "rest",
            "cr", "cs", "fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts", "mt", "mt_cts"]
CURVE_MAX = 144
# Top events per family (Jack 2026-10-12: "when I click into a family, I
# should be able to see the top events contributing"): the TOP_EVENTS
# biggest by |net| in the window, the rest summed in one row so the list ties
# to the family row.
TOP_EVENTS = 8
# Event titles: the dashboard's cache (events with a live program) first,
# then this file's own cache, filled from Kalshi's public GET /events/{ticker}
# at most TITLE_FETCH_BUDGET per build ("" = looked up, no title).
DASH_TITLES = os.path.join(DASH_DIR, "cache", "event_titles.json")
TITLE_CACHE = os.path.join(DASH_DIR, "cache", "pocket_event_titles.json")
TITLE_FETCH_BUDGET = 60
KALSHI_PUBLIC = "https://api.elections.kalshi.com/trade-api/v2"
# The Cash section (Jack 2026-11-28: "Make sure IMM pocket has cash section
# too"), summed here as the dashboard's page sums D.cash (imm_cash.build) in
# cashModel / renderCash / renderCashTable / renderTied, so the page carries a
# few KB per window instead of the dashboard's ~430 KB of 10-minute cells.
CASH_KINDS = ["buy", "sell", "settle", "reward", "transfer", "collateral"]   # the page's CF order
CASH_LINE_MAX = 160          # cash-line points per window (gap markers always kept)
CASH_SRC_TOP = 12            # sources listed per window, the rest summed in one row
CASH_TIED_TOP = 10           # events under "where the cash is tied up", biggest first
# Dark markets (P3 of the hand-intervention study, 2026-12-03: "every dark
# market says why"): the dashboard's D.dark (imm_why.dark_list), compacted.
DARK_GROUPS = 10             # reasons listed: every one that needs a decision, then the biggest by design
DARK_TOP = 3                 # markets under each reason, the bot's biggest estimate first


def num(v):
    return v if isinstance(v, (int, float)) and v == v and abs(v) != float("inf") else 0.0


def load_model(path):
    with open(path, encoding="utf-8") as f:
        s = f.read()
    i = s.index("const D = ") + len("const D = ")
    model, _ = json.JSONDecoder().raw_decode(s, i)
    return model


def blank():
    d = dict.fromkeys(SUM_KEYS, 0.0)
    d.update(nset=0, pset=0.0, nq=0, pnl7=0.0, q2=0, q1=0, held=0, restNow=0.0, estNow=0.0,
             u=0.0, risk=0.0, npos=0, wc=0.0)
    return d


def add_market(acc, m, wkey):
    w = (m.get("w") or {}).get(wkey)
    if w:
        for k in SUM_KEYS:
            acc[k] += num(w.get(k))
        if w.get("settled"):
            acc["nset"] += 1
            acc["pset"] += num(w.get("pnl"))
        if num(w.get("rest")) > 0:
            acc["nq"] += 1
    w7 = (m.get("w") or {}).get("7d")
    if w7:
        acc["pnl7"] += num(w7.get("pnl"))
    c = m.get("cur")
    if c:
        if c.get("q") == 2:
            acc["q2"] += 1
        elif c.get("q") == 1:
            acc["q1"] += 1
        acc["restNow"] += num(c.get("usd"))
        acc["estNow"] += num(c.get("est_day"))
    if m.get("sel") and (not c or not c.get("q")) and (m.get("guard") or m.get("halt")):
        acc["held"] += 1
    if m.get("pos"):
        acc["u"] += num(m.get("u"))
        acc["risk"] += num(m.get("risk"))
        acc["npos"] += 1


def eod_iso(D, wkey):
    """The page shows yesterday's book columns at that day's close."""
    if wkey != "yesterday":
        return None
    s = D["windows"]["yesterday"]["start"]
    for iso, d in D["days"].items():
        if abs(d["s"] - s) < 2:
            return iso
    return None


def fam_daily(D):
    ir, ip = D["day_fields"].index("rew"), D["day_fields"].index("pnl")
    out = {}
    for iso in sorted(D["days"]):
        d = D["days"][iso]
        f = defaultdict(float)
        for t, row in (d.get("m") or {}).items():
            m = D["markets"].get(t)
            if m:
                f[m["fam"]] += num(row[ir]) + num(row[ip])
        out[iso] = {"ok": bool(d.get("ok")), "s": d["s"], "e": d["e"], "f": f}
    return out


def typical(FD, fam, start):
    """Mean net per complete ET day over the 7 days that ended before `start`
    (the page's Typical day, 7-day figure); None under 3 days."""
    vals = []
    for iso in sorted(FD, reverse=True):
        b = FD[iso]
        if not b["ok"] or b["e"] > start + 1 or b["e"] - b["s"] < 22 * 3600:
            continue
        vals.append(sum(v for f, v in b["f"].items() if fam is None or f == fam))
        if len(vals) == 7:
            break
    return round(sum(vals) / len(vals), 2) if len(vals) >= 3 else None


def r2(d):
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in d.items()}


def thin(points, n=CURVE_MAX):
    if len(points) <= n:
        return points
    step = (len(points) - 1) / (n - 1)
    return [points[round(i * step)] for i in range(n)]


def top_events(evs, quoting):
    """(rows, rest) for one family in one window: the TOP_EVENTS events with
    the biggest |net|, each {e, rew, pnl, net, fills, q}, and the remainder
    summed as {n, rew, pnl, net, fills} (None when nothing is left over)."""
    live = [(e, a) for e, a in evs.items()
            if abs(a["rew"]) >= 0.005 or abs(a["pnl"]) >= 0.005 or a["fills"]]
    live.sort(key=lambda x: (-abs(x[1]["rew"] + x[1]["pnl"]), -x[1]["rew"]))
    rows = [r2({"e": e, "rew": a["rew"], "pnl": a["pnl"], "net": a["rew"] + a["pnl"],
                "fills": int(a["fills"]), "q": quoting.get(e, 0)}) for e, a in live[:TOP_EVENTS]]
    left = live[TOP_EVENTS:]
    rest = None
    if left:
        rew = sum(a["rew"] for _e, a in left)
        pnl = sum(a["pnl"] for _e, a in left)
        rest = r2({"n": len(left), "rew": rew, "pnl": pnl, "net": rew + pnl,
                   "fills": int(sum(a["fills"] for _e, a in left))})
    return rows, rest


def load_json_file(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def kalshi_title(e):
    """Kalshi's title for a dashboard event key: GET /events/{e}; on a 404 the
    parent event (a key like KXBRPRES2MOV-26OCT25-FBOL is one market's
    ticker), then the series (series-level keys like KXBTCVSGOLD). '' when
    none exists; raises on anything but a 404 (rate limit, network)."""
    paths = [f"/events/{e}"]
    if e.count("-") >= 2:
        paths.append(f"/events/{e.rsplit('-', 1)[0]}")
    paths.append(f"/series/{e.split('-')[0]}")
    for p in paths:
        try:
            with urllib.request.urlopen(KALSHI_PUBLIC + p, timeout=5) as r:
                d = json.load(r) or {}
        except urllib.error.HTTPError as err:
            if err.code == 404:
                continue
            raise
        t = str((d.get("event") or d.get("series") or {}).get("title") or "").strip()
        if t:
            return t
    return ""


def event_titles(evs, fetch=True):
    """{event: title} for `evs`: the dashboard's title cache, this file's own
    cache, then Kalshi's public endpoints for up to TITLE_FETCH_BUDGET misses
    (a rate-limited or failed read stops the fetching; the page shows the
    ticker instead)."""
    dash = load_json_file(DASH_TITLES, {})
    cache = load_json_file(TITLE_CACHE, {})
    out, miss = {}, []
    for e in sorted(evs):
        t = dash.get(e) or cache.get(e)
        if t:
            out[e] = t
        elif e not in cache:
            miss.append(e)
    fetched = 0
    if fetch:
        for e in miss[:TITLE_FETCH_BUDGET]:
            try:
                cache[e] = kalshi_title(e)
            except Exception:
                break
            fetched += 1
            if cache[e]:
                out[e] = cache[e]
    if fetched:
        try:
            os.makedirs(os.path.dirname(TITLE_CACHE), exist_ok=True)
            with open(TITLE_CACHE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(cache, f)
            os.replace(TITLE_CACHE + ".tmp", TITLE_CACHE)
        except OSError:
            pass
    return out


def account(D):
    """The account box, as the dashboard's header shows it (Jack 2026-10-29:
    "Make sure IMM pocket refresh also has the account box"): from the
    build's live account read (D.acct, the portfolio email's own numbers),
    the account value and its move since the newest 7am snapshot, split by
    bot; with no live read, the last 7am email's day. None without either
    (a build from before 2026-10-30)."""
    a = D.get("acct") or {}
    s, live = a.get("live"), True
    if not s:
        em = a.get("email") or []
        s, live = (em[-1] if em else None), False
    if not s or s.get("value") is None:
        return None
    return {"live": live, "at": a.get("at") if live else s.get("until"),
            "since": s.get("since"), "until": s.get("until"), "value": s.get("value"),
            "app": s.get("app"), "profit": s.get("profit"), "day": s.get("day"),
            "bots": {b[0]: round(num(b[1]), 2) for b in s.get("bots") or []},
            "resid": s.get("resid"), "err": a.get("err")}


def account_line(ac):
    """The account for the refresh reply: value, then the move since 7am by bot."""
    if not ac:
        return None
    since = ("" if not ac.get("since") else
             datetime.fromtimestamp(ac["since"], ET).strftime(" since %a %I:%M %p").replace(" 0", " "))
    bots = ac.get("bots") or {}
    out = f"account ${num(ac['value']):,.0f}"
    if ac.get("day") is not None:
        out += (f", {_usd(num(ac['day']))}{since}" + (" (the 7am email's day)" if not ac["live"] else "")
                + ": " + ", ".join(f"{b.lower() if b != 'IMM' else b} {_usd(num(bots.get(b)))}"
                                   for b in ("Crypto", "Weather", "Other", "IMM") if b in bots))
    return out


def _thin_line(points, n=CASH_LINE_MAX):
    """thin() for the cash line: keeps every gap marker (cash None, a day not
    replayed yet) and the last point, so the line still breaks and ends where
    the dashboard's does."""
    if len(points) <= n:
        return points
    step = (len(points) - 1) / (n - 1)
    keep = {round(i * step) for i in range(n)} | {i for i, p in enumerate(points) if p[1] is None}
    keep.add(len(points) - 1)
    return [points[i] for i in sorted(keep)]


def _r(v):
    return None if v is None else round(num(v), 2)


def cash(D):
    """The dashboard's Cash section per window (its cashModel): the main
    account's cash at the window's start (c0) and end (c1), what moved it by
    kind (tot, in CASH_KINDS order) and by source (src, biggest |net| first,
    the rest in src_rest), hour bins (6 h over a window past 26 h) with the
    cash at each bin's end and its in/out by kind, the cash line (thinned) and
    the 7am readings; then, whatever the window, where the cash is tied up
    now (D.cash.tied) and the cash by shard. A live window runs to the newest
    account read, as on the dashboard. None when the build has no cash data."""
    C = D.get("cash")
    if not C or not C.get("path"):
        return None
    gen = D["generated"]
    kidx = {k: i for i, k in enumerate(C.get("k") or [])}
    order = [kidx.get(k) for k in CASH_KINDS]
    nk = len(kidx)
    b = num(C.get("b")) or 600
    src, grp = C.get("src") or [], C.get("grp") or []

    def ordered(v):
        return [round(v[i], 2) if i is not None else 0.0 for i in order]

    out = {"kinds": CASH_KINDS, "wins": {}, "live_from": C.get("live_from"), "until": C.get("until"),
           "shards": {k: _r(v) for k, v in (C.get("shards") or {}).items()},
           "shards_at": C.get("shards_at"), "tied": None}
    for wkey in WINS:
        w = D["windows"].get(wkey)
        if not w:
            continue
        live = w["end"] >= gen - 1
        s = w["start"]
        e = max(w["end"], num(C.get("until"))) if live else w["end"]
        span = max(e - s, 600)
        binw = 3600 if span <= 26 * 3600 else 6 * 3600
        nb = max(1, math.ceil(span / binw))
        bins = [{"t0": s + i * binw, "t1": min(s + (i + 1) * binw, e), "k": [0.0] * nk, "cash": None}
                for i in range(nb)]
        rows, tot = {}, [0.0] * nk
        for c in C.get("cells") or []:
            ts = c[0] * b
            if ts < s or ts >= e:
                continue
            r = rows.get(c[1])
            if r is None:
                r = rows[c[1]] = {"name": src[c[1]], "grp": grp[c[1]], "v": [0.0] * nk, "net": 0.0}
            r["v"][c[2]] += c[3]
            r["net"] += c[3]
            tot[c[2]] += c[3]
            bins[min(nb - 1, int((ts - s) // binw))]["k"][c[2]] += c[3]
        # the line: the value at the window's start, then every point inside it
        c0, pts = None, []
        for p in C["path"]:
            if p[0] <= s:
                c0 = p[1]
                continue
            if p[0] > e:
                break
            pts.append(p)
        if c0 is not None:
            pts.insert(0, [s, c0])
        c1 = next((p[1] for p in reversed(pts) if p[1] is not None), None)
        # cash at each bin's end (the last point at or before it)
        pi, last = 0, c0
        for bn in bins:
            while pi < len(pts) and pts[pi][0] <= bn["t1"]:
                if pts[pi][1] is not None:
                    last = pts[pi][1]
                pi += 1
            bn["cash"] = last
        srcs = sorted(rows.values(), key=lambda r: -abs(r["net"]))
        top, rest = srcs[:CASH_SRC_TOP], srcs[CASH_SRC_TOP:]
        out["wins"][wkey] = {
            "s": s, "e": e, "bin": binw, "live": live, "c0": _r(c0), "c1": _r(c1),
            "gaps": sum(1 for p in pts if p[1] is None), "tot": ordered(tot),
            "bins": [[int(bn["t0"]), int(bn["t1"]), _r(bn["cash"])] + ordered(bn["k"]) for bn in bins],
            "line": [[int(p[0]), _r(p[1])] for p in _thin_line(pts)],
            "reads": [[int(r[0]), _r(r[1])] for r in (C.get("reads") or [])
                      if s <= r[0] <= e and len(r) > 2 and r[2] == "7am"],
            "src": [[r["name"], r["grp"], round(r["net"], 2)] + ordered(r["v"]) for r in top],
            "src_rest": ([len(rest), round(sum(r["net"] for r in rest), 2)]
                         + ordered([sum(r["v"][i] for r in rest) for i in range(nk)])) if rest else None,
        }
    T = C.get("tied")
    if T:
        evs = sorted(T.get("ev") or [], key=lambda r: -num(r[7]))[:CASH_TIED_TOP]
        out["tied"] = {"at": T.get("at"), "tied": _r(T.get("tied")), "freed": _r(T.get("freed")),
                       "cost": _r(T.get("cost")), "n_ev": T.get("n_ev"), "n_mk": T.get("n_mk"),
                       "ev": [{"ev": r[0], "title": r[1] or "", "src": r[2], "grp": r[3], "n": r[5],
                               "tied": _r(r[7]), "freed": _r(r[8]), "val": _r(r[9]), "paid": _r(r[10])}
                              for r in evs]}
    return out


def _epoch(iso):
    """An ISO time (Z, an offset, or none = UTC) as epoch seconds, else None:
    the page reads epoch seconds only (a phone browser may refuse six-digit
    fractions)."""
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


def dark(D):
    """The dashboard's Dark markets section (D.dark: imm_why.dark_list, built
    with the dashboard), for the phone: the counts, then each reason that
    binds -- every one that needs a decision, then the biggest by design,
    DARK_GROUPS in all, the rest summed in `more` [reasons, markets, $/day] --
    with its fix, its market count and $/day by the bot's own estimate, and
    its DARK_TOP biggest markets [ticker, $/day, why]. Whatever the window.
    {"err"} when the build tried and failed; None when it has no section."""
    K = D.get("dark")
    if not K:
        return {"err": str(D["dark_err"])} if D.get("dark_err") else None
    groups = sorted(K.get("by_reason") or [],
                    key=lambda g: (bool(g.get("deliberate")), -num(g.get("est_per_day"))))
    need = sum(1 for g in groups if not g.get("deliberate"))
    keep, rest = groups[:max(DARK_GROUPS, need)], groups[max(DARK_GROUPS, need):]
    n_look = K.get("n_look")
    if n_look is None:                    # a build from before imm_why counted it: its kept markets
        n_look = sum(1 for g in groups if not g.get("deliberate")
                     for m in g.get("markets") or [] if num(m.get("est_per_day")) >= 1)
    return {"at": _epoch(K.get("at")), "snap": _epoch(K.get("snapshot")),
            "cycle": _epoch(K.get("cycle_newest")), "minutes": K.get("minutes"),
            "n_screened": K.get("n_screened") or 0, "n_dark": K.get("n_dark") or 0,
            "n_look": n_look, "look_usd": K.get("look_usd") or 1.0,
            "groups": [{"code": g.get("code"), "label": g.get("label") or g.get("code"),
                        "fix": g.get("fix") or "", "deliberate": bool(g.get("deliberate")),
                        "n": g.get("n") or 0, "est": _r(g.get("est_per_day")),
                        "pool": _r(g.get("pool_per_day")),
                        "top": [[m.get("ticker"), _r(m.get("est_per_day")), m.get("why") or ""]
                                for m in (g.get("markets") or [])[:DARK_TOP]]}
                       for g in keep],
            "more": ([len(rest), sum(g.get("n") or 0 for g in rest),
                      round(sum(num(g.get("est_per_day")) for g in rest), 2)] if rest else None)}


def dark_line(dk):
    """The dark markets for the refresh summary: how many rest nothing, how
    many are worth a look, then each reason that needs a decision."""
    if not dk:
        return None
    if dk.get("err"):
        return f"dark markets n/a ({dk['err']})"
    out = (f"dark: {dk['n_dark']:,} of the {dk['n_screened']:,} markets screened rest nothing for "
           f"{num(dk.get('minutes')):.0f}+ min; {dk['n_look']:,} worth a look")
    need = [g for g in dk.get("groups") or [] if not g["deliberate"]]
    if need:
        out += "; needs a look: " + ", ".join(
            f"{g['label']} {g['n']:,} (${num(g['est']):,.2f}/day; {g['fix']})" for g in need)
    return out


CASH_LBL = {"buy": "bought", "sell": "sold", "settle": "settled", "reward": "reward credits",
            "transfer": "deposits & transfers", "collateral": "collateral"}


def cash_line(cs, wkey="today"):
    """The cash for the refresh reply: cash now and its move over the window
    by kind, the two sources that moved it most, then the cash tied up now."""
    if not cs:
        return None
    w = (cs.get("wins") or {}).get(wkey)
    if not w or w.get("c1") is None:
        out = "cash n/a (no cash reading covers the window)"
    else:
        out = f"cash ${num(w['c1']):,.0f}" + (" now" if w.get("live") else " at the window's end")
        if w.get("c0") is not None:
            out += f", {_usd(num(w['c1']) - num(w['c0']))} over the window (from ${num(w['c0']):,.0f})"
        parts = [f"{CASH_LBL[k]} {_usd(v)}" for k, v in zip(cs.get("kinds") or CASH_KINDS, w.get("tot") or [])
                 if abs(v) >= 0.5]
        if parts:
            out += ": " + ", ".join(parts)
        top = [r for r in (w.get("src") or []) if abs(r[2]) >= 0.5][:2]
        if top:
            out += "; most: " + ", ".join(f"{r[0]} {_usd(r[2])}" for r in top)
    t = cs.get("tied")
    if t and t.get("tied") is not None:
        out += (f"; tied up ${num(t['tied']):,.0f} in {t.get('n_ev') or 0:,} events "
                f"(freed at the touch now ${num(t.get('freed')):,.0f})")
    return out


def build(D, fetch_titles=True):
    gen = D["generated"]
    FD = fam_daily(D)
    w7 = D["windows"].get("7d") or {}
    days7 = max((w7.get("end", gen) - w7.get("start", gen - 7 * 86400)) / 86400, 1)
    events_now = D.get("events") or {}

    # event -> quoting now (any market resting a quote); markets quoting per event
    ev_q = defaultdict(bool)
    ev_nq = defaultdict(int)
    for m in D["markets"].values():
        if (m.get("cur") or {}).get("q"):
            ev_q[m["ev"]] = True
            ev_nq[m["ev"]] += 1
    shown = set()

    out = {"generated": gen, "generated_et": D.get("generated_et"), "windows": {}, "curves": {}}
    for wkey in WINS:
        w = D["windows"].get(wkey)
        if not w:
            continue
        fams, tot = {}, blank()
        fam_ev = defaultdict(dict)        # family -> event -> window sums
        for m in D["markets"].values():
            f = fams.setdefault(m["fam"], blank())
            add_market(f, m, wkey)
            add_market(tot, m, wkey)
            mw = (m.get("w") or {}).get(wkey)
            if mw:
                a = fam_ev[m["fam"]].setdefault(m["ev"], {"rew": 0.0, "pnl": 0.0, "fills": 0.0})
                a["rew"] += num(mw.get("rew"))
                a["pnl"] += num(mw.get("pnl"))
                a["fills"] += num(mw.get("fills"))
        iso = eod_iso(D, wkey)
        wc_src = (D["days"].get(iso) or {}).get("wc") or {} if iso else None
        seen = set()
        for m in D["markets"].values():
            if m["ev"] in seen:
                continue
            seen.add(m["ev"])
            wc = wc_src.get(m["ev"]) if wc_src is not None else (events_now.get(m["ev"]) or {}).get("wc")
            if wc:
                fams[m["fam"]]["wc"] += num(wc[0])
                tot["wc"] += num(wc[0])
        qev = defaultdict(int)
        for ev, q in ev_q.items():
            if q:
                qev[(events_now.get(ev) or {}).get("fam")] += 1
        rows = []
        for name, f in fams.items():
            nf = f["pnl"] - f["cr"] - f["cs"]
            if not (abs(f["rew"]) >= 0.005 or abs(f["pnl"]) >= 0.005 or f["fills"] or f["q1"] + f["q2"]
                    or f["npos"] or abs(f["wc"]) >= 0.005):
                continue
            ev_rows, ev_rest = top_events(fam_ev.get(name, {}), ev_nq)
            shown.update(r["e"] for r in ev_rows)
            rows.append(dict(r2({
                "name": name, "rew": f["rew"], "pnl": f["pnl"], "net": f["rew"] + f["pnl"], "nf": nf,
                "cr": f["cr"], "cs": f["cs"], "fills": int(f["fills"]), "cts": f["cts"],
                "mk": f["mk"], "mk_cts": f["mk_cts"], "fe": f["fe"], "fe_cts": f["fe_cts"],
                "mt": f["mt"], "mt_cts": f["mt_cts"], "cov": (f["rew"] / -nf) if nf < -0.005 else None,
                "wc": f["wc"], "nset": f["nset"], "pset": f["pset"],
                "q": f["q1"] + f["q2"], "held": f["held"], "qev": qev.get(name, 0),
                "est": f["estNow"], "exp": f["estNow"] + f["pnl7"] / days7, "npos": f["npos"], "u": f["u"],
                "typ": typical(FD, name, w["start"]),
            }), ev=ev_rows, ev_rest=ev_rest))
        rows.sort(key=lambda r: r["net"])
        span_days = max((w["end"] - w["start"]) / 86400, 1 / 24)
        t = r2({k: tot[k] for k in SUM_KEYS + ["nset", "pset", "q2", "q1", "held", "restNow", "estNow",
                                               "u", "risk", "npos", "wc"]})
        t["net"] = round(tot["rew"] + tot["pnl"], 2)
        t["qev"] = sum(1 for q in ev_q.values() if q)
        t["yield_c"] = round(tot["rew"] / tot["rest"] / span_days * 100, 2) if tot["rest"] > 0 else None
        t["typ"] = typical(FD, None, w["start"])
        out["windows"][wkey] = {"desc": w.get("desc"), "label": w.get("label"), "start": w["start"],
                                "end": w["end"], "pnl_na": bool(w.get("pnl_na")), "tot": t, "fams": rows}
        pts = (D.get("curves") or {}).get(wkey) or []
        out["curves"][wkey] = [[int(p[0]), round(num(p[1]), 2), round(num(p[2]), 2)] for p in thin(pts)]

    # book now (the same for every window)
    halts = D.get("halts") or {}
    out["book_wc"] = round(sum(num(e["wc"][0]) for e in events_now.values() if e.get("wc")), 2)
    out["halts"] = {"side": len(halts.get("side") or []), "event": len(halts.get("event") or []),
                    "depth": len(halts.get("depth") or []), "guards": len(halts.get("guards") or []),
                    "risk_guards": sum(1 for g in (halts.get("guards") or []) if g.get("risk"))}
    out["history"] = [{"d": h["d"], "rew": h.get("rew"), "pnl": h.get("pnl")} for h in (D.get("history") or [])[-14:]]
    p = D.get("proj") or {}
    out["proj"] = {"rest": p.get("rest"), "na": p.get("na")}
    # at this time yesterday (the Today hero's comparison line)
    cy = (D.get("curves") or {}).get("yesterday") or []
    tw, yw = D["windows"].get("today"), D["windows"].get("yesterday")
    if cy and tw and yw:
        target = yw["start"] + (gen - tw["start"])
        best = None
        for q in cy:
            if q[0] <= target + 1:
                best = q
        if best:
            out["ystd"] = {"rew": round(num(best[1]), 2), "pnl": round(num(best[2]), 2)}
    out["cash"] = cash(D)
    out["dark"] = dark(D)
    # the tied-up events' titles come from the same caches (the dashboard's tied
    # list carries a title only for events it has one for)
    tied_ev = [r["ev"] for r in ((out["cash"] or {}).get("tied") or {}).get("ev") or [] if not r["title"]]
    out["titles"] = event_titles(shown | set(tied_ev), fetch=fetch_titles)
    out["acct"] = account(D)
    return out


def _usd(v):
    return f"{'-' if v < 0 else '+'}${abs(v):,.0f}"


def explain(data, wkey="today", n=3):
    """What moved the window, for the refresh reply (Jack 2026-10-22: "When
    I ask for refresh, always give me an explanation of the days
    performance"): the day against a typical full day and against yesterday
    at this time, its split, then the families that moved it most either way,
    each with its split and its biggest event."""
    w = (data.get("windows") or {}).get(wkey)
    if not w:
        return []
    t, titles = w["tot"], data.get("titles") or {}
    carry = t["cr"] + t["cs"]
    head = f"net {_usd(t['net'])}"
    if t.get("typ") is not None:
        head += f" vs a typical full day {_usd(t['typ'])} (7-day mean)"
    ys = data.get("ystd") if wkey == "today" else None
    if ys:
        head += (f"; yesterday at this time {_usd(ys['rew'] + ys['pnl'])} (rewards "
                 f"${ys['rew']:,.0f}, trading {_usd(ys['pnl'])})")
    out = [head]
    if not w.get("pnl_na"):
        out.append(f"rewards ${t['rew']:,.0f}, trading {_usd(t['pnl'])} = new fills "
                   f"{_usd(t['pnl'] - carry)} + carry {_usd(carry)} (marks {_usd(t['cr'])}, "
                   f"settled {_usd(t['cs'])}); {int(t['fills'])} fills")

    def fam(r):
        s = (f"{r['name']} {_usd(r['net'])} (rewards ${r['rew']:,.0f}, new fills {_usd(r['nf'])}, "
             f"carry {_usd(r['cr'] + r['cs'])}, {r['fills']} fills)")
        ev = max(r.get("ev") or [], key=lambda e: abs(e["net"]), default=None)
        if ev and abs(ev["net"]) >= 1:
            s += f"; biggest event {titles.get(ev['e']) or ev['e']} {_usd(ev['net'])}"
        return s
    fams = w.get("fams") or []
    out += ["drag: " + fam(r) for r in sorted(fams, key=lambda r: r["net"])[:n] if r["net"] <= -1]
    out += ["lift: " + fam(r) for r in sorted(fams, key=lambda r: -r["net"])[:n] if r["net"] >= 1]
    return out


def render(data, template_path):
    with open(template_path, encoding="utf-8") as f:
        tpl = f.read()
    blob = json.dumps(data, separators=(",", ":"))
    blob = blob.replace("</", "<\\/").replace("<!--", "<\\!--")
    return tpl.replace("/*__POCKET_DATA__*/null", blob)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dash", default=DASH)
    ap.add_argument("--out", default=DASH_DIR)
    ap.add_argument("--template", default=TEMPLATE, help="page template the data is embedded in")
    ap.add_argument("--summary", action="store_true", help="print each window's totals")
    ap.add_argument("--no-fetch", action="store_true",
                    help="no Kalshi reads for missing event titles (cached titles only)")
    a = ap.parse_args(argv)
    data = build(load_model(a.dash), fetch_titles=not a.no_fetch)
    os.makedirs(a.out, exist_ok=True)
    jp = os.path.join(a.out, "imm_pocket.json")
    with open(jp + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(jp + ".tmp", jp)
    hp = os.path.join(a.out, "imm_pocket.html")
    page = render(data, a.template)
    with open(hp + ".tmp", "w", encoding="utf-8") as f:
        f.write(page)
    os.replace(hp + ".tmp", hp)
    msg = f"wrote {jp} ({os.path.getsize(jp) / 1e3:.1f} KB), {hp} ({len(page) / 1e3:.1f} KB)"
    print(msg)
    if a.summary:
        print(f"build {data.get('generated_et')}")
        print(f"  {account_line(data.get('acct')) or 'account n/a (no account read in this build)'}")
        print(f"  {cash_line(data.get('cash')) or 'cash n/a (no cash data in this build)'}")
        print(f"  {dark_line(data.get('dark')) or 'dark markets n/a (not in this build)'}")
        for k, w in data["windows"].items():
            t = w["tot"]
            # trading = the window's new fills + the inventory carried into it
            # (marks on positions held from before it, and their settlements):
            # the split every refresh reply gives (Jack 2026-10-22: "IMM pocket
            # refresh had carry vs new fills, but that's gone ... Fix it")
            carry = t["cr"] + t["cs"]
            split = ("  (trading n/a)" if w.get("pnl_na") else
                     f"  = new fills {t['pnl'] - carry:+.2f} + carry {carry:+.2f}"
                     f" (marks {t['cr']:+.2f}, settled {t['cs']:+.2f})")
            print(f"  {k:<9} net {t['net']:+10.2f}  rewards {t['rew']:10.2f}  trading {t['pnl']:+10.2f}"
                  f"{split}  fills {int(t['fills'])}  families {len(w['fams'])}")
        print("explain today (the refresh reply explains the day from these):")
        for line in explain(data, "today"):
            print(f"  {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
