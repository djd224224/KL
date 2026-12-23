"""kxhigh_rain_size_readout: the readout of the weather bot's rain-day sizing
(Jack 2026-12-02: "Scale up to 1.25x on rainy day forecasts in cities, scale
down to 0.75x on dry forecast days in cities and report results in 2 weeks"),
and its six-week read (Jack 2026-12-22: "Yes on both. Also cut dry to .5 while
keeping wet at 1.25"). No BigQuery, no network, no email.

    python -m unittest test_kxhigh_rain_size_readout
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import datetime as dt
import unittest
from collections import defaultdict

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
        # old size: 125 / 1.25 = 100, -75 / 0.75 = -100, -50 / 0.5 = -100 -> +25 + 25 + 50
        rows = [{"pnl": 125.0, "mult": 1.25}, {"pnl": -75.0, "mult": 0.75}, {"pnl": -50.0, "mult": 0.5}]
        self.assertAlmostEqual(R.modelled_change(rows), 100.0)
        self.assertIsNone(R.modelled_change([]))

    def test_each_fill_carries_its_orders_size(self):
        self.assertEqual({r["mult"] for r in self.rows()}, {1.0})     # nothing logged: the size before
        self.orders["w"]["wx_size_mult"], self.orders["d"]["wx_size_mult"] = 1.25, 0.5
        self.assertEqual({r["wet"]: r["mult"] for r in self.rows()}, {True: 1.25, False: 0.5})

    def test_rates_count_every_fill_at_one_size(self):
        # the same two days at one size: 100 ct at -10c, then 100 ct at +10c = 0c.
        # Traded at 0.75x then 0.5x the smaller day must not count for less.
        day = lambda d, m, pnl, lost: {"day": d, "n": 100 * m, "pnl": pnl * m, "cost": 50.0 * m, "lost": lost, "mult": m}
        s = R.summary([day(D1, 0.75, -10.0, 1.0), day(D2, 0.5, 10.0, 0.0)], [D1, D2])
        self.assertAlmostEqual(s["cpc"], 0.0)
        self.assertEqual((s["contracts"], s["pnl"]), (125.0, -2.5))    # as traded
        self.assertEqual((s["hit"], s["breakeven"]), (0.5, 0.5))
        one = R.summary([day(D1, 1.0, -10.0, 1.0), day(D2, 1.0, 10.0, 0.0)], [D1, D2])
        for k in ("cpc", "lo", "hi", "hit", "breakeven"):
            self.assertAlmostEqual(s[k], one[k])

    def test_watch_only_under_the_1_in_10_line(self):
        # Lines on fills before the pinned cutoff: 14 days, rain 0.0c, dry -3.0c.
        self.assertEqual((R.WINDOW_P10[14], R.PRIOR), ({"wet": 0.0, "dry": -3.0}, {"wet": 13.3, "dry": 2.4}))
        self.assertEqual(R.flags({"cpc": 0.0}, {"cpc": -2.9}, 14), [])
        f = R.flags({"cpc": -5.0}, {"cpc": -4.0}, 14)
        self.assertEqual(len(f), 2)
        self.assertTrue(f[0].startswith("WATCH: rain-day fills earned -5.0c"))

    def test_the_line_fits_the_window_read(self):
        # six weeks have their own, higher lines: +10.2c / +0.7c
        self.assertEqual(R.WINDOW_P10[42], {"wet": 10.2, "dry": 0.7})
        f = R.flags({"cpc": 8.4}, {"cpc": 0.0}, 42)
        self.assertEqual(len(f), 2)
        self.assertIn("under the +10.2c 10th percentile of Jun-Nov 42-day windows", f[0])
        self.assertEqual(R.flags({"cpc": 8.4}, {"cpc": 0.0}, 14), [])
        # between two lengths: the longest that fits; shorter than all: no line
        self.assertEqual([R.line_days(n) for n in (13, 14, 20, 21, 41, 42, 60)], [None, 14, 14, 21, 35, 42, 42])
        self.assertIn("too early to judge", R.flags({"cpc": -50.0}, None, 7)[0])
        for key in ("wet", "dry"):       # a longer window never has a laxer line
            line = [R.WINDOW_P10[k][key] for k in sorted(R.WINDOW_P10)]
            self.assertEqual(line, sorted(line))

    def test_the_six_week_action(self):
        at = lambda *ms: {False: {"first": {m: D1 + dt.timedelta(days=i) for i, m in enumerate(ms)}}}
        wet, lose, win = {"cpc": 12.0}, {"cpc": -0.1}, {"cpc": 0.0}
        self.assertEqual(R.action(wet, lose, at("0.75"), 41), [])                       # not before six weeks
        a = R.action(wet, lose, at("0.75"), 42)
        self.assertEqual(len(a), 1)
        self.assertIn("set the repo variable KXHIGH_DRY_SIZE_MULT to 0.5", a[0])
        a = R.action(wet, lose, at("0.75", "0.5"), 42)                                  # cut on 12/23
        self.assertIn("already in (dry now trades at x0.5)", a[0])
        self.assertNotIn("set the repo variable", a[0])
        self.assertIn("set the repo variable", R.action(wet, lose, at("0.5", "0.75"), 42)[0])    # put back since
        self.assertIn("none for dry days, they did not lose money", R.action(wet, win, at("0.75", "0.5"), 42)[0])
        self.assertIn("no settled day-of fills", R.action(wet, None, at(), 42)[0])
        self.assertIn("No action has been set for rain", R.action({"cpc": 8.4}, win, at("0.5"), 42)[1])

    def test_archived_fills_are_added_once_on_the_wanted_days(self):
        fills = defaultdict(list, {D1: [{"fill_id": "a", "market_ticker": WET_T}]})
        rows = [{"fill_id": "a", "market_ticker": WET_T}, {"fill_id": "z", "market_ticker": DRY_T},
                {"fill_id": "z", "market_ticker": DRY_T}, {"fill_id": "y", "market_ticker": "KXHIGHNY-26NOV02-B45.5"}]
        self.assertEqual(R.add_archived([D1, D2], fills, rows), {DRY_T})
        self.assertEqual([f["fill_id"] for f in fills[D1]], ["a", "z"])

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
        self.assertEqual((s[True]["avg_mult"], s[False]["avg_mult"]), (1.25, 0.75))
        # the dry size changes in the window
        orders.append({"client_order_id": "d2", "market_ticker": "KXHIGHCHI-26DEC03-B30.5", "run_slot": "morning",
                       "is_wet": False, "contracts": 12, "run_id": "r2", "wx_size_mult": 0.5})
        s = R.order_stats(orders, {}, [D1, D2])
        self.assertEqual((s[False]["avg_mult"], s[False]["first"]), (0.625, {"0.75": D1, "0.5": D2}))
        self.assertEqual((R.sizes(s[False]), R.last_mult(s[False])), ("x0.75 from Dec 02, x0.5 from Dec 03", 0.5))

    def test_render_says_what_to_do(self):
        a = {True: R.summary([r for r in self.rows() if r["wet"]], [D1]), False: None}
        st = {True: {"per_run": 62.0, "fill_rate": 0.5, "mults": {"1.25": 2}, "first": {"1.25": D1}, "avg_mult": 1.25},
              False: {"per_run": None, "fill_rate": None, "mults": {}, "first": {}, "avg_mult": None}}
        txt = R.render(D1, D2, a, {True: None, False: None}, st, st, 4.4, [])
        self.assertIn("2 market days Dec 02 - Dec 03", txt)
        self.assertIn("rain x1.25 from Dec 02; dry none logged", txt)
        self.assertIn("The 2 market days before (Nov 30 - Dec 01):", txt)
        self.assertIn("rain days: +$22.00 on 40 contracts = +55.0c a contract", txt)
        self.assertIn("dry days: no settled day-of fills", txt)
        self.assertIn("keep it running and read again at 6 weeks", txt)
        self.assertIn("KXHIGH_WET_SIZE_MULT and KXHIGH_DRY_SIZE_MULT both 1.0", txt)
        self.assertIn("fills before the pinned cutoff: rain +13.3c, dry +2.4c", txt)
        self.assertNotIn("Left out", txt)
        six = R.render(D1, D1 + dt.timedelta(days=41), a, {True: None, False: None}, st, st, 4.4, [], None, ["ACTION: x"])
        self.assertIn("Nothing under the 1-in-10 line: keep it running.", six)
        self.assertNotIn("read again at 6 weeks", six)
        self.assertIn("ACTION: x", six)
        txt = R.render(D1, D2, a, {True: None, False: None}, st, st, 4.4, [],
                       {"before": {"n": 120.0, "pnl": -9.5}})
        self.assertIn("Left out, every window", txt)
        self.assertIn("before: -$9.50 on 120 contracts", txt)


if __name__ == "__main__":
    unittest.main()
