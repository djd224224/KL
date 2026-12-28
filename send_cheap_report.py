#!/usr/bin/env python3
r"""send_cheap_report.py -- the daily CHEAP-SIDE BOOKS email (Jack 2026-11-08:
"ship and list at $50, give daily email report on performance. add a
schedule").

CHEAP-SIDE BOOKS (incentive_mm CHEAP_FILE, cheap_side_books.json, written
hourly by cheap_scan.py): far-dated markets (outcome known 6M+ out) where the
bot rests ONE rung on the cheap side -- a YES bid at 1-2c on a long shot, or a
NO bid at 1-2c on a near-certainty -- for the liquidity rewards. A fill costs at
most 1-2c a contract and the side is capped at its size.

ONE EMAIL per ET day, money first, ending in KEEP / WATCH / STOP:
  rewards   the bot's own modelled accrual for the listed markets over the ET
            day: est_frac x pool_per_day x the cycle interval, from the cycle
            logs (the imm_reward_recon integral; intervals capped at 15 min).
            Kalshi pays a market only once it banks $1 in its program period.
  fills     every fill on a listed market that day (fills_<UTC date>.jsonl):
            contracts, cost, and what they are worth now at Kalshi's mid (or
            the settlement)
  net       rewards + (worth now - cost), for the day and since launch
  now       markets listed, rungs resting on Kalshi, $ at risk if every rung
            fills, the programs' end dates
Verdict: STOP when fills since launch have cost more than the rewards earned
and more than $25; WATCH on what changed since the last email (Jack
2026-11-29: "Yes, only on changes"): a rung filled yesterday or was sold back,
a market that rested at the last email rests nothing now (full at its cap, or
standing aside), the list went empty, or the resting orders could not be
read; KEEP otherwise. A market that rested nothing at the last email too, or
was listed since, is shown as a note, no reason to watch. Each run records
the statuses it read under its day in cheap_report.json; the next email
compares with the newest earlier day's record, and with none, every market
resting nothing counts as new.
Then one line on the new far-dated series for Jack to approve (the series
outside the list where a 1-2c rung would pay, from the morning's cheap_scan.py
--discover, run-logs/cheap-scan/discover.json): since 2026-12-06 the list
itself is in the IMM daily review email (imm_review.py section 6d; Jack:
"bring 'cheap book suggestions for you to approve' into the daily review
email so its centralized"), which marks them shown. This email counts them.

THE EMAIL IS HTML, laid out like the nights pilot's (send_mlb_nights_report.py;
Jack 2026-11-29: "improve cheap side email to make it clearer and easier to
read", "use the 'Nights pilot' email as an example"): a Yesterday / Since
launch table, rewards a day over the last week, what each listed market is
doing now (resting, unwinding, full, standing aside), what to watch, a By
event table (rewards yesterday, a day over the 7 before, since launch; what is
held, its trading and the net since launch), the day's fills, every market by
Kalshi's own names (the outcome, under its event's title; the ticker small),
the new series, then the notes. The text part (the same numbers, tickers) is
what the task log prints.

SOURCES, read-only: cheap_side_books.json, run-logs/cheap-scan/list_history.
jsonl (every listing cheap_scan wrote), cycle_log_<UTC date>.csv, fills_<UTC
date>.jsonl, Kalshi /markets and /events (signed-first reads) and the bot
key's resting orders. Writes only the sent-marker and cheap_report.json (each
day's result, for the running totals, and the statuses it read, for the next
email's changes). Imports imm_quote_gaps first, like the
other morning emails, so the launcher env and the alert credentials apply.
Idle priority.

USAGE:
  python send_cheap_report.py                   # the scheduled daily run
  python send_cheap_report.py --dry             # build + print, send nothing
  python send_cheap_report.py --dry --html F    # ... and write the HTML page to F
  python send_cheap_report.py --test            # send now, ignore the marker
  python send_cheap_report.py --day 2026-11-08  # a specific ET day
Scheduled daily as "KL imm cheap-report" (register_cheap_tasks.ps1), 08:30 local.
All console output is ASCII (the task console is cp1252).
"""
import argparse
import glob
import html as _html
import json
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_quote_gaps as _gaps  # noqa: F401,E402  (import side effects: env + alert creds)
import incentive_mm as imm  # noqa: E402
import cheap_scan as cs  # noqa: E402  (the new-series section)
import kalshi_reads  # noqa: E402
import send_lone_ref_monitor as slr  # noqa: E402  (low_priority)
from incentive_mm import log  # noqa: E402

STORE = os.path.join(imm.STATUS_DIR, "cheap_report.json")
HISTORY = os.path.join(HERE, "run-logs", "cheap-scan", "list_history.jsonl")
# THE FOOT TRAFFIC LONGSHOT TRIAL (--trial; Jack 2026-12-10: "1-2c only", to "Build
# it at up to 5c, $50 a market, with the $300 trial stop?"): this same email over
# the trial's own list (incentive_mm CA_TRIAL_FILE, written by ca_ft_trial.py), its
# own list history, store and sent-marker; no new-series section. Task "KL imm
# ca-trial-report" (register_ca_ft_trial.ps1), 08:45 local through 02/01 (the trial ran
# one period to 12/16, then to 12/31, then to 1/31: Jack 2026-12-14, 12-23). Its end is the list's own
# "stop" (ca_ft_trial.py --until), read by trial_end(), never a date written here.
TRIAL_STORE = os.path.join(imm.STATUS_DIR, "ca_trial_report.json")
TRIAL_HISTORY = os.path.join(HERE, "run-logs", "ca-ft-trial", "list_history.jsonl")
TRIAL = {"on": False}
# THE MARKETS JACK ASKED ABOUT (2026-12-10: "let me know how these perform", of five
# example trial markets): the trial email shows them first, every day, on or off the list.
TRIAL_PINNED = ("KXNORDSTROMFT-06JAN27-T96", "KXFIVEGUYSFT-06JAN27-T108P5", "KXCANESFT-06JAN27-T93",
                "KXMCDFT-06JAN27-T93P5", "KXBJFT-06JAN27-T106P5")


def trial_end():
    """THE TRIAL'S END, from its own list: the "stop" ca_ft_trial.py writes (its
    --until). (the last ET day it lists, the end in UTC), or (None, None) when the
    list or its stop is unread."""
    try:
        with open(imm.ca_trial_path(), encoding="utf-8") as fh:
            raw = (json.load(fh) or {}).get("stop")
        end = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (OSError, ValueError, TypeError, AttributeError):
        return None, None
    if end.tzinfo is None:
        return None, None
    return (end - timedelta(seconds=1)).astimezone(imm.ET).date(), end.astimezone(timezone.utc)


def trial_end_words(html: bool = False) -> str:
    """Where the trial's list ends, for the "Now:" line: the text email's
    parenthesis, or the page's sentence."""
    last, end = trial_end()
    if last is None:
        return ("the trial lists each program period ending by its end (its end unread)." if html
                else "(the trial lists each program period ending by its end; its end is unread).")
    z = f"{end:%m/%d %H:%M}Z"
    if html:
        return f"the trial lists each program period ending by {last:%m/%d} (its list is empty from {z})."
    return f"(the trial lists each program period ending by {last:%m/%d} ET; from {z} its list is empty)."


def list_path():
    """The list this email reports: the cheap-side books', or the trial's (--trial)."""
    return imm.ca_trial_path() if TRIAL["on"] else imm.cheap_path()


def words():
    """The email's names for what it reports."""
    if TRIAL["on"]:
        last = trial_end()[0]
        return {"title": "Foot traffic longshot trial", "markets": "foot traffic trial markets",
                "marker": "imm_ca_trial_report_sent_", "tag": "IMM-CA-TRIAL", "log": "foot traffic trial email",
                "intro": ("One 1-2c rung on the longshot side of Carbon Arc foot traffic markets the bot "
                          "otherwise sits out (mid outside 5-90c), for the liquidity rewards, at most "
                          f"${imm.CA_TRIAL_MAX_USD:g} a market, each program period ending by the trial's end"
                          + (f" ({last:%m/%d})" if last else "")
                          + ". Each rung stops 7 days before the month its market measures ends, and "
                          "leaves sooner if it cannot earn Kalshi's $1 minimum by then. "
                          "The bot stops every trial rung once the trial's markets hold $300 at cost."),
                "list": ("run-logs\\incentive-mm\\ca_cheap_trial.json, rewritten every 15 min by ca_ft_trial.py "
                         "(task KL ca-ft-trial); IMM_CA_CHEAP_TRIAL=off or an empty list stops it, "
                         "IMM_CA_TRIAL_STOP_USD the trial stop.")}
    return {"title": "Cheap-side books", "markets": "cheap-side markets",
            "marker": "imm_cheap_report_sent_", "tag": "IMM-CHEAP", "log": "cheap-side email",
            "intro": ("One rung on the cheap side of far-dated markets (decided 6+ months out), for the "
                      "liquidity rewards: a YES bid at 0.1-2c on a long shot, or a NO bid at 0.1-2c on a "
                      "near-certainty, each capped at its size."),
            "list": ("run-logs\\incentive-mm\\cheap_side_books.json, rewritten hourly by cheap_scan.py "
                     "(task KL cheap-scan); IMM_CHEAP_SIDE=off or an empty list stops it.")}
MAX_DT = 900.0
STOP_LOSS_USD = 25.0
RESTING = ("resting", "unwinding")         # statuses where an order of the bot's rests


def zs(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def et_window(day):
    lo = imm.ET.localize(datetime(day.year, day.month, day.day)).astimezone(timezone.utc)
    hi = imm.ET.localize(datetime(day.year, day.month, day.day) + timedelta(days=1)).astimezone(timezone.utc)
    return lo, hi


def utc_dates(lo, hi):
    d, out = lo.date(), []
    while d <= (hi - timedelta(seconds=1)).date():
        out.append(d)
        d += timedelta(days=1)
    return out


def listed_in(lo, hi):
    """{ticker: last known {side, px, size, stop}} for every market listed at any
    time in [lo, hi): the list history, plus the file as it stands."""
    out = {}
    state = None
    try:
        with open(HISTORY, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                    at = datetime.fromisoformat(rec["at"].replace("Z", "+00:00"))
                except (ValueError, KeyError):
                    continue
                if at < lo:
                    state = rec["markets"]          # what was listed going into the window
                    continue
                if at >= hi:
                    break
                for t, e in (state or {}).items():
                    out.setdefault(t, e)
                state = rec["markets"]
                for t, e in state.items():
                    out[t] = e
    except OSError:
        pass
    for t, e in (state or {}).items():
        out.setdefault(t, e)
    try:
        with open(list_path(), encoding="utf-8") as fh:
            cur = (json.load(fh) or {}).get("markets") or {}
    except (OSError, ValueError):
        cur = {}
    if hi > datetime.now(timezone.utc) - timedelta(days=2):
        for t, e in cur.items():
            out.setdefault(t, {k: e.get(k) for k in ("side", "px", "size", "stop")})
    return out, cur


def listed_spans():
    """{ticker: [(from_ts, to_ts)]}: when each market was on the cheap-side list,
    from every listing cheap_scan wrote (list_history.jsonl); a market still on
    it runs to +inf. Rewards and fills count only inside these spans, so a
    market the bot quoted under its family rules before (or after) is not
    credited to the cheap-side books."""
    spans, open_at = defaultdict(list), {}
    try:
        with open(HISTORY, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                    at = datetime.fromisoformat(rec["at"].replace("Z", "+00:00")).timestamp()
                    now_set = set(rec.get("markets") or {})
                except (ValueError, KeyError, TypeError):
                    continue
                for t in now_set - set(open_at):
                    open_at[t] = at
                for t in set(open_at) - now_set:
                    spans[t].append((open_at.pop(t), at))
    except OSError:
        pass
    for t, at in open_at.items():
        spans[t].append((at, float("inf")))
    return dict(spans)


def in_spans(spans, t, x):
    return any(a <= x < b for a, b in spans.get(t, ()))


def accrue(tickers, lo, hi, spans=None):
    """{ticker: [usd, cycles, cycles_quoted]} over [lo, hi) from the cycle logs
    (only inside the ticker's listed spans, when given)."""
    want = {t.encode() for t in tickers}
    res = defaultdict(lambda: [0.0, 0, 0])
    if not want:
        return {}
    lo_s, hi_s = zs(lo).encode(), zs(hi).encode()
    for d in utc_dates(lo, hi):
        p = os.path.join(imm.STATUS_DIR, f"cycle_log_{d}.csv")
        if not os.path.exists(p):
            continue
        prev_ts = cur_ts = None
        cur_b = None
        batch = []

        def flush(dt):
            for tk, frac, pool, quoted in batch:
                if spans is not None and not in_spans(spans, tk, cur_ts):
                    continue
                r = res[tk]
                r[0] += frac * pool * dt / 86400.0
                r[1] += 1
                r[2] += quoted
        with open(p, "rb") as fh:
            fh.readline()
            for line in fh:
                c1 = line.find(b",")
                if c1 < 0:
                    continue
                tsb = line[:c1]
                if tsb != cur_b:
                    try:
                        ts = datetime.strptime(tsb.decode(), "%Y-%m-%dT%H:%M:%SZ").replace(
                            tzinfo=timezone.utc).timestamp()
                    except ValueError:
                        continue
                    if cur_ts is not None and prev_ts is not None and lo_s <= cur_b < hi_s:
                        dt = min(cur_ts - prev_ts, MAX_DT)
                        if dt > 0:
                            flush(dt)
                    if cur_ts is not None:
                        prev_ts = cur_ts
                    cur_b, cur_ts, batch = tsb, ts, []
                c2 = line.find(b",", c1 + 1)
                tk = line[c1 + 1:c2]
                if tk not in want:
                    continue
                q = line.split(b",")
                try:
                    frac, pool = float(q[7]), float(q[11])
                    quoted = 1 if (float(q[13] or 0) + float(q[14] or 0)) > 0 else 0
                except (ValueError, IndexError):
                    continue
                batch.append((tk.decode(), frac, pool, quoted))
            if batch and cur_ts is not None and prev_ts is not None and lo_s <= cur_b < hi_s:
                dt = min(cur_ts - prev_ts, MAX_DT)
                if dt > 0:
                    flush(dt)
    return dict(res)


def fills_in(tickers, lo, hi, spans=None):
    out = defaultdict(list)
    for d in utc_dates(lo, hi):
        p = os.path.join(imm.STATUS_DIR, f"fills_{d}.jsonl")
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                try:
                    f = json.loads(line)
                except ValueError:
                    continue
                t = f.get("ticker")
                if t not in tickers or not (lo.timestamp() <= float(f.get("ts") or 0) < hi.timestamp()):
                    continue
                if spans is not None and not in_spans(spans, t, float(f.get("ts") or 0)):
                    continue
                # the trade's own YES price first: our_price_cents is the order
                # ledger's whole-cent price, 0 on a sub-penny rung (SKNA's
                # 9,880 @ 0.4c on 11/10 read as $0.00)
                px = f.get("yes_price_cents")
                if px is None:
                    px = f.get("our_price_cents")
                bs = f.get("our_book_side") or ("bid" if (f.get("side") == "yes") == (f.get("action") == "buy")
                                                else "ask")
                if px is None:
                    continue
                # in the contract bought: a bid buys YES at px, an ask buys NO at 100 - px
                own_px = float(px) if bs == "bid" else 100.0 - float(px)
                out[t].append({"ts": f.get("ts"), "side": "yes" if bs == "bid" else "no",
                               "n": float(f.get("count") or 0), "px": own_px})
    return dict(out)


def side_book(fl, side=None, v_yes=None):
    """One market's fills in the terms of its cheap-side contract (`side`, or
    the first fill's): a fill buying that contract opens; one buying the other
    sells it back -- Kalshi nets YES against NO in one market, so the at-cap
    unwind's ask on a YES rung closes YES. It is not a second purchase at
    100 - px (Jack 2026-11-26: XBER's 25,000 bought at 0.3c and sold at 0.3c
    on 11/25 read "50,000 filled ($25,000.00); holds 50,000").

    cost = cash spent net of what was sold back (plus, if more was sold than
    bought, the other contract's price for the excess); worth = what is held
    now at v_yes (None while unpriced); worth - cost is the market's fill P&L."""
    side = side or (fl[0]["side"] if fl else "yes")
    b_n = b_usd = s_n = s_usd = 0.0
    for x in fl:
        if x["side"] == side:
            b_n += x["n"]
            b_usd += x["n"] * x["px"] / 100.0
        else:
            s_n += x["n"]
            s_usd += x["n"] * (100.0 - x["px"]) / 100.0
    held = b_n - s_n
    out = {"side": side, "bought_n": b_n, "bought_usd": b_usd, "sold_n": s_n, "sold_usd": s_usd,
           "held_side": side if held >= 0 else ("no" if side == "yes" else "yes"),
           "n": abs(held), "cost": b_usd - s_usd + (0.0 if held >= 0 else -held), "worth": None}
    if v_yes is not None:
        v_side = v_yes if out["held_side"] == "yes" else 1.0 - v_yes
        out["worth"] = abs(held) * v_side
    return out


def market_values(tickers):
    """{ticker: {"yes": value of 1 YES in $, "status", "book", "name", "event"}}
    from Kalshi now: the settlement if settled, else the mid; `name` is the
    market's own outcome (yes_sub_title, e.g. "Gabriel Attal"), `event` its
    event ticker."""
    out, tick = {}, sorted(tickers)
    for i in range(0, len(tick), 100):
        try:
            j = kalshi_reads.read("/markets", {"tickers": ",".join(tick[i:i + 100]), "limit": 1000}) or {}
        except Exception as e:  # noqa: BLE001
            log(f"! /markets read failed ({e!r})")
            continue
        for m in j.get("markets") or []:
            res = str(m.get("result") or "").lower()
            if res in ("yes", "no"):
                v = 1.0 if res == "yes" else 0.0
            else:
                b = float(m.get("yes_bid_dollars") or 0)
                a = float(m.get("yes_ask_dollars") or 0)
                v = (b + a) / 2 if b > 0 and a > 0 else (b or a)
            out[m["ticker"]] = {"yes": v, "status": m.get("status"),
                                "book": f"{float(m.get('yes_bid_dollars') or 0) * 100:g}x"
                                        f"{float(m.get('yes_ask_dollars') or 0) * 100:g}",
                                "name": (m.get("yes_sub_title") or "").strip(),
                                "event": m.get("event_ticker") or ""}
    return out


def event_titles(events):
    """{event ticker: Kalshi's title for it}; an event that fails to read is
    left out, and the email shows its ticker instead."""
    out = {}
    for e in sorted(x for x in events if x):
        try:
            j = kalshi_reads.read(f"/events/{e}") or {}
        except Exception as ex:  # noqa: BLE001
            log(f"! /events/{e} read failed ({ex!r})")
            continue
        title = str((j.get("event") or {}).get("title") or "").strip()
        if title:
            out[e] = title
    return out


def resting_now(tickers, sides=None):
    """{ticker: {"n", "rung", "unwind", "other"}}: contracts the bot's own
    orders rest now, split by what they do to the listed contract (`sides`:
    {ticker: "yes" / "no"}, default "yes"): "rung" buys it (a YES bid on a YES
    rung, a YES ask on a NO rung), "unwind" sells it back (the at-cap and
    near-cap unwinds), "other" an order whose side does not read. None when
    the read fails."""
    out = {}
    sides = sides or {}
    try:
        client = imm._fair_reader_client()
        cursor = None
        for _ in range(60):
            q = {"status": "resting", "limit": 1000}
            if cursor:
                q["cursor"] = cursor
            r = client.get("/portfolio/orders", params=q) or {}
            for o in r.get("orders") or []:
                t = o.get("ticker")
                if t in tickers and str(o.get("client_order_id", "")).startswith(
                        imm.CLIENT_ORDER_PREFIX + "-"):
                    n = imm.order_remaining(o)
                    bc = imm.order_yes_book_cents(o)        # ("bid" | "ask", YES cents) or None
                    e = out.setdefault(t, {"n": 0.0, "rung": 0.0, "unwind": 0.0, "other": 0.0})
                    e["n"] += n
                    if bc is None:
                        e["other"] += n
                    else:
                        e["rung" if (bc[0] == "bid") == (sides.get(t, "yes") == "yes") else "unwind"] += n
            cursor = r.get("cursor")
            if not cursor or not r.get("orders"):
                break
    except Exception as e:  # noqa: BLE001
        log(f"! resting orders read failed ({e!r})")
        return None
    return out


def rest_n(rest, t):
    """Contracts resting on `t` (0 when unread or none)."""
    return ((rest or {}).get(t) or {}).get("n", 0.0)


def status_of(t, cur, rest, pos):
    """What a market is doing now: resting (its rung rests), unwinding (only a
    sell-back rests), full (it holds its cap and nothing rests), aside (the
    rung stands aside: nothing rests, not full), delisted (off the list), or
    unread (the order read failed)."""
    if t not in cur:
        return "delisted"
    if rest is None:
        return "unread"
    r = rest.get(t) or {}
    if r.get("rung", 0) > 0 or r.get("other", 0) > 0:
        return "resting"
    if r.get("unwind", 0) > 0:
        return "unwinding"
    if (pos.get(t) or {}).get("n", 0) >= (cur[t].get("size") or 1e18):
        return "full"
    return "aside"


def since_words(at, day=None):
    """'Sun 11/29 08:31 ET': when the last email read what rests (ASCII, for
    the text part)."""
    try:
        d = datetime.fromisoformat(str(at).replace("Z", "+00:00")).astimezone(imm.ET)
    except (TypeError, ValueError):
        return f"the {day} email" if day else "the last email"
    return f"{d:%a %m/%d %H:%M} ET"


def trial_stop_words(c) -> str:
    """THE TRIAL STOP, in words: what the trial's fills hold now at cost against
    the bot's stop (incentive_mm CA_TRIAL_STOP_USD)."""
    stop = float(imm.CA_TRIAL_STOP_USD)
    held = float(c.get("tot_cost") or 0.0)
    if stop <= 0:
        return f"The trial stop is off (IMM_CA_TRIAL_STOP_USD=0); the trial's fills hold ${held:,.2f} at cost."
    return (f"The trial stop: the trial's fills hold ${held:,.2f} at cost; the bot stops every trial rung "
            f"at ${stop:,.0f}" + (" -- REACHED, no trial rung rests." if held >= stop - 0.005 else "."))


def pinned_rows(c):
    """THE MARKETS JACK ASKED ABOUT (TRIAL_PINNED), one row each: the rung now, the
    modelled rewards yesterday and since the trial started, what the fills hold at
    today's marks, and the net."""
    per = {x["t"]: x for x in c["per"]}
    cur, pos, since = c.get("cur") or {}, c.get("pos") or {}, c.get("since_rew") or {}
    out = []
    for t in c.get("pinned") or []:
        x, lst, p = per.get(t) or {}, cur.get(t) or {}, pos.get(t) or {}
        e = (c.get("events") or {}).get(t) or ""
        worth = p.get("worth")
        trading = 0.0 if not p.get("n") else (None if worth is None else worth - p["cost"])
        out.append({"t": t, "name": f"{_ev_name(c, e)}: {_mk_name(c, t)}" if e else _mk_name(c, t),
                    "rung": (f"{lst['side'].upper()} {_cents(lst['px'])} x {float(lst['size']):,.0f}"
                             if lst.get("side") else "off the list"),
                    "day": x.get("usd", 0.0),
                    "quoted": (x["quoted"] / x["cycles"]) if x.get("cycles") else None,
                    "since": since.get(t, 0.0), "n": p.get("n", 0.0), "held_side": p.get("held_side"),
                    "cost": p.get("cost", 0.0), "worth": worth, "trading": trading,
                    "net": None if trading is None else since.get(t, 0.0) + trading})
    return out


def load_store():
    try:
        with open(STORE, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return {}


def build(day, now):
    lo, hi = et_window(day)
    hi_eff = min(hi, now)
    listed, cur = listed_in(lo, hi_eff)
    spans = listed_spans()
    store = load_store()
    days = store.setdefault("days", {})
    rew = accrue(set(listed), lo, hi_eff, spans)
    fills = fills_in(set(listed) | set(cur), lo, hi_eff, spans)
    # every fill since launch, for the running position and its worth now
    launch = store.get("launch") or zs(lo)
    lo_all = datetime.fromisoformat(launch.replace("Z", "+00:00"))
    all_t = set(listed) | set(cur) | set(store.get("tickers") or [])
    if TRIAL["on"]:
        all_t |= set(TRIAL_PINNED)
    fills_all = fills_in(all_t, lo_all, now, spans)
    vals = market_values(all_t | set(fills_all))

    def side_of(t):
        # the listed contract, else the market's first fill since launch (its opening one)
        e = listed.get(t) or cur.get(t) or {}
        return e.get("side") or ((fills_all.get(t) or fills.get(t) or [{}])[0].get("side"))

    rest = resting_now(set(cur), {t: side_of(t) or "yes" for t in cur})

    per = []
    day_fill_cost = day_fill_worth = 0.0
    for t in sorted(set(listed) | set(fills)):
        e = listed.get(t) or {}
        r = rew.get(t, [0.0, 0, 0])
        sb = side_book(fills.get(t, []), side_of(t))
        per.append({"t": t, "side": e.get("side"), "px": e.get("px"), "size": e.get("size"),
                    "stop": e.get("stop"), "usd": r[0], "cycles": r[1], "quoted": r[2],
                    "fill_n": sb["bought_n"], "fill_cost": sb["bought_usd"],
                    "sold_n": sb["sold_n"], "sold_usd": sb["sold_usd"]})
        # the day's fills at today's marks: net cash out, and the net change in
        # what is held (signed, in the listed contract)
        day_fill_cost += sb["bought_usd"] - sb["sold_usd"]
        v = (vals.get(t) or {}).get("yes")
        if v is not None:
            v_side = v if sb["side"] == "yes" else 1.0 - v
            day_fill_worth += (sb["bought_n"] - sb["sold_n"]) * v_side
    pos = {}
    for t, fl in fills_all.items():
        pos[t] = side_book(fl, side_of(t), (vals.get(t) or {}).get("yes"))
    day_rew = sum(x["usd"] for x in per)
    prev_rec = days.get(str(day)) or {}
    days[str(day)] = {"rewards": round(day_rew, 4), "fill_cost": round(day_fill_cost, 4),
                      "markets": len(per), "by_ticker": {x["t"]: round(x["usd"], 4) for x in per}}
    store["launch"] = launch
    store["tickers"] = sorted(all_t)
    tot_rew = sum(v.get("rewards", 0.0) for k, v in days.items() if k <= str(day))
    tot_cost = sum(p["cost"] for p in pos.values())
    tot_worth = sum(p["worth"] or 0.0 for p in pos.values())
    tot_sold = sum(p["sold_usd"] for p in pos.values())
    day_bought_n = sum(x["fill_n"] for x in per)
    day_sold_n = sum(x["sold_n"] for x in per)
    risk = sum((e.get("size") or 0) * (e.get("px") or 0) / 100 for e in cur.values())
    n_rest = None if rest is None else sum(1 for t in cur if rest_n(rest, t) > 0)
    net_all = tot_rew + tot_worth - tot_cost
    # Each market's status now (listed now, listed yesterday, or holding), and
    # what the last email read: the newest earlier day's record (this run
    # records its own, for the next email). WATCH fires on what changed since
    # the last email, not on what already stood (Jack 2026-11-29: "Yes, only on
    # changes"; 11/26-28 read WATCH every morning on the same full markets).
    # Full = holds its cap AND rests nothing: a market whose unwind rests a
    # sell-back is working (KXDSENATESEATS-29-E45 at 7,500 of 7,500 rested its
    # ask and earned $0.70 on 11/28 while the email read "rest nothing").
    shown = sorted(set(cur) | {x["t"] for x in per} | {t for t, p in pos.items() if p.get("n", 0) > 0})
    statuses = {t: status_of(t, cur, rest, pos) for t in shown}
    if rest is not None:
        days[str(day)].update(statuses=statuses, statuses_at=zs(now))
    elif prev_rec.get("statuses"):                       # an unread read keeps the day's record
        days[str(day)].update(statuses=prev_rec["statuses"], statuses_at=prev_rec.get("statuses_at"))
    base_day = max((k for k, v in days.items() if k < str(day) and v.get("statuses")), default=None)
    base = days[base_day]["statuses"] if base_day else None
    base_at = days[base_day].get("statuses_at") if base_day else None
    when = since_words(base_at, base_day)
    full = [t for t in cur if statuses[t] == "full"]
    idle = [t for t in cur if statuses[t] == "aside"]
    if base is None:                                     # no record: every one counts as new
        new_full, new_idle, before, fresh = full, idle, [], []
    else:
        new_full = [t for t in full if base.get(t) in RESTING]
        new_idle = [t for t in idle if base.get(t) in RESTING]
        old = [t for t in full + idle if base.get(t) not in RESTING]
        before = [t for t in old if base.get(t, "delisted") != "delisted"]   # rested nothing then either
        fresh = [t for t in old if base.get(t, "delisted") == "delisted"]    # listed since

    def few(ts):
        return ", ".join(ts[:5]) + (f" (+{len(ts) - 5} more)" if len(ts) > 5 else "")

    # why: what makes the verdict (the text's "Why" line); notes: what stands
    # as it did at the last email, shown but no reason to watch
    why, why_items, notes = [], [], []
    if tot_cost - tot_worth > max(tot_rew, 0) and tot_cost - tot_worth > STOP_LOSS_USD:
        verdict = "STOP"
        why.append(f"fills since launch are down ${tot_cost - tot_worth:,.2f}, more than the "
                   f"${tot_rew:,.2f} of rewards")
        why_items.append({"kind": "stop", "loss": tot_cost - tot_worth, "rew": tot_rew})
    else:
        verdict = "KEEP"
        if day_bought_n > 0:
            why.append(f"a rung filled yesterday ({day_bought_n:,.0f} contracts"
                       + (f"; {day_sold_n:,.0f} sold back" if day_sold_n else "") + ")")
            why_items.append({"kind": "filled", "bought_n": day_bought_n, "sold_n": day_sold_n})
        elif day_sold_n > 0:
            why.append(f"{day_sold_n:,.0f} contracts were sold back yesterday")
            why_items.append({"kind": "sold", "sold_n": day_sold_n})
        if new_full:
            why.append(f"{len(new_full)} market(s) filled to their cap and rest nothing: {few(new_full)}"
                       if base is None else
                       f"{len(new_full)} market(s) that rested at the last email ({when}) rest nothing now, "
                       f"full at their cap: {few(new_full)}")
            why_items.append({"kind": "full", "tickers": new_full, "new": base is not None})
        if not cur:
            if base is None or any(s != "delisted" for s in base.values()):
                why.append("nothing is listed")
                why_items.append({"kind": "empty"})
            else:
                notes.append("nothing is listed, as at the last email")
                why_items.append({"kind": "empty", "watch": False})
        elif rest is None:
            why.append("the bot's resting orders could not be read, so what rests now is unknown")
            why_items.append({"kind": "unread"})
        if new_idle:
            why.append(f"{len(new_idle)} listed market(s) rest nothing now (the rung stands aside "
                       f"while it would not earn): {few(new_idle)}"
                       if base is None else
                       f"{len(new_idle)} market(s) that rested at the last email ({when}) stand aside now "
                       f"(the rung rests only while it would earn): {few(new_idle)}")
            why_items.append({"kind": "idle", "tickers": new_idle, "new": base is not None})
        if base is None and (new_full or new_idle):
            why.append("there is no record of what rested at the last email, so these count as new")
            why_items.append({"kind": "nobase", "watch": False})
        if before:
            bf, bi = [t for t in before if t in full], [t for t in before if t in idle]
            notes.append(f"{len(before)} market(s) rested nothing at the last email ({when}) and still rest "
                         f"nothing: " + "; ".join(s for s in (f"{len(bf)} full: {few(bf)}" if bf else "",
                                                              f"{len(bi)} standing aside: {few(bi)}" if bi else "")
                                                  if s))
            why_items.append({"kind": "before", "full": bf, "idle": bi, "watch": False})
        if fresh:
            notes.append(f"{len(fresh)} market(s) listed since the last email rest nothing yet: {few(fresh)}")
            why_items.append({"kind": "fresh", "tickers": fresh, "watch": False})
        if any(w.get("watch", True) for w in why_items):
            verdict = "WATCH"
    ends = sorted({str(e.get("stop"))[:10] for e in cur.values() if e.get("stop")})
    # for the HTML email: rewards since launch and over the 7 days before, the
    # week's daily totals, and Kalshi's names
    d7 = {str(day - timedelta(days=i)) for i in range(1, 8)}
    since_rew, prior7 = defaultdict(float), defaultdict(float)
    for k, v in days.items():
        if k > str(day):
            continue
        for t, u in (v.get("by_ticker") or {}).items():
            since_rew[t] += u
            if k in d7:
                prior7[t] += u
    prior7_days = sum(1 for k in d7 if k in days)
    trend = [(k, days[k].get("rewards", 0.0)) for k in sorted(days)
             if str(day - timedelta(days=6)) <= k <= str(day)]
    pinned = list(TRIAL_PINNED) if TRIAL["on"] else []
    events = {t: (vals.get(t) or {}).get("event") or t.rsplit("-", 1)[0]
              for t in set(since_rew) | set(pos) | set(shown) | set(pinned)}
    ev_titles = event_titles({events[t] for t in set(shown) | set(pinned)})
    disc = None
    if not TRIAL["on"]:                 # (the trial has no new-series section)
        try:
            with open(cs.DISCOVER_OUT, encoding="utf-8") as fh:
                disc = json.load(fh)
        except (OSError, ValueError):
            pass
    disc_err = None
    try:
        disc_line = discover_pointer(disc) if not TRIAL["on"] else None
    except Exception as e:  # noqa: BLE001  (the money part still goes out)
        disc_err = repr(e)
        disc_line, disc = discover_pointer(None, disc_err), None
    return {"disc_line": disc_line, "disc_err": disc_err,
            "day": str(day), "lo": lo, "hi": hi_eff, "per": per, "pos": pos, "vals": vals,
            "day_rew": day_rew, "day_fill_cost": day_fill_cost, "day_fill_worth": day_fill_worth,
            "day_bought_usd": sum(x["fill_cost"] for x in per),
            "day_sold_usd": sum(x["sold_usd"] for x in per),
            "tot_rew": tot_rew, "tot_cost": tot_cost, "tot_worth": tot_worth, "net_all": net_all,
            "tot_sold": tot_sold,
            "listed_now": len(cur), "resting_now": n_rest, "risk": risk, "ends": ends,
            "verdict": verdict, "why": why, "store": store, "launch": launch,
            "disc": disc, "why_items": why_items, "cur": cur, "statuses": statuses, "notes": notes,
            "base_day": base_day, "base_at": base_at, "when": when,
            "stopped": sorted(new_full + new_idle) if base is not None else [],
            "since_rew": dict(since_rew), "prior7": dict(prior7), "prior7_days": prior7_days,
            "pinned": pinned,
            "trend": trend, "events": events, "ev_titles": ev_titles, "fills_day": fills,
            "n_fills_day": sum(len(v) for v in fills.values()),
            "n_fills_all": sum(len(v) for v in fills_all.values()),
            "listed_ever": len(all_t)}


def render(c):
    d = datetime.strptime(c["day"], "%Y-%m-%d")
    day_net = c["day_rew"] + c["day_fill_worth"] - c["day_fill_cost"]
    bought, sold = c.get("day_bought_usd", c["day_fill_cost"]), c.get("day_sold_usd", 0.0)
    fills_txt = (f"${bought:,.2f} of fills bought" + (f" and ${sold:,.2f} sold back" if sold else "")
                 + f", {c['day_fill_worth'] - c['day_fill_cost']:+,.2f} at today's marks"
                 if bought or sold else "no fills")
    lines = [
        f"{c['verdict']}: about ${day_net:+,.2f} on {d:%a %m/%d} (ET) -- ${c['day_rew']:,.2f} of "
        f"modelled rewards on {len(c['per'])} {words()['markets']}, {fills_txt}.",
        f"Since launch ({c['launch'][:10]}): rewards ${c['tot_rew']:,.2f}, fills cost ${c['tot_cost']:,.2f}"
        + (f" net of ${c['tot_sold']:,.2f} sold back" if c.get("tot_sold") else "")
        + f", and what is held is worth ${c['tot_worth']:,.2f} now, net ${c['net_all']:+,.2f}.",
        f"Now: {c['listed_now']} listed, "
        + (f"{c['resting_now']} resting on Kalshi" if c["resting_now"] is not None else "resting orders unread")
        + f", ${c['risk']:,.0f} if every rung fills; programs end {', '.join(c['ends']) or '-'} "
          + (trial_end_words() if TRIAL["on"]
             else "(the hourly re-scan lists the next periods)."),
    ]
    if c["why"]:
        lines.append("Why " + c["verdict"] + ": " + "; ".join(c["why"]) + ".")
    elif c["verdict"] == "KEEP" and c.get("base_day"):
        lines.append(f"Nothing new since the last email ({c['when']}): no fills, and no listed market "
                     f"stopped resting.")
    if c.get("notes"):
        lines.append("Not a reason to watch: " + "; ".join(c["notes"]) + ".")
    if TRIAL["on"]:
        lines.append(trial_stop_words(c))
    if c.get("pinned"):
        lines += ["", "The markets you asked about (rewards yesterday / since the trial started; fills; net):"]
        for r in pinned_rows(c):
            q = "" if r["quoted"] is None else f", quoted {r['quoted'] * 100:.0f}% of the day"
            held = (f"holds {r['n']:,.0f} {(r['held_side'] or '?').upper()} (cost ${r['cost']:,.2f}, "
                    + (f"worth ${r['worth']:,.2f})" if r["worth"] is not None else "unpriced)")
                    if r["n"] else "no position")
            net = "unpriced" if r["net"] is None else usd(r["net"])
            name = r["name"].replace("\u2019", "'").encode("ascii", "replace").decode()   # (the task log is cp1252)
            lines.append(f"  {r['t']} ({name}): {r['rung']}; ${r['day']:,.2f}{q} / "
                         f"${r['since']:,.2f}; {held}; net {net}")
    if c.get("disc_line"):
        lines += ["", c["disc_line"]]
    lines += ["", "By market, yesterday (rewards, share of the day quoted, rung, fills; position since launch):"]
    for x in sorted(c["per"], key=lambda x: -x["usd"]):
        p = c["pos"].get(x["t"]) or {}
        q = f"{x['quoted'] / x['cycles'] * 100:.0f}%" if x["cycles"] else "-"
        rung = f"{(x['side'] or '?').upper()} {x['px']}c x{x['size']}" if x["side"] else "delisted"
        posn = (f"holds {p['n']:,.0f} {p['held_side'].upper()} (cost ${p['cost']:,.2f}, "
                f"worth ${p['worth'] or 0:,.2f})" if p.get("n") else "flat")
        fl = ", ".join(([f"{x['fill_n']:,.0f} filled (${x['fill_cost']:,.2f})"] if x["fill_n"] else [])
                       + ([f"{x['sold_n']:,.0f} sold back (${x['sold_usd']:,.2f})"]
                          if x.get("sold_n") else [])) or "no fills"
        book = (c["vals"].get(x["t"]) or {}).get("book", "")
        lines.append(f"  {x['t']:36} ${x['usd']:6.2f}  quoted {q:>4}  {rung:15} {fl}; {posn}; book {book}")
    lines += ["",
              "Rewards are the bot's own share model over the day (Kalshi pays a market only once it banks "
              "$1 in its program period; it has paid ~1.15x the model). Fills are marked at Kalshi's mid, "
              "or the settlement. The list: " + words()["list"].replace("\\", "/")]
    return "\n".join(lines)


# ---- the HTML email, laid out like the nights pilot's (send_mlb_nights_report.py)

INK, MUTED, LINE, GOOD, BAD, AMBER, BAND = ("#1f2328", "#59636e", "#d1d9e0", "#1a7f37", "#cf222e",
                                            "#9a6700", "#f6f8fa")
S_TD = f"padding:5px 8px;border-top:1px solid {LINE};font-size:13px;vertical-align:top"
S_TH = (f"padding:5px 8px;border-bottom:2px solid {LINE};font-size:12px;color:{MUTED};font-weight:600;"
        f"text-align:left")
S_BAND = f"padding:7px 8px 4px 8px;border-top:1px solid {LINE};font-size:13px;font-weight:600;background:{BAND}"
S_SMALL = f"color:{MUTED};font-size:11px"
S_P = "margin:0 0 10px 0;font-size:13px"
S_H3 = "margin:12px 0 2px 0;font-size:15px"
MAX_MARKET_ROWS = 60
STATUS_ORDER = ("resting", "unwinding", "full", "aside", "unread", "delisted")
STATUS_SHORT = {"resting": "resting", "unwinding": "unwinding", "full": "full", "aside": "standing aside",
                "unread": "orders unread", "delisted": "off the list"}
STATUS_WORDS = {"resting": "resting", "unwinding": "unwinding: a sell-back rests",
                "full": "full: holds its cap, nothing rests", "aside": "standing aside: would not earn now",
                "unread": "orders unread", "delisted": "off the list"}


def usd(x, signed=True):
    x = round(float(x), 2) + 0.0
    return f"{'+' if x >= 0 else '-'}${abs(x):,.2f}" if signed else f"${x:,.2f}"


def _esc(s):
    return _html.escape(str(s), quote=False)


def _col(x, bold=False):
    x = round(float(x), 2) + 0.0
    s = f'<span style="color:{INK if x == 0 else GOOD if x > 0 else BAD}">{usd(x)}</span>'
    return f"<b>{s}</b>" if bold else s


def _small(s):
    return f'<br><span style="{S_SMALL}">{s}</span>' if s else ""


def _tbl(head, rows):
    """A table like the nights pilot's; a row that is a string is a band
    across the table (an event's name)."""
    th = "".join(f'<th style="{S_TH}">{_esc(h)}</th>' for h in head)
    out = []
    for r in rows:
        if isinstance(r, str):
            out.append(f'<tr><td colspan="{len(head)}" style="{S_BAND}">{r}</td></tr>')
        else:
            out.append("<tr>" + "".join(f'<td style="{S_TD}">{x}</td>' for x in r) + "</tr>")
    return f'<table style="border-collapse:collapse;margin:6px 0 14px 0"><tr>{th}</tr>{"".join(out)}</table>'


def _cents(px):
    return f"{round(float(px), 2):g}c"


def _md(iso):
    d = datetime.strptime(str(iso)[:10], "%Y-%m-%d")
    return f"{d:%b} {d.day}"


def _when_html(c):
    """'Sun Nov 29, 08:31 ET': when the last email read what rests."""
    try:
        d = datetime.fromisoformat(str(c.get("base_at")).replace("Z", "+00:00")).astimezone(imm.ET)
    except (TypeError, ValueError):
        return _esc(c.get("when") or "the last email")
    return f"{d:%a %b} {d.day}, {d:%H:%M} ET"


def _ev_name(c, e):
    t = (c.get("ev_titles") or {}).get(e) or e
    return t.replace("? (", " (").rstrip("?")    # "Democratic Senate seats after 2028? (Bracketed)"


def _mk_name(c, t):
    e = (c.get("events") or {}).get(t) or ""
    name = ((c.get("vals") or {}).get(t) or {}).get("name")
    return name or (t[len(e) + 1:] if e and t.startswith(e + "-") else t)


def _by_event(c, tickers):
    """'French presidency 7, Supreme Court 2': how many of `tickers` each event has."""
    n = Counter((c.get("events") or {}).get(t) or t for t in tickers)
    return ", ".join(f"{_esc(_ev_name(c, e))} {k}" for e, k in n.most_common())


def discover_pointer(d, err=None) -> str:
    """The line that stands where the approval list was: the list, and how to
    approve, is in the IMM daily review email since 2026-12-06 (Jack: "bring
    'cheap book suggestions for you to approve' into the daily review email so
    its centralized"). NEW counts the series no review email has shown yet."""
    if err:
        return f"New far-dated series for your OK: the daily check could not be read ({err})."
    if not d:
        return ("New far-dated series for your OK: the daily check did not run "
                "(run-logs/cheap-scan/discover.json missing).")
    _cands, new, old, _out_new = cs.discover_split(d)
    return (f"New far-dated series for your OK: {len(new)} new, {len(old)} waiting at the latest check. The list, "
            f"and how to approve, is in the morning IMM daily review email now.")


def render_html(c, now=None):
    """The email's HTML page: the same numbers as render(), laid out like the
    nights pilot's email, with Kalshi's names for the markets and events."""
    now = now or datetime.now(timezone.utc)
    d = datetime.strptime(c["day"], "%Y-%m-%d")
    wd = f"{d:%a %b} {d.day}"
    per = {x["t"]: x for x in c["per"]}
    pos, vals, cur = c["pos"], c["vals"], c.get("cur") or {}
    st, events = c.get("statuses") or {}, c.get("events") or {}
    since, prior7 = c.get("since_rew") or {}, c.get("prior7") or {}
    p7 = c.get("prior7_days") or 0
    day_trading = c["day_fill_worth"] - c["day_fill_cost"]
    day_net = c["day_rew"] + day_trading
    launch = datetime.strptime(c["launch"][:10], "%Y-%m-%d")
    vcol = {"KEEP": GOOD, "WATCH": AMBER, "STOP": BAD}.get(c["verdict"], INK)
    h = [f'<div style="font-family:Segoe UI,Arial,sans-serif;color:{INK};max-width:1000px">',
         f'<h2 style="margin:0 0 4px 0;font-size:18px">{_esc(words()["title"])}: {wd} (ET)</h2>',
         f'<p style="margin:0 0 10px 0;color:{MUTED};font-size:13px">{_esc(words()["intro"])} Status: '
         f'<b style="color:{vcol}">{c["verdict"]}</b>. Day {(d - launch).days + 1} since the '
         f'{launch:%b} {launch.day} launch.</p>']

    def block(label, earned, listed, n_fills, b_usd, s_usd, b_n, s_n, rew, trading, net):
        return [label, f"{earned} / {listed}", f"{n_fills:,}",
                (f"{usd(b_usd, False)} / {usd(s_usd, False)}" + _small(f"{b_n:,.0f} / {s_n:,.0f} contracts"))
                if (b_n or s_n) else "-",
                usd(rew, False), _col(trading), _col(net, True)]

    pv = list(pos.values())
    h.append(_tbl(["", "markets earning / listed", "fills", "bought / sold back", "rewards (modelled)",
                   "trading (at today's marks)", "net"],
                  [block("Yesterday", sum(1 for x in c["per"] if x["usd"] >= 0.005), len(c["per"]),
                         c.get("n_fills_day") or 0, c.get("day_bought_usd", 0.0), c.get("day_sold_usd", 0.0),
                         sum(x["fill_n"] for x in c["per"]), sum(x["sold_n"] for x in c["per"]),
                         c["day_rew"], day_trading, day_net),
                   block(f"Since launch ({launch:%b} {launch.day})", sum(1 for v in since.values() if v >= 0.005),
                         c.get("listed_ever") or len(set(since) | set(pos)), c.get("n_fills_all") or 0,
                         sum(p["bought_usd"] for p in pv), sum(p["sold_usd"] for p in pv),
                         sum(p["bought_n"] for p in pv), sum(p["sold_n"] for p in pv),
                         c["tot_rew"], c["tot_worth"] - c["tot_cost"], c["net_all"])]))
    if c.get("trend"):
        bits = []
        for k, v in c["trend"]:
            kd = datetime.strptime(k, "%Y-%m-%d")
            s = f"{kd:%a} {kd.day} {usd(v, False)}"
            bits.append(f"<b>{s}</b>" if k == c["day"] else s)
        avg = sum(prior7.values()) / p7 if p7 else None
        h.append(f'<p style="{S_P}">Rewards a day (modelled): ' + " &middot; ".join(bits) + "."
                 + (f' Yesterday {usd(c["day_rew"], False)}, against {usd(avg, False)} a day over the '
                    f'{p7} day{"s" if p7 != 1 else ""} before.' if avg is not None else "") + "</p>")
    cnt = Counter(st.get(t, "unread") for t in cur)
    parts = [f"{cnt[k]} {STATUS_SHORT[k]}" for k in STATUS_ORDER if cnt.get(k)]
    ends = c.get("ends") or []
    ends_txt = (_md(ends[0]) if len(ends) == 1 else f"{_md(ends[0])} to {_md(ends[-1])}") if ends else "-"
    h.append(f'<p style="{S_P}"><b>Now:</b> {c["listed_now"]} markets listed'
             + (f' ({", ".join(parts)})' if parts else "")
             + f'; at most {usd(c["risk"], False)} if every listed rung filled to its size. Their reward '
               f'periods end {ends_txt}; '
             + (trial_end_words(html=True) + "</p>" if TRIAL["on"]
                else "the hourly re-scan lists each market's next period.</p>"))

    # what to watch: what changed since the last email; what stands as it did
    # then is a note below it, no reason to watch (Jack 2026-11-29: "Yes, only
    # on changes")
    when = _when_html(c)
    items, notes = [], []
    for w in c.get("why_items") or []:
        k, n = w["kind"], len(w.get("tickers") or [])
        s_, v_ = ("s", "") if n != 1 else ("", "s")              # markets rest / market rests
        if k == "stop":
            items.append(f'<b style="color:{BAD}">Fills since launch are down {usd(w["loss"], False)}, more than '
                         f'the {usd(w["rew"], False)} of rewards.</b>')
        elif k == "filled":
            items.append(f'A rung filled yesterday: {w["bought_n"]:,.0f} contracts bought'
                         + (f', {w["sold_n"]:,.0f} sold back' if w.get("sold_n") else "") + " (Fills, below).")
        elif k == "sold":
            items.append(f'{w["sold_n"]:,.0f} contracts were sold back yesterday (Fills, below).')
        elif k == "full" and w.get("new"):
            items.append(f'{n} market{s_} that rested at the last email ({when}) rest{v_} nothing now and '
                         f'{"are" if n != 1 else "is"} full: {"they hold" if n != 1 else "it holds"} the cap, so '
                         f'{"they earn" if n != 1 else "it earns"} nothing ({_by_event(c, w["tickers"])}).')
        elif k == "full":
            items.append(f'{n} market{"s are" if n != 1 else " is"} full: {"they hold" if n != 1 else "it holds"} '
                         f'the cap and nothing rests, so {"they earn" if n != 1 else "it earns"} nothing '
                         f'({_by_event(c, w["tickers"])}).')
        elif k == "idle" and w.get("new"):
            items.append(f'{n} market{s_} that rested at the last email ({when}) stand{v_} aside now: the rung '
                         f'rests only while it would earn ({_by_event(c, w["tickers"])}).')
        elif k == "idle":
            items.append(f'{n} market{"s stand" if n != 1 else " stands"} aside: the rung rests only while it '
                         f'would earn ({_by_event(c, w["tickers"])}).')
        elif k == "empty":
            (items if w.get("watch", True) else notes).append(
                "Nothing is listed." if w.get("watch", True) else "Nothing is listed, as at the last email.")
        elif k == "unread":
            items.append("The bot's resting orders could not be read, so what rests now is unknown.")
        elif k == "nobase":
            items.append("There is no record of what rested at the last email, so these count as new; from the "
                         "next email, only what changes does.")
        elif k == "before":
            m = len(w["full"]) + len(w["idle"])
            notes.append(f'{m} market{"s" if m != 1 else ""} rested nothing at the last email and still '
                         f'rest{"" if m != 1 else "s"} nothing: ' + ", ".join(
                             s for s in (f'{len(w["full"])} full ({_by_event(c, w["full"])})' if w["full"] else "",
                                         f'{len(w["idle"])} standing aside ({_by_event(c, w["idle"])})'
                                         if w["idle"] else "") if s))
        elif k == "fresh":
            notes.append(f'{n} market{s_} listed since the last email rest{v_} nothing yet '
                         f'({_by_event(c, w["tickers"])})')
    if c.get("pinned"):
        prow = []
        for r in pinned_rows(c):
            held = ((f'{r["n"]:,.0f} {(r["held_side"] or "?").upper()}'
                     + _small(f'cost {usd(r["cost"], False)}, '
                              + (f'worth {usd(r["worth"], False)}' if r["worth"] is not None else "unpriced")))
                    if r["n"] else "none")
            prow.append([_esc(r["name"]) + _small(_esc(r["t"])), _esc(r["rung"]),
                         usd(r["day"], False) + (_small(f'quoted {r["quoted"] * 100:.0f}% of the day')
                                                 if r["quoted"] is not None else ""),
                         usd(r["since"], False), held,
                         _col(r["trading"]) if r["trading"] is not None else "-",
                         _col(r["net"], True) if r["net"] is not None else "-"])
        h.append(f'<h3 style="{S_H3}">The markets you asked about</h3>')
        h.append(_tbl(["market", "rung now", "rewards yesterday", "since the trial started", "held",
                       "trading (at today's marks)", "net"], prow))
    h.append(f'<h3 style="{S_H3}">What to watch</h3>')
    if items:
        h.append('<ul style="margin:4px 0 12px 0;padding-left:20px;font-size:13px">'
                 + "".join(f'<li style="margin:2px 0">{i}</li>' for i in items) + "</ul>")
    elif c.get("base_day") and c["verdict"] == "KEEP":
        h.append(f'<p style="{S_P}">Nothing new since the last email ({when}): no fills, and no listed market '
                 f'stopped resting.</p>')
    else:
        h.append(f'<p style="{S_P}">Nothing: every listed market rests its rung, and nothing filled.</p>')
    if notes:
        h.append(f'<p style="margin:0 0 10px 0;color:{MUTED};font-size:12px">Not a reason to watch: '
                 + "; ".join(notes) + ".</p>")

    # by event: every market since launch, folded into its event
    ev = defaultdict(lambda: {"listed": Counter(), "day": 0.0, "prior7": 0.0, "since": 0.0, "cost": 0.0,
                              "worth": 0.0, "held": 0, "traded": False})
    for t in set(since) | set(pos) | set(per) | set(cur):
        r = ev[events.get(t) or t.rsplit("-", 1)[0]]
        if t in cur:
            r["listed"][st.get(t, "unread")] += 1
        r["day"] += (per.get(t) or {}).get("usd", 0.0)
        r["prior7"] += prior7.get(t, 0.0)
        r["since"] += since.get(t, 0.0)
        p = pos.get(t)
        if p:
            r["cost"] += p["cost"]
            r["worth"] += p["worth"] or 0.0
            r["held"] += 1 if p.get("n", 0) > 0 else 0
            r["traded"] = True
    active = sorted((e for e, r in ev.items() if r["listed"] or r["held"] or r["day"] >= 0.005),
                    key=lambda e: (-ev[e]["since"], e))
    earlier = [e for e in ev if e not in active]

    def ev_cells(name, r, n_listed=None):
        lst = sum(r["listed"].values()) if n_listed is None else n_listed
        trading = r["worth"] - r["cost"]
        how = ", ".join(f"{r['listed'][k]} {STATUS_SHORT[k]}" for k in STATUS_ORDER if r["listed"].get(k))
        return [name,
                (f"{lst}" + _small(how)) if lst else "-" + _small("off the list"),
                usd(r["day"], False), usd(r["prior7"] / p7, False) if p7 else "-", usd(r["since"], False),
                (usd(r["cost"], False) + _small(f'worth {usd(r["worth"], False)} now, in {r["held"]} '
                                                f'market{"s" if r["held"] != 1 else ""}')) if r["held"] else "-",
                _col(trading) if r["traded"] else "-", _col(r["since"] + trading, True)]

    rows = [ev_cells(_esc(_ev_name(c, e)) + _small(_esc(e)), ev[e]) for e in active]
    if earlier:
        agg = {"listed": Counter(), "held": 0, "traded": any(ev[e]["traded"] for e in earlier)}
        for k in ("day", "prior7", "since", "cost", "worth"):
            agg[k] = sum(ev[e][k] for e in earlier)
        rows.append(ev_cells(f'{len(earlier)} earlier event{"s" if len(earlier) != 1 else ""}'
                             + _small("off the list, nothing held"), agg))
    # All = the top table's own totals (the events split the store's per-market
    # rewards, each rounded to 4 places, so their sum can differ by a cent)
    tot = {"listed": Counter(), "held": sum(ev[e]["held"] for e in ev), "traded": bool(pos),
           "day": c["day_rew"], "prior7": sum(ev[e]["prior7"] for e in ev), "since": c["tot_rew"],
           "cost": c["tot_cost"], "worth": c["tot_worth"]}
    for e in ev:
        tot["listed"].update(ev[e]["listed"])
    rows.append(ev_cells("<b>All</b>", tot))
    h.append(f'<h3 style="{S_H3}">By event</h3>')
    h.append(_tbl(["event", "markets listed", "rewards yesterday", "a day, the 7 days before",
                   "rewards since launch", "held: cost", "trading (at today's marks)", "net since launch"], rows))

    # the day's fills, in the listed contract's terms
    frows = []
    for t, fl in (c.get("fills_day") or {}).items():
        side = (pos.get(t) or {}).get("side") or (fl[0]["side"] if fl else "yes")
        v = (vals.get(t) or {}).get("yes")
        mark = None if v is None else (v if side == "yes" else 1.0 - v) * 100.0
        for x in fl:
            bought = x["side"] == side
            px = x["px"] if bought else 100.0 - x["px"]
            frows.append((float(x.get("ts") or 0), t, bought, side, px, x["n"], mark))
    if frows:
        h.append(f'<h3 style="{S_H3}">Fills yesterday</h3>')
        h.append(_tbl(["ET", "market", "", "price", "contracts", "$", "now"], [
            [datetime.fromtimestamp(ts_, imm.ET).strftime("%H:%M"),
             _esc(_mk_name(c, t)) + _small(_esc(_ev_name(c, events.get(t) or "")) + " &middot; " + _esc(t)),
             f'{"bought" if bought else "sold back"} {side.upper()}', _cents(px), f"{n:,.0f}",
             usd(n * px / 100.0, False), _cents(mark) if mark is not None else "-"]
            for ts_, t, bought, side, px, n, mark in sorted(frows)]))
    else:
        h.append(f'<p style="{S_P}">No fills yesterday.</p>')

    # every market: listed now, listed yesterday, or holding a position
    order = {e: i for i, e in enumerate(active)}
    mk = sorted(set(cur) | set(per) | {t for t, p in pos.items() if p.get("n", 0) > 0},
                key=lambda t: (order.get(events.get(t), len(order)), events.get(t) or "",
                               STATUS_ORDER.index(st.get(t, "delisted")), -(per.get(t) or {}).get("usd", 0.0),
                               -since.get(t, 0.0), t))
    mrows, last_e = [], None
    stopped = set(c.get("stopped") or [])                 # rested at the last email, rest nothing now
    for t in mk[:MAX_MARKET_ROWS]:
        e = events.get(t) or ""
        if e != last_e:
            n_e = sum(1 for u in mk if (events.get(u) or "") == e)
            mrows.append(f'{_esc(_ev_name(c, e))} <span style="{S_SMALL};font-weight:400">{n_e} '
                         f'market{"s" if n_e != 1 else ""}</span>')
            last_e = e
        x, lst, s = per.get(t) or {}, cur.get(t) or {}, st.get(t, "delisted")
        side, px, size = lst.get("side") or x.get("side"), lst.get("px", x.get("px")), lst.get("size", x.get("size"))
        rung = (f"{side.upper()} {_cents(px)} x {float(size or 0):,.0f}" if side and px is not None and s != "delisted"
                else "-") + _small(STATUS_WORDS.get(s, s)
                                   + (f' <b style="color:{AMBER}">since the last email</b>' if t in stopped else ""))
        q = f"quoted {x['quoted'] / x['cycles'] * 100:.0f}% of the day" if x.get("cycles") else "not quoted"
        p = pos.get(t) or {}
        worth = p.get("worth")
        if p.get("n", 0) > 0:
            held = (f'{p["n"]:,.0f} {p["held_side"].upper()}'
                    + _small(f'cost {usd(p["cost"], False)}, '
                             + (f'worth {usd(worth, False)}' if worth is not None else "unpriced")))
        else:
            held = "flat" if p else "-"
        trading = None if (not p or (worth is None and p.get("n", 0) > 0)) else (worth or 0.0) - p["cost"]
        book = (vals.get(t) or {}).get("book")
        mrows.append([_esc(_mk_name(c, t)) + _small(_esc(t) + (f" &middot; book {_esc(book)}" if book else "")),
                      rung, (usd(x.get("usd", 0.0), False) + _small(q)) if x else "-",
                      usd(since.get(t, 0.0), False), held, _col(trading) if trading is not None else "-",
                      _col(since.get(t, 0.0) + (trading or 0.0))])
    h.append(f'<h3 style="{S_H3}">Markets</h3>')
    h.append(_tbl(["market", "rung now", "rewards yesterday", "since launch", "held",
                   "trading (at today's marks)", "net since launch"], mrows))
    if len(mk) > MAX_MARKET_ROWS:
        h.append(f'<p style="{S_SMALL}">{len(mk) - MAX_MARKET_ROWS} more markets not shown.</p>')

    if TRIAL["on"]:
        h.append(f'<p style="{S_P}">{_esc(trial_stop_words(c))}</p>')
    if c.get("disc_line"):
        h.append(f'<p style="{S_P}">{_esc(c["disc_line"])}</p>')
    h.append(f'<p style="margin:12px 0 0 0;color:{MUTED};font-size:12px">Rewards are the bot\'s own share model '
             f'over the day (cycle log est_frac x pool, gaps capped at 15 min), not Kalshi\'s credit: Kalshi pays '
             f'a market only once it banks $1 in its program period, and it has paid ~1.15x the model. Fills are '
             f'marked at Kalshi\'s mid now, or the settlement; trading is what is held now less what it cost, net '
             f'of what was sold back, and net since launch adds the rewards since launch. The list: '
             f'{_esc(words()["list"])}</p></div>')
    return "\n".join(h)


def subject(c):
    d = datetime.strptime(c["day"], "%Y-%m-%d")
    trading = c["day_fill_worth"] - c["day_fill_cost"]
    nf = c.get("n_fills_day") or 0
    fills = f"trading {usd(trading)} on {nf} fill{'s' if nf != 1 else ''}" if nf else "no fills"
    return (f"{words()['title']}, {d:%a %b} {d.day}: {usd(c['day_rew'] + trading)} net (rewards "
            f"{usd(c['day_rew'], False)} modelled, {fills}) -- {c['verdict']}; since launch {usd(c['net_all'])}")


# THE EMAIL IS RETIRED, THE RUN IS NOT (Jack 2026-12-28: "Do 2-11"; R-261227-06, the retirement
# R-261219-03 printed this monitor in the daily review for). The plan said to disable the task.
# That would also have stopped what the task's run keeps for others: cheap_report.json (the review's cheap-side row and monitor table read it) and,
# in the same task, cheap_scan.py --discover (the review's section 6d).
# The foot traffic trial's email (--trial) is another email and still sends.
# So the scheduled run still builds everything and keeps its store and its day marker; it only
# sends no email. A run by hand (--test, --day) still sends. IMM_CHEAP_REPORT_EMAIL=1 sends the scheduled one again.
def email_retired() -> bool:
    return os.environ.get("IMM_CHEAP_REPORT_EMAIL", "0").strip() != "1"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--test", action="store_true", help="send now regardless of the sent-marker; no marker")
    ap.add_argument("--dry", action="store_true", help="build and print only; no email, marker or store")
    ap.add_argument("--day", help="ET day to report (YYYY-MM-DD); default yesterday")
    ap.add_argument("--html", metavar="FILE", help="also write the email's HTML page to FILE")
    ap.add_argument("--trial", action="store_true",
                    help="THE FOOT TRAFFIC LONGSHOT TRIAL's email (its own list, history, store, marker)")
    args = ap.parse_args(argv)
    global STORE, HISTORY
    if args.trial:
        TRIAL["on"] = True
        STORE, HISTORY = TRIAL_STORE, TRIAL_HISTORY
    w = words()
    slr.low_priority()
    now = datetime.now(timezone.utc)
    today_et = now.astimezone(imm.ET).date()
    day = datetime.strptime(args.day, "%Y-%m-%d").date() if args.day else today_et - timedelta(days=1)
    marker = os.path.join(imm.STATUS_DIR, f"{w['marker']}{today_et}.marker")
    if not (args.test or args.dry or args.day) and os.path.exists(marker):
        log(f"{w['log']} already sent for {today_et}; exiting")
        return 0
    c = build(day, now)
    text, subj = render(c), subject(c)
    try:
        page = render_html(c, now)
    except Exception as e:  # noqa: BLE001  (the text email still goes out)
        log(f"! HTML email not built ({e!r}); the text part goes alone")
        page = None
    log(f"{w['log']}: " + subj + "\n" + text)
    if args.html and page:
        with open(args.html, "w", encoding="utf-8") as fh:
            fh.write(page)
        log(f"{w['log']} HTML: {args.html}")
    if args.dry:
        return 0
    try:
        tmp = STORE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(c["store"], fh, indent=1, sort_keys=True)
        os.replace(tmp, STORE)
    except OSError as e:
        log(f"! {os.path.basename(STORE)} not written ({e!r})")
    if not (args.test or args.day or args.trial) and email_retired():
        log(f"{w['log']} NOT SENT: retired 2026-12-28 (R-261227-06), the daily review prints this monitor. "
            "The store and the day marker are kept. IMM_CHEAP_REPORT_EMAIL=1 sends it again; --test sends one now")
    else:
        alerter = imm.Alerter(w["tag"], live=True)
        if not alerter.enabled:
            log(f"cannot send {w['log']}: alert credentials not configured")
            return 1
        attempts = 1 if args.test else 8
        ok = False
        for attempt in range(1, attempts + 1):
            ok = alerter.send_message(text, subject=("[TEST] " if args.test else "") + subj, html=page)
            if ok:
                break
            log(f"{w['log']} send attempt {attempt}/{attempts} failed; retry 5min")
            if attempt < attempts:
                time.sleep(300)
        log(f"{w['log']} send: {'ok' if ok else 'FAILED'}")
        if not ok:
            return 1
    if not (args.test or args.day):
        try:
            with open(marker, "w") as fh:
                fh.write(now.isoformat())
        except OSError as e:
            log(f"! sent-marker not written ({e!r}); a re-run today would send again")
        cutoff = today_et - timedelta(days=7)
        for old in glob.glob(os.path.join(imm.STATUS_DIR, w["marker"] + "*.marker")):
            name = os.path.basename(old)[len(w["marker"]):-len(".marker")]
            try:
                if datetime.strptime(name, "%Y-%m-%d").date() < cutoff:
                    os.remove(old)
            except (ValueError, OSError):
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
