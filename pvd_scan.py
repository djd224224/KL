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
         2-99c; other sides 3-97c and a cushion off the last trade (dead 2c,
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
OWN_SERIES = tuple(x.strip() for x in (os.environ.get("PVD_SCAN_OWN_SERIES") or "").split(",") if x.strip())
NEW_SINCE = datetime.fromisoformat(os.environ.get("PVD_SCAN_NEW_SINCE", "2026-11-04T06:00:00+00:00"))
# DRY-RUN what-if only: project every candidate over this many hours (a fresh
# relit period) instead of its real time left. Ignored with --write.
SIM_HOURS = float(os.environ.get("PVD_SCAN_SIM_HOURS", "0") or 0)
# ANY-WAVE mode (the market-wave playbook, KL/.claude/skills/market-wave): set by
# flags; the defaults are the election behavior the "KL pvd-scan" task runs.
SERIES_PREFIXES = None   # --series KXFOO,KXBAR: membership by series prefix, not election_series
VOTE_CHECK = True        # --no-vote-check: don't require a verified voting day in the past
STOP_CAP = None          # --stop-cap ISO: no entry stops later than this (e.g. before a game / release)
REPORT = None            # --report PATH: every scored market + skip counts, JSON + CSV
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
MAX_MULT = float(os.environ.get("PVD_SCAN_MAX_MULT", "1") or 1) if MULT_FILE else 1.0
MULT_BASE = int(float(os.environ.get("PVD_SCAN_MULT_BASE", "0") or 0))
MULT_STEP = 0.25


def tier_mult(cost: float) -> float:
    """The wave's cheap-tier multiple for a side whose fill ties up `cost` c a contract."""
    for c, x in CHEAP_TIERS:
        if cost <= c:
            return x
    return 1.0

import incentive_mm as imm                      # noqa: E402  (reads only: membership, voting days, scoring)
import kalshi_reads                              # noqa: E402
import send_imm_new_programs as snp             # noqa: E402

_loc = threading.local()


def news_driven_out(s: str) -> bool:
    """POLITICS: NEWS-DRIVEN OUT reaches the waves (Jack 2026-11-28: "Waves should also
    not include these"): a series out of the Politics family as news-driven or easily
    picked off (incentive_mm.politics_news_wave_out) is never listed -- not relit, not
    newly listed. Entries it has now stay on the list: the bot reads them as off their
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
    cands, series_ok = {}, {}
    n_listed_cur = n_old_wave = n_stopped = 0
    news_out = []                   # series out of the Politics family as news-driven
    # markets Jack stopped by hand ("stopped": {ticker: {"at", "reason", "entry"}},
    # which the bot never reads): left alone until a program period starting
    # after the stop relights them
    stopped = cur.get("stopped") or {}
    for t, pr in progs.items():
        s = t.split("-")[0]
        if s not in series_ok:
            member = (any(s.startswith(x) for x in SERIES_PREFIXES) if SERIES_PREFIXES
                      else imm.election_series(s))
            series_ok[s] = member and not imm.series_blocklisted(s)
            if series_ok[s] and news_driven_out(s):
                series_ok[s] = False
                news_out.append(s)
        if not series_ok[s]:
            continue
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
        if hrs < 1 or pr["pd"] * hrs / 24 < BAR:
            continue                        # can't reach the bar even with the whole pool
        cands[t] = pr
    if news_out:
        log(f"news-driven, out of the Politics family: {len(news_out)} series not listed "
            f"({', '.join(sorted(news_out)[:10])}{' ...' if len(news_out) > 10 else ''})")
    n_ext = sum(1 for t in cands if cands[t].get("extend"))
    n_relit = sum(1 for t in cands if t in L) - n_ext
    summary.update(programs=len(progs), listed_current=n_listed_cur, old_wave_skipped=n_old_wave,
                   stopped_by_hand=n_stopped,
                   candidates=len(cands), extend_candidates=n_ext, relit_candidates=n_relit,
                   new_candidates=len(cands) - n_relit - n_ext)
    log(f"programs {len(progs)} | election family: {n_listed_cur} listed for this period, {n_old_wave} from the "
        f"11/04 wave left as judged | candidates {len(cands)} (same program runs past the listed stop "
        f"{n_ext}, relit {n_relit}, new {len(cands) - n_relit - n_ext})")
    taken = []
    if cands:
        taken = score_and_pick(client, cands, L, now, summary)
    summary["taken"] = [{k: (zs(v) if isinstance(v, datetime) else v) for k, v in x.items()} for x in taken]
    if write and taken:
        stamp = now.strftime("%Y-%m-%dT%H:%MZ")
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
            if x["last"]:
                e["bid_max"], e["ask_min"] = math.floor(x["last"] - x["c"]), math.ceil(x["last"] + x["c"])
            else:
                e["bid_max"], e["ask_min"] = x["qb"], x["qa"]
            if x["bs"] != x["size"]:
                e["bid_size"] = x["bs"]
            if x["as_"] != x["size"]:
                e["ask_size"] = x["as_"]
            if x.get("sized"):
                e["scan_mult"] = (f"x{x['mult']:g} of the bank max {MULT_BASE} -> {x['sized'][0]}/"
                                  f"{x['sized'][1]} clears ${BAR:.2f} (the multiples file holds it)")
            if old.get("no_losing_side"):
                e["no_losing_side"] = True              # Jack's per-market call (abc97d5) carries over
            # ...and an OFF side (sized 0: the tune's 90c+ cap or twin block, 1b58188) stays
            # off until the tune re-judges it, as one of its cheap_sides so it can lift it
            # (a stored 1 is the pre-1b58188 "off" 1-lot: off too)
            _off = [k for k in ("bid_size", "ask_size") if old.get(k) in (0, 1)]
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
        os.replace(tmp, LIST)
        log(f"WROTE {len(taken)} entries -> {LIST} (now {len(L)} listed)")
        write_multiples(taken)
    elif not write:
        log("dry run: nothing written")
    summary["secs"] = round(time.time() - t0, 1)
    if write:
        with open(LAST + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1)
        os.replace(LAST + ".tmp", LAST)
    return 0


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
        os.replace(tmp, MULT_FILE)
    log(f"WROTE {n} multiple(s) -> {MULT_FILE} ("
        + ", ".join(f"x{m:g} {c}" for m, c in sorted(collections.Counter(ups.values()).items()))
        + f"; {len(ups) - n} already at or above it, or off)")
    return n


def own_live_collateral(L: dict, now, past) -> float:
    """The scan-added collateral still live on THIS wave's series (OWN_SERIES, else the
    scan's --series prefixes); 0 outside a registry wave's scan."""
    pref = OWN_SERIES or SERIES_PREFIXES or ()
    if not pref:
        return 0.0
    return sum(float(e.get("coll_usd") or 0) for t, e in L.items()
               if t.split("-")[0].startswith(pref) and str(e.get("added", "")).startswith("scan 20")
               and ts(e["stop"]) > now and t not in past)


def pick_within_budget(scored: list, live_scan: float, live_own: float) -> tuple:
    """(taken, n taken on the wave's own budget). Best ROI first; an extended entry
    (exposure already resting) is never charged. A market fits under the shared
    BUDGET (every wave's live scan adds) or, failing that, under the wave's own
    OWN_BUDGET (its own live adds only)."""
    used, used_own, taken, n_own = live_scan, live_own, [], 0
    for x in scored:
        if x["ext"]:
            taken.append(x)                 # exposure already resting: not charged to the budget
            continue
        if used + x["coll"] > BUDGET:
            if not (OWN_BUDGET > 0 and used_own + x["coll"] <= OWN_BUDGET):
                continue
            n_own += 1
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
    own, cursor = {}, None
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
        cursor = r.get("cursor")
        if not cursor or not r.get("orders"):
            break
    rest_pvd = sum((px if sd == "bid" else 100 - px) / 100 * q
                   for t, os_ in own.items() if t in L for sd, px, q in os_)
    live_scan = sum(float(e.get("coll_usd") or 0) for t, e in L.items()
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
    for t, m in past.items():
        ob = books.get(t)
        if not ob:
            why["no book"] += 1
            continue
        pr = cands[t]
        y0, n0 = imm.orderbook_levels(ob)
        y0, n0 = imm.external_levels(y0, n0, own.get(t, []))
        y = {int(p): float(q) for p, q in y0 if q > 0}
        n = {int(p): float(q) for p, q in n0 if q > 0}
        if not y or not n:
            why["no book"] += 1
            continue
        bb, ba = max(y), 100 - max(n)
        kind = "dead" if ba - bb >= 30 else "live"
        qb = ref_px(y) or min(y)
        qa = 100 - (ref_px(n) or min(n))
        last = float(m.get("last_price_dollars") or 0) * 100 or None
        dec = imm.pvd_decided_side(last)
        c = CUSH[kind] if WAVE_CUSHION is None else WAVE_CUSHION
        no_losing = bool((L.get(t) or {}).get("no_losing_side"))
        # (a wave that follows the book judges a side by the touch alone, inside its own band)
        near_last_b = WAVE_FOLLOW_BOOK or last is None or qb <= math.floor(last - c)
        near_last_a = WAVE_FOLLOW_BOOK or last is None or qa >= math.ceil(last + c)
        ok_b = (2 <= qb <= 99) if dec == "bid" else \
            (BAND_LO <= qb <= BAND_HI and near_last_b and not (no_losing and dec == "ask"))
        ok_a = (2 <= qa <= 99) if dec == "ask" else \
            (BAND_LO <= qa <= BAND_HI and near_last_a and not (no_losing and dec == "bid"))
        if not (ok_b or ok_a):
            why["no quotable side"] += 1
            continue
        t_from = max(now, pr["start"])
        hrs = SIM_HOURS or (pr["end"] - t_from).total_seconds() / 3600

        def rate(bs, as_):
            oo = ([("bid", qb, bs)] if ok_b else []) + ([("ask", qa, as_)] if ok_a else [])
            f, _ = imm.estimate_reward_share([[p, q] for p, q in y.items()], [[p, q] for p, q in n.items()],
                                             oo, pr["target"], pr["df"], own_in_book=False)
            return f * pr["pd"]
        # FULL SIZE from the start (Jack 2026-11-05: "want to bank rewards early and
        # overnight when there are less fills. so go at 120 on dead and 80 on live,
        # and up to 300 on a decided side") -- not the smallest size that clears
        s = DEAD_SIZE if kind == "dead" else LIVE_SIZE
        bs = DECIDED_SIZE if dec == "bid" else s
        as_ = DECIDED_SIZE if dec == "ask" else s
        r = rate(bs, as_)
        tiered = None
        tiers_on = bool(CHEAP_TIERS) and t not in TIER_SKIP and t.split("-")[0] not in TIER_SKIP
        if r * hrs / 24 < BAR and tiers_on:
            # CHEAP SIDES AT THE WAVE'S SIZE: judged again with each cheap side at the
            # tier size the wave's tune will rest it at (the entry keeps the flat size)
            tb = int(round(bs * tier_mult(qb))) if ok_b else bs
            ta = int(round(as_ * tier_mult(100 - qa))) if ok_a else as_
            if (tb, ta) != (bs, as_):
                r2 = rate(tb, ta)
                if r2 * hrs / 24 >= BAR:
                    r, tiered = r2, (tb, ta)
        sized, mult = None, 1.0
        if r * hrs / 24 < BAR and MAX_MULT > 1.0:
            # SIZE-UP TO THE BAR: at the bank max, then quarter steps of it up to MAX_MULT
            mb_b, mb_a = max(bs, MULT_BASE), max(as_, MULT_BASE)
            for k in range(int(round(1.0 / MULT_STEP)), int(round(MAX_MULT / MULT_STEP + 1e-9)) + 1):
                x_ = k * MULT_STEP
                sb = int(round(mb_b * (tier_mult(qb) if tiers_on else 1.0) * x_)) if ok_b else bs
                sa = int(round(mb_a * (tier_mult(100 - qa) if tiers_on else 1.0) * x_)) if ok_a else as_
                r3 = rate(sb, sa)
                if r3 * hrs / 24 >= BAR:
                    r, sized, mult = r3, (sb, sa), x_
                    break
        if r * hrs / 24 < BAR:
            why["under bar"] += 1         # can't clear $1.30 by its program end even at full size
            continue
        cb, ca = sized or tiered or (bs, as_)
        coll = (cb * qb / 100 if ok_b else 0) + (ca * (100 - qa) / 100 if ok_a else 0)
        scored.append(dict(tiered=tiered, sized=sized, mult=mult,
                           t=t, ev=m.get("event_ticker"), kind=kind, dec=dec, last=last, size=s, bs=bs, as_=as_,
                           rate=r, proj=r * hrs / 24, coll=coll, roi=r / coll if coll else 0.0, pd=pr["pd"],
                           start=pr["start"], end=pr["end"], ext=bool(pr.get("extend")),
                           relit=t in L and not pr.get("extend"), book=f"{bb}x{ba}", qb=qb, qa=qa, c=c))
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
           f"(tiers {','.join(f'{c:g}:{x:g}' for c, x in CHEAP_TIERS)})" if CHEAP_TIERS else "")
        + (f"; {sum(1 for x in taken if x.get('sized'))} only at the bank max {MULT_BASE} x up to "
           f"{MAX_MULT:g} (" + ", ".join(f"x{m:g} {n}" for m, n in sorted(collections.Counter(
               x['mult'] for x in taken if x.get('sized')).items())) + ")" if MAX_MULT > 1.0 else ""))
    summary["tiered_taken"] = sum(1 for x in taken if x.get("tiered"))
    summary["sized_taken"] = sum(1 for x in taken if x.get("sized"))
    for x in taken[:20]:
        log(f"  {'EXTEND' if x['ext'] else 'RELIT ' if x['relit'] else 'NEW   '} {x['t']} {x['kind']} last {x['last']} book {x['book']} "
            f"size {x['bs']}/{x['as_']}"
            + (f" (cheap side at the tier size: {x['tiered'][0]}/{x['tiered'][1]})" if x.get("tiered") else "")
            + (f" (sized up to the bar: x{x['mult']:g} of the bank max -> {x['sized'][0]}/{x['sized'][1]})"
               if x.get("sized") else "")
            + f" ${x['rate']:.2f}/day proj ${x['proj']:.2f} "
            f"ROI {x['roi'] * 100:.1f}%/day {zs(x['start'])[5:16]}->{zs(x['end'])[5:16]}")
    return taken


if __name__ == "__main__":
    sys.exit(main())
