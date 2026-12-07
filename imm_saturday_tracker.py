#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""imm_saturday_tracker.py — weekly re-measurement of the Saturday ladder
multiplier (Jack 2026-09-12: "Saturday multiplier of 1.5x, only on long-dated
families. and lets remeasure each weekend to understand performance").

For every ET day since the multiplier went live (SINCE, default 2026-09-12)
it computes, separately for the LONG-DATED families the multipliers apply
to and for the EXCLUDED daily families (imm.is_daily_series: the prefix
floor gas/diesel/rain/temp plus the structural class the bot persists in
daily_series.json):

  resting     mean own resting contracts (cycle log `quoted`, one cycle =
              1/cycles-that-day of a day)
  rent        modelled reward accrual, $/day (est_frac x pool_per_day per
              cycle; pre-realization — paid credits ran ~1.2x modelled since
              Aug 1, ~2x on the mention family)
  fills       own maker fills from the fills_*.jsonl sink, contracts
  turnover    fills / resting  (contracts filled per resting contract-day)
  rent/fill   rent per filled contract, cents   <- the decision metric
  mo24        24h mark-out per filled contract, cents, from cycle-log mids
              (the early read on fresh fills: available the next day)
  settled     share of filled contracts whose market has settled
  loss/fill   settlement loss per filled contract, cents, on the settled
              subset (settlements_*.jsonl sink; fills in on later runs as
              markets settle)
  net/fill    rent/fill - loss/fill (cents)
  net/ct-day  rent per resting contract-day - turnover x loss/fill (cents):
              what a size multiplier actually scales
  mult        mean cycle-log hour_mult on the group's quoted rows from
              10:00 ET on, outside every quiet window (0-9 ET through
              10/4, 0-8 ET since) — proof the multiplier was live
              (Saturday long-dated 1.5, everything else 1.0)

grouped per day, pooled by day type (Saturday / Sunday / Weekday) since
SINCE, and set against the pre-change baseline (2026-08-08..09-11, measured
2026-09-12 from the account fills API + cycle logs, same definitions).

The bot's OWN sinks are the source (IMM_LOGGING.md): fills_*.jsonl is exactly
the bot's fills (no account-sharing ambiguity), settlements_*.jsonl carries
the result of every market it held at settle. Cycle-log parsing (0.8-0.9 GB a
day since November) streams PARSE_COLS in CHUNK_ROWS chunks, one day at a
time, and is cached per file day under STATUS_DIR/sat_tracker_cache/, for
complete logs only and keyed on the log's size + mtime (load_cycle_data); the
live UTC day is parsed every run. Only the mids of filled tickers are kept in
memory (the mark-outs need nothing else).

Scheduled "KL imm saturday-tracker" WEEKLY Monday 07:40 ET (after the 07:10
digest / 07:20 gaps / 07:25 opportunistic). --print builds and prints only;
--dry builds, prints and skips the email; --test emails without the sent
marker; --html-out PATH also writes the HTML body to PATH (with --print: a
no-send preview of the email).

2x gate (Jack 2026-09-26: "2x next saturday if today + prior saturdays show
no sign of edge degradation"): every run also scores the boosted Saturdays
(evaluate_gate: D1 in dollars against the level below -- since 2026-10-26,
in place of G1's per-contract rate -- and G2-G4); the SCHEDULED run writes
the bot's verdict file STATUS_DIR/sat_mult_gate.json once, and
--gate-rewrite rewrites it by hand.

Step-up watch (Jack 2026-09-28, after the 2x PASS: "keep an eye on if i
should increase it even further, after a few saturdays at 2x"): REPORT ONLY.
While a step-up is in force, the Saturdays that ran at it get the same
checks, D1 against the level below in dollars, and the email says WATCHING
/ RAISE / HOLD / DEGRADED / UNMEASURED (evaluate_stepup; the verdict rides
in the subject).

THE BOOSTED BOOK (Jack 2026-11-30: "help make 'IMM Saturday x1.5 tracker -
through 2026-11-29 - step-up: x2.5 worth trying' email clearer and easier to
read, and tell me the takeaway", then "Restyle + fix it"). Since November the
long-dated group carries huge books that run x1 on Saturdays -- the
presidential-primary waves, the FX / metals / S&P "after economic events"
ladders, monthly rain: at noon ET Sat 11/28 they were 53% of the quoted rows
and 97% of the quoted contracts. The old read took a Saturday's level from
the whole group's mean hour_mult, so the November x2 Saturdays were filed as
x1.25 / x1.5 and compared with each other, and every per-contract rate of the
group read ~0. Every Saturday is now judged on the series that carried its
Saturday size that day (boosted_books: the series' day-block mean hour_mult
>= BOOST_FRAC x the level) against THE SAME SERIES on its anchor weekdays
(gate_blocks' per-Saturday units); the rest leave both sides, and the email
says how much of the book that was. A Saturday's level is the one the bot's
own rules configured (configured_sat_level: SAT_SIZE_MULT x1.5 from
2026-09-12, the gate file's step-up from its effective_from); the boosted
book's mean hour_mult only checks it, and a Saturday more than LEVEL_TOL off
is flagged ("ran at x1.7, configured x2") and not judged, never re-levelled.
The email leads with the verdict and one dollar table (render_html), the
detail tables follow under "Details".
Credentials: ALERT_EMAIL_FROM /
ALERT_EMAIL_PASSWORD from the
environment, falling back to HKCU\\Environment like the other IMM reports.
"""
import argparse
import bisect
import glob
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.abspath(__file__))
LAUNCHER_PATH = os.path.join(REPO, "run_incentive_mm.ps1")


def _env_from_registry(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except (OSError, ImportError):
        return ""


def _apply_launcher_env() -> dict:
    """Mirror the live bot's config BEFORE incentive_mm is imported, so
    SAT_SIZE_MULT / SAT_MULT_EXCLUDE here are the live ones: the env
    run_incentive_mm.ps1 hands the bot, read by imm_launcher_env ($ProbeEnv,
    the cmd line's IMM_POLL_SECS and, since 2026-11-30, env_overrides.txt's
    size overrides; a name the launcher unsets is removed)."""
    import imm_launcher_env
    return imm_launcher_env.apply_launcher_env(launcher_path=LAUNCHER_PATH)


_LAUNCHER_ENV = _apply_launcher_env()
for _v in ("ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD"):
    if not os.environ.get(_v):
        _val = _env_from_registry(_v)
        if _val:
            os.environ[_v] = _val

import incentive_mm as imm                      # noqa: E402
from incentive_mm import ET, STATUS_DIR, log    # noqa: E402
# cycle logs older than 35 days are .csv.gz (imm_log_retention, R-261124-03)
import imm_logfiles                             # noqa: E402

import numpy as np                              # noqa: E402
import pandas as pd                             # noqa: E402

SINCE = os.environ.get("IMM_SAT_TRACKER_SINCE", "2026-09-12")
CACHE_DIR = os.path.join(STATUS_DIR, "sat_tracker_cache")
imm.load_daily_series_file()          # the bot's persisted structural daily set
EXCL = tuple(imm.DAILY_PREFIXES)
GROUPS = ("long-dated", "excluded")
COLS = ("ts,ticker,ext_bid,ext_ask,yes_depth,no_depth,target,est_frac,qual_sides,acct_pos,own_pos,"
        "pool_per_day,quoted,own_bid_ct,own_ask_ct,own_bid_top,own_ask_top,own_pad_bid_ct,"
        "own_pad_ask_ct,want_bid_ct,want_ask_ct,want_pad_ct,hour_mult,rung_lo,room_buy,room_sell,"
        "vol24h,discount,is_scan,is_sticky,reduce_only,fast,run_id,config_hash").split(",")

# Pre-change baseline, 2026-08-08..09-11 (25 weekday / 4 Saturday / 4 Sunday
# full days), measured 2026-09-12 with these same definitions from the account
# fills API joined to the cycle logs. Modelled rent, pre-realization.
BASELINE = {
    ("long-dated", "Weekday"):  dict(resting=12745, rent=198.4, fills=6539, turnover=0.51, rent_per_fill=3.03, loss_per_fill=1.92, net_per_fill=1.11, net_per_ct_day=0.57),
    ("long-dated", "Saturday"): dict(resting=13209, rent=137.6, fills=1020, turnover=0.08, rent_per_fill=13.48, loss_per_fill=5.43, net_per_fill=8.05, net_per_ct_day=0.62),
    ("long-dated", "Sunday"):   dict(resting=6351, rent=43.7, fills=2361, turnover=0.37, rent_per_fill=1.85, loss_per_fill=1.53, net_per_fill=0.32, net_per_ct_day=0.12),
    ("excluded", "Weekday"):    dict(resting=2165, rent=107.8, fills=2850, turnover=1.32, rent_per_fill=3.78, loss_per_fill=4.14, net_per_fill=-0.36, net_per_ct_day=-0.47),
    ("excluded", "Saturday"):   dict(resting=1736, rent=76.2, fills=1811, turnover=1.04, rent_per_fill=4.21, loss_per_fill=2.63, net_per_fill=1.58, net_per_ct_day=1.64),
    ("excluded", "Sunday"):     dict(resting=1393, rent=77.4, fills=1436, turnover=1.03, rent_per_fill=5.39, loss_per_fill=9.48, net_per_fill=-4.09, net_per_ct_day=-4.21),
}


def group_of(series: str) -> str:
    """Same classification the bot sizes with: prefix floor + the structural
    daily set (imm.is_daily_series), so 'excluded' here == no multiplier."""
    return "excluded" if imm.is_daily_series(series) else "long-dated"


def day_type(d: str) -> str:
    wd = datetime.strptime(d, "%Y-%m-%d").weekday()
    return "Saturday" if wd == 5 else ("Sunday" if wd == 6 else "Weekday")


# ---------------------------------------------------------------------------
# cycle logs -> per (et_date, et_hour, series) sums, cycles per hour, mids
# ---------------------------------------------------------------------------

# The parse reads PARSE_COLS only, CHUNK_ROWS rows at a time, and keeps every
# aggregate additive across chunks (sums, row counts, distinct cycle stamps,
# mid sum + count), so its output is the whole-file parse's. Until 2026-12-01
# it read all 34 columns of a day as one dtype=str frame: ~10 GB for a 0.9 GB
# November log, on a 16 GB box shared with the live bot (the 11/30 run spent
# 4,408 s on one day, 3 h in all).
PARSE_COLS = ("ts", "ticker", "ext_bid", "ext_ask", "est_frac", "pool_per_day", "quoted", "hour_mult")
CHUNK_ROWS = 400_000
_SER_KEYS = ["et_date", "et_hour", "series"]


class _NoOverlongLines:
    """A text file filtered to the lines with at most len(COLS) fields. A row
    with more (two writes run together) was a bad line the whole-file read
    skipped; with usecols the reader keeps it. The bot writes no quoted field,
    so a comma count is the field count."""

    def __init__(self, f, max_commas: int):
        self._it, self._max, self._buf, self._n = iter(f), max_commas, [], 0

    def read(self, size: int = -1) -> str:
        while size < 0 or self._n < size:
            line = next(self._it, None)
            if line is None:
                break
            if line.count(",") <= self._max:
                self._buf.append(line)
                self._n += len(line)
        data = "".join(self._buf)
        out, rest = (data, "") if size < 0 else (data[:size], data[size:])
        self._buf, self._n = ([rest], len(rest)) if rest else ([], 0)
        return out


def _parse_chunk(df: pd.DataFrame, sers: list, hms: list, cycs: list, mids: list) -> None:
    """One chunk's additive aggregates, appended to the four lists."""
    df = df[df["ts"] != "ts"]                       # an inline header: a schema change re-emits it
    # ISO8601, not inferred: a chunk that starts on a torn row would
    # otherwise parse its 400k stamps one by one through dateutil
    ts = pd.to_datetime(df["ts"], utc=True, errors="coerce", format="ISO8601")
    df = df[ts.notna()].copy()
    ts = ts[ts.notna()]
    if df.empty:
        return
    for c in ("ext_bid", "ext_ask", "est_frac", "pool_per_day", "quoted", "hour_mult"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    et = ts.dt.tz_convert("America/New_York")
    df["et_date"] = et.dt.strftime("%Y-%m-%d")
    df["et_hour"] = et.dt.hour
    df["series"] = df["ticker"].str.split("-").str[0]
    df["quoted"] = df["quoted"].fillna(0.0)
    df["est_usd"] = df["est_frac"].fillna(0.0) * df["pool_per_day"].fillna(0.0)
    sers.append(df.groupby(_SER_KEYS).agg(sum_est_usd=("est_usd", "sum"), sum_quoted=("quoted", "sum"),
                                          n_rows=("ts", "size")))
    # hour_mult outside the 0-9am ET quiet window (its x2 would otherwise
    # dominate a partial morning): Saturday long-dated rows should read the
    # Saturday knob exactly, everything else 1.0.
    qd = df[(df["quoted"] > 0) & ~df["et_hour"].between(0, 9)]
    hms.append(qd.groupby(_SER_KEYS).agg(q_rows=("ts", "size"), hm_sum=("hour_mult", "sum")))
    cycs.append(df[["et_date", "et_hour", "ts"]].drop_duplicates())
    m = pd.DataFrame({"ticker": df["ticker"].to_numpy(), "b10": (ts.astype("int64") // 10**9 // 600 * 600).to_numpy(),
                      "mid": ((df["ext_bid"] + df["ext_ask"]) / 2.0).to_numpy()}).dropna(subset=["mid"])
    mids.append(m.groupby(["ticker", "b10"])["mid"].agg(["sum", "count"]))


def _parse_cycle_file(path: str, chunk_rows: int = None):
    sers, hms, cycs, mids = [], [], [], []
    with imm_logfiles.open_text(path) as fh:
        reader = pd.read_csv(_NoOverlongLines(fh, len(COLS) - 1), names=COLS, header=None, usecols=list(PARSE_COLS),
                             dtype=str, engine="c", on_bad_lines="skip", chunksize=chunk_rows or CHUNK_ROWS)
        for df in reader:                           # one chunk in memory at a time
            _parse_chunk(df, sers, hms, cycs, mids)
    if not sers:
        return (pd.DataFrame(columns=_SER_KEYS + ["sum_est_usd", "sum_quoted", "n_rows", "q_rows", "hm_sum"]),
                pd.DataFrame(columns=["et_date", "et_hour", "n_cycles"]), pd.DataFrame(columns=["ticker", "b10", "mid"]))
    ser = pd.concat(sers).groupby(level=_SER_KEYS).sum()
    hm = pd.concat(hms).groupby(level=_SER_KEYS).sum()
    ser = ser.join(hm, how="left").fillna({"q_rows": 0, "hm_sum": 0.0}).reset_index()
    cyc = (pd.concat(cycs, ignore_index=True).drop_duplicates().groupby(["et_date", "et_hour"])["ts"].size()
           .reset_index(name="n_cycles"))
    mm = pd.concat(mids).groupby(level=["ticker", "b10"]).sum()
    mids = (mm["sum"] / mm["count"]).rename("mid").reset_index()
    return ser, cyc, mids


# The parse cache, one entry per COMPLETE cycle log: CACHE_DIR/<day>_series,
# _cycles and _mids.csv, then <day>_sig.json (the log's size + mtime and
# CACHE_VERSION), written last. An entry is served only while its signature
# matches the log as it is now; a log that changed since, or a triple with no
# signature, is parsed again. Until 2026-10-02 the live UTC day was cached too
# and served as complete once the day was past: 9/12, 9/14, 9/21 and 9/29 read
# as partial days. Bump CACHE_VERSION whenever _parse_cycle_file's output
# changes.
CACHE_VERSION = 1
CACHE_PARTS = ("series", "cycles", "mids")
LOG_SETTLE_SECS = 600


def _log_sig(path: str) -> dict:
    """The original bytes' size + mtime: a log compressed by imm_log_retention
    keeps both (gzip trailer + os.utime), so its cache entry is still served."""
    return {"v": CACHE_VERSION, "size": imm_logfiles.orig_size(path),
            "mtime_ns": os.stat(path).st_mtime_ns}


def _log_complete(day: str, sig: dict, now: float) -> bool:
    """The bot names every cycle-log write after the UTC date at write time,
    so cycle_log_<day>.csv stops growing when its UTC day ends. Final once
    the day is LOG_SETTLE_SECS over and the file has sat still that long
    (imm_dashboard.file_complete's rule)."""
    end = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() + 86400
    return now >= end + LOG_SETTLE_SECS and now - sig["mtime_ns"] / 1e9 >= LOG_SETTLE_SECS


def _cache_paths(day: str):
    return ([os.path.join(CACHE_DIR, f"{day}_{k}.csv") for k in CACHE_PARTS],
            os.path.join(CACHE_DIR, f"{day}_sig.json"))


def _read_cache(day: str, sig: dict):
    """(series, cycles, mids) for `day` from the cache, or None unless the
    entry was parsed from the log exactly as it is now."""
    parts, sig_path = _cache_paths(day)
    try:
        with open(sig_path, encoding="utf-8") as f:
            if json.load(f) != sig:
                return None
        ps, pc, pm = parts
        return pd.read_csv(ps, dtype={"et_date": str}), pd.read_csv(pc, dtype={"et_date": str}), pd.read_csv(pm)
    except (OSError, ValueError):
        return None


def _write_cache(day: str, sig: dict, frames) -> None:
    """The three frames, then the signature: an interrupted write leaves no
    entry that can be served."""
    parts, sig_path = _cache_paths(day)
    if os.path.exists(sig_path):
        os.remove(sig_path)
    for p, df in zip(parts, frames):
        df.to_csv(p, index=False)
    tmp = sig_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sig, f)
    os.replace(tmp, sig_path)


def load_cycle_data(first_file_day: str, now: float = None, tickers=None):
    """(series-hours, cycles per hour, mid table) over every cycle log from
    first_file_day, one day at a time. `tickers`: keep only these tickers'
    mids (the mark-outs read the filled tickers' mids, nothing else; all of
    them run to GBs in memory since November). The cache keeps every mid."""
    keep = None if tickers is None else set(tickers)
    os.makedirs(CACHE_DIR, exist_ok=True)
    now = time.time() if now is None else now
    today_utc = datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d")
    sers, cycs, mids = [], [], []
    for day, path in imm_logfiles.day_files(STATUS_DIR, "cycle_log", "csv"):
        if day < first_file_day or day > today_utc:
            continue
        try:
            sig = _log_sig(path)
        except OSError:
            continue
        frames = _read_cache(day, sig)
        if frames is None:
            t0 = time.time()
            try:
                frames = _parse_cycle_file(path)
            except Exception as e:                      # a torn file must not kill the report
                log(f"[SAT] ! cycle log {day} unreadable: {e}")
                continue
            complete = _log_complete(day, sig, now)
            if complete:
                try:
                    if _log_sig(path) == sig:           # it did not change under the parse
                        _write_cache(day, sig, frames)
                except OSError as e:                    # the cache only saves time
                    log(f"[SAT] ! cache write for {day} failed: {e}")
            log(f"[SAT] parsed cycle_log_{day}.csv ({len(frames[0])} series-hours) in {time.time() - t0:.0f}s"
                + ("" if complete else " [live]"))
        s, c, m = frames
        sers.append(s)
        cycs.append(c)
        mids.append(m if keep is None else m[m["ticker"].isin(keep)])
        del frames, m
    if not sers:
        return pd.DataFrame(), pd.DataFrame(), {}
    ser = pd.concat(sers, ignore_index=True)
    cyc = pd.concat(cycs, ignore_index=True).groupby(["et_date", "et_hour"])["n_cycles"].sum().reset_index()
    mid_tab = {}
    allm = pd.concat(mids, ignore_index=True).groupby(["ticker", "b10"])["mid"].mean().reset_index()
    for tk, g in allm.groupby("ticker"):
        g = g.sort_values("b10")
        mid_tab[tk] = (g["b10"].astype(int).tolist(), g["mid"].astype(float).tolist())
    return ser, cyc, mid_tab


# ---------------------------------------------------------------------------
# fills + settlements sinks
# ---------------------------------------------------------------------------

def load_fills(first_file_day: str) -> pd.DataFrame:
    rows = []
    for path in sorted(glob.glob(os.path.join(STATUS_DIR, "fills_*.jsonl"))):
        day = os.path.basename(path)[6:16]
        if day < first_file_day:
            continue
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("is_taker"):
                    continue
                side = (r.get("side") or "").lower()
                action = (r.get("action") or "buy").lower()
                yp = float(r.get("yes_price_cents") or 0.0)
                px = yp if side == "yes" else 100.0 - yp
                if action == "sell":            # selling YES at p == buying NO at 100-p
                    side = "no" if side == "yes" else "yes"
                    px = 100.0 - px
                t = int(float(r.get("ts") or 0))
                et = datetime.fromtimestamp(t, tz=timezone.utc).astimezone(ET)
                rows.append(dict(t=t, et_date=et.strftime("%Y-%m-%d"), et_hour=et.hour, ticker=r.get("ticker"),
                                 series=r.get("series") or str(r.get("ticker")).split("-")[0],
                                 eff_side=side, px=px, cnt=float(r.get("count") or 0.0)))
    return pd.DataFrame(rows)


# load_results() value for a voided market: a void refunds cost, so each fill
# settles at its own price (zero settlement P&L); there is no YES value.
VOID = "void"


def load_results() -> dict:
    """ticker -> what one YES contract settled at, in cents, from the
    settlements sink: 100 / 0 for a yes / no result, settle_price_cents for a
    scalar (the exact value, e.g. 21.6c on an NFL ladder), VOID for a void.
    The bot writes scalar / void rows since its 2026-09-29 scalar-settlement
    fix (incentive_mm _settle_or_drop). Before it, every scalar settlement
    was logged as "manual_offset" with no price; those rows, like a real
    manual offset, are not a settlement here."""
    res = {}
    for path in sorted(glob.glob(os.path.join(STATUS_DIR, "settlements_*.jsonl"))):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                result = r.get("result")
                if result in ("yes", "no"):
                    res[r["ticker"]] = 100.0 if result == "yes" else 0.0
                elif result == "void":
                    res[r["ticker"]] = VOID
                elif result == "scalar" and r.get("settle_price_cents") is not None:
                    res[r["ticker"]] = float(r["settle_price_cents"])
    return res


def mid_at(mid_tab: dict, ticker: str, t: int, horizon: int):
    ent = mid_tab.get(ticker)
    if not ent:
        return np.nan
    keys, vals = ent
    target = (t + horizon) // 600 * 600
    i = bisect.bisect_left(keys, target)
    if i < len(keys) and keys[i] - target <= 7200:
        return vals[i]
    return np.nan


def last_mid_within(mid_tab: dict, ticker: str, t0: int, t1: int):
    """The last cycle-log mid after t0 and at/before t1, or NaN."""
    ent = mid_tab.get(ticker)
    if not ent:
        return np.nan
    keys, vals = ent
    i = bisect.bisect_right(keys, t1 // 600 * 600) - 1
    return vals[i] if i >= 0 and keys[i] > t0 // 600 * 600 else np.nan


def score_fills(fills: pd.DataFrame, mid_tab: dict, results: dict) -> pd.DataFrame:
    """Group, settlement P&L (settled subset) and 24h mark-out per fill row,
    plus the weighted columns the aggregations sum.

    Two mark-outs. `mo24` is the report's column: the cycle-log mid 24h
    later, NaN when the market was no longer logged then -- which drops 12-62%
    of long-dated fills a day, mostly the ones nearest resolution (a mention
    market settling that evening, a ladder past its kickoff cutoff).
    `mk` is the gate's: the 24h mid, else the settlement value when the
    market has settled, else the last mid logged inside the 24h -- so the
    fills closest to the news are priced, not skipped."""
    f = fills.copy()
    f["group"] = f["series"].map(group_of)
    f["result"] = f["ticker"].map(results)                   # load_results(): cents, VOID, NaN = unsettled
    yes_val = pd.to_numeric(f["result"], errors="coerce")    # NaN for a void too
    paid = np.where(f["eff_side"] == "yes", yes_val, 100.0 - yes_val)
    paid = np.where(f["result"].eq(VOID), f["px"], paid)     # a void refunds the fill's cost
    f["settle_pnl"] = np.where(f["result"].isna(), np.nan, f["cnt"] * (paid - f["px"]) / 100.0)
    mo, mk = [], []
    for r in f.itertuples():
        m = mid_at(mid_tab, r.ticker, r.t, 86400)
        mo.append(np.nan if np.isnan(m) else ((m - r.px) if r.eff_side == "yes" else ((100.0 - m) - r.px)))
        if np.isnan(m):
            res = results.get(r.ticker)
            if res == VOID:                                  # refunded at the fill's own price
                m = r.px if r.eff_side == "yes" else 100.0 - r.px
            elif res is not None:
                m = res
            else:
                m = last_mid_within(mid_tab, r.ticker, r.t, r.t + 86400)
        mk.append(np.nan if np.isnan(m) else ((m - r.px) if r.eff_side == "yes" else ((100.0 - m) - r.px)))
    f["mo24"] = mo
    f["mo24_w"] = f["mo24"] * f["cnt"]
    f["mo24_n"] = np.where(f["mo24"].notna(), f["cnt"], 0.0)
    f["mk"] = mk
    f["mk_w"] = f["mk"] * f["cnt"]
    f["mk_n"] = np.where(f["mk"].notna(), f["cnt"], 0.0)
    f["settled_cts"] = np.where(f["settle_pnl"].notna(), f["cnt"], 0.0)
    return f


# ---------------------------------------------------------------------------
# the table
# ---------------------------------------------------------------------------

def build_rows(ser, cyc, mid_tab, fills, results, through_et: str):
    """One row per (et_date, group) for SINCE..through_et, plus per-day hours
    logged (partial days are flagged and kept out of the pooled rows)."""
    if ser.empty:
        return pd.DataFrame()
    ser = ser[(ser["et_date"] >= SINCE) & (ser["et_date"] <= through_et)].copy()
    cyc = cyc[(cyc["et_date"] >= SINCE) & (cyc["et_date"] <= through_et)]
    day_cycles = cyc.groupby("et_date")["n_cycles"].sum()
    day_hours = cyc.groupby("et_date")["et_hour"].nunique()
    ser["group"] = ser["series"].map(group_of)
    ser = drop_ladder_hm(drop_evening_hm(ser))
    g = ser.groupby(["et_date", "group"]).agg(sum_est=("sum_est_usd", "sum"), sum_q=("sum_quoted", "sum"),
                                              q_rows=("q_rows", "sum"), hm_sum=("hm_sum", "sum")).reset_index()
    g["cycles"] = g["et_date"].map(day_cycles)
    g["hours"] = g["et_date"].map(day_hours)
    g["resting"] = g["sum_q"] / g["cycles"]
    g["rent"] = g["sum_est"] / g["cycles"]
    g["mult"] = g["hm_sum"] / g["q_rows"].replace(0, np.nan)

    if not fills.empty:
        f = score_fills(fills[(fills["et_date"] >= SINCE) & (fills["et_date"] <= through_et)], mid_tab, results)
        fa = f.groupby(["et_date", "group"]).agg(fills=("cnt", "sum"), settled_cts=("settled_cts", "sum"),
                                                 settle_pnl=("settle_pnl", "sum"), mo24_w=("mo24_w", "sum"),
                                                 mo24_n=("mo24_n", "sum")).reset_index()
        g = g.merge(fa, on=["et_date", "group"], how="left")
    for c in ("fills", "settled_cts", "settle_pnl", "mo24_w", "mo24_n"):
        if c not in g.columns:
            g[c] = 0.0
    g = g.fillna({"fills": 0.0, "settled_cts": 0.0, "settle_pnl": 0.0, "mo24_w": 0.0, "mo24_n": 0.0})
    g["day_type"] = g["et_date"].map(day_type)
    g["partial"] = g["hours"] < 20
    return g


def _derive(a: pd.DataFrame) -> pd.DataFrame:
    """Per-row metrics from summed columns (works for single days and pools)."""
    out = pd.DataFrame(index=a.index)
    out["days"] = a["days"]
    out["resting"] = a["resting"] / a["days"]
    out["rent$/d"] = a["rent"] / a["days"]
    out["fills/d"] = a["fills"] / a["days"]
    out["turnover"] = a["fills"] / a["resting"].replace(0, np.nan)
    out["rent/fill"] = 100.0 * a["rent"] / a["fills"].replace(0, np.nan)
    out["mo24"] = a["mo24_w"] / a["mo24_n"].replace(0, np.nan)
    out["settled%"] = 100.0 * a["settled_cts"] / a["fills"].replace(0, np.nan)
    out["loss/fill"] = -100.0 * a["settle_pnl"] / a["settled_cts"].replace(0, np.nan)
    out["net/fill"] = out["rent/fill"] - out["loss/fill"]
    out["net/ct-day"] = 100.0 * a["rent"] / a["resting"].replace(0, np.nan) - out["turnover"] * out["loss/fill"]
    out["mult"] = a["mult"]
    return out


# ---------------------------------------------------------------------------
# the x2 gate (Jack 2026-09-26, after the 9/19 + partial 9/26 read: "2x next
# saturday if today + prior saturdays show no sign of edge degradation").
#
# The edge the Saturday multiplier sells is net per RESTING contract-hour --
# modelled rent minus the 24h mark-out cost of the fills it draws -- above
# what a weekday contract earns. Every boosted Saturday (9/12 from 10:00 ET:
# the knob went live ~09:10 ET, so its 0-9 block is not a boosted
# observation; 9/19; 9/26) is scored per ET block (quiet = the hours the
# bot's global window boosts THAT day, quiet_hours(): 0-9 ET x2 through
# 2026-10-04, 0-8 ET x3 from 10-05 -- Saturday multiplies on top; day = the
# rest of the day) against the weekdays of its own Mon-Fri
# (that week's regime: listing waves, blocklists), or every weekday in the
# window when its own week has fewer than two -- since 2026-12-01 on its
# boosted book only (the series that carried its configured level, the same
# series on those weekdays: gate_blocks' per-Saturday units), at the level the
# bot's rules configured (configured_sat_level). Signs of degradation, any
# one of which fails the gate:
#   D1 dollars          (since 2026-10-26, in place of G1's net per resting
#                       contract-hour against the weekdays, a rate that falls
#                       whenever the size rises) the Saturday made less than
#                       the level below would have that day (dollar_checks);
#   G2 net positive     the Saturday's boosted hours net <= 0;
#   G3 mark-out         its fills mark out more than GATE_MARKOUT_TOL_C per
#                       contract worse than its weekdays' fills over the same
#                       blocks (the bigger size is getting picked off);
#   G4 settled          pooled over every boosted Saturday, rent per fill
#                       minus settlement loss per SETTLED fill < 0 (not
#                       judged under GATE_MIN_SETTLED_CTS settled contracts).
# Every boosted Saturday through the newest must be MATURE (a full day plus
# 24h, so every mark-out exists), else the verdict is PENDING and nothing is
# written. The scheduled run writes imm.SAT_GATE_FILE ONCE -- an existing
# file is never overwritten; --gate-rewrite re-evaluates by hand -- with
# effective_from = the first Saturday after the run. The bot reads it.
# ---------------------------------------------------------------------------

GATE_KNOB_LIVE = ("2026-09-12", 10)     # first full ET hour the x1.5 was live
GATE_MARKOUT_TOL_C = 2.0
GATE_MIN_SETTLED_CTS = 500.0
GATE_RULE = "Jack 2026-09-26: 2x next saturday if today + prior saturdays show no sign of edge degradation"
QUIET_HOURS = frozenset(range(0, 10))   # the 0-9 ET window the gate was built on (fallback)
BLOCKS = ("quiet", "day")
BLOCK_START = {"quiet": 0, "day": 10}   # only read against GATE_KNOB_LIVE (9/12)
_SUMS = ("ct_h", "rent_usd", "fills", "mk_w", "mk_n", "settled_cts", "settle_pnl")


def quiet_hours(et_date: str) -> frozenset:
    """The ET hours of the long-dated QUIET block on ET day `et_date`: the
    hours the bot's GLOBAL window boosts that day. imm.global_hour_mults
    follows the launcher's dated switch (IMM_HOUR_SIZE_MULT_NEXT / _FROM,
    Jack 2026-10-02): 0-9 ET x2 through 2026-10-04, 0-8 ET x3 from 10-05,
    where hour 9 is back to x1 and belongs to the day block. A day with no
    boosted hour configured keeps QUIET_HOURS, the blocks' historical meaning.
    The cycle-log parser's hour_mult exclusion stays a fixed 0-9: it only
    feeds the day block's hm, which reads 10-23 either way, so the parse
    cache never depends on the window."""
    d = datetime.strptime(et_date, "%Y-%m-%d").date()
    hrs = frozenset(h for h, m in imm.global_hour_mults(d).items() if m > 1.0)
    return hrs or QUIET_HOURS


def block_of(dates, hours) -> list:
    """'quiet' / 'day' per (ET date, ET hour) row, each by its own day's window."""
    qh = {d: quiet_hours(d) for d in set(dates)}
    return ["quiet" if h in qh[d] else "day" for d, h in zip(dates, hours)]


def _hour_span(hours) -> str:
    """{0,...,8} -> '0-8'; separate runs joined by ','."""
    hs = sorted(hours)
    if not hs:
        return "none"
    runs, start, prev = [], hs[0], hs[0]
    for h in hs[1:]:
        if h == prev + 1:
            prev = h
            continue
        runs.append((start, prev))
        start = prev = h
    runs.append((start, prev))
    return ",".join(f"{a}-{b}" if a != b else f"{a}" for a, b in runs)


def block_label(block: str, et_date: str) -> str:
    """'0-9 ET' / '10-23 ET' on the old window, '0-8 ET' / '9-23 ET' from 10/5."""
    q = quiet_hours(et_date)
    return f"{_hour_span(q if block == 'quiet' else frozenset(range(24)) - q)} ET"


def drop_evening_hm(df: pd.DataFrame) -> pd.DataFrame:
    """df with q_rows / hm_sum zeroed on each day's EVENING hours
    (imm.evening_hour_mults: ET 18-21 x1.5 from 2026-10-05). The parser's
    hour_mult (outside 0-9) is the Saturday-level read -- the gate's
    knob-live test, the step-up watch's _level, the per-day mult column --
    and an evening x1.5 would turn a x2 Saturday into ~x2.25 (and a
    weekday into ~x1.1), so those hours sit out of it. Rent, fills and
    contract-hours are untouched."""
    if df.empty or not {"q_rows", "hm_sum"} <= set(df.columns):
        return df
    ev = {d: set(imm.evening_hour_mults(datetime.strptime(d, "%Y-%m-%d").date()))
          for d in set(df["et_date"])}
    mask = np.array([h in ev[d] for d, h in zip(df["et_date"], df["et_hour"])], dtype=bool)
    if not mask.any():
        return df
    df = df.copy()
    df.loc[mask, ["q_rows", "hm_sum"]] = 0.0
    return df


def drop_ladder_hm(df: pd.DataFrame) -> pd.DataFrame:
    """df with q_rows / hm_sum zeroed on the sports ladder / escalator rows.
    From 2026-10-06 that family rests a flat x3 at every hour
    (imm.SPORTS_LADDER_HOUR_MULT), so its rows log x3 on a weekday day and
    x6 on a x2 Saturday. Left in, they would pull the Saturday-level read
    off its knob, so they sit out of it like the evening hours do. Before
    10/6 they logged the same level as the rest, so dropping them leaves
    those days' reads unchanged. Rent, fills and contract-hours are untouched."""
    if df.empty or not {"q_rows", "hm_sum", "series"} <= set(df.columns):
        return df
    mask = df["series"].map(lambda s: imm.sports_ladder_league(s) is not None).to_numpy(dtype=bool)
    if not mask.any():
        return df
    df = df.copy()
    df.loc[mask, ["q_rows", "hm_sum"]] = 0.0
    return df


# ---------------------------------------------------------------------------
# THE BOOSTED BOOK (Jack 2026-11-30, see the module docstring). A Saturday is
# judged on the series that carried its configured Saturday size, against the
# same series on its anchor weekdays; everything else sits out of both sides.
# ---------------------------------------------------------------------------

SAT_KNOB_FROM = "2026-09-12"    # x1.5 live from ~09:10 ET that day (GATE_KNOB_LIVE); x1 before
BOOST_FRAC = 0.9                # a series carried the level when its day-block mean hour_mult >= this x it
LEVEL_TOL = 0.15                # the boosted book's mean hour_mult this far off the level: flagged, not judged
MIN_BOOSTED_SERIES = 10         # fewer series carrying the level: the Saturday is not measured
METHOD_FROM = "2026-12-01"      # first run on the boosted book (an email before it read the whole group)
X1_TOP = 6                      # x1 books named per Saturday


def configured_sat_level(sat: str, base_mult: float = None) -> float:
    """The Saturday size the bot's own rules configured for ET Saturday `sat`
    (imm.saturday_size_mult's rule, by date): x1 before the knob went live
    (SAT_KNOB_FROM), the gate file's step-up from its effective_from
    (imm.gated_sat_mult), else the ungated knob (`base_mult`, default
    imm.SAT_SIZE_MULT, x1.5 from the launcher)."""
    base = imm.SAT_SIZE_MULT if base_mult is None else float(base_mult)
    if sat < SAT_KNOB_FROM or base <= 0 or base == 1.0:
        return 1.0
    return float(imm.gated_sat_mult(datetime.strptime(sat, "%Y-%m-%d").date()) or base)


def _x(v) -> str:
    """A multiplier for a sentence: 2.0 -> '2', 1.75 -> '1.75', 1.7 -> '1.7'."""
    return f"{float(v):.2f}".rstrip("0").rstrip(".")


def boosted_books(ser: pd.DataFrame, through_et: str, levels: dict = None, base_mult: float = None) -> dict:
    """ET Saturday -> its boosted book, for every Saturday SINCE..through_et
    whose configured level (`levels`, else configured_sat_level) is above x1:
      series      the long-dated series that carried the level: day-block mean
                  hour_mult (quoted rows, evening hours out) >= BOOST_FRAC x it.
                  Sports ladders count (x3 or x4 flat, times the Saturday).
      ran         the boosted series' mean hour_mult, ladders out -- the check
                  on the level; with no series boosted, the mean over the
                  series that carried any Saturday size (> x1.05), if any
      flag        "ran at x1.7, configured x2" when `ran` is more than
                  LEVEL_TOL off the level
      ct_share / row_share / rent_share
                  the boosted series' % of the Saturday's long-dated quoted
                  contracts (all hours), quoted rows (10-23 ET) and modelled
                  rent (all hours)
      x1_top      the biggest books that did not carry it, by contracts
      measurable  MIN_BOOSTED_SERIES or more boosted series and no flag;
                  `why` says otherwise."""
    out = {}
    if ser is None or ser.empty:
        return out
    s = ser[(ser["et_date"] >= SINCE) & (ser["et_date"] <= through_et)]
    sats = sorted(d for d in set(s["et_date"]) if day_type(d) == "Saturday")
    s = s[s["et_date"].isin(sats)]
    s = s[s["series"].map(group_of) == "long-dated"]
    if s.empty:
        return out
    ev = drop_evening_hm(s)
    ev = ev[np.array([b == "day" for b in block_of(ev["et_date"], ev["et_hour"])], dtype=bool)]
    for sat in sats:
        lv = float((levels or {}).get(sat) or configured_sat_level(sat, base_mult))
        if lv <= 1.0:
            continue
        r = s[s["et_date"] == sat].groupby("series").agg(ct=("sum_quoted", "sum"), rent=("sum_est_usd", "sum"),
                                                         rows=("q_rows", "sum"))
        d = ev[ev["et_date"] == sat].groupby("series").agg(q=("q_rows", "sum"), hm=("hm_sum", "sum"))
        r = r.join(d, how="left").fillna({"q": 0.0, "hm": 0.0})
        r = r[(r["ct"] > 0) | (r["q"] > 0)]                    # quoted that Saturday
        r["m"] = r["hm"] / r["q"].replace(0, np.nan)
        boosted = (r["m"] >= BOOST_FRAC * lv).to_numpy(dtype=bool)
        ladder = np.array([imm.sports_ladder_league(x) is not None for x in r.index], dtype=bool)
        chk = r[boosted & ~ladder]
        if not boosted.any():                                  # what ran instead, if anything carried a size
            chk = r[~ladder & (r["m"] > 1.05).to_numpy(dtype=bool)]
        ran = float(chk["hm"].sum() / chk["q"].sum()) if float(chk["q"].sum()) > 0 else float("nan")
        flag = (f"ran at x{_x(ran)}, configured x{lv:g}" if not _isnan(ran) and abs(ran - lv) > LEVEL_TOL else "")
        tot = {k: float(r[k].sum()) for k in ("ct", "rent", "rows")}
        pct = lambda k, mask: 100.0 * float(r.loc[mask, k].sum()) / tot[k] if tot[k] > 0 else float("nan")
        n = int(boosted.sum())
        x1 = r[~boosted].sort_values("ct", ascending=False).head(X1_TOP)
        why = ""
        if n == 0:
            why = f"no series carried x{lv:g}" + (f" ({flag})" if flag else "")
        elif n < MIN_BOOSTED_SERIES:
            why = f"only {n} series carried x{lv:g} (fewer than {MIN_BOOSTED_SERIES})"
        elif flag:
            why = flag
        out[sat] = dict(saturday=sat, level=lv, series=sorted(r.index[boosted]), n_boosted=n, n_series=len(r),
                        ran=ran, flag=flag, ct_share=pct("ct", boosted), row_share=pct("rows", boosted),
                        rent_share=pct("rent", boosted), x1_rent=float(r.loc[~boosted, "rent"].sum()),
                        x1_top=[dict(series=k, m=float(v["m"]), ct_share=100.0 * float(v["ct"]) / tot["ct"] if tot["ct"] else 0.0,
                                     rent_share=100.0 * float(v["rent"]) / tot["rent"] if tot["rent"] else 0.0)
                                for k, v in x1.iterrows()],
                        measurable=not why, why=why)
    return out


def anchor_weekdays(sat: str, weekdays) -> list:
    """The weekdays a Saturday is set against: those of its own Mon-Fri week
    (that week's regime: listing waves, blocklists), or every weekday in the
    window when its own week has fewer than two."""
    d = datetime.strptime(sat, "%Y-%m-%d")
    week = {(d - timedelta(days=k)).strftime("%Y-%m-%d") for k in range(1, 6)}
    own = sorted(set(weekdays) & week)
    return own if len(own) >= 2 else sorted(set(weekdays))


def _unit(blocks: pd.DataFrame, sat: str) -> pd.DataFrame:
    """The gate_blocks rows Saturday `sat` is judged on: its own unit (its
    boosted series, on it and on its anchor weekdays) when the frame carries
    a `sat` column, else every row (one book for every Saturday)."""
    if "sat" in blocks.columns:
        return blocks[blocks["sat"] == sat]
    return blocks


def gate_blocks(ser: pd.DataFrame, cyc: pd.DataFrame, scored: pd.DataFrame, through_et: str,
                books: dict = None) -> pd.DataFrame:
    """Long-dated sums per (et_date, block) from the tracker's own loaders:
    resting contract-hours, modelled $ accrued, fills, mark-out and
    settlement sums, hours logged, and the day block's mean cycle-log
    hour_mult (the parser records it outside 0-9 only). Fills count in
    LOGGED hours only, so a logging gap cannot inflate turnover.

    With `books` (boosted_books), one UNIT per Saturday instead, tagged by a
    leading `sat` column: the Saturday and its anchor weekdays
    (anchor_weekdays), over that Saturday's boosted series only -- each
    Saturday against the same series on its weekdays."""
    cols = ["et_date", "block", "day_type", "hours", *_SUMS, "hm"]
    if books is not None:
        cols = ["sat"] + cols
    if ser.empty or cyc.empty:
        return pd.DataFrame(columns=cols)
    c = cyc[(cyc["et_date"] >= SINCE) & (cyc["et_date"] <= through_et)].copy()
    c["block"] = block_of(c["et_date"], c["et_hour"])
    s = ser[(ser["et_date"] >= SINCE) & (ser["et_date"] <= through_et)]
    s = s[s["series"].map(group_of) == "long-dated"].merge(c, on=["et_date", "et_hour"], how="inner")
    s = drop_ladder_hm(drop_evening_hm(s))
    s["ct_h"] = s["sum_quoted"] / s["n_cycles"]
    s["rent_usd"] = s["sum_est_usd"] / s["n_cycles"] / 24.0
    hours = c.groupby(["et_date", "block"])["et_hour"].nunique().rename("hours")
    f = None
    if scored is not None and not scored.empty:
        f = scored[(scored["group"] == "long-dated") & (scored["et_date"] >= SINCE) & (scored["et_date"] <= through_et)]
        logged = set(zip(c["et_date"], c["et_hour"]))
        f = f[[k in logged for k in zip(f["et_date"], f["et_hour"])]].copy()
        f["block"] = block_of(f["et_date"], f["et_hour"])

    def agg(sv, fv):
        a = sv.groupby(["et_date", "block"]).agg(ct_h=("ct_h", "sum"), rent_usd=("rent_usd", "sum"),
                                                 q_rows=("q_rows", "sum"), hm_sum=("hm_sum", "sum"))
        a["hm"] = a["hm_sum"] / a["q_rows"].replace(0, np.nan)
        a = a.join(hours)
        if fv is not None and not fv.empty:
            a = a.join(fv.groupby(["et_date", "block"]).agg(fills=("cnt", "sum"), mk_w=("mk_w", "sum"),
                                                            mk_n=("mk_n", "sum"), settled_cts=("settled_cts", "sum"),
                                                            settle_pnl=("settle_pnl", "sum")))
        for col in _SUMS:
            a[col] = a[col].fillna(0.0) if col in a.columns else 0.0
        a = a.reset_index()
        a["day_type"] = a["et_date"].map(day_type)
        return a

    if books is None:
        return agg(s, f)[cols]
    weekdays = sorted(d for d in set(c["et_date"]) if day_type(d) == "Weekday")
    parts = []
    for sat, bk in sorted(books.items()):
        if sat > through_et or not bk.get("series"):
            continue
        dates = [sat] + anchor_weekdays(sat, weekdays)
        keep = set(bk["series"])
        sv = s[s["et_date"].isin(dates) & s["series"].isin(keep)]
        if sv.empty:
            continue
        fv = f[f["et_date"].isin(dates) & f["series"].isin(keep)] if f is not None else None
        a = agg(sv, fv)
        a.insert(0, "sat", sat)
        parts.append(a)
    return pd.concat(parts, ignore_index=True)[cols] if parts else pd.DataFrame(columns=cols)


def block_metrics(r) -> dict:
    """Per-block rates from summed columns (one row or a pooled sum):
    cents per 1,000 resting contract-hours for rent and net, fills per 1,000
    contract-hours, cents per filled contract for the mark-out."""
    ct_h, fills = float(r["ct_h"]), float(r["fills"])
    rent_k = 1000.0 * 100.0 * float(r["rent_usd"]) / ct_h if ct_h > 0 else float("nan")
    fills_k = 1000.0 * fills / ct_h if ct_h > 0 else float("nan")
    mark = float(r["mk_w"]) / float(r["mk_n"]) if float(r["mk_n"]) > 0 else float("nan")
    if fills <= 0:
        net_k = rent_k
    else:
        net_k = rent_k + fills_k * mark          # NaN when no fill has a mark-out yet
    rent_fill = 100.0 * float(r["rent_usd"]) / fills if fills > 0 else float("nan")
    return dict(ct_h=ct_h, fills=fills, rent_k=rent_k, fills_k=fills_k, mark=mark, net_k=net_k, rent_fill=rent_fill)


def _pool(df: pd.DataFrame) -> dict:
    return {c: float(df[c].sum()) for c in _SUMS}


def _saturday_end_utc(sat: str) -> datetime:
    d = datetime.strptime(sat, "%Y-%m-%d") + timedelta(days=1)
    return ET.localize(d).astimezone(timezone.utc)          # pytz: localize, never replace(tzinfo=)


def next_saturday_after(d):
    """The first Saturday strictly after date d (a Saturday maps to the next one)."""
    return d + timedelta(days=((5 - d.weekday()) % 7) or 7)


def _nan_none(v):
    return None if _isnan(v) else round(float(v), 4)


# D1, THE GATE IN DOLLARS (Jack 2026-10-26: "Yes switch", on "switch the
# Saturday tracker's test to dollars"). G1 judged each boosted block's net per
# 1,000 resting contract-hours against its weekdays, and that rate falls
# whenever the size rises even while the dollars rise (the 10/11 multiplier
# study's lesson), so it failed every x2 Saturday on a per-contract rate. D1
# judges what the step itself bought: each Saturday at a level against what
# the level below would have made that day -- the level-below Saturdays'
# Saturday/weekday ratios of modelled rent and of 24h mark-out dollars (each
# Saturday's boosted blocks against the same blocks per weekday of its own
# week), applied to this Saturday's own weekdays (difference in differences,
# the 10/12 dollar comparison). D1 passes when rent + mark-out beat that
# counterfactual. A level with nothing below it in the window (the first
# boosted level) is not judged by D1.
D1_MIN_WEEKDAY_COST = 1.0       # $ of weekday mark-out cost below which the cost ratio falls back to rent's
D1_TOL_USD = 0.5                # a Saturday within this of the level below has not lost (rounding)


def _mo_usd(r) -> float:
    """24h mark-out dollars of a gate_blocks row or pooled sums (signed:
    negative = the fills lost)."""
    n = float(r["mk_n"])
    return float(r["fills"]) * float(r["mk_w"]) / n / 100.0 if n > 0 else 0.0


def _usd(v: float) -> str:
    """Signed dollars, ASCII (the text part goes to a cp1252 console)."""
    return f"{'+' if v >= 0 else '-'}${abs(v):,.0f}"


def saturday_usd(blocks: pd.DataFrame, sat: str):
    """One Saturday's boosted blocks in dollars -- modelled rent and the 24h
    mark-out of its fills -- and the same blocks per weekday of its own week
    (in its unit: the same series): {"rent", "mo", "w_rent", "w_mo", "n_wk"};
    None without a boosted block or two same-week weekdays to stand against."""
    if blocks is None or blocks.empty:
        return None
    u = _unit(blocks, sat)
    sb = u[u["et_date"] == sat]
    bl = [r for _, r in sb.iterrows()
          if (sat, BLOCK_START[r["block"]]) >= GATE_KNOB_LIVE and float(r["ct_h"]) > 0]
    if not bl:
        return None
    d = datetime.strptime(sat, "%Y-%m-%d")
    week = {(d - timedelta(days=k)).strftime("%Y-%m-%d") for k in range(1, 6)}
    wk = u[(u["day_type"] == "Weekday") & u["et_date"].isin(week) & u["block"].isin([r["block"] for r in bl])]
    n = wk["et_date"].nunique()
    if n < 2:
        return None
    return dict(rent=sum(float(r["rent_usd"]) for r in bl), mo=sum(_mo_usd(r) for r in bl),
                w_rent=float(wk["rent_usd"].sum()) / n,
                w_mo=sum(_mo_usd(r) for _, r in wk.iterrows()) / n, n_wk=int(n))


def dollar_checks(blocks: pd.DataFrame, sats: list, ref_sats: list, ref_mult: float, mult: float):
    """D1 for each of `sats` (run at x`mult`) against x`ref_mult`, from
    `ref_sats`' Saturday/weekday ratios. Returns (rows, checks, pooled):
    rows = per Saturday {saturday, mult, ref_mult, rent, mo, cf_rent, cf_mo,
    d_rent, d_mo, d_net, ratio_rent, ratio_mo}; pooled = the summed d_* (None
    when nothing could be judged)."""
    name = f"D1 dollars vs x{ref_mult:g}"
    refs = [u for u in (saturday_usd(blocks, s) for s in ref_sats) if u]
    rows, checks = [], []
    if not refs:
        for s in sats:
            checks.append(dict(saturday=s, check=name, block="boosted", ok=None, value=None, threshold=0.0,
                               detail=f"no x{ref_mult:g} Saturday with its own weekdays to compare against"))
        return rows, checks, None
    rr = sum(u["rent"] for u in refs) / max(sum(u["w_rent"] for u in refs), 1e-9)
    w_cost = sum(u["w_mo"] for u in refs)
    rm = sum(u["mo"] for u in refs) / w_cost if w_cost <= -D1_MIN_WEEKDAY_COST else rr
    pooled = dict(d_rent=0.0, d_mo=0.0, d_net=0.0)
    for s in sats:
        u = saturday_usd(blocks, s)
        if u is None:
            checks.append(dict(saturday=s, check=name, block="boosted", ok=None, value=None, threshold=0.0,
                               detail="no same-week weekdays to compare against"))
            continue
        cf_r, cf_m = rr * u["w_rent"], rm * u["w_mo"]
        d_r, d_m = u["rent"] - cf_r, u["mo"] - cf_m
        d = d_r + d_m
        for k, v in (("d_rent", d_r), ("d_mo", d_m), ("d_net", d)):
            pooled[k] += v
        rows.append(dict(saturday=s, mult=mult, ref_mult=ref_mult, rent=u["rent"], mo=u["mo"],
                         cf_rent=cf_r, cf_mo=cf_m, d_rent=d_r, d_mo=d_m, d_net=d, ratio_rent=rr, ratio_mo=rm,
                         w_rent=u["w_rent"], w_mo=u["w_mo"], n_refs=len(refs)))
        checks.append(dict(saturday=s, check=name, block="boosted", ok=d >= -D1_TOL_USD, value=round(d, 2),
                           threshold=0.0,
                           detail=(f"x{mult:g} made {_usd(d)} against x{ref_mult:g}: rent ${u['rent']:,.0f} vs "
                                   f"${cf_r:,.0f}, mark-out {_usd(u['mo'])} vs {_usd(cf_m)} (the x{ref_mult:g} "
                                   f"Saturdays ran {rr:.2f}x / {rm:.2f}x their weekdays)")))
    return rows, checks, (pooled if rows else None)


def _md(d: str) -> str:
    """'2026-11-07' -> '11/07'."""
    return f"{d[5:7]}/{d[8:10]}"


def evaluate_gate(blocks: pd.DataFrame, now_utc: datetime, through_et: str, base_mult: float,
                  levels: dict = None, books: dict = None, only=None) -> dict:
    """Score every boosted Saturday in `blocks` (gate_blocks output: one unit
    per Saturday with a `sat` column, or one shared book). Returns
    {"status": PASS|FAIL|PENDING, "reason", "saturdays" (judged), "rows",
    "checks", "dollars", "unmeasured", "levels"}: rows = one per (Saturday,
    boosted block) with the Saturday and anchor rates (shown, no longer
    judged: G1 became D1 on 2026-10-26); dollars = D1's per-Saturday rows;
    checks = one per test with ok True/False (None = not judged);
    unmeasured = [{saturday, level, why}] for the Saturdays that could not be
    judged (a book too thin, or a level off its configuration).

    A Saturday's level is `levels`[sat], else configured_sat_level(sat,
    base_mult) -- never its measured hour_mult, which only checks it: a
    Saturday whose day block reads more than LEVEL_TOL off its level is
    unmeasured ("ran at x1.7, configured x2"). `only`: judge these Saturdays
    alone (the step-up watch's level)."""
    out = {"status": "PENDING", "reason": "", "saturdays": [], "rows": [], "checks": [], "dollars": [],
           "unmeasured": [], "levels": {}}
    lv = dict(levels or {})

    def level(s):
        if s not in lv:
            lv[s] = configured_sat_level(s, base_mult)
        return float(lv[s])

    def unmeasured(s, why):
        out["unmeasured"].append(dict(saturday=s, level=level(s), why=why))
        out["levels"][s] = level(s)

    for s, bk in sorted((books or {}).items()):
        if s <= through_et and (only is None or s in only) and level(s) > 1.0 and not bk.get("measurable", True):
            unmeasured(s, bk.get("why") or "not measured")
    skip = {u["saturday"] for u in out["unmeasured"]}
    if blocks is None or blocks.empty:
        sats = []
    elif "sat" in blocks.columns:
        sats = sorted(set(blocks["sat"]))
    else:
        sats = sorted(d for d in set(blocks["et_date"]) if day_type(d) == "Saturday")
    for s in sorted(books or {}):                  # a Saturday no series carried: no unit at all
        if (s not in sats and s not in skip and s <= through_et and (only is None or s in only)
                and level(s) > 1.0):
            unmeasured(s, "nothing quoted in its boosted hours")
    pooled = {c: 0.0 for c in _SUMS}
    immature = []
    for sat in sats:
        if sat > through_et or sat in skip or (only is not None and sat not in only) or level(sat) <= 1.0:
            continue
        L = level(sat)
        u = _unit(blocks, sat)
        weekdays = u[u["day_type"] == "Weekday"]
        sb = u[u["et_date"] == sat].set_index("block")
        day_hm = float(sb.loc["day", "hm"]) if "day" in sb.index else float("nan")
        if not _isnan(day_hm) and abs(day_hm - L) > LEVEL_TOL:
            unmeasured(sat, f"ran at x{_x(day_hm)}, configured x{L:g}")
            continue
        boosted = [b for b in BLOCKS if b in sb.index and (sat, BLOCK_START[b]) >= GATE_KNOB_LIVE
                   and sb.loc[b, "ct_h"] > 0]
        if not boosted:
            unmeasured(sat, "nothing quoted in its boosted hours")
            continue
        out["saturdays"].append(sat)
        out["levels"][sat] = L
        if now_utc < _saturday_end_utc(sat) + timedelta(hours=24):
            immature.append(sat)
        d = datetime.strptime(sat, "%Y-%m-%d")
        week = {(d - timedelta(days=k)).strftime("%Y-%m-%d") for k in range(1, 6)}
        own = sorted(set(weekdays["et_date"]) & week)
        anchor_dates, anchor_kind = (own, "same week") if len(own) >= 2 else (sorted(set(weekdays["et_date"])), "all weekdays")
        anchor = weekdays[weekdays["et_date"].isin(anchor_dates)]
        sat_sum = {c: 0.0 for c in _SUMS}
        anc_sum = {c: 0.0 for c in _SUMS}
        for b in boosted:
            sm = block_metrics(sb.loc[b])
            ab = anchor[anchor["block"] == b]
            am = block_metrics(_pool(ab)) if not ab.empty else block_metrics({c: 0.0 for c in _SUMS})
            out["rows"].append(dict(saturday=sat, block=b, hours=int(sb.loc[b, "hours"]), anchor=anchor_kind,
                                    anchor_dates=anchor_dates, sat=sm, wk=am))
            for c in _SUMS:
                sat_sum[c] += float(sb.loc[b, c])
                anc_sum[c] += float(ab[c].sum()) if not ab.empty else 0.0
                pooled[c] += float(sb.loc[b, c])
        st, an = block_metrics(sat_sum), block_metrics(anc_sum)
        out["rows"][-1]["sat_all"], out["rows"][-1]["wk_all"] = st, an
        ok = (not _isnan(st["net_k"])) and st["net_k"] > 0
        out["checks"].append(dict(saturday=sat, check="G2 net positive", block="boosted", ok=ok,
                                  value=_nan_none(st["net_k"]), threshold=0.0,
                                  detail=f"boosted hours net {_g(st['net_k'], '{:.1f}')} c per 1k resting ct-h"))
        if st["fills"] <= 0:
            ok, detail = True, "no fills in the boosted hours"
        elif _isnan(st["mark"]) or _isnan(an["mark"]):
            ok, detail = False, "mark-out missing"
        else:
            ok = st["mark"] >= an["mark"] - GATE_MARKOUT_TOL_C
            detail = f"mark-out {st['mark']:+.2f}c/fill vs weekdays {an['mark']:+.2f}c (tolerance {GATE_MARKOUT_TOL_C:g}c)"
        out["checks"].append(dict(saturday=sat, check="G3 mark-out", block="boosted", ok=ok,
                                  value=_nan_none(st["mark"]),
                                  threshold=_nan_none(an["mark"] - GATE_MARKOUT_TOL_C if not _isnan(an["mark"]) else float("nan")),
                                  detail=detail))
    um_note = "; ".join(f"{_md(u['saturday'])} {u['why']}" for u in out["unmeasured"])
    if not out["saturdays"]:
        out["reason"] = (f"no Saturday could be measured ({um_note})" if um_note
                         else "no boosted Saturday in the window yet")
        return out
    pm = block_metrics(pooled)
    loss_fill = -100.0 * pooled["settle_pnl"] / pooled["settled_cts"] if pooled["settled_cts"] > 0 else float("nan")
    if pooled["settled_cts"] < GATE_MIN_SETTLED_CTS:
        ok, detail = None, (f"{pooled['settled_cts']:,.0f} settled contracts < {GATE_MIN_SETTLED_CTS:,.0f}; not judged")
        net_fill = float("nan")
    else:
        net_fill = pm["rent_fill"] - loss_fill
        ok = net_fill >= 0
        detail = (f"rent {pm['rent_fill']:.2f}c/fill - settlement loss {loss_fill:.2f}c per settled fill = "
                  f"{net_fill:+.2f}c ({pooled['settled_cts']:,.0f} of {pooled['fills']:,.0f} contracts settled)")
    out["checks"].append(dict(saturday="pooled", check="G4 settled", block="boosted", ok=ok,
                              value=_nan_none(net_fill), threshold=0.0, detail=detail))
    # D1: every CONFIGURED level against the one below it in the window
    run = sorted({level(s) for s in out["saturdays"]})
    for i, L in enumerate(run[1:], start=1):
        ref = [s for s in out["saturdays"] if level(s) == run[i - 1]]
        rows, checks, _p = dollar_checks(blocks, [s for s in out["saturdays"] if level(s) == L],
                                         ref, run[i - 1], L)
        out["dollars"] += rows
        out["checks"] += checks
    um_tail = f"; not measured: {um_note}" if um_note else ""
    if immature:
        for c in out["checks"]:                     # an immature Saturday is not judged yet
            if c["saturday"] in immature or c["saturday"] == "pooled":
                c["ok"] = None
                c["detail"] += " - pending (mark-outs incomplete)"
        out["reason"] = f"{', '.join(immature)} not yet a full day + 24h old (mark-outs incomplete){um_tail}"
        return out
    failed = [c for c in out["checks"] if c["ok"] is False]
    out["status"] = "FAIL" if failed else "PASS"
    out["reason"] = ("; ".join(f"{c['saturday']} {c['check']} ({c['detail']})" for c in failed)
                     if failed else f"no sign of edge degradation on any of the {len(out['saturdays'])} "
                                    f"Saturdays judged") + um_tail
    return out


def gate_family(series: str) -> str:
    """Family key for the gate's who-drove-it table: every sports ladder /
    escalator series is one family, every earnings-call book is one."""
    if re.search(r"LADDER|ESCALATOR", series):
        return "sports ladders/escalators"
    if series.startswith("KXEARNINGSMENTION"):
        return "earnings mention"
    return series


def gate_family_table(ser: pd.DataFrame, cyc: pd.DataFrame, scored: pd.DataFrame, gate: dict, top: int = 8,
                      books: dict = None, sat: str = None, by: str = "net") -> list:
    """For Saturday `sat` (default the newest judged): its boosted blocks by
    family against the same blocks per anchor weekday, over its boosted
    series when `books` names them, in dollars -- modelled rent, 24h
    mark-out, net -- plus the per-1k rates. The `top` families that moved its
    net most against a weekday (by="net", either way) or whose Saturday
    fills marked out worst (by="mo"). Informational -- the checks judge the
    whole boosted book; this says who moved it."""
    rows = [r for r in gate.get("rows", [])]
    if not rows or ser.empty or cyc.empty:
        return []
    sat = sat or rows[-1]["saturday"]
    mine = [r for r in rows if r["saturday"] == sat]
    if not mine:
        return []
    blocks = {r["block"] for r in mine}
    anchor_dates = mine[-1]["anchor_dates"]
    keep = set((books or {}).get(sat, {}).get("series") or ()) or None

    def agg(dates):
        # each day's hours by that day's own window (an "all weekdays"
        # anchor can straddle the 10/5 switch)
        c = cyc[cyc["et_date"].isin(dates)]
        c = c[np.array([b in blocks for b in block_of(c["et_date"], c["et_hour"])], dtype=bool)]
        s = ser[ser["et_date"].isin(dates)]
        if keep is not None:
            s = s[s["series"].isin(keep)]
        s = s[s["series"].map(group_of) == "long-dated"].merge(c, on=["et_date", "et_hour"], how="inner")
        s = s.assign(ct_h=s["sum_quoted"] / s["n_cycles"], rent_usd=s["sum_est_usd"] / s["n_cycles"] / 24.0,
                     fam=s["series"].map(gate_family))
        a = s.groupby("fam")[["ct_h", "rent_usd"]].sum()
        if scored is not None and not scored.empty:
            logged = set(zip(c["et_date"], c["et_hour"]))
            f = scored[(scored["group"] == "long-dated") & scored["et_date"].isin(dates)]
            if keep is not None:
                f = f[f["series"].isin(keep)]
            f = f[[k in logged for k in zip(f["et_date"], f["et_hour"])]]
            fa = f.assign(fam=f["series"].map(gate_family)).groupby("fam").agg(
                fills=("cnt", "sum"), mk_w=("mk_w", "sum"), mk_n=("mk_n", "sum"),
                settled_cts=("settled_cts", "sum"), settle_pnl=("settle_pnl", "sum"))
            a = a.join(fa, how="left")
        for col in _SUMS:
            a[col] = a[col].fillna(0.0) if col in a.columns else 0.0
        return a

    sa, wa = agg([sat]), agg(anchor_dates)
    tot = float(sa["ct_h"].sum()) or 1.0
    n = max(len(anchor_dates), 1)
    out = []
    for fam in sa.index:
        rent, mo = float(sa.loc[fam, "rent_usd"]), _mo_usd(sa.loc[fam])
        w_rent, w_mo = ((float(wa.loc[fam, "rent_usd"]) / n, _mo_usd(wa.loc[fam]) / n) if fam in wa.index
                        else (0.0, 0.0))
        out.append(dict(saturday=sat, fam=fam, share=100.0 * float(sa.loc[fam, "ct_h"]) / tot,
                        sat=block_metrics(sa.loc[fam]), wk=block_metrics(wa.loc[fam]) if fam in wa.index else None,
                        rent=rent, mo=mo, net=rent + mo, w_rent=w_rent, w_mo=w_mo, w_net=w_rent + w_mo,
                        diff=(rent + mo) - (w_rent + w_mo)))
    out.sort(key=(lambda r: r["mo"]) if by == "mo" else (lambda r: -abs(r["diff"])))
    return out[:top]


def write_gate_verdict(gate: dict, now_utc: datetime, through_et: str, base_mult: float, gated_mult: float,
                       path: str, overwrite: bool = False) -> bool:
    """Write the verdict the bot reads (atomically). Only a PASS/FAIL is ever
    written, and an existing file only with overwrite=True (--gate-rewrite):
    the scheduled run decides ONCE."""
    if gate.get("status") not in ("PASS", "FAIL"):
        return False
    if os.path.exists(path) and not overwrite:
        return False
    payload = {
        "verdict": gate["status"],
        "mult": float(gated_mult),
        "base_mult": float(base_mult),
        "effective_from": next_saturday_after(now_utc.astimezone(ET).date()).isoformat(),
        "written_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "through_et": through_et,
        "rule": GATE_RULE,
        "saturdays": gate["saturdays"],
        "reason": gate["reason"],
        "checks": gate["checks"],
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=1)
    os.replace(tmp, path)
    return True


# ---------------------------------------------------------------------------
# STEP-UP WATCH (Jack 2026-09-28, the day the 2x gate PASSed for Sat 10/3:
# "keep an eye on if i should increase it even further, after a few saturdays
# at 2x"). REPORT ONLY -- nothing here moves the bot's multiplier. While the
# gated step-up is in force, every run scores the Saturdays that actually ran
# at it (the Saturdays whose CONFIGURED level is the step-up,
# configured_sat_level; each judged on its boosted book, gate_blocks' units)
# with the gate's own G2-G4 against their own weeks' weekdays (the same
# series), and D1 in dollars against the level below (dollar_checks:
# what the step-up Saturdays made over what the x1.5 Saturdays' ratios to
# their weekdays say x1.5 would have -- a MODELLED counterfactual; it
# replaced, 2026-10-26, a DILUTION test of rent per resting contract-hour,
# which falls whenever size rises).
# THE VERDICT IS JACK'S 12/01 RULE (2026-12-07: "why is this recommending
# lower it when Saturday has been performing well", of "IMM Saturday x2
# tracker - through 2026-12-06 - x2 DEGRADED: consider x1.5"). It used to
# say DEGRADED on ANY failed check of ANY step-up Saturday since the step:
# once a Saturday failed, every later email said "consider x1.5" for good,
# and 7 of the 8 failing Saturdays that day had failed only D1 -- the
# modelled x1.5 counterfactual, built from the two September x1.5
# Saturdays' ratios (rent 1.84x, fills costing 0.45x their weekdays'), which
# a x2 Saturday earning anything under 1.84x its weekdays' rent fails. The
# measured book said the opposite: +$900 a Saturday against +$329 a weekday
# on the same series. Jack's rule ("Yes", 2026-12-01, to hold x2 through
# 12/05 and 12/12): a Saturday PASSES when its boosted book beat the same
# series on its weekdays (rent + 24h mark-out, measured) AND its fills cost
# within 2c of the weekdays' (G3). The NEWEST TWO judged Saturdays at the
# level decide: both pass -> RAISE (the next rung, back down after any
# Saturday whose fills cost over 2c more than its weekdays'); both fail ->
# DEGRADED (consider the level below back); else HOLD. D1, G2 and G4 are
# still computed and shown -- modelled or context -- and no longer judged.
# Verdicts: OFF (no step-up in force), WATCHING (fewer than
# STEP_MIN_SATURDAYS judged step-up Saturdays), PENDING (the newest not yet
# a day + 24h old), DEGRADED (the newest two both failed), UNMEASURED (the
# newest step-up Saturdays could not be judged -- a boosted book too thin,
# or a level off its configuration -- so no RAISE / HOLD rests on older
# Saturdays alone), HOLD (one of the newest two failed), RAISE (both
# passed: the next rung, +STEP_NEXT_DELTA, is worth trying). The Saturday
# mult stacks on the quiet hours (0-8 ET x3 since 10/05: x6 at x2, x7.5 at
# x2.5, x9 at x3); TOTAL_SIZE_MULT_CAP trims only the deep-reference boost,
# never that.
# ---------------------------------------------------------------------------

STEP_DECIDING = 2           # the newest judged Saturdays at the level that decide
VERDICT_RULE_FROM = "2026-12-08"   # emails sent before it said the old rule's verdict
STEP_RULE_TEXT = ("Jack's rule (12/01): a Saturday passes when its boosted book beat the same series on its "
                  "weekdays (rent + 24h mark-out, measured) and its fills cost within 2c of theirs (G3). The newest "
                  "two judged Saturdays decide: both pass = RAISE (back down after any Saturday whose fills cost "
                  "over 2c more than its weekdays'); both fail = DEGRADED, consider the level below; else HOLD. "
                  "RAISE needs 3+ judged Saturdays at the level. D1 (modelled), G2 and G4 are shown, not judged.")
STEP_MIN_SATURDAYS = 3
STEP_NEXT_DELTA = 0.5
STEP_RULE = ('Jack 2026-09-28: "keep an eye on if i should increase it even further, '
             'after a few saturdays at 2x"')


def _span(sats) -> str:
    """['2026-10-03', ..., '2026-10-31'] -> '10/03-10/31'; one -> '10/03'."""
    sats = sorted(sats)
    if not sats:
        return "none"
    return _md(sats[0]) if len(sats) == 1 else f"{_md(sats[0])}-{_md(sats[-1])}"


def evaluate_stepup(blocks: pd.DataFrame, now_utc: datetime, through_et: str, base_mult: float,
                    cur_mult: float, levels: dict = None, books: dict = None) -> dict:
    """The step-up watch over gate_blocks-shaped rows: {"status", "reason",
    "base_mult" (the ungated Saturday knob), "cur_mult" (the step-up in
    force), "prev_mult" (the level it is compared with: the highest
    configured level below it that ran), "next_mult", "at_level" (every
    Saturday configured at cur), "saturdays" (judged at cur), "mature",
    "prev_saturdays", "unmeasured" (at cur: [{saturday, level, why}]),
    "rows", "checks", "dollars" (D1's per-Saturday rows), "d_net" / "d_rent"
    / "d_mo" (pooled over them, None when not judged)}. Levels are the
    configured ones (`levels`, else configured_sat_level), never a measured
    hour_mult."""
    out = dict(status="OFF", reason="", base_mult=base_mult, cur_mult=cur_mult, prev_mult=base_mult,
               next_mult=round(cur_mult + STEP_NEXT_DELTA, 2) if cur_mult else 0.0,
               saturdays=[], mature=[], prev_saturdays=[], at_level=[], unmeasured=[], rows=[], checks=[],
               measured=[], deciding=[],
               dollars=[], d_net=None, d_rent=None, d_mo=None)
    if not cur_mult or cur_mult <= base_mult:
        out["reason"] = "no step-up in force"
        return out
    sats = set(books or {})
    if blocks is not None and not blocks.empty:
        sats |= (set(blocks["sat"]) if "sat" in blocks.columns
                 else {d for d in set(blocks["et_date"]) if day_type(d) == "Saturday"})
    lv = {s: round(float((levels or {}).get(s) or configured_sat_level(s, base_mult)), 2)
          for s in sats if s <= through_et}
    cur_lv = round(float(cur_mult), 2)
    lower = sorted({v for v in lv.values() if 1.0 < v < cur_lv})
    prev_lv = lower[-1] if lower else round(float(base_mult), 2)
    out["prev_mult"] = prev_lv
    cur_sats = sorted(s for s, v in lv.items() if v == cur_lv)
    prev_sats = sorted(s for s, v in lv.items() if v == prev_lv)
    out["at_level"] = cur_sats
    none = dict(status="PENDING", reason="", saturdays=[], rows=[], checks=[], unmeasured=[])
    g = evaluate_gate(blocks, now_utc, through_et, base_mult, lv, books, only=set(cur_sats)) if cur_sats else none
    gp = (evaluate_gate(blocks, now_utc, through_et, base_mult, lv, books, only=set(prev_sats))
          if prev_sats else none)
    out.update(saturdays=list(g["saturdays"]), rows=g["rows"], checks=list(g["checks"]),
               prev_saturdays=list(gp["saturdays"]), unmeasured=list(g["unmeasured"]))
    out["mature"] = [s for s in g["saturdays"] if now_utc >= _saturday_end_utc(s) + timedelta(hours=24)]
    # D1, the step in dollars (2026-10-26; it replaced the per-contract
    # dilution test): each Saturday at the step-up against what the level
    # below would have made that day
    d_rows, d_checks, pooled = dollar_checks(blocks, out["saturdays"], out["prev_saturdays"], prev_lv, cur_lv)
    for c in d_checks:                              # an immature Saturday is not judged yet
        if c["saturday"] not in out["mature"]:
            c["ok"] = None
            c["detail"] += " - pending (mark-outs incomplete)"
    out["checks"] += d_checks
    out["dollars"] = d_rows
    out["d_net"] = _nan_none(pooled["d_net"]) if pooled else None
    out["d_rent"] = _nan_none(pooled["d_rent"]) if pooled else None
    out["d_mo"] = _nan_none(pooled["d_mo"]) if pooled else None
    # D1's sensitivity to its mark-out reference: the same rows with the
    # level below's fills costing what their weekdays' did (ratio 1), shown
    # beside the verdict, never judged
    out["d_net_mo1"] = (_nan_none(sum(r["d_rent"] + r["mo"] - r["w_mo"] for r in d_rows)) if d_rows else None)
    x, xp, xn = f"x{cur_mult:g}", f"x{prev_lv:g}", f"x{out['next_mult']:g}"
    n, need = len(out["mature"]), STEP_MIN_SATURDAYS
    # Jack's 12/01 rule, each mature judged Saturday: its boosted book beat its
    # weekdays (measured) and its fills cost within 2c of theirs (G3)
    out["measured"] = measured = []
    for s in out["mature"]:
        u = saturday_usd(blocks, s)
        if u is None:
            continue
        g3 = [c for c in out["checks"] if c["saturday"] == s and c["check"].startswith("G3")]
        bad3 = [c for c in g3 if c["ok"] is False]
        net, w_net = u["rent"] + u["mo"], u["w_rent"] + u["w_mo"]
        measured.append(dict(saturday=s, net=net, w_net=w_net, beat=net > w_net, g3_ok=not bad3,
                             g3=(bad3[0]["detail"] if bad3 else (g3[0]["detail"] if g3 else "")),
                             ok=net > w_net and not bad3))
    deciding = measured[-STEP_DECIDING:]
    out["deciding"] = [m["saturday"] for m in deciding]
    um = {u["saturday"]: u["why"] for u in out["unmeasured"]}
    trailing = []                                   # the newest Saturdays at cur that could not be judged
    for s in reversed(cur_sats):
        if s not in um:
            break
        trailing.insert(0, s)
    two = "; ".join(measured_words(m) for m in deciding)
    if not cur_sats:
        out["status"], out["reason"] = "WATCHING", f"no Saturday at {x} yet"
    elif len(deciding) == STEP_DECIDING and not any(m["ok"] for m in deciding):
        out["status"] = "DEGRADED"
        out["reason"] = f"the newest two Saturdays at {x} both fell short ({two}) -- consider {xp} back"
    elif trailing:
        before = (f"the {n} judged before ({_span(out['mature'])}) made {_usd(out['d_net'])} together "
                  f"against {xp} (modelled)" if n and out["d_net"] is not None else
                  f"{n} judged before ({_span(out['mature'])})" if n else "none judged before")
        out["status"], out["since"] = "UNMEASURED", trailing[0]
        out["reason"] = (f"{len(trailing)} Saturday{'s' if len(trailing) != 1 else ''} at {x} not measured "
                         f"since {_md(trailing[0])} (" + "; ".join(f"{_md(s)}: {um[s]}" for s in trailing)
                         + f"); {before}")
    elif not g["saturdays"]:
        out["status"], out["reason"] = "WATCHING", f"no Saturday at {x} measured yet"
    elif n < need:
        out["status"] = "WATCHING"
        out["reason"] = (f"{n} of {need} Saturdays at {x} judged"
                         + (f" ({two})" if two else "")
                         + (f"; {g['reason']}" if g["status"] == "PENDING" and g.get("reason") else ""))
    elif g["status"] == "PENDING":
        out["status"], out["reason"] = "PENDING", g["reason"]
    elif len(deciding) < STEP_DECIDING:
        out["status"] = "HOLD"
        out["reason"] = f"fewer than {STEP_DECIDING} Saturdays at {x} measured on the boosted book: hold {x}"
    elif all(m["ok"] for m in deciding):
        out["status"] = "RAISE"
        out["reason"] = (f"the newest two Saturdays at {x} both beat their weekdays with fills within 2c of theirs "
                         f"({two}): {xn} is worth trying, back to {x} after any Saturday whose fills cost over 2c "
                         f"more than its weekdays'")
    else:
        out["status"] = "HOLD"
        out["reason"] = f"of the newest two Saturdays at {x}, one passed and one fell short ({two}): hold {x}"
    if um and not trailing:
        out["reason"] += "; not measured: " + "; ".join(f"{_md(s)} {w}" for s, w in sorted(um.items()))
    return out


def measured_words(m: dict) -> str:
    """One deciding Saturday under Jack's 12/01 rule, ASCII: '12/05 passed
    (+$1,079 against +$456 a weekday)', '11/28 fell short: fills cost over 2c
    more (G3: mark-out -3.63c/fill vs weekdays -0.70c (tolerance 2c))'."""
    nets = f"{_usd(m['net'])} against {_usd(m['w_net'])} a weekday"
    if m["ok"]:
        return f"{_md(m['saturday'])} passed ({nets})"
    why = []
    if not m["beat"]:
        why.append(f"made {nets}")
    if not m["g3_ok"]:
        why.append(f"fills cost over 2c more than its weekdays' (G3: {m['g3']})")
    return f"{_md(m['saturday'])} fell short: " + ", ".join(why) + ("" if not m["beat"] else f" ({nets})")


def stepup_how(st: dict) -> str:
    """How to act on the verdict (ASCII)."""
    if st["status"] == "RAISE":
        return (f"to raise: IMM_SAT_SIZE_MULT_GATED={st['next_mult']:g} in run_incentive_mm.ps1 ($ProbeEnv) and "
                f"\"mult\": {st['next_mult']:g} in sat_mult_gate.json, then restart_imm.ps1 -Task (or ask Claude)")
    if st["status"] == "DEGRADED":
        if st["prev_mult"] <= st["base_mult"]:
            return (f"to go back to x{st['prev_mult']:g}: \"verdict\": \"FAIL\" in sat_mult_gate.json (the bot "
                    f"re-reads it on its next refresh; deleting the file re-arms the gate instead)")
        return (f"to go back to x{st['prev_mult']:g}: \"mult\": {st['prev_mult']:g} in sat_mult_gate.json (the bot "
                f"re-reads it on its next refresh)")
    return ""


def _g(v, f: str = "{:7.1f}") -> str:
    """Gate text number: '-' for a missing value (the report's convention)."""
    return "-".rjust(len(f.format(0.0))) if _isnan(v) else f.format(v)


def gate_text(gate: dict, written: bool) -> list:
    """ASCII lines for the text part (cp1252 console, see _hours_summary)."""
    lines = ["", f"== 2x gate ({GATE_RULE}) =="]
    lines.append(f"status: {gate['status']}" + (" - verdict WRITTEN this run" if written else "")
                 + (f" - {gate['reason']}" if gate.get("reason") else ""))
    for r in gate.get("rows", []):
        s, w = r["sat"], r["wk"]
        lines.append(f"  {r['saturday']} {block_label(r['block'], r['saturday']):8} ({r['hours']}h)  "
                     f"Sat net {_g(s['net_k'])} rent {_g(s['rent_k'], '{:6.1f}')} fills/1k {_g(s['fills_k'], '{:5.2f}')} "
                     f"mark {_g(s['mark'], '{:+6.2f}')}  |  weekdays net {_g(w['net_k'])} rent {_g(w['rent_k'], '{:6.1f}')} "
                     f"fills/1k {_g(w['fills_k'], '{:5.2f}')} mark {_g(w['mark'], '{:+6.2f}')}  [{r['anchor']}]")
    lines += dollars_text(gate.get("dollars") or [])
    for c in gate.get("checks", []):
        mark = "ok  " if c["ok"] is True else ("FAIL" if c["ok"] is False else "n/a ")
        lines.append(f"  [{mark}] {c['saturday']} {c['check']}: {c['detail']}")
    lines.append("  (net = modelled rent - mark-out cost, cents per 1,000 resting contract-hours, shown for context "
                 "and no longer judged -- D1 judges dollars; mark = 24h mid, else settlement, else the last logged "
                 "mid inside 24h, cents per filled contract)")
    fams = gate.get("families") or []
    if fams:
        lines.append(f"  who moved it, {fams[0]['saturday']} boosted hours by family, dollars (Sat | a weekday, "
                     f"same series and hours), the biggest Saturday-minus-weekday first:")
        for r in fams:
            lines.append(f"    {r['fam'][:26]:26} {r['share']:5.1f}% of ct-h  Sat rent ${r['rent']:,.0f} mark-out "
                         f"{_usd(r['mo'])} net {_usd(r['net'])}  |  weekday rent ${r['w_rent']:,.0f} mark-out "
                         f"{_usd(r['w_mo'])} net {_usd(r['w_net'])}  |  {_usd(r['diff'])}")
    return lines


def d1_sensitivity(st: dict) -> str:
    """ASCII: how much D1 rests on its mark-out reference -- the level below's
    Saturday fills against their weekdays', from a handful of Saturdays."""
    rows = (st or {}).get("dollars") or []
    if not rows or st.get("d_net") is None or st.get("d_net_mo1") is None:
        return ""
    r0 = rows[0]
    xp = f"x{r0['ref_mult']:g}"
    return (f"D1 rests on its reference: on the {r0['n_refs']} {xp} Saturdays with weekdays to compare, the fills cost "
            f"{r0['ratio_mo']:.2f}x their weekdays' and the rent ran {r0['ratio_rent']:.2f}x. With the {xp} fills "
            f"costing what their weekdays' did (1x), the same {len(rows)} Saturdays made {_usd(st['d_net_mo1'])} against "
            f"{xp} instead of {_usd(st['d_net'])}.")


def drivers_lines(drivers: dict) -> list:
    """ASCII: the worst families by Saturday mark-out on each failing Saturday."""
    return [f"  {_md(s)}: " + "; ".join(f"{r['fam']} {_usd(r['mo'])} (a weekday {_usd(r['w_mo'])})" for r in rows)
            for s, rows in sorted((drivers or {}).items()) if rows]


def dollars_text(rows: list, total=None) -> list:
    """ASCII lines for D1's per-Saturday dollars (cp1252 console)."""
    if not rows:
        return []
    out = ["  in dollars (D1: each Saturday against what the level below would have made that day):"]
    for r in rows:
        out.append(f"    {r['saturday']} x{r['mult']:g} vs x{r['ref_mult']:g}: rent ${r['rent']:,.0f} vs "
                   f"${r['cf_rent']:,.0f} ({_usd(r['d_rent'])}), mark-out {_usd(r['mo'])} vs {_usd(r['cf_mo'])} "
                   f"({_usd(r['d_mo'])}) = {_usd(r['d_net'])}")
    if total is not None:
        out.append(f"    together {_usd(total)}")
    return out


def stepup_text(st: dict) -> list:
    """ASCII lines for the step-up watch (cp1252 console)."""
    if not st or st.get("status") == "OFF":
        return []
    lines = ["", f"== step-up watch: x{st['cur_mult']:g} -> x{st['next_mult']:g}? ({STEP_RULE}) =="]
    lines.append(f"status: {st['status']}" + (f" - {st['reason']}" if st.get("reason") else ""))
    lines.append(f"  Saturdays at x{st['cur_mult']:g}: {', '.join(st['saturdays']) or 'none yet'}"
                 f"  |  at x{st['prev_mult']:g} (the comparison): {', '.join(st['prev_saturdays']) or 'none'}")
    lines += dollars_text(st.get("dollars") or [], st.get("d_net"))
    for r in st.get("rows", []):
        s, w = r["sat"], r["wk"]
        lines.append(f"  {r['saturday']} {block_label(r['block'], r['saturday']):8} ({r['hours']}h)  "
                     f"Sat net {_g(s['net_k'])} rent {_g(s['rent_k'], '{:6.1f}')} mark {_g(s['mark'], '{:+6.2f}')}  |  "
                     f"weekdays net {_g(w['net_k'])} rent {_g(w['rent_k'], '{:6.1f}')} mark {_g(w['mark'], '{:+6.2f}')}"
                     f"  [{r['anchor']}]")
    for c in st.get("checks", []):
        mark = "ok  " if c["ok"] is True else ("FAIL" if c["ok"] is False else "n/a ")
        lines.append(f"  [{mark}] {c['saturday']} {c['check']}: {c['detail']}")
    how = stepup_how(st)
    if how:
        lines.append(f"  {how}")
    return lines


# ---------------------------------------------------------------------------
# rendering. One set of derived frames (_tables) feeds two renderers: the plain
# text that goes to the console, the task log and the email's text part, and
# the HTML email body. Jack 2026-09-21: "This email is hard to read, make it
# more legible, clear, add tables instead of just raw text" -- real tables
# since. Jack 2026-11-30 ("help make ... email clearer and easier to read, and
# tell me the takeaway", "Restyle + fix it"): laid out like the IMM's newer
# morning emails (send_cheap_report, send_mlb_nights_report,
# send_join_wait_report, send_comp_lead_monitor) -- the verdict first, one
# dollar table for the boosted book, the step-up watch, what the measurement
# cannot see, and only then the detail tables under "Details". The text part
# keeps the same order.
# ---------------------------------------------------------------------------

FMT = {"days": "{:.0f}", "resting": "{:,.0f}", "rent$/d": "{:,.1f}", "fills/d": "{:,.0f}", "turnover": "{:.2f}",
       "rent/fill": "{:.2f}", "mo24": "{:.2f}", "settled%": "{:.0f}", "loss/fill": "{:.2f}", "net/fill": "{:.2f}",
       "net/ct-day": "{:.2f}", "mult": "{:.2f}"}
METRICS = ("resting", "rent$/d", "fills/d", "turnover", "rent/fill", "mo24", "settled%", "loss/fill",
           "net/fill", "net/ct-day", "mult")
# the baseline was measured without mark-out / settled share / hour_mult
BASELINE_METRICS = ("resting", "rent$/d", "fills/d", "turnover", "rent/fill", "loss/fill", "net/fill", "net/ct-day")
LABELS = {"days": "Days", "resting": "Resting cts", "rent$/d": "Rent $/day", "fills/d": "Fills/day",
          "turnover": "Turnover", "rent/fill": "Rent/fill ¢", "mo24": "Mark-out 24h ¢",
          "settled%": "Settled %", "loss/fill": "Loss/fill ¢", "net/fill": "Net/fill ¢",
          "net/ct-day": "Net/ct-day ¢", "mult": "Mult"}
GOOD_POS = frozenset(("mo24", "net/fill", "net/ct-day"))   # bigger is better
BAD_POS = frozenset(("loss/fill",))                          # bigger is worse
# In a DELTA row the rent columns carry a sign too: more rent per fill than the
# baseline is the whole point of the multiplier. Level rows leave them plain
# (rent is always positive there, so colouring it would be noise).
DELTA_GOOD_POS = GOOD_POS | frozenset(("rent$/d", "rent/fill"))
DAY_TYPES = ("Saturday", "Weekday", "Sunday")
BASELINE_LABEL = "baseline Aug 8 – Sep 11"

# the palette and type of the newer IMM emails (send_join_wait_report.py)
INK, MUTED, LINE, GOOD, BAD, AMBER, BAND = ("#1f2328", "#59636e", "#d1d9e0", "#1a7f37", "#cf222e",
                                            "#9a6700", "#f6f8fa")
S_TD = f"padding:5px 8px;border-top:1px solid {LINE};font-size:13px;vertical-align:top"
S_TH = (f"padding:5px 8px;border-bottom:2px solid {LINE};font-size:12px;color:{MUTED};font-weight:600;"
        f"text-align:left")
S_SMALL = f"color:{MUTED};font-size:11px"
S_P = "margin:0 0 10px 0;font-size:13px"
S_H3 = "margin:14px 0 4px 0;font-size:15px"
S_H4 = "margin:12px 0 2px 0;font-size:13px"
S_NOTE = f"margin:0 0 10px 0;color:{MUTED};font-size:12px"
S_UL = "margin:4px 0 12px 0;padding-left:20px;font-size:13px"
STATUS_COLOR = {"PASS": GOOD, "RAISE": GOOD, "HOLD": INK, "WATCHING": AMBER, "PENDING": AMBER,
                "UNMEASURED": AMBER, "DEGRADED": BAD, "FAIL": BAD, "ERROR": BAD}
# The Details tables (numbers right-aligned). Padding, size, alignment and
# no-wrap are set once on the table and the hairline once on the row, so a
# plain cell is a bare <td>: the per-cell style strings made the email ~480 KB
# and Gmail clips at ~102 KB (coordinator 2026-11-30: "Get the HTML body
# under 100 KB"). HTML_DAYS / HTML_DETAIL_SATURDAYS / HTML_FAMILIES bound the
# HTML's detail tables; the text part keeps every row.
_D_TABLE = ('cellpadding="4" style="border-collapse:collapse;margin:4px 0 14px;font-size:12px;'
            'text-align:right;white-space:nowrap"')
_D_ROW = f"border-top:1px solid {LINE}"
_TD = ""
_TDL = "text-align:left"
_TH = f"border-bottom:2px solid {LINE};font-size:11px;color:{MUTED};text-align:right"
_THL = f"border-bottom:2px solid {LINE};font-size:11px;color:{MUTED};text-align:left"
HTML_DAYS = 28                  # per-day tables: the last 4 weeks
HTML_DETAIL_SATURDAYS = 4       # per-block rates and checks: the last 4 judged Saturdays
HTML_FAMILIES = 8               # family tables: the top 8
HTML_MAX_BYTES = 100_000        # the HTML stays under this (Gmail clips at ~102 KB)
# (per-day days, each-Saturday rows) tried in order until the HTML fits: the
# first is the spec; the later ones only as the Saturday tables grow
HTML_TIERS = ((HTML_DAYS, None), (14, 12), (7, 8))
_SAT_BG = "#eef6ff"          # Saturday rows: the multiplier's own day
_MUTED = MUTED


def _isnan(v) -> bool:
    return v is None or (isinstance(v, float) and np.isnan(v))


def _tables(g: pd.DataFrame):
    """(per_day, pooled_m, base): one row per (date, day_type, group) with the
    partial flag kept as a column; full-day pools by (group, day_type); and the
    pre-change baseline by (group, day_type). Shared by both renderers."""
    base = pd.DataFrame([dict(group=k[0], day_type=k[1], **v) for k, v in BASELINE.items()]).set_index(["group", "day_type"])
    base = base.rename(columns={"rent": "rent$/d", "fills": "fills/d", "rent_per_fill": "rent/fill",
                                "loss_per_fill": "loss/fill", "net_per_fill": "net/fill", "net_per_ct_day": "net/ct-day"})
    if g.empty:
        return pd.DataFrame(), pd.DataFrame(), base
    g = g.copy()
    g["days"] = 1.0
    per_day = _derive(g.set_index(["et_date", "day_type", "group"])).reset_index()
    per_day["partial"] = g["partial"].values
    full = g[~g["partial"]]
    pooled = full.groupby(["group", "day_type"]).agg(days=("et_date", "nunique"), resting=("resting", "sum"), rent=("rent", "sum"),
                                                     fills=("fills", "sum"), settled_cts=("settled_cts", "sum"),
                                                     settle_pnl=("settle_pnl", "sum"), mo24_w=("mo24_w", "sum"),
                                                     mo24_n=("mo24_n", "sum"), mult=("mult", "mean"))
    pooled_m = _derive(pooled) if not pooled.empty else pd.DataFrame()
    return per_day, pooled_m, base


def _hours_summary(hours: dict, html: bool = False) -> str:
    """{0:2.0,...,9:2.0} -> '0-9 ET x2'; runs of equal multipliers collapse.
    ASCII unless html: the text part is printed to a cp1252 console by the
    scheduled task, and a stray glyph there crashes the run before the email
    is sent (the new-programs email hit exactly this on 2026-09-16..18)."""
    dash, times = ("–", "×") if html else ("-", "x")
    if not hours:
        return "off"
    items = sorted(hours.items())
    runs, start, prev, m = [], items[0][0], items[0][0], items[0][1]
    for h, v in items[1:]:
        if h == prev + 1 and v == m:
            prev = h
            continue
        runs.append((start, prev, m))
        start, prev, m = h, h, v
    runs.append((start, prev, m))
    return "; ".join((f"{a}{dash}{b} ET {times}{v:g}" if a != b else f"{a} ET {times}{v:g}") for a, b, v in runs)


def _quiet_hours_line(through_et: str, html: bool = False) -> str:
    """The global quiet-hours window in force on `through_et`, plus the dated
    switch (IMM_HOUR_SIZE_MULT_NEXT / _FROM) when one is configured."""
    d = datetime.strptime(through_et, "%Y-%m-%d").date()
    line = f"{_hours_summary(dict(imm.global_hour_mults(d)), html)} (long-dated only)"
    nxt, frm = imm.HOUR_SIZE_MULTS_NEXT, imm.HOUR_SIZE_MULT_FROM
    if nxt and frm is not None:
        line += (f"; from {frm.isoformat()}: {_hours_summary(dict(nxt), html)}" if d < frm else
                 f" since {frm.isoformat()} (was {_hours_summary(dict(imm.HOUR_SIZE_MULTS), html)})")
    return line


def _knob_lines(through_et: str, html: bool = False):
    """The live-config facts the email states, as (label, value) pairs.
    ASCII unless html -- see _hours_summary for why."""
    structural = sorted(imm.DAILY_SERIES_DYNAMIC)
    times, arrow = ("×", "→") if html else ("x", "->")
    last = last_saturday(through_et)
    return [
        ("Saturday multiplier", f"{times}{imm.SAT_SIZE_MULT:g} on Saturdays (ET), long-dated families only "
                                f"(IMM_SAT_SIZE_MULT); last Saturday ({last}) configured "
                                f"{times}{configured_sat_level(last):g}"),
        ("Saturday step-up", imm.sat_gate_summary()),
        ("Quiet hours", _quiet_hours_line(through_et, html)),
        ("Evening window", (f"{_hours_summary(dict(imm.EVENING_SIZE_MULTS), html)} (long-dated, not sports ladders)"
                            + (f" from {imm.EVENING_SIZE_MULT_FROM.isoformat()}"
                               if imm.EVENING_SIZE_MULT_FROM is not None else "")
                            + "; kept out of the Saturday-level hour_mult read")),
        ("No multiplier", f"daily families: prefixes {', '.join(EXCL)} + {len(structural)} structural"
                          + (f" ({', '.join(structural)})" if structural else " (none yet)")),
        ("Boosted book", f"a series carried a Saturday's size when its 10-23 ET mean hour_mult (evening hours out) "
                         f"was >= {BOOST_FRAC:g} {times} the configured level; a Saturday with fewer than "
                         f"{MIN_BOOSTED_SERIES} such series, or whose boosted book read more than {LEVEL_TOL:g} off "
                         f"the level, is not measured"),
        ("Window", f"ET days {SINCE} {arrow} {through_et}; baseline 2026-08-08 {arrow} 2026-09-11 (before the multiplier)"),
    ]


LEGEND = (
    ("Boosted book", "the series that carried a Saturday's configured size that day (their 10-23 ET mean "
                     "hour_mult at least 0.9 × it); the Saturday is set against THE SAME SERIES on its own week's "
                     "weekdays, same hours. Books that ran ×1 leave both sides"),
    ("Rent", "modelled reward accrual, est_frac × pool $/day per cycle. Pre-realization: credits ran "
             "~1.2× modelled account-wide since Aug 1, ~2× on the mention family"),
    ("24h mark-out", "the fills' value 24h later: the cycle-log mid then, else the settlement, else the last mid "
                     "logged inside the 24h, against the fill price (+ = the fills gained, − = they cost)"),
    ("Net", "rent + 24h mark-out, dollars"),
    ("D1 (modelled)", "what the level below would have made that Saturday: the level-below Saturdays' "
                      "Saturday ÷ weekday ratios of rent and of mark-out, applied to this Saturday's own weekdays. "
                      "A counterfactual, not a measurement"),
    ("Resting cts", "mean own resting contracts (cycle-log `quoted`; one cycle = 1/cycles-that-day of a day)"),
    ("Rent $/day", "rent per day, the whole group"),
    ("Fills/day", "own maker fills from the fills sink, contracts"),
    ("Turnover", "fills ÷ resting: contracts filled per resting contract-day"),
    ("Rent/fill ¢", "rent per filled contract"),
    ("Mark-out 24h ¢", "24h mark-out per filled contract from cycle-log mids, all fills — the early read, "
                       "available the next day"),
    ("Settled %", "share of filled contracts whose market has settled"),
    ("Loss/fill ¢", "settlement loss per filled contract on the settled subset; fills in on later runs as "
                    "markets settle, so it only means something once Settled % is high"),
    ("Net/fill ¢", "Rent/fill − Loss/fill"),
    ("Net/ct-day ¢", "rent per resting contract-day − Turnover × Loss/fill"),
    ("Mult", "mean cycle-log hour_mult on the group's quoted rows from 10:00 ET on, outside every quiet and "
             "evening window and the sports ladders. The whole group: since November its ×1 books pull the "
             "Saturday read under the configured level"),
)


# ---- the report: the boosted book in dollars, the summary, the takeaway -----

def last_saturday(through_et: str) -> str:
    """The newest ET Saturday on or before through_et."""
    d = datetime.strptime(through_et, "%Y-%m-%d")
    return (d - timedelta(days=(d.weekday() - 5) % 7)).strftime("%Y-%m-%d")


def saturday_report(blocks: pd.DataFrame, books: dict, gate: dict, stepup: dict, now_utc: datetime) -> list:
    """One row per Saturday the books or the gate know, oldest first: its
    configured level, the boosted-book check, the share of the long-dated
    book that carried it, its dollars against the same series on its
    weekdays (saturday_usd), D1 against the level below (modelled), and
    whether it was judged (`why` when not)."""
    gate, stepup = gate or {}, stepup or {}
    d1 = {r["saturday"]: r for r in gate.get("dollars") or []}
    d1.update({r["saturday"]: r for r in stepup.get("dollars") or []})
    um = {u["saturday"]: u["why"] for u in gate.get("unmeasured") or []}
    judged = set(gate.get("saturdays") or [])
    levels = dict(gate.get("levels") or {})
    nan = float("nan")
    rows = []
    for s in sorted(set(books or {}) | judged | set(um)):
        bk = (books or {}).get(s) or {}
        usd = saturday_usd(blocks, s) if s in judged or s in (books or {}) else None
        r = dict(saturday=s, level=float(levels.get(s) or bk.get("level") or configured_sat_level(s)),
                 ran=bk.get("ran", nan), n_boosted=bk.get("n_boosted"), n_series=bk.get("n_series"),
                 ct_share=bk.get("ct_share", nan), row_share=bk.get("row_share", nan),
                 rent_share=bk.get("rent_share", nan), x1_top=bk.get("x1_top") or [], usd=usd, d1=d1.get(s),
                 judged=s in judged, mature=now_utc >= _saturday_end_utc(s) + timedelta(hours=24),
                 why=um.get(s, ""))
        if usd:
            r["net"] = usd["rent"] + usd["mo"]
            r["w_net"] = usd["w_rent"] + usd["w_mo"]
            r["diff"] = r["net"] - r["w_net"]
        rows.append(r)
    return rows


def _summary_pool(rows: list, sats: list, label: str) -> dict:
    """The summary row over `sats`: per-Saturday means over those judged,
    mature and with weekdays to stand against."""
    sel = [r for r in rows if r["saturday"] in set(sats)]
    if not sel:
        return None
    ms = [r for r in sel if r["judged"] and r["mature"] and r.get("usd")]
    out = dict(label=label, first=sel[0]["saturday"], last=sel[-1]["saturday"], of=len(sel), n=len(ms),
               sats=[r["saturday"] for r in sel], measured=[r["saturday"] for r in ms],
               pending=[r["saturday"] for r in sel if r["judged"] and not r["mature"]],
               unmeasured=[(r["saturday"], r["why"]) for r in sel if not r["judged"]])
    if ms:
        avg = lambda f: sum(f(r) for r in ms) / len(ms)
        out.update(rent=avg(lambda r: r["usd"]["rent"]), mo=avg(lambda r: r["usd"]["mo"]),
                   w_rent=avg(lambda r: r["usd"]["w_rent"]), w_mo=avg(lambda r: r["usd"]["w_mo"]),
                   ct_share=avg(lambda r: r["ct_share"]), rent_share=avg(lambda r: r["rent_share"]),
                   row_share=avg(lambda r: r["row_share"]))
        out["net"], out["w_net"] = out["rent"] + out["mo"], out["w_rent"] + out["w_mo"]
        out["diff"] = out["net"] - out["w_net"]
    return out


def build_report(blocks, books, gate, stepup, now_utc, through_et, prev=None, last_email=None) -> dict:
    """Everything the summary, the takeaway and the subject read: the
    per-Saturday rows, the three summary pools (last Saturday, the last 4,
    since the step-up in force), the level configured for the last Saturday,
    last week's step-up on this measurement (`prev`: evaluate_stepup through
    a week earlier) and last week's email subject (`last_email`: (sent date,
    subject) from its sent marker)."""
    rows = [r for r in saturday_report(blocks, books, gate, stepup, now_utc) if r["saturday"] <= through_et]
    last = last_saturday(through_et)
    level_last = configured_sat_level(last, (stepup or {}).get("base_mult"))
    sats = [r["saturday"] for r in rows]
    at = list((stepup or {}).get("at_level") or [])
    if not at:                                      # no step-up in force: the run at the last level
        at = [s for s in sats if abs(next(r["level"] for r in rows if r["saturday"] == s) - level_last) < 1e-9]
    pools = dict(last=_summary_pool(rows, [last], "Last Saturday"),
                 last4=_summary_pool(rows, sats[-4:], f"Last {min(4, len(sats))} Saturdays"),
                 since=_summary_pool(rows, at, f"Since the x{level_last:g} step-up" if (stepup or {}).get("at_level")
                             else f"Since x{level_last:g}"))
    rep = dict(through_et=through_et, last_sat=last, level_last=level_last, rows=rows, pools=pools,
               gate=gate or {}, stepup=stepup or {}, prev=prev, last_email=last_email)
    rep["takeaway"] = takeaway(rep)
    return rep


def failed_summary(st: dict) -> str:
    """ASCII: how many judged Saturdays failed which checks, e.g. '7 of 9
    judged Saturdays failed a check: D1 on 7, G2 on 1, G3 on 3' ('' when none
    failed). The full reason, every failed check, stays in the Details."""
    bad = [c for c in (st or {}).get("checks") or [] if c["ok"] is False]
    if not bad:
        return ""
    by = {}
    for c in bad:
        if c["saturday"] != "pooled":
            by.setdefault(c["check"].split()[0], set()).add(c["saturday"])
    sats = {c["saturday"] for c in bad if c["saturday"] != "pooled"}
    what = [f"{k} on {len(v)}" for k, v in sorted(by.items())]
    what += [f"{c['check'].split()[0]} pooled" for c in bad if c["saturday"] == "pooled"]
    return (f"{len(sats)} of {len(st.get('saturdays') or [])} judged Saturdays failed a check: " + ", ".join(what))


def stepup_status_line(st: dict, html: bool = False) -> str:
    """The step-up section's status line: the verdict's own one-line reason
    (Jack's 12/01 rule names the two deciding Saturdays; since 2026-12-07 a
    failed check outside them no longer decides, so no count of them)."""
    return st.get("reason") or ""


def measured_lines(st: dict) -> list:
    """ASCII: every judged Saturday at the level under Jack's 12/01 rule, the
    deciding two marked."""
    ms = (st or {}).get("measured") or []
    if not ms:
        return []
    dec = set(st.get("deciding") or [])
    out = [f"  Jack's rule, each judged x{st['cur_mult']:g} Saturday (boosted book vs the same series on its weekdays; "
           f"G3 = fills within 2c of theirs), * = the two that decide:"]
    for m in ms:
        out.append(f"   {'*' if m['saturday'] in dec else ' '} {m['saturday']}  Sat {_usd(m['net'])}  weekday "
                   f"{_usd(m['w_net'])}  {'beat' if m['beat'] else 'TRAILED'}  G3 {'ok' if m['g3_ok'] else 'FAIL'}"
                   f"  -> {'pass' if m['ok'] else 'SHORT'}")
    return out


def _measured_html(st: dict) -> str:
    """The judged Saturdays under Jack's 12/01 rule, the deciding two first in bold."""
    ms = (st or {}).get("measured") or []
    if not ms:
        return ""
    dec = set(st.get("deciding") or [])
    rows = []
    for m in reversed(ms):
        b = m["saturday"] in dec
        rows.append([(f"<b>{_md(m['saturday'])}</b>" if b else _md(m["saturday"]))
                     + (_small("decides") if b else ""),
                     _col(m["net"], True), _col(m["w_net"], True),
                     "beat" if m["beat"] else f'<span style="color:{BAD}">trailed</span>',
                     "ok" if m["g3_ok"] else f'<span style="color:{BAD}">over 2c</span>' + _small(_esc(m["g3"])),
                     f'<b style="color:{GOOD}">pass</b>' if m["ok"] else f'<b style="color:{BAD}">short</b>'])
    return _tbl(["Saturday", "Saturday net", "weekday net", "vs weekdays", "fills vs weekdays (G3)", "result"],
                rows, right={1, 2})


def _verdict_head(rep) -> str:
    """The rule's result in a few words, ASCII (the 'Verdict:' line)."""
    st, gate = rep["stepup"], rep["gate"]
    x = f"x{rep['level_last']:g}"
    s = st.get("status") or "OFF"
    two = "; ".join(measured_words(m) for m in st.get("measured") or [] if m["saturday"] in (st.get("deciding") or []))
    if s == "RAISE":
        return f"{x} holds, and your 12/01 rule says x{st['next_mult']:g} is worth trying (RAISE: {two})"
    if s == "HOLD":
        return f"{x} holds, no further step (HOLD by your 12/01 rule" + (f": {two})" if two else ")")
    if s == "DEGRADED":
        return f"{x} DEGRADED by your 12/01 rule - consider x{st['prev_mult']:g} back ({two})"
    if s == "UNMEASURED":
        first = st.get("since")
        why = next((u["why"] for u in st.get("unmeasured") or [] if u["saturday"] == first), "")
        return f"{x} holds, but the step-up is not measured since {_md(first)} ({why})"
    if s == "WATCHING":
        return (f"{x} holds; the step-up watch has {len(st.get('mature') or [])} of {STEP_MIN_SATURDAYS} judged "
                f"Saturdays it needs (WATCHING)")
    if s == "PENDING":
        return f"{x} holds; the newest Saturday is not a day + 24h old yet (PENDING)"
    gs = gate.get("status")
    if gs == "FAIL":
        return f"the {x} re-check fails - the verdict on file is not rewritten"
    if gs == "PASS":
        return f"{x} holds: the re-check passes"
    return f"{x} runs; the re-check is {str(gs or 'pending').lower()}"


def _measured_line(rep) -> str:
    """The 'Measured:' line: the boosted book's Saturday vs weekday nets."""
    x = f"x{rep['level_last']:g}"
    p, last = rep["pools"].get("since"), rep["pools"].get("last")
    if p and p["n"]:
        out = (f"on the series that carried {x}, the {p['n']} Saturday{'s' if p['n'] != 1 else ''} since "
               f"{_md(p['first'])} netted {_usd(p['net'])} a Saturday against {_usd(p['w_net'])} a weekday on the "
               f"same series")
        if last and last["n"]:
            out += (f"; last Saturday {_usd(last['net'])} against {_usd(last['w_net'])}. Those series were "
                    f"{last['ct_share']:.0f}% of last Saturday's long-dated contracts and {last['rent_share']:.0f}% "
                    f"of its modelled rent")
        return out + " (net = modelled rent + 24h mark-out)."
    if last and last["unmeasured"]:
        return f"last Saturday was not measured: {last['unmeasured'][0][1]}."
    return ""


def _modelled_line(rep) -> str:
    """The 'Modelled:' line: D1 against the level below, and how much it rests
    on its mark-out reference."""
    st = rep["stepup"]
    d, d1, rows = st.get("d_net"), st.get("d_net_mo1"), st.get("dollars") or []
    if d is None or not rows:
        return ""
    xp = f"x{st['prev_mult']:g}"
    out = (f"D1 (shown, not judged) says the {len(rows)} x{st['cur_mult']:g} Saturday{'s' if len(rows) != 1 else ''} "
           f"made {_usd(d)} "
           f"together against what {xp} would have")
    if d1 is not None:
        flips = (d <= -D1_TOL_USD < D1_TOL_USD <= d1) or (d1 <= -D1_TOL_USD < D1_TOL_USD <= d)
        out += (f"; with {xp} fills costing what weekday fills cost it is {_usd(d1)}"
                + (" - the step's value is not settled" if flips else " - the sign holds either way"))
    return out + "."


def takeaway(rep) -> list:
    """The verdict in plain words (ASCII), as (label, text) lines: Verdict
    (the rule's result), Measured (the boosted book's Saturday vs weekday
    nets), Modelled (D1 and its sensitivity), then Since last week."""
    lines = [("Verdict", _verdict_head(rep) + ".")]
    m = _measured_line(rep)
    if m:
        lines.append(("Measured", m))
    m = _modelled_line(rep)
    if m:
        lines.append(("Modelled", m))
    two = []
    newest = rep["rows"][-1] if rep["rows"] else None
    prev, st = rep.get("prev") or {}, rep["stepup"]
    prev_through = (datetime.strptime(rep["through_et"], "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
    if newest and newest["saturday"] > prev_through:
        if newest["judged"] and newest.get("usd"):
            two.append(f"{_md(newest['saturday'])} added ({_usd(newest['net'])} against {_usd(newest['w_net'])} a "
                       f"weekday" + (f", {_usd(newest['d1']['d_net'])} over x{newest['d1']['ref_mult']:g} modelled"
                                     if newest.get("d1") else "") + ")")
        else:
            two.append(f"{_md(newest['saturday'])} added, not measured ({newest['why'] or 'no weekdays to compare'})")
    if prev and st and st.get("status") not in (None, "OFF"):
        if prev.get("status") != st.get("status"):
            two.append(f"the step-up watch read {prev.get('status')} through {_md(prev_through)} on this "
                       f"measurement, {st['status']} now")
        else:
            two.append(f"the step-up verdict is unchanged ({st['status']})")
    le = rep.get("last_email")
    if le:
        sent, subj = le
        words = subj.split(" - ", 2)[-1] if subj.count(" - ") >= 2 else subj
        two.append(f"last week's email said \"{words}\""
                   + (" on the old whole-group read, which filed the November x2 Saturdays as x1.25 / x1.5"
                      if sent < METHOD_FROM else
                      " on the old rule (DEGRADED on any failed check of any Saturday since the step, the modelled "
                      "D1 included)" if sent < VERDICT_RULE_FROM and words != verdict_words(st, None, st.get("cur_mult") or 0.0)
                      else ""))
    if two:
        lines.append(("Since last week", "; ".join(two) + "."))
    return lines


def verdict_words(st: dict, gate: dict, level: float) -> str:
    """The subject's verdict in a few words."""
    if st and st.get("status") not in (None, "OFF"):
        x = f"x{st['cur_mult']:g}"
        return {"RAISE": f"step-up: x{st['next_mult']:g} worth trying",
                "DEGRADED": f"{x} DEGRADED: consider x{st['prev_mult']:g}",
                "HOLD": f"{x} holds, no further step",
                "UNMEASURED": f"step-up: not measured since {_md(st.get('since') or '0000-00-00')}",
                "PENDING": f"{x} watch pending"}.get(st["status"],
                                                     f"{x} watch {len(st.get('mature') or [])}/{STEP_MIN_SATURDAYS}")
    gs = (gate or {}).get("status")
    return {"PASS": f"x{level:g} holds", "FAIL": f"x{level:g} re-check FAIL",
            "ERROR": "2x gate ERROR"}.get(gs, f"x{level:g} re-check pending")


def stepup_subject(st: dict) -> str:
    """The subject suffix: the verdict whenever a step-up is in force."""
    if not st or st.get("status") == "OFF":
        return ""
    return " - " + verdict_words(st, None, st.get("cur_mult") or 0.0)


def email_subject(through_et: str, level: float, gate: dict, written: bool, stepup: dict) -> str:
    """IMM Saturday x{level configured for the last Saturday} tracker - through
    {date} - {verdict in a few words}; a verdict file written this run leads."""
    subject = f"IMM Saturday x{level:g} tracker - through {through_et}"
    if written:
        eff = imm.SAT_GATE_STATE.get("effective_from")
        step = imm.gated_sat_mult(eff) if eff is not None else 0.0
        subject += (f" - 2x gate PASS: x{step:g} on Saturdays from {eff.isoformat()}" if gate["status"] == "PASS" and step
                    else f" - 2x gate {gate['status']}: Saturday stays x{imm.SAT_SIZE_MULT:g}")
    elif (gate or {}).get("status") == "ERROR":
        return subject + " - 2x gate ERROR"
    return subject + " - " + verdict_words(stepup, gate, level)


def _intro_text(through_et: str, html: bool = False) -> str:
    """The one-paragraph intro: what the multiplier is and how it is read."""
    times = "×" if html else "x"
    eff = imm.SAT_GATE_STATE.get("effective_from")
    step = imm.gated_sat_mult(eff) if eff is not None else 0.0
    ran = (f"{times}{imm.SAT_SIZE_MULT:g} from {SAT_KNOB_FROM[5:7]}/{SAT_KNOB_FROM[8:]}"
           + (f", {times}{step:g} since {eff:%m/%d} on the 2x gate's PASS" if step else ""))
    return (f"The IMM sizes its long-dated markets up on Saturdays (ET): {ran}; the daily families stay {times}1. "
            f"Each Monday this re-measures it on the series that carried the Saturday size, against the same series "
            f"on their weekdays (since {METHOD_FROM[5:7]}/{METHOD_FROM[8:]}; the books that ran {times}1 used to dilute "
            f"the read). Dollars are modelled rent plus the 24h mark-out of the fills. Report only: nothing here "
            f"moves the bot.")


def _pool_text(p) -> str:
    if not p:
        return "-"
    head = f"{p['label']} ({_span(p['sats'])}" + (f", {p['n']} of {p['of']} measured" if p["n"] != p["of"] else "") + ")"
    if not p["n"]:
        why = "; ".join(f"{_md(s)} {w}" for s, w in p["unmeasured"]) or "pending"
        return f"  {head}: not measured ({why})"
    return (f"  {head}: Saturday rent ${p['rent']:,.0f} mark-out {_usd(p['mo'])} net {_usd(p['net'])} | "
            f"weekday rent ${p['w_rent']:,.0f} mark-out {_usd(p['w_mo'])} net {_usd(p['w_net'])} | "
            f"Saturday minus weekday {_usd(p['diff'])} | carried the level: {p['ct_share']:.0f}% of contracts, "
            f"{p['rent_share']:.0f}% of rent, {p['row_share']:.0f}% of rows")


def _x1_line(r: dict, html: bool = False) -> str:
    """'KXDPRESPRIMARY x1 (60% of contracts), ...' for one Saturday."""
    times = "×" if html else "x"
    return ", ".join(f"{t['series']} {times}{_x(t['m']) if not _isnan(t['m']) else '?'} "
                     f"({t['ct_share']:.0f}% of contracts, {t['rent_share']:.0f}% of rent)" for t in r["x1_top"])


def saturdays_text(rows: list) -> list:
    """ASCII lines for the per-Saturday table."""
    if not rows:
        return []
    out = ["", "== each Saturday, boosted book (the series that carried its size vs the same series on its weekdays) =="]
    for r in rows:
        ran = "-" if _isnan(r["ran"]) else f"x{_x(r['ran'])}"
        share = ("" if _isnan(r["ct_share"]) else
                 f" {r['n_boosted']}/{r['n_series']} series, {r['ct_share']:.0f}% of contracts / {r['rent_share']:.0f}% of rent")
        u = r.get("usd")
        money = (f" Sat rent ${u['rent']:,.0f} mark-out {_usd(u['mo'])} net {_usd(r['net'])} vs weekday rent "
                 f"${u['w_rent']:,.0f} mark-out {_usd(u['w_mo'])} net {_usd(r['w_net'])} ({_usd(r['diff'])})" if u else "")
        d1 = (f" D1 {_usd(r['d1']['d_net'])} vs x{r['d1']['ref_mult']:g} (modelled)" if r.get("d1") else "")
        status = ("judged" if r["judged"] and r["mature"] else "pending (mark-outs incomplete)" if r["judged"]
                  else f"NOT MEASURED: {r['why']}")
        out.append(f"  {r['saturday']} x{r['level']:g} (ran {ran}){share}.{money}{d1} [{status}]")
    return out


def render(g: pd.DataFrame, through_et: str, gate: dict = None, written: bool = False, stepup: dict = None,
           report: dict = None):
    """The plain-text part (console, task log, email): the HTML's order --
    verdict, summary, step-up watch, what it cannot see, details. ASCII."""
    pd.set_option("display.width", 250)

    def table(df: pd.DataFrame) -> str:
        d = df.copy()
        for c, f in FMT.items():
            if c in d.columns:
                d[c] = d[c].map(lambda v: "-" if _isnan(v) else f.format(v))
        return d.to_string()

    level = report["level_last"] if report else configured_sat_level(last_saturday(through_et))
    lines = [f"IMM Saturday x{level:g} tracker - through {through_et} (ET days since {SINCE})", _intro_text(through_et)]
    if report:
        lines.append("")
        lines += [f"{label.upper() if label != 'Since last week' else label}: {text}"
                  for label, text in report["takeaway"]]
        lines += ["", "== the boosted book in dollars, per Saturday / per weekday (same series, same hours) =="]
        for k in ("last", "last4", "since"):
            lines.append(_pool_text(report["pools"].get(k)))
        lines.append("  (rent = modelled accrual; mark-out = 24h; weekday = the mean of its own week's weekdays. "
                     "A Saturday runs x2 against x1 on a weekday: this is what the Saturday earned, D1 below "
                     "models what the step bought.)")
    if stepup and stepup.get("status") != "OFF":
        lines += ["", f"== step-up watch: x{stepup['cur_mult']:g} -> x{stepup['next_mult']:g}? =="]
        short = stepup_status_line(stepup)
        lines.append(f"status: {stepup['status']}" + (f" - {short}" if short else ""))
        lines += dollars_text(stepup.get("dollars") or [], stepup.get("d_net"))
        sens = d1_sensitivity(stepup)
        if sens:
            lines.append(f"  {sens}")
        drv = drivers_lines(stepup.get("drivers"))
        if drv:
            lines.append("  the worst families on the Saturdays that failed a check (24h mark-out on the boosted book):")
            lines += ["  " + x for x in drv]
        lines += measured_lines(stepup)
        lines.append(f"  {STEP_RULE_TEXT} UNMEASURED when the newest could not be judged.")
        how = stepup_how(stepup)
        if how:
            lines.append(f"  {how}")
    if report:
        lines += ["", "== what this can't see =="]
        lr = next((r for r in report["rows"] if r["saturday"] == report["last_sat"]), None)
        if lr and not _isnan(lr["ct_share"]):
            lines.append(f"  last Saturday {100 - lr['ct_share']:.0f}% of the long-dated contracts ({100 - lr['rent_share']:.0f}% "
                         f"of the modelled rent, {100 - lr['row_share']:.0f}% of the 10-23 ET rows) were on books that "
                         f"did not carry x{lr['level']:g}; they sit out of both sides: {_x1_line(lr)}")
        for r in report["rows"][-4:]:
            if not _isnan(r["ct_share"]):
                lines.append(f"  {r['saturday']}: {r['n_boosted']} of {r['n_series']} series carried it; did not: "
                             f"{100 - r['ct_share']:.0f}% of contracts, {100 - r['row_share']:.0f}% of rows, "
                             f"{100 - r['rent_share']:.0f}% of rent")
        lines.append("  rent is modelled (paid ran ~1.2x); settlement P&L enters only G4 (settled fills); the daily "
                     "families never take the multiplier and are the control group below.")
    lines += ["", "==================== DETAILS ===================="]
    lines.append("cents per contract unless noted; rent = modelled accrual (pre-realization, ~1.2x paid account-wide, "
                 "~2x on mention); loss/fill = settlement loss on the settled subset; mo24 = 24h mark-out (all fills).")
    for label, value in _knob_lines(through_et):
        lines.append(f"{label}: {value}")
    if report:
        lines += saturdays_text(report["rows"])
    if gate:
        lines.extend(gate_text(gate, written))
    if stepup:
        lines.extend(stepup_text(stepup))
    per_day, pooled_m, base = _tables(g)
    if per_day.empty:
        lines.append("\n(no cycle-log rows in the window yet)")
        return "\n".join(lines)
    per_day = per_day.copy()
    per_day["et_date"] = per_day["et_date"] + np.where(per_day["partial"], "*", "")
    for grp in GROUPS:
        lines.append(f"\n== per day: {grp.upper()} " + ("(the whole group, x1 books included)" if grp == "long-dated"
                                                       else "(daily families, no multiplier: the control)") + " ==")
        d = per_day[per_day["group"] == grp].drop(columns=["group", "partial"]).set_index(["et_date", "day_type"])
        lines.append(table(d))
    lines.append("\n(* partial day: fewer than 20 hours logged; kept out of the pooled rows)")
    if not pooled_m.empty:
        lines.append(f"\n== pooled by day type since {SINCE} (full days only) ==")
        lines.append(table(pooled_m))
    lines.append("\n== baseline 2026-08-08..09-11 (before the multiplier; per-day means, same definitions) ==")
    lines.append(table(base))
    lines.append("\nthe whole-group per-contract columns read diluted since November (the x1 books hold most "
                 "contracts); the boosted book above is the Saturday read.")
    return "\n".join(lines)


# ---- HTML (the email body) --------------------------------------------------

def _esc(s) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _fmt(col: str, v, signed: bool = False) -> str:
    if _isnan(v):
        return "–"
    f = FMT.get(col, "{}")
    return (f.replace("{:", "{:+") if signed else f).format(v)


def _colour(col: str, v, text: str, delta: bool = False) -> str:
    """Green/red by sign on the columns where the sign has a meaning (a wider
    set in a delta row, see DELTA_GOOD_POS)."""
    good_pos = DELTA_GOOD_POS if delta else GOOD_POS
    if _isnan(v) or (col not in good_pos and col not in BAD_POS):
        return text
    good = v > 0.005 if col in good_pos else v < -0.005
    bad = v < -0.005 if col in good_pos else v > 0.005
    return f'<span style="color:{GOOD if good else (BAD if bad else MUTED)}">{text}</span>'


def _td(x, style: str = "") -> str:
    """A Details table cell: alignment, size and padding come from the table
    (_D_TABLE), so a plain cell carries no style at all."""
    return f'<td style="{style}">{x}</td>' if style else f"<td>{x}</td>"


def _cell(col: str, v, style: str = _TD, signed: bool = False) -> str:
    """`signed` marks a delta cell: explicit +/- and the delta colour set."""
    return _td(_colour(col, v, _fmt(col, v, signed), delta=signed), style)


def _html_table(head, rows) -> str:
    """A Details table. head: [(label, left_aligned)], rows: [(row_style,
    [cell_html, ...])]; the hairline sits on the row."""
    h = [f"<table {_D_TABLE}>"]
    if head:
        h.append("<tr>" + "".join(f'<th style="{_THL if left else _TH}">{label}</th>' for label, left in head) + "</tr>")
    for style, cells in rows:
        h.append(f'<tr style="{_D_ROW}{";" + style if style else ""}">' + "".join(cells) + "</tr>")
    h.append("</table>")
    return "".join(h)


def _small(s) -> str:
    return f'<br><span style="{S_SMALL}">{s}</span>' if s else ""


def _col(x, bold: bool = False) -> str:
    """Signed dollars, green / red by sign."""
    x = round(float(x), 2) + 0.0
    s = f'<span style="color:{INK if abs(x) < 0.5 else GOOD if x > 0 else BAD}">{_esc(_usd(x))}</span>'
    return f"<b>{s}</b>" if bold else s


def _tbl(head, rows, right=(), compact: bool = False) -> str:
    """A table like the newer IMM emails'; `right`: column indexes set right.
    `compact` (the Details): the same look with the padding, size and
    hairline set once per table / row instead of on every cell."""
    if compact:
        th = "".join(f'<th style="{_TH if i in right else _THL}">{h}</th>' for i, h in enumerate(head))
        out = ["<tr valign=\"top\" style=\"" + _D_ROW + "\">"
               + "".join(f'<td align="right" nowrap>{x}</td>' if i in right else f"<td>{x}</td>"
                         for i, x in enumerate(r)) + "</tr>" for r in rows]
        return (f'<table cellpadding="4" style="border-collapse:collapse;margin:6px 0 10px 0;font-size:12px">'
                f'<tr>{th}</tr>{"".join(out)}</table>')
    # S_TD's look (5px 8px, 13px, top-aligned, a hairline over each row) with
    # the size and the hairline set once on the table and the row
    th = "".join(f'<th style="{S_TH}{";text-align:right" if i in right else ""}">{h}</th>' for i, h in enumerate(head))
    pad = "padding:5px 8px"
    out = ['<tr valign="top" style="' + _D_ROW + '">'
           + "".join(f'<td align="right" nowrap style="{pad}">{x}</td>' if i in right else f'<td style="{pad}">{x}</td>'
                     for i, x in enumerate(r)) + "</tr>" for r in rows]
    return (f'<table style="border-collapse:collapse;margin:6px 0 10px 0;font-size:13px"><tr>{th}</tr>'
            f'{"".join(out)}</table>')


def _headline_table(pooled_m: pd.DataFrame, base: pd.DataFrame, grp: str) -> str:
    """Pooled day-type rows since SINCE with the baseline row and a delta row
    directly under each."""
    head = [("Day type", True), ("Period", True), ("Days", False)] + [(LABELS[c], False) for c in METRICS]
    rows = []
    for dt in DAY_TYPES:
        now = pooled_m.loc[(grp, dt)] if (not pooled_m.empty and (grp, dt) in pooled_m.index) else None
        b = base.loc[(grp, dt)] if (grp, dt) in base.index else None
        bg = f"background:{_SAT_BG}" if dt == "Saturday" else ""
        if now is not None:
            cells = [_td(dt, f"{_TDL};font-weight:600"), _td(f"since {SINCE}", _TDL), _cell("days", float(now["days"]))]
            cells += [_cell(c, now[c]) for c in METRICS]
            rows.append((bg, cells))
        else:
            rows.append((bg, [_td(dt, f"{_TDL};font-weight:600"), _td(f"since {SINCE}: no full day yet", _TDL),
                              f'<td colspan="{len(METRICS) + 1}"></td>']))
        if b is not None:      # the baseline row, muted on the row
            cells = [_td(""), _td(BASELINE_LABEL, _TDL), _td("–")]
            cells += [_cell(c, b[c] if c in BASELINE_METRICS else float("nan")) for c in METRICS]
            rows.append(((bg + ";" if bg else "") + f"color:{_MUTED}", cells))
        if now is not None and b is not None:
            cells = [_td(""), _td("Δ vs baseline", _TDL), _td("")]
            for c in METRICS:
                if c in BASELINE_METRICS and not _isnan(now[c]) and not _isnan(b[c]):
                    cells.append(_cell(c, float(now[c]) - float(b[c]), signed=True))
                else:
                    cells.append(_td(""))
            rows.append(((bg + ";" if bg else "") + "font-style:italic", cells))
    return _html_table(head, rows)


def _per_day_table(per_day: pd.DataFrame, grp: str, first: str = None) -> str:
    """Per day for `grp`, from ET day `first` on (every day when None); a
    partial day is starred and muted on its row."""
    head = [("Date", True), ("Day", True)] + [(LABELS[c], False) for c in METRICS]
    rows = []
    d = per_day[per_day["group"] == grp].sort_values("et_date")
    if first:
        d = d[d["et_date"] >= first]
    for idx, r in d.iterrows():
        partial = bool(r["partial"])
        style = ";".join(s for s in ((f"background:{_SAT_BG}" if r["day_type"] == "Saturday" else ""),
                                     (f"color:{_MUTED}" if partial else "")) if s)
        cells = [_td(f'{r["et_date"]}{"*" if partial else ""}', _TDL), _td(r["day_type"], _TDL)]
        cells += [_cell(c, r[c]) for c in METRICS]
        rows.append((style, cells))
    return _html_table(head, rows)


def _status_span(status: str) -> str:
    return f'<b style="color:{STATUS_COLOR.get(status, INK)}">{_esc(status)}</b>'


def _checks_html(checks: list) -> str:
    rows = []
    for c in checks:
        res, col = (("ok", GOOD) if c["ok"] is True else (("FAIL", BAD) if c["ok"] is False else ("not judged", MUTED)))
        rows.append(("", [_td(_esc(c["check"]), _TDL), _td(_esc(c["saturday"]), _TDL),
                          _td(res, f"{_TDL};color:{col};font-weight:600"),
                          _td(_esc(c["detail"]), f"{_TDL};white-space:normal")]))
    return _html_table([("Check", True), ("Saturday", True), ("Result", True), ("Detail", True)], rows)


def _block_rows_html(rows: list, fills: bool = True) -> str:
    """Per (Saturday, boosted block) rates against the weekday anchor."""
    head = [("Saturday", True), ("Block", True), ("Hours", False), ("Sat net", False), ("Weekday net", False),
            ("Sat rent", False), ("Weekday rent", False)]
    if fills:
        head += [("Sat fills/1k", False), ("Weekday fills/1k", False)]
    head += [("Sat mark-out ¢", False), ("Weekday mark-out ¢", False), ("Anchor", True)]
    out = []
    num = lambda v, f="{:.1f}": _esc("–" if _isnan(v) else f.format(v))
    for r in rows:
        s, w = r["sat"], r["wk"]
        cells = [_td(r["saturday"], _TDL), _td(block_label(r["block"], r["saturday"]), _TDL), _td(r["hours"]),
                 _td(f"<b>{num(s['net_k'])}</b>"), _td(num(w["net_k"])), _td(num(s["rent_k"])), _td(num(w["rent_k"]))]
        if fills:
            cells += [_td(num(s["fills_k"], "{:.2f}")), _td(num(w["fills_k"], "{:.2f}"))]
        cells += [_td(num(s["mark"], "{:+.2f}")), _td(num(w["mark"], "{:+.2f}")),
                  _td(_esc(r["anchor"]), f"{_TDL};color:{_MUTED}")]
        out.append((f"background:{_SAT_BG}", cells))
    return _html_table(head, out)


def _last_saturdays(sats, n: int = None) -> list:
    """The newest `n` (HTML_DETAIL_SATURDAYS) of `sats`, oldest first."""
    return sorted(set(sats))[-(n or HTML_DETAIL_SATURDAYS):]


def _recent(items: list, keep: list) -> list:
    """Rows / checks of the Saturdays in `keep`, plus the pooled ones."""
    return [x for x in items if x["saturday"] in keep or x["saturday"] == "pooled"]


def _gate_html(gate: dict, written: bool, d1_above: bool = False) -> str:
    """The x2 gate re-check: status line, per-(Saturday, block) rates against
    the weekday anchor and the checks for the last HTML_DETAIL_SATURDAYS
    judged Saturdays (every one in the text part), D1 (a pointer instead
    when `d1_above`: the step-up section shows the same rows), and who moved
    the newest Saturday."""
    h = [f'<h4 style="{S_H4}">2× gate re-check</h4>',
         f'<p style="{S_NOTE}">{_esc(GATE_RULE)}. Judged in dollars (D1, since 2026-10-26): each Saturday against '
         f'what the level below would have made that day (modelled), plus G2 (net positive), G3 (mark-out within '
         f'{GATE_MARKOUT_TOL_C:g}¢ of its weekdays) and G4 (settled fills). The per-block rates (net = modelled '
         f'rent − 24h mark-out cost, ¢ per 1,000 resting contract-hours, against the same block on its own week\'s '
         f'weekdays) are shown for context; they fall whenever size rises.</p>',
         f'<p style="{S_P}">{_status_span(gate["status"])}'
         + (" — verdict written this run" if written else "")
         + (f' <span style="color:{_MUTED}">— {_esc(gate["reason"])}</span>' if gate.get("reason") else "")
         + "</p>"]
    keep = _last_saturdays(gate.get("saturdays") or [])
    if keep and len(set(gate.get("saturdays") or [])) > len(keep):
        h.append(f'<p style="{S_NOTE}">Per-block rates and checks: the last {len(keep)} judged Saturdays '
                 f'({_span(keep)}); every Saturday\'s are in the text part of this email.</p>')
    if gate.get("rows"):
        h.append(_block_rows_html(_recent(gate["rows"], keep)))
    if gate.get("dollars") and d1_above:
        h.append(f'<p style="{S_NOTE}">In dollars (D1, modelled): the step-up watch above shows the same '
                 f'per-Saturday rows.</p>')
    elif gate.get("dollars"):
        h.append(f'<p style="{S_NOTE}">In dollars (D1, modelled):</p>')
        h.append(_dollars_html(gate["dollars"], compact=True))
    if gate.get("checks"):
        h.append(_checks_html(_recent(gate["checks"], keep)))
    fams = (gate.get("families") or [])[:HTML_FAMILIES]
    if fams:
        h.append(f'<h4 style="{S_H4}">Who moved it — {fams[0]["saturday"]} boosted hours by family</h4>'
                 f'<p style="{S_NOTE}">Informational: the checks judge the whole boosted book. Weekday = the mean of '
                 f'its anchor weekdays, same series and hours. The biggest Saturday-minus-weekday first.</p>')
        rows = [[_esc(r["fam"]), f'{r["share"]:.1f}%', f'${r["rent"]:,.0f}', _col(r["mo"]), _col(r["net"], True),
                 f'${r["w_rent"]:,.0f}', _col(r["w_mo"]), _col(r["w_net"]), _col(r["diff"], True)] for r in fams]
        h.append(_tbl(["family", "share of ct-h", "Sat rent", "Sat 24h mark-out", "Sat net", "weekday rent",
                       "weekday mark-out", "weekday net", "Sat − weekday"], rows, right=set(range(1, 9)), compact=True))
    return "".join(h)


def _dollars_html(rows: list, total=None, compact: bool = False) -> str:
    """D1's per-Saturday dollars as a table (modelled)."""
    head = ["Saturday", "level", "made over the level below", "rent", "rent at the level below", "24h mark-out",
            "mark-out at the level below"]
    out = []
    for r in rows:
        out.append([_esc(r["saturday"]), f'×{r["mult"]:g} vs ×{r["ref_mult"]:g}', _col(r["d_net"], True),
                    f'${r["rent"]:,.0f}', f'${r["cf_rent"]:,.0f}', _col(r["mo"]), _col(r["cf_mo"])])
    if total is not None:
        out.append(["<b>Together</b>", "", _col(total, True), "", "", "", ""])
    return _tbl(head, out, right={2, 3, 4, 5, 6}, compact=compact)


def _stepup_html(st: dict) -> str:
    """The step-up section: verdict, dollars against the level below (D1,
    modelled), what would make it RAISE / HOLD, and how to act."""
    if not st or st.get("status") == "OFF":
        return ""
    x, xb, xn = f"×{st['cur_mult']:g}", f"×{st['prev_mult']:g}", f"×{st['next_mult']:g}"
    h = [f'<h3 style="{S_H3}">Step-up watch: {x} → {xn}?</h3>',
         f'<p style="{S_P}">{_status_span(st["status"])}'
         + (f' — {_esc(stepup_status_line(st, html=True))}' if stepup_status_line(st) else "") + "</p>"]
    d = st.get("d_net")
    h.append(f'<p style="{S_P}">Saturdays judged at {x}: {_esc(_span(st["saturdays"]))} '
             f'({len(st["saturdays"])} of {len(st.get("at_level") or [])} configured). Your 12/01 rule, newest first '
             f'(the two in bold decide):</p>')
    h.append(_measured_html(st))
    h.append(f'<h4 style="{S_H4}">Modelled, not judged: D1, each {x} Saturday against what {xb} would have made</h4>'
             f'<p style="{S_P}">Against {xb}: {_esc(_span(st["prev_saturdays"]))}. Made over {xb}, together: '
             + ("not computed" if d is None else f'{_col(d, True)} (rent {_col(st["d_rent"])}, mark-out '
                                                 f'{_col(st["d_mo"])})') + ".</p>")
    if st.get("dollars"):
        h.append(_dollars_html(st["dollars"], d))
    drv = [(s, rows) for s, rows in sorted((st.get("drivers") or {}).items()) if rows]
    if drv:
        h.append(f'<p style="{S_P}">The worst families on the Saturdays that failed a check (24h mark-out on the '
                 f'boosted book; a weekday\'s in brackets):</p><ul style="{S_UL}">'
                 + "".join(f'<li style="margin:2px 0"><b>{_md(s)}</b>: '
                           + "; ".join(f'{_esc(r["fam"])} {_col(r["mo"])} ({_col(r["w_mo"])})' for r in rows)
                           + "</li>" for s, rows in drv) + "</ul>")
    sens = d1_sensitivity(st)
    if sens:
        h.append(f'<p style="{S_P}">{_esc(sens)}</p>')
    h.append(f'<p style="{S_NOTE}">D1 is a modelled counterfactual: the {xb} Saturdays\' rent and mark-out against '
             f'their own weekdays, applied to each {x} Saturday\'s weekdays, is what {xb} would have made that day. '
             f'{_esc(STEP_RULE_TEXT)} UNMEASURED when the newest could not be judged. Report only: the bot\'s '
             f'multiplier never moves on this.</p>')
    how = stepup_how(st)
    if how:
        h.append(f'<p style="{S_P};font-weight:600">{_esc(how)}</p>')
    return "".join(h)


def _summary_html(rep: dict) -> str:
    """The one summary table: the boosted book in dollars."""
    rows = []
    for k in ("last", "last4", "since"):
        p = rep["pools"].get(k)
        if not p:
            continue
        lab = f'<b>{_esc(p["label"])}</b>' + _small(
            _esc(_span(p["sats"])) + (f'; {p["n"]} of {p["of"]} measured' if p["n"] != p["of"] else "")
            + ("; per Saturday" if len(p["sats"]) > 1 else ""))
        if not p["n"]:
            why = "; ".join(f"{_md(s)} {w}" for s, w in p["unmeasured"]) or "mark-outs pending"
            rows.append([lab, f'<span style="color:{AMBER}">not measured</span>' + _small(_esc(why)),
                         "", "", "", "", "", "", ""])
            continue
        rows.append([lab, f'${p["rent"]:,.0f}', _col(p["mo"]), _col(p["net"], True),
                     f'${p["w_rent"]:,.0f}', _col(p["w_mo"]), _col(p["w_net"], True), _col(p["diff"], True),
                     f'{p["ct_share"]:.0f}% of contracts' + _small(f'{p["rent_share"]:.0f}% of rent, '
                                                                   f'{p["row_share"]:.0f}% of rows')])
    x = f"×{rep['level_last']:g}"
    return _tbl(["", "Saturday rent", "24h mark-out", "Saturday net", "weekday rent", "24h mark-out",
                 "weekday net", "Saturday − weekday", f"book that carried {x}"], rows, right={1, 2, 3, 4, 5, 6, 7})


def _cant_see_html(rep: dict) -> str:
    """What the measurement leaves out: the books that ran x1, and the rest."""
    h = [f'<h3 style="{S_H3}">What this can\'t see</h3>']
    lr = next((r for r in rep["rows"] if r["saturday"] == rep["last_sat"]), None)
    if lr and not _isnan(lr["ct_share"]):
        h.append(f'<p style="{S_P}">Last Saturday {100 - lr["ct_share"]:.0f}% of the long-dated contracts quoted '
                 f'({100 - lr["rent_share"]:.0f}% of the modelled rent, {100 - lr["row_share"]:.0f}% of the '
                 f'10–23 ET rows) were on books that did not carry ×{lr["level"]:g}; they sit out of both sides. '
                 f'The biggest: {_esc(_x1_line(lr, html=True))}.</p>')
    rows = []
    for r in rep["rows"][-4:]:
        if _isnan(r["ct_share"]):
            continue
        rows.append([_esc(r["saturday"]), f'{r["n_boosted"]} of {r["n_series"]}', f'{100 - r["ct_share"]:.0f}%',
                     f'{100 - r["row_share"]:.0f}%', f'{100 - r["rent_share"]:.0f}%',
                     _esc(", ".join(t["series"] for t in r["x1_top"][:4]))])
    if rows:
        h.append(_tbl(["Saturday", "series that carried it", "did not: contracts", "rows", "rent",
                       "biggest that did not"], rows, right={1, 2, 3, 4}))
    h.append(f'<p style="{S_NOTE}">Also outside it: rent is modelled (paid ran ~1.2× modelled); settlement P&amp;L '
             f'enters only G4 (the settled fills); the daily families (gas, diesel, rain, temperature and the '
             f'structural dailies) never take the multiplier and are the control group in the details.</p>')
    return "".join(h)


def _saturdays_html(rows: list) -> str:
    """Details: every Saturday's boosted book."""
    out = []
    for r in rows:
        ran = "–" if _isnan(r["ran"]) else f"×{_x(r['ran'])}"
        status = (f'<span style="color:{GOOD}">judged</span>' if r["judged"] and r["mature"] else
                  f'<span style="color:{AMBER}">pending</span>' if r["judged"] else
                  f'<span style="color:{AMBER}">not measured</span>' + _small(_esc(r["why"])))
        share = ("–" if _isnan(r["ct_share"]) else
                 f'{r["n_boosted"]} of {r["n_series"]}' + _small(f'{r["ct_share"]:.0f}% of contracts, '
                                                                f'{r["rent_share"]:.0f}% of rent'))
        u = r.get("usd")
        parts = lambda rent, mo: _small(f'rent ${rent:,.0f}, mark-out {_esc(_usd(mo))}')
        out.append([_esc(r["saturday"]), f'×{r["level"]:g}', ran, share,
                    _col(r["net"], True) + parts(u["rent"], u["mo"]) if u else "–",
                    _col(r["w_net"]) + parts(u["w_rent"], u["w_mo"]) if u else "–",
                    _col(r["diff"]) if u else "–",
                    (_col(r["d1"]["d_net"]) + _small(f'vs ×{r["d1"]["ref_mult"]:g}')) if r.get("d1") else "–",
                    status])
    return _tbl(["Saturday", "configured", "ran (check)", "series that carried it", "Saturday net",
                 "weekday net", "Saturday − weekday", "D1 (modelled)", ""], out, right={4, 5, 6, 7}, compact=True)


def render_html(g: pd.DataFrame, through_et: str, gate: dict = None, written: bool = False,
                stepup: dict = None, report: dict = None) -> str:
    """The email's HTML: verdict, the summary table, the step-up watch, what
    it cannot see, then the details and the column legend -- at the first of
    HTML_TIERS that keeps it under HTML_MAX_BYTES (Gmail clips at ~102 KB).
    The tiers trim only the Details' history (per-day days, each-Saturday
    rows), each with a pointer to the text part, which keeps everything; the
    tables above Details grow a row a Saturday, so the email holds itself
    under the limit instead of a one-off trim."""
    html = ""
    for days, sat_rows in HTML_TIERS:
        html = _render_html(g, through_et, gate, written, stepup, report, days, sat_rows)
        if len(html.encode("utf-8")) < HTML_MAX_BYTES:
            return html
    log(f"[SAT] ! html {len(html.encode('utf-8')):,} bytes even at the tightest tier: Gmail will clip its Details")
    return html


def _render_html(g: pd.DataFrame, through_et: str, gate: dict, written: bool, stepup: dict, report: dict,
                 days: int, sat_rows: int = None) -> str:
    """render_html at one tier: the per-day tables over the last `days` ET
    days, the each-Saturday table over the last `sat_rows` (all when None)."""
    per_day, pooled_m, base = _tables(g)
    level = report["level_last"] if report else configured_sat_level(last_saturday(through_et))
    d = datetime.strptime(through_et, "%Y-%m-%d")
    h = [f'<div style="font-family:Segoe UI,Arial,sans-serif;color:{INK};max-width:1000px">',
         f'<h2 style="margin:0 0 4px 0;font-size:18px">Saturday multiplier ×{level:g}: through {d:%a %b} {d.day} (ET)</h2>',
         f'<p style="margin:0 0 10px 0;color:{MUTED};font-size:13px">{_esc(_intro_text(through_et, html=True))}</p>']
    if report:
        # three short lines -- Verdict (the rule), Measured, Modelled -- then
        # what changed since last week
        tk = [(lab, txt) for lab, txt in report["takeaway"] if lab != "Since last week"]
        since = [txt for lab, txt in report["takeaway"] if lab == "Since last week"]
        h.append('<p style="margin:0 0 10px 0;font-size:14px;line-height:1.5">'
                 + "<br>".join((f"<b>{lab}: {_esc(txt)}</b>" if lab == "Verdict" else f"<b>{lab}:</b> {_esc(txt)}")
                               for lab, txt in tk) + "</p>")
        if since:
            h.append(f'<p style="{S_P}">Since last week: {_esc(since[0])}</p>')
        h.append(f'<h3 style="{S_H3}">The boosted book in dollars</h3>')
        h.append(_summary_html(report))
        h.append(f'<p style="{S_NOTE}">The series that carried the Saturday size, against the same series on the '
                 f'mean of their own week\'s weekdays, same hours. Rent is modelled; the 24h mark-out is the fills\' '
                 f'value a day later (+ = they gained). A Saturday runs ×{level:g} against ×1 on a weekday, so this is '
                 f'what the Saturday earned, not what the step bought: the step-up watch\'s D1 models that.</p>')
    if stepup:
        h.append(_stepup_html(stepup))
    if report:
        h.append(_cant_see_html(report))
    h.append(f'<h3 style="{S_H3};border-top:1px solid {LINE};padding-top:10px">Details</h3>')
    h.append(_html_table([], [("", [_td(_esc(label), f"{_TDL};color:{_MUTED}"),
                                    _td(_esc(value), f"{_TDL};white-space:normal")])
                              for label, value in _knob_lines(through_et, html=True)]))
    if report and report["rows"]:
        sat_list = report["rows"][-sat_rows:] if sat_rows else report["rows"]
        h.append(f'<h4 style="{S_H4}">Each Saturday, boosted book</h4>')
        if len(sat_list) < len(report["rows"]):
            h.append(f'<p style="{S_NOTE}">The last {len(sat_list)} Saturdays; every Saturday since '
                     f'{_md(report["rows"][0]["saturday"])} is in the text part of this email.</p>')
        h.append(_saturdays_html(sat_list))
    on = bool(stepup and stepup.get("status") != "OFF")
    shown_rows, shown_checks = set(), set()
    if gate:
        g_keep = _last_saturdays(gate.get("saturdays") or [])
        shown_rows = {(r["saturday"], r["block"]) for r in _recent(gate.get("rows") or [], g_keep)}
        shown_checks = {(c["saturday"], c["check"], c["detail"]) for c in _recent(gate.get("checks") or [], g_keep)}
        d1_above = (on and bool(stepup.get("dollars")) and {r["saturday"] for r in gate.get("dollars") or []}
                    <= {r["saturday"] for r in stepup["dollars"]})
        h.append(_gate_html(gate, written, d1_above))
    if on:
        # the step-up's Saturdays are units the gate re-check also judged:
        # what that table already shows is not repeated. The verdict's full
        # reason (every failed check) lives here; the section above carries
        # its count (stepup_status_line)
        keep = _last_saturdays(stepup.get("saturdays") or [])
        rows = [r for r in _recent(stepup.get("rows") or [], keep) if (r["saturday"], r["block"]) not in shown_rows]
        checks = [c for c in _recent(stepup.get("checks") or [], keep)
                  if (c["saturday"], c["check"], c["detail"]) not in shown_checks]
        h.append(f'<h4 style="{S_H4}">Step-up watch checks (×{stepup["cur_mult"]:g} Saturdays)</h4>')
        h.append(f'<p style="{S_P}">{_status_span(stepup["status"])}'
                 + (f' <span style="color:{_MUTED}">— {_esc(stepup["reason"])}</span>' if stepup.get("reason") else "")
                 + "</p>")
        if keep:
            h.append(f'<p style="{S_NOTE}">The last {len(keep)} judged Saturdays ({_span(keep)})'
                     + ("; the rates and checks the 2× gate re-check above shows for them are not repeated"
                        if len(rows) < len(_recent(stepup.get("rows") or [], keep))
                        or len(checks) < len(_recent(stepup.get("checks") or [], keep)) else "")
                     + '; every Saturday\'s are in the text part of this email.</p>')
        if rows:
            h.append(_block_rows_html(rows, fills=False))
        if checks:
            h.append(_checks_html(checks))
    if per_day.empty:
        h.append(f'<p style="{S_NOTE}">(no cycle-log rows in the window yet)</p></div>')
        return "".join(h)
    first = (d - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    span = f"{days // 7} weeks" if days % 7 == 0 and days >= 14 else f"{days} days"
    days_note = (f'The last {span} ({_md(first)}–{_md(through_et)}); every day since '
                 f'{_md(SINCE)} is in the text part of this email.' if str(per_day["et_date"].min()) < first else "")
    h.append(f'<h4 style="{S_H4}">Long-dated families, the whole group (×1 books included)</h4>')
    h.append(f'<p style="{S_NOTE}">Pooled by day type over full days since {SINCE}, with the pre-change baseline '
             f'under each row. Since November the ×1 books hold most of the group\'s contracts, so its per-contract '
             f'columns and Mult read diluted; the boosted book above is the Saturday read.</p>')
    h.append(_headline_table(pooled_m, base, "long-dated"))
    h.append(f'<h4 style="{S_H4}">Per day — long-dated</h4>')
    if days_note:
        h.append(f'<p style="{S_NOTE}">{days_note}</p>')
    h.append(_per_day_table(per_day, "long-dated", first))
    h.append(f'<h4 style="{S_H4}">Excluded daily families — no multiplier (control)</h4>')
    h.append(_headline_table(pooled_m, base, "excluded"))
    h.append(f'<h4 style="{S_H4}">Per day — excluded</h4>')
    if days_note:
        h.append(f'<p style="{S_NOTE}">{days_note}</p>')
    h.append(_per_day_table(per_day, "excluded", first))
    h.append(f'<p style="{S_NOTE}">* partial day: fewer than 20 hours logged; kept out of the pooled rows. Cents per '
             f'contract unless noted. Loss/fill only means something once Settled % is high; Mark-out 24h is the '
             f'early read.</p>')
    h.append(f'<h4 style="{S_H4}">Column legend</h4>')
    h.append(_html_table([], [("", [_td(_esc(label), f"{_TDL};font-weight:600"),
                                    _td(_esc(desc), f"{_TDL};white-space:normal;color:{MUTED}")])
                              for label, desc in LEGEND]))
    h.append("</div>")
    return "".join(h)


def last_email(through_et: str):
    """(sent ET date, subject) of the newest sent email before the Monday this
    run reports for, from its sent marker; None without one."""
    cut = (datetime.strptime(through_et, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    best = None
    for p in glob.glob(os.path.join(STATUS_DIR, "sat_tracker_sent_*.marker")):
        day = os.path.basename(p)[len("sat_tracker_sent_"):-len(".marker")]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) and day < cut and (best is None or day > best[0]):
            best = (day, p)
    if best is None:
        return None
    try:
        with open(best[1], encoding="utf-8") as f:
            return best[0], f.readline().strip()
    except OSError:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--print", action="store_true", help="build + print, no email, no marker")
    ap.add_argument("--dry", action="store_true", help="alias of --print")
    ap.add_argument("--test", action="store_true", help="email now, no sent marker")
    ap.add_argument("--through", default="", help="last ET date to include (default: yesterday ET)")
    ap.add_argument("--html-out", default="", help="also write the HTML email body to this path (with --print: a no-send preview)")
    ap.add_argument("--gate-rewrite", action="store_true",
                    help="re-evaluate the 2x gate and OVERWRITE the bot's verdict file now (by hand; any mode)")
    args = ap.parse_args()
    now_et = datetime.now(timezone.utc).astimezone(ET)
    through_et = args.through or (now_et - timedelta(days=1)).strftime("%Y-%m-%d")
    marker = os.path.join(STATUS_DIR, f"sat_tracker_sent_{now_et.strftime('%Y-%m-%d')}.marker")
    if not (args.print or args.dry or args.test) and os.path.exists(marker):
        log(f"[SAT] already sent today ({marker}); exiting")
        return 0
    first_file = (datetime.strptime(SINCE, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    log(f"[SAT] mirrored {len(_LAUNCHER_ENV)} launcher env vars; SAT_SIZE_MULT={imm.SAT_SIZE_MULT:g} exclude={EXCL}")
    fills = load_fills(first_file)
    # only the filled tickers' mids are kept: the mark-outs read nothing else
    ser, cyc, mid_tab = load_cycle_data(first_file, tickers=set(fills["ticker"]) if not fills.empty else set())
    results = load_results()
    g = build_rows(ser, cyc, mid_tab, fills, results, through_et)
    # the x2 gate: evaluated every run; the verdict file is written by the
    # scheduled run only while none exists (or by hand, --gate-rewrite)
    now_utc = datetime.now(timezone.utc)
    base = imm.SAT_SIZE_MULT
    gate, written = dict(status="PENDING", reason="", saturdays=[], rows=[], checks=[]), False
    blocks, books = None, {}
    try:
        scored = score_fills(fills, mid_tab, results) if not fills.empty else pd.DataFrame()
        # the boosted book: each Saturday's series that carried its configured size
        books = boosted_books(ser, through_et, base_mult=base)
        blocks = gate_blocks(ser, cyc, scored, through_et, books)
        gate = evaluate_gate(blocks, now_utc, through_et, base, books=books)
        try:
            gate["families"] = gate_family_table(ser, cyc, scored, gate, books=books)
        except Exception as e:                      # explanatory only; never costs the verdict
            log(f"[SAT] ! gate family table failed: {type(e).__name__}: {e}")
        on_file = os.path.exists(imm.sat_gate_path())
        if on_file and not args.gate_rewrite:
            gate["reason"] = (f"re-check only, verdict on file is not rewritten ({imm.sat_gate_summary()})"
                              + (f"; {gate['reason']}" if gate.get("reason") else ""))
        if imm.SAT_SIZE_MULT_GATED > imm.SAT_SIZE_MULT and (args.gate_rewrite or not (args.print or args.dry or args.test)):
            written = write_gate_verdict(gate, now_utc, through_et, imm.SAT_SIZE_MULT, imm.SAT_SIZE_MULT_GATED,
                                         imm.sat_gate_path(), overwrite=args.gate_rewrite)
            if written:
                imm.load_sat_gate()
                log(f"[SAT] 2x gate verdict {gate['status']} written to {imm.sat_gate_path()}: {imm.sat_gate_summary()}")
    except Exception as e:                          # the gate must never cost the weekly email
        gate = dict(status="ERROR", reason=f"{type(e).__name__}: {e}", saturdays=[], rows=[], checks=[])
        log(f"[SAT] ! 2x gate evaluation failed: {type(e).__name__}: {e}")
    # the step-up watch (report only): the step-up in force is the one the
    # bot will run next Saturday; last week's read on this measurement says
    # what changed
    stepup, prev = None, None
    try:
        if blocks is not None:
            cur = imm.gated_sat_mult(next_saturday_after(now_utc.astimezone(ET).date()))
            stepup = evaluate_stepup(blocks, now_utc, through_et, base, cur, books=books)
            prev_through = (datetime.strptime(through_et, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
            prev = evaluate_stepup(blocks, now_utc - timedelta(days=7), prev_through, base, cur, books=books)
    except Exception as e:                          # nor may the watch
        stepup = None
        log(f"[SAT] ! step-up watch failed: {type(e).__name__}: {e}")
    try:                                            # who drove each failing Saturday (explanatory only)
        if stepup and stepup.get("status") != "OFF":
            failing = sorted({c["saturday"] for c in stepup["checks"] if c["ok"] is False and c["saturday"] != "pooled"})
            stepup["drivers"] = {s: gate_family_table(ser, cyc, scored, stepup, top=3, books=books, sat=s, by="mo")
                                 for s in failing}
    except Exception as e:
        log(f"[SAT] ! step-up drivers failed: {type(e).__name__}: {e}")
    report = None
    try:
        report = build_report(blocks, books, gate, stepup, now_utc, through_et, prev, last_email(through_et))
    except Exception as e:                          # nor the summary: the details still go out
        log(f"[SAT] ! report summary failed: {type(e).__name__}: {e}")
    text = render(g, through_et, gate, written, stepup, report)
    html = render_html(g, through_et, gate, written, stepup, report)
    print(text)
    if args.html_out:
        with open(args.html_out, "w", encoding="utf-8") as f:
            f.write(html)
        log(f"[SAT] html written: {args.html_out}")
    level = report["level_last"] if report else configured_sat_level(last_saturday(through_et), base)
    subject = email_subject(through_et, level, gate, written, stepup)
    if args.print or args.dry:
        log(f"[SAT] subject (not sent): {subject}")
        return 0
    ok = imm.Alerter("IMM-SAT", live=True).send_message(text, subject=subject, html=html)
    log(f"[SAT] email {'sent' if ok else 'FAILED'}: {subject}")
    if ok and not args.test:
        with open(marker, "w") as f:
            f.write(subject + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
