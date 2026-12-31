#!/usr/bin/env python3
r"""send_comp_lead_monitor.py -- the daily complement-lead and hedge email
(Jack 2026-10-29: "I mean just a daily status email report on this
mechanism").

THE MECHANISM (incentive_mm COMP_LEAD_MODE / COMP_HEDGE_MODE, a042520): in an
event Kalshi marks mutually exclusive, a side whose own book sits far behind
the price its sibling markets imply LEADS with one rung of target/5 (200) at
the cheapest price that takes ~95% of that side's reward score -- the sell
side in any family, the buy side in two-market election pairs. A lead that
fills is hedged on its siblings once the set locks a profit; an order resting
ahead of a lead was fought to a 5c stop, from 2026-10-30 only once it left
the lead under half of its side (Jack: "Hold at one half"), and since
2026-11-01 never: a lead stays where it rests (Jack: "Yes, hold always"),
unless it keeps under 1% of its side there: since 2026-12-03 it then moves up
to join the side's best price, never ahead of it (Jack: "join top").

Since 2026-10-29 (Jack: "1 and 2") every maker fill that opens a position
in such an event, or on a threshold ladder ("above X" strikes of one
number), is locked the same way once the hedge clears 2c a contract after
fees (a lead's fill: any floor), and ladder strikes lead off their
neighbours' books. The hedge legs are resting MAKER orders only (Jack:
"Don't be a taker, only maker"), cancelled once the lock completes or the
job ends.

Since 2026-10-29 (Jack: "since I have a fair we should be willing to come in
above the wall with up to 200 contracts") weekend rain's sides also lead off
its MODEL FAIR (incentive_mm FAIR_LEAD_MODE): 200 at the cheapest price that
takes ~95% of the side, at least FAIR_LEAD_MARGIN_C inside the fair (10c,
then 5c from 2026-10-30: "be willing to go to 5c of the model if
necessary"). Those log `fair lead`
lines, get their own section, and their fills ride as inventory (nothing
hedges a city's market), so they never count toward the hedge verdict.
Since 2026-10-30 (Jack: "Yes, extend it") the Vercel family leads off its
fair the same way; a Vercel strike's fill is a ladder strike's, so it opens
a lock job off the other strikes like any lead fill there. So does the
OpenRouter weekly (KXTOKENUSE, Jack: "Yes, add it"), whose leads log `off`
for OpenRouter's 00:00Z publish and come back once the new day is read --
out of the bot's list since 2026-10-31 (Jack: "Pull it back"), so the
email names the families the bot leads now and any that led on the day.

ONE EMAIL per ET day (the day before), the money first, in plain words
(Jack 2026-10-30: "clean up this email and make it clear the takeaway";
2026-10-31: "make it succinct and clearer"; 2026-12-01: "make this email
more clear. what's the lifetime PnL of leads? how has it trended, maybe a
chart? how does it perform by family? which events / families need to be
pulled, etc"):
  subject     "IMM leads MM/DD: net +$N (rewards +$R, K fills +$F[, hedges
              +$H]) | lifetime +$L since MM/DD[ | pull X, Y] | VERDICT[: the
              reason in a few words]", whole dollars
  a lead      what it is, in one sentence
  THE RECORD  every day since 10/28 from a ledger (STATUS_DIR/lead_ledger/
              <ET day>.json, one a day: this run writes its day, and rebuilds
              up to LEDGER_FILL_MAX missing ones from the bot's files), each
              day valued again this morning -- fills at the settlement, else
              the dashboard's to-date mark: the day / 7 days / 30 days /
              lifetime, a chart of the running totals over each day's net
              (inline PNG), what to PULL (a family or series still leading
              that lost $25+ in the last 14 days on 2+ days, no one day 75%+
              of it, and is down for life; the IMM_LEAD_OFF_SERIES value that
              does it) and WATCH, every family, the events that lost most,
              and the lead sources (complement / book / model fair)
  NEW FAMILY SHAPES ASKING TO LEAD  (Jack 2026-12-17: "give me a leads email
              alert when a new family shape wants to lead, with a
              recommendation") the series the opt-in rule stopped since the
              report day began (imm_lead_asks: the bot's "takes none -- a new
              family" lines), by shape, each with OPT IN / WAIT / KEEP OFF and
              why, and the IMM_LEAD_NEW_FAMILY_OK value that opts the OPT INs
              in. A shape asking for the first time is NEW: the section then
              leads the email and the subject says "| N new shapes ask to lead
              (K opt in)"; shapes shown before sit below the record
  THE DAY     the sections below, for the report's day
  NET         one sum: the reward the led markets accrued during their lead
              hours (the bot's own hourly estimate over the lead spans,
              imm_reward_recon's cache; Kalshi pays ~1.15x it) + the fills
              at a lead at the latest marks (the biggest named) + the
              completed locks ("hedges" in the email)
  needs a look  each verdict reason, naming the market and what is left
              (PROBLEM: Kalshi refused a hedge order, or a lock that gave up
              with legs traded or has been half done for over
              HEDGE_STUCK_SECS can lose LOCK_PROBLEM_USD ($10) or more as it
              stands (Jack 2026-10-30: "Yes, size-aware" -- 10/29's
              12-contract lock read PROBLEM at -$2.68); WATCH: such a lock
              that can lose less, or a complement-lead fill that opened no
              lock job). Then FYI lines: a lead fill whose watch ended
              unhedged, and why -- its hedge orders rested and never filled,
              or no hedge ever reached break-even (Jack 2026-11-02: "Yes,
              reword them": it had read PROBLEM, though a fill the market has
              moved against is just what the lock declines to lock at a
              loss); a half-done lock whose markets have all settled, at its
              final dollars and what its filled legs added or cost against
              the fill alone (11/01's "-$46.48, its worst case" was $19.38
              better than the fill alone) -- 10/30's WATCH named one that had
              settled the day before; and the lock jobs in flight (those read
              WATCH most days until 2026-10-31)
  by source   complement / fair: sides and markets led, reward, fills
  fills       every fill at a lead (partial fills at one price as one),
              biggest first, at the bot's latest mark or the settlement, and
              what became of it (hedged, a hedge resting, none; a fair
              lead's rides to settlement). A fill is a lead's when the order
              it filled was set at that price while its side led and was our
              front order on that side, off the bot's own orders rows (Jack
              2026-11-01: "Do this task here: Count every lead fill in the
              leads email"): the bot moves a lead by an amend without always
              logging a new lead line, so the logged price alone missed most
              of them (10/28-11/01: 493 of ~1,270 weekend-rain contracts)
  top earners the markets that earned most while leading
  orders in front of a lead  (Jack 2026-10-30: "Daily email report on
              leads", after "Hold at one half") every time an order rested
              AHEAD of a resting lead, off the bot's own book_depth rows (each
              cycle's book with our resting orders): what the lead kept of its
              side where it rested (the bot's _side_share, at the last cycle
              before it acted) and what the bot did, against the hold bar of
              the time -- held (it kept the bar and stayed), fought (under
              the bar: it re-led nearer the model), joined (it kept under
              1% of its side and moved up to the side's best price: the
              bot's JOIN THE TOP rule since 2026-12-03; its own line since
              Jack 2026-12-31: "Yes"), chased (it moved up while it kept
              the bar: the old 95% bar's habit, none expected since
              c06a4f7, and since the hold-always rule any other move up),
              stayed under the bar (the order sat at or past the lead's
              cap), moved down, stopped resting; then the sides most orders
              stood ahead of
  hedges on other fills  every other fill watched for a lock: locked (and
              the dollars), unwound by the bot first, or left as inventory
  counts, then the top LIST_TOP leads by event of each kind (those that
              led LIST_MIN_HOURS or earned LIST_MIN_USD; one line an event)

SOURCES, read-only: the bot's day logs (incentive-mm-*.log), fills_ /
comp_hedge_ / selection_snapshot_ / settlements_ / orders_<UTC date>.jsonl
(the led markets' orders rows only, from a day before the window),
comp_hedge_jobs.json, reward_est_hourly_cache.json, the newest
marks_<date>.jsonl's tail and book_depth/book_depth_<UTC date>_<run>.jsonl.gz
(a day's is ~0.5 GB, scanned as bytes in ~1-2 min); for THE RECORD its
lead_ledger, the settlements since 10/28, the newest position snapshot and the
dashboard's markets_meta.json (imm_quoted_windows.now_values). Day files are
read plain or .gz (imm_logfiles). No Kalshi reads, no orders; the files it
writes are its ledger day (not with --dry) and, once the scheduled email is
out, the shapes it showed asking (lead_asks.json). Imports
imm_quote_gaps first, like the other morning emails, so the launcher env and
the alert credentials apply.

USAGE:
  python send_comp_lead_monitor.py                   # the scheduled daily run
  python send_comp_lead_monitor.py --dry             # build + print, send nothing
  python send_comp_lead_monitor.py --test            # send now, ignore the marker
  python send_comp_lead_monitor.py --day 2026-10-29  # a specific ET day
Scheduled daily as "KL imm comp lead" (register_imm_comp_lead.ps1), 07:55 ET.
Sends every morning, so a silent day is distinguishable from a broken task.
All console output is ASCII (the task console is cp1252).
"""
import argparse
import ctypes
import glob
import gzip
import html as _html
import json
import os
import re
import statistics
import sys
import time
import zlib
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_quote_gaps as _gaps  # noqa: F401,E402  (import side effects)
import imm_logfiles  # noqa: E402  (plain or .gz day files: retention compresses at 35 days)
import imm_lead_asks  # noqa: E402  (new family shapes asking to lead, 2026-12-17)
import incentive_mm as imm  # noqa: E402
from incentive_mm import log  # noqa: E402

LOOKBACK_SECS = 6 * 3600        # day-log read starts this far before the window
HEDGE_STUCK_SECS = 3600         # an open job part-hedged this long needs a look...
LOCK_PROBLEM_USD = 10.0         # ...a PROBLEM when it can lose this much as it stands (or
                                # cannot be priced), else a WATCH; a lock that gave up too
LEVELS = ("OK", "WATCH", "PROBLEM")
SETTLE_LOOKBACK_SECS = 2 * 86400    # settlements read this far before the day: a lock
                                # job lives 48h, its markets may settle the day before
HOURLY_CACHE_FILE = "reward_est_hourly_cache.json"   # in STATUS_DIR (imm_reward_recon)
MARKS_TAIL_BYTES = 4_000_000    # the newest marks file's tail: every position's last mark
TOP_EARNERS = 5                 # TOP EARNERS lists this many markets
LIST_MIN_HOURS = 0.5            # LEADS BY EVENT lists a lead that led this long...
LIST_MIN_USD = 0.05             # ...or earned this much while leading
LIST_TOP = 3                    # ...the top this many events of each kind, by reward
BOOK_DEPTH_SUBDIR = "book_depth"    # in STATUS_DIR: the bot's book_depth sink
AHEAD_LIST = 3                  # ORDERS IN FRONT lists the sides most orders stood ahead of
ORDERS_LOOKBACK_SECS = 86400    # orders rows read this far before the window: a lead's
                                # order placed the day before still rests in it
LEAD_GAP_SECS = 600             # lead spans this close count as one (a restart's handover:
                                # the banner ends them, the rung rests on until relogged)
# c06a4f7 live (Jack 2026-10-30: "Hold at one half"): before it a lead fought
# any order that cost it 5% of its side
HOLD_HALF_SINCE = datetime(2026, 10, 31, 3, 6, 46, tzinfo=timezone.utc).timestamp()
HALF_BAR = 0.5                  # the hold bar from HOLD_HALF_SINCE to HOLD_ALWAYS_SINCE
# 89b956f live (Jack 2026-11-01: "Yes, hold always"; run e07e312c): before it
# a lead fought any order that left it under half of its side
HOLD_ALWAYS_SINCE = datetime(2026, 11, 1, 16, 7, 43, tzinfo=timezone.utc).timestamp()
# 5c62511 live (Jack 2026-12-03: "dont re-lead but join top"; run 361ea2a9):
# before it a lead that kept next to nothing held, or re-led ahead at zero
JOIN_TOP_SINCE = datetime(2026, 12, 3, 1, 38, 26, tzinfo=timezone.utc).timestamp()

_LEAD = re.compile(
    r"^(\S+ \S+)Z \[IMM\] (comp|fair) lead( \(dry\))? (\S+) (bid|ask): (\d+) @ (\d+)c, "
    r"(?:ahead of|held(?: at the cap)?, (?:with|behind)) its own (\d+)c; (.+?) "
    r"(?:implies|imply) (-?\d+)c")
_OFF = re.compile(r"^(\S+ \S+)Z \[IMM\] (?:comp|fair) lead(?: \(dry\))? (\S+) (bid|ask): "
                  r"off -- ")
_GROUPS = re.compile(r"^(\S+ \S+)Z \[IMM\] comp lead: (\d+) mutually exclusive "
                     r"event\(s\) grouped, (\d+) of them two-market")
_BANNER = re.compile(r"^(\S+ \S+)Z === incentive_mm")


def low_priority() -> None:
    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.SetPriorityClass(k32.GetCurrentProcess(), 0x40)      # IDLE_PRIORITY_CLASS
    except Exception:
        pass


def _ts(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def day_window(day) -> tuple:
    """[00:00 ET, next 00:00 ET) of an ET date, as UTC epoch seconds."""
    a = imm.ET.localize(datetime(day.year, day.month, day.day))
    b = imm.ET.localize(datetime(day.year, day.month, day.day) + timedelta(days=1))
    return a.timestamp(), b.timestamp()


def utc_dates(a_ts: float, b_ts: float) -> list:
    d = datetime.fromtimestamp(a_ts, timezone.utc).date()
    last = datetime.fromtimestamp(b_ts - 1, timezone.utc).date()
    out = []
    while d <= last:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def day_log_lines(a_ts: float):
    """Lines of every day log that can hold the window, oldest file first."""
    for fn in sorted(glob.glob(os.path.join(imm.STATUS_DIR, "incentive-mm-*.log"))):
        try:
            if os.path.getmtime(fn) < a_ts - LOOKBACK_SECS:
                continue
        except OSError:
            continue
        with open(fn, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                yield line


def jsonl_rows(prefix: str, a_ts: float, b_ts: float):
    """Rows of STATUS_DIR/<prefix>_<UTC date>.jsonl covering the window."""
    for d in utc_dates(a_ts, b_ts):
        try:
            with imm_logfiles.open_text(imm_logfiles.resolve(
                    os.path.join(imm.STATUS_DIR, f"{prefix}_{d}.jsonl"))) as fh:
                for line in fh:
                    try:
                        yield json.loads(line)
                    except ValueError:
                        continue
        except OSError:
            continue


def row_ts(r: dict) -> float:
    v = r.get("ts")
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def parse_leads(lines, a_ts: float, b_ts: float) -> dict:
    """{(ticker, side): {"spans": [[start, end], ...], "px", "best", "implied",
    "who", "dry", "open", "kind", "notes", "all_spans"}} for the window from
    the day-log lines (kind "comp" or "fair"; "notes" [(ts, YES cents or None
    for off)] and "all_spans" (unclipped) lookback included, oldest first). A
    restart banner closes every open lead (a new process logs its leads
    afresh)."""
    leads: dict = {}
    groups = None
    for line in lines:
        m = _LEAD.match(line)
        if m:
            ts = _ts(m.group(1))
            if ts >= b_ts:
                continue
            key = (m.group(4), m.group(5))
            ld = leads.setdefault(key, {"spans": [], "open": None, "pxs": [], "notes": []})
            if ld["open"] is None:
                ld["open"] = ts
            ld["notes"].append((ts, int(m.group(7))))
            if a_ts <= ts:
                ld["pxs"].append(int(m.group(7)))
            ld.update(px=int(m.group(7)), best=int(m.group(8)), who=m.group(9),
                      implied=int(m.group(10)), dry=bool(m.group(3)), size=int(m.group(6)),
                      kind=m.group(2))
            continue
        m = _OFF.match(line) or _BANNER.match(line)
        if m:
            ts = _ts(m.group(1))
            if ts >= b_ts:
                continue
            keys = ([(m.group(2), m.group(3))] if m.re is _OFF
                    else [k for k, v in leads.items() if v["open"] is not None])
            for key in keys:
                ld = leads.get(key)
                if ld and m.re is _OFF:
                    ld["notes"].append((ts, None))
                if ld and ld["open"] is not None:
                    ld["spans"].append([ld["open"], ts])
                    ld["open"] = None
            continue
        m = _GROUPS.match(line)
        if m and _ts(m.group(1)) < b_ts:
            groups = (int(m.group(2)), int(m.group(3)))
    out = {}
    for key, ld in leads.items():
        raw = [list(sp) for sp in ld["spans"]] + (
            [[ld["open"], b_ts]] if ld["open"] is not None else [])
        spans = [[max(s, a_ts), min(e, b_ts)] for s, e in raw if e > a_ts]
        spans = [sp for sp in spans if sp[1] > sp[0]]
        if spans:
            out[key] = dict(ld, spans=spans, all_spans=raw,
                            leading_at_end=ld["open"] is not None)
    return {"leads": out, "groups": groups}


def _book_side(f: dict) -> str:
    """The side of our book a fill row's order rested on."""
    return f.get("our_book_side") or (
        "bid" if (f.get("side") == "yes") == (f.get("action") == "buy") else "ask")


def _lead_px_then(ld: dict, ts: float) -> set:
    """A lead's prices in effect at `ts`: each one logged from 10 min before
    it to a minute after, and the last one before it (the day's last price
    for a lead that carries no notes)."""
    notes = ld.get("notes")
    if not notes:
        return {ld["px"]} if ld.get("px") is not None else set()
    before = [n for n in notes if n[0] <= ts + 60]
    out = {px for t, px in before if t >= ts - 600 and px is not None}
    last = next((px for _t, px in reversed(before) if px is not None), None)
    if last is not None:
        out.add(last)
    return out


def order_rows(tickers: set, a_ts: float, b_ts: float) -> list:
    """The orders sink's rows (place / amend / cancel / gone / reject /
    uncertain) of `tickers`, from ORDERS_LOOKBACK_SECS before the window to
    its end, oldest first. A line is parsed only when it names one of them
    (a day's file runs ~200 MB)."""
    out = []
    for d in utc_dates(a_ts - ORDERS_LOOKBACK_SECS, b_ts):
        try:
            fh = imm_logfiles.open_text(imm_logfiles.resolve(
                os.path.join(imm.STATUS_DIR, f"orders_{d}.jsonl")))
        except OSError:
            continue
        with fh:
            for line in fh:
                i = line.find('"ticker": "')
                if i < 0:
                    continue
                j = line.find('"', i + 11)
                if line[i + 11:j] not in tickers:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("order_id"):
                    out.append(r)
    out.sort(key=row_ts)
    return out


def lead_fills(fills: list, leads: dict, orders=None) -> list:
    """Our maker fills on a side's LEAD order while it led.

    With `orders` (the led markets' orders rows: order_rows), a fill counts
    when the order it filled was set at that price -- placed or amended
    there -- while its side led, and no other order of ours on that side
    rested at a better price. The bot moves a lead by an amend without
    always logging a new lead line (KXRAINELECTION-03NOV26-IND's bid, logged
    at 30c, went to 32c and was swept, 200 @ 32c), and a lead can rest
    merged with its side's anchored rung (300 lots) or trimmed by the
    event's room, so neither the logged price nor the lead's size finds them
    all. A fill on an order the rows do not hold, and every fill without
    `orders`, counts at a lead price logged around it (_lead_px_then). A
    profit lock leg's fill never counts. `fills` may reach back before the
    window: those only retire the orders they filled out."""
    hist: dict = defaultdict(list)         # order id -> [(ts, kind, YES cents)]
    size: dict = {}                        # order id -> its size (a place's, an amend's total)
    expires: dict = {}
    by_side: dict = defaultdict(set)       # (ticker, side) -> order ids
    for r in orders or ():
        oid, kind = r["order_id"], r.get("kind")
        hist[oid].append((row_ts(r), kind, r.get("price_cents")))
        if kind in ("place", "uncertain"):
            size[oid] = float(r.get("count") or 0)
            if r.get("expiration_ts"):
                expires[oid] = float(r["expiration_ts"])
        elif kind == "amend":
            size[oid] = float(r.get("total_count") or r.get("count") or 0)
        if r.get("ticker") and r.get("book_side"):
            by_side[(r["ticker"], r["book_side"])].add(oid)
    filled: dict = defaultdict(list)       # order id -> [(ts, count)]
    for f in fills:
        if f.get("order_id"):
            filled[f["order_id"]].append((row_ts(f), float(f.get("count") or 0)))

    def resting_px(oid: str, ts: float):
        """Where order `oid` rested at `ts` (YES cents), or None: not placed
        yet, cancelled, gone, expired or filled out."""
        rows = [h for h in hist.get(oid, ()) if h[0] <= ts]
        if not rows or rows[-1][1] not in ("place", "amend", "uncertain"):
            return None
        if expires.get(oid, float("inf")) <= ts:
            return None
        if sum(c for t, c in filled.get(oid, ()) if t < ts) >= size.get(oid, 0.0) - 0.01:
            return None
        return rows[-1][2]

    out = []
    for f in fills:
        if f.get("is_taker") or imm.lock_leg_order(f):
            continue
        side = _book_side(f)
        ld = leads.get((f.get("ticker"), side))
        if not ld:
            continue
        ts = row_ts(f)
        px = f.get("yes_price_cents")
        if px is None or not any(s - 60 <= ts <= e + 600 for s, e in ld["spans"]):
            continue
        px = float(px)
        oid = f.get("order_id")
        # the row that set the order at this price (an amend can share the
        # fill's second: a fill row's time is whole seconds)
        set_at = next((t for t, kind, p in reversed(hist.get(oid, ()))
                       if t <= ts + 1 and kind in ("place", "amend", "uncertain")
                       and p is not None and abs(float(p) - px) <= 0.5), None)
        if set_at is None:
            ok = any(abs(px - c) <= 0.5 for c in _lead_px_then(ld, ts))
        else:
            led = any(s - 60 <= set_at <= e for s, e in ld.get("all_spans") or ld["spans"])
            better = (lambda p: p > px + 0.5) if side == "bid" else (lambda p: p < px - 0.5)
            ok = led and not any(
                p is not None and better(float(p))
                for p in (resting_px(o, ts) for o in by_side.get((f["ticker"], side), ())
                          if o != oid))
        if ok:
            out.append(dict(ticker=f.get("ticker"), side=side, ts=ts,
                            count=float(f.get("count") or 0), px=px,
                            kind=ld.get("kind", "comp")))
    return out


def lock_outcomes(kind, price, count, legs):
    """(worst, best) dollars, over how its markets can settle, of a lock's
    fill (`count` at `price`, YES cents) plus the legs it has traded so far
    (`legs` {ticker: (contracts, YES-cent value, fees in cents)}); the worst
    is the bot's lock floor for the whole fill (incentive_mm lock_plan). None
    for a lock kind it cannot price."""
    q, px = float(count or 0.0), float(price or 0.0)
    n = [float(c) for c, _v, _f in legs.values()]
    val = sum(float(v) for _c, v, _f in legs.values())
    fee = sum(float(f) for _c, _v, f in legs.values())
    if kind == "me_ask":
        # sold YES here and on siblings: at most one of them wins
        got = px * q + val - fee
        worst, best = got - 100.0 * max([q] + n), got
    elif kind == "pair_bid":
        # bought YES here and on the twin: one of the two wins (a tie aside)
        cost = px * q + val + fee
        worst, best = 100.0 * min(q, sum(n)) - cost, 100.0 * max(q, sum(n)) - cost
    elif kind == "ladder_ask":
        # sold YES here, bought it on easier strikes (YES whenever this is)
        got = px * q - val - fee
        worst, best = got - 100.0 * max(0.0, q - sum(n)), got + 100.0 * sum(n)
    elif kind == "ladder_bid":
        # bought YES here, sold it on harder strikes (YES only when this is)
        got = val - px * q - fee
        worst, best = got + min(0.0, 100.0 * (q - sum(n))), got + 100.0 * q
    else:
        return None
    return worst / 100.0, best / 100.0


# the fill's and the legs' YES side in each lock kind: +1 bought, -1 sold
_LOCK_SIGNS = {"me_ask": (-1, -1), "pair_bid": (1, 1), "ladder_ask": (-1, 1),
               "ladder_bid": (1, -1)}


def settled_outcome(kind, ticker, price, count, legs, results):
    """Dollars a lock's fill (`count` at `price` on `ticker`) plus the legs it
    traded (lock_outcomes' `legs`) came to once all of their markets settled
    (`results` {ticker: 100 or 0 YES cents}), fees off: one of
    lock_outcomes' cases, now final. None while any of them is open, or for
    a kind it cannot price."""
    signs = _LOCK_SIGNS.get(kind)
    if signs is None or ticker not in results or any(t not in results for t in legs):
        return None
    f, g = signs
    cents = f * float(count or 0.0) * (results[ticker] - float(price or 0.0))
    for t, (n, v, fee) in legs.items():
        cents += g * (float(n) * results[t] - float(v)) - float(fee)
    return cents / 100.0


def hedge_summary(rows: list, jobs: list, now_ts: float) -> dict:
    """The day's lock rows (comp_hedge_<date>.jsonl) and the open jobs now. A
    row without a `lead` flag predates the every-fill locks: a lead's."""
    def is_lead(r):
        return r.get("lead", True) is not False
    opened = [r for r in rows if r.get("kind") == "open" and is_lead(r)]
    done = [r for r in rows if r.get("kind") == "done" and is_lead(r)]
    expired = [r for r in rows if r.get("kind") == "expired"]
    never = [r for r in rows if r.get("kind") == "nolock" and is_lead(r)]
    sends = [r for r in rows if r.get("kind") == "send" and not r.get("dry")]
    # a post-only leg the book moved into is refused as a cross: routine,
    # the leg is priced again; anything else Kalshi refuses is a problem
    refused = [r for r in sends if r.get("error")
               and "cross" not in str(r.get("error_body") or r.get("error")).lower()]
    crossed = [r for r in sends if r.get("error") and r not in refused]
    leg_fills = [r for r in rows if r.get("kind") == "leg_fill"]
    locked = sum(float(r.get("edge_c") or 0.0) * float(r.get("count") or 0.0) / 100.0
                 for r in done)
    # every other fill watched for a lock
    l_open = [r for r in rows if r.get("kind") == "open" and not is_lead(r)]
    l_done = [r for r in rows if r.get("kind") == "done" and not is_lead(r)]
    l_none = [r for r in rows if r.get("kind") == "nolock" and not is_lead(r)]
    l_unwound = [r for r in rows if r.get("kind") == "unwound"]
    l_locked = sum(float(r.get("edge_c") or 0.0) * float(r.get("count") or 0.0) / 100.0
                   for r in l_done)
    by_kind: dict = defaultdict(lambda: [0, 0])
    for r in l_open:
        by_kind[r.get("lock") or "?"][0] += 1
    for r in l_done:
        by_kind[r.get("lock") or "?"][1] += 1
    open_now = []
    for j in jobs:
        q = float(j.get("count") or 0.0)
        lead = j.get("lead", True) is not False
        traded = {s: float(lg.get("filled", 0.0)) for s, lg in (j.get("legs") or {}).items()
                  if float(lg.get("filled", 0.0)) >= 0.5}
        if not lead and not traded:
            continue          # a fill still in its lock watch: nothing to report
        # what it stands to make or lose with the legs traded so far
        legs = {s: lg for s, lg in (j.get("legs") or {}).items()
                if float(lg.get("filled", 0.0)) > 0}
        priced = ({s: (lg["filled"], lg["value"], lg.get("fee", 0.0))
                   for s, lg in legs.items()}
                  if all("value" in lg for lg in legs.values()) else None)
        outcome = (lock_outcomes(j.get("kind"), j.get("price"), q, priced)
                   if priced is not None else None)
        open_now.append(dict(id=j.get("id"), ticker=j.get("ticker"), side=j.get("side"),
                             kind=j.get("kind"), lead=lead, count=q, price=j.get("price"),
                             age_s=now_ts - float(j.get("at") or now_ts),
                             traded=traded, best=j.get("best"), outcome=outcome, legs=priced,
                             waiting=bool(j.get("waiting")), until=j.get("until")))
    return dict(opened=opened, done=done, expired=expired, never=never, sends=sends,
                refused=refused, crossed=crossed, leg_fills=leg_fills, locked=locked,
                open_now=open_now,
                locks=dict(opened=l_open, done=l_done, none=l_none, unwound=l_unwound,
                           locked=l_locked, by_kind=dict(by_kind)))


def gave_up_lock(r: dict):
    """(kind, ticker, price, count, legs) of a lock that gave up (an
    `expired` row, which keeps no prices), rebuilt from its job's rows: the
    fill from its `open` row, the legs ({ticker: (contracts, YES-cent value,
    fees in cents)}) from its `leg_fill` rows with the fee the bot books on
    each. A job's id ends with the epoch second it opened. None when its open
    row is not found."""
    try:
        at = float(str(r.get("job")).rsplit("-", 1)[-1])
    except ValueError:
        return None
    opened, legs = None, {}
    for x in jsonl_rows("comp_hedge", at - 60, row_ts(r) or time.time()):
        if x.get("job") != r.get("job"):
            continue
        if x.get("kind") == "open":
            opened = x
        elif x.get("kind") == "leg_fill":
            n, px = float(x.get("count") or 0.0), float(x.get("px") or 0.0)
            c, v, f = legs.get(x.get("ticker"), (0.0, 0.0, 0.0))
            legs[x.get("ticker")] = (c + n, v + n * px, f + imm.taker_fee_cents(
                px, n, imm.LOCK_MAKER_FEE_MULT))
    if opened is None:
        return None
    # (a job opened before its event's group was read gets its kind later)
    return (r.get("lock") or opened.get("lock"), opened.get("ticker") or r.get("ticker"),
            opened.get("px"), opened.get("count"), legs)


def gave_up_outcome(r: dict):
    """lock_outcomes of a lock that gave up, rebuilt by gave_up_lock; None
    when its open row is not found. (A job cut to what its market still held
    before any leg traded is priced at its opening count: its worst case
    reads deeper.)"""
    g = gave_up_lock(r)
    return None if g is None else lock_outcomes(g[0], g[2], g[3], g[4])


def latest_estimates(tickers: set, a_ts: float, b_ts: float) -> dict:
    """ticker -> (est $/day, est share) from the latest selection snapshot rows."""
    out = {}
    for r in jsonl_rows("selection_snapshot", a_ts, b_ts + 86400):
        t = r.get("ticker")
        if t in tickers:
            out[t] = (float(r.get("est_dollars_per_day") or 0.0),
                      float(r.get("est_frac") or 0.0))
    return out


def load_jobs() -> list:
    try:
        with open(os.path.join(imm.STATUS_DIR, imm.COMP_HEDGE_FILE), encoding="utf-8") as f:
            return [j for j in (json.load(f).get("jobs") or []) if isinstance(j, dict)]
    except (OSError, ValueError, AttributeError):
        return []


def load_hourly(a_ts: float, b_ts: float, cache=None) -> tuple:
    """({ticker: {UTC hour index: est $}}, covered-until ts) from
    imm_reward_recon's hourly cache -- the bot's own reward estimate, cycle
    by cycle, bucketed by hour -- for the day files holding the window.
    ({}, None) without the cache. `cache`: the file already read (the
    record reads it once for every day)."""
    if cache is None:
        cache = read_hourly_cache()
    if not cache:
        return {}, None
    out: dict = {}
    last = None
    for d in utc_dates(a_ts, b_ts):
        for t, hs in ((cache.get(f"cycle_log_{d}.csv") or {}).get("markets") or {}).items():
            dd = out.setdefault(t, {})
            for h, v in hs.items():
                h = int(h)
                dd[h] = dd.get(h, 0.0) + float(v)
                last = h if last is None else max(last, h)
    return out, (None if last is None else (last + 1) * 3600.0)


def read_hourly_cache() -> dict:
    try:
        with open(os.path.join(imm.STATUS_DIR, HOURLY_CACHE_FILE), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _union(spans, gap: float = 0.0) -> list:
    """Spans merged where they overlap, or come within `gap` seconds."""
    out: list = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def lead_rewards(leads: dict, hourly: dict) -> dict:
    """{ticker: est $ the market accrued while one of its sides led} -- its
    hourly estimate over the union of its lead spans, pro rata within an
    hour (both sides leading at once count once)."""
    spans: dict = defaultdict(list)
    for (t, _side), v in leads.items():
        spans[t].extend(v["spans"])
    out = {}
    for t, sp in spans.items():
        hs = hourly.get(t) or {}
        tot = 0.0
        for s, e in _union(sp):
            h = int(s // 3600)
            while h * 3600 < e:
                ov = min(e, (h + 1) * 3600.0) - max(s, h * 3600.0)
                if ov > 0:
                    tot += hs.get(h, 0.0) * ov / 3600.0
                h += 1
        out[t] = tot
    return out


def load_marks(a_ts: float, now_ts: float) -> dict:
    """{ticker: mark cents now}: the settlement where a market has settled,
    else the bot's latest mark (the tail of the newest marks_<date>.jsonl,
    which re-marks every open position each pass)."""
    out: dict = {}
    files = sorted(glob.glob(os.path.join(imm.STATUS_DIR, "marks_*.jsonl")))
    if files:
        try:
            with open(files[-1], "rb") as fh:
                fh.seek(max(0, os.path.getsize(files[-1]) - MARKS_TAIL_BYTES))
                tail = fh.read().decode("utf-8", "replace").splitlines()[1:]
        except OSError:
            tail = []
        for line in tail:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("ticker") and r.get("mark_cents") is not None:
                out[r["ticker"]] = float(r["mark_cents"])
    out.update(load_results(a_ts, now_ts))
    return out


def load_results(a_ts: float, now_ts: float) -> dict:
    """{ticker: 100.0 or 0.0}: every market settled from a_ts to now."""
    out = {}
    for r in jsonl_rows("settlements", a_ts, now_ts):
        if r.get("result") in ("yes", "no"):
            out[r.get("ticker")] = 100.0 if r["result"] == "yes" else 0.0
    return out


def value_fills(fills: list, marks: dict) -> list:
    """Each fill with `mark` (cents now, or None) and `usd`: what it is worth
    at that mark (+ = made money)."""
    for f in fills:
        m = marks.get(f["ticker"])
        f["mark"] = m
        f["usd"] = (None if m is None else
                    (m - f["px"]) * f["count"] / 100.0 * (1 if f["side"] == "bid" else -1))
    return fills


def _book_files(a_ts: float, b_ts: float) -> list:
    """The book_depth files that can hold the window, oldest first. Each is
    one run's rows of one UTC date (or a part of them) in time order, and runs
    never overlap, so read in this order the rows come in time order."""
    found = []
    for d in utc_dates(a_ts, b_ts):
        for p in glob.glob(os.path.join(imm.STATUS_DIR, BOOK_DEPTH_SUBDIR,
                                        f"book_depth_{d}_*.jsonl.gz")):
            try:
                with gzip.open(p, "rb") as g:
                    first = row_ts(json.loads(g.readline()))
            except (OSError, EOFError, ValueError, zlib.error):
                continue
            found.append((first, p))
    return [p for _first, p in sorted(found)]


def _managed_rows(paths: list, tickers: set, a_ts: float, b_ts: float):
    """The quote loop's books ("managed": each cycle's book with our resting
    orders as read that cycle) of `tickers` (bytes) inside the window, in
    time order. Lines are matched as bytes before any JSON is parsed: a
    day is ~5 GB of rows, a few percent of them a leading market's."""
    for p in paths:
        try:
            with gzip.open(p, "rb") as g:
                for line in g:
                    if b'"source":"managed"' not in line:
                        continue
                    i = line.find(b'"ticker":"')
                    if i < 0 or line[i + 10:line.find(b'"', i + 10)] not in tickers:
                        continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    ts = row_ts(r)
                    if ts >= b_ts:
                        break
                    if ts >= a_ts:
                        yield r
        except (OSError, EOFError, zlib.error):
            continue                    # a run's truncated tail: what was read stands


def _side_book(r: dict, side: str):
    """One side of a book row in that side's own price space (YES cents for
    the bid side, NO cents for the ask side; higher = more aggressive):
    (levels best first with ours in them, our top price, our size there, the
    best external price or None, external lots resting ahead of our top), or
    None with no order of ours on that side."""
    key, okey = ("yes", "own_yes_cents") if side == "bid" else ("no", "own_no_cents")
    own: dict = defaultdict(float)
    for p, q in r.get(okey) or []:
        own[int(round(float(p)))] += float(q)
    if not own:
        return None
    scale = 100.0 if r.get("unit", "dollars") == "dollars" else 1.0
    lv: dict = defaultdict(float)
    for p, q in r.get(key) or []:
        lv[int(round(float(p) * scale))] += float(q)
    for p, q in own.items():              # a book read a beat before our order shows
        lv[p] = max(lv[p], q)
    ext = {p: q - own.get(p, 0.0) for p, q in lv.items() if q - own.get(p, 0.0) > 0.5}
    top = max(own)
    return (sorted(lv.items(), key=lambda kv: -kv[0]), top, own[top],
            max(ext, default=None), sum(q for p, q in ext.items() if p > top))


def orders_ahead(leads: dict, a_ts: float, b_ts: float) -> dict:
    """Every spell an order rested AHEAD of a resting lead in the window, off
    the bot's own book_depth rows: what the lead kept of its side where it
    rested (the bot's _side_share at the last cycle before the spell ended:
    what the bot acted on; "low" its lowest) and how the spell ended --
    "held" (the lead stayed until nothing was ahead, or the rows end),
    "fought" (it moved up; "best_after" the side's best external price in
    the row that shows it there), "down" (it moved down), "gone" (it stopped
    resting, or the side stopped leading). A spell is one lead price with
    orders ahead of it, however they come and go. A lead is the side's top
    rung while the day log has the side leading (spans LEAD_GAP_SECS apart
    as one): over half of target/5 to open a spell (a position or event cap
    trims some), any size at the spell's price after; a cycle that read no
    order of ours on the side is skipped. {"events": [...], "files": n,
    "rows": n}."""
    spans = {k: _union(v["spans"], LEAD_GAP_SECS) for k, v in leads.items()}
    notes = {k: v.get("notes") or [] for k, v in leads.items()}
    seen: dict = defaultdict(int)               # how far into each side's notes
    tickers = {t.encode() for t, _side in spans}
    files = _book_files(a_ts, b_ts) if tickers else []
    events: list = []
    open_: dict = {}
    rows = 0

    def close(key, outcome, moved=None, best_after=None):
        e = open_.pop(key, None)
        if e is not None:
            e.update(outcome=outcome, moved=moved, best_after=best_after)
            events.append(e)

    def noted(key, ts):
        """The side's lead price (YES cents) in its latest note before the row
        at `ts`, or None (off). A note logs a move of 3c+, so the lead is
        within 2c. The bot logs a cycle's row, then decides and notes, and a
        note's time is to the second: a row reads the notes a second or
        more before it, never its own cycle's."""
        ns, i = notes[key], seen[key]
        while i < len(ns) and ns[i][0] <= ts - 1.0:
            i += 1
        seen[key] = i
        return ns[i - 1][1] if i else None

    for r in _managed_rows(files, tickers, a_ts, b_ts):
        rows += 1
        t, ts = r.get("ticker"), row_ts(r)
        target = float(r.get("target") or 0.0)
        n = imm.comp_lead_size(target)
        for side in ("bid", "ask"):
            key = (t, side)
            if key not in spans:
                continue
            px = noted(key, ts)
            if px is None or not any(s <= ts < e for s, e in spans[key]):
                close(key, "gone")
                continue
            v = _side_book(r, side)
            if v is None:
                continue                        # no order of ours read there this cycle
            levels, top, qty, best, ahead = v
            lead_like = (n > 0 and n / 2.0 < qty <= n + 0.5
                         and abs(top - (px if side == "bid" else 100 - px)) <= 2)
            e = open_.get(key)
            if e is not None and top != e["top"]:
                if lead_like:
                    close(key, "fought" if top > e["top"] else "down", top - e["top"], best)
                else:
                    close(key, "gone")          # the lead is no longer the top rung
                e = None
            if e is None and not lead_like:
                continue
            if best is None or best <= top:
                close(key, "held", 0)           # nothing ahead now: the lead stayed
                continue
            kept = imm._side_share(levels, {top: qty}, target,
                                   float(r.get("discount") or 0.5))[0]
            if e is None:
                open_[key] = dict(t=t, side=side, kind=leads[key].get("kind", "comp"),
                                  ts=ts, last=ts, top=top, best=best, ahead=ahead,
                                  kept=kept, low=kept)
            else:
                e.update(last=ts, best=best, ahead=ahead, kept=kept, low=min(e["low"], kept))
    for key in list(open_):
        close(key, "held", 0)                   # still ahead where the rows end
    return {"events": events, "files": len(files), "rows": rows}


def hold_bar() -> float:
    """The share a lead holds at behind an order ahead (the bot's rule; 0:
    any share holds)."""
    if not imm.COMP_LEAD_HOLD_SMALL:
        return 1.01
    return min(imm.COMP_LEAD_HOLD_SHARE, imm.COMP_LEAD_SHARE)


def bar_at(ts: float) -> float:
    """The hold bar the bot acted on at `ts`: the half bar until the
    hold-always rule went live, the bot's own after."""
    return HALF_BAR if ts < HOLD_ALWAYS_SINCE else hold_bar()


def joined_top(e: dict) -> bool:
    """Did this move up follow the bot's JOIN THE TOP rule: the lead kept
    under COMP_LEAD_JOIN_TOP_SHARE of its side where it rested and went to
    the side's best external price, never past it -- the best in front of it
    at the last cycle before, or, where that had moved by the time the bot
    acted, the best beside it after."""
    return (e["outcome"] == "fought" and e["last"] >= JOIN_TOP_SINCE
            and e["kept"] < imm.COMP_LEAD_JOIN_TOP_SHARE
            and e["top"] + e["moved"] in (e["best"], e.get("best_after")))


def _join_pct() -> str:
    return f"{100 * imm.COMP_LEAD_JOIN_TOP_SHARE:g}%"


def join_rule(ev: list) -> str:
    """The hold-always rule's exception as the section words it, or "" (the
    rule off, or a day wholly before it)."""
    if imm.COMP_LEAD_JOIN_TOP_SHARE <= 0 or not any(e["last"] >= JOIN_TOP_SINCE for e in ev):
        return ""
    return (f"; one keeping under {_join_pct()} of its side there moves up to join the best "
            f"price, never ahead of it (Jack 12/03: \"join top\")")


def ahead_summary(ev: list, bar=None) -> dict:
    """The events by what the bot did, against the hold rule: "held" (kept
    the bar or more and stayed), "fought" (kept under it and moved up),
    "joined" (kept next to nothing and joined the side's best price: the
    bot's own rule, joined_top), "chased" (moved up while it kept the bar --
    the old 95% habit; under the hold-always rule any other move up),
    "under" (kept under it and stayed: the order sat at or past the lead's
    cap, or left within a cycle), "down", "gone". `bar` None: each spell
    against the bar of its time (bar_at its last row, when the bot acted)."""
    out: dict = {k: [] for k in ("held", "fought", "joined", "chased", "under", "down", "gone")}
    for e in ev:
        b = bar_at(e["last"]) if bar is None else bar
        if e["outcome"] == "held":
            out["held" if e["kept"] >= b else "under"].append(e)
        elif e["outcome"] == "fought":
            out["fought" if e["kept"] < b else "joined" if joined_top(e) else "chased"].append(e)
        else:
            out[e["outcome"]].append(e)
    return out


def _px_yes(e: dict, px: int) -> int:
    """A side-space price as the YES cents the lead lines use."""
    return px if e["side"] == "bid" else 100 - px


def _med(xs) -> float:
    return statistics.median(xs) if xs else 0.0


def _age(secs: float) -> str:
    return f"{secs / 3600:.0f}h" if secs >= 5400 else f"{secs / 60:.0f} min"


def _et(ts: float) -> str:
    return f"{datetime.fromtimestamp(ts, timezone.utc).astimezone(imm.ET):%a %H:%M} ET"


def _until(j: dict, ctx: dict) -> str:
    """When an open lock job gives up -- or that its watch already ended and
    it is held open by the legs it has traded."""
    if not j.get("until"):
        return ""
    until = float(j["until"])
    try:
        now = datetime.fromisoformat(str(ctx.get("now"))).timestamp()
    except ValueError:
        now = time.time()
    if until > now:
        return f"; it gives up {_et(until)}"
    return f"; its watch ended {_et(until)}, so it stays open only for the legs it has traded"


def _stuck(h: dict) -> list:
    """The open lock jobs half done (a leg traded) for over HEDGE_STUCK_SECS
    whose markets have not all settled."""
    return [j for j in h["open_now"] if j["traded"] and j["age_s"] >= HEDGE_STUCK_SECS
            and j.get("settled") is None]


def _gave_up(h: dict) -> list:
    """The locks that gave up with legs traded whose markets have not all
    settled."""
    return [r for r in h["expired"] if r.get("settled") is None]


def _working(h: dict) -> list:
    """The open lock jobs still in flight: not stuck, their markets open."""
    stuck = _stuck(h)
    return [j for j in h["open_now"] if j not in stuck and j.get("settled") is None]


def _settled_locks(h: dict) -> list:
    """The half-done locks -- given up or still open -- whose markets have
    all settled: their dollars are final, nothing is left to watch."""
    return ([dict(r, gave_up=True) for r in h["expired"] if r.get("settled") is not None]
            + [j for j in h["open_now"] if j["traded"] and j.get("settled") is not None])


def _lock_level(outcome) -> int:
    """A half-done or given-up lock: PROBLEM (2) when, as it stands, it can
    lose LOCK_PROBLEM_USD or more, or it cannot be priced; WATCH (1) under
    that (Jack 2026-10-30: "Yes, size-aware")."""
    return 2 if outcome is None or outcome[0] <= -LOCK_PROBLEM_USD else 1


def _sized(outcome) -> str:
    if outcome is None:
        return "; its dollars could not be priced"
    return f"; worst case {usd(outcome[0])}, best {usd(outcome[1])}"


def _case(x: float, outcome) -> str:
    """Which end of its range a settled lock came to, if either."""
    if outcome is not None and abs(x - outcome[0]) < 0.005:
        return ", its worst case"
    if outcome is not None and abs(x - outcome[1]) < 0.005:
        return ", its best case"
    return ""


def verdict(ctx: dict) -> tuple:
    """(level, reasons): what needs a look, each reason naming the market and
    what is left. PROBLEM: Kalshi refused a hedge order, or a lock that gave
    up with legs traded or has been half done for over HEDGE_STUCK_SECS can
    lose LOCK_PROBLEM_USD or more as it stands (or cannot be priced); WATCH:
    such a lock that can lose less, or a complement-lead fill that opened no
    lock job; OK otherwise. A half-done lock whose markets have all settled is
    final, and a lock job in flight risks nothing past its fill: notes()
    lists both (Jack 2026-10-31: "make it succinct and clearer" -- 10/30's
    WATCH was a lock whose markets had settled the day before, and the jobs
    in flight read WATCH most days). So does a lead fill whose watch ended
    unhedged (Jack 2026-11-02: "Yes, reword them"): the lock declines a
    hedge under break-even by design, and 12 of the first 35 lead fills
    ended so (median best -11.9c a contract)."""
    reasons, level = [], 0

    def flag(lv, why):
        nonlocal level
        level = max(level, lv)
        reasons.append(why)

    h = ctx["hedges"]
    for r in _gave_up(h):
        oc = r.get("outcome")
        flag(_lock_level(oc), f"{r.get('ticker') or r.get('job')}: its hedge gave up half done "
                              f"-- the filled legs now ride as inventory" + _sized(oc))
    if h["refused"]:
        r0 = h["refused"][0]
        flag(2, f"Kalshi refused {len(h['refused'])} hedge order(s) (first: "
                f"{r0.get('ticker')} {r0.get('side')} {r0.get('count')} @ {r0.get('px')}c: "
                f"{r0.get('error_body') or r0.get('error')})")
    for j in _stuck(h):
        legs = ", ".join(f"{q:g} of {s}" for s, q in j["traded"].items())
        what = "sold" if j.get("side") == "ask" else "bought"
        oc = j.get("outcome")
        flag(_lock_level(oc),
             f"{j.get('ticker')}: a hedge half done for {_age(j['age_s'])} -- we {what} "
             f"{float(j.get('count') or 0):g} @ {float(j.get('price') or 0):g}c and {legs} "
             f"filled, the other legs not" + _sized(oc)
             + ("; its legs' books are off the feed" if j.get("waiting") else "")
             + _until(j, ctx))
    # (a FAIR lead's fill has nothing to hedge on: never counted here)
    comp_fills = [f for f in ctx["fills"] if f.get("kind", "comp") == "comp"]
    if len(comp_fills) > len(h["opened"]):
        flag(1, f"{len(comp_fills)} complement-lead fill(s) but only {len(h['opened'])} hedge "
                f"job(s) opened")
    return LEVELS[level], reasons


def _never_line(r: dict) -> str:
    """A lead fill whose hedge watch ended with no lock (its `nolock` row),
    and why: the lock takes no hedge under break-even (COMP_HEDGE_LEAD_EDGE_C
    after fees), so a fill the market has moved against simply rides."""
    hrs = imm.COMP_HEDGE_MAX_AGE_SECS / 3600.0
    edge = float(imm.COMP_HEDGE_LEAD_EDGE_C)
    best = r.get("best_c")
    if best is None:
        why = "no hedge could be priced"
    elif float(best) >= edge:
        why = f"its hedge orders rested at a {float(best):+.1f}c lock and never filled"
    else:
        why = (f"the best hedge on offer was {float(best):+.1f}c a contract, short of "
               + ("break-even" if edge == 0 else f"the {edge:g}c it needs"))
    return (f"{r.get('ticker') or r.get('job')}: a lead fill left unhedged after its "
            f"{hrs:g}h watch -- {why}; it rides to settlement")


def _legs_did(x: dict) -> str:
    """What a settled half-done lock's filled legs did against its fill
    alone ("its worst case" read as if the hedge had lost the money)."""
    a = x.get("alone")
    if a is None:
        return _case(x["settled"], x.get("outcome"))
    d = x["settled"] - a
    return (f"; its filled legs {'added' if d >= 0 else 'cost'} {usd(abs(d))[1:]} "
            f"(the fill alone: {usd(a)})")


def notes(ctx: dict) -> list:
    """The FYI lines under NEEDS A LOOK: each lead fill whose watch ended
    unhedged and why, each half-done lock whose markets have all settled, at
    its final dollars and what its legs did, then the lock jobs in flight."""
    h = ctx["hedges"]
    out = [_never_line(r) for r in sorted(h["never"], key=lambda r: str(r.get("ticker")))]
    out += [f"{x.get('ticker') or x.get('job')}: its half-done hedge"
            + (" (it gave up)" if x.get("gave_up") else "")
            + f" settled at {usd(x['settled'])}{_legs_did(x)}" for x in _settled_locks(h)]
    work = _working(h)
    if work:
        old = max(work, key=lambda j: j["age_s"])
        part = sum(1 for j in work if j["traded"])
        out.append(f"{len(work)} hedge{'s' if len(work) != 1 else ''} still working"
                   + (f" ({part} with a leg filled)" if part else ", nothing filled yet")
                   + f"; the oldest {old.get('ticker')}, {_age(old['age_s'])}")
    return out


def _short(ctx) -> str:
    """The verdict in a few words, for the subject."""
    h = ctx["hedges"]
    bits = []

    def n_(n: int, what: str) -> str:
        return f"{n} {what}{'s' if n != 1 else ''}"

    def worst(locks) -> str:
        known = [x["outcome"][0] for x in locks if x.get("outcome") is not None]
        return f" (worst {usd0(sum(known))})" if known else ""
    gave, stuck = _gave_up(h), _stuck(h)
    if gave:
        bits.append(f"{n_(len(gave), 'hedge')} gave up half done" + worst(gave))
    if h["refused"]:
        bits.append(f"{n_(len(h['refused']), 'hedge order')} refused")
    if stuck:
        bits.append(f"{n_(len(stuck), 'hedge')} half done "
                    f"{_age(max(j['age_s'] for j in stuck))}" + worst(stuck))
    comp = sum(1 for f in ctx["fills"] if f.get("kind", "comp") == "comp")
    if comp > len(h["opened"]):
        bits.append(f"{n_(comp - len(h['opened']), 'complement-lead fill')} without a hedge job")
    return ", ".join(bits)


def usd(x: float) -> str:
    return ("-$" if x < 0 else "+$") + f"{abs(x):,.2f}"


def usd0(x: float) -> str:
    """Whole dollars, half up, for the subject."""
    n = int(abs(x) + 0.5)
    return "$0" if n == 0 else ("-$" if x < 0 else "+$") + f"{n:,}"


def _tap_asks(lines, sink: list):
    """The day-log lines as they are, the opt-in rule's ask lines kept in
    `sink` on the way (one pass over the logs, not two)."""
    for line in lines:
        if imm_lead_asks.ASK_MARK in line:
            sink.append(line)
        yield line


def build_report(day, now=None) -> dict:
    now = now or datetime.now(timezone.utc)
    a_ts, b_ts = day_window(day)
    ask_lines: list = []            # the opt-in rule's lines, off the same pass (lead_asks)
    parsed = parse_leads(_tap_asks(day_log_lines(a_ts), ask_lines), a_ts, b_ts)
    leads = parsed["leads"]
    # the fills from a day before the window too: they retire the orders they
    # filled out, so the replay knows what rested ahead of a lead's order
    fills = lead_fills(list(jsonl_rows("fills", a_ts - ORDERS_LOOKBACK_SECS, b_ts)), leads,
                       order_rows({t for t, _s in leads}, a_ts, b_ts))
    # the window's own: a day file runs past the window's end, and a fill
    # a few minutes past midnight would count again in the next day's report
    fills = [f for f in fills if a_ts <= f["ts"] < b_ts]
    rows = [r for r in jsonl_rows("comp_hedge", a_ts, b_ts) if a_ts <= row_ts(r) < b_ts]
    hedges = hedge_summary(rows, load_jobs(), now.timestamp())
    # a half-done lock whose markets have all settled is final: its dollars,
    # not a worst case (10/30's email still called 10/29's KXAPRPOTUS lock
    # half done, a day after its markets settled at that worst case)
    results = load_results(a_ts - SETTLE_LOOKBACK_SECS, now.timestamp())
    # ...and what its fill alone came to, so the FYI says what the legs did
    for r in hedges["expired"]:
        g = gave_up_lock(r)
        r["outcome"] = None if g is None else lock_outcomes(g[0], g[2], g[3], g[4])
        r["settled"] = None if g is None else settled_outcome(*g, results)
        r["alone"] = None if g is None else settled_outcome(*g[:4], {}, results)
    for j in hedges["open_now"]:
        j["settled"] = (None if j.get("legs") is None else
                        settled_outcome(j["kind"], j["ticker"], j["price"], j["count"],
                                        j["legs"], results))
        j["alone"] = (None if j.get("legs") is None else
                      settled_outcome(j["kind"], j["ticker"], j["price"], j["count"], {},
                                      results))
    est = latest_estimates({t for t, _s in leads}, a_ts, b_ts)
    hourly, covered = load_hourly(a_ts, b_ts)
    # each fill at its to-date value, as THE RECORD values every day's
    vals = value_now({f["ticker"] for f in fills}, a_ts, now.timestamp())
    value_fills(fills, {t: v[0] for t, v in vals.items()})
    ctx = dict(day=day.isoformat(), leads=leads, groups=parsed["groups"], fills=fills,
               hedges=hedges, est=est, now=now.isoformat(),
               rewards=lead_rewards(leads, hourly), covered_until=covered, window_end=b_ts,
               ask_lines=ask_lines)
    try:
        ctx["ahead"] = orders_ahead(leads, a_ts, b_ts)
    except Exception as e:                  # the rest of the email still goes out
        ctx["ahead"] = {"events": [], "files": 0, "rows": 0, "error": repr(e)}
    ctx["level"], ctx["reasons"] = verdict(ctx)
    return ctx


def _split(ctx) -> tuple:
    """(complement leads, fair leads, complement-lead fills, fair-lead fills)."""
    comp = {k: v for k, v in ctx["leads"].items() if v.get("kind", "comp") == "comp"}
    fair = {k: v for k, v in ctx["leads"].items() if v.get("kind") == "fair"}
    cf = [f for f in ctx["fills"] if f.get("kind", "comp") == "comp"]
    ff = [f for f in ctx["fills"] if f.get("kind") == "fair"]
    return comp, fair, cf, ff


def _fair_names(fair: dict) -> str:
    """The fair-lead families as the email names them: the ones the bot
    leads now (imm.FAIR_LEAD_SERIES) and any that led on the day (`fair`,
    keyed by (ticker, side))."""
    s = set(imm.FAIR_LEAD_SERIES) | set(imm.CA_ARRAY_LEAD_SERIES) \
        | {t.split("-")[0] for t, _side in fair}
    names = [n for n, hit in (("weekend rain", "KXRAINWKND" in s),
                              ("election-day rain", bool(s & set(imm.RAIN_DAY_SERIES))),
                              ("rain-day", any(x.startswith("KXRAIN") and x not in (
                                  "KXRAIN", "KXRAINWKND") and x not in imm.RAIN_DAY_SERIES
                                               for x in s)),
                              ("Vercel", bool(s & set(imm.VERCEL_SERIES))),
                              ("OpenRouter weekly", "KXTOKENUSE" in s),
                              ("Carbon Arc arrays",
                               bool(s & set(imm.CA_ARRAY_LEAD_SERIES)))) if hit]
    return ", ".join(names) or "none"


def _locked_sides(ctx) -> set:
    """(ticker, side) of the lead fills whose lock completed: their dollars
    are the lock's, not the fill's mark."""
    out = set()
    for r in ctx["hedges"]["done"]:
        t, side = r.get("ticker"), r.get("side")
        if t and side:
            out.add((t, side))
    return out


def totals(ctx) -> dict:
    """Per kind ("comp", "fair"): sides and markets led, sides leading at the
    day's end, reward while leading, fills, contracts, the fills' dollars at
    their marks (a locked fill counts in "locks" instead) and the fills with
    no mark; plus "locks" (every completed lock) and "net"."""
    rew = ctx.get("rewards") or {}
    locked = _locked_sides(ctx)
    out = {}
    for kind in ("comp", "fair"):
        sides = {k: v for k, v in ctx["leads"].items() if v.get("kind", "comp") == kind}
        tickers = {t for t, _s in sides}
        fl = [f for f in ctx["fills"] if f.get("kind", "comp") == kind]
        priced = [f for f in fl if f.get("usd") is not None
                  and (f.get("ticker"), f.get("side")) not in locked]
        out[kind] = dict(
            sides=len(sides), markets=len(tickers),
            at_end=sum(1 for v in sides.values() if v["leading_at_end"]),
            reward=sum(rew.get(t, 0.0) for t in tickers),
            fills=len(fl), contracts=sum(float(f.get("count") or 0) for f in fl),
            fills_usd=sum(f["usd"] for f in priced),
            unmarked=sum(1 for f in fl if f.get("usd") is None),
            first=min((sp[0] for v in sides.values() for sp in v["spans"]), default=None))
    h = ctx["hedges"]
    out["locks"] = (float(h.get("locked") or 0.0)
                    + float((h.get("locks") or {}).get("locked") or 0.0))
    out["net"] = sum(out[k]["reward"] + out[k]["fills_usd"] for k in ("comp", "fair")) \
        + out["locks"]
    return out


def subject_for(ctx) -> str:
    """The day's sum in whole dollars, then the verdict (Jack 2026-10-31:
    "make it succinct and clearer"): "IMM leads 10/30: net +$35 (rewards
    +$78, 10 fills -$43) | OK"."""
    day = datetime.strptime(ctx["day"], "%Y-%m-%d")
    T = totals(ctx)
    nf = T["comp"]["fills"] + T["fair"]["fills"]
    parts = [f"rewards {usd0(T['comp']['reward'] + T['fair']['reward'])}",
             f"{nf} fill{'s' if nf != 1 else ''} "
             f"{usd0(T['comp']['fills_usd'] + T['fair']['fills_usd'])}" if nf else "no fills"]
    if T["locks"]:
        parts.append(f"hedges {usd0(T['locks'])}")
    short = _short(ctx) if ctx["level"] != "OK" else ""
    rec = ctx.get("record")
    life = ""
    if rec:
        life = (f" | lifetime {usd0(rec['windows'][-1][1]['net'])} since "
                f"{date.fromisoformat(rec['first']):%m/%d}")
        if rec["pulls"]:
            more = len(rec["pulls"]) - 3
            life += (" | pull " + ", ".join(p["name"] for p in rec["pulls"][:3])
                     + (f" +{more}" if more > 0 else ""))
    return (f"IMM leads {day:%m/%d}: net {usd0(T['net'])} ({', '.join(parts)}){life}"
            f"{asks_subject(ctx.get('asks'))} | "
            f"{ctx['level']}" + (f": {short}" if short else ""))


def _lead_line(t: str, side: str, v: dict, reward=None) -> str:
    hrs = sum(e - s for s, e in v["spans"]) / 3600.0
    pxs = v.get("pxs") or []
    moved = f", moved {min(pxs)}-{max(pxs)}c" if pxs and min(pxs) != max(pxs) else ""
    who = v.get("who") or ""
    by = ("fair" if v.get("kind") == "fair" else
          "easier strikes imply" if "easier strikes" in who else
          "harder strikes imply" if "harder strikes" in who else "siblings imply")
    return (f"{t} {side}: {v.get('size', 200)} @ {v['px']}c, own best {v['best']}c, {by} "
            f"{v['implied']}c; led {hrs:.1f}h{moved}" + (" (dry)" if v.get("dry") else "")
            + ("" if v["leading_at_end"] else ", ended")
            + (f"; ${reward:.2f} while leading" if reward is not None else ""))


def _decided(ev: list) -> list:
    """The spells the bot saw through -- not those its lead left (a gate
    hold, an off, a cap taking it below its own rungs): those say nothing
    about holding or fighting."""
    return [e for e in ev if e["outcome"] != "gone"]


def _ahead_lines(ctx) -> list:
    """ORDERS IN FRONT OF A LEAD: what the bot did about each order that
    rested ahead of a lead, against the hold rule, then the sides most were
    ahead of."""
    ah = ctx.get("ahead")
    if ah is None or not ctx["leads"]:
        return []
    bar = hold_bar()
    head = "ORDERS IN FRONT OF A LEAD"
    if ah.get("error"):
        return ["", head, f"  not read: {ah['error']}"]
    gone = len(ah.get("events") or []) - len(_decided(ah.get("events") or []))
    ev = _decided(ah.get("events") or [])
    if not ev:
        return ["", f"{head}: none ({ah.get('rows', 0):,} books of leading markets in "
                    f"{ah.get('files', 0)} book_depth file(s)"
                    + (f"; {gone} spell(s) ended with the lead off" if gone else "") + ")"]
    S = ahead_summary(ev)                   # each spell against the bar of its time
    sides = {(e["t"], e["side"]) for e in ev}
    went = datetime.fromtimestamp(HOLD_ALWAYS_SINCE, timezone.utc).astimezone(imm.ET)
    since = f"{went:%H:%M} ET {went:%m/%d}"
    if bar > 1.0:
        rule = "  rule: every order in front is fought (IMM_COMP_LEAD_HOLD_SMALL=0)"
    elif bar <= 0:
        rule = ("  rule: a lead stays put whatever rests in front of it (Jack 11/01: \"Yes, hold "
                "always\")"
                + (f"; until {since} it held while it kept {HALF_BAR:.0%} of its side and moved "
                   f"up below that" if any(e["last"] < HOLD_ALWAYS_SINCE for e in ev) else "")
                + join_rule(ev))
    else:
        rule = (f"  rule: a lead stays put while it keeps {bar:.0%} of its side, and moves up "
                f"toward the model below that (Jack 10/30: \"Hold at one half\")")
    out = ["", f"{head}: {len(ev)} time{'s' if len(ev) != 1 else ''}, on {len(sides)} lead "
               f"side{'s' if len(sides) != 1 else ''} (one spell at one lead price, however the "
               f"orders in front came and went)", rule]
    if S["held"]:
        kept = [e["kept"] for e in S["held"]]
        out.append(f"  held {len(S['held'])}: stayed put, kept a median {_med(kept):.0%} of its "
                   f"side (lowest {min(kept):.0%}), a median "
                   f"{_med([e['ahead'] for e in S['held']]):,.0f} lots in front")
    # the bar the fights and the stays under were held to: since the
    # hold-always rule only the half bar's, before it went live
    fbar = bar if 0 < bar <= 1.0 else HALF_BAR
    other = "other " if S["joined"] else ""
    for k in ("fought", "joined", "chased"):
        g = S[k]
        if not g:
            if k == "chased":
                out.append(f"  chased 0: no {other}lead moved up for an order in front" if bar <= 0
                           else f"  chased 0: none moved up while it kept {bar:.0%} of its side")
            continue
        walked = [e["moved"] for e in g]
        if k == "fought":
            what = "moved up" if bar > 1.0 else f"kept under {fbar:.0%}, moved up"
            note = (f"; all of them before the hold-always rule went live ({since})"
                    if bar <= 0 else "")
        elif k == "joined":
            what = f"kept under {_join_pct()} of its side, moved up to share the best price,"
            note = ""
        else:
            what = ("moved up though the rule held it," if bar <= 0
                    else f"moved up though it kept {bar:.0%} or more,")
            before = sum(1 for e in g if e["ts"] < HOLD_HALF_SINCE)
            note = (f"; {'all' if before == len(g) else before} of them before the rule went "
                    f"live ({_et(HOLD_HALF_SINCE)[4:]} 10/30)" if before else "")
        out.append(f"  {k} {len(g)}: {what} a median {_med(walked):.0f}c toward the model "
                   f"({sum(walked)}c in all; a median {_med([e['ahead'] for e in g]):,.0f} lots "
                   f"in front)" + note)
    if S["under"]:
        out.append(f"  under {fbar:.0%} {len(S['under'])}: stayed put -- the order in front sat "
                   f"at or past the lead's cap, or left within a cycle")
    if S["down"] or gone:
        out.append(f"  moved down {len(S['down'])}; {gone} more ended with the lead off (a gate "
                   f"hold, an off, a cap below its own rungs), left out above")
    by_side: dict = defaultdict(list)
    for e in ev:
        by_side[(e["t"], e["side"])].append(e)
    top = sorted(by_side.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:AHEAD_LIST]
    out.append(f"  most often ({len(top)} of {len(by_side)} sides):")
    for (t, side), g in top:
        s = ahead_summary(g)
        held = [e["kept"] for e in s["held"]]
        parts = [f"held {len(held)}" + (f" ({min(held):.0%}-{max(held):.0%})" if held else "")]
        parts += [f"{k} {len(s[k])}" for k in ("fought", "joined", "chased", "under", "down")
                  if s[k]]
        kind = "fair" if g[0]["kind"] == "fair" else "complement"
        out.append(f"    {t} {side} ({kind}): {len(g)} -- {', '.join(parts)}")
    return out


def _merged_fills(fills: list) -> list:
    """The fills at a lead with the partial fills at one lead price (market,
    side, price) as one: counts and dollars summed, the first and last times."""
    out: dict = {}
    for f in sorted(fills, key=lambda x: x["ts"]):
        k = (f["ticker"], f["side"], f["px"])
        m = out.get(k)
        if m is None:
            out[k] = dict(f, last=f["ts"])
            continue
        m.update(count=m["count"] + f["count"], last=f["ts"],
                 usd=(None if m.get("usd") is None or f.get("usd") is None
                      else m["usd"] + f["usd"]))
    return list(out.values())


def _fill_what(f: dict) -> str:
    """"<ticker> bought 200 @ 49c at 15:19-15:21 ET, now 16.5c"."""
    a, b = (f"{datetime.fromtimestamp(x, timezone.utc).astimezone(imm.ET):%H:%M}"
            for x in (f["ts"], f.get("last", f["ts"])))
    return (f"{f['ticker']} {'sold' if f['side'] == 'ask' else 'bought'} {f['count']:g} @ "
            f"{f['px']:g}c at {a}{'' if b == a else '-' + b} ET, "
            + ("no price yet" if f.get("mark") is None else f"now {f['mark']:g}c"))


def _fill_hedge(f: dict, locked: set, open_t: set) -> str:
    """What became of a fill at a lead: its hedge, or that it rides."""
    kind = "fair" if f.get("kind") == "fair" else "complement"
    if (f["ticker"], f["side"]) in locked:
        return f"{kind}: hedged, counted in the hedges"
    if f["ticker"] in open_t:
        return f"{kind}: hedge resting"
    return f"{kind}: rides to settlement" if kind == "fair" else f"{kind}: no hedge"


def render_text(ctx) -> str:
    """The email (Jack 2026-10-31: "make it succinct and clearer"): what a
    lead is in a sentence, the day's money as one sum with its biggest fill,
    what needs a look, then the details."""
    day = datetime.strptime(ctx["day"], "%Y-%m-%d")
    T = totals(ctx)
    rew = ctx.get("rewards") or {}
    comp, fair, _cfills, _ffills = _split(ctx)
    h = ctx["hedges"]
    lk = h["locks"]
    locked = _locked_sides(ctx)
    open_t = {j.get("ticker") for j in h["open_now"]}
    fills = _merged_fills(ctx["fills"])
    nf = T["comp"]["fills"] + T["fair"]["fills"]
    out = [f"IMM leads, {day:%a %m/%d} (ET day)",
           "A lead is a 200-lot order the bot puts at the front of a market's line, priced off "
           f"our model (\"fair\": {_fair_names(fair)}) or off the other "
           "markets in its event (\"complement\"). Being first in line earns most of that "
           "side's reward; the risk is getting filled.", ""]
    asks = ctx.get("asks")
    asks_first = bool(asks and (asks["new"] or asks["changed"]))    # an alert leads the email
    if asks_first:
        out += asks_text(asks)
    out += record_text(ctx.get("record"), ctx["day"])
    if ctx.get("record_error"):
        out += [f"THE RECORD: not built this morning ({ctx['record_error']}).", ""]
    if not asks_first:
        out += asks_text(asks)
    if ctx.get("asks_error"):
        out += [f"NEW FAMILIES ASKING TO LEAD: not read this morning ({ctx['asks_error']}).", ""]
    if ctx.get("record"):
        out += [f"THE DAY: {day:%a %m/%d}"]
    # THE MONEY, as one sum
    hedged = any((f["ticker"], f["side"]) in locked for f in fills)
    out += [f"NET {usd(T['net'])}",
            f"  {usd(T['comp']['reward'] + T['fair']['reward']):>9s}  rewards on the led "
            f"markets during their lead hours (the bot's estimate; Kalshi pays ~1.15x it)",
            f"  {usd(T['comp']['fills_usd'] + T['fair']['fills_usd']):>9s}  {nf} fill"
            f"{'s' if nf != 1 else ''} on leads, valued at the latest marks"
            + (" (a hedged one counts in the hedges)" if hedged else "")]
    priced = [f for f in fills if f.get("usd") is not None]
    if len(fills) > 1 and priced:
        b = max(priced, key=lambda f: abs(f["usd"]))
        out.append(f"  {'':9s}  biggest: {_fill_what(b)}: {usd(b['usd'])}")
    if T["locks"]:
        out.append(f"  {usd(T['locks']):>9s}  hedges completed")
    cov = ctx.get("covered_until")
    if cov is not None and cov < float(ctx.get("window_end") or 0):
        out.append(f"  (rewards counted through {_et(cov)[4:]} only, where the bot's hourly "
                   f"cache stops)")
    elif cov is None and ctx["leads"] and "covered_until" in ctx:
        out.append("  (rewards NOT counted: the bot's hourly reward cache could not be read)")
    # what needs a look, then what is only worth knowing
    out += ["", f"NEEDS A LOOK ({ctx['level']}):" if ctx["reasons"]
            else "NEEDS A LOOK: nothing."]
    out += [f"  - {r}" for r in ctx["reasons"]]
    if _gave_up(h) or _stuck(h):
        out.append(f"  (a half-done hedge is a PROBLEM when it can lose "
                   f"${LOCK_PROBLEM_USD:,.0f} or more as it stands, a WATCH under that)")
    out += [f"  FYI: {n}" for n in notes(ctx)]
    # the details: by source, each fill, where the reward came from
    src = []
    for kind, label in (("comp", "complement"), ("fair", "fair")):
        k = T[kind]
        if not (k["sides"] or k["fills"]):
            continue
        since = ""
        if k["first"] is not None and k["first"] > day_window(day)[0] + 3600:
            since = f" (from {_et(k['first'])[4:]})"
        n = k["fills"]
        unm = f", {k['unmarked']} with no price yet" if k["unmarked"] else ""
        src.append(f"  {label:<10s}  {k['sides']} side{'s' if k['sides'] != 1 else ''} on "
                   f"{k['markets']} market{'s' if k['markets'] != 1 else ''}{since}: rewards "
                   f"{usd(k['reward'])}; "
                   + (f"{n} fill{'s' if n != 1 else ''} ({k['contracts']:,.0f} contracts) "
                      f"{usd(k['fills_usd'])}{unm}" if n else "no fills"))
    if src:
        out += ["", "BY SOURCE"] + src
    if fills:
        out += ["", "FILLS ON LEADS (biggest first, valued at the latest marks; partial fills at one "
                    "price as one)"]
        for f in sorted(fills, key=lambda x: (x.get("usd") is None, -abs(x.get("usd") or 0.0),
                                              x["ts"])):
            val = "no price" if f.get("usd") is None else usd(f["usd"])
            out.append(f"  {val:>9s}  {_fill_what(f)}  ({_fill_hedge(f, locked, open_t)})")
    earners = sorted(((v, t) for t, v in rew.items() if v > 0), reverse=True)
    if earners:
        sides_of: dict = defaultdict(list)
        for (t, side), v in ctx["leads"].items():
            sides_of[t].append((side, v))
        out += ["", f"TOP EARNERS WHILE LEADING ({min(TOP_EARNERS, len(earners))} of "
                    f"{len(rew)} markets)"]
        for v, t in earners[:TOP_EARNERS]:
            sv = sides_of.get(t) or []
            kind = "fair" if any(x.get("kind") == "fair" for _s, x in sv) else "complement"
            what = " + ".join(f"{s} {x['px']}c" for s, x in sorted(sv, key=lambda p: p[0]))
            hrs = sum(e - s for s, e in _union([sp for _s, x in sv for sp in x["spans"]])) / 3600
            out.append(f"  ${v:6.2f}  {t} {what} ({kind}, led {hrs:.1f}h)")
    # the orders that stood in front of a lead, and what the bot did about each
    out += _ahead_lines(ctx)
    out += ["", f"HEDGES ON OTHER FILLS: {len(lk['opened'])} checked, {len(lk['done'])} hedged "
                f"({usd(lk['locked'])}), {len(lk['unwound'])} unwound first, "
                f"{len(lk['none'])} left as inventory -- a hedge needs "
                f"{imm.COMP_HEDGE_EDGE_C:g}c a contract after fees"]
    if lk["by_kind"]:
        out.append("  by kind: " + ", ".join(f"{kind} {n_done} of {n_open}" for kind, (
            n_open, n_done) in sorted(lk["by_kind"].items())))
    for r in lk["done"]:
        legs = ", ".join(f"{s} {float(q):g}" for s, q in (r.get("legs") or {}).items())
        out.append(f"  hedged {r.get('ticker')} {float(r.get('count') or 0):g} at "
                   f"{float(r.get('edge_c') or 0):+.1f}c a contract ({r.get('lock')}: {legs})")
    for r in h["done"]:
        out.append(f"  hedged lead {r.get('job')}: {float(r.get('count') or 0):g} at "
                   f"{float(r.get('edge_c') or 0):+.1f}c a contract")
    g = ctx["groups"]
    out += ["", "COUNTS: complement " + f"{T['comp']['sides']} sides led "
                f"({T['comp']['at_end']} at the day's end)"
                + (f", {g[0]} mutually exclusive events read ({g[1]} two-market)" if g else "")
                + f"; fair {T['fair']['sides']} sides ({T['fair']['at_end']} at the end); "
                f"lead hedge jobs {len(h['opened'])} opened, {len(h['sends'])} maker legs "
                f"rested, {len(h['leg_fills'])} leg fill(s), {len(h['refused'])} refused."]

    # the top leads by event, for reference: one line an event (a lone
    # market's in full), of those that led a while or earned
    for label, note, group in (("COMPLEMENT", "", comp),
                               ("FAIR", f", at least {imm.FAIR_LEAD_MARGIN_C}c inside the fair",
                                fair)):
        keep = {k: v for k, v in group.items()
                if sum(e - s for s, e in v["spans"]) / 3600.0 >= LIST_MIN_HOURS
                or rew.get(k[0], 0.0) >= LIST_MIN_USD}
        by_ev: dict = defaultdict(list)
        for (t, side), v in keep.items():
            by_ev["-".join(t.split("-")[:-1]) or t].append((t, side, v))
        evs = sorted(by_ev.items(), key=lambda kv: -sum(rew.get(t, 0.0) for t in
                                                       {x[0] for x in kv[1]}))
        if not evs:
            continue
        out += ["", f"{label} LEADS BY EVENT (top {min(LIST_TOP, len(evs))} of {len(evs)} by "
                    f"reward{note}; led {LIST_MIN_HOURS * 60:.0f} min+ or earned "
                    f"${LIST_MIN_USD:.2f}+)"]
        for ev, items in evs[:LIST_TOP]:
            if len(items) == 1:
                t, side, v = items[0]
                out.append(f"  {_lead_line(t, side, v, rew.get(t))}")
                continue
            ts_ = {t for t, _s, _v in items}
            sides = defaultdict(int)
            for _t, side, _v in items:
                sides[side] += 1
            hrs = [sum(e - s for s, e in v["spans"]) / 3600.0 for _t, _s, v in items]
            end = sum(1 for _t, _s, v in items if v["leading_at_end"])
            out.append(f"  {ev}: {', '.join(f'{n} {s}' + ('s' if n != 1 else '') for s, n in sorted(sides.items()))} on "
                       f"{len(ts_)} markets, led {min(hrs):.1f}-{max(hrs):.1f}h, "
                       f"${sum(rew.get(t, 0.0) for t in ts_):.2f} while leading"
                       + (f"; {end} still leading" if end else "; all ended"))
    out += ["", "Switches (run_incentive_mm.ps1, then restart_imm.ps1 -Task): "
                "IMM_COMP_LEAD=dry|off stops placing leads; IMM_COMP_HEDGE=dry|off stops "
                "the lead fills' hedge orders; IMM_LOCK=dry|off the other fills' locks; "
                "IMM_FAIR_LEAD=dry|off the fair leads."]
    return "\n".join(out)


# ---- THE RECORD (Jack 2026-12-01: "make this email more clear. what's the
# lifetime PnL of leads? how has it trended, maybe a chart? how does it
# perform by family? which events / families need to be pulled, etc").
# Every morning's day goes into a ledger, STATUS_DIR/lead_ledger/<ET day>.json
# (the sides led with their spans, source and price; the lead fills; the
# hedges' dollars), and every day in it is valued again each morning: the
# rewards from the bot's hourly estimate over the lead spans (the cache fills
# in hours an early run had not seen), each fill at its to-date value --
# Kalshi's settlement once the market settled, else the bot's last-trade mark
# while it holds the market, else the market's value now
# (imm_quoted_windows.now_values: the dashboard's to-date mark), else the
# bot's marks tail -- so a day's number moves until its markets settle, as a
# mark-to-market P&L should. A day missing from the ledger (the task did not
# run, or the ledger began after it) is rebuilt from the bot's own files,
# plain or .gz, with this email's readers.
#
# PULL: a family (the dashboard's grouping) that lost PULL_MIN_USD or more
# over the last RECENT_DAYS, is down over its life too, and led in the last
# ACTIVE_DAYS -- then a series outside those families on the same terms. A
# series already in IMM_LEAD_OFF_SERIES is history, not a reason: the family
# is judged without it (10/31-11/01's OpenRouter sweep, -$594, would read
# "pull AI & tech" for ever). Rewards are the market's whole estimate in the
# lead hours, a CEILING on what the lead added (the bot quotes those markets
# anyway), so a loss is a FLOOR on what pulling would have saved on the
# record. A pull also needs the loss to repeat: lost on PULL_MIN_DOWN_DAYS+
# of the recent days, the worst carrying at most PULL_ONE_DAY_SHARE of the
# recent loss -- one bad day is thin evidence (on 11/30's ledger two of the
# three that passed the money bar were one day: KXNDKOIL 11/19, 103% of its
# loss; KXMOONVSPEND 11/30, 112%), so it reads WATCH and names the day. The
# lever is IMM_LEAD_OFF_SERIES (series prefixes: no lead of any kind there;
# the markets still quote). WATCH: still leading and down WATCH_MIN_USD+
# lately, under the pull bar.

LEDGER_SUBDIR = "lead_ledger"           # in STATUS_DIR: one <ET day>.json a day
LEDGER_SINCE = date(2026, 10, 28)       # the first ET day with a lead (16 sides; none on 10/27)
LEDGER_FILL_MAX = 7                     # a run rebuilds at most this many missing days (~30 s each)
RECENT_DAYS = 14                        # "lately": the report's day and the 13 before it
PULL_MIN_USD = 25.0                     # PULL: lost this much or more lately, down over its life...
ACTIVE_DAYS = 3                         # ...and led in the last this many days
PULL_MIN_DOWN_DAYS = 2                  # ...on this many losing days or more lately...
PULL_ONE_DAY_SHARE = 0.75               # ...the worst of them at most this share of the loss
WATCH_MIN_USD = 10.0                    # WATCH: still leading, down this much or more lately
SERIES_NAME_MIN_USD = 5.0               # a pull names its series that lost this much or more
FAMILY_ROWS = 10                        # the family table shows this many; the rest as one row
WORST_EVENTS = 8                        # the record lists this many events that lost most
CHART_CID = "leads_chart"
SOURCE_LABEL = {"complement": "complement", "book": "book (usual price)", "model": "model fair"}


def lead_source(kind, who) -> str:
    """complement (its siblings' or strikes' books price it), book (BOOK
    LEAD: a wide quiet book's 6h usual price) or model (a model fair: rain,
    Vercel, arrays, ...)."""
    if (kind or "comp") == "comp":
        return "complement"
    return "book" if "usual price" in (who or "") else "model"


def ledger_row(ctx) -> dict:
    """The day's facts the record needs, from a built report: values are
    left out (they are taken again each morning)."""
    locked = _locked_sides(ctx)
    h = ctx["hedges"]
    return dict(
        day=ctx["day"], built=ctx.get("now"),
        sides={f"{t}|{side}": dict(kind=v.get("kind", "comp"), who=v.get("who") or "",
                                   spans=[[float(a), float(b)] for a, b in v["spans"]],
                                   px=v.get("px"), at_end=bool(v.get("leading_at_end")))
               for (t, side), v in ctx["leads"].items()},
        fills=[dict(ticker=f["ticker"], side=f["side"], ts=float(f["ts"]),
                    count=float(f["count"]), px=float(f["px"]), kind=f.get("kind", "comp"),
                    locked=(f["ticker"], f["side"]) in locked) for f in ctx["fills"]],
        lead_locks=float(h.get("locked") or 0.0),
        other_locks=float((h.get("locks") or {}).get("locked") or 0.0))


def _log_lines_near(day):
    """parse_leads' lines (lead lines and restart banners) of the day logs
    named for the day before and the day itself, plain or .gz -- a day log
    runs from the bot's ~08:00 ET restart to the next, so those two hold the
    ET day and the leads open at its start. None with neither on disk."""
    paths = [imm_logfiles.resolve(os.path.join(imm.STATUS_DIR,
                                               f"incentive-mm-{day + timedelta(days=k)}.log"))
             for k in (-1, 0)]
    paths = [p for p in paths if os.path.exists(p)]
    if not paths:
        return None

    def lines():
        for p in paths:
            with imm_logfiles.open_text(p, errors="replace") as fh:
                for line in fh:
                    if " lead" in line or "=== incentive_mm" in line:
                        yield line
    return lines()


def rebuild_row(day, now):
    """A ledger day rebuilt from the bot's files with the report's own
    readers (no hedge jobs: those are today's); None without its day logs."""
    a_ts, b_ts = day_window(day)
    lines = _log_lines_near(day)
    if lines is None:
        return None
    leads = parse_leads(lines, a_ts, b_ts)["leads"]
    fills = []
    if leads:
        fills = lead_fills(list(jsonl_rows("fills", a_ts - ORDERS_LOOKBACK_SECS, b_ts)), leads,
                           order_rows({t for t, _s in leads}, a_ts, b_ts))
        fills = [f for f in fills if a_ts <= f["ts"] < b_ts]
    rows = [r for r in jsonl_rows("comp_hedge", a_ts, b_ts) if a_ts <= row_ts(r) < b_ts]
    return ledger_row(dict(day=day.isoformat(), leads=leads, fills=fills,
                           hedges=hedge_summary(rows, [], b_ts), now=now.isoformat()))


def ledger_path(day_iso: str) -> str:
    return os.path.join(imm.STATUS_DIR, LEDGER_SUBDIR, f"{day_iso}.json")


def save_row(row: dict) -> None:
    p = ledger_path(row["day"])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(row, fh)
    os.replace(p + ".tmp", p)


def load_ledger(last_day) -> list:
    """The ledger's days up to `last_day`, oldest first."""
    out = []
    for fn in sorted(glob.glob(os.path.join(imm.STATUS_DIR, LEDGER_SUBDIR, "*.json"))):
        try:
            with open(fn, encoding="utf-8") as fh:
                r = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and str(r.get("day") or "") <= last_day.isoformat() \
                and isinstance(r.get("sides"), dict) and isinstance(r.get("fills"), list):
            out.append(r)
    return sorted(out, key=lambda r: r["day"])


def update_ledger(ctx, now, write: bool = True, fill_max: int = LEDGER_FILL_MAX) -> list:
    """The ledger through the report's day: its day from this report, and up
    to `fill_max` missing days rebuilt, newest first (older ones are left for
    later runs, and the log says how many). write=False (--dry) keeps it all
    in memory."""
    day = date.fromisoformat(ctx["day"])
    rows = {r["day"]: r for r in load_ledger(day)}
    rows[ctx["day"]] = ledger_row(ctx)
    if write:
        try:
            save_row(rows[ctx["day"]])
        except OSError as e:
            log(f"! lead ledger: {ctx['day']} not written ({e!r})")
    missing, d = [], LEDGER_SINCE
    while d < day:
        if d.isoformat() not in rows:
            missing.append(d)
        d += timedelta(days=1)
    for d in list(reversed(missing))[:fill_max]:
        try:
            row = rebuild_row(d, now)
        except Exception as e:  # noqa: BLE001  (a bad old day must not stop the email)
            log(f"! lead ledger: {d} not rebuilt ({e!r})".encode("ascii", "replace").decode("ascii"))
            continue
        if row is None:
            continue
        rows[row["day"]] = row
        if write:
            try:
                save_row(row)
            except OSError as e:
                log(f"! lead ledger: {d} not written ({e!r})")
    if len(missing) > fill_max:
        log(f"lead ledger: {len(missing) - fill_max} older missing day(s) left for later runs")
    return [rows[k] for k in sorted(rows)]


def value_now(tickers, a_ts: float, now_ts: float) -> dict:
    """{ticker: (YES cents now, source)}: the dashboard's to-date value
    (imm_quoted_windows.now_values: "settled", "held" at the bot's last-trade
    mark, or "market" at the market's value now), else the bot's marks tail
    ("mark", load_marks) for any it cannot value."""
    out: dict = {}
    try:
        import imm_quoted_windows as qw
        cache = os.path.join(imm.STATUS_DIR, "dashboard", "cache")
        held, _at = qw.latest_held_marks(imm.STATUS_DIR, now_ts)
        out = qw.now_values(set(tickers), qw.load_settlements(imm.STATUS_DIR, a_ts, now_ts), held,
                            qw._load_json(os.path.join(cache, "markets_meta.json"), {}) or {})
    except Exception as e:  # noqa: BLE001  (the marks tail still values the held ones)
        log(f"! to-date values not read ({e!r}); the marks tail alone"
            .encode("ascii", "replace").decode("ascii"))
    rest = set(tickers) - set(out)
    if rest:
        m = load_marks(a_ts, now_ts)
        out.update({t: (m[t], "mark") for t in rest if t in m})
    return out


_FAMILY_FN = None


def family_of(series: str) -> str:
    """The dashboard's family for a series (imm_dashboard.family_of, through
    imm_quoted_windows), else the series."""
    global _FAMILY_FN
    if _FAMILY_FN is None:
        try:
            import imm_quoted_windows as qw
            _FAMILY_FN = qw.default_family_fn(os.path.join(imm.STATUS_DIR, "dashboard", "cache"))
        except Exception:  # noqa: BLE001
            _FAMILY_FN = lambda s: (s, s)   # noqa: E731
    try:
        return _FAMILY_FN(series)[0] or series
    except Exception:  # noqa: BLE001
        return series


def _losing_p(daily: list):
    """One-sided sign-flip p that the mean day loses (None under 5 days)."""
    if len(daily) < 5:
        return None
    try:
        import imm_quoted_windows as qw
        return qw.sign_flip_p([-x for x in daily], greater=True)
    except Exception:  # noqa: BLE001
        return None


def record(rows: list, now, cache=None):
    """Every ledger day valued now: {"days": [per day: rew, fills_usd, n,
    ct, unpriced, locks, net, sides], "groups": {"family" / "source" /
    "series" / "event": {key: totals}}, "pulls", "watch", "windows",
    "first", "last", "sources"} -- None for an empty ledger."""
    if not rows:
        return None
    now_ts = now.timestamp()
    first, last = date.fromisoformat(rows[0]["day"]), date.fromisoformat(rows[-1]["day"])
    cache = read_hourly_cache() if cache is None else cache
    if not cache:
        # without the bot's hourly estimate every day reads $0 of reward: a
        # lifetime of fills alone, and pulls on families that earn (12/01
        # 14:12Z: the cache deleted, a dry run read "lifetime -$2,351 | pull
        # Sports & awards" against +$512 with it)
        raise RuntimeError(f"the hourly reward cache ({HOURLY_CACHE_FILE}) could not be read")
    vals = value_now({f["ticker"] for r in rows for f in r["fills"]}, day_window(first)[0], now_ts)
    groups: dict = {k: {} for k in ("family", "live", "source", "series", "event")}
    off = tuple(imm.LEAD_OFF_SERIES)
    days = []

    def bump(t, d, src, rew=0.0, usd=None, n=0, ct=0.0):
        ser = t.split("-")[0]
        fam = family_of(ser)
        keys = [("family", fam), ("source", src), ("series", ser),
                ("event", "-".join(t.split("-")[:-1]) or t)]
        if not (off and ser.startswith(off)):     # the family as it leads today
            keys.append(("live", fam))
        for kind, key in keys:
            g = groups[kind].setdefault(key, dict(rew=0.0, fills_usd=0.0, n=0, ct=0.0,
                                                  unpriced=0, daily=defaultdict(float),
                                                  last=d, family=fam, sources=set(),
                                                  members=defaultdict(float), markets=set(),
                                                  mdaily=defaultdict(lambda: defaultdict(float))))
            g["rew"] += rew
            g["n"] += n
            g["ct"] += ct
            g["daily"][d] += rew + (usd or 0.0)
            if usd is None:
                g["unpriced"] += n
            else:
                g["fills_usd"] += usd
            g["last"] = max(g["last"], d)
            g["sources"].add(src)
            g["markets"].add(t)
            if kind != "series":
                g["members"][ser] += rew + (usd or 0.0)
                g["mdaily"][ser][d] += rew + (usd or 0.0)

    srcs: dict = defaultdict(int)
    for r in rows:
        d = r["day"]
        a_ts, b_ts = day_window(date.fromisoformat(d))
        leads, src_of = {}, {}
        for k, v in r["sides"].items():
            t, side = k.rsplit("|", 1)
            leads[(t, side)] = {"spans": v.get("spans") or []}
            src_of.setdefault(t, lead_source(v.get("kind"), v.get("who")))
        rew = lead_rewards(leads, load_hourly(a_ts, b_ts, cache)[0]) if leads else {}
        D = dict(day=d, rew=sum(rew.values()), fills_usd=0.0, n=0, ct=0.0, unpriced=0,
                 locks=float(r.get("lead_locks") or 0.0) + float(r.get("other_locks") or 0.0),
                 sides=len(r["sides"]))
        for t, v in rew.items():
            bump(t, d, src_of[t], rew=v)
        for f in r["fills"]:
            t = f["ticker"]
            v = vals.get(t)
            usd = (0.0 if f.get("locked") else None if v is None else
                   (v[0] - f["px"]) * f["count"] / 100.0 * (1 if f["side"] == "bid" else -1))
            if not f.get("locked"):
                srcs[v[1] if v else "none"] += 1
            bump(t, d, src_of.get(t, lead_source(f.get("kind"), "")), usd=usd, n=1, ct=f["count"])
            D["n"] += 1
            D["ct"] += f["count"]
            if usd is None:
                D["unpriced"] += 1
            else:
                D["fills_usd"] += usd
        D["net"] = D["rew"] + D["fills_usd"] + D["locks"]
        days.append(D)
    recent_from = (last - timedelta(days=RECENT_DAYS - 1)).isoformat()
    active_from = (last - timedelta(days=ACTIVE_DAYS - 1)).isoformat()
    for kind, gs in groups.items():
        for key, g in gs.items():
            g["net"] = g["rew"] + g["fills_usd"]
            rd = {dd: v for dd, v in g["daily"].items() if dd >= recent_from}
            g["recent"] = sum(rd.values())
            g["recent_down"] = sum(1 for v in rd.values() if v < 0)
            g["recent_worst"] = min(rd.items(), key=lambda kv: kv[1]) if rd else None
            g["members_recent"] = {m: sum(v for dd, v in md.items() if dd >= recent_from)
                                   for m, md in g.pop("mdaily").items()}
            g["days"] = len(g["daily"])
            g["down"] = sum(1 for v in g["daily"].values() if v < 0)
            g["active"] = g["last"] >= active_from
            g["worst"] = min(g["daily"].items(), key=lambda kv: kv[1]) if g["daily"] else None
            g["off"] = bool(kind == "series" and off and key.startswith(off))
            g["p"] = (_losing_p([g["daily"][dd] for dd in sorted(g["daily"])])
                      if kind in ("live", "series") else None)

    def money(g):                  # the money bar: still leading, losing lately and for life
        return g["active"] and g["recent"] <= -PULL_MIN_USD and g["net"] < 0 and not g["off"]

    def repeats(g):                # ...and not one bad day
        wv = g["recent_worst"][1] if g["recent_worst"] else 0.0
        return g["recent_down"] >= PULL_MIN_DOWN_DAYS and wv >= PULL_ONE_DAY_SHARE * g["recent"]

    pulls, watch = [], []
    for key, g in sorted(groups["live"].items(), key=lambda kv: kv[1]["recent"]):
        if money(g) and repeats(g):
            pulls.append(dict(level="family", name=key, g=g, series=_losers(g)))
    pulled = {p["name"] for p in pulls}
    for key, g in sorted(groups["series"].items(), key=lambda kv: kv[1]["recent"]):
        if g["family"] in pulled or not money(g):
            continue
        if repeats(g):
            pulls.append(dict(level="series", name=key, g=g, series=[key]))
        else:
            wd, wv = g["recent_worst"]
            watch.append(dict(level="series", name=key, g=g,
                              why=f"one day: {_md(wd)} {usd0(wv)} of the {usd0(g['recent'])}"))
    named = pulled | {p["g"]["family"] for p in pulls} | {w["g"]["family"] for w in watch}
    for key, g in sorted(groups["live"].items(), key=lambda kv: kv[1]["recent"]):
        if key not in named and g["active"] and g["recent"] <= -WATCH_MIN_USD:
            watch.append(dict(level="family", name=key, g=g, why=""))

    def window(n):
        lo = (last - timedelta(days=n - 1)).isoformat() if n else ""
        ds = [D for D in days if D["day"] >= lo]
        return dict(days=len(ds), rew=sum(D["rew"] for D in ds),
                    fills_usd=sum(D["fills_usd"] for D in ds), n=sum(D["n"] for D in ds),
                    ct=sum(D["ct"] for D in ds), unpriced=sum(D["unpriced"] for D in ds),
                    locks=sum(D["locks"] for D in ds), net=sum(D["net"] for D in ds))
    return dict(days=days, groups=groups, pulls=pulls, watch=watch, first=first.isoformat(),
                last=last.isoformat(), sources=dict(srcs),
                windows=[("The day", window(1)), ("Last 7 days", window(7)),
                         ("Last 30 days", window(30)), ("Since " + _md(first), window(0))])


def _md(d) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d:%b} {d.day}"


def _losers(g) -> list:
    """The series of a pulled family that lost SERIES_NAME_MIN_USD or more
    over the last RECENT_DAYS, worst first (the ones the switch should name)."""
    return [s for s, v in sorted(g["members_recent"].items(), key=lambda kv: kv[1])
            if v <= -SERIES_NAME_MIN_USD]


def pull_new(rec) -> list:
    """The pulls' series that no IMM_LEAD_OFF_SERIES prefix covers yet."""
    have = list(imm.LEAD_OFF_SERIES)
    out = []
    for p in rec["pulls"]:
        for s in p["series"]:
            if not s.startswith(tuple(have)):
                have.append(s)
                out.append(s)
    return out


def pull_switch(rec) -> str:
    """The IMM_LEAD_OFF_SERIES value with the pulls' series added (prefix
    matches: a series a listed prefix already covers is not repeated). The
    quick switch only: the variable replaces the whole list, so a copy in the
    launcher misses what the code adds later -- the lasting way is
    LEAD_OFF_PULLED in incentive_mm.py (pull_new's series; 12/01 KXMOONVSPEND)."""
    return ",".join(list(imm.LEAD_OFF_SERIES) + pull_new(rec))


def chart_png(rec):
    """Two charts on one date axis, as a PNG: the running totals since the
    first day -- net (blue, the thick line), the rewards while leading (aqua)
    and the fills at today's values with the hedges (orange), each labelled
    at its end -- over each day's net (green / red columns from $0). None
    when matplotlib is missing or there are under two days."""
    days = rec["days"] if rec else []
    if len(days) < 2:
        return None
    try:
        import io
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        from matplotlib.ticker import FuncFormatter
    except Exception as e:  # noqa: BLE001
        log(f"! leads chart not drawn (matplotlib): {e!r}")
        return None
    xs = [datetime.strptime(D["day"], "%Y-%m-%d") for D in days]
    run = {"net": [], "rew": [], "fills": []}
    a = {"net": 0.0, "rew": 0.0, "fills": 0.0}
    for D in days:
        a["net"] += D["net"]
        a["rew"] += D["rew"]
        a["fills"] += D["fills_usd"] + D["locks"]
        for k in run:
            run[k].append(a[k])
    money = FuncFormatter(lambda v, _p: f"{'-' if v < 0 else ''}${abs(v):,.0f}")
    plt.rcParams.update({"font.family": ["Segoe UI", "Arial", "DejaVu Sans"], "font.size": 9})
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.2, 4.4), dpi=150, sharex=True,
                                   gridspec_kw={"height_ratios": [2.2, 1], "hspace": 0.3})
    fig.patch.set_facecolor("white")
    for ax in (ax1, ax2):
        ax.set_facecolor("white")
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.spines["bottom"].set_color(LINE)
        ax.grid(axis="y", color="#e8ebef", linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(colors=MUTED, length=0)
        ax.yaxis.set_major_formatter(money)
        ax.axhline(0, color="#8c959f", linewidth=0.8, zorder=1)
    for k, label, color, w in (("rew", "Rewards while leading (modelled)", "#1baf7a", 1.6),
                               ("fills", "Fills at today's values", "#eb6834", 1.6),
                               ("net", "Net", "#2a78d6", 2.4)):
        ax1.plot(xs, run[k], color=color, linewidth=w, label=label, solid_capstyle="round",
                 solid_joinstyle="round", zorder=3 if k == "net" else 2)
        ax1.annotate(f"{'-' if run[k][-1] < 0 else '+'}${abs(run[k][-1]):,.0f}",
                     (xs[-1], run[k][-1]), xytext=(6, 0), textcoords="offset points",
                     va="center", color=INK, fontsize=8.5,
                     fontweight="bold" if k == "net" else "normal")
    ax1.scatter([xs[-1]], [run["net"][-1]], s=28, color="#2a78d6", edgecolor="white",
                linewidth=1.5, zorder=4)
    ax1.legend(loc="upper left", frameon=False, fontsize=8, ncol=3, handlelength=1.6,
               labelcolor=INK, bbox_to_anchor=(0, 1.02))
    ax1.set_title("Running total since " + _md(rec["first"]), loc="left", color=INK,
                  fontsize=10, fontweight="bold", pad=16)
    nets = [D["net"] for D in days]
    ax2.bar(xs, nets, width=0.7, color=[GOOD if v >= 0 else BAD for v in nets], zorder=3)
    ax2.set_title("Each day's net", loc="left", color=INK, fontsize=10, fontweight="bold", pad=6)
    ax2.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax1.set_xlim(xs[0] - timedelta(days=1), xs[-1] + timedelta(days=5))
    fig.subplots_adjust(left=0.1, right=0.98, top=0.88, bottom=0.08)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


# ---- the HTML email, laid out like the cheap-side and nights emails (Jack
# 2026-11-30: "fix the join wait email and leads email, to be more like the
# night quotes and cheap books email so its clear and easy to read"). The
# same numbers as render_text, which stays the plain-text part.

INK, MUTED, LINE, GOOD, BAD, AMBER, BAND = ("#1f2328", "#59636e", "#d1d9e0", "#1a7f37", "#cf222e",
                                            "#9a6700", "#f6f8fa")
S_TD = f"padding:5px 8px;border-top:1px solid {LINE};font-size:13px;vertical-align:top"
S_TH = (f"padding:5px 8px;border-bottom:2px solid {LINE};font-size:12px;color:{MUTED};font-weight:600;"
        f"text-align:left")
S_BAND = f"padding:7px 8px 4px 8px;border-top:1px solid {LINE};font-size:13px;font-weight:600;background:{BAND}"
S_SMALL = f"color:{MUTED};font-size:11px"
S_P = "margin:0 0 10px 0;font-size:13px"
S_H3 = "margin:12px 0 2px 0;font-size:15px"
S_NOTE = f"margin:0 0 10px 0;color:{MUTED};font-size:12px"
S_UL = "margin:4px 0 12px 0;padding-left:20px;font-size:13px"
HTML_FILL_ROWS = 25             # the fills table shows this many; the rest as one line
LEVEL_COLOR = {"OK": GOOD, "WATCH": AMBER, "PROBLEM": BAD}


def _esc(s) -> str:
    return _html.escape(str(s), quote=False)


def _col(x: float, bold: bool = False) -> str:
    x = round(float(x), 2) + 0.0
    s = f'<span style="color:{INK if x == 0 else GOOD if x > 0 else BAD}">{usd(x)}</span>'
    return f"<b>{s}</b>" if bold else s


def _small(s) -> str:
    return f'<br><span style="{S_SMALL}">{s}</span>' if s else ""


def _tbl(head, rows) -> str:
    """A table like the cheap-side email's; a row that is a string is a band
    across the table."""
    th = "".join(f'<th style="{S_TH}">{_esc(h)}</th>' for h in head)
    out = []
    for r in rows:
        if isinstance(r, str):
            out.append(f'<tr><td colspan="{len(head)}" style="{S_BAND}">{r}</td></tr>')
        else:
            out.append("<tr>" + "".join(f'<td style="{S_TD}">{x}</td>' for x in r) + "</tr>")
    return f'<table style="border-collapse:collapse;margin:6px 0 14px 0"><tr>{th}</tr>{"".join(out)}</table>'


def _ul(items, style: str = S_UL) -> str:
    return (f'<ul style="{style}">' + "".join(f'<li style="margin:2px 0">{i}</li>' for i in items)
            + "</ul>")


def _hhmm(ts: float) -> str:
    return f"{datetime.fromtimestamp(ts, timezone.utc).astimezone(imm.ET):%H:%M}"


def _ahead_html(ctx) -> list:
    """ORDERS IN FRONT OF A LEAD as tables: the same spells, rule and medians
    as _ahead_lines."""
    ah = ctx.get("ahead")
    if ah is None or not ctx["leads"]:
        return []
    h = [f'<h3 style="{S_H3}">Orders in front of a lead</h3>']
    if ah.get("error"):
        return h + [f'<p style="{S_P}">Not read: {_esc(ah["error"])}.</p>']
    bar = hold_bar()
    gone = len(ah.get("events") or []) - len(_decided(ah.get("events") or []))
    ev = _decided(ah.get("events") or [])
    if not ev:
        return h + [f'<p style="{S_P}">None ({ah.get("rows", 0):,} books of leading markets in '
                    f'{ah.get("files", 0)} book_depth file(s)'
                    + (f"; {gone} spell(s) ended with the lead off" if gone else "") + ").</p>"]
    S = ahead_summary(ev)                   # each spell against the bar of its time
    sides = {(e["t"], e["side"]) for e in ev}
    went = datetime.fromtimestamp(HOLD_ALWAYS_SINCE, timezone.utc).astimezone(imm.ET)
    since = f"{went:%H:%M} ET {went:%m/%d}"
    if bar > 1.0:
        rule = "Every order in front is fought (IMM_COMP_LEAD_HOLD_SMALL=0)."
    elif bar <= 0:
        rule = ("The rule: a lead stays put whatever rests in front of it (Jack 11/01: \"Yes, hold "
                "always\")"
                + (f"; until {since} it held while it kept {HALF_BAR:.0%} of its side and moved "
                   f"up below that" if any(e["last"] < HOLD_ALWAYS_SINCE for e in ev) else "")
                + join_rule(ev) + ".")
    else:
        rule = (f"The rule: a lead stays put while it keeps {bar:.0%} of its side, and moves up "
                f"toward the model below that (Jack 10/30: \"Hold at one half\").")
    h.append(f'<p style="{S_P}">{len(ev)} time{"s" if len(ev) != 1 else ""} an order rested ahead '
             f'of a lead, on {len(sides)} lead side{"s" if len(sides) != 1 else ""} (one spell at one '
             f'lead price, however the orders in front came and went). {_esc(rule)}</p>')
    rows = []
    if S["held"]:
        kept = [e["kept"] for e in S["held"]]
        rows.append(["held", f"{len(S['held']):,}",
                     f"stayed put, kept a median {_med(kept):.0%} of its side (lowest {min(kept):.0%}), "
                     f"a median {_med([e['ahead'] for e in S['held']]):,.0f} lots in front"])
    fbar = bar if 0 < bar <= 1.0 else HALF_BAR
    other = "other " if S["joined"] else ""
    for k in ("fought", "joined", "chased"):
        g = S[k]
        if not g:
            if k == "chased":
                rows.append(["chased", "0",
                             f"no {other}lead moved up for an order in front" if bar <= 0
                             else f"none moved up while it kept {bar:.0%} of its side"])
            continue
        walked = [e["moved"] for e in g]
        if k == "fought":
            what = "moved up" if bar > 1.0 else f"kept under {fbar:.0%}, moved up"
            note = (f"; all of them before the hold-always rule went live ({since})"
                    if bar <= 0 else "")
        elif k == "joined":
            what = f"kept under {_join_pct()} of its side, moved up to share the best price,"
            note = ""
        else:
            what = ("moved up though the rule held it," if bar <= 0
                    else f"moved up though it kept {bar:.0%} or more,")
            before = sum(1 for e in g if e["ts"] < HOLD_HALF_SINCE)
            note = (f"; {'all' if before == len(g) else before} of them before the rule went "
                    f"live ({_et(HOLD_HALF_SINCE)[4:]} 10/30)" if before else "")
        rows.append([k, f"{len(g):,}",
                     f"{_esc(what)} a median {_med(walked):.0f}c toward the model "
                     + _small(f"{sum(walked)}c in all; a median {_med([e['ahead'] for e in g]):,.0f} "
                              f"lots in front{_esc(note)}")])
    if S["under"]:
        rows.append([f"under {fbar:.0%}", f"{len(S['under']):,}",
                     "stayed put: the order in front sat at or past the lead's cap, or left within "
                     "a cycle"])
    if S["down"]:
        rows.append(["moved down", f"{len(S['down']):,}", "moved its price down"])
    if gone:
        rows.append(["lead off", f"{gone:,}", "ended with the lead off (a gate hold, an off, a cap "
                                               "below its own rungs): not counted above"])
    h.append(_tbl(["what the bot did", "times", ""], rows))
    by_side: dict = defaultdict(list)
    for e in ev:
        by_side[(e["t"], e["side"])].append(e)
    top = sorted(by_side.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:AHEAD_LIST]
    srows = []
    for (t, side), g in top:
        s = ahead_summary(g)
        held = [e["kept"] for e in s["held"]]
        parts = [f"held {len(held)}" + (f" ({min(held):.0%}-{max(held):.0%})" if held else "")]
        parts += [f"{k} {len(s[k])}" for k in ("fought", "joined", "chased", "under", "down")
                  if s[k]]
        srows.append([_esc(t) + _small(side), "fair" if g[0]["kind"] == "fair" else "complement",
                      f"{len(g):,}", _esc(", ".join(parts))])
    h.append(f'<p style="{S_P}">Most often ({len(top)} of {len(by_side)} sides):</p>')
    h.append(_tbl(["lead side", "source", "times", "what the bot did"], srows))
    return h


def _fams_rows(rec):
    """(shown, rest): the family rows, worst net first, FAMILY_ROWS of them
    -- every flagged family among them -- and the others folded into one."""
    fams = sorted(rec["groups"]["family"].items(), key=lambda kv: kv[1]["net"])
    flagged = {p["g"]["family"] for p in rec["pulls"]} | {w["g"]["family"] for w in rec["watch"]}
    shown = [kv for kv in fams if kv[0] in flagged]
    for kv in sorted(fams, key=lambda kv: -abs(kv[1]["net"])):
        if len(shown) >= FAMILY_ROWS:
            break
        if kv not in shown:
            shown.append(kv)
    shown.sort(key=lambda kv: kv[1]["net"])
    rest = [kv for kv in fams if kv not in shown]
    return shown, rest


def _flag(rec, name) -> str:
    if any(p["name"] == name and p["level"] == "family" for p in rec["pulls"]):
        return "PULL"
    if any(p["g"]["family"] == name for p in rec["pulls"] if p["level"] == "series"):
        return "pull a series"
    if any(w["name"] == name or w["g"]["family"] == name for w in rec["watch"]):
        return "watch"
    return ""


def _pull_line(rec, p) -> str:
    g = p["g"]
    what = "family" if p["level"] == "family" else f"series, {g['family']}"
    named = (", ".join(f"{s} {usd0(g['members_recent'].get(s, 0.0))}" for s in p["series"][:6])
             if p["level"] == "family" else "")
    more = len(p["series"]) - 6
    wd, wv = g["worst"] or (None, 0.0)
    share = (f"; the worst day, {_md(wd)}, {usd0(wv)}"
             + (f" ({wv / g['recent'] * 100:.0f}% of the {RECENT_DAYS}-day loss)"
                if wd and wd >= (date.fromisoformat(rec["last"]) - timedelta(
                    days=RECENT_DAYS - 1)).isoformat() and g["recent"] < 0 else "")
             if wd and wv < 0 else "")
    return (f"{p['name']} ({what}): {usd0(g['recent'])} in the last {RECENT_DAYS} days, "
            f"{usd0(g['net'])} over its {g['days']} day{'s' if g['days'] != 1 else ''} led "
            f"(rewards {usd0(g['rew'])}, {g['n']} fill{'s' if g['n'] != 1 else ''} "
            f"{usd0(g['fills_usd'])}); lost on {g['down']} of those days{share}"
            + (f"; sign-flip p {g['p']:.2f} over its days ("
               + ("could be chance" if g["p"] > 0.10 else "unlikely to be chance") + ")"
               if g.get("p") is not None else "")
            + f"; last led {_md(g['last'])}"
            + (f". Series: {named}" + (f" and {more} more" if more > 0 else "")
               if p["level"] == "family" and named else ""))


def _off_part(g) -> float:
    """What a family's series now in IMM_LEAD_OFF_SERIES made (history)."""
    off = tuple(imm.LEAD_OFF_SERIES)
    return sum(v for s, v in g["members"].items() if off and s.startswith(off))


def _watch_line(w) -> str:
    g = w["g"]
    what = "family" if w["level"] == "family" else f"series, {g['family']}"
    return (f"{w['name']} ({what}): {usd0(g['recent'])} in the last {RECENT_DAYS} days, "
            f"{usd0(g['net'])} over its life; "
            + (w.get("why") or f"lost on {g['recent_down']} of the recent days")
            + f"; last led {_md(g['last'])}")


def _event_rows(rec) -> list:
    evs = sorted(rec["groups"]["event"].items(), key=lambda kv: kv[1]["net"])
    return [(k, g) for k, g in evs if g["net"] < 0][:WORST_EVENTS]


def record_text(rec, day_iso: str) -> list:
    """THE RECORD for the plain-text part."""
    if not rec:
        return []
    out = [f"THE RECORD: every day since {_md(rec['first'])}, valued this morning (rewards = the "
           f"bot's estimate while leading; fills at the settlement, else today's mark)"]
    for label, w in rec["windows"]:
        out.append(f"  {label:<14s} net {usd(w['net']):>10s}  rewards {usd(w['rew']):>10s}  "
                   f"{w['n']:,} fills ({w['ct']:,.0f} ct) {usd(w['fills_usd']):>10s}"
                   + (f"  hedges {usd(w['locks'])}" if w["locks"] else "")
                   + (f"  ({w['unpriced']} fills with no value yet)" if w["unpriced"] else ""))
    life = rec["windows"][-1][1]
    if life["days"]:
        out.append(f"  {'':14s} {usd(life['net'] / life['days'])} a day on average")
    out += ["", f"PULL (lost ${PULL_MIN_USD:,.0f}+ in the last {RECENT_DAYS} days, down over its "
                f"life, led in the last {ACTIVE_DAYS}):" if rec["pulls"] else
            f"PULL: nothing (no family or series still leading lost ${PULL_MIN_USD:,.0f}+ in the "
            f"last {RECENT_DAYS} days and over its life)."]
    for p in rec["pulls"]:
        out.append(f"  - {_pull_line(rec, p)}")
    if rec["pulls"]:
        out.append(f"  To pull them: add {', '.join(pull_new(rec))} to LEAD_OFF_PULLED in "
                   f"incentive_mm.py (the bot relaunches on the save; no leads there, the markets "
                   f"still quote). The quick switch instead: IMM_LEAD_OFF_SERIES={pull_switch(rec)} "
                   f"in run_incentive_mm.ps1, then restart_imm.ps1 -Task -- it replaces the whole "
                   f"list. The rewards above are a ceiling on what the lead added, so each loss is "
                   f"the least pulling would have saved.")
    if rec["watch"]:
        out.append("WATCH (still leading, down lately, under the pull bar):")
        out += [f"  - {_watch_line(w)}" for w in rec["watch"]]
    shown, rest = _fams_rows(rec)
    out += ["", "BY FAMILY (lifetime, worst first): net = rewards + fills"]
    for k, g in shown:
        fl = _flag(rec, k)
        offp = _off_part(g)
        out.append(f"  {usd0(g['net']):>8s}  {k}: rewards {usd0(g['rew'])}, {g['n']} fills "
                   f"{usd0(g['fills_usd'])}; last {RECENT_DAYS} days {usd0(g['recent'])}; "
                   f"{g['days']} days led, last {_md(g['last'])}; "
                   + "/".join(sorted(g["sources"]))
                   + (f"; {usd0(offp)} of it in series now off" if abs(offp) >= 0.5 else "")
                   + (f"  [{fl}]" if fl else ""))
    if rest:
        out.append(f"  {usd0(sum(g['net'] for _k, g in rest)):>8s}  {len(rest)} more families")
    ev = _event_rows(rec)
    if ev:
        out += ["", "EVENTS THAT LOST MOST (lifetime)"]
        for k, g in ev:
            now_ = " LEADING NOW" if g["last"] == rec["last"] else f" last led {_md(g['last'])}"
            out.append(f"  {usd0(g['net']):>8s}  {k} ({g['family']}): rewards {usd0(g['rew'])}, "
                       f"{g['n']} fills {usd0(g['fills_usd'])};{now_}")
    src = sorted(rec["groups"]["source"].items(), key=lambda kv: kv[1]["net"])
    if src:
        out += ["", "BY SOURCE (lifetime): " + "; ".join(
            f"{SOURCE_LABEL.get(k, k)} {usd0(g['net'])} (rewards {usd0(g['rew'])}, {g['n']} fills "
            f"{usd0(g['fills_usd'])})" for k, g in src)]
    return out + [""]


def record_html(rec, day_iso: str, png) -> list:
    """THE RECORD for the HTML part: the windows, the chart, what to pull,
    the families, the events that lost most, the sources."""
    if not rec:
        return []
    h = [f'<h3 style="{S_H3}">The record since {_esc(_md(rec["first"]))}</h3>']
    rows = []
    for label, w in rec["windows"]:
        bold = label.startswith("Since")
        rows.append([f"<b>{_esc(label)}</b>" if bold else _esc(label),
                     _col(w["net"], True),
                     _col(w["net"] / w["days"]) if w["days"] else "-",
                     usd(w["rew"]),
                     (f"{w['n']:,}" + _small(f"{w['ct']:,.0f} contracts")) if w["n"] else "0",
                     (_col(w["fills_usd"]) + _small(f"{w['unpriced']} with no value yet"
                                                    if w["unpriced"] else "")) if w["n"] else "-",
                     _col(w["locks"]) if w["locks"] else "-"])
    h.append(_tbl(["", "net", "a day", "rewards while leading (modelled)", "fills",
                   "fills at today's values", "hedges"], rows))
    if png:
        h.append(f'<div style="margin:4px 0 4px"><img src="cid:{CHART_CID}" width="720" '
                 f'style="max-width:100%;height:auto;display:block" alt="Running totals of the '
                 f'leads since {_esc(_md(rec["first"]))}: net, rewards while leading and fills, '
                 f'over each day\'s net"></div>')
    h.append(f'<p style="{S_NOTE}">Every day is valued again each morning: a fill at Kalshi\'s '
             f'settlement once its market settles, else today\'s mark, so past days move until '
             f'their markets settle. Rewards are the bot\'s own estimate for the led markets in '
             f'their lead hours (Kalshi pays ~1.15x it), and the whole market\'s: a ceiling on '
             f'what the lead itself added.</p>')

    # what to pull
    h.append(f'<h3 style="{S_H3}">Pull</h3>')
    if rec["pulls"]:
        h.append(_ul([f'<b style="color:{BAD}">{_esc(p["name"])}</b>: '
                      + _esc(_pull_line(rec, p).split(": ", 1)[1]) for p in rec["pulls"]]))
        h.append(f'<p style="{S_P}">To pull them: add <code>{_esc(", ".join(pull_new(rec)))}'
                 f'</code> to <code>LEAD_OFF_PULLED</code> in incentive_mm.py (the bot relaunches on '
                 f'the save). No leads of any kind there; the markets still quote. The quick switch '
                 f'instead: <code>IMM_LEAD_OFF_SERIES={_esc(pull_switch(rec))}</code> in '
                 f'run_incentive_mm.ps1, then restart_imm.ps1 -Task; it replaces the whole list.</p>')
        h.append(f'<p style="{S_NOTE}">A pull: lost ${PULL_MIN_USD:,.0f} or more in the last '
                 f'{RECENT_DAYS} days, down over its life too, and led in the last {ACTIVE_DAYS} '
                 f'(series already in IMM_LEAD_OFF_SERIES left out). Since the rewards are a '
                 f'ceiling on what the lead added, each loss is the least pulling would have saved '
                 f'on this record; one bad day is thin evidence.</p>')
    else:
        h.append(f'<p style="{S_P}">Nothing: no family or series still leading lost '
                 f'${PULL_MIN_USD:,.0f}+ in the last {RECENT_DAYS} days and over its life.</p>')
    if rec["watch"]:
        h.append(f'<p style="{S_P};margin-bottom:2px"><b style="color:{AMBER}">Watch</b> (still '
                 f'leading, down lately, under the pull bar):</p>')
        h.append(_ul([f'<b>{_esc(w["name"])}</b>: ' + _esc(_watch_line(w).split(": ", 1)[1])
                      for w in rec["watch"]]))

    # by family
    shown, rest = _fams_rows(rec)
    frows = []
    for k, g in shown:
        fl = _flag(rec, k)
        color = BAD if fl.lower().startswith("pull") else AMBER if fl == "watch" else MUTED
        frows.append([_esc(k) + _small(_esc(", ".join(SOURCE_LABEL.get(s, s)
                                                     for s in sorted(g["sources"])))),
                      f"{g['days']}" + _small(f"last {_md(g['last'])}"),
                      usd(g["rew"]),
                      (f"{g['n']:,}" + _small(f"{g['ct']:,.0f} contracts")) if g["n"] else "0",
                      _col(g["fills_usd"]) if g["n"] else "-",
                      _col(g["net"], True) + (_small(f"{usd0(_off_part(g))} in series now off")
                                              if abs(_off_part(g)) >= 0.5 else ""),
                      _col(g["recent"]),
                      f'<b style="color:{color}">{_esc(fl)}</b>' if fl else ""])
    if rest:
        frows.append([f"{len(rest)} more", "", usd(sum(g["rew"] for _k, g in rest)),
                      f"{sum(g['n'] for _k, g in rest):,}",
                      _col(sum(g["fills_usd"] for _k, g in rest)),
                      _col(sum(g["net"] for _k, g in rest), True),
                      _col(sum(g["recent"] for _k, g in rest)), ""])
    h.append(f'<h3 style="{S_H3}">By family, since {_esc(_md(rec["first"]))}</h3>')
    h.append(_tbl(["family (lead sources)", "days led", "rewards while leading", "fills",
                   "fills at today's values", "net", f"last {RECENT_DAYS} days", ""], frows))

    # the events that lost most
    ev = _event_rows(rec)
    if ev:
        erows = [[_esc(k) + _small(_esc(g["family"])), usd(g["rew"]),
                  (f"{g['n']:,}" + _small(f"{g['ct']:,.0f} contracts")) if g["n"] else "0",
                  _col(g["fills_usd"]) if g["n"] else "-", _col(g["net"], True),
                  f'<b style="color:{BAD}">leading now</b>' if g["last"] == rec["last"]
                  else f"last {_md(g['last'])}"] for k, g in ev]
        h.append(f'<h3 style="{S_H3}">Events that lost most</h3>')
        h.append(_tbl(["event", "rewards while leading", "fills", "fills at today's values", "net",
                       "led"], erows))

    # by source
    src = sorted(rec["groups"]["source"].items(), key=lambda kv: kv[1]["net"])
    if src:
        h.append(f'<h3 style="{S_H3}">By lead source</h3>')
        h.append(_tbl(["source", "markets", "rewards while leading", "fills", "fills at today's values",
                       "net", f"last {RECENT_DAYS} days"],
                      [[_esc(SOURCE_LABEL.get(k, k)), f"{len(g['markets']):,}", usd(g["rew"]),
                        (f"{g['n']:,}" + _small(f"{g['ct']:,.0f} contracts")) if g["n"] else "0",
                        _col(g["fills_usd"]) if g["n"] else "-", _col(g["net"], True),
                        _col(g["recent"])] for k, g in src]))
    return h


# ---- NEW FAMILY SHAPES ASKING TO LEAD (Jack 2026-12-17: "give me a leads
# email alert when a new family shape wants to lead, with a recommendation").
# imm_lead_asks holds the reading and the screen; this is the email's part.
# A shape is NEW the first morning it asks: it then leads the email and the
# subject counts it; a shape shown before goes below the record, in one table.

ASKS_SAME_ROWS = 40             # the standing table shows this many shapes; the rest as one row
REC_COLOR = {"OPT IN": GOOD, "WAIT": AMBER, "KEEP OFF": MUTED}
ASKS_NOTE = (
    "The recommendation is a screen, not a forecast. OPT IN = quoted "
    f"{imm_lead_asks.MIN_AGE_DAYS}+ days without a lead, earns ${imm_lead_asks.MIN_REW_DAY:,.0f}+ a day on "
    "them, and no "
    f"lead record down ${imm_lead_asks.LOSS_BAR_USD:,.0f}+ with a fill -- its own, its shape's, or the same "
    "contract's off another source; such a loss or an info-risk hold keeps it off. On the leads "
    "ledger (10/28-12/16, measured 12/17) the 12 new-family series that passed before their first "
    "lead never lost (+$119, $108 of it two NHL season-stat series); the 51 that did not lost "
    "$426, all 9 losers among them: 8 lost $32-$166 in fills against $31 or less of rewards, and "
    "5 led on their first quoted day. It does not show that a lead adds money: outside NHL the "
    "passing leads had 1 fill, and rewards while leading are a ceiling. An ask = a market of the "
    "series cleared the other lead checks and stopped at the opt-in rule (Jack 12/16); whether "
    "its book would have led is not sampled.")


def lead_asks(ctx) -> dict:
    """The section's facts (imm_lead_asks.build): the opt-in rule's ask lines
    since the report day began, each asker's shape, quoting and lead record,
    its recommendation, and what is new against the shapes shown before.
    Needs ctx["record"] for the lead records ("no_record" says it was None)."""
    day = date.fromisoformat(ctx["day"])
    rec = ctx.get("record")
    a = imm_lead_asks.build(
        imm_lead_asks.parse_asks(ctx.get("ask_lines") or (), day_window(day)[0]),
        imm_lead_asks.load_shapes(imm.STATUS_DIR), imm_lead_asks.quoting(imm.STATUS_DIR, day),
        rec["groups"]["series"] if rec else None, imm_lead_asks.load_state(imm.STATUS_DIR),
        ctx["day"], tuple(imm.LEAD_NEW_FAMILY_OK))
    a["no_record"] = rec is None
    return a


def asks_subject(a) -> str:
    """" | 3 new shapes ask to lead (1 opt in)"; with none new, " | lead asks:
    1 now opt in" when a shape shown before reaches OPT IN; else nothing."""
    if not a:
        return ""
    n, k = len(a["new"]), len(a["opt_in_new"])
    if n:
        return (f" | {n} new shape{'s ask' if n != 1 else ' asks'} to lead"
                + (f" ({k} opt in)" if k else ""))
    return f" | lead asks: {k} now opt in" if k else ""


def asks_switch(a) -> str:
    """The IMM_LEAD_NEW_FAMILY_OK value with every OPT IN series added (a
    prefix already there covers its series)."""
    have = list(imm.LEAD_NEW_FAMILY_OK)
    for s in a["opt_in"]:
        if not s.startswith(tuple(have)):
            have.append(s)
    return ",".join(have)


def _ask_rec(m) -> str:
    return f"{m['was']} -> {m['rec']}" if m.get("was") and m["was"] != m["rec"] else m["rec"]


def _ask_kinds(m) -> str:
    return ", ".join(m["kinds"]) or "lead"


def _ask_paths(m) -> str:
    return ", ".join(imm_lead_asks.path_short(p) for p in m["paths"]) or "enroller"


def _ask_quote(m) -> str:
    q = m.get("q")
    if not q:
        return "no quoting day on file"
    earns = ("no day without a lead yet" if q["rew_day"] is None else
             f"${q['rew_day']:,.2f} a day" + (f" on its {q['clean']} without a lead" if q["led_n"] else ""))
    return (f"{q['span']}{'+' if q['censored'] else ''} day{'' if q['span'] == 1 and not q['censored'] else 's'}"
            f" quoted, {earns}, pool ${q['pool_day']:,.0f} a day on {q['mkts']:,.1f} markets")


def _ask_own(m) -> str:
    o = m.get("own")
    if not o:
        return "never led"
    return (f"{usd0(o['net'])}: rewards {usd0(o['rew'])}, {o['n']} fill{'s' if o['n'] != 1 else ''} "
            f"{usd0(o['fills_usd'])}; {o['days']} days, last {_md(o['last'])}")


def _ask_shape_rec(u) -> str:
    sr = u.get("shape_rec")
    if not sr:
        return "no lead of this shape on the ledger"
    return (f"this shape's leads so far {usd0(sr['net'])} (rewards {usd0(sr['rew'])}, {sr['n']} fill"
            f"{'s' if sr['n'] != 1 else ''} {usd0(sr['fills_usd'])}; {len(sr['series'])} series)")


def _ask_counts(units) -> str:
    """"OPT IN 1 (KXA), KEEP OFF 30, WAIT 25" over the units' series."""
    by = defaultdict(list)
    for u in units:
        for m in u["members"]:
            by[m["rec"]].append(m["series"])
    bits = []
    for r in ("OPT IN", "KEEP OFF", "WAIT"):
        if by[r]:
            bits.append(f"{r} {len(by[r])}" + (f" ({', '.join(sorted(by[r]))})" if r == "OPT IN" else ""))
    return ", ".join(bits)


def _ask_head(a) -> str:
    nn, nc, nu = len(a["new"]), len(a["changed"]), len(a["units"])
    return ((f"{nn} new" if nn else "none new") + (f", {nc} changed" if nc else "")
            + f"; {nu} shape{'s' if nu != 1 else ''} ({a['n_series']} series) ask in all, and none "
              f"leads until opted in")


def asks_text(a) -> list:
    """NEW FAMILY SHAPES ASKING TO LEAD for the plain-text part."""
    if not a or not a["units"]:
        return []
    out = [f"NEW FAMILY SHAPES ASKING TO LEAD: {_ask_head(a)}"]
    if a.get("first_run"):
        out.append("  (this section's first morning: every shape asking reads NEW)")
    for u in a["new"] + a["changed"]:
        out.append(f"  {'NEW' if u['status'] == 'new' else 'CHANGED'}: {u['label']} -- {_ask_shape_rec(u)}")
        for m in u["members"]:
            out.append(f"    {_ask_rec(m)}: {m['series']} ({_ask_kinds(m)}; {_ask_paths(m)}): {m['why']}")
    if a["same"]:
        out.append(f"  STILL ASKING (shown before): {len(a['same'])} shape"
                   f"{'s' if len(a['same']) != 1 else ''}: {_ask_counts(a['same'])}")
    if a["opt_in"]:
        out.append(f"  To opt in: IMM_LEAD_NEW_FAMILY_OK={asks_switch(a)} in run_incentive_mm.ps1, then "
                   f"restart_imm.ps1 -Task (a prefix covers every series that starts with it).")
    out.append("  " + ASKS_NOTE)
    if a.get("no_record"):
        out.append("  (the leads record was not built this morning: no lead record stands behind "
                   "these reasons)")
    return out + [""]


def asks_html(a) -> list:
    """NEW FAMILY SHAPES ASKING TO LEAD for the HTML part: the new and changed
    shapes a series a row, then the shapes shown before in one table."""
    if not a or not a["units"]:
        return []
    alert = bool(a["new"] or a["changed"])
    h = [f'<h3 style="{S_H3}">New family shapes asking to lead</h3>',
         f'<p style="{S_P}">' + (f'<b style="color:{AMBER}">' if alert else "<b>")
         + _esc(_ask_head(a)[0].upper() + _ask_head(a)[1:]) + ".</b>"
         + (" This section's first morning: every shape asking reads new." if a.get("first_run") else "")
         + "</p>"]
    rows = []
    for u in a["new"] + a["changed"]:
        tag = "NEW" if u["status"] == "new" else "CHANGED"
        rows.append(f'<span style="color:{AMBER}">{tag}</span> {_esc(u["label"])}'
                    f'<span style="font-weight:400;color:{MUTED}"> -- {_esc(_ask_shape_rec(u))}</span>')
        for m in u["members"]:
            rows.append([f"<b>{_esc(m['series'])}</b>" + _small(_esc(m.get("title") or "")),
                         _esc(_ask_kinds(m)) + _small(_esc(_ask_paths(m))),
                         _esc(_ask_quote(m)), _esc(_ask_own(m)),
                         f'<b style="color:{REC_COLOR.get(m["rec"], INK)}">{_esc(_ask_rec(m))}</b>'
                         + _small(_esc(m["why"]))])
    if rows:
        h.append(_tbl(["series", "asked for", "quoting", "its leads so far", "recommendation"], rows))
    if a["same"]:
        h.append(f'<p style="{S_P};margin-bottom:2px"><b>Still asking</b> (shown before): '
                 f'{_esc(_ask_counts(a["same"]))}.</p>')
        srows = []
        for u in a["same"][:ASKS_SAME_ROWS]:
            by = defaultdict(list)
            for m in u["members"]:
                by[m["rec"]].append(m["series"])
            srows.append([_esc(u["label"]) + _small(f"asking since {_esc(_md(u['first']))}"),
                          "<br>".join(f'<b style="color:{REC_COLOR.get(r, INK)}">{r}</b> '
                                      + _esc(", ".join(by[r])) for r in ("OPT IN", "KEEP OFF", "WAIT")
                                      if by[r])])
        if len(a["same"]) > ASKS_SAME_ROWS:
            srows.append([f"{len(a['same']) - ASKS_SAME_ROWS} more shapes", ""])
        h.append(_tbl(["shape", "series, by recommendation"], srows))
    if a["opt_in"]:
        h.append(f'<p style="{S_P}">To opt in: <code>IMM_LEAD_NEW_FAMILY_OK={_esc(asks_switch(a))}</code> '
                 f'in run_incentive_mm.ps1, then restart_imm.ps1 -Task. A prefix covers every series '
                 f'that starts with it.</p>')
    h.append(f'<p style="{S_NOTE}">{_esc(ASKS_NOTE)}'
             + (" The leads record was not built this morning: no lead record stands behind these "
                "reasons." if a.get("no_record") else "") + "</p>")
    return h


def render_html(ctx) -> str:
    """The email's HTML page: the same numbers as render_text, laid out like
    the cheap-side email -- the money as a table, what needs a look, then
    each fill, the top earners, the orders in front, the hedges and the
    leads by event."""
    day = datetime.strptime(ctx["day"], "%Y-%m-%d")
    T = totals(ctx)
    rew = ctx.get("rewards") or {}
    comp, fair, _cf, _ff = _split(ctx)
    hd = ctx["hedges"]
    lk = hd["locks"]
    locked = _locked_sides(ctx)
    open_t = {j.get("ticker") for j in hd["open_now"]}
    fills = _merged_fills(ctx["fills"])
    level = ctx["level"]
    h = [f'<div style="font-family:Segoe UI,Arial,sans-serif;color:{INK};max-width:1000px">',
         f'<h2 style="margin:0 0 4px 0;font-size:18px">Leads: {day:%a %b} {day.day} (ET)</h2>',
         f'<p style="margin:0 0 10px 0;color:{MUTED};font-size:13px">A lead is a 200-lot order the bot '
         f'puts at the front of a market\'s line, priced off our model ("fair": '
         f'{_esc(_fair_names(fair))}) or off the other markets in its event ("complement"). Being '
         f'first in line earns most of that side\'s reward; the risk is getting filled. Status: '
         f'<b style="color:{LEVEL_COLOR.get(level, INK)}">{_esc(level)}</b>.</p>']

    asks = ctx.get("asks")
    asks_first = bool(asks and (asks["new"] or asks["changed"]))    # an alert leads the email
    if asks_first:
        h += asks_html(asks)
    h += record_html(ctx.get("record"), ctx["day"], ctx.get("chart"))
    if ctx.get("record_error"):
        h.append(f'<p style="{S_P}"><b style="color:{AMBER}">The record was not built this '
                 f'morning</b>: {_esc(ctx["record_error"])}.</p>')
    if not asks_first:
        h += asks_html(asks)
    if ctx.get("asks_error"):
        h.append(f'<p style="{S_P}"><b style="color:{AMBER}">New families asking to lead were '
                 f'not read this morning</b>: {_esc(ctx["asks_error"])}.</p>')
    if ctx.get("record"):
        h.append(f'<h3 style="{S_H3}">The day: {day:%a %b} {day.day}</h3>')

    # the money: one row a source, then All (= the subject's net)
    a_ts = day_window(datetime.strptime(ctx["day"], "%Y-%m-%d").date())[0]
    rows = []
    for kind, label in (("comp", "Complement"), ("fair", "Fair")):
        k = T[kind]
        since = ""
        if k["first"] is not None and k["first"] > a_ts + 3600:
            since = f"from {_hhmm(k['first'])} ET"
        n = k["fills"]
        rows.append([label + _small(since),
                     f"{k['sides']:,}" + _small(f"{k['markets']:,} market{'s' if k['markets'] != 1 else ''}"),
                     f"{k['at_end']:,}", usd(k["reward"]),
                     (f"{n:,}" + _small(f"{k['contracts']:,.0f} contracts")) if n else "0",
                     (_col(k["fills_usd"]) + _small(f"{k['unmarked']} with no price yet"
                                                    if k["unmarked"] else "")) if n else "-",
                     "-", _col(k["reward"] + k["fills_usd"], True)])
    nf = T["comp"]["fills"] + T["fair"]["fills"]
    hedged = any((f["ticker"], f["side"]) in locked for f in fills)
    rows.append(["<b>All</b>", f"{T['comp']['sides'] + T['fair']['sides']:,}",
                 f"{T['comp']['at_end'] + T['fair']['at_end']:,}",
                 usd(T["comp"]["reward"] + T["fair"]["reward"]),
                 f"{nf:,}" + _small(f"{T['comp']['contracts'] + T['fair']['contracts']:,.0f} contracts"
                                    if nf else ""),
                 _col(T["comp"]["fills_usd"] + T["fair"]["fills_usd"])
                 + _small("a hedged one counts in the hedges" if hedged else ""),
                 _col(T["locks"]) if T["locks"] else "-", _col(T["net"], True)])
    h.append(_tbl(["", "sides led", "leading at the day's end", "rewards while leading (modelled)",
                   "fills", "fills at the latest marks", "hedges completed", "net"], rows))
    bits = []
    priced = [f for f in fills if f.get("usd") is not None]
    if len(fills) > 1 and priced:
        b = max(priced, key=lambda f: abs(f["usd"]))
        bits.append(f"The biggest fill: {_esc(_fill_what(b))}, {_col(b['usd'])}.")
    cov = ctx.get("covered_until")
    if cov is not None and cov < float(ctx.get("window_end") or 0):
        bits.append(f'<b style="color:{AMBER}">Rewards counted through {_esc(_et(cov)[4:])} only</b>, '
                    f'where the bot\'s hourly cache stops.')
    elif cov is None and ctx["leads"] and "covered_until" in ctx:
        bits.append(f'<b style="color:{AMBER}">Rewards not counted</b>: the bot\'s hourly reward '
                    f'cache could not be read.')
    if bits:
        h.append(f'<p style="{S_P}">' + " ".join(bits) + "</p>")

    # what needs a look, then what is only worth knowing
    h.append(f'<h3 style="{S_H3}">What needs a look</h3>')
    if ctx["reasons"]:
        h.append(_ul([_esc(r) for r in ctx["reasons"]]))
        if _gave_up(hd) or _stuck(hd):
            h.append(f'<p style="{S_NOTE}">A half-done hedge is a PROBLEM when it can lose '
                     f'${LOCK_PROBLEM_USD:,.0f} or more as it stands, a WATCH under that.</p>')
    else:
        h.append(f'<p style="{S_P}">Nothing.</p>')
    fyi = notes(ctx)
    if fyi:
        h.append(f'<p style="{S_NOTE}">FYI, not a reason to look:</p>')
        h.append(_ul([_esc(n) for n in fyi], f"margin:0 0 12px 0;padding-left:20px;font-size:12px;"
                                            f"color:{MUTED}"))

    # each fill at a lead, biggest first
    h.append(f'<h3 style="{S_H3}">Fills on leads</h3>')
    if fills:
        order = sorted(fills, key=lambda x: (x.get("usd") is None, -abs(x.get("usd") or 0.0), x["ts"]))
        frows = []
        for f in order[:HTML_FILL_ROWS]:
            a, b = _hhmm(f["ts"]), _hhmm(f.get("last", f["ts"]))
            what = _fill_hedge(f, locked, open_t)
            src, _sep, became = what.partition(": ")
            frows.append([a + ("" if b == a else "-" + b), _esc(f["ticker"]),
                          "sold" if f["side"] == "ask" else "bought",
                          f"{f['count']:,.0f}" if float(f["count"]).is_integer() else f"{f['count']:g}",
                          f"{f['px']:g}c", "-" if f.get("mark") is None else f"{f['mark']:g}c",
                          "no price" if f.get("usd") is None else _col(f["usd"]),
                          _esc(became) + _small(src)])
        h.append(_tbl(["ET", "market", "", "contracts", "price", "now", "at the latest mark",
                       "what became of it"], frows))
        rest = order[HTML_FILL_ROWS:]
        if rest:
            h.append(f'<p style="{S_SMALL}">{len(rest)} more, '
                     f'{usd(sum(f["usd"] for f in rest if f.get("usd") is not None))}.</p>')
        h.append(f'<p style="{S_NOTE}">Partial fills at one price count as one; a fill is valued '
                 f'at the bot\'s latest mark, or the settlement.</p>')
    else:
        h.append(f'<p style="{S_P}">No fills on leads.</p>')

    # the markets that earned most while leading
    earners = sorted(((v, t) for t, v in rew.items() if v > 0), reverse=True)
    if earners:
        sides_of: dict = defaultdict(list)
        for (t, side), v in ctx["leads"].items():
            sides_of[t].append((side, v))
        erows = []
        for v, t in earners[:TOP_EARNERS]:
            sv = sides_of.get(t) or []
            kind = "fair" if any(x.get("kind") == "fair" for _s, x in sv) else "complement"
            what = " + ".join(f"{s} {x['px']}c" for s, x in sorted(sv, key=lambda p: p[0]))
            hrs = sum(e - s for s, e in _union([sp for _s, x in sv for sp in x["spans"]])) / 3600
            erows.append([_esc(t), _esc(what), kind, f"{hrs:.1f}h", f"${v:,.2f}"])
        h.append(f'<h3 style="{S_H3}">Top earners while leading</h3>')
        h.append(_tbl(["market", "lead (side, price)", "source", "led", "rewards while leading"], erows)
                 + f'<p style="{S_SMALL};margin:-8px 0 10px 0">{min(TOP_EARNERS, len(earners))} of '
                   f'{len(rew)} markets.</p>')

    # the orders that stood in front of a lead, and what the bot did about each
    h += _ahead_html(ctx)

    # the hedges on the other fills
    h.append(f'<h3 style="{S_H3}">Hedges on other fills</h3>')
    h.append(f'<p style="{S_P}">{len(lk["opened"])} checked, {len(lk["done"])} hedged '
             f'({_col(lk["locked"])}), {len(lk["unwound"])} unwound first, {len(lk["none"])} left as '
             f'inventory. A hedge needs {imm.COMP_HEDGE_EDGE_C:g}c a contract after fees.'
             + (" By kind: " + _esc(", ".join(f"{kind} {n_done} of {n_open}" for kind, (
                 n_open, n_done) in sorted(lk["by_kind"].items()))) + "." if lk["by_kind"] else "")
             + "</p>")
    hrows = []
    for r in lk["done"]:
        legs = ", ".join(f"{s} {float(q):g}" for s, q in (r.get("legs") or {}).items())
        hrows.append([_esc(r.get("ticker")), f"{float(r.get('count') or 0):g}",
                      f"{float(r.get('edge_c') or 0):+.1f}c",
                      _esc(r.get("lock")) + _small(_esc(legs))])
    for r in hd["done"]:
        hrows.append([_esc(r.get("job")) + _small("a lead's hedge"), f"{float(r.get('count') or 0):g}",
                      f"{float(r.get('edge_c') or 0):+.1f}c", "lead"])
    if hrows:
        h.append(_tbl(["hedged", "contracts", "a contract", "lock (legs)"], hrows))

    # the top leads by event, for reference: of those that led a while or earned
    for label, note, group in (("Complement leads by event", "", comp),
                               ("Fair leads by event", f", at least {imm.FAIR_LEAD_MARGIN_C}c inside "
                                                       f"the fair", fair)):
        keep = {k: v for k, v in group.items()
                if sum(e - s for s, e in v["spans"]) / 3600.0 >= LIST_MIN_HOURS
                or rew.get(k[0], 0.0) >= LIST_MIN_USD}
        by_ev: dict = defaultdict(list)
        for (t, side), v in keep.items():
            by_ev["-".join(t.split("-")[:-1]) or t].append((t, side, v))
        evs = sorted(by_ev.items(), key=lambda kv: -sum(rew.get(t, 0.0) for t in
                                                       {x[0] for x in kv[1]}))
        if not evs:
            continue
        erows = []
        for ev, items in evs[:LIST_TOP]:
            ts_ = {t for t, _s, _v in items}
            sides = defaultdict(int)
            for _t, side, _v in items:
                sides[side] += 1
            hrs = [sum(e - s for s, e in v["spans"]) / 3600.0 for _t, _s, v in items]
            end = sum(1 for _t, _s, v in items if v["leading_at_end"])
            if len(items) == 1:
                t, side, v = items[0]
                pxs = v.get("pxs") or []
                moved = f", moved {min(pxs)}-{max(pxs)}c" if pxs and min(pxs) != max(pxs) else ""
                who = v.get("who") or ""
                by = ("fair" if v.get("kind") == "fair" else
                      "easier strikes imply" if "easier strikes" in who else
                      "harder strikes imply" if "harder strikes" in who else "siblings imply")
                name = _esc(t) + _small(_esc(f"{side} {v.get('size', 200)} @ {v['px']}c, own best "
                                             f"{v['best']}c, {by} {v['implied']}c{moved}"
                                             + (" (dry)" if v.get("dry") else "")))
            else:
                name = _esc(ev)
            erows.append([name,
                          ", ".join(f"{n} {s}" + ("s" if n != 1 else "")
                                    for s, n in sorted(sides.items())),
                          f"{len(ts_)}",
                          f"{min(hrs):.1f}h" if len(items) == 1 else f"{min(hrs):.1f}-{max(hrs):.1f}h",
                          f"${sum(rew.get(t, 0.0) for t in ts_):,.2f}",
                          (f"{end} of {len(items)} sides" if len(items) > 1 else "yes") if end else
                          ("all ended" if len(items) > 1 else "ended")])
        h.append(f'<h3 style="{S_H3}">{label}</h3>')
        h.append(_tbl(["event", "sides", "markets", "led", "rewards while leading", "still leading"],
                      erows)
                 + f'<p style="{S_SMALL};margin:-8px 0 10px 0">Top {min(LIST_TOP, len(evs))} of '
                   f'{len(evs)} by reward{_esc(note)}; those that led {LIST_MIN_HOURS * 60:.0f} min+ or '
                   f'earned ${LIST_MIN_USD:.2f}+.</p>')

    g = ctx["groups"]
    h.append(f'<p style="margin:12px 0 0 0;color:{MUTED};font-size:12px">Counts: complement '
             f'{T["comp"]["sides"]} sides led ({T["comp"]["at_end"]} at the day\'s end)'
             + (f", {g[0]} mutually exclusive events read ({g[1]} two-market)" if g else "")
             + f'; fair {T["fair"]["sides"]} sides ({T["fair"]["at_end"]} at the end); lead hedge jobs '
               f'{len(hd["opened"])} opened, {len(hd["sends"])} maker legs rested, '
               f'{len(hd["leg_fills"])} leg fill(s), {len(hd["refused"])} refused.</p>')
    h.append(f'<p style="margin:8px 0 0 0;color:{MUTED};font-size:12px">Rewards are the bot\'s own '
             f'estimate over the lead hours (Kalshi pays ~1.15x it). Switches (run_incentive_mm.ps1, '
             f'then restart_imm.ps1 -Task): IMM_COMP_LEAD=dry|off stops placing leads; '
             f'IMM_COMP_HEDGE=dry|off stops the lead fills\' hedge orders; IMM_LOCK=dry|off the other '
             f'fills\' locks; IMM_FAIR_LEAD=dry|off the fair leads.</p></div>')
    return "\n".join(h)


def send_with_chart(alerter, body: str, subject: str, html: str, png: bytes) -> bool:
    """Alerter.send_message's delivery with the chart inline (as the daily
    digest sends its chart): an email recipient gets multipart/related --
    the text and HTML, the PNG by Content-ID; an SMS gateway the truncated
    text, as send_message sends it."""
    import smtplib
    from email.mime.image import MIMEImage
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    ok = False
    for recipient in imm.ALERT_RECIPIENTS:
        try:
            if alerter._is_sms_gateway(recipient):
                msg, subj = MIMEText(body[:imm.SMS_MAX_CHARS]), ""
            else:
                msg = MIMEMultipart("related")
                alt = MIMEMultipart("alternative")
                alt.attach(MIMEText(body))
                alt.attach(MIMEText(html, "html"))
                msg.attach(alt)
                img = MIMEImage(png, "png")
                img.add_header("Content-ID", f"<{CHART_CID}>")
                img.add_header("Content-Disposition", "inline", filename="leads_chart.png")
                msg.attach(img)
                subj = subject
            msg["Subject"], msg["From"], msg["To"] = subj, imm.ALERT_EMAIL_FROM, recipient
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
                server.login(imm.ALERT_EMAIL_FROM, imm.ALERT_EMAIL_PASSWORD)
                server.sendmail(imm.ALERT_EMAIL_FROM, [recipient], msg.as_string())
            ok = True
        except Exception as e:  # noqa: BLE001
            log(f"! leads email to a recipient failed: {e!r}".encode("ascii", "replace")
                .decode("ascii"))
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--test", action="store_true",
                    help="send now regardless of the sent-marker; no marker written")
    ap.add_argument("--dry", action="store_true",
                    help="build and print only; no email, no marker")
    ap.add_argument("--day", help="ET day to report (YYYY-MM-DD); default yesterday")
    ap.add_argument("--html", metavar="FILE", help="also write the email's HTML page to FILE")
    args = ap.parse_args(argv)
    low_priority()

    now_utc = datetime.now(timezone.utc)
    today_et = now_utc.astimezone(imm.ET).date()
    day = (datetime.strptime(args.day, "%Y-%m-%d").date() if args.day
           else today_et - timedelta(days=1))
    marker = os.path.join(imm.STATUS_DIR, f"imm_comp_lead_monitor_sent_{today_et}.marker")
    if not (args.test or args.dry or args.day) and os.path.exists(marker):
        log(f"complement lead email already sent for {today_et}; exiting")
        return 0
    ctx = build_report(day, now=now_utc)
    # THE RECORD: the ledger through the day, every day valued now, and its chart
    try:
        ctx["record"] = record(update_ledger(ctx, now_utc, write=not args.dry), now_utc)
    except Exception as e:  # noqa: BLE001  (the day's email still goes out, saying so)
        log(f"! the leads record not built ({e!r}); the day goes alone"
            .encode("ascii", "replace").decode("ascii"))
        ctx["record"] = None
        ctx["record_error"] = str(e)
    try:
        ctx["chart"] = chart_png(ctx["record"]) if ctx["record"] else None
    except Exception as e:  # noqa: BLE001
        log(f"! leads chart not drawn ({e!r})".encode("ascii", "replace").decode("ascii"))
        ctx["chart"] = None
    # NEW FAMILY SHAPES ASKING TO LEAD, each with a recommendation
    try:
        ctx["asks"] = lead_asks(ctx)
    except Exception as e:  # noqa: BLE001  (the rest of the email still goes out, saying so)
        log(f"! new-family lead asks not read ({e!r})".encode("ascii", "replace").decode("ascii"))
        ctx["asks"] = None
        ctx["asks_error"] = str(e)
    text, subject = render_text(ctx), subject_for(ctx)
    try:
        page = render_html(ctx)
    except Exception as e:  # noqa: BLE001  (the text email still goes out)
        log(f"! HTML email not built ({e!r}); the text part goes alone"
            .encode("ascii", "replace").decode("ascii"))
        page = None
    log("complement lead email: " + subject + "\n" + text)
    if args.html and page:
        local = page
        if ctx.get("chart"):            # the chart beside the page, where a browser finds it
            png_path = os.path.splitext(args.html)[0] + ".png"
            with open(png_path, "wb") as fh:
                fh.write(ctx["chart"])
            local = page.replace(f"cid:{CHART_CID}", os.path.basename(png_path))
        with open(args.html, "w", encoding="utf-8") as fh:
            fh.write(local)
        log(f"complement lead email HTML: {args.html}".encode("ascii", "replace").decode("ascii"))
    if args.dry:
        return 0
    attempts = 1 if args.test else 8
    alerter = imm.Alerter("IMM-COMPLEAD", live=True)
    if not alerter.enabled:
        log("cannot send complement lead email: alert credentials not configured")
        return 1
    ok = False
    for attempt in range(1, attempts + 1):
        ok = (send_with_chart(alerter, text, subject, page, ctx["chart"])
              if page and ctx.get("chart") else
              alerter.send_message(text, subject=subject, html=page))
        if ok:
            break
        log(f"complement lead send attempt {attempt}/{attempts} failed; retry 5min")
        if attempt < attempts:
            time.sleep(300)
    log(f"complement lead send: {'ok' if ok else 'FAILED'}")
    if not ok:
        return 1
    if not (args.test or args.day):
        try:
            with open(marker, "w") as f:
                f.write(now_utc.isoformat())
        except OSError as e:
            log(f"! sent-marker not written ({e!r}); a re-run today would send again")
        if ctx.get("asks"):             # the shapes this email showed are no longer NEW
            try:
                imm_lead_asks.save_state(imm.STATUS_DIR, ctx["asks"]["state"])
            except OSError as e:
                log(f"! lead asks state not written ({e!r}); tomorrow shows the same shapes as new")
        cutoff = today_et - timedelta(days=7)
        for old in glob.glob(os.path.join(imm.STATUS_DIR, "imm_comp_lead_monitor_sent_*.marker")):
            name = os.path.basename(old)[len("imm_comp_lead_monitor_sent_"):-len(".marker")]
            try:
                if datetime.strptime(name, "%Y-%m-%d").date() < cutoff:
                    os.remove(old)
            except (ValueError, OSError):
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
