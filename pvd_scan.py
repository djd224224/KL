#!/usr/bin/env python3
"""Post-vote dead-book SCANNER (Jack 2026-11-05: "make sure to be ready to
start quoting if these markets are relit overnight, or new similar markets are
launched overnight. same approach as today. quote markets based on ROI, be
careful to make sure they can surpass the $1 threshold, have an accompanying
dashboard").

Each run (Windows task "KL pvd-scan", every 15 min):
  1. reads Kalshi's active LIQUIDITY programs and keeps election-family markets
     (incentive_mm.election_series, not blocklisted) whose verified voting day
     has passed (election_cutoff_utc) -- the markets the family stands down --
     and that are either
       * RELIT: listed in post_vote_dead_books.json, with a program running
         past the listed stop (a new period: the $1 threshold counts from 0), or
       * NEW: not listed, on a program that started after NEW_SINCE (default
         2026-11-04T06:00Z, after the 05:40Z wave Jack's list was cut from --
         markets dropped from that wave by hand stay dropped until relit);
  2. re-reads each one's book (our own orders netted out) and last trade and
     scores it the way the 11/04 list was built:
       * kind: dead (touch 30c+ wide) or live;
       * decided side (last >= 90c -> the bid, <= 10c -> the ask): no cushion,
         2-99c, an ask from 1c on a wave whose band starts there; other
         sides 3-97c and a cushion off the last trade (dead 2c,
         live 5c) -- the bot's pvd_guard_quotes rules;
       * one rung a side at the book's reference; our share by the bot's
         estimate_reward_share; pool $/day from the program;
       * SIZE: full size from the start, to bank early and overnight while
         fills are few (Jack 2026-11-05): 120 a side on dead books, 80 on live
         books, 300 on a decided side. A market that cannot project BAR ($1.10)
         by its program end even at those sizes is NOT listed;
       * ROI = projected $/day / collateral if filled; added best ROI first
         while the scan-added collateral stays within BUDGET ($60k);
  3. writes the list atomically (the bot hot-loads it at its next 10-min
     universe refresh) and run-logs/pvd-scan/last_scan.json for the dashboard.
Listed markets inside their current period are never touched (the hand tuning
stands). Nothing is removed; every entry stops at its own program end.

    python pvd_scan.py            # dry run: prints what it would do
    python pvd_scan.py --write    # writes the list (the task runs this)
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os

# A reader (the bot, a wave dashboard) holding the target makes os.replace fail on Windows;
# 40 wave passes lost their list write that way by 11/25 (Jack 2026-11-25: "Yes, add the retry").
from replace_retry import replace_retry  # noqa: E402
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import requests

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
LOG_DIR = os.path.join(HERE, "run-logs", "incentive-mm")
LIST = os.path.join(LOG_DIR, "post_vote_dead_books.json")
OUT_DIR = os.path.join(HERE, "run-logs", "pvd-scan")
os.makedirs(OUT_DIR, exist_ok=True)
LOCK = os.path.join(OUT_DIR, "scan.lock")
LAST = os.path.join(OUT_DIR, "last_scan.json")
PUBLIC = "https://api.elections.kalshi.com/trade-api/v2"

# projected $ per program period. $1.10 = the bot's general payout bar (f0f0941, Jack
# 2026-11-05 "lower general bar to 1.1"); Kalshi has paid ~1.15x the estimate.
# Jack 2026-11-05 for overnight: "if you arent sure, bias towards quoting it" (was $1.30).
BAR = float(os.environ.get("PVD_SCAN_BAR", "1.10"))
# $ at risk if every scan-added rung fills, best ROI first. $60k (was $45k), leaning toward
# quoting overnight; a 24h what-if at full size had 1,161 markets clear $1.30 ($224k at
# risk): $45k took 473 (~$4.6k/day est), $60k 548 (~$5.2k/day), $75k 621 (~$5.6k/day).
BUDGET = float(os.environ.get("PVD_SCAN_BUDGET", "60000"))
# (Kalshi reserves no cash for resting orders -- each only has to be fundable
# when placed -- so this caps exposure, not cash. The 11/04 list rested ~$43k.)
# PER-WAVE BUDGET (2026-11-14, Jack "Yes, do them" on the market-wave skill update): BUDGET
# counts EVERY wave's live scan adds, so once other waves held $691k a new wave on the
# shared $300k + its own +$50-100k listed nothing (the crypto wave at +$100k: "213 over
# budget"; an overnight auto wave at +$50k would have listed 0). A registry wave's scan
# (pvd_waves.py scan_cmd) also passes its own budget and series: a market over BUDGET is
# still taken while the wave's OWN live listings stay within OWN_BUDGET. 0 = off.
OWN_BUDGET = float(os.environ.get("PVD_SCAN_OWN_BUDGET", "0") or 0)
# NO SHARED SCAN BUDGET (Jack 2026-12-12: "why not just remove the 300k budget then", after "should i raise the 300k scan budget? what is its purpose since i have other budgets"):
# a wave's scan (OWN_BUDGET > 0) takes a market only while its OWN live listings stay within
# OWN_BUDGET; the shared BUDGET across every wave no longer admits one past it. BUDGET still caps
# the election mode (no own budget), which is off (NO POST-VOTE QUOTING).
OWN_SERIES = tuple(x.strip() for x in (os.environ.get("PVD_SCAN_OWN_SERIES") or "").split(",") if x.strip())
NEW_SINCE = datetime.fromisoformat(os.environ.get("PVD_SCAN_NEW_SINCE", "2026-11-04T06:00:00+00:00"))
# DRY-RUN what-if only: project every candidate over this many hours (a fresh
# relit period) instead of its real time left. Ignored with --write.
SIM_HOURS = float(os.environ.get("PVD_SCAN_SIM_HOURS", "0") or 0)
# ANY-WAVE mode (the market-wave playbook, KL/.claude/skills/market-wave): set by
# flags; the defaults are the election behavior the "KL pvd-scan" task runs.
SERIES_PREFIXES = None   # --series KXFOO,KXBAR: membership by series prefix, not election_series
VOTE_CHECK = True        # --no-vote-check: don't require a verified voting day in the past
# NO POST-VOTE QUOTING (Jack 2026-12-12: "Yes fix it. no more post-vote quoting", after this
# election mode held two local races as "past their voting day" from midnight ET ON that day,
# polls still open: Laredo's mayor runoff and Central, LA's mayor). The election mode -- no
# --series, no --no-vote-check: the "KL pvd-scan" task -- listed markets AFTER their vote for the
# post-vote dead books (2026-11-05); it now lists nothing and exits at once. The bot holds the same
# line (incentive_mm PVD_POST_VOTE: no list entry quotes an election market past its voting-day
# cutoff). PVD_SCAN_POST_VOTE=1 restores this mode.
POST_VOTE = os.environ.get("PVD_SCAN_POST_VOTE", "0").strip() == "1"
STOP_CAP = None          # --stop-cap ISO: no entry stops later than this (e.g. before a game / release)
REPORT = None            # --report PATH: every scored market + skip counts, JSON + CSV
# LEFT OUT, BY NAME (Jack 2026-12-08, of "RELIGHT: 1 event (2 mkts) listed (~$1/day), 43 mkts denied":
# "which 43 denied? says 42 under the bar...is that based on previous resting size? whats needed to
# get it over the bar?", then "yes fix both"). The alert had only the scan's counts. A registry
# wave's --write pass (pvd_waves.py sets PVD_SCAN_LEFT_OUT) now writes every market it left out to
# that file each pass -- why, its book, the most the wave would list it at and what that projects in
# the hours LEFT in its period, the orders ahead of it, and the size that would clear the bar (or
# that none does) -- for relight_watch.py and wave_alert.py to name them. "Off on purpose" (every
# side it could quote capped at 0 by the wave's own --side-cap, e.g. KXJEFFRIESFIRST:0:0) is its own
# reason now, not "under bar": no size changes it.
LEFT_OUT = os.environ.get("PVD_SCAN_LEFT_OUT", "").strip() or None
LEFT_OUT_CLEARS_SEC = float(os.environ.get("PVD_SCAN_LEFT_OUT_SEC", "20") or 20)   # "what clears": a pass's time
LEFT_OUT_TOP_MULT = 4096.0   # ...searched up to this multiple of the bank max; past it "no size clears it"
GO_LIVE = "2026-11-04T13:49:12Z"   # the 11/04 list went live: entries without period_start date from it
DEAD_SIZE = int(os.environ.get("PVD_SCAN_DEAD_SIZE", "120"))       # a side, dead books
LIVE_SIZE = int(os.environ.get("PVD_SCAN_LIVE_SIZE", "80"))        # a side, live books
DECIDED_SIZE = int(os.environ.get("PVD_SCAN_DECIDED_SIZE", "300"))  # the decided side (winner's bid / loser's ask)
CUSH = {"dead": 2, "live": 5}
# CHEAP SIDES AT THE WAVE'S SIZE (Jack 2026-11-11: "should quote larger size if <=5c,
# otherwise if still under the $1.1 bar then yes dont quote it"): a registry wave's
# tune rests a side whose fill ties up <= C c a contract (a bid at its price, an ask at
# 100 - its price) at X x the listing size (its --cheap-tiers; default 2:10,5:5), but
# the scan judged the $1.10 bar at the flat listing size -- so a market whose cheap
# side would clear it was never listed (11/11: 57 "under bar" on w1111-elec2028).
# With PVD_SCAN_CHEAP_TIERS set (pvd_waves.py scan_cmd passes the wave's own tiers), a
# market under the bar at the flat size is scored again with its cheap sides at the
# tier size; it lists if THAT clears the bar, and is left out if it still does not.
# The entry keeps the flat size: the tune sizes its cheap sides (and drops a side out of
# the cheap zone back to the size). Its collateral is counted at the tier size.
# PVD_SCAN_TIER_SKIP: series / tickers the wave pins (no tiers there).
CHEAP_TIERS = sorted((float(c), float(x)) for c, x in (
    p.split(":") for p in os.environ.get("PVD_SCAN_CHEAP_TIERS", "").split(",") if ":" in p))
TIER_SKIP = {s.strip() for s in os.environ.get("PVD_SCAN_TIER_SKIP", "").split(",") if s.strip()}
# ...AND A SERIES' OWN TIERS (Jack 2026-11-28 on KXPRESSTATE's relight: "30x <=5c, 20x 5-15c,
# 10x 15-30c, x1 30+", the rest of w1111-elec2028 on the wave's tiers). The tune rests a side of a
# series with its own --series-tier SERIES:SIDE:C:X list at the first of THOSE tiers that fits, then
# the wave's --cheap-tiers; the scan judged it at the wave's tiers alone, so it would list a
# KXPRESSTATE market on a 5-7.5c bid at x60 that rests x20. PVD_SCAN_SERIES_TIERS (scan_cmd passes
# the group's --series-tier values, comma-joined): {(series, "bid" / "ask"): [(C, X), ...]}.
SERIES_TIERS = {}
for _p in os.environ.get("PVD_SCAN_SERIES_TIERS", "").split(","):
    if _p.count(":") == 3:
        _s, _sd, _c, _x = (q.strip() for q in _p.split(":"))
        SERIES_TIERS.setdefault((_s, _sd), []).append((float(_c), float(_x)))
for _v in SERIES_TIERS.values():
    _v.sort()
# ...AND THE SIZES AS THE TUNE RESTS THEM (Jack 2026-11-25: "yes fix the scan"). The tune rests a
# side whose touch ties up >= C c a contract at N (its --side-cap SERIES:C:N: elec2028 ALL:90.01:300,
# its Jeffries and w1111-w28's KXTRUMPNOMNUM at 0), whatever the size or multiple, and picks a
# side's cheap tier by its /markets touch to 0.1c. The scan judged every side at the bank max x
# tier x multiple, tiered off a book floored to the cent: on 11/25 the 28 elec2028 strikes it sized
# up to x1.25-x2.5 were modelled at $1.11-1.30 each with their 92-99c YES asks at 375-750 (the tune
# rests 300) and two 5.1-5.4c bids at the <= 5c tier (x15; the tune: x6.75); an hour after the
# bank step, 14 of the 26 judged projected under $1 ($0.64-0.97). Now every size the scan judges
# is capped as the tune caps it (cap_for), its tiers read the touch's own price (touch_costs), and
# a side capped at 0 earns nothing in the model. PVD_SCAN_SIDE_CAPS: scan_cmd passes the group's
# --side-cap values, in order (the first that matches a side holds it, as in the tune; a market's
# own TICKER:C:N before any series' or ALL cap, at exactly N, then ALL.ask:C:N / SERIES.ask:C:N, that
# one side's own cap on every such market).
SIDE_CAPS = [(s.strip(), float(c), int(float(n))) for s, c, n in (
    p.split(":") for p in os.environ.get("PVD_SCAN_SIDE_CAPS", "").split(",") if p.count(":") == 2)]
# ...JUDGED AT THE WAVE'S OWN PRICES TOO: a side was "quotable" only at 3-97c and its
# kind's cushion (dead 2c / live 5c) off the last trade, so a 1-2c long-shot side --
# the cheap side the tiers size up -- never counted (11/11: 195 "no quotable side" on
# w1111-elec2028), while the wave's tune rests 1-99c and follows the book (cushion 0).
# scan_cmd passes the wave's --price-min / --price-max / --cushion / --follow-book.
BAND_LO = int(os.environ.get("PVD_SCAN_PRICE_MIN", "3"))
BAND_HI = int(os.environ.get("PVD_SCAN_PRICE_MAX", "97"))
WAVE_CUSHION = (int(os.environ["PVD_SCAN_CUSHION"]) if os.environ.get("PVD_SCAN_CUSHION", "") != ""
                else None)
WAVE_FOLLOW_BOOK = os.environ.get("PVD_SCAN_FOLLOW_BOOK", "") == "1"
# SIZE-UP TO THE BAR (Jack 2026-11-18, the w1113-fxmetals relight: "1.5-3x the size"): 211
# new FX strikes, walled at ~80k contracts a side by other makers, were "under bar" at the
# wave's 1,000 a side (its 200 x the 5x cheap tier): 1-1.5% of a $17.57/day pool, ~$0.70 by
# the period end, and most cleared at 1.5-3x that. With PVD_SCAN_MAX_MULT above 1 (the
# wave's "scan_max_mult"; pvd_waves.py scan_cmd sets these three), a market still under the
# bar after the cheap tiers is judged again at PVD_SCAN_MULT_BASE -- the wave's --bank-max,
# the size its tune's bank step rests a market that can't bank at the flat size, which is
# every market under the bar -- with the cheap tiers, then at quarter-step multiples of that
# up to PVD_SCAN_MAX_MULT; the first that clears the bar is the market's multiple. --write
# puts a multiple above 1 into the wave's multiples file (PVD_SCAN_MULT_FILE, its tune's
# --size-mult-file: the tune rests the market at the bank max x the multiple, the cheap
# tiers on top), never lowering one and never lifting an off (0). Its collateral counts at
# that size. No multiples file: no size-up (the tune would have no way to rest it).
MULT_FILE = os.environ.get("PVD_SCAN_MULT_FILE", "").strip() or None
# HELD MARKETS RELIST (Jack 2026-12-02: "it should have relisted and it should be unwinding", of
# KXRPRESPRIMARY-28IA-BDON, short 200 at 2c, skipped at the 05:00Z relight -- its 1c bid and 98c ask
# earn nothing under the wave's caps -- so it fell off the list and nothing closed it): a market the
# account holds a position in is relisted whenever its program runs, under the bar or with no
# quotable side, and never charged to the budget, so the waves' unwind keeps closing it.
# {ticker: contracts (YES +, NO -)}, read each run (held_positions); PVD_SCAN_HELD_RELIST=0 = off.
HELD_RELIST = os.environ.get("PVD_SCAN_HELD_RELIST", "1").strip() != "0"
HELD: dict = {}
# OFFS END AT THE RELIGHT (Jack 2026-12-04, on 46 KXDPRESPRIMARY markets relit at the 12/04 05:00Z
# renewal still off by a 0 the multiples file had held since 11/27 or earlier, no one knew why:
# "i thought every new wave is fresh", then "Yes, do both" -- offs end at each relight by default,
# and lift the 46): a 0 in the wave's multiples file used to carry into every later period ("an
# off stays off"), and the tune's pin recorded the relit entry's 0 sides as its pre_off, so even a
# lift brought back 0 a side. Now a market listed for a NEW period (relit, or new to the list --
# not the same program running past its stop) whose multiples-file value is 0 has the 0 dropped
# (x1: judged afresh, sized up to the bar like any market that ended at x1), and its entry starts
# without the old entry's 0 sides (the tune's side cap and twin block re-judge them every run).
# The pace-off (the tune's, per period) is not in the file and is untouched. A market or series
# on the wave's "keep_off" list (`pvd_waves.py set NAME keep_off T1,T2` -- Jack's "keep them off")
# keeps its 0. PVD_SCAN_OFFS_FILE = the multiples file (pvd_waves.py scan_cmd: the main group's
# --size-mult-file), PVD_SCAN_KEEP_OFF = "TICKER-or-SERIES,...", PVD_SCAN_OFFS_END=0 = off.
OFFS_END = os.environ.get("PVD_SCAN_OFFS_END", "1").strip() != "0"
OFFS_FILE = os.environ.get("PVD_SCAN_OFFS_FILE", "").strip() or None
KEEP_OFF = {s.strip() for s in os.environ.get("PVD_SCAN_KEEP_OFF", "").split(",") if s.strip()}
# A WAVE OF NAMED EVENTS (Jack 2026-12-17: "KX30YRRATEEVENT-13JAN271315, KX2YRRATEEVENT-13JAN270845,
# why isnt it quoting? quote these with a fair"): the wave's "events" (`pvd_waves.py set NAME events
# E1,E2`) -> PVD_SCAN_EVENTS: only markets of those Kalshi events are candidates, every period; the
# series' other events are left to their own call. Empty = every event of the wave's series.
EVENTS = {s.strip().upper() for s in os.environ.get("PVD_SCAN_EVENTS", "").split(",") if s.strip()}


def in_events(t: str) -> bool:
    """A market of one of the wave's named events (EVENTS), or any market with none named."""
    return not EVENTS or any(t.startswith(e + "-") for e in EVENTS)


# A SERIES ANOTHER WAVE NAMES IS THAT WAVE'S (2026-12-22, Jack: "All presidential elections winner
# (person) should quote as part of market wave"): --series and OWN_SERIES match by PREFIX, while the
# tune, the page and the multiples go by the exact name. w1111-elec2028's KXPRESSTATE would have
# listed KXPRESSTATEPERSON's 140 markets ahead of their own wave (it runs first), judged at its own
# tiers (x60 at 5-7.5c) and charged to its budget, and no tune would have touched them.
# PVD_SCAN_OTHER_SERIES (pvd_waves.py scan_cmd: every series the registry's OTHER waves name, on or
# off, that one of this wave's names is a prefix of) is never this scan's, by exact name.
OTHER_SERIES = frozenset(s.strip() for s in os.environ.get("PVD_SCAN_OTHER_SERIES", "").split(",") if s.strip())


def by_prefix(series: str, prefixes) -> bool:
    """A series one of these --series / OWN_SERIES names takes: by prefix, never one another
    registry wave names (OTHER_SERIES)."""
    return series not in OTHER_SERIES and series.startswith(tuple(prefixes))
MAX_MULT = float(os.environ.get("PVD_SCAN_MAX_MULT", "1") or 1) if MULT_FILE else 1.0
MULT_BASE = int(float(os.environ.get("PVD_SCAN_MULT_BASE", "0") or 0))
# ...AND PAST IT, UP TO $X A MARKET, FOR A NAMED SERIES (Jack 2026-12-04, on the 150 KXDPRESPRIMARY
# long shots denied at the 12/04 05:00Z renewal: "democratic primaries quote up to $1k per market").
# Their only quotable side is a 1-5c YES bid behind a median 660k-contract wall; at the wave's x2.5
# (300 x the x15 tier x 2.5 = 11,250) they projected $0.37 for the week, and clearing $1.10 took
# ~5-10x the bank max (~31k contracts, ~$979). PVD_SCAN_USD_MAX "SERIES:USD,..." (the wave's
# "scan_usd_max", pvd_waves.py scan_cmd): a market of such a series still under the bar at the
# wave's scan_max_mult (or above its carry) keeps stepping up by quarter steps while its sides cost
# at most USD at the touch (a bid's price x its size + an ask's 100 - price x its size, as the
# tune's --cap-usd counts), to USD_MULT_CEIL at most; the first that clears lists it, and the
# multiple goes into the multiples file like any other. Still under at USD: left out. Needs the
# multiples file, as the size-up does.
USD_MAX = {s.strip(): float(u) for s, u in (
    p.split(":") for p in os.environ.get("PVD_SCAN_USD_MAX", "").split(",") if p.count(":") == 1)
    if s.strip() and float(u) > 0} if MULT_FILE else {}
USD_MULT_CEIL = float(os.environ.get("PVD_SCAN_USD_MULT_CEIL", "40") or 40)
# ...AND A MARKET ON THE WAVE'S HARD $ FILE AT THE LEVEL ITS TUNE LISTS IT AT (Jack 2026-12-06, on the
# 2028 wave's D primaries the 12/11 renewal would leave dark -- judged at no more than the $1,000
# scan_usd_max while the tune lists them at $1,500 and steps them to $2,500: "why deny them based on
# $1k when they step up to 2.5k in actuality", then "yes, build it. raise to 1.5k"). The tune's
# --cap-usd-file-hard cuts a market on the file to its file $ every run, and with --cap-usd-step lists
# a stepped one AT its level ("lvl" in its usd_cap), a level that carries into the next period. So:
#   * its $ step past scan_max_mult (USD_MAX above) goes up to the larger of its series' scan_usd_max
#     and its file $ (a ticker's over its series', as the tune reads the file);
#   * a market with a hard level of its own is judged AT that level, both sides in proportion as the
#     tune sizes it, whatever a smaller size would do: the tune lists it there;
#   * listed for a new period on that judgment, its entry keeps the level (lvl, lvl_at, lvl_why,
#     steps, cap). Until now the scan wrote a relit market a fresh entry without it, so no stepped
#     level ever reached its next period. A held market relisted under the bar does not keep it.
# PVD_SCAN_CAP_FILE = the wave's --cap-usd-file when its tune has --cap-usd > 0 and
# --cap-usd-file-hard, PVD_SCAN_CAP_STEP=1 when it steps (--cap-usd-step > 0; levels count only
# then), both from pvd_waves.py scan_cmd. Off: PVD_SCAN_CAP_LEVEL=0, or the tune's PVD_CAP_USD=0.
CAP_FILE = (os.environ.get("PVD_SCAN_CAP_FILE", "").strip() or None) if (
    os.environ.get("PVD_SCAN_CAP_LEVEL", "1").strip() != "0"
    and os.environ.get("PVD_CAP_USD", "1").strip().lower() not in ("0", "off", "false", "no")) else None
CAP_STEP = os.environ.get("PVD_SCAN_CAP_STEP", "").strip() == "1"
# ...AND A MARKET WITH NO LEVEL OF ITS OWN AT ITS FILE $ (HARD $ FILE, AT THE CUT; Jack 2026-12-08:
# "Fix the scan"). The tune cuts every market on the hard file to its file $ by the touch on every
# run (min(its listing, file $); a stepped one lists AT its level, above). The scan judged and
# counted such a market at the size above that -- its relight carry or size-up -- so at the 12/08
# 20:01 ET crypto relight 136 new BTC strikes were judged at 7,500 a side (x5 the 1,500 base), ~$6.5k
# each: 61 filled the wave's own $400k budget and 75 were held over budget, while the tune listed
# the 61 at ~2,600 a side ($2,250, ~$137k). Now:
#   * a market on the hard file with no hard level is judged and counted at most at its file $, both
#     sides cut in proportion by the touch as the tune cuts it (never under 2; a 0 stays 0). The
#     multiple it was carried or sized to is written as before: the tune multiplies, then cuts;
#   * a live entry the tune cuts by its listing (usd_cap "hard", with its file $ "cap") counts toward
#     the budgets at no more than that $ (or its stepped level where higher): entry_coll. An entry
#     written before this holds the size it was judged at.
# Off: PVD_SCAN_HARD_CUT=0 (also off with PVD_SCAN_CAP_LEVEL=0 or the tune's PVD_CAP_USD=0).
HARD_CUT = (os.environ.get("PVD_SCAN_HARD_CUT", "1").strip() != "0"
            and os.environ.get("PVD_SCAN_CAP_LEVEL", "1").strip() != "0"
            and os.environ.get("PVD_CAP_USD", "1").strip().lower() not in ("0", "off", "false", "no"))
LVL_KEYS = ("lvl", "lvl_at", "lvl_why", "steps", "cap")      # what the tune carries of a hard level
# ...WITH EACH SIDE AT THE SIZE THE TUNE RESTS IT (Jack 2026-12-04: "the scan checks each wave at
# the size it actually quotes"). Two of the tune's per-side multiples sit on top of the tiers and
# the market's multiple, and the scan judged without them:
#   * --side-mult-file (PVD_SCAN_SIDE_MULT_FILE; pvd_waves.py scan_cmd passes it): {ticker: {"bid":
#     X, "ask": Y}} -- that side rests X x its size, a side cap's N >= 1 at N x X, a 0 stays 0.
#     w1111-elec2028's D primaries bid x2-9 there (Jack 2026-11-27: "raise bids 2x, asks by 1.25"),
#     so the 12/04 $1k-a-market size-up above listed bids that rest up to ~$4,200 at the touch.
#   * --cost-mult SERIES:SIDE:C:M (PVD_SCAN_COST_MULT, comma-joined): a side whose touch costs
#     <= C c rests as if its market's multiple were M, never below its own (Jack 2026-11-26: "5x
#     only on 1c though", KXRPRESPRIMARY bids).
# The bar, the $ max and the collateral count them; PVD_SIDE_MULT=0 / PVD_COST_MULT=0 (the tune's
# off switches) turn them off here too.


def _switched_off(env: str) -> bool:
    return os.environ.get(env, "1").strip().lower() in ("0", "off", "false", "no")


def load_side_mults(path) -> dict:
    """{ticker: (bid X, ask X)} from a tune --side-mult-file, read as the tune reads it (a side
    missing, 0 or 1 is x1; a "_" key is a note). Unreadable: none, as the tune rests none."""
    out: dict = {}
    if not path or _switched_off("PVD_SIDE_MULT"):
        return out
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh) or {}
        for k, v in d.items():
            if str(k).startswith("_") or not isinstance(v, dict):
                continue
            xs = tuple(float(v[s]) if v.get(s) is not None and float(v[s]) > 0 else 1.0 for s in ("bid", "ask"))
            if xs != (1.0, 1.0):
                out[str(k)] = xs
    except (OSError, ValueError, TypeError, AttributeError):
        return {}
    return out


SIDE_MULTS = load_side_mults(os.environ.get("PVD_SCAN_SIDE_MULT_FILE", "").strip() or None)
COST_MULTS = {} if _switched_off("PVD_COST_MULT") else {
    (ss.strip(), sd.strip()): (float(cc), float(mm)) for ss, sd, cc, mm in (
        p.split(":") for p in os.environ.get("PVD_SCAN_COST_MULT", "").split(",") if p.count(":") == 3)}


def cost_mult(series: str, side: str, cost) -> float:
    """The multiple a side of `series` rests as if its market had (--cost-mult) while its touch
    costs `cost` c; 0.0 with none."""
    cm = COST_MULTS.get((series, side))
    return cm[1] if cm and cost is not None and cost <= cm[0] else 0.0
MULT_STEP = 0.25
# RELIGHT CARRY (Jack 2026-11-23, ahead of the w1113-fxmetals relight of two new December
# events: "also on relights -- size based on where those events ended. update market-wave
# skill according to that"). Before it, every new period started over: a relit market kept
# its multiple in the multiples file but was JUDGED for listing at 1-2x (so a strike that had
# ended at x5 could be denied "under bar"), and a market new to the wave -- a new event of a
# listed series -- started at x1 and climbed back through the floor check for hours, while
# the last period's strikes of the same series had ended at a median x4.5-5 (GBP / JPY / MXN
# 11/22, AUD 11/15). Now, with PVD_SCAN_CARRY=1 (pvd_waves.py scan_cmd: on wherever the wave
# has a multiples file, `set NAME relight_carry off` to stop it, PVD_SCAN_CARRY=0 everywhere):
#   * a market the multiples file holds (above 1) starts at its own multiple: where it ended;
#   * a market new to the list starts where its SERIES' markets ended: the median multiple of
#     the series' last ended period on this list (markets on at its end; offs and pinned
#     markets don't count), matched on the cost of the market's cheaper quotable side by the
#     wave's cheap-tier edges and the 25c tier reach -- so bank max x tier x multiple carries
#     the size a side of that cost ended at -- or the series' median where that bucket has
#     fewer than CARRY_MIN_N markets; never above CARRY_MAX (the floor check's cap);
#   * a market that ended at x1 starts as it ended; one that ended OFF (a 0) starts afresh at
#     x1 -- its 0 ends at the relight (OFFS END, below) -- unless the wave keeps it off.
# The scan judges the bar AT the carried size (bank max x tier x carry; up to scan_max_mult
# above it if still under) and writes the multiple into the multiples file (never lowering
# one, never lifting an off); the bank step, the floor check and the tier reach go on from
# there. The bot's own first hour on a market (base size within 10c of its fair) is unchanged.
CARRY = os.environ.get("PVD_SCAN_CARRY", "") == "1"
CARRY_MIN_N = 5
CARRY_MAX = 5.0
CARRY_PERIOD_H = 12.0        # one "period": entries ending within this of the series' last ended stop
CARRY_REACH_C = 25.0         # the floor check's tier reach edge (pvd_wave_pace.TIER_REACH_MAX)


def tier_mult(cost: float, series: str = "", side: str = "") -> float:
    """The cheap-tier multiple for a side whose fill ties up `cost` c a contract: the series'
    own tiers for that side first (SERIES_TIERS), then the wave's -- the tune's order."""
    for c, x in SERIES_TIERS.get((series, side), []) + CHEAP_TIERS:
        if cost <= c:
            return x
    return 1.0


def cheap_cost(bid, ask):
    """What a contract of the cheaper side ties up (c): a bid its price, an ask 100 - its
    price; None with neither side."""
    xs = [float(c) for c in ((bid if bid else None), (100 - ask if ask else None)) if c is not None and c > 0]
    return min(xs) if xs else None


def carry_bucket(cost: float) -> float:
    """The cost bucket the relight carry matches on (its upper edge, c): the wave's cheap-tier
    edges, then the tier reach, then the rest (100)."""
    for e in sorted({c for c, _x in CHEAP_TIERS} | {CARRY_REACH_C}):
        if cost <= e:
            return e
    return 100.0


def _entry_cost(e: dict):
    """The cheaper side's cost on an entry's last touch the tune anchored on (else its book)."""
    tb = e.get("anchor_touch")
    if isinstance(tb, (list, tuple)) and len(tb) == 2:
        return cheap_cost(tb[0], tb[1])
    try:
        b, a = (float(x) for x in str(e.get("book") or "").split("x"))
        return cheap_cost(b, a)
    except ValueError:
        return None


def relight_carry(L: dict, now, mults: dict) -> dict:
    """RELIGHT CARRY: {series: {"stop", "all": (median, n), "b": {bucket: (median, n)}}} --
    where each series' markets on the list ended its last ended period (entries stopping
    within CARRY_PERIOD_H of the series' latest stop before now), at their multiples-file
    multiple (none = x1); offs (0) and pinned markets are left out."""
    import statistics
    ended = collections.defaultdict(list)
    for t, e in L.items():
        try:
            st = ts(e["stop"])
        except (KeyError, TypeError, ValueError):
            continue
        if st <= now:
            ended[t.split("-")[0]].append((st, t, e))
    out = {}
    for s, rows in ended.items():
        last = max(st for st, _t, _e in rows)
        xs, by = [], collections.defaultdict(list)
        for st, t, e in rows:
            if (last - st).total_seconds() > CARRY_PERIOD_H * 3600 or e.get("pinned"):
                continue
            m = float(mults.get(t, 1.0))
            if m <= 0:
                continue
            xs.append(m)
            c = _entry_cost(e)
            if c is not None:
                by[carry_bucket(c)].append(m)
        if xs:
            out[s] = {"stop": zs(last), "all": (statistics.median(xs), len(xs)),
                      "b": {k: (statistics.median(v), len(v)) for k, v in by.items()}}
    return out


def carry_for(t: str, L: dict, mults: dict, table: dict, cost) -> tuple:
    """(multiple, why) the relight carry starts market t at: its own multiple when the
    multiples file holds one above 1, its series' ended period when it is new to the list,
    else (1.0, None). An off (0) is never carried (the tune keeps it off)."""
    own = mults.get(t)
    if own is not None:
        own = float(own)
        return (own, f"its own x{own:g} where it ended") if own > 1.0 else (1.0, None)
    if t in L:
        return 1.0, None                        # ended at x1: starts at x1
    row = table.get(t.split("-")[0])
    if not row:
        return 1.0, None
    m, n, how = row["all"][0], row["all"][1], "every cost"
    if cost is not None:
        b = carry_bucket(cost)
        bm = row["b"].get(b)
        if bm and bm[1] >= CARRY_MIN_N:
            m, n, how = bm[0], bm[1], (f"a cheap side <= {b:g}c" if b < 100 else f"a cheap side over {CARRY_REACH_C:g}c")
    m = min(float(m), CARRY_MAX)
    if m <= 1.0:
        return 1.0, None
    return m, (f"{t.split('-')[0]}'s markets ended {row['stop'][:16]}Z at a median x{m:g} "
               f"({n} with {how})")


def own_cap(t: str, cost, side: str = ""):
    """N where the market's OWN cap (--side-cap TICKER:C:N) holds that side, or else an ALL.ask /
    SERIES.ask one (.bid alike; side: "bid" / "ask"): exactly N, no multiple or $ level moves it
    (pvd_wave_tune.py, A MARKET'S OWN SIDE CAP and ONE SIDE'S OWN CAP); None = none does."""
    if cost is None:
        return None
    every = {f"{s}.{side}" for s in ("ALL", "*", t.split("-")[0])} if side else set()
    return next((n for names in ({t}, every) for s, c, n in SIDE_CAPS if s in names and cost >= c), None)


def cap_for(t: str, cost, side: str = ""):
    """N where the wave's --side-cap SERIES:C:N holds a side whose touch ties up `cost` c a
    contract (its own TICKER:C:N first, then that side's ALL.ask / SERIES.ask, then the first cap
    that matches, as the tune takes them); None = not capped."""
    if cost is None:
        return None
    n = own_cap(t, cost, side)
    if n is not None:
        return n
    for s, c, n in SIDE_CAPS:
        if (s in ("ALL", "*") or t.split("-")[0] == s) and cost >= c:
            return n
    return None


def load_cap_file(path=None) -> dict:
    """The wave's hard $ file, {TICKER or SERIES: $X}, read as the tune reads it; {} off or unreadable."""
    path = CAP_FILE if path is None else path
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            return {str(k): float(v) for k, v in (json.load(fh) or {}).items() if float(v) > 0}
    except (OSError, ValueError, TypeError, AttributeError) as ex:
        log(f"! $ cap file {path} unreadable ({ex}): markets judged without their file $ or level")
        return {}


def hard_level(t: str, caps: dict, old) -> tuple:
    """(file $, level, record) for a market on the wave's hard $ file: its file $ (a ticker's over its
    series'), the level the tune lists it AT -- max(file $, the hard level its entry holds), when the
    wave steps -- or None, and that level's record as the tune carries it. (None, None, None) off it."""
    f = caps.get(t, caps.get(t.split("-")[0]))
    if f is None:
        return None, None, None
    uc = (old or {}).get("usd_cap")
    if not (CAP_STEP and isinstance(uc, dict) and uc.get("lvl") is not None
            and (uc.get("hard") or uc.get("cap") is not None)):
        return f, None, None                   # (an own-size or paced level ends with its period)
    try:
        lv = max(f, float(uc["lvl"]))
    except (TypeError, ValueError):
        return f, None, None
    return f, lv, {k: uc[k] for k in LVL_KEYS if k in uc}


def touch_costs(ob: dict, yb: int, nb: int) -> tuple:
    """(bid cost, ask cost) in c at the external touch, to 0.1c -- what the tune prices its
    cheap tiers and side caps on (its /markets touch: the best YES bid; 100 - the best YES ask
    = the best NO bid). incentive_mm.orderbook_levels floors a sub-penny book to the cent, so a
    5.4c bid read 5 here (the <= 5c tier) while the tune saw 5.4 (the <= 15c tier). Takes the
    best raw level inside the touch's own cent (yb / nb: the external best YES / NO bid, whole
    cents); the cent itself on a whole-cent book or a book without raw levels."""
    fp = (ob or {}).get("orderbook_fp") or {}

    def best(levels, cent):
        xs = []
        for p, q in levels or []:
            try:
                c, qq = round(float(p) * 100, 4), float(q)
            except (TypeError, ValueError):
                continue
            if qq > 0 and math.floor(c) == cent:
                xs.append(c)
        return max(xs) if xs else float(cent)
    return best(fp.get("yes_dollars"), yb), best(fp.get("no_dollars"), nb)

import imm_launcher_env                          # noqa: E402
imm_launcher_env.apply_launcher_keys()           # the bot's reward-estimate switch: one off switch for both
import incentive_mm as imm                      # noqa: E402  (reads only: membership, voting days, scoring)
import kalshi_reads                              # noqa: E402
import payout_floor                              # noqa: E402  (Kalshi's $0.01 minimum: bar_for)
import send_imm_new_programs as snp             # noqa: E402

# THE BOT'S MARKET $ CAP, IN THE SCAN (Jack 2026-12-18: "Yes", to "build the scan fix, so it judges
# and counts each market at no more than the bot's $2,500 cap"). The bot cuts every market's orders
# to MARKET_USD_CAP of adding cost, both sides together (incentive_mm.market_usd_cap, live since
# 12/10). The scan knew nothing of it: it judged a market for the bar, and charged the wave's budget,
# at the size its relight carry or size-up reached. At the 12/18 05:00Z relight of the 2028
# Democratic primaries a multiple earned on a 1-2c book (tier x15) met a 5-6c book (tier x60): ten
# markets were judged at 153k-346k contracts, $9k-$21k each, and held over the $2M budget, while
# the wave's live entries, charged $1,999,178, could add $1,409,394 at most. Now:
#   * a market whose judged sides would add more than the cap (a bid at its reference price, an ask
#     at 100 - its reference, as the budget counts them) is judged for the bar and counted at the
#     cap: both sides cut by one fraction, rounded down, as the bot cuts a flat market. One that
#     clears the bar only above the cap is left out, "under bar": the bot never rests that size.
#     Its multiple and the sizes it writes stay as they were (the tune multiplies, the bot cuts);
#   * "what clears" (LEFT OUT) is searched at the cut sizes, so it never names a size the bot
#     cannot rest;
#   * a live entry counts toward the budgets at no more than the cap (entry_coll), whenever written.
# The cap is the bot's own default / IMM_MARKET_USD_CAP as this process reads it (the launcher does
# not set it). PVD_SCAN_MARKET_CAP=N overrides it here; PVD_SCAN_MARKET_CAP=0 = off.
def _market_cap() -> float:
    bot = float(getattr(imm, "MARKET_USD_CAP", 0.0) or 0.0)
    raw = os.environ.get("PVD_SCAN_MARKET_CAP", "").strip()
    try:
        return max(0.0, float(raw)) if raw else max(0.0, bot)
    except ValueError:
        return max(0.0, bot)


MARKET_CAP = _market_cap()


def market_cap_of(t: str) -> float:
    """One market's cap: its series' own where the bot has one (incentive_mm.MARKET_USD_CAP_SERIES:
    $5,000 on the FX and Treasury *EVENT strikes, Jack 2026-12-18), else MARKET_CAP. 0 = off.
    PVD_SCAN_MARKET_CAP=N is N on every market."""
    if MARKET_CAP <= 0:
        return 0.0
    if os.environ.get("PVD_SCAN_MARKET_CAP", "").strip():
        return MARKET_CAP
    own = (getattr(imm, "MARKET_USD_CAP_SERIES", None) or {}).get((t or "").split("-")[0].upper())
    return MARKET_CAP if own is None else float(own)


def market_cut(sb: int, sa: int, cost_b, cost_a, cap: "float | None" = None):
    """(THE BOT'S MARKET $ CAP) ((bid, ask) as the bot rests them, the $ they would add uncut) when
    the two sides would add more than the cap; None when they fit or the cap is off. cost_b /
    cost_a: cents a contract (a bid's price, an ask's 100 - price), None for a side not quoted (left
    as it is, not counted). Both quoted sides are cut by one fraction and rounded down, as
    incentive_mm.market_usd_cap cuts a flat market's rungs."""
    cap = MARKET_CAP if cap is None else float(cap)
    add = ((sb * cost_b if cost_b is not None else 0.0) + (sa * cost_a if cost_a is not None else 0.0)) / 100.0
    if cap <= 0 or add <= cap + 1e-9:
        return None
    f = cap / add
    return ((int(math.floor(sb * f + 1e-9)) if cost_b is not None else sb,
             int(math.floor(sa * f + 1e-9)) if cost_a is not None else sa), add)

_loc = threading.local()


def news_driven_out(s: str) -> bool:
    """POLITICS: NEWS-DRIVEN OUT reaches the waves (Jack 2026-11-28: "Waves should also
    not include these"): a series out of the Politics family as news-driven or easily
    picked off (incentive_mm.politics_news_wave_out) is never listed -- not relit, not
    newly listed. Since 2026-11-30 (Jack: "the applicable markets shouldnt be part of
    waves anymore ... given the news risk") that is every series the Politics news
    rule covers -- a Politics auto member, or one with its evidence on file, its pause
    over or not. Entries it has now stay on the list: the bot reads them as off their
    wave, so a held one is still closed by the waves' unwind."""
    return imm.politics_news_wave_out(s) is not None


def log(msg: str) -> None:
    line = f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} {msg}"
    print(line, flush=True)
    with open(os.path.join(OUT_DIR, "scan.log"), "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def pget(path: str, params=None):
    """One read through kalshi_reads (11/06: Kalshi refused this box's unsigned list
    reads for over an hour): the /markets batches signed first, the order books
    public first, each with the other route behind it; None when both fail."""
    try:
        return kalshi_reads.read(path, params or {})
    except Exception:  # noqa: BLE001 -- the caller treats None as no read
        return None


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def zs(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def ref_px(levels: dict):
    acc = 0.0
    for px, q in sorted(levels.items(), key=lambda kv: -kv[0]):
        acc += q
        if acc >= 200:
            return px
    return None


def ref_limits(qb, qa):
    """A new entry's limits off its references when it has no last trade: whole cents, as the bot
    reads them (int()), so a sub-cent bid reference's limit is 1c (0.2c -> 1, never 0) and a sub-cent
    ask's 99c (99.8c -> 99)."""
    return int(math.ceil(qb - 1e-9)), int(math.floor(qa + 1e-9))


def exact_ref(ob: dict, own_x: list, side: str, target: float):
    """A side's exact reference in YES cents, our own orders netted out (the ask's is
    100 - the NO side's reference); None = the side never reaches it."""
    yx, nx = imm.orderbook_exact_levels(ob)
    lv = {}
    for px, q in (yx if side == "bid" else nx):
        k = round(float(px), 2)
        lv[k] = lv.get(k, 0.0) + float(q)
    for sd, ypx, rem in own_x:
        if sd == side:
            k = round(float(ypx) if side == "bid" else 100.0 - float(ypx), 2)
            if k in lv:
                lv[k] = max(0.0, lv[k] - float(rem))
    r = imm.exact_side_reference([[p, q] for p, q in lv.items() if q > 1e-9], target)
    if r is None:
        return None
    return r if side == "bid" else round(100.0 - r, 2)


def subcent_ref(ob: dict, own_x: list, side: str, target: float):
    """(WAVE SUB-CENT REFERENCE, Jack 2026-12-08: "Yes, build it") a side's exact reference on a
    book priced in tenths of a cent, our own orders netted out, for a side whose whole-cent
    reference is the 0c bucket (a bid) or 100c (an ask): the bid's YES price, or the ask's
    (100 - the NO side's reference), where the bot rests it (imm.pvd_subcent_ref_quotes). None
    with the bot's switch off (IMM_PVD_SUBCENT_REF) or at a price its guard does not admit
    (imm.pvd_subcent_ok: a bid 0.1c up to under 1c, an ask over 99c up to 99.9c)."""
    if imm.PVD_SUBCENT_REF_MODE != "on":
        return None
    px = exact_ref(ob, own_x, side, target)
    if px is None:
        return None
    tick = imm.PVD_SUBCENT_TICK
    if side == "bid":
        return px if tick - 1e-9 <= px < 1.0 else None
    return px if 99.0 < px <= 100.0 - tick + 1e-9 else None


def post_vote_off() -> bool:
    """True: this run is the election (post-vote) mode and NO POST-VOTE QUOTING holds."""
    return VOTE_CHECK and not POST_VOTE


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--series", help="comma-separated series PREFIXES (any-wave mode)")
    ap.add_argument("--no-vote-check", action="store_true",
                    help="skip the election past-the-vote requirement (needed outside elections)")
    ap.add_argument("--stop-cap", help="ISO time no entry may stop after (program end otherwise)")
    ap.add_argument("--new-since", help="ISO: unlisted markets count as new if their program started after this")
    ap.add_argument("--report", help="write the scored candidates to this .json (+ .csv)")
    a = ap.parse_args()
    global SERIES_PREFIXES, VOTE_CHECK, STOP_CAP, REPORT, NEW_SINCE
    if a.series:
        SERIES_PREFIXES = tuple(x.strip() for x in a.series.split(",") if x.strip())
    VOTE_CHECK = not a.no_vote_check
    if post_vote_off():
        log("post-vote listing is OFF (Jack 2026-12-12: \"no more post-vote quoting\"): the election "
            "mode lists nothing; PVD_SCAN_POST_VOTE=1 restores it")
        return 0
    if a.stop_cap:
        STOP_CAP = datetime.fromisoformat(a.stop_cap.replace("Z", "+00:00"))
    if a.new_since:
        NEW_SINCE = datetime.fromisoformat(a.new_since.replace("Z", "+00:00"))
    REPORT = a.report
    if os.path.exists(LOCK) and time.time() - os.path.getmtime(LOCK) < 1500:
        log("another scan is running (lock) -- skipped")
        return 0
    open(LOCK, "w").close()
    try:
        if a.write:
            global SIM_HOURS
            SIM_HOURS = 0.0
        return scan(a.write)
    finally:
        try:
            os.remove(LOCK)
        except OSError:
            pass


def scan(write: bool) -> int:
    t0 = time.time()
    now = datetime.now(timezone.utc)
    payout_floor.load(imm.STATUS_DIR)       # Kalshi's $0.01 minimum, once its date is set
    summary = {"at": zs(now), "write": write, "bar": BAR, "budget": BUDGET,
               "mode": {"series": list(SERIES_PREFIXES) if SERIES_PREFIXES else "election",
                        "vote_check": VOTE_CHECK, "stop_cap": zs(STOP_CAP) if STOP_CAP else None}}
    client = imm._fair_reader_client()
    # 1. active liquidity programs: per market, the LATEST-ending period
    per = {}
    for p in snp.fetch_programs_raw(client):
        if p.get("incentive_type") != "liquidity" or not p.get("end_date") or not p.get("start_date"):
            continue
        en = ts(p["end_date"])
        if en <= now:
            continue
        per.setdefault(p.get("market_ticker") or "", []).append(p)
    progs = {}
    for t, ps in per.items():
        end = max(ts(p["end_date"]) for p in ps)
        cur_ps = [p for p in ps if ts(p["end_date"]) == end]
        st = min(ts(p["start_date"]) for p in cur_ps)
        days = max((end - st).total_seconds() / 86400, 1 / 24)
        progs[t] = {"pd": sum(p["period_reward"] / 10000 for p in cur_ps) / days, "start": st,
                    "end": min(end, STOP_CAP) if STOP_CAP else end,
                    "target": float(cur_ps[0].get("target_size_fp") or 1000),
                    "df": (cur_ps[0].get("discount_factor_bps") or 5000) / 10000}
    cur = json.load(open(LIST)) if os.path.exists(LIST) else {"markets": {}}
    L = cur.setdefault("markets", {})
    global HELD
    HELD = held_positions(client) if HELD_RELIST else {}
    summary["held_positions"] = len(HELD)
    cands, series_ok = {}, {}
    n_listed_cur = n_old_wave = n_stopped = n_event_out = 0
    news_out = []                   # series out of the Politics family as news-driven
    pattern_out = []                # series the bot blocks by name pattern
    # markets Jack stopped by hand ("stopped": {ticker: {"at", "reason", "entry"}},
    # which the bot never reads): left alone until a program period starting
    # after the stop relights them
    stopped = cur.get("stopped") or {}
    for t, pr in progs.items():
        s = t.split("-")[0]
        if s not in series_ok:
            member = (by_prefix(s, SERIES_PREFIXES) if SERIES_PREFIXES
                      else imm.election_series(s))
            series_ok[s] = member and not imm.series_blocklisted(s)
            # ...nor a series the bot blocks by NAME PATTERN (".*CPI.*" ...): listed, it would
            # rest nothing. --series matches by prefix, so "KXCPI" alone reached KXCPIYOY,
            # KXCPICORE and the core pilot's KXCPICOREYOY. No exception: the far CPI markets
            # (incentive_mm.CPI_FAR_SERIES) quote in the bot's normal path while its far fair
            # prices them, never on a wave (Jack 2026-12-08: "sorry it shouldnt be using the
            # wave skill. can quote at normal sizes")
            if series_ok[s] and imm.series_pattern_blocked(s):
                series_ok[s] = False
                pattern_out.append(s)
            if series_ok[s] and news_driven_out(s):
                series_ok[s] = False
                news_out.append(s)
        if not series_ok[s]:
            continue
        if not in_events(t):
            n_event_out += 1
            continue                        # another event of the series: not this wave's
        e = L.get(t)
        hs = stopped.get(t)
        if SIM_HOURS:
            # what-if (dry run): every market relit on a fresh period -- listed,
            # stopped and old-wave alike are scored as relit/new
            pass
        elif hs is not None and pr["start"] <= ts(hs.get("at") or zs(now)):
            n_stopped += 1
            continue                        # stopped by hand for this period (a later period may relist)
        elif e is not None:
            if ts(e["stop"]) >= pr["end"]:
                n_listed_cur += 1
                continue                    # listed for this period: hands off
            pr["extend"] = pr["start"] <= ts(e.get("period_start") or GO_LIVE)
        elif pr["start"] < NEW_SINCE:
            n_old_wave += 1
            continue                        # the 11/04 wave, already judged by hand
        hrs = SIM_HOURS or (pr["end"] - max(now, pr["start"])).total_seconds() / 3600
        if not pool_clears(t, pr, hrs):
            continue                        # can't reach the bar even with the whole pool
        cands[t] = pr
    if pattern_out:
        log(f"blocked in the bot by name pattern: {len(pattern_out)} series not listed "
            f"({', '.join(sorted(pattern_out)[:10])}{' ...' if len(pattern_out) > 10 else ''})")
    if news_out:
        log(f"news-driven, the Politics news rule (off every wave): {len(news_out)} series not listed "
            f"({', '.join(sorted(news_out)[:10])}{' ...' if len(news_out) > 10 else ''})")
    if EVENTS:
        log(f"named events only ({', '.join(sorted(EVENTS))}): {n_event_out} programs of the series' "
            f"other events not listed")
    n_ext = sum(1 for t in cands if cands[t].get("extend"))
    n_relit = sum(1 for t in cands if t in L) - n_ext
    summary.update(programs=len(progs), listed_current=n_listed_cur, old_wave_skipped=n_old_wave,
                   stopped_by_hand=n_stopped, other_events=n_event_out,
                   candidates=len(cands), extend_candidates=n_ext, relit_candidates=n_relit,
                   new_candidates=len(cands) - n_relit - n_ext)
    log(f"programs {len(progs)} | election family: {n_listed_cur} listed for this period, {n_old_wave} from the "
        f"11/04 wave left as judged | candidates {len(cands)} (same program runs past the listed stop "
        f"{n_ext}, relit {n_relit}, new {len(cands) - n_relit - n_ext})")
    taken = []
    if cands:
        taken = score_and_pick(client, cands, L, now, summary)
    left_out_file(summary, now)
    summary["taken"] = [{k: (zs(v) if isinstance(v, datetime) else v) for k, v in x.items()} for x in taken]
    if write and taken:
        stamp = now.strftime("%Y-%m-%dT%H:%MZ")
        ended, kept_off = offs_ending(taken)
        ended_set = set(ended)
        for x in taken:
            old = L.get(x["t"]) or {}
            if x["ext"]:
                # the SAME program period runs on past the listed stop: keep the hand
                # tuning, move the stop, raise (never cut) a side the score wants bigger
                e = dict(old)
                e["stop"] = zs(x["end"])
                e["extended"] = f"scan {stamp}: stop {old.get('stop')} -> {zs(x['end'])}"
                bs0 = old.get("bid_size", old.get("size", 40))
                as0 = old.get("ask_size", old.get("size", 40))
                # (a side sized 0 is OFF -- the tune's 90c+ cap or twin block, 1b58188:
                # never raised here; the tune re-judges it every 15 min)
                if x["bs"] > bs0 and old.get("bid_size") not in (0, 1):
                    e["bid_size"] = x["bs"]
                if x["as_"] > as0 and old.get("ask_size") not in (0, 1):
                    e["ask_size"] = x["as_"]
                L[x["t"]] = e
                continue
            e = {"event": x["ev"], "kind": x["kind"], "stop": zs(x["end"]), "size": x["size"],
                 "pool_day": round(x["pd"], 2), "last": x["last"], "book": x["book"],
                 "est_usd_day": round(x["rate"], 2), "proj_period": round(x["proj"], 2),
                 "coll_usd": round(x["coll"], 2), "cushion": x["c"], "period_start": zs(x["start"]),
                 "added": f"scan {stamp} ({'relit' if x['relit'] else 'new'}; ROI {x['roi'] * 100:.1f}%/day)"}
            if x.get("held") is not None:
                e["held_relist"] = (f"scan {stamp}: holds {x['held']:+g}, listed under the bar for its unwind "
                                    f"(${x['proj']:.2f} projected)")
            if x["last"]:
                e["bid_max"], e["ask_min"] = math.floor(x["last"] - x["c"]), math.ceil(x["last"] + x["c"])
            else:
                e["bid_max"], e["ask_min"] = ref_limits(x["qb"], x["qa"])
            if x["bs"] != x["size"]:
                e["bid_size"] = x["bs"]
            if x["as_"] != x["size"]:
                e["ask_size"] = x["as_"]
            if x.get("cut"):
                e["scan_cut"] = (f"scan {stamp}: judged and counted at its hard file ${x['cut_usd']:,.0f} -> "
                                 f"{x['cut'][0]}/{x['cut'][1]} (${x['coll']:,.0f} at risk, ${x['proj']:.2f} projected), "
                                 f"not the {x['cut_from'][0]}/{x['cut_from'][1]} (${x['cut_from'][2]:,.0f}) above it: "
                                 f"the tune cuts it there")
            if x.get("mcap"):
                e["scan_market_cap"] = (f"scan {stamp}: judged and counted at the bot's market $ cap "
                                        f"${market_cap_of(x['t']):,.0f} -> {x['mcap'][0]}/{x['mcap'][1]} (${x['coll']:,.0f} at risk, "
                                        f"${x['proj']:.2f} projected), not the {x['mcap_from'][0]}/{x['mcap_from'][1]} "
                                        f"(${x['mcap_from'][2]:,.0f}) above it: the bot cuts it there")
            if x.get("lvl") is not None:
                keep_level(e, x, stamp)
            elif x.get("carried"):
                e["relight_carry"] = (f"scan {stamp}: x{x['mult']:g} of the bank max {MULT_BASE} -> "
                                      f"{x['sized'][0]}/{x['sized'][1]}: {x['carried']} (the multiples file holds it)")
            elif x.get("sized"):
                e["scan_mult"] = (f"x{x['mult']:g} of the bank max {MULT_BASE} -> {x['sized'][0]}/"
                                  f"{x['sized'][1]} clears ${BAR:.2f} (the multiples file holds it)")
            if old.get("no_losing_side"):
                e["no_losing_side"] = True              # Jack's per-market call (abc97d5) carries over
            # ...and an OFF side (sized 0: the tune's 90c+ cap or twin block, 1b58188) stays
            # off until the tune re-judges it, as one of its cheap_sides so it can lift it
            # (a stored 1 is the pre-1b58188 "off" 1-lot: off too)
            _off = carried_off_sides(old, x["t"] in ended_set)
            if x["t"] in ended_set:
                e["off_ended"] = (f"scan {stamp}: its 0 in the multiples file ended at the relight "
                                  f"(offs end each relight unless the wave keeps it off) -- judged afresh")
            if _off:
                for k in _off:
                    e[k] = 0
                e["cheap_sides"] = sorted(set(_off) | set(e.get("cheap_sides") or []))
            if old:
                e["prev_period"] = {k: old.get(k) for k in ("stop", "size", "bid_size", "ask_size", "kind")
                                    if old.get(k) is not None}
            L[x["t"]] = e
        cur[f"scan_{stamp}"] = (f"pvd_scan.py: {len(taken)} ({sum(1 for x in taken if x['ext'])} extended, "
                                f"{sum(1 for x in taken if x['relit'])} relit) by ROI, "
                                f"bar ${BAR:.2f}, budget ${BUDGET:,.0f}")
        tmp = LIST + ".scan.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, indent=1, sort_keys=True)
        replace_retry(tmp, LIST)
        log(f"WROTE {len(taken)} entries -> {LIST} (now {len(L)} listed)")
        end_offs(ended, kept_off)
        write_multiples(taken)
    elif not write:
        _end, _kept = offs_ending(taken)
        if _end or _kept:
            log(f"offs end at the relight (dry run): {len(_end)} would start afresh at x1"
                + (f", {len(_kept)} kept off (keep_off)" if _kept else ""))
        log("dry run: nothing written")
    summary["secs"] = round(time.time() - t0, 1)
    if write:
        with open(LAST + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1)
        replace_retry(LAST + ".tmp", LAST)
    return 0


def _offs_path():
    return OFFS_FILE or MULT_FILE


def kept_off(t: str) -> bool:
    """On the wave's keep_off list, by ticker or series: its 0 never ends at a relight."""
    return t in KEEP_OFF or t.split("-")[0] in KEEP_OFF


def offs_ending(taken: list) -> tuple:
    """OFFS END AT THE RELIGHT: ([tickers whose 0 ends], [tickers kept off]) among the taken
    markets listed for a new period (not extended) that the multiples file holds at 0."""
    f = _offs_path()
    if not OFFS_END or not f:
        return [], []
    try:
        with open(f, encoding="utf-8") as fh:
            cur = {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
    except (OSError, ValueError):
        return [], []
    end, kept = [], []
    for x in taken:
        if x.get("ext") or cur.get(x["t"], 1.0) != 0:
            continue
        (kept if kept_off(x["t"]) else end).append(x["t"])
    return end, kept


def end_offs(end: list, kept: list = ()) -> int:
    """Drop the 0s of `end` from the multiples file, atomically, re-read under the scan's own
    lock (another 0 written since stays). Returns how many it dropped."""
    f = _offs_path()
    n = 0
    if f and end:
        try:
            with open(f, encoding="utf-8") as fh:
                cur = {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
        except (OSError, ValueError):
            cur = None
        if cur is not None:
            for t in end:
                if cur.get(t) == 0:
                    del cur[t]
                    n += 1
            if n:
                tmp = f + ".offs.tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(cur, fh, indent=0, sort_keys=True)
                replace_retry(tmp, f)
    if end or kept:
        log(f"offs end at the relight: {n} market(s) start afresh at x1 (their 0 dropped from {f})"
            + (f"; {len(kept)} kept off (keep_off: {', '.join(sorted(kept)[:8])}"
               f"{' ...' if len(kept) > 8 else ''})" if kept else ""))
    return n


def carried_off_sides(old: dict, ended: bool) -> list:
    """The old entry's OFF sides (sized 0, or the pre-1b58188 1-lot) the relit entry keeps at 0
    -- none when the market's 0 ended at this relight (its 0 sides were the file's pin, and the
    tune's side cap / twin block re-judge each side every run)."""
    if ended:
        return []
    return [k for k in ("bid_size", "ask_size") if old.get(k) in (0, 1)]


def write_multiples(taken: list) -> int:
    """SIZE-UP TO THE BAR: each taken market's multiple above 1 into the wave's multiples
    file (MULT_FILE), atomically; never lowers one, never lifts an off (0). Returns how
    many it raised."""
    ups = {x["t"]: x["mult"] for x in taken if x.get("sized") and x.get("mult", 1.0) > 1.0}
    if not MULT_FILE or not ups:
        return 0
    try:
        with open(MULT_FILE, encoding="utf-8") as fh:
            cur = {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
    except (OSError, ValueError):
        cur = {}
    n = 0
    for t, m in ups.items():
        if cur.get(t, 1.0) != 0 and m > cur.get(t, 1.0) + 1e-9:
            cur[t] = m
            n += 1
    if n:
        tmp = MULT_FILE + ".scan.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, indent=0, sort_keys=True)
        replace_retry(tmp, MULT_FILE)
    log(f"WROTE {n} multiple(s) -> {MULT_FILE} ("
        + ", ".join(f"x{m:g} {c}" for m, c in sorted(collections.Counter(ups.values()).items()))
        + f"; {len(ups) - n} already at or above it, or off)")
    return n


def held_positions(client) -> dict:
    """{ticker: contracts (YES +, NO -)} of every position the account holds now (|n| >= 1); what it
    read so far when a page fails (the next run reads again)."""
    out, cursor = {}, None
    for _ in range(60):
        q = {"limit": 1000, "count_filter": "position"}
        if cursor:
            q["cursor"] = cursor
        try:
            r = client.get("/portfolio/positions", params=q) or {}
        except Exception as ex:  # noqa: BLE001
            log(f"! held positions read failed ({str(ex)[:80]}): {len(out)} read so far")
            break
        for p in r.get("market_positions") or []:
            try:
                n = float(p.get("position_fp") if p.get("position_fp") is not None else p.get("position") or 0)
            except (TypeError, ValueError):
                continue
            if abs(n) >= 1 and p.get("ticker"):
                out[str(p["ticker"])] = n
        cursor = r.get("cursor")
        if not cursor or not r.get("market_positions"):
            break
    return out


def bar_for(pr: dict, hrs: float, now=None) -> tuple:
    """(the $ a market must project over `hrs` to be listed, may it be sized up to get there).
    ONCE KALSHI'S $0.01 MINIMUM COVERS ITS PERIOD (payout_floor.py's switch, dormant until its
    date is set; Jack 2026-12-30: "Yes", to the wave rules on a per-day rate): a period pays
    whatever it earns, so the bar is payout_floor.wave_rate's $ a day of modelled reward ($0.10:
    under it a wave market's fills cost more than its reward, measured 12/10 and again 12/30)
    over the hours left, and nothing is sized up to reach it -- no SIZE-UP TO THE BAR, no size
    past it to a series' $ maximum. The market is judged at the size its wave rests it at.
    `payout_floor.py set --no-wave-rules` keeps BAR."""
    rate = payout_floor.wave_rate(pr.get("start"), now)
    if rate is None:
        return BAR, True
    return rate * hrs / 24.0, False


def pool_clears(t: str, pr: dict, hrs: float) -> bool:
    """A candidate's program can reach the bar with its whole pool -- or the account holds the market
    (HELD MARKETS RELIST: listed for its unwind whatever it earns)."""
    if hrs < 1:
        return False
    return pr["pd"] * hrs / 24 >= bar_for(pr, hrs)[0] or (HELD_RELIST and t in HELD)


def entry_coll(e: dict, t: str = "") -> float:
    """A live entry's scan collateral for the budgets: its coll_usd -- or, for a market the tune cuts
    by its listing every run (HARD $ FILE, AT THE CUT: usd_cap "hard" with its file $ "cap"), no more
    than that $, or its stepped level where higher, the $ the tune lists it at."""
    try:
        c = float(e.get("coll_usd") or 0)
    except (TypeError, ValueError):
        return 0.0
    uc = e.get("usd_cap")
    if HARD_CUT and isinstance(uc, dict) and uc.get("hard"):
        try:
            lv = max(float(uc["cap"]), float(uc.get("lvl") or 0))
            if lv > 0:
                c = min(c, lv)
        except (KeyError, TypeError, ValueError):
            pass
    # (THE BOT'S MARKET $ CAP) ...and never more than the bot adds on one market
    cap = market_cap_of(t)
    return min(c, cap) if cap > 0 else c


def own_live_collateral(L: dict, now, past) -> float:
    """The scan-added collateral still live on THIS wave's series (OWN_SERIES, else the
    scan's --series prefixes); 0 outside a registry wave's scan."""
    pref = OWN_SERIES or SERIES_PREFIXES or ()
    if not pref:
        return 0.0
    return sum(entry_coll(e, t) for t, e in L.items()
               if by_prefix(t.split("-")[0], pref) and str(e.get("added", "")).startswith("scan 20")
               and ts(e["stop"]) > now and t not in past)


def clears_at(rate, size_at, usd_at, hrs: float, x0: float = 1.0, top: float = None,
              bar: float = None) -> dict:
    """(LEFT OUT) the smallest quarter-step multiple of the bank max whose size projects the bar in
    `hrs`: `top` x first (one read settles a market no size clears), then doubling from x0 and
    bisection (~25 share reads). {"x", "bid", "ask", "usd", "proj"}; with "x" None when even `top` x
    doesn't (its size and projection then). Call it with the market's own rate / size_at / usd_at
    while they are bound: they read the scan loop's variables."""
    top = top or LEFT_OUT_TOP_MULT
    bar = BAR if bar is None else bar           # (this market's own: bar_for)
    step = MULT_STEP

    def proj(x):
        sb, sa = size_at(x)
        return rate(sb, sa) * hrs / 24, (sb, sa)

    def rec(x, p, sz):
        return {"x": x, "bid": sz[0], "ask": sz[1], "usd": round(usd_at(*sz), 2), "proj": round(p, 3)}
    p_top, sz_top = proj(top)
    if p_top < bar:
        return rec(None, p_top, sz_top)     # one read: no size clears it
    lo, x = 0.0, max(x0, step)
    while True:
        p, sz = proj(x)
        if p >= bar:
            break
        if x >= top:
            return rec(None, p, sz)
        lo, x = x, min(x * 2, top)
    k_lo, k_hi = int(math.floor(lo / step + 1e-9)), int(math.ceil(x / step - 1e-9))   # x cleared: k_hi does
    while k_hi - k_lo > 1:
        mid = (k_lo + k_hi) // 2
        if proj(mid * step)[0] >= bar:
            k_hi = mid
        else:
            k_lo = mid
    p, sz = proj(k_hi * step)
    return rec(k_hi * step, p, sz)


def write_left_out(left: list, why: dict, now, held: "list | None" = None, budget: "dict | None" = None) -> None:
    """(LEFT OUT) this pass's left-out markets to LEFT_OUT, swapped in whole; with them the markets
    it held over budget (HELD, BY NAME) and its budget numbers."""
    doc = {"at": zs(now), "bar": BAR, "series": list(SERIES_PREFIXES or []), "skipped": why,
           "markets": left}
    if held is not None:
        doc["held"] = held
    if budget is not None:
        doc["budget"] = budget
    tmp = LEFT_OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1, default=str)
    replace_retry(tmp, LEFT_OUT)


def left_out_file(summary: dict, now) -> None:
    """Takes the pass's left-out and held names out of `summary` (never into last_scan.json) and,
    on a wave pass (LEFT_OUT set), writes them."""
    left = summary.pop("_left_out", [])
    held, budget = summary.pop("_held_out", []), summary.pop("_budget", None)
    if LEFT_OUT:
        try:
            write_left_out(left, summary.get("skipped") or {}, now, held, budget)
        except OSError as e:
            log(f"! left-out file not written ({LEFT_OUT}): {e}")


def keep_level(e: dict, x: dict, stamp: str) -> None:
    """(HARD LEVEL) a market listed for a new period on its hard $ level: the note, and the level
    itself, which carries into the period as the tune carries it -- with no "period", so the tune
    takes it as the period's start: listed AT it, its step clock afresh. A held market relisted
    under the bar for its unwind does not keep it."""
    held = x.get("held") is not None
    e["scan_level"] = (f"scan {stamp}: judged at its hard $ level ${x['lvl']:,.0f} -> {x['sized'][0]}/"
                       f"{x['sized'][1]}, ${x['proj']:.2f} projected"
                       + (": under the bar, relisted for its unwind WITHOUT its level" if held
                          else " (the tune lists it there)"))
    if not held and x.get("lvl_rec"):
        e["usd_cap"] = dict(x["lvl_rec"])


def _mult_sized(x: dict) -> bool:
    """Listed at a multiple of the bank max the scan found (not carried, not past it in $, not at a level)."""
    return bool(x.get("sized")) and not x.get("carried") and not x.get("usd") and x.get("lvl") is None


# HELD, BY NAME (Jack 2026-12-09, of "RELIGHT: 50 events (242 mkts) listed (~$293/day), 13 mkts denied,
# 2 held over budget": "why 15 not quoting", then "yes fix both"): the email named the 13 denied, not
# the 2 held. The pass writes the markets that cleared the bar but found no budget room -- best ROI
# first, the next to list when room frees -- with the size each was judged at, and `more`: the
# smallest raise of the wave's budget that lists them all: its own listings + theirs - its budget
# (NO SHARED SCAN BUDGET, 2026-12-12; with no own budget, the same against BUDGET).
def held_out(scored: list, taken: list, live_scan: float, live_own: float, now) -> tuple:
    """(the markets held over budget, best ROI first; the pass's budget numbers)."""
    took = {id(x) for x in taken}
    held = [x for x in sorted(scored, key=lambda x: -x["roi"]) if id(x) not in took]
    charged = sum(x["coll"] for x in taken if not (x["ext"] or x.get("held")))
    used, used_own = live_scan + charged, live_own + charged
    s = sum(x["coll"] for x in held)
    more = (used_own + s - OWN_BUDGET) if OWN_BUDGET > 0 else (used + s - BUDGET)   # (NO SHARED SCAN BUDGET)
    recs = []
    for x in held:
        jb, ja = x.get("judged") or (0, 0)
        recs.append({"t": x["t"], "ev": x.get("ev"), "book": x.get("book"), "bid": jb, "ask": ja,
                     "usd": round(x["coll"], 2), "usd_day": round(x["rate"], 3), "proj": round(x["proj"], 3),
                     "hrs": round(max(0.0, (x["end"] - now).total_seconds() / 3600), 2),
                     "start": zs(x["start"]), "end": zs(x["end"]), "relit": bool(x.get("relit")),
                     "carried": x.get("carried")})
    budget = {"shared": BUDGET, "own": OWN_BUDGET, "used": round(used, 2), "used_own": round(used_own, 2),
              "held_usd": round(s, 2), "more": round(max(0.0, more), 2) if held else 0.0}
    return recs, budget


def pick_within_budget(scored: list, live_scan: float, live_own: float) -> tuple:
    """(taken, n taken on the wave's own budget). Best ROI first; an extended entry
    (exposure already resting) is never charged. A wave's market fits under its own
    OWN_BUDGET (its own live adds only); with no own budget (the election mode), under
    BUDGET (every scan add). NO SHARED SCAN BUDGET (2026-12-12): the shared BUDGET no
    longer admits a wave's market past its own."""
    used, used_own, taken, n_own = live_scan, live_own, [], 0
    for x in scored:
        if x["ext"] or x.get("held"):
            # exposure already resting, or a held market listed for its unwind: not charged
            taken.append(x)
            continue
        if OWN_BUDGET > 0:
            if used_own + x["coll"] > OWN_BUDGET:
                continue
            n_own += 1
        elif used + x["coll"] > BUDGET:
            continue
        used += x["coll"]
        used_own += x["coll"]
        taken.append(x)
    return taken, n_own


def score_and_pick(client, cands, L, now, summary):
    mk = {}
    tick = sorted(cands)
    for i in range(0, len(tick), 100):
        batch = tick[i:i + 100]
        j = pget("/markets", {"tickers": ",".join(batch), "limit": 1000})
        if j is None:          # pget gave up: one more try, then SAY so (it used to drop silently)
            time.sleep(3)
            j = pget("/markets", {"tickers": ",".join(batch), "limit": 1000})
        if j is None:
            summary["dropped_batches"] = summary.get("dropped_batches", 0) + 1
            summary["dropped_tickers"] = summary.get("dropped_tickers", 0) + len(batch)
            log(f"! /markets batch {i // 100 + 1} failed twice: {len(batch)} tickers NOT scored this run "
                f"(next run retries)")
            continue
        j = j or {}
        for m in j.get("markets") or []:
            mk[m["ticker"]] = m
        time.sleep(0.4)
    past = {}
    for t in tick:
        m = mk.get(t)
        if not m or m.get("status") not in ("active", "open"):
            continue
        if not VOTE_CHECK:
            past[t] = m                     # any-wave mode: the stop cap is the time gate
            continue
        try:
            cut = imm.election_cutoff_utc(m.get("event_ticker") or t.rsplit("-", 1)[0], m)
        except Exception:  # noqa: BLE001
            cut = None
        if cut is not None and cut <= now:
            past[t] = m
    summary["past_vote"] = len(past)
    log(f"past their voting day: {len(past)}")
    if not past:
        return []
    # our resting orders: netted out of the books; and the PVD collateral now resting
    own, own_x, cursor = {}, {}, None          # (own_x: exact prices, for WAVE SUB-CENT REFERENCE)
    for _ in range(40):
        q = {"status": "resting", "limit": 1000}
        if cursor:
            q["cursor"] = cursor
        r = client.get("/portfolio/orders", params=q) or {}
        for o in r.get("orders") or []:
            if not str(o.get("client_order_id", "")).startswith(imm.CLIENT_ORDER_PREFIX + "-"):
                continue
            bp = imm.order_yes_book_cents(o)
            if bp:
                own.setdefault(o["ticker"], []).append((bp[0], bp[1], imm.order_remaining(o)))
                ox_ = imm.order_yes_exact_cents(o)
                own_x.setdefault(o["ticker"], []).append(
                    (bp[0], ox_ if ox_ is not None else float(bp[1]), imm.order_remaining(o)))
        cursor = r.get("cursor")
        if not cursor or not r.get("orders"):
            break
    rest_pvd = sum((px if sd == "bid" else 100 - px) / 100 * q
                   for t, os_ in own.items() if t in L for sd, px, q in os_)
    live_scan = sum(entry_coll(e, t) for t, e in L.items()
                    if str(e.get("added", "")).startswith("scan 20") and ts(e["stop"]) > now and t not in past)
    live_own = own_live_collateral(L, now, past)
    summary["pvd_resting_collateral"] = round(rest_pvd, 2)
    summary["scan_collateral_live"] = round(live_scan, 2)
    summary["scan_collateral_live_own"] = round(live_own, 2)
    summary["own_budget"] = OWN_BUDGET

    def book(t):
        ob = pget(f"/markets/{t}/orderbook")
        time.sleep(0.25)
        return t, ob
    with ThreadPoolExecutor(4) as ex:
        books = dict(ex.map(book, sorted(past)))

    scored, why = [], {"no book": 0, "no quotable side": 0, "under bar": 0}
    left = []                                   # (LEFT OUT) every market left out, by name
    clears_s, clears_skip = 0.0, 0              # ...the time "what clears" took, and the ones past it
    n_held, held_nobook, n_lvl_under = 0, [], 0
    n_cut_under = 0                             # (HARD $ FILE, AT THE CUT) under the bar only once cut
    n_mcap_under = 0                            # (THE BOT'S MARKET $ CAP) under the bar only once cut to it
    n_sub = 0                                   # (WAVE SUB-CENT REFERENCE) sides judged at one
    mults, carry_tab = {}, {}
    if CARRY and MULT_FILE:
        try:
            with open(MULT_FILE, encoding="utf-8") as fh:
                mults = {str(k): float(v) for k, v in (json.load(fh) or {}).items()}
        except (OSError, ValueError):
            mults = {}
        carry_tab = relight_carry(L, now, mults)
        summary["relight_carry"] = {s: {"stop": r["stop"], "all": r["all"],
                                        "b": {f"{k:g}": v for k, v in sorted(r["b"].items())}}
                                    for s, r in sorted(carry_tab.items())}
    caps = load_cap_file() if CAP_FILE else {}       # (HARD $ FILE)
    for t, m in past.items():
        ob = books.get(t)
        if not ob:
            why["no book"] += 1
            left.append({"t": t, "ev": m.get("event_ticker"), "why": "no book", "book": "no read"})
            continue
        pr = cands[t]
        y0, n0 = imm.orderbook_levels(ob)
        y0, n0 = imm.external_levels(y0, n0, own.get(t, []))
        y = {int(p): float(q) for p, q in y0 if q > 0}
        n = {int(p): float(q) for p, q in n0 if q > 0}
        if not y or not n:
            why["no book"] += 1
            left.append({"t": t, "ev": m.get("event_ticker"), "why": "no book",
                         "book": f"{max(y) if y else '-'}x{100 - max(n) if n else '-'}"})
            if HELD_RELIST and t in HELD:
                held_nobook.append(t)
            continue
        bb, ba = max(y), 100 - max(n)
        kind = "dead" if ba - bb >= 30 else "live"
        qb = ref_px(y) or min(y)
        qa = 100 - (ref_px(n) or min(n))
        # (WAVE SUB-CENT REFERENCE) a side whose whole-cent reference is the 0c bucket (a bid) or
        # 100c (an ask), on a wave whose band reaches 1c / 99c, is judged at the exact reference
        # the bot rests it at (KXDPRESPRIMARY-28AR-JPRI 12/08: 1,000 at 0.1c, 100 at 0.2c under a
        # 100-lot 1c top read 0c, below the band: "off on purpose", where the bot rests at 0.2c)
        sub_b = sub_a = False
        if qb == 0 and BAND_LO <= 1:
            x_ = subcent_ref(ob, own_x.get(t, []), "bid", pr["target"])
            if x_ is not None:
                qb, sub_b = x_, True
        if qa == 100 and BAND_HI >= 99:
            x_ = subcent_ref(ob, own_x.get(t, []), "ask", pr["target"])
            if x_ is not None:
                qa, sub_a = x_, True
        tb_c, ta_c = touch_costs(ob, bb, 100 - ba)      # the tune's tier / cap prices
        cap_b, cap_a = cap_for(t, tb_c, "bid"), cap_for(t, ta_c, "ask")
        last = float(m.get("last_price_dollars") or 0) * 100 or None
        dec = imm.pvd_decided_side(last)
        c = CUSH[kind] if WAVE_CUSHION is None else WAVE_CUSHION
        no_losing = bool((L.get(t) or {}).get("no_losing_side"))
        # (a wave that follows the book judges a side by the touch alone, inside its own band)
        near_last_b = WAVE_FOLLOW_BOOK or last is None or qb <= math.floor(last - c)
        near_last_a = WAVE_FOLLOW_BOOK or last is None or qa >= math.ceil(last + c)
        ok_b = (2 <= qb <= 99) if dec == "bid" else \
            ((BAND_LO <= qb <= BAND_HI or sub_b) and near_last_b and not (no_losing and dec == "ask"))
        # (a loser's ask from 1c where the wave's band reaches it, as the bot's guard; the 1c bucket
        # holds 0.1-1c, and the bot rests nothing under 1c)
        dec_a = dec == "ask" and imm.pvd_decided_min("ask", BAND_LO) <= qa <= 99
        if dec_a and qa < 2:
            dec_a = (exact_ref(ob, own_x.get(t, []), "ask", pr["target"]) or 0) >= 1
        ok_a = dec_a if dec == "ask" else \
            ((BAND_LO <= qa <= BAND_HI or sub_a) and near_last_a and not (no_losing and dec == "bid"))
        t_from = max(now, pr["start"])
        hrs = SIM_HOURS or (pr["end"] - t_from).total_seconds() / 3600
        bar_, up_ok = bar_for(pr, hrs, now)     # (its own bar; no size-up under the $0.01 minimum)
        if not (ok_b or ok_a):
            if HELD_RELIST and t in HELD:
                # HELD MARKETS RELIST: listed for its unwind at the flat size; it earns nothing
                s_ = DEAD_SIZE if kind == "dead" else LIVE_SIZE
                bs_ = DECIDED_SIZE if dec == "bid" else s_
                as__ = DECIDED_SIZE if dec == "ask" else s_
                scored.append(dict(tiered=None, sized=None, mult=1.0, carried=None, held=HELD[t],
                                   t=t, ev=m.get("event_ticker"), kind=kind, dec=dec, last=last, size=s_,
                                   bs=bs_, as_=as__, rate=0.0, proj=0.0, coll=0.0, roi=0.0, pd=pr["pd"],
                                   start=pr["start"], end=pr["end"], ext=bool(pr.get("extend")),
                                   relit=t in L and not pr.get("extend"), book=f"{bb}x{ba}", qb=qb, qa=qa, c=c))
                n_held += 1
                continue
            why["no quotable side"] += 1
            left.append({"t": t, "ev": m.get("event_ticker"), "why": "no quotable side", "book": f"{bb}x{ba}",
                         "last": last})
            continue

        def rate(bs, as_):
            oo = ([("bid", qb, bs)] if ok_b and bs > 0 else []) + ([("ask", qa, as_)] if ok_a and as_ > 0 else [])
            if not oo:
                return 0.0                  # both sides capped off
            # (ON EXACT PRICES, Jack 2026-12-30: "Yes") where the market is priced finer than a cent:
            # our own orders netted out of the exact book and each whole-cent rung on the best outside
            # level inside its cent, where the bot rests it; a whole-cent market scores as before
            f, _s, _x = imm.projected_reward_share(
                ob, [[p, q] for p, q in y.items()], [[p, q] for p, q in n.items()], oo, own_x.get(t, []),
                pr["target"], pr["df"], imm.market_price_ranges(m), imm.market_price_step(m))
            return f * pr["pd"]
        # FULL SIZE from the start (Jack 2026-11-05: "want to bank rewards early and
        # overnight when there are less fills. so go at 120 on dead and 80 on live,
        # and up to 300 on a decided side") -- not the smallest size that clears
        s = DEAD_SIZE if kind == "dead" else LIVE_SIZE
        bs = DECIDED_SIZE if dec == "bid" else s
        as_ = DECIDED_SIZE if dec == "ask" else s
        ser = t.split("-")[0]
        # the tune's per-side multiples on this market (SIDE_MULTS, COST_MULTS)
        xb, xa = SIDE_MULTS.get(t, (1.0, 1.0))
        own_b, own_a = own_cap(t, tb_c, "bid") is not None, own_cap(t, ta_c, "ask") is not None
        xb, xa = 1.0 if own_b else xb, 1.0 if own_a else xa     # (a market's own cap is exactly N)
        cmb, cma = cost_mult(ser, "bid", tb_c), cost_mult(ser, "ask", ta_c)

        def capped(sb, sa):
            """the sizes the tune rests: a capped side its N (an N >= 1 x the market's side
            multiple, a 0 stays 0), any other side its size x the side multiple"""
            def one(s_, cap, x_):
                if cap is not None:
                    return max(1, int(round(cap * x_))) if cap >= 1 and x_ != 1.0 else cap
                return int(round(s_ * x_)) if x_ != 1.0 else s_
            return one(sb, cap_b, xb), one(sa, cap_a, xa)
        # the flat size, a cost-multiple side as if its market's multiple were M
        fb = int(round(bs * cmb)) if ok_b and cmb > 1.0 else bs
        fa = int(round(as_ * cma)) if ok_a and cma > 1.0 else as_
        r = rate(*capped(fb, fa))
        tried = capped(fb, fa)                  # (LEFT OUT) the most it was judged at, so far
        tiered = None
        tiers_on = ((bool(CHEAP_TIERS) or any(k[0] == ser for k in SERIES_TIERS))
                    and t not in TIER_SKIP and ser not in TIER_SKIP)
        mb_b, mb_a = max(bs, MULT_BASE), max(as_, MULT_BASE)

        def size_at(x_):
            """Both sides at the bank max x the cheap tier x the multiple x_."""
            sb = int(round(mb_b * (tier_mult(tb_c, ser, "bid") if tiers_on else 1.0) * max(x_, cmb))) if ok_b else bs
            sa = int(round(mb_a * (tier_mult(ta_c, ser, "ask") if tiers_on else 1.0) * max(x_, cma))) if ok_a else as_
            return capped(sb, sa)
        sized, mult, carried = None, 1.0, None
        if carry_tab or mults:
            cx, cwhy = carry_for(t, L, mults, carry_tab,
                                 cheap_cost(qb if ok_b else None, qa if ok_a else None))
            if cx > 1.0:
                # RELIGHT CARRY: start (and judge the bar) where it ended, whether or not a
                # smaller size would clear it (Jack 2026-11-23: "size based on where those
                # events ended")
                sized = size_at(cx)
                r, mult, carried = rate(*sized), cx, cwhy
                tried = sized
        if r * hrs / 24 < bar_ and tiers_on and not carried:
            # CHEAP SIDES AT THE WAVE'S SIZE: judged again with each cheap side at the
            # tier size the wave's tune will rest it at (the entry keeps the flat size)
            tb = int(round(bs * tier_mult(tb_c, ser, "bid") * max(1.0, cmb))) if ok_b else bs
            ta = int(round(as_ * tier_mult(ta_c, ser, "ask") * max(1.0, cma))) if ok_a else as_
            tb, ta = capped(tb, ta)
            if (tb, ta) != capped(fb, fa):
                r2 = rate(tb, ta)
                tried = (tb, ta)
                if r2 * hrs / 24 >= bar_:
                    r, tiered = r2, (tb, ta)
        if r * hrs / 24 < bar_ and MAX_MULT > mult and up_ok:
            # SIZE-UP TO THE BAR: at the bank max, then quarter steps of it up to MAX_MULT
            # (a carried market: the steps above its carry)
            k0 = int(round(mult / MULT_STEP)) + 1 if carried else int(round(1.0 / MULT_STEP))
            for k in range(k0, int(round(MAX_MULT / MULT_STEP + 1e-9)) + 1):
                x_ = k * MULT_STEP
                sb, sa = size_at(x_)
                r3 = rate(sb, sa)
                tried = (sb, sa)
                if r3 * hrs / 24 >= bar_:
                    r, sized, mult = r3, (sb, sa), x_
                    break
        def usd_at(sb, sa):
            return ((sb * tb_c / 100 if ok_b else 0.0) + (sa * ta_c / 100 if ok_a else 0.0))

        def usd_lvl(sb, sa):
            """usd_at, as the tune's $ levels count it: a side on the market's own cap left out"""
            return usd_at(0 if own_b else sb, 0 if own_a else sa)
        usd_max, usd_sized = USD_MAX.get(ser), None
        # (HARD $ FILE) the most the tune lets it list at, and the level it lists it AT
        cap_f, cap_lv, lvl_rec = hard_level(t, caps, L.get(t)) if caps else (None, None, None)
        if cap_f is not None and MULT_FILE:
            usd_max = max(usd_max or 0.0, cap_f)
        if r * hrs / 24 < bar_ and usd_max and cap_lv is None and up_ok:
            # ...AND PAST IT, while the market costs at most $usd_max at the touch (Jack
            # 2026-12-04: "democratic primaries quote up to $1k per market")
            k1 = int(math.floor(max(MAX_MULT, mult) / MULT_STEP + 1e-9)) + 1
            for k in range(k1, int(round(USD_MULT_CEIL / MULT_STEP + 1e-9)) + 1):
                x_ = k * MULT_STEP
                sb, sa = size_at(x_)
                if usd_at(sb, sa) > usd_max + 1e-9:
                    break
                r3 = rate(sb, sa)
                tried = (sb, sa)
                if r3 * hrs / 24 >= bar_:
                    r, sized, mult, usd_sized = r3, (sb, sa), x_, round(usd_at(sb, sa), 2)
                    break
        lvl_ = None
        if cap_lv is not None:
            # (HARD LEVEL) judged AT the level the tune lists it at: the sides at its multiple, then
            # both in proportion to the level, as the tune sizes a stepped market (a side never
            # under 2, a 0 stays 0). The multiple stays as it was: the tune sizes it to the level.
            sb0, sa0 = size_at(max(mult, 1.0))
            u0 = usd_lvl(sb0, sa0)
            if u0 > 0:
                f_ = cap_lv / u0
                sb_ = max(min(sb0, 2), int(math.floor(sb0 * f_))) if ok_b and sb0 >= 1 and tb_c > 0 and not own_b else sb0
                sa_ = max(min(sa0, 2), int(math.floor(sa0 * f_))) if ok_a and sa0 >= 1 and ta_c > 0 and not own_a else sa0
                r, sized, tiered, lvl_ = rate(sb_, sa_), (sb_, sa_), None, cap_lv
                tried = (sb_, sa_)
                usd_sized = None
        cut_, cut_from, r_uncut = None, None, r
        if cap_lv is None and cap_f is not None and HARD_CUT:
            # (HARD $ FILE, AT THE CUT) no level of its own: the tune lists it at most at its file $,
            # cut by the touch every run, both sides in proportion (a side never under 2, a 0 stays
            # 0). Judged and counted there, not at the carried or sized-up size above it; `sized` and
            # the multiple stay as they were (the tune multiplies, then cuts)
            sb0, sa0 = sized or tiered or capped(fb, fa)
            u0 = usd_lvl(sb0, sa0)
            if u0 > cap_f + 1e-9:
                f_ = cap_f / u0
                sb_ = max(min(sb0, 2), int(math.floor(sb0 * f_))) if ok_b and sb0 >= 1 and tb_c > 0 and not own_b else sb0
                sa_ = max(min(sa0, 2), int(math.floor(sa0 * f_))) if ok_a and sa0 >= 1 and ta_c > 0 and not own_a else sa0
                r, cut_, cut_from = rate(sb_, sa_), (sb_, sa_), (sb0, sa0, round(u0, 2))
                tried = (sb_, sa_)
        # (THE BOT'S MARKET $ CAP) last, whatever sized it: judged and counted at no more than the bot
        # adds on one market, each side at the price the budget counts it at
        cost_b, cost_a = (qb if ok_b else None), ((100 - qa) if ok_a else None)
        mcap_, mcap_from, r_unmc = None, None, r
        mkt_cap_ = market_cap_of(t)
        mc = market_cut(*(cut_ or sized or tiered or capped(fb, fa)), cost_b, cost_a, mkt_cap_)
        if mc:
            mcap_, mcap_from = mc[0], (*(cut_ or sized or tiered or capped(fb, fa)), round(mc[1], 2))
            r = rate(*mcap_)
            tried = mcap_
        held_ = None
        if r * hrs / 24 < bar_:
            n_lvl_under += lvl_ is not None
            n_cut_under += cut_ is not None and r_uncut * hrs / 24 >= bar_
            n_mcap_under += mcap_ is not None and r_unmc * hrs / 24 >= bar_
            if not (HELD_RELIST and t in HELD):
                # OFF ON PURPOSE: every side it could quote capped at 0 by the wave's own side caps
                # (no size changes that); else under the bar
                off = all(c == 0 for c, ok in ((cap_b, ok_b), (cap_a, ok_a)) if ok)
                if off:
                    why["off on purpose"] = why.get("off on purpose", 0) + 1
                else:
                    why["under bar"] += 1     # can't clear $1.10 in the hours left, even at the most it lists at
                if LEFT_OUT:
                    pt = rate(*tried) * hrs / 24 if not off else 0.0
                    rec_ = {
                        "t": t, "ev": m.get("event_ticker"), "why": "off on purpose" if off else "under bar",
                        "book": f"{bb}x{ba}", "last": last,
                        "sides": [sd for sd, ok in (("bid", ok_b), ("ask", ok_a)) if ok],
                        "cost": {"bid": tb_c if ok_b else None, "ask": ta_c if ok_a else None},
                        "caps": {"bid": cap_b, "ask": cap_a},
                        "ahead": {"bid": sum(q for p_, q in y.items() if p_ >= qb) if ok_b else None,
                                  "ask": sum(q for p_, q in n.items() if p_ >= 100 - qa) if ok_a else None},
                        "hrs": round(hrs, 2), "end": zs(pr["end"]), "pool_day": round(pr["pd"], 2),
                        "pool_left": round(pr["pd"] * hrs / 24, 2),
                        "tried": {"bid": tried[0], "ask": tried[1], "usd": round(usd_at(*tried), 2),
                                  "proj": round(pt, 3)},
                        "carried": carried, "usd_max": usd_max, "lvl": lvl_,
                        "cut_usd": cap_f if cut_ is not None else None,
                        "market_cap": mkt_cap_ if mcap_ is not None else None}
                    # what clears, HERE: rate / size_at / usd_at read this market's loop variables
                    # (after the loop they would read the last market's)
                    if not off and clears_s < LEFT_OUT_CLEARS_SEC:
                        t0_ = time.monotonic()
                        try:
                            def size_rests(x_):
                                """size_at, as the bot rests it (THE BOT'S MARKET $ CAP)"""
                                s2 = size_at(x_)
                                m2 = market_cut(s2[0], s2[1], cost_b, cost_a, mkt_cap_)
                                return m2[0] if m2 else s2
                            rec_["clears"] = clears_at(rate, size_rests, usd_at, hrs, max(mult, 1.0), bar=bar_)
                        except Exception as e:  # noqa: BLE001 -- a name without "what clears" still helps
                            rec_["clears_error"] = str(e)[:120]
                        clears_s += time.monotonic() - t0_
                    elif not off:
                        clears_skip += 1
                    left.append(rec_)
                continue
            # HELD MARKETS RELIST: listed for its unwind, under the bar, at the size it was judged at
            held_, n_held = HELD[t], n_held + 1
        cb, ca = mcap_ or cut_ or sized or tiered or capped(fb, fa)
        coll = (cb * qb / 100 if ok_b else 0) + (ca * (100 - qa) / 100 if ok_a else 0)
        n_sub += int(sub_b and ok_b) + int(sub_a and ok_a)
        scored.append(dict(tiered=tiered, sized=sized, mult=mult, carried=carried, held=held_, usd=usd_sized,
                           judged=(cb if ok_b else 0, ca if ok_a else 0),
                           lvl=lvl_, lvl_rec=lvl_rec if lvl_ is not None else None,
                           cut=cut_, cut_from=cut_from, cut_usd=cap_f if cut_ is not None else None,
                           mcap=mcap_, mcap_from=mcap_from,
                           t=t, ev=m.get("event_ticker"), kind=kind, dec=dec, last=last, size=s, bs=bs, as_=as_,
                           rate=r, proj=r * hrs / 24, coll=coll, roi=r / coll if coll else 0.0, pd=pr["pd"],
                           start=pr["start"], end=pr["end"], ext=bool(pr.get("extend")),
                           relit=t in L and not pr.get("extend"), book=f"{bb}x{ba}", qb=qb, qa=qa, c=c))
    summary["subcent_ref_sides"] = n_sub
    if n_sub:
        log(f"judged at a sub-cent reference (WAVE SUB-CENT REFERENCE): {n_sub} sides")
    if LEFT_OUT:
        left.sort(key=lambda x: (x["why"] != "under bar", -((x.get("tried") or {}).get("proj") or 0.0)))
        summary["_left_out"] = left
        log(f"left out {len(left)} named; what clears took {clears_s:.1f}s"
            + (f", {clears_skip} past the {LEFT_OUT_CLEARS_SEC:g}s budget" if clears_skip else ""))
    scored.sort(key=lambda x: -x["roi"])
    if REPORT:
        import csv
        with open(REPORT, "w", encoding="utf-8") as fh:
            json.dump({"at": zs(now), "skipped": why, "scored": scored}, fh, indent=1, default=str)
        cols = ["t", "ev", "kind", "dec", "last", "book", "bs", "as_", "rate", "proj", "coll", "roi", "pd", "end"]
        with open(os.path.splitext(REPORT)[0] + ".csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            for x in scored:
                w.writerow([x.get(c) for c in cols])
        log(f"report: {len(scored)} scored -> {REPORT} (+ .csv)")
    if SIM_HOURS:
        with open(os.path.join(OUT_DIR, "sim_scored.json"), "w", encoding="utf-8") as fh:
            json.dump(scored, fh, default=str)
    taken, n_own = pick_within_budget(scored, live_scan, live_own)
    if LEFT_OUT:
        summary["_held_out"], summary["_budget"] = held_out(scored, taken, live_scan, live_own, now)
    summary["held_relisted"] = n_held
    if n_held or held_nobook:
        log(f"held markets relist: {n_held} held market(s) listed under the bar or with no quotable side, "
            f"for their unwind (not charged to the budget)"
            + (f"; {len(held_nobook)} held with no two-sided book, not listed ({', '.join(held_nobook[:5])})"
               if held_nobook else ""))
    summary.update(scored=len(scored), skipped=why, taken_n=len(taken),
                   taken_usd_day=round(sum(x["rate"] for x in taken), 2),
                   taken_collateral=round(sum(x["coll"] for x in taken), 2),
                   over_budget=len(scored) - len(taken), taken_on_own_budget=n_own)
    log(f"PVD collateral resting now ${rest_pvd:,.0f}; scan adds still live ${live_scan:,.0f}"
        + (f"; this wave's own ${live_own:,.0f} of its ${OWN_BUDGET:,.0f} ({n_own} taken on its own budget)"
           if OWN_BUDGET > 0 else ""))
    log(f"scored {len(scored)} clearing ${BAR:.2f} | skipped {why} | taking {len(taken)} by ROI "
        f"(extended {sum(1 for x in taken if x['ext'])}, relit {sum(1 for x in taken if x['relit'])}, "
        f"new {sum(1 for x in taken if not x['relit'] and not x['ext'])}), "
        f"new at risk if filled ${sum(x['coll'] for x in taken if not x['ext']):,.0f} (budget ${BUDGET:,.0f}), "
        f"~${sum(x['rate'] for x in taken):,.0f}/day; {len(scored) - len(taken)} over budget"
        + (f"; {sum(1 for x in taken if x.get('tiered'))} clear the bar only at the cheap-side tier size "
           f"(tiers {','.join(f'{c:g}:{x:g}' for c, x in CHEAP_TIERS)}"
           + "".join(f"; {s} {sd} {','.join(f'{c:g}:{x:g}' for c, x in v)}"
                     for (s, sd), v in sorted(SERIES_TIERS.items())) + ")"
           if CHEAP_TIERS or SERIES_TIERS else "")
        + (f"; {sum(1 for x in taken if _mult_sized(x))} only at the bank max "
           f"{MULT_BASE} x up to {MAX_MULT:g} (" + ", ".join(f"x{m:g} {n}" for m, n in sorted(collections.Counter(
               x['mult'] for x in taken if _mult_sized(x)).items())) + ")"
           if MAX_MULT > 1.0 else "")
        + (f"; {sum(1 for x in taken if x.get('usd'))} only past that, up to "
           + ", ".join(f"${u:,.0f} a market on {s}" for s, u in sorted(USD_MAX.items()))
           + (" or " if USD_MAX and caps else "") + ("a hard-file market's file $" if caps else "") + " ("
           + ", ".join(f"x{m:g} {n}" for m, n in sorted(collections.Counter(
               x['mult'] for x in taken if x.get('usd')).items())) + ")"
           if USD_MAX or (caps and MULT_FILE) else "")
        + (f"; {sum(1 for x in taken if x.get('lvl') is not None)} judged at the hard $ level the tune lists "
           f"them at (" + ", ".join(f"${v:,.0f} {n}" for v, n in sorted(collections.Counter(
               x['lvl'] for x in taken if x.get('lvl') is not None).items())) + "; "
           f"{sum(1 for x in scored if x.get('lvl') is not None and id(x) not in {id(y) for y in taken})} more over budget, "
           f"{n_lvl_under} under the bar even there)"
           if CAP_STEP and caps else "")
        + (f"; {sum(1 for x in taken if x.get('cut'))} taken at the hard file $ the tune cuts them to ("
           + ", ".join(f"${v:,.0f} {n}" for v, n in sorted(collections.Counter(
               x['cut_usd'] for x in taken if x.get('cut')).items()))
           + f"; ${sum(x['cut_from'][2] for x in taken if x.get('cut')):,.0f} at the size above it -> "
           f"${sum(x['coll'] for x in taken if x.get('cut')):,.0f} at risk; "
           f"{n_cut_under} under the bar only once cut)"
           if HARD_CUT and caps else "")
        + (f"; {sum(1 for x in scored if x.get('mcap'))} judged and counted at the bot's market $ cap "
           f"${MARKET_CAP:,.0f} ({sum(1 for x in taken if x.get('mcap'))} taken: "
           f"${sum(x['mcap_from'][2] for x in taken if x.get('mcap')):,.0f} at the size above it -> "
           f"${sum(x['coll'] for x in taken if x.get('mcap')):,.0f} at risk; "
           f"{n_mcap_under} under the bar only once cut to it)"
           if MARKET_CAP > 0 else "; the bot's market $ cap not applied (PVD_SCAN_MARKET_CAP=0 or the bot's is off)"))
    summary["market_cap"] = MARKET_CAP
    summary["mcap_scored"] = sum(1 for x in scored if x.get("mcap"))
    summary["mcap_taken"] = sum(1 for x in taken if x.get("mcap"))
    summary["mcap_under_bar"] = n_mcap_under
    summary["cut_taken"] = sum(1 for x in taken if x.get("cut"))
    summary["cut_under_bar"] = n_cut_under
    summary["usd_sized_taken"] = sum(1 for x in taken if x.get("usd"))
    summary["lvl_taken"] = sum(1 for x in taken if x.get("lvl") is not None)
    summary["lvl_under_bar"] = n_lvl_under
    summary["tiered_taken"] = sum(1 for x in taken if x.get("tiered"))
    summary["sized_taken"] = sum(1 for x in taken if _mult_sized(x))
    summary["carried_taken"] = sum(1 for x in taken if x.get("carried"))
    if CARRY and MULT_FILE:
        _c = [x for x in taken if x.get("carried")]
        log(f"relight carry: {len(_c)} of {len(taken)} taken start where their events ended ("
            + (", ".join(f"x{m:g} {n}" for m, n in sorted(collections.Counter(x['mult'] for x in _c).items()))
               or "none") + "; own multiple "
            + f"{sum(1 for x in _c if str(x['carried']).startswith('its own'))}, series' ended period "
            + f"{sum(1 for x in _c if not str(x['carried']).startswith('its own'))})"
            + "".join(f" | {s} ended {r['stop'][5:16]}Z: x{r['all'][0]:g} median of {r['all'][1]}"
                      for s, r in sorted(carry_tab.items())))
    for x in taken[:20]:
        log(f"  {'EXTEND' if x['ext'] else 'RELIT ' if x['relit'] else 'NEW   '} {x['t']} {x['kind']} last {x['last']} book {x['book']} "
            f"size {x['bs']}/{x['as_']}"
            + (f" (cheap side at the tier size: {x['tiered'][0]}/{x['tiered'][1]})" if x.get("tiered") else "")
            + (f" (relight carry x{x['mult']:g}: {x['carried']} -> {x['sized'][0]}/{x['sized'][1]})"
               if x.get("carried") else
               f" (sized up to the bar: x{x['mult']:g} of the bank max -> {x['sized'][0]}/{x['sized'][1]})"
               if x.get("sized") else "")
            + (f" (cut to its hard file ${x['cut_usd']:,.0f}: {x['cut'][0]}/{x['cut'][1]})" if x.get("cut") else "")
            + f" ${x['rate']:.2f}/day proj ${x['proj']:.2f} "
            f"ROI {x['roi'] * 100:.1f}%/day {zs(x['start'])[5:16]}->{zs(x['end'])[5:16]}")
    return taken


if __name__ == "__main__":
    sys.exit(main())
