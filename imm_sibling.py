#!/usr/bin/env python3
"""The IMM mirror: incentive_mm on a second Kalshi account, beside the first.

Jack 2026-12-05: "want to mirror IMM bot on a different kalshi account, and
run both in parallel before eventually sunsetting the current kalshi
account" -- a FULL mirror (both accounts quote every market at full size),
the old account's book rides to settlement, the whole fleet moves after.

Instance "a" is the bot as it runs today: run-logs/incentive-mm and the
account imm_account resolves. Instance "b" is the mirror: its own key
(IMM_B_KALSHI_API_KEY_ID + IMM_B_KALSHI_PRIVATE_KEY_PATH, never a fallback),
its own status dir (run-logs/incentive-mm-b: state, journal, sinks), the same
code and the same launcher env.

WHY A GUARD. Two accounts quoting the same books can trade with each other,
and Kalshi's self-trade prevention acts inside one account only. Kalshi Rule
5.17 prohibits self-matching and wash trading, and its surveillance links
accounts by common devices, IP addresses and payment instruments: a fill
between A and B is exactly the trade the rule names. A post-only order never
takes, so the risk is the two ways the bot does take: an AMEND (Kalshi's
amend has no post_only; a price moved toward the other side takes whatever it
reaches) and a TAKER order (the rain directional take, post_only=False).

  * a shared SQLite registry (mirror/registry.sqlite in the primary's status
    dir) holds every resting order of each instance: ticker, YES book side,
    YES price in cents (sub-penny kept);
  * a post-only placement is registered BEFORE it is sent, so the sibling's
    takes see it, and is not sent while a sibling take that would reach it
    is in flight (the take's lease);
  * a take first takes a lease, refused when any sibling order or lease on
    the other side would cross it: a bid at P crosses an ask at Q <= P, an
    ask at P a bid at Q >= P;
  * each instance replaces its rows with its resting read every cycle, so the
    registry heals from crashes, fills and missed cancels;
  * FAIL CLOSED: a registry that cannot be read or written sends nothing.

ALSO HERE: heartbeats (who runs, with which key, guarded); the footprint
(each instance's manual-standoff events -- Jack's hand trades and the
fleet's orders on ITS account -- merged by the other, so neither rests where
the other account's hand or fleet trades); InputSync, which copies the inputs
Jack and the tools write into the primary's status dir (stops, wave lists,
unwind flags, cutoff overrides, the fairs from keyed feeds) into the
mirror's own dir; primary_state, by which the mirror quotes only while the
primary is guarded or down.

THE TWO ACCOUNTS' KEY LISTS (Jack 2026-12-07: "Yes, build them", after the
first live run of the mirror). Each instance's live start reads its own
account's API keys (GET /api_keys) and checks them against what the other
instance published here (the accounts table): the key id it signs with and
its account's key list. A key id belongs to one account for good, and every
key that signs for an account is in that account's list, so the two share an
id exactly when both instances sign into ONE account. The check this
replaced looked for the primary's configured key id only: the primary's
account now signs with a second key (the 12/07 rotation kept the first id as
the account's label), and with the first key revoked (12/08 ~02:30Z) a
mirror set up by mistake with the second key would have passed it.

Stdlib only; nothing here imports incentive_mm.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import sqlite3
import threading
import time
import uuid
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

PRIMARY = "a"
EPS = 1e-6                          # cents: prices are compared to 2 dp
REGISTRY_REL = os.path.join("mirror", "registry.sqlite")   # in the shared dir
STATUS_FILE = "status_incentive_mm.json"   # every live cycle rewrites it
CLASH_FILE = "ACCOUNT_CLASH"        # in the instance's own status dir: sticky

# The refreshers whose feeds need a paid or metered key (WU_API_KEY for the
# low / period-low / high temperatures, IMM_CA_FEED_TOKEN, IMM_OR_API_KEY,
# IMM_GB_API): the mirror does not run them -- one key, one caller -- and
# reads the primary's output instead (INPUT_FILES). IMM_MIRROR_SKIP_REFRESHERS
# (thread names, comma-separated) replaces the list.
SKIP_REFRESHERS_DEFAULT: Tuple[str, ...] = (
    "lowt-fair", "lowt-period-fair", "hight-fair", "ca-fair", "or-fair", "gb-fair")

# What the mirror copies from the primary's status dir (InputSync). Every
# file incentive_mm joins under STATUS_DIR is in exactly one of INPUT_FILES
# and OWN_FILES; test_imm_sibling reads the source and fails on a new one
# until it is placed here. An input the mirror missed would quote what Jack
# stopped; a state file it copied would trade the primary's book.
INPUT_FILES: Tuple[str, ...] = (
    # Jack's hand stops and switches (by hand, phone_actions, the reviews)
    "market_stop.json",
    "UNWIND_ONLY", "UNWIND_ONLY_EXCEPT_WAVES", "UNWIND_ONLY_WAVES",
    "low_risk_mode.json",           # LOW-RISK MODE's switch (imm_low_risk.py on / off)
    "UNWIND_AT_MARKET.json",
    "crypto_event_stop.json",
    "size_test_stop.txt",
    "astest_stop.txt", "astest_bb_stop.txt", "astest_vh_stop.txt",
    "astest_pick_stop.txt", "astest_mlb_stop.txt",
    # the OFF FILES (off_file_present): a feature's switch, by hand
    "quote_trials_off.txt", "shape_auto_off.txt", "info_risk_gate_off.txt",
    "fallback_cutoff_rule_off.txt",
    # ... the toxic-fill A/Bs' (2026-12-15, TOX_PAUSE / TOX_HALVE)
    "tox_pause_off.txt", "tox_halve_off.txt", "precip_pull_test_off.txt",
    "sports_night_off.txt",          # the sports ladders' overnight size (2026-12-29)
    "cheap_lead_off.txt",            # the cheap-side lead test (2026-12-31)
    "cheap_join_wait_off.txt",       # the cheap-side join wait (2026-12-31)
    "far_trial_off.txt",             # the far-dated trial, ended (2026-12-31)
    # the family ceilings (by hand) and the size steps (imm_size_steps.py)
    "size_ceilings.json", "size_steps.json",
    # the info-risk gate's verdicts (imm_info_risk.py) and Jack's keeps
    "info_risk_verdicts.json", "info_risk_keep.json",
    # the lists the tools write: waves, enrollments, cutoffs, news stand-downs,
    # quote trials (imm_quote_trials.py), shape joins (imm_shape_join.py)
    "quote_trials.json", "shape_auto_series.json",
    "post_vote_dead_books.json",
    "cheap_side_books.json",
    "ca_cheap_trial.json",          # ca_ft_trial.py, every 15 min (the CA cheap trial)
    "longshot_trial.json",          # ca_ft_trial.py --trial ls, every 15 min (the longshot trial)
    "astest_picks.json",
    "event_start_overrides.json",
    "extra_allow_series.json", "finecon_extra_series.json",
    "election_extra_series.json", "election_dates_extra.json",
    "awards_extra_series.json", "awards_dates_extra.json",
    "graduate_auto_series.json", "league_auto_series.json",
    "mention_auto_series.json", "nfl_auto_series.json",
    "politics_auto_series.json",
    "named_event_news.json", "politics_news_out.json",
    "release_calendar_found.json",
    "sat_mult_gate.json",
    "vercel_blend.json",
    # the dashboard's Kalshi caches (imm_dashboard.py builds them in A's dir):
    # series tags, strikes and the mutually-exclusive flag the risk groups use
    "dashboard/cache/series_meta.json",
    "dashboard/cache/markets_meta.json",
    "dashboard/cache/events_meta.json",
    # the fairs of the keyed feeds (SKIP_REFRESHERS_DEFAULT)
    "lowt_fair.json", "lowt_period_fair.json", "hight_fair.json",
    "carbon_arc_fair.json", "openrouter_fair.json", "gasbuddy_fair.json",
    # P5's weekly defense score (imm_defense_score.py, Sundays): a defense it puts in
    # logging only is in logging only on the mirror too (imm_defense.OVERRIDES_FILE)
    "defense_overrides.json",
)

# Each instance's own: its state and book, its sinks and commands, and the
# fairs its own refreshers write. Names ending "_" are prefixes.
OWN_FILES: Tuple[str, ...] = (
    "HALT",                 # its own; the mirror ALSO honours the primary's
    "imm_state.json", "imm_order_journal.jsonl", STATUS_FILE,
    "restart_handoff.json", "restart_handoff_request.json",
    "rain_directional_ledger.csv", "comp_hedge_jobs.json", "comp_lead_holds.json",
    "old_account_book.json", "old_account_held.json",        # imm_old_account
    "config_gaps.json", "corr_groups.json", "limit_exemptions.json", "daily_series.json",
    "family_series_verdicts.json", "release_pause_map.json",
    "politics_news_fills.json", "book_lead_usual.json",
    "crypto_series.json", "vercel_series.json", "pokemon_products_auto.json",
    "listed_combo_seen.json", "zillow_home_cache.json",
    # its fallback-cutoff clock (first sightings: a mirror's first start meets
    # every such event anew -- MIRROR_RUNBOOK seeds it from the primary's) and
    # its programmed counts (the 7am digest reads the primary's)
    "cutoff_fallback_seen.json", "event_programmed_n.json",
    # its Zillow new-month clock (each month's first program start, from its own
    # programs read; a later first start only holds a new month longer)
    "home_month_first.json",
    # its own quote levels (THE OWN-LEVEL CAP, 2026-12-29): what ITS orders rested at
    # on each state primary, as a multiple of the national price. A mirror's first
    # start has no level for 3 h (no cap until then); natnom_level_seed.py builds
    # one from its own orders sink
    "natnom_level.json",
    # Kalshi's mutually_exclusive flag by event (THE HIT SIDE ONLY, 2026-12-12):
    # read from its own key, once per event it rests in or quotes
    "event_exclusive.json",
    # Kalshi's event of the markets whose ticker cut names it wrong (THE REAL
    # EVENT, 2026-12-13): from its own /markets reads
    "market_event.json",
    # P5: its new-series registry (imm_defense.REGISTRY_FILE; seeded on its first
    # cycle on or after IMM_P5_FROM, so MIRROR_RUNBOOK seeds a later mirror's from
    # the primary's), and its own fills sink, which the P5 loss halt reads back
    # after a restart
    "defense_registry.json", "fills_",
    # its own settlements sink, which the take-back reads back after a restart: the
    # lots ITS book dropped as offset by hand (POS_TAKEBACK, 2027-01-01)
    "settlements_",
    # one-shot commands about ONE account's book: write them into the dir of
    # the instance they are for
    "event_live_clear.txt", "own_book_flatten.txt", "own_book_rebook.txt",
    "book_depth", "wedge_", "ca_shadow_",
    # the fairs and states the instance's own refreshers write
    "approval_fair.json", "bway_fair.json", "cpi_fair.json", "cpi_far_fair.json",
    "crypto_event_fair.json", "datacenter_fair.json", "drought_fair.json", "ercot_fair.json",
    "power_fair.json",          # monthly power prices (thread "power-fair", 2027-01-01)
    "fx_event_fair.json", "home_value_fair.json", "index_touch_fair.json",
    # the Pyth hit family's fair (thread "hit-fair", d33db2c): public feeds, no key
    "hit_fair.json",
    # the Fear & Greed fair (thread "fear-fair", 2026-12-15) and its CNN recorder's
    # directory: CNN's public JSON and the public perp, no key
    "fear_fair.json", "fear_record",
    # the tornado count fair (thread "tornado-fair", 2026-12-17) and its record of SPC's
    # page as each day's rebuild showed it: public pages, no key
    "tornado_fair.json", "tornado_record",
    # the settlement dashboard's station list (twc_stations.py, 2026-12-17: the snow and
    # precipitation writers map a new city from it): a public page, read once a day
    "twc_stations.json",
    # the modules the running bot has loaded, with its pid (write_bot_modules,
    # 2026-12-16: kl_ship reads the PRIMARY's to decide a landing's restart)
    "bot_modules.json",
    "listed_combo_fair.json", "mortgage_fair.json", "nfl_prop_fair.json",
    "openrouter_share_fair.json", "pokemon_fair.json", "precip_amount_fair.json", "precip_days_fair.json",
    "rain_fair_values.json", "rain_monthly_fair.json", "rain_wknd_fair.json",
    "resort_snow_fair.json", "rt_fair.json", "snow_days_fair.json",
    "snow_monthly_fair.json", "treasury_yield_state.json",
    "trump_mention_fair.json", "usgs_quake_state.json", "vercel_fair.json",
    "yt_top1_fair.json", "yt_weekly_fair.json",
)


# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------

def instance_from_env(environ=None) -> str:
    """IMM_INSTANCE: one letter, "a" (the primary, the default) or another."""
    env = os.environ if environ is None else environ
    v = (env.get("IMM_INSTANCE") or PRIMARY).strip().lower()
    if len(v) != 1 or not ("a" <= v <= "z"):
        raise ValueError(f"IMM_INSTANCE={v!r}: one letter, a (the primary) or b")
    return v


def sibling_from_env(instance: str, environ=None) -> str:
    """IMM_SIBLING: the instance this one is guarded against, "" = none. A
    mirror always runs guarded against the primary, set or not."""
    env = os.environ if environ is None else environ
    v = (env.get("IMM_SIBLING") or "").strip().lower()
    if not v and instance != PRIMARY:
        v = PRIMARY
    if v and (len(v) != 1 or not ("a" <= v <= "z")):
        raise ValueError(f"IMM_SIBLING={v!r}: one letter")
    if v == instance:
        raise ValueError(f"IMM_SIBLING={v!r} is this instance itself")
    return v


def shared_dir_from_env(status_dir: str, instance: str, environ=None) -> str:
    """IMM_SHARED_DIR: the primary's status dir -- the registry lives there and
    the mirror copies its inputs from there. Default: the primary's own
    STATUS_DIR; a mirror's default is the primary's dir beside its own."""
    env = os.environ if environ is None else environ
    v = (env.get("IMM_SHARED_DIR") or "").strip()
    if v:
        return v
    if instance == PRIMARY:
        return status_dir
    return os.path.join(os.path.dirname(os.path.abspath(status_dir)), "incentive-mm")


def skipped_refreshers(instance: str, environ=None) -> frozenset:
    """The refresher threads this instance does not start (none on the primary)."""
    if instance == PRIMARY:
        return frozenset()
    env = os.environ if environ is None else environ
    v = env.get("IMM_MIRROR_SKIP_REFRESHERS")
    names = SKIP_REFRESHERS_DEFAULT if v is None else tuple(
        x.strip() for x in v.split(",") if x.strip())
    return frozenset(names)


def registry_path(shared_dir: str) -> str:
    return os.path.join(shared_dir, REGISTRY_REL)


def crosses(side: str, px: float, other_px: float) -> bool:
    """Whether an order on `side` at `px` (YES cents) reaches an order on the
    other side at `other_px`: a bid at P an ask at Q <= P, an ask at P a bid
    at Q >= P."""
    return other_px <= px + EPS if side == "bid" else other_px >= px - EPS


def takes_toward(side: str, old_px: Optional[float], new_px: float) -> bool:
    """Whether moving an order on `side` from old_px to new_px moves it toward
    the other side (a bid up, an ask down): the amends that can take. An
    unknown old price counts as toward."""
    if old_px is None:
        return True
    return new_px > old_px + EPS if side == "bid" else new_px < old_px - EPS


# ---------------------------------------------------------------------------
# the registry
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    instance TEXT NOT NULL,
    cid      TEXT NOT NULL,      -- client_order_id (known before the send)
    order_id TEXT,               -- Kalshi's id, once known
    ticker   TEXT NOT NULL,
    side     TEXT NOT NULL,      -- YES book side: 'bid' | 'ask'
    px       REAL NOT NULL,      -- YES price, cents
    state    TEXT NOT NULL,      -- 'pending' (registered, send in flight) | 'live'
    ts       REAL NOT NULL,      -- last write
    expires  REAL,               -- exchange-side expiry (unix s); NULL unknown
    PRIMARY KEY (instance, cid)
);
CREATE INDEX IF NOT EXISTS orders_book ON orders (ticker, side, px);
CREATE INDEX IF NOT EXISTS orders_oid ON orders (instance, order_id);
CREATE TABLE IF NOT EXISTS leases (
    instance TEXT NOT NULL,
    lid      TEXT NOT NULL,
    ticker   TEXT NOT NULL,
    side     TEXT NOT NULL,
    px       REAL NOT NULL,
    until    REAL NOT NULL,
    PRIMARY KEY (instance, lid)
);
CREATE INDEX IF NOT EXISTS leases_book ON leases (ticker, side, px);
CREATE TABLE IF NOT EXISTS beats (
    instance TEXT PRIMARY KEY,
    pid      INTEGER,
    key_id   TEXT,
    run_id   TEXT,
    started  REAL,
    ts       REAL,
    guard    INTEGER,
    note     TEXT
);
CREATE TABLE IF NOT EXISTS footprint (
    instance TEXT PRIMARY KEY,
    ts       REAL NOT NULL,
    events   TEXT NOT NULL       -- JSON list of event tickers
);
CREATE TABLE IF NOT EXISTS accounts (
    instance TEXT PRIMARY KEY,
    ts       REAL NOT NULL,      -- the live start that passed its account check
    sign_key TEXT NOT NULL,      -- the key id it signs with (KALSHI-ACCESS-KEY)
    keys     TEXT NOT NULL       -- JSON list: its account's API key ids; [] unread
);
CREATE TABLE IF NOT EXISTS positions (
    instance TEXT PRIMARY KEY,
    ts       REAL NOT NULL,      -- when its bot last published its book
    book     TEXT NOT NULL       -- JSON {ticker: [YES contracts, YES mark in cents]}
);
"""

Row = Tuple[Optional[str], str, str, float, Optional[float], str, float]
# (order_id, ticker, side, px, expires, state, ts)


class RegistryError(RuntimeError):
    pass


def room_beside(room: float, sib_adds: float, own_close: float = 0.0) -> float:
    """THE ONE RULE of the caps over both accounts: `room` is what a side may
    still add by this account's own book; `sib_adds` what the other account
    already holds in the direction that side adds to (0 or less: nothing);
    `own_close` what the side would close of this account's own position.

    The other account only ever SHRINKS a room: what it holds the other way
    gives none back, and a close of our own position is never held back by it."""
    if sib_adds <= 0:
        return room
    return min(room, max(room - sib_adds, own_close, 0.0))


class Registry:
    """One instance's handle on the shared registry. Every method that guards
    a send returns a refusal, never raises: a registry error refuses (fail
    closed) and is counted in `errors` / `last_error`."""

    def __init__(self, path: str, instance: str, *, key_id: str = "",
                 run_id: str = "", lease_secs: float = 60.0,
                 grace_secs: float = 90.0, busy_timeout: float = 5.0,
                 footprint_max_age: float = 3600.0,
                 clock: Callable[[], float] = time.time):
        self.path = path
        self.me = instance
        self.key_id = key_id
        self.run_id = run_id
        # a lease outlives the slowest write this bot sends (connect 5s x 3,
        # read 20s): a take still in flight when its lease ran out could land
        # on an order the sibling placed after
        self.lease_secs = float(lease_secs)
        # a row the resting read does not show is kept this long after its
        # last write: the read is eventually consistent
        self.grace_secs = float(grace_secs)
        self.busy_timeout = float(busy_timeout)
        self.footprint_max_age = float(footprint_max_age)
        self.clock = clock
        self.started = clock()
        self._lock = threading.RLock()
        self._db: Optional[sqlite3.Connection] = None
        self._mine: Dict[str, Row] = {}
        self._fp_pub: Tuple[Optional[frozenset], float] = (None, 0.0)
        self._fp_sib: Tuple[frozenset, float] = (frozenset(), -1e18)
        # CAPS OVER BOTH ACCOUNTS: what this instance last published, and the
        # other's book as last read (None until one has been read)
        self._pos_pub: Tuple[Optional[Dict[str, float]], float] = (None, 0.0)
        self._pos_sib: Tuple[Optional[Dict[str, Tuple[float, float]]], float, float] = \
            (None, 0.0, -1e18)
        self.errors = 0
        self.last_error = ""
        self.refusals = 0

    # ---- plumbing --------------------------------------------------------

    def open(self) -> "Registry":
        """Open (creating) the registry and load this instance's rows. Raises
        on failure: a guarded start without a registry must not trade."""
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        db = sqlite3.connect(self.path, timeout=self.busy_timeout,
                             isolation_level=None, check_same_thread=False)
        try:
            db.execute(f"PRAGMA busy_timeout={int(self.busy_timeout * 1000)}")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.executescript(SCHEMA)
            mine = {}
            for cid, oid, t, side, px, exp, state, ts in db.execute(
                    "SELECT cid, order_id, ticker, side, px, expires, state, ts "
                    "FROM orders WHERE instance=?", (self.me,)):
                mine[cid] = (oid, t, side, float(px), exp, state, float(ts))
        except Exception:
            db.close()
            raise
        with self._lock:
            self._db = db
            self._mine = mine
        return self

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                finally:
                    self._db = None

    def _tx(self, fn):
        with self._lock:
            db = self._db
            if db is None:
                raise RegistryError("registry not open")
            db.execute("BEGIN IMMEDIATE")
            try:
                out = fn(db)
                db.execute("COMMIT")
            except BaseException:
                try:
                    db.execute("ROLLBACK")
                except Exception:
                    pass
                raise
            return out

    def _q(self, sql: str, args=()) -> list:
        with self._lock:
            if self._db is None:
                raise RegistryError("registry not open")
            return self._db.execute(sql, args).fetchall()

    def _fail(self, e: BaseException) -> str:
        self.errors += 1
        self.last_error = f"{type(e).__name__}: {e}"
        return f"registry error ({self.last_error})"

    @staticmethod
    def _opp(side: str) -> str:
        return "ask" if side == "bid" else "bid"

    @staticmethod
    def _cross(side: str, px: float) -> Tuple[str, float]:
        """(SQL test on the other side's px, its bound) for `side` at `px`."""
        return ("px <= ?", px + EPS) if side == "bid" else ("px >= ?", px - EPS)

    # ---- the guard -------------------------------------------------------

    def reserve_post(self, ticker: str, side: str, px: float, cid: str,
                     expires: Optional[float] = None) -> Tuple[bool, str]:
        """Before a post-only send: (True, "") with the order registered as
        pending, or (False, why) -- a sibling take that would reach it is in
        flight, or the registry failed. A refused order is not sent."""
        if side not in ("bid", "ask"):
            return False, f"bad side {side!r}"
        now = self.clock()
        test, bound = self._cross(side, float(px))

        def fn(db):
            r = db.execute(
                f"SELECT instance, px FROM leases WHERE instance != ? AND ticker = ? "
                f"AND side = ? AND until >= ? AND {test} LIMIT 1",
                (self.me, ticker, self._opp(side), now, bound)).fetchone()
            if r:
                return False, (f"instance {r[0]}'s {self._opp(side)} take at "
                               f"{r[1]:g}c is in flight")
            db.execute(
                "INSERT OR REPLACE INTO orders (instance, cid, order_id, ticker, side, "
                "px, state, ts, expires) VALUES (?, ?, NULL, ?, ?, ?, 'pending', ?, ?)",
                (self.me, cid, ticker, side, float(px), now, expires))
            return True, ""

        with self._lock:
            try:
                ok, why = self._tx(fn)
            except Exception as e:
                ok, why = False, self._fail(e)
            if ok:
                self._mine[cid] = (None, ticker, side, float(px), expires, "pending", now)
            else:
                self.refusals += 1
        return ok, why

    def confirm_post(self, cid: str, order_id: str) -> None:
        """The send was accepted: the row is live under Kalshi's id."""
        now = self.clock()
        with self._lock:
            try:
                self._q("UPDATE orders SET order_id = ?, state = 'live', ts = ? "
                        "WHERE instance = ? AND cid = ?", (order_id, now, self.me, cid))
                m = self._mine.get(cid)
                if m is not None:
                    self._mine[cid] = (order_id, m[1], m[2], m[3], m[4], "live", now)
            except Exception as e:
                self._fail(e)  # the row stays pending: the sibling stays as careful

    def drop(self, cid: str) -> None:
        """The send was refused outright: no order exists."""
        with self._lock:
            try:
                self._q("DELETE FROM orders WHERE instance = ? AND cid = ?", (self.me, cid))
                self._mine.pop(cid, None)
            except Exception as e:
                self._fail(e)

    def reserve_take(self, ticker: str, side: str, px: float) -> Tuple[Optional[str], str]:
        """Before an action that can take (an amend toward the other side, a
        taker order) to `side` at `px`: (lease id, "") or (None, why) -- a
        sibling order or take on the other side would be crossed, or the
        registry failed. A refused take is not sent."""
        if side not in ("bid", "ask"):
            return None, f"bad side {side!r}"
        now = self.clock()
        lid = uuid.uuid4().hex[:16]
        test, bound = self._cross(side, float(px))
        opp = self._opp(side)

        def fn(db):
            r = db.execute(
                f"SELECT instance, px, state FROM orders WHERE instance != ? AND ticker = ? "
                f"AND side = ? AND (expires IS NULL OR expires >= ?) AND {test} LIMIT 1",
                (self.me, ticker, opp, now, bound)).fetchone()
            if r:
                return None, (f"instance {r[0]}'s {r[2]} {opp} at {r[1]:g}c would be "
                              f"crossed")
            r = db.execute(
                f"SELECT instance, px FROM leases WHERE instance != ? AND ticker = ? "
                f"AND side = ? AND until >= ? AND {test} LIMIT 1",
                (self.me, ticker, opp, now, bound)).fetchone()
            if r:
                return None, f"instance {r[0]}'s {opp} take at {r[1]:g}c is in flight"
            db.execute("INSERT INTO leases (instance, lid, ticker, side, px, until) "
                       "VALUES (?, ?, ?, ?, ?, ?)",
                       (self.me, lid, ticker, side, float(px), now + self.lease_secs))
            return lid, ""

        try:
            out, why = self._tx(fn)
        except Exception as e:
            out, why = None, self._fail(e)
        if out is None:
            self.refusals += 1
        return out, why

    def release(self, lid: Optional[str]) -> None:
        """A take that was not sent, or was refused outright."""
        if not lid:
            return
        try:
            self._q("DELETE FROM leases WHERE instance = ? AND lid = ?", (self.me, lid))
        except Exception as e:
            self._fail(e)      # the lease runs out on its own

    def settle_take(self, lid: Optional[str], cid: str, order_id: Optional[str],
                    ticker: str, side: str, px: float,
                    expires: Optional[float] = None, state: str = "live") -> None:
        """A take was sent: its order rests (or may rest) at px. One write
        moves the row and drops the lease, so the sibling never sees neither.
        An amend that may or may not have landed is settled at its new price:
        the price that can reach further."""
        now = self.clock()
        key = cid or order_id or ""

        def fn(db):
            if order_id:
                cur = db.execute(
                    "UPDATE orders SET px = ?, ts = ?, state = ?, "
                    "expires = COALESCE(?, expires) "
                    "WHERE instance = ? AND (cid = ? OR order_id = ?)",
                    (float(px), now, state, expires, self.me, key, order_id))
            else:
                cur = db.execute(
                    "UPDATE orders SET px = ?, ts = ?, state = ?, "
                    "expires = COALESCE(?, expires) WHERE instance = ? AND cid = ?",
                    (float(px), now, state, expires, self.me, key))
            if cur.rowcount == 0 and key:
                db.execute(
                    "INSERT OR REPLACE INTO orders (instance, cid, order_id, ticker, "
                    "side, px, state, ts, expires) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (self.me, key, order_id, ticker, side, float(px), state, now, expires))
            if lid:
                db.execute("DELETE FROM leases WHERE instance = ? AND lid = ?",
                           (self.me, lid))

        with self._lock:
            try:
                self._tx(fn)
            except Exception as e:
                self._fail(e)  # the lease runs out; the next sync writes the row
                return
            hit = [c for c, m in self._mine.items()
                   if c == key or (order_id and m[0] == order_id)]
            for c in hit or ([key] if key else []):
                m = self._mine.get(c)
                self._mine[c] = (order_id or (m[0] if m else None), ticker, side,
                                 float(px),
                                 expires if expires is not None else (m[4] if m else None),
                                 state, now)

    def forget_order(self, order_id: str) -> None:
        """A cancel landed (or the order was already gone)."""
        if not order_id:
            return
        with self._lock:
            try:
                self._q("DELETE FROM orders WHERE instance = ? AND order_id = ?",
                        (self.me, order_id))
                for c in [c for c, m in self._mine.items() if m[0] == order_id]:
                    self._mine.pop(c, None)
            except Exception as e:
                self._fail(e)

    def sync_live(self, rows: Iterable[Tuple[str, Optional[str], str, str, float, Optional[float]]],
                  complete: bool = True) -> Tuple[int, int]:
        """Make this instance's rows what its resting read shows: rows are
        (cid, order_id, ticker, side, YES px, expires). A row the read lacks
        goes once it is older than grace_secs; nothing goes when the read was
        not complete (truncated). Returns (written, removed)."""
        now = self.clock()
        incoming: Dict[str, Tuple[Optional[str], str, str, float, Optional[float]]] = {}
        for cid, oid, t, side, px, exp in rows:
            key = cid or oid
            if not key or side not in ("bid", "ask") or px is None or not t:
                continue
            incoming[key] = (oid, t, side, round(float(px), 4), exp)
        ups = []
        for key, v in incoming.items():
            m = self._mine.get(key)
            if m is None or m[5] != "live" or (m[0], m[1], m[2], round(m[3], 4), m[4]) != v:
                ups.append((self.me, key, v[0], v[1], v[2], v[3], "live", now, v[4]))
        dels = ([key for key, m in self._mine.items()
                 if key not in incoming and now - m[6] > self.grace_secs]
                if complete else [])

        def fn(db):
            if ups:
                db.executemany(
                    "INSERT OR REPLACE INTO orders (instance, cid, order_id, ticker, "
                    "side, px, state, ts, expires) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ups)
            if dels:
                db.executemany("DELETE FROM orders WHERE instance = ? AND cid = ?",
                               [(self.me, k) for k in dels])
            # housekeeping: whatever expired an hour ago is off every book
            db.execute("DELETE FROM orders WHERE expires IS NOT NULL AND expires < ?",
                       (now - 3600,))
            db.execute("DELETE FROM leases WHERE until < ?", (now - 3600,))

        with self._lock:
            try:
                self._tx(fn)
            except Exception as e:
                self._fail(e)
                return 0, 0
            for u in ups:
                self._mine[u[1]] = (u[2], u[3], u[4], u[5], u[8], "live", now)
            for k in dels:
                self._mine.pop(k, None)
        return len(ups), len(dels)

    # ---- heartbeats, footprint, clash checks -------------------------------

    def beat(self, guard: bool = True, note: str = "") -> bool:
        try:
            self._q("INSERT OR REPLACE INTO beats (instance, pid, key_id, run_id, started, "
                    "ts, guard, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (self.me, os.getpid(), self.key_id, self.run_id, self.started,
                     self.clock(), 1 if guard else 0, note[:200]))
            return True
        except Exception as e:
            self._fail(e)
            return False

    def beats(self) -> Dict[str, dict]:
        """Every OTHER instance's last heartbeat, by instance."""
        out: Dict[str, dict] = {}
        for inst, pid, key_id, run_id, started, ts, guard, note in self._q(
                "SELECT instance, pid, key_id, run_id, started, ts, guard, note "
                "FROM beats WHERE instance != ?", (self.me,)):
            out[inst] = {"pid": pid, "key_id": key_id or "", "run_id": run_id,
                         "started": started, "ts": ts, "guard": bool(guard),
                         "note": note or ""}
        return out

    def publish_account(self, sign_key: str, keys: Iterable[str]) -> bool:
        """This instance's account, for the other instance's start check: the
        key id it signs with and its account's API key ids (empty when the
        read failed: the signing key still names the account)."""
        try:
            self._q("INSERT OR REPLACE INTO accounts (instance, ts, sign_key, keys) "
                    "VALUES (?, ?, ?, ?)",
                    (self.me, self.clock(), sign_key or "",
                     json.dumps(sorted({str(k) for k in keys if k}))))
            return True
        except Exception as e:
            self._fail(e)
            return False

    def accounts(self) -> Dict[str, dict]:
        """Every OTHER instance's published account, by instance."""
        out: Dict[str, dict] = {}
        for inst, ts, sign_key, keys in self._q(
                "SELECT instance, ts, sign_key, keys FROM accounts WHERE instance != ?",
                (self.me,)):
            try:
                ks = {str(k) for k in (json.loads(keys or "[]") or []) if k}
            except (TypeError, ValueError):
                ks = set()
            out[inst] = {"ts": float(ts or 0.0), "sign_key": sign_key or "", "keys": ks}
        return out

    def sibling_live_rows(self, now: Optional[float] = None) -> int:
        """How many orders of other instances the registry holds that have
        not expired."""
        now = self.clock() if now is None else now
        r = self._q("SELECT COUNT(*) FROM orders WHERE instance != ? AND "
                    "(expires IS NULL OR expires >= ?)", (self.me, now))
        return int(r[0][0]) if r else 0

    def sibling_order_ids(self) -> Set[str]:
        return {r[0] for r in self._q(
            "SELECT order_id FROM orders WHERE instance != ? AND order_id IS NOT NULL",
            (self.me,))}

    def publish_footprint(self, events: Iterable[str], every: float = 60.0) -> None:
        """This instance's manual-standoff events, for the sibling to stand off
        too: written when they change, else once a minute (its age is how the
        sibling knows it is current)."""
        ev = frozenset(e for e in events if e)
        now = self.clock()
        last, ts = self._fp_pub
        if last == ev and now - ts < every:
            return
        try:
            self._q("INSERT OR REPLACE INTO footprint (instance, ts, events) VALUES (?, ?, ?)",
                    (self.me, now, json.dumps(sorted(ev))))
            self._fp_pub = (ev, now)
        except Exception as e:
            self._fail(e)

    def sibling_footprint(self, every: float = 15.0) -> frozenset:
        """The other instances' standoff events, current ones only
        (footprint_max_age), re-read at most every `every` seconds. On a
        registry error the last good read stands."""
        now = self.clock()
        cached, ts = self._fp_sib
        if now - ts < every:
            return cached
        try:
            ev: Set[str] = set()
            for _inst, fts, js in self._q(
                    "SELECT instance, ts, events FROM footprint WHERE instance != ?",
                    (self.me,)):
                if now - float(fts) <= self.footprint_max_age:
                    ev.update(str(x) for x in json.loads(js or "[]"))
            self._fp_sib = (frozenset(ev), now)
        except Exception as e:
            self._fail(e)
            self._fp_sib = (cached, now)
        return self._fp_sib[0]

    # ---- caps over both accounts (Jack 2027-01-01: "Build both") ----------

    def publish_positions(self, book: Dict[str, Tuple[float, float]],
                          every: float = 60.0) -> None:
        """This instance's OWN book (its bot's fills, never a hand position):
        {ticker: (YES contracts, YES mark in cents)}, for the sibling's caps.
        Written when a position changed, else once every `every` seconds (the
        marks; the row's age says the bot is running). An EMPTY book is
        published too: "flat" is not "unknown"."""
        pos = {t: round(float(v[0]), 4) for t, v in book.items() if t and abs(v[0]) >= 1e-9}
        now = self.clock()
        last, ts = self._pos_pub
        if last == pos and now - ts < every:
            return
        try:
            js = json.dumps({t: [q, round(float(book[t][1]), 2)] for t, q in sorted(pos.items())},
                            separators=(",", ":"))
            self._q("INSERT OR REPLACE INTO positions (instance, ts, book) VALUES (?, ?, ?)",
                    (self.me, now, js))
            self._pos_pub = (pos, now)
        except Exception as e:
            self._fail(e)

    def sibling_positions(self, every: float = 15.0
                          ) -> Tuple[Optional[Dict[str, Tuple[float, float]]], float]:
        """(the other instances' books added up, {ticker: (contracts, mark)}, when
        the oldest was published), re-read at most every `every` seconds. None =
        no other instance has ever published (UNKNOWN, not flat). A row never
        expires: a stopped bot still holds what it held. On a registry error, or
        a row that does not parse, the last good read stands."""
        now = self.clock()
        cached, pub, ts = self._pos_sib
        if now - ts < every:
            return cached, pub
        try:
            out: Dict[str, Tuple[float, float]] = {}
            stamps = []
            for _inst, pts, js in self._q(
                    "SELECT instance, ts, book FROM positions WHERE instance != ?", (self.me,)):
                for t, v in json.loads(js).items():
                    q, mk = float(v[0]), float(v[1])
                    if not (math.isfinite(q) and math.isfinite(mk)):
                        raise ValueError(f"{t}: {v}")
                    out[t] = (out[t][0] + q if t in out else q, mk)
                stamps.append(float(pts))
            self._pos_sib = (out, min(stamps), now) if stamps else (None, 0.0, now)
        except Exception as e:
            self._fail(e)
            self._pos_sib = (cached, pub, now)
        return self._pos_sib[0], self._pos_sib[1]

    def counts(self) -> Dict[str, int]:
        now = self.clock()
        try:
            mine = self._q("SELECT COUNT(*) FROM orders WHERE instance = ?", (self.me,))[0][0]
            other = self.sibling_live_rows(now)
            leases = self._q("SELECT COUNT(*) FROM leases WHERE until >= ?", (now,))[0][0]
            return {"mine": int(mine), "sibling": int(other), "leases": int(leases)}
        except Exception as e:
            self._fail(e)
            return {}


def primary_state(reg: Registry, shared_dir: str, now: Optional[float] = None,
                  fresh_secs: float = 180.0) -> Tuple[str, str]:
    """Whether the mirror may quote, from the primary's side: ("guarded", why)
    -- its heartbeat is fresh and it runs the guard; ("down", why) -- no
    fresh heartbeat and its status file has not moved for fresh_secs: it is
    not running, so it takes nothing (when it starts, it starts guarded or
    refuses: start_refusal); ("unguarded", why) -- it is running (its status
    file moves) without a fresh guarded heartbeat: the mirror must not rest
    anything; ("error", why) -- the registry cannot be read: the guard
    refuses every send anyway (fail closed), so the book stays as it is."""
    now = time.time() if now is None else now
    try:
        b = reg.beats().get(PRIMARY)
    except Exception as e:
        return "error", reg._fail(e)
    if b is not None and now - float(b["ts"] or 0) <= fresh_secs:
        if b["guard"]:
            return "guarded", f"primary heartbeat {now - float(b['ts']):.0f}s ago, guarded"
        return "unguarded", "the primary's heartbeat says it runs WITHOUT the guard"
    try:
        age = now - os.path.getmtime(os.path.join(shared_dir, STATUS_FILE))
    except OSError:
        age = None
    if age is not None and age <= fresh_secs:
        return "unguarded", (f"the primary is running (its status file moved {age:.0f}s "
                             f"ago) with no guarded heartbeat")
    return "down", ("the primary is not running (no heartbeat"
                    + (f", status file {age:.0f}s old)" if age is not None else ")"))


def start_refusal(reg: Optional[Registry], instance: str, sibling: str,
                  key_id: str, fresh_secs: float = 180.0) -> Optional[str]:
    """Why this instance must not start live, from the registry, or None.
    Unguarded (sibling ""): refused while another instance is quoting -- a
    fresh heartbeat, or orders of its that have not expired. Guarded: refused
    when another instance signs with the same key."""
    if reg is None:
        return None
    now = reg.clock()
    beats = reg.beats()
    if not sibling:
        fresh = [i for i, b in beats.items() if now - float(b["ts"] or 0) <= fresh_secs]
        rows = reg.sibling_live_rows(now)
        if fresh or rows:
            return (f"instance {', '.join(sorted(fresh)) or '?'} is quoting on another account"
                    f" ({rows} of its orders in {reg.path}) and this instance would run "
                    f"WITHOUT the cross-account guard: start it with IMM_SIBLING="
                    f"{(sorted(fresh) or ['b'])[0]}, or stop the other first")
        return None
    for inst, b in beats.items():
        if b["key_id"] and key_id and b["key_id"] == key_id:
            return (f"instance {inst} signs with the same Kalshi key ({key_id[:8]}...): "
                    f"two instances on one account would trade each other's book")
    return None


def same_account_keys(sign_key: str, keys: Iterable[str],
                      their_sign_key: str, their_keys: Iterable[str]) -> Set[str]:
    """The key ids two accounts share -- none unless they are ONE account: a
    key id belongs to one account for good, and every key that signs for an
    account is in that account's list. Each side's signing key is added to
    its list, so a list that could not be read still counts its own key."""
    mine = {str(k) for k in keys if k} | ({sign_key} if sign_key else set())
    theirs = {str(k) for k in their_keys if k} | ({their_sign_key} if their_sign_key else set())
    return mine & theirs


def account_refusal(reg: Optional[Registry], sign_key: str, keys: Iterable[str],
                    fresh_secs: float = 180.0, running_only: bool = False
                    ) -> Optional[str]:
    """Why this instance's account is another instance's, from the accounts
    the others published (Registry.publish_account), or None.

    running_only (the primary's start): another instance's account counts
    only while its heartbeat is fresh -- a stopped mirror cannot trade, and
    its row may be from a run fixed since. The mirror's start counts every
    row: a key id never moves to another account, so even an old row of the
    primary's names the primary's account. No row (an instance that never
    passed this check) cannot refuse: that instance's own start checks this
    pair when it starts."""
    if reg is None:
        return None
    keys = [str(k) for k in keys if k]
    now = reg.clock()
    beats = reg.beats() if running_only else {}
    for inst, acct in sorted(reg.accounts().items()):
        if running_only:
            b = beats.get(inst)
            if b is None or now - float(b["ts"] or 0) > fresh_secs:
                continue
        hit = same_account_keys(sign_key, keys, acct["sign_key"], acct["keys"])
        if hit:
            return (f"this account's API keys and instance {inst}'s share "
                    f"{', '.join(sorted(h[:8] + '...' for h in hit))}: both instances "
                    f"sign into ONE Kalshi account and would trade each other's book")
    return None


# ---------------------------------------------------------------------------
# input sync (the mirror copies the primary's inputs)
# ---------------------------------------------------------------------------

class InputSync:
    """Copy INPUT_FILES from the primary's status dir into this one: a file
    the primary has is copied when its mtime or size differ (copy2 keeps the
    mtime, so an unchanged file is never copied twice), atomically (a temp
    file, then os.replace); a file the primary does not have is removed here
    (a stop lifted there is lifted here). Never against a dir that does not
    look like the primary's (no STATUS_FILE): an unreadable or moved dir must
    not read as "every stop lifted"."""

    def __init__(self, src_dir: str, dst_dir: str, names: Iterable[str] = INPUT_FILES):
        self.src = src_dir
        self.dst = dst_dir
        self.names = tuple(names)
        self.passes = 0

    def run(self) -> Dict[str, object]:
        out: Dict[str, object] = {"copied": [], "removed": [], "errors": [], "skipped": ""}
        same = os.path.normcase(os.path.abspath(self.src)) == \
            os.path.normcase(os.path.abspath(self.dst))
        if same:
            out["skipped"] = "source and destination are the same dir"
            return out
        if not os.path.isfile(os.path.join(self.src, STATUS_FILE)):
            out["skipped"] = f"{self.src} has no {STATUS_FILE}: not the primary's dir"
            return out
        self.passes += 1
        for rel in self.names:
            parts = rel.split("/")
            s = os.path.join(self.src, *parts)
            d = os.path.join(self.dst, *parts)
            try:
                st = os.stat(s)
            except FileNotFoundError:
                if os.path.lexists(d):
                    try:
                        os.remove(d)
                        out["removed"].append(rel)
                    except OSError as e:
                        out["errors"].append(f"{rel}: remove {type(e).__name__}: {e}")
                continue
            except OSError as e:
                out["errors"].append(f"{rel}: {type(e).__name__}: {e}")
                continue
            try:
                dt = os.stat(d)
                if dt.st_mtime_ns == st.st_mtime_ns and dt.st_size == st.st_size:
                    continue
            except FileNotFoundError:
                pass
            except OSError as e:
                out["errors"].append(f"{rel}: {type(e).__name__}: {e}")
                continue
            tmp = d + ".mirror-tmp"
            try:
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copy2(s, tmp)
                os.replace(tmp, d)
                out["copied"].append(rel)
            except OSError as e:
                out["errors"].append(f"{rel}: copy {type(e).__name__}: {e}")
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        return out
