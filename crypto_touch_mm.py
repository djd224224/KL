#!/usr/bin/env python3
"""
crypto_touch_mm.py — Market maker for Kalshi crypto monthly ONE-TOUCH events:
  "How high will {ASSET} get in {month}?"  (KX{A}MAXMON, strike_type=greater)
  "How low  will {ASSET} get in {month}?"  (KX{A}MINMON, strike_type=less)

Each strike is a one-touch binary: it resolves YES if the CF Benchmarks
trimmed-mean minute price ever crosses the strike (above for MAX, below for
MIN) between issuance and 11:59 PM ET on the last day of the month; touched
strikes settle early.

Model: driftless-GBM barrier-touch probability (reflection principle) with
historical vol from Kraken daily closes (EWMA 0.94 blended 60/40 with a 90-day
stdev; the in-progress day's candle is excluded from returns). Fair YES price
per strike = P(touch before month end).

Quoting per active strike (post-only, YES-book cents):
  bids at fair-5, fair-7, fair-9; asks at fair+5, fair+7, fair+9
  up to 5 contracts per level (HARD per-level cap: never more than
  CONTRACTS_PER_LEVEL resting at one price on a market), shaved to fit the
  per-market net-per-direction cap (80) and the per-event aggregate cap
  (500) counting the whole ladder as if it fills; GTC with a short TTL so
  quotes die if the bot does.
  JOIN, DON'T LEAD: a quote may at most match the best EXTERNAL level (book
  net of our own orders) and a side with no external quotes gets nothing —
  we are never alone at the top of the book. The per-market cap is NET per
  direction: position plus a fully-filled ladder never exceeds it either way.

The event ticker is derived from the current month in ET and rolls over
automatically (…-26JUL31 -> …-26AUG31 -> …-26SEP30). New markets are one
config entry in MARKETS.

Fail-safe posture: any two consecutive cycle errors (price feed, positions
read, Kalshi errors) cancel every resting order; the loop also cancels on any
exit path (finally + SIGINT/SIGTERM/SIGBREAK + atexit). A market is skipped
when the month-to-date extreme suggests its strike already touched, or when
the live book (best bid >= 85c) disagrees with our fair by 20c+ (someone knows
about a touch we can't see).

Momentum stand-down (v2.7, rule 5): while the 10-day move toward the strikes is
past 1 sigma (down for MIN, up for MAX), the bot sells no touches; bids stay up.

SAFETY: DRY RUN by default — reads are live, order writes are simulated and
logged. Pass --live to actually place orders.
--cancel-all always operates on the REAL book (with or without --live) and
sweeps both the current and previous month's events.

Before first live run, verify with a single small order that Kalshi accepts
our client_order_id format ('cmm-<run>-<hex>'); the orphan sweep keys on it.

Usage:
    python crypto_touch_mm.py                        # SOL-MAX, dry run, loop
    python crypto_touch_mm.py --market SOL-MIN --once
    python crypto_touch_mm.py --market ETH-MAX --live
    python crypto_touch_mm.py --market SOL-MAX --cancel-all
"""

import argparse
import atexit
import base64
import calendar
import json
import math
import os
import signal
import subprocess
import smtplib
import statistics
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Dict, List, Optional, Sequence, Set, Tuple

import pytz
import requests
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization

from KalshiClientsBaseV2ApiKey_FIXED import ExchangeClient, HttpError
import crypto_risk  # the fleet-wide risk gate (Jack 2026-11-30)

MODEL_VERSION = "crypto_touch_mm_v2.7"   # v2.7 = rule 5, the momentum stand-down (2026-12-05)
RUN_ID = uuid.uuid4().hex[:8]
CLIENT_ORDER_PREFIX = "cmm"  # all client_order_ids look like cmm-<run>-<uuid>

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------

# external-api host since 2026-09-01: the legacy api.elections host's order
# route only knows exchange shard 0, and new crypto markets are created on
# shard 2 (Kalshi exchange sharding, 2026-08-24) — every create 404'd there.
KALSHI_API_BASE = os.environ.get(
    "KALSHI_API_BASE", "https://external-api.kalshi.com/trade-api/v2")
KEY_ID = os.environ.get("KALSHI_API_KEY_ID", "c3204983-77fc-491b-99f7-136600698178")

ET = pytz.timezone("US/Eastern")


@dataclass(frozen=True)
class MarketConfig:
    key: str              # CLI name, e.g. "SOL-MAX"
    asset: str            # ticker fragment used in the Kalshi event name
    series: str           # Kalshi series ticker
    direction: str        # 'max' (touch above) or 'min' (touch below)
    kraken_pair: str      # Kraken public API pair name
    coinbase_product: str # Coinbase spot product id (fallback price source)


def _mk(asset: str, direction: str, kraken_pair: str, coinbase: str) -> MarketConfig:
    series = f"KX{asset}{'MAX' if direction == 'max' else 'MIN'}MON"
    return MarketConfig(f"{asset}-{direction.upper()}", asset, series, direction,
                        kraken_pair, coinbase)


_PAIRS = {  # asset -> (kraken pair, coinbase product); all verified live 2026-07-03
    "SOL": ("SOLUSD", "SOL-USD"),
    "ETH": ("ETHUSD", "ETH-USD"),
    "BTC": ("XBTUSD", "BTC-USD"),
    "XRP": ("XRPUSD", "XRP-USD"),
    "ZEC": ("ZECUSD", "ZEC-USD"),
    "HYPE": ("HYPEUSD", "HYPE-USD"),
    "DOGE": ("DOGEUSD", "DOGE-USD"),
    "BNB": ("BNBUSD", "BNB-USD"),
}

MARKETS: Dict[str, MarketConfig] = {m.key: m for m in [
    _mk(asset, direction, kraken, coinbase)
    for asset, (kraken, coinbase) in _PAIRS.items()
    for direction in ("max", "min")
]}

# Quoting parameters (user spec: post-only, 5c off fair, 2c apart)
QUOTE_OFFSET_CENTS = int(os.environ.get("CMM_QUOTE_OFFSET_CENTS", 5))
LEVEL_SPACING_CENTS = int(os.environ.get("CMM_LEVEL_SPACING_CENTS", 2))
NUM_LEVELS = int(os.environ.get("CMM_NUM_LEVELS", 3))
# 3x8 since 2026-11-01 (Jack "1.5x now"): 7.5 is not a whole contract, so the
# ladder rounds up to 8 (1.6x resting) while every cap and threshold below is
# exactly 1.5x. Was 3x5 from 2026-08-22.
CONTRACTS_PER_LEVEL = int(os.environ.get("CMM_CONTRACTS_PER_LEVEL", 8))
# HARD PRICE ENVELOPE (Jack 2026-09-13: "Don't quote Crypto above 90c"). No
# resting order may BUY a side above BID_MAX_CENTS: a YES bid above 90c, or
# a YES ask below ASK_MIN_CENTS (10c), which Kalshi books as a NO purchase
# above 90c. Measured Jul 8 - Sep 13 across the fleets: 4,449 contracts
# bought at 90-99c settled, 73.4% paid against prices that need 90%+, net
# -$840; 497 of those 506 fills were asks resting at 1-10c on the monthly
# MAX/MIN tails (none since the v2.6 15c ask floor went live on 9/12), the
# other 9 were YES bids at 90-96c on near-certain touches (the monthly
# stand-down only starts at 97c). Enforced in build_quotes for EVERY fleet
# (the weekly, updown and annual bots all ladder through it) by clamping
# the ladder ANCHOR -- the module's invariant is that clamps move the whole
# ladder and never squeeze its spacing -- and again in place_order as the
# last line of defense for any quote built elsewhere.
BID_MAX_CENTS = int(os.environ.get("CMM_BID_MAX_CENTS", 90))
ASK_MIN_CENTS = int(os.environ.get("CMM_ASK_MIN_CENTS", 10))

# v2.6 monthly risk rules (Jack 2026-09-12 "ship 1, 2, 3, 4"). Backed by the
# tape replay of Jul-Sep 2026 + a 2y Kraken calibration backtest (see
# CRYPTO_MM_HANDOFF.md "v2.6 risk rules"). They are CLASS attributes on
# MonthlyTouchMarketMaker only: the annual bot reuses TouchMarketMaker's
# refresh_vol and the (idle) weekly touch bot reuses its run_cycle, and both
# suites pin the old behaviour. Code defaults ARE the live config; the env
# overrides are for emergencies only (no launcher sets them).
#  1. vol shrinkage: sigma^2 = w*raw^2 + (1-w)*median^2, median = long-run
#     median of the same estimator over the fetched daily history. The raw
#     EWMA/90d blend under-prices touches ~11 pts in low-vol regimes and
#     over-prices ~13 pts in high-vol ones; w=0.25 cut the 2y calibration
#     error from 6.4 to 4.3 pts.
VOL_SHRINK_W = float(os.environ.get("CMM_VOL_SHRINK_W", 0.25))
VOL_MEDIAN_MIN_HISTORY = 120     # daily closes needed before a median exists
#  2. ask floor: never SELL a strike whose model fair is below this (bids still
#     quote). Every dollar of the Jul-Sep loss was sells under 25c; 93% of them
#     had fair < 15c.
ASK_MIN_FAIR_CENTS = int(os.environ.get("CMM_ASK_MIN_FAIR_CENTS", 15))
#  3. dollars-at-risk cap per event AND direction, valued at fair: shorts risk
#     (100-fair)/ct if the strike touches, longs risk fair/ct if it never does.
#     Adjacent strikes are one bet in a trend; the 28 cap-sized tickers made
#     ALL of the Jul-Sep loss (-$1,651) while the other 162 made +$905.
#     $300 -> $450 with the 1.5x size (2026-11-01).
MAX_EVENT_RISK_DOLLARS = float(os.environ.get("CMM_MAX_EVENT_RISK", 450))
#  4. inventory skew (fair shifts against the event net, full at SKEW_FULL_AT;
#     the side being encouraged keeps >= SKEW_EDGE_FLOOR of edge vs the
#     unskewed fair, like the daily updown bot) + reduce-only at
#     REDUCE_ONLY_AT net, well before the 1500-contract event cap. Both keep
#     the v2.6 ratios to the event cap (30% / 60%): 300/600 -> 450/900 with
#     the 1.5x size.
SKEW_MAX_CENTS = int(os.environ.get("CMM_SKEW_MAX_CENTS", 4))
SKEW_FULL_AT_CONTRACTS = float(os.environ.get("CMM_SKEW_FULL_AT", 450))
SKEW_EDGE_FLOOR_CENTS = int(os.environ.get("CMM_SKEW_EDGE_FLOOR_CENTS", 3))
REDUCE_ONLY_AT_CONTRACTS = float(os.environ.get("CMM_REDUCE_ONLY_AT", 900))
#  5. MOMENTUM STAND-DOWN (Jack 2026-12-05: "build a momentum stand down"). The
#     9/11 study's rule 5, which never shipped with 1-4: a 10-day move of more
#     than 1 sigma toward the strikes added ~7 points to real touch rates (2y
#     Kraken backtest, MAX 30% barriers), and the fair can't see it -- its vol
#     is shrunk toward the long-run median and leaves out the current day. On
#     12/04 the MIN bots kept selling touches into BTC's -26% (adds -$430 on
#     3,866 contracts). While the move from the daily close MOMENTUM_DAYS ago
#     to the live price is past MOMENTUM_Z_ON x raw daily sigma x sqrt(days
#     elapsed) TOWARD this bot's strikes (down for MIN, up for MAX), the bot
#     sells no touches: no asks on any strike, closes of longs included. Bids
#     stay up -- the buybacks, and in a trend the model's touch is too cheap,
#     so the bid side is the right side. It lifts once the move eases inside
#     MOMENTUM_Z_OFF (hysteresis, so asks don't flap at the line).
#     CMM_MOMENTUM_STANDDOWN=0 turns it off.
MOMENTUM_STANDDOWN = os.environ.get("CMM_MOMENTUM_STANDDOWN", "1") != "0"
MOMENTUM_DAYS = int(os.environ.get("CMM_MOMENTUM_DAYS", 10))
MOMENTUM_Z_ON = float(os.environ.get("CMM_MOMENTUM_Z", 1.0))
MOMENTUM_Z_OFF = float(os.environ.get("CMM_MOMENTUM_Z_OFF", 0.75))

# REWARD-PROGRAM SIZE (Jack 2026-12-01: "B1" -- the x2.5 ladder during reward
# programs, chosen over leaving the fleet as is, x10, or quoting at the book's
# reference price). Kalshi lists liquidity programs on these events in a wave
# at each month start (Jul $10.2k, Aug $3.2k, Sep $16k, Oct $10.3k, Dec $11.2k;
# target 1000, discount 50%), and the fleet's ladder 5c off fair won 0.21% of
# Jul-Oct's pools ($83 of $39.8k in reward_credits.csv). The share tracked
# resting size: Sep, at 5x12 = 60/side for most of its window, 0.35%; Jul + Oct
# at 15-24/side 0.13%. Our fills inside program windows: +7.9c/ct on 6,871 ct
# (event bootstrap 95% -8..+19c). A market whose LIQUIDITY program is live now
# quotes ceil(contracts_per_level x PROGRAM_SIZE_MULT) a level (8 -> 20) at
# the same prices. THE CAPS FOLLOW, x PROGRAM_SIZE_MULT too (Jack 2026-12-01:
# "raise these commensurately by 2.5x"): the per-market cap on that market
# (300 -> 750), and while any of the event's programs is live the event cap
# (1500 -> 3750), the $-at-risk cap ($450 -> $1,125 a direction) and this
# bot's fleet risk gate limits ($500 / $1,200 / $2,000 -> $1,250 / $3,000 /
# $5,000; the updown and annual bots keep 1x, so past it they only reduce).
# Inventory skew (full at 450 -> 1,125 net) and reduce-only (900 -> 2,250 net)
# scale with the event cap too (Jack 2026-12-01: "Yes, scale them"), keeping
# the v2.6 ratios to it (30% / 60%). When a program ends the 1x caps return and anything over them quotes
# reduce-only until it shrinks under them. Monthly class only
# (program_size_mult); CMM_PROGRAM_SIZE_MULT=1 turns all of it off.
PROGRAM_SIZE_MULT = float(os.environ.get("CMM_PROGRAM_SIZE_MULT", 2.5))
# ALL OF IT ON THE TOP RUNG (Jack 2026-12-02: "for crypto fleet higher quoting
# with incentive rewards, switch to all at the top rung e.g. 60 instead of
# 20/20/20 on 3 rungs to earn more rewards"). While a market's liquidity program
# is live its whole program ladder -- num_levels x the program level size, 3 x 20
# = 60 a side -- rests as ONE order at the ladder's top price (5c off fair, or the
# external best when that is further out) instead of 20/20/20 two cents apart.
# Kalshi's scoring since 2026-07-30: an order at or above the side's reference
# price (where the book's depth from the best reaches target/5 = 200) scores
# full weight, each cent below it half as much (df 50%), and nothing past the
# first 1,000 contracts counts; the walls on these books put the 2nd and 3rd
# rungs at 0.25x / 0.06x or past the 1,000 line. On the live DEC31 books
# (12/02 13:20Z, 65 markets quoted) the IMM's share model scored one 60-lot rung
# 2.6x the 20/20/20 ladder ($30 vs $12 of the window's $11k pools, MODELLED; the
# model overstated the fleet's realised Jul-Oct share ~5x); 34 of 118 quoted
# sides gain, none lose. The cost: a fill that would have walked the ladder
# fills all of it at the top price (2-4c less edge on the deeper 40), and a
# small move fills 60, not 20. Same total, top price, caps and room shave; the
# level backstop lets the 60 sit at that one price and the side cap stays 60.
# CMM_PROGRAM_TOP_RUNG=0 puts the 3 x 20 ladder back.
PROGRAM_TOP_RUNG = os.environ.get("CMM_PROGRAM_TOP_RUNG", "1") == "1"
# A FIXED SIZE WHILE THE PROGRAM IS LIVE (Jack 2027-01-01: "200 on crypto"). A
# market whose liquidity program is live rests ONE order of this many contracts a
# side at the ladder's top price, in place of the 3 x 8 ladder; no program, no
# change. 0 (the code default) = off; run_crypto_touch_mm.ps1 and
# run_crypto_annual_mm.ps1 set 200. Unlike PROGRAM_SIZE_MULT it raises no loss
# limit itself: the $-at-risk cap an event and direction (its reward-time value is
# PROGRAM_EVENT_RISK_DOLLARS), inventory skew, reduce-only and
# the fleet risk gate cut the 200 wherever they bind. Only
# the contract caps that 200 a side would break are raised, and only as far as it
# needs: the per-market cap to 200, the event cap to 200 x the event's program
# markets. Where the $-at-risk cap cannot carry every strike's 200, its room is
# SHARED over the strikes by dollars (fair_share_contracts): spent nearest the money
# first, as the small ladder spends it, one or two 200s would leave the other
# strikes with nothing (2027-01-01 books, MODELLED: 58 of 115 yearly sides dark).
PROGRAM_SIDE_CONTRACTS = int(os.environ.get("CMM_PROGRAM_SIDE_CONTRACTS", 0))
# ... AND ITS OWN $-AT-RISK LIMIT (Jack 2027-01-01: "raise monthly and yearly to 1.5k
# each. there should be different limits when there are incentive rewards vs normal").
# While a reward program is live on any market the bot can quote in an event, the
# event's $ at risk a direction is held at this INSTEAD of MAX_EVENT_RISK_DOLLARS; with
# no live program the normal limit is back the same cycle (a position past it is
# never sold for it: the adding side rests nothing until it is under again). A strike
# with no program in such an event shares the event's limit at its normal size. 0 (the
# code default) = off, one limit always; both launchers set 1500. Skew, reduce-only,
# the momentum stand-down and the fleet risk gate do not move.
PROGRAM_EVENT_RISK_DOLLARS = float(os.environ.get("CMM_PROGRAM_EVENT_RISK", 0))
# ... AND THE FLEET GATE'S LIMIT A COIN (Jack 2027-01-02, of crypto_risk's $500 on a
# +-10% move: "Increases it to 1000", "Only when there are rewards"). While a reward
# program is live on any market of this bot's events, its gate lets the coin lose this
# much instead of CRYPTO_RISK_COIN_10; back the cycle none is. The all-coins limits stay.
# 0 (the code default) = off; the monthly and yearly launchers set 1000.
PROGRAM_COIN_RISK_DOLLARS = float(os.environ.get("CMM_PROGRAM_COIN_RISK", 0))
PROGRAM_SHARE_STEP = 10          # a shared size rounds down to this, so a 1c move in
                                 # the fair does not re-place every order each cycle
PROGRAM_REFRESH_SECS = 900       # re-read the event's programs this often
PROGRAM_RETRY_SECS = 120         # ... and this soon after a failed read
PROGRAM_MAX_PAGES = 10

# Risk / hygiene parameters
# Caps scale proportionally with ladder size. History: 3x8 -> 128/800;
# 5x10 (x50/24) -> 267/1667 (2026-08-01); 5x12 (x1.2) -> 320/2000 (2026-08-05);
# BACK to 3x5 with 80/500 (Jack 2026-08-22 am "return to 3x5" — the 7/3-era
# pairing; the by-token table showed the monthly HIGH family carrying the
# account's biggest cumulative losses at 5x12); caps widened same day to
# 200/1000 (Jack "expand to 200/market, 1000/event") — ladder stays 3x5, so
# the caps are room to ACCUMULATE, not bigger resting size. Markets holding
# more than the cap quote reduce-only until they shrink below it.
# 1.5x on 2026-11-01 (Jack "1.5x now"): 3x8 ladder, 300/market, 1500/event.
# The public-tape replay of every post-9/12 fill had more size filling at
# about the same edge per contract (fills x1.2-1.4 at 1.5x).
MAX_POSITION_CONTRACTS = float(os.environ.get("CMM_MAX_POSITION", 300))  # per market, either sign
# Net cap across all strikes of one event (they are one correlated bet on the
# same spot). 500 comfortably exceeds 8 full 3x10 ladders (480): non-binding
# at rest so every bucket gets the full spec ladder; binds as fills
# accumulate. The event budget is split evenly across quotable markets each
# cycle.
MAX_EVENT_CONTRACTS = float(os.environ.get("CMM_MAX_EVENT", 1500))
SKIP_FAIR_ABOVE_CENTS = 97       # near-certain touch: model risk dominates, stand down
BOOK_DIVERGENCE_BID = 85         # best bid >= this while our fair is 20c+ lower ->
BOOK_DIVERGENCE_GAP = 20         # ... suspected touch we can't see; stand down
MAX_FAIR_DIVERGENCE_CENTS = 30   # |fair - book mid| beyond this (two-sided book):
                                 # model and market fundamentally disagree -> we'd be
                                 # taking a view, not making a market; stand down
# Join, don't lead: quotes may at most MATCH the best external level (the book
# net of our own orders) and are never placed on an empty side. Being alone at
# the top of the book is pure adverse selection.
MIN_HOURS_LEFT = 1.0             # stop quoting within the last hour of the window
REQUOTE_TOLERANCE_CENTS = 1      # keep a resting order if within this of desired price
ORDER_TTL_SECS = 600             # exchange-side expiration: quotes die if the bot does
ORDER_REFRESH_SECS = 420         # replace our own orders before their TTL runs out
# (TTL - refresh gives ~3 min of headroom for slow placement waves, and
# refresh must comfortably exceed the fleet's worst-case CYCLE time: with 16
# bots sharing the account's API throughput a cycle can take 2-4 minutes, and
# a refresh shorter than that makes every order "stale" every cycle — a
# self-sustaining full-churn spiral. Expirations are stamped per-send below.)
FAILSAFE_CANCEL_AFTER = 4        # consecutive cycle errors before cancelling everything
                                 # (with backoff ~3-5 min of sustained failure; brief
                                 # network blips ride through, TTL still bounds risk)
WAKE_GAP_SECS = 600              # loop-iteration gap that indicates suspend/resume
WAKE_GRACE_SECS = 120            # post-resume window where cycle errors don't count
                                 # toward the fail-safe (network needs time to return)
BLIND_PRESERVE_CYCLES = 3        # keep resting quotes through this many orderbook blackouts
PRICE_JUMP_GUARD = 0.20          # reject a live price >20% away from the previous poll
VOL_REFRESH_SECS = 6 * 3600
MTD_REFRESH_SECS = 300           # hourly-candle MTD refresh cadence; every cycle
                                 # would exceed Kraken's per-IP rate with a 16-bot
                                 # fleet (session extremes cover between fetches)
POLL_SECS = int(os.environ.get("CMM_POLL_SECS", 60))
EWMA_LAMBDA = 0.94
VOL_BLEND_EWMA_WEIGHT = 0.6      # blend: 0.6*EWMA + 0.4*simple 90d stdev
HTTP_TIMEOUT = 10

# Shard-cash guard (2026-10-01), shared by every crypto fleet through
# place_with_side_cap. Kalshi keeps a separate cash balance per exchange shard
# and lists every crypto event on shard 2. On 9/30 ~18Z that shard's cash ran
# out (the $3,000 moved over on 9/1 was all in positions) and every order that
# needed fresh collateral came back HTTP 400: the touch fleet re-sent ~40
# doomed orders per bot per cycle until the shard was topped up, while its
# status line read "8/8 mkts quoted". The guard holds back quotes that would
# ADD exposure (orders that only reduce a position need no cash and always go)
#   (a) while the shard's cash can't cover this cycle's new-risk quotes, and
#   (b) for CASH_GUARD_PAUSE_SECS after Kalshi refuses a new-risk order for
#       balance, or refuses CASH_GUARD_REJECT_TRIP of them with a 400/422 and
#       accepts none (the 9/30 bodies were never logged, so the exact code is
#       unconfirmed).
# Kalshi's balance does not net out resting orders (it read $2,000.00 with 330
# orders resting), so (a) only catches a dry shard and (b) catches the rest.
# CMM_CASH_GUARD=0 turns the guard off in any fleet's launcher env.
CASH_GUARD_ENABLED = os.environ.get("CMM_CASH_GUARD", "1") != "0"
CASH_GUARD_PAUSE_SECS = int(os.environ.get("CMM_CASH_GUARD_PAUSE_SECS", 300))
CASH_GUARD_REJECT_TRIP = int(os.environ.get("CMM_CASH_GUARD_REJECT_TRIP", 3))
BALANCE_CACHE_SECS = 30          # fleet-shared shard-balance read (see shard_cash)

# Alerting (same Gmail-SMTP convention as the other bots). Recipients are a
# comma list; a recipient with an all-digit local part (1234567890@carrier) is
# treated as an SMS gateway: body truncated to 300 chars, no subject line.
# Default is the user's own inbox, which is the sending Gmail (no address
# lives in the code, Jack 2026-11-26) — T-Mobile's email-to-SMS gateway
# (9729713381@tmomail.net) has refused all mail from this account since
# ~2026-06-29 (452 greylisting, then permanent bounces after 48h of retries;
# see the mailer-daemon threads in that inbox), so Gmail-app push
# notifications on the phone are the delivery mechanism.
# Without FROM/PASSWORD set, alerts are log-only.
ALERT_EMAIL_FROM = os.environ.get("ALERT_EMAIL_FROM", "")
ALERT_EMAIL_PASSWORD = os.environ.get("ALERT_EMAIL_PASSWORD", "")
ALERT_RECIPIENTS = [r.strip() for r in os.environ.get(
    "CMM_ALERT_TO", ALERT_EMAIL_FROM).split(",") if r.strip()]
ALERT_DEDUPE_SECS = 6 * 3600     # one urgent alert per (category, market) per 6h
SMS_MAX_CHARS = 300              # carrier gateways silently drop longer bodies
# Bots roll their daily counters/summaries at 5am CT (6am ET) — one hour
# before the 7am ET digest email, so every bot has rolled by send time.
SUMMARY_HOUR_CT = int(os.environ.get("CMM_SUMMARY_HOUR_CT", 5))
CT = pytz.timezone("US/Central")
# Per-bot heartbeat/status files; send_daily_digest.py combines them into the
# single morning email.
STATUS_DIR = os.environ.get("CMM_STATUS_DIR",
                            r"C:\Users\jackd\Documents\KL\run-logs\crypto-touch")


def log(msg: str) -> None:
    print(f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')} {msg}", flush=True)


# Same shield as incentive_mm.py: resting quotes earn nothing while the
# machine sleeps, and this laptop (Modern Standby) has slept mid-session even
# with idle timeouts at "never". SetThreadExecutionState(ES_SYSTEM_REQUIRED)
# vetoes S0/idle sleep while any fleet task lives (lid-close policy still
# wins; the OS clears the flag when the process exits). Every task asserts it
# so the fleet doesn't depend on the incentive bot running.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_keep_awake_state = {"ok": None}


def _keep_awake() -> None:
    if sys.platform != "win32" or os.environ.get("CMM_KEEP_AWAKE", "1") != "1":
        return
    try:
        import ctypes
        r = ctypes.windll.kernel32.SetThreadExecutionState(
            _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
        ok = bool(r)
    except Exception:
        ok = False
    if ok != _keep_awake_state["ok"]:   # log transitions only, not every cycle
        _keep_awake_state["ok"] = ok
        log(f"keep-awake (block idle sleep): {'ON' if ok else 'FAILED'}")


# ----------------------------------------------------------------------------
# Event ticker / calendar logic (pure functions; ET drives the month boundary)
# ----------------------------------------------------------------------------

def month_end_utc(now_utc: datetime) -> datetime:
    """End of the measurement window for the current ET month: last day 11:59:59 PM ET."""
    now_et = now_utc.astimezone(ET)
    last_day = calendar.monthrange(now_et.year, now_et.month)[1]
    end_et = ET.localize(datetime(now_et.year, now_et.month, last_day, 23, 59, 59))
    return end_et.astimezone(timezone.utc)


def month_start_utc(now_utc: datetime) -> datetime:
    now_et = now_utc.astimezone(ET)
    start_et = ET.localize(datetime(now_et.year, now_et.month, 1))
    return start_et.astimezone(timezone.utc)


def _event_ticker(cfg: MarketConfig, year: int, month: int) -> str:
    last_day = calendar.monthrange(year, month)[1]
    mon = datetime(year, month, 1).strftime("%b").upper()
    yy = f"{year % 100:02d}"
    return f"{cfg.series}-{cfg.asset}-{yy}{mon}{last_day:02d}"


def event_ticker_for(cfg: MarketConfig, now_utc: datetime) -> str:
    """KX{A}(MAX|MIN)MON-{A}-{YY}{MON}{DD} for the current month in ET."""
    now_et = now_utc.astimezone(ET)
    return _event_ticker(cfg, now_et.year, now_et.month)


def prev_event_ticker_for(cfg: MarketConfig, now_utc: datetime) -> str:
    """Previous ET month's event ticker (for orphan sweeps across a rollover)."""
    now_et = now_utc.astimezone(ET)
    year, month = (now_et.year - 1, 12) if now_et.month == 1 else (now_et.year, now_et.month - 1)
    return _event_ticker(cfg, year, month)


def parse_iso_utc(s: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, AttributeError, TypeError):
        return None


def market_strike(market: dict, direction: str) -> Optional[float]:
    """Strike for a one-touch market: floor_strike for MAX (strike_type=greater),
    cap_strike for MIN (strike_type=less). Returns None on any mismatch."""
    if direction == "max":
        expected_type, key = "greater", "floor_strike"
    else:
        expected_type, key = "less", "cap_strike"
    st = market.get("strike_type")
    if st is not None and st != expected_type:
        return None
    v = market.get(key)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------------------
# Market data: live price + history (Kraken primary, Coinbase fallback)
# ----------------------------------------------------------------------------

class DataError(Exception):
    pass


# --- shared market-data cache -------------------------------------------------
# 16 bots share one IP, and MAX/MIN bots of the same asset need IDENTICAL data.
# Kraken (and Coinbase under fallback load) temp-ban the IP when the whole
# fleet fetches independently — a small file cache dedupes across processes.

def _cache_path(kind: str, pair: str) -> str:
    return os.path.join(STATUS_DIR, f"cache_{kind}_{pair}.json")


def cache_get(kind: str, pair: str, max_age_secs: float):
    try:
        path = _cache_path(kind, pair)
        if time.time() - os.path.getmtime(path) <= max_age_secs:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return None


STATUS_REPLACE_TRIES = 6
STATUS_REPLACE_WAIT_SECS = 0.05


def replace_retry(tmp: str, path: str, tries: int = STATUS_REPLACE_TRIES,
                  wait: float = STATUS_REPLACE_WAIT_SECS) -> None:
    """os.replace, retried while Windows refuses it (PermissionError, "Access
    is denied") because another process has `path` open for reading. Since
    the risk gate (2026-11-30) every crypto bot reads every bot's status file
    each cycle, so a writer can land on a reader: 2 failed writes in the first
    8 minutes, none in the 3 days before. Raises after the last try."""
    for i in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i + 1 == tries:
                raise
            time.sleep(wait)


def cache_put(kind: str, pair: str, data) -> None:
    try:
        os.makedirs(STATUS_DIR, exist_ok=True)
        tmp = _cache_path(kind, pair) + f".tmp{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, _cache_path(kind, pair))
    except Exception:
        pass


PRICE_CACHE_SECS = 10            # live tick freshness shared across the fleet
OHLC_CACHE_SECS = {60: 240, 1440: 3600}   # per Kraken interval (minutes)


def _kraken_result(payload: dict) -> dict:
    if payload.get("error"):
        raise DataError(f"kraken error: {payload['error']}")
    result = payload.get("result") or {}
    keys = [k for k in result if k != "last"]
    if not keys:
        raise DataError("kraken: empty result")
    return result[keys[0]]


def fetch_kraken_price(cfg: MarketConfig) -> float:
    cached = cache_get("price", cfg.kraken_pair, PRICE_CACHE_SECS)
    if cached is not None:
        return float(cached)
    r = requests.get("https://api.kraken.com/0/public/Ticker",
                     params={"pair": cfg.kraken_pair}, timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    price = float(_kraken_result(r.json())["c"][0])
    if price <= 0:
        raise DataError(f"kraken: bad price {price}")
    cache_put("price", cfg.kraken_pair, price)
    return price


def fetch_coinbase_price(cfg: MarketConfig) -> float:
    r = requests.get(f"https://api.coinbase.com/v2/prices/{cfg.coinbase_product}/spot",
                     timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    price = float(r.json()["data"]["amount"])
    if price <= 0:
        raise DataError(f"coinbase: bad price {price}")
    return price


def fetch_live_price(cfg: MarketConfig, prev_price: Optional[float]) -> float:
    """Kraken primary, Coinbase fallback; cross-checks large jumps between sources."""
    price = None
    errors = []
    for fetcher in (fetch_kraken_price, fetch_coinbase_price):
        try:
            price = fetcher(cfg)
            break
        except Exception as e:  # network, parse, DataError — all mean "try the next source"
            errors.append(f"{fetcher.__name__}: {e}")
    if price is None:
        raise DataError("all price sources failed: " + "; ".join(errors))

    if prev_price and abs(price / prev_price - 1) > PRICE_JUMP_GUARD:
        # A huge move in one poll is either bad data or exactly the moment our
        # quotes are most wrong; require the other source to agree before
        # accepting it. (Failing here counts as a cycle error, and two of
        # those cancel all resting orders — fail safe, not fail open.)
        try:
            other = fetch_coinbase_price(cfg) if not errors else fetch_kraken_price(cfg)
            if abs(price / other - 1) > 0.02:
                raise DataError(f"price jump unconfirmed: {prev_price} -> {price} (other src {other})")
        except DataError:
            raise
        except Exception as e:
            raise DataError(f"price jump {prev_price} -> {price}, confirm source failed: {e}")
    return price


def fetch_ohlc(cfg: MarketConfig, interval_minutes: int) -> List[Tuple[int, float, float, float]]:
    """Kraken OHLC -> list of (unix_ts, close, high, low), ascending, ~720 rows.
    Fleet-shared via the file cache (MAX and MIN bots need identical candles)."""
    kind = f"ohlc{interval_minutes}"
    cached = cache_get(kind, cfg.kraken_pair, OHLC_CACHE_SECS.get(interval_minutes, 240))
    if cached is not None:
        return [tuple(row) for row in cached]
    r = requests.get("https://api.kraken.com/0/public/OHLC",
                     params={"pair": cfg.kraken_pair, "interval": interval_minutes},
                     timeout=HTTP_TIMEOUT)
    r.raise_for_status()
    rows = _kraken_result(r.json())
    out = [(int(row[0]), float(row[4]), float(row[2]), float(row[3])) for row in rows]
    if len(out) < 24:
        raise DataError(f"kraken OHLC({interval_minutes}m): only {len(out)} candles")
    cache_put(kind, cfg.kraken_pair, out)
    return out


# ----------------------------------------------------------------------------
# Volatility + one-touch pricing (pure functions)
# ----------------------------------------------------------------------------

def log_returns(closes: List[float]) -> List[float]:
    return [math.log(closes[i] / closes[i - 1])
            for i in range(1, len(closes)) if closes[i - 1] > 0 and closes[i] > 0]


def ewma_vol(returns: List[float], lam: float = EWMA_LAMBDA) -> float:
    """RiskMetrics EWMA daily vol (most recent return weighted highest)."""
    if not returns:
        raise DataError("no returns for EWMA vol")
    var = returns[0] ** 2
    for r in returns[1:]:
        var = lam * var + (1 - lam) * r ** 2
    return math.sqrt(var)


def simple_vol(returns: List[float], window: int = 90) -> float:
    tail = returns[-window:]
    if len(tail) < 2:
        raise DataError("not enough returns for simple vol")
    mean = sum(tail) / len(tail)
    return math.sqrt(sum((r - mean) ** 2 for r in tail) / (len(tail) - 1))


def blended_daily_vol(closes: List[float]) -> float:
    rets = log_returns(closes)
    return VOL_BLEND_EWMA_WEIGHT * ewma_vol(rets) + (1 - VOL_BLEND_EWMA_WEIGHT) * simple_vol(rets)


def long_run_median_vol(closes: List[float],
                        min_history: int = VOL_MEDIAN_MIN_HISTORY) -> Optional[float]:
    """Median of blended_daily_vol over the expanding history — i.e. of what
    this estimator would have said on each past day of the fetched candles.
    None when there is not enough history for a meaningful median."""
    if len(closes) <= min_history:
        return None
    return statistics.median(blended_daily_vol(closes[:i])
                             for i in range(min_history, len(closes) + 1))


def shrunk_daily_vol(closes: List[float], w: float,
                     min_history: int = VOL_MEDIAN_MIN_HISTORY
                     ) -> Tuple[float, float, Optional[float]]:
    """(sigma_used, sigma_raw, long_run_median). Variance shrinkage of the raw
    blended estimator toward its long-run median: sigma^2 = w*raw^2 +
    (1-w)*median^2. w >= 1 (or no median yet) returns the raw estimate
    unchanged, bit-for-bit."""
    raw = blended_daily_vol(closes)
    if w >= 1.0:
        return raw, raw, None
    med = long_run_median_vol(closes, min_history)
    if med is None:
        return raw, raw, None
    w = max(0.0, w)
    return math.sqrt(w * raw * raw + (1.0 - w) * med * med), raw, med


def momentum_z(spot: Optional[float], candles: List[Tuple[int, float, float, float]],
               sigma_daily: Optional[float], now_ts: float, days: int) -> Optional[float]:
    """z of the move from the daily close `days` days back to `spot`:
    ln(spot / ref) / (sigma_daily * sqrt(elapsed)). ref is the close of the
    latest daily candle that CLOSED at least `days` days before now_ts (Kraken
    daily candles are stamped at their 00:00Z open and close 24h later), and
    elapsed is the time since that close, in days (days to days + 1). Only
    candles closed by then count, so the in-progress day never leaks in. None
    without such a candle, a usable sigma, or a price."""
    if days <= 0 or not candles or not sigma_daily or sigma_daily <= 0 or not spot or spot <= 0:
        return None
    cutoff = now_ts - days * 86400.0
    ref: Optional[Tuple[float, float]] = None
    for ts, close, _h, _l in candles:
        close_ts = ts + 86400.0
        if close_ts <= cutoff and close and close > 0 and (ref is None or close_ts > ref[0]):
            ref = (close_ts, close)
    if ref is None:
        return None
    elapsed = (now_ts - ref[0]) / 86400.0
    return math.log(spot / ref[1]) / (sigma_daily * math.sqrt(elapsed))


def momentum_standdown(z: Optional[float], direction: str, was_on: bool,
                       z_on: float, z_off: float) -> bool:
    """Is the momentum stand-down on? "Toward the strikes" is down for 'min'
    and up for 'max'. It comes on when the move toward them reaches z_on and,
    once on, stays on until it eases below z_off. Without a z (no reference
    close yet) the current state stands."""
    if z is None:
        return was_on
    toward = -z if direction == "min" else z
    return toward >= (z_off if was_on else z_on)


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def touch_prob(spot: float, barrier: float, sigma_daily: float, t_days: float,
               direction: str = "max") -> float:
    """P(GBM touches barrier within [0, T]); barrier above spot for 'max',
    below spot for 'min'. Driftless in price space (log drift nu = -sigma^2/2),
    by the reflection principle. Validated against Monte Carlo both ways."""
    if (direction == "max" and barrier <= spot) or (direction == "min" and barrier >= spot):
        return 1.0
    if t_days <= 0 or sigma_daily <= 0:
        return 0.0
    b = math.log(barrier / spot)          # >0 for max, <0 for min
    sig_t = sigma_daily * math.sqrt(t_days)
    nu = -0.5 * sigma_daily * sigma_daily
    if direction == "max":
        p = (_norm_cdf((nu * t_days - b) / sig_t)
             + math.exp(2.0 * nu * b / (sigma_daily ** 2)) * _norm_cdf((-b - nu * t_days) / sig_t))
    else:
        p = (_norm_cdf((b - nu * t_days) / sig_t)
             + math.exp(2.0 * nu * b / (sigma_daily ** 2)) * _norm_cdf((b + nu * t_days) / sig_t))
    return min(max(p, 0.0), 1.0)


def fair_value_cents(spot: float, barrier: float, sigma_daily: float, t_days: float,
                     direction: str = "max") -> int:
    return max(1, min(99, round(100.0 * touch_prob(spot, barrier, sigma_daily, t_days, direction))))


# ----------------------------------------------------------------------------
# Quote construction (pure functions; prices in YES-book cents)
# ----------------------------------------------------------------------------

@dataclass(frozen=True)
class Quote:
    ticker: str
    book_side: str      # 'bid' (buy YES) or 'ask' (sell YES == buy NO)
    price_cents: int    # YES-book price
    count: int


def build_quotes(ticker: str, fair: int,
                 ext_best_bid: Optional[int], ext_best_ask: Optional[int],
                 room_buy: float, room_sell: float,
                 num_levels: Optional[int] = None,
                 contracts_per_level: Optional[int] = None,
                 offset_cents: Optional[int] = None,
                 spacing_cents: Optional[int] = None) -> List[Quote]:
    """Ladder of post-only quotes around fair. `ext_best_bid`/`ext_best_ask`
    are the best EXTERNAL levels (book net of our own orders).

    The ladder shape defaults to this module's constants (the monthly fleet's
    5x10) and is overridable per-caller so a variant fleet can run a different
    size WITHOUT rewriting these globals — two fleets in one interpreter must
    not be able to resize each other's ladders.

    Join, don't lead: a bid may at most MATCH the external best bid (never
    improve it), an ask may at most match the external best ask, and a side
    with no external quotes at all gets nothing — we are never alone at the
    top of the book. Levels are always exactly LEVEL_SPACING_CENTS apart
    (clamps move the whole ladder via its anchor, never squeeze the gaps).
    Price envelope (2026-09-13): the bid anchor never sits above
    BID_MAX_CENTS and the ask anchor never below ASK_MIN_CENTS, so no rung
    buys a side above 90c.
    The ladder's total size is shaved to fit `room_buy`/`room_sell`
    (contracts we may still buy/sell before hitting the caps, assuming the
    whole ladder fills)."""
    num_levels = NUM_LEVELS if num_levels is None else num_levels
    contracts_per_level = (CONTRACTS_PER_LEVEL if contracts_per_level is None
                           else contracts_per_level)
    offset_cents = QUOTE_OFFSET_CENTS if offset_cents is None else offset_cents
    spacing_cents = LEVEL_SPACING_CENTS if spacing_cents is None else spacing_cents

    quotes: List[Quote] = []

    # INVARIANT: consecutive levels on a side are always exactly
    # LEVEL_SPACING_CENTS apart. All clamping (join-don't-lead, never-cross)
    # is applied to a single ANCHOR (the top of the ladder); the remaining
    # levels are spaced deterministically off it.

    if ext_best_bid is not None:  # no external bids -> we never bid alone
        room = int(room_buy)
        anchor = min(fair - offset_cents, ext_best_bid)         # match, never lead
        if ext_best_ask is not None:
            anchor = min(anchor, ext_best_ask - 1)              # post-only: never cross
        anchor = min(anchor, BID_MAX_CENTS)                     # never buy YES above 90c
        for i in range(num_levels):
            if room <= 0:
                break
            px = anchor - i * spacing_cents
            if px < 1:
                break
            count = min(contracts_per_level, room)
            quotes.append(Quote(ticker, "bid", px, count))
            room -= count

    if ext_best_ask is not None:  # no external asks -> we never ask alone
        room = int(room_sell)
        anchor = max(fair + offset_cents, ext_best_ask)         # match, never lead
        if ext_best_bid is not None:
            anchor = max(anchor, ext_best_bid + 1)              # post-only: never cross
        anchor = max(anchor, ASK_MIN_CENTS)                     # never buy NO above 90c
        for i in range(num_levels):
            if room <= 0:
                break
            px = anchor + i * spacing_cents
            if px > 99:
                break
            count = min(contracts_per_level, room)
            quotes.append(Quote(ticker, "ask", px, count))
            room -= count

    return quotes


def program_windows(programs: List[dict]) -> Dict[str, List[Tuple[float, float]]]:
    """market ticker -> [(start_ts, end_ts)] of its LIQUIDITY reward programs
    (GET /incentive_programs records). Volume programs pay on traded volume,
    not resting size, so they are skipped; a program whose end is not after
    its start was withdrawn (one such KXBNBMAXMON-26DEC31 record exists)."""
    out: Dict[str, List[Tuple[float, float]]] = {}
    for p in programs:
        if (p.get("incentive_type") or "liquidity") != "liquidity":
            continue
        ticker = p.get("market_ticker") or ""
        start = parse_iso_utc(p.get("start_date") or "")
        end = parse_iso_utc(p.get("end_date") or "")
        if not ticker or start is None or end is None or end <= start:
            continue
        out.setdefault(ticker, []).append((start.timestamp(), end.timestamp()))
    return out


def in_program(windows: Dict[str, List[Tuple[float, float]]], ticker: str,
               now_ts: float) -> bool:
    """Is one of `ticker`'s liquidity programs live at now_ts?"""
    return any(s <= now_ts < e for s, e in windows.get(ticker, ()))


def skewed_fairs(fair: int, event_net: float, skew_max_cents: int, full_at: float,
                 offset_cents: int, edge_floor_cents: int) -> Tuple[int, int]:
    """(fair for bids, fair for asks) after inventory skew. Long inventory
    (event_net > 0) shifts both DOWN: bids back off by the full skew, asks come
    in but keep >= edge_floor_cents of edge vs the unskewed fair (the daily
    updown bot's floor: a manual position must never pin the bot 0-2c off fair
    fading it). Symmetric when short. Skew is proportional to event_net /
    full_at, saturating at +-skew_max_cents."""
    if skew_max_cents <= 0 or full_at <= 0 or event_net == 0:
        return fair, fair
    frac = max(-1.0, min(1.0, event_net / full_at))
    s = abs(skew_max_cents * frac)
    enc = min(s, max(0.0, offset_cents - edge_floor_cents))   # encouraged side
    clamp = lambda x: int(max(1, min(99, round(x))))            # noqa: E731
    if frac > 0:    # long: discourage bids (full), encourage asks (capped)
        return clamp(fair - s), clamp(fair - enc)
    return clamp(fair + enc), clamp(fair + s)   # short: mirror image


def event_risk_dollars(positions: Dict[str, float], fairs: Dict[str, int],
                       unknown_fair: int = 50) -> Tuple[float, float]:
    """(short_risk, long_risk) in dollars across an event, valued at fair (a
    proxy for cost): every shorted strike touching costs (100 - fair)/ct, every
    longed strike never touching costs fair/ct. Strikes not priced this cycle
    (breached / stood down) are valued at `unknown_fair`."""
    short = long = 0.0
    for ticker, pos in positions.items():
        f = fairs.get(ticker, unknown_fair)
        if pos < 0:
            short += -pos * (100 - f) / 100.0
        elif pos > 0:
            long += pos * f / 100.0
    return short, long


def risk_room_contracts(risk_used: float, risk_cap: float, per_contract: float) -> float:
    """Contracts that may still be added on a side before `risk_cap` dollars
    are at risk, given `risk_used` already at risk and `per_contract` dollars
    of risk per new contract (a whole ladder is assumed to fill)."""
    if per_contract <= 0 or risk_cap == float("inf"):
        return float("inf")
    return max(0.0, (risk_cap - risk_used) / per_contract)


def fair_share_contracts(budget: float, unit: float, want: float,
                         later: Sequence[Tuple[float, float]] = ()) -> float:
    """Contracts one market may quote on a side out of `budget` dollars of risk
    room shared with the markets still to come. `unit` = dollars of risk a
    contract, `want` = its full ladder, `later` = their (unit, want). Everyone
    wanting less than an equal share gets all of it and what they leave is split
    over the rest (a water level in dollars). inf when the budget covers
    everyone, so nothing is cut; a cut size rounds down to PROGRAM_SHARE_STEP."""
    if unit <= 0 or budget == float("inf"):
        return float("inf")
    budget = max(0.0, budget)
    needs = sorted([unit * want] + [u * w for u, w in later if u > 0 and w > 0])
    if sum(needs) <= budget + 1e-9:
        return float("inf")
    left, n = budget, len(needs)
    level = 0.0
    for i, need in enumerate(needs):
        level = left / (n - i)
        if need > level:
            break
        left -= need
    if unit * want <= level:
        return float("inf")
    got = int(level / unit + 1e-9)
    return float(got - got % PROGRAM_SHARE_STEP if got >= PROGRAM_SHARE_STEP else got)


def orderbook_levels(orderbook_response: dict) -> Tuple[List[List[float]], List[List[float]]]:
    """(yes_levels, no_levels) as [price_cents, qty] from a V2 or legacy
    orderbook, ascending by price (best bid on each book is the LAST level)."""
    yes_levels: List[List[float]] = []
    no_levels: List[List[float]] = []
    if "orderbook_fp" in orderbook_response:
        ob = orderbook_response.get("orderbook_fp") or {}
        yes_levels = [[round(float(p) * 100), float(q)] for p, q in (ob.get("yes_dollars") or [])]
        no_levels = [[round(float(p) * 100), float(q)] for p, q in (ob.get("no_dollars") or [])]
    elif "orderbook" in orderbook_response:
        ob = orderbook_response.get("orderbook") or {}
        yes_levels = [[float(p), float(q)] for p, q in (ob.get("yes") or [])]
        no_levels = [[float(p), float(q)] for p, q in (ob.get("no") or [])]
    return yes_levels, no_levels


def external_best(yes_levels: List[List[float]], no_levels: List[List[float]],
                  own_orders: List[Tuple[str, int, float]] = ()
                  ) -> Tuple[Optional[int], Optional[int]]:
    """(best_yes_bid, best_yes_ask) in cents EXCLUDING our own resting orders,
    given as (book_side, yes_price_cents, remaining_count). Our YES-book asks
    rest on the NO book at (100 - yes_price). Without `own_orders` this is
    just the plain best of book. The YES ask is implied by the best NO bid."""
    own_yes: Dict[int, float] = {}
    own_no: Dict[int, float] = {}
    for book_side, yes_px, remaining in own_orders:
        if book_side == "bid":
            own_yes[yes_px] = own_yes.get(yes_px, 0.0) + remaining
        else:
            own_no[100 - yes_px] = own_no.get(100 - yes_px, 0.0) + remaining

    def best(levels: List[List[float]], own: Dict[int, float]) -> Optional[int]:
        for px, qty in reversed(levels):
            if qty - own.get(int(px), 0.0) > 0.01:
                return int(px)
        return None

    best_yes_bid = best(yes_levels, own_yes)
    best_no_bid = best(no_levels, own_no)
    best_yes_ask = (100 - best_no_bid) if best_no_bid is not None else None
    return best_yes_bid, best_yes_ask


def orderbook_best(orderbook_response: dict) -> Tuple[Optional[int], Optional[int]]:
    """(best_yes_bid, best_yes_ask) of the full book (own orders included)."""
    return external_best(*orderbook_levels(orderbook_response))


def candles_extreme(candles: List[Tuple[int, float, float, float]],
                    month_start_ts: float, interval_secs: int,
                    direction: str) -> Optional[float]:
    """Month-to-date extreme (high for 'max', low for 'min') over candles whose
    span overlaps the ET month. Uses candle END > month start so the candle
    CONTAINING the boundary is included (slight over-inclusion is the safe
    direction for a breach guard: it can only make us stand down)."""
    vals = [(high if direction == "max" else low)
            for ts, _c, high, low in candles if ts + interval_secs > month_start_ts]
    if not vals:
        return None
    return max(vals) if direction == "max" else min(vals)


def breached(strike: float, mtd_extreme: Optional[float], direction: str) -> bool:
    if mtd_extreme is None:
        return False
    return mtd_extreme >= strike if direction == "max" else mtd_extreme <= strike


# ----------------------------------------------------------------------------
# Order diffing
# ----------------------------------------------------------------------------

def order_yes_book_cents(order: dict) -> Optional[Tuple[str, int]]:
    """(book_side, yes_book_price_cents) from a (normalized) V2 order dict.
    Defensive against the field-name variants seen across the V2 migration."""
    book_side = order.get("book_side")
    if book_side not in ("bid", "ask"):
        side, action = order.get("side"), order.get("action")
        if side in ("yes", "no") and action in ("buy", "sell"):
            book_side = "bid" if (side == "yes") == (action == "buy") else "ask"
        else:
            return None
    for key in ("price_dollars", "yes_price_dollars"):
        v = order.get(key)
        if v is not None:
            return book_side, round(float(v) * 100)
    if order.get("yes_price") is not None:
        return book_side, int(order["yes_price"])
    if order.get("no_price_dollars") is not None:
        return book_side, 100 - round(float(order["no_price_dollars"]) * 100)
    if order.get("no_price") is not None:
        return book_side, 100 - int(order["no_price"])
    return None


def order_remaining(order: dict) -> float:
    for key in ("remaining_count", "remaining_count_fp", "count"):
        v = order.get(key)
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return 0.0


def diff_orders(desired: List[Quote],
                resting: List[dict],
                order_ages: Dict[str, float],
                now_ts: float,
                preserve_tickers: Set[str] = frozenset()) -> Tuple[List[Quote], List[str]]:
    """Match desired quotes to resting orders. Returns (to_place, to_cancel).
    A resting order survives if a desired quote on the same ticker/side is
    within REQUOTE_TOLERANCE_CENTS at the same remaining size and the order
    isn't near its TTL. Orders on `preserve_tickers` (markets we're currently
    blind on) are left alone entirely."""
    to_place: List[Quote] = []
    to_cancel: List[str] = []
    unmatched = list(desired)

    for o in resting:
        oid = o.get("order_id", "")
        if o.get("ticker") in preserve_tickers:
            continue
        parsed = order_yes_book_cents(o)
        if parsed is None:
            log(f"  ! cannot parse resting order {oid}, cancelling defensively")
            to_cancel.append(oid)
            continue
        book_side, px = parsed
        remaining = order_remaining(o)
        age = now_ts - order_ages.get(oid, now_ts)
        stale = age > ORDER_REFRESH_SECS
        match = next((q for q in unmatched
                      if q.ticker == o.get("ticker") and q.book_side == book_side
                      and abs(q.price_cents - px) <= REQUOTE_TOLERANCE_CENTS
                      and round(remaining) == q.count), None)
        if match is not None and not stale:
            unmatched.remove(match)   # keep this resting order as-is
        else:
            to_cancel.append(oid)

    to_place.extend(q for q in unmatched if q.ticker not in preserve_tickers)
    return to_place, to_cancel


# ----------------------------------------------------------------------------
# Placement accounting + shard-cash guard (pure functions)
# ----------------------------------------------------------------------------

# How Kalshi spells an insufficient-balance refusal across its REST docs and
# FIX spec (insufficient_balance, available_balance_too_low,
# INSUFFICIENT_BALANCE). The generic 400/422 trip in place_with_side_cap
# backs this list up in case the live API words it differently.
INSUFFICIENT_BALANCE_MARKERS = ("insufficient", "balance_too_low", "available_balance")


def http_error_detail(e: Exception, max_chars: int = 200) -> str:
    """'HttpError(400 Bad Request): <Kalshi's reason>' on one line. str() of
    an HttpError is only status + reason; WHY Kalshi refused rides on .body."""
    body = " ".join(str(getattr(e, "body", "") or "").split())
    return f"{e}: {body[:max_chars]}" if body else str(e)


def is_insufficient_balance(e: Exception) -> bool:
    """True when Kalshi refused an order for lack of cash on its shard."""
    body = str(getattr(e, "body", "") or "").lower()
    return any(m in body for m in INSUFFICIENT_BALANCE_MARKERS)


def quote_collateral_dollars(q: Quote) -> float:
    """Cash Kalshi reserves for an order that adds exposure: a YES bid pays
    its price, a YES ask is a NO buy at (100 - price)."""
    px = q.price_cents if q.book_side == "bid" else 100 - q.price_cents
    return q.count * px / 100.0


def new_risk_flags(to_place: List[Quote], resting: List[dict], cancelled_ids: Set[str],
                   positions: Dict[str, float]) -> List[bool]:
    """Per quote in `to_place`: True if it ADDS exposure (needs fresh cash on
    its shard), False if it only reduces a position we hold -- a bid against
    a short (pos < 0) or an ask against a long, up to |pos| less what our
    resting orders on that side (those kept this cycle) would already close.
    Reducing orders need no collateral: they kept filling through the 9/30
    storm, and the cash guard never holds them."""
    room: Dict[Tuple[str, str], float] = {}
    for ticker, pos in positions.items():
        if pos < 0:
            room[(ticker, "bid")] = -pos
        elif pos > 0:
            room[(ticker, "ask")] = pos
    for o in resting:
        if o.get("order_id") in cancelled_ids:
            continue
        parsed = order_yes_book_cents(o)
        key = (o.get("ticker", ""), parsed[0]) if parsed else None
        if key in room:
            room[key] -= order_remaining(o)
    flags: List[bool] = []
    for q in to_place:
        key = (q.ticker, q.book_side)
        left = room.get(key, 0.0)
        if left >= q.count - 1e-9:
            room[key] = left - q.count
            flags.append(False)
        else:
            flags.append(True)
    return flags


# ----------------------------------------------------------------------------
# Credentials / client
# ----------------------------------------------------------------------------

def load_private_key():
    """Same env conventions as the other bots, plus the local-machine default."""
    pem_b64 = os.environ.get("KALSHI_PRIVATE_KEY")
    if pem_b64:
        try:
            pem = base64.b64decode(pem_b64)
        except Exception:
            pem = pem_b64.encode()
        return serialization.load_pem_private_key(pem, password=None, backend=default_backend())
    pem_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH", "Lisa_Kalshi.txt")
    if not os.path.exists(pem_path):
        local_default = r"C:/Users/jackd/Downloads/Lisa_Kalshi.txt"
        if os.path.exists(local_default):
            pem_path = local_default
        else:
            raise FileNotFoundError(
                f"No Kalshi private key. Set KALSHI_PRIVATE_KEY (b64) or place PEM at {pem_path!r}.")
    with open(pem_path, "rb") as f:
        return serialization.load_pem_private_key(f.read(), password=None, backend=default_backend())


# ----------------------------------------------------------------------------
# Alerting: urgent SMS on anything needing attention + a daily summary text
# ----------------------------------------------------------------------------

class Alerter:
    """Notifies the user via the repo's Gmail-SMTP convention (email push
    and/or carrier SMS gateways, per ALERT_RECIPIENTS). Urgent categories
    send immediately (deduped per market per 6h); everything is also
    collected for the daily summary. All sends are best-effort — alerting
    must never take the trading loop down."""

    def __init__(self, market_key: str, live: bool):
        self.market_key = market_key
        self.live = live
        self.last_sent: Dict[Tuple[str, str], float] = {}
        self.today: List[Tuple[str, str]] = []          # (category, message)
        self.last_summary_date = None                   # CT date; set on first tick
        self.last_summary_body: Optional[str] = None    # stored for the fleet digest
        self.enabled = bool(ALERT_EMAIL_FROM and ALERT_EMAIL_PASSWORD and ALERT_RECIPIENTS)
        if self.enabled:
            log(f"[{market_key}] alerts -> {', '.join(ALERT_RECIPIENTS)}")
        else:
            log(f"[{market_key}] alerting LOG-ONLY: set ALERT_EMAIL_FROM + "
                f"ALERT_EMAIL_PASSWORD (Gmail app password) to enable alerts "
                f"to {ALERT_RECIPIENTS}")

    def _mode(self) -> str:
        return "LIVE" if self.live else "DRY"

    @staticmethod
    def _is_sms_gateway(recipient: str) -> bool:
        local = recipient.split("@")[0]
        return local.isdigit() and len(local) >= 7

    def send_message(self, body: str, subject: str = "",
                     html: Optional[str] = None) -> bool:
        """Deliver to every recipient; returns True if at least one accepted.
        When `html` is given, email recipients get a multipart message with
        the HTML rendering (plain `body` stays as the fallback part); SMS
        gateways always get truncated plain text."""
        ok = False
        for recipient in ALERT_RECIPIENTS:
            try:
                is_sms = self._is_sms_gateway(recipient)
                if html and not is_sms:
                    msg = MIMEMultipart("alternative")
                    msg.attach(MIMEText(body))
                    msg.attach(MIMEText(html, "html"))
                else:
                    msg = MIMEText(body[:SMS_MAX_CHARS] if is_sms else body)
                msg["Subject"] = "" if is_sms else (subject or f"{self.market_key} bot alert")
                msg["From"] = ALERT_EMAIL_FROM
                msg["To"] = recipient
                with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as server:
                    server.login(ALERT_EMAIL_FROM, ALERT_EMAIL_PASSWORD)
                    server.sendmail(ALERT_EMAIL_FROM, [recipient], msg.as_string())
                ok = True
            except Exception as e:
                log(f"[{self.market_key}] ! alert to {recipient} failed: {e}")
        return ok

    def alert(self, category: str, message: str, key: str = "",
              urgent: bool = True, now_ts: Optional[float] = None) -> None:
        now_ts = time.time() if now_ts is None else now_ts
        log(f"[{self.market_key}] ALERT [{category}] {message}")
        self.today.append((category, message))
        if not (urgent and self.enabled):
            return
        dedupe_key = (category, key)
        last = self.last_sent.get(dedupe_key)
        if last is not None and now_ts - last < ALERT_DEDUPE_SECS:
            return
        if self.send_message(f"[{self.market_key} {self._mode()}] {category}: {message}",
                             subject=f"{self.market_key} {category} alert"):
            self.last_sent[dedupe_key] = now_ts

    def maybe_daily_summary(self, now_utc: datetime, body_builder) -> None:
        """Compute the daily summary once per CT day at/after SUMMARY_HOUR_CT
        while running. The summary is STORED (picked up by the fleet digest,
        send_daily_digest.py) rather than emailed per-bot, unless
        CMM_SUMMARY_EMAIL_PER_BOT=1. Initialized on the first tick so a
        mid-day (re)start doesn't fire immediately."""
        now_ct = now_utc.astimezone(CT)
        if self.last_summary_date is None:
            self.last_summary_date = (now_ct.date() if now_ct.hour >= SUMMARY_HOUR_CT
                                      else now_ct.date() - timedelta(days=1))
            return
        if now_ct.hour >= SUMMARY_HOUR_CT and now_ct.date() != self.last_summary_date:
            self.last_summary_date = now_ct.date()
            body = body_builder()
            self.last_summary_body = body
            log(f"[{self.market_key}] daily summary: {body}")
            if self.enabled and os.environ.get("CMM_SUMMARY_EMAIL_PER_BOT") == "1":
                self.send_message(body, subject=f"{self.market_key} daily summary")
            self.today.clear()


# ----------------------------------------------------------------------------
# The market maker
# ----------------------------------------------------------------------------

@dataclass
class BotState:
    event_ticker: str = ""
    live_price: Optional[float] = None
    sigma_daily: Optional[float] = None
    sigma_raw: Optional[float] = None          # v2.6: unshrunk blended estimate
    sigma_median: Optional[float] = None       # v2.6: long-run median it shrinks toward
    risk_short: float = 0.0                    # v2.6: $ lost if every short strike touches
    risk_long: float = 0.0                     # v2.6: $ lost if no long strike touches
    risk_block: Optional[dict] = None          # crypto_risk: this cycle's published exposure
    momentum_z: Optional[float] = None         # rule 5: the move toward/away from the strikes, in sigma
    momentum_on: bool = False                  # rule 5: stand-down on (no asks)
    vol_fetched_at: float = 0.0
    daily_candles: List[Tuple[int, float, float, float]] = field(default_factory=list)
    session_extreme: Optional[float] = None    # session high (max) / low (min)
    mtd_extreme: Optional[float] = None        # accumulated month-to-date extreme
    mtd_hourly_at: float = 0.0                 # last successful hourly-candle fetch
    order_ages: Dict[str, float] = field(default_factory=dict)   # order_id -> placed_at
    sim_orders: Dict[str, dict] = field(default_factory=dict)    # dry-run resting book
    # Local ledger of orders WE placed (live mode): authoritative against
    # Kalshi's eventually-consistent portfolio reads, so a lagging read can
    # never make us place a duplicate ladder. order_id -> order-shaped dict
    # with _placed_at/_confirmed metadata.
    ledger: Dict[str, dict] = field(default_factory=dict)
    blind_streak: Dict[str, int] = field(default_factory=dict)   # ticker -> consecutive orderbook failures
    consecutive_errors: int = 0
    # daily-summary counters (reset when the summary sends)
    cycles_today: int = 0
    placed_today: int = 0          # orders Kalshi ACCEPTED (refusals are rejected_today)
    rejected_today: int = 0        # orders Kalshi refused
    held_today: int = 0            # new-risk quotes the cash guard did not send
    cancelled_today: int = 0
    errors_today: int = 0
    last_markets_line: str = ""    # most recent per-market snapshot for the summary
    last_event_net: float = 0.0
    last_reject: str = ""          # latest refusal: status + Kalshi's reason
    # Shard-cash guard (see CASH_GUARD_*): why new-risk quotes are held (None
    # = clear), the reactive pause's end, and each listed ticker's shard.
    cash_guard: Optional[dict] = None
    cash_pause_until: float = 0.0
    shard_by_ticker: Dict[str, int] = field(default_factory=dict)
    # this cycle's placement outcome, for the "N mkts quoted" book line
    last_cycle_accepted: List[Quote] = field(default_factory=list)
    last_cycle_rejected: int = 0
    last_cycle_held: int = 0
    # Reward programs on the event (PROGRAM_SIZE_MULT): ticker -> windows,
    # the event they were read for, and when to read them again.
    program_windows: Dict[str, List[Tuple[float, float]]] = field(default_factory=dict)
    programs_event: str = ""
    programs_read_at: float = 0.0
    programs_next_read: float = 0.0


class TouchMarketMaker:
    # ---- horizon parameters -------------------------------------------------
    # The measurement window is the ONLY thing that differs between the monthly
    # and weekly one-touch bots, so it lives behind the hooks below rather than
    # in a forked copy of run_cycle(). Defaults ARE the monthly behaviour —
    # every one of them resolves to what this file did before the split —
    # and crypto_touch_mm_weekly.WeeklyTouchMarketMaker overrides them.
    window_label = "MTD"                  # tag in log/summary lines
    min_hours_left = MIN_HOURS_LEFT       # stop quoting this close to the end
    # Heartbeat location. Variants MUST write elsewhere: send_daily_digest.py
    # globs status_*.json here and would silently fold another fleet's bots
    # into the monthly digest (and price their events with monthly tickers).
    status_dir = STATUS_DIR
    # Per-fleet identity and risk limits. These are class attributes rather
    # than module globals so a variant can differ WITHOUT mutating this module
    # — two fleets sharing one interpreter (tests, tooling) must not be able to
    # retune each other's caps or hijack each other's order-id prefix.
    model_version = MODEL_VERSION
    client_order_prefix = CLIENT_ORDER_PREFIX
    poll_secs = POLL_SECS
    max_position = MAX_POSITION_CONTRACTS   # per market, either sign
    max_event = MAX_EVENT_CONTRACTS         # net across one event's strikes
    num_levels = NUM_LEVELS                 # ladder shape (see build_quotes)
    contracts_per_level = CONTRACTS_PER_LEVEL
    quote_offset_cents = QUOTE_OFFSET_CENTS
    level_spacing_cents = LEVEL_SPACING_CENTS
    # v2.6 risk rules — OFF here. The annual bot calls this class's refresh_vol
    # and the weekly touch bot inherits run_cycle; only MonthlyTouchMarketMaker
    # (the live monthly fleet's entrypoint) switches them on.
    vol_shrink_w = 1.0                       # 1.0 = raw estimator, no shrinkage
    ask_min_fair_cents = 0                   # 0 = sell at any fair
    max_event_risk_dollars = float("inf")    # per event and direction
    skew_max_cents = 0                       # 0 = no inventory skew
    skew_full_at = 1.0                       # net contracts at which skew saturates
    skew_edge_floor_cents = SKEW_EDGE_FLOOR_CENTS
    reduce_only_at = float("inf")            # |event net| beyond which we only reduce
    # Rule 5, the momentum stand-down: OFF here (0 days); the monthly class
    # switches it on.
    momentum_days = 0
    momentum_z_on = MOMENTUM_Z_ON
    momentum_z_off = MOMENTUM_Z_OFF
    # Shard-cash guard: ON for every fleet (the updown and annual bots place
    # through this class's place_with_side_cap); CMM_CASH_GUARD=0 disables.
    cash_guard_enabled = CASH_GUARD_ENABLED
    # The fleet-wide risk gate (crypto_risk, Jack 2026-11-30): the fleet this
    # bot publishes its exposure as (None = no publish and no gate: the weekly
    # touch variant and a bare TouchMarketMaker), and the status directories
    # the gate reads (None = the three live crypto fleets).
    risk_fleet: Optional[str] = None
    risk_status_dirs: Optional[List[str]] = None
    # Ladder size multiplier on markets with a live liquidity reward program
    # (PROGRAM_SIZE_MULT). 1.0 = off, and no program reads: the weekly, updown
    # and annual bots, which place through this class, keep their sizes.
    program_size_mult = 1.0
    # ... and that ladder as ONE rung at its top price (PROGRAM_TOP_RUNG): the
    # monthly class only, and only while program_size_mult is on.
    program_top_rung = False
    # One order of this many contracts a side while a market's program is live
    # (PROGRAM_SIDE_CONTRACTS). 0 = off: the weekly and updown fleets.
    program_side = 0
    # $ at risk an event and direction while a program on it is live, in place of the
    # normal limit (PROGRAM_EVENT_RISK_DOLLARS). 0 = off: one limit always.
    program_event_risk = 0.0
    # The fleet risk gate's $ a coin while one of this bot's programs is live
    # (PROGRAM_COIN_RISK_DOLLARS). 0 = off: the gate's own limit always.
    program_coin_risk = 0.0

    def status_extra(self) -> Dict[str, object]:
        """Extra fields merged into the heartbeat by variants."""
        return {}

    def window_start_utc(self, now_utc: datetime) -> datetime:
        return month_start_utc(now_utc)

    def window_end_utc(self, now_utc: datetime) -> datetime:
        return month_end_utc(now_utc)

    def skip_reason_for_fair(self, fair: int) -> Optional[str]:
        """Why we won't quote a strike at this fair, or None to quote it."""
        if fair >= SKIP_FAIR_ABOVE_CENTS:
            return f"fair={fair}c >= {SKIP_FAIR_ABOVE_CENTS}c (near touch)"
        return None

    def risk_rules_line(self) -> str:
        """Startup-banner description of the v2.6 risk rules as THIS class runs
        them (variants with per-tenor tables override it)."""
        rules_on = (self.vol_shrink_w < 1.0 or self.ask_min_fair_cents > 0
                    or self.max_event_risk_dollars < float("inf") or self.skew_max_cents > 0
                    or self.reduce_only_at < float("inf"))
        return (f"risk rules v2.6 {'ON' if rules_on else 'off'}: vol shrink w={self.vol_shrink_w:g} "
                f"toward long-run median, ask floor fair<{self.ask_min_fair_cents}c, "
                f"event risk cap ${self.max_event_risk_dollars:g}/direction, "
                f"skew +-{self.skew_max_cents}c full at {self.skew_full_at:g} net "
                f"(edge floor {self.skew_edge_floor_cents}c), reduce-only at +-{self.reduce_only_at:g} net")

    def __init__(self, cfg: MarketConfig, client: Optional[ExchangeClient], live: bool):
        self.cfg = cfg
        self.client = client
        self.live = live
        self.state = BotState()
        self.tag = f"[{cfg.key}]"
        self.alerter = Alerter(cfg.key, live)
        self._shutdown_done = False
        self._last_place_error: Optional[Exception] = None

    # ---- exchange wrappers (all writes gated on self.live) -----------------

    def place_order(self, q: Quote, now_ts: float) -> bool:
        """Send one post-only order. True when it is on the book (dry run:
        simulated); False when refused -- here by the price envelope, or by
        Kalshi, in which case _last_place_error holds the exchange's error."""
        self._last_place_error = None
        # last line of defense for the price envelope (see BID_MAX_CENTS):
        # nothing that buys a side above 90c reaches the exchange, whatever
        # built the quote
        if (q.book_side == "bid" and q.price_cents > BID_MAX_CENTS) or \
                (q.book_side != "bid" and q.price_cents < ASK_MIN_CENTS):
            log(f"{self.tag} ! envelope: NOT placing {q.book_side} {q.count}x "
                f"@ {q.price_cents}c on {q.ticker} (bids <= {BID_MAX_CENTS}c, "
                f"asks >= {ASK_MIN_CENTS}c)")
            return False
        client_order_id = f"{self.client_order_prefix}-{RUN_ID}-{uuid.uuid4().hex[:12]}"
        # Stamp expiration at SEND time, not cycle start: a slow placement
        # wave (dozens of orders x ~2s) would otherwise burn minutes of TTL
        # before late orders even reach the exchange.
        expiration_ts = int(time.time() + ORDER_TTL_SECS)
        if q.book_side == "bid":
            kwargs = dict(side="yes", action="buy", yes_price=q.price_cents)
        else:  # sell YES == buy NO at (100 - yes_price)
            kwargs = dict(side="no", action="buy", no_price=100 - q.price_cents)
        label = (f"{q.ticker} {q.book_side.upper():4s} {q.count}x @ {q.price_cents}c "
                 f"(as {kwargs['side']} {kwargs['action']} "
                 f"{kwargs.get('yes_price', kwargs.get('no_price'))}c)")
        if not self.live:
            oid = f"sim-{uuid.uuid4().hex[:12]}"
            self.state.sim_orders[oid] = {
                "order_id": oid, "ticker": q.ticker, "book_side": q.book_side,
                "yes_price": q.price_cents, "remaining_count": float(q.count),
                "status": "resting", "client_order_id": client_order_id,
                "expire_at": now_ts + ORDER_TTL_SECS,
            }
            self.state.order_ages[oid] = now_ts
            log(f"{self.tag} [DRY] place {label}")
            return True
        try:
            # exchange_index=-1: auto-route by ticker across exchange shards —
            # crypto events created since 2026-08-24 live on shard 2.
            resp = self.client.create_order(
                ticker=q.ticker, client_order_id=client_order_id,
                count=q.count, type="limit", post_only=True,
                expiration_ts=expiration_ts, exchange_index=-1, **kwargs)
            oid = (resp.get("order") or {}).get("order_id") or resp.get("order_id", "?")
            self.state.order_ages[oid] = now_ts
            self.state.ledger[oid] = {
                "order_id": oid, "ticker": q.ticker, "book_side": q.book_side,
                "yes_price": q.price_cents, "remaining_count": float(q.count),
                "status": "resting", "client_order_id": client_order_id,
                "_placed_at": now_ts, "_confirmed": False,
            }
            log(f"{self.tag} placed {label} -> {oid}")
            return True
        except HttpError as e:
            # Post-only orders that would cross are rejected — expected
            # occasionally. Kalshi's reason (the body) is logged with it: the
            # status alone hid a day of insufficient-balance 400s on 9/30.
            self._last_place_error = e
            self.state.rejected_today += 1
            self.state.last_reject = http_error_detail(e)
            log(f"{self.tag} ! place rejected ({self.state.last_reject}): {label}")
        except Exception as e:
            log(f"{self.tag} ! place failed ({e}): {label}")
        return False

    def cancel_order(self, order_id: str, ticker: Optional[str] = None) -> bool:
        """Returns True when the order is verifiably no longer resting."""
        if not self.live:
            self.state.sim_orders.pop(order_id, None)
            self.state.order_ages.pop(order_id, None)
            log(f"{self.tag} [DRY] cancel {order_id}")
            return True
        # Sharded cancel routing: without a market_ticker the DELETE lands on
        # shard 0 and 404s for shard-2 (crypto) orders — which the except
        # below would misread as "already gone" while the quote keeps resting
        # until TTL. Fall back to the ledger's ticker when the caller has none.
        ticker = ticker or (self.state.ledger.get(order_id) or {}).get("ticker")
        try:
            if ticker:
                self.client.cancel_order(order_id, exchange_index=-1,
                                         market_ticker=ticker)
            else:
                self.client.cancel_order(order_id)
            self.state.order_ages.pop(order_id, None)
            self.state.ledger.pop(order_id, None)
            log(f"{self.tag} cancelled {order_id}")
            return True
        except HttpError as e:
            if e.status in (404, 409):   # already cancelled / already filled
                self.state.order_ages.pop(order_id, None)
                self.state.ledger.pop(order_id, None)
                log(f"{self.tag} cancel {order_id}: already gone ({e.status})")
                return True
            log(f"{self.tag} ! cancel failed {order_id}: {e}")
            return False
        except Exception as e:
            log(f"{self.tag} ! cancel failed {order_id}: {e}")
            return False

    def _get_resting_orders(self, event_ticker: str) -> List[dict]:
        """All of this bot's resting orders on an event (live mode), paginated."""
        orders: List[dict] = []
        cursor = None
        for _page in range(20):
            resp = self.client.get_orders(event_ticker=event_ticker,
                                          status="resting", limit=200, cursor=cursor)
            batch = resp.get("orders") or []
            orders.extend(o for o in batch
                          if o.get("status") == "resting"
                          and str(o.get("client_order_id", "")).startswith(
                              self.client_order_prefix + "-"))
            cursor = resp.get("cursor")
            if not cursor or not batch:
                break
        return orders

    def _merge_ledger(self, exchange_orders: List[dict], now_ts: float) -> List[dict]:
        """Union of the exchange's view and our local ledger. Kalshi portfolio
        reads are eventually consistent: an order we placed seconds ago may be
        missing from get_orders, and trusting that read verbatim would make
        the reconcile place a duplicate ladder. Ledger entries the read hasn't
        confirmed yet count as resting during a grace window; past it they are
        verified once via get_order. Entries confirmed earlier but now absent
        are done (filled/cancelled/expired) and dropped."""
        merged = list(exchange_orders)
        seen_ids = {o.get("order_id") for o in exchange_orders}
        grace = 2 * self.poll_secs + 15
        for oid, entry in list(self.state.ledger.items()):
            if oid in seen_ids:
                entry["_confirmed"] = True
                continue
            if entry["_confirmed"] or now_ts >= entry["_placed_at"] + ORDER_TTL_SECS:
                # Was resting and vanished, or exchange TTL killed it: done.
                self.state.ledger.pop(oid, None)
                self.state.order_ages.pop(oid, None)
                continue
            if now_ts - entry["_placed_at"] <= grace:
                merged.append(entry)   # in-flight; read is lagging
                continue
            try:   # unconfirmed past grace: ask the exchange directly, once
                order = (self.client.get_order(oid) or {}).get("order") or {}
                if order.get("status") == "resting":
                    entry["_confirmed"] = True
                    merged.append(entry)
                else:
                    self.state.ledger.pop(oid, None)
                    self.state.order_ages.pop(oid, None)
            except HttpError as e:
                if e.status == 404:
                    self.state.ledger.pop(oid, None)
                    self.state.order_ages.pop(oid, None)
                else:
                    merged.append(entry)   # can't verify -> assume resting (safe)
            except Exception:
                merged.append(entry)
        return merged

    def fetch_resting_orders(self, now_ts: float) -> List[dict]:
        """Our resting orders on the current event (dry-run: the simulated book,
        with TTL expiry applied). Live view is the exchange read merged with
        the local ledger (see _merge_ledger)."""
        if not self.live:
            expired = [oid for oid, o in self.state.sim_orders.items()
                       if o.get("expire_at", 0) <= now_ts]
            for oid in expired:
                self.state.sim_orders.pop(oid, None)
                self.state.order_ages.pop(oid, None)
                log(f"{self.tag} [DRY] order {oid} TTL-expired")
            return list(self.state.sim_orders.values())
        return self._merge_ledger(self._get_resting_orders(self.state.event_ticker), now_ts)

    def cancel_all_bot_orders(self, include_prev_month: bool = False) -> int:
        """Cancel every resting order placed by this bot (any run) on the
        current event — and optionally the previous month's event, to cover
        kills that straddled a rollover. Returns count of orders cancelled."""
        if not self.live:
            n = len(self.state.sim_orders)
            self.state.sim_orders.clear()
            self.state.order_ages.clear()
            if n:
                log(f"{self.tag} [DRY] cancelled all {n} simulated orders")
            return n
        events = [self.state.event_ticker]
        if include_prev_month:
            events.append(prev_event_ticker_for(self.cfg, datetime.now(timezone.utc)))
        n = 0
        for i, ev in enumerate(events):
            if not ev:
                continue
            try:
                orders = self._get_resting_orders(ev)
                if i == 0:  # current event: include in-flight ledger orders too
                    orders = self._merge_ledger(orders, time.time())
                for o in orders:
                    if self.cancel_order(o["order_id"], o.get("ticker")):
                        n += 1
            except Exception as e:
                log(f"{self.tag} ! cancel-all sweep of {ev} failed: {e}")
        return n

    def fetch_positions(self) -> Dict[str, float]:
        """ticker -> signed YES position for the current event. Raises DataError
        on failure so the cycle counts as errored (fail safe, never quote blind)."""
        try:
            resp = self.client.get_positions(event_ticker=self.state.event_ticker, limit=200)
        except Exception as e:
            raise DataError(f"get_positions failed: {e}")
        positions = {}
        for p in (resp.get("market_positions") or resp.get("positions") or []):
            pos = p.get("position")
            if pos is not None and p.get("ticker"):
                positions[p["ticker"]] = float(pos)
        return positions

    # ---- data refresh -------------------------------------------------------

    def refresh_vol(self, now_ts: float, now_utc: datetime) -> None:
        if self.state.sigma_daily and now_ts - self.state.vol_fetched_at < VOL_REFRESH_SECS:
            return
        candles = fetch_ohlc(self.cfg, 1440)
        closes = [c for _ts, c, _h, _l in candles]
        # The last candle is the in-progress UTC day: its partial return would
        # get the heaviest EWMA weight and bias vol low, so drop it from the
        # returns (the candle itself still counts for month-to-date extremes).
        today_utc_ts = int(now_utc.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
        if candles and candles[-1][0] >= today_utc_ts:
            closes = closes[:-1]
        sigma, raw, med = shrunk_daily_vol(closes, self.vol_shrink_w)
        if not (0.001 <= sigma <= 0.5):
            raise DataError(f"daily vol {sigma:.4f} outside sanity range")
        self.state.daily_candles = candles
        self.state.sigma_daily = sigma
        self.state.sigma_raw = raw
        self.state.sigma_median = med
        self.state.vol_fetched_at = now_ts
        shrink = (f"; raw {raw:.4f}, long-run median {med:.4f}, shrink w={self.vol_shrink_w:g}"
                  if med is not None else
                  (f"; no shrinkage ({len(closes)} closes < {VOL_MEDIAN_MIN_HISTORY} history)"
                   if self.vol_shrink_w < 1.0 else ""))
        log(f"{self.tag} vol refreshed: sigma_daily={sigma:.4f} "
            f"({sigma * math.sqrt(365):.1%} annualized), {len(candles)} daily candles{shrink}")

    def update_momentum(self, price: float, now_ts: float) -> None:
        """Rule 5: this cycle's momentum z (raw daily sigma; the shrunk one if
        no raw) and whether the stand-down is on. Logs and counts an alert
        (not emailed) each time it turns on or off."""
        if self.momentum_days <= 0:
            return
        s = self.state
        z = momentum_z(price, s.daily_candles, s.sigma_raw or s.sigma_daily, now_ts,
                       self.momentum_days)
        was = s.momentum_on
        s.momentum_z = z
        s.momentum_on = momentum_standdown(z, self.cfg.direction, was,
                                           self.momentum_z_on, self.momentum_z_off)
        if s.momentum_on != was:
            way = "down" if self.cfg.direction == "min" else "up"
            self.alerter.alert(
                "momentum",
                (f"momentum stand-down ON: {self.momentum_days}-day move z={z:+.2f} "
                 f"({way}, toward the strikes) is past {self.momentum_z_on:g}; no asks"
                 if s.momentum_on else
                 f"momentum stand-down OFF: {self.momentum_days}-day move z={z:+.2f} eased "
                 f"inside {self.momentum_z_off:g}; asks back"),
                key=s.event_ticker, urgent=False)

    def refresh_mtd_extreme(self, now_utc: datetime) -> None:
        """Month-to-date extreme from hourly candles (refetched at most every
        MTD_REFRESH_SECS — Kraken rate limits per IP and the whole fleet
        shares one), plus daily candles and the session extreme, accumulated
        in state so spikes seen once are never forgotten. Failures degrade
        gracefully — the accumulated value stands."""
        start_ts = self.window_start_utc(now_utc).timestamp()
        candidates = [self.state.mtd_extreme, self.state.session_extreme]
        now_ts = now_utc.timestamp()
        if now_ts - self.state.mtd_hourly_at >= MTD_REFRESH_SECS:
            try:
                hourly = fetch_ohlc(self.cfg, 60)
                candidates.append(candles_extreme(hourly, start_ts, 3600, self.cfg.direction))
                self.state.mtd_hourly_at = now_ts
            except Exception as e:
                log(f"{self.tag} ! hourly MTD refresh failed ({e}); using accumulated extreme")
        candidates.append(candles_extreme(self.state.daily_candles, start_ts, 86400,
                                          self.cfg.direction))
        vals = [v for v in candidates if v is not None]
        if vals:
            self.state.mtd_extreme = max(vals) if self.cfg.direction == "max" else min(vals)

    def maybe_rollover(self, now_utc: datetime) -> None:
        ticker = event_ticker_for(self.cfg, now_utc)
        if ticker != self.state.event_ticker:
            if self.state.event_ticker:
                log(f"{self.tag} month rollover: {self.state.event_ticker} -> {ticker}; "
                    f"cancelling old-event orders")
                self.cancel_all_bot_orders()
            self.state.event_ticker = ticker
            self.state.session_extreme = None
            self.state.mtd_extreme = None
            self.state.blind_streak.clear()
            log(f"{self.tag} trading event {ticker}")
            self.alerter.alert("rollover", f"now trading {ticker}", key=ticker, urgent=False)

    # ---- reward-program size (PROGRAM_SIZE_MULT, PROGRAM_SIDE_CONTRACTS) -----

    def program_sizing(self) -> bool:
        """Does this bot size by reward programs at all?"""
        return (self.program_size_mult != 1.0 or self.program_side > 0
                or self.program_event_risk > 0 or self.program_coin_risk > 0)

    def program_events(self) -> List[str]:
        """The events whose programs are read."""
        return [self.state.event_ticker] if self.state.event_ticker else []

    def side_sized(self, ticker: str, now_ts: float) -> bool:
        """Is this market at the fixed program size (PROGRAM_SIDE_CONTRACTS) now?"""
        return (self.program_side > 0
                and in_program(self.state.program_windows, ticker, now_ts))

    def event_risk_limit(self, normal: float, tickers, now_ts: float) -> float:
        """The event's $-at-risk limit a direction now: program_event_risk while a
        program is live on any of `tickers` (the event's quotable markets), else
        `normal`."""
        if self.program_event_risk > 0 and any(
                in_program(self.state.program_windows, t, now_ts) for t in tickers):
            return self.program_event_risk
        return normal

    def coin_risk_limit(self, now_ts: float) -> float:
        """The risk gate's reward-time $ a coin now, 0 when the normal one holds."""
        if self.program_coin_risk > 0 and self.program_markets_live(now_ts) > 0:
            return self.program_coin_risk
        return 0.0

    def market_cap(self, ticker: str, now_ts: float) -> float:
        """The per-market position cap now: never under the fixed program size."""
        cap = self.max_position * self.market_cap_mult(ticker, now_ts)
        return max(cap, float(self.program_side)) if self.side_sized(ticker, now_ts) else cap

    def refresh_programs(self, now_ts: float) -> None:
        """Re-read the event's reward programs every PROGRAM_REFRESH_SECS (and
        at once on a new event). A failed read keeps the windows already read
        for this event -- a window is judged against the clock every cycle, so
        a live program stays sized until its end -- retries after
        PROGRAM_RETRY_SECS, and never raises: without a read the ladder is
        simply the normal size."""
        if not self.program_sizing() or self.client is None:
            return
        s = self.state
        events = self.program_events()
        ev = ",".join(events)
        if not ev or (ev == s.programs_event and now_ts < s.programs_next_read):
            return
        try:
            programs: List[dict] = []
            for event_ticker in events:
                cursor = None
                for _ in range(PROGRAM_MAX_PAGES):
                    params = {"event_ticker": event_ticker, "status": "all", "limit": 1000}
                    if cursor:
                        params["cursor"] = cursor
                    js = self.client.get("/incentive_programs", params) or {}
                    programs += js.get("incentive_programs") or []
                    cursor = js.get("next_cursor") or js.get("cursor")
                    if not cursor:
                        break
        except Exception as e:
            if ev != s.programs_event:      # never carry another event's windows
                s.program_windows = {}
                s.programs_event = ev
            s.programs_next_read = now_ts + PROGRAM_RETRY_SECS
            log(f"{self.tag} ! reward programs read failed for {ev} ({e}); "
                f"retrying in {PROGRAM_RETRY_SECS}s")
            return
        windows = program_windows(programs)
        if windows != s.program_windows or ev != s.programs_event:
            live = sum(1 for t in windows if in_program(windows, t, now_ts))
            ends = [e for w in windows.values() for _s, e in w if e > now_ts]
            starts = [st for w in windows.values() for st, _e in w if st > now_ts]
            log(f"{self.tag} reward programs on {ev}: {len(windows)} market(s) listed, "
                f"{live} live now"
                + (f", next start {datetime.fromtimestamp(min(starts), timezone.utc):%m-%d %H:%MZ}"
                   if starts else "")
                + (f", last end {datetime.fromtimestamp(max(ends), timezone.utc):%m-%d %H:%MZ}"
                   if ends else "")
                + (f"; one {self.program_side}-lot a side on a market while its program is live"
                   if self.program_side > 0 else
                   f"; ladder x{self.program_size_mult:g} on a market while its program is live"))
        s.program_windows = windows
        s.programs_event = ev
        s.programs_read_at = now_ts
        s.programs_next_read = now_ts + PROGRAM_REFRESH_SECS

    def level_size(self, ticker: str, now_ts: float) -> int:
        """Contracts per ladder level on this market: contracts_per_level, x
        program_size_mult (rounded up) while one of its liquidity programs is
        live."""
        if (self.program_size_mult != 1.0
                and in_program(self.state.program_windows, ticker, now_ts)):
            return int(math.ceil(self.contracts_per_level * self.program_size_mult - 1e-9))
        return self.contracts_per_level

    def ladder_shape(self, ticker: str, now_ts: float) -> Tuple[int, int]:
        """(levels, contracts a level) of this market's ladder: num_levels x
        level_size -- or, while its liquidity program is live and
        program_top_rung is on, ONE rung of num_levels x level_size at the
        ladder's top price (3 x 20 -> 1 x 60), and ONE rung of program_side
        where the fixed size is on (PROGRAM_SIDE_CONTRACTS)."""
        if self.side_sized(ticker, now_ts):
            return 1, self.program_side
        cpl = self.level_size(ticker, now_ts)
        if (self.program_top_rung and self.program_size_mult != 1.0
                and in_program(self.state.program_windows, ticker, now_ts)):
            return 1, self.num_levels * cpl
        return self.num_levels, cpl

    def ladder_total(self, ticker: str, now_ts: float) -> int:
        """Contracts a side of this market's whole ladder."""
        levels, cpl = self.ladder_shape(ticker, now_ts)
        return levels * cpl

    def later_wants(self, later: Sequence[Tuple[str, int]], now_ts: float, ask_floor: float,
                    offset_cents: int, no_asks: bool = False):
        """(bids, asks): the (dollars of risk a contract, ladder) of each later
        (ticker, fair) that can quote that side -- what fair_share_contracts
        keeps room for. A bid needs fair - offset at 1c or more, an ask a fair at
        its floor."""
        buys = [(f / 100.0, self.ladder_total(t, now_ts)) for t, f in later if f - offset_cents >= 1]
        sells = ([] if no_asks else
                 [((100 - f) / 100.0, self.ladder_total(t, now_ts)) for t, f in later if f >= ask_floor])
        return buys, sells

    def program_markets_live(self, now_ts: float) -> int:
        w = self.state.program_windows
        return sum(1 for t in w if in_program(w, t, now_ts))

    # The caps follow the ladder (Jack 2026-12-01: "raise these commensurately
    # by 2.5x"): the per-market cap on a market while its program is live, and
    # the event cap, the $-at-risk cap, inventory skew, reduce-only and the
    # fleet risk gate's limits (this bot's gate only) while any of the event's
    # programs is live. Positions
    # past the 1x caps when the program ends quote reduce-only until they
    # shrink back under them, like any market over its cap.

    def market_cap_mult(self, ticker: str, now_ts: float) -> float:
        if (self.program_size_mult != 1.0
                and in_program(self.state.program_windows, ticker, now_ts)):
            return self.program_size_mult
        return 1.0

    def event_cap_mult(self, now_ts: float) -> float:
        if self.program_size_mult != 1.0 and self.program_markets_live(now_ts) > 0:
            return self.program_size_mult
        return 1.0

    def active_markets(self) -> List[dict]:
        resp = self.client.get_event(self.state.event_ticker)
        event = resp.get("event") or resp
        markets = event.get("markets") or resp.get("markets") or []
        return [m for m in markets if m.get("status") in ("active", "open")]

    # ---- the fleet-wide risk gate (crypto_risk, Jack 2026-11-30) -------------

    def status_path(self) -> str:
        return os.path.join(self.status_dir, f"status_{self.cfg.key}.json")

    def _risk_fail(self, where: str, e: Exception) -> None:
        """A gate or publish bug never stops quoting: log it (ASCII), alert
        quietly, and quote this cycle as if the gate were off."""
        msg = f"{type(e).__name__}: {e}".encode("ascii", "replace").decode("ascii")
        log(f"{self.tag} ! risk gate {where} failed ({msg}); quoting as if the gate were off")
        try:
            self.alerter.alert("risk_gate", f"risk gate {where} failed: {msg}", key=where,
                               urgent=False)
        except Exception:
            pass

    def risk_prepare(self, legs, unpriced: List[str], spot: float, now_utc: datetime,
                     limit_mult: float = 1.0):
        """Publish this cycle's exposure (state.risk_block, written into the
        status file) and build the gate from every crypto bot's published
        numbers, this bot's own replaced by this cycle's. None when the gate
        is off, or on any failure (logged; quoting goes on as if off)."""
        if not self.risk_fleet:
            return None
        try:
            beta = crypto_risk.coin_beta(self.cfg.asset)
            expo = crypto_risk.exposure(legs, spot, beta)
            coin_limit = self.coin_risk_limit(now_utc.timestamp())
            block = crypto_risk.publish_block(self.cfg.asset, self.risk_fleet, spot, beta, expo,
                                              len(legs), unpriced, now_utc, coin_limit)
            self.state.risk_block = block
        except Exception as e:
            self._risk_fail("publish", e)
            return None
        if crypto_risk.mode() == "off":
            return None
        try:
            view = crypto_risk.fleet_view(self.risk_status_dirs, now_utc,
                                          replace=(self.status_path(), block))
            gate = crypto_risk.Gate(self.cfg.asset, view, beta, limit_mult=limit_mult,
                                    coin_limit=coin_limit)
            line = gate.summary(view)
            if line:
                log(f"{self.tag} {line}")
            if view["stale"]:
                self.alerter.alert(
                    "risk_stale", "risk gate: stale crypto bot status "
                    + ", ".join(f"{n} {a / 60:.0f} min" for n, a in view["stale"][:5]),
                    key="stale", urgent=False)
            return gate
        except Exception as e:
            self._risk_fail("view", e)
            return None

    def risk_apply(self, gate, fn, spot: float, pos: float, room_buy: float, room_sell: float,
                   ticker: str, notes: List[str]) -> Tuple[float, float]:
        """One market's buy / sell room after the gate (unchanged with no
        gate, an unpriceable market, or in dry mode, where notes say what on
        would have cut)."""
        if gate is None or fn is None:
            return room_buy, room_sell
        try:
            rb, rs, more = gate.apply(fn, spot, pos, room_buy, room_sell, ticker)
            notes.extend(more)
            return rb, rs
        except Exception as e:
            self._risk_fail("apply", e)
            return room_buy, room_sell

    def risk_commit(self, gate, fn, spot: float, bought: float, sold: float) -> None:
        """Spend the gate's room on what this market quoted (every mode), so
        later markets see less."""
        if gate is None or fn is None:
            return
        try:
            gate.commit(fn, spot, "buy", bought)
            gate.commit(fn, spot, "sell", sold)
        except Exception as e:
            self._risk_fail("commit", e)

    def monthly_risk(self, markets: List[dict], positions: Dict[str, float], spot: float,
                     sigma: float, extreme: Optional[float], now_utc: datetime,
                     limit_mult: float = 1.0):
        """(ticker -> price fn, gate) for the one-touch event: every listed
        market priced with this bot's model and its month-to-date extreme,
        the held ones published as this bot's exposure. ({}, None) for a bot
        with no risk_fleet (the weekly touch variant)."""
        if not self.risk_fleet:
            return {}, None
        kind = "touch_max" if self.cfg.direction == "max" else "touch_min"
        fns: Dict[str, object] = {}
        legs, unpriced = [], []
        try:
            for m in markets:
                t = m.get("ticker")
                if not t:
                    continue
                fn, why = crypto_risk.leg_fn(m, kind, spot, sigma, now_utc, extreme)
                fns[t] = fn
                pos = positions.get(t, 0.0)
                if abs(pos) >= 0.01:
                    if fn is not None:
                        legs.append((fn, pos))
                    elif why not in ("settled", "touched", "expired"):
                        unpriced.append(f"{t} ({why})")
        except Exception as e:
            self._risk_fail("pricing", e)
            return {}, None
        return fns, self.risk_prepare(legs, unpriced, spot, now_utc, limit_mult)

    # ---- one polling cycle --------------------------------------------------

    def run_cycle(self) -> None:
        now_utc = datetime.now(timezone.utc)
        now_ts = now_utc.timestamp()
        d = self.cfg.direction

        self.maybe_rollover(now_utc)
        self.refresh_programs(now_ts)

        price = fetch_live_price(self.cfg, self.state.live_price)
        self.state.live_price = price
        if self.state.session_extreme is None:
            self.state.session_extreme = price
        else:
            self.state.session_extreme = (max if d == "max" else min)(
                self.state.session_extreme, price)
        self.refresh_vol(now_ts, now_utc)
        self.refresh_mtd_extreme(now_utc)
        self.update_momentum(price, now_ts)      # rule 5 (monthly class only)
        sigma = self.state.sigma_daily
        mtd = self.state.mtd_extreme

        end_utc = self.window_end_utc(now_utc)
        hours_left = (end_utc - now_utc).total_seconds() / 3600.0
        if hours_left < self.min_hours_left:
            log(f"{self.tag} <{self.min_hours_left}h left in measurement window; standing down")
            self.cancel_all_bot_orders()
            return

        try:
            markets = self.active_markets()
        except HttpError as e:
            if e.status == 404:
                log(f"{self.tag} event {self.state.event_ticker} not listed yet (404); waiting")
                return
            raise
        if not markets:
            log(f"{self.tag} no active markets on {self.state.event_ticker}")
            return
        self.note_market_shards(markets)

        positions = self.fetch_positions()   # raises DataError on failure (fail safe)
        event_net = sum(positions.values())
        self.state.last_event_net = event_net
        # x program_size_mult while the event's reward program is live.
        ev_mult = self.event_cap_mult(now_ts)
        max_event = self.max_event * ev_mult
        max_event_risk = self.max_event_risk_dollars * ev_mult
        skew_full_at = self.skew_full_at * ev_mult
        reduce_only_at = self.reduce_only_at * ev_mult
        # Room left before the aggregate event cap, assuming every ladder fills.
        event_room_buy = max_event - event_net
        event_room_sell = max_event + event_net

        # Our resting orders, fetched up front so each market's book can be
        # netted of our own size (join-don't-lead needs the EXTERNAL best).
        resting = self.fetch_resting_orders(now_ts)
        own_by_ticker: Dict[str, List[Tuple[str, int, float]]] = {}
        for o in resting:
            parsed = order_yes_book_cents(o)
            if parsed is not None:
                own_by_ticker.setdefault(o.get("ticker", ""), []).append(
                    (parsed[0], parsed[1], order_remaining(o)))

        # Price all markets first, then allocate the event budget near-money-first.
        priced = []
        wl = self.window_label
        summary = [f"{self.tag} {self.cfg.asset}=${price:,.2f} dir={d} sigma={sigma:.4f} "
                   f"T={hours_left / 24:.1f}d {wl}{'high' if d == 'max' else 'low'}="
                   f"${mtd:,.2f} event={self.state.event_ticker} "
                   f"net={event_net:+.0f}" if mtd is not None else
                   f"{self.tag} {self.cfg.asset}=${price:,.2f} dir={d} sigma={sigma:.4f} "
                   f"T={hours_left / 24:.1f}d {wl}=? event={self.state.event_ticker}"]
        for m in markets:
            ticker = m["ticker"]
            strike = market_strike(m, d)
            if strike is None:
                log(f"{self.tag} ! {ticker} strike/strike_type mismatch for dir={d}; skipping")
                continue
            exp = parse_iso_utc(m.get("expected_expiration_time", "")) or end_utc
            t_days = max(0.0, (exp - now_utc).total_seconds() / 86400.0)

            if breached(strike, mtd, d):
                summary.append(f"  {ticker} strike={strike:g}: {wl} extreme {mtd:,.2f} crossed "
                               f"strike; likely touched -> not quoting")
                continue

            fair = fair_value_cents(price, strike, sigma, t_days, d)
            skip = self.skip_reason_for_fair(fair)
            if skip:
                summary.append(f"  {ticker} strike={strike:g}: {skip} -> not quoting")
                continue
            priced.append((abs(fair - 50), ticker, strike, fair))

        # The fleet-wide risk gate (crypto_risk): this bot's exposure
        # published, and this cycle's room under the fleet's loss limits.
        ordered = sorted(priced)
        # The event's $ at risk a direction: its own limit while a reward program is live.
        normal_risk = max_event_risk
        max_event_risk = self.event_risk_limit(
            normal_risk, [t for _m, t, _s, _f in ordered], now_ts)
        # The fixed program size (PROGRAM_SIDE_CONTRACTS): the event cap holds it on
        # every program market.
        n_side = sum(1 for _m, t, _s, _f in ordered if self.side_sized(t, now_ts))
        if n_side:
            more = max(0.0, self.program_side * n_side - max_event)
            max_event += more
            event_room_buy += more
            event_room_sell += more
        risk_fns, gate = self.monthly_risk(markets, positions, price, sigma, mtd, now_utc,
                                           limit_mult=ev_mult)
        desired: List[Quote] = []
        blind: Set[str] = set()
        remaining_markets = len(priced)
        # v2.6 rule 3: dollars at risk on the event right now, per direction.
        fairs_now = {t: f for _m, t, _s, f in priced}
        risk_short, risk_long = event_risk_dollars(positions, fairs_now)
        self.state.risk_short, self.state.risk_long = risk_short, risk_long
        summary[0] += (f" risk short/long ${risk_short:.0f}/${risk_long:.0f}"
                       + (f" sigma_raw={self.state.sigma_raw:.4f} sigma_med={self.state.sigma_median:.4f}"
                          if self.state.sigma_median is not None else ""))
        if self.momentum_days > 0:
            mz = self.state.momentum_z
            summary[0] += (f" mom{self.momentum_days}d z={mz:+.2f}" if mz is not None
                           else f" mom{self.momentum_days}d z=?")
            if self.state.momentum_on:
                summary[0] += " MOMENTUM STAND-DOWN: no asks"
        if ev_mult != 1.0:
            summary[0] += (f" [program caps x{ev_mult:g}: event {max_event:g}, "
                           f"risk ${max_event_risk:g}/direction, skew full at {skew_full_at:g}, "
                           f"reduce-only at {reduce_only_at:g}, gate limits x{ev_mult:g}]")
        if max_event_risk != normal_risk:       # crypto_caps reads this
            summary[0] += f" [reward-time risk limit ${max_event_risk:g}, normal ${normal_risk:g}]"
        if n_side:
            summary[0] += (f" [program size {self.program_side} a side on {n_side} market(s): "
                           f"event cap {max_event:g}, risk ${max_event_risk:g}/direction shared]")
        for i_mkt, (_moneyness, ticker, strike, fair) in enumerate(ordered):
            # Even split of the event budget over the markets not yet quoted
            # (near-money first); shares a skipped market doesn't use roll
            # forward automatically since the budget is only drawn on quoting.
            share_buy = event_room_buy / remaining_markets if remaining_markets > 0 else 0.0
            share_sell = event_room_sell / remaining_markets if remaining_markets > 0 else 0.0
            remaining_markets -= 1
            if self.side_sized(ticker, now_ts):
                share_buy = max(share_buy, min(self.program_side, event_room_buy))
                share_sell = max(share_sell, min(self.program_side, event_room_sell))
            try:
                yes_levels, no_levels = orderbook_levels(
                    self.client.get_orderbook(ticker=ticker))
                best_bid, best_ask = external_best(yes_levels, no_levels,
                                                   own_by_ticker.get(ticker, []))
                self.state.blind_streak.pop(ticker, None)
            except Exception as e:
                streak = self.state.blind_streak.get(ticker, 0) + 1
                self.state.blind_streak[ticker] = streak
                if streak <= BLIND_PRESERVE_CYCLES:
                    blind.add(ticker)   # keep existing quotes, place nothing new
                    log(f"{self.tag} ! orderbook fetch failed for {ticker} ({e}); "
                        f"blind cycle {streak}/{BLIND_PRESERVE_CYCLES}, preserving quotes")
                else:
                    log(f"{self.tag} ! orderbook blind on {ticker} for {streak} cycles; "
                        f"cancelling its quotes")
                continue

            if (best_bid is not None and best_bid >= BOOK_DIVERGENCE_BID
                    and fair <= best_bid - BOOK_DIVERGENCE_GAP):
                summary.append(f"  {ticker} strike={strike:g}: book bid {best_bid}c vs "
                               f"fair {fair}c — suspected touch we can't see -> not quoting")
                self.alerter.alert("divergence", f"{ticker} book bid {best_bid}c vs our fair "
                                   f"{fair}c; suspected unseen touch, stood down", key=ticker)
                continue

            if best_bid is not None and best_ask is not None:
                mid = (best_bid + best_ask) / 2.0
                if abs(fair - mid) > MAX_FAIR_DIVERGENCE_CENTS:
                    summary.append(f"  {ticker} strike={strike:g}: fair={fair}c vs book mid "
                                   f"{mid:.0f}c — model/market disagree by >"
                                   f"{MAX_FAIR_DIVERGENCE_CENTS}c -> not quoting")
                    self.alerter.alert("model_divergence",
                                       f"{ticker} fair {fair}c vs book mid {mid:.0f}c; "
                                       f"standing down", key=ticker, urgent=False)
                    continue

            pos = positions.get(ticker, 0.0)
            max_position = self.market_cap(ticker, now_ts)
            room_buy = min(max_position - pos, share_buy)
            room_sell = min(max_position + pos, share_sell)
            notes: List[str] = []
            # v2.6 rule 3: dollars-at-risk cap per event and direction (valued
            # at fair; a whole ladder is assumed to fill, like the contract caps).
            short_unit = (100 - fair) / 100.0
            long_unit = fair / 100.0
            risk_sell = risk_room_contracts(risk_short, max_event_risk, short_unit)
            risk_buy = risk_room_contracts(risk_long, max_event_risk, long_unit)
            if n_side:      # shared over the strikes still to come (fair_share_contracts)
                later_buy, later_sell = self.later_wants(
                    [(t, f) for _m, t, _s, f in ordered[i_mkt + 1:]], now_ts,
                    0 if self.state.momentum_on else self.ask_min_fair_cents,
                    self.quote_offset_cents, no_asks=self.state.momentum_on)
                want = self.ladder_total(ticker, now_ts)
                risk_sell = min(risk_sell, fair_share_contracts(
                    max_event_risk - risk_short, short_unit, want, later_sell))
                risk_buy = min(risk_buy, fair_share_contracts(
                    max_event_risk - risk_long, long_unit, want, later_buy))
            if risk_sell < room_sell:
                room_sell = risk_sell
                notes.append(f"risk cap sell room {risk_sell:.0f}")
            if risk_buy < room_buy:
                room_buy = risk_buy
                notes.append(f"risk cap buy room {risk_buy:.0f}")
            # v2.6 rule 4: inventory skew + reduce-only well before the cap.
            fair_bid, fair_ask = skewed_fairs(fair, event_net, self.skew_max_cents,
                                              skew_full_at, self.quote_offset_cents,
                                              self.skew_edge_floor_cents)
            if (fair_bid, fair_ask) != (fair, fair):
                notes.append(f"skew bid/ask fair {fair_bid}/{fair_ask}c")
            if event_net >= reduce_only_at:
                room_buy = 0.0
                notes.append("reduce-only (long)")
            elif event_net <= -reduce_only_at:
                room_sell = 0.0
                notes.append("reduce-only (short)")
            # v2.6 rule 2: never sell cheap tails (bids still quote).
            if fair < self.ask_min_fair_cents:
                room_sell = 0.0
                notes.append(f"ask floor (fair<{self.ask_min_fair_cents}c)")
            # Rule 5: no touches sold into a move toward the strikes (bids still quote).
            if self.state.momentum_on and room_sell > 0:
                room_sell = 0.0
                notes.append("momentum stand-down")
            # The fleet-wide risk gate: never past the fleet's loss limits.
            room_buy, room_sell = self.risk_apply(gate, risk_fns.get(ticker), price, pos,
                                                  room_buy, room_sell, ticker, notes)
            # Reward program live on this market: the bigger ladder, all of it
            # on its top rung (PROGRAM_TOP_RUNG), or x2.5 a rung at the same prices.
            levels, cpl = self.ladder_shape(ticker, now_ts)
            if self.side_sized(ticker, now_ts):
                notes.append(f"program size {cpl}")
            elif cpl != self.contracts_per_level:
                notes.append(f"program x{self.program_size_mult:g}: "
                             + (f"{cpl} on the top rung" if levels < self.num_levels
                                else f"{cpl}/level"))
            quotes = ([q for q in build_quotes(ticker, fair_bid, best_bid, best_ask, room_buy, 0.0,
                                               levels, cpl,
                                               self.quote_offset_cents, self.level_spacing_cents)
                       if q.book_side == "bid"]
                      + [q for q in build_quotes(ticker, fair_ask, best_bid, best_ask, 0.0, room_sell,
                                                 levels, cpl,
                                                 self.quote_offset_cents, self.level_spacing_cents)
                         if q.book_side == "ask"])
            desired.extend(quotes)
            n_bid = sum(q.count for q in quotes if q.book_side == "bid")
            n_ask = sum(q.count for q in quotes if q.book_side == "ask")
            self.risk_commit(gate, risk_fns.get(ticker), price, n_bid, n_ask)
            event_room_buy -= n_bid
            event_room_sell -= n_ask
            risk_long += n_bid * long_unit      # later strikes see this ladder's risk
            risk_short += n_ask * short_unit

            mkt = (f"ext {best_bid if best_bid is not None else '--'}/"
                   f"{best_ask if best_ask is not None else '--'}")
            our_bids = sorted((q.price_cents for q in quotes if q.book_side == "bid"), reverse=True)
            our_asks = sorted(q.price_cents for q in quotes if q.book_side == "ask")
            summary.append(f"  {ticker} strike={strike:g}: fair={fair}c {mkt} pos={pos:+.0f} "
                           f"bids={our_bids} asks={our_asks}"
                           + (f" [{'; '.join(notes)}]" if notes else ""))

        to_place, to_cancel = diff_orders(desired, resting, self.state.order_ages,
                                          now_ts, preserve_tickers=blind)

        for line in summary:
            log(line)
        log(f"{self.tag} orders: {len(resting)} resting, {len(to_cancel)} to cancel, "
            f"{len(to_place)} to place {'' if self.live else '[DRY RUN]'}")

        cancel_failures = 0
        cancelled_ids = set()
        ticker_by_oid = {o.get("order_id"): o.get("ticker") for o in resting}
        for oid in to_cancel:
            if self.cancel_order(oid, ticker_by_oid.get(oid)):
                self.state.cancelled_today += 1
                cancelled_ids.add(oid)
            else:
                cancel_failures += 1
        if cancel_failures:
            # A cancel we can't confirm is live risk; let the fail-safe machinery see it.
            raise DataError(f"{cancel_failures} cancel(s) failed")
        placed = self.place_with_side_cap(to_place, resting, cancelled_ids, now_ts, positions)
        self.state.placed_today += placed
        self.state.cycles_today += 1

        # Snapshot for the daily summary: what is ON the book, not what we tried.
        self.state.last_markets_line = (self.book_line(resting, cancelled_ids, len(markets))
                                        if markets else "no active markets")

    def write_status(self, now_utc: datetime) -> None:
        """Heartbeat for the fleet digest: current stats + the stored daily
        summary. Atomic write; failures are logged, never raised."""
        s = self.state
        cats: Dict[str, int] = {}
        for cat, _msg in self.alerter.today:
            cats[cat] = cats.get(cat, 0) + 1
        status = {
            "market": self.cfg.key,
            "mode": "LIVE" if self.live else "DRY",
            "pid": os.getpid(),   # restart tooling kills by PID, not cmdline match
            "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "event": s.event_ticker,
            "price": s.live_price,
            "sigma_daily": s.sigma_daily,
            "sigma_raw": s.sigma_raw,
            "sigma_median": s.sigma_median,
            "risk_short_dollars": s.risk_short,
            "risk_long_dollars": s.risk_long,
            "mtd_extreme": s.mtd_extreme,
            "net_position": s.last_event_net,
            "markets_line": s.last_markets_line,
            "cycles_today": s.cycles_today,
            "placed_today": s.placed_today,
            "rejected_today": s.rejected_today,
            "held_today": s.held_today,
            "last_reject": s.last_reject,
            "cash_guard": s.cash_guard,     # None, or why new-risk orders are held
            "cancelled_today": s.cancelled_today,
            "errors_today": s.errors_today,
            "alerts_today": cats,
            "summary_date": str(self.alerter.last_summary_date or ""),
            "summary_body": self.alerter.last_summary_body or "",
        }
        if self.program_sizing():
            status["program_side_contracts"] = self.program_side
            status["program_event_risk"] = self.program_event_risk
            status["program_coin_risk"] = self.program_coin_risk
            status["program_size_mult"] = self.program_size_mult
            status["program_top_rung"] = bool(self.program_top_rung)
            status["program_markets_live"] = self.program_markets_live(now_utc.timestamp())
            status["program_markets_listed"] = len(s.program_windows)
            status["program_caps_mult"] = self.event_cap_mult(now_utc.timestamp())
            status["programs_read_at"] = (datetime.fromtimestamp(s.programs_read_at, timezone.utc)
                                          .strftime("%Y-%m-%dT%H:%M:%SZ")
                                          if s.programs_read_at else None)
        if self.momentum_days > 0:
            status["momentum_days"] = self.momentum_days
            status["momentum_z"] = s.momentum_z
            status["momentum_standdown"] = s.momentum_on
        status.update(self.status_extra())
        if s.risk_block is not None:
            status["risk"] = s.risk_block
        try:
            path = os.path.join(self.status_dir, f"status_{self.cfg.key}.json")
            tmp = path + ".tmp"
            os.makedirs(self.status_dir, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(status, f)
            replace_retry(tmp, path)
        except Exception as e:
            log(f"{self.tag} ! status write failed: {e}")

    # ---- shard-cash guard (see CASH_GUARD_*) ---------------------------------

    def note_market_shards(self, markets: List[dict]) -> None:
        """Remember each listed market's exchange shard: the guard checks the
        cash of the shard an order lands on. Replaced on every fetch, so it
        only ever covers markets this cycle can quote."""
        shards: Dict[str, int] = {}
        for m in markets:
            try:
                shards[m["ticker"]] = int(m["exchange_index"])
            except (KeyError, TypeError, ValueError):
                continue
        self.state.shard_by_ticker = shards

    def shard_cash(self) -> Optional[Dict[int, float]]:
        """Cash per exchange shard, {index: dollars}, from GET
        /portfolio/balance's balance_breakdown. Shared by every crypto bot
        through the market-data file cache, so ~30 processes cost about two
        account reads a minute. None when the read fails or has no breakdown:
        the guard then fails OPEN (Kalshi still enforces collateral, and the
        reactive pause still works)."""
        cached = cache_get("balance", "shards", BALANCE_CACHE_SECS)
        if cached is not None:
            try:
                return {int(k): float(v) for k, v in cached.items()}
            except (AttributeError, TypeError, ValueError):
                pass
        try:
            resp = self.client.get_balance()
            out = {int(b["exchange_index"]): float(b["balance"])
                   for b in (resp.get("balance_breakdown") or [])}
        except Exception as e:
            log(f"{self.tag} ! shard balance read failed ({e}); cash guard skipped")
            return None
        if not out:
            return None
        cache_put("balance", "shards", {str(k): v for k, v in out.items()})
        return out

    def _set_cash_guard(self, kind: str, reason: str, now_ts: float) -> None:
        """Hold new-risk quotes. Logs and alerts (digest-only) only on the way
        IN; per-cycle detail rides the cycle's placement line."""
        g = self.state.cash_guard
        if g is None:
            log(f"{self.tag} ! CASH GUARD ON: {reason} -- holding new-risk orders "
                f"(reducing orders still go)")
            self.alerter.alert("shard_cash", reason, key="shard_cash", urgent=False,
                               now_ts=now_ts)
            since = now_ts
        else:
            since = g.get("since_ts", now_ts)
        self.state.cash_guard = {
            "kind": kind, "reason": reason, "since_ts": since,
            "since": datetime.fromtimestamp(since, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def _clear_cash_guard(self, why: str) -> None:
        if self.state.cash_guard is not None:
            log(f"{self.tag} cash guard OFF: {why}")
            self.state.cash_guard = None
        self.state.cash_pause_until = 0.0

    def cash_guard_hold(self, to_place: List[Quote], adds: List[bool],
                        now_ts: float) -> Optional[str]:
        """Why this cycle's new-risk quotes (adds[i] True) must not be sent,
        or None to send them. Holds through a reactive pause; otherwise
        compares each shard's cash with the collateral of the new-risk quotes
        bound for it. Live bots only; unknown shards and a failed balance read
        fail OPEN. A 'dry' guard clears once the cash covers the cycle; a
        'rejected' one waits for Kalshi to accept a new-risk order."""
        if not (self.live and self.cash_guard_enabled) or not any(adds):
            return None
        g = self.state.cash_guard
        if g is not None and now_ts < self.state.cash_pause_until:
            return g["reason"]
        need: Dict[int, float] = {}
        for q, add in zip(to_place, adds):
            shard = self.state.shard_by_ticker.get(q.ticker)
            if add and shard is not None:
                need[shard] = need.get(shard, 0.0) + quote_collateral_dollars(q)
        cash = self.shard_cash() if need else None
        if cash is None:
            return None
        short = [(s, cash[s], n) for s, n in sorted(need.items()) if s in cash and cash[s] < n]
        if short:
            s, have, n = short[0]
            reason = f"shard {s} cash ${have:,.2f} < ${n:,.2f} of new-risk orders"
            self._set_cash_guard("dry", reason, now_ts)
            return reason
        if g is not None and g.get("kind") == "dry":
            self._clear_cash_guard("shard cash covers this cycle's new-risk orders")
        return None

    def trip_cash_guard(self, q: Quote, err: Exception, now_ts: float) -> str:
        """Kalshi refused new-risk orders for cash: hold new-risk quotes --
        the rest of this wave included -- for CASH_GUARD_PAUSE_SECS."""
        self.state.cash_pause_until = now_ts + CASH_GUARD_PAUSE_SECS
        shard = self.state.shard_by_ticker.get(q.ticker)
        what = ("insufficient balance" if is_insufficient_balance(err) else
                f"{CASH_GUARD_REJECT_TRIP}+ refused, none accepted")
        reason = (f"Kalshi refused new-risk orders{f' on shard {shard}' if shard is not None else ''}"
                  f" ({what}): {http_error_detail(err, 120)}")
        self._set_cash_guard("rejected", reason, now_ts)
        return reason

    def book_line(self, resting: List[dict], cancelled_ids: Set[str],
                  n_markets: Optional[int] = None) -> str:
        """'7/8 mkts quoted (38 resting)': markets and orders actually ON the
        book after this cycle, i.e. the resting orders we kept plus the
        placements Kalshi accepted. Until 2026-10-01 this counted DESIRED
        quotes and read '8/8 mkts quoted (40 quotes)' through a day of 100%
        rejections."""
        live = [o.get("ticker") for o in resting if o.get("order_id") not in cancelled_ids]
        live += [q.ticker for q in self.state.last_cycle_accepted]
        s = self.state
        extra = ((f", {s.last_cycle_rejected} rejected" if s.last_cycle_rejected else "")
                 + (f", {s.last_cycle_held} held by cash guard" if s.last_cycle_held else ""))
        mkts = len(set(live))
        return (f"{mkts}{f'/{n_markets}' if n_markets is not None else ''} mkts quoted "
                f"({len(live)} resting{extra})")

    def place_with_side_cap(self, to_place: List[Quote], resting: List[dict],
                            cancelled_ids: Set[str], now_ts: float,
                            positions: Optional[Dict[str, float]] = None) -> int:
        """Place orders behind two unconditional backstops (beyond the ledger
        merge): a (market, side) never exceeds NUM_LEVELS x
        CONTRACTS_PER_LEVEL resting contracts, and a single price LEVEL on a
        market never exceeds CONTRACTS_PER_LEVEL -- the market's level_size,
        so x program_size_mult while its reward program is live, and the
        whole side (num_levels x that) when the program ladder is one top rung
        (ladder_shape). Returns
        orders Kalshi ACCEPTED (refusals count in rejected_today).

        Shard-cash guard: quotes that would add exposure (new_risk_flags over
        `positions`, ticker -> signed YES position) are held while
        cash_guard_hold() says their shard can't fund them, and a balance
        refusal mid-wave holds the rest of the wave."""
        side_totals: Dict[Tuple[str, str], float] = {}
        level_totals: Dict[Tuple[str, str, int], float] = {}
        for o in resting:
            if o.get("order_id") in cancelled_ids:
                continue
            parsed = order_yes_book_cents(o)
            if parsed is None:
                continue
            rem = order_remaining(o)
            skey = (o.get("ticker", ""), parsed[0])
            side_totals[skey] = side_totals.get(skey, 0.0) + rem
            lkey = (o.get("ticker", ""), parsed[0], parsed[1])
            level_totals[lkey] = level_totals.get(lkey, 0.0) + rem
        adds = new_risk_flags(to_place, resting, cancelled_ids, positions or {})
        hold = self.cash_guard_hold(to_place, adds, now_ts)
        guard_live = self.live and self.cash_guard_enabled
        placed = rejected = held = 0
        new_risk_refused = new_risk_accepted = 0
        accepted: List[Quote] = []
        for q, add in zip(to_place, adds):
            skey = (q.ticker, q.book_side)
            lkey = (q.ticker, q.book_side, q.price_cents)
            have_side = side_totals.get(skey, 0.0)
            have_level = level_totals.get(lkey, 0.0)
            level_cap = self.ladder_shape(q.ticker, now_ts)[1]
            cap = self.ladder_total(q.ticker, now_ts)
            if have_side + q.count > cap + 0.01:
                log(f"{self.tag} ! side cap: NOT placing {q.book_side} {q.count}x "
                    f"@ {q.price_cents}c on {q.ticker} ({have_side:.0f} already resting, "
                    f"cap {cap})")
                self.alerter.alert("side_cap", f"{q.ticker} {q.book_side}: placement "
                                   f"blocked at {have_side:.0f}/{cap} contracts",
                                   key=f"{q.ticker}-{q.book_side}", urgent=False)
                continue
            if have_level + q.count > level_cap + 0.01:
                log(f"{self.tag} ! level cap: NOT placing {q.book_side} {q.count}x "
                    f"@ {q.price_cents}c on {q.ticker} ({have_level:.0f} already at that "
                    f"level, cap {level_cap})")
                self.alerter.alert("level_cap", f"{q.ticker} {q.book_side}@{q.price_cents}c: "
                                   f"placement blocked at {have_level:.0f}/"
                                   f"{level_cap} contracts",
                                   key=f"{q.ticker}-{q.price_cents}", urgent=False)
                continue
            if add and hold:
                held += 1
                continue
            if self.place_order(q, now_ts):
                side_totals[skey] = have_side + q.count
                level_totals[lkey] = have_level + q.count
                placed += 1
                accepted.append(q)
                if add:
                    new_risk_accepted += 1
                    if self.state.cash_guard is not None:
                        self._clear_cash_guard("Kalshi accepted a new-risk order")
                continue
            err = self._last_place_error
            if err is None:       # refused locally (envelope) or a transport failure
                continue
            rejected += 1
            if not (add and guard_live):
                continue
            if is_insufficient_balance(err):
                hold = self.trip_cash_guard(q, err, now_ts)
            elif (getattr(err, "status", None) in (400, 422)
                  and "cross" not in str(getattr(err, "body", "") or "").lower()):
                # Unrecognized refusal: trip only on a burst with nothing
                # accepted (a post-only cross is an expected one-off).
                new_risk_refused += 1
                if new_risk_refused >= CASH_GUARD_REJECT_TRIP and new_risk_accepted == 0:
                    hold = self.trip_cash_guard(q, err, now_ts)
        self.state.held_today += held
        self.state.last_cycle_accepted = accepted
        self.state.last_cycle_rejected = rejected
        self.state.last_cycle_held = held
        if rejected or held:
            log(f"{self.tag} placement: {placed}/{len(to_place)} accepted, {rejected} rejected"
                + (f", {held} new-risk held ({hold})" if held else ""))
        return placed

    # ---- daily summary -------------------------------------------------------

    def build_daily_summary(self) -> str:
        s = self.state
        d = self.cfg.direction
        price = f"${s.live_price:,.2f}" if s.live_price is not None else "?"
        sigma = f"{s.sigma_daily * 100:.1f}%/d" if s.sigma_daily else "?"
        mtd = (f" {self.window_label}{'hi' if d == 'max' else 'lo'} ${s.mtd_extreme:,.2f}"
               if s.mtd_extreme is not None else "")
        alerts = self.alerter.today
        if alerts:
            cats: Dict[str, int] = {}
            for cat, _msg in alerts:
                cats[cat] = cats.get(cat, 0) + 1
            alert_str = " ".join(f"{c}x{n}" for c, n in sorted(cats.items()))
        else:
            alert_str = "none"
        # rej/held only when nonzero; send_daily_digest reads them (absent = 0)
        refused = ((f", rej {s.rejected_today}" if s.rejected_today else "")
                   + (f", held {s.held_today}" if s.held_today else ""))
        body = (f"{self.cfg.key} daily ({'LIVE' if self.live else 'DRY'}): "
                f"{self.cfg.asset} {price} vol {sigma}{mtd} | "
                f"{s.last_markets_line}, net pos {s.last_event_net:+.0f} | "
                f"cycles {s.cycles_today}, placed {s.placed_today}{refused}, "
                f"cxl {s.cancelled_today}, errs {s.errors_today} | alerts: {alert_str}"
                + (f" | CASH GUARD: {s.cash_guard['reason']}" if s.cash_guard else ""))
        s.cycles_today = s.placed_today = s.cancelled_today = s.errors_today = 0
        s.rejected_today = s.held_today = 0
        return body

    # ---- main loop ----------------------------------------------------------

    def startup_event_and_sweep(self) -> None:
        """Resolve the event we're trading and clear any leftovers from a prior
        run. Split out of run() so horizon variants (e.g. the weekly bot, whose
        event ticker is DISCOVERED rather than computed) can reuse this loop
        and its fail-safe machinery instead of forking it."""
        self.state.event_ticker = event_ticker_for(self.cfg, datetime.now(timezone.utc))
        if self.live:
            # Clean slate: remove our orders from any prior run, incl. across rollover.
            n = self.cancel_all_bot_orders(include_prev_month=True)
            log(f"{self.tag} startup: cancelled {n} leftover bot orders")

    def poll_interval(self) -> float:
        """Seconds to sleep between cycles (before error backoff). Overridable:
        the weekly bot idles slowly while no event is listed."""
        return self.poll_secs

    def shutdown_cancel(self) -> None:
        """Idempotent final cancel — called from finally, signals, and atexit."""
        if self._shutdown_done or not self.live:
            return
        self._shutdown_done = True
        try:
            n = self.cancel_all_bot_orders(include_prev_month=True)
            log(f"{self.tag} shutdown: cancelled {n} resting bot orders")
        except Exception as e:
            log(f"{self.tag} ! shutdown cancel failed: {e} "
                f"(orders TTL-expire within {ORDER_TTL_SECS}s)")

    def run(self, once: bool = False) -> None:
        mode = "LIVE" if self.live else "DRY RUN (no orders will be placed; use --live to trade)"
        log(f"=== {self.model_version} run={RUN_ID} market={self.cfg.key} mode={mode} ===")
        log(f"quoting: {self.num_levels} levels x {self.contracts_per_level} contracts, "
            f"{self.quote_offset_cents}c off fair, {self.level_spacing_cents}c apart, post-only, "
            f"TTL {ORDER_TTL_SECS}s, per-market cap {self.max_position:g}, "
            f"event cap {self.max_event:g}")
        log(self.risk_rules_line())
        if self.momentum_days > 0:
            log(f"momentum stand-down ON (rule 5): no asks while the {self.momentum_days}-day move "
                f"toward the strikes ({'down' if self.cfg.direction == 'min' else 'up'}) is past "
                f"{self.momentum_z_on:g} sigma (raw daily sigma x sqrt(days)); lifts inside "
                f"{self.momentum_z_off:g}; bids still quote (CMM_MOMENTUM_STANDDOWN=0 turns it off)")
        if self.program_size_mult != 1.0:
            k = self.program_size_mult
            lvl = math.ceil(self.contracts_per_level * k - 1e-9)
            shape = (f"all {self.num_levels * lvl} on the top rung, not {self.num_levels} x {lvl}; "
                     f"CMM_PROGRAM_TOP_RUNG=0 restores the rungs"
                     if self.program_top_rung else f"{lvl} contracts/level, same prices")
            log(f"reward programs: ladder x{k:g} ({shape}) "
                f"on a market while its liquidity program is live; caps x{k:g} with it: "
                f"per-market {self.max_position * k:g}, and while the event's program is live "
                f"event {self.max_event * k:g}, risk ${self.max_event_risk_dollars * k:g}/direction, "
                f"skew full at {self.skew_full_at * k:g}, reduce-only at {self.reduce_only_at * k:g}, "
                f"risk gate limits x{k:g}; programs re-read every {PROGRAM_REFRESH_SECS // 60} min "
                f"(CMM_PROGRAM_SIZE_MULT=1 turns it off)")
        if self.program_side > 0:
            log(f"reward programs: one {self.program_side}-lot a side on a market while its liquidity "
                f"program is live, per-market and event caps raised only to carry it; "
                f"skew and reduce-only unchanged (program side 0 turns it off)")
        if self.program_event_risk > 0:
            log(f"reward programs: ${self.program_event_risk:g} at risk an event and direction while a "
                f"program on it is live, in place of the normal limit; back to normal when it ends "
                f"(program event risk 0 turns it off)")
        if self.program_coin_risk > 0:
            log(f"reward programs: risk gate ${self.program_coin_risk:g} a coin on +-10% while a program "
                f"is live on this bot's events, ${crypto_risk.LIMIT_COIN_10:g} otherwise; all-coins limits "
                f"unchanged (program coin risk 0 turns it off)")
        log(f"cash guard {'ON' if self.cash_guard_enabled else 'OFF'}: new-risk orders held "
            f"while their shard's cash can't fund them, and for {CASH_GUARD_PAUSE_SECS}s after "
            f"Kalshi refuses them for balance (or {CASH_GUARD_REJECT_TRIP}+ unexplained "
            f"400/422s with none accepted); reducing orders always go")

        self.startup_event_and_sweep()

        stopping = {"flag": False}
        prev_top: Optional[float] = None
        grace_until = 0.0

        def _stop(signame):
            def handler(_sig, _frm):
                stopping["flag"] = True
                log(f"{signame}: shutting down after this cycle...")
            return handler

        signal.signal(signal.SIGINT, _stop("SIGINT"))
        for sig_name in ("SIGTERM", "SIGBREAK"):
            if hasattr(signal, sig_name):
                try:
                    signal.signal(getattr(signal, sig_name), _stop(sig_name))
                except (OSError, ValueError):
                    pass
        atexit.register(self.shutdown_cancel)

        try:
            while True:
                top = time.time()
                _keep_awake()   # re-assert every cycle (wakes can clear it)
                if prev_top is not None and top - prev_top > WAKE_GAP_SECS:
                    grace_until = top + WAKE_GRACE_SECS
                    log(f"{self.tag} resume detected ({top - prev_top:.0f}s gap); "
                        f"errors won't count toward fail-safe for {WAKE_GRACE_SECS}s")
                prev_top = top
                try:
                    self.run_cycle()
                    self.state.consecutive_errors = 0
                except Exception as e:
                    # Broad by design: an unexpected KeyError from an API shape
                    # change must trigger the fail-safe, not kill the process.
                    now = time.time()
                    if now - top > WAKE_GAP_SECS:   # suspend hit mid-cycle
                        grace_until = now + WAKE_GRACE_SECS
                    self.state.errors_today += 1
                    if now < grace_until:
                        log(f"{self.tag} ! cycle error during wake grace "
                            f"(not counted for fail-safe): {e!r}")
                        continue_failsafe = False
                    else:
                        continue_failsafe = True
                        self.state.consecutive_errors += 1
                        log(f"{self.tag} ! cycle error #{self.state.consecutive_errors}: {e!r}")
                    if continue_failsafe and self.state.consecutive_errors >= FAILSAFE_CANCEL_AFTER:
                        log(f"{self.tag} fail-safe: cancelling all resting orders")
                        try:
                            self.cancel_all_bot_orders()
                        except Exception as e2:
                            log(f"{self.tag} ! fail-safe cancel failed: {e2} "
                                f"(orders TTL-expire within {ORDER_TTL_SECS}s)")
                        # Digest-only: standby-wake windows fire these across all
                        # 16 bots at once (an email storm); the digest error
                        # counts + STALE line carry the signal instead.
                        self.alerter.alert(
                            "failsafe",
                            f"{self.state.consecutive_errors} consecutive cycle errors "
                            f"(last: {e!r:.120}); cancelled all resting orders",
                            urgent=False,
                            key="failsafe")
                now_utc = datetime.now(timezone.utc)
                self.alerter.maybe_daily_summary(now_utc, self.build_daily_summary)
                self.write_status(now_utc)
                if once or stopping["flag"]:
                    break
                interval = self.poll_interval()
                backoff = min(2 ** max(0, self.state.consecutive_errors - 1), 8)
                time.sleep(interval * backoff if self.state.consecutive_errors else interval)
        finally:
            self.shutdown_cancel()
            if not once:
                # Digest-only: routine restarts (config rollouts, watchdog) fired
                # 16 urgent emails per fleet restart — pure noise. Real fleet
                # death shows as STALE heartbeats in the digest.
                self.alerter.alert("shutdown",
                                   f"bot stopped (run {RUN_ID}); resting orders "
                                   f"{'cancelled' if self.live else 'were simulated'}",
                                   key="shutdown", urgent=False)
        log("=== done ===")


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------

class MonthlyTouchMarketMaker(TouchMarketMaker):
    """The live monthly fleet: TouchMarketMaker with the v2.6 risk rules ON.
    main() constructs this; variants keep constructing/subclassing the base."""
    vol_shrink_w = VOL_SHRINK_W
    ask_min_fair_cents = ASK_MIN_FAIR_CENTS
    max_event_risk_dollars = MAX_EVENT_RISK_DOLLARS
    skew_max_cents = SKEW_MAX_CENTS
    skew_full_at = SKEW_FULL_AT_CONTRACTS
    skew_edge_floor_cents = SKEW_EDGE_FLOOR_CENTS
    reduce_only_at = REDUCE_ONLY_AT_CONTRACTS
    momentum_days = MOMENTUM_DAYS if MOMENTUM_STANDDOWN else 0   # rule 5
    risk_fleet = "monthly"                    # publishes exposure + runs the risk gate
    program_size_mult = PROGRAM_SIZE_MULT     # x2.5 ladder while a reward program is live
    program_top_rung = PROGRAM_TOP_RUNG       # ... all of it on the top rung
    program_side = PROGRAM_SIDE_CONTRACTS     # one fixed-size order a side instead (200 live)
    program_event_risk = PROGRAM_EVENT_RISK_DOLLARS   # the reward-time $ limit ($1,500 live)
    program_coin_risk = PROGRAM_COIN_RISK_DOLLARS     # the gate's reward-time $ a coin ($1,000 live)


def acquire_singleton(market_key: str, status_dir: Optional[str] = None,
                      heartbeat_max_age_secs: float = 180) -> bool:
    """Refuse to start if another live process is already trading this market.

    Duplicates are a real money risk: two bots on one market each keep their
    own order ledger, so each places a full ladder and the per-side/level caps
    (which only count what one process knows about) are silently doubled.
    They became possible once the tasks got windowless VBS shims: killing a
    task's wscript leaves the PowerShell launcher orphaned, and its restart
    loop respawns a bot alongside the freshly started one (observed
    2026-08-05: 24 processes for 16 markets).

    Lock = a file holding the owner PID. A stale lock (process gone) is taken
    over. Best-effort: any error here must not stop trading.

    `status_dir`/`heartbeat_max_age_secs` let the sibling fleets (updown,
    annual) lock in their own heartbeat directories: their bots idle-poll at
    300-600s, so a 180s freshness window would let a duplicate take an
    idle-but-alive bot's lock — they pass ~3x their idle poll instead.
    """
    status_dir = status_dir or STATUS_DIR
    path = os.path.join(status_dir, f"lock_{market_key}.pid")
    try:
        os.makedirs(status_dir, exist_ok=True)
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    other = int((f.read() or "0").strip())
            except (ValueError, OSError):
                other = 0
            # Require BOTH a live PID and a fresh heartbeat before standing
            # aside. PIDs get reused on Windows, and a stale lock pointing at
            # an unrelated python would otherwise park this market forever
            # (the launcher would retry, re-read the same lock, exit again).
            if (other and other != os.getpid() and _pid_alive(other)
                    and _heartbeat_fresh(market_key, heartbeat_max_age_secs,
                                         status_dir)):
                log(f"[{market_key}] another instance is live (pid {other}); exiting")
                return False
        with open(path, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
        atexit.register(lambda: _release_singleton(path))
    except Exception as e:
        log(f"[{market_key}] ! singleton lock unavailable ({e}); continuing")
    return True


def _heartbeat_fresh(market_key: str, max_age_secs: float = 180,
                     status_dir: Optional[str] = None) -> bool:
    """True if this market's status file was written very recently, i.e. some
    process really is trading it right now."""
    try:
        path = os.path.join(status_dir or STATUS_DIR, f"status_{market_key}.json")
        return time.time() - os.path.getmtime(path) <= max_age_secs
    except OSError:
        return False


def _pid_alive(pid: int) -> bool:
    """True if `pid` is a running python process (Windows: tasklist filter)."""
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=10).stdout
        return "python" in out.lower()
    except Exception:
        return True   # can't tell -> assume alive (safe: we exit rather than double up)


def _release_singleton(path: str) -> None:
    try:
        with open(path, encoding="utf-8") as f:      # close BEFORE removing:
            owner = int((f.read() or "0").strip())   # Windows refuses to
        if owner == os.getpid():                     # delete an open file
            os.remove(path)
    except Exception:
        pass


# THE CRYPTO BOTS' OWN KEY (Jack 2027-01-01: "Yes", to "build the crypto key setting": a
# setting of their own that refuses to start when the key file is missing or wrong). The
# bots move to the second account by themselves, before the main bot and the reports do
# (MIRROR_RUNBOOK.md, Phase 2). CRYPTO_KALSHI_PRIVATE_KEY_PATH is a User setting read from
# the registry at each start, never from the environment a process inherited: removing it
# is the whole way back. Unset = build_client, exactly as before. Only the crypto fleets
# and their digest read it; every other importer of build_client stays on its own key.
CRYPTO_KEY_VAR = "CRYPTO_KALSHI_PRIVATE_KEY_PATH"


def bot_key(path: str):
    """(key id, private key) from the file the setting names, or ValueError: never another
    account's key instead, which is what load_private_key falls back to."""
    import kalshi_key
    try:
        with open(path, "rb") as f:
            blob = f.read(kalshi_key.MAX_KEY_FILE_BYTES)
    except OSError as e:
        raise ValueError(f"{CRYPTO_KEY_VAR} names {path!r}, which cannot be read "
                         f"({type(e).__name__})") from None
    key_id = kalshi_key.named_id(blob)
    if not key_id:
        raise ValueError(f"{path!r} ({CRYPTO_KEY_VAR}) has no 'Kalshi-Key-Id:' line above its key")
    try:
        return key_id, serialization.load_pem_private_key(blob, password=None, backend=default_backend())
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"{path!r} ({CRYPTO_KEY_VAR}) holds no usable key ({type(e).__name__})") from None


def build_bot_client(read_user=None) -> ExchangeClient:
    """The crypto bots' client: on the key file their own setting names, else build_client().
    With the setting it makes one signed read first, so a key Kalshi refuses stops the start
    too. Raises; the launcher logs it and tries again in 30 s."""
    import kalshi_key
    path = ((read_user or kalshi_key._user_env)(CRYPTO_KEY_VAR) or "").strip()
    if not path:
        return build_client()
    os.environ.setdefault("KALSHI_HTTP_KEEPALIVE", "1")
    try:
        key_id, private_key = bot_key(path)
    except ValueError as e:
        log(f"! start REFUSED: {e}. No other key is tried.")
        raise
    client = ExchangeClient(exchange_api_base=KALSHI_API_BASE, key_id=key_id, private_key=private_key)
    log(f"exchange status: {client.get_exchange_status()}")
    try:
        client.get_balance()
    except Exception as e:
        log(f"! start REFUSED: the signed read with key {key_id[:8]}... ({CRYPTO_KEY_VAR}) failed: {e!r}")
        raise
    log(f"signing with key {key_id[:8]}... from {os.path.basename(path)} ({CRYPTO_KEY_VAR})")
    return client


def build_client() -> ExchangeClient:
    # HTTP keep-alive (Jack 2026-07-20, following incentive_mm): a pooled TLS
    # connection is ~30ms/call vs ~1070ms for a fresh handshake every call.
    # Explicit env still wins; connect-only retries, no double-place risk.
    os.environ.setdefault("KALSHI_HTTP_KEEPALIVE", "1")
    private_key = load_private_key()
    client = ExchangeClient(exchange_api_base=KALSHI_API_BASE,
                            key_id=KEY_ID, private_key=private_key)
    status = client.get_exchange_status()
    log(f"exchange status: {status}")
    return client


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--market", default="SOL-MAX", choices=sorted(MARKETS),
                    help="which crypto monthly one-touch event to make markets on")
    ap.add_argument("--live", action="store_true",
                    help="actually place/cancel orders (default: dry run)")
    ap.add_argument("--once", action="store_true", help="run a single cycle and exit")
    ap.add_argument("--cancel-all", action="store_true",
                    help="cancel this bot's REAL resting orders on the current and previous "
                         "month's events, then exit (always live — cancelling only reduces risk)")
    ap.add_argument("--test-alert", action="store_true",
                    help="send a test SMS via the configured alert route, then exit")
    args = ap.parse_args(argv)

    cfg = MARKETS[args.market]

    if args.test_alert:
        alerter = Alerter(cfg.key, live=False)
        if not alerter.enabled:
            log("cannot test: ALERT_EMAIL_FROM / ALERT_EMAIL_PASSWORD not set")
            return 1
        ok = alerter.send_message(f"[{cfg.key}] test alert from {MODEL_VERSION} — "
                                  f"alert route working",
                                  subject=f"{cfg.key} test alert")
        log(f"test alert to {ALERT_RECIPIENTS}: {'sent' if ok else 'FAILED'}")
        return 0 if ok else 1

    client = build_bot_client()

    if args.cancel_all:
        # Cancellation is inherently risk-reducing: always run it against the
        # real book, whether or not --live was passed.
        bot = MonthlyTouchMarketMaker(cfg, client, live=True)
        bot.state.event_ticker = event_ticker_for(cfg, datetime.now(timezone.utc))
        n = bot.cancel_all_bot_orders(include_prev_month=True)
        log(f"cancelled {n} real resting orders for {cfg.key} "
            f"(current + previous month events)")
        return 0

    # Only one live looping bot per market (see acquire_singleton). --once and
    # the read-only/cancel paths above are exempt: they don't rest quotes.
    if args.live and not args.once and not acquire_singleton(cfg.key):
        return 0

    bot = MonthlyTouchMarketMaker(cfg, client, live=args.live)
    bot.run(once=args.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
