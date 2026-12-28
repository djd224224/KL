#!/usr/bin/env python3
"""
imm_reward_recon.py — reconcile incentive_mm's reward ESTIMATE against the
liquidity incentives Kalshi actually CREDITED.

THE CREDIT SIDE IS READ FROM KALSHI every morning (Jack 2026-12-26: "Yes" to
"Should I set up the daily pull of real rewards?"). GET
/portfolio/credit_history (signed) lists every reward the account was paid.
pull_credits() reads the last week of it and merges the new ones into the
ledger; the 07:50 ET task ("KL imm program-history", --refresh-programs) does
that after the program refresh, then rewrites the calibration. Checked against
the pasted statements on 12/26: all 37,819 credits to 12/06 match, row for row.
Off: IMM_RECON_CREDIT_PULL=0.

THE FALLBACK is the account statement, the only source until 12/26 (no credits
endpoint existed on 2026-08-03, 8 paths tried). Since 2026-10-15 the UI lists
rewards in a paginated dialog with event titles, not tickers, so select-all +
paste no longer works. Instead, open kalshi.com/incentives in Chrome and run
run-logs/incentive-mm/report_tools/kalshi_rewards_export.js, or its bookmarklet
(that folder's README.md has the steps). It reads every credit from the page's
own state and downloads <M.D.YY>.txt (ET date) in the old paste's format, 4
lines per credit, for --statement:

    Liquidity Incentive for event <EVENT_TICKER>
    <Mon D, YYYY>
    $<amount>
    Liquidity

Credits are appended to a permanent ledger (reward_credits.csv) so each new
pull or statement only has to overlap the last one; reading the same rows
again is a no-op. The estimate side is rebuilt from the bot's own cycle logs, whose rows
carry the two terms of the accrual integral (est_frac and pool_per_day) at
every full cycle, so a market's estimated reward is reproduced exactly rather
than trusted from a running counter.

WHAT THIS EXISTS TO CATCH (all three were live errors found on 2026-08-04 when
the first full statement was reconciled):

  1. A per-market payout FLOOR of exactly $1.00. Across all 2,720 LIQUIDITY
     credits the smallest is $1.00 and not one falls below it (volume
     incentives are a different program and are not floored); "one credit per market
     clearing $1" predicted the actual per-event credit count exactly on 94 of
     99 clean-window events. ~30% of the markets the bot quotes never clear it
     and pay nothing.
  2. Double-counted snapshot exclusion. The accrual multiplied the rate by a
     coverage EMA even though excluded snapshots already score 0.0, costing
     ~7% of the estimate.
  3. Attribution. Kalshi pays the ACCOUNT, not a strategy — MLB/fight/mention
     credits belong to the other bots on this key, and credits predate IMM.
     Comparing an account-level statement total to an IMM-only estimate is
     what produced the fictional "$1,500 of non-IMM reward" figure.

The floor is per market PER PROGRAM PERIOD (2026-09-27, Jack: "The $1 minimum
payout is applied to each market's whole history rather than per program
period ... fix this"). A period is one incentive-program record, with
overlapping records on a market merged into one paying stretch -- the same
rule incentive_mm's own per-period floor uses (fetch_programs). A market
re-listed for a fresh period starts again from $0, so four $0.60 periods pay
nothing, where the lifetime test counted $2.40. The accrual is rebuilt by UTC
hour (rebuild_hourly) and split at each period's start and end; a market with
no program metadata keeps the lifetime test. IMM_RECON_FLOOR_PER_PERIOD=0
restores the lifetime test everywhere.

"Settled" is judged against the LEDGER as well as the clock (2026-10-02):
the ledger holds nothing past its last pull, so a program that ended after
it reads $0 credited however Kalshi has paid it. An event enters the
calibration only once its program ended IMM_RECON_CREDIT_LAG_DAYS (default
1) days before the ledger's latest credit_date (ET dates); later ones wait
for the next pull.

PAID AGAINST ESTIMATED, PERIOD BY PERIOD (2026-12-26): the calibration's
`recent` block. Kalshi pays a period the ET morning after its last day (877 of
902 events with one period end, 11/24-12/26), so each day's credits are held
against the periods that ended the day before. A day's pay beside the same
day's accrual mixes in periods still running.

Usage:
    python imm_reward_recon.py --refresh-programs   # the daily job: the programs, then
                                                    # the credits and the calibration
    python imm_reward_recon.py --pull-credits       # the credits only
    python imm_reward_recon.py --statement "C:/Users/jackd/Downloads/10.15.26.txt"
    python imm_reward_recon.py --report
    python imm_reward_recon.py --report --since 2026-08-01T19:13
"""

import argparse
import csv
import glob
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

# Cycle logs older than 35 days are gzip-compressed in place by
# imm_log_retention.py (R-261124-03): list and open them through imm_logfiles,
# or a compressed day silently drops out of every estimate.
import imm_logfiles  # noqa: E402
import payout_floor  # noqa: E402

STATUS_DIR = os.environ.get(
    "IMM_STATUS_DIR",
    os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "run-logs", "incentive-mm"))
LEDGER_PATH = os.path.join(STATUS_DIR, "reward_credits.csv")
CALIB_PATH = os.path.join(STATUS_DIR, "reward_calibration.json")
PROGRAM_CACHE = os.path.join(STATUS_DIR, "reward_programs.json")
EST_CACHE = os.path.join(STATUS_DIR, "reward_est_cache.json")
# the same accrual bucketed by UTC hour, for the per-period floor
HOURLY_CACHE = os.path.join(STATUS_DIR, "reward_est_hourly_cache.json")
FLOOR_PER_PERIOD = os.environ.get("IMM_RECON_FLOOR_PER_PERIOD", "1") == "1"
# A caller that caps the estimate side at a statement date (the rewards
# report) sets this so the hourly accrual stops at the same file ("YYYY-MM-DD")
HOURLY_MAX_DATE = None
# Per-market floor detail from the last reconcile(): ticker -> {"total",
# "paid", "periods" [accrual per period], "outside", "paid_periods"}.
LAST_FLOOR_DETAIL = {}
# What the last reconcile() expects Kalshi to have paid inside recent_window():
# (event, pay date) -> [estimate, market-periods], recent_pay's estimate side.
LAST_DUE = {}

# The bot's first live day. Credits dated before this cannot be IMM's, and the
# digest must not count them (Jack 2026-08-04).
IMM_INCEPTION = "2026-07-12"
# The post-amendment estimator (reference scoring, atref ladders) shipped here.
# Estimates from before it are modelling the PRE-7/30 program rules against
# post-7/30 payouts, so they calibrate nothing — every "the estimator runs 30%
# low on temp" style conclusion drawn across this boundary is an artifact.
AMENDMENT_CUTOVER = "2026-08-01T19:13"
# Kalshi pays nothing below this per market per program period (measured).
# A period the $0.01 minimum covers (payout_floor.py, dormant until Kalshi's
# date is set) is floored by the Reward Day instead: payout_floor.pay_units.
PAYOUT_FLOOR = 1.00

# The daily pull (pull_credits). 0 = the ledger grows only by --statement.
CREDIT_PULL = os.environ.get("IMM_RECON_CREDIT_PULL", "1") != "0"
CREDIT_PULL_OVERLAP_DAYS = 7      # re-read this far behind the ledger's last date
CREDIT_PULL_LIMIT = 1000          # Kalshi's page maximum
CREDIT_PULL_MAX_PAGES = 500       # 10x the whole history on 12/26 (49 pages)
CREDIT_REASON_RE = re.compile(
    r"^(Liquidity|Volume) Incentive for (?:event|market)\s+(\S+)\s*$")
# Days of credits the calibration's `recent` block covers (4 whole weeks)
RECENT_DAYS = 28
# The same comparison over shorter stretches, totals only, for the dashboard's
# scoreboard (Jack 2026-12-28: "Build all", to "put Kalshi's credited dollars
# for the last settled period beside the estimate for the same period"): the
# newest pay day and the last week. One day is all edge (a credit that posts a
# day late moves it), so it is read beside the week and the 28 days.
RECENT_SHORT_DAYS = (1, 7)

TITLE_RE = re.compile(r"^(?:Liquidity|Volume) Incentive for (?:event|market)\s+(.+?)\s*$")
DATE_RE = re.compile(r"^([A-Z][a-z]{2})\s+(\d{1,2}),\s+(\d{4})$")
AMT_RE = re.compile(r"^\$([0-9,]+(?:\.\d+)?)$")


def log(msg):
    print(msg, flush=True)


# Market ticker -> event ticker (Jack 2026-11-15: "Yes, fix recon"). Most
# market tickers are SERIES-EVENT-STRIKE, but the Nov 2026 election waves list
# 4-part markets under 3-part events: KXSENATENOM-SCD-28-BBRO belongs to
# KXSENATENOM-SCD-28. The old rule (always the first two parts) filed their
# accrual under a phantom KXSENATENOM-SCD that is never credited. On the
# 11.15.26 statement that put $8.8k of IMM credits under "not IMM's" and
# $4.7k of phantom estimate into "still owed" ($9,206 instead of $4,505).
# No fixed rule fits every series: some 4-part markets DO belong to a 2-part
# event, where the strike itself has a dash (KXSPAINMOV-26NOV29,
# KXBRPRES2MOVD-BRPRES26LULA, the *OUTPERFORMRCP-26NOV03 markets: $1.1k
# credited). Kalshi's program rows carry no event ticker either. So a 4+ part
# ticker takes the LONGEST prefix that is a known event (credited in the
# ledger, or registered by a caller via add_known_events), and otherwise
# incentive_mm's rule (drop the last part: IncentiveMarketMaker._event_of),
# which fit 765 of the 981 affected events against 79 of 848 for the old
# rule. Tickers of up to three parts keep the old rule.
_LEDGER_EVENTS = None        # credited event tickers; None = load on first use
_EXTRA_EVENTS = set()


def add_known_events(events):
    """Register event tickers known from elsewhere (settlement records, live
    positions) so event_of can join a 4+ part market to them."""
    _EXTRA_EVENTS.update(e for e in events if e)


def _note_ledger(ledger):
    """Use this ledger's events for event_of (reconcile passes its own)."""
    global _LEDGER_EVENTS
    _LEDGER_EVENTS = {r[1] for r in ledger}


def _known_events():
    global _LEDGER_EVENTS
    if _LEDGER_EVENTS is None:
        try:
            _LEDGER_EVENTS = {r[1] for r in load_ledger()}
        except (OSError, ValueError, KeyError):
            _LEDGER_EVENTS = set()
    return _LEDGER_EVENTS


def event_of(ticker):
    """Market ticker -> event ticker; credits are reported per event. See the
    note above: up to three parts, the first two; past that, the longest
    known-event prefix, else all but the last part."""
    parts = ticker.split("-")
    if len(parts) <= 3:
        return "-".join(parts[:2]) if len(parts) >= 2 else ticker
    known = _known_events()
    for k in range(len(parts) - 1, 1, -1):
        e = "-".join(parts[:k])
        if e in known or e in _EXTRA_EVENTS:
            return e
    return "-".join(parts[:-1])


def series_of(ticker):
    return ticker.split("-")[0]


def reward_family(series):
    """Coarse family for calibration. Deliberately groups by PROGRAM SHAPE
    rather than subject: what determines whether a family can be calibrated at
    all is how fast its programs end and pay. Hourly temp settles inside the
    hour and is measurable the next day; a 5-day earnings-mention program is
    unmeasurable until it ends."""
    if series.startswith("KXTEMP"):
        return "TEMP (hourly)"
    if series.startswith("KXEARNINGSMENTION"):
        return "EARNINGS-MENTION"
    if series.startswith("KXRAIN"):
        return "RAIN"
    if series.startswith("KXDIESEL") or series.startswith("KXAAAGAS"):
        return "GAS/DIESEL"
    if "MENTION" in series:
        return "OTHER MENTION"
    return "OTHER (company/econ/crypto)"


# ----------------------------------------------------------------------------
# Statement parsing + the permanent credit ledger
# ----------------------------------------------------------------------------

def parse_statement(path):
    """[(credit_date, event_ticker, amount, kind)] from a Kalshi UI paste.

    Tolerant by construction: the header lines (month total, 'Lifetime
    rewards', the bare dollar figures under them) and any trailing junk are
    skipped, and a record is only emitted when the date and amount lines both
    parse. Anything that looks like a credit but does NOT parse is returned
    separately so a UI format change surfaces as a loud count instead of a
    silently short ledger."""
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        lines = [ln.strip() for ln in f.read().splitlines()]
    rows, bad = [], []
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        m = TITLE_RE.match(ln) if ln else None
        if not m:
            i += 1
            continue
        ev = m.group(1)
        buf, j = [], i + 1
        while j < n and len(buf) < 3:
            if lines[j]:
                buf.append(lines[j])
            j += 1
        if len(buf) == 3 and DATE_RE.match(buf[0]) and AMT_RE.match(buf[1]):
            d = datetime.strptime(buf[0], "%b %d, %Y").date().isoformat()
            amt = float(AMT_RE.match(buf[1]).group(1).replace(",", ""))
            rows.append((d, ev, amt, buf[2]))
            i = j
        else:
            bad.append((i + 1, ln))
            i += 1
    return rows, bad


def statement_totals(path):
    """The 'Lifetime rewards' / month figures the UI prints above the list, so
    the ledger can be checked against Kalshi's own arithmetic."""
    out = {}
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
    for i, ln in enumerate(lines[:12]):
        if re.match(r"^[A-Z][a-z]{2}\s+\d{4}$", ln) and i + 1 < len(lines):
            m = AMT_RE.match(lines[i + 1])
            if m:
                out["month"] = (ln, float(m.group(1).replace(",", "")))
        if ln.lower().startswith("lifetime reward") and i + 1 < len(lines):
            m = AMT_RE.match(lines[i + 1])
            if m:
                out["lifetime"] = float(m.group(1).replace(",", ""))
    return out


def load_ledger():
    if not os.path.exists(LEDGER_PATH):
        return []
    with open(LEDGER_PATH, newline="", encoding="utf-8") as f:
        return [(r["credit_date"], r["event_ticker"], float(r["amount"]),
                 r.get("kind") or "Liquidity") for r in csv.DictReader(f)]


def merge_ledger(existing, incoming):
    """Union as a MULTISET keyed on (date, event, amount, kind).

    Credits carry no id and an event legitimately receives several identical
    amounts on the same day (one per market), so plain set-dedup would delete
    real money. Taking the per-key MAX of the two counts makes re-pasting an
    overlapping statement idempotent while still admitting a genuinely new
    duplicate that a later statement reveals."""
    old, new = Counter(existing), Counter(incoming)
    merged = Counter()
    for key in set(old) | set(new):
        merged[key] = max(old[key], new[key])
    added = sum((merged - old).values())
    return sorted(merged.elements(), reverse=True), added


def write_ledger(rows):
    os.makedirs(STATUS_DIR, exist_ok=True)
    tmp = LEDGER_PATH + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["credit_date", "event_ticker", "amount", "kind"])
        w.writerows(rows)
    os.replace(tmp, LEDGER_PATH)
    _note_ledger(rows)            # event_of joins to the events just written


# ----------------------------------------------------------------------------
# The credits, read from Kalshi
# ----------------------------------------------------------------------------

class CreditPullError(RuntimeError):
    """The pull could not be trusted: the ledger is left as it was."""


def _et_zone():
    import pytz
    return pytz.timezone("America/New_York")


def fetch_credits(min_ts=None, get=None):
    """Every row of GET /portfolio/credit_history from `min_ts` (epoch seconds,
    inclusive) on, read to the end of the list. The list runs newest first, so
    a read that stops early would leave a hole behind the newest credits that
    no later pull looks for: a page that fails, the page guard, a repeated
    cursor or a row with no id raises, and nothing is merged."""
    if get is None:
        import kalshi_reads
        get = kalshi_reads.kalshi_get
    rows, seen, cursors, cursor = [], set(), set(), None
    for _page in range(CREDIT_PULL_MAX_PAGES):
        params = {"limit": CREDIT_PULL_LIMIT}
        if min_ts is not None:
            params["min_ts"] = int(min_ts)
        if cursor:
            params["cursor"] = cursor
        js = get("/portfolio/credit_history", params)
        page = js.get("credits") if isinstance(js, dict) else None
        if not isinstance(page, list):
            raise CreditPullError(f"credit_history: no `credits` list in the answer ({str(js)[:120]})")
        for r in page:
            cid = r.get("credit_id")
            if not cid:
                raise CreditPullError(f"credit_history: a credit without an id ({str(r)[:120]})")
            if cid not in seen:          # a row that slid onto the next page
                seen.add(cid)
                rows.append(r)
        cursor = js.get("cursor")
        if not cursor:
            return rows
        if cursor in cursors:
            raise CreditPullError("credit_history: the cursor repeated")
        cursors.add(cursor)
    raise CreditPullError(f"credit_history: still going after {CREDIT_PULL_MAX_PAGES} pages")


def credit_rows(credits):
    """(ledger rows, Counter of what was left out and why) from the API's
    credits. The ledger holds rewards PAID: type `incentive`, status `applied`,
    dated in New York as the statement dates them (31 of 37,819 differ in UTC).
    Refunds, interest and one-off credits are not rewards."""
    et = _et_zone()
    rows, left = [], Counter()
    for r in credits:
        if r.get("type") != "incentive":
            left[f"type {r.get('type')}"] += 1
            continue
        if r.get("status") != "applied":
            left[f"incentive, status {r.get('status')}"] += 1
            continue
        m = CREDIT_REASON_RE.match(r.get("reason") or "")
        if not m:
            left[f"incentive, reason not a reward's: {str(r.get('reason'))[:60]}"] += 1
            continue
        t = datetime.fromisoformat(str(r["created_time"]).replace("Z", "+00:00"))
        rows.append((t.astimezone(et).date().isoformat(), m.group(2),
                     float(r["amount_dollars"]), m.group(1)))
    return rows, left


def pull_credits(get=None):
    """Read the credits since CREDIT_PULL_OVERLAP_DAYS before the ledger's last
    date (the whole history for an empty ledger) and merge them in. Returns the
    count added.

    THE OVERLAP IS THE CHECK: every ledger row on a day the pull covers must be
    among the rows Kalshi returned. One that is not means the two no longer
    describe a credit the same way (its date, its amount, its title), and
    merging would count that money twice: CreditPullError, nothing written."""
    ledger = load_ledger()
    since, min_ts = None, None
    if ledger:
        day = (datetime.strptime(max(r[0] for r in ledger), "%Y-%m-%d")
               - timedelta(days=CREDIT_PULL_OVERLAP_DAYS))
        min_ts = _et_zone().localize(day).timestamp()
        since = day.date().isoformat()
    rows, left = credit_rows(fetch_credits(min_ts, get=get))
    if since:
        lost = Counter(r for r in ledger if r[0] >= since) - Counter(rows)
        if lost:
            raise CreditPullError(
                f"{sum(lost.values())} ledger credits since {since} "
                f"(${sum(k[2] * n for k, n in lost.items()):,.2f}) are not in Kalshi's list, "
                f"e.g. {sorted(lost)[0]}: nothing written")
    merged, added = merge_ledger(ledger, rows)
    if added:
        write_ledger(merged)
    new = Counter(merged) - Counter(ledger)
    log(f"credits: {len(rows)} read from Kalshi "
        + (f"since {since}" if since else "(the whole history)")
        + f", {added} new (${sum(k[2] * n for k, n in new.items()):,.2f}); "
        f"ledger {len(merged)} credits through {max((r[0] for r in merged), default='-')}")
    for why, n in sorted(left.items()):
        log(f"  left out: {n} x {why}")
    return added


# ----------------------------------------------------------------------------
# Estimate side: replay the cycle logs
# ----------------------------------------------------------------------------

# One read of a day file serves both caches: rebuild_hourly leaves its per-market
# totals here, {path: (sig, markets)}, and the next rebuild_estimates takes them.
_SCANNED = {}
_CACHE_DAY_KEY = re.compile(r'"(cycle_log_\d{4}-\d{2}-\d{2}\.csv)"\s*:\s*')


def _hourly_text():
    try:
        with open(HOURLY_CACHE, encoding="utf-8") as f:
            return f.read()
    except (OSError, ValueError):
        return ""


def _hourly_days(txt, want=None):
    """(file key, entry, its start and end in `txt`) for each day of the hourly
    cache's text, decoded one at a time: decoded whole, the file took 0.9 GB on
    12/26. A cut or damaged file gives the days before the damage. `want`
    limits which days are decoded into an entry (the rest are skipped)."""
    dec, pos = json.JSONDecoder(), 0
    while True:
        m = _CACHE_DAY_KEY.search(txt, pos)
        if not m:
            return
        if want is not None and m.group(1) not in want:
            pos = m.end()
            continue
        try:
            entry, end = dec.raw_decode(txt, m.end())
        except ValueError:
            return
        if isinstance(entry, dict) and isinstance(entry.get("markets"), dict):
            yield m.group(1), entry, m.end(), end
        pos = end


def _estimates_from_hours(markets):
    """A day's rebuild_estimates entry made from its hourly one, so the day's
    log (0.9 GB in late December) is not read again: the same accrual summed,
    first and last to the hour. cycles and two_sided are not known (0)."""
    out = {}
    for t, hs in markets.items():
        if hs:
            ks = [int(h) for h in hs]
            out[t] = [sum(hs.values()), min(ks) * 3600.0, (max(ks) + 1) * 3600.0, 0, 0]
    return out


def rebuild_estimates(max_dt=900.0):
    """{market_ticker: {est, first, last, cycles, two_sided}} from the cycle
    logs, cached per source file so a rerun costs seconds instead of minutes.

    Reproduces the bot's accrual exactly: only FULL cycles are logged, every
    row in a cycle shares one timestamp, and the accrual integrates
    `est_frac x pool_per_day` over the gap since the previous cycle. `max_dt`
    caps that gap so a restart or outage cannot bill a market for hours it
    was not quoted in."""
    cache = {}
    if os.path.exists(EST_CACHE):
        try:
            with open(EST_CACHE, encoding="utf-8") as f:
                cache = json.load(f)
        except (OSError, ValueError):
            cache = {}
    # plain or .gz; the cache keys stay on the plain name and the sig is the
    # original bytes', so a compressed day reuses its cached entry
    files = imm_logfiles.day_files(STATUS_DIR, "cycle_log", "csv")
    out = defaultdict(lambda: {"est": 0.0, "first": None, "last": None,
                               "cycles": 0, "two_sided": 0})
    sigs = {imm_logfiles.plain_name(p): imm_logfiles.sig(p) for _day, p in files}
    # A day this run has read, or the hourly cache holds, is not read again
    for _day, path in files:
        key, had = imm_logfiles.plain_name(path), _SCANNED.get(path)
        if had and (cache.get(key) or {}).get("sig") != sigs[key]:
            cache[key] = {"sig": had[0], "markets": had[1]}
            sigs[key] = had[0]         # today's log has grown since: next run's
    _SCANNED.clear()
    behind = {k for k, s in sigs.items() if (cache.get(k) or {}).get("sig") != s}
    if behind:
        for key, day, _a, _b in _hourly_days(_hourly_text(), want=behind):
            if day.get("sig") == sigs[key]:
                cache[key] = {"sig": sigs[key], "markets": _estimates_from_hours(day["markets"])}
    for _day, path in files:
        key = imm_logfiles.plain_name(path)
        sig = sigs[key]
        entry = cache.get(key)
        if not entry or entry.get("sig") != sig:
            entry = {"sig": sig, "markets": _scan_cycle_log(path, max_dt)}
            cache[key] = entry
            log(f"  scanned {key} ({imm_logfiles.orig_size(path) / 1e6:.0f} MB)")
        for t, v in entry["markets"].items():
            d = out[t]
            d["est"] += v[0]
            d["cycles"] += v[3]
            d["two_sided"] += v[4]
            d["first"] = v[1] if d["first"] is None else min(d["first"], v[1])
            d["last"] = v[2] if d["last"] is None else max(d["last"], v[2])
    try:
        os.makedirs(STATUS_DIR, exist_ok=True)
        tmp = EST_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(tmp, EST_CACHE)
    except OSError as e:
        log(f"  ! estimate cache write failed: {e}")
    return dict(out)


def _scan_cycle_log(path, max_dt, hourly=None):
    """{ticker: [est, first_ts, last_ts, cycles, two_sided]} for one day file.
    When `hourly` is a dict it is also filled with {ticker: {utc_hour_index:
    est}} -- the same accrual, bucketed by the hour of the cycle it lands on.

    NOTE the cross-file seam: the first cycle of a day gets no dt because the
    previous cycle lives in yesterday's file. That drops one ~30s interval per
    day (<0.1% of a day's accrual) and is deliberate — carrying state across
    files would break the per-file caching that makes reruns cheap."""
    res = defaultdict(lambda: [0.0, None, None, 0, 0])
    prev_ts = cur_ts = stamp = None
    batch = []

    def flush(ts, rows, dt):
        dt_days = dt / 86400.0
        hour = int(ts // 3600) if hourly is not None else None
        for tkr, frac, sides, pool in rows:
            r = res[tkr]
            r[0] += frac * pool * dt_days
            if hourly is not None:
                hb = hourly.setdefault(tkr, {})
                hb[hour] = hb.get(hour, 0.0) + frac * pool * dt_days
            r[1] = ts if r[1] is None else min(r[1], ts)
            r[2] = ts if r[2] is None else max(r[2], ts)
            r[3] += 1
            r[4] += 1 if sides == 2 else 0

    with imm_logfiles.open_text(path, newline="", encoding="utf-8", errors="replace") as f:
        rdr = csv.reader(f)
        next(rdr, None)
        for row in rdr:
            if len(row) < 13 or row[0] == "ts":
                continue
            try:
                if row[0] != stamp:       # a cycle's rows share one time: read it once
                    ts = datetime.strptime(row[0], "%Y-%m-%dT%H:%M:%SZ").replace(
                        tzinfo=timezone.utc).timestamp()
                    stamp = row[0]
                tkr, frac, sides, pool = row[1], float(row[7]), int(row[8]), float(row[11])
            except (ValueError, IndexError):
                continue
            if cur_ts is None:
                cur_ts = ts
            elif ts != cur_ts:
                if prev_ts:
                    dt = min(cur_ts - prev_ts, max_dt)
                    if dt > 0:
                        flush(cur_ts, batch, dt)
                prev_ts, cur_ts, batch = cur_ts, ts, []
            batch.append((tkr, frac, sides, pool))
    if batch and prev_ts:
        dt = min(cur_ts - prev_ts, max_dt)
        if dt > 0:
            flush(cur_ts, batch, dt)
    return {t: v for t, v in res.items()}


def rebuild_hourly(max_dt=900.0, max_date=None, read_to=None):
    """{market_ticker: {utc_hour_index: est}} -- rebuild_estimates' accrual
    bucketed by UTC hour, so it can be split at program PERIOD boundaries.
    Cached per source file on the same size:mtime signature (a full rebuild
    reads every cycle log, ~10s per 100 MB; after that only changed files).
    `max_date` ("YYYY-MM-DD") leaves later day files out of the result.
    `read_to` (epoch seconds): the newest log, which the bot is still writing,
    is not read again when the cache already holds it to that instant."""
    files = {}                   # send_comp_lead_monitor reads these keys
    for _day, path in imm_logfiles.day_files(STATUS_DIR, "cycle_log", "csv"):
        files[imm_logfiles.plain_name(path)] = (path, imm_logfiles.sig(path))
    out = defaultdict(lambda: defaultdict(float))

    def add(key, markets):
        m = re.match(r"cycle_log_(\d{4}-\d{2}-\d{2})\.csv$", key)
        if max_date and m and m.group(1) > max_date:
            return
        for t, hs in markets.items():
            d = out[t]
            for h, v in hs.items():
                d[int(h)] += v

    txt = _hourly_text()
    keep, fresh = {}, {}         # what goes back to the file: text spans, new entries
    for key, entry, a, b in _hourly_days(txt):
        if key in files and entry.get("sig") != files[key][1]:
            if not (read_to and key == max(files) and read_to <= 3600 * max(
                    (int(h) for hs in entry["markets"].values() for h in hs), default=0)):
                continue         # its log has changed: read again below
            _SCANNED[files[key][0]] = (entry.get("sig"), _estimates_from_hours(entry["markets"]))
        keep[key] = (a, b)
        if key in files:
            add(key, entry["markets"])
    for key, (path, sig) in files.items():
        if key in keep:
            continue
        hourly = {}
        _SCANNED[path] = (sig, _scan_cycle_log(path, max_dt, hourly=hourly))
        fresh[key] = {"sig": sig, "markets": {
            t: {str(h): round(v, 6) for h, v in hs.items() if v > 0}
            for t, hs in hourly.items()}}
        add(key, fresh[key]["markets"])
        log(f"  scanned {key} by hour ({imm_logfiles.orig_size(path) / 1e6:.0f} MB)")
    if fresh:
        try:
            tmp = HOURLY_CACHE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                sep = "{"
                for key in sorted(set(keep) | set(fresh)):
                    f.write(f"{sep}{json.dumps(key)}:")
                    if key in fresh:
                        json.dump(fresh[key], f, separators=(",", ":"))
                    else:
                        f.write(txt[keep[key][0]:keep[key][1]])
                    sep = ","
                f.write("}")
            os.replace(tmp, HOURLY_CACHE)
        except OSError as e:
            log(f"  ! hourly cache write failed: {e}")
    return {t: dict(hs) for t, hs in out.items()}


def merge_periods(records):
    """[(start_iso, end_iso, paid), ...] -> sorted [[start, end, paid], ...]
    with OVERLAPPING records merged into one paying stretch (incentive_mm's
    fetch_programs rule). A record that starts exactly where another ends is
    a NEW period -- that is how Kalshi re-lists a market."""
    iv = sorted((str(a), str(b), bool(p)) for a, b, p in records
                if a and b and str(a) < str(b))
    out = []
    for a, b, p in iv:
        if out and a < out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
            out[-1][2] = out[-1][2] or p
        else:
            out.append([a, b, p])
    return out


def _reward_num(r):
    """A program's period_reward as a number (1e-4 $), or None if it has none."""
    if r is None or isinstance(r, bool):
        return None
    if isinstance(r, (int, float)):
        return r
    try:
        return float(r)
    except (TypeError, ValueError):
        return None


def merge_period_rewards(programs):
    """[(start_iso, end_iso, period_reward), ...], one per liquidity PROGRAM ->
    (spans, rewards). spans are merge_periods' [start, end] for the same
    windows, merged the same way; rewards[i] is the period_reward summed over
    the programs merged into span i (overlapping programs on one market pay
    together: incentive_mm.fetch_programs adds their $/day), in the API's
    1e-4 $, or None when one of them has no reward."""
    iv = sorted(((str(a), str(b), r) for a, b, r in programs
                 if a and b and str(a) < str(b)), key=lambda x: (x[0], x[1]))
    spans, rewards = [], []
    for a, b, r in iv:
        r = _reward_num(r)
        if spans and a < spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], b)
            rewards[-1] = None if rewards[-1] is None or r is None else rewards[-1] + r
        else:
            spans.append([a, b])
            rewards.append(r)
    return spans, rewards


def split_by_period(hours, periods):
    """Split a market's hourly accrual {hour_index: est} across its periods
    [(start_ts, end_ts), ...] (sorted, non-overlapping, epoch seconds). The
    accrual only runs while a program pays, so an hour a period only PARTLY
    covers belongs to the period(s) that cover it, apportioned between them
    by overlap when it straddles a re-listing. Only an hour no known period
    touches is "outside" (a gap in the program metadata). Splitting a
    boundary hour by clock time instead leaked a spurious sub-$1 fragment
    out of 6,469 markets' first and last hours, which the floor then threw
    away ($424 of accrual on the 9/27 data).
    Returns (accrual per period, accrual inside no known period)."""
    per = [0.0] * len(periods)
    outside = 0.0
    for h, v in hours.items():
        h0 = h * 3600.0
        h1 = h0 + 3600.0
        ovs = [(i, min(h1, b) - max(h0, a)) for i, (a, b) in enumerate(periods)]
        ovs = [(i, ov) for i, ov in ovs if ov > 0]
        covered = sum(ov for _i, ov in ovs)
        if covered <= 0:
            outside += v
            continue
        for i, ov in ovs:
            per[i] += v * ov / covered
    return per, outside


def floored_accrual(total, hours, periods, floor=PAYOUT_FLOOR):
    """(what Kalshi would pay, paid market-periods, per-period accruals,
    accrual outside any period) for one market's modelled accrual: the floor
    per PROGRAM PERIOD, and per Reward Day (24 h from the period's start, each
    rounded down to the cent) in a period under the $0.01 minimum; the paid
    count is then of days. Without periods or hourly data the whole accrual is
    one period (the lifetime test). Accrual that falls in no known period (a
    gap in the program metadata) is floored as one more period of its own."""
    if not FLOOR_PER_PERIOD or not periods or not hours:
        return (total if total >= floor else 0.0), (1 if total >= floor else 0), [total], 0.0
    units = payout_floor.pay_units(periods, floor)
    accs, outside = split_by_period(hours, [(a, b) for _i, a, b, _f, _d in units])
    per, paid, n = [0.0] * len(periods), 0.0, 0
    for (i, _a, _b, least, daily), acc in zip(units, accs):
        per[i] += acc
        got = payout_floor.paid(acc, least, daily)
        if got >= least:
            paid += got
            n += 1
    if outside >= floor:
        paid += outside
        n += 1
    return paid, n, per, outside


# ----------------------------------------------------------------------------
# Program metadata (paid_out + period), needed to tell "not paid" from
# "not paid YET" — a long-dated program simply has not settled.
# ----------------------------------------------------------------------------

# THE PROGRAM READ GOES TO THE END OF KALSHI'S LIST (2026-12-05). Each status
# was read for at most 200 pages of 1,000 (80 before 09/27). The None and
# settled reads stopped at exactly 200,000 rows on every run since at least
# 10/03. The lists come back roughly newest first, so reward_programs.json
# never held a program that started before ~09/26: 124 of five series' 401
# programs on 12/05, 88 of their 184 markets missing entirely. The log said
# "200000 rows" and nothing flagged it. Now:
# - every status is read until its list ends; PROGRAM_MAX_PAGES only guards
#   against a list that never ends, and reaching it is a failed read;
# - a page that fails is tried PROGRAM_PAGE_TRIES times in all,
#   PROGRAM_PAGE_RETRY_SECS apart, on top of the client's own retries;
# - a failed read (a page that keeps failing, a repeated cursor, the cap)
#   writes NOTHING: the last complete file and the program history stay, and
#   the log says FAILED, which the daily review's task-log scan reads.
# Pages are paced PROGRAM_PAGE_PACE_SECS apart: the read spends the account's
# read budget, which every live bot shares (kalshi_reads paces the same way).
# The statuses: no status returns EVERY program. Read in full on 12/05 it was
# 451,281 programs in 452 pages, and the active (8,129), closed (28,555) and
# upcoming (1,373) lists were all inside it, id for id. "settled" is not a
# status Kalshi filters on: it returned the same 451,281 programs again, so
# it is no longer read (452 pages a day). active and closed stay, 38 pages,
# in case the unfiltered list ever leaves a status out.
PROGRAM_MAX_PAGES = max(1, int(os.environ.get("IMM_PROGRAM_MAX_PAGES", "2000")))
PROGRAM_PAGE_TRIES = 4
PROGRAM_PAGE_RETRY_SECS = 30.0
PROGRAM_PAGE_PACE_SECS = float(os.environ.get("IMM_PROGRAM_PAGE_PACE_SECS", "0.25"))
PROGRAM_STATUSES = (None, "active", "closed")


def _program_page(client, params):
    """One page of GET /incentive_programs, tried PROGRAM_PAGE_TRIES times."""
    for attempt in range(PROGRAM_PAGE_TRIES):
        try:
            return client.get("/incentive_programs", params=params)
        except Exception:
            if attempt + 1 == PROGRAM_PAGE_TRIES:
                raise
            time.sleep(PROGRAM_PAGE_RETRY_SECS)


def refresh_programs():
    """Write PROGRAM_CACHE (reward_programs.json): one record a market,
    {"start", "end", "paid", "reward", "periods", "period_rewards"}.
    - start / end / paid: the market's whole program window; paid if any was.
    - reward: the period_reward of the FIRST program read for the market,
      whichever program that was. Kept as it always was.
    - periods: [[start, end, paid], ...], every liquidity period, overlaps merged.
    - period_rewards (2026-12-05): each period's OWN period_reward (1e-4 $),
      aligned with periods: programs merged into one period are summed, None
      where one has no reward. On 12/05 every period of
      KXTOURCANCEL-LOOP-12DEC26-T10 read the market's one reward, 1,700,000
      ($170, its December program); every earlier week paid $100 or $85.
    Written only from a COMPLETE read, every status's list to its end; a
    failed read leaves the last file and program history and returns None.
    Returns the number of markets written.
    Memory (2026-12-05): the complete list is ~350k markets. Built as one dict
    of record dicts, as the file used to be, it needs ~600 MB (modelled) on a
    box that often has ~550 MB free. So each market is held as one short list
    and the file is written a market at a time: the same bytes json.dump wrote
    from that dict (test_imm_reward_recon checks it)."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import incentive_mm as imm
    client = imm.build_client()
    # ticker -> [start, end, paid, reward, rows], markets in the order first read.
    # start / end / paid widen over every program read; reward stays the first's.
    # rows: every liquidity program read with both dates, in read order, as
    # (program key, start, end, period_reward, paid). The status reads return
    # many of the same programs; the rows are folded below by window and key.
    markets = {}
    same = {}                        # one object for each repeated date or reward

    def one(v):
        return same.setdefault(v, v) if type(v) in (str, int) else v

    failed = None
    for status in PROGRAM_STATUSES:
        cursor, got, seen = None, 0, set()
        for page in range(1, PROGRAM_MAX_PAGES + 1):
            params = {"limit": 1000}
            if status:
                params["status"] = status
            if cursor:
                params["cursor"] = cursor
            if page > 1:
                time.sleep(PROGRAM_PAGE_PACE_SECS)
            try:
                r = _program_page(client, params)
            except Exception as e:
                failed = (f"status={status!r} page {page} failed "
                          f"{PROGRAM_PAGE_TRIES} times ({e})")
                break
            batch = r.get("incentive_programs") or []
            for p in batch:
                t = str(p.get("market_ticker") or "")
                start, end = one(p.get("start_date")), one(p.get("end_date"))
                reward, paid = one(p.get("period_reward")), bool(p.get("paid_out"))
                m = markets.get(t)
                if m is None:
                    m = markets[t] = [start, end, paid, reward, None]
                else:
                    m[2] = m[2] or paid
                    if end and (not m[1] or end > m[1]):
                        m[1] = end
                    if start and (not m[0] or start < m[0]):
                        m[0] = start
                if (p.get("incentive_type") or "liquidity") == "liquidity" and start and end:
                    row = (p.get("id") or ((start, end), reward), start, end, reward, paid)
                    if m[4] is None:
                        m[4] = [row]
                    else:
                        m[4].append(row)
            got += len(batch)
            cursor = r.get("next_cursor")
            if not cursor or not batch:
                break
            if cursor in seen:
                failed = f"status={status!r}: the list repeated a cursor after page {page}"
                break
            seen.add(cursor)
        else:
            failed = (f"status={status!r}: stopped at the {PROGRAM_MAX_PAGES}-page cap with "
                      f"the list not ended (raise IMM_PROGRAM_MAX_PAGES)")
        log(f"  programs status={status!r}: {got} rows in {page} page(s), "
            f"{len(markets)} markets")
        if failed:
            log(f"  ! program read FAILED, {failed}: reward_programs.json and the "
                f"program history NOT rewritten; the last complete read stays")
            return None
    multi = other = unaligned = 0
    os.makedirs(STATUS_DIR, exist_ok=True)
    tmp = PROGRAM_CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("{")
        for i, (t, (start, end, paid, reward, rows)) in enumerate(markets.items()):
            rec = {"start": start, "end": end, "paid": paid, "reward": reward}
            if rows is not None:
                # every liquidity PERIOD (the per-period floor), besides the merged
                # window the older fields describe: a window is paid if any read
                # of it was; a program counts once, by id
                windows, progs = {}, {}
                for key, a, b, pr, pd in rows:
                    windows[(a, b)] = windows.get((a, b), False) or pd
                    progs[key] = (a, b, pr)
                rec["periods"] = merge_periods((a, b, pd) for (a, b), pd in windows.items())
                spans, rewards = merge_period_rewards(progs.values())
                if spans == [q[:2] for q in rec["periods"]]:
                    rec["period_rewards"] = rewards
                    other += any(x != reward for x in rewards)
                else:                # not expected: the same windows, merged the same way
                    unaligned += 1
                multi += len(rec["periods"]) > 1
            f.write((", " if i else "") + json.dumps(t) + ": " + json.dumps(rec))
        f.write("}")
    log(f"  program periods: {multi} markets span more than one period")
    log(f"  period rewards: {other} markets have a period paying other than their `reward`"
        + (f"; {unaligned} left without period_rewards (periods did not align)" if unaligned else ""))
    os.replace(tmp, PROGRAM_CACHE)
    _append_program_history((t, {"start": m[0], "end": m[1], "paid": m[2], "reward": m[3]})
                            for t, m in markets.items())
    return len(markets)


PROGRAM_HISTORY = os.path.join(STATUS_DIR, "program_history.jsonl")


def _append_program_history(by_market):
    """Daily per-series roll-up of the reward-program supply. `by_market` is
    {ticker: record} or (ticker, record) pairs: refresh_programs passes pairs,
    as it no longer holds the dict (12/05).

    reward_programs.json is fully OVERWRITTEN on every run and its `paid`
    flags mutate in place, so there has never been a time series of pool
    sizes, target counts or program starts/ends. That made the single
    largest regime break in this bot's history invisible in data: when
    Kalshi pulled the hourly KXTEMP pools around 2026-08-07 (~12.9k
    historical programs down to a handful of active ones), the family that
    had been ~67% of August credits vanished, and the only record of it is
    prose in a memory file.

    ~1,800 rows/day (one per date x series), so "did the venue cut my
    family's pool" becomes a query — and a leading indicator, since supply
    moves before P&L does. Idempotent per day: a re-run replaces the day's
    rows rather than double-counting. Never raises; this is observability
    hanging off a reconciliation run that must not fail because of it.

    NOTE the reward fields are the API's `period_reward` summed and
    medianed AS-IS. Its unit is not dollars and is not verified here
    (a single market reads e.g. 200000 against pools the bot models at
    ~$150/day), so they are named _raw and are safe to compare ACROSS
    TIME for a series, not to read as currency.

    "read": "complete" (2026-12-05) on every row: rolled up from a COMPLETE
    read of Kalshi's program list. Rows without it come from the capped read
    (each status list stopped at 200 pages), which held no program started
    before ~09/26, so the totals step up the first complete day: on 12/05,
    147 of the 624 series with an active market by 1.5x or more. The daily
    review does not compare supply across that day (imm_review
    _supply_basis_note)."""
    try:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        agg = defaultdict(lambda: {"n_markets": 0, "n_active": 0, "n_paid": 0,
                                   "rewards": [], "n_started": 0, "n_ended": 0})
        for tkr, rec in (by_market.items() if isinstance(by_market, dict) else by_market):
            series = tkr.split("-")[0]
            a = agg[series]
            a["n_markets"] += 1
            end = rec.get("end") or ""
            start = rec.get("start") or ""
            if end and end[:10] >= today:
                a["n_active"] += 1
            if rec.get("paid"):
                a["n_paid"] += 1
            if start[:10] == today:
                a["n_started"] += 1
            if end[:10] == today:
                a["n_ended"] += 1
            try:
                a["rewards"].append(float(rec.get("reward") or 0))
            except (TypeError, ValueError):
                pass
        rows = []
        for series, a in sorted(agg.items()):
            rw = sorted(a["rewards"]) or [0.0]
            rows.append({
                "date": today, "series": series,
                "n_markets": a["n_markets"], "n_active": a["n_active"],
                "n_paid": a["n_paid"], "n_started": a["n_started"],
                "n_ended": a["n_ended"],
                "total_reward_raw": round(sum(rw), 2),
                "median_reward_raw": rw[len(rw) // 2],
                "read": "complete",          # the whole program list (12/05)
                "run_ts": datetime.now(timezone.utc).isoformat(),
            })
        # Drop any existing rows for today, then append — safe to re-run.
        keep = []
        if os.path.exists(PROGRAM_HISTORY):
            with open(PROGRAM_HISTORY, encoding="utf-8") as f:
                for line in f:
                    try:
                        if json.loads(line).get("date") != today:
                            keep.append(line.rstrip("\n"))
                    except ValueError:
                        continue
        tmp2 = PROGRAM_HISTORY + ".tmp"
        with open(tmp2, "w", encoding="utf-8") as f:
            for line in keep:
                f.write(line + "\n")
            for r in rows:
                f.write(json.dumps(r) + "\n")
        os.replace(tmp2, PROGRAM_HISTORY)
        log(f"  program history: {len(rows)} series rolled up for {today}")
    except Exception as e:
        log(f"  ! program history append failed ({e}); continuing")


# a market's key in reward_programs.json: a record is the only value that is an
# object, so only market keys are followed by "{"
_CACHE_MARKET_KEY = re.compile(r'"([^"\\]+)"\s*:\s*\{')


def load_programs(markets=None):
    """The program cache, {market_ticker: record}. With `markets`, only
    those markets' records: the file is read as text and only their keys
    decoded. Since 12/05 the file holds every program Kalshi lists (~350k
    markets, ~75 MB, ~1 KB a market once decoded), and reconcile and
    unpaid_estimate each want only the markets the IMM accrued on."""
    if not os.path.exists(PROGRAM_CACHE):
        return {}
    try:
        with open(PROGRAM_CACHE, encoding="utf-8") as f:
            if markets is None:
                return json.load(f)
            txt = f.read()
    except (OSError, ValueError):
        return {}
    want = set(markets)
    out = {}
    dec = json.JSONDecoder()
    for m in _CACHE_MARKET_KEY.finditer(txt):
        t = m.group(1)
        if t in want and t not in out:
            try:
                rec, _end = dec.raw_decode(txt, m.end() - 1)
            except ValueError:
                continue
            if isinstance(rec, dict):
                out[t] = rec
    return out


def _ts(iso_str):
    if not iso_str:
        return None
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ----------------------------------------------------------------------------
# Earned, not yet credited -- the portfolio digest's "after rewards are paid"
# ----------------------------------------------------------------------------
# Kalshi credits a market's period 0-3 days after the period ENDS (credit date
# vs end date, ET days, 704 credit-days on single-period events Aug 5 - Sep 27:
# +0 10%, +1 75%, +2 14%, +3 1%). There is no credits endpoint. On 9/28 the
# programs' paid_out flag almost never flipped (all 10,393 `closed` programs
# read false, back to March), so "unpaid" is decided by the clock: a period
# still running, or one that ended since 00:00 ET UNPAID_SINCE_DAYS days ago.
# At the 7am digest that counts some of yesterday's periods Kalshi has
# already paid and misses the ~14% of the day before's still in flight; the
# two roughly cancel.
# The flag does flip now (2026-11-18: 95-99% of the periods that ended each
# day Nov 1-18 read paid_out), so a period in that window that Kalshi has
# paid is skipped -- provided its flag is read fresh, see unpaid_estimate.
UNPAID_SINCE_DAYS = int(os.environ.get("IMM_UNPAID_SINCE_DAYS", "1"))
# a family's realization factor is used only on this much settled evidence;
# thinner families take the post-amendment overall factor
UNPAID_FAMILY_MIN_EVENTS = 30
# How far before `since` the fresh program read may reach to re-read a cached
# period's paid flag (periods ending since Oct 1 run up to 31 days), and the
# page cap that read gets per status (35 days was ~92k closed/settled records
# on 11/18, ~92 pages of 1,000).
UNPAID_LOOKBACK_MAX_DAYS = float(os.environ.get("IMM_UNPAID_LOOKBACK_MAX_DAYS", "35"))
UNPAID_MAX_PAGES = int(os.environ.get("IMM_UNPAID_MAX_PAGES", "200"))


def fetch_recent_program_records(client, since_ts, max_pages=60):
    """{market_ticker: {(start_iso, end_iso): paid_out}} for liquidity
    programs: every ACTIVE one, plus the closed / settled ones that STARTED at
    or after since_ts. Both of those lists come newest-start first (checked
    9/28), so paging stops at the first page that reaches back past
    since_ts. Raises on a failed page -- a partial read would under-count."""
    out = defaultdict(dict)
    for status in ("active", "closed", "settled"):
        cursor = None
        for _page in range(max_pages):
            params = {"limit": 1000, "status": status}
            if cursor:
                params["cursor"] = cursor
            r = client.get("/incentive_programs", params=params)
            batch = r.get("incentive_programs") or []
            oldest = None
            for p in batch:
                a, b = p.get("start_date"), p.get("end_date")
                if (p.get("incentive_type") or "liquidity") != "liquidity" \
                        or not (a and b):
                    continue
                recs = out[p.get("market_ticker") or ""]
                recs[(a, b)] = recs.get((a, b), False) or bool(p.get("paid_out"))
                st = _ts(a)
                if st is not None:
                    oldest = st if oldest is None else min(oldest, st)
            cursor = r.get("next_cursor")
            if not cursor or not batch:
                break
            if status != "active" and oldest is not None and oldest < since_ts:
                break
    return out


def _cache_periods(prog):
    """A program-cache record's periods as [(start, end, paid)]: the merged
    "periods" list, or the older single-window fields for a record written
    before per-period caching (2026-09-27)."""
    ps = (prog or {}).get("periods")
    if ps:
        return [(a, b, bool(p)) for a, b, p in ps]
    if prog and prog.get("start") and prog.get("end"):
        return [(prog["start"], prog["end"], bool(prog.get("paid")))]
    return []


# Kalshi pays a Reward Day "no later than 1 day after" it ends (the 2026-12-15
# filing); read only for periods under the $0.01 minimum.
DAILY_PAID_SECS = 86400.0


def unpaid_estimate(client, now_utc=None, calib=None, hourly=None):
    """Liquidity reward the IMM has EARNED that Kalshi has not yet credited,
    modelled: the per-period floored accrual (floored_accrual's rule: $1.00
    per market per program period) of every period still running or ended
    since 00:00 ET UNPAID_SINCE_DAYS days ago, each market scaled by its
    family's post-amendment realization factor (credited / modelled on
    settled programs, reward_calibration.json; the overall factor for a
    family with fewer than UNPAID_FAMILY_MIN_EVENTS settled events).

    Periods: the program cache (refresh_programs, written at statement time)
    merged with a fresh read of the active programs and of the closed /
    settled ones started since the cache was written -- or earlier, back to
    the start of every cached period this estimate could count, so each one's
    paid flag is current (capped UNPAID_LOOKBACK_MAX_DAYS before `since`).
    A period flagged paid_out is skipped, and
    accrual in no known period is not counted. A running period under $1 so
    far counts nothing yet (the floor as it stands now). In a period under the
    $0.01 minimum (payout_floor.py) each Reward Day stands alone, and one that
    ended DAILY_PAID_SECS ago is in the cash already. Covers the IMM's own
    accrual only (the cycle logs), ~97% of the account's credits.

    Returns {"total", "raw", "market_periods", "markets", "since" (iso),
    "overall_factor", "by_family": {family: [raw, scaled]}}."""
    import pytz
    et = pytz.timezone("America/New_York")
    now = now_utc or datetime.now(timezone.utc)
    day0 = now.astimezone(et).date() - timedelta(days=UNPAID_SINCE_DAYS)
    since_ts = et.localize(datetime(day0.year, day0.month, day0.day)).timestamp()
    if hourly is None:
        hourly = rebuild_hourly()
    progs = load_programs(hourly)        # only an accruing market can count
    try:
        cache_ts = os.path.getmtime(PROGRAM_CACHE)
    except OSError:
        cache_ts = now.timestamp() - 10 * 86400

    # The cache's paid flags are as old as the last statement. The closed /
    # settled lists page newest START first, so to re-read the flag of a
    # cached period that has ended inside the window the read must reach back
    # to that period's start. 2026-11-18: the read stopped ~4 days back, the
    # Nov 11-18 weekly periods (2028 primaries, presidential-by-state) kept
    # the Nov 15 cache's "unpaid" after Kalshi paid them that morning, and the
    # digest counted $4.1k already in cash as still to come.
    now_ts = now.timestamp()
    horizon = min(cache_ts, since_ts, now_ts - 3 * 86400)
    lookback_floor = since_ts - UNPAID_LOOKBACK_MAX_DAYS * 86400
    for t, prog in progs.items():
        if t not in hourly:
            continue                       # never accrued: nothing to count
        for a, b, paid in _cache_periods(prog):
            sa, sb = _ts(a), _ts(b)
            # a running period is in the full `active` read already
            if paid or sa is None or sb is None or not since_ts <= sb <= now_ts:
                continue
            horizon = min(horizon, max(sa, lookback_floor))
    fresh = fetch_recent_program_records(client, horizon - 86400,
                                         max_pages=UNPAID_MAX_PAGES)

    periods = {}
    for t in set(progs) | set(fresh):
        recs = {(a, b): p for a, b, p in _cache_periods(progs.get(t))}
        for k, p in (fresh.get(t) or {}).items():
            recs[k] = recs.get(k, False) or p
        if any((_ts(b) or 0.0) >= since_ts for (_a, b) in recs):
            periods[t] = merge_periods((a, b, p) for (a, b), p in recs.items())

    if calib is None:
        try:
            with open(CALIB_PATH, encoding="utf-8") as f:
                calib = json.load(f)
        except (OSError, ValueError):
            calib = {}
    pa = (calib or {}).get("post_amendment") or {}
    overall = pa.get("realization_factor") or 1.0
    fams = pa.get("by_family") or {}

    out = {"total": 0.0, "raw": 0.0, "market_periods": 0, "markets": 0,
           "since": datetime.fromtimestamp(since_ts, timezone.utc).isoformat(),
           "overall_factor": overall, "by_family": {}}
    for t, merged in periods.items():
        hours = hourly.get(t)
        if not hours:
            continue
        units = payout_floor.pay_units([(_ts(a), _ts(b)) for a, b, _p in merged],
                                       PAYOUT_FLOOR)
        accs, _outside = split_by_period(hours, [(a, b) for _i, a, b, _f, _d in units])
        amt, n = 0.0, 0
        for (i, _a, b, least, daily), acc in zip(units, accs):
            due_since = now_ts - DAILY_PAID_SECS if daily else since_ts
            got = payout_floor.paid(acc, least, daily)
            if merged[i][2] or b < due_since or got < least:
                continue
            amt += got
            n += 1
        if not n:
            continue
        fam = reward_family(series_of(t))
        fv = fams.get(fam) or {}
        fac = (fv.get("realization_factor")
               if (fv.get("events") or 0) >= UNPAID_FAMILY_MIN_EVENTS
               and fv.get("realization_factor") else overall)
        out["raw"] += amt
        out["total"] += amt * fac
        out["market_periods"] += n
        out["markets"] += 1
        f = out["by_family"].setdefault(fam, [0.0, 0.0])
        f[0] += amt
        f[1] += amt * fac
    out["raw"] = round(out["raw"], 2)
    out["total"] = round(out["total"], 2)
    out["by_family"] = {k: [round(a, 2), round(b, 2)]
                        for k, (a, b) in sorted(out["by_family"].items(),
                                                key=lambda kv: -kv[1][1])}
    return out


# ----------------------------------------------------------------------------
# Reconciliation
# ----------------------------------------------------------------------------

def _period_bounds(prog):
    """A program-cache record's periods as [(start_ts, end_ts)], or None."""
    out = []
    for a, b, _paid in (prog or {}).get("periods") or []:
        s, e = _ts(a), _ts(b)
        if s is not None and e is not None and e > s:
            out.append((s, e))
    return out or None


# The ledger holds nothing past its latest credit_date (its last pull): a
# program that ended later reads $0 credited however
# Kalshi has paid it (the 9/29 calibration: the 9/27-28 NFL ladders, $144
# modelled against $0, took Sports & awards' paid rate from ~0.9 to 0.28).
# CREDIT_LAG_DAYS is how many days after its program ends (ET dates) an
# event's credits may still post, so an event is settled only if its program
# ended that many days before the ledger's latest credit_date. An event's last
# credit vs its program end, 483 single-end events Aug 5 - Sep 27: +0 5%,
# +1 82%, +2 12%, +3 <1%. Re-cut at each paste day Sep 1-24, 1 day left
# credit out of the ledger once (9/10, a 27-credit day: Kalshi paid the 9/09
# cohort on 9/11, 1.7% of the settled credit); 2 days never did.
CREDIT_LAG_DAYS = float(os.environ.get("IMM_RECON_CREDIT_LAG_DAYS", "1"))


def ledger_cutoff(ledger, lag_days=None):
    """Epoch seconds: the latest program end whose credits the ledger can
    hold -- the end of the ET day CREDIT_LAG_DAYS before its latest
    credit_date -- or None for an empty ledger, which can settle nothing."""
    if not ledger:
        return None
    import pytz
    et = pytz.timezone("America/New_York")
    last = datetime.strptime(max(r[0] for r in ledger), "%Y-%m-%d")
    lag = CREDIT_LAG_DAYS if lag_days is None else lag_days
    return et.localize(last + timedelta(days=1 - lag)).timestamp()


def paid_units(hours, periods, floor=PAYOUT_FLOOR):
    """[(end, $)] for each stretch Kalshi pays one market on its own (a program
    period, or a Reward Day under the $0.01 minimum) whose modelled accrual
    clears the minimum: floored_accrual's rule, unit by unit."""
    units = payout_floor.pay_units(periods, floor)
    accs, _outside = split_by_period(hours, [(a, b) for _i, a, b, _f, _d in units])
    out = []
    for (_i, _a, b, least, daily), acc in zip(units, accs):
        got = payout_floor.paid(acc, least, daily)
        if got >= least:
            out.append((b, got))
    return out


def recent_window(ledger, days=RECENT_DAYS):
    """(first, last) credit date of the calibration's `recent` block: the
    `days` to the ledger's latest credit; None for an empty ledger."""
    if not ledger:
        return None
    last = datetime.strptime(max(r[0] for r in ledger), "%Y-%m-%d").date()
    return last - timedelta(days=days - 1), last


def recent_pay(ledger, due, imm_events, days=RECENT_DAYS):
    """PAID against ESTIMATED over the last `days` of credits, period by period.
    `due` is {(event, pay date): [estimate, market-periods]}, a period's pay
    date being the ET day after its last one (reconcile fills it). Liquidity
    credits on events the IMM accrued on, by series, with the events furthest
    apart each way. A credit that posts later than the next morning (3% of
    events) only blurs the window's two ends. `by_day` has the same by credit
    date, every day of the window: that morning's credits beside the periods
    that ended the day before."""
    win = recent_window(ledger, days)
    if win is None:
        return None
    lo, hi = win[0].isoformat(), win[1].isoformat()
    evs = defaultdict(lambda: [0.0, 0.0, 0, 0])   # paid, estimate, credits, market-periods
    by_day = {(win[0] + timedelta(days=i)).isoformat(): [0.0, 0.0, 0, 0] for i in range(days)}
    for d, ev, amt, kind in ledger:
        if lo <= d <= hi and ev in imm_events and str(kind).lower().startswith("liq"):
            for v in (evs[ev], by_day[d]):
                v[0] += amt
                v[2] += 1
    for (ev, d), (est, n) in due.items():
        if lo <= d <= hi:
            for v in (evs[ev], by_day[d]):
                v[1] += est
                v[3] += n
    ser = defaultdict(lambda: [0.0, 0.0, 0, 0])
    for ev, v in evs.items():
        for i in range(4):
            ser[series_of(ev)][i] += v[i]

    def row(v):
        return {"paid": round(v[0], 2), "est": round(v[1], 2), "n_paid": v[2], "n_est": v[3]}

    tot = [sum(v[i] for v in evs.values()) for i in range(4)]
    apart = sorted(evs.items(), key=lambda kv: kv[1][0] - kv[1][1])
    return dict(row(tot), **{
        "from": lo, "to": hi, "days": days,
        "ratio": round(tot[0] / tot[1], 4) if tot[1] > 0.01 else None,
        "by_day": {d: row(v) for d, v in by_day.items()},
        "series": {k: row(v) for k, v in sorted(ser.items())},
        "events_paid_less": [dict(row(v), event=e) for e, v in apart[:15] if v[1] - v[0] >= 1.0],
        "events_paid_more": [dict(row(v), event=e) for e, v in apart[::-1][:15] if v[0] - v[1] >= 1.0]})


def recent_short(ledger, due, imm_events, spans=RECENT_SHORT_DAYS):
    """[recent_pay's totals over each of `spans` days], without its by-series
    and by-event lists; [] for an empty ledger."""
    out = []
    for n in spans:
        r = recent_pay(ledger, due, imm_events, days=n)
        if r:
            out.append({k: r[k] for k in ("days", "from", "to", "paid", "est", "n_paid", "n_est", "ratio")})
    return out


def reconcile(since=None, floor=PAYOUT_FLOOR, now_utc=None, paid_only=False):
    """`paid_only` (the daily job): what this morning's digest read of today's
    log is enough, since the ledger pays nothing that ended after its last
    day's midnight. Reading the log again would cost the live bot's disk and
    memory for hours no credit covers."""
    ledger = load_ledger()
    _note_ledger(ledger)          # 4+ part markets join to these events
    et, win = _et_zone(), recent_window(ledger)
    read_to = (et.localize(datetime(*win[1].timetuple()[:3])).timestamp()
               if paid_only and win else None)
    # the hourly read first: a day it scans is not read again for the totals
    hourly = (rebuild_hourly(max_date=HOURLY_MAX_DATE, read_to=read_to)
              if FLOOR_PER_PERIOD else {})
    est = rebuild_estimates()
    progs = load_programs(est)           # only a market with an estimate is read
    LAST_DUE.clear()
    now = (now_utc or datetime.now(timezone.utc)).timestamp()
    cutoff = ledger_cutoff(ledger)
    LAST_FLOOR_DETAIL.clear()

    credits, credit_n, credit_last = defaultdict(float), defaultdict(int), {}
    for d, ev, amt, _kind in ledger:
        credits[ev] += amt
        credit_n[ev] += 1
        credit_last[ev] = max(credit_last.get(ev, d), d)

    ev_est = defaultdict(lambda: {"est": 0.0, "est_floor": 0.0, "mkts": 0,
                                  "first": None, "last": None,
                                  "p_start": None, "p_end": None,
                                  "paid": 0, "unpaid": 0})
    over = defaultdict(int)
    for t, v in est.items():
        e = ev_est[event_of(t)]
        e["est"] += v["est"]
        # the exchange's floor, applied per market PER PROGRAM PERIOD
        bounds = _period_bounds(progs.get(t))
        paid, n_paid, per, outside = floored_accrual(
            v["est"], hourly.get(t), bounds, floor)
        if win and bounds and hourly.get(t):
            for end, got in paid_units(hourly[t], bounds, floor):
                # paid the ET day after its last instant (23:59:59 for midnight)
                on = datetime.fromtimestamp(end - 1, et).date() + timedelta(days=1)
                if win[0] <= on <= win[1]:
                    u = LAST_DUE.setdefault((event_of(t), on.isoformat()), [0.0, 0])
                    u[0] += got
                    u[1] += 1
        e["est_floor"] += paid
        over[event_of(t)] += n_paid
        LAST_FLOOR_DETAIL[t] = {"total": v["est"], "paid": paid, "periods": per,
                                "outside": outside, "paid_periods": n_paid}
        e["mkts"] += 1
        e["first"] = v["first"] if e["first"] is None else min(e["first"], v["first"])
        e["last"] = v["last"] if e["last"] is None else max(e["last"], v["last"])
        p = progs.get(t)
        if p:
            s, en = _ts(p.get("start")), _ts(p.get("end"))
            if s is not None:
                e["p_start"] = s if e["p_start"] is None else min(e["p_start"], s)
            if en is not None:
                e["p_end"] = en if e["p_end"] is None else max(e["p_end"], en)
            e["paid" if p.get("paid") else "unpaid"] += 1

    since_ts = _ts(since + ("" if "Z" in (since or "") else "+00:00")) if since else None
    rows = []
    for ev in set(credits) | set(ev_est):
        e = ev_est.get(ev)
        # `--since` narrows the CALIBRATION sample only. Attribution totals are
        # lifetime by definition, so the row is kept and flagged rather than
        # dropped — filtering here silently deflated "IMM-attributable".
        in_window = not (since_ts is not None
                         and (not e or e["first"] is None or e["first"] < since_ts))
        settled = True
        if e and e["p_end"] is not None:
            # a program that has not ended (or not paid out) cannot be judged
            settled = e["p_end"] < now - 12 * 3600 and e["unpaid"] <= e["paid"]
        elif e and e["last"] is not None:
            settled = e["last"] < now - 3 * 86400
        # ...nor one that ended past the ledger's reach: its credits are not
        # in it yet (no program record: the last quote stands in for the end)
        end = (e["p_end"] if e["p_end"] is not None else e["last"]) if e else None
        after_ledger = settled and end is not None and (cutoff is None or end > cutoff)
        settled = settled and not after_ledger
        rows.append({
            "event": ev, "series": series_of(ev),
            "credited": credits.get(ev, 0.0), "credits": credit_n.get(ev, 0),
            "est": e["est"] if e else 0.0,
            "est_floor": e["est_floor"] if e else 0.0,
            "mkts": e["mkts"] if e else 0,
            # market-PERIODS clearing the floor = the credit rows predicted
            "over_floor": over.get(ev, 0) if e else 0,
            "settled": settled and in_window,
            "settled_any": settled,
            # ended, but after the ledger's reach: waits for the next pull
            "after_ledger": after_ledger,
            "first": e["first"] if e else None,
            "imm": bool(e and e["est"] > 0.0),
            "credit_date": credit_last.get(ev, ""),
            "prog_hours": ((e["p_end"] - e["p_start"]) / 3600.0
                           if e and e["p_start"] and e["p_end"] else None),
        })
    return rows, ledger


def _by_date_imm(ledger, imm_set):
    """{credit_date: IMM-attributable $} from inception forward."""
    out = defaultdict(float)
    for d, ev, amt, _kind in ledger:
        if d >= IMM_INCEPTION and ev in imm_set:
            out[d] += amt
    return out


def _fmt_ratio(c, s):
    return f"{c / s:.3f}" if s > 0.01 else "   n/a"


def report(rows, ledger, floor=PAYOUT_FLOOR, verbose=False, least=5):
    lifetime = sum(a for _d, _e, a, _k in ledger)
    since_imm = sum(a for d, _e, a, _k in ledger if d >= IMM_INCEPTION)
    imm_events = {r["event"] for r in rows if r["imm"]}
    imm_credit = sum(a for d, e, a, _k in ledger
                     if d >= IMM_INCEPTION and e in imm_events)

    print("=" * 74)
    print("CREDITED (the ledger)")
    print("=" * 74)
    print(f"  lifetime, all strategies          ${lifetime:12,.2f}  ({len(ledger)} credits)")
    print(f"  dated >= {IMM_INCEPTION} (IMM live)     ${since_imm:12,.2f}")
    print(f"  ... and on an event IMM quoted    ${imm_credit:12,.2f}   <- IMM-attributable")
    print(f"  NOT IMM's (other bots / pre-IMM)  ${lifetime - imm_credit:12,.2f}")

    settled = [r for r in rows if r["settled"]]
    print()
    print("=" * 74)
    print(f"ESTIMATE vs CREDIT — settled programs only ({len(settled)} events)")
    print("  ratio > 1 means the estimator UNDERSTATES what Kalshi paid.")
    cut = ledger_cutoff(ledger)
    if cut is not None:
        import pytz
        late = [r for r in rows if r.get("after_ledger")]
        print(f"  ledger through {max(d for d, *_ in ledger)}: programs ended by "
              f"{datetime.fromtimestamp(cut, pytz.timezone('America/New_York')):%Y-%m-%d %H:%M} ET"
              f" (CREDIT_LAG_DAYS {CREDIT_LAG_DAYS:g})")
        print(f"  {len(late)} events ended later (est+floor "
              f"${sum(r['est_floor'] for r in late):,.2f}): they wait for the next pull")
    print("=" * 74)
    c = sum(r["credited"] for r in settled)
    s = sum(r["est"] for r in settled)
    sf = sum(r["est_floor"] for r in settled)
    print(f"  credited ${c:11,.2f}   raw estimate ${s:11,.2f}  -> {_fmt_ratio(c, s)}x")
    print(f"  {'':20}   with ${floor:.2f} floor ${sf:11,.2f}  -> {_fmt_ratio(c, sf)}x")

    # Credit-count check: the floor predicts HOW MANY markets get paid, which
    # is an independent test of the model from the dollar total.
    pred = sum(r["over_floor"] for r in settled if r["credits"] or r["est"] > 0)
    act = sum(r["credits"] for r in settled)
    print(f"  credit ROWS: predicted {pred}, actual {act}"
          f"  ({pred / act:.3f}x)" if act else "")

    print()
    print(f"  {'series':<26}{'n':>4}{'credited':>11}{'est+floor':>11}{'factor':>9}")
    agg = defaultdict(lambda: [0.0, 0.0, 0])
    for r in settled:
        a = agg[r["series"]]
        a[0] += r["credited"]
        a[1] += r["est_floor"]
        a[2] += 1
    for ser, a in sorted(agg.items(), key=lambda kv: -(kv[1][0] + kv[1][1])):
        if a[0] + a[1] < least and not verbose:
            continue
        print(f"  {ser:<26}{a[2]:>4}{a[0]:>11,.2f}{a[1]:>11,.2f}{_fmt_ratio(a[0], a[1]):>9}")

    # Program length is the axis that matters: the estimator is validated on
    # short programs (hourly temp) and has almost no settled evidence on long
    # ones, where it historically ran far too hot.
    print()
    print(f"  {'program length':<26}{'n':>4}{'credited':>11}{'est+floor':>11}{'factor':>9}")
    for lo, hi, lbl in [(0, 1.5, "<= 1.5h"), (1.5, 6, "1.5-6h"), (6, 24, "6-24h"),
                        (24, 72, "24-72h"), (72, 1e9, "> 72h")]:
        g = [r for r in settled if r["prog_hours"] is not None
             and lo <= r["prog_hours"] < hi]
        if not g:
            continue
        cc = sum(r["credited"] for r in g)
        ss = sum(r["est_floor"] for r in g)
        print(f"  {lbl:<26}{len(g):>4}{cc:>11,.2f}{ss:>11,.2f}{_fmt_ratio(cc, ss):>9}")

    worst = sorted([r for r in settled if r["est_floor"] > 5],
                   key=lambda r: r["credited"] / max(r["est_floor"], 0.01))
    if worst:
        print("\n  worst over-estimates (settled, est > $5):")
        for r in worst[:10]:
            ph = f"{r['prog_hours']:.0f}h" if r["prog_hours"] else "?"
            print(f"    {r['event']:<34} prog {ph:>6}  est ${r['est_floor']:8.2f}"
                  f"  credited ${r['credited']:8.2f}  {_fmt_ratio(r['credited'], r['est_floor'])}x")
    return {"lifetime": lifetime, "since_imm": since_imm, "imm_credit": imm_credit,
            "settled_credited": c, "settled_est": s, "settled_est_floor": sf,
            "series": {k: {"credited": round(v[0], 2), "est_floor": round(v[1], 2),
                           "n": v[2], "factor": round(v[0] / v[1], 4) if v[1] > 0.01 else None}
                       for k, v in agg.items()}}


def write_calibration(summary, rows, ledger):
    """The machine-readable half: the digest reads IMM-attributable credited
    totals from here instead of a hand-set env var that goes stale."""
    imm_set = {r["event"] for r in rows if r["imm"]}
    imm_events = sorted(imm_set)
    # The factor that matters is measured on events the CURRENT estimator
    # priced. Anything older is the pre-amendment model scored against
    # post-amendment payouts and calibrates nothing, so record it separately
    # instead of blending the two into one meaningless lifetime number.
    cut = _ts(AMENDMENT_CUTOVER + "+00:00")
    post = [r for r in rows if r["settled_any"] and r["first"] and r["first"] >= cut]
    pc = sum(r["credited"] for r in post)
    pe = sum(r["est_floor"] for r in post)
    # BY FAMILY, because the headline ratio is not a property of "the
    # estimator" — it is a property of the families that happen to have
    # settled AND been paid. Hourly temp settles within the hour, so it
    # dominates the evidence base; a 5-day earnings-mention program that has
    # not paid yet contributes to the digest's reward column while
    # contributing NOTHING to this ratio. Reporting one blended number let a
    # temp-only measurement read as a whole-book accuracy claim.
    fam_agg = defaultdict(lambda: [0.0, 0.0, 0])
    for r in post:
        a = fam_agg[reward_family(r["series"])]
        a[0] += r["credited"]
        a[1] += r["est_floor"]
        a[2] += 1
    # the same events per series, with the RAW estimate beside the floored
    # one: credited / est is what a dollar of modeled accrual has paid (the
    # $1 floor and the model error together) -- the dashboard's paid rate
    ser_agg = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
    for r in post:
        a = ser_agg[r["series"]]
        a[0] += r["credited"]
        a[1] += r["est"]
        a[2] += r["est_floor"]
        a[3] += 1
    cut = ledger_cutoff(ledger)
    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "imm_inception": IMM_INCEPTION,
        "payout_floor": PAYOUT_FLOOR,
        # when the $0.01 minimum took over (payout_floor.py), or None
        "payout_floor_new_from": (payout_floor.current().effective.isoformat()
                                  if payout_floor.current() else None),
        # the ledger's reach: no settled figure here covers a program that
        # ended after settled_cutoff (CREDIT_LAG_DAYS before the last credit)
        "ledger_through": max((r[0] for r in ledger), default=None),
        "settled_cutoff": (datetime.fromtimestamp(cut, timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ") if cut is not None else None),
        "credited_lifetime_account": round(summary["lifetime"], 2),
        "credited_since_inception": round(summary["since_imm"], 2),
        "credited_imm_attributable": round(summary["imm_credit"], 2),
        "credited_non_imm": round(summary["lifetime"] - summary["imm_credit"], 2),
        "settled_credited": round(summary["settled_credited"], 2),
        "settled_estimate_floored": round(summary["settled_est_floor"], 2),
        "realization_factor": (round(summary["settled_credited"]
                                     / summary["settled_est_floor"], 4)
                               if summary["settled_est_floor"] > 0.01 else None),
        "series": summary["series"],
        # the last RECENT_DAYS of credits against the periods they paid
        "recent": recent_pay(ledger, LAST_DUE, imm_set),
        "recent_short": recent_short(ledger, LAST_DUE, imm_set),
        "imm_event_count": len(imm_events),
        # IMM-attributable credit per credit-date. The digest's day/week/MTD
        # windows read this so they are filtered the same way the lifetime
        # figure is — otherwise "month to date" quietly includes the MLB and
        # fight-mention credits that belong to the other bots on this key.
        "credited_by_date_imm": {
            d: round(v, 2) for d, v in sorted(_by_date_imm(ledger, imm_set).items())},
        "post_amendment": {
            "cutover": AMENDMENT_CUTOVER,
            "events": len(post),
            "credited": round(pc, 2),
            "estimate_floored": round(pe, 2),
            "realization_factor": round(pc / pe, 4) if pe > 0.01 else None,
            "by_family": {
                k: {"events": v[2], "credited": round(v[0], 2),
                    "estimate_floored": round(v[1], 2),
                    "realization_factor": round(v[0] / v[1], 4) if v[1] > 0.01 else None}
                for k, v in sorted(fam_agg.items())},
            "series": {
                k: {"credited": round(v[0], 2), "est": round(v[1], 2),
                    "est_floor": round(v[2], 2), "n": v[3]}
                for k, v in sorted(ser_agg.items())},
        },
    }
    os.makedirs(STATUS_DIR, exist_ok=True)
    tmp = CALIB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, sort_keys=True)
    os.replace(tmp, CALIB_PATH)
    log(f"wrote {CALIB_PATH}")
    return payload


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--statement", help="Kalshi UI rewards paste to ingest")
    ap.add_argument("--report", action="store_true", help="print the reconciliation")
    ap.add_argument("--refresh-programs", action="store_true",
                    help="the daily job: re-pull incentive program periods / paid_out "
                         "from the API, then --pull-credits and the calibration")
    ap.add_argument("--pull-credits", action="store_true",
                    help="read the rewards Kalshi has paid into the ledger")
    ap.add_argument("--since", help="only calibrate on events first quoted after this "
                                    f"ISO instant (default all; {AMENDMENT_CUTOVER} "
                                    "= post-amendment estimator only)")
    ap.add_argument("--floor", type=float, default=PAYOUT_FLOOR,
                    help="per-market payout floor to model (default 1.00)")
    ap.add_argument("--verbose", action="store_true", help="show every series")
    ap.add_argument("--no-write", action="store_true",
                    help="do not update reward_calibration.json")
    args = ap.parse_args(argv)
    payout_floor.load(STATUS_DIR)

    if args.statement:
        rows, bad = parse_statement(args.statement)
        totals = statement_totals(args.statement)
        parsed = sum(r[2] for r in rows)
        log(f"parsed {len(rows)} credits totalling ${parsed:,.2f} from "
            f"{os.path.basename(args.statement)}")
        if bad:
            log(f"! {len(bad)} credit-looking lines did NOT parse — check the UI "
                f"format before trusting this ledger; first: {bad[0]}")
        if "lifetime" in totals:
            diff = totals["lifetime"] - parsed
            ok = "OK" if abs(diff) < 0.005 else f"MISMATCH ${diff:+,.2f}"
            log(f"  statement says lifetime ${totals['lifetime']:,.2f} -> {ok}")
            if abs(diff) >= 0.005:
                log("  (a non-zero difference usually means the paste is "
                    "PARTIAL — scroll the rewards page to the bottom first)")
        if "month" in totals:
            mon, amt = totals["month"]
            got = sum(r[2] for r in rows if r[0][:7] == datetime.strptime(
                mon, "%b %Y").strftime("%Y-%m"))
            log(f"  statement says {mon} ${amt:,.2f} -> ledger ${got:,.2f}")
        merged, added = merge_ledger(load_ledger(), rows)
        write_ledger(merged)
        log(f"ledger {LEDGER_PATH}: {len(merged)} credits (+{added} new)")

    # Each step on its own: a failed program read keeps the last complete file,
    # a failed pull keeps the ledger as it was, and neither stops the other.
    # Programs first: one they call paid then has its credits in the pull.
    failed, pulled = [], False
    if args.refresh_programs:
        try:
            refresh_programs()
        except Exception as e:                              # noqa: BLE001
            failed.append("programs")
            log(f"! program refresh FAILED: {type(e).__name__}: {e}")
    if args.pull_credits or args.refresh_programs:
        if not CREDIT_PULL:
            log("credits: the pull is off (IMM_RECON_CREDIT_PULL=0)")
        else:
            try:
                pull_credits()
                pulled = True
            except Exception as e:                          # noqa: BLE001
                failed.append("credits")
                log(f"! credit pull FAILED, ledger unchanged: {type(e).__name__}: {e}")

    if args.report or args.statement or (args.refresh_programs and pulled):
        if not (os.path.exists(PROGRAM_CACHE) and os.path.getsize(PROGRAM_CACHE) > 2):
            log("note: no program cache — run with --refresh-programs to tell "
                "'never paid' apart from 'not paid yet'")
        rec, ledger = reconcile(since=args.since, floor=args.floor,
                                paid_only=args.refresh_programs)
        # The daily job's log keeps the big series; --report prints them all.
        summary = report(rec, ledger, floor=args.floor, verbose=args.verbose,
                         least=5 if args.report or args.statement else 500)
        if not args.no_write:
            write_calibration(summary, rec, ledger)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
