#!/usr/bin/env python3
"""Unit tests for crypto_annual_mm.py (no network, no real orders).

Run:  python -m unittest test_crypto_annual_mm -v
All crypto fleets together (the isolation tests are the point of doing so):
      python -m unittest test_crypto_touch_mm test_crypto_touch_mm_weekly \
          test_crypto_updown_mm test_crypto_annual_mm
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import contextlib
import io
import math
import random
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import crypto_touch_mm as mm
import crypto_updown_mm as ud
import crypto_annual_mm as ann

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
YEAR_OPEN = datetime(2026, 1, 2, 23, 0, tzinfo=timezone.utc)
YEAR_END = datetime(2027, 1, 1, 5, 0, tzinfo=timezone.utc)
T_DAYS = (YEAR_END - NOW).total_seconds() / 86400.0     # ~149 days
BTC = ann.ASSETS["BTC"]

EV_MAXY = "KXBTCMAXY-26DEC31"
EV_MINY = "KXBTCMINY-27JAN01"
EV_Y = "KXBTCY-27JAN0100"


def _frozen(fixed):
    class _DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz else fixed.replace(tzinfo=None)
    return _DT


@contextlib.contextmanager
def frozen(fixed=NOW):
    stub = _frozen(fixed)
    with mock.patch.object(ud, "datetime", stub), mock.patch.object(mm, "datetime", stub):
        yield


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def touch_mkt(strike, direction="max", event=EV_MAXY, open_dt=None, end_dt=None,
              ticker=None, status="active"):
    open_dt = open_dt or YEAR_OPEN
    end_dt = end_dt or YEAR_END
    if direction == "max":
        st, floor, cap = "greater", strike, None
    else:
        st, floor, cap = "less", None, strike
    # expected_expiration runs 300s after close on the real listings — see
    # the updown suite's mkt() note.
    return {"ticker": ticker or f"{event}-{strike:g}", "event_ticker": event,
            "status": status, "market_type": "binary", "strike_type": st,
            "floor_strike": floor, "cap_strike": cap,
            "open_time": iso(open_dt), "close_time": iso(end_dt),
            "expected_expiration_time": iso(end_dt + timedelta(seconds=300))}


def term_mkt(shape, floor=None, cap=None, event=EV_Y, ticker=None,
             open_dt=None, end_dt=None, yes_sub_title=None):
    open_dt = open_dt or YEAR_OPEN
    end_dt = end_dt or YEAR_END
    m = {"ticker": ticker or f"{event}-T{floor if floor is not None else cap}",
         "event_ticker": event, "status": "active", "market_type": "binary",
         "strike_type": shape, "floor_strike": floor, "cap_strike": cap,
         "open_time": iso(open_dt), "close_time": iso(end_dt),
         "expected_expiration_time": iso(end_dt + timedelta(seconds=300))}
    if yes_sub_title:
        m["yes_sub_title"] = yes_sub_title
    return m


def candles(n=400, interval_minutes=1440, sigma_bar=0.02, seed=3, start=100000.0):
    rng = random.Random(seed)
    out, px, ts = [], start, 1_700_000_000
    for _ in range(n):
        px *= math.exp(rng.gauss(0, sigma_bar))
        out.append((ts, px, px * 1.001, px * 0.999))
        ts += interval_minutes * 60
    return out


class FakeClient:
    """Like the updown suite's, but markets are keyed BY SERIES — the annual
    bot's discovery iterates three series per asset."""

    def __init__(self, markets_by_series=None, event_list=None, positions=None,
                 orderbook=None):
        self.markets_by_series = markets_by_series or {}
        self.event_list = event_list or []
        self.positions = positions or {}
        self.orderbook = orderbook or {"orderbook": {"yes": [[40, 50]], "no": [[45, 50]]}}
        self.get_markets_calls, self.get_events_calls = [], []
        self.orderbook_calls, self.position_calls = [], []
        self.cancelled, self.created = [], []
        self.orders_by_event = {}

    def get_markets(self, **kw):
        self.get_markets_calls.append(kw)
        return {"markets": self.markets_by_series.get(kw.get("series_ticker"), []),
                "cursor": None}

    def get_events(self, **kw):
        self.get_events_calls.append(kw)
        return {"events": [{"event_ticker": t} for t in self.event_list
                           if t.split("-", 1)[0] == kw.get("series_ticker")]}

    def get_orders(self, **kw):
        return {"orders": self.orders_by_event.get(kw.get("event_ticker"), []),
                "cursor": None}

    def get_order(self, order_id):
        return {"order": {"status": "canceled"}}

    def create_order(self, **kw):
        self.created.append(kw)
        return {"order": {"order_id": f"fake-{len(self.created)}"}}

    def cancel_order(self, order_id):
        self.cancelled.append(order_id)
        return {}

    def get_positions(self, **kw):
        self.position_calls.append(kw)
        return {"market_positions": [
            {"ticker": t, "position": p}
            for t, p in self.positions.get(kw.get("event_ticker"), {}).items()]}

    def get_orderbook(self, ticker, **kw):
        self.orderbook_calls.append(ticker)
        return self.orderbook

    def __getattr__(self, name):
        raise AssertionError(f"unexpected client call: {name}")


def bot(client=None, live=False):
    return ann.AnnualMarketMaker(BTC, client or FakeClient(), live=live)


@contextlib.contextmanager
def priced(spot=100000.0, sigma_bar=0.02):
    with frozen(), \
         mock.patch.object(mm, "fetch_live_price", return_value=spot), \
         mock.patch.object(mm, "fetch_ohlc",
                           side_effect=lambda cfg, iv: candles(400, iv, sigma_bar)):
        yield


# ---------------------------------------------------------------------------
# Model dispatch: series decides the model, never strike_type
# ---------------------------------------------------------------------------

class TestKindDispatch(unittest.TestCase):
    def test_event_tickers_resolve_to_kinds(self):
        kinds = ann.annual_series_for("BTC")
        self.assertEqual(ann.kind_for_event("KXBTCMAXY-26DEC31", kinds), "touch_max")
        self.assertEqual(ann.kind_for_event("KXBTCMINY-27JAN01", kinds), "touch_min")
        self.assertEqual(ann.kind_for_event("KXBTCY-27JAN0100", kinds), "terminal")
        self.assertIsNone(ann.kind_for_event("KXBTCD-26AUG0517", kinds))
        self.assertIsNone(ann.kind_for_event("", kinds))

    def test_bnb_asset_infix_event_ticker(self):
        # Observed live 2026-08-13: KXBNBMAXY events carry an asset infix.
        kinds = ann.annual_series_for("BNB")
        self.assertEqual(ann.kind_for_event("KXBNBMAXY-BNB-26DEC31", kinds), "touch_max")

    def test_sol_terminal_series_is_kxsold26(self):
        kinds = ann.annual_series_for("SOL")
        self.assertEqual(kinds.get("KXSOLD26"), "terminal")
        self.assertNotIn("KXSOLY", kinds)
        self.assertEqual(ann.kind_for_event("KXSOLD26-27JAN0100", kinds), "terminal")
        # KXSOLD26 must never be confused with the KXSOLD above/below series.
        self.assertIsNone(ann.kind_for_event("KXSOLD-26AUG0517", kinds))

    def test_every_fleet_asset_has_three_series(self):
        for asset in ann.ASSETS:
            kinds = ann.annual_series_for(asset)
            self.assertEqual(sorted(kinds.values()),
                             ["terminal", "touch_max", "touch_min"], asset)

    def test_touch_strikes_never_priced_terminally_and_vice_versa(self):
        """A MAXY market and a Y-series T-rung carry IDENTICAL fields
        (strike_type=greater + floor_strike) — only the event ticker separates
        a ~2x-mispricing. Same strike, same shape, different kind."""
        kinds = ann.annual_series_for("BTC")
        self.assertEqual(ann.kind_for_event(EV_MAXY, kinds), "touch_max")
        self.assertEqual(ann.kind_for_event(EV_Y, kinds), "terminal")


class TestTouchVsTerminalAtAnnualHorizon(unittest.TestCase):
    def test_touch_is_about_double_terminal(self):
        spot, sigma = 100000.0, 0.02
        for z in (0.5, 1.0, 1.5):
            strike = spot * math.exp(z * sigma * math.sqrt(T_DAYS))
            touch = mm.touch_prob(spot, strike, sigma, T_DAYS, "max")
            term = ud.terminal_prob(spot, strike, sigma, T_DAYS)
            self.assertGreater(touch / term, 1.7, f"z={z}")
            self.assertLess(touch / term, 2.3, f"z={z}")

    def test_models_disagree_in_cents_where_it_matters(self):
        spot, sigma = 100000.0, 0.02
        strike = spot * math.exp(0.8 * sigma * math.sqrt(T_DAYS))
        touch_c = round(100 * mm.touch_prob(spot, strike, sigma, T_DAYS, "max"))
        term_c = round(100 * ud.terminal_prob(spot, strike, sigma, T_DAYS))
        self.assertGreaterEqual(touch_c - term_c, 15)


# ---------------------------------------------------------------------------
# Terminal rung shapes: greater / less / between / custom
# ---------------------------------------------------------------------------

class TestTerminalFairProb(unittest.TestCase):
    spot, sigma = 100000.0, 0.02

    def prob(self, m):
        out = ann.terminal_fair_prob(m, self.spot, self.sigma, T_DAYS)
        return None if out is None else out[0]

    def test_greater_and_less_are_complements(self):
        k = 105000.0
        pg = self.prob(term_mkt("greater", floor=k))
        pl = self.prob(term_mkt("less", cap=k))
        self.assertAlmostEqual(pg + pl, 1.0, places=12)

    def test_partition_sums_to_one(self):
        """A full Y-event ladder — lower tail, range buckets, upper tail — is
        a partition of the terminal price line; the fairs must telescope to 1
        exactly (this is what makes the between formula the right one)."""
        cuts = [80000.0, 90000.0, 100000.0, 110000.0, 120000.0]
        rungs = [term_mkt("less", cap=cuts[0])]
        rungs += [term_mkt("between", floor=lo, cap=hi)
                  for lo, hi in zip(cuts, cuts[1:])]
        rungs += [term_mkt("greater", floor=cuts[-1])]
        total = sum(self.prob(m) for m in rungs)
        self.assertAlmostEqual(total, 1.0, places=12)

    def test_between_peaks_at_the_money(self):
        at = self.prob(term_mkt("between", floor=95000, cap=105000))
        away = self.prob(term_mkt("between", floor=125000, cap=135000))
        self.assertGreater(at, away)

    def test_display_strikes(self):
        _p, k = ann.terminal_fair_prob(term_mkt("greater", floor=110000),
                                       self.spot, self.sigma, T_DAYS)
        self.assertEqual(k, 110000)
        _p, k = ann.terminal_fair_prob(term_mkt("less", cap=90000),
                                       self.spot, self.sigma, T_DAYS)
        self.assertEqual(k, 90000)
        _p, k = ann.terminal_fair_prob(term_mkt("between", floor=90000, cap=100000),
                                       self.spot, self.sigma, T_DAYS)
        self.assertEqual(k, 95000)

    def test_malformed_rungs_return_none(self):
        self.assertIsNone(self.prob(term_mkt("greater", floor=None)))
        self.assertIsNone(self.prob(term_mkt("less", cap=None)))
        self.assertIsNone(self.prob(term_mkt("between", floor=100000, cap=90000)))
        self.assertIsNone(self.prob(term_mkt("between", floor=None, cap=90000)))
        self.assertIsNone(self.prob(term_mkt("weird", floor=100000)))

    def test_custom_rung_uses_the_validated_ticker_recovery(self):
        good = term_mkt("custom", ticker=f"{EV_Y}-T110000",
                        yes_sub_title="$110,000 or above")
        bad = term_mkt("custom", ticker=f"{EV_Y}-T110000",
                       yes_sub_title="$99,000 or above")   # disagrees with ticker
        self.assertIsNotNone(self.prob(good))
        self.assertIsNone(self.prob(bad))


# ---------------------------------------------------------------------------
# Event selection: annual windows only
# ---------------------------------------------------------------------------

class TestAnnualSelection(unittest.TestCase):
    def test_annual_window_classifies_and_selects(self):
        views = ud.build_event_views([touch_mkt(120000)], NOW)
        self.assertEqual(views[0].cadence, "annual")
        self.assertEqual(ud.select_events(views, ("annual",), NOW), views)

    def test_weekly_scale_window_is_rejected(self):
        wk = [touch_mkt(120000, open_dt=NOW - timedelta(days=5),
                        end_dt=NOW + timedelta(days=2))]
        views = ud.build_event_views(wk, NOW)
        self.assertEqual(views[0].cadence, "weekly")
        self.assertEqual(ud.select_events(views, ("annual",), NOW), [])

    def test_last_day_stand_down(self):
        soon = [touch_mkt(120000, end_dt=NOW + timedelta(hours=12))]
        views = ud.build_event_views(soon, NOW)
        self.assertEqual(views[0].cadence, "annual")
        self.assertEqual(ud.select_events(views, ("annual",), NOW), [])


# ---------------------------------------------------------------------------
# The YTD breach guard
# ---------------------------------------------------------------------------

def guarded_bot(daily_candles, sigma=0.02):
    b = bot()
    b.state.daily_candles = daily_candles
    b.state.sigma_daily = sigma
    return b


def spike_candle(when_utc, high, low):
    ts = int(when_utc.timestamp())
    mid = (high + low) / 2.0
    return (ts, mid, high, low)


class TestBreachGuard(unittest.TestCase):
    FEB = datetime(2026, 2, 10, tzinfo=timezone.utc)

    def band(self, b, markets, spot=100000.0):
        view = ud.build_event_views(markets, NOW)[0]
        return b.quotable_markets(view, spot, NOW, NOW.timestamp())

    def test_touched_strike_is_benched(self):
        b = guarded_bot([spike_candle(self.FEB, 120000, 90000)])
        rows = self.band(b, [touch_mkt(115000)])          # Feb high crossed it
        self.assertEqual(rows, [])
        self.assertTrue(any(r.startswith("breached") for r in b.a.skip_counts))

    def test_untouched_strike_still_quotes(self):
        b = guarded_bot([spike_candle(self.FEB, 120000, 90000)])
        rows = self.band(b, [touch_mkt(125000)])
        self.assertEqual(len(rows), 1)

    def test_min_side_uses_the_low(self):
        b = guarded_bot([spike_candle(self.FEB, 120000, 70000)])
        benched = self.band(b, [touch_mkt(75000, direction="min", event=EV_MINY)])
        self.assertEqual(benched, [])
        b2 = guarded_bot([spike_candle(self.FEB, 120000, 90000)])
        alive = self.band(b2, [touch_mkt(85000, direction="min", event=EV_MINY)])
        self.assertEqual(len(alive), 1)

    def test_strike_listed_after_the_spike_is_not_benched(self):
        """Measurement runs from market ISSUANCE: a rung listed in March is
        not touched by a February spike."""
        b = guarded_bot([spike_candle(self.FEB, 120000, 90000)])
        march = datetime(2026, 3, 15, tzinfo=timezone.utc)
        rows = self.band(b, [touch_mkt(115000, open_dt=march)])
        self.assertEqual(len(rows), 1)

    def test_session_extreme_gates_immediately(self):
        """A touch seen on the live price benches the strike even with no
        candle covering it yet."""
        b = guarded_bot([])
        view = ud.build_event_views([touch_mkt(115000)], NOW)[0]
        b.quotable_markets(view, 116000.0, NOW, NOW.timestamp())   # spike seen
        rows = b.quotable_markets(view, 100000.0, NOW, NOW.timestamp())
        self.assertEqual(rows, [])

    def test_terminal_rungs_are_never_breach_benched(self):
        # Terminal markets settle at year end regardless of the path.
        b = guarded_bot([spike_candle(self.FEB, 120000, 90000)])
        rows = self.band(b, [term_mkt("greater", floor=105000)])
        self.assertEqual(len(rows), 1)

    def test_unknown_event_prices_nothing(self):
        b = guarded_bot([])
        rows = self.band(b, [touch_mkt(120000, event="KXWEIRD-26DEC31")])
        self.assertEqual(rows, [])
        self.assertIn("event from unrecognized series", b.a.skip_counts)


# ---------------------------------------------------------------------------
# Full dry-run cycles
# ---------------------------------------------------------------------------

def three_series_markets():
    return {
        "KXBTCMAXY": [touch_mkt(120000)],
        "KXBTCMINY": [touch_mkt(80000, direction="min", event=EV_MINY)],
        "KXBTCY": [term_mkt("greater", floor=100000)],
    }


class TestRunCycle(unittest.TestCase):
    def test_idle_when_nothing_open(self):
        b = bot(FakeClient())
        with priced():
            b.run_cycle()
        self.assertIn("no open annual event", b.u.idle_reason)
        self.assertEqual(b.poll_interval(), ann.IDLE_POLL_SECS)
        self.assertEqual(b.state.sim_orders, {})

    def test_quotes_all_three_series_at_once(self):
        c = FakeClient(markets_by_series=three_series_markets())
        b = bot(c)
        with priced():
            b.run_cycle()
        self.assertEqual(len(b.u.events), 3)
        quoted = {o["ticker"].rsplit("-", 1)[0] for o in b.state.sim_orders.values()}
        self.assertEqual(quoted, {EV_MAXY, EV_MINY, EV_Y})
        self.assertEqual(len(c.position_calls), 3)   # one read per event
        fetched = {kw.get("series_ticker") for kw in c.get_markets_calls}
        self.assertEqual(fetched, set(ann.annual_series_for("BTC")))

    def test_ladder_is_the_live_pilot_shape(self):
        """Pins the deployed config: 3 levels x 3 contracts (3x1 until Jack
        2026-11-01 "3x"), 3c off fair, 2c apart, joining and never leading.
        Changing any of these is a size change on a live bot and should have
        to break a test first."""
        c = FakeClient(markets_by_series={"KXBTCY": [term_mkt("greater", floor=100000)]})
        b = bot(c)
        with priced():
            b.run_cycle()
        placed = list(b.state.sim_orders.values())
        bids = sorted((o["yes_price"] for o in placed if o["book_side"] == "bid"),
                      reverse=True)
        asks = sorted(o["yes_price"] for o in placed if o["book_side"] == "ask")
        self.assertEqual(len(bids), 3)
        self.assertEqual(len(asks), 3)
        self.assertTrue(all(o["remaining_count"] == 3 for o in placed))
        self.assertLessEqual(bids[0], 40)      # external bid; join, never lead
        self.assertGreaterEqual(asks[0], 55)   # external ask = 100-45
        self.assertEqual([b1 - b2 for b1, b2 in zip(bids, bids[1:])],
                         [ann.LEVEL_SPACING_CENTS] * 2)
        self.assertEqual([a2 - a1 for a1, a2 in zip(asks, asks[1:])],
                         [ann.LEVEL_SPACING_CENTS] * 2)

    def test_divergence_stand_down(self):
        """Fair far from a two-sided book's mid -> we'd be taking a view; the
        deep OTM strike prices ~27c against a 47.5c mid and gets nothing."""
        c = FakeClient(markets_by_series={"KXBTCMAXY": [touch_mkt(120000),
                                                        touch_mkt(160000)]})
        b = bot(c)
        with priced():
            b.run_cycle()
        quoted = {o["ticker"] for o in b.state.sim_orders.values()}
        self.assertIn(f"{EV_MAXY}-120000", quoted)
        self.assertNotIn(f"{EV_MAXY}-160000", quoted)

    def test_at_most_three_contracts_rest_per_market_side(self):
        c = FakeClient(markets_by_series=three_series_markets())
        b = bot(c)
        with priced():
            b.run_cycle()
        totals = {}
        for o in b.state.sim_orders.values():
            key = (o["ticker"], o["book_side"])
            totals[key] = totals.get(key, 0) + o["remaining_count"]
        self.assertTrue(totals)
        self.assertLessEqual(max(totals.values()),
                             ann.NUM_LEVELS * ann.CONTRACTS_PER_LEVEL)


# ---------------------------------------------------------------------------
# Fleet isolation: annual settings must never leak into the siblings
# ---------------------------------------------------------------------------

class TestFleetIsolation(unittest.TestCase):
    def test_pilot_settings_are_pinned(self):
        # 3x3 and 120/600/1200 since 2026-11-01 (Jack "3x"; 3x1, 40/200/400 before)
        self.assertEqual((ann.NUM_LEVELS, ann.CONTRACTS_PER_LEVEL), (3, 3))
        self.assertEqual((ann.QUOTE_OFFSET_CENTS, ann.LEVEL_SPACING_CENTS), (3, 2))
        self.assertEqual((ann.MAX_POSITION_CONTRACTS, ann.MAX_EVENT_CONTRACTS,
                          ann.MAX_ASSET_CONTRACTS), (120, 600, 1200))
        self.assertEqual((ann.SKIP_FAIR_BELOW_CENTS, ann.SKIP_FAIR_ABOVE_CENTS), (10, 90))
        self.assertEqual(ann.MAX_FAIR_DIVERGENCE_CENTS, 15)
        self.assertEqual(ann.POLL_SECS, 60)

    def test_annual_class_attrs_do_not_touch_the_updown_fleet(self):
        self.assertEqual(ann.AnnualMarketMaker.contracts_per_level, 3)
        self.assertEqual(ud.UpDownMarketMaker.contracts_per_level, 1)
        # the updown fleet's per-tenor daily tables must not leak in here
        self.assertEqual(ann.AnnualMarketMaker.contracts_per_level_by_cadence, {})
        self.assertEqual(ann.AnnualMarketMaker.num_levels_by_cadence, {})
        self.assertEqual(ann.AnnualMarketMaker.quote_offset_by_cadence, {})
        self.assertEqual(ann.AnnualMarketMaker.quote_offset_by_asset_cadence, {})
        # v1.1: the annual skew table is its OWN (not the updown daily entry)
        self.assertEqual(ann.AnnualMarketMaker.skew_by_cadence, {"annual": (4.0, 180.0)})
        self.assertNotIn("daily", ann.AnnualMarketMaker.skew_by_cadence)
        self.assertEqual(ann.AnnualMarketMaker.momo_cadences, ())
        self.assertEqual(ud.UpDownMarketMaker.contracts_per_level_by_cadence,
                         {"daily": 1})
        self.assertEqual(ud.UpDownMarketMaker.num_levels_by_cadence, {"daily": 1})
        self.assertEqual(ann.AnnualMarketMaker.num_levels_by_asset_cadence, {})
        self.assertEqual(ud.UpDownMarketMaker.num_levels_by_asset_cadence,
                         {("BTC", "daily"): 1, ("BTC", "weekly"): 0})
        self.assertEqual(ud.UpDownMarketMaker.quote_offset_by_cadence,
                         {"daily": 5, "weekly": 5})
        self.assertEqual(ann.AnnualMarketMaker.max_asset, 1200)
        self.assertEqual(ud.UpDownMarketMaker.max_asset, 800)
        self.assertEqual(ann.AnnualMarketMaker.poll_secs, 60)
        self.assertEqual(ud.UpDownMarketMaker.poll_secs, 30)

    def test_monthly_fleet_globals_untouched(self):
        # 3x8 since 2026-11-01 (Jack "1.5x now"); 3x5 from 2026-08-22 (Jack
        # "return to 3x5"; was 5x12 from 8/5)
        self.assertEqual(mm.NUM_LEVELS, 3)
        self.assertEqual(mm.CONTRACTS_PER_LEVEL, 8)
        self.assertEqual(mm.QUOTE_OFFSET_CENTS, 5)

    def test_own_order_prefix_and_status_dir(self):
        self.assertEqual(ann.CLIENT_ORDER_PREFIX, "cay")
        self.assertNotEqual(ann.CLIENT_ORDER_PREFIX, ud.CLIENT_ORDER_PREFIX)
        self.assertNotEqual(ann.CLIENT_ORDER_PREFIX, mm.CLIENT_ORDER_PREFIX)
        self.assertIn("crypto-annual", ann.STATUS_DIR)
        self.assertNotEqual(ann.STATUS_DIR, ud.STATUS_DIR)
        self.assertNotEqual(ann.STATUS_DIR, mm.STATUS_DIR)



# ---------------------------------------------------------------------------
# v1.1 risk rules on the ANNUAL fleet (Jack 2026-09-12 "add to weekly and annual
# bots too"): vol shrinkage (via the monthly estimator this bot reuses), ask
# floor, $-at-risk cap, skew back-off + reduce-only. Live values pinned here.
# ---------------------------------------------------------------------------

class _BookByTicker(FakeClient):
    """FakeClient with a per-ticker (bid, ask) book; unknown tickers get 40/55."""

    def __init__(self, books, **kw):
        super().__init__(**kw)
        self.books = books or {}

    def get_orderbook(self, ticker, **kw):
        self.orderbook_calls.append(ticker)
        bb, ba = self.books.get(ticker, (40, 55))
        return {"orderbook": {"yes": [[bb, 50]], "no": [[100 - ba, 50]]}}


def _touch_cycle(probs, positions=None, books=None):
    """Dry cycle on MAXY touch strikes with touch_prob pinned per strike ->
    (bids, asks, bot) with sorted YES-price lists per ticker. `books` maps
    ticker -> (ext bid, ext ask); a cheap strike needs a cheap book or the
    15c divergence guard benches it before the rules run."""
    mkts = [touch_mkt(k) for k in sorted(probs)]
    c = _BookByTicker(books, markets_by_series={"KXBTCMAXY": mkts}, positions=positions or {})
    b = bot(c)
    with priced(), mock.patch.object(mm, "touch_prob",
                                     side_effect=lambda spot, strike, sigma, t, d="max": probs[strike]):
        b.run_cycle()
    bids, asks = {}, {}
    for o in b.state.sim_orders.values():
        (bids if o["book_side"] == "bid" else asks).setdefault(o["ticker"], []).append(o["yes_price"])
    return ({t: sorted(v, reverse=True) for t, v in bids.items()},
            {t: sorted(v) for t, v in asks.items()}, b)


class TestAnnualRiskRules(unittest.TestCase):
    def test_live_values_are_pinned(self):
        self.assertEqual(ann.MODEL_VERSION, "crypto_annual_mm_v1.1")
        self.assertEqual(ann.VOL_SHRINK_W, 0.25)
        self.assertEqual(ann.ASK_MIN_FAIR_CENTS, 15)
        # x3 with the 3x3 ladder (Jack 2026-11-01 "3x"; $60 / 60 / 120 before)
        self.assertEqual(ann.MAX_EVENT_RISK_DOLLARS, 180.0)
        self.assertEqual((ann.SKEW_MAX_CENTS, ann.SKEW_FULL_AT_CONTRACTS), (4.0, 180.0))
        self.assertEqual(ann.REDUCE_ONLY_AT_CONTRACTS, 360.0)
        m = ann.AnnualMarketMaker
        self.assertEqual(m.vol_shrink_w, 0.25)
        self.assertEqual(m.ask_min_fair_by_cadence, {"annual": 15})
        self.assertEqual(m.max_event_risk_by_cadence, {"annual": 180.0})
        self.assertEqual(m.skew_by_cadence, {"annual": (4.0, 180.0)})
        self.assertEqual(m.skew_backoff_cadences, ("annual",))
        self.assertEqual(m.reduce_only_by_cadence, {"annual": 360.0})
        # the updown fleet's own tables are not disturbed by the annual values
        self.assertEqual(ud.UpDownMarketMaker.max_event_risk_by_cadence, {"weekly": 120.0})
        self.assertEqual(ud.UpDownMarketMaker.vol_shrink_w, 0.5)
        self.assertEqual(ud.UpDownMarketMaker.skew_backoff_cadences, ("weekly",))

    def test_refresh_vol_shrinks_toward_the_long_run_median(self):
        b = bot()
        rows = candles(400, 1440, 0.02)
        with mock.patch.object(mm, "fetch_ohlc", return_value=rows):
            b.refresh_vol(0.0, NOW)
        closes = [c for _t, c, _h, _l in rows]     # synthetic stamps are years old: none dropped
        raw = mm.blended_daily_vol(closes)
        med = mm.long_run_median_vol(closes)
        self.assertEqual(b.state.sigma_raw, raw)
        self.assertEqual(b.state.sigma_median, med)
        self.assertAlmostEqual(b.state.sigma_daily, math.sqrt(0.25 * raw ** 2 + 0.75 * med ** 2),
                               places=12)
        self.assertEqual(b.sigma_for_horizon(100.0, 0.0), b.state.sigma_daily)

    def test_ask_floor_bids_only_between_10_and_15c(self):
        cheap, mid = f"{EV_MAXY}-130000", f"{EV_MAXY}-120000"
        bids, asks, _ = _touch_cycle({120000: 0.5, 130000: 0.12}, books={cheap: (8, 12)})
        self.assertNotIn(cheap, asks)                 # fair 12 < 15: no asks
        self.assertEqual(bids[cheap], [8, 6, 4])      # bids still rest (fair-3, joining the 8 bid)
        self.assertEqual(asks[mid], [55, 57, 59])     # fair 50: join the 55 ask
        self.assertEqual(bids[mid], [40, 38, 36])

    def test_reduce_only_long_blocks_new_bids(self):
        cheap, mid = f"{EV_MAXY}-130000", f"{EV_MAXY}-120000"
        probs = {120000: 0.5, 130000: 0.12}
        ro = ann.AnnualMarketMaker.reduce_only_by_cadence["annual"]          # 360
        bids, asks, _ = _touch_cycle(probs, positions={EV_MAXY: {cheap: ro - 60}})   # under
        self.assertIn(mid, bids)
        bids, asks, _ = _touch_cycle(probs, positions={EV_MAXY: {cheap: ro + 30}})   # past it
        self.assertEqual(bids, {})
        self.assertIn(mid, asks)

    def test_risk_cap_blocks_asks_across_the_event(self):
        """Three 100-contract shorts stay inside the 120/market cap but put
        $225 at risk (> $180): every strike's sell room is zero while bids
        still quote. At 60 each ($135) the nearest strike sells again."""
        t20, t25, t30 = (f"{EV_MAXY}-{k}" for k in (140000, 130000, 120000))
        probs = {120000: 0.30, 130000: 0.25, 140000: 0.20}
        books = {t30: (26, 30), t25: (21, 25), t20: (16, 20)}   # inside the 15c divergence guard
        m = ann.AnnualMarketMaker
        self.assertLessEqual(100, m.max_position)
        self.assertLess(300, m.reduce_only_by_cadence["annual"])
        self.assertGreater(100 * 2.25, m.max_event_risk_by_cadence["annual"])
        short = {EV_MAXY: {t20: -100.0, t25: -100.0, t30: -100.0}}   # net -300 < reduce-only 360
        bids, asks, b = _touch_cycle(probs, positions=short, books=books)
        self.assertEqual(asks, {})
        self.assertEqual(set(bids), {t20, t25, t30})
        self.assertAlmostEqual(b.state.risk_short, 100 * (0.8 + 0.75 + 0.7))
        lighter = {EV_MAXY: {t20: -60.0, t25: -60.0, t30: -60.0}}      # $135: room left
        bids, asks, _ = _touch_cycle(probs, positions=lighter, books=books)
        self.assertIn(t30, asks)                                       # nearest-to-50c quotes first

    def test_skew_backoff_only_moves_the_discouraged_side(self):
        cheap, mid = f"{EV_MAXY}-130000", f"{EV_MAXY}-120000"
        books = {mid: (48, 52), cheap: (8, 12)}   # 48/52 sits inside fair+-3 on the 50c strike
        probs = {120000: 0.5, 130000: 0.12}
        flat_b, flat_a, _ = _touch_cycle(probs, books=books)
        self.assertEqual((flat_b[mid], flat_a[mid]), ([47, 45, 43], [53, 55, 57]))
        full = ann.AnnualMarketMaker.skew_by_cadence["annual"][1]          # 180
        long_b, long_a, _ = _touch_cycle(probs, positions={EV_MAXY: {cheap: full}}, books=books)
        self.assertEqual(long_b[mid], [43, 41, 39])   # bids back off the full 4c
        self.assertEqual(long_a[mid], [53, 55, 57])   # 3c offset = 3c floor: asks cannot come in
        short_b, short_a, _ = _touch_cycle(probs, positions={EV_MAXY: {cheap: -full}}, books=books)
        self.assertEqual(short_a[mid], [57, 59, 61])  # asks back off 4c
        self.assertEqual(short_b[mid], [47, 45, 43])  # bids unchanged

# ---------------------------------------------------------------------------
# The fleet-wide risk gate (crypto_risk, Jack 2026-11-30)
# ---------------------------------------------------------------------------
import json as _rjson                              # noqa: E402
import os as _ros                                  # noqa: E402
import tempfile as _rtemp                          # noqa: E402

import crypto_risk                                 # noqa: E402

_RISK_SANDBOX = {}


def setUpModule():
    """Every bot here reads the gate's status files from an empty temp
    folder and gets beta 1.0, never the live run-logs or candle cache (each
    gate test points its own bot at its own folder and picks the mode)."""
    _RISK_SANDBOX["dir"] = _rtemp.TemporaryDirectory(prefix="crypto_risk_test_")
    _RISK_SANDBOX["old"] = mm.TouchMarketMaker.risk_status_dirs
    mm.TouchMarketMaker.risk_status_dirs = [_RISK_SANDBOX["dir"].name]
    _RISK_SANDBOX["beta"] = mock.patch.object(crypto_risk, "coin_beta", return_value=1.0)
    _RISK_SANDBOX["beta"].start()


def tearDownModule():
    _RISK_SANDBOX["beta"].stop()
    mm.TouchMarketMaker.risk_status_dirs = _RISK_SANDBOX["old"]
    _RISK_SANDBOX["dir"].cleanup()


def _other_bot(folder, asset, pnl, at, name):
    """Another crypto bot's published risk, fresh, in the gate's folder."""
    block = {"asset": asset, "fleet": "other", "at": at.isoformat(timespec="seconds"),
             "pnl": {s: float(pnl.get(s, 0.0)) for s in crypto_risk.SCENARIOS}}
    with open(_ros.path.join(folder, name), "w", encoding="utf-8") as f:
        _rjson.dump({"market": name, "risk": block}, f)


class _ProgramClient(_BookByTicker):
    """...with GET /incentive_programs, by event."""

    def __init__(self, live=(), **kw):
        super().__init__({}, **kw)
        self.live, self.program_reads = set(live), []

    def get(self, path, params=None):
        assert path == "/incentive_programs", path
        ev = params["event_ticker"]
        self.program_reads.append(ev)
        day = timedelta(days=1)
        iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"incentive_programs": [
            {"market_ticker": t, "incentive_type": "liquidity",
             "start_date": iso(NOW - day), "end_date": iso(NOW + day)}
            for t in sorted(self.live) if t.rsplit("-", 1)[0] == ev]}


class TestFixedProgramSizeAnnual(unittest.TestCase):
    """One 200-lot a side on a market while its reward program is live (Jack 2027-01-01
    "200 on crypto"); the $180 an event and direction stays and is shared."""

    class Side(ann.AnnualMarketMaker):
        program_side = 200

    PROBS = {110000: 0.55, 120000: 0.50, 130000: 0.45, 140000: 0.42}

    def _run(self, live, positions=None, risk=180.0, probs=None, cls=None):
        probs = probs or self.PROBS
        mkts = [touch_mkt(k) for k in sorted(probs)]
        c = _ProgramClient(live, markets_by_series={"KXBTCMAXY": mkts}, positions=positions or {})
        b = (cls or self.Side)(BTC, c, live=False)
        b.max_event_risk_by_cadence = {"annual": risk}
        with priced(), mock.patch.object(mm, "touch_prob",
                                         side_effect=lambda s, k, sg, t, d="max": probs[k]):
            b.run_cycle()
        size = {}
        for o in b.state.sim_orders.values():
            size.setdefault((o["ticker"], o["book_side"]), []).append(o["remaining_count"])
        return size, b, c

    def setUp(self):
        self.t = {k: f"{EV_MAXY}-{k}" for k in self.PROBS}

    def test_200_a_side_where_the_dollars_allow(self):
        size, b, c = self._run(self.t.values(), risk=1e6)
        self.assertEqual(size, {(t, s): [200] for t in self.t.values() for s in ("bid", "ask")})
        self.assertEqual(c.program_reads, [EV_MAXY])
        self.assertEqual(b.program_event_cap(b.u.events[0], NOW.timestamp()), 800.0)

    def test_the_180_holds_and_every_strike_keeps_quoting(self):
        size, _b, _c = self._run(self.t.values())
        self.assertEqual(len(size), 8)
        self.assertGreater(min(sum(v) for v in size.values()), 9)       # never under the old ladder
        f = {self.t[k]: p for k, p in self.PROBS.items()}
        self.assertLessEqual(sum(sum(v) * f[t] for (t, s), v in size.items() if s == "bid"), 180)
        self.assertLessEqual(sum(sum(v) * (1 - f[t]) for (t, s), v in size.items() if s == "ask"), 180)

    def test_the_reward_time_limit_holds_only_while_a_program_is_live(self):
        # Jack 2027-01-01: "raise monthly and yearly to 1.5k each. there should be
        # different limits when there are incentive rewards vs normal"
        class Two(self.Side):
            program_event_risk = 1500.0
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            size, b, _c = self._run(self.t.values(), cls=Two)
        self.assertEqual(size, {(t, s): [200] for t in self.t.values() for s in ("bid", "ask")})
        self.assertIn("cap $1500 (reward time; normal $180)", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            size, b, _c = self._run([], cls=Two)
        self.assertEqual(size, self._run([])[0])
        self.assertIn("cap $180", out.getvalue())
        self.assertNotIn("reward time;", out.getvalue())
        held = {EV_MAXY: {self.t[120000]: -350}}          # $175 at risk short
        size, _b, _c = self._run([], cls=Two, positions=held, probs={120000: .5, 130000: .45})
        self.assertLessEqual(sum(sum(v) * .5 for (t, s), v in size.items() if s == "ask"), 6)

    def test_only_a_market_with_a_live_program(self):
        on = self.t[120000]
        size, _b, _c = self._run([on], risk=1e6)
        for (t, _s), v in size.items():
            self.assertEqual(v, [200] if t == on else [3, 3, 3], t)
        size, b, _c = self._run([])
        self.assertTrue(all(v == [3, 3, 3] for v in size.values()))
        self.assertEqual(b.program_event_cap(b.u.events[0], NOW.timestamp()), 600.0)

    def test_no_limit_on_strikes_an_event(self):
        # Jack 2027-01-02: "Remove 8 strikes cap". Nine strikes with no program nearer 50c
        # and three reward strikes past them: all 12 quote, the three at 200.
        probs = {110000 + 1000 * i: p for i, p in enumerate(
            (.52, .50, .48, .46, .44, .43, .42, .41, .40, .38, .37, .36))}
        t = {k: f"{EV_MAXY}-{k}" for k in probs}
        on = [t[119000], t[120000], t[121000]]
        roomy = type("R", (self.Side,), {"max_event": 1000.0})
        size, b, _c = self._run(on, risk=1e6, probs=probs, cls=roomy)
        self.assertEqual({x for x, _s in size}, set(t.values()))
        for (x, _s), v in size.items():
            self.assertEqual(v, [200] if x in on else [3, 3, 3], x)
        # the normal 600 an event is just the three rewards' 200s: they are served first
        size, b, _c = self._run(on, risk=1e6, probs=probs)
        self.assertEqual(b.program_event_cap(b.u.events[0], NOW.timestamp()), 600.0)
        self.assertEqual({k: v for k, v in size.items() if k[0] in on},
                         {(x, s): [200] for x in on for s in ("bid", "ask")})
        # the event's contract room still carries every reward strike: never 200 x 0
        size, b, _c = self._run(t.values(), risk=1e6, probs=probs)
        self.assertEqual(b.program_event_cap(b.u.events[0], NOW.timestamp()), 2400.0)
        self.assertEqual(size, {(x, s): [200] for x in t.values() for s in ("bid", "ask")})
        # a limit set again: the three reward strikes, then the 5 nearest 50c
        eight = type("E", (roomy,), {"max_markets_per_event": ann.strike_limit(8)})
        size, b, _c = self._run(on, risk=1e6, probs=probs, cls=eight)
        self.assertEqual({x for x, _s in size},
                         set(on) | {t[k] for k in (110000, 111000, 112000, 113000, 114000)})

    def test_the_strike_limit_setting(self):
        self.assertEqual(ann.MAX_MARKETS_PER_EVENT, 0)
        self.assertEqual(ann.AnnualMarketMaker.max_markets_per_event, ann.NO_STRIKE_LIMIT)
        self.assertEqual([ann.strike_limit(n) for n in (8, 1, 0, -1)],
                         [8, 1, ann.NO_STRIKE_LIMIT, ann.NO_STRIKE_LIMIT])
        self.assertEqual(ud.UpDownMarketMaker.max_markets_per_event, 8)     # its own, unchanged
        here = _ros.path.dirname(_ros.path.abspath(ann.__file__))
        with open(_ros.path.join(here, "run_crypto_annual_mm.ps1"), encoding="utf-8-sig") as f:
            src = f.read()
        self.assertIn('$MaxStrikes = "0"', src)
        self.assertIn("set CAY_MAX_MARKETS_PER_EVENT=$MaxStrikes&& ", src)   # inside the cmd line

    def test_200_is_the_most_a_market_holds(self):
        t = self.t[120000]
        size, _b, _c = self._run(self.t.values(), positions={EV_MAXY: {t: 150}}, risk=1e6)
        self.assertEqual(size[(t, "bid")], [50])
        self.assertEqual(size[(t, "ask")], [200])

    def test_reduce_only_is_900_while_a_program_is_live_and_360_otherwise(self):
        # Jack 2027-01-01: "Raise to 900 each" (the monthly's line is 900 already)
        class Two(self.Side):
            program_event_risk = 1500.0
            program_reduce_only = 900.0
        t = [self.t[k] for k in sorted(self.t)]
        spread = lambda n: {EV_MAXY: {x: n / 4 for x in t}}
        bids = lambda s: [k for k in s if k[1] == "bid"]
        asks = lambda s: [k for k in s if k[1] == "ask"]
        for net, live, adds in ((400, True, True), (899, True, True), (900, True, False),
                                (359, False, True), (360, False, False), (400, False, False)):
            with self.subTest(net=net, live=live):
                # 300 a market and 2,000 an event, so that only the event's own line can stop it
                big = type("B", (Two,), {"market_cap": lambda s_, *a: 300.0, "max_event": 2000.0})
                for sign, adding, closing in ((1, bids, asks), (-1, asks, bids)):
                    size, _b, _c = self._run(self.t.values() if live else [], cls=big,
                                             positions=spread(sign * net), risk=1e6)
                    self.assertEqual(bool(adding(size)), adds, (net, sign))
                    self.assertTrue(closing(size))          # the way out always quotes
        # with few strikes the event's contract cap (200 x 4 here) stops it before 900
        few = type("F", (Two,), {"market_cap": lambda s_, *a: 300.0})
        for net, adds in ((700, True), (800, False)):
            size, _b, _c = self._run(self.t.values(), cls=few, positions=spread(net), risk=1e6)
            self.assertEqual(bool(bids(size)), adds, net)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self._run(self.t.values(), cls=Two)
        import crypto_caps as cc
        line = next(ln for ln in out.getvalue().splitlines() if "reward-time reduce-only" in ln)
        self.assertIn("reward-time reduce-only 900, normal 360", line)
        self.assertEqual(float(cc.REWARD_REDUCE.search(line).group(1)), 900.0)

    def test_the_reward_time_reduce_only_is_the_yearlys_alone_and_off_by_default(self):
        import crypto_caps as cc
        self.assertEqual((ann.AnnualMarketMaker.program_reduce_only,
                          ud.UpDownMarketMaker.program_reduce_only), (0, 0))
        here = _ros.path.dirname(_ros.path.abspath(ann.__file__))
        with open(_ros.path.join(here, "run_crypto_annual_mm.ps1"), encoding="utf-8-sig") as f:
            src = f.read()
        self.assertIn('$ProgramReduceOnly = "900"', src)
        self.assertIn("set CAY_PROGRAM_REDUCE_ONLY=$ProgramReduceOnly&& ", src)     # inside the cmd line
        self.assertEqual([cc.reward_risk(f, var="ProgramReduceOnly") for f in ("monthly", "annual")],
                         [0.0, 900.0])
        self.assertIn("reduce-only at 360 (900 while a reward program is live)", cc.limits_text())

    def test_reduce_only_stays_at_360(self):
        size, _b, _c = self._run(self.t.values(), positions={EV_MAXY: {self.t[120000]: 360}}, risk=1e6)
        self.assertFalse([k for k in size if k[1] == "bid"])

    def test_off_reads_no_programs_and_the_updown_fleet_never_does(self):
        size, _b, c = self._run(self.t.values(), cls=ann.AnnualMarketMaker)
        self.assertEqual(c.program_reads, [])
        self.assertTrue(all(v == [3, 3, 3] for v in size.values()))
        self.assertEqual(ud.UpDownMarketMaker.program_side, 0)
        self.assertEqual(ud.UpDownMarketMaker.program_size_mult, 1.0)

    def test_three_events_are_each_read(self):
        c = _ProgramClient((), markets_by_series=three_series_markets())
        b = self.Side(BTC, c, live=False)
        with priced():
            b.run_cycle()
            b.run_cycle()                    # not due again
        self.assertEqual(sorted(c.program_reads), sorted([EV_MAXY, EV_MINY, EV_Y]))


class TestRiskGateAnnual(unittest.TestCase):
    """The fleet-wide risk gate in the annual bot, and its coin net counted
    by direction (Jack 2026-11-30)."""

    T_MAX = f"{EV_MAXY}-120000"
    T_MIN = f"{EV_MINY}-80000"
    LADDER = ann.NUM_LEVELS * ann.CONTRACTS_PER_LEVEL

    def setUp(self):
        self.tmp = _rtemp.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(crypto_risk, "coin_beta", return_value=1.0)
        p.start()
        self.addCleanup(p.stop)

    def _run(self, positions, mode, other=None, setup=None):
        if other is not None:
            _other_bot(self.tmp.name, "BTC", other, NOW, "status_BTC-MIN.json")
        c = FakeClient(markets_by_series=three_series_markets(), positions=positions)
        b = bot(c)
        b.status_dir = self.tmp.name
        b.risk_status_dirs = [self.tmp.name]
        if setup:
            setup(b)
        lines = []
        with priced(), mock.patch.dict(_ros.environ, {"CRYPTO_RISK_GATE": mode}), \
                mock.patch.object(ud, "log", side_effect=lines.append), \
                mock.patch.object(mm, "log", side_effect=lines.append):
            b.run_cycle()
        return b, lines

    @staticmethod
    def _sides(b):
        out = {}
        for o in b.state.sim_orders.values():
            k = (o["ticker"].rsplit("-", 1)[0], o["book_side"])
            out[k] = out.get(k, 0) + o["remaining_count"]
        return out

    def test_the_risk_block_lands_in_the_status_file(self):
        b, _ = self._run({EV_MINY: {self.T_MIN: -50.0}}, "off")
        b.write_status(NOW)
        with open(_ros.path.join(self.tmp.name, "status_BTC.json"), encoding="utf-8") as f:
            r = _rjson.load(f)["risk"]
        self.assertEqual((r["asset"], r["fleet"], r["legs"]), ("BTC", "annual", 1))
        self.assertGreater(r["delta_1pct"], 0)          # short "how low" = long BTC
        self.assertLess(r["pnl"]["coin-10"], 0)
        self.assertGreater(r["pnl"]["coin+10"], 0)

    def test_on_cuts_the_side_that_adds_to_a_blown_limit_and_dry_only_says_so(self):
        blown = {"coin-10": -600.0}                      # BTC already loses $600 on -10%
        off = self._sides(self._run({}, "off", blown)[0])
        on = self._sides(self._run({}, "on", blown)[0])
        b_dry, lines = self._run({}, "dry", blown)
        # long BTC adds to the -10% loss: "how high" YES buys, "how low" YES
        # sells, an above-strike YES buy
        for k in ((EV_MAXY, "bid"), (EV_MINY, "ask"), (EV_Y, "bid")):
            self.assertGreater(off.get(k, 0), 0, k)
            self.assertEqual(on.get(k, 0), 0, k)
        for k in ((EV_MAXY, "ask"), (EV_MINY, "bid"), (EV_Y, "ask")):
            self.assertEqual(on.get(k, 0), off.get(k, 0), k)
        self.assertEqual(self._sides(b_dry), off)        # dry quotes as off...
        self.assertTrue(any("risk gate (dry)" in ln for ln in lines))      # ...says what on cuts
        self.assertTrue(any("BTC coin-10 loses $600 of $500" in ln for ln in lines))

    def test_the_coin_limit_is_1000_while_a_reward_program_is_live_and_500_otherwise(self):
        # Jack 2027-01-02: "Increases it to 1000", "Only when there are rewards"
        def reward(until):
            def setup(b):
                b.program_coin_risk = 1000.0
                b.refresh_programs = lambda now_ts: None
                b.state.program_windows = {self.T_MAX: [(0.0, until)]}
            return setup
        for loss, until, quotes in ((600.0, 9e9, True), (600.0, 1.0, False), (1000.0, 9e9, False)):
            with self.subTest(loss=loss, until=until):
                b, _l = self._run({}, "on", {"coin-10": -loss}, setup=reward(until))
                s = self._sides(b)
                for k in ((EV_MAXY, "bid"), (EV_MINY, "ask")):        # both long BTC
                    self.assertEqual(s.get(k, 0) > 0, quotes, k)
                self.assertEqual(b.state.risk_block.get("coin_limit"), 1000.0 if until > 1 else None)

    def test_a_shrinking_order_is_never_cut(self):
        # BTC already loses $400 if it RISES 10%: a "how high" YES sale adds
        # to that loss, but selling a held long only shrinks the position
        blown = {"coin+10": -600.0}
        flat = self._sides(self._run({}, "on", blown)[0])
        held = self._sides(self._run({EV_MAXY: {self.T_MAX: 30.0}}, "on", blown)[0])
        self.assertEqual(flat.get((EV_MAXY, "ask"), 0), 0)
        self.assertGreater(held.get((EV_MAXY, "ask"), 0), 0)
        self.assertLessEqual(held[(EV_MAXY, "ask")], 30)

    def test_a_gate_failure_quotes_as_if_off(self):
        blown = {"coin-10": -600.0}
        off = self._sides(self._run({}, "off", blown)[0])
        with mock.patch.object(crypto_risk.Gate, "apply", side_effect=RuntimeError("boom")):
            b, lines = self._run({}, "on", blown)
        self.assertEqual(self._sides(b), off)
        self.assertTrue(any("risk gate apply failed (RuntimeError: boom)" in ln for ln in lines))
        with mock.patch.object(crypto_risk, "fleet_view", side_effect=OSError("disk")):
            b, lines = self._run({}, "on", blown)
        self.assertEqual(self._sides(b), off)
        self.assertTrue(any("risk gate view failed" in ln for ln in lines))
        with mock.patch.object(crypto_risk, "exposure", side_effect=ValueError("bad")):
            b, lines = self._run({}, "on", blown)
        self.assertEqual(self._sides(b), off)
        self.assertTrue(any("risk gate publish failed" in ln for ln in lines))

    def test_a_how_high_long_and_a_how_low_short_add_up_as_one_long_bet(self):
        pos = {EV_MAXY: {self.T_MAX: 50.0}, EV_MINY: {self.T_MIN: -50.0}}
        b, _ = self._run(pos, "off")
        self.assertEqual(b.state.last_event_net, 100.0)         # the plain sum read 0
        # a 120-contract coin cap: 20 of long room left, 220 of short room
        b, _ = self._run(pos, "off", setup=lambda b: setattr(b, "max_asset", 120.0))
        s = self._sides(b)
        self.assertEqual(s[(EV_MINY, "bid")], self.LADDER)      # a "how low" YES buy is short BTC
        self.assertEqual(s[(EV_MAXY, "ask")], self.LADDER)
        self.assertLess(s.get((EV_MAXY, "bid"), 0), self.LADDER)   # long BTC: the 20 left
        self.assertLess(s.get((EV_MINY, "ask"), 0), self.LADDER)
        self.assertLessEqual(s.get((EV_MAXY, "bid"), 0) + s.get((EV_MINY, "ask"), 0)
                             + s.get((EV_Y, "bid"), 0), 20)

    def test_a_range_bucket_takes_the_sign_of_its_price_move(self):
        b = bot(FakeClient())
        view = ud.build_event_views([term_mkt("between", floor=60000, cap=70000)], NOW)[0]
        below = term_mkt("between", floor=60000, cap=70000)
        fn = crypto_risk.leg_fn(below, "terminal", 100000.0, 0.02, NOW)[0]
        self.assertEqual(b.market_dir(below, view, lambda: fn, 100000.0), -1)
        self.assertEqual(b.market_dir(below, view, lambda: None, 100000.0), 1)


if __name__ == "__main__":
    unittest.main()
