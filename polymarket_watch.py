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
"""
import argparse
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import polymarket_fair as pf
import polymarket_imm as pm
import polymarket_live as pl
from polymarket_us_client import PolymarketUSError

HERE = os.path.dirname(os.path.abspath(__file__))
STALE_S = 600.0          # no finished pass for this long is a stopped bot ...
CLOSED_S = 3 * 3600.0    # (this long while Polymarket answers "closed": Thursdays 6-8am ET)
CONFIRM_S = 60.0         # ... if it still is a minute later (the PC may have just woken up)
TWICE = ("orders", "over", "account")     # these count only on the second check in a row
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
        cap = limits.get("budget") if g == "budget" else (limits.get("group_caps") or {}).get(g.split(":")[0])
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
    streak = {k: (state.get("streak") or {}).get(k, 0) + 1 for k, _ in rows}
    told = [k for k in state.get("told") or [] if k in streak]
    new = [(k, t) for k, t in rows if k not in told and (streak[k] > 1 or k.split()[0] not in TWICE)]
    return new, {"at": now, "streak": streak, "told": told + [k for k, _ in new],
                 "trouble": st.get("trouble") or {}, "exchange": book}


def email(rows: List[Tuple[str, str]]) -> bool:
    subject = "Polymarket bot: " + (rows[0][1].split(":")[0].split(".")[0] if len(rows) == 1
                                    else f"{len(rows)} things to look at")
    body = "\n\n".join([t for _, t in rows] + [OFF])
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
