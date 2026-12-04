#!/usr/bin/env python3
"""Tests for the SHARD CASH FIT's closes (Jack 2026-11-30: "Yes, fix it"): an
order that closes a position the bot holds -- an ask while long YES, a bid while
holding NO -- needs no cash for the contracts it closes, so the fit sizes only
the part past the position. Before, the French presidency cheap unwinds were
cut to ~3,481 lots: SLEC's 18,749-lot close at 0.2c counted as an $18,712 NO
buy against 90% of shard 0's $3,860.

Run: python -m unittest test_imm_cash_fit_closes
"""

import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import imm_test_sandbox  # noqa: E402  never the live run-logs, whatever runs this module
imm_test_sandbox.install()  # before any KL import: no import-time loader reads the live run-logs (2026-12-04)
import incentive_mm as imm                                           # noqa: E402
imm_test_sandbox.install(imm)
import test_incentive_mm as tim                                     # noqa: E402
from test_incentive_mm import FakeClient, _clean_persist             # noqa: E402


def setUpModule():
    tim.setUpModule()


def tearDownModule():
    tim.tearDownModule()


Q = imm.Quote
SLEC = "KXFRENCHPRES-27-SLEC"


class CloseIsFree(unittest.TestCase):
    now = 1_800_000_000.0
    cap = 0.9 * 3860.0                                    # shard 0 at 01:02Z 12/01

    def fit(self, desired, pos, cap=None, resting=()):
        return imm.cash_fit_desired(list(desired), list(resting), {}, self.now,
                                    lambda q: self.cap if cap is None else cap,
                                    pos_of=lambda t: pos.get(t, 0.0))

    def test_the_french_presidency_close_is_not_cut(self):
        q = Q(SLEC, "ask", 1, 18749, price_exact=0.2)        # "$18,712" as a NO buy
        out, fitted = self.fit([q], {SLEC: 18749.0})
        self.assertIs(out[0], q)
        self.assertEqual(fitted, [])

    def test_only_the_part_past_the_position_needs_cash(self):
        q = Q(SLEC, "ask", 1, 30000, price_exact=0.2)        # 18,749 close + 11,251 opening NO
        out, fitted = self.fit([q], {SLEC: 18749.0}, cap=998.0)
        self.assertEqual(out[0].count, 18749 + 1000)          # 998 / 0.998 = 1,000 opening
        self.assertEqual(len(fitted), 1)

    def test_a_bid_closing_a_no_position(self):
        q = Q(SLEC, "bid", 99, 5000, price_exact=99.5)       # $4,975 as a YES buy
        out, fitted = self.fit([q], {SLEC: -5000.0})
        self.assertIs(out[0], q)
        self.assertEqual(fitted, [])

    def test_the_adding_side_and_no_position_pay_as_before(self):
        out, _f = self.fit([Q(SLEC, "bid", 5, 91151)], {SLEC: 18749.0}, cap=2717.68)
        self.assertEqual(out[0].count, 54353)                 # long YES: a bid adds, it pays
        out, _f = self.fit([Q("KXFOO-99-X", "ask", 5, 2000)], {}, cap=950.0)
        self.assertEqual(out[0].count, 1000)                  # flat: an ask pays its NO price
        out, _f = imm.cash_fit_desired([Q(SLEC, "ask", 1, 18749, price_exact=0.2)], [], {},
                                       self.now, lambda q: self.cap)
        self.assertEqual(out[0].count, int(self.cap / 0.998 + 1e-9))   # no position source

    def test_no_cash_at_all_still_rests_the_close(self):
        q = Q(SLEC, "ask", 1, 18749, price_exact=0.2)
        out, fitted = self.fit([q], {SLEC: 18749.0}, cap=0.0)
        self.assertIs(out[0], q)
        self.assertEqual(fitted, [])


class BotPassesItsPositions(unittest.TestCase):

    def test_the_bot_counts_its_own_position(self):
        _clean_persist()
        bot = imm.IncentiveMarketMaker(client=FakeClient(), live=False)
        now = time.time()
        bot._shard_cash, bot._shard_cash_ts = {0: 3860.0}, now
        q = Q(SLEC, "ask", 1, 18749, price_exact=0.2)
        with mock.patch.object(imm, "log", lambda *a: None):
            flat = bot._shard_cash_fit([q], [], now)[0]
            self.assertEqual(flat.count, int(0.9 * 3860.0 / 0.998 + 1e-9))   # flat: a NO buy
            bot.pnl.pos[SLEC] = 18749.0
            self.assertIs(bot._shard_cash_fit([q], [], now)[0], q)          # long: a close


if __name__ == "__main__":
    unittest.main()
