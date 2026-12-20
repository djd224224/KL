"""Tests for the MARKET $ CAP (incentive_mm IMM_MARKET_USD_CAP, Jack 2026-12-10: "$5k per
market (not just market side) like KXRPRESPRIMARY-28GA-TMAS", then "Yes, $2,500"): every market's orders
together -- both sides, every rung and pad -- add at most MARKET_USD_CAP dollars (a bid's
YES price, an ask's 100 - YES, per contract); the contracts that close the bot's own
position are free; a market over it is cut by one fraction to rest the whole cap (Jack:
"it should still quote up to 2500"), and the diff never keeps a resting order past it.
0 turns it off.

A fake client, temp folders only (imm_test_sandbox)."""
import imm_test_sandbox  # never the live run-logs, however the tests run
imm_test_sandbox.install()
import inspect
import time
import unittest
from unittest import mock

import incentive_mm as imm
imm_test_sandbox.install(imm)
from incentive_mm import (IncentiveMarketMaker, Quote, diff_orders, market_usd_cap,  # noqa: E402
                          quote_cost_dollars)

T = "KXRPRESPRIMARY-28GA-TMAS"
U = "KXRPRESPRIMARY-28GA-JVAN"


def cost(qs, ticker=None):
    return sum(quote_cost_dollars(q) for q in qs if ticker is None or q.ticker == ticker)


class Client:
    def __init__(self):
        self.created, self.amended = [], []

    def create_order(self, **kw):
        self.created.append(kw)
        return {"order": {"order_id": f"oid-{len(self.created)}"}}

    def amend_order(self, **kw):
        self.amended.append(kw)
        return {}


class TestTheCut(unittest.TestCase):
    def test_the_default_is_2500_dollars(self):
        self.assertEqual(imm.MARKET_USD_CAP, 2500.0)
        self.assertFalse(hasattr(imm, "MARKET_USD_CAP_FILL"))   # no margin: the whole cap

    def test_zero_is_off(self):
        qs = [Quote(T, "bid", 5, 189476, price_exact=5.2)]
        self.assertEqual(market_usd_cap(qs, 0), (qs, []))

    def test_a_market_under_the_cap_is_unchanged(self):
        qs = [Quote(T, "bid", 5, 90000), Quote(T, "ask", 60, 1000)]   # $4,500 + $400
        out, cuts = market_usd_cap(qs, 5000)
        self.assertEqual((out, cuts), (qs, []))
        self.assertIsNone(out[0].keep_max)

    def test_the_georgia_bid_is_cut_to_the_cap(self):
        """12/10 23:53Z: 189,476 at 5.2c ($9,853) -> $5,000 rests, to the contract."""
        q = Quote(T, "bid", 5, 189476, price_exact=5.2)
        out, cuts = market_usd_cap([q], 5000)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].count, int(189476 * (5000 / quote_cost_dollars(q))))
        self.assertLessEqual(cost(out), 5000.0 + 1e-6)
        self.assertGreater(cost(out), 5000.0 - 0.052)        # within one contract of the cap
        self.assertEqual(out[0].keep_max, float(out[0].count))
        self.assertLessEqual(out[0].keep_max * 0.052, 5000.0 + 1e-6)
        self.assertGreater(out[0].keep_max * 0.052, 4999.0)
        self.assertEqual((out[0].price_exact, out[0].price_cents, out[0].book_side), (5.2, 5, "bid"))
        self.assertEqual(cuts[0][0], T)
        self.assertAlmostEqual(cuts[0][1], 189476 * 0.052)
        self.assertAlmostEqual(cuts[0][2], cost(out))

    def test_both_sides_count_together(self):
        """$3,000 a side is under $5k each, $6,000 together: both are cut."""
        qs = [Quote(T, "bid", 5, 60000), Quote(T, "ask", 60, 7500)]
        out, cuts = market_usd_cap(qs, 5000)
        self.assertEqual([q.count for q in out], [int(60000 * 5000 / 6000),
                                                  int(7500 * 5000 / 6000)])
        self.assertLessEqual(cost(out), 5000.0 + 1e-6)
        self.assertGreater(cost(out), 5000.0 - 0.45)
        self.assertEqual(len(cuts), 1)

    def test_each_market_is_its_own(self):
        qs = [Quote(T, "bid", 5, 200000), Quote(U, "bid", 5, 90000), Quote(U, "ask", 90, 1000)]
        out, cuts = market_usd_cap(qs, 5000)
        self.assertEqual([c[0] for c in cuts], [T])
        self.assertEqual(out[1:], qs[1:])
        self.assertLessEqual(cost(out, T), 5000.0 + 1e-6)

    def test_a_close_is_free(self):
        """Long 10,000: an ask of 10,000 at 1c would cost $9,900 as a NO buy, but it closes."""
        qs = [Quote(T, "ask", 1, 10000), Quote(T, "bid", 8, 50000)]    # bid $4,000 adds
        out, cuts = market_usd_cap(qs, 5000, pos_of=lambda t: 10000.0)
        self.assertEqual((out, cuts), (qs, []))

    def test_a_long_frees_the_cheapest_ask_once(self):
        """Long 100 closes the 50c ask only; the 60c ask adds 100 x 40c = $40."""
        qs = [Quote(T, "ask", 60, 100), Quote(T, "ask", 50, 100)]
        out, cuts = market_usd_cap(qs, 30, pos_of=lambda t: 100.0)
        self.assertEqual([q.count for q in out], [int(100 * 30 / 40), 100])
        self.assertEqual(out[0].keep_max, float(out[0].count))
        self.assertEqual(cuts, [(T, 40.0, out[0].count * 0.40)])

    def test_a_short_frees_the_dearest_bid_once(self):
        qs = [Quote(T, "bid", 40, 100), Quote(T, "bid", 50, 100)]
        out, cuts = market_usd_cap(qs, 30, pos_of=lambda t: -100.0)
        self.assertEqual([q.count for q in out], [int(100 * 30 / 40), 100])

    def test_past_the_close_the_rest_counts(self):
        """Long 100, ask 300 at 50c: 100 close free, 200 add $100; cut to $60."""
        out, cuts = market_usd_cap([Quote(T, "ask", 50, 300)], 60, pos_of=lambda t: 100.0)
        self.assertEqual(out[0].count, 100 + int(200 * 60 / 100))
        self.assertEqual(out[0].keep_max, float(out[0].count))

    def test_pads_keep_their_size_while_they_fit(self):
        qs = [Quote(T, "bid", 1, 20000, is_pad=True), Quote(T, "bid", 6, 100000)]  # $200 + $6,000
        out, _ = market_usd_cap(qs, 5000)
        self.assertEqual(out[0], qs[0])
        self.assertEqual(out[1].count, int(100000 * (5000 - 200) / 6000))

    def test_pads_past_the_cap_are_cut_with_the_rest(self):
        qs = [Quote(T, "bid", 1, 20000, is_pad=True), Quote(T, "bid", 6, 1000)]  # $200 + $60
        out, _ = market_usd_cap(qs, 100)
        self.assertEqual([q.count for q in out], [int(20000 * 100 / 260),
                                                  int(1000 * 100 / 260)])

    def test_a_quote_cut_to_nothing_is_dropped(self):
        qs = [Quote(T, "bid", 50, 1), Quote(T, "bid", 50, 100000)]       # $0.50 + $50,000
        out, _ = market_usd_cap(qs, 1000)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].count, int(100000 * 1000 / 50000.5))

    def test_the_module_cap_is_the_default(self):
        with mock.patch.object(imm, "MARKET_USD_CAP", 100.0):
            out, cuts = market_usd_cap([Quote(T, "bid", 10, 2000)])
        self.assertEqual(out[0].count, int(2000 * 100 / 200))


FX = "KXEURUSDEVENT-23DEC261100-T10475"
Y10 = "KX10YRRATEEVENT-14JAN270845-T485"
OWN_6K = {"KXEURUSDEVENT", "KXGBPUSDEVENT", "KXUSDJPYEVENT", "KXAUDUSDEVENT", "KXUSDCADEVENT", "KXUSDMXNEVENT"}
OWN_5K = {"KX2YRRATEEVENT", "KX5YRRATEEVENT", "KX10YRRATEEVENT", "KX30YRRATEEVENT"}
OWN_3K = {"KXBTCEVENT", "KXETHEVENT", "KXSOLEVENT", "KXHYPEEVENT", "KXINXEVENT"}


class TestASeriesOwnCap(unittest.TestCase):
    """Jack 2026-12-18: "Yes", to "raise the limit to $5,000 a strike for the FX and Treasury
    strikes only"; then "Crypto and s&p can go up to 3000 if necessary"; 12/19 "yes raise fx to 6000"."""

    def test_the_shipped_default(self):
        self.assertEqual(imm.MARKET_USD_CAP_SERIES, {**{s: 6000.0 for s in OWN_6K}, **{s: 5000.0 for s in OWN_5K},
                                                     **{s: 3000.0 for s in OWN_3K}})
        for t in ("KXINXEVENT-27JAN271015-T760000", "KXBTCEVENT-15JAN271015-T4250000", "KXHYPEEVENT-1-T30"):
            self.assertEqual(imm.market_usd_cap_of(t), 3000.0)
            with mock.patch.dict(imm.PVD_MARKETS, {}, clear=True):
                self.assertEqual(imm.market_usd_cap_now(t), 2500.0)            # "if necessary": until it steps
            with mock.patch.dict(imm.PVD_MARKETS, {t: {"usd_max": 3000.0}}, clear=True):
                self.assertEqual(imm.market_usd_cap_now(t), 3000.0)
        self.assertEqual((imm.market_usd_cap_of(FX), imm.market_usd_cap_of(Y10)), (6000.0, 5000.0))
        for t in (T, "KXGOLDEVENT-27JAN271500-T4400", "KXSILVEREVENT-27JAN271500-T60", "KXCOPPEREVENT-1-T5",
                  "KXBTCD-26DEC1917-T90000", "KXINX-26DEC18-T6000", "KXEURUSD-26DEC19-T1.1", "", None):
            # metals, elections, the crypto / S&P / FX dailies
            self.assertEqual(imm.market_usd_cap_of(t), 2500.0, t)

    def stepped(self, **usd):
        return mock.patch.dict(imm.PVD_MARKETS, {t: {"usd_max": u} for t, u in
                                                 ((FX, usd.get("fx")), (Y10, usd.get("y10")), (T, usd.get("t")))}, clear=True)

    def test_a_strike_keeps_2500_until_its_entry_steps(self):
        """12/19 02:52Z: 42 strikes listing more than $2,500 of contracts went straight past it"""
        with mock.patch.dict(imm.PVD_MARKETS, {}, clear=True):
            self.assertEqual(imm.market_usd_cap_now(FX), 2500.0)              # no entry
            out, _ = market_usd_cap([Quote(FX, "bid", 87, 10000)])
            self.assertLessEqual(cost(out), 2500.0)
        for u, want in ((None, 2500.0), (2000.0, 2500.0), (3000.0, 3000.0), (5000.0, 5000.0), (9000.0, 8000.0)):
            with self.stepped(fx=u, t=u):
                self.assertEqual(imm.market_usd_cap_now(FX), want)
                self.assertEqual(imm.market_usd_cap_now(T), 2500.0)           # a step moves no other series
        with self.stepped(fx=3000.0), mock.patch.object(imm, "MARKET_USD_CAP", 0.0):
            self.assertEqual(imm.market_usd_cap_now(FX), 0.0)                 # off is off
        with self.stepped(fx=3000.0), mock.patch.object(imm, "MARKET_USD_CAP_SERIES", {"KXEURUSDEVENT": 1000.0}):
            self.assertEqual(imm.market_usd_cap_now(FX), 1000.0)              # a series under the one cap: its own

    def test_a_strike_close_to_1_dollar_goes_on_to_8000(self):
        """Jack 2026-12-19: "Any still quoting but close (.8 pacing or more) can go higher up to 8k"."""
        self.assertEqual(imm.MARKET_USD_CAP_NEAR_SERIES, {s: 8000.0 for s in OWN_6K | OWN_5K | OWN_3K})
        self.assertIn("MARKET_USD_CAP_NEAR_SERIES", imm._CONFIG_CODE_KNOBS if hasattr(imm, "_CONFIG_CODE_KNOBS")
                      else open(imm.__file__, encoding="utf-8").read())
        gold = "KXGOLDEVENT-27JAN271500-T4400"
        for t, own in ((FX, 6000.0), (Y10, 5000.0), ("KXINXEVENT-27JAN271015-T760000", 3000.0),
                       ("KXBTCEVENT-15JAN271015-T4250000", 3000.0)):
            self.assertEqual(imm.market_usd_cap_of(t), own)          # what the scan and the budgets judge it at
            for u, want in ((None, 2500.0), (own, own), (own + 500, own + 500), (8000.0, 8000.0), (9999.0, 8000.0)):
                with mock.patch.dict(imm.PVD_MARKETS, {t: {"usd_max": u}}, clear=True):
                    self.assertEqual(imm.market_usd_cap_now(t), want, (t, u))
            with mock.patch.dict(imm.PVD_MARKETS, {t: {"usd_max": 8000.0}}, clear=True), \
                    mock.patch.object(imm, "MARKET_USD_CAP_NEAR_SERIES", {}):
                self.assertEqual(imm.market_usd_cap_now(t), own)     # off: its series' own again
        for t in (gold, T):                                          # no cap of its own: $2,500 whatever it says
            with mock.patch.dict(imm.PVD_MARKETS, {t: {"usd_max": 8000.0}}, clear=True):
                self.assertEqual(imm.market_usd_cap_now(t), 2500.0)
        with mock.patch.dict(imm.PVD_MARKETS, {FX: {"usd_max": 8000.0}}, clear=True):
            out, cuts = market_usd_cap([Quote(FX, "bid", 87, 20000)])
            self.assertTrue(7999.0 < cost(out) <= 8000.0)
            with mock.patch.object(imm, "MARKET_USD_CAP", 0.0):
                self.assertEqual(imm.market_usd_cap_now(FX), 0.0)

    def test_the_entrys_limit_reads(self):
        for raw, want in (({"usd": 3000.0, "at": "x"}, 3000.0), (3500, 3500.0), ("4000", 4000.0), (None, None), ({}, None),
                          ({"usd": None}, None), ("x", None), (-5, None), (0, None), (20000, None), (float("nan"), None)):
            self.assertEqual(imm.pvd_usd_max({"usd_max": raw}), want, raw)
        self.assertIsNone(imm.pvd_usd_max({}))
        with open(imm.__file__, encoding="utf-8") as fh:
            self.assertIn('"usd_max": pvd_usd_max(raw),', fh.read())          # the list loader carries it

    def test_each_market_is_cut_to_its_own(self):
        qs = [Quote(FX, "bid", 87, 10000), Quote(T, "bid", 5, 100000), Quote(Y10, "ask", 77, 9000)]
        with self.stepped(fx=5000.0, y10=5000.0):
            out, cuts = market_usd_cap(qs)                                # $8,700, $5,000, $2,070
        self.assertEqual([q.count for q in out], [int(10000 * 5000 / 8700), 50000, 9000])
        self.assertEqual([(t, round(w)) for t, w, _k in cuts], [(FX, 8700), (T, 5000)])
        for t, c in ((FX, 5000.0), (T, 2500.0), (Y10, 5000.0)):
            self.assertLessEqual(cost(out, t), c + 1e-6)
        self.assertGreater(cost(out, FX), 4999.0)

    def test_both_sides_count_together(self):
        with self.stepped(fx=5000.0):
            out, _ = market_usd_cap([Quote(FX, "bid", 40, 10000), Quote(FX, "ask", 60, 10000)])   # $4,000 + $4,000
        self.assertLessEqual(cost(out), 5000.0)
        self.assertEqual([q.count for q in out], [6250, 6250])

    def test_an_explicit_cap_is_that_cap_on_every_market(self):
        out, _ = market_usd_cap([Quote(FX, "bid", 50, 10000)], 1000)
        self.assertEqual(out[0].count, 2000)

    def test_zero_turns_every_cap_off(self):
        qs = [Quote(FX, "bid", 87, 100000)]
        with mock.patch.object(imm, "MARKET_USD_CAP", 0.0):
            self.assertEqual(imm.market_usd_cap_of(FX), 0.0)
            self.assertEqual(market_usd_cap(qs), (qs, []))

    def test_none_named_is_the_one_cap(self):
        with mock.patch.object(imm, "MARKET_USD_CAP_SERIES", {}):
            self.assertEqual(imm.market_usd_cap_of(FX), 2500.0)

    def test_the_spec(self):
        self.assertEqual(imm._parse_series_usd(" kxfoo:3000 ,KXBAR:10000,"), {"KXFOO": 3000.0, "KXBAR": 10000.0})
        self.assertEqual(imm._parse_series_usd(""), {})
        for bad in ("KXFOO", "KXFOO:0", "KXFOO:-5", "KXFOO:10001", "KXFOO:x", ":500", "KXFOO:nan"):
            with self.assertRaises(ValueError, msg=bad):
                imm._parse_series_usd(bad)

    def test_the_bot_cuts_and_logs_at_the_markets_own_cap(self):
        bot = mock.Mock(tag="[IMM]", _mkt_cap_last={}, _mkt_cap_logged=0.0)
        bot.pnl.pos = {}
        lines = []
        with mock.patch.object(imm, "log", lines.append), self.stepped(fx=5000.0):
            out = IncentiveMarketMaker._market_usd_cap(
                bot, [Quote(FX, "bid", 87, 10000), Quote(T, "bid", 5, 100000)], 1000.0)
        self.assertLessEqual(cost(out, FX), 5000.0)
        self.assertGreater(cost(out, FX), 4999.0)
        self.assertEqual(cost(out, T), 2500.0)
        self.assertTrue(any(FX in x and "$5,000 a market" in x for x in lines), lines)
        self.assertTrue(any(T in x and "$2,500 a market" in x for x in lines), lines)
        self.assertTrue(any("2 market(s) cut to $2,500 / $5,000 this cycle" in x for x in lines), lines)


class TestTheDiff(unittest.TestCase):
    """The kept-rung band keeps an order within 20% of the size wanted; a capped quote's
    keep_max (its own size) stops it past the cap; a smaller one inside the band is kept."""

    def setUp(self):
        p = mock.patch.object(imm, "LADDER_MODE", "atref")
        p.start()
        self.addCleanup(p.stop)
        self.now = time.time()

    def resting(self, n, px=5):
        return [{"order_id": "o1", "ticker": T, "side": "yes", "action": "buy",
                 "yes_price": px, "remaining_count": n, "status": "resting"}]

    def diff(self, desired, n):
        return diff_orders(desired, self.resting(n), {"o1": self.now}, self.now)

    def capped(self):
        out, _ = market_usd_cap([Quote(T, "bid", 5, 200000)], 5000)
        return out

    def test_the_order_resting_at_the_old_size_is_amended_down(self):
        desired = self.capped()
        to_place, to_cancel, to_amend = self.diff(desired, 200000)
        self.assertEqual((to_place, to_cancel), ([], []))
        self.assertEqual([(o["order_id"], q.count) for o, q in to_amend], [("o1", desired[0].count)])

    def test_the_order_resting_at_the_cut_size_is_kept(self):
        desired = self.capped()
        self.assertEqual(self.diff(desired, desired[0].count), ([], [], []))

    def test_a_smaller_order_inside_the_band_is_kept(self):
        """A cost that fell (or a partial fill) leaves an order under the cap: kept, no amend."""
        desired = self.capped()
        self.assertEqual(self.diff(desired, int(desired[0].count * 0.9)), ([], [], []))

    def test_an_order_past_the_cap_is_not_kept_though_inside_the_band(self):
        desired = self.capped()
        over = int(desired[0].keep_max) + 1
        self.assertLessEqual(over - desired[0].count, 0.2 * desired[0].count)   # the band would keep it
        _p, _c, to_amend = self.diff(desired, over)
        self.assertEqual(len(to_amend), 1)

    def test_an_exact_price_quote_past_the_cap_is_replaced(self):
        out, _ = market_usd_cap([Quote(T, "bid", 5, 200000, price_exact=5.2)], 5000)
        resting = [{"order_id": "o1", "ticker": T, "side": "yes", "action": "buy",
                    "yes_price_dollars": "0.0520", "remaining_count": int(out[0].keep_max) + 1,
                    "status": "resting"}]
        to_place, to_cancel, to_amend = diff_orders(out, resting, {"o1": self.now}, self.now)
        self.assertEqual((len(to_place), to_cancel, to_amend), (1, ["o1"], []))
        resting[0]["remaining_count"] = int(out[0].keep_max)
        self.assertEqual(diff_orders(out, resting, {"o1": self.now}, self.now), ([], [], []))

    def test_an_uncapped_quote_keeps_the_old_band(self):
        self.assertEqual(self.diff([Quote(T, "bid", 5, 100)], 115), ([], [], []))


class TestTheCycle(unittest.TestCase):
    def test_the_cycle_caps_after_the_cash_fit_and_before_the_hard_cap(self):
        src = inspect.getsource(IncentiveMarketMaker.run_cycle)
        cap = src.index("desired = self._market_usd_cap(desired, now_ts)")
        self.assertLess(src.index("desired = self._shard_cash_fit(desired"), cap)
        self.assertLess(src.index("desired = self._name_bid_cap(desired"), cap)
        self.assertLess(cap, src.index("hard_order_cap(desired)"))
        self.assertLess(cap, src.index("diff_orders("))

    def setUp(self):
        self.bot = IncentiveMarketMaker(Client(), live=True)
        self.logs = []
        p = mock.patch.object(imm, "log", lambda m, *a, **k: self.logs.append(m))
        p.start()
        self.addCleanup(p.stop)

    def test_the_bot_cuts_on_its_own_position_and_logs_once(self):
        self.bot.pnl.pos[T] = 50000.0
        qs = [Quote(T, "ask", 1, 50000), Quote(T, "bid", 5, 200000)]   # the ask closes
        now = time.time()
        out = self.bot._market_usd_cap(qs, now)
        self.assertEqual(out[0], qs[0])
        self.assertEqual(out[1].count, int(200000 * 2500 / 10000))
        lines = [m for m in self.logs if "market $ cap:" in m]
        self.assertTrue(any(T in m and "would add $10,000 -> $2,500" in m for m in lines), lines)
        n = len(lines)
        self.bot._market_usd_cap(qs, now + 1)          # same want: no new line, no summary yet
        self.assertEqual(len([m for m in self.logs if "market $ cap:" in m]), n)

    def test_a_failure_sends_the_orders_as_built_and_says_so(self):
        qs = [Quote(T, "bid", 5, 200000)]
        with mock.patch.object(imm, "market_usd_cap", side_effect=RuntimeError("boom")):
            self.assertEqual(self.bot._market_usd_cap(qs, time.time()), qs)
        self.assertTrue(any("MARKET $ CAP FAILED" in m for m in self.logs))

    def test_the_config_hash_records_the_knob(self):
        self.assertIn("MARKET_USD_CAP", imm._CONFIG_CODE_KNOBS)


if __name__ == "__main__":
    unittest.main()
