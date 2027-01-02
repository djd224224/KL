#!/usr/bin/env python3
"""Unit tests for crypto_touch_mm.py (no network, no real orders).

Run:  python -m unittest test_crypto_touch_mm -v
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()

import math
import unittest
from datetime import datetime, timezone
from unittest import mock

import crypto_touch_mm as mm
from KalshiClientsBaseV2ApiKey_FIXED import HttpError


def utc(y, mo, d, h=12, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


SOL_MAX = mm.MARKETS["SOL-MAX"]
SOL_MIN = mm.MARKETS["SOL-MIN"]


class TestEventTicker(unittest.TestCase):
    def test_july_max_and_min(self):
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2026, 7, 2)),
                         "KXSOLMAXMON-SOL-26JUL31")
        self.assertEqual(mm.event_ticker_for(SOL_MIN, utc(2026, 7, 2)),
                         "KXSOLMINMON-SOL-26JUL31")

    def test_month_lengths_and_rollover(self):
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2026, 8, 1, 12)),
                         "KXSOLMAXMON-SOL-26AUG31")
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2026, 9, 15)),
                         "KXSOLMAXMON-SOL-26SEP30")
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2026, 2, 10)),
                         "KXSOLMAXMON-SOL-26FEB28")
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2028, 2, 10)),
                         "KXSOLMAXMON-SOL-28FEB29")
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2027, 1, 1, 12)),
                         "KXSOLMAXMON-SOL-27JAN31")

    def test_et_month_boundary(self):
        # 2026-08-01 03:00 UTC is still Jul 31 11pm ET -> July event
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2026, 8, 1, 3)),
                         "KXSOLMAXMON-SOL-26JUL31")
        self.assertEqual(mm.event_ticker_for(SOL_MAX, utc(2026, 8, 1, 4, 1)),
                         "KXSOLMAXMON-SOL-26AUG31")

    def test_prev_event_ticker(self):
        self.assertEqual(mm.prev_event_ticker_for(SOL_MAX, utc(2026, 8, 5)),
                         "KXSOLMAXMON-SOL-26JUL31")
        # January -> previous December, year decrement
        self.assertEqual(mm.prev_event_ticker_for(SOL_MIN, utc(2027, 1, 5)),
                         "KXSOLMINMON-SOL-26DEC31")

    def test_other_assets(self):
        self.assertEqual(mm.event_ticker_for(mm.MARKETS["ETH-MIN"], utc(2026, 7, 2)),
                         "KXETHMINMON-ETH-26JUL31")
        self.assertEqual(mm.event_ticker_for(mm.MARKETS["BTC-MAX"], utc(2026, 7, 2)),
                         "KXBTCMAXMON-BTC-26JUL31")

    def test_month_end_utc_is_1159pm_et(self):
        end = mm.month_end_utc(utc(2026, 7, 2))
        self.assertEqual(end, datetime(2026, 8, 1, 3, 59, 59, tzinfo=timezone.utc))


class TestStrikeExtraction(unittest.TestCase):
    def test_max_uses_floor_strike(self):
        m = {"strike_type": "greater", "floor_strike": 90, "cap_strike": None}
        self.assertEqual(mm.market_strike(m, "max"), 90.0)

    def test_min_uses_cap_strike(self):
        m = {"strike_type": "less", "floor_strike": None, "cap_strike": 70}
        self.assertEqual(mm.market_strike(m, "min"), 70.0)

    def test_direction_mismatch_returns_none(self):
        m = {"strike_type": "less", "cap_strike": 70}
        self.assertIsNone(mm.market_strike(m, "max"))
        m = {"strike_type": "greater", "floor_strike": 90}
        self.assertIsNone(mm.market_strike(m, "min"))

    def test_missing_strike_returns_none(self):
        self.assertIsNone(mm.market_strike({"strike_type": "greater"}, "max"))


class TestTouchProb(unittest.TestCase):
    def test_already_touched(self):
        self.assertEqual(mm.touch_prob(100, 90, 0.03, 10, "max"), 1.0)
        self.assertEqual(mm.touch_prob(100, 110, 0.03, 10, "min"), 1.0)
        self.assertEqual(mm.touch_prob(100, 100, 0.03, 10, "max"), 1.0)

    def test_no_time_left(self):
        self.assertEqual(mm.touch_prob(100, 110, 0.03, 0, "max"), 0.0)
        self.assertEqual(mm.touch_prob(100, 90, 0.03, -1, "min"), 0.0)

    def test_monotone_in_barrier_both_directions(self):
        up = [mm.touch_prob(81.4, b, 0.0361, 29.5, "max") for b in (85, 90, 95, 100, 110)]
        for a, b in zip(up, up[1:]):
            self.assertGreater(a, b)
        down = [mm.touch_prob(81.4, b, 0.0361, 29.5, "min") for b in (75, 70, 65, 60, 55)]
        for a, b in zip(down, down[1:]):
            self.assertGreater(a, b)

    def test_monte_carlo_reference_max(self):
        # 20k-path hourly MC: S0=81.37, sigma=3.61%/d, T=29.5d
        self.assertAlmostEqual(mm.touch_prob(81.37, 90, 0.0361, 29.5, "max"), 0.576, delta=0.02)
        self.assertAlmostEqual(mm.touch_prob(81.37, 100, 0.0361, 29.5, "max"), 0.264, delta=0.02)
        self.assertAlmostEqual(mm.touch_prob(81.37, 115, 0.0361, 29.5, "max"), 0.065, delta=0.015)

    def test_monte_carlo_reference_min(self):
        # 20k-path hourly MC: S0=81.37, sigma=3.61%/d, T=29d
        self.assertAlmostEqual(mm.touch_prob(81.37, 70, 0.0361, 29.0, "min"), 0.472, delta=0.02)
        self.assertAlmostEqual(mm.touch_prob(81.37, 60, 0.0361, 29.0, "min"), 0.136, delta=0.02)
        self.assertAlmostEqual(mm.touch_prob(81.37, 55, 0.0361, 29.0, "min"), 0.053, delta=0.015)

    def test_bounds_and_clamps(self):
        for d, bs in (("max", (81, 90, 300, 10000)), ("min", (81, 40, 1, 0.01))):
            for b in bs:
                p = mm.touch_prob(81.37, b, 0.0361, 29.5, d)
                self.assertGreaterEqual(p, 0.0)
                self.assertLessEqual(p, 1.0)
        self.assertEqual(mm.fair_value_cents(100, 90, 0.03, 10, "max"), 99)
        self.assertEqual(mm.fair_value_cents(100, 10000, 0.03, 10, "max"), 1)
        self.assertEqual(mm.fair_value_cents(100, 110, 0.03, 10, "min"), 99)
        self.assertEqual(mm.fair_value_cents(100, 0.01, 0.03, 10, "min"), 1)


class TestVol(unittest.TestCase):
    def test_known_vol_recovered(self):
        import random
        random.seed(7)
        sigma = 0.03
        closes = [100.0]
        for _ in range(400):
            closes.append(closes[-1] * math.exp(random.gauss(0, sigma)))
        self.assertAlmostEqual(mm.blended_daily_vol(closes), sigma, delta=0.01)

    def test_bad_input(self):
        with self.assertRaises(mm.DataError):
            mm.ewma_vol([])
        with self.assertRaises(mm.DataError):
            mm.simple_vol([0.01])


class TestBuildQuotes(unittest.TestCase):
    # Default external book sits just outside the first ladder level so the
    # classic ladder shape comes through; joins/caps are tested explicitly.
    def q(self, fair, bb=None, ba=None, room_buy=1000, room_sell=1000):
        return mm.build_quotes("T", fair, bb, ba, room_buy, room_sell)

    def bids(self, quotes):
        return sorted(((x.price_cents, x.count) for x in quotes if x.book_side == "bid"),
                      reverse=True)

    def asks(self, quotes):
        return sorted((x.price_cents, x.count) for x in quotes if x.book_side == "ask")

    def test_standard_ladder(self):
        C, N, S = mm.CONTRACTS_PER_LEVEL, mm.NUM_LEVELS, mm.LEVEL_SPACING_CENTS
        quotes = self.q(50, bb=46, ba=54)
        self.assertEqual(self.bids(quotes), [(45 - S * i, C) for i in range(N)])
        self.assertEqual(self.asks(quotes), [(55 + S * i, C) for i in range(N)])

    def test_price_envelope_never_buys_a_side_above_90c(self):
        """Jack 2026-09-13: "Don't quote Crypto above 90c". The anchor is
        clamped, so the ladder keeps its shape inside the envelope."""
        C, N, S = mm.CONTRACTS_PER_LEVEL, mm.NUM_LEVELS, mm.LEVEL_SPACING_CENTS
        self.assertEqual((mm.BID_MAX_CENTS, mm.ASK_MIN_CENTS), (90, 10))
        # near-certain touch: fair 95, book 96/97 -> bids top out at 90c
        quotes = self.q(95, bb=96, ba=97)
        self.assertEqual(self.bids(quotes), [(90 - S * i, C) for i in range(N)])
        self.assertTrue(all(p <= 90 for p, _c in self.bids(quotes)))
        # a bid anchor already under 90c is untouched
        self.assertEqual(self.bids(self.q(92, bb=93, ba=94)),
                         [(87 - S * i, C) for i in range(N)])
        # deep tail: fair 3, book 2/4 -> asks start at 10c (NO bought at 90c),
        # never at 8c (NO bought at 92c)
        quotes = self.q(3, bb=2, ba=4)
        self.assertEqual(self.asks(quotes), [(10 + S * i, C) for i in range(N)])
        self.assertTrue(all(p >= 10 for p, _c in self.asks(quotes)))
        # an ask anchor already over 10c is untouched
        self.assertEqual(self.asks(self.q(20, bb=19, ba=21)),
                         [(25 + S * i, C) for i in range(N)])

    def test_place_order_refuses_quotes_outside_the_envelope(self):
        bot = mm.TouchMarketMaker(SOL_MAX, None, live=False)
        now = 1_700_000_000.0
        bot.place_order(mm.Quote("T", "bid", 95, 5), now)      # buys YES at 95c
        bot.place_order(mm.Quote("T", "ask", 5, 5), now)       # buys NO at 95c
        self.assertEqual(bot.state.sim_orders, {})
        bot.place_order(mm.Quote("T", "bid", 90, 5), now)      # at the edge: fine
        bot.place_order(mm.Quote("T", "ask", 10, 5), now)
        self.assertEqual(sorted((o["book_side"], o["yes_price"])
                                for o in bot.state.sim_orders.values()),
                         [("ask", 10), ("bid", 90)])

    def test_never_lead_bid_joins_external_best(self):
        # fair 50 but the best external bid is only 40: join it, never improve;
        # deeper levels keep the exact 2c spacing off the clamped anchor
        quotes = self.q(50, bb=40, ba=54)
        self.assertEqual([p for p, _c in self.bids(quotes)],
                         [40 - mm.LEVEL_SPACING_CENTS * i for i in range(mm.NUM_LEVELS)])

    def test_never_lead_ask_joins_external_best(self):
        # fair 50 but the best external ask is 60: join it, never undercut
        quotes = self.q(50, bb=46, ba=60)
        self.assertEqual([p for p, _c in self.asks(quotes)],
                         [60 + mm.LEVEL_SPACING_CENTS * i for i in range(mm.NUM_LEVELS)])

    def test_empty_side_never_quoted_alone(self):
        self.assertEqual(self.bids(self.q(50, bb=None, ba=54)), [])
        self.assertEqual(len(self.asks(self.q(50, bb=None, ba=54))), mm.NUM_LEVELS)
        self.assertEqual(self.asks(self.q(50, bb=46, ba=None)), [])
        self.assertEqual(len(self.bids(self.q(50, bb=46, ba=None))), mm.NUM_LEVELS)
        self.assertEqual(self.q(50, bb=None, ba=None), [])

    def test_low_fair_drops_negative_bids(self):
        quotes = self.q(3, bb=2, ba=4)
        self.assertEqual(self.bids(quotes), [])   # ladder wants -2,-4,-6: dropped
        C = mm.CONTRACTS_PER_LEVEL
        # asks wanted 8/10/12; since 2026-09-13 the ask anchor never sits
        # under ASK_MIN_CENTS (a 8c ask buys NO at 92c), so 10/12/14
        self.assertEqual(self.asks(quotes),
                         [(10 + mm.LEVEL_SPACING_CENTS * i, C) for i in range(mm.NUM_LEVELS)])

    def test_high_fair_drops_over_99_asks(self):
        quotes = self.q(96, bb=92, ba=99)
        self.assertEqual(self.asks(quotes), [])   # ladder wants 101+: dropped
        C = mm.CONTRACTS_PER_LEVEL
        # bids wanted 91/89/87; since 2026-09-13 the bid anchor never sits
        # over BID_MAX_CENTS, so 90/88/86
        self.assertEqual(self.bids(quotes),
                         [(90 - mm.LEVEL_SPACING_CENTS * i, C) for i in range(mm.NUM_LEVELS)])

    def test_cross_clamp_bid_never_crosses_ask(self):
        quotes = self.q(60, bb=48, ba=50)
        self.assertEqual([p for p, _c in self.bids(quotes)],
                         [48 - mm.LEVEL_SPACING_CENTS * i for i in range(mm.NUM_LEVELS)])
        self.assertTrue(all(p < 50 for p, _c in self.bids(quotes)))

    def test_cross_clamp_ask_never_crosses_bid(self):
        quotes = self.q(40, bb=52, ba=55)
        self.assertEqual([p for p, _c in self.asks(quotes)],
                         [55 + mm.LEVEL_SPACING_CENTS * i for i in range(mm.NUM_LEVELS)])
        self.assertTrue(all(p > 52 for p, _c in self.asks(quotes)))

    def test_room_shaves_ladder(self):
        C = mm.CONTRACTS_PER_LEVEL
        quotes = self.q(50, bb=46, ba=54, room_buy=2 * C + 2, room_sell=0)
        self.assertEqual(self.bids(quotes), [(45, C), (43, C), (41, 2)])
        self.assertEqual(self.asks(quotes), [])
        quotes = self.q(50, bb=46, ba=54, room_buy=0, room_sell=3)
        self.assertEqual(self.asks(quotes), [(55, 3)])
        self.assertEqual(self.bids(quotes), [])

    def test_negative_or_fractional_room(self):
        quotes = self.q(50, bb=46, ba=54, room_buy=-5, room_sell=0.9)
        self.assertEqual(quotes, [])

    def test_ladder_total_never_exceeds_room(self):
        for room in range(0, 40):
            quotes = self.q(50, bb=46, ba=54, room_buy=room, room_sell=room)
            for side in ("bid", "ask"):
                total = sum(q.count for q in quotes if q.book_side == side)
                self.assertLessEqual(total, room)

    def test_no_duplicate_levels_and_invariants(self):
        for fair in range(1, 100):
            for bb, ba in ((3, 5), (40, 42), (49, 51), (90, 95), (1, 99)):
                quotes = mm.build_quotes("T", fair, bb, ba, 1000, 1000)
                keys = [(x.book_side, x.price_cents) for x in quotes]
                self.assertEqual(len(keys), len(set(keys)), f"dup fair={fair} {bb}/{ba}")
                for x in quotes:
                    self.assertTrue(1 <= x.price_cents <= 99)
                    if x.book_side == "bid":
                        self.assertLessEqual(x.price_cents, bb)   # never lead
                        self.assertLess(x.price_cents, ba)        # never cross
                    else:
                        self.assertGreaterEqual(x.price_cents, ba)
                        self.assertGreater(x.price_cents, bb)
                # INVARIANT: consecutive levels exactly LEVEL_SPACING_CENTS apart
                for side, sort_desc in (("bid", True), ("ask", False)):
                    px = sorted((x.price_cents for x in quotes if x.book_side == side),
                                reverse=sort_desc)
                    for a, b in zip(px, px[1:]):
                        self.assertEqual(abs(a - b), mm.LEVEL_SPACING_CENTS,
                                         f"gap violation fair={fair} {bb}/{ba} {side}: {px}")


class TestOrderbookBest(unittest.TestCase):
    def test_v2_fp_format(self):
        ob = {"orderbook_fp": {
            "yes_dollars": [["0.4000", "10"], ["0.5400", "20"]],
            "no_dollars": [["0.3000", "5"], ["0.4500", "7"]],
        }}
        self.assertEqual(mm.orderbook_best(ob), (54, 55))

    def test_legacy_format(self):
        ob = {"orderbook": {"yes": [[40, 10], [54, 20]], "no": [[30, 5], [45, 7]]}}
        self.assertEqual(mm.orderbook_best(ob), (54, 55))

    def test_empty_book(self):
        self.assertEqual(mm.orderbook_best({"orderbook_fp": {}}), (None, None))
        self.assertEqual(mm.orderbook_best({}), (None, None))


class TestExternalBest(unittest.TestCase):
    YES = [[40.0, 10.0], [54.0, 10.0]]
    NO = [[30.0, 5.0], [45.0, 7.0]]

    def test_no_own_orders_is_plain_best(self):
        self.assertEqual(mm.external_best(self.YES, self.NO), (54, 55))

    def test_own_bid_consumes_top_level(self):
        # Our 10-lot bid at 54 IS the whole 54 level -> external best is 40
        own = [("bid", 54, 10.0)]
        self.assertEqual(mm.external_best(self.YES, self.NO, own), (40, 55))

    def test_own_bid_partial_level_still_counts(self):
        yes = [[40.0, 10.0], [54.0, 25.0]]
        own = [("bid", 54, 10.0)]  # others still have 15 at 54
        self.assertEqual(mm.external_best(yes, self.NO, own), (54, 55))

    def test_own_ask_consumes_no_level(self):
        # Our YES-book ask at 55 rests as NO at 45; the 45 NO level is 7 < our 10
        own = [("ask", 55, 10.0)]
        self.assertEqual(mm.external_best(self.YES, self.NO, own), (54, 70))

    def test_side_fully_ours_is_none(self):
        own = [("bid", 54, 10.0), ("bid", 40, 10.0)]
        self.assertEqual(mm.external_best(self.YES, self.NO, own), (None, 55))

    def test_stacked_own_orders_at_same_price(self):
        yes = [[54.0, 20.0]]
        own = [("bid", 54, 10.0), ("bid", 54, 10.0)]
        self.assertEqual(mm.external_best(yes, [], own), (None, None))


class TestMtdExtreme(unittest.TestCase):
    # candles: (ts, close, high, low)
    HIST = [(0, 50.0, 55.0, 45.0), (100, 60.0, 66.0, 54.0), (200, 70.0, 77.0, 63.0)]

    def test_max_direction(self):
        self.assertEqual(mm.candles_extreme(self.HIST, 150, 100, "max"), 77.0)
        self.assertEqual(mm.candles_extreme(self.HIST, 350, 100, "max"), None)

    def test_min_direction(self):
        self.assertEqual(mm.candles_extreme(self.HIST, 150, 100, "min"), 54.0)

    def test_boundary_candle_included(self):
        # month starts mid-candle: candle [100,200) contains ts=150 -> included
        self.assertEqual(mm.candles_extreme(self.HIST, 150, 100, "max"), 77.0)
        # month starts exactly at a candle end: candle [0,100) excluded
        self.assertEqual(mm.candles_extreme(self.HIST, 100, 100, "min"), 54.0)

    def test_breached(self):
        self.assertTrue(mm.breached(90, 92.0, "max"))
        self.assertFalse(mm.breached(90, 88.0, "max"))
        self.assertTrue(mm.breached(70, 69.5, "min"))
        self.assertFalse(mm.breached(70, 71.0, "min"))
        self.assertFalse(mm.breached(70, None, "min"))


# A resting order as the live V2 API returns it after the client's read
# normalization (book_side/outcome_side are raw V2; side/action rewritten to
# the legacy customer view; counts synthesized as floats; prices as *_dollars).
REAL_V2_ORDER = {
    "order_id": "ord-123", "ticker": "KXSOLMAXMON-SOL-26JUL31-9000",
    "client_order_id": "cmm-abcd1234-deadbeef0123", "status": "resting",
    "book_side": "bid", "outcome_side": "yes", "side": "yes", "action": "buy",
    "yes_price_dollars": "0.4500", "no_price_dollars": "0.5500",
    "initial_count_fp": "10.00", "remaining_count_fp": "10.00", "fill_count_fp": "0.00",
    "count": 10.0, "remaining_count": 10.0, "filled_count": 0.0,
}


class TestOrderParsing(unittest.TestCase):
    def test_real_v2_shape(self):
        self.assertEqual(mm.order_yes_book_cents(REAL_V2_ORDER), ("bid", 45))
        self.assertEqual(mm.order_remaining(REAL_V2_ORDER), 10.0)

    def test_real_v2_ask_shape(self):
        o = dict(REAL_V2_ORDER, book_side="ask", outcome_side="no", side="no",
                 action="buy", yes_price_dollars="0.5500", no_price_dollars="0.4500")
        self.assertEqual(mm.order_yes_book_cents(o), ("ask", 55))

    def test_price_dollars_variant(self):
        o = {"book_side": "bid", "price_dollars": "0.4500"}
        self.assertEqual(mm.order_yes_book_cents(o), ("bid", 45))

    def test_side_action_fallbacks(self):
        self.assertEqual(mm.order_yes_book_cents(
            {"side": "yes", "action": "buy", "yes_price": 45}), ("bid", 45))
        self.assertEqual(mm.order_yes_book_cents(
            {"side": "no", "action": "buy", "no_price": 45}), ("ask", 55))

    def test_unparseable(self):
        self.assertIsNone(mm.order_yes_book_cents({"ticker": "X"}))


class TestDiffOrders(unittest.TestCase):
    def desired(self):
        return [mm.Quote("T1", "bid", 45, 10), mm.Quote("T1", "ask", 55, 10)]

    def resting(self, px_bid=45, px_ask=55, rem=10.0):
        return [
            {"order_id": "a", "ticker": "T1", "book_side": "bid",
             "yes_price_dollars": f"{px_bid / 100:.4f}", "remaining_count": rem,
             "status": "resting"},
            {"order_id": "b", "ticker": "T1", "book_side": "ask",
             "yes_price_dollars": f"{px_ask / 100:.4f}", "remaining_count": rem,
             "status": "resting"},
        ]

    def test_perfect_match_no_churn(self):
        now = 1000.0
        ages = {"a": now - 10, "b": now - 10}
        place, cancel = mm.diff_orders(self.desired(), self.resting(), ages, now)
        self.assertEqual((place, cancel), ([], []))

    def test_within_tolerance_kept(self):
        now = 1000.0
        ages = {"a": now - 10, "b": now - 10}
        place, cancel = mm.diff_orders(self.desired(), self.resting(px_bid=44), ages, now)
        self.assertEqual((place, cancel), ([], []))

    def test_price_moved_replaces(self):
        now = 1000.0
        ages = {"a": now - 10, "b": now - 10}
        place, cancel = mm.diff_orders(self.desired(), self.resting(px_bid=40), ages, now)
        self.assertEqual(cancel, ["a"])
        self.assertEqual(place, [mm.Quote("T1", "bid", 45, 10)])

    def test_partial_fill_replaced(self):
        # remaining 4 of 10 -> replace to restore full level size
        now = 1000.0
        ages = {"a": now - 10, "b": now - 10}
        place, cancel = mm.diff_orders(self.desired(), self.resting(rem=4.0), ages, now)
        self.assertEqual(sorted(cancel), ["a", "b"])
        self.assertEqual(len(place), 2)

    def test_stale_order_refreshed(self):
        now = 1000.0
        ages = {"a": now - mm.ORDER_REFRESH_SECS - 1, "b": now - 10}
        place, cancel = mm.diff_orders(self.desired(), self.resting(), ages, now)
        self.assertEqual(cancel, ["a"])
        self.assertEqual(place, [mm.Quote("T1", "bid", 45, 10)])

    def test_orphan_resting_cancelled(self):
        now = 1000.0
        extra = self.resting() + [{"order_id": "c", "ticker": "T2", "book_side": "bid",
                                   "yes_price_dollars": "0.1000", "remaining_count": 10.0,
                                   "status": "resting"}]
        ages = {"a": now, "b": now, "c": now}
        place, cancel = mm.diff_orders(self.desired(), extra, ages, now)
        self.assertEqual((place, cancel), ([], ["c"]))

    def test_blind_ticker_preserved(self):
        # No desired quotes for T1 (blind) but its resting orders survive,
        # and nothing new is placed on it.
        now = 1000.0
        ages = {"a": now, "b": now}
        place, cancel = mm.diff_orders([], self.resting(), ages, now,
                                       preserve_tickers={"T1"})
        self.assertEqual((place, cancel), ([], []))
        # desired quotes for a blind ticker are also suppressed
        place, cancel = mm.diff_orders(self.desired(), [], ages, now,
                                       preserve_tickers={"T1"})
        self.assertEqual((place, cancel), ([], []))

    def test_unparseable_resting_cancelled_defensively(self):
        place, cancel = mm.diff_orders([], [{"order_id": "z", "ticker": "T1"}], {}, 0.0)
        self.assertEqual(cancel, ["z"])

    def test_duplicate_resting_one_kept(self):
        now = 1000.0
        dup = self.resting() + [{"order_id": "a2", "ticker": "T1", "book_side": "bid",
                                 "yes_price_dollars": "0.4500", "remaining_count": 10.0,
                                 "status": "resting"}]
        ages = {"a": now, "b": now, "a2": now}
        place, cancel = mm.diff_orders(self.desired(), dup, ages, now)
        self.assertEqual((place, cancel), ([], ["a2"]))


class FakeClient:
    """Minimal ExchangeClient stand-in for live-path order-management tests."""

    def __init__(self, order_pages=None):
        self.order_pages = order_pages or [{"orders": [], "cursor": None}]
        self.get_orders_calls = []
        self.cancelled = []
        self.cancel_routing = []   # (exchange_index, market_ticker) per cancel
        self.cancel_error = None
        self.created = []
        self.single_orders = {}   # order_id -> order dict served by get_order

    def get_orders(self, **kwargs):
        self.get_orders_calls.append(kwargs)
        idx = min(len(self.get_orders_calls) - 1, len(self.order_pages) - 1)
        return self.order_pages[idx]

    def get_order(self, order_id):
        if order_id not in self.single_orders:
            raise HttpError("not found", 404)
        return {"order": self.single_orders[order_id]}

    def create_order(self, **kwargs):
        oid = f"fake-{len(self.created)}"
        self.created.append(kwargs)
        return {"order": {"order_id": oid}}

    def cancel_order(self, order_id, exchange_index=None, market_ticker=None):
        if self.cancel_error is not None:
            raise self.cancel_error
        self.cancelled.append(order_id)
        self.cancel_routing.append((exchange_index, market_ticker))
        return {}

    def __getattr__(self, name):
        raise AssertionError(f"unexpected client call: {name}")


class TestFetchRestingOrders(unittest.TestCase):
    def bot(self, client):
        b = mm.TouchMarketMaker(SOL_MAX, client, live=True)
        b.state.event_ticker = "KXSOLMAXMON-SOL-26JUL31"
        return b

    def test_filters_status_and_prefix(self):
        ours = dict(REAL_V2_ORDER)
        not_ours = dict(REAL_V2_ORDER, order_id="ord-2", client_order_id="manual-1")
        executed = dict(REAL_V2_ORDER, order_id="ord-3", status="executed")
        client = FakeClient([{"orders": [ours, not_ours, executed], "cursor": None}])
        got = self.bot(client).fetch_resting_orders(0.0)
        self.assertEqual([o["order_id"] for o in got], ["ord-123"])
        # status filter is also requested server-side
        self.assertEqual(client.get_orders_calls[0].get("status"), "resting")

    def test_pagination_followed(self):
        p1 = {"orders": [dict(REAL_V2_ORDER, order_id="o1")], "cursor": "next"}
        p2 = {"orders": [dict(REAL_V2_ORDER, order_id="o2")], "cursor": None}
        client = FakeClient([p1, p2])
        got = self.bot(client).fetch_resting_orders(0.0)
        self.assertEqual([o["order_id"] for o in got], ["o1", "o2"])
        self.assertEqual(len(client.get_orders_calls), 2)
        self.assertEqual(client.get_orders_calls[1].get("cursor"), "next")

    def test_cancel_all_sweeps_prev_month(self):
        client = FakeClient([{"orders": [dict(REAL_V2_ORDER)], "cursor": None},
                             {"orders": [], "cursor": None}])
        bot = self.bot(client)
        n = bot.cancel_all_bot_orders(include_prev_month=True)
        self.assertEqual(n, 1)
        events = [c.get("event_ticker") for c in client.get_orders_calls]
        self.assertIn("KXSOLMAXMON-SOL-26JUL31", events)   # the bot's own event
        # The prev-month sweep uses the real clock: compute the expectation
        # with independent date math instead of a hardcoded month.
        import calendar as _cal
        from datetime import datetime as _dt, timezone as _tz
        now_et = _dt.now(_tz.utc).astimezone(mm.ET)
        y, m = (now_et.year - 1, 12) if now_et.month == 1 else (now_et.year, now_et.month - 1)
        exp = (f"KXSOLMAXMON-SOL-{y % 100:02d}"
               f"{_dt(y, m, 1).strftime('%b').upper()}{_cal.monthrange(y, m)[1]:02d}")
        self.assertIn(exp, events)


class TestLedgerMerge(unittest.TestCase):
    """The eventual-consistency fix: a lagging get_orders read must never
    cause duplicate ladders."""

    def bot(self, client):
        b = mm.TouchMarketMaker(SOL_MAX, client, live=True)
        b.state.event_ticker = "KXSOLMAXMON-SOL-26JUL31"
        b.alerter.enabled = False
        return b

    def test_lagging_read_does_not_duplicate(self):
        # Read always returns [] (max lag); ledger must stand in.
        client = FakeClient([{"orders": [], "cursor": None}])
        bot = self.bot(client)
        now = 1000.0
        desired = [mm.Quote("T1", "bid", 45, 10), mm.Quote("T1", "ask", 55, 10)]
        for q in desired:
            bot.place_order(q, now)
        self.assertEqual(len(client.created), 2)
        # Next cycle: exchange read is empty but merged view has the ledger.
        resting = bot.fetch_resting_orders(now + 30)
        self.assertEqual(len(resting), 2)
        place, cancel = mm.diff_orders(desired, resting, bot.state.order_ages, now + 30)
        self.assertEqual((place, cancel), ([], []))   # NO duplicate placement

    def test_confirmed_then_absent_is_dropped(self):
        # Read 1 confirms the order; read 2 loses it (filled) -> ledger drops it.
        client = FakeClient([{"orders": [], "cursor": None}])
        bot = self.bot(client)
        bot.place_order(mm.Quote("T1", "bid", 45, 10), 1000.0)
        oid = list(bot.state.ledger)[0]
        exchange_view = dict(REAL_V2_ORDER, order_id=oid)
        merged = bot._merge_ledger([exchange_view], 1030.0)
        self.assertTrue(bot.state.ledger[oid]["_confirmed"])
        self.assertEqual(len(merged), 1)
        merged = bot._merge_ledger([], 1060.0)   # now gone from the read
        self.assertEqual(merged, [])
        self.assertEqual(bot.state.ledger, {})

    def test_unconfirmed_past_grace_verified_via_get_order(self):
        client = FakeClient([{"orders": [], "cursor": None}])
        bot = self.bot(client)
        bot.place_order(mm.Quote("T1", "bid", 45, 10), 1000.0)
        oid = list(bot.state.ledger)[0]
        past_grace = 1000.0 + 2 * mm.POLL_SECS + 16
        # get_order says it's resting -> kept and confirmed
        client.single_orders[oid] = {"order_id": oid, "status": "resting"}
        merged = bot._merge_ledger([], past_grace)
        self.assertEqual(len(merged), 1)
        self.assertTrue(bot.state.ledger[oid]["_confirmed"])
        # ...and if instead it had been executed -> dropped
        bot.state.ledger[oid]["_confirmed"] = False
        client.single_orders[oid] = {"order_id": oid, "status": "executed"}
        merged = bot._merge_ledger([], past_grace + 1)
        self.assertEqual(merged, [])
        self.assertEqual(bot.state.ledger, {})

    def test_unconfirmed_404_dropped_and_ttl_expiry(self):
        client = FakeClient([{"orders": [], "cursor": None}])
        bot = self.bot(client)
        bot.place_order(mm.Quote("T1", "bid", 45, 10), 1000.0)
        oid = list(bot.state.ledger)[0]
        # 404 past grace -> dropped
        merged = bot._merge_ledger([], 1000.0 + 2 * mm.POLL_SECS + 16)
        self.assertEqual(merged, [])
        self.assertNotIn(oid, bot.state.ledger)
        # TTL expiry drops even a confirmed-never entry
        bot.place_order(mm.Quote("T1", "bid", 45, 10), 2000.0)
        merged = bot._merge_ledger([], 2000.0 + mm.ORDER_TTL_SECS + 1)
        self.assertEqual(merged, [])

    def test_cancel_removes_from_ledger(self):
        client = FakeClient()
        bot = self.bot(client)
        bot.place_order(mm.Quote("T1", "bid", 45, 10), 1000.0)
        oid = list(bot.state.ledger)[0]
        self.assertTrue(bot.cancel_order(oid))
        self.assertEqual(bot.state.ledger, {})

    def test_place_routes_across_shards(self):
        """place_order must send exchange_index=-1 (auto-route by ticker):
        without it the create lands on shard 0 and 404s for every crypto
        market created after the 2026-08-24 exchange sharding."""
        client = FakeClient()
        bot = self.bot(client)
        bot.place_order(mm.Quote("T1", "bid", 45, 10), 1000.0)
        self.assertEqual(client.created[-1].get("exchange_index"), -1)

    def test_cancel_routes_by_market_ticker(self):
        """Sharded exchanges: a cancel without market_ticker lands on shard 0
        and 404s for shard-2 (crypto) orders — misread as 'already gone' while
        the quote rests until TTL. Explicit ticker wins, ledger is the
        fallback, and only a truly unknown ticker falls back to legacy."""
        client = FakeClient()
        bot = self.bot(client)
        bot.place_order(mm.Quote("T1", "bid", 45, 10), 1000.0)
        oid = list(bot.state.ledger)[0]
        bot.cancel_order(oid)                      # ticker from ledger
        self.assertEqual(client.cancel_routing[-1], (-1, "T1"))
        bot.cancel_order("unknown-oid", "T9")      # explicit ticker wins
        self.assertEqual(client.cancel_routing[-1], (-1, "T9"))
        bot.cancel_order("unknown-oid")            # no ticker anywhere: legacy
        self.assertEqual(client.cancel_routing[-1], (None, None))


class TestSideCap(unittest.TestCase):
    def bot(self):
        b = mm.TouchMarketMaker(SOL_MAX, FakeClient(), live=True)
        b.alerter.enabled = False
        return b

    def resting(self, n, side="bid", ticker="T1"):
        C = mm.CONTRACTS_PER_LEVEL
        return [{"order_id": f"r{i}", "ticker": ticker, "book_side": side,
                 "yes_price": 45 - 2 * i, "remaining_count": float(C),
                 "status": "resting"}
                for i in range(n)]

    def test_blocks_beyond_side_cap(self):
        bot = self.bot()
        C = mm.CONTRACTS_PER_LEVEL
        to_place = [mm.Quote("T1", "bid", 39, C)]
        placed = bot.place_with_side_cap(to_place, self.resting(mm.NUM_LEVELS),
                                         set(), 0.0)
        self.assertEqual(placed, 0, "full ladder resting: must refuse another level")
        self.assertEqual(bot.state.ledger, {})

    def test_allows_up_to_cap_and_counts_own_placements(self):
        bot = self.bot()
        C = mm.CONTRACTS_PER_LEVEL
        to_place = [mm.Quote("T1", "bid", 45 - 2 * i, C)
                    for i in range(mm.NUM_LEVELS + 1)]
        placed = bot.place_with_side_cap(to_place, [], set(), 0.0)
        self.assertEqual(placed, mm.NUM_LEVELS,
                         "one level beyond the side cap must be refused")

    def test_cancelled_orders_free_room_and_sides_independent(self):
        bot = self.bot()
        C = mm.CONTRACTS_PER_LEVEL
        resting = self.resting(mm.NUM_LEVELS) + self.resting(mm.NUM_LEVELS, side="ask")
        cancelled = {"r0"}   # one bid cancelled this cycle -> room for one new bid
        # probe prices BELOW the resting ladder so only the side cap governs
        lo = 45 - 2 * mm.NUM_LEVELS
        to_place = [mm.Quote("T1", "bid", lo, C), mm.Quote("T1", "bid", lo - 2, C)]
        placed = bot.place_with_side_cap(to_place, resting, cancelled, 0.0)
        self.assertEqual(placed, 1)

    def test_other_market_not_affected(self):
        bot = self.bot()
        placed = bot.place_with_side_cap([mm.Quote("T2", "bid", 40, mm.CONTRACTS_PER_LEVEL)],
                                         self.resting(mm.NUM_LEVELS, ticker="T1"), set(), 0.0)
        self.assertEqual(placed, 1)


class TestLevelCap(unittest.TestCase):
    # INVARIANT: never more than CONTRACTS_PER_LEVEL contracts resting at a
    # single price level on a market.

    def bot(self):
        b = mm.TouchMarketMaker(SOL_MAX, FakeClient(), live=True)
        b.alerter.enabled = False
        return b

    def rest_at(self, px, qty, oid="r0", side="bid"):
        return {"order_id": oid, "ticker": "T1", "book_side": side,
                "yes_price": px, "remaining_count": float(qty), "status": "resting"}

    def test_full_level_blocks_same_price(self):
        bot = self.bot()
        placed = bot.place_with_side_cap([mm.Quote("T1", "bid", 45, mm.CONTRACTS_PER_LEVEL)],
                                         [self.rest_at(45, mm.CONTRACTS_PER_LEVEL)], set(), 0.0)
        self.assertEqual(placed, 0)

    def test_partial_level_blocks_overfill(self):
        bot = self.bot()
        placed = bot.place_with_side_cap([mm.Quote("T1", "bid", 45, mm.CONTRACTS_PER_LEVEL)],
                                         [self.rest_at(45, 2)], set(), 0.0)
        self.assertEqual(placed, 0)

    def test_other_price_unaffected(self):
        bot = self.bot()
        placed = bot.place_with_side_cap([mm.Quote("T1", "bid", 43, mm.CONTRACTS_PER_LEVEL)],
                                         [self.rest_at(45, mm.CONTRACTS_PER_LEVEL)], set(), 0.0)
        self.assertEqual(placed, 1)

    def test_own_wave_cannot_stack_a_level(self):
        bot = self.bot()
        to_place = [mm.Quote("T1", "bid", 45, mm.CONTRACTS_PER_LEVEL), mm.Quote("T1", "bid", 45, mm.CONTRACTS_PER_LEVEL)]
        placed = bot.place_with_side_cap(to_place, [], set(), 0.0)
        self.assertEqual(placed, 1)

    def test_cancelled_level_frees_it(self):
        bot = self.bot()
        placed = bot.place_with_side_cap([mm.Quote("T1", "bid", 45, mm.CONTRACTS_PER_LEVEL)],
                                         [self.rest_at(45, mm.CONTRACTS_PER_LEVEL)], {"r0"}, 0.0)
        self.assertEqual(placed, 1)


class TestCancelOrder(unittest.TestCase):
    def test_404_409_treated_as_gone_410_not(self):
        client = FakeClient()
        bot = mm.TouchMarketMaker(SOL_MAX, client, live=True)
        for status, ok in ((404, True), (409, True), (410, False), (500, False)):
            client.cancel_error = HttpError("err", status)
            self.assertEqual(bot.cancel_order("x"), ok, f"status {status}")
        client.cancel_error = None
        self.assertTrue(bot.cancel_order("y"))
        self.assertEqual(client.cancelled, ["y"])


class TestDryRunSafety(unittest.TestCase):
    """A bot constructed with live=False must never touch order endpoints."""

    class ExplodingClient:
        def __getattr__(self, name):
            if name in ("create_order", "cancel_order", "batch_create_orders",
                        "batch_cancel_orders", "decrease_order"):
                raise AssertionError(f"dry-run bot called {name}!")
            raise AttributeError(name)

    def test_place_cancel_ttl_simulated(self):
        bot = mm.TouchMarketMaker(SOL_MAX, self.ExplodingClient(), live=False)
        now = 1000.0
        bot.place_order(mm.Quote("T1", "bid", 45, 10), now)
        bot.place_order(mm.Quote("T1", "ask", 55, 10), now)
        resting = bot.fetch_resting_orders(now + 1)
        self.assertEqual(sorted(mm.order_yes_book_cents(o) for o in resting),
                         [("ask", 55), ("bid", 45)])
        self.assertEqual(bot.fetch_resting_orders(now + mm.ORDER_TTL_SECS + 1), [])
        bot.place_order(mm.Quote("T1", "bid", 45, 10), now)
        self.assertEqual(bot.cancel_all_bot_orders(), 1)
        self.assertEqual(bot.state.sim_orders, {})

    def test_sim_orders_diff_roundtrip(self):
        bot = mm.TouchMarketMaker(SOL_MAX, self.ExplodingClient(), live=False)
        now = 1000.0
        desired = [mm.Quote("T1", "bid", 45, 7), mm.Quote("T1", "ask", 55, 10)]
        for q in desired:
            bot.place_order(q, now)
        place, cancel = mm.diff_orders(desired, bot.fetch_resting_orders(now + 60),
                                       bot.state.order_ages, now + 60)
        self.assertEqual((place, cancel), ([], []))


class TestSingletonLock(unittest.TestCase):
    """One live bot per market: duplicates each keep their own ledger, so the
    per-side/level caps would silently double."""

    def test_acquire_release_and_takeover_of_stale_lock(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(mm, "STATUS_DIR", d):
                self.assertTrue(mm.acquire_singleton("SOL-MAX"))
                path = os.path.join(d, "lock_SOL-MAX.pid")
                self.assertEqual(open(path).read().strip(), str(os.getpid()))
                # a dead owner's lock is taken over
                with open(path, "w") as f:
                    f.write("999999")
                with mock.patch.object(mm, "_pid_alive", return_value=False):
                    self.assertTrue(mm.acquire_singleton("SOL-MAX"))
                self.assertEqual(open(path).read().strip(), str(os.getpid()))
                # release only removes our own lock
                mm._release_singleton(path)
                self.assertFalse(os.path.exists(path))

    def test_refuses_when_other_instance_alive(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(mm, "STATUS_DIR", d):
                with open(os.path.join(d, "lock_SOL-MAX.pid"), "w") as f:
                    f.write("424242")
                with mock.patch.object(mm, "_pid_alive", return_value=True),                         mock.patch.object(mm, "_heartbeat_fresh", return_value=True):
                    self.assertFalse(mm.acquire_singleton("SOL-MAX"))

    def test_live_pid_but_stale_heartbeat_is_taken_over(self):
        # PID reuse must not park a market forever: without a fresh heartbeat
        # the lock is treated as abandoned.
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(mm, "STATUS_DIR", d):
                with open(os.path.join(d, "lock_SOL-MAX.pid"), "w") as f:
                    f.write("424242")
                with mock.patch.object(mm, "_pid_alive", return_value=True),                         mock.patch.object(mm, "_heartbeat_fresh", return_value=False):
                    self.assertTrue(mm.acquire_singleton("SOL-MAX"))

    def test_heartbeat_fresh_reads_status_mtime(self):
        import json, os, tempfile
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(mm, "STATUS_DIR", d):
                self.assertFalse(mm._heartbeat_fresh("SOL-MAX"))
                p = os.path.join(d, "status_SOL-MAX.json")
                with open(p, "w") as f:
                    json.dump({"market": "SOL-MAX"}, f)
                self.assertTrue(mm._heartbeat_fresh("SOL-MAX"))
                old = __import__("time").time() - 9999
                os.utime(p, (old, old))
                self.assertFalse(mm._heartbeat_fresh("SOL-MAX"))

    def test_unreadable_lock_dir_does_not_block_trading(self):
        with mock.patch.object(mm, "STATUS_DIR", "\\\\?\\Z:\\nonexistent"):
            self.assertTrue(mm.acquire_singleton("SOL-MAX"))


class TestMarketDataCache(unittest.TestCase):
    def test_roundtrip_expiry_and_types(self):
        import os, tempfile, time as _time
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(mm, "STATUS_DIR", d):
                self.assertIsNone(mm.cache_get("price", "TESTUSD", 10))
                mm.cache_put("price", "TESTUSD", 81.37)
                self.assertEqual(mm.cache_get("price", "TESTUSD", 10), 81.37)
                # candle rows survive the JSON roundtrip as 4-tuples
                rows = [(100, 1.0, 2.0, 0.5), (200, 1.1, 2.1, 0.6)]
                mm.cache_put("ohlc60", "TESTUSD", rows)
                back = [tuple(r) for r in mm.cache_get("ohlc60", "TESTUSD", 10)]
                self.assertEqual(back, rows)
                # age out via mtime
                p = os.path.join(d, "cache_price_TESTUSD.json")
                old = _time.time() - 999
                os.utime(p, (old, old))
                self.assertIsNone(mm.cache_get("price", "TESTUSD", 10))


class TestFailSafeLoop(unittest.TestCase):
    class FailingBot(mm.TouchMarketMaker):
        def run_cycle(self):
            raise mm.DataError("boom")

    def failing_bot(self):
        bot = self.FailingBot(SOL_MAX, TestDryRunSafety.ExplodingClient(), live=False)
        bot.state.sim_orders["x"] = {"order_id": "x", "ticker": "T1", "book_side": "bid",
                                     "yes_price": 45, "remaining_count": 10.0,
                                     "status": "resting", "expire_at": 1e12}
        return bot

    def test_failsafe_after_four_consecutive_errors(self):
        bot = self.failing_bot()
        sleeps = []

        def fake_sleep(secs):
            sleeps.append(secs)
            if len(sleeps) >= mm.FAILSAFE_CANCEL_AFTER + 1:
                raise SystemExit  # break the loop; finally must still run

        with mock.patch.object(mm.time, "sleep", fake_sleep):
            with self.assertRaises(SystemExit):
                bot.run()
        self.assertGreaterEqual(bot.state.consecutive_errors, mm.FAILSAFE_CANCEL_AFTER)
        self.assertEqual(bot.state.sim_orders, {}, "fail-safe should cancel resting orders")
        # backoff engaged: sleeps longer than the base poll interval
        self.assertTrue(all(s >= mm.POLL_SECS for s in sleeps))
        self.assertTrue(any(s > mm.POLL_SECS for s in sleeps))

    def test_fewer_errors_do_not_trip_failsafe(self):
        bot = self.failing_bot()
        sleeps = []

        def fake_sleep(secs):
            sleeps.append(secs)
            if len(sleeps) >= mm.FAILSAFE_CANCEL_AFTER - 1:
                raise SystemExit

        with mock.patch.object(mm.time, "sleep", fake_sleep):
            with self.assertRaises(SystemExit):
                bot.run()
        self.assertLess(bot.state.consecutive_errors, mm.FAILSAFE_CANCEL_AFTER)
        self.assertIn("x", bot.state.sim_orders, "orders must survive brief error runs")

    def test_wake_grace_suppresses_failsafe(self):
        bot = self.failing_bot()
        clock = {"t": 1_000_000.0}
        sleeps = []

        def fake_time():
            return clock["t"]

        def fake_sleep(secs):
            sleeps.append(secs)
            # First sleep spans a simulated 2h suspend; later sleeps are normal.
            clock["t"] += 7200.0 if len(sleeps) == 1 else float(secs)
            # Exit while still inside the post-resume grace window: one counted
            # pre-suspend error + two suppressed in-grace errors.
            if len(sleeps) >= 3:
                raise SystemExit

        with mock.patch.object(mm.time, "time", fake_time), \
                mock.patch.object(mm.time, "sleep", fake_sleep):
            with self.assertRaises(SystemExit):
                bot.run()
        # Error #1 counted pre-suspend; all errors inside the post-resume grace
        # window are ignored, so the fail-safe never fires.
        self.assertLessEqual(bot.state.consecutive_errors, 1)
        self.assertIn("x", bot.state.sim_orders, "grace must prevent the fail-safe")
        self.assertGreater(bot.state.errors_today, 1, "errors still tallied for the digest")

    def test_unexpected_exception_type_does_not_kill_loop(self):
        calls = {"n": 0}

        class KeyErrorBot(mm.TouchMarketMaker):
            def run_cycle(self):
                calls["n"] += 1
                raise KeyError("ticker")  # not a DataError/HttpError

        bot = KeyErrorBot(SOL_MAX, TestDryRunSafety.ExplodingClient(), live=False)

        def fake_sleep(_secs):
            if calls["n"] >= 2:
                raise SystemExit

        with mock.patch.object(mm.time, "sleep", fake_sleep):
            with self.assertRaises(SystemExit):
                bot.run()
        self.assertGreaterEqual(calls["n"], 2, "loop must survive unexpected exceptions")


class TestAlerter(unittest.TestCase):
    def creds(self, recipients=("9729713381@tmomail.net",)):
        return mock.patch.multiple(mm, ALERT_EMAIL_FROM="bot@gmail.com",
                                   ALERT_EMAIL_PASSWORD="app-pass",
                                   ALERT_RECIPIENTS=list(recipients))

    def smtp(self):
        return mock.patch.object(mm.smtplib, "SMTP_SSL")

    def sends(self, smtp_mock):
        return smtp_mock.return_value.__enter__.return_value.sendmail.call_args_list

    def test_disabled_without_creds(self):
        with mock.patch.multiple(mm, ALERT_EMAIL_FROM="", ALERT_EMAIL_PASSWORD=""):
            a = mm.Alerter("SOL-MAX", live=False)
            self.assertFalse(a.enabled)
            with self.smtp() as s:
                a.alert("breach", "test", key="T1")
            s.assert_not_called()
            self.assertEqual(a.today, [("breach", "test")])  # still recorded for daily

    def test_urgent_alert_sends_and_dedupes(self):
        with self.creds(), self.smtp() as s:
            a = mm.Alerter("SOL-MAX", live=False)
            a.alert("breach", "strike 90 touched", key="T1", now_ts=1000.0)
            a.alert("breach", "strike 90 touched again", key="T1", now_ts=2000.0)  # deduped
            a.alert("breach", "strike 95 touched", key="T2", now_ts=2000.0)        # new key
            a.alert("breach", "strike 90 later", key="T1",
                    now_ts=1000.0 + mm.ALERT_DEDUPE_SECS + 1)                      # window past
            self.assertEqual(len(self.sends(s)), 3)
            body = self.sends(s)[0][0][2]
            self.assertIn("DRY", body)
            self.assertIn("breach", body)

    def test_non_urgent_never_sends(self):
        with self.creds(), self.smtp() as s:
            a = mm.Alerter("SOL-MAX", live=False)
            a.alert("rollover", "now trading X", urgent=False)
            self.assertEqual(len(self.sends(s)), 0)
            self.assertEqual(len(a.today), 1)

    def test_sms_gateway_truncated_no_subject(self):
        with self.creds(), self.smtp() as s:
            a = mm.Alerter("SOL-MAX", live=False)
            a.send_message("x" * 1000, subject="ignored for sms")
            payload = self.sends(s)[0][0][2]
            # MIMEText payload: body is after the blank header separator
            headers, body = payload.split("\n\n", 1)
            self.assertLessEqual(len(body.strip()), mm.SMS_MAX_CHARS)
            self.assertIn("Subject: \n", headers + "\n")

    def test_email_recipient_full_body_with_subject(self):
        with self.creds(recipients=["owner@example.test"]), self.smtp() as s:
            a = mm.Alerter("SOL-MAX", live=False)
            a.send_message("x" * 1000, subject="daily summary")
            payload = self.sends(s)[0][0][2]
            headers, body = payload.split("\n\n", 1)
            self.assertGreater(len(body.strip()), mm.SMS_MAX_CHARS)
            self.assertIn("Subject: daily summary", headers)
            self.assertEqual(self.sends(s)[0][0][1], ["owner@example.test"])

    def test_html_multipart_for_email_plain_for_sms(self):
        with self.creds(recipients=["owner@example.test", "9729713381@tmomail.net"]), \
                self.smtp() as s:
            a = mm.Alerter("FLEET", live=True)
            a.send_message("plain body", subject="digest", html="<table><tr><td>x</td></tr></table>")
            payloads = {call[0][1][0]: call[0][2] for call in self.sends(s)}
            email_payload = payloads["owner@example.test"]
            self.assertIn("multipart/alternative", email_payload)
            self.assertIn("text/html", email_payload)
            self.assertIn("plain body", email_payload)
            sms_payload = payloads["9729713381@tmomail.net"]
            self.assertNotIn("text/html", sms_payload)

    def test_multiple_recipients_mixed(self):
        with self.creds(recipients=["9729713381@tmomail.net", "owner@example.test"]), \
                self.smtp() as s:
            a = mm.Alerter("SOL-MAX", live=False)
            self.assertTrue(a.send_message("hello"))
            self.assertEqual(len(self.sends(s)), 2)

    def test_is_sms_gateway(self):
        self.assertTrue(mm.Alerter._is_sms_gateway("9729713381@tmomail.net"))
        self.assertFalse(mm.Alerter._is_sms_gateway("owner@example.test"))
        self.assertFalse(mm.Alerter._is_sms_gateway("bot123@x.com"))

    def test_send_failure_never_raises(self):
        with self.creds(), self.smtp() as s:
            s.side_effect = OSError("smtp down")
            a = mm.Alerter("SOL-MAX", live=False)
            a.alert("failsafe", "boom", key="x")  # must not raise

    def test_daily_summary_timing(self):
        with self.creds(), self.smtp() as s,                 mock.patch.object(mm, "SUMMARY_HOUR_CT", 8):
            a = mm.Alerter("SOL-MAX", live=False)
            built = {"n": 0}

            def builder():
                built["n"] += 1
                return "summary body"

            # First tick at 07:00 CT (12:00 UTC in July, CDT=UTC-5): initializes only.
            a.maybe_daily_summary(utc(2026, 7, 10, 12, 0), builder)
            self.assertEqual(built["n"], 0)
            # Still before 08:00 CT.
            a.maybe_daily_summary(utc(2026, 7, 10, 12, 59), builder)
            self.assertEqual(built["n"], 0)
            # 08:01 CT crosses the hour -> fires once.
            a.maybe_daily_summary(utc(2026, 7, 10, 13, 1), builder)
            self.assertEqual(built["n"], 1)
            self.assertEqual(a.last_summary_body, "summary body")
            a.maybe_daily_summary(utc(2026, 7, 10, 14, 0), builder)
            self.assertEqual(built["n"], 1)  # not again the same day
            # Next day at 08:05 CT -> fires again.
            a.maybe_daily_summary(utc(2026, 7, 11, 13, 5), builder)
            self.assertEqual(built["n"], 2)
            # Summaries are STORED for the fleet digest, not emailed per-bot.
            self.assertEqual(len(self.sends(s)), 0)

    def test_daily_summary_per_bot_email_optin(self):
        with self.creds(), self.smtp() as s, \
                mock.patch.object(mm, "SUMMARY_HOUR_CT", 8), \
                mock.patch.dict(mm.os.environ, {"CMM_SUMMARY_EMAIL_PER_BOT": "1"}):
            a = mm.Alerter("SOL-MAX", live=False)
            a.maybe_daily_summary(utc(2026, 7, 10, 12, 0), lambda: "x")   # init
            a.maybe_daily_summary(utc(2026, 7, 10, 13, 1), lambda: "x")   # fires
            self.assertEqual(len(self.sends(s)), 1)

    def test_midday_start_does_not_blast(self):
        with self.creds(), self.smtp() as s:
            a = mm.Alerter("SOL-MAX", live=False)
            # First-ever tick already past the summary hour: initialize, no send.
            a.maybe_daily_summary(utc(2026, 7, 10, 18, 0), builder := (lambda: "x"))
            a.maybe_daily_summary(utc(2026, 7, 10, 23, 0), builder)
            self.assertEqual(len(self.sends(s)), 0)

    def test_build_daily_summary_resets_counters(self):
        bot = mm.TouchMarketMaker(SOL_MAX, None, live=False)
        st = bot.state
        st.live_price, st.sigma_daily, st.mtd_extreme = 81.5, 0.032, 82.65
        st.cycles_today, st.placed_today, st.cancelled_today, st.errors_today = 100, 40, 2, 1
        st.last_markets_line = "7/7 mkts quoted (38 quotes)"
        bot.alerter.today.append(("breach", "x"))
        body = bot.build_daily_summary()
        self.assertIn("SOL-MAX daily (DRY)", body)
        self.assertIn("$81.50", body)
        self.assertIn("cycles 100", body)
        self.assertIn("breachx1", body)
        self.assertLessEqual(len(body), mm.SMS_MAX_CHARS)
        self.assertEqual((st.cycles_today, st.placed_today), (0, 0))


class TestRefreshVol(unittest.TestCase):
    def test_partial_day_candle_excluded_from_returns(self):
        import random
        random.seed(3)
        sigma = 0.03
        closes = [100.0]
        for _ in range(200):
            closes.append(closes[-1] * math.exp(random.gauss(0, sigma)))
        now_utc = utc(2026, 7, 3, 0, 30)  # just after UTC midnight
        today_ts = int(utc(2026, 7, 3, 0, 0).timestamp())
        # last candle is "today" with a barely-moved close (the bias scenario)
        candles = [(today_ts - 86400 * (len(closes) - i), c, c, c)
                   for i, c in enumerate(closes)]
        candles.append((today_ts, closes[-1] * 1.0001, closes[-1], closes[-1]))
        expected = mm.blended_daily_vol(closes)

        bot = mm.TouchMarketMaker(SOL_MAX, None, live=False)
        with mock.patch.object(mm, "fetch_ohlc", return_value=candles):
            bot.refresh_vol(now_ts=1.0, now_utc=now_utc)
        self.assertAlmostEqual(bot.state.sigma_daily, expected, places=12)
        # the partial candle stays available for month-to-date extremes
        self.assertEqual(len(bot.state.daily_candles), len(candles))



# ---------------------------------------------------------------------------
# v2.6 monthly risk rules (Jack 2026-09-12 "ship 1, 2, 3, 4"): vol shrinkage
# toward the long-run median, ask floor on cheap tails, dollars-at-risk cap,
# inventory skew + reduce-only. ON only for MonthlyTouchMarketMaker (the live
# monthly entrypoint); the base class — reused by the annual and weekly
# variants — must behave exactly as before. These tests PIN the live values:
# changing a rule's parameter must break a test here.
# ---------------------------------------------------------------------------
import os
import statistics
import time
from datetime import timedelta


def _gbm_closes(n, sigma, seed, start=100.0):
    import random
    random.seed(seed)
    closes = [start]
    for _ in range(n):
        closes.append(closes[-1] * math.exp(random.gauss(0, sigma)))
    return closes


class TestLiveRiskRuleConfig(unittest.TestCase):
    def test_monthly_class_pins_the_shipped_values(self):
        m = mm.MonthlyTouchMarketMaker
        self.assertEqual(m.vol_shrink_w, 0.25)
        self.assertEqual(m.ask_min_fair_cents, 15)
        # $300 / 300 / 600 until the 1.5x size (Jack 2026-11-01 "1.5x now")
        self.assertEqual(m.max_event_risk_dollars, 450)
        self.assertEqual(m.skew_max_cents, 4)
        self.assertEqual(m.skew_full_at, 450)
        self.assertEqual(m.skew_edge_floor_cents, 3)
        self.assertEqual(m.reduce_only_at, 900)
        self.assertEqual(mm.MODEL_VERSION, "crypto_touch_mm_v2.7")   # v2.7: rule 5 momentum stand-down

    def test_base_class_rules_are_off(self):
        b = mm.TouchMarketMaker
        self.assertEqual(b.vol_shrink_w, 1.0)
        self.assertEqual(b.ask_min_fair_cents, 0)
        self.assertEqual(b.max_event_risk_dollars, float("inf"))
        self.assertEqual(b.skew_max_cents, 0)
        self.assertEqual(b.reduce_only_at, float("inf"))
        # the shipped ladder/caps are inherited unchanged: 3x8, 300/1500 since
        # the 1.5x size (Jack 2026-11-01 "1.5x now"; 3x5, 200/1000 before)
        self.assertEqual((mm.MonthlyTouchMarketMaker.num_levels,
                          mm.MonthlyTouchMarketMaker.contracts_per_level,
                          mm.MonthlyTouchMarketMaker.max_position,
                          mm.MonthlyTouchMarketMaker.max_event), (3, 8, 300, 1500))


class TestShrunkVol(unittest.TestCase):
    def test_w1_is_raw_bit_for_bit(self):
        closes = _gbm_closes(400, 0.03, 1)
        sigma, raw, med = mm.shrunk_daily_vol(closes, 1.0)
        self.assertEqual(sigma, mm.blended_daily_vol(closes))
        self.assertEqual(raw, sigma)
        self.assertIsNone(med)

    def test_w0_is_the_long_run_median(self):
        closes = _gbm_closes(400, 0.03, 2)
        sigma, raw, med = mm.shrunk_daily_vol(closes, 0.0)
        expected = statistics.median(mm.blended_daily_vol(closes[:i])
                                     for i in range(mm.VOL_MEDIAN_MIN_HISTORY, len(closes) + 1))
        self.assertAlmostEqual(med, expected, places=12)
        self.assertAlmostEqual(sigma, expected, places=12)
        self.assertEqual(mm.long_run_median_vol(closes), med)

    def test_variance_shrinkage_formula(self):
        closes = _gbm_closes(400, 0.03, 3)
        sigma, raw, med = mm.shrunk_daily_vol(closes, 0.25)
        self.assertAlmostEqual(sigma, math.sqrt(0.25 * raw ** 2 + 0.75 * med ** 2), places=12)
        lo, hi = sorted((raw, med))
        self.assertTrue(lo <= sigma <= hi)

    def test_low_vol_regime_is_lifted_toward_the_median(self):
        # 300 days at 4%/day then 100 quiet days at 1%: the raw EWMA/90d blend
        # sits near the quiet regime, the long-run median near 4% -> shrinkage
        # lifts sigma well above raw (the August 2026 failure mode).
        closes = _gbm_closes(300, 0.04, 4)
        quiet = _gbm_closes(100, 0.01, 5)
        closes += [closes[-1] * c / 100.0 for c in quiet[1:]]
        sigma, raw, med = mm.shrunk_daily_vol(closes, 0.25)
        self.assertGreater(med, raw * 1.5)
        self.assertGreater(sigma, raw * 1.3)

    def test_high_vol_regime_is_pulled_down(self):
        closes = _gbm_closes(300, 0.02, 8)
        wild = _gbm_closes(60, 0.06, 9)
        closes += [closes[-1] * c / 100.0 for c in wild[1:]]
        sigma, raw, med = mm.shrunk_daily_vol(closes, 0.25)
        self.assertLess(med, raw)
        self.assertLess(sigma, raw)

    def test_short_history_falls_back_to_raw(self):
        closes = _gbm_closes(100, 0.03, 6)   # <= VOL_MEDIAN_MIN_HISTORY closes
        sigma, raw, med = mm.shrunk_daily_vol(closes, 0.25)
        self.assertIsNone(med)
        self.assertEqual(sigma, raw)
        self.assertIsNone(mm.long_run_median_vol(closes))

    def test_refresh_vol_applies_the_class_weight(self):
        closes = _gbm_closes(400, 0.03, 7)
        today_ts = int(utc(2026, 9, 12, 0, 0).timestamp())
        candles = [(today_ts - 86400 * (len(closes) - i), c, c, c) for i, c in enumerate(closes)]
        base = mm.TouchMarketMaker(SOL_MAX, None, live=False)
        monthly = mm.MonthlyTouchMarketMaker(SOL_MAX, None, live=False)
        with mock.patch.object(mm, "fetch_ohlc", return_value=candles):
            base.refresh_vol(now_ts=1.0, now_utc=utc(2026, 9, 12, 0, 30))
            monthly.refresh_vol(now_ts=1.0, now_utc=utc(2026, 9, 12, 0, 30))
        raw = mm.blended_daily_vol(closes)
        self.assertEqual(base.state.sigma_daily, raw)
        self.assertIsNone(base.state.sigma_median)
        self.assertEqual(monthly.state.sigma_raw, raw)
        self.assertIsNotNone(monthly.state.sigma_median)
        w = mm.MonthlyTouchMarketMaker.vol_shrink_w
        self.assertAlmostEqual(monthly.state.sigma_daily,
                               math.sqrt(w * raw ** 2 + (1 - w) * monthly.state.sigma_median ** 2),
                               places=12)


class TestSkewedFairs(unittest.TestCase):
    def test_flat_or_disabled_is_identity(self):
        self.assertEqual(mm.skewed_fairs(50, 0, 4, 300, 5, 3), (50, 50))
        self.assertEqual(mm.skewed_fairs(50, 250, 0, 300, 5, 3), (50, 50))
        self.assertEqual(mm.skewed_fairs(50, 250, 4, 0, 5, 3), (50, 50))

    def test_long_inventory_shifts_down_with_edge_floor_on_asks(self):
        # full skew 4c on the discouraged side (bids), asks come in only 2c so
        # they keep 5-2 = 3c of edge vs the unskewed fair
        self.assertEqual(mm.skewed_fairs(50, 300, 4, 300, 5, 3), (46, 48))
        fair_bid, fair_ask = mm.skewed_fairs(50, 300, 4, 300, 5, 3)
        self.assertGreaterEqual(fair_ask + 5, 50 + 3)

    def test_short_inventory_is_the_mirror_image(self):
        self.assertEqual(mm.skewed_fairs(50, -300, 4, 300, 5, 3), (52, 54))

    def test_skew_is_proportional_and_saturates(self):
        self.assertEqual(mm.skewed_fairs(50, 150, 4, 300, 5, 3), (48, 48))
        self.assertEqual(mm.skewed_fairs(50, 900, 4, 300, 5, 3), (46, 48))
        self.assertEqual(mm.skewed_fairs(50, -900, 4, 300, 5, 3), (52, 54))

    def test_clamped_to_price_range(self):
        self.assertEqual(mm.skewed_fairs(2, 300, 4, 300, 5, 3), (1, 1))
        self.assertEqual(mm.skewed_fairs(98, -300, 4, 300, 5, 3), (99, 99))


class TestEventRisk(unittest.TestCase):
    def test_risk_dollars_by_direction(self):
        short, long = mm.event_risk_dollars({"A": -100, "B": 50, "C": -20}, {"A": 20, "B": 40})
        self.assertAlmostEqual(short, 100 * 0.8 + 20 * 0.5)   # C unpriced -> 50c
        self.assertAlmostEqual(long, 50 * 0.4)

    def test_risk_room(self):
        self.assertAlmostEqual(mm.risk_room_contracts(80, 300, 0.8), 275)
        self.assertEqual(mm.risk_room_contracts(320, 300, 0.8), 0.0)
        self.assertEqual(mm.risk_room_contracts(0, float("inf"), 0.8), float("inf"))
        self.assertEqual(mm.risk_room_contracts(0, 300, 0.0), float("inf"))


class RulesFakeClient(FakeClient):
    """FakeClient + the read endpoints one quoting cycle needs."""

    def __init__(self, markets, positions, books, programs=None):
        super().__init__()
        self.markets, self.positions, self.books = markets, positions, books
        self.programs = programs or []      # GET /incentive_programs records
        self.program_reads = []

    def get(self, path, params=None):
        if path != "/incentive_programs":
            raise AssertionError(f"unexpected GET {path}")
        self.program_reads.append(dict(params or {}))
        if isinstance(self.programs, Exception):
            raise self.programs
        return {"incentive_programs": list(self.programs), "next_cursor": ""}

    def get_event(self, event_ticker):
        return {"event": {"markets": self.markets}}

    def get_positions(self, **kwargs):
        return {"market_positions": [{"ticker": t, "position": p}
                                     for t, p in self.positions.items()]}

    def get_orderbook(self, ticker):
        bb, ba = self.books[ticker]
        return {"orderbook": {"yes": [[bb, 50]], "no": [[100 - ba, 50]]}}


def _mk(strike):
    return {"ticker": f"KXSOLMAXMON-SOL-26SEP30-{int(strike)}", "status": "active",
            "strike_type": "greater", "floor_strike": strike}


def _cycle(cls, markets, positions, books, fairs):
    """One live cycle with fairs pinned per strike; returns (bids, asks) per
    ticker as sorted YES-price lists plus the raw created orders."""
    client = RulesFakeClient(markets, positions, {m["ticker"]: books[m["floor_strike"]] for m in markets})
    bot = cls(SOL_MAX, client, live=True)
    bot.state.sigma_daily = 0.03
    bot.state.vol_fetched_at = time.time()      # skip the vol fetch
    bot.state.mtd_hourly_at = time.time()       # skip the hourly fetch (session extreme = spot)
    with mock.patch.object(bot.alerter, "alert"), \
         mock.patch.object(mm, "fetch_live_price", return_value=100.0), \
         mock.patch.object(mm, "fair_value_cents",
                           side_effect=lambda spot, strike, sigma, t, d: fairs[strike]), \
         mock.patch.object(bot, "window_end_utc",
                           return_value=datetime.now(timezone.utc) + timedelta(days=10)):
        bot.run_cycle()
    bids, asks = {}, {}
    for o in client.created:
        if o["side"] == "yes":
            bids.setdefault(o["ticker"], []).append((o["yes_price"], o["count"]))
        else:
            asks.setdefault(o["ticker"], []).append((100 - o["no_price"], o["count"]))
    return ({t: sorted(v, reverse=True) for t, v in bids.items()},
            {t: sorted(v) for t, v in asks.items()}, client.created)


class TestMonthlyRulesCycle(unittest.TestCase):
    CHEAP, MID = 116.0, 108.0

    def _markets(self):
        return [_mk(self.CHEAP), _mk(self.MID)]

    def test_ask_floor_suppresses_cheap_asks_only_for_the_monthly_class(self):
        books = {self.CHEAP: (10, 12), self.MID: (35, 45)}
        fairs = {self.CHEAP: 12, self.MID: 40}
        t_cheap, t_mid = _mk(self.CHEAP)["ticker"], _mk(self.MID)["ticker"]
        C = mm.CONTRACTS_PER_LEVEL
        b_bids, b_asks, _ = _cycle(mm.TouchMarketMaker, self._markets(), {}, books, fairs)
        self.assertEqual(b_asks[t_cheap], [(17, C), (19, C), (21, C)])   # base still sells
        self.assertEqual(b_bids[t_cheap], [(7, C), (5, C), (3, C)])
        m_bids, m_asks, _ = _cycle(mm.MonthlyTouchMarketMaker, self._markets(), {}, books, fairs)
        self.assertNotIn(t_cheap, m_asks)                                 # floor: no asks
        self.assertEqual(m_bids[t_cheap], [(7, C), (5, C), (3, C)])       # bids untouched
        self.assertEqual(m_asks[t_mid], [(45, C), (47, C), (49, C)])      # fair 40 >= 15: sells
        self.assertEqual(m_bids[t_mid], [(35, C), (33, C), (31, C)])

    def test_reduce_only_when_long_past_threshold(self):
        books = {self.CHEAP: (30, 34), self.MID: (35, 45)}
        fairs = {self.CHEAP: 32, self.MID: 40}
        t_cheap, t_mid = _mk(self.CHEAP)["ticker"], _mk(self.MID)["ticker"]
        long_ = mm.MonthlyTouchMarketMaker.reduce_only_at + 50   # +950 >= 900
        self.assertLess(long_, mm.MAX_EVENT_CONTRACTS)   # the base still has room
        positions = {t_cheap: long_}
        b_bids, b_asks, _ = _cycle(mm.TouchMarketMaker, self._markets(), positions, books, fairs)
        self.assertIn(t_mid, b_bids)          # base keeps buying the other strike
        m_bids, m_asks, _ = _cycle(mm.MonthlyTouchMarketMaker, self._markets(), positions, books, fairs)
        self.assertEqual(m_bids, {})          # monthly: no bids anywhere
        self.assertIn(t_mid, m_asks)          # asks (reducing) still quote
        self.assertIn(t_cheap, m_asks)

    def test_reduce_only_when_short_past_threshold(self):
        books = {self.CHEAP: (30, 34), self.MID: (35, 45)}
        fairs = {self.CHEAP: 32, self.MID: 40}
        t_cheap, t_mid = _mk(self.CHEAP)["ticker"], _mk(self.MID)["ticker"]
        # -950 short at fair 32 also puts $646 at risk (> $450 cap): both rules
        # agree — no asks; bids quote on both strikes.
        short = -(mm.MonthlyTouchMarketMaker.reduce_only_at + 50)
        self.assertGreater(-short * 0.68, mm.MonthlyTouchMarketMaker.max_event_risk_dollars)
        m_bids, m_asks, _ = _cycle(mm.MonthlyTouchMarketMaker, self._markets(),
                                   {t_cheap: short}, books, fairs)
        self.assertEqual(m_asks, {})
        self.assertIn(t_mid, m_bids)

    def test_risk_cap_blocks_asks_across_the_event(self):
        books = {self.CHEAP: (15, 25), self.MID: (35, 45)}
        fairs = {self.CHEAP: 20, self.MID: 40}
        t_cheap, t_mid = _mk(self.CHEAP)["ticker"], _mk(self.MID)["ticker"]
        # 600 x (100-20)c = $480 >= the $450 cap, while net -600 stays short of
        # reduce-only (900): the risk cap alone must block every strike's asks
        m = mm.MonthlyTouchMarketMaker
        self.assertGreaterEqual(600 * 0.8, m.max_event_risk_dollars)
        self.assertLess(600, m.reduce_only_at)
        positions = {t_cheap: -600.0}
        b_bids, b_asks, _ = _cycle(mm.TouchMarketMaker, self._markets(), positions, books, fairs)
        self.assertIn(t_mid, b_asks)
        m_bids, m_asks, _ = _cycle(mm.MonthlyTouchMarketMaker, self._markets(), positions, books, fairs)
        self.assertEqual(m_asks, {})          # every strike's sell room is zero
        self.assertIn(t_mid, m_bids)          # buying (reducing) still allowed

    def test_risk_cap_shaves_the_ladder(self):
        class TightRisk(mm.MonthlyTouchMarketMaker):
            max_event_risk_dollars = 22.0
            skew_max_cents = 0

        books = {self.CHEAP: (15, 25), self.MID: (35, 45)}
        fairs = {self.CHEAP: 20, self.MID: 40}
        t_cheap, t_mid = _mk(self.CHEAP)["ticker"], _mk(self.MID)["ticker"]
        _b, asks, _ = _cycle(TightRisk, self._markets(), {}, books, fairs)
        # near-money first: MID (fair 40) quotes its full 3x8 = 24 asks =
        # $14.40 at risk; CHEAP (fair 20, 80c/ct) then gets (22-14.4)/0.8 = 9.5
        # -> 9 contracts, not 24.
        self.assertEqual(sum(c for _p, c in asks[t_mid]), 24)
        self.assertEqual(sum(c for _p, c in asks[t_cheap]), 9)

    def test_inventory_skew_moves_quotes_against_the_position(self):
        books = {self.CHEAP: (30, 34), self.MID: (46, 54)}
        fairs = {self.CHEAP: 32, self.MID: 50}
        t_cheap, t_mid = _mk(self.CHEAP)["ticker"], _mk(self.MID)["ticker"]
        C = mm.CONTRACTS_PER_LEVEL
        # half of skew_full_at (450 -> 225) -> 2c skew
        positions = {t_cheap: mm.MonthlyTouchMarketMaker.skew_full_at / 2}
        b_bids, b_asks, _ = _cycle(mm.TouchMarketMaker, self._markets(), positions, books, fairs)
        self.assertEqual(b_bids[t_mid], [(45, C), (43, C), (41, C)])
        self.assertEqual(b_asks[t_mid], [(55, C), (57, C), (59, C)])
        m_bids, m_asks, _ = _cycle(mm.MonthlyTouchMarketMaker, self._markets(), positions, books, fairs)
        self.assertEqual(m_bids[t_mid], [(43, C), (41, C), (39, C)])   # bids back off 2c
        self.assertEqual(m_asks[t_mid], [(54, C), (56, C), (58, C)])   # asks join the book's 54

    def test_flat_book_monthly_matches_base_when_fair_is_above_floor(self):
        books = {self.CHEAP: (30, 34), self.MID: (35, 45)}
        fairs = {self.CHEAP: 32, self.MID: 40}
        b = _cycle(mm.TouchMarketMaker, self._markets(), {}, books, fairs)
        m = _cycle(mm.MonthlyTouchMarketMaker, self._markets(), {}, books, fairs)
        self.assertEqual(b[:2], m[:2])

    def test_status_carries_risk_and_sigma_fields(self):
        books = {self.CHEAP: (15, 25), self.MID: (35, 45)}
        fairs = {self.CHEAP: 20, self.MID: 40}
        t_cheap = _mk(self.CHEAP)["ticker"]
        client = RulesFakeClient(self._markets(), {t_cheap: -100.0},
                                 {m["ticker"]: books[m["floor_strike"]] for m in self._markets()})
        bot = mm.MonthlyTouchMarketMaker(SOL_MAX, client, live=True)
        bot.state.sigma_daily = 0.03
        bot.state.vol_fetched_at = time.time()
        bot.state.mtd_hourly_at = time.time()
        with mock.patch.object(bot.alerter, "alert"), \
             mock.patch.object(mm, "fetch_live_price", return_value=100.0), \
             mock.patch.object(mm, "fair_value_cents",
                               side_effect=lambda spot, strike, sigma, t, d: fairs[strike]), \
             mock.patch.object(bot, "window_end_utc",
                               return_value=datetime.now(timezone.utc) + timedelta(days=10)):
            bot.run_cycle()
        self.assertAlmostEqual(bot.state.risk_short, 100 * 0.8)
        self.assertEqual(bot.state.risk_long, 0.0)
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(bot, "status_dir", d):
                bot.write_status(datetime.now(timezone.utc))
            import json as _json
            st = _json.load(open(os.path.join(d, f"status_{SOL_MAX.key}.json")))
        self.assertEqual(st["risk_short_dollars"], 80.0)
        self.assertIn("sigma_median", st)


# ---------------------------------------------------------------------------
# Shard-cash guard + accepted-order accounting (2026-10-01). Shard 2's cash ran
# out on 9/30 and every new-risk crypto order bounced HTTP 400 for most of a
# day while the status line read "8/8 mkts quoted". These pin: refusals are
# counted and logged WITH Kalshi's reason, the book line counts what is on the
# book, and new-risk orders are held (reducing ones still go) while the shard
# can't fund them.
# ---------------------------------------------------------------------------
import json as _json
import tempfile

NO_CASH = {"balance_breakdown": [{"exchange_index": 0, "balance": "8260.2596"},
                                 {"exchange_index": 2, "balance": "0.0001"}]}
FUNDED = {"balance_breakdown": [{"exchange_index": 0, "balance": "6204.6732"},
                                {"exchange_index": 2, "balance": "2000.0001"}]}
INSUFFICIENT = '{"error":{"code":"insufficient_balance","message":"Insufficient balance"}}'
UNEXPLAINED = '{"code":"bad_request","message":"bad request"}'


def _http(status, body):
    e = HttpError("Bad Request" if status == 400 else "err", status)
    e.body = body
    return e


class GuardClient(RulesFakeClient):
    """RulesFakeClient that reports shard balances and refuses orders on
    demand: refuse(create_kwargs) returns the HttpError to raise, or None."""

    def __init__(self, balance=FUNDED, refuse=None, markets=(), positions=None, books=None):
        super().__init__(list(markets), positions or {}, books or {})
        self.balance = balance
        self.refuse = refuse or (lambda kw: None)
        self.balance_calls = 0
        self.attempts = []

    def get_balance(self):
        self.balance_calls += 1
        if isinstance(self.balance, Exception):
            raise self.balance
        return self.balance

    def create_order(self, **kwargs):
        self.attempts.append(kwargs)
        err = self.refuse(kwargs)
        if err is not None:
            raise err
        return super().create_order(**kwargs)


class _GuardBase(unittest.TestCase):
    """Points the fleet file cache (where the shard balance is shared) at a
    temp dir: the real one is the live fleet's."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        patcher = mock.patch.object(mm, "STATUS_DIR", tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(tmp.cleanup)

    def bot(self, client, live=True, shards=None):
        b = mm.TouchMarketMaker(SOL_MAX, client, live=live)
        b.alerter.enabled = False
        b.state.shard_by_ticker = dict({"T1": 2, "T2": 2} if shards is None else shards)
        return b

    def forget_balance(self):
        try:
            os.remove(mm._cache_path("balance", "shards"))
        except OSError:
            pass


class TestRefusalAccounting(_GuardBase):
    def test_http_error_detail_carries_kalshi_reason(self):
        d = mm.http_error_detail(_http(400, INSUFFICIENT))
        self.assertTrue(d.startswith("HttpError(400 Bad Request): "), d)
        self.assertIn("insufficient_balance", d)
        self.assertEqual(mm.http_error_detail(HttpError("Not Found", 404)),
                         "HttpError(404 Not Found)")
        self.assertLess(len(mm.http_error_detail(_http(400, "x" * 1000), max_chars=50)), 90)

    def test_insufficient_balance_markers(self):
        for body in (INSUFFICIENT, '{"code":"available_balance_too_low"}', "INSUFFICIENT_BALANCE"):
            self.assertTrue(mm.is_insufficient_balance(_http(400, body)), body)
        for body in (UNEXPLAINED, "", '{"code":"post_only_cross"}'):
            self.assertFalse(mm.is_insufficient_balance(_http(400, body)), body)
        self.assertFalse(mm.is_insufficient_balance(HttpError("Conflict", 409)))   # no body

    def test_collateral_is_the_side_bought(self):
        self.assertAlmostEqual(mm.quote_collateral_dollars(mm.Quote("T", "bid", 45, 5)), 2.25)
        self.assertAlmostEqual(mm.quote_collateral_dollars(mm.Quote("T", "ask", 80, 5)), 1.00)

    def test_new_risk_flags(self):
        q = mm.Quote
        to_place = [q("T1", "bid", 40, 5), q("T1", "bid", 38, 5), q("T1", "ask", 60, 5),
                    q("T2", "ask", 60, 5), q("T3", "bid", 40, 5)]
        # T1 short 7: the first 5-lot bid reduces, the second would overshoot;
        # the T1 ask adds to the short; T2 long 5: its ask reduces; T3 is flat
        self.assertEqual(mm.new_risk_flags(to_place, [], set(), {"T1": -7, "T2": 5}),
                         [False, True, True, False, True])

    def test_resting_reducers_use_up_the_room_unless_cancelled(self):
        resting = [{"order_id": "r1", "ticker": "T1", "book_side": "bid", "yes_price": 41,
                    "remaining_count": 5.0, "status": "resting"}]
        to_place = [mm.Quote("T1", "bid", 39, 5)]
        self.assertEqual(mm.new_risk_flags(to_place, resting, set(), {"T1": -5}), [True])
        self.assertEqual(mm.new_risk_flags(to_place, resting, {"r1"}, {"T1": -5}), [False])

    def test_place_order_reports_and_logs_refusals(self):
        b = self.bot(GuardClient(refuse=lambda kw: _http(400, INSUFFICIENT)))
        with mock.patch.object(mm, "log") as lg:
            ok = b.place_order(mm.Quote("T1", "bid", 45, 5), 1000.0)
        self.assertFalse(ok)
        self.assertEqual(b.state.rejected_today, 1)
        self.assertIn("insufficient_balance", b.state.last_reject)
        self.assertTrue(any("insufficient_balance" in c.args[0] for c in lg.call_args_list))
        self.assertEqual(b._last_place_error.status, 400)
        self.assertEqual(b.state.ledger, {})

    def test_accepted_dry_and_envelope_outcomes(self):
        b = self.bot(GuardClient())
        self.assertTrue(b.place_order(mm.Quote("T1", "bid", 45, 5), 1000.0))
        self.assertFalse(b.place_order(mm.Quote("T1", "bid", 95, 5), 1000.0))   # envelope
        self.assertIsNone(b._last_place_error)
        self.assertEqual(b.state.rejected_today, 0)
        dry = mm.TouchMarketMaker(SOL_MAX, None, live=False)
        self.assertTrue(dry.place_order(mm.Quote("T1", "bid", 45, 5), 1000.0))

    def test_side_cap_returns_only_accepted_orders(self):
        n = {"i": 0}

        def every_other(kw):
            n["i"] += 1
            return _http(400, '{"code":"post_only_cross"}') if n["i"] % 2 == 0 else None
        client = GuardClient(refuse=every_other)
        b = self.bot(client, shards={})
        to_place = [mm.Quote("T1", "bid", 45 - 2 * i, 5) for i in range(3)]
        self.assertEqual(b.place_with_side_cap(to_place, [], set(), 1000.0), 2)
        self.assertEqual((b.state.rejected_today, b.state.last_cycle_rejected), (1, 1))
        self.assertEqual(client.balance_calls, 0)        # shard unknown: guard idle

    def test_quiet_summary_keeps_the_old_format(self):
        b = mm.TouchMarketMaker(SOL_MAX, None, live=False)
        b.state.placed_today = 40
        body = b.build_daily_summary()
        self.assertIn("placed 40, cxl 0, errs 0", body)
        self.assertNotIn("rej", body)
        self.assertNotIn("CASH GUARD", body)


class TestCashGuard(_GuardBase):
    def wave(self):
        # T1 short 10: its 5-lot bid only reduces; the T1 ask and the T2 bid add risk
        q = mm.Quote
        return ([q("T1", "bid", 40, 5), q("T1", "ask", 60, 5), q("T2", "bid", 30, 5)],
                {"T1": -10.0})

    def sent(self, client):
        return [(a["ticker"], a["side"]) for a in client.attempts]

    def test_dry_shard_holds_new_risk_and_still_reduces(self):
        client = GuardClient(balance=NO_CASH)
        b = self.bot(client)
        to_place, pos = self.wave()
        self.assertEqual(b.place_with_side_cap(to_place, [], set(), 1000.0, pos), 1)
        self.assertEqual(self.sent(client), [("T1", "yes")])       # the reducing bid only
        self.assertEqual((b.state.held_today, b.state.last_cycle_held), (2, 2))
        self.assertEqual(b.state.cash_guard["kind"], "dry")
        self.assertIn("shard 2 cash $0.00", b.state.cash_guard["reason"])
        self.assertEqual([c for c, _m in b.alerter.today], ["shard_cash"])

    def test_funded_shard_sends_everything_and_clears_a_dry_guard(self):
        client = GuardClient(balance=NO_CASH)
        b = self.bot(client)
        to_place, pos = self.wave()
        b.place_with_side_cap(to_place, [], set(), 1000.0, pos)
        client.balance = FUNDED
        self.forget_balance()
        self.assertEqual(b.place_with_side_cap(to_place, [], set(), 1060.0, pos), 3)
        self.assertIsNone(b.state.cash_guard)
        self.assertEqual(len(b.alerter.today), 1)                  # alerted on the way IN only

    def test_insufficient_balance_refusal_pauses_new_risk(self):
        # The balance still reads $2,000 (Kalshi's balance does not net out
        # resting orders) and Kalshi refuses anyway: the rest of the wave and
        # every cycle inside the pause hold new risk; the reducing bid still goes.
        client = GuardClient(refuse=lambda kw: (None if kw["side"] == "yes" and kw["ticker"] == "T1"
                                                else _http(400, INSUFFICIENT)))
        b = self.bot(client)
        to_place, pos = self.wave()
        self.assertEqual(b.place_with_side_cap(to_place, [], set(), 1000.0, pos), 1)
        self.assertEqual(self.sent(client), [("T1", "yes"), ("T1", "no")])   # T2 never sent
        self.assertEqual(b.state.last_cycle_held, 1)
        self.assertEqual(b.state.cash_guard["kind"], "rejected")
        self.assertEqual(b.state.cash_pause_until, 1000.0 + mm.CASH_GUARD_PAUSE_SECS)
        client.attempts.clear()
        b.place_with_side_cap(to_place, [], set(), 1060.0, pos)
        self.assertEqual(self.sent(client), [("T1", "yes")])
        # pause over and Kalshi accepts again: the first new-risk accept clears it
        client.refuse = lambda kw: None
        self.assertEqual(b.place_with_side_cap(to_place, [], set(),
                                               1001.0 + mm.CASH_GUARD_PAUSE_SECS, pos), 3)
        self.assertIsNone(b.state.cash_guard)

    def test_unexplained_400_burst_trips_after_the_threshold(self):
        client = GuardClient(refuse=lambda kw: _http(400, UNEXPLAINED))
        b = self.bot(client)
        to_place = ([mm.Quote("T2", "bid", 30 - 2 * i, 5) for i in range(3)]
                    + [mm.Quote("T1", "bid", 30 - 2 * i, 5) for i in range(3)])
        self.assertEqual(b.place_with_side_cap(to_place, [], set(), 1000.0, {}), 0)
        self.assertEqual(len(client.attempts), mm.CASH_GUARD_REJECT_TRIP)
        self.assertEqual(b.state.last_cycle_held, len(to_place) - mm.CASH_GUARD_REJECT_TRIP)
        self.assertEqual(b.state.cash_guard["kind"], "rejected")
        self.assertIn("bad_request", b.state.cash_guard["reason"])

    def test_crosses_and_an_accepted_order_do_not_trip(self):
        client = GuardClient(refuse=lambda kw: _http(400, '{"code":"post_only_cross"}'))
        b = self.bot(client)
        b.place_with_side_cap([mm.Quote("T2", "bid", 30 - 2 * i, 5) for i in range(3)],
                              [], set(), 1000.0, {})
        self.assertEqual(len(client.attempts), 3)
        self.assertIsNone(b.state.cash_guard)
        n = {"i": 0}

        def first_ok(kw):
            n["i"] += 1
            return None if n["i"] == 1 else _http(400, UNEXPLAINED)
        client.refuse = first_ok
        client.attempts.clear()
        to_place = ([mm.Quote("T1", "bid", 30 - 2 * i, 5) for i in range(3)]
                    + [mm.Quote("T1", "ask", 70 + 2 * i, 5) for i in range(3)])
        b.place_with_side_cap(to_place, [], set(), 1000.0, {})
        self.assertEqual(len(client.attempts), 6)
        self.assertIsNone(b.state.cash_guard)

    def test_balance_read_failure_fails_open(self):
        client = GuardClient(balance=RuntimeError("read timeout"))
        b = self.bot(client)
        to_place, pos = self.wave()
        self.assertEqual(b.place_with_side_cap(to_place, [], set(), 1000.0, pos), 3)
        self.assertIsNone(b.state.cash_guard)

    def test_unknown_shard_never_reads_the_balance(self):
        client = GuardClient(balance=NO_CASH)
        b = self.bot(client, shards={})
        to_place, pos = self.wave()
        self.assertEqual(b.place_with_side_cap(to_place, [], set(), 1000.0, pos), 3)
        self.assertEqual(client.balance_calls, 0)

    def test_kill_switch_and_dry_run_skip_the_guard(self):
        class Off(mm.TouchMarketMaker):
            cash_guard_enabled = False
        client = GuardClient(balance=NO_CASH)
        off = Off(SOL_MAX, client, live=True)
        off.alerter.enabled = False
        off.state.shard_by_ticker = {"T1": 2, "T2": 2}
        to_place, pos = self.wave()
        self.assertEqual(off.place_with_side_cap(to_place, [], set(), 1000.0, pos), 3)
        dry = self.bot(client, live=False)
        self.assertEqual(dry.place_with_side_cap(to_place, [], set(), 1000.0, pos), 3)
        self.assertEqual(client.balance_calls, 0)
        self.assertTrue(mm.TouchMarketMaker.cash_guard_enabled)    # ON in every fleet

    def test_balance_read_is_shared_through_the_fleet_cache(self):
        c1, c2 = GuardClient(), GuardClient()
        to_place, pos = self.wave()
        self.bot(c1).place_with_side_cap(to_place, [], set(), 1000.0, pos)
        self.bot(c2).place_with_side_cap(to_place, [], set(), 1000.0, pos)
        self.assertEqual((c1.balance_calls, c2.balance_calls), (1, 0))

    def test_note_market_shards(self):
        b = self.bot(GuardClient())
        b.note_market_shards([{"ticker": "A", "exchange_index": 2}, {"ticker": "B"},
                              {"ticker": "C", "exchange_index": "0"}])
        self.assertEqual(b.state.shard_by_ticker, {"A": 2, "C": 0})


class TestCashGuardCycle(_GuardBase):
    """The monthly fleet's real cycle as it stood on the morning of 10/1."""
    CHEAP, MID = 116.0, 108.0

    def cycle(self, balance, refuse=None):
        markets = [dict(_mk(self.CHEAP), exchange_index=2), dict(_mk(self.MID), exchange_index=2)]
        books = {self.CHEAP: (30, 34), self.MID: (35, 45)}
        fairs = {self.CHEAP: 32, self.MID: 40}
        client = GuardClient(balance=balance, refuse=refuse, markets=markets,
                             books={m["ticker"]: books[m["floor_strike"]] for m in markets})
        bot = mm.MonthlyTouchMarketMaker(SOL_MAX, client, live=True)
        bot.alerter.enabled = False
        bot.state.sigma_daily = 0.03
        bot.state.vol_fetched_at = time.time()
        bot.state.mtd_hourly_at = time.time()
        with mock.patch.object(mm, "fetch_live_price", return_value=100.0), \
             mock.patch.object(mm, "fair_value_cents",
                               side_effect=lambda spot, strike, sigma, t, d: fairs[strike]), \
             mock.patch.object(bot, "window_end_utc",
                               return_value=datetime.now(timezone.utc) + timedelta(days=10)):
            bot.run_cycle()
        return bot, client

    def test_dry_shard_sends_nothing_and_says_so(self):
        bot, client = self.cycle(NO_CASH)
        self.assertEqual(client.attempts, [])
        self.assertEqual(set(bot.state.shard_by_ticker.values()), {2})
        line = bot.state.last_markets_line
        self.assertTrue(line.startswith("0/2 mkts quoted (0 resting, "), line)
        self.assertIn("held by cash guard", line)
        self.assertEqual(bot.state.placed_today, 0)
        self.assertEqual(bot.state.held_today, 12)

    def test_refused_wave_reads_as_refused_not_quoted(self):
        bot, client = self.cycle(FUNDED, refuse=lambda kw: _http(400, INSUFFICIENT))
        self.assertEqual(len(client.attempts), 1)          # the first refusal trips it
        self.assertEqual(client.created, [])
        self.assertTrue(bot.state.last_markets_line.startswith(
            "0/2 mkts quoted (0 resting, 1 rejected, 11 held by cash guard)"),
            bot.state.last_markets_line)
        self.assertEqual((bot.state.placed_today, bot.state.rejected_today), (0, 1))

    def test_funded_cycle_counts_the_book(self):
        bot, client = self.cycle(FUNDED)
        self.assertEqual(len(client.created), 12)
        self.assertEqual(bot.state.last_markets_line, "2/2 mkts quoted (12 resting)")
        self.assertEqual(bot.state.placed_today, 12)
        self.assertIsNone(bot.state.cash_guard)

    def test_status_and_summary_carry_the_guard(self):
        bot, _client = self.cycle(NO_CASH)
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(bot, "status_dir", d):
                bot.write_status(datetime.now(timezone.utc))
            with open(os.path.join(d, f"status_{SOL_MAX.key}.json"), encoding="utf-8") as f:
                st = _json.load(f)
        self.assertEqual(st["cash_guard"]["kind"], "dry")
        self.assertEqual((st["held_today"], st["rejected_today"], st["placed_today"]), (12, 0, 0))
        body = bot.build_daily_summary()
        self.assertIn("placed 0, held 12, cxl 0", body)
        self.assertIn("CASH GUARD: shard 2 cash $0.00", body)
        self.assertEqual((bot.state.held_today, bot.state.rejected_today), (0, 0))


def _digest_module():
    # Importing send_daily_digest copies ALERT_EMAIL_* from the registry into
    # os.environ (for its Task Scheduler runs); keep that out of the test run.
    with mock.patch.dict(os.environ, {}):
        import send_daily_digest
    return send_daily_digest


class TestDigestCashFlags(unittest.TestCase):
    def setUp(self):
        self.sdd = _digest_module()

    def write(self, d, name, **fields):
        st = {"market": name,
              "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        st.update(fields)
        with open(os.path.join(d, f"status_{name}.json"), "w", encoding="utf-8") as f:
            _json.dump(st, f)

    def test_health_line_flags_the_guard_and_refusals(self):
        with tempfile.TemporaryDirectory() as d:
            self.write(d, "BTC-MAX",
                       cash_guard={"kind": "dry", "since": "2026-10-01T04:16:20Z",
                                   "reason": "shard 2 cash $0.00 < $73.10 of new-risk orders"},
                       summary_body="BTC-MAX daily (LIVE): x | cycles 2511, placed 0, "
                                    "rej 25836, cxl 0, errs 1 | alerts: none")
            self.write(d, "ETH-MAX", summary_body="ETH-MAX daily (LIVE): x | cycles 2511, "
                                                  "placed 900, rej 3, cxl 10, errs 0 | alerts: none")
            line = self.sdd.fleet_health(d, "Monthly bots")
            guards = self.sdd.active_cash_guards([d])
        self.assertIn("2/2 alive, 1 errors", line)
        self.assertIn("BTC-MAX CASH GUARD since 2026-10-01T04:16:20Z", line)
        self.assertIn("BTC-MAX 25836 orders refused vs 0 accepted", line)
        self.assertNotIn("ETH-MAX", line)
        self.assertEqual([name for name, _g in guards], ["BTC-MAX"])

    def test_balance_split_and_warnings(self):
        shards = self.sdd.shard_balances(
            {"balance_breakdown": [{"exchange_index": 0, "balance": "8260.2596"},
                                   {"exchange_index": 1, "balance": "0.0000"},
                                   {"exchange_index": 2, "balance": "0.0001"}]})
        self.assertEqual(shards, {0: 8260.2596, 1: 0.0, 2: 0.0001})
        self.assertEqual(self.sdd.balance_label(8260.26, shards),
                         "$8,260.26 (shard 0 $8,260.26 + crypto shard 2 $0.00)")
        warn = self.sdd.cash_warnings(shards, [])
        self.assertEqual(len(warn), 1)
        self.assertIn("Crypto shard 2 cash is $0.00", warn[0])
        self.assertEqual(self.sdd.cash_warnings({0: 6204.67, 2: 2000.0}, []), [])
        guards = [("BTC-MAX", {"reason": "shard 2 cash $0.00 < $73.10 of new-risk orders"})]
        self.assertIn("on 1 bot (BTC-MAX): shard 2 cash $0.00",
                      self.sdd.cash_warnings({2: 2000.0}, guards)[0])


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


class TestRiskGateMonthly(unittest.TestCase):
    """The monthly bot publishes its legs and runs the gate in its quoting step."""

    def _run(self, mode, positions=None, other=None, live_reward=None):
        import time as _t
        from datetime import timedelta
        folder = self.tmp.name
        now = datetime.now(timezone.utc)
        if other is not None:
            _other_bot(folder, "SOL", other, now, "status_SOL.json")
        mk = {"ticker": "KXSOLMAXMON-SOL-26SEP30-108", "status": "active",
              "strike_type": "greater", "floor_strike": 108.0,
              "expected_expiration_time": (now + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        client = RulesFakeClient([mk], positions or {}, {mk["ticker"]: (35, 45)})
        bot = mm.MonthlyTouchMarketMaker(SOL_MAX, client, live=True)
        bot.status_dir = folder
        bot.risk_status_dirs = [folder]
        bot.state.sigma_daily = 0.03
        bot.state.vol_fetched_at = _t.time()
        bot.state.mtd_hourly_at = _t.time()
        if live_reward is not None:            # as the launcher sets them; a program live or over
            bot.program_size_mult, bot.program_coin_risk = 1.0, 1000.0
            bot.state.program_windows = {mk["ticker"]: [(0.0, 9e9 if live_reward else 1.0)]}
        lines = []
        with mock.patch.object(bot.alerter, "alert"), \
             mock.patch.object(bot, "refresh_programs"), \
             mock.patch.object(mm, "fetch_live_price", return_value=100.0), \
             mock.patch.object(mm, "fair_value_cents", return_value=40), \
             mock.patch.object(bot, "window_end_utc", return_value=now + timedelta(days=10)), \
             mock.patch.object(crypto_risk, "coin_beta", return_value=1.0), \
             mock.patch.object(mm, "log", side_effect=lines.append), \
             mock.patch.dict(_ros.environ, {"CRYPTO_RISK_GATE": mode}):
            bot.run_cycle()
        bot.write_status(now)
        sides = {}
        for o in client.created:
            k = "bid" if o["side"] == "yes" else "ask"
            sides[k] = sides.get(k, 0) + o["count"]
        return bot, sides, lines

    def setUp(self):
        self.tmp = _rtemp.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_the_risk_block_lands_in_the_status_file(self):
        self._run("off", positions={"KXSOLMAXMON-SOL-26SEP30-108": -20.0})
        with open(_ros.path.join(self.tmp.name, "status_SOL-MAX.json"), encoding="utf-8") as f:
            r = _rjson.load(f)["risk"]
        self.assertEqual((r["asset"], r["fleet"], r["legs"]), ("SOL", "monthly", 1))
        self.assertLess(r["delta_1pct"], 0)             # short "how high" = short SOL
        self.assertLess(r["pnl"]["coin+10"], 0)

    def test_on_cuts_the_long_side_when_sol_minus_10_is_blown(self):
        blown = {"coin-10": -600.0}                      # SOL already loses $600 on -10%
        _b, off, _ = self._run("off", other=blown)
        _b, on, _ = self._run("on", other=blown)
        _b, dry, lines = self._run("dry", other=blown)
        self.assertGreater(off.get("bid", 0), 0)
        self.assertEqual(on.get("bid", 0), 0)            # a "how high" YES buy is long SOL
        self.assertEqual(on.get("ask", 0), off.get("ask", 0))
        self.assertEqual(dry, off)
        self.assertTrue(any("risk gate (dry) buy room" in ln for ln in lines))

    def test_the_coin_limit_is_1000_while_a_reward_program_is_live_and_500_otherwise(self):
        # Jack 2027-01-02: "Increases it to 1000", "Only when there are rewards"
        for loss, live, quotes in ((600.0, True, True), (600.0, False, False), (600.0, None, False),
                                   (1000.0, True, False)):
            with self.subTest(loss=loss, live=live):
                _b, on, _l = self._run("on", other={"coin-10": -loss}, live_reward=live)
                self.assertEqual(on.get("bid", 0) > 0, quotes)
                with open(_ros.path.join(self.tmp.name, "status_SOL-MAX.json"), encoding="utf-8") as f:
                    self.assertEqual(_rjson.load(f)["risk"].get("coin_limit"), 1000.0 if live else None)
        # the all-coins limit has not moved
        _b, on, _l = self._run("on", other={"all-10": -1200.0}, live_reward=True)
        self.assertEqual(on.get("bid", 0), 0)

    def test_the_reward_time_coin_limit_is_off_by_default_and_1000_in_both_launchers(self):
        import crypto_annual_mm as ann
        import crypto_caps as cc
        import crypto_touch_mm_weekly as wk
        import crypto_updown_mm as ud
        for cls in (mm.TouchMarketMaker, mm.MonthlyTouchMarketMaker, wk.WeeklyTouchMarketMaker,
                    ud.UpDownMarketMaker, ann.AnnualMarketMaker):
            self.assertEqual(cls.program_coin_risk, 0, cls.__name__)
        self.assertIn("program_coin_risk", vars(wk.WeeklyTouchMarketMaker))
        here = _ros.path.dirname(_ros.path.abspath(mm.__file__))
        for name, var in (("run_crypto_touch_mm.ps1", "CMM_PROGRAM_COIN_RISK"),
                          ("run_crypto_annual_mm.ps1", "CAY_PROGRAM_COIN_RISK"),
                          ("run_crypto_updown_mm.ps1", None)):
            with open(_ros.path.join(here, name), encoding="utf-8-sig") as f:
                src = f.read()
            self.assertIn("set CRYPTO_RISK_COIN_10=500&& ", src, name)      # the normal limit stays
            if var:
                self.assertIn('$ProgramCoinRisk = "1000"', src, name)
                self.assertIn(f"set {var}=$ProgramCoinRisk&& ", src, name)  # inside the cmd line
            else:
                self.assertNotIn("PROGRAM_COIN_RISK", src)
        self.assertIn("risk gate $500 a coin on +-10% ($1,000 while a reward program is live), all coins",
                      cc.limits_text())

    def test_the_weekly_touch_variant_has_no_gate(self):
        self.assertIsNone(mm.TouchMarketMaker.risk_fleet)
        self.assertEqual(mm.MonthlyTouchMarketMaker.risk_fleet, "monthly")


class TestStatusReplaceRetry(unittest.TestCase):
    """Since the risk gate every crypto bot reads every status file, so a
    writer's os.replace can land on a reader (WinError 5): retried briefly."""

    def test_a_refused_replace_is_retried_then_raises(self):
        calls = []

        def flaky(tmp, path):
            calls.append(path)
            if len(calls) < 3:
                raise PermissionError(13, "Access is denied")

        with mock.patch.object(mm.os, "replace", flaky), mock.patch.object(mm.time, "sleep") as sl:
            mm.replace_retry("a.tmp", "a.json")
        self.assertEqual(len(calls), 3)
        self.assertEqual(sl.call_count, 2)
        with mock.patch.object(mm.os, "replace", side_effect=PermissionError(13, "denied")),                 mock.patch.object(mm.time, "sleep"):
            with self.assertRaises(PermissionError):
                mm.replace_retry("a.tmp", "a.json", tries=3)


def _prog(ticker, start, end, kind="liquidity"):
    """One GET /incentive_programs record."""
    return {"market_ticker": ticker, "incentive_type": kind,
            "start_date": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_date": end.strftime("%Y-%m-%dT%H:%M:%SZ")}


class TestRewardProgramSize(unittest.TestCase):
    """x2.5 ladder on a market while its liquidity program is live (Jack
    2026-12-01 "B1"): same prices, same caps, monthly class only."""
    CHEAP, MID = 116.0, 108.0
    BOOKS = {CHEAP: (30, 34), MID: (35, 45)}
    FAIRS = {CHEAP: 32, MID: 40}

    def setUp(self):
        self.tmp = _rtemp.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = datetime.now(timezone.utc)
        self.t_cheap, self.t_mid = _mk(self.CHEAP)["ticker"], _mk(self.MID)["ticker"]

    def _client(self, programs, positions=None):
        markets = [_mk(self.CHEAP), _mk(self.MID)]
        return RulesFakeClient(markets, positions or {}, {m["ticker"]: self.BOOKS[m["floor_strike"]]
                                                          for m in markets}, programs)

    def _run(self, cls=None, programs=(), client=None, bot=None, positions=None, gate="off"):
        client = client or self._client(list(programs) if not isinstance(programs, Exception)
                                        else programs, positions)
        if bot is None:
            bot = (cls or mm.MonthlyTouchMarketMaker)(SOL_MAX, client, live=True)
            bot.status_dir = self.tmp.name
            bot.risk_status_dirs = [self.tmp.name]
            bot.state.sigma_daily = 0.03
        bot.state.vol_fetched_at = time.time()
        bot.state.mtd_hourly_at = time.time()
        lines = []
        with mock.patch.object(bot.alerter, "alert"), \
             mock.patch.object(mm, "fetch_live_price", return_value=100.0), \
             mock.patch.object(mm, "fair_value_cents",
                               side_effect=lambda spot, strike, sigma, t, d: self.FAIRS[strike]), \
             mock.patch.object(bot, "window_end_utc", return_value=self.now + timedelta(days=10)), \
             mock.patch.object(crypto_risk, "coin_beta", return_value=1.0), \
             mock.patch.object(mm, "log", side_effect=lines.append), \
             mock.patch.dict(_ros.environ, {"CRYPTO_RISK_GATE": gate}):
            bot.run_cycle()
        sizes = {}
        for o in client.created:
            side = "bid" if o["side"] == "yes" else "ask"
            sizes.setdefault(o["ticker"], {}).setdefault(side, []).append(o["count"])
        return bot, client, sizes, lines

    def test_shipped_config(self):
        self.assertEqual(mm.MonthlyTouchMarketMaker.program_size_mult, 2.5)
        self.assertEqual(mm.TouchMarketMaker.program_size_mult, 1.0)
        self.assertEqual(mm.PROGRAM_REFRESH_SECS, 900)
        bot = mm.MonthlyTouchMarketMaker(SOL_MAX, FakeClient(), live=True)
        bot.state.program_windows = {"T1": [(0.0, 2e9)]}
        self.assertEqual(bot.level_size("T1", 1.0), 20)        # 8 x 2.5
        self.assertEqual(bot.level_size("T2", 1.0), 8)
        # all of it on the top rung (Jack 2026-12-02)
        self.assertTrue(mm.PROGRAM_TOP_RUNG)
        self.assertTrue(mm.MonthlyTouchMarketMaker.program_top_rung)
        self.assertFalse(mm.TouchMarketMaker.program_top_rung)
        self.assertEqual(bot.ladder_shape("T1", 1.0), (1, 60))  # 3 x 20 as one rung
        self.assertEqual(bot.ladder_shape("T2", 1.0), (3, 8))
        self.assertEqual(bot.ladder_shape("T1", 2e9 + 1), (3, 8))   # program over

    def test_weekly_keeps_its_size(self):
        import crypto_touch_mm_weekly as wk
        self.assertEqual(wk.WeeklyTouchMarketMaker.program_size_mult, 1.0)
        self.assertFalse(wk.WeeklyTouchMarketMaker.program_top_rung)

    def test_a_live_program_market_quotes_all_of_it_on_the_top_rung(self):
        # Jack 2026-12-02: "switch to all at the top rung e.g. 60 instead of
        # 20/20/20 on 3 rungs"
        live = [_prog(self.t_mid, self.now - timedelta(hours=1), self.now + timedelta(days=1))]
        _b, c_plain, plain, _ = self._run(programs=[])
        bot, client, sizes, lines = self._run(programs=live)
        self.assertEqual(sizes[self.t_mid], {"bid": [60], "ask": [60]})
        self.assertEqual(sizes[self.t_cheap], {"bid": [8, 8, 8], "ask": [8, 8, 8]})
        self.assertEqual(plain[self.t_mid], {"bid": [8, 8, 8], "ask": [8, 8, 8]})
        # at the plain ladder's TOP price on each side
        top = lambda c, side, key: [o[key] for o in c.created
                                    if o["ticker"] == self.t_mid and o["side"] == side]
        self.assertEqual(top(client, "yes", "yes_price"), [max(top(c_plain, "yes", "yes_price"))])
        self.assertEqual(top(client, "no", "no_price"), [max(top(c_plain, "no", "no_price"))])
        self.assertTrue(any("program x2.5: 60 on the top rung" in ln for ln in lines))
        self.assertEqual(client.program_reads[0]["event_ticker"], bot.state.event_ticker)

    def test_the_top_rung_switch_off_puts_back_the_x2_5_rungs_at_the_same_prices(self):
        live = [_prog(self.t_mid, self.now - timedelta(hours=1), self.now + timedelta(days=1))]
        _b, _c, plain, _ = self._run(programs=[])
        with mock.patch.object(mm.MonthlyTouchMarketMaker, "program_top_rung", False):
            bot, client, sizes, lines = self._run(programs=live)
        self.assertEqual(sizes[self.t_mid], {"bid": [20, 20, 20], "ask": [20, 20, 20]})
        self.assertEqual(sizes[self.t_cheap], {"bid": [8, 8, 8], "ask": [8, 8, 8]})
        self.assertEqual(plain[self.t_mid], {"bid": [8, 8, 8], "ask": [8, 8, 8]})
        prices = lambda c, t: sorted((o["side"], o.get("yes_price"), o.get("no_price"))
                                     for o in c.created if o["ticker"] == t)
        _b2, c_plain, _, _ = self._run(programs=[])
        self.assertEqual(prices(client, self.t_mid), prices(c_plain, self.t_mid))
        self.assertTrue(any("program x2.5: 20/level" in ln for ln in lines))
        self.assertEqual(client.program_reads[0]["event_ticker"], bot.state.event_ticker)
        self.assertEqual(client.program_reads[0]["status"], "all")

    def test_the_top_rung_is_shaved_to_the_room_like_the_ladder(self):
        pos = {self.t_mid: 700.0}                   # 50 of buy room left under 750
        _b, _c, prog, _ = self._run(programs=self._live(self.t_mid), positions=pos)
        self.assertEqual(prog[self.t_mid]["bid"], [50])
        self.assertEqual(prog[self.t_mid]["ask"], [60])

    def test_upcoming_ended_volume_and_withdrawn_programs_keep_the_normal_size(self):
        n = self.now
        programs = [_prog(self.t_mid, n + timedelta(hours=1), n + timedelta(days=2)),
                    _prog(self.t_cheap, n - timedelta(days=2), n - timedelta(hours=1)),
                    _prog(self.t_mid, n - timedelta(hours=1), n + timedelta(days=1), kind="volume"),
                    _prog(self.t_cheap, n - timedelta(hours=1), n - timedelta(hours=2))]
        _b, _c, sizes, _ = self._run(programs=programs)
        for t in (self.t_mid, self.t_cheap):
            self.assertEqual(sizes[t], {"bid": [8, 8, 8], "ask": [8, 8, 8]})

    def test_the_base_class_reads_no_programs(self):
        live = [_prog(self.t_mid, self.now - timedelta(hours=1), self.now + timedelta(days=1))]
        _b, client, sizes, _ = self._run(cls=mm.TouchMarketMaker, programs=live)
        self.assertEqual(client.program_reads, [])
        self.assertEqual(sizes[self.t_mid]["bid"], [8, 8, 8])

    def test_a_failed_read_quotes_the_normal_size_and_backs_off(self):
        bot, client, sizes, lines = self._run(programs=HttpError("unavailable", 503))
        self.assertEqual(sizes[self.t_mid], {"bid": [8, 8, 8], "ask": [8, 8, 8]})
        self.assertTrue(any("reward programs read failed" in ln for ln in lines))
        self.assertAlmostEqual(bot.state.programs_next_read,
                               time.time() + mm.PROGRAM_RETRY_SECS, delta=5)
        self._run(bot=bot, client=client)
        self.assertEqual(len(client.program_reads), 1)          # no re-read before the retry

    def test_a_failed_reread_keeps_a_live_window(self):
        live = [_prog(self.t_mid, self.now - timedelta(hours=1), self.now + timedelta(days=1))]
        bot, client, _s, _ = self._run(programs=live)
        client.programs = HttpError("unavailable", 503)
        bot.state.programs_next_read = 0.0
        self._run(bot=bot, client=client)
        self.assertEqual(len(client.program_reads), 2)
        self.assertEqual(bot.level_size(self.t_mid, time.time()), 20)

    def test_reads_every_refresh_and_on_a_new_event(self):
        bot, client, _s, _ = self._run(programs=[])
        t0 = time.time()
        bot.refresh_programs(t0 + 10)
        self.assertEqual(len(client.program_reads), 1)
        bot.refresh_programs(t0 + mm.PROGRAM_REFRESH_SECS + 5)
        self.assertEqual(len(client.program_reads), 2)
        bot.state.event_ticker = "KXSOLMAXMON-SOL-27JAN31"     # rollover
        bot.refresh_programs(t0 + mm.PROGRAM_REFRESH_SECS + 6)
        self.assertEqual(client.program_reads[-1]["event_ticker"], "KXSOLMAXMON-SOL-27JAN31")

    def test_level_and_side_caps_follow_the_program(self):
        bot = mm.MonthlyTouchMarketMaker(SOL_MAX, FakeClient(), live=True)
        bot.alerter.enabled = False
        bot.state.program_windows = {"T1": [(0.0, 2e9)]}
        self.assertEqual(bot.place_with_side_cap([mm.Quote("T1", "bid", 45, 20)], [], set(), 1.0), 1)
        self.assertEqual(bot.place_with_side_cap([mm.Quote("T2", "bid", 45, 20)], [], set(), 1.0), 0)
        ladder = [mm.Quote("T1", "ask", 50 + 2 * i, 20) for i in range(4)]
        self.assertEqual(bot.place_with_side_cap(ladder, [], set(), 1.0), 3)   # side cap 3 x 20
        # the program over: a 20-lot no longer fits a level
        self.assertEqual(bot.place_with_side_cap([mm.Quote("T1", "bid", 41, 20)], [], set(),
                                                 2e9 + 1), 0)

    def test_the_top_rung_fits_one_level_and_the_side_cap_stays(self):
        bot = mm.MonthlyTouchMarketMaker(SOL_MAX, FakeClient(), live=True)
        bot.alerter.enabled = False
        bot.state.program_windows = {"T1": [(0.0, 2e9)]}
        self.assertEqual(bot.place_with_side_cap([mm.Quote("T1", "bid", 45, 60)], [], set(), 1.0), 1)
        resting = [{"order_id": "o1", "ticker": "T1", "book_side": "bid",
                    "yes_price": 45, "remaining_count": 60.0, "status": "resting"}]
        # the side is full at 60: nothing more at any price
        self.assertEqual(bot.place_with_side_cap([mm.Quote("T1", "bid", 43, 1)], resting,
                                                 set(), 1.0), 0)
        self.assertEqual(bot.place_with_side_cap([mm.Quote("T1", "bid", 45, 61)], [], set(), 1.0), 0)
        self.assertEqual(bot.place_with_side_cap([mm.Quote("T2", "bid", 45, 60)], [], set(), 1.0), 0)
        with mock.patch.object(mm.MonthlyTouchMarketMaker, "program_top_rung", False):
            self.assertEqual(bot.place_with_side_cap([mm.Quote("T1", "bid", 47, 60)], [], set(),
                                                     1.0), 0)     # rungs: 20 a level

    # ---- the caps follow the ladder (Jack 2026-12-01: "raise these
    # commensurately by 2.5x") -------------------------------------------------

    def _live(self, *tickers):
        return [_prog(t, self.now - timedelta(hours=1), self.now + timedelta(days=1))
                for t in tickers]

    def _ended(self, *tickers):
        return [_prog(t, self.now - timedelta(days=2), self.now - timedelta(hours=1))
                for t in tickers]

    def test_cap_multipliers(self):
        bot = mm.MonthlyTouchMarketMaker(SOL_MAX, FakeClient(), live=True)
        bot.state.program_windows = {"T1": [(0.0, 2e9)]}
        self.assertEqual((bot.market_cap_mult("T1", 1.0), bot.market_cap_mult("T2", 1.0)), (2.5, 1.0))
        self.assertEqual(bot.event_cap_mult(1.0), 2.5)          # any market of the event live
        self.assertEqual(bot.event_cap_mult(2e9 + 1), 1.0)      # program over
        base = mm.TouchMarketMaker(SOL_MAX, FakeClient(), live=True)
        base.state.program_windows = {"T1": [(0.0, 2e9)]}
        self.assertEqual((base.market_cap_mult("T1", 1.0), base.event_cap_mult(1.0)), (1.0, 1.0))

    def test_per_market_cap_x2_5_while_the_program_is_live(self):
        pos = {self.t_mid: 290.0}                  # 10 under the 1x cap of 300
        _b, _c, plain, _ = self._run(programs=self._ended(self.t_mid), positions=pos)
        _b, _c, prog, _ = self._run(programs=self._live(self.t_mid), positions=pos)
        self.assertEqual(sum(plain[self.t_mid].get("bid", [])), 10)
        self.assertEqual(prog[self.t_mid]["bid"], [60])           # 750 - 290 leaves room

    def test_event_cap_x2_5_while_the_program_is_live(self):
        class NoRules(mm.MonthlyTouchMarketMaker):     # isolate the event cap
            max_position = 1e9
            max_event_risk_dollars = float("inf")
            reduce_only_at = float("inf")
            skew_max_cents = 0
        pos = {self.t_cheap: 1490.0}               # 10 under the 1x event cap of 1500
        _b, _c, plain, _ = self._run(cls=NoRules, programs=[], positions=pos)
        _b, _c, prog, lines = self._run(cls=NoRules, positions=pos,
                                        programs=self._live(self.t_cheap, self.t_mid))
        self.assertEqual(sum(sum(v.get("bid", [])) for v in plain.values()), 10)
        self.assertEqual(sum(sum(v.get("bid", [])) for v in prog.values()), 120)
        self.assertTrue(any("program caps x2.5: event 3750" in ln for ln in lines))

    def test_dollar_risk_cap_x2_5_while_the_program_is_live(self):
        # -680 at fair 32 is $462 short risk: over the $450 cap, under $1,125;
        # net -680 is short of reduce-only (900)
        pos = {self.t_cheap: -680.0}
        _b, _c, plain, _ = self._run(programs=[], positions=pos)
        self.assertFalse(any(v.get("ask") for v in plain.values()))   # 1x: no asks anywhere
        _b, _c, prog, _ = self._run(programs=self._live(self.t_cheap, self.t_mid), positions=pos)
        self.assertEqual(prog[self.t_mid]["ask"], [60])
        self.assertTrue(prog[self.t_cheap].get("ask"))            # 750 - 680 = 70 of room

    def test_the_gate_limits_x2_5_for_this_bot_only_while_the_program_is_live(self):
        seen = []
        real = crypto_risk.Gate

        def spy(*a, **kw):
            seen.append(kw.get("limit_mult", 1.0))
            return real(*a, **kw)
        with mock.patch.object(crypto_risk, "Gate", side_effect=spy):
            self._run(programs=self._live(self.t_mid), gate="on")
            self._run(programs=self._ended(self.t_mid), gate="on")
        self.assertEqual(seen, [2.5, 1.0])

    def test_reduce_only_x2_5_while_the_program_is_live(self):
        # Jack 2026-12-01 "Yes, scale them": reduce-only 900 -> 2,250 net
        pos = {self.t_cheap: 950.0}                 # past 900, short of 2,250
        _b, _c, plain, _ = self._run(programs=[], positions=pos)
        self.assertFalse(any(v.get("bid") for v in plain.values()))      # 1x: no bids anywhere
        _b, _c, prog, lines = self._run(programs=self._live(self.t_cheap, self.t_mid), positions=pos)
        self.assertEqual(prog[self.t_mid]["bid"], [60])
        self.assertTrue(any("skew full at 1125, reduce-only at 2250" in ln for ln in lines))

    def test_skew_saturates_at_x2_5_while_the_program_is_live(self):
        # net +450: full 4c skew at 1x (bid fair 40 -> 36, top bid 31); 40% of
        # it under 1,125 (bid fair 38, top bid 33)
        pos = {self.t_cheap: 450.0}
        _b, c_plain, _p, _ = self._run(programs=[], positions=pos)
        _b, c_prog, _q, _ = self._run(programs=self._live(self.t_cheap, self.t_mid), positions=pos)
        top = lambda c: max(o["yes_price"] for o in c.created
                            if o["ticker"] == self.t_mid and o["side"] == "yes")
        self.assertEqual((top(c_plain), top(c_prog)), (31, 33))

    def test_over_the_1x_caps_after_the_program_quotes_reduce_only(self):
        pos = {self.t_mid: 500.0}                   # fine at 750, over 300 once it ends
        _b, _c, live, _ = self._run(programs=self._live(self.t_mid), positions=pos)
        self.assertTrue(live[self.t_mid].get("bid"))
        _b, _c, ended, _ = self._run(programs=self._ended(self.t_mid), positions=pos)
        self.assertFalse(ended[self.t_mid].get("bid"))           # no adding
        self.assertTrue(ended[self.t_mid].get("ask"))            # selling it down still quotes

    def test_status_reports_the_programs(self):
        live = [_prog(self.t_mid, self.now - timedelta(hours=1), self.now + timedelta(days=1))]
        bot, _c, _s, _ = self._run(programs=live)
        bot.write_status(self.now)
        with open(_ros.path.join(self.tmp.name, "status_SOL-MAX.json"), encoding="utf-8") as f:
            st = _rjson.load(f)
        self.assertEqual((st["program_size_mult"], st["program_markets_live"],
                          st["program_markets_listed"]), (2.5, 1, 1))
        self.assertIsNotNone(st["programs_read_at"])
        self.assertEqual(st["program_caps_mult"], 2.5)
        self.assertIs(st["program_top_rung"], True)
        base, _c, _s, _ = self._run(cls=mm.TouchMarketMaker, programs=live)
        base.write_status(self.now)
        with open(_ros.path.join(self.tmp.name, "status_SOL-MAX.json"), encoding="utf-8") as f:
            self.assertNotIn("program_size_mult", _rjson.load(f))


class TestFairShareContracts(unittest.TestCase):
    """The $-at-risk room shared over the strikes (Jack 2027-01-01 "200 on crypto")."""

    def test_nothing_is_cut_while_the_room_covers_everyone(self):
        inf = float("inf")
        self.assertEqual(mm.fair_share_contracts(450, 0.5, 200, [(0.5, 200), (0.3, 200)]), inf)
        self.assertEqual(mm.fair_share_contracts(inf, 0.5, 200, [(0.5, 200)]), inf)
        self.assertEqual(mm.fair_share_contracts(10, 0.0, 200), inf)      # no risk in it

    def test_an_equal_share_in_dollars_and_small_wants_leave_theirs(self):
        # $180 over three: the 5c strike needs $10, the other two split $170
        later = [(0.5, 200), (0.05, 200)]
        self.assertEqual(mm.fair_share_contracts(180, 0.5, 200, later), 170)
        self.assertEqual(mm.fair_share_contracts(180, 0.05, 200, [(0.5, 200)] * 2), float("inf"))
        self.assertEqual(mm.fair_share_contracts(180, 0.25, 200, [(0.5, 200)] * 3), 180)   # $45
        self.assertEqual(mm.fair_share_contracts(4, 0.5, 200), 8)         # under the step: as it is
        self.assertEqual(mm.fair_share_contracts(-5, 0.5, 200), 0)

    def test_the_sum_never_passes_the_room_and_no_strike_is_starved(self):
        import random
        rng = random.Random(7)
        for _ in range(300):
            units = [rng.randint(5, 95) / 100 for _ in range(rng.randint(1, 13))]
            budget, used, got = rng.choice([60, 180, 450]), 0.0, []
            for i, u in enumerate(units):
                n = min(200, mm.fair_share_contracts(budget - used, u, 200,
                                                     [(v, 200) for v in units[i + 1:]]))
                used += n * u
                got.append(n)
            self.assertLessEqual(used, budget + 1e-6)
            self.assertGreaterEqual(min(got), 1, (budget, units))


class TestFixedProgramSize(TestRewardProgramSize):
    """One 200-lot a side while a market's program is live (Jack 2027-01-01 "200 on
    crypto"), every loss limit where it was."""

    class Side(mm.MonthlyTouchMarketMaker):
        program_size_mult = 1.0          # as run_crypto_touch_mm.ps1 sets them
        program_side = 200

    # the parent's own checks are of the x2.5 ladder: not run twice
    for _n in [n for n in dir(TestRewardProgramSize) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def _both(self, **kw):
        return self._run(cls=self.Side, programs=self._live(self.t_cheap, self.t_mid), **kw)

    def test_off_by_default_and_on_in_both_launchers(self):
        import crypto_annual_mm as ann
        import crypto_touch_mm_weekly as wk
        import crypto_updown_mm as ud
        for cls in (mm.TouchMarketMaker, mm.MonthlyTouchMarketMaker, wk.WeeklyTouchMarketMaker,
                    ud.UpDownMarketMaker, ann.AnnualMarketMaker):
            self.assertEqual(cls.program_side, 0, cls.__name__)
        here = _ros.path.dirname(_ros.path.abspath(mm.__file__))
        for name, var in (("run_crypto_touch_mm.ps1", "CMM_PROGRAM_SIDE_CONTRACTS"),
                          ("run_crypto_annual_mm.ps1", "CAY_PROGRAM_SIDE_CONTRACTS")):
            with open(_ros.path.join(here, name), encoding="utf-8-sig") as f:
                src = f.read()
            self.assertIn('$ProgramSide = "200"', src, name)
            self.assertIn(f"set {var}=$ProgramSide&& ", src, name)      # inside the cmd line
            self.assertIn("${ProgramEnv}set C", src, name)
        # the weekly class pins its own zero, whatever the monthly's env says
        self.assertIn("program_side", vars(wk.WeeklyTouchMarketMaker))

    def test_200_a_side_at_the_ladders_top_price(self):
        _b, c_plain, _p, _ = self._run(cls=self.Side, programs=[])
        bot, client, sizes, lines = self._run(cls=self.Side, programs=self._live(self.t_mid))
        self.assertEqual(sizes[self.t_mid], {"bid": [200], "ask": [200]})
        self.assertEqual(sizes[self.t_cheap], {"bid": [8, 8, 8], "ask": [8, 8, 8]})
        px = lambda c, side: [o[f"{side}_price"] for o in c.created
                              if o["ticker"] == self.t_mid and o["side"] == side]
        self.assertEqual(px(client, "yes"), [max(px(c_plain, "yes"))])
        self.assertEqual(px(client, "no"), [max(px(c_plain, "no"))])     # the lowest ask
        self.assertTrue(any("program size 200" in ln for ln in lines))

    def test_no_program_no_change(self):
        _b, _c, a, _ = self._run(programs=[], cls=self.Side)
        _b, _c, b, _ = self._run(programs=self._ended(self.t_mid), cls=self.Side)
        want = {t: {"bid": [8, 8, 8], "ask": [8, 8, 8]} for t in (self.t_mid, self.t_cheap)}
        self.assertEqual((a, b), (want, want))

    def test_the_dollar_cap_holds_and_both_strikes_keep_quoting(self):
        class Tight(self.Side):
            max_event_risk_dollars = 60.0
        _b, _c, sizes, _ = self._run(cls=Tight, programs=self._live(self.t_cheap, self.t_mid))
        bid = {t: sum(sizes[t]["bid"]) for t in sizes}
        ask = {t: sum(sizes[t]["ask"]) for t in sizes}
        fair = {self.t_cheap: .32, self.t_mid: .40}
        self.assertLessEqual(sum(bid[t] * fair[t] for t in fair), 60)
        self.assertLessEqual(sum(ask[t] * (1 - fair[t]) for t in fair), 60)
        # $30 each, down to the 10; what the rounding leaves goes to the next strike
        self.assertEqual(bid, {self.t_mid: 70, self.t_cheap: 100})
        self.assertEqual(ask, {self.t_mid: 50, self.t_cheap: 40})

    def test_no_loss_limit_moves(self):
        seen = []
        real = crypto_risk.Gate

        def spy(*a, **kw):
            seen.append(kw.get("limit_mult", 1.0))
            return real(*a, **kw)
        with mock.patch.object(crypto_risk, "Gate", side_effect=spy):
            bot, _c, _s, _l = self._both(gate="on")
        self.assertEqual(seen, [1.0])
        self.assertEqual(bot.event_cap_mult(time.time()), 1.0)
        # past the $450 a direction, and past reduce-only: nothing more on that side
        _b, _c, s, _ = self._both(positions={self.t_cheap: -680.0})
        self.assertFalse(any(v.get("ask") for v in s.values()))
        _b, _c, s, _ = self._both(positions={self.t_cheap: 950.0})
        self.assertFalse(any(v.get("bid") for v in s.values()))

    def test_the_market_cap_still_trims_it(self):
        _b, _c, s, _ = self._both(positions={self.t_mid: 220.0})
        self.assertEqual(s[self.t_mid]["bid"], [80])           # 300 - 220
        self.assertEqual(s[self.t_mid]["ask"], [200])

    def test_the_event_cap_carries_200_on_every_program_market(self):
        class Small(self.Side):
            max_event = 120.0
        _b, _c, s, _ = self._run(cls=Small, programs=self._live(self.t_cheap, self.t_mid))
        self.assertEqual([s[t][k] for t in (self.t_cheap, self.t_mid) for k in ("bid", "ask")],
                         [[200]] * 4)
        _b, _c, s, _ = self._run(cls=Small, programs=[])       # no program: 120 as it was
        self.assertLessEqual(sum(sum(v["bid"]) for v in s.values()), 120)

    def test_placement_backstops(self):
        bot = self.Side(SOL_MAX, FakeClient(), live=True)
        bot.alerter.enabled = False
        bot.state.program_windows = {"T1": [(0.0, 2e9)]}
        put = lambda t, n, now=1.0: bot.place_with_side_cap([mm.Quote(t, "bid", 45, n)], [], set(), now)
        self.assertEqual([put("T1", 200), put("T1", 201), put("T2", 200), put("T2", 8),
                          put("T1", 200, 2e9 + 1)], [1, 0, 0, 1, 0])

    # ---- the reward-time $ limit (Jack 2027-01-01: "raise monthly and yearly to 1.5k
    # each. there should be different limits when there are incentive rewards vs normal")

    class Two(Side):
        max_event_risk_dollars = 60.0       # normal
        program_event_risk = 1500.0         # while a program is live

    def test_the_reward_time_limit_holds_only_while_a_program_is_live(self):
        full = {t: {"bid": [200], "ask": [200]} for t in (self.t_cheap, self.t_mid)}
        _b, _c, on, lines = self._run(cls=self.Two, programs=self._live(self.t_cheap, self.t_mid))
        self.assertEqual(on, full)
        self.assertTrue(any("reward-time risk limit $1500, normal $60" in ln for ln in lines))
        for programs in ([], self._ended(self.t_cheap, self.t_mid)):
            _b, _c, off, lines = self._run(cls=self.Two, programs=programs)
            _b, _c, plain, _ = self._run(cls=type("P", (self.Side,), {"max_event_risk_dollars": 60.0}),
                                         programs=programs)
            self.assertEqual(off, plain)
            self.assertFalse(any("reward-time" in ln for ln in lines))

    def test_the_reward_time_limit_is_a_limit(self):
        class Two(self.Two):
            program_event_risk = 100.0
        _b, _c, s, _ = self._run(cls=Two, programs=self._live(self.t_cheap, self.t_mid))
        fair = {self.t_cheap: .32, self.t_mid: .40}
        spent = sum(sum(s[t]["ask"]) * (1 - fair[t]) for t in fair)
        self.assertTrue(60 < spent <= 100, spent)

    def test_past_the_normal_limit_when_the_program_ends_it_only_stops_adding(self):
        held = {self.t_mid: -290.0}         # 290 x $0.60 = $174 at risk short
        _b, _c, on, _ = self._run(cls=self.Two, positions=held, programs=self._live(self.t_mid))
        self.assertTrue(on[self.t_cheap].get("ask"))
        _b, _c, off, _ = self._run(cls=self.Two, positions=held, programs=self._ended(self.t_mid))
        self.assertFalse(any(v.get("ask") for v in off.values()))
        self.assertEqual(off[self.t_mid]["bid"], [8, 8, 8])     # the buy-back quotes as ever

    def test_reward_time_moves_no_other_limit(self):
        seen = []
        real = crypto_risk.Gate

        def spy(*a, **kw):
            seen.append(kw.get("limit_mult", 1.0))
            return real(*a, **kw)
        live = self._live(self.t_cheap, self.t_mid)
        with mock.patch.object(crypto_risk, "Gate", side_effect=spy):
            self._run(cls=self.Two, programs=live, gate="on")
        self.assertEqual(seen, [1.0])
        _b, _c, s, _ = self._run(cls=self.Two, programs=live, positions={self.t_cheap: 950.0})
        self.assertFalse(any(v.get("bid") for v in s.values()))         # reduce-only, 900

    def test_an_unread_program_list_means_the_normal_limit(self):
        b = self.Two(SOL_MAX, FakeClient(), live=False)
        self.assertEqual(b.event_risk_limit(60.0, [self.t_mid], self.now.timestamp()), 60.0)

    def test_the_caps_email_reads_the_reward_time_limit_off_the_bots_line(self):
        import crypto_caps as cc
        _b, _c, _s, lines = self._run(cls=self.Two, programs=self._live(self.t_mid))
        head = next(ln for ln in lines if "risk short/long" in ln)
        m = cc.MONTHLY_HEAD.match("2027-01-02 08:00:00Z " + head)
        self.assertIsNotNone(m, head)
        self.assertEqual(float(cc.REWARD_RISK.search(head).group(1)), 1500.0)

    def test_the_reward_time_limit_is_off_by_default_and_1500_in_both_launchers(self):
        import crypto_annual_mm as ann
        import crypto_caps as cc
        import crypto_touch_mm_weekly as wk
        import crypto_updown_mm as ud
        for cls in (mm.TouchMarketMaker, mm.MonthlyTouchMarketMaker, wk.WeeklyTouchMarketMaker,
                    ud.UpDownMarketMaker, ann.AnnualMarketMaker):
            self.assertEqual(cls.program_event_risk, 0, cls.__name__)
        self.assertIn("program_event_risk", vars(wk.WeeklyTouchMarketMaker))
        here = _ros.path.dirname(_ros.path.abspath(mm.__file__))
        for name, var in (("run_crypto_touch_mm.ps1", "CMM_PROGRAM_EVENT_RISK"),
                          ("run_crypto_annual_mm.ps1", "CAY_PROGRAM_EVENT_RISK")):
            with open(_ros.path.join(here, name), encoding="utf-8-sig") as f:
                src = f.read()
            self.assertIn('$ProgramRisk = "1500"', src, name)
            self.assertIn(f"set {var}=$ProgramRisk&& ", src, name)      # inside the cmd line
        self.assertEqual([cc.reward_risk(f) for f in ("monthly", "annual", "weekly")],
                         [1500.0, 1500.0, 0.0])
        self.assertIn("($1,500 while a reward program is live)", cc.limits_text())

    def test_status_says_so(self):
        bot, _c, _s, _ = self._both()
        bot.write_status(self.now)
        with open(_ros.path.join(self.tmp.name, "status_SOL-MAX.json"), encoding="utf-8") as f:
            st = _rjson.load(f)
        self.assertEqual((st["program_side_contracts"], st["program_markets_live"],
                          st["program_caps_mult"]), (200, 2, 1.0))


# ---- rule 5: the momentum stand-down (Jack 2026-12-05 "build a momentum stand down") --

import json as _mjson                              # noqa: E402
import os as _mos                                  # noqa: E402
import tempfile as _mtemp                          # noqa: E402
import time as _mtime                              # noqa: E402
from datetime import timedelta as _mtd             # noqa: E402


def _daily(closes, today_ts, hl=None):
    """Daily candles (ts, close, high, low), oldest first, the last one today's
    (00:00Z stamp); high/low = hl when given (keeps the MTD extreme at spot)."""
    n = len(closes)
    return [(today_ts - (n - 1 - i) * 86400, c, hl if hl is not None else c,
             hl if hl is not None else c) for i, c in enumerate(closes)]


class TestMomentumZ(unittest.TestCase):
    NOW = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc).timestamp()
    DAY = datetime(2026, 12, 5, tzinfo=timezone.utc).timestamp()

    def test_reference_is_the_latest_close_ten_days_back(self):
        c = _daily([100.0] * 16, self.DAY)                    # the 11/20 .. 12/05 candles
        i = next(k for k, x in enumerate(c) if x[0] == self.DAY - 11 * 86400)
        c[i] = (c[i][0], 80.0, 80.0, 80.0)                    # 11/24's, closed 11/25 00:00Z
        c[i + 1] = (c[i + 1][0], 999.0, 999.0, 999.0)         # closed 11/26 00:00Z: too recent
        z = mm.momentum_z(100.0, c, 0.03, self.NOW, 10)
        self.assertAlmostEqual(z, math.log(100 / 80) / (0.03 * math.sqrt(10.5)), places=12)

    def test_without_a_close_that_old_there_is_no_z(self):
        c = _daily([100.0] * 10, self.DAY)                    # 11/26 .. 12/05 only
        self.assertIsNone(mm.momentum_z(100.0, c, 0.03, self.NOW, 10))

    def test_missing_inputs_give_none(self):
        c = _daily([100.0] * 16, self.DAY)
        for args in ((100.0, c, 0.0, 10), (100.0, c, None, 10), (None, c, 0.03, 10),
                     (0.0, c, 0.03, 10), (100.0, [], 0.03, 10), (100.0, c, 0.03, 0)):
            spot, cs, sig, days = args
            self.assertIsNone(mm.momentum_z(spot, cs, sig, self.NOW, days), args)

    def test_candle_order_does_not_matter(self):
        c = _daily([100.0 + k for k in range(16)], self.DAY)
        self.assertEqual(mm.momentum_z(120.0, c, 0.03, self.NOW, 10),
                         mm.momentum_z(120.0, list(reversed(c)), 0.03, self.NOW, 10))


class TestMomentumStandDown(unittest.TestCase):
    def test_min_on_at_the_line_off_inside_the_exit(self):
        f = mm.momentum_standdown
        self.assertFalse(f(-0.99, "min", False, 1.0, 0.75))
        self.assertTrue(f(-1.0, "min", False, 1.0, 0.75))
        self.assertTrue(f(-0.8, "min", True, 1.0, 0.75))      # hysteresis: stays on
        self.assertTrue(f(-0.75, "min", True, 1.0, 0.75))
        self.assertFalse(f(-0.74, "min", True, 1.0, 0.75))
        self.assertFalse(f(+3.0, "min", False, 1.0, 0.75))     # a rally is away from MIN strikes

    def test_max_mirrors_min(self):
        f = mm.momentum_standdown
        self.assertTrue(f(+1.2, "max", False, 1.0, 0.75))
        self.assertFalse(f(-3.0, "max", False, 1.0, 0.75))
        self.assertFalse(f(+0.5, "max", True, 1.0, 0.75))

    def test_no_z_keeps_the_state(self):
        self.assertTrue(mm.momentum_standdown(None, "min", True, 1.0, 0.75))
        self.assertFalse(mm.momentum_standdown(None, "max", False, 1.0, 0.75))

    def test_shipped_config_monthly_on_base_off(self):
        m, b = mm.MonthlyTouchMarketMaker, mm.TouchMarketMaker
        self.assertTrue(mm.MOMENTUM_STANDDOWN)
        self.assertEqual((m.momentum_days, m.momentum_z_on, m.momentum_z_off), (10, 1.0, 0.75))
        self.assertEqual(b.momentum_days, 0)     # updown / annual / bare bots never stand down


def _mk_min(strike):
    return {"ticker": f"KXSOLMINMON-SOL-26SEP30-{int(strike)}", "status": "active",
            "strike_type": "less", "cap_strike": strike}


def _mom_cycle(cls, ref_close, direction="max", spot=100.0, was_on=False):
    """One live cycle of two strikes (MAX 116/108 or MIN 84/92, books and fairs as in
    TestMonthlyRulesCycle) with the daily close 10 days back at ref_close and the
    live price at spot. Returns (bot, {ticker: {'bid','ask'}}, alert mock)."""
    if direction == "max":
        cfg, markets, key = SOL_MAX, [_mk(116.0), _mk(108.0)], "floor_strike"
        books, fairs = {116.0: (30, 34), 108.0: (35, 45)}, {116.0: 32, 108.0: 40}
    else:
        cfg, markets, key = SOL_MIN, [_mk_min(84.0), _mk_min(92.0)], "cap_strike"
        books, fairs = {84.0: (30, 34), 92.0: (35, 45)}, {84.0: 32, 92.0: 40}
    client = RulesFakeClient(markets, {}, {m["ticker"]: books[m[key]] for m in markets})
    bot = cls(cfg, client, live=True)
    now = _mtime.time()
    day = int(now // 86400) * 86400
    # the 11 oldest candles close at ref_close: the reference (closed 10..11 days back)
    # is among them; the 5 newest at spot. high/low = spot keeps the MTD extreme at spot.
    bot.state.daily_candles = _daily([ref_close] * 11 + [spot] * 5, day, hl=spot)
    bot.state.sigma_daily = bot.state.sigma_raw = 0.03
    bot.state.vol_fetched_at = now          # skip the vol fetch
    bot.state.mtd_hourly_at = now           # skip the hourly fetch
    bot.state.momentum_on = was_on
    with mock.patch.object(bot.alerter, "alert") as alert, \
         mock.patch.object(mm, "fetch_live_price", return_value=spot), \
         mock.patch.object(mm, "fair_value_cents",
                           side_effect=lambda s, k, sg, t, d: fairs[k]), \
         mock.patch.object(bot, "window_end_utc",
                           return_value=datetime.now(timezone.utc) + _mtd(days=10)):
        bot.run_cycle()
    sides = {}
    for o in client.created:
        sides.setdefault(o["ticker"], set()).add("bid" if o["side"] == "yes" else "ask")
    return bot, sides, alert


def _ref_for(z, spot=100.0, sigma=0.03):
    """The reference close that puts this cycle's move at z (elapsed 10 days +
    the time since 00:00Z today; the bot's own clock runs a few ms later)."""
    now = _mtime.time()
    elapsed = (now - (int(now // 86400) * 86400 - 10 * 86400)) / 86400.0
    return spot / math.exp(z * sigma * math.sqrt(elapsed))


class TestMomentumStandDownCycle(unittest.TestCase):
    def test_rally_stands_the_max_bot_down_asks_only(self):
        bot, sides, alert = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=80.0)
        self.assertTrue(bot.state.momentum_on)
        self.assertGreater(bot.state.momentum_z, 2.0)
        self.assertEqual(len(sides), 2)
        for t, s in sides.items():
            self.assertEqual(s, {"bid"}, t)              # no asks anywhere, bids still quote
        cats = [c.args[0] for c in alert.call_args_list]
        self.assertEqual(cats.count("momentum"), 1)
        kw = [c for c in alert.call_args_list if c.args[0] == "momentum"][0].kwargs
        self.assertIs(kw.get("urgent"), False)             # logged + counted, not emailed

    def test_flat_or_falling_market_keeps_the_max_bot_selling(self):
        for ref in (100.0, 125.0):
            bot, sides, alert = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=ref)
            self.assertFalse(bot.state.momentum_on, ref)
            for t, s in sides.items():
                self.assertEqual(s, {"bid", "ask"}, (ref, t))
            self.assertNotIn("momentum", [c.args[0] for c in alert.call_args_list])

    def test_crash_stands_the_min_bot_down(self):
        bot, sides, _a = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=125.0, direction="min")
        self.assertTrue(bot.state.momentum_on)
        self.assertLess(bot.state.momentum_z, -2.0)
        self.assertEqual(len(sides), 2)
        for t, s in sides.items():
            self.assertEqual(s, {"bid"}, t)
        bot, sides, _a = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=80.0, direction="min")
        self.assertFalse(bot.state.momentum_on)          # a rally: MIN bots keep selling
        for t, s in sides.items():
            self.assertEqual(s, {"bid", "ask"}, t)

    def test_hysteresis_holds_between_the_lines(self):
        ref = _ref_for(0.85)                              # between off 0.75 and on 1.0
        bot, sides, alert = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=ref, was_on=True)
        self.assertAlmostEqual(bot.state.momentum_z, 0.85, places=3)
        self.assertTrue(bot.state.momentum_on)
        self.assertTrue(all(s == {"bid"} for s in sides.values()), sides)
        self.assertNotIn("momentum", [c.args[0] for c in alert.call_args_list])
        bot, sides, _a = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=ref, was_on=False)
        self.assertFalse(bot.state.momentum_on)
        self.assertTrue(all("ask" in s for s in sides.values()), sides)
        bot, sides, alert = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=_ref_for(0.6),
                                       was_on=True)
        self.assertFalse(bot.state.momentum_on)           # eased inside 0.75: asks back
        self.assertTrue(all("ask" in s for s in sides.values()), sides)
        self.assertEqual([c.args[0] for c in alert.call_args_list].count("momentum"), 1)

    def test_base_class_never_stands_down(self):
        bot, sides, _a = _mom_cycle(mm.TouchMarketMaker, ref_close=80.0)
        self.assertFalse(bot.state.momentum_on)
        self.assertIsNone(bot.state.momentum_z)
        for t, s in sides.items():
            self.assertEqual(s, {"bid", "ask"}, t)

    def test_kill_switch_is_zero_days(self):
        with mock.patch.object(mm.MonthlyTouchMarketMaker, "momentum_days", 0):
            bot, sides, _a = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=80.0)
        self.assertFalse(bot.state.momentum_on)
        for t, s in sides.items():
            self.assertEqual(s, {"bid", "ask"}, t)

    def test_status_reports_it_for_the_monthly_bot_only(self):
        bot, _s, _a = _mom_cycle(mm.MonthlyTouchMarketMaker, ref_close=80.0)
        base, _s, _a = _mom_cycle(mm.TouchMarketMaker, ref_close=80.0)
        with _mtemp.TemporaryDirectory() as d:
            for b in (bot, base):
                with mock.patch.object(b, "status_dir", d):
                    b.write_status(datetime.now(timezone.utc))
                with open(_mos.path.join(d, "status_SOL-MAX.json"), encoding="utf-8") as f:
                    st = _mjson.load(f)
                if b is bot:
                    self.assertEqual((st["momentum_days"], st["momentum_standdown"]), (10, True))
                    self.assertGreater(st["momentum_z"], 2.0)
                else:
                    self.assertNotIn("momentum_standdown", st)


if __name__ == "__main__":
    unittest.main(verbosity=2)
