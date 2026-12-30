#!/usr/bin/env python3
"""Live page for the IMM post-vote dead books (PVD, 2026-11-04; Jack: "once
live, build simple dashboard to track, refreshing every 5min ... emphasis on
trading PnL vs estimated rewards"). Read-only: it never places, amends or
cancels anything.

Every POLL_SECS (300) it reads, for the markets listed in
run-logs/incentive-mm/post_vote_dead_books.json:
  * the markets (touch, last trade) -- Kalshi's public /markets;
  * the account's resting orders -- the bot's by client order id;
  * each quoted market's orderbook -- public.
EST REWARDS: our share of each book with what we actually rest (the bot's own
estimate_reward_share: both sides must reach the target or the snapshot pays
nobody) x the market's pool $/day, integrated poll to poll from the go-live
(GO_LIVE; the stretch before the first read at the first read's rate).
Kalshi has paid ~1.15x the bot's estimate; the page shows the raw estimate.
TRADING P&L: the bot's fills since GO_LIVE from its fills sink
(fills_*.jsonl), FIFO per market: realized on matched contracts and on what
a DECIDED market paid (settle_cents: its result, the bot's settlement rule),
open on the rest marked at the LAST TRADE, as Kalshi values the account (a
dead book's mid -- 1c x 99c -> 50c -- is no mark); with no last trade in the
read, the bot's own P&L mark rule on the touch (mark_fn), never a wide mid.
A position the bot opened BEFORE GO_LIVE is CARRIED IN (pre_golive_fills): the
row's position and status count it and its closes are closes, but its trading
stays out of the page's since-go-live numbers (the tiles say what it is).

    python imm_pvd_watch.py [--port 8771]

then open http://127.0.0.1:8771/ .
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(HERE, "run-logs", "incentive-mm")
LIST_FILE = os.path.join(LOG_DIR, "post_vote_dead_books.json")
# a NEW wave (the market-wave playbook): PVD_WATCH_DIR for a fresh history and
# PVD_WATCH_GO_LIVE (ISO) for its go-live; defaults = the 11/04 election wave
HIST_DIR = os.environ.get("PVD_WATCH_DIR") or os.path.join(HERE, "run-logs", "pvd-watch")
HIST_FILE = os.path.join(HIST_DIR, "history.json")
# ...and PVD_WATCH_SERIES (comma-separated EXACT series) to show only that wave's
# markets: the list holds every wave at once (Jack 2026-11-07: "dash looks like it
# has last time's markets still in here too"). Unset = every listed market.
WAVE_SERIES = {s.strip() for s in (os.environ.get("PVD_WATCH_SERIES") or "").split(",") if s.strip()}
# ...or PVD_WATCH_EXCLUDE: every listed market EXCEPT these series (the 11/04
# election wave's page = the list less the 11/06 waves)
WAVE_EXCLUDE = {s.strip() for s in (os.environ.get("PVD_WATCH_EXCLUDE") or "").split(",") if s.strip()}
# the pacing table's target: PACE_BAR banked with PACE_SPARE_H hours to spare
# (the bank-early rule in pvd_wave_tune.py: $1.30, 6h before the stop)
PACE_BAR = float(os.environ.get("PVD_WATCH_PACE_BAR") or 1.30)
# the fills / cash-by-price table's bands: cost per contract (c), upper bound inclusive
PRICE_BANDS = [(2, "2c or under"), (5, "2-5c"), (15, "5-15c"), (30, "15-30c"),
               (50, "30-50c"), (70, "50-70c"), (90, "70-90c"), (100, "over 90c")]


# THE TABLE'S ARITHMETIC, shared by the whole wave and the LATEST RELIGHT (Jack 2026-11-25 on
# the w1111-elec2028 page: "need to see 'Quotes, rewards, fills and cash by price' section for
# just the relight"): the relight's version counts its markets only, each from its own
# period's start as the Latest relight block does -- quotes now, rewards banked this period,
# fills since, the position those fills left.
def new_bands() -> list:
    return [{"band": lbl, "hi": hi, "fills": 0, "ct": 0.0, "close_fills": 0, "close_ct": 0.0, "used": 0.0,
             "open_ct": 0.0, "held": 0.0, "open_pl": 0.0, "q_ct": 0.0, "q_n": 0, "q_usd": 0.0, "rew": 0.0,
             "rate": 0.0} for hi, lbl in PRICE_BANDS]


def band_of(bands: list, cost_c: float) -> dict:
    for b in bands:
        if cost_c <= b["hi"]:
            return b
    return bands[-1]


def bands_fill(bands: list, n: float, cost_c: float, closing: float = 0.0) -> None:
    """A fill of n contracts at cost_c a contract (a bid its price, an ask 100 - it), in the band
    of that cost. `closing`: how many of them closed a position (fifo's "closed").
    A CLOSE TIES UP NOTHING (Jack 2026-12-05, "Yes, fix the page"). The 8778 page's over-90c
    row read 8 fills, 1,119 open and $1,096.62 held this relight. All 8 were closes: 7 bought
    back a short opened earlier in the period (KXPRESSTATE-IL-28-D at 93.4-93.6c), and one sold
    1,119 YES at 2c against a long carried in from the last period (KXDPRESPRIMARY-28SC-RCOO),
    which the relight's replay from nothing read as a new NO at 98c (relight_fx). A closing
    contract counts as filled and closing; only the opening ones count as cash used."""
    b = band_of(bands, cost_c)
    c = min(max(closing, 0.0), n)
    b["fills"] += 1
    b["ct"] += n
    if c > 1e-9:
        b["close_fills"] += 1
        b["close_ct"] += c
    b["used"] += (n - c) * cost_c / 100.0


def bands_lots(bands: list, lots, mark) -> None:
    """Open lots [(signed contracts, price)]: + = YES held (cost its price), - = NO (100 - it)."""
    for q, px in lots:
        cost_c = px if q > 0 else 100 - px
        b = band_of(bands, cost_c)
        b["open_ct"] += abs(q)
        b["held"] += abs(q) * cost_c / 100.0
        b["open_pl"] += q * ((mark if mark is not None else px) - px) / 100.0


def bands_quotes(bands: list, own_t, cyc: dict, rew: float, rate: float) -> None:
    """A market's resting orders [(side, price, contracts)] by the band of each side's best
    price, and its rewards / rate split between its sides by each side's share of its own
    book (ours / ours + the rest of that side, from the bot's cycle log; even without it)."""
    sd = {"bid": [(px, q) for s_, px, q in own_t if s_ == "bid"],
          "ask": [(px, q) for s_, px, q in own_t if s_ != "bid"]}
    q_b, q_a = sum(q for _p, q in sd["bid"]), sum(q for _p, q in sd["ask"])
    cyc = cyc or {}
    sh_b = q_b / (q_b + cyc.get("yd", 0.0)) if q_b and (q_b + cyc.get("yd", 0.0)) > 0 else 0.0
    sh_a = q_a / (q_a + cyc.get("nd", 0.0)) if q_a and (q_a + cyc.get("nd", 0.0)) > 0 else 0.0
    if sh_b + sh_a <= 0:
        sh_b, sh_a = (1.0 if q_b else 0.0), (1.0 if q_a else 0.0)
    tot_sh = (sh_b + sh_a) or 1.0
    for side, lv, w in (("bid", sd["bid"], sh_b / tot_sh), ("ask", sd["ask"], sh_a / tot_sh)):
        if not lv:
            continue
        best = max(p for p, _q in lv) if side == "bid" else min(p for p, _q in lv)
        b = band_of(bands, best if side == "bid" else 100 - best)
        b["q_ct"] += sum(q for _p, q in lv)
        b["q_n"] += 1           # quoted sides: avg quote size = q_ct / q_n (Jack 2026-11-07)
        b["q_usd"] += sum(q * (p if side == "bid" else 100 - p) for p, q in lv) / 100.0
        b["rew"] += (rew or 0.0) * w
        b["rate"] += (rate or 0.0) * w


def bands_out(bands: list) -> list:
    return [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in b.items()} for b in bands]
PACE_SPARE_H = float(os.environ.get("PVD_WATCH_PACE_SPARE_H") or 6.0)
# the latest relight's pacing target (Jack 2026-11-18: "check again that 336 are pacing
# above $1.2 target" -- the $1-floor protocol's aim)
LATEST_TARGET = float(os.environ.get("PVD_WATCH_LATEST_TARGET") or 1.20)
# importing incentive_mm reads and writes its STATUS_DIR; keep this
# read-only watcher off the live bot's files
os.environ.setdefault("IMM_STATUS_DIR", os.path.join(tempfile.gettempdir(), "imm_pvd_watch_status"))
os.makedirs(os.environ["IMM_STATUS_DIR"], exist_ok=True)
sys.path.insert(0, HERE)
import imm_launcher_env  # noqa: E402
imm_launcher_env.apply_launcher_keys()      # the bot's reward-estimate switch: one off switch for both
import incentive_mm as imm  # noqa: E402
import kalshi_reads  # noqa: E402
import pvd_pres_page as pres  # noqa: E402

# ONE PAGE FOR EVERY PRESIDENTIAL MARKET (Jack 2026-12-29: "Combine the presidential market waves
# onto 1 dashboard (primaries, states, general election, etc)"): the page whose wave holds the
# presidential primaries shows the others' too (pvd_pres_page.py: which, the groups, the off file)
COMBINED = pres.is_home(WAVE_SERIES)
ET = ZoneInfo("America/New_York")
PUBLIC = "https://api.elections.kalshi.com/trade-api/v2"
GO_LIVE = (datetime.fromisoformat(os.environ["PVD_WATCH_GO_LIVE"].replace("Z", "+00:00"))
           if os.environ.get("PVD_WATCH_GO_LIVE")
           else datetime(2026, 11, 4, 13, 49, 12, tzinfo=timezone.utc))   # run 794bc9fc loaded the list
POLL_SECS = 300.0
# A GAP NOT SEEN IS NOT CREDITED (2026-12-03): each read credits every market's
# rate since the previous read. Over a keepalive restart that fills in a few
# minutes (a dead page is back within 15 min, a hung one at 40), but a page
# brought back off the keepalive's off list (dash_off.txt; the crypto page :8783
# was off 11/27 to 12/04) would have credited a week at its first read's rate,
# and the wave tune's $ cap and $1-floor check read those numbers. A gap over
# GAP_MAX_SECS credits nothing.
GAP_MAX_SECS = 7200.0
_state: dict = {"data": None, "err": None, "next": None}
_lock = threading.Lock()
_sess = threading.local()


def _f(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _get(path: str, params: dict | None = None) -> dict:
    """One read through kalshi_reads: the /markets batches signed first (Kalshi
    throttles unsigned list reads from any IP; 11/06 it refused this box's for over
    an hour, while this page retried each refused read 9 times on 3 threads), the
    order books public first with the signed client behind them. Raises when both
    routes fail -- the caller falls back to its last good read."""
    return kalshi_reads.read(path, params or {})


SCAN_FILE = os.path.join(HERE, "run-logs", "pvd-scan", "last_scan.json")   # pvd_scan.py's last run


def _ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


_mk_cache: dict = {}          # ticker -> last good market record
_book_cache: dict = {}        # ticker -> last good orderbook
_stale = {"markets": 0, "books": 0}
_cash_cache: dict = {}        # last good /portfolio/balance read: free cash shard 0 / all shards


def read_list() -> dict:
    """Listed markets, plus the ones stopped by hand (top-level "stopped",
    which the bot never reads) so their history stays on the page."""
    with open(LIST_FILE, encoding="utf-8") as fh:
        j = json.load(fh)
    out = dict(j.get("markets") or {})
    for t, s in (j.get("stopped") or {}).items():
        if t not in out and isinstance(s, dict):
            e = dict(s.get("entry") or {})
            e["stopped_at"] = s.get("at")
            out[t] = e
    return out


def load_list() -> dict:
    """This page's own wave, out of read_list."""
    out = read_list()
    if WAVE_SERIES:
        out = {t: e for t, e in out.items() if t.split("-")[0] in WAVE_SERIES}
    if WAVE_EXCLUDE:
        out = {t: e for t, e in out.items() if t.split("-")[0] not in WAVE_EXCLUDE}
    return out


def joined_list(own: set, hist: dict, seed: dict, now: datetime) -> dict:
    """The presidential markets off this page's own wave (COMBINED), as list entries."""
    listed = {t: e for t, e in read_list().items() if t not in own and pres.group_of(t.split("-")[0])}
    return pres.others(listed, own, hist, seed, pres.programs(_get, now),
                       pres.traded(LOG_DIR, GO_LIVE.timestamp()), now)


def load_hist() -> dict:
    try:
        with open(HIST_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"last_ts": None, "cum": {}, "series": []}


def save_hist(h: dict) -> None:
    os.makedirs(HIST_DIR, exist_ok=True)
    tmp = HIST_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(h, fh)
    os.replace(tmp, HIST_FILE)


def bot_fills(tickers: set, start_ts: float) -> list:
    """The bot's fills on `tickers` since `start_ts`, from EVERY daily log
    from the go-live's UTC day on (the logs roll at 00:00Z). It read only the
    newest 3, so a page live 3+ days lost its first fills: 2026-11-14 the
    statenom page (live 11/11) showed $1,247.81 held of Kalshi's $5,459.93
    once 11/15's log opened, the 11/12 sweep gone (Jack: "cash held in
    positions looks wrong")."""
    rows = []
    day0 = datetime.fromtimestamp(start_ts, timezone.utc).strftime("%Y-%m-%d")
    for p in sorted(glob.glob(os.path.join(LOG_DIR, "fills_*.jsonl"))):
        if os.path.basename(p)[6:16] < day0:
            continue
        try:
            with open(p, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if r.get("ticker") in tickers and _f(r.get("ts")) >= start_ts:
                        rows.append(r)
        except OSError:
            continue
    return sorted(rows, key=lambda r: _f(r.get("ts")))


# CARRIED IN FROM BEFORE THE GO-LIVE (Jack 2026-12-05 on the 8778 page: "Yes, fix the page").
# The page replayed each market's fills from GO_LIVE on, so a position the bot opened before
# it read as flat: KXPRESSTATE-TX-28-R bought 675 YES @ 68c on 11/08 02:13Z, three days before
# the w1111-elec2028 page went live (11/11 12:13Z), and the page showed it flat and "quoting
# to earn" at $0.77 while the bot, holding 100+, rested only its closing ask. pvd_wave_tune
# reads the row's "pos" and status, so its pace-off and size steps judged an unwind as an
# earner; and a fill of that ask would have read as a new short. The fills before the go-live
# enter fifo() as CARRIED lots, as the latest relight carries a period's: the row's position
# and status count them, their closes are closes, and their trading stays apart (tot
# carried_*). Past days' logs do not change, so each ticker's are read once (_pre_cache).
_pre_cache: dict = {}         # ticker -> its fills before GO_LIVE: [(signed contracts, px)], oldest first


def pre_golive_fills(tickers: set, start_ts: float) -> dict:
    """{ticker: [(signed contracts, YES px cents), ...]}: the bot's fills on `tickers` BEFORE
    `start_ts`, oldest first, from every daily log up to the go-live's UTC day. A ticker is
    read once and then served from _pre_cache; a read that hit an unreadable log caches
    nothing, so the next poll reads again."""
    new = {t for t in tickers if t not in _pre_cache}
    if new:
        got: dict = {t: [] for t in new}
        rows, ok = [], True
        day0 = datetime.fromtimestamp(start_ts, timezone.utc).strftime("%Y-%m-%d")
        for p in sorted(glob.glob(os.path.join(LOG_DIR, "fills_*.jsonl"))):
            if os.path.basename(p)[6:16] > day0:
                continue
            try:
                with open(p, encoding="utf-8") as fh:
                    for line in fh:
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        if r.get("ticker") in new and _f(r.get("ts")) < start_ts:
                            rows.append(r)
            except OSError:
                ok = False
        for r in sorted(rows, key=lambda r: _f(r.get("ts"))):
            n = _f(r.get("count"))
            got[r["ticker"]].append((n if r.get("our_book_side") == "bid" else -n, _f(r.get("yes_price_cents"))))
        if not ok:
            return {t: (_pre_cache[t] if t in _pre_cache else got[t]) for t in tickers}
        _pre_cache.update(got)
    return {t: _pre_cache[t] for t in tickers}


def held_position(fx: dict) -> tuple:
    """(contracts, $ at cost) a market holds after fifo(): its own lots and what is left of
    the lots carried in."""
    lots = list(fx["lots"]) + list(fx["carried_left"])
    return (sum(q for q, _px in lots),
            sum(abs(q) * (px if q > 0 else 100 - px) for q, px in lots) / 100.0)


def fifo(fills: list, mark, settle=None, carried=None) -> dict:
    """[(yes_delta, px_cents)] -> realized $, open $ at `mark`, open contracts.
    `mark`: the YES mark in cents (None = at cost), or a function (net, avg cents) -> mark
    (mark_fn), called only while something is open. `settle`: a decided market's payout
    (settle_cents) -- the open lots close at it as realized ("void": at their own cost),
    leaving nothing open or held. "closed": per fill, the contracts that closed a position.
    `carried`: lots open before these fills ([(signed contracts, px)], oldest first; see
    relight_fx). They close first, as FIFO does, and stay apart: closing or settling them
    goes to "carried_real" (fills closed "carried_closed" contracts of them), what is left of
    them to "carried_left", and real / open / net / cost / lots are these fills' own."""
    lots: list = [[q, px, True] for q, px in (carried or ()) if abs(q) > 1e-9]
    real = real_c = closed_c = 0.0
    closed: list = []
    for d, px in fills:
        q = d
        c = 0.0
        while abs(q) > 1e-9 and lots and (lots[0][0] > 0) != (q > 0):
            lot = lots[0]
            m = min(abs(q), abs(lot[0]))
            pl = ((px - lot[1]) if lot[0] > 0 else (lot[1] - px)) * m / 100.0
            if lot[2]:
                real_c += pl
                closed_c += m
            else:
                real += pl
            c += m
            lot[0] -= m if lot[0] > 0 else -m
            q -= m if q > 0 else -m
            if abs(lot[0]) < 1e-9:
                lots.pop(0)
        closed.append(c)
        if abs(q) > 1e-9:
            lots.append([q, px, False])
    if settle is not None and lots:
        if settle != "void":
            real += sum(l[0] * (settle - l[1]) for l in lots if not l[2]) / 100.0
            real_c += sum(l[0] * (settle - l[1]) for l in lots if l[2]) / 100.0
        lots = []
    left = [(l[0], l[1]) for l in lots if l[2]]
    lots = [l for l in lots if not l[2]]
    net = sum(l[0] for l in lots)
    if callable(mark):
        mark = mark(net, sum(l[0] * l[1] for l in lots) / net) if lots and abs(net) > 1e-9 else None
    opn = sum(l[0] * ((mark if mark is not None else l[1]) - l[1]) for l in lots) / 100.0
    cost = sum(abs(l[0]) * (l[1] if l[0] > 0 else 100 - l[1]) for l in lots) / 100.0
    return {"real": real, "open": opn, "net": net, "cost": cost, "mark": mark,
            "lots": [(l[0], l[1]) for l in lots], "closed": closed,
            "carried_real": real_c, "carried_closed": closed_c, "carried_left": left}


def relight_fx(pre: list, cur: list, mark, settle=None) -> dict:
    """A relit market's trading from its period's start (the latest relight block). `pre`: its
    fills before the period, which leave the lots it carried in; `cur`: its fills since, which
    close those first. Replaying `cur` from nothing read each close of a carried position as a
    new one on the other side, held at cost (Jack 2026-12-05 on the 8778 page: "shows fills
    over 90c this relight, is that just unwinding? i thought 90c+ was turned off" -- they
    were). This is fifo() over `cur` with the carried lots apart: what this period's fills
    opened, plus what closing a carried lot realized (carried_real; the lot is under Whole wave)."""
    return fifo(cur, mark, settle, carried=fifo(pre, None)["lots"])


def settle_cents(m: dict):
    """What a DECIDED market pays a YES contract, in cents -- 100 / 0 for a yes / no
    result, a scalar's settlement_value once Kalshi finalizes it, "void" for a void
    (refunded at cost) -- or None while it isn't decided: the bot's settlement rule
    (incentive_mm _settle_or_drop). The page marked a decided market at its last trade
    and called it open: 2026-11-19 the w1113-fxmetals page held
    KXUSDJPYEVENT-15NOV261950-T15600 (180 YES sold at 93c, settled YES 11/16) at -$10.80
    open against -$12.60 paid, and KXGBPUSDEVENT-17NOV260930-T13550 (10 bought at 2c,
    settled NO 11/17) at $0.00 against -$0.20; "realized $0.00" and both in cash held."""
    result = str(m.get("result") or "").lower()
    if result in ("yes", "no"):
        return 100.0 if result == "yes" else 0.0
    if result in ("scalar", "void") and str(m.get("status") or "").lower() in imm.SETTLED_STATUSES:
        return "void" if result == "void" else imm.settlement_value_cents(m)
    return None


def mark_fn(m: dict):
    """How the page values an open position, as a function (net, avg cents) -> YES cents:
    Kalshi's LAST TRADE, as Kalshi values the account (the IMM dashboard since 11/09, Jack:
    "if kalshi uses last-traded then conform to last-traded"). With no last trade in the
    read -- a market that never traded, or one read just before its first -- the bot's own
    P&L mark rule (imm.halt_mark_cents) on the touch: the mid of a two-sided book under
    50c wide, else the price the position exits at now (a long at the bid, a short at the
    ask), else cost. It fell back to the plain mid: 2026-11-19 11:53Z the w1113-fxmetals
    page read KXUSDJPYEVENT-25NOV261500-T16150 moments before its first trade (our 825 at
    17c), marked them at 48.5c, the mid of a 17 x 80 book, and showed +$259.87 for a read."""
    last = _f(m.get("last_price_dollars")) * 100 or None
    if last is not None:
        return lambda net, avg: last
    bid, ask = imm.yes_touch_cents(m)
    return lambda net, avg: imm.halt_mark_cents(bid, ask, None, net, avg)


def read_markets(tickers: list) -> dict:
    """Batch market reads; a batch that still fails keeps its last good
    records (counted in _stale) instead of failing the whole poll."""
    out = {}
    _stale["markets"] = 0
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        try:
            j = _get("/markets", {"tickers": ",".join(chunk), "limit": 1000})
            for m in j.get("markets") or []:
                out[m["ticker"]] = _mk_cache[m["ticker"]] = m
        except Exception:  # noqa: BLE001
            for t in chunk:
                if t in _mk_cache:
                    out[t] = _mk_cache[t]
            _stale["markets"] += len(chunk)
        time.sleep(0.5)
    return out


def read_orders(client) -> list:
    out, cursor = [], None
    for _ in range(20):
        q = {"status": "resting", "limit": 1000}
        if cursor:
            q["cursor"] = cursor
        r = client.get("/portfolio/orders", params=q)
        out += r.get("orders") or []
        cursor = r.get("cursor")
        if not cursor or not r.get("orders"):
            break
    return out


def read_book(t: str):
    try:
        ob = _get(f"/markets/{t}/orderbook")
        _book_cache[t] = ob
        time.sleep(0.35)
        return t, ob
    except Exception:  # noqa: BLE001
        _stale["books"] += 1
        return t, _book_cache.get(t)


# THE BOT'S OWN SHARE (2026-11-07): the bot writes est_frac per market every
# cycle (cycle_log_<UTC date>.csv), from ONE read of the book with its orders in
# it. The dashboard's own estimate read every order first and then ~1,800 books
# over ~10 minutes while the bot re-priced (follow the book) and resized (bank
# early), so the two reads disagreed. At 02:56Z KXHOUSERACE-WA08-28-D rested at
# the touch on both sides, and its book read without our orders scored 0; 547
# of 1,848 paced under $0.75, against 37 scored the bot's way. A market with a
# bot row from the last BOT_EST_MAX_AGE_S takes it, and needs no book read;
# one without falls back to the dashboard's own estimate.
# ...as the MEAN of its rows in that window, not the latest one (Jack 2026-11-18, of the
# pacing table's "25/93 under $1": "is this accurate"): one cycle's share swings 0 <->
# 9% while the bot re-places and the books move, and 40 of the 112 strikes the
# w1113-fxmetals page paced under $1 at 22:42Z were one-cycle dips whose 15-min mean
# paced $1+. The other fields come from the latest row.
BOT_EST_TAIL_BYTES = 30_000_000         # ~20 cycles of rows at ~3,000 markets a cycle
BOT_EST_MAX_AGE_S = 900


def bot_est_fracs(tickers: set, now: datetime) -> dict:
    """{ticker: (est_frac, qual_sides, pool_per_day, {...})}: est_frac the mean over a
    market's rows from the last BOT_EST_MAX_AGE_S, the rest from its latest row, in the
    tail of today's (and, near midnight, yesterday's) cycle log."""
    import csv
    import io as _io
    out: dict = {}
    acc: dict = {}                              # ticker -> [sum of est_frac, rows]
    days = [now.strftime("%Y-%m-%d")]
    if now.hour == 0:
        days.insert(0, datetime.fromtimestamp(now.timestamp() - 3600, timezone.utc).strftime("%Y-%m-%d"))
    for day in days:
        path = os.path.join(LOG_DIR, f"cycle_log_{day}.csv")
        try:
            with open(path, "rb") as fh:
                header = fh.readline().decode("utf-8", "replace").strip().split(",")
                size = fh.seek(0, os.SEEK_END)
                fh.seek(max(len(",".join(header)) + 1, size - BOT_EST_TAIL_BYTES))
                chunk = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        lines = chunk.split("\n")[1:]           # the first line may be cut
        col = {k: i for i, k in enumerate(header)}
        need = ("ts", "ticker", "est_frac", "qual_sides", "pool_per_day")
        if not all(k in col for k in need):
            continue
        for row in csv.reader(_io.StringIO("\n".join(lines))):
            if len(row) < len(header) or row[col["ticker"]] not in tickers:
                continue
            ts_ = _ts(row[col["ts"]])
            if ts_ is None or (now - ts_).total_seconds() > BOT_EST_MAX_AGE_S:
                continue
            try:
                def _g(k):
                    return float(row[col[k]] or 0) if k in col else 0.0
                t_ = row[col["ticker"]]
                ef = float(row[col["est_frac"]] or 0)
                a_ = acc.setdefault(t_, [0.0, 0])
                a_[0] += ef
                a_[1] += 1
                out[t_] = (a_[0] / a_[1], int(float(row[col["qual_sides"]] or 0)),
                           float(row[col["pool_per_day"]] or 0),
                           {"ob": _g("own_bid_ct"), "oa": _g("own_ask_ct"),
                            "yd": _g("yes_depth"), "nd": _g("no_depth")})
            except ValueError:
                continue
    return out


def our_sides(r: dict) -> str:
    """Which sides WE rest on a page row: both sides / bid only / ask only / not quoting."""
    if not r.get("rest_ct"):
        return "not quoting"
    b, a = r.get("our_bid") is not None, r.get("our_ask") is not None
    return "both sides" if b and a else "bid only" if b else "ask only" if a else "not quoting"


# UNWINDING (Jack 2026-11-19: "make that clear in the dashboard, what has resting positions
# already and are unwinding"). A market holding a position from this page's fills:
#   * "unwinding": only the order that closes it rests (our ask when long, our bid when
#     short). That is every held wave market while UNWIND_ONLY_WAVES exists, and every
#     market a resize turned off (multiple 0). It earns ~nothing, so it isn't paced for $1.
#   * "unwinding, nothing resting": held, and no order rests (a bound or a 1-4 lot).
#   * "holding + quoting": held, and the side that adds to it rests too.
# The pacing table and the latest-relight tiles count the unwinding ones on their own line,
# so the under-$1 rows are the markets quoting to earn.
UNWIND_STATES = ("unwinding", "unwinding, nothing resting")


def latest_periods(rows: dict) -> set:
    """The program periods the LATEST RELIGHT block covers: every one with a market still
    before its stop (active), or the newest once all have ended. "wave-1104" = no period."""
    real_p = {r["period"] for r in rows.values() if r["period"] != "wave-1104"}
    return ({r["period"] for r in rows.values() if r["period"] != "wave-1104" and r["active"]}
            or ({max(real_p)} if real_p else set()))


# ONE RENEWAL, ONE START (Jack 2026-12-05 on the 8778 page: "Yes, merge them"). Kalshi starts
# a renewal's programs seconds apart: 12/05 KXPRESSTATE's 100 markets began at 23:10:46, :47,
# :48 and :49Z, and the page shows times to the minute, so the Latest relight header read
# "3 from 12/5, 6:10 PM ET, 32 from 12/5, 6:10 PM ET, 34 from ..., 31 from ...".
PERIOD_MERGE_SECS = 60


def period_groups(periods: list) -> list:
    """The latest block's program periods ([[start, markets], ...]) as the page names them:
    a start within PERIOD_MERGE_SECS of its group's FIRST start joins that group, shown at
    the first start with the markets added up -> [[first start, markets, [starts]], ...].
    Only the names merge: the This relight filter still matches each market's exact period.
    A start that does not parse stays a group of its own."""
    out: list = []
    first = None
    for p, n in sorted(periods, key=lambda x: x[0]):
        ts = _ts(p)
        if out and ts is not None and first is not None and (ts - first).total_seconds() <= PERIOD_MERGE_SECS:
            out[-1][1] += n
            out[-1][2].append(p)
        else:
            out.append([p, n, [p]])
            first = ts
    return out


def unwind_state(r: dict) -> str:
    """A page row's position state: "" (flat), "unwinding", "unwinding, nothing resting"
    or "holding + quoting" (see UNWINDING)."""
    pos = r.get("pos") or 0
    if abs(pos) < 1:
        return ""
    close_k, add_k = ("our_ask", "our_bid") if pos > 0 else ("our_bid", "our_ask")
    if r.get("rest_ct") and r.get(add_k) is not None:
        return "holding + quoting"
    if r.get("rest_ct") and r.get(close_k) is not None:
        return "unwinding"
    return "unwinding, nothing resting"


def credit_days(prev, now_ts: float) -> float:
    """Days of each market's rate this read credits: since the previous read
    (none after a gap over GAP_MAX_SECS), or on a page with no history since
    the go-live (the stretch before the first read at its rate)."""
    if prev:
        gap = now_ts - prev
        return 0.0 if gap > GAP_MAX_SECS else max(gap, 0.0) / 86400.0
    return (now_ts - GO_LIVE.timestamp()) / 86400.0


# TODAY (Jack 2026-12-29: "Where did I get hit today? I don't see it showing up on either"): the
# page only had totals since the go-live. Each ET day starts from what every market stood at on
# the last read before midnight; the tile says since when. A page that never saved those (its
# first read on this code) starts its day at that read.
def roll_day(hist: dict, now: datetime) -> bool:
    """Start a new ET day in hist["day0"] when one has begun. True: there was no saved trading
    to start it from, so the caller sets the start at this read's own numbers."""
    day = now.astimezone(ET).strftime("%Y-%m-%d")
    if (hist.get("day0") or {}).get("day") == day:
        return False
    if hist.get("trade_by") is None and GO_LIVE.astimezone(ET).strftime("%Y-%m-%d") != day:
        hist["day0"] = {"day": day, "at": now.timestamp(), "trade": {}, "est": {}}
        return True
    hist["day0"] = {"day": day, "at": hist.get("last_ts") or GO_LIVE.timestamp(),
                    "trade": dict(hist.get("trade_by") or {}), "est": dict(hist.get("cum") or {})}
    return False


def pace_table(rows: dict) -> dict:
    """PACING THIS PERIOD (Jack 2026-11-07: "in dash, add a table at the top right before the
    charts that shows this data, refreshed"): every quoted market (active, an order resting) by
    where it lands -- banked this period + the rate now x the hours to its stop -- against
    Kalshi's $1 floor and the bank-early target (PACE_BAR with PACE_SPARE_H to spare)."""
    quoted_rows = [r for r in rows.values() if r["active"] and r["rest_ct"]]
    pace_b = [{"label": f"${PACE_BAR:.2f} with {PACE_SPARE_H:g}h to spare"},
              {"label": f"${PACE_BAR:.2f} by the end"}, {"label": "$1.15"},
              {"label": "$1.00"}, {"label": "$0.75"}, {"label": "under $0.75"}]
    # UNWINDING markets (holding a position, only the closing order resting) get a row
    # of their own under the buckets: they aren't quoting to earn, so they aren't paced
    unw = {"label": "Unwinding: holding a position, only the closing order rests",
           "n": 0, "rate": 0.0, "proj": 0.0, "zero": 0, "under_1": 0, "pos_ct": 0, "cost": 0.0}
    for b in pace_b:
        b.update(n=0, rate=0.0, proj=0.0, zero=0)
    for r in quoted_rows:
        end_p = r["period_est"] + r["rate"] * r["hrs_left"] / 24.0
        early_p = r["period_est"] + r["rate"] * max(0.0, r["hrs_left"] - PACE_SPARE_H) / 24.0
        if r.get("ustate") in UNWIND_STATES:
            b = unw
            unw["under_1"] += 1 if end_p < 1.0 else 0
            unw["pos_ct"] += abs(r.get("pos") or 0)
            unw["cost"] += r.get("pos_cost") or 0.0
        else:
            i = (0 if early_p >= PACE_BAR else 1 if end_p >= PACE_BAR else 2 if end_p >= 1.15
                 else 3 if end_p >= 1.00 else 4 if end_p >= 0.75 else 5)
            b = pace_b[i]
        b["n"] += 1
        b["rate"] += r["rate"]
        b["proj"] += end_p
        b["zero"] += 1 if not r["rate"] else 0
    for b in pace_b + [unw]:
        b["share"] = round(b["n"] / len(quoted_rows), 4) if quoted_rows else 0.0
        b["rate"], b["proj"], b["cost"] = round(b["rate"], 2), round(b["proj"], 2), round(b.get("cost", 0.0), 2)
    return {"quoted": len(quoted_rows), "active": sum(1 for r in rows.values() if r["active"]),
            "src_bot": sum(1 for r in quoted_rows if r.get("est_src") == "bot"),
            "bar": PACE_BAR, "spare_h": PACE_SPARE_H, "buckets": pace_b, "unwind": unw}


def wave_block(rows: dict, own: set, cash0) -> dict:
    """The page's own wave alone, when other markets share the page: what its report reads
    (pvd_waves.py report)."""
    mine = {t: r for t, r in rows.items() if t in own}
    act = [r for r in mine.values() if r["active"]]
    tot = {k: round(sum(r[f] for r in mine.values()), 2)
           for k, f in (("rate", "rate"), ("est", "est"), ("rest_coll", "rest_usd"), ("cost", "cost"),
                        ("fills", "n_fills"), ("open", "open"), ("real", "real"), ("trade", "trade"))}
    tot.update(listed=len(act), quoted=sum(1 for r in act if r["rest_ct"]),
               two_sided=sum(1 for r in act if r["sides"] == 2), cash0=cash0)
    return {"totals": tot, "pace": pace_table(mine)}


def poll(client, hist: dict) -> dict:
    now = datetime.now(timezone.utc)
    lst = load_list()
    own_wave = set(lst)
    joining: set = set()                        # the first combined read: the markets that join on it
    if COMBINED:
        seed = {} if hist.get("pres_at") else pres.read_seed(HIST_DIR)
        lst.update(joined_list(own_wave, hist, seed, now))
        if not hist.get("pres_at"):
            joining = set(lst) - own_wave
            if joining and not seed:
                print(f"{now:%Y-%m-%dT%H:%M:%SZ} {len(joining)} presidential markets join with no {pres.SEED_NAME}: "
                      f"their rewards count from now (python pvd_pres_page.py seed)", flush=True)
            pres.apply_seed(hist, joining, seed)
    tickers = sorted(lst)
    mk = read_markets(tickers)
    prefix = imm.CLIENT_ORDER_PREFIX + "-"
    own: dict = {t: [] for t in tickers}
    own_x: dict = {t: [] for t in tickers}      # ...the same orders at their exact prices
    for o in read_orders(client):
        t = o.get("ticker")
        if t in own and str(o.get("client_order_id", "")).startswith(prefix):
            # the BOT's cent buckets (order_yes_book_cents: a bid floored, an ask
            # ceiled), the same ones orderbook_levels files the book under. This
            # used round(): on a sub-penny book a 1.5c bid read 2c against its
            # level at 1c, a 9.2c ask NO 91 against NO 90, so our order matched no
            # level and its side scored 0. 11/07 01:50Z: 666 of 1,804 2028-wave
            # markets read under $0.75 for the period; scored the bot's way, 37.
            bp = imm.order_yes_book_cents(o)
            if bp is None:
                continue
            own[t].append((bp[0], bp[1], imm.order_remaining(o)))
            ox = imm.order_yes_exact_cents(o)
            own_x[t].append((bp[0], float(ox if ox is not None else bp[1]), imm.order_remaining(o)))
    quoted = [t for t in tickers if own[t]]
    # CASH (Jack 2026-11-07: "in dash, show how much cash is held up"): what this
    # page's resting orders would tie up if every one filled (a bid its price, an
    # ask 100 - its price, a contract; Kalshi reserves nothing for a resting
    # order, so this is exposure, not cash gone) and the account's free cash
    rest_coll = sum((px if sd == "bid" else 100 - px) * q
                    for t in quoted for sd, px, q in own[t]) / 100.0
    try:
        _b = client.get("/portfolio/balance") or {}
        _cash_cache.update(shard0=imm.ladder_cash(_b),
                           total=float(_b["balance_dollars"]) if _b.get("balance_dollars") is not None else None,
                           at=now.isoformat())
    except Exception:  # noqa: BLE001 -- keep the last good read
        pass
    bot_est = bot_est_fracs(set(quoted), now)
    _stale["books"] = 0
    with ThreadPoolExecutor(3) as ex:           # books only where the bot has no fresh row
        books = dict(ex.map(read_book, [t for t in quoted if t not in bot_est]))

    rows, est_rate = {}, 0.0
    for t in tickers:
        e, m = lst[t], mk.get(t) or {}
        stop = _ts(e.get("stop"))
        added = str(e.get("added") or "")
        by_scanner = added.startswith("scan 20")      # pvd_scan.py stamps "scan YYYY-MM-DDTHH:MMZ (...)"
        normal = e.get("kind") == pres.NORMAL_KIND     # the bot's normal path: no size or limits of the list's
        src = (e["src"] if normal else
               "stopped by hand" if e.get("stopped_at") else
               "extended" if e.get("extended") else
               "scan relit" if by_scanner and "relit" in added else
               "scan new" if by_scanner else "11/04 list")
        bid = round(_f(m.get("yes_bid_dollars")) * 100) or None
        ask = round(_f(m.get("yes_ask_dollars")) * 100) or None
        last = _f(m.get("last_price_dollars")) * 100 or None
        frac, sides, est_src = 0.0, 0, ""
        if t in bot_est:
            frac, sides, _pool, _sd = bot_est[t]
            est_src = "bot"
        else:
            ob = books.get(t)
            if ob:
                y, n = imm.orderbook_levels(ob)
                # on exact prices where the market is priced finer than a cent, as the bot's own
                # estimate since 12/30 (Jack: "Fix the bot's reward estimate to use exact prices")
                frac, sides, _x = imm.resting_reward_share(
                    ob, y, n, own[t], own_x[t], 1000.0, 0.5, True,
                    imm.market_price_ranges(m), imm.market_price_step(m))
                est_src = "dash"
        rate = frac * _f(e.get("pool_day"))
        est_rate += rate
        rows[t] = {"ticker": t, "event": e.get("event"), "series": t.split("-")[0],
                   "sub": m.get("yes_sub_title") or "", "status": m.get("status"),
                   "settle": settle_cents(m),
                   "bid": bid, "ask": ask, "last": round(last, 1) if last else None,
                   "limits": [e.get("bid_max"), e.get("ask_min")],
                   "our_bid": max((p for s, p, q in own[t] if s == "bid"), default=None),
                   "our_ask": min((p for s, p, q in own[t] if s == "ask"), default=None),
                   "rest_ct": round(sum(q for _s, _p, q in own[t])),
                   "rest_usd": sum((p if s == "bid" else 100 - p) * q for s, p, q in own[t]) / 100.0,
                   "share": round(frac, 4), "sides": sides, "rate": round(rate, 2), "est_src": est_src,
                   "pool": _f(e.get("pool_day")), "kind": e.get("kind") or "dead",
                   "size": None if normal else int(e.get("size") or 40),
                   # (a side sized 0 is OFF since 1b58188: shown as 0, not the size)
                   "bsize": None if normal else int(e["bid_size"] if e.get("bid_size") is not None
                                                    else e.get("size") or 40),
                   "asize": None if normal else int(e["ask_size"] if e.get("ask_size") is not None
                                                    else e.get("size") or 40),
                   "stop": e.get("stopped_at") or e.get("stop"),
                   "active": bool(stop and stop > now and not e.get("stopped_at")), "src": src,
                   "period": e.get("period_start") or "wave-1104",
                   "hrs_left": round(max(0.0, (stop - now).total_seconds() / 3600.0), 2) if stop else 0.0}

    day_new = roll_day(hist, now)               # before the integration: a day starts at the last read
    day0 = hist["day0"]
    # est rewards: integrate each market's rate since the previous read
    prev = hist.get("last_ts")
    dt = credit_days(prev, now.timestamp())
    if prev and dt == 0.0 and now.timestamp() - prev > GAP_MAX_SECS:
        print(f"{now:%Y-%m-%dT%H:%M:%SZ} gap of {(now.timestamp() - prev) / 3600:.1f} h since the last read "
              f"not credited (GAP_MAX_SECS {GAP_MAX_SECS:.0f})", flush=True)
    cum = hist.setdefault("cum", {})
    # banked THIS program period (Kalshi's $1 floor counts per period): resets
    # when the scanner relists a market on a new period (its period_start moves)
    pcum = hist.setdefault("pcum", {})
    for t, r in rows.items():
        add = r["rate"] * max(dt, 0.0)
        cum[t] = cum.get(t, 0.0) + add
        pk, pv = pcum.get(t) or [r["period"], cum[t] - add]
        if pk != r["period"]:
            pk, pv = r["period"], 0.0
        pcum[t] = [pk, pv + add]
        r["period_est"] = round(pcum[t][1], 2)
        r["proj_period"] = round(pcum[t][1] + (r["rate"] * r["hrs_left"] / 24.0 if r["active"] else 0.0), 2)
    hist["last_ts"] = now.timestamp()

    # trading: the bot's fills since the go-live, FIFO, marked at the last trade
    fills = bot_fills(set(tickers), GO_LIVE.timestamp())
    pre_go = pre_golive_fills(set(tickers), GO_LIVE.timestamp())    # ...and what each carried in
    per: dict = {t: [] for t in tickers}
    per_cost: dict = {t: [] for t in tickers}     # what each fill ties up a contract (bands_fill)
    recent = []
    for f in fills:
        n = _f(f.get("count"))
        d = n if f.get("our_book_side") == "bid" else -n
        px = _f(f.get("yes_price_cents"))
        per[f["ticker"]].append((d, px))
        per_cost[f["ticker"]].append(px if f.get("our_book_side") == "bid" else 100 - px)
        recent.append({"ts": datetime.fromtimestamp(_f(f.get("ts")), timezone.utc).strftime("%H:%M:%S"),
                       "at": round(_f(f.get("ts"))),
                       "ticker": f["ticker"], "side": "BUY YES" if d > 0 else "SELL YES",
                       "n": round(n, 1), "px": round(_f(f.get("yes_price_cents")))})
    # FILLS AND CASH BY PRICE (Jack 2026-11-07: "add to dash, fills (and cash held)
    # segmented by price"): by what a fill ties up a contract -- a bid its price, an
    # ask 100 - its price -- the cheap-side tiers' bands, then 30-50 / 50-70 / 70-90 / 90+
    # (each fill is filed in the rows loop below, once fifo says how much of it closed a
    # position: a close ties up nothing -- bands_fill)
    bands = new_bands()
    # fills over time: contracts per 5-min bucket since go-live, YES bought
    # (our bids filled) and YES sold (our asks filled)
    b0 = GO_LIVE.timestamp(); step = 300.0
    nb = int((now.timestamp() - b0) // step) + 1
    fb_bid, fb_ask = [0.0] * nb, [0.0] * nb
    for f in fills:
        i = int((_f(f.get("ts")) - b0) // step)
        if 0 <= i < nb:
            (fb_bid if f.get("our_book_side") == "bid" else fb_ask)[i] += _f(f.get("count"))
    fill_series = {"t0": b0, "step": step, "bid": [round(v, 1) for v in fb_bid],
                   "ask": [round(v, 1) for v in fb_ask]}
    tot = {"real": 0.0, "open": 0.0, "cost": 0.0, "fills": len(fills),
           "fill_ct": sum(_f(f.get("count")) for f in fills), "rest_coll": round(rest_coll, 2),
           "cash0": _cash_cache.get("shard0"), "cash_all": _cash_cache.get("total"), "cash_at": _cash_cache.get("at"),
           "carried_n": 0, "carried_ct": 0.0, "carried_cost": 0.0, "carried_closed": 0.0, "carried_real": 0.0,
           "day_trade": 0.0, "day_est": 0.0, "day_at": day0["at"]}
    trade_by: dict = {}
    for t, r in rows.items():
        # (a position from before the go-live: carried lots, apart from this page's trading)
        carried = fifo(pre_go[t], None)["lots"] if pre_go.get(t) else None
        fx = fifo(per[t], mark_fn(mk.get(t) or {}), r["settle"], carried=carried)
        mark = fx["mark"]
        held, held_cost = held_position(fx)
        r.update(real=round(fx["real"], 2), open=round(fx["open"], 2),
                 trade=round(fx["real"] + fx["open"], 2), pos=round(held),
                 carried=round(sum(q for q, _px in fx["carried_left"])),
                 est=round(cum.get(t, 0.0), 2), n_fills=len(per[t]), cost=round(fx["cost"], 2))
        r["net"] = round(r["trade"] + r["est"], 2)
        if day_new or t in joining:
            day0["trade"][t], day0["est"][t] = fx["real"] + fx["open"], cum.get(t, 0.0)
        day_trade = fx["real"] + fx["open"] - day0["trade"].get(t, 0.0)
        day_est = cum.get(t, 0.0) - day0["est"].get(t, 0.0)
        r.update(day_trade=round(day_trade, 2), day_est=round(day_est, 2), day_net=round(day_trade + day_est, 2))
        tot["day_trade"] += day_trade
        tot["day_est"] += day_est
        trade_by[t] = round(fx["real"] + fx["open"], 4)
        # UNWINDING: the position's state and what it ties up at cost (a carried lot too)
        r["pos_cost"] = round(held_cost, 2)
        r["ustate"] = unwind_state(r)
        if fx["carried_left"]:
            tot["carried_n"] += 1
            tot["carried_ct"] += abs(r["carried"])
            tot["carried_cost"] += held_cost - fx["cost"]
        tot["carried_closed"] += fx["carried_closed"]
        tot["carried_real"] += fx["carried_real"]
        tot["real"] += fx["real"]
        tot["open"] += fx["open"]
        tot["cost"] += fx["cost"]
        for (d, _px), cost_c, c in zip(per[t], per_cost[t], fx["closed"]):
            bands_fill(bands, abs(d), cost_c, c)
        bands_lots(bands, fx["lots"], mark)
    # ...and what each band QUOTES (resting contracts and what they'd tie up) and
    # EARNS: a market's rewards split between its two sides by each side's share
    # of its own book (our contracts / ours + the rest of that side, from the bot's
    # cycle log; an even split without it) -- an estimate, as Kalshi pays per market
    for t in quoted:
        r = rows.get(t)
        if r is None:
            continue
        bands_quotes(bands, own[t], (bot_est.get(t) or (None, None, None, {}))[3] or {},
                     r.get("est", 0.0), r.get("rate", 0.0))
    # LATEST RELIGHT (Jack 2026-11-18, the w1113-fxmetals relight: "clearly show this data for
    # the latest relit wave"): the header's numbers over the markets on the program periods
    # RUNNING NOW -- every period with a market still before its stop -- or, once all have
    # ended, the newest one. The page's own totals run since go-live and mix in every
    # earlier period's rewards, fills and positions (11/18: $2,774 "so far" since 11/13, and
    # its 2 fills and -$10.80 were on 11/15 and 11/17 events). Each market counts from ITS
    # period's start: rewards banked this period; fills, trading P&L and cash held = its
    # fills since; pacing vs $1 and LATEST_TARGET. It took the NEWEST period only: 11/19
    # 17:01Z 439 new w1113-fxmetals strikes (January events) listed on a period of their
    # own, and the block dropped the 336 still running since the 11/18 relight -- $239
    # banked and T16150's 825 -- to read $0.02 (Jack: "the P&L looks broken").
    latest = None
    lps = latest_periods(rows)
    if lps:
        lp = max(lps)
        lts = [t for t, r in rows.items() if r["period"] in lps]
        p_ts = {p: _ts(p) for p in lps}
        lfills: dict = {t: [] for t in lts}
        lcost: dict = {t: [] for t in lts}
        # its fills before its period, from before the go-live on: what it carried in
        pre: dict = {t: list(pre_go.get(t) or ()) for t in lts}
        for f in fills:
            t = f["ticker"]
            if t not in lfills:
                continue
            ps = p_ts.get(rows[t]["period"])
            n = _f(f.get("count"))
            px = _f(f.get("yes_price_cents"))
            fl = (n if f.get("our_book_side") == "bid" else -n, px)
            if ps is None or _f(f.get("ts")) >= ps.timestamp():
                lfills[t].append(fl)
                lcost[t].append(px if f.get("our_book_side") == "bid" else 100 - px)
            else:
                pre[t].append(fl)
        la = [rows[t] for t in lts if rows[t]["active"]]
        lpn = [[p, sum(1 for t in lts if rows[t]["period"] == p)] for p in sorted(lps)]
        latest = {"period": lp, "periods": lpn, "period_groups": period_groups(lpn),
                  "n": len(lts), "listed": len(la), "quoted": sum(1 for r in la if r["rest_ct"]),
                  "two_sided": sum(1 for r in la if r["sides"] == 2),
                  "both": sum(1 for r in la if our_sides(r) == "both sides"),
                  "one": sum(1 for r in la if our_sides(r) in ("bid only", "ask only")
                             and r.get("ustate") not in UNWIND_STATES),
                  "rest_ct": sum(rows[t]["rest_ct"] for t in lts),
                  "rest_coll": sum((px if sd == "bid" else 100 - px) * q for t in lts for sd, px, q in own[t]) / 100.0,
                  "est": sum(rows[t]["period_est"] for t in lts),
                  "proj_est": sum(rows[t]["proj_period"] for t in lts),
                  "rate": sum(rows[t]["rate"] for t in lts),
                  "target": LATEST_TARGET,
                  "ok_target": sum(1 for r in la if r["proj_period"] >= LATEST_TARGET),
                  "ok_1": sum(1 for r in la if r["proj_period"] >= 1.0),
                  "short_1": sum(1 for r in la if r["proj_period"] < 1.0),
                  # UNWINDING: held markets resting only the closing order (or nothing),
                  # and how many of the under-$1 are those
                  "unwind_n": sum(1 for r in la if r.get("ustate") in UNWIND_STATES),
                  "unwind_rest": sum(1 for r in la if r.get("ustate") == "unwinding"),
                  "unwind_ct": sum(abs(r.get("pos") or 0) for r in la if r.get("ustate") in UNWIND_STATES),
                  "unwind_cost": sum(r.get("pos_cost") or 0.0 for r in la if r.get("ustate") in UNWIND_STATES),
                  "hold_quote_n": sum(1 for r in la if r.get("ustate") == "holding + quoting"),
                  "short_1_unwind": sum(1 for r in la if r["proj_period"] < 1.0
                                        and r.get("ustate") in UNWIND_STATES),
                  "fills": sum(len(v) for v in lfills.values()),
                  "fill_ct": sum(abs(q) for v in lfills.values() for q, _p in v),
                  "real": 0.0, "open": 0.0, "cost": 0.0,
                  "close_fills": 0, "close_ct": 0.0, "carried_ct": 0.0, "carried_real": 0.0}
        lbands = new_bands()
        for t in lts:
            fx = relight_fx(pre[t], lfills[t], mark_fn(mk.get(t) or {}), rows[t]["settle"])
            latest["real"] += fx["real"]
            latest["open"] += fx["open"]
            latest["cost"] += fx["cost"]
            latest["carried_ct"] += fx["carried_closed"]
            latest["carried_real"] += fx["carried_real"]
            for (q, _px), cost_c, c in zip(lfills[t], lcost[t], fx["closed"]):
                bands_fill(lbands, abs(q), cost_c, c)
                latest["close_fills"] += 1 if c > 1e-9 else 0
                latest["close_ct"] += c
            bands_lots(lbands, fx["lots"], fx["mark"])
            if own.get(t):
                bands_quotes(lbands, own[t], (bot_est.get(t) or (None, None, None, {}))[3] or {},
                             rows[t]["period_est"], rows[t]["rate"])
        latest["trade"] = latest["real"] + latest["open"]
        latest["net"] = latest["trade"] + latest["est"]
        latest = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in latest.items()}
        latest["by_price"] = bands_out(lbands)
    tot["trade"] = tot["real"] + tot["open"]
    tot["est"] = sum(cum.get(t, 0.0) for t in tickers)
    tot["net"] = tot["trade"] + tot["est"]
    tot["day_net"] = tot["day_trade"] + tot["day_est"]
    tot["rate"] = est_rate
    act = [r for r in rows.values() if r["active"]]
    tot["quoted"] = sum(1 for r in act if r["rest_ct"])
    tot["listed"] = len(act)
    tot["ended"] = len(rows) - len(act)
    tot["two_sided"] = sum(1 for r in act if r["sides"] == 2)
    tot["rest_ct"] = sum(r["rest_ct"] for r in rows.values())
    tot["period_ok"] = sum(1 for r in act if r["proj_period"] >= 1.0)
    tot["period_short"] = sum(1 for r in act if r["proj_period"] < 1.0)
    tot["period_short_unwind"] = sum(1 for r in act if r["proj_period"] < 1.0
                                     and r.get("ustate") in UNWIND_STATES)
    tot["unwind_n"] = sum(1 for r in act if r.get("ustate") in UNWIND_STATES)
    stops = sorted({r["stop"] for r in act if r["stop"]})
    end = _ts(stops[0]) if stops else None
    hrs_left = max(0.0, (end - now).total_seconds() / 3600.0) if end else 0.0
    tot["proj_est"] = tot["est"] + sum(r["rate"] * r["hrs_left"] / 24.0 for r in act)
    stop_mix: dict = {}
    for r in act:
        stop_mix[r["stop"]] = stop_mix.get(r["stop"], 0) + 1
    srcs: dict = {}
    for r in rows.values():
        k = srcs.setdefault(r["src"], {"src": r["src"], "n": 0, "active": 0, "quoted": 0, "est": 0.0,
                                       "trade": 0.0, "rate": 0.0, "fills": 0})
        k["n"] += 1
        k["active"] += 1 if r["active"] else 0
        k["quoted"] += 1 if r["rest_ct"] else 0
        for f in ("est", "trade", "rate"):
            k[f] += r[f]
        k["fills"] += r["n_fills"]
    for k in srcs.values():
        k["net"] = round(k["est"] + k["trade"], 2)
        for f in ("est", "trade", "rate"):
            k[f] = round(k[f], 2)
    try:
        with open(SCAN_FILE, encoding="utf-8") as fh:
            scan = json.load(fh)
        scan.pop("taken", None)
    except (OSError, ValueError):
        scan = None
    kinds: dict = {}
    for r in rows.values():
        k = kinds.setdefault(r["kind"], {"kind": r["kind"], "n": 0, "quoted": 0, "est": 0.0, "trade": 0.0,
                                         "real": 0.0, "open": 0.0, "rate": 0.0, "fills": 0, "pos_mkts": 0})
        k["n"] += 1 if r["active"] else 0
        k["quoted"] += 1 if r["rest_ct"] else 0
        for f in ("est", "trade", "real", "open", "rate"):
            k[f] += r[f]
        k["fills"] += r["n_fills"]
        k["pos_mkts"] += 1 if r["pos"] else 0
    for k in kinds.values():
        k["net"] = k["est"] + k["trade"]
        for f in ("est", "trade", "real", "open", "rate", "net"):
            k[f] = round(k[f], 2)
    kd, kl = kinds.get("dead", {}), kinds.get("live", {})
    hist["trade_by"] = trade_by
    if COMBINED and not hist.get("pres_at"):
        pres.shift_series(hist.get("series") or [], [rows[t] for t in joining])
        hist["pres_at"] = now.isoformat()
    hist.setdefault("series", []).append(
        [round(now.timestamp()), round(tot["est"], 2), round(tot["trade"], 2), round(tot["net"], 2),
         kd.get("est", 0.0), kd.get("trade", 0.0), kl.get("est", 0.0), kl.get("trade", 0.0)])
    hist["series"] = hist["series"][-2000:]
    save_hist(hist)

    by: dict = {}
    for r in rows.values():
        b = by.setdefault(r["series"], {"series": r["series"], "n": 0, "quoted": 0, "est": 0.0,
                                        "trade": 0.0, "rate": 0.0, "fills": 0})
        b["n"] += 1 if r["active"] else 0
        b["quoted"] += 1 if r["rest_ct"] else 0
        b["est"] += r["est"]
        b["trade"] += r["trade"]
        b["rate"] += r["rate"]
        b["fills"] += r["n_fills"]
    for b in by.values():
        b["net"] = round(b["est"] + b["trade"], 2)
        for k in ("est", "trade", "rate"):
            b[k] = round(b[k], 2)

    pace = pace_table(rows)
    # ONE SIDE OR BOTH (Jack 2026-11-18: "build into the dash how many markets are one sided
    # vs two sided. and whether they're above threshold or not based on that split"): every
    # active market by the sides WE rest (our bid / our ask -- not the book's qualifying
    # sides), each group by where it paces this period (banked + the rate now x the hours to
    # its stop) against LATEST_TARGET and Kalshi's $1 floor
    # (an UNWINDING market -- holding, only the closing order resting -- is its own group,
    # not "bid only" / "ask only")
    sides_g = {k: {"label": k, "n": 0, "ok_target": 0, "ok_1": 0, "short": 0, "rate": 0.0, "proj": 0.0}
               for k in ("both sides", "bid only", "ask only", "unwinding (closing order only)",
                         "not quoting")}
    for r in rows.values():
        if not r["active"]:
            continue
        g = sides_g["unwinding (closing order only)" if r.get("ustate") in UNWIND_STATES
                    else our_sides(r)]
        pj = r["proj_period"]
        g["n"] += 1
        g["ok_target" if pj >= LATEST_TARGET else "ok_1" if pj >= 1.0 else "short"] += 1
        g["rate"] += r["rate"]
        g["proj"] += pj
    sides_tab = {"target": LATEST_TARGET,
                 "rows": [{k: (round(v, 2) if isinstance(v, float) else v) for k, v in g.items()}
                          for g in sides_g.values()]}
    return {"now": now.isoformat(), "go_live": GO_LIVE.isoformat(), "stale": dict(_stale), "pace": pace,
            "by_price": bands_out(bands),
            "end": end.isoformat() if end else None, "hrs_left": round(hrs_left, 2),
            "totals": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in tot.items()},
            "latest": latest, "sides": sides_tab,
            "groups": pres.group_table(rows) if COMBINED else None, "left_out": pres.left_out() if COMBINED else [],
            "wave": wave_block(rows, own_wave, tot["cash0"]) if COMBINED else None,
            "rows": sorted(rows.values(), key=lambda r: r["trade"]),
            "by_series": sorted(by.values(), key=lambda b: b["net"]),
            "by_kind": sorted(kinds.values(), key=lambda k: k["kind"]),
            "by_src": sorted(srcs.values(), key=lambda k: k["src"]), "scan": scan,
            "stop_mix": sorted(stop_mix.items()),
            "series": hist["series"], "fill_series": fill_series, "recent": recent[-40:][::-1]}


def poller() -> None:
    client = imm._fair_reader_client()
    hist = load_hist()
    while True:
        t0 = time.time()
        try:
            d = poll(client, hist)
            with _lock:
                _state["data"], _state["err"] = d, None
        except Exception as e:  # noqa: BLE001 -- keep polling, show the error
            with _lock:
                _state["err"] = f"{type(e).__name__}: {e}"[:300]
        nxt = t0 + POLL_SECS
        with _lock:
            _state["next"] = nxt
        time.sleep(max(5.0, nxt - time.time()))


PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dead Books Live</title>
<style>
:root{--dead:#7c3aed;--live:#0891b2;--est:#2563eb;--trade:#ea580c;--bg:#fafaf9;--fg:#1c1917;--mut:#78716c;--line:#e7e5e4;--card:#fff;--up:#15803d;--dn:#b91c1c;--hi:#fef3c7}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--dead:#a78bfa;--live:#22d3ee;--est:#60a5fa;--trade:#fb923c;--bg:#0c0a09;--fg:#e7e5e4;--mut:#a8a29e;--line:#292524;--card:#1c1917;--up:#4ade80;--dn:#f87171;--hi:#422006}}
:root[data-theme="dark"]{--dead:#a78bfa;--live:#22d3ee;--est:#60a5fa;--trade:#fb923c;--bg:#0c0a09;--fg:#e7e5e4;--mut:#a8a29e;--line:#292524;--card:#1c1917;--up:#4ade80;--dn:#f87171;--hi:#422006}
body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:14px/1.4 system-ui,sans-serif}
h1{font-size:18px;margin:0 0 4px}h2{font-size:15px;margin:18px 0 6px}.mut{color:var(--mut)}.up{color:var(--up)}.dn{color:var(--dn)}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:8px;margin:12px 0}
.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 12px}
.tile b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.tile small{font-size:12px;color:var(--mut)}
.tile.big b{font-size:28px}
.wrap{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:8px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:5px 8px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{font-weight:600;color:var(--mut);font-size:12px;cursor:pointer;user-select:none}td:first-child,th:first-child{text-align:left}
tr.pos td{background:var(--hi)}tr.off td{opacity:.5}
.err{color:var(--dn);margin:8px 0}.key{font-size:12px}
.tag{display:inline-block;padding:1px 6px;border-radius:9px;font-size:11px;font-weight:600;color:#fff}.tag.dead{background:var(--dead)}.tag.live{background:var(--live)}
.tag.normal{background:var(--mut)}.tag.unw{background:var(--trade)}.tag.hq{background:var(--est)}tr.unwrow td{font-style:italic}
.scope{margin:18px 0 0;font-size:13px}.scope button{font:inherit;padding:4px 10px;margin-left:6px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--fg);cursor:pointer}.scope button.on{background:var(--fg);color:var(--card);border-color:var(--fg)}
</style></head><body>
<h1>Post-vote dead books</h1><div class="mut" id="sub">loading...</div>
<div class="mut" id="scan" style="font-size:12px;margin-top:2px"></div>
<div class="err" id="err"></div>
<div id="grpbox" style="display:none"><h2>By group <span class="mut" id="grpsub" style="font-weight:400;font-size:12px"></span></h2>
<div class="wrap"><table><thead><tr><th>Group</th><th>Quoting / listed</th><th>Today net</th><th>Today trading</th><th>Today rewards</th><th>Est rewards</th><th>Trading P&amp;L</th><th>Net</th><th>Est $/day now</th><th>Cash held</th><th>Fills</th></tr></thead><tbody id="grp"></tbody></table></div></div>
<h2 id="lhead" style="display:none"></h2>
<div class="tiles" id="ltiles"></div>
<h2 id="thead" style="display:none">Whole wave, every period since go-live</h2>
<div class="tiles" id="tiles"></div>
<h2>Pacing this period <span class="mut" id="pacesub" style="font-weight:400;font-size:12px"></span></h2>
<div class="wrap" style="margin-bottom:8px"><table><thead><tr><th>Pacing to</th><th>Markets</th><th>Share</th><th>Est $/day now</th><th>Proj. this period</th><th>Earning $0 now</th></tr></thead><tbody id="pace"></tbody></table></div>
<h2>One side or both <span class="mut" style="font-weight:400;font-size:12px">(active markets by the sides we rest -- our bid, our ask -- and where each paces this period: banked + the rate now x the hours to its stop)</span></h2>
<div class="wrap" style="margin-bottom:8px"><table><thead><tr><th>We quote</th><th>Markets</th><th id="sdt">target+</th><th id="sd1">$1.00 to target</th><th>Under $1</th><th>Est $/day now</th><th>Proj. this period</th></tr></thead><tbody id="sides"></tbody></table></div>
<div class="scope" id="scopebar2" style="display:none"><span class="mut">This table shows:</span><button id="sc_l2" onclick="setScope('latest')"></button><button id="sc_w2" onclick="setScope('all')"></button></div>
<h2>Quotes, rewards, fills and cash by price <span class="mut" id="bpsub" style="font-weight:400;font-size:12px">(by what a fill ties up a contract: a bid its price, an ask 100 - its price, and a fill that closes a position ties up nothing -- it shows as closing, not in Cash used; quotes now, the rest since go-live; a market's rewards split between its sides by each side's share of its book, an estimate)</span></h2>
<div class="wrap" style="margin-bottom:8px"><table><thead><tr><th>Cost per contract</th><th>Quoted contracts</th><th>Avg quote size</th><th>Quoted $</th><th>Rewards so far</th><th>Rewards / contract</th><th>Est $/day now</th><th>Fills</th><th>Contracts filled</th><th>Cash used</th><th>Open contracts</th><th>Cash held now</th><th>Open P&amp;L (at last)</th></tr></thead><tbody id="byprice"></tbody></table></div>
<div class="wrap" style="padding:8px 12px"><div class="mut key">Cumulative since go-live, a point every 5 min:
<b style="color:var(--est)">&#9644; est rewards</b> &nbsp;<b style="color:var(--trade)">&#9644; trading P&amp;L</b> &nbsp;<b>&#9644; net</b></div>
<svg id="chart" viewBox="0 0 800 220" style="width:100%;height:220px;display:block"></svg></div>
<div class="wrap" style="padding:8px 12px;margin-top:8px"><div class="mut key">Fills since go-live, cumulative (contracts):
<b>&#9644; total</b> &nbsp;<b style="color:var(--up)">&#9644; YES bought (our bids)</b> &nbsp;<b style="color:var(--dn)">&#9644; YES sold (our asks)</b></div>
<svg id="fcum" viewBox="0 0 800 180" style="width:100%;height:180px;display:block"></svg></div>
<div class="wrap" style="padding:8px 12px;margin-top:8px"><div class="mut key">Fills per 5 minutes (contracts):
<b style="color:var(--up)">&#9632; YES bought</b> &nbsp;<b style="color:var(--dn)">&#9632; YES sold</b></div>
<svg id="fbar" viewBox="0 0 800 160" style="width:100%;height:160px;display:block"></svg></div>
<h2>Dead books vs live books</h2>
<div class="wrap"><table><thead><tr><th>Kind</th><th>Listed</th><th>Quoting</th><th>Est rewards</th><th>Trading P&amp;L</th><th>realized / open</th><th>Net</th><th>Est $/day now</th><th>Fills</th><th>Mkts with a position</th></tr></thead><tbody id="kinds"></tbody></table></div>
<div class="wrap" style="padding:8px 12px;margin-top:8px"><div class="mut key">Net (est rewards + trading) by kind, cumulative:
<b style="color:var(--dead)">&#9644; dead books</b> &nbsp;<b style="color:var(--live)">&#9644; live books</b> &nbsp;<span class="mut">(dashed = trading P&amp;L only)</span></div>
<svg id="kchart" viewBox="0 0 800 180" style="width:100%;height:180px;display:block"></svg></div>
<h2>By source <span class="mut" style="font-weight:400;font-size:12px">(11/04 list = the hand-built list; scan = added by pvd_scan.py every 15 min: new programs, relit periods, extended stops)</span></h2>
<div class="wrap"><table><thead><tr><th>Source</th><th>Entries</th><th>Active</th><th>Quoting</th><th>Est rewards</th><th>Trading P&amp;L</th><th>Net</th><th>Est $/day now</th><th>Fills</th></tr></thead><tbody id="src"></tbody></table></div>
<div class="scope" id="scopebar" style="display:none"><span class="mut">By series, Markets and Recent fills show:</span><button id="sc_l" onclick="setScope('latest')"></button><button id="sc_w" onclick="setScope('all')"></button></div>
<h2>By series <span class="mut" id="sersub" style="font-weight:400;font-size:12px"></span></h2>
<div class="wrap"><table><thead><tr><th>Series</th><th>Listed</th><th>Quoting</th><th>Est rewards</th><th>Trading P&amp;L</th><th>Net</th><th>Est $/day now</th><th>Fills</th></tr></thead><tbody id="ser"></tbody></table></div>
<h2>Markets <span id="msub" style="font-weight:400;font-size:13px"></span> <span class="mut" style="font-weight:400;font-size:12px">(click a header to sort; highlighted = holding a position from these quotes -- Status <b>unwinding</b> = only the order that closes it rests, <b>holding + quoting</b> = the adding side rests too; faded = no order resting or past its stop. Banked = est rewards this program period, vs Kalshi's $1 floor)</span></h2>
<div class="wrap"><table><thead><tr id="mh"></tr></thead><tbody id="rows"></tbody></table></div>
<h2>Recent fills <span class="mut" id="fsub" style="font-weight:400;font-size:12px"></span></h2>
<div class="wrap"><table><thead><tr><th>Time (ET)</th><th>Market</th><th>Side</th><th>Qty</th><th>Price</th></tr></thead><tbody id="fills"></tbody></table></div>
<script>
const $=id=>document.getElementById(id);
const money=v=>(v<0?'-$':'$')+Math.abs(v).toFixed(2);
const cls=v=>v>0.005?'up':v<-0.005?'dn':'';
const COLS=[['ticker','Market'],['kind','Kind'],['src','Source'],['stop','Stop (ET)'],['size','Size'],['bid','Book bid'],['ask','Book ask'],['last','Last'],['our_bid','Our bid'],['our_ask','Our ask'],
 ['limits','Limits'],['pos','Pos'],['ustate','Status'],['day_net','Today'],['trade','Trading P&L'],['est','Est rewards'],['net','Net'],['period_est','Banked (period)'],['proj_period','Proj. by stop'],['rate','Est $/day'],['share','Share'],['n_fills','Fills']];
const etS=s=>s?new Date(s).toLocaleString('en-US',{timeZone:'America/New_York',month:'numeric',day:'numeric',hour:'numeric',minute:'2-digit'}):'-';
const bar=v=>v>=1.3?'up':v>=1.0?'':'dn';
let sortK='trade',sortDir=1,D=null;
// Jack 2026-11-24, on the FX relight: "Yes, filter it" -- By series, Markets and Recent fills show the
// LATEST RELIGHT's markets (the periods in its block up top) by default; "Whole wave" shows every period.
let scope=(()=>{try{return localStorage.getItem('pvdScope')||'latest'}catch(e){return 'latest'}})();
function setScope(s){scope=s;try{localStorage.setItem('pvdScope',s)}catch(e){}render()}
function serRows(rs){const by={};for(const r of rs){const b=by[r.series]??={series:r.series,n:0,quoted:0,est:0,trade:0,rate:0,fills:0};
  b.n+=r.active?1:0;b.quoted+=r.rest_ct?1:0;b.est+=r.est||0;b.trade+=r.trade||0;b.rate+=r.rate||0;b.fills+=r.n_fills||0}
  return Object.values(by).map(b=>({...b,net:b.est+b.trade})).sort((a,b)=>a.net-b.net)}
function sortBy(k){if(sortK===k)sortDir=-sortDir;else{sortK=k;sortDir=(k==='ticker'?1:(k==='trade'?1:-1))}render()}
$('mh').innerHTML=COLS.map(([k,n])=>`<th onclick="sortBy('${k}')">${n}</th>`).join('');
async function tick(){
  try{const r=await fetch('/data',{cache:'no-store'});const j=await r.json();
    $('err').textContent=j.err||'';if(j.data){D=j.data;D._next=j.next;render()}}catch(e){$('err').textContent='page: '+e}
}
function render(){
  const d=D,t=d.totals;
  const nxt=d._next?Math.max(0,Math.round(d._next-Date.now()/1000)):null;
  const st=d.stale||{};$('err').textContent=(st.markets||st.books)?`Kalshi rate limit on this read: ${st.markets||0} market and ${st.books||0} book reads reused from the previous read`:($('err').textContent||'');
  $('sub').textContent='updated '+new Date(d.now).toLocaleTimeString('en-US',{timeZone:'America/New_York'})+' ET'+
    (nxt!=null?' | next read in '+Math.ceil(nxt/60)+' min':'')+' | live since '+etS(d.go_live)+' ET | '+
    (d.end?'next stop '+etS(d.end)+' ET (in '+d.hrs_left.toFixed(1)+'h): '+(d.stop_mix||[]).map(([s,n])=>n+' to '+etS(s)).join(', '):'no listed market is active');
  // the relight's own table when the toggle says "This relight" (Jack 2026-11-25: "need to see 'Quotes,
  // rewards, fills and cash by price' section for just the relight")
  const bLPs=new Set(d.latest?(d.latest.periods||[[d.latest.period]]).map(p=>p[0]):[]);
  const bpHas=bLPs.size>0&&!!(d.latest&&d.latest.by_price),bpL=scope==='latest'&&bpHas;
  const bp=(bpL?d.latest.by_price:d.by_price)||[];
  $('scopebar2').style.display=bpHas?'':'none';
  if(bpHas){const nL=(d.rows||[]).filter(r=>bLPs.has(r.period)).length;
    $('sc_l2').textContent=`This relight (${nL.toLocaleString()} markets)`;$('sc_w2').textContent=`Whole wave (${(d.rows||[]).length.toLocaleString()})`;
    $('sc_l2').className=bpL?'on':'';$('sc_w2').className=bpL?'':'on'}
  $('bpsub').textContent=bpL?'(this relight\'s markets only, each from its own period\'s start: quotes now, rewards banked this period, '+
    'fills since then and the position those fills opened -- a position carried in from an earlier period is under Whole wave, '+
    'and a fill that closes one shows as closing, not as a new position; '+
    'by what a fill ties up a contract: a bid its price, an ask 100 - its price, and a closing fill ties up nothing (not in Cash used); '+
    'a market\'s rewards split between its sides by each side\'s share of its book, an estimate)'
    :'(by what a fill ties up a contract: a bid its price, an ask 100 - its price, and a fill that closes a position ties up '+
    'nothing -- it shows as closing, not in Cash used; quotes now, the rest since go-live; '+
    'a market\'s rewards split between its sides by each side\'s share of its book, an estimate)';
  if(bp.length){
    const S=k=>bp.reduce((a,b)=>a+(b[k]||0),0);
    const rpc=(r,c)=>c?'$'+(r/c).toFixed(4):'';
    const avg=(c,n)=>n?`${Math.round(c/n).toLocaleString()} <span class="mut">(${n.toLocaleString()} sides)</span>`:'';
    $('byprice').innerHTML=bp.map(b=>`<tr><td>${b.band}</td><td>${b.q_ct?Math.round(b.q_ct).toLocaleString():''}</td><td>${avg(b.q_ct,b.q_n)}</td><td>${b.q_usd?money(b.q_usd):''}</td>`+
      `<td style="color:var(--est)">${b.rew?money(b.rew):''}</td><td>${rpc(b.rew,b.q_ct)}</td><td>${b.rate?money(b.rate):''}</td>`+
      `<td>${b.fills||''}${b.close_fills?` <span class="mut">(${b.close_fills} closing)</span>`:''}</td>`+
      `<td>${b.ct?Math.round(b.ct).toLocaleString():''}${b.close_ct?` <span class="mut">(${Math.round(b.close_ct).toLocaleString()} closing)</span>`:''}</td>`+
      `<td>${b.used?money(b.used):''}</td><td>${b.open_ct?Math.round(b.open_ct).toLocaleString():''}</td><td><b>${b.held?money(b.held):''}</b></td>`+
      `<td class="${cls(b.open_pl)}">${b.open_ct?money(b.open_pl):''}</td></tr>`).join('')+
      `<tr><td class="mut">total</td><td>${Math.round(S('q_ct')).toLocaleString()}</td><td>${avg(S('q_ct'),S('q_n'))}</td><td>${money(S('q_usd'))}</td><td style="color:var(--est)">${money(S('rew'))}</td>`+
      `<td>${rpc(S('rew'),S('q_ct'))}</td><td>${money(S('rate'))}</td><td>${S('fills')}${S('close_fills')?` <span class="mut">(${S('close_fills')} closing)</span>`:''}</td>`+
      `<td>${Math.round(S('ct')).toLocaleString()}${S('close_ct')?` <span class="mut">(${Math.round(S('close_ct')).toLocaleString()} closing)</span>`:''}</td><td>${money(S('used'))}</td>`+
      `<td>${Math.round(S('open_ct')).toLocaleString()}</td><td><b>${money(S('held'))}</b></td><td class="${cls(S('open_pl'))}">${money(S('open_pl'))}</td></tr>`;
  }
  const pc=d.pace;
  if(pc){
    const u=pc.unwind;
    $('pacesub').textContent=`(${pc.quoted} quoted of ${pc.active} active; each row runs from its price up to the row above, so under $1 = the $0.75 and under-$0.75 rows; banked this period + the rate now x the hours to the stop; Kalshi pays a period only from $1; markets holding a position and only closing it are on the Unwinding row, not in the rows above it; share from the bot's own cycle log for ${pc.src_bot??0} of ${pc.quoted})`;
    $('pace').innerHTML=pc.buckets.map((b,i)=>`<tr><td>${i<2?'<b>'+b.label+'</b>':b.label}</td><td>${b.n.toLocaleString()}</td>`+
      `<td>${(100*b.share).toFixed(1)}%</td><td>${money(b.rate)}</td><td>${money(b.proj)}</td><td>${b.zero?b.zero.toLocaleString():''}</td></tr>`).join('')+
      (u&&u.n?`<tr class="unwrow"><td><span class="tag unw">unwinding</span> ${u.label}<div class="mut" style="font-size:11px">${Math.round(u.pos_ct).toLocaleString()} contracts held, ${money(u.cost)} at cost &middot; ${u.under_1} of them under $1 (not sized up: they earn ~nothing while they close)</div></td>`+
        `<td>${u.n.toLocaleString()}</td><td>${(100*u.share).toFixed(1)}%</td><td>${money(u.rate)}</td><td>${money(u.proj)}</td><td>${u.zero?u.zero.toLocaleString():''}</td></tr>`:'')+
      `<tr><td class="mut">total</td><td>${pc.quoted.toLocaleString()}</td><td></td><td>${money(pc.buckets.reduce((a,b)=>a+b.rate,0)+(u?u.rate:0))}</td>`+
      `<td>${money(pc.buckets.reduce((a,b)=>a+b.proj,0)+(u?u.proj:0))}</td><td>${(pc.buckets.reduce((a,b)=>a+b.zero,0)+(u?u.zero:0)).toLocaleString()||''}</td></tr>`;
  }
  const sd=d.sides;
  if(sd){
    const tg='$'+sd.target.toFixed(2),SS=k=>sd.rows.reduce((a,g)=>a+(g[k]||0),0);
    $('sdt').textContent=tg+'+';$('sd1').textContent='$1.00 - '+tg;
    $('sides').innerHTML=sd.rows.map(g=>`<tr><td>${g.label}</td><td>${g.n.toLocaleString()}</td><td class="up">${g.ok_target||''}</td>`+
      `<td>${g.ok_1||''}</td><td class="dn">${g.short||''}</td><td>${g.n?money(g.rate):''}</td><td>${g.n?money(g.proj):''}</td></tr>`).join('')+
      `<tr><td class="mut">total</td><td>${SS('n').toLocaleString()}</td><td class="up">${SS('ok_target')}</td><td>${SS('ok_1')}</td>`+
      `<td class="dn">${SS('short')}</td><td>${money(SS('rate'))}</td><td>${money(SS('proj'))}</td></tr>`;
  }
  const sc=d.scan;
  $('scan').innerHTML=sc?`Overnight scanner (pvd_scan.py, every 15 min): last run ${etS(sc.at)} ET${sc.write?'':' (dry run)'} &middot; ${sc.candidates??0} candidate(s) `+
    `(extended ${sc.extend_candidates??0}, relit ${sc.relit_candidates??0}, new ${sc.new_candidates??0}) &middot; ${sc.past_vote??0} past their vote &middot; `+
    `${sc.scored??0} clear $${(sc.bar||1.3).toFixed(2)} &middot; <b>added ${sc.taken_n??0}</b>${sc.taken_n?` (~${money(sc.taken_usd_day||0)}/day, ${money(sc.taken_collateral||0)} at risk if filled)`:''}`+
    `${sc.over_budget?` &middot; ${sc.over_budget} over the ${money(sc.budget)} budget`:''} &middot; ${sc.secs}s`
    :'Overnight scanner: no run yet';
  const gs=d.groups;
  $('grpbox').style.display=gs?'':'none';
  if(gs){
    $('grpsub').textContent=`(today since ${etS(t.day_at*1000)} ET, the rest since go-live; est rewards are modelled, trading is at the last trade; Cash held = every open position at cost)`+((d.left_out||[]).length?` Not on this page, no group yet: ${d.left_out.join(', ')}`:'');
    const G=k=>gs.reduce((a,g)=>a+(g[k]||0),0);
    const tr=(g,n)=>`<tr><td>${n}</td><td>${g.quoted.toLocaleString()} / ${g.listed.toLocaleString()}</td><td class="${cls(g.day_net)}"><b>${money(g.day_net)}</b></td><td class="${cls(g.day_trade)}">${money(g.day_trade)}</td><td>${money(g.day_est)}</td>`+
      `<td style="color:var(--est)">${money(g.est)}</td><td class="${cls(g.trade)}">${money(g.trade)}</td><td class="${cls(g.net)}"><b>${money(g.net)}</b></td><td>${money(g.rate)}</td><td>${money(g.held)}</td><td>${g.fills.toLocaleString()}</td></tr>`;
    $('grp').innerHTML=gs.map(g=>tr(g,g.group)).join('')+
      tr(Object.fromEntries(['quoted','listed','day_net','day_trade','day_est','est','trade','net','rate','held','fills'].map(k=>[k,G(k)])),'<span class="mut">total</span>');
  }
  $('tiles').innerHTML=[
    ['big','Net (est rewards + trading)',`<span class="${cls(t.net)}">${money(t.net)}</span>`,''],
    ...(t.day_net!=null?[['big','Today',`<span class="${cls(t.day_net)}">${money(t.day_net)}</span>`,`since ${etS(t.day_at*1000)} ET: trading ${money(t.day_trade)}, est rewards ${money(t.day_est)}`]]:[]),
    ['big','Est rewards so far',`<span style="color:var(--est)">${money(t.est)}</span>`,`projected ${money(t.proj_est)} by the end at today's rate`],
    ['big','Trading P&L',`<span class="${cls(t.trade)}">${money(t.trade)}</span>`,`realized ${money(t.real)} (a settled market at what it paid) &middot; open ${money(t.open)} at the last trade`+
      (t.carried_n?` &middot; not in it: ${Math.round(t.carried_ct).toLocaleString()} contracts in ${t.carried_n} market${t.carried_n===1?'':'s'} bought before go-live, ${money(t.carried_cost||0)} at cost`:'')+
      (t.carried_closed?` &middot; not in it: ${Math.round(t.carried_closed).toLocaleString()} contracts from before go-live closed since, ${money(t.carried_real||0)} vs their cost`:'')],
    ['','Est reward rate now',money(t.rate)+'/day',`raw model; Kalshi has paid ~1.15x`],
    ['','Markets quoting',`${t.quoted} / ${t.listed}`,`${t.two_sided} with both book sides qualifying &middot; ${t.rest_ct.toLocaleString()} contracts resting${t.ended?` &middot; ${t.ended} past their stop`:''}`],
    ['','This period vs $1',`<span class="up">${t.period_ok}</span> / <span class="dn">${t.period_short}</span>`,`active markets projected over / under $1 by their stop${t.period_short_unwind?` &middot; ${t.period_short_unwind} of the under are unwinding a position`:''}`],
    ['','Fills since go-live',`${t.fills}`,`${Math.round(t.fill_ct).toLocaleString()} contracts &middot; open cost ${money(t.cost)}`],
    ['big','Cash held in positions',money(t.cost),`this page's fills since go-live, at cost${t.carried_cost?` (and ${money(t.carried_cost)} in positions bought before go-live)`:''} &middot; free cash ${t.cash0!=null?money(t.cash0):'-'} (shard 0)${t.cash_all!=null?` / ${money(t.cash_all)} all shards`:''}`],
    ['','If every resting order filled',money(t.rest_coll||0),`what this page's resting orders would tie up (Kalshi reserves nothing for them until a fill)`]
  ].map(([c,k,v,s])=>`<div class="tile ${c}"><span class="mut">${k}</span><b>${v}</b><small>${s}</small></div>`).join('');
  const L=d.latest;
  if(L){
    $('lhead').style.display='';$('thead').style.display='';
    const LP=L.period_groups||L.periods||[[L.period,L.n]];
    $('lhead').innerHTML=`Latest relight <span class="mut" style="font-weight:400;font-size:12px">(the ${L.n.toLocaleString()} markets on `+
      (LP.length>1?`the ${LP.length} program periods running now: `+LP.map(([p,n])=>`${n.toLocaleString()} from ${etS(p)} ET`).join(', ')
                  :`the program period from ${etS(LP[0][0])} ET`)+`: rewards banked this period, this period's fills only)</span>`;
    $('ltiles').innerHTML=[
      ['big','Net this period',`<span class="${cls(L.net)}">${money(L.net)}</span>`,'est rewards this period + trading on the positions this period\'s fills opened'],
      ['big','Est rewards this period',`<span style="color:var(--est)">${money(L.est)}</span>`,`projected ${money(L.proj_est)} by the stop at today's rate`],
      ['big','Trading P&L',`<span class="${cls(L.trade)}">${money(L.trade)}</span>`,`realized ${money(L.real)} (a settled market at what it paid) &middot; open ${money(L.open)} at the last trade`+
        (L.carried_ct?` &middot; not in it: ${Math.round(L.carried_ct).toLocaleString()} contracts carried in from an earlier period and closed in this one, ${money(L.carried_real||0)} vs their cost (Whole wave)`:'')],
      ['','Est reward rate now',money(L.rate)+'/day',`raw model; Kalshi has paid ~1.15x`],
      ['','Markets quoting',`${L.quoted} / ${L.listed}`,`we quote both sides on ${L.both??'-'}, one side on ${L.one??'-'}${L.unwind_n!=null?`, only a closing order on ${L.unwind_rest}`:''} &middot; ${L.rest_ct.toLocaleString()} contracts resting`],
      ['',`Pacing vs $${L.target.toFixed(2)}`,`<span class="up">${L.ok_target}</span> / ${L.listed}`,`active markets projected $${L.target.toFixed(2)}+ by their stop &middot; $1+: ${L.ok_1} &middot; under $1: <span class="dn">${L.short_1}</span>`+
        (L.short_1_unwind!=null?` (<b>${L.short_1-L.short_1_unwind}</b> quoting to earn, ${L.short_1_unwind} unwinding)`:'')],
      ...(L.unwind_n!=null?[['','Unwinding',`<span style="color:var(--trade)">${L.unwind_n}</span>`,`markets holding a position from our fills, only the closing order resting (${L.unwind_rest} resting it) &middot; ${Math.round(L.unwind_ct).toLocaleString()} contracts, ${money(L.unwind_cost)} at cost &middot; not sized up${L.hold_quote_n?` &middot; ${L.hold_quote_n} more hold one and still quote both sides`:''}`]]:[]),
      ['','Fills this period',`${L.fills}`,`${Math.round(L.fill_ct).toLocaleString()} contracts`+
        (L.close_ct?`, ${Math.round(L.close_ct).toLocaleString()} of them closing a position (${L.close_fills} fill${L.close_fills===1?'':'s'})`:'')+` &middot; open cost ${money(L.cost)}`],
      ['big','Cash held in positions',money(L.cost),`what this period's fills opened, at cost (a position carried in is under Whole wave)`],
      ['','If every resting order filled',money(L.rest_coll||0),`what these markets' resting orders would tie up (Kalshi reserves nothing until a fill)`]
    ].map(([c,k,v,s])=>`<div class="tile ${c}"><span class="mut">${k}</span><b>${v}</b><small>${s}</small></div>`).join('');
  }
  $('kinds').innerHTML=(d.by_kind||[]).map(k=>`<tr><td><span class="tag ${k.kind}">${k.kind} books</span></td><td>${k.n}</td><td>${k.quoted}</td>
    <td style="color:var(--est)">${money(k.est)}</td><td class="${cls(k.trade)}"><b>${money(k.trade)}</b></td><td class="mut">${money(k.real)} / ${money(k.open)}</td>
    <td class="${cls(k.net)}"><b>${money(k.net)}</b></td><td>${money(k.rate)}</td><td>${k.fills}</td><td>${k.pos_mkts}</td></tr>`).join('');
  kchart(d.series);
  $('src').innerHTML=(d.by_src||[]).map(b=>`<tr><td>${b.src}</td><td>${b.n}</td><td>${b.active}</td><td>${b.quoted}</td>
    <td style="color:var(--est)">${money(b.est)}</td><td class="${cls(b.trade)}">${money(b.trade)}</td><td class="${cls(b.net)}"><b>${money(b.net)}</b></td>
    <td>${money(b.rate)}</td><td>${b.fills}</td></tr>`).join('');
  const LPs=new Set(d.latest?(d.latest.periods||[[d.latest.period]]).map(p=>p[0]):[]);
  const inL=r=>LPs.has(r.period),useL=scope==='latest'&&LPs.size>0;
  const RW=useL?d.rows.filter(inL):d.rows,tks=new Set(RW.map(r=>r.ticker));
  $('scopebar').style.display=LPs.size?'':'none';
  if(LPs.size){$('sc_l').textContent=`This relight (${d.rows.filter(inL).length.toLocaleString()} markets)`;
    $('sc_w').textContent=`Whole wave (${d.rows.length.toLocaleString()})`;$('sc_l').className=useL?'on':'';$('sc_w').className=useL?'':'on'}
  const LG=(d.latest&&d.latest.period_groups)||[...LPs].sort().map(p=>[p]);
  const scopeTxt=useL?'this relight: the markets on the program period'+(LG.length>1?'s':'')+' from '+LG.map(g=>etS(g[0])+' ET').join(' and '):'';
  $('sersub').textContent=useL?`(${scopeTxt}; trading and rewards are each market's since go-live)`:'(every period since go-live)';
  $('msub').innerHTML=useL?`<b>${RW.length.toLocaleString()} in this relight</b>`:`<b>whole wave, ${RW.length.toLocaleString()}</b>`;
  $('fsub').textContent=useL?'(this relight\'s markets, from the wave\'s last 40 fills)':'(the wave\'s last 40)';
  $('ser').innerHTML=(useL?serRows(RW):d.by_series).map(b=>`<tr><td>${b.series}</td><td>${b.n}</td><td>${b.quoted}</td>
    <td style="color:var(--est)">${money(b.est)}</td><td class="${cls(b.trade)}">${money(b.trade)}</td><td class="${cls(b.net)}"><b>${money(b.net)}</b></td>
    <td>${money(b.rate)}</td><td>${b.fills}</td></tr>`).join('');
  const rows=[...RW].sort((a,b)=>{const x=a[sortK],y=b[sortK];
    const ax=Array.isArray(x)?x[0]:x,by=Array.isArray(y)?y[0]:y;
    if(ax==null)return 1;if(by==null)return -1;return (ax>by?1:ax<by?-1:0)*sortDir});
  const v=x=>x??'<span class="mut">-</span>';
  $('rows').innerHTML=rows.map(r=>`<tr class="${r.pos?'pos':''} ${(r.rest_ct&&r.active)?'':'off'}"><td title="${r.sub}">${r.ticker}<div class="mut" style="font-size:11px">${r.sub}</div></td>
    <td><span class="tag ${r.kind}">${r.kind}</span></td><td class="mut">${r.src}</td><td class="${r.active?'':'dn'}">${r.active?etS(r.stop):r.stop?'ended '+etS(r.stop):'no program'}</td>
    <td>${r.bsize===r.asize?v(r.bsize):r.bsize+' / '+r.asize}</td>
    <td>${v(r.bid)}</td><td>${v(r.ask)}</td><td>${v(r.last)}</td><td>${v(r.our_bid)}</td><td>${v(r.our_ask)}</td>
    <td class="mut">${r.limits[0]==null&&r.limits[1]==null?'-':`&le;${r.limits[0]} / &ge;${r.limits[1]}`}</td><td class="${cls(r.pos)}">${r.pos||''}</td>
    <td>${r.ustate?`<span class="tag ${r.ustate.startsWith('unwinding')?'unw':'hq'}">${r.ustate}</span>`:''}</td>
    <td class="${cls(r.day_net)}" title="trading ${money(r.day_trade||0)}, est rewards ${money(r.day_est||0)}">${r.day_net?money(r.day_net):''}</td>
    <td class="${cls(r.trade)}">${money(r.trade)}</td><td style="color:var(--est)">${money(r.est)}</td><td class="${cls(r.net)}"><b>${money(r.net)}</b></td>
    <td class="${bar(r.period_est)}">${money(r.period_est)}</td><td class="${r.active?bar(r.proj_period):'mut'}">${money(r.proj_period)}</td>
    <td>${money(r.rate)}</td><td>${(r.share*100).toFixed(1)}%</td><td>${r.n_fills||''}</td></tr>`).join('');
  $('fills').innerHTML=(useL?d.recent.filter(f=>tks.has(f.ticker)):d.recent).map(f=>`<tr><td>${f.at?etS(f.at*1000):f.ts+' UTC'}</td><td>${f.ticker}</td><td class="${f.side==='BUY YES'?'up':'dn'}">${f.side}</td><td>${f.n}</td><td>${f.px}c</td></tr>`).join('')||`<tr><td colspan="5" class="mut">none yet${useL?' in this relight':''}</td></tr>`;
  chart(d.series);
  fillCharts(d.fill_series);
}
function chart(s){
  const svg=$('chart'),W=Math.max(320,Math.round(svg.clientWidth||800)),H=220,L=56,R=70,T=10,B=24;
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  if(!s||!s.length){svg.innerHTML='';return}
  const pts=[[Date.parse(D.go_live)/1000,0,0,0],...s];
  const x0=pts[0][0],x1=Math.max(pts[pts.length-1][0],x0+600);
  let lo=0,hi=0;for(const p of pts)for(const v of p.slice(1)){lo=Math.min(lo,v);hi=Math.max(hi,v)}
  if(hi-lo<1){hi+=0.5;lo-=0.5}
  const X=x=>L+(x-x0)/(x1-x0)*(W-L-R),Y=y=>T+(hi-y)/(hi-lo)*(H-T-B);
  const et=t=>new Date(t*1000).toLocaleTimeString('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'});
  let g='';for(const v of [lo,0,hi])g+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="${v===0?'var(--mut)':'var(--line)'}"/><text x="${L-6}" y="${Y(v)+4}" text-anchor="end" font-size="11" fill="var(--mut)">${money(v)}</text>`;
  for(const t of [x0,(x0+x1)/2,x1])g+=`<text x="${X(t)}" y="${H-6}" text-anchor="middle" font-size="11" fill="var(--mut)">${et(t)}</text>`;
  const ser=[[1,'var(--est)',2],[2,'var(--trade)',2],[3,'var(--fg)',2.5]];
  const ends=[];
  for(const [i,col,w] of ser){
    g+=`<polyline points="${pts.map(p=>X(p[0]).toFixed(1)+','+Y(p[i]).toFixed(1)).join(' ')}" fill="none" stroke="${col}" stroke-width="${w}" vector-effect="non-scaling-stroke"/>`;
    const p=pts[pts.length-1];ends.push([Y(p[i]),col,p[i],X(p[0])])}
  ends.sort((a,b)=>a[0]-b[0]);for(let i=1;i<ends.length;i++)if(ends[i][0]-ends[i-1][0]<13)ends[i][0]=ends[i-1][0]+13;
  for(const [y,col,val,x] of ends)g+=`<text x="${x+6}" y="${y+4}" font-size="12" font-weight="600" fill="${col}">${money(val)}</text>`;
  svg.innerHTML=g;
}
function fillCharts(fs){
  const et=t=>new Date(t*1000).toLocaleTimeString('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'});
  const num=v=>Math.round(v).toLocaleString();
  for(const id of ['fcum','fbar']){const svg=$(id);svg.innerHTML='';}
  if(!fs||!fs.bid||!fs.bid.length)return;
  const n=fs.bid.length,ts=i=>fs.t0+fs.step*(i+1);
  // cumulative lines
  {const svg=$('fcum'),W=Math.max(320,Math.round(svg.clientWidth||800)),H=180,L=56,R=70,T=10,B=24;svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
   let cb=0,ca=0;const pts=[[fs.t0,0,0,0]];
   for(let i=0;i<n;i++){cb+=fs.bid[i];ca+=fs.ask[i];pts.push([ts(i),cb+ca,cb,ca])}
   const x0=fs.t0,x1=Math.max(pts[pts.length-1][0],x0+600),hi=Math.max(1,...pts.map(p=>p[1]));
   const X=x=>L+(x-x0)/(x1-x0)*(W-L-R),Y=y=>T+(hi-y)/hi*(H-T-B);
   let g='';for(const y of [0,hi/2,hi])g+=`<line x1="${L}" x2="${W-R}" y1="${Y(y)}" y2="${Y(y)}" stroke="var(--line)"/><text x="${L-6}" y="${Y(y)+4}" text-anchor="end" font-size="11" fill="var(--mut)">${num(y)}</text>`;
   for(const t of [x0,(x0+x1)/2,x1])g+=`<text x="${X(t)}" y="${H-6}" text-anchor="middle" font-size="11" fill="var(--mut)">${et(t)}</text>`;
   const ends=[];
   for(const [i,col,w] of [[1,'var(--fg)',2.5],[2,'var(--up)',1.8],[3,'var(--dn)',1.8]]){
     g+=`<polyline points="${pts.map(p=>X(p[0]).toFixed(1)+','+Y(p[i]).toFixed(1)).join(' ')}" fill="none" stroke="${col}" stroke-width="${w}" vector-effect="non-scaling-stroke"/>`;
     const p=pts[pts.length-1];ends.push([Y(p[i]),col,p[i],X(p[0])])}
   ends.sort((a,b)=>a[0]-b[0]);for(let i=1;i<ends.length;i++)if(ends[i][0]-ends[i-1][0]<13)ends[i][0]=ends[i-1][0]+13;
   for(const [y,col,v,x] of ends)g+=`<text x="${x+6}" y="${y+4}" font-size="12" font-weight="600" fill="${col}">${num(v)}</text>`;
   svg.innerHTML=g;}
  // per-5-min bars, bought above the axis, sold below
  {const svg=$('fbar'),W=Math.max(320,Math.round(svg.clientWidth||800)),H=160,L=56,R=12,T=8,B=22;svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
   const mb=Math.max(1,...fs.bid),ma=Math.max(1,...fs.ask),mid=T+(H-T-B)*mb/(mb+ma);
   const pw=(W-L-R)/n,bw=Math.max(1,pw*0.8),sc=(H-T-B)/(mb+ma);
   let g=`<line x1="${L}" x2="${W-R}" y1="${mid}" y2="${mid}" stroke="var(--mut)"/>`+
     `<text x="${L-6}" y="${T+8}" text-anchor="end" font-size="11" fill="var(--mut)">${num(mb)}</text>`+
     `<text x="${L-6}" y="${H-B}" text-anchor="end" font-size="11" fill="var(--mut)">${num(ma)}</text>`;
   for(let i=0;i<n;i++){const x=L+pw*i+(pw-bw)/2,lab=`${et(ts(i)-fs.step)}-${et(ts(i))}`;
     if(fs.bid[i])g+=`<rect x="${x.toFixed(1)}" y="${(mid-fs.bid[i]*sc).toFixed(1)}" width="${bw.toFixed(1)}" height="${(fs.bid[i]*sc).toFixed(1)}" fill="var(--up)"><title>${lab}: bought ${num(fs.bid[i])}</title></rect>`;
     if(fs.ask[i])g+=`<rect x="${x.toFixed(1)}" y="${mid.toFixed(1)}" width="${bw.toFixed(1)}" height="${(fs.ask[i]*sc).toFixed(1)}" fill="var(--dn)"><title>${lab}: sold ${num(fs.ask[i])}</title></rect>`}
   for(const i of [0,Math.floor((n-1)/2),n-1])g+=`<text x="${L+pw*i+pw/2}" y="${H-6}" text-anchor="middle" font-size="11" fill="var(--mut)">${et(ts(i))}</text>`;
   svg.innerHTML=g;}
}
function kchart(s){
  const svg=$('kchart'),W=Math.max(320,Math.round(svg.clientWidth||800)),H=180,L=56,R=70,T=10,B=24;
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  const pts=(s||[]).filter(p=>p.length>=8);if(!pts.length){svg.innerHTML='<text x="10" y="20" font-size="12" fill="var(--mut)">split starts at the next 5-min read</text>';return}
  const v=p=>[p[4]+p[5],p[5],p[6]+p[7],p[7]];
  const x0=pts[0][0],x1=Math.max(pts[pts.length-1][0],x0+600);
  let lo=0,hi=0;for(const p of pts)for(const y of v(p)){lo=Math.min(lo,y);hi=Math.max(hi,y)}
  if(hi-lo<1){hi+=0.5;lo-=0.5}
  const X=x=>L+(x-x0)/(x1-x0)*(W-L-R),Y=y=>T+(hi-y)/(hi-lo)*(H-T-B);
  const et=t=>new Date(t*1000).toLocaleTimeString('en-US',{timeZone:'America/New_York',hour:'numeric',minute:'2-digit'});
  let g='';for(const y of [lo,0,hi])g+=`<line x1="${L}" x2="${W-R}" y1="${Y(y)}" y2="${Y(y)}" stroke="${y===0?'var(--mut)':'var(--line)'}"/><text x="${L-6}" y="${Y(y)+4}" text-anchor="end" font-size="11" fill="var(--mut)">${money(y)}</text>`;
  for(const t of [x0,(x0+x1)/2,x1])g+=`<text x="${X(t)}" y="${H-6}" text-anchor="middle" font-size="11" fill="var(--mut)">${et(t)}</text>`;
  const ends=[];
  for(const [i,col,dash] of [[0,'var(--dead)',''],[1,'var(--dead)','4 3'],[2,'var(--live)',''],[3,'var(--live)','4 3']]){
    g+=`<polyline points="${pts.map(p=>X(p[0]).toFixed(1)+','+Y(v(p)[i]).toFixed(1)).join(' ')}" fill="none" stroke="${col}" stroke-width="${dash?1.5:2.5}" stroke-dasharray="${dash}" vector-effect="non-scaling-stroke"/>`;
    if(!dash){const p=pts[pts.length-1];ends.push([Y(v(p)[i]),col,v(p)[i],X(p[0])])}}
  ends.sort((a,b)=>a[0]-b[0]);for(let i=1;i<ends.length;i++)if(ends[i][0]-ends[i-1][0]<13)ends[i][0]=ends[i-1][0]+13;
  for(const [y,col,val,x] of ends)g+=`<text x="${x+6}" y="${y+4}" font-size="12" font-weight="600" fill="${col}">${money(val)}</text>`;
  svg.innerHTML=g;
}
tick();setInterval(tick,30000);addEventListener('resize',()=>{if(D){chart(D.series);kchart(D.series);fillCharts(D.fill_series)}});
</script></body></html>"""


def page_html() -> str:
    """PAGE, named for what a combined page shows."""
    if not COMBINED:
        return PAGE
    return (PAGE.replace("<title>Dead Books Live</title>", "<title>Presidential Markets</title>")
            .replace("<h1>Post-vote dead books</h1>", "<h1>Presidential markets</h1>")
            .replace("Whole wave", "All presidential").replace("whole wave", "all presidential")
            .replace("the wave's last 40", "the last 40").replace("the wave\\'s last 40", "the last 40"))


# PHONE ACCESS (Jack 2026-11-07: "Allow for accessing dashboard on mobile"): with
# PVD_WATCH_HOST=0.0.0.0 the page is served on the home network too. A request from
# another device must carry PVD_WATCH_TOKEN once (?k=<token>); a cookie keeps it.
# This PC (loopback: the tune's /data reads, the browser here) needs no key. No token
# = loopback only, whatever the host says.
TOKEN = os.environ.get("PVD_WATCH_TOKEN", "").strip()


class Handler(__import__("http.server").server.BaseHTTPRequestHandler):
    def _auth(self):
        """(allowed, set_cookie)"""
        import hmac
        from urllib.parse import parse_qs, urlparse
        if self.client_address[0] in ("127.0.0.1", "::1") or not TOKEN:
            return True, False
        k = (parse_qs(urlparse(self.path).query).get("k") or [""])[0]
        if k and hmac.compare_digest(k, TOKEN):
            return True, True
        ck = {}
        for part in (self.headers.get("Cookie") or "").split(";"):
            if "=" in part:
                n, v = part.split("=", 1)
                ck[n.strip()] = v.strip()
        return hmac.compare_digest(ck.get("pvdk", ""), TOKEN), False

    def do_GET(self):  # noqa: N802
        ok, set_ck = self._auth()
        if not ok:
            self.send_response(403)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"open the link with ?k=<key> once (see the market-wave notes)")
            return
        if self.path.startswith("/data"):
            with _lock:
                body = json.dumps({"data": _state["data"], "err": _state["err"],
                                   "next": _state["next"]}).encode()
            ctype = "application/json"
        else:
            body, ctype = page_html().encode(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        if set_ck:
            self.send_header("Set-Cookie", f"pvdk={TOKEN}; Max-Age=31536000; Path=/; SameSite=Strict; HttpOnly")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main() -> None:
    from http.server import ThreadingHTTPServer
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8771)
    ap.add_argument("--host", default=os.environ.get("PVD_WATCH_HOST", "127.0.0.1"))
    a = ap.parse_args()
    if a.host not in ("127.0.0.1", "localhost") and not TOKEN:
        print("imm_pvd_watch: no PVD_WATCH_TOKEN -- serving this PC only", flush=True)
        a.host = "127.0.0.1"
    # no SO_REUSEADDR: on Windows it lets a second server bind a port another
    # page already serves (8765/8766 run the ENS page), and the browser then
    # reaches the wrong one -- fail loudly instead
    ThreadingHTTPServer.allow_reuse_address = False
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    threading.Thread(target=poller, daemon=True).start()
    print(f"imm_pvd_watch: http://127.0.0.1:{a.port}/" + (" (and the home network, key required)"
                                                          if a.host not in ("127.0.0.1", "localhost") else ""),
          flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
