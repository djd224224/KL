#!/usr/bin/env python3
r"""
imm_quote_gaps.py — the combined morning "IMM quotes and overrides" email
(Jack 2026-08-15: one tight IMM email instead of two). Two parts:
  OVERRIDES — the 6:45 maintainer's run summary (imm_earnings_overrides.py
  writes overrides_last_runs.json every run and only emails on its own when
  action is needed): tallies, any open action items with paste-ready --set
  commands, and what was auto-handled since yesterday morning.
  QUOTE GAPS — which live-incentive markets the bot is NOT quoting, ranked
  by ROI with a plain-English line on what each event is.

Where the numbers come from: the bot's OWN machinery, imported from
incentive_mm.py — fetch_programs() for the full paying universe, _allowed()/
_blocked() for allowlist policy, _screen() for the hard screens, and
_estimate_candidate_yield() (amended-rules estimator: reference-band pro-rata,
0.5^ticks-below-ref, exclusion coverage) run against each unquoted market's
live book with the bot's standard ladder overlaid. Config parity: the live
launcher's $ProbeEnv block (run_incentive_mm.ps1) is parsed and applied to the
environment BEFORE incentive_mm is imported, so blocklist/ladder/caps here are
exactly what the running bot sees. "Currently quoted" = selected_tickers from
the bot's persisted state (imm_state.json, rewritten every cycle).

STRICTLY READ-ONLY against the live system: the offline bot instance here
never runs a cycle, never places/cancels orders, and never calls
_save_persist(), so imm_state.json is only ever read.

Reason labels (why a paying market isn't quoted):
  blocklisted / frozen        deliberate config (launcher IMM_BLOCKLIST,
                              FREEZE_SERIES) — positions ride, zero orders
  far CPI: no fair (<why>)    a far CPI market (KXCPI / KXECONSTATCPI, release
                              90+ days out) the bot's far path takes, with no
                              fresh fair in cpi_far_fair.json -- its why_none
                              or its age. Inside the release stand-aside (8 h
                              before to 6 h after a CPI release) such a market
                              is dropped like one past its cutoff, counted in
                              ctx far_cpi_paused (review R-261209-05).
                              "far PCE: no fair (<why>)" is KXPCEHEADYOY's
  not in allowlist            series outside ALLOW_* policy and off the
                              open-scan exclusion list
  excluded family (open-scan) outside the allowlist AND on the open-scan
                              tier's structural exclusion list (live feeds,
                              sports, weather, other bots' books, the 9/02
                              rejects such as DDR5) -- with the tier on or
                              off (12/03, outside_reason)
  open-scan: <verdict>        in the open-scan tier's universe (2026-09-05):
                              the tier's cached screen verdict for it —
                              undated / shape / category:<c> / live_source /
                              history_range|jump|thin|volume / evicted /
                              series_struck / tier halted today / screens
                              pending / eligible (slots, ROI or the live
                              screens decided). Cached verdicts only — this
                              script never fetches series or candles.
  no-new gate                 series in run-off (NO_NEW_SERIES), fresh
                              markets barred
  yielded to manual           manual standoff / manual footprint in the event
  screened: <reason>          _screen() verdict (wide, extreme_mid, one_sided,
                              no_volume, ...)
  under payout floor          est total accrual (with accrued + 1h-peak
                              credit) can't reach the series' min-payout
                              floor (global $1.30 since 2026-10-11; per-series overrides
                              apply, never below the exchange's $1.00)
  zero est yield              estimator sees no earnable share
  capacity (cap/budget)       eligible, positive — lost to the event cap /
                              collateral budget / candidate-cap truncation
  not read (budget)           eligible, but no book read reached it this run

Books are read in batches of 100 (GET /markets/orderbooks, IMM_GAPS_MAX_BOOK_CALLS
calls, review R-261124-22), so every unquoted market with details is estimated,
blocked and screened ones included. IMM_GAPS_BATCH_BOOKS=0, or a failed batch
call, falls back to the bounded single reads: IMM_GAPS_MAX_BOOKS orderbook reads,
IMM_GAPS_MAX_PER_EV per event, biggest pools first. Events not reached are shown
with their pool only and flagged unestimated — never silently dropped.

Scheduled daily 7:20 AM ET ("KL imm quote-gaps"), after the 6:45 overrides/
auto-enroll task and the 7:10 digest. Idempotent via a sent-marker; --test
sends immediately without the marker; --dry builds and prints only.

Credentials: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD from the environment,
falling back to HKCU\Environment (Task Scheduler's stripped env).
"""

import argparse
import contextlib
import glob
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

REPO = os.path.dirname(os.path.abspath(__file__))
LAUNCHER_PATH = os.path.join(REPO, "run_incentive_mm.ps1")


def _env_from_registry(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except (OSError, ImportError):     # ImportError: non-Windows (tests)
        return ""


def _apply_launcher_env() -> dict:
    """Mirror the live bot's config: the env run_incentive_mm.ps1 hands the
    bot, read by imm_launcher_env (its $ProbeEnv, the cmd line's IMM_POLL_SECS
    and, since 2026-11-30, env_overrides.txt's size overrides; a name the
    launcher unsets is removed). Must run BEFORE incentive_mm is imported --
    its config is read at import."""
    import imm_launcher_env
    return imm_launcher_env.apply_launcher_env(launcher_path=LAUNCHER_PATH)


_LAUNCHER_ENV = _apply_launcher_env()

for _v in ("ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD"):
    if not os.environ.get(_v):
        _val = _env_from_registry(_v)
        if _val:
            os.environ[_v] = _val

# Import AFTER the env fixups so module-level config/creds pick them up.
import incentive_mm as imm            # noqa: E402
from incentive_mm import log          # noqa: E402

if _LAUNCHER_ENV:
    log(f"[GAPS] mirrored {len(_LAUNCHER_ENV)} launcher env vars "
        f"({', '.join(sorted(_LAUNCHER_ENV))})")
else:
    log("[GAPS] WARNING: no $ProbeEnv vars parsed from the launcher — "
        "running on incentive_mm DEFAULTS (blocklist/caps may differ from live)")
try:                                # the mirror against the running bot's own record
    import imm_launcher_env as _le
    _meta, _rec = _le.bot_record()
    log(f"[GAPS] the mirrored env {_le.drift_text(_meta, _le.drift(_rec, names=_LAUNCHER_ENV))}")
except Exception as _e:  # noqa: BLE001 -- a log line never stops the import
    log(f"[GAPS] the mirrored env could not be checked against the bot ({type(_e).__name__})")

STATE_PATH = os.path.join(imm.STATUS_DIR, "imm_state.json")
STATUS_PATH = os.path.join(imm.STATUS_DIR, "status_incentive_mm.json")

MAX_BOOKS = int(os.environ.get("IMM_GAPS_MAX_BOOKS", "250"))
MAX_PER_EVENT = int(os.environ.get("IMM_GAPS_MAX_PER_EV", "12"))
TOP_EVENTS = int(os.environ.get("IMM_GAPS_TOP", "12"))
MIN_SHOW_DOLLARS = float(os.environ.get("IMM_GAPS_MIN_EST", "1.00"))
# Detail reads are cheap (50/call); estimate-worthy disallowed tail is bounded.
MAX_DETAIL_MARKETS = int(os.environ.get("IMM_GAPS_MAX_DETAILS", "900"))
# BATCH BOOK READS (review R-261124-22, Jack 2026-11-25: "Yes, all four"): GET
# /markets/orderbooks returns up to 100 books a call, each in the single read's
# shape ({"orderbook_fp": ...}), so the scan reads EVERY unquoted market's book
# -- blocklisted and screened ones too, which the 210-read budget never reached
# (the blocked families' 40-read reserve never fired: they got no details once
# allowed rows filled the 900-detail cap) -- and each blocked family gets a
# modelled price. About 45 calls an hour for ~4,300 books. Screened events are
# read last. A failed batch call falls back to the bounded single reads below;
# IMM_GAPS_BATCH_BOOKS=0 is the old bounded path exactly.
BATCH_BOOKS = os.environ.get("IMM_GAPS_BATCH_BOOKS", "1") != "0"
BATCH_SIZE = 100
MAX_BOOK_CALLS = int(os.environ.get("IMM_GAPS_MAX_BOOK_CALLS", "60"))
MAX_DETAIL_MARKETS_BATCH = int(os.environ.get("IMM_GAPS_MAX_DETAILS_BATCH", "6000"))
# WHOLE-DAY ARCHIVE (review R-261124-24, Jack 2026-11-25: "Push and archive"): every
# scan's event rows go to STATUS_DIR/gap_scans_<UTC date>.jsonl, one compact line a
# scan (~100 KB; ~3 MB a day at the dashboard's hourly cadence), so the 04:30 review
# adds up the whole ET day -- a one-day program that ended before 04:30 is gone from
# the morning scan. IMM_GAPS_ARCHIVE=0 stops it.
ARCHIVE_SCANS = os.environ.get("IMM_GAPS_ARCHIVE", "1") != "0"
ARCHIVE_DIR = os.environ.get("IMM_GAPS_ARCHIVE_DIR") or imm.STATUS_DIR

# _screen verdicts that mean "genuinely unquotable now" — excluded entirely
# rather than listed as opportunities (matches STICKY_DEATH_REASONS + no_target).
# A QUOTE trial's realtime screens too (2026-12-04): the trial's own rule.
DEAD_REASONS = frozenset(
    {"cutoff", "no_event_window", "closing", "program_over", "no_target",
     "trial_undated", "trial_live_source", "trial_sources_unknown", "trial_unbuffered"})

# FAR CPI IS NOT THE CPI STOP (review R-261209-05; Jack 2026-12-10: "do the
# housekeeping"). Since 12/08 (c52d9ab, a36d3b1, 934fb8e) the bot quotes a KXCPI /
# KXECONSTATCPI market whose release is 90+ days out in its normal path while
# cpi_far_fair.json prices it: imm.cpi_far_priced, the one exception to the
# ".*CPI.*" block, which _blocked() reads -- so on a normal hour this scan already
# labels those markets by their real verdict (payout floor, admission clock, a
# screen). But the fair file is EMPTY BY DESIGN from 8 h before to 6 h after each
# CPI release (cpi_far_fair's release stand-aside, Jack 2026-12-03), and then every
# far market fell back to "blocklisted": priced at its full $/day as a deliberate
# miss under Jack's 11/11 "stop quoting CPI". The 12/10 04:18 ET scan, inside the
# 13:30Z release's window, gave the 12/09 review 19 of its 20 top misses (~$194/day
# net, the review's count) and the ideas board its biggest STOPPED block, out of
# events the bot had selected all day 12/09 (KXCPI-27APR: 189 of its 230 market rows
# in the ET day's selection snapshots). Now a far-CPI-series market
# the scan finds blocked is asked the bot's own two questions: is the far-CPI
# exception the only block (_blocked, with cpi_far_priced answering yes for it), and
# is it outside the bot's own 90-day line (build_meta's close-anchored cutoff,
# CPI_FAR_CUTOFF_BEFORE_CLOSE_DAYS, as _screen reads it)? If both, it is the bot's
# far market, not Jack's stop: inside the release stand-aside (cpi_far_fair.pause_now
# over the file's own release list) it is dropped like a market past its cutoff -- a
# timed stand-down, not a miss -- and counted (ctx far_cpi_paused, far_cpi_paused_pool);
# otherwise it reads "far CPI: no fair (<why>)", the file's why_none or its age (the
# bot fails closed: visible, never deliberate). Inside 90 days a market stays
# "blocklisted": there Jack's stop is the rule (KXCPI-27JAN, KXECONSTATCPI-27FEB11).
# IMM_GAPS_FAR_CPI=0 puts back the pattern alone, here and in imm_ideas.stop_facts
# (and the new-programs email's bot cell, send_imm_new_programs.far_cpi_cell, 12/10).
# KXPCEHEADYOY (2026-12-27) is blocked and priced the same way and stands aside at PCE
# releases too: its own words, off the file's "pce" block.
FAR_CPI = os.environ.get("IMM_GAPS_FAR_CPI", "1") != "0"
FAR_CPI_PAUSED = "far CPI: release stand-aside"
FAR_PCE_PAUSED = "far PCE: release stand-aside"


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def load_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _event_of(ticker: str) -> str:
    return ticker.rsplit("-", 1)[0]


def ticker_day_over(t: str, now_utc: datetime) -> bool:
    # Mirror of refresh_universe's ticker_cutoff_passed pre-filter
    # (incentive_mm.py) — keep in sync.
    ov = imm.series_override(imm.series_of(t))
    if ov and ov.cutoff_from_close_min is not None:
        return False
    if imm.series_of(t).startswith(imm._EARNINGS_PREFIX) \
            or t.rsplit("-", 1)[0] in imm.EVENT_START_OVERRIDES:
        return False
    if imm.series_of(t) in imm.SCHEDULE_RESOLVED_SERIES:
        return False
    # Elections: the verified ELECTION_DATES row decides, not the ticker
    # string. Mirrors incentive_mm.
    if imm.election_series(imm.series_of(t)):
        return False
    # Politics members: the ticker date may open the window
    # (politics_window_start). Mirrors incentive_mm.
    if imm.politics_auto_series(imm.series_of(t)):
        return False
    # Mention-family tickers may embed a LISTING date (2026-08-14 fix):
    # never pre-drop on the string; trade_cutoff_utc decides from the
    # market's expected_expiration. Mirrors incentive_mm.
    if any(imm.series_of(t).endswith(suf) for suf in imm.ALLOW_SERIES_SUFFIXES):
        return False
    td = imm.parse_event_date(t)
    if td is None or now_utc < td + timedelta(hours=24):
        return False
    # TICKER DATE ORDER: a date that reads both ways and no row read yet is
    # over only once its day-first reading is too. Mirrors incentive_mm.
    alt = imm.ticker_date_unsettled(t)
    return alt is None or now_utc >= alt + timedelta(hours=24)


@contextlib.contextmanager
def _no_release_map_write():
    """imm.save_release_pause_map off for the block. Only the live bot writes
    release_pause_map.json, the release pause's {series: reports} map, which
    the family watch's pass 6 (imm_release_calendar) reads as the reports in
    use. apply_series_cutoff_adjustments maps each series it meets and saves
    the map, so every build_meta here -- the family watch at :20/:50, the
    dashboard, the gap, upcoming and unquoted scans, the nights picks --
    replaced the bot's map (47 series in its 12/05 log) with this process's
    handful (4 at 13:58Z 12/06); pass 6
    saw reports leave and come back, and each return was emailed as NEW (13
    a day, R-261124-18, 2026-12-06). The bot's own CONFIG_GAPS_FILE has the
    same rule (_CONFIG_GAPS_WRITE). The in-memory map still fills."""
    saved = imm.save_release_pause_map
    imm.save_release_pause_map = lambda: None
    try:
        yield
    finally:
        imm.save_release_pause_map = saved


def build_meta(bot, t: str, info: dict, m: dict, now_utc: datetime):
    """Mirror of refresh_universe's MarketMeta construction (incentive_mm.py)
    — same cutoff resolution (close-anchored override / resolver / occurrence
    fallback / series tighteners). Keep in sync."""
    event_ticker = m.get("event_ticker") or t.rsplit("-", 1)[0]
    series = t.split("-")[0]
    close_time = imm.parse_iso_utc(m.get("close_time", ""))
    ov_close = imm.series_override(series)
    if ov_close and ov_close.cutoff_from_close_min is not None:
        cutoff = (close_time - timedelta(minutes=ov_close.cutoff_from_close_min)
                  if close_time is not None else None)
        src = imm.CUTOFF_SRC_CLOSE if cutoff is not None else imm.CUTOFF_SRC_NONE
    else:
        resolved = bot.resolver.resolve(series, event_ticker)
        if resolved is not None:
            ov = imm.series_override(series)
            if event_ticker in imm.EVENT_START_OVERRIDES:
                buffer_min = imm.OVERRIDE_BUFFER_MIN
            elif ov and ov.start_buffer_min is not None:
                buffer_min = ov.start_buffer_min
            else:
                buffer_min = imm.EVENT_START_BUFFER_MIN
            cutoff = resolved - timedelta(minutes=buffer_min)
            src = (imm.CUTOFF_SRC_START_ROW if event_ticker in imm.EVENT_START_OVERRIDES
                   else imm.CUTOFF_SRC_START_FEED)
        else:
            cutoff, src = imm.trade_cutoff_source(
                event_ticker, imm.parse_iso_utc(m.get("occurrence_datetime", "")),
                imm.parse_iso_utc(m.get("expected_expiration_time", "")))
    why = []
    with _no_release_map_write():                # only the live bot writes the map
        cutoff = imm.apply_series_cutoff_adjustments(series, event_ticker, cutoff,
                                                     close_time=close_time,
                                                     market=m, moved_by=why)
    src = imm.cutoff_source_after(src, why, cutoff)
    if imm.scan_universe_reason(t) is None:
        # open-scan candidates: the report-month rule for month-named
        # (Fiscal.ai KPI) events — mirrors refresh_universe, narrowing
        # included (no month cutoff when the published report date lands
        # after the paying window)
        c0 = cutoff
        cutoff = imm.scan_report_month_cutoff(
            event_ticker, cutoff,
            report=imm.scan_report_date(
                imm.parse_iso_utc(m.get("occurrence_datetime", "")),
                imm.parse_iso_utc(m.get("expected_expiration_time", ""))),
            program_end=info.get("end"))
        if cutoff != c0:
            src = "stop:its report month"
    if src == imm.CUTOFF_SRC_FALLBACK and imm.fallback_cutoff_rule_on() \
            and not imm.fallback_breaker_tripped() \
            and not imm.fallback_hand_listed(t, event_ticker):
        # FALLBACK CUTOFFS as the live bot has them (its file, read-only): an
        # event it first met on a ticker-date fallback a refresh ago is stood
        # down -- not while its BREAKER holds (r4 2026-12-05: the mirror stood
        # down what the bot did not, and from the minute of the first sighting),
        # and never a market in a window Jack set by hand (r4, A7)
        first = imm.fallback_first_seen(event_ticker)
        if first is not None and now_utc.timestamp() - first >= imm.UNIVERSE_REFRESH_SECS:
            cutoff, src = imm.RELEASE_GUARD_UNKNOWN, imm.FALLBACK_STOOD_DOWN_SRC
    bid = imm.market_cents(m, "yes_bid")
    ask = imm.market_cents(m, "yes_ask")
    try:
        volume = float(m.get("volume_fp") or m.get("volume") or 0)
    except (TypeError, ValueError):
        volume = 0.0
    try:
        volume_24h = float(m.get("volume_24h_fp") or m.get("volume_24h") or 0)
    except (TypeError, ValueError):
        volume_24h = 0.0
    # the pool over the window Kalshi will pay -- mirrors refresh_universe
    dpd, pool_end = imm.trimmed_pool_rate(
        series, event_ticker, info["dollars_per_day"],
        info.get("start"), info["end"],
        rules=m.get("rules_primary") or "", now=now_utc)
    meta = imm.MarketMeta(
        ticker=t, event_ticker=event_ticker, series=series,
        dollars_per_day=dpd, program_end=info["end"],
        target_size=info["target"], discount_factor=info["df"],
        cutoff=cutoff, close_time=close_time,
        mid_cents=((bid + ask) / 2.0 if bid and ask else None),
        spread_cents=((ask - bid) if bid and ask else None),
        volume=volume, volume_24h=volume_24h, status=m.get("status", ""),
        open_time=imm.parse_iso_utc(m.get("open_time", "")),
        program_start=info.get("start"), cutoff_src=src)
    if pool_end is not None:
        meta.pool_listed_per_day = info["dollars_per_day"]
        meta.pool_end_eff = pool_end
    return meta


def fetch_books(client, tickers) -> dict:
    """{ticker: book} for up to BATCH_SIZE tickers in ONE call (GET
    /markets/orderbooks), each book in the single read's shape. Raises on a
    failed call; a ticker Kalshi leaves out is simply missing."""
    resp = client.get(getattr(client, "markets_url", "/markets") + "/orderbooks",
                      {"tickers": list(tickers)})
    out = {}
    for it in (resp or {}).get("orderbooks") or []:
        t = it.get("ticker") if isinstance(it, dict) else None
        if t:
            out[t] = {k: v for k, v in it.items() if k != "ticker"}
    return out


def archive_scan(event_rows, ctx: dict, now_utc: datetime, source: str = "scan", path_dir: str = None):
    """Append one scan (its event rows and scalar ctx) to gap_scans_<UTC date>.jsonl
    as a single line; returns the path, or None when off or the write failed (a
    failed write never fails the scan)."""
    if not ARCHIVE_SCANS:
        return None
    d = path_dir or ARCHIVE_DIR
    path = os.path.join(d, f"gap_scans_{now_utc:%Y-%m-%d}.jsonl")
    rows = []
    for r in event_rows:
        end = r.get("end")
        rows.append({"event": r["event"], "series": r["series"], "n": r["n"], "n_est": r["n_est"],
                     "pool": round(_f(r["pool"]), 2),
                     "est": round(r["est"], 3) if r.get("est") is not None else None,
                     "yld": round(r["yld"], 4) if r.get("yld") is not None else None,
                     "reason": r.get("reason") or "",
                     "end": end.timestamp() if hasattr(end, "timestamp") else end})
    line = json.dumps({"ts": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), "source": source,
                       "ctx": {k: v for k, v in ctx.items() if isinstance(v, (int, float, str, bool))},
                       "rows": rows}, separators=(",", ":"))
    try:
        os.makedirs(d, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError as e:
        log(f"! [GAPS] scan archive write failed ({e})")
        return None
    return path


def _estimate_row(bot, r: dict) -> None:
    """The bot's own estimator on one row (r["meta"]), as the 7:20 email has
    always run it: est $/day, and the fill-weighted exposure for the yield."""
    if bot._estimate_candidate_yield(r["meta"], []):
        r["est"] = r["meta"].est_dollars_per_day
        # Effective $ exposure of the modeled ladder, weighted by
        # PER-ORDER fill intensity (incentive_mm's
        # _fill_weighted_exposure): each order's collateral scaled
        # by (1 + min(side flow / queue ahead of it, 3)) — an
        # at-touch lot on a churning book counts ~4x (it WILL be
        # bought up); a 1c pad with the whole book ahead of it
        # counts ~1x. Falls back to book-wide turnover scaling,
        # then plain collateral (older incentive_mm without the
        # fields degrades to no yield estimate).
        coll = getattr(r["meta"], "est_collateral_dollars", 0.0)
        exp = getattr(r["meta"], "est_exposure_dollars", 0.0)
        if exp <= 0 and coll > 0:
            depth = getattr(r["meta"], "book_depth_contracts", 0.0)
            v24 = getattr(r["meta"], "volume_24h", 0.0)
            turns = min(v24 / depth, 3.0) if depth > 0 else 0.0
            exp = coll * (1.0 + turns)
        r["exp"] = exp if exp > 0 else None
    elif r["reason"] is None:
        r["reason"] = "book unreadable"


def estimate_batched(client, bot, queue: list, max_calls: int = None) -> dict:
    """Estimate every row of `queue` (rows with meta, in read order) on books
    read BATCH_SIZE at a time; the bot's candidate-book read is pointed at the
    batch for the duration (the throwaway scan bot only -- never the live one).
    Rows the batch did not return are left untried for the bounded single
    reads. Returns {"calls", "books", "error"}."""
    max_calls = MAX_BOOK_CALLS if max_calls is None else max_calls
    held: dict = {}
    had_own = "_read_candidate_book" in vars(bot)
    orig = bot._read_candidate_book

    def _read(t, _orig=orig):
        ob = held.pop(t, None)
        return ob if ob is not None else _orig(t)

    bot._read_candidate_book = _read
    out = {"calls": 0, "books": 0, "error": None}
    try:
        for i in range(0, len(queue), BATCH_SIZE):
            if out["calls"] >= max_calls:
                break
            chunk = queue[i:i + BATCH_SIZE]
            out["calls"] += 1
            try:
                held.update(fetch_books(client, [r["ticker"] for r in chunk]))
            except Exception as e:
                out["error"] = f"{type(e).__name__}: {str(e)[:160]}"
                log(f"! [GAPS] batch book read failed ({out['error']}); bounded single reads for the rest")
                break
            for r in chunk:
                if r["ticker"] not in held:
                    continue
                r["tried"] = True
                out["books"] += 1
                _estimate_row(bot, r)
            held.clear()
    finally:
        if had_own:
            bot._read_candidate_book = orig
        else:
            del bot._read_candidate_book
    return out


def bulk_market_details(client, tickers) -> dict:
    markets = {}
    tickers = list(tickers)
    for i in range(0, len(tickers), 50):
        chunk = tickers[i:i + 50]
        try:
            resp = client.get_markets(tickers=",".join(chunk), limit=len(chunk))
            for m in (resp.get("markets") or []):
                markets[m.get("ticker", "")] = m
        except Exception as e:
            log(f"! market detail read failed for a chunk ({e}); skipped")
    return markets


_TITLE_CACHE: dict = {}


# Plain-English descriptions (Jack 2026-08-04: "provide plain explanation of
# what each event is"). Kalshi's own event title is used when it already reads
# like a sentence; these patterns cover the families whose titles are terse or
# absent, and add the concrete subject (which city, which movie, which company).
_CITY = {
    "AUS": "Austin", "CHI": "Chicago", "DC": "Washington DC", "LAX": "Los Angeles",
    "NYC": "New York", "MIA": "Miami", "DEN": "Denver", "HOU": "Houston",
    "DAL": "Dallas", "SEA": "Seattle", "PHIL": "Philadelphia", "PHX": "Phoenix",
    "STP": "St Paul", "OKC": "Oklahoma City", "MIN": "Minneapolis",
    "BOS": "Boston", "ATL": "Atlanta", "LV": "Las Vegas", "SATX": "San Antonio",
    "NOLA": "New Orleans",
}
_FAMILY = {
    "KXDIESELD": "US diesel price, daily AAA print",
    "KXDIESELW": "US diesel price, weekly AAA print",
    "KXAAAGASD": "US gas price, daily AAA print",
    "KXAAAGASW": "US gas price, weekly AAA print",
    "KXAAAGASM": "US gas price, monthly AAA print",
    "KXUSGASCPI": "US gasoline CPI print",
    "KXNHSALES": "US new-home sales print",
    "KXSCFI": "Shanghai container freight index",
    "KXTRUEV": "Truflation EV commodity index, daily print",
    "KXRT": "Rotten Tomatoes critic score",
    "KXRTTV": "Rotten Tomatoes critic score (TV series)",
    "KXART": "Sotheby's live-auction lot sale price",
    "KXGGNOM": "Golden Globe nominations, by category",
    "KXNATBOOKAWARDS": "National Book Awards winner, by category",
    "KXGRAMMY": "Grammy winner, by category",
    "KXVMA": "MTV VMA winner, by category",
    "KXOSCARINTLFILM": "Oscar winner, Best International Feature",
    "KXOSCARPIC": "Oscar winner, Best Picture",
    "KXBKFT": "Burger King monthly foot traffic",
    "KXYUMTBFT": "Taco Bell monthly foot traffic",
    "KXAQICITY": "Air-quality index reading",
    "KXRAIN": "Whether it rains in a city that day",
    "KXTRUMPMENTION": "Words Trump says during an appearance",
    "KXTRUMPSAY": "Words Trump says this week",
    "KXTRUMPSAYMONTH": "Words Trump says this month",
    "KXTRUMPSAYCOMPANY": "Companies Trump names",
}


def describe_event(event_ticker: str, title: str = "") -> str:
    """One clause a human can read without knowing the ticker scheme."""
    series = event_ticker.split("-")[0]
    t = (title or "").strip()
    # hourly temperature: KXTEMP<CITY>H-26AUG0209 -> city + the hour it settles
    if series.startswith("KXTEMP") and series.endswith("H"):
        city = _CITY.get(series[6:-1], series[6:-1])
        tail = event_ticker.split("-")[-1]
        hour = ""
        if len(tail) >= 2 and tail[-2:].isdigit():
            h = int(tail[-2:])
            ampm = "am" if h < 12 else "pm"
            h12 = h if 1 <= h <= 12 else (12 if h % 12 == 0 else h % 12)
            hour = f", {h12}{ampm} hour"
        return f"Hourly high temperature in {city}{hour}"
    if series.startswith("KXRAIN") and series.endswith("M"):
        city = _CITY.get(series[6:-1], series[6:-1])
        return f"Number of rainy days this month in {city}"
    if series.startswith("KXEARNINGSMENTION"):
        co = series[len("KXEARNINGSMENTION"):]
        return f"Words said on {co}'s earnings call"
    if series.startswith("KXYTVIEWSW"):
        return "Highest daily YouTube view count this week"
    if series.startswith("KXJOINCLUB"):
        return "Which club a footballer signs for next"
    for pref, desc in _FAMILY.items():
        if series == pref or series.startswith(pref):
            return desc
    # Kalshi's own title is often already a plain question — prefer it.
    if t:
        return t if len(t) <= 70 else t[:67] + "..."
    return series


def event_title(client, ev: str, fallback: str = "") -> str:
    if ev in _TITLE_CACHE:
        return _TITLE_CACHE[ev]
    title = ""
    try:
        e = (client.get(f"/events/{ev}") or {}).get("event") or {}
        title = str(e.get("title") or "").strip() \
            or str(e.get("sub_title") or "").strip()
    except Exception:
        pass
    _TITLE_CACHE[ev] = title or fallback
    return _TITLE_CACHE[ev]


def fmt_window(end, now_utc: datetime) -> str:
    """Compact ET rendering of when quoting would have to stop."""
    if end is None:
        return "open-ended"
    local = end.astimezone(imm.ET)
    if end - now_utc <= timedelta(hours=24):
        return "til " + local.strftime("%I:%M%p ET").lstrip("0").lower()
    return "til " + local.strftime("%b %d")


def scan_gap_label(bot, t: str, now_utc: datetime, meta=None) -> str:
    """Why an open-scan-universe market is not quoted, from the live bot's
    PERSISTED screen caches (imm_state.json) — never a fetch. Order mirrors
    the bot's own admission order; 'eligible' means every cached screen
    passed and the walk/slots/ROI (or an uncached live screen) decided.
    `meta` (optional, a built MarketMeta) lets the live-source verdict
    apply the bot's prong B (imm.live_reward_overlaps, 2026-09-24); without
    it a live source reads as `live_source` unconditionally -- the
    conservative direction, and the only one the classify pass has (it
    labels before it reads market details)."""
    st = bot.state
    ev = _event_of(t)
    if ev in st.scan_evicted_events:
        return "evicted"
    if st.scan_halt_day == imm._halt_day_key(now_utc):
        return "tier halted today"
    strikes = [x for x in st.scan_series_strikes.get(imm.series_of(t), [])
               if now_utc.timestamp() - x < imm.SCAN_SERIES_STRIKE_TTL_SECS]
    if 0 < imm.SCAN_SERIES_STRIKE_LIMIT <= len(strikes):
        return "series_struck"
    sm = st.scan_series_meta.get(imm.series_of(t))
    # Fiscal.ai month-named KPI events (2026-09-06): the 'undated' reject
    # is waived for a series the bot has judged Fiscal.ai-settled; a month-
    # named ticker on a series not yet read is "pending" (the bot hydrates
    # it and reads the series), not "undated".
    fiscal = bool(sm.get("fiscal")) if isinstance(sm, dict) else False
    why = imm.scan_shape_reason(t, fiscal=fiscal)
    if why == "undated" and imm.parse_event_month(t) is not None:
        pre = imm.scan_shape_reason(t, fiscal=True)
        if pre is not None:
            return pre                      # a month-named binary: 'shape'
        if not isinstance(sm, dict) or "fiscal" not in sm:
            return "screens pending"        # series not read yet
    if why:
        return why
    # (No report-month verdict here. Since the 2026-09-06 pm narrowing the
    # month cutoff depends on the PUBLISHED report date and the program end,
    # neither of which is in the persisted caches this function reads — the
    # cutoff belongs to build_meta + the cutoff screen, which see the market
    # object. Deciding it from the month alone would report a stand-down
    # that no longer exists for events reporting after their window.)
    if sm:
        # Same re-read against the category knob the bot applies
        # (scan_cached_verdict): a verdict from a lifted ban is stale —
        # the bot re-reads the series next refresh — so it reads "pending"
        # here rather than repeating a ban that no longer exists.
        cached = imm.scan_cached_verdict(sm)
        if cached is None:
            sm = None
        elif not cached[0]:
            if not (cached[1] == "live_source" and meta is not None
                    and not imm.live_reward_overlaps(meta)):
                return cached[1] or "series screen"
    hc = st.scan_history_cache.get(t)
    if hc:
        # Re-scored against the CURRENT caps, the same way the bot does
        # (imm.scan_history_rescore): a cached reject whose numbers now pass
        # must not be reported as a stand-down that no longer exists. None
        # means the entry's stats are incomplete, so the bot will re-read it
        # and this reads as pending rather than as a stale verdict.
        rescored = imm.scan_history_rescore(hc)
        if rescored is None:
            hc = None
        elif not rescored[0]:
            return rescored[1] or "history screen"
    if sm and hc:
        return "eligible (slots/ROI/live screens)"
    return "screens pending"


def outside_reason(su: str, series: str) -> str:
    """The label of a series outside the allowlist that the open-scan tier does
    not take (`su`: imm.scan_universe_reason's answer, not None).
    12/03: with the tier off (IMM_SCAN_TOP_N=0, since 10/03) scan_universe_reason
    answers "off" before it reaches the exclusion list, so a series the bot rejected
    on purpose read as plain "not in allowlist": the 12/02 review offered DDR5
    (KXDDR5, rejected 9/02) as a program nobody had decided on. The exclusion list
    is a decision whether the tier is on or not."""
    if su == "excluded_family" or (su in ("off", "allowlist_off") and any(
            series.startswith(p) for p in getattr(imm, "SCAN_EXCLUDE_PREFIXES", ()))):
        return "excluded family (open-scan)"
    return "not in allowlist"


def _far_cpi_series(series: str) -> bool:
    f = getattr(imm, "cpi_far_series", None)
    return bool(FAR_CPI and f is not None and f(series))


@contextlib.contextmanager
def _far_cpi_priced_for(ticker: str):
    """imm.cpi_far_priced answers yes for `ticker` inside the block -- the question
    "would the bot admit it if its far fair were there?" -- and is restored after
    (a raise too). Any other ticker gets the bot's own answer."""
    saved = imm.cpi_far_priced
    imm.cpi_far_priced = lambda t, now_ts=None: t == ticker or saved(t, now_ts)
    try:
        yield
    finally:
        imm.cpi_far_priced = saved


def far_cpi_fair_state(now_utc: datetime, path: str = "") -> dict:
    """The far-CPI fair file as the bot reads it (imm.CPI_FAR_FILE), for the scan's
    labels: {"pause": the release (epoch) whose stand-aside holds now_utc, from the
    file's own release list through cpi_far_fair.pause_now (None when none, or the
    list is unreadable); "why": why it prices nothing now -- "fair file missing",
    its age past CPI_FAR_TTL_MIN, its why_none, else "not priced" (a current file
    without the market). Commas become semicolons: a gap reason is a comma list. A file
    with a "pce" block adds "pce", the same two for KXPCEHEADYOY: it stands aside at the
    CPI and the PCE releases, and its why is that block's."""
    path = path or getattr(imm, "CPI_FAR_FILE", "")
    js = load_json(path) if path else {}
    if not js:
        return {"pause": None, "why": "fair file missing"}
    def pause_of(instants):
        ds = [imm.parse_iso_utc(str(s or "")) for s in instants]
        try:
            import cpi_far_fair
            return cpi_far_fair.pause_now(now_utc.timestamp(),
                                          sorted(d.timestamp() for d in ds if d is not None))
        except Exception:  # noqa: BLE001 -- unknown: the label, never a drop
            return None
    gen = imm.parse_iso_utc(str(js.get("generated_at") or ""))
    ttl_min = float(getattr(imm, "CPI_FAR_TTL_MIN", 90))
    if gen is None:
        old = "fair file undated"
    elif (now_utc - gen).total_seconds() > ttl_min * 60:
        old = f"fair file {(now_utc - gen).total_seconds() / 60:.0f} min old"
    else:
        old = ""

    def state(block, instants):
        why = old or str(block.get("why_none") or "") or "not priced"
        return {"pause": pause_of(instants), "why": why.replace(",", ";")[:100]}
    rel = list(js.get("releases") or [])
    out = state(js, rel)
    pce = js.get("pce")
    if isinstance(pce, dict):
        out["pce"] = state(pce, rel + list(pce.get("release_months") or {}))
    return out


def far_cpi_verdict(bot, t: str, meta, now_utc: datetime, fair: dict):
    """For a market the scan found blocked: None when the block stands -- not a
    far-CPI series market, no meta (no market details), another block holds it,
    or inside the bot's own 90-day line, where Jack's CPI stop is the rule;
    FAR_CPI_PAUSED when the far path takes it and the release stand-aside holds
    now; else "far CPI: no fair (<why>)". `fair`: far_cpi_fair_state's answer.
    KXPCEHEADYOY reads its "pce": FAR_PCE_PAUSED or "far PCE: no fair (<why>)"."""
    if not _far_cpi_series(imm.series_of(t)) or meta is None or meta.cutoff is None:
        return None
    # the bot's cutoff screen (_screen): out from the cutoff less its buffer
    if now_utc >= meta.cutoff - timedelta(minutes=imm.CUTOFF_SCREEN_BUFFER_MIN):
        return None
    with _far_cpi_priced_for(t):
        if bot._blocked(t):
            return None
    pce = imm.series_of(t) == getattr(imm, "PCE_FAR_SERIES", None)
    if pce:
        fair = fair.get("pce") or fair
    if fair.get("pause") is not None:
        return FAR_PCE_PAUSED if pce else FAR_CPI_PAUSED
    return f"far {'PCE' if pce else 'CPI'}: no fair ({fair.get('why') or 'not priced'})"


def apply_far_cpi(bot, rows, now_utc: datetime, fair=None) -> dict:
    """The far-CPI verdict on every "blocklisted" row of a far-CPI series (rows as
    classify_and_estimate keeps them, meta built): FAR_CPI_PAUSED -> "dead" (dropped
    with the cutoffs), "far CPI: no fair (...)" -> that reason, None -> unchanged.
    The fair file is read once, and only when such a row exists. Returns what the
    release stand-aside dropped: {"markets", "pool"} (pool $/day)."""
    out = {"markets": 0, "pool": 0.0}
    for r in rows:
        if r["reason"] != "blocklisted" or not _far_cpi_series(r["series"]):
            continue
        if fair is None:
            fair = far_cpi_fair_state(now_utc)
        v = far_cpi_verdict(bot, r["ticker"], r["meta"], now_utc, fair)
        if v in (FAR_CPI_PAUSED, FAR_PCE_PAUSED):
            r["reason"] = "dead"                 # a timed stand-down, like a cutoff
            out["markets"] += 1
            out["pool"] += _f(r.get("pool"))
        elif v is not None:
            r["reason"] = v
    return out


def classify_and_estimate(client, bot, now_utc: datetime, archive_source: str = "scan"):
    """Returns (event_rows, ctx). Walks every live-program market the bot is
    not currently quoting, classifies why, and estimates what the bot's
    standard ladder would earn there (bounded book reads). Each scan is
    appended to the whole-day archive (archive_scan)."""
    now_ts = now_utc.timestamp()
    # The same hot-reload the bot does each refresh, by its own list
    # (imm.reload_hot_files, 2026-12-03). This file kept a copy that grew one
    # loader at a time -- the AS test's daily picks (10/27), the finecon file
    # (11/01: nine Carbon Arc arrays read "not in allowlist"), the Vercel and
    # crypto open families (11/13) -- and still lacked the fair writers'
    # series lists (weekend rain days, snow days, weekday precipitation,
    # resorts, KXHIGH cities) and the named events' news file.
    imm.reload_hot_files(now_utc)

    state = load_json(STATE_PATH)
    status = load_json(STATUS_PATH)
    quoted = set(state.get("selected_tickers") or [])
    quoted_events = {_event_of(t) for t in quoted}
    standoff = set(status.get("manual_standoff") or [])

    programs = bot.fetch_programs()
    if not programs:
        raise RuntimeError("fetch_programs returned nothing (API glitch?)")

    try:
        positions = bot.fetch_positions()
    except Exception as e:
        log(f"! positions read failed ({e}); manual-event detection degraded")
        positions = {}
    manual_evts = bot.manual_events(positions)

    # The live bot's sticky set (selected ∪ persisted) both come from the same
    # persisted selection here.
    prev_selected = quoted

    # ---- classify every unquoted paying market -----------------------------
    rows = []          # dicts: ticker/event/series/pool/reason/meta(None ok)
    for t, info in programs.items():
        if t in quoted or info["dollars_per_day"] <= 0:
            continue
        if ticker_day_over(t, now_utc):
            continue
        series = imm.series_of(t)
        if bot._blocked(t):
            reason = "frozen" if series in imm.FREEZE_SERIES else "blocklisted"
        elif not bot._allowed(t):
            su = imm.scan_universe_reason(t) if hasattr(
                imm, "scan_universe_reason") else "n/a"
            if su is None:
                reason = "open-scan: " + scan_gap_label(bot, t, now_utc)
            else:
                reason = outside_reason(su, series)
        else:
            reason = None      # resolved after details/screen/estimate
        rows.append({"ticker": t, "event": _event_of(t), "series": series,
                     "pool": info["dollars_per_day"], "info": info,
                     "reason": reason, "est": None, "meta": None})

    # ---- market details (allowed rows always; disallowed by pool rank) -----
    allowed_rows = [r for r in rows if r["reason"] is None]
    other_rows = sorted((r for r in rows if r["reason"] is not None),
                        key=lambda r: -r["pool"])
    detail_set = [r["ticker"] for r in allowed_rows]
    detail_set += [r["ticker"] for r in other_rows][:max(
        0, (MAX_DETAIL_MARKETS_BATCH if BATCH_BOOKS else MAX_DETAIL_MARKETS) - len(detail_set))]
    details = bulk_market_details(client, detail_set)

    # Candidate-cap truncation (top-N by pool over the ALLOWED universe incl.
    # quoted markets) — the bot's silent exclusion, surfaced here.
    allowed_pool_rank = sorted(
        (t for t, info in programs.items()
         if bot._allowed(t) and info["dollars_per_day"] > 0),
        key=lambda t: -programs[t]["dollars_per_day"])
    beyond_cap = set(allowed_pool_rank[imm.MAX_CANDIDATE_BOOKS:])

    for r in allowed_rows:
        t = r["ticker"]
        m = details.get(t)
        if not m or m.get("status") not in ("active", "open"):
            r["reason"] = "dead"
            continue
        # family members clone their archetype's guards (band, safe-join)
        # first, as refresh_universe's candidates loop does -- else a
        # pattern family's 1-99c band reads as the global 5-90 here
        imm.ensure_family_override(r["series"])
        meta = build_meta(bot, t, r["info"], m, now_utc)
        r["meta"] = meta
        if t in standoff or meta.event_ticker in manual_evts:
            r["reason"] = "yielded to manual"
            continue
        sr = bot._screen(meta, now_utc)
        if sr in DEAD_REASONS:
            r["reason"] = "dead"
        elif sr:
            r["reason"] = f"screened: {sr}"
        elif t in beyond_cap:
            r["reason"] = f"candidate cap (top-{imm.MAX_CANDIDATE_BOOKS} by pool)"
        # else: resolved after estimation (floor / zero / capacity)
    for r in other_rows:
        m = details.get(r["ticker"])
        if m is not None:
            if m.get("status") not in ("active", "open"):
                r["reason"] = "dead"
            else:
                r["meta"] = build_meta(bot, r["ticker"], r["info"], m, now_utc)

    # far CPI (FAR_CPI, review R-261209-05): the bot's far market, not Jack's stop
    far_paused = apply_far_cpi(bot, other_rows, now_utc)

    rows = [r for r in rows if r["reason"] != "dead"]

    # ---- bounded estimation, biggest pools first, per-event cap ------------
    # Actionable candidates get the book budget before deliberately-off
    # families (blocklist/freeze are "awareness" rows — the GPU pools alone
    # could otherwise eat every read).
    by_event: dict = {}
    for r in rows:
        by_event.setdefault(r["event"], []).append(r)

    def _deliberate_ev(ev: str) -> bool:
        return all(r["reason"] in ("blocklisted", "frozen")
                   for r in by_event[ev])

    event_order = sorted(
        by_event,
        key=lambda ev: (_deliberate_ev(ev),
                        -sum(r["pool"] for r in by_event[ev])))
    # Deliberately-off families get a reserved slice: the actionable
    # candidates always outnumber the budget, so without it the awareness
    # table would never carry estimates.
    delib_reserve = min(40, MAX_BOOKS // 5)
    batch = {"calls": 0, "books": 0, "error": None}
    if BATCH_BOOKS:
        def _screened_ev(ev: str) -> bool:
            return all((r["reason"] or "").startswith("screened:") for r in by_event[ev])
        # actionable events, then the deliberately-off ones, screened ones last
        batch_order = sorted(by_event, key=lambda ev: (
            _screened_ev(ev), _deliberate_ev(ev), -sum(r["pool"] for r in by_event[ev])))
        queue = [r for ev in batch_order
                 for r in sorted(by_event[ev], key=lambda r: -r["pool"]) if r["meta"] is not None]
        batch = estimate_batched(client, bot, queue)
    books = 0
    for ev in event_order:
        cap = MAX_BOOKS - (0 if _deliberate_ev(ev) else delib_reserve)
        if books >= cap:
            continue
        for r in sorted(by_event[ev], key=lambda r: -r["pool"])[:MAX_PER_EVENT]:
            if books >= cap:
                break
            if r["meta"] is None or r.get("tried"):
                continue
            books += 1
            r["tried"] = True
            _estimate_row(bot, r)

    # ---- resolve remaining reasons via the bot's floor math ----------------
    for r in rows:
        if r["reason"] is not None:
            continue
        meta = r["meta"]
        if r["est"] is None:
            # not estimated this run: the book budget never reached it (was
            # mislabelled "capacity (cap/budget)" until R-261124-22)
            r["reason"] = "not read (budget)"
            continue
        # day-size projection and THIS period's credit, as the bot reads
        # them (2026-09-25 / 2026-09-22)
        qdays = imm._quotable_days(meta, now_utc)
        est_total = meta.floor_dollars_per_day * qdays
        peak, pts = (bot._est_peak.get(r["ticker"]) or (0.0, 0.0))
        if now_ts - pts > imm.EST_PEAK_TTL_SECS:
            peak = 0.0
        accrued = bot.period_accrued(r["ticker"])
        curated = imm.curated_event(meta.event_ticker, meta.series, now_utc)
        if meta.series in imm.NO_NEW_SERIES and r["ticker"] not in prev_selected:
            r["reason"] = "no-new gate"
        elif meta.yield_per_contract <= 0:
            r["reason"] = "zero est yield"
        elif not curated and meta.est_dollars_per_day \
                < imm.series_min_est_rate(meta.series):
            r["reason"] = "under rate floor"
        elif not curated and accrued + max(est_total, peak) \
                < imm.period_floor_bar(meta.series,
                                       r["ticker"] in prev_selected
                                       or accrued > 0.0,
                                       meta.event_ticker, meta.program_start,
                                       qdays, now_utc):
            r["reason"] = "under payout floor"
        elif (imm.ADMIT_SUSTAIN_SECS > 0 and not curated
              and r["ticker"] not in prev_selected
              and meta.event_ticker not in imm.FORCE_EVENTS
              and now_ts - (bot.state.admit_run.get(r["ticker"])
                            or [now_ts])[0] < imm.ADMIT_SUSTAIN_SECS):
            # over the bar, but the bot admits only once the projection has
            # HELD there for the sustain window (2026-09-27 admission clock)
            _run = bot.state.admit_run.get(r["ticker"])
            _held = (now_ts - _run[0]) if _run else 0.0
            r["reason"] = (f"admission clock ({_held / 60:.0f} of "
                           f"{imm.ADMIT_SUSTAIN_SECS / 60:.0f} min held)")
        else:
            r["reason"] = "capacity (cap/budget)"

    # ---- event rollup -------------------------------------------------------
    event_rows = []
    for ev, evr in by_event.items():
        evr = [r for r in evr if r["reason"] != "dead"]
        if not evr:
            continue
        est_vals = [r["est"] for r in evr if r["est"] is not None]
        n_est = len(est_vals)
        est_p = sum(r["est"] for r in evr
                    if r["est"] is not None and r.get("exp"))
        exp_p = sum(r["exp"] for r in evr
                    if r["est"] is not None and r.get("exp"))
        ends = []
        for r in evr:
            if r["meta"] is None:
                continue
            caps = [d for d in (r["meta"].cutoff, r["meta"].close_time,
                                r["meta"].program_end) if d is not None]
            if caps:
                ends.append(min(caps))
        reasons = Counter(r["reason"] for r in evr)
        reason = ", ".join(k for k, _n in reasons.most_common(2))
        sample = details.get(max(evr, key=lambda r: r["pool"])["ticker"], {})
        event_rows.append({
            "event": ev, "series": evr[0]["series"], "n": len(evr),
            "n_est": n_est, "pool": sum(r["pool"] for r in evr),
            "est": sum(est_vals) if est_vals else None,
            "exp": exp_p if exp_p > 0 else None,
            "yld": (est_p / exp_p) if exp_p > 0 else None,
            "partial": 0 < n_est < len(evr),
            "end": min(ends) if ends else None,
            "reason": reason,
            "fallback_title": str(sample.get("title") or ""),
        })
    # Jack 2026-08-12: rank by EST EARNINGS PER $ OF EXPOSURE (the modeled
    # ladder's collateral incl. pads, scaled by book turnover = 24h volume /
    # book depth capped 3x), THEN by est $/day. Rows without a yield estimate
    # fall below every yielded row (est, then pool, as before). The old
    # C/MIN column (Jack 2026-08-04) was DROPPED 2026-08-12 — it was
    # est $/day / 1440 x 100, the same number in different units.
    event_rows.sort(key=lambda d: (
        -(d["yld"] if d.get("yld") is not None else -1),
        -(d["est"] if d["est"] is not None else -1),
        -d["pool"]))

    ctx = {
        "programs": len(programs),
        "pool_total": sum(i["dollars_per_day"] for i in programs.values()),
        "quoted": len(quoted), "quoted_events": len(quoted_events),
        "event_cap": imm.MAX_MARKETS,
        "unquoted_rows": len(rows),
        "books_read": books + batch["books"],
        "books_single": books,
        "books_batched": batch["books"],
        "book_calls": batch["calls"],
        "batch_books": BATCH_BOOKS,
        "batch_error": batch["error"] or "",
        "est_missed_total": sum(r["est"] for r in rows if r["est"] is not None),
        "unest_pool": sum(r["pool"] for r in rows if r["est"] is None),
        # far CPI markets dropped in the release stand-aside (FAR_CPI): not misses
        "far_cpi_paused": far_paused["markets"],
        "far_cpi_paused_pool": round(far_paused["pool"], 2),
        "reward_today": _f(status.get("reward_est_today")),
        "updated_at": status.get("updated_at", "?"),
        "heartbeat_stale": True,
    }
    try:
        age_min = (now_utc - datetime.strptime(
            status.get("updated_at", ""), "%Y-%m-%dT%H:%M:%SZ")
            .replace(tzinfo=timezone.utc)).total_seconds() / 60.0
        ctx["heartbeat_stale"] = age_min > 30
    except ValueError:
        pass
    archive_scan(event_rows, ctx, now_utc, source=archive_source)
    return event_rows, ctx


TD = 'padding:5px 10px;border:1px solid #ddd;text-align:right;'
TDL = 'padding:5px 10px;border:1px solid #ddd;text-align:left;'


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def load_overrides_runs(now_utc: datetime):
    """(tallies, action_lines, info_lines, warn) from the overrides task's
    per-run summaries: the latest run's tallies + still-open action items,
    plus deduped auto-handled info from every run in the last 25h (so the
    midday/afternoon runs' quiet work reaches the morning email)."""
    path = os.path.join(imm.STATUS_DIR, "overrides_last_runs.json")
    try:
        with open(path, encoding="utf-8") as f:
            runs = json.load(f)
        if not (isinstance(runs, list) and runs):
            raise ValueError("empty")
    except Exception:
        return "", [], [], ("no overrides-run summary yet — expected after "
                            "the next 6:45 ET run of 'KL imm earnings-overrides'")
    cutoff = now_utc - timedelta(hours=25)
    fresh = []
    for r in runs:
        try:
            if datetime.fromisoformat(r.get("ts", "")) >= cutoff:
                fresh.append(r)
        except ValueError:
            continue
    if not fresh:
        return "", [], [], (f"overrides task has NOT run since "
                            f"{runs[-1].get('ts', '?')} — check "
                            f"'KL imm earnings-overrides'")
    info, seen = [], set()
    for r in fresh:
        for s in r.get("info") or []:
            if s not in seen:
                seen.add(s)
                info.append(s)
    latest = fresh[-1]
    act = [s for s in (latest.get("action_lines") or [])]
    while act and not act[-1].strip():
        act.pop()
    return latest.get("tallies", ""), act, info, ""


def config_gap_lines(now_utc: datetime, path: str = "") -> list:
    """ACTION NEEDED lines for the live bot's hand-config gaps
    (incentive_mm.CONFIG_GAPS_FILE, Jack 2026-10-07: "also resolve issues
    like this going forward" -- 8 Critics Choice categories had sat dark on
    a missing date row with nothing but a log line). One line per series:
    how many events, a sample, the bot's own reason. [] when none / no file."""
    path = path or imm.CONFIG_GAPS_FILE
    try:
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
    except (OSError, ValueError):
        return []
    by: dict = {}
    for ev, g in sorted((js.get("gaps") or {}).items()):
        by.setdefault(g.get("series") or "?", []).append((ev, g))
    if not by:
        return []
    out = [f"CONFIG GAPS -- {sum(len(v) for v in by.values())} event(s) in "
           f"{len(by)} series the bot stands down (or quotes on a default) "
           f"until a hand row is added (as of {js.get('updated_at', '?')}):"]
    for series, rows in sorted(by.items()):
        ev, g = rows[0]
        more = f" (+{len(rows) - 1} more)" if len(rows) > 1 else ""
        out.append(f"  {series}{more}: {g.get('msg', '')}")
    out.append("")
    return out


def build_report(now_utc: datetime):
    """Returns (plain_text, html, subject)."""
    client = imm.build_client()
    bot = imm.IncentiveMarketMaker(client, live=False)
    event_rows, ctx = classify_and_estimate(client, bot, now_utc, archive_source="email")
    ovr_tallies, ovr_act, ovr_info, ovr_warn = load_overrides_runs(now_utc)
    ovr_act = list(ovr_act or []) + config_gap_lines(now_utc)
    # The PICK-OFF WINDOWS block (imm_pickoff) is out of this email (Jack
    # 2026-11-23: "remove 'Pick-off windows' from daily email digest and
    # dashboard", then "Yes, remove both" for this one and the overrides task).

    deliberate = [d for d in event_rows
                  if d["reason"].startswith(("blocklisted", "frozen"))]
    candidates = [d for d in event_rows
                  if not d["reason"].startswith(("blocklisted", "frozen"))]
    show = [d for d in candidates
            if (d["est"] is not None and d["est"] >= MIN_SHOW_DOLLARS)
            or (d["est"] is None and d["pool"] >= 20)][:TOP_EVENTS]
    shown_events = {d["event"] for d in show}
    hidden = [d for d in candidates if d["event"] not in shown_events]
    hidden_est = sum(d["est"] or 0.0 for d in hidden)
    deliberate_top = sorted(deliberate,
                            key=lambda d: (-(d["est"] or 0), -d["pool"]))[:3]
    deliberate_est = sum(d["est"] or 0.0 for d in deliberate)

    for d in show:
        d["title"] = describe_event(
            d["event"], event_title(client, d["event"], d["fallback_title"]))

    today_et = now_utc.astimezone(imm.ET).date()
    headline = ctx["est_missed_total"]
    subject = (f"IMM quotes and overrides {today_et} — "
               f"est ${headline:,.0f}/day unquoted"
               + (" — ACTION" if ovr_act else ""))

    def yld_str(d):
        return (f"{d['yld'] * 100:,.1f}%" if d.get("yld") is not None else "—")

    def exp_str(d):
        return f"{d['exp']:,.0f}" if d.get("exp") else "—"

    def est_str(d):
        if d["est"] is None:
            return "—"
        return f"{'>=' if d['partial'] else ''}{d['est']:,.2f}"

    # ---- plain text ---------------------------------------------------------
    lines = [f"IMM quotes and overrides — {today_et}", ""]
    lines.append(
        f"Est ${headline:,.2f}/day unquoted over {ctx['unquoted_rows']} paying "
        f"markets; quoting {ctx['quoted']} markets across "
        f"{ctx['quoted_events']}/{ctx['event_cap']} events; est reward today "
        f"so far ${ctx['reward_today']:,.2f}.")
    if ctx["heartbeat_stale"]:
        lines.append(f"WARNING: bot heartbeat stale (updated_at "
                     f"{ctx['updated_at']}) — 'quoted' set may be old.")
    lines.append("")
    lines.append(f"OVERRIDES — {ovr_tallies}" if ovr_tallies else "OVERRIDES")
    if ovr_warn:
        lines.append(f"  ! {ovr_warn}")
    if ovr_act:
        lines.append("ACTION NEEDED:")
        lines += ovr_act
    for s in ovr_info:
        lines.append(f"  {s}")
    if not (ovr_warn or ovr_act or ovr_info):
        lines.append("  nothing new; all cutoffs covered.")
    lines.append("")
    if show:
        lines.append("QUOTE GAPS — ranked by ROI (est $/day per $ at risk):")
        lines.append(f"{'ROI%/DAY':>8} {'EST$/DAY':>8} "
                     f"{'EVENT':<28} {'WHAT IT IS':<40}  WHY NOT QUOTED")
        for d in show:
            lines.append(
                f"{yld_str(d):>8} {est_str(d):>8} "
                f"{d['event'][:28]:<28} "
                f"{(d['title'] or '?')[:40]:<40}  "
                f"{d['reason']} ({fmt_window(d['end'], now_utc)})")
    else:
        lines.append("QUOTE GAPS — none above the display floor.")
    if hidden:
        lines.append(f"...+{len(hidden)} smaller events below "
                     f"${MIN_SHOW_DOLLARS:.2f}/day (est ${hidden_est:,.2f}/day total).")
    if ctx["unest_pool"] > 0:
        lines.append(f"Unestimated (book-read budget): pools totalling "
                     f"${ctx['unest_pool']:,.0f}/day — est shown as '—'.")
    if deliberate:
        lines.append(f"Deliberately off (blocklist/freeze): {len(deliberate)} "
                     f"events, est ${deliberate_est:,.2f}/day — top: "
                     + ", ".join(f"{d['event']} ({est_str(d)})"
                                 for d in deliberate_top))
    lines.append("")
    lines.append("Est = bot's own estimator with its standard ladder on the "
                 "live book; assumes full-day coverage, no competitor "
                 "response; '>=' = partial.")
    text = "\n".join(lines)

    # ---- html ---------------------------------------------------------------
    h = ['<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#222">']
    h.append(f'<div style="font-size:17px;font-weight:600">IMM quotes and overrides'
             f' <span style="color:#888;font-weight:400">— {today_et}</span></div>')
    h.append(f'<div style="font-size:24px;font-weight:800;margin:8px 0 2px">'
             f'Est <span style="color:#b45309">${headline:,.2f}/day</span> unquoted</div>')
    h.append(f'<div style="color:#555;margin-bottom:10px">'
             f'quoting <b>{ctx["quoted"]}</b> markets across '
             f'<b>{ctx["quoted_events"]}/{ctx["event_cap"]}</b> events &nbsp;·&nbsp; '
             f'est reward today ${ctx["reward_today"]:,.2f} &nbsp;·&nbsp; '
             f'{ctx["unquoted_rows"]} paying markets unquoted</div>')
    if ctx["heartbeat_stale"]:
        h.append(f'<div style="color:#c0392b;font-weight:600;margin-bottom:8px">'
                 f'Bot heartbeat stale (updated_at {ctx["updated_at"]}) — '
                 f'"quoted" set may be old.</div>')

    h.append('<div style="font-size:15px;font-weight:600;margin:10px 0 2px">'
             'Overrides</div>')
    if ovr_tallies:
        h.append(f'<div style="color:#555;font-size:13px;margin-bottom:4px">'
                 f'{_esc(ovr_tallies)}</div>')
    if ovr_warn:
        h.append(f'<div style="color:#c0392b;font-weight:600;font-size:13px">'
                 f'{_esc(ovr_warn)}</div>')
    if ovr_act:
        h.append('<div style="color:#c0392b;font-weight:700;margin-top:4px">'
                 'ACTION NEEDED</div>')
        h.append('<pre style="font-family:Consolas,monospace;font-size:12px;'
                 'background:#fdf6f0;border:1px solid #eee;padding:8px;'
                 'white-space:pre-wrap;margin:4px 0">'
                 + _esc("\n".join(ovr_act)) + '</pre>')
    if ovr_info:
        h.append('<div style="color:#666;font-size:12px;margin-top:2px">'
                 + "<br>".join(_esc(s) for s in ovr_info) + '</div>')
    if not (ovr_warn or ovr_act or ovr_info):
        h.append('<div style="color:#666;font-size:13px">nothing new; '
                 'all cutoffs covered.</div>')

    h.append('<div style="font-size:15px;font-weight:600;margin:14px 0 2px">'
             'Quote gaps</div>')
    if show:
        h.append('<div style="color:#555;font-size:13px;margin-bottom:4px">'
                 'ranked by <b>ROI</b>: est $ earned per day for each $ the '
                 'ladder would put at risk</div>')
        h.append('<table style="border-collapse:collapse">')
        h.append(f'<tr style="background:#f0f0f0;font-weight:600">'
                 f'<td style="{TD}">ROI %/DAY</td>'
                 f'<td style="{TD}">EST $/DAY</td>'
                 f'<td style="{TDL}">EVENT</td><td style="{TDL}">WHAT IT IS</td>'
                 f'<td style="{TDL}">WHY NOT QUOTED</td></tr>')
        for i, d in enumerate(show):
            bg = "#fafafa" if i % 2 else "#fff"
            h.append(
                f'<tr style="background:{bg}">'
                f'<td style="{TD};font-weight:700;color:#b45309">{yld_str(d)}</td>'
                f'<td style="{TD};font-weight:600">{est_str(d)}</td>'
                f'<td style="{TDL}"><b>{d["event"]}</b></td>'
                f'<td style="{TDL}">{d["title"] or "?"}</td>'
                f'<td style="{TDL}">{d["reason"]}'
                f'<span style="color:#999"> · {fmt_window(d["end"], now_utc)}</span>'
                f'</td></tr>')
        h.append('</table>')
    else:
        h.append('<div>No unquoted opportunities above the display floor.</div>')
    notes = []
    if hidden:
        notes.append(f'+{len(hidden)} smaller events below '
                     f'${MIN_SHOW_DOLLARS:.2f}/day (est ${hidden_est:,.2f}/day total)')
    if ctx["unest_pool"] > 0:
        notes.append(f'unestimated pools (book budget): ${ctx["unest_pool"]:,.0f}/day')
    if deliberate:
        notes.append(f'deliberately off (blocklist/freeze): {len(deliberate)} '
                     f'events, est ${deliberate_est:,.2f}/day — top: '
                     + ", ".join(f'{d["event"]} ({est_str(d)})'
                                 for d in deliberate_top))
    if notes:
        h.append(f'<div style="color:#888;font-size:12px;margin-top:6px">'
                 f'{" &nbsp;·&nbsp; ".join(notes)}</div>')
    h.append('<div style="color:#999;font-size:11px;margin-top:10px">'
             'Est = the bot&rsquo;s own estimator with its standard ladder on '
             'the live book; assumes full-day coverage, no competitor '
             'response; "&ge;" = partial.</div>')
    h.append('</div>')
    return text, "".join(h), subject


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test", action="store_true",
                    help="send now regardless of the sent-marker; do not write it")
    ap.add_argument("--dry", action="store_true",
                    help="build and print only; no email, no marker")
    args = ap.parse_args(argv)

    now_utc = datetime.now(timezone.utc)
    today_ct = now_utc.astimezone(imm.CT).date()
    marker = os.path.join(imm.STATUS_DIR, f"imm_quote_gaps_sent_{today_ct}.marker")

    if not (args.test or args.dry) and os.path.exists(marker):
        log(f"quote-gaps email already sent for {today_ct}; exiting")
        return 0

    attempts = 1 if (args.test or args.dry) else 8
    text = html = subject = None
    for attempt in range(1, attempts + 1):
        try:
            text, html, subject = build_report(now_utc)
            break
        except Exception as e:
            log(f"quote-gaps build attempt {attempt}/{attempts} failed: {e!r}")
            if attempt == attempts:
                log("giving up for today")
                return 1
            time.sleep(300)
    log("quote-gaps body:\n" + text)
    if args.dry:
        return 0

    alerter = imm.Alerter("IMM-GAPS", live=True)
    if not alerter.enabled:
        log("cannot send quote-gaps email: alert credentials not configured")
        return 1
    ok = False
    for attempt in range(1, attempts + 1):
        ok = alerter.send_message(text, subject=subject, html=html)
        if ok:
            break
        log(f"quote-gaps send attempt {attempt}/{attempts} failed; retry in 5min")
        if attempt < attempts:
            time.sleep(300)
    log(f"quote-gaps send: {'ok' if ok else 'FAILED'}")
    if ok and not args.test:
        with open(marker, "w") as f:
            f.write(now_utc.isoformat())
        cutoff = today_ct - timedelta(days=7)
        for old in glob.glob(os.path.join(imm.STATUS_DIR,
                                          "imm_quote_gaps_sent_*.marker")):
            name = os.path.basename(old)[len("imm_quote_gaps_sent_"):-len(".marker")]
            try:
                if datetime.strptime(name, "%Y-%m-%d").date() < cutoff:
                    os.remove(old)
            except (ValueError, OSError):
                pass
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
