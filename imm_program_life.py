#!/usr/bin/env python3
"""imm_program_life.py -- how long a series' reward programs pay, and how often
they come back, for the IMM daily review (read-only; nothing here imports
incentive_mm).

Jack 2026-12-05 ("Do this task here", on "Review: price enrolment ideas over the
program's life"). The 12/04 review offered KXUSISMSERV at "+$18/day" off a
$206/day pool that was a $300 listing boost ending 12/06 05:00Z, and the 12/01
review offered the South Africa trade balance (it said "Saudi") off a $183/day
program ending that same night, the series' 2nd since 9/30. Of the three
enrolments the reviews asked a yes for (12/01, 12/02, 12/04), only the OpenAI
agent ladder's pool comes back: a program paid it on every day since 9/28 (16
programs). A pool's $/day says nothing about how long it pays or whether it
returns, and an enrolment -- one line in extra_allow_series.json -- is worth
what is left of the program now plus whatever recurs.

THE SOURCE is STATUS_DIR/reward_programs.json, which imm_reward_recon.py
rewrites from Kalshi's /incentive_programs (every status) on each run: one
record a market, {"start", "end", "paid", "reward", "periods": [[start, end,
paid], ...], "period_rewards": [...]}. A period_reward is in 1e-4 $: KXUSISMSERV-
27JAN07's 15 markets x 200000 = $300 over its 1.46-day period = $206/day, the
gap scan's own pool for the event. EACH PERIOD PAYS ITS OWN REWARD (12/08; Jack:
"Yes, switch it"): period_rewards[i], which imm_reward_recon writes aligned with
periods since 12/05 (c5ebae0; programs that overlap on one market are merged
into one period there, their rewards summed). A period without one -- null
there (a merged program had no reward), or a record with no aligned list --
pays the record's one `reward`, the first program read for the market (its
newest, on the 5 series checked 12/05), as every period did until 12/08. Then a
series whose reward changed was off by the change: on 12/05 the file had
KXTOURCANCEL at $372/day, its December $170 program read for every week (each
earlier week paid $100, one $85), against the hourly scan's $219/day for the
$100 program paying then; on 12/08, 22,955 of the file's 349,611 market records
had a period paying other than `reward`. Only the wanted series are decoded:
the file runs ~34 MB.

FOR A SERIES at `now` (summarize):
  now      the periods paying now: markets, the pool's $/day, the first and the
           last end, and the $ left in them (each period's $/day x its time left);
  next     the earliest period that starts later, if any;
  history  its programs (an event's period) in the last HISTORY_DAYS, the days
           any of them paid and the $ they paid (each period's $/day x its time
           in the window), averaged over the days since its first program, at
           least MIN_HISTORY_DAYS and at most HISTORY_DAYS. A series that first
           paid 3 days ago is averaged over 30, the days before it counting as
           unpaid, so a listing wave does not average at its own rate; a weekly
           ladder that began 66 days ago is not charged for the 24 days before
           it existed. The file reaches back to July 2026, past the window
           (checked 12/05). Under MIN_HISTORY_DAYS the series is flagged new.
forward() is the pool's $/day over the next HISTORY_DAYS: what pays now at its
own rate until it ends, then the series' average. value() carries a scan's x1
(its modelled $/day for us on today's pool) over the program's life: x1 times
the life's own ratio of what is left (x1_left, $), of the average (x1_avg,
$/day) and of the forward rate (x1_90d, $/day: the review ranks and bars
enrolments on it) to what pays now. Both sides of each ratio come from one
source, so a stale reward or an event the scan does not price cancels instead
of landing in x1 (6 of the 130 not-enrolled series on 12/05 had the file's pool
over 1.25x the scan's, KXSNOWNYE 23x). Every $ is Kalshi's listed pool; every x1
is MODELLED, since the next program's book may differ.

  python imm_program_life.py KXUSISMSERV KXSATRADEBAL     # one line a series
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
UNIT = 10000.0              # period_reward is in 1e-4 $
HISTORY_DAYS = 90.0         # the history window, and the forward one
MIN_HISTORY_DAYS = 30.0     # a series averaged over at least this many days (newer: flagged new)
SOON_H = 48.0               # the plan check: everything paying a series now ends within this ...
RECUR_SHARE = 0.5           # ... and it is new or paid on under this share of its days (else it re-lists) ...
BOOST_RATIO = 0.5           # ... or the next 90 days' pool comes to under this share of today's
ENROL_BAR = 5.0             # $/day at x1 over the next 90 days: the review's enrolment bar (step 5)
FILE_NAME = "reward_programs.json"
_LIVE_STATUS = r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm"
_SERIES_RX = re.compile(r"[A-Z0-9]+")


def default_path() -> str:
    return os.path.join(os.environ.get("IMM_STATUS_DIR") or _LIVE_STATUS, FILE_NAME)


def _f(v, d: float = 0.0) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return d
    return x if math.isfinite(x) else d


def _num(v) -> Optional[float]:
    """A finite number, else None: a period_reward the file left null (or broken)."""
    if v is None or isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _ts(v) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip()
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _event(ticker: str) -> str:
    """KXUSISMSERV-27JAN07-T57.0 -> KXUSISMSERV-27JAN07 (a two-part ticker is its own event)."""
    return ticker.rsplit("-", 1)[0] if ticker.count("-") >= 2 else ticker


def et(ts: Optional[float]) -> str:
    return "n/a" if ts is None else datetime.fromtimestamp(ts, ET).strftime("%m-%d %H:%M ET")


def both(ts: Optional[float]) -> str:
    """'12-06 00:00 ET (12-06 05:00Z)': a program end, in ET and in Kalshi's UTC."""
    return "n/a" if ts is None else f"{et(ts)} ({datetime.fromtimestamp(ts, timezone.utc):%m-%d %H:%M}Z)"


def dur(secs: float) -> str:
    """19h, 3.5d."""
    return f"{secs / 3600.0:.0f}h" if secs < 2 * 86400 else f"{secs / 86400.0:.1f}d"


# ---- reading ----------------------------------------------------------------------

def load(series: Iterable[str], path: Optional[str] = None
         ) -> Tuple[Dict[str, List[Tuple[str, dict]]], Optional[str]]:
    """({series: [(market ticker, record)]}, error) for the wanted series only:
    the file is read as text and only their keys decoded. error is None, or why
    the file could not be read -- then nothing is known, and callers say so
    rather than read it as "no program"."""
    want = sorted({str(s) for s in series if s and _SERIES_RX.fullmatch(str(s))})
    out: Dict[str, List[Tuple[str, dict]]] = defaultdict(list)
    if not want:
        return out, None
    path = path or default_path()
    try:
        with open(path, encoding="utf-8") as fh:
            txt = fh.read()
    except (OSError, ValueError) as e:
        return out, f"{os.path.basename(path)} unreadable ({type(e).__name__})"
    if not txt.lstrip().startswith("{"):
        return out, f"{os.path.basename(path)} is not a JSON object"
    # a key is "<series>-...": the "-" keeps KXRAIN from taking KXRAINNYC's markets
    rx = re.compile(r'"((?:' + "|".join(map(re.escape, want)) + r')-[^"\\]*)"\s*:\s*')
    dec = json.JSONDecoder()
    for m in rx.finditer(txt):
        try:
            rec, _end = dec.raw_decode(txt, m.end())
        except ValueError:
            continue
        if isinstance(rec, dict):
            t = m.group(1)
            out[t.split("-", 1)[0]].append((t, rec))
    return out, None


# ---- one series ---------------------------------------------------------------------

def periods_of(recs: Iterable[Tuple[str, dict]]) -> List[Tuple[str, str, float, float, float]]:
    """[(market, event, start, end, the pool's $/day)] for every period of the records.
    Each period pays its own reward, period_rewards[i] (aligned with periods; see the
    module doc), else the record's one `reward`: for a null entry, and for every
    period of a record whose list is missing or not aligned (a record with no
    periods pays `reward` over its window)."""
    out = []
    for t, rec in recs:
        if not isinstance(rec, dict):
            continue
        base = _f(rec.get("reward"))
        ps = rec.get("periods") or [[rec.get("start"), rec.get("end"), rec.get("paid")]]
        ps = ps if isinstance(ps, list) else []
        prs = rec.get("period_rewards") if rec.get("periods") else None
        if not isinstance(prs, list) or len(prs) != len(ps):
            prs = None
        for i, p in enumerate(ps):
            if not isinstance(p, (list, tuple)) or len(p) < 2:
                continue
            a, b = _ts(p[0]), _ts(p[1])
            if a is None or b is None or b <= a:
                continue
            own = _num(prs[i]) if prs is not None else None
            usd = (base if own is None else own) / UNIT
            out.append((t, _event(t), a, b, usd * 86400.0 / (b - a)))
    return out


def _union_secs(ivs: List[Tuple[float, float]]) -> float:
    tot, lo, hi = 0.0, None, None
    for a, b in sorted(ivs):
        if hi is None or a > hi:
            if hi is not None:
                tot += hi - lo
            lo, hi = a, b
        else:
            hi = max(hi, b)
    return tot + (hi - lo if hi is not None else 0.0)


def summarize(recs: Iterable[Tuple[str, dict]], now_ts: float,
              history_days: float = HISTORY_DAYS) -> dict:
    """A series' programs at now_ts (see the module doc): {"markets", "periods",
    "now"?, "next_start", "last_end", "history"?}."""
    per = periods_of(recs)
    out: dict = {"markets": len({p[0] for p in per}), "periods": len(per)}
    if not per:
        return out
    live = [p for p in per if p[2] <= now_ts < p[3]]
    if live:
        out["now"] = {"markets": len({p[0] for p in live}), "events": len({p[1] for p in live}),
                      "pool_day": round(sum(p[4] for p in live), 2),
                      "ends_first": min(p[3] for p in live), "ends_last": max(p[3] for p in live),
                      "left_usd": round(sum(p[4] * (p[3] - now_ts) / 86400.0 for p in live), 2)}
    later = [p[2] for p in per if p[2] > now_ts]
    out["next_start"] = min(later) if later else None
    out["last_end"] = max((p[3] for p in per if p[3] <= now_ts), default=None)
    first = min(p[2] for p in per)
    since = max(now_ts - history_days * 86400.0, first)
    seen = max(now_ts - since, 0.0) / 86400.0               # the days on record in the window
    days = min(max(seen, MIN_HISTORY_DAYS), history_days)   # the days it is averaged over
    paid, ivs, progs = 0.0, [], set()
    for _t, ev, a, b, usd_day in per:
        a2, b2 = max(a, since), min(b, now_ts)
        if b2 > a2:
            paid += usd_day * (b2 - a2) / 86400.0
            ivs.append((a2, b2))
            progs.add((ev, round(a / 3600.0), round(b / 3600.0)))
    paid_days = _union_secs(ivs) / 86400.0
    out["history"] = {"days": round(days, 1), "seen": round(seen, 1), "since": since, "first": first,
                      "programs": len(progs), "days_paid": round(paid_days, 1),
                      "share_paid": round(min(paid_days / days, 1.0), 3), "paid_usd": round(paid, 2),
                      "avg_day": round(paid / days, 2), "young": seen < MIN_HISTORY_DAYS}
    return out


def forward(life: Optional[dict], now_ts: float, days: float = HISTORY_DAYS) -> Optional[float]:
    """The listed pool's $/day over the next `days`: what pays now, at its own
    rate until it ends (the $ left, capped at `days`), then the series' average
    (history avg_day). None when nothing is known."""
    life = life or {}
    now, h = life.get("now"), life.get("history") or {}
    if not now and not h:
        return None
    left_d = max(_f(now.get("ends_last")) - now_ts, 0.0) / 86400.0 if now else 0.0
    left = _f(now.get("left_usd")) * min(1.0, days / left_d) if now and left_d > 0 else 0.0
    return round((left + max(days - left_d, 0.0) * _f(h.get("avg_day"))) / days, 2)


def life_for(series: Iterable[str], path: Optional[str] = None, now_ts: Optional[float] = None,
             history_days: float = HISTORY_DAYS) -> Tuple[Dict[str, dict], Optional[str]]:
    """({series: summarize(...)} for every wanted series -- {"markets": 0,
    "periods": 0} for one the file holds nothing of -- and the load error, if
    any (then {}: unknown, not "no program")."""
    want = [s for s in dict.fromkeys(series) if s]
    recs, err = load(want, path)
    if err:
        return {}, err
    now_ts = time.time() if now_ts is None else now_ts
    return {s: summarize(recs.get(s) or [], now_ts, history_days) for s in want}, None


def with_scan(life: Optional[dict], pool, end, now_ts: float) -> dict:
    """The life, plus a program the file has not seen yet. imm_reward_recon
    rewrites the file once a day (07:50 ET, task "KL imm program-history"), so
    at the 04:30 review it is ~21h old, while the dashboard's scans run hourly:
    a scan row's `pool` ($/day) and `end` (the earliest of the bot's cutoff,
    the close and the program end, epoch or ISO) stand for what pays now when
    the file has nothing paying, or carry `now` past the file's last end when
    the scan quotes later (only a newer program can do that); then what pays now
    is the scan's pool, so value()'s ratios are on the scan's basis, as its x1
    is. Either is marked ("from_scan", or "file_end" and "file_pool" = the
    file's own last end and $/day)."""
    out = dict(life or {"markets": 0, "periods": 0})
    pool, end = _f(pool), _ts(end)
    if pool <= 0 or end is None or end <= now_ts:
        return out
    now = out.get("now")
    if not now:
        out["now"] = {"markets": None, "events": None, "pool_day": round(pool, 2), "ends_first": end,
                      "ends_last": end, "left_usd": round(pool * (end - now_ts) / 86400.0, 2), "from_scan": True}
    elif end > now["ends_last"] + 3600.0:
        out["now"] = dict(now, ends_last=end, file_end=now["ends_last"], pool_day=round(pool, 2),
                          file_pool=now["pool_day"],
                          left_usd=round(now["left_usd"] + pool * (end - now["ends_last"]) / 86400.0, 2))
    return out


def value(x1, pool, life: Optional[dict], now_ts: float) -> dict:
    """The scan's x1 -- its modelled $/day for us on today's pool -- over the
    program's life: x1 x (what is left now, the series' average, the next 90
    days' pool) / what pays now, as "x1_left" ($), "x1_avg" and "x1_90d" ($/day;
    "r90" = that last ratio). What pays now is the life's own pool (`pool`, the
    scan's, only when nothing pays now), so both sides of each ratio share a
    basis; x1 over the scan's pool times the file's future would carry the file's
    stale reward or an event the scan leaves out into x1 (module doc). MODELLED:
    the share is today's book's."""
    x1 = _f(x1)
    life = life or {}
    now = life.get("now") or {}
    base = _f(now.get("pool_day")) if now else _f(pool)
    if x1 <= 0 or base <= 0:
        return {}
    share = x1 / base
    out = {"share": round(share, 4)}
    if now:
        out["x1_left"] = round(share * _f(now.get("left_usd")), 2)
    h = life.get("history")
    if h:
        out["x1_avg"] = round(share * _f(h.get("avg_day")), 2)
    fwd = forward(life, now_ts)
    if fwd is not None:
        out["x1_90d"] = round(share * fwd, 2)
        out["r90"] = round(fwd / base, 3)
    return out


# ---- words --------------------------------------------------------------------------

def text(life: Optional[dict], now_ts: float, x1=None, pool=None, bar: float = ENROL_BAR) -> str:
    """One line for the evidence pack: when what pays now ends, how often the
    series has paid, and the x1 that is worth (MODELLED)."""
    life = life or {}
    if not life.get("periods") and not life.get("now"):
        return "no program on record for it in reward_programs.json [MODELLED]"
    parts = []
    v = value(x1, pool, life, now_ts) if x1 is not None else {}
    now = life.get("now")
    if now:
        scan = _f(pool)
        off = (scan > 0 and not now.get("from_scan") and not now.get("file_end")
               and abs(scan / max(_f(now.get("pool_day")), 1e-9) - 1.0) > 0.25)
        s = (f"pays ${now['pool_day']:,.0f}/day now" + (f" (the hourly scan prices ${scan:,.0f}/day)" if off else "")
             + f" until {both(now['ends_last'])}, {dur(now['ends_last'] - now_ts)} left")
        if now["ends_first"] < now["ends_last"] - 3600:
            s += f" (the first of it ends {et(now['ends_first'])})"
        s += f", ${now['left_usd']:,.0f} of pool left" + (
            f" (x1 ~${v['x1_left']:,.2f} of it)" if "x1_left" in v else "")
        if now.get("from_scan"):
            s += " (from the hourly scan: listed after reward_programs.json was written)"
        elif now.get("file_end"):
            s += (f" (the hourly scan quotes it past the file's last end, {et(now['file_end'])}: a newer program; "
                  f"the file had ${_f(now.get('file_pool')):,.0f}/day)")
        parts.append(s)
    else:
        nxt, last = life.get("next_start"), life.get("last_end")
        parts.append("no program pays now" + (f", the next starts {both(nxt)}" if nxt else "")
                     + (f", the last ended {et(last)}" if last else ""))
    h = life.get("history") or {}
    if h:
        parts.append(_history_words(h))
    fwd = forward(life, now_ts)
    if fwd is not None:
        how = ("what pays now until it ends, then the average" if now and h else
               "what pays now until it ends, then nothing on record" if now else "the average: nothing pays now")
        s = f"next {HISTORY_DAYS:.0f}d: pool ~${fwd:,.2f}/day ({how})"
        if "x1_90d" in v:
            s += (f", x1 ~${v['x1_90d']:,.2f}/day (x1 now x {v['r90']:.2f}), "
                  f"{'clears' if v['x1_90d'] >= bar else 'under'} the ${bar:g}/day bar")
        parts.append(s)
    return " -- ".join(parts) + " [MODELLED]"


def _history_words(h: dict) -> str:
    """'61d of history (since its first program 10-05): 2 program(s), 6.3d paid (10%), $1,670 =
    $27.41/day averaged'; a new series says over how many days it is averaged."""
    first = datetime.fromtimestamp(h["first"], ET).strftime("%m-%d")
    if h.get("young"):
        head = f"{h['seen']:.0f}d of history (its first program {first}: new, so averaged over {h['days']:.0f}d)"
    elif h.get("since") == h.get("first"):
        head = f"{h['days']:.0f}d of history (since its first program {first})"
    else:
        head = f"{h['days']:.0f}d of history"
    return (f"{head}: {h['programs']} program(s), {h['days_paid']:.1f}d paid ({h['share_paid']:.0%}), "
            f"${h['paid_usd']:,.0f} = ${h['avg_day']:,.2f}/day averaged")


def short(life: Optional[dict], now_ts: float) -> str:
    """The same, for a table cell: 'to 12-06 00:00 ET (12-06 05:00Z), 15h; 61d: 2 progs, 10% paid,
    $27.41/day avg; next 90d ~$29.13/day'."""
    life = life or {}
    if not life.get("periods") and not life.get("now"):
        return "none on record"
    now = life.get("now")
    if now:
        head = f"to {both(now['ends_last'])}, {dur(now['ends_last'] - now_ts)}"
    else:
        nxt = life.get("next_start")
        head = "none now" + (f", next {both(nxt)}" if nxt else "")
    hist = history_short(life)
    fwd = forward(life, now_ts)
    return ((f"{head}; {hist}" if hist else head)
            + (f"; next {HISTORY_DAYS:.0f}d ~${fwd:,.2f}/day" if fwd is not None else ""))


def history_short(life: Optional[dict]) -> str:
    """'61d: 2 progs, 10% paid, $27.41/day avg' -- the history alone ('' without one)."""
    h = (life or {}).get("history") or {}
    if not h:
        return ""
    new = (f" (new: first {datetime.fromtimestamp(h['first'], ET).strftime('%m-%d')})"
           if h.get("young") else "")
    return f"{h['days']:.0f}d: {h['programs']} progs, {h['share_paid']:.0%} paid, ${h['avg_day']:,.2f}/day avg{new}"


def reasons(life: Optional[dict], now_ts: float, soon_h: float = SOON_H,
            boost: float = BOOST_RATIO) -> List[str]:
    """Why an enrolment of the series has to be priced over its programs' life
    ([] when none): nothing on record; nothing pays it now; everything paying
    it now ends within soon_h and nothing says it re-lists (it is new, or paid
    on under RECUR_SHARE of its days: Waymo's city ladder, paid on every one of
    its 68 days by 12 programs, is not short-lived for ending tomorrow); or
    today's pool is a short boost -- the next 90 days' pool (forward()) comes to
    under `boost` of today's."""
    life = life or {}
    now, h = life.get("now"), life.get("history") or {}
    if not life.get("periods") and not now:
        return ["no program on record for it, now or in reward_programs.json's history"]
    why = []
    if not now:
        nxt, last = life.get("next_start"), life.get("last_end")
        why.append("no program pays it now" + (f" (the next starts {both(nxt)})" if nxt else
                                                (f" (the last ended {et(last)})" if last else "")))
        return why
    recurs = bool(h) and not h.get("young") and _f(h.get("share_paid")) >= RECUR_SHARE
    if now["ends_last"] - now_ts <= soon_h * 3600.0 and not recurs:
        if not h:
            tail = ", and nothing before it is on record"
        elif h.get("young"):
            tail = f", and it is new (its first program {datetime.fromtimestamp(h['first'], ET):%m-%d})"
        else:
            tail = f", and it paid on only {h['share_paid']:.0%} of its last {h['days']:.0f} days"
        why.append(f"everything paying it now ends by {both(now['ends_last'])}, "
                   f"{dur(now['ends_last'] - now_ts)} from now{tail}")
    fwd = forward(life, now_ts)
    if fwd is not None and fwd < boost * _f(now.get("pool_day")):
        head = f"today's ${now['pool_day']:,.0f}/day"
        if not h:                  # only the scan knows it: nothing to say it is a boost, only that it ends
            why.append(f"{head} comes to ~${fwd:,.2f}/day over the next {HISTORY_DAYS:.0f} days (nothing on "
                       f"record to average after it ends)")
        elif h.get("young"):       # too new to call a boost: its days are averaged over MIN_HISTORY_DAYS
            why.append(f"{head} comes to ~${fwd:,.2f}/day over the next {HISTORY_DAYS:.0f} days (new: its "
                       f"{h['seen']:.0f} days of programs averaged over {h['days']:.0f})")
        else:
            why.append(f"{head} is a short boost (~${fwd:,.2f}/day over the next {HISTORY_DAYS:.0f} days)")
    return why


def check(series: str, life: Optional[dict], now_ts: float, title: str = "",
          soon_h: float = SOON_H, boost: float = BOOST_RATIO) -> Optional[str]:
    """The plan check's message for a plan that enrols `series` (reasons()), or None."""
    life = life or {}
    name = f"{series} ({title})" if title else series
    now, h = life.get("now"), life.get("history") or {}
    why = reasons(life, now_ts, soon_h, boost)
    if not why:
        return None
    if not life.get("periods") and not now:
        return f"{name}: {why[0]}: an enrolment buys nothing until one lists, so say why one will"
    avg = (f"its {h['days']:.0f}-day average of ${h['avg_day']:,.2f}/day" if h else "nothing, as it has no history")
    basis = f"what pays now until it ends, then {avg}" if now else avg
    fwd = forward(life, now_ts) or 0.0
    return (f"{name}: {'; '.join(why)}. Price the plan on the next {HISTORY_DAYS:.0f} days -- "
            f"~${fwd:,.2f}/day of listed pool: {basis} -- not today's $/day, or say why it will keep paying")


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="How long a series' reward programs pay, and how often they return.")
    ap.add_argument("series", nargs="+")
    ap.add_argument("--path", default=None, help=f"default: $IMM_STATUS_DIR (or the live folder)/{FILE_NAME}")
    ap.add_argument("--days", type=float, default=HISTORY_DAYS)
    a = ap.parse_args(argv)
    now_ts = time.time()
    lives, err = life_for(a.series, a.path, now_ts, a.days)
    if err:
        print(f"ERROR: {err}")
        return 1
    for s in a.series:
        print(f"{s}: {text(lives.get(s), now_ts)}")
        msg = check(s, lives.get(s), now_ts)
        if msg:
            print(f"  plan check: {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
