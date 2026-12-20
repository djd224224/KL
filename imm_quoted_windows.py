#!/usr/bin/env python3
"""Quoted windows: the ET hours where the families the bot ALREADY quotes lose
or earn -- the second generator of the IMM daily review's trading ideas
(imm_ideas.py's first one takes the pools the bot skips). Deterministic and
read-only on the bot; nothing here imports incentive_mm.

Jack 2026-11-27: "IMM review should investigate and bring trading ideas like
the 'mlb overnight' one based on looking at the data". The RCP weekly's 08-12
ET weekday stand-down (d4d28c2, 11/26) was found this way by hand: its weekday
morning fills lost -$308 to settlement over five weeks, against ~$93 of
modelled rewards in those hours. This scan asks every quoted group the same
question every morning, both ways:

  STAND DOWN  a block whose fills lose more than it earns: the daily net
              (rewards + trading) below zero beyond the noise.
  LEAN IN     a quiet block with a strong net per $1k resting: the daily net
              above zero beyond the noise, its net per $1k-day resting at
              least LEAN_RATIO x the group's other hours', its fills per $
              resting at most QUIET_RATIO x theirs, and its 4h mark-out no more
              than LEAN_MARKOUT_C worse than theirs.

Per (family, group) -- imm_dashboard.family_of, the dashboard's grouping --
and ET block (BLOCKS), over the WINDOW_DAYS ET days to the review day:

  REWARDS   MODELLED: the cycle-log accrual per series and ET hour that
            imm_review keeps in daily_review/moat/hourly/D.csv (est_frac x
            pool x the cycle gap, capped at 900 s: the dashboard's rule, so a
            day's hours sum to the day archive's rew). A day with no hourly
            file is left out whole: its fills without its rewards would read
            as a loss.
  TRADING   MEASURED at the last trade: every fill of ours in the block
            (fills_<utc>.jsonl), pads and takers included, marked to date --
            Kalshi's settlement once the market settled (the bot's
            settlements sink, else the dashboard's market record), the bot's
            own last-trade mark while it holds the market (the newest position
            snapshot in marks_<utc>.jsonl), else the market record's value now
            (the dashboard's markets_meta.json). That is the dashboard's own
            to-date mark (build_now_values). Carry to settlement is what sank
            the RCP mornings (-18c a contract, against -2 to -4c at 1h), so the
            to-date mark decides. The dashboard's per-fill marks at 5 min and
            4 h (markouts_h.json) split a loss into pick-off (by 4h) and carry
            (after it).
  NO NEW SINK: the per-fill marks a sink would log exist already (the
            dashboard takes them from the bot's position snapshots and keeps
            them), and a to-date value has to be read again as prices move
            until the market settles, which a line written once cannot do.
            Reading here also covers the history the day it lands, and needs
            no bot change (no restart, no bot test run).
  PAID HOURS ONLY: a cell holds the hours whose series had a paying pool
            (the hourly moat's pool above 0). At a $0 pool the bot is closing
            inventory -- unwind orders, or what still rests after a program
            ended -- which is no quoting decision, so that resting and those
            fills stay out of every test and are reported apart (inputs.unpaid,
            and per cell unpaid_fills / unpaid_trading); "live" is resting on a
            paying pool in the last 2 days. 11/27: the dry run called a STAND
            DOWN on Carbon Arc *POS, whose pool was $0 from 11/12 while the
            bot rested ~$48k-hours a day of breakeven unwinds until 11/25.
  TAGGED INCIDENTS OUT: a fill on a market-day inside a tagged incident's
            scope (daily_review/moat/incidents.json: open or ruled, by the
            review's own scope test, imm_review._tagging_incidents, so series,
            series_re, events, prefixes, from and to mean here what they mean
            in section 0b's tax) is a one-off with a mechanism of its own, not
            a quoting decision of that hour. It stays out of every cell figure
            and test, and of the group's other hours, like the tax read
            without incidents: rewards kept whole. The cell says how many days
            and dollars were left out (rec["incident"]: the figures with them,
            and whether it clears the losers bar with them), and the
            scan lists those cells. An OPEN incident's loss is still running:
            its cell says so, and no LEAN IN is called over it. 12/19: the
            biggest loser on the board, General elections 07-12 ET at -$3,231
            over 28 days, was one taker sweep on 12/16 (-$3,383 in one hour)
            whose rule shipped the same day; the review ruled a stand-down out
            by hand. IMM_QUOTED_WINDOWS_INCIDENTS=0 counts every day, as
            before; a missing or unreadable registry does the same and says so.
  STATS     per cell, the daily nets over the window's days with something
            resting in the block or a fill in it; a two-sided sign-flip
            permutation p (exact to EXACT_MAX days); BH q over every cell
            tested; the smallest daily effect the test can see at 80% power
            (mde_day). No call before MIN_DAYS days.
  CHECKS    the group's hourly profile (to pick the exact hours), weekday vs
            weekend, the share of the loss from its worst event (ONE EVENT
            over ONE_EVENT), the share settled, the size multiple in force,
            and whether its quoting already fell away over the last
            RECENT_DAYS days (a change someone made: the review checks git log
            before offering it).
  TIE-OUT   every day of the window, the hours' rewards against the day
            archive's rew, the 4h mark-outs against its m4, the fills against
            its count: the hand check, every run.

The knobs (the skill's step 5b): a lean-in is IMM_SERIES_HOUR_MULT in
run_incentive_mm.ps1 ('PREFIX:LO-HI:MULT', hours inclusive, MULT above 0;
restart_imm.ps1 -Task). A stand-down has no generic knob: a size cut is the
same IMM_SERIES_HOUR_MULT at 0.25-0.5; a full stand-down is a SeriesOverride
blackout_et (+ blackout_weekdays_only) for the series in incentive_mm.py, the
RCP weekly's way (d4d28c2), or a new env knob read by series_in_blackout.

  python imm_quoted_windows.py --day 2026-11-26     # prints the scan
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import os
import random
import sys
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_logfiles  # noqa: E402  (stdlib only: plain or .gz day files)

ET = ZoneInfo("America/New_York")
STATUS_DIR = os.environ.get("IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")

BLOCKS = (("00-07", 0, 7), ("07-12", 7, 12), ("12-17", 12, 17), ("17-24", 17, 24))
WINDOW_DAYS = 28               # a weekly family has 4 events in it (RCP: 2-3 in 14 days)
MIN_DAYS = 5                  # days with quoting in the block before any call
MIN_CELL_REW = 5.0            # $ of modelled rewards over the window ...
MIN_CELL_CTS = 200            # ... or contracts filled: below both, too little to test
Q_MAX = 0.10
LEAN_RATIO = 1.5              # net per $1k-day resting vs the group's other hours
QUIET_RATIO = 0.5             # fills per $ resting vs the group's other hours
LEAN_MARKOUT_C = 2.0          # 4h mark-out at most this much worse (c a contract)
LEAN_STEP = 1.5               # the size step a lean-in is priced at
# incentive_mm TOTAL_SIZE_MULT_CAP. It is no bar to a lean-in (12/09, Jack: "Yes, fix it"): the bot
# trims only the deep-reference size with it (capped_ref_mult: hour x ref <= the cap, the ref
# lever never below x1, "so an hour mult alone can still exceed the cap"), never the hour
# multiple a lean-in sets. Until 12/09 classify() refused any block whose hour_mult x LEAN_STEP
# passed it ("near the cap"); a replay of the 12 review days 11/27-12/08 found it decided no
# cell, but 14 of the 17 earning cells past the relative test sat above x3.33. Past it, a
# lean-in's deep rungs do not grow, so its prize is an upper bound and says so (prize()).
SIZE_CAP = 5.0
ONE_EVENT = 0.6               # the worst event's share of the trading loss
RECENT_DAYS = 2
RECENT_FELL = 0.3             # the block's resting fell under this share of its usual
EXACT_MAX = 30                # sign-flip p exact (meet in the middle) up to this many days
PERM_N = 20000                # ... sampled past it
MIN_EVENTS = 3                # events with a valued fill in the cell before a call: fewer is THIN ...
THIN_TRADING = 0.25           # ... when its trading is at least this share of its rewards (a quiet,
                              #     rewards-only block is no thinner for having few fills)
MIN_VALUED = 0.9              # the share of a cell's contracts with a value now before a call
MDE_Z = 1.96 + 0.8416         # two-sided 5%, 80% power
TIE_REW, TIE_M4 = 0.05, 0.05  # $ a day: a bigger gap against the day archive is a data finding
SHOW = 12
NEAR_Q = 0.30
MIN_PRIZE_DAY = 2.0           # $ a day, modelled: a smaller call is not worth Jack's time
LOSER_USD, LOSER_DAY = 50.0, 2.0   # a cell this far under water is listed, called or not
LEAN_MIN_REST_H = 100.0       # resting $-hours a day on both sides before a day pairs
# TAGGED INCIDENTS OUT (review R-261219-05; Jack 2026-12-20: "do 1, 2, 7, 10"): fills on the
# market-days inside a tagged incident's scope stay out of every cell. "0" counts every day.
INCIDENTS_ENV = "IMM_QUOTED_WINDOWS_INCIDENTS"
INCIDENT_SHOW_USD = 1.0       # a cell is listed when its incident days carry at least this much trading


def _f(v, d: float = 0.0) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return d
    return x if math.isfinite(x) else d


def _fn(v) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def ts_of(s) -> Optional[float]:
    if s is None or s == "":
        return None
    if isinstance(s, (int, float)):
        return float(s)
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def et_bounds(day: date) -> Tuple[float, float]:
    s = datetime.combine(day, dtime(0), tzinfo=ET).timestamp()
    e = datetime.combine(day + timedelta(days=1), dtime(0), tzinfo=ET).timestamp()
    return s, e


def block_of(hour: int) -> str:
    for name, h0, h1 in BLOCKS:
        if h0 <= hour < h1:
            return name
    return BLOCKS[-1][0]


def _r(x, n: int = 2):
    return None if x is None else round(x, n)


# ---- the dashboard's grouping -----------------------------------------------------

_FAM: Dict[str, Tuple[str, str]] = {}


def default_family_fn(cache_dir: str) -> Callable[[str], Tuple[str, str]]:
    """imm_dashboard.family_of (its series records in cache_dir), else the
    series itself."""
    fn = None
    try:
        import imm_dashboard  # light: constants + pure functions; no bot import
        if os.path.normcase(getattr(imm_dashboard, "CACHE_DIR", "")) != os.path.normcase(cache_dir):
            imm_dashboard.CACHE_DIR = cache_dir
        fn = imm_dashboard.family_of
    except Exception:  # noqa: BLE001
        fn = None

    def fam(series: str) -> Tuple[str, str]:
        if series in _FAM:
            return _FAM[series]
        out = (series, series)
        if fn:
            try:
                out = tuple(fn(series))[:2]
            except Exception:  # noqa: BLE001
                out = (series, series)
        _FAM[series] = out
        return out
    return fam


# ---- inputs -------------------------------------------------------------------

def _iter_jsonl(path: str) -> Iterable[dict]:
    try:
        fh = imm_logfiles.open_text(imm_logfiles.resolve(path), encoding="utf-8", errors="replace")
    except OSError:
        return
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def _load_json(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _utc_days(t0: float, t1: float) -> List[str]:
    d = datetime.fromtimestamp(t0, timezone.utc).date()
    end = datetime.fromtimestamp(t1, timezone.utc).date()
    out = []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def load_hourly(review_dir: str, days: List[date]) -> Tuple[Dict[str, List[dict]], List[str]]:
    """{iso: rows} from moat/hourly/D.csv for the days that have one, and the
    days that have none."""
    import csv
    have, missing = {}, []
    for d in days:
        p = os.path.join(review_dir, "moat", "hourly", d.isoformat() + ".csv")
        try:
            with open(p, encoding="utf-8", newline="") as fh:
                have[d.isoformat()] = list(csv.DictReader(fh))
        except OSError:
            missing.append(d.isoformat())
    return have, missing


def load_fills(status_dir: str, t0: float, t1: float) -> List[dict]:
    """The bot's fills in [t0, t1), once each (the sink writes a fill twice
    now and then around the UTC file roll; Kalshi's fill id is unique) --
    imm_dashboard.load_fills' reading."""
    out, seen = [], set()
    for u in _utc_days(t0, t1 - 1):
        for r in _iter_jsonl(os.path.join(status_dir, f"fills_{u}.jsonl")):
            ts = _f(r.get("ts"))
            t = r.get("ticker")
            if not ts or not t or not (t0 <= ts < t1):
                continue
            side = r.get("our_book_side")
            if side not in ("bid", "ask"):
                sa = (r.get("side"), r.get("action"))
                side = "bid" if sa in (("yes", "buy"), ("no", "sell")) else "ask"
            cnt = _f(r.get("count"))
            fid = r.get("fill_id") or f"{t}:{ts}:{cnt}"
            if fid in seen:
                continue
            seen.add(fid)
            out.append({"id": fid, "ts": ts, "t": t, "s": r.get("series") or t.split("-")[0],
                        "ev": r.get("event_ticker") or t.rsplit("-", 1)[0], "side": side,
                        "px": _f(r.get("yes_price_cents")), "n": cnt,
                        "taker": bool(r.get("is_taker")), "pad": bool(r.get("is_pad"))})
    out.sort(key=lambda x: x["ts"])
    return out


def load_settlements(status_dir: str, t0: float, t1: float) -> Dict[str, float]:
    """{ticker: YES value in cents} for the markets the bot saw settle."""
    out = {}
    for u in _utc_days(t0, t1):
        for r in _iter_jsonl(os.path.join(status_dir, f"settlements_{u}.jsonl")):
            t, res = r.get("ticker"), str(r.get("result") or "").lower()
            if not t:
                continue
            if res in ("yes", "no"):
                out[t] = 100.0 if res == "yes" else 0.0
            elif res == "scalar" and _fn(r.get("settle_price_cents")) is not None:
                out[t] = float(r["settle_price_cents"])
    return out


HELD_TAIL_BYTES = 6 * 1024 * 1024


def latest_held_marks(status_dir: str, now_ts: float) -> Tuple[Dict[str, float], Optional[float]]:
    """The bot's own value of every market it holds, from the newest position
    snapshot (marks_<utc>.jsonl): Kalshi's last trade, else the bot's mark.
    The newest snapshot may still be half-written: then the one before."""
    rows, at = latest_snapshot(status_dir, now_ts)
    out = {}
    for t, r in rows.items():
        v = _fn(r.get("last_cents"))
        if v is None:
            v = _fn(r.get("mark_cents"))
        if v is not None:
            out[t] = v
    return out, at


def latest_snapshot(status_dir: str, now_ts: float) -> Tuple[Dict[str, dict], Optional[float]]:
    """{ticker: row} of the newest whole position snapshot in the marks sink
    (pos, avg_cents, mark_cents, last_cents, series, ...), and its time. A row
    counts toward a snapshot's size only with a value (last or mark), as the
    held marks always have; the newest may still be half-written: then the one
    before."""
    for u in reversed(_utc_days(now_ts - 2 * 86400, now_ts)):
        p = imm_logfiles.resolve(os.path.join(status_dir, f"marks_{u}.jsonl"))
        try:
            size = imm_logfiles.orig_size(p)
        except OSError:
            continue
        snaps: Dict[str, Dict[str, dict]] = defaultdict(dict)
        try:
            if imm_logfiles.is_gz(p):
                with imm_logfiles.open_bin(p) as fh:
                    data = fh.read()
                start = max(0, len(data) - HELD_TAIL_BYTES)
                data = data[start:]
            else:
                start = max(0, size - HELD_TAIL_BYTES)
                with open(p, "rb") as fh:
                    fh.seek(start)
                    data = fh.read()
        except OSError:
            continue
        lines = data.splitlines()
        if start > 0:
            lines = lines[1:]          # the read began mid-line
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            t, ts = r.get("ticker"), r.get("ts")
            if not t or not ts:
                continue
            if _fn(r.get("last_cents")) is not None or _fn(r.get("mark_cents")) is not None:
                snaps[ts][t] = r
        if not snaps:
            continue
        order = sorted(snaps, key=lambda s: ts_of(s) or 0.0)
        use = order[-1]
        if len(order) > 1 and len(snaps[order[-1]]) < 0.9 * len(snaps[order[-2]]):
            use = order[-2]
        return dict(snaps[use]), ts_of(use)
    return {}, None


def now_values(tickers: Iterable[str], settle: Dict[str, float], held: Dict[str, float],
               meta: Dict[str, dict]) -> Dict[str, Tuple[float, str]]:
    """{ticker: (YES value now in cents, source)}: the settlement, else the
    bot's own mark while it holds the market, else the market record's value
    (the dashboard's build_now_values order; it reads the last cycle's mid
    before the record for a market it quotes but holds none of)."""
    out = {}
    for t in tickers:
        if t in settle:
            out[t] = (settle[t], "settled")
            continue
        r = meta.get(t) if isinstance(meta.get(t), dict) else {}
        if r.get("fin") and _fn(r.get("v")) is not None:
            out[t] = (float(r["v"]), "settled")
            continue
        if t in held:
            out[t] = (held[t], "held")
            continue
        if _fn(r.get("v")) is not None:
            out[t] = (float(r["v"]), "market")
    return out


# ---- statistics -------------------------------------------------------------------

def sign_flip_p(xs: List[float], rng: Optional[random.Random] = None, greater: bool = False) -> Optional[float]:
    """Sign-flip permutation p for a mean of zero: the share of the 2^n sign
    patterns whose sum is at least as extreme as the observed -- |sum| >=
    |observed| (two-sided), or sum >= observed (greater=True). Exact up to
    EXACT_MAX values by meeting in the middle (the 2^(n/2) half-sums of each
    half, one sorted, counted by bisection), sampled past it. It treats days
    as independent; the cell's event count guards the obvious failure (one
    position's carry spread over several days' fills)."""
    n = len(xs)
    if n == 0:
        return None
    tot = sum(xs)
    if not greater and abs(tot) < 1e-12:
        return 1.0
    eps = 1e-9 * max(1.0, abs(tot))
    obs = (tot if greater else abs(tot)) - eps
    if n <= EXACT_MAX:
        def half_sums(part):
            out = [0.0]
            for x in part:
                out = [v + x for v in out] + [v - x for v in out]
            return out
        A, B = half_sums(xs[: n // 2]), sorted(half_sums(xs[n // 2:]))
        nb, hit = len(B), 0
        for a in A:
            hit += nb - bisect.bisect_left(B, obs - a)            # a + b >= obs
            if not greater:
                hit += bisect.bisect_right(B, -obs - a)           # a + b <= -obs (disjoint: obs > 0)
        return hit / float(len(A) * nb)
    rng = rng or random.Random(11)
    hit = 1
    for _ in range(PERM_N):
        v = sum(x if rng.random() < 0.5 else -x for x in xs)
        if (v if greater else abs(v)) >= obs:
            hit += 1
    return hit / float(PERM_N + 1)


def bh(ps: List[Optional[float]]) -> List[Optional[float]]:
    """Benjamini-Hochberg q-values (None stays None)."""
    idx = sorted((i for i, p in enumerate(ps) if p is not None), key=lambda i: ps[i])
    m = len(idx)
    q: List[Optional[float]] = [None] * len(ps)
    run = 1.0
    for rank in range(m, 0, -1):
        i = idx[rank - 1]
        run = min(run, ps[i] * m / rank)
        q[i] = round(run, 4)
    return q


def mean_sd(xs: List[float]) -> Tuple[float, float]:
    n = len(xs)
    if n == 0:
        return 0.0, 0.0
    m = sum(xs) / n
    if n < 2:
        return m, 0.0
    return m, math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def lean_gain(share: Optional[float], step: float = LEAN_STEP) -> Optional[float]:
    """Reward multiple from `step` x size at pool share f, the share model the
    11/26 Saturday study used: f' = step f / (step f + 1 - f)."""
    if share is None or share <= 0 or share >= 1:
        return None
    f2 = step * share / (step * share + 1.0 - share)
    return f2 / share


# ---- the incident registry --------------------------------------------------------

def incidents_on() -> bool:
    return (os.environ.get(INCIDENTS_ENV, "1") or "1").strip().lower() not in ("0", "off", "false", "no")


def load_incidents(review_dir: str) -> Tuple[List[Tuple[str, str, Callable[[str, str], bool]]], dict]:
    """([(incident id, status, its test (ET day, ticker) -> bool)], the
    registry's state) from review_dir/moat/incidents.json. The tests are the
    review's own (imm_review._tagging_incidents: open and ruled incidents, in
    registry order; a dropped one tags nothing), so a scope means here what it
    means in the tax read. Off, missing, unreadable or unimportable: no tests,
    and the state's note says which -- every day counts, never a crash."""
    info: dict = {"on": incidents_on(), "exists": False, "n": 0, "tagging": 0, "errors": [], "note": None}
    if not info["on"]:
        info["note"] = f"off ({INCIDENTS_ENV}=0): every day counts, tagged incidents included"
        return [], info
    path = os.path.join(review_dir, "moat", "incidents.json")
    if not os.path.exists(path):
        info["note"] = "no incident registry (moat/incidents.json): every day counts"
        return [], info
    info["exists"] = True
    try:
        with open(path, encoding="utf-8") as fh:
            reg = json.load(fh)
        if not isinstance(reg, dict) or not isinstance(reg.get("incidents"), list):
            raise ValueError('not a registry ({"version": 1, "incidents": [...]})')
        import imm_review                       # lazy: imm_review imports this module the same way
        incs, errs = imm_review._tagging_incidents(reg)
    except Exception as e:                      # a bad registry must not cost the scan
        info["note"] = (f"moat/incidents.json could not be used ({type(e).__name__}: {str(e)[:160]}): "
                        "every day counts, tagged incidents included")
        return [], info
    info.update({"n": len(reg["incidents"]), "tagging": len(incs), "errors": [str(x)[:200] for x in errs][:10]})
    return [(str(x.get("id")), str(x.get("status") or "open"), test) for x, test, _sc in incs], info


# ---- the scan ---------------------------------------------------------------------

_ACC = ("rew", "pool", "rest_h", "mkt_h", "hm_rest", "fills", "cts", "usd", "mt", "mt_cts",
        "m4", "m4_cts", "m5", "m5_cts", "pick", "carry", "split_cts", "settled_cts", "pad_cts", "taker_cts")


def _acc() -> Dict[str, float]:
    return dict.fromkeys(_ACC, 0.0)


_UNPAID = ("rest_h", "fills", "cts", "trading")     # what rests and fills at a $0 pool


def scan(day: date, now: Optional[datetime] = None, status_dir: Optional[str] = None,
         cache_dir: Optional[str] = None, review_dir: Optional[str] = None,
         family_fn: Optional[Callable[[str], Tuple[str, str]]] = None) -> dict:
    """The quoted-windows scan for the WINDOW_DAYS ET days to `day`."""
    status_dir = status_dir or STATUS_DIR
    cache_dir = cache_dir or os.path.join(status_dir, "dashboard", "cache")
    review_dir = review_dir or os.path.join(status_dir, "daily_review")
    now = now or datetime.now(timezone.utc)
    now_ts = now.timestamp()
    fam = family_fn or default_family_fn(cache_dir)
    days = [day - timedelta(days=i) for i in range(WINDOW_DAYS - 1, -1, -1)]
    hourly, missing = load_hourly(review_dir, days)
    used = [d for d in days if d.isoformat() in hourly]
    incs, inc_info = load_incidents(review_dir)
    out: dict = {"day": day.isoformat(), "generated": now.isoformat(),
                 "window": {"from": days[0].isoformat(), "to": day.isoformat(), "days": WINDOW_DAYS,
                            "with_hours": len(used), "missing": missing},
                 "bar": {"blocks": [b[0] for b in BLOCKS], "window_days": WINDOW_DAYS, "min_days": MIN_DAYS,
                         "min_cell_rew": MIN_CELL_REW, "min_cell_cts": MIN_CELL_CTS, "q_max": Q_MAX,
                         "lean_ratio": LEAN_RATIO, "quiet_ratio": QUIET_RATIO, "lean_markout_c": LEAN_MARKOUT_C,
                         "lean_step": LEAN_STEP, "one_event": ONE_EVENT, "recent_days": RECENT_DAYS,
                         "recent_fell": RECENT_FELL, "min_events": MIN_EVENTS, "min_valued": MIN_VALUED,
                         "min_prize_day": MIN_PRIZE_DAY, "loser_usd": LOSER_USD, "loser_day": LOSER_DAY}}
    out["incidents"] = dict(inc_info, fills=0, contracts=0.0, trading=0.0, market_days=0, cells=0, by_id=[])
    if not used:
        out.update({"tested": 0, "stand_down": [], "lean_in": [], "losers": [], "near": [], "top": [],
                    "incident_cells": [], "cells": 0, "tests": 0,
                    "note": "no hourly rows in the window yet (imm_review keeps them in moat/hourly/)"})
        return out
    # cells[(family, group, block)][iso] -> sums; the group's hourly profile; its series
    cells: Dict[tuple, Dict[str, Dict[str, float]]] = defaultdict(lambda: defaultdict(_acc))
    prof: Dict[tuple, Dict[int, List[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    members: Dict[tuple, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    events: Dict[tuple, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    mkts: Dict[tuple, set] = defaultdict(set)
    day_rew: Dict[str, float] = defaultdict(float)
    # Only the hours with a paying pool are quoting decisions. An hour at a $0
    # pool is the bot closing inventory -- unwind orders, or what rests after a
    # program ended -- and stays out of every cell, its resting and its fills
    # reported apart (11/27: Carbon Arc *POS paid nothing from 11/12 while the
    # bot rested ~$48k-hours a day of breakeven unwinds until 11/25 08:05, and
    # the dry run called a STAND DOWN on it).
    paid: set = set()                                       # (series, ET day, hour)
    unpaid: Dict[tuple, Dict[str, float]] = defaultdict(lambda: dict.fromkeys(_UNPAID, 0.0))
    for iso, rows in hourly.items():
        for r in rows:
            s, h = r.get("series") or "", int(_f(r.get("hour")))
            g = fam(s)
            rew, rest = _f(r.get("rew")), _f(r.get("rest_h"))
            day_rew[iso] += rew                             # the tie-out sums every hour
            if _f(r.get("pool")) <= 0:
                unpaid[(g[0], g[1], block_of(h))]["rest_h"] += rest
                continue
            paid.add((s, iso, h))
            a = cells[(g[0], g[1], block_of(h))][iso]
            a["rew"] += rew
            a["pool"] += _f(r.get("pool"))
            a["rest_h"] += rest
            a["mkt_h"] += _f(r.get("mkt_h"))
            a["hm_rest"] += _f(r.get("hour_mult"), 1.0) * rest
            prof[g][h][0] += rew
            members[g][s] += rew
    # the fills, marked to date
    t0, t1 = et_bounds(days[0])[0], et_bounds(day)[1]
    fills = load_fills(status_dir, t0, t1)
    settle = load_settlements(status_dir, t0, now_ts)
    held, held_at = latest_held_marks(status_dir, now_ts)
    meta = _load_json(os.path.join(cache_dir, "markets_meta.json"), {}) or {}
    mkh = _load_json(os.path.join(cache_dir, "markouts_h.json"), {}) or {}
    nowv = now_values({f["t"] for f in fills}, settle, held, meta)
    used_iso = {d.isoformat() for d in used}
    srcs: Dict[str, float] = defaultdict(float)
    # tagged incidents: inc_cells[cell][ET day] -> what was left out; who left it out
    inc_cells: Dict[tuple, Dict[str, Dict[str, float]]] = defaultdict(
        lambda: defaultdict(lambda: {"fills": 0.0, "cts": 0.0, "mt": 0.0}))
    inc_ids: Dict[tuple, Dict[str, str]] = defaultdict(dict)
    inc_tot: Dict[str, Dict[str, object]] = {}
    inc_md: set = set()
    day_fills: Dict[str, int] = defaultdict(int)
    day_m4: Dict[str, float] = defaultdict(float)
    n_in = 0
    for f in fills:
        et = datetime.fromtimestamp(f["ts"], ET)
        iso = et.date().isoformat()
        if iso not in used_iso:
            continue
        n_in += 1
        g = fam(f["s"])
        key = (g[0], g[1], block_of(et.hour))
        d = 1.0 if f["side"] == "bid" else -1.0
        nv = nowv.get(f["t"])
        mt = d * (nv[0] - f["px"]) * f["n"] / 100.0 if nv is not None else None
        srcs[nv[1] if nv is not None else "unvalued"] += f["n"]
        # the dashboard marks out maker fills only (its fx); the tie-out takes every fill
        h = {} if (f["pad"] or f["taker"]) else (mkh.get(f["id"]) or {})
        day_fills[iso] += 1
        if h.get("m4"):
            day_m4[iso] += d * (_f(h["m4"][0]) - f["px"]) * f["n"] / 100.0
        if (f["s"], iso, et.hour) not in paid:
            u = unpaid[key]                                 # closing inventory: reported, not tested
            u["fills"] += 1
            u["cts"] += f["n"]
            u["trading"] += mt or 0.0
            continue
        hit = next((x for x in incs if x[2](iso, f["t"])), None) if incs else None
        if hit is not None:
            c = inc_cells[key][iso]                         # a tagged incident's fill: reported, not tested
            c["fills"] += 1
            c["cts"] += f["n"]
            c["mt"] += mt or 0.0
            inc_ids[key][hit[0]] = hit[1]
            tt = inc_tot.setdefault(hit[0], {"id": hit[0], "status": hit[1], "fills": 0, "contracts": 0.0,
                                             "trading": 0.0})
            tt["fills"] += 1
            tt["contracts"] += f["n"]
            tt["trading"] += mt or 0.0
            inc_md.add((iso, f["t"]))
            continue
        a = cells[key][iso]
        a["fills"] += 1
        a["cts"] += f["n"]
        a["usd"] += f["n"] * (f["px"] if d > 0 else 100.0 - f["px"]) / 100.0
        if f["pad"]:
            a["pad_cts"] += f["n"]
        if f["taker"]:
            a["taker_cts"] += f["n"]
        if mt is not None:
            a["mt"] += mt
            a["mt_cts"] += f["n"]
            if nv[1] == "settled":
                a["settled_cts"] += f["n"]
            prof[g][et.hour][1] += mt
            members[g][f["s"]] += abs(mt)
            events[key][f["ev"]] += mt
            mkts[key].add(f["t"])
        for hk in ("m5", "m4"):
            mo = h.get(hk)
            if mo:
                v = d * (_f(mo[0]) - f["px"]) * f["n"] / 100.0
                a[hk] += v
                a[hk + "_cts"] += f["n"]
                if hk == "m4" and mt is not None:
                    a["pick"] += v
                    a["carry"] += mt - v
                    a["split_cts"] += f["n"]
    meta_ages = sorted(now_ts - _f(meta[t].get("at")) for t, v in nowv.items()
                       if v[1] == "market" and isinstance(meta.get(t), dict) and meta[t].get("at"))
    tot_cts = sum(srcs.values())
    out["inputs"] = {"fills": n_in, "contracts": round(tot_cts, 1),
                     "valued_share": _r(1 - srcs.get("unvalued", 0.0) / tot_cts, 3) if tot_cts else None,
                     "by_source": {k: round(v, 1) for k, v in sorted(srcs.items())},
                     "held_snapshot_at": (datetime.fromtimestamp(held_at, timezone.utc).isoformat()
                                          if held_at else None),
                     "market_value_age_h_p50": _r(meta_ages[len(meta_ages) // 2] / 3600.0, 1) if meta_ages else None,
                     "markouts_cache": len(mkh), "groups": len({(k[0], k[1]) for k in cells})}
    ug: Dict[tuple, Dict[str, float]] = defaultdict(lambda: dict.fromkeys(_UNPAID, 0.0))
    for (fa, gr, _b), u in unpaid.items():
        for k in _UNPAID:
            ug[(fa, gr)][k] += u[k]
    paid_rest = sum(a["rest_h"] for by_day in cells.values() for a in by_day.values())
    un_rest = sum(u["rest_h"] for u in ug.values())
    out["inputs"]["unpaid"] = {
        "fills": int(sum(u["fills"] for u in ug.values())), "contracts": round(sum(u["cts"] for u in ug.values()), 1),
        "trading": round(sum(u["trading"] for u in ug.values()), 2),
        "rest_share": _r(un_rest / (un_rest + paid_rest), 3) if un_rest + paid_rest > 0 else None,
        "top": [{"family": fa, "group": gr, "fills": int(u["fills"]), "trading": round(u["trading"], 2),
                 "rest_k_days": round(u["rest_h"] / 24.0 / 1000.0, 1)}
                for (fa, gr), u in sorted(ug.items(), key=lambda kv: (-kv[1]["rest_h"], kv[1]["trading"]))[:8]]}
    out["incidents"].update({
        "fills": int(sum(c["fills"] for by in inc_cells.values() for c in by.values())),
        "contracts": round(sum(c["cts"] for by in inc_cells.values() for c in by.values()), 1),
        "trading": round(sum(c["mt"] for by in inc_cells.values() for c in by.values()), 2),
        "market_days": len(inc_md), "cells": len(inc_cells),
        "by_id": sorted(({"id": t["id"], "status": t["status"], "fills": int(t["fills"]),
                          "contracts": round(t["contracts"], 1), "trading": round(t["trading"], 2)}
                         for t in inc_tot.values()), key=lambda t: (t["trading"], t["id"]))})
    out["tie_out"] = tie_out(cache_dir, sorted(used_iso), day_rew, day_m4, day_fills)
    # the cells
    used_isos = [d.isoformat() for d in used]
    recent, earlier = used_isos[-RECENT_DAYS:], used_isos[:-RECENT_DAYS]
    live_days = used_isos[-2:]
    group_rest: Dict[tuple, Dict[str, float]] = defaultdict(lambda: defaultdict(float))
    group_tot: Dict[tuple, Dict[str, Dict[str, float]]] = defaultdict(lambda: defaultdict(_acc))
    group_day: Dict[tuple, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    for (fa, gr, b), by_day in cells.items():
        T = group_tot[(fa, gr)][b]
        for iso, a in by_day.items():
            group_rest[(fa, gr)][iso] += a["rest_h"]
            gd = group_day[(fa, gr)][iso]
            gd[0] += a["rew"] + a["mt"]
            gd[1] += a["rest_h"]
            for k in _ACC:
                T[k] += a[k]
    recs = []
    for key, by_day in cells.items():
        fa, gr, b = key
        act = [iso for iso in sorted(by_day) if by_day[iso]["rest_h"] > 0 or by_day[iso]["fills"] > 0]
        if not act:
            continue
        S = _acc()
        for iso in act:
            for k in _ACC:
                S[k] += by_day[iso][k]
        nets = [by_day[iso]["rew"] + by_day[iso]["mt"] for iso in act]
        m, sd = mean_sd(nets)
        R = _acc()                 # the group's other hours
        for b2, T in group_tot[(fa, gr)].items():
            if b2 != b:
                for k in _ACC:
                    R[k] += T[k]
        kd = S["rest_h"] / 24.0 / 1000.0
        kd_r = R["rest_h"] / 24.0 / 1000.0
        wkd = [x for iso, x in zip(act, nets) if date.fromisoformat(iso).weekday() < 5]
        wke = [x for iso, x in zip(act, nets) if date.fromisoformat(iso).weekday() >= 5]
        ev = events.get(key) or {}
        worst = min(ev.items(), key=lambda kv: kv[1]) if ev else None
        loss = S["mt"]
        rest_recent = sum(by_day[i]["rest_h"] for i in recent if i in by_day) / max(1, len(recent))
        rest_before = sum(by_day[i]["rest_h"] for i in earlier if i in by_day) / max(1, len(earlier))
        g_recent = sum(group_rest[(fa, gr)].get(i, 0.0) for i in recent) / max(1, len(recent))
        g_before = sum(group_rest[(fa, gr)].get(i, 0.0) for i in earlier) / max(1, len(earlier))
        share = S["rew"] / S["pool"] if S["pool"] > 0 else None
        tested = len(act) >= MIN_DAYS and (S["rew"] >= MIN_CELL_REW or S["cts"] >= MIN_CELL_CTS)
        diffs = []
        for iso in act:
            a_ = by_day[iso]
            gd = group_day[(fa, gr)].get(iso)
            r_net, r_rest = (gd[0] - a_["rew"] - a_["mt"], gd[1] - a_["rest_h"]) if gd else (0.0, 0.0)
            if a_["rest_h"] >= LEAN_MIN_REST_H and r_rest >= LEAN_MIN_REST_H:
                diffs.append((a_["rew"] + a_["mt"]) / (a_["rest_h"] / 24000.0) - r_net / (r_rest / 24000.0))
        top = sorted(members[(fa, gr)].items(), key=lambda kv: -kv[1])
        # the cell with its tagged-incident days back in: reported beside it, never tested
        ic = inc_cells.get(key) or {}
        inc = None
        if ic:
            i_mt = sum(c["mt"] for c in ic.values())
            i_cts = sum(c["cts"] for c in ic.values())
            act_all = sorted(set(act) | set(ic))
            nets_all = [by_day[iso]["rew"] + by_day[iso]["mt"] + (ic[iso]["mt"] if iso in ic else 0.0)
                        for iso in act_all]
            m_all = mean_sd(nets_all)[0]
            net_all = S["rew"] + S["mt"] + i_mt
            tested_all = len(act_all) >= MIN_DAYS and (S["rew"] >= MIN_CELL_REW or S["cts"] + i_cts >= MIN_CELL_CTS)
            inc = {"days": len(ic), "fills": int(sum(c["fills"] for c in ic.values())), "cts": round(i_cts, 1),
                   "trading": round(i_mt, 2),
                   "ids": sorted([i, st] for i, st in inc_ids[key].items()),
                   "open": any(st == "open" for st in inc_ids[key].values()),
                   "days_all": len(act_all), "trading_all": round(S["mt"] + i_mt, 2), "net_all": round(net_all, 2),
                   "net_day_all": round(m_all, 2), "p_all": _r(sign_flip_p(nets_all), 4) if tested_all else None,
                   "loser_all": bool(tested_all and round(net_all, 2) <= -LOSER_USD
                                     and round(m_all, 2) <= -LOSER_DAY)}
        recs.append({
            "incident": inc,
            "family": fa, "group": gr, "block": b, "series": [s_ for s_, _ in top[:6]], "n_series": len(top),
            "days": len(act), "days_window": len(used), "tested": tested,
            "rew": round(S["rew"], 2), "trading": round(S["mt"], 2), "net": round(S["rew"] + S["mt"], 2),
            "net_day": round(m, 2), "sd_day": round(sd, 2),
            "mde_day": round(MDE_Z * sd / math.sqrt(len(act)), 2) if len(act) > 1 else None,
            "p": sign_flip_p(nets) if tested else None,
            "p_rel": sign_flip_p(diffs) if tested and len(diffs) >= MIN_DAYS else None,
            "rel_days": len(diffs), "rel_diff": _r(sum(diffs) / len(diffs)) if diffs else None,
            "rest_k_days": round(kd, 3), "npk": _r((S["rew"] + S["mt"]) / kd) if kd > 0 else None,
            "npk_rest": _r((R["rew"] + R["mt"]) / kd_r) if kd_r > 0 else None,
            "rew_pk": _r(S["rew"] / kd) if kd > 0 else None,
            "turnover": _r(S["cts"] / (S["rest_h"] / 1000.0), 3) if S["rest_h"] > 0 else None,
            "turnover_rest": _r(R["cts"] / (R["rest_h"] / 1000.0), 3) if R["rest_h"] > 0 else None,
            "fills": int(S["fills"]), "cts": round(S["cts"], 1),
            "valued_share": _r(S["mt_cts"] / S["cts"], 3) if S["cts"] else None,
            "settled_share": _r(S["settled_cts"] / S["mt_cts"], 3) if S["mt_cts"] else None,
            "mt_c": _r(S["mt"] / S["mt_cts"] * 100.0) if S["mt_cts"] else None,
            "m4_c": _r(S["m4"] / S["m4_cts"] * 100.0) if S["m4_cts"] else None,
            "m4_c_rest": _r(R["m4"] / R["m4_cts"] * 100.0) if R["m4_cts"] else None,
            "m5_c": _r(S["m5"] / S["m5_cts"] * 100.0) if S["m5_cts"] else None,
            "pick": round(S["pick"], 2), "carry": round(S["carry"], 2),
            "split_share": _r(S["split_cts"] / S["cts"], 3) if S["cts"] else None,
            "pad_cts": round(S["pad_cts"], 1), "taker_cts": round(S["taker_cts"], 1),
            "hour_mult": _r(S["hm_rest"] / S["rest_h"]) if S["rest_h"] > 0 else None,
            "share": _r(share, 4),
            "events": len(ev), "markets": len(mkts.get(key) or ()),
            "worst_event": [worst[0], round(worst[1], 2)] if worst else None,
            "one_event": bool(worst and loss < 0 and worst[1] < 0 and worst[1] / loss > ONE_EVENT),
            "weekday": {"days": len(wkd), "net": round(sum(wkd), 2), "weekend_days": len(wke),
                        "weekend_net": round(sum(wke), 2)},
            "recent_ratio": _r(rest_recent / rest_before) if rest_before > 0 else None,
            "group_recent_ratio": _r(g_recent / g_before) if g_before > 0 else None,
            # resting on a paying pool in the last 2 days (the cells hold paid hours only)
            "live": any(group_rest[(fa, gr)].get(i, 0.0) > 0 for i in live_days),
            "unpaid_fills": int(unpaid[key]["fills"]) if key in unpaid else 0,
            "unpaid_trading": round(unpaid[key]["trading"], 2) if key in unpaid else 0.0,
        })
    # one BH over both tests of every cell tested
    qs = bh([r["p"] for r in recs] + [r["p_rel"] for r in recs])
    for i, rec in enumerate(recs):
        rec["q"], rec["q_rel"] = qs[i], qs[len(recs) + i]
    out["cells"] = len(recs)
    out["tested"] = sum(1 for r in recs if r["tested"])
    out["tests"] = sum(1 for x in qs if x is not None)
    stand, lean, losers, near = [], [], [], []
    for r in recs:
        r["call"], r["why_not"] = classify(r)
        r["prize_day"], r["prize_basis"] = prize(r)
        if r["call"] and (r["prize_day"] is None or r["prize_day"] < MIN_PRIZE_DAY):
            r["why_not"] = f"a {r['call']} worth {r['prize_day']}/day modelled: under ${MIN_PRIZE_DAY:g} a day"
            r["call"] = None
        if r["call"] == "STAND DOWN":
            stand.append(r)
        elif r["call"] == "LEAN IN":
            lean.append(r)
        elif r["tested"] and r["net"] <= -LOSER_USD and r["net_day"] <= -LOSER_DAY:
            losers.append(r)
        elif r["tested"] and min(x for x in (r["q"], r["q_rel"], 9.0) if x is not None) <= NEAR_Q:
            near.append(r)
    stand.sort(key=lambda r: r["net"])
    lean.sort(key=lambda r: -(r["prize_day"] or 0.0))
    losers.sort(key=lambda r: r["net"])
    near.sort(key=lambda r: min(x for x in (r["q"], r["q_rel"], 9.0) if x is not None))
    out["stand_down"], out["lean_in"] = stand[:SHOW], lean[:SHOW]
    out["losers"], out["near"] = losers[:SHOW], near[:SHOW]
    # the cells a tagged incident touched: what was left out, and what it changed
    inc_recs = [r for r in recs if r.get("incident") and abs(r["incident"]["trading"]) >= INCIDENT_SHOW_USD]
    for r in inc_recs:
        r["incident"]["off_losers"] = bool(r["incident"]["loser_all"] and r["call"] != "STAND DOWN"
                                           and not (r["tested"] and r["net"] <= -LOSER_USD
                                                    and r["net_day"] <= -LOSER_DAY))
    # an open incident's cells first (their loss is still running), then the ones off the losers list
    inc_recs.sort(key=lambda r: (not r["incident"]["open"], not r["incident"]["off_losers"],
                                 r["incident"]["trading"]))
    out["incident_cells"] = inc_recs[:SHOW]
    out["counts"] = {"stand_down": len(stand), "lean_in": len(lean), "losers": len(losers), "near": len(near),
                     "incident_cells": len(inc_recs),
                     "off_losers": sum(1 for r in inc_recs if r["incident"]["off_losers"])}
    out["top"] = sorted((r for r in recs if r["tested"]), key=lambda r: -abs(r["net"]))[:SHOW]
    # the group's hourly profile (to pick the exact hours), on the cells shown
    for r in out["stand_down"] + out["lean_in"] + out["losers"] + out["near"] + out["top"] + out["incident_cells"]:
        if "hours" not in r:
            r["hours"] = [{"h": h, "rew": round(v[0], 2), "trading": round(v[1], 2),
                           "net": round(v[0] + v[1], 2)} for h, v in sorted(prof[(r["family"], r["group"])].items())]
    return out


def classify(r: dict) -> Tuple[Optional[str], Optional[str]]:
    """(call, why not) for a cell. Two tests, one BH: the daily net against
    zero (q), and the daily net per $1k-day resting against the group's
    other hours (q_rel, two-sided). A STAND DOWN loses (net below zero) and
    clears either -- the RCP weekly's mornings lost on 4 of 20 days, a loss
    too lumpy to clear zero, but they were the group's one losing block. A
    LEAN IN clears the relative test, above the group's other hours (rewards
    alone always clear zero)."""
    if not r["tested"]:
        return None, "too little to test"
    if r["valued_share"] is not None and r["valued_share"] < MIN_VALUED:
        return None, f"only {r['valued_share']:.0%} of its contracts have a value now"
    if not r["live"]:
        return None, "the group is not quoted now"
    if r["recent_ratio"] is not None and r["recent_ratio"] < RECENT_FELL and not (
            r["group_recent_ratio"] is not None and r["group_recent_ratio"] < RECENT_FELL):
        return None, (f"its quoting fell to {r['recent_ratio']:.0%} of usual over the last {RECENT_DAYS} days "
                      "while the group's held: a change already made?")
    thin = r["events"] < MIN_EVENTS and abs(r["trading"]) >= THIN_TRADING * max(r["rew"], 0.01)
    rel_ok = r["q_rel"] is not None and r["q_rel"] <= Q_MAX
    if r["net_day"] < 0:
        abs_ok = r["q"] is not None and r["q"] <= Q_MAX
        worse = rel_ok and r["rel_diff"] is not None and r["rel_diff"] < 0
        if not (abs_ok or worse):
            return None, (f"q {r['q']} against zero, {r['q_rel']} against the group's other hours: within the "
                          f"noise (mde {r['mde_day']}/day)")
        if thin:
            # the trading decides the cell, and it rests on one or two positions
            return None, f"THIN: its fills fall in {r['events']} event(s)"
        r["basis"] = "against zero" if abs_ok else "against the group's other hours"
        return "STAND DOWN", None
    if not (rel_ok and r["rel_diff"] is not None and r["rel_diff"] > 0):
        return None, f"earns, but not beyond the group's other hours per $ resting (q {r['q_rel']})"
    npk, npr = r["npk"], r["npk_rest"]
    if npk is None or npr is None or npk <= 0 or npk < LEAN_RATIO * max(npr, 0.0):
        return None, "earns, but not well above the group's other hours"
    to, tr = r["turnover"], r["turnover_rest"]
    if to is None or tr is None or (tr > 0 and to > QUIET_RATIO * tr) or (tr == 0 and to > 0):
        return None, "earns, but its fills per $ resting are not quiet"
    if r["m4_c"] is not None and r["m4_c_rest"] is not None and r["m4_c"] < r["m4_c_rest"] - LEAN_MARKOUT_C:
        return None, "earns, but its 4h mark-out is worse"
    if thin:
        return None, f"THIN: its fills fall in {r['events']} event(s)"
    inc = r.get("incident")
    if inc and inc.get("open"):
        # the figures above leave an unruled incident's fills out, and those fills are still coming
        return None, ("earns without " + _inc_ids(inc) + f", an OPEN incident ({inc['trading']:+.2f} on "
                      f"{inc['days']} day(s) left out): its loss runs until it has a rule")
    r["basis"] = "against the group's other hours"
    return "LEAN IN", None


def prize(r: dict) -> Tuple[Optional[float], Optional[str]]:
    """The call's modelled $ a calendar day over the window."""
    n = max(1, r["days_window"])
    if r["call"] == "STAND DOWN":
        return (round(-r["net"] / n, 2),
                f"MODELLED: the window's net {r['net']:+.2f} (trading {r['trading']:+.2f} measured, rewards "
                f"{r['rew']:.2f} modelled) not made, over {n} days")
    if r["call"] == "LEAN IN":
        g = lean_gain(r["share"])
        if g is None:
            return None, None
        extra = r["rew"] * (g - 1.0) + r["trading"] * (LEAN_STEP - 1.0)
        hm = r.get("hour_mult")
        past = hm is not None and hm * LEAN_STEP > SIZE_CAP
        return (round(extra / n, 2),
                f"MODELLED: x{LEAN_STEP:g} size at pool share {r['share']:.2%} adds {g - 1:.0%} to rewards "
                f"{r['rew']:.2f}, trading {r['trading']:+.2f} scales x{LEAN_STEP:g}, over {n} days"
                + (f"; an upper bound: at x{hm * LEAN_STEP:.3g} it passes the bot's x{SIZE_CAP:g} total-size cap, "
                   "which holds its deep-book rungs where they are (the cap trims only that size, never the "
                   "hour multiple)" if past else ""))
    return None, None


def tie_out(cache_dir: str, isos: List[str], day_rew: Dict[str, float], day_m4: Dict[str, float],
            day_fills: Dict[str, int]) -> dict:
    """The hours' rewards, the fills' 4h mark-outs and the fill counts against
    the day archive, day by day."""
    rows = []
    for iso in isos:
        blob = _load_json(os.path.join(cache_dir, "day_archive", iso + ".json"))
        if not isinstance(blob, dict):
            continue
        f = list(blob.get("f") or [])
        fxk = list(blob.get("fx") or [])
        try:
            ir, ifl, ifx = f.index("rew"), f.index("fills"), f.index("fx")
            im4 = fxk.index("m4")
        except ValueError:
            continue
        rew = fl = m4 = 0.0
        for row in (blob.get("m") or {}).values():
            if not isinstance(row, list) or len(row) <= max(ir, ifl, ifx):
                continue
            rew += _f(row[ir])
            fl += _f(row[ifl])
            fx = row[ifx]
            if isinstance(fx, list) and len(fx) > im4:
                m4 += _f(fx[im4])
        rows.append({"day": iso, "rew": round(day_rew.get(iso, 0.0), 4), "rew_archive": round(rew, 4),
                     "m4": round(day_m4.get(iso, 0.0), 4), "m4_archive": round(m4, 4),
                     "fills": day_fills.get(iso, 0), "fills_archive": int(round(fl))})
    if not rows:
        return {"days": 0, "ok": None}
    dr = max(abs(r["rew"] - r["rew_archive"]) for r in rows)
    dm = max(abs(r["m4"] - r["m4_archive"]) for r in rows)
    dfl = max(abs(r["fills"] - r["fills_archive"]) for r in rows)
    return {"days": len(rows), "rew_max_diff": round(dr, 4), "m4_max_diff": round(dm, 4),
            "fills_max_diff": dfl, "ok": dr <= TIE_REW and dm <= TIE_M4 and dfl == 0,
            "worst": max(rows, key=lambda r: abs(r["rew"] - r["rew_archive"]) + abs(r["m4"] - r["m4_archive"]))}


def _c(v) -> str:
    return "n/a" if v is None else f"{v:+.1f}c"


def _inc_ids(inc: dict) -> str:
    return ", ".join(f"{i} ({'OPEN, no rule yet' if st == 'open' else st})" for i, st in inc.get("ids") or [])


def _inc_note(r: dict) -> str:
    """What a tagged incident left out of the cell, for its line ('' when nothing)."""
    inc = r.get("incident")
    if not inc:
        return ""
    return (f"; WITHOUT {inc['days']} incident day(s), {_inc_ids(inc)}: trading {inc['trading']:+.2f} on "
            f"{inc['cts']:g} contracts left out (with them: net {inc['net_all']:+.2f}, "
            f"{inc['net_day_all']:+.2f}/day over {inc['days_all']} days, p {inc['p_all']})")


def _cell_line(r: dict) -> str:
    return _cell_core(r) + _inc_note(r)


def _cell_core(r: dict) -> str:
    wk = r["weekday"]
    return (f"{r['group']} ({r['family']}) {r['block']} ET: net {r['net']:+.2f} over {r['days']} days "
            f"({r['net_day']:+.2f}/day, mde {r['mde_day']}), rewards {r['rew']:.2f}, trading {r['trading']:+.2f} "
            f"({_c(r['mt_c'])} a contract to date, {_c(r['m4_c'])} at 4h; pick-off {r['pick']:+.2f} / "
            f"carry {r['carry']:+.2f}), "
            f"weekdays {wk['net']:+.2f} / weekend {wk['weekend_net']:+.2f}, {r['events']} events, "
            f"q {r['q']} (vs other hours q {r['q_rel']})"
            + (" ONE EVENT" if r["one_event"] else ""))


def summary_lines(res: dict) -> List[str]:
    """The scan in a few plain lines (the CLI's and the evidence pack's)."""
    w = res.get("window") or {}
    L = [f"quoted windows: {res.get('tested', 0)} of {res.get('cells', 0)} group-blocks tested over "
         f"{w.get('with_hours', 0)} of {w.get('days', 0)} days ({w.get('from')} to {w.get('to')}); "
         f"{len(res.get('stand_down') or [])} stand down, {len(res.get('lean_in') or [])} lean in"]
    if res.get("note"):
        L.append("  " + res["note"])
    tie = res.get("tie_out") or {}
    if tie.get("days"):
        L.append(f"  tie-out vs the day archive over {tie['days']} days: rewards within ${tie['rew_max_diff']}, "
                 f"4h mark-outs within ${tie['m4_max_diff']}, fills within {tie['fills_max_diff']}"
                 + ("" if tie.get("ok") else "  MISMATCH: check before using"))
    un = (res.get("inputs") or {}).get("unpaid") or {}
    if un.get("fills") or un.get("rest_share"):
        top = ", ".join(f"{x['group']} {x['rest_k_days']}k" for x in (un.get("top") or [])[:3])
        L.append(f"  left out, no paying pool in the hour (closing orders: unwinds, or what rests after a program "
                 f"ended): {un.get('fills')} fills, {un.get('contracts')} contracts, trading "
                 f"{_f(un.get('trading')):+.2f} to date; {_f(un.get('rest_share')):.0%} of the resting $-days, "
                 f"most in {top or 'none'}")
    ir = res.get("incidents") or {}
    if ir.get("note"):
        L.append("  tagged incidents: " + ir["note"])
    elif ir:
        ids = ", ".join(f"{t['id']} ({'OPEN' if t['status'] == 'open' else t['status']}) {t['trading']:+.2f}"
                        for t in ir.get("by_id") or [])
        L.append(f"  left out, tagged incidents (moat/incidents.json, {ir.get('tagging')} tagging; "
                 f"{INCIDENTS_ENV}=0 counts them): {ir.get('fills')} fills, {ir.get('contracts')} contracts, trading "
                 f"{_f(ir.get('trading')):+.2f} to date on {ir.get('market_days')} market-days in {ir.get('cells')} "
                 f"cells" + (f": {ids}" if ids else "") + ". Every call and test below is made without them; "
                 "rewards kept whole")
        for e in (ir.get("errors") or [])[:3]:
            L.append("    registry: " + e)
    for r in res.get("stand_down") or []:
        L.append("  STAND DOWN " + _cell_line(r) + f"; saves {r['prize_day']}/day modelled")
    for r in res.get("lean_in") or []:
        L.append("  LEAN IN " + _cell_line(r) + f"; adds {r['prize_day']}/day modelled")
    for r in (res.get("losers") or [])[:6]:
        L.append("  LOSER " + _cell_line(r) + f" -- not called: {r['why_not']}")
    for r in (res.get("near") or [])[:4]:
        L.append("  near " + _cell_line(r) + f" -- {r['why_not']}")
    for r in (res.get("incident_cells") or [])[:8]:
        inc = r["incident"]
        now = r["call"] or ("LOSER" if r in (res.get("losers") or []) else "no call")
        L.append(f"  incident days out: {r['group']} ({r['family']}) {r['block']} ET: {inc['days']} day(s), "
                 f"{_inc_ids(inc)}, trading {inc['trading']:+.2f} on {inc['cts']:g} contracts. With them net "
                 f"{inc['net_all']:+.2f} ({inc['net_day_all']:+.2f}/day over {inc['days_all']} days, p {inc['p_all']}); "
                 f"without them net {r['net']:+.2f} ({r['net_day']:+.2f}/day over {r['days']} days, q {r['q']}): {now}"
                 + ("; with them it clears the losers bar (a LOSER or a STAND DOWN)" if inc.get("off_losers") else "")
                 + ("; OPEN: its incident has no rule yet" if inc.get("open") else ""))
    return L


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Quoted windows: the ET hours where quoted families lose or earn.")
    ap.add_argument("--day", help="the review day (default: yesterday in ET)")
    ap.add_argument("--json", action="store_true", help="print the whole result as JSON")
    a = ap.parse_args(argv)
    day = date.fromisoformat(a.day) if a.day else datetime.now(ET).date() - timedelta(days=1)
    res = scan(day)
    if a.json:
        print(json.dumps(res, indent=1))
    else:
        print("\n".join(summary_lines(res)).encode("ascii", "replace").decode("ascii"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
