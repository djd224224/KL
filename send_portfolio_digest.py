#!/usr/bin/env python3
r"""
send_portfolio_digest.py — 7:00 AM ET whole-account portfolio email.

One email covering the ENTIRE Kalshi account (every bot + manual trades):
a chart of daily profit, realized and estimated after rewards are paid out
(since 2026-10-10; it was account value, which jumps with every deposit),
the IMM's risk-controls table right under it (since 2026-10-03), then the
biggest movers since the prior morning by family / event (markets dropped
2026-10-10), grouped exactly as the IMM dashboard's Drivers table groups
them (imm_dashboard.family_of, since 2026-10-03; settled and unrealized
alike, ranked by the size of the move, realized and mark-to-mid split out).
(The "Settled since yesterday, by series" table was removed 2026-09-29.)

Under the day change, WHAT TO DO (since 2026-10-19, Jack: "share
recommendations on what I should do based on prior day trading
performance"; centred on yesterday since 2026-10-22): imm_advice() reads
the IMM dashboard's per-market days -- yesterday against the last month and
the last 7 full days, each P&L split into rewards, its own fills (and how
they lost: picked off, at settlement, or trending) and the positions it
already held -- and says what moved yesterday, then numbered
recommendations with their why: SHRINK a family, PAUSE / SHRINK a series
or a specific event whose quoting loses persistently, HOLD / TRIM a
family's open losers by what is left to lose, NO CHANGE on one bad day,
DOUBLE DOWN (x1.5) on a line that earns with light fills, was not just
sized up (since 2026-10-29) and passes the daily review's measured size
results (since 2026-12-28; kill PF_DD_GATE=0), KEEP what works;
then what is NEW THIS WEEK (lines, series and events first seen) and, at
the end of the email, EVERY LINE (MLB, Red Rocks, ...: a league, a group
or a series) with its call (since 2026-10-25). Kill: PF_ADVICE=0.

Then the IMM bot's section (since 2026-10-02, when its own 7:10 email was
cut): send_imm_digest.py --section-out, run as a child process (imm_section),
with the dashboard's yesterday / 7-day / 30-day figures; its PICK-OFF WINDOW
flag goes onto this subject, and its risk block (risk_text / risk_html) is
the one placed under the chart. Right under the risk block goes its Live A/B
tests block (ab_text / ab_html, since 2026-11-05; imm_live_tests: one card
per randomized test running, kill PF_LIVE_TESTS=0). Then the next 7 days
(next7_block, since 2026-12-28, kill PF_NEXT7=0) and the rewards paid against
modelled (imm_rewards_paid, same day, kill PF_PAID=0). A failed section is one
line saying so, never a held email. Kill: PF_IMM_SECTION=0 or --no-imm.

Day P&L per event (since 2026-09-29, replay_day): every fill and settlement
since the prior morning replayed per market, from the prior snapshot's own
positions and marks to today's: the cash those produced plus today's value
minus the prior value, split average-cost into realized (contracts that left
the book) and unrealized (contracts still held). The day change splits
exactly into that trading, the cash with no trade or settlement behind it
(reward credits; deposits apart), and Kalshi's valuation vs our mids. The
old event-rollup diff (positions endpoint realized + settlement lifetime
totals) double-counted events traded both ways that then settled.

Size (since 2026-12-28, Jack: "use the review's size limit and attach the
long tables"): Gmail shows about 102 KB of a message, so an email over
EMAIL_BUDGET is shortened, its reference tables first (FOLDS), and the whole
digest goes along as an attached file; a line at the top names what was
shortened. The plain-text part is always whole. Kill: PF_FIT=0.

Account value = cash + Kalshi's valuation of the open event contracts +
the perpetual-futures account's equity (the margin API, Jack 2026-09-28) +
the numbered subaccounts (10/9 on). The subaccounts are API-only, so the
Kalshi app shows the account value less them; the headline gives that
figure beside it (Jack 2026-10-28: "app shows 58.5k across main account and
perps", the email $59.6k).
The headline also carries, in parentheses, an ESTIMATE of the value once the
liquidity rewards already earned are paid out (imm_reward_recon.
unpaid_estimate: accrual in program periods still running or ended since
midnight ET yesterday, $1 floor per market per period, x each family's
paid/modelled ratio). Kalshi lists a reward only once it is paid, so it is
a model.
Under it, the TOTAL PROFIT (since 2026-10-04): the account value less every
dollar deposited plus every dollar withdrawn since the account opened
(fetch_transfers: /portfolio/deposits and /portfolio/withdrawals, read in
full each morning; a deposit the bank sent back, "returned", is left out),
with the same after-rewards estimate. The day change
leaves deposits and withdrawals out too: it is the day's change in total
profit, so the day's transfers are the move in the all-time totals the two
mornings recorded (day_transfers), not the transfers Kalshi dates inside
the day. The subject carries both, with the day's trading and reward
credits: "portfolio 2026-10-05: profit +$18.1k (day +$1.1k: trading
-$0.8k, rewards +$2.4k)".

State lives in portfolio_daily\:
    pf_snapshot_YYYY-MM-DD.json  - per-event E components (diff baseline)
    balance_history.csv          - date,cash,positions_value,cash_plus_own_marks,
                                   ...,released_collateral,account_value (chart,
                                   with the deposits read each morning)
Snapshots/history are written on the real morning run (at build time, so a
failed send still baselines tomorrow's diff); --test and --dry-run never
write them. First ever run has no baseline and reports P&L to date instead.
The real run also keeps the morning's account and day by bot in
run-logs\portfolio-digest\day_by_bot.json (since 2026-10-30) for the IMM
dashboard's Health tab, which reads the account live the same way
(build_portfolio from this morning's snapshot, day_split, account_summary).

ACCOUNT B (Jack 2027-01-01: "Build both"; the IMM is moving from account A to
account B). Everything above is account A and keeps its meaning. Account B is
read with its own key and the same code (build_portfolio, day_split); its
mornings are portfolio_daily\account_b_snapshot_YYYY-MM-DD.json and
account_b_history.csv. The email opens with A, B and both together, and B's day
split between its IMM and Jack's hand positions. If B cannot be read the email
says so and A's part goes out. IMM_REPORT_B=0 = the email as it was.
When the main bot moves to account B the two key pairs change places, and so do the
kept mornings (switch_accounts.py email): the first half is then account B's. Each
morning names its account's keys; one kept by the other account is never a day's start.

Idempotent via a sent-marker in run-logs\portfolio-digest\. Same
Modern-Standby retry loops as send_daily_digest.py (task can fire mid-sleep
with the radio off). Credentials: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD
(env, falling back to HKCU\Environment); Kalshi key per load_private_key.
Recipient: PF_DIGEST_TO (default the sending Gmail, ALERT_EMAIL_FROM) — email only, no SMS.
"""

import argparse
import base64
import csv
import glob
import json
import os
import re
import smtplib
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText


def _env_from_registry(name: str) -> str:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


for _v in ("ALERT_EMAIL_FROM", "ALERT_EMAIL_PASSWORD"):
    if not os.environ.get(_v):
        _val = _env_from_registry(_v)
        if _val:
            os.environ[_v] = _val

# Import AFTER the env fixup so the module-level cred constants pick them up.
import pytz  # noqa: E402
from crypto_touch_mm import log  # noqa: E402
import imm_dashboard as dash  # noqa: E402  (family_of: stdlib-only import)
import imm_next7  # noqa: E402
import imm_rewards_paid  # noqa: E402

ET = pytz.timezone("US/Eastern")
KL_DIR = r"C:\Users\jackd\Documents\KL"
DATA_DIR = os.path.join(KL_DIR, "portfolio_daily")
LOG_DIR = os.path.join(KL_DIR, "run-logs", "portfolio-digest")
HISTORY_CSV = os.path.join(DATA_DIR, "balance_history.csv")
# Settlements window: two mornings (+2h), so a settlement that raced the
# prior snapshot (feed lag) or a skipped day still gets picked up and
# flagged; already-baselined settlements diff to ~0 and drop out anyway.
LOOKBACK_H = float(os.environ.get("PF_LOOKBACK_H", "50"))
RECIPIENTS = [r.strip() for r in os.environ.get(
    "PF_DIGEST_TO", os.environ.get("ALERT_EMAIL_FROM", "")).split(",") if r.strip()]

# Chart + table colors (dataviz reference palette, light mode fixed for email).
C_EQUITY = "#2a78d6"     # series 1 blue — realized profit
C_EST = "#eb6834"        # series 2 orange — estimated profit (dashed)
C_INK = "#0b0b0b"
C_INK2 = "#52514e"
C_MUTED = "#898781"
C_GRID = "#e1e0d9"
C_AXIS = "#c3c2b7"
C_POS = "#0a7a2f"        # matches the other digests' green/red
C_NEG = "#c0392b"

TD = 'padding:5px 12px;border:1px solid #ddd;text-align:right;white-space:nowrap;'
TDL = 'padding:5px 12px;border:1px solid #ddd;text-align:left;'


def _f(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _esc(v) -> str:
    return (str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("·", "&middot;"))


def _pnl_span(v: float) -> str:
    color = C_POS if v > 0.005 else (C_NEG if v < -0.005 else "#777")
    return f'<span style="color:{color}">{v:+,.2f}</span>'


def _signed_usd(v: float) -> str:
    """+$1,234.56 / -$1,234.56."""
    return f"{'-' if v < -0.005 else '+'}${abs(v):,.2f}"


def _signed_k(v: float) -> str:
    """+$18.2k / -$0.7k: the subject line's dollars, in thousands."""
    k = round(v / 1000.0, 1)
    return "$0.0k" if k == 0 else f"{'-' if k < 0 else '+'}${abs(k):,.1f}k"


def event_from_ticker(ticker: str) -> str:
    """Fallback only (used when the markets endpoint can't tell us): Kalshi
    market tickers are <event>-<strike-suffix>; single-segment tickers are
    their own event."""
    return ticker.rsplit("-", 1)[0] if ticker.count("-") >= 2 else ticker


# Families as the IMM dashboard's Drivers table files them (Jack 2026-10-03:
# "mirror the family/event/market in the table in imm_dashboard.html#drivers
# when grouping families in the table in the email e.g. AI & tech, Company
# KPIs, Crypto, Elections"). The same function, imm_dashboard.family_of, fed
# the same inputs: Kalshi's series category from the bot's scan_series_meta
# places a series no name rule knows, exactly as the dashboard reads it. It
# replaces the fleet roll-ups ("High temps (KXHIGH*)", "NFL (KXNFL*)", ...)
# this table used since 8/14. The dashboard's fallback election list matched
# incentive_mm.election_series on all 362 series in the bot's book on 10/3,
# so the bot itself is not imported here.
IMM_STATE_PATH = os.path.join(KL_DIR, "run-logs", "incentive-mm", "imm_state.json")
_SERIES_CATS = None                # series -> Kalshi category, loaded once


def series_categories() -> dict:
    global _SERIES_CATS
    if _SERIES_CATS is None:
        try:
            with open(IMM_STATE_PATH, encoding="utf-8") as f:
                meta = json.load(f).get("scan_series_meta") or {}
            _SERIES_CATS = {k: str((v or {}).get("category") or "")
                            for k, v in meta.items()}
        except (OSError, ValueError, AttributeError):
            _SERIES_CATS = {}
    return _SERIES_CATS


def family_and_group(event_ticker: str):
    """(family, group) of an event ticker, the dashboard's two labels: the
    family is the table's top level (Econ & rates, Crypto, ...), the group
    the label the dashboard prints beside an event (CPI & inflation, Treasury
    yields, ...; the series itself where no group applies)."""
    series = event_ticker.split("-", 1)[0]
    return dash.family_of(series, series_categories().get(series, ""))


def family_for(event_ticker: str) -> str:
    return family_and_group(event_ticker)[0]


# The day by bot (Jack 2026-10-22: "in the email, clearly show daily only
# split between IMM vs crypto vs weather vs other"). Each event row of the
# day goes to the bot that holds it: the IMM when its own book on the
# dashboard has the event (a position now, or a day row yesterday or today:
# the dashboard tracks the IMM's own fills only, so its rain, snow and BTC-vs
# markets stay the IMM's), else the crypto fleets for a crypto asset's
# series, the weather bots for the temperature dailies, and "other" for the
# rest (the cloud mention bots, hand trades). Reward credits are the IMM's
# (Kalshi's liquidity incentives), the perpetuals the crypto side's, and each
# numbered subaccount its own bot's. Kalshi's pricing vs our mids is a gap
# between two valuations, no bot's P&L, so it keeps its own line and the
# lines still add up to the day change.
BY_BOT_ENABLED = os.environ.get("PF_BY_BOT", "1") != "0"
BOTS = ("IMM", "Crypto", "Weather", "Other")
CRYPTO_ASSETS = ("BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "HYPE", "ZEC")
WEATHER_PREFIXES = ("KXHIGH", "KXLOWT", "KXTEMP")   # high_temp / low_temp bots, hourly temps
SUBACCOUNT_BOTS = {1: "Other",      # nfl_snipe_bot, since 10/09
                   2: "Weather"}    # the KXTEMPMIAH hourly-temp live test (halted 10/16)
SUBACCOUNT_NAMES = {1: "NFL sniper", 2: "hourly temp"}
# Kalshi's exchange shards (exchange_index) as /exchange/status names them.
# New events land on one by category and each shard holds its own cash
# (memory: kalshi-exchange-shards).
SHARD_NAMES = {0: "Default", 1: "Combos", 2: "Crypto & commodities",
               3: "Tennis, baseball, basketball"}


def imm_book_events(D, today_str: str, ev_map=None):
    """Event tickers in the IMM bot's own book across the digest's 7am -> 7am
    window: a position now, or a dashboard day row (own fills, re-marks,
    settlements, rewards) on the ET day before today_str or on today_str.
    None without a dashboard.

    ev_map (build_portfolio's pf["ev_map"], ticker -> event) adds each
    ticker's event under the name the digest's rows carry, as the replay
    names it (the map, else event_from_ticker). The dashboard's "ev" is the
    bot's event_ticker, which for some markets is another name (the series
    for KXMEDICAIDWORKHOUSE-26NOV, KXPRESRUN-28's legs): without the map
    those rows fell to Other (2026-11-08: 30 events, -$1,138)."""
    if not D:
        return None
    mk = D.get("markets") or {}
    days = D.get("days") or {}
    y = (datetime.strptime(today_str, "%Y-%m-%d").date() - timedelta(days=1)).isoformat()
    tickers = {t for t, m in mk.items() if abs(_f((m or {}).get("pos"))) > 1e-9}
    for d in (y, today_str):
        tickers |= set((days.get(d) or {}).get("m") or {})
    out = {(mk.get(t) or {}).get("ev") or event_from_ticker(t) for t in tickers}
    if ev_map is not None:
        out |= {ev_map.get(t) or event_from_ticker(t) for t in tickers}
    return out


def bot_of_event(event_ticker: str, imm_events) -> str:
    """Which of BOTS a day row belongs to (see BY_BOT_ENABLED above)."""
    if imm_events and event_ticker in imm_events:
        return "IMM"
    series = event_ticker.split("-", 1)[0]
    if any(series.startswith("KX" + a) for a in CRYPTO_ASSETS):
        return "Crypto"
    if series.startswith(WEATHER_PREFIXES):
        return "Weather"
    return "Other"


# ----------------------------------------------------------------------------
# Data pulls
# ----------------------------------------------------------------------------

def fetch_unsettled_positions(client):
    """All unsettled positions account-wide. Returns (events, mkt_pos):
    events: ev -> {"realized": $, "fees": $, "exposure": $};
    mkt_pos: ticker -> {"pos": contracts, "cost": $ paid for them}."""
    events, mkt_pos = {}, {}
    cursor = None
    pages = 0
    while True:
        resp = client.get_positions(limit=200, cursor=cursor,
                                    settlement_status="unsettled")
        for ev in resp.get("event_positions") or []:
            t = ev.get("event_ticker")
            if t:
                events[t] = {"realized": _f(ev.get("realized_pnl_dollars")),
                             "fees": _f(ev.get("fees_paid_dollars")),
                             "exposure": _f(ev.get("event_exposure_dollars"))}
        for p in resp.get("market_positions") or []:
            pos = _f(p.get("position"))
            if abs(pos) > 0.0001 and p.get("ticker"):
                mkt_pos[p["ticker"]] = {"pos": pos,
                                        "cost": _f(p.get("market_exposure_dollars"))}
        pages += 1
        cursor = resp.get("cursor") or None
        if not cursor or pages > 100:
            break
    log(f"positions: {len(events)} unsettled events, "
        f"{len(mkt_pos)} open market positions ({pages} pages)")
    return events, mkt_pos


def collateral_returned(events, mkt_pos) -> float:
    """Collateral Kalshi has handed back on open positions: the markets'
    exposure summed less their events' exposure. Across mutually exclusive
    outcomes (vote-share buckets, awards, "who finishes 4th") at most one NO
    can lose, so Kalshi releases the guaranteed part up front, and takes it
    back when the positions change or settle (2026-10-09: Quebec 4th place,
    NO on three parties, settled with cash $100 under its revenue). The cash
    moves with no fill or settlement behind it, and Kalshi's portfolio_value
    is the positions at their last trade less this amount (10/9 19:37Z:
    $21,285.24 + $2,859.57 = $24,144.81 against $24,143.54 at the last
    trades), so a release lifts the cash and lowers the valuation alike: no
    gain, and no reward. Before 10/10 it read as reward credits (Jack: "the
    reward credit is wrong in the email")."""
    return round(sum(r["cost"] for r in mkt_pos.values())
                 - sum(e.get("exposure", 0.0) for e in events.values()), 2)


def event_refunds(events, mkt_pos, ev_of) -> dict:
    """event -> the collateral Kalshi has refunded on its open positions:
    the event's markets' exposure less the event's own exposure, i.e.
    collateral_returned event by event (Jack 2026-10-22: "Make email movers
    table treat refunds the same as kalshi ui"). Markets go to their events
    by the markets endpoint's event_ticker (ev_of); a ticker-prefix split had
    read negatives on 10/09. On 10/22 13:53 ET: 101 events, $6,295.95, the
    account figure to the cent, none negative."""
    cost = {}
    for tk, r in mkt_pos.items():
        ev = ev_of(tk)
        cost[ev] = cost.get(ev, 0.0) + r["cost"]
    out = {}
    for ev, c in cost.items():
        if ev in events:
            ref = round(c - _f(events[ev].get("exposure")), 2)
            if abs(ref) >= 0.005:
                out[ev] = ref
    return out


def shard_split(bal, cash, kalshi_pv, cash_by, mkt_pos, mark_info, lasts, refunds, ev_of):
    """The main account's money shard by shard (Jack 2026-11-06: "include
    how much $ is in each shard and how it ladders to the total account
    value"): [{"shard", "name", "cash", "positions", "total"}] for shards 0-3
    and any other one in use, adding up to the cash and Kalshi's
    portfolio_value to the cent, plus "resid". None without a breakdown.

    Cash is held per shard. /portfolio/balance's balance_breakdown, read
    with balance_dollars, is member-wide: its shard 0 holds the numbered
    subaccounts' cash too ($1,091.55 on 11/06). So shards 1+ are their
    breakdown less the subaccounts' cash there (cash_by, from the
    subaccounts read), and shard 0 is the rest of the primary's
    balance_dollars. Positions go to their market's shard (exchange_index on
    the markets read; unknown -> 0) at the last trade, less the collateral
    Kalshi has returned on their event, which is how Kalshi's portfolio_value
    values them. What that leaves of Kalshi's own figure ("resid": a market
    with no trade on record sits at its mid here, the reads are seconds
    apart) goes to shard 0, so the ladder ties."""
    bd = {}
    for x in (bal or {}).get("balance_breakdown") or []:
        try:
            bd[int(x.get("exchange_index"))] = _f(x.get("balance"))
        except (TypeError, ValueError):
            continue
    if not bd:
        return None
    shards = sorted(set(SHARD_NAMES) | set(bd))
    sub_cash = {}
    for n, by in (cash_by or {}).items():
        if int(n):
            for sh, v in by.items():
                sub_cash[int(sh)] = sub_cash.get(int(sh), 0.0) + _f(v)
    c = {sh: round(bd.get(sh, 0.0) - sub_cash.get(sh, 0.0), 2) for sh in shards if sh}
    c[0] = round(cash - sum(c.values()), 2)
    pos, ev_shard = {sh: 0.0 for sh in shards}, {}
    for tk, rec in mkt_pos.items():
        sh = (mark_info.get(tk) or {}).get("shard")
        sh = int(sh) if sh is not None else 0
        pos.setdefault(sh, 0.0)
        ev_shard.setdefault(ev_of(tk), sh)
        last = lasts.get(tk)
        q = rec["pos"]
        pos[sh] += (rec["cost"] if last is None
                    else q * last if q > 0 else -q * (1.0 - last))
    for ev, ref in (refunds or {}).items():
        sh = ev_shard.get(ev, 0)
        pos[sh] = pos.get(sh, 0.0) - ref
    p = {sh: round(v, 2) for sh, v in pos.items() if sh}
    resid = round(kalshi_pv - sum(p.values()) - pos.get(0, 0.0), 2)
    p[0] = round(kalshi_pv - sum(p.values()), 2)
    out = [{"shard": sh, "name": SHARD_NAMES.get(sh, f"shard {sh}"),
            "cash": c.get(sh, 0.0), "positions": p.get(sh, 0.0),
            "total": round(c.get(sh, 0.0) + p.get(sh, 0.0), 2)}
           for sh in sorted(set(c) | set(p))
           if sh in SHARD_NAMES or abs(c.get(sh, 0.0)) >= 0.005 or abs(p.get(sh, 0.0)) >= 0.005]
    log("by shard: " + "; ".join(f"{r['shard']} {r['name']} cash {r['cash']:,.2f} + positions "
                                 f"{r['positions']:,.2f}" for r in out)
        + f" (Kalshi valuation not placed by market, in shard 0: {resid:+,.2f})")
    return {"rows": out, "resid": resid}


def net_of_refund(realized, value_d, value_now, refund_now, refund_prior):
    """A movers row the way Kalshi books a refund: the open value net of the
    event's refund (as Kalshi's positions value), the refund's cash in
    realized as it comes and goes back; the day (realized + value_d) is
    unchanged. refund_prior None (the prior morning did not record refunds)
    leaves realized / unrealized as they are and only nets the open value."""
    if refund_prior is not None:
        d = refund_now - refund_prior
        realized, value_d = realized + d, value_d - d
    return round(realized, 2), round(value_d, 2), round(value_now - refund_now, 2)


def fetch_recent_settlements(client, cutoff_utc: datetime):
    """Settlement records newer than cutoff (newest-first API; stop early)."""
    out = []
    cursor = None
    pages = 0
    while True:
        resp = client.get_portfolio_settlements(limit=200, cursor=cursor)
        batch = resp.get("settlements") or []
        done = False
        for s in batch:
            ts = s.get("settled_time") or ""
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            except ValueError:
                continue
            if dt < cutoff_utc:
                done = True
                break
            out.append(s)
        pages += 1
        cursor = resp.get("cursor") or None
        if done or not cursor or not batch or pages > 50:
            break
    log(f"settlements: {len(out)} in the last {LOOKBACK_H:.0f}h")
    return out


def fetch_perps(client):
    """Kalshi perpetual futures ("perps": the margin API, /margin/*, same key
    and signing as event contracts). Value = every subaccount's
    account_equity summed -- its cash plus unsettled P&L; settled_funds is
    the cash alone and already inside it (9/28: 99.85 + 25.09 of equity on
    99.15 settled funds, one KXBTCPERP position). Kalshi's portfolio_value
    covers event contracts only, so nothing is counted twice. None when the
    balance read fails."""
    try:
        bal = client.get("/margin/balance")
    except Exception as e:
        log(f"! perps balance read failed: {e}")
        return None
    subs = bal.get("subaccount_balances") or []
    out = {"equity": round(sum(_f(x.get("account_equity")) for x in subs), 2),
           "settled_funds": round(_f(bal.get("settled_funds")), 2),
           "positions": []}
    try:
        for p in client.get("/margin/positions").get("positions") or []:
            q = _f(p.get("position"))
            if abs(q) > 1e-9:
                out["positions"].append({
                    "ticker": p.get("market_ticker") or "?", "position": q,
                    "unrealized": round(_f(p.get("unrealized_pnl")), 2)})
    except Exception as e:
        log(f"! perps positions read failed: {e}")
    return out


def fetch_subaccounts(client):
    """The numbered subaccounts (nfl_snipe_bot trades live in subaccount 1
    since 2026-10-09, funded from the primary). The primary's balance and
    portfolio_value leave them out, so a move between the primary and a
    subaccount read as cash that left with no trade behind it: on 10/9 the
    $300 funding showed as reward credits +53.24 for +353.24 (Jack: "the
    reward credit is wrong in the email").

    {"equity": $ over every numbered subaccount (its cash + Kalshi's
    portfolio_value, as the primary), "accounts": {n: $}, "parts": {n:
    {"cash": $, "positions": $}}, "cash_by": {n: {shard: $}} (n = 0 is the
    primary), "moves": [(ts, $ into the primary)], "moves_by": [(ts, n, $
    that left subaccount n)]}, None when a read fails."""
    try:
        bals = client.get("/portfolio/subaccounts/balances").get("subaccount_balances") or []
        moves, moves_by = [], []
        for t in client.get("/portfolio/subaccounts/transfers").get("transfers") or []:
            amt = _f(t.get("amount_cents")) / 100.0
            src, dst = int(t.get("from_subaccount") or 0), int(t.get("to_subaccount") or 0)
            if (src == 0) != (dst == 0):          # numbered <-> numbered nets to 0
                moves.append((_f(t.get("created_ts")), amt if dst == 0 else -amt))
            # per subaccount, for the day by bot: (ts, n, $ that left
            # subaccount n; - = arrived in it), whichever account sent it
            for n, a in ((src, amt), (dst, -amt)):
                if n:
                    moves_by.append((_f(t.get("created_ts")), n, a))
        cash_by = {}
        for b in bals:
            n, sh = int(b.get("subaccount_number") or 0), int(b.get("exchange_index") or 0)
            cash_by.setdefault(n, {})[sh] = round(
                cash_by.get(n, {}).get(sh, 0.0) + _f(b.get("balance")), 4)
        accounts, parts = {}, {}
        for n in sorted({int(b.get("subaccount_number") or 0) for b in bals} - {0}):
            b = client.get("/portfolio/balance", params={"subaccount": n})
            c, pv = _f(b.get("balance_dollars")), _f(b.get("portfolio_value")) / 100.0
            accounts[n] = round(c + pv, 2)
            parts[n] = {"cash": round(c, 2), "positions": round(accounts[n] - round(c, 2), 2)}
    except Exception as e:
        log(f"! subaccount read failed: {e!r}")
        return None
    return {"equity": round(sum(accounts.values()), 2), "accounts": accounts,
            "parts": parts, "cash_by": cash_by, "moves": moves, "moves_by": moves_by}


def estimate_unpaid_rewards(client, now_utc):
    """imm_reward_recon.unpaid_estimate, never fatal: None on any failure,
    and the headline then simply carries no after-rewards figure."""
    try:
        if KL_DIR not in sys.path:
            sys.path.append(KL_DIR)     # the script's own dir wins
        import imm_reward_recon as rr
        rr.payout_floor.load(rr.STATUS_DIR)     # $1.00, or $0.01 a day once it is in force
        est = rr.unpaid_estimate(client, now_utc)
        log(f"unpaid rewards (est.): ${est['total']:,.2f} = model "
            f"${est['raw']:,.2f} on {est['market_periods']} market-periods, "
            f"{est['markets']} markets, since {est['since']}")
        return est
    except Exception as e:
        log(f"! unpaid-rewards estimate failed: {e!r}")
        return None


def fetch_fills(client, t0: datetime, t1: datetime):
    """Every account fill in [t0, t1], all shards, oldest first."""
    out, cursor = [], None
    for _page in range(200):
        p = {"min_ts": int(t0.timestamp()), "max_ts": int(t1.timestamp()),
             "limit": 200}
        if cursor:
            p["cursor"] = cursor
        resp = client.get("/portfolio/fills", params=p)
        out += resp.get("fills") or []
        cursor = resp.get("cursor") or None
        if not cursor:
            break
    out.sort(key=lambda f: (int(f.get("ts") or 0), f.get("created_time") or ""))
    log(f"fills: {len(out)} since the prior morning")
    return out


# Transfer statuses left out of the deposited / withdrawn totals: the money
# never reached the account (failed ... pending), or it came and went back
# (TRANSFER_SENT_BACK). A bank (ACH) deposit can be applied, credited and
# counted, then "returned" by the bank days later, when Kalshi takes the cash
# back out: the $1,000 started 11/07 17:15Z counted as deposited on the 11/08
# email, went back on 11/10, and still counted, so the 11/11 email read the
# cash that left as a day loss and as reward credits ("day -$1.4k: trading
# -$0.9k, rewards -$0.5k"; Jack 2026-11-11: "^wrong, i had a $1k deposit that
# was rejected yesterday"). Left out, the all-time total falls by it the first
# morning Kalshi lists it returned, and day_transfers takes that fall out of
# the day like a withdrawal.
TRANSFER_SENT_BACK = frozenset(("returned", "reversed", "refunded", "charged_back",
                                "chargeback", "voided", "void"))
TRANSFER_LEFT_OUT = TRANSFER_SENT_BACK | frozenset((
    "failed", "cancelled", "canceled", "rejected", "declined", "expired", "pending"))
# a sent-back transfer started this many days ago or less is named in the log
TRANSFER_LOG_DAYS = 30


def fetch_transfers(client):
    """Every deposit and withdrawal since the account opened, as [(ts, $)]:
    deposits positive, withdrawals negative. None when either read fails:
    the day change then lumps them in with credits, and the headline has no
    total profit. Transfers in TRANSFER_LEFT_OUT are left out: failed,
    cancelled, rejected and still pending, and those sent back (a returned
    bank deposit). On 10/4 that was 12 deposits back to 2026-02-08 and no
    withdrawals, but every page is read anyway."""
    out = []
    recent = time.time() - TRANSFER_LOG_DAYS * 86400
    for path, sign in (("/portfolio/deposits", 1.0), ("/portfolio/withdrawals", -1.0)):
        cursor = None
        for _page in range(50):
            p = {"limit": 200}
            if cursor:
                p["cursor"] = cursor
            try:
                resp = client.get(path, params=p)
            except Exception as e:
                log(f"! {path} read failed: {e!r}")
                return None
            items = next((v for v in resp.values() if isinstance(v, list)), [])
            for it in items:
                status = str(it.get("status") or "").lower()
                amt = _f(it.get("amount_cents")) / 100.0
                if status in TRANSFER_LEFT_OUT:
                    started = _f(it.get("created_ts"))
                    if status in TRANSFER_SENT_BACK and started >= recent:
                        day = datetime.fromtimestamp(started, timezone.utc).strftime("%Y-%m-%d")
                        log(f"left out of the {path.rsplit('/', 1)[-1]}: ${amt:,.2f} "
                            f"({it.get('type') or '?'}, started {day}), {status}")
                    continue
                if status != "applied":
                    log(f"! {path.rsplit('/', 1)[-1]}: ${amt:,.2f} counted with "
                        f"status {status!r}")
                ts = _f(it.get("finalized_ts") or it.get("created_ts"))
                out.append((ts, sign * amt))
            cursor = resp.get("cursor") or None
            if not cursor or not items:
                break
    return out


def sum_transfers(transfers, t0, t1: datetime):
    """(deposited $, withdrawn $) among fetch_transfers' records with
    t0 < ts <= t1; t0 None = since the account opened."""
    lo = float("-inf") if t0 is None else t0.timestamp()
    amts = [a for ts, a in transfers if lo < ts <= t1.timestamp()]
    return (round(sum(a for a in amts if a > 0), 2),
            round(-sum(a for a in amts if a < 0), 2))


def day_transfers(transfers, prior, deposited, withdrawn, t0, t1: datetime):
    """Net $ deposited (+) / withdrawn (-) since the prior morning, for the
    day change: the move in the all-time totals the two mornings recorded,
    so the day is exactly the move in total profit. Not the transfers dated
    t0 < ts <= t1: Kalshi dates a deposit when it is STARTED and leaves it out
    while pending, so a bank (ACH) deposit that clears days later fell in no
    day. The $500 started 10/10 cleared overnight 10/15 -> 10/16 and its cash
    read as reward credits: "day -$0.2k, rewards +$1.2k" where total profit
    fell $740.68 and Kalshi credited $671.86 (Jack 2026-10-17: "10/16 had
    profit at $28.6k but only saw -$200 on the day so what explains the $700
    drop"). A prior morning that recorded no totals falls back to the dated
    window; None when today's transfer read failed."""
    if transfers is None or deposited is None or withdrawn is None:
        return None
    p_dep, p_wd = (prior or {}).get("deposited"), (prior or {}).get("withdrawn")
    if p_dep is not None and p_wd is not None:
        return round((deposited - withdrawn) - (_f(p_dep) - _f(p_wd)), 2)
    dep, wd = sum_transfers(transfers, t0, t1)
    return round(dep - wd, 2)


def side_value(pos: float, mark, cost: float) -> float:
    """What `pos` contracts are worth at a YES mark (pos > 0 = YES, < 0 =
    NO), the way the snapshot values them; no mark = at cost."""
    if mark is None:
        return cost
    m = _f(mark)
    return pos * m if pos > 0 else -pos * (1.0 - m)


def replay_day(start, fills, settlements, end, ev_of, flows=None):
    """Each event's P&L since the prior morning, from what actually happened
    to each market (Jack 2026-09-29: "double confirm that the 'Biggest
    movers since yesterday, by family' is accurate. i dont trust it").

    start: ticker -> (pos, value) at the prior snapshot's marks (pos > 0 =
    YES, < 0 = NO); fills: account fills since then, oldest first;
    settlements: settlement records since then; end: ticker -> (pos, value)
    now, at today's marks; ev_of: ticker -> event ticker.

    Kalshi's semantics, verified 2026-09-28 by replaying a day of fills to
    the positions endpoint with zero mismatches: `book_side` is relative to
    the YES book (bid = +YES at yes_price, ask = -YES at yes_price, opening
    NO at 1 - yes when no YES is held; the action/side labels are
    misleading); YES/NO pairs pay $1 at the fill that nets them; a
    settlement's `revenue` is the NET position's payout only. The old
    method added lifetime settlement totals on top of the prior snapshot's
    cumulative realized, so an event traded both ways and then settled
    counted its earlier realized P&L twice (9/29: Rotten Tomatoes -256.60
    shown against -9.02 real; -868.60 for the day against -536.28).

    Average cost per market, starting from the prior mark: `realized` = the
    contracts that left the book (sold, netted or settled) against that
    basis, `value_d` = what is still held, valued now, against the same
    basis, so realized + value_d is the day's P&L exactly and sums to
    cash + value now - value at the prior morning.

    Returns (events, cash, mismatches, settled): events maps event ->
    {"realized", "value_d"}; cash = the day's trading + settlement cash;
    mismatches = markets whose replayed position disagrees with `end`;
    settled = event -> set of market results.

    flows (a list, optional) gets each cash move as it happens, for the
    dashboard's cash chart (Jack 2026-11-14: "a time series chart view of
    cash balance and how it's changing throughout the day e.g. what families
    are drawing cash or adding cash"): (ts, ticker, kind, $, fill_id), kind
    "buy" (a fill that opened contracts: cash out), "sell" (one that closed
    or netted them: cash in) or "settle" (a settlement's payout); a fill's
    fee rides on its last part. The moves add up to `cash` exactly."""
    st = {}
    for tk, (q, v) in start.items():
        st[tk] = {"q": q, "basis": v, "real": 0.0}
    cash = 0.0
    settled = {}
    stream = [(int(f.get("ts") or 0), 0, f) for f in fills]
    for s in settlements:
        t = datetime.fromisoformat((s.get("settled_time") or "").replace("Z", "+00:00"))
        stream.append((int(t.timestamp()), 1, s))
    stream.sort(key=lambda x: (x[0], x[1]))
    for at, kind, x in stream:
        tk = x.get("ticker") or x.get("market_ticker") or ""
        d = st.setdefault(tk, {"q": 0.0, "basis": 0.0, "real": 0.0})
        if kind == 1:
            pay = _f(x.get("revenue")) / 100.0 - _f(x.get("fee_cost"))
            d["real"] += pay - d["basis"]
            cash += pay
            if flows is not None:
                flows.append((at, tk, "settle", pay, None))
            d["q"] = d["basis"] = 0.0
            d["settled"] = x.get("market_result") or "?"
            settled.setdefault(ev_of(tk), set()).add(d["settled"])
            continue
        n, p, q = _f(x.get("count_fp")), _f(x.get("yes_price_dollars")), d["q"]
        parts = []                                       # (kind, $) for flows
        if x.get("book_side") == "bid":                  # +YES at p
            k = min(n, -q) if q < 0 else 0.0             # closes NO at 1 - p
            if k > 0:
                cb = d["basis"] * k / -q
                d["real"] += k * (1.0 - p) - cb
                d["basis"] -= cb
                cash += k * (1.0 - p)
                parts.append(["sell", k * (1.0 - p)])
                q += k
            if n - k > 0:
                d["basis"] += (n - k) * p
                cash -= (n - k) * p
                parts.append(["buy", -(n - k) * p])
                q += n - k
        else:                                            # -YES at p
            k = min(n, q) if q > 0 else 0.0              # sells YES held
            if k > 0:
                cb = d["basis"] * k / q
                d["real"] += k * p - cb
                d["basis"] -= cb
                cash += k * p
                parts.append(["sell", k * p])
                q -= k
            if n - k > 0:                                # opens NO at 1 - p
                d["basis"] += (n - k) * (1.0 - p)
                cash -= (n - k) * (1.0 - p)
                parts.append(["buy", -(n - k) * (1.0 - p)])
                q -= n - k
        d["q"] = q
        fee = _f(x.get("fee_cost"))
        d["real"] -= fee
        cash -= fee
        if flows is not None:
            if not parts:
                parts.append(["buy", 0.0])
            parts[-1][1] -= fee
            for kd, amt in parts:
                flows.append((at, tk, kd, amt, x.get("fill_id") or x.get("trade_id")))
    events, mismatches = {}, []
    for tk in set(st) | set(end):
        d = st.get(tk) or {"q": 0.0, "basis": 0.0, "real": 0.0}
        q_end, v_end = end.get(tk, (0.0, 0.0))
        if abs(d["q"] - q_end) > 0.011:
            mismatches.append(tk)
        e = events.setdefault(ev_of(tk), {"realized": 0.0, "value_d": 0.0})
        e["realized"] += d["real"]
        e["value_d"] += v_end - d["basis"]
    return events, round(cash, 2), mismatches, settled


def fetch_market_info(client, tickers):
    """ticker -> {"event": ..., "yes_bid": $, "yes_ask": $, "last": $,
    "shard": exchange_index, "when": imm_next7's record} in chunks. Missing
    tickers just aren't in the result."""
    info = {}
    tickers = sorted(set(tickers))
    for i in range(0, len(tickers), 50):
        chunk = tickers[i:i + 50]
        try:
            resp = client.get_markets(tickers=",".join(chunk), limit=len(chunk))
        except Exception as e:
            log(f"! get_markets chunk failed ({e}); {len(chunk)} tickers unmapped")
            continue
        for m in resp.get("markets") or []:
            info[m.get("ticker")] = {
                "event": m.get("event_ticker") or "",
                "yes_bid": _f(m.get("yes_bid_dollars")),
                "yes_ask": _f(m.get("yes_ask_dollars")),
                "last": _f(m.get("last_price_dollars")),
                "shard": m.get("exchange_index"),
                "when": imm_next7.market_record(m),      # its dates and strike (next7_block)
            }
    return info


# incentive_mm.MARK_WIDE_SPREAD_CENTS, off the bot's own knob: a two-sided
# book this many cents wide or wider marks at the last trade clamped inside
# its touch, not the mid (Jack 2026-10-01, "Yes, at 50c+"); 0 = off.
MARK_WIDE_SPREAD_CENTS = int(os.environ.get("IMM_MARK_WIDE_SPREAD", "50"))


def side_live(px: float) -> bool:
    """True when a YES bid or ask off a market read (dollars) is a real
    resting level. Kalshi reads an empty bid as $0 and an empty ask as
    $1.00, and nobody can trade at either, so only a price strictly inside
    (0, $1) is a side."""
    return 0.0 < px < 1.0


def wide_book(bid: float, ask: float) -> bool:
    """A two-sided touch (dollars) MARK_WIDE_SPREAD_CENTS or wider: its mid
    is no more a price than the $1.00 placeholder."""
    return (MARK_WIDE_SPREAD_CENTS > 0
            and round(100.0 * (ask - bid), 6) >= MARK_WIDE_SPREAD_CENTS)


def _yes_mark_src(bid: float, ask: float, last: float):
    """(yes_mark, the rule that set it): "mid", "wide", "one_sided" or
    "last" (an empty book); (None, None) when there is no price."""
    has_bid, has_ask = side_live(bid), side_live(ask)
    if has_bid and has_ask:
        if last > 0.0 and wide_book(bid, ask):
            return min(max(last, bid), ask), "wide"
        return (bid + ask) / 2.0, "mid"
    if not last > 0.0:
        return None, None
    if has_bid:
        return max(last, bid), "one_sided"
    if has_ask:
        return min(last, ask), "one_sided"
    return last, "last"


def yes_mark(bid: float, ask: float, last: float):
    """The YES mark ($) of a held position off one market read (yes_bid,
    yes_ask, last_price in dollars), or None when the read carries no price.
    incentive_mm.touch_mark_cents's rule, kept local because importing the
    bot reads its config from the environment. A two-sided book marks at the
    mid, or, MARK_WIDE_SPREAD_CENTS or wider, at the last trade clamped
    inside the touch (the mid if it never traded). A one-sided book marks at
    the last trade clamped to the live side: max(last, bid) with only a bid,
    min(last, ask) with only an offer. An empty book (a closed or settled
    market reads 0 / 1.00) marks at the last trade. Until 2026-10-01 the
    empty ask's $1.00 was averaged in -- KXDDCOLDBREW-26OCT02-T4.45 had a
    stray 5c bid, no offer and a 97c last trade, marked (0.05 + 1.00) / 2 =
    52.5c, and settled YES -- and a 1/70 book under a 1c last trade
    (KXDKNGAPP-26OCT08-T185) marked at its 35.5c mid."""
    return _yes_mark_src(bid, ask, last)[0]


# THE MARK BASIS (Jack 2026-10-22: "Why not move to last-trade pricing in
# email, so it's consistent with kalshi UI?" -> "Everything last trade").
# Open positions are valued at each market's last trade, Kalshi's own
# valuation (its portfolio_value is the positions at their last trade less
# the collateral it has handed back), so the trading lines, the movers table
# and the day by bot add up to the day the Kalshi UI shows, and the
# reconciling line shrinks to a residual (a market that never traded keeps
# its mid-rule mark; the reads are seconds apart). The day needs the prior
# morning's last trades: after a snapshot that did not record them (the
# mid-basis mornings before 10/23) the day stays on the mid basis, so no
# event reads the one-time re-pricing as a move. A stale last trade is
# Kalshi's number too: 10/22 had a 30Y Treasury strike at a 69c print under
# a 0/10c book. PF_MARK_BASIS=mid restores the mids (yes_mark).
MARK_BASIS = os.environ.get("PF_MARK_BASIS", "last").strip().lower()


def last_marks(tickers, mark_info, mid_marks):
    """Each open position's YES mark ($) at its market's last trade; the
    mid-basis mark (mid_marks) where the market has no trade on record."""
    out = {}
    for tk in tickers:
        last = _f((mark_info.get(tk) or {}).get("last"))
        if last > 0.0:
            out[tk] = last
        elif tk in mid_marks:
            out[tk] = mid_marks[tk]
    return out


def day_basis(prior) -> str:
    """The day's mark basis: "last" when MARK_BASIS asks for it and the
    prior snapshot recorded its last trades, else "mid"."""
    if MARK_BASIS != "last" or not prior or not prior.get("lasts_recorded"):
        return "mid"
    return "last"


def start_values(prior_tickers, basis: str):
    """(ticker -> (pos, value) at the prior morning, ticker -> event): each
    prior position valued on the day's basis (its recorded last trade on
    "last", its mid-rule mark otherwise; at cost without either)."""
    start, ev_map = {}, {}
    for ev, tks in (prior_tickers or {}).items():
        for tk, r in tks.items():
            q = _f(r.get("pos"))
            m = r.get("mark")
            if basis == "last" and r.get("last") is not None:
                m = r.get("last")
            start[tk] = (q, side_value(q, m, _f(r.get("cost"))))
            ev_map[tk] = ev
    return start, ev_map


def mark_positions(tickers, mark_info, prior_marks):
    """(marks, mark_src): each open position's YES mark ($) off today's
    market read (yes_mark), else the prior snapshot's mark, else None = at
    cost (unrealized 0 for that leg -- neutral, never a fake loss).
    mark_src counts the rule behind each mark: "wide" (a 50c+ book),
    "one_sided" and "last" (an empty book) are all off the last trade."""
    marks = {}
    mark_src = {"mid": 0, "wide": 0, "one_sided": 0, "last": 0,
                "carried": 0, "at_cost": 0}
    for tk in tickers:
        mi = mark_info.get(tk) or {}
        mark, src = _yes_mark_src(mi.get("yes_bid", 0.0), mi.get("yes_ask", 0.0),
                                  mi.get("last", 0.0))
        if mark is not None:
            marks[tk] = mark
            mark_src[src] += 1
        elif tk in prior_marks:
            marks[tk] = _f(prior_marks[tk])
            mark_src["carried"] += 1
        else:
            marks[tk] = None
            mark_src["at_cost"] += 1
    return marks, mark_src


# ----------------------------------------------------------------------------
# Whose account, whose mornings (Jack 2027-01-01: "Yes", to the portfolio email fix)
# ----------------------------------------------------------------------------
# The email signed with the fleet's key. Once the main bot moves to the second account
# (MIRROR_RUNBOOK.md, Phase 3) both of its halves would have read the old one. It now asks
# imm_two_accounts for the main bot's account, as the other half does. The kept mornings
# change places then too (switch_accounts.py email); until they have, a morning that names
# the OTHER account's keys is no start for the day, and nothing is written over it.

def build_client():
    """The main account's signed client: the account the main IMM bot runs on."""
    import imm_two_accounts as two
    return two.reads_as("a").signed_client()


def account_key_ids(client):
    """The account behind a client, by its API keys (the first 8 characters of each id):
    kept in its mornings. None when the list does not load."""
    try:
        got = client.get("/api_keys").get("api_keys") or []
        return sorted({str(k.get("api_key_id") or "")[:8] for k in got} - {""}) or None
    except Exception as e:  # noqa: BLE001
        log(f"! the account's key list not read: {e!r}")
        return None


def slot_key_ids() -> dict:
    """{"a": ids, "b": ids}: B's only when there are two accounts to report."""
    import imm_two_accounts as two
    out = {"a": None, "b": None}
    try:
        if "b" in two.accounts(a_dir=IMM_STATUS_DIR):
            out["a"] = account_key_ids(build_client())
            out["b"] = account_key_ids(two.reads_as("b").signed_client())
    except Exception as e:  # noqa: BLE001
        log(f"! whose mornings these are was not checked: {e!r}")
    return out


def is_other_accounts(prior, ids, slot: str) -> bool:
    """Is this kept morning the other account's? Only on proof: it names a key of the other
    account and none of this one's (a rotated key alone is never that)."""
    kept = set((prior or {}).get("account") or [])
    mine, other = ids.get(slot) or [], ids.get("b" if slot == "a" else "a") or []
    return bool(kept & set(other)) and not kept & set(mine)


KEPT_NOTE = ("the kept mornings are still the other account's, so this account's day starts "
             "tomorrow and nothing was saved: run switch_accounts.py email --do")


# ----------------------------------------------------------------------------
# Snapshot store
# ----------------------------------------------------------------------------

def snapshot_path(d) -> str:
    return os.path.join(DATA_DIR, f"pf_snapshot_{d}.json")


def load_prior_snapshot(today_str: str):
    """Newest snapshot strictly older than today (ET)."""
    best = None
    for p in glob.glob(os.path.join(DATA_DIR, "pf_snapshot_*.json")):
        m = re.search(r"pf_snapshot_(\d{4}-\d{2}-\d{2})\.json$", p)
        if m and m.group(1) < today_str and (best is None or m.group(1) > best[0]):
            best = (m.group(1), p)
    if not best:
        return None
    try:
        with open(best[1], encoding="utf-8") as f:
            snap = json.load(f)
        log(f"prior snapshot: {best[0]} ({len(snap.get('events') or {})} events)")
        return snap
    except Exception as e:
        log(f"! prior snapshot {best[1]} unreadable: {e}")
        return None


# THE EQUITY COLUMN, RENAMED (north star C1; review R-261210-18, Jack 2026-12-11:
# "do north-star steps"). The 4th column was "equity": cash + our own marks of
# the positions. Kalshi releases collateral early on positions that cannot both
# pay; that cash is already in "cash", while our marks value the positions
# gross, so the column counted the released collateral twice: $21,938 on
# 12/10, exactly positions_value - kalshi_positions_value (to the cent on
# 12/09-12/11). It is now "cash_plus_own_marks" (never the account or the
# profit), and two columns join at the end: "released_collateral" (the
# snapshot's collateral_returned: cash Kalshi takes back as the positions change
# or settle) and "account_value" (history_account_value: cash + Kalshi's own
# valuation + the perps + the numbered subaccounts -- the one scoreboard). A
# file written before 12/11 reads its "equity" header as cash_plus_own_marks.
HISTORY_COLS = ["date", "cash", "positions_value", "cash_plus_own_marks",
                "kalshi_positions_value", "perps_equity", "unpaid_rewards_est",
                "subs_equity", "deposited", "withdrawn",
                "released_collateral", "account_value"]
# The first morning whose snapshot records collateral_returned
COLLATERAL_RECORDED_FROM = "2026-10-05"
# The first morning whose snapshot records the all-time deposited / withdrawn
# totals (the total-profit headline, 10/4 pm). History rows written before
# those columns existed are filled from their morning's snapshot.
TOTALS_RECORDED_FROM = "2026-10-05"


def load_history():
    rows = []
    if os.path.exists(HISTORY_CSV):
        with open(HISTORY_CSV, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                gross = r.get("cash_plus_own_marks")
                if gross in (None, ""):
                    gross = r.get("equity")        # the header before 12/11 (C1)
                try:
                    row = {"date": r["date"], "cash": float(r["cash"]),
                           "positions_value": float(r["positions_value"]),
                           "cash_plus_own_marks": float(gross)}
                except (KeyError, ValueError, TypeError):
                    continue
                try:        # column added 8/14 pm; older rows have it blank
                    row["kalshi_positions_value"] = float(
                        r.get("kalshi_positions_value") or "")
                except ValueError:
                    row["kalshi_positions_value"] = ""
                for k in ("perps_equity", "unpaid_rewards_est",    # 9/28 on
                          "subs_equity",                           # 10/9 on
                          "deposited", "withdrawn",                # 10/17 on
                          "released_collateral", "account_value"):  # 12/11 on (C1)
                    try:
                        row[k] = float(r.get(k) or "")
                    except ValueError:
                        row[k] = ""
                rows.append(row)
    # C1: rows from before the two new columns. The account value is the row's
    # own history_account_value; the released collateral is its morning's
    # snapshot's (from COLLATERAL_RECORDED_FROM). The next real write keeps both.
    for row in rows:
        if row["account_value"] == "":
            row["account_value"] = round(history_account_value(row), 2)
        if row["released_collateral"] != "" or row["date"] < COLLATERAL_RECORDED_FROM:
            continue
        try:
            with open(snapshot_path(row["date"]), encoding="utf-8") as f:
                snap = json.load(f)
        except (OSError, ValueError):
            continue
        if snap.get("collateral_returned") is not None:
            row["released_collateral"] = round(_f(snap["collateral_returned"]), 2)
    # Rows from before the deposited / withdrawn columns: their morning's
    # snapshot recorded the totals that run read (from TOTALS_RECORDED_FROM)
    for row in rows:
        if row["date"] < TOTALS_RECORDED_FROM or "" not in (row["deposited"],
                                                             row["withdrawn"]):
            continue
        try:
            with open(snapshot_path(row["date"]), encoding="utf-8") as f:
                snap = json.load(f)
        except (OSError, ValueError):
            continue
        if snap.get("deposited") is not None and snap.get("withdrawn") is not None:
            row["deposited"] = round(_f(snap["deposited"]), 2)
            row["withdrawn"] = round(_f(snap["withdrawn"]), 2)
    rows.sort(key=lambda r: r["date"])
    return rows


def upsert_history(rows, today_str, cash, pos_value, cash_plus_own_marks, kalshi_pv,
                   perps_equity=None, unpaid=None, subs_equity=None,
                   deposited=None, withdrawn=None, released=None):
    """The morning's row. Its 5th argument is cash + our own marks (pf["equity"]):
    the cash_plus_own_marks column, never the account (C1). account_value is
    history_account_value of the row itself; released = collateral_returned."""
    rows = [r for r in rows if r["date"] != today_str]
    row = {"date": today_str, "cash": round(cash, 2),
           "positions_value": round(pos_value, 2),
           "cash_plus_own_marks": round(cash_plus_own_marks, 2),
           "kalshi_positions_value": round(kalshi_pv, 2),
           "perps_equity": "" if perps_equity is None else round(perps_equity, 2),
           "unpaid_rewards_est": "" if unpaid is None else round(unpaid, 2),
           "subs_equity": "" if subs_equity is None else round(subs_equity, 2),
           "deposited": "" if deposited is None else round(_f(deposited), 2),
           "withdrawn": "" if withdrawn is None else round(_f(withdrawn), 2),
           "released_collateral": "" if released is None else round(_f(released), 2)}
    row["account_value"] = round(history_account_value(row), 2)
    rows.append(row)
    rows.sort(key=lambda r: r["date"])
    return rows


def write_history(rows):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(HISTORY_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_COLS)
        w.writeheader()
        w.writerows(rows)


# ----------------------------------------------------------------------------
# Portfolio build
# ----------------------------------------------------------------------------

def build_portfolio(now_utc: datetime, prior_before: str = None, with_unpaid: bool = True,
                    client=None, load_prior=None):
    """Returns a dict with everything the email needs (and the snapshot).
    The day runs from the newest snapshot dated before prior_before (default
    today: the email's 7am yesterday -> 7am today). The IMM dashboard's live
    read passes tomorrow, so its day starts at this morning's snapshot, and
    with_unpaid=False: the unpaid-rewards estimate scans the day's cycle logs
    (~6 minutes on 10/29). client / load_prior: another account's signed
    client and its own prior snapshot (account_b); default account A's."""
    today_str = str(now_utc.astimezone(ET).date())
    client = build_client() if client is None else client

    bal = client.get_balance()
    cash = _f(bal.get("balance_dollars"))
    kalshi_pv = _f(bal.get("portfolio_value")) / 100.0   # Kalshi's own valuation
    ev_roll, mkt_pos = fetch_unsettled_positions(client)
    collat = collateral_returned(ev_roll, mkt_pos)
    log(f"collateral Kalshi has returned on open positions: ${collat:,.2f}")
    cutoff = now_utc - timedelta(hours=LOOKBACK_H)
    settlements = fetch_recent_settlements(client, cutoff)
    prior = (load_prior or load_prior_snapshot)(prior_before or today_str)
    prior_events = dict((prior or {}).get("events") or {})
    prior_marks = dict((prior or {}).get("marks") or {})

    # Group settlements by event (records carry event_ticker natively).
    settled_events = {}                      # ev -> [settlement, ...]
    for s in settlements:
        ev = s.get("event_ticker") or event_from_ticker(s.get("ticker") or "")
        if ev:
            settled_events.setdefault(ev, []).append(s)

    # Events with settlements but no unsettled presence (fully settled since
    # the prior snapshot, or opened AND settled inside the window). Once an
    # event settles it is archived out of /portfolio/positions entirely
    # (verified 2026-08-14: settlement_status="all" returns nothing), so
    # their realized comes from the settlement records themselves — revenue
    # minus the settled contracts' cost — added on top of the prior
    # snapshot's cumulative. Only settlements NEWER than the prior snapshot
    # count, so the overlapping lookback window can't double-count.
    prior_created = None
    if prior:
        try:
            prior_created = datetime.strptime(
                prior.get("created_utc", ""), "%Y-%m-%dT%H:%M:%SZ"
            ).replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    carried_dead = set()      # settled long ago, nothing new: prune from snapshot
    ev_counted = {}           # ev -> settlement keys already folded into realized
    for ev, setts in settled_events.items():
        if ev in ev_roll:
            continue          # unsettled rollup is already cumulative incl. settled strikes
        y = prior_events.get(ev)
        y_counted = set((y or {}).get("counted") or [])
        new_setts, new_keys = [], []
        for s in setts:
            try:
                ts = datetime.fromisoformat(
                    (s.get("settled_time") or "").replace("Z", "+00:00"))
            except ValueError:
                continue
            key = f'{s.get("ticker")}@{s.get("settled_time")}'
            if y_counted:
                # arithmetic chain: exact dedupe, so the window can be generous
                fresh = (key not in y_counted
                         and (prior_created is None
                              or ts > prior_created - timedelta(hours=6)))
            else:
                # prior state came from the positions rollup, which was
                # cumulative through the snapshot moment: strictly newer only
                fresh = prior_created is None or ts > prior_created
            if fresh:
                new_setts.append(s)
                new_keys.append(key)
        if not y and not new_setts:
            continue          # settled before the baseline; already accounted
        # Settlement P&L per market = net-side payout (`revenue` covers ONLY
        # the net position) + $1 per paired yes/no contract (pairs cash at
        # settlement — they are the bots' frozen inventory, never realized
        # earlier) - cost of both sides. Verified against the positions
        # rollup 2026-08-14 (KXBTCD-26AUG1417: formula +194.07 vs +189.61
        # marked just before settlement).
        spnl = sum(_f(s.get("revenue")) / 100.0
                   + min(_f(s.get("yes_count_fp")), _f(s.get("no_count_fp")))
                   - _f(s.get("yes_total_cost_dollars"))
                   - _f(s.get("no_total_cost_dollars")) for s in new_setts)
        sfees = sum(_f(s.get("fee_cost")) for s in new_setts)
        ev_roll[ev] = {"realized": (y["realized"] if y else 0.0) + round(spnl, 2),
                       "fees": (y["fees"] if y else 0.0) + round(sfees, 2)}
        ev_counted[ev] = sorted(y_counted | set(new_keys))[-200:]
        if y and not new_setts:
            carried_dead.add(ev)


    # Mark every open position: the mid of a two-sided book, else the last
    # trade clamped inside a 50c+ book or to the live side of a one-sided
    # one, else yesterday's mark, else at cost (unrealized 0 for that leg —
    # neutral, never a fake loss).
    mark_info = fetch_market_info(client, list(mkt_pos))
    marks, mark_src = mark_positions(mkt_pos, mark_info, prior_marks)
    # the day's basis (MARK_BASIS): the last trades once the prior morning
    # recorded them; both marks go into the snapshot either way
    lasts = last_marks(mkt_pos, mark_info, marks)
    mark_basis = day_basis(prior)      # (`basis` below is each event's cost)
    val_marks = lasts if mark_basis == "last" else marks

    # Group open value + cost basis by event.
    ev_value, ev_basis, ev_tickers = {}, {}, {}
    tk_end, tk_event = {}, {}          # per market, for the day replay
    for tk, rec in mkt_pos.items():
        pos, cost = rec["pos"], rec["cost"]
        ev = (mark_info.get(tk) or {}).get("event") or event_from_ticker(tk)
        mark = val_marks.get(tk)
        if mark is None:
            val = cost                     # marked at cost: unrealized 0
        else:
            val = pos * mark if pos > 0 else -pos * (1.0 - mark)
        tk_end[tk] = (pos, val)
        tk_event[tk] = ev
        ev_value[ev] = ev_value.get(ev, 0.0) + val
        ev_basis[ev] = ev_basis.get(ev, 0.0) + cost
        mid_mark, last = marks.get(tk), lasts.get(tk)
        ev_tickers.setdefault(ev, {})[tk] = {
            "pos": pos, "cost": round(cost, 2),
            "mark": None if mid_mark is None else round(mid_mark, 4),
            "last": None if last is None else round(last, 4)}
    # Kalshi's collateral refunds by event: the movers table nets them out of
    # the open values as Kalshi's UI does (net_of_refund)
    refunds = event_refunds(ev_roll, mkt_pos,
                            lambda tk: tk_event.get(tk) or event_from_ticker(tk))

    # Prior events now absent everywhere (no open legs, no settlement trail):
    # can't tell a data gap from an ancient settlement — flag, don't guess.
    unreadable = [ev for ev in sorted(prior_events)
                  if ev not in ev_roll and ev not in ev_value]

    # Today's per-event P&L components and the snapshot. Per-event
    # P&L-to-date = value - basis (unrealized) + realized - fees; the day
    # table diffs this against yesterday's snapshot, so a plain buy at the
    # market is P&L-neutral (cash became contracts of equal value).
    events_today = {}
    for ev in set(ev_roll) | set(ev_value):
        roll = ev_roll.get(ev) or {"realized": 0.0, "fees": 0.0}
        value = ev_value.get(ev, 0.0)
        basis = ev_basis.get(ev, 0.0)
        if (abs(roll["realized"]) < 0.005 and abs(roll["fees"]) < 0.005
                and abs(value) < 0.005 and abs(basis) < 0.005
                and ev not in prior_events):
            continue                       # never traded, nothing at stake
        events_today[ev] = {"realized": round(roll["realized"], 2),
                            "fees": round(roll["fees"], 2),
                            "value": round(value, 2),
                            "basis": round(basis, 2)}
        if ev in ev_counted:
            events_today[ev]["counted"] = ev_counted[ev]
        if ev in refunds:
            events_today[ev]["refund"] = refunds[ev]

    positions_value = round(sum(e["value"] for e in events_today.values()), 2)
    equity = round(cash + positions_value, 2)

    # Perpetuals (Jack 2026-09-28: "include the value of perps as well in
    # portfolio value"). A failed read carries the prior morning's value,
    # flagged, rather than dropping it out of the account value.
    perps = fetch_perps(client)
    perps_stale = False
    if perps is not None:
        perps_equity = perps["equity"]
    elif (prior or {}).get("perps_equity") is not None:
        perps_equity, perps_stale = _f(prior["perps_equity"]), True
    else:
        perps_equity = None
    # Numbered subaccounts, the same way: a failed read carries the prior
    # value, flagged, and leaves the day's moves unknown (sub_moves None).
    subs = fetch_subaccounts(client)
    subs_stale = False
    if subs is not None:
        subs_equity = subs["equity"] if subs["accounts"] else None
    elif (prior or {}).get("subs_equity") is not None:
        subs_equity, subs_stale = _f(prior["subs_equity"]), True
    else:
        subs_equity = None
    equity_kalshi = round(cash + kalshi_pv, 2)
    account_value = round(equity_kalshi + (perps_equity or 0.0)
                          + (subs_equity or 0.0), 2)
    # the main account shard by shard (cash + open positions), tying to the
    # cash and Kalshi's portfolio_value: the ladder under the headline
    shards = shard_split(bal, cash, kalshi_pv, (subs or {}).get("cash_by"), mkt_pos,
                         mark_info, lasts, refunds,
                         lambda tk: tk_event.get(tk) or event_from_ticker(tk))
    unpaid = estimate_unpaid_rewards(client, now_utc) if with_unpaid else None

    # Total profit (Jack 2026-10-04: "at the top also show total profit,
    # excluding deposits/withdrawals"): the account value less every dollar
    # deposited, plus every dollar withdrawn, since the account opened. The
    # same read splits the day's transfers out of the day change below.
    transfers = fetch_transfers(client)
    deposited = withdrawn = total_profit = None
    if transfers is not None:
        deposited, withdrawn = sum_transfers(transfers, None, now_utc)
        total_profit = round(account_value - deposited + withdrawn, 2)
        log(f"total profit {total_profit:+,.2f} = account value "
            f"{account_value:,.2f} - deposited {deposited:,.2f} + withdrawn "
            f"{withdrawn:,.2f}")

    snapshot = {"date": today_str,
                "created_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "cash": round(cash, 2), "positions_value": positions_value,
                "equity": equity,
                "kalshi_positions_value": round(kalshi_pv, 2),
                "equity_kalshi": equity_kalshi,
                "perps_equity": perps_equity, "perps_stale": perps_stale,
                "perps_positions": (perps or {}).get("positions"),
                "subs_equity": subs_equity, "subs_stale": subs_stale,
                "collateral_returned": collat,
                "subs": None if subs is None else {
                    str(n): v for n, v in subs["accounts"].items()},
                "account_value": account_value,
                "shards": shards,
                # every ticker carries its last trade from here on (MARK_BASIS)
                "lasts_recorded": True, "mark_basis": mark_basis,
                "refunds_recorded": True,            # events carry "refund"
                "unpaid_rewards_est": (unpaid or {}).get("total"),
                "deposited": deposited, "withdrawn": withdrawn,
                "total_profit": total_profit,
                "events": {ev: e for ev, e in events_today.items()
                           if ev not in carried_dead},
                "tickers": ev_tickers,
                "marks": {tk: m for tk, m in ((t, marks.get(t)) for t in mkt_pos)
                          if m is not None}}

    # Day-over-day rows: replay_day over every fill and settlement since the
    # prior morning (2026-09-29), starting from the prior snapshot's own
    # per-market positions and marks and ending at today's. The legacy
    # event-rollup diff below is kept only for a prior snapshot without
    # per-market positions (none since 8/14).
    rows, no_trade_cash, net_transfers, replay_info = [], None, None, None
    sub_moves = sub_moves_by = None
    # every cash move of the replay, timed (replay_day's flows): the IMM
    # dashboard's cash chart; None when there was no replay
    cash_flows = None
    # ticker -> the event name the rows carry (pf["ev_map"]): day by bot maps
    # the IMM's tickers through it, since the bot's own event_ticker can be
    # another name for the same market (KXMEDICAIDWORKHOUSE-26NOV's is the
    # series; 2026-11-08 that filed 30 IMM events, -$1,138, under Other)
    ev_names = dict(tk_event)
    prior_tickers = (prior or {}).get("tickers")
    if prior and prior_created is not None and prior_tickers:
        start, ev_map = start_values(prior_tickers, mark_basis)
        win_setts = []
        for s in settlements:
            ts = datetime.fromisoformat((s.get("settled_time") or "").replace("Z", "+00:00"))
            if prior_created < ts <= now_utc:
                win_setts.append(s)
                if s.get("event_ticker"):
                    ev_map.setdefault(s.get("ticker") or "", s["event_ticker"])
        ev_map.update(tk_event)
        ev_names = ev_map
        fills = fetch_fills(client, prior_created, now_utc)
        cash_flows = []
        evs, trade_cash, mism, settled_now = replay_day(
            start, fills, win_setts, tk_end,
            lambda tk: ev_map.get(tk) or event_from_ticker(tk), flows=cash_flows)
        if mism:
            log(f"! replay: {len(mism)} market(s) disagree with the positions "
                f"endpoint: {', '.join(sorted(mism)[:8])}")
        prior_names = set(prior_tickers) | set(prior_events)
        prior_val = {}
        for tk, (_q, v) in start.items():
            prior_val[ev_map[tk]] = prior_val.get(ev_map[tk], 0.0) + v
        prior_refunds = bool(prior.get("refunds_recorded"))
        for ev, e in evs.items():
            realized, value_d = round(e["realized"], 2), round(e["value_d"], 2)
            day = round(realized + value_d, 2)
            if abs(day) < 0.005 and abs(realized) < 0.005 and abs(value_d) < 0.005:
                continue
            gross_now = round(ev_value.get(ev, 0.0), 2)
            realized, value_d, value_now = net_of_refund(
                realized, value_d, gross_now, refunds.get(ev, 0.0),
                _f((prior_events.get(ev) or {}).get("refund")) if prior_refunds else None)
            if ev in settled_now:
                note = "settled " + "/".join(sorted(settled_now[ev]))
            elif ev not in prior_names:
                note = "new"
            elif abs(gross_now) < 0.005 and abs(prior_val.get(ev, 0.0)) >= 0.005:
                note = "closed"
            else:
                note = ""
            rows.append({"event": ev, "day": day, "realized": realized,
                         "value_d": value_d, "value_now": value_now, "note": note})
        no_trade_cash = round(cash - _f(prior.get("cash")) - trade_cash, 2)
        net_transfers = day_transfers(transfers, prior, deposited, withdrawn,
                                      prior_created, now_utc)
        if subs is not None:
            sub_moves = round(sum(a for ts, a in subs["moves"]
                                  if prior_created.timestamp() < ts <= now_utc.timestamp()), 2)
            sub_moves_by = {}
            for ts, n, a in subs.get("moves_by") or []:
                if prior_created.timestamp() < ts <= now_utc.timestamp():
                    sub_moves_by[n] = round(sub_moves_by.get(n, 0.0) + a, 2)
        check = (sum(r["day"] for r in rows) - trade_cash
                 - (sum(v for _, v in tk_end.values()) - sum(v for _, v in start.values())))
        replay_info = {"fills": len(fills), "settlements": len(win_setts),
                       "mismatches": len(mism), "trade_cash": trade_cash}
        log(f"replay: {len(fills)} fills, {len(win_setts)} settlements, "
            f"{len(mism)} mismatches; trading cash {trade_cash:+,.2f}, cash with "
            f"no trade behind it {no_trade_cash:+,.2f}, transfers "
            f"{'n/a' if net_transfers is None else f'{net_transfers:+,.2f}'}, "
            f"into the primary from subaccounts "
            f"{'n/a' if sub_moves is None else f'{sub_moves:+,.2f}'}; "
            f"rows vs cash+value check {check:+.2f}")
    else:
        def P(e):
            return (e["value"] - e.get("basis", 0.0)) + e["realized"] - e["fees"]

        empty = {"realized": 0.0, "fees": 0.0, "value": 0.0, "basis": 0.0}
        for ev in set(events_today) | set(prior_events):
            t = events_today.get(ev) or empty
            y = prior_events.get(ev) or empty
            if ev in unreadable:
                continue
            day = P(t) - P(y)
            d_realized = (t["realized"] - t["fees"]) - (y["realized"] - y["fees"])
            d_unreal = ((t["value"] - t.get("basis", 0.0))
                        - (y["value"] - y.get("basis", 0.0)))
            if abs(day) < 0.005 and abs(d_unreal) < 0.005 and abs(d_realized) < 0.005:
                continue
            if ev in settled_events:
                results = {(s.get("market_result") or "?") for s in settled_events[ev]}
                note = "settled " + "/".join(sorted(results))
            elif ev not in prior_events:
                note = "new"
            elif abs(t["value"]) < 0.005 and abs(y["value"]) >= 0.005:
                note = "closed"
            else:
                note = ""
            rows.append({"event": ev, "day": round(day, 2),
                         "realized": round(d_realized, 2), "value_d": round(d_unreal, 2),
                         "value_now": t["value"], "note": note})
    rows.sort(key=lambda r: -r["day"])

    log(f"marks: {mark_src} | basis {mark_basis} | Kalshi values positions ${kalshi_pv:,.2f} "
        f"(+ ${collat:,.2f} collateral returned) vs our "
        f"{'last trades' if mark_basis == 'last' else 'mids'} "
        f"${positions_value:,.2f}"
        + (f" | unreadable: {', '.join(unreadable)}" if unreadable else ""))
    return {"today": today_str, "cash": round(cash, 2),
            "positions_value": positions_value, "equity": equity,
            "kalshi_positions_value": round(kalshi_pv, 2),
            "equity_kalshi": equity_kalshi,
            "perps_equity": perps_equity, "perps": perps,
            "perps_stale": perps_stale, "subs_equity": subs_equity,
            "subs": subs, "subs_stale": subs_stale, "sub_moves": sub_moves,
            "sub_moves_by": sub_moves_by,
            "collateral_returned": collat,
            "collateral_d": (None if (prior or {}).get("collateral_returned") is None
                             else round(collat - _f(prior["collateral_returned"]), 2)),
            "account_value": account_value, "shards": shards,
            "unpaid": unpaid, "deposited": deposited, "withdrawn": withdrawn,
            "total_profit": total_profit, "transfers": transfers,
            "rows": rows, "snapshot": snapshot, "prior": prior,
            "mark_src": mark_src, "unreadable": unreadable, "mark_basis": mark_basis,
            "refunds_total": round(sum(refunds.values()), 2),
            "n_settlements": len(settlements),
            "no_trade_cash": no_trade_cash, "net_transfers": net_transfers,
            "replay": replay_info, "ev_map": ev_names,
            "cash_flows": cash_flows,
            # the dashboard's "where the cash is tied up" (Jack 2026-11-14:
            # "include the top events/markets that ties up cash (in case i
            # need to emergency unwind it)"): each open market with its touch,
            # and Kalshi's exposure per event (its cost less the collateral
            # handed back)
            "open_positions": {tk: {"ev": tk_event.get(tk) or event_from_ticker(tk),
                                    "pos": rec["pos"], "cost": round(rec["cost"], 4),
                                    "bid": (mark_info.get(tk) or {}).get("yes_bid"),
                                    "ask": (mark_info.get(tk) or {}).get("yes_ask"),
                                    "mark": marks.get(tk),
                                    "shard": (mark_info.get(tk) or {}).get("shard")}
                               for tk, rec in mkt_pos.items()},
            "event_exposure": {ev: e["exposure"] for ev, e in ev_roll.items()
                               if e.get("exposure") is not None},
            # what next7_block reads beside open_positions
            "settle_inputs": {"now": now_utc.timestamp(), "lasts": lasts, "refunds": refunds,
                              "when": {tk: m["when"] for tk, m in mark_info.items() if m.get("when")}},
            "first_run": prior is None}


# ----------------------------------------------------------------------------
# The next 7 days (Jack 2026-12-28: "add a 'next 7 days' block. Cover
# settlements with dollars at risk, test read dates and program end dates")
# ----------------------------------------------------------------------------
# imm_next7 has the date and at-risk rules and the words. The settlements are
# the whole account's, off this run's own market read; the program ends and the
# dated tests and re-checks come from the daily review's evidence (section 1d).
NEXT7_ENABLED = os.environ.get("PF_NEXT7", "1") != "0"


def next7_block(pf: dict, today_str: str, review=None) -> dict:
    """What imm_next7 prints for the 7 ET days from today, plus "review": the ET
    day of the evidence the programs and dates come from. `review`:
    review_evidence's (day, evidence), read here when None."""
    lo, hi = imm_next7.window(today_str)
    out = {"from": lo, "to": hi}
    x = pf.get("settle_inputs") or {}
    titles = load_event_titles()
    try:
        out["settle"] = imm_next7.settlements(
            {tk: {"pos": p["pos"], "paid": p["cost"], "px": (x.get("lasts") or {}).get(tk)}
             for tk, p in pf["open_positions"].items()},
            x["when"], x["now"], lo, lambda ev: imm_next7.group_name(family_and_group(ev)),
            lambda ev, m: titles.get(ev) or imm_next7.plain(m or ev), floors=x["refunds"])
    except Exception as e:                        # the programs and dates still print
        out["settle"] = {"error": f"{type(e).__name__}: {e}"[:200]}
        log(f"! next 7 days, settlements: {e!r}")
    day, ev = review if review is not None else review_evidence(today_str)
    n7 = (ev or {}).get("next7") or {}
    why = n7.get("error") or (None if n7 else "no daily review evidence from the last "
                              f"{ADVICE_DD_EV_DAYS} days" if day is None
                              else f"the {day} review did not collect them")
    out.update(review=day, programs={"error": why} if why else n7.get("programs"),
               dates=n7.get("dates") or [], dates_error=why or n7.get("dates_error"))
    return out


def next7_source(n7: dict) -> str:
    """The line that says whose book and whose dates these are."""
    return ("Settlements: the whole account at Kalshi's last trades, this morning's read. "
            + (f"Programs and dates: the {imm_next7.day_label(n7['review'])} daily review."
               if n7.get("review") else "Programs and dates: no daily review to read."))


# Rewards paid against modelled (Jack 2026-12-28: "compare them by finished
# program period"): imm_rewards_paid has the words, imm_reward_recon wrote the
# figures at 07:50 ET the day before.
PAID_ENABLED = os.environ.get("PF_PAID", "1") != "0"


def rewards_paid() -> dict:
    """reward_calibration.json's `recent` block; {} when it cannot be read."""
    try:
        with open(os.path.join(IMM_STATUS_DIR, "reward_calibration.json"), encoding="utf-8") as f:
            return json.load(f).get("recent") or {}
    except (OSError, ValueError, AttributeError) as e:
        log(f"! rewards paid against modelled not read: {e!r}")
        return {}


# ----------------------------------------------------------------------------
# Chart
# ----------------------------------------------------------------------------

def history_account_value(r) -> float:
    """A balance_history row's account value on Kalshi's own positions
    valuation (Jack 8/14: "value it based on Kalshi"); rows predating that
    column fall back to our marks (cash_plus_own_marks, the old "equity").
    Perpetuals are in from 9/28, numbered subaccounts from 10/9 (earlier rows
    have none recorded)."""
    return ((r["cash"] + r["kalshi_positions_value"]
             if isinstance(r.get("kalshi_positions_value"), float) else r["cash_plus_own_marks"])
            + sum(r[k] for k in ("perps_equity", "subs_equity")
                  if isinstance(r.get(k), float)))


def profit_series(history, transfers, today=None, today_profit=None):
    """[(date, realized, estimated)], one per history row: realized = that
    morning's account value less every dollar deposited, plus every dollar
    withdrawn, by 7:00 ET (the headline's total profit; `today`'s point is
    `today_profit` exactly), estimated = realized + that morning's
    unpaid-rewards estimate, None before 9/29 when it was not recorded.

    The deposits are the totals that morning's own run recorded, where it
    did (Jack 2026-10-17: "Fix it"). Re-read today, Kalshi dates a deposit
    when it was started: the $500 ACH begun 10/10 that cleared overnight
    10/15 -> 10/16 netted out of 10/11-10/15, whose account values never held
    its cash, and plotted them $500 low. Rows with no recorded totals still
    net the transfers dated by 7:00 ET."""
    out = []
    for r in history:
        d = datetime.strptime(r["date"], "%Y-%m-%d").date()
        if r["date"] == today and today_profit is not None:
            profit = today_profit
        elif (isinstance(r.get("deposited"), float)
              and isinstance(r.get("withdrawn"), float)):
            profit = round(history_account_value(r) - r["deposited"] + r["withdrawn"], 2)
        else:
            dep, wd = sum_transfers(transfers, None,
                                    ET.localize(datetime(d.year, d.month, d.day, 7)))
            profit = round(history_account_value(r) - dep + wd, 2)
        unpaid = r.get("unpaid_rewards_est")
        out.append((d, profit,
                    round(profit + unpaid, 2) if isinstance(unpaid, float) else None))
    return out


def render_chart(history, transfers, out_png: str, today=None,
                 today_profit=None) -> bool:
    """Daily profit, two lines (Jack 2026-10-10: "instead of chart of account
    value, show 2 lines: Realized profit (+$23,916.81) / Estimated profit
    (est. +$27,021.04 after rewards are paid out)"). No deposit history
    today = no chart: profit can't be told from a deposit without it."""
    if transfers is None:
        log("! deposit history unread; sending without the profit chart")
        return False
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt
        from matplotlib.ticker import FuncFormatter
    except Exception as e:
        log(f"! matplotlib unavailable ({e}); sending without chart")
        return False
    pts = profit_series(history[-120:], transfers, today, today_profit)
    dates = [d for d, _, _ in pts]
    real = [p for _, p, _ in pts]
    est = [(d, e) for d, _, e in pts if e is not None]

    fig, ax = plt.subplots(figsize=(7.6, 3.1), dpi=180)
    fig.patch.set_facecolor("#ffffff")
    ax.set_facecolor("#ffffff")
    # a dot per morning only while they stay apart; always one on the latest
    dots = dict(marker="o", ms=4.5, mec="#ffffff", mew=0.8)
    every = dots if len(dates) <= 20 else {}
    ax.plot(dates, real, color=C_EQUITY, lw=2.2, zorder=3, **every,
            label=f"Realized profit ({_signed_usd(real[-1])})")
    ax.plot(dates[-1:], real[-1:], color=C_EQUITY, zorder=4, **dots)
    if est:
        ax.plot([d for d, _ in est], [e for _, e in est], color=C_EST, lw=2.2,
                ls=(0, (4, 1.6)), zorder=3, **every,
                label="Estimated profit" + (
                    "" if pts[-1][2] is None else
                    f" (est. {_signed_usd(pts[-1][2])} after rewards are paid out)"))
        ax.plot(est[-1][:1], est[-1][1:], color=C_EST, zorder=4, **dots)
    ax.legend(loc="upper left", frameon=False, fontsize=8.5, labelcolor=C_INK2,
              handlelength=2.6)
    ax.yaxis.set_major_formatter(FuncFormatter(
        lambda v, _: f"{'-' if v < 0 else ''}${abs(v):,.0f}"))
    if len(dates) <= 4:      # AutoDateLocator invents year ticks for sparse data
        ax.set_xticks(dates)
        ax.set_xlim(dates[0] - timedelta(days=1), dates[-1] + timedelta(days=1))
    else:
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=8))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.grid(axis="y", color=C_GRID, lw=0.8)
    ax.tick_params(colors=C_MUTED, labelsize=8.5, length=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(C_AXIS)
    ax.margins(x=0.05 if len(dates) > 1 else 0.3)
    lo, hi = ax.get_ylim()
    if lo < 0 < hi:
        ax.axhline(0, color=C_AXIS, lw=0.8, zorder=1)
    pad = max((hi - lo) * 0.12, 1.0)
    ax.set_ylim(lo - pad * 0.3, hi + pad * 2.5)    # room for the legend
    fig.tight_layout()
    fig.savefig(out_png, facecolor="#ffffff")
    plt.close(fig)
    return True


# ----------------------------------------------------------------------------
# Email body
# ----------------------------------------------------------------------------

def family_movers(rows, top_n: int = 25, per_family: int = 3):
    """Every event row — settled, still open, new, closed — rolled up by
    family and ranked by the SIZE of the day's move, realized and the
    mark-to-mid change alike (Jack 2026-09-22: "include the position families
    that moved the most (even if unrealized) since the last daily update").

    Returns (shown, totals, hidden): `shown` is the top_n families by |day|
    as (name, group) pairs, each group carrying day / realized / unreal /
    value_now sums, its rows, and `top` = the per_family events with the
    largest |day|; `totals` covers ALL families; `hidden` is
    (n_families_not_shown, their net day) so the shown rows plus the hidden
    line always add to the total. Per row day == realized + value_d (P&L to
    date differenced against the prior morning), so the split is exact."""
    groups = {}
    for r in rows:
        g = groups.setdefault(family_for(r["event"]),
                              {"day": 0.0, "realized": 0.0, "unreal": 0.0,
                               "value_now": 0.0, "rows": []})
        g["day"] += r["day"]
        g["realized"] += r["realized"]
        g["unreal"] += r["value_d"]
        g["value_now"] += r["value_now"]
        g["rows"].append(r)
    for g in groups.values():
        for k in ("day", "realized", "unreal", "value_now"):
            g[k] = round(g[k], 2)
        g["rows"].sort(key=lambda r: -abs(r["day"]))
        g["top"] = g["rows"][:per_family]
    ranked = sorted(groups.items(), key=lambda kv: (-abs(kv[1]["day"]), kv[0]))
    shown, hidden = ranked[:top_n], ranked[top_n:]
    totals = {k: round(sum(g[k] for _, g in ranked), 2)
              for k in ("day", "realized", "unreal", "value_now")}
    totals["n_events"] = len(rows)
    totals["n_families"] = len(ranked)
    hidden_net = round(sum(g["day"] for _, g in hidden), 2)
    return shown, totals, (len(hidden), hidden_net)


def mover_group(r) -> str:
    """The dashboard's group label beside an event row of the movers table
    (CPI & inflation, Treasury yields, ...; "" where the group is just the
    series). The table stops at family / event: its markets are left out
    (Jack 2026-10-10: "no need to show market. just family/event so the
    table is more condensed")."""
    _fam, grp = family_and_group(r["event"])
    return grp if grp and grp != r["event"].split("-", 1)[0] else ""


def _mover_tag(r) -> str:
    """Why an event moved: the settlement/new/closed note when there is one,
    otherwise whether the move was realized (a sell), a pure mark change, or
    both."""
    note = r.get("note") or ""
    realized_abs = abs(r.get("realized", 0.0))
    marked_abs = abs(r.get("value_d", 0.0))
    if note.startswith("settled") and marked_abs > realized_abs:
        # a strike settled, but the still-open legs' mark drove the number
        # (monthly touch events settle strike by strike and live on)
        return f"mostly mark ({note})"
    if note:
        return note
    realized = realized_abs >= 0.005
    marked = marked_abs >= 0.005
    if realized and marked:
        return "partly realized"
    return "realized" if realized else "mark"


# ----------------------------------------------------------------------------
# What to do (Jack 2026-10-19: "In daily portfolio digest email, share
# recommendations on what I should do based on prior day trading
# performance"; 2026-10-22: "Clean up this section of daily email. Center it
# around last day's results (though still contextualize with 7D results).
# Make it more insightful with clear recommendations and why")
# ----------------------------------------------------------------------------
# Read off the IMM dashboard's per-market day rows: the IMM bot's own book
# (the crypto fleets, the weather bot and the snipe bot have their own
# emails), rewards as modelled. Yesterday leads; the last ADVICE_DAYS full ET
# days are the context each line carries. Every P&L splits three ways:
#   rewards    what the quoting earned;
#   own fills  the day's fills, marked to the day's end -- and their
#              mark-outs say how they lost: within 5 minutes (picked off: the
#              taker knew first), at the market's settlement that day (the
#              wrong side of the outcome), or over the hours after (the price
#              trended through them);
#   held       positions it already held, re-marked (cr) or settled (cs).
# The recommendations, each with its why:
#   SHRINK a FAMILY whose quoting loses persistently -- ADVICE_FAMILY_SHRINK_7D
#     over the 7 days, losing on most of them -- naming its worst series and
#     its live events that lost yesterday (2026-10-25: families AND events).
#   PAUSE / SHRINK a series whose quoting (rewards + own fills) loses
#     persistently -- over the 7 days, on most of them, and again yesterday
#     -- while it is still quoted. One bad day is never enough (the 10/09
#     Carbon Arc review: pruning on a trailing net barely persists; the
#     10/16 LoL bait pick-off was one day and is guarded since).
#   PAUSE / SHRINK / NO CHANGE a specific EVENT still quoted whose quoting
#     lost ADVICE_EVENT_Y or more yesterday, by its own 7 days: losing over
#     them -> pause or shrink it; up over them -> one bad day, no change.
#     Events are named by Kalshi's title (the dashboard's title caches).
#   Each of those cuts then hears the 30 days (Jack 2026-10-25: "Make sure
#     shrink/double down decisions are also contemplating 30D of data not
#     just 7"): a month whose quoting still pays, its rewards still at the
#     month's pace, takes the cut a step down (PAUSE to SHRINK, SHRINK to
#     NO CHANGE: a bad week in a paying month); a month paid by rewards
#     since faded is no defence; a losing month agrees, and the line says so.
#   TRIM an open loser that still has a lot to lose (ADVICE_TRIM_LEFT), in
#     a family whose held positions cost the week -- to cut risk, Jack's call.
#   HOLD the rest of those families' open losers, in one line: their
#     quoting pays and what is left to lose is small next to what is gone,
#     so selling would lock the loss in and pay the spread.
#   NO CHANGE on a family's one bad day inside a good week, and on a losing
#     week whose losses were one-offs (no series losing on most days).
#   DOUBLE DOWN (x1.5) on a LINE (below) that earns day after day with fills
#     light next to its rewards: up on ADVICE_DD_UP_DAYS of the 7 days and on
#     ADVICE_DD_UP_SHARE_30 of the days it earned over the 30, up over both,
#     and adding ADVICE_DD_GAIN a day or more at both paces by the 10/11 size
#     study's response (rewards ~ size^0.51, fill losses ~ size^0.90; held
#     positions count with the fills, and only as losses). Not on a line
#     sized up in the last ADVICE_DD_RESIZE_DAYS, nor on one in the size
#     test's x1.5 half (Jack 2026-10-29: "i had already 1.5x'ed these. is the
#     daily email saying i should double down again?" -- the 10/29 email
#     named KXRT, Vercel and KXAPRPOTUS again three days after he took them
#     x2 -> x3 and x3 -> x5, on 30 days 27 of which ran at the old size): a
#     context line names them and the day they are judged again. A DOUBLE
#     DOWN names the line's size now and after (x3 -> x4.5). Sizes: the
#     dashboard's D.sizes (the bot's ladder x its family multiplier);
#     series_sizes.json keeps the day each series last went up.
#     THE GATE (Jack 2026-12-28: "Build all", to "only show a size call if
#     the review's measured size results support it, no test is running on
#     that line, and it clears a minimum dollar gain. Show the record of past
#     calls beside it"): the size study above is a model, so a line that
#     clears the bar is called only when (a) the daily review proposes the
#     same x1.5 step on the line's FAMILY (its section 14: past size-ups'
#     measured results, the 10th percentile above $0 and the median $5 a day
#     or more, nothing making it wait), (b) no dated test covers a series of
#     the line (the review's section 1c tests with an end date, and the QUOTE
#     trials inside their 14 days; the two toxic-fill A/Bs run on the whole
#     book, so they would block every line and do not count, and a pilot or
#     book with no end is how the line is quoted, not a test), and (c) the
#     gain is ADVICE_DD_MIN_USD a day or more. The rest are named as held
#     back, with why; no evidence, no call. double_down_calls.json keeps each
#     call: the line's net a day in the 7 days before its first call and in
#     up to ADVICE_DD_SCORE_DAYS after. Kill switch: PF_DD_GATE=0 (the calls
#     as before 12/28, no record).
#   KEEP the families whose rewards beat their fills.
# Below the family (Jack 2026-10-25: "How about mlb, red rocks, etc? Also give
# suggestions on where to double down. Also explicitly callout performance
# of any new families/series/events that were added") every series sits in
# a LINE: its league in Sports & awards (MLB, NFL, NHL, LoL, ...; the NFL
# ladders keep theirs), else its dashboard group when the group holds more
# (Agriculture, Treasury yields, *CC card spend, Sports & venues: Red Rocks,
# ...), else itself -- a family's single series whose titles open with the
# same words making one line ("Highest temperature in ..."). Then:
#   NEW THIS WEEK: the lines, series and events first seen in the 7 days
#     (an event only when its series lists few), each so far with an early
#     read: earning, held positions marked down, or fills outrunning rewards.
#   EVERY LINE, at the end of the email: yesterday / 7 days / 30 days with a
#     call -- DOUBLE DOWN / PAUSE / SHRINK from the recommendations, NEW,
#     IDLE (nothing quoted now; a daily or weekly series between its events
#     still counts as quoted), WATCH (down over 7 or 30 days: the biggest
#     drag, still quoted or not) or KEEP -- and its why. An event the
#     recommendations shrink is noted on its line, not the line's call.
# Nothing here changes the bot: each line is Jack's call.
IMM_DASH_HTML = os.path.join(KL_DIR, "run-logs", "incentive-mm", "dashboard",
                             "imm_dashboard.html")
ADVICE_ENABLED = os.environ.get("PF_ADVICE", "1") != "0"
ADVICE_DAYS = 7
# the longer view every line also carries (Jack 2026-10-22: "Also include L30D
# for context") -- the dashboard keeps ~30 full days; fewer read as "N days"
ADVICE_LONG_DAYS = 30
ADVICE_DRIVERS = 3             # families under "What moved it"
ADVICE_DRIVER_MIN = 25.0       # ... each at least this big yesterday
ADVICE_PAUSE_7D = -100.0       # a live series' 7-day quoting at/below -> PAUSE
ADVICE_SHRINK_7D = -40.0       # ... at/below -> SHRINK
ADVICE_LOSING_DAYS = 4         # ... losing on at least this many of the 7
ADVICE_MAX_PAUSE = 3
ADVICE_HELD_7D = -100.0        # a family's held positions at/below -> HOLD / TRIM
ADVICE_OPEN_MIN = -20.0        # an open position this far under water is named
ADVICE_TRIM_LEFT = 50.0        # ... down this much already, and as much still
ADVICE_TRIM_LOST = -50.0       #     to lose -> TRIM (a fresh long-dated short
                               #     -- KXPRESRUN's -- is not a trim)
ADVICE_MAX_TRIM = 2
ADVICE_REVIEW_NET = -100.0     # a family's 7-day net at/below: say why, or act
ADVICE_BAD_DAY = -100.0        # a family's yesterday at/below, 7 days still up
ADVICE_KEEP_NET = 100.0        # 7-day net at/above (quoting paying) -> KEEP
ADVICE_BOTTOM_N = 3            # yesterday among the N worst days -> below normal
ADVICE_PICKOFF_SHARE = 0.5     # a mark-out this share of a fill loss names the cause
ADVICE_REWARD_DROP = 0.2       # yesterday's rewards this far under the average: say where
# families and specific events beside the series (Jack 2026-10-25: "Make sure
# daily email suggestions comb through both specific events and families when
# recommending what to do")
ADVICE_FAMILY_SHRINK_7D = -150.0  # a live family's 7-day quoting at/below, losing on
ADVICE_MAX_FAMILIES = 2           #   ADVICE_LOSING_DAYS+ of them, two series or more
ADVICE_FAMILY_SERIES_MIN = -20.0  #   each down this much -> SHRINK the family
ADVICE_EVENT_Y = -25.0            # a live event's quoting yesterday at/below -> its line:
ADVICE_EVENT_PAUSE_7D = -100.0    #   its 7 days at/below -> PAUSE it,
ADVICE_EVENT_SHRINK_7D = -25.0    #   at/below -> SHRINK it, above -> one bad day
ADVICE_MAX_EVENTS = 3
# lines, doubling down and what is new (Jack 2026-10-25, above)
ADVICE_LEAGUES = {"MLB": "MLB", "NFL": "NFL", "NBA": "NBA", "WNBA": "WNBA", "NHL": "NHL",
                  "LOL": "LoL", "NCAAF": "NCAAF", "NCAAB": "NCAAB", "MLS": "MLS",
                  "EPL": "EPL", "UFC": "UFC", "PGA": "PGA", "ATP": "ATP", "WTA": "WTA",
                  "NASCAR": "NASCAR", "F1": "F1"}
ADVICE_LEAGUE_RE = re.compile(r"KX(" + "|".join(sorted(ADVICE_LEAGUES, key=len, reverse=True))
                              + ")")
ADVICE_STEM_WORDS = 3          # a family's single series whose titles open with the
ADVICE_STEM_MIN = 3            #   same words, this many or more, make one line
ADVICE_LINE_REW = 15.0         # EVERY LINE lists a line with 30-day rewards at/above,
ADVICE_LINE_NET = 25.0         #   a 30-day net this big either way,
ADVICE_LINE_7D = 10.0          #   or a 7-day net this big (the rest: one row a family);
ADVICE_IDLE_NET = 100.0        #   an idle one (nothing quoted) a 30-day net this big, or
                               #   a 7-day one ADVICE_LINE_NET
ADVICE_FADE_REW = 100.0        # a line with 30-day rewards at/above whose 7 days earned
ADVICE_FADE_SHARE = 0.25       #   under this share of its 30-day pace: WATCH, faded
ADVICE_DD_MULT = 1.5           # DOUBLE DOWN at this size,
ADVICE_DD_REW_ELAST = 0.51     #   by the 10/11 size study: rewards ~ size^0.51,
ADVICE_DD_FILL_ELAST = 0.90    #   fill losses ~ size^0.90 (memory: imm-base-size-1022)
ADVICE_DD_GAIN = 3.0           # ... when that adds this much a day or more,
ADVICE_DD_30D = 150.0          #   its 30-day net is at/above,
ADVICE_DD_7D = 25.0            #   its 7-day quoting at/above, up on
ADVICE_DD_UP_DAYS = 5          #   this many of the 7 days,
ADVICE_DD_ACTIVE = 14          #   it earned on this many of the 30,
ADVICE_DD_UP_SHARE_30 = 0.6    #   its quoting up on this share of those, and up over them
ADVICE_MAX_DD = 3
ADVICE_DD_RESIZE_DAYS = 14     # ... and not within this many days of a size-up
ADVICE_MAX_DD_HELD = 5         # sized-up lines named in the context line
DD_GATE_ENABLED = os.environ.get("PF_DD_GATE", "1") != "0"
ADVICE_DD_MIN_USD = float(os.environ.get("PF_DD_MIN_USD", "5"))   # the review's own minimum
ADVICE_DD_EV_DAYS = 2          # the review's evidence is read up to this many days old
ADVICE_DD_SCORE_DAYS = 14      # a call is scored over this many days from its first morning
ADVICE_DD_RECORD_DAYS = 45     # calls first made within this many days are shown,
ADVICE_DD_RECORD_MAX = 8       #   this many at most
IMM_STATUS_DIR = os.path.join(KL_DIR, "run-logs", "incentive-mm")
DD_CALLS_PATH = os.path.join(LOG_DIR, "double_down_calls.json")
# the calls of the archived digests from before the file: family, line, the
# first and last morning, how many mornings
ADVICE_DD_SEED = (
    ("Weather & quakes", "Where will it ...", "2026-12-14", "2026-12-25", 11),
    ("Sports & awards", "NHL", "2026-12-14", "2026-12-18", 5),
    ("Weather & quakes", "KXPRECIPDAYSWEEKDAYS", "2026-12-14", "2026-12-28", 5),
    ("Econ & rates", "Housing & mortgage", "2026-12-19", "2026-12-19", 1),
    ("Econ & rates", "Treasury yields", "2026-12-20", "2026-12-24", 5),
    ("Rotten Tomatoes", "KXRT", "2026-12-21", "2026-12-22", 2),
    ("Econ & rates", "CPI & inflation", "2026-12-26", "2026-12-28", 3))
# the size-ups from before series_sizes.json kept them: series -> (ET day it
# went live, size before, size after), used only while the dashboard reads
# that size after
_VERCEL_SERIES = ("KXOPENVSPEND", "KXMOONVSPEND", "KXANTHVSPEND", "KXGOOGVREQ", "KXOPENVREQ",
                  "KXDEEPVREQ", "KXANTHVREQ", "KXOPENSOURCESHARE")
ADVICE_SIZE_SEED = {"KXAPRPOTUS": ("2026-10-25", 3.0, 5.0),                # 49519da
                    "KXRT": ("2026-10-26", 2.0, 3.0),                      # 3a64752
                    **dict.fromkeys(_VERCEL_SERIES, ("2026-10-26", 2.0, 3.0))}
SIZE_HISTORY_PATH = os.path.join(LOG_DIR, "series_sizes.json")
# the 30 days' say on a cut the 7 days call for: a month whose quoting pays
# takes the cut a step down while the week's rewards run at least this share
# of the month's pace (below it, the month was paid by a program since gone)
ADVICE_MONTH_REW_SHARE = 0.5
ADVICE_NEW_EVENT = 25.0        # a new event of a running series: |net| or rewards at/above,
ADVICE_ROUTINE = 4             #   its series listing fewer events than this in the 30 days
ADVICE_MAX_NEW = 8
# size tests running now: a DOUBLE DOWN says so through each one's last ET day
ADVICE_SIZE_TESTS = (
    ("2026-11-08", "the base-size split test runs half the series at x1.5 from 10/26 to 11/08 "
                   "and will measure x1.5 book-wide"),
    ("2026-11-05", "the side leans and the long-shot cut report on 11/05"))


def load_imm_dashboard(path: str = IMM_DASH_HTML) -> dict:
    """The IMM dashboard's data object (its `const D = {...}`)."""
    with open(path, encoding="utf-8") as f:
        html = f.read()
    i = html.index("const D = ") + len("const D = ")
    data, _ = json.JSONDecoder().raw_decode(html, i)
    return data


def size_history(sizes: dict, old: dict, today_str: str) -> dict:
    """Each series' size after today's read: {series: {"x": its size outside
    the size test, "up": the ET day it last went up, "was": the size
    before}}. `sizes`: the dashboard's D.sizes, {series: [size now, the size
    test's part]}; a series it leaves out keeps its entry. A series new to
    the history takes ADVICE_SIZE_SEED's day while it reads the seed's size."""
    out = dict(old)
    for s, v in (sizes or {}).items():
        x = round(_f(v[0]) / (_f(v[1]) or 1.0), 3)
        prev = old.get(s)
        if prev is None:
            seed = ADVICE_SIZE_SEED.get(s)
            out[s] = ({"x": x, "up": seed[0], "was": seed[1]}
                      if seed and abs(seed[2] - x) < 0.01 else {"x": x})
        elif x > _f(prev.get("x")) * 1.01:
            out[s] = {"x": x, "up": today_str, "was": _f(prev.get("x"))}
        elif x < _f(prev.get("x")) * 0.99:
            out[s] = {"x": x}                       # sized down: not a size-up any more
    return out


def load_size_history(path: str = SIZE_HISTORY_PATH) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_size_history(hist: dict, path: str = SIZE_HISTORY_PATH) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(hist, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def _md_ts(ts: float) -> str:
    d = datetime.fromtimestamp(ts, ET)
    return f"{d.month}/{d.day}"


def _dollars(v) -> str:
    """$1,234, no sign: a stock, not a gain."""
    return f"${_f(v):,.0f}"


def review_evidence(today_str: str, status_dir: str = IMM_STATUS_DIR):
    """(ET day, evidence) of the daily review's newest evidence.json, at most
    ADVICE_DD_EV_DAYS old, or (None, None)."""
    floor = (datetime.strptime(today_str, "%Y-%m-%d")
             - timedelta(days=ADVICE_DD_EV_DAYS)).strftime("%Y-%m-%d")
    paths = glob.glob(os.path.join(status_dir, "daily_review", "20??-??-??", "evidence.json"))
    for day, p in sorted(((os.path.basename(os.path.dirname(p)), p) for p in paths), reverse=True):
        if day >= today_str:
            continue
        if day < floor:
            break
        try:
            with open(p, encoding="utf-8") as f:
                ev = json.load(f)
        except (OSError, ValueError):         # half written, or a bad file: the day before
            continue
        if isinstance(ev, dict):
            return day, ev
    return None, None


def size_evidence(day, ev, now_utc: datetime, trials=None) -> dict:
    """What the DOUBLE DOWN gate reads (above): {"day", "families": {family:
    (None or why no size call, the family's measured text)}, "tests": {series:
    the dated test running on it}, "adds": the past size-ups' totals}, or
    {"error": why there is none}. `trials`: imm_quote_trials' file, None when
    it will not read."""
    if not ev:
        return {"error": f"no daily review evidence from the last {ADVICE_DD_EV_DAYS} days"}
    al, te = ev.get("allocation"), ev.get("tests")
    if not al or al.get("error"):
        return {"error": f"the {day} review has no size results "
                         f"({(al or {}).get('error') or 'not collected'})"}
    te_error = next((te[k] for k in ("error", "pull_error", "night_error", "far_error") if te.get(k)),
                    None) if te else None
    if not te or te_error:
        return {"error": f"the {day} review does not list its running tests ({te_error or 'not collected'})"}
    if trials is None:
        return {"error": "the QUOTE trials file will not read"}
    now = now_utc.timestamp()
    tests = {}
    for r in te.get("tests") or []:
        if (r.get("status") not in ("live", "RUNNING") or r.get("until") is None
                or _f(r["until"]) <= now or r.get("book_wide")):
            continue
        if r.get("series") is None:
            return {"error": f"the {day} review does not say which series {r.get('label')} covers"}
        for s in r["series"]:
            tests.setdefault(s, f"{r.get('label')}, to {_md_ts(_f(r['until']) - 1)}")
    import imm_quote_trials
    for s, e in trials.items():
        if imm_quote_trials.in_read(e, now_utc):
            start = imm_quote_trials.et_day(e.get("since"))
            end = start + timedelta(days=imm_quote_trials.READ_DAYS - 1) if start else None
            tests[s] = "its QUOTE trial" + (f", to {end.month}/{end.day}" if end else "")
    ru = al.get("rules") or {}
    n_adds = {r.get("family"): int(_f(r.get("n")))
              for r in ((al.get("track") or {}).get("adds") or {}).get("by_family") or []}
    kinds = {}
    for kind in ("proposals", "holdouts", "waits"):
        for c in al.get(kind) or []:
            if c.get("kind") == "add" or kind == "holdouts":
                kinds.setdefault(c.get("family"), (kind, c))
    fams = {}
    for r in al.get("families") or []:
        fam, q = r.get("family"), r.get("add") or {}
        if q.get("p50") is None:
            fams[fam] = (f"{fam} has too little history to measure a step", "")
            continue
        k = n_adds.get(fam, 0)
        rng = (f"{_usd0(_f(q['p50']))} a day ({_usd0(_f(q.get('p10')))} to "
               f"{_usd0(_f(q.get('p90')))})")
        txt = (f"The review backs it for the family: x{ADVICE_DD_MULT:g} on all of {fam} is "
               f"worth {rng}, from {k} past size-up{'' if k == 1 else 's'} of its own"
               f"{'' if k >= 5 else ' and the other families'}")
        kind, c = kinds.get(fam) or (None, {})
        if kind == "proposals":
            why = None
        elif kind == "holdouts":
            why = f"the review wants {fam} split half and half first, to measure the step"
        elif kind == "waits" and (c.get("live") or {}).get("no_fills"):
            why = f"the review holds {fam}: no fills in the last {ru.get('live_days') or 3} days"
        elif kind == "waits" and c.get("live"):
            why = (f"the review holds {fam}: {_dollars(c['live'].get('rest3'))} resting a day now "
                   f"against {_dollars(c['live'].get('rest30'))} over its 30 days")
        elif kind == "waits":
            why = (f"the review holds {fam}: changed in the last {ru.get('recent_days') or 7} days, "
                   f"not yet measured")
        elif _f(q.get("p10")) <= -0.5:
            why = f"a step on {fam} measures {rng}, so it could lose"
        else:
            why = f"a step on {fam} measures {rng}, under the review's bar"
        fams[fam] = (why, txt)
    return {"day": day, "families": fams, "tests": tests,
            "adds": (al.get("track") or {}).get("adds") or {}}


def load_size_evidence(today_str: str, now_utc: datetime,
                       status_dir: str = IMM_STATUS_DIR) -> dict:
    """size_evidence() on the live files; an {"error"} on anything unread."""
    try:
        import imm_quote_trials
        day, ev = review_evidence(today_str, status_dir)
        return size_evidence(day, ev, now_utc, imm_quote_trials.load_checked(status_dir))
    except Exception as e:                        # noqa: BLE001 -- no evidence, no size call
        return {"error": f"{type(e).__name__}: {e}"}


def load_dd_calls(path: str = DD_CALLS_PATH) -> list:
    """The past DOUBLE DOWN calls, one entry a line and run of mornings:
    {"family", "line", "first", "last", "n", "series", "before" ($ a day),
    "since" ($ a day), "days"}. ADVICE_DD_SEED until the file exists; a file
    that will not read raises (a save would write over the record)."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)["calls"]
    except FileNotFoundError:
        return [dict(zip(("family", "line", "first", "last", "n"), c)) for c in ADVICE_DD_SEED]


def write_dd_calls(calls: list, path: str = DD_CALLS_PATH) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"calls": calls}, f, indent=1)
    os.replace(tmp, path)


def _dd_open(c: dict, days: list) -> bool:
    """A call's score still moves: the days after it are not all in."""
    end = (datetime.strptime(c["first"], "%Y-%m-%d")
           + timedelta(days=ADVICE_DD_SCORE_DAYS)).strftime("%Y-%m-%d")
    return int(c.get("days") or 0) < ADVICE_DD_SCORE_DAYS or days[-1] <= end


def score_dd_calls(calls: list, called: dict, ser_day: dict, days: list, line_sers: dict,
                   today_str: str) -> list:
    """The calls with today's (`called`: {(family, line): its series}) added
    and each scored on the dashboard's full `days`: its series' net a day in
    the ADVICE_DAYS before the first call, and from that morning on over up to
    ADVICE_DD_SCORE_DAYS. A figure is kept once its days leave the dashboard.
    Another call within ADVICE_DD_SCORE_DAYS of the last is the same entry."""
    out = [dict(c) for c in calls]
    near = (datetime.strptime(today_str, "%Y-%m-%d")
            - timedelta(days=ADVICE_DD_SCORE_DAYS)).strftime("%Y-%m-%d")
    for key, ss in called.items():
        same = [c for c in out if (c["family"], c["line"]) == key and c["last"] >= near]
        if not same:
            out.append({"family": key[0], "line": key[1], "first": today_str, "last": today_str,
                        "n": 1, "series": sorted(ss)})
        elif same[-1]["last"] < today_str:
            same[-1]["last"], same[-1]["n"] = today_str, same[-1]["n"] + 1

    def per_day(ss, ds):
        return round(sum(_net(ser_day[s][d]) for s in ss if s in ser_day
                         for d in ds if d in ser_day[s]) / len(ds), 2)
    for c in out:
        ss = c.get("series") or sorted(line_sers.get((c["family"], c["line"])) or ())
        if not ss:
            continue
        c["series"] = list(ss)
        pre = [d for d in days if d < c["first"]][-ADVICE_DAYS:]
        if c.get("before") is None and len(pre) == ADVICE_DAYS:
            c["before"] = per_day(ss, pre)
        post = [d for d in days if d >= c["first"]][:ADVICE_DD_SCORE_DAYS]
        # `pre`: the dashboard still holds the first day
        if pre and post and _dd_open(c, days):
            c["since"], c["days"] = per_day(ss, post), len(post)
    return out


def dd_record(calls: list, hist: dict, today_str: str):
    """The record shown beside the size calls: {"head", "rows": [{"line",
    "called", "before", "since", "days", "sized"}]}, newest first, or None."""
    lo = (datetime.strptime(today_str, "%Y-%m-%d")
          - timedelta(days=ADVICE_DD_RECORD_DAYS)).strftime("%Y-%m-%d")
    got = [c for c in calls if c["first"] >= lo and c.get("before") is not None and c.get("days")]
    if not got:
        return None

    def md(d):
        return f"{int(d[5:7])}/{int(d[8:10])}"
    rows = []
    for c in sorted(got, key=lambda c: (c["first"], c["last"]), reverse=True):
        ups = sorted(h["up"] for h in (hist.get(s) or {} for s in c["series"])
                     if h.get("up") and h["up"] >= c["first"])
        rows.append({"line": c["line"], "before": _f(c["before"]), "since": _f(c["since"]),
                     "days": int(c["days"]), "sized": md(ups[0]) if ups else "",
                     "called": md(c["first"]) + (f" to {md(c['last'])}" if c["last"] != c["first"]
                                                 else "")})
    up = sum(1 for r in rows if r["since"] > r["before"])
    sized = sum(1 for r in rows if r["sized"])
    head = (f"{up} of the {len(rows)} line{'' if len(rows) == 1 else 's'} called earned more a day "
            f"after the call than in "
            f"the {ADVICE_DAYS} days before it; {sized or 'none'} had been sized up since. Before "
            f"and after only, no control; rewards as modelled.")
    return {"head": head, "rows": rows[:ADVICE_DD_RECORD_MAX]}


def _xg(v: float) -> str:
    """A size multiplier: 3, 4.5, 0.75."""
    return f"{round(v, 2):g}"


def _usd0(v: float) -> str:
    """+$1,234 / -$12 / $0: whole dollars for the advice lines."""
    if abs(v) < 0.5:
        return "$0"
    return f"{'-' if v < 0 else '+'}${abs(v):,.0f}"


def _nth(n: int) -> str:
    """1st, 2nd, 3rd, 4th, 11th, 21st."""
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


# a day of a family / series / event: rewards, own fills, held re-marked,
# held settled, the own fills' 5-minute and 4-hour mark-outs, and the own
# fills of markets that settled that day
_PARTS = ("rew", "own", "cr", "cs", "m5", "m4", "own_set")


def _zero() -> dict:
    return dict.fromkeys(_PARTS, 0.0)


def _add(a: dict, b: dict) -> dict:
    return {k: a[k] + b[k] for k in _PARTS}


def _net(a: dict) -> float:
    return a["rew"] + a["own"] + a["cr"] + a["cs"]


def _fill_cause(a: dict) -> str:
    """How the own fills lost, from their mark-outs ("" when they did not,
    or no one horizon carries it)."""
    own = a["own"]
    if own > -0.5:
        return ""
    if a["m5"] <= ADVICE_PICKOFF_SHARE * own:
        return "most of it within 5 minutes of the fills (picked off: the takers knew first)"
    if a["own_set"] <= ADVICE_PICKOFF_SHARE * own:
        return "the fills ended on the wrong side of the settlement"
    if a["m4"] <= ADVICE_PICKOFF_SHARE * own:
        return "the price trended through the fills over the next hours"
    return ""


def _biggest(evs: dict, key, sign: int):
    """(event, $) with the largest `key` in the direction of `sign`, or None."""
    best = None
    for ev, a in evs.items():
        v = key(a)
        if v * sign > 0.5 and (best is None or v * sign > best[1] * sign):
            best = (ev, v)
    return best


def _ascii(s: str) -> str:
    """A title the cp1252 task console and the plain-text email can carry."""
    import unicodedata
    s = (s or "").replace("·", "-").replace("–", "-").replace("—", "-")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").strip()


def load_event_titles(dash_html: str = IMM_DASH_HTML) -> dict:
    """{event: Kalshi's title} from the dashboard's and the IMM Pocket's title
    caches beside the dashboard ({} when neither reads)."""
    out = {}
    cache = os.path.join(os.path.dirname(dash_html), "cache")
    for name in ("event_titles.json", "pocket_event_titles.json"):
        try:
            with open(os.path.join(cache, name), encoding="utf-8") as f:
                js = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(js, dict):
            for k, v in js.items():
                if isinstance(v, str) and v.strip() and k not in out:
                    out[k] = imm_next7.plain(v)     # as _ascii, a curly apostrophe kept
    return out


def _why_day(a: dict, evs: dict, name=lambda e: e) -> str:
    """What made a family's day: its biggest parts in the direction of its
    net (rewards and own fills read together; a second part only when it is
    a quarter of the net or more), each named by its biggest event (`name`:
    its title)."""
    sign = -1 if _net(a) < 0 else 1
    parts = [p for p in (("q", a["rew"] + a["own"]), ("cr", a["cr"]), ("cs", a["cs"]))
             if p[1] * sign > 0.5]
    parts.sort(key=lambda p: -abs(p[1]))
    parts = parts[:1] + [p for p in parts[1:2]
                         if abs(p[1]) >= max(15.0, 0.25 * abs(_net(a)))]
    out = []
    for k, v in parts:
        if k == "q":
            ev = _biggest(evs, lambda x: x["rew"] + x["own"], sign)
            if sign > 0:
                txt = f"rewards {_usd0(a['rew'])} against fills {_usd0(a['own'])}"
            else:
                txt = f"fills {_usd0(a['own'])} against rewards {_usd0(a['rew'])}"
                cause = _fill_cause(a)
                if cause:
                    txt += f" -- {cause}"
        elif k == "cr":
            ev = _biggest(evs, lambda x: x["cr"], sign)
            txt = (f"held positions marked {'down' if sign < 0 else 'up'} {_usd0(v)}")
        else:
            ev = _biggest(evs, lambda x: x["cs"], sign)
            txt = (f"held positions settled {'against us' if sign < 0 else 'our way'} "
                   f"{_usd0(v)}")
        out.append(txt + (f" ({name(ev[0])} {_usd0(ev[1])})" if ev else ""))
    return "; ".join(out)


def _position_detail(m: dict) -> str:
    pos, avg, mark = _f(m.get("pos")), _f(m.get("avg")), _f(m.get("mark"))
    side = "bought" if pos > 0 else "sold"
    return (f"{abs(pos):,.0f} YES {side} at {avg:.0f}c, now {mark:.0f}c: "
            f"{_usd0(_f(m.get('u')))}, ${abs(_f(m.get('wc'))):,.0f} left to lose")


def _position_line(t: str, m: dict, title: str = "") -> str:
    return f"{t}{' -- ' + title if title else ''} ({_position_detail(m)})"


def _short(s: str, n: int = 48) -> str:
    s = s or ""
    return s if len(s) <= n else s[:n - 3].rstrip() + "..."


_TITLE_TAIL = frozenset(
    "on in for at of by the a an to from during between this his her their its vs and or - "
    "jan feb mar apr may jun "
    "jul aug sep sept oct nov dec january february march april june july august september "
    "october november december".split())


def _common_title(titles_: list) -> str:
    """What a series' events' titles share: the one title, or their common
    opening in whole words less a dangling date or connector ("Trump's
    approval rating on Oct 30, 2026?" + "... on Oct 23, 2026?" -> "Trump's
    approval rating"), "" under three words."""
    ts = [t for t in titles_ if t]
    if not ts:
        return ""
    if len(set(ts)) == 1:
        return ts[0]
    p = os.path.commonprefix(ts)
    words = p.split(" ")
    if not p.endswith(" "):
        words = words[:-1]                       # a word cut short
    while words and (not words[-1].strip(",:;(-") or
                     words[-1].lower().strip(",:;(-") in _TITLE_TAIL):
        words.pop()
    return " ".join(words) if len(words) >= 3 else ""


def _title_stem(title: str) -> str:
    """A title's first ADVICE_STEM_WORDS words ("" for a shorter title)."""
    words = re.findall(r"[A-Za-z0-9']+", title or "")
    return " ".join(words[:ADVICE_STEM_WORDS]) if len(words) > ADVICE_STEM_WORDS else ""


def advice_lines(ser_fam: dict, ser_grp: dict, ser_title: dict) -> dict:
    """{series: (family, line)}: a Sports & awards series' league (the NFL
    ladders keep their group), else its dashboard group when the group is
    more than the series, else the series -- or, when ADVICE_STEM_MIN or more
    of a family's single series have titles opening with the same words,
    "<those words> ..." for all of them."""
    out, singles = {}, defaultdict(list)
    for s, fam in ser_fam.items():
        grp = ser_grp.get(s) or s
        m = ADVICE_LEAGUE_RE.match(s)
        if fam == "Sports & awards" and grp != "Sports ladders" and m:
            out[s] = (fam, ADVICE_LEAGUES[m.group(1)])
        elif grp != s:
            out[s] = (fam, grp)
        else:
            singles[(fam, _title_stem(ser_title.get(s, "")))].append(s)
    for (fam, stem), ss in singles.items():
        for s in ss:
            out[s] = (fam, f"{stem} ..." if stem and len(ss) >= ADVICE_STEM_MIN else s)
    return out


def _parts_phrase(a: dict) -> str:
    """The part that made a P&L: its held positions, or its fills against
    its rewards."""
    held, q = a["cr"] + a["cs"], a["rew"] + a["own"]
    if abs(held) > abs(a["own"]) and abs(held) >= 0.5:
        return (f"held positions {_usd0(held)}"
                + (f", quoting {_usd0(q)}" if abs(q) >= 0.5 else ""))
    return f"fills {_usd0(a['own'])} against rewards {_usd0(a['rew'])}"


def _early_read(a: dict) -> str:
    """How something new is doing so far, from its parts."""
    rew, own, held = a["rew"], a["own"], a["cr"] + a["cs"]
    if rew < 0.5 and abs(own) < 0.5 and abs(held) < 0.5:
        return "nothing earned or traded yet"
    parts = (f"rewards {_usd0(rew)}, fills {_usd0(own)}"
             + (f", held {_usd0(held)}" if abs(held) >= 0.5 else ""))
    if rew + own < -0.5:
        cause = _fill_cause(a)
        return f"{parts}: the fills outrun the rewards" + (f", {cause}" if cause else "")
    if _net(a) < -0.5:
        return f"{parts}: the quoting pays, held positions marked down"
    return f"{parts}: earning, the rewards cover the fills"


def imm_advice(D: dict, today_str: str, titles=None, sizes=None, size_ev=None,
               dd_calls=None) -> dict:
    """The What-to-do block from the dashboard data object (see the comment
    above): {"title", "basis", "headline", "drivers": [str], "recs": [(verb,
    text)], "context": [str], "new_head": str, "new": [str], "lines":
    [{"fam", "y", "w", "l", "rows": [{"name", "y", "w", "l", "call",
    "why"}], "rest": (n, y, w, l) or None}]}. Days before today_str only:
    the dashboard's last day is the one still running. `titles`: {event:
    title}, read from the dashboard's caches when None. `sizes`:
    size_history()'s result; None reads the dashboard's sizes with no history
    but ADVICE_SIZE_SEED. `size_ev`: load_size_evidence()'s result, the DOUBLE
    DOWN gate; None leaves the gate off. `dd_calls`: load_dd_calls()'s list;
    with it the result also has "dd_calls" (today's added and scored, for
    write_dd_calls) and "dd_record" (dd_record())."""
    titles = load_event_titles() if titles is None else titles
    dsz = D.get("sizes") or {}                    # series -> [size now, the size test's part]
    hist = size_history(dsz, {}, today_str) if sizes is None else sizes

    def evname(e):
        return titles.get(e) or e

    def evlabel(e):
        return f"{titles[e]} ({e})" if titles.get(e) else e
    ix = {f: i for i, f in enumerate(D["day_fields"])}
    fxk = {f: i for i, f in enumerate(D.get("fx_keys") or
                                      ("fe", "fe_cts", "m5", "m5_cts", "m4", "m4_cts",
                                       "mt", "mt_cts"))}
    mk = D.get("markets") or {}
    all_days = D.get("days") or {}
    days = sorted(d for d in all_days if d < today_str)
    if len(days) < 2:
        raise ValueError(f"only {len(days)} full day(s) on the dashboard")
    win = days[-ADVICE_DAYS:]
    prev = days[-2 * ADVICE_DAYS:-ADVICE_DAYS]
    long_ = days[-ADVICE_LONG_DAYS:]
    y = days[-1]
    n, nl = len(win), len(long_)
    daily = {}                                              # day -> [rewards, trading]
    fam_day = defaultdict(lambda: defaultdict(_zero))       # family -> day -> parts
    ser_day = defaultdict(lambda: defaultdict(_zero))       # series -> day -> parts
    ev_day = defaultdict(lambda: defaultdict(lambda: defaultdict(_zero)))
    ser_fam = {}
    ser_grp, ser_first, ev_first, ev_ser_d = {}, {}, {}, {}  # first: the first full day seen
    for d in days:
        tot = [0.0, 0.0]
        for t, v in ((all_days.get(d) or {}).get("m") or {}).items():
            rew, pnl = _f(v[ix["rew"]]), _f(v[ix["pnl"]])
            cr, cs = _f(v[ix["cr"]]), _f(v[ix["cs"]])
            fx = v[ix["fx"]] if "fx" in ix else 0
            own = pnl - cr - cs
            a = {"rew": rew, "own": own, "cr": cr, "cs": cs,
                 "m5": _f(fx[fxk["m5"]]) if fx else 0.0,
                 "m4": _f(fx[fxk["m4"]]) if fx else 0.0,
                 "own_set": own if ("settled" in ix and v[ix["settled"]]) else 0.0}
            tot[0] += rew
            tot[1] += pnl
            info = mk.get(t) or {}
            fam = info.get("fam") or "Other"
            ser = info.get("ser") or t.split("-", 1)[0]
            ev = info.get("ev") or event_from_ticker(t)
            ser_fam.setdefault(ser, fam)
            ser_grp.setdefault(ser, info.get("grp") or ser)
            ser_first.setdefault(ser, d)
            ev_first.setdefault(ev, d)
            ev_ser_d[ev] = ser
            fam_day[fam][d] = _add(fam_day[fam][d], a)
            ser_day[ser][d] = _add(ser_day[ser][d], a)
            ev_day[fam][d][ev] = _add(ev_day[fam][d][ev], a)
        daily[d] = tot

    def span(src, ds):
        out = _zero()
        for d in ds:
            if d in src:
                out = _add(out, src[d])
        return out

    fams = {fam: {"y": span(dd, [y]), "w": span(dd, win), "p": span(dd, prev),
                  "l": span(dd, long_)}
            for fam, dd in fam_day.items()}

    def wl(fam):
        """"7 days +$X, 30 days +$Y" for a family."""
        return (f"{n} days {_usd0(_net(fams[fam]['w']))}, "
                f"{nl} days {_usd0(_net(fams[fam]['l']))}")
    ydate = datetime.strptime(y, "%Y-%m-%d")

    def why_y(fam):
        return _why_day(fams[fam]["y"], ev_day[fam].get(y, {}), evname)

    # 1. yesterday, against the dashboard's other full days and the week
    y_rew, y_trd = daily[y]
    y_net = y_rew + y_trd
    worse = sum(1 for d in days if d != y and sum(daily[d]) < y_net)
    better = sum(1 for d in days if d != y and sum(daily[d]) > y_net)
    med = statistics.median(sum(daily[d]) for d in days)
    head = f"Yesterday {_usd0(y_net)}: rewards {_usd0(y_rew)}, trading {_usd0(y_trd)}. "
    if worse < ADVICE_BOTTOM_N and y_net < 0:
        which = "" if worse == 0 else _nth(worse + 1) + "-"
        head += (f"Below normal: the {which}worst of the last {len(days)} days "
                 f"(median {_usd0(med)}).")
    elif y_net < med:
        head += (f"Below the median: {worse} of the last {len(days)} days were worse "
                 f"(median {_usd0(med)}).")
    elif better < ADVICE_BOTTOM_N:
        head += (f"A strong day: {'none' if better == 0 else f'only {better}'} of the last "
                 f"{len(days)} days {'was' if better == 1 else 'were'} better "
                 f"(median {_usd0(med)}).")
    else:
        head += (f"A normal day: {worse} of the last {len(days)} days were worse "
                 f"(median {_usd0(med)}).")
    w_tot = sum(sum(daily[d]) for d in win)
    head += f" Last {n} days {_usd0(w_tot)} ({_usd0(w_tot / n)}/day)"
    if len(prev) == ADVICE_DAYS:
        head += f", vs {_usd0(sum(sum(daily[d]) for d in prev))} the {len(prev)} before"
    l_rew = sum(daily[d][0] for d in long_)
    l_trd = sum(daily[d][1] for d in long_)
    head += (f"; last {nl} days {_usd0(l_rew + l_trd)} ({_usd0((l_rew + l_trd) / nl)}/day: "
             f"rewards {_usd0(l_rew)}, trading {_usd0(l_trd)}).")

    # 2. what moved yesterday: the biggest families either way, with the week
    drivers = []
    for fam in sorted(fams, key=lambda f: -abs(_net(fams[f]["y"])))[:ADVICE_DRIVERS]:
        v = fams[fam]
        if abs(_net(v["y"])) < ADVICE_DRIVER_MIN:
            continue
        drivers.append(f"{fam} {_usd0(_net(v['y']))} ({wl(fam)}): {why_y(fam)}.")

    # 3. recommendations
    live_ser = {m.get("ser") or t.split("-", 1)[0] for t, m in mk.items() if m.get("sel")}
    live_fam = {m.get("fam") or "Other" for t, m in mk.items() if m.get("sel")}
    live_ev = {m.get("ev") or event_from_ticker(t) for t, m in mk.items() if m.get("sel")}
    recs = []
    paused = set()
    flag_verb = {}                    # series -> PAUSE / SHRINK named below (EVERY LINE)
    flag_ev = {}                      # event -> PAUSE / SHRINK named below
    month_notes = []                  # cuts the 30 days talked down to NO CHANGE
    month_fams = set()                # ... their families (no other NO CHANGE line)
    fam_week = set()                  # losing series of a family the month talked down

    def month(verb, dd):
        """The 30 days' say on a cut the 7 days call for (Jack 2026-10-25:
        "Make sure shrink/double down decisions are also contemplating 30D
        of data not just 7"): (verb, why). A month whose quoting still pays,
        on rewards still coming at its pace, takes the cut a step down --
        PAUSE to SHRINK, SHRINK to NO CHANGE; a month that paid on rewards
        since faded is no defence (the program that paid it is gone); a
        losing month agrees. Nothing to add for something no older than
        the week."""
        l, w = span(dd, long_), span(dd, win)
        act = [d for d in long_ if d in dd and abs(dd[d]["rew"]) + abs(dd[d]["own"]) > 0.5]
        if not act or act[0] >= win[0]:
            return verb, ""
        q30 = l["rew"] + l["own"]
        lose = sum(1 for d in act if dd[d]["rew"] + dd[d]["own"] < -0.5)
        days_txt = (f"{_usd0(q30)} over {nl}, losing on {lose} of the {len(act)} days "
                    f"it traded")
        if q30 <= 0.5:
            return verb, f"The {nl} days agree: {days_txt}."
        pace7, pace30 = w["rew"] / n, l["rew"] / nl
        if pace7 < ADVICE_MONTH_REW_SHARE * pace30:
            return verb, (f"Its {nl} days paid ({days_txt}), but on rewards since faded to "
                          f"{_usd0(pace7)}/day from {_usd0(pace30)}/day: no defence.")
        step = {"PAUSE": "SHRINK", "SHRINK": "NO CHANGE"}[verb]
        return step, (f"But its {nl} days still pay ({days_txt}), its rewards at their "
                      f"pace: " + ("shrink, not pause." if step == "SHRINK" else
                                   "a bad week in a paying month, no change yet."))
    # 3a. families whose quoting loses on most days: shrink the family
    fcands = []
    for fam, dd in fam_day.items():
        if fam not in live_fam:
            continue
        w, yy = span(dd, win), span(dd, [y])
        q7 = w["rew"] + w["own"]
        losing = sum(1 for d in win if d in dd and dd[d]["rew"] + dd[d]["own"] < -0.5)
        worst = sorted((span(sd, win)["rew"] + span(sd, win)["own"], s)
                       for s, sd in ser_day.items() if ser_fam.get(s) == fam)
        worst = [(q, s) for q, s in worst if q <= ADVICE_FAMILY_SERIES_MIN and s in live_ser]
        # a family-wide problem: two series or more losing and still quoted
        # (one alone is the series rule's, which names it more sharply; a
        # decided one -- the ALCS MVP -- is no problem to shrink)
        if q7 <= ADVICE_FAMILY_SHRINK_7D and losing >= ADVICE_LOSING_DAYS and len(worst) >= 2:
            fcands.append((q7, fam, w, yy["rew"] + yy["own"], losing, worst[:2]))
    for q7, fam, w, qy, losing, worst in sorted(fcands, key=lambda c: c[0])[:ADVICE_MAX_FAMILIES]:
        verb, why30 = month("SHRINK", fam_day[fam])
        cause = _fill_cause(w)
        txt = (f"the {fam} family. Why: its quoting lost {_usd0(q7)} over the {n} days "
               f"-- fills {_usd0(w['own'])} against rewards {_usd0(w['rew'])} -- losing on "
               f"{losing} of them; yesterday {_usd0(qy)}" + (f"; {cause}" if cause else "")
               + "." + (f" {why30}" if why30 else ""))
        if verb == "NO CHANGE":
            # the month pays: no family-wide cut; its losing series are
            # judged one by one, the family's week standing in for "again
            # yesterday" (a mention series fills in bursts, around its events)
            month_notes.append((verb, txt + " Its series are judged one by one instead."))
            month_fams.add(fam)
            fam_week.update(s for _, s in worst)
            continue
        bad_y = sorted((a["rew"] + a["own"], e) for e, a in ev_day[fam].get(y, {}).items()
                       if e in live_ev and a["rew"] + a["own"] < -0.5)[:2]
        if worst:
            txt += " Its worst series: " + ", ".join(f"{s} {_usd0(q)}" for q, s in worst) + "."
        if bad_y:
            txt += (" Still quoted and down yesterday: "
                    + ", ".join(f"{evlabel(e)} {_usd0(q)}" for q, e in bad_y) + ".")
        recs.append((verb, txt))
        paused.add(fam)
        flag_verb.update((s, "SHRINK") for _, s in worst)
    # 3b. series whose quoting loses on most days and again yesterday
    flagged_ser = set()
    cands = []
    for ser, dd in ser_day.items():
        if ser not in live_ser or ser_fam.get(ser) in paused:
            continue
        w, yy = span(dd, win), span(dd, [y])
        q7, qy = w["rew"] + w["own"], yy["rew"] + yy["own"]
        losing = sum(1 for d in win if d in dd and dd[d]["rew"] + dd[d]["own"] < -0.5)
        if (q7 <= ADVICE_SHRINK_7D and (qy < -0.5 or ser in fam_week)
                and losing >= ADVICE_LOSING_DAYS):
            cands.append((q7, ser, w, qy, losing))
    for q7, ser, w, qy, losing in sorted(cands, key=lambda c: c[0])[:ADVICE_MAX_PAUSE]:
        verb, why30 = month("PAUSE" if q7 <= ADVICE_PAUSE_7D else "SHRINK", ser_day[ser])
        cause = _fill_cause(w)
        txt = (f"{ser} ({ser_fam.get(ser, 'Other')}). Why: its quoting lost {_usd0(q7)} over "
               f"the {n} days -- fills {_usd0(w['own'])} against rewards {_usd0(w['rew'])} "
               f"-- losing on {losing} of them"
               + (f" and again yesterday ({_usd0(qy)})" if qy < -0.5 else
                  f" (yesterday {_usd0(qy)}), as its family lost the week")
               + (f"; {cause}" if cause else "") + "." + (f" {why30}" if why30 else ""))
        if verb == "NO CHANGE":
            month_notes.append((verb, txt))
            month_fams.add(ser_fam.get(ser))
            continue
        recs.append((verb, txt))
        paused.add(ser_fam.get(ser))
        flagged_ser.add(ser)
        flag_verb[ser] = verb
    # 3c. specific events still quoted that lost yesterday, by their own week
    ev_all = defaultdict(dict)
    ev_fam = {}
    for fam, dd in ev_day.items():
        for d, evs in dd.items():
            for e, a in evs.items():
                ev_all[e][d] = a
                ev_fam[e] = fam
    ev_ser = {(m.get("ev") or event_from_ticker(t)): (m.get("ser") or t.split("-", 1)[0])
              for t, m in mk.items()}
    ecands = []
    for e, dd in ev_all.items():
        yy = dd.get(y)
        if (yy is None or e not in live_ev or ev_fam.get(e) in paused
                or ev_ser.get(e) in flagged_ser):
            continue
        qy = yy["rew"] + yy["own"]
        if qy <= ADVICE_EVENT_Y:
            w = span(dd, win)
            ecands.append((qy, e, yy, w["rew"] + w["own"]))
    # a family's own one-bad-day line (below) already says "no change"
    one_bad = {f for f, v in fams.items() if _net(v["y"]) <= ADVICE_BAD_DAY and _net(v["w"]) > 0}
    ecands = [c for c in ecands
              if not (ev_fam.get(c[1]) in one_bad and c[3] > ADVICE_EVENT_SHRINK_7D)]
    for qy, e, yy, q7 in sorted(ecands, key=lambda c: c[0])[:ADVICE_MAX_EVENTS]:
        verb = ("PAUSE" if q7 <= ADVICE_EVENT_PAUSE_7D else
                "SHRINK" if q7 <= ADVICE_EVENT_SHRINK_7D else "NO CHANGE")
        cause = _fill_cause(yy)
        txt = (f"the event {evlabel(e)}, {ev_fam.get(e, 'Other')}. Why: its quoting lost "
               f"{_usd0(qy)} yesterday -- fills {_usd0(yy['own'])} against rewards "
               f"{_usd0(yy['rew'])}" + (f"; {cause}" if cause else ""))
        if verb == "NO CHANGE":
            txt += f" -- but it is {_usd0(q7)} over its {n} days: one bad day."
        else:
            verb, why30 = month(verb, ev_all[e])
            txt += (f" -- and {_usd0(q7)} over its {n} days, still quoted."
                    + (f" {why30}" if why30 else ""))
            if verb != "NO CHANGE":
                flag_ev[e] = verb
        recs.append((verb, txt))
    # held positions that cost the week, in families whose quoting pays
    held_fams = [f for f in sorted(fams, key=lambda f: fams[f]["w"]["cr"] + fams[f]["w"]["cs"])
                 if fams[f]["w"]["cr"] + fams[f]["w"]["cs"] <= ADVICE_HELD_7D
                 and fams[f]["w"]["rew"] + fams[f]["w"]["own"] > 0]
    opens = sorted(((t, m) for t, m in mk.items()
                    if m.get("fam") in held_fams and abs(_f(m.get("pos"))) > 0
                    and _f(m.get("u")) <= ADVICE_OPEN_MIN),
                   key=lambda tm: _f(tm[1].get("u")))
    trims = sorted((tm for tm in opens if abs(_f(tm[1].get("wc"))) >= ADVICE_TRIM_LEFT
                    and _f(tm[1].get("u")) <= ADVICE_TRIM_LOST),
                   key=lambda tm: _f(tm[1].get("wc")))[:ADVICE_MAX_TRIM]
    for t, m in trims:
        fam = m.get("fam")
        title = titles.get(m.get("ev") or event_from_ticker(t))
        recs.append(("TRIM", f"{t}{' -- ' + title if title else ''} if you no longer "
                             f"believe it. Why: ${abs(_f(m.get('wc'))):,.0f} is still at risk "
                             f"on a position already {_usd0(_f(m.get('u')))} "
                             f"({_position_detail(m)}), in {fam}, whose held positions cost "
                             f"{_usd0(fams[fam]['w']['cr'] + fams[fam]['w']['cs'])} over "
                             f"{n} days."))
    trimmed = {t for t, _ in trims}
    holds = [(t, m) for t, m in opens if t not in trimmed]
    if held_fams:
        held_tot = sum(fams[f]["w"]["cr"] + fams[f]["w"]["cs"] for f in held_fams)
        held_l = sum(fams[f]["l"]["cr"] + fams[f]["l"]["cs"] for f in held_fams)
        left = sum(abs(_f(m.get("wc"))) for _, m in holds)
        txt = (f"the open losers. Why: held positions cost {_usd0(held_tot)} over {n} days ("
               + ", ".join(f"{f} {_usd0(fams[f]['w']['cr'] + fams[f]['w']['cs'])}"
                           for f in held_fams)
               + f"; {_usd0(held_l)} over {nl}) while those families' quoting paid.")
        if holds:
            txt += (f" The {len(holds)} still open {'is' if len(holds) == 1 else 'are'} down "
                    f"{_usd0(sum(_f(m.get('u')) for _, m in holds))} with at most "
                    f"${left:,.0f} more to lose: selling at the bid would lock that in and "
                    f"pay the spread. Biggest: "
                    f"{_position_line(holds[0][0], holds[0][1], titles.get(holds[0][1].get('ev') or event_from_ticker(holds[0][0])) or '')}.")
        else:
            txt += " They have settled or recovered: nothing open to sell."
        recs.append(("HOLD", txt))
    recs += month_notes
    for fam in sorted(fams, key=lambda f: _net(fams[f]["y"])):
        v = fams[fam]
        if (_net(v["y"]) <= ADVICE_BAD_DAY and _net(v["w"]) > 0
                and fam not in held_fams and fam not in paused and fam not in month_fams):
            recs.append(("NO CHANGE", f"{fam}. Why: one bad day ({_usd0(_net(v['y']))}: "
                                      f"{why_y(fam)}) inside a {_usd0(_net(v['w']))} week "
                                      f"({nl} days {_usd0(_net(v['l']))})."))
    for fam in sorted(fams, key=lambda f: _net(fams[f]["w"])):
        v = fams[fam]
        if (_net(v["w"]) > ADVICE_REVIEW_NET or fam in held_fams or fam in paused
                or fam in month_fams):
            continue
        # a losing week with no series losing day after day: say where it went
        worst = sorted((_net(span(dd, win)), ser) for ser, dd in ser_day.items()
                       if ser_fam.get(ser) == fam)
        worst = [(q, ser) for q, ser in worst if q < -0.5][:2]
        w = v["w"]
        txt = (f"{fam}. Why: {_usd0(_net(w))} over {n} days (quoting "
               f"{_usd0(w['rew'] + w['own'])}, held positions {_usd0(w['cr'] + w['cs'])}), "
               f"but no series in it is losing day after day")
        if worst:
            txt += "; the biggest: " + ", ".join(
                f"{ser} {_usd0(q)}" + ("" if ser in live_ser else " (over)")
                for q, ser in worst)
        txt += f"; {nl} days {_usd0(_net(v['l']))}"
        if _net(v["y"]) > 0.5:
            txt += f"; yesterday {_usd0(_net(v['y']))}"
        recs.append(("NO CHANGE", txt + "."))
    # 3d. lines below the family, and where to double down
    ser_title = {}                    # the newest event's title (the stems)
    ser_titles = defaultdict(list)
    for e in sorted(ev_ser_d, key=lambda e: (ev_first[e], e)):
        if titles.get(e):
            ser_title[ev_ser_d[e]] = titles[e]
            ser_titles[ev_ser_d[e]].append(titles[e])
    ser_name = {s: _common_title(ts) for s, ts in ser_titles.items()}   # what to call it
    sline = advice_lines(ser_fam, ser_grp, ser_title)
    line_sers = defaultdict(set)
    for s, key in sline.items():
        line_sers[key].add(s)
    line_day = {}
    for key, ss in line_sers.items():
        ld = defaultdict(_zero)
        for s in ss:
            for d, a in ser_day[s].items():
                ld[d] = _add(ld[d], a)
        line_day[key] = ld
    line_evs = defaultdict(set)
    for e, s in ev_ser_d.items():
        line_evs[sline[s]].add(e)
    n_ev = defaultdict(int)                                  # series -> its events in the days
    for e, s in ev_ser_d.items():
        n_ev[s] += 1
    # running: quoted now, or earning yesterday, or -- a series listing an
    # event a week or so (daily, weekly) -- earning in the 7 days, between
    # its events now; an event: quoted now or earning yesterday
    live_now = live_ser | {s for s, dd in ser_day.items() if dd.get(y, _zero())["rew"] > 0.005}
    live_now |= {s for s, dd in ser_day.items() if n_ev[s] >= ADVICE_ROUTINE
                 and any(dd.get(d, _zero())["rew"] > 0.005 for d in win)}
    live_ev_now = live_ev | {e for e, dd in ev_all.items() if dd.get(y, _zero())["rew"] > 0.005}

    def sname(s):
        return f"{s} -- {_short(ser_name[s])}" if ser_name.get(s) else s

    def lname(key):
        ss = line_sers[key]
        if len(ss) > 1:
            return f"{key[1]} ({len(ss)} series)"
        s = next(iter(ss))
        return f"{key[1]} ({s})" if key[1] != s else sname(s)
    r_up = ADVICE_DD_MULT ** ADVICE_DD_REW_ELAST - 1
    f_up = ADVICE_DD_MULT ** ADVICE_DD_FILL_ELAST - 1
    dd_cands = []
    for key, ld in line_day.items():
        ss = line_sers[key]
        if (not ss & live_now or key[0] in paused or any(s in flag_verb for s in ss)
                or line_evs[key] & set(flag_ev)):
            continue
        w, l = span(ld, win), span(ld, long_)
        q7, q30 = w["rew"] + w["own"], l["rew"] + l["own"]
        up = sum(1 for d in win if d in ld and ld[d]["rew"] + ld[d]["own"] > 0.5)
        up30 = sum(1 for d in long_ if d in ld and ld[d]["rew"] + ld[d]["own"] > 0.5)
        active = sum(1 for d in long_ if d in ld and ld[d]["rew"] > 0.5)
        active7 = sum(1 for d in win if d in ld and ld[d]["rew"] > 0.5)
        tr7, tr30 = w["own"] + w["cr"] + w["cs"], l["own"] + l["cr"] + l["cs"]
        # a day earning, at the 7-day pace and at the 30-day pace, the lower:
        # a line whose rewards faded this week (or whose held positions
        # just cost it) does not size up on last month's numbers. Held
        # positions count with the fills, and only as losses: a lucky carry
        # is no reason to size up.
        gain = min((r_up * w["rew"] + f_up * min(0.0, tr7)) / max(1, active7),
                   (r_up * l["rew"] + f_up * min(0.0, tr30)) / max(1, active))
        # the 30 days as well as the 7 (Jack 2026-10-25): up on most of the
        # days it earned, its quoting up over them, and the gain at their pace
        if (active >= ADVICE_DD_ACTIVE and _net(l) >= ADVICE_DD_30D and _net(w) >= 0
                and q7 >= ADVICE_DD_7D and up >= ADVICE_DD_UP_DAYS and gain >= ADVICE_DD_GAIN
                and q30 > 0 and up30 >= ADVICE_DD_UP_SHARE_30 * active):
            dd_cands.append((gain, key, w, l, q7, q30, up, up30, active, tr7, tr30))
    dd_cands.sort(key=lambda c: (-c[0], c[1]))

    def fmt(d):
        return f"{datetime.strptime(d, '%Y-%m-%d'):%a %m/%d}"

    def sized_up(key):
        """A line's latest size-up inside ADVICE_DD_RESIZE_DAYS: (ET day,
        size before, size after), or None."""
        t0 = datetime.strptime(today_str, "%Y-%m-%d")
        ups = [(h["up"], _f(h.get("was")), _f(h.get("x")))
               for h in (hist.get(s) or {} for s in line_sers[key])
               if h.get("up") and (t0 - datetime.strptime(h["up"], "%Y-%m-%d")).days
               < ADVICE_DD_RESIZE_DAYS]
        return max(ups) if ups else None

    def size_now(key):
        """(the line's size now, whether a series of it is in the size
        test's half), or (None, False) when the dashboard gave no sizes."""
        ss = [s for s in line_sers[key] if s in dsz]
        if not ss:
            return None, False
        return max(_f(dsz[s][0]) for s in ss), any(_f(dsz[s][1]) > 1.0 for s in ss)

    def gate_holds(key, gain):
        """Why the gate (above) lets no size call on this line, [] when it does."""
        out = []
        ts = defaultdict(list)
        for s in sorted(line_sers[key]):
            if s in size_ev["tests"]:
                ts[size_ev["tests"][s]].append(s)
        for txt, ss in sorted(ts.items()):
            out.append(f"in a test, {txt}"
                       + (f" (on {len(ss)} of its {len(line_sers[key])} series)"
                          if len(ss) < len(line_sers[key]) else ""))
        why = size_ev["families"].get(key[0], (f"the review has no size result for {key[0]}", ""))[0]
        if why:
            out.append(why)
        if gain < ADVICE_DD_MIN_USD:
            out.append(f"its {_signed_usd(gain)} a day is under the ${ADVICE_DD_MIN_USD:g} minimum")
        return out
    picked, dd_held, dd_gated = [], [], []
    for c in dd_cands:
        su = sized_up(c[1])
        now, in_test = size_now(c[1])
        if su:                        # its numbers ran mostly at the old size
            again = datetime.strptime(su[0], "%Y-%m-%d") + timedelta(days=ADVICE_DD_RESIZE_DAYS)
            dd_held.append((True, f"{lname(c[1])} x{_xg(su[1])} -> x{_xg(su[2])} on "
                                  f"{fmt(su[0])} (judged again from {again:%a %m/%d})"))
        elif in_test:                 # the size test sizes it up already
            dd_held.append((False, f"{lname(c[1])} (in the size test's x1.5 half)"))
        elif size_ev is not None and size_ev.get("error"):
            dd_gated.append(lname(c[1]))
        elif size_ev is not None and gate_holds(c[1], c[0]):
            dd_gated.append(f"{lname(c[1])}: " + "; ".join(gate_holds(c[1], c[0])))
        elif len(picked) < ADVICE_MAX_DD:
            picked.append((c, now))
    dd_recs = []
    for (gain, key, w, l, q7, q30, up, up30, active, tr7, tr30), now in picked:
        to = f" (x{_xg(now)} -> x{_xg(now * ADVICE_DD_MULT)})" if now else ""
        dd_recs.append((key, ("DOUBLE DOWN", (
            f"{lname(key)}, {key[0]}: x{ADVICE_DD_MULT:g}{to}. Why: its quoting was up on {up} of "
            f"the {n} days ({_usd0(q7)}, net {_usd0(_net(w))}) and on {up30} of {active} "
            f"earning days over the {nl} ({_usd0(q30)}, net {_usd0(_net(l))}). Its fills and "
            f"held positions came to "
            f"{_usd0(tr7)} over the {n} days and {_usd0(tr30)} over {nl}, against rewards "
            f"{_usd0(w['rew'])} and {_usd0(l['rew'])}: light enough that x{ADVICE_DD_MULT:g} "
            f"adds about {_usd0(gain)} a day earning at either pace (the 10/11 size study: "
            f"rewards +{r_up:.0%}, fill losses +{f_up:.0%})."
            + (f" {size_ev['families'][key[0]][1]}: the family's result, not this line's own."
               if size_ev else "")))))
    dd_keys = {key for key, _ in dd_recs}
    if not any(verb in ("PAUSE", "SHRINK", "HOLD", "TRIM") for verb, _ in recs):
        recs.insert(0, ("NO CUTS" if dd_recs else "NO CHANGES",
                        f"Why: no series' quoting lost on most of the last {n} days and again "
                        f"yesterday, and no family's held positions lost more than "
                        f"{_usd0(-ADVICE_HELD_7D)[1:]} while its quoting paid."))
    recs += [rec for _, rec in dd_recs]
    noted = {t.split(".", 1)[0] for verb, t in recs if verb == "NO CHANGE"}
    keep = sorted((f for f, v in fams.items()
                   if _net(v["w"]) >= ADVICE_KEEP_NET and v["w"]["rew"] + v["w"]["own"] > 0
                   and f not in paused and f not in held_fams and f not in noted),
                  key=lambda f: -_net(fams[f]["w"]))[:3]
    if keep:
        recs.append(("KEEP", ", ".join(f"{f} {_usd0(_net(fams[f]['w']))}" for f in keep)
                     + f" over {n} days ({nl} days "
                     + ", ".join(_usd0(_net(fams[f]["l"])) for f in keep)
                     + "). Why: their rewards cover their fills."))

    # 4. new this week: lines and series first seen in the 7 days, and new
    # events of series that list few (a daily or weekly series' are routine)
    new_ser = {s for s, d in ser_first.items() if d >= win[0]}
    new_lines = sorted((k for k, ss in line_sers.items() if len(ss) > 1 and ss <= new_ser),
                       key=lambda k: (-abs(_net(span(line_day[k], win))), k))
    in_new = set().union(*(line_sers[k] for k in new_lines))
    items = []                                               # (parts so far, text)
    for k in new_lines:
        a = span(line_day[k], win)
        items.append((a, f"{lname(k)}, {k[0]}, from {fmt(min(ser_first[s] for s in line_sers[k]))}"
                         f": {_usd0(_net(a))} so far -- {_early_read(a)}; yesterday "
                         f"{_usd0(_net(span(line_day[k], [y])))}."))
    more = []                         # new series, then new events, biggest first
    for s in new_ser - in_new:
        a = span(ser_day[s], win)
        fam, ln = sline[s]
        more.append((-abs(_net(a)), s, a, f"{sname(s)}, {fam}{'' if ln == s else ' / ' + ln}, "
                                          f"from {fmt(ser_first[s])}: {_usd0(_net(a))} so far -- "
                                          f"{_early_read(a)}."))
    for e, d0 in ev_first.items():
        s = ev_ser_d[e]
        if d0 < win[0] or s in new_ser or n_ev[s] >= ADVICE_ROUTINE:
            continue
        a = span(ev_all.get(e, {}), win)
        if abs(_net(a)) >= ADVICE_NEW_EVENT or a["rew"] >= ADVICE_NEW_EVENT:
            more.append((-abs(_net(a)), e, a, f"the event {evlabel(e)}, {ev_fam.get(e, 'Other')} "
                                              f"/ {s}, from {fmt(d0)}: {_usd0(_net(a))} so far -- "
                                              f"{_early_read(a)}."))
    items += [(a, t) for _, _, a, t in sorted(more, key=lambda m: m[:2])]
    new = [t for _, t in items[:ADVICE_MAX_NEW]]
    if len(items) > ADVICE_MAX_NEW:
        a = _zero()
        for b, _ in items[ADVICE_MAX_NEW:]:
            a = _add(a, b)
        new.append(f"{len(items) - ADVICE_MAX_NEW} more, together {_usd0(_net(a))} "
                   f"({_early_read(a)}).")
    tot = _zero()
    for s in new_ser:
        tot = _add(tot, span(ser_day[s], win))
    new_head = (f"{len(new_ser)} series first seen {fmt(win[0])}-{fmt(y)}"
                + (f" ({len(new_lines)} new line{'' if len(new_lines) == 1 else 's'})"
                   if new_lines else "")
                + f": {_usd0(_net(tot))} so far (rewards {_usd0(tot['rew'])}, fills "
                  f"{_usd0(tot['own'])}, held {_usd0(tot['cr'] + tot['cs'])})."
                if new_ser else "")

    # 5. every line: yesterday / 7 days / 30 days, a call and its why
    def pick(key, ds, sign):
        """(name, running, parts) of the line's event -- or series, when one
        is twice the biggest event -- with the biggest net over `ds` in the
        direction of `sign`; None when nothing moved that way."""
        best = None
        for e in line_evs[key]:
            a = span(ev_all.get(e, {}), ds)
            if _net(a) * sign > 0.5 and (best is None or _net(a) * sign > _net(best[2]) * sign):
                best = (_short(titles.get(e) or e, 44), e in live_ev_now, a)
        for s in line_sers[key] if len(line_sers[key]) > 1 else ():
            a = span(ser_day[s], ds)
            if n_ev[s] > 1 and _net(a) * sign > 0.5 and (
                    best is None or _net(a) * sign >= 2 * _net(best[2]) * sign):
                best = (f"{s} ({n_ev[s]} events)", s in live_now, a)
        return best

    def phrase(u, key, tag=True):
        """A picked event or series: its name (not for a one-event line),
        whether it is still quoted (`tag`), its net and what made it."""
        head = (("" if len(line_evs[key]) == 1 else u[0])
                + (" (not quoted now)" if tag and not u[1] else "")).strip()
        return (f"{head} {_usd0(_net(u[2]))}: " if head else "") + _parts_phrase(u[2])

    def line_call(key, w, l):
        call, why = line_call0(key, w, l)
        flagged = sorted((flag_ev[e], e) for e in line_evs[key] if e in flag_ev)
        if flagged and call not in ("PAUSE", "SHRINK"):
            why += "; " + ", ".join(f"{v} the event {_short(titles.get(e) or e, 44)}"
                                    for v, e in flagged) + " (see the recommendations)"
        su = sized_up(key)
        if su:
            why += f"; sized up x{_xg(su[1])} -> x{_xg(su[2])} on {fmt(su[0])}"
        return call, why

    def line_call0(key, w, l):
        ss = line_sers[key]
        if key in dd_keys:
            return "DOUBLE DOWN", f"x{ADVICE_DD_MULT:g}, see the recommendations"
        verbs = {flag_verb[s] for s in ss if s in flag_verb}
        if verbs:
            return ("PAUSE" if "PAUSE" in verbs else "SHRINK"), "see the recommendations"
        first = min(ser_first[s] for s in ss)
        if first >= win[0]:
            return "NEW", f"from {fmt(first)}: {_early_read(w)}"
        if not ss & live_now:
            ld = line_day[key]
            last = max((d for d in long_ if d in ld and ld[d]["rew"] > 0.005), default=None)
            u = pick(key, win, -1 if _net(w) < 0 else 1)
            return "IDLE", ("nothing quoted now" + (f", last earned {fmt(last)}" if last else "")
                            + (f"; {phrase(u, key, tag=False)}" if u else ""))
        call, why = line_call1(key, w, l)
        if l["rew"] >= ADVICE_FADE_REW and w["rew"] < ADVICE_FADE_SHARE * l["rew"] * n / nl:
            call, why = "WATCH", (f"rewards faded to {_usd0(w['rew'] / n)}/day over the {n} days "
                                  f"from {_usd0(l['rew'] / nl)}/day over {nl}; {why}")
        return call, why

    def line_call1(key, w, l):                 # a quoted line by its P&L
        if _net(w) < -0.5:
            u = pick(key, win, -1)
            txt = phrase(u, key) if u else _parts_phrase(w)
            if u and not u[1]:               # the drag stopped: what the running part did
                la = _zero()
                for e in line_evs[key] & live_ev_now:
                    la = _add(la, span(ev_all.get(e, {}), win))
                txt += f"; the markets still quoted {_usd0(_net(la))} ({_parts_phrase(la)})"
            if _net(l) > 0.5:                # a down week inside an up month
                txt += f"; still {_usd0(_net(l))} over {nl} days"
            return "WATCH", txt
        if _net(l) < -0.5:
            u = pick(key, long_, -1)
            return "WATCH", (f"up {_usd0(_net(w))} over {n} days after {_usd0(_net(l))} over "
                             f"{nl}" + (f"; the {nl}-day drag: {phrase(u, key)}" if u else ""))
        u = pick(key, win, 1) or pick(key, long_, 1)
        return "KEEP", (f"rewards {_usd0(l['rew'])} against fills {_usd0(l['own'])} over {nl} "
                        f"days" + (f"; biggest: {phrase(u, key)}"
                                   if u and len(line_evs[key]) > 1 else ""))
    lines = []
    for fam in sorted({k[0] for k in line_day}):
        rows, rest_n, rest = [], 0, [_zero(), _zero(), _zero()]
        for key in sorted((k for k in line_day if k[0] == fam),
                          key=lambda k: (-_net(span(line_day[k], win)), k[1])):
            ld, ss = line_day[key], line_sers[key]
            yy, w, l = span(ld, [y]), span(ld, win), span(ld, long_)
            moved = any(abs(ld[d][p]) > 0.5 for d in win if d in ld for p in ("rew", "own", "cr", "cs"))
            if ss & live_now:
                shown = (key in dd_keys or any(s in flag_verb for s in ss)
                         or l["rew"] >= ADVICE_LINE_REW or abs(_net(l)) >= ADVICE_LINE_NET
                         or abs(_net(w)) >= ADVICE_LINE_7D)
            else:                            # idle: only what still moves the book
                shown = moved and (abs(_net(l)) >= ADVICE_IDLE_NET
                                   or abs(_net(w)) >= ADVICE_LINE_NET)
            if shown:
                call, why = line_call(key, w, l)
                rows.append({"name": lname(key), "y": _net(yy), "w": _net(w), "l": _net(l),
                             "call": call, "why": why})
            else:
                rest_n += 1
                rest = [_add(rest[0], yy), _add(rest[1], w), _add(rest[2], l)]
        lines.append({"fam": fam, "y": _net(fams[fam]["y"]), "w": _net(fams[fam]["w"]),
                      "l": _net(fams[fam]["l"]), "rows": rows,
                      "rest": (rest_n, _net(rest[0]), _net(rest[1]), _net(rest[2]))
                      if rest_n else None})

    # 6. context: yesterday's rewards against the week, the week against the one before
    context = []
    r_avg = sum(daily[d][0] for d in win) / n
    if r_avg > 0 and y_rew < (1 - ADVICE_REWARD_DROP) * r_avg:
        drops = sorted((fams[f]["y"]["rew"] - fams[f]["w"]["rew"] / n, f) for f in fams)
        drops = [(dv, f) for dv, f in drops if dv < -0.5][:2]
        context.append(f"Rewards {_usd0(y_rew)} were {100 * (1 - y_rew / r_avg):.0f}% under "
                       f"the {n}-day average ({_usd0(r_avg)}/day)"
                       + ("; the biggest drops against each family's average: "
                          + ", ".join(f"{f} {_usd0(dv)}" for dv, f in drops) if drops else "")
                       + ".")
    if len(prev) == ADVICE_DAYS:
        w = [sum(daily[d][k] for d in win) for k in (0, 1)]
        pv = [sum(daily[d][k] for d in prev) for k in (0, 1)]
        line = (f"Week over week: {_usd0(sum(w))} vs {_usd0(sum(pv))} (rewards "
                f"{_usd0(w[0] - pv[0])}, trading {_usd0(w[1] - pv[1])})")
        moves = sorted((_net(v["w"]) - _net(v["p"]), f) for f, v in fams.items())
        drops = [(dv, f) for dv, f in moves if dv < -0.5][:2]
        if sum(w) < sum(pv) and drops:
            line += "; the biggest drops: " + ", ".join(f"{f} {_usd0(dv)}" for dv, f in drops)
        context.append(line + ".")
    if dd_held:
        more = len(dd_held) - ADVICE_MAX_DD_HELD
        context.append("Already sized up, so no DOUBLE DOWN yet: "
                       + "; ".join(t for _, t in dd_held[:ADVICE_MAX_DD_HELD])
                       + (f"; and {more} more" if more > 0 else "") + "."
                       + (f" A size-up runs {ADVICE_DD_RESIZE_DAYS} days at its new size before "
                          f"it is judged again." if any(c[0] for c in dd_held) else ""))
    if dd_gated and size_ev.get("error"):
        context.append(f"No size calls today: {size_ev['error']}. Clearing the 10/11 size "
                       f"study's bar alone: {', '.join(dd_gated[:ADVICE_MAX_DD_HELD])}.")
    elif dd_gated:
        more = len(dd_gated) - ADVICE_MAX_DD_HELD
        context.append("Held back, no size call: " + ". ".join(dd_gated[:ADVICE_MAX_DD_HELD])
                       + (f". And {more} more" if more > 0 else "") + ".")
    adds = (size_ev or {}).get("adds") or {}
    if (dd_gated or dd_recs) and adds.get("n") and adds.get("marginal_per_1k") is not None:
        context.append(f"Measured over {adds['n']} past size-ups, all families: each extra "
                       f"$1,000 resting moved net {_f(adds['marginal_per_1k']):+.2f} a day, "
                       f"against {_f(adds.get('average_per_1k')):+.2f} for the $1,000s already "
                       f"there (before and after, no control).")
    tests = [txt for end, txt in ADVICE_SIZE_TESTS if today_str <= end]
    if dd_recs and tests:
        context.append("Before doubling down: " + "; ".join(tests) + ".")
    if not dd_recs and not dd_held and not dd_gated:
        context.append(f"Double down: no line clears the bar today. Size pays only where fills "
                       f"stay light next to the rewards (fill losses grow about "
                       f"{ADVICE_DD_FILL_ELAST:.2f} per unit of size, rewards "
                       f"{ADVICE_DD_REW_ELAST:.2f}).")
    basis = (f"the IMM bot's book on its dashboard: yesterday against the {n} full ET days "
             f"{win[0][5:].replace('-', '/')}-{win[-1][5:].replace('-', '/')} and the {nl} "
             f"from {long_[0][5:].replace('-', '/')}; rewards as modelled; own fills = the "
             f"day's fills at the day's end, held = positions from earlier days")
    gen = _f(D.get("generated"))
    midnight = ET.localize(datetime.strptime(today_str, "%Y-%m-%d")).timestamp()
    if gen and gen < midnight:
        basis += (f"; the dashboard was last built "
                  f"{datetime.fromtimestamp(gen, ET):%m/%d %H:%M} ET, so yesterday may be "
                  f"partial")
    out = {"title": f"What to do -- {ydate:%a %m/%d}", "basis": basis, "headline": head,
           "drivers": drivers, "recs": recs, "context": context, "new_head": new_head,
           "new": new, "lines": lines, "long_days": nl}
    if dd_calls is not None:
        out["dd_calls"] = score_dd_calls(dd_calls, {k: line_sers[k] for k in dd_keys}, ser_day,
                                         days, line_sers, today_str)
        # beside a size call, or the lines held back
        out["dd_record"] = (dd_record(out["dd_calls"], hist, today_str)
                            if dd_recs or dd_gated else None)
    return out


def advice_text(advice) -> list:
    """The What-to-do block, plain text lines."""
    if advice is None:
        return []
    if advice.get("error"):
        return [f"What to do: unavailable ({advice['error']})", ""]
    out = [f"{advice['title']} ({advice['basis']}):", f"  {advice['headline']}"]
    if advice["drivers"]:
        out.append("  What moved it:")
        out += [f"    - {t}" for t in advice["drivers"]]
    out.append("  Recommendations:")
    out += [f"    {i}. {verb} {t}" for i, (verb, t) in enumerate(advice["recs"], 1)]
    rec = advice.get("dd_record")
    if rec:
        out.append(f"  Past size calls (net a day, {ADVICE_DAYS} days before -> since): "
                   f"{rec['head']}")
        out += [f"    - {r['line']}, called {r['called']}: {_usd0(r['before'])} -> "
                f"{_usd0(r['since'])} ({r['days']} day{'' if r['days'] == 1 else 's'})"
                + (f", sized up {r['sized']}" if r["sized"] else "") for r in rec["rows"]]
    if advice.get("new"):
        out.append(f"  New this week: {advice['new_head']}")
        out += [f"    - {t}" for t in advice["new"]]
    out += [f"  {t}" for t in advice["context"]]
    if advice.get("lines"):
        out.append("  Every line (MLB, Red Rocks, ...): at the end of this email.")
    return out + [""]


def advice_lines_text(advice) -> list:
    """EVERY LINE, plain text: a family's totals, then its lines."""
    if not advice or advice.get("error") or not advice.get("lines"):
        return []
    out = [f"Every line, yesterday / {ADVICE_DAYS} days / {advice.get('long_days', 30)} days "
           f"(the IMM book; What to do's calls):"]
    for f in advice["lines"]:
        out.append(f"  {f['fam']}: {_usd0(f['y'])} / {_usd0(f['w'])} / {_usd0(f['l'])}")
        for r in f["rows"]:
            out.append(f"    - {r['name']}: {_usd0(r['y'])} / {_usd0(r['w'])} / {_usd0(r['l'])}. "
                       f"{r['call']}: {r['why']}.")
        if f["rest"]:
            k, yv, wv, lv = f["rest"]
            out.append(f"    - {k} smaller line{'' if k == 1 else 's'}: {_usd0(yv)} / "
                       f"{_usd0(wv)} / {_usd0(lv)}")
    return out + [""]


_VERB_COLOR = {"PAUSE": C_NEG, "SHRINK": C_NEG, "TRIM": C_NEG, "HOLD": "#9a6a00",
               "WATCH": "#9a6a00", "KEEP": C_POS, "DOUBLE DOWN": C_POS, "NEW": C_EQUITY,
               "IDLE": C_MUTED}


LINES_WHERE = "at the end of this email."


def advice_html(advice, lines_where: str = LINES_WHERE) -> str:
    if advice is None:
        return ""
    if advice.get("error"):
        return (f'<div style="color:{C_MUTED};margin:8px 0">What to do: unavailable '
                f'({_esc(advice["error"])})</div>')
    sub = 'style="font-size:13px;font-weight:600;margin:8px 0 2px"'
    out = [f'<div style="border:1px solid {C_GRID};border-radius:6px;padding:8px 12px;'
           f'margin:10px 0;background:#fbfbf8">'
           f'<div style="font-size:15px;font-weight:600">{_esc(advice["title"])}</div>'
           f'<div style="color:{C_MUTED};font-size:12px">{_esc(advice["basis"])}</div>'
           f'<div style="margin:6px 0">{_esc(advice["headline"])}</div>']
    if advice["drivers"]:
        out.append(f'<div {sub}>What moved it</div><ul style="margin:2px 0;padding-left:20px">'
                   + "".join(f'<li style="margin:3px 0">{_esc(t)}</li>'
                             for t in advice["drivers"]) + "</ul>")
    lis = []
    for verb, t in advice["recs"]:
        color = _VERB_COLOR.get(verb, "#555555")
        lis.append(f'<li style="margin:4px 0"><b style="color:{color}">{_esc(verb)}</b> '
                   f'{_esc(t)}</li>')
    out.append(f'<div {sub}>Recommendations</div>'
               f'<ol style="margin:2px 0;padding-left:20px">{"".join(lis)}</ol>')
    rec = advice.get("dd_record")
    if rec:
        def money(v):
            color = C_POS if v > 0.5 else C_NEG if v < -0.5 else C_INK2
            return f'<td align="right" style="color:{color}">{_esc(_usd0(v))}</td>'
        out.append(f'<div {sub}>Past size calls</div>'
                   f'<div style="color:{C_INK2};font-size:12px">{_esc(rec["head"])}</div>'
                   f'<table cellpadding="3" cellspacing="0" style="border-collapse:collapse;'
                   f'font-size:12px;margin:2px 0"><tr bgcolor="#f0f0f0"><th align="left">Line</th>'
                   f'<th align="left">Called</th><th align="right">{ADVICE_DAYS} days before, '
                   f'a day</th><th align="right">Since, a day</th><th align="right">Days</th></tr>'
                   + "".join(f'<tr><td>{_esc(r["line"])}'
                             + (f' (sized up {_esc(r["sized"])})' if r["sized"] else "")
                             + f'</td><td>{_esc(r["called"])}</td>{money(r["before"])}'
                               f'{money(r["since"])}<td align="right">{r["days"]}</td></tr>'
                             for r in rec["rows"]) + "</table>")
    if advice.get("new"):
        out.append(f'<div {sub}>New this week</div>'
                   f'<div style="color:{C_INK2};font-size:12px">{_esc(advice["new_head"])}</div>'
                   f'<ul style="margin:2px 0;padding-left:20px">'
                   + "".join(f'<li style="margin:3px 0">{_esc(t)}</li>' for t in advice["new"])
                   + "</ul>")
    context = list(advice["context"])
    if advice.get("lines"):
        context.append(f"Every line (MLB, Red Rocks, ...): {lines_where}")
    if context:
        out.append(f'<div style="color:{C_MUTED};font-size:12px;margin-top:6px">'
                   + "<br>".join(_esc(t) for t in context) + "</div>")
    return "".join(out) + "</div>"


def advice_lines_html(advice, families_only: bool = False) -> str:
    """EVERY LINE: one table, a family's totals over its lines, each line's
    call and why under its name (four columns: a phone reads it). Lean
    markup -- attributes over repeated inline styles -- as the email runs
    near Gmail's ~102 KB clip. `families_only`: the totals alone (FOLDS)."""
    if not advice or advice.get("error") or not advice.get("lines"):
        return ""
    nl = advice.get("long_days", 30)

    def cells(vals):
        return "".join(f'<td align="right" style="color:'
                       f'{C_POS if v > 0.5 else C_NEG if v < -0.5 else C_INK2}">'
                       f'{_esc(_usd0(v))}</td>' for v in vals)
    out = [f'<div style="font-size:15px;font-weight:600;margin:16px 0 2px">Every line</div>'
           f'<div style="color:{C_MUTED};font-size:12px;margin-bottom:4px">The IMM book below the '
           f'family -- a sports league, a dashboard group, or a series -- with What to do\'s '
           f'call on each. Yesterday / {ADVICE_DAYS} days / {nl} days.</div>'
           f'<table cellpadding="3" cellspacing="0" width="100%" '
           f'style="border-collapse:collapse;font-size:12px">'
           f'<tr bgcolor="#f0f0f0"><th align="left">Line</th><th align="right">Yday</th>'
           f'<th align="right">{ADVICE_DAYS} days</th><th align="right">{nl} days</th></tr>']
    for f in advice["lines"]:
        out.append(f'<tr bgcolor="#f6f6f4" valign="top" style="font-weight:600"><td>'
                   f'{_esc(f["fam"])}</td>{cells((f["y"], f["w"], f["l"]))}</tr>')
        if families_only:
            continue
        for r in f["rows"]:
            color = _VERB_COLOR.get(r["call"], "#555555")
            out.append(f'<tr valign="top"><td style="padding-left:12px">{_esc(r["name"])}<br>'
                       f'<span style="font-size:11px;color:{C_INK2}"><b style="color:{color}">'
                       f'{_esc(r["call"])}</b> {_esc(r["why"])}</span></td>'
                       f'{cells((r["y"], r["w"], r["l"]))}</tr>')
        if f["rest"]:
            k, yv, wv, lv = f["rest"]
            out.append(f'<tr valign="top" style="color:{C_MUTED}"><td style="padding-left:12px">'
                       f'{k} smaller line{"" if k == 1 else "s"}</td>{cells((yv, wv, lv))}</tr>')
    return "".join(out) + "</table>"


def sub_pnl_by(pf):
    """{n: the day's P&L of numbered subaccount n} = its value move plus the
    cash that left it (a move is no gain or loss). None when either
    morning's per-account values or today's per-account moves are missing,
    or the set of subaccounts changed."""
    before = (pf.get("prior") or {}).get("subs")
    now = (pf.get("subs") or {}).get("accounts")
    moves = pf.get("sub_moves_by")
    if not now or not before or moves is None:
        return None
    before = {int(k): _f(v) for k, v in before.items()}
    if set(before) != set(now):
        return None
    return {n: round(_f(v) - before[n] + moves.get(n, 0.0), 2) for n, v in now.items()}


def day_by_bot(pf, imm_events, rewards_part, d_perps, subs_pnl):
    """The day by bot (BY_BOT_ENABLED): [(bot, $, [(label, $), ...])] over
    BOTS. Each bot's line is its rows' trading at mid plus its own non-trade
    lines: the reward credits (rewards_part, the split's (label, $)) for the
    IMM, the perpetuals for crypto, each numbered subaccount for its bot.
    These plus Kalshi's pricing vs mid make the day change. None without the
    IMM's book (no dashboard) or the day's replay."""
    if imm_events is None or rewards_part is None:
        return None
    trading = dict.fromkeys(BOTS, 0.0)
    for r in pf["rows"]:
        trading[bot_of_event(r["event"], imm_events)] += r["day"]
    parts = {b: [("trading", round(trading[b], 2))] for b in BOTS}
    parts["IMM"].append(rewards_part)
    if d_perps is not None:
        parts["Crypto"].append(("perpetuals", d_perps))
    if subs_pnl is not None:
        by = sub_pnl_by(pf)
        if by is None:
            parts["Other"].append(("subaccounts", subs_pnl))
        else:
            for n, v in sorted(by.items()):
                parts[SUBACCOUNT_BOTS.get(n, "Other")].append((f"subaccount {n}", v))
    return [(b, round(sum(v for _, v in parts[b]), 2), parts[b]) for b in BOTS]


# The bots besides the IMM by event (Jack 2026-12-11: "allow me to see what
# events are driving 'Other'"): the IMM dashboard's Net by bot table opens
# each one's trading line into its events. The IMM's events are the
# dashboard itself.
BOT_EVENTS_BOTS = ("Crypto", "Weather", "Other")
BOT_EVENTS_KEEP = 30                # biggest events kept per bot and day


def bot_events(rows, imm_events, keep=BOT_EVENTS_KEEP):
    """{bot: {"n": events, "top": [[event, $, note], ...]}} for
    BOT_EVENTS_BOTS: each one's trading line in day_by_bot, by event (pf's
    rows, sent to a bot by bot_of_event), the `keep` biggest by size; the
    line less their sum is the smaller ones. None without the IMM's book."""
    if imm_events is None:
        return None
    out = {b: [] for b in BOT_EVENTS_BOTS}
    for r in rows:
        b = bot_of_event(r["event"], imm_events)
        if b in out:
            out[b].append([r["event"], round(_f(r["day"]), 2), r.get("note") or ""])
    for v in out.values():
        v.sort(key=lambda x: (-abs(x[1]), x[0]))
    return {b: {"n": len(v), "top": v[:keep]} for b, v in out.items()}


# Kalshi's reward batch usually lands before the 7am read (~10:15Z); a day
# with no credits at all most likely means it came late (10/22, after the
# Thursday 03:00-05:00 ET maintenance: +$0.00 at 7am, ~+$745 by 13:02 ET)
LATE_PAYOUT_NOTE = ("no reward payout had landed by 7am; a late one shows in "
                    "tomorrow's credits")


def day_split(pf, imm_events=None) -> dict:
    """The day change and its parts, the numbers build_email states, kept
    apart so the IMM dashboard's account card reads the same ones (Jack
    2026-10-29: "also show a small view of total account value, and net from
    crypto, weather, and other (similar to the daily portfolio digest
    email)"). Every figure is None on a first run. d_day is the day (the
    account's move less deposits and withdrawals); parts [(label, $)] split
    the primary's move (d_ek); pricing is its valuation line (px_lbl);
    by_bot is day_by_bot's, with imm_events and the replay, and bot_evs
    bot_events' beside it; late says no reward credits came in at all;
    app_value is the Kalshi app's figure."""
    first = pf["first_run"]
    prior = pf["prior"] or {}
    # Account value on Kalshi's own valuation (cash + their portfolio_value)
    # plus the perpetuals account's equity (9/28 on). The day change compares
    # like with like: perps enter it once both mornings have a value.
    ek = pf["equity_kalshi"]
    perps_eq = pf.get("perps_equity")
    d_ek = None if first else round(
        ek - _f(prior.get("equity_kalshi") or prior.get("equity")), 2)
    prior_perps = prior.get("perps_equity")
    d_perps = (None if first or perps_eq is None or prior_perps is None
               else round(perps_eq - _f(prior_perps), 2))
    # Numbered subaccounts (10/9 on), like the perps: in the day change once
    # both mornings have a value. Cash moved between them and the primary
    # (sub_moves, + = into the primary) is no gain or loss: it comes out of
    # the reward credits, and the subaccounts' line is their move net of it.
    subs_eq = pf.get("subs_equity")
    prior_subs = prior.get("subs_equity")
    d_subs = (None if first or subs_eq is None or prior_subs is None
              else round(subs_eq - _f(prior_subs), 2))
    moves = None if first else pf.get("sub_moves", 0.0)
    subs_pnl = None if d_subs is None else round(d_subs + (moves or 0.0), 2)
    d_equity = None if first else round(d_ek + (d_perps or 0.0) + (d_subs or 0.0), 2)
    # Kalshi's numbered subaccounts are API-only ("not yet supported in the
    # Kalshi web or mobile app", docs.kalshi.com/getting_started/subaccounts),
    # so the app's figure is the main account plus the perps: the headline
    # gives it beside the account value (Jack 2026-10-28: "app shows 58.5k
    # across main account and perps", the email $59.6k).
    app_value = None if subs_eq is None else round(ek + (perps_eq or 0.0), 2)

    # The day change splits exactly into the movers table's trading, the cash
    # that came in with no trade or settlement behind it (reward credits;
    # deposits apart when the transfer reads work), and Kalshi's valuation of
    # the open positions against the marks the rows use: on the last trades
    # Kalshi uses (MARK_BASIS), the two differ only by a residual.
    last_basis = pf.get("mark_basis") == "last"
    at = "last trade" if last_basis else "mid"
    trade_lbl = f"trading (at {at})"
    px_lbl = "valuation residual" if last_basis else "Kalshi's pricing vs mid"
    trading = family_movers(pf["rows"])[1]["day"]
    parts = None                        # [(label, $)] summing to d_ek exactly
    transfers = None if first else pf.get("net_transfers")
    ntc = None if first else pf.get("no_trade_cash")
    # The day's change in collateral Kalshi has returned early (+ = released,
    # - = taken back): cash with no fill or settlement behind it, and Kalshi's
    # valuation moves the other way by the same amount, so it is neither a
    # reward nor P&L and drops out of the split: the reward credits are the
    # no-trade cash less it, and Kalshi's pricing vs mid compares Kalshi's
    # last-trade prices with our mids without it (it held -collat_d before
    # 10/10). None = the prior morning did not record it.
    collat_d = None if first else pf.get("collateral_d", 0.0)
    rewards = None
    if not first:
        if ntc is None:                 # no replay (legacy prior snapshot)
            parts = [(trade_lbl, trading),
                     (f"credits, deposits & {px_lbl}",
                      round(d_ek - trading, 2))]
        else:
            rewards = round(ntc - (transfers or 0.0) - (moves or 0.0)
                            - (collat_d or 0.0), 2)
            parts = [(trade_lbl, trading),
                     ("reward credits" + ("" if transfers is not None else " & deposits")
                      + ("" if moves is not None else " & subaccount moves")
                      + ("" if collat_d is not None else " & Kalshi collateral"), rewards)]
            if transfers:
                parts.append(("deposits/withdrawals", transfers))
            if moves:
                parts.append(("subaccount transfers", moves))
            parts.append((px_lbl,
                          round(d_ek - trading - ntc + (collat_d or 0.0), 2)))

    # The day figure, in the subject and the body, leaves deposits and
    # withdrawals out (Jack 2026-10-04: "make the day figure exclude
    # deposits"): it is the day's change in total profit. Unread transfers
    # stay in it, and the subject says so. Cash moved to a subaccount is
    # still the account's: with the subaccounts in the day change it nets
    # out there; without them (their first morning) it is taken back out.
    d_day = None if first else round(
        d_equity - (transfers or 0.0) - ((moves or 0.0) if d_subs is None else 0.0), 2)
    # the day by bot: the rows by bot plus each bot's own lines; Kalshi's
    # pricing vs mid closes it to the day change
    by_bot = bot_evs = None
    if BY_BOT_ENABLED and rewards is not None and parts:
        by_bot = day_by_bot(pf, imm_events, parts[1], d_perps, subs_pnl)
        if by_bot is not None:
            bot_evs = bot_events(pf["rows"], imm_events)
    return {"d_ek": d_ek, "d_perps": d_perps, "d_subs": d_subs, "moves": moves,
            "subs_pnl": subs_pnl, "d_equity": d_equity, "app_value": app_value,
            "at": at, "trade_lbl": trade_lbl, "px_lbl": px_lbl, "trading": trading,
            "transfers": transfers, "ntc": ntc, "collat_d": collat_d,
            "rewards": rewards, "parts": parts, "d_day": d_day, "by_bot": by_bot,
            "bot_evs": bot_evs,
            "pricing": dict(parts or []).get(px_lbl),
            "late": rewards is not None and abs(rewards) < 1.0}


def _utc_ts(s):
    """A snapshot's created_utc as epoch seconds (None if unreadable)."""
    try:
        return datetime.strptime(s or "", "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp()
    except ValueError:
        return None


def account_ladder(pf):
    """The account value built up from the shards (Jack 2026-11-06: "make
    sure to include how much $ is in each shard and how it ladders to the
    total account value"): [{"k", "lbl", "cash", "pos", "total"}], cash /
    pos None where a line has no split. k = "shard" (the main account's
    shards 0-3), "main" (= their sum: cash + Kalshi's valuation), "perps",
    "app" (= the Kalshi app's figure; only beside subaccounts), "sub" (each
    numbered subaccount, API-only) and "value" (= the account value). The
    email and the IMM dashboard's account card both render it. None when
    the shard split did not read."""
    sh = pf.get("shards")
    if not sh:
        return None
    rows = [{"k": "shard", "lbl": f"Shard {r['shard']} · {r['name']}", "cash": r["cash"],
             "pos": r["positions"], "total": r["total"]} for r in sh["rows"]]
    cash, kpv = pf["cash"], pf["kalshi_positions_value"]
    rows.append({"k": "main", "lbl": "Main account", "cash": cash, "pos": kpv,
                 "total": pf["equity_kalshi"]})
    perps_eq, perps = pf.get("perps_equity"), pf.get("perps")
    if perps_eq is not None:
        pc = None if perps is None or pf.get("perps_stale") else perps.get("settled_funds")
        rows.append({"k": "perps", "lbl": "Perpetuals" + (" (yesterday's value)" if pf.get("perps_stale") else ""),
                     "cash": pc, "pos": None if pc is None else round(perps_eq - pc, 2),
                     "total": perps_eq})
    subs_eq, subs = pf.get("subs_equity"), pf.get("subs") or {}
    if subs_eq is not None:
        rows.append({"k": "app", "lbl": "Kalshi app", "cash": None, "pos": None,
                     "total": round(pf["equity_kalshi"] + (perps_eq or 0.0), 2)})
        if subs.get("accounts") and not pf.get("subs_stale"):
            parts, cash_by = subs.get("parts") or {}, subs.get("cash_by") or {}
            for n, v in sorted(subs["accounts"].items()):
                on = sorted(int(k) for k, c in (cash_by.get(n) or {}).items() if abs(_f(c)) >= 0.005)
                lbl = (f"Subaccount {n}" + (f" · {SUBACCOUNT_NAMES[n]}" if n in SUBACCOUNT_NAMES else "")
                       + (" (shard " + ", ".join(map(str, on)) + ")" if on else ""))
                pt = parts.get(n) or {}
                rows.append({"k": "sub", "lbl": lbl, "cash": pt.get("cash"),
                             "pos": pt.get("positions"), "total": v})
        else:
            rows.append({"k": "sub", "lbl": "Subaccounts (yesterday's value)", "cash": None,
                         "pos": None, "total": subs_eq})
    rows.append({"k": "value", "lbl": "Account value", "cash": None, "pos": None,
                 "total": pf.get("account_value")})
    return rows


def account_summary(pf, split) -> dict:
    """The IMM dashboard's account card, JSON-ready: the account value and
    its parts, the Kalshi app's figure, total profit, and day_split's day by
    bot over pf's window (since / until: the prior snapshot's time and this
    read's), with evs = the bots besides the IMM by event (bot_events). The dashboard makes one live each build; each morning's email
    keeps its own (record_day_by_bot)."""
    prior = pf.get("prior") or {}
    return {"since": _utc_ts(prior.get("created_utc")),
            "until": _utc_ts((pf.get("snapshot") or {}).get("created_utc")),
            "value": pf.get("account_value"), "app": split["app_value"],
            "profit": pf.get("total_profit"), "cash": pf.get("cash"),
            "positions": pf.get("kalshi_positions_value"),
            "perps": pf.get("perps_equity"), "subs": pf.get("subs_equity"),
            "unpaid": (pf.get("unpaid") or {}).get("total"),
            "day": split["d_day"], "basis": split["at"],
            "bots": [[b, tot, [[k, v] for k, v in ps]] for b, tot, ps in split["by_bot"] or []],
            "evs": split.get("bot_evs"),
            "resid": split["pricing"], "resid_lbl": split["px_lbl"],
            "transfers": split["transfers"], "moves": split["moves"],
            "late": split["late"], "ladder": account_ladder(pf)}


LADDER_SIGN = {"shard": "", "main": "=", "perps": "+", "app": "=", "sub": "+", "value": "="}
LADDER_TITLE = "Account value by shard"
LADDER_NOTE = "cash + open positions at Kalshi's valuation"
LADDER_RESID_NOTE = 5.0      # say so when this much of Kalshi's valuation sits in shard 0 unplaced


def _ladder_resid(pf) -> str:
    r = _f((pf.get("shards") or {}).get("resid"))
    return ("" if abs(r) < LADDER_RESID_NOTE else
            f"Shard 0's positions include {_signed_usd(r)} of Kalshi's valuation "
            f"not matched to a market (a market with no trade on record).")


def ladder_text(pf) -> list:
    """account_ladder as plain-text lines ([] without a shard split)."""
    rows = account_ladder(pf)
    if not rows:
        return []
    m = lambda v: "" if v is None else f"{v:,.2f}"
    out = [f"{LADDER_TITLE} ({LADDER_NOTE}):",
           f"  {'':44s} {'CASH':>11s}   {'POSITIONS':>11s}   {'TOTAL':>11s}"]
    for r in rows:
        sign = LADDER_SIGN.get(r["k"], "")
        lbl = (f"{sign} " if sign else "    ") + r["lbl"]
        split = r["cash"] is not None and r["pos"] is not None
        out.append(f"  {lbl[:44]:44s} {m(r['cash']):>11s} {'+' if split else ' '} "
                   f"{m(r['pos']):>11s} {'=' if split else ' '} {m(r['total']):>11s}")
    note = _ladder_resid(pf)
    if note:
        out.append(f"  ({note})")
    return out


def ladder_html(pf) -> str:
    """account_ladder as the email's table ("" without a shard split)."""
    rows = account_ladder(pf)
    if not rows:
        return ""
    usd = lambda v: "" if v is None else f"{v:,.2f}"
    h = [f'<div style="font-size:15px;font-weight:600;margin:10px 0 4px">{LADDER_TITLE} '
         f'<span style="color:{C_MUTED};font-weight:400;font-size:13px">{_esc(LADDER_NOTE)}</span></div>',
         '<table style="border-collapse:collapse;font-size:13px;margin-bottom:6px">',
         f'<tr style="background:#f0f0f0;font-weight:600"><td style="{TDL}"></td>'
         f'<td style="{TD}">Cash $</td><td style="{TD}">Open positions $</td>'
         f'<td style="{TD}">Total $</td></tr>']
    for r in rows:
        k, sign = r["k"], LADDER_SIGN.get(r["k"], "")
        sub = k in ("main", "app", "value")
        style = (' style="background:#e8e8e4;font-weight:700"' if k == "value" else
                 ' style="background:#f6f6f4;font-weight:600"' if sub else "")
        lbl = (f'{sign}&nbsp;' if sign else '&nbsp;&nbsp;&nbsp;') + _esc(r["lbl"])
        h.append(f'<tr{style}><td style="{TDL}">{lbl}</td><td style="{TD}">{usd(r["cash"])}</td>'
                 f'<td style="{TD}">{usd(r["pos"])}</td><td style="{TD}">{usd(r["total"])}</td></tr>')
    h.append('</table>')
    note = _ladder_resid(pf)
    if note:
        h.append(f'<div style="color:{C_MUTED};font-size:12px;margin-bottom:6px">{_esc(note)}</div>')
    return "".join(h)


DAY_BY_BOT_PATH = os.path.join(LOG_DIR, "day_by_bot.json")
DAY_BY_BOT_KEEP = 60                # mornings kept


def record_day_by_bot(day: str, summary: dict, path: str = DAY_BY_BOT_PATH) -> None:
    """Keeps a morning's account_summary under its date (real runs only):
    the dashboard's email-day columns read the file."""
    try:
        with open(path, encoding="utf-8") as f:
            store = json.load(f)
    except (OSError, ValueError):
        store = {}
    store[day] = summary
    store = dict(sorted(store.items())[-DAY_BY_BOT_KEEP:])
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(store, f, indent=1)
    os.replace(path + ".tmp", path)


# THE SIZE BUDGET (Jack 2026-12-28: "use the review's size limit and attach
# the long tables"). Gmail cuts a message near 102 KB of HTML (a community
# figure); the digests of 12/14 to 12/28 ran 179 to 208 KB, so it cut off
# inside Biggest movers on 13 of those 15 mornings. EMAIL_BUDGET is the
# review's (send_imm_review). Over it, these folds go one at a time, in this
# order, until the page fits; the whole digest is then attached.
FIT_ENABLED = os.environ.get("PF_FIT", "1") != "0"
EMAIL_BUDGET = int(os.environ.get("PF_EMAIL_BUDGET", "95000"))
FOLDS = (
    ("lines", "Every line, down to each family's totals"),
    ("days", "the daily P&L table past its last 7 days"),
    ("next7", "the next 7 days' settlements, to one row a day"),
    ("paid", "rewards paid against modelled, to the totals"),
    ("events", "the event rows of the biggest movers"),
    ("movers", "the biggest movers past the top 10 families"),
    ("all_lines", "Every line's family totals"),
)
FOLD_MOVERS = 10                  # the families "movers" keeps
OLDER_DAYS = ("<!--older-days-->", "<!--/older-days-->")     # send_imm_digest's daily table


def page_bytes(page: str) -> int:
    """What Gmail's clip counts: bytes of the HTML (UTF-8), not characters."""
    return len(page.encode("utf-8"))


def cut_older_days(html: str) -> str:
    """The IMM section with its daily table's older rows left out."""
    a, b = html.find(OLDER_DAYS[0]), html.find(OLDER_DAYS[1])
    if a < 0 or b < a:
        return html
    n = html[a:b].count("<tr")
    return (html[:a] + f'<tr><td colspan="5" style="color:{C_MUTED}">+{n} earlier day'
            f'{"" if n == 1 else "s"}, in the attached full digest</td></tr>'
            + html[b + len(OLDER_DAYS[1]):])


def fold_note(fold, over: bool) -> str:
    """The line at the top that names what was shortened."""
    if not fold:
        return ""
    names = [lab for key, lab in FOLDS if key in fold]
    out = (f'<div style="color:{C_MUTED};font-size:12px;margin:2px 0">Shortened to stay under '
           f"Gmail's size clip: {_esc('; '.join(names))}. The attached full digest has "
           f'everything.</div>')
    if over:
        out += (f'<div style="color:{C_NEG};font-size:12px;font-weight:600;margin:2px 0">Still over '
                f'the size budget: if Gmail cuts it off, read the attached full digest.</div>')
    return out


def fit_email(*args, budget: int = None, **kw):
    """build_email's (subject, text, html) plus the whole page when it had to
    be shortened, else None. A fold that saves nothing is skipped, one that
    fails ends the folding with the page as it was."""
    budget = EMAIL_BUDGET if budget is None else budget
    subject, text, full = build_email(*args, **kw)
    page, fold = full, ()
    if not FIT_ENABLED or page_bytes(full) <= budget:
        return subject, text, full, None
    try:
        for key, _lab in FOLDS:
            shorter = build_email(*args, fold=fold + (key,), **kw)[2]
            if page_bytes(shorter) < page_bytes(page):
                page, fold = shorter, fold + (key,)
            if page_bytes(page) <= budget:
                break
        if page_bytes(page) > budget and fold:
            page = build_email(*args, fold=fold, over=True, **kw)[2]
    except Exception as e:                        # never holds the email
        log(f"! digest not shortened any further: {e!r}")
    log(f"digest size: {page_bytes(full):,} -> {page_bytes(page):,} bytes (budget {budget:,}); "
        f"shortened: {', '.join(fold) or 'nothing'}")
    return subject, text, page, full if fold else None


def full_attachment(today: str, page: str, chart_png=None):
    """(name, html file) of the whole digest, its chart inside the file."""
    if chart_png and os.path.exists(chart_png):
        with open(chart_png, "rb") as f:
            page = page.replace("cid:balancechart", "data:image/png;base64,"
                                + base64.b64encode(f.read()).decode("ascii"))
    return (f"portfolio-digest-full-{today}.html",
            '<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1">'
            f'<title>Kalshi portfolio {today} (full)</title></head><body>{page}</body></html>')


# ----------------------------------------------------------------------------
# Account B (Jack 2027-01-01: "Build both": "Two-account reporting")
# ----------------------------------------------------------------------------
# The IMM is moving from account A to account B (Jack's personal account, which
# also holds hand positions). B is read by the very code that reads A, signed by
# B's key, and keeps its own mornings under names no reader of A's files matches.
# Nothing here may hold or change A's part of the email.
B_BOT, B_HAND = "IMM bot", "Hand positions"
B_HISTORY_EXTRA = ["total_profit", "day", "day_bot", "day_hand", "day_rewards",
                   "bot_positions", "hand_positions"]


def b_snapshot_path(d) -> str:
    return os.path.join(DATA_DIR, f"account_b_snapshot_{d}.json")


def b_history_path() -> str:
    return os.path.join(DATA_DIR, "account_b_history.csv")


def load_prior_b(today_str: str, now_utc: datetime = None):
    """B's newest snapshot dated before today, or None (B's day then starts
    tomorrow). One older than LOOKBACK_H is no start either: the settlements are
    read only that far back, and a payout missed would read as a reward."""
    best = None
    for p in glob.glob(os.path.join(DATA_DIR, "account_b_snapshot_*.json")):
        m = re.search(r"account_b_snapshot_(\d{4}-\d{2}-\d{2})\.json$", p)
        if m and m.group(1) < today_str and (best is None or m.group(1) > best[0]):
            best = (m.group(1), p)
    if not best:
        return None
    try:
        with open(best[1], encoding="utf-8") as f:
            snap = json.load(f)
    except (OSError, ValueError) as e:
        log(f"! account B: prior snapshot {best[1]} unreadable: {e}")
        return None
    at = _utc_ts(snap.get("created_utc"))
    now = (now_utc or datetime.now(timezone.utc)).timestamp()
    if at is None or now - at > LOOKBACK_H * 3600:
        log(f"! account B: the prior snapshot ({best[0]}) is too old to start the day from")
        return None
    return snap


def pending_out(client) -> float:
    """$ withdrawn whose record still reads "pending". The cash leaves at the
    request and fetch_transfers counts it only once applied, so until then it is
    in neither account: both_accounts counts it, or money on its way from one
    account to the other would read as a loss."""
    resp = client.get("/portfolio/withdrawals", params={"limit": 200})
    items = next((v for v in resp.values() if isinstance(v, list)), [])
    return round(sum(_f(w.get("amount_cents")) for w in items
                     if str(w.get("status") or "").lower() == "pending") / 100.0, 2)


def b_bot_book(status_dir: str, t0: datetime, t1: datetime):
    """(contracts per ticker, tickers) of B's own bot: the book in its state
    file, and every market it filled in from t0 to t1."""
    with open(os.path.join(status_dir, "imm_state.json"), encoding="utf-8") as f:
        own = {t: _f(q) for t, q in (json.load(f).get("own_pos") or {}).items() if abs(_f(q)) > 1e-9}
    tickers, day = set(own), t0.date()
    while day <= t1.date():                       # the sinks are one file per UTC day
        try:
            with open(os.path.join(status_dir, f"fills_{day}.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:            # the line being written
                        continue
                    if r.get("ticker") and _f(r.get("ts")) > t0.timestamp():
                        tickers.add(r["ticker"])
        except FileNotFoundError:
            pass
        day += timedelta(days=1)
    return own, tickers


def b_positions(pf, own) -> dict:
    """{"bot" / "hand": [markets, $]}: B's open positions at last trade, the bot's
    contracts apart from the rest. In a market both hold, the bot's share is its
    own contracts and the rest is by hand."""
    out = {"bot": [0, 0.0], "hand": [0, 0.0]}
    for legs in (pf["snapshot"].get("tickers") or {}).values():
        for t, r in legs.items():
            pos, cost = _f(r["pos"]), _f(r["cost"])
            px = r["last"] if r.get("last") is not None else r.get("mark")
            total, mine = side_value(pos, px, cost), own.get(t, 0.0)
            bot = side_value(mine, px, cost * abs(mine / pos)) if mine and pos else 0.0
            for k, q, v in (("bot", mine, bot), ("hand", pos - mine, total - bot)):
                if abs(q) > 1e-9:
                    out[k] = [out[k][0] + 1, round(out[k][1] + v, 2)]
    return out


def b_bot_line(status_dir: str) -> str:
    """B's bot in a line, from its own status file ("" when unreadable)."""
    try:
        with open(os.path.join(status_dir, "status_incentive_mm.json"), encoding="utf-8") as f:
            s = json.load(f)
        at = datetime.fromisoformat(str(s["updated_at"]).replace("Z", "+00:00"))
        return (f"{s.get('mode') or '?'}, last cycle {at.astimezone(ET):%m/%d %H:%M} ET: "
                f"{s.get('markets_line') or 'nothing quoted'}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ""


def account_b(now_utc: datetime, today_str: str, ids=None):
    """Account B's morning, or None with one account to report (IMM_REPORT_B=0, or
    its bot has never saved a state): {"pf", "split", "pos", "day", "bot",
    "in_transit"}, or {"error": why}. Never raises."""
    try:
        import imm_two_accounts as two
        if "b" not in two.accounts(a_dir=IMM_STATUS_DIR):
            return None
        folder = two.sibling_dir(IMM_STATUS_DIR)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}
    try:
        log("account B: reading")
        client = two.reads_as("b").signed_client()
        pf = build_kept(now_utc, ids or {}, "b", lambda d: load_prior_b(d, now_utc),
                        with_unpaid=False, client=client)
    except Exception as e:
        log(f"! account B not read: {e!r}")
        return {"error": f"{type(e).__name__}: {e}"}
    out = {"pf": pf, "split": None, "pos": None, "day": None, "bot": b_bot_line(folder),
           "in_transit": None}
    events, prior = None, pf["prior"] or {}
    try:
        since = _utc_ts(prior.get("created_utc"))
        t0 = (now_utc - timedelta(hours=24) if since is None
              else datetime.fromtimestamp(since, timezone.utc))
        own, traded = b_bot_book(folder, t0, now_utc)
        pf["snapshot"]["bot_tickers"] = sorted(traded)
        out["pos"] = b_positions(pf, own)
        # what the bot held yesterday too: a market settled since is in neither
        events = {pf["ev_map"].get(t) or event_from_ticker(t)
                  for t in traded | set(prior.get("bot_tickers") or [])}
    except Exception as e:
        log(f"! account B: its bot's book not read, no bot / hand split: {e!r}")
    try:
        out["split"] = day_split(pf, events)
        out["day"] = b_day(out["split"])
    except Exception as e:
        log(f"! account B: {e!r}")
        return {"error": f"{type(e).__name__}: {e}"}
    try:
        out["in_transit"] = {"a": pending_out(build_client()), "b": pending_out(client)}
        pf["snapshot"]["in_transit"] = out["in_transit"]
    except Exception as e:
        log(f"! withdrawals on their way out not read: {e!r}")
    log(f"account B: read, value ${pf['account_value']:,.2f}")
    return out


def build_kept(now_utc: datetime, ids: dict, slot: str, load_prior, **kw) -> dict:
    """build_portfolio from the slot's own mornings; "kept_wrong" when the newest one is the
    other account's. The snapshot names its account for tomorrow's check."""
    wrong = []

    def own(day):
        prior = load_prior(day)
        if is_other_accounts(prior, ids, slot):
            log(f"! {KEPT_NOTE}")
            wrong.append(day)
            return None
        return prior
    pf = build_portfolio(now_utc, load_prior=own, **kw)
    pf["kept_wrong"] = bool(wrong)
    if ids.get(slot):
        pf["snapshot"]["account"] = ids[slot]
    return pf


def b_day(split):
    """B's day, {"total", "bot", "bot_parts", "hand", "rewards", "resid"}: the bot
    is its events' trading and the reward credits, by hand is every other event
    (perpetuals and subaccounts too). bot and hand are None when the bot's book
    or the day's replay did not read; None on B's first morning."""
    if split["d_day"] is None:
        return None
    by = {b: (tot, ps) for b, tot, ps in split["by_bot"] or []}
    return {"total": split["d_day"],
            "bot": by["IMM"][0] if by else None,
            "bot_parts": by["IMM"][1] if by else None,
            "rewards": split["rewards"],
            "hand": round(sum(v[0] for k, v in by.items() if k != "IMM"), 2) if by else None,
            "resid": split["pricing"]}


def save_b(b, today_str: str) -> None:
    """Keep B's morning (real runs only): tomorrow's start, and its history."""
    pf, day, pos = b["pf"], b["day"] or {}, b["pos"] or {}
    os.makedirs(DATA_DIR, exist_ok=True)
    row = upsert_history([], today_str, pf["cash"], pf["positions_value"], pf["equity"],
                         pf["kalshi_positions_value"], pf.get("perps_equity"), None,
                         pf.get("subs_equity"), pf.get("deposited"), pf.get("withdrawn"),
                         pf.get("collateral_returned"))[0]
    row.update(total_profit=pf.get("total_profit"), day=day.get("total"), day_bot=day.get("bot"),
               day_hand=day.get("hand"), day_rewards=day.get("rewards"),
               bot_positions=(pos.get("bot") or [None, None])[1],
               hand_positions=(pos.get("hand") or [None, None])[1])
    path, rows = b_history_path(), []
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f) if r.get("date") and r["date"] != today_str]
    rows = sorted(rows + [row], key=lambda r: r["date"])
    with open(path + ".tmp", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=HISTORY_COLS + B_HISTORY_EXTRA, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    with open(b_snapshot_path(today_str) + ".tmp", "w", encoding="utf-8") as f:
        json.dump(pf["snapshot"], f, indent=1)
    os.replace(path + ".tmp", path)
    os.replace(b_snapshot_path(today_str) + ".tmp", b_snapshot_path(today_str))


def both_accounts(pf, split, b) -> dict:
    """A and B added up: {"value", "cash", "positions", "profit", "day", "why",
    "notes"}. Each account's P&L leaves out its own deposits and withdrawals, so
    money moved from one to the other cancels; while it is on its way
    (pending_out) it is added back here. day None = why says so."""
    import imm_two_accounts as two
    pb, sb = b["pf"], b["split"]
    la, lb = two.letters()

    def plus(x, y):
        return None if x is None or y is None else round(x + y, 2)

    now = b["in_transit"]
    was = (pb["prior"] or {}).get("in_transit")
    transit = None if now is None else round(now["a"] + now["b"], 2)
    out = {"value": plus(pf.get("account_value"), pb["account_value"]),
           "cash": plus(pf["cash"], pb["cash"]),
           "positions": plus(pf["kalshi_positions_value"], pb["kalshi_positions_value"]),
           "profit": plus(plus(pf.get("total_profit"), pb["total_profit"]), transit or 0.0),
           "day": None, "why": "", "notes": []}
    for n, p in ((la, pf), (lb, pb)):
        if p.get("kept_wrong"):
            out["notes"].append(f"account {n}: {KEPT_NOTE}")
    if transit:
        who = " and ".join(f"{n} ${now[k]:,.2f}" for k, n in (("a", la), ("b", lb)) if now[k])
        out["notes"].append(f"withdrawn and still pending, in neither account's value: {who}; "
                            "both accounts' profit and day count it")
    if now is None:
        out["notes"].append("pending withdrawals did not load: money on its way between the "
                            "accounts would show as a loss")
    d_a, d_b = (pf["prior"] or {}).get("date"), (pb["prior"] or {}).get("date")
    if d_b is None:
        out["why"] = "from tomorrow"
    elif split["d_day"] is None or d_a != d_b:
        out["why"] = "n/a"
        out["notes"].append(f"no day for both: account {la}'s runs from {d_a or 'today'}, "
                            f"account {lb}'s from {d_b}")
    else:
        moved = 0.0 if transit is None or was is None else transit - _f(was["a"]) - _f(was["b"])
        out["day"] = round(split["d_day"] + sb["d_day"] + moved, 2)
        unread = [n for n, s in ((la, split), (lb, sb)) if s["transfers"] is None]
        if unread:
            out["notes"].append(f"{' and '.join(unread)}'s deposits and withdrawals did not load: "
                                "money moved between the accounts would show as profit or loss")
    return out


def b_rows(pf, split, b):
    """The top table: [(name, value, cash, positions, day, profit)], a day as
    its words where there is no number."""
    import imm_two_accounts as two
    pb, both = b["pf"], both_accounts(pf, split, b)
    la, lb = two.letters()
    return ([(f"Account {la}", pf.get("account_value"), pf["cash"], pf["kalshi_positions_value"],
              "from tomorrow" if split["d_day"] is None else split["d_day"], pf.get("total_profit")),
             (f"Account {lb}", pb["account_value"], pb["cash"], pb["kalshi_positions_value"],
              "from tomorrow" if b["split"]["d_day"] is None else b["split"]["d_day"],
              pb["total_profit"]),
             ("Both", both["value"], both["cash"], both["positions"],
              both["why"] if both["day"] is None else both["day"], both["profit"])],
            both["notes"])


def b_detail(b, show=lambda v: f"{v:+,.2f}") -> list:
    """Account B's own lines, [(label, words)]: its bot, its bot's share of the
    positions and the day, and the hand positions'. `show` prints a P&L."""
    day, pos = b["day"], b["pos"]
    bot, hand = [], []
    if pos is not None:
        for out, k in ((bot, "bot"), (hand, "hand")):
            n, v = pos[k]
            out.append(f"${v:,.2f} in {n} market{'' if n == 1 else 's'} at last trade")
    if day is None:
        out = "day from tomorrow: no earlier snapshot to start from"
        bot.append(out)
        hand.append(out)
    elif day["bot"] is not None:
        bot.append(f"day {show(day['bot'])} = "
                   + ", ".join(f"{k} {show(v)}" for k, v in day["bot_parts"]))
        hand.append(f"day {show(day['hand'])}"
                    + (f" (and {show(day['resid'])} of Kalshi's valuation, nobody's)"
                       if abs(day["resid"] or 0.0) >= 0.005 else ""))
    rows = [(B_BOT, "; ".join(bot)), (B_HAND, "; ".join(hand))] if bot else [
        (f"{B_BOT} / {B_HAND.lower()}", "not split today: the bot's own book did not load")]
    if b["bot"]:
        rows.append(("Bot now", b["bot"]))
    return rows


B_PROFIT_NOTE = "account B's total profit is all time: hand trading from before the IMM moved in too"


def b_error_line(b) -> str:
    import imm_two_accounts as two
    la, lb = two.letters()
    return (f"Account {lb} could not be read this morning ({str(b['error'])[:200]}). "
            f"Everything below is account {la} alone.")


def b_text(pf, split, b) -> list:
    if b.get("error"):
        return [b_error_line(b)]
    rows, notes = b_rows(pf, split, b)

    def cell(v, signed=False):
        return ("n/a" if v is None else v if isinstance(v, str) else
                f"{v:+,.2f}" if signed else f"${v:,.2f}")

    out = [f"{'':10s} {'VALUE':>14s} {'CASH':>14s} {'POSITIONS':>14s} {'DAY':>14s} {'TOTAL PROFIT':>14s}"]
    out += [f"{n:10s} {cell(v):>14s} {cell(c):>14s} {cell(p):>14s} {cell(d, True):>14s} {cell(t, True):>14s}"
            for n, v, c, p, d, t in rows]
    out += [f"  {rows[1][0]}, {k}: {w}" for k, w in b_detail(b)]
    return out + [f"  ({n})" for n in notes + [B_PROFIT_NOTE]]


def b_html(pf, split, b) -> str:
    if b.get("error"):
        return (f'<div style="color:{C_NEG};font-weight:600;margin:6px 0">'
                f'{_esc(b_error_line(b))}</div>')
    rows, notes = b_rows(pf, split, b)

    def cell(v, signed=False):
        return (f'<td style="{TD}">' + ("n/a" if v is None else _esc(v) if isinstance(v, str) else
                                        _pnl_span(v) if signed else f"${v:,.2f}") + "</td>")

    h = ['<table style="border-collapse:collapse;font-size:14px;margin:8px 0 4px">'
         '<tr style="background:#f0f0f0;font-weight:600">'
         + "".join(f'<td style="{TDL if i == 0 else TD}">{c}</td>' for i, c in enumerate(
             ("", "Account value", "Cash", "Open positions", "Day", "Total profit"))) + "</tr>"]
    for n, v, c, p, d, t in rows:
        h.append(f'<tr{" style=" + chr(34) + "font-weight:700" + chr(34) if n == "Both" else ""}>'
                 f'<td style="{TDL}">{n}</td>{cell(v)}{cell(c)}{cell(p)}{cell(d, True)}{cell(t, True)}</tr>')
    h.append("</table>")
    h.append(f'<div style="color:{C_INK2};font-size:13px;margin-bottom:10px">'
             + "<br>".join(f"<b>{rows[1][0]}, {_esc(k)}</b>: {w}" for k, w in b_detail(
                 {**b, "bot": _esc(b["bot"])}, show=_pnl_span))
             + f'<br><span style="color:{C_MUTED};font-size:12px">'
             + "<br>".join(_esc(n[0].upper() + n[1:]) + "." for n in notes + [B_PROFIT_NOTE])
             + "</span></div>")
    return "".join(h)


def build_email(pf, history, chart_ok: bool, imm=None, advice=None, imm_events=None,
                fold=(), over: bool = False, next7=None, paid=None, acct_b=None):
    """(subject, text, html). `imm` is imm_section()'s result: the IMM bot's
    section goes after the movers table, and its PICK-OFF flag onto the
    subject; None leaves the email as it was before 2026-10-02. `advice` is
    imm_advice()'s result (or {"error": why}): the What-to-do block, under
    the day change; None leaves it out. `imm_events` is imm_book_events():
    the day-by-bot block under the day change; None leaves it out. `fold`:
    the FOLDS keys the html leaves to the attached digest (fit_email).
    `next7` is next7_block()'s: before the movers; None leaves it out. `paid`
    is rewards_paid()'s, after it; None leaves it out. `acct_b` is account_b()'s:
    account B and both together, above account A's figures; None leaves the
    email as it was with one account."""
    today = pf["today"]
    # The "Settled since yesterday, by series" table is gone (Jack
    # 2026-09-29: "remove 'Settled since yesterday, by series'"); settled
    # events stay in the movers table, tagged "settled".
    first = pf["first_run"]
    prior = pf["prior"] or {}
    # the day change and its parts (day_split)
    split = day_split(pf, imm_events)
    (d_perps, moves, subs_pnl, app_value, at, px_lbl, trading, transfers, collat_d,
     rewards, parts, d_day, by_bot, pricing, late) = (split[k] for k in (
         "d_perps", "moves", "subs_pnl", "app_value", "at", "px_lbl", "trading",
         "transfers", "collat_d", "rewards", "parts", "d_day", "by_bot", "pricing",
         "late"))
    ek = pf["equity_kalshi"]
    perps_eq = pf.get("perps_equity")
    acct = pf.get("account_value", ek)
    prior_perps = prior.get("perps_equity")
    subs_eq = pf.get("subs_equity")
    prior_subs = prior.get("subs_equity")
    if subs_eq is None:
        subs_note = ""
    else:
        why = ("yesterday's value: today's read failed" if pf.get("subs_stale")
               else "first counted today, so not in the day change"
               if not first and prior_subs is None else "")
        subs_note = " (API-only, not in the app" + (f"; {why}" if why else "") + ")"
    accts = (pf.get("subs") or {}).get("accounts") or {}
    subs_label = (f"subaccount {next(iter(accts))}" if len(accts) == 1
                  else "subaccounts")
    unpaid = pf.get("unpaid") or None
    unpaid_total = unpaid.get("total") if unpaid else None
    after_txt = ("" if unpaid_total is None else
                 f"  (est. ${acct + unpaid_total:,.2f} after rewards are paid out)")
    if perps_eq is None:
        perps_note = ""
    elif pf.get("perps_stale"):
        perps_note = " (yesterday's value: today's read failed)"
    elif not first and prior_perps is None:
        perps_note = " (first counted today, so not in the day change)"
    else:
        pos = (pf.get("perps") or {}).get("positions") or []
        perps_note = ("" if not pos else " (" + ", ".join(
            f"{p['ticker']} {p['position']:+g}, unrealized {p['unrealized']:+,.2f}"
            for p in pos[:3]) + (f", +{len(pos) - 3} more" if len(pos) > 3 else "") + ")")
    # Total profit, all time, under the account value (Jack 2026-10-04: "at
    # the top also show total profit, excluding deposits/withdrawals"). A
    # failed transfer read says so rather than dropping the line.
    profit = pf.get("total_profit")
    if profit is None:
        profit_txt = ("Total profit n/a today: Kalshi's deposit / withdrawal "
                      "history did not load")
        profit_basis = ""
    else:
        profit_txt = (f"Total profit {_signed_usd(profit)}"
                      + ("" if unpaid_total is None else
                         f"  (est. {_signed_usd(profit + unpaid_total)} after "
                         f"rewards are paid out)"))
        withdrawn = _f(pf.get("withdrawn"))
        profit_basis = (f"account value - ${_f(pf.get('deposited')):,.2f} deposited"
                        + (f" + ${withdrawn:,.2f} withdrawn" if withdrawn else "")
                        + ", all time")
    unpaid_note = ("" if unpaid_total is None else
                   f"Rewards earned, not yet paid (est.): ${unpaid_total:,.2f} = the "
                   f"IMM's modelled accrual in {unpaid['market_periods']} program "
                   f"periods still running or ended since midnight ET yesterday "
                   f"(Kalshi pays 0-3 days after a period ends), $1 floor per "
                   f"market per period, model ${unpaid['raw']:,.2f} x each family's "
                   f"paid/modelled ratio.")

    # Biggest movers, settled AND unrealized: every event row, each replayed
    # from its own fills and settlements since the prior morning
    # (replay_day). The day change splits exactly into this table's trading,
    # the cash that came in with no trade or settlement behind it (reward
    # credits; deposits apart when the transfer reads work), and Kalshi's
    # valuation of the open positions against the mids these rows use.
    movers, mv_tot, (mv_hidden_n, mv_hidden_net) = family_movers(
        pf["rows"], **({"top_n": FOLD_MOVERS} if "movers" in fold else {}))
    px_why = ("Kalshi's value of the positions vs ours, both at last trades: "
              "a market that never traded sits at its mid" if at == "last trade" else
              "a gap between two valuations, no bot's")
    day_parts = [(k, v) for k, v in parts or []
                 if k not in ("deposits/withdrawals", "subaccount transfers")]
    day_tail = (("" if d_perps is None else f"  +  perpetuals {d_perps:+,.2f}")
                + ("" if subs_pnl is None else f"  +  {subs_label} {subs_pnl:+,.2f}"))
    day_tail_html = (("" if d_perps is None else
                      f' &nbsp;+&nbsp; perpetuals {_pnl_span(d_perps)}')
                     + ("" if subs_pnl is None else
                        f' &nbsp;+&nbsp; {subs_label} {_pnl_span(subs_pnl)}'))
    excl = (([f"deposits/withdrawals {transfers:+,.2f}"] if transfers else [])
            + ([f"subaccount transfers {moves:+,.2f}"] if moves else []))
    excl_txt = f"  (excludes {', '.join(excl)})" if excl else ""

    # Jack 2026-10-04: "shorten like this: portfolio 2026-10-04: profit
    # +$18.2k (day +$1.6k, trading -$0.7K)", then "yes add rewards to the
    # subject": the split's reward credits, "portfolio 2026-10-05: profit
    # +$18.1k (day +$1.1k: trading -$0.8k, rewards +$2.4k)". Kalshi's
    # pricing vs mid and the perps are the rest of the day. With the
    # transfers unread, the day and the credits may hold a deposit.
    if first:
        tail = "first baseline"
    else:
        tail = (f"day {_signed_k(d_day)}"
                + ("" if transfers is not None else " incl. any deposits")
                + f": trading {_signed_k(trading)}")
        if rewards is not None:
            tail += (", rewards" + ("" if transfers is not None else " & deposits")
                     + ("" if moves is not None else " & subaccount moves")
                     + ("" if collat_d is not None else " & collateral")
                     + f" {_signed_k(rewards)}")
    subject = (f"portfolio {today}: profit "
               + ("n/a" if profit is None else _signed_k(profit)) + f" ({tail})")
    if imm and imm.get("subject_flag"):
        subject += imm["subject_flag"]

    # ---- plain text ---------------------------------------------------------
    a_ = ""                                   # whose figures these are, once there are two
    if acct_b:
        import imm_two_accounts as two
        a_ = f"Account {two.letters()[0]}: "
    if acct_b:
        try:
            b_part = b_text(pf, split, acct_b), b_html(pf, split, acct_b)
        except Exception as e:                    # B never holds account A's email
            log(f"! account B's part not written: {e!r}")
            acct_b = {"error": f"{type(e).__name__}: {e}"}
            b_part = b_text(pf, split, acct_b), b_html(pf, split, acct_b)
    lines = [f"Kalshi portfolio — {today} (7am ET)", ""]
    if acct_b:
        lines += b_part[0] + [""]
    lines.append(f"{a_ or 'Account '}value ${acct:,.2f}{after_txt}"
                 + ("" if app_value is None else
                    f"  ·  Kalshi app ${app_value:,.2f} (without the subaccounts)"))
    lines.append(f"  =  cash ${pf['cash']:,.2f}  +  open positions "
                 f"${pf['kalshi_positions_value']:,.2f}"
                 + ("" if perps_eq is None else
                    f"  +  perpetuals ${perps_eq:,.2f}{perps_note}")
                 + ("" if subs_eq is None else
                    f"  +  {subs_label} ${subs_eq:,.2f}{subs_note}"))
    lines.append(a_ + profit_txt)
    if profit_basis:
        lines.append(f"  =  {profit_basis}")
    if unpaid_note:
        lines.append(unpaid_note)
    if first:
        lines.append("First run: baseline saved; day-over-day starts tomorrow.")
    else:
        lines.append(f"vs yesterday: {d_day:+,.2f}  =  "
                     + "  +  ".join(f"{k} {v:+,.2f}" for k, v in day_parts)
                     + day_tail + excl_txt)
    # the account value shard by shard (Jack 2026-11-06)
    ladder = ladder_text(pf)
    if ladder:
        lines.append("")
        lines += ladder
    if by_bot:
        lines.append("")
        lines.append(f"The day by bot (7am yesterday -> 7am today, at {at}):")
        for b, tot, ps in by_bot:
            lines.append(f"  {b:8s} {tot:>+11,.2f}  =  "
                         + "  +  ".join(f"{k} {v:+,.2f}" for k, v in ps)
                         + (f"  ({LATE_PAYOUT_NOTE})" if b == "IMM" and late else ""))
        if pricing is not None:
            lines.append(f"  {'Kalshi':8s} {pricing:>+11,.2f}  =  {px_lbl} ({px_why})")
        lines.append(f"  {'= day':8s} {d_day:>+11,.2f}")
    elif late:
        lines.append(f"({LATE_PAYOUT_NOTE})")
    lines.append("")
    lines += advice_text(advice)
    # the risk-controls block under the account summary, as in the html
    # (Jack 2026-10-03: "move the risk controls section right under the
    # chart at the top")
    if imm and imm.get("risk_text"):
        lines.append("")
        lines.append(imm["risk_text"])
    # the live A/B tests right after the risk controls (Jack 2026-11-05:
    # "add section on live A/B and results right after the risk controls")
    if imm and imm.get("ab_text"):
        lines.append("")
        lines.append(imm["ab_text"])
    # what settles, ends and comes due (Jack 2026-12-28)
    if next7:
        lines += ["", "The next 7 days:"] + imm_next7.text(next7) + [next7_source(next7)]
    # Kalshi's credits beside the model (Jack 2026-12-28)
    if paid is not None:
        lines += ["", "Rewards paid against modelled:"] + imm_rewards_paid.text(paid, today)
    lines.append("")
    lines.append(f"Biggest movers since yesterday, by family / event, grouped "
                 f"as on the IMM dashboard (settled + unrealized at {at}; top {len(movers)} of "
                 f"{mv_tot['n_families']} families):")
    lines.append(f"{'FAMILY / EVENT':56s} {'DAY P&L':>9s} {'REALIZED':>9s} "
                 f"{'UNREALIZED':>10s} {'OPEN NOW':>9s}")
    for name, g in movers:
        n = len(g["rows"])
        lines.append(f"{(name + f' ({n} event' + ('s' if n != 1 else '') + ')')[:56]:56s} "
                     f"{g['day']:>+9.2f} {g['realized']:>+9.2f} "
                     f"{g['unreal']:>+10.2f} {g['value_now']:>9.2f}")
        for r in g["top"]:
            sub, tag = mover_group(r), _mover_tag(r)
            lbl = "  " + r["event"] + (f"  {sub}" if sub else "")
            lines.append(f"{lbl[:56]:56s} {r['day']:>+9.2f} {r['realized']:>+9.2f} "
                         f"{r['value_d']:>+10.2f} {r['value_now']:>9.2f}"
                         + (f"  {tag}" if tag else ""))
        more = n - len(g["top"])
        if more > 0:
            lines.append(f"  +{more} more event{'s' if more != 1 else ''}")
    if mv_hidden_n:
        lines.append(f"{'+' + str(mv_hidden_n) + ' more families':56s} "
                     f"{mv_hidden_net:>+9.2f}")
    lines.append(f"{'ALL FAMILIES':56s} {mv_tot['day']:>+9.2f} {mv_tot['realized']:>+9.2f} "
                 f"{mv_tot['unreal']:>+10.2f} {mv_tot['value_now']:>9.2f}"
                 f"  ({mv_tot['n_events']} events)")
    if not movers:
        lines.append("(nothing moved since the prior morning)")
    # the account-value bridge and the refund note under the table are gone
    # (Jack 2026-10-25: "Cut out"): the "vs yesterday" line carries the split
    if imm is not None:
        lines.append("")
        lines.append(imm.get("text") or
                     f"INCENTIVE MM: section unavailable ({imm.get('error', '?')})")
    # What to do's scorecard of every line, last: the long reference table
    # (Jack 2026-10-25: "How about mlb, red rocks, etc?")
    if advice and advice.get("lines"):
        lines.append("")
        lines += advice_lines_text(advice)
    text = "\n".join(lines)

    # ---- html ---------------------------------------------------------------
    h = ['<div style="font-family:Segoe UI,Arial,sans-serif;font-size:14px;'
         f'color:{C_INK};max-width:820px">']
    h.append(f'<div style="font-size:17px;font-weight:600">Kalshi portfolio'
             f' <span style="color:#888;font-weight:400">— {today} (7am ET)</span></div>')
    h.append(fold_note(fold, over))
    if acct_b:
        h.append(b_part[1])
    h.append(f'<div style="font-size:22px;font-weight:700;margin:8px 0 2px">'
             f'{a_ or "Account "}value ${acct:,.2f}'
             + ("" if unpaid_total is None else
                f' <span style="font-size:15px;font-weight:600;color:{C_INK2}">'
                f'(est. ${acct + unpaid_total:,.2f} after rewards are paid out)</span>')
             + ("" if app_value is None else
                f' <span style="font-size:15px;font-weight:600;color:{C_INK2}">'
                f'&nbsp;&middot;&nbsp; Kalshi app ${app_value:,.2f} '
                f'(without the subaccounts)</span>')
             + '</div>')
    if profit is None:
        h.append(f'<div style="font-size:15px;color:{C_INK2};margin:0 0 4px">'
                 f'{_esc(profit_txt)}</div>')
    else:
        p_col = C_POS if profit > 0.005 else (C_NEG if profit < -0.005 else C_INK)
        h.append(f'<div style="font-size:22px;font-weight:700;margin:0 0 4px">'
                 f'{a_}{"total" if acct_b else "Total"} profit '
                 f'<span style="color:{p_col}">{_signed_usd(profit)}</span>'
                 + ("" if unpaid_total is None else
                    f' <span style="font-size:15px;font-weight:600;color:{C_INK2}">'
                    f'(est. {_signed_usd(profit + unpaid_total)} after rewards are '
                    f'paid out)</span>')
                 + '</div>')
    h.append(f'<div style="color:{C_INK2};margin-bottom:6px">'
             f'cash <b>${pf["cash"]:,.2f}</b> &nbsp;&middot;&nbsp; '
             f'open positions <b>${pf["kalshi_positions_value"]:,.2f}</b>'
             + ("" if perps_eq is None else
                f' &nbsp;&middot;&nbsp; perpetuals <b>${perps_eq:,.2f}</b>'
                f'<span style="color:{C_MUTED}">{perps_note}</span>')
             + ("" if subs_eq is None else
                f' &nbsp;&middot;&nbsp; {subs_label} <b>${subs_eq:,.2f}</b>'
                f'<span style="color:{C_MUTED}">{subs_note}</span>')
             + ("" if unpaid_total is None else
                f' &nbsp;&middot;&nbsp; rewards earned, not yet paid '
                f'<b>&asymp; ${unpaid_total:,.2f}</b>')
             + ("" if not profit_basis else
                f'<br>total profit = {_esc(profit_basis).replace(" - ", " &minus; ")}')
             + ("" if first else
                f'<br>day change {_pnl_span(d_day)} = '
                + ' &nbsp;+&nbsp; '.join(f'{k.replace("&", "&amp;")} {_pnl_span(v)}'
                                         for k, v in day_parts)
                + day_tail_html
                + ("" if not excl else
                   f' <span style="color:{C_MUTED}">{excl_txt.strip()}</span>'))
             + '</div>')
    # the account value shard by shard, under the headline (Jack 2026-11-06:
    # "make sure to include how much $ is in each shard and how it ladders
    # to the total account value")
    h.append(ladder_html(pf))
    if by_bot:
        h.append(f'<div style="font-size:15px;font-weight:600;margin:10px 0 4px">'
                 f'The day by bot <span style="color:{C_MUTED};font-weight:400;'
                 f'font-size:13px">7am yesterday &rarr; 7am today, at {at}</span></div>')
        h.append('<table style="border-collapse:collapse;font-size:13px;margin-bottom:6px">')
        for b, tot, ps in by_bot:
            made = ' &nbsp;+&nbsp; '.join(f'{_esc(k)} {_pnl_span(v)}' for k, v in ps)
            if b == "IMM" and late:
                made += f' <span style="color:{C_MUTED}">({_esc(LATE_PAYOUT_NOTE)})</span>'
            h.append(f'<tr><td style="{TDL}font-weight:700">{b}</td>'
                     f'<td style="{TD}font-weight:700">{_pnl_span(tot)}</td>'
                     f'<td style="{TDL}color:{C_INK2};font-size:12px">{made}</td></tr>')
        if pricing is not None:
            h.append(f'<tr style="color:{C_MUTED}"><td style="{TDL}">Kalshi</td>'
                     f'<td style="{TD}">{_pnl_span(pricing)}</td>'
                     f'<td style="{TDL}font-size:12px">{_esc(px_lbl)} '
                     f'({_esc(px_why)})</td></tr>')
        h.append(f'<tr style="background:#f0f0f0;font-weight:700"><td style="{TDL}">Day</td>'
                 f'<td style="{TD}">{_pnl_span(d_day)}</td><td style="{TDL}"></td></tr>')
        h.append('</table>')
    elif late:
        h.append(f'<div style="color:{C_MUTED};font-size:12px;margin-bottom:6px">'
                 f'({_esc(LATE_PAYOUT_NOTE)})</div>')
    if unpaid_note:
        h.append(f'<div style="color:{C_MUTED};font-size:12px;margin-bottom:6px">'
                 f'{unpaid_note}</div>')
    if first:
        h.append(f'<div style="color:{C_INK2};margin-bottom:6px">First run — '
                 f'baseline saved; day-over-day starts tomorrow.</div>')
    h.append(advice_html(advice, "in the attached full digest." if "all_lines" in fold else
                         "each family's totals at the end of this email, the lines in the "
                         "attached full digest." if "lines" in fold else LINES_WHERE))
    if chart_ok:
        h.append('<div style="margin:10px 0"><img src="cid:balancechart" '
                 'alt="Daily profit, realized and estimated after rewards" width="760" '
                 'style="width:100%;max-width:760px;height:auto"></div>')

    # the risk-controls block right under the chart (Jack 2026-10-03: "move
    # the risk controls section right under the chart at the top"); the IMM
    # section builds it and hands it over on its own
    if imm and imm.get("risk_html"):
        h.append(imm["risk_html"])
    # the live A/B tests right after the risk controls (Jack 2026-11-05)
    if imm and imm.get("ab_html"):
        h.append(imm["ab_html"])
    # what settles, ends and comes due (Jack 2026-12-28)
    if next7:
        h.append(f'<div style="font-size:15px;font-weight:600;margin:16px 0 4px">The next 7 days</div>'
                 f'<div style="max-width:760px">{imm_next7.html(next7, brief="next7" in fold)}'
                 f'<div style="color:{C_MUTED};font-size:12px;margin-top:6px">'
                 f'{_esc(next7_source(next7))}</div></div>')
    # Kalshi's credits beside the model (Jack 2026-12-28)
    if paid is not None:
        h.append(f'<div style="font-size:15px;font-weight:600;margin:16px 0 4px">Rewards paid against modelled</div>'
                 f'<div style="max-width:760px">'
                 f'{imm_rewards_paid.html(paid, today, brief="paid" in fold, muted=C_MUTED)}</div>')

    h.append(f'<div style="font-size:15px;font-weight:600;margin:16px 0 4px">'
             f'Biggest movers since yesterday, by family / event'
             f' <span style="color:{C_MUTED};font-weight:400;font-size:13px">'
             f'grouped as on the IMM dashboard &middot; settled + unrealized at {at} '
             f'&middot; top {len(movers)} of {mv_tot["n_families"]} families</span></div>')
    if movers:
        # attributes over repeated inline styles: a third of the bytes
        grey = f'style="color:{C_MUTED};font-size:11px"'
        h.append('<table border="1" bordercolor="#dddddd" cellpadding="4" cellspacing="0" '
                 'style="border-collapse:collapse;font-size:13px">'
                 '<tr bgcolor="#f0f0f0" align="right" style="font-weight:600">'
                 '<td align="left">Family / event</td><td>Day P&amp;L $</td><td>Realized $</td>'
                 '<td>Unrealized $</td><td>Open now $</td><td align="left">Why</td></tr>')
        for name, g in movers:
            n = len(g["rows"])
            h.append(f'<tr bgcolor="#f6f6f4" align="right">'
                     f'<td align="left"><b>{_esc(name)}</b> '
                     f'<span {grey}>{n} event{"s" if n != 1 else ""}</span></td>'
                     f'<td><b>{_pnl_span(g["day"])}</b></td><td>{_pnl_span(g["realized"])}</td>'
                     f'<td>{_pnl_span(g["unreal"])}</td><td>{g["value_now"]:,.2f}</td>'
                     f'<td></td></tr>')
            if "events" in fold:
                continue
            for r in g["top"]:
                sub = mover_group(r)
                h.append(f'<tr align="right"><td align="left" style="padding-left:16px">'
                         f'<code>{_esc(r["event"])}</code>'
                         + (f' <span {grey}>{_esc(sub)}</span>' if sub else "")
                         + f'</td><td>{_pnl_span(r["day"])}</td>'
                         f'<td>{_pnl_span(r["realized"])}</td><td>{_pnl_span(r["value_d"])}</td>'
                         f'<td>{r["value_now"]:,.2f}</td>'
                         f'<td align="left" {grey}>{_esc(_mover_tag(r))}</td></tr>')
            more = n - len(g["top"])
            if more > 0:
                h.append(f'<tr><td colspan="6" style="padding-left:16px"><span {grey}>+{more} more '
                         f'event{"s" if more != 1 else ""}</span></td></tr>')
        if mv_hidden_n:
            h.append(f'<tr align="right" style="color:{C_MUTED}">'
                     f'<td align="left">+{mv_hidden_n} more families</td>'
                     f'<td>{_pnl_span(mv_hidden_net)}</td><td colspan="4"></td></tr>')
        h.append(f'<tr bgcolor="#f0f0f0" align="right" style="font-weight:700">'
                 f'<td align="left">ALL FAMILIES</td><td>{_pnl_span(mv_tot["day"])}</td>'
                 f'<td>{_pnl_span(mv_tot["realized"])}</td><td>{_pnl_span(mv_tot["unreal"])}</td>'
                 f'<td>{mv_tot["value_now"]:,.2f}</td>'
                 f'<td align="left" style="font-weight:400;color:{C_INK2}">'
                 f'{mv_tot["n_events"]} events</td></tr></table>')
    else:
        h.append(f'<div style="color:{C_INK2}">Nothing moved since the prior '
                 f'morning.</div>')

    if imm is not None:
        if imm.get("html"):
            h.append(cut_older_days(imm["html"]) if "days" in fold else imm["html"])
        else:
            why = str(imm.get("error", "?")).replace("&", "&amp;").replace("<", "&lt;")
            h.append(f'<div style="border-top:2px solid #ddd;margin-top:22px;'
                     f'padding-top:12px;color:{C_NEG};font-weight:600">'
                     f'Incentive MM section unavailable: {why}</div>')
    if "all_lines" not in fold:
        h.append(advice_lines_html(advice, families_only="lines" in fold))
    h.append('</div>')
    return subject, text, "".join(h)


def send_email(subject: str, text: str, html: str, chart_png, attach=()) -> bool:
    """Send to RECIPIENTS; `attach`: (name, html) files."""
    frm = os.environ.get("ALERT_EMAIL_FROM", "")
    pw = os.environ.get("ALERT_EMAIL_PASSWORD", "")
    if not frm or not pw:
        log("cannot send: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD not configured")
        return False
    root = MIMEMultipart("related")
    root["Subject"] = subject
    root["From"] = frm
    root["To"] = ", ".join(RECIPIENTS)
    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(text))
    alt.attach(MIMEText(html, "html"))
    root.attach(alt)
    if chart_png and os.path.exists(chart_png):
        with open(chart_png, "rb") as f:
            img = MIMEImage(f.read(), _subtype="png")
        img.add_header("Content-ID", "<balancechart>")
        img.add_header("Content-Disposition", "inline",
                       filename=os.path.basename(chart_png))
        root.attach(img)
    if attach:
        page = root
        root = MIMEMultipart("mixed")
        for k in ("Subject", "From", "To"):
            root[k] = page[k]
            del page[k]
        root.attach(page)
        for name, content in attach:
            part = MIMEText(content, "html", "utf-8")
            part.add_header("Content-Disposition", "attachment", filename=name)
            root.attach(part)
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as server:
            server.login(frm, pw)
            server.sendmail(frm, RECIPIENTS, root.as_string())
        log(f"sent to {', '.join(RECIPIENTS)}")
        return True
    except Exception as e:
        log(f"! send failed: {e}")
        return False


# The IMM bot's section (Jack 2026-10-02: "cut it as a standalone email and
# add it into the Kalshi portfolio ... email"). send_imm_digest.py builds it
# in a child process: importing it mirrors the IMM launcher's env into
# os.environ, which must not leak into this one. Kill: PF_IMM_SECTION=0.
IMM_SECTION_ENABLED = os.environ.get("PF_IMM_SECTION", "1") != "0"
IMM_SECTION_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "send_imm_digest.py")
IMM_SECTION_TIMEOUT_S = int(os.environ.get("PF_IMM_SECTION_TIMEOUT", "900"))
IMM_SECTION_LOG = os.path.join(LOG_DIR, "imm-section.log")


def imm_section(today_str: str, script: str = IMM_SECTION_SCRIPT,
                timeout: int = IMM_SECTION_TIMEOUT_S) -> dict:
    """{"text", "html", "risk_text", "risk_html", "ab_text", "ab_html",
    "subject_flag"} from `send_imm_digest.py
    --section-out`, or {"error": why}: the portfolio email goes out either
    way, saying the section is missing. The child's output goes to
    imm-section.log (UTF-8; the task log's console encoding is not)."""
    out = os.path.join(LOG_DIR, f"imm_section_{today_str}.json")
    t0 = time.time()
    try:
        if os.path.exists(out):
            os.remove(out)
        with open(IMM_SECTION_LOG, "ab") as lf:
            rc = subprocess.run(
                [sys.executable, script, "--section-out", out],
                stdout=lf, stderr=subprocess.STDOUT, timeout=timeout,
                cwd=os.path.dirname(os.path.abspath(script)),
                env=dict(os.environ, PYTHONIOENCODING="utf-8")).returncode
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {timeout}s"}
    except OSError as e:
        return {"error": f"could not run it: {e}"}
    if rc != 0:
        return {"error": f"exit {rc}, see {IMM_SECTION_LOG}"}
    try:
        with open(out, encoding="utf-8") as f:
            sec = json.load(f)
    except (OSError, ValueError) as e:
        return {"error": f"unreadable output: {e}"}
    if not sec.get("text") or not sec.get("html"):
        return {"error": "empty section"}
    log(f"IMM section built in {time.time() - t0:.0f}s")
    return sec


# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test", action="store_true",
                    help="send now; no sent-marker, no snapshot/history writes")
    ap.add_argument("--dry-run", action="store_true",
                    help="build + write the HTML/PNG to run-logs, send nothing, "
                         "write no snapshot")
    ap.add_argument("--no-imm", action="store_true",
                    help="leave out the IMM bot's section (as PF_IMM_SECTION=0)")
    args = ap.parse_args(argv)

    os.makedirs(LOG_DIR, exist_ok=True)
    now_utc = datetime.now(timezone.utc)
    today_str = str(now_utc.astimezone(ET).date())
    marker = os.path.join(LOG_DIR, f"digest_sent_{today_str}.marker")

    if not (args.test or args.dry_run) and os.path.exists(marker):
        log(f"portfolio digest already sent for {today_str}; exiting")
        return 0

    # Build (with the Modern-Standby retry loop: the 6am CT trigger can fire
    # while the laptop is asleep with the radio off).
    pf = None
    attempts = 1 if (args.test or args.dry_run) else 8
    for attempt in range(1, attempts + 1):
        try:
            ids = slot_key_ids()
            pf = build_kept(now_utc, ids, "a", load_prior_snapshot)
            break
        except Exception as e:
            log(f"build attempt {attempt}/{attempts} failed: {e!r}")
            if attempt == attempts:
                log("giving up for today")
                return 1
            time.sleep(300)

    # Persist state at build time (real runs only): a failed send must still
    # baseline tomorrow's diff.
    history = [] if pf["kept_wrong"] else load_history()
    history_preview = upsert_history(history, today_str, pf["cash"],
                                     pf["positions_value"], pf["equity"],
                                     pf["kalshi_positions_value"],
                                     pf.get("perps_equity"),
                                     (pf.get("unpaid") or {}).get("total"),
                                     pf.get("subs_equity"),
                                     pf.get("deposited"), pf.get("withdrawn"),
                                     pf.get("collateral_returned"))
    if not (args.test or args.dry_run or pf["kept_wrong"]):
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(snapshot_path(today_str), "w", encoding="utf-8") as f:
            json.dump(pf["snapshot"], f, indent=1)
        write_history(history_preview)
        log(f"snapshot + history written for {today_str}")

    # account B, once A's morning is safe: it can neither hold nor change it
    b = account_b(now_utc, today_str, ids)
    if b and not b.get("error") and not (args.test or args.dry_run or b["pf"].get("kept_wrong")):
        try:
            save_b(b, today_str)
            log(f"account B: snapshot + history written for {today_str}")
        except Exception as e:                    # never holds the email
            log(f"! account B: morning not kept, its day starts a day later: {e!r}")

    chart_png = os.path.join(LOG_DIR, f"chart_{today_str}.png")
    chart_ok = render_chart(history_preview, pf.get("transfers"), chart_png,
                            today_str, pf.get("total_profit"))

    imm = None
    if IMM_SECTION_ENABLED and not args.no_imm:
        imm = imm_section(today_str)
        if imm.get("error"):
            log(f"! IMM section unavailable: {imm['error']}")

    # the IMM dashboard, read once: the What-to-do block and the IMM's book
    # for the day by bot
    dash, dash_err = None, None
    if ADVICE_ENABLED or BY_BOT_ENABLED:
        try:
            dash = load_imm_dashboard()
        except Exception as e:                    # never holds the email
            dash_err = e
            log(f"! IMM dashboard unavailable: {e!r}")
    advice = None
    if ADVICE_ENABLED:
        try:
            if dash_err is not None:
                raise dash_err
            # each series' size: the day it last went up (real runs keep it)
            sizes = size_history(dash.get("sizes") or {}, load_size_history(), today_str)
            if dash.get("sizes") and not (args.test or args.dry_run):
                try:
                    write_size_history(sizes)
                except OSError as e:              # tomorrow reads today's sizes again
                    log(f"! series sizes not saved: {e!r}")
            size_ev, dd_calls = None, None
            if DD_GATE_ENABLED:
                size_ev = load_size_evidence(today_str, now_utc)
                if size_ev.get("error"):
                    log(f"! no size calls: {size_ev['error']}")
                try:
                    dd_calls = load_dd_calls()
                except (OSError, ValueError, KeyError, TypeError) as e:
                    log(f"! past size calls not read: {e!r}")
            advice = imm_advice(dash, today_str, sizes=sizes, size_ev=size_ev, dd_calls=dd_calls)
            if advice.get("dd_calls") is not None and not (args.test or args.dry_run):
                try:
                    write_dd_calls(advice["dd_calls"])
                except OSError as e:              # tomorrow scores them again
                    log(f"! past size calls not saved: {e!r}")
        except Exception as e:                    # never holds the email
            advice = {"error": f"{type(e).__name__}: {e}"}
            log(f"! what-to-do block unavailable: {e!r}")
    imm_events = None
    if BY_BOT_ENABLED and dash is not None:
        try:
            imm_events = imm_book_events(dash, today_str, pf.get("ev_map") if pf else None)
        except Exception as e:                    # never holds the email
            log(f"! day by bot unavailable: {e!r}")

    next7 = None
    if NEXT7_ENABLED:
        try:
            next7 = next7_block(pf, today_str)
        except Exception as e:                    # never holds the email
            log(f"! next 7 days unavailable: {e!r}")

    subject, text, html, full = fit_email(pf, history_preview, chart_ok, imm, advice=advice,
                                          imm_events=imm_events, next7=next7,
                                          paid=rewards_paid() if PAID_ENABLED else None,
                                          acct_b=b)
    if not (args.test or args.dry_run):
        try:        # the IMM dashboard's account card shows each morning's day
            record_day_by_bot(today_str, account_summary(pf, day_split(pf, imm_events)))
        except Exception as e:                    # never holds the email
            log(f"! day by bot not kept for the dashboard: {e!r}")
    if args.test:
        subject = "[TEST] " + subject
    html_path = os.path.join(LOG_DIR, f"digest_{today_str}.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    log(f"digest built: {len(pf['rows'])} event rows; html -> {html_path}")
    attach = []
    if full:
        try:
            attach = [full_attachment(today_str, full, chart_png if chart_ok else None)]
            with open(os.path.join(LOG_DIR, f"digest_full_{today_str}.html"), "w",
                      encoding="utf-8") as f:
                f.write(attach[0][1])
        except OSError as e:                      # never holds the email
            log(f"! full digest file: {e!r}")
            if not attach:                        # nothing to point at: the whole page then
                html = full

    if args.dry_run:
        log("dry run: not sending")
        print(text)
        return 0

    ok = False
    for attempt in range(1, attempts + 1):
        ok = send_email(subject, text, html, chart_png if chart_ok else None, attach)
        if ok:
            break
        if attempt < attempts:
            log(f"send attempt {attempt}/{attempts} failed; retrying in 5min")
            time.sleep(300)
    if ok and not args.test:
        with open(marker, "w") as f:
            f.write(now_utc.isoformat())
        cutoff = now_utc.astimezone(ET).date() - timedelta(days=7)
        for old in glob.glob(os.path.join(LOG_DIR, "digest_sent_*.marker")):
            m = re.search(r"(\d{4}-\d{2}-\d{2})\.marker$", old)
            try:
                if m and datetime.strptime(m.group(1), "%Y-%m-%d").date() < cutoff:
                    os.remove(old)
            except (ValueError, OSError):
                pass
        for old in glob.glob(os.path.join(LOG_DIR, "chart_*.png")) + \
                glob.glob(os.path.join(LOG_DIR, "digest_*.html")) + \
                glob.glob(os.path.join(LOG_DIR, "imm_section_*.json")):
            m = re.search(r"(\d{4}-\d{2}-\d{2})\.(?:png|html|json)$", old)
            try:
                if m and (datetime.strptime(m.group(1), "%Y-%m-%d").date()
                          < cutoff - timedelta(days=7)):
                    os.remove(old)
            except (ValueError, OSError):
                pass
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
