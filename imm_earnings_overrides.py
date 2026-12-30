#!/usr/bin/env python3
r"""imm_earnings_overrides.py — daily earnings CALL-TIME override maintainer.

WHY: KXEARNINGSMENTION markets resolve on what is said DURING the earnings
call, so incentive_mm's cutoff must be the CALL start — but no automated feed
gives call times (Kalshi ticker dates / occurrence and Nasdaq AMC/BMO all
track the RELEASE, which can be a different day). Without a per-event
override the bot falls back to midnight-ET-of-ticker-date and the event dies
the night before its call (bit GOOGL/TSLA/ALK overnight 7/21->7/22).

WHAT: for every ACTIVE KXEARNINGSMENTION event with no override yet, find
the company's own announcement of the call (earnings_announcements: the IR
site's event feed, then its press releases via Nasdaq), else the Nasdaq
earnings calendar, else scrape the settlement-source / IR page for a
"conference call ... <time> ET on <date>" pattern; write resolved times to
run-logs/incentive-mm/event_start_overrides.json (which incentive_mm
hot-reloads each cycle — no restart). An event nothing can date stops
quoting IMM_EARNINGS_UNDATED_LEAD_DAYS before its ticker date. Emails on its own ONLY when something
needs Jack (paste-ready `--set` commands); every run also appends a summary
to overrides_last_runs.json. The 7:20 combined "IMM quotes and overrides"
email (imm_quote_gaps.py) that showed it is off since 10/11, so what the feed
audit did not ask about goes in the next ACTION email (unsent_notes).

USAGE:
  python imm_earnings_overrides.py            # daily run (scheduled 6:45am)
  python imm_earnings_overrides.py --dry      # no write, no email
  python imm_earnings_overrides.py --set KXEARNINGSMENTIONXYZ-26AUG05 \
         "2026-08-05T17:00:00-04:00"          # manual entry (the fallback)

Precedence: env/code overrides in incentive_mm win over this file; file
entries may be re-written by later runs of this script or --set.
"""

import argparse
import json
import os
import re
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import requests

from replace_retry import replace_retry


def _env_from_registry(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except (OSError, ImportError):     # ImportError: non-Windows (tests)
        return ""


for _v in ("ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD"):
    if not os.environ.get(_v):
        _val = _env_from_registry(_v)
        if _val:
            os.environ[_v] = _val

import earnings_announcements  # noqa: E402
import incentive_mm as imm  # noqa: E402
import imm_info_risk  # noqa: E402  (the info-risk gate's verdicts, 2026-12-03)
import imm_shape_join  # noqa: E402  (enroll by shape, P2 2026-12-03)
import imm_quote_trials  # noqa: E402  (what the bot quoted before, P2 2026-12-04)
from incentive_mm import (Alerter, ET, EVENT_OVERRIDES_FILE,  # noqa: E402
                          EVENT_START_OVERRIDES, EXTRA_ALLOW_FILE,
                          _EARNINGS_PREFIX, build_client,
                          load_extra_allow_series, load_file_event_overrides,
                          log, parse_event_date, parse_iso_utc)

# Per-run summary, read by imm_review.py and by this task's next run (unsent_notes).
SUMMARY_FILE = os.path.join(os.path.dirname(EVENT_OVERRIDES_FILE),
                            "overrides_last_runs.json")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "text/html,application/json;q=0.9,*/*;q=0.8"}
MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}
# "conference call/webcast ... at 4:30 p.m. Eastern/ET" with an optional
# nearby "July 22" date. Windows are searched around call/webcast keywords.
TIME_RE = re.compile(
    r"(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\s*"
    r"(?:eastern\b|edt\b|est\b|et\b)", re.I)
# Group 3 is a year printed right after the date ("January 28, 2027"), when the
# page states one. Groups 1-2 are unchanged.
DATE_RE = re.compile(
    r"(january|february|march|april|may|june|july|august|september|october|"
    r"november|december)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d\d))?", re.I)
KEYWORD_RE = re.compile(r"conference call|webcast|earnings call", re.I)


def _year_for(month, day, stated=None, year=None, ref=None):
    """Year for a 'Month DD' read off an IR / press page.

    Order of evidence: a year printed next to the date on the page, then an
    explicit caller year, then the year that puts Month DD CLOSEST to `ref` --
    the event's own date (its ticker date or Kalshi occurrence), else now.

    This replaces a hardcoded default of 2026. From ~mid-December 2026 that
    default stamped every IR-resolved January call a year EARLY; the override
    file is write-once for resolved entries, so the event would then have been
    stood down for its whole life. Taking the year from the wall clock instead
    would fail the other way across the Dec/Jan boundary."""
    if stated:
        return int(stated)
    if year is not None:
        return int(year)
    if ref is None:
        ref = datetime.now(timezone.utc)
    if not isinstance(ref, datetime):            # a plain date
        ref = datetime(ref.year, ref.month, ref.day)
    if ref.tzinfo is not None:
        ref = ref.astimezone(ET).replace(tzinfo=None)
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            gap = abs((datetime(y, month, day) - ref).total_seconds())
        except ValueError:                        # Feb 29 in a non-leap year
            continue
        if best is None or gap < best[0]:
            best = (gap, y)
    return best[1] if best else ref.year


# IR-PAGE LATE GUARD (2026-09-26). The direction of an override error decides
# whether it costs money: an EARLY override only stands the bot down early
# (safe); a LATE one quotes straight through the call (loses money). DATE_RE
# takes the FIRST date in a 600-char window, so a page can be mis-parsed
# ("Senior Notes due March 15, 2031 ... conference call on December 3" reads
# March 15, 2031). Resolving a year-less date to the year nearest the event
# made some mis-parses land LATE where the old hardcoded 2026 landed them
# early. So an IR-page date more than this many days AFTER the event's own
# date is NOT written: the event stays UNRESOLVED -- keeping its default,
# earlier cutoff -- and goes to the ACTION email for a --set. Fail closed;
# never pick another year. IR-page resolutions have been rare (none from
# 2026-07-23 to 2026-09-26), so the cost of caution is a manual --set.
IR_LATE_GUARD_DAYS = int(os.environ.get("IMM_IR_LATE_GUARD_DAYS", "21"))


def ir_date_too_late(dt_et, ref) -> bool:
    """True if an IR-page datetime is implausibly LATE versus the event's own
    date `ref`. Any comparison failure counts as too late (fail closed)."""
    try:
        return (dt_et - ref).total_seconds() > IR_LATE_GUARD_DAYS * 86400
    except Exception:
        return True


def parse_call_time(page_text: str, year=None, ref=None):
    """Best-effort (datetime_ET, evidence) from an IR/press page; None if the
    page doesn't contain BOTH a keyword-adjacent ET time and a nearby date."""
    text = re.sub(r"\s+", " ", page_text)
    for kw in KEYWORD_RE.finditer(text):
        window = text[max(0, kw.start() - 300):kw.end() + 300]
        tm = TIME_RE.search(window)
        dm = DATE_RE.search(window)
        if not tm or not dm:
            continue
        hour = int(tm.group(1))
        minute = int(tm.group(2) or 0)
        if "p" in tm.group(3).lower() and hour != 12:
            hour += 12
        if "a" in tm.group(3).lower() and hour == 12:
            hour = 0
        month = MONTHS[dm.group(1).lower()]
        day = int(dm.group(2))
        try:
            dt_et = ET.localize(datetime(_year_for(month, day, dm.group(3), year, ref),
                                         month, day, hour, minute))
        except ValueError:
            continue
        evidence = window[max(0, tm.start() - 60):tm.end() + 60].strip()
        return dt_et, evidence
    return None


# Earnings RELEASE (the press release / 8-K where a disclosed metric lands) —
# distinct from the CALL. Usually "report ... results ... after market close"
# (-> 4pm ET) or "before market open" (-> ~7am ET), occasionally a stated ET
# time. This is what company-disclosure cutoffs anchor to.
AMC_RE = re.compile(
    r"after\s+(?:the\s+)?(?:market|markets)\s+close|"
    r"after\s+(?:the\s+)?close\s+of\s+(?:the\s+)?markets?|"
    r"after\s+(?:the\s+)?closing\s+bell|post[-\s]?market|after[-\s]?hours", re.I)
BMO_RE = re.compile(
    r"before\s+(?:the\s+)?(?:market|markets)\s+open|"
    r"before\s+(?:the\s+)?(?:market\s+)?opens|"
    r"before\s+(?:the\s+)?opening\s+bell|pre[-\s]?market|premarket", re.I)
REPORT_RE = re.compile(r"report|announce|release|publish", re.I)


# Direct earnings-date lookup by stock ticker, to OVERRIDE Kalshi's often-
# useless settlement source (e.g. fiscal.ai, a data-aggregator homepage). The
# Nasdaq earnings calendar gives the report date + an after-hours/pre-market
# flag == the RELEASE timing (after-hours -> 4pm ET, pre-market -> ~7am ET).
# (A prior Nasdaq resolver was removed for CALL times, where AMC/BMO is the
# release not the call — but for RELEASE cutoffs that is exactly right.)
COMPANY_TICKERS = {
    "KXINTC": "INTC", "KXAMZN": "AMZN", "KXMETA": "META", "KXHOOD": "HOOD",
    "KXHOODA": "HOOD", "KXGOOG": "GOOGL", "KXSCHW": "SCHW", "KXCMG": "CMG",
    "KXCVNA": "CVNA", "KXDPZ": "DPZ", "KXSBUX": "SBUX", "KXRBLX": "RBLX",
    "KXNCLH": "NCLH", "KXLUV": "LUV", "KXWH": "WH", "KXPM": "PM",
    "KXRACE": "RACE", "KXTLN": "TLN", "KXTLNA": "TLN", "KXWING": "WING",
    "KXWINGA": "WING", "KXFSLR": "FSLR", "KXFSLRA": "FSLR", "KXYOU": "YOU",
    "KXBA": "BA", "KXRDDT": "RDDT", "KXCOINBASE": "COIN",
    # Finecon KPI sweep (Jack 2026-09-04 "yes company-KPI set should be in
    # the scan"): these live in incentive_mm._FINECON_KPI_SERIES (the
    # finecon top-N group), not _DEFAULT_COMPANY_SERIES, but their release
    # guard is THIS map + the disclosure sweep below.
    "KXDKS": "DKS", "KXZM": "ZM", "KXURBN": "URBN", "KXLOW": "LOW",
    "KXDG": "DG", "KXAFRM": "AFRM", "KXBBY": "BBY", "KXWSM": "WSM",
    "KXOKTA": "OKTA",
}
_nasdaq_cache: dict = {}


def nasdaq_earnings_for_date(date_iso: str) -> dict:
    """{ticker: time_flag} for a Nasdaq calendar date (cached per run)."""
    if date_iso in _nasdaq_cache:
        return _nasdaq_cache[date_iso]
    out = {}
    try:
        r = requests.get(
            f"https://api.nasdaq.com/api/calendar/earnings?date={date_iso}",
            headers=UA, timeout=15)
        for row in ((r.json() or {}).get("data") or {}).get("rows") or []:
            sym = (row.get("symbol") or "").upper()
            if sym:
                out[sym] = row.get("time") or ""
    except Exception as e:
        log(f"! nasdaq fetch {date_iso} failed: {e}")
    _nasdaq_cache[date_iso] = out
    return out


def nasdaq_release_datetime(ticker: str, now, days: int):
    """Scan the Nasdaq calendar forward `days` days for `ticker`'s next
    earnings -> (datetime_ET, label) with after-hours->4pm ET / pre-market->
    7am ET, or None. Scans from NOW so it's robust to Kalshi's wrong
    occurrence (INTC occ Jul 25 but the real report is Jul 23).

    When Nasdaq has the DATE but no time flag the fallback is 7am ET, NOT
    4pm — see the comment on the else-branch. The label carries a
    provenance_of() guess marker in that case so the sidecar and the digest
    can tell a synthesized hour from a measured one."""
    from datetime import timedelta
    tkr = ticker.upper()
    for i in range(days + 1):
        d = (now + timedelta(days=i)).astimezone(ET).date()
        flag = nasdaq_earnings_for_date(d.isoformat()).get(tkr)
        if flag is None:
            continue
        if "after" in flag:
            hour, label = 16, "after close (4pm ET, Nasdaq)"
        elif "pre" in flag or "before" in flag:
            hour, label = 7, "before open (~7am ET, Nasdaq)"
        else:
            # FAIL SAFE = FAIL EARLY. Jack 2026-08-06, after
            # KXEARNINGSMENTIONCELH-26AUG06. Nasdaq's calendar carried
            # "time-not-supplied" for CELH on 2026-08-02, this branch read 16
            # and wrote "2026-08-06T16:00:00-04:00", and Celsius in fact
            # reported BEFORE the open with an 8:00am ET call — so the cutoff
            # had not passed, the bot quoted 15 markets straight through a live
            # call with the Q2 results already public, and Jack had to stop it
            # by hand at 12:31Z.
            #
            # The two ways of being wrong are NOT symmetric and this branch is
            # the only place that choice is made:
            #   guess AMC, truth is BMO -> the bot market-makes through a
            #       morning call against people who have read the print. LOSES
            #       MONEY, and the loss scales with how good the pool is.
            #   guess BMO, truth is AMC -> the bot stands down at 06:50 ET and
            #       forfeits a day of reward accrual. RISKS NOTHING.
            # Same asymmetry as the override-vs-ticker rule established
            # 2026-08-05 on KXEARNINGSMENTIONLLY-26AUG07: EARLY is conservative,
            # LATE is exposure. An unknown hour must therefore land EARLY.
            #
            # 7am (not 6am, not midnight) to stay on the same anchor the
            # measured pre-market branch above already uses in production — a
            # guess should not invent a new number, and going earlier would
            # forfeit accrual on evidence nobody has.
            #
            # "time-not-supplied" is not rare: 106 of 550 rows (19%) on the
            # 2026-08-06 calendar. It is also PROVISIONAL — Nasdaq filled CELH
            # in as "time-pre-market" days later — which is what the
            # provisional re-check in main() exists to pick up, since this
            # value would otherwise be frozen forever by the `covered`
            # short-circuit. Keep a _GUESS_MARKERS substring in the label
            # (below: "time n/a", "fail-safe") or the provenance sidecar
            # silently reclassifies these as measurements.
            hour, label = 7, "time n/a->7am ET BMO assumed (Nasdaq, fail-safe)"
        return ET.localize(datetime(d.year, d.month, d.day, hour, 0)), label
    return None


def parse_release_time(page_text: str, year=None, ref=None):
    """(datetime_ET, label, evidence) for the earnings RELEASE, or None. A
    report+results context with a date, plus after-close (->4pm ET) /
    before-open (->7am ET) / a stated ET time not next to 'call'/'webcast'."""
    text = re.sub(r"\s+", " ", page_text)
    for kw in REPORT_RE.finditer(text):
        window = text[max(0, kw.start() - 60):kw.end() + 320]
        if not re.search(r"result|earnings|quarter|financial", window, re.I):
            continue                              # not an earnings-report context
        dm = DATE_RE.search(window)
        if not dm:
            continue
        month = MONTHS[dm.group(1).lower()]
        day = int(dm.group(2))
        amc, bmo = AMC_RE.search(window), BMO_RE.search(window)
        tm = TIME_RE.search(window)
        near_call = bool(tm) and bool(re.search(
            r"call|webcast", window[max(0, tm.start() - 45):tm.end() + 45], re.I))
        if tm and not near_call:
            hour = int(tm.group(1))
            minute = int(tm.group(2) or 0)
            if "p" in tm.group(3).lower() and hour != 12:
                hour += 12
            if "a" in tm.group(3).lower() and hour == 12:
                hour = 0
            label = "stated ET time"
        elif amc:
            hour, minute, label = 16, 0, "after close (4pm ET)"
        elif bmo:
            hour, minute, label = 7, 0, "before open (~7am ET)"
        else:
            continue
        try:
            dt_et = ET.localize(datetime(_year_for(month, day, dm.group(3), year, ref),
                                         month, day, hour, minute))
        except ValueError:
            continue
        span = amc or bmo or tm
        evidence = window[max(0, span.start() - 55):span.end() + 40].strip()
        return dt_et, label, evidence
    return None


def discover_events(client):
    """Active KXEARNINGSMENTION events from the incentive program feed."""
    events = set()
    cursor = None
    while True:
        params = {"status": "active", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        resp = client.get("/incentive_programs", params=params)
        for p in resp.get("incentive_programs") or []:
            t = p.get("market_ticker", "")
            if t.startswith(_EARNINGS_PREFIX):
                events.add(t.rsplit("-", 1)[0])
        cursor = resp.get("next_cursor")
        if not cursor:
            break
    return sorted(events)


# ---------------------------------------------------------------------------
# STALE-TICKER TRAP autofix (Jack 2026-08-03, after KXEARNINGSMENTIONPGR-26JUL15
# sat dead with 12 markets x $28.67/day of pool). Kalshi stamps "next earnings
# call" events with a ticker date that goes STALE once the quarter moves on: the
# ticker says 26JUL15, the market closes Dec 31, and the bot's midnight-ET
# ticker-date rule therefore sets a cutoff three weeks in the PAST -> _screen
# returns 'cutoff' forever and the event silently never quotes.
#
# Signature: earnings-mention event + ticker date passed + market still OPEN +
# live incentive programs + no override. Those cannot coexist legitimately.
# Nasdaq is retried with a much longer horizon than the normal path (a stale
# event's real call can be a full quarter out), and whatever is left is
# reported with its POOL COST so it cannot be lost in the noise.
STALE_LOOKAHEAD_DAYS = int(os.environ.get("IMM_STALE_LOOKAHEAD_DAYS", "120"))


def discover_stale_ticker_events(client, now):
    """[(event, n_markets, pool_per_day, close_time)] for earnings-mention
    events whose ticker date has passed while the market is still open and
    paying — the trap class that never self-heals."""
    pools, samples = {}, {}
    cursor = None
    while True:
        params = {"status": "active", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        resp = client.get("/incentive_programs", params=params)
        batch = resp.get("incentive_programs") or []
        for p in batch:
            t = p.get("market_ticker", "")
            if not t.startswith(_EARNINGS_PREFIX) or p.get("paid_out"):
                continue
            ev = t.rsplit("-", 1)[0]
            start = imm.parse_iso_utc(p.get("start_date", ""))
            end = imm.parse_iso_utc(p.get("end_date", ""))
            if not start or not end or not (start <= now < end):
                continue
            days = max((end - start).total_seconds() / 86400.0, 1.0 / 24)
            dpd = (p.get("period_reward") or 0) / 10000.0 / days
            cur = pools.setdefault(ev, [0, 0.0])
            cur[0] += 1
            cur[1] += dpd
            samples.setdefault(ev, t)
        cursor = resp.get("next_cursor")
        if not cursor or not batch:
            break

    out = []
    for ev, (n, dpd) in sorted(pools.items()):
        if ev in EVENT_START_OVERRIDES:
            continue
        d = parse_event_date(ev)
        if d is None or d > now:
            continue                       # ticker date still ahead: normal path
        try:
            m = ((client.get_market(samples[ev]) or {}).get("market")) or {}
        except Exception as e:
            log(f"! stale-check market read failed {ev}: {e}")
            continue
        if m.get("status") not in ("active", "open"):
            continue                       # genuinely over, not a trap
        close = imm.parse_iso_utc(m.get("close_time", ""))
        if close is None or close <= now:
            continue
        out.append((ev, n, dpd, close))
    return out


def source_urls(client, event: str):
    """Candidate pages: the series' settlement sources (usually the IR page)."""
    series = event.split("-")[0]
    urls = []
    try:
        resp = client.get(f"/series/{series}")
        for s in (resp.get("series") or {}).get("settlement_sources") or []:
            u = s.get("url")
            if u:
                urls.append(u)
    except Exception as e:
        log(f"! series read failed for {series}: {e}")
    return urls[:3]


# THE COMPANY'S OWN ANNOUNCEMENT (Jack 2026-09-27: "you were able to figure
# out what the earnings call times were, so make sure the fallback can do
# that"). ARITZIA and DPZ sat UNRESOLVED on 41 straight runs while both
# companies had published their dates: Aritzia is on no Nasdaq calendar and its
# IR page is JavaScript-only; Domino's IR site answers scripts with 403 and its
# Oct 13 report sat one day past the Nasdaq window. earnings_announcements
# reads the same notices a person finds -- the IR site's event feed and the
# press releases -- and runs FIRST, because it also carries the real release
# time (Domino's 6:05am, where the Nasdaq pre-market proxy says 7:00).
# An announced date more than this many days past the ticker date is not
# written (a different quarter's notice, or a misparse): LATE is the direction
# that quotes through a call, so it goes to the ACTION email instead.
ANNOUNCED_MAX_LATE_DAYS = int(os.environ.get("IMM_ANNOUNCED_MAX_LATE_DAYS", "45"))


def announced_release(client, ev: str, now, rel=None):
    """(datetime_ET, label, url, note) from the company's own notice of the
    event's call, merged with Nasdaq's calendar reading `rel` when there is
    one, or None. The EARLIER of the two wins; `note` is set when sources put
    the event more than a day apart, for the ACTION email. Never raises."""
    series = ev.split("-")[0]
    sym = (series[len(_EARNINGS_PREFIX):]
           if series.startswith(_EARNINGS_PREFIX) else "")
    try:
        found = earnings_announcements.find_announced(
            sym, source_urls(client, ev), now)
    except Exception as e:                       # noqa: BLE001 -- never fatal
        log(f"! announcement lookup failed for {ev}: {e}")
        return None
    if not found:
        return None
    dt, label, url = found["anchor"], found["label"], found.get("url") or ""
    note = ("the company's press release and its IR event feed disagree"
            if found.get("conflict") else None)
    td = parse_event_date(ev)
    if td is not None and (dt - td).days > ANNOUNCED_MAX_LATE_DAYS:
        log(f"! announced {dt.isoformat()} for {ev} is more than "
            f"{ANNOUNCED_MAX_LATE_DAYS}d past its ticker date; not written "
            f"[{label}] {url}")
        return None
    if rel is not None:
        if abs((rel[0].date() - dt.date()).days) > 1:
            note = f"Nasdaq's calendar says {rel[0]:%a %b %d} [{rel[1]}]"
        dt = min(dt, rel[0])
    return dt, label, url, note


# ---- daily series auto-enrollment (Jack 2026-07-22) -------------------------
# Classify newly-programmed series against the strategy families and enroll
# matches into EXTRA_ALLOW_FILE (hot-reloaded by the bot). Never touches the
# fleet's monthly crypto or anything blocklisted; leftovers go to the email
# as a REVIEW list.
# month must be a real month token ("26FAUSTO" is a hurricane, not a metric);
# requires a letter metric tail directly after the month (26JULDELIV) with NO
# day — real company metrics are month-scoped, while day+tail is the person/
# event pattern (26OCT02JALVAREZ, a boxer — caught as a false positive in the
# first dry run). Bare day-dated events land in the review email instead.
COMPANY_EVENT_RE = re.compile(
    r"^\d{2}(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Z]{2,10}$")
CRYPTO_YEARLY_RE = re.compile(r"^KX[A-Z0-9]{2,8}(MINY|MAXY)$")
# Day-dated event segment (26OCT08) — the dated-observation consumer shape.
DAY_DATED_EVENT_RE = re.compile(
    r"^\d{2}(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2}$")


def classify_series(series: str, sample_ticker: str):
    """-> ('enroll', reason) | ('review', hint) | ('skip', reason)."""
    if series.endswith("MAXMON") or series.endswith("MINMON"):
        return "skip", "fleet monthly crypto"
    if imm.series_blocklisted(series):      # exact-series cuts too (2026-11-01)
        return "skip", "blocklisted (cloud fleet / manual)"
    if imm.endorsement_series(series):      # ENDORSEMENTS (2026-11-26)
        return "skip", "endorsement (not quoted, 2026-11-26)"
    if "MENTION" in series:
        return "enroll", "mention family (tailed variant)"
    if CRYPTO_YEARLY_RE.match(series):
        return "enroll", "crypto yearly min/max"
    if series.startswith("KXTEMP"):
        return "review", "new temp city — needs IMM_TEMP_SERIES override"
    parts = sample_ticker.split("-")
    # Dated-observation consumer families (Jack allowlisted the foot-traffic
    # and app-chart families wholesale 2026-08-31; 2026-09-01 "fix this
    # going forward" after Kalshi added 12 new *APP series overnight): new
    # members are pre-approved by family, so ENROLL them — the no-new
    # company rule below is about earnings-release companies, not these.
    # The day-dated event + T-threshold strike shape keeps unrelated
    # *FT/*APP-ending series (KXNFLDRAFT-26APR30-<person>) in review; the
    # bot clones family guards via FAMILY_OVERRIDE_PARENTS at refresh.
    if (series.endswith(_CONSUMER_OBS_SUFFIXES) and len(parts) >= 3
            and DAY_DATED_EVENT_RE.match(parts[1])
            and parts[2].startswith("T")):
        return "enroll", "dated-observation consumer family (FT/APP)"
    if len(parts) >= 2 and COMPANY_EVENT_RE.match(parts[1]) and len(series) <= 14:
        # NO-NEW company rule (Jack 2026-07-28): the bot no longer admits
        # fresh company markets, so the classifier must not ALLOW new company
        # series either — surface in REVIEW for visibility instead. (The
        # bot-side NO_NEW_SERIES gate covers already-allowed series; this
        # closes the front door for brand-new tickers.)
        return "review", "company/consumer shape — NOT enrolled (no-new company rule 7/28)"
    return "review", "unclassified"


# THE FAMILY TEST, ONE FOR BOTH CHECKS (Jack 2026-12-15: "Yes, build it", on
# "both checks would share one family test so they can't disagree again"). The
# upcoming-wave check (wave_detect.py --upcoming, every 15 min) saw KXSAGNOM's
# 13 award events at 15:03Z, 3 min after Kalshi opened them, judged them by
# category alone (Entertainment: no wave has run one) and texted Jack "your
# call"; the 15:20Z family watch then enrolled the series in the awards
# family by its Kalshi tag (his 10/12 rule) without asking. KXGAMEAWARDS
# (11/18) and KXGOODREADS (11/25) went the same way. review_family is the
# enroller's own chain, moved here unchanged so wave_detect can ask it too:
# a series one of these families takes at the next family-watch run is the
# family's (MEMBER), never a new shape.

def review_family(client, series: str, sample: str, se: dict, tickers=None):
    """Which automatic family takes a REVIEW series (classify_series said
    'review'): (family, why, entry). `family` is the file it joins (election,
    finecon, graduate, mention, nfl, league, awards, politics) with `why` its
    enrolled reason and `entry` its file entry (None for a plain series
    list); 'skip' when it is never enrolled (`why` says why); '' when no
    family takes it (`why` = what its review row adds, '' for nothing).
    `se` is Kalshi's /series record; `tickers` its paying markets (the
    politics test reads them; default [sample]). Reads Kalshi only through
    client.get, for the mention / NFL / league / politics tests."""
    # an endorsement by its Kalshi title (Jack 2026-11-26: "endorsements
    # ... should not quote as part of politics since they can be picked off
    # easily"): never enrolled, whatever its name -- the bot's scan refuses
    # it too (incentive_mm.endorsement_title)
    if imm.endorsement_title(se.get("category"), se.get("title")):
        return "skip", "an endorsement market (2026-11-26)", None
    gfam, gwhy = graduate_auto_family(series, sample, se)
    if series not in imm.ELECTION_EXCLUDE and se.get("category") == "Elections":
        return "election", ELECTION_ENROLL_WHY, None
    if imm.series_is_carbon_arc(se):
        return "finecon", "Carbon Arc source -> finecon group", None
    if imm.GRADUATE_AUTO and gfam:
        return "graduate", GRADUATE_AUTO_WHY[gfam], graduate_auto_entry(gfam, sample, se)
    if imm.MENTION_AUTO and se.get("category") == "Mentions":
        why_not = mention_auto_why_not(client, series, sample, se)
        if not why_not:
            return "mention", MENTION_AUTO_WHY, None
        return "", f"mentions: {why_not}", None
    if imm.NFL_AUTO_ENABLE and series.startswith("KXNFL"):
        entry, why_not = nfl_auto_entry_for(client, series, sample, se)
        if entry is not None:
            return "nfl", nfl_auto_why(entry), entry
        return "", f"nfl auto: {why_not}", None
    if imm.LEAGUE_AUTO_ENABLE and (imm.series_league(series)
                                   or "Esports" in (se.get("tags") or [])):
        entry, why_not = league_auto_entry_for(client, series, sample, se)
        if entry is not None:
            return "league", league_auto_why(entry), entry
        return "", f"league auto: {why_not}", None
    if imm.AWARDS_AUTO and awards_tagged(se):
        why_not = awards_auto_why_not(series, sample, se)
        if not why_not:
            return "awards", AWARDS_ENROLL_WHY, None
        return "", f"awards: {why_not}", None
    if imm.POLITICS_AUTO and se.get("category") == "Politics":
        why_not, word = politics_auto_why_not(client, series, list(tickers or []) or [sample], se)
        if not why_not:
            return ("politics", f"{POLITICS_AUTO_WHY} (\"{word}\")",
                    {"title": se.get("title") or "", "word": word, "sample": sample})
        return "", f"{gwhy + '; ' if gwhy else ''}politics: {why_not}", None
    return "", gwhy, None


def family_for(client, series: str, sample: str, se: dict, tickers=None) -> Tuple[str, str]:
    """THE FAMILY TEST the enroller and the wave check share: (family, why)
    for the automatic family that takes `series` at the family watch's next
    run (classify_series' name families as 'extra-allow', then review_family),
    ('', why not) when none does. What the enroller checks before it is the
    caller's to check: a series the bot already allows, the info-risk gate,
    a family-suffix series awaiting the bot's source verdict, and the shape
    join (it needs the info-risk read's shape, written by the same run)."""
    verdict, why = classify_series(series, sample)
    if verdict == "enroll":
        return "extra-allow", why
    if verdict == "skip":
        return "", why
    fam, fwhy, _entry = review_family(client, series, sample, se, tickers)
    if fam in ("", "skip"):
        return "", fwhy or why
    return fam, fwhy


def enroll_new_series(client, dry: bool, dash_get=None,
                      join_failed: Optional[list] = None):
    """Returns (enrolled, review) lists for the email: `enrolled` holds only the
    series whose family file was written. A join whose file did not write goes
    in `join_failed` (if given) as (series, why, sample, family, error) -- see
    _join. `dash_get()`: the IMM dashboard's data object (or None), read only
    for a shape join (default: read from the bot's status folder)."""
    load_extra_allow_series()
    imm.load_election_extra_series()
    imm.load_nfl_auto_series()
    imm.load_league_auto_series()
    imm.load_awards_extra_series()
    imm.load_graduate_auto_series()
    imm.load_mention_auto_series()
    imm.load_politics_auto_series()
    imm.load_quote_trials()
    imm.load_shape_auto_series()
    seen: dict = {}
    paying: dict = {}                 # series -> every paying market ticker
    # ...and the UPCOMING programs (Jack 2026-11-12: "since we can now see
    # upcoming markets, you can prepare to quote them when they're turned
    # on"): a series is classified and enrolled before its first program
    # starts, so the bot quotes it from the start instead of after the next
    # watch run. Enrolling early changes nothing until then -- the bot only
    # quotes markets with a live program. IMM_UPCOMING=0: active only.
    statuses = (("active", 200),) + ((("upcoming", 1000),)
                                     if getattr(imm, "UPCOMING_ENABLE", False) else ())
    for status, limit in statuses:
        cursor = None
        for _page in range(500):
            params = {"status": status, "limit": limit}
            if cursor:
                params["cursor"] = cursor
            resp = client.get("/incentive_programs", params=params)
            for p in resp.get("incentive_programs") or []:
                t = p.get("market_ticker", "")
                s = t.split("-")[0]
                if s and s not in seen:
                    seen[s] = t
                if s and t not in paying.setdefault(s, []):
                    paying[s].append(t)
            cursor = resp.get("next_cursor")
            if not cursor:
                break
    LAST_PAYING.clear()
    LAST_PAYING.update(paying)                # THE ROW CHECK reads every paying event
    # THE INFO-RISK GATE (Jack 2026-12-03, P1: incentive_mm, search INFO-RISK
    # GATE): every programmed series' verdict -- one person or office decides
    # it, when it chooses, or not -- read when due (a new series this run, a
    # verdict over a week old a few at a time), BEFORE anything below enrolls.
    # A failed read keeps the verdicts on file; a series never read is open.
    newly_held: List[str] = []
    verdicts: dict = {}
    try:
        verdicts, newly_held, newly_open = imm_info_risk.run_sweep(
            client, series=list(seen), dry=dry, log=log)
        if dry:                       # nothing written: hold them in this run only,
            # read as the bot reads the file: Jack's keeps apply, and with no
            # keep file nothing is held (r3 2026-12-05: a dry run held what the
            # real run let through)
            imm.load_info_risk(verdicts)
        else:
            imm.load_info_risk()
    except Exception as e:                           # noqa: BLE001
        log(f"! info-risk sweep failed ({e!r}); the verdicts on file stand")
        verdicts = verdicts or imm_info_risk.load_verdicts()
    enrolled, review = [], []
    additions = []
    list_only = []                    # allowed by the wave list alone (below)
    info_held = []                    # held by the info-risk gate (Jack's weekly list)
    # UNREAD WAITS (r4 2026-12-05): with the gate on and armed (Jack's keep file
    # there), a series this run's sweep did not read -- past its RUN_MAX_NEW, or
    # a read that failed -- waits for its read: enrolled unread ("no verdict =
    # open"), it quoted until a later sweep held it. The bot keeps "no verdict =
    # open" for what a family already holds.
    info_waiting = []
    gate_armed = imm.info_risk_gate_on() and os.path.exists(imm.info_risk_paths()[1])
    for s, sample in sorted(seen.items()):
        if imm.IncentiveMarketMaker._allowed(sample):
            if allowed_by_wave_list_only(sample):
                list_only.append((s, sample))
            continue                      # already covered somewhere
        # the INFO-RISK GATE holds it: no family file takes it (a family that
        # already holds it keeps its row, so Jack's keep -- or an open verdict
        # on a later read -- puts it back at once), and it waits on Jack's
        # weekly list instead of the review email
        if imm.info_risk_held(s) is not None and not imm.info_risk_hand_listed(s):
            info_held.append(s)
            continue
        if gate_armed and s not in verdicts and not imm.info_risk_hand_listed(s):
            info_waiting.append(s)
            continue
        # A family-suffix series the bot has not source-verified yet
        # (2026-09-22, incentive_mm.ALLOW_FAMILY_SUFFIXES): the bot's own
        # refresh admits or rejects it within the hour; classifying it here
        # could only write a Carbon Arc sibling into the finecon file, where
        # the loader now refuses it anyway. A verified NON-member (the
        # KXAMAZONADS lawsuit binary) falls through and is classified like
        # any other series.
        if imm.series_family_suffix(s) and imm.family_verdict(s) is None:
            continue
        verdict, why = classify_series(s, sample)
        if verdict == "enroll":
            additions.append(s)
            enrolled.append((s, why, sample))
        elif verdict == "review":
            review.append((s, why, sample))
    # Carbon Arc self-extension (Jack 2026-09-05 "yes self-extend carbon
    # arc"): a REVIEW series whose Kalshi settlement source is Carbon Arc
    # (NOT the *CC / *ADS / *POS name-pattern families: since 2026-09-10
    # (CC) and 2026-09-22 (ADS, POS) the bot allows those into the NORMAL
    # book by suffix + its own Carbon Arc source verdict --
    # incentive_mm.ALLOW_FAMILY_SUFFIXES -- so `_allowed` above skips the
    # verified members and the pending-verdict skip holds the rest back;
    # the bot's loader also refuses family-suffix names from the finecon
    # file, so nothing written here could re-absorb them.)
    # is a dated-observation vendor print — the finecon class — so it
    # joins the finecon group file (hot-reloaded by the bot into
    # FINECON_SERIES: group walk, caps, guards, allowance) instead of
    # waiting in the review email. One /series read per NOVEL series per
    # run; everything already allowed was skipped above, so the steady
    # state is zero reads.
    # Elections by Kalshi category (Jack 2026-10-05, after the 21:02Z batch
    # left 13 of its 15 Elections series unquoted): a REVIEW series Kalshi
    # files under "Elections" joins the election family through
    # incentive_mm.ELECTION_EXTRA_FILE (hot-reloaded), less the 9/28
    # carve-outs (ELECTION_EXCLUDE). It still needs a verified ELECTION_DATES
    # row to quote -- the email's ACTION list names it. Same /series read as
    # the Carbon Arc check below, so still one read per novel series.
    # Awards by Kalshi tag (2026-10-12), the same read: see AWARDS_KALSHI_TAGS;
    # and the graduate families by source / contract: graduate_auto_family.
    fin_additions = []
    elec_additions = []
    nfl_additions: dict = {}
    league_additions: dict = {}
    awards_additions = []
    grad_additions: dict = {}
    mention_additions = []
    politics_additions: dict = {}
    still_review = []
    for s, why, sample in review:
        se = series_meta(client, s)
        # THE FAMILY TEST (review_family): the wave check asks the same one
        fam, fwhy, entry = review_family(client, s, sample, se, paying.get(s))
        if fam == "skip":
            log(f"not enrolled, {fwhy}: {s} -- {se.get('title') or ''}")
            continue
        if not fam:
            still_review.append((s, f"{why}; {fwhy}" if fwhy else why, sample))
            continue
        enrolled.append((s, fwhy, sample))
        if fam == "election":
            elec_additions.append(s)
        elif fam == "finecon":
            fin_additions.append(s)
        elif fam == "graduate":
            grad_additions[s] = entry
        elif fam == "mention":
            mention_additions.append(s)
        elif fam == "nfl":
            nfl_additions[s] = entry
        elif fam == "league":
            league_additions[s] = entry
        elif fam == "awards":
            awards_additions.append(s)
        elif fam == "politics":
            politics_additions[s] = entry
    # ENROLL BY SHAPE (P2, Jack 2026-12-03: "a new series whose category,
    # settlement source and strike structure match an enrolled family joins
    # it. It inherits the family's fair value, dating, size, caps, release
    # pause and correlated group"): a series no family above took joins the
    # one family a list admits with exactly its shape -- Kalshi's category,
    # contract, settlement sources, frequency and strike types, read with its
    # info-risk verdict -- when none of that family's name-keyed rules would
    # treat it otherwise (imm_shape_join.find_sibling; its review row says
    # why not when a sibling has its shape). A finecon sibling's series joins
    # the finecon file; any other joins incentive_mm.SHAPE_AUTO_FILE on its
    # sibling's guard set. IMM_SHAPE_AUTO=0, or shape_auto_off.txt in
    # STATUS_DIR (incentive_mm's OFF FILES): off.
    # A series the bot quoted before is not new: no rule admits it now because
    # a decision took it out (Jack's, or a rule's), which a join does not
    # undo (imm_quote_trials.quoted_series, 2026-12-04: KXEIACRUDEW, cut by
    # Jack 11/19, has its shape siblings' kind of name)
    shape_additions: dict = {}
    if still_review and imm.shape_auto_on():   # (its OFF FILES too, r3 12/05)
        shapes = {x: v.get("shape") for x, v in verdicts.items()
                  if isinstance(v, dict) and v.get("shape")}
        quoted: Optional[dict] = None
        dash_read = False
        kept = []
        for s, why, sample in still_review:
            try:
                sib, kind, jwhy = imm_shape_join.find_sibling(imm, s, shapes, seen)
            except Exception as e:                   # noqa: BLE001
                sib, kind, jwhy = None, "", f"the shape check failed ({type(e).__name__})"
            if sib is not None:
                if not dash_read:                    # once a run, and only for a join
                    dash_read = True
                    D = (dash_get or (lambda: imm_quote_trials.load_dashboard(imm.STATUS_DIR)))()
                    quoted = imm_quote_trials.quoted_series(D) if D else None
                if quoted is None:
                    sib, jwhy = None, ("no dashboard read, so whether the bot quoted it before "
                                       "is not known: asked again next run")
                elif s in quoted:
                    sib, jwhy = None, imm_quote_trials.quoted_why(quoted[s])
            if sib is None:
                kept.append((s, why if jwhy in imm_shape_join.NO_MATCH
                             else f"{why}; shape: {jwhy}", sample))
            elif kind == "finecon":
                fin_additions.append(s)
                enrolled.append((s, f"the shape of {sib}'s family -> finecon group", sample))
            else:
                shape_additions[s] = imm_shape_join.entry(
                    sib, shapes[s], (verdicts.get(s) or {}).get("title") or "")
                enrolled.append((s, f"the shape of {sib}'s family -> its guard set "
                                    f"({imm.SHAPE_AUTO_FILE})", sample))
        still_review = kept
    review = still_review
    # A series the wave list alone admits still joins the election family when
    # Kalshi files it under Elections (2026-11-11, w1111-statenom: the 24/7 wave
    # check listed KXSENATENOM, KXGOVNOM and 7 state-race series at 16:08Z, so
    # the skip above passed them over, and the bot's entry screen -- the
    # family's 1-99c band is not theirs -- kept 231 listed long shots dark;
    # Jack: "if new 2028 markets come online, they should be quoted"). The
    # list admits only its MARKETS, so nothing else changes for them: any other
    # category is left as it was (no review row, no file), and a listed
    # election market keeps the list's stop as its cutoff. One /series read
    # per such series per run.
    for s, sample in list_only:
        if s in imm.ELECTION_EXCLUDE or imm.info_risk_held(s) is not None:
            continue
        se = series_meta(client, s)
        if se.get("category") == "Elections" and \
                not imm.endorsement_title(se.get("category"), se.get("title")):
            elec_additions.append(s)
            enrolled.append((s, ELECTION_LISTED_ENROLL_WHY, sample))
    if info_waiting:
        log(f"info-risk gate: {len(info_waiting)} paying series wait on their info-risk read "
            f"before they enroll: {', '.join(sorted(info_waiting)[:15])}"
            + (f" (+{len(info_waiting) - 15})" if len(info_waiting) > 15 else ""))
    if info_held:
        log(f"info-risk gate: {len(info_held)} paying series held out of enrollment"
            + (f"; newly held this run: {', '.join(sorted(newly_held))}" if newly_held else "")
            + " (python imm_info_risk.py --held)")
    if elec_additions and not dry:
        if _join("election", _merge_series_file, imm.election_extra_path(),
                 elec_additions, enrolled, join_failed):
            log(f"election-enrolled {len(elec_additions)} Kalshi Elections "
                f"series -> {imm.election_extra_path()}")
    if fin_additions and not dry:
        if _join("finecon", _merge_series_file, imm.FINECON_EXTRA_FILE,
                 fin_additions, enrolled, join_failed):
            log(f"finecon-extended {len(fin_additions)} Carbon Arc series -> "
                f"{imm.FINECON_EXTRA_FILE}")
    if additions and not dry:
        if _join("extra-allow", _merge_series_file, EXTRA_ALLOW_FILE,
                 additions, enrolled, join_failed):
            log(f"enrolled {len(additions)} new series -> {EXTRA_ALLOW_FILE}")
    if nfl_additions and not dry:
        if _join("nfl auto", _merge_nfl_auto_file, imm.nfl_auto_path(),
                 nfl_additions, enrolled, join_failed):
            log(f"nfl-auto-enrolled {len(nfl_additions)} series -> {imm.nfl_auto_path()}")
            try:
                nfl_auto_notify(nfl_additions)
            except Exception as e:                       # noqa: BLE001
                log(f"! nfl auto enrollment email failed: {e!r}")
    if league_additions and not dry:
        if _join("league auto", _merge_nfl_auto_file, imm.league_auto_path(),
                 league_additions, enrolled, join_failed):
            log(f"league-auto-enrolled {len(league_additions)} series "
                f"({', '.join(sorted(league_additions))}) -> {imm.league_auto_path()}")
            try:
                league_auto_notify(league_additions)
            except Exception as e:                       # noqa: BLE001
                log(f"! league auto enrollment email failed: {e!r}")
    if awards_additions and not dry:
        if _join("awards", _merge_series_file, imm.awards_extra_path(),
                 awards_additions, enrolled, join_failed):
            log(f"awards-enrolled {len(awards_additions)} Kalshi award-tagged "
                f"series -> {imm.awards_extra_path()}")
    if grad_additions and not dry:
        if _join("graduate", _merge_nfl_auto_file, imm.graduate_auto_path(),
                 grad_additions, enrolled, join_failed):
            log(f"graduate-enrolled {len(grad_additions)} series "
                f"({', '.join(sorted(grad_additions))}) -> {imm.graduate_auto_path()}")
    if mention_additions and not dry:
        if _join("mention", _merge_series_file, imm.mention_auto_path(),
                 mention_additions, enrolled, join_failed):
            log(f"mention-enrolled {len(mention_additions)} single-event Mentions "
                f"series ({', '.join(sorted(mention_additions))}) -> {imm.mention_auto_path()}")
    if shape_additions and not dry:
        # never the rest of this pass, nor the task's release phases after it
        # (landing review 2026-12-04): a shape file that will not write is a
        # failed join like any other (_join), its series out of `enrolled` --
        # the next run asks again
        if _join("shape", imm_shape_join.merge_shape_file, imm.shape_auto_path(),
                 shape_additions, enrolled, join_failed):
            log(f"shape-enrolled {len(shape_additions)} series ("
                + ", ".join(f"{k} as {v['sibling']}" for k, v in sorted(shape_additions.items()))
                + f") -> {imm.shape_auto_path()}")
    if politics_additions and not dry:
        if _join("politics", _merge_series_file, imm.politics_auto_path(),
                 politics_additions, enrolled, join_failed):
            log(f"politics-enrolled {len(politics_additions)} Politics series "
                f"({', '.join(sorted(politics_additions))}) -> {imm.politics_auto_path()}")
            try:
                politics_auto_notify(politics_additions)
            except Exception as e:                       # noqa: BLE001
                log(f"! politics auto enrollment email failed: {e!r}")
    return enrolled, review


def _join(family: str, merge, path: str, additions, enrolled: list,
          failed: Optional[list] = None) -> bool:
    """merge(path, additions): one family's joins into its file; True once
    written. A file that will not write stops only its own family (2026-12-05,
    "Make the 6:45 enroller survive one failed step"): each of its series is
    logged ENROLL FAILED with the error, comes out of `enrolled` -- it is not
    enrolled, and the next run asks again -- and goes in `failed` as (series,
    why, sample, family, error); then False, and the caller goes on to the next
    family. Before, the first such file ended the pass, and with it the 6:45
    task's release, call and broadcast phases."""
    try:
        merge(path, additions)
        return True
    except Exception as e:                                   # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        names = set(additions)
        rows = {r[0]: r for r in enrolled}
        for s in sorted(names):
            _s, why, sample = rows.get(s, (s, "", ""))
            log(f"! ENROLL FAILED {s} ({why}) e.g. {sample}: the {family} join did not "
                f"write ({err}); not enrolled, asked again next run")
            if failed is not None:
                failed.append((s, why, sample, family, err))
        enrolled[:] = [r for r in enrolled if r[0] not in names]
        return False


# THE POLITICS FAMILY BY KALSHI CATEGORY (Jack 2026-11-06: "go through the
# batch one by one, auto-enroll the ones that are quotable / without pickoff
# risk into Politics family. make sure this is a rule going forward"). A
# REVIEW series Kalshi files under Politics joins incentive_mm.POLITICS_AUTO_
# FILE (hot-reloaded; the bot's rules are documented there) when its outcome
# is decided by a PUBLIC LEGISLATIVE PROCESS -- his 10/22 line, "One-off news
# is ok if it's not easy to be adversely selected against": a bill or law
# passing, a repeal, a Senate rules change, a state compact, judges
# confirmed over a year. Every word of the series
# title, the paying events' titles and every paying market's rules is read:
#   - one _POLITICS_PROCESS_RE word somewhere, and
#   - no _POLITICS_INSIDER_RE word anywhere -- the ways the answer reaches
#     insiders first or arrives in one announcement: a personnel pick (chair,
#     ranking member, leader, nominees), an executive act (orders, tariffs
#     "of"/"on", vetoes, pardons, emergencies), a court ruling, a regulator's
#     approval (commission, board of, authority), a shutdown or funding
#     deadline, a coalition or confidence vote, a poll or average, an
#     impeachment (Jack 2026-11-06, after KXIMPEACH: "Yes, drop it" -- one
#     House vote, or the news that it is coming, moves every strike at once);
#   - no person / company / entity strike (custom_strike: a "who" market);
#   - no live-feed settlement source (sources_are_live);
#   - no paying market closing within POLITICS_AUTO_MIN_DAYS (a vote that
#     close is quoted through live).
# The 11/06 batch read this way, one by one: IN -- KXFBUSTER, KXSCOTUSEXPAND-
# LAW, KXTARIFFREPEAL, KXROEHOUSE, KXDCSTATEHOODHOUSE, KXNPVICSTATES,
# KXITALYEXITTAX, KXLOCALLAW, KXGOPIMPEACHVOTES, KXTRUMPGOPCONVICT,
# KXJUDGECOUNTYEAR; OUT -- the committee posts (KXSHELPRM, KXSJUDICIARYRM,
# KXSBANKINGCHAIR, KXOVERSIGHTRM, KXHAGCHAIR, KXHEDUCATIONCHAIR,
# KXHJUDICIARYRM), KXNRCCCHAIR, KXLAMEDUCKCONF (en bloc confirmations: one
# cloture filing moves every strike), KXGOVTSHUTLENGTH, the executive /
# court / regulator one-offs and the weekly trackers. One bulk /markets read
# plus up to POLITICS_AUTO_MAX_EVENTS /events reads per novel series; a
# refused series is read again next run (cheap: it stops at the first
# refusing event). Each enrollment is emailed (IMM-POLITICS) so a wrong one
# can be pulled: IMM_POLITICS_AUTO_EXCLUDE, or delete it from the file.
POLITICS_AUTO_WHY = ("Kalshi Politics category, decided by a public legislative "
                     "process -> politics auto family")
POLITICS_AUTO_MIN_DAYS = 14
POLITICS_AUTO_MAX_EVENTS = 3
# "Bill" before a capitalised word is a first name, not a bill: on 2026-12-19
# the family took KXDOJEPSTEINLIST ("Who will be named in new DOJ Epstein
# files?") on "If Bill Gates is named ..." and quoted it all day for two days
# (Jack 2026-12-21: "Should move to nights only and fix root issue").
_POLITICS_PROCESS_RE = re.compile(
    r"\b((?!(?-i:Bill)\s+(?-i:[A-Z][a-z]))bills?|laws?|legislation|legislatures?|"
    r"(?-i:Acts?)|enact\w*|repeal\w*|"
    r"codif\w*|statehood|compact|filibuster|cloture|constitutional amendment|"
    r"amend(?:s|ed|ing)? the constitution|ratif\w*|"
    r"judges? (?:are |is |were |was )?confirmed|confirm\w* by the (?:u\.s\. )?senate|"
    r"senate (?:votes? to )?confirm\w*)\b", re.I)
_POLITICS_INSIDER_RE = re.compile(
    r"\b(chair\w*|ranking member|leader\w*|speaker|whip|nominee\w*|nominat\w*|"
    r"appoint\w*|announc\w*|resign\w*|retire\w*|step(?:s|ping)? down|fired?|"
    r"expel\w*|censur\w*|pardon\w*|commut\w*|endorse\w*|cabinet|secretary|"
    r"ambassador|charged|indict\w*|arrest\w*|lawsuits?|sues?|sued|plaintiffs?|"
    r"court of appeals|circuit|district court|injunction|unconstitutional|"
    r"struck down|strike down|invalidat\w*|vacat\w*|rulings?|"
    r"executive orders?|proclamation|presidential actions?|invok\w*|declar\w*|"
    r"emergenc\w*|martial|tariffs? (?:of|on)|vetoe?s?|vetoed|"
    r"shutdown|shut down|appropriations|continuing resolution|government funding|"
    r"debt (?:ceiling|limit)|coalition|unity government|government formation|"
    r"confidence|regulators?|commission|board of|authority|"
    r"polls?|polling|approval rating|average|favorab\w*|impeach\w*|"
    # one person or office decides (Jack 2026-12-02, "Yes, block all 10"): one
    # nominee's confirmation ("confirmed as", "Senate confirm Kirk as", "to the
    # position of"; a judge COUNT -- "judges ... confirmed in 2027" -- stays in),
    # a count of the bills the President signs, a session the governor calls
    r"confirm(?:ed|ation)? as|senate confirms? (?:\S+ ){1,4}as|to the position of|"
    r"bills signed|signs? (?:above|at least|more than|over|fewer than|below|exactly) \d+ bills|"
    r"special (?:legislative )?sessions?)\b", re.I)
_POLITICS_WHO_STRIKES = ("person", "company", "entity", "candidate", "nominee", "name",
                         "subject")  # KXDOJEPSTEINLIST 2026-12-21: {"Subject": a person}


def politics_auto_why_not(client, series: str, tickers, se: dict,
                          now: Optional[datetime] = None) -> Tuple[str, str]:
    """('', the deciding process word) when the politics family takes a
    Politics-category series, else (why not, ''): a carve-out, the
    blocklist, a live source, an insider word, a "who" strike, a market
    closing within POLITICS_AUTO_MIN_DAYS, no process word, or an unread
    market / event (review, retried next run)."""
    now = now or datetime.now(timezone.utc)
    if series in imm.POLITICS_AUTO_EXCLUDE:
        return "carved out (incentive_mm.POLITICS_AUTO_EXCLUDE)", ""
    # out as news-driven (POLITICS: NEWS-DRIVEN OUT, 2026-11-28): never taken back
    imm.load_politics_news_out()
    ev = imm.politics_news_out(series)
    if ev:
        return (f"news-driven, out of the Politics family since "
                f"{str(ev.get('at') or '?')[:10]} ({ev.get('why') or ev.get('source')})", "")
    # series_blocklisted: an exact-series cut ("<series>-", KXONIONACT
    # 2026-12-02) is blocklisted too, which a bare startswith never sees
    if "MENTION" in series or imm.series_pattern_blocked(series) \
            or imm.series_blocklisted(series):
        return "blocklisted", ""
    if imm.sources_are_live(imm.series_source_blobs(se)):
        return "settles on a live feed", ""
    texts = [("the series title", str(se.get("title") or ""))]
    try:
        ms = (client.get("/markets", params={"tickers": ",".join(list(tickers)[:100])})
              or {}).get("markets") or []
    except Exception as e:                           # noqa: BLE001
        return f"markets unread ({type(e).__name__})", ""
    if not ms:
        return "markets unread (none returned)", ""
    events: List[str] = []
    for m in ms:
        t = m.get("ticker") or "?"
        for k, v in (m.get("custom_strike") or {}).items():
            if any(w in str(k).lower() for w in _POLITICS_WHO_STRIKES):
                return (f"a \"who\" market ({t}: {k} = {v}): whoever decides it "
                        f"knows first", "")
        close = imm.parse_iso_utc(m.get("close_time") or "")
        if close is not None and close - now < timedelta(days=POLITICS_AUTO_MIN_DAYS):
            return (f"{t} closes {close:%Y-%m-%d}, within {POLITICS_AUTO_MIN_DAYS} days: "
                    f"its vote would be quoted live", "")
        texts.append((f"{t}'s rules", str(m.get("rules_primary") or "")))
        ev = m.get("event_ticker")
        if ev and ev not in events:
            events.append(ev)
    for ev in events[:POLITICS_AUTO_MAX_EVENTS]:
        try:
            e = (client.get(f"/events/{ev}") or {}).get("event") or {}
        except Exception as ex:                      # noqa: BLE001
            return f"event {ev} unread ({type(ex).__name__})", ""
        texts.append((f"{ev}'s title", f"{e.get('title') or ''} / {e.get('sub_title') or ''}"))
    word = ""
    for where, text in texts:
        m = _POLITICS_INSIDER_RE.search(text)
        if m:
            return (f"decided by one call, or known first by insiders "
                    f"(\"{m.group(0)}\" in {where})", "")
        if not word:
            p = _POLITICS_PROCESS_RE.search(text)
            if p:
                word = p.group(0)
    if not word:
        return ("no public legislative process in its terms (a bill, a law, a repeal, "
                "a Senate rule)", "")
    return "", word


def politics_auto_notify(additions: dict) -> None:
    """One email for the Politics series just enrolled."""
    n = len(additions)
    subject = (f"IMM: {n} Politics series auto-enrolled -- "
               f"{', '.join(sorted(additions))}")
    lines = [subject, ""]
    for s_, e in sorted(additions.items()):
        lines.append(f"- {s_}: {e.get('title') or '(no title)'} -- decided by a public "
                     f"legislative process (\"{e.get('word')}\"); e.g. {e.get('sample')}")
    lines += ["",
              "The Politics family's rule (Jack 2026-11-06): Kalshi's Politics category, "
              "decided in the open -- a bill or law, a repeal, a Senate rule -- and never "
              "a personnel pick, an executive act, a court ruling, a regulator's approval, "
              "a shutdown deadline, a poll or an impeachment. Quoted at x1 "
              "on the global spec, at the touch.",
              f"To pull one: add it to IMM_POLITICS_AUTO_EXCLUDE, or delete it from "
              f"{imm.politics_auto_path()} (the bot reloads it within one refresh), or "
              f"ask Claude."]
    imm.Alerter("IMM-POLITICS", live=True).send_message("\n".join(lines), subject)


# SINGLE-EVENT MENTIONS BY KALSHI CATEGORY (Jack 2026-10-13: "build 3 Mentions
# as auto-family (but dont include things like KXTRUMPSAY / -COMPANY / -MONTH
# that require it's own rules and run a week or month with no broadcast to
# stop before. only trade single events"). A REVIEW series Kalshi files under
# Mentions (a MENTION-named one never gets here: classify_series enrolls it
# as a mention family) joins incentive_mm.MENTION_AUTO_FILE (hot-reloaded;
# the bot's rules are documented there) when it is ONE event. A WINDOW --
# "anything said before <date>" -- has no broadcast to stand down before, so
# it stays in review: the TRUMPSAY contract (KXTRUMPSAY / -COMPANY / -MONTH /
# -COUNTRY ...), a week / month in the series or event title ("What will
# Trump say this week?", "... in October?"), or an event sub-title reading
# "Before <date>" (Kalshi's for every TRUMPSAY event). The event ticker must
# name a day too (the bot is out at 00:00 ET the day before it, unless a
# start is known); one GET /events per novel series.
MENTION_AUTO_WHY = ("Kalshi Mentions category, one event -> mention auto family "
                    "(out 00:00 ET the day before the ticker's day, unless a start is known)")
MENTION_WINDOWED_CONTRACTS = frozenset({"TRUMPSAY"})
_MENTION_WINDOW_RE = re.compile(
    r"\b(this|next|each|every) (week|month)\b|\bweekly\b|\bmonthly\b|"
    r"\bin (january|february|march|april|may|june|july|august|september|"
    r"october|november|december)\b", re.I)
_MENTION_BEFORE_RE = re.compile(r"^\s*(before|by|through|until)\b", re.I)


def mention_auto_why_not(client, series: str, sample: str, se: dict) -> str:
    """'' when the mention auto family takes a Mentions-category series, else
    why not: a carve-out, the blocklist, a window rather than one event, no
    day in the event ticker, or an unreadable event (review, retried)."""
    if series in imm.MENTION_AUTO_EXCLUDE:
        return "carved out (incentive_mm.MENTION_AUTO_EXCLUDE)"
    if imm.series_pattern_blocked(series):
        return "blocklisted (SERIES_BLOCK_PATTERNS)"
    contract = _contract_of(se)
    if contract in MENTION_WINDOWED_CONTRACTS:
        return f"a window, not one event (contract {contract})"
    title = str(se.get("title") or "")
    if _MENTION_WINDOW_RE.search(title):
        return f"a window, not one event ({title!r})"
    event = sample.rsplit("-", 1)[0]
    if imm.parse_event_date(event) is None:
        return "no event day in the ticker"
    try:
        ev = (client.get(f"/events/{event}") or {}).get("event") or {}
    except Exception as e:                           # noqa: BLE001
        return f"event unread ({type(e).__name__})"
    for text in (ev.get("title"), ev.get("sub_title")):
        if text and _MENTION_WINDOW_RE.search(str(text)):
            return f"a window, not one event ({text!r})"
    if _MENTION_BEFORE_RE.search(str(ev.get("sub_title") or "")):
        return f"a window, not one event ({ev.get('sub_title')!r})"
    return ""


# GRADUATE FAMILIES BY KALSHI METADATA (Jack 2026-10-12: "Build 1,2 as auto
# families"). A REVIEW series joins one of two 10/03 graduate families
# through incentive_mm.GRADUATE_AUTO_FILE (hot-reloaded; the bot's rules are
# documented there):
#   portwatch -- a settlement source naming IMF PortWatch, Kalshi's
#                POLITICALSTAT contract and a threshold ladder (T<n>): the
#                shape of the four *WEEKLY strait graduates (KXHORMUZPEAK).
#                KXHORMUZMAX -- WHICH day traffic peaks, OCT05..OCT11 -- and
#                KXSUEZTRAFFIC (a contract of its own) stay in review.
#   econstate -- Kalshi's ECONSTATE / ECONSTATE2 contract with a DAY-dated
#                ticker, so the bot is out at midnight ET of the print day
#                (the 9/02 KXUE lesson: a month-only ticker quotes through
#                the print). All 102 paying on 10/12 settle months out on a
#                print the ticker names; the graduates of the same shape
#                (state jobs, ports, permits) made money in the scan.
# Both pass the scan's own screens first -- SCAN_EXCLUDE_PREFIXES (the 9/02
# rejects, the ERCOT / PJM grid feeds, other bots' families; KXWATECHEMP /
# KXWAAEROEMP left it 2026-10-22 with the release pause) and
# scan_series_meta_verdict (live-feed settlement sources) --
# and incentive_mm.GRADUATE_AUTO_EXCLUDE (the 10/03 left-behind).
GRADUATE_AUTO_WHY = {
    "portwatch": "IMF PortWatch source -> strait traffic family (graduate rules)",
    "econstate": "Kalshi ECONSTATE contract -> state statistics family (graduate rules)"}
_THRESHOLD_STRIKE_RE = re.compile(r"T\d+(\.\d+)?")


def _contract_of(se: dict) -> str:
    return str(se.get("contract_url") or "").rsplit("/", 1)[-1].replace(".pdf", "")


def graduate_auto_family(series: str, sample: str, se: dict):
    """(family, '') when a graduate auto family takes the series; (None, why
    not) when a family's key matched but a screen refused it; (None, '') when
    no family's key matches."""
    contract = _contract_of(se)
    sources = " ".join(f"{x.get('name') or ''} {x.get('url') or ''}"
                       for x in se.get("settlement_sources") or []
                       if isinstance(x, dict)).lower()
    if "portwatch" in sources:
        fam = "portwatch"
        if contract != "POLITICALSTAT":
            return None, f"PortWatch, but contract {contract or '?'}"
        if not _THRESHOLD_STRIKE_RE.fullmatch(sample.rsplit("-", 1)[-1]):
            return None, "PortWatch, but not a threshold ladder (a categorical)"
    elif contract in ("ECONSTATE", "ECONSTATE2"):
        fam = "econstate"
        if imm.parse_event_date(sample.rsplit("-", 1)[0]) is None:
            return None, ("ECONSTATE, but its ticker names no day (no midnight-ET "
                          "exit before the print)")
    else:
        return None, ""
    if series in imm.GRADUATE_AUTO_EXCLUDE:
        return None, f"{fam}: left behind 10/03 (GRADUATE_AUTO_EXCLUDE)"
    if any(series.startswith(p) for p in imm.SCAN_EXCLUDE_PREFIXES):
        return None, f"{fam}: a scan exclude prefix (9/02 reject, live feed, another bot's)"
    ok, screen, _cat = imm.scan_series_meta_verdict(se)
    if not ok:
        return None, f"{fam}: the scan's series screen says {screen}"
    return fam, ""


def graduate_auto_entry(fam: str, sample: str, se: dict) -> dict:
    """An incentive_mm.GRADUATE_AUTO_FILE entry."""
    return {"family": fam, "title": str(se.get("title") or ""),
            "contract": _contract_of(se), "sample": sample,
            "since": datetime.now(timezone.utc).isoformat(timespec="seconds")}


ELECTION_ENROLL_WHY = "Kalshi Elections category -> election family"
# THE ROW CHECK (Jack 2026-12-12: "Yes, fix it", after this email asked six days
# running for a KXJEFFRIESDEFECT voting day whose row had been on file since
# 11/09): an enrolled election series is named in the ACTION list only for its
# events with no voting-day row the bot quotes to -- incentive_mm.
# election_cutoff_utc reads None for them (the code table, the hot-reloaded
# election_dates_extra.json imm_rows.py writes, or a term-end row). A series
# whose every paying event has its row is an info line. The events are every
# paying market's (LAST_PAYING, the enroll pass's own read), else the sample's.
# IMM_OVERRIDES_ELECTION_ROW_CHECK=0 names every enrolled election series, as before.
ELECTION_ROW_CHECK = os.environ.get("IMM_OVERRIDES_ELECTION_ROW_CHECK", "1") != "0"
LAST_PAYING: Dict[str, List[str]] = {}      # series -> its paying market tickers


def election_events_without_row(tickers: Iterable[str]) -> List[str]:
    """The events of `tickers` (market tickers: EVENT-SUFFIX) that have no
    voting day the bot would quote to, sorted: incentive_mm.election_cutoff_utc
    is None for them, so the bot stands them down."""
    imm.load_election_dates_extra()          # the rows as imm_rows.py left them
    evs = sorted({t.rsplit("-", 1)[0] for t in tickers if t and "-" in t})
    return [ev for ev in evs if imm.election_cutoff_utc(ev) is None]


def election_asks(elec_all, paying=None, check=None):
    """[(series, sample)] -> (asks, dated): `asks` [(series, sample, n
    undated, n events)] for the series with an event lacking a voting day
    (the sample is one of those events' markets), `dated` the series whose
    every event has one (THE ROW CHECK; `check` False = every series asks)."""
    paying = LAST_PAYING if paying is None else paying
    check = ELECTION_ROW_CHECK if check is None else check
    asks, dated = [], []
    for s, sample in elec_all:
        tickers = list(paying.get(s) or []) or [sample]
        n_ev = len({t.rsplit("-", 1)[0] for t in tickers if t and "-" in t})
        if not check:
            asks.append((s, sample, n_ev, n_ev))
            continue
        undated = election_events_without_row(tickers)
        if not undated:
            dated.append(s)
            continue
        first = next((t for t in tickers if t.rsplit("-", 1)[0] == undated[0]), sample)
        asks.append((s, first, len(undated), n_ev))
    return asks, dated
ELECTION_LISTED_ENROLL_WHY = ("Kalshi Elections category -> election family "
                              "(on a wave list, not yet a member)")


def allowed_by_wave_list_only(ticker: str) -> bool:
    """True when the bot admits `ticker` only because it is on the wave list
    (incentive_mm.pvd_entry) -- no family, allowlist or pattern covers its
    series. Asks the bot's own _allowed with the list switched off for the one
    call (this runs in the task's process, never the bot's)."""
    if imm.pvd_entry(ticker) is None:
        return False
    saved = imm.PVD_ENABLE
    imm.PVD_ENABLE = False
    try:
        return not imm.IncentiveMarketMaker._allowed(ticker)
    finally:
        imm.PVD_ENABLE = saved

# AWARDS BY KALSHI TAG (Jack 2026-10-12: "all awards families should be
# looked at, just like election and nfl families"). A REVIEW series Kalshi
# files under Entertainment with an award tag joins the awards family through
# incentive_mm.AWARDS_EXTRA_FILE (hot-reloaded; the bot's rules are
# documented there) -- unless it is not a nominee / winner binary. Kalshi's
# tags are uneven: most award series carry "Awards", but the Critics Choice,
# CMA, Oscar-nomination, Emmy, National Book Award and Nobel series carry only
# the show's own tag, so both count, and so does any tag naming an award or a
# prize ("The Game Awards", "Anime Awards"). Of the 569 award-tagged series in
# Kalshi's catalog on 10/12, 548 are one market per nominee for one category;
# the 21 others are what the checks below send to review: wins / nomination
# COUNT ladders (KXOSCARCOUNT*, KXEMMYCOUNT, the 10/07 carve-out of
# KXGRAMMYNOMCOUNT*), the mention book, viewership, and the news-driven
# appearance books -- who attends (KXACTORAWARDSATTEND), who is on a cover
# (KXROLLINGSTONECOVER) -- the adverse-selection class Jack took out of the
# elections (KXPUBLICTALARICO, 10/08). The family still needs a dated row per
# event to quote (the family watch researches it), so the alert for a member
# research cannot date is the backstop for a shape these miss.
AWARDS_ENROLL_WHY = "Kalshi awards tag -> awards family"
AWARDS_KALSHI_TAGS = frozenset({
    "Awards", "Oscars", "Grammys", "Latin Grammys", "Emmys", "Daytime Emmys",
    "Sports Emmys", "Golden Globes", "Tonys", "BAFTA", "SAG", "Cannes", "VMA",
    "ACMs", "AMAs", "Nobel Prizes"})
_AWARD_TAG_RE = re.compile(r"\b(awards?|prizes?)\b", re.I)
# (a cover STORY, not "Best Album Cover", a Grammy category)
AWARDS_NOT_NOMINEE_TITLE_RE = re.compile(
    r"\b(how many|number of|attend\w*|appear\w*|on the \w+ cover|cover of|"
    r"viewer\w*|ratings?|red carpet|speech\w*|wear\w*|says?|said|mention\w*)\b",
    re.I)
_AWARDS_COUNT_RE = re.compile(r"COUNT(?!RY)")        # not KXVMACOUNTRY
_AWARDS_STRIKE_RE = re.compile(r"T\d+(\.\d+)?")


def awards_tagged(se: dict) -> bool:
    """Kalshi files the series as an award: Entertainment, with an award tag
    (AWARDS_KALSHI_TAGS, or any tag naming an award or a prize)."""
    return se.get("category") == "Entertainment" and any(
        t in AWARDS_KALSHI_TAGS or _AWARD_TAG_RE.search(str(t))
        for t in (se.get("tags") or []))


def awards_auto_why_not(series: str, sample: str, se: dict) -> str:
    """'' when the awards family takes an award-tagged series, else why not:
    a carve-out, the blocklist, a mention book, or not a nominee binary (a
    COUNT series, a T<n> threshold strike, an appearance / viewership title)."""
    if series in imm.AWARDS_EXCLUDE:
        return "carved out (incentive_mm.AWARDS_EXCLUDE)"
    if imm.series_pattern_blocked(series):
        return "blocklisted (SERIES_BLOCK_PATTERNS)"
    if "MENTION" in series:
        return "a mention book (the mention family's rules)"
    if _AWARDS_COUNT_RE.search(series) \
            or _AWARDS_STRIKE_RE.fullmatch(sample.rsplit("-", 1)[-1]):
        return "a count / threshold ladder, not a nominee binary"
    title = str(se.get("title") or "")
    if AWARDS_NOT_NOMINEE_TITLE_RE.search(title):
        return f"not a nominee binary ({title!r})"
    return ""

# NFL AUTO FAMILIES (Jack 2026-10-12: "can you automatically quote new NFL
# game families, like how new election families are automatically quoted?";
# scope "anything tied to a single NFL game or season props", start "Pilot
# size, you upsize"). A REVIEW series named KXNFL* that Kalshi files under
# Sports / Football joins the NFL auto family through
# incentive_mm.NFL_AUTO_FILE (hot-reloaded; the bot's rules are documented at
# incentive_mm.NFL_AUTO_ENABLE) -- a "game" member when its event names one
# NFL game (date + two team codes), a "season" member otherwise -- unless its
# contract is off-field (the draft, combine, stadiums, sellouts, player
# contracts, trades, coaching, the Hall of Fame, media lists). Every
# enrollment is emailed (nfl_auto_notify) so Jack can upsize or drop it.
NFL_AUTO_WHY = "NFL auto family"
NFL_AUTO_OFFFIELD_CONTRACTS = frozenset({
    "DRAFTCOUNT", "NFLDRAFT", "TOPDRAFTSUP", "TEAMDRAFT", "DRAFTPICK",
    "NFLDRAFTACHIEVEMENT", "POSITIONDRAFT", "DRAFTOVUN", "TOPDRAFT",
    "NFLDRAFTTEAM", "LASTDRAFTPOSITION", "DRAFTCAT", "DRAFTCOMPARISON",
    "DRAFTMATCHUP", "NFLCOMBINES", "NFLCOMBINE", "SPORTSPROJECTS",
    "NFLSELLOUT", "SPORTINGCORPANNOUNCEMENT", "NFLPERIODMEDIACONSUMPTION",
    "NFLCONTRACT", "NFLTRADE", "RETIRESPORT", "HALLOFFAME", "NFLT100LIST",
    "COACHOUTFIRST", "NFLCOACHOUT", "NEXTCOACHOUT", "ATHLETENEXTTEAM",
    "SPORTSIGN", "SPORTEVENTLOCATION", "NFLREBOOT", "NFLPREPACK", "NFLCOMBO",
    # labor deals: a league's collective bargaining agreement and its terms
    # are decided at the table, not on the field (Jack 2026-12-02 on KXMLBCBA,
    # auto-enrolled 12/02 with KXMLBCBATERMS from 11/30: "dont quote")
    "PLAYERAGREEMENT"})
# the same classes by name, for a series whose contract is new or unread
NFL_AUTO_OFFFIELD_WORDS = (
    "DRAFT", "COMBINE", "STADIUM", "SELLOUT", "OWNER", "VIEWERSHIP",
    "CONTRACT", "TRADE", "RETIRE", "HALLOFFAME", "HOF", "T100", "COACH",
    "NEXTTEAM", "REBOOT", "PREPACK", "COMBO", "PRACFIELD", "GAMELOCATION",
    "CBA", "LOCKOUT")
_NFL_SITS_RE = re.compile(r"(do(es)?\s+not|fails?\s+to)\s+(enter|play|participate|appear)",
                          re.I)


def nfl_dnp_buffer(client, sample: str):
    """(start buffer minutes, why) for a single-game NFL series: 0 when the
    market's rules resolve a player who does not enter the game at a fair
    price (the receptions / yards ladders' and the head-to-heads' rule),
    else incentive_mm.NFL_AUTO_INACTIVE_BUFFER_MIN -- out when the inactive
    list posts -- for a $0 rule, rules that say nothing, or a failed read."""
    try:
        m = (client.get(f"/markets/{sample}") or {}).get("market") or {}
    except Exception as e:                           # noqa: BLE001
        return imm.NFL_AUTO_INACTIVE_BUFFER_MIN, f"rules unread ({type(e).__name__})"
    text = f"{m.get('rules_primary') or ''} {m.get('rules_secondary') or ''}"
    if _NFL_SITS_RE.search(text) and re.search(r"fair\s+price", text, re.I):
        return 0, "a player who does not enter the game resolves at a fair price"
    return imm.NFL_AUTO_INACTIVE_BUFFER_MIN, "no fair-price rule for a player who sits"


def nfl_auto_entry_for(client, series: str, sample: str, se: dict):
    """(entry for incentive_mm.NFL_AUTO_FILE, '') for a series the NFL auto
    family takes, else (None, why not)."""
    if not series.startswith("KXNFL") or "MENTION" in series:
        return None, "not an NFL prop series"
    if imm.nfl_hand_configured(series):
        # a ladder / escalator or H2H series reaches here only with its own
        # family switched off (ladder block, IMM_NFL_H2H_ENABLE=0): it stays off
        return None, "hand-configured NFL family (ladder / escalator / H2H rules)"
    if se.get("category") != "Sports" or "Football" not in (se.get("tags") or []):
        return None, f"Kalshi category {se.get('category')!r}, tags {se.get('tags')!r}"
    contract = str(se.get("contract_url") or "").rsplit("/", 1)[-1].replace(".pdf", "")
    if contract in NFL_AUTO_OFFFIELD_CONTRACTS \
            or any(w in series[5:] for w in NFL_AUTO_OFFFIELD_WORDS):
        return None, f"off-field ({contract or 'by name'})"
    import nfl_prop_fair
    game = (imm.parse_event_date(sample) is not None
            and nfl_prop_fair.split_event_teams(sample) is not None)
    entry = {"kind": "game" if game else "season", "size": "pilot",
             "title": str(se.get("title") or ""), "contract": contract,
             "since": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "sample": sample}
    if game:
        entry["buffer_min"], entry["buffer_why"] = nfl_dnp_buffer(client, sample)
    return entry, ""


def nfl_auto_why(entry: dict) -> str:
    if entry["kind"] == "game":
        cut = ("to kickoff" if not entry.get("buffer_min")
               else f"to {entry['buffer_min']}m before kickoff")
        return f"{NFL_AUTO_WHY}: one NFL game per event, quoted {cut}, pilot size"
    return f"{NFL_AUTO_WHY}: season prop, off while any NFL game is live, pilot size"


def _merge_nfl_auto_file(path: str, additions: dict) -> None:
    """Add entries to incentive_mm.NFL_AUTO_FILE, atomically. An existing
    entry is never overwritten, so a hand-set "size" survives. The graduate
    families' file (GRADUATE_AUTO_FILE) has the same {"series": {S: entry}}
    shape and is merged here too. A file that is there but will not read, or
    is not in that shape, raises and is left as it is (_read_json)."""
    cur = dict(_read_json(path, {}, series=dict).get("series") or {})
    for s_, e in additions.items():
        cur.setdefault(s_, e)
    _write_json(path, {"series": dict(sorted(cur.items()))}, indent=1)


def nfl_auto_notify(additions: dict) -> None:
    """One email for the NFL families just enrolled."""
    n = len(additions)
    subject = (f"IMM: {n} NFL famil{'y' if n == 1 else 'ies'} auto-enrolled at "
               f"pilot size -- {', '.join(sorted(additions))}")
    lines = [subject, ""]
    for s_, e in sorted(additions.items()):
        lines.append(f"- {s_}: {e.get('title') or '(no title)'} [{e.get('contract') or '?'}]")
        if e["kind"] == "game":
            cut = ("until kickoff" if not e.get("buffer_min")
                   else f"until {e['buffer_min']} min before kickoff")
            lines.append(f"    one game per event -- quoted {cut} ({e.get('buffer_why', '')}), "
                         f"paused 15 min after team news")
        else:
            lines.append("    season prop -- no cutoff; OFF whenever any NFL game is "
                         f"live (+{imm.NFL_LIVE_COOLDOWN_MIN} min after it ends)")
        lines.append(f"    e.g. {e.get('sample', '')}")
    lines += ["",
              f"Pilot size: safe-join, x{imm.NFL_AUTO_SIZE_MULT:g} "
              f"({imm.NFL_AUTO_SIZE_MULT * 20:g} lots, "
              f"{imm.MAX_POSITION_CONTRACTS * imm.NFL_AUTO_SIZE_MULT:g} per market) "
              f"with the overnight and Saturday step-ups on top, the ladders' "
              f"event cap ({imm.MAX_EVENT_CONTRACTS * imm.applied_mention_mult('KXNFLLADDERREC'):g}), "
              f"and quoting on an event stops for the day at "
              f"-${imm.NFL_AUTO_DAILY_LOSS_LIMIT:g} on that event.",
              "To size one like the ladders / escalators (x5, x4 hours, caps "
              "750 / 5,000, no halt), set its \"size\" to \"ladder\" in "
              f"{imm.nfl_auto_path()} -- the bot reloads it within one "
              "refresh -- or ask Claude. To drop one, delete its entry."]
    imm.Alerter("IMM-NFL", live=True).send_message("\n".join(lines), subject)


# NBA / WNBA / MLB AUTO FAMILIES (Jack 2026-10-15: "KXWNBAFINALSMVP should be
# quoted", then "New NBA, WNBA, MLB families should be auto quoted like
# elections, nfl, etc"). The NFL auto family's enrollment for three more
# leagues: a REVIEW series named KXNBA* / KXWNBA* / KXMLB* that Kalshi files
# under Sports with the league's tag (Basketball / Baseball) joins
# incentive_mm.LEAGUE_AUTO_FILE (hot-reloaded; the bot's rules are
# documented at incentive_mm.LEAGUE_AUTO_ENABLE) -- a "game" member when its
# event names one game (date + team codes, the start resolver's own shape),
# a "season" member otherwise, with the ESPN round that decides it when its
# name or title ties it to one (league_decided_by) -- unless it is off-field
# (the NFL family's list plus team sales, franchise values and attendance)
# or has hand-set rules (incentive_mm.league_hand_configured). Every
# enrollment is emailed (league_auto_notify).
LEAGUE_AUTO_WHY = "league auto family"
# (COLLEGE FOOTBALL AND BASKETBALL, Jack 2026-11-18: "add college football and
# college basketball to the family that has NBA, WNBA, MLB, and NHL". The tag
# is what keeps KXNCAAB college baseball and KXNCAAM lacrosse / soccer /
# wrestling out -- incentive_mm.LEAGUE_AUTO_PREFIXES.)
LEAGUE_AUTO_TAGS = {"NBA": "Basketball", "WNBA": "Basketball", "MLB": "Baseball",
                    "NHL": "Hockey", "NCAAF": "Football", "NCAAB": "Basketball",
                    "NCAAWB": "Basketball"}
LEAGUE_AUTO_OFFFIELD_CONTRACTS = NFL_AUTO_OFFFIELD_CONTRACTS | frozenset({
    "FRANCHISECOST", "SPORTSTEAMSOLD", "BBALLWHATTEND",
    # college: transfers, realignment, coaching, weather delays, whether games
    # happen, playoff expansion (Kalshi's 11/18 contract names)
    "TRANSFERSCHOOL", "CONFERENCEREALIGNMENT", "JOINCONFERENCE", "EVENTCONFIRMED",
    "WEATHERDELAYSPORTS", "SPORTEVENTOCCUR", "NEXTCOACH", "NEXTCOACHNCAAMB",
    "NCAAFCOACHLEAVE", "NCAAFCOACHOUT"})
LEAGUE_AUTO_OFFFIELD_WORDS = NFL_AUTO_OFFFIELD_WORDS + (
    "FRANCHISE", "SALE", "SOLD", "ATTEND", "EXPANSION", "RELOCAT", "ROSTER",
    "TRANSFER", "BACKPAY", "DECLARE", "CONFLEAVE", "JOINCONF", "EXPAND", "DELAY",
    "OCCUR")
# a college football series of another division (FCS, Division III): ESPN's
# college-football board carries FBS games, not theirs, so the live rule
# could not hold them
COLLEGE_OTHER_DIVISION_WORDS = ("FCS", "D3")
# incentive_mm.EventStartResolver._espn_game_start's game segment
_LEAGUE_GAME_SEG_RE = re.compile(r"^\d{2}[A-Z]{3}\d{2}[A-Z]{4,10}$")


def _league_prefix(series: str) -> str:
    return next((p for p in imm.LEAGUE_AUTO_PREFIXES if series.startswith(p)), "")


def league_game_event(sample: str) -> bool:
    """Does the market's event name ONE game ('KXNBAPTS-26OCT21LALGSW-...')?"""
    parts = sample.split("-")
    return (len(parts) >= 2 and bool(_LEAGUE_GAME_SEG_RE.match(parts[1]))
            and imm.parse_event_date(sample) is not None)


def league_decided_by(league: str, series: str, title: str):
    """The ESPN round whose completion decides a season member, from its
    name and Kalshi title (incentive_mm.LEAGUE_DECIDED_ROUNDS), else None
    (the live-game rule alone): a league Finals series -> "<league> Finals"
    (not a conference final); MLB ALCS / NLCS / World Series, and the
    postseason-total series ("playoff" / "postseason") -> the World Series."""
    rest = series[len(_league_prefix(series)):].upper()
    t = str(title or "").upper()
    if league in ("NBA", "WNBA"):
        if ("FINALS" in rest or "FINALS" in t) and not any(
                w in rest or w in t for w in ("CONF", "EAST", "WEST")):
            return f"{league} Finals"
        return None
    if league == "NHL":
        if "STANLEY" in rest or "STANLEY" in t or "CUP FINAL" in t:
            return "Stanley Cup Final"
        return None
    if league == "MLB":
        for rnd in ("ALCS", "NLCS"):
            if rnd in rest or rnd in t:
                return rnd
        if rest.startswith("WS") or "WORLD SERIES" in t:
            return "World Series"
        if any(w in rest or w in t for w in ("PLAYOFF", "POSTSEASON")):
            return "World Series"
    return None


# LEAGUE OF LEGENDS (Jack 2026-10-15: "also build auto-quoting for esports
# similar to existing sports categories e.g. KXLOLQUALIFIERS, KXLOLAWARD,
# KXLOLREGION, KXLOL"). Kalshi files esports under Sports with the "Esports"
# tag. Only League of Legends has a live-match feed (incentive_mm.LOL_API),
# so a LoL series (KXLOL*, or "League of Legends" / "LoL" in Kalshi's title)
# joins as a SEASON member with "league": "LOL"; its single-match markets
# (a dated event with a time and team codes: KXLOLGAME-26OCT151400MVKFUR) stay
# in review, since Kalshi's ticker times do not match the official schedule.
# Other esports titles (CS2, Valorant, Dota 2 ...) stay in review until one
# has a feed.
_ESPORTS_MATCH_SEG_RE = re.compile(r"^\d{2}[A-Z]{3}\d{2}\d{0,4}[A-Z]{3,}$")


def esports_title(series: str, se: dict) -> str:
    """'LOL' for a League of Legends series, else '' (the only esports title
    with a live feed)."""
    t = str(se.get("title") or "").upper()
    if series.startswith("KXLOL") or "LEAGUE OF LEGENDS" in t or re.search(r"\bLOL\b", t):
        return "LOL"
    return ""


def esports_entry_for(series: str, sample: str, se: dict):
    """(entry, '') for an Esports-tagged series the league auto family takes
    (League of Legends season markets), else (None, why not)."""
    if imm.league_hand_configured(series):
        return None, "hand-configured family"
    if not esports_title(series, se):
        return None, ("an esports title without a live-match feed (only League "
                      "of Legends has one)")
    contract = str(se.get("contract_url") or "").rsplit("/", 1)[-1].replace(".pdf", "")
    rest = series[len("KXLOL"):] if series.startswith("KXLOL") else series[2:]
    if contract in LEAGUE_AUTO_OFFFIELD_CONTRACTS \
            or any(w in rest for w in LEAGUE_AUTO_OFFFIELD_WORDS):
        return None, f"off-field ({contract or 'by name'})"
    parts = sample.split("-")
    if len(parts) >= 2 and _ESPORTS_MATCH_SEG_RE.match(parts[1]):
        return None, ("a single-match esports market: no trusted start time "
                      "(Kalshi's ticker times differ from the official schedule)")
    return {"league": "LOL", "kind": "season", "size": "pilot",
            "title": str(se.get("title") or ""), "contract": contract,
            "since": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sample": sample}, ""


def league_auto_entry_for(client, series: str, sample: str, se: dict):
    """(entry for incentive_mm.LEAGUE_AUTO_FILE, '') for a series the league
    auto family takes, else (None, why not)."""
    league = imm.series_league(series)
    if league is None and se.get("category") == "Sports" \
            and "Esports" in (se.get("tags") or []):
        return esports_entry_for(series, sample, se)
    if league is None:
        return None, "not an NBA / WNBA / MLB / NHL / college football / basketball series"
    if imm.league_hand_configured(series):
        return None, ("hand-configured family (ladder / escalator, MLB MVP, "
                      "mentions or the exact sports allowlist)")
    tag = LEAGUE_AUTO_TAGS[league]
    if se.get("category") != "Sports" or tag not in (se.get("tags") or []):
        return None, f"Kalshi category {se.get('category')!r}, tags {se.get('tags')!r}"
    contract = str(se.get("contract_url") or "").rsplit("/", 1)[-1].replace(".pdf", "")
    rest = series[len(_league_prefix(series)):]
    if league in imm.COLLEGE_LEAGUES:
        # the words read past "KXNCAA": KXNCAABACKPAY's prefix KXNCAAB would
        # leave "ACKPAY"
        rest = series[len("KXNCAA"):]
    if contract in LEAGUE_AUTO_OFFFIELD_CONTRACTS \
            or any(w in rest for w in LEAGUE_AUTO_OFFFIELD_WORDS):
        return None, f"off-field ({contract or 'by name'})"
    if league == "NCAAF" and any(w in rest for w in COLLEGE_OTHER_DIVISION_WORDS):
        return None, "another division (ESPN's college-football board is FBS)"
    game = league_game_event(sample)
    if not game and league in imm.COLLEGE_LEAGUES and imm.parse_event_date(sample) is not None:
        # a dated college event the game shape does not read (a long team
        # code, a weekly poll): no cutoff a season member's rules would trust
        return None, "a dated college event that is not one game's shape"
    title = str(se.get("title") or "")
    entry = {"league": league, "kind": "game" if game else "season",
             "size": "pilot", "title": title, "contract": contract,
             "since": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "sample": sample}
    if game:
        entry["buffer_min"] = imm.LEAGUE_AUTO_GAME_BUFFER_MIN
    else:
        entry["decided_by"] = league_decided_by(league, series, title)
    return entry, ""


def league_auto_why(entry: dict) -> str:
    league = entry["league"]
    if league == "LOL":
        return (f"{LEAGUE_AUTO_WHY}: League of Legends season prop, off while a "
                f"match of its tournament is live (lolesports feed), out for good "
                f"once its deciding stage is complete, pilot size")
    if entry["kind"] == "game":
        news = (f", out {imm.LEAGUE_NEWS_HOLD_MIN}m after ESPN injury-report news "
                f"on either team" if league in imm.LEAGUE_NEWS_LEAGUES else "")
        return (f"{LEAGUE_AUTO_WHY}: one {league} game per event, quoted to "
                f"{entry['buffer_min']}m before the start{news}, pilot size")
    tail = (f", out for good once the {entry['decided_by']} is decided"
            if entry.get("decided_by") else "")
    return (f"{LEAGUE_AUTO_WHY}: {league} season prop, off while any {league} "
            f"game is live{tail}, pilot size")


def league_auto_notify(additions: dict) -> None:
    """One email for the league families just enrolled."""
    n = len(additions)
    leagues = "/".join(sorted({e["league"] for e in additions.values()}))
    subject = (f"IMM: {n} {leagues} famil{'y' if n == 1 else 'ies'} auto-enrolled "
               f"at pilot size -- {', '.join(sorted(additions))}")
    lines = [subject, ""]
    for s_, e in sorted(additions.items()):
        lines.append(f"- {s_}: {e.get('title') or '(no title)'} [{e.get('contract') or '?'}]")
        if e["league"] == "LOL":
            lines.append(f"    tournament prop -- OFF while a match of its tournament "
                         f"is live on lolesports.com (+{imm.LEAGUE_LIVE_COOLDOWN_MIN} "
                         f"min), out for good once its deciding stage is complete")
        elif e["kind"] == "game":
            lines.append(f"    one {e['league']} game per event -- quoted until "
                         f"{e['buffer_min']} min before the start"
                         + (f", and out {imm.LEAGUE_NEWS_HOLD_MIN} min after any ESPN "
                            f"injury-report change on either team"
                            if e["league"] in imm.LEAGUE_NEWS_LEAGUES
                            else " (no team-news feed for this league)"))
        else:
            lines.append(f"    season prop -- no cutoff; OFF whenever any {e['league']} "
                         f"game is live (+{imm.LEAGUE_LIVE_COOLDOWN_MIN} min after it ends)"
                         + (f"; out for good once the {e['decided_by']} is decided"
                            if e.get("decided_by") else ""))
        lines.append(f"    e.g. {e.get('sample', '')}")
    lines += ["",
              f"Pilot size, as the NFL auto families: safe-join, "
              f"x{imm.LEAGUE_AUTO_SIZE_MULT:g} ({imm.LEAGUE_AUTO_SIZE_MULT * 20:g} lots, "
              f"{imm.MAX_POSITION_CONTRACTS * imm.LEAGUE_AUTO_SIZE_MULT:g} per market) "
              f"with the overnight and Saturday step-ups on top, the ladders' "
              f"event cap ({imm.MAX_EVENT_CONTRACTS * imm.applied_mention_mult('KXNFLLADDERREC'):g}), "
              f"and quoting on an event stops for the day at "
              f"-${imm.LEAGUE_AUTO_DAILY_LOSS_LIMIT:g} on that event.",
              "New basketball / baseball events trade on Kalshi's exchange shard 3, "
              "which holds its own cash: an empty shard refuses every order (the "
              "health alert emails when one runs dry).",
              f"To drop one, delete its entry in {imm.league_auto_path()} -- the "
              "bot reloads it within one refresh -- or ask Claude."]
    imm.Alerter("IMM-LEAGUE", live=True).send_message("\n".join(lines), subject)



def series_meta(client, series: str) -> dict:
    """Kalshi's /series record ({} when the read fails)."""
    try:
        return (client.get(f"/series/{series}") or {}).get("series") or {}
    except Exception as e:
        log(f"! series read failed for {series}: {e}")
        return {}


def carbon_arc_series(client, series: str) -> bool:
    """True when the series' Kalshi settlement sources name Carbon Arc."""
    try:
        return imm.series_is_carbon_arc(series_meta(client, series))
    except Exception as e:
        log(f"! series source read failed for {series}: {e}")
        return False


def _merge_series_file(path: str, additions) -> None:
    """Merge series into a {"series": [...]} json file, atomically. A file
    that is there but will not read, or is not in that shape, raises and is
    left as it is (_read_json)."""
    cur = set(_read_json(path, {}, series=list).get("series") or [])
    cur.update(additions)
    _write_json(path, {"series": sorted(cur)}, indent=1)


# ---- company-disclosure release-time cutoffs (Jack 2026-07-23) --------------
# Company operating-metric markets (headcount, DAU, funded accounts, comps...)
# resolve on numbers disclosed in the earnings PRESS RELEASE — earlier than the
# call, and Kalshi's occurrence_datetime does NOT reliably give it (INTC was
# stamped Jul 25 but Intel released Jul 23; others are midnight-ET placeholders
# hours after a real ~4pm release). So these need an explicit release-time
# override in the SAME file the bot hot-reloads. The consumer-price trackers
# are excluded — their menu-price observation is a fixed dated event handled by
# the ticker/occurrence already.
_CONSUMER_PRICE_SERIES = {
    "KXSBUXSAR", "KXCFACHICKSAND", "KXPOPCHICKSAND", "KXCHIPBURRITO",
    "KXDDCOLDBREW", "KXBKNUGGETS", "KXAMSAVO",
    # Foot-traffic + app-chart series (swept 2026-08-31 with their
    # allowlisting; KXBKFT/KXYUMTBFT belonged here since 8/3): dated
    # observations like the price trackers — there is no press release to
    # find a time for, so surfacing them as disclosure events would only
    # nag for overrides that cannot exist. Membership is by suffix so the
    # family additions (12 new *APP series on 9/1 alone) never regress
    # this; the comprehension below applies it.
    "KXBKFT", "KXYUMTBFT"}
_CONSUMER_OBS_SUFFIXES = ("FT", "APP")
# The finecon KPI series (enrolled 2026-09-04 via the finecon group, not
# the company allowlist) settle on earnings press-release numbers exactly
# like the rest of this set, so they get the same release-time cutoffs —
# without this, a program period spanning a report week would quote
# straight through the release (no day in tickers like KXZM-26NOVCUST100K,
# so the midnight-ET rule never fires for them).
COMPANY_DISCLOSURE_SERIES = {
    s for s in (imm._DEFAULT_COMPANY_SERIES + ","
                + getattr(imm, "_FINECON_KPI_SERIES", "")).split(",")
    if s and s not in _CONSUMER_PRICE_SERIES
    and not s.endswith(_CONSUMER_OBS_SUFFIXES)}
# Only surface events whose (unreliable) occurrence is within this many days,
# so the daily email flags them a bit ahead without spamming months-out ones.
DISCLOSURE_LEAD_DAYS = int(os.environ.get("IMM_DISCLOSURE_LEAD_DAYS", "12"))


# NIGHT COMPANY MEMBERS (Jack 2026-12-09: "Yes, build it"; see the bot's NIGHT
# COMPANY RELEASE CUTOFF). The night family (IMM_ASTEST_MLB_SERIES in the
# launcher) quotes company results series its day block keeps out --
# KXAVGOEPS, KXADBEEPS, KXORCLREV since 12/06 -- and none was in
# COMPANY_DISCLOSURE_SERIES, so this pass never dated their releases. It now
# covers every member of the company class too. The members come from the
# launcher (this task does not run under the bot's env); an unreadable
# launcher covers none, and the bot's own cutoff (Kalshi's expected time, or
# stood down) still holds them.
def night_company_series() -> set:
    """The night family's company members, from the live launcher."""
    try:
        import imm_launcher_env
        raw = imm_launcher_env.launcher_env().get("IMM_ASTEST_MLB_SERIES") or ""
    except Exception as e:                       # noqa: BLE001
        log(f"! night family members unreadable ({e!r:.80}); none covered")
        return set()
    return {s.strip() for s in raw.split(",")
            if s.strip() and imm.company_release_class(s.strip())}


def company_ticker(series: str) -> Optional[str]:
    """The stock ticker of a company series: COMPANY_TICKERS, else the
    KX<ticker>EPS / KX<ticker>REV name (KXAVGOEPS -> AVGO)."""
    if series in COMPANY_TICKERS:
        return COMPANY_TICKERS[series]
    m = imm.COMPANY_RESULT_SERIES_RE.fullmatch(series)
    return m.group(1) if m else None


def discover_company_disclosure(client, now):
    """Active company-disclosure events lacking a release override, whose
    Kalshi occurrence is within DISCLOSURE_LEAD_DAYS. -> [(event, occ_iso)]."""
    from datetime import timedelta
    covered = set(COMPANY_DISCLOSURE_SERIES) | night_company_series()
    seen = {}
    cursor = None
    while True:
        params = {"status": "active", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        resp = client.get("/incentive_programs", params=params)
        for p in resp.get("incentive_programs") or []:
            t = p.get("market_ticker", "")
            if t.split("-")[0] in covered:
                seen.setdefault(t.rsplit("-", 1)[0], t)
        cursor = resp.get("next_cursor")
        if not cursor:
            break
    horizon = now + timedelta(days=DISCLOSURE_LEAD_DAYS)
    out = []
    for ev, sample in sorted(seen.items()):
        if ev in EVENT_START_OVERRIDES:
            continue
        m = (client.get_market(sample) or {}).get("market") or {}
        occ_iso = m.get("occurrence_datetime")
        occ = parse_iso_utc(occ_iso or "")
        # Kalshi's EXPECTED expiration counts too (2026-12-09): the results
        # series carry their close as the occurrence (KXAVGOEPS-26Q4: occurrence
        # 2027-03-01 = its close, expected 2026-12-09T21:15Z, the report), so an
        # occurrence-only horizon never surfaced a release 6 hours out.
        exp = parse_iso_utc(m.get("expected_expiration_time") or "")
        dates = [d for d in (occ, exp) if d is not None]
        # imminent (or undated -> surface it, cutoff source is unknown)
        if not dates or min(dates) <= horizon:
            out.append((ev, occ_iso))
    return out


# ---------------------------------------------------------------------------
# Phase 4: scheduled-broadcast mention events (Jack 2026-08-01, after the
# KXFOXNEWSMENTION-26AUG01 miss: a NEW mention series has no resolver source,
# so its same-day event dies at the midnight-of-ticker-date fallback silently
# — the programs went live at 16:19Z for a 9pm show and the bot never looked).
# Sweep: every active-program non-earnings MENTION event with a near ticker
# date that the bot's own EventStartResolver cannot place. Best-effort air
# time from the TVmaze US schedule (exact show-name match only); email a
# paste-ready --set for the rest.
# CORRECTION 2026-09-08: this sweep's original premise — "no override -> the
# bot just keeps NOT quoting" — was never a rule. A dated ticker gives the
# midnight-ET fallback, which IS a cutoff, so the bot quotes right up to
# air; it only looked safe because short listing windows died at the $1
# payout floor. KXWORLDNEWSMENTION-26SEP08 listed at 17:45Z between two
# runs of this task, cleared the floor on ten hours of window, and quoted
# 16 markets through the 6:30pm show. The bot now handles the class itself
# (incentive_mm MENTION_NO_CUTOFF_GATE): an unresolved mention event puts
# its series on the live-event depth gate — pads off, whole event stands
# down on thin depth — until an override lands. So a --set from this email
# is what UN-gates the event and lets it quote normally to the real start.
# ---------------------------------------------------------------------------

BROADCAST_LOOKAHEAD_DAYS = int(os.environ.get("IMM_BCAST_LOOKAHEAD_DAYS", "3"))
TVMAZE_SCHED = "https://api.tvmaze.com/schedule?country=US&date={date}"
SHOW_TITLE_RE = re.compile(r"during\s+(?:fox news:\s*)?([^?]+?)\s*\??\s*$", re.I)
# ANCHOR NAMES (Jack 2026-10-12, KXWORLDNEWSMENTION-26OCT12: "so it doesnt
# happen again"). TVmaze names a news show with its anchor -- "ABC World News
# Tonight with David Muir" -- where Kalshi's title does not ("during ABC World
# News Tonight?"), so the exact match never placed a WORLDNEWS event. With no
# start, the event's fill tripwire armed from midnight, and two pre-show fills
# at 4:24pm ET "confirmed" the 6:30pm show live and stood it down for good.
# A show name also matches with a trailing "with <Capitalized Name>" cut; the
# capitals keep "Dancing with the Stars" whole. An exact match still wins.
ANCHOR_SUFFIX_RE = re.compile(r"\s+with\s+[A-Z][\w.'-]*(?:\s+[A-Z][\w.'-]*)*\s*$")


def _norm_show(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


# A broadcast mention series: the name ends in MENTION, or in MENTION plus ONE
# letter -- Kalshi's suffix for a second event the same day (KXTRUMPMENTIONB,
# 2026-10-14: the Kalispell rally beside Bullhead City never got a start
# because this matched only names ENDING in MENTION, so its fill tripwire ran
# armed all day and four routine fills halted it for good). A word after
# MENTION (a window, a count) is not one broadcast.
BROADCAST_MENTION_RE = re.compile(r"MENTION[A-Z]?$")


def discover_broadcast_mention_events(client, now):
    """[(event, series)] for active-program non-earnings MENTION events with
    a parseable ticker date within the lookahead that the bot's resolver
    cannot place — the population that silently dies at the midnight rule.
    The single-event Mentions auto family (incentive_mm.mention_auto_series,
    2026-10-13: KXDJTRALLY ... -- no MENTION in the name) is discovered the
    same way, so its starts get written too.

    UPCOMING PROGRAMS too (Jack 2026-11-18: "Yes, build them"), as
    enroll_new_series reads them: a mention event whose program has not
    started is placed now, so it quotes from the start with its start time
    on file instead of after the next run. IMM_UPCOMING=0: active only."""
    imm.load_mention_auto_series()
    events = {}
    statuses = ("active",) + (("upcoming",) if getattr(imm, "UPCOMING_ENABLE", False) else ())
    for status in statuses:
        cursor = None
        for _page in range(20):
            params = {"limit": 1000, "status": status}
            if cursor:
                params["cursor"] = cursor
            resp = client.get("/incentive_programs", params=params)
            batch = resp.get("incentive_programs") or []
            for p in batch:
                t = p.get("market_ticker") or ""
                series = t.split("-")[0]
                if not (BROADCAST_MENTION_RE.search(series)
                        or imm.mention_auto_series(series)) \
                        or series.startswith(_EARNINGS_PREFIX):
                    continue
                events.setdefault("-".join(t.split("-")[:2]), series)
            cursor = resp.get("next_cursor")
            if not cursor or not batch:
                break
    out = []
    resolver = imm.EventStartResolver()
    today_et = now.astimezone(ET).date()
    for ev, series in sorted(events.items()):
        d = parse_event_date(ev)
        if d is None:
            continue                      # no ticker date -> midnight rule N/A
        days_out = (d.astimezone(ET).date() - today_et).days
        if not (0 <= days_out <= BROADCAST_LOOKAHEAD_DAYS):
            continue
        if resolver.resolve(series, ev) is not None:
            continue                      # bot already derives a real start
        out.append((ev, series))
    return out


def tvmaze_airtime(show_title: str, date_et):
    """(datetime ET, network) for a normalized show-name match on the US
    schedule that day, else None: an exact match, else the show name less its
    anchor (ANCHOR_SUFFIX_RE); the earliest airing of the matches. Name
    matches only — a wrong air time is worse than an email."""
    try:
        r = requests.get(TVMAZE_SCHED.format(date=date_et.isoformat()),
                         headers=UA, timeout=15)
        r.raise_for_status()
        entries = r.json()
    except Exception as e:
        log(f"! tvmaze fetch failed: {e}")
        return None
    want = _norm_show(show_title)
    if not want:
        return None
    exact, anchorless = [], []
    for e in entries:
        show = ((e.get("show") or {}).get("name")) or ""
        dt = parse_iso_utc(e["airstamp"]) if e.get("airstamp") else None
        if dt is None:
            continue
        if _norm_show(show) == want:
            exact.append((dt, e))
        elif _norm_show(ANCHOR_SUFFIX_RE.sub("", show)) == want:
            anchorless.append((dt, e))
    hits = exact or anchorless
    if not hits:
        return None
    # the earliest airing: the bot must be out before the first one
    dt, e = min(hits, key=lambda h: h[0])
    net = (((e.get("show") or {}).get("network") or {}).get("name")) or "?"
    return dt.astimezone(ET), net


# White-House schedule auto-resolve (Jack 2026-08-03, KXTRUMPMENTION-26AUG03
# "add to the auto-resolver to find a start time": an Executive Order signing
# has no TVmaze entry; Roll Call Factbase publishes the WH daily schedule as
# JSON). Validated live 2026-08-03: the feed carried "13:30:00 / The President
# signs an Executive Order" matching the hand-set override exactly. Anything
# ambiguous stays UNRESOLVED — a wrong start time is worse than the email.
WH_SCHEDULE_JSON = os.environ.get(
    "IMM_WH_SCHEDULE_JSON",
    "https://media-cdn.factba.se/rss/json/trump/calendar-full.json")
WH_SCHEDULE_SERIES = tuple(s for s in os.environ.get(
    "IMM_WH_SCHEDULE_SERIES", "KXTRUMPMENTION").split(",") if s)
_WH_STOP = frozenset(
    "what will trump say during the a an of at in on to his her president "
    "participates and or".split())
_wh_cache: dict = {}


def _wh_words(s: str) -> set:
    out = set()
    for w in re.findall(r"[a-z0-9]+", s.lower()):
        if w in _WH_STOP:
            continue
        out.add(w[:-3] if w.endswith("ing") else (w[:-1] if w.endswith("s") else w))
    return out


# PLACE FALLBACK (2026-10-05, KXTRUMPMENTION-26OCT05 "his rally in Nebraska"):
# the timed entry was "The President delivers Remarks [6:00 PM Local]" at
# "Pinnacle Bank Expo Center, Grand Island, NE" -- not one word in common with
# the title, so the event went UNRESOLVED and the bot ran it on the ticker-day
# live gate (halted twice, 21h and 9h before a 7pm speech). Kalshi's sub_title
# names the place ("Midterm Rally in Grand Island, Nebraska") and the entry's
# LOCATION carries it. Only when the title-vs-details match finds nothing or
# ties (AUG05 Las Vegas: nine entries naming the city tied at 2 words, the
# remarks scored 1; the fallback picks them 3-to-2, the hand-set 16:30):
# (title + sub_title) vs (details + location), trailing state code spelled out
# for one-word states, numbers and the generic venue words every White House
# entry shares dropped -- the same >=2-word, unique-best rule, so a tie (the
# remarks AND a timed departure to the same city) still resolves to nothing.
_WH_PLACE_STOP = frozenset(_wh_words(
    "donald originally scheduled for white house oval office room center "
    "joint base andrews january february march april may june july august "
    "september october november december"))
_WH_STATES = dict(s.split("=") for s in (
    "AL=alabama AK=alaska AZ=arizona AR=arkansas CA=california CO=colorado "
    "CT=connecticut DE=delaware FL=florida GA=georgia HI=hawaii ID=idaho "
    "IL=illinois IN=indiana IA=iowa KS=kansas KY=kentucky LA=louisiana "
    "ME=maine MD=maryland MA=massachusetts MI=michigan MN=minnesota "
    "MS=mississippi MO=missouri MT=montana NE=nebraska NV=nevada OH=ohio "
    "OK=oklahoma OR=oregon PA=pennsylvania TN=tennessee TX=texas UT=utah "
    "VT=vermont VA=virginia WA=washington WI=wisconsin WY=wyoming").split())


def _wh_place_words(s: str) -> set:
    s = s.strip()
    m = re.search(r",\s*([A-Z]{2})$", s)
    if m and m.group(1) in _WH_STATES:
        s = s[:m.start()] + " " + _WH_STATES[m.group(1)]
    return {w for w in _wh_words(s) if w not in _WH_PLACE_STOP and not w.isdigit()}


def _wh_unique_best(entries, score):
    """The single entry with the top score (>= 2 shared words), or None when
    nothing scores or the top score is tied (ambiguous match)."""
    scored = sorted(((score(e), e) for e in entries), key=lambda x: -x[0])
    scored = [x for x in scored if x[0] >= 2]
    if not scored or (len(scored) > 1 and scored[0][0] == scored[1][0]):
        return None
    return scored[0][1]


def wh_schedule_start(title: str, date_et, sub_title: str = ""):
    """(datetime ET, matched schedule details) from the Factbase WH calendar:
    the UNIQUE best keyword match on that date with >=2 shared content words
    and a concrete time, else None. Title vs details first; the place
    fallback (see _WH_PLACE_STOP) when that finds nothing or ties; then a
    title word exactly one timed entry of the day carries."""
    if "entries" not in _wh_cache:
        try:
            r = requests.get(WH_SCHEDULE_JSON, headers=UA, timeout=20)
            r.raise_for_status()
            d = r.json()
            _wh_cache["entries"] = d if isinstance(d, list) else (
                d.get("data") or d.get("items") or [])
        except Exception as e:
            log(f"! WH schedule fetch failed: {e}")
            _wh_cache["entries"] = []
    day = [it for it in _wh_cache["entries"]
           if str(it.get("date")) == date_et.isoformat() and it.get("time")]
    want = _wh_words(title)
    it = _wh_unique_best(day, lambda e: len(
        want & _wh_words(str(e.get("details") or ""))))
    if it is None and sub_title:
        place = _wh_place_words(f"{title} {sub_title}")
        it = _wh_unique_best(day, lambda e: len(place & _wh_place_words(
            f"{e.get('details') or ''} {e.get('location') or ''}")))
    if it is None and len(want) == 1:
        # SINGLE WORD, UNIQUE (Jack 2026-10-06, KXTRUMPMENTIONB-26OCT07: "his
        # announcement?" vs "13:00 The President makes an Announcement" --
        # a title with ONE content word can never reach the >=2 bar): that
        # word in exactly ONE timed entry of the day. Two entries with it (the
        # two 10/07 Policy Meetings) resolve to nothing, and travel entries
        # never count. Titles with more words stay on the >=2 rules: "his
        # rally in Nebraska" would otherwise pick the one timed entry naming
        # Nebraska -- the 8:30pm DEPARTURE (test_place_tie_resolves_to_nothing).
        hits = [e for e in day
                if want & _wh_words(str(e.get("details") or ""))
                and not re.search(r"\b(departs|arrives)\b", str(e.get("details") or ""), re.I)]
        if len(hits) == 1:
            it = hits[0]
    if it is None:
        return None
    try:
        hh, mm = str(it["time"]).split(":")[:2]
        dt = ET.localize(datetime(date_et.year, date_et.month, date_et.day,
                                  int(hh), int(mm)))
    except (ValueError, KeyError):
        return None
    return dt, str(it.get("details") or "")


# RNC EVENTS PAGE (Jack 2026-10-06: "Rally start times: use the RNC events
# page as a source", after KXTRUMPMENTION-26OCT07 -- the San Antonio rally,
# events.gop.com "Wed, October 07, 2026 - 06:00 pm (US/Central)" -- went
# UNRESOLVED at the 4:45pm run the day before: the WH schedule lists a rally
# only a day ahead, so the event ran on the ticker-day live gate and a routine
# 8:41pm ET fill halted it). The site has no index or API ("Powered by
# Nucleus", /events and /sitemap.xml 404), but a rally page's slug is its
# name + "-president-donald-j-trump", and Kalshi's event sub_title carries the
# name ("Donald Trump - Midterm Rally in San Antonio, Texas originally
# scheduled for October 7, 2026"): verified on San Antonio (10/07) and Grand
# Island (10/05). Rallies only (the RNC site does not list Oval Office or
# White House events), tried AFTER the WH schedule, and a page counts only
# when it names the city and its own date is the event's date -- a wrong
# start time is worse than the UNRESOLVED email.
RNC_EVENTS_BASE = os.environ.get("IMM_RNC_EVENTS_BASE", "https://events.gop.com/events/")
RNC_SLUG_SUFFIXES = ("-president-donald-j-trump", "-featuring-president-donald-j-trump",
                     "-with-president-donald-j-trump", "")
_RNC_WHEN_RE = re.compile(
    r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,\s+([A-Z][a-z]+)\s+(\d{1,2}),\s+(\d{4})"
    r"\s*-\s*(\d{1,2}):(\d{2})\s*([ap]m)\s*\(\s*([A-Za-z_]+/[A-Za-z_]+)\s*\)", re.I)
# SPEAKER TIME (Jack 2026-10-08: "Use the speaker time for things like trump
# remarks"). The page's header time is the PROGRAM start, not Trump's: the
# Syracuse page (10/09) reads "05:30 pm (US/Eastern)" over an Event Schedule
# of "3:00 PM EST: Doors Open / 5:30 PM EST: Program Begins / 7:00 PM EST:
# Remarks Begin". A remarks line on the header's day, at or up to
# RNC_REMARKS_MAX_AFTER_H after the header time, wins; its wall time is read
# in the header's zone (the pages write "EST" year-round).
_RNC_REMARKS_RE = re.compile(
    r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?\s*(?:[A-Z]{1,4})?\s*[:-]\s*"
    r"(?:(?:President\s+)?(?:Donald\s+J\.?\s+)?Trump(?:'s)?\s+)?Remarks\b", re.I)
RNC_REMARKS_MAX_AFTER_H = 6


def rnc_event_name(sub_title: str):
    """'Midterm Rally in San Antonio, Texas' out of Kalshi's sub_title, or
    None when it is not a rally."""
    name = re.sub(r"^\s*Donald Trump\s*-\s*", "", sub_title or "")
    name = re.sub(r"\s+originally scheduled for .*$", "", name).strip(" ?")
    return name if re.search(r"\brally\b", name, re.I) and " in " in name else None


def _rnc_slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


# The slug spells the state out (San Antonio "-texas", Grand Island
# "-nebraska") or abbreviates it (Syracuse 10/09: "midterm-rally-in-syracuse-
# ny-president-donald-j-trump", which the full-name slug missed and research
# had to find). Full name first, then the USPS code.
_US_STATE_ABBR = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct", "delaware": "de",
    "florida": "fl", "georgia": "ga", "hawaii": "hi", "idaho": "id",
    "illinois": "il", "indiana": "in", "iowa": "ia", "kansas": "ks",
    "kentucky": "ky", "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn",
    "mississippi": "ms", "missouri": "mo", "montana": "mt", "nebraska": "ne",
    "nevada": "nv", "new hampshire": "nh", "new jersey": "nj",
    "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or",
    "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc",
    "south dakota": "sd", "tennessee": "tn", "texas": "tx", "utah": "ut",
    "vermont": "vt", "virginia": "va", "washington": "wa",
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy",
    "district of columbia": "dc"}


def _rnc_names(name: str) -> list:
    """The rally name as Kalshi gives it, then with its state abbreviated."""
    head, _, state = name.rpartition(", ")
    abbr = _US_STATE_ABBR.get(state.strip().lower()) if head else None
    return [name] + ([f"{head} {abbr}"] if abbr else [])


def rnc_rally_start(sub_title: str, date_et, get=None):
    """(datetime ET, page url) for a Trump rally from its RNC events page, or
    None: the slug from Kalshi's sub_title, the page's own date/time/zone
    line, accepted only when the page names the city and its date is
    `date_et`."""
    import pytz
    name = rnc_event_name(sub_title)
    if not name:
        return None
    city = name.rsplit(" in ", 1)[1].split(",")[0].strip().lower()
    get = get or (lambda u: requests.get(u, headers=UA, timeout=20))
    for nm, suf in [(n, x) for n in _rnc_names(name) for x in RNC_SLUG_SUFFIXES]:
        url = RNC_EVENTS_BASE + _rnc_slug(nm) + suf
        try:
            r = get(url)
        except Exception as e:
            log(f"! RNC events fetch failed {url}: {e}")
            continue
        if getattr(r, "status_code", 0) != 200:
            continue
        html = r.text or ""
        m = _RNC_WHEN_RE.search(html)
        if not m or city not in html.lower():
            continue
        try:
            mon = datetime.strptime(m.group(1)[:3], "%b").month
            hh = int(m.group(4)) % 12 + (12 if m.group(6).lower() == "pm" else 0)
            tz = pytz.timezone(m.group(7))
            local = tz.localize(datetime(
                int(m.group(3)), mon, int(m.group(2)), hh, int(m.group(5))))
        except (ValueError, pytz.UnknownTimeZoneError):
            continue
        # the speaker's own time when the page lists it (see _RNC_REMARKS_RE)
        rm = _RNC_REMARKS_RE.search(re.sub(r"<[^>]+>", " ", html).replace("&nbsp;", " "))
        if rm:
            try:
                rh = int(rm.group(1)) % 12 + (12 if rm.group(3).lower() == "p" else 0)
                said = tz.localize(datetime(local.year, local.month, local.day,
                                            rh, int(rm.group(2))))
            except ValueError:
                said = None
            if said is not None and timedelta(0) <= said - local <= timedelta(
                    hours=RNC_REMARKS_MAX_AFTER_H):
                local = said
        dt_et = local.astimezone(ET)
        if dt_et.date() != date_et and local.date() != date_et:
            continue                       # a page for another date
        return dt_et, url
    return None


def auto_broadcast_start(client, ev: str, series: str):
    """(iso, source, detail, title) for a broadcast mention event from the
    automatic resolvers -- for the WH-schedule series (KXTRUMPMENTION*) the
    Factbase calendar, then the RNC events page; then TVmaze for shows -- or
    (None, None, None, title) when none places it. Phase 4 below and the
    family watch (imm_family_watch.research_targets) share it."""
    title = sub_title = ""
    try:
        _e = ((client.get_event(ev) or {}).get("event") or {})
        title = _e.get("title") or ""
        sub_title = _e.get("sub_title") or ""
    except Exception as e:
        log(f"! event fetch failed {ev}: {e}")
    d = parse_event_date(ev)
    if d is None:
        return None, None, None, title
    d_et = d.astimezone(ET).date()
    # WH-schedule series: try the Factbase calendar before TVmaze -- these
    # events are appearances, not shows. So is a Trump single event of the
    # Mentions auto family (2026-10-13: KXDJTRALLY, KXBUSINESSROUNDTABLE ...,
    # the TRUMPMENTION contract), known by Trump in its event's title.
    if series.startswith(WH_SCHEDULE_SERIES) or (
            imm.mention_auto_series(series)
            and "trump" in f"{title} {sub_title}".lower()):
        wh = wh_schedule_start(title, d_et, sub_title)
        if wh:
            dt_et, det = wh
            return dt_et.isoformat(), "WH schedule", f"{title[:60]} => {det[:60]}", title
        # a rally the WH schedule does not list yet: its RNC events page
        rnc = rnc_rally_start(sub_title, d_et)
        if rnc:
            dt_et, url = rnc
            return dt_et.isoformat(), "RNC events", f"{sub_title[:60]} => {url[-60:]}", title
    m = SHOW_TITLE_RE.search(title)
    hit = tvmaze_airtime(m.group(1), d_et) if m else None
    if hit:
        dt_et, net = hit
        return dt_et.isoformat(), net, title[:90], title
    return None, None, None, title


# A FAILED STEP DOES NOT WIPE A FILE (2026-12-05, "Make the 6:45 enroller survive
# one failed step"). This task reads, changes and writes back whole every file it
# keeps: the overrides (515 events on 12/05), their provenance sidecar, and the
# family files the bot hot-reloads (election_extra_series.json: 413 series). So:
#   - _read_json: a file that is there but will not read -- a sharing violation
#     past ~10 s of retries, a hand edit that broke the JSON, the wrong shape --
#     RAISES. It read as empty, and the write after it made that real: every
#     enrolled series out of a family file, every hand --set out of the overrides
#     (and the bot forgets an override the file drops). A file that is not
#     there, or holds nothing, reads as empty.
#   - _write_json: through a temp file of this process's own (the 6:45 task, the
#     family watch and a hand --set write the same files, and one shared ".tmp"
#     let one move the other's half-written file into place), swapped in by
#     replace_retry: the bot holds these open every few seconds, and a bare
#     os.replace fails while it does (Windows).
_READ_TRIES = 40
_READ_WAIT_S = 0.25


def _read_json(path: str, default, series=None):
    """The JSON in `path`: `default` when the file is not there, is empty or holds
    null. Raises (OSError, ValueError) when it is there and will not read, or is
    not of `default`'s type (or, given `series`, its "series" is not of that
    type): never read as empty."""
    txt = ""
    for i in range(max(1, _READ_TRIES)):
        try:
            with open(path, encoding="utf-8-sig") as f:
                txt = f.read()
            break
        except FileNotFoundError:
            return default
        except PermissionError:
            if i >= _READ_TRIES - 1:
                raise
            time.sleep(_READ_WAIT_S)
    data = json.loads(txt) if txt.strip() else None
    if data is None:
        return default
    if not isinstance(data, type(default)):
        raise ValueError(f"{path} holds a {type(data).__name__}, not a "
                         f"{type(default).__name__}: left as it is")
    if series is not None and not isinstance(data.get("series") or series(), series):
        raise ValueError(f'{path}: its "series" is not a {series.__name__}: left as it is')
    return data


def _write_json(path: str, data, **dump_kw) -> None:
    """`data` into `path` whole: a temp file of this process's own, swapped in by
    replace_retry. A failed write removes its temp file and raises."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, **dump_kw)
        replace_retry(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def load_file() -> dict:
    """The overrides file, {event: ISO}; {} when it is not there. A file that is
    there but will not read raises (_read_json): every caller writes it back whole."""
    return _read_json(EVENT_OVERRIDES_FILE, {})


def write_file(data: dict) -> None:
    _write_json(EVENT_OVERRIDES_FILE, data, indent=1, sort_keys=True)


# ---------------------------------------------------------------------------
# PROVENANCE SIDECAR (Jack 2026-08-06, after KXEARNINGSMENTIONCELH-26AUG06).
#
# Nasdaq's calendar carried NO time flag for CELH, nasdaq_release_datetime()
# fell through to its else-branch and wrote 16:00 ET, and the bot quoted the
# event straight through an 8:00am call whose results were already public. The
# written value is INDISTINGUISHABLE from a real after-close reading — both are
# exactly "T16:00:00-04:00" — so nothing downstream could tell a measurement
# from a guess, and the digest's cutoff audit (which compares DATES) saw a
# perfect match and said nothing.
#
# This records HOW each value was obtained, next to the file rather than in it:
# incentive_mm.load_file_event_overrides() (:1481) does
# `parse_iso_utc(str(iso).strip())` on every value and DROPS the entry when that
# returns None, so a richer value shape would silently delete the cutoff and
# hand the event back to the midnight-ET ticker rule — the exact failure this is
# meant to prevent. The overrides file keeps its {event: ISO8601} contract
# untouched; this file is advisory and every reader must work without it.
#
# The recorded ISO is stored ALONGSIDE the confidence so a reader can tell
# whether the provenance still describes the live value. Jack's --set of CELH to
# 07:00 supersedes the guess; without that check the digest would keep flagging
# a value a human had already fixed, which is how this kind of section turns
# into noise and gets skipped.
OVERRIDE_META_FILE = os.path.join(os.path.dirname(EVENT_OVERRIDES_FILE),
                                  "event_start_overrides_meta.json")

# Substrings that mark a resolver label as a GUESS rather than a reading. Kept
# as a marker list, not an equality test on today's label text, so the fail-safe
# default can be re-worded (or flipped from 4pm to 7am) without silently
# reclassifying every guess as a measurement. Deliberately high-specificity:
# these are matched against RESOLVER LABELS, but a mis-plumbed call site could
# hand this scraped IR page text, and a generic marker like "assumed" or
# "default" would then mark a real reading as a guess. One false "guess" a week
# is what turns the digest section it feeds into something Jack skips.
_GUESS_MARKERS = ("time n/a", "time unknown", "no time", "fail-safe")


def provenance_of(label: str) -> str:
    """"guess" when the resolver had no time and synthesized one, else "read"
    (a Nasdaq AMC/BMO flag, a scraped IR time, a broadcast schedule time)."""
    low = str(label or "").lower()
    return "guess" if any(k in low for k in _GUESS_MARKERS) else "read"


def provenance_batch(resolved, rel_resolved, stale_fixed, bc_resolved) -> list:
    """[(event, iso, label)] from the phase result lists.

    All four shapes are decoded HERE rather than by editing the phases, so the
    phases keep their existing tuples and this stays a single-site change. Both
    Nasdaq paths bracket their label into the evidence string; rel_resolved
    carries it bare in position 2."""
    out = []
    for t in resolved:                    # (ev, iso, src, evidence["[label]"])
        m = re.search(r"\[([^\]]{0,80})\]", str(t[3]) if len(t) > 3 else "")
        out.append((t[0], t[1], m.group(1) if m else "IR page call time"))
    for t in rel_resolved:                # (ev, iso, label, url, evidence)
        out.append((t[0], t[1], str(t[2]) if len(t) > 2 else ""))
    for t in stale_fixed:                 # (ev, iso, n, dpd, "nasdaq:X [label]")
        m = re.search(r"\[([^\]]{0,80})\]", str(t[4]) if len(t) > 4 else "")
        out.append((t[0], t[1], m.group(1) if m else "stale-ticker autofix"))
    for t in bc_resolved:                 # (ev, iso, network, title)
        # an RNC rally page is named so the WH schedule can replace it later
        out.append((t[0], t[1], "broadcast schedule [RNC events]"
                    if len(t) > 2 and t[2] == "RNC events" else "broadcast schedule"))
    return out


def record_meta(resolutions, file_data: dict) -> None:
    """Merge {event: provenance} for this run into the sidecar and prune keys
    the overrides file no longer has. `resolutions` is [(event, iso, label)].

    Never raises: the sidecar is advisory and must never be able to take down
    the scheduled task that writes the real overrides. A sidecar that is there
    but will not read is left as it is (logged): written over, every guess on
    it would have lost the record that re-checks it (provisional_events)."""
    try:
        meta = _read_json(OVERRIDE_META_FILE, {})
        stamp = datetime.now(timezone.utc).isoformat()
        for t in resolutions:
            try:
                ev, iso, label = str(t[0]), str(t[1]), str(t[2])
            except (IndexError, TypeError):
                continue
            meta[ev] = {"iso": iso, "confidence": provenance_of(label),
                        "label": label, "asof": stamp}
        for ev in [e for e in meta if e not in file_data]:
            meta.pop(ev, None)
        _write_json(OVERRIDE_META_FILE, meta, indent=1, sort_keys=True)
    except Exception as e:                       # advisory only — never fatal
        log(f"! override provenance sidecar not written: {e}")


def load_meta() -> dict:
    try:
        with open(OVERRIDE_META_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except (OSError, ValueError):
        return {}


def provisional_events(file_data: dict) -> set:
    """Events whose override is a FAIL-SAFE GUESS that is still standing.

    The `covered` short-circuits (:288/:447/:706/:773) skip anything already in
    the overrides file, so a value written once is never re-derived. That is
    correct for a MEASURED time and wrong for a guessed one: on 2026-08-06
    Nasdaq had already corrected CELH from "time-not-supplied" to
    "time-pre-market", the right answer sat in the same endpoint for four days,
    and the thirteen scheduled runs in between each skipped the event without
    emitting a single log line (`covered` is emailed, never logged). Only a
    guess is re-opened; a measurement, once taken, stays taken.

    Two guards, both load-bearing:
      * confidence must be "guess" — a hand `--set` records as "read" (see
        main()), so a re-check can never overwrite a human's answer;
      * the sidecar's recorded ISO must still equal the live file value — if
        anything has changed the value since, the record no longer describes it
        and the entry is somebody else's, not ours to move.
    Together these mean the re-check can only ever move a value that this
    resolver itself synthesized and that nobody has touched since."""
    out = set()
    for ev, rec in (load_meta() or {}).items():
        if not isinstance(rec, dict):
            continue
        if str(rec.get("confidence")) != "guess":
            continue
        if str(rec.get("iso") or "") != str(file_data.get(ev) or ""):
            continue
        out.add(ev)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry", action="store_true", help="no write, no email")
    ap.add_argument("--set", nargs=2, metavar=("EVENT", "ISO8601"),
                    help="manually set one override and exit")
    args = ap.parse_args(argv)

    if args.set:
        ev, iso = args.set[0].strip(), args.set[1].strip()
        if parse_iso_utc(iso) is None:
            print(f"unparseable ISO datetime: {iso}")
            return 2
        try:
            data = load_file()
        except (OSError, ValueError) as e:       # never written over (load_file)
            print(f"{EVENT_OVERRIDES_FILE} will not read ({type(e).__name__}: {e}); "
                  f"nothing written")
            return 1
        data[ev] = iso
        write_file(data)
        # A --set SUPERSEDES whatever the resolver guessed. Recording it is what
        # stops the digest's unverified section from going on flagging a value a
        # human has already checked (CELH was --set to 07:00 the same morning).
        record_meta([(ev, iso, "hand-set by operator")], data)
        print(f"wrote {ev} = {iso} -> {EVENT_OVERRIDES_FILE} "
              f"(bot hot-reloads within a cycle)")
        return 0

    client = build_client()
    load_file_event_overrides()          # bring file entries into the dict

    # ONE FAILED STEP, NOT A FAILED RUN (2026-12-05, "Make the 6:45 enroller
    # survive one failed step"). The first step to raise used to end the run: a
    # Kalshi error in the enroll pass left every release, call, stale-ticker and
    # broadcast cutoff of that run unresolved, and its summary and email unsent.
    # Now each step runs whatever the steps before it did. One that raises is
    # reported as the end of the run was -- "!" and its traceback in the task
    # log, and exit 1 for Task Scheduler's last result (the daily review reads
    # all three) -- and is named in the run summary the 7:20 email reads.
    failed: List[Tuple[str, str]] = []              # (step, error)

    def step_failed(step: str, e: BaseException) -> None:
        err = f"{type(e).__name__}: {e}"
        failed.append((step, err))
        log(f"! {step} FAILED this run ({err}); the other steps still run")
        traceback.print_exc()

    # The overrides file is read whole and written back whole: one that is there
    # but will not read stops the four cutoff steps and the write (read as
    # empty, the write replaced every override on file with this run's few).
    read_err = ""
    try:
        file_data = load_file()
    except Exception as e:                           # noqa: BLE001
        step_failed("reading the overrides file", e)
        file_data, read_err = {}, f"{type(e).__name__}: {e}"
    cutoffs = not read_err

    # Phase 1: enroll newly-programmed series that fit the strategy families.
    # A family file that will not write leaves out only its own series (_join).
    enrolled, review, join_failed = [], [], []
    try:
        enrolled, review = enroll_new_series(client, dry=args.dry, join_failed=join_failed)
    except Exception as e:                           # noqa: BLE001
        step_failed("enrolling new series (phase 1)", e)
    for s, why, sample in enrolled:
        log(f"ENROLLED {s} ({why}) e.g. {sample}")
    for s, why, sample in review:
        log(f"review: {s} ({why}) e.g. {sample}")
    for fam in sorted({f for _s, _w, _x, f, _e in join_failed}):
        rows = [(s, e) for s, _w, _x, f, e in join_failed if f == fam]
        failed.append((f"the {fam} join", f"{rows[0][1]}; not enrolled: "
                                          + ", ".join(s for s, _e in rows)))

    # Phase 3: company-disclosure RELEASE-time cutoffs. Parity with the call
    # check — scrape the settlement-source pages for the report date + after-
    # close/before-open timing, write the release override, flag the rest.
    now = datetime.now(timezone.utc)
    rel_resolved, rel_unresolved = [], []
    try:
        disclosure = discover_company_disclosure(client, now) if cutoffs else []
        for ev, occ_iso in disclosure:
            occ = parse_iso_utc(occ_iso or "")
            # Anchor for a year-less page date. Was `occ.year if occ else now.year`,
            # which lands a year LATE when the page date and the anchor fall either
            # side of Dec/Jan (a Dec 30 report read against a Jan occurrence).
            release_ref = occ or parse_event_date(ev) or now
            found = None
            # (a) precise IR/press page, if Kalshi's settlement source is a real one
            for url in source_urls(client, ev):
                try:
                    page = requests.get(url, headers=UA, timeout=15).text
                except Exception as e:
                    log(f"! fetch failed {url}: {e}")
                    continue
                hit = parse_release_time(page, ref=release_ref)
                if hit and ir_date_too_late(hit[0], release_ref):
                    log(f"! IR release date {hit[0].isoformat()} for {ev} is more than "
                        f"{IR_LATE_GUARD_DAYS}d after the event date; not written "
                        f"(fail closed) [{url}]")
                    hit = None
                if hit:
                    found = (url, *hit)
                    break
            # (b) fall back to the Nasdaq earnings calendar by ticker (overrides a
            # useless fiscal.ai-style settlement source with the real report date)
            if not found:
                ticker = company_ticker(ev.split("-")[0])
                if ticker:
                    hit = nasdaq_release_datetime(ticker, now, DISCLOSURE_LEAD_DAYS + 3)
                    if hit:
                        dt_et, label = hit
                        found = (f"nasdaq:{ticker}", dt_et, label,
                                 f"Nasdaq earnings calendar ({ticker})")
            if found:
                url, dt_et, label, evidence = found
                iso = dt_et.isoformat()
                file_data[ev] = iso
                rel_resolved.append((ev, iso, label, url, evidence))
                log(f"RELEASE resolved {ev} = {iso} [{label}]  [{url}]")
            else:
                rel_unresolved.append((ev, occ_iso))
                log(f"RELEASE UNRESOLVED: {ev} (kalshi occ={occ_iso})")
    except Exception as e:                       # noqa: BLE001
        step_failed("release cutoffs (phase 3)", e)

    # Phase 2: earnings-CALL cutoffs. Jack 2026-07-23: set the call cutoff to
    # the earnings RELEASE time (Nasdaq-resolved), not the call itself. Safe by
    # construction — the call is always at/after the release, so being out
    # before the release is out before the call — and actually BETTER, because
    # the release can pre-move the mention market (a "10k layoffs" release makes
    # the layoffs-mention market gap before the call). Also makes calls fully
    # automated: the exact call time has no reliable machine source (Kalshi
    # points these series at bloomberg.com, not the IR page), but Nasdaq gives
    # the release. Since 2026-09-27 the company's own announcement is read
    # FIRST (announced_release) and merged with Nasdaq, earlier wins; then the
    # IR call-time scrape, then --set on a miss.
    resolved, unresolved, covered = [], [], []
    conflicts = []           # (event, announced_release tuple) for the ACTION email
    upgraded, provisional_open = [], []
    try:
        events = discover_events(client) if cutoffs else []
        if cutoffs:
            log(f"active earnings events: {len(events)}")
        # PROVISIONAL RE-CHECK (Jack 2026-08-06, CELH). A fail-safe 7am guess is an
        # ADMISSION that nobody knows the time, so it is the one class of override
        # that must not be frozen by the `covered` short-circuit below. Everything
        # else keeps the old write-once behaviour.
        provisional = provisional_events(file_data)
        for ev in events:
            if ev in EVENT_START_OVERRIDES and ev not in provisional:
                covered.append(ev)
                continue
            series = ev.split("-")[0]
            tkr = (series[len(_EARNINGS_PREFIX):]
                   if series.startswith(_EARNINGS_PREFIX) else "")
            rel = (nasdaq_release_datetime(tkr, now, DISCLOSURE_LEAD_DAYS + 3)
                   if tkr else None)
            # The company's own notice first (see announced_release): it dates
            # what Nasdaq cannot and carries the real release time.
            ann = announced_release(client, ev, now, rel)
            if ann and ann[3]:
                conflicts.append((ev, ann))
            if ev in provisional:
                # ONLY a measured flag may replace a fail-safe guess. Anything else
                # (Nasdaq still has no time, or has dropped the row) leaves the
                # early cutoff exactly where it is — a re-check may push the bot's
                # stand-down LATER only on evidence, never on a second guess. The
                # company's own announcement is such evidence.
                if ann:
                    was = file_data.get(ev)
                    iso = ann[0].isoformat()
                    file_data[ev] = iso
                    upgraded.append((ev, was, iso, ann[1]))
                    resolved.append((ev, iso, ann[2],
                                     f"fail-safe guess {was} REPLACED by the "
                                     f"company's announcement [{ann[1]}]"))
                    log(f"PROVISIONAL UPGRADED {ev}: {was} -> {iso}  [{ann[1]}]  "
                        f"{ann[2]}")
                elif rel and provenance_of(rel[1]) == "read":
                    was = file_data.get(ev)
                    iso = rel[0].isoformat()
                    file_data[ev] = iso
                    upgraded.append((ev, was, iso, rel[1]))
                    resolved.append((ev, iso, f"nasdaq:{tkr}",
                                     f"fail-safe guess {was} REPLACED by a measured "
                                     f"Nasdaq flag [{rel[1]}]"))
                    log(f"PROVISIONAL UPGRADED {ev}: {was} -> {iso}  [{rel[1]}]")
                else:
                    provisional_open.append((ev, file_data.get(ev)))
                    # Logged on EVERY run, deliberately. The worst detail of the
                    # CELH post-mortem is not that the guess was wrong, it is that
                    # thirteen consecutive runs looked straight at it and said
                    # nothing, because `covered` is emailed and never logged.
                    log(f"provisional (still unmeasured) {ev} = {file_data.get(ev)}"
                        f"  [Nasdaq has no time flag; fail-safe cutoff stands]")
                continue
            if ann:
                iso = ann[0].isoformat()
                file_data[ev] = iso
                resolved.append((ev, iso, ann[2],
                                 f"call cutoff = earnings RELEASE per the company's "
                                 f"announcement [{ann[1]}]"))
                log(f"call {ev} = {iso}  (company announcement [{ann[1]}]  {ann[2]})")
                continue
            if rel:
                dt_et, label = rel
                iso = dt_et.isoformat()
                file_data[ev] = iso
                resolved.append((ev, iso, f"nasdaq:{tkr}",
                                 f"call cutoff = earnings RELEASE [{label}] "
                                 f"(safe: call is at/after the release)"))
                log(f"call {ev} = {iso}  (release proxy [{label}])")
                # A brand-new guess belongs in the unverified section of TODAY's
                # email, not only in tomorrow's digest: the morning it is written is
                # the cheapest moment for a human to look the call time up.
                if provenance_of(label) == "guess":
                    provisional_open.append((ev, iso))
                continue
            # Nasdaq had nothing -> try the IR page for the exact call time, else flag
            found = None
            for url in source_urls(client, ev):
                try:
                    page = requests.get(url, headers=UA, timeout=15).text
                except Exception as e:
                    log(f"! fetch failed {url}: {e}")
                    continue
                call_ref = parse_event_date(ev) or now
                hit = parse_call_time(page, ref=call_ref)
                if hit and ir_date_too_late(hit[0], call_ref):
                    log(f"! IR call date {hit[0].isoformat()} for {ev} is more than "
                        f"{IR_LATE_GUARD_DAYS}d after the event date; not written "
                        f"(fail closed) [{url}]")
                    hit = None
                if hit:
                    found = (url, *hit)
                    break
            if found:
                url, dt_et, evidence = found
                iso = dt_et.isoformat()
                file_data[ev] = iso
                resolved.append((ev, iso, url, evidence))
                log(f"resolved {ev} = {iso}  [{url}]")
            else:
                unresolved.append(ev)
                log(f"UNRESOLVED: {ev}")
    except Exception as e:                       # noqa: BLE001
        step_failed("earnings call cutoffs (phase 2)", e)

    # Phase 2b: STALE-TICKER TRAP autofix. These are already dead to the bot
    # (cutoff in the past) and will never self-heal, so they get a longer
    # Nasdaq horizon than the normal path and are reported with their cost.
    stale_fixed, stale_open = [], []
    try:
        stale = discover_stale_ticker_events(client, now) if cutoffs else []
        for ev, n_mkts, dpd, close in stale:
            if ev in file_data:
                continue
            series = ev.split("-")[0]
            tkr = (series[len(_EARNINGS_PREFIX):]
                   if series.startswith(_EARNINGS_PREFIX) else "")
            rel = (nasdaq_release_datetime(tkr, now, STALE_LOOKAHEAD_DAYS)
                   if tkr else None)
            ann = announced_release(client, ev, now, rel)
            if ann and ann[3]:
                conflicts.append((ev, ann))
            if ann:
                iso = ann[0].isoformat()
                file_data[ev] = iso
                stale_fixed.append((ev, iso, n_mkts, dpd, f"{ann[2]} [{ann[1]}]"))
                log(f"STALE-TICKER FIXED {ev} = {iso}  ({n_mkts} mkts, "
                    f"${dpd:,.0f}/day pool)  [{ann[1]}]  {ann[2]}")
            elif rel:
                dt_et, label = rel
                iso = dt_et.isoformat()
                file_data[ev] = iso
                stale_fixed.append((ev, iso, n_mkts, dpd, f"nasdaq:{tkr} [{label}]"))
                log(f"STALE-TICKER FIXED {ev} = {iso}  ({n_mkts} mkts, "
                    f"${dpd:,.0f}/day pool)  [nasdaq {tkr} {label}]")
            else:
                stale_open.append((ev, n_mkts, dpd, close))
                log(f"STALE-TICKER UNRESOLVED {ev}: {n_mkts} mkts, ${dpd:,.0f}/day "
                    f"pool earning $0 (ticker date passed, market open until "
                    f"{close:%Y-%m-%d})")
    except Exception as e:                       # noqa: BLE001
        step_failed("stale-ticker fixes (phase 2b)", e)

    # Phase 4: scheduled-broadcast mention events the bot cannot window.
    bc_resolved, bc_unresolved = [], []
    try:
        # RNC -> WH upgrade (2026-10-06): an RNC rally page gives the EVENT's start
        # (Grand Island: 4:30pm local), the WH schedule -- once it lists the rally,
        # usually the day of -- Trump's remarks (6:00pm local), the time a mention
        # market turns on. A start the RNC page set (and nothing has changed since)
        # gives way to a WH match; hand-set values are never touched.
        meta = load_meta()
        for ev, iso in sorted(file_data.items()):
            m_ev = meta.get(ev) or {}
            if not ev.startswith(WH_SCHEDULE_SERIES) \
                    or "[RNC events]" not in str(m_ev.get("label") or "") \
                    or m_ev.get("iso") != iso:
                continue
            d = parse_event_date(ev)
            if d is None or d.astimezone(ET).date() < now.astimezone(ET).date():
                continue
            try:
                _e = ((client.get_event(ev) or {}).get("event") or {})
            except Exception as e:
                log(f"! event fetch failed {ev}: {e}")
                continue
            wh = wh_schedule_start(_e.get("title") or "", d.astimezone(ET).date(),
                                   _e.get("sub_title") or "")
            if wh and wh[0].isoformat() != iso:
                new = wh[0].isoformat()
                file_data[ev] = new
                bc_resolved.append((ev, new, "WH schedule",
                                    f"{wh[1][:60]} (was {iso} from the RNC page)"))
                log(f"broadcast {ev} = {new}  [WH schedule over RNC {iso}]  {wh[1][:70]}")
        broadcast = discover_broadcast_mention_events(client, now) if cutoffs else []
        for ev, series in broadcast:
            if ev in EVENT_START_OVERRIDES or ev in file_data:
                continue
            iso, src, detail, title = auto_broadcast_start(client, ev, series)
            if iso:
                file_data[ev] = iso
                bc_resolved.append((ev, iso, src, detail))
                log(f"broadcast {ev} = {iso}  [{src}]  {detail[:70]}")
            else:
                bc_unresolved.append((ev, title))
                log(f"BROADCAST UNRESOLVED: {ev}  {title[:90]}")
    except Exception as e:                       # noqa: BLE001
        step_failed("broadcast starts (phase 4)", e)

    # `cutoffs`: never a write over an overrides file that would not read. No
    # step resolves anything then (each reads an empty file_data), and this
    # keeps it so if a later step resolves from somewhere else
    if cutoffs and not args.dry and (resolved or rel_resolved or bc_resolved or stale_fixed):
        try:
            write_file(file_data)
            record_meta(provenance_batch(resolved, rel_resolved, stale_fixed,
                                         bc_resolved), file_data)
        except Exception as e:                   # noqa: BLE001
            step_failed("writing the overrides file", e)

    # Split the run's findings into ACTION (needs Jack; the only thing that
    # can trigger this task's own email) and INFO (auto-handled; carried to
    # the 7:20 combined "IMM quotes and overrides" email via the run-summary
    # file, never emailed alone).
    act = []
    inf = []
    if read_err:
        # the bot keeps the overrides it last read (incentive_mm.load_file_event_
        # overrides) -- until it restarts, when an undated earnings event stands
        # down IMM_EARNINGS_UNDATED_LEAD_DAYS before its ticker date
        act.append(f"!! THE OVERRIDES FILE WILL NOT READ ({read_err}). This run "
                   f"resolved and wrote no cutoff (release, call, stale-ticker, "
                   f"broadcast) and left the file as it is. Fix or restore "
                   f"{EVENT_OVERRIDES_FILE}; the bot keeps what it last read until "
                   f"it restarts.")
        act.append("")
    if stale_open:
        lost = sum(d for _e, _n, d, _c in stale_open)
        act.append(f"!! STALE-TICKER TRAP — {len(stale_open)} event(s) "
                   f"earning $0 on ${lost:,.0f}/day of live pool. Kalshi's "
                   f"ticker date has passed but the market is still open, "
                   f"so the bot's cutoff sits in the PAST and it will "
                   f"NEVER quote these without an override:")
        for ev, n, dpd, close in stale_open:
            act.append(f"  {ev}  —  {n} markets, ${dpd:,.0f}/day pool, "
                       f"open until {close:%Y-%m-%d}")
            act.append(f'  python imm_earnings_overrides.py --set {ev} '
                       f'"YYYY-MM-DDTHH:MM:00-04:00"   # the REAL call time')
        act.append("")
    if bc_unresolved:
        act.append("BROADCAST mention events UNRESOLVED — quoting GATED "
                   "(no pads; whole event stands down on thin depth) until "
                   "--set gives the air time:")
        for ev, title in bc_unresolved:
            d = parse_event_date(ev)
            hint = (d.astimezone(ET).strftime("%Y-%m-%d")
                    if d else now.astimezone(ET).strftime("%Y-%m-%d"))
            act.append(f"    # \"{title[:110]}\"")
            act.append(f'  python imm_earnings_overrides.py --set {ev} '
                       f'"{hint}T20:00:00-04:00"   # VERIFY air time')
        act.append("")
    if stale_fixed:
        for ev, iso, n, dpd, src in stale_fixed:
            inf.append(f"stale-ticker auto-fixed: {ev} = {iso}  "
                       f"({n} mkts, ${dpd:,.0f}/day) [{src}]")
    if upgraded:
        for ev, was, iso, label in upgraded:
            inf.append(f"7am guess -> measured: {ev} = {iso}  [{label}]")
    if provisional_open:
        # Safe by construction (the bot stands down at 06:50 ET) and
        # auto-upgrades when Nasdaq publishes a time — info only, now
        # structurally unable to trigger an email.
        for ev, iso in provisional_open:
            inf.append(f"on 7am fail-safe guess (safe, auto-upgrades): {ev}")
    if bc_resolved:
        for ev, iso, net, title in bc_resolved:
            inf.append(f"broadcast resolved: {ev} = {iso}  [{net}]")
    if rel_resolved:
        for ev, iso, label, url, evidence in rel_resolved:
            inf.append(f"release resolved: {ev} = {iso}  [{label}]")
    if rel_unresolved:
        act.append("RELEASE cutoffs UNRESOLVED — verify the earnings press-"
                   "release datetime and run (after-close ~4pm ET, BMO "
                   "~before open). The template below is the SAFE default, "
                   "not a guess at the answer:")
        for ev, occ in rel_unresolved:
            hint = (parse_iso_utc(occ or "") or now).strftime("%Y-%m-%d")
            # 07:00, not 16:00. Jack 2026-08-06: a paste-ready template IS a
            # default — pasted unedited it becomes the override. A 4pm
            # template hands the operator the exact value that had the bot
            # quoting through CELH's 8am call, and it is the one an
            # interrupted human is most likely to run without checking.
            # 7am only costs a day of accrual if it is wrong.
            act.append(f'  python imm_earnings_overrides.py --set {ev} '
                       f'"{hint}T07:00:00-04:00"   # kalshi occ={occ} '
                       f'VERIFY; 7am = stand-down default, edit if AMC')
        act.append("")
    if enrolled:
        for s, why, sample in enrolled:
            inf.append(f"series enrolled: {s}  [{why}]  e.g. {sample}")
    elec_asks, elec_dated = election_asks(
        [(s, sample) for s, why, sample in enrolled if why == ELECTION_ENROLL_WHY])
    elec = [(s, sample) for s, sample, _n, _m in elec_asks]
    for s in elec_dated:
        inf.append(f"election series {s}: every paying event has its voting-day row "
                   f"(nothing to add)")
    if elec:
        act.append("ELECTION series enrolled by Kalshi category -- an event STANDS "
                   "DOWN until it has a verified voting-day row (python imm_rows.py "
                   "election add EVENT DATE --source A --source B; verify the date "
                   "yourself; Kalshi's ticker dates are not trusted):")
        for s, sample, n_un, n_ev in elec_asks:
            act.append(f"  {s}  {n_un} of {n_ev} event(s) with no row, e.g. {sample}")
        act.append("")
    # `review` (unclassified/blocked series, 242 as of 8/15) is deliberately
    # NOT in the email at all (Jack 8/15): it is chronic, and any such series
    # with real money on it already shows in the quote-gaps table as a
    # "not in allowlist" row with its ROI. Log-only (see enroll_new_series).
    if resolved:
        for ev, iso, url, evidence in resolved:
            inf.append(f"call resolved: {ev} = {iso}")
    if conflicts:
        act.append("SOURCES DISAGREE on the date -- the EARLIER was written "
                   "(standing down early only forfeits accrual). Check the "
                   "company's IR page; --set if the later one is right:")
        for ev, ann in conflicts:
            act.append(f"  {ev}: wrote {ann[0]:%a %b %d %H:%M} ET "
                       f"[{ann[1]}]; {ann[3]}")
            if ann[2]:
                act.append(f"    {ann[2]}")
        act.append("")
    if unresolved:
        act.append("UNRESOLVED calls — no company announcement found (IR "
                   "event feed, press releases) and nothing on Nasdaq's "
                   "calendar within reach. Verify the call date AND time, "
                   "then --set. The Nasdaq line is the RELEASE (anchor only): "
                   "the call is usually the same day shortly after, but "
                   "split reporters (e.g. airlines) call the next morning "
                   "— so confirm the date, don't assume it:")
        for ev in unresolved:
            # What the bot is doing meanwhile: the undated-call fallback in
            # incentive_mm.trade_cutoff_utc (ticker date - lead days).
            cut = imm.trade_cutoff_utc(ev, None, None)
            if cut is not None:
                act.append(f"    # bot {'stood' if cut <= now else 'stands'} "
                           f"down {cut.astimezone(ET):%a %b %d} (ticker date - "
                           f"{imm.EARNINGS_UNDATED_LEAD_DAYS:g}d) until dated")
            series = ev.split("-")[0]
            tkr = (series[len(_EARNINGS_PREFIX):]
                   if series.startswith(_EARNINGS_PREFIX) else "")
            rel = (nasdaq_release_datetime(tkr, now, DISCLOSURE_LEAD_DAYS + 3)
                   if tkr else None)
            if rel and provenance_of(rel[1]) == "read":
                rel_et = rel[0].astimezone(ET)
                # context anchor only — NOT the --set value
                act.append(f"    # Nasdaq: {tkr} releases {rel_et:%a %b %d} "
                           f"[{rel[1]}] — call same-day shortly after OR "
                           f"next AM; VERIFY the date")
                # The template is the RELEASE time itself, not release+1h.
                # Jack 2026-08-06: the old version offered 5:00pm after a
                # 4pm release and 8:30am after a 7am one — i.e. an hour of
                # quoting after the print is already public, which is the
                # CELH failure in miniature. Phase 2 above deliberately
                # cuts off at the RELEASE ("safe: call is at/after the
                # release"); the hint a human pastes has to agree with it.
                hint_iso = rel_et.isoformat()
            else:
                # Nasdaq had nothing, or had only a guess. Unknown -> the
                # stand-down default, never 4:30pm (which is what this line
                # used to offer). Standing down early forfeits accrual;
                # standing down late is how the bot ends up making markets
                # into a print.
                d = parse_event_date(ev)
                hint_iso = ((d.strftime("%Y-%m-%d") if d else "2026-MM-DD")
                            + "T07:00:00-04:00")
            act.append(f'  python imm_earnings_overrides.py --set {ev} '
                       f'"{hint_iso}"')
        act.append(f"(an undated earnings event stops quoting "
                   f"{imm.EARNINGS_UNDATED_LEAD_DAYS:g} days before Kalshi's "
                   f"ticker date -- IMM_EARNINGS_UNDATED_LEAD_DAYS. Until "
                   f"2026-09-27 it quoted to the market's Dec 31 expiry.)")
    for step, err in failed:
        inf.append(f"{step} FAILED this run: {err}")

    # Feed-audit fold (Jack 2026-08-22 "isnt there a daily sweeper? fold into
    # that"): NEW findings — unearnable series (the KXTEMPMIAH class), an
    # enrolled family's programs leaving the feed (the Aug-4 class), a new
    # paying family outside the allowlist (the KXAVGT class) — ride this
    # task's ACTION email; the one-line current state rides the run summary
    # into the 7:20 combined email. Deltas come from feed_audit_state.json,
    # so a standing finding pings once, not 3x/day. Never let an audit hiccup
    # sink the overrides run — the failure surfaces in the morning email.
    fa_found = {}
    try:
        import imm_feed_audit
        fa_act, fa_inf = imm_feed_audit.delta_for_email(
            client=client, save_state=not args.dry, found=fa_found)
    except Exception as e:               # noqa: BLE001 — task must not die
        fa_act, fa_inf = [], [f"feed-audit FAILED this run: {e}"]
        log(f"! feed audit failed: {e}")
    fa_act = with_verdicts(fa_act, fa_found)
    act += fa_act
    inf += fa_inf

    # PICK-OFF WINDOWS (imm_pickoff, 2026-09-27) no longer run here: Jack
    # 2026-11-23 took the block out of the digest, the dashboard, the 7:20
    # email and this task's email ("Yes, remove both").

    tallies = (f"calls {len(resolved)}+/{len(unresolved)}?, "
               f"releases {len(rel_resolved)}+/{len(rel_unresolved)}?, "
               f"broadcast {len(bc_resolved)}+/{len(bc_unresolved)}?"
               + (f", {len(enrolled)} enrolled" if enrolled else "")
               + (f", {len(stale_fixed)} stale fixed" if stale_fixed else "")
               + (f", {len(stale_open)} STALE OPEN" if stale_open else "")
               + (f", audit {_n_found(fa_found)} new" if _n_found(fa_found) else "")
               + (f", {len(conflicts)} DATE CONFLICT" if conflicts else "")
               + (f", {len(failed)} step(s) FAILED" if failed else ""))

    # WHAT THE FEED AUDIT DID NOT ASK ABOUT reaches Jack with the next ACTION
    # email (2026-12-30). The 7:20 combined email that showed the info lines has
    # been off since 10/11, so a note from a run with nothing to ask was read by
    # nobody. Each run's record carries the notes no ACTION email has sent yet.
    earlier = []
    # Run summary (kept for the last 8 runs; imm_review reads it).
    if not args.dry:
        # this task's own record, not a file the bot reads: one that will not
        # read (past _read_json's retries of a lock) is replaced by this run's,
        # as before -- now logged, as it dropped the earlier runs' info lines
        try:
            runs = _read_json(SUMMARY_FILE, [])
        except Exception as e:                       # noqa: BLE001
            log(f"! run summary {SUMMARY_FILE} will not read ({type(e).__name__}: {e}); "
                f"this run's replaces it")
            runs = []
        earlier = unsent_notes(runs)
        noted = [f"{now.astimezone(ET):%m/%d %H:%M} ET {s}" for s in fa_found.get("quiet") or []]
        runs.append({"ts": now.isoformat(), "tallies": tallies,
                     "action_lines": act, "info": inf,
                     "quiet": [] if act else (earlier + noted)[-QUIET_MAX:],
                     "covered": len(covered),
                     "failed": [list(x) for x in failed]})
        try:
            _write_json(SUMMARY_FILE, runs[-8:], indent=1)
        except Exception as e:                       # noqa: BLE001
            step_failed("writing the run summary", e)

    # This task emails on its own ONLY when something needs Jack; routine
    # auto-handled runs are in the log and the run summary.
    if not args.dry and act:
        lines = ["Earnings call + release override run — ACTION NEEDED", ""]
        lines += act
        if inf:
            lines.append("auto-handled this run:")
            lines += [f"  {s}" for s in inf]
            lines.append("")
        if earlier:
            lines.append("not asked about, from the runs since your last ACTION email:")
            lines += [f"  {s}" for s in earlier]
            lines.append("")
        if covered:
            lines.append(f"already covered: {', '.join(covered)}")
        subject = "IMM overrides ACTION: " + (action_subject(
            read_err=read_err, stale_open=stale_open, conflicts=conflicts,
            unresolved=unresolved, rel_unresolved=rel_unresolved,
            bc_unresolved=bc_unresolved, elec=elec, found=fa_found) or tallies)
        alerter = Alerter("IMM-EARNINGS", live=True)
        if alerter.enabled:
            ok = alerter.send_message("\n".join(lines), subject=subject)
            log(f"action email: {'sent' if ok else 'FAILED'}")
        else:
            log("alert credentials not configured; action summary not emailed")
            print("\n".join(lines))
    else:
        log(f"{'no action email' if failed else 'no action needed'} ({tallies}); "
            f"{len(covered)} covered, "
            f"{len(provisional_open)} provisional, dry={args.dry}; "
            f"summary saved")

    return 1 if failed else 0


QUIET_MAX = 30          # notes held for the next ACTION email, newest kept


def unsent_notes(runs) -> list:
    """The feed audit's notes no ACTION email has carried yet: the last run's
    "quiet" (a run that emailed saved none)."""
    last = runs[-1] if isinstance(runs, list) and runs else None
    held = last.get("quiet") if isinstance(last, dict) else None
    return [str(s) for s in held] if isinstance(held, list) else []


def _n_found(found: dict) -> int:
    """The feed audit's NEW findings (imm_feed_audit.delta_for_email's `found`)."""
    return sum(len((found or {}).get(k) or []) for k in ("unearnable", "absent", "families"))


def enrol_verdicts(series) -> dict:
    """imm_unquoted.verdicts for the feed audit's new paying families."""
    import imm_unquoted
    return imm_unquoted.verdicts(series, imm.STATUS_DIR)


def with_verdicts(act, found) -> list:
    """The feed audit's action lines with the scan's verdict under each new
    paying family (review R-261220-16; Jack 2026-12-21: "yes, do all three", the
    third "show its verdicts in the enrolment email"): the email named
    KXVENUEPERFORM's $511/day pool and not that Jack had turned it off on 11/05.
    found["verdicts"] gets each one's short word for the subject. The lines come
    back as they were when no verdict can be read."""
    fams = [s for s, _d in (found or {}).get("families") or []]
    if not fams:
        return act
    try:
        said = enrol_verdicts(fams)
    except Exception as e:               # noqa: BLE001 -- the alert goes out without it
        log(f"! enrolment verdicts not read: {type(e).__name__}: {e}")
        return act
    found["verdicts"] = {s: v.get("short") or "" for s, v in said.items()}
    out = []
    for ln in act:
        out.append(ln)
        s = (ln.split() or [""])[0]
        if s in said and ln.startswith("  ") and "/day pool" in ln:
            out.append(f"      {said[s]['text']}")
    return out


def _names(xs, n=3) -> str:
    xs = list(xs)
    return ", ".join(xs[:n]) + (f" +{len(xs) - n} more" if len(xs) > n else "")


def action_subject(read_err="", stale_open=(), conflicts=(), unresolved=(),
                   rel_unresolved=(), bc_unresolved=(), elec=(), found=None) -> str:
    """The ACTION email's subject: what needs Jack, in words, most urgent
    first (Jack 2026-12-09: "go through my email alerts and find any that arent
    formatted clearly and fix it"). It read "calls 0+/0?, releases 0+/0?,
    broadcast 0+/0?, audit 3 new" -- three zero tallies, then a count of the
    feed audit's LINES -- for one new paying family. '' = nothing to name."""
    found = found or {}
    fams = list(found.get("families") or [])
    parts = []
    if read_err:
        parts.append("the overrides file will not read")
    if stale_open:
        parts.append(f"{len(stale_open)} stale-ticker trap(s): "
                     + _names(ev for ev, *_r in stale_open))
    if conflicts:
        parts.append(f"{len(conflicts)} date conflict(s): " + _names(ev for ev, _a in conflicts))
    if unresolved:
        parts.append(f"{len(unresolved)} earnings call(s) with no date: " + _names(unresolved))
    if rel_unresolved:
        parts.append(f"{len(rel_unresolved)} release date(s) to verify: "
                     + _names(ev for ev, _o in rel_unresolved))
    if bc_unresolved:
        parts.append(f"{len(bc_unresolved)} broadcast event(s) with no date: "
                     + _names(ev for ev, _t in bc_unresolved))
    if elec:
        parts.append(f"{len(elec)} election series need a voting day: "
                     + _names(s for s, _x in elec))
    if found.get("unearnable"):
        parts.append(f"{len(found['unearnable'])} unearnable series: "
                     + _names(found["unearnable"]))
    if found.get("absent"):
        n = len(found["absent"])
        parts.append(f"{n} enrolled famil{'y' if n == 1 else 'ies'} left the feed: "
                     + _names(found["absent"]))
    if fams:
        n = len(fams)
        said = found.get("verdicts") or {}
        parts.append(f"{n} new paying famil{'y' if n == 1 else 'ies'} not enrolled: "
                     + _names(f"{s} ${d:,.0f}/day" + (f" ({said[s]})" if said.get(s) else "")
                              for s, d in fams))
    return "; ".join(parts)


if __name__ == "__main__":
    sys.exit(main())
