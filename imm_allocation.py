#!/usr/bin/env python3
r"""imm_allocation.py -- where the next dollar of size should go: evidence
section 14 of the daily review (Jack 2026-11-26: "Yes, build it", to "Build
the capital-allocation proposal next?").

Size is set by hand, one family at a time (x2, x3, x5 ...), on a family's
AVERAGE return. What moves money is the MARGINAL one -- what the next (or the
last) $1k of resting size earns -- and an average overstates it. This
section measures both and proposes only what clears the bar:

  1. FAMILY ECONOMICS  moat/family_daily.csv, the last WINDOW_DAYS ET days:
     $ resting, rewards (MODELLED: the dashboard's estimate), trading
     (MEASURED at the last trade), net per $1k resting a day, our pool share
     (the bot's est_frac, pool-weighted, from the cycle log).
  2. THE MARGIN, MEASURED  the change registry's readouts (changes.jsonl):
     every change after which a scope's resting $ moved MOVE_MIN x or more,
     with the programs' supply inside SUPPLY_BAND. Adds and cuts apart: the
     proportional prediction from the 7 days before against the 7 days
     after, for rewards and for trading, BY FAMILY (each readout's series).
     The 11/26 back-fill (30 days):
       - 8 ELECTION adds earned -$612/day of rewards against +$1,586
         predicted. Not a program ending: in the 11/27 run's 7 election
         readouts, the big ones' after windows sat inside active primary
         programs (program_history n_active). The cause is unmeasured:
         other makers matching our size, or added size that scores little.
         Two caveats: the rewards are the dashboard's MODELLED estimate
         (credits unchecked since 11/18), and two small readouts
         (KXPRESPARTY, KXSCOTUSPOWER) sit on the supply check's blind spot
         (a listed program total stays listed after its programs end).
       - The 12 adds in every other family earned x0.47 of the predicted
         rewards and x0.37 of the trading: marginal net per $1k +2.03,
         against their +3.58 average.
       - Cuts moved about as predicted.
  3. THE MODEL  a size step k on a family: rewards by the bot's share model,
     rew x k / (k s + 1 - s) with s our share, and trading in proportion.
     Each is scaled by the family's own calibration:
       - each readout's measured / predicted ratio, kept in CAL_CLIP (more
         size cannot cost rewards or trading volume);
       - the family's own mean, shrunk toward the mean of every OTHER
         family's readouts by SHRINK_N readouts, so a family with none takes
         the book's;
       - every readout weighs the same. The first build (186f8da) pooled by
         dollars, and 8 election readouts zeroed every family's adds.
     Days and readouts are resampled together: p10 / p50 / p90 of the change
     in net $ a day.

PROPOSALS (at most MAX_PROPOSALS): a CUT or an ADD whose p10 gain is above
zero and whose p50 is MIN_GAIN $/day or more, on a family with 10+ days of
data that no registered change touched in the last RECENT_DAYS. Where no add
qualifies, the best-measured family (net per $1k p10 above zero, t >=
EXP_MIN_T) is offered as an add EXPERIMENT: an EXP_STEP step,
pre-registered, read out at 7 days.

A FAMILY THAT CHANGED in the last RECENT_DAYS (review R-261205-10, Jack
2026-12-06: "do ... R-261205-10 (what is it changing?)"). Until 12/06 it could
only WAIT for that change's readout, and on 12/05 11 of the 14 families --
99.3% of resting -- carried one. Every add that cleared the bar waited: Econ &
rates and Rotten Tomatoes ($33-49/day, modelled) in all 10 runs from 11/26 to
12/05. Now an add that clears the bar there is:
  (a) a PROPOSAL as usual when every one of those changes has an expected move
      on file (the registry's expect_usd_day, net $/day) under the add's p10,
      the card naming each: the add gains even if each change moved the
      family by all it was expected to;
  (b) otherwise an ADD HOLDOUT: half the family's series (a stable hash,
      holdout_arm) take the step and the other half stay as they are, so both
      halves carry the recent changes and the difference in net per $1k
      between them measures the step alone.
A cut on a family that changed still waits. IMM_REVIEW_ALLOC_HOLDOUT=0 turns
(a) and (b) off: the 7-day freeze as before.

A FAMILY WHOSE LIVE BOOK IS GONE (review R-261203-07, Jack 2026-12-08). The
window prices a step on 30 days, and a family can stop resting long before
they roll off: on 12/03 and again on 12/04 the section's only proposal was a
cut to a family whose losing books had rested nothing for six days. A move,
holdout included, whose family rested under LIVE_REST_FRAC of its window
average over the window's last LIVE_DAYS days, or took no fill in them, now
WAITS, naming the groups that still rest (the dashboard's groups, as
imm_quoted_windows splits a family; from the day archive). The add experiment
skips such a family. IMM_REVIEW_ALLOC_LIVE_GUARD=0 turns the guard off.

Every run appends what it proposed to moat/allocation.jsonl (kept forever,
once a day; a "none" row when nothing clears the bar). The review files the
proposals it takes as "allocation" findings, and Jack approves by text. The
registry reads each shipped one out at 7 days, and that readout joins the
track record above, so the model calibrates itself.

    python imm_allocation.py [--day YYYY-MM-DD]    # print the section (read-only: no log row)

IMM_REVIEW_ALLOCATION=0 turns the section off. Read-only on the bot.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import imm_launcher_env  # noqa: E402
import imm_review as rv  # noqa: E402

WINDOW_DAYS = 30
MIN_DAYS = 10                 # a family on fewer days of the window is not proposed
STEP_UP, STEP_DOWN = 1.5, 1 / 1.5
EXP_STEP = 1.25               # an add experiment's step
EXP_MIN_T = 2.0
MOVE_MIN = 1.3                # a readout counts when the scope's resting $ moved this much
SUPPLY_BAND = (0.8, 1.25)     # ... with the programs' supply inside this
MIN_REST = 1000.0             # ... from at least this much resting $ a day
DUP_TOL = 0.01                # two readouts within 1% before and after are the same money
TRACK_DAYS = 120              # readouts whose split is this recent
CAL_MIN_N = 5                 # fewer readouts: that direction is uncalibrated (ratio 1)
CAL_CLIP = (0.0, 2.0)
SHRINK_N = 5.0                # a family's own readouts weigh against this many of the book's
RATIO_MIN_PRED = 1.0          # $/day: a readout predicting less has no ratio of its own
BOOT = 1000
MIN_GAIN = 5.0                # $/day
MAX_PROPOSALS = 3
RECENT_DAYS = 7
ALLOC_LOG = "allocation.jsonl"
HOLDOUT = os.environ.get("IMM_REVIEW_ALLOC_HOLDOUT", "1") != "0"
HOLDOUT_SALT = "alloc-holdout"      # an arm is sha256("<salt>:<family>:<series>")[0] odd: the step
HOLDOUT_DAYS = 7                    # read out like any registered change
HOLDOUT_KNOB = "IMM_SIZE_TEST_FAMILY"   # the bot's one-family filter on its size split test (12/26)
HOLDOUT_MIN_T = 1.0                 # the scorer's own bar (imm_size_test_report: KEEP past one standard error)
ARMS_TIMEOUT = 180                  # s: a cold import of the bot beside the live one
LIVE_DAYS = 3                       # the live book: the window's last 3 ET days (R-261203-07) ...
LIVE_REST_FRAC = 0.25               # ... resting under this share of the window's mean, or no fill: WAITS
LIVE_GUARD = os.environ.get("IMM_REVIEW_ALLOC_LIVE_GUARD", "1") != "0"


# ---------------------------------------------------------------------------
# 1. family economics
# ---------------------------------------------------------------------------

def window_days(day: date) -> Tuple[List[str], Dict[str, Dict[str, List[float]]]]:
    """(the window's ET days, {family: {"rew", "pnl", "rest", "share", "cts", "fills"}:
    one value per window day, 0 where the family was absent, share None}).
    The days are the book's: a family present on 10 of 30 days is averaged
    over 30, so its $/day is per calendar day."""
    lo = (day - timedelta(days=WINDOW_DAYS - 1)).isoformat()
    hi = day.isoformat()
    rows = [r for r in rv._read_rows(os.path.join(rv.MOAT_DIR, "family_daily.csv"))
            if lo <= str(r.get("day") or "") <= hi]
    days = sorted({r["day"] for r in rows})
    pos = {d: i for i, d in enumerate(days)}
    fams: Dict[str, Dict[str, list]] = {}
    for r in rows:
        f = fams.setdefault(r["family"], {"rew": [0.0] * len(days), "pnl": [0.0] * len(days),
                                          "rest": [0.0] * len(days), "cts": [0.0] * len(days),
                                          "fills": [0.0] * len(days), "share": [None] * len(days)})
        i = pos[r["day"]]
        for k in ("rew", "pnl", "rest", "cts", "fills"):
            f[k][i] = rv._f(r.get(k))
        if r.get("share") not in (None, ""):
            f["share"][i] = rv._f(r.get("share"))
    return days, fams


def _per1k(rew: float, pnl: float, rest: float) -> Optional[float]:
    return 1000.0 * (rew + pnl) / rest if rest > 0 else None


def family_stats(days: List[str], fams: Dict[str, dict]) -> Dict[str, dict]:
    n = len(days) or 1
    tot_rest = sum(sum(v["rest"]) for v in fams.values())
    live = list(range(max(0, len(days) - LIVE_DAYS), len(days)))      # the window's last LIVE_DAYS days
    out = {}
    for f, v in fams.items():
        present = sum(1 for x in v["rest"] if x > 0)
        nets = [a + b for a, b in zip(v["rew"], v["pnl"])]
        mean = sum(nets) / n
        sd = (sum((x - mean) ** 2 for x in nets) / (n - 1)) ** 0.5 if n > 1 else 0.0
        sh = [(s, r) for s, r in zip(v["share"], v["rest"]) if s is not None and r > 0]
        w = sum(r for _, r in sh)
        rest = sum(v["rest"]) / n
        out[f] = {"days": present, "rest": rest, "rew": sum(v["rew"]) / n, "pnl": sum(v["pnl"]) / n,
                  "net": mean, "cts": sum(v["cts"]) / n,
                  "rest_share": sum(v["rest"]) / tot_rest if tot_rest > 0 else None,
                  "net_per_1k": _per1k(sum(v["rew"]), sum(v["pnl"]), sum(v["rest"])),
                  "trade_c": rv.cpc(sum(v["pnl"]), sum(v["cts"])),
                  "sd": round(sd, 2),              # of the family's net from day to day
                  "t": round(mean / (sd / n ** 0.5), 2) if sd > 0 else None,
                  "share": round(sum(s * r for s, r in sh) / w, 5) if w > 0 else None,
                  "share_days": len(sh),
                  "rest3": sum(v["rest"][i] for i in live) / len(live) if live else 0.0,
                  "fills3": sum(v["fills"][i] for i in live) if "fills" in v else None}
    return out


def live_book(st: dict) -> Optional[dict]:
    """R-261203-07: the family's live book when a step would resize nothing it
    rests now -- the window's last LIVE_DAYS days rest under LIVE_REST_FRAC of
    the window's mean ("low"), or took no fill ("no_fills") -- else None (and
    None with IMM_REVIEW_ALLOC_LIVE_GUARD=0)."""
    if not LIVE_GUARD:
        return None
    low = st.get("rest3", 0.0) < LIVE_REST_FRAC * st.get("rest", 0.0)
    no_fills = st.get("fills3") is not None and st["fills3"] <= 0       # None: no fill count to read
    if not (low or no_fills):
        return None
    return {"rest3": round(st.get("rest3", 0.0), 0), "rest30": round(st.get("rest", 0.0), 0),
            "fills3": None if st.get("fills3") is None else int(st["fills3"]), "low": low, "no_fills": no_fills}


def live_groups(days: List[str], families) -> Dict[str, List[Tuple[str, float]]]:
    """{family: [(group, $ resting a day)]}: the dashboard's groups
    (imm_dashboard.family_of, as imm_quoted_windows splits a family) that rested
    anything on `days`, from the day archive; a day missing from the archive
    counts as nothing; biggest first."""
    want = set(families)
    acc: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for d in days:
        blob = rv.load_archive(d)
        if not blob:
            continue
        for t, v in rv.market_rows(blob):
            rest = rv._f(v.get("rest"))
            if rest > 0:
                fam, grp = rv.family_of(rv.series_of(t))
                if fam in want:
                    acc[fam][grp] += rest
    n = len(days) or 1
    return {f: sorted(((g, round(x / n, 0)) for g, x in gs.items()), key=lambda kv: -kv[1])
            for f, gs in acc.items()}


def family_series(days: List[str], families) -> Dict[str, Dict[str, float]]:
    """{family: {series: $ resting a day}} on `days`, from the day archive."""
    want = set(families)
    acc: Dict[str, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for d in days:
        for t, v in rv.market_rows(rv.load_archive(d) or {}):
            rest, s = rv._f(v.get("rest")), rv.series_of(t)
            if rest > 0 and rv.family_of(s)[0] in want:
                acc[rv.family_of(s)[0]][s] += rest / (len(days) or 1)
    return {f: dict(x) for f, x in acc.items()}


# ---------------------------------------------------------------------------
# 2. the margin, measured: the registry's readouts
# ---------------------------------------------------------------------------

def _same(a: dict, b: dict) -> bool:
    return (abs(a["rest_b"] / b["rest_b"] - 1) <= DUP_TOL and abs(a["rest_a"] / b["rest_a"] - 1) <= DUP_TOL)


def _ratio(measured: float, predicted: float) -> Optional[float]:
    if abs(predicted) < 1e-9:
        return None
    return min(max(measured / predicted, CAL_CLIP[0]), CAL_CLIP[1])


def capital_moves(day: date) -> List[dict]:
    """The registry's complete readouts in which the scope's resting $ moved
    MOVE_MIN x or more with the programs' supply steady, one per money (a
    readout read again replaces the earlier; near-identical scopes count
    once)."""
    subj: Dict[str, str] = {}
    latest: Dict[tuple, dict] = {}
    for r in rv._iter_jsonl(os.path.join(rv.REVIEW_DIR, "changes.jsonl")):
        op = r.get("op")
        if op == "register" and r.get("key"):
            subj[r["key"]] = str(r.get("subject") or "")
        elif op == "readout" and isinstance(r.get("result"), dict):
            res = r["result"]
            latest[(json.dumps(res.get("scope_key"), sort_keys=True, default=str), res.get("split"),
                    res.get("horizon"))] = r
    lo = (day - timedelta(days=TRACK_DAYS)).isoformat()
    out: List[dict] = []
    for r in sorted(latest.values(), key=lambda x: str((x.get("result") or {}).get("split") or "")):
        res = r["result"]
        b, a = res.get("before") or {}, res.get("after") or {}
        if res.get("book") or not res.get("complete") or str(res.get("split") or "") < lo \
                or str(res.get("split") or "") > day.isoformat():
            continue
        rb, ra, sup = rv._f(b.get("rest")), rv._f(a.get("rest")), res.get("supply_ratio")
        if rb < MIN_REST or ra <= 0 or sup is None or not SUPPLY_BAND[0] <= rv._f(sup) <= SUPPLY_BAND[1]:
            continue
        k = ra / rb
        if abs(math.log(k)) < math.log(MOVE_MIN):
            continue
        series = list(res.get("series_sample") or [])[:6]
        fams = defaultdict(int)
        for s in series:
            fams[rv.family_of(s)[0]] += 1
        it = {"split": res.get("split"), "scope": str(res.get("scope") or "")[:80], "k": round(k, 3),
              "supply": sup, "rest_b": rb, "rest_a": ra,
              "rew_b": rv._f(b.get("rew")), "rew_a": rv._f(a.get("rew")),
              "pnl_b": rv._f(b.get("pnl")), "pnl_a": rv._f(a.get("pnl")),
              "series": series, "family": max(sorted(fams), key=lambda f: fams[f]) if fams else None,
              "subjects": [subj.get(x, "")[:110] for x in (r.get("keys") or res.get("keys") or [])][:2]}
        it["r_rew"], it["r_pnl"] = readout_ratios(it)
        if not any(_same(it, o) for o in out):
            out.append(it)
    return out


def readout_ratios(m: dict) -> Tuple[Optional[float], Optional[float]]:
    """One readout's measured / predicted change, for rewards and for trading,
    kept in CAL_CLIP; None where it predicted under RATIO_MIN_PRED $/day."""
    pr, pp = m["rew_b"] * (m["k"] - 1), m["pnl_b"] * (m["k"] - 1)
    return (_ratio(m["rew_a"] - m["rew_b"], pr) if abs(pr) >= RATIO_MIN_PRED else None,
            _ratio(m["pnl_a"] - m["pnl_b"], pp) if abs(pp) >= RATIO_MIN_PRED else None)


def family_calibration(moves: List[dict], families) -> Dict[str, Tuple[float, float]]:
    """{family: (c_rew, c_pnl)} for one direction.
    - Each readout is one vote: its ratio, clipped.
    - A family's own mean is shrunk toward the mean of every OTHER family's
      readouts by SHRINK_N readouts; a family with none takes the book's mean.
    - Equal votes, so one big wave cannot set every family's ratio: in the
      first build's dollar-weighted pool, 8 election readouts zeroed all the
      adds.
    - (1.0, 1.0), the proportional model, while the direction has fewer than
      CAL_MIN_N readouts."""
    want = set(families) | {m.get("family") or "?" for m in moves}
    if len(moves) < CAL_MIN_N:
        return {f: (1.0, 1.0) for f in want}
    S = ({}, {})
    N = ({}, {})
    for m in moves:
        f = m.get("family") or "?"
        for j, r in enumerate((m["r_rew"], m["r_pnl"])):
            if r is not None:
                S[j][f] = S[j].get(f, 0.0) + r
                N[j][f] = N[j].get(f, 0) + 1
    tot = [(sum(S[j].values()), sum(N[j].values())) for j in (0, 1)]
    out = {}
    for f in want:
        cs = []
        for j in (0, 1):
            s_f, n_f = S[j].get(f, 0.0), N[j].get(f, 0)
            s_o, n_o = tot[j][0] - s_f, tot[j][1] - n_f
            pool = s_o / n_o if n_o else (s_f / n_f if n_f else 1.0)
            cs.append(round((s_f + SHRINK_N * pool) / (n_f + SHRINK_N), 4))
        out[f] = (cs[0], cs[1])
    return out


def direction(moves: List[dict], cal: Dict[str, Tuple[float, float]]) -> dict:
    """Predicted (proportional, from the before-window) against measured, for
    one direction's readouts: the dollar totals for the record, and by family
    the readouts' own ratios beside the calibration the model uses."""
    n = len(moves)
    S = defaultdict(float)
    by: Dict[str, dict] = {}
    for i in moves:
        S["pred_rew"] += i["rew_b"] * (i["k"] - 1)
        S["meas_rew"] += i["rew_a"] - i["rew_b"]
        S["pred_pnl"] += i["pnl_b"] * (i["k"] - 1)
        S["meas_pnl"] += i["pnl_a"] - i["pnl_b"]
        S["d_rest"] += i["rest_a"] - i["rest_b"]
        S["rest_b"] += i["rest_b"]
        S["net_b"] += i["rew_b"] + i["pnl_b"]
        f = i.get("family") or "?"
        b = by.setdefault(f, {"family": f, "n": 0, "d_rest": 0.0, "pred_rew": 0.0, "meas_rew": 0.0,
                              "r_rew": [], "r_pnl": []})
        b["n"] += 1
        b["d_rest"] += i["rest_a"] - i["rest_b"]
        b["pred_rew"] += i["rew_b"] * (i["k"] - 1)
        b["meas_rew"] += i["rew_a"] - i["rew_b"]
        for key in ("r_rew", "r_pnl"):
            if i[key] is not None:
                b[key].append(i[key])
    fams = []
    for b in sorted(by.values(), key=lambda b: -abs(b["d_rest"])):
        c = cal.get(b["family"]) or (1.0, 1.0)
        fams.append({"family": b["family"], "n": b["n"], "d_rest": round(b["d_rest"], 0),
                     "pred_rew": round(b["pred_rew"], 2), "meas_rew": round(b["meas_rew"], 2),
                     "own_rew": round(sum(b["r_rew"]) / len(b["r_rew"]), 3) if b["r_rew"] else None,
                     "own_pnl": round(sum(b["r_pnl"]) / len(b["r_pnl"]), 3) if b["r_pnl"] else None,
                     "c_rew": c[0], "c_pnl": c[1]})
    pool = {j: [m[j] for m in moves if m[j] is not None] for j in ("r_rew", "r_pnl")}
    return {"n": n, "calibrated": n >= CAL_MIN_N,
            "pred_rew": round(S["pred_rew"], 2), "meas_rew": round(S["meas_rew"], 2),
            "pred_pnl": round(S["pred_pnl"], 2), "meas_pnl": round(S["meas_pnl"], 2),
            "d_rest": round(S["d_rest"], 2),
            "pool_rew": round(sum(pool["r_rew"]) / len(pool["r_rew"]), 3) if pool["r_rew"] else None,
            "pool_pnl": round(sum(pool["r_pnl"]) / len(pool["r_pnl"]), 3) if pool["r_pnl"] else None,
            "marginal_per_1k": (round(1000 * (S["meas_rew"] + S["meas_pnl"]) / S["d_rest"], 2)
                                if S["d_rest"] else None),
            "average_per_1k": round(1000 * S["net_b"] / S["rest_b"], 2) if S["rest_b"] > 0 else None,
            "by_family": fams,
            "moves": [{k: v for k, v in m.items() if k not in ("r_rew", "r_pnl")}
                      for m in sorted(moves, key=lambda i: -abs(i["rest_a"] - i["rest_b"]))[:6]]}


# ---------------------------------------------------------------------------
# 3. the model, and what changed lately
# ---------------------------------------------------------------------------

def gain(rew: float, pnl: float, share: Optional[float], k: float, c_rew: float, c_pnl: float) -> float:
    """The change in net $/day from a size step k: rewards by the share model,
    trading in proportion, each scaled by its calibration."""
    s = min(max(share or 0.0, 0.0), 0.95)
    return c_rew * rew * (k / (k * s + 1 - s) - 1) + c_pnl * pnl * (k - 1)


def recent_changes(day: date) -> Dict[str, List[dict]]:
    """{family: [{"day", "key", "subject", "expect_usd_day"}]}: registered
    changes that went live in the RECENT_DAYS ET days to `day` and name the
    family or its series (a83dab0, the 11/25 Carbon Arc unwinds, is scoped by
    family). Book-wide changes are not counted: one lands almost every day,
    and counting them would hold every family forever. expect_usd_day is the
    change's expected move in net $/day as its scope row gives it (None when
    none does: the prose "expect" is not read for a number)."""
    s, _ = rv.et_bounds(day - timedelta(days=RECENT_DAYS - 1))
    _, e = rv.et_bounds(day)
    reg: Dict[str, dict] = {}
    for r in rv._iter_jsonl(os.path.join(rv.REVIEW_DIR, "changes.jsonl")):
        k = r.get("key")
        if not k:
            continue
        if r.get("op") == "register":
            reg[k] = dict(r)
        elif k in reg and r.get("op") == "live" and r.get("live_at") is not None:
            reg[k]["live_at"] = r["live_at"]
        elif k in reg and r.get("op") == "scope":
            if isinstance(r.get("scope"), dict):
                reg[k]["scope"] = r["scope"]
            if rv.usd_day(r.get("expect_usd_day")) is not None:
                reg[k]["expect_usd_day"] = rv.usd_day(r["expect_usd_day"])
    out: Dict[str, List[dict]] = defaultdict(list)
    for k, r in reg.items():
        ts = r.get("live_at")
        if ts is None or not s <= rv._f(ts) < e:
            continue
        sc = r.get("scope") or {}
        fams = {rv.family_of(x)[0] for x in (sc.get("series") or [])} | {str(x) for x in (sc.get("families") or [])}
        for f in sorted(fams):
            out[f].append({"day": datetime.fromtimestamp(rv._f(ts), rv.ET).date().isoformat(), "key": k,
                           "subject": str(r.get("subject") or "")[:110],
                           "expect_usd_day": rv.usd_day(r.get("expect_usd_day"))})
    return dict(out)


def holdout_arm(family: str, series: str) -> str:
    """"step" or "hold": a series' arm in an ADD HOLDOUT on its family, fixed by
    a hash (the bot's size split test, size_test_arm, splits the same way)."""
    return ("step" if hashlib.sha256(f"{HOLDOUT_SALT}:{family}:{series}".encode()).digest()[0] % 2
            else "hold")


# CAN THE HOLDOUT RUN, AND COULD IT TELL (R-261230-09; Jack 2026-12-31: "Do 1,2"). Until 12/31 the
# card said the bot's size split test was "book-wide today, so running this needs a family filter",
# five days after the filter shipped (12/26, IMM_SIZE_TEST_FAMILY): a sentence, not a check. Now the
# knob is read off the bot's source, and two things that sentence hid are measured before a card
# asks for anything:
#   - WHO STEPS, by the bot's own size_test_arm in a process of its own. It leaves out what Jack
#     sized by hand, so a family can have no series to step (Rotten Tomatoes on 12/30: KXRT and the
#     rest excluded, 0 of its series): that holdout waits, resizing nothing;
#   - THE EXPECTED t after read_days: the step half's modelled gain over the noise of the two
#     halves' gap (the family's day-to-day SD, over the root of the days). Weather on 12/30: $12 a
#     day against an SD of $233, t 0.14, so no reading of it could tell the step from nothing.
# The scorer also takes off a baseline gap with noise of its own, so the real t is lower still.
_ARMS_SRC = ("import json, sys\n"
             "names = json.load(sys.stdin)\n"
             "import incentive_mm as imm\n"
             "print('ARMS ' + json.dumps({s: imm.size_test_arm(s) for s in names}))\n")


def bot_arms(family: str, series: List[str]) -> dict:
    """{"arms": {series: "test" | "control" | None}} from the bot's own
    size_test_arm with this holdout's knobs set and the launcher's env, or
    {"why": what stopped the check}. Read-only: the bot's module in a process
    of its own, whose environment ends with it."""
    try:
        with open(os.path.join(rv.LIVE_REPO, "incentive_mm.py"), encoding="utf-8", errors="replace") as fh:
            has_knob = re.search(rf"environ\.get\(\s*[\"']{HOLDOUT_KNOB}[\"']", fh.read()) is not None
    except OSError:
        return {"why": "the bot's source could not be read"}
    if not has_knob:
        return {"why": f"the bot's source has no {HOLDOUT_KNOB}: its split test is book-wide", "no_knob": True}
    if not series:
        return {"why": "the day archive names no series of the family"}
    try:
        env = dict(os.environ)
        imm_launcher_env.apply(imm_launcher_env.launcher_env(
            os.path.join(rv.LIVE_REPO, "run_incentive_mm.ps1")), env)
        env.update({HOLDOUT_KNOB: family, "IMM_SIZE_TEST_SALT": f"{HOLDOUT_SALT}:{family}",
                    "PYTHONIOENCODING": "utf-8"})
        p = subprocess.run([sys.executable, "-c", _ARMS_SRC], cwd=rv.LIVE_REPO, env=env,
                           input=json.dumps(sorted(series)), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=ARMS_TIMEOUT)
        line = [ln for ln in (p.stdout or "").splitlines() if ln.startswith("ARMS ")]
        if p.returncode or not line:
            err = ((p.stderr or "").strip().splitlines() or ["no output"])[-1]
            return {"why": f"the bot's module did not answer: {err[:160]}"}
        return {"arms": json.loads(line[-1][5:])}
    except Exception as e:  # noqa: BLE001 -- a check that fails says so; the section still prints
        return {"why": f"the bot's module did not answer: {type(e).__name__}"}


def holdout_check(h: dict, sd: float, series: Dict[str, float]) -> dict:
    """What an add holdout would do, and whether its reading could tell:
    {"verdict": "runs" | "blind" | "empty" | "no knob", "why": what could not be
    checked, "step" / "hold" / "out": [series, $ resting a day], "gain": the step
    half's modelled $/day, "sd": the halves' gap's, "t", "days_t2"}. "empty" =
    no series steps or none holds; "blind" = the expected t is under HOLDOUT_MIN_T."""
    got = bot_arms(h["family"], list(series))
    out: dict = {"why": got.get("why")}
    f_step = f_hold = 0.5                       # not checked: the halves as the card always took them
    if got.get("arms") is not None:
        tot = sum(series.values()) or 1.0
        for name, arm in (("step", "test"), ("hold", "control"), ("out", None)):
            mine = [s for s in series if got["arms"].get(s) == arm]
            out[name] = [len(mine), round(sum(series[s] for s in mine), 0)]
        out["steps"] = sorted((s for s in series if got["arms"].get(s) == "test"), key=lambda s: -series[s])[:8]
        if not out["step"][0] or not out["hold"][0]:
            return dict(out, verdict="empty")
        f_step, f_hold = out["step"][1] / tot, out["hold"][1] / tot
    gain_, gap = h["p50"] * f_step, sd * (f_step + f_hold) ** 0.5
    if gap > 0 and gain_ > 0:
        t1 = gain_ / gap                        # the expected t of one day
        out.update(gain=round(gain_, 2), sd=round(gap, 2), t=round(t1 * h["read_days"] ** 0.5, 2),
                   days_t2=int(math.ceil((2.0 / t1) ** 2)))
    out["verdict"] = ("no knob" if got.get("no_knob") else
                      "blind" if out.get("t") is not None and out["t"] < HOLDOUT_MIN_T else "runs")
    return out


def holdout_lines(h: dict) -> List[str]:
    """The launcher's lines that start this holdout (PowerShell's own env, not
    the bot's cmd line: a family's name can hold an "&")."""
    return [f'$env:{k} = "{v}"' for k, v in (
        (HOLDOUT_KNOB, h["family"]), ("IMM_SIZE_TEST_SALT", f"{h.get('salt')}:{h['family']}"),
        ("IMM_SIZE_TEST_MULT", f"{h['k']:g}"), ("IMM_SIZE_TEST_DAYS", str(h.get("read_days"))),
        ("IMM_SIZE_TEST_FROM", "<the ET day it starts, YYYY-MM-DD>"))]


def gate(cands: List[dict]) -> Tuple[List[dict], List[dict], List[dict]]:
    """(proposals, holdouts, waits) from the candidates that clear the bar
    (R-261205-10; see the module doc): a family no change touched in
    RECENT_DAYS is proposed; an add on one that changed is proposed when
    every change has an expected move under its p10, else held out; the rest
    wait. All proposals then holdouts, best p50 first."""
    props, holdouts, waits = [], [], []
    for c in cands:
        if not c["recent"]:
            props.append(c)
        elif not HOLDOUT or c["kind"] != "add":
            waits.append(c)
        else:
            open_ = [r for r in c["recent"]
                     if r.get("expect_usd_day") is None or r["expect_usd_day"] >= c["p10"]]
            if not open_:
                props.append(dict(c, beside=c["recent"]))
            else:
                holdouts.append(dict(c, kind="holdout", salt=HOLDOUT_SALT, read_days=HOLDOUT_DAYS,
                                     arm_capital=round(c["capital"] / 2, 0),
                                     carries=[r["key"] for r in c["recent"]],
                                     unknown=[r["key"] for r in open_]))
    best = lambda xs: sorted(xs, key=lambda c: -c["p50"])[:MAX_PROPOSALS]    # noqa: E731
    return best(props), best(holdouts), waits


def _pct(xs: List[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))]


def _cal_draws(moves: List[dict], families, rnd: random.Random) -> List[Dict[str, Tuple[float, float]]]:
    """BOOT per-family calibrations from the direction's readouts resampled
    (family_calibration on each resample); (1.0, 1.0) for every family while
    the direction is uncalibrated."""
    fams = list(families)
    if len(moves) < CAL_MIN_N:
        one = {f: (1.0, 1.0) for f in fams}
        return [one] * BOOT
    return [family_calibration([moves[rnd.randrange(len(moves))] for _ in moves], fams)
            for _ in range(BOOT)]


def _q(xs: List[float]) -> dict:
    return {"p10": round(_pct(xs, 0.10), 2), "p50": round(_pct(xs, 0.50), 2), "p90": round(_pct(xs, 0.90), 2),
            "p_gain": round(sum(1 for x in xs if x > 0) / len(xs), 3)}


def sec_allocation(day: date, log: bool = True) -> dict:
    """Evidence section 14. `log` appends the day's proposals to
    moat/allocation.jsonl (once a day)."""
    days, fams = window_days(day)
    stats = family_stats(days, fams)
    moves = capital_moves(day)
    adds_m = [m for m in moves if m["k"] > 1]
    cuts_m = [m for m in moves if m["k"] < 1]
    names = list(stats)
    cal_pt = {"add": family_calibration(adds_m, names), "cut": family_calibration(cuts_m, names)}
    adds, cuts = direction(adds_m, cal_pt["add"]), direction(cuts_m, cal_pt["cut"])
    rnd = random.Random(day.toordinal())         # the same day gives the same intervals
    n = len(days)
    idx = [[rnd.randrange(n) for _ in range(n)] for _ in range(BOOT)] if n else []
    cal = {"add": _cal_draws(adds_m, names, rnd), "cut": _cal_draws(cuts_m, names, rnd)}
    recent = recent_changes(day)
    rows, cands = [], []
    for f, st in sorted(stats.items(), key=lambda kv: -kv[1]["rest"]):
        v = fams[f]
        boot = {"cut": [], "add": [], "net_per_1k": []}
        for b, ix in enumerate(idx):
            rew = sum(v["rew"][i] for i in ix) / n
            pnl = sum(v["pnl"][i] for i in ix) / n
            rest = sum(v["rest"][i] for i in ix) / n
            if rest > 0:
                boot["net_per_1k"].append(1000.0 * (rew + pnl) / rest)
            for kind, k in (("cut", STEP_DOWN), ("add", STEP_UP)):
                c_rew, c_pnl = cal[kind][b][f]
                boot[kind].append(gain(rew, pnl, st["share"], k, c_rew, c_pnl))
        row = dict(st, family=f, recent=recent.get(f) or [],
                   cal={"add": cal_pt["add"][f], "cut": cal_pt["cut"][f]},
                   cut=_q(boot["cut"]) if boot["cut"] else None,
                   add=_q(boot["add"]) if boot["add"] else None,
                   net_per_1k_q=_q(boot["net_per_1k"]) if boot["net_per_1k"] else None)
        rows.append(row)
        if st["days"] < MIN_DAYS:
            continue
        for kind, k in (("cut", STEP_DOWN), ("add", STEP_UP)):
            q = row[kind]
            if q and q["p10"] > 0 and q["p50"] >= MIN_GAIN:
                cands.append({"family": f, "kind": kind, "k": round(k, 3), **q,
                              "capital": round(st["rest"] * (k - 1), 0), "rest": round(st["rest"], 0),
                              "net_per_1k": st["net_per_1k"], "t": st["t"], "share": st["share"],
                              "days": st["days"], "recent": row["recent"],
                              "cal": {"rew": cal_pt[kind][f][0], "pnl": cal_pt[kind][f][1]}})
    # R-261203-07: a move on a family whose live book is gone resizes nothing: it waits, naming
    # the groups that still rest (before the gate, so no proposal or holdout is priced on it)
    live_days = days[-LIVE_DAYS:]
    live_waits = [dict(c, live=live_book(stats[c["family"]])) for c in cands if live_book(stats[c["family"]])]
    cands = [c for c in cands if not live_book(stats[c["family"]])]
    if live_waits:
        grp = live_groups(live_days, {c["family"] for c in live_waits})
        for c in live_waits:
            c["live"].update(days=len(live_days), groups=(grp.get(c["family"]) or [])[:6],
                             groups_n=len(grp.get(c["family"]) or []))
    props, holdouts, waits = gate(cands)
    # R-261230-09: what each holdout would resize, and whether its reading could tell
    if holdouts:
        by_series = family_series(live_days, {h["family"] for h in holdouts})
        for h in holdouts:
            h["check"] = holdout_check(h, stats[h["family"]]["sd"], by_series.get(h["family"]) or {})
            h["lines"] = holdout_lines(h)
        waits = [h for h in holdouts if h["check"]["verdict"] == "empty"] + waits
        holdouts = [h for h in holdouts if h["check"]["verdict"] != "empty"]
    waits = sorted(live_waits, key=lambda c: -c["p50"]) + waits
    experiment = None
    if not any(p["kind"] == "add" for p in props):
        best = [r for r in rows if r["days"] >= MIN_DAYS and not r["recent"] and r.get("net_per_1k_q")
                and r["net_per_1k_q"]["p10"] > 0 and (r.get("t") or 0) >= EXP_MIN_T and not live_book(r)]
        if best:
            r = max(best, key=lambda r: r["net_per_1k_q"]["p10"])
            ca, cp = cal_pt["add"][r["family"]]
            experiment = {"family": r["family"], "kind": "experiment", "k": EXP_STEP,
                          "cal": {"rew": ca, "pnl": cp},
                          "capital": round(r["rest"] * (EXP_STEP - 1), 0), "rest": round(r["rest"], 0),
                          "net_per_1k": r["net_per_1k"], "net_per_1k_p10": r["net_per_1k_q"]["p10"],
                          "t": r["t"], "share": r["share"],
                          "proportional": round(gain(r["rew"], r["pnl"], r["share"], EXP_STEP, 1.0, 1.0), 2),
                          "calibrated": round(gain(r["rew"], r["pnl"], r["share"], EXP_STEP, ca, cp), 2)}
    tot = {k: sum(r[k] for r in rows) for k in ("rest", "rew", "pnl")}
    out = {"window": {"days": n, "from": days[0] if days else None, "to": days[-1] if days else None,
                      "live_days": live_days},
           "book": {"rest": round(tot["rest"], 0), "net": round(tot["rew"] + tot["pnl"], 2),
                    "net_per_1k": _per1k(tot["rew"], tot["pnl"], tot["rest"]),
                    "rew_per_1k": (1000.0 * tot["rew"] / tot["rest"] if tot["rest"] > 0 else None)},
           "track": {"adds": adds, "cuts": cuts, "moves": len(moves)},
           "steps": {"cut": STEP_DOWN, "add": STEP_UP, "experiment": EXP_STEP},
           "families": rows[:20], "proposals": props, "holdouts": holdouts, "experiment": experiment,
           "waits": waits[:6],
           "rules": {"min_gain": MIN_GAIN, "recent_days": RECENT_DAYS, "min_days": MIN_DAYS,
                     "move_min": MOVE_MIN, "supply_band": list(SUPPLY_BAND), "holdout": HOLDOUT,
                     "holdout_days": HOLDOUT_DAYS, "live_guard": LIVE_GUARD, "live_days": LIVE_DAYS,
                     "live_rest_frac": LIVE_REST_FRAC}}
    out["logged"] = log_day(day, out) if log else 0
    return out


def log_day(day: date, sec: dict) -> int:
    """Append the day's proposals (or one "none" row) to moat/allocation.jsonl,
    once per day: the track record of what the model said, kept forever."""
    path = os.path.join(rv.MOAT_DIR, ALLOC_LOG)
    iso = day.isoformat()
    if any(r.get("day") == iso for r in rv._iter_jsonl(path)):
        return 0
    book = {k: {x: sec["track"][k].get(x) for x in ("n", "calibrated", "pool_rew", "pool_pnl", "marginal_per_1k")}
            for k in ("adds", "cuts")}
    rows = [dict({k: v for k, v in p.items() if k != "recent"}, day=iso, book_cal=book)
            for p in list(sec["proposals"]) + list(sec.get("holdouts") or [])]
    if sec.get("experiment"):
        rows.append(dict(sec["experiment"], day=iso, book_cal=book))
    if not rows:
        rows = [{"day": iso, "kind": "none", "book_cal": book, "families": len(sec["families"])}]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True, default=str) + "\n")
    return len(rows)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--day", help="ET day (default: yesterday)")
    a = ap.parse_args(argv)
    day = date.fromisoformat(a.day) if a.day else (datetime.now(rv.ET).date() - timedelta(days=1))
    sec = sec_allocation(day, log=False)
    L: List[str] = []
    rv.render_allocation(sec, L.append)
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
