#!/usr/bin/env python3
"""Tests for the SHARD CASH FIT (Jack 2026-11-30: "Yes, build it"): a new order
costing more than SHARD_CASH_FIT of its shard's free cash is sized down to fit
instead of being refused by Kalshi and retried at the same size every 5 min --
KXDPRESPRIMARY-28OR-PBUT's 5.1c bid (64-91k contracts, $3.3-4.6k against shard
0's ~$3.0k) rested nothing from 08:33Z to 14:13Z 11/30.

Run: python -m unittest test_imm_shard_cash_fit
"""

import os
import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module (2026-11-29)
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm                                           # noqa: E402
imm_test_sandbox.install(imm)
import test_incentive_mm as tim                                     # noqa: E402
from test_incentive_mm import (FakeClient, _PauseClient, _cash_error,  # noqa: E402
                               _clean_persist)


def setUpModule():
    # the bot fixtures' own module setup (temp status dir, HALT / UNWIND files,
    # persisted state and journal paths, fixture flags), as for its own tests
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()

Q = imm.Quote
OR = "KXDPRESPRIMARY-28OR-PBUT"
# the live read of 2026-11-30 ~14:21Z
BAL = {"balance": 461282, "balance_dollars": "4612.8213", "portfolio_value": 10584093,
       "balance_breakdown": [{"balance": "3019.6424", "exchange_index": 0},
                             {"balance": "0.0016", "exchange_index": 1},
                             {"balance": "831.4666", "exchange_index": 2},
                             {"balance": "810.7651", "exchange_index": 3}]}


def _order(oid, t, side, px, n, exact=None):
    o = {"order_id": oid, "ticker": t, "book_side": side, "yes_price": px, "remaining_count": n}
    if exact is not None:
        o["yes_price_exact"] = exact
    return o


class ShardCashByIndex(unittest.TestCase):
    def test_the_breakdown_by_shard(self):
        self.assertEqual(imm.shard_cash_by_index(BAL),
                         {0: 3019.6424, 1: 0.0016, 2: 831.4666, 3: 810.7651})

    def test_no_breakdown_no_fit(self):
        self.assertEqual(imm.shard_cash_by_index({"balance_dollars": "4612.82"}), {})
        self.assertEqual(imm.shard_cash_by_index({}), {})
        self.assertEqual(imm.shard_cash_by_index(
            {"balance_breakdown": [{"balance": "x", "exchange_index": 0},
                                   {"balance": "5.0", "exchange_index": 2}]}), {2: 5.0})

    def test_the_knobs(self):
        if "IMM_SHARD_CASH_FIT" in os.environ or "IMM_SHARD_CASH_FIT_MAX_AGE_SECS" in os.environ:
            self.skipTest("set in this environment")
        self.assertEqual(imm.SHARD_CASH_FIT, 0.9)
        self.assertEqual(imm.SHARD_CASH_FIT_MAX_AGE_SECS, 900.0)
        self.assertIn("SHARD_CASH_FIT", imm._CONFIG_CODE_KNOBS)


class CashFitDesired(unittest.TestCase):
    now = 1_800_000_000.0

    def fit(self, desired, cap, resting=(), ages=None):
        return imm.cash_fit_desired(list(desired), list(resting), ages or {}, self.now,
                                    lambda q: cap)

    def test_or_pbut_fits_shard_0(self):
        cap = 0.9 * 3019.6424
        q = Q(OR, "bid", 5, 91151, price_exact=5.10)
        out, fitted = self.fit([q], cap)
        self.assertEqual(out[0].count, 53287)                  # floor(2717.68 / 0.051)
        self.assertLessEqual(imm.quote_cost_dollars(out[0]), cap)
        self.assertEqual((out[0].ticker, out[0].book_side, out[0].price_cents, out[0].price_exact),
                         (OR, "bid", 5, 5.10))
        self.assertEqual(fitted, [(q, out[0], cap)])

    def test_an_order_the_cash_funds_is_untouched(self):
        q = Q(OR, "bid", 5, 46290, price_exact=5.10)            # $2,361, placed 14:16Z
        out, fitted = self.fit([q], 2717.68)
        self.assertIs(out[0], q)
        self.assertEqual(fitted, [])

    def test_an_ask_costs_its_no_price(self):
        out, _f = self.fit([Q(OR, "ask", 5, 2000)], 950.0)      # 95c a contract
        self.assertEqual(out[0].count, 1000)

    def test_nothing_fundable_is_left_to_the_pause(self):
        q = Q(OR, "bid", 5, 1000)
        for cap in (0.0, 0.04):
            out, fitted = self.fit([q], cap)
            self.assertIs(out[0], q)
            self.assertEqual(fitted, [])

    def test_no_cap_no_fit(self):
        q = Q(OR, "bid", 5, 91151)
        self.assertIs(self.fit([q], None)[0][0], q)

    def test_never_below_what_already_rests_there(self):
        q = Q(OR, "bid", 5, 91151)
        rest = [_order("o1", OR, "bid", 5, 80000)]
        out, _f = self.fit([q], 2717.68, rest, {"o1": self.now - 60})
        self.assertEqual(out[0].count, 80000)                  # it rests: needs no cash
        # ...nor above the order's own size
        rest = [_order("o1", OR, "bid", 5, 120000)]
        out, fitted = self.fit([q], 2717.68, rest, {"o1": self.now - 60})
        self.assertIs(out[0], q)
        self.assertEqual(fitted, [])

    def test_a_renewal_due_or_other_price_order_does_not_count(self):
        q = Q(OR, "bid", 5, 91151)
        old = self.now - imm.ORDER_REFRESH_SECS - 1             # due for its TTL renewal
        out, _f = self.fit([q], 2717.68, [_order("o1", OR, "bid", 5, 80000)], {"o1": old})
        self.assertEqual(out[0].count, int(2717.68 / 0.05))      # 54,353 at a whole 5c
        out, _f = self.fit([q], 2717.68, [_order("o1", OR, "bid", 4, 80000)], {"o1": self.now - 60})
        self.assertEqual(out[0].count, int(2717.68 / 0.05))     # a 4c order is not this rung
        out, _f = self.fit([q], 2717.68, [_order("o1", OR, "ask", 5, 80000)], {"o1": self.now - 60})
        self.assertEqual(out[0].count, int(2717.68 / 0.05))

    def test_sub_penny_rungs_match_by_exact_price(self):
        q = Q(OR, "bid", 5, 91151, price_exact=5.10)
        live = {"o1": self.now - 60}
        out, _f = self.fit([q], 2717.68, [_order("o1", OR, "bid", 5, 80000, exact=5.10)], live)
        self.assertEqual(out[0].count, 80000)
        out, _f = self.fit([q], 2717.68, [_order("o1", OR, "bid", 5, 80000, exact=5.20)], live)
        self.assertEqual(out[0].count, 53287)

    def test_the_fitted_order_matches_next_cycle(self):
        # stable: once the fitted order rests, the diff keeps it (no cancel + place
        # every cycle), where the unfitted size would not match it
        q = Q(OR, "bid", 5, 91151)
        with mock.patch.object(imm, "LADDER_MODE", "atref"):
            out, _f = self.fit([q], 2717.68)
            rest = [_order("o1", OR, "bid", 5, out[0].count)]
            ages = {"o1": self.now - 60}
            again, _f = self.fit([q], 2717.68, rest, ages)
            self.assertEqual(again[0].count, out[0].count)
            self.assertEqual(imm.diff_orders(again, rest, ages, self.now), ([], [], []))
            tp, tc, ta = imm.diff_orders([q], rest, ages, self.now)
            self.assertTrue(tp or tc or ta)
        # when the cash falls the resting order is kept, not shrunk
        out2, _f = self.fit([q], 1000.0, rest, ages)
        self.assertEqual(out2[0].count, out[0].count)


class BotFit(unittest.TestCase):
    T3 = "KXMLBSERIESHR-99DEC31-A-1"

    def _bot(self, live=False, client=None):
        _clean_persist()
        return imm.IncentiveMarketMaker(client=client or FakeClient(), live=live)

    def test_the_balance_read_keeps_each_shards_cash(self):
        bot = self._bot()
        bot.client.get_balance = lambda: dict(BAL)
        bot._check_balance_floor(datetime.now(timezone.utc))
        self.assertEqual(bot._shard_cash, {0: 3019.6424, 1: 0.0016, 2: 831.4666, 3: 810.7651})
        self.assertLess(time.time() - bot._shard_cash_ts, 5)
        # a read without the breakdown keeps the last one
        ts = bot._shard_cash_ts
        bot.client.get_balance = lambda: {"balance_dollars": "4612.82", "portfolio_value": 10584093}
        bot._check_balance_floor(datetime.now(timezone.utc))
        self.assertEqual(bot._shard_cash[0], 3019.6424)
        self.assertEqual(bot._shard_cash_ts, ts)

    def test_the_cap_by_shard_and_age(self):
        bot = self._bot()
        now = time.time()
        self.assertIsNone(bot._cash_fit_cap(OR, now))          # no read yet
        bot._shard_cash, bot._shard_cash_ts = {0: 3000.0, 3: 800.0}, now
        bot._note_shard(self.T3, 3)
        self.assertAlmostEqual(bot._cash_fit_cap(OR, now), 2700.0)       # unknown: shard 0
        self.assertAlmostEqual(bot._cash_fit_cap(self.T3, now), 720.0)
        bot._note_shard("KXCRYPTO-99DEC31-X", 2)
        self.assertIsNone(bot._cash_fit_cap("KXCRYPTO-99DEC31-X", now))  # shard 2 not read
        self.assertIsNone(bot._cash_fit_cap(OR, now + imm.SHARD_CASH_FIT_MAX_AGE_SECS + 1))
        with mock.patch.object(imm, "SHARD_CASH_FIT", 0.0):
            self.assertIsNone(bot._cash_fit_cap(OR, now))

    def test_a_refusal_lowers_the_cap_and_the_fitted_order_is_not_held(self):
        client = _PauseClient()
        bot = self._bot(live=True, client=client)
        bot._note_shard(OR, 0)
        now = time.time()
        bot._shard_cash, bot._shard_cash_ts = {0: 9000.0}, now   # a read that overstated the cash
        big = Q(OR, "bid", 5, 91151, price_exact=5.10)            # $4,648.70
        client.refuse = _cash_error()
        self.assertFalse(bot.place_order(big, now))
        client.refuse = None
        self.assertTrue(bot._cash_waiting(big, now + 1))          # the pause holds that size
        cap = bot._cash_fit_cap(OR, now + 1)
        self.assertAlmostEqual(cap, 0.9 * imm.quote_cost_dollars(big))
        out = bot._shard_cash_fit([big], [], now + 1)
        self.assertLess(imm.quote_cost_dollars(out[0]), imm.quote_cost_dollars(big))
        self.assertFalse(bot._cash_waiting(out[0], now + 1))      # under the refused cost: it goes
        self.assertTrue(bot.place_order(out[0], now + 1))
        # a 404 (no cash at all on the shard): not one contract fits, the pause holds it
        bot2 = self._bot(live=True, client=_PauseClient())
        bot2._shard_cash, bot2._shard_cash_ts = {0: 9000.0}, now
        bot2.client.refuse = _cash_error("insufficient_shard_balance", 404)
        bot2.place_order(big, now)
        self.assertEqual(bot2._cash_fit_cap(OR, now + 1), 0.0)
        self.assertIs(bot2._shard_cash_fit([big], [], now + 1)[0], big)

    def test_a_fit_is_logged_when_it_starts_or_moves(self):
        bot = self._bot()
        now = time.time()
        bot._shard_cash, bot._shard_cash_ts = {0: 3019.6424}, now
        q = Q(OR, "bid", 5, 91151, price_exact=5.10)
        lines = []
        with mock.patch.object(imm, "log", lines.append):
            bot._shard_cash_fit([q], [], now)
            bot._shard_cash_fit([q], [], now)                    # same size: quiet
            bot._shard_cash = {0: 2000.0}
            bot._shard_cash_fit([q], [], now)                    # 53,287 -> 35,294: logged
        fits = [s for s in lines if "shard cash fit:" in s]
        self.assertEqual(len(fits), 2, lines)
        self.assertIn("KXDPRESPRIMARY-28OR-PBUT BID 91151x -> 53287x @ 5.10c ($4,649 -> $2,718", fits[0])
        self.assertIn("90% of shard 0's $3,020 free", fits[0])
        # back under the cap: forgotten, so a later fit logs again
        with mock.patch.object(imm, "log", lines.append):
            bot._shard_cash = {0: 9000.0}
            self.assertIs(bot._shard_cash_fit([q], [], now)[0], q)
        self.assertNotIn((OR, "bid"), bot._cash_fit_last)

    def test_the_cycle_rests_what_the_cash_funds(self):
        tickers = ("KXFOOPRIM-28AL-RDES",)

        class _PrimClient(FakeClient):
            def __init__(self_):
                super().__init__()
                now = datetime.now(timezone.utc)
                start = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
                end = (now + timedelta(days=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
                far = (now + timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
                self_.programs = [
                    {"market_ticker": t, "incentive_type": "liquidity",
                     "period_reward": 7000000, "target_size_fp": "1000.00",
                     "discount_factor_bps": 5000, "paid_out": False,
                     "start_date": start, "end_date": end} for t in tickers]
                self_.markets = {t: {
                    "ticker": t, "event_ticker": t.rsplit("-", 1)[0], "status": "active",
                    "close_time": far, "yes_bid_dollars": "0.1200",
                    "yes_ask_dollars": "0.1300", "volume_fp": "3000.00"} for t in tickers}
                self_.books = {t: {"orderbook_fp": {
                    "yes_dollars": [["0.11", "2000"], ["0.12", "1500"]],
                    "no_dollars": [["0.86", "2000"], ["0.87", "1500"]]}} for t in tickers}

        def run(cash):
            _clean_persist()
            with mock.patch.object(imm, "LADDER_MODE", "atref"), \
                    mock.patch.object(imm, "NAME_BID_CAP_MODE", "off"), \
                    mock.patch.object(imm, "NATNOM_EVENTS", {}), \
                    mock.patch.object(imm, "LONE_REF_GUARD_MODE", "off"), \
                    mock.patch.object(imm, "LEVELS", [(0, 20)]), \
                    mock.patch.object(imm, "MAX_JOIN_SPREAD_CENTS", 99), \
                    mock.patch.object(imm, "JOIN_AHEAD_MODE", "off"):
                bot = imm.IncentiveMarketMaker(client=_PrimClient(), live=False)
                if cash is not None:
                    bot._shard_cash, bot._shard_cash_ts = {0: cash}, time.time()
                lines = []
                with mock.patch.object(imm, "log", lines.append):
                    bot.run_cycle()
                    bot.state.universe_at = time.time()
                    bot.run_cycle()
                    bot.run_cycle()
                    n_before = len([s for s in lines if "[DRY] place" in s])
                    bot._shard_cash_ts = time.time()
                    bot.run_cycle()
                    n_after = len([s for s in lines if "[DRY] place" in s])
            sides = {}
            for o in bot.state.sim_orders.values():
                sides.setdefault(o["book_side"], []).append(o)
            return bot, sides, lines, n_after - n_before

        _b, full, _l, _n = run(None)
        self.assertIn("ask", full)
        ask_full = sum(o["remaining_count"] for o in full["ask"])
        bid_full = sum(o["remaining_count"] for o in full["bid"])
        unit_ask = (100 - full["ask"][0]["yes_price"]) / 100.0
        cash = 0.5 * ask_full * unit_ask / imm.SHARD_CASH_FIT       # funds half the ask
        _b, fit, lines, new_places = run(cash)
        for o in fit["ask"]:
            self.assertLessEqual(o["remaining_count"] * (100 - o["yes_price"]) / 100.0,
                                 imm.SHARD_CASH_FIT * cash + 1e-9)
        self.assertLess(sum(o["remaining_count"] for o in fit["ask"]), ask_full)
        self.assertEqual(sum(o["remaining_count"] for o in fit["bid"]), bid_full)   # funded: as built
        self.assertTrue(any("shard cash fit: KXFOOPRIM-28AL-RDES ASK" in s for s in lines),
                        [s for s in lines if "cash" in s])
        self.assertEqual(new_places, 0)                       # the fitted order stays put


if __name__ == "__main__":
    unittest.main()
