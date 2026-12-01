"""weather_pnl_drivers: the "What drove it" section of the weather P&L email
(Jack 2026-12-01: "email should summarize what happened the past
day/week/month that drove the performance ...").

No BigQuery, no network, no email.

    python -m unittest test_weather_pnl_drivers
"""
import datetime as dt
import unittest

import high_temp_digest_pnl as hp
import send_weather_pnl_email as W
import weather_pnl_drivers as D

UTC = dt.timezone.utc
Y = dt.date(2026, 11, 29)
DAYS = [Y - dt.timedelta(days=i) for i in range(W.DAYS)]
NY, MIA, LAX, BOS = ("KXHIGHNY-26NOV29-B55.5", "KXHIGHMIA-26NOV29-B79.5",
                     "KXHIGHLAX-26NOV29-B70.5", "KXHIGHTBOS-26NOV29-B40.5")
CHI, DEN = "KXHIGHCHI-26NOV29-B45.5", "KXHIGHDEN-26NOV29-B60.5"     # bid, never filled


def fill(fid, ticker, side, count, yes_px, coid, ts):
    return {"fill_id": fid, "client_order_id": coid, "market_ticker": ticker, "side": side,
            "action": "buy", "filled_count": count, "raw_yes_price_dollars": yes_px,
            "raw_no_price_dollars": round(1 - yes_px, 4), "fee_cost_dollars": 0, "fill_ts": ts}


def settlement(ticker, result, revenue, yes_cost, no_cost):
    return {"market_ticker": ticker, "result": result, "revenue_dollars": revenue,
            "yes_total_cost_dollars": yes_cost, "no_total_cost_dollars": no_cost,
            "fee_cost_dollars": 0}


def order(ticker, slot, yes_prob, fc, lo, hi):
    return {"market_ticker": ticker, "run_slot": slot, "yes_prob": yes_prob, "forecast_avg": fc,
            "low_range": lo, "high_range": hi}


def run(day, hour_ct, fc, abv="NY", sigma=2.0, days_before=0):
    """A snapshot row for `day`'s high: run_date is Central time typed as UTC."""
    r = day - dt.timedelta(days=days_before)
    return {"city_abv": abv, "forecast_date": day, "forecast_avg": fc, "effective_sigma": sigma,
            "run_date": dt.datetime(r.year, r.month, r.day, hour_ct, 2, tzinfo=UTC)}


class Fixture:
    """Nov 29: NY NO 20 @ 39.5c wins (+$12.10), filled 08:00 ET on the day off
    a morning order; MIA NO 25 @ 40.6c loses (-$10.15), filled 22:00 ET the
    evening before off an evening order; LAX pending; BOS the IMM's. CHI and
    DEN bid and never filled (CHI's high in its band, DEN's not)."""

    def make(self):
        fills = {Y: [
            fill("a", NY, "no", 20, 0.605, "oa", dt.datetime(2026, 11, 29, 13, 0, tzinfo=UTC)),
            fill("b", MIA, "no", 25, 0.594, "ob", dt.datetime(2026, 11, 29, 3, 0, tzinfo=UTC)),
            fill("c", LAX, "no", 10, 0.5, "oc", dt.datetime(2026, 11, 29, 14, 0, tzinfo=UTC)),
            fill("i", BOS, "yes", 100, 0.3, "", dt.datetime(2026, 11, 28, 20, 0, tzinfo=UTC)),
        ]}
        built = {Y: hp.build(Y, fills[Y], [settlement(NY, "NO", 20, 0, 7.9),
                                          settlement(MIA, "YES", 0, 0, 10.15),
                                          settlement(BOS, "YES", 100, 30, 0)],
                             {"NY": ("New York City", 52), "TBOS": ("Boston", 41)}, {}, {"i"})}
        orders = {"oa": order(NY, "morning", 0.30, 54.0, 54.5, 56.5),
                  "ob": order(MIA, "evening", 0.40, 79.0, 78.5, 80.5),
                  "oc": order(LAX, "morning", 0.20, 72.0, 69.5, 71.5),
                  "x1": order(CHI, "morning", 0.25, 44.0, 44.5, 46.5),
                  "x2": order(DEN, "morning", 0.10, 55.0, 59.5, 61.5)}
        actuals = {(Y, "NY"): 52.0, (Y, "MIA"): 80.0, (Y, "CHI"): 46.0, (Y, "DEN"): 50.0}
        forecasts = [run(Y, 20, 50.0, days_before=1), run(Y, 5, 51.0), run(Y, 7, 50.5),
                     run(Y, 12, 99.0)]
        inputs = {"fills": fills, "orders": orders, "actuals": actuals, "forecasts": forecasts,
                  "markout": {"a": 36.0, "b": 45.0}, "imm_ids": {Y: {"i"}}}
        per_day = W.split_days(DAYS, built)
        return built, per_day, inputs


class TestFills(unittest.TestCase, Fixture):

    def setUp(self):
        self.built, self.per_day, self.inputs = self.make()
        self.a = D.analyze(DAYS, self.per_day, self.built, self.inputs)

    def test_the_fills_tie_to_the_emails_pnl(self):
        s = W.summarize(DAYS, self.per_day)
        self.assertAlmostEqual(self.a["fills_total"], 20 * 0.605 - 25 * 0.406)
        self.assertAlmostEqual(self.a["fills_total"], s["total"]["pnl"])
        self.assertAlmostEqual(self.a["markets_total"], s["total"]["pnl"])
        # the IMM's BOS and the pending LAX are not in it
        self.assertEqual(self.a["windows"][30]["fills"]["contracts"], 45)

    def test_hit_rate_break_even_model_and_markout(self):
        f = self.a["windows"][1]["fills"]
        avg = (20 * 39.5 + 25 * 40.6) / 45
        self.assertAlmostEqual(f["avg_px"], avg)
        self.assertAlmostEqual(f["lost"], 25 / 45)                    # MIA hit, NY did not
        self.assertAlmostEqual(f["breakeven"], 1 - avg / 100)
        self.assertAlmostEqual(f["model"], (20 * 0.30 + 25 * 0.40) / 45)
        # NO mid an hour later minus the NO price paid: NY 36 - 39.5, MIA 45 - 40.6
        self.assertAlmostEqual(f["markout"], (20 * -3.5 + 25 * 4.4) / 45)

    def test_bids_that_never_filled_settle_by_the_cli_high(self):
        w = self.a["windows"][30]
        self.assertEqual((w["bids_unfilled"]["markets"], w["bids_unfilled"]["yes"]), (2, 0.5))  # CHI in, DEN out
        self.assertAlmostEqual(w["bids_unfilled"]["model"], 0.175)
        self.assertEqual((w["bids_filled"]["markets"], w["bids_filled"]["yes"]), (2, 0.5))      # NY no, MIA yes
        self.assertEqual(w["bids_all"]["markets"], 4)                 # LAX pending: no CLI, no result

    def test_when_the_order_was_placed_and_filled(self):
        rows = D.bot_fills(DAYS, self.inputs["fills"], self.built, self.inputs["imm_ids"],
                           self.inputs["orders"], {})
        got = {r["ticker"]: D.when_bucket(r) for r in rows}
        self.assertEqual(got, {NY: "morning order, filled day-of before 10 ET",
                               MIA: "evening order, filled the day before"})
        self.assertEqual({r["ticker"]: D.price_bucket(r) for r in rows},
                         {NY: "price under 40c", MIA: "price 40-49c"})

    def test_yesterdays_movers_carry_the_forecast_at_our_fills(self):
        ms = {m["ticker"]: m for m in self.a["movers"]}
        self.assertEqual(ms[MIA]["forecast"], 79.0)
        self.assertIn("Miami 79–80° -$10.15 (forecast 79.0°, actual 80° landed in the band)",
                      D._mover(ms[MIA]))

    def test_regions(self):
        regs = {r["region"]: r for r in self.a["windows"][7]["regions"]}
        self.assertAlmostEqual(regs["Northeast"]["pnl"], 12.10)
        self.assertAlmostEqual(regs["Southeast"]["pnl"], -10.15)
        self.assertEqual(self.a["windows"][7]["regions"][0]["region"], "Southeast")   # worst first


class TestForecasts(unittest.TestCase):

    def test_the_morning_run_is_the_last_before_10_ct_on_the_day(self):
        morning, earliest = D.city_forecasts([run(Y, 20, 50.0, days_before=1), run(Y, 5, 51.0),
                                              run(Y, 7, 50.5), run(Y, 12, 99.0)])
        self.assertEqual(morning[(Y, "NY")], (50.5, 2.0))
        self.assertEqual(earliest[(Y, "NY")], 50.0)

    def test_the_bias_correction_replays_the_bots_rule(self):
        earliest, actuals = {}, {}
        for k in range(1, 16):                        # Y-15 .. Y-1: 15 days each
            d = Y - dt.timedelta(days=k)
            earliest[(d, "NY")], actuals[(d, "NY")] = 50.0, 51.0      # +1
            earliest[(d, "CHI")], actuals[(d, "CHI")] = 50.0, 49.0    # -1
        for k in range(1, 4):                         # 3 days: under BIAS_MIN_SAMPLE
            d = Y - dt.timedelta(days=k)
            earliest[(d, "DEN")], actuals[(d, "DEN")] = 50.0, 53.0    # +3
        earliest[(Y - dt.timedelta(days=16), "NY")] = 0.0             # outside the lookback
        actuals[(Y - dt.timedelta(days=16), "NY")] = 50.0
        c = D.replay_bias(Y, earliest, actuals)
        glob = 9 / 33
        self.assertAlmostEqual(c["NY"], 15 / 25 * 1 + 10 / 25 * glob)
        self.assertAlmostEqual(c["CHI"], 15 / 25 * -1 + 10 / 25 * glob)
        self.assertAlmostEqual(c["DEN"], glob)
        self.assertAlmostEqual(c["MIA"], glob)        # no data: the all-city mean
        # clipped at 2F
        big = {k: v + 10 for k, v in actuals.items()}
        self.assertEqual(D.replay_bias(Y, earliest, big)["NY"], 2.0)

    def test_errors_after_the_correction(self):
        earliest, actuals = {}, {}
        for k in range(0, 16):
            d = Y - dt.timedelta(days=k)
            earliest[(d, "NY")], actuals[(d, "NY")] = 50.0, 51.0
        morning = {(Y, "NY"): (50.0, 2.0)}
        e = D.forecast_errors([Y], morning, earliest, actuals)
        self.assertEqual(len(e), 1)
        self.assertAlmostEqual(e[0]["err"], 1.0)
        self.assertAlmostEqual(e[0]["err_corr"], 0.0)  # +1 every day: corrected away


class TestTests(unittest.TestCase):

    def rows(self, key, pnls):
        return [{"day": Y - dt.timedelta(days=i), "pnl": p, "n": 10.0, "cost": 5.0, "lost_share": 0.5,
                 "model_lose": 0.3, "markout": 0.0, "k": key} for i, p in enumerate(pnls)]

    def test_a_steady_loser_passes_and_noise_does_not(self):
        loser = self.rows("A", [-10, -11, -9, -10, -12, -8, -10, -11, -9, -10])
        noise = self.rows("B", [10, -10, 12, -11, 9, -9, 10, -12, 11, -10])
        few = self.rows("C", [-10, -11, -9])
        out = {b["key"]: b for b in D.tested_buckets(loser + noise + few, lambda r: r["k"])}
        self.assertTrue(out["A"]["sig"])
        self.assertLess(out["A"]["t"], -10)
        self.assertFalse(out["B"]["sig"])
        self.assertFalse(out["C"]["sig"])              # under MIN_TEST_DAYS: not tested
        self.assertEqual(out["C"]["days"], 3)

    def test_benjamini_hochberg(self):
        self.assertEqual(D.bh_pass({"a": 0.001, "b": 0.04, "c": 0.5}), {"a", "b"})   # 0.04 <= 2/3 x 0.1
        self.assertEqual(D.bh_pass({"a": 0.04, "b": 0.5}), {"a"})                    # 0.04 <= 1/2 x 0.1
        self.assertEqual(D.bh_pass({"a": 0.06, "b": 0.5}), set())


class TestRendering(unittest.TestCase, Fixture):

    def setUp(self):
        self.built, self.per_day, self.inputs = self.make()
        self.a = D.analyze(DAYS, self.per_day, self.built, self.inputs)

    def test_findings_answer_each_question(self):
        f = dict(D.findings(self.a))
        self.assertEqual(list(f), ["Nov 29", "Regions", "Actual vs forecast", "Fill prices",
                                   "Which bands fill", "Cities", "Strategy"])
        self.assertTrue(f["Nov 29"].startswith("+$1.95, 1 of 2 markets won."))
        self.assertIn("New York 55–56° +$12.10 (forecast 54.0°, actual 52°)", f["Nov 29"])
        self.assertIn("worst Southeast -$10.15 (0 of 1 won", f["Regions"])
        self.assertIn("+1.5°F on Nov 29", f["Actual vs forecast"])     # NY 52 vs the 07:02 run's 50.5
        self.assertIn("too few trading days", f["Cities"])

    def test_text_is_ascii_and_html_carries_the_tables(self):
        t = D.render_text(self.a)
        t.encode("ascii")
        self.assertIn("WHAT DROVE IT", t)
        h = D.render_html(self.a)
        for s in ("What drove it", "Week by week", "Strategy checks", "Contracts on bands that hit"):
            self.assertIn(s, h)

    def test_the_email_puts_it_first_and_still_goes_without_it(self):
        s = W.summarize(DAYS, self.per_day)
        h, t = W.build_drivers(DAYS, self.per_day, self.built, self.inputs["fills"],
                               query=lambda sql, a, b: (_ for _ in ()).throw(RuntimeError("bq down")))
        self.assertIn("What drove it: not built today (RuntimeError: bq down)", t)
        page = W.render_html(s, None, h)
        self.assertLess(page.index("not built today"), page.index(">Day</th>"))
        self.assertTrue(W.render_text(s, None, t).startswith("What drove it: not built today"))
        # and without it the email is what it was
        self.assertEqual(W.render_text(s), W.render_text(s, None, ""))


if __name__ == "__main__":
    unittest.main()
