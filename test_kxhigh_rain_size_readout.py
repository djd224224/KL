"""kxhigh_rain_size_readout: the 2-week readout of the weather bot's rain-day
sizing (Jack 2026-12-02: "Scale up to 1.25x on rainy day forecasts in cities,
scale down to 0.75x on dry forecast days in cities and report results in 2
weeks"). No BigQuery, no network, no email.

    python -m unittest test_kxhigh_rain_size_readout
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import datetime as dt
import unittest

import high_temp_digest_pnl as hp
import kxhigh_rain_size_readout as R

D1, D2 = dt.date(2026, 12, 2), dt.date(2026, 12, 3)
WET_T, DRY_T, EVE_T, PEND_T = ("KXHIGHNY-26DEC02-B45.5", "KXHIGHCHI-26DEC02-B30.5",
                               "KXHIGHMIA-26DEC02-B79.5", "KXHIGHLAX-26DEC02-B70.5")


def fill(fid, t, n, no_px, coid):
    return {"fill_id": fid, "client_order_id": coid, "market_ticker": t, "side": "no", "action": "buy",
            "filled_count": n, "raw_yes_price_dollars": round(1 - no_px, 4), "raw_no_price_dollars": no_px,
            "fee_cost_dollars": 0, "fill_ts": fid}


def sett(t, result):
    return {"market_ticker": t, "result": result, "revenue_dollars": 0, "yes_total_cost_dollars": 0,
            "no_total_cost_dollars": 0, "fee_cost_dollars": 0}


class TestReadout(unittest.TestCase):

    def setUp(self):
        self.fills = {D1: [fill("a", WET_T, 40, 0.45, "w"),      # rain, NO wins: +40 x 0.55
                           fill("b", DRY_T, 20, 0.50, "d"),      # dry, NO loses: -20 x 0.50
                           fill("c", EVE_T, 10, 0.40, "e"),      # an evening order: out
                           fill("p", PEND_T, 10, 0.40, "w2"),    # not settled: out
                           fill("i", DRY_T, 99, 0.50, "")]}      # the IMM's: out
        self.built = {D1: hp.build(D1, self.fills[D1], [sett(WET_T, "no"), sett(DRY_T, "yes"), sett(EVE_T, "no")],
                                   {}, {}, {"i"})}
        self.orders = {"w": {"run_slot": "morning", "is_wet": True}, "d": {"run_slot": "morning", "is_wet": False},
                       "e": {"run_slot": "evening", "is_wet": True}, "w2": {"run_slot": "morning", "is_wet": True}}

    def rows(self):
        return R.fill_rows([D1], self.fills, self.built, {D1: {"i"}}, self.orders)

    def test_day_of_settled_bot_fills_by_the_orders_rain_flag(self):
        rows = self.rows()
        self.assertEqual(sorted((r["wet"], r["n"]) for r in rows), [(False, 20.0), (True, 40.0)])
        wet = R.summary([r for r in rows if r["wet"]], [D1, D2])
        self.assertAlmostEqual(wet["pnl"], 40 * 0.55)
        self.assertAlmostEqual(wet["cpc"], 55.0)
        self.assertEqual((wet["hit"], wet["days"]), (0.0, 1))
        self.assertAlmostEqual(wet["breakeven"], 0.55)
        dry = R.summary([r for r in rows if not r["wet"]], [D1, D2])
        self.assertAlmostEqual(dry["cpc"], -50.0)
        self.assertEqual(dry["hit"], 1.0)

    def test_the_modelled_change_is_actual_minus_the_old_size(self):
        wet, dry = {"pnl": 125.0}, {"pnl": -75.0}
        # old size: 125 / 1.25 = 100 and -75 / 0.75 = -100 -> change +25 + 25
        self.assertAlmostEqual(R.modelled_change(wet, dry), 50.0)
        self.assertIsNone(R.modelled_change(None, None))

    def test_watch_only_under_the_1_in_10_line(self):
        # Lines on fills before the pinned cutoff: rain 0.0c, dry -3.0c.
        self.assertEqual((R.WINDOW_P10, R.PRIOR), ({"wet": 0.0, "dry": -3.0}, {"wet": 13.3, "dry": 2.4}))
        self.assertEqual(R.flags({"cpc": 0.0}, {"cpc": -2.9}), [])
        f = R.flags({"cpc": -5.0}, {"cpc": -4.0})
        self.assertEqual(len(f), 2)
        self.assertTrue(f[0].startswith("WATCH: rain-day fills earned -5.0c"))

    def test_fills_after_the_pinned_cutoff_are_marked_late(self):
        utc = dt.timezone.utc
        at = lambda h, m: dt.datetime(2026, 12, 2, h, m, tzinfo=utc)
        self.fills[D1][0]["fill_ts"] = at(14, 5)     # NY: pinned 14:05 UTC -> late
        self.fills[D1][1]["fill_ts"] = at(15, 4)     # CHI: pinned 15:05 UTC -> in
        rows = {r["n"]: r for r in self.rows()}
        self.assertTrue(rows[40.0]["late"])
        self.assertFalse(rows[20.0]["late"])
        self.fills[D1][0]["fill_ts"] = at(14, 4)
        self.fills[D1][1]["fill_ts"] = at(15, 5)
        rows = {r["n"]: r for r in self.rows()}
        self.assertEqual((rows[40.0]["late"], rows[20.0]["late"]), (False, True))
        # naive times are UTC; unknown times and non-morning orders are never late
        f = {"market_ticker": WET_T, "fill_ts": dt.datetime(2026, 12, 2, 14, 30)}
        self.assertTrue(R.after_pinned_cutoff(f, {"run_slot": "morning"}, D1))
        self.assertFalse(R.after_pinned_cutoff(f, {"run_slot": "west_late"}, D1))
        self.assertFalse(R.after_pinned_cutoff(f, None, D1))
        self.assertFalse(R.after_pinned_cutoff(dict(f, fill_ts="x"), {"run_slot": "morning"}, D1))
        # Louisville is on the 14:05 list; Denver is not
        self.assertEqual(R.pinned_cutoff_utc("KXHIGHTSDF-26DEC02-B40.5", D1).hour, 14)
        self.assertEqual(R.pinned_cutoff_utc("KXHIGHDEN-26DEC02-B40.5", D1).hour, 15)

    def test_order_stats_by_rain_flag(self):
        orders = [{"client_order_id": "w1", "market_ticker": WET_T, "run_slot": "morning", "is_wet": True,
                   "contracts": 31, "run_id": "r1", "wx_size_mult": 1.25},
                  {"client_order_id": "w2", "market_ticker": WET_T, "run_slot": "morning", "is_wet": True,
                   "contracts": 31, "run_id": "r1", "wx_size_mult": 1.25},
                  {"client_order_id": "d1", "market_ticker": DRY_T, "run_slot": "morning", "is_wet": False,
                   "contracts": 19, "run_id": "r1", "wx_size_mult": 0.75},
                  {"client_order_id": "x", "market_ticker": DRY_T, "run_slot": "evening", "is_wet": False,
                   "contracts": 15, "run_id": "r0"}]
        s = R.order_stats(orders, {"w1": 31.0, "d1": 5.0}, [D1])
        self.assertEqual((s[True]["per_run"], s[True]["fill_rate"]), (62.0, 0.5))
        self.assertEqual(s[True]["mults"], {"1.25": 2})
        self.assertEqual((s[False]["ordered"], s[False]["mults"]), (19.0, {"0.75": 1}))

    def test_render_says_what_to_do(self):
        a = {True: R.summary([r for r in self.rows() if r["wet"]], [D1]), False: None}
        st = {True: {"per_run": 62.0, "fill_rate": 0.5, "mults": {"1.25": 2}},
              False: {"per_run": None, "fill_rate": None, "mults": {}}}
        txt = R.render(D1, D2, a, {True: None, False: None}, st, st, 4.4, [])
        self.assertIn("rain days: +$22.00 on 40 contracts = +55.0c a contract", txt)
        self.assertIn("dry days: no settled day-of fills", txt)
        self.assertIn("keep it running and read again at 6 weeks", txt)
        self.assertIn("KXHIGH_WET_SIZE_MULT and KXHIGH_DRY_SIZE_MULT both 1.0", txt)
        self.assertIn("fills before the pinned cutoff: rain +13.3c, dry +2.4c", txt)
        self.assertNotIn("Left out", txt)
        txt = R.render(D1, D2, a, {True: None, False: None}, st, st, 4.4, [],
                       {"before": {"n": 120.0, "pnl": -9.5}})
        self.assertIn("Left out, every window", txt)
        self.assertIn("before: -$9.50 on 120 contracts", txt)


if __name__ == "__main__":
    unittest.main()
