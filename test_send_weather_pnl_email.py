"""send_weather_pnl_email: the weather bot's (KXHIGH) one morning email
(Jack 2026-12-03: "combine these into a single daily morning email, and clean
it up. make it succinct, clear, informative"). The numbers are
high_temp_digest_pnl.build()'s, the bot's own fills; settled markets only;
pending ones named, outside the P&L. The newest days come from Kalshi when
BigQuery's load has not run.

No BigQuery, no network, no email.

    python -m unittest test_send_weather_pnl_email
"""
import imm_test_sandbox  # never the live run-logs, however the tests run (review R-261201-01, 2026-12-03)
imm_test_sandbox.install()
import datetime as dt
import unittest

import high_temp_digest_pnl as hp
import send_weather_pnl_email as W

UTC = dt.timezone.utc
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


# a NO buy as Kalshi's V2 fills API gives it (12/01, KXHIGHTMIN): the YES-book
# leg in action / book_side, the outcome in outcome_side
V2_FILL = {"action": "sell", "book_side": "ask", "count_fp": "12.00",
           "created_time": "2026-12-01T16:01:31.331336Z", "fee_cost": "0.000000",
           "fill_id": "f-tmin", "is_taker": False, "market_ticker": "KXHIGHTMIN-26DEC01-B49.5",
           "no_price_dollars": "0.4900", "order_id": "k-1", "outcome_side": "no", "side": "no",
           "ticker": "KXHIGHTMIN-26DEC01-B49.5", "trade_id": "f-tmin", "ts": 1796140891,
           "yes_price_dollars": "0.5100"}
# ... and the row BigQuery's load made of it
BQ_ROW = {"fill_id": "f-tmin", "client_order_id": "c-1", "market_ticker": "KXHIGHTMIN-26DEC01-B49.5",
          "side": "no", "action": "buy", "filled_count": 12.0, "raw_yes_price_dollars": 0.51,
          "raw_no_price_dollars": 0.49, "fee_cost_dollars": 0.0,
          "fill_ts": dt.datetime(2026, 12, 1, 16, 1, 31, tzinfo=UTC)}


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

    def test_the_subject_is_yesterday_7_and_30_days(self):
        r = self.s["day_rows"][0]
        self.assertAlmostEqual(r["agg"]["pnl"], 20 * 0.605 - 25 * 0.406)        # $1.95
        self.assertEqual((r["agg"]["mkts"], r["agg"]["contracts"], r["pending"], r["cities"]),
                         (2, 45, 1, 3))
        self.assertAlmostEqual(r["agg"]["avg"], (20 * 0.395 + 25 * 0.406) / 45 * 100)
        self.assertEqual(W.subject_line(self.s),
                         "Weather Nov 29: $1.95 (1-1) +1 pending | 7d $1.95 | 30d $7.95")

    def test_the_scoreboard(self):
        sb = {r[0][0]: [t for t, _ in r[1:]] for r in W.scoreboard(self.s, None)}
        self.assertEqual(sb[""], ["Sun Nov 29", "7 days", "30 days"])
        self.assertEqual(sb["P&L"], ["$1.95", "$1.95", "$7.95"])
        self.assertEqual(sb["Won-lost"], ["1-1", "1-1", "2-1"])
        self.assertEqual(sb["Contracts @ avg NO price"][0], "45 @ 40.1¢")
        self.assertEqual(sb["Return on cost"][2], f"{7.95 / (18.05 + 4.0) * 100:+.1f}%")

    def test_the_summary_without_the_analysis(self):
        self.assertEqual(W.overall_summary(self.s, None),
                         "November 29 made $1.95 on $18.05 deployed (+10.8%): 1 won, 1 lost across 2 filled "
                         "markets in 2 cities. 1 more not settled yet. Lost: Miami 79-80° -$10.15 (25 @ 40.6¢). "
                         "Won: New York 55-56° +$12.10 (20 @ 39.5¢).")
        self.assertTrue(W.render_text(self.s, None, {}).split("\n")[2].startswith("November 29 made $1.95"))
        s = W.summarize(DAYS, W.split_days(DAYS, {}))
        self.assertEqual(W.overall_summary(s, None), "November 29: no settled trades.")

    def test_a_high_that_wins_one_band_and_loses_its_neighbour(self):
        sa = [{"ticker": t, "owner": "bot", "status": "settled", "city_abv": "TSATX", "band": b,
               "actual": 74, "pnl": p, "yes_ct": 0.0, "no_ct": 10.0, "cost": 5.0}
              for t, b, p in (("A", "72-73F", 5.0), ("B", "74-75F", -5.0))]
        s = dict(self.s, y_markets=sa, day_rows=[{"agg": W.agg(sa), "pending": 0, "cities": 1}])
        self.assertTrue(W.overall_summary(s, None).endswith(
            "Same high, both sides: San Antonio's 74° won 72-73° and lost 74-75°."))

    def test_the_imms_fills_are_named_not_counted(self):
        warn, info = W.notes(self.s, None, {})
        self.assertTrue(any("The IMM's KXHIGH quoting on the same account (1 fill on Nov 29)" in n
                            for n in info))
        self.assertEqual(warn, ["1 of Nov 29's markets not settled yet: outside the P&L."])
        self.assertAlmostEqual(self.s["total"]["pnl"], 20 * 0.605 - 25 * 0.406 + 6.0)

    def test_by_market_worst_first_and_cities_worst_30_days_first(self):
        rows = W.market_rows(self.s, None)
        self.assertEqual([r["city_abv"] for r in rows], ["MIA", "NY", "LAX"])    # pending last
        c = {x["abv"]: x for x in self.s["cities"]}
        self.assertEqual([x["abv"] for x in self.s["cities"]], ["MIA", "LAX", "NY"])
        self.assertAlmostEqual(c["NY"]["d30"]["pnl"], 12.1 + 6.0)
        self.assertAlmostEqual(c["NY"]["d7"]["pnl"], 12.1)           # 11/21 is 8 days back
        self.assertIsNone(c["LAX"]["d30"])
        self.assertEqual(c["LAX"]["pending"], 1)
        html = W.render_html(self.s, None, {})
        self.assertIn("Los Angeles", html)
        self.assertIn(">pending<", html)
        text = W.render_text(self.s, None, {})
        self.assertIn("Total", text)
        text.encode("ascii")

    def test_kalshi_unread_and_failed_checks_flag_the_subject(self):
        self.assertTrue(W.subject_line(self.s, {"kalshi_ok": False}).endswith("| fills unverified"))
        self.assertIn("WARNING: Kalshi's fills could not be read",
                      W.render_text(self.s, None, {"kalshi_ok": False}))
        self.assertEqual(self.s["failed_checks"], [])
        self.assertNotIn("|  ", W.subject_line(self.s, {"kalshi_ok": True}))

    def test_the_days_read_from_kalshi_are_noted(self):
        _, info = W.notes(self.s, None, {"added": {Y: 3}})
        self.assertIn("Nov 29: fills, results and highs read from Kalshi", info[0])

    def test_no_trades(self):
        s = W.summarize(DAYS, W.split_days(DAYS, {}))
        self.assertEqual(W.subject_line(s), "Weather Nov 29: no trades | 7d $0.00 | 30d $0.00")
        self.assertIn("P&L", W.render_text(s, None, {}))
        W.render_html(s, None, {})

    def test_formats(self):
        self.assertEqual(W.money(-0.004), "$0.00")
        self.assertEqual(W.money(-1234.5), "-$1,234.50")
        self.assertEqual(W.money(3, sign=True), "+$3.00")
        self.assertEqual(W.ct(0.3), "0.3")
        self.assertEqual(W.ct(1476.0), "1,476")
        self.assertEqual(W.band("75-76F"), "75-76°")


class TestKalshiBackfill(unittest.TestCase):

    def test_a_v2_fill_reads_as_the_loads_row(self):
        row = W.api_fill_row(V2_FILL, {"k-1": "c-1"})
        self.assertEqual(row, BQ_ROW)
        # and values the same way: NO bought at 49c, the band hit
        meta = {BQ_ROW["market_ticker"]: {"result": "yes", "strike_type": "between"}}
        a = hp.build(dt.date(2026, 12, 1), [row], [], {}, meta, set())["totals"]["bot"]
        b = hp.build(dt.date(2026, 12, 1), [BQ_ROW], [], {}, meta, set())["totals"]["bot"]
        self.assertEqual(a, b)
        self.assertAlmostEqual(a["pnl"], -12 * 0.49)

    def test_side_and_action_are_the_customer_view(self):
        cases = {("yes", "bid"): ("yes", "buy"), ("yes", "ask"): ("yes", "sell"),
                 ("no", "ask"): ("no", "buy"), ("no", "bid"): ("no", "sell")}
        for (outcome, book), want in cases.items():
            r = W.api_fill_row(dict(V2_FILL, outcome_side=outcome, book_side=book), {})
            self.assertEqual((r["side"], r["action"]), want, (outcome, book))
        legacy = {k: v for k, v in V2_FILL.items() if k not in ("outcome_side", "book_side")}
        r = W.api_fill_row(dict(legacy, action="buy"), {})
        self.assertEqual((r["side"], r["action"], r["client_order_id"]), ("no", "buy", None))

    def test_only_fills_bigquery_lacks_are_added_on_the_live_days(self):
        d = dt.date(2026, 12, 1)
        fills = {d: [dict(BQ_ROW)]}
        api = [V2_FILL,                                                     # already loaded
               dict(V2_FILL, fill_id="f-new", order_id="k-2"),
               dict(V2_FILL, fill_id="f-new", order_id="k-2"),             # repeated page
               dict(V2_FILL, fill_id="f-old", market_ticker="KXHIGHTMIN-26NOV20-B49.5"),
               dict(V2_FILL, fill_id="f-man", order_id="k-x")]             # not the bot's order
        seen = []

        def query(sql, s, e):
            seen.append((s, e))
            return [{"kalshi_order_id": "k-1", "client_order_id": "c-1"},
                    {"kalshi_order_id": "k-2", "client_order_id": "c-2"}]
        added, ids = W.complete_fills([d - dt.timedelta(days=1), d], fills, api, query)
        self.assertEqual((added, ids), ({d: 2}, {"f-new", "f-man"}))
        got = {f["fill_id"]: f["client_order_id"] for f in fills[d]}
        self.assertEqual(got, {"f-tmin": "c-1", "f-new": "c-2", "f-man": None})
        self.assertEqual(hp.owner_of(fills[d][2], set()), "unattributed")
        self.assertEqual(seen, [(d - dt.timedelta(days=1), d)])
        # nothing to add: no order-id read
        self.assertEqual(W.complete_fills([d], fills, api, query), ({}, set()))
        self.assertEqual(len(seen), 1)

    def test_the_live_days_are_the_last_three_before_today(self):
        today = dt.date(2026, 12, 3)
        days = [dt.date(2026, 12, 2) - dt.timedelta(days=i) for i in range(30)]
        self.assertEqual(W.live_days(days, today),
                         [dt.date(2026, 11, 30), dt.date(2026, 12, 1), dt.date(2026, 12, 2)])
        self.assertEqual(W.live_days([dt.date(2026, 11, 15)], today), [])


if __name__ == "__main__":
    unittest.main()
