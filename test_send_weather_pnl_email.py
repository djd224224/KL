"""send_weather_pnl_email: Jane's daily P&L email, for the KXHIGH weather bot
(Jack 2026-11-30). The numbers are high_temp_digest_pnl.build()'s, the bot's
own fills; settled markets only; pending ones named, outside the P&L.

No BigQuery, no network, no email.

    python -m unittest test_send_weather_pnl_email
"""
import datetime as dt
import unittest

import high_temp_digest_pnl as hp
import send_weather_pnl_email as W

Y = dt.date(2026, 11, 29)
DAYS = [Y - dt.timedelta(days=i) for i in range(W.DAYS)]


def fill(fid, ticker, side, count, yes_px, coid="c"):
    return {"fill_id": fid, "client_order_id": coid, "market_ticker": ticker, "side": side,
            "action": "buy", "filled_count": count, "raw_yes_price_dollars": yes_px,
            "raw_no_price_dollars": round(1 - yes_px, 4), "fee_cost_dollars": 0, "fill_ts": fid}


def settlement(ticker, result, revenue, yes_cost, no_cost):
    return {"market_ticker": ticker, "result": result, "revenue_dollars": revenue,
            "yes_total_cost_dollars": yes_cost, "no_total_cost_dollars": no_cost,
            "fee_cost_dollars": 0}


class TestEmail(unittest.TestCase):

    def setUp(self):
        y_ny, y_mia, y_lax, y_bos = ("KXHIGHNY-26NOV29-B55.5", "KXHIGHMIA-26NOV29-B79.5",
                                     "KXHIGHLAX-26NOV29-B70.5", "KXHIGHTBOS-26NOV29-B40.5")
        d2 = Y - dt.timedelta(days=8)                       # outside the last 7 days
        old_ny = "KXHIGHNY-26NOV21-B50.5"
        built = {
            Y: hp.build(Y, [
                fill("a", y_ny, "no", 20, 0.605),           # NO at 39.5c wins: +20 x 0.605
                fill("b", y_mia, "no", 25, 0.594),          # NO at 40.6c loses: -25 x 0.406
                fill("c", y_lax, "no", 10, 0.5),            # not settled yet
                fill("i", y_bos, "yes", 100, 0.3, coid=""), # the IMM's
            ], [settlement(y_ny, "NO", 20, 0, 7.9), settlement(y_mia, "YES", 0, 0, 10.15),
                settlement(y_bos, "YES", 100, 30, 0)],
                {}, {}, {"i"}),
            d2: hp.build(d2, [fill("d", old_ny, "yes", 10, 0.4)],
                         [settlement(old_ny, "YES", 10, 4, 0)], {}, {}, set()),
        }
        self.s = W.summarize(DAYS, W.split_days(DAYS, built))

    def test_yesterday_is_the_settled_markets_with_the_pending_named(self):
        r = self.s["day_rows"][0]
        self.assertAlmostEqual(r["agg"]["pnl"], 20 * 0.605 - 25 * 0.406)        # $1.95
        self.assertEqual((r["agg"]["mkts"], r["agg"]["contracts"], r["pending"], r["cities"]),
                         (2, 45, 1, 3))
        self.assertAlmostEqual(r["agg"]["avg"], (20 * 0.395 + 25 * 0.406) / 45 * 100)
        self.assertEqual(W.subject_line(self.s), "Weather P&L Nov 29: $1.95 (+1 pending) | 30d $7.95")

    def test_the_imms_fills_are_named_not_counted(self):
        notes = W.footnotes(self.s, None)
        self.assertTrue(any("IMM 1 fills in 1 markets" in n for n in notes))
        self.assertAlmostEqual(self.s["total"]["pnl"], 20 * 0.605 - 25 * 0.406 + 6.0)

    def test_cities_by_30_days_with_7_days_and_yesterday(self):
        c = {x["abv"]: x for x in self.s["cities"]}
        self.assertEqual(self.s["cities"][0]["abv"], "NY")          # best 30 days first
        self.assertAlmostEqual(c["NY"]["d30"]["pnl"], 12.1 + 6.0)
        self.assertAlmostEqual(c["NY"]["d7"]["pnl"], 12.1)           # 11/21 is 8 days back
        self.assertIsNone(c["LAX"]["d30"])
        self.assertEqual(c["LAX"]["pending"], 1)
        html = W.render_html(self.s)
        self.assertIn("Los Angeles", html)
        self.assertIn("1 pending", html)
        self.assertIn("2 mkts · 45 ct @ 40.1¢", html)

    def test_missing_fills_and_failed_checks_warn(self):
        self.assertTrue(W.subject_line(self.s, ["f1"]).endswith("| fills missing"))
        self.assertIn("WARNING: 1 of yesterday's KXHIGH fills", W.render_text(self.s, ["f1"]))
        self.assertEqual(self.s["failed_checks"], [])

    def test_no_trades(self):
        s = W.summarize(DAYS, W.split_days(DAYS, {}))
        self.assertEqual(W.subject_line(s), "Weather P&L Nov 29: no trades | 30d $0.00")
        self.assertIn("30-day total", W.render_text(s))
        W.render_html(s)

    def test_formats(self):
        self.assertEqual(W.money(-0.004), "$0.00")
        self.assertEqual(W.money(-1234.5), "-$1,234.50")
        self.assertEqual(W.ct(0.3), "0.3")
        self.assertEqual(W.ct(1476.0), "1,476")


if __name__ == "__main__":
    unittest.main()
