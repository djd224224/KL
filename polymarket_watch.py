#!/usr/bin/env python3
"""polymarket_watch.py -- email Jack once when the live Polymarket US fair test stops, hits
a stop, or is past a limit (Jack 2026-12-29: "Start live"; "same risk controls as kalshi").

Task "KL polymarket watch", every 5 minutes. It only looks and emails: the bot does its own
cancelling, its orders expire within 15 minutes when it dies, and its task starts it again.

What it reads:
- the bot's status.json: how old it is, its stops, its live feeds, the dollars it says it uses;
- the exchange itself: our resting orders and what they put at risk, so a bot that counts
  wrong is caught too (what the Kalshi side's limits audit is for).

    python polymarket_watch.py          # one check; emails what is new
    python polymarket_watch.py --dry    # print, send nothing, remember nothing

Each finding is one email. It can come again only after it has cleared.

What the Kalshi side's alerts say that this one did not (Jack 2027-01-01: "Make sure Polymarket
has same emails alerts that kalshi does eg calls out new markets I'm not quoting and others"):
- the bot is BACK, after an email said it had stopped (imm_health_alert.py tells both ways);
- it is up but has under half its orders out (what imm_code_watch.py calls not quoting).
  Off: an empty file watch_quiet_off.txt in the test's folder, run-logs/polymarket-imm/fair-test;
- an event whose fills of the day are $25 or more down at the price now (the pick-off watch
  of the wave markets, wave_alert.py pickoff). Off: watch_picked_off.txt;
- new paying markets the bot does not quote for want of a price, once a kind of market, three
  hours after they list (the "new paying family" of imm_earnings_overrides.py; markets a rule
  keeps out, and kinds Jack has said no to, are not asked about: the morning email counts
  them). Off: watch_new_off.txt;
- the cash free to trade is under $1,000 (Jack 2027-01-02: "Polymarket needs a low Cash alert
  email too at $1k"; Kalshi's is the shard-cash check of imm_health_alert.py). The bot's own
  reading of the account, on the second check in a row; told again only after the cash has been
  back over $1,100. Another line: "cash_alert" in test.json. Off: watch_cash_off.txt.
"""
import argparse
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import pm_dashboard as pd
import polymarket_board as pb
import polymarket_fair as pf
import polymarket_imm as pm
import polymarket_live as pl
from polymarket_us_client import PolymarketUSError

HERE = os.path.dirname(os.path.abspath(__file__))
STALE_S = 600.0          # no finished pass for this long is a stopped bot ...
CLOSED_S = 3 * 3600.0    # (this long while Polymarket answers "closed": Thursdays 6-8am ET)
CONFIRM_S = 60.0         # ... if it still is a minute later (the PC may have just woken up)
TWICE = ("orders", "over", "account", "quiet", "cash")     # these count only on the second check in a row
QUIET = 0.5              # under this share of the orders it had, a bot that is up is not quoting
QUIET_FADE = 0.97        # the count it is held to falls this much a check, so a book that shrinks in hours is no alarm
START_S = 900.0          # after a start the bot puts its book back: not judged
PICKED = 25.0            # $ an event's fills of the day are down at the price now (the wave pick-off watch's line)
NEW_WAIT_S = 3 * 3600.0  # a new market is judged once the bot has had this long to follow, price and rank it
NEW_FIRST_S = 86400.0    # the first check looks this far back
NEW_POOL = 5.0           # $ a day over the new markets of one kind (Jack 2026-10-07, of Kalshi's: "$5/day is the right threshold")
NEW_AGAIN_S = 30 * 86400.0       # a kind and reason told once is told again after this long
NEW_ROWS = 10
CASH = 1000.0            # $ free to trade under which Jack is told (Jack 2027-01-02: "Polymarket needs a low Cash alert
                         # email too at $1k"); another figure: "cash_alert" in test.json
CASH_BACK = 1.1          # told again only once the cash has been back over this multiple of the line
CASH_OLD_S = 1800.0      # the bot reads the account every 5 minutes: a reading older than this says nothing
STREAM_DOWN_S = 1800.0   # a live feed down this long is worth an email: the bot goes on without it
STREAMS = {"markets": ("Polymarket's live feed of books", "on books up to 30 seconds old"),
           "fills": ("Polymarket's live feed of our fills", "it can see a fill up to 20 seconds late"),
           "kalshi": ("Kalshi's live feed of prices", "it can notice a move on Kalshi up to 20 seconds late")}
OVER = 1.02              # a limit is exceeded past this multiple of it
OFF = "To turn it off: an empty file named HALT in run-logs\\polymarket-imm\\ cancels every order."


def log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def exchange_use(orders: List[dict], ours, held: Dict[str, dict]) -> Tuple[int, float]:
    """(our resting orders, $ at risk in them and in what we hold)."""
    resting: Dict[str, List[pm.Quote]] = {}
    for o in orders:
        side, px = pm.side_of_order(o), pm.to_pips(pl.number(o.get("price")))
        if o.get("id") in ours and side is not None and px is not None:
            resting.setdefault(o.get("marketSlug") or "", []).append(
                pm.Quote(side, px, pl.number(o.get("leavesQuantity")) or 0.0))
    usd = 0.0
    for slug in set(resting) | set(held):
        p = held.get(slug) or {}
        pos, mark = p.get("pos") or 0.0, p.get("mark") or p.get("avg") or 0.5
        usd += pm.position_risk(pos, int(mark * pm.PIPS)) + pm.added_dollars(resting.get(slug, []), pos)
    return sum(map(len, resting.values())), usd


def stale(st: dict, now: float) -> Optional[float]:
    """Seconds since the last finished pass once that is too long, else None. updated_at alone
    is no use for it: the bot writes its status after a failed pass too."""
    ts = pm.parse_ts(st.get("updated_at"))
    if ts is None:
        return math.inf
    begun = pm.parse_ts(st.get("started")) or ts
    age = now - min(ts.timestamp(), st.get("last_pass") or begun.timestamp())
    waiting = st.get("closed") and now - ts.timestamp() <= STALE_S
    return age if age > (CLOSED_S if waiting else STALE_S) else None


def switched_off(cfg: pm.Config, name: str) -> bool:
    return os.path.exists(os.path.join(cfg.status_root, cfg.name, f"watch_{name}_off.txt"))


def kalshi_closed(now: float) -> bool:
    """Kalshi's weekly maintenance, Thursday 3-5am ET: the markets priced from it are out."""
    t = datetime.fromtimestamp(now, pd.ET)
    return t.weekday() == 3 and 3 <= t.hour < 5 or (t.weekday() == 3 and t.hour == 5 and t.minute < 10)


def quiet(st: dict, now: float, good: float) -> Tuple[Optional[Tuple[str, str]], float]:
    """(a finding when the bot is up with under half its orders, the count to hold it to next).
    Nothing is judged while it is stopped, halted, closed or just started: those have their own
    emails, or are no fault."""
    n = len(st.get("orders") or [])
    begun = pm.parse_ts(st.get("started"))
    if (not st or stale(st, now) is not None or st.get("halt_file") or (st.get("halted_until") or 0) > now or st.get("closed")
            or st.get("unwind_only") or kalshi_closed(now) or (begun and now - begun.timestamp() < START_S)):
        return None, good
    if good and n < QUIET * good:
        return ("quiet", f"The bot is up but not quoting: {n} orders out, where it had about {good:.0f}. It is not halted and "
                         "Polymarket is open. A change to its code or settings just before is the first place to look."), good
    return None, max(float(n), QUIET_FADE * good)


def low_cash(st: dict, now: float, line: float, was_low: bool) -> Tuple[Optional[Tuple[str, str]], bool]:
    """(a finding while the cash free to trade is under the line, whether it is low). The bot's own
    reading of the account, what its orders are held to. Once low it stays low until the cash is
    back over CASH_BACK of the line, so a balance at the line is one email and not one a crossing."""
    acct = st.get("account") or {}
    at, cash = pm.parse_ts(acct.get("at")), acct.get("buying_power")
    if not line or cash is None or at is None or now - at.timestamp() > CASH_OLD_S:
        return None, was_low
    if cash >= (CASH_BACK * line if was_low else line):
        return None, False
    return ("cash", f"Cash is low: ${cash:,.2f} is free to trade at Polymarket, under the ${line:,.0f} line. The account holds "
                    f"${acct.get('balance') or 0:,.2f}, and ${acct.get('margin') or 0:,.2f} of it is held against its positions. "
                    "The bot rests a market's orders only while the free cash covers them: a market that needs more rests "
                    f"only what closes its position. This is told again once the cash has been back over ${CASH_BACK * line:,.0f}."), True


def picked_off(run: str, st: dict, now: float) -> List[Tuple[str, str]]:
    """One finding an event whose fills of this ET day are PICKED dollars or more down at the
    price now. A market the bot no longer follows has no price here and is left out."""
    marks = {s: p["mark"] for s, p in (st.get("positions") or {}).items() if p.get("mark") is not None}
    names = {}
    for m in st.get("markets") or []:
        names[m["slug"]] = (m.get("label") or m["slug"]).split(" | ")[0]
        if m.get("bid") is not None and m.get("ask") is not None:
            marks.setdefault(m["slug"], (m["bid"] + m["ask"]) / 2)
    names.update({s: p["title"].split(" | ")[0] for s, p in (st.get("positions") or {}).items() if p.get("title")})
    day = datetime.fromtimestamp(now, pd.ET).strftime("%Y-%m-%d")
    start, by = pd.day_start(day), {}
    for _, path in pd.files(run, "fills")[-2:]:
        for r in pd.rows_of(path):
            t, slug = pd.epoch(r.get("ts")), r.get("slug")
            if t and t >= start and r.get("qty") and r.get("price") is not None and slug in marks:
                e = by.setdefault(pf.event_of(slug), {"usd": 0.0, "n": 0, "worst": None})
                usd = (1.0 if r.get("side") == "bid" else -1.0) * (marks[slug] - r["price"]) * r["qty"]
                e["usd"] += usd
                e["n"] += 1
                if e["worst"] is None or usd < e["worst"][0]:
                    e["worst"] = (usd, slug, r)
    out = []
    for event, e in sorted(by.items(), key=lambda x: x[1]["usd"]):
        if e["usd"] <= -PICKED:
            _, slug, r = e["worst"]
            out.append((f"picked {event} {day}", f"Losing fills: {names.get(slug) or slug}. Its {e['n']} fill{'s' if e['n'] != 1 else ''} today "
                        f"{'are' if e['n'] != 1 else 'is'} ${-e['usd']:.0f} down at the price now. The worst: "
                        f"{'bought' if r.get('side') == 'bid' else 'sold'} {r['qty']:g} at {r['price'] * 100:.3g}c, now "
                        f"{marks[slug] * 100:.3g}c ({slug}). The bot's own pauses have run; this is only to tell you."))
    return out


def new_unquoted(board: dict, live, lo: float, hi: float, told: dict, now: float) -> Tuple[Optional[str], dict]:
    """(the email's text or None, the kinds told with when). A kind is the first word of a
    market's name with its reason; it counts when its markets first listed between `lo` and `hi`
    are not quoted for want of a price and their pools come to NEW_POOL a day."""
    kinds: Dict[str, dict] = {}
    for slug, m in (board.get("markets") or {}).items():
        if slug in live or not lo < (m.get("since") or 0) <= hi:
            continue
        why = m.get("why") or ("" if pf.covers(slug) else "no match on Kalshi")
        if not pb.wants_a_look(why, pb.kind(slug, m.get("cat") or "")):      # a rule keeps it out, or Jack has said no
            continue
        key = slug.split("-")[0] + "|" + re.sub(r"KX[A-Z0-9-]+", "its Kalshi event", why)
        k = kinds.setdefault(key, {"kind": pb.kind(slug, m.get("cat") or ""), "why": why, "n": 0, "pool": 0.0, "est": 0.0, "qs": {}})
        k["n"] += 1
        k["pool"] += m.get("pool") or 0.0
        k["est"] += m.get("est") or 0.0
        k["qs"][m.get("q") or slug] = k["qs"].get(m.get("q") or slug, 0) + 1
    told = {k: t for k, t in told.items() if now - t < NEW_AGAIN_S}
    fresh = sorted(((k, v) for k, v in kinds.items() if v["pool"] >= NEW_POOL and k not in told), key=lambda x: -x[1]["pool"])
    if not fresh:
        return None, told
    n = sum(v["n"] for _, v in fresh)
    lines = [f"New paying markets the bot does not quote: {n} market{'s' if n != 1 else ''}, ${sum(v['pool'] for _, v in fresh):.0f} a day "
             "of rewards over all traders. Each has been listed three hours or more and has no price the bot trusts.", ""]
    for key, v in fresh[:NEW_ROWS]:
        qs = sorted(v["qs"].items(), key=lambda x: -x[1])
        lines.append(f"- {v['kind']}: {v['n']} market{'s' if v['n'] != 1 else ''}, ${v['pool']:.0f} a day over all traders"
                     + (f", about ${v['est']:.2f} a day for us at {pb.SIZE:g} a side (modeled, before any loss on fills)" if v["est"] else "")
                     + f". Why not: {v['why']}. " + "; ".join(q for q, _ in qs[:3]) + (f"; and {len(qs) - 3} more" if len(qs) > 3 else "") + ".")
        told[key] = now
    if len(fresh) > NEW_ROWS:
        lines.append(f"- and {len(fresh) - NEW_ROWS} more kinds, on the page.")
        told.update({k: now for k, _ in fresh[NEW_ROWS:]})
    lines += ["", "Markets that a rule keeps out (one person decides, company numbers, prices that move by the second and the like) are "
                  "not listed here: the morning email counts them. Each kind is told once."]
    return "\n".join(lines), told


def findings(st: dict, now: float, seen: dict, book: Optional[Tuple[int, float]]) -> List[Tuple[str, str]]:
    """[(key, sentence)] for everything wrong. `seen` is the last check's trouble counts;
    `book` is exchange_use, None when the exchange could not be read."""
    out: List[Tuple[str, str]] = []
    late = stale(st, now)
    if late is not None:
        age = "never wrote a status" if late == math.inf else f"last finished a look at the market {late / 60:.0f} minutes ago"
        out.append(("down", f"The bot has stopped: it {age}. Its orders expire on their own within 15 minutes; "
                            "what it already holds stays."))
    limits, use = st.get("limits") or {}, st.get("use") or {}
    halted = bool(st.get("halt_file")) or (st.get("halted_until") or 0) > now
    if (st.get("halted_until") or 0) > now:
        out.append(("loss", f"The daily loss stop is on: {st.get('day_pnl') or 0:+.2f} dollars today. Nothing is quoted "
                            "until midnight ET."))
    for h in st.get("holds") or []:
        if h.get("why") == "the family lost its limit today" and h.get("until", 0) > now:
            out.append((h["key"], f"One family hit its loss limit and is out for the day: {h['key'][7:]}."))
    trouble = st.get("trouble") or {}
    for key, text in (("placing stopped", "Polymarket refused 10 orders in a row; the bot stopped placing for 5 minutes."),
                      ("position gaps", "The account's position in a market did not match our own fills for 10 minutes. "
                                        "That market is stopped for 4 hours. A trade by hand does this too.")):
        if trouble.get(key, 0) > (seen.get(key, 0) if trouble.get(key, 0) >= seen.get(key, 0) else 0):
            out.append((f"{key} {trouble[key]}", text))
    for g, usd in sorted(use.items()):
        cap = limits.get("budget") if g == "budget" else pm.cap_of(limits.get("group_caps") or {}, g)
        if cap and usd > OVER * cap:
            out.append((f"over {g}", f"Over a limit: {g} uses ${usd:.0f} of ${cap:.0f}."))
    for name, s in (st.get("stream") or {}).items():
        down = s.get("down_since")
        if down and now - down > STREAM_DOWN_S and not st.get("closed"):
            what, cost = STREAMS[name]
            out.append((f"stream {name}", f"{what} has been down for {(now - down) / 60:.0f} "
                                          f"minutes. The bot still quotes, but {cost}."))
    if book is None:
        out.append(("account", "The account could not be read at Polymarket on two checks in a row."))
    else:
        n, usd = book
        if limits.get("budget") and usd > OVER * limits["budget"]:
            out.append(("over exchange", f"Polymarket's own list has ${usd:.0f} at risk in our orders and positions; "
                                         f"the budget is ${limits['budget']:.0f}."))
        if n and halted:
            out.append(("orders", f"The bot is stopped, but {n} of its orders still rest at Polymarket."))
    return out


def check(cfg: pm.Config, now: float, state: dict, client=None) -> Tuple[List[Tuple[str, str]], dict]:
    """(new findings, the state to keep)."""
    root = os.path.join(cfg.status_root, cfg.name, "live")
    path = os.path.join(root, "status.json")
    st = pf.read_json(path)
    if st and stale(st, now) is not None:
        time.sleep(CONFIRM_S)
        now, st = now + CONFIRM_S, pf.read_json(path)
    try:
        client = client or pm.PolymarketUSClient()
        book = exchange_use(client.open_orders(), pm.read_journal(os.path.join(root, "order_journal.jsonl")),
                            st.get("positions") or {})
    except (PolymarketUSError, OSError) as e:
        log(f"account not read: {e!r}"[:200])
        # Thursday 6-8am ET the exchange is closed: the bot waits, and so does this
        book = (0, 0.0) if getattr(e, "status", None) == 503 else None
    rows = findings(st, now, state.get("trouble") or {}, book)
    was = state.get("told") or []
    owed = bool(state.get("back_owed")) or "down" in was         # an email said it had stopped
    waits = st.get("closed") or st.get("halt_file") or (st.get("halted_until") or 0) > now
    if owed and "down" not in dict(rows) and not waits:
        rows.append((f"back {now:.0f}", f"The bot is back: it quotes again, with {len(st.get('orders') or [])} orders out."))
        owed = False
    good = state.get("good") or 0.0
    if not switched_off(cfg, "quiet"):
        row, good = quiet(st, now, good)
        rows += [row] if row else []
    low = bool(state.get("cash_low"))
    if not switched_off(cfg, "cash"):
        try:
            line = float(pm.test_json(cfg).get("cash_alert", CASH))
        except (TypeError, ValueError):
            line = CASH
        row, low = low_cash(st, now, line, low)
        rows += [row] if row else []
    day = datetime.fromtimestamp(now, pd.ET).strftime("%Y-%m-%d")
    picked = {k: t for k, t in (state.get("picked") or {}).items() if k.endswith(day)}      # once told, told for the day
    if not switched_off(cfg, "picked"):
        picked.update(dict(picked_off(root, st, now)))
        rows += sorted(picked.items())
    fresh, kinds, upto = state.get("new") or {}, state.get("new_told") or {}, state.get("new_upto") or now - NEW_FIRST_S
    if fresh.get("key") in was:
        fresh = {}                               # it went out
    if not fresh and st and not switched_off(cfg, "new"):
        text, kinds = new_unquoted(pf.read_json(os.path.join(root, "fair", "board.json")), {m["slug"] for m in st.get("markets") or []},
                                   upto, now - NEW_WAIT_S, kinds, now)
        upto = max(upto, now - NEW_WAIT_S)
        fresh = {"key": f"new {now:.0f}", "text": text} if text else {}
    if fresh:
        rows.append((fresh["key"], fresh["text"]))
    streak = {k: (state.get("streak") or {}).get(k, 0) + 1 for k, _ in rows}
    told = [k for k in was if k in streak]
    new = [(k, t) for k, t in rows if k not in told and (streak[k] > 1 or k.split()[0] not in TWICE)]
    return new, {"at": now, "streak": streak, "told": told + [k for k, _ in new],
                 "trouble": st.get("trouble") or {}, "exchange": book, "good": good, "picked": picked,
                 "new": fresh, "new_told": kinds, "new_upto": upto, "back_owed": owed, "cash_low": low}


def email(rows: List[Tuple[str, str]]) -> bool:
    subject = "Polymarket bot: " + (rows[0][1].split(":")[0].split(".")[0] if len(rows) == 1
                                    else f"{len(rows)} things to look at")
    calm = all(k.split()[0] in ("new", "back", "picked", "cash") for k, _ in rows)      # nothing there to turn off
    body = "\n\n".join([t for _, t in rows] + ([] if calm else [OFF]))
    r = subprocess.run([sys.executable.replace("pythonw", "python"), os.path.join(HERE, "send_alert_email.py"),
                        subject, body], capture_output=True, text=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        log(f"email failed: {(r.stderr or r.stdout)[-300:]}")
    return r.returncode == 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry", action="store_true", help="print, send nothing, remember nothing")
    ap.add_argument("--log", help="append the output here (the task runs without a window)")
    args = ap.parse_args(argv)
    if args.log:
        sys.stdout = sys.stderr = open(args.log, "a", encoding="utf-8")
    cfg = pm.Config.fair_test()
    if pm.test_json(cfg).get("live") is not True:
        log("the live test is off: nothing to watch")
        return 0
    path = os.path.join(cfg.status_root, cfg.name, "live", "watch.json")
    new, state = check(cfg, time.time(), pf.read_json(path))
    for k, t in new:
        log(f"NEW {k}: {t}")
    if not new:
        log(f"ok: {state['exchange']}, still on: {state['told']}")
    if args.dry:
        return 0
    if new and not email(new):
        state["told"] = [k for k in state["told"] if k not in dict(new)]      # try again next time
    pf.write_json(path, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
