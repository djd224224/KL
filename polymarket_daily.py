#!/usr/bin/env python3
"""polymarket_daily.py -- one morning email on how the live Polymarket US bot did yesterday
(Jack 2026-12-29: "Build Daily email on Polymarket performance, similar to the kalshi daily
review (but can be much more simple)").

    python polymarket_daily.py                 # yesterday's ET day, once: a second run does nothing
    python polymarket_daily.py --day D --dry   # write the page, send nothing, remember nothing
    python polymarket_daily.py --day D --test  # send with [TEST] in the subject, remember nothing
    ... --no-claude                            # without the half that Claude writes

Task "KL polymarket daily email": 7:15am ET, then every 15 minutes until it has gone out (3
hours at most), so a mail or network failure is tried again. If the numbers cannot be built
the email says that instead.

Every number in the tables comes from the bot's own files, read the way the dashboard reads
them (pm_dashboard.py):
- rewards are MODELED until Polymarket lists what it paid, then paid; the email says which;
- trading P&L is marked to market and counts what is still held.
Why the day went as it did, and what to do about it, is polymarket_review.py (Jack 2026-12-31:
"Daily Polymarket review email should do the same"): one half by rule, one half written by a
Claude run that can only read. The email goes out without either when it fails, and says so.

One read of Polymarket's public list of reward programs finds the ones that are new, the ones
that end soon, and the ones the bot has no price for. Every day it also says which paying
markets are not quoted and why, which of them are new, and which programs are coming, from the
board the dashboard shows (Jack 2027-01-01: "Make sure Polymarket has same emails alerts that
kalshi does eg calls out new markets I'm not quoting and others"; the Kalshi review's missed
markets and the upcoming-wave notice). Off: an empty file daily_unquoted_off.txt in the test's
folder. The 2x goal's figures come from the
Kalshi review's own private files, never from here: this repo is public.
"""
import argparse
import html
import os
import re
import subprocess
import sys
import time
import traceback
from collections import Counter
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import pm_dashboard as pd
import polymarket_board as pb
import polymarket_fair as pf
import polymarket_imm as pm
import polymarket_imm_eval as pe
import polymarket_review as pr
import polymarket_us_client as px

HERE = os.path.dirname(os.path.abspath(__file__))
REVIEWS = os.path.join(HERE, "run-logs", "incentive-mm", "daily_review")
DAYS_SHOWN = 14
ROWS = 10                # fills, positions: the rest is on the page
LOST = 6                 # losing bets
FULL_DAY = 0.85          # of the day up and allowed to quote, as in the test's bar
PAGE_GAP_S = 0.8         # between pages of the reward list: its limit is 5 a second and the bot reads it too
STALE_S = 900.0
MATCH_LATE_S = 12 * 3600.0   # new events are looked for every 2 hours
ENDS_S = 3 * 86400.0
GOAL_DAYS = 5            # a review older than this no longer says where the firm stands
WORTH = 1.0              # $ a day below which an idea is not worth a line
# Jack said no, or the Kalshi side never quotes the like: company numbers, one person's job
SETTLED = ("kpic-", "apdc-")
FONT = "-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
INK, MUTED, LINE, GREEN, RED = "#1f2328", "#5f6368", "#e3e6ea", "#137333", "#c5221f"

Block = Tuple[str, object]       # ("h", text) | ("p", text) | ("li", [text]) | ("table", (heads, rows))


# ------------------------------------------------------------------ words

def money(x: Optional[float], sign: bool = False) -> str:
    if x is None:
        return "-"
    x = round(x, 2) + 0.0
    return ("-" if x < 0 else "+" if sign and x > 0 else "") + f"${abs(x):,.2f}"


def dollars(x: Optional[float]) -> str:
    return "-" if x is None else f"${x:,.0f}"


def many(n: float, what: str) -> str:
    return f"{n:g} {what}" + ("" if n == 1 else "s")


def day_name(day: str) -> str:
    d = datetime.strptime(day, "%Y-%m-%d")
    return f"{d:%a %b} {d.day}"


def clock(t: float) -> str:
    d = datetime.fromtimestamp(t, pd.ET)
    return f"{d.hour % 12 or 12}:{d:%M %p}"


# ------------------------------------------------------------------ reward programs

def daily_pools(programs: List[dict], cfg: pm.Config, now: datetime) -> Dict[str, dict]:
    """program -> $ a day, its markets, one of them, and how many the bot has a source for."""
    out: Dict[str, dict] = {}
    for slug, c in pm.build_universe(programs, cfg, now).items():
        if slug.startswith(SETTLED):
            continue
        for s in c.slices:
            r = out.setdefault(s.program_id, {"usd": 0.0, "n": 0, "covered": 0, "slug": slug})
            r["usd"] += s.pool / s.group_n
            r["n"] += 1
            r["covered"] += bool(pf.covers(slug))
    return out


def ends_soon(programs: List[dict], pace: Dict[str, float], now: float) -> List[Tuple[float, int, float]]:
    """[(when, markets, $ a day at the quotes resting now)] of the programs behind our quotes
    that end within three days."""
    at: Dict[float, List[float]] = {}
    for p in programs:
        slug = p.get("marketSlug")
        ends = [pd.epoch(t.get("end")) for t in p.get("timePeriods") or []
                if t.get("status") == "active" and t.get("period") in ("daily_event", "daily") and t.get("end")]
        ends = [e for e in ends if e and now < e <= now + ENDS_S]
        if ends and slug in pace:
            at.setdefault(min(ends), []).append(pace[slug])
    return [(t, len(v), sum(v)) for t, v in sorted(at.items())]


def program_name(pid: str) -> str:
    return re.sub(r"[_-]?20\d{6}(-\d+)?", "", pid).replace("_", " ").strip() or pid


# ------------------------------------------------------------------ the numbers

def goal(reviews: str, day: str) -> dict:
    """The 2x goal as the latest Kalshi review has it, {} without a recent one."""
    for n in range(GOAL_DAYS):
        g = (pf.read_json(os.path.join(reviews, pd.next_day(day, -n), "evidence.json")).get("northstar") or {}).get("goal") or {}
        if g.get("gap") and g.get("target"):
            return {"day": pd.next_day(day, -n), **g}
    return {}


def gather(root: str, day: str, now: float, programs: Optional[List[dict]], known: Optional[List[str]]) -> dict:
    """Everything the email says, from the live run's folder."""
    run, test = os.path.join(root, "live"), pf.read_json(os.path.join(root, "test.json"))
    matched = pf.load_pairs(os.path.join(run, "fair"))
    st = pf.read_json(os.path.join(run, "status.json"))
    paid = pf.read_json(os.path.join(run, "earnings.json")).get("days") or {}
    pnl = pd.read_pnl(run)
    days = [d for d in pd.read_days(run, st, pnl, paid) if d["d"] <= day]
    marks = {s: p["mark"] for s, p in (st.get("positions") or {}).items() if p.get("mark") is not None}
    for m in st.get("markets") or []:
        if m.get("bid") is not None and m.get("ask") is not None:
            marks.setdefault(m["slug"], (m["bid"] + m["ask"]) / 2)
    start, end = pd.day_start(day), pd.day_start(pd.next_day(day))
    every = pd.read_fills(run, marks, now)
    fills = [f for f in every if start <= f["t"] < end]
    sel = pd.files(run, "selection")
    info = pf.read_json(os.path.join(run, "markets.json"))
    names = {s: ": ".join(x for x in v[2:4] if x) for s, v in info.items()}
    names.update({m["slug"]: m["label"].replace(" | ", ": ") for m in st.get("markets") or [] if m.get("label")})
    closed = {r["day"]: r for _, p in pd.files(run, "daily") for r in pd.rows_of(p) if r.get("day")}
    scored = [closed[d] for d in sorted(closed) if (test.get("scored_from") or "") <= d <= day]
    cfg, at = pm.Config.fair_test(), datetime.fromtimestamp(now, timezone.utc)
    pools = daily_pools(programs, cfg, at) if programs else None
    pace = {m["slug"]: m.get("est_day") or 0.0 for m in st.get("markets") or []}
    return {"day": day, "now": now, "st": st, "days": days, "row": next((d for d in days if d["d"] == day), None),
            "markets": pd.window_markets(pnl, [day], fills, start, end), "fills": fills, "names": names, "paid": paid, "pnl": pnl, "every": every,
            "cats": {s: m.get("cat") or "" for s, m in (pf.read_json(os.path.join(run, "fair", "board.json")).get("markets") or {}).items()},
            "stops": [r for r in pd.rows_of(os.path.join(run, f"risk_{day}.jsonl"))],
            "events": new_events(matched, start, end), "matched_at": pd.epoch(matched.get("generated_at")),
            "watch": pf.read_json(os.path.join(run, "watch.json")).get("told") or [],
            "skipped": (pd.tail_row(sel[-1][1]) if sel else {}).get("skipped") or [],
            "bar": pe.fair_verdict(scored, test.get("pass") or {}, {d: sum(v.values()) for d, v in paid.items()}),
            "scored_from": test.get("scored_from"), "pools": pools, "known": known,
            "ending": ends_soon(programs or [], pace, now), "goal": goal(REVIEWS, day), "page": test.get("page"),
            "board": {} if os.path.exists(os.path.join(root, "daily_unquoted_off.txt")) else
            pb.page(os.path.join(run, "fair"), st, pd.tail_row(sel[-1][1]) if sel else {}, now)}


why_not = pr.why_words


def unquoted(f: dict) -> List[Block]:
    """The paying markets the bot does not quote, by type; the new ones; the programs coming."""
    b = f.get("board") or {}
    if not b.get("kinds"):
        return []
    u, out = b["unquoted"], []
    out += [("h", "Paying markets not quoted"),
            ("p", f"{many(u['n'], 'market')} with rewards, in {many(u['events'], 'event')}, are not quoted. At {b['size']:g} a side at the "
                  f"best price they model at {money(u['est'])} a day in all, with no outside price and before any loss on fills: "
                  "a figure to rank them by, not a reason to quote one."),
            ("table", (["Type", "Markets", "$ a day, all traders", "Modeled for us", "Why not, mostly"], [
                [g["kind"], f"{g['n']}", dollars(g["pool"]), money(g["est"]), why_not(g["why"])]
                for g in sorted(b["kinds"], key=lambda g: -g["pool"])[:ROWS]]))]
    if len(b["kinds"]) > ROWS:
        out.append(("p", f"The {ROWS} types with the most rewards of {len(b['kinds'])}; the rest is on the page."))
    start = pd.day_start(f["day"])
    new = sorted((e for e in b.get("new") or [] if e["since"] >= start and e["on"] < e["n"]), key=lambda e: -e["pool"])
    look = [e for e in new if pb.wants_a_look(e["why"], e["kind"])]
    rest = Counter(e["why"] for e in new if e not in look)
    if look:
        out += [("p", f"New since {day_name(f['day'])}, not quoted, and without a price the bot trusts, {many(len(look), 'event')}:"),
                ("table", (["New", "Type", "Markets", "$ a day, all traders", "Why not"], [
                    [e["q"], e["kind"], f"{e['n'] - e['on']}", dollars(e["pool"]), why_not(e["why"])] for e in look[:ROWS]]))]
    if rest:
        out.append(("p", f"{'The other' if look else 'The'} {many(sum(rest.values()), 'new event')} not quoted {'are' if sum(rest.values()) != 1 else 'is'} "
                         "out by a rule: " + "; ".join(f"{why_not(w)} ({n})" for w, n in rest.most_common(4))
                         + (f"; and {len(rest) - 4} more reasons" if len(rest) > 4 else "") + "."))
    soon = sorted(b.get("upcoming") or [], key=lambda x: -x["pool"])[:LOST]
    if soon:
        out += [("p", "Programs that have not started yet:"),
                ("table", (["Starts (ET)", "Type", "Events", "Markets", "$ a day, all traders", "The bot"], [
                    ["-" if not x["starts"] else f"{day_name(datetime.fromtimestamp(x['starts'], pd.ET).strftime('%Y-%m-%d'))}, {clock(x['starts'])}",
                     x["kind"], f"{x['events']}", f"{x['n']}", dollars(x["pool"]),
                     "has a price for all" if x["priced"] == x["n"] else f"has a price for {x['priced']}: {why_not(x['why'])}"] for x in soon]))]
    return out


def new_events(matched: dict, start: float, end: float) -> dict:
    """The events the bot added by itself (polymarket_match): {"on": how many now, "added" and
    "dropped" between start and end: [(question, markets, Kalshi's event or why)]}."""
    by: Dict[str, List[dict]] = {}
    for p in (matched.get("pairs") or {}).values():
        by.setdefault(p["event"], []).append(p)
    added, dropped, on = [], [], 0
    for event, ps in by.items():
        live = [p for p in ps if not p.get("off")]
        on += bool(live)
        fresh = [p for p in live if start <= p["since"] < end]
        gone = [p for p in ps if p.get("off") and start <= p["off_at"] < end]
        if fresh:
            added.append((fresh[0]["question"], len(fresh), event))
        if gone and not live:
            dropped.append((gone[0]["question"], len(gone), gone[0]["off"]))
    return {"on": on, "added": sorted(added, key=lambda r: (-r[1], r[0])), "dropped": sorted(dropped)}


# ------------------------------------------------------------------ the email

def earned(d: dict) -> Tuple[float, str]:
    """A day's rewards, and whether that is what was paid or what the model says."""
    return (d["paid"], "paid") if d.get("paid") is not None else (d["rew"], "modeled")


def net(d: dict) -> float:
    return earned(d)[0] + (d["pnl"] or 0.0)


def trouble(f: dict) -> List[str]:
    """What went wrong, or is wrong now. Empty on a good day."""
    st, row, now, out = f["st"], f["row"], f["now"], []
    # Polymarket's Thursday maintenance is 6-8am ET: the bot is up, with nothing to look at
    seen = pd.epoch(st.get("updated_at")) if st.get("closed") else pd.last_pass(st)
    if seen is None or now - seen > STALE_S:
        out.append("The bot is not running" + (f": its last look at the market was {day_name(datetime.fromtimestamp(seen, pd.ET).strftime('%Y-%m-%d'))}, "
                                               f"{clock(seen)}." if seen else "."))
    if st.get("halt_file"):
        out.append("The bot is turned off (HALT file).")
    if (st.get("halted_until") or 0) > now:
        out.append("The daily loss stop is on right now.")
    if row and row["halted"]:
        out.append("The daily loss stop was hit: quoting stopped until midnight.")
    for key in sorted({r["key"][7:] for r in f["stops"] if str(r.get("key")).startswith("family:")}):
        out.append(f"{pd.FAMILIES.get(key, key)} hit its own loss limit and was out for the rest of the day.")
    if row and row["up"] is not None and row["up"] < FULL_DAY and row is not f["days"][0]:
        out.append(f"It could quote only {row['up']:.0%} of the day.")
    for name, n in sorted((st.get("trouble") or {}).items()):
        out.append(f"Since its last start: {name}, {n} times.")
    switched = ((st.get("fairs") or {}).get("new_events") or {}).get("off")
    if switched:
        out.append("New events are switched off (new_events_off.txt).")
    elif f["matched_at"] and now - f["matched_at"] > MATCH_LATE_S:
        out.append(f"The search for new events last finished {(now - f['matched_at']) / 3600:.0f} hours ago.")
    if f["watch"]:
        out.append("The 5-minute check still has open: " + ", ".join(f["watch"]) + ".")
    return out


def ideas(f: dict) -> List[str]:
    """What would add dollars, by rule: limits that keep markets out, pools that are new or
    unpriced, programs about to end, and the test's own bar."""
    out, by, n = [], Counter(), Counter()
    for r in f["skipped"]:
        by[r["why"]] += r["est_day"]
        n[r["why"]] += 1
    for why, usd in by.most_common(2):
        if usd >= WORTH:
            out.append(f"The {pr.limit_name(why)} keeps {many(n[why], 'market')} out: up to {money(usd)} a day modeled.")
    for t, k, usd in f["ending"]:
        if usd >= WORTH:
            day = datetime.fromtimestamp(t, pd.ET)
            out.append(f"Programs that end {day_name(day.strftime('%Y-%m-%d'))}, {clock(t)} ET, unless renewed, pay for "
                       f"{many(k, 'market')} we quote: {money(usd)} a day modeled.")
    if f["pools"] is None:
        out.append("Polymarket's list of reward programs could not be read, so new and ending ones are not checked today.")
    elif f["known"] is not None:
        fresh = sorted(((p, r) for p, r in f["pools"].items() if p not in f["known"]), key=lambda x: -x[1]["usd"])
        for p, r in fresh[:5]:
            out.append(f"New reward program: {program_name(p)}, {dollars(r['usd'])} a day over {many(r['n'], 'market')} (e.g. {r['slug']}). "
                       + ("The bot has a price source for it." if r["covered"] else "The bot has no price for it yet."))
    if f["bar"][0] == "PASS":
        out.append("The test has met its whole bar. More size is the next question.")
    return out


def blocks(f: dict, k: Optional[dict] = None, wrote: Optional[dict] = None, silent: str = "") -> List[Block]:
    """`k` = polymarket_review.look(f), `wrote` what Claude made of it, `silent` why there is none."""
    st, row, names, wrote = f["st"], f["row"], f["names"], wrote or {}
    out: List[Block] = []
    bad = trouble(f)
    if bad:
        out += [("h", "Look at this"), ("li", bad)]
    if row is None:
        out.append(("p", f"The bot left no numbers for {day_name(f['day'])}."))
    else:
        rew, how = earned(row)
        total = sum(net(d) for d in f["days"])
        out.append(("p", f"Rewards {money(rew)} ({how}{'' if how == 'paid' else ', not paid yet'}), trading {money(row['pnl'], True)} on "
                         f"{many(row['fills'], 'fill')}. Since the start, {day_name(f['days'][0]['d'])}: {money(total, True)} net."))
    credited = [d for d in f["days"] if d["paid"] is not None]
    if credited:
        got, said = sum(d["paid"] for d in credited), sum(d["rew"] for d in credited)
        out.append(("p", f"Polymarket has paid {money(got)} for {many(len(credited), 'day')} where the model said {money(said)}"
                         + (f": {got / said:.0%}." if said else ".")))
    else:
        out.append(("p", "Polymarket has not listed any payment for this run yet, so every reward here is the model's."))
    g, full = f["goal"], [d for d in f["days"][-7:] if (d["up"] or 0) >= FULL_DAY]
    if g:
        avg = sum(map(net, full)) / len(full) if full else None
        pace = f"nets {money(avg)} a day over its last {'full day' if len(full) == 1 else f'{len(full)} full days'}" if full else \
            f"has no full day yet; its quotes now model at {money(st.get('est_rate_day'))} a day"
        share = (avg if full else st.get("est_rate_day") or 0.0) / g["gap"]
        out.append(("p", f"2x goal: the Kalshi review of {day_name(g['day'])} has the firm at {dollars(g['rate'])} a day against {dollars(g['target'])}, "
                         f"{dollars(g['gap'])} short. Polymarket {pace}, {share:.0%} of that gap."))
    happened = wrote.get("happened") or (pr.told(k) if k else [])
    if happened:
        out += [("h", "What happened"), ("li", happened)]
    if k and k["lost"]:
        out.append(("table", (["Market", "P&L", "Its rewards", "Why"], [
            [b["name"], money(b["pnl"], True), money(b["rewards_that_day"]), b["cause"]] for b in k["lost"][:LOST]])))
    todo = pr.lines(wrote)
    ruled = (pr.advice(k) if k and not wrote else []) + ideas(f)        # it was given those, to use or to drop
    out.append(("h", "Suggestions, toward 2x"))
    if todo:
        out += [("li", todo), ("p", "Written by Claude from the day's numbers, not tested yet. Name one by its number to have it tested and built.")]
    elif silent:
        out.append(("p", f"None from Claude today: {silent}."))
    if ruled:
        out += ([("p", "By rule, from the bot's numbers:")] if todo or silent else []) + [("li", ruled)]
    elif not todo:
        out.append(("p", "Nothing new: no limit keeps a paying market out, and no reward program is new or about to end."))
    if row:
        fam: Dict[str, List[float]] = {}
        for slug, m in f["markets"].items():
            r = fam.setdefault(pb.kind(slug, f["cats"].get(slug, "")), [0.0, 0.0, 0])
            for i, v in enumerate((m["rew"], m["pnl"], m["fills"])):
                r[i] += v
        if fam:
            out += [("h", "By type of market"), ("table", (["Type", "Modeled", "Trading", "Net", "Fills"], [
                [name, money(v[0]), money(v[1], True), money(v[0] + v[1], True), f"{v[2]}"]
                for name, v in sorted(fam.items(), key=lambda x: -x[1][0] - x[1][1])]))]
    if f["fills"]:
        out += [("h", "Fills"), ("table", (["Time (ET)", "Market", "", "Price", "Now", "P&L"], [
            [clock(x["t"]), names.get(x["slug"]) or x["slug"], f"{'bought' if x['side'] == 'bid' else 'sold'} {x['qty']:g}",
             f"{x['px'] * 100:g}c", "-" if x["now"] is None else f"{(x['px'] + x['now'] * (1 if x['side'] == 'bid' else -1)) * 100:.3g}c",
             money(None if x["now"] is None else x["now"] * x["qty"], True)] for x in f["fills"][::-1][:ROWS]]))]
        if len(f["fills"]) > ROWS:
            out.append(("p", f"The last {ROWS} of {len(f['fills'])}; the rest is on the page."))
    held = []
    for slug, p in (st.get("positions") or {}).items():
        if p.get("pos"):
            mark = p["avg"] if p.get("mark") is None else p["mark"]
            held.append((abs(p["pos"]) * (mark if p["pos"] > 0 else 1 - mark), slug, p, mark))
    use, lim, acct = st.get("use") or {}, st.get("limits") or {}, st.get("account") or {}
    quoted = {o["slug"] for o in st.get("orders") or []}
    if st:
        out += [("h", "Now"), ("p", f"{many(len(quoted), 'market')} quoted with {many(len(st.get('orders') or []), 'order')}, modeled at "
                 f"{money(st.get('est_rate_day'))} a day. {dollars(use.get('budget'))} held and resting of a {dollars(lim.get('budget'))} cap, "
                 f"{dollars(sum(h[0] for h in held))} of it held; {dollars(acct.get('buying_power'))} free to trade. "
                 f"Today so far: trading {money(st.get('day_pnl'), True)}; "
                 + (f"the stop is at {dollars(lim.get('daily_loss'))} lost." if lim.get("daily_loss") else "no daily loss stop is set."))]
        buf = st.get("buffers") or {}
        if buf.get("sides"):
            out.append(("p", f"Buffers at 1c and 99c bring {many(buf['sides'], 'side')} of {many(len(buf['markets']), 'market')} to the size that "
                             f"pays: {dollars(buf['usd'])} of a {dollars(buf['max_usd'])} cap, {money(buf['est_today'])} of today's modeled rewards."))
    if held:
        out.append(("table", (["Held", "Contracts", "Paid", "Now", "Open P&L", "Can lose"], [
            [names.get(s) or p.get("title") or s, f"{p['pos']:g}", f"{p['avg'] * 100:.3g}c", f"{m * 100:.3g}c",
             money(p["pos"] * (m - p["avg"]), True), dollars(risk)] for risk, s, p, m in sorted(held, key=lambda h: -h[0])[:ROWS]])))
        if len(held) > ROWS:
            out.append(("p", f"The {ROWS} biggest of {len(held)}."))
    ev = f["events"]
    if ev["added"] or ev["dropped"]:
        out += [("h", "New events"), ("p", f"The bot added {many(len(ev['added']), 'event')} by itself and dropped {len(ev['dropped'])}. "
                                           f"It has {ev['on']} in all, each priced from the same question on Kalshi.")]
        if ev["added"]:
            out.append(("table", (["Added", "Markets", "Priced from"], [[q, f"{n}", e] for q, n, e in ev["added"][:ROWS]])))
        if len(ev["added"]) > ROWS:
            out.append(("p", f"The {ROWS} with the most markets of {len(ev['added'])}."))
        if ev["dropped"]:
            out.append(("li", [f"Dropped: {q}, {many(n, 'market')}: {why}." for q, n, why in ev["dropped"][:ROWS]]))
    out += unquoted(f)
    if f["pools"] and (f["known"] is None or datetime.fromtimestamp(f["now"], pd.ET).weekday() == 0):
        blind = sorted(((p, r) for p, r in f["pools"].items() if not r["covered"]), key=lambda x: -x[1]["usd"])[:ROWS]
        out += [("p", "The biggest daily reward pools the bot has no price for (listed on Mondays):"),
                ("table", (["Program", "$ a day, all traders", "Markets", "For example"],
                           [[program_name(p), dollars(r["usd"]), f"{r['n']}", r["slug"]] for p, r in blind]))]
    verdict, lines = f["bar"]
    if f["scored_from"]:
        out += [("h", f"The test's bar (scored from {day_name(f['scored_from'])}): {verdict.lower()}"),
                ("li", [("short: " if x.startswith("short") else "MISS: " if x.startswith("MISS") else "ok: ") + x[7:].strip() for x in lines])]
    if f["days"]:
        out += [("h", "By day"), ("table", (["Day", "Modeled", "Paid", "Trading", "Net", "Fills", "Up"], [
            [day_name(d["d"]), money(d["rew"]), money(d["paid"]), money(d["pnl"], True), money(net(d), True), f"{d['fills']}",
             "-" if d["up"] is None else f"{d['up']:.0%}"] for d in f["days"][::-1][:DAYS_SHOWN]]))]
    if f["page"]:
        out.append(("p", f"The page: {f['page']}"))
    return out


def subject(f: dict) -> str:
    row = f["row"]
    if row is None:
        return f"Polymarket daily, {day_name(f['day'])}: no numbers"
    rew, how = earned(row)
    return f"Polymarket daily, {day_name(f['day'])}: {money(net(row), True)} net ({money(rew)} rewards {how}, {money(row['pnl'], True)} trading)"


def as_text(items: List[Block]) -> str:
    out = []
    for kind, x in items:
        if kind == "table":
            out += [" | ".join(r) for r in [x[0], *x[1]]] + [""]
        elif kind == "li":
            out += [f"- {t}" for t in x] + [""]
        else:
            out += [x.upper() if kind == "h" else x, ""]
    return "\n".join(out).strip() + "\n"


def as_html(title: str, big: Optional[float], items: List[Block]) -> str:
    esc = lambda s: re.sub(r"(https://\S+)", r'<a href="\1">\1</a>', html.escape(str(s)))      # noqa: E731

    def cell(text: str, head: bool, first: bool) -> str:
        tint = "" if head else GREEN if re.match(r"\+\$", text) else RED if text.startswith("-$") else ""
        style = f"padding:6px 8px;text-align:{'left' if first else 'right'};vertical-align:top;" + (
            "white-space:nowrap;" if len(text) < 16 else "") + (
            f"border-bottom:2px solid {LINE};font-size:12px;color:{MUTED};font-weight:600" if head else
            f"border-top:1px solid {LINE};font-size:14px" + (f";color:{tint}" if tint else ""))
        return f'<{"th" if head else "td"} style="{style}">{esc(text)}</{"th" if head else "td"}>'
    out = [f'<div style="font-family:{FONT};color:{INK};max-width:680px;margin:0 auto;padding:16px">',
           f'<div style="font-size:14px;color:{MUTED}">{esc(title)}</div>']
    if big is not None:
        out.append(f'<div style="font-size:34px;font-weight:700;color:{GREEN if big >= 0 else RED};margin:2px 0 10px">{money(big, True)}'
                   f'<span style="font-size:14px;font-weight:400;color:{MUTED}"> net</span></div>')
    for kind, x in items:
        if kind == "h":
            out.append(f'<div style="font-size:16px;font-weight:700;margin:20px 0 6px">{esc(x)}</div>')
        elif kind == "p":
            out.append(f'<p style="margin:0 0 10px;line-height:1.5">{esc(x)}</p>')
        elif kind == "li":
            out.append('<ul style="margin:0 0 10px;padding-left:20px;line-height:1.5">' + "".join(f"<li>{esc(t)}</li>" for t in x) + "</ul>")
        else:
            left = [i for i, h in enumerate(x[0]) if h in ("Market", "Held", "Type", "Program", "Day", "Time (ET)", "For example", "Added", "Why")]
            rows = ["<tr>" + "".join(cell(t, n == 0, i in left) for i, t in enumerate(r)) + "</tr>" for n, r in enumerate([x[0], *x[1]])]
            out.append('<table style="border-collapse:collapse;width:100%;margin:0 0 10px">' + "".join(rows) + "</table>")
    return "\n".join(out + ["</div>"])


def send(title: str, text: str, path: str) -> bool:
    r = subprocess.run([sys.executable.replace("pythonw", "python"), os.path.join(HERE, "send_alert_email.py"), title, text, path],
                       capture_output=True, text=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        log(f"email failed: {(r.stderr or r.stdout)[-300:]}")
    return r.returncode == 0


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def reward_programs(client=None) -> Optional[List[dict]]:
    """Every active daily program outside games, None when the list cannot be read."""
    px.INCENTIVES_PAGE_GAP_S = PAGE_GAP_S
    try:
        return (client or px.PolymarketUSClient()).incentives(keep=lambda p: (p.get("category") or "").upper() != "SPR" and any(
            t.get("period") in ("daily_event", "daily") for t in p.get("timePeriods") or []))
    except (px.PolymarketUSError, OSError, TypeError, ValueError) as e:
        log(f"reward programs not read: {e!r}"[:200])
        return None


def investigate(root: str, f: dict, claude: bool, kept: dict) -> Tuple[Optional[dict], dict, str]:
    """(the facts, what Claude wrote, why it wrote nothing). An email that could not be sent is
    built again a quarter of an hour later: what was written for it (`kept`) is not asked for twice."""
    if not f["row"]:
        return None, {}, ""
    k = None
    try:
        k = pr.look(os.path.join(root, "live"), os.path.join(root, "email"), f)
        if kept.get("day") == f["day"]:
            return k, kept["wrote"], ""
        wrote, silent = pr.ask(root, f, k) if claude else ({}, "")
    except Exception:
        log(traceback.format_exc())
        return k, {}, "its run failed, see email-task.log" if k else "the day's facts could not be built, see email-task.log"
    if claude:
        log(f"claude: {silent or 'wrote ' + many(len(wrote['do']), 'suggestion')}")
    return k, wrote, silent


def main(argv: Optional[List[str]] = None, root: str = pd.ROOT, now: Optional[float] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--day", help="the ET day to report (default: yesterday)")
    ap.add_argument("--dry", action="store_true", help="write the page, send nothing, remember nothing")
    ap.add_argument("--test", action="store_true", help="send marked [TEST], remember nothing")
    ap.add_argument("--no-claude", action="store_true", help="leave out the half that Claude writes")
    ap.add_argument("--log", help="append the output here (the task runs without a window)")
    args = ap.parse_args(argv)
    if args.log:
        os.makedirs(os.path.dirname(os.path.abspath(args.log)), exist_ok=True)
        sys.stdout = sys.stderr = open(args.log, "a", encoding="utf-8")
    now = time.time() if now is None else now
    day = args.day or pd.next_day(datetime.fromtimestamp(now, pd.ET).strftime("%Y-%m-%d"), -1)
    folder, trial = os.path.join(root, "email"), args.dry or args.test
    marker = os.path.join(folder, "sent.json")
    kept = pf.read_json(marker)
    if not trial and kept.get("day", "") >= day:
        return 0
    if not trial and pf.read_json(os.path.join(root, "test.json")).get("live") is not True and \
            not os.path.exists(os.path.join(root, "live", f"pnl_{day}.jsonl")):
        log(f"the live test is off and has nothing for {day}: no email")
        return 0
    pools = k = None
    wrote, unsent = {}, os.path.join(folder, "unsent.json")
    os.makedirs(folder, exist_ok=True)
    try:
        f = gather(root, day, now, reward_programs(), kept.get("programs"))
        k, wrote, silent = investigate(root, f, not args.no_claude, {} if trial else pf.read_json(unsent))
        if wrote and not trial:
            pf.write_json(unsent, {"day": day, "wrote": wrote})
        pools, title, items = f["pools"], subject(f), blocks(f, k, wrote, silent)
        text, page = as_text(items), as_html(title.split(":")[0], net(f["row"]) if f["row"] else None, items)
    except Exception:
        why = traceback.format_exc()
        log(why)
        title = f"Polymarket daily, {day_name(day)}: the numbers could not be built"
        text = "The bot itself is not affected. The error:\n\n" + why[-1500:]
        page = as_html(title, None, [("p", "The bot itself is not affected. The error:"), ("p", why[-1500:])])
    path = os.path.join(folder, f"{day}.html")
    with open(path, "w", encoding="utf-8") as out:
        out.write(page)
    log(f"{title} -> {path}")
    if args.dry:
        print(text)
        return 0
    if not send(("[TEST] " if args.test else "") + title, text, path):
        return 1
    if not args.test:
        known = sorted(set(kept.get("programs") or []) | set(pools or ()))
        pf.write_json(marker, {"day": day, "at": now, "programs": known or None})
        if k:
            pr.remember(folder, k, wrote)
        if os.path.exists(unsent):
            os.remove(unsent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
