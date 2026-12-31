#!/usr/bin/env python3
"""CHEAP-SIDE BOOK scanner + list writer (Jack 2026-11-08: "scan incentive
rewards markets, with far out settle dates (6M+) where i can place 1-2c quotes
with little fill risk but can earn $$", "Build it", then on the scan: "Truly
far: Dem Senate seats 2029, 51st state, Supreme Court makeup 2029, French
presidency 2027 ^these all fit. the others dont. i want truly far, 6M+").

For every market of the named series with an active LIQUIDITY program and a
horizon (the earlier of Kalshi's expected_expiration_time and close_time) at
least --min-days out, it reads the book (the bot's own resting orders netted
out) and scores a 1c and a 2c rung on each side -- a YES bid, and a NO bid (a
YES ask at 98-99c) -- at sizes up to --max-usd of risk, with the bot's own
cheap_side_quote (whole-cent walk, never crossing, the opposite side reaching
target alone); on a market priced in tenths of a cent, also each 0.1-0.9c
rung from $10 up (SUB-PENNY RUNGS, Jack 2026-11-10: "it's ok to go lower to
0.1% to catch markets like KXFRENCHPRES-27"; the exact book, one tick =
0.1c). Per market it takes the best $/day, then the smallest risk
earning 75% of it (PICK_FRAC; 95% before Jack 2026-11-10: "dont quote the full
$100 if you can earn 75% of the share of earnings with less dollars at
stake"), and keeps it when the rung projects at least --bar over the
rest of the program period. A market the bot already earns more on under its
family rules is left to them (--include-quoted lists it anyway).

Kalshi's dates are NOT when the answer lands (Grammy nominations read 358 days
out, announced 11/16): --series is the hand-picked truly-far set, and the
horizon check is only a backstop.

    python cheap_scan.py --series KXDSENATESEATS,KXSTATE51,KXSCOTUSPOWER,KXFRENCHPRES
    python cheap_scan.py --series ... --max-usd 200 --report out.json
    python cheap_scan.py --series ... --write     # writes run-logs/incentive-mm/cheap_side_books.json

--write replaces the named series' entries (others in the file stay); the
bot hot-loads the file at its next universe refresh (10 min). Each entry stops
at its program's end; a later program needs a re-run -- the hourly Windows
task "KL cheap-scan" (run_cheap_scan_hidden.vbs; Jack 2026-11-08: "ship and
list at $50, give daily email report on performance. add a schedule") does
that. A scheduled re-run never drops a market it could not read (a failed
/markets batch or book keeps the entry), and a market already listed for its
current program period keeps its entry to the period's end while its rung
still pays, whatever it projects for the hours left (the $1 counts the whole
period). THE $1 FLOOR (FLOOR_MODE, Jack 2026-11-09) then checks each of those:
banked so far + the rung over the hours left under --floor-aim ($1.20) grows
the rung toward --floor-max-usd ($200); if even that can't reach --floor ($1),
the market comes off the list. Log: run-logs/cheap-scan/scan.log.

NEW SERIES FOR JACK TO APPROVE (Jack 2026-11-08: "Should the daily email flag
new far-dated program series for you to approve?" -> "Add it"):

    python cheap_scan.py --discover               # before the 08:30 email
    python cheap_scan.py --approve KXFOO [--write]  # quote it (--write: list now)
    python cheap_scan.py --approve KXFOO --cap-usd 630  # ... at most $630 if every rung fills
    python cheap_scan.py --approve KXFOO --market-usd 200  # ... up to $200 a market, from its next program
    python cheap_scan.py --reject KXFOO --why "answer lands in March"

--discover scores every liquidity-program market OUTSIDE the list's series
(the --series prefixes plus the approved series) the same way -- 6M+ by
Kalshi's dates, a 1-2c rung that projects --bar at --max-usd a market, no
orders of yours there, the bot not earning more -- and writes the series with
at least one such market to run-logs/cheap-scan/discover.json; the daily email
(send_cheap_report.py) shows them, NEW the first day a series pays. It never
lists anything: whether the answer is really 6M+ away is Jack's call.
Every far book it reads is kept there too, "scored" (review R-261230-12), with
its outcome and numbers: until 12/31 it read 193 and named the 9 that paid.
--approve puts a series in scope for the hourly scan (exact series ticker).
--cap-usd goes with it (Jack 2026-12-23, KXFRPRES1RDEPT1ST: approved at $630 if
every rung fills, and a day later the same scan read $1,443): the scan lists the
series' rungs up to that total, the ones listed this period first, then the most
modelled reward per $ at risk. A listed rung grows only into the room left (Jack
2026-12-31, KXVOTEGREECE: a top-up past the cap took the market off the list).
Approve again without it to lift the cap.
--market-usd goes with it too (Jack 2026-12-26, KXCPI and KXRONI at $200 a
market, "starting with their next reward programs"): a program that starts after
the approval lists each market's best-paying rung up to that, in place of
--max-usd and its 75% pick; the one already running keeps its size. Approve
again without it to go back;
--reject keeps it out of the email (and off the list, if it was on it). The
decisions live in run-logs/cheap-scan/series.json; REJECTED_1108 holds the
11/08 review's far-dated payers that are not truly far.
Before the email, a headless Claude calls each flagged series' timing from
its titles and rules (TIMING_PROMPT; "can you not distinguish what can be
settled instantly vs cannot be?"): scheduled / slow are shown for approval,
sudden / soon are left out on one line; IMM_CHEAP_TIMING=off skips it.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imm_launcher_env                          # noqa: E402
imm_launcher_env.apply_launcher_keys()           # the bot's reward-estimate switch: one off switch for both
import incentive_mm as imm                      # noqa: E402  (reads only, but --write)
import kalshi_reads                              # noqa: E402
import payout_floor                              # noqa: E402  (Kalshi's $0.01 minimum: day_rate)
import send_imm_new_programs as snp             # noqa: E402

SIZES = (1000, 1500, 2000, 2500, 3000, 4000, 5000, 7500, 10000, 15000, 20000)
# SUB-PENNY RUNGS (Jack 2026-11-10: "it's ok to go lower to 0.1% to catch
# markets like KXFRENCHPRES-27"): on a market priced in tenths of a cent, the
# rung may also sit at 0.1-0.9c (incentive_mm CHEAP_PX_MIN; the bot's own
# cheap_side_quote prices and scores it), sized in dollars: these at each price.
# 11/10 02:50Z: ~20 of KXFRENCHPRES-27's 30 markets ($14.29/day pools) had YES
# at 0.1-0.9c, where a 1c bid would cross; 15 of them thin enough to model
# ~$87/day at $100 a market.
SUB_USD = (10, 15, 20, 25, 30, 40, 50, 75, 100, 150, 200)
SUB_PX = tuple(k / 10.0 for k in range(1, 10))
# THE $1 FLOOR (Jack 2026-11-09: "Build it", on "a $1 rule in the hourly scan.
# When a listed market projects under about $1.20 for its period, it would raise
# that market's rung toward $200. When even $200 can't reach $1, it would take
# the market off the list"). Kalshi pays a market only once it banks $1 in its
# program period, and the 1c piles grow after a listing (11/09: the Senate
# rungs' share fell from ~11% at 03:10Z to 2-3.5% by 13:50Z, most of them
# projecting $0.8-1.3 for a period ending 11/11; KXPRIMEENGCONSUMPTION ~$0.55).
# Each hourly run checks every market listed for its CURRENT period: the bot's
# own accrual so far (period_banked, from imm_state.json) plus the rung's $/day
# over the hours left. Under --floor-aim, the rung grows to the smallest one up
# to --floor-max-usd that projects the aim (else the most it can); if even that
# projects under --floor, the market comes off the list (a held position
# rides). The rung steps back down as the banked $ grows. IMM_CHEAP_FLOOR=off
# turns the rule off. The bot admits $200 at 1c (incentive_mm CHEAP_MAX_SIZE).
FLOOR_MODE = os.environ.get("IMM_CHEAP_FLOOR", "on").strip().lower()       # on | off
# ONCE KALSHI'S $0.01 MINIMUM COVERS A PERIOD (payout_floor.py's switch, dormant until its date
# is set; Jack 2026-12-30: "Yes", to the cheap-book rules on a per-day rate): a period pays
# whatever it earns, so nothing there is sized up to reach a dollar. A rung lists, and stays
# listed, on day_rate's $ a day of modelled reward ($0.20: the entry bar Jack set on 12/10, where
# fills stop costing more than the reward), not --bar over the period, and THE $1 FLOOR's top-up
# and its "even $200 cannot reach $1" exit do not run. A listed rung leaves under EXIT_FRAC of
# the rate ($0.18 a day: the same $1.00 against $1.10 margin as today's floor against its bar,
# so a rung at the rate does not list and leave hour by hour). `payout_floor.py set
# --no-cheap-rules` keeps today's rules.
EXIT_FRAC = 1.00 / 1.10
OUT_DIR = os.path.join(HERE, "run-logs", "cheap-scan")
LOCK = os.path.join(OUT_DIR, "scan.lock")
SERIES_FILE = os.path.join(OUT_DIR, "series.json")
DISCOVER_OUT = os.path.join(OUT_DIR, "discover.json")
DISCOVER_LOCK = os.path.join(OUT_DIR, "discover.lock")
# the truly-far set (run_cheap_scan_hidden.vbs passes the same list)
TRULY_FAR = ("KXDSENATESEATS,KXSTATE51,KXSCOTUSPOWER,KXFRENCHPRES,POPVOTEMOV,KXSENATESEATSD,"
             "ECMOV,KXMOONMAN,KXPRIMEENGCONSUMPTION")
NEW_HOURS = 26.0                 # a series first seen paying this recently is NEW in the email
MAX_DISCOVER_BOOKS = 1500        # the most books one --discover reads (the biggest pools first)
NEAR_BEST = 0.10                 # --discover reads a book only when a side's best is within 10c of 0
# The 11/08 review's far-dated series that pay a 1-2c rung but are NOT truly
# far (Jack 2026-11-08: "Truly far: Dem Senate seats 2029, 51st state, Supreme
# Court makeup 2029, French presidency 2027 ^these all fit. the others dont"):
# Kalshi dates them 6M+ out, the answer lands sooner. --discover leaves them
# out of the email; a trailing * covers the family; --approve overrides one.
REJECTED_1108 = {
    "KXGRAMMYNOM*": "Grammy nominations, announced 11/16 (Kalshi: 358 days out)",
    "KXBOND": "next James Bond: casting news can land any day",
    "KXLAMAYORMOV": "LA mayor margin: decided by the 11/03 vote",
    "KXNEXTSPEAKER": "next Speaker: the vote is Jan 3",
    "KXANTHROPICLEADLEFT": "Anthropic IPO underwriter: news can land any day",
    "KXJOINCLUB": "Haaland's next club: transfer news every window",
    "KXMUSICREPORT": "Luminate year-end report: the year's data is mostly in",
    "KXBOZPERMITS": "Bozeman permits: monthly data",
    "KXUCLLEADER": "Champions League leaders: weekly information (borderline)",
    "KXMILEAD": "left out 11/08",
    # the first --discover flag, 11/08 21:05Z (Jack: "KXPNP is not truly far out because it
    # can be settled tomororw"): truly far = the answer cannot land before 6M out
    "KXPNP": "P vs NP before 2028: a proof would settle it the day it lands",
}
# TIMING CHECK (Jack 2026-11-08: "can you not distinguish what can be settled
# instantly vs cannot be?", then "Build it"). Kalshi's data cannot: its
# can_close_early flag is True on every series, the truly-far ones included,
# and its early-close wording is mostly generic. --discover asks a headless
# Claude (the family watch's research setup: its token, no tools) how each
# flagged series' answer gets decided -- scheduled 6M+ out / slow (months of
# public steps first) pass; sudden (any day, no warning) / soon (a dated event
# inside 6 months) are left out of the approval list, named on one line so
# Jack can overrule. A failed check leaves the series in, marked unchecked.
TIMING_MODE = os.environ.get("IMM_CHEAP_TIMING", "on").strip().lower()      # on | off
TIMING_MODEL = os.environ.get("IMM_CHEAP_TIMING_MODEL", "sonnet")
TIMING_TIMEOUT_SECS = 300
TIMING_BUDGET_USD = 1.0
TIMING_CACHE_DAYS = 30.0         # a series' call is re-asked after this
TIMING_MAX_SERIES = 25           # the most series one run asks about (the biggest $/day first)
TIMING_LABELS = ("scheduled", "slow", "sudden", "soon")
TIMING_PASS = ("scheduled", "slow")
TIMING_PROMPT = """You classify Kalshi prediction-market series for a market maker that rests tiny 1-2c bids \
for months to earn liquidity rewards. It must quote ONLY series whose answer CANNOT land before {cutoff} \
(6 months from today, {today}). Kalshi's dates do not tell: a market "closes early if the event occurs" on \
almost every series. Decide from the titles and rules how each series' outcome gets decided:

scheduled - fixed by a dated event or date after {cutoff}: an election or vote on a known date, a term end, \
a count or a data release for a period ending after {cutoff}. Nothing before then can settle it.
slow - it settles early only through something that cannot happen without months of public steps first \
(a US state admitted by Congress, a crewed Moon landing).
sudden - it can settle, or its answer become known, within days and without warning: a proof or discovery, \
an announcement, a casting, a signing or transfer, an appointment, a death or resignation, an IPO filing, a \
product launch, a court ruling, a single report.
soon - fixed by a dated event or release before {cutoff}, whatever Kalshi's dates say.

When unsure between slow and sudden, answer sudden. The desk's own calls: KXPNP "P vs NP resolved before \
2028" = sudden (a proof can be published any day); KXFRENCHPRES "2027 French presidential election" = \
scheduled; KXSTATE51 "a 51st US state before Jan 20, 2029" = slow; KXGRAMMYNOM "Grammy nominees" = soon \
(announced 11/16); KXBOND "the next James Bond" = sudden; KXJOINCLUB "Haaland's next club" = sudden.

Reply with ONLY a JSON object mapping each series ticker to {{"timing": "scheduled" | "slow" | "sudden" | \
"soon", "why": "<at most 15 words>"}}.

Series (JSON):
{series}
"""


def log(msg: str) -> None:
    line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} {msg}"
    print(line, flush=True)
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(os.path.join(OUT_DIR, "scan.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def ts(s) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def zs(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def series_of(t: str) -> str:
    return str(t).split("-")[0]


def pat_match(series: str, pats):
    """The first pattern in `pats` naming `series`: an exact series ticker, or a
    family ending in * (KXGRAMMYNOM* covers KXGRAMMYNOMAOTY)."""
    for p in pats:
        if (p.endswith("*") and series.startswith(p[:-1])) or series == p:
            return p
    return None


def load_series_state(strict: bool = False):
    """(state, ok): run-logs/cheap-scan/series.json -- {"approved": {series:
    {at, note[, cap_usd][, market_usd, market_from]}}, "rejected": {series: {at, why}}, "seen": {series: {first_seen,
    last_seen, ...}}}. A missing file is an empty state (ok). An unreadable one
    raises when strict, else reads as empty with ok False (nothing may be
    saved over it)."""
    ok = True
    try:
        with open(SERIES_FILE, encoding="utf-8") as fh:
            st = json.load(fh) or {}
        if not isinstance(st, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        st = {}
    except (OSError, ValueError) as e:
        if strict:
            raise
        log(f"! {SERIES_FILE} unreadable ({e!r}): no approved series this run, nothing saved over it")
        st, ok = {}, False
    for k in ("approved", "rejected", "seen"):
        if not isinstance(st.get(k), dict):
            st[k] = {}
    return st, ok


def save_series_state(st) -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    tmp = SERIES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, sort_keys=True)
    os.replace(tmp, SERIES_FILE)


def scope(series_arg: str, st):
    """(prefixes, approved, keep): the hourly scan's markets -- a series an
    approval names exactly, else one a --series prefix starts, unless Jack
    rejected that series."""
    prefixes = tuple(s.strip() for s in (series_arg or "").split(",") if s.strip())
    approved = set(st.get("approved") or {})
    rejected = tuple(st.get("rejected") or {})

    def keep(t: str) -> bool:
        s = series_of(t)
        if s in approved:
            return True
        return s.startswith(prefixes) and not pat_match(s, rejected)
    return prefixes, approved, keep


def rd(path, params=None):
    for i in range(3):
        try:
            return kalshi_reads.read(path, params or {})
        except Exception as ex:  # noqa: BLE001
            err = ex
            time.sleep(2 + 2 * i)
    print(f"! read failed {path}: {err}", file=sys.stderr)
    return None


def programs(client, keep, now):
    """{market: {pd, start, end, target, df}} for the active liquidity programs
    on the markets `keep(ticker)` accepts."""
    per = {}
    for p in snp.fetch_programs_raw(client):
        t = p.get("market_ticker") or ""
        if p.get("incentive_type") != "liquidity" or not p.get("end_date") or not p.get("start_date"):
            continue
        if ts(p["end_date"]) <= now or not keep(t):
            continue
        per.setdefault(t, []).append(p)
    out = {}
    for t, ps in per.items():
        end = max(ts(p["end_date"]) for p in ps)
        cur = [p for p in ps if ts(p["end_date"]) == end]
        st = min(ts(p["start_date"]) for p in cur)
        days = max((end - st).total_seconds() / 86400, 1 / 24)
        out[t] = {"pd": sum(float(p.get("period_reward") or 0) / 10000 for p in cur) / days,
                  "start": st, "end": end, "target": float(cur[0].get("target_size_fp") or 1000),
                  "df": (cur[0].get("discount_factor_bps") or 5000) / 10000}
    return out


def own_orders(client):
    """The bot's resting orders per market (book cents, exact cents), and the
    markets where the account rests orders the bot did not place (Jack's own:
    the bot stands off a market with one -- its manual standoff -- so a rung
    listed there would never rest)."""
    own, exact, foreign, cursor = {}, {}, set(), None
    for _ in range(60):
        q = {"status": "resting", "limit": 1000}
        if cursor:
            q["cursor"] = cursor
        r = client.get("/portfolio/orders", params=q) or {}
        for o in r.get("orders") or []:
            if not str(o.get("client_order_id", "")).startswith(imm.CLIENT_ORDER_PREFIX + "-"):
                if o.get("ticker"):
                    foreign.add(o["ticker"])
                continue
            bp = imm.order_yes_book_cents(o)
            if bp:
                own.setdefault(o["ticker"], []).append((bp[0], bp[1], imm.order_remaining(o)))
                ox = imm.order_yes_exact_cents(o)
                exact.setdefault(o["ticker"], []).append(
                    (bp[0], float(ox if ox is not None else bp[1]), imm.order_remaining(o)))
        cursor = r.get("cursor")
        if not cursor or not r.get("orders"):
            break
    return own, exact, foreign


def sub_penny(ye, ne, step=None) -> bool:
    """A market priced finer than a cent: its price step (dollars) when
    known, else a book showing a fractional-cent level."""
    if step is not None:
        return step < 0.01 - 1e-12
    return any(abs(float(p) - round(float(p))) > 1e-6
               for p, q in list(ye) + list(ne) if float(q) > 0)


def rung_prices(ye, ne, step=None):
    """(px, sizes) to try: 1c and 2c at SIZES, and on a sub-penny market each
    0.1c price from the bot's CHEAP_PX_MIN to 0.9c at SUB_USD."""
    out = [(1, SIZES), (2, SIZES)]
    if imm.CHEAP_PX_MIN < 1.0 - 1e-9 and sub_penny(ye, ne, step):
        for px in SUB_PX:
            if px >= imm.CHEAP_PX_MIN - 1e-9:
                out.append((px, tuple(int(round(u * 100 / px)) for u in SUB_USD)))
    return out


def rung_cands(t, pr, ob, own, own_exact, max_usd, hrs, step=None):
    """Every rung on either side up to `max_usd` of risk that the bot's own
    cheap_side_quote would rest and score (1-2c, and 0.1-0.9c on a sub-penny
    market), one per (side, px, count)."""
    y0, n0 = imm.orderbook_levels(ob)
    ye, ne = imm.orderbook_exact_levels(ob)
    seen, cands = set(), []
    for side in ("yes", "no"):
        for px, sizes in rung_prices(ye, ne, step):
            for n in sizes:
                if n * px / 100.0 > max_usd + 1e-9 or n > imm.CHEAP_MAX_SIZE:
                    continue
                e = {"size": n, "cheap": {"side": side, "px": px}}
                q, info = imm.cheap_side_quote(t, e, y0, n0, own, ye, ne, own_exact,
                                               pr["target"], pr["df"], 0.0, step=step)
                if q is None:
                    continue
                if info["px"] < 1 and q.count * info["px"] / 100.0 < SUB_USD[0] - 1e-9:
                    continue            # (a size for a higher px, stepped down under $10)
                key = (side, info["px"], q.count)
                if key in seen:
                    continue
                seen.add(key)
                usd = float(info["share"]) / 2.0 * pr["pd"]
                # the LISTED rung: info["px"] is the entry's own price and n its
                # size; on a sub-penny book a whole-cent px rests at its join
                # (info["join_px"], fewer contracts at the same dollars), so
                # the listing and its risk stay n at px (Jack 2026-11-15)
                cands.append({"side": side, "px": info["px"],
                              "size": n if info.get("join_px") is not None else q.count,
                              "share": info["share"],
                              "usd_day": usd,
                              "risk": (n if info.get("join_px") is not None else q.count)
                              * info["px"] / 100.0,
                              "proj": usd * hrs / 24.0, "limit": info.get("limit")})
    return cands


# LESS AT STAKE (Jack 2026-11-10: "dont quote the full $100 if you can earn 75%
# of the share of earnings with less dollars at stake", on the sub-penny rungs
# holding 55-100% of their sides): the rung is the smallest risk that earns at
# least PICK_FRAC of the best $/day within the list's cap (it was 95%).
PICK_FRAC = 0.75


def pick_rung(cands, max_usd, frac=None):
    """The best $/day within `max_usd`, then the smallest risk earning at least
    `frac` (PICK_FRAC) of it."""
    cands = [c for c in cands if c["risk"] <= max_usd + 1e-9]
    if not cands:
        return None
    frac = PICK_FRAC if frac is None else frac
    top = max(c["usd_day"] for c in cands)
    return sorted((c for c in cands if c["usd_day"] >= frac * top - 1e-12),
                  key=lambda c: (c["risk"], -c["usd_day"]))[0]


def best_rung(t, pr, ob, own, own_exact, max_usd, hrs, cap_usd=None, step=None, frac=None, ranges=None):
    """(the rung within `max_usd`, what the bot earns there now in $/day); with
    `cap_usd`, also every rung up to it (the $1 floor's top-ups). `step` is the
    market's price step in dollars (imm.market_price_step), None to read it
    off the book; `frac` is pick_rung's; `ranges` the market's price grid
    (imm.market_price_ranges), for what the bot earns there now."""
    cands = rung_cands(t, pr, ob, own, own_exact, max(max_usd, cap_usd or 0.0), hrs, step=step)
    pick = pick_rung(cands, max_usd, frac)
    if pick is None:
        return (None, None, cands) if cap_usd is not None else (None, None)
    # what the bot earns there now, on its own resting orders (live book)
    y0, n0 = imm.orderbook_levels(ob)
    # (on exact prices where the market is priced finer than a cent, as the bot's own estimate
    # since 12/30; `step` None = the book's own levels say whether it is)
    _st = step if step is not None else (0.001 if sub_penny(*imm.orderbook_exact_levels(ob)) else 0.01)
    cur_frac, _s, _x = imm.resting_reward_share(ob, y0, n0, own, own_exact, pr["target"], pr["df"], True,
                                                ranges or (), _st)
    return (pick, cur_frac * pr["pd"], cands) if cap_usd is not None else (pick, cur_frac * pr["pd"])


# WHY A FAR BOOK IS OUT (review R-261230-12; Jack 2026-12-31: "Do 1,2"). --discover read 193
# books and wrote down the 9 that would list; the other 184 left no trace, so nothing said whether
# the list is short because the market is full or because the bar is high. Every book read now has
# one outcome:
OUTCOMES = ("lists", "under the bar", "bot earns more", "your orders there", "side full",
            "other side short", "no room at 1-2c", "book unread")


def rung_why(pr, ob, own, own_exact, max_usd, step=None):
    """(outcome, the bot's own words, best attempt) for a book where no rung pays: every rung
    rung_cands would try, through cheap_side_quote, and the refusal of the one that came
    nearest (the largest share of its side). Read-only, and --discover's alone: the hourly
    scan's picks do not pass through here."""
    y0, n0 = imm.orderbook_levels(ob)
    ye, ne = imm.orderbook_exact_levels(ob)
    best = None
    for side in ("yes", "no"):
        for px, sizes in rung_prices(ye, ne, step):
            for n in sizes:
                if n * px / 100.0 > max_usd + 1e-9 or n > imm.CHEAP_MAX_SIZE:
                    continue
                q, info = imm.cheap_side_quote("", {"size": n, "cheap": {"side": side, "px": px}}, y0, n0,
                                               own, ye, ne, own_exact, pr["target"], pr["df"], 0.0, step=step)
                if q is not None:
                    continue                # (a sub-penny size stepped down under $10: not a rung)
                share, why = float(info.get("share") or 0.0), info.get("why") or ""
                out = ("other side short" if why.startswith("the other side is under target") else
                       "side full" if why.startswith("the rung") else "no room at 1-2c")
                # the nearest miss; at no share at all, a rung that could rest before one that could not
                k = (share, -OUTCOMES.index(out), -n * px)
                if best is None or k > best[0]:
                    best = (k, out, why, {"side": side, "px": px, "size": n, "share": round(share, 4)})
    return best[1:] if best else ("no room at 1-2c", "no 1-2c rung fits under the cap", None)


def scored_row(t, m, pr, hrs, outcome, pick=None, cur=None, why="", near=None) -> dict:
    """One far book's outcome for discover.json's "scored". `proj_full` is the rung over the whole
    program period: a rung under the bar today that clears it over a full one is late, not poor."""
    r = {"ticker": t, "series": series_of(t), "sub": (m.get("yes_sub_title") or "")[:40], "outcome": outcome,
         "pool_day": round(pr["pd"], 2), "hrs_left": round(hrs, 1), "stop": zs(pr["end"])}
    if pick is not None:
        per = max((pr["end"] - pr["start"]).total_seconds() / 3600.0, hrs)
        r.update(side=pick["side"], px=pick["px"], size=pick["size"], share=round(float(pick["share"]), 4),
                 usd_day=round(pick["usd_day"], 2), risk=round(pick["risk"], 2), proj=round(pick["proj"], 2),
                 proj_full=round(pick["usd_day"] * per / 24.0, 2), bot_usd_day=round(cur or 0.0, 2))
    elif near:
        r.update(near, why=why)
    elif why:
        r["why"] = why
    return r


def period_banked(path=None):
    """{ticker: (period start, $ the bot's reward model has accrued there this
    program period)} from the bot's own state (imm_state.json: accrued_est less
    period_base, the per-period credit its own $1-floor logic uses -- the same
    cycle-by-cycle integral the daily email sums from the cycle logs, without
    reading ~1 GB of them a day). {} when unreadable."""
    try:
        with open(path or imm.IncentiveMarketMaker.PERSIST_PATH, encoding="utf-8") as fh:
            s = json.load(fh) or {}
    except (OSError, ValueError):
        return {}
    acc, base, start = (s.get(k) or {} for k in ("accrued_est", "period_base", "period_start"))
    out = {}
    for t, v in acc.items():
        try:
            out[t] = (ts(start[t]) if start.get(t) else None,
                      max(0.0, float(v) - float(base.get(t) or 0.0)))
        except (TypeError, ValueError):
            continue
    return out


def held_positions(path=None):
    """{ticker: (the bot's own YES position, its average cost in YES cents or
    None)} from the bot's state (imm_state.json own_pos / own_avg). {} when
    unreadable."""
    try:
        with open(path or imm.IncentiveMarketMaker.PERSIST_PATH, encoding="utf-8") as fh:
            s = json.load(fh) or {}
    except (OSError, ValueError):
        return {}
    pos, avg = s.get("own_pos") or {}, s.get("own_avg") or {}
    out = {}
    for t, v in pos.items():
        try:
            a = avg.get(t)
            out[t] = (float(v), None if a is None else float(a))
        except (TypeError, ValueError):
            continue
    return out


# THE $100 STOP (Jack 2026-11-10: "if i already have $100 of exposure, stop
# quoting that side. and try to unwind at breakeven or better"): the bot works
# such a market's position down at breakeven or better (incentive_mm
# cheap_unwind_quote) only while the market is on this list, so a listed market
# the bot holds $100+ on stays listed while held -- its entry as it stands,
# its stop rolled forward HELD_KEEP_HOURS whenever it is within half of that.
HELD_KEEP_HOURS = 36.0


def cap_unwinding(path=None):
    """THE AT-CAP UNWIND's markets still unwinding, from the bot's state
    (imm_state.json cheap_cap_unwind). An empty set when unreadable."""
    try:
        with open(path or imm.IncentiveMarketMaker.PERSIST_PATH, encoding="utf-8") as fh:
            s = json.load(fh) or {}
    except (OSError, ValueError):
        return set()
    return set(imm.cheap_cap_unwind_load(s.get("cheap_cap_unwind")))


def held_keep(listed_now, skip, keep, held, now, latched=frozenset()):
    """THE $100 STOP's (and THE AT-CAP UNWIND's) listed markets to keep:
    {ticker: entry} for each market on the list (not in `skip`, in scope) where
    the bot's own position on the entry's side costs imm.CHEAP_STOP_USD+, or
    fills the side to its cap, or is still unwinding from that (`latched`, the
    bot's state) -- its stop rolled forward."""
    out = {}
    for t, e in listed_now.items():
        if t in skip or not keep(t):
            continue
        px = imm.cheap_px(e.get("px"))
        side = str(e.get("side") or "")
        pos, avg = held.get(t, (0.0, None))
        if px is None:
            continue
        stop100 = imm.CHEAP_STOP_USD > 0 and imm.cheap_exposure(side, pos, avg, px) \
            >= imm.CHEAP_STOP_USD - 0.005
        at_cap = imm.cheap_cap_unwinds(side, e.get("size"), pos, t in latched)
        if not (stop100 or at_cap):
            continue
        try:
            stop = ts(e.get("stop") or "1970-01-01T00:00:00Z")
        except ValueError:
            stop = now
        e = dict(e)
        if (stop - now).total_seconds() < HELD_KEEP_HOURS * 1800:
            e["stop"] = zs(now + timedelta(hours=HELD_KEEP_HOURS))
        e["held"] = (f"{now.strftime('%Y-%m-%dT%H:%MZ')} "
                     f"{'$100 stop' if stop100 else 'at-cap unwind'}: the bot holds "
                     f"{abs(pos):,.0f} at {'?' if avg is None else f'{avg:.2f}'}c -- kept listed "
                     f"while it unwinds at breakeven or better")
        out[t] = e
    return out


def banked_for(banked, t, period_start):
    """This period's accrual on `t`, or None when the bot's state has not
    rolled to this period (its period start differs by more than a minute)."""
    st, usd = banked.get(t, (None, None))
    if st is None or usd is None or abs((st - period_start).total_seconds()) > 60:
        return None
    return usd


def day_rate(pr, now=None):
    """$ a day a rung must earn in `pr`'s program period once Kalshi's $0.01 minimum covers it;
    None while the $ a period rules stand (--bar, THE $1 FLOOR)."""
    return payout_floor.cheap_rate(pr["start"], now)


def under_bar(pick, bar, rate) -> bool:
    """A rung short of what it must earn: `rate` $ a day where the $0.01 minimum covers its
    period (day_rate), else `bar` $ by the period's end."""
    return pick["usd_day"] < rate if rate is not None else pick["proj"] < bar


def floor_rung(cands, banked, hrs, aim, floor):
    """THE $1 FLOOR for a market listed this program period whose rung projects
    under `aim` for the whole period (banked so far + the rung's $/day over
    `hrs` left): (rung, action).
      "aim"   the smallest-risk rung in `cands` that projects `aim`
      "short" none does: the one that projects the most, while that still
              clears `floor` (or the banked $ is unknown: never drop blind)
      "drop"  even the best projects under `floor`: (None, "drop")"""
    b = banked or 0.0
    proj = lambda c: b + c["usd_day"] * hrs / 24.0
    if not cands:
        return None, "drop"
    ok = [c for c in cands if proj(c) >= aim]
    if ok:
        return min(ok, key=lambda c: (c["risk"], -c["usd_day"])), "aim"
    best = max(cands, key=lambda c: (proj(c), -c["risk"]))
    if proj(best) >= floor or banked is None:
        return best, "short"
    return None, "drop"


def _rung_s(c) -> str:
    return f"{c['side'].upper()} {c['px']:g}c x{c['size']} (${c['risk']:,.0f})"


def apply_floor(r, t, pick, cands, banked, hrs, a, why) -> None:
    """The $1 floor on one scored row listed this period (r["verdict"] LIST):
    records the period projection on the row, and tops its rung up or turns it
    into a "floor drop" (floor_rung), logging what moved."""
    b = banked or 0.0
    total = b + pick["proj"]
    r["banked"] = None if banked is None else round(banked, 2)
    r["proj_total"] = round(total, 2)
    if total >= a.floor_aim:
        return
    new, act = floor_rung(cands, banked, hrs, a.floor_aim, a.floor)
    seen = "unknown (the bot's state is on another period)" if banked is None else f"${b:.2f}"
    head = (f"floor: {t} banked {seen} + {_rung_s(pick)} ${pick['usd_day']:.2f}/day x "
            f"{hrs:.1f}h = ${total:.2f} for the period, under ${a.floor_aim:.2f}")
    if new is None:
        best = max(c["proj"] for c in cands) if cands else 0.0
        r["verdict"] = "floor drop"
        r["floor"] = {"action": "drop", "proj_before": round(total, 2), "best": round(b + best, 2)}
        why["floor drop"] += 1
        log(f"{head}; even ${a.floor_max_usd:,.0f} projects ${b + best:.2f} < ${a.floor:.2f}: OFF the list")
        return
    after = b + new["proj"]
    r["pick"], r["proj_total"] = new, round(after, 2)
    r["floor"] = {"action": act, "proj_before": round(total, 2), "proj_after": round(after, 2),
                  "from": _rung_s(pick)}
    if (new["side"], new["px"], new["size"]) != (pick["side"], pick["px"], pick["size"]):
        why["floor top-up"] += 1
    log(f"{head} -> {_rung_s(new)} ${new['usd_day']:.2f}/day projects ${after:.2f}"
        + ("" if act == "aim" else f" (the most it can; aim ${a.floor_aim:.2f})"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--series", default=TRULY_FAR,
                    help="comma-separated series PREFIXES (the truly-far set; default the scheduled list)")
    ap.add_argument("--min-days", type=float, default=182.0, help="horizon backstop (6M)")
    ap.add_argument("--max-usd", type=float, default=100.0, help="size x px a market, at most")
    ap.add_argument("--bar", type=float, default=1.10, help="$ the rung must project by its program end")
    ap.add_argument("--floor-aim", type=float, default=1.20,
                    help="the $1 floor: a listed market projecting under this for its period is topped up")
    ap.add_argument("--floor", type=float, default=1.00,
                    help="the $1 floor: ...and comes off the list when even --floor-max-usd projects under this")
    ap.add_argument("--floor-max-usd", type=float, default=200.0,
                    help="the $1 floor: the most a top-up rung risks (size x px)")
    ap.add_argument("--include-quoted", action="store_true",
                    help="list a market even where the bot earns more under its family rules")
    ap.add_argument("--report", help="write every scored market here (.json)")
    ap.add_argument("--write", action="store_true", help="write the list (the bot hot-loads it)")
    ap.add_argument("--discover", action="store_true",
                    help="score the program series OUTSIDE the list for the daily email (writes discover.json)")
    ap.add_argument("--approve", help="comma-separated series tickers to put in scope (with --write: list now)")
    ap.add_argument("--reject", help="comma-separated series tickers to keep out of the email and off the list")
    ap.add_argument("--why", default="", help="the reason, kept with an --approve / --reject")
    ap.add_argument("--cap-usd", type=float,
                    help="with --approve: the most the series' rungs may risk together (none: no cap)")
    ap.add_argument("--market-usd", type=float,
                    help="with --approve: the most a market's rung may risk, from the series' next program "
                         "(none: --max-usd)")
    a = ap.parse_args(argv)
    os.makedirs(OUT_DIR, exist_ok=True)
    payout_floor.load(imm.STATUS_DIR)       # Kalshi's $0.01 minimum, once its date is set
    if a.approve or a.reject:
        lock, fn = LOCK, decide
    elif a.discover:
        lock, fn = DISCOVER_LOCK, discover
    else:
        lock, fn = LOCK, scan
    if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < 1800:
        log(f"another cheap scan is running ({os.path.basename(lock)}) -- skipped")
        return 1 if fn is decide else 0
    open(lock, "w").close()
    try:
        return fn(a)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def rung_within(alt, usd, a, floor_on):
    """The rung the scan's own rules give a listed market held to `usd` at risk (`alt`: what
    scan() scored it on), or None when nothing there earns enough to stay on the list."""
    fit = [c for c in alt["cands"] if c["risk"] <= usd + 1e-6]
    pick = pick_rung(fit, alt["max_usd"], alt["frac"])
    if pick is None or not floor_on:
        return pick
    if alt["rate"] is not None:
        return pick if pick["usd_day"] >= alt["rate"] * EXIT_FRAC else None
    if (alt["banked"] or 0.0) + pick["proj"] >= a.floor_aim:
        return pick
    return floor_rung(fit, alt["banked"], alt["hrs"], a.floor_aim, a.floor)[0]


def fit_listed(mine, cap, alts, a, floor_on) -> dict:
    """THE SERIES CAP for markets listed this period whose rungs together ask for more than
    `cap` (`mine`: the best reward per $ first): {ticker: its rung, None = off the list}.
      1. each keeps the dollars it already rests, where a rung that size still earns enough
      2. one that needs more to earn enough takes it from the room left, the cheapest first
      3. the room still left goes to growth: those short of the $1 floor's aim, then the rest
    so no market's growth takes another off the list (Jack 2026-12-31)."""
    out, left = {}, cap
    for r in mine:
        room = min(alts[r["ticker"]]["listed"], left)
        c = r["pick"] if r["pick"]["risk"] <= room + 1e-6 else rung_within(alts[r["ticker"]], room, a, floor_on)
        out[r["ticker"]] = c
        left -= c["risk"] if c else 0.0
    for r in sorted((r for r in mine if out[r["ticker"]] is None), key=lambda r: r["pick"]["risk"]):
        c = out[r["ticker"]] = rung_within(alts[r["ticker"]], left, a, floor_on)
        left -= c["risk"] if c else 0.0

    def at_aim(r):
        alt = alts[r["ticker"]]
        return (not floor_on or alt["rate"] is not None
                or (alt["banked"] or 0.0) + out[r["ticker"]]["proj"] >= a.floor_aim)
    for r in sorted((r for r in mine if out[r["ticker"]]), key=at_aim):
        c = out[r["ticker"]]
        room = c["risk"] + left
        new = r["pick"] if r["pick"]["risk"] <= room + 1e-6 else rung_within(alts[r["ticker"]], room, a, floor_on)
        if new and new["usd_day"] > c["usd_day"]:
            out[r["ticker"]] = new
            left = room - new["risk"]
    return out


def cap_series(rows, st, alts=None, a=None, floor_on=True) -> int:
    """THE SERIES CAP (--approve KXFOO --cap-usd N): the series' LIST rows past N dollars at
    risk together read "over the series cap" instead. Kept first: a market already listed for
    this program period (no hourly churn), then the most modelled reward per $ at risk. Where
    the listed ones have outgrown N between them, each is held to what fits (fit_listed, on
    `alts`: {ticker: what scan() scored it on}). Returns how many rows it took off."""
    n = 0
    for s, e in (st.get("approved") or {}).items():
        cap = e.get("cap_usd") if isinstance(e, dict) else None
        if cap is None:
            continue
        left = float(cap)
        mine = [r for r in rows if r["verdict"] == "LIST" and series_of(r["ticker"]) == s]
        mine.sort(key=lambda r: (not r["same_period"], -r["pick"]["usd_day"] / max(r["pick"]["risk"], 0.01)))
        listed = [r for r in mine if r["same_period"]]
        held = {}
        if alts and sum(r["pick"]["risk"] for r in listed) > left + 1e-6:
            held = fit_listed(listed, left, alts, a, floor_on)
        for r in mine:
            want = r["pick"]
            pick = held.get(r["ticker"], want)
            if pick is None or pick["risk"] > left + 1e-6:
                r["verdict"] = "over the series cap"
                n += 1
                if r["same_period"]:
                    log(f"series cap: {r['ticker']} wants {_rung_s(want)}, and nothing that fits {s}'s "
                        f"${cap:,.0f} earns enough: OFF the list")
                continue
            left -= pick["risk"]
            if pick is not want:
                hold_row(r, alts[r["ticker"]], pick, s, cap)
    return n


def hold_row(r, alt, pick, s, cap) -> None:
    """One listed row held to `pick` by its series' cap: its rung, projection and notes."""
    want = r["pick"]
    total = (alt["banked"] or 0.0) + pick["proj"]
    r["pick"], r["capped"] = pick, _rung_s(want)
    if "proj_total" in r:
        r["proj_total"] = round(total, 2)
    if r.get("floor") and pick["risk"] > alt["base"]["risk"]:
        r["floor"]["proj_after"] = round(total, 2)
    else:
        r.pop("floor", None)            # (no top-up left to note)
    log(f"series cap: {r['ticker']} held at {_rung_s(pick)} ${pick['usd_day']:.2f}/day, not {_rung_s(want)} "
        f"${want['usd_day']:.2f}/day ({s}'s ${cap:,.0f}); projects ${total:.2f} for the period")


def market_usd(t, pr, st, now):
    """THE SERIES' $ A MARKET (--approve KXFOO --market-usd N): N for a program that started
    at or after the approval, None (--max-usd) for one already running then, or not started yet."""
    e = (st.get("approved") or {}).get(series_of(t))
    if not isinstance(e, dict) or not e.get("market_usd") or not e.get("market_from"):
        return None
    return float(e["market_usd"]) if ts(e["market_from"]) <= pr["start"] <= now else None


def scan(a) -> int:
    st, _ok = load_series_state()
    prefixes, approved, keep = scope(a.series, st)
    names = ",".join(prefixes) + (f" + approved {','.join(sorted(approved))}" if approved else "")
    now = datetime.now(timezone.utc)
    try:
        with open(imm.cheap_path(), encoding="utf-8") as fh:
            listed_now = (json.load(fh) or {}).get("markets") or {}
    except (OSError, ValueError):
        listed_now = {}
    client = imm._fair_reader_client()
    progs = programs(client, keep, now)
    tick = sorted(progs)
    mk = {}
    for i in range(0, len(tick), 100):
        j = rd("/markets", {"tickers": ",".join(tick[i:i + 100]), "limit": 1000}) or {}
        for m in j.get("markets") or []:
            mk[m["ticker"]] = m
    far, unread = {}, set()
    for t in tick:
        m = mk.get(t) or {}
        if not m:
            unread.add(t)               # its /markets batch failed: a listed entry stays
            continue
        if m.get("status") not in ("active", "open") or imm.IncentiveMarketMaker._blocked(t):
            continue
        ds = [ts(m[k]) for k in ("expected_expiration_time", "close_time") if m.get(k)]
        if ds and (min(ds) - now).total_seconds() / 86400 >= a.min_days:
            far[t] = (m, min(ds))
    own, own_exact, foreign = own_orders(client)

    def book(t):
        ob = rd(f"/markets/{t}/orderbook")
        time.sleep(0.2)
        return t, ob
    with ThreadPoolExecutor(4) as ex:
        books = dict(ex.map(book, sorted(far)))

    rows, why = [], {"no book": 0, "no paying 1-2c rung": 0, "under bar": 0, "bot earns more": 0,
                     "your orders there": 0, "floor top-up": 0, "floor drop": 0}
    floor_on = FLOOR_MODE != "off" and a.floor_max_usd > 0
    banked = period_banked() if floor_on and listed_now else {}
    capped = {s for s, e in (st.get("approved") or {}).items() if isinstance(e, dict) and e.get("cap_usd")}
    alts = {}                           # what THE SERIES CAP may hold a listed market to
    for t, (m, hz) in sorted(far.items()):
        ob = books.get(t)
        if not ob:
            why["no book"] += 1
            unread.add(t)               # a failed book read: a listed entry stays
            continue
        pr = progs[t]
        hrs = (pr["end"] - max(now, pr["start"])).total_seconds() / 3600
        # listed for this same program period: kept to its end while it pays
        same = (listed_now.get(t) or {}).get("stop") == zs(pr["end"])
        # our own cheap rung, netted out of the book like the rest of our orders
        # (and, for a market listed this period, every rung up to the $1 floor's cap)
        rate = day_rate(pr, now)            # (set: no top-up toward a dollar in this period)
        cap = a.floor_max_usd if floor_on and same and rate is None else None
        big = market_usd(t, pr, st, now)    # (the best rung up to it, not the 75% one)
        most, frac = big or a.max_usd, 1.0 if big else None
        fits = same and series_of(t) in capped              # (its smaller rungs too: fit_listed)
        res = best_rung(t, pr, ob, own.get(t, []), own_exact.get(t, []), most, hrs,
                        cap_usd=most if cap is None and fits else cap,
                        step=imm.market_price_step(m), frac=frac,
                        ranges=imm.market_price_ranges(m))
        pick, cur, cands = res if len(res) == 3 else (*res, [])
        if t in listed_now:
            cur = 0.0                   # what the bot earns there now is this list's rung
        r = {"ticker": t, "event": m.get("event_ticker"), "sub": (m.get("yes_sub_title") or "")[:40],
             "horizon": zs(hz), "stop": zs(pr["end"]), "period_start": zs(pr["start"]),
             "hrs_left": round(hrs, 1), "same_period": same,
             "pool_day": round(pr["pd"], 2), "bot_usd_day_now": round(cur or 0.0, 2),
             "bot_resting": sum(q for _s, _p, q in own.get(t, [])), "pick": pick}
        if pick is None:
            why["no paying 1-2c rung"] += 1
            r["verdict"] = "none"
        elif t in foreign:
            # (the bot's manual standoff: it rests nothing beside orders it did not place)
            why["your orders there"] += 1
            r["verdict"] = "your orders there"
        elif under_bar(pick, a.bar, rate) and not same:
            why["under bar"] += 1
            r["verdict"] = "under bar"
        elif rate is not None and same and floor_on and pick["usd_day"] < rate * EXIT_FRAC:
            # (the $0.01 minimum's own exit, in place of "even $200 cannot reach $1")
            why["floor drop"] += 1
            r["verdict"] = "floor drop"
            r["floor"] = {"action": "drop", "rate": rate, "usd_day": round(pick["usd_day"], 2)}
            log(f"floor: {t} earns ${pick['usd_day']:.2f} a day, under ${rate * EXIT_FRAC:.2f} a day "
                f"(Kalshi pays from $0.01 now): OFF the list")
        elif (cur or 0.0) >= pick["usd_day"] and not a.include_quoted:
            why["bot earns more"] += 1
            r["verdict"] = "bot earns more"
        else:
            r["verdict"] = "LIST"
            if fits:
                e = listed_now[t]
                alts[t] = {"cands": cands, "base": pick, "max_usd": most, "frac": frac, "hrs": hrs, "rate": rate,
                           "banked": banked_for(banked, t, pr["start"]),
                           "listed": float(e.get("size") or 0) * float(e.get("px") or 0) / 100.0}
            if cap is not None:
                apply_floor(r, t, pick, cands, banked_for(banked, t, pr["start"]), hrs, a, why)
        rows.append(r)
    why["over the series cap"] = cap_series(rows, st, alts, a, floor_on)
    why["held at the series cap"] = sum(1 for r in rows if r.get("capped"))
    take = [r for r in rows if r["verdict"] == "LIST"]
    kept = {t: e for t, e in listed_now.items() if t in unread and keep(t)
            and ts(e.get("stop") or "1970-01-01T00:00:00Z") > now and t not in {r["ticker"] for r in take}}
    # THE $100 STOP / AT-CAP UNWIND: a listed market the bot unwinds stays while held
    held = held_keep(listed_now, {r["ticker"] for r in take} | set(kept), keep,
                     held_positions(), now, cap_unwinding())
    log(f"cheap_scan: {len(progs)} program markets in {names}; "
        f"{len(far)} at {a.min_days:.0f}d+; listing {len(take)} "
        f"({sum(1 for r in take if r['same_period'])} already this period); unread {len(unread)} "
        f"(kept {len(kept)} listed); held $100+ / at cap kept {len(held)} {sorted(held)[:6]}; skipped {why}")
    print(f"{'ticker':36} {'sub':24} {'side':4} {'px':>3} {'size':>6} {'share':>6} {'$/day':>6} "
          f"{'risk$':>6} {'proj$':>6} {'now$/d':>6} stop")
    for r in sorted(rows, key=lambda r: -((r["pick"] or {}).get("usd_day") or 0)):
        p = r["pick"] or {}
        if not p:
            continue
        print(f"{r['ticker'][:36]:36} {r['sub'][:24]:24} {p['side'].upper():4} {p['px']:>3g} {p['size']:6d} "
              f"{p['share'] * 100:5.0f}% {p['usd_day']:6.2f} {p['risk']:6.0f} {p['proj']:6.2f} "
              f"{r['bot_usd_day_now']:6.2f} {r['stop'][5:16]}  {'' if r['verdict'] == 'LIST' else r['verdict']}")
    log(f"TOTAL listed: ${sum(r['pick']['usd_day'] for r in take):,.2f}/day modelled, "
        f"${sum(r['pick']['risk'] for r in take):,.0f} if every rung fills, "
        f"${sum(r['pick']['proj'] for r in take):,.0f} to the program ends")
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump({"at": zs(now), "args": vars(a), "skipped": why, "rows": rows}, fh, indent=1)
    if a.write:
        path = imm.cheap_path()
        try:
            with open(path, encoding="utf-8") as fh:
                cur = json.load(fh) or {}
        except (OSError, ValueError):
            cur = {}
        L = {t: e for t, e in (cur.get("markets") or {}).items() if not keep(t)}
        L.update(kept)
        L.update(held)
        stamp = now.strftime("%Y-%m-%dT%H:%MZ")
        for r in take:
            p = r["pick"]
            old = listed_now.get(r["ticker"]) or {}
            e = {"side": p["side"], "px": p["px"], "size": p["size"], "stop": r["stop"],
                 "period_start": r["period_start"], "event": r["event"], "pool_day": r["pool_day"],
                 "est_usd_day": round(p["usd_day"], 2), "proj_period": round(p["proj"], 2),
                 "risk_usd": round(p["risk"], 2), "horizon": r["horizon"],
                 "added": f"cheap_scan {stamp} (share {p['share'] * 100:.0f}%)"}
            if r.get("floor"):          # the $1 floor moved this rung
                f = r["floor"]
                e["floor"] = (f"{stamp} $1 floor: {f['from']} projected ${f['proj_before']:.2f} for "
                              f"the period -> ${f['proj_after']:.2f}")
            # an unchanged rung keeps its first listing note (the file only moves when a rung does)
            if all(old.get(k) == e[k] for k in ("side", "px", "size", "stop")):
                e = dict(old)
            L[r["ticker"]] = e
        before = {t: {k: v.get(k) for k in ("side", "px", "size", "stop")} for t, v in listed_now.items()}
        after = {t: {k: v.get(k) for k in ("side", "px", "size", "stop")} for t, v in L.items()}
        if before == after and os.path.exists(path):
            log(f"no rung changed: {path} left as is ({len(L)} listed)")
            return 0
        cur["markets"] = L
        cur["last_write"] = f"cheap_scan.py {stamp}: {len(take)} for {names}, max ${a.max_usd:g}"
        write_list(path, cur, after, now)
        added = sorted(set(after) - set(before))
        gone = sorted(set(before) - set(after))
        moved = sorted(t for t in set(after) & set(before) if after[t] != before[t])
        log(f"WROTE {len(L)} listed -> {path}: +{len(added)} {added[:8]} -{len(gone)} {gone[:8]} "
            f"changed {len(moved)} {moved[:8]}")
    else:
        print("dry run: nothing written")
    return 0


def write_list(path, cur, after, now) -> None:
    """Write the cheap-side list atomically, and append the listing to
    list_history.jsonl (the daily email's listed spans)."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cur, fh, indent=1, sort_keys=True)
    os.replace(tmp, path)
    try:   # every listing as written, for the daily email (send_cheap_report.py)
        with open(os.path.join(OUT_DIR, "list_history.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": zs(now), "markets": after}) + "\n")
    except OSError as e:
        log(f"! list_history.jsonl not appended ({e!r})")


def discover(a) -> int:
    """Score the liquidity-program markets OUTSIDE the list's series and write
    the series where a 1-2c rung would list to discover.json (for the email)."""
    now = datetime.now(timezone.utc)
    st, ok = load_series_state()
    prefixes, approved, keep = scope(a.series, st)
    rejected = dict(REJECTED_1108)
    rejected.update({s: (v or {}).get("why") or "rejected" for s, v in st["rejected"].items()})
    client = imm._fair_reader_client()
    progs = programs(client, lambda t: True, now)
    outside, n_rej = {}, 0
    for t, pr in progs.items():
        if keep(t):
            continue
        if pat_match(series_of(t), rejected):
            n_rej += 1
            continue
        outside[t] = pr
    tick = sorted(outside)
    mk = {}
    for i in range(0, len(tick), 100):
        j = rd("/markets", {"tickers": ",".join(tick[i:i + 100]), "limit": 1000}) or {}
        for m in j.get("markets") or []:
            mk[m["ticker"]] = m
    far, unread = {}, {"not active or blocked": 0, "under the days bar": 0, "no side near 0": 0,
                       "past the read cap": 0}
    for t in tick:
        m = mk.get(t) or {}
        if m.get("status") not in ("active", "open") or imm.IncentiveMarketMaker._blocked(t):
            unread["not active or blocked"] += 1
            continue
        ds = [ts(m[k]) for k in ("expected_expiration_time", "close_time") if m.get(k)]
        if not ds or (min(ds) - now).total_seconds() / 86400 < a.min_days:
            unread["under the days bar"] += 1
            continue
        yb = float(m.get("yes_bid_dollars") or 0)
        ya = float(m.get("yes_ask_dollars") or 0)
        # a 1-2c rung earns only near its side's best: a YES bid when the best
        # YES bid is within NEAR_BEST of 0, a NO bid when the best NO bid is
        if not (yb <= NEAR_BEST or ya <= 0 or ya >= 1 - NEAR_BEST):
            unread["no side near 0"] += 1
            continue
        far[t] = (m, min(ds))
    if len(far) > MAX_DISCOVER_BOOKS:
        log(f"discover: {len(far)} candidate books, reading the {MAX_DISCOVER_BOOKS} biggest pools")
        unread["past the read cap"] = len(far) - MAX_DISCOVER_BOOKS
        far = {t: far[t] for t in sorted(far, key=lambda t: -outside[t]["pd"])[:MAX_DISCOVER_BOOKS]}
    own, own_exact, foreign = own_orders(client)

    def book(t):
        ob = rd(f"/markets/{t}/orderbook")
        time.sleep(0.2)
        return t, ob
    with ThreadPoolExecutor(4) as ex:
        books = dict(ex.map(book, sorted(far)))
    by, n_read, scored = {}, 0, []
    for t, (m, hz) in sorted(far.items()):
        ob = books.get(t)
        pr = outside[t]
        hrs = (pr["end"] - max(now, pr["start"])).total_seconds() / 3600
        if not ob:
            scored.append(scored_row(t, m, pr, hrs, "book unread"))
            continue
        n_read += 1
        step = imm.market_price_step(m)
        pick, cur = best_rung(t, pr, ob, own.get(t, []), own_exact.get(t, []), a.max_usd, hrs,
                              step=step, ranges=imm.market_price_ranges(m))
        if pick is None:
            try:                        # a reason that cannot be read never costs the check its run
                out, why, near = rung_why(pr, ob, own.get(t, []), own_exact.get(t, []), a.max_usd, step=step)
            except Exception as e:  # noqa: BLE001
                out, why, near = "no room at 1-2c", f"reason not read ({type(e).__name__})", None
            scored.append(scored_row(t, m, pr, hrs, out, why=why, near=near))
            continue
        if under_bar(pick, a.bar, day_rate(pr, now)):
            scored.append(scored_row(t, m, pr, hrs, "under the bar", pick, cur))
            continue
        g = by.setdefault(series_of(t), {"markets": [], "yours": 0, "bot_more": 0})
        if t in foreign:
            g["yours"] += 1             # the manual standoff: a rung would never rest there
            scored.append(scored_row(t, m, pr, hrs, "your orders there", pick, cur))
        elif (cur or 0.0) >= pick["usd_day"]:
            g["bot_more"] += 1          # the bot earns more there under its family rules
            scored.append(scored_row(t, m, pr, hrs, "bot earns more", pick, cur))
        else:
            scored.append(scored_row(t, m, pr, hrs, "lists", pick, cur))
            g["markets"].append({
                "ticker": t, "event": m.get("event_ticker"), "sub": (m.get("yes_sub_title") or "")[:40],
                "title": (m.get("title") or "")[:90], "side": pick["side"], "px": pick["px"],
                "size": pick["size"], "share": round(float(pick["share"]), 4),
                "usd_day": round(pick["usd_day"], 2), "risk": round(pick["risk"], 2),
                "proj": round(pick["proj"], 2), "horizon": zs(hz), "stop": zs(pr["end"]),
                # Kalshi's own words on an early close: every market says it can, so
                # only the wording helps Jack judge whether it can settle tomorrow
                "early": " ".join(str(m.get("early_close_condition") or "").split())[:160],
                "rules": " ".join(str(m.get("rules_primary") or "").split())[:500]})
    cands = []
    for s, g in sorted(by.items()):
        ms = sorted(g["markets"], key=lambda x: -x["usd_day"])
        if not ms:
            continue
        sm = (rd(f"/series/{s}") or {}).get("series") or {}
        seen = st["seen"].get(s) or {}
        cands.append({
            "series": s, "title": (sm.get("title") or ms[0]["title"] or "")[:90],
            "category": sm.get("category") or "", "first_seen": seen.get("first_seen") or zs(now),
            "new": not seen.get("emailed"), "n_list": len(ms), "yours": g["yours"],
            "bot_more": g["bot_more"], "events": sorted({x["event"] for x in ms if x["event"]}),
            "usd_day": round(sum(x["usd_day"] for x in ms), 2), "risk": round(sum(x["risk"] for x in ms), 2),
            "proj": round(sum(x["proj"] for x in ms), 2),
            "horizon_min": min(x["horizon"] for x in ms), "horizon_max": max(x["horizon"] for x in ms),
            "program_end": min(x["stop"] for x in ms),
            "early": next((x["early"] for x in ms if x.get("early")), ""), "top": ms[:5]})
    cands.sort(key=lambda c: (not c["new"], -c["usd_day"]))
    t_cost = timing_check(cands, st, now)
    if ok:
        try:   # re-read: an --approve / --reject since the start stays
            st2, _ = load_series_state(strict=True)
            for c in cands:
                e = st2["seen"].setdefault(c["series"], {"first_seen": c["first_seen"]})
                e.update(last_seen=zs(now), usd_day=c["usd_day"], n_list=c["n_list"], title=c["title"])
                if c.get("timing") in TIMING_LABELS and c.get("timing_at"):
                    e["timing"] = {"label": c["timing"], "why": c.get("timing_why", ""),
                                   "at": c["timing_at"], "model": c.get("timing_model", ""),
                                   "events": c.get("events") or []}
            save_series_state(st2)
        except (OSError, ValueError) as e:
            log(f"! {SERIES_FILE} not updated ({e!r})")
    res = {"at": zs(now), "bar": a.bar, "max_usd": a.max_usd, "min_days": a.min_days,
           "programs": len(progs), "outside": len(outside), "rejected_markets": n_rej,
           "far_near_best": len(far), "books": n_read, "watching": list(prefixes) + sorted(approved),
           "rejected": sorted(rejected), "timing_cost_usd": round(t_cost, 4), "candidates": cands,
           "scored": sorted(scored, key=lambda r: (OUTCOMES.index(r["outcome"]), -r.get("usd_day", 0.0),
                                                   -(r.get("share") or 0.0), r["ticker"])),
           "not_read": unread}
    tmp = DISCOVER_OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    os.replace(tmp, DISCOVER_OUT)
    log(f"discover: {len(progs)} program markets, {len(outside)} outside the list's series "
        f"({n_rej} in rejected series), {len(far)} far with a side near 0, {n_read} books read; "
        + "; ".join(f"{o} {n}" for o, n in ((o, sum(1 for r in scored if r["outcome"] == o)) for o in OUTCOMES)
                    if n) + "; "
        f"{len(cands)} series would list ({sum(1 for c in cands if c['new'])} new; timing check "
        f"${t_cost:.2f}): "
        + (", ".join(f"{c['series']} {c['n_list']} ${c['usd_day']:.2f}/d {c.get('timing') or 'unchecked'}"
                     for c in cands[:12]) or "none"))
    return 0


def _claude_env():
    """(env, exe) for a headless Claude run: the family watch's research setup
    (its token file in the env, never logged; the WinGet claude.exe), else the
    stored login."""
    try:
        import imm_family_watch as ifw   # lazy: only when a series needs a call
        return ifw.research_env(), (shutil.which("claude") or ifw.CLAUDE_FALLBACK)
    except Exception:  # noqa: BLE001
        return dict(os.environ), (shutil.which("claude") or "claude")


def run_claude(prompt: str):
    """(result text, cost USD, error) from one tool-less headless Claude run;
    the prompt goes in on stdin (no command-line length limit)."""
    env, exe = _claude_env()
    cmd = [exe, "-p", "Do exactly what the input says. Reply with only the JSON object it asks for.",
           "--output-format", "json", "--no-session-persistence", "--model", TIMING_MODEL,
           "--max-budget-usd", f"{TIMING_BUDGET_USD:g}", "--restricted", "--strict-mcp-config", "--tools", ""]
    try:
        p = subprocess.run(cmd, input=prompt, cwd=HERE, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=TIMING_TIMEOUT_SECS, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "", 0.0, f"{type(e).__name__}: {e}"
    try:
        js = json.loads(p.stdout or "{}")
    except ValueError:
        return p.stdout or "", 0.0, f"exit {p.returncode}: non-JSON output {(p.stderr or p.stdout or '')[:160]!r}"
    err = "" if p.returncode == 0 and not js.get("is_error") else \
        f"exit {p.returncode}: {(js.get('result') or p.stderr or '')[:160]}"
    return (js.get("result") or ""), float(js.get("total_cost_usd") or 0.0), err


def parse_timing(text: str, want) -> dict:
    """{series: (label, why)} from the reply's JSON object, for the series asked."""
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("no JSON object in the reply")
    obj = json.loads(text[i:j + 1])
    out = {}
    for s in want:
        v = obj.get(s)
        if isinstance(v, dict) and str(v.get("timing", "")).lower() in TIMING_LABELS:
            out[s] = (str(v["timing"]).lower(), " ".join(str(v.get("why") or "").split())[:120])
    return out


def timing_check(cands, st, now) -> float:
    """Set each candidate's timing (scheduled / slow / sudden / soon), its why,
    and timing_err when it could not be checked; a call under TIMING_CACHE_DAYS
    old in series.json is reused. Returns the run's cost in USD."""
    need = []
    for c in cands:
        t = (st["seen"].get(c["series"]) or {}).get("timing") or {}
        try:
            fresh = (now - ts(t["at"])).total_seconds() < TIMING_CACHE_DAYS * 86400
        except (KeyError, ValueError, TypeError):
            fresh = False
        # a call covers the events it was made on: one series can hold a 2026 and
        # a 2028 event (KXSENATESEATSD-27 / -29), so a new event is asked again
        fresh = fresh and set(c.get("events") or ()) <= set(t.get("events") or ())
        if fresh and t.get("label") in TIMING_LABELS:
            c.update(timing=t["label"], timing_why=t.get("why", ""), timing_at=t["at"],
                     timing_model=t.get("model", ""))
        else:
            need.append(c)
    if not need:
        return 0.0
    if TIMING_MODE != "on":
        for c in need:
            c["timing_err"] = "timing check off (IMM_CHEAP_TIMING)"
        return 0.0
    ask = sorted(need, key=lambda c: -c["usd_day"])[:TIMING_MAX_SERIES]
    for c in need:
        if c not in ask:
            c["timing_err"] = f"not asked (over {TIMING_MAX_SERIES} series this run)"
    payload = [{"series": c["series"], "series_title": c["title"], "category": c["category"],
                "events": c.get("events") or [], "kalshi_expected_expiration": c["horizon_min"][:10],
                "markets": [{"title": x.get("title"), "yes_sub_title": x.get("sub"), "rules": x.get("rules"),
                             "early_close_condition": x.get("early")} for x in c["top"][:3]]}
               for c in ask]
    prompt = TIMING_PROMPT.format(today=now.strftime("%Y-%m-%d"),
                                  cutoff=(now + timedelta(days=182)).strftime("%Y-%m-%d"),
                                  series=json.dumps(payload, indent=1, ensure_ascii=False))
    text, cost, err = run_claude(prompt)
    got = {}
    if not err:
        try:
            got = parse_timing(text, [c["series"] for c in ask])
        except ValueError as e:
            err = f"unreadable reply ({e}): {text[:120]!r}"
    for c in ask:
        if c["series"] in got:
            c["timing"], c["timing_why"] = got[c["series"]]
            c["timing_at"], c["timing_model"] = zs(now), TIMING_MODEL
        else:
            c["timing_err"] = err or "no call in the reply"
    log(f"timing check: asked {len(ask)} series, ${cost:.2f}"
        + (f"; FAILED {err}" if err else "") + "; "
        + ", ".join(f"{c['series']} {c.get('timing') or 'unchecked'}" for c in ask))
    return cost


def mark_emailed(series, day: str) -> None:
    """The daily email showed these series (send_cheap_report.py, after a
    send): they are NEW no more."""
    if not series:
        return
    try:
        st, _ = load_series_state(strict=True)
        for s in series:
            st["seen"].setdefault(s, {"first_seen": day}).setdefault("emailed", day)
        save_series_state(st)
    except (OSError, ValueError) as e:
        log(f"! {SERIES_FILE} not marked emailed ({e!r})")


def decide(a) -> int:
    """--approve / --reject: Jack's call on a series."""
    now = datetime.now(timezone.utc)
    if a.approve and a.reject:
        log("! --approve and --reject together: one at a time")
        return 1
    if a.cap_usd is not None and not (a.approve and a.cap_usd > 0):
        log("! --cap-usd goes with --approve, above 0")
        return 1
    if a.market_usd is not None and not (a.approve and 0 < a.market_usd <= imm.CHEAP_MAX_USD):
        log(f"! --market-usd goes with --approve, above 0 and at most ${imm.CHEAP_MAX_USD:,.0f} (the bot's own limit)")
        return 1
    try:
        st, _ = load_series_state(strict=True)
    except (OSError, ValueError) as e:
        log(f"! {SERIES_FILE} unreadable ({e!r}): fix or remove it first")
        return 1
    names = [s.strip().upper() for s in (a.approve or a.reject).split(",") if s.strip()]
    for s in names:
        if a.approve:
            st["approved"][s] = {"at": zs(now), "note": a.why}
            if a.cap_usd is not None:
                st["approved"][s]["cap_usd"] = a.cap_usd
            if a.market_usd is not None:
                st["approved"][s].update(market_usd=a.market_usd, market_from=zs(now))
            st["rejected"].pop(s, None)
            p = pat_match(s, REJECTED_1108)
            log(f"approved {s} for the cheap-side books"
                + (f", ${a.cap_usd:,.0f} at most if every rung fills" if a.cap_usd is not None else "")
                + (f", up to ${a.market_usd:,.0f} a market from its next program" if a.market_usd is not None else "")
                + (f" (over the 11/08 review: {REJECTED_1108[p]})" if p else ""))
        else:
            st["rejected"][s] = {"at": zs(now), "why": a.why}
            st["approved"].pop(s, None)
            log(f"rejected {s}" + (f": {a.why}" if a.why else ""))
    save_series_state(st)
    if a.reject:
        path = imm.cheap_path()
        try:
            with open(path, encoding="utf-8") as fh:
                cur = json.load(fh) or {}
        except (OSError, ValueError):
            cur = {}
        L = cur.get("markets") or {}
        gone = sorted(t for t in L if series_of(t) in names)
        if gone:
            cur["markets"] = {t: e for t, e in L.items() if t not in gone}
            cur["last_write"] = f"cheap_scan.py --reject {now.strftime('%Y-%m-%dT%H:%MZ')}: {','.join(names)}"
            after = {t: {k: v.get(k) for k in ("side", "px", "size", "stop")} for t, v in cur["markets"].items()}
            write_list(path, cur, after, now)
            log(f"delisted {len(gone)}: {gone[:8]}")
        return 0
    if a.write:
        return scan(a)
    log("the hourly scan (:25) lists its paying markets; --write lists them now")
    return 0


def discover_split(d):
    """(cands, new, old, out_new) from a discover.json dict: the series to show
    (those the timing check passed or did not check), the new and the waiting
    ones among them, and the timing check's new left-outs (sudden / soon),
    named once, in the email that first has them. The text section below and
    the HTML email (send_cheap_report.discover_html) both use it."""
    allc = (d or {}).get("candidates") or []
    out = [c for c in allc if c.get("timing") in TIMING_LABELS and c["timing"] not in TIMING_PASS]
    cands = [c for c in allc if c not in out]
    return (cands, [c for c in cands if c.get("new")], [c for c in cands if not c.get("new")],
            [c for c in out if c.get("new")])


def render_discover(d, now):
    """(lines, n_new): the daily email's new-series section from a
    discover.json dict (None: the check did not run)."""
    if not d:
        return (["", "NEW FAR-DATED SERIES: the daily check did not run "
                     "(run-logs/cheap-scan/discover.json missing)."], 0)
    cands, new, old, out_new = discover_split(d)
    age_h = (now - ts(d["at"])).total_seconds() / 3600
    head = (f"NEW FAR-DATED SERIES FOR YOU TO APPROVE: {len(new)} new, {len(old)} still waiting"
            + (f", {len(out_new)} left out as able to settle soon" if out_new else "")
            + f" (checked {d['at'][:16].replace('T', ' ')}Z: {d.get('books', 0):,} far books outside the list's "
              f"{len(d.get('watching') or [])} series)")
    if age_h > 26:
        head += f" -- STALE, {age_h:.0f}h old"
    lines = ["", head + ":"]
    if not cands:
        lines.append(f"  none: no other series has a far-dated market where a 1-2c rung projects "
                     f"${d.get('bar', 1.1):.2f} by its program end at ${d.get('max_usd', 50):g} a market"
                     + (", and that the timing check passes." if out_new else "."))
    for c in new:
        hz = c["horizon_min"][:10] + (f" to {c['horizon_max'][:10]}" if c["horizon_max"][:10] != c["horizon_min"][:10]
                                      else "")
        more = "".join([f"; {c['yours']} more with your orders there" if c.get("yours") else "",
                        f"; {c['bot_more']} more the bot already earns on" if c.get("bot_more") else ""])
        lines.append(f"  NEW {c['series']} -- {c['title']} [{c['category'] or '?'}]")
        lines.append(f"      {c['n_list']} market(s) pay: ${c['usd_day']:.2f}/day modelled, ${c['risk']:,.0f} if "
                     f"every rung fills, ${c['proj']:.2f} by the program end {c['program_end'][:10]}; Kalshi "
                     f"dates it {hz}{more}")
        if c.get("timing"):
            lines.append(f"      Timing check: {c['timing'].upper()} -- {c.get('timing_why') or '-'}")
        else:
            lines.append(f"      Timing check: NOT CHECKED ({c.get('timing_err') or 'no call'}) -- judge it yourself")
        if c.get("early"):
            lines.append(f"      Kalshi on an early close: \"{c['early']}\"")
        for x in c["top"][:3]:
            lines.append(f"      {x['ticker']} ({x['sub']}): {x['side'].upper()} bid {x['px']}c x{x['size']:,}, "
                         f"{x['share'] * 100:.0f}% of its side, ${x['usd_day']:.2f}/day")
    for c in old[:10]:
        lines.append(f"  waiting since {c['first_seen'][:10]}: {c['series']} -- {c['title'][:60]}: "
                     f"{c['n_list']} pay ${c['usd_day']:.2f}/day")
    if len(old) > 10:
        lines.append(f"  ... and {len(old) - 10} more (run-logs/cheap-scan/discover.json)")
    if out_new:
        lines.append("  Left out by the timing check (it can settle before 6 months; say \"approve <series>\" "
                     "to overrule): " + "; ".join(
                         f"{c['series']} -- {c['title'][:50]} ({c['timing']}: {c.get('timing_why') or '-'}; "
                         f"${c['usd_day']:.2f}/day)" for c in out_new))
    if cands or out_new:
        lines.append("  Could it settle tomorrow -- a proof, an announcement, a signing, a transfer? Then it "
                     "is not truly far (your 11/08 call on KXPNP, P vs NP before 2028). A headless Claude "
                     "makes that call first (scheduled / slow pass, sudden / soon are left out); Kalshi's "
                     "dates and its early-close flag cannot. To quote one, tell Claude \"approve <series> for "
                     "the cheap-side books\"; to stop seeing it, \"reject <series>\" (cheap_scan.py --approve "
                     "/ --reject).")
    return lines, len(new)


if __name__ == "__main__":
    sys.exit(main())
