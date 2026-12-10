#!/usr/bin/env python3
"""Carbon Arc fair values for incentive_mm's Carbon Arc-settled markets.

Every Kalshi Carbon Arc contract ("Amazon Credit Card Spend for September
2026 above 104") resolves on the FIRST value Carbon Arc reports for the
month: a year-over-year index, 100 = flat. Carbon Arc's Prisms feed carries
the month-to-date (MTD) value of that same index, refreshed daily and
lagged 2-6 days (point of sale ~2, card spend ~3, app downloads ~5, foot
traffic / ad spend ~6). That MTD series is what the informed flow in these
books trades on: on 2026-09-26 the market-implied median sat within ~0.5
index points of the MTD value on card spend, point of sale and foot
traffic, and our own fills marked out -7.8c/contract (bids -14.6c).

Jack 2026-09-26, with Carbon Arc's written consent: "use Carbon Arc's data
when quoting". This module turns the feed into, per series and measurement
month, a normal N(mu, sigma) for the first print:

    mu      = latest MTD value of a COMPLETE day + CA_DRIFT_PTS (default 0);
              a point for the day still in progress is dropped
              (CA_DROP_OPEN_DAY, 2026-10-10)
    sigma   = CA_SIGMA_MULT * sqrt(((1 - w) * sigma_m) ** 2 + floor ** 2)
              * early_sigma_mult(category, days observed)
    w       = days observed / days in the month (the data_through day)
    sigma_m = stdev of the entity's month-over-month changes (hist_yoy):
              the scale of what the unobserved rest of the month can move
    floor   = max(CA_SIGMA_FLOOR_PTS, CA_SIGMA_FLOOR_REL * mu): the gap
              between an MTD read and the first print. Revisions are real
              and one-sided: August card-spend values were later revised UP
              a median 3.4 points over the first print (foot traffic ~0),
              so only the FIRST print matters and hist_yoy's revised values
              are used for their month-to-month SPREAD only, never a level.
    CA_SIGMA_MULT 1.7 = the median ratio of market-implied sigma to this
              formula without it on 2026-09-26 (card 1.71, POS 1.51, foot
              traffic 1.77, ads 1.76, apps 1.56), so a gate built on it
              fires on real divergence rather than on model overconfidence.
    early_sigma_mult = max(1, A / sqrt(days observed)) per category (see
              CA_EARLY_SIGMA_A): the first days' reads miss by more than
              the formula says on card spend and foot traffic.

READ FROM THE FIRST DAY (Jack 2026-10-04, "yes ship it"). Until then a month
had no entry before 10% of it was observed, and with the feed's 2-6 day lag
every market's measurement month went unread for its first ~6-10 days.
That is exactly when the bot quoted: the September book stopped on 9/26
(the late-month rule), a day before the feed came online, and the October
book quoted from 10/01 on no read at all -- the gate never stood a single
market aside, and the October fills were the worst-marked Carbon Arc fills
yet (-9.4c/contract at 24h, -$462 on 5,426 contracts by 10/04, point of
sale -$231). Replayed, point of sale's day-1 read would have prevented
6-20 of those fills, $86-142 of the loss, for $16-46 of reward (sigma x3.4
to x1). So a read is an entry from its first day, with sigma
widened where the early days are known to be noisy (CA_EARLY_SIGMA_A,
CA_MIN_OBS_DAYS); the 20%-of-mu noise cap in incentive_mm still turns the
gate off for a read too vague to overrule the book.

incentive_mm prices a strike K as P(first print > K) and stands a market
down when its touch fights that fair (the rain-gate shape). Series ->
(prism, entity) comes from each series' Kalshi settlement-source URL
(".../prisms?prism=<id>&entity=<name>"), read from Kalshi's GET /series
catalog at most once a day -- signed when incentive_mm passes its reader,
publicly otherwise.

Feed, in CA_FEED_CONFIG (default ~/.carbonarc_feed.json, outside the repo
because the repo is public) as {"token": ..., "url": ...}, or the env vars
IMM_CA_FEED_TOKEN / IMM_CA_FEED_URL:
  - a TOKEN alone (the Carbon Arc account's API token, app.carbonarc.ai ->
    Developers) reads the official Prisms API, the one the `carbonarc` SDK's
    client.prisms wraps: GET {CA_API_HOST}/v2/prisms?insight_id=<id> per
    insight, falling back to GET /v2/prisms/<prism_id>, with
    "Authorization: Bearer <token>". Carbon Arc: "Any valid API token may
    read prisms. There is no entitlement to enable and no cost per call."
    The prism -> insight map is learned on the first read and kept in the
    fair file, so a steady sweep is one call per insight (~6), not per
    prism (~40).
  - a URL (+ optional token as Bearer) is read as one payload.
Either way the data is the Prisms JSON shape

    {"prisms": [{"prism_id", "category", "data_through",
                 "last_refreshed_at",
                 "entities": [{"entity_name",
                               "mtd_yoy": [{"date", "value"}, ...],
                               "hist_yoy": [{"month", "value"}, ...]}]}]}

Unset URL = no fetch: write_fair_file returns (0, 0) without touching the
file, so incentive_mm's gate stays open and quoting is exactly as before.
Every failure mode degrades the same way (per-entry TTL in the bot).

Every new vintage (an entity's data_through moving) is appended to
CA_VINTAGE_FILE so the model can be calibrated against the prints.

Standalone:
    python carbon_arc_fair.py --payload saved.json --out fair.json
"""

import argparse
import calendar
import json
import math
import os
from replace_retry import replace_retry  # a reader holding the file (the bot, the fair snapshotter) no longer costs a refresh (review R-261130-02)
import statistics
import sys
import time
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import pytz
import requests


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


STATUS_DIR = os.environ.get(
    "IMM_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\incentive-mm")
# Feed settings live OUTSIDE the repo (it is public): the env vars win, else
# a JSON file {"url": ..., "token": ...} in the user's home directory. Read
# at call time, so adding the file needs no restart.
CA_FEED_CONFIG = os.environ.get(
    "IMM_CA_FEED_CONFIG",
    os.path.join(os.path.expanduser("~"), ".carbonarc_feed.json"))
CA_VINTAGE_FILE = os.environ.get(
    "IMM_CA_VINTAGE_FILE", os.path.join(STATUS_DIR, "carbon_arc_vintages.jsonl"))
KALSHI_SERIES_URL = os.environ.get(
    "IMM_CA_SERIES_URL",
    "https://api.elections.kalshi.com/trade-api/v2/series")
# the official API host (the carbonarc SDK's BaseAPIClient default)
CA_API_HOST = os.environ.get("IMM_CA_API_HOST", "https://api.carbonarc.co")
CA_SIGMA_MULT = _env_float("IMM_CA_SIGMA_MULT", 1.7)
CA_SIGMA_FLOOR_PTS = _env_float("IMM_CA_SIGMA_FLOOR_PTS", 1.0)
CA_SIGMA_FLOOR_REL = _env_float("IMM_CA_SIGMA_FLOOR_REL", 0.01)
# fallback month-to-month spread (fraction of mu) when an entity has fewer
# than 3 usable month-over-month changes
CA_SIGMA_M_DEFAULT_REL = _env_float("IMM_CA_SIGMA_M_DEFAULT_REL", 0.05)
CA_DRIFT_PTS = _env_float("IMM_CA_DRIFT_PTS", 0.0)
# CYBER MONDAY MOVES INTO NOVEMBER (Jack 2026-11-01: "id like to account for
# black friday/cyber monday in fair value", then "Estimates only" -- no
# purchase of per-company daily data).
# - Carbon Arc's YoY compares the same calendar dates. Thanksgiving and Black
#   Friday fall in November both years, but Cyber Monday does not: 11/30/2026,
#   12/1/2025. So November 2026 holds Cyber Monday where November 2025 held
#   an ordinary Saturday (11/1).
# - The read through ~11/23 compares like for like, and that is every read
#   the bot quotes on before its 11/26 stop. The print lands above that read
#   by the swap's share of the month.
# - Adobe's 2025 totals put the swap at ~+8% for pure online spend: Cyber
#   Monday $14.25B online, an ordinary day ~$3.5-4B, November ~$129B.
# - So the read is multiplied, for these series only:
#   - Amazon, Temu and Shein x1.075.
#   - Affirm, Afterpay and Klarna x1.02. A card panel sees BNPL repayments:
#     a Pay-in-4 charges a quarter of a Cyber Monday purchase that day, and
#     the rest lands in December both years.
# - Sigma widens by half the shift, added in quadrature (holiday_entry).
# - Only reads through day CA_HOLIDAY_THROUGH_DAY take it. Later, the read
#   starts to hold the holiday week itself, and the bot has stopped (11/26).
# - IMM_CA_HOLIDAY=0 turns it off. IMM_CA_HOLIDAY_FACTORS
#   "YYYY-MM:SERIES=factor,...;..." replaces the table.
CA_HOLIDAY_ENABLE = os.environ.get("IMM_CA_HOLIDAY", "1") == "1"
CA_HOLIDAY_THROUGH_DAY = 25
CA_HOLIDAY_SIGMA_SHARE = 0.5
_DEFAULT_CA_HOLIDAY = ("2026-11:KXAMZNCC=1.075,KXTEMUCC=1.075,KXSHEINCC=1.075,"
                       "KXAFRMCC=1.02,KXAFTERPAYCC=1.02,KXKLARCC=1.02")
CA_HOLIDAY_FACTORS: Dict[str, Dict[str, float]] = {}
for _part in os.environ.get("IMM_CA_HOLIDAY_FACTORS", _DEFAULT_CA_HOLIDAY).split(";"):
    _month, _, _rows = _part.partition(":")
    for _kv in _rows.split(","):
        _s, _, _f = _kv.partition("=")
        try:
            CA_HOLIDAY_FACTORS.setdefault(_month.strip(), {})[_s.strip()] = float(_f)
        except ValueError:
            continue
# POINT-OF-SALE CALENDAR FACTORS (Jack 2026-11-01: "implement the proper drift
# fix, based on historical data"; "Yes, buy it", 39.92 promo tokens for the
# four POS prisms' daily sales, 10/25-1/3 of 2024-25 and 2025-26).
# - The read is a month-to-date YoY, so the days it has not seen move the print:
#   which weekdays and holidays they hold this year against last year.
#   - Through November 8 the read holds two Sundays where last year's held two
#     Saturdays: the print lands ~4-5% above it.
#   - Thanksgiving week falls a day earlier against last year.
#   - Last year's base itself is uneven.
# - The factor is the expected final over the read at the read's data_through
#   day. It assumes this year's days follow 2024's days weekday- and
#   Thanksgiving-aligned (728 days back), against 2025's actual same-date base.
# - Back-test: November 2025 predicted from 2024 alone. Median miss of the final
#   0.90 / 0.71 / 0.54% against 1.35 / 1.31 / 1.26% for the read alone (days
#   13-17 / 18-22 / 23-27). December came out WORSE than the read (Christmas
#   week moves with the date, not the weekday), so the file holds November only.
# - The table is derived from Carbon Arc's data, so it lives OUTSIDE the public
#   repo, in CA_CALENDAR_FILE: {"YYYY-MM": {series: {"day": factor}}}, built by
#   C:\Users\jackd\carbonarc_data\scripts\pos_factors.py.
# - It is re-read when its mtime changes; no file, no factor. Sigma widens by
#   CA_CALENDAR_SIGMA_SHARE of the shift, in quadrature. IMM_CA_CALENDAR=0
#   turns it off.
CA_CALENDAR_ENABLE = os.environ.get("IMM_CA_CALENDAR", "1") == "1"
CA_CALENDAR_FILE = os.environ.get(
    "IMM_CA_CALENDAR_FILE",
    os.path.join(os.path.expanduser("~"), "carbonarc_data", "ca_calendar_factors.json"))
CA_CALENDAR_SIGMA_SHARE = 0.5
_calendar_cache: Dict[str, object] = {"mtime": None, "table": {}}


def calendar_table() -> Dict[str, Dict[str, Dict[str, float]]]:
    """CA_CALENDAR_FILE's month -> series -> day -> factor table, re-read when the
    file changes; {} when it is missing or unreadable."""
    try:
        mtime = os.path.getmtime(CA_CALENDAR_FILE)
    except OSError:
        _calendar_cache.update(mtime=None, table={})
        return {}
    if mtime != _calendar_cache["mtime"]:
        try:
            with open(CA_CALENDAR_FILE, encoding="utf-8") as f:
                raw = json.load(f) or {}
            table = {m: v for m, v in raw.items() if not m.startswith("_") and isinstance(v, dict)}
        except (OSError, ValueError):
            table = {}
        _calendar_cache.update(mtime=mtime, table=table)
    return _calendar_cache["table"]  # type: ignore[return-value]


# no entry until this fraction of the month is observed. 0.10 (~3 days)
# until 2026-10-04, which left every month unread for its first ~6-10 days
# once the feed lag is added (READ FROM THE FIRST DAY, above);
# IMM_CA_MIN_OBS_FRAC=0.10 with IMM_CA_EARLY_SIGMA=0 restores the old model.
CA_MIN_OBS_FRAC = _env_float("IMM_CA_MIN_OBS_FRAC", 0.0)
# EARLY-MONTH SIGMA (2026-10-04). Measured on September's daily paths (75
# entities; each day-k read against the month's last read, divided by the
# sigma above): card spend missed by 7.7x sigma on day 1 and 1.4-2.4x on
# days 2-5 (23-26% of misses past 2 sigma), foot traffic by 1.2-1.9x on
# days 1-2 (plus a Labor Day calendar shift on days 4-5), while apps and ad
# spend stayed inside it (0.6-1.35x; the noise cap already turns most of
# them off early). sigma is multiplied by max(1, A / sqrt(days observed)),
# which brings card spend's days 2-5 to 0.95-1.0x and foot traffic's days
# 1-3 to 0.7x. Point of sale had no early path on file (its prism rolled to
# October before one was kept) and shipped at 1; its first October path,
# minutes after deploy, swung with the weekday mix like card spend's --
# Miller Lite 97.7 -> 108.7 -> 95.0 over Oct 1-3, every brand in step (C4
# 131 -> 121, Rogue 74 -> 66), a ~1.2-sigma RMS move in two days -- so it
# takes card spend's A until its own path calibrates it. The replay of its
# day-1 read still nets +$70 at that width ($86 avoided, $16 forgone). Keys
# are the prism's category, lowercased; an unknown category takes the
# widest A.
CA_EARLY_SIGMA_A = {"credit card": 3.4, "foot traffic": 2.5,
                    "advertising": 1.8, "app": 1.8, "point of sale": 3.4}
CA_EARLY_SIGMA_A_DEFAULT = 3.4
CA_EARLY_SIGMA_ENABLE = os.environ.get("IMM_CA_EARLY_SIGMA", "1") == "1"
# a card-spend read of ONE day is past repair (7.7x sigma): two days first
CA_MIN_OBS_DAYS = {"credit card": 2}
# an MTD read whose data_through is older than this is not a read of the
# month in progress (feed stalled) -> no entry
CA_MAX_DATA_AGE_DAYS = _env_float("IMM_CA_MAX_DATA_AGE_DAYS", 10)
# THE DAY IN PROGRESS IS NOT A READ (Jack 2026-10-10, "ship 1", from the
# Carbon Arc review). Since 10/07 14:43Z the point-of-sale prisms carry the
# CURRENT day as their last mtd_yoy point. The index is month-to-date this
# year over last year, so a day that has barely begun puts last year's whole
# day in the denominator against a sliver of this year's: those reads sat at
# ~(k-1)/k of the complete-day value, -11% to -14% on Oct 7-9. The books
# priced the complete value (implied median +16.2% over those reads, +1.4%
# over the corrected ones), and 52-72% of the POS rows had their BIDS capped
# by it, with no follow-through. A point dated on or after the current
# calendar day in CA_DAY_TZ (US/Pacific, the last US day to end) is dropped
# and the previous, complete day is priced. The other categories lag 3-6 days
# and never carry such a point. IMM_CA_DROP_OPEN_DAY=0 restores the raw
# last point.
#
# "THE CURRENT DAY" IS THE DAY OF THE PRISM'S LAST REFRESH, not the clock's
# (2026-10-11, a hole in the 10/10 fix). The point a refresh carries for
# its own day stays partial until the NEXT refresh, and point of sale
# refreshes once a day at ~07:50 ET. Keyed on the clock, Pacific midnight
# made yesterday's partial point "complete": on 10/10 from 07:00Z to the
# 11:55Z refresh every POS read fell back to it (Sprite 91.64 -> 81.83, C4
# 128.34 -> 113.25), and the gate capped the bids of ~86 of ~125 POS markets
# (resting bids per cycle 39, against ~125 either side of the gap) through
# the x6 Saturday quiet hours. A point is now open when it is dated on or
# after the Pacific day of the prism's last_refreshed_at (or of now, when
# that stamp is missing, unparseable or older than the point itself).
CA_DROP_OPEN_DAY = os.environ.get("IMM_CA_DROP_OPEN_DAY", "1") == "1"
CA_DAY_TZ = os.environ.get("IMM_CA_DAY_TZ", "US/Pacific")
SERIES_MAP_TTL_SECS = 24 * 3600
HTTP_TIMEOUT = 20
# DATA SCHEDULES (Jack 2026-10-15: "do 2 and 3" -- option 2, stand aside
# around each panel's scheduled update). Carbon Arc publishes when each data
# panel next updates (GET /v2/library/schedule/<dataset>, free with the
# account token): {"schedules": [{"next_run_start", "next_run_end",
# "last_update"}]}, UTC. A prism refreshes minutes after its panel (card
# spend on 10/15: panel 15:40:27Z, prism 15:43:43Z) and our poll sees it up
# to CA_FAIR_REFRESH_SECS later, so anyone reading the panel itself is ahead
# of us at every drop; ad spend updates weekly (10/10 06:30Z, then 10/17
# 08:00Z; the 10/10 sweep followed its last drop). The fair file carries each
# category's window and incentive_mm stands that category aside around it
# (CA_SCHEDULE_HOLD). Category -> panel, matched on the 10/15 update times:
# card spend CA0056 (US Complete Panel), point of sale CA0029 (convenience
# stores), foot traffic CA0060, apps CA0054 (App Intelligence), ad spend
# CA009 (Digital Advertising). IMM_CA_SCHEDULE_DATASETS: "category=dataset;
# ..." ("" = off); re-read every CA_SCHEDULE_REFRESH_SECS, and within 2 min
# once a window has closed (to pick up the next run).
_DEFAULT_CA_SCHEDULE_DATASETS = ("credit card=CA0056;point of sale=CA0029;"
                                 "foot traffic=CA0060;app=CA0054;advertising=CA009")
CA_SCHEDULE_DATASETS: Dict[str, str] = {}
for _part in os.environ.get("IMM_CA_SCHEDULE_DATASETS",
                            _DEFAULT_CA_SCHEDULE_DATASETS).split(";"):
    if "=" in _part:
        _cat, _ds = (x.strip() for x in _part.split("=", 1))
        if _cat and _ds:
            CA_SCHEDULE_DATASETS[_cat.lower()] = _ds
CA_SCHEDULE_REFRESH_SECS = _env_float("IMM_CA_SCHEDULE_REFRESH_SECS", 900)
CA_SCHEDULE_RECHECK_SECS = 120

# A REFUSED FEED IS REMEMBERED AND LOGGED ONCE A DAY (review R-261209-07; Jack
# 2026-12-10: "do the housekeeping"). The Carbon Arc subscription ended (Jack
# 2026-12-06: "carbon arc subscription ended"; 12/07 "Keep as is": the
# families quote on without the fair). From 12/05 ~19:35Z every sweep died on
# a 401 at the first prism read. It raised to incentive_mm's refresher, which
# logged "! ca-fair refresh failed" once per bot start (about 7 a day). And
# since the file was never rewritten, each sweep re-read Kalshi's whole series
# catalog (~14k series, every 2 min) once the map's 24 h TTL ran out on 12/06.
# Now a 401 / 403 from Carbon Arc is remembered in CA_AUTH_STATE_FILE (beside
# the fair file, no "fair" in its name, so imm_fair_marks never reads it), and
# write_fair_file returns (0, 0) without raising and WITHOUT A WRITE: the fair
# file stays exactly as the last good sweep left it, and the bot's per-entry
# TTL treats its reads as stale, as it has since 12/05. Nothing quoted changes.
# While refused, the only read is one probe every CA_AUTH_RETRY_SECS (and at
# once when the feed settings change: a new token in CA_FEED_CONFIG), with no
# catalog read. One line per ET day: the first refusal as an error ("!"),
# each later day a plain reminder. A probe that gets through clears the state
# ("feed accepted again") and the sweep runs as before.
# NO REFRESH WHILE THE FAMILY IS OFF (the same review): with `admitted` (the
# bot's family test, fair_family_admitted), a sweep in which no series of the
# map is admitted reads and writes nothing (one line a day,
# CA_IDLE_STATE_FILE). Every Carbon Arc family that still quotes passes it,
# so today this never fires.
# Kill switch IMM_CA_FAIR_FORCE=1: every sweep reads Carbon Arc, and a refusal
# raises to the caller, as before.
CA_FORCE_ENV = "IMM_CA_FAIR_FORCE"
CA_AUTH_STATE_FILE = os.environ.get(
    "IMM_CA_AUTH_STATE_FILE", os.path.join(STATUS_DIR, "carbon_arc_feed_auth.json"))
CA_IDLE_STATE_FILE = os.environ.get(
    "IMM_CA_IDLE_STATE_FILE", os.path.join(STATUS_DIR, "carbon_arc_refresh_idle.json"))
CA_AUTH_RETRY_SECS = max(60.0, _env_float("IMM_CA_AUTH_RETRY_SECS", 3600))
try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - Windows without tzdata
    _ET = pytz.timezone("US/Eastern")


def _log(msg: str) -> None:
    # ASCII only: the IMM task console is cp1252
    print(f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} "
          f"[ca-fair] {msg}", flush=True)


# the last signed-read failure, so each distinct one is logged once
_signed_err: Optional[str] = None


def _signed_read(get_json: Optional[Callable[[str, dict], dict]], path: str,
                 params: dict) -> Optional[dict]:
    """A SIGNED Kalshi read through `get_json(path, params)`, or None when
    there is no reader or it failed -- the caller then reads the public
    endpoint as before. incentive_mm passes the reader (2026-09-27): Kalshi
    throttles unsigned list reads from any IP, while signed reads ride the
    account's token bucket. Each distinct failure is logged once."""
    global _signed_err
    if get_json is None:
        return None
    try:
        js = get_json(path, dict(params))
        if not isinstance(js, dict):
            raise ValueError(f"signed read returned {type(js).__name__}")
    except Exception as e:
        err = f"{type(e).__name__}: {str(e)[:120]}"
        if err != _signed_err:
            _log(f"! signed Kalshi read failed ({err}); reading the public endpoint")
        _signed_err = err
        return None
    if _signed_err is not None:
        _log("signed Kalshi reads back")
        _signed_err = None
    return js


def feed_settings() -> Tuple[str, str]:
    """(url, token) for the feed: the env vars when either is set, else
    CA_FEED_CONFIG. ("", "") when neither is set -- the gate stays open.
    utf-8-sig: Windows Notepad may save the file with a BOM."""
    url = os.environ.get("IMM_CA_FEED_URL", "").strip()
    token = os.environ.get("IMM_CA_FEED_TOKEN", "").strip()
    if url or token:
        return url, token
    try:
        with open(CA_FEED_CONFIG, encoding="utf-8-sig") as f:
            cfg = json.load(f) or {}
        return (str(cfg.get("url") or "").strip(),
                str(cfg.get("token") or "").strip())
    except (OSError, ValueError, AttributeError):
        return "", ""


def feed_configured() -> bool:
    """A URL or an API token is set."""
    url, token = feed_settings()
    return bool(url or token)


def _auth_headers(token: str) -> dict:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# the last set of prisms whose read failed server-side, so each distinct set
# is logged once (the refresher runs every CA_FAIR_REFRESH_SECS)
_prism_err: Optional[str] = None


def fetch_prisms_api(prism_ids: List[str], token: str,
                     insights: Dict[str, int],
                     timeout: float = HTTP_TIMEOUT) -> dict:
    """{"prisms": [...], "failed": [prism ids]} for `prism_ids` from the
    official Prisms API. One GET /v2/prisms?insight_id= per insight already
    known in `insights` (prism_id -> insight_id, updated in place), then
    GET /v2/prisms/<id> for any prism still missing. A 404 (unknown / not
    public / never published -- one answer by design) skips that prism.

    A SERVER-SIDE failure (5xx, timeout, dropped connection) skips only the
    prisms it hit (Jack 2026-10-16: "Ship A1 and A2 now"): a failed insight
    batch falls back to per-prism reads, and a prism whose own read fails is
    listed in "failed" so write_fair_file carries its last entry forward.
    Before this one 500 on one prism -- KXDELIVARRAY's unpublished array
    prism at 15:28:41Z on 10/15, five failed sweeps that day -- raised for
    the whole sweep, the caller kept the previous file, and every Carbon Arc
    series aged toward the gate's fail-open together. Any other HTTP error
    (auth, rate limit) still raises, and so does a sweep where every read
    failed, so the caller keeps the previous file as before."""
    global _prism_err
    base = f"{CA_API_HOST.rstrip('/')}/v2/prisms"
    headers = _auth_headers(token)
    want = set(prism_ids)
    got: Dict[str, dict] = {}
    failed: Dict[str, str] = {}

    def _get(url: str, params: Optional[dict] = None):
        """(response, None), or (None, why) on a server-side failure."""
        try:
            r = requests.get(url, params=params, headers=headers, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as e:
            return None, type(e).__name__
        if r.status_code >= 500:
            return None, f"HTTP {r.status_code}"
        return r, None

    by_insight: Dict[int, List[str]] = {}
    for pid in sorted(want):
        iid = insights.get(pid)
        if iid is not None:
            by_insight.setdefault(iid, []).append(pid)
    for iid in sorted(by_insight):
        r, _why = _get(base, {"insight_id": iid})
        if r is None:
            continue                  # its prisms fall back to per-prism reads
        r.raise_for_status()
        for p in (r.json() or {}).get("prisms") or []:
            if isinstance(p, dict) and p.get("prism_id") in want:
                got[p["prism_id"]] = p
    for pid in sorted(want - set(got)):
        r, why = _get(f"{base}/{pid}")
        if r is None:
            failed[pid] = why
            continue
        if r.status_code == 404:
            continue
        r.raise_for_status()
        p = r.json()
        if not isinstance(p, dict):
            continue
        p.setdefault("prism_id", pid)
        got[pid] = p
        if p.get("insight_id") is not None:
            try:
                insights[pid] = int(p["insight_id"])
            except (TypeError, ValueError):
                pass
    if failed and not got:
        raise RuntimeError(f"every Carbon Arc prism read failed "
                           f"({len(failed)}: {sorted(set(failed.values()))})")
    err = (", ".join(f"{k[:8]} {v}" for k, v in sorted(failed.items()))
           if failed else None)
    if err != _prism_err:
        if err:
            _log(f"! {len(failed)} prism read(s) failed ({err}); "
                 f"their series keep their last read")
        elif _prism_err:
            _log("prism reads back")
    _prism_err = err
    return {"prisms": [got[k] for k in sorted(got)], "failed": sorted(failed)}


def fetch_schedules(token: str, datasets: Optional[Dict[str, str]] = None,
                    timeout: float = HTTP_TIMEOUT) -> Dict[str, dict]:
    """{category: {dataset, next_run_start, next_run_end, last_update}} from
    Carbon Arc's data schedules (DATA SCHEDULES above). Raises on an HTTP
    error so the caller keeps the previous ones."""
    base = f"{CA_API_HOST.rstrip('/')}/v2/library/schedule"
    headers = _auth_headers(token)
    out: Dict[str, dict] = {}
    for cat, ds in sorted((CA_SCHEDULE_DATASETS if datasets is None
                           else datasets).items()):
        r = requests.get(f"{base}/{ds}", headers=headers, timeout=timeout)
        r.raise_for_status()
        rows = (r.json() or {}).get("schedules") or []
        s = rows[0] if rows and isinstance(rows[0], dict) else {}
        out[cat] = {"dataset": ds, "next_run_start": s.get("next_run_start"),
                    "next_run_end": s.get("next_run_end"),
                    "last_update": s.get("last_update")}
    return out


def _iso_ts(raw) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


# the last schedule-read failure, so each distinct one is logged once
_sched_err: Optional[str] = None


def refresh_schedules(prev: dict, token: str, now: datetime,
                      fetch: Callable[[str], Dict[str, dict]] = fetch_schedules
                      ) -> Tuple[Dict[str, dict], float]:
    """(schedules, read at): the previous file's, re-read every
    CA_SCHEDULE_REFRESH_SECS and within CA_SCHEDULE_RECHECK_SECS of a window
    closing. No token or no datasets -> nothing read; a failed read keeps
    the previous ones (logged once)."""
    global _sched_err
    old = prev.get("schedules") or {}
    at = float(prev.get("schedules_ts") or 0.0)
    if not token or not CA_SCHEDULE_DATASETS:
        return old, at
    nts = now.timestamp()
    due = nts - at >= CA_SCHEDULE_REFRESH_SECS or set(old) != set(CA_SCHEDULE_DATASETS)
    if not due and nts - at >= CA_SCHEDULE_RECHECK_SECS:
        due = any((_iso_ts(s.get("next_run_end")) or nts) < nts for s in old.values())
    if not due:
        return old, at
    try:
        new = fetch(token)
    except Exception as e:
        err = f"{type(e).__name__}: {str(e)[:120]}"
        if err != _sched_err:
            _log(f"! data schedule read failed ({err}); keeping {len(old)} schedule(s)")
        _sched_err = err
        return old, at
    if _sched_err is not None:
        _log("data schedule reads back")
    _sched_err = None
    return new, nts


def fetch_payload(url: str = "", token: str = "",
                  prism_ids: Optional[List[str]] = None,
                  insights: Optional[Dict[str, int]] = None,
                  timeout: float = HTTP_TIMEOUT) -> Optional[dict]:
    """The Prisms payload from the configured feed; None when no feed is
    configured. A URL is one GET of a {"prisms": [...]} payload; a token
    alone reads `prism_ids` from the official Prisms API. Raises on HTTP /
    parse errors (the caller logs and keeps the previous file)."""
    if not url and not token:
        url, token = feed_settings()
    if not url and not token:
        return None
    if not url:
        return fetch_prisms_api(list(prism_ids or []), token,
                                insights if insights is not None else {},
                                timeout=timeout)
    r = requests.get(url, headers=_auth_headers(token), timeout=timeout)
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict) or not isinstance(data.get("prisms"), list):
        raise ValueError("feed payload has no 'prisms' list")
    return data


def prism_ref(url: str) -> Optional[Tuple[str, str]]:
    """(prism_id, entity_name) from a Carbon Arc prisms settlement URL, or
    None when the URL is not one."""
    if "carbonarc" not in (url or "").lower():
        return None
    q = parse_qs(urlparse(url).query)
    pid = (q.get("prism") or [""])[0].strip()
    ent = (q.get("entity") or [""])[0].strip()
    if not pid or not ent:
        return None
    return pid, ent


# HAND-MAPPED SERIES (Jack 2026-10-16: "Map KXDPZFT, KXSBUXFT and KXWMTFT to
# their Carbon Arc foot-traffic entities"). Kalshi's settlement link for these
# is the generic https://www.carbonarc.co/welcome, so prism_ref finds no prism
# and the gate never read them (imm_model_coverage alerted FAIL-OPEN). Each
# brand sits on a foot-traffic prism the sweep already reads: Domino's Pizza
# on "QSR Foot Traffic" (with McDonald's), Starbucks on "Coffee Foot Traffic"
# (with Dutch Bros), Walmart on "Wholesale Foot Traffic" (with Costco,
# Target). The same evening (Jack: "Map KXAFRMCC, KXAFTERPAYCC and KXKLARCC
# to the Carbon Arc 'Buy now, pay later (BNPL)' prism the same way"): the
# BNPL card-spend series link to the generic carbonarc.ai/prisms page, and
# Affirm, Afterpay and Klarna are the whole "Buy now, pay later (BNPL)" prism
# (card-spend insight 626 -- new to the sweep, read once mapped).
# write_fair_file adds these only where the catalog map has no entry, so a
# fixed settlement link wins. IMM_CA_SERIES_MAP_EXTRA:
# "SERIES=prism_id:Entity Name;...".
_DEFAULT_CA_SERIES_MAP_EXTRA = (
    "KXDPZFT=adc0fbe1-019a-4aad-9ca6-7a6bdce40c0c:Domino's Pizza;"
    "KXSBUXFT=ec1ac3ec-b66e-48f7-9a2e-0a4da319a124:Starbucks;"
    "KXWMTFT=718a9642-34a5-49bd-9f60-3d5a4bceaa7a:Walmart;"
    "KXAFRMCC=b528a1d1-ebf5-4a46-bc1c-eaec177a21e9:Affirm;"
    "KXAFTERPAYCC=b528a1d1-ebf5-4a46-bc1c-eaec177a21e9:Afterpay;"
    "KXKLARCC=b528a1d1-ebf5-4a46-bc1c-eaec177a21e9:Klarna")
CA_SERIES_MAP_EXTRA: Dict[str, dict] = {}
for _part in os.environ.get("IMM_CA_SERIES_MAP_EXTRA",
                            _DEFAULT_CA_SERIES_MAP_EXTRA).split(";"):
    if "=" not in _part:
        continue
    _s, _rest = _part.split("=", 1)
    if ":" not in _rest:
        continue
    _pid, _ent = _rest.split(":", 1)
    if _s.strip() and _pid.strip() and _ent.strip():
        CA_SERIES_MAP_EXTRA[_s.strip()] = {"prism": _pid.strip(), "entity": _ent.strip()}


def series_map_from_catalog(series_list: List[dict]) -> Dict[str, dict]:
    """series ticker -> {"prism": id, "entity": name} for every series whose
    settlement source is a Carbon Arc prisms page."""
    out: Dict[str, dict] = {}
    for s in series_list or []:
        if not isinstance(s, dict):
            continue
        for src in s.get("settlement_sources") or []:
            if not isinstance(src, dict):
                continue
            ref = prism_ref(str(src.get("url") or ""))
            if ref:
                out[str(s.get("ticker") or "")] = {"prism": ref[0],
                                                   "entity": ref[1]}
                break
    out.pop("", None)
    return out


def fetch_series_map(timeout: float = HTTP_TIMEOUT,
                     get_json: Optional[Callable[[str, dict], dict]] = None
                     ) -> Dict[str, dict]:
    """The Carbon Arc series map from Kalshi's series catalog (one call,
    ~14k series): signed through `get_json` when given, else -- or when that
    read fails -- the public endpoint. Raises on failure."""
    js = _signed_read(get_json, "/series", {})
    if js is None:
        r = requests.get(KALSHI_SERIES_URL, timeout=timeout)
        r.raise_for_status()
        js = r.json() or {}
    return series_map_from_catalog(js.get("series") or [])


def _month_key(date_iso: str) -> str:
    return str(date_iso)[:7]


def _category_key(category) -> str:
    return str(category or "").strip().lower()


def early_sigma_mult(category, days: int) -> float:
    """max(1, A / sqrt(days observed)) for the read's category (see
    CA_EARLY_SIGMA_A); 1 when the knob is off."""
    if not CA_EARLY_SIGMA_ENABLE or days <= 0:
        return 1.0
    a = CA_EARLY_SIGMA_A.get(_category_key(category), CA_EARLY_SIGMA_A_DEFAULT)
    return max(1.0, a / math.sqrt(days))


def month_spread(hist: List[dict]) -> Optional[float]:
    """Population stdev of month-over-month changes of the COMPLETE months
    in hist_yoy (the last entry is the month in progress -- a partial-month
    ratio, not comparable -- and is dropped). None with <3 changes."""
    vals = []
    for h in (hist or [])[:-1]:
        try:
            v = h.get("value")
            if v is not None:
                vals.append(float(v))
        except (AttributeError, TypeError, ValueError):
            continue
    ch = [b - a for a, b in zip(vals, vals[1:])]
    if len(ch) < 3:
        return None
    return statistics.pstdev(ch)


def _refresh_day(prism: dict, tz) -> Optional[str]:
    """'YYYY-MM-DD' in `tz` of the prism's last_refreshed_at, or None."""
    raw = str((prism or {}).get("last_refreshed_at") or "").strip()
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(tz).date().isoformat()


def entity_entry(prism: dict, entity: dict,
                 now: datetime) -> Optional[dict]:
    """The N(mu, sigma) entry for one entity's month in progress, or None
    when the read is too thin or too old to say anything."""
    mtd = [m for m in (entity.get("mtd_yoy") or [])
           if isinstance(m, dict) and m.get("value") is not None
           and m.get("date")]
    if not mtd:
        return None
    mtd.sort(key=lambda m: str(m["date"]))
    open_day = None
    if CA_DROP_OPEN_DAY:
        tz = pytz.timezone(CA_DAY_TZ)
        aware = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
        today = aware.astimezone(tz).date().isoformat()
        # the day in progress when the prism was last refreshed (see
        # CA_DROP_OPEN_DAY): a stamp older than the last point is no stamp
        refreshed = _refresh_day(prism, tz)
        if refreshed is not None and refreshed >= str(mtd[-1]["date"])[:10]:
            today = min(today, refreshed)
        if str(mtd[-1]["date"])[:10] >= today:
            open_day = str(mtd[-1]["date"])[:10]
            mtd = [m for m in mtd if str(m["date"])[:10] < today]
            if not mtd:
                return None
    last = mtd[-1]
    try:
        d_last = datetime.strptime(str(last["date"])[:10], "%Y-%m-%d")
        mu0 = float(last["value"])
    except (TypeError, ValueError):
        return None
    if not math.isfinite(mu0) or mu0 <= 0:
        return None
    # the observed stretch ends at the last MTD point (the prism header's
    # data_through says the same thing; the series is what we price off)
    d_obs = d_last
    now_naive = now.astimezone(timezone.utc).replace(tzinfo=None)
    age_days = (now_naive - d_obs).total_seconds() / 86400.0
    if age_days > CA_MAX_DATA_AGE_DAYS:
        return None
    n_days = calendar.monthrange(d_obs.year, d_obs.month)[1]
    w = d_obs.day / float(n_days)
    if w < CA_MIN_OBS_FRAC:
        return None
    category = (prism or {}).get("category")
    if d_obs.day < CA_MIN_OBS_DAYS.get(_category_key(category), 1):
        return None
    sig_m = month_spread(entity.get("hist_yoy") or [])
    if sig_m is None:
        sig_m = CA_SIGMA_M_DEFAULT_REL * mu0
    floor = max(CA_SIGMA_FLOOR_PTS, CA_SIGMA_FLOOR_REL * mu0)
    early = early_sigma_mult(category, d_obs.day)
    sigma = (CA_SIGMA_MULT * math.sqrt(((1.0 - w) * sig_m) ** 2 + floor ** 2)
             * early)
    out = {
        "month": d_obs.strftime("%Y-%m"),
        "mu": round(mu0 + CA_DRIFT_PTS, 4),
        "mtd": round(mu0, 4),
        "sigma": round(sigma, 4),
        "early_mult": round(early, 4),
        "w": round(w, 4),
        "sigma_m": round(sig_m, 4),
        "data_through": d_obs.strftime("%Y-%m-%d"),
        "refreshed_at": str(prism.get("last_refreshed_at") or ""),
        "category": str(prism.get("category") or ""),
    }
    if open_day is not None:
        out["open_day_dropped"] = open_day           # the in-progress point left out
    return out


def holiday_entry(series: str, entry: dict) -> dict:
    """`entry` with its mu scaled by the series' holiday factor for the
    entry's month (CA_HOLIDAY_FACTORS) and sigma widened by
    CA_HOLIDAY_SIGMA_SHARE of the shift, in quadrature; the entry unchanged
    when no factor applies (off, another series or month, or a read past day
    CA_HOLIDAY_THROUGH_DAY). "mtd" stays the raw read."""
    if not CA_HOLIDAY_ENABLE:
        return entry
    f = CA_HOLIDAY_FACTORS.get(str(entry.get("month") or ""), {}).get(series)
    thru = str(entry.get("data_through") or "")
    if not f or f == 1.0 or len(thru) < 10 or int(thru[8:10]) > CA_HOLIDAY_THROUGH_DAY:
        return entry
    mu = float(entry["mu"]) * f
    shift = abs(mu - float(entry["mu"]))
    sigma = math.sqrt(float(entry["sigma"]) ** 2 + (CA_HOLIDAY_SIGMA_SHARE * shift) ** 2)
    return dict(entry, mu=round(mu, 4), sigma=round(sigma, 4), holiday_factor=f)


def calendar_entry(series: str, entry: dict) -> dict:
    """`entry` with its mu scaled by the series' calendar factor for the
    entry's month and data_through day (calendar_table) and sigma widened by
    CA_CALENDAR_SIGMA_SHARE of the shift, in quadrature; the entry unchanged
    when no factor applies (off, no file, another series, month or day)."""
    if not CA_CALENDAR_ENABLE:
        return entry
    thru = str(entry.get("data_through") or "")
    if len(thru) < 10:
        return entry
    days = calendar_table().get(str(entry.get("month") or ""), {}).get(series) or {}
    try:
        f = float(days.get(str(int(thru[8:10]))) or 0.0)
    except (TypeError, ValueError):
        return entry
    if f <= 0 or f == 1.0:
        return entry
    mu = float(entry["mu"]) * f
    shift = abs(mu - float(entry["mu"]))
    sigma = math.sqrt(float(entry["sigma"]) ** 2 + (CA_CALENDAR_SIGMA_SHARE * shift) ** 2)
    return dict(entry, mu=round(mu, 4), sigma=round(sigma, 4), calendar_factor=round(f, 5))


def build_entries(payload: dict, series_map: Dict[str, dict],
                  now: datetime) -> Tuple[Dict[str, dict], List[str]]:
    """(series -> entry, series with no usable read). Entity names match
    case-insensitively (Kalshi's KXSTREAMINGADS says "Film & TV Streaming",
    the feed "Film & Tv Streaming")."""
    by_pid = {}
    for p in (payload or {}).get("prisms") or []:
        if isinstance(p, dict) and p.get("prism_id"):
            by_pid[str(p["prism_id"])] = p
    entries: Dict[str, dict] = {}
    missing: List[str] = []
    for series, ref in sorted(series_map.items()):
        p = by_pid.get(ref.get("prism", ""))
        ent = None
        if p is not None:
            want = str(ref.get("entity", "")).strip().lower()
            for e in p.get("entities") or []:
                if isinstance(e, dict) and \
                        str(e.get("entity_name", "")).strip().lower() == want:
                    ent = e
                    break
        entry = entity_entry(p, ent, now) if ent is not None else None
        if entry is None:
            missing.append(series)
            continue
        entries[series] = calendar_entry(series, holiday_entry(series, entry))
    return entries, missing


# SHADOW ARRAY FAIRS (Jack 2026-10-16: "build B2, C and D in shadow mode for
# the November array listings"). The nine Carbon Arc sector arrays settle on
# their own prisms (KXSODAARRAY -> "Soda Brands"), which 404 for our token.
# Each array's brands sit together on ONE brand prism the bot already reads
# -- Soda Brands = Coca-Cola, Pepsi, Dr. Pepper, Sprite, Mountain Dew on the
# KXCOCACOLAPOS prism, whose category shares sum to 100 -- so the array's
# year-over-year is rebuilt from them three ways, all logged:
#   ly_share      sum(h_i * r_i) / sum(h_i): r_i the brand's month-to-date
#                 year-over-year, h_i its share of the category in the same
#                 month a year earlier (hist_share) -- exactly this year's
#                 total over last year's IF the array is the category total;
#   mtd_harmonic  sum(s_i) / sum(s_i / r_i) on this month's shares
#                 (mtd_share): the same identity from this year's side;
#   mean          the plain average, in case Carbon Arc equal-weights.
# mu is ly_share (mtd_harmonic without last year's shares); sigma is the
# share-weighted brand sigma, i.e. perfectly correlated brands -- the wide
# end. The October prints (point-of-sale arrays 11/2-3, card 11/5, apps
# 11/7-8) decide which variant, if any, is the array. SHADOW ONLY: written
# under the fair file's "array_shadow" key, never "entries", so the live
# gate cannot read it; the bot only logs from it (incentive_mm CA_SHADOW).
CA_ARRAY_SHADOW = os.environ.get("IMM_CA_ARRAY_SHADOW", "1") == "1"
_DEFAULT_CA_ARRAY_BRANDS = ("KXSODAARRAY=KXCOCACOLAPOS;KXENERGYARRAY=KXCELSIUSPOS;"
                            "KXNICOTINEARRAY=KXZYNPOS;KXAIAPPARRAY=KXGPTAPP;"
                            "KXDELIVARRAY=KXDASHAPP;KXRIDEARRAY=KXUBERAPP;"
                            "KXSTREAMARRAY=KXNFLXAPP;KXFASTARRAY=KXMCDCC;"
                            "KXBIGBOXARRAY=KXWMTCC")
# array series -> one brand series on the array's brand prism
CA_ARRAY_BRANDS: Dict[str, str] = {}
for _part in os.environ.get("IMM_CA_ARRAY_BRANDS", _DEFAULT_CA_ARRAY_BRANDS).split(";"):
    if "=" in _part:
        _a, _b = (x.strip() for x in _part.split("=", 1))
        if _a and _b:
            CA_ARRAY_BRANDS[_a] = _b
# the readable brands must cover this much of last year's category
CA_ARRAY_MIN_COVERAGE = _env_float("IMM_CA_ARRAY_MIN_COVERAGE", 0.9)
CA_ARRAY_VINTAGE_FILE = os.environ.get(
    "IMM_CA_ARRAY_VINTAGE_FILE",
    os.path.join(STATUS_DIR, "carbon_arc_array_shadow.jsonl"))


def _point_value(points, key: str, want: Optional[str] = None) -> Optional[float]:
    """The value of the point whose `key` equals `want` (the LAST point when
    `want` is None) in a [{key: ..., "value": ...}] series, or None."""
    rows = [x for x in (points or []) if isinstance(x, dict) and "value" in x]
    if want is not None:
        rows = [x for x in rows if str(x.get(key)) == want]
    if not rows:
        return None
    try:
        v = float(rows[-1]["value"])
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def array_entry(prism: Optional[dict], now: datetime) -> Optional[dict]:
    """Composite shadow read of a sector array from its brand prism (see
    CA_ARRAY_SHADOW), or None when a brand has no read, the brands disagree
    on the month, or no variant can be built."""
    if not isinstance(prism, dict):
        return None
    parts = []
    for ent in prism.get("entities") or []:
        if not isinstance(ent, dict):
            continue
        e = entity_entry(prism, ent, now)
        if e is None:
            return None              # a missing brand would bias the composite
        y, m = int(e["month"][:4]), int(e["month"][5:7])
        h = _point_value(ent.get("hist_share"), "month", f"{y - 1:04d}-{m:02d}")
        s = _point_value(ent.get("mtd_share"), "date")
        parts.append((str(ent.get("entity_name") or ""), e, h, s))
    if not parts or len({e["month"] for _n, e, _h, _s in parts}) != 1:
        return None
    variants: Dict[str, float] = {
        "mean": sum(e["mu"] for _n, e, _h, _s in parts) / len(parts)}
    hs = [h for _n, _e, h, _s in parts]
    coverage = (sum(hs) / 100.0) if all(h is not None for h in hs) else 0.0
    if coverage >= CA_ARRAY_MIN_COVERAGE and sum(hs) > 0:
        variants["ly_share"] = sum(h * e["mu"] for _n, e, h, _s in parts) / sum(hs)
    ss = [s for _n, _e, _h, s in parts]
    if all(s is not None and s > 0 for s in ss) and \
            all(e["mu"] > 0 for _n, e, _h, _s in parts):
        variants["mtd_harmonic"] = sum(ss) / sum(
            s / e["mu"] for (_n, e, _h, _s), s in zip(parts, ss))
    mu = variants.get("ly_share", variants.get("mtd_harmonic"))
    if mu is None:
        return None
    ws = hs if "ly_share" in variants else ss
    sigma = sum(w * e["sigma"] for (_n, e, _h, _s), w in zip(parts, ws)) / sum(ws)
    first = parts[0][1]
    return {"category": first.get("category"), "month": first["month"],
            "data_through": min(e["data_through"] for _n, e, _h, _s in parts),
            "w": first.get("w"), "mu": round(mu, 4), "mtd": round(mu, 4),
            "sigma": round(sigma, 4),
            "variants": {k: round(v, 4) for k, v in variants.items()},
            "weights": {n: h for n, _e, h, _s in parts},
            "brands": {n: [e["mu"], e["sigma"]] for n, e, _h, _s in parts},
            "coverage": round(coverage, 4), "shadow": True}


def build_array_shadow(payload: dict, series_map: Dict[str, dict],
                       now: datetime) -> Dict[str, dict]:
    """array series -> its shadow entry, from the brand prisms in `payload`."""
    if not CA_ARRAY_SHADOW:
        return {}
    by_pid = {str(p["prism_id"]): p for p in (payload or {}).get("prisms") or []
              if isinstance(p, dict) and p.get("prism_id")}
    out: Dict[str, dict] = {}
    for arr, brand in sorted(CA_ARRAY_BRANDS.items()):
        pid = (series_map.get(brand) or {}).get("prism", "")
        e = array_entry(by_pid.get(pid), now)
        if e is not None:
            e["source_prism"] = pid
            out[arr] = e
    return out


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json_atomic(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=True)
    replace_retry(tmp, path)


def _et_day(now: datetime) -> str:
    return now.astimezone(_ET).date().isoformat()


def _save_state(path: str, st: dict) -> None:
    """A state file that cannot be written costs a repeated line, never the
    sweep."""
    try:
        _write_json_atomic(path, st)
    except OSError:
        pass


def auth_status(e: BaseException) -> Optional[int]:
    """401 / 403 when `e` is the feed refusing our credentials, else None."""
    code = getattr(getattr(e, "response", None), "status_code", None)
    return code if isinstance(e, requests.HTTPError) and code in (401, 403) else None


def feed_stamp() -> str:
    """Changes when the feed settings may have: which source is set and the
    config file's mtime. Nothing derived from the token itself."""
    env = bool(os.environ.get("IMM_CA_FEED_URL", "").strip()
               or os.environ.get("IMM_CA_FEED_TOKEN", "").strip())
    try:
        mtime = os.path.getmtime(CA_FEED_CONFIG)
    except OSError:
        mtime = 0.0
    return f"{'env' if env else 'file'}:{mtime:.0f}"


def _refused_note(st: dict, now: datetime, path: str, prev: dict,
                  first: bool) -> dict:
    """Log the refusal line when this ET day has none yet (the first refusal
    as an error), and stamp the day into `st`."""
    day = _et_day(now)
    if not first and st.get("logged") == day:
        return st
    kept = (f"{os.path.basename(path)} stays as written at "
            f"{prev.get('generated_at') or 'its last good sweep'}")
    retry = f"a probe every {CA_AUTH_RETRY_SECS / 60:g} min"
    if first:
        _log(f"! Carbon Arc refused the feed (HTTP {st.get('status')}): no reads "
             f"but {retry} or on a feed settings change, no writes; {kept} "
             f"(logged once a day while refused; {CA_FORCE_ENV}=1 reads every sweep)")
    else:
        _log(f"Carbon Arc feed still refused (HTTP {st.get('status')} since "
             f"{str(st.get('since') or '?')[:16]}Z): {retry}, no writes; {kept} "
             f"({CA_FORCE_ENV}=1 reads every sweep)")
    st["logged"] = day
    return st


def _auth_probe_due(st: dict, now: datetime) -> bool:
    return (now.timestamp() - float(st.get("last_try") or 0.0) >= CA_AUTH_RETRY_SECS
            or st.get("stamp") != feed_stamp())


def _family_idle(admitted: Optional[Callable[[str], bool]],
                 series: List[str]) -> bool:
    """True when `admitted` (the bot's family test) passes no series of the
    map. No test, no map, or a test that raises: never idle."""
    if admitted is None or not series:
        return False
    try:
        return not any(admitted(s) for s in series)
    except Exception:
        return False


def _append_vintages(old: Dict[str, dict], new: Dict[str, dict],
                     fetched_at: str, path: str) -> int:
    """One line per series whose read moved (new data_through or value)."""
    lines = []
    for s, e in sorted(new.items()):
        o = old.get(s) or {}
        if (o.get("data_through"), o.get("mtd")) == \
                (e.get("data_through"), e.get("mtd")):
            continue
        lines.append(json.dumps({"fetched_at": fetched_at, "series": s, **e},
                                sort_keys=True))
    if lines:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            for ln in lines:
                f.write(ln + "\n")
    return len(lines)


def write_fair_file(path: str, payload: Optional[dict] = None,
                    now: Optional[datetime] = None,
                    series_map: Optional[Dict[str, dict]] = None,
                    vintage_path: Optional[str] = None,
                    get_json: Optional[Callable[[str, dict], dict]] = None,
                    admitted: Optional[Callable[[str], bool]] = None
                    ) -> Tuple[int, int]:
    """Fetch (unless `payload` is given), build and atomically write the
    fair file. Returns (series with an entry, mapped series without one);
    (0, 0) and no write when no feed is configured, while Carbon Arc refuses
    the feed (A REFUSED FEED IS REMEMBERED), or when `admitted` (the bot's
    family test) passes no mapped series. The series map is reused from the
    previous file for SERIES_MAP_TTL_SECS; a failed catalog read keeps the
    old map. `get_json` is incentive_mm's signed Kalshi reader
    (fetch_series_map)."""
    now = now or datetime.now(timezone.utc)
    if payload is None and not feed_configured():
        return 0, 0
    prev = _read_json(path)
    force = os.environ.get(CA_FORCE_ENV, "").strip() == "1"
    if not force:
        fam = dict(series_map) if series_map is not None else {
            **CA_SERIES_MAP_EXTRA, **(prev.get("series_map") or {})}
        if _family_idle(admitted, sorted(fam)):
            st = _read_json(CA_IDLE_STATE_FILE)
            if st.get("logged") != _et_day(now):
                _log(f"idle: the quote loop admits none of the {len(fam)} Carbon "
                     f"Arc series, so Carbon Arc is not read and "
                     f"{os.path.basename(path)} stays as it is (logged once a "
                     f"day; {CA_FORCE_ENV}=1 refreshes)")
                _save_state(CA_IDLE_STATE_FILE, {"logged": _et_day(now),
                                                 "at": now.isoformat()})
            return 0, 0
    # a refusal remembered: no read at all until a probe is due
    refused = {} if (payload is not None or force) else _read_json(CA_AUTH_STATE_FILE)
    if not refused.get("status"):
        refused = {}
    if refused and not _auth_probe_due(refused, now):
        if refused.get("logged") != _et_day(now):
            _save_state(CA_AUTH_STATE_FILE,
                        _refused_note(dict(refused), now, path, prev, first=False))
        return 0, 0
    smap = series_map
    if smap is None:
        smap = prev.get("series_map") or {}
        age = time.time() - float(prev.get("series_map_ts") or 0)
        # a probe of a refused feed reads Carbon Arc alone, not the catalog
        if not smap or (age > SERIES_MAP_TTL_SECS and not refused):
            try:
                smap = fetch_series_map(get_json=get_json)
                prev["series_map_ts"] = time.time()
            except Exception as e:   # keep the old map
                _log(f"! series catalog read failed ({e}); "
                     f"keeping {len(smap)} mapped series")
        # hand-mapped series fill only what the catalog left out
        smap = dict(smap)
        for s, ref in CA_SERIES_MAP_EXTRA.items():
            smap.setdefault(s, dict(ref))
    insights: Dict[str, int] = {}
    for k, v in (prev.get("prism_insights") or {}).items():
        try:
            insights[str(k)] = int(v)
        except (TypeError, ValueError):
            continue
    # the panels' update schedules ride along on the live (token) path only:
    # a payload handed in (offline / tests) keeps the previous file's
    schedules = prev.get("schedules") or {}
    schedules_ts = float(prev.get("schedules_ts") or 0.0)
    if payload is None:
        try:
            payload = fetch_payload(
                prism_ids=sorted({r.get("prism", "") for r in smap.values()
                                  if r.get("prism")}),
                insights=insights)
        except Exception as e:
            code = auth_status(e)
            if force:
                raise
            if code is None:
                if refused:       # a probe that failed another way: the next on the clock
                    _save_state(CA_AUTH_STATE_FILE, {**refused, "last_try": now.timestamp(),
                                                     "stamp": feed_stamp()})
                raise
            st = dict(refused) or {"since": now.isoformat()}
            st.update(status=code, last_try=now.timestamp(), stamp=feed_stamp())
            _save_state(CA_AUTH_STATE_FILE,
                        _refused_note(st, now, path, prev, first=not refused))
            return 0, 0
        if payload is None:
            return 0, 0
        if refused:
            _log(f"Carbon Arc feed accepted again (refused HTTP "
                 f"{refused.get('status')} since {str(refused.get('since') or '?')[:16]}Z)")
            _save_state(CA_AUTH_STATE_FILE, {"cleared": now.isoformat()})
        schedules, schedules_ts = refresh_schedules(prev, feed_settings()[1], now)
    entries, missing = build_entries(payload, smap, now)
    fetched_at = now.isoformat()
    for e in entries.values():
        e["fetched_at"] = fetched_at
    # A prism whose read failed server-side this sweep (fetch_prisms_api's
    # "failed") keeps its series' LAST entry, fetched_at and all, so each
    # ages out on the gate's own TTL instead of vanishing from the file.
    failed = set((payload or {}).get("failed") or [])
    if failed:
        old_entries = prev.get("entries") or {}
        carried = [s for s in missing
                   if (smap.get(s) or {}).get("prism") in failed and s in old_entries]
        for s in carried:
            entries[s] = old_entries[s]
        missing = [s for s in missing if s not in set(carried)]
    _append_vintages(prev.get("entries") or {}, entries, fetched_at,
                     vintage_path or CA_VINTAGE_FILE)
    # the SHADOW array fairs (CA_ARRAY_SHADOW): own key, own vintage file, and
    # the same carry-forward when the brand prism's read failed
    array_shadow = build_array_shadow(payload, smap, now)
    for e in array_shadow.values():
        e["fetched_at"] = fetched_at
    old_shadow = prev.get("array_shadow") or {}
    for arr, brand in CA_ARRAY_BRANDS.items():
        if arr not in array_shadow and arr in old_shadow and \
                (smap.get(brand) or {}).get("prism") in failed:
            array_shadow[arr] = old_shadow[arr]
    if array_shadow:
        _append_vintages(old_shadow, array_shadow, fetched_at,
                         CA_ARRAY_VINTAGE_FILE if vintage_path is None
                         else vintage_path + ".array")
    _write_json_atomic(path, {
        "generated_at": fetched_at,
        "entries": entries,
        "array_shadow": array_shadow,
        "missing": missing,
        "series_map": smap,
        "series_map_ts": float(prev.get("series_map_ts") or time.time()),
        "prism_insights": insights,
        "schedules": schedules,
        "schedules_ts": schedules_ts,
        "model": {"sigma_mult": CA_SIGMA_MULT,
                  "sigma_floor_pts": CA_SIGMA_FLOOR_PTS,
                  "sigma_floor_rel": CA_SIGMA_FLOOR_REL,
                  "drift_pts": CA_DRIFT_PTS,
                  "min_obs_frac": CA_MIN_OBS_FRAC,
                  "min_obs_days": CA_MIN_OBS_DAYS,
                  "early_sigma_a": (CA_EARLY_SIGMA_A if CA_EARLY_SIGMA_ENABLE
                                    else {})},
    })
    return len(entries), len(missing)


def p_above(strike: float, mu: float, sigma: float) -> float:
    """P(first print > strike) under N(mu, sigma)."""
    if sigma <= 0:
        return 1.0 if mu > strike else 0.0
    return 0.5 * math.erfc((strike - mu) / (sigma * math.sqrt(2.0)))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(STATUS_DIR,
                                                  "carbon_arc_fair.json"))
    ap.add_argument("--payload", help="read the Prisms payload from this "
                    "file instead of the feed (offline test)")
    args = ap.parse_args(argv)
    payload = None
    if args.payload:
        with open(args.payload, encoding="utf-8") as f:
            payload = json.load(f)
    ok, miss = write_fair_file(args.out, payload=payload)
    if ok == 0 and miss == 0 and payload is None and \
            _read_json(CA_AUTH_STATE_FILE).get("status"):
        _log(f"nothing written: the feed is refused (state in {CA_AUTH_STATE_FILE}; "
             f"{CA_FORCE_ENV}=1 reads it anyway)")
        return 1
    if ok == 0 and miss == 0 and payload is None:
        _log(f"no feed configured (token or url in {CA_FEED_CONFIG}, or "
             f"IMM_CA_FEED_TOKEN / IMM_CA_FEED_URL); nothing written")
        return 1
    _log(f"{ok} series with a fair entry, {miss} mapped without one "
         f"-> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
