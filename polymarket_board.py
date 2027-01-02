"""The reward markets the Polymarket bot does not quote, the new ones and the coming ones, for
its dashboard (Jack 2026-12-30: "Make sure Polymarket dashboard has a section that shows
unquoted markets, new markets, upcoming markets").

`child` is one pass, in a process of its own (`polymarket_fair.py board`, started by
polymarket_fair.FairBook). Each time the bot reads the reward list it leaves the rows outside
sport in board_in.json; the child asks what the markets are, reads part of their books and
writes board.json. `page` lays that over the bot's live status for pm_dashboard.py.

The dollars are a model: the pay of SIZE a side at the touch of Polymarket's own book, with no
outside price and before any loss on fills. They rank markets to look into. They are not a
reason to quote one. Without a price from outside a kind is quoted where Kalshi's bot would
(polymarket_own.py); OUT has the rule that keeps each of the others out.

board_<ET day>.jsonl keeps the books that would pay, and those of company numbers all of them:
what such quotes would have lost is measured on it later. Nothing deletes these files.
"""
from __future__ import annotations

import json
import os
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import polymarket_fair as pf
import polymarket_match as mm

ET = ZoneInfo("America/New_York")
SIZE = 50.0
BOOKS = 500                 # books one pass reads; the rest keep their last answer
MAX_SPREAD = 0.10           # wider books pay next to nothing at the touch: not read
PAYS = 0.10                 # $ a day under which the bot leaves a market too (min_period_income)
FIRST = "kpic-"             # read at every pass: what quotes there would have lost is measured on their books
SEEN_DAYS = 60              # a market without rewards this long is new again when they return
NEW_DAYS = 7
ENDS_DAYS = 3
ROWS = 100
GONE = ("INSTRUMENT_STATE_CLOSED", "INSTRUMENT_STATE_EXPIRED", "INSTRUMENT_STATE_TERMINATED")

KINDS = {
    "tac": "Awards", "skistc": "Ski snowfall", "aimrc": "AI rankings", "aimsclmad": "AI model scores", "aimc": "AI releases",
    "cpc": "Bitcoin", "cpceth": "Ether", "cpcsol": "Solana", "cpcxrp": "XRP", "cpagsp": "Metals, oil and gas, up or down",
    "cpausp": "Metals, oil and gas, up or down", "cpngf": "Metals, oil and gas, up or down",
    "cpwtif": "Metals, oil and gas, up or down", "aaagaspc": "Gas and diesel prices", "tc": "Daily temperature",
    "windcli": "Daily wind", "raincli": "Daily rain", "snowcli": "Daily snow", "stsc": "Ship traffic", "pvwc": "State primaries and winners",
    "enwc": "Elections", "ewc": "Elections", "usgubewc": "Elections", "ussewc": "Elections", "usmayewc": "Elections",
    "mlaec": "Elections", "paccc": "Elections", "cranc": "Presidential runs", "apdc": "Out of a job", "opdc": "Out of a job",
    "kpic": "Company numbers", "ccrc": "Charts", "ccpc": "Charts", "spotrc": "Charts", "rotc": "Rotten Tomatoes",
    "rdc": "Central banks", "cbpac": "Central banks", "rvcus": "Central banks", "rvcusd": "Central banks", "cpic": "Economic data",
    "nfpc": "Economic data", "urc": "Economic data", "unrtc": "Economic data", "gdpc": "Economic data", "hpizlw": "Home prices",
    "tenyc": "Treasury yields", "twoyc": "Treasury yields", "fivyc": "Treasury yields", "thryc": "Treasury yields"}
CATEGORIES = {"CUL": "Culture, other", "CLI": "Climate, other", "CRY": "Crypto, other", "MAC": "Economy, other", "POL": "Politics, other",
              "TECH": "Tech, other", "FIN": "Companies, other", "GEO": "World, other", "SCI": "Science"}
# Kalshi's bot leaves the same kinds alone, for the same reasons. Where it quotes part of a kind
# (polymarket_own._KALSHI) this is the rule for the rest
_FAST = "its price moves by the second"
_ONE = "one person, company or office decides it, and knows first"
OUT = {"kpic": "guidance, spending, launches and private companies: off, as on Kalshi", "aaagaspc": "gas and diesel: off, as on Kalshi",
       **dict.fromkeys(("aimrc", "aimsclmad"), "AI rankings: off, as on Kalshi"),
       **dict.fromkeys(("pic", "bpchc"), "impeachment: off, as on Kalshi"),
       **dict.fromkeys(("cpc", "cpceth", "cpcsol", "cpcxrp", "cpagsp", "cpausp", "cpngf", "cpwtif", "pnwpc"), _FAST),
       **dict.fromkeys(("apdc", "opdc", "aimc", "prdc", "iarc", "nphc", "nocc", "pandc", "usgcc", "ipcc", "ccdoc", "alrdc",
                        "sbhscd", "sbhacd", "sbacd", "fcrcjb", "phc", "patc", "pintc", "tpoyc"), _ONE),
       "tc": "no price source for that city", "windcli": "no price source for that airport",
       "raincli": "not a day's rain", "snowcli": "not a day's snow at an airport we model"}


def listed(p: dict) -> bool:
    """A reward program row outside sport whose market still trades. Games and the hourly coin
    markets that are over have no category."""
    cat = (p.get("category") or "").upper()
    return bool(cat and p.get("marketSlug")) and cat != "SPR" and p.get("instrumentState") not in GONE


def kind(slug: str, cat: str = "") -> str:
    return KINDS.get(slug.split("-")[0]) or CATEGORIES.get(cat, "Other")


# ---------------------------------------------------------------------------
# The child process
# ---------------------------------------------------------------------------

def later(row: dict, now: datetime) -> Optional[Tuple[Optional[datetime], str, str, float]]:
    """(start, program, period, pool) of the row's first reward period that has not begun."""
    import polymarket_imm as pm
    event, out = pm.parse_ts(row.get("eventStartTime")), []
    for tp in row.get("timePeriods") or []:
        if tp.get("programType") != "liquidityProgram" or tp.get("status") not in ("active", "pending"):
            continue
        win = pm.period_window(tp.get("period") or "", tp, event, now)
        starts = [t for t in (pm.parse_ts(tp.get("start")), win and win[0]) if t and t > now]
        if starts or tp["status"] == "pending":
            out.append((max(starts, default=None), tp.get("programId") or "", tp.get("period") or "",
                        float(tp.get("rewardPool") or 0)))
    return min(out, key=lambda x: (x[0] is None, x[0] or now)) if out else None


def last_end(rows: List[dict]) -> Optional[datetime]:
    """When a market's last listed program ends; None when one of them has no end."""
    import polymarket_imm as pm
    ends = [pm.parse_ts(tp.get("end")) for r in rows for tp in r.get("timePeriods") or []
            if tp.get("programType") == "liquidityProgram"]
    return max(ends) if ends and all(ends) else None


def model(cand, m: dict, md: dict, cfg) -> Tuple[float, float, list]:
    """($ a day, worst-case $, the quotes) of SIZE a side at the touch, on this book."""
    import polymarket_imm as pm
    tick = pm.to_pips(m.get("tick") or 0.01)
    bids, offers = pm.parse_book(md)
    quotes = pm.build_quotes(bids, offers, tick, float(m.get("min_qty") or 1), ((0, SIZE),),
                             max(cand.slices, key=lambda s: s.rate_s).target, 0.0, cfg, band=cfg.band_for(cand.slug))
    if not quotes or md.get("state") not in (None, "MARKET_STATE_OPEN"):
        return 0.0, 0.0, []
    own = [{q.price: q.size for q in quotes if q.side == side} for side in ("bid", "ask")]
    est = sum(s.pool / s.group_n * pm.estimate_share(bids, offers, *own, s.target, s.df, tick, s.max_spread).mean
              for s in cand.slices)
    return round(est, 3), round(pm.reserve_dollars(quotes), 2), quotes


def reasons(root: str, bot: Dict[str, str]) -> Callable[[str, str], str]:
    """(slug, question) -> why nothing is quoted there: the bot's own word on a market it
    covers ("" = it has a fair), a kind that was decided on, then what the matcher made of the
    question."""
    said = pf.read_json(os.path.join(root, "pairs.json"))
    looked = set(said.get("looked") or ())
    found = {(r.get("question"), r.get("date") or ""): r.get("why") or "" for r in said.get("rows") or []}

    def why(slug: str, question: str) -> str:
        if pf.covers(slug):
            return bot.get(slug, "")
        out = OUT.get(slug.split("-")[0])
        if out:
            return out
        got = found.get((question, str(mm.slug_date(slug) or "")))
        if got is None:
            return "no match on Kalshi" if slug in looked else "not looked at yet"
        if got.startswith("category "):
            return f"Kalshi files it under {got[9:]}: not quoted"
        return got or "Kalshi does not list this one"
    return why


def child(root: str, client=None) -> str:
    """One pass: board_in.json into board.json. A list or a book that cannot be read because
    the exchange is down leaves the last file as it was."""
    import polymarket_imm as pm
    from polymarket_us_client import PolymarketUSClient, PolymarketUSError
    client = client or PolymarketUSClient()
    now = datetime.now(timezone.utc)
    ts, path, seen_path = now.timestamp(), os.path.join(root, "board.json"), os.path.join(root, "board_seen.json")
    job, old, seen = pf.read_json(os.path.join(root, "board_in.json")), pf.read_json(path), pf.read_json(seen_path)
    if not job.get("rows"):
        raise RuntimeError("board_in.json has no reward markets: nothing written")
    pf.load_pairs(root)
    quoted, was, why = set(job.get("quoted") or ()), old.get("markets") or {}, reasons(root, job.get("why") or {})
    rows: Dict[str, List[dict]] = {}
    for r in job["rows"] + client.incentives(statuses=("pending",), keep=listed):
        rows.setdefault(r["marketSlug"], []).append(r)
    info = mm.read_markets(client, sorted(rows))

    def question(slug: str) -> str:
        return (info.get(slug) or {}).get("question") or pm.event_key(slug)
    cfg = pm.Config.fair_test()
    cfg.fair_gate, cfg.pos_cap, cfg.daily_exclude_categories = False, 1e9, ()
    cfg.periods, cfg.categories, cfg.include_programs, cfg.exclude_programs = (
        ("daily_event", "daily", "early", "day_of", "live"), (), "", "")
    paying = pm.build_universe([r for rs in rows.values() for r in rs], cfg, now, question)

    def worth(slug: str) -> bool:
        m = info.get(slug) or {}
        bid, ask = m.get("bid"), m.get("ask")
        lo, hi = cfg.band_for(slug)
        return bool(bid and ask) and ask - bid <= MAX_SPREAD + 1e-9 and lo <= (bid + ask) / 2 <= hi
    read = {s: {k: was[s].get(k) for k in ("est", "usd", "at")} for s in paying if s in was}
    want = sorted((s for s in paying if s not in quoted and worth(s)),
                  key=lambda s: (not s.startswith(FIRST), (read.get(s) or {}).get("at") or 0.0, s))
    kept, bad = [], 0
    for slug in want[:BOOKS]:
        try:
            md = client.book(slug)
        except PolymarketUSError as e:
            if e.status in (0, 503):             # down, or no line: the next pass tries again
                raise
            bad += 1
            continue
        est, usd, quotes = model(paying[slug], info[slug], md, cfg)
        read[slug] = {"est": est, "usd": usd, "at": round(time.time())}
        if est >= PAYS or slug.startswith(FIRST):
            bids, offers = pm.parse_book(md)
            traded, last = pm.book_stats(md)
            kept.append({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "slug": slug,
                         "bids": [[p / pm.PIPS, q] for p, q in bids[:3]], "asks": [[p / pm.PIPS, q] for p, q in offers[:3]],
                         "ours": [[q.side, q.price / pm.PIPS, q.size] for q in quotes], "est": est, "traded": traded,
                         "last": last / pm.PIPS if last else None})
    for slug in paying:
        if slug not in quoted and not worth(slug):
            read[slug] = {"est": 0.0, "usd": 0.0, "at": round(ts)}
    fresh = not seen                             # the first pass ever goes by when Polymarket listed them
    for slug in rows:
        first = pm.parse_ts((info.get(slug) or {}).get("since")) if fresh else None
        seen[slug] = [seen[slug][0] if slug in seen else round(first.timestamp() if first else ts), round(ts)]
    pf.write_json(seen_path, {s: v for s, v in seen.items() if ts - v[1] < SEEN_DAYS * 86400}, small=True)
    coming = {s: x for s, x in ((s, min(filter(None, (later(r, now) for r in rs)), key=lambda x: (x[0] is None, x[0] or now),
                                        default=None)) for s, rs in rows.items()) if x}
    n = Counter((x[1], x[2], question(s)) for s, x in coming.items())
    markets, upcoming = {}, {}
    for slug, rs in rows.items():
        q, cat = question(slug), (rs[0].get("category") or "").upper()
        if slug in paying:
            end = last_end(rs)
            markets[slug] = {"q": q, "cat": cat, "since": seen[slug][0], "ends": end and round(end.timestamp()),
                             "pool": round(sum(s.pool / s.group_n for s in paying[slug].slices), 3),
                             **read.get(slug, {}), "why": why(slug, q)}
        if slug in coming:
            start, program, period, pool = coming[slug]
            upcoming[slug] = {"q": q, "cat": cat, "starts": start and round(start.timestamp()), "period": period,
                              "pool": round(pool / n[program, period, q], 3), "why": why(slug, q)}
    pf.write_json(path, {"generated_at": now.isoformat(timespec="seconds"), "sports": job.get("sports") or 0,
                         "markets": markets, "upcoming": upcoming}, small=True)
    with open(os.path.join(root, f"board_{now.astimezone(ET):%Y-%m-%d}.jsonl"), "a", encoding="utf-8") as f:
        f.writelines(json.dumps(r, separators=(",", ":")) + "\n" for r in kept)
    return (f"{len(markets)} paying markets outside sport, {len(info)} of {len(rows)} read, {min(len(want), BOOKS) - bad} of "
            f"{len(want)} books worth a look, {len(kept)} kept; {len(upcoming)} with a period to come")


# ---------------------------------------------------------------------------
# The page's part
# ---------------------------------------------------------------------------

# the reasons that say "no price", not "a rule keeps it out": what a person can do something about
LOOK = ("no match", "Kalshi does not list", "Kalshi has it for another date", "too few tight books", "no price source", "not a day's")
RULED = ("Charts",)      # kinds with no rule in the code that Jack has said no to (2027-01-01, of published figures: "no chart")


def wants_a_look(why: str, kind_name: str) -> bool:
    """Is this a paying market to tell Jack about when it is new? (polymarket_watch, polymarket_daily)"""
    return why.startswith(LOOK) and kind_name not in RULED


def _top(whys: Counter) -> str:
    return max(whys, key=whys.get) if whys else ""


def page(root: str, st: dict, picked: dict, now: float) -> dict:
    """board.json by event, over what the bot quotes now (`st` = status.json) and what its last
    ranking left out (`picked` = a selection row). {} before the first pass."""
    board = pf.read_json(os.path.join(root, "board.json"))
    if not board:
        return {}
    live = {m["slug"]: m.get("est_day") or 0.0 for m in st.get("markets") or []}
    full = {r["slug"]: r.get("why") for r in picked.get("skipped") or []}
    markets, upcoming = board.get("markets") or {}, board.get("upcoming") or {}

    def why(slug: str, m: dict) -> str:
        if slug in full:
            return "limit:" + str(full[slug])           # the page puts the limit's name to it
        source = pf.covers(slug)
        if source and not m["why"]:
            return f"we have a price, but no quote worth {PAYS * 100:.0f}c a day fits it"
        return {"ski": "snowfall model: ", "noaa": "forecast model: ", "yield": "yield model: "}.get(source, "") + m["why"] or "no match on Kalshi"
    events: Dict[Tuple[str, str], dict] = {}
    for slug, m in markets.items():
        k = kind(slug, m["cat"])
        e = events.setdefault((k, m["q"]), {"q": m["q"], "kind": k, "n": 0, "on": 0, "unread": 0, "pool": 0.0, "est": 0.0, "usd": 0.0,
                                            "live": 0.0, "new": 0, "since": 0, "ends": m["ends"], "whys": Counter()})
        e["n"] += 1
        e["pool"] += m["pool"]
        e["since"] = max(e["since"], m["since"])
        e["new"] += now - m["since"] < NEW_DAYS * 86400
        e["ends"] = max(e["ends"], m["ends"]) if e["ends"] and m["ends"] else None
        if slug in live:
            e["on"] += 1
            e["live"] += live[slug]
            continue
        est = m.get("est")
        e["unread"] += est is None
        if (est or 0.0) >= PAYS:
            e["est"] += est
            e["usd"] += m.get("usd") or 0.0
        e["whys"][why(slug, m)] += 1 + 1000 * (est or 0.0)      # the reason of the markets that would pay
    for e in events.values():
        e["why"] = _top(e.pop("whys"))
        e.update({k: round(e[k], 2) for k in ("pool", "est", "usd", "live")})
    out = sorted((e for e in events.values() if e["on"] < e["n"]), key=lambda e: (-e["est"], -e["pool"]))
    kinds: Dict[str, dict] = {}
    for e in out:
        g = kinds.setdefault(e["kind"], {"kind": e["kind"], "events": 0, "n": 0, "pool": 0.0, "est": 0.0, "usd": 0.0, "whys": Counter()})
        g["events"] += 1
        g["n"] += e["n"] - e["on"]
        for k in ("pool", "est", "usd"):
            g[k] = round(g[k] + e[k], 2)
        g["whys"][e["why"]] += 1 + 1000 * e["est"]
    for g in kinds.values():
        g["why"] = _top(g.pop("whys"))
    coming: Dict[tuple, dict] = {}
    for slug, m in upcoming.items():
        k = kind(slug, m["cat"])
        u = coming.setdefault((m["starts"], k), {"kind": k, "starts": m["starts"], "qs": set(), "n": 0, "pool": 0.0, "now": 0,
                                                 "priced": 0, "whys": Counter()})
        u["qs"].add(m["q"])
        u["n"] += 1
        u["pool"] += m["pool"]
        u["now"] += slug in markets
        u["priced"] += bool(pf.covers(slug))
        u["whys"][why(slug, m)] += 1
    for u in coming.values():
        qs = sorted(u.pop("qs"))
        u.update(q=qs[0], events=len(qs), pool=round(u["pool"], 2), why=_top(u.pop("whys")))
    ends: Dict[tuple, dict] = {}
    for e in events.values():
        if e["ends"] and e["ends"] - now < ENDS_DAYS * 86400:
            g = ends.setdefault((e["ends"], e["kind"]), {"ends": e["ends"], "kind": e["kind"], "events": 0, "n": 0, "on": 0, "pool": 0.0, "live": 0.0})
            g["events"] += 1
            for k in ("n", "on", "pool", "live"):
                g[k] = round(g[k] + e[k], 2)
    new = sorted((e for e in events.values() if e["new"]), key=lambda e: (-e["since"], -e["pool"]))
    soon = sorted(coming.values(), key=lambda u: (u["starts"] is None, u["starts"] or 0, -u["pool"]))
    return {"at": _epoch(board.get("generated_at")), "sports": board.get("sports") or 0, "size": SIZE,
            "markets": len(markets), "events": len(events), "quoted": sum(s in live for s in markets),
            "unquoted": {"rows": out[:ROWS], "events": len(out), "n": sum(e["n"] - e["on"] for e in out),
                         "est": round(sum(e["est"] for e in out), 2), "unread": sum(e["unread"] for e in out)},
            "kinds": sorted(kinds.values(), key=lambda g: -g["est"]), "new": new[:ROWS], "nnew": len(new),
            "upcoming": soon[:ROWS], "nupcoming": len(soon), "ends": sorted(ends.values(), key=lambda g: (g["ends"], -g["live"], -g["pool"]))}


def _epoch(iso) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(iso)).timestamp()
    except ValueError:
        return None
