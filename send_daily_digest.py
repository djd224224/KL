#!/usr/bin/env python3
r"""
send_daily_digest.py — one clear morning email for the crypto MM fleet.

Layout: the cumulative P&L and its d/d; what drove it over the past day and
the past week, by token x tenor (Jack 2026-11-30, drivers_html); the
cumulative P&L each morning as a chart (an inline PNG); the caps and
warnings; then per fleet one row per market (bot-event) with realized$,
unrealized$, net position, and $ exposure -- markets with nothing going on
are omitted. Bot health is one line, listing only problems (stale
heartbeats, error counts). The last-20 settlements table was removed the
same day (Jack: "remove 'Recent settlements (last 20 events)'"); a week's
settles show beside the drivers they belong to.

Realized P&L, exposure, and positions come from Kalshi's positions endpoint
(event rollups include early-settled strikes). Unrealized marks each open
position to its market's LAST TRADE, Kalshi's own valuation, as the
portfolio email and the IMM dashboard do (Jack 2026-12-06: "for crypto --
yes switch to last trade"; see MARK_BASIS): YES value = pos x mark, NO
value = |pos| x (1 - mark), minus Kalshi's cost basis (market_exposure).
Every run also prices the book at the bots' mid (yes_mark) and the history
keeps both, so each day compares like with like.

The all-time tables at the bottom sum settled history from Kalshi's
settlements API, which keeps only ~66 days, plus Kalshi-Settlements-archive.csv
for the crypto markets that have aged out of it (cumulative_family_realized).

Scheduled daily shortly after the bots' 8:00 AM CT summary hour. Idempotent
via a sent-marker; --test sends immediately and skips the marker.

Credentials: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD from the environment,
falling back to HKCU\Environment (works under Task Scheduler's stripped env).
"""

import argparse
import csv
import glob
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from html import escape as html_escape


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

# Import AFTER the env fixup so the module-level cred constants pick them up.
from crypto_touch_mm import (CT, MARKETS, STATUS_DIR, Alerter, _cache_path,  # noqa: E402
                             build_bot_client, event_ticker_for, log)
import crypto_caps  # noqa: E402

STALE_AFTER_MINUTES = 30

# Kalshi keeps cash per exchange shard and lists every crypto event on shard 2.
# When that shard's cash ran out (9/30 ~18Z) every fleet's new orders bounced
# HTTP 400 for most of a day with nothing in this email to say so. The balance
# line now shows the split, and the top of the email warns when the crypto
# shard runs low or a bot's cash guard is holding orders.
CRYPTO_SHARD = 2
CRYPTO_CASH_WARN_DOLLARS = float(os.environ.get("CMM_DIGEST_CASH_WARN", 500))
REJECTS_FLAG_MIN = 20     # flag a bot whose refusals outnumber its accepted orders


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def shard_balances(balance_resp: dict) -> dict:
    """{exchange_index: cash dollars} from a GET /portfolio/balance response."""
    out = {}
    for b in balance_resp.get("balance_breakdown") or []:
        try:
            out[int(b["exchange_index"])] = float(b["balance"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def balance_label(total: float, shards: dict) -> str:
    """'$8,272.80 (shard 0 $6,272.80 + crypto shard 2 $2,000.00)': every
    shard holding cash, and the crypto shard always."""
    parts = [f"{'crypto ' if i == CRYPTO_SHARD else ''}shard {i} ${v:,.2f}"
             for i, v in sorted(shards.items()) if v >= 0.005 or i == CRYPTO_SHARD]
    return f"${total:,.2f}" + (f" ({' + '.join(parts)})" if parts else "")


def active_cash_guards(status_dirs) -> list:
    """[(bot, guard)] for every heartbeat whose cash guard is holding orders."""
    out = []
    for d in status_dirs:
        for path in sorted(glob.glob(os.path.join(d, "status_*.json"))):
            try:
                with open(path, encoding="utf-8") as f:
                    st = json.load(f)
            except Exception:
                continue
            if st.get("cash_guard"):
                out.append((st.get("market", os.path.basename(path)), st["cash_guard"]))
    return out


def cash_warnings(shards: dict, guards: list) -> list:
    """Top-of-email warnings: crypto-shard cash below the warn line, and bots
    whose cash guard is holding new-risk orders. [] when all is well."""
    out = []
    cash = shards.get(CRYPTO_SHARD)
    if cash is not None and cash < CRYPTO_CASH_WARN_DOLLARS:
        out.append(f"Crypto shard {CRYPTO_SHARD} cash is ${cash:,.2f} (warn below "
                   f"${CRYPTO_CASH_WARN_DOLLARS:,.0f}): new crypto orders need cash ON that "
                   f"shard -- move some over from shard 0 (intra-exchange transfer)")
    if guards:
        names = ", ".join(name for name, _g in guards[:6]) + (" ..." if len(guards) > 6 else "")
        out.append(f"Cash guard holding new-risk orders on {len(guards)} bot"
                   f"{'s' if len(guards) != 1 else ''} ({names}): {guards[0][1].get('reason', '?')}")
    return out


# Caps (Jack 2026-11-01: "make sure daily crypto email clearly alerts if any
# caps are hit"). crypto_caps.cap_report reads the last 24h of every bot's
# cycle lines; each hit becomes a red line at the top, the caps line under the
# balance always says whether caps were checked, and the Caps section lists
# hits, near misses (80%+) and the live limits.
MAX_CAP_WARNINGS = 8


def cap_warnings(rep) -> list:
    """Top-of-email lines: one per cap hit (most urgent first), a failed
    check, and bots the check could not see. [] when nothing was hit."""
    if rep is None:
        return ["Cap check FAILED this morning: caps were NOT checked (see digest-task.log)"]
    out = [crypto_caps.hit_text(h) for h in rep["hits"][:MAX_CAP_WARNINGS]]
    if len(rep["hits"]) > MAX_CAP_WARNINGS:
        out.append(f"...and {len(rep['hits']) - MAX_CAP_WARNINGS} more cap hits "
                   f"(all in the Caps section)")
    if rep["blind"]:
        out.append(f"Cap check BLIND for {', '.join(rep['blind'])}: no cycle lines in "
                   f"their logs for the last {int(rep['window_hours'])}h")
    return out


def caps_text(rep) -> list:
    """The Caps section (plain text); [] when nothing was hit or near."""
    if not rep or not (rep["hits"] or rep["near"]):
        return []
    out = [f"== CAPS (last {int(rep['window_hours'])}h) =="]
    for status, items in (("HIT ", rep["hits"]), ("near", rep["near"][:10])):
        for it in items:
            d = crypto_caps.describe(it)
            out.append(f"{status}  {d['bot']}: {d['cap']}: {d['value']}; {d['when']}")
    out.append(crypto_caps.limits_text())
    return out + [""]


def caps_html(rep) -> list:
    if not rep or not (rep["hits"] or rep["near"]):
        return []
    h = [f'<div style="font-size:15px;font-weight:600;margin:14px 0 4px">Caps '
         f'<span style="color:#888;font-weight:400">(last {int(rep["window_hours"])}h)</span></div>',
         '<table style="border-collapse:collapse;font-size:13px">',
         f'<tr style="background:#f4f4f4"><th style="{TDL}"></th><th style="{TDL}">Bot</th>'
         f'<th style="{TDL}">Cap</th><th style="{TDL}">Peak vs cap</th>'
         f'<th style="{TDL}">When</th></tr>']
    for status, items in (("HIT", rep["hits"]), ("near", rep["near"][:10])):
        color = "#c0392b" if status == "HIT" else "#b9770e"
        for it in items:
            d = crypto_caps.describe(it)
            h.append(f'<tr><td style="{TDL}color:{color};font-weight:700">{status}</td>'
                     f'<td style="{TDL}">{html_escape(d["bot"])}</td>'
                     f'<td style="{TDL}">{html_escape(d["cap"])}</td>'
                     f'<td style="{TDL}">{html_escape(d["value"])}</td>'
                     f'<td style="{TDL}">{html_escape(d["when"])}</td></tr>')
    h.append('</table>')
    h.append(f'<div style="color:#777;font-size:12px;margin:4px 0 10px">'
             f'{html_escape(crypto_caps.limits_text())}</div>')
    return h


# incentive_mm.MARK_WIDE_SPREAD_CENTS, off the bot's own knob: a two-sided
# book this many cents wide or wider marks at the last trade clamped inside
# its touch, not the mid (Jack 2026-10-01, "Yes, at 50c+"); 0 = off.
MARK_WIDE_SPREAD_CENTS = int(os.environ.get("IMM_MARK_WIDE_SPREAD", "50"))


def yes_mark(bid: float, ask: float, last: float):
    """The YES mark ($) of a held position off one market read (yes_bid,
    yes_ask, last_price in dollars), or None when the read carries no price.
    incentive_mm.touch_mark_cents's rule, kept local because importing the
    bot reads its config from the environment. A side is live only strictly
    inside (0, $1): Kalshi reads an empty bid as $0 and an empty ask as
    $1.00. A two-sided book marks at the mid, or, MARK_WIDE_SPREAD_CENTS or
    wider, at the last trade clamped inside the touch (the mid if it never
    traded); a one-sided book at the last trade clamped to the live side,
    max(last, bid) with only a bid and min(last, ask) with only an offer; an
    empty book at the last trade. Until 2026-10-01 the empty ask's $1.00 was
    averaged in: a stray 5c bid under a 97c last trade
    (KXDDCOLDBREW-26OCT02-T4.45, settled YES) read 52.5c."""
    has_bid, has_ask = 0.0 < bid < 1.0, 0.0 < ask < 1.0
    if has_bid and has_ask:
        if (last > 0.0 and MARK_WIDE_SPREAD_CENTS > 0
                and round(100.0 * (ask - bid), 6) >= MARK_WIDE_SPREAD_CENTS):
            return min(max(last, bid), ask)
        return (bid + ask) / 2.0
    if not last > 0.0:
        return None
    if has_bid:
        return max(last, bid)
    if has_ask:
        return min(last, ask)
    return last


def event_markets(client, event_ticker: str) -> dict:
    """ticker -> the market as GET /markets returns it, for one event ({}
    when the read fails)."""
    try:
        resp = client.get_markets(event_ticker=event_ticker, limit=200)
    except Exception as e:
        log(f"! quotes for {event_ticker} failed: {e}")
        return {}
    return {m["ticker"]: m for m in resp.get("markets") or [] if m.get("ticker")}


def mids_of(markets: dict) -> dict:
    out = {}
    for t, m in markets.items():
        mk = yes_mark(_f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars")),
                      _f(m.get("last_price_dollars")))
        if mk is not None:
            out[t] = mk
    return out


def market_mids(client, event_ticker: str) -> dict:
    """ticker -> YES mark in dollars (yes_mark: the bid/ask mid of a
    two-sided book, else the last trade clamped inside a 50c+ book or to
    the live side of a one-sided one)."""
    return mids_of(event_markets(client, event_ticker))


# THE MARK BASIS (Jack 2026-12-06: "for crypto -- yes switch to last trade").
# Open positions are valued at each market's last trade, Kalshi's own
# valuation, as the portfolio email (10/22, "Everything last trade") and the
# IMM dashboard (11/09) value them; a market with no trade on record keeps
# the mid rule's mark. Until then this email marked at the bots' mid
# (yes_mark), and on the thin monthly books the two emails' crypto days
# parted: on 12/06 the portfolio email's Crypto line read +146.26 and this
# email's d/d -4.29, $149.38 of the gap the same open book priced two ways
# (an 18c-wide ETH-MIN 1250 book's 80c mid against a 70c last trade; a
# 6-hour-old 42c DOGE-MIN print over a 20/28c book). Every run prices the
# book both ways (event_pnl's u_key(basis) keys) and the histories keep both,
# so a day always compares like with like (day_basis): the first morning
# after the mid-only mornings reports at the mid and keeps both, the next one
# reports at the last trade. CMM_DIGEST_MARK_BASIS=mid restores the mids.
BASES = ("last", "mid")
BASIS_WORDS = {"last": "Kalshi's last trade", "mid": "the bots' mid"}
MARK_BASIS = os.environ.get("CMM_DIGEST_MARK_BASIS", "last").strip().lower()
if MARK_BASIS not in BASES:
    MARK_BASIS = "last"


def other_basis(basis: str) -> str:
    return "mid" if basis == "last" else "last"


def u_key(basis: str) -> str:
    """event_pnl's / collect_rows's key for the unrealized on one basis."""
    return f"unrealized_{basis}"


SUM_KEYS = ("realized", "fees", "unrealized", "net_pos", "exposure") + tuple(u_key(b) for b in BASES)


def last_mark(bid: float, ask: float, last: float):
    """The YES mark ($) at the market's last trade (MARK_BASIS); a market
    with no trade on record keeps yes_mark's mark, None when that has no
    price either -- the portfolio email's last_marks rule."""
    return last if last > 0.0 else yes_mark(bid, ask, last)


def lasts_of(markets: dict) -> dict:
    out = {}
    for t, m in markets.items():
        mk = last_mark(_f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars")),
                       _f(m.get("last_price_dollars")))
        if mk is not None:
            out[t] = mk
    return out


def event_pnl(client, event_ticker: str, basis: str = None) -> dict:
    """Realized/unrealized P&L, net position, and $ exposure for one event,
    and its legs: [(market, position)] for every market held (position > 0
    YES, < 0 NO), which book_direction reprices. "unrealized" is on `basis`
    (MARK_BASIS unless given); u_key(b) has it on each basis b of BASES."""
    basis = basis or MARK_BASIS
    out = dict.fromkeys(SUM_KEYS, 0.0)
    out.update({"ok": True, "legs": []})
    try:
        resp = client.get_positions(event_ticker=event_ticker, limit=200)
    except Exception as e:
        log(f"! positions for {event_ticker} failed: {e}")
        out["ok"] = False
        return out
    for ev in resp.get("event_positions") or []:
        if ev.get("event_ticker") == event_ticker:
            out["realized"] = _f(ev.get("realized_pnl_dollars"))
            out["fees"] = _f(ev.get("fees_paid_dollars"))
            out["exposure"] = _f(ev.get("event_exposure_dollars"))
    mps = [p for p in (resp.get("market_positions") or []) if abs(_f(p.get("position"))) > 0.01]
    if mps:
        markets = event_markets(client, event_ticker)
        marks = {"mid": mids_of(markets), "last": lasts_of(markets)}
        for p in mps:
            pos = _f(p.get("position"))
            out["net_pos"] += pos
            out["legs"].append((markets.get(p.get("ticker")) or {"ticker": p.get("ticker")}, pos))
            for b in BASES:
                mk = marks[b].get(p.get("ticker"))
                if mk is None:
                    continue   # no quote (e.g. settling): leave that leg unmarked
                value = pos * mk if pos > 0 else -pos * (1.0 - mk)
                out[u_key(b)] += value - _f(p.get("market_exposure_dollars"))
    out["unrealized"] = out[u_key(basis)]
    return out


WEEKLY_STATUS_DIR = os.environ.get(
    "CUD_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\crypto-updown")
ANNUAL_STATUS_DIR = os.environ.get(
    "CAY_STATUS_DIR", r"C:\Users\jackd\Documents\KL\run-logs\crypto-annual")

# One {date: {fleet/monthly/weekly/daily/annual/cumulative/cum_archive: P&L$}}
# entry per SENT digest (written by main() next to the sent-marker, never by
# --test or ad-hoc builds), so the next morning can show day-over-day deltas;
# cumulative_snap decides the two cumulative keys. From 12/07 an entry also
# says which basis its numbers are on ("basis"; none = the bots' mid) and
# keeps the same numbers on the other one ("alt": {"basis", ...}).
PNL_HISTORY_PATH = os.path.join(STATUS_DIR, "digest_pnl_history.json")


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def entry_basis(entry) -> str:
    """The basis a history entry's own numbers are on: "mid" for every entry
    kept before the switch (they carry no "basis")."""
    return (entry or {}).get("basis") or "mid"


def entry_on(entry, basis: str, key: str = None):
    """A history entry's numbers on `basis` -- its own, or its "alt" when
    that is on `basis` -- or None when it kept none on it. key picks one
    part of them (a cells entry's "cells")."""
    if not entry:
        return None
    got = entry
    if entry_basis(entry) != basis:
        got = entry.get("alt") or {}
        if got.get("basis") != basis:
            return None
    return got.get(key) if key else got


def day_basis(hist: dict, today_ct) -> str:
    """The basis this morning reports on: MARK_BASIS, unless the digest it
    compares with (the newest entry before today) kept no numbers on it --
    then that digest's own basis, so no d/d reads a change of basis as a
    day's move. The first morning after the mid-only mornings is one: it
    reports at the mid and keeps both; the next reports at the last trade."""
    prior = [d for d in hist if d < str(today_ct)]
    if not prior:
        return MARK_BASIS
    base = hist[max(prior)]
    return MARK_BASIS if entry_on(base, MARK_BASIS) is not None else entry_basis(base)


def load_pnl_history() -> dict:
    try:
        with open(PNL_HISTORY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _rounded(d: dict) -> dict:
    return {k: (round(v, 2) if _is_num(v) else _rounded(v) if isinstance(v, dict) else v)
            for k, v in d.items()}


def record_pnl_history(today_ct, snap: dict) -> None:
    hist = load_pnl_history()
    hist[str(today_ct)] = _rounded(snap)
    tmp = PNL_HISTORY_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(hist, f, indent=0, sort_keys=True)
    os.replace(tmp, PNL_HISTORY_PATH)


def pnl_deltas(today_ct, snap: dict) -> tuple:
    """(label, {key -> today - baseline}) against the newest history entry
    BEFORE today, on this morning's basis (snap["basis"], else the mid):
    label "d/d" when that entry is yesterday's, "vs YYYY-MM-DD" when the
    digest skipped days (standby mornings), (None, {}) when there is no
    usable baseline yet -- an entry with no numbers on this basis is none.
    Keys missing from the baseline entry (sections that postdate it) simply
    get no delta."""
    hist = load_pnl_history()
    prior = [d for d in hist if d < str(today_ct)]
    if not prior:
        return None, {}
    base_day = max(prior)
    base = entry_on(hist[base_day], snap.get("basis") or "mid")
    if base is None:
        return None, {}
    label = ("d/d" if base_day == str(today_ct - timedelta(days=1))
             else f"vs {base_day}")
    return label, {k: v - _f(base[k]) for k, v in snap.items()
                   if _is_num(v) and k in base and _is_num(base[k])}


def fleet_health(status_dir: str = STATUS_DIR, label: str = "Bots") -> str:
    """One line: only problems (stale bots, error counts from stored summaries,
    an active cash guard, more refused than accepted orders yesterday)."""
    problems = []
    errs = 0
    seen = 0
    now = datetime.now(timezone.utc)
    for path in sorted(glob.glob(os.path.join(status_dir, "status_*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            continue
        seen += 1
        name = st.get("market", os.path.basename(path))
        try:
            age_min = (now - datetime.strptime(st.get("updated_at", ""), "%Y-%m-%dT%H:%M:%SZ")
                       .replace(tzinfo=timezone.utc)).total_seconds() / 60.0
        except ValueError:
            age_min = float("inf")
        if age_min > STALE_AFTER_MINUTES:
            problems.append(f"{name} STALE since {st.get('updated_at', '?')}")
        body = st.get("summary_body") or ""
        m = re.search(r"errs (\d+)", body)
        if m:
            errs += int(m.group(1))
        guard = st.get("cash_guard")
        if guard:
            problems.append(f"{name} CASH GUARD since {guard.get('since', '?')}")
        rej = re.search(r"rej (\d+)", body)
        placed = re.search(r"placed (\d+)", body)
        n_rej, n_placed = (int(rej.group(1)) if rej else 0), (int(placed.group(1)) if placed else 0)
        if n_rej >= REJECTS_FLAG_MIN and n_rej > n_placed:
            problems.append(f"{name} {n_rej} orders refused vs {n_placed} accepted")
    line = f"{label}: {seen - len([p for p in problems if 'STALE' in p])}/{seen} alive, " \
           f"{errs} errors in yesterday's summaries"
    if problems:
        line += " | " + "; ".join(problems)
    return line


def _pnl_span(v: float, decimals: int = 2) -> str:
    color = "#0a7a2f" if v > 0.005 else ("#c0392b" if v < -0.005 else "#777")
    return f'<span style="color:{color}">{v:+,.{decimals}f}</span>'


TD = 'padding:5px 12px;border:1px solid #ddd;text-align:right;'
TDL = 'padding:5px 12px;border:1px solid #ddd;text-align:left;'


def fleet_entries(status_dir: str) -> list:
    """[(asset, [event_tickers])] for a discovery-based fleet (updown,
    annual), read from its bots' own heartbeats (their events are DISCOVERED,
    not computed, so the status files are the source of truth for what each
    bot is trading). A stale heartbeat still names the right event most of the
    day; staleness itself is flagged by that fleet's health line, not here."""
    entries = []
    for path in sorted(glob.glob(os.path.join(status_dir, "status_*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            continue
        evs = [e.get("ticker") for e in (st.get("events") or []) if e.get("ticker")]
        entries.append((st.get("market", os.path.basename(path)), evs))
    return entries


# ---------------------------------------------------------------------------
# Cumulative-by-tenor classification (the bottom table, Jack 2026-08-14)
# ---------------------------------------------------------------------------
from crypto_annual_mm import annual_series_for as _annual_series_for  # noqa: E402
import crypto_annual_mm as _ca  # noqa: E402  (the bots' own pricing, for book_direction)
import crypto_risk as _risk  # noqa: E402  (the fleet risk gate's scenarios, limits and pricing)
import crypto_touch_mm as _mm  # noqa: E402
import crypto_updown_mm as _ud  # noqa: E402

MONTHLY_SERIES = {cfg.series for cfg in MARKETS.values()}          # KX*MAXMON/MINMON
UPDOWN_SERIES = {f"KX{cfg.asset}D" for cfg in MARKETS.values()}    # KX*D
ANNUAL_SERIES = set()
for _cfg in MARKETS.values():
    if _cfg.direction == "max":
        ANNUAL_SERIES.update(_annual_series_for(_cfg.asset))       # MAXY/MINY/Y

# series -> row label, matching what each section calls its rows: monthlies
# are "BTC-MIN"/"BTC-MAX", updown and annual are just the asset.
SERIES_LABEL = {}
for _cfg in MARKETS.values():
    SERIES_LABEL[_cfg.series] = _cfg.key
    SERIES_LABEL[f"KX{_cfg.asset}D"] = _cfg.asset
    if _cfg.direction == "max":
        for _s in _annual_series_for(_cfg.asset):
            SERIES_LABEL[_s] = _cfg.asset


# series -> (asset, family) for the by-token table (Jack 2026-08-22);
# families: high/low (the monthly one-touch "how high"/"how low" split),
# annual (MAXY+MINY+Y together), updown (KX*D — tenor resolved per ticker
# into daily/weekly/hourly).
SERIES_TOKEN_FAMILY = {}
for _cfg in MARKETS.values():
    SERIES_TOKEN_FAMILY[_cfg.series] = (
        _cfg.asset, "high" if _cfg.direction == "max" else "low")
    if _cfg.direction == "max":
        SERIES_TOKEN_FAMILY[f"KX{_cfg.asset}D"] = (_cfg.asset, "updown")
        for _s in _annual_series_for(_cfg.asset):
            SERIES_TOKEN_FAMILY[_s] = (_cfg.asset, "annual")


def _crypto_token_family(ticker: str):
    """(asset, family) for a crypto-fleet market ticker, else None; family
    is 'daily'/'weekly'/'hourly'/'annual'/'high'/'low'. KX*D tenor is
    recovered from the EVENT segment: 5pm-ET closes (hour field '17') are
    weekly on Fridays and daily otherwise; any other hour is an hourly
    market (never quoted by the fleet — manual trades land there).
    Unparseable segments classify as None, not guessed."""
    hit = SERIES_TOKEN_FAMILY.get((ticker or "").split("-", 1)[0])
    if hit is None:
        return None
    asset, family = hit
    if family != "updown":
        return asset, family
    parts = ticker.split("-")
    if len(parts) < 2 or len(parts[1]) < 9:
        return None
    date_part, hour = parts[1][:7], parts[1][7:9]
    if hour != "17":
        return asset, "hourly"
    try:
        close_day = datetime.strptime(date_part, "%y%b%d")
    except ValueError:
        return None
    return asset, ("weekly" if close_day.weekday() == 4 else "daily")


def _crypto_family(ticker: str):
    """Tenor-table view of _crypto_token_family: high+low fold to 'monthly'."""
    hit = _crypto_token_family(ticker)
    if hit is None:
        return None
    return "monthly" if hit[1] in ("high", "low") else hit[1]


def _settlement_pnl(s: dict) -> float:
    """Net P&L of one settlement record: payout on the WINNING side's traded
    count minus ALL money spent on both sides.

    NOT `revenue` — that field is the gross payout on the net held position
    (never negative, never cost-adjusted; summing it inflated the first
    version of this table ~4x, caught by Jack 2026-08-14). The payout-cost
    form is validated against the KXHIGH ground-truth recipe: it reproduces
    the independently-verified monthly sums (Mar -408 / Apr +1,124 / May
    -634 / Jun -1,706 / Jul +1,944) from the same records. Results other
    than yes/no (voids/refunds) fall back to revenue, which for a refund IS
    the money returned."""
    yes_n = _f(s.get("yes_count_fp") or s.get("yes_count"))
    no_n = _f(s.get("no_count_fp") or s.get("no_count"))
    res = s.get("market_result")
    if res == "yes":
        payout = yes_n
    elif res == "no":
        payout = no_n
    else:
        payout = _f(s.get("revenue")) / 100.0
    return payout - _f(s.get("yes_total_cost_dollars")) - _f(s.get("no_total_cost_dollars"))


def _settle_dt(s: dict) -> datetime:
    try:
        dt = datetime.fromisoformat(
            (s.get("settled_time") or "").replace("Z", "+00:00"))
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=timezone.utc)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# Kalshi's settlements API serves only ~66 days (2026-10-08: earliest record
# 2026-08-03T00:20Z). run_dashboards.ps1 merges every daily pull into this
# append-only archive (merge_kalshi_archive.py, one row per ticker), so the
# settled markets the API has dropped are still on disk here.
SETTLEMENTS_ARCHIVE_PATH = os.environ.get(
    "CMM_SETTLEMENTS_ARCHIVE",
    r"C:\Users\jackd\Documents\KL\Kalshi-Settlements-archive.csv")


def archive_settlements(path: str) -> dict:
    """ticker -> (settled datetime, net P&L $) for every crypto-fleet market
    in the settlements archive. Raises when the file is missing, unreadable,
    or holds no settlement rows at all.

    Rows are merge_kalshi_archive.py's format: Yes_/No_Contracts_Owned are
    FLOORED counts, the *_Average_Price_In_Cents columns hold DOLLARS (2dp),
    Result is yes/no, Original_Date is the settled time. P&L is
    _settlement_pnl's payout - cost: the winning side's count minus
    (yes_n * yes_avg + no_n * no_avg). NOT Profit_In_Dollars:
    fetch_settlements_csv.py writes `revenue` (the gross payout) there,
    while normalized website-export rows carry net profit. A row with any
    other result (a void) is skipped: Profit_In_Dollars is its only payout
    figure, and a refund nets to ~0 anyway.

    The floored counts make this a little LOWER than the API's figure for
    the same ticker: a fractional winning position loses its fraction. On
    2026-10-08 the 1,176 crypto tickers in both sources summed $84.18 lower
    here (-$91.41 from floored payouts, +$7.23 from the 2dp averages), so
    the cumulative still drifts down by about that much as they age out of
    the API over the next ~66 days, at most ~$15 for any one settle day."""
    out = {}
    n_rows = 0
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["type"] != "Settlement":
                continue
            n_rows += 1
            ticker = r["Market_Ticker"] or ""
            res = (r["Result"] or "").strip().lower()
            if ticker in out or res not in ("yes", "no") \
                    or _crypto_token_family(ticker) is None:
                continue
            yes_n = float(r["Yes_Contracts_Owned"] or 0)
            no_n = float(r["No_Contracts_Owned"] or 0)
            cost = (yes_n * float(r["Yes_Contracts_Average_Price_In_Cents"] or 0)
                    + no_n * float(r["No_Contracts_Average_Price_In_Cents"] or 0))
            out[ticker] = (_settle_dt({"settled_time": r["Original_Date"]}),
                           (yes_n if res == "yes" else no_n) - cost)
    if not n_rows:
        raise ValueError(f"no settlement rows in {path}")
    return out


def cumulative_family_realized(client, archive_path: str = None) -> tuple:
    """(family -> all-time realized $, settlement record tuples
    (dt, family, label, event, pnl) for settled_in, (asset, family6) ->
    all-time realized $,
    archive info) for the crypto fleets — family6 keeps high/low separate
    for the by-token table; archive info is {"n", "pnl", "error"}: how many
    aged-out tickers the archive filled in and their P&L, or why it could
    not be read.

    Settled history comes from the settlements API — the positions endpoint
    AGES OUT settled records (verified 2026-08-14: zero July monthlies remain
    there), and settlements are the source the KXHIGH ground-truth recipe
    trusts — scored per record by _settlement_pnl (see its docstring for why
    NOT `revenue`). But settlements age out too: the API now serves only
    ~66 days (2026-10-08: earliest record 2026-08-03T00:20Z), so the July
    monthly's 67 tickers (+566.27) silently left the 10/08 headline (-539.11
    d/d while the open fleet rose +44.80). Crypto tickers the sweep no
    longer returns are therefore filled in from the local archive
    (SETTLEMENTS_ARCHIVE_PATH, scored by archive_settlements); a ticker in
    both keeps its API record. A missing or unreadable archive leaves the
    API window alone, as before, with the reason in info["error"].
    Round-trip realized on STILL-OPEN markets is added from unsettled
    positions. Round trips on markets that later settled are the one blind
    spot (neither source keeps them); these fleets are hold-to-settle-
    dominant, so the miss is small — but this is a measured number with
    that stated edge, not a model."""
    fams = {}
    toks = {}
    recs = []
    api_tickers = set()

    def _tally(ticker, pnl):
        hit = _crypto_token_family(ticker)
        if hit is None:
            return None
        fam = "monthly" if hit[1] in ("high", "low") else hit[1]
        fams[fam] = fams.get(fam, 0.0) + pnl
        toks[hit] = toks.get(hit, 0.0) + pnl
        return fam

    def _settled(ticker, dt, pnl):
        fam = _tally(ticker, pnl)
        if fam:
            series = ticker.split("-", 1)[0]
            recs.append((dt, fam, SERIES_LABEL.get(series, series),
                         ticker.rsplit("-", 1)[0], pnl))
        return fam

    cursor = None
    for _page in range(500):
        kw = {"limit": 200}
        if cursor:
            kw["cursor"] = cursor
        resp = client.get_portfolio_settlements(**kw)
        batch = resp.get("settlements") or []
        for s in batch:
            ticker = s.get("ticker") or ""
            api_tickers.add(ticker)
            _settled(ticker, _settle_dt(s), _settlement_pnl(s))
        cursor = resp.get("cursor")
        if not cursor or not batch:
            break
    arch = {"n": 0, "pnl": 0.0, "error": None}
    try:
        archived = archive_settlements(archive_path or SETTLEMENTS_ARCHIVE_PATH)
    except Exception as e:
        arch["error"] = f"{type(e).__name__}: {e}"
        log(f"! settlements archive unreadable, cumulative = API window only: "
            f"{arch['error']}")
        archived = {}
    for ticker, (dt, pnl) in archived.items():
        if ticker not in api_tickers and _settled(ticker, dt, pnl):
            arch["n"] += 1
            arch["pnl"] += pnl
    cursor = None
    for _page in range(50):
        kw = {"limit": 200, "settlement_status": "unsettled"}
        if cursor:
            kw["cursor"] = cursor
        resp = client.get_positions(**kw)
        batch = resp.get("market_positions") or []
        for p in batch:
            _tally(p.get("ticker") or "", _f(p.get("realized_pnl_dollars")))
        cursor = resp.get("cursor")
        if not cursor or not batch:
            break
    return fams, recs, toks, arch


CUM_FOOTNOTE = ("realized = settled history (Kalshi settlements API, ~66 days, "
                "plus Kalshi-Settlements-archive.csv for markets older than that) "
                "+ open-market round-trips, account-level (manual fills on these "
                "series included); unrealized = the sections above")


def archive_clause(arch) -> str:
    """CUM_FOOTNOTE's live tail: what the archive filled in this morning, or
    that it could not be read ('' when the sweep itself failed)."""
    if not arch:
        return ""
    if arch["error"]:
        return "; archive UNREADABLE this morning: settled history = the API window only"
    return (f"; the archive filled in {arch['n']} aged-out market"
            f"{'s' if arch['n'] != 1 else ''}, {arch['pnl']:+,.2f}")


def cumulative_snap(cum_total, arch) -> dict:
    """The headline's history keys (Jack 9/5), {} when there is nothing
    comparable to record. A morning the archive can't be read totals only
    the API's ~66 days: recorded, both its d/d and the next morning's
    (against it) would swing by every aged-out dollar, so that morning
    shows the total with a warning, no d/d, and keeps it out of the
    history. cum_archive is the archive's share of the total."""
    if cum_total is None or not arch or arch["error"]:
        return {}
    return {"cumulative": cum_total, "cum_archive": arch["pnl"]}


# ---- cumulative P&L by TOKEN (Jack 2026-08-22) ----------------------------
TOKEN_FAMS = ("daily", "weekly", "annual", "high", "low")   # disjoint P&L
TOKEN_COLS = ("daily", "weekly", "monthly", "annual", "high", "low")
TOKEN_FOOTNOTE = ("cells = all-time realized + current unrealized; "
                  "MONTHLY = HIGH + LOW, the monthly one-touch families; "
                  "a token's P&L column also counts hourly-close scraps "
                  "that have no column of their own")


def _token_matrix(cum_tok, unreal_tok):
    """[(asset, row_total, {family: pnl})] sorted best row first. Cell =
    all-time realized + current unrealized; MONTHLY is the display sum of
    high+low (excluded from the row total, which already counts both); the
    row total additionally carries 'hourly' amounts (manual scraps) that
    get no column."""
    keys = set(cum_tok) | set(unreal_tok)
    assets = sorted({a for a, _fam in keys})
    rows = []
    for a in assets:
        cells = {f: cum_tok.get((a, f), 0.0) + unreal_tok.get((a, f), 0.0)
                 for f in TOKEN_FAMS}
        total = (sum(cells.values())
                 + cum_tok.get((a, "hourly"), 0.0)
                 + unreal_tok.get((a, "hourly"), 0.0))
        cells["monthly"] = cells["high"] + cells["low"]
        rows.append((a, total, cells))
    rows.sort(key=lambda r: -r[1])
    return rows


def cumulative_token_text(cum_tok, unreal_tok) -> list:
    lines = ["== CUMULATIVE P&L by token (all-time) ==",
             f"{'TOKEN':6s} {'P&L$':>9s} " + " ".join(
                 f"{c.upper():>8s}" for c in TOKEN_COLS)]
    col_tot = {f: 0.0 for f in TOKEN_COLS}
    grand = 0.0
    for a, total, cells in _token_matrix(cum_tok, unreal_tok):
        grand += total
        for f in TOKEN_COLS:
            col_tot[f] += cells[f]
        lines.append(f"{a:6s} {total:>+9.2f} " + " ".join(
            f"{cells[f]:>+8.2f}" for f in TOKEN_COLS))
    lines.append(f"{'TOTAL':6s} {grand:>+9.2f} " + " ".join(
        f"{col_tot[f]:>+8.2f}" for f in TOKEN_COLS))
    lines.append(f"({TOKEN_FOOTNOTE})")
    return lines


def cumulative_token_html(cum_tok, unreal_tok) -> list:
    h = ['<div style="font-size:15px;font-weight:600;margin:14px 0 2px">'
         'Cumulative P&amp;L by token (all-time)</div>',
         '<table style="border-collapse:collapse">',
         f'<tr style="background:#f0f0f0;font-weight:600">'
         f'<td style="{TDL}">TOKEN</td><td style="{TD}">P&amp;L$</td>'
         + "".join(f'<td style="{TD}">{c.upper()}</td>' for c in TOKEN_COLS)
         + '</tr>']
    col_tot = {f: 0.0 for f in TOKEN_COLS}
    grand = 0.0
    for i, (a, total, cells) in enumerate(_token_matrix(cum_tok, unreal_tok)):
        grand += total
        bg = "#fafafa" if i % 2 else "#fff"
        row = [f'<tr style="background:{bg}"><td style="{TDL}">{a}</td>'
               f'<td style="{TD};font-weight:600">{_pnl_span(total)}</td>']
        for f in TOKEN_COLS:
            col_tot[f] += cells[f]
            row.append(f'<td style="{TD}">{_pnl_span(cells[f])}</td>')
        h.append("".join(row) + '</tr>')
    h.append(f'<tr style="background:#f0f0f0;font-weight:700">'
             f'<td style="{TDL}">TOTAL</td><td style="{TD}">{_pnl_span(grand)}</td>'
             + "".join(f'<td style="{TD}">{_pnl_span(col_tot[f])}</td>'
                       for f in TOKEN_COLS)
             + '</tr>')
    h.append('</table>')
    h.append(f'<div style="color:#888;font-size:12px;margin-top:6px">'
             f'{TOKEN_FOOTNOTE}</div>')
    return h


# fam6 families each tenor row folds together
TENOR_ROW_FAMS = {"daily": ("daily",), "weekly": ("weekly",),
                  "monthly": ("high", "low"), "annual": ("annual",),
                  "hourly": ("hourly",)}


def _tenor_rows(cum):
    rows = ["daily", "weekly", "monthly", "annual"]
    if abs(cum.get("hourly", 0.0)) > 0.005:
        rows.append("hourly")
    return rows


def _tenor_token_cell(fam, asset, cum_tok, unreal_tok):
    """This token's realized+unrealized on one tenor row (monthly = high+low)."""
    return sum(cum_tok.get((asset, f), 0.0) + unreal_tok.get((asset, f), 0.0)
               for f in TENOR_ROW_FAMS[fam])


def _token_order(cum_tok, unreal_tok):
    """Same best-to-worst order the by-token table uses."""
    return [a for a, _tot, _cells in _token_matrix(cum_tok, unreal_tok)]


def cumulative_text(cum, unreal_by, cum_tok, unreal_tok, arch=None) -> list:
    tokens = _token_order(cum_tok, unreal_tok)
    lines = ["== CUMULATIVE P&L by tenor (all-time) ==",
             f"{'TENOR':9s} {'REAL$':>9s} {'UNREAL$':>9s} {'TOTAL$':>9s} "
             + " ".join(f"{t:>8s}" for t in tokens)]
    tot_r = tot_u = 0.0
    col_tot = {t: 0.0 for t in tokens}
    for fam in _tenor_rows(cum):
        r = cum.get(fam, 0.0)
        u = unreal_by.get(fam, 0.0)
        tot_r += r
        tot_u += u
        cells = []
        for t in tokens:
            v = _tenor_token_cell(fam, t, cum_tok, unreal_tok)
            col_tot[t] += v
            cells.append(f"{v:>+8.2f}")
        lines.append(f"{fam:9s} {r:>+9.2f} {u:>+9.2f} {r + u:>+9.2f} "
                     + " ".join(cells))
    lines.append(f"{'TOTAL':9s} {tot_r:>+9.2f} {tot_u:>+9.2f} "
                 f"{tot_r + tot_u:>+9.2f} "
                 + " ".join(f"{col_tot[t]:>+8.2f}" for t in tokens))
    lines.append(f"({CUM_FOOTNOTE}{archive_clause(arch)}; token columns = "
                 f"that token's realized+unrealized on the row's tenor)")
    return lines


def cumulative_html(cum, unreal_by, cum_tok, unreal_tok, arch=None) -> list:
    tokens = _token_order(cum_tok, unreal_tok)
    h = ['<div style="font-size:15px;font-weight:600;margin:14px 0 2px">'
         'Cumulative P&amp;L by tenor (all-time)</div>',
         '<table style="border-collapse:collapse">',
         f'<tr style="background:#f0f0f0;font-weight:600">'
         f'<td style="{TDL}">TENOR</td><td style="{TD}">REAL$</td>'
         f'<td style="{TD}">UNREAL$</td><td style="{TD}">TOTAL$</td>'
         + "".join(f'<td style="{TD}">{t}</td>' for t in tokens) + '</tr>']
    tot_r = tot_u = 0.0
    col_tot = {t: 0.0 for t in tokens}
    for i, fam in enumerate(_tenor_rows(cum)):
        r = cum.get(fam, 0.0)
        u = unreal_by.get(fam, 0.0)
        tot_r += r
        tot_u += u
        bg = "#fafafa" if i % 2 else "#fff"
        row = [f'<tr style="background:{bg}"><td style="{TDL}">{fam}</td>'
               f'<td style="{TD}">{_pnl_span(r)}</td>'
               f'<td style="{TD}">{_pnl_span(u)}</td>'
               f'<td style="{TD};font-weight:600">{_pnl_span(r + u)}</td>']
        for t in tokens:
            v = _tenor_token_cell(fam, t, cum_tok, unreal_tok)
            col_tot[t] += v
            row.append(f'<td style="{TD}">{_pnl_span(v)}</td>')
        h.append("".join(row) + '</tr>')
    h.append(f'<tr style="background:#f0f0f0;font-weight:700">'
             f'<td style="{TDL}">TOTAL</td><td style="{TD}">{_pnl_span(tot_r)}</td>'
             f'<td style="{TD}">{_pnl_span(tot_u)}</td>'
             f'<td style="{TD}">{_pnl_span(tot_r + tot_u)}</td>'
             + "".join(f'<td style="{TD}">{_pnl_span(col_tot[t])}</td>'
                       for t in tokens) + '</tr>')
    h.append('</table>')
    h.append(f'<div style="color:#888;font-size:12px;margin-top:6px">'
             f'{CUM_FOOTNOTE}{html_escape(archive_clause(arch))}; token '
             f'columns = that token&#39;s realized+unrealized on the row&#39;s '
             f'tenor</div>')
    return h


# ---- what drove P&L: the past day and the past week (Jack 2026-11-30) -----
# The by-token table's cells (all-time realized + current unrealized, one per
# token x family) are kept per SENT digest in digest_cells_history.json, next
# to digest_pnl_history.json. A cell's change since an earlier digest is what
# that token's family made or lost in between, marked to market; the cells
# sum to the cumulative headline, so the changes sum to its d/d. The history
# was backfilled 2026-11-30 from the bodies in digest-task.log
# (backfill_cells_history), so the week view works from the first email.
CELLS_HISTORY_PATH = os.path.join(STATUS_DIR, "digest_cells_history.json")
DIGEST_LOG_PATH = os.path.join(STATUS_DIR, "digest-task.log")
CELL_FAMS = TOKEN_FAMS + ("hourly",)
CELL_WORDS = {"daily": "daily", "weekly": "weekly", "annual": "annual", "hourly": "hourly"}
DRIVERS_TOP = 6           # each window's biggest movers; the rest fold into one row
DRIVER_MIN = 1.0          # a move under $1 is never named as a driver
WEEK_DAYS = 7


def cell_key(asset: str, fam: str) -> str:
    return f"{asset}|{fam}"


def cell_label(key: str) -> str:
    """'BTC|low' -> 'BTC-MIN monthly' (the monthly section's own row name),
    'BTC|weekly' -> 'BTC weekly'."""
    asset, fam = key.split("|", 1)
    if fam in ("high", "low"):
        return f"{asset}-{'MAX' if fam == 'high' else 'MIN'} monthly"
    return f"{asset} {CELL_WORDS.get(fam, fam)}"


def token_cells(cum_tok, unreal_tok) -> dict:
    """{'BTC|high': realized + unrealized $} over every token and family the
    by-token table shows, plus each token's hourly scraps when not ~0: the
    same numbers as that table, so they sum to its TOTAL (the headline)."""
    out = {}
    for asset in sorted({a for a, _f in set(cum_tok) | set(unreal_tok)}):
        for fam in CELL_FAMS:
            v = cum_tok.get((asset, fam), 0.0) + unreal_tok.get((asset, fam), 0.0)
            if fam != "hourly" or abs(v) > 0.005:
                out[cell_key(asset, fam)] = v
    return out


def load_cells_history(path: str = None) -> dict:
    try:
        with open(path or CELLS_HISTORY_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def record_cells_history(today_ct, cells: dict, at: datetime, path: str = None,
                         basis: str = None, alt: dict = None) -> None:
    """Keeps a sent morning's cells under its date: on `basis` (kept as
    "basis" when given; none = the bots' mid), and on the other basis too
    when alt ({"basis", "cells"}) is given, as entry_on reads them."""
    path = path or CELLS_HISTORY_PATH
    hist = load_cells_history(path)
    entry = {"at": at.astimezone(timezone.utc).isoformat(timespec="seconds"),
             "cells": {k: round(v, 2) for k, v in cells.items()}}
    if basis:
        entry["basis"] = basis
    if alt:
        entry["alt"] = {"basis": alt["basis"],
                        "cells": {k: round(v, 2) for k, v in alt["cells"].items()}}
    hist[str(today_ct)] = entry
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(hist, f, indent=0, sort_keys=True)
    os.replace(tmp, path)


def cells_base(hist: dict, today_ct, days: int):
    """(day, entry) of the digest a window measures from: the newest one
    before today for the past day, the newest on or before today - 7 days
    for the past week; (None, None) when the history has none."""
    edge = str(today_ct) if days <= 1 else str(today_ct - timedelta(days=days - 1))
    prior = [d for d in hist if d < edge and (hist[d] or {}).get("cells")]
    if not prior:
        return None, None
    d = max(prior)
    return d, hist[d]


def cell_changes(now: dict, base: dict) -> dict:
    """{key: now - base} over every cell in either (a cell missing on one
    side counts as $0 there: a family that started or stopped)."""
    return {k: now.get(k, 0.0) - base.get(k, 0.0) for k in set(now) | set(base)}


def _parse_token_table(lines) -> dict:
    """Cells from one logged body's 'CUMULATIVE P&L by token' table rows
    ('BTC +621.65 -525.53 -5.14 +1144.50 +7.82 +689.80 +454.70'):
    daily / weekly / annual / high / low, and hourly = the row's P&L$ less
    those five (the scraps with no column)."""
    cols = ("daily", "weekly", "monthly", "annual", "high", "low")
    out = {}
    for ln in lines:
        parts = ln.split()
        if len(parts) != 8 or parts[0] == "TOTAL":
            continue
        try:
            vals = [float(x.replace(",", "")) for x in parts[1:]]
        except ValueError:
            continue
        total, cells = vals[0], dict(zip(cols, vals[1:]))
        asset = parts[0]
        for fam in TOKEN_FAMS:
            out[cell_key(asset, fam)] = cells[fam]
        hourly = total - sum(cells[f] for f in TOKEN_FAMS)
        if abs(hourly) > 0.005:
            out[cell_key(asset, "hourly")] = round(hourly, 2)
    return out


def backfill_cells_history(log_path: str = None, path: str = None,
                           pnl_hist: dict = None) -> list:
    """Fill digest_cells_history.json from the bodies digest-task.log keeps
    (every built digest logs its full text): for each day in
    digest_pnl_history.json (the SENT digests), the last logged body of that
    day whose CUMULATIVE line equals the recorded headline and whose token
    cells sum to it, to the cent. Days already in the history are left as
    they are. Returns the days added."""
    pnl_hist = load_pnl_history() if pnl_hist is None else pnl_hist
    hist = load_cells_history(path)
    found = {}
    with open(log_path or DIGEST_LOG_PATH, encoding="utf-8", errors="replace") as f:
        text = f.read()
    for block in re.split(r"\n(?=\S+ \S+Z digest body:\n)", text):
        m = re.match(r"(\S+ \S+)Z digest body:\nKalshi crypto MM \S+ (\d{4}-\d{2}-\d{2})", block)
        cm = re.search(r"^CUMULATIVE P&L \(all-time\): ([+-][\d,]+\.\d\d)", block, re.M)
        tm = re.search(r"^== CUMULATIVE P&L by token \(all-time\) ==\n.*\n((?:.+\n)+?)TOTAL",
                       block, re.M)
        if not (m and cm and tm):
            continue
        day, cum = m.group(2), float(cm.group(1).replace(",", ""))
        rec = pnl_hist.get(day) or {}
        cells = _parse_token_table(tm.group(1).splitlines())
        if (rec.get("cumulative") is None or abs(rec["cumulative"] - cum) > 0.005
                or abs(sum(cells.values()) - cum) > 0.05):
            continue
        at = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        found[day] = (at, cells, rec.get("basis"))
    added = []
    for day, (at, cells, basis) in sorted(found.items()):
        if day not in hist:
            hist[day] = {"at": at.isoformat(timespec="seconds"), "cells": cells,
                         "source": "digest-task.log"}
            if basis:         # the logged table is on the prices the morning reported on
                hist[day]["basis"] = basis
            added.append(day)
    if added:
        tmp = (path or CELLS_HISTORY_PATH) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(hist, f, indent=0, sort_keys=True)
        os.replace(tmp, path or CELLS_HISTORY_PATH)
    return added


def spot_moves(now_utc: datetime) -> dict:
    """{asset: (price, % over 24h, % over 7 days)} from the fleet's shared
    Kraken hourly-candle cache (the bots refresh it every few minutes; no
    network read here). An asset whose cache is missing, or whose newest
    candle is over 3h old, is left out."""
    out = {}
    seen = set()
    for cfg in MARKETS.values():
        if cfg.asset in seen:
            continue
        seen.add(cfg.asset)
        try:
            with open(_cache_path("ohlc60", cfg.kraken_pair), encoding="utf-8") as f:
                rows = sorted((int(r[0]), float(r[1])) for r in json.load(f))
        except (OSError, ValueError, TypeError, IndexError):
            continue
        now_ts = now_utc.timestamp()
        if not rows or now_ts - rows[-1][0] > 3 * 3600:
            continue
        last = rows[-1][1]

        def at(ts):
            older = [c for t, c in rows if t <= ts]
            return older[-1] if older else None
        day, week = at(rows[-1][0] - 86400), at(rows[-1][0] - 7 * 86400)
        out[cfg.asset] = (last, (last / day - 1) * 100 if day else None,
                          (last / week - 1) * 100 if week else None)
    return out


def settled_in(recs, since: datetime) -> dict:
    """{cell key: [(event, last settle dt, P&L $, strikes)]} for the settle
    records (cumulative_family_realized's) at or after `since`: one entry per
    event, its strikes summed -- a weekly or daily close settles every strike
    at once, a monthly or annual strike settles when it is touched."""
    out = {}
    for dt, _fam, _label, event, pnl in recs or ():
        if dt < since:
            continue
        hit = _crypto_token_family(event)
        if hit is None:
            continue
        evs = out.setdefault(cell_key(*hit), {})
        e = evs.setdefault(event, [dt, 0.0, 0])
        e[0], e[1], e[2] = max(e[0], dt), e[1] + pnl, e[2] + 1
    return {k: sorted(((ev, v[0], v[1], v[2]) for ev, v in evs.items()), key=lambda x: x[1])
            for k, evs in out.items()}


def _settle_note(key: str, items) -> str:
    """'settled: Fri Nov 27 close -25.22' / '2 strikes touched +40.00'."""
    fam = key.split("|", 1)[1]
    if fam in ("daily", "weekly", "hourly"):
        return "; ".join(f"{dt.astimezone(CT):%a %b} {dt.astimezone(CT).day} close settled "
                         f"{pnl:+,.2f}" for _ev, dt, pnl, _n in items)
    n = sum(x[3] for x in items)
    return f"{n} strike{'s' if n != 1 else ''} settled {sum(x[2] for x in items):+,.2f}"


def bridge_day(hist: dict, after: str, today_ct, basis: str, old: str):
    """The oldest digest after `after` and before today that kept its cells
    on both `basis` and `old` (the morning of a basis switch), or None."""
    for d in sorted(hist):
        if (after < d < str(today_ct) and entry_on(hist[d], basis, "cells") is not None
                and entry_on(hist[d], old, "cells") is not None):
            return d
    return None


def restated(base: dict, new: dict, old: dict) -> dict:
    """An older morning's numbers (base, on the old basis) carried onto the
    new one by a bridge morning's two pricings of its own book: base + new
    - old, key by key. Measured from it, a change is the bridge-to-today
    move on the new basis plus the base-to-bridge move on the old one: like
    with like on both legs, the switch's re-pricing in neither."""
    return {k: base.get(k, 0.0) + new.get(k, 0.0) - old.get(k, 0.0)
            for k in set(base) | set(new) | set(old)}


def drivers(cells: dict, hist: dict, today_ct, pnl_hist: dict = None, cum_now=None,
            basis: str = "mid", alt: dict = None) -> dict:
    """The two windows: {"day"|"week": {"base": day or None, "at": iso,
    "total": $, "moves": {key: $}, "basis": the prices the window ends on,
    "via": day or None, "note": what the label adds or None}} against
    cells_base's digests, on `basis` (the cells' own). A digest that kept
    no cells on it is restated through the oldest later digest that kept
    both bases (via: the switch morning), else the window runs on that
    digest's own basis with this morning's alt ({"basis", "cells", "cum"}:
    the same book priced the other way). The total is the headline's own
    change when both ends are known (so "All" equals the d/d to the cent;
    the cells are stored rounded), else the cells' sum."""
    pnl_hist = pnl_hist or {}

    def cum_on(day, b):
        return (entry_on(pnl_hist.get(day), b) or {}).get("cumulative")

    out = {}
    for name, days in (("day", 1), ("week", WEEK_DAYS)):
        base_day, entry = cells_base(hist, today_ct, days)
        if base_day is None:
            out[name] = {"base": None, "at": None, "total": None, "moves": {},
                         "basis": basis, "via": None, "note": None}
            continue
        now_cells, now_cum, b, via, note = cells, cum_now, basis, None, None
        base_cells, base_cum = entry_on(entry, b, "cells"), cum_on(base_day, b)
        if base_cells is None:
            old = entry_basis(entry)
            via = bridge_day(hist, base_day, today_ct, b, old)
            if via is not None:
                base_cells = restated(entry_on(entry, old, "cells"),
                                      entry_on(hist[via], b, "cells"),
                                      entry_on(hist[via], old, "cells"))
                cums = (cum_on(base_day, old), cum_on(via, b), cum_on(via, old))
                base_cum = None if None in cums else cums[0] + cums[1] - cums[2]
                v = datetime.strptime(via, "%Y-%m-%d").date()
                note = (f"at {BASIS_WORDS[old]} to the {v:%a %b} {v.day} digest, "
                        f"at {BASIS_WORDS[b]} after it")
            elif alt and alt.get("basis") == old:
                now_cells, now_cum, b = alt["cells"], alt.get("cum"), old
                base_cells, base_cum = entry_on(entry, old, "cells"), cum_on(base_day, old)
                note = f"at {BASIS_WORDS[old]}, the prices that digest kept"
            else:                 # a caller that priced only one way: as it kept it
                base_cells = entry.get("cells") or {}
                base_cum = (pnl_hist.get(base_day) or {}).get("cumulative")
                note = (f"{BASIS_WORDS[old]} then, {BASIS_WORDS[b]} now: "
                        f"the change of prices is in it")
        moves = cell_changes(now_cells, base_cells)
        total = (now_cum - base_cum if now_cum is not None and base_cum is not None
                 else sum(moves.values()))
        out[name] = {"base": base_day, "at": entry.get("at"), "total": total, "moves": moves,
                     "basis": b, "via": via, "note": note}
    return out


def driver_rows(drv: dict) -> list:
    """The cells that drove either window: each window's DRIVERS_TOP biggest
    moves of DRIVER_MIN or more, ordered by the past day's size, then the
    week's."""
    keep = set()
    for name in ("day", "week"):
        mv = drv[name]["moves"]
        keep |= {k for k in sorted(mv, key=lambda k: -abs(mv[k]))[:DRIVERS_TOP]
                 if abs(mv[k]) >= DRIVER_MIN}
    d, w = drv["day"]["moves"], drv["week"]["moves"]
    return sorted(keep, key=lambda k: (-abs(d.get(k, 0.0)), -abs(w.get(k, 0.0)), k))


def rest_total(win: dict, shown) -> float:
    """The window's total less the rows shown: every other cell, plus the
    cents the stored cells' rounding leaves against the headline."""
    if win["base"] is None:
        return None
    return win["total"] - sum(win["moves"].get(k, 0.0) for k in shown)


def _money(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}${abs(v):,.2f}"


def driver_sentence(win: dict, name=cell_label, money=_money) -> str:
    """'BTC-MIN monthly +$40.10 and XRP-MIN monthly +$20.00 led; ETH-MAX
    monthly -$15.00 the biggest drag.' The two biggest gains and losses of
    DRIVER_MIN or more; the HTML passes its own escaping and coloring."""
    mv = win["moves"]
    ups = sorted((k for k in mv if mv[k] >= DRIVER_MIN), key=lambda k: -mv[k])[:2]
    downs = sorted((k for k in mv if mv[k] <= -DRIVER_MIN), key=lambda k: mv[k])[:2]
    bits = []
    if ups:
        bits.append(" and ".join(f"{name(k)} {money(mv[k])}" for k in ups)
                    + (" led" if win["total"] >= 0 else " gained"))
    if downs:
        bits.append(" and ".join(f"{name(k)} {money(mv[k])}" for k in downs)
                    + (" the biggest drag" if len(downs) == 1 else " the biggest drags"))
    return "; ".join(bits) + "." if bits else f"nothing moved more than ${DRIVER_MIN:,.0f}."


def _window_label(win: dict, today_ct, days: int) -> str:
    if win["base"] is None:
        return "no earlier digest kept"
    b = datetime.strptime(win["base"], "%Y-%m-%d").date()
    gap = (today_ct - b).days
    tag = f"{b:%a %b} {b.day}"
    label = f"since the {tag} digest" + ("" if gap == days else f" ({gap} days)")
    return label + (f"; {win['note']}" if win.get("note") else "")


def drivers_text(drv: dict, today_ct, spot: dict, pos: dict, settles: dict) -> list:
    lines = ["== WHAT DROVE P&L =="]
    for name, days, word in (("day", 1, "Past day"), ("week", WEEK_DAYS, "Past week")):
        win = drv[name]
        if win["base"] is None:
            lines.append(f"{word}: no earlier digest kept to compare with.")
            continue
        lines.append(f"{word} ({_window_label(win, today_ct, days)}): {win['total']:+,.2f} -- "
                     f"{driver_sentence(win)}")
    rows = driver_rows(drv)
    if rows:
        lines.append(f"{'DRIVER':16s} {'DAY$':>9s} {'WEEK$':>9s}  NOW / SPOT / SETTLED")
        for k in rows:
            d, w = drv["day"]["moves"].get(k), drv["week"]["moves"].get(k)
            asset = k.split("|", 1)[0]
            notes = []
            p = pos.get(k)
            if p:
                notes.append((f"{direction_word(p[2])} {p[2]:+,.2f} per 1%, " if len(p) > 2 and p[2] is not None
                              else "") + f"{p[0]:+,.0f} contracts, unreal {p[1]:+,.2f}")
            s = spot.get(asset)
            if s and s[1] is not None:
                notes.append(f"{asset} {s[1]:+.1f}% 24h" + (f" / {s[2]:+.1f}% 7d" if s[2] is not None else ""))
            if settles.get(k):
                notes.append(_settle_note(k, settles[k]))
            lines.append(f"{cell_label(k):16s} {(d or 0.0):>+9.2f} {(w or 0.0):>+9.2f}  "
                         + "; ".join(notes))

        def cell(v):
            return f"{v:>+9.2f}" if v is not None else f"{'-':>9s}"
        lines.append(f"{'everything else':16s} {cell(rest_total(drv['day'], rows))} "
                     f"{cell(rest_total(drv['week'], rows))}")
        lines.append(f"{'ALL':16s} {cell(drv['day']['total'])} {cell(drv['week']['total'])}")
    return lines


# Inline-styled like the IMM's morning emails (send_mlb_nights_report /
# send_cheap_report): ink, muted, hairline rules, green / red money.
D_INK, D_MUTED, D_LINE, D_GOOD, D_BAD = "#1f2328", "#59636e", "#d1d9e0", "#1a7f37", "#cf222e"
D_TD = f"padding:5px 8px;border-top:1px solid {D_LINE};font-size:13px;vertical-align:top"
D_TDR = D_TD + ";text-align:right;white-space:nowrap"
D_TH = (f"padding:5px 8px;border-bottom:2px solid {D_LINE};font-size:12px;color:{D_MUTED};"
        f"font-weight:600;text-align:left")
D_SMALL = f"color:{D_MUTED};font-size:11px"


def _dcol(v, bold=False) -> str:
    if v is None:
        return "-"
    v = round(float(v), 2) + 0.0
    s = (f'<span style="color:{D_INK if v == 0 else D_GOOD if v > 0 else D_BAD}">'
         f'{_money(v)}</span>')
    return f"<b>{s}</b>" if bold else s


def _sentence_html(win: dict) -> str:
    return driver_sentence(win, lambda k: html_escape(cell_label(k)), _dcol)


def drivers_html(drv: dict, today_ct, spot: dict, pos: dict, settles: dict) -> list:
    h = ['<div style="font-size:15px;font-weight:600;margin:14px 0 4px">What drove P&amp;L</div>']
    for name, days, word in (("day", 1, "Past day"), ("week", WEEK_DAYS, "Past week")):
        win = drv[name]
        if win["base"] is None:
            h.append(f'<p style="margin:0 0 6px 0;font-size:13px"><b>{word}:</b> no earlier '
                     f'digest kept to compare with.</p>')
            continue
        h.append(f'<p style="margin:0 0 6px 0;font-size:13px"><b>{word}</b> '
                 f'<span style="{D_SMALL}">({html_escape(_window_label(win, today_ct, days))})'
                 f'</span>: {_dcol(win["total"], True)}. {_sentence_html(win)}</p>')
    rows = driver_rows(drv)
    if rows:
        d_all, w_all = drv["day"]["moves"], drv["week"]["moves"]
        th = "".join(f'<th style="{D_TH}{";text-align:right" if i in (1, 2) else ""}">{x}</th>'
                     for i, x in enumerate(("driver", "past day", "past week",
                                            "position now", "settled in the week")))
        body = []
        for k in rows:
            asset = k.split("|", 1)[0]
            s = spot.get(asset)
            sp = ""
            if s and s[1] is not None:
                sp = (f"{asset} {s[0]:,.{2 if s[0] >= 1 else 4}f}: {s[1]:+.1f}% 24h"
                      + (f", {s[2]:+.1f}% 7d" if s[2] is not None else ""))
            p = pos.get(k)
            now = "flat"
            if p and (abs(p[0]) > 0.5 or abs(p[1]) > 0.005):
                d1 = p[2] if len(p) > 2 else None
                word = direction_word(d1) if d1 is not None else ""
                wc = D_GOOD if word == "LONG" else D_BAD if word == "SHORT" else D_MUTED
                now = ((f'<b style="color:{wc}">{word}</b> {_money(d1)} per 1%<br>'
                        if d1 is not None else "")
                       + f'<span style="{D_SMALL}">'
                       + ("0" if abs(p[0]) < 0.5 else f"{p[0]:+,.0f}") + " contracts, unrealized "
                       f'{p[1]:+,.2f}</span>')
            body.append(
                f'<tr><td style="{D_TD}">{html_escape(cell_label(k))}'
                + (f'<br><span style="{D_SMALL}">{html_escape(sp)}</span>' if sp else "")
                + f'</td><td style="{D_TDR}">{_dcol(d_all.get(k) if drv["day"]["base"] else None)}</td>'
                f'<td style="{D_TDR}">{_dcol(w_all.get(k) if drv["week"]["base"] else None)}</td>'
                f'<td style="{D_TD}">{now}</td>'
                f'<td style="{D_TD}">{html_escape(_settle_note(k, settles[k])) if settles.get(k) else "-"}'
                f'</td></tr>')
        rest_d = rest_total(drv["day"], rows)
        rest_w = rest_total(drv["week"], rows)
        n_rest = len((set(d_all) | set(w_all)) - set(rows))
        if n_rest:
            body.append(f'<tr><td style="{D_TD}">Everything else'
                        f'<br><span style="{D_SMALL}">{n_rest} token x tenor cells</span></td>'
                        f'<td style="{D_TDR}">{_dcol(rest_d)}</td><td style="{D_TDR}">{_dcol(rest_w)}</td>'
                        f'<td style="{D_TD}"></td><td style="{D_TD}"></td></tr>')
        body.append(f'<tr><td style="{D_TD}"><b>All</b><br><span style="{D_SMALL}">the cumulative '
                    f'P&amp;L\'s change</span></td>'
                    f'<td style="{D_TDR}">{_dcol(drv["day"]["total"], True)}</td>'
                    f'<td style="{D_TDR}">{_dcol(drv["week"]["total"], True)}</td>'
                    f'<td style="{D_TD}"></td><td style="{D_TD}"></td></tr>')
        h.append(f'<table style="border-collapse:collapse;margin:4px 0 6px 0"><tr>{th}</tr>'
                 + "".join(body) + '</table>')
    h.append(f'<div style="{D_SMALL};font-size:12px;margin:0 0 10px 0">A row is one token\'s '
             f'family in the by-token table below (all-time realized + current unrealized), and its '
             f'change since that digest, open positions at '
             f'{html_escape(BASIS_WORDS.get(drv["day"].get("basis"), "their marks"))}. '
             f'"Settled" is the whole event\'s P&amp;L at '
             f'settle; it moved the row only by the gap from its last mark. Spot: the bots\' Kraken '
             f'hourly closes. A settle aging out of Kalshi\'s API into the archive (floored counts) can '
             f'move a row up to ~$15 that day.</div>')
    return h


# ---- long or short each coin (Jack 2026-11-30) ------------------------------
# "does the crypto email show which direction e.g. long or short on each coin
# and in total? not just max/min since that doesnt tell you if im long or
# short". A NET of -300 on BTC-MIN (short YES on "how low") is LONG BTC; +325
# on ETH-MAX (long YES on "how high") is long ETH too; and a contract count
# weighs a 1c long shot like an at-the-money strike. So every held market is
# repriced with the bots' own models (crypto_touch_mm.touch_prob for the
# monthly and annual touches, crypto_updown_mm.terminal_prob for KX*D,
# crypto_annual_mm.terminal_fair_prob for KX*Y) at spot +-1%: the $ the book
# makes when the coin rises 1% (+ = long), and the $ an instant -5% / +5%
# move makes or loses (a touch book is not linear: a drop can trip the MIN
# strikes it is short). A MODEL, labelled as one, not a measurement.
DELTA_PCT = 0.01
FLAT_USD = 0.50           # under $0.50 per 1% either way reads "flat"
DIR_TENORS = ("monthly", "weekly", "daily", "annual")
LIVE_STATUSES = ("active", "open", "initialized", "unopened")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _status_ts(st: dict) -> float:
    try:
        return datetime.strptime(st.get("updated_at", ""), "%Y-%m-%dT%H:%M:%SZ") \
            .replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


def asset_inputs() -> dict:
    """{asset: {"spot", "spot_ts", "sigma": {fleet: daily sigma}, "mtd":
    {"max": month high, "min": month low}, "session": (hi, lo), "daily":
    candles, "coin_limit": the risk gate's $ on this coin now (higher while a
    reward program is live)}} from the bots' own heartbeats (monthly MAX / MIN, updown,
    annual) and the fleet's Kraken candle caches: what each bot priced with.
    Spot is the newest of those reads."""
    out = {}
    for cfg in MARKETS.values():
        a = out.setdefault(cfg.asset, {"spot": None, "spot_ts": 0.0, "sigma": {}, "mtd": {},
                                       "session": (None, None), "daily": [], "pair": cfg.kraken_pair,
                                       "coin_limit": _risk.LIMIT_COIN_10})
        st = _read_json(os.path.join(STATUS_DIR, f"status_{cfg.key}.json")) or {}
        if st.get("sigma_daily"):
            a["sigma"]["monthly"] = float(st["sigma_daily"])
        a["coin_limit"] = max(a["coin_limit"], _risk.coin_limit_of(st.get("risk")))
        if st.get("mtd_extreme") is not None:
            a["mtd"][cfg.direction] = float(st["mtd_extreme"])
        if st.get("price") and _status_ts(st) > a["spot_ts"]:
            a["spot"], a["spot_ts"] = float(st["price"]), _status_ts(st)
    for fleet, d in (("weekly", WEEKLY_STATUS_DIR), ("annual", ANNUAL_STATUS_DIR)):
        for asset, a in out.items():
            st = _read_json(os.path.join(d, f"status_{asset}.json")) or {}
            if st.get("sigma_daily"):
                a["sigma"][fleet] = float(st["sigma_daily"])
            a["coin_limit"] = max(a["coin_limit"], _risk.coin_limit_of(st.get("risk")))
            if fleet == "annual":
                a["session"] = (st.get("session_hi"), st.get("session_lo"))
            if st.get("price") and _status_ts(st) > a["spot_ts"]:
                a["spot"], a["spot_ts"] = float(st["price"]), _status_ts(st)
    for a in out.values():
        rows = _read_json(_cache_path("ohlc60", a["pair"])) or []
        if rows and rows[-1][0] + 3600 > a["spot_ts"] + 300:      # the candle is newer
            a["spot"], a["spot_ts"] = float(rows[-1][1]), float(rows[-1][0]) + 3600
        a["daily"] = [tuple(r) for r in (_read_json(_cache_path("ohlc1440", a["pair"])) or [])]
    for asset, a in out.items():
        a["beta"] = _risk.coin_beta(asset)
    return out


def _parse_ts(s) -> datetime:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def leg_kind(ticker: str):
    """(asset, family6, model kind) for a fleet market: high/low -> touch
    max/min, weekly/daily -> updown (KX*D above-strike), annual -> its
    series' kind (touch_max / touch_min / terminal); None when not ours."""
    hit = _crypto_token_family(ticker)
    if hit is None:
        return None
    asset, fam = hit
    if fam in ("high", "low"):
        return asset, fam, "touch_max" if fam == "high" else "touch_min"
    if fam in ("weekly", "daily"):
        return asset, fam, "updown"
    if fam == "annual":
        kind = _annual_series_for(asset).get(ticker.split("-", 1)[0])
        return (asset, fam, kind) if kind else None
    return None


def leg_pricer(market: dict, fam: str, kind: str, a: dict, now_utc: datetime):
    """spot -> P(YES) for one held market, or (None, why): crypto_risk.leg_fn
    (the pricing the bots' risk gate uses) with this coin's fleet sigma and
    touch window extreme -- the monthly bots' own month-to-date extreme; for
    an annual touch, the daily candles since the market opened and the
    annual bot's session range."""
    sigma = (a["sigma"].get("monthly" if fam in ("high", "low") else
                            "weekly" if fam in ("weekly", "daily") else "annual")
             or next(iter(a["sigma"].values()), None))
    ext = None
    if kind in ("touch_max", "touch_min"):
        d = "max" if kind == "touch_max" else "min"
        if fam in ("high", "low"):
            ext = a["mtd"].get(d)
        else:
            opened = _parse_ts(market.get("open_time"))
            ext = _ca.combine_extreme(
                d, _mm.candles_extreme(a["daily"], opened.timestamp(), 86400, d) if opened else None,
                a["session"][0] if d == "max" else a["session"][1])
    return _risk.leg_fn(market, kind, a["spot"], sigma, now_utc, ext)


def book_direction(legs, inputs: dict, now_utc: datetime) -> dict:
    """{asset: {"tenor": {monthly/weekly/daily/annual: $ per +1%}, "cells":
    {family6: $ per +1%}, "total": $ per +1%, "scen": {crypto_risk scenario:
    $}, "spot", "beta", "unpriced": [(ticker, why, contracts)]}} over every
    held leg [(market, position)]: position x the YES price's change, so a
    NO holding (position < 0) gains when the price falls. +1% is the central
    difference of a +-1% reprice; the scenarios are the risk gate's own
    (crypto_risk.per_contract: the coin alone +-10%, and BTC +-10% / +-20%
    with the coin moving its 90-day beta times that), instant full reprices."""
    out = {}
    for market, pos in legs:
        ticker = market.get("ticker") or ""
        k = leg_kind(ticker)
        if k is None or abs(pos) < 0.01:
            continue
        asset, fam, kind = k
        a = inputs.get(asset)
        r = out.setdefault(asset, {"tenor": {}, "cells": {}, "total": 0.0,
                                   "scen": {k: 0.0 for k in _risk.SCENARIOS},
                                   "spot": (a or {}).get("spot"), "beta": (a or {}).get("beta", 1.0),
                                   "coin_limit": (a or {}).get("coin_limit", _risk.LIMIT_COIN_10),
                                   "unpriced": []})
        if not a or not a.get("spot"):
            r["unpriced"].append((ticker, "no spot", pos))
            continue
        f, why = leg_pricer(market, fam, kind, a, now_utc)
        if f is None:
            if why not in ("settled", "touched"):
                r["unpriced"].append((ticker, why, pos))
            continue
        s = a["spot"]
        try:
            d1 = pos * (f(s * (1 + DELTA_PCT)) - f(s * (1 - DELTA_PCT))) / 2.0
            pc = _risk.per_contract(f, s, a.get("beta", 1.0))
        except Exception as e:                       # one bad leg never costs the email
            r["unpriced"].append((ticker, type(e).__name__, pos))
            continue
        tenor = "monthly" if fam in ("high", "low") else fam
        r["tenor"][tenor] = r["tenor"].get(tenor, 0.0) + d1
        r["cells"][fam] = r["cells"].get(fam, 0.0) + d1
        r["total"] += d1
        for k, v in pc.items():
            r["scen"][k] += pos * v
    return out


def direction_word(d1: float) -> str:
    return "flat" if abs(d1) < FLAT_USD else ("LONG" if d1 > 0 else "SHORT")


def direction_totals(direc: dict) -> dict:
    """{"total": $ per 1% with every coin rising together, scenario: $
    summed over the coins} -- the all-* scenarios are the risk gate's
    all-coins limits."""
    out = {"total": sum(r["total"] for r in direc.values())}
    for k in _risk.SCENARIOS:
        out[k] = sum(r["scen"][k] for r in direc.values())
    return out


def _loss(v: float) -> float:
    return max(0.0, -v)


def limit_breaches(direc: dict) -> list:
    """['BTC loses $412 if BTC falls 10% (limit $300)', ...]: every gate
    limit today's book is over, worst first."""
    tot = direction_totals(direc)
    out = []
    for k, (scope, move, limit) in _risk.SCENARIOS.items():
        word = f"{'falls' if move < 0 else 'rises'} {abs(move) * 100:.0f}%"
        if scope == "coin":
            for a, r in direc.items():
                lim = r.get("coin_limit", limit)
                if _loss(r["scen"][k]) > lim:
                    out.append((_loss(r["scen"][k]) / lim,
                                f"{a} loses ${_loss(r['scen'][k]):,.0f} if {a} {word} (limit ${lim:,.0f})"))
        elif _loss(tot[k]) > limit:
            out.append((_loss(tot[k]) / limit, f"all coins lose ${_loss(tot[k]):,.0f} if BTC {word} "
                                                f"and the rest move their beta (limit ${limit:,.0f})"))
    return [t for _r, t in sorted(out, key=lambda x: -x[0])]


def coin_limit_words(direc: dict) -> str:
    """"$500 a coin", and the coins on a higher limit while their rewards are live."""
    up = {}
    for a, r in sorted(direc.items()):
        if r.get("coin_limit", 0.0) > _risk.LIMIT_COIN_10:
            up.setdefault(r["coin_limit"], []).append(a)
    return f"${_risk.LIMIT_COIN_10:,.0f} a coin" + "".join(
        f", ${v:,.0f} on {', '.join(c)} while rewards are live" for v, c in sorted(up.items()))


def _coin_order(direc: dict) -> list:
    return sorted(direc, key=lambda a: (-abs(direc[a]["total"]), a))


def direction_text(direc: dict) -> list:
    if not direc:
        return ["== LONG OR SHORT EACH COIN == no open positions"]
    tot = direction_totals(direc)
    tenors = [t for t in DIR_TENORS if any(abs(r["tenor"].get(t, 0.0)) >= 0.005 for r in direc.values())]
    lines = ["== LONG OR SHORT EACH COIN, AND THE RISK LIMITS (modelled) ==",
             f"All coins together: {direction_word(tot['total'])} {tot['total']:+,.2f} per 1%. "
             f"BTC -10% with each coin its beta: {tot['all-10']:+,.2f} (limit -{_risk.LIMIT_ALL_10:,.0f}); "
             f"+10%: {tot['all+10']:+,.2f}; -20%: {tot['all-20']:+,.2f} (limit -{_risk.LIMIT_ALL_20:,.0f}); "
             f"+20%: {tot['all+20']:+,.2f}",
             f"{'COIN':6s} {'':5s} {'PER 1%':>9s} " + " ".join(f"{t.upper():>8s}" for t in tenors)
             + f" {'COIN -10%':>10s} {'COIN +10%':>10s} {'BETA':>5s}"]
    for a in _coin_order(direc):
        r = direc[a]
        lines.append(f"{a:6s} {direction_word(r['total']):5s} {r['total']:>+9.2f} "
                     + " ".join(f"{r['tenor'].get(t, 0.0):>+8.2f}" for t in tenors)
                     + f" {r['scen']['coin-10']:>+10.2f} {r['scen']['coin+10']:>+10.2f} {r.get('beta', 1.0):>5.2f}")
    br = limit_breaches(direc)
    lines.append(f"Limits (risk gate, {_risk.mode()}): a coin's own +-10% move, {coin_limit_words(direc)}; "
                 f"all coins +-10% ${_risk.LIMIT_ALL_10:,.0f}, +-20% ${_risk.LIMIT_ALL_20:,.0f}. "
                 + ("OVER: " + "; ".join(br) if br else "None is over."))
    un = [(a, x) for a, r in direc.items() for x in r["unpriced"]]
    if un:
        lines.append(f"(not priced: {len(un)} leg(s), e.g. {un[0][1][0]} ({un[0][1][1]}))")
    return lines


def _limit_cell(v: float, limit: float) -> str:
    """A scenario's P&L: bold, with "over $X" in red when the loss is over
    the limit, its share of the limit underneath otherwise."""
    loss = _loss(v)
    if loss > limit:
        return (f'<b>{_dcol(v)}</b><br><span style="color:{D_BAD};font-size:11px;font-weight:600">'
                f'over ${limit:,.0f}</span>')
    return _dcol(v) + (f'<br><span style="{D_SMALL}">{loss / limit:.0%} of ${limit:,.0f}</span>'
                       if loss >= 0.005 else "")


def direction_html(direc: dict) -> list:
    h = ['<div style="font-size:15px;font-weight:600;margin:14px 0 4px">Long or short each coin, '
         'and the risk limits</div>']
    if not direc:
        return h + ['<p style="margin:0 0 6px 0;font-size:13px">No open positions.</p>']
    tot = direction_totals(direc)
    w = direction_word(tot["total"])
    br = limit_breaches(direc)
    h.append(f'<p style="margin:0 0 6px 0;font-size:13px"><b>All coins together: {w}</b>, '
             f'{_dcol(tot["total"])} for each 1% they all rise. '
             + (f'<b style="color:{D_BAD}">Over a limit:</b> ' + "; ".join(html_escape(b) for b in br) + "."
                if br else "Every limit has room.") + '</p>')
    tenors = [t for t in DIR_TENORS if any(abs(r["tenor"].get(t, 0.0)) >= 0.005 for r in direc.values())]
    head = ["coin", "direction", "$ per 1% up"] + [t for t in tenors] + ["coin -10%", "coin +10%"]
    th = "".join(f'<th style="{D_TH}{";text-align:right" if i >= 2 else ""}">{x}</th>'
                 for i, x in enumerate(head))
    body = []
    for a in _coin_order(direc):
        r = direc[a]
        lim = r.get("coin_limit", _risk.LIMIT_COIN_10)
        word = direction_word(r["total"])
        wc = D_GOOD if word == "LONG" else D_BAD if word == "SHORT" else D_MUTED
        sp = r.get("spot")
        body.append(
            f'<tr><td style="{D_TD}">{html_escape(a)}'
            + (f'<br><span style="{D_SMALL}">{sp:,.{2 if sp >= 1 else 4}f}'
               + (f' &middot; beta {r.get("beta", 1.0):.2f}' if a != "BTC" else "") + '</span>' if sp else "")
            + f'</td><td style="{D_TD}"><b style="color:{wc}">{word}</b></td>'
            f'<td style="{D_TDR}">{_dcol(r["total"], True)}</td>'
            + "".join(f'<td style="{D_TDR}">{_dcol(r["tenor"][t]) if t in r["tenor"] else "-"}</td>'
                      for t in tenors)
            + f'<td style="{D_TDR}">{_limit_cell(r["scen"]["coin-10"], lim)}</td>'
            f'<td style="{D_TDR}">{_limit_cell(r["scen"]["coin+10"], lim)}</td></tr>')
    body.append(f'<tr><td style="{D_TD}"><b>All</b><br><span style="{D_SMALL}">every coin at once'
                f'</span></td><td style="{D_TD}"><b>{w}</b></td>'
                f'<td style="{D_TDR}">{_dcol(tot["total"], True)}</td>'
                + "".join(f'<td style="{D_TDR}">{_dcol(sum(r["tenor"].get(t, 0.0) for r in direc.values()))}</td>'
                          for t in tenors)
                + f'<td style="{D_TD}"></td><td style="{D_TD}"></td></tr>')
    h.append(f'<table style="border-collapse:collapse;margin:4px 0 6px 0"><tr>{th}</tr>'
             + "".join(body) + '</table>')
    # the all-coins limits: BTC's move, each coin moving its beta times it
    cells = "".join(
        f'<td style="{D_TDR}">{_limit_cell(tot[k], _risk.SCENARIOS[k][2])}</td>'
        for k in ("all-10", "all+10", "all-20", "all+20"))
    h.append(f'<table style="border-collapse:collapse;margin:4px 0 6px 0"><tr>'
             f'<th style="{D_TH}">all coins together</th>'
             + "".join(f'<th style="{D_TH};text-align:right">BTC {x}</th>' for x in ("-10%", "+10%", "-20%", "+20%"))
             + f'</tr><tr><td style="{D_TD}">each coin moves its 90-day beta x BTC&#39;s move</td>{cells}</tr></table>')
    un = [(a, x) for a, r in direc.items() for x in r["unpriced"]]
    note = (f' Not priced: {len(un)} leg{"s" if len(un) != 1 else ""} '
            f'({html_escape(", ".join(f"{t} ({why})" for _a, (t, why, _p) in un[:3]))}).' if un else "")
    h.append(f'<div style="{D_SMALL};font-size:12px;margin:0 0 10px 0">Modelled, not measured: every '
             f'held market repriced with the bots&#39; own models and sigmas at the coin&#39;s spot +-1% (the '
             f'$ the book makes per 1% rise; + = long the coin, whatever the contract) and at the risk '
             f'gate&#39;s instant moves: the coin alone +-10% (limit {coin_limit_words(direc)}), and BTC '
             f'+-10% / +-20% with every coin moving its 90-day beta to BTC (limits ${_risk.LIMIT_ALL_10:,.0f} / '
             f'${_risk.LIMIT_ALL_20:,.0f}). The gate (CRYPTO_RISK_GATE={html_escape(_risk.mode())}) stops a bot '
             f'adding to a loss past a limit; already touched or settled strikes count flat.{note}</div>')
    return h


# ---- the time-series chart (Jack 2026-11-30) --------------------------------
# The headline each morning, from digest_pnl_history.json. It starts at
# 2026-10-08, the first morning the archive kept aged-out settles in the
# total: before that the headline counted only Kalshi's ~66-day window, a
# lower base that would draw as a false climb.
CHART_SINCE = "2026-10-08"
CHART_CID = "pnl_chart"


def chart_series(hist: dict, today_ct, cum_today, basis: str = "mid", alt_cum=None) -> list:
    """[(date, cumulative $, change $ or None, basis, that morning's
    cumulative on the other basis or None)] from CHART_SINCE, oldest first:
    each morning's headline on the prices it reported on, with this
    morning's (on `basis`; alt_cum on the other) in place of any stored for
    today. A change is against the morning before AT THE SAME PRICES, like
    with like: on the first morning at new prices, against the number the
    morning before kept on them; None when it kept none."""
    pts = {}
    for d, v in hist.items():
        if d >= CHART_SINCE and d < str(today_ct) and v.get("cumulative") is not None:
            b = entry_basis(v)
            pts[d] = (float(v["cumulative"]), b, entry_on(v, other_basis(b), "cumulative"))
    if cum_today is not None:
        pts[str(today_ct)] = (float(cum_today), basis, alt_cum)
    out, prev = [], None
    for d in sorted(pts):
        val, b, other = pts[d]
        chg = None
        if prev is not None:
            pv, pb, po = prev
            was = pv if pb == b else po
            chg = None if was is None else val - was
        out.append((datetime.strptime(d, "%Y-%m-%d").date(), val, chg, b,
                    None if other is None else float(other)))
        prev = (val, b, other)
    return out


def chart_runs(series) -> tuple:
    """(runs, steps) for the line: one run [(date, $)] per stretch of
    mornings on the same prices; where the prices change, the new run
    starts at the morning before's number on the new prices, and steps
    has (that date, its own $, its $ on the new prices) -- the book
    re-priced, drawn dotted, never a day's P&L."""
    runs, steps, cur = [], [], []
    for i, (d, v, _chg, b, _other) in enumerate(series):
        if i and b != series[i - 1][3]:
            runs.append(cur)
            pd, pv, _pc, _pb, po = series[i - 1]
            cur = [(pd, po)] if po is not None else []
            if po is not None:
                steps.append((pd, pv, po))
        cur.append((d, v))
    runs.append(cur)
    return runs, steps


def pnl_chart_png(series) -> bytes:
    """Two charts on one date axis, as a PNG: the cumulative P&L each
    morning (a 2px line, its last value labelled; a dotted step where the
    prices changed, chart_runs) over each morning's change at the same
    prices (green / red columns from $0). None when matplotlib is missing
    or there are under two points."""
    if len(series) < 2:
        return None
    try:
        import io
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        from matplotlib.ticker import FuncFormatter
    except Exception as e:
        log(f"! chart not drawn (matplotlib): {e!r}")
        return None
    days = [p[0] for p in series]
    vals = [p[1] for p in series]
    bars = [(p[0], p[2]) for p in series[1:] if p[2] is not None]
    runs, steps = chart_runs(series)
    money = FuncFormatter(lambda v, _p: f"{'-' if v < 0 else ''}${abs(v):,.0f}")
    plt.rcParams.update({"font.family": ["Segoe UI", "Arial", "DejaVu Sans"], "font.size": 9})
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.2, 4.0), dpi=150, sharex=True,
                                   gridspec_kw={"height_ratios": [2.1, 1], "hspace": 0.28})
    fig.patch.set_facecolor("white")
    for ax in (ax1, ax2):
        ax.set_facecolor("white")
        for s in ("top", "right", "left"):
            ax.spines[s].set_visible(False)
        ax.spines["bottom"].set_color(D_LINE)
        ax.grid(axis="y", color="#e8ebef", linewidth=0.8)
        ax.set_axisbelow(True)
        ax.tick_params(colors=D_MUTED, length=0)
        ax.yaxis.set_major_formatter(money)
        ax.axhline(0, color="#8c959f", linewidth=0.8, zorder=1)
    for run in runs:
        if not run:
            continue
        rx, ry = [d for d, _v in run], [v for _d, v in run]
        ax1.plot(rx, ry, color="#2a78d6", linewidth=2, solid_capstyle="round",
                 solid_joinstyle="round", zorder=3)
        ax1.fill_between(rx, ry, 0, color="#2a78d6", alpha=0.08, linewidth=0, zorder=2)
    for d, v0, v1 in steps:
        ax1.plot([d, d], [v0, v1], color="#2a78d6", linewidth=1.5, linestyle=(0, (1.5, 1.5)),
                 zorder=3)
        ax1.annotate("re-priced", (d, (v0 + v1) / 2), xytext=(-4, 0), textcoords="offset points",
                     ha="right", va="center", color=D_MUTED, fontsize=7)
    ax1.scatter([days[-1]], [vals[-1]], s=30, color="#2a78d6", edgecolor="white",
                linewidth=1.5, zorder=4)
    ax1.annotate(f"{'-' if vals[-1] < 0 else '+'}${abs(vals[-1]):,.0f}", (days[-1], vals[-1]),
                 xytext=(6, 0), textcoords="offset points", va="center", color=D_INK,
                 fontsize=9, fontweight="bold")
    ax1.set_title("Cumulative P&L, each morning", loc="left", color=D_INK, fontsize=10,
                  fontweight="bold", pad=6)
    if bars:
        width = 0.7 if len(bars) > 1 else 0.5
        ax2.bar([d for d, _c in bars], [c for _d, c in bars], width=width,
                color=[D_GOOD if c >= 0 else D_BAD for _d, c in bars], zorder=3)
    ax2.set_title("Change since the morning before", loc="left", color=D_INK, fontsize=10,
                  fontweight="bold", pad=6)
    ax2.xaxis.set_major_locator(mdates.WeekdayLocator(byweekday=mdates.MO))
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax1.set_xlim(days[0] - timedelta(days=1), days[-1] + timedelta(days=4))
    fig.subplots_adjust(left=0.09, right=0.98, top=0.93, bottom=0.08)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def chart_html(series, png) -> list:
    if not png:
        return []
    d0 = series[0][0]
    priced = ""
    for i in range(1, len(series)):
        if series[i][3] != series[i - 1][3]:
            pd, nd = series[i - 1][0], series[i][0]
            priced += (f' Open positions are at {BASIS_WORDS.get(series[i][3], "?")} from the '
                       f'{nd:%b} {nd.day} digest (before it, {BASIS_WORDS.get(series[i - 1][3], "?")})'
                       + (f': the dotted step on {pd:%b} {pd.day} is that morning\'s book '
                          f're-priced, not P&amp;L, and the column after it compares like with like.'
                          if series[i - 1][4] is not None else
                          ': the morning before kept no number on the new prices, so that column '
                          'is left out.'))
    return [f'<div style="margin:10px 0 4px"><img src="cid:{CHART_CID}" width="720" '
            f'style="max-width:100%;height:auto;display:block" alt="Cumulative P&amp;L each '
            f'morning since {d0:%b} {d0.day}, and each morning\'s change"></div>',
            f'<div style="{D_SMALL};font-size:12px;margin:0 0 10px 0">The headline each morning '
            f'(digest_pnl_history.json), from {d0:%b} {d0.day}: the first morning the archive kept '
            f'aged-out settles in the total (before it, the total counted only Kalshi\'s ~66-day '
            f'window). A gap is a morning the digest did not send; its column is the change over '
            f'the days missed.{priced}</div>']


def send_digest(alerter, body: str, subject: str, html: str, png) -> bool:
    """Alerter.send_message's delivery with the chart inline: email
    recipients get multipart/related (text + HTML, the PNG by Content-ID);
    without a chart, or for an SMS gateway, it is send_message itself."""
    if not png:
        return alerter.send_message(body, subject=subject, html=html)
    import smtplib
    from email.mime.image import MIMEImage
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    import crypto_touch_mm as ctm
    ok = False
    for recipient in ctm.ALERT_RECIPIENTS:
        try:
            if alerter._is_sms_gateway(recipient):     # as send_message: truncated text, no subject
                msg = MIMEText(body[:ctm.SMS_MAX_CHARS])
                subj = ""
            else:
                msg = MIMEMultipart("related")
                alt = MIMEMultipart("alternative")
                alt.attach(MIMEText(body))
                alt.attach(MIMEText(html, "html"))
                msg.attach(alt)
                img = MIMEImage(png, "png")
                img.add_header("Content-ID", f"<{CHART_CID}>")
                img.add_header("Content-Disposition", "inline", filename="pnl_chart.png")
                msg.attach(img)
                subj = subject
            msg["Subject"], msg["From"], msg["To"] = subj, ctm.ALERT_EMAIL_FROM, recipient
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
                server.login(ctm.ALERT_EMAIL_FROM, ctm.ALERT_EMAIL_PASSWORD)
                server.sendmail(ctm.ALERT_EMAIL_FROM, [recipient], msg.as_string())
            ok = True
        except Exception as e:
            log(f"! digest to {recipient} failed: {e}")
    return ok


def _event_exists(client, event_ticker: str) -> bool:
    try:
        client.get_event(event_ticker)
        return True
    except Exception:
        return False


def updown_tenor_entries(client, today_ct) -> tuple:
    """(daily_entries, weekly_entries) for the updown fleet, split by each
    heartbeat event's own cadence tag (the bots quote daily+weekly in one
    process since 2026-08-14, so a single lumped section would hide which
    tenor made the money).

    Each asset's DAILY list also gets yesterday's settled 5pm-ET event
    (ticker computed as {series}-{YY}{MON}{DD}17): a daily settles at 5pm
    and leaves the heartbeat immediately, so the 7am digest would otherwise
    never show a settled daily's realized P&L. When yesterday was Friday
    that 5pm close IS the weekly event, so it lands in the WEEKLY list
    instead. Events that never listed (e.g. KXZECD) are skipped after an
    existence probe; assets with no fills there just count as flat."""
    yday = today_ct - timedelta(days=1)
    yday_ev_suffix = f"{yday:%y%b%d}".upper() + "17"
    yday_was_friday = yday.weekday() == 4
    daily, weekly = [], []
    for path in sorted(glob.glob(os.path.join(WEEKLY_STATUS_DIR, "status_*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            continue
        label = st.get("market", os.path.basename(path))
        evs = st.get("events") or []
        d_evs = [e["ticker"] for e in evs
                 if e.get("ticker") and e.get("cadence") == "daily"]
        w_evs = [e["ticker"] for e in evs
                 if e.get("ticker") and e.get("cadence") == "weekly"]
        series = st.get("series")
        if isinstance(series, str) and series:
            settled = f"{series}-{yday_ev_suffix}"
            if settled not in d_evs + w_evs and _event_exists(client, settled):
                (w_evs if yday_was_friday else d_evs).append(settled)
        daily.append((label, d_evs))
        weekly.append((label, w_evs))
    return daily, weekly


def collect_rows(client, entries, basis: str = None):
    """Shared row builder: entries = [(label, [event_tickers])]. Returns
    (rows_sorted_best_to_worst, totals, failed_labels, quiet_count). A label
    with several events (future multi-tenor) sums them. "unrealized" is on
    `basis` (event_pnl's), u_key(b) on each basis b."""
    rows = []
    tot = dict.fromkeys(SUM_KEYS, 0.0)
    failed = []
    quiet = 0
    by_label = {}
    for label, evs in entries:
        agg = dict.fromkeys(SUM_KEYS, 0.0)
        agg["legs"] = []
        ok = True
        for ev in evs:
            pnl = event_pnl(client, ev, basis)
            if not pnl["ok"]:
                ok = False
                break
            for k in agg:
                agg[k] += pnl[k]
        if not ok:
            failed.append(label)
            continue
        by_label[label] = agg
        for k in tot:
            tot[k] += agg[k]
        if (abs(agg["realized"]) > 0.005 or abs(agg["unrealized"]) > 0.005
                or abs(agg["net_pos"]) > 0.5 or agg["exposure"] > 0.005):
            agg["pnl"] = agg["realized"] + agg["unrealized"]
            rows.append((label, agg))
        else:
            quiet += 1
    rows.sort(key=lambda r: -r[1]["pnl"])   # best to worst
    return rows, tot, failed, quiet, by_label


def _dir_txt(v) -> str:
    return "-" if v is None else f"{direction_word(v)} {v:+,.2f}"


def text_section(title, rows, tot, quiet, failed, health, dd=None, dir_of=None, dir_tot=None):
    """One fleet's section. dir_of(label) -> $ per 1% rise of the coin
    (book_direction), shown as LONG / SHORT beside each market's contract
    NET; the section line and the TOTAL row show the direction, never the
    sum of the NETs (a MIN short and a MAX long are the same direction)."""
    total_pnl = tot["realized"] + tot["unrealized"]
    dd_str = f" ({dd[0]} {dd[1]:+,.2f})" if dd else ""
    lines = [f"== {title} ==",
             f"P&L: {total_pnl:+,.2f}{dd_str}  (realized {tot['realized']:+,.2f}, "
             f"unrealized {tot['unrealized']:+,.2f}, fees {tot['fees']:,.2f}) | "
             + (f"direction {_dir_txt(dir_tot)} per 1%" if dir_of else f"net {tot['net_pos']:+,.0f}")
             + f" | expo ${tot['exposure']:,.2f}"]
    if rows:
        lines.append(f"{'MARKET':9s} {'P&L$':>8s} {'REAL$':>8s} {'UNREAL$':>8s} "
                     f"{'NET':>6s} {'EXPO$':>9s}" + (f" {'PER 1% UP':>15s}" if dir_of else ""))
        for key, p in rows:
            lines.append(f"{key:9s} {p['pnl']:>+8.2f} {p['realized']:>+8.2f} "
                         f"{p['unrealized']:>+8.2f} {p['net_pos']:>+6.0f} "
                         f"{p['exposure']:>9.2f}" + (f" {_dir_txt(dir_of(key)):>15s}" if dir_of else ""))
        if quiet:
            lines.append(f"({quiet} market{'s' if quiet != 1 else ''} flat)")
    else:
        lines.append("All markets flat: no positions, no P&L yet.")
    if failed:
        lines.append(f"! could not read: {', '.join(failed)}")
    lines.append(health)
    return lines


def _dir_html(v, bold=False) -> str:
    if v is None:
        return "-"
    word = direction_word(v)
    wc = D_GOOD if word == "LONG" else D_BAD if word == "SHORT" else D_MUTED
    s = f'<span style="color:{wc};font-weight:600">{word}</span> {_money(v)}'
    return f"<b>{s}</b>" if bold else s


def html_section(title, rows, tot, quiet, failed, health, dd=None, dir_of=None, dir_tot=None):
    total_pnl = tot["realized"] + tot["unrealized"]
    dd_str = f' ({dd[0]} {_pnl_span(dd[1])})' if dd else ""
    h = [f'<div style="font-size:15px;font-weight:600;margin:14px 0 2px">{title}</div>']
    h.append(f'<div style="color:#555;margin-bottom:8px">'
             f'P&amp;L {_pnl_span(total_pnl)}{dd_str} &nbsp;&middot;&nbsp; '
             f'realized {_pnl_span(tot["realized"])} &nbsp;&middot;&nbsp; '
             f'unrealized {_pnl_span(tot["unrealized"])} &nbsp;&middot;&nbsp; '
             f'fees {tot["fees"]:,.2f} &nbsp;&middot;&nbsp; '
             + (f'direction {_dir_html(dir_tot, True)} per 1% &nbsp;&middot;&nbsp; ' if dir_of else
                f'net <b>{tot["net_pos"]:+,.0f}</b> &nbsp;&middot;&nbsp; ')
             + f'exposure <b>${tot["exposure"]:,.2f}</b></div>')
    if rows:
        h.append('<table style="border-collapse:collapse">')
        h.append(f'<tr style="background:#f0f0f0;font-weight:600">'
                 f'<td style="{TDL}">MARKET</td><td style="{TD}">P&amp;L$</td>'
                 f'<td style="{TD}">REAL$</td><td style="{TD}">UNREAL$</td>'
                 f'<td style="{TD}">NET</td><td style="{TD}">EXPO$</td>'
                 + (f'<td style="{TD}">PER 1% UP</td>' if dir_of else "") + '</tr>')
        for i, (key, p) in enumerate(rows):
            bg = "#fafafa" if i % 2 else "#fff"
            h.append(f'<tr style="background:{bg}">'
                     f'<td style="{TDL}">{key}</td>'
                     f'<td style="{TD};font-weight:600">{_pnl_span(p["pnl"])}</td>'
                     f'<td style="{TD}">{_pnl_span(p["realized"])}</td>'
                     f'<td style="{TD}">{_pnl_span(p["unrealized"])}</td>'
                     f'<td style="{TD}">{p["net_pos"]:+,.0f}</td>'
                     f'<td style="{TD}">{p["exposure"]:,.2f}</td>'
                     + (f'<td style="{TD}">{_dir_html(dir_of(key))}</td>' if dir_of else "") + '</tr>')
        h.append(f'<tr style="background:#f0f0f0;font-weight:700">'
                 f'<td style="{TDL}">TOTAL</td>'
                 f'<td style="{TD}">{_pnl_span(total_pnl)}</td>'
                 f'<td style="{TD}">{_pnl_span(tot["realized"])}</td>'
                 f'<td style="{TD}">{_pnl_span(tot["unrealized"])}</td>'
                 + (f'<td style="{TD}"></td>' if dir_of else f'<td style="{TD}">{tot["net_pos"]:+,.0f}</td>')
                 + f'<td style="{TD}">{tot["exposure"]:,.2f}</td>'
                 + (f'<td style="{TD}">{_dir_html(dir_tot)}</td>' if dir_of else "") + '</tr>')
        h.append('</table>')
        if quiet:
            h.append(f'<div style="color:#888;font-size:12px;margin-top:6px">'
                     f'{quiet} market{"s" if quiet != 1 else ""} flat '
                     f'(no position, no P&amp;L)</div>')
    else:
        h.append('<div>All markets flat: no positions, no P&amp;L yet.</div>')
    if failed:
        h.append(f'<div style="color:#c0392b;margin-top:6px">could not read: '
                 f'{", ".join(failed)}</div>')
    h.append(f'<div style="color:#777;font-size:12px;margin-top:8px;'
             f'border-top:1px solid #eee;padding-top:6px">{health}</div>')
    return h


def basis_note(basis: str, base_entry, snap: dict) -> str:
    """One line on the prices, only when they change: the morning before
    the switch (basis is not MARK_BASIS: the digest it compares with kept
    none on MARK_BASIS) and the first morning on the new prices (that
    digest reported on the other ones); '' every other morning. snap is
    this morning's history entry, its "alt" the same book priced the
    other way."""
    alt = snap.get("alt") or {}
    ab = alt.get("basis")
    if not ab or "fleet" not in alt:
        return ""

    def nums(s):
        return f"open fleet {s['fleet']:+,.2f}" + (
            f", cumulative {s['cumulative']:+,.2f}" if s.get("cumulative") is not None else "")
    whose = (", as the portfolio email and the IMM dashboard price them (Jack 2026-12-06)"
             if MARK_BASIS == "last" else "")
    there = (f"At {BASIS_WORDS[ab]} this morning: {nums(alt)}, {alt['fleet'] - snap['fleet']:+,.2f} "
             f"against {BASIS_WORDS[basis]}.")
    if basis != MARK_BASIS:
        return (f"Prices: open positions are at {BASIS_WORDS[basis]} this morning, as in the "
                f"digest it compares with, so the d/d is like with like; from the next digest "
                f"they are at {BASIS_WORDS[MARK_BASIS]}{whose}. {there}")
    if base_entry and entry_basis(base_entry) != basis:
        return (f"Prices: from this digest open positions are at {BASIS_WORDS[basis]}{whose}; "
                f"the d/d compares with the last digest's book at the same prices, which it "
                f"kept. {there}")
    return ""


def build_digest(now_utc: datetime):
    """Returns (plain_text, html, pnl_snapshot, cells or None, chart PNG
    bytes or None): monthly one-touch section + weekly above/below section
    in the identical format (Jack 2026-08-12), plus the annual section
    (2026-08-13), and up top what drove P&L and the chart (2026-11-30).
    Fleet and section P&L lines carry day-over-day deltas vs the last SENT
    digest (2026-08-22); the snapshot and the cells ({"basis", "cells",
    "alt": {"basis", "cells"}}) are what main() records to make tomorrow's
    deltas and drivers. Open positions are valued on day_basis's prices and
    on the other ones too (MARK_BASIS, Jack 2026-12-06)."""
    today_ct = now_utc.astimezone(CT).date()
    client = build_bot_client()     # the account the crypto bots trade on
    pnl_hist = load_pnl_history()
    basis = day_basis(pnl_hist, today_ct)
    alt_b = other_basis(basis)
    prior = [d for d in pnl_hist if d < str(today_ct)]
    base_entry = pnl_hist[max(prior)] if prior else None

    monthly_entries = [(key, [event_ticker_for(MARKETS[key], now_utc)])
                       for key in sorted(MARKETS)]
    m_rows, m_tot, m_failed, m_quiet, m_by = collect_rows(client, monthly_entries, basis)
    d_entries, w_entries = updown_tenor_entries(client, today_ct)
    w_rows, w_tot, w_failed, w_quiet, w_by = collect_rows(client, w_entries, basis)
    d_rows, d_tot, d_failed, d_quiet, d_by = collect_rows(client, d_entries, basis)
    a_rows, a_tot, a_failed, a_quiet, a_by = collect_rows(
        client, fleet_entries(ANNUAL_STATUS_DIR), basis)

    shards = {}
    try:
        bal_resp = client.get_balance()
        shards = shard_balances(bal_resp)
        bal_str = balance_label(_f(bal_resp.get("balance_dollars")), shards)
    except Exception:
        bal_str = "?"
    warnings = cash_warnings(shards, active_cash_guards(
        (STATUS_DIR, WEEKLY_STATUS_DIR, ANNUAL_STATUS_DIR)))
    try:
        caps = crypto_caps.cap_report(now_utc)
    except Exception as e:
        log(f"! cap check failed: {e!r}")
        caps = None
    warnings += cap_warnings(caps)

    # Bottom table: all-time realized per tenor + the sections' current
    # unrealized. A failed sweep degrades to a note — never kills the digest.
    try:
        cum, settle_recs, cum_tok, arch = cumulative_family_realized(client)
    except Exception as e:
        log(f"! cumulative-by-tenor sweep failed: {e}")
        cum, settle_recs, cum_tok, arch = None, [], {}, None
    if arch and arch["error"]:
        warnings.append(f"Settlements archive unreadable ({arch['error']}): the "
                        f"cumulative P&L counts only the ~66 days Kalshi's "
                        f"settlements API still serves, so it has no d/d today")
    tots = (m_tot, w_tot, d_tot, a_tot)

    def unreal_on(b):
        """(unrealized by tenor, by (token, family)) at basis b's prices; for
        the by-token table, monthly labels are "BTC-MAX"/"BTC-MIN" (-> high
        / low), the rest are plain assets."""
        k = u_key(b)
        by = {"daily": d_tot[k], "weekly": w_tot[k], "monthly": m_tot[k], "annual": a_tot[k]}
        tok = {}
        for label, agg in m_by.items():
            asset, direction = label.rsplit("-", 1)
            tok[(asset, "high" if direction == "MAX" else "low")] = agg[k]
        for src, fam in ((w_by, "weekly"), (d_by, "daily"), (a_by, "annual")):
            for label, agg in src.items():
                tok[(label, fam)] = tok.get((label, fam), 0.0) + agg[k]
        return by, tok

    def snap_on(b):
        """(the history entry's numbers, the headline) at basis b's prices.
        Headline (Jack 9/5): all-time cumulative, computed exactly like the
        by-tenor table's TOTAL row so the two never disagree."""
        k = u_key(b)
        by = unreal_on(b)[0]
        cum_b = (None if cum is None else
                 sum(cum.get(f, 0.0) + by.get(f, 0.0) for f in _tenor_rows(cum)))
        s = {"fleet": sum(t["realized"] for t in tots) + sum(t[k] for t in tots),
             "monthly": m_tot["realized"] + m_tot[k],
             "weekly": w_tot["realized"] + w_tot[k],
             "daily": d_tot["realized"] + d_tot[k],
             "annual": a_tot["realized"] + a_tot[k]}
        s.update(cumulative_snap(cum_b, arch))
        return s, cum_b

    unreal_by, unreal_tok = unreal_on(basis)
    grand = {k: m_tot[k] + w_tot[k] + d_tot[k] + a_tot[k] for k in m_tot}
    grand_pnl = grand["realized"] + grand["unrealized"]
    snap, cum_total = snap_on(basis)
    alt_snap = snap_on(alt_b)[0]
    snap["basis"] = basis
    snap["alt"] = dict(alt_snap, basis=alt_b)
    dd_label, deltas = pnl_deltas(today_ct, snap)
    price_note = basis_note(basis, base_entry, snap)
    unreal_word = f"unrealized at {BASIS_WORDS[basis]}"

    def dd(key):
        return (dd_label, deltas[key]) if dd_label and key in deltas else None

    m_health = fleet_health(STATUS_DIR, "Monthly bots")
    w_health = fleet_health(WEEKLY_STATUS_DIR, "Updown bots")
    # daily + weekly are the SAME 7 processes; health shown once under weekly
    d_health = "(same bots as the weekly section)"
    a_health = fleet_health(ANNUAL_STATUS_DIR, "Annual bots")

    # What drove P&L (Jack 2026-11-30): the by-token cells against the digest
    # a day and a week back. Only on a morning whose total is comparable --
    # the same rule as the cumulative history (cumulative_snap): an API-only
    # total would read every aged-out dollar as a move.
    cells = token_cells(cum_tok, unreal_tok) if "cumulative" in snap else None
    if cells is not None and abs(sum(cells.values()) - cum_total) > 0.05:
        log(f"! token cells sum {sum(cells.values()):+,.2f} != cumulative {cum_total:+,.2f}")
    alt_cells = token_cells(cum_tok, unreal_on(alt_b)[1]) if cells is not None else None
    drv = (drivers(cells, load_cells_history(), today_ct, pnl_hist, snap["cumulative"], basis,
                   {"basis": alt_b, "cells": alt_cells, "cum": alt_snap.get("cumulative")})
           if cells is not None else None)
    # Long or short each coin (Jack 2026-11-30): every held leg repriced with
    # the bots' own models; a failure here never costs the email.
    try:
        direc = book_direction([leg for src in (m_by, w_by, d_by, a_by) for agg in src.values()
                                for leg in agg.get("legs") or ()], asset_inputs(), now_utc)
    except Exception as e:
        log(f"! long/short repricing failed: {e!r}")
        direc = None

    def cell_dir(asset, fam):
        if direc is None:
            return None
        return (direc.get(asset) or {}).get("cells", {}).get(fam, 0.0)

    def tenor_dir(tenor):
        return None if direc is None else sum(r["tenor"].get(tenor, 0.0) for r in direc.values())

    pos = {}
    for label, agg in m_by.items():
        asset, direction = label.rsplit("-", 1)
        fam = "high" if direction == "MAX" else "low"
        pos[cell_key(asset, fam)] = (agg["net_pos"], agg["unrealized"], cell_dir(asset, fam))
    for src, fam in ((w_by, "weekly"), (d_by, "daily"), (a_by, "annual")):
        for label, agg in src.items():
            p = pos.get(cell_key(label, fam), (0.0, 0.0, None))
            pos[cell_key(label, fam)] = (p[0] + agg["net_pos"], p[1] + agg["unrealized"],
                                         cell_dir(label, fam))

    def m_dir(label):
        asset, direction = label.rsplit("-", 1)
        return cell_dir(asset, "high" if direction == "MAX" else "low")
    sec_dir = {"monthly": (m_dir if direc is not None else None, tenor_dir("monthly"))}
    for fam in ("weekly", "daily", "annual"):
        sec_dir[fam] = ((lambda label, f=fam: cell_dir(label, f)) if direc is not None else None,
                        tenor_dir(fam))
    spot = spot_moves(now_utc)
    week_at = None
    if drv and drv["week"]["at"]:
        try:
            week_at = datetime.fromisoformat(drv["week"]["at"])
        except ValueError:
            week_at = None
    settles = settled_in(settle_recs, week_at or now_utc - timedelta(days=WEEK_DAYS))
    series = chart_series(pnl_hist, today_ct, snap.get("cumulative"), basis,
                          alt_snap.get("cumulative"))
    png = pnl_chart_png(series)

    # ---- plain text (fallback part) ----------------------------------------
    fleet_dd = f" ({dd_label} {deltas['fleet']:+,.2f})" if dd("fleet") else ""
    cum_dd = (f" ({dd_label} {deltas['cumulative']:+,.2f})"
              if dd("cumulative") else "")
    lines = [f"Kalshi crypto MM - {today_ct}", ""]
    # Headline = cumulative P&L + its day-over-day (Jack 9/5); open-fleet P&L
    # keeps its own line below. Falls back to the old headline when the
    # settlements sweep failed and there is no cumulative number.
    if cum_total is not None:
        lines.append(f"CUMULATIVE P&L (all-time): {cum_total:+,.2f}{cum_dd}")
        lines.append(f"Open fleet P&L: {grand_pnl:+,.2f}{fleet_dd}  "
                     f"(realized {grand['realized']:+,.2f}, {unreal_word} {grand['unrealized']:+,.2f}, "
                     f"fees {grand['fees']:,.2f})")
    else:
        lines.append(f"FLEET P&L: {grand_pnl:+,.2f}{fleet_dd}  "
                     f"(realized {grand['realized']:+,.2f}, {unreal_word} {grand['unrealized']:+,.2f}, "
                     f"fees {grand['fees']:,.2f})")
    if price_note:
        lines.append(price_note)
    if direc is not None:
        dt = direction_totals(direc)
        lines.append(f"Direction: {direction_word(dt['total'])} crypto, {dt['total']:+,.2f} per 1% "
                     f"rise of every coin; BTC -10% with each coin its beta {dt['all-10']:+,.2f} "
                     f"(limit -{_risk.LIMIT_ALL_10:,.0f}), -20% {dt['all-20']:+,.2f} "
                     f"(limit -{_risk.LIMIT_ALL_20:,.0f}) (modelled) | $ exposure "
                     f"${grand['exposure']:,.2f} | balance {bal_str}")
    else:
        lines.append(f"Direction: not priced this morning | $ exposure ${grand['exposure']:,.2f} | "
                     f"balance {bal_str}")
    lines.append("")
    if drv is not None:
        lines += drivers_text(drv, today_ct, spot, pos, settles)
    else:
        lines.append("== WHAT DROVE P&L == unavailable this morning: the cumulative total "
                     "is not comparable (settlements sweep failed or archive unreadable)")
    lines.append("")
    lines += (direction_text(direc) if direc is not None else
              ["== LONG OR SHORT EACH COIN == not priced this morning (see the task log)"])
    if png:
        lines.append("(the HTML part has the cumulative P&L chart)")
    lines.append("")
    lines.append(crypto_caps.summary_text(caps))
    lines += [f"!! {w}" for w in warnings]
    lines.append("")
    lines += caps_text(caps)
    lines += text_section("MONTHLY one-touch (KX*MAXMON/*MINMON)",
                          m_rows, m_tot, m_quiet, m_failed, m_health, dd("monthly"), *sec_dir["monthly"])
    lines.append("")
    lines += text_section("WEEKLY above/below (KX*D)",
                          w_rows, w_tot, w_quiet, w_failed, w_health, dd("weekly"), *sec_dir["weekly"])
    lines.append("")
    lines += text_section("DAILY above/below (KX*D, incl. yesterday's settle)",
                          d_rows, d_tot, d_quiet, d_failed, d_health, dd("daily"), *sec_dir["daily"])
    lines.append("")
    lines += text_section("ANNUAL touch+terminal (KX*MAXY/*MINY/*Y)",
                          a_rows, a_tot, a_quiet, a_failed, a_health, dd("annual"), *sec_dir["annual"])
    lines.append("")
    if cum is not None:
        lines += cumulative_text(cum, unreal_by, cum_tok, unreal_tok, arch)
        lines.append("")
        lines += cumulative_token_text(cum_tok, unreal_tok)
    else:
        lines.append("(cumulative tables unavailable this morning: "
                     "settlements sweep failed)")
    text = "\n".join(lines)

    # ---- html ---------------------------------------------------------------
    h = ['<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;color:#222">']
    h.append(f'<div style="font-size:17px;font-weight:600">Kalshi crypto MM'
             f' <span style="color:#888;font-weight:400">- {today_ct}</span></div>')
    fleet_dd_html = (f' <span style="font-size:14px;font-weight:400;color:#555">'
                     f'({dd_label} {_pnl_span(deltas["fleet"])})</span>'
                     if dd("fleet") else "")
    if cum_total is not None:
        cum_dd_html = (f' <span style="font-size:14px;font-weight:400;color:#555">'
                       f'({dd_label} {_pnl_span(deltas["cumulative"])})</span>'
                       if dd("cumulative") else "")
        h.append(f'<div style="font-size:21px;font-weight:700;margin:8px 0 2px">'
                 f'Cumulative P&amp;L: {_pnl_span(cum_total)}{cum_dd_html}</div>')
        fleet_line = (f'open fleet P&amp;L <b>{_pnl_span(grand_pnl)}</b>'
                      f'{fleet_dd_html} &nbsp;&middot;&nbsp; ')
    else:
        h.append(f'<div style="font-size:21px;font-weight:700;margin:8px 0 2px">'
                 f'Fleet P&amp;L: {_pnl_span(grand_pnl)}{fleet_dd_html}</div>')
        fleet_line = ''
    h.append(f'<div style="color:#555;margin-bottom:4px">{fleet_line}'
             f'realized {_pnl_span(grand["realized"])} &nbsp;&middot;&nbsp; '
             f'{html_escape(unreal_word)} {_pnl_span(grand["unrealized"])} &nbsp;&middot;&nbsp; '
             f'fees {grand["fees"]:,.2f}<br>'
             + (f'direction {_dir_html(direction_totals(direc)["total"], True)} per 1% rise of every '
                f'coin; all coins -10%: {_pnl_span(direction_totals(direc)["all-10"])} of a '
                f'${_risk.LIMIT_ALL_10:,.0f} limit, -20%: {_pnl_span(direction_totals(direc)["all-20"])} '
                f'of ${_risk.LIMIT_ALL_20:,.0f} (modelled)<br>' if direc is not None else
                'direction not priced this morning &nbsp;&middot;&nbsp; ')
             + f'exposure <b>${grand["exposure"]:,.2f}</b> &nbsp;&middot;&nbsp; '
             f'balance <b>{bal_str}</b></div>')
    if price_note:
        h.append(f'<div style="color:#555;font-size:13px;margin:2px 0 4px">'
                 f'{html_escape(price_note)}</div>')
    if warnings:
        h.append(f'<div style="color:#c0392b;font-weight:600;margin:2px 0 4px">&#9888; '
                 f'{len(warnings)} warning{"s" if len(warnings) != 1 else ""} below</div>')
    if drv is not None:
        h += drivers_html(drv, today_ct, spot, pos, settles)
    else:
        h.append('<div style="font-size:15px;font-weight:600;margin:14px 0 4px">What drove '
                 'P&amp;L</div><div style="color:#c0392b">Unavailable this morning: the cumulative '
                 'total is not comparable (settlements sweep failed or archive unreadable).</div>')
    h += (direction_html(direc) if direc is not None else
          ['<div style="font-size:15px;font-weight:600;margin:14px 0 4px">Long or short each coin'
           '</div><div style="color:#c0392b">Not priced this morning (see the task log).</div>'])
    h += chart_html(series, png)
    caps_ok = caps is not None and not caps["hits"] and not caps["blind"]
    h.append(f'<div style="margin:2px 0 4px;color:{"#0a7a2f" if caps_ok else "#c0392b"};'
             f'font-weight:{400 if caps_ok else 700}">'
             f'{html_escape(crypto_caps.summary_text(caps))}</div>')
    for w in warnings:
        h.append(f'<div style="color:#c0392b;font-weight:600;margin:6px 0">'
                 f'&#9888; {html_escape(w)}</div>')
    h += caps_html(caps)
    h += html_section("Monthly one-touch (KX*MAXMON / *MINMON)",
                      m_rows, m_tot, m_quiet, m_failed, m_health, dd("monthly"), *sec_dir["monthly"])
    h += html_section("Weekly above/below (KX*D)",
                      w_rows, w_tot, w_quiet, w_failed, w_health, dd("weekly"), *sec_dir["weekly"])
    h += html_section("Daily above/below (KX*D, incl. yesterday's settle)",
                      d_rows, d_tot, d_quiet, d_failed, d_health, dd("daily"), *sec_dir["daily"])
    h += html_section("Annual touch+terminal (KX*MAXY / *MINY / *Y)",
                      a_rows, a_tot, a_quiet, a_failed, a_health, dd("annual"), *sec_dir["annual"])
    if cum is not None:
        h += cumulative_html(cum, unreal_by, cum_tok, unreal_tok, arch)
        h += cumulative_token_html(cum_tok, unreal_tok)
    else:
        h.append('<div style="color:#c0392b;margin-top:8px">cumulative '
                 'tables unavailable this morning: settlements sweep failed</div>')
    h.append('</div>')
    cells_rec = (None if cells is None else
                 {"basis": basis, "cells": cells, "alt": {"basis": alt_b, "cells": alt_cells}})
    return text, "".join(h), snap, cells_rec, png


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test", action="store_true",
                    help="send now regardless of the sent-marker; do not write it")
    ap.add_argument("--dry", action="store_true",
                    help="build and print only: no email, marker or history")
    ap.add_argument("--html", metavar="FILE",
                    help="also write the email's HTML page to FILE (the chart beside it)")
    ap.add_argument("--backfill-cells", action="store_true",
                    help="fill digest_cells_history.json from digest-task.log, then exit")
    args = ap.parse_args(argv)

    if args.backfill_cells:
        added = backfill_cells_history()
        log(f"cells history: {len(added)} day(s) added from {DIGEST_LOG_PATH}"
            + (f" ({added[0]} .. {added[-1]})" if added else ""))
        return 0

    now_utc = datetime.now(timezone.utc)
    today_ct = now_utc.astimezone(CT).date()
    marker = os.path.join(STATUS_DIR, f"digest_sent_{today_ct}.marker")

    if not (args.test or args.dry) and os.path.exists(marker):
        log(f"digest already sent for {today_ct}; exiting")
        return 0

    # The 7am trigger can fire while the laptop is in Modern Standby with the
    # network radio off (observed 2026-07-12: task ran at 7:00:01 mid-standby,
    # exit 1, no email). Retry for up to ~40 minutes so the digest goes out
    # shortly after the machine wakes.
    body = html = snap = cells = png = None
    for attempt in range(1, 9):
        try:
            body, html, snap, cells, png = build_digest(now_utc)
            break
        except Exception as e:
            log(f"digest build attempt {attempt}/8 failed: {e!r}; retrying in 5min")
            if attempt == 8 or args.dry:
                log("giving up for today")
                return 1
            time.sleep(300)
    log("digest body:\n" + body)
    if args.html:
        page = html
        if png:
            png_path = os.path.splitext(args.html)[0] + ".png"
            with open(png_path, "wb") as f:
                f.write(png)
            page = html.replace(f"cid:{CHART_CID}", os.path.basename(png_path))
        with open(args.html, "w", encoding="utf-8") as f:
            f.write(page)
        log(f"digest HTML: {args.html}")
    if args.dry:
        return 0

    alerter = Alerter("FLEET", live=True)
    if not alerter.enabled:
        log("cannot send digest: alert credentials not configured")
        return 1
    ok = False
    for attempt in range(1, 9):
        ok = send_digest(alerter, body, f"Kalshi crypto MM digest {today_ct}", html, png)
        if ok:
            break
        log(f"digest send attempt {attempt}/8 failed; retrying in 5min")
        time.sleep(300)
    log(f"digest send: {'ok' if ok else 'FAILED'}")
    if ok and not args.test:
        with open(marker, "w") as f:
            f.write(now_utc.isoformat())
        record_pnl_history(today_ct, snap)
        if cells is not None:
            try:
                record_cells_history(today_ct, cells["cells"], now_utc,
                                     basis=cells["basis"], alt=cells["alt"])
            except OSError as e:
                log(f"! digest_cells_history.json not written ({e!r})")
        cutoff = today_ct - timedelta(days=7)
        for old in glob.glob(os.path.join(STATUS_DIR, "digest_sent_*.marker")):
            name = os.path.basename(old)[len("digest_sent_"):-len(".marker")]
            try:
                if datetime.strptime(name, "%Y-%m-%d").date() < cutoff:
                    os.remove(old)
            except (ValueError, OSError):
                pass
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
